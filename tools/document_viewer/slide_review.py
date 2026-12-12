"""Persistent slide locks and a PDF-bound source review gate (one frame per page).

Only title/section text and page counters are ignored by the protected source hash.
This module never renders TeX, edits a PDF, executes analysis, or rebuilds an archive.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

try:
    import fcntl
except ImportError:  # In-process locking remains available on non-Unix systems.
    fcntl = None

SCHEMA = 1
ALLOWED = ["title", "pagination"]
MARKER = re.compile(r"(?m)^[ \t]*%[ \t]*viewer-slide-id:[ \t]*(\S+)[ \t]*\r?$")
FRAME_TOKEN = re.compile(r"(?<!\\)\\(begin|end)\s*\{frame\}")


class ReviewError(ValueError):
    def __init__(self, message: str, *, status: int = 409, code: str = "SLIDE_REVIEW_CONFLICT"):
        super().__init__(message)
        self.status, self.code = status, code


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def digest(value: str | bytes) -> str:
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def identity(path: Path) -> tuple:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size


def local_path(value: object, root: Path) -> Path:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096 or "\x00" in value or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
        raise ReviewError("Slide review paths must be explicit local paths", status=400, code="INVALID_REVIEW_CONFIG")
    path = Path(value).expanduser()
    try:
        return (path if path.is_absolute() else root / path).resolve()
    except (OSError, RuntimeError) as error:
        raise ReviewError("Cannot resolve slide review path", status=400) from error


@dataclass(frozen=True)
class ReviewConfig:
    root: Path
    state_file: Path
    publication_file: Path
    main_source: Path
    backup_source: Path
    asset_root: Path
    shared_files: tuple[Path, ...]

    @classmethod
    def from_mapping(cls, value: dict, root: Path | str) -> "ReviewConfig":
        root = Path(root).resolve()
        if not isinstance(value, dict):
            raise ReviewError("slide_review must be an object", status=400)
        names = ["state_file", "publication_file", "main_source", "backup_source", "asset_root"]
        if not all(name in value for name in names):
            raise ReviewError("slide_review is missing required paths", status=400)
        shared = value.get("shared_files", [])
        if not isinstance(shared, list):
            raise ReviewError("shared_files must be a list of local paths", status=400)
        paths = [local_path(value[name], root) for name in names]
        if len(set(paths[:4])) != 4:
            raise ReviewError("Review metadata and source files must be distinct", status=400)
        return cls(root, *paths, tuple(local_path(path, root) for path in shared))

    def name(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)


class FileCache:
    """Cache immutable file text and hashes by inode/mtime/ctime/size."""
    def __init__(self):
        self._text: dict[Path, tuple[tuple, str]] = {}
        self._hash: dict[Path, tuple[tuple, str]] = {}
        self._lock = threading.RLock()

    def text(self, path: Path, limit: int = 16 * 1024 * 1024) -> str:
        with self._lock:
            before = identity(path)
            if before[-1] > limit:
                raise ReviewError(f"Review source exceeds size limit: {path}")
            cached = self._text.get(path)
            if cached and cached[0] == before:
                return cached[1]
            data = path.read_bytes()
            if before != identity(path) or len(data) > limit:
                raise ReviewError(f"Review source is being replaced: {path}")
            text = data.decode("utf-8")
            self._text[path] = before, text
            return text

    def sha(self, path: Path) -> str:
        with self._lock:
            before = identity(path)
            cached = self._hash.get(path)
            if cached and cached[0] == before:
                return cached[1]
            if not path.is_file() or before[-1] > 256 * 1024 * 1024:
                raise ReviewError(f"Invalid or oversized referenced asset: {path}")
            result = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    result.update(chunk)
            if before != identity(path):
                raise ReviewError(f"Referenced asset is being replaced: {path}")
            value = result.hexdigest()
            self._hash[path] = before, value
            return value


def mask_comments(text: str) -> str:
    chars = list(text)
    for match in re.finditer(r"%", text):
        position = match.start()
        previous = position - 1
        while previous >= 0 and text[previous] == "\\":
            previous -= 1
        if (position - previous - 1) % 2:
            continue
        end = text.find("\n", position)
        if end < 0:
            end = len(text)
        chars[position:end] = " " * (end - position)
    return "".join(chars)


def group(masked: str, position: int, left: str = "{", right: str = "}") -> tuple[int, int, int]:
    while position < len(masked) and masked[position].isspace():
        position += 1
    if position >= len(masked) or masked[position] != left:
        raise ReviewError("Unresolved TeX argument; a balanced literal group is required")
    start, depth = position + 1, 1
    position += 1
    while position < len(masked):
        char = masked[position]
        if char == "\\":
            position += 2
            continue
        if char == left:
            depth += 1
        elif char == right:
            depth -= 1
            if depth == 0:
                return start, position, position + 1
        position += 1
    raise ReviewError("Unbalanced TeX argument")


def command_arguments(text: str, command: str, count: int) -> list[list[tuple[int, int, int]]]:
    masked = mask_comments(text)
    result = []
    for match in re.finditer(r"(?<!\\)\\" + re.escape(command) + r"(?![A-Za-z])\*?", masked):
        position = match.end()
        while position < len(masked) and masked[position].isspace():
            position += 1
        if position < len(masked) and masked[position] == "[":
            _, _, position = group(masked, position, "[", "]")
        arguments = []
        for _ in range(count):
            argument = group(masked, position)
            arguments.append(argument)
            position = argument[2]
        result.append(arguments)
    return result


@dataclass(frozen=True)
class Frame:
    source: Path
    group: str
    number: int
    start: int
    end: int
    opening_end: int
    raw: str
    slide_id: str | None

    @property
    def label(self) -> str:
        return str(self.number) if self.group == "main" else f"B{self.number}"


def parse_frames(text: str, source: Path, kind: str, *, require_ids: bool = True) -> list[Frame]:
    masked = mask_comments(text)
    result, opened = [], None
    for match in FRAME_TOKEN.finditer(masked):
        if match[1] == "begin":
            if opened is not None:
                raise ReviewError("Nested frame environments are unsupported")
            opening_end = match.end()
            position = opening_end
            while position < len(masked) and masked[position].isspace():
                position += 1
            if position < len(masked) and masked[position] == "[":
                _, _, opening_end = group(masked, position, "[", "]")
            opened = match.start(), opening_end
        else:
            if opened is None:
                raise ReviewError("Unmatched end{frame}")
            start, opening_end = opened
            raw = text[start:match.end()]
            markers = list(MARKER.finditer(raw))
            if len(markers) > 1:
                raise ReviewError("Duplicate viewer-slide-id markers in a frame")
            slide_id = None
            if markers:
                try:
                    slide_id = str(uuid.UUID(markers[0][1]))
                except ValueError as error:
                    raise ReviewError("Invalid viewer-slide-id UUID") from error
            elif require_ids:
                raise ReviewError(f"Missing viewer-slide-id in {source.name}, frame {len(result) + 1}; run stamp")
            result.append(Frame(source, kind, len(result) + 1, start, match.end(), opening_end, raw, slide_id))
            opened = None
    if opened is not None:
        raise ReviewError("Unclosed frame environment")
    if not result and kind == "main":
        raise ReviewError(f"No frame environments found in {source}")
    return result


def plain_title_spans(raw: str) -> list[tuple[int, int]]:
    masked = mask_comments(raw)
    if not re.search(r"\\StartPlain\b", masked):
        return []
    spans = []
    for match in re.finditer(r"(?<!\\)\\node\b", masked):
        position = match.end()
        while position < len(masked) and masked[position].isspace():
            position += 1
        if position >= len(masked) or masked[position] != "[":
            continue
        start, end, position = group(masked, position, "[", "]")
        options = masked[start:end]
        size = re.search(r"\\fontsize\s*\{\s*(49|66|27)\s*\}", options)
        if not size:
            continue
        coordinate = re.match(r"\s*at\s*\(\s*([-+\d.]+)\s*,\s*([-+\d.]+)\s*\)\s*", masked[position:])
        if not coordinate:
            continue
        if size[1] == "27" and tuple(map(float, coordinate.groups())) != (480.0, -284.0):
            continue
        content_start, content_end, _ = group(masked, position + coordinate.end())
        spans.append((content_start, content_end))
    return spans


def normalized_frame(raw: str) -> str:
    replacements = []
    for match in MARKER.finditer(raw):
        end = match.end()
        if end < len(raw) and raw[end] == "\n":
            end += 1
        replacements.append((match.start(), end, ""))
    for arguments in command_arguments(raw, "StartSlide", 6):
        for number in (0, 1, 4, 5):
            start, end, _ = arguments[number]
            replacements.append((start, end, "<editable-title>" if number < 2 else "<editable-pagination>"))
    for start, end in plain_title_spans(raw):
        replacements.append((start, end, "<editable-title>"))
    result = raw
    for start, end, replacement in sorted(replacements, reverse=True):
        result = result[:start] + replacement + result[end:]
    return result


def frame_title(raw: str) -> str:
    normal = command_arguments(raw, "StartSlide", 6)
    if normal:
        start, end, _ = normal[0][0]
        return raw[start:end]
    spans = plain_title_spans(raw)
    return raw[spans[-1][0]:spans[-1][1]] if spans else "Untitled slide"


def zero_argument_macros(text: str) -> dict[str, str]:
    masked = mask_comments(text)
    result = {}
    pattern = r"\\(?:newcommand|renewcommand|providecommand)\*?\s*\{\\([A-Za-z]+)\}|\\def\s*\\([A-Za-z]+)"
    for match in re.finditer(pattern, masked):
        position = match.end()
        while position < len(masked) and masked[position].isspace():
            position += 1
        if position < len(masked) and masked[position] == "{":
            start, end, _ = group(masked, position)
            result[match[1] or match[2]] = text[start:end]
    return result


def macro_definitions(text: str) -> dict[str, str]:
    masked = mask_comments(text)
    result = {}
    pattern = r"\\(?:newcommand|renewcommand|providecommand)\*?\s*\{\\([A-Za-z]+)\}|\\def\s*\\([A-Za-z]+)"
    for match in re.finditer(pattern, masked):
        position = match.end()
        while position < len(masked) and masked[position].isspace(): position += 1
        while position < len(masked) and masked[position] == "[":
            _, _, position = group(masked, position, "[", "]")
            while position < len(masked) and masked[position].isspace(): position += 1
        # For def with parameter tokens retain them in the dependency fingerprint.
        body_position = masked.find("{", position)
        if body_position >= 0 and not masked[position:body_position].strip().replace("#", "").isdigit() and body_position != position:
            continue
        if body_position >= 0:
            start, end, _ = group(masked, body_position)
            name = match[1] or match[2]
            definition = text[match.start():end + 1]
            result[name] = result[name] + "\n% viewer-additional-definition\n" + definition if name in result else definition
    return result


def used_macros(text: str, definitions: dict[str, str]) -> dict[str, str]:
    result, pending = {}, re.findall(r"\\([A-Za-z]+)\b", text)
    while pending:
        name = pending.pop()
        if name in definitions and name not in result:
            definition = definitions[name]
            result[name] = definition
            pending.extend(re.findall(r"\\([A-Za-z]+)\b", definition))
    return result


def expand_macros(text: str, macros: dict[str, str]) -> str:
    for _ in range(20):
        changed = re.sub(r"\\([A-Za-z]+)\b", lambda match: macros.get(match[1], match[0]), text)
        if changed == text:
            return text
        text = changed
    raise ReviewError("Recursive TeX macro in asset reference")


class SlideReview:
    def __init__(self, config: ReviewConfig):
        self.config = config
        self.cache = FileCache()
        self._lock = threading.RLock()
        self._parsed: dict[Path, tuple[tuple, list[Frame]]] = {}
        self._macro_cache = None
        self._normalized = {}

    @contextmanager
    def state_guard(self):
        with self._lock:
            descriptor = os.open(self.config.state_file.parent, os.O_RDONLY)
            try:
                if fcntl:
                    fcntl.flock(descriptor, fcntl.LOCK_EX)
                yield
            finally:
                if fcntl:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                os.close(descriptor)

    def read_json(self, path: Path, *, absent: dict | None = None) -> dict:
        if not path.exists() and absent is not None:
            return json.loads(json.dumps(absent))
        try:
            value = json.loads(self.cache.text(path))
        except (OSError, UnicodeError, ValueError) as error:
            raise ReviewError(f"Cannot read review metadata: {self.config.name(path)}") from error
        if not isinstance(value, dict):
            raise ReviewError("Review metadata must be a JSON object")
        return value

    @staticmethod
    def atomic_json(path: Path, value: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".slide-review-", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(value, stream, ensure_ascii=False, indent=2)
                stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)

    def frames(self, *, require_ids: bool = True) -> list[Frame]:
        result = []
        for path, kind in [(self.config.main_source, "main"), (self.config.backup_source, "backup")]:
            signature = identity(path)
            cached = self._parsed.get(path)
            if not require_ids or not cached or cached[0] != signature:
                parsed = parse_frames(self.cache.text(path), path, kind, require_ids=require_ids)
                if require_ids:
                    self._parsed[path] = signature, parsed
            else:
                parsed = cached[1]
            result.extend(parsed)
        ids = [frame.slide_id for frame in result if frame.slide_id]
        if len(ids) != len(set(ids)):
            raise ReviewError("Duplicate viewer-slide-id across frames")
        return result

    def shared(self) -> dict[str, str]:
        return {self.config.name(path): self.cache.sha(path) for path in self.config.shared_files}

    def resolve_asset(self, value: str, source: Path) -> Path:
        value = value.strip()
        if not value or any(char in value for char in "\\#{}"):
            raise ReviewError(f"Unresolved TeX asset reference: {value}")
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
            raise ReviewError("Remote asset references cannot be frozen")
        original = Path(value)
        candidates = [original] if original.is_absolute() else [source.parent / original, source.parent.parent / original,
                                                                              self.config.root / original, self.config.asset_root / original]
        for candidate in candidates:
            for path in ([candidate] if candidate.suffix else [candidate, *(candidate.with_suffix(suffix) for suffix in (".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg", ".gif", ".tex"))]):
                if path.is_file():
                    return path.resolve()
        raise ReviewError(f"Referenced asset is missing: {value}")

    def macros(self) -> tuple[dict[str, str], dict[str, str]]:
        paths = (*self.config.shared_files, self.config.main_source, self.config.backup_source)
        signature = tuple((path, identity(path)) for path in paths)
        if self._macro_cache is None or self._macro_cache[0] != signature:
            text = "\n".join(self.cache.text(path) for path in paths)
            self._macro_cache = signature, zero_argument_macros(text), macro_definitions(text)
            self._normalized.clear()
        return self._macro_cache[1], self._macro_cache[2]

    def assets(self, frame: Frame) -> dict[str, str]:
        macros, definitions = self.macros()
        result, visited = {}, set()
        def collect(text: str, source: Path, depth: int = 0):
            if depth > 10:
                raise ReviewError("Recursive TeX asset include")
            for asset_command, count in [("includegraphics", 1), ("includepdf", 1), ("input", 1), ("include", 1), ("animategraphics", 4)]:
                for arguments in command_arguments(text, asset_command, count):
                    refs = arguments if count == 1 else arguments[1:]
                    for start, end, _ in refs:
                        if any("% viewer-additional-definition" in definition for definition in used_macros(text[start:end], definitions).values()):
                            raise ReviewError("Ambiguous redefined macro in an asset path; use a literal reference")
            text = expand_macros(text, macros)
            for command in ("includegraphics", "includepdf", "input", "include"):
                for arguments in command_arguments(text, command, 1):
                    start, end, _ = arguments[0]
                    path = self.resolve_asset(text[start:end], source)
                    result[self.config.name(path)] = self.cache.sha(path)
                    if command in {"input", "include"} and path not in visited:
                        visited.add(path); collect(self.cache.text(path), path, depth + 1)
            for arguments in command_arguments(text, "animategraphics", 4):
                values = [text[start:end].strip() for start, end, _ in arguments]
                prefix, first, last = values[1:]
                if not first.isdigit() or not last.isdigit() or int(last) < int(first) or int(last) - int(first) > 10000:
                    raise ReviewError("Unresolved animategraphics frame range")
                padding = len(first) if len(first) > 1 and first.startswith("0") else 0
                for number in range(int(first), int(last) + 1):
                    path = self.resolve_asset(prefix + str(number).zfill(padding), source)
                    result[self.config.name(path)] = self.cache.sha(path)
            for match in re.finditer(r"\btimeline\s*=\s*(\{[^}]*\}|[^,\]\s]+)", mask_comments(text)):
                value = match[1].strip("{}")
                path = self.resolve_asset(value, source)
                result[self.config.name(path)] = self.cache.sha(path)
        collect(frame.raw, frame.source)
        # Referenced parameterized asset helpers are parsed conservatively too;
        # unresolved #arguments fail instead of allowing an untracked figure.
        for definition in used_macros(normalized_frame(frame.raw), definitions).values():
            if re.search(r"\\(?:includegraphics|animategraphics|includepdf|input|include)\b", definition):
                collect(definition, frame.source)
        return result

    def entry(self, frame: Frame, physical_page: int) -> dict:
        _, definitions = self.macros()
        if frame.raw not in self._normalized:
            normalized = normalized_frame(frame.raw)
            dependencies = used_macros(normalized, definitions)
            protected = digest(normalized + "\n% macro-dependencies\n" + json.dumps(dependencies, sort_keys=True))
            self._normalized[frame.raw] = protected, frame_title(frame.raw)
        protected, title = self._normalized[frame.raw]
        return {"page": physical_page, "slide_id": frame.slide_id, "label": frame.label, "group": frame.group,
                "source": self.config.name(frame.source), "source_number": frame.number,
                "title": title, "raw_frame_sha256": digest(frame.raw),
                "protected_sha256": protected, "assets": self.assets(frame), "shared_files": self.shared()}

    def entries(self) -> list[dict]:
        return [self.entry(frame, number) for number, frame in enumerate(self.frames(), 1)]

    def locked_conflicts(self, state: dict, entries: list[dict]) -> list[str]:
        by_id = {entry["slide_id"]: entry for entry in entries}
        conflicts = []
        for slide_id, baseline in state.get("slide_locks", {}).items():
            if not baseline.get("locked"):
                continue
            current = by_id.get(slide_id)
            if current is None:
                conflicts.append(f"Locked slide is missing: {slide_id}")
            elif any(current.get(key) != baseline.get(key) for key in ("protected_sha256", "assets", "shared_files")):
                conflicts.append(f"Protected content changed on slide {current['label']} ({slide_id})")
        return conflicts

    @staticmethod
    def require_initialized(state: dict) -> None:
        if state.get("slide_review_schema") != SCHEMA or not isinstance(state.get("slide_locks"), dict):
            raise ReviewError("Slide review is not initialized; run the init command before checking or publishing")
        revision = state.get("review_revision")
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
            raise ReviewError("Invalid slide review revision")

    def check(self) -> dict:
        with self.state_guard():
            state = self.read_json(self.config.state_file)
            self.require_initialized(state)
            entries = self.entries()
            conflicts = self.locked_conflicts(state, entries)
            if conflicts:
                raise ReviewError("; ".join(conflicts))
            return {"status": "PASS", "frames": len(entries), "locked": sum(bool(item.get("locked")) for item in state.get("slide_locks", {}).values()),
                    "review_revision": state.get("review_revision", 0), "allowed": ALLOWED}

    def stamp(self) -> int:
        frames = self.frames(require_ids=False)
        count = 0
        for source in (self.config.main_source, self.config.backup_source):
            text = self.cache.text(source)
            ending = "\r\n" if "\r\n" in text else "\n"
            for frame in reversed([frame for frame in frames if frame.source == source and not frame.slide_id]):
                position = frame.opening_end
                marker = ending + "% viewer-slide-id: " + str(uuid.uuid4())
                if not text[position:].startswith(("\n", "\r\n")):
                    marker += ending
                text = text[:position] + marker + text[position:]
                count += 1
            if text != self.cache.text(source):
                source.write_text(text, encoding="utf-8")
        self.frames()
        return count

    @staticmethod
    def update_views(state: dict, entries: list[dict]) -> None:
        previous_main = state.get("slides", {})
        previous_backup = state.get("backup_slides", {})
        existing = {value.get("viewer_slide_id"): value for values in (previous_main, previous_backup) for value in values.values() if isinstance(value, dict) and value.get("viewer_slide_id")}
        main, backup, frozen_main, frozen_backup = {}, {}, [], []
        for entry in entries:
            number = str(entry["source_number"])
            previous = existing.get(entry["slide_id"])
            if previous is None and not state.get("slide_review_schema"):
                previous = (previous_main if entry["group"] == "main" else previous_backup).get(number if entry["group"] == "main" else entry["label"], {})
            record = dict(previous or {})
            record.update(viewer_slide_id=entry["slide_id"], title=entry["title"], current_frame_sha256=entry["raw_frame_sha256"])
            locked = bool(state.get("slide_locks", {}).get(entry["slide_id"], {}).get("locked"))
            record["status"] = "frozen" if locked else ("awaiting_user_review" if record.get("status") == "frozen" else record.get("status", "awaiting_user_review"))
            if locked:
                old = record.get("permitted_changes", [])
                if "previous_permitted_changes" not in record and old:
                    record["previous_permitted_changes"] = old
                record["permitted_changes"] = ["Slide and section titles; page number and total counter only"]
            if entry["group"] == "main":
                main[number] = record
                if locked: frozen_main.append(entry["source_number"])
            else:
                backup[entry["label"]] = record
                if locked: frozen_backup.append(entry["label"])
        for key, value in previous_main.items():
            if not key.isdigit(): main[key] = value
        current_ids = {entry["slide_id"] for entry in entries}
        for kind, values in [("main", previous_main), ("backup", previous_backup)]:
            for key, value in values.items():
                if isinstance(value, dict) and value.get("viewer_slide_id") and value["viewer_slide_id"] not in current_ids:
                    state.setdefault("orphaned_slide_reviews", {})[value["viewer_slide_id"]] = value
        state.update(slides=main, backup_slides=backup, frozen_slides=frozen_main, frozen_backup_slides=frozen_backup)

    def _publication(self, pdf_sha256: str) -> dict:
        publication = self.read_json(self.config.publication_file)
        if publication.get("PDF_sha256") != pdf_sha256:
            raise ReviewError("Slide review map does not match the displayed PDF; publish the matching review snapshot", code="SLIDE_PUBLICATION_MISMATCH")
        if not isinstance(publication.get("slides"), list):
            raise ReviewError("Slide publication map is invalid")
        return publication

    def _source_matches(self, baseline: dict) -> tuple[bool, str | None]:
        try:
            frames = {frame.slide_id: (number, frame) for number, frame in enumerate(self.frames(), 1)}
            if baseline["slide_id"] not in frames:
                return False, "The published slide is missing from the current source"
            number, frame = frames[baseline["slide_id"]]
            current = self.entry(frame, number)
            matches = all(current.get(key) == baseline.get(key) for key in ("protected_sha256", "assets", "shared_files"))
            return matches, None if matches else "Current source or referenced figures differ from the displayed approved snapshot"
        except (ReviewError, OSError, UnicodeError) as error:
            return False, str(error)

    def _status(self, page: int, pdf_sha256: str, state: dict, publication: dict) -> dict:
        if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= len(publication["slides"]):
            raise ReviewError("Page is outside the published slide map", status=400, code="INVALID_REVIEW_PAGE")
        entry = publication["slides"][page - 1]
        baseline = state.get("slide_locks", {}).get(entry["slide_id"], {})
        locked = bool(baseline.get("locked"))
        source_baseline = dict(baseline, slide_id=entry["slide_id"]) if locked else entry
        matches, warning = self._source_matches(source_baseline)
        result = {"enabled": True, "mode": "slide", "page": page, "slide_id": entry["slide_id"], "label": entry["label"], "locked": locked,
                  "allowed": ALLOWED, "review_revision": state.get("review_revision", 0), "source_matches": matches}
        if warning:
            result["warning"] = warning
        return result

    def statuses(self, pdf_sha256: str, *, pages: list[int] | None = None) -> dict:
        """Use the original publication and approval records for page controls."""
        with self.state_guard():
            publication = self._publication(pdf_sha256)
            state = self.read_json(self.config.state_file)
            self.require_initialized(state)
            numbers = pages if pages is not None else range(1, len(publication["slides"]) + 1)
            statuses = [self._status(page, pdf_sha256, state, publication) for page in numbers]
            return {"enabled": True, "mode": "slide", "review_revision": state.get("review_revision", 0),
                    "page_count": len(publication["slides"]), "pages": statuses,
                    "locked_pages": [item["page"] for item in statuses if item["locked"]]}

    def status(self, page: int, pdf_sha256: str, *, preferred_slide_id: str | None = None) -> dict:
        with self.state_guard():
            publication = self._publication(pdf_sha256)
            state = self.read_json(self.config.state_file)
            self.require_initialized(state)
            if preferred_slide_id:
                page = next((number for number, entry in enumerate(publication["slides"], 1)
                             if entry["slide_id"] == preferred_slide_id), page)
            return self._status(page, pdf_sha256, state, publication)

    def toggle(self, page: int, pdf_sha256: str, locked: bool, expected_review_revision: int | None = None) -> dict:
        if not isinstance(locked, bool):
            raise ReviewError("locked must be true or false", status=400)
        with self.state_guard():
            publication = self._publication(pdf_sha256)
            state = self.read_json(self.config.state_file)
            self.require_initialized(state)
            revision = state.get("review_revision", 0)
            if expected_review_revision is not None and (not isinstance(expected_review_revision, int) or isinstance(expected_review_revision, bool) or expected_review_revision != revision):
                raise ReviewError("Slide review changed in another window; reload its current state", code="SLIDE_REVIEW_REVISION_MISMATCH")
            status = self._status(page, pdf_sha256, state, publication)
            if status["locked"] == locked:
                return status
            entry = publication["slides"][page - 1]
            previous = state.setdefault("slide_locks", {}).get(entry["slide_id"])
            baseline = dict(entry) if locked else dict(previous or entry)
            baseline.update(locked=locked, allowed=ALLOWED, updated=now(), publication_PDF_sha256=publication["PDF_sha256"])
            state["slide_locks"][entry["slide_id"]] = baseline
            state["review_revision"] = revision + 1
            state.setdefault("review_history", []).append({"at": now(), "action": "lock" if locked else "unlock", "slide_id": entry["slide_id"], "page": page, "label": entry["label"], "review_revision": revision + 1, "previous": previous})
            self.update_views(state, publication["slides"])
            self.atomic_json(self.config.state_file, state)
            return self._status(page, pdf_sha256, state, publication)

    def initialize(self, pdf: Path) -> dict:
        self.validate_pdf(pdf)
        self.config.state_file.parent.mkdir(parents=True, exist_ok=True)
        with self.state_guard():
            state = self.read_json(self.config.state_file, absent={"slides": {}, "frozen_slides": []})
            if not state.get("slide_review_schema"):
                originals = self.frames(require_ids=False)
                main = [frame for frame in originals if frame.group == "main"]
                for number in state.get("frozen_slides", []):
                    if not isinstance(number, int) or not 1 <= number <= len(main):
                        raise ReviewError("Legacy frozen slide is absent")
                    frame = main[number - 1]
                    approval = state.get("slides", {}).get(str(number), {})
                    approved = approval.get("frame_sha256")
                    stripped = re.sub(r"(?m)^[ \t]*%[ \t]*viewer-slide-id:[^\r\n]*(?:\r?\n|$)", "", frame.raw)
                    if not approved or (digest(frame.raw) != approved and digest(stripped) != approved):
                        raise ReviewError(f"Legacy frozen slide {number} no longer matches its approval hash")
                    referenced = self.assets(frame)
                    for name, expected in approval.get("asset_sha256", {}).items():
                        matches = [value for path, value in referenced.items() if path == name or Path(path).name == Path(name).name]
                        if len(matches) != 1 or matches[0] != expected:
                            raise ReviewError(f"Legacy approved figure changed or is ambiguous: {name}")
                legacy_frozen = list(state.get("frozen_slides", []))
            else:
                legacy_frozen = []
            stamped = self.stamp()
            entries = self.entries()
            state.setdefault("slide_locks", {})
            for entry in entries:
                if entry["group"] == "main" and entry["source_number"] in legacy_frozen:
                    state["slide_locks"][entry["slide_id"]] = dict(entry, locked=True, allowed=ALLOWED, updated=now(), imported_legacy_approval=True)
            conflicts = self.locked_conflicts(state, entries)
            if conflicts:
                raise ReviewError("; ".join(conflicts))
            state.setdefault("review_history", []).append({"at": now(), "action": "initialize", "previous_policy": state.get("policy"), "imported_frozen_slides": legacy_frozen})
            self.update_views(state, entries)
            state.update(slide_review_schema=SCHEMA, review_revision=state.get("review_revision", 0) + 1,
                         policy="A lock protects slide body, layout, source links, figures and shared preamble. Slide/section titles and page/total counters remain editable. Stable viewer-slide-id identifies the slide across moves.")
            self.atomic_json(self.config.state_file, state)
            publication = self._write_publication(pdf, entries, state["review_revision"])
            return {"status": "PASS", "stamped": stamped, "review_revision": state["review_revision"], "pages": len(entries), "PDF_sha256": publication["PDF_sha256"]}

    @staticmethod
    def validate_pdf(pdf: Path) -> bytes:
        if pdf.stat().st_size > 256 * 1024 * 1024:
            raise ReviewError("Publication PDF exceeds size limit")
        data = pdf.read_bytes()
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
            raise ReviewError("Publication PDF is incomplete")
        return data

    def _write_publication(self, pdf: Path, entries: list[dict], review_revision: int) -> dict:
        data = self.validate_pdf(pdf)
        publication = {"version": SCHEMA, "PDF_sha256": digest(data), "published_at": now(), "review_revision": review_revision,
                       "one_frame_per_page": True, "slides": entries}
        self.atomic_json(self.config.publication_file, publication)
        return publication

    def publish(self, pdf: Path) -> dict:
        self.validate_pdf(pdf)
        with self.state_guard():
            state = self.read_json(self.config.state_file)
            self.require_initialized(state)
            entries = self.entries()
            conflicts = self.locked_conflicts(state, entries)
            if conflicts:
                raise ReviewError("; ".join(conflicts))
            self.update_views(state, entries)
            state["review_revision"] = state.get("review_revision", 0) + 1
            state.setdefault("review_history", []).append({"at": now(), "action": "publish", "review_revision": state["review_revision"]})
            self.atomic_json(self.config.state_file, state)
            publication = self._write_publication(pdf, entries, state["review_revision"])
            return {"status": "PASS", "pages": len(entries), "review_revision": state["review_revision"], "PDF_sha256": publication["PDF_sha256"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "stamp", "check", "publish", "snapshot"])
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--doc", default="presentation")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--pdf", type=Path)
    args = parser.parse_args()
    try:
        try:
            from .catalog import Catalog
        except ImportError:
            from catalog import Catalog
        document = Catalog(args.catalog, args.root).document(args.doc)
        if document.slide_review is None:
            raise ReviewError("Slide review is not configured for this document")
        service = SlideReview(ReviewConfig.from_mapping(document.slide_review, args.root))
        if args.command == "init": result = service.initialize(args.pdf or document.absolute_path)
        elif args.command == "stamp": result = {"status": "PASS", "stamped": service.stamp()}
        elif args.command == "check": result = service.check()
        else: result = service.publish(args.pdf or document.absolute_path)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ReviewError, OSError, UnicodeError) as error:
        parser.exit(1, f"Slide review failed: {error}\n")


if __name__ == "__main__":
    main()

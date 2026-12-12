"""Explicit local document registry; no directory browsing or document execution."""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from pathlib import Path
import json
import os
import re
import tempfile
import threading
import uuid

SCHEMA_VERSION = 1
MAX_REMOVED = 20
MAX_CATALOG_BYTES = 1024 * 1024
RESTORE_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
KINDS = frozenset({"pdf", "image", "text", "html", "download"})
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")
TEXT_SUFFIXES = frozenset({
    ".txt", ".md", ".markdown", ".tex", ".bib", ".json", ".yaml", ".yml",
    ".toml", ".csv", ".tsv", ".log", ".py", ".cc", ".cpp", ".h", ".hpp",
    ".js", ".mjs", ".css", ".xml", ".ini", ".sh", ".rst",
})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".bmp", ".ico"})


class CatalogError(ValueError):
    """Invalid registry or registration request."""


def infer_kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in {".html", ".htm"}:
        return "html"
    if suffix in TEXT_SUFFIXES:
        return "text"
    return "download"


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    path: str
    absolute_path: Path
    kind: str
    pdf_scripting: bool = False
    version_file: str | None = None
    absolute_version_file: Path | None = None
    version_key: str = "revision"
    slide_review: dict | None = None

    def public(self) -> dict:
        try:
            available = self.absolute_path.is_file()
        except OSError:
            available = False
        result = {"id": self.id, "title": self.title, "path": self.path,
                  "kind": self.kind, "available": available,
                  "pdf_scripting": self.pdf_scripting, "review_enabled": self.kind == "pdf",
                  "review_mode": ("slide" if self.slide_review is not None else "page") if self.kind == "pdf" else None}
        if self.version_file is not None:
            result.update(version_file=self.version_file, version_key=self.version_key)
        return result


class Catalog:
    """Reload the registry on reads and atomically append explicit selections."""

    def __init__(self, path: Path | str, root: Path | str):
        self.path = Path(path).expanduser().resolve()
        self.root = Path(root).expanduser().resolve()
        self._lock = threading.RLock()

    def _document(self, entry: dict) -> Document:
        if not isinstance(entry, dict):
            raise CatalogError("Every document must be an object")
        identifier = entry.get("id")
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            raise CatalogError("Document id must contain only letters, digits, _, . or -")
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            raise CatalogError("Document title must contain 1 to 200 characters")
        source = entry.get("path")
        if not isinstance(source, str) or not source.strip() or len(source) > 4096 or "\x00" in source:
            raise CatalogError("A local document path is required")
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", source):
            raise CatalogError("Only local paths are supported")
        candidate = Path(source).expanduser()
        try:
            absolute = (candidate if candidate.is_absolute() else self.root / candidate).resolve()
        except (OSError, RuntimeError) as error:
            raise CatalogError("Cannot resolve the selected local path") from error
        kind = entry.get("kind") or infer_kind(absolute)
        if not isinstance(kind, str) or kind not in KINDS:
            raise CatalogError("Unsupported preview kind")
        scripting = entry.get("pdf_scripting", False)
        if not isinstance(scripting, bool):
            raise CatalogError("pdf_scripting must be true or false")
        version_file = entry.get("version_file")
        absolute_version_file = None
        version_key = entry.get("version_key", "revision")
        if not isinstance(version_key, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", version_key):
            raise CatalogError("version_key must be a simple top-level JSON key, at most 100 characters")
        if version_file is not None:
            if not isinstance(version_file, str) or not version_file.strip() or len(version_file) > 4096 or "\x00" in version_file:
                raise CatalogError("version_file must be a local JSON path")
            if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", version_file):
                raise CatalogError("Only local version metadata paths are supported")
            candidate_version = Path(version_file).expanduser()
            try:
                absolute_version_file = (candidate_version if candidate_version.is_absolute() else self.root / candidate_version).resolve()
            except (OSError, RuntimeError) as error:
                raise CatalogError("Cannot resolve the selected version metadata path") from error
        review = entry.get("slide_review")
        if review is not None:
            if kind != "pdf":
                raise CatalogError("Slide review is supported for PDF documents only")
            try:
                try:
                    from .slide_review import ReviewConfig, ReviewError
                except ImportError:
                    from slide_review import ReviewConfig, ReviewError
                ReviewConfig.from_mapping(review, self.root)
            except ReviewError as error:
                raise CatalogError(str(error)) from error
        return Document(identifier, title.strip(), source, absolute, kind, scripting,
                        version_file, absolute_version_file, version_key, review)

    def _validate(self, value: dict) -> tuple[str | None, list[Document]]:
        if not isinstance(value, dict) or value.get("version") != SCHEMA_VERSION:
            raise CatalogError("Catalog version must be 1")
        entries = value.get("documents")
        if not isinstance(entries, list):
            raise CatalogError("Catalog documents must be an array")
        documents = [self._document(entry) for entry in entries]
        identifiers = [document.id for document in documents]
        if len(set(identifiers)) != len(identifiers):
            raise CatalogError("Document ids must be unique")
        default = value.get("default_document", "presentation")
        if not documents:
            if default is not None:
                raise CatalogError("An empty catalog must have default_document null")
        elif not isinstance(default, str) or default not in identifiers:
            raise CatalogError("default_document must name a registered document")
        removed = value.get("recently_removed", [])
        if not isinstance(removed, list) or len(removed) > MAX_REMOVED:
            raise CatalogError("recently_removed must contain at most 20 records")
        tokens = set()
        for record in removed:
            if not isinstance(record, dict) or set(record) != {"document", "token", "position", "was_default"}:
                raise CatalogError("Invalid removed document record")
            token = record["token"]
            if not isinstance(token, str) or not RESTORE_TOKEN.fullmatch(token) or token in tokens:
                raise CatalogError("Invalid or duplicate restore token")
            tokens.add(token)
            position = record["position"]
            if isinstance(position, bool) or not isinstance(position, int) or position < 0:
                raise CatalogError("Removed document position must be a nonnegative integer")
            if not isinstance(record["was_default"], bool):
                raise CatalogError("Removed document default state must be boolean")
            self._document(record["document"])
        return default, documents

    def read(self) -> dict:
        with self._lock:
            try:
                if self.path.stat().st_size > MAX_CATALOG_BYTES:
                    raise CatalogError("Catalog is too large")
                value = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise CatalogError("Cannot read document catalog") from error
            self._validate(value)
            return value

    def entries(self) -> tuple[str | None, list[Document]]:
        return self._validate(self.read())

    def _write(self, value: dict) -> None:
        """Validate and atomically replace only the catalog, preserving extras."""
        self._validate(value)
        content = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
        if len(content.encode("utf-8")) > MAX_CATALOG_BYTES:
            raise CatalogError("Catalog is too large")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".catalog-", suffix=".json", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def remove(self, identifier: str) -> dict:
        """Remove a list entry, keeping its file and complete metadata intact."""
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            raise CatalogError("Supply a valid document id")
        with self._lock:
            value = self.read()
            for position, entry in enumerate(value["documents"]):
                if entry["id"] == identifier:
                    break
            else:
                raise KeyError(identifier)
            record = {"document": value["documents"].pop(position),
                      "token": uuid.uuid4().hex, "position": position,
                      "was_default": value.get("default_document", "presentation") == identifier}
            if record["was_default"]:
                remaining = value["documents"]
                value["default_document"] = remaining[min(position, len(remaining)-1)]["id"] if remaining else None
            value["recently_removed"] = (value.get("recently_removed", []) + [record])[-MAX_REMOVED:]
            self._write(value)
            return deepcopy(record)

    def restore(self, token: str) -> Document:
        """Consume a removal token and restore its original list entry."""
        if not isinstance(token, str) or not RESTORE_TOKEN.fullmatch(token):
            raise CatalogError("Supply a valid restore token")
        with self._lock:
            value = self.read()
            removed = value.get("recently_removed", [])
            for position, record in enumerate(removed):
                if record["token"] == token:
                    break
            else:
                raise KeyError(token)
            proposed = self._document(record["document"])
            default, documents = self._validate(value)
            if any(existing.id == proposed.id and existing.absolute_path != proposed.absolute_path for existing in documents):
                raise CatalogError("Document id is already registered for another path")
            existing = next((document for document in documents if document.absolute_path == proposed.absolute_path), None)
            if existing is None:
                value["documents"].insert(min(record["position"], len(documents)), record["document"])
                restored = proposed
            else:
                restored = existing
            if record["was_default"] or default is None:
                value["default_document"] = restored.id
            removed.pop(position)
            self._write(value)
            return restored

    def document(self, identifier: str | None = None) -> Document:
        default, documents = self.entries()
        identifier = identifier or default
        for document in documents:
            if document.id == identifier:
                return document
        raise KeyError(identifier)

    def register(self, path: str, title: str | None = None,
                 document_id: str | None = None, *, kind: str | None = None,
                 pdf_scripting: bool = False, version_file: str | None = None,
                 version_key: str = "revision") -> tuple[Document, bool]:
        """Append a selection without copying or modifying the selected file."""
        with self._lock:
            value = self.read()
            _, documents = self._validate(value)
            if not isinstance(path, str) or not path.strip():
                raise CatalogError("A local document path is required")
            proposed = {"id": document_id or "document-" + uuid.uuid4().hex[:12],
                        "title": title or Path(path).name, "path": path,
                        "pdf_scripting": pdf_scripting}
            if kind is not None:
                proposed["kind"] = kind
            if version_file is not None:
                proposed.update(version_file=version_file, version_key=version_key)
            document = self._document(proposed)
            if document.absolute_path.exists() and not document.absolute_path.is_file():
                raise CatalogError("Select a file, not a directory")
            for existing in documents:
                if existing.absolute_path == document.absolute_path:
                    return existing, False
                if existing.id == document.id:
                    raise CatalogError("Document id is already registered")
            # Keep project paths portable; explicit external selections stay absolute.
            try:
                proposed["path"] = str(document.absolute_path.relative_to(self.root))
            except ValueError:
                proposed["path"] = str(document.absolute_path)
            if document.absolute_version_file is not None:
                try:
                    proposed["version_file"] = str(document.absolute_version_file.relative_to(self.root))
                except ValueError:
                    proposed["version_file"] = str(document.absolute_version_file)
            value["documents"].append(proposed)
            if not documents:
                value["default_document"] = proposed["id"]
            self._write(value)
            return self._document(proposed), True

"""Persistent locks for ordinary PDF pages and a read-only agent check.

Ordinary PDF pages are identified by their one-based physical position. A lock
protects the entire page, including resources, annotations and shared rendering
defaults. Moving/inserting pages before a locked position is a conflict, rather
than an instruction to silently move or replace its approval. Fingerprints are
conservative: changed stream encoding or fonts may require explicit re-review.
Existing source-aware presentation locks retain their own implementation.
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
import threading

try:
    from .slide_review import ReviewError
except ImportError:
    from slide_review import ReviewError

try:
    import fcntl
except ImportError:
    fcntl = None

SCHEMA = 1
MAX_PDF_BYTES = 128 * 1024 * 1024
MAX_STATE_BYTES = 4 * 1024 * 1024
MAX_PAGES = 10000
MAX_HASHES = 256
HEX = re.compile(r"[0-9a-f]{64}\Z")
POLICY = "The complete locked PDF page must remain unchanged; explicitly unlock it before editing."


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _problem(message, *, code="PAGE_REVIEW_CONFLICT", status=409):
    return ReviewError(message, code=code, status=status)


def _pypdf():
    try:
        from pypdf import PdfReader
        from pypdf import generic
        return PdfReader, generic
    except ImportError as error:
        raise _problem("PDF page locks require pypdf; install the reader's PDF dependency", code="PAGE_REVIEW_DEPENDENCY", status=503) from error


def _reader(data: bytes):
    PdfReader, _ = _pypdf()
    try:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("Password-protected PDF")
        count = len(reader.pages)
        if not 1 <= count <= MAX_PAGES:
            raise ValueError("PDF page count is outside the review limit")
        return reader
    except Exception as error:
        raise _problem("Cannot read PDF pages for review", code="INVALID_REVIEW_PDF", status=422) from error


class _PageFingerprint:
    """Hash the PDF object graph without retaining decoded image/font buffers.

    Indirect object numbers and the page-tree parent are serialization details.
    Raw stream bytes plus their filter parameters are protected conservatively;
    streams are never decoded just to show a lock button.
    """
    def __init__(self, reader):
        self.reader = reader
        _, self.g = _pypdf()
        self.page_refs = {(page.indirect_reference.idnum, page.indirect_reference.generation): number
                          for number, page in enumerate(reader.pages, 1) if page.indirect_reference is not None}
        self.memo = {}
        self.visited = 0
        self.stream_bytes = 0

    @staticmethod
    def _value(tag, chunks=()):
        value = hashlib.sha256(tag.encode("ascii") + b"\0")
        for chunk in chunks:
            value.update(len(chunk).to_bytes(8, "big")); value.update(chunk)
        return value.digest()

    def _hash(self, value, stack=(), *, page_root=False):
        g = self.g
        if len(stack) > 80:
            raise _problem("PDF page review object graph is too deep", code="REVIEW_PDF_LIMIT", status=422)
        if isinstance(value, g.IndirectObject):
            page = self.page_refs.get((value.idnum, value.generation))
            if page is not None and not page_root:
                return self._value("page-reference", [str(page).encode()])
            value = value.get_object()
            if value is None:
                raise _problem("Unresolved indirect object in PDF page", code="INVALID_REVIEW_PDF", status=422)
        if value is None or isinstance(value, g.NullObject): return self._value("null")
        if isinstance(value, g.BooleanObject): return self._value("bool", [b"1" if value.value else b"0"])
        if isinstance(value, g.NameObject): return self._value("name", [str(value).encode("utf-8")])
        if isinstance(value, g.TextStringObject): return self._value("text", [str(value).encode("utf-8")])
        if isinstance(value, (bytes, g.ByteStringObject)): return self._value("bytes", [bytes(value)])
        if isinstance(value, (int, float)): return self._value("number", [repr(float(value) if isinstance(value, float) else int(value)).encode("ascii")])
        if isinstance(value, str): return self._value("string", [value.encode("utf-8")])
        identity = id(value)
        if identity in stack:
            return self._value("cycle", [str(len(stack) - stack.index(identity)).encode()])
        if identity in self.memo:
            return self.memo[identity][1]
        self.visited += 1
        if self.visited > 250000:
            raise _problem("PDF page review object graph exceeds the review limit", code="REVIEW_PDF_LIMIT", status=422)
        stack = (*stack, identity)
        if isinstance(value, (g.DictionaryObject, dict)):
            is_page = str(value.get("/Type", "")) == "/Page"
            if is_page and not page_root:
                # A direct page back-reference should not drag the entire PDF
                # into the page graph. Unknown references cannot be approved.
                reference = getattr(value, "indirect_reference", None)
                page = self.page_refs.get((reference.idnum, reference.generation)) if reference else None
                if page is None:
                    raise _problem("Unresolved page reference in review graph", code="INVALID_REVIEW_PDF", status=422)
                return self._value("page-reference", [str(page).encode()])
            items = []
            for key in sorted(value, key=str):
                # Omit only the page-tree parent. Annotation /P references are
                # encoded as stable page positions, while field parents remain.
                if is_page and key == "/Parent": continue
                if isinstance(value, g.StreamObject) and key == "/Length": continue
                item = dict.__getitem__(value, key)
                items.extend([str(key).encode("utf-8"), self._hash(item, stack)])
            if isinstance(value, g.StreamObject):
                data = value._data
                if not isinstance(data, bytes):
                    raise _problem("Cannot read PDF stream for review", code="INVALID_REVIEW_PDF", status=422)
                self.stream_bytes += len(data)
                if self.stream_bytes > 2 * MAX_PDF_BYTES:
                    raise _problem("PDF review stream budget exceeded", code="REVIEW_PDF_LIMIT", status=422)
                items.append(data)
            result = self._value("stream" if isinstance(value, g.StreamObject) else "dictionary", items)
        elif isinstance(value, (g.ArrayObject, list, tuple)):
            result = self._value("array", [self._hash(item, stack) for item in value])
        else:
            raise _problem("Unsupported PDF object in review graph", code="INVALID_REVIEW_PDF", status=422)
        # Keep the object alive for this request, so temporary shared-default
        # dictionaries cannot be garbage-collected and reuse a memoized id.
        self.memo[identity] = (value, result)
        return result

    def page(self, number):
        # Shared defaults can change page rendering without a page-local edit.
        root = self.reader.root_object
        shared = {}
        for key in ("/OCProperties", "/OutputIntents", "/NeedsRendering", "/Names", "/Dests", "/OpenAction", "/AA"):
            if key in root: shared[key] = root.raw_get(key)
        if "/AcroForm" in root:
            form = root["/AcroForm"]
            shared["/AcroForm"] = {key: form.raw_get(key) for key in ("/DA", "/DR", "/NeedAppearances", "/Q", "/XFA", "/CO") if key in form}
        return self._value("page-review-v1", [self._hash(self.reader.pages[number - 1], page_root=True), self._hash(shared)]).hex()


class PageReview:
    def __init__(self, state_directory: Path | str, document_path: Path | str):
        self.directory = Path(state_directory).expanduser().resolve()
        self.document_path = Path(document_path).expanduser().resolve()
        self.document_key = digest(os.fsencode(self.document_path))
        self.state_file = self.directory / (self.document_key + ".json")
        self._lock = threading.RLock()
        # Only scalar counts and digests survive a request, never PDF readers,
        # document bytes, decoded resources or an unbounded per-version cache.
        self._counts = OrderedDict()
        self._hashes = OrderedDict()

    @contextmanager
    def state_guard(self, *, create=False):
        with self._lock:
            if create:
                self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.directory.exists():
                yield
                return
            descriptor = os.open(self.directory, os.O_RDONLY)
            try:
                if fcntl: fcntl.flock(descriptor, fcntl.LOCK_EX)
                yield
            finally:
                if fcntl: fcntl.flock(descriptor, fcntl.LOCK_UN)
                os.close(descriptor)

    def _state(self):
        if not self.state_file.exists():
            return {"version": SCHEMA, "fingerprint_schema": SCHEMA, "document_key": self.document_key,
                    "review_revision": 0, "pages": {}, "history": []}
        try:
            if self.state_file.stat().st_size > MAX_STATE_BYTES: raise ValueError("Oversized state")
            state = json.loads(self.state_file.read_bytes())
            if not isinstance(state, dict) or state.get("version") != SCHEMA or state.get("fingerprint_schema") != SCHEMA or state.get("document_key") != self.document_key:
                raise ValueError("Wrong schema or identity")
            revision = state.get("review_revision")
            if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0: raise ValueError("Invalid revision")
            records = state.get("pages")
            if not isinstance(records, dict) or len(records) > MAX_PAGES: raise ValueError("Invalid page records")
            for number, record in records.items():
                if not number.isdigit() or str(int(number)) != number or not 1 <= int(number) <= MAX_PAGES: raise ValueError("Invalid page identity")
                if not isinstance(record, dict) or not isinstance(record.get("locked"), bool): raise ValueError("Invalid lock")
                if not isinstance(record.get("page_sha256"), str) or not HEX.fullmatch(record["page_sha256"]): raise ValueError("Invalid baseline")
                if not isinstance(record.get("PDF_sha256"), str) or not HEX.fullmatch(record["PDF_sha256"]): raise ValueError("Invalid PDF binding")
            if not isinstance(state.get("history"), list): raise ValueError("Invalid history")
            return state
        except (OSError, ValueError, UnicodeError) as error:
            raise _problem("Cannot read PDF page lock state; existing decisions must be recovered before editing", code="PAGE_REVIEW_STATE_UNAVAILABLE", status=503) from error

    def _save(self, state):
        encoded = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if len(encoded) > MAX_STATE_BYTES: raise _problem("PDF review state exceeds size limit", status=503)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, prefix=".page-review-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(encoded); stream.flush(); os.fsync(stream.fileno())
            temporary.replace(self.state_file)
        finally:
            if temporary: temporary.unlink(missing_ok=True)

    @staticmethod
    def _validate_pdf(pdf_sha256, data):
        if not isinstance(data, bytes) or len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
            raise _problem("PDF page review requires a complete PDF within the size limit", code="INVALID_REVIEW_PDF", status=422)
        if not isinstance(pdf_sha256, str) or not HEX.fullmatch(pdf_sha256) or digest(data) != pdf_sha256:
            raise _problem("PDF review digest does not match the displayed document", code="PAGE_PDF_REVISION_MISMATCH")

    @staticmethod
    def _page(number, count):
        if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= count:
            raise _problem("Page is outside the PDF", code="INVALID_REVIEW_PAGE", status=400)
        return number

    def _count(self, pdf_sha256, data):
        if pdf_sha256 not in self._counts:
            reader = _reader(data)
            self._counts[pdf_sha256] = len(reader.pages)
            while len(self._counts) > 2: self._counts.popitem(last=False)
        self._counts.move_to_end(pdf_sha256)
        return self._counts[pdf_sha256]

    def _fingerprints(self, pdf_sha256, data, numbers):
        values = {number: self._hashes[pdf_sha256, number] for number in numbers if (pdf_sha256, number) in self._hashes}
        missing = [number for number in numbers if number not in values]
        if missing:
            try:
                reader = _reader(data)
                hasher = _PageFingerprint(reader)
                for number in missing:
                    values[number] = self._hashes[pdf_sha256, number] = hasher.page(number)
                    while len(self._hashes) > MAX_HASHES: self._hashes.popitem(last=False)
            except ReviewError:
                raise
            except Exception as error:
                # Malformed resources may parse lazily only when their page is
                # fingerprinted. Keep parser/object errors inside the review
                # API instead of aborting the HTTP request or approving a page.
                raise _problem("Cannot read PDF page resources for review", code="INVALID_REVIEW_PDF", status=422) from error
        return values

    def _statuses(self, state, pdf_sha256, data, pages=None):
        count = self._count(pdf_sha256, data)
        numbers = list(range(1, count + 1)) if pages is None else list(dict.fromkeys(self._page(number, count) for number in pages))
        locked = sorted(int(number) for number, record in state["pages"].items() if record["locked"])
        needed = [number for number in numbers if number in locked and number <= count]
        hashes = self._fingerprints(pdf_sha256, data, needed)
        statuses, conflicts = [], []
        for number in numbers:
            baseline = state["pages"].get(str(number), {})
            is_locked = baseline.get("locked", False)
            matches = not is_locked or baseline["page_sha256"] == hashes[number]
            item = {"enabled": True, "mode": "page", "page": number, "slide_id": f"page:{number}",
                    "label": str(number), "locked": is_locked, "allowed": [], "policy": POLICY,
                    "review_revision": state["review_revision"], "source_matches": matches}
            if not matches:
                item["warning"] = "Locked page content differs from its approval; explicitly unlock it before accepting changes"
                conflicts.append({"page": number, "reason": "Locked page content changed"})
            statuses.append(item)
        for number in locked:
            if number > count: conflicts.append({"page": number, "reason": "Locked page was removed"})
        return {"enabled": True, "mode": "page", "review_revision": state["review_revision"], "page_count": count,
                "locked_pages": locked, "pages": statuses, "conflicts": conflicts, "policy": POLICY}

    def statuses(self, pdf_sha256: str, data: bytes, pages=None):
        self._validate_pdf(pdf_sha256, data)
        with self.state_guard():
            return self._statuses(self._state(), pdf_sha256, data, pages)

    def status(self, page: int, pdf_sha256: str, data: bytes, **kwargs):
        return self.statuses(pdf_sha256, data, [page])["pages"][0]

    def toggle(self, page: int, pdf_sha256: str, data: bytes, locked: bool, expected_review_revision=None):
        if not isinstance(locked, bool): raise _problem("locked must be true or false", status=400)
        self._validate_pdf(pdf_sha256, data)
        with self.state_guard(create=True):
            state = self._state()
            revision = state["review_revision"]
            if expected_review_revision is not None and (not isinstance(expected_review_revision, int) or isinstance(expected_review_revision, bool) or expected_review_revision != revision):
                raise _problem("PDF page locks changed in another window; reload their state", code="PAGE_REVIEW_REVISION_MISMATCH")
            current = self._statuses(state, pdf_sha256, data, [page])["pages"][0]
            if current["locked"] == locked: return current
            if locked:
                page_hash = self._fingerprints(pdf_sha256, data, [page])[page]
            else:
                page_hash = state["pages"][str(page)]["page_sha256"]
            at = datetime.now(timezone.utc).isoformat()
            state["pages"][str(page)] = {"locked": locked, "page_sha256": page_hash,
                                        "PDF_sha256": pdf_sha256, "updated": at}
            state["review_revision"] += 1
            state["history"] = (state["history"] + [{"at": at, "page": page, "action": "lock" if locked else "unlock", "review_revision": state["review_revision"]}])[-1000:]
            self._save(state)
            return self._statuses(state, pdf_sha256, data, [page])["pages"][0]

    def check(self, pdf_sha256: str, data: bytes, pages=None):
        result = self.statuses(pdf_sha256, data)
        if pages is not None:
            selected = {self._page(number, result["page_count"]) for number in pages}
            protected = sorted(selected.intersection(result["locked_pages"]))
            if protected:
                raise _problem("Editing is blocked for locked PDF pages: " + ", ".join(map(str, protected)), code="PAGE_EDIT_LOCKED")
        if result["conflicts"]:
            raise _problem("; ".join(f"Page {item['page']}: {item['reason']}" for item in result["conflicts"]))
        return {"status": "PASS", "mode": "page", "page_count": result["page_count"],
                "locked_pages": result["locked_pages"], "review_revision": result["review_revision"]}


def parse_pages(value):
    pages = set()
    for token in value.split(","):
        match = re.fullmatch(r"\s*([1-9]\d*)(?:-([1-9]\d*))?\s*", token)
        if not match: raise argparse.ArgumentTypeError("Pages must be comma-separated numbers or ranges, for example 1,3-5")
        first, last = int(match[1]), int(match[2] or match[1])
        if last < first or last > MAX_PAGES: raise argparse.ArgumentTypeError("Invalid page range")
        pages.update(range(first, last + 1))
    return sorted(pages)


def _pdf_file(path):
    before = path.stat()
    if before.st_size > MAX_PDF_BYTES: raise _problem("PDF exceeds the review size limit", status=422)
    data = path.read_bytes()
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise _problem("PDF is being replaced; retry the check")
    PageReview._validate_pdf(digest(data), data)
    return data


def legacy_status(document, root, data):
    try:
        from .slide_review import SlideReview, ReviewConfig
    except ImportError:
        from slide_review import SlideReview, ReviewConfig
    service = SlideReview(ReviewConfig.from_mapping(document.slide_review, root))
    with service.state_guard():
        publication = service._publication(digest(data))
        state = service.read_json(service.config.state_file)
        service.require_initialized(state)
        locked = []
        pages = []
        for number, entry in enumerate(publication["slides"], 1):
            is_locked = bool(state["slide_locks"].get(entry["slide_id"], {}).get("locked"))
            if is_locked: locked.append(number)
            pages.append({"page": number, "slide_id": entry["slide_id"], "label": entry["label"], "locked": is_locked})
    return service, {"enabled": True, "mode": "slide", "page_count": len(pages), "locked_pages": locked,
                     "pages": pages, "review_revision": state["review_revision"],
                     "allowed": ["title", "pagination"]}


def _catalog_root(catalog_path, explicit_root=None):
    if explicit_root is not None:
        return explicit_root.expanduser().resolve()
    try:
        if catalog_path.stat().st_size > 1024 * 1024: raise ValueError("Oversized catalog")
        value = json.loads(catalog_path.read_bytes())
        if not isinstance(value, dict): raise ValueError("Catalog must be an object")
        if "root" not in value:
            return Path(__file__).resolve().parents[2]
        stored = value["root"]
        if not isinstance(stored, str) or not stored.strip() or len(stored) > 4096 or "\x00" in stored:
            raise ValueError("Invalid catalog root")
        root = Path(stored).expanduser()
        return (root if root.is_absolute() else catalog_path.parent / root).resolve()
    except (OSError, ValueError, UnicodeError) as error:
        raise _problem("Cannot read document catalog root", code="CATALOG_UNAVAILABLE", status=503) from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status", "check"])
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--doc", required=True, help="Registered document id")
    parser.add_argument("--root", type=Path, help="Override document root (defaults to catalog root, then project root; relative stored roots use the catalog directory)")
    parser.add_argument("--pages", type=parse_pages, help="Planned edit pages, for example 1,3-5")
    parser.add_argument("--pdf", type=Path, help="Candidate PDF to verify before replacing the registered document")
    args = parser.parse_args(argv)
    try:
        try:
            from .catalog import Catalog
        except ImportError:
            from catalog import Catalog
        catalog_path = args.catalog.expanduser().resolve()
        root = _catalog_root(catalog_path, args.root)
        document = Catalog(catalog_path, root).document(args.doc)
        if document.kind != "pdf": raise _problem("Page locks apply only to PDF documents", status=400)
        current = _pdf_file(document.absolute_path)
        candidate = _pdf_file(args.pdf.expanduser().resolve()) if args.pdf else current
        if document.slide_review is not None:
            service, result = legacy_status(document, root, current)
            if args.pages is not None:
                for page in args.pages: PageReview._page(page, result["page_count"])
            if args.command == "check":
                protected = sorted(set(args.pages or []).intersection(result["locked_pages"]))
                if protected: raise _problem("Editing is blocked for locked presentation pages: " + ", ".join(map(str, protected)) + "; only existing title/pagination exceptions may pass the source-aware slide_review.py check", code="PAGE_EDIT_LOCKED")
                if args.pdf and digest(candidate) != digest(current):
                    raise _problem("Presentation PDF replacement requires the existing slide_review.py check and publish workflow; generic checks do not replace its source approvals")
                result = dict(service.check(), mode="slide", locked_pages=result["locked_pages"])
        else:
            service = PageReview(catalog_path.parent / "private/page-reviews", document.absolute_path)
            result = service.check(digest(candidate), candidate, args.pages) if args.command == "check" else service.statuses(digest(candidate), candidate, args.pages)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"status": "FAIL", "code": getattr(error, "code", "PAGE_REVIEW_UNAVAILABLE"), "message": str(error)}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

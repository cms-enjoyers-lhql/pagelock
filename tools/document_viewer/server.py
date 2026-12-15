"""Loopback-only live previews for an explicit registry of local documents."""
from __future__ import annotations

import argparse
from collections import OrderedDict
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import hashlib
import math
import mimetypes
import os
from pathlib import Path
import secrets
import re
import stat
import threading
from urllib.parse import parse_qs, quote, unquote, urlsplit

try:
    from .catalog import Catalog, CatalogError, Document
    from .slide_review import ReviewConfig, ReviewError, SlideReview
    from .page_review import PageReview
    from .animation_cache import AnimationCache
    from .pdf_import import PdfImportStore, PdfImportError
except ImportError:  # Direct script invocation.
    from catalog import Catalog, CatalogError, Document
    from slide_review import ReviewConfig, ReviewError, SlideReview
    from page_review import PageReview
    from animation_cache import AnimationCache
    from pdf_import import PdfImportStore, PdfImportError

VERSION = "1.0.0"
SERVICE = "document-reader"
MAX_DOCUMENT_BYTES = 128 * 1024 * 1024
MAX_CACHE_BYTES = 256 * 1024 * 1024
MAX_TEXT_BYTES = 8 * 1024 * 1024
MAX_VERSION_BYTES = 256 * 1024
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


class DocumentUnavailable(OSError):
    """The selected document is missing, incomplete, unreadable or too large."""


@dataclass(frozen=True)
class Snapshot:
    data: bytes
    revision: str
    updated: float
    mime: str
    stale: bool = False
    warning: str | None = None
    sha256: str = ""


def file_identity(info: os.stat_result) -> str:
    return f"{info.st_dev}-{info.st_ino}-{info.st_mtime_ns}-{info.st_ctime_ns}-{info.st_size}"


def document_mime(document: Document) -> str:
    if document.kind == "pdf":
        return "application/pdf"
    if document.kind == "html":
        return "text/html; charset=utf-8"
    if document.kind == "text":
        return "text/plain; charset=utf-8"
    if document.kind == "image":
        guessed = mimetypes.guess_type(document.absolute_path.name)[0]
        return guessed if guessed and guessed.startswith("image/") else "application/octet-stream"
    return "application/octet-stream"


class SnapshotCache:
    """Bounded last-complete snapshots, independent for every selected file."""

    def __init__(self, max_file_bytes: int = MAX_DOCUMENT_BYTES,
                 max_cache_bytes: int = MAX_CACHE_BYTES):
        self.max_file_bytes = max_file_bytes
        self.max_cache_bytes = max_cache_bytes
        self._entries: OrderedDict[tuple[Path, str], Snapshot] = OrderedDict()
        self._lock = threading.RLock()

    def get(self, document: Document) -> Snapshot:
        key = document.absolute_path, document.kind
        with self._lock:
            previous = self._entries.get(key)
            try:
                before = document.absolute_path.stat()
                if not stat.S_ISREG(before.st_mode):
                    raise DocumentUnavailable("Selected path is not a regular file")
                if before.st_size > self.max_file_bytes:
                    raise DocumentUnavailable("Selected document exceeds the size limit")
                revision = file_identity(before)
                if previous is not None and previous.revision == revision:
                    if previous.stale:
                        previous = replace(previous, stale=False, warning=None)
                        self._entries[key] = previous
                    self._entries.move_to_end(key)
                    return previous
                with document.absolute_path.open("rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if file_identity(opened) != revision:
                        raise DocumentUnavailable("Document is being replaced")
                    data = stream.read(self.max_file_bytes + 1)
                    read_identity = file_identity(os.fstat(stream.fileno()))
                after = document.absolute_path.stat()
                if len(data) > self.max_file_bytes:
                    raise DocumentUnavailable("Selected document exceeds the size limit")
                if revision != read_identity or revision != file_identity(after) or len(data) != before.st_size:
                    raise DocumentUnavailable("Document is being replaced")
                if document.kind == "pdf" and (not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]):
                    raise DocumentUnavailable("PDF update is incomplete")
                result = Snapshot(data, revision, after.st_mtime, document_mime(document),
                                  sha256=hashlib.sha256(data).hexdigest())
                self._entries[key] = result
                self._entries.move_to_end(key)
                while len(self._entries) > 1 and sum(len(item.data) for item in self._entries.values()) > self.max_cache_bytes:
                    self._entries.popitem(last=False)
                return result
            except OSError as error:
                if previous is not None:
                    self._entries.move_to_end(key)
                    # Keep the immutable fallback identity stable across frame
                    # requests; otherwise every request rehashes the whole PDF.
                    if not previous.stale:
                        previous = replace(previous, stale=True, warning="The latest file is unavailable or incomplete; showing the last complete version")
                        self._entries[key] = previous
                    return previous
                raise DocumentUnavailable("Selected file is unavailable, incomplete, or exceeds the size limit") from error


def document_version(document: Document, snapshot: Snapshot) -> str | int | float | None:
    """Optional publisher label, bound to the exact displayed bytes when a digest is supplied."""
    path = document.absolute_version_file
    if path is None:
        return None
    try:
        before = path.stat()
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_VERSION_BYTES:
            return None
        with path.open("rb") as stream:
            if file_identity(os.fstat(stream.fileno())) != file_identity(before):
                return None
            data = stream.read(MAX_VERSION_BYTES + 1)
            if len(data) > MAX_VERSION_BYTES or file_identity(os.fstat(stream.fileno())) != file_identity(before):
                return None
        if file_identity(path.stat()) != file_identity(before):
            return None
        metadata = json.loads(data)
        if not isinstance(metadata, dict):
            return None
        if "PDF_sha256" in metadata:
            expected = metadata["PDF_sha256"]
            if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
                return None
            # Each bounded immutable snapshot computes its digest only once, on file change.
            if not secrets.compare_digest(snapshot.sha256, expected.lower()):
                return None
        value = metadata.get(document.version_key)
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            return None
        if isinstance(value, str):
            return value if value.strip() and len(value) <= 64 else None
        if len(str(value)) > 64 or not math.isfinite(value):
            return None
        return value
    except (OSError, ValueError, UnicodeError, OverflowError):
        return None


class ViewerApplication:
    def __init__(self, root: Path | str, catalog_path: Path | str,
                 pdfjs_dir: Path | str | None = None, static_dir: Path | str = HERE,
                 pdf_only: bool = False):
        self.root = Path(root).resolve()
        self.catalog = Catalog(catalog_path, self.root)
        self.pdfjs_dir = Path(pdfjs_dir).resolve() if pdfjs_dir else HERE / "vendor/pdfjs"
        self.static_dir = Path(static_dir).resolve()
        self.snapshots = SnapshotCache()
        self.animation_frames = AnimationCache(HERE / 'var/animation-frames')
        self.pdf_imports = PdfImportStore(self.catalog.path.parent/'private/pdfs', MAX_DOCUMENT_BYTES)
        self.pdf_only = pdf_only
        self.csrf_token = secrets.token_urlsafe(32)
        self._reviews = {}
        self._page_reviews = OrderedDict()
        self._page_reviews_lock = threading.RLock()

    def slide_review(self, document: Document) -> SlideReview | None:
        if document.slide_review is None:
            return None
        key = json.dumps(document.slide_review, sort_keys=True)
        if key not in self._reviews:
            self._reviews[key] = SlideReview(ReviewConfig.from_mapping(document.slide_review, self.root))
        return self._reviews[key]

    def page_review(self, document: Document):
        if document.kind != "pdf":
            return None
        if document.slide_review is not None:
            return self.slide_review(document)
        key = str(document.absolute_path)
        with self._page_reviews_lock:
            if key not in self._page_reviews:
                self._page_reviews[key] = PageReview(self.catalog.path.parent / "private/page-reviews", document.absolute_path)
            self._page_reviews.move_to_end(key)
            while len(self._page_reviews) > 16:
                self._page_reviews.popitem(last=False)
            return self._page_reviews[key]


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], application: ViewerApplication):
        if address[0] != "127.0.0.1":
            raise ValueError("This service binds only to 127.0.0.1")
        self.application = application
        super().__init__(address, ViewerHandler)


class ViewerHandler(BaseHTTPRequestHandler):
    server_version = "Presenter/" + VERSION

    def log_request(self, code='-', size='-'):
        # Frame streaming is expected at 24+ requests/second. Keep failures in
        # the service log without growing it by every successfully shown frame.
        if code == 200 and urlsplit(self.path).path == '/animation-frame':
            return
        super().log_request(code, size)

    @property
    def application(self) -> ViewerApplication:
        return self.server.application

    def _check_request(self, *, mutation: bool = False) -> bool:
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if self.server.server_port == 80:
            allowed.update({"127.0.0.1", "localhost"})
        if host not in allowed:
            self._error(403, "HOST_DENIED", "Only the local viewer hostname is accepted")
            return False
        origin = self.headers.get("Origin")
        if (mutation and origin != "http://" + host) or (origin is not None and origin != "http://" + host):
            self._error(403, "ORIGIN_DENIED", "Only same-origin viewer requests are accepted")
            return False
        # Browsers supply this independent signal even on simple/no-Origin requests.
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self._error(403, "ORIGIN_DENIED", "Cross-site requests are not accepted")
            return False
        return True

    def _send(self, status: int, data: bytes, mime: str, *, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, status: int, value: dict) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, status: int, code: str, message: str) -> None:
        self._json(status, {"error": code, "message": message})

    def _document(self, query: dict) -> Document:
        ids = query.get("doc", [])
        if len(ids) > 1 or (ids and not ids[0]):
            raise ValueError("Supply one document id")
        return self.application.catalog.document(ids[0] if ids else None)

    def _static(self, candidate: Path, boundary: Path) -> None:
        resolved = candidate.resolve()
        if not resolved.is_relative_to(boundary.resolve()) or not resolved.is_file():
            self._error(404, "NOT_FOUND", "Resource not found")
            return
        mime = "text/javascript; charset=utf-8" if resolved.suffix == ".mjs" else mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        self._send(200, resolved.read_bytes(), mime)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._check_request():
            return
        try:
            parsed = urlsplit(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            if path == "/health":
                self._json(200, {"service": SERVICE, "version": VERSION, "status": "ok", "pid": os.getpid()})
            elif path == "/api/documents":
                default, documents = self.application.catalog.entries()
                self._json(200, {"version": 1, "default_document": default,
                                 "documents": [dict(document.public(), animation_frames=document.kind == 'pdf') for document in documents],
                                 "csrf_token": self.application.csrf_token,
                                 "max_pdf_bytes": self.application.pdf_imports.max_file_bytes})
            elif path in {"/api/animation-frames", "/animation-frame"}:
                document = self._document(query)
                snapshot = self.application.snapshots.get(document)
                if document.kind != 'pdf':
                    self._error(400, 'NOT_ANIMATION_PDF', 'Animation frames require a registered PDF')
                    return
                if query.get('revision') != [snapshot.revision]:
                    self._error(409, 'PDF_REVISION_MISMATCH', 'The PDF has changed; reload its frame manifest')
                    return
                if path == '/api/animation-frames':
                    self._json(200, self.application.animation_frames.manifest(document, snapshot))
                else:
                    ids = query.get('id', [])
                    if len(ids) != 1:
                        raise ValueError('Supply one annotation ID')
                    try:
                        data = self.application.animation_frames.frame(document, snapshot, ids[0])
                    except KeyError:
                        self._error(404, 'UNKNOWN_FRAME', 'Frame is not part of the registered animation')
                        return
                    self._send(200, data, 'image/png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg')
            elif path == "/api/page-review":
                document = self._document(query)
                review = self.application.page_review(document)
                if review is None:
                    self._json(200, {"enabled": False, "pages": []})
                    return
                revisions = query.get("revision", [])
                if len(revisions) != 1 or not revisions[0]:
                    raise ReviewError("Supply the displayed PDF revision", status=400)
                pages = None
                if "pages" in query:
                    values = query["pages"]
                    if len(values) != 1 or not re.fullmatch(r"[1-9][0-9]*(?:,[1-9][0-9]*)*", values[0]):
                        raise ReviewError("Supply comma-separated PDF page numbers", status=400)
                    pages = list(dict.fromkeys(int(value) for value in values[0].split(",")))
                    if len(pages) > 128:
                        raise ReviewError("Request at most 128 page statuses at once", status=400)
                snapshot = self.application.snapshots.get(document)
                if snapshot.revision != revisions[0]:
                    raise ReviewError("The PDF has changed; reload its page locks", code="PAGE_PDF_REVISION_MISMATCH")
                result = review.statuses(snapshot.sha256, pages=pages) if document.slide_review is not None else review.statuses(snapshot.sha256, snapshot.data, pages=pages)
                self._json(200, result)
            elif path == "/api/slide-review":
                document = self._document(query)
                review = self.application.slide_review(document)
                if review is None:
                    self._json(200, {"enabled": False})
                    return
                pages = query.get("page", [])
                revisions = query.get("revision", [])
                slide_ids = query.get("slide_id", [])
                if len(pages) != 1 or not pages[0].isdigit() or len(revisions) != 1 or not revisions[0]:
                    raise ReviewError("Supply one page and the displayed PDF revision", status=400)
                if len(slide_ids) > 1 or (slide_ids and not slide_ids[0]):
                    raise ReviewError("Supply at most one nonempty slide ID", status=400)
                snapshot = self.application.snapshots.get(document)
                if snapshot.revision != revisions[0]:
                    raise ReviewError("The PDF has changed; wait for the displayed page to update", code="SLIDE_PDF_REVISION_MISMATCH")
                self._json(200, review.status(int(pages[0]), snapshot.sha256,
                                             preferred_slide_id=slide_ids[0] if slide_ids else None))
            elif path in {"/api/version", "/version"}:
                document = self._document(query if path != "/version" else {})
                snapshot = self.application.snapshots.get(document)
                self._json(200, {"id": document.id, "revision": snapshot.revision,
                                 "updated": snapshot.updated, "kind": document.kind,
                                 "stale": snapshot.stale, "warning": snapshot.warning,
                                 "document_version": document_version(document, snapshot)})
            elif path in {"/document", "/presentation.pdf", "/api/content"}:
                document = self._document(query if path != "/presentation.pdf" else {})
                snapshot = self.application.snapshots.get(document)
                if path == "/api/content":
                    if document.kind not in {"text", "html"}:
                        self._error(400, "NOT_TEXT", "This document is not a text preview")
                        return
                    if len(snapshot.data) > MAX_TEXT_BYTES:
                        self._error(413, "TEXT_TOO_LARGE", "Text preview exceeds the size limit; download the file instead")
                        return
                    self._json(200, {"id": document.id, "revision": snapshot.revision,
                                     "content": snapshot.data.decode("utf-8", errors="replace"),
                                     "stale": snapshot.stale, "warning": snapshot.warning})
                else:
                    headers = {}
                    if document.kind == "download" or query.get("download") == ["1"]:
                        # Preserve the original Unicode filename without putting raw header characters in HTTP.
                        fallback = "document" + re.sub(r"[^A-Za-z0-9.]", "", document.absolute_path.suffix)[:20]
                        name = document.title+'.pdf' if document.id == 'pdf-'+document.absolute_path.stem else document.absolute_path.name
                        encoded = quote(name, safe="")
                        headers["Content-Disposition"] = f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}'
                    if document.kind == "html" or snapshot.mime == "image/svg+xml":
                        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'"
                    self._send(200, snapshot.data, snapshot.mime, headers=headers)
            elif path in {"/", "/index.html", "/app.mjs", "/animation_frames.mjs", "/animation_hold.mjs", "/file_open.mjs", "/document_list.mjs", "/page_locks.mjs", "/document_bindings.mjs", "/smart_navigation.mjs", "/style.css"}:
                name = "index.html" if path == "/" else path[1:]
                self._static(self.application.static_dir / name, self.application.static_dir)
            elif path.startswith("/pdfjs/"):
                self._static(self.application.pdfjs_dir / path[len("/pdfjs/"):], self.application.pdfjs_dir)
            else:
                self._error(404, "NOT_FOUND", "Resource not found")
        except ReviewError as error:
            self._error(error.status, error.code, str(error))
        except KeyError:
            self._error(404, "UNKNOWN_DOCUMENT", "Document is not registered")
        except CatalogError as error:
            self._error(503, "CATALOG_UNAVAILABLE", str(error))
        except (ValueError, UnicodeError):
            self._error(400, "INVALID_REQUEST", "Invalid request")
        except DocumentUnavailable as error:
            self._error(503, "DOCUMENT_UNAVAILABLE", str(error))
        except OSError:
            self._error(503, "RESOURCE_UNAVAILABLE", "Local resource is unavailable")

    def do_POST(self) -> None:
        if not self._check_request(mutation=True):
            return
        endpoint = urlsplit(self.path).path
        if endpoint not in {"/api/documents", "/api/slide-review", "/api/page-review", "/api/open-pdf", "/api/remove-document", "/api/restore-document"}:
            self._error(404, "NOT_FOUND", "Resource not found")
            return
        token = self.headers.get("X-Document-Token", "")
        if not secrets.compare_digest(token.encode("utf-8"), self.application.csrf_token.encode("utf-8")):
            self._error(403, "TOKEN_DENIED", "Reload the viewer and try again")
            return
        if endpoint == '/api/open-pdf':
            self._open_pdf()
            return
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self._error(415, "JSON_REQUIRED", "Send application/json")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16384:
                raise ValueError("Invalid request length")
            value = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(value, dict):
                raise ValueError("Object required")
            if endpoint == '/api/remove-document':
                removed = self.application.catalog.remove(value.get('id'))
                self._json(200, {'removed': removed['document']['id'], 'undo_token': removed['token']})
                return
            if endpoint == '/api/restore-document':
                restored = self.application.catalog.restore(value.get('undo_token'))
                self._json(200, restored.public())
                return
            if endpoint in {"/api/slide-review", "/api/page-review"}:
                identifier, revision = value.get("doc"), value.get("revision")
                if not isinstance(identifier, str) or not identifier or not isinstance(revision, str) or not revision:
                    raise ReviewError("Supply the selected document and displayed PDF revision", status=400)
                if endpoint == "/api/page-review" and (not isinstance(value.get("expected_review_revision"), int)
                        or isinstance(value["expected_review_revision"], bool) or value["expected_review_revision"] < 0):
                    raise ReviewError("Supply the current page review revision", status=400)
                document = self.application.catalog.document(identifier)
                review = self.application.slide_review(document) if endpoint == "/api/slide-review" else self.application.page_review(document)
                if review is None:
                    raise ReviewError("Slide review is not configured for this document", status=400, code="SLIDE_REVIEW_DISABLED")
                snapshot = self.application.snapshots.get(document)
                if snapshot.revision != revision:
                    raise ReviewError("The PDF has changed; wait for the displayed page to update", code="SLIDE_PDF_REVISION_MISMATCH")
                if endpoint == "/api/page-review" and document.slide_review is None:
                    response = review.toggle(value.get("page"), snapshot.sha256, snapshot.data, value.get("locked"), value.get("expected_review_revision"))
                else:
                    response = review.toggle(value.get("page"), snapshot.sha256, value.get("locked"), value.get("expected_review_revision"))
                self._json(200, response)
                return
            if self.application.pdf_only and (value.get('kind') not in {None, 'pdf'} or
                    not isinstance(value.get('path'), str) or not value['path'].strip().lower().endswith('.pdf')):
                self._error(400, 'PDF_REQUIRED', 'Only PDF files can be opened')
                return
            document, created = self.application.catalog.register(
                value.get("path"), value.get("title"), value.get("id"),
                kind=value.get("kind"), pdf_scripting=value.get("pdf_scripting", False),
                version_file=value.get("version_file"), version_key=value.get("version_key", "revision"))
            self._json(201 if created else 200, document.public())
        except ReviewError as error:
            self._error(error.status, error.code, str(error))
        except KeyError:
            self._error(404, "UNKNOWN_DOCUMENT", "Document is not registered")
        except DocumentUnavailable as error:
            self._error(503, "DOCUMENT_UNAVAILABLE", str(error))
        except (ValueError, UnicodeError) as error:
            self._error(400, "INVALID_DOCUMENT", str(error))
        except OSError:
            self._error(503, "CATALOG_UNAVAILABLE", "Cannot update the local document catalog")

    def _open_pdf(self):
        if self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/pdf':
            self._error(415, 'PDF_REQUIRED', 'Send application/pdf')
            return
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
            self._error(411, 'LENGTH_REQUIRED', 'Supply one Content-Length')
            return
        try:
            filename = self.headers.get('X-PDF-Name', '')
            if len(self.headers.get_all('X-PDF-Name', [])) != 1 or len(filename) > 4096:
                raise ValueError('Filename too long')
            filename = unquote(filename, errors='strict')
            length = int(self.headers['Content-Length'])
            # File bodies are streamed into private storage, not buffered in RAM.
            self.connection.settimeout(30)
            imported = self.application.pdf_imports.receive(self.rfile, length, filename)
            document, created = self.application.catalog.register(
                str(imported.path), imported.title, 'pdf-'+imported.sha256,
                kind='pdf', pdf_scripting=False)
            self._json(201 if created else 200, document.public())
        except PdfImportError as error:
            self._error(error.status, error.code, str(error))
        except CatalogError:
            self._error(503, 'CATALOG_UNAVAILABLE', 'Cannot update the local PDF list')
        except (ValueError, UnicodeError):
            self._error(400, 'INVALID_PDF_REQUEST', 'Supply a valid PDF filename and Content-Length')
        except OSError:
            self._error(503, 'PDF_IMPORT_UNAVAILABLE', 'Cannot open this PDF in local storage')

    def do_OPTIONS(self) -> None:
        self._error(405, "METHOD_NOT_ALLOWED", "Cross-origin registration is not supported")

    def log_message(self, fmt: str, *args) -> None:
        if self.path.startswith(("/api/version", "/version")):
            return
        super().log_message(fmt, *args)


def create_server(*, root: Path | str = ROOT, catalog_path: Path | str | None = None,
                  pdfjs_dir: Path | str | None = None, host: str = "127.0.0.1",
                  port: int = 8766, static_dir: Path | str = HERE,
                  pdf_only: bool = False) -> ViewerServer:
    catalog_path = catalog_path or HERE / "documents.local.json"
    application = ViewerApplication(root, catalog_path, pdfjs_dir, static_dir, pdf_only)
    application.catalog.entries()  # Validate configuration, not document availability.
    return ViewerServer((host, port), application)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--catalog", type=Path, default=HERE / "documents.local.json")
    parser.add_argument("--pdfjs-dir", type=Path)
    parser.add_argument("--host", choices=["127.0.0.1"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    try:
        server = create_server(root=args.root, catalog_path=args.catalog,
                               pdfjs_dir=args.pdfjs_dir, host=args.host, port=args.port, pdf_only=True)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Cannot start document viewer: {error}\n")
    print(f"Document viewer: http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

"""Integration checks use only temporary synthetic documents, never analysis inputs."""
from __future__ import annotations

import http.client
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import quote

from tools.document_viewer.catalog import Catalog, CatalogError
from tools.document_viewer.server import create_server, SnapshotCache

PDF_A = b"%PDF-1.4\nsynthetic-a\n%%EOF\n"
PDF_B = b"%PDF-1.4\nsynthetic-b\n%%EOF\n"


class ViewerHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        (self.root / "first.pdf").write_bytes(PDF_A)
        (self.root / "second.pdf").write_bytes(PDF_B)
        (self.root / "note.tex").write_text("\\section{Draft}\n<not markup>", encoding="utf-8")
        (self.root / "page.html").write_text('<h1>Draft</h1><script>fetch("/api/documents")</script>')
        (self.root / "not-selected.txt").write_text("unregistered content")
        self.catalog = self.root / "catalog.json"
        self.write_catalog([
            {"id": "presentation", "title": "Talk", "path": "first.pdf", "pdf_scripting": True},
            {"id": "paper", "title": "Paper", "path": "second.pdf"},
            {"id": "source", "title": "Source", "path": "note.tex"},
            {"id": "html", "title": "HTML", "path": "page.html"},
            {"id": "pending", "title": "Not built", "path": "missing.pdf"},
        ])
        self.static = self.root / "static"
        self.static.mkdir()
        (self.static / "index.html").write_text("viewer")
        self.vendor = self.root / "pdfjs"
        self.vendor.mkdir()
        (self.vendor / "valid.mjs").write_text("export const valid=true;")
        (self.vendor / "escape.mjs").symlink_to(self.root / "not-selected.txt")
        self.server = create_server(root=self.root, catalog_path=self.catalog,
                                    pdfjs_dir=self.vendor, static_dir=self.static, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temporary.cleanup()

    def write_catalog(self, documents):
        self.catalog.write_text(json.dumps({"version": 1, "default_document": "presentation",
                                            "documents": documents}), encoding="utf-8")

    def request(self, target, *, method="GET", value=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        body = json.dumps(value).encode() if value is not None else None
        request_headers = dict(headers or {})
        if value is not None:
            request_headers.setdefault("Content-Type", "application/json")
        connection.request(method, target, body=body, headers=request_headers)
        response = connection.getresponse()
        data = response.read()
        result = response.status, dict(response.getheaders()), data
        connection.close()
        return result

    def get_json(self, target):
        status, headers, data = self.request(target)
        self.assertEqual(status, 200, data)
        self.assertEqual(headers["Cache-Control"], "no-store")
        return json.loads(data)

    def import_pdf(self, data=PDF_A, filename='example.pdf', headers=None):
        token = self.get_json('/api/documents')['csrf_token']
        fields = {'Origin': self.origin, 'X-Document-Token': token,
                  'Content-Type': 'application/pdf', 'X-PDF-Name': quote(filename, safe='')}
        fields.update(headers or {})
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        connection.request('POST', '/api/open-pdf', body=data, headers=fields)
        response = connection.getresponse(); body = response.read()
        result = response.status, dict(response.getheaders()), body
        connection.close(); return result

    def test_open_pdf_stores_private_copy_deduplicates_and_keeps_display_name(self):
        status, _, body = self.import_pdf(filename='Пример.PDF')
        self.assertEqual(status, 201, body)
        document = json.loads(body)
        self.assertEqual(document['title'], 'Пример'); self.assertEqual(document['kind'], 'pdf')
        self.assertFalse(document['pdf_scripting'])
        self.assertEqual(document['id'], 'pdf-'+hashlib.sha256(PDF_A).hexdigest())
        stored = self.server.application.catalog.document(document['id']).absolute_path
        self.assertTrue(stored.is_relative_to(self.root/'private/pdfs'))
        self.assertEqual(stored.read_bytes(), PDF_A)
        status, _, body = self.import_pdf(filename='renamed.pdf')
        self.assertEqual(status, 200); self.assertEqual(json.loads(body)['id'], document['id'])
        self.assertEqual(len(list((self.root/'private/pdfs').iterdir())), 1)
        self.assertEqual(len(self.get_json('/api/documents')['documents']), 6)
        status, headers, data = self.request('/document?doc='+document['id']+'&download=1')
        self.assertEqual(data, PDF_A); self.assertIn(quote('Пример.pdf'), headers['Content-Disposition'])

    def test_open_pdf_rejects_bad_origin_type_content_and_size_without_registration(self):
        for headers in [{'Origin': 'https://invalid.example'}, {'X-Document-Token': 'wrong'}, {'Sec-Fetch-Site': 'cross-site'}]:
            self.assertEqual(self.import_pdf(headers=headers)[0], 403)
        self.assertEqual(self.import_pdf(headers={'Content-Type':'text/plain'})[0], 415)
        self.assertEqual(self.import_pdf(filename='not-pdf.txt')[0], 400)
        self.assertEqual(self.import_pdf(data=b'not a PDF')[0], 422)
        self.assertEqual(self.import_pdf(headers={'Content-Length':str(128*1024*1024+1)})[0], 413)
        self.assertEqual(len(self.get_json('/api/documents')['documents']), 5)
        self.assertEqual(list((self.root/'private/pdfs').glob('*')), [])

    def test_pdf_only_mode_restricts_new_path_registration(self):
        self.server.application.pdf_only = True
        listing = self.get_json('/api/documents')
        fields = {'Origin':self.origin,'X-Document-Token':listing['csrf_token']}
        self.assertEqual(self.request('/api/documents', method='POST',value={'path':'note.tex'},headers=fields)[0],400)
        self.assertEqual(self.request('/api/documents', method='POST',value={'path':'second.pdf','kind':'text'},headers=fields)[0],400)
        self.assertEqual(self.request('/api/documents', method='POST',value={'path':'second.pdf'},headers=fields)[0],200)

    def test_remove_and_restore_references_keep_pdf_bytes_and_require_permission(self):
        listing = self.get_json('/api/documents')
        headers = {'Origin':self.origin,'X-Document-Token':listing['csrf_token']}
        payload = {'id':'presentation'}
        before = (self.root/'first.pdf').read_bytes()
        self.assertEqual(self.request('/api/remove-document',method='POST',value=payload)[0],403)
        self.assertEqual(self.request('/api/remove-document',method='POST',value=payload,headers=headers|{'X-Document-Token':'wrong'})[0],403)
        status, _, body = self.request('/api/remove-document',method='POST',value=payload,headers=headers)
        self.assertEqual(status,200,body);removed=json.loads(body)
        self.assertEqual(set(removed),{'removed','undo_token'})
        self.assertEqual(self.request('/document?doc=presentation')[0],404)
        self.assertNotIn('presentation',[entry['id'] for entry in self.get_json('/api/documents')['documents']])
        self.assertEqual((self.root/'first.pdf').read_bytes(),before)
        status, _, body = self.request('/api/restore-document',method='POST',value={'undo_token':removed['undo_token']},headers=headers)
        self.assertEqual(status,200,body);self.assertEqual(json.loads(body)['id'],'presentation')
        self.assertEqual(self.request('/document?doc=presentation')[2],before)
        self.assertEqual(self.get_json('/api/documents')['default_document'],'presentation')
        self.assertEqual(self.request('/api/remove-document',method='POST',value={'id':'unknown'},headers=headers)[0],404)

    def test_remove_all_can_reload_empty_library_then_import_pdf(self):
        listing=self.get_json('/api/documents');headers={'Origin':self.origin,'X-Document-Token':listing['csrf_token']}
        for document in listing['documents']:
            self.assertEqual(self.request('/api/remove-document',method='POST',value={'id':document['id']},headers=headers)[0],200)
        empty=self.get_json('/api/documents');self.assertEqual(empty['documents'],[]);self.assertIsNone(empty['default_document'])
        self.assertEqual(self.request('/health')[0],200);self.assertEqual(self.request('/document')[0],404)
        status, _, body=self.import_pdf(filename='Reopened.pdf');self.assertEqual(status,201,body)
        current=self.get_json('/api/documents');self.assertEqual(len(current['documents']),1);self.assertEqual(current['default_document'],json.loads(body)['id'])

    def test_independent_documents_and_legacy_aliases(self):
        listing = self.get_json("/api/documents")
        self.assertEqual(listing["default_document"], "presentation")
        self.assertEqual(len(listing["documents"]), 5)
        self.assertTrue(listing["documents"][0]["pdf_scripting"])
        self.assertFalse(listing["documents"][1]["pdf_scripting"])
        self.assertFalse(listing["documents"][4]["available"])
        first = self.get_json("/version")
        second = self.get_json("/api/version?doc=paper")
        self.assertEqual(self.request("/presentation.pdf")[2], PDF_A)
        self.assertEqual(self.request("/document?doc=paper")[2], PDF_B)
        replacement = self.root / "replacement.pdf"
        replacement.write_bytes(PDF_B)
        replacement.replace(self.root / "first.pdf")
        self.assertNotEqual(self.get_json("/version")["revision"], first["revision"])
        self.assertEqual(self.get_json("/api/version?doc=paper")["revision"], second["revision"])
        self.assertEqual(self.request("/presentation.pdf")[2], PDF_B)

    def test_partial_and_missing_pdf_keep_last_complete_snapshot(self):
        initial = self.get_json("/api/version?doc=presentation")
        (self.root / "first.pdf").write_bytes(b"%PDF-1.4\nnot-finished")
        metadata = self.get_json("/version")
        self.assertTrue(metadata["stale"])
        self.assertEqual(metadata["revision"], initial["revision"])
        self.assertEqual(self.request("/presentation.pdf")[2], PDF_A)
        (self.root / "first.pdf").unlink()
        self.assertEqual(self.request("/presentation.pdf")[2], PDF_A)
        (self.root / "first.pdf").write_bytes(PDF_B)
        self.assertFalse(self.get_json("/version")["stale"])
        self.assertEqual(self.request("/presentation.pdf")[2], PDF_B)
        status, _, body = self.request("/api/version?doc=pending")
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"], "DOCUMENT_UNAVAILABLE")

    def test_animation_frames_require_registered_pdf_and_revision_without_enabling_scripts(self):
        revision = self.get_json('/version')['revision']
        query = '?doc=presentation&revision=' + quote(revision)
        cache = mock.Mock()
        cache.manifest.return_value = {'pdf_sha256': hashlib.sha256(PDF_A).hexdigest(), 'pages': []}
        cache.frame.return_value = b'\xff\xd8original-encoded-frame\xff\xd9'
        self.server.application.animation_frames = cache
        self.assertEqual(self.get_json('/api/animation-frames' + query)['pages'], [])
        status, headers, data = self.request('/animation-frame' + query + '&id=12R')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'image/jpeg')
        self.assertEqual(data, cache.frame.return_value)
        self.assertEqual(self.request('/animation-frame' + query)[0], 400)
        self.assertEqual(self.request('/animation-frame' + query + '&id=12R&id=13R')[0], 400)
        self.assertEqual(self.request('/api/animation-frames?doc=presentation&revision=old')[0], 409)
        self.assertEqual(self.request('/api/animation-frames?doc=unknown&revision=x')[0], 404)
        paper_revision = self.get_json('/api/version?doc=paper')['revision']
        self.assertEqual(self.request('/api/animation-frames?doc=paper&revision=' + quote(paper_revision))[0], 200)
        self.assertFalse(self.server.application.catalog.document('paper').pdf_scripting,'Image extraction does not grant PDF scripting permission')
        self.assertEqual(self.request('/api/animation-frames?doc=source&revision=x')[0], 400)
        cache.frame.side_effect = KeyError('not a registered frame')
        status, _, body = self.request('/animation-frame' + query + '&id=../not-selected.txt')
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)['error'], 'UNKNOWN_FRAME')
        self.assertEqual(self.request('/animation-frame' + query + '&id=12R', headers={'Origin': 'https://attacker.example'})[0], 403)

    def test_unregistered_paths_host_origin_and_vendor_traversal_denied(self):
        for target in ["/not-selected.txt", "/document?path=not-selected.txt&doc=unknown",
                       "/document?doc=../not-selected.txt", "/api/version?doc=paper&doc=presentation",
                       "/pdfjs/%2e%2e/not-selected.txt", "/pdfjs/escape.mjs"]:
            with self.subTest(target=target):
                self.assertIn(self.request(target)[0], {400, 404})
        self.assertEqual(self.request("/api/documents", headers={"Host": "attacker.example"})[0], 403)
        self.assertEqual(self.request("/api/documents", headers={"Origin": "https://attacker.example"})[0], 403)
        self.assertEqual(self.request("/api/documents", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("/pdfjs/valid.mjs")[0], 200)

    def test_registration_requires_origin_token_and_json_then_reloads_registry(self):
        token = self.get_json("/api/documents")["csrf_token"]
        selected = self.root / "新しい note.md"
        selected.write_text("# A selected note", encoding="utf-8")
        body = {"path": str(selected), "title": "Selected note"}
        base = {"Origin": self.origin, "X-Document-Token": token}
        for headers in [{}, {"Origin": self.origin}, {"X-Document-Token": token},
                        {"Origin": "http://evil.test", "X-Document-Token": token}]:
            self.assertEqual(self.request("/api/documents", method="POST", value=body, headers=headers)[0], 403)
        self.assertEqual(self.request("/api/documents", method="POST", value=body,
                                      headers=base | {"Content-Type": "text/plain"})[0], 415)
        status, _, data = self.request("/api/documents", method="POST", value=body, headers=base)
        self.assertEqual(status, 201, data)
        created = json.loads(data)
        self.assertEqual(created["kind"], "text")
        self.assertEqual(created["path"], selected.name)
        self.assertFalse(created["pdf_scripting"])
        self.assertEqual(self.request("/document?doc=" + created["id"])[2], selected.read_bytes())
        self.assertEqual(self.request("/api/documents", method="POST", value=body, headers=base)[0], 200)
        self.assertEqual(len(self.get_json("/api/documents")["documents"]), 6)
        # Registry changes outside the server are seen immediately, without restart.
        contents = json.loads(self.catalog.read_text())
        contents["documents"][0]["title"] = "Updated title"
        self.catalog.write_text(json.dumps(contents))
        self.assertEqual(self.get_json("/api/documents")["documents"][0]["title"], "Updated title")
        self.assertEqual(selected.read_text(), "# A selected note")

    def test_text_is_json_and_html_is_sandboxed_on_direct_navigation(self):
        content = self.get_json("/api/content?doc=source")
        self.assertEqual(content["content"], "\\section{Draft}\n<not markup>")
        self.assertEqual(self.request("/api/content?doc=presentation")[0], 400)
        status, headers, body = self.request("/document?doc=html")
        self.assertEqual(status, 200)
        self.assertIn("sandbox", headers["Content-Security-Policy"])
        self.assertNotIn("allow-scripts", headers["Content-Security-Policy"])
        self.assertIn(b"<script>", body)  # Content is preserved; browser policy prevents execution.

    def test_binary_attachment_and_explicit_pdf_download(self):
        selected = self.root / "draft résumé.docx"
        payload = b"synthetic office document\x00\xff"
        selected.write_bytes(payload)
        token = self.get_json("/api/documents")["csrf_token"]
        status, _, body = self.request("/api/documents", method="POST",
                                      value={"path": str(selected), "title": "Draft"},
                                      headers={"Origin": self.origin, "X-Document-Token": token})
        self.assertEqual(status, 201)
        identifier = json.loads(body)["id"]
        status, headers, body = self.request("/document?doc=" + identifier)
        self.assertEqual(status, 200)
        self.assertEqual(body, payload)
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertIn('attachment; filename="document.docx"', headers["Content-Disposition"])
        self.assertIn("filename*=UTF-8''draft%20r%C3%A9sum%C3%A9.docx", headers["Content-Disposition"])
        self.assertNotIn("Content-Disposition", self.request("/document?doc=presentation")[1])
        status, headers, body = self.request("/document?doc=presentation&download=1")
        self.assertEqual(status, 200)
        self.assertEqual(body, PDF_A)
        self.assertEqual(headers["Content-Type"], "application/pdf")
        self.assertIn("attachment", headers["Content-Disposition"])

    def configure_slide_review(self):
        from tools.document_viewer.slide_review import SlideReview, ReviewConfig, digest
        from tools.document_viewer.tests.test_slide_review import COVER, NORMAL, BACKUP
        (self.root / "assets").mkdir()
        (self.root / "assets/a.pdf").write_bytes(b"figure-a")
        (self.root / "main.tex").write_text(COVER + "\n" + NORMAL)
        (self.root / "backup.tex").write_text(BACKUP)
        (self.root / "preamble.tex").write_text("% Shared style")
        (self.root / "review.json").write_text(json.dumps({"frozen_slides": [2], "slides": {"2": {
            "frame_sha256": digest(NORMAL), "asset_sha256": {"a.pdf": digest(b"figure-a")}, "approval": "Original approval"}}}))
        settings = {"state_file": "review.json", "publication_file": "publication.json", "main_source": "main.tex",
                    "backup_source": "backup.tex", "asset_root": ".", "shared_files": ["preamble.tex"]}
        config = json.loads(self.catalog.read_text())
        config["documents"][0]["slide_review"] = settings
        self.catalog.write_text(json.dumps(config))
        SlideReview(ReviewConfig.from_mapping(settings, self.root)).initialize(self.root / "first.pdf")
        return self.get_json("/version")["revision"]

    def test_generic_page_locks_are_persistent_revision_bound_and_do_not_change_pdf(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=400, height=300)
        writer.add_blank_page(width=500, height=300)
        writer.write(self.root / "second.pdf")
        original = (self.root / "second.pdf").read_bytes()
        listing = self.get_json("/api/documents")
        revision = self.get_json("/api/version?doc=paper")["revision"]
        target = "/api/page-review?doc=paper&pages=1,2&revision=" + quote(revision)
        current = self.get_json(target)
        self.assertEqual(current["mode"], "page")
        self.assertEqual([item["locked"] for item in current["pages"]], [False, False])
        headers = {"Origin": self.origin, "X-Document-Token": listing["csrf_token"]}
        body = {"doc": "paper", "page": 2, "revision": revision, "locked": True,
                "expected_review_revision": current["review_revision"]}
        for denied in ({}, headers | {"Origin": "https://evil.test"}, headers | {"X-Document-Token": "bad"}):
            self.assertEqual(self.request("/api/page-review", method="POST", value=body, headers=denied)[0], 403)
        code, _, data = self.request("/api/page-review", method="POST", value=body, headers=headers)
        self.assertEqual(code, 200, data)
        locked = json.loads(data)
        self.assertTrue(locked["locked"])
        self.assertEqual(self.get_json(target)["locked_pages"], [2])
        # A fresh service instance must reload the persisted decision.
        self.server.application._page_reviews.clear()
        self.assertTrue(self.get_json(target)["pages"][1]["locked"])
        self.assertEqual(self.request("/api/page-review", method="POST", value=body | {"locked": False}, headers=headers)[0], 409)
        self.assertEqual(self.request(target.replace(quote(revision), "old"))[0], 409)
        self.assertEqual(self.request(target.replace("pages=1,2", "pages=0"))[0], 400)
        self.assertEqual(self.request(target.replace("pages=1,2", "pages=1,99"))[0], 400)
        self.assertEqual(self.request(target.replace("doc=paper", "doc=unknown"))[0], 404)
        self.assertEqual(self.request("/api/page-review", method="POST", value=body | {"page": True, "expected_review_revision": locked["review_revision"]}, headers=headers)[0], 400)
        self.assertEqual(self.request("/api/page-review", method="POST", value=body | {"expected_review_revision": None}, headers=headers)[0], 400)
        self.assertEqual((self.root / "second.pdf").read_bytes(), original)

    def test_imported_pdf_has_page_locks_without_extra_catalog_configuration(self):
        from io import BytesIO
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=400, height=300)
        stream = BytesIO()
        writer.write(stream)
        original = stream.getvalue()
        code, _, data = self.import_pdf(data=original, filename="Added.pdf")
        self.assertEqual(code, 201, data)
        document = json.loads(data)
        self.assertTrue(document["review_enabled"])
        self.assertEqual(document["review_mode"], "page")
        revision = self.get_json("/api/version?doc=" + document["id"])["revision"]
        current = self.get_json("/api/page-review?doc=" + document["id"] + "&revision=" + quote(revision))
        listing = self.get_json("/api/documents")
        code, _, data = self.request("/api/page-review", method="POST", value={
            "doc": document["id"], "revision": revision, "page": 1, "locked": True,
            "expected_review_revision": current["review_revision"]}, headers={"Origin": self.origin, "X-Document-Token": listing["csrf_token"]})
        self.assertEqual(code, 200, data)
        self.assertTrue(json.loads(data)["locked"])
        self.assertEqual(self.request("/document?doc=" + document["id"])[2], original)

    def test_new_page_api_uses_existing_slide_approvals_and_keeps_old_api(self):
        revision = self.configure_slide_review()
        before = (self.root / "review.json").read_bytes()
        statuses = self.get_json("/api/page-review?doc=presentation&pages=1,2&revision=" + quote(revision))
        self.assertEqual(statuses["mode"], "slide")
        self.assertTrue(statuses["pages"][1]["locked"])
        self.assertEqual(statuses["pages"][1]["allowed"], ["title", "pagination"])
        self.assertEqual((self.root / "review.json").read_bytes(), before)
        self.assertFalse((self.root / "private/page-reviews").exists())
        old = self.get_json("/api/slide-review?doc=presentation&page=2&revision=" + quote(revision))
        self.assertEqual(old, statuses["pages"][1])
        listing = self.get_json("/api/documents")
        headers = {"Origin": self.origin, "X-Document-Token": listing["csrf_token"]}
        code, _, data = self.request("/api/page-review", method="POST", headers=headers, value={
            "doc": "presentation", "page": 1, "revision": revision, "locked": True,
            "expected_review_revision": statuses["review_revision"]})
        self.assertEqual(code, 200, data)
        self.assertTrue(self.get_json("/api/slide-review?doc=presentation&page=1&revision=" + quote(revision))["locked"])
        self.assertTrue(self.get_json("/api/slide-review?doc=presentation&page=2&revision=" + quote(revision))["locked"])

    def test_slide_review_api_persists_locks_and_rejects_stale_or_cross_origin_mutations(self):
        revision = self.configure_slide_review()
        listing = self.get_json("/api/documents")
        self.assertTrue(listing["documents"][0]["review_enabled"])
        self.assertTrue(listing["documents"][1]["review_enabled"])
        self.assertEqual(listing["documents"][0]["review_mode"], "slide")
        self.assertEqual(listing["documents"][1]["review_mode"], "page")
        self.assertFalse(self.get_json("/api/slide-review?doc=paper")["enabled"])
        base_url = "/api/slide-review?doc=presentation&page=2&revision=" + quote(revision)
        current = self.get_json(base_url)
        self.assertTrue(current["locked"])
        self.assertTrue(current["source_matches"])
        self.assertEqual(current["label"], "2")
        body = {"doc": "presentation", "page": 2, "revision": revision, "locked": False,
                "expected_review_revision": current["review_revision"]}
        headers = {"Origin": self.origin, "X-Document-Token": listing["csrf_token"]}
        self.assertEqual(self.request("/api/slide-review", method="POST", value=body)[0], 403)
        self.assertEqual(self.request("/api/slide-review", method="POST", value=body,
                                      headers=headers | {"Origin": "https://evil.test"})[0], 403)
        self.assertEqual(self.request("/api/slide-review", method="POST", value=body,
                                      headers=headers | {"X-Document-Token": "wrong"})[0], 403)
        status, _, data = self.request("/api/slide-review", method="POST", value=body, headers=headers)
        self.assertEqual(status, 200, data)
        unlocked = json.loads(data)
        self.assertFalse(unlocked["locked"])
        saved = json.loads((self.root / "review.json").read_text())
        self.assertEqual(saved["frozen_slides"], [])
        self.assertEqual(saved["slides"]["2"]["approval"], "Original approval")
        backup_body = body | {"page": 3, "locked": True, "expected_review_revision": unlocked["review_revision"]}
        status, _, data = self.request("/api/slide-review", method="POST", value=backup_body, headers=headers)
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(data)["label"], "B1")
        self.assertEqual(json.loads((self.root / "review.json").read_text())["frozen_backup_slides"], ["B1"])
        self.assertEqual(self.request("/api/slide-review", method="POST", value=body, headers=headers)[0], 409)
        self.assertEqual(self.request(base_url.replace(quote(revision), "outdated"))[0], 409)
        self.assertEqual(self.request(base_url.replace("page=2", "page=0"))[0], 400)
        (self.root / "first.pdf").write_bytes(PDF_B)
        newer = self.get_json("/version")["revision"]
        self.assertEqual(self.request(base_url.replace(quote(revision), quote(newer)))[0], 409)
        self.assertEqual(self.request("/api/slide-review", method="POST", value=body | {"revision": newer}, headers=headers)[0], 409)

    def test_slide_lock_captures_displayed_baseline_even_when_source_is_unpublished(self):
        revision = self.configure_slide_review()
        listing = self.get_json("/api/documents")
        current = self.get_json("/api/slide-review?doc=presentation&page=1&revision=" + quote(revision))
        path = self.root / "main.tex"
        path.write_text(path.read_text().replace("{Author}", "{Unpublished author}"))
        status, _, data = self.request("/api/slide-review", method="POST",
            value={"doc": "presentation", "page": 1, "revision": revision, "locked": True,
                   "expected_review_revision": current["review_revision"]},
            headers={"Origin": self.origin, "X-Document-Token": listing["csrf_token"]})
        self.assertEqual(status, 200, data)
        result = json.loads(data)
        self.assertTrue(result["locked"])
        self.assertFalse(result["source_matches"])
        baseline = json.loads((self.root / "review.json").read_text())["slide_locks"][result["slide_id"]]
        published = json.loads((self.root / "publication.json").read_text())["slides"][0]
        self.assertEqual(baseline["protected_sha256"], published["protected_sha256"])

    def test_version_update_resolves_moved_lock_once_pdf_and_map_match(self):
        from tools.document_viewer.slide_review import ReviewConfig, SlideReview

        old_revision = self.configure_slide_review()
        target = "/api/slide-review?doc=presentation&page=2&revision="
        locked = self.get_json(target + quote(old_revision))
        config = json.loads(self.catalog.read_text())["documents"][0]["slide_review"]
        review = SlideReview(ReviewConfig.from_mapping(config, self.root))
        cover, normal, _ = review.frames()
        (self.root / "main.tex").write_text(normal.raw + "\n" + cover.raw)
        pdf = self.root / "first.pdf"
        pdf.write_bytes(PDF_B)
        new_revision = self.get_json("/version")["revision"]
        moved_target = target + quote(new_revision) + "&slide_id=" + quote(locked["slide_id"])
        self.assertEqual(self.request(moved_target)[0], 409)
        review.publish(pdf)
        moved = self.get_json(moved_target)
        self.assertEqual(moved["page"], 1)
        self.assertEqual(moved["slide_id"], locked["slide_id"])
        self.assertTrue(moved["locked"])
        self.assertFalse(self.get_json(target + quote(new_revision))["locked"])

    def configure_version(self, *, key="revision"):
        config = json.loads(self.catalog.read_text())
        config["documents"][0].update(version_file="release.json", version_key=key)
        self.catalog.write_text(json.dumps(config))
        return self.root / "release.json"

    def test_publisher_version_is_bound_to_the_displayed_pdf_and_hash_is_cached(self):
        metadata = self.configure_version()
        metadata.write_text(json.dumps({"revision": 30, "PDF_sha256": hashlib.sha256(PDF_A).hexdigest()}))
        listing = self.get_json("/api/documents")
        self.assertEqual(listing["documents"][0]["version_file"], "release.json")
        self.assertEqual(listing["documents"][0]["version_key"], "revision")
        self.assertNotIn("version_file", listing["documents"][1])
        with mock.patch("tools.document_viewer.server.hashlib.sha256", wraps=hashlib.sha256) as digest:
            self.assertEqual(self.get_json("/version")["document_version"], 30)
            self.assertEqual(self.get_json("/version")["document_version"], 30)
            self.assertEqual(digest.call_count, 1)  # Repeated one-second polls do not rehash unchanged PDF bytes.
        self.assertIsNone(self.get_json("/api/version?doc=paper")["document_version"])
        metadata.write_text(json.dumps({"revision": 31, "PDF_sha256": hashlib.sha256(PDF_B).hexdigest()}))
        self.assertIsNone(self.get_json("/version")["document_version"])
        replacement = self.root / "replacement.pdf"
        replacement.write_bytes(PDF_B)
        replacement.replace(self.root / "first.pdf")
        self.assertEqual(self.get_json("/version")["document_version"], 31)
        (self.root / "first.pdf").write_bytes(b"%PDF-1.4\nunfinished")
        stale = self.get_json("/version")
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["document_version"], 31)  # Still the matching complete cached bytes.

    def test_missing_malformed_or_invalid_version_metadata_never_breaks_preview(self):
        metadata = self.configure_version()
        self.assertIsNone(self.get_json("/version")["document_version"])
        for content in ["{invalid", "[]", " " * (256 * 1024) + '{"revision":30}']:
            metadata.write_text(content)
            self.assertIsNone(self.get_json("/version")["document_version"])
        for value in [True, False, None, [], {}, float("nan"), float("inf"), "x" * 65, 10 ** 70]:
            with self.subTest(value=value):
                metadata.write_text(json.dumps({"revision": value}))
                self.assertIsNone(self.get_json("/version")["document_version"])
        metadata.write_text(json.dumps({"revision": 30, "PDF_sha256": "not-a-sha256"}))
        self.assertIsNone(self.get_json("/version")["document_version"])
        metadata.unlink()
        self.assertIsNone(self.get_json("/version")["document_version"])
        self.assertEqual(self.request("/presentation.pdf")[2], PDF_A)

    def test_custom_version_key_supports_bounded_string_and_number_labels(self):
        metadata = self.configure_version(key="edition")
        metadata.write_text(json.dumps({"revision": 30, "edition": "draft-4"}))
        self.assertEqual(self.get_json("/version")["document_version"], "draft-4")
        metadata.write_text(json.dumps({"edition": 2.5}))
        self.assertEqual(self.get_json("/version")["document_version"], 2.5)

    def test_invalid_catalog_is_an_error_not_an_exposed_directory(self):
        self.catalog.write_text('{"version": 2}')
        status, _, data = self.request("/api/documents")
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(data)["error"], "CATALOG_UNAVAILABLE")
        self.assertEqual(self.request("/health")[0], 200)
        self.assertEqual(self.request("/catalog.json")[0], 404)

    def test_large_document_is_rejected_and_only_one_read_per_revision(self):
        document = self.server.application.catalog.document("presentation")
        cache = SnapshotCache(max_file_bytes=len(PDF_A) - 1)
        with self.assertRaises(OSError):
            cache.get(document)
        cache = SnapshotCache()
        first = cache.get(document)
        with mock.patch.object(Path, "open", side_effect=AssertionError("Unexpected repeated file read")):
            self.assertEqual(cache.get(document), first)


class CatalogTests(unittest.TestCase):
    def test_explicit_external_path_is_allowed_but_directory_or_url_is_not(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "project").mkdir()
            config = root / "project/catalog.json"
            config.write_text(json.dumps({"version": 1, "default_document": "presentation", "documents": [
                {"id": "presentation", "title": "Pending", "path": "pending.pdf"}]}))
            selected = root / "external.md"
            selected.write_text("external selected content")
            catalog = Catalog(config, root / "project")
            document, created = catalog.register(str(selected), "External")
            self.assertTrue(created)
            self.assertEqual(document.absolute_path, selected)
            self.assertEqual(document.path, str(selected))
            with self.assertRaises(CatalogError):
                catalog.register(str(root), "Directory")
            with self.assertRaises(CatalogError):
                catalog.register("https://example.com/document.pdf", "Remote")
            with self.assertRaises(CatalogError):
                catalog.register("next.pdf", "Bad kind", kind=["pdf"])
            with self.assertRaises(CatalogError):
                catalog.register("next.pdf", "Remote metadata", version_file="https://example.com/release.json")
            with self.assertRaises(CatalogError):
                catalog.register("next.pdf", "Bad key", version_file="release.json", version_key="x" * 101)



if __name__ == "__main__":
    unittest.main()

"""Persistent PDF page locks use generated PDFs and temporary private state."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfWriter, PdfReader
from pypdf.generic import (ArrayObject, DictionaryObject, NameObject, NumberObject,
                           DecodedStreamObject, TextStringObject, IndirectObject)

from tools.document_viewer.page_review import PageReview, digest, main, parse_pages, _PageFingerprint
from tools.document_viewer.slide_review import ReviewError


def pdf(pages=("one", "two"), *, font="Helvetica", annotation="note", metadata="original"):
    writer = PdfWriter()
    writer.add_metadata({"/Title": metadata})
    for number, text in enumerate(pages):
        page = writer.add_blank_page(width=400, height=300)
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 14 Tf 20 20 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(content)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/" + font)}))})})
        if number == 0:
            note = DictionaryObject({NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Text"),
                NameObject("/Rect"): ArrayObject([NumberObject(10), NumberObject(10), NumberObject(30), NumberObject(30)]),
                NameObject("/Contents"): TextStringObject(annotation)})
            page[NameObject("/Annots")] = ArrayObject([writer._add_object(note)])
    output = BytesIO(); writer.write(output)
    return output.getvalue()


class PageReviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.document = self.root / "draft.pdf"
        self.data = pdf(); self.document.write_bytes(self.data)
        self.directory = self.root / "private/page-reviews"
        self.review = PageReview(self.directory, self.document)

    def tearDown(self): self.temporary.cleanup()

    def statuses(self, data=None, review=None):
        data = self.data if data is None else data
        return (review or self.review).statuses(digest(data), data)

    def lock(self, page=1, data=None):
        data = self.data if data is None else data
        return self.review.toggle(page, digest(data), data, True)

    def test_reads_do_not_create_state_or_hash_unlocked_pages(self):
        with patch.object(_PageFingerprint, "page", side_effect=AssertionError("unlocked fingerprint")):
            result = self.statuses()
        self.assertEqual(result["page_count"], 2)
        self.assertEqual(result["locked_pages"], [])
        self.assertFalse(self.directory.exists())

    def test_lock_persists_across_instances_without_changing_pdf(self):
        before = self.document.read_bytes()
        first = self.lock()
        self.assertTrue(first["locked"])
        self.assertEqual(first["review_revision"], 1)
        reopened = PageReview(self.directory, self.document)
        result = reopened.status(1, digest(self.data), self.data)
        self.assertTrue(result["locked"]); self.assertTrue(result["source_matches"])
        self.assertEqual(self.document.read_bytes(), before)
        self.assertEqual(self.review.state_file.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(str(self.root), self.review.state_file.read_text())

    def test_content_resources_annotations_and_shared_defaults_are_protected(self):
        self.lock()
        for changed in (pdf(("changed", "two")), pdf(font="Courier"), pdf(annotation="changed")):
            with self.subTest(digest=digest(changed)):
                status = self.review.status(1, digest(changed), changed)
                self.assertTrue(status["locked"])
                self.assertFalse(status["source_matches"])
                with self.assertRaises(ReviewError): self.review.check(digest(changed), changed)
        writer = PdfWriter(clone_from=BytesIO(self.data))
        writer._root_object[NameObject("/AcroForm")] = writer._add_object(DictionaryObject({NameObject("/DA"): TextStringObject("/F1 24 Tf")}))
        output = BytesIO(); writer.write(output); changed = output.getvalue()
        self.assertFalse(self.review.status(1, digest(changed), changed)["source_matches"])
        writer = PdfWriter(clone_from=BytesIO(self.data))
        writer._root_object[NameObject("/OpenAction")] = DictionaryObject({NameObject("/S"): NameObject("/JavaScript"), NameObject("/JS"): TextStringObject("app.alert('changed')")})
        output = BytesIO(); writer.write(output); changed = output.getvalue()
        self.assertFalse(self.review.status(1, digest(changed), changed)["source_matches"])

    def test_unlocked_page_edit_and_document_metadata_do_not_change_lock(self):
        self.lock()
        changed = pdf(("one", "changed"), metadata="new title")
        result = self.review.check(digest(changed), changed)
        self.assertEqual(result["locked_pages"], [1])
        self.assertTrue(self.review.status(1, digest(changed), changed)["source_matches"])

    def test_reordering_removal_and_insertions_do_not_rebaseline_approvals(self):
        self.lock(2)
        baseline = self.review.state_file.read_bytes()
        for changed in (pdf(("two", "one")), pdf(("one",)), pdf(("new", "one", "two"))):
            with self.subTest(digest=digest(changed)):
                result = self.statuses(changed)
                self.assertTrue(result["conflicts"])
                with self.assertRaises(ReviewError): self.review.check(digest(changed), changed)
                self.assertEqual(self.review.state_file.read_bytes(), baseline)

    def test_two_documents_are_isolated_but_path_aliases_share_decisions(self):
        self.lock()
        other = self.root / "other.pdf"; other.write_bytes(self.data)
        self.assertFalse(PageReview(self.directory, other).status(1, digest(self.data), self.data)["locked"])
        alias = self.root / "alias.pdf"; alias.symlink_to(self.document)
        self.assertTrue(PageReview(self.directory, alias).status(1, digest(self.data), self.data)["locked"])

    def test_optimistic_revision_prevents_stale_unlock(self):
        self.lock()
        with self.assertRaisesRegex(ReviewError, "another window"):
            self.review.toggle(1, digest(self.data), self.data, False, 0)
        self.assertTrue(self.review.status(1, digest(self.data), self.data)["locked"])
        self.assertFalse(self.review.toggle(1, digest(self.data), self.data, False, 1)["locked"])

    def test_concurrent_instances_keep_both_page_decisions(self):
        def lock(number):
            review = PageReview(self.directory, self.document)
            return review.toggle(number, digest(self.data), self.data, True)
        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(lock, [1, 2]))
        result = self.statuses()
        self.assertEqual(result["locked_pages"], [1, 2]); self.assertEqual(result["review_revision"], 2)

    def test_corrupt_state_pdf_and_spoofed_digest_fail_closed(self):
        self.lock()
        baseline = self.review.state_file.read_bytes()
        for corrupted in (b'{bad', b'{}', baseline.replace(b'"locked": true', b'"locked": "false"')):
            self.review.state_file.write_bytes(corrupted)
            with self.assertRaises(ReviewError): self.statuses()
        self.review.state_file.write_bytes(baseline)
        for data in (b'%PDF-1.4\nbroken\n%%EOF', b'not PDF'):
            with self.assertRaises(ReviewError): self.review.status(1, digest(data), data)
        with self.assertRaises(ReviewError): self.review.status(1, "0" * 64, self.data)
        for page in (True, 0, -1, 3, "1"):
            with self.assertRaises(ReviewError): self.review.status(page, digest(self.data), self.data)
        self.assertEqual(self.review.state_file.read_bytes(), baseline)

    def test_visible_subset_hashes_only_requested_locked_pages_and_cache_is_bounded(self):
        self.lock(1); self.lock(2)
        self.review._hashes.clear()
        original = _PageFingerprint.page
        observed = []
        def fingerprint(hasher, page):
            observed.append(page); return original(hasher, page)
        with patch.object(_PageFingerprint, "page", fingerprint):
            result = self.review.statuses(digest(self.data), self.data, [2])
        self.assertEqual(observed, [2]); self.assertEqual([item["page"] for item in result["pages"]], [2])
        with patch("tools.document_viewer.page_review.MAX_HASHES", 1):
            result = self.statuses()
            self.assertEqual(len(result["pages"]), 2)
            self.assertEqual(len(self.review._hashes), 1)
        self.assertFalse(any(isinstance(value, (bytes, PdfReader)) for value in self.review.__dict__.values()))

    def test_unlock_is_possible_when_locked_content_changed_and_relock_is_explicit(self):
        self.lock()
        changed = pdf(("changed", "two"))
        self.assertFalse(self.review.toggle(1, digest(changed), changed, False, 1)["locked"])
        self.assertTrue(self.review.toggle(1, digest(changed), changed, True, 2)["source_matches"])
        self.assertEqual(self.review.status(1, digest(changed), changed)["review_revision"], 3)

    def test_cli_reports_locks_and_rejects_protected_edit_or_candidate(self):
        self.lock()
        catalog = self.root / "documents.json"
        catalog.write_text(json.dumps({"version": 1, "default_document": "draft", "documents": [
            {"id": "draft", "title": "Draft", "path": str(self.document)}]}))
        args = ["--catalog", str(catalog), "--root", str(self.root), "--doc", "draft"]
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["status", *args]), 0)
        self.assertEqual(json.loads(output.getvalue())["locked_pages"], [1])
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["check", *args, "--pages", "1"]), 1)
        self.assertEqual(json.loads(output.getvalue())["code"], "PAGE_EDIT_LOCKED")
        candidate = self.root / "candidate.pdf"; candidate.write_bytes(pdf(("changed", "two")))
        with redirect_stdout(StringIO()): self.assertEqual(main(["check", *args, "--pdf", str(candidate)]), 1)
        candidate.write_bytes(pdf(("one", "changed")))
        with redirect_stdout(StringIO()): self.assertEqual(main(["check", *args, "--pdf", str(candidate)]), 0)
        with redirect_stdout(StringIO()): self.assertEqual(main(["check", *args, "--pages", "2"]), 0)
        self.assertEqual(parse_pages("1,3-5"), [1, 3, 4, 5])


    def test_cli_uses_external_catalog_root_and_explicit_override(self):
        catalog_directory = self.root / "config"
        catalog_directory.mkdir()
        document_directory = self.root / "documents"
        document_directory.mkdir()
        document = document_directory / "relative.pdf"
        document.write_bytes(self.data)
        catalog = catalog_directory / "documents.json"
        value = {"version": 1, "root": str(document_directory), "default_document": "draft", "documents": [
            {"id": "draft", "title": "Draft", "path": "relative.pdf"}]}
        catalog.write_text(json.dumps(value))
        review = PageReview(catalog_directory / "private/page-reviews", document)
        review.toggle(1, digest(self.data), self.data, True)
        args = ["--catalog", str(catalog), "--doc", "draft"]
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["status", *args]), 0)
        self.assertEqual(json.loads(output.getvalue())["locked_pages"], [1])
        value["root"] = "../documents"
        catalog.write_text(json.dumps(value))
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["status", *args]), 0)
        self.assertEqual(json.loads(output.getvalue())["locked_pages"], [1])
        override = self.root / "override"
        override.mkdir()
        (override / "relative.pdf").write_bytes(self.data)
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["status", *args, "--root", str(override)]), 0)
        self.assertEqual(json.loads(output.getvalue())["locked_pages"], [])

    def test_malformed_resource_graph_is_a_review_error_without_saving_approval(self):
        writer = PdfWriter(clone_from=BytesIO(self.data))
        writer.pages[0][NameObject("/Resources")] = IndirectObject(99999, 0, writer)
        output = BytesIO(); writer.write(output); malformed = output.getvalue()
        with self.assertRaises(ReviewError) as caught:
            self.review.toggle(1, digest(malformed), malformed, True)
        self.assertEqual(caught.exception.code, "INVALID_REVIEW_PDF")
        self.assertEqual(caught.exception.status, 422)
        self.assertFalse(self.review.state_file.exists())
        from pypdf.errors import PdfReadError
        with patch.object(_PageFingerprint, "_hash", side_effect=PdfReadError("Malformed lazy resource")):
            with self.assertRaises(ReviewError) as caught:
                self.lock()
        self.assertEqual(caught.exception.code, "INVALID_REVIEW_PDF")
        self.assertEqual(caught.exception.status, 422)
        self.assertFalse(self.review.state_file.exists())

    def test_cli_preserves_legacy_source_aware_presentation_checks(self):
        from tools.document_viewer.slide_review import SlideReview, ReviewConfig
        main_source = self.root / "main.tex"
        main_source.write_text(r"\begin{frame}\frametitle{First}Original body\end{frame}" + "\n" + r"\begin{frame}Second body\end{frame}")
        (self.root / "backup.tex").write_text("")
        mapping = {"state_file": "legacy-review.json", "publication_file": "publication.json",
                   "main_source": "main.tex", "backup_source": "backup.tex", "asset_root": ".", "shared_files": []}
        legacy = SlideReview(ReviewConfig.from_mapping(mapping, self.root))
        legacy.initialize(self.document)
        legacy.toggle(1, digest(self.data), True)
        original_state = (self.root / "legacy-review.json").read_bytes()
        catalog = self.root / "documents.json"
        catalog.write_text(json.dumps({"version": 1, "default_document": "slides", "documents": [
            {"id": "slides", "title": "Slides", "path": str(self.document), "slide_review": mapping}]}))
        args = ["--catalog", str(catalog), "--root", str(self.root), "--doc", "slides"]
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["status", *args]), 0)
        self.assertEqual(json.loads(output.getvalue())["locked_pages"], [1])
        with redirect_stdout(StringIO()): self.assertEqual(main(["check", *args, "--pages", "1"]), 1)
        with redirect_stdout(StringIO()): self.assertEqual(main(["check", *args, "--pages", "2"]), 0)
        candidate = self.root / "candidate.pdf"; candidate.write_bytes(pdf(metadata="changed metadata"))
        with redirect_stdout(StringIO()): self.assertEqual(main(["check", *args, "--pdf", str(candidate)]), 1)
        main_source.write_text(main_source.read_text().replace("Original body", "Changed body"))
        with redirect_stdout(StringIO()): self.assertEqual(main(["check", *args]), 1)
        self.assertEqual((self.root / "legacy-review.json").read_bytes(), original_state)


if __name__ == "__main__": unittest.main()

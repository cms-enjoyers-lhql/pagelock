"""Lock gate tests use synthetic TeX, figure bytes and PDF bytes in temporary dirs."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.document_viewer.slide_review import (SlideReview, ReviewConfig, ReviewError,
                                                digest, parse_frames, normalized_frame)

PDF = b"%PDF-1.4\nsynthetic-published\n%%EOF\n"
COVER = r'''\begin{frame}[plain]
\StartPlain
\node[font=\fontsize{49}{60}\selectfont] at (480,-141) {Cover {title}};
\node[font=\fontsize{25}{30}\selectfont] at (520,-305) {Author};
\EndSlide
\end{frame}'''
NORMAL = r'''\begin{frame}[plain]
\StartSlide{Title {with braces}}{Section}{https://example.org/source}{source.py}{2}{3}
\node at (40,-100) {yield=30; escaped \{brace\} and \%};
\includegraphics[width=400bp]{assets/a.pdf}
\EndSlide
\end{frame}'''
STEP = r'''\begin{frame}[plain]
\StartPlain
\draw (0,0)--(1,2);
\node[font=\fontsize{27}{33}\selectfont] at (480,-284) {STEP 2};
\node[font=\fontsize{49}{60}\selectfont] at (480,-346) {Step title};
\EndSlide
\end{frame}'''
BACKUP = r'''\begin{frame}[plain]
\StartPlain
\node[font=\fontsize{66}{80}\selectfont] at (480,-215) {\textbf{BACKUP}};
\EndSlide
\end{frame}'''
EXTRA = r'''\begin{frame}[plain]
\StartSlide{Details}{Backup}{https://example.org/source}{code.py}{B2}{2}
\includegraphics{assets/b.png}
\EndSlide
\end{frame}'''


class SlideReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "assets").mkdir()
        (self.root / "assets/a.pdf").write_bytes(b"figure-a")
        (self.root / "assets/b.png").write_bytes(b"figure-b")
        (self.root / "main.tex").write_text("\n".join([COVER, NORMAL, STEP]))
        (self.root / "backup.tex").write_text("\n".join([BACKUP, EXTRA]))
        (self.root / "preamble.tex").write_text("% Shared header/style\n")
        (self.root / "published.pdf").write_bytes(PDF)
        self.state_file = self.root / "review.json"
        self.state_file.write_text(json.dumps({"frozen_slides": [2], "unknown": {"keep": True},
            "policy": "Original policy", "slides": {"1": {"custom": "preserved"}, "2": {
                "frame_sha256": digest(NORMAL), "asset_sha256": {"a.pdf": digest(b"figure-a")},
                "approval": "Original explicit approval", "permitted_changes": ["Pagination only"]}}}))
        self.mapping = {"state_file": "review.json", "publication_file": "publication.json",
                        "main_source": "main.tex", "backup_source": "backup.tex",
                        "asset_root": ".", "shared_files": ["preamble.tex"]}
        self.review = SlideReview(ReviewConfig.from_mapping(self.mapping, self.root))
        self.initial = self.review.initialize(self.root / "published.pdf")
        self.pdf_sha = digest(PDF)

    def tearDown(self):
        self.temp.cleanup()

    def state(self):
        return json.loads(self.state_file.read_text())

    def replace(self, name, old, new):
        path = self.root / name
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new))

    def test_initialize_stamps_comments_imports_approval_and_preserves_fields(self):
        self.assertEqual(self.initial["stamped"], 5)
        self.assertEqual(self.review.check()["locked"], 1)
        state = self.state()
        self.assertTrue(state["unknown"]["keep"])
        self.assertEqual(state["slides"]["1"]["custom"], "preserved")
        self.assertEqual(state["slides"]["2"]["approval"], "Original explicit approval")
        self.assertEqual(state["slides"]["2"]["frame_sha256"], digest(NORMAL))
        self.assertEqual(state["slides"]["2"]["previous_permitted_changes"], ["Pagination only"])
        self.assertEqual(state["review_history"][0]["previous_policy"], "Original policy")
        self.assertEqual(state["frozen_slides"], [2])
        self.assertEqual(state["frozen_backup_slides"], [])
        self.assertEqual(self.review.status(2, self.pdf_sha)["allowed"], ["title", "pagination"])
        self.assertTrue(self.review.status(2, self.pdf_sha)["locked"])
        stamped = self.review.frames()[1]
        self.assertEqual(normalized_frame(stamped.raw), normalized_frame(NORMAL))
        self.assertEqual(self.review.stamp(), 0)

    def test_title_section_and_counter_edits_pass_but_protected_content_fails(self):
        self.replace("main.tex", "Title {with braces}", "New {nested} title")
        self.replace("main.tex", "{Section}", "{New section}")
        self.replace("main.tex", "{2}{3}", "{17}{99}")
        self.assertEqual(self.review.check()["status"], "PASS")
        self.assertTrue(self.review.status(2, self.pdf_sha)["source_matches"])
        good = (self.root / "main.tex").read_text()
        for old, new in [("yield=30", "yield=31"), ("source.py", "changed.py"),
                         ("https://example.org/source", "https://example.org/changed"),
                         ("width=400bp", "width=401bp"), ("(40,-100)", "(40,-101)")]:
            with self.subTest(old=old):
                (self.root / "main.tex").write_text(good.replace(old, new))
                with self.assertRaises(ReviewError): self.review.check()
                self.assertFalse(self.review.status(2, self.pdf_sha)["source_matches"])
        (self.root / "main.tex").write_text(good)
        (self.root / "assets/a.pdf").write_bytes(b"changed figure")
        with self.assertRaises(ReviewError): self.review.check()
        (self.root / "assets/a.pdf").write_bytes(b"figure-a")
        (self.root / "preamble.tex").write_text("changed shared style")
        with self.assertRaises(ReviewError): self.review.check()

    def test_plain_cover_step_backup_titles_are_editable_but_authors_and_icons_are_not(self):
        for page in [1, 3, 4]: self.review.toggle(page, self.pdf_sha, True)
        self.assertEqual(self.state()["frozen_backup_slides"], ["B1"])
        self.replace("main.tex", "Cover {title}", "New cover {title}")
        self.replace("main.tex", "STEP 2", "STEP 7")
        self.replace("main.tex", "Step title", "Renamed step")
        self.replace("backup.tex", "\\textbf{BACKUP}", "\\textbf{More plots}")
        self.assertEqual(self.review.check()["status"], "PASS")
        good = (self.root / "main.tex").read_text()
        for old, new in [("Author", "Another author"), ("(0,0)--(1,2)", "(0,0)--(2,2)"),
                         ("\\fontsize{49}{60}", "\\fontsize{48}{60}")]:
            (self.root / "main.tex").write_text(good.replace(old, new))
            with self.assertRaises(ReviewError): self.review.check()
        (self.root / "main.tex").write_text(good)

    def test_lock_uses_published_baseline_and_unlock_is_persistent(self):
        self.replace("main.tex", "(0,0)--(1,2)", "(0,0)--(5,2)")
        revision = self.state()["review_revision"]
        locked = self.review.toggle(3, self.pdf_sha, True, revision)
        self.assertTrue(locked["locked"])
        self.assertFalse(locked["source_matches"])
        published = json.loads((self.root / "publication.json").read_text())["slides"][2]
        self.assertEqual(self.state()["slide_locks"][locked["slide_id"]]["protected_sha256"], published["protected_sha256"])
        with self.assertRaises(ReviewError): self.review.check()
        with self.assertRaises(ReviewError): self.review.publish(self.root / "published.pdf")
        unlocked = self.review.toggle(3, self.pdf_sha, False, locked["review_revision"])
        self.assertFalse(unlocked["locked"])
        reloaded = SlideReview(ReviewConfig.from_mapping(self.mapping, self.root))
        self.assertFalse(reloaded.status(3, self.pdf_sha)["locked"])
        self.assertEqual(reloaded.check()["status"], "PASS")

    def test_stable_ids_follow_moves_and_duplicate_or_deleted_ids_fail(self):
        frames = [frame for frame in self.review.frames() if frame.group == "main"]
        identifier = frames[1].slide_id
        baseline = self.state()["slide_locks"][identifier]["protected_sha256"]
        (self.root / "main.tex").write_text("\n".join([frames[1].raw, frames[0].raw, frames[2].raw]))
        self.assertEqual(self.review.check()["status"], "PASS")
        (self.root / "published.pdf").write_bytes(PDF.replace(b"published", b"moved"))
        result = self.review.publish(self.root / "published.pdf")
        self.assertEqual(self.state()["frozen_slides"], [1])
        self.assertEqual(self.state()["slides"]["1"]["approval"], "Original explicit approval")
        self.assertEqual(self.state()["slide_locks"][identifier]["protected_sha256"], baseline)
        self.assertEqual(self.review.status(1, result["PDF_sha256"])["slide_id"], identifier)
        good = (self.root / "main.tex").read_text()
        (self.root / "main.tex").write_text(good.replace(frames[0].slide_id, identifier))
        with self.assertRaises(ReviewError): self.review.check()
        (self.root / "main.tex").write_text("\n".join([frames[0].raw, frames[2].raw]))
        with self.assertRaises(ReviewError): self.review.check()

    def test_optimistic_revision_and_pdf_binding_reject_stale_requests(self):
        revision = self.state()["review_revision"]
        self.review.toggle(1, self.pdf_sha, True, revision)
        with self.assertRaises(ReviewError) as conflict:
            self.review.toggle(3, self.pdf_sha, True, revision)
        self.assertEqual(conflict.exception.code, "SLIDE_REVIEW_REVISION_MISMATCH")
        with self.assertRaises(ReviewError) as mismatch:
            self.review.status(2, digest(b"different PDF"))
        self.assertEqual(mismatch.exception.code, "SLIDE_PUBLICATION_MISMATCH")

    def test_animation_timeline_and_macro_assets_are_tracked_or_fail_closed(self):
        (self.root / "assets/frame-00.png").write_bytes(b"frame0")
        (self.root / "assets/frame-01.png").write_bytes(b"frame1")
        (self.root / "assets/seq.tln").write_text("0::0\n1::1")
        self.replace("backup.tex", "\\includegraphics{assets/b.png}", r"\animategraphics[timeline=assets/seq.tln]{10}{assets/frame-}{00}{01}")
        self.review.publish(self.root / "published.pdf")
        self.review.toggle(5, self.pdf_sha, True)
        baseline = self.state()["slide_locks"][self.review.status(5, self.pdf_sha)["slide_id"]]
        self.assertIn("assets/seq.tln", baseline["assets"])
        self.assertIn("assets/frame-01.png", baseline["assets"])
        (self.root / "assets/frame-01.png").write_bytes(b"changed frame1")
        with self.assertRaises(ReviewError): self.review.check()
        (self.root / "assets/frame-01.png").write_bytes(b"frame1")
        self.review.toggle(5, self.pdf_sha, False)
        self.replace("backup.tex", r"\animategraphics[timeline=assets/seq.tln]{10}{assets/frame-}{00}{01}", r"\includegraphics{\UnknownPrefix/b.png}")
        with self.assertRaises(ReviewError): self.review.check()

    def test_redefined_body_macros_are_fingerprinted_even_when_preamble_has_same_name(self):
        self.review.toggle(2, self.pdf_sha, False)
        self.replace("main.tex", "yield=30", r"\YieldMacro")
        path = self.root / "main.tex"
        path.write_text(r"\renewcommand{\YieldMacro}{yield=30}" + "\n" + path.read_text())
        (self.root / "preamble.tex").write_text(r"\newcommand{\YieldMacro}{yield=29}")
        self.review.publish(self.root / "published.pdf")
        self.review.toggle(2, self.pdf_sha, True)
        self.replace("main.tex", r"\renewcommand{\YieldMacro}{yield=30}", r"\renewcommand{\YieldMacro}{yield=31}")
        with self.assertRaises(ReviewError): self.review.check()

    def test_missing_ids_and_uninitialized_metadata_fail_closed(self):
        saved = self.state()
        uninitialized = dict(saved)
        uninitialized.pop("slide_review_schema")
        self.state_file.write_text(json.dumps(uninitialized))
        with self.assertRaises(ReviewError): self.review.check()
        self.state_file.write_text(json.dumps(saved))
        frame = self.review.frames()[0]
        path = self.root / "main.tex"
        text = path.read_text().replace("% viewer-slide-id: " + frame.slide_id + "\n", "")
        path.write_text(text)
        with self.assertRaises(ReviewError): self.review.check()

    def test_failed_publication_never_rewrites_review_state_or_map(self):
        before_state = self.state_file.read_bytes()
        before_publication = (self.root / "publication.json").read_bytes()
        (self.root / "broken.pdf").write_bytes(b"%PDF-1.4\nno EOF")
        with self.assertRaises(ReviewError): self.review.publish(self.root / "broken.pdf")
        self.assertEqual(self.state_file.read_bytes(), before_state)
        self.assertEqual((self.root / "publication.json").read_bytes(), before_publication)

    def test_legacy_approval_mismatch_fails_before_stamping_source(self):
        original = "\n".join([COVER, NORMAL.replace("yield=30", "yield=31"), STEP])
        (self.root / "main.tex").write_text(original)
        (self.root / "backup.tex").write_text(BACKUP + "\n" + EXTRA)
        self.state_file.write_text(json.dumps({"frozen_slides": [2], "slides": {"2": {"frame_sha256": digest(NORMAL)}}}))
        with self.assertRaises(ReviewError): self.review.initialize(self.root / "published.pdf")
        self.assertEqual((self.root / "main.tex").read_text(), original)

    def test_macro_prefix_and_nonframe_body_macro_changes_are_protected(self):
        # Reinitialize another temp service without legacy locks, then lock its published macro-backed figure.
        self.review.toggle(2, self.pdf_sha, False)
        self.replace("main.tex", "assets/a.pdf", r"\Prefix/a.pdf")
        path = self.root / "main.tex"
        path.write_text(r"\newcommand{\Prefix}{assets}" + "\n" + path.read_text())
        self.review.publish(self.root / "published.pdf")
        self.review.toggle(2, self.pdf_sha, True)
        self.assertEqual(self.review.check()["status"], "PASS")
        self.replace("main.tex", r"\newcommand{\Prefix}{assets}", r"\newcommand{\Prefix}{other-assets}")
        with self.assertRaises(ReviewError): self.review.check()


if __name__ == "__main__":
    unittest.main()

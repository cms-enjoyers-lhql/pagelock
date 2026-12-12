"""Deterministic original examples and their narrow native-animation contract."""
import hashlib
import importlib.util
from io import BytesIO, StringIO
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

AVAILABLE = all(importlib.util.find_spec(name) for name in ('reportlab', 'pypdf', 'PIL'))
ROOT = Path(__file__).resolve().parents[3]


@unittest.skipUnless(AVAILABLE, 'optional example-builder dependencies are unavailable')
class ExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pypdf import PdfReader
        from PIL import Image
        cls.PdfReader, cls.Image = PdfReader, Image
        spec = importlib.util.spec_from_file_location('create_examples', ROOT/'tools/create_examples.py')
        cls.builder = importlib.util.module_from_spec(spec); spec.loader.exec_module(cls.builder)
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.output = Path(cls.temporary.name)/'first'
        with redirect_stdout(StringIO()): cls.builder.main(['--output', str(cls.output)])

    def read(self, name):
        return self.PdfReader(BytesIO((self.output/name).read_bytes()))

    def test_exact_rebuild_is_independent_of_output_directory(self):
        second = Path(self.temporary.name)/'another-directory'
        with redirect_stdout(StringIO()): self.builder.main(['--output', str(second)])
        for name in ('demo-slides.pdf', 'sample-document.pdf', 'demo-animation.gif'):
            self.assertEqual((self.output/name).read_bytes(), (second/name).read_bytes(), name)

    def test_native_frames_and_controls_have_matching_canonical_widget_fields(self):
        reader = self.read('demo-slides.pdf'); self.addCleanup(reader.close)
        self.assertEqual(len(reader.pages), 4)
        fields = reader.get_fields()
        expected = {'anm0', *(f'0.{index}' for index in range(4)), *self.builder.CONTROL_ACTIONS}
        self.assertEqual(set(fields), expected)
        page = reader.pages[3]
        widgets = {str(ref.get_object()['/T']): ref for ref in page['/Annots']}
        canonical = {str(ref.get_object()['/T']): ref for ref in reader.root_object['/AcroForm']['/Fields']}
        self.assertEqual(set(widgets), expected)
        for name, reference in widgets.items():
            self.assertEqual(reference, canonical[name])
            widget = reference.get_object()
            self.assertEqual(widget['/Ff'], 65536)
            self.assertTrue(widget['/AP']['/N'].get_data())
        frames = [widgets[f'0.{index}'].get_object() for index in range(4)]
        self.assertEqual([bool(frame['/F'] & 2) for frame in frames], [False, True, True, True])
        self.assertEqual(len({hashlib.sha256(frame['/AP']['/N'].get_data()).digest() for frame in frames}), 4)

    def test_only_reviewed_local_javascript_actions_exist(self):
        from pypdf.generic import IndirectObject
        reader = self.read('demo-slides.pdf'); self.addCleanup(reader.close)
        scripts = []
        for generation, objects in reader.xref.items():
            for number in objects:
                if number == 0: continue
                obj = IndirectObject(number, generation, reader).get_object()
                if isinstance(obj, dict):
                    self.assertFalse(set(obj)&{'/URI', '/Launch', '/EmbeddedFiles', '/EF', '/AF', '/OpenAction', '/XFA'})
                    if obj.get('/S') == '/JavaScript': scripts.append(str(obj['/JS']))
        expected = [self.builder.ANIMATION_SCRIPT, *self.builder.CONTROL_ACTIONS.values(), 'plShow(plFrame);', 'plStop();']
        self.assertCountEqual(scripts, expected)
        self.assertEqual(reader.root_object['/Names']['/JavaScript']['/Names'][0], 'PageLockDemo')
        self.assertEqual(reader.pages[3]['/AA']['/C']['/JS'], 'plStop();')
        self.assertIn('app.setInterval("plAdvance();", 500)', self.builder.ANIMATION_SCRIPT)
        self.assertIn('app.clearInterval(plTimer)', self.builder.ANIMATION_SCRIPT)

    def test_gif_has_four_original_distinct_timed_positions_and_no_comment(self):
        with self.Image.open(self.output/'demo-animation.gif') as image:
            self.assertEqual(image.n_frames, 4)
            self.assertEqual(image.size, self.builder.FRAME_SIZE)
            self.assertEqual(image.info['loop'], 0)
            self.assertNotIn('comment', image.info)
            hashes = set()
            for index in range(4):
                image.seek(index); self.assertEqual(image.info['duration'], 500)
                frame = image.convert('RGB')
                self.assertEqual(frame.getpixel((self.builder.FRAME_X[index], 99)), (233, 120, 103))
                hashes.add(hashlib.sha256(frame.tobytes()).digest()); frame.close()
            self.assertEqual(len(hashes), 4)

    def test_precise_rectangle_and_page_lock_instructions_are_visible_text(self):
        reader = self.read('demo-slides.pdf'); self.addCleanup(reader.close)
        first = ' '.join(reader.pages[0].extract_text().split())
        third = ' '.join(reader.pages[2].extract_text().split())
        for phrase in ('Select Laser once', 'Double-click ON THE PAGE.',
                       'HOLD the second press and drag.', 'Do not double-click the Laser button.'):
            self.assertIn(phrase, first)
        for phrase in ('upper-right lock', 'agents must not edit', 'Click again to unlock',
                       'persist outside the PDF', 'hidden in Present mode'):
            self.assertIn(phrase, third)

    def test_neutral_fixed_pdf_metadata_and_script_free_reading_document(self):
        for name, pages in [('demo-slides.pdf', 4), ('sample-document.pdf', 2)]:
            reader = self.read(name)
            self.assertEqual(len(reader.pages), pages)
            for key in ('/Author', '/Creator', '/Producer', '/Title'):
                self.assertEqual(reader.metadata[key], 'Presenter')
            for key in ('/CreationDate', '/ModDate'):
                self.assertEqual(reader.metadata[key], "D:20000101000000+00'00'")
            reader.close()
        reader = self.read('sample-document.pdf'); self.addCleanup(reader.close)
        self.assertNotIn('/JavaScript', reader.root_object.get('/Names', {}))
        self.assertNotIn('/AcroForm', reader.root_object)


if __name__ == '__main__':
    unittest.main()

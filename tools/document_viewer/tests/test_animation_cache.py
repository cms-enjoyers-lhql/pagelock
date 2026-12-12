"""Lossless extraction, conservative fallback, and compressed-cache limits."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import gc
import hashlib
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref
import zlib

from tools.document_viewer import animation_cache as module

if module.PdfReader is not None:
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                               EncodedStreamObject, NameObject, NumberObject,
                               TextStringObject)

# A tiny RGB JPEG fixture. Tests have no Pillow or image-codec dependency.
JPEG = base64.b64decode(
    '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAx'
    'NDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy'
    'MjIyMjIyMjL/wAARCAACAAMDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUF'
    'BAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVW'
    'V1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi'
    '4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC'
    'AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVm'
    'Z2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq'
    '8vP09fb3+Pn6/9oADAMBAAIRAxEAPwChRRRXyp96f//Z'
)


@dataclass(frozen=True)
class Snapshot:
    data: bytes
    sha256: str = ''


DOCUMENT = SimpleNamespace(kind='pdf', absolute_path='/never/read/this.pdf')


def numbers(values):
    return ArrayObject([NumberObject(value) for value in values])


def fixture(*, count=101, families=1, ascii85=False, tail=b'', image_update=None,
            frame_update=None, controller_update=None, gap=False, marker=''):
    """Nested TeX-like APs and indirect Annots reproduce the real PDF shape."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=200)
    image = EncodedStreamObject()
    image._data = base64.a85encode(JPEG, adobe=True) if ascii85 else JPEG
    image.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
                  NameObject('/Width'): NumberObject(3), NameObject('/Height'): NumberObject(2),
                  NameObject('/BitsPerComponent'): NumberObject(8), NameObject('/ColorSpace'): NameObject('/DeviceRGB'),
                  NameObject('/Filter'): ArrayObject([NameObject('/ASCII85Decode'), NameObject('/DCTDecode')]) if ascii85 else NameObject('/DCTDecode')})
    if image_update: image_update(image)
    image_ref = writer._add_object(image)

    def form(data, bbox, resource_name=None, target=None):
        stream = DecodedStreamObject(); stream.set_data(data)
        resources = DictionaryObject()
        if target is not None:
            resources[NameObject('/XObject')] = DictionaryObject({NameObject(resource_name): target})
        stream.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
                       NameObject('/BBox'): numbers(bbox), NameObject('/Resources'): resources})
        return writer._add_object(stream)

    inner = form(b'BT /F1 12 Tf 14 TL ET q 3 0 0 2 0 0 cm /Image Do Q'+tail, [0, 0, 3, 2], '/Image', image_ref)
    outer = form(b'0 G 0 g q 1 0 0 1 -5 -7 cm /Inner Do Q', [-5, -7, -2, -5], '/Inner', inner)
    empty = form(b'0 G 0 g', [0, 0, 1, 1])
    refs, expected = [], []
    for family in range(families):
        family_refs = []
        for index in range(count):
            annotation = DictionaryObject({NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Widget'),
                NameObject('/FT'): NameObject('/Btn'), NameObject('/Ff'): NumberObject(65536),
                NameObject('/T'): TextStringObject(f'{family}.{index+int(gap and index == count-1)}'),
                NameObject('/Rect'): numbers([10, 20, 40, 40]), NameObject('/AP'): DictionaryObject({NameObject('/N'): outer})})
            if frame_update and index == count-1: frame_update(annotation)
            reference = writer._add_object(annotation); refs.append(reference); family_refs.append(f'{reference.idnum}R')
        controller = DictionaryObject({NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Widget'),
            NameObject('/FT'): NameObject('/Btn'), NameObject('/Ff'): NumberObject(65536), NameObject('/T'): TextStringObject(f'anm{family}'),
            NameObject('/Rect'): numbers([10, 20, 40, 40]), NameObject('/AP'): DictionaryObject({NameObject('/N'): empty})})
        if controller_update: controller_update(controller)
        reference = writer._add_object(controller); refs.append(reference)
        expected.append((family_refs, f'{reference.idnum}R'))
    page[NameObject('/Annots')] = writer._add_object(ArrayObject(refs))
    writer.add_metadata({'/Fixture': marker})
    output = BytesIO(); writer.write(output); writer.close()
    return Snapshot(output.getvalue()), expected


@unittest.skipIf(module.PdfReader is None, 'optional pypdf is unavailable')
class AnimationCacheTests(unittest.TestCase):
    def test_original_codestream_identity_and_geometry(self):
        snapshot, expected = fixture()
        cache = module.AnimationCache(); manifest = cache.manifest(DOCUMENT, snapshot)
        self.assertEqual(manifest['pdf_sha256'], hashlib.sha256(snapshot.data).hexdigest())
        page, = manifest['pages']; ids, controller = expected[0]
        self.assertEqual(page['page'], 1)
        self.assertEqual(page['skip_ids'], ids+[controller])
        self.assertEqual([row['index'] for row in page['frames']], list(range(101)))
        self.assertEqual(page['frames'][0]['imageBox'], [0, 0, 1, 1])
        self.assertEqual(page['frames'][0]['width'], 3)
        self.assertEqual(page['frames'][0]['height'], 2)
        for identifier in ids: self.assertEqual(cache.frame(DOCUMENT, snapshot, identifier), JPEG)
        self.assertEqual(next(iter(cache._entries.values())).size, len(JPEG))
        # The bytes returned are the original pypdf encoded image stream.
        reader = module.PdfReader(BytesIO(snapshot.data))
        ap = reader.pages[0]['/Annots'][0].get_object()['/AP']['/N']
        source = ap['/Resources']['/XObject']['/Inner']['/Resources']['/XObject']['/Image']
        self.assertEqual(cache.frame(DOCUMENT, snapshot, ids[0]), source._data)
        reader.close()

    def test_ascii85_transport_is_removed_without_jpeg_reencoding(self):
        snapshot, expected = fixture(ascii85=True)
        cache = module.AnimationCache()
        self.assertEqual(cache.frame(DOCUMENT, snapshot, expected[0][0][0]), JPEG)

    def test_every_unsupported_frame_keeps_complete_family_native(self):
        cases = [dict(tail=b' 0 0 1 1 re f'), dict(tail=b' BT (text) Tj ET'), dict(tail=b' /State gs'),
                 dict(image_update=lambda im: im.__setitem__(NameObject('/Mask'), numbers([0, 0, 0, 0, 0, 0]))),
                 dict(image_update=lambda im: im.__setitem__(NameObject('/F'), TextStringObject('/etc/passwd'))),
                 dict(image_update=lambda im: im.__setitem__(NameObject('/Width'), NumberObject(4))),
                 dict(image_update=lambda im: im.__setitem__(NameObject('/Decode'), numbers([1, 0, 0, 1, 0, 1]))),
                 dict(frame_update=lambda annotation: annotation.__setitem__(NameObject('/Rect'), numbers([10, 20, 41, 40]))),
                 dict(controller_update=lambda annotation: annotation.__setitem__(NameObject('/AP'), DictionaryObject()))]
        for kwargs in cases:
            with self.subTest(kwargs=list(kwargs)):
                snapshot, _ = fixture(**kwargs)
                self.assertEqual(module.AnimationCache().manifest(DOCUMENT, snapshot)['pages'], [])

    def test_contiguous_large_families_only_and_global_frame_bound(self):
        for kwargs in (dict(count=module.MIN_FRAMES-1), dict(gap=True)):
            snapshot, _ = fixture(**kwargs)
            self.assertEqual(module.AnimationCache().manifest(DOCUMENT, snapshot)['pages'], [])
        snapshot, _ = fixture(families=2)
        page, = module.AnimationCache(max_frames=150).manifest(DOCUMENT, snapshot)['pages']
        self.assertEqual(len(page['families']), 1)
        self.assertEqual(len(page['frames']), 101)

    def test_document_budget_is_atomic_and_lru_is_bounded(self):
        snapshot, _ = fixture()
        self.assertEqual(module.AnimationCache(max_document_bytes=len(JPEG)-1).manifest(DOCUMENT, snapshot)['pages'], [])
        cache = module.AnimationCache(max_document_bytes=len(JPEG), max_total_bytes=2*len(JPEG), max_entries=2)
        digests = []
        for index in range(3):
            snapshot, _ = fixture(marker=str(index))
            digests.append(cache.manifest(DOCUMENT, snapshot)['pdf_sha256'])
        self.assertEqual(list(cache._entries), digests[1:])
        self.assertLessEqual(sum(entry.size for entry in cache._entries.values()), 2*len(JPEG))

    def test_snapshot_identity_and_manifest_are_isolated(self):
        snapshot, expected = fixture()
        cache = module.AnimationCache()
        manifest = cache.manifest(DOCUMENT, snapshot); manifest['pages'].clear()
        self.assertTrue(cache.manifest(DOCUMENT, snapshot)['pages'])
        bad = Snapshot(snapshot.data, '0'*64)
        self.assertEqual(cache.manifest(DOCUMENT, bad)['pages'], [])
        with self.assertRaises(KeyError): cache.frame(DOCUMENT, bad, expected[0][0][0])
        self.assertEqual(cache.manifest(SimpleNamespace(kind='gif'), snapshot)['pages'], [])
        for identifier in ('../../etc/passwd', '/path.pdf', '0R', '1R0', 1, '1R'*100):
            with self.subTest(identifier=identifier), self.assertRaises(KeyError):
                cache.frame(DOCUMENT, snapshot, identifier)

    def test_source_snapshot_is_not_retained_by_cache(self):
        snapshot, _ = fixture(); reference = weakref.ref(snapshot)
        cache = module.AnimationCache(); cache.manifest(DOCUMENT, snapshot)
        del snapshot; gc.collect()
        self.assertIsNone(reference())
        self.assertTrue(all(isinstance(value, bytes) for entry in cache._entries.values() for value in entry.frames.values()))

    def test_optional_dependency_and_malformed_pdf_fall_back(self):
        snapshot, _ = fixture()
        with patch.object(module, 'PdfReader', None):
            self.assertEqual(module.AnimationCache().manifest(DOCUMENT, snapshot)['pages'], [])
        for data in (b'not a PDF', b'%PDF-1.7\nbroken'):
            self.assertEqual(module.AnimationCache().manifest(DOCUMENT, Snapshot(data))['pages'], [])

    def test_only_registered_bytes_are_used_without_opening_paths(self):
        snapshot, _ = fixture()
        with patch('builtins.open', side_effect=AssertionError('unexpected file access')):
            self.assertTrue(module.AnimationCache().manifest(DOCUMENT, snapshot)['pages'])

    def test_form_decompression_is_bounded_before_parser(self):
        stream = EncodedStreamObject(); stream._data = zlib.compress(b'q '*(module.MAX_FORM_BYTES+1))
        stream[NameObject('/Filter')] = NameObject('/FlateDecode')
        with self.assertRaises(module.UnsupportedAppearance): module._form_data(stream)

    def test_recursive_appearance_and_generation_identity(self):
        form = DecodedStreamObject(); form.set_data(b'/Self Do')
        form.update({NameObject('/Subtype'): NameObject('/Form'), NameObject('/BBox'): numbers([0, 0, 1, 1]),
                     NameObject('/Resources'): DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/Self'): form})})})
        with self.assertRaisesRegex(module.UnsupportedAppearance, 'nesting'):
            module._extract(form, None)
        self.assertEqual(module._annotation_id(SimpleNamespace(idnum=123, generation=4)), '123R4')

    def test_simultaneous_frame_requests_build_manifest_once(self):
        snapshot, expected = fixture(); cache = module.AnimationCache()
        with patch.object(cache, '_build', wraps=cache._build) as build:
            with ThreadPoolExecutor(max_workers=8) as executor:
                frames = list(executor.map(lambda _: cache.frame(DOCUMENT, snapshot, expected[0][0][0]), range(24)))
        self.assertEqual(frames, [JPEG]*24)
        self.assertEqual(build.call_count, 1)


if __name__ == '__main__':
    unittest.main()

"""Synthetic PDF upload boundaries; no parser, real document, or live service."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from tools.document_viewer.pdf_import import CHUNK_BYTES, PdfImportError, PdfImportStore

PDF = b'%PDF-1.7\nsynthetic fixture\n%%EOF\n'


class ObservedStream(BytesIO):
    def __init__(self, data, short_reads=False):
        super().__init__(data)
        self.requests = []
        self.short_reads = short_reads

    def read(self, count=-1):
        self.requests.append(count)
        if count <= 0 or count > CHUNK_BYTES:
            raise AssertionError('Read must have a bounded positive size')
        return super().read(min(count, 13) if self.short_reads else count)


class PdfImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root/'private-imports'
        self.store = PdfImportStore(self.directory)

    def assert_error(self, data, length, filename, status, code):
        with self.assertRaises(PdfImportError) as caught:
            self.store.receive(BytesIO(data), length, filename)
        self.assertEqual((caught.exception.status, caught.exception.code), (status, code))
        self.assertFalse(self.directory.exists() and list(self.directory.iterdir()))

    def test_exact_original_bytes_private_modes_and_digest_storage(self):
        result = self.store.receive(BytesIO(PDF), len(PDF), 'Example.PDF')
        digest = hashlib.sha256(PDF).hexdigest()
        self.assertEqual(result.path, self.directory/(digest+'.pdf'))
        self.assertEqual((result.title, result.sha256, result.created), ('Example', digest, True))
        self.assertEqual(result.path.read_bytes(), PDF)
        self.assertEqual(list(self.directory.iterdir()), [result.path])
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE(result.path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)

    def test_unicode_and_fake_paths_are_only_display_names(self):
        for name in ('../../Документ.pdf', r'C:\fakepath\Документ.pdf', '/absolute/path/Документ.pdf'):
            with self.subTest(name=name):
                result = self.store.receive(BytesIO(PDF), len(PDF), name)
                self.assertEqual(result.title, 'Документ')
                self.assertEqual(result.path.parent, self.directory)
        self.assertEqual(len(list(self.directory.iterdir())), 1)
        self.assertFalse((self.root/'Документ.pdf').exists())

    def test_unsupported_and_invalid_names_never_create_storage(self):
        for name in ('file.png', 'file.pdf.exe', 'file', 'file.pdf '):
            with self.subTest(name=name):
                self.assert_error(PDF, len(PDF), name, 400, 'UNSUPPORTED_TYPE')
        for name in ('', '.pdf', '/', '\\', 'a'*256+'.pdf', 'a\n.pdf', 'a\x00.pdf', 'a\r.pdf', None, 42):
            with self.subTest(name=name):
                self.assert_error(PDF, len(PDF), name, 400, 'INVALID_FILENAME')
        self.assertFalse(self.directory.exists())

    def test_length_validation_and_limit_before_reading(self):
        for length in (0, -1, True, False, None, '12', 3.5):
            with self.subTest(length=length):
                self.assert_error(PDF, length, 'file.pdf', 400, 'INVALID_LENGTH')
        self.store = PdfImportStore(self.directory, max_file_bytes=len(PDF)-1)
        self.assert_error(PDF, len(PDF), 'file.pdf', 413, 'PDF_TOO_LARGE')
        self.assertFalse(self.directory.exists())

    def test_pdf_start_and_complete_end_are_required(self):
        for data in (b'not PDF', b'\n'+PDF, b'%PDF-1.7\nincomplete', PDF+b'x'*1024, b''):
            with self.subTest(size=len(data)):
                self.assert_error(data, max(1, len(data)), 'file.pdf', 400 if not data else 422,
                                  'TRUNCATED_UPLOAD' if not data else 'INVALID_PDF')

    def test_truncation_and_stream_errors_clean_partial_files(self):
        self.assert_error(PDF, len(PDF)+1, 'file.pdf', 400, 'TRUNCATED_UPLOAD')
        class BrokenStream:
            def __init__(self): self.calls = 0
            def read(self, count):
                self.calls += 1
                if self.calls == 1: return b'%PDF-'
                raise OSError('synthetic stream failure')
        with self.assertRaises(PdfImportError) as caught:
            self.store.receive(BrokenStream(), 50, 'file.pdf')
        self.assertEqual(caught.exception.code, 'IMPORT_FAILED')
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_streamed_reads_are_bounded_and_respect_content_length(self):
        data = b'%PDF-'+b'x'*(CHUNK_BYTES*2)+b'\n%%EOF\n'
        stream = ObservedStream(data+b'bytes beyond this HTTP body')
        result = self.store.receive(stream, len(data), 'large.pdf')
        self.assertEqual(result.path.read_bytes(), data)
        self.assertEqual(sum(stream.requests), len(data))
        self.assertEqual(stream.read(10), b'bytes beyo')
        short = ObservedStream(PDF, short_reads=True)
        self.assertTrue(self.store.receive(short, len(PDF), 'short-reads.pdf').created)
        self.assertGreater(len(short.requests), 1)

    def test_concurrent_duplicates_publish_once_without_garbage(self):
        def receive(index):
            return PdfImportStore(self.directory).receive(BytesIO(PDF), len(PDF), f'file-{index}.pdf')
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(receive, range(24)))
        self.assertEqual(sum(result.created for result in results), 1)
        self.assertEqual(len({result.path for result in results}), 1)
        self.assertEqual(results[0].path.read_bytes(), PDF)
        self.assertEqual(list(self.directory.iterdir()), [results[0].path])

    def test_corrupt_existing_entry_is_never_overwritten(self):
        self.directory.mkdir()
        target = self.directory/(hashlib.sha256(PDF).hexdigest()+'.pdf')
        wrong = b'x'*len(PDF); target.write_bytes(wrong)
        with self.assertRaises(PdfImportError) as caught:
            self.store.receive(BytesIO(PDF), len(PDF), 'file.pdf')
        self.assertEqual(caught.exception.code, 'IMPORT_FAILED')
        self.assertEqual(target.read_bytes(), wrong)
        self.assertEqual(list(self.directory.iterdir()), [target])

    @unittest.skipUnless(hasattr(os, 'symlink'), 'symlinks unavailable')
    def test_existing_symlink_is_not_followed_or_overwritten(self):
        self.directory.mkdir()
        outside = self.root/'outside.txt'; outside.write_bytes(PDF)
        target = self.directory/(hashlib.sha256(PDF).hexdigest()+'.pdf'); target.symlink_to(outside)
        with self.assertRaises(PdfImportError):
            self.store.receive(BytesIO(PDF), len(PDF), 'file.pdf')
        self.assertTrue(target.is_symlink())
        self.assertEqual(outside.read_bytes(), PDF)
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_publication_failure_cleans_upload_and_returns_generic_error(self):
        with patch('tools.document_viewer.pdf_import.os.link', side_effect=OSError('synthetic private path')):
            with self.assertRaises(PdfImportError) as caught:
                self.store.receive(BytesIO(PDF), len(PDF), 'file.pdf')
        self.assertEqual((caught.exception.status, caught.exception.code), (500, 'IMPORT_FAILED'))
        self.assertNotIn('synthetic private path', str(caught.exception))
        self.assertEqual(list(self.directory.iterdir()), [])


if __name__ == '__main__':
    unittest.main()

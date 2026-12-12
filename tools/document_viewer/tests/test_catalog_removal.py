"""List removal/undo keeps document bytes and publisher metadata untouched."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.document_viewer.catalog import Catalog, CatalogError


def entry(identifier, **extra):
    return {'id': identifier, 'title': 'Document '+identifier, 'path': identifier+'.pdf', **extra}


class CatalogRemovalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root/'documents.json'
        self.catalog = Catalog(self.path, self.root)
        self.write([entry('a'), entry('b'), entry('c')], 'a')

    def write(self, documents, default, **extra):
        self.path.write_text(json.dumps({'version': 1, 'default_document': default,
                                        'documents': documents, 'root': str(self.root),
                                        'custom': {'preserved': [1, 'text']}, **extra}), encoding='utf-8')

    def ids(self):
        default, documents = self.catalog.entries()
        return default, [document.id for document in documents]

    def test_default_and_nondefault_removal_and_restore_position(self):
        record = self.catalog.remove('b')
        self.assertEqual((record['position'], record['was_default']), (1, False))
        self.assertEqual(record['document'], entry('b'))
        self.assertRegex(record['token'], r'^[0-9a-f]{32}$')
        self.assertEqual(self.ids(), ('a', ['a', 'c']))
        self.assertEqual(self.catalog.restore(record['token']).id, 'b')
        self.assertEqual(self.ids(), ('a', ['a', 'b', 'c']))
        self.assertEqual(self.catalog.read()['recently_removed'], [])
        record = self.catalog.remove('a')
        self.assertEqual(self.ids(), ('b', ['b', 'c']))
        self.assertTrue(record['was_default'])
        self.catalog.restore(record['token'])
        self.assertEqual(self.ids(), ('a', ['a', 'b', 'c']))

    def test_remove_last_default_uses_previous_entry(self):
        self.write([entry('a'), entry('b'), entry('c')], 'c')
        self.catalog.remove('c')
        self.assertEqual(self.ids(), ('b', ['a', 'b']))

    def test_empty_catalog_reopens_and_first_registration_sets_default(self):
        self.write([entry('a')], 'a')
        record = self.catalog.remove('a')
        reopened = Catalog(self.path, self.root)
        self.assertEqual(reopened.entries(), (None, []))
        with self.assertRaises(KeyError): reopened.document()
        document, created = reopened.register('новый.pdf', 'Новый', 'new')
        self.assertTrue(created)
        self.assertEqual(reopened.entries()[0], document.id)
        reopened.remove('new')
        self.assertEqual(reopened.restore(record['token']).id, 'a')
        self.assertEqual(self.ids(), ('a', ['a']))

    def test_nondefault_restore_into_empty_catalog_becomes_default(self):
        first = self.catalog.remove('b')
        self.catalog.remove('a'); self.catalog.remove('c')
        self.catalog.restore(first['token'])
        self.assertEqual(self.ids(), ('b', ['b']))

    def test_full_original_metadata_root_extras_and_unicode_survive_restore(self):
        original = entry('talk', title='Доклад — 測定', pdf_scripting=True,
            version_file='release.json', version_key='edition', custom_metadata={'x': [1, 2]},
            slide_review={'state_file': 'state.json', 'publication_file': 'published.json',
                'main_source': 'main.tex', 'backup_source': 'backup.tex',
                'asset_root': 'assets', 'shared_files': ['preamble.tex']})
        self.write([original, entry('b')], 'talk', future_extension={'arbitrary': True})
        before = self.catalog.read()
        record = self.catalog.remove('talk')
        self.assertEqual(record['document'], original)
        restored = self.catalog.restore(record['token'])
        after = self.catalog.read()
        self.assertEqual(after['documents'], before['documents'])
        for name in ('root', 'custom', 'future_extension'):
            self.assertEqual(after[name], before[name])
        self.assertTrue(restored.pdf_scripting)
        self.assertEqual(restored.version_key, 'edition')
        self.assertEqual(restored.slide_review, original['slide_review'])

    def test_unknown_id_and_token_are_noop_and_invalid_token_rejected(self):
        before = self.path.read_bytes()
        for operation in (lambda: self.catalog.remove('unknown'), lambda: self.catalog.restore('0'*32)):
            with self.assertRaises(KeyError): operation()
            self.assertEqual(self.path.read_bytes(), before)
        for token in ('', '../path', 'g'*32, True, None, 'a'*31):
            with self.subTest(token=token), self.assertRaises(CatalogError):
                self.catalog.restore(token)
            self.assertEqual(self.path.read_bytes(), before)

    def test_existing_path_consumes_token_without_overwriting_current_metadata(self):
        removed = self.catalog.remove('b')
        current, created = self.catalog.register('b.pdf', 'Current title', 'current', pdf_scripting=True)
        self.assertTrue(created)
        active_before = deepcopy(self.catalog.read()['documents'])
        restored = self.catalog.restore(removed['token'])
        self.assertEqual(restored, current)
        self.assertEqual(self.catalog.read()['documents'], active_before)
        self.assertEqual(self.catalog.read()['recently_removed'], [])
        with self.assertRaises(KeyError): self.catalog.restore(removed['token'])

    def test_conflicting_identity_preserves_token_and_exact_catalog_bytes(self):
        removed = self.catalog.remove('b')
        self.catalog.register('different.pdf', 'New B', 'b')
        before = self.path.read_bytes()
        with self.assertRaises(CatalogError): self.catalog.restore(removed['token'])
        self.assertEqual(self.path.read_bytes(), before)
        # A matching path under a third id must not mask the identity conflict.
        self.catalog.register('b.pdf', 'Other', 'other')
        before = self.path.read_bytes()
        with self.assertRaises(CatalogError): self.catalog.restore(removed['token'])
        self.assertEqual(self.path.read_bytes(), before)

    def test_history_keeps_only_last_twenty_records(self):
        self.write([entry('doc'+str(index)) for index in range(21)], 'doc0')
        removed = [self.catalog.remove('doc'+str(index)) for index in range(21)]
        records = self.catalog.read()['recently_removed']
        self.assertEqual(records, removed[1:])
        with self.assertRaises(KeyError): self.catalog.restore(removed[0]['token'])
        self.catalog.restore(removed[-1]['token'])
        self.assertEqual(self.ids(), ('doc20', ['doc20']))

    def test_malformed_records_and_empty_default_are_rejected(self):
        valid = {'document': entry('removed'), 'token': '1'*32, 'position': 0, 'was_default': False}
        cases = [None, {}, [None], [dict(valid, token=True)], [dict(valid, token='g'*32)],
                 [dict(valid, position=True)], [dict(valid, position=-1)], [dict(valid, was_default=0)],
                 [dict(valid, document=[])], [dict(valid, unexpected=1)], [valid, valid], [valid]*21]
        for records in cases:
            with self.subTest(records=records):
                self.write([entry('a')], 'a', recently_removed=records)
                with self.assertRaises(CatalogError): self.catalog.entries()
        for documents, default in (([], 'a'), ([], ''), ([entry('a')], None)):
            self.write(documents, default)
            with self.assertRaises(CatalogError): self.catalog.entries()
        self.write([], None)
        self.assertEqual(self.catalog.entries(), (None, []))

    def test_document_import_copy_and_sidecar_bytes_are_never_touched(self):
        files = ['private/pdfs/opaque.pdf', 'original.pdf', 'release.json', 'state.json',
                 'published.json', 'main.tex', 'backup.tex', 'preamble.tex']
        for index, name in enumerate(files):
            target = self.root/name; target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(('immutable '+str(index)).encode())
        original = entry('a', path='private/pdfs/opaque.pdf', version_file='release.json',
            slide_review={'state_file': 'state.json', 'publication_file': 'published.json',
                'main_source': 'main.tex', 'backup_source': 'backup.tex', 'asset_root': '.',
                'shared_files': ['preamble.tex']})
        self.write([original], 'a')
        before = {name: (self.root/name).read_bytes() for name in files}
        real_open, real_unlink = Path.open, Path.unlink
        def open_only_catalog(path, *args, **kwargs):
            self.assertEqual(path, self.catalog.path, 'Removal/restore may read only catalog contents')
            return real_open(path, *args, **kwargs)
        def unlink_only_catalog_temporary(path, *args, **kwargs):
            self.assertTrue(path.name.startswith('.catalog-'))
            return real_unlink(path, *args, **kwargs)
        with patch.object(Path, 'open', autospec=True, side_effect=open_only_catalog), \
             patch.object(Path, 'unlink', autospec=True, side_effect=unlink_only_catalog_temporary):
            removed = self.catalog.remove('a')
            self.catalog.restore(removed['token'])
        self.assertEqual({name: (self.root/name).read_bytes() for name in files}, before)

    def test_failed_atomic_write_keeps_original_bytes_and_no_temporary_files(self):
        before = self.path.read_bytes()
        with patch.object(Path, 'replace', side_effect=OSError('synthetic failure')):
            with self.assertRaises(OSError): self.catalog.remove('a')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.glob('.catalog-*')), [])

    def test_concurrent_register_and_remove_share_one_serialized_catalog(self):
        self.write([entry('old'+str(index)) for index in range(20)], 'old0')
        def operation(index):
            if index % 2:
                return self.catalog.remove('old'+str(index//2))
            return self.catalog.register('new'+str(index//2)+'.pdf', document_id='new'+str(index//2))
        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(operation, range(40)))
        _, documents = self.catalog.entries()
        self.assertEqual({doc.id for doc in documents}, {'new'+str(index) for index in range(20)})
        self.assertEqual(len(self.catalog.read()['recently_removed']), 20)
        self.assertEqual(list(self.root.glob('.catalog-*')), [])


if __name__ == '__main__':
    unittest.main()

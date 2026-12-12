"""Standalone paths, first-run persistence and isolated login service definition."""
from pathlib import Path
import io
import json
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.document_viewer import cli, service


class StandaloneTests(unittest.TestCase):
    def test_first_run_has_two_real_pdf_examples_and_preserves_existing_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory); path = base/'settings/documents.json'
            catalog, root = cli.initialize(path, base/'documents')
            self.assertEqual(root, (base/'documents').resolve())
            default, documents = cli.Catalog(catalog, root).entries()
            self.assertEqual(default, 'demo-slides')
            self.assertEqual([document.id for document in documents], ['demo-slides', 'sample-document'])
            for document in documents:
                self.assertEqual(document.kind, 'pdf')
                self.assertTrue(document.absolute_path.is_file())
                self.assertTrue(document.absolute_path.read_bytes().startswith(b'%PDF-'))
                self.assertEqual(document.pdf_scripting, document.id == 'demo-slides')
            before = catalog.read_bytes()
            self.assertEqual(cli.initialize(catalog)[1], root)
            self.assertEqual(catalog.read_bytes(), before)

    def test_existing_demo_scripting_opt_out_is_not_changed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'documents.json'
            cli.initialize(path)
            value = json.loads(path.read_text())
            value['documents'][0]['pdf_scripting'] = False
            path.write_text(json.dumps(value))
            before = path.read_bytes()
            catalog, root = cli.initialize(path)
            self.assertFalse(cli.Catalog(catalog, root).document('demo-slides').pdf_scripting)
            self.assertEqual(path.read_bytes(), before)

    def test_initialization_does_not_repopulate_a_deliberately_empty_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / 'documents.json'
            before = json.dumps({'version': 1, 'root': str(root), 'default_document': None,
                                 'documents': [], 'custom_setting': 'preserve'}).encode()
            catalog.write_bytes(before)
            self.assertEqual(cli.initialize(catalog), (catalog.resolve(), root.resolve()))
            self.assertEqual(catalog.read_bytes(), before)

    def test_service_uses_installed_module_and_its_own_label_and_paths(self):
        value = service.definition('/state/catalog.json', '/documents', '/cache/pdfjs', 8767, '/venv/bin/python')
        self.assertEqual(value['Label'], 'local.document-reader')
        self.assertEqual(value['ProgramArguments'][:3], ['/venv/bin/python', '-m', 'document_viewer'])
        self.assertTrue(value['RunAtLoad']); self.assertTrue(value['KeepAlive'])
        self.assertEqual(value['WorkingDirectory'], str(Path.home()))
        self.assertTrue(Path(value['StandardOutPath']).is_relative_to(Path.home()/'Library/Logs'))
        self.assertNotIn(str(Path(__file__).resolve().parent), str(value))

    def test_non_mac_autostart_does_not_run_launchctl(self):
        with patch.object(service.sys, 'platform', 'linux'), patch.object(service, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'macOS'):
                service.control('uninstall', 8767)
            run.assert_not_called()

    def test_config_locations_do_not_point_inside_the_package(self):
        with patch.object(cli.sys, 'platform', 'darwin'):
            config, cache = cli.user_directories()
        self.assertEqual(config, Path.home()/'Library/Application Support/DocumentReader')
        self.assertEqual(cache, Path.home()/'Library/Caches/DocumentReader')

    def test_foreground_listener_cannot_count_as_login_job_startup(self):
        with patch.object(service.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps({'service':'document-reader','pid':12}).encode())):
            self.assertFalse(service.healthy(8767, expected_pid=34))
        with patch.object(service.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps({'service':'document-reader','pid':34}).encode())):
            self.assertTrue(service.healthy(8767, expected_pid=34))

    def test_occupied_port_is_rejected_before_changing_login_settings(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0)); listener.listen()
            status = subprocess.CompletedProcess([], 113, stdout='', stderr='not loaded')
            with patch.object(service.sys, 'platform', 'darwin'), patch.object(service, 'owned_plist'), patch.object(service, 'run', return_value=status) as run:
                with self.assertRaisesRegex(RuntimeError, 'in use'):
                    service.install('/catalog', '/documents', '/pdfjs', listener.getsockname()[1])
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[:2], ('launchctl', 'print'))


if __name__ == '__main__':
    unittest.main()

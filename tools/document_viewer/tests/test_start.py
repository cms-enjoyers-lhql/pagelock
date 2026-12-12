"""One-command setup boundaries without changing a real environment or launching a server."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[3] / 'start.py'
spec = importlib.util.spec_from_file_location('presenter_start', SOURCE)
start = importlib.util.module_from_spec(spec)
spec.loader.exec_module(start)


class StartTests(unittest.TestCase):
    def fixture(self, temporary):
        root = (Path(temporary) / 'repository with spaces').resolve()
        root.mkdir()
        (root / 'pyproject.toml').write_text('[project]\nname="presenter"\n')
        directory = Path(temporary) / 'environment with spaces'
        return root, directory

    @staticmethod
    def fake_environment(directory):
        (directory / 'pyvenv.cfg').write_text('home = test\n')
        python = start.environment_python(directory)
        python.parent.mkdir(exist_ok=True)
        python.write_text('test interpreter')

    def test_help_and_invalid_port_do_not_create_an_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / 'not-created'
            result = subprocess.run([sys.executable, str(SOURCE), '--venv-dir', str(directory), '--help'],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--port', result.stdout)
            self.assertFalse(directory.exists())
            with patch.object(start, 'prepare_environment') as prepare:
                with self.assertRaises(SystemExit) as error:
                    start.main(['--port', '0', '--venv-dir', str(directory)])
                self.assertEqual(error.exception.code, 2)
                prepare.assert_not_called()
            self.assertFalse(directory.exists())

    def test_install_once_editable_source_updates_and_metadata_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, directory = self.fixture(temporary)
            with patch.object(start.venv, 'EnvBuilder') as builder, \
                    patch.object(start, 'imports_work', return_value=True), \
                    patch.object(start.subprocess, 'run') as run:
                builder.return_value.create.side_effect = self.fake_environment
                python = start.prepare_environment(root, directory)
                self.assertEqual(python, start.environment_python(directory))
                self.assertEqual(builder.call_count, 1)
                first = run.call_args.args[0]
                self.assertEqual(first[-2:], ['--editable', str(root)])
                self.assertNotIn('shell', run.call_args.kwargs)
                self.assertEqual(run.call_args.kwargs['cwd'], root)
                self.assertTrue((directory / '.presenter-install.json').is_file())
                run.reset_mock()
                start.prepare_environment(root, directory)
                (root / 'application.py').write_text('updated source\n')
                start.prepare_environment(root, directory)
                run.assert_not_called()
                (root / 'pyproject.toml').write_text('[project]\nname="presenter"\ndependencies=["pypdf"]\n')
                start.prepare_environment(root, directory)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(builder.call_count, 1)

    def test_failed_install_is_not_marked_ready_or_executed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, directory = self.fixture(temporary)
            with patch.object(start, 'ROOT', root), \
                    patch.object(start.venv, 'EnvBuilder') as builder, \
                    patch.object(start.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['pip'])), \
                    patch.object(start.os, 'execv') as execute:
                builder.return_value.create.side_effect = self.fake_environment
                self.assertEqual(start.main(['--venv-dir', str(directory)]), 1)
                execute.assert_not_called()
            self.assertFalse((directory / '.presenter-install.json').exists())

    def test_unrelated_directory_is_untouched(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, directory = self.fixture(temporary)
            directory.mkdir()
            document = directory / 'existing-user-file.txt'
            document.write_text('preserve me')
            with patch.object(start.venv, 'EnvBuilder') as builder:
                with self.assertRaisesRegex(RuntimeError, 'not a virtual environment'):
                    start.prepare_environment(root, directory)
                builder.assert_not_called()
            self.assertEqual(list(directory.iterdir()), [document])
            self.assertEqual(document.read_text(), 'preserve me')

    def test_exec_uses_argument_list_and_preserves_paths_with_spaces(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, directory = self.fixture(temporary)
            python = start.environment_python(directory)
            config, runtime = root / 'private config.json', root / 'PDF runtime'
            with patch.object(start, 'ROOT', root), \
                    patch.object(start, 'prepare_environment', return_value=python) as prepare, \
                    patch.object(start.os, 'execv') as execute:
                self.assertEqual(start.main(['--venv-dir', str(directory), '--port', '9887',
                                             '--config', str(config), '--pdfjs-dir', str(runtime)]), 0)
                prepare.assert_called_once_with(root, directory)
                execute.assert_called_once_with(str(python), [str(python), '-m', 'document_viewer',
                    '--config', str(config), '--pdfjs-dir', str(runtime), 'serve', '--port', '9887'])

    def test_mac_launcher_handles_a_checkout_path_with_spaces(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'Presenter checkout'
            root.mkdir()
            (root / 'start.command').write_bytes(SOURCE.with_suffix('.command').read_bytes())
            (root / 'start.py').write_text('import sys; print("forwarded:", sys.argv[1:])\n')
            result = subprocess.run(['/bin/sh', str(root / 'start.command'), '--port', '9887'],
                                    capture_output=True, text=True, cwd=temporary)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("forwarded: ['--port', '9887']", result.stdout)


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""Create a local environment once, then run Presenter without opening a browser."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import venv

ROOT = Path(__file__).resolve().parent


def environment_python(directory: Path) -> Path:
    return directory / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


@contextmanager
def environment_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / '.presenter-start.lock').open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0)
            if not stream.read(1):
                stream.write(b'0'); stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def installation_key(root: Path) -> str:
    # Editable installation picks up source changes immediately. Only package
    # metadata/dependency changes or a moved checkout require another pip install.
    data = (root / 'pyproject.toml').read_bytes()
    return hashlib.sha256(data + b'\0' + os.fsencode(str(root.resolve()))).hexdigest()


def imports_work(python: Path, root: Path) -> bool:
    probe = ('import sys; from pathlib import Path; import pypdf, document_viewer.cli; '
             'from importlib.metadata import version; version("presenter"); '
             'assert Path(document_viewer.cli.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())')
    result = subprocess.run([str(python), '-c', probe, str(root)],
                            cwd=root, capture_output=True, text=True)
    return result.returncode == 0


def prepare_environment(root: Path, directory: Path) -> Path:
    root = root.resolve()
    directory = directory.expanduser().absolute()
    desired = installation_key(root)
    if (directory.exists() and not (directory / 'pyvenv.cfg').is_file()
            and not (directory / '.presenter-start.lock').exists()
            and any(directory.iterdir())):
        raise RuntimeError(f'{directory} is not a virtual environment; choose another --venv-dir')
    with environment_lock(directory):
        config = directory / 'pyvenv.cfg'
        if not config.is_file():
            # Never turn an unrelated nonempty directory into an environment.
            if any(path.name != '.presenter-start.lock' for path in directory.iterdir()):
                raise RuntimeError(f'{directory} is not a virtual environment; choose another --venv-dir')
            print('Creating the Presenter environment…', flush=True)
            venv.EnvBuilder(with_pip=True).create(directory)
        python = environment_python(directory)
        if not python.is_file():
            raise RuntimeError(f'Python is missing from {directory}; choose a working --venv-dir')
        marker = directory / '.presenter-install.json'
        try:
            current = json.loads(marker.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            current = {}
        if current.get('installation_key') != desired or not imports_work(python, root):
            print('Installing Presenter and its dependencies…', flush=True)
            subprocess.run([str(python), '-m', 'pip', 'install', '--disable-pip-version-check',
                            '--no-input', '--editable', str(root)], cwd=root, check=True)
            if not imports_work(python, root):
                raise RuntimeError('Presenter dependencies could not be imported after installation')
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory,
                                             prefix='.presenter-install-', delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({'installation_key': desired}, stream)
                stream.write('\n')
            try:
                temporary.replace(marker)
            finally:
                temporary.unlink(missing_ok=True)
        return python


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='start.py', description=__doc__)
    parser.add_argument('--port', type=int, default=8767, help='Local HTTP port (default: 8767)')
    parser.add_argument('--venv-dir', type=Path, default=ROOT / '.venv', help='Dedicated Python environment (default: .venv beside this script)')
    parser.add_argument('--config', type=Path, help='Use a separate document catalog')
    parser.add_argument('--pdfjs-dir', type=Path, help='Use an existing PDF.js runtime or a separate cache')
    args = parser.parse_args(argv)
    if sys.version_info < (3, 10):
        parser.error('Python 3.10 or later is required')
    if not 1 <= args.port <= 65535:
        parser.error('port must be between 1 and 65535')
    try:
        python = prepare_environment(ROOT, args.venv_dir)
        command = [str(python), '-m', 'document_viewer']
        for option in ('config', 'pdfjs_dir'):
            value = getattr(args, option)
            if value is not None:
                command.extend(['--' + option.replace('_', '-'), str(value.expanduser().absolute())])
        command.extend(['serve', '--port', str(args.port)])
        os.execv(str(python), command)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f'Presenter could not start: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

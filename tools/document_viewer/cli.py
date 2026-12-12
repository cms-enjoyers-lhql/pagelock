"""Portable entry point: writable state is separate from installed code."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import bootstrap, server
from .catalog import Catalog

SERVICE = 'document-reader'
DEFAULT_PORT = 8767


def user_directories():
    if sys.platform == 'darwin':
        return (Path.home()/'Library/Application Support/DocumentReader',
                Path.home()/'Library/Caches/DocumentReader')
    if os.name == 'nt':
        base = Path(os.environ.get('LOCALAPPDATA', Path.home()/'AppData/Local'))/'DocumentReader'
        return base, base/'Cache'
    return (Path(os.environ.get('XDG_CONFIG_HOME', Path.home()/'.config'))/'document-reader',
            Path(os.environ.get('XDG_CACHE_HOME', Path.home()/'.cache'))/'document-reader')


def initialize(catalog_path: Path, root: Path | None = None):
    catalog_path = catalog_path.expanduser().resolve()
    if not catalog_path.exists():
        examples = Path(__file__).with_name('examples')
        # The bundled demo is an owned, reviewed scripting fixture. Ordinary
        # PDFs (including imported copies of it) retain the opt-in default.
        documents = [
            {'id': 'demo-slides', 'title': 'Presenter demo slides', 'kind': 'pdf',
             'path': str(examples / 'demo-slides.pdf'), 'pdf_scripting': True},
            {'id': 'sample-document', 'title': 'Sample document', 'kind': 'pdf',
             'path': str(examples / 'sample-document.pdf')},
        ]
        for document in documents:
            if not Path(document['path']).is_file():
                raise FileNotFoundError('Packaged PDF examples are missing; reinstall Presenter')
        catalog_path.parent.mkdir(parents=True, exist_ok=True)
        value = {'version': 1, 'root': str((root or Path.home()).expanduser().resolve()),
                 'default_document': 'demo-slides', 'documents': documents}
        # Never replace an existing user's catalog, including concurrent init.
        try:
            with catalog_path.open('x', encoding='utf-8') as stream:
                json.dump(value, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
            catalog_path.chmod(0o600)
        except FileExistsError:
            pass
    value = json.loads(catalog_path.read_text(encoding='utf-8'))
    document_root = (root or Path(value.get('root', Path.home()))).expanduser().resolve()
    Catalog(catalog_path, document_root).entries()
    return catalog_path, document_root


def main(argv=None):
    config, cache = user_directories()
    parser = argparse.ArgumentParser(prog='presenter', description='Presenter: local PDF reader with temporary laser drawings and slide mode.')
    parser.add_argument('--config', type=Path, default=config/'documents.json', help='Document catalog (never stored in the installed package)')
    parser.add_argument('--root', type=Path, help='Base directory for relative document paths')
    parser.add_argument('--pdfjs-dir', type=Path, default=cache/'pdfjs', help='Pinned PDF.js cache or existing installation')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init', help='Create a private catalog with two PDF examples without replacing existing settings')
    commands.add_parser('setup', help='Install the integrity-checked PDF.js runtime')
    serve = commands.add_parser('serve', help='Serve locally; does not open a browser')
    serve.add_argument('--port', type=int, default=DEFAULT_PORT)
    auto = commands.add_parser('autostart', help='Manage macOS login startup')
    auto.add_argument('action', choices=['install', 'status', 'stop', 'uninstall'])
    auto.add_argument('--port', type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    if hasattr(args, 'port') and not 1 <= args.port <= 65535:
        parser.error('port must be between 1 and 65535')
    try:
        if args.command == 'autostart' and args.action != 'install':
            from . import service
            return service.control(args.action, args.port)
        catalog, document_root = initialize(args.config, args.root)
        if args.command == 'init':
            print(f'Catalog: {catalog}\nDocument root: {document_root}')
            return 0
        pdfjs = bootstrap.install(args.pdfjs_dir.expanduser().resolve())
        if args.command == 'setup':
            print(f'PDF.js: {pdfjs}')
            return 0
        if args.command == 'autostart':
            from . import service
            return service.install(catalog, document_root, pdfjs, args.port)
        server.SERVICE = SERVICE
        server.ViewerHandler.server_version = 'Presenter/' + server.VERSION
        application = server.create_server(root=document_root, catalog_path=catalog,
                                           pdfjs_dir=pdfjs, port=args.port, pdf_only=True)
        print(f'Presenter: http://127.0.0.1:{args.port}/', flush=True)
        try:
            application.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            application.server_close()
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'Presenter: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())

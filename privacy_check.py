"""Check publishable source trees and archives without exposing matched secrets.

Public PDF/GIF examples require an exact path and SHA256 in public-assets.json.
Approval never exempts metadata, text, scripts, streams or decoded frames from
privacy checks. PDF JavaScript additionally requires an explicit per-file feature
approval; external actions and embedded attachments remain forbidden.
"""
from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import zipfile

MAX_FILE = 16 * 1024 * 1024
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_MANIFEST = 256 * 1024
MAX_PDF_STREAM = 16 * 1024 * 1024
MAX_PDF_DECODED = 32 * 1024 * 1024
MAX_PDF_OBJECTS = 100000
MAX_PDF_PAGES = 1000
MAX_GIF_FRAMES = 64
MAX_GIF_FRAME_PIXELS = 8 * 1024 * 1024
MAX_GIF_TOTAL_PIXELS = 32 * 1024 * 1024
IGNORED = {'.git', '.venv', 'venv', '__pycache__', 'node_modules', 'build'}
PRIVATE_DIRS = {'private', 'local', '.cache', '.document-reader', 'logs', 'vendor', 'var'}
PRIVATE_SUFFIXES = {'.log', '.err', '.pem', '.key', '.p12', '.pfx', '.root', '.pdf',
                    '.gif', '.mp4', '.mov', '.npz', '.npy', '.pkl', '.pickle', '.sqlite', '.db'}
PATTERNS = {
    'literal home path': re.compile(r'/(?:Users|home)/[^\s/"\'<>]+|[A-Za-z]:[\\/](?:Users|Documents and Settings)[\\/][^\s\\/"\'<>]+', re.I),
    'email address': re.compile(r'[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}', re.I),
    'private key': re.compile(r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----'),
    'credential format': re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_\-]{24,}|xox[baprs]-[A-Za-z0-9\-]{12,}|npm_[A-Za-z0-9]{20,}|sk_(?:live|test)_[A-Za-z0-9]{20,})\b'),
    'credential URL': re.compile(r'https?://[^\s/:]+:[^\s/@]+@', re.I),
}
ASSET_MANIFEST = 'public-assets.json'
SHA256 = re.compile(r'[0-9a-f]{64}\Z')
PDF_ACTIONS = {'/JavaScript', '/Launch', '/GoTo', '/GoToR', '/GoToE', '/URI', '/SubmitForm',
               '/ResetForm', '/ImportData', '/Rendition', '/Trans', '/Hide', '/SetOCGState',
               '/Thread', '/Sound', '/Movie', '/Named'}
ACTIVE_KEYS = {'/JS', '/JavaScript', '/AA', '/OpenAction', '/RichMedia', '/RichMediaContent',
               '/RichMediaSettings', '/Movie', '/Sound', '/Rendition', '/XFA'}
ATTACHMENT_KEYS = {'/EmbeddedFiles', '/EF', '/AF'}
JAVASCRIPT_KEYS = {'/JS', '/JavaScript', '/AA', '/OpenAction'}
JAVASCRIPT_EXTERNAL = re.compile(
    r'\b(?:launchURL|submitForm|getURL|openDoc|execMenuItem|importDataObject|exportDataObject|'
    r'importAnFDF|exportAsFDF|mailDoc|mailForm|saveAs|browseForDoc|trustedFunction|'
    r'trustPropagatorFunction|readFileIntoStream|SOAP|Net|XMLHttpRequest|fetch|WebSocket|'
    r'createDataObject|getDataObjectContents|eval|Function|constructor|__proto__)\b|'
    r'(?i:\b(?:https?|file|ftp|data|javascript|mailto)\s*:)')


def audit(path: Path, forbidden=(), strict=False):
    findings = []
    checked = 0
    ignored = 0
    forbidden = tuple(term.casefold() for term in forbidden if term)

    def finding(label, category):
        value = {'file': label, 'category': category}
        if value not in findings:
            findings.append(value)

    def scan_text(label, value):
        for category, pattern in PATTERNS.items():
            if pattern.search(value): finding(label, category)
        if any(term in value.casefold() for term in forbidden):
            finding(label, 'forbidden identifier')

    def scan_bytes(label, value):
        # A PDF can hold strings as UTF-8, Latin-1 or UTF-16, independently of
        # the file's overall binary encoding. Match decoded values as well.
        scan_text(label, value.decode('latin-1'))
        try: scan_text(label, value.decode('utf-8'))
        except UnicodeDecodeError: pass
        if value.startswith((b'\xfe\xff', b'\xff\xfe')) or value.count(b'\0') > len(value) // 8:
            for encoding in ('utf-16-be', 'utf-16-le'):
                try: scan_text(label, value.decode(encoding))
                except UnicodeDecodeError: pass

    def manifest_approvals(entries):
        """Manifest names and relative paths are scoped to this one payload."""
        approved, conflicting = {}, set()
        for member, label, load in entries:
            if PurePosixPath(member).name != ASSET_MANIFEST: continue
            try:
                data = load()
                if len(data) > MAX_MANIFEST: raise ValueError('oversized manifest')
                value = json.loads(data)
                if (not isinstance(value, dict) or type(value.get('version')) is not int or value['version'] != 1 or
                        not isinstance(value.get('files'), dict) or len(value['files']) > 32):
                    raise ValueError('invalid manifest')
                features = value.get('features', {})
                if not isinstance(features, dict) or set(features).difference(value['files']):
                    raise ValueError('invalid asset features')
                for relative, options in features.items():
                    if (not isinstance(options, list) or not all(isinstance(item, str) for item in options) or
                            len(options) != len(set(options)) or set(options).difference({'pdf-javascript'}) or
                            (options and PurePosixPath(relative).suffix.lower() != '.pdf')):
                        raise ValueError('invalid asset features')
                parent = PurePosixPath(member).parent
                for relative, expected in value['files'].items():
                    if not isinstance(relative, str) or not relative or '\\' in relative: raise ValueError('invalid asset path')
                    asset = PurePosixPath(relative)
                    if asset.is_absolute() or '..' in asset.parts or str(asset) != relative or asset.suffix.lower() not in {'.pdf', '.gif'}:
                        raise ValueError('invalid asset path')
                    if not isinstance(expected, str) or not SHA256.fullmatch(expected): raise ValueError('invalid asset digest')
                    key = str(parent / asset)
                    approval = {'sha256': expected, 'features': tuple(sorted(features.get(relative, [])))}
                    if key in approved and approved[key] != approval:
                        conflicting.add(key); finding(label, 'conflicting public asset approval')
                    else: approved[key] = approval
            except (OSError, ValueError, UnicodeError, RuntimeError):
                finding(label, 'invalid public asset manifest')
        for key in conflicting: approved.pop(key, None)
        return approved

    def inspect_pdf(label, data, features=()):
        allow_javascript = 'pdf-javascript' in features
        try:
            from pypdf import PdfReader
            from pypdf.generic import (ArrayObject, DictionaryObject, IndirectObject,
                                       StreamObject, TextStringObject, ByteStringObject)
        except ImportError:
            finding(label, 'PDF audit dependency unavailable'); return
        if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-1024:]:
            finding(label, 'unreadable approved PDF'); return
        scan_bytes(label, data)
        try:
            reader = PdfReader(BytesIO(data), strict=True)
            if reader.is_encrypted: raise ValueError('encrypted PDF cannot be inspected')
            if not 1 <= len(reader.pages) <= MAX_PDF_PAGES: raise ValueError('PDF page limit')
            page_references = {(page.indirect_reference.idnum, page.indirect_reference.generation)
                               for page in reader.pages if page.indirect_reference is not None}

            def internal_destination(value, names=()):
                if isinstance(value, IndirectObject): value = value.get_object()
                if isinstance(value, str):
                    if value in names or len(names) >= 16: return False
                    destination = reader.named_destinations.get(value)
                    return destination is not None and internal_destination(destination.dest_array, (*names, value))
                if not isinstance(value, (ArrayObject, list, tuple)) or len(value) < 2: return False
                if str(value[1]) not in {'/XYZ', '/Fit', '/FitH', '/FitV', '/FitR', '/FitB', '/FitBH', '/FitBV'}: return False
                target = value[0]
                if isinstance(target, IndirectObject):
                    return (target.idnum, target.generation) in page_references
                reference = getattr(target, 'indirect_reference', None)
                if reference is not None:
                    return (reference.idnum, reference.generation) in page_references
                return type(target) is int and 0 <= target < len(reader.pages)

            seen = set()
            total_decoded = 0
            object_count = 0

            def walk(value, depth=0):
                nonlocal total_decoded, object_count
                if depth > 80: raise ValueError('PDF object depth limit')
                if isinstance(value, IndirectObject):
                    key = ('reference', value.idnum, value.generation)
                    if key in seen: return
                    seen.add(key)
                    value = value.get_object()
                    if value is None: raise ValueError('unresolved PDF object')
                if isinstance(value, TextStringObject): scan_text(label, str(value)); return
                if isinstance(value, (bytes, ByteStringObject)): scan_bytes(label, bytes(value)); return
                if isinstance(value, str): scan_text(label, value); return
                if not isinstance(value, (DictionaryObject, ArrayObject, list, tuple)): return
                key = ('object', id(value))
                if key in seen: return
                seen.add(key)
                object_count += 1
                if object_count > MAX_PDF_OBJECTS: raise ValueError('PDF object limit')
                if isinstance(value, DictionaryObject):
                    keys = set(map(str, value.keys()))
                    forbidden_active_keys = ACTIVE_KEYS - JAVASCRIPT_KEYS if allow_javascript else ACTIVE_KEYS
                    if keys.intersection(forbidden_active_keys): finding(label, 'PDF action or active content')
                    if allow_javascript and '/JS' in value:
                        script = value['/JS']
                        if isinstance(script, StreamObject):
                            script = script.get_data()
                            if len(script) > MAX_PDF_STREAM: raise ValueError('JavaScript stream limit')
                            source = script.decode('utf-16') if script.startswith((b'\xfe\xff', b'\xff\xfe')) else script.decode('utf-8', errors='replace')
                        elif isinstance(script, bytes):
                            source = script.decode('utf-16') if script.startswith((b'\xfe\xff', b'\xff\xfe')) else script.decode('utf-8', errors='replace')
                        elif isinstance(script, str):
                            source = str(script)
                        else:
                            raise ValueError('unreadable JavaScript')
                        scan_text(label, source)
                        if JAVASCRIPT_EXTERNAL.search(source): finding(label, 'unsafe PDF JavaScript capability')
                    if keys.intersection(ATTACHMENT_KEYS) or str(value.get('/Type', '')) == '/EmbeddedFile' or str(value.get('/Subtype', '')) == '/FileAttachment':
                        finding(label, 'PDF embedded file')
                    action = str(value.get('/S', ''))
                    if str(value.get('/Type', '')) == '/Action' or action in PDF_ACTIONS:
                        # Navigation to a verified page in this PDF is inert.
                        # Remote destinations, URLs, scripts and chained unsafe
                        # actions are still rejected by the full object walk.
                        safe_navigation = action == '/GoTo' and internal_destination(value.get('/D'))
                        approved_javascript = allow_javascript and action == '/JavaScript' and '/JS' in value
                        if not safe_navigation and not approved_javascript:
                            finding(label, 'PDF action or active content')
                    for key in value:
                        scan_text(label, str(key))
                        walk(dict.__getitem__(value, key), depth + 1)
                    if isinstance(value, StreamObject):
                        raw = value._data
                        if not isinstance(raw, bytes): raise ValueError('unreadable stream')
                        if len(raw) > MAX_FILE: raise ValueError('raw stream limit')
                        scan_bytes(label, raw)
                        decoded = value.get_data()
                        total_decoded += len(decoded)
                        if len(decoded) > MAX_PDF_STREAM or total_decoded > MAX_PDF_DECODED:
                            raise ValueError('decoded stream limit')
                        scan_bytes(label, decoded)
                else:
                    for item in value: walk(item, depth + 1)

            # Walk all stored objects, including orphaned metadata or hidden
            # streams, rather than only the objects visible from the page tree.
            references = {(number, generation) for generation, entries in reader.xref.items()
                          for number in entries if number and generation != 65535}
            references.update((number, 0) for number in reader.xref_objStm)
            if len(references) > MAX_PDF_OBJECTS: raise ValueError('PDF object limit')
            for number, generation in sorted(references):
                if reader.xref_free_entry.get(generation, {}).get(number): continue
                walk(IndirectObject(number, generation, reader))
            walk(reader.root_object)
            if reader.metadata: walk(reader.metadata)
            for page in reader.pages:
                text = page.extract_text()
                if len(text) > MAX_PDF_STREAM: raise ValueError('extracted text limit')
                scan_text(label, text)
        except Exception:
            # Never include parser messages or object contents in audit output.
            finding(label, 'unreadable or oversized approved PDF')

    def inspect_gif(label, data):
        try:
            from PIL import Image
        except ImportError:
            finding(label, 'GIF audit dependency unavailable'); return
        if not data.startswith((b'GIF87a', b'GIF89a')) or not data.endswith(b';'):
            finding(label, 'unreadable approved GIF'); return
        scan_bytes(label, data)
        try:
            def metadata(value, depth=0):
                if depth > 16: raise ValueError('GIF metadata depth limit')
                if isinstance(value, bytes): scan_bytes(label, value)
                elif isinstance(value, str): scan_text(label, value)
                elif isinstance(value, dict):
                    for key, item in value.items(): metadata(key, depth + 1); metadata(item, depth + 1)
                elif isinstance(value, (list, tuple)):
                    for item in value: metadata(item, depth + 1)

            total_pixels = 0
            with Image.open(BytesIO(data)) as image:
                if image.format != 'GIF': raise ValueError('wrong image format')
                metadata(image.info)
                for number in range(MAX_GIF_FRAMES + 1):
                    try: image.seek(number)
                    except EOFError:
                        if number == 0: raise ValueError('empty GIF')
                        break
                    if number >= MAX_GIF_FRAMES: raise ValueError('GIF frame limit')
                    width, height = image.size
                    pixels = width * height
                    total_pixels += pixels
                    if pixels < 1 or pixels > MAX_GIF_FRAME_PIXELS or total_pixels > MAX_GIF_TOTAL_PIXELS:
                        raise ValueError('GIF decoded pixel limit')
                    metadata(image.info)
                    with image.convert('RGBA') as frame:
                        scan_bytes(label, frame.tobytes())
        except Exception:
            finding(label, 'unreadable or oversized approved GIF')

    def inspect(label, data, depth=0, approval=None):
        nonlocal checked
        checked += 1
        parts = PurePosixPath(label.replace('!', '/')).parts
        name = parts[-1] if parts else label
        suffix = PurePosixPath(name).suffix.lower()
        approved_asset = suffix in {'.pdf', '.gif'} and approval is not None
        if (any(part in PRIVATE_DIRS for part in parts) or name.startswith('.env') or
                name in {'documents.json', 'documents.local.json'} or name.endswith('.local.json') or
                (suffix in PRIVATE_SUFFIXES and not approved_asset)):
            finding(label, 'local or runtime file')
        scan_text(label, label)
        if len(data) > MAX_FILE:
            finding(label, 'file exceeds audit limit'); return
        if suffix in {'.pdf', '.gif'}:
            if not approved_asset: return
            if hashlib.sha256(data).hexdigest() != approval['sha256']:
                finding(label, 'public asset digest mismatch'); return
            if suffix == '.pdf': inspect_pdf(label, data, approval['features'])
            else: inspect_gif(label, data)
            return
        if data.startswith(b'PK\x03\x04') or name.endswith(('.zip', '.whl')):
            if depth >= 2:
                finding(label, 'nested archive exceeds audit depth'); return
            try:
                with zipfile.ZipFile(BytesIO(data)) as bundle:
                    if sum(item.file_size for item in bundle.infolist()) > MAX_ARCHIVE:
                        finding(label, 'archive exceeds audit limit'); return
                    if bundle.comment: finding(label, 'archive comment requires review')
                    members = []
                    names = set()
                    for item in bundle.infolist():
                        if item.is_dir(): continue
                        member = PurePosixPath(item.filename)
                        if member.is_absolute() or '..' in member.parts or '\\' in item.filename:
                            finding(label, 'unsafe archive member'); continue
                        normalized = str(member)
                        if normalized in names:
                            finding(label, 'duplicate archive member'); continue
                        names.add(normalized)
                        member_label = label+'!'+item.filename
                        if item.extra or item.comment: finding(member_label, 'archive metadata requires review')
                        if item.file_size > MAX_FILE:
                            finding(member_label, 'file exceeds audit limit'); continue
                        members.append((normalized, member_label, item))
                    approvals = manifest_approvals([(name, member_label, lambda item=item: bundle.read(item))
                                                    for name, member_label, item in members])
                    for name, member_label, item in members:
                        inspect(member_label, bundle.read(item), depth+1, approvals.get(name))
            except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, EOFError):
                finding(label, 'unreadable archive')
            return
        try:
            value = data.decode('utf-8')
        except UnicodeDecodeError:
            finding(label, 'binary payload requires review'); return
        scan_text(label, value)

    path = Path(path)
    if path.is_file():
        if path.stat().st_size > MAX_FILE:
            finding(path.name, 'file exceeds audit limit')
        else: inspect(path.name, path.read_bytes())
    elif path.is_dir():
        members = []
        for candidate in sorted(path.rglob('*')):
            relative = candidate.relative_to(path)
            if any(part in IGNORED or part.endswith('.egg-info') for part in relative.parts):
                if candidate.is_file():
                    ignored += 1
                    if strict: finding(str(relative), 'generated or Git state in release payload')
                continue
            if candidate.is_symlink(): finding(str(relative), 'symlink requires review')
            elif candidate.is_file():
                if candidate.stat().st_size > MAX_FILE:
                    finding(str(relative), 'file exceeds audit limit'); continue
                members.append((str(relative), candidate))
        approvals = manifest_approvals([(name, name, candidate.read_bytes) for name, candidate in members])
        for name, candidate in members:
            inspect(name, candidate.read_bytes(), approval=approvals.get(name))
    else:
        finding(path.name, 'missing audit target')
    return {'checked_files': checked, 'ignored_files': ignored, 'findings': findings}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    parser.add_argument('--forbid', action='append', default=[])
    parser.add_argument('--strict', action='store_true', help='Reject generated/cache/Git files in a release payload')
    args = parser.parse_args(argv)
    report = audit(args.target, args.forbid, args.strict)
    print(json.dumps(report, indent=2))
    return 1 if report['findings'] else 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Private, bounded byte-for-byte imports of explicitly uploaded PDFs."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unicodedata

MIB = 1024 * 1024
CHUNK_BYTES = MIB
MAX_FILENAME_CHARS = 255


class PdfImportError(ValueError):
    def __init__(self, message: str, status: int, code: str):
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class ImportedPDF:
    path: Path
    title: str
    sha256: str
    created: bool


def _title(filename):
    if not isinstance(filename, str) or not filename or len(filename) > 4096:
        raise PdfImportError('Supply a PDF filename', 400, 'INVALID_FILENAME')
    if any(unicodedata.category(character).startswith('C') for character in filename):
        raise PdfImportError('The filename contains unsupported characters', 400, 'INVALID_FILENAME')
    basename = filename.replace('\\', '/').rsplit('/', 1)[-1]
    if not basename or len(basename) > MAX_FILENAME_CHARS:
        raise PdfImportError('The filename is empty or too long', 400, 'INVALID_FILENAME')
    if not basename.lower().endswith('.pdf'):
        raise PdfImportError('Only PDF files can be imported', 400, 'UNSUPPORTED_TYPE')
    title = basename[:-4].strip()
    if not title:
        raise PdfImportError('Supply a nonempty PDF filename', 400, 'INVALID_FILENAME')
    # The catalog accepts display titles of at most 200 characters.
    return title[:200]


class PdfImportStore:
    """Stream uploads into an opaque SHA-addressed directory, never user paths.

    ``directory`` is application configuration, not an HTTP filename. Construction
    performs no filesystem mutation; only an explicit receive creates storage.
    """

    def __init__(self, directory, max_file_bytes=128*MIB):
        if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int) or max_file_bytes <= 0:
            raise ValueError('max_file_bytes must be a positive integer')
        self.directory = Path(directory).expanduser().absolute()
        self.max_file_bytes = max_file_bytes

    def _prepare_directory(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise OSError('Import storage must be a directory')
        self.directory.chmod(0o700)

    @staticmethod
    def _existing_matches(target, length, expected_sha256):
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != length:
            return False
        descriptor = os.open(target, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(descriptor, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or opened.st_size != length:
                return False
            digest, remaining = hashlib.sha256(), length
            while remaining:
                chunk = stream.read(min(CHUNK_BYTES, remaining))
                if not chunk:
                    return False
                remaining -= len(chunk)
                digest.update(chunk)
            return digest.hexdigest() == expected_sha256

    def receive(self, stream, length, filename):
        if isinstance(length, bool) or not isinstance(length, int) or length <= 0:
            raise PdfImportError('Supply a positive Content-Length', 400, 'INVALID_LENGTH')
        if length > self.max_file_bytes:
            raise PdfImportError('The PDF exceeds the import size limit', 413, 'PDF_TOO_LARGE')
        title = _title(filename)
        temporary = None
        try:
            self._prepare_directory()
            descriptor, name = tempfile.mkstemp(prefix='.upload-', suffix='.tmp', dir=self.directory)
            temporary = Path(name)
            digest = hashlib.sha256()
            prefix, tail, remaining = b'', b'', length
            with os.fdopen(descriptor, 'wb') as output:
                os.chmod(temporary, 0o600)
                while remaining:
                    requested = min(CHUNK_BYTES, remaining)
                    chunk = stream.read(requested)
                    if not isinstance(chunk, bytes) or not chunk:
                        raise PdfImportError('The upload ended before Content-Length', 400, 'TRUNCATED_UPLOAD')
                    if len(chunk) > requested:
                        raise PdfImportError('The upload exceeded its declared length', 400, 'INVALID_LENGTH')
                    remaining -= len(chunk)
                    if len(prefix) < 5:
                        prefix += chunk[:5-len(prefix)]
                    tail = (tail+chunk)[-1024:]
                    digest.update(chunk)
                    output.write(chunk)
                if prefix != b'%PDF-' or b'%%EOF' not in tail:
                    raise PdfImportError('The uploaded file is not a complete PDF', 422, 'INVALID_PDF')
                output.flush()
                os.fsync(output.fileno())
            sha256 = digest.hexdigest()
            target = self.directory / (sha256+'.pdf')
            try:
                # Hard-link publication is atomic and never overwrites a winner
                # from another concurrent upload of the same exact content.
                os.link(temporary, target)
                created = True
            except FileExistsError:
                if not self._existing_matches(target, length, sha256):
                    raise OSError('Import storage contains an invalid existing entry')
                created = False
            return ImportedPDF(target, title, sha256, created)
        except PdfImportError:
            raise
        except (OSError, ValueError, TypeError) as error:
            raise PdfImportError('The PDF could not be saved to private storage', 500, 'IMPORT_FAILED') from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

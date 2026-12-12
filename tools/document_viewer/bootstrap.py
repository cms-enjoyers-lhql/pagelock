"""Install a pinned, integrity-checked PDF.js distribution locally; no CDN at runtime."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
LOCK = HERE / "pdfjs.lock.json"
REQUIRED = ("build/pdf.mjs", "build/pdf.worker.mjs", "build/pdf.sandbox.mjs",
            "web/pdf_viewer.mjs", "web/pdf_viewer.css", "LICENSE", "package.json")
PARTS = {"build", "web", "cmaps", "standard_fonts", "wasm", "iccs"}


def install(destination: Path = HERE / "vendor/pdfjs") -> Path:
    lock = json.loads(LOCK.read_text())
    if all((destination / name).is_file() for name in REQUIRED):
        package = json.loads((destination / "package.json").read_text())
        if package.get("version") == lock["version"]:
            return destination
    print(f"Downloading Mozilla PDF.js {lock['version']} from the pinned npm URL…", flush=True)
    with urllib.request.urlopen(lock["url"], timeout=90) as response:
        data = response.read(40 * 1024 * 1024 + 1)
    if len(data) > 40 * 1024 * 1024:
        raise ValueError("PDF.js archive exceeds the download limit")
    actual = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    if actual != lock["integrity"]:
        raise ValueError("PDF.js archive integrity does not match pdfjs.lock.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix="pdfjs-install-") as temporary:
        stage = Path(temporary) / "pdfjs"
        stage.mkdir()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive.getmembers():
                path = PurePosixPath(member.name)
                if not path.parts or path.parts[0] != "package" or ".." in path.parts:
                    raise ValueError("Unexpected PDF.js archive path")
                relative = PurePosixPath(*path.parts[1:])
                if not relative.parts or not member.isfile():
                    continue
                if relative.parts[0] not in PARTS and str(relative) not in {"LICENSE", "package.json"}:
                    continue
                if member.size > 20 * 1024 * 1024:
                    raise ValueError("Oversized PDF.js archive member")
                target = stage.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
        if not all((stage / name).is_file() for name in REQUIRED):
            raise ValueError("PDF.js distribution is missing required files")
        if json.loads((stage / "package.json").read_text())["version"] != lock["version"]:
            raise ValueError("Unexpected PDF.js version")
        if destination.exists():
            raise FileExistsError(f"Existing PDF.js installation has another version: {destination}")
        stage.rename(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=HERE / "vendor/pdfjs")
    print(install(parser.parse_args().destination))

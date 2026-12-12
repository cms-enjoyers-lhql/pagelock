"""Bounded, lossless JPEG extraction from registered, immutable PDF snapshots.

Only complete animate families whose appearances are a single opaque JPEG are
eligible. Unsupported content falls back to native PDF rendering. No PDF is
rewritten, no JPEG is decoded/re-encoded and no external resource/path is read.
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import base64
import hashlib
from io import BytesIO
import math
import re
import threading
import weakref
import zlib

try:  # Optimisation is optional; the reader still works without pypdf.
    from pypdf import PdfReader
    from pypdf.generic import ContentStream, DecodedStreamObject
except ImportError:  # pragma: no cover - exercised by an explicit fallback test.
    PdfReader = ContentStream = DecodedStreamObject = None

MIB = 1024 * 1024
MAX_SNAPSHOT_BYTES = 128 * MIB
MAX_JPEG_BYTES = 8 * MIB
MAX_FORM_BYTES = 64 * 1024
MAX_DEPTH = 8
MAX_OPERATIONS = 256
MAX_STACK = 32
MAX_ANNOTATIONS = 65536
MAX_PAGES = 2000
MIN_FRAMES = 33
IDENTIFIER = re.compile(r"[1-9][0-9]*R(?:[1-9][0-9]*)?\Z")
FRAME_NAME = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
CONTROLLER_NAME = re.compile(r"anm(0|[1-9][0-9]*)\Z")
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


class UnsupportedAppearance(ValueError):
    """This family must retain native rendering."""


@dataclass
class _Entry:
    manifest: dict
    frames: dict[str, bytes]
    size: int = 0


def _object(value):
    return value.get_object() if hasattr(value, "get_object") else value


def _numbers(value, length):
    value = _object(value)
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise UnsupportedAppearance("Invalid geometry")
    result = tuple(float(v) for v in value)
    if any(not math.isfinite(v) or abs(v) > 1e9 for v in result):
        raise UnsupportedAppearance("Invalid geometry")
    return result


def _matrix(value):
    result = _numbers(value, 6)
    if abs(result[1]) > 1e-9 or abs(result[2]) > 1e-9 or result[0] <= 0 or result[3] <= 0:
        raise UnsupportedAppearance("Only unflipped axis-aligned images are supported")
    return result


def _multiply(a, b):
    return (a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1],
            a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3],
            a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5])


def _box(value):
    box = _numbers(value, 4)
    if box[2] <= box[0] or box[3] <= box[1]:
        raise UnsupportedAppearance("Empty appearance")
    return box


def _transform_box(box, matrix):
    return (matrix[0]*box[0]+matrix[4], matrix[3]*box[1]+matrix[5],
            matrix[0]*box[2]+matrix[4], matrix[3]*box[3]+matrix[5])


def _opaque(obj):
    for key in ("/Mask", "/SMask", "/Matte", "/Group", "/OC", "/F", "/FFilter", "/FDecodeParms"):
        if key in obj:
            raise UnsupportedAppearance("Masks, groups and external resources are unsupported")
    if obj.get("/ImageMask", False) or obj.get("/SMaskInData", 0):
        raise UnsupportedAppearance("Image transparency is unsupported")


def _form_data(form):
    """Bound decompression before giving a content stream to the PDF parser."""
    raw = form._data
    if not isinstance(raw, bytes) or len(raw) > MAX_FORM_BYTES:
        raise UnsupportedAppearance("Oversized appearance stream")
    filters = _object(form.get("/Filter"))
    if isinstance(filters, list):
        if len(filters) != 1:
            raise UnsupportedAppearance("Unsupported appearance filters")
        filters = filters[0]
    if form.get("/DecodeParms") is not None:
        raise UnsupportedAppearance("Unsupported appearance decode parameters")
    if filters is None:
        return raw
    if filters not in ("/FlateDecode", "/Fl"):
        raise UnsupportedAppearance("Unsupported appearance filter")
    decoder = zlib.decompressobj()
    result = decoder.decompress(raw, MAX_FORM_BYTES + 1)
    if len(result) > MAX_FORM_BYTES or not decoder.eof or decoder.unused_data:
        raise UnsupportedAppearance("Oversized or malformed decoded appearance")
    return result


def _jpeg(image):
    _opaque(image)
    filters = _object(image.get("/Filter"))
    ascii85 = False
    if isinstance(filters, list):
        if list(filters) in (["/ASCII85Decode", "/DCTDecode"], ["/A85", "/DCTDecode"]):
            ascii85 = True; filters = "/DCTDecode"
        else: filters = filters[0] if len(filters) == 1 else None
    if filters != "/DCTDecode" or image.get("/DecodeParms") is not None:
        raise UnsupportedAppearance("Image must be an unmodified DCT JPEG")
    width, height = int(image.get("/Width", 0)), int(image.get("/Height", 0))
    if not (0 < width <= 16384 and 0 < height <= 16384 and width*height <= 32_000_000):
        raise UnsupportedAppearance("Invalid image dimensions")
    colors = {"/DeviceRGB": 3, "/DeviceGray": 1}
    components = colors.get(str(_object(image.get("/ColorSpace"))))
    if components is None or image.get("/BitsPerComponent") != 8:
        raise UnsupportedAppearance("Unsupported JPEG color space")
    decode = image.get("/Decode")
    if decode is not None and _numbers(decode, components*2) != (0.0, 1.0)*components:
        raise UnsupportedAppearance("Nonidentity image decoding")
    raw = image._data
    if ascii85:
        if not isinstance(raw, bytes) or len(raw) > MAX_JPEG_BYTES:
            raise UnsupportedAppearance("Oversized ASCII85 JPEG")
        raw = base64.a85decode(raw, adobe=True)
    if not isinstance(raw, bytes) or not 4 <= len(raw) <= MAX_JPEG_BYTES or not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
        raise UnsupportedAppearance("Invalid or oversized JPEG data")
    # Verify header geometry, without decoding pixels or trusting PDF dimensions.
    position = 2
    while position < min(len(raw), MIB):
        if raw[position] != 255:
            break
        while position < len(raw) and raw[position] == 255:
            position += 1
        if position >= len(raw):
            break
        marker = raw[position]; position += 1
        if marker in (0, 0xD8, 0xD9, 0xDA) or 0xD0 <= marker <= 0xD7 or position+2 > len(raw):
            break
        length = int.from_bytes(raw[position:position+2], "big")
        if length < 2 or position+length > len(raw):
            break
        payload = raw[position+2:position+length]
        if marker == 0xE2 and payload.startswith(b"ICC_PROFILE\x00"):
            raise UnsupportedAppearance("Embedded ICC transforms are unsupported")
        if marker in (0xC0, 0xC2):
            if len(payload) < 6 or payload[0] != 8 or int.from_bytes(payload[1:3], "big") != height or int.from_bytes(payload[3:5], "big") != width or payload[5] != components:
                raise UnsupportedAppearance("JPEG and PDF geometry disagree")
            return raw, width, height
        position += length
    raise UnsupportedAppearance("Unsupported JPEG header")


def _extract(appearance, reader, *, allow_empty=False):
    root = _object(appearance)
    if not hasattr(root, "get_data") or root.get("/Subtype") != "/Form":
        raise UnsupportedAppearance("Expected one Form appearance")
    root_matrix = _matrix(root.get("/Matrix", IDENTITY))
    viewport = _transform_box(_box(root.get("/BBox")), root_matrix)
    clips = []
    ancestors = set()

    def walk(form, parent, inherited, depth):
        if depth > MAX_DEPTH or id(form) in ancestors:
            raise UnsupportedAppearance("Appearance nesting exceeds bounds")
        ancestors.add(id(form))
        try:
            _opaque(form)
            matrix = _multiply(parent, _matrix(form.get("/Matrix", IDENTITY)))
            clips.append(_transform_box(_box(form.get("/BBox")), matrix))
            resources = _object(form.get("/Resources", inherited))
            if not isinstance(resources, dict) or resources.get("/ExtGState"):
                raise UnsupportedAppearance("Unsupported graphics state")
            stream = DecodedStreamObject(); stream.set_data(_form_data(form))
            operations = ContentStream(stream, reader).operations
            if len(operations) > MAX_OPERATIONS:
                raise UnsupportedAppearance("Too many appearance operations")
            stack, drawn, text = [], None, False
            counts = {b"g": 1, b"G": 1, b"rg": 3, b"RG": 3, b"k": 4, b"K": 4}
            for args, operator in operations:
                if operator == b"q" and not args:
                    if len(stack) >= MAX_STACK: raise UnsupportedAppearance("Graphics stack exceeds bounds")
                    stack.append(matrix)
                elif operator == b"Q" and not args:
                    if not stack: raise UnsupportedAppearance("Unbalanced graphics stack")
                    matrix = stack.pop()
                elif operator == b"cm":
                    matrix = _multiply(matrix, _matrix(args))
                elif operator in counts:
                    values = _numbers(args, counts[operator])
                    if any(value < 0 or value > 1 for value in values): raise UnsupportedAppearance("Invalid color state")
                elif operator == b"BT" and not args and not text:
                    text = True
                elif operator == b"ET" and not args and text:
                    text = False
                elif operator == b"Tf" and text and len(args) == 2 and str(args[0]).startswith("/"):
                    if not math.isfinite(float(args[1])): raise UnsupportedAppearance("Invalid font state")
                elif operator == b"TL" and text:
                    _numbers(args, 1)
                elif operator == b"Do" and not text and len(args) == 1 and drawn is None:
                    xobjects = _object(resources.get("/XObject", {}))
                    if not isinstance(xobjects, dict): raise UnsupportedAppearance("Invalid XObject resources")
                    target = _object(xobjects.get(args[0]))
                    if not isinstance(target, dict): raise UnsupportedAppearance("Missing XObject")
                    if target.get("/Subtype") == "/Form":
                        drawn = walk(target, matrix, resources, depth+1)
                    elif target.get("/Subtype") == "/Image":
                        raw, width, height = _jpeg(target)
                        drawn = raw, width, height, _transform_box((0, 0, 1, 1), matrix)
                    else: raise UnsupportedAppearance("Unsupported XObject")
                else:
                    raise UnsupportedAppearance("Appearance contains drawing other than one JPEG")
            if stack or text or (drawn is None and not (allow_empty and depth == 0)):
                raise UnsupportedAppearance("Incomplete appearance")
            return drawn
        finally:
            ancestors.remove(id(form))

    result = walk(root, IDENTITY, {}, 0)
    if result is None: return None
    raw, width, height, image = result
    tolerance = max(viewport[2]-viewport[0], viewport[3]-viewport[1])*0.001
    for clip in clips:
        if image[0] < clip[0]-tolerance or image[1] < clip[1]-tolerance or image[2] > clip[2]+tolerance or image[3] > clip[3]+tolerance:
            raise UnsupportedAppearance("Image is clipped by an appearance form")
    box = [(image[0]-viewport[0])/(viewport[2]-viewport[0]),
           (viewport[3]-image[3])/(viewport[3]-viewport[1]),
           (image[2]-image[0])/(viewport[2]-viewport[0]),
           (image[3]-image[1])/(viewport[3]-viewport[1])]
    return raw, width, height, [round(value, 12) for value in box]


def _annotation_id(reference):
    number, generation = getattr(reference, "idnum", 0), getattr(reference, "generation", 0)
    if not isinstance(number, int) or number <= 0 or not isinstance(generation, int) or generation < 0:
        raise UnsupportedAppearance("Only indirect annotation identities are supported")
    return f"{number}R{generation or ''}"


def _name(annotation):
    # Current animate widgets are terminal fields with a complete /T. Avoid
    # guessing hierarchical field identities or traversing arbitrary parents.
    return str(annotation.get("/T", ""))


class AnimationCache:
    """Thread-safe compressed JPEG LRU, bound to exact snapshot bytes."""

    def __init__(self, cache_root=None, *, max_document_bytes=96*MIB,
                 max_total_bytes=128*MIB, max_frames=4096, max_entries=16):
        if min(max_document_bytes, max_total_bytes, max_frames, max_entries) <= 0:
            raise ValueError("Animation cache limits must be positive")
        self.cache_root = cache_root  # API compatibility; no disk cache is used.
        self.max_document_bytes = min(max_document_bytes, max_total_bytes)
        self.max_total_bytes, self.max_frames, self.max_entries = max_total_bytes, max_frames, max_entries
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._digests = OrderedDict()
        self._lock = threading.RLock()

    def _identity(self, snapshot):
        data = getattr(snapshot, "data", None)
        if not isinstance(data, bytes) or len(data) > MAX_SNAPSHOT_BYTES:
            return "", False
        cached = self._digests.get(id(snapshot))
        if cached and cached[0]() is snapshot:
            return cached[1:]
        digest = hashlib.sha256(data).hexdigest()
        declared = getattr(snapshot, "sha256", "")
        valid = not declared or declared.lower() == digest
        # The server's frozen Snapshot is immutable. Weak references avoid
        # retaining its large PDF bytes merely to avoid rehashing frame GETs.
        if getattr(getattr(type(snapshot), "__dataclass_params__", None), "frozen", False):
            self._digests[id(snapshot)] = (weakref.ref(snapshot), digest, valid)
            while len(self._digests) > 32: self._digests.popitem(last=False)
        return digest, valid

    def _get(self, document, snapshot):
        digest, valid = self._identity(snapshot)
        empty = lambda: _Entry({"pdf_sha256": digest, "pages": []}, {})
        if not valid or getattr(document, "kind", None) != "pdf": return empty()
        if digest in self._entries:
            self._entries.move_to_end(digest); return self._entries[digest]
        entry = self._build(snapshot.data, digest)
        self._entries[digest] = entry
        while len(self._entries) > self.max_entries or sum(item.size for item in self._entries.values()) > self.max_total_bytes:
            self._entries.popitem(last=False)
        return entry

    def _build(self, data, digest):
        entry = _Entry({"pdf_sha256": digest, "pages": []}, {})
        if PdfReader is None or not data.startswith(b"%PDF-"): return entry
        reader = None
        stream = BytesIO(data)
        try:
            reader = PdfReader(stream, strict=False)
            if reader.is_encrypted or len(reader.pages) > MAX_PAGES: return entry
            total_annotations, total_frames, pool = 0, 0, {}
            for page_number, page in enumerate(reader.pages, 1):
                refs = _object(page.get("/Annots", []))
                if not isinstance(refs, list): continue
                total_annotations += len(refs)
                if total_annotations > MAX_ANNOTATIONS: break
                families, controllers = {}, {}
                for reference in refs:
                    annotation = _object(reference)
                    if not isinstance(annotation, dict) or annotation.get("/Subtype") != "/Widget" or annotation.get("/FT") != "/Btn" or not (int(annotation.get("/Ff", 0)) & 65536): continue
                    name = _name(annotation)
                    match = FRAME_NAME.fullmatch(name)
                    controller = CONTROLLER_NAME.fullmatch(name)
                    if match: families.setdefault(match[1], []).append((int(match[2]), reference, annotation))
                    elif controller:
                        if controller[1] in controllers: controllers[controller[1]] = None
                        else: controllers[controller[1]] = (reference, annotation)
                page_manifest = {"page": page_number, "frames": [], "skip_ids": [], "families": []}
                for family, widgets in families.items():
                    if not MIN_FRAMES <= len(widgets) <= self.max_frames or total_frames+len(widgets) > self.max_frames or not controllers.get(family): continue
                    widgets.sort(key=lambda value: value[0])
                    if [index for index, _, _ in widgets] != list(range(len(widgets))): continue
                    try:
                        controller_ref, controller = controllers[family]
                        rectangle = _box(controller.get("/Rect"))
                        controller_id = _annotation_id(controller_ref)
                        rows, encoded, unique = [], {}, {}
                        for index, reference, annotation in widgets:
                            if "/OC" in annotation or float(annotation.get("/CA", 1)) != 1:
                                raise UnsupportedAppearance("Nonopaque annotation")
                            rect = _box(annotation.get("/Rect"))
                            if any(abs(a-b) > .01 for a, b in zip(rect, rectangle)):
                                raise UnsupportedAppearance("Frame rectangles disagree")
                            raw, width, height, box = _extract(annotation["/AP"]["/N"], reader)
                            raw = pool.get(raw, raw); raw = unique.setdefault(raw, raw)
                            identifier = _annotation_id(reference)
                            if identifier in encoded or identifier in entry.frames: raise UnsupportedAppearance("Duplicate annotation identity")
                            encoded[identifier] = raw
                            rows.append({"id": identifier, "index": index, "family": family,
                                         "width": width, "height": height, "imageBox": box})
                            if entry.size+sum(len(value) for value in unique if value not in pool) > self.max_document_bytes:
                                raise UnsupportedAppearance("Encoded family exceeds cache budget")
                        controller_image = _extract(controller["/AP"]["/N"], reader, allow_empty=True)
                        if controller_image is not None:
                            first = rows[0]
                            if controller_image != (encoded[first["id"]], first["width"], first["height"], first["imageBox"]):
                                raise UnsupportedAppearance("Controller appearance is not empty or the first frame")
                        added_size = sum(len(value) for value in unique if value not in pool)
                        pool.update(unique); entry.frames.update(encoded); entry.size += added_size
                        total_frames += len(rows)
                        page_manifest["frames"].extend(rows)
                        page_manifest["skip_ids"].extend([row["id"] for row in rows]+[controller_id])
                        page_manifest["families"].append({"family": family, "controller_id": controller_id,
                                                           "rect": list(rectangle), "frame_count": len(rows)})
                    except (ValueError, TypeError, KeyError, AttributeError, zlib.error, OverflowError):
                        continue
                if page_manifest["frames"]: entry.manifest["pages"].append(page_manifest)
        except Exception:
            # Optimisation never makes an unsupported/malformed PDF unviewable.
            return _Entry({"pdf_sha256": digest, "pages": []}, {})
        finally:
            if reader is not None: reader.close()
            stream.close()
        return entry

    def manifest(self, document, snapshot):
        with self._lock:
            return deepcopy(self._get(document, snapshot).manifest)

    def frame(self, document, snapshot, annotation_id):
        if not isinstance(annotation_id, str) or len(annotation_id) > 32 or not IDENTIFIER.fullmatch(annotation_id):
            raise KeyError(annotation_id)
        with self._lock:
            return self._get(document, snapshot).frames[annotation_id]

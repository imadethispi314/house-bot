import io
import struct
from PIL import Image

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_ICON_SIZES = [16, 32, 64, 128, 256, 512, 1024]
_ICON_TYPE_BY_SIZE = {
    16: b"icp4",
    32: b"icp5",
    64: b"icp6",
    128: b"ic07",
    256: b"ic08",
    512: b"ic09",
    1024: b"ic10",
}
_ICON_SIZE_BY_TYPE = {v: k for k, v in _ICON_TYPE_BY_SIZE.items()}
_ICON_SIZE_BY_TYPE.update({b"ic11": 32, b"ic12": 64, b"ic13": 256, b"ic14": 512})


def icns_to_png(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    if len(data) < 8 or data[:4] != b"icns":
        raise UserError("Not a valid ICNS file.")
    declared = struct.unpack(">I", data[4:8])[0]
    end = min(len(data), declared)
    pos = 8
    best_png = None
    best_size = -1
    while pos + 8 <= end:
        ctype = data[pos:pos + 4]
        clen = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        if clen < 8 or pos + clen > end:
            break
        payload = data[pos + 8:pos + clen]
        if payload.startswith(_PNG_SIG):
            sz = _ICON_SIZE_BY_TYPE.get(ctype, 0)
            if best_png is None or sz > best_size or (sz == best_size and len(payload) > len(best_png)):
                best_png = payload
                best_size = sz
        pos += clen
    if best_png is None:
        # Fallback to Pillow ICNS decoder if no raw PNG payload chunk
        img = Image.open(io.BytesIO(data))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    return best_png


def png_to_icns(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    img = Image.open(io.BytesIO(data)).convert("RGBA")
    max_dim = max(img.size)
    largest = _ICON_SIZES[-1]
    for s in _ICON_SIZES:
        if max_dim <= s:
            largest = s
            break
    chunks: list[tuple[bytes, bytes]] = []
    for size in _ICON_SIZES:
        if size > largest:
            break
        resized = img.resize((size, size), Image.LANCZOS)
        buf = io.BytesIO()
        resized.save(buf, format="PNG")
        chunks.append((_ICON_TYPE_BY_SIZE[size], buf.getvalue()))

    total = 8 + sum(8 + len(p) for _, p in chunks)
    out = bytearray()
    out.extend(b"icns")
    out.extend(struct.pack(">I", total))
    for ctype, payload in chunks:
        out.extend(ctype)
        out.extend(struct.pack(">I", 8 + len(payload)))
        out.extend(payload)
    return bytes(out)


def _find_first_ani_icon(data: bytes) -> bytes:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"ACON":
        raise UserError("Not a RIFF ACON (.ani) file.")

    def walk(start: int, end: int) -> bytes | None:
        pos = start
        while pos + 8 <= end:
            cid = data[pos:pos + 4]
            csize = struct.unpack("<I", data[pos + 4:pos + 8])[0]
            dstart = pos + 8
            dend = min(dstart + csize, end)
            if cid == b"icon":
                return data[dstart:dend]
            if cid == b"LIST" and dend - dstart >= 4:
                found = walk(dstart + 4, dend)
                if found:
                    return found
            pos = dstart + csize + (csize & 1)
        return None

    icon = walk(12, len(data))
    if not icon:
        raise UserError("Couldn't find an icon frame in the .ani file.")
    return icon


def _build_single_frame_ani(cur: bytes) -> bytes:
    pad = len(cur) & 1
    anih_size = 36
    list_size = 4 + 8 + len(cur) + pad
    riff_size = 4 + (8 + anih_size) + (8 + list_size)
    out = bytearray(8 + riff_size)
    out[0:4] = b"RIFF"
    struct.pack_into("<I", out, 4, riff_size)
    out[8:12] = b"ACON"
    out[12:16] = b"anih"
    struct.pack_into("<IIII", out, 16, anih_size, anih_size, 1, 1)
    struct.pack_into("<II", out, 48, 11, 1)
    out[56:60] = b"LIST"
    struct.pack_into("<I", out, 60, list_size)
    out[64:68] = b"fram"
    out[68:72] = b"icon"
    struct.pack_into("<I", out, 72, len(cur))
    out[76:76 + len(cur)] = cur
    return bytes(out)


def _cur_to_ico(data: bytes) -> bytes:
    if len(data) < 6:
        raise UserError("Invalid CUR file.")
    out = bytearray(data)
    out[2] = 1
    count = out[4]
    for i in range(count):
        if 14 + i * 16 <= len(out):
            out[10 + i * 16] = 1
            out[11 + i * 16] = 0
            out[12 + i * 16] = 0
            out[13 + i * 16] = 0
    return bytes(out)


def _ico_to_cur(data: bytes) -> bytes:
    if len(data) < 6:
        raise UserError("Invalid ICO file.")
    out = bytearray(data)
    out[2] = 2
    count = struct.unpack("<H", out[4:6])[0]
    for i in range(count):
        if 14 + i * 16 <= len(out):
            out[10 + i * 16] = 0
            out[11 + i * 16] = 0
            out[12 + i * 16] = 0
            out[13 + i * 16] = 0
    return bytes(out)


def convert_curani(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    if src == "ani" and dst == "cur":
        return _find_first_ani_icon(data)
    if src == "cur" and dst == "ani":
        return _build_single_frame_ani(data)
    if src == "cur" and dst == "ico":
        return _cur_to_ico(data)
    if src == "ico" and dst == "cur":
        return _ico_to_cur(data)
    raise UserError(f"Unsupported cursor conversion: {src} -> {dst}")


def register(graph: TraversionGraph) -> None:
    graph.add_pair("icns", "png", "icns", icns_to_png, lossless=False)
    graph.add_pair("png", "icns", "icns", png_to_icns, lossless=False)
    graph.add_pair("ani", "cur", "curani", convert_curani, lossless=False)
    graph.add_pair("cur", "ani", "curani", convert_curani, lossless=True)
    graph.add_pair("cur", "ico", "curani", convert_curani, lossless=False)
    graph.add_pair("ico", "cur", "curani", convert_curani, lossless=False)

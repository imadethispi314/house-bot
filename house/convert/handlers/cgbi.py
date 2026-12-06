import struct
import zlib

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def revert_cgbi_png(data: bytes) -> bytes:
    """Revert Apple CgBI PNG back to standard RGBA PNG."""
    if not data.startswith(_PNG_SIG):
        raise UserError("Not a PNG file.")

    pos = 8
    chunks: list[tuple[bytes, bytes]] = []
    is_cgbi = False
    idat_parts: list[bytes] = []
    width = 0
    height = 0

    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        pos += 12 + length

        if ctype == b"CgBI":
            is_cgbi = True
            continue
        if ctype == b"iDOT":
            continue
        if ctype == b"IHDR" and len(payload) >= 8:
            width, height = struct.unpack(">II", payload[:8])
        if ctype == b"IDAT" and is_cgbi:
            idat_parts.append(payload)
            continue
        if ctype == b"IEND" and is_cgbi:
            raw = zlib.decompress(b"".join(idat_parts), -zlib.MAX_WBITS)
            stride = width * 4
            out_scanlines = bytearray()
            prev = bytearray(stride)
            row = bytearray(stride)
            for y in range(height):
                in_start = y * (stride + 1)
                flt = raw[in_start]
                for x in range(stride):
                    val = raw[in_start + 1 + x] if in_start + 1 + x < len(raw) else 0
                    left = row[x - 4] if x >= 4 else 0
                    up = prev[x]
                    up_left = prev[x - 4] if x >= 4 else 0
                    if flt == 1:
                        pred = left
                    elif flt == 2:
                        pred = up
                    elif flt == 3:
                        pred = (left + up) >> 1
                    elif flt == 4:
                        pred = _paeth(left, up, up_left)
                    else:
                        pred = 0
                    row[x] = (val + pred) & 0xFF
                out_scanlines.append(0)
                # Swap BGRA -> RGBA
                for x in range(0, stride, 4):
                    b, g, r, a = row[x], row[x + 1], row[x + 2], row[x + 3]
                    out_scanlines.extend((r, g, b, a))
                prev[:] = row
            chunks.append((b"IDAT", zlib.compress(bytes(out_scanlines))))
        chunks.append((ctype, payload))

    out = bytearray(_PNG_SIG)
    for ctype, payload in chunks:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        out.extend(struct.pack(">I", len(payload)))
        out.extend(ctype)
        out.extend(payload)
        out.extend(struct.pack(">I", crc))
    return bytes(out)


def _cgbi_to_png(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    return revert_cgbi_png(data)


def register(graph: TraversionGraph) -> None:
    graph.add_pair("cgbi", "png", "cgbiToPng", _cgbi_to_png, lossless=True)

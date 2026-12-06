import io
import struct
from PIL import Image

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph

_QOI_MAGIC = b"qoif"
_QOI_END = b"\x00\x00\x00\x00\x00\x00\x00\x01"
_OP_INDEX = 0x00
_OP_DIFF = 0x40
_OP_LUMA = 0x80
_OP_RUN = 0xC0
_OP_RGB = 0xFE
_OP_RGBA = 0xFF


def _color_hash(r: int, g: int, b: int, a: int) -> int:
    return (r * 3 + g * 5 + b * 7 + a * 11) % 64


def encode_qoi(png_bytes: bytes) -> bytes:
    img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    w, h = img.size
    pixels = img.tobytes()
    total = w * h

    out = bytearray()
    out.extend(_QOI_MAGIC)
    out.extend(struct.pack(">IIBB", w, h, 4, 0))

    index = [(0, 0, 0, 0)] * 64
    pr, pg, pb, pa = 0, 0, 0, 255
    run = 0

    for i in range(0, total * 4, 4):
        r, g, b, a = pixels[i], pixels[i + 1], pixels[i + 2], pixels[i + 3]
        if (r, g, b, a) == (pr, pg, pb, pa):
            run += 1
            if run == 62 or i + 4 == total * 4:
                out.append(_OP_RUN | (run - 1))
                run = 0
        else:
            if run > 0:
                out.append(_OP_RUN | (run - 1))
                run = 0
            idx = _color_hash(r, g, b, a)
            if index[idx] == (r, g, b, a):
                out.append(_OP_INDEX | idx)
            else:
                index[idx] = (r, g, b, a)
                if a == pa:
                    vr = (r - pr) & 0xFF
                    vg = (g - pg) & 0xFF
                    vb = (b - pb) & 0xFF
                    if vr > 127:
                        vr -= 256
                    if vg > 127:
                        vg -= 256
                    if vb > 127:
                        vb -= 256
                    vg_r = vr - vg
                    vg_b = vb - vg
                    if -2 <= vr <= 1 and -2 <= vg <= 1 and -2 <= vb <= 1:
                        out.append(_OP_DIFF | ((vr + 2) << 4) | ((vg + 2) << 2) | (vb + 2))
                    elif -32 <= vg <= 31 and -8 <= vg_r <= 7 and -8 <= vg_b <= 7:
                        out.append(_OP_LUMA | (vg + 32))
                        out.append(((vg_r + 8) << 4) | (vg_b + 8))
                    else:
                        out.extend((_OP_RGB, r, g, b))
                else:
                    out.extend((_OP_RGBA, r, g, b, a))
            pr, pg, pb, pa = r, g, b, a

    out.extend(_QOI_END)
    return bytes(out)


def decode_qoi(data: bytes) -> bytes:
    if len(data) < 22 or data[:4] != _QOI_MAGIC:
        raise UserError("Invalid QOI image header.")
    w, h, channels, _ = struct.unpack(">IIBB", data[4:14])
    if w == 0 or h == 0 or w * h > 32_000_000:
        raise UserError("QOI image dimensions are out of bounds.")

    total = w * h
    pixels = bytearray(total * 4)
    index = [(0, 0, 0, 0)] * 64
    r, g, b, a = 0, 0, 0, 255
    pos = 14
    end = len(data) - 8
    run = 0

    for px in range(total):
        if run > 0:
            run -= 1
        elif pos < end:
            b1 = data[pos]
            pos += 1
            if b1 == _OP_RGB:
                r, g, b = data[pos], data[pos + 1], data[pos + 2]
                pos += 3
            elif b1 == _OP_RGBA:
                r, g, b, a = data[pos], data[pos + 1], data[pos + 2], data[pos + 3]
                pos += 4
            elif (b1 & 0xC0) == _OP_INDEX:
                r, g, b, a = index[b1 & 0x3F]
            elif (b1 & 0xC0) == _OP_DIFF:
                r = (r + ((b1 >> 4) & 0x03) - 2) & 0xFF
                g = (g + ((b1 >> 2) & 0x03) - 2) & 0xFF
                b = (b + (b1 & 0x03) - 2) & 0xFF
            elif (b1 & 0xC0) == _OP_LUMA:
                b2 = data[pos]
                pos += 1
                vg = (b1 & 0x3F) - 32
                r = (r + vg - 8 + ((b2 >> 4) & 0x0F)) & 0xFF
                g = (g + vg) & 0xFF
                b = (b + vg - 8 + (b2 & 0x0F)) & 0xFF
            elif (b1 & 0xC0) == _OP_RUN:
                run = b1 & 0x3F
            index[_color_hash(r, g, b, a)] = (r, g, b, a)

        off = px * 4
        pixels[off] = r
        pixels[off + 1] = g
        pixels[off + 2] = b
        pixels[off + 3] = a

    img = Image.frombytes("RGBA" if channels == 4 else "RGB", (w, h), bytes(pixels) if channels == 4 else bytes(
        b for idx in range(0, len(pixels), 4) for b in pixels[idx:idx + 3]
    ))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _png_to_qoi(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    return encode_qoi(data)


def _qoi_to_png(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    return decode_qoi(data)


def register(graph: TraversionGraph) -> None:
    graph.add_pair("png", "qoi", "qoiFu", _png_to_qoi, lossless=True)
    graph.add_pair("qoi", "png", "qoiFu", _qoi_to_png, lossless=True)

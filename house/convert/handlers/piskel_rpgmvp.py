import base64
import io
import json
import zipfile
from PIL import Image

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph


def _decode_piskel(data: bytes) -> tuple[Image.Image, int, int, int]:
    try:
        contents = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise UserError("Invalid .piskel file.") from None

    if contents.get("modelVersion") != 2:
        raise UserError("Only version 2 .piskel files are supported.")

    piskel = contents.get("piskel", {})
    layers = piskel.get("layers", [])
    if not layers:
        raise UserError("No layers found in .piskel file.")

    w = int(piskel["width"])
    h = int(piskel["height"])
    first = json.loads(layers[0])
    frame_count = int(first["frameCount"])

    canvas = Image.new("RGBA", (w * frame_count, h), (0, 0, 0, 0))
    for layer_raw in layers:
        layer = json.loads(layer_raw)
        opacity = float(layer.get("opacity", 1.0))
        b64_uri = layer["chunks"][0]["base64PNG"]
        _, b64_payload = b64_uri.split(",", 1)
        layer_img = Image.open(io.BytesIO(base64.b64decode(b64_payload))).convert("RGBA")
        if opacity < 1.0:
            r, g, b, a = layer_img.split()
            a = a.point(lambda v: int(v * opacity))
            layer_img = Image.merge("RGBA", (r, g, b, a))
        canvas = Image.alpha_composite(canvas, layer_img)

    return canvas, w, h, frame_count


def convert_piskel(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    sheet, w, h, frame_count = _decode_piskel(data)
    if dst == "png":
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        return buf.getvalue()
    if dst == "zip":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for i in range(frame_count):
                frame = sheet.crop((i * w, 0, (i + 1) * w, h))
                fbuf = io.BytesIO()
                frame.save(fbuf, format="PNG")
                zf.writestr(f"{ctx.stem}_Frame{i}.png", fbuf.getvalue())
        return buf.getvalue()
    raise UserError(f"Unsupported piskel target: {dst}")


_PNG_HDR = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52])


def decrypt_rpgmvp(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    if len(data) < 32:
        raise UserError("Invalid .rpgmvp file (too short).")
    if not data.startswith(b"RPGMV\x00\x00\x00"):
        raise UserError("Invalid .rpgmvp header.")
    # Bytes 16..32 are the PNG header XORed with the 16-byte encryption key;
    # restoring the standard 16-byte PNG signature + IHDR header decrypts it directly.
    return _PNG_HDR + data[32:]


def register(graph: TraversionGraph) -> None:
    graph.add_pair("piskel", "png", "piskel", convert_piskel, lossless=True)
    graph.add_pair("piskel", "zip", "piskel", convert_piskel, lossless=True)
    graph.add_pair("rpgmvp", "png", "rpgmvp", decrypt_rpgmvp, lossless=True)

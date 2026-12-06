import io
from PIL import Image, ImageOps
import numpy as np

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph
import house.effects.imagefx as imagefx

IMAGE_READ_FORMATS = {
    "png", "jpg", "webp", "gif", "apng", "avif", "bmp", "ico", "icns",
    "tiff", "tga", "dds", "pnm", "pgm", "ppm", "pbm", "pcx", "sgi",
    "xbm", "jp2", "j2k", "psd", "eps", "ps",
}

IMAGE_WRITE_FORMATS = {
    "png", "jpg", "webp", "gif", "apng", "avif", "bmp", "ico",
    "tiff", "tga", "dds", "pnm", "pgm", "ppm", "pbm", "pcx", "sgi",
    "xbm", "jp2", "j2k", "eps", "ps",
}

_OPAQUE_FORMATS = {"jpg", "bmp", "eps", "ps", "ppm", "pgm", "pbm", "pnm", "pcx", "xbm", "pdf"}
_LOSSLESS_FORMATS = {"png", "apng", "bmp", "tiff", "tga", "pnm", "pgm", "ppm", "pbm", "sgi", "pcx"}


def _flatten_alpha(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA", "P", "PA"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return img.convert("RGB")


def _pil_save_format(ext: str) -> str:
    Image.init()
    return Image.EXTENSION[f".{ext}"]


def convert_image_to_image(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
    except (OSError, ValueError, SyntaxError):
        raise UserError("I couldn't read that image file.") from None

    n_frames = getattr(img, "n_frames", 1)
    save_fmt = "PDF" if dst_fmt == "pdf" else _pil_save_format(dst_fmt)

    if n_frames > 1 and dst_fmt in ("gif", "webp", "apng"):
        frames = []
        durations = []
        for idx in range(min(n_frames, 300)):
            img.seek(idx)
            frame = img.convert("RGBA")
            if max(frame.size) > 720:
                frame.thumbnail((720, 720), Image.LANCZOS)
            frames.append(frame)
            durations.append(img.info.get("duration", 80) or 80)

        buf = io.BytesIO()
        frames[0].save(
            buf,
            format=save_fmt,
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
        )
        if buf.tell() <= ctx.size_limit:
            return buf.getvalue()

    working = img.copy()
    if dst_fmt == "ico":
        working.thumbnail((256, 256), Image.LANCZOS)
    elif max(working.size) > 4096:
        working.thumbnail((4096, 4096), Image.LANCZOS)

    if dst_fmt in _OPAQUE_FORMATS:
        working = _flatten_alpha(working)
    elif dst_fmt == "xbm":
        working = working.convert("1")
    elif dst_fmt == "pgm":
        working = working.convert("L")
    elif dst_fmt == "pbm":
        working = working.convert("1")
    elif working.mode not in ("RGB", "RGBA", "L"):
        working = working.convert("RGBA" if "A" in working.getbands() else "RGB")

    while True:
        buf = io.BytesIO()
        save_kwargs = {}
        if dst_fmt in ("jpg", "webp", "avif"):
            save_kwargs["quality"] = 90
        working.save(buf, format=save_fmt, **save_kwargs)
        if buf.tell() <= ctx.size_limit or min(working.size) < 64:
            return buf.getvalue()
        working = working.resize(
            (max(1, int(working.width * 0.75)), max(1, int(working.height * 0.75))),
            Image.LANCZOS,
        )


def convert_image_to_svg(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img).convert("RGBA")
    except (OSError, ValueError, SyntaxError):
        raise UserError("I couldn't read that image file.") from None

    max_side = 160
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.NEAREST)

    quantized = img.quantize(colors=16, method=Image.Quantize.FASTOCTREE).convert("RGBA")
    arr = np.array(quantized)
    h, w, _ = arr.shape

    rects: list[str] = []
    for y in range(h):
        x = 0
        while x < w:
            r, g, b, a = (int(v) for v in arr[y, x])
            run = 1
            while x + run < w and tuple(arr[y, x + run]) == (r, g, b, a):
                run += 1
            if a > 0:
                fill = f"#{r:02x}{g:02x}{b:02x}"
                op = f' fill-opacity="{a / 255:.2f}"' if a < 255 else ""
                rects.append(f'<rect x="{x}" y="{y}" width="{run}" height="1" fill="{fill}"{op}/>')
            x += run

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{w}" height="{h}" shape-rendering="crispEdges">\n'
        + "\n".join(rects)
        + "\n</svg>\n"
    )
    return svg.encode("utf-8")


def convert_image_to_txt(data: bytes, src_fmt: str, dst_fmt: str, ctx: ConvertContext) -> bytes:
    buf, _ = imagefx.ascii_art(data, width=100, color=False, as_text=True, limit=ctx.size_limit)
    return buf.getvalue()


def register(graph: TraversionGraph) -> None:
    for src in IMAGE_READ_FORMATS:
        for dst in IMAGE_WRITE_FORMATS | {"pdf"}:
            if src != dst:
                lossless = src in _LOSSLESS_FORMATS and dst in _LOSSLESS_FORMATS
                graph.add_pair(src, dst, "ImagePillow", convert_image_to_image, lossless=lossless)
        graph.add_pair(src, "txt", "ImageAscii", convert_image_to_txt, lossless=False, extra_cost=1.5)
    for src in ("png", "jpg", "webp", "bmp"):
        graph.add_pair(src, "svg", "svgTrace", convert_image_to_svg, lossless=False, extra_cost=0.8)

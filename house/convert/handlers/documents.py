import io
import re
import textwrap
import xml.etree.ElementTree as ET
import zlib
from PIL import Image, ImageDraw, ImageFont

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph


def extract_pdf_text(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw_stream = match.group(1)
        try:
            raw_stream = zlib.decompress(raw_stream)
        except zlib.error:
            pass
        for lit in re.findall(rb"\(([^()]{1,300})\)\s*Tj", raw_stream):
            chunks.append(lit.decode("latin-1", "replace"))

    if chunks:
        return "\n".join(chunks).encode("utf-8")

    printable = re.findall(rb"[ -~]{4,}", data)
    if printable:
        return b"\n".join(printable[:500])
    return f"Binary PDF ({len(data)} bytes)".encode("utf-8")


def text_to_pdf(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    """Render text/code/markdown into a clean multi-page PDF via Pillow."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")

    wrapped: list[str] = []
    for line in text.splitlines() or [""]:
        wrapped.extend(textwrap.wrap(line, width=90) or [""])

    try:
        font = ImageFont.load_default(size=16)
    except TypeError:
        font = ImageFont.load_default()

    page_w, page_h = 1240, 1754  # ~150 DPI A4
    margin_x, margin_y = 72, 72
    line_h = 24
    lines_per_page = max(1, (page_h - 2 * margin_y) // line_h)

    pages: list[Image.Image] = []
    for start in range(0, max(1, len(wrapped)), lines_per_page):
        chunk = wrapped[start:start + lines_per_page]
        img = Image.new("RGB", (page_w, page_h), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        for i, ln in enumerate(chunk):
            draw.text((margin_x, margin_y + i * line_h), ln, font=font, fill=(24, 24, 27))
        pages.append(img)
        if len(pages) >= 25:
            break

    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:], resolution=150.0)
    return buf.getvalue()


_ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def _vd_color(val: str | None) -> str:
    if not val:
        return "none"
    val = val.strip()
    if val.startswith("#") and len(val) == 9:
        # #AARRGGBB -> #RRGGBB
        return "#" + val[3:]
    return val


def vectordrawable_to_svg(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    try:
        root = ET.fromstring(data.decode("utf-8-sig"))
    except Exception:
        raise UserError("Invalid Android VectorDrawable XML.") from None

    vw = root.attrib.get(f"{_ANDROID_NS}viewportWidth", "24")
    vh = root.attrib.get(f"{_ANDROID_NS}viewportHeight", "24")
    paths: list[str] = []

    def walk(elem: ET.Element) -> None:
        tag = elem.tag.split("}")[-1]
        if tag == "path":
            d = elem.attrib.get(f"{_ANDROID_NS}pathData", "")
            fill = _vd_color(elem.attrib.get(f"{_ANDROID_NS}fillColor"))
            stroke = _vd_color(elem.attrib.get(f"{_ANDROID_NS}strokeColor"))
            sw = elem.attrib.get(f"{_ANDROID_NS}strokeWidth", "")
            attrs = [f'd="{d}"', f'fill="{fill}"']
            if stroke != "none":
                attrs.append(f'stroke="{stroke}"')
            if sw:
                attrs.append(f'stroke-width="{sw}"')
            paths.append(f'<path {" ".join(attrs)}/>')
        for child in elem:
            walk(child)

    walk(root)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vw} {vh}" width="{vw}" height="{vh}">\n'
        + "\n".join(paths)
        + "\n</svg>\n"
    )
    return svg.encode("utf-8")


def register(graph: TraversionGraph) -> None:
    graph.add_pair("pdf", "txt", "pdfparse", extract_pdf_text, lossless=False, extra_cost=1.0)
    for src in ("txt", "md", "json", "csv"):
        graph.add_pair(src, "pdf", "textToPdf", text_to_pdf, lossless=False, extra_cost=0.5)
    graph.add_pair("vectordrawable", "svg", "vectorDrawable", vectordrawable_to_svg, lossless=True)

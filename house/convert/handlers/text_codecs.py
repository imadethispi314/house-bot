import base64
import html
import io
import json
import re
import textwrap
from html.parser import HTMLParser
from PIL import Image, ImageDraw, ImageFont

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph

TEXT_LIKE_FORMATS = {
    "txt", "md", "html", "json", "jsonl", "json5", "jsonc", "csv", "tsv",
    "xml", "ini", "yml", "toml", "py", "js", "c", "cpp", "go", "bat",
    "sh", "cs", "rs", "css", "b64", "hex", "utf16le", "utf16be", "utf32le", "utf32be",
}


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _decode_with_encoding(data: bytes, fmt: str) -> str:
    if fmt == "utf16le":
        return data.decode("utf-16-le").lstrip("\ufeff")
    if fmt == "utf16be":
        return data.decode("utf-16-be").lstrip("\ufeff")
    if fmt == "utf32le":
        return data.decode("utf-32-le").lstrip("\ufeff")
    if fmt == "utf32be":
        return data.decode("utf-32-be").lstrip("\ufeff")
    if fmt == "b64":
        try:
            return base64.b64decode(data.decode("ascii").strip(), validate=True).decode("utf-8", "replace")
        except Exception:
            pass
    if fmt == "hex":
        try:
            cleaned = re.sub(r"\s+", "", data.decode("ascii"))
            return bytes.fromhex(cleaned).decode("utf-8", "replace")
        except Exception:
            pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _encode_with_encoding(text: str, fmt: str) -> bytes:
    if fmt == "utf16le":
        return b"\xff\xfe" + text.encode("utf-16-le")
    if fmt == "utf16be":
        return b"\xfe\xff" + text.encode("utf-16-be")
    if fmt == "utf32le":
        return b"\xff\xfe\x00\x00" + text.encode("utf-32-le")
    if fmt == "utf32be":
        return b"\x00\x00\xfe\xff" + text.encode("utf-32-be")
    if fmt == "b64":
        return base64.b64encode(text.encode("utf-8"))
    if fmt == "hex":
        return text.encode("utf-8").hex(" ").encode("utf-8")
    return text.encode("utf-8")


def _c_string(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if ch in ('\\', '"', '?'):
            out.append(f"\\{ch}")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\{code:03o}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _text_to_source(text: str, dst: str) -> str:
    norm = text.replace("\r\n", "\n")
    if dst == "py":
        return f"print({json.dumps(norm)})\n"
    if dst == "js":
        return f"console.log({json.dumps(norm)});\n"
    if dst == "c":
        return f'#include <stdio.h>\n\nint main() {{ printf("%s\\n", {_c_string(norm)}); }}\n'
    if dst == "cpp":
        return f"#include <iostream>\n\nint main() {{ std::cout << {json.dumps(norm)} << std::endl; }}\n"
    if dst == "go":
        return f'package main\n\nimport "fmt"\n\nfunc main() {{\n\tfmt.Println({json.dumps(norm)})\n}}\n'
    if dst == "bat":
        escaped = norm.replace("%", "%%")
        escaped = re.sub(r'[\^&|<>"]', r"^\g<0>", escaped)
        echos = "".join(f"echo({line}\r\n" for line in escaped.split("\n"))
        return f"@echo off\r\nchcp 65001 >nul\r\n{echos}pause\r\n"
    if dst == "sh":
        escaped = norm.replace("'", "'\"'\"'")
        return f"#!/bin/sh\nprintf '%s\\n' '{escaped}'\n"
    if dst == "cs":
        escaped = norm.replace('"', '""')
        return f'using System;\n\nConsole.WriteLine(@"{escaped}");\n\nConsole.Read();\n'
    if dst == "rs":
        parts = []
        for ch in norm:
            code = ord(ch)
            if ch in ("\\", '"'):
                parts.append(f"\\{ch}")
            elif ch == "\n":
                parts.append("\\n")
            elif ch == "\r":
                parts.append("\\r")
            elif ch == "\t":
                parts.append("\\t")
            elif code < 0x20 or code == 0x7F:
                parts.append(f"\\u{{{code:x}}}")
            else:
                parts.append(ch)
        return f'fn main() {{ println!("{{}}", "{"".join(parts)}"); }}\n'
    raise UserError(f"Unsupported source target: {dst}")


def convert_text_to_text(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    if dst == "b64" and src not in ("b64", "hex"):
        return base64.b64encode(data)
    if dst == "hex" and src not in ("b64", "hex"):
        return data.hex(" ").encode("utf-8")
    if src == "b64" and dst == "txt":
        try:
            return base64.b64decode(data.decode("ascii").strip(), validate=True)
        except Exception:
            pass
    if src == "hex" and dst == "txt":
        try:
            return bytes.fromhex(re.sub(r"\s+", "", data.decode("ascii")))
        except Exception:
            pass

    text = _decode_with_encoding(data, src)

    if src == "html" and dst == "txt":
        parser = _HTMLTextExtractor()
        parser.feed(text)
        return "".join(parser.parts).strip().encode("utf-8")

    if dst == "html":
        escaped = html.escape(text)
        doc = (
            "<!doctype html>\n<html><head><meta charset='utf-8'>"
            "<style>body{background:#111;color:#eee;font-family:monospace;padding:24px}</style>"
            f"</head><body><pre>{escaped}</pre></body></html>\n"
        )
        return doc.encode("utf-8")

    if src == "txt" and dst in ("py", "js", "c", "cpp", "go", "bat", "sh", "cs", "rs"):
        return _text_to_source(text, dst).encode("utf-8")

    return _encode_with_encoding(text, dst)


def convert_text_to_png(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    text = _decode_with_encoding(data, src)
    wrapped: list[str] = []
    for line in text.splitlines() or [""]:
        wrapped.extend(textwrap.wrap(line, width=88) or [""])
        if len(wrapped) >= 60:
            break
    lines = wrapped[:60]

    try:
        font = ImageFont.load_default(size=15)
    except TypeError:
        font = ImageFont.load_default()

    char_w = max(8, round(font.getlength("M")))
    line_h = font.getbbox("Mg")[3] + 6
    max_cols = max((len(line) for line in lines), default=20)
    width = max(320, min(1400, max_cols * char_w + 48))
    height = max(160, len(lines) * line_h + 48)

    img = Image.new("RGB", (width, height), (24, 24, 27))
    draw = ImageDraw.Draw(img)
    for idx, line in enumerate(lines):
        draw.text((24, 24 + idx * line_h), line, font=font, fill=(244, 244, 245))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def convert_exe_to_bat(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    b64 = base64.b64encode(data).decode("ascii")
    safe_name = ctx.stem.replace("%", "%%")
    bat = (
        "@echo off\r\n"
        "setlocal\r\n"
        f'set "outExe=%TEMP%\\{safe_name}.exe"\r\n'
        'set "b64file=%TEMP%\\payload.b64"\r\n'
        'set "selfBat=%~f0"\r\n'
        "if exist \"%b64file%\" del \"%b64file%\"\r\n"
        "if exist \"%outExe%\" del \"%outExe%\"\r\n"
        "powershell -NoProfile -Command \"$lines = Get-Content -LiteralPath $env:selfBat; "
        "$start = $lines.IndexOf('-----BEGIN PAYLOAD-----') + 1; "
        "$end = $lines.IndexOf('-----END PAYLOAD-----'); "
        "$payload = $lines[$start..($end-1)]; "
        "Set-Content -LiteralPath $env:b64file -Value $payload -Encoding ASCII\"\r\n"
        "certutil -decode \"%b64file%\" \"%outExe%\" >nul\r\n"
        "if exist \"%outExe%\" \"%outExe%\"\r\n"
        "exit /b\r\n"
        "-----BEGIN PAYLOAD-----\r\n"
        f"{b64}\r\n"
        "-----END PAYLOAD-----\r\n"
    )
    return bat.encode("ascii")


def register(graph: TraversionGraph) -> None:
    encodings = ("txt", "utf16le", "utf16be", "utf32le", "utf32be", "b64", "hex")
    for src in encodings:
        for dst in encodings:
            if src != dst:
                graph.add_pair(src, dst, "textEncoding", convert_text_to_text, lossless=True)

    for src in ("txt", "md", "html", "css", "py", "js", "c", "cpp", "go", "bat", "sh", "cs", "rs"):
        if src != "txt":
            graph.add_pair(src, "txt", "text", convert_text_to_text, lossless=(src != "html"))
        if src != "html":
            graph.add_pair(src, "html", "htmlEmbed", convert_text_to_text, lossless=False)
        graph.add_pair(src, "png", "textToPng", convert_text_to_png, lossless=False, extra_cost=0.8)

    for src in ("txt",):
        for dst in ("py", "js", "c", "cpp", "go", "bat", "sh", "cs", "rs"):
            graph.add_pair(src, dst, "textToSource", convert_text_to_text, lossless=True)

    graph.add_pair("txt", "md", "text", convert_text_to_text, lossless=True)
    graph.add_pair("md", "txt", "text", convert_text_to_text, lossless=True)
    graph.add_pair("exe", "bat", "exeToBat", convert_exe_to_bat, lossless=True)

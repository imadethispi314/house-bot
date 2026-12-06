from pathlib import Path

from house.convert.formats import FORMATS, normalize_format

_MIME_TO_FMT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/bmp": "bmp",
    "image/x-icon": "ico",
    "image/vnd.microsoft.icon": "ico",
    "image/tiff": "tiff",
    "image/icns": "icns",
    "image/svg+xml": "svg",
    "image/x-qoi": "qoi",
    "image/x-rgb": "rgb",
    "image/x-rgba": "rgba",
    "image/png+json": "piskel",
    "application/x-rpgmvp": "rpgmvp",
    "application/x-navi-animation": "ani",
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "video/webm": "webm",
    "video/x-matroska": "mkv",
    "video/x-msvideo": "avi",
    "video/x-ms-asf": "wmv",
    "video/ogg": "ogv",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/flac": "flac",
    "audio/aac": "aac",
    "audio/mp4": "m4a",
    "audio/aiff": "aiff",
    "application/pdf": "pdf",
    "application/zip": "zip",
    "application/x-tar": "tar",
    "application/gzip": "tgz",
    "application/vnd.comicbook+zip": "cbz",
    "application/vnd.sqlite3": "sqlite",
    "application/x-sqlite3": "sqlite",
    "application/json": "json",
    "application/jsonl": "jsonl",
    "application/json5": "json5",
    "application/bson": "bson",
    "application/yaml": "yml",
    "text/yaml": "yml",
    "application/toml": "toml",
    "text/csv": "csv",
    "text/tab-separated-values": "tsv",
    "text/html": "html",
    "text/markdown": "md",
    "application/xml": "xml",
    "text/xml": "xml",
    "text/plain": "txt",
}


def detect_source_format(filename: str, content_type: str | None, data: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".tar.gz"):
        return "tgz"

    # Special magic overrides even if extension is .png / .xml / .dat
    head = data[:32]
    if head.startswith(b"\x89PNG\r\n\x1a\n") and b"CgBI" in data[:64]:
        return "cgbi"
    if head.startswith(b"RPGMV\x00\x00\x00"):
        return "rpgmvp"

    ext = normalize_format(Path(lower).suffix.lstrip("."))
    if ext in FORMATS:
        # Differentiate .xml between vectordrawable and generic xml
        if ext == "xml" and b"<vector" in data[:1024]:
            return "vectordrawable"
        return ext

    if content_type:
        mime = content_type.split(";")[0].strip().lower()
        if mime in _MIME_TO_FMT:
            return _MIME_TO_FMT[mime]

    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"qoif"):
        return "qoi"
    if head.startswith(b"icns"):
        return "icns"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"RIFF") and head[8:12] == b"AVI ":
        return "avi"
    if head.startswith(b"RIFF") and head[8:12] == b"ACON":
        return "ani"
    if head.startswith(b"SQLite format 3\x00"):
        return "sqlite"
    if head.startswith((b"IWAD", b"PWAD")):
        return "wad"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\x1f\x8b"):
        return "tgz"
    if head.startswith(b"fLaC"):
        return "flac"
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "mp3"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if head.startswith(b"MZ"):
        return "exe"

    # BOM checks for UTF-16 / UTF-32
    if data.startswith((b"\xff\xfe\x00\x00",)):
        return "utf32le"
    if data.startswith((b"\x00\x00\xfe\xff",)):
        return "utf32be"
    if data.startswith(b"\xff\xfe"):
        return "utf16le"
    if data.startswith(b"\xfe\xff"):
        return "utf16be"

    try:
        sample = data[:4096].decode("utf-8")
        if all(ch.isprintable() or ch in "\r\n\t" for ch in sample):
            stripped = sample.lstrip()
            if stripped.startswith("<svg"):
                return "svg"
            if stripped.startswith("<vector"):
                return "vectordrawable"
            return "txt"
    except UnicodeDecodeError:
        pass

    return "bin"

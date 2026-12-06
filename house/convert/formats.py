from dataclasses import dataclass, field
from typing import Sequence


class Category:
    IMAGE = "image"
    VECTOR = "vector"
    VIDEO = "video"
    AUDIO = "audio"
    TEXT = "text"
    DATA = "data"
    CODE = "code"
    DOCUMENT = "document"
    SPREADSHEET = "spreadsheet"
    PRESENTATION = "presentation"
    ARCHIVE = "archive"
    FONT = "font"
    MODEL = "model"
    DATABASE = "database"


@dataclass(frozen=True)
class FormatDef:
    name: str
    format: str
    extension: str
    mime: str
    categories: tuple[str, ...]

    @property
    def id(self) -> str:
        return self.extension or self.format


def _f(name: str, fmt: str, ext: str, mime: str, cats: str | Sequence[str]) -> FormatDef:
    cat_tuple = (cats,) if isinstance(cats, str) else tuple(cats)
    return FormatDef(name=name, format=fmt, extension=ext, mime=mime, categories=cat_tuple)


FORMATS: dict[str, FormatDef] = {
    # Images
    "png": _f("Portable Network Graphics", "png", "png", "image/png", Category.IMAGE),
    "apng": _f("Animated Portable Network Graphics", "apng", "apng", "image/png", Category.IMAGE),
    "jpg": _f("Joint Photographic Experts Group JFIF", "jpeg", "jpg", "image/jpeg", Category.IMAGE),
    "webp": _f("WebP", "webp", "webp", "image/webp", Category.IMAGE),
    "avif": _f("AV1 Image File Format", "avif", "avif", "image/avif", Category.IMAGE),
    "gif": _f("CompuServe Graphics Interchange Format (GIF)", "gif", "gif", "image/gif", (Category.IMAGE, Category.VIDEO)),
    "bmp": _f("Microsoft Windows bitmap image", "bmp", "bmp", "image/bmp", Category.IMAGE),
    "tiff": _f("Tagged Image File Format", "tiff", "tiff", "image/tiff", Category.IMAGE),
    "tga": _f("Truevision TGA", "tga", "tga", "image/x-tga", Category.IMAGE),
    "dds": _f("DirectDraw Surface", "dds", "dds", "image/vnd-ms.dds", Category.IMAGE),
    "qoi": _f("Quite OK Image", "qoi", "qoi", "image/x-qoi", Category.IMAGE),
    "rgb": _f("Raw red, green, and blue samples", "rgb", "rgb", "image/x-rgb", Category.IMAGE),
    "rgba": _f("Raw red, green, blue, and alpha samples", "rgba", "rgba", "image/x-rgba", Category.IMAGE),
    "cgbi": _f("iPhone optimized CgBI PNG", "cgbi-png", "cgbi", "image/png", Category.IMAGE),
    "pnm": _f("Portable anymap", "pnm", "pnm", "image/x-portable-pixmap", Category.IMAGE),
    "pgm": _f("Portable graymap format", "pgm", "pgm", "image/x-portable-greymap", Category.IMAGE),
    "ppm": _f("Portable pixmap format", "ppm", "ppm", "image/x-portable-pixmap", Category.IMAGE),
    "pbm": _f("Portable bitmap format", "pbm", "pbm", "image/x-portable-bitmap", Category.IMAGE),
    "pcx": _f("PiCture eXchange", "pcx", "pcx", "image/x-pcx", Category.IMAGE),
    "sgi": _f("Silicon Graphics Image", "sgi", "sgi", "image/x-sgi", Category.IMAGE),
    "xbm": _f("X BitMap", "xbm", "xbm", "image/x-xbitmap", Category.IMAGE),
    "jp2": _f("JPEG 2000", "jp2", "jp2", "image/jp2", Category.IMAGE),
    "j2k": _f("JPEG 2000 Codestream", "j2k", "j2k", "image/jp2", Category.IMAGE),
    "psd": _f("Adobe Photoshop Document", "psd", "psd", "image/vnd.adobe.photoshop", Category.IMAGE),
    "ps": _f("PostScript", "ps", "ps", "application/postscript", Category.DOCUMENT),
    "eps": _f("Encapsulated PostScript", "eps", "eps", "application/postscript", Category.DOCUMENT),

    # Icons & Cursors
    "ico": _f("Microsoft Windows ICO", "ico", "ico", "image/vnd.microsoft.icon", Category.IMAGE),
    "cur": _f("Microsoft Windows CUR", "cur", "cur", "image/vnd.microsoft.icon", Category.IMAGE),
    "ani": _f("Microsoft Windows ANI", "ani", "ani", "application/x-navi-animation", Category.IMAGE),
    "icns": _f("Apple Icon Image", "icns", "icns", "image/icns", Category.IMAGE),

    # Editor / Game Textures
    "piskel": _f("Piskel Sprite Save File", "piskel", "piskel", "image/png+json", Category.IMAGE),
    "rpgmvp": _f("RPG Maker MV PNG (RPGMVP)", "rpgmvp", "rpgmvp", "application/x-rpgmvp", Category.IMAGE),

    # Vector
    "svg": _f("Scalable Vector Graphics", "svg", "svg", "image/svg+xml", (Category.IMAGE, Category.VECTOR, Category.DOCUMENT)),
    "vectordrawable": _f("Android Vector Drawable", "vectordrawable", "vectordrawable", "application/xml", (Category.IMAGE, Category.VECTOR)),

    # Video
    "mp4": _f("MPEG-4 Part 14", "mp4", "mp4", "video/mp4", Category.VIDEO),
    "mov": _f("QuickTime Movie", "mov", "mov", "video/quicktime", Category.VIDEO),
    "webm": _f("WebM", "webm", "webm", "video/webm", Category.VIDEO),
    "mkv": _f("Matroska Video", "matroska", "mkv", "video/x-matroska", Category.VIDEO),
    "avi": _f("Audio Video Interleave", "avi", "avi", "video/x-msvideo", Category.VIDEO),
    "m4v": _f("MPEG-4 Video", "m4v", "m4v", "video/x-m4v", Category.VIDEO),
    "flv": _f("Flash Video", "flv", "flv", "video/x-flv", Category.VIDEO),
    "ts": _f("MPEG Transport Stream", "mpegts", "ts", "video/mp2t", Category.VIDEO),
    "wmv": _f("Windows Media Video", "wmv", "wmv", "video/x-ms-asf", Category.VIDEO),
    "3gp": _f("3GPP Multimedia", "3gp", "3gp", "video/3gpp", Category.VIDEO),
    "ogv": _f("Ogg Video", "ogv", "ogv", "video/ogg", Category.VIDEO),
    "mpeg": _f("MPEG Video", "mpeg", "mpeg", "video/mpeg", Category.VIDEO),
    "mpg": _f("MPEG Video", "mpeg", "mpg", "video/mpeg", Category.VIDEO),

    # Audio
    "mp3": _f("MP3 Audio", "mp3", "mp3", "audio/mpeg", Category.AUDIO),
    "wav": _f("Waveform Audio File Format", "wav", "wav", "audio/wav", Category.AUDIO),
    "ogg": _f("Ogg Audio", "ogg", "ogg", "audio/ogg", Category.AUDIO),
    "oga": _f("Ogg Audio", "ogg", "oga", "audio/ogg", Category.AUDIO),
    "opus": _f("Opus Audio", "opus", "opus", "audio/opus", Category.AUDIO),
    "m4a": _f("MPEG-4 Audio", "m4a", "m4a", "audio/mp4", Category.AUDIO),
    "aac": _f("Advanced Audio Coding", "aac", "aac", "audio/aac", Category.AUDIO),
    "flac": _f("Free Lossless Audio Codec", "flac", "flac", "audio/flac", Category.AUDIO),
    "wma": _f("Windows Media Audio", "wma", "wma", "audio/x-ms-wma", Category.AUDIO),
    "aiff": _f("Audio Interchange File Format", "aiff", "aiff", "audio/aiff", Category.AUDIO),
    "u8": _f("PCM unsigned 8-bit", "u8", "u8", "audio/u8", Category.AUDIO),
    "s8": _f("PCM signed 8-bit", "s8", "s8", "audio/s8", Category.AUDIO),
    "u16le": _f("PCM unsigned 16-bit LE", "u16le", "u16le", "audio/u16le", Category.AUDIO),
    "s16le": _f("PCM signed 16-bit LE", "s16le", "s16le", "audio/s16le", Category.AUDIO),
    "s16be": _f("PCM signed 16-bit BE", "s16be", "s16be", "audio/s16be", Category.AUDIO),
    "s24le": _f("PCM signed 24-bit LE", "s24le", "s24le", "audio/s24le", Category.AUDIO),
    "s32le": _f("PCM signed 32-bit LE", "s32le", "s32le", "audio/s32le", Category.AUDIO),
    "f32le": _f("PCM 32-bit float LE", "f32le", "f32le", "audio/f32le", Category.AUDIO),
    "f64le": _f("PCM 64-bit float LE", "f64le", "f64le", "audio/f64le", Category.AUDIO),

    # Text & Encodings
    "txt": _f("Plain Text", "text", "txt", "text/plain", Category.TEXT),
    "utf16le": _f("Plain Text (UTF-16 LE)", "UTF-16 LE", "utf16le", "text/plain; charset=UTF-16LE", Category.TEXT),
    "utf16be": _f("Plain Text (UTF-16 BE)", "UTF-16 BE", "utf16be", "text/plain; charset=UTF-16BE", Category.TEXT),
    "utf32le": _f("Plain Text (UTF-32 LE)", "UTF-32 LE", "utf32le", "text/plain; charset=UTF-32LE", Category.TEXT),
    "utf32be": _f("Plain Text (UTF-32 BE)", "UTF-32 BE", "utf32be", "text/plain; charset=UTF-32BE", Category.TEXT),
    "md": _f("Markdown", "markdown", "md", "text/markdown", Category.DOCUMENT),
    "html": _f("HyperText Markup Language", "html", "html", "text/html", Category.DOCUMENT),
    "b64": _f("Base64 Encoded", "b64", "b64", "text/plain", Category.TEXT),
    "hex": _f("Hexadecimal Dump", "hex", "hex", "text/plain", Category.TEXT),

    # Data & Config
    "json": _f("JavaScript Object Notation", "json", "json", "application/json", Category.DATA),
    "jsonl": _f("JSON Lines", "jsonl", "jsonl", "application/jsonl", Category.DATA),
    "json5": _f("JSON5", "json5", "json5", "application/json5", Category.DATA),
    "jsonc": _f("JSON with Comments", "jsonc", "jsonc", "application/jsonc", Category.DATA),
    "bson": _f("Binary JSON", "bson", "bson", "application/bson", Category.DATA),
    "toon": _f("Token-Oriented Object Notation", "toon", "toon", "text/toon", Category.DATA),
    "xml": _f("Extensible Markup Language", "xml", "xml", "application/xml", Category.DATA),
    "yml": _f("YAML Ain't Markup Language", "yaml", "yml", "application/yaml", Category.DATA),
    "toml": _f("Tom's Obvious, Minimal Language", "toml", "toml", "application/toml", Category.DATA),
    "ini": _f("Initialization File", "ini", "ini", "text/plain", Category.DATA),
    "csv": _f("Comma Separated Values", "csv", "csv", "text/csv", Category.DATA),
    "tsv": _f("Tab Separated Values", "tsv", "tsv", "text/tab-separated-values", Category.DATA),
    "har": _f("HTTP Archive", "har", "har", "application/json", Category.ARCHIVE),
    "nbt": _f("Minecraft Named Binary Tag", "nbt", "nbt", "application/x-nbt", Category.DATA),

    # Database
    "sqlite": _f("SQLite Database", "sqlite3", "sqlite", "application/vnd.sqlite3", Category.DATABASE),

    # Documents
    "pdf": _f("Portable Document Format", "pdf", "pdf", "application/pdf", Category.DOCUMENT),

    # Code & Executables
    "py": _f("Python Script", "py", "py", "text/x-python", Category.CODE),
    "js": _f("JavaScript Source", "js", "js", "text/javascript", Category.CODE),
    "c": _f("C Source", "c", "c", "text/x-c", Category.CODE),
    "cpp": _f("C++ Source", "cpp", "cpp", "text/x-c++src", Category.CODE),
    "go": _f("Go Source", "go", "go", "text/x-go", Category.CODE),
    "bat": _f("Windows Batch Script", "bat", "bat", "application/x-bat", Category.CODE),
    "sh": _f("POSIX Shell Script", "sh", "sh", "application/x-sh", Category.CODE),
    "cs": _f("C# Source", "csharp", "cs", "text/x-csharp", Category.CODE),
    "rs": _f("Rust Source", "rs", "rs", "text/rust", Category.CODE),
    "css": _f("Cascading Style Sheets", "css", "css", "text/css", Category.CODE),
    "exe": _f("Windows Executable", "exe", "exe", "application/vnd.microsoft.portable-executable", Category.CODE),

    # Archives & Comics & Game WADs
    "zip": _f("ZIP Archive", "zip", "zip", "application/zip", Category.ARCHIVE),
    "tar": _f("Tape Archive", "tar", "tar", "application/x-tar", Category.ARCHIVE),
    "tgz": _f("Gzipped Tar Archive", "tar.gz", "tgz", "application/gzip", Category.ARCHIVE),
    "cbz": _f("Comic Book ZIP", "cbz", "cbz", "application/vnd.comicbook+zip", (Category.ARCHIVE, Category.DOCUMENT)),
    "cbt": _f("Comic Book TAR", "cbt", "cbt", "application/x-cbt", (Category.ARCHIVE, Category.DOCUMENT)),
    "wad": _f("DOOM WAD Archive", "wad", "wad", "application/x-doom", Category.ARCHIVE),

    # Raw Fallback
    "bin": _f("Raw Binary", "bin", "bin", "application/octet-stream", Category.DATA),
    "dat": _f("Raw Data", "dat", "dat", "application/octet-stream", Category.DATA),
}

FORMAT_ALIASES: dict[str, str] = {
    "jpeg": "jpg",
    "tif": "tiff",
    "yaml": "yml",
    "tar.gz": "tgz",
    "htm": "html",
    "text": "txt",
    "markdown": "md",
    "aif": "aiff",
    "sqlite3": "sqlite",
    "db": "sqlite",
    "cgbi-png": "cgbi",
    "jpf": "jp2",
    "jpx": "jp2",
    "csharp": "cs",
    "rust": "rs",
    "python": "py",
    "javascript": "js",
    "batch": "bat",
    "log": "txt",
}


def normalize_format(raw: str) -> str:
    fmt = raw.strip().lower().lstrip(".")
    return FORMAT_ALIASES.get(fmt, fmt)

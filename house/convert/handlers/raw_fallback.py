import io
import math
import tarfile
import zipfile
import numpy as np
from PIL import Image

from house.config import SAMPLE_RATE
from house.convert.formats import FORMATS
from house.convert.graph import ConvertContext, TraversionGraph
from house.core.ffmpeg import temp_workspace, write_wav


def pack_archive(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    inner_name = f"{ctx.stem}.{src}" if ctx.stem else f"file.{src}"
    buf = io.BytesIO()
    if dst == "zip":
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(inner_name, data)
        return buf.getvalue()
    mode = "w:gz" if dst == "tgz" else "w"
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        info = tarfile.TarInfo(name=inner_name)
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def pass_raw(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    return data


def bytes_to_wav(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    max_bytes = SAMPLE_RATE * 2 * 10
    clipped = data[:max_bytes]
    if len(clipped) % 4:
        clipped += b"\x00" * (4 - len(clipped) % 4)
    if not clipped:
        clipped = b"\x00" * (SAMPLE_RATE * 2)
    pcm = np.frombuffer(clipped, dtype=np.int16).reshape(-1, 2)
    with temp_workspace(b"", ".tmp") as (tmp, _):
        wav_path = tmp / "raw.wav"
        write_wav(wav_path, pcm)
        return wav_path.read_bytes()


def bytes_to_png(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    if not data:
        data = b"\x00\x00\x00"
    n_pixels = max(1, math.ceil(len(data) / 3))
    side = min(512, max(16, math.ceil(math.sqrt(n_pixels))))
    needed = side * side * 3
    padded = data[:needed].ljust(needed, b"\x00")
    arr = np.frombuffer(padded, dtype=np.uint8).reshape(side, side, 3)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def raw_to_txt(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    try:
        decoded = data.decode("utf-8")
        if all(ch.isprintable() or ch in "\r\n\t" for ch in decoded[:2048]):
            return decoded.encode("utf-8")
    except UnicodeDecodeError:
        pass
    preview = data[:8192].hex(" ")
    return f"Binary file ({len(data)} bytes)\n\n{preview}".encode("utf-8")


def register(graph: TraversionGraph) -> None:
    all_fmts = list(FORMATS.keys())
    for fmt in all_fmts:
        for arch in ("zip", "tar", "tgz"):
            if fmt != arch:
                graph.add_pair(fmt, arch, "packArchive", pack_archive, lossless=True, extra_cost=3.0)
        for raw in ("bin", "dat"):
            if fmt != raw:
                graph.add_pair(fmt, raw, "anyToRaw", pass_raw, lossless=True, extra_cost=4.0)

        raw_extra = 3.0 if fmt in ("bin", "dat") else 10.0
        if fmt != "txt":
            graph.add_pair(fmt, "txt", "rawToTxt", raw_to_txt, lossless=False, extra_cost=raw_extra)
        if fmt != "png":
            graph.add_pair(fmt, "png", "rawToPng", bytes_to_png, lossless=False, extra_cost=raw_extra)
        if fmt != "wav":
            graph.add_pair(fmt, "wav", "rawToWav", bytes_to_wav, lossless=False, extra_cost=raw_extra)

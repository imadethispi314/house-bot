import io
import struct
import tarfile
import zipfile

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph


def _decode_text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def inspect_archive_txt(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    lines: list[str] = []
    if src in ("zip", "cbz"):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                lines.append(f"{info.filename} ({info.file_size} bytes)")
            files = [info for info in zf.infolist() if not info.is_dir()]
            if len(files) == 1 and files[0].file_size <= 256_000:
                lines.append("\n--- contents ---\n")
                lines.append(_decode_text(zf.read(files[0])))
    elif src in ("tar", "tgz", "cbt"):
        mode = "r:gz" if src == "tgz" else "r:*"
        with tarfile.open(fileobj=io.BytesIO(data), mode=mode) as tf:
            members = tf.getmembers()
            for m in members:
                lines.append(f"{m.name} ({m.size} bytes)")
            files = [m for m in members if m.isfile()]
            if len(files) == 1 and files[0].size <= 256_000:
                extracted = tf.extractfile(files[0])
                if extracted:
                    lines.append("\n--- contents ---\n")
                    lines.append(_decode_text(extracted.read()))
    elif src == "wad":
        lumps = _parse_wad(data)
        for name, payload in lumps:
            lines.append(f"{name} ({len(payload)} bytes)")
    return "\n".join(lines).encode("utf-8")


def _parse_wad(data: bytes) -> list[tuple[str, bytes]]:
    if len(data) < 12 or data[:4] not in (b"IWAD", b"PWAD"):
        raise UserError("Not a valid DOOM WAD file.")
    num_lumps, dir_offset = struct.unpack_from("<ii", data, 4)
    lumps: list[tuple[str, bytes]] = []
    for i in range(num_lumps):
        off = dir_offset + i * 16
        lump_off, lump_sz = struct.unpack_from("<ii", data, off)
        name = data[off + 8:off + 16].split(b"\x00", 1)[0].decode("ascii", "replace")
        lumps.append((name or f"lump_{i}", data[lump_off:lump_off + lump_sz] if lump_sz > 0 else b""))
    return lumps


def wad_to_zip(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    lumps = _parse_wad(data)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (name, payload) in enumerate(lumps):
            zf.writestr(f"{idx:03d}_{name}.lmp", payload)
    return buf.getvalue()


def _repack_archive(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    # Direct rename/repack between zip/cbz and tar/tgz/cbt
    if src in ("zip", "cbz") and dst in ("zip", "cbz"):
        return data
    if src in ("tar", "cbt") and dst in ("tar", "cbt"):
        return data

    items: list[tuple[str, bytes]] = []
    if src in ("zip", "cbz"):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if not info.is_dir():
                    items.append((info.filename, zf.read(info)))
    else:
        mode = "r:gz" if src == "tgz" else "r:*"
        with tarfile.open(fileobj=io.BytesIO(data), mode=mode) as tf:
            for m in tf.getmembers():
                if m.isfile():
                    ext = tf.extractfile(m)
                    if ext:
                        items.append((m.name, ext.read()))

    buf = io.BytesIO()
    if dst in ("zip", "cbz"):
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, payload in items:
                zf.writestr(name, payload)
        return buf.getvalue()

    mode = "w:gz" if dst == "tgz" else "w"
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, payload in items:
            ti = tarfile.TarInfo(name=name)
            ti.size = len(payload)
            tf.addfile(ti, io.BytesIO(payload))
    return buf.getvalue()


def image_to_comic(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    buf = io.BytesIO()
    inner_name = f"0.{src}"
    if dst == "cbz":
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(inner_name, data)
    else:
        with tarfile.open(fileobj=buf, mode="w") as tf:
            ti = tarfile.TarInfo(name=inner_name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def register(graph: TraversionGraph) -> None:
    archives = ("zip", "tar", "tgz", "cbz", "cbt")
    for src in archives:
        graph.add_pair(src, "txt", "archive", inspect_archive_txt, lossless=False, extra_cost=1.0)
        for dst in archives:
            if src != dst:
                graph.add_pair(src, dst, "archive", _repack_archive, lossless=True)

    for img in ("png", "jpg", "webp", "bmp", "tiff", "gif"):
        graph.add_pair(img, "cbz", "comicsPacker", image_to_comic, lossless=True)
        graph.add_pair(img, "cbt", "comicsPacker", image_to_comic, lossless=True)

    graph.add_pair("wad", "zip", "wad", wad_to_zip, lossless=True)
    graph.add_pair("wad", "txt", "wad", inspect_archive_txt, lossless=False)

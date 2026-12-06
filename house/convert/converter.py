import difflib
import io
import re
import tarfile
import zipfile
from pathlib import Path

from house.config import DEFAULT_UPLOAD_LIMIT, FFmpegError, UserError
from house.convert import (
    ConvertContext,
    build_graph,
    detect_source_format,
    normalize_format,
    rank_targets,
)

GRAPH = build_graph()
ALL_TARGET_FORMATS: list[str] = GRAPH.target_formats
_ALL_TARGET_SET: set[str] = set(ALL_TARGET_FORMATS)
POPULAR_TARGETS: list[str] = rank_targets(ALL_TARGET_FORMATS)[:25]

_ARCHIVE_FORMATS = {"zip", "tar", "tgz"}


def rank_targets_for(query: str = "", src_fmt: str | None = None) -> list[str]:
    return rank_targets(ALL_TARGET_FORMATS, query=query, src_fmt=src_fmt)


def find_conversion_path(src_fmt: str, dst_fmt: str) -> list[tuple[str, str, str]]:
    edges = GRAPH.find_path(src_fmt, dst_fmt)
    return [(e.src, e.dst, e.handler) for e in edges]


def _try_unwrap_archive(data: bytes, src_fmt: str) -> tuple[str, bytes] | None:
    try:
        if src_fmt == "zip":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                files = [info for info in zf.infolist() if not info.is_dir()]
                if len(files) == 1:
                    return files[0].filename, zf.read(files[0])
        else:
            mode = "r:gz" if src_fmt == "tgz" else "r:*"
            with tarfile.open(fileobj=io.BytesIO(data), mode=mode) as tf:
                files = [m for m in tf.getmembers() if m.isfile()]
                if len(files) == 1:
                    extracted = tf.extractfile(files[0])
                    if extracted:
                        return files[0].name, extracted.read()
    except (zipfile.BadZipFile, tarfile.TarError, OSError):
        return None
    return None


def convert_file(
    data: bytes,
    filename: str,
    target: str,
    content_type: str | None = None,
    size_limit: int = DEFAULT_UPLOAD_LIMIT,
) -> tuple[io.BytesIO, str, list[str]]:
    dst_fmt = normalize_format(target)
    if dst_fmt not in _ALL_TARGET_SET:
        close = difflib.get_close_matches(dst_fmt, ALL_TARGET_FORMATS, n=5)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise UserError(f"I don't know the `.{dst_fmt}` format.{hint}")

    src_fmt = detect_source_format(filename, content_type, data)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(filename).stem).strip("_") or "converted"
    out_ext = "tar.gz" if dst_fmt == "tgz" else dst_fmt
    out_name = f"{stem}.{out_ext}"

    path_nodes = [src_fmt]
    start_data = data

    if src_fmt in _ARCHIVE_FORMATS and dst_fmt not in _ARCHIVE_FORMATS | {"txt"}:
        unwrapped = _try_unwrap_archive(data, src_fmt)
        if unwrapped is not None:
            inner_name, inner_bytes = unwrapped
            inner_fmt = detect_source_format(inner_name, None, inner_bytes)
            src_fmt = inner_fmt
            start_data = inner_bytes
            path_nodes.append(inner_fmt)

    ctx = ConvertContext(filename=filename, size_limit=size_limit, stem=stem)
    dead_ends: set[tuple[str, str, str]] = set()
    last_error: Exception | None = None

    for _attempt in range(4):
        try:
            edges = GRAPH.find_path(src_fmt, dst_fmt, dead_ends=dead_ends)
        except UserError:
            if last_error is not None:
                if isinstance(last_error, UserError):
                    raise last_error
                raise UserError(str(last_error)) from None
            raise

        current_data = start_data
        attempt_nodes = list(path_nodes)
        failed_edge = None

        for edge in edges:
            try:
                current_data = edge.fn(current_data, edge.src, edge.dst, ctx)
                attempt_nodes.append(edge.dst)
            except FFmpegError as exc:
                last_error = UserError(f"Couldn't convert `{edge.src}` to `{edge.dst}`: {str(exc).splitlines()[-1]}")
                failed_edge = edge
                break
            except Exception as exc:
                last_error = exc
                failed_edge = edge
                break

        if failed_edge is None:
            if len(current_data) > size_limit:
                raise UserError("The converted file is too big to upload.")
            return io.BytesIO(current_data), out_name, attempt_nodes

        dead_ends.add((failed_edge.src, failed_edge.dst, failed_edge.handler))

    if isinstance(last_error, UserError):
        raise last_error
    raise UserError(str(last_error) if last_error else f"Couldn't convert `.{src_fmt}` to `.{dst_fmt}`.")

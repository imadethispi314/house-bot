import gzip
import json
import struct
from typing import Any

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph

_TAG_END = 0
_TAG_BYTE = 1
_TAG_SHORT = 2
_TAG_INT = 3
_TAG_LONG = 4
_TAG_FLOAT = 5
_TAG_DOUBLE = 6
_TAG_BYTE_ARRAY = 7
_TAG_STRING = 8
_TAG_LIST = 9
_TAG_COMPOUND = 10
_TAG_INT_ARRAY = 11
_TAG_LONG_ARRAY = 12


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def read_fmt(self, fmt: str) -> Any:
        sz = struct.calcsize(fmt)
        val = struct.unpack_from(fmt, self.data, self.pos)[0]
        self.pos += sz
        return val

    def read_str(self) -> str:
        length = self.read_fmt(">H")
        s = self.data[self.pos:self.pos + length].decode("utf-8", "replace")
        self.pos += length
        return s

    def read_payload(self, tag: int) -> Any:
        if tag == _TAG_BYTE:
            return self.read_fmt(">b")
        if tag == _TAG_SHORT:
            return self.read_fmt(">h")
        if tag == _TAG_INT:
            return self.read_fmt(">i")
        if tag == _TAG_LONG:
            return self.read_fmt(">q")
        if tag == _TAG_FLOAT:
            return self.read_fmt(">f")
        if tag == _TAG_DOUBLE:
            return self.read_fmt(">d")
        if tag == _TAG_BYTE_ARRAY:
            n = self.read_fmt(">i")
            arr = list(struct.unpack_from(f">{n}b", self.data, self.pos))
            self.pos += n
            return arr
        if tag == _TAG_STRING:
            return self.read_str()
        if tag == _TAG_LIST:
            sub_tag = self.read_fmt(">B")
            n = self.read_fmt(">i")
            return [self.read_payload(sub_tag) for _ in range(n)]
        if tag == _TAG_COMPOUND:
            obj: dict[str, Any] = {}
            while True:
                t = self.read_fmt(">B")
                if t == _TAG_END:
                    return obj
                name = self.read_str()
                obj[name] = self.read_payload(t)
        if tag == _TAG_INT_ARRAY:
            n = self.read_fmt(">i")
            arr = list(struct.unpack_from(f">{n}i", self.data, self.pos))
            self.pos += n * 4
            return arr
        if tag == _TAG_LONG_ARRAY:
            n = self.read_fmt(">i")
            arr = list(struct.unpack_from(f">{n}q", self.data, self.pos))
            self.pos += n * 8
            return arr
        raise UserError(f"Unknown NBT tag: {tag}")


def _write_str(out: bytearray, s: str) -> None:
    b = s.encode("utf-8")
    out.extend(struct.pack(">H", len(b)))
    out.extend(b)


def _infer_tag(val: Any) -> int:
    if isinstance(val, bool) or (isinstance(val, int) and -128 <= val <= 127):
        return _TAG_INT if isinstance(val, int) and not isinstance(val, bool) else _TAG_BYTE
    if isinstance(val, int):
        return _TAG_INT if -2147483648 <= val <= 2147483647 else _TAG_LONG
    if isinstance(val, float):
        return _TAG_DOUBLE
    if isinstance(val, str):
        return _TAG_STRING
    if isinstance(val, list):
        return _TAG_LIST
    if isinstance(val, dict):
        return _TAG_COMPOUND
    return _TAG_STRING


def _write_payload(out: bytearray, tag: int, val: Any) -> None:
    if tag == _TAG_BYTE:
        out.extend(struct.pack(">b", int(val)))
    elif tag == _TAG_INT:
        out.extend(struct.pack(">i", int(val)))
    elif tag == _TAG_LONG:
        out.extend(struct.pack(">q", int(val)))
    elif tag == _TAG_DOUBLE:
        out.extend(struct.pack(">d", float(val)))
    elif tag == _TAG_STRING:
        _write_str(out, str(val))
    elif tag == _TAG_LIST:
        if not val:
            out.append(_TAG_END)
            out.extend(struct.pack(">i", 0))
        else:
            elem_tag = _infer_tag(val[0])
            out.append(elem_tag)
            out.extend(struct.pack(">i", len(val)))
            for item in val:
                _write_payload(out, elem_tag, item)
    elif tag == _TAG_COMPOUND:
        for k, v in val.items():
            t = _infer_tag(v)
            out.append(t)
            _write_str(out, str(k))
            _write_payload(out, t, v)
        out.append(_TAG_END)


def nbt_to_json(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    raw = gzip.decompress(data) if data.startswith(b"\x1f\x8b") else data
    try:
        r = _Reader(raw)
        root_tag = r.read_fmt(">B")
        if root_tag != _TAG_COMPOUND:
            raise UserError("Invalid NBT root tag.")
        _ = r.read_str()
        obj = r.read_payload(_TAG_COMPOUND)
    except UserError:
        raise
    except Exception:
        raise UserError("Couldn't parse NBT file.") from None
    return json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")


def json_to_nbt(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    obj = json.loads(data.decode("utf-8-sig"))
    if not isinstance(obj, dict):
        obj = {"data": obj}
    out = bytearray()
    out.append(_TAG_COMPOUND)
    _write_str(out, "")
    _write_payload(out, _TAG_COMPOUND, obj)
    return gzip.compress(bytes(out))


def register(graph: TraversionGraph) -> None:
    graph.add_pair("nbt", "json", "nbt", nbt_to_json, lossless=True)
    graph.add_pair("json", "nbt", "nbt", json_to_nbt, lossless=True)

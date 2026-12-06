import base64
import configparser
import csv
import io
import json
import re
import struct
import tomllib
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph


def _decode_text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _strip_json_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    quote = ""
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                in_str = False
            i += 1
        elif ch in ('"', "'"):
            in_str = True
            quote = ch
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            nl = text.find("\n", i)
            i = n if nl == -1 else nl
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        else:
            out.append(ch)
            i += 1
    cleaned = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def _yaml_scalar(val: str) -> Any:
    s = val.strip()
    if s in ("null", "~", ""):
        return None
    if s == "true":
        return True
    if s == "false":
        return False
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    if s.startswith("[") and s.endswith("]"):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            pass
    return s


def _parse_yaml_simple(text: str) -> Any:
    stripped = text.strip()
    if not stripped:
        return {}
    if stripped.startswith(("{", "[")):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass

    lines = [
        line.rstrip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and line.strip() != "---"
    ]

    def parse_block(idx: int, indent: int) -> tuple[Any, int]:
        if idx >= len(lines):
            return None, idx
        line = lines[idx]
        cur_indent = len(line) - len(line.lstrip())
        if line.lstrip().startswith("- "):
            arr: list[Any] = []
            while idx < len(lines):
                ln = lines[idx]
                ind = len(ln) - len(ln.lstrip())
                if ind < cur_indent or not ln.lstrip().startswith("- "):
                    break
                rest = ln.lstrip()[2:].strip()
                if not rest:
                    val, idx = parse_block(idx + 1, ind + 2)
                    arr.append(val)
                elif ":" in rest and not rest.startswith(('"', "'", "{", "[")):
                    # inline dict item in list
                    k, _, v = rest.partition(":")
                    item: dict[str, Any] = {k.strip(): _yaml_scalar(v) if v.strip() else None}
                    idx += 1
                    while idx < len(lines):
                        nln = lines[idx]
                        nind = len(nln) - len(nln.lstrip())
                        if nind <= ind:
                            break
                        nk, _, nv = nln.strip().partition(":")
                        if nv.strip():
                            item[nk.strip()] = _yaml_scalar(nv)
                            idx += 1
                        else:
                            sub, idx = parse_block(idx + 1, nind + 2)
                            item[nk.strip()] = sub
                    arr.append(item)
                else:
                    arr.append(_yaml_scalar(rest))
                    idx += 1
            return arr, idx

        obj: dict[str, Any] = {}
        while idx < len(lines):
            ln = lines[idx]
            ind = len(ln) - len(ln.lstrip())
            if ind < indent:
                break
            stripped_ln = ln.strip()
            if ":" not in stripped_ln:
                idx += 1
                continue
            k, _, v = stripped_ln.partition(":")
            k = k.strip().strip('"').strip("'")
            if v.strip():
                obj[k] = _yaml_scalar(v)
                idx += 1
            else:
                val, idx = parse_block(idx + 1, ind + 2)
                obj[k] = val
        return obj, idx

    result, _ = parse_block(0, 0)
    return result


def _dump_yaml(obj: Any, indent: int = 0) -> str:
    pad = "  " * indent
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, (int, float)):
        return str(obj)
    if isinstance(obj, str):
        if any(c in obj for c in ":\n#{}[]") or obj.strip() != obj or obj == "":
            return json.dumps(obj, ensure_ascii=False)
        return obj
    if isinstance(obj, list):
        if not obj:
            return "[]"
        lines = []
        for item in obj:
            if isinstance(item, (dict, list)) and item:
                sub = _dump_yaml(item, indent + 1)
                first, *rest = sub.splitlines()
                lines.append(f"{pad}- {first.lstrip()}")
                lines.extend(rest)
            else:
                lines.append(f"{pad}- {_dump_yaml(item, indent + 1)}")
        return "\n".join(lines)
    if isinstance(obj, dict):
        if not obj:
            return "{}"
        lines = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:")
                lines.append(_dump_yaml(v, indent + 1))
            else:
                lines.append(f"{pad}{k}: {_dump_yaml(v, indent + 1)}")
        return "\n".join(lines)
    return json.dumps(obj, ensure_ascii=False)


def _dump_toml(obj: Any) -> str:
    if not isinstance(obj, dict):
        obj = {"value": obj}

    def fmt_val(v: Any) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return str(v)
        if isinstance(v, str):
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, list):
            return "[" + ", ".join(fmt_val(x) for x in v) + "]"
        if isinstance(v, dict):
            return "{ " + ", ".join(f"{k} = {fmt_val(val)}" for k, val in v.items()) + " }"
        return '""'

    lines: list[str] = []
    tables: list[tuple[str, dict]] = []
    for k, v in obj.items():
        if isinstance(v, dict):
            tables.append((k, v))
        else:
            lines.append(f"{k} = {fmt_val(v)}")
    for name, tbl in tables:
        lines.append(f"\n[{name}]")
        for k, v in tbl.items():
            lines.append(f"{k} = {fmt_val(v)}")
    return "\n".join(lines).strip() + "\n"


def _parse_ini(text: str) -> dict[str, Any]:
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read_string(text)
    except configparser.MissingSectionHeaderError:
        cp.read_string("[DEFAULT]\n" + text)
    out: dict[str, Any] = {}
    if cp.defaults():
        out.update(cp.defaults())
    for sec in cp.sections():
        out[sec] = dict(cp.items(sec, raw=True))
    return out


def _dump_ini(obj: Any) -> str:
    if not isinstance(obj, dict):
        obj = {"DEFAULT": {"value": obj}}
    lines: list[str] = []
    for k, v in obj.items():
        if isinstance(v, dict):
            lines.append(f"[{k}]")
            for sk, sv in v.items():
                lines.append(f"{sk} = {sv}")
            lines.append("")
        else:
            lines.append(f"{k} = {v}")
    return "\n".join(lines).strip() + "\n"


def _elem_to_obj(elem: ET.Element) -> Any:
    children = list(elem)
    if not children and not elem.attrib:
        return elem.text or ""
    res: dict[str, Any] = {}
    if elem.attrib:
        res["@attributes"] = dict(elem.attrib)
    for child in children:
        val = _elem_to_obj(child)
        if child.tag in res:
            if not isinstance(res[child.tag], list):
                res[child.tag] = [res[child.tag]]
            res[child.tag].append(val)
        else:
            res[child.tag] = val
    if elem.text and elem.text.strip():
        res["#text"] = elem.text.strip()
    return res


def _obj_to_xml(tag: str, val: Any) -> str:
    safe_tag = re.sub(r"[^A-Za-z0-9_.-]", "_", str(tag))
    if not re.match(r"^[A-Za-z_]", safe_tag):
        safe_tag = f"item_{safe_tag}"
    if isinstance(val, dict):
        inner = "".join(_obj_to_xml(k, v) for k, v in val.items())
        return f"<{safe_tag}>{inner}</{safe_tag}>"
    if isinstance(val, list):
        return "".join(_obj_to_xml(safe_tag, item) for item in val)
    escaped = (
        str(val if val is not None else "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f"<{safe_tag}>{escaped}</{safe_tag}>"


_ARRAY_ROOT_KEY = "$convertArrayRoot"


def _encode_bson_doc(doc: dict[str, Any]) -> bytes:
    body = bytearray()
    for k, v in doc.items():
        key_b = str(k).encode("utf-8") + b"\x00"
        if v is None:
            body.append(0x0A)
            body.extend(key_b)
        elif isinstance(v, bool):
            body.append(0x08)
            body.extend(key_b)
            body.append(1 if v else 0)
        elif isinstance(v, int):
            if -2147483648 <= v <= 2147483647:
                body.append(0x10)
                body.extend(key_b)
                body.extend(struct.pack("<i", v))
            else:
                body.append(0x12)
                body.extend(key_b)
                body.extend(struct.pack("<q", v))
        elif isinstance(v, float):
            body.append(0x01)
            body.extend(key_b)
            body.extend(struct.pack("<d", v))
        elif isinstance(v, str):
            sb = v.encode("utf-8") + b"\x00"
            body.append(0x02)
            body.extend(key_b)
            body.extend(struct.pack("<i", len(sb)))
            body.extend(sb)
        elif isinstance(v, dict):
            body.append(0x03)
            body.extend(key_b)
            body.extend(_encode_bson_doc(v))
        elif isinstance(v, list):
            body.append(0x04)
            body.extend(key_b)
            body.extend(_encode_bson_doc({str(i): item for i, item in enumerate(v)}))
        else:
            sb = str(v).encode("utf-8") + b"\x00"
            body.append(0x02)
            body.extend(key_b)
            body.extend(struct.pack("<i", len(sb)))
            body.extend(sb)
    total = 4 + len(body) + 1
    return struct.pack("<i", total) + bytes(body) + b"\x00"


def _decode_bson_doc(data: bytes, offset: int = 0) -> tuple[dict[str, Any], int]:
    size = struct.unpack_from("<i", data, offset)[0]
    end = offset + size - 1
    pos = offset + 4
    out: dict[str, Any] = {}
    while pos < end:
        etype = data[pos]
        pos += 1
        if etype == 0:
            break
        nul = data.index(0, pos)
        key = data[pos:nul].decode("utf-8", "replace")
        pos = nul + 1
        if etype == 0x01:
            out[key] = struct.unpack_from("<d", data, pos)[0]
            pos += 8
        elif etype == 0x02:
            slen = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            out[key] = data[pos:pos + slen - 1].decode("utf-8", "replace")
            pos += slen
        elif etype == 0x03:
            sub, pos = _decode_bson_doc(data, pos)
            out[key] = sub
        elif etype == 0x04:
            sub, pos = _decode_bson_doc(data, pos)
            out[key] = [sub[k] for k in sorted(sub.keys(), key=lambda x: int(x) if x.isdigit() else 0)]
        elif etype == 0x05:
            blen = struct.unpack_from("<i", data, pos)[0]
            pos += 5
            out[key] = base64.b64encode(data[pos:pos + blen]).decode("ascii")
            pos += blen
        elif etype == 0x07:
            out[key] = data[pos:pos + 12].hex()
            pos += 12
        elif etype == 0x08:
            out[key] = bool(data[pos])
            pos += 1
        elif etype == 0x09:
            out[key] = struct.unpack_from("<q", data, pos)[0]
            pos += 8
        elif etype == 0x0A:
            out[key] = None
        elif etype == 0x10:
            out[key] = struct.unpack_from("<i", data, pos)[0]
            pos += 4
        elif etype == 0x12:
            out[key] = struct.unpack_from("<q", data, pos)[0]
            pos += 8
        else:
            raise UserError(f"Unsupported BSON type: 0x{etype:02x}")
    return out, offset + size


def _encode_toon(obj: Any, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        keys = list(dict.fromkeys(k for row in obj for k in row.keys()))
        header = f"{pad}[{len(obj)}]{{{','.join(keys)}}}:"
        rows = [
            f"{pad}  " + ",".join(json.dumps(r.get(k)) if isinstance(r.get(k), str) and "," in str(r.get(k)) else str(r.get(k, "")) for k in keys)
            for r in obj
        ]
        return "\n".join([header, *rows])
    if isinstance(obj, dict):
        lines = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                lines.append(f"{pad}{k}:")
                lines.append(_encode_toon(v, indent + 1))
            else:
                lines.append(f"{pad}{k}: {v}")
        return "\n".join(lines)
    return f"{pad}{obj}"


def _parse_data(data: bytes, fmt: str) -> Any:
    if fmt == "bson":
        doc, _ = _decode_bson_doc(data, 0)
        if list(doc.keys()) == [_ARRAY_ROOT_KEY] and isinstance(doc[_ARRAY_ROOT_KEY], list):
            return doc[_ARRAY_ROOT_KEY]
        return doc

    text = _decode_text(data).strip()
    if fmt == "json":
        return json.loads(text)
    if fmt in ("json5", "jsonc"):
        return json.loads(_strip_json_comments(text))
    if fmt == "jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if fmt == "yml":
        return _parse_yaml_simple(text)
    if fmt == "toml":
        return tomllib.loads(text)
    if fmt == "ini":
        return _parse_ini(text)
    if fmt in ("csv", "tsv"):
        delim = "\t" if fmt == "tsv" else ","
        return list(csv.DictReader(io.StringIO(text), delimiter=delim))
    if fmt == "xml":
        root = ET.fromstring(text)
        return {root.tag: _elem_to_obj(root)}
    if fmt == "toon":
        return _parse_yaml_simple(text)
    raise UserError(f"Unsupported structured data input: {fmt}")


def _dump_data(obj: Any, fmt: str) -> bytes:
    if fmt == "bson":
        doc = obj if isinstance(obj, dict) else {_ARRAY_ROOT_KEY: obj}
        return _encode_bson_doc(doc)
    if fmt in ("json", "json5", "jsonc"):
        return json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
    if fmt == "jsonl":
        rows = obj if isinstance(obj, list) else [obj]
        return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8")
    if fmt == "yml":
        return (_dump_yaml(obj) + "\n").encode("utf-8")
    if fmt == "toml":
        return _dump_toml(obj).encode("utf-8")
    if fmt == "ini":
        return _dump_ini(obj).encode("utf-8")
    if fmt in ("csv", "tsv"):
        delim = "\t" if fmt == "tsv" else ","
        rows = obj if isinstance(obj, list) else ([obj] if isinstance(obj, dict) else [{"value": obj}])
        if not rows or not isinstance(rows[0], dict):
            rows = [{"value": r} for r in rows]
        keys = list(dict.fromkeys(k for r in rows if isinstance(r, dict) for k in r.keys()))
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=keys, delimiter=delim)
        writer.writeheader()
        for r in rows:
            if isinstance(r, dict):
                writer.writerow(r)
        return buf.getvalue().encode("utf-8")
    if fmt == "xml":
        return f'<?xml version="1.0" encoding="UTF-8"?>\n{_obj_to_xml("root", obj)}\n'.encode("utf-8")
    if fmt == "toon":
        return (_encode_toon(obj) + "\n").encode("utf-8")
    raise UserError(f"Unsupported structured data output: {fmt}")


def convert_structured(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    try:
        obj = _parse_data(data, src)
        return _dump_data(obj, dst)
    except UserError:
        raise
    except Exception as exc:
        raise UserError(f"Couldn't parse `{src}` to `{dst}`: {exc}") from None


def convert_har_to_zip(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    try:
        har = json.loads(_decode_text(data))
        entries = har.get("log", {}).get("entries", [])
    except Exception:
        raise UserError("Invalid .har file.") from None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        used: set[str] = set()
        for idx, entry in enumerate(entries):
            req_url = entry.get("request", {}).get("url")
            content = entry.get("response", {}).get("content", {})
            text = content.get("text")
            if not req_url or not text:
                continue
            parsed = urllib.parse.urlparse(req_url)
            path_name = (parsed.netloc + parsed.path).lstrip("/") or f"entry_{idx}"
            if path_name.endswith("/"):
                path_name += "index.html"
            if path_name in used:
                path_name = f"{idx}_{path_name}"
            used.add(path_name)
            payload = base64.b64decode(text) if content.get("encoding") == "base64" else text.encode("utf-8")
            if payload:
                zf.writestr(path_name, payload)
    return buf.getvalue()


def register(graph: TraversionGraph) -> None:
    structured = ("json", "json5", "jsonc", "jsonl", "yml", "toml", "ini", "csv", "tsv", "xml", "bson", "toon")
    lossless_fmts = {"json", "jsonl", "bson", "toon"}
    for src in structured:
        for dst in structured:
            if src != dst:
                graph.add_pair(src, dst, "configData", convert_structured, lossless=(src in lossless_fmts and dst in lossless_fmts))
    graph.add_pair("har", "zip", "har", convert_har_to_zip, lossless=False)

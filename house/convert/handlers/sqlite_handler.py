import csv
import io
import json
import sqlite3
import tempfile
from pathlib import Path

from house.config import UserError
from house.convert.graph import ConvertContext, TraversionGraph


def sqlite_to_csv(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "in.sqlite"
        db_path.write_bytes(data)
        conn = sqlite3.connect(db_path)
        try:
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            ]
            if not tables:
                raise UserError("That SQLite database has no tables.")
            buf = io.StringIO()
            writer = csv.writer(buf)
            cur = conn.execute(f'SELECT * FROM "{tables[0]}"')
            writer.writerow([d[0] for d in cur.description])
            writer.writerows(cur.fetchall())
            return buf.getvalue().encode("utf-8")
        finally:
            conn.close()


def sqlite_to_json(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "in.sqlite"
        db_path.write_bytes(data)
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            ]
            out = {}
            for tbl in tables:
                rows = conn.execute(f'SELECT * FROM "{tbl}"').fetchall()
                out[tbl] = [dict(r) for r in rows]
            return json.dumps(out, indent=2, ensure_ascii=False, default=str).encode("utf-8")
        finally:
            conn.close()


def csv_to_sqlite(data: bytes, src: str, dst: str, ctx: ConvertContext) -> bytes:
    text = data.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or not rows[0]:
        raise UserError("CSV has no header row.")
    header = [h or f"col_{i}" for i, h in enumerate(rows[0])]
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "out.sqlite"
        conn = sqlite3.connect(db_path)
        try:
            cols_sql = ", ".join(f'"{c}" TEXT' for c in header)
            tbl = ctx.stem or "table1"
            conn.execute(f'CREATE TABLE "{tbl}" ({cols_sql})')
            placeholders = ", ".join("?" for _ in header)
            for row in rows[1:]:
                padded = (row + [""] * len(header))[: len(header)]
                conn.execute(f'INSERT INTO "{tbl}" VALUES ({placeholders})', padded)
            conn.commit()
        finally:
            conn.close()
        return db_path.read_bytes()


def register(graph: TraversionGraph) -> None:
    graph.add_pair("sqlite", "csv", "sqlite", sqlite_to_csv, lossless=False)
    graph.add_pair("sqlite", "json", "sqlite", sqlite_to_json, lossless=False)
    graph.add_pair("csv", "sqlite", "sqlite", csv_to_sqlite, lossless=True)

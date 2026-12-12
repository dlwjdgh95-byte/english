"""SQLite 연결과 마이그레이션(PRAGMA user_version)."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path


def migrations() -> list[tuple[int, str]]:
    files = resources.files("smalltalk").joinpath("migrations")
    out = []
    for f in files.iterdir():
        if f.name.endswith(".sql"):
            out.append((int(f.name.split("_")[0]), f.read_text(encoding="utf-8")))
    return sorted(out)


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for version, sql in migrations():
        if version > current:
            with conn:
                conn.executescript(sql)
                conn.execute(f"PRAGMA user_version = {version}")

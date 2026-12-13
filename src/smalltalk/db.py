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
    """user_version 보다 높은 마이그레이션을 차례로 적용한다.

    파일 하나와 user_version 갱신을 한 트랜잭션으로 묶는다. ALTER TABLE 이 든 파일이 중간에
    실패해도 반쯤 적용된 상태가 남지 않아서 다시 실행할 수 있다.
    """
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for version, sql in migrations():
        if version > current:
            conn.commit()
            try:
                conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

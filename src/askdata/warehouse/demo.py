"""Reproduce v1 fixtures from the same fixed seed and local calendar cutoff."""

import math
import sqlite3
import uuid
from datetime import date, timedelta, datetime, timezone
from contextlib import closing
from pathlib import Path
from ..semantic.catalog import VALUES


def seed(path: Path, end: date | None = None):
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    end = end or datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)
    state = 20250628

    def rand():
        nonlocal state
        state = (state * 1664525 + 1013904223) % 2**32
        return state / 2**32

    def rows():
        for i in range(450):
            day = (end - timedelta(days=449 - i)).isoformat()
            for _ in range(int(60 + i / 8 + 12 * math.sin(i * 0.33) + rand() * 30)):
                cents = 1000 + int(rand() * 45000)
                yield (
                    "demo",
                    day,
                    int(rand() * 1800),
                    VALUES["region"][int(rand() ** 1.4 * 7)],
                    VALUES["channel"][int(rand() * 5)],
                    VALUES["category"][int(rand() * 6)],
                    cents,
                    cents if rand() < 0.07 else 0,
                )
            yield ("other", day, 9999, "华东", "京东", "数码", 999999999, 0)

    try:
        with closing(sqlite3.connect(tmp)) as db, db:
            db.execute(
                """CREATE TABLE orders(id INTEGER PRIMARY KEY,tenant TEXT NOT NULL,paid_day TEXT NOT NULL,
            buyer_id INTEGER NOT NULL,region TEXT NOT NULL,channel TEXT NOT NULL,category TEXT NOT NULL,
            paid_cents INTEGER NOT NULL,refund_cents INTEGER NOT NULL) STRICT"""
            )
            db.executemany("INSERT INTO orders VALUES(NULL,?,?,?,?,?,?,?,?)", rows())
            db.execute("CREATE INDEX by_store_date ON orders(tenant,paid_day)")
        path.hardlink_to(tmp)
    finally:
        tmp.unlink(missing_ok=True)

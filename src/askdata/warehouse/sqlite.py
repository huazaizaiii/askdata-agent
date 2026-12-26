import sqlite3
import time
from contextlib import contextmanager, closing
from pathlib import Path
from ..harness.contracts import Rejected


class Warehouse:
    def __init__(self, path: Path, tenant: str):
        self.path = path
        self.tenant = tenant
        with self.snapshot() as db:
            self.coverage = dict(
                db.execute(
                    "SELECT min(paid_day) AS start,max(paid_day) AS end FROM orders WHERE tenant=?",
                    (tenant,),
                ).fetchone()
            )
        if not self.coverage["start"]:
            raise RuntimeError("当前租户没有可用数据。")

    @contextmanager
    def snapshot(self):
        with closing(
            sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            deadline = time.monotonic() + 2
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            try:
                yield db
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode in (sqlite3.SQLITE_INTERRUPT, sqlite3.SQLITE_BUSY):
                    raise Rejected("数据库超时，请缩小查询范围。") from exc
                raise

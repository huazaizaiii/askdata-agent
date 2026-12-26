from contextlib import closing
import sqlite3
import pytest
from askdata.warehouse.sqlite import Warehouse


@pytest.fixture
def store_factory(tmp_path):
    def build(before=10000, after=5000, second=10000):
        path = tmp_path / f"{before}-{after}-{second}.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE orders(tenant,paid_day,buyer_id,region,channel,category,paid_cents,refund_cents)"
            )
            db.executemany(
                "INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)",
                [
                    ("demo", "2026-02-01", 1, "华东", "京东", "运动", before, 0),
                    ("demo", "2026-02-01", 2, "华南", "抖音", "美妆", 10000, 0),
                    ("demo", "2026-02-02", 1, "华东", "京东", "运动", after, 1000),
                    ("demo", "2026-02-02", 1, "华南", "抖音", "美妆", second, 0),
                    ("other", "2026-02-02", 3, "华东", "京东", "运动", 888800, 0),
                ],
            )
        return Warehouse(path, "demo")

    return build


@pytest.fixture
def store(store_factory):
    return store_factory()


@pytest.fixture
def args():
    return dict(
        metric="revenue",
        group="total",
        region=None,
        channel=None,
        category=None,
        top=None,
        start="2026-02-02",
        end="2026-02-02",
        compare=True,
    )

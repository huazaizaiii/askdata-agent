import sqlite3
import pytest
from pydantic import ValidationError
from askdata.harness.contracts import Rejected
from askdata.semantic.catalog import Plan
from askdata.workflows.query import query
from askdata.workflows.contribution import contribution
from askdata.warehouse.demo import seed
from askdata.warehouse.sqlite import Warehouse
from datetime import date


def test_ratios_recomputed(store, args):
    for metric, expected in [
        ("revenue", 150),
        ("orders", 2),
        ("buyers", 1),
        ("aov", 150),
        ("refundRate", 6.67),
    ]:
        r = query(store, Plan(**{**args, "metric": metric, "group": "region", "top": 1}))
        assert r["summary"]["total"] == expected
        assert len(r["rows"]) == 1
        assert len(r["statements"]) == 3


def test_bound_values_and_isolation(store, args):
    r = query(store, Plan(**{**args, "region": "华东"}))
    assert r["summary"]["total"] == 50
    assert r["summary"]["delta"] == -50
    for stmt in r["statements"]:
        assert (
            "华东" not in stmt["sql"] and "华东" in stmt["params"] and stmt["params"][0] == "demo"
        )
    with store.snapshot() as db, pytest.raises(sqlite3.OperationalError):
        db.execute("UPDATE orders SET paid_cents=0")


def test_empty_and_zero(store, args):
    assert query(store, Plan(**{**args, "region": "华北"}))["summary"]["total"] is None
    r = query(store, Plan(**{**args, "metric": "refunds", "region": "华南"}))
    assert r["summary"]["total"] == 0 and r["summary"]["delta"] is None


def test_policy(store, args):
    for override in [
        {"tenant": "other"},
        {"sql": "SELECT 1"},
        {"metric": "unknown"},
        {"channel": "' OR 1=1"},
        {"top": True},
    ]:
        with pytest.raises(ValidationError):
            Plan(**{**args, **override})
    for override in [{"top": 1}, {"start": "2026-02-01"}, {"end": "2026-02-29"}]:
        with pytest.raises(Rejected):
            query(store, Plan(**{**args, **override}))
    with pytest.raises(Rejected):
        contribution(store, query(store, Plan(**{**args, "metric": "buyers"})), "region")


def test_fixture_without_existing_database(tmp_path, args):
    path = tmp_path / "new.sqlite"
    seed(path, date(2026, 12, 23))
    seed(path, date(2027, 1, 1))
    db = Warehouse(path, "demo")
    r = query(db, Plan(**{**args, "start": "2026-12-17", "end": "2026-12-23", "region": "华东"}))
    assert r["summary"]["total"] == 57264.46 and r["summary"]["previous"] == 54994.78

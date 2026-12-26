"""Replay complete offline reports on a fixed snapshot, independent of the local DB."""

import asyncio
from datetime import date

import pytest

from askdata.agents.offline import Offline
from askdata.service import Ask, Service
from askdata.warehouse.demo import seed
from askdata.warehouse.sqlite import Warehouse


@pytest.fixture(scope="module")
def offline(tmp_path_factory):
    path = tmp_path_factory.mktemp("reports") / "demo.sqlite"
    seed(path, end=date(2026, 12, 23))
    return Service(Warehouse(path, "demo"), Offline(), "offline")


@pytest.mark.parametrize(
    "area, total, net, channel, orders",
    [("", 224586.28, -7376.74, "抖音", 181), ("华东", 57264.46, 2269.68, "小程序", 62)],
)
def test_diagnosis_follows_evidence(offline, area, total, net, channel, orders):
    report = asyncio.run(offline.ask(Ask(question=f"分析近7天{area}销售额变化原因")))
    assert report["status"] == "completed"
    assert report["citations"] == ["E1", "E2", "E3"]
    assert report["summary"]["total"] == total
    breakdown = report["evidence"]["E2"]
    assert breakdown["source"] == "E1" and breakdown["dimension"] == "channel"
    assert breakdown["net"] == round(sum(i["change"] for i in breakdown["items"]), 2) == net
    detail = report["evidence"]["E3"]
    assert detail["plan"] == {**report["plan"], "channel": channel, "metric": "orders"}
    assert detail["plan"]["region"] == (area or None)
    assert breakdown["items"][0]["label"] == channel
    assert detail["summary"]["total"] == orders
    assert [s["ref"] for s in report["statements"]] == ["E1", "E1", "E2", "E2", "E3", "E3"]


def test_ranked_rows_and_all_channel_totals(offline):
    report = asyncio.run(offline.ask(Ask(question="近7天华东各渠道销售额前3，环比")))
    assert [row["label"] for row in report["rows"]] == ["小程序", "线下门店", "京东"]
    assert round(sum(row["value"] for row in report["rows"]), 2) == 37763.67
    assert report["summary"]["total"] == 57264.46
    assert report["summary"]["previous"] == 54994.78
    assert report["summary"]["delta"] == 4.13


@pytest.mark.parametrize("word", ["全部", "所有"])
@pytest.mark.parametrize(
    "area, region, delta",
    [("", "华东", 4.13), ("华东", "华东", 4.13), ("全国", None, -3.18)],
)
def test_expand_channels(offline, word, area, region, delta):
    first = asyncio.run(offline.ask(Ask(question="近7天华东各渠道销售额前3，环比")))
    follow = Ask(question=f"那{area}{word}渠道呢", previous=first["plan"])
    report = asyncio.run(offline.ask(follow))
    assert report["plan"] == {**first["plan"], "region": region, "top": None}
    assert len(report["rows"]) == 5
    assert report["summary"]["delta"] == delta


@pytest.mark.parametrize("ranks", ["前3和前5", "前五和TOP3"])
def test_conflicting_ranks_require_clarification(offline, ranks):
    report = asyncio.run(offline.ask(Ask(question=f"近7天华东各渠道销售额{ranks}")))
    assert report["status"] == "clarification"


def test_expand_channel_preserves_category_and_explicit_rank(offline):
    first = asyncio.run(offline.ask(Ask(question="近7天华东京东数码销售额")))
    follow = Ask(question="那所有渠道前三呢", previous=first["plan"])
    report = asyncio.run(offline.ask(follow))
    assert report["plan"] == {
        **first["plan"], "channel": None, "group": "channel", "top": 3
    }

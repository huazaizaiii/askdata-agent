"""Business tools. The host retains full SQL and rows, the model sees bounded observations."""

import asyncio
from typing import Literal
from pydantic import Field
from ..harness.contracts import Args, State, Tool, Rejected, Result
from ..harness.registry import Registry
from ..semantic.catalog import CATALOG, Plan, VALUES, DIMENSIONS
from ..warehouse.sqlite import Warehouse
from ..workflows.query import query
from ..workflows.contribution import contribution


class Empty(Args):
    pass


class Breakdown(Args):
    source: str
    dimension: Literal[*VALUES]


class Finish(Args):
    primary: str
    supporting: list[str] = Field(max_length=5)


class Clarify(Args):
    question: str = Field(min_length=1, max_length=240)


def build_registry(store: Warehouse) -> Registry:
    async def describe(args, state):
        return Result({"catalog": CATALOG, "coverage": store.coverage})

    async def measure(args: Plan, state: State):
        report = await asyncio.to_thread(query, store, args)
        rows = report["rows"]
        report["kind"] = "metric"
        return Result(
            {
                "plan": report["plan"],
                "summary": report["summary"],
                "rows": rows[:10],
                "rowCount": len(rows),
                "truncated": len(rows) > 10,
            },
            report,
        )

    async def split(args: Breakdown, state: State):
        base = state.evidence.get(args.source)
        if not base or base["kind"] != "metric":
            raise Rejected("请引用本轮已成功的指标查询编号。")
        data = await asyncio.to_thread(contribution, store, base, args.dimension)
        return Result(
            {
                "source": args.source,
                "dimension": args.dimension,
                "net": data["net"],
                "items": data["items"],
            },
            {**data, "kind": "contribution", "source": args.source},
        )

    async def finish(args: Finish, state: State):
        refs = [args.primary, *args.supporting]
        if len(set(refs)) != len(refs) or any(r not in state.evidence for r in refs):
            raise Rejected("仅能引用本轮已经产生的不同证据编号。")
        primary = state.evidence[args.primary]
        if primary["kind"] != "metric":
            raise Rejected("请选择指标查询作为主证据。")
        notes = []
        for ref in args.supporting:
            data = state.evidence[ref]
            if data["kind"] == "contribution":
                if data["source"] != args.primary:
                    raise Rejected("贡献分析与主证据范围不匹配。")
                notes.append(f"[{ref}] " + data["text"])
            else:
                p = Plan.model_validate(data["plan"])
                scope = " · ".join(
                    [p.start + " 至 " + p.end, *p.filters().values(), DIMENSIONS[p.group]]
                )
                notes.append(f"[{ref}] {scope}，" + data["summary"]["text"])
        summary = {**primary["summary"], "text": " ".join([primary["summary"]["text"], *notes])}
        return Result(
            {},
            {
                **primary,
                "summary": summary,
                "status": "completed",
                "citations": refs,
                "statements": [
                    dict(**stmt, ref=ref)
                    for ref, data in state.evidence.items()
                    for stmt in data["statements"]
                ],
                "evidence": {
                    ref: {k: v for k, v in state.evidence[ref].items() if k != "statements"}
                    for ref in refs
                },
            },
            True,
        )

    async def clarify(args: Clarify, state: State):
        return Result({}, {"status": "clarification", "question": args.question}, True)

    return Registry(
        [
            Tool(
                "describe_catalog",
                "查询指标口径、可选分组、筛选值和数据日期范围。",
                Empty,
                describe,
                "metadata",
            ),
            Tool(
                "query_metric",
                "按日期和可选条件查询单个指标。返回汇总、至多10条观察行和证据编号，完整行保存在服务端。compare 表示上一个等长区间。",
                Plan,
                measure,
                "aggregate",
            ),
            Tool(
                "contribution",
                "对已有汇总环比证据按一个未筛选维度计算增减额，返回按同方向贡献排序的分组。仅适用于 revenue/orders/refunds。",
                Breakdown,
                split,
                "aggregate",
            ),
            Tool(
                "finish",
                "引用本轮指标证据编号作为 primary，补充证据编号放入 supporting，可为空数组。自动按真实数据生成回答。",
                Finish,
                finish,
                "respond",
                True,
            ),
            Tool(
                "clarify",
                "需要用户补充或无法回答时提出简短的澄清问题，不提供数字结论。",
                Clarify,
                clarify,
                "respond",
                True,
            ),
        ]
    )

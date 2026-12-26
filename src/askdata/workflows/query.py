"""Deterministic workflow beneath the query tool. A single snapshot per invocation."""

from ..semantic.catalog import Plan, METRICS, DIMENSIONS
from ..semantic.compiler import compile_query
from ..warehouse.sqlite import Warehouse


def summarize(p, rows, total, previous):
    name, unit, *_ = METRICS[p.metric]

    def fmt(n):
        return f"{n:,}" if unit in ("单", "人") else f"{n:,.2f}"

    value = total.get("value")
    old = previous.get("value")
    delta = round((value - old) / old * 100, 2) if value is not None and old else None
    if not total:
        text = "没有匹配订单，请调整日期或筛选项。"
    elif value is None:
        text = "分母为零，该指标无定义。"
    else:
        text = f"{name}为 {fmt(value)}{unit}。"
        if p.compare:
            if delta is None:
                text += "上期无有效基数，无法计算环比。"
            elif delta == 0:
                text += "与上期持平。"
            else:
                text += f"较上期{'增长' if delta>0 else '下降'} {abs(delta):g}%。"
        best = max(
            (r for r in rows if r["value"] is not None), key=lambda r: r["value"], default=None
        )
        if p.group != "total" and best:
            text += (
                f"按{DIMENSIONS[p.group]}看，{best['label']}最高，为 {fmt(best['value'])}{unit}。"
            )
    return dict(total=value, samples=total.get("samples", 0), previous=old, delta=delta, text=text)


def query(store: Warehouse, p: Plan):
    p.validate_range(store.coverage)
    statements = []
    with store.snapshot() as db:

        def fetch(**kw):
            stmt = compile_query(p, store.tenant, **kw)
            statements.append(stmt)
            return [dict(row) for row in db.execute(stmt["sql"], stmt["params"])]

        rows = fetch()
        totals = rows if p.group == "total" else fetch(total=True)
        previous = fetch(total=True, prior=True) if p.compare else []
    summary = summarize(p, rows, totals[0] if totals else {}, previous[0] if previous else {})
    return dict(
        plan=p.model_dump(),
        rows=rows,
        summary=summary,
        statements=statements,
        comparison=p.prior() if p.compare else None,
    )

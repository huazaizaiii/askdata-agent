from ..semantic.catalog import Plan, ADDITIVE, DIMENSIONS, METRICS
from ..semantic.compiler import compile_query
from ..harness.contracts import Rejected
from ..warehouse.sqlite import Warehouse


def contribution(store: Warehouse, base: dict, dimension: str):
    source = Plan.model_validate(base["plan"])
    if source.metric not in ADDITIVE or not source.compare or source.group != "total":
        raise Rejected("请先查销售额、订单量或退款金额的整体环比。")
    if dimension in source.filters():
        raise Rejected("请换成未筛选的维度。")
    s = base["summary"]
    if s["total"] is None or s["previous"] is None:
        raise Rejected("某期缺少订单，无法拆解。")
    p = Plan.model_validate({**source.model_dump(), "group": dimension})
    p.validate_range(store.coverage)
    statements = [compile_query(p, store.tenant, prior=prior) for prior in [False, True]]
    with store.snapshot() as db:
        now, old = [
            {r["label"]: r["value"] for r in db.execute(x["sql"], x["params"])} for x in statements
        ]
    net = round(s["total"] - s["previous"], 2)
    items = [
        dict(
            label=k,
            current=now.get(k, 0),
            previous=old.get(k, 0),
            change=round(now.get(k, 0) - old.get(k, 0), 2),
        )
        for k in sorted(now.keys() | old.keys())
    ]
    if not items or round(sum(i["change"] for i in items), 2) != net:
        raise Rejected("明细与总量未对齐，请重新查询。")
    items.sort(key=lambda i: -i["change"] if net >= 0 else i["change"])
    lead = items[0]
    unit = METRICS[p.metric][1]
    text = (
        f"按{DIMENSIONS[dimension]}拆解，{lead['label']}变化 {lead['change']:+,.2f}{unit}，"
        f"整体变化 {net:+,.2f}{unit}。分组变化不能单独证明业务原因。"
    )
    return dict(dimension=dimension, net=net, items=items, text=text, statements=statements)

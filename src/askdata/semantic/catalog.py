from datetime import date, timedelta
from typing import Literal
from ..harness.contracts import Args, Rejected

METRICS = {
    "revenue": (
        "销售额",
        "元",
        "已支付订单的实付金额合计，包含后续退款。",
        "SUM(paid_cents)/100.0",
        ["成交额", "销售金额", "GMV", "营收"],
    ),
    "orders": (
        "订单量",
        "单",
        "每笔支付成功的订单计一次，包含后续退款。",
        "COUNT(*)",
        ["订单数", "单量", "多少单", "几单"],
    ),
    "buyers": (
        "支付人数",
        "人",
        "当前窗口和分组内的去重支付人数。",
        "COUNT(DISTINCT buyer_id)",
        ["购买人数", "买家数", "用户数", "客户数"],
    ),
    "aov": (
        "客单价",
        "元",
        "销售额除以去重支付人数。",
        "ROUND(SUM(paid_cents)/100.0/NULLIF(COUNT(DISTINCT buyer_id),0),2)",
        ["人均消费", "人均支付金额"],
    ),
    "refunds": (
        "退款金额",
        "元",
        "按原订单支付日归属的累计退款金额。",
        "SUM(refund_cents)/100.0",
        ["退款额"],
    ),
    "refundRate": (
        "退款率",
        "%",
        "退款金额除以销售额，按支付日期归属。分母为零时无定义。",
        "ROUND(100.0*SUM(refund_cents)/NULLIF(SUM(paid_cents),0),2)",
        ["退款比例"],
    ),
}
DIMENSIONS = {
    "total": "汇总",
    "day": "日期",
    "month": "月份",
    "region": "地区",
    "channel": "渠道",
    "category": "品类",
}
VALUES = {
    "region": ["华东", "华南", "华北", "华中", "西南", "西北", "东北"],
    "channel": ["天猫", "京东", "抖音", "小程序", "线下门店"],
    "category": ["家居", "数码", "服饰", "美妆", "食品", "运动"],
}
ADDITIVE = {"revenue", "orders", "refunds"}
CATALOG = {
    "version": "retail.v2",
    "metrics": {
        k: dict(name=n, unit=u, definition=d, aliases=[n, *a])
        for k, (n, u, d, _, a) in METRICS.items()
    },
    "dimensions": DIMENSIONS,
    "values": VALUES,
}


class Plan(Args):
    metric: Literal[*METRICS]
    group: Literal[*DIMENSIONS]
    start: str
    end: str
    region: Literal[*VALUES["region"]] | None
    channel: Literal[*VALUES["channel"]] | None
    category: Literal[*VALUES["category"]] | None
    top: int | None
    compare: bool

    def validate_range(self, coverage: dict):
        try:
            start, end = date.fromisoformat(self.start), date.fromisoformat(self.end)
        except ValueError as exc:
            raise Rejected("请使用有效日期 YYYY-MM-DD。") from exc
        if (
            self.start != start.isoformat()
            or self.end != end.isoformat()
            or not 0 <= (end - start).days < 366
        ):
            raise Rejected("请指定 1 至 366 天的有效日期范围。")
        if (
            self.start < coverage["start"]
            or self.end > coverage["end"]
            or (self.compare and self.prior()["start"] < coverage["start"])
        ):
            raise Rejected(f"查询范围含对比期须在 {coverage['start']} 至 {coverage['end']} 内。")
        if self.top is not None and (not 1 <= self.top <= 50 or self.group not in VALUES):
            raise Rejected("排名仅支持地区、渠道、品类的前 1 至 50 名。")

    def prior(self):
        end = date.fromisoformat(self.start) - timedelta(days=1)
        return {
            "start": (
                end - (date.fromisoformat(self.end) - date.fromisoformat(self.start))
            ).isoformat(),
            "end": end.isoformat(),
        }

    def filters(self):
        return {k: getattr(self, k) for k in VALUES if getattr(self, k) is not None}

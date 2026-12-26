"""A transparent local policy for regression tests and use without a model key."""

import re
from datetime import date, timedelta
from pydantic import ValidationError
from ..semantic.catalog import CATALOG, VALUES, Plan, ADDITIVE
from ..harness.contracts import Call, Rejected, State

GROUPS = {
    "region": "地区|区域|大区|地域",
    "channel": "渠道|平台",
    "category": "品类|类别|类目",
    "day": "每天|每日|按日|逐日|按天|日趋势",
    "month": "每月|按月|逐月|月度",
}
DIAGNOSE = "为什么|原因|归因|分析一下|贡献|拆解|诊断"
WORDS = (
    "帮我 请问 请 麻烦 给我 想知道 我想 想看 看一下 查一下 查询 查看 看看 统计 展示 显示 分析 计算 一下 数据 一共 总共 哪个 哪些 下 查 多少 怎么样 如何 情况 表现 分布 分别 按照 分组 维度 汇总 总计 合计 总量 总 按 各 每 不同 全部 所有 全国 只看 限定 只 其中 继续 如果 改为 换成 改成 换为 再 那 也 看 把 的 呢 吗 了 和 与 是 有 为 从 到 至 在 内 趋势 走势 变化 曲线 近 最近 过去 最高 最多 第一 排名 排行 排序 名 个 环比 对比上期 与上期 相比上期 取消对比 不对比 下降 增长 上升 波动 影响"
).split()
WORDS.extend(v for m in CATALOG["metrics"].values() for v in m["aliases"])
WORDS.extend(v for values in VALUES.values() for v in values)
RESIDUE = re.compile("|".join([DIAGNOSE, *GROUPS.values(), *sorted(WORDS, key=len, reverse=True)]))
DATES = re.compile(
    r"\d{4}-\d\d-\d\d|\d+天|一周|一个月|昨天|昨日|今天|今日|本月|这个月|上月|上个月|本周|这周|上周"
)
TOP = re.compile(r"(?:TOP|前)(\d+|[一二三四五六七八九十])")


def period(q, anchor, prev):
    tokens = DATES.findall(q)
    if not tokens:
        if prev:
            return prev.start, prev.end
        return str(anchor - timedelta(days=29)), str(anchor)
    absolute = [s for s in tokens if "-" in s]
    if absolute and len(absolute) == len(tokens) <= 2:
        if len(tokens) == 1 and re.search("至|到|~", q):
            raise Rejected("请给出完整日期范围。")
        return absolute[0], absolute[-1]
    if len(tokens) != 1:
        raise Rejected("请指定唯一的时间区间。")
    token = tokens[0]
    if token in ("上月", "上个月", "本月", "这个月"):
        end = anchor.replace(day=1) - timedelta(days=1) if token.startswith("上") else anchor
        return str(end.replace(day=1)), str(end)
    if token in ("上周", "这周", "本周"):
        monday = anchor - timedelta(days=anchor.weekday())
        if token == "上周":
            return str(monday - timedelta(days=7)), str(monday - timedelta(days=1))
        return str(monday), str(anchor)
    if token in ("昨日", "昨天"):
        anchor -= timedelta(days=1)
    n = int(token[:-1]) if token[0].isdigit() else {"一周": 7, "一个月": 30}.get(token, 1)
    if not 1 <= n <= 366:
        raise Rejected("请选择 1 至 366 天。")
    return str(anchor - timedelta(days=n - 1)), str(anchor)


def parse(question: str, context: dict) -> tuple[Plan, bool]:
    q = re.sub(r"[\s，,。！？!?、]", "", question).upper()
    q = q.replace("七天", "7天").replace("三十天", "30天")
    if RESIDUE.sub("", TOP.sub("", DATES.sub("", q))) or re.search(r"前\d+天", q):
        raise Rejected("离线模式无法确认全部条件，请按指标目录重新描述问题。")
    found = [k for k, m in CATALOG["metrics"].items() if any(alias in q for alias in m["aliases"])]
    follow = re.search(r"^(那|再|改|换|只|继续|其中|也|把|如果)|呢$", q) or (
        not found and q.startswith("按")
    )
    prev = Plan.model_validate(context["previous"]) if follow and context.get("previous") else None
    if len(found) > 1 or (not found and not prev):
        raise Rejected("请指定一个指标，例如销售额、订单量或退款率。")
    metric = found[0] if found else prev.metric
    filtered = re.sub("(" + "|".join(VALUES["region"]) + ")(地区|区域|大区)", r"\1", q)
    groups = [k for k, pattern in GROUPS.items() if re.search(pattern, filtered)]
    if (re.search("趋势|走势|曲线", q) or ("变化" in q and not re.search(DIAGNOSE, q))) and not set(
        groups
    ) & {"month", "day"}:
        groups.append("day")
    if len(groups) > 1:
        raise Rejected("请指定一个分组维度。")
    group = (
        groups[0]
        if groups
        else (prev.group if prev and not re.search("合计|汇总|总计", q) else "total")
    )
    expand = bool(re.search("全部|所有", q))
    filters = resolve_filters(q, prev, group if expand else None)
    start, end = period(q, date.fromisoformat(context["coverage"]["end"]), prev)
    inherited = prev.top if prev and group in VALUES and not expand else None
    top = resolve_top(q, inherited)
    diagnose = bool(re.search(DIAGNOSE, q))
    if diagnose and ((group in filters and filters[group]) or all(filters.values())):
        raise Rejected("请选择一个没有作为筛选条件的拆解维度。")
    if diagnose and (metric not in ADDITIVE or group in ("day", "month") or top is not None):
        raise Rejected("变化拆解支持销售额、退款金额、订单量的汇总环比。")
    compare = (
        diagnose
        or bool(re.search("环比|上期|下降|增长|上升", q))
        or bool(prev and prev.compare and not re.search("取消对比|不对比", q))
    )
    plan = Plan(
        metric=metric, group=group, start=start, end=end, top=top, compare=compare, **filters
    )
    plan.validate_range(context["coverage"])
    return plan, diagnose


class Offline:
    async def decide(self, state: State, schemas: list[dict]) -> Call:
        try:
            question = state.question
            if pending := state.context.get("unresolved_question"):
                if any(
                    question.strip().upper() in m["aliases"] for m in CATALOG["metrics"].values()
                ):
                    question = pending + " " + question
            plan, diagnose = parse(question, state.context)
        except (Rejected, ValidationError) as exc:
            return Call(
                "clarify",
                {"question": str(exc) if isinstance(exc, Rejected) else "请重新指定条件。"},
            )
        turns = state.history
        if not turns:
            args = plan.model_dump()
            if diagnose:
                args["group"] = "total"
            return Call("query_metric", args)
        last = turns[-1].observation
        if "error" in last:
            return Call("clarify", {"question": last["error"]})
        root = turns[0].observation
        overall = root["summary"]
        options = [d for d in ("channel", "region", "category") if d not in plan.filters()]
        if (
            diagnose
            and len(turns) == 1
            and overall["total"] is not None
            and overall["previous"] is not None
            and overall["total"] != overall["previous"]
            and options
        ):
            dim = plan.group if plan.group in options else options[0]
            return Call("contribution", {"source": root["ref"], "dimension": dim})
        if turns[-1].call.name == "contribution" and plan.metric == "revenue":
            # Investigate order volume only for the segment identified by actual evidence.
            lead = last["items"][0]
            if lead["current"] and lead["previous"]:
                args = {**root["plan"], last["dimension"]: lead["label"], "metric": "orders"}
                return Call("query_metric", args)
        return Call(
            "finish",
            {"primary": root["ref"], "supporting": [t.observation["ref"] for t in turns[1:]]},
        )


def resolve_filters(q: str, prev: Plan | None, expanded: str | None) -> dict:
    """Widen only the requested dimension, keeping unrelated constraints."""
    filters = {key: None for key in VALUES}
    if prev:
        filters.update(prev.filters())
    if expanded in VALUES:
        filters[expanded] = None
    elif expanded == "total":
        filters = dict.fromkeys(VALUES)
    if "全国" in q:
        filters["region"] = None
    for key, options in VALUES.items():
        chosen = [v for v in options if v in q]
        if len(chosen) > 1:
            raise Rejected("同一维度只支持一个筛选值。")
        if chosen:
            filters[key] = chosen[0]
    return filters


def resolve_top(q: str, inherited: int | None) -> int | None:
    ranks = {
        int(token) if token.isdigit() else "零一二三四五六七八九十".index(token)
        for token in TOP.findall(q)
    }
    if len(ranks) > 1:
        raise Rejected("请指定唯一的排名数量。")
    if ranks:
        return ranks.pop()
    return 1 if re.search("最高|最多|第一", q) else inherited

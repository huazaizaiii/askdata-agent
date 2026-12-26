from .catalog import METRICS, Plan

GROUP_SQL = {
    "total": "'合计'",
    "day": "paid_day",
    "month": "substr(paid_day,1,7)",
    "region": "region",
    "category": "category",
    "channel": "channel",
}


def compile_query(p: Plan, tenant: str, *, total=False, prior=False):
    group = "total" if total else p.group
    dates = p.prior() if prior else p.model_dump()
    params = [tenant, dates["start"], dates["end"]]
    clauses = ["tenant = ?", "paid_day BETWEEN ? AND ?"]
    for key, value in p.filters().items():
        clauses.append(GROUP_SQL[key] + " = ?")
        params.append(value)
    ordering = "label ASC" if group in ("day", "month") else "value DESC, label ASC"
    tail = "HAVING COUNT(*) > 0" if group == "total" else "GROUP BY 1 ORDER BY " + ordering
    sql = (
        f"SELECT {GROUP_SQL[group]} AS label, {METRICS[p.metric][3]} AS value, COUNT(*) AS samples\n"
        "FROM orders WHERE " + " AND ".join(clauses) + "\n" + tail + " LIMIT ?"
    )
    params.append(1 if group == "total" else p.top or 366)
    return {"sql": sql, "params": params}

# AskData 源码解析 · 从页面数字追到决策与 SQL

[项目首页](../README.md) · [架构图](architecture.md) · [Harness 详细设计](harness-deep-dive.md) · [运行手册](operations.md)

先读 [Harness._loop](../src/askdata/harness/loop.py#L51) 了解一次问数怎么推进，再读 [Offline.decide](../src/askdata/agents/offline.py#L119) 看系统为什么选择下一步，最后读 [query](../src/askdata/workflows/query.py#L40) 核对页面上的数字。排查结果异常时，先看返回的 `plan`，再对照 `statements` 和 `summary`，有助于区分理解偏差与计算偏差。

下文使用离线模式和本地 `data/demo.sqlite`。其中 `demo` 租户有 45,985 条合成订单，覆盖 2025-09-30 至 2026-12-23。示例中的“近 7 天”为 2026-12-17 至 12-23，上期为 12-10 至 12-16。更换快照可能改变日期、金额和决策路径。

## 1. 先定位一次请求经过的函数

| 阅读顺序 | 源码 | 建议观察的变量与行为 |
|---|---|---|
| 入口 | [__main__.py](../src/askdata/__main__.py#L19) · [api.py](../src/askdata/api.py#L14) | 带问句时直接走 CLI。无参数时启动 Uvicorn，FastAPI 在应用生命周期内复用同一个 Service |
| 装配 | [runtime](../src/askdata/service.py#L42) · [Warehouse](../src/askdata/warehouse/sqlite.py#L8) | 固定租户 `demo`，启动时读出日期范围。默认使用 Offline，设置 `PLANNER=openai` 才实例化远端适配器 |
| 页面 | [init](../public/app.js#L374) · [ask](../public/app.js#L27) · [POST /api/ask](../src/askdata/api.py#L100) | 页面先取目录，离线时自动跑趋势示例。提交问题时可带上一份计划 `previous` 和待澄清原句 `pending` |
| 上下文 | [Service.ask](../src/askdata/service.py#L31) · [Harness.run](../src/askdata/harness/loop.py#L35) | 复核旧计划日期，加入数据范围和待澄清问题。每次请求都新建 State，证据重新编号 |
| 决策与执行 | [决策](../src/askdata/harness/loop.py#L57) · [校验与调用](../src/askdata/harness/loop.py#L69) · [注册表](../src/askdata/tools/retail.py#L110) | `Call` 给出工具名和参数。运行时按权限找工具、校验参数、去重，再调用 `execute` |
| 反馈 | [Result 与 State](../src/askdata/harness/contracts.py#L22) · [存证与终止](../src/askdata/harness/loop.py#L102) | 非终止结果可生成 E1 等编号，观察追加到 `history`。下一轮据此决策。终止工具直接返回报告或澄清问题 |
| 展示 | [present](../public/app.js#L65) · [view](../public/app.js#L114) | 默认多证据看证据页，单证据有分组时优先画图。切换页签复用当前响应，无须再次查库 |

**换用 OpenAI 后哪里变了？** [离线规则](../src/askdata/agents/offline.py#L59)每轮重新解析问句，结合既有观察生成调用。[OpenAI.decide](../src/askdata/agents/openai.py#L24) 逐轮重放问题、上下文、模型输出与对应 `call_id` 的工具观察。每轮只接受一个函数调用。两种模式共用注册表、查询、拆解和报告代码。远端请求或调用协议出错时返回 502，调用方能明确知道本次失败。

## 2. 为什么渠道前三名之和小于页面总额？

先运行 `PLANNER=offline DB_PATH=data/demo.sqlite make ask Q='近7天华东各渠道销售额前3，环比'`。在输出里定位以下字段。

| 页面位置 | 响应字段 | 本次值 | 来源 |
|---|---|---:|---|
| 图表与 CSV | `rows[].value` 合计 | 37,763.67 元 | 按渠道取前三名，小程序、线下门店、京东 |
| 主数字 | `summary.total` | 57,264.46 元 | 华东全部 5 个渠道，244 笔订单 |
| 对比值 | `summary.previous` | 54,994.78 元 | 上一个等长窗口的华东全部渠道 |
| 环比 | `summary.delta` | +4.13% | 两期华东全量销售额的相对变化 |

[query.py 第 50–52 行](../src/askdata/workflows/query.py#L50) 是关键。下面三行在同一个只读事务中执行。

```python
rows = fetch()
totals = rows if p.group == "total" else fetch(total=True)
previous = fetch(total=True, prior=True) if p.compare else []
```

第一次取本期展示行。第二次跳过分组与排名，保留日期和地区。第三次再切换到上期。三条 SQL 都属于 E1。普通分组查询的 `rows` 只有本期，环比只覆盖汇总。如果要逐渠道核对增减额，需查看诊断请求里的贡献证据。

第一条 SQL 来自 [compile_query](../src/askdata/semantic/compiler.py#L13)。指标表达式来自 [METRICS](../src/askdata/semantic/catalog.py#L5)，分组表达式来自 `GROUP_SQL`。租户由服务端注入，问句中的日期和地区以参数传入。

```sql
SELECT channel AS label, SUM(paid_cents)/100.0 AS value, COUNT(*) AS samples
FROM orders WHERE tenant = ? AND paid_day BETWEEN ? AND ? AND region = ?
GROUP BY 1 ORDER BY value DESC, label ASC LIMIT ?
```

本次绑定值为 `["demo", "2026-12-17", "2026-12-23", "华东", 3]`。日期含首尾，[Plan.validate_range](../src/askdata/semantic/catalog.py#L85) 要求 1 至 366 天并检查对比期。分类排名上限为 50。

### 用原表核对六个指标

在同样的日期和地区下，直接查 `orders` 得到 244 行、229 个不同的买家、实付 5,726,446 分、退款 285,721 分。用这四个值可以独立复算结果。

| 指标 | 华东近 7 天 | 最容易混淆的口径 |
|---|---:|---|
| 销售额 revenue | 57,264.46 元 | 加总实付金额，保留后来退款的订单 |
| 订单量 orders | 244 单 | 直接数行，要求底表一笔订单占一行 |
| 支付人数 buyers | 229 人 | 各渠道内去重再相加为 241，跨渠道重复计入了 12 人次 |
| 客单价 aov | 250.06 元 | 分母为 229 个去重买家，按订单计算会得到另一个指标 |
| 退款金额 refunds | 2,857.21 元 | 按订单支付日期归属 |
| 退款率 refundRate | 4.99% | 退款金额除以销售额，分母为零时无定义 |

这也解释了为什么即使展示全部分组，仍然需要单独查询总量。人数需要在整个窗口去重，退款率要重新汇总分子和分母。[summarize](../src/askdata/workflows/query.py#L8) 还区分无订单、分母为零和上期无有效基数。退款率的 `delta` 表示相对变化率，不能按百分点差解读。

## 3. 加上“变化原因”后，多出来的查询从哪里来？

把问句换成“分析近7天华东销售额变化原因”。[parse](../src/askdata/agents/offline.py#L102) 识别诊断意图并开启对比。[Offline.decide](../src/askdata/agents/offline.py#L134) 先发起汇总查询，再根据观察选择下一步。

| 轮次 | 调用与源码 | 实际结果 | 对下一轮的影响 |
|---|---|---|---|
| 1 | [query_metric](../src/askdata/tools/retail.py#L36) | E1，华东销售额从 54,994.78 增至 57,264.46 元 | 两期都有值且不相等，默认选择未筛选的渠道维度 |
| 2 | [contribution](../src/askdata/workflows/contribution.py#L7) | E2，小程序增加 6,724.27 元，整体增加 2,269.68 元 | 增长时按增额降序。首组两期都有非零销售额，进入订单量下钻 |
| 3 | [query_metric](../src/askdata/agents/offline.py#L156) | E3，华东小程序由 36 单增至 62 单 | 复制 E1 的计划，保留华东和两期窗口，增加小程序筛选，指标切到订单量 |
| 4 | [finish](../src/askdata/tools/retail.py#L66) | 主证据 E1，补充 E2、E3 | 核对编号、主证据类型及贡献来源，拼接各证据的摘要，不再查库 |

**单个渠道的增额为什么超过整体？** 线下门店增加 112.87 元，天猫、抖音、京东合计减少 4,567.46 元。五组相抵后恰好增加 2,269.68 元。[贡献计算](../src/askdata/workflows/contribution.py#L23) 用两期标签的并集，单期缺失的组补零，再核对各组差值之和。小程序订单同步增加只能说明两项指标同时变化，无法据此判断营销活动的效果。

换掉一个条件就能看到决策分支，以下 SQL 数均不计服务启动时读取日期范围的查询。

| 问句 | 决策轮数 | SQL 数 | 决定路径的条件 |
|---|---:|---:|---|
| 分析近7天销售额变化原因 | 4 | 6 | 全国销售额下降 3.18%，按减少额选中抖音，订单由 191 单降至 181 单 |
| 分析近7天华东销售额变化原因 | 4 | 6 | 华东增长 4.13%，改查小程序 |
| 分析近7天华东订单量变化原因 | 3 | 4 | 订单量可拆解，按渠道拆完直接结束 |
| 分析近7天华东退款率变化原因 | 1 | 0 | 退款率不可加，离线策略调用 clarify。仍可单独查询退款率及其环比 |

### 在调试器里分清三份状态

在 [loop.py 第 104 行](../src/askdata/harness/loop.py#L104) 查看华东销售额诊断的 `state`。

- `history` 有 3 项，保存非终止调用和观察。[measure](../src/askdata/tools/retail.py#L36) 只将前 10 行聚合结果放入观察。远端适配器按观察回传，进程内策略对象可以访问完整 State。
- `evidence` 有 3 项，包含完整聚合结果及 SQL。编号由宿主按存入顺序生成。查目录和可恢复错误不会分配编号。
- `trace` 有 4 项，含终止调用及分开的决策、执行耗时。`clarify` 的步骤状态也为 `completed`，业务是否需要补充应看顶层 `status`。

返回时 [finish](../src/askdata/tools/retail.py#L86) 只向 `evidence` 放入选中的证据，但 `statements` 遍历全部已存证据。把报告给不同角色使用时，需要分别考虑 SQL、绑定参数和轨迹的可见范围。

## 4. 离线追问的三个可复现边界

以下每条追问都从同一个首问“近7天华东各渠道销售额前3，环比”出发，分别传入它的 `plan`。这能排除前一次追问覆盖上下文的影响。

| 追问 | 实际地区 | 分组 | top | 行数 | 环比 |
|---|---|---|---:|---:|---:|
| 改为按品类看 | 华东 | 品类 | 3 | 3 | +4.13% |
| 那按天看呢 | 华东 | 日期 | 无 | 7 | +4.13% |
| 那华东所有渠道呢 | 华东 | 渠道 | 3 | 3 | +4.13% |
| 那华东全部渠道呢 | 华东 | 渠道 | 无 | 5 | +4.13% |
| 那所有渠道呢 | 全国 | 渠道 | 3 | 3 | −3.18% |
| 那全部渠道呢 | 全国 | 渠道 | 无 | 5 | −3.18% |

1. **“所有”和“全部”对排名的处理不一致。** [offline.py 第 97 行](../src/askdata/agents/offline.py#L97) 仅在出现“全部”或切出分类维度等情况下停止继承旧排名。“所有”仍沿用前 3。建议先统一两个词的排名规则，并用成对问句验证。
2. **扩大渠道范围可能同时清空地区。** [第 85–95 行](../src/askdata/agents/offline.py#L85) 遇到“全部”或“所有”就跳过所有旧筛选，再填入本句明确写出的条件。因此省略“华东”会让增长变成下降。建议按维度清除筛选，明确“全国”只清除地区。含义不明时可先澄清。
3. **同句出现两个排名值时只取第一个。** 独立问“近7天华东各渠道销售额前3和前5”会返回 3 行。交换顺序后返回 5 行。[第 62 行](../src/askdata/agents/offline.py#L62) 检查剩余词时移除了所有排名片段，[第 98 行](../src/askdata/agents/offline.py#L98) 却只读取第一次匹配。建议遇到多个不同排名值时请求澄清。

这三处都发生在生成 Plan 的阶段。SQL 会忠实执行已生成的条件，工具参数校验和金额核对都无法发现这类理解偏差。

### 本地复现

在项目根目录运行以下代码。它与网页共用 Service，直接传入同一份旧计划。无需启动 HTTP 服务或提供模型密钥。

```bash
PYTHONPATH=src PLANNER=offline DB_PATH=data/demo.sqlite .venv/bin/python - <<'PY'
import asyncio
from askdata.service import Ask, runtime

async def main():
    async with runtime() as service:
        first = await service.ask(Ask(question="近7天华东各渠道销售额前3，环比"))
        for q in ("改为按品类看", "那按天看呢", "那华东所有渠道呢",
                  "那华东全部渠道呢", "那所有渠道呢", "那全部渠道呢"):
            reply = await service.ask(Ask(question=q, previous=first["plan"]))
            p = reply["plan"]
            print(q, p["region"], p["group"], p["top"],
                  len(reply["rows"]), reply["summary"]["delta"])

asyncio.run(main())
PY
```

## 5. 维护时先查哪里

| 现象或需求 | 优先定位 | 建议验证 |
|---|---|---|
| 追问后条件变了 | [页面保存计划](../public/app.js#L65) → [上下文](../src/askdata/service.py#L31) → [追问识别](../src/askdata/agents/offline.py#L65) | 对照请求 `previous` 和响应 `plan`。诊断返回主查询的汇总计划，拆解维度保存在辅助证据中 |
| 数字与预期不符 | [指标表达式](../src/askdata/semantic/catalog.py#L5) → [参数和排序](../src/askdata/semantic/compiler.py#L13) → [汇总重算](../src/askdata/workflows/query.py#L50) | 先复核日期、地区、分母和 Top N，再核对原表 |
| 增加一个指标 | [METRICS、ADDITIVE 与 CATALOG](../src/askdata/semantic/catalog.py#L5) · [工具说明](../src/askdata/tools/retail.py#L119) · [模型指令](../src/askdata/agents/openai.py#L7) | 指标名和别名会进入离线词表。同步检查单位、可加性、展示格式、口径版本、零值和分组测试 |
| 查询中途停止 | [Budget](../src/askdata/harness/loop.py#L12) · [错误处理](../src/askdata/harness/loop.py#L86) · [SQLite 截止时间](../src/askdata/warehouse/sqlite.py#L22) | 最多 9 轮含终止轮，全程 60 秒，工具等待 4 秒，SQLite 进度回调约 2 秒。第 3 次可恢复错误终止 |
| 更换持续更新的数据库 | [Warehouse.snapshot](../src/askdata/warehouse/sqlite.py#L22) · [贡献核对](../src/askdata/workflows/contribution.py#L33) | 当前事务只覆盖一次工作流。多次工具调用各开快照，日期范围在启动时缓存。接入动态数据时需明确版本及刷新策略 |

**验证范围。** 本次 `make verify` 通过 19 个测试和 26 条离线问句评测。另用进程内 HTTP 请求、Service 调用和只读 SQL 核对上述样例。[问句评测](../evals/test_questions.py#L10) 只检查单次解析的部分字段或拒绝行为。[API 测试](../tests/test_api.py#L44) 已覆盖部分追问，建议优先补上第 4 节的成对输入、行数与地区断言。[OpenAI 测试](../tests/test_loop.py#L39) 使用模拟 HTTP 响应，本次未调用真实模型，也未做浏览器或容器端到端验证。

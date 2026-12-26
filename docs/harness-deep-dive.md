# AskData 源码导读与 Codex Harness 对照

[项目首页](../README.md) · [运行手册](operations.md) · [原有逐轮示例](walkthrough.md)

**先抓住三件事。** 决策器选下一步，Harness 控制能否执行和何时结束，指标定义和计算结果由业务代码负责。默认运行的是离线规则。切到 OpenAI 模式后，选择动作的方式改变，工具、数据库和出报告的代码保持相同。

- [一条请求的真实路径](#run)
- [从入口到决策循环](#loop)
- [五个工具与数据执行](#tools)
- [异常、状态与验证](#checks)
- [与 Codex 的逐层对照](#codex)
- [缺口与实施顺序](#roadmap)

<a id="run"></a>
## 1. 一条请求的真实路径

本地复跑使用 `data/demo.sqlite` 的合成数据。该快照覆盖 2025-09-30 至 2026-12-23，日期相对于数据截止日。换一个快照后，数字、下钻对象、执行轮数都可能变化。

```bash
PLANNER=offline DB_PATH=data/demo.sqlite make ask Q='分析近 7 天销售额变化原因'
```

| 轮次 | 决策器发出的调用 | SQL 数 | 写入的证据与下一步 |
|---|---|---:|---|
| 1 | `query_metric(revenue, total, compare=true)` | 2 | E1。本期 12 月 17–23 日 224,586.28 元，上期 10–16 日 231,963.02 元，环比 −3.18%。两期都有值且不相等，进入拆解 |
| 2 | `contribution(source=E1, dimension=channel)` | 2 | E2。整体减少 7,376.74 元，抖音减少 5,368.82 元，在下滑渠道中降额最大。两期抖音销售额均非零，选择它下钻 |
| 3 | `query_metric(orders, channel=抖音, compare=true)` | 2 | E3。在 E1 的相同时间窗内，抖音订单量从 191 单降至 181 单，环比 −5.24% |
| 4 | `finish(primary=E1, supporting=[E2,E3])` | 0 | 按编号组装报告，返回 completed，无新证据 |

四次决策、三条证据、六条业务 SQL。这里不计启动时读取覆盖范围的 SQL。离线模式的模型用量为零。抖音的销售额和订单量同期下降，数据还不能说明投放、流量或定价发生了什么。

```mermaid
flowchart TD
  UI["网页 POST /api/ask"] --> S["Service.ask"]
  CLI["命令行"] --> S
  S --> H["Harness.run 创建 State"]
  H --> D["Offline 或 OpenAI 选择 Call"]
  D --> V["授权、参数、重复调用、预算"]
  V -->|describe_catalog| M["读取业务目录"]
  V -->|query_metric| Q["query 汇总与对比"]
  V -->|contribution| C["读取源证据，拆解变化"]
  Q --> B["Plan → SQL 编译 → SQLite 只读快照"]
  C --> B
  B --> E["artifact 存入 evidence，生成编号"]
  M --> O["observation 写入 history"]
  E --> O
  V -->|可修正错误| O
  O --> D
  V -->|finish| F["核验引用并生成报告"]
  V -->|clarify| X["返回待补充问题"]
  H -.超时或预算耗尽.-> T["Stopped"]
```

图中五个工具是可选动作。一次决策只执行一个工具，普通问数不需要先查目录。SQL 编译与数据库执行在业务工具内部进行，模型不能单独调用这些步骤。

<a id="loop"></a>
## 2. 从入口到决策循环

### 2.1 启动和依赖装配

1. [__main__.py L8–31](../src/askdata/__main__.py#L8) 根据命令行参数分流。有问句就进入 `runtime()` 并打印 JSON，无问句则启动 Uvicorn。命令行和 HTTP 都走 `Service.ask`，只有 HTTP 经过中间件。
2. [api.py L14–22](../src/askdata/api.py#L14) 用 FastAPI lifespan 在应用启动时装配一次 Service。[service.py L42–63](../src/askdata/service.py#L42) 选择数据库和决策器。没有指定 DB_PATH 时，[seed L12–53](../src/askdata/warehouse/demo.py#L12) 仅在文件不存在时生成 450 天订单，已有文件不会自动刷新。
3. [Warehouse.__init__ L8–20](../src/askdata/warehouse/sqlite.py#L8) 以服务端传入的租户查询最早和最晚支付日，并缓存为 `coverage`。当前租户固定为 demo。连接持续更新的库时，需要另行处理最新数据日期和缺失分区。
4. [Service.__init__ L25–29](../src/askdata/service.py#L25) 将策略、工具注册表、进程固定的权限集合与 Budget 交给 Harness。HTTP 请求复用这些依赖，每次问数单独创建运行状态。

### 2.2 浏览器、接口与上下文

| 节点 | 输入与处理 | 输出及边界 |
|---|---|---|
| [app.js L374–396](../public/app.js#L374) | GET /api/catalog 取指标、维度、覆盖范围和模式 | 离线模式还会自动发起第一条趋势示例 |
| [app.js L27–68](../public/app.js#L27) | 提交 question、previous、pending，等待完整 JSON | previous 是上一份选中报告的 Plan，pending 是待补充的原问句。最多保留 20 份页面内存记录 |
| [api.py L24–89](../src/askdata/api.py#L24) | 为请求生成 ID，问数接口检查进程内并发、存在时的 Origin、JSON 类型、长度头及 8192 字节上限 | 并发超过 8 返回 429，非法请求字段返回 400。这些检查不能识别用户身份 |
| [api.py L91–115](../src/askdata/api.py#L91) | 健康检查、目录、问数、静态资源分别路由 | POST /api/ask 调用 Service，补上请求 ID，映射可预期异常 |
| [service.py L19–39](../src/askdata/service.py#L19) | 问句须有非空白字符且长度 1–300。再次验证 previous 的时间范围，把 pending 映射为 unresolved_question | 以 coverage、可选旧计划和待澄清问题调用 Harness。结果追加 mode 与口径版本 retail.v2 |

例如先问“近7天”，再补“销售额”。第一次调用已经通过 clarify 结束，第二次是全新的请求。浏览器传回原句，离线决策器发现补充内容恰好是指标别名，才把两个片段合并。上一轮的 E1 无法拿到下一轮复用。

### 2.3 Harness 究竟管理什么

[contracts.py L9–67](../src/askdata/harness/contracts.py#L9) 定义了运行时与业务工具之间的接口。

| 对象 | 关键字段 | 用途 |
|---|---|---|
| Args / Plan | 严格类型、禁止额外字段、冻结模型 | 阻止调用方临时塞入 tenant、sql 等未声明字段 |
| Model / Call | decide(state, schemas) → name、arguments、call_id、wire、tokens | 把离线规则和远端模型统一成一次动作 |
| Tool / Result | 参数类型、权限、执行函数、terminal → observation、artifact、terminal | 明确哪些工具能结束，区分下轮反馈和完整结果 |
| Turn | call、observation | 记录一个非终止动作及反馈，供下一轮决策使用 |
| State | question、context、history、evidence、trace、tokens | 每次 run 独立创建。history 给策略，evidence 给工具，trace 给诊断和展示 |

[Registry L4–27](../src/askdata/harness/registry.py#L4) 在注册时拒绝重名。运行开始时，`schemas()` 按权限生成严格的函数 JSON Schema。每次执行前，`resolve()` 再按名字和权限查找。离线策略即使忽略 schemas 也要通过第二道检查。当前权限粒度为 metadata、aggregate、respond，运行时未按用户区分。

[Harness.run L35–49](../src/askdata/harness/loop.py#L35) 包住整体截止时间并追加轨迹和用量。[Harness._loop L51–114](../src/askdata/harness/loop.py#L51) 可简化为以下伪代码，省略计时与错误分支。

```python
schemas = registry.schemas(permissions)
for index in range(1, budget.turns + 1):
    call = await model.decide(state, schemas)
    check_usage(call)
    tool = registry.resolve(call.name, permissions)
    args = tool.arguments.model_validate(call.arguments)
    reject_repeated_call(tool.name, args)
    result = await tool.execute(args, state)
    if result.terminal:
        return result.artifact
    observation = save_evidence_and_attach_ref(result, state)
    state.history.append(Turn(call, observation))
```

值得打断点的四处是 [L57 决策](../src/askdata/harness/loop.py#L57)、[L69–77 校验后执行](../src/askdata/harness/loop.py#L69)、[L102–109 终止或存证](../src/askdata/harness/loop.py#L102)、[L113 写回历史](../src/askdata/harness/loop.py#L113)。最后一行让下轮能看到上次结果。示例结束时 trace 有 4 项，history 有 3 项，evidence 有 3 项。查目录或可恢复错误会增加历史，通常不生成证据。clarify 的事件状态也是 completed，业务状态从返回体的 clarification 判断。

### 2.4 谁决定下一步

**离线策略。** [period L29–56](../src/askdata/agents/offline.py#L29) 处理绝对日期、相对天数及自然周月，默认近 30 天。 [parse L59–104](../src/askdata/agents/offline.py#L59) 清洗问句、拒绝无法解释的剩余词，识别指标别名、分组、过滤、排名和比较意图。只有识别到追问时才继承旧 Plan。“近 7 天销售额变化”通常按日看趋势，加上“原因”会进入诊断。

[Offline.decide L107–153](../src/askdata/agents/offline.py#L107) 每轮重新解析原问句，结合 history 作决定。

- 无法解析或上轮工具报错，调用 clarify。
- 第一次有效决策调用 query_metric。诊断先把组别改为 total，保留原计划中的目标拆解维度供下一轮使用。
- 两期值都存在且不相等时才拆解。优先用户指定的未筛选维度，否则依次考虑渠道、地区、品类。持平直接结束。
- 销售额诊断中，只有贡献首组两期销售额均为非零才查该组订单量。订单量、退款金额诊断在拆解后结束。
- 其余情况用第一条证据为主，其后证据为辅，调用 finish。策略固定，分组的选择受真实数据影响，参见[同题不同数据测试](../tests/test_loop.py#L25)。

**OpenAI 策略。** [openai.py L7–16](../src/askdata/agents/openai.py#L7) 给出业务规则。[decide L24–79](../src/askdata/agents/openai.py#L24) 每轮重建输入，先放本次问题和上下文，再按顺序重放每个 Turn 的原始模型输出项和带有相同 call_id 的 function_call_output。后者只序列化 observation。请求使用 store=false、tool_choice=required、parallel_tool_calls=false，响应必须完成且恰含一个函数调用。模型不能直接用一段文本结束正常问数。远端异常或不合约的响应返回 502，不会切换到离线模式。

区分三个编号。HTTP 请求 ID 用于排查请求，call_id 用于把模型工具请求和结果配对，E1、E2 等由本地运行时产生并供业务工具引用。当前 OpenAI 适配器只发送受限观察，但进程内自定义 Model 和 Tool 拿到完整 State，接入第三方实现时须单独限定可见数据。

<a id="tools"></a>
## 3. 五个工具与数据执行

[retail.py L14–32](../src/askdata/tools/retail.py#L14) 声明工具参数。[L110–150](../src/askdata/tools/retail.py#L110) 把名称、描述、参数类、处理函数、权限及终止标记注册进 Registry。工具通过闭包使用服务端装配的 Warehouse。

### 3.1 describe_catalog → describe

[retail.py L33–34](../src/askdata/tools/retail.py#L33) 接收空对象，返回公开目录与 coverage。目录从 [catalog.py L5–71](../src/askdata/semantic/catalog.py#L5) 生成，保留名称、单位、定义、别名，剔除 SQL 表达式。该工具不执行新 SQL，也不分配证据编号。模型可以先了解指标。离线规则直接使用本地目录。

### 3.2 query_metric → measure → query

[measure L36–49](../src/askdata/tools/retail.py#L36) 通过 `asyncio.to_thread` 让同步查询在工作线程执行。查询结果标记为 metric。观察只含计划、摘要、前 10 行、总行数和截断标志，完整聚合行、对比时间和 SQL 留在 artifact。以 30 天趋势为例，模型收到 10 行，客户端可拿到 30 行。需要判断全期异常日时，应增加统计工具或分页，不能让模型拿前 10 行推断剩下 20 行。

**第一步，固定口径。** [Plan L74–115](../src/askdata/semantic/catalog.py#L74) 每次限定一个指标、一个分组，每个分类维度至多一个过滤值。日期须为规范的 YYYY-MM-DD，含首尾 1–366 天。需要对比时，上期是本期开始日前紧邻的等长窗口，两期都必须落在覆盖范围内。Top N 仅支持地区、渠道和品类，范围 1–50。

| 指标 | 实际计算口径 | 可做加法拆解 |
|---|---|---|
| revenue 销售额 | 实付分求和再除以 100，含后续退款订单 | 是 |
| orders 订单量 | 订单表行数，依赖一单一行的事实粒度 | 是 |
| refunds 退款金额 | 按原订单支付日归属退款金额 | 是 |
| buyers 支付人数 | 窗口内按 buyer_id 去重 | 否，同一人可能跨渠道 |
| aov 客单价 | 销售额除以去重支付人数 | 否，分母是人数 |
| refundRate 退款率 | 退款金额除以销售额再乘 100 | 否，零分母无定义 |

**第二步，编译 SQL。** [compile_query L13–28](../src/askdata/semantic/compiler.py#L13) 仅从 GROUP_SQL 和 METRICS 选择分组表达式与聚合表达式。租户、日期、过滤值、LIMIT 用占位符绑定。时间按标签升序，分类按指标降序再按标签升序，汇总用 HAVING 排除空集。下面是本例 E2 的本期 SQL。

```sql
SELECT channel AS label, SUM(paid_cents)/100.0 AS value, COUNT(*) AS samples
FROM orders WHERE tenant = ? AND paid_day BETWEEN ? AND ?
GROUP BY 1 ORDER BY value DESC, label ASC LIMIT ?
```

绑定参数为 `["demo", "2026-12-17", "2026-12-23", 366]`。上期复用结构并替换起止日。模型没有可以填写自由 SQL 的字段。

**第三步，执行查询。** [query L40–60](../src/askdata/workflows/query.py#L40) 验证范围后开启一个快照。内部 fetch 先编译、记录 SQL 和绑定值，再执行并转成字典。

| 查询形态 | 业务 SQL | 汇总如何得到 |
|---|---:|---|
| 汇总 | 1 | 复用当期行 |
| 汇总加环比 | 2 | 再查上期汇总 |
| 分组或排名 | 2 | 查本期分组，再单独查本期全部匹配订单 |
| 分组或排名加环比 | 3 | 加查上期汇总，未对每一组计算环比 |

实测“近 7 天华东各渠道销售额前 3，环比”展示小程序 15,050.65 元、线下门店 11,788.65 元、京东 10,924.37 元，三者合计 37,763.67 元。报告总额 57,264.46 元覆盖华东所有渠道，与上期全渠道 54,994.78 元相比增长 4.13%。若用户想了解每个渠道各自涨跌，需要两期按标签对齐。当前 contribution 可给出可加指标各组的变化额，普通排名结果没有各组变化率。

[Warehouse.snapshot L22–38](../src/askdata/warehouse/sqlite.py#L22) 使用 mode=ro、query_only、关闭 trusted_schema，开启事务。锁等待 1 秒，每 1000 条虚拟机指令检查约 2 秒的截止时间。中断或繁忙会被映射为可修正错误。一次 query 的几条 SQL 共用事务，之后的 contribution 和再次 query 各开新事务。

**第四步，生成摘要。** [summarize L8–37](../src/askdata/workflows/query.py#L8) 从汇总计算相对变化率，区分没有订单、分母为零、上期无有效基数和持平。分组最高值由代码在结果行中选出。退款率本身是百分数，当前 delta 仍是相对变化率，若要展示百分点之差需另设字段。

### 3.3 contribution → split → contribution

[split L51–64](../src/askdata/tools/retail.py#L51) 先按 source 找本次运行的 metric 证据。调用方只能提供来源编号和维度，不能自报本期或上期金额。[贡献工作流 L7–42](../src/askdata/workflows/contribution.py#L7) 再执行以下步骤。

1. 从源计划恢复指标、日期和过滤条件。检查指标可加、已启用对比、源为总量、两期都有值、目标维度未被筛选。
2. 只替换 group，在一个新快照里查询本期及上期分组。用两个标签集合的并集对齐，单期缺少某组时按零计。
3. 每组计算本期减上期，按两位小数校验分组变化之和等于 E1 净变化。总量下降时最负的一组排首位，上升时最正的一组排首位。
4. 返回分组、净额、来源和文本。下一个动作由决策器选择，工具自身不会发起下钻。

实测三个下降渠道合计 −13,215.46 元，小程序和京东合计 +5,838.72 元，抵消后为 −7,376.74 元。净额校验可以发现部分数据漂移，但各组变化恰好抵消时仍可能通过。要保证多次调用对同一批数据分析，需绑定同一数据版本。

### 3.4 finish → 核验引用并生成报告

[finish L66–105](../src/askdata/tools/retail.py#L66) 要求主证据为 metric，辅助证据最多五条，全部编号必须存在且互不重复。贡献证据的 source 必须等于主编号。普通辅助指标只格式化时间、筛选、分组和摘要。程序把主摘要与补充文字拼接后终止，无额外模型润色步骤。

三个输出字段的范围不同。citations 为所选编号，evidence 仅含所选聚合证据，statements 遍历**本次全部已存证据**。trace 还会包括未引用工具的观察。[app.js L114–205](../public/app.js#L114) 分别渲染表格、SQL、轨迹和证据。向客户端隐藏某个页签不足以限制接口返回内容。

### 3.5 clarify → 结束并等待新请求

[clarify L107–108](../src/askdata/tools/retail.py#L107) 接收 1–240 字的补充问题，返回 clarification。它和 finish 都声明 terminal。这里没有挂起的服务端协程，下一次用户输入会再走一遍入口。离线问“分析近7天退款率变化原因”会走此分支，因为当前拆解算法依赖可加性。

<a id="checks"></a>
## 4. 异常、状态与验证

[Budget L12–19](../src/askdata/harness/loop.py#L12) 和 [异常分支 L68–114](../src/askdata/harness/loop.py#L68) 共同控制循环。

| 条件 | 实际行为 |
|---|---|
| 参数校验失败、工具拒绝、单工具超过 4 秒 | 写入错误观察供下轮使用。累计第 3 次失败时以 422 终止。离线策略通常首次失败后就转澄清 |
| 同名、同规范化参数 | 以工具名加排序后的参数 JSON 去重。执行前就加入 seen，业务拒绝和超时后的同参重试也会被拦截。参数模型校验失败发生在加入之前 |
| 非终止观察超 6000 UTF-8 字节 | 拒绝该结果，检查发生在附加 ref 之前，不限制整个 HTTP 返回体 |
| 超过 9 轮或累计用量超过 48,000 tokens | 429。终止动作也占一轮。用量在远端响应后检查，无法事先保证费用。远端单次输出上限 1400 tokens |
| 模型请求或协议异常、整体超过 60 秒 | 分别返回 502、504。模型 HTTP 客户端超时参数为 20 秒。取消线程等待不保证底层 SQL 已停止 |
| Tool 与 Result 的终止声明不符 | 当作编程错误，HTTP 层返回 500 |

### 复现实验与验证范围

运行 `make verify`，本次 31 个 tests 用例和 26 个 evals 用例均通过。具体覆盖范围如下。

- [数据计算](../tests/test_data.py) 涵盖总量重算、去重、零值、租户隔离、只读连接和参数限制。[HTTP 测试](../tests/test_api.py) 覆盖请求校验、澄清和追问。
- [模拟模型测试](../tests/test_loop.py#L39) 用 MockTransport 依次返回查目录、非法日期、修正查询、地区拆解、结束。检查 call_id、工具 schema 和观察内容。[循环测试](../tests/test_loop.py#L115) 还覆盖伪造证据、重复工具、预算、并发隔离及观察截断。
- [26 条问句](../evals/test_questions.py#L10) 只检查离线 parse 的部分预期字段或拒绝行为。没有测量线上模型的选工具准确率或最终报告正确率。本次没有调用真实的 OpenAI API。

**额外反例。** 用与 [Script](../tests/test_loop.py#L17) 相同的脚本决策器，固定用户问题为“近7天华东销售额”，人为指定合法动作，观察真实 Harness 和工具输出。以下试验只说明校验允许哪些动作，无法推断真实模型选错的概率。

| 模拟的动作 | 本地结果 | 能定位的问题 |
|---|---|---|
| 查今天订单量，用它作为主证据 | completed，订单量为 131 单 | 缺少问题与主证据的一致性检查 |
| 查正确销售额，再查昨天华南订单量，把后者列为辅助证据 | completed，摘要拼入华南 14 单 | 普通辅助证据缺少范围和关联检查 |
| 仍查华东销售额和华南订单量，仅引用第一条 | evidence 只有 E1，statements 含 E1 与 E2 | 调试数据范围大于实际引用范围 |

<a id="codex"></a>
## 5. 与 Codex 的逐层对照

这里的 Codex Harness 指 OpenAI 公开的 Codex core 运行时，客户端交互另参考 App Server。对照依据为公开主分支和官方说明，主分支可能演进。以下不推断未公开的云端系统，也不把通用的 Agents SDK 当作 Codex 实现。

**先对齐术语。** 按 [Codex App Server 的对象定义](https://openai.com/index/unlocking-the-codex-harness/)，Thread 包含多次用户发起的 Turn，每个 Turn 包含多项输入、工具执行和消息等 Item。AskData 的一次 `Service.ask` 接近 Codex 的一次 Turn。AskData 的 `Turn(call, observation)` 只记录一个内部动作及反馈，终止动作仅留在 trace。示例的 4 轮决策在 Codex 的用户交互语义中通常仍属于一次 Turn。

### 5.1 对照主循环读源码

| 阅读位置 | Codex 公开实现 | AskData 中对应的代码及差异 |
|---|---|---|
| 启动一个任务 | [tasks/regular.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/tasks/regular.rs) 进入 run_turn，携带会话、当前轮上下文和取消信号 | [Service.ask](../src/askdata/service.py#L31) 进入 Harness.run，创建短生命周期 State |
| 决定是否继续 | [session/turn.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/session/turn.rs) 搜索 run_turn、run_sampling_request、needs_follow_up。采样后会考虑模型是否需要继续、待处理用户输入、恢复提示和上下文压缩 | [loop.py](../src/askdata/harness/loop.py#L51) 每轮只取一个 Call。正常返回由终止工具控制，其余由预算或异常中断 |
| 工具发现与调度 | [tools/router.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/router.rs) 的 ToolRouter 处理工具路由。[tools/parallel.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/parallel.rs) 依据 tool_supports_parallel 和读写锁协调并发及互斥 | [registry.py](../src/askdata/harness/registry.py#L4) 使用静态字典、权限集合和参数类型。单次问数内部串行，不同请求可并发 |
| 执行授权 | [tools/orchestrator.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/orchestrator.rs) 协调适用工具的审批、沙箱选择及被拒后的重试 | AskData 通过结构化 Plan、固定 SQL 表达式、服务端租户和只读事务限制能力。其他工具若新增副作用，仍需各自的授权与隔离 |
| 构造上下文 | [Codex Agent Loop](https://openai.com/index/unrolling-the-codex-agent-loop/) 介绍项目指令、历史、工具结果、MCP 和上下文压缩。[Skills](https://developers.openai.com/codex/skills/) 支持按需读取操作说明 | [openai.py](../src/askdata/agents/openai.py#L24) 固定业务指令，重放本次调用和有限观察。跨请求依靠上一份 Plan 与待澄清原句 |
| 用户交互 | [App Server 协议](https://developers.openai.com/codex/app-server/) 支持 thread/resume、turn/steer、turn/interrupt 以及 item 进度事件 | [api.py](../src/askdata/api.py#L100) 一问一答，任务结束才拿到轨迹。澄清结束当前运行，用户补充后重新开始 |
| 分工方式 | [Codex 子代理](https://developers.openai.com/codex/subagents/) 可将独立任务交给其他代理，汇总结果 | 当前是单决策器配确定性工作流。E2 依赖 E1，E3 的渠道来自 E2，分给三个代理仍须按顺序等待 |
| 最终答案 | [Codex Agent Loop](https://openai.com/index/unrolling-the-codex-agent-loop/) 描述模型可请求工具或给出最终响应 | [finish](../src/askdata/tools/retail.py#L66) 只接受证据编号，数字由程序组装，便于复算。代价是开放式解释能力有限 |

两者共享“决策、执行、反馈、继续或结束”的结构。区别最明显的地方是管理对象。Codex 需要管理长会话、可变工作区、外部进程和正在进行的用户交互。AskData 需要管理指标定义、时间窗口、可访问数据及每个数字的来源。即使移植 Codex 的会话层，也无法自动判断“华东销售额”是否被错误地回答成“全国订单量”。

<a id="roadmap"></a>
## 6. 缺口与实施顺序

以下是工程建议，尚未改动运行逻辑。假设近期目标仍是零售只读问数。

### 6.1 当前就值得做

1. **在 finish 之前检查答案是否切题。** 在业务层保存用户明确指定的指标、日期、过滤、排名和对比要求。用这些约束核对主 Plan，诊断场景允许先汇总再按指定维度拆。辅助查询记录父证据、下钻维度、取值与用途，核对时间窗、原有筛选及新增筛选的来源。保留合法的“销售额 → 抖音订单量”跨指标下钻。对不能可靠提取的意图优先澄清。若所有约束都照抄模型第一次给出的 Plan，仍然识别不了首次就选错指标的情况。
2. **补端到端评测。** 将上节三个反例写入循环测试，并给固定快照问句增加预期的状态、主计划、总值、分组变化合计、辅助证据关系和 SQL 次数。对自然语言允许不同的有效路径。用单独的可选评测，在获准外发的数据集上统计模型的正确率、澄清率、成本和延迟。
3. **按需求补统计能力。** 若高频需求是“各渠道环比”，优先提供每组本期、上期、差值、变化率，明确新增组、消失组、上期为零及排名依据。若主要需求是诊断，先补可复算的量价拆解。当前 aov 按支付人数计算，不能直接用“订单量 × 当前客单价”还原销售额。可以使用“支付人数 × 人均支付金额”，或新增“每单实付金额”后与订单量配对，并用未舍入数据校验总额。

### 6.2 接入真实数据前

| 触发条件 | 最小可用改造 | 验收重点 |
|---|---|---|
| 走出单机演示，面向多个用户 | 从已认证主体派生租户、工具权限、指标和数据范围。目录、工具执行、仓库查询和导出统一应用权限 | 两个租户并发查询互不影响。客户端改 previous、筛选或编号不能改变授权范围 |
| 展示真实数据或启用外部模型 | 按角色裁剪报告、SQL、绑定值、trace 和导出。定义可外发指标和最小样本量，保留脱敏审计 | 普通用户响应及错误轨迹均无未授权信息，未引用查询不会通过调试字段额外返回 |
| 数据随时更新或仓库查询昂贵 | 每次分析绑定数据版本或统一截止水位。传递 query_id、剩余时限、扫描预算与取消信号。按数据源设置只读权限 | 数据更新时多份证据仍基于同一版本，取消后仓库端确实停查。跨模型等待时避免长期占用数据库事务 |
| 远端模型承担线上流量 | 区分暂时性网络故障、参数错误、权限错误和业务拒绝。按剩余时间为幂等操作设置有限重试，记录每轮用量 | 遇到短暂故障可恢复，不重复产生证据，不静默更换策略，预算可追踪 |

### 6.3 出现具体需求后再借鉴 Codex

- **查询慢时做进度和取消。** 把已有 trace 拆成开始、完成、失败事件，用 SSE 展示步骤，增加按运行 ID 取消的接口。只停止前端等待无法中断工作线程。普通短问答无需双向 App Server 协议。
- **需要隔天续问时做持久会话。** 先保存受权限保护的计划、数据版本、澄清状态和证据引用，恢复时重新授权。长报告反复接近上下文限制时再做压缩，保留关键指标和证据编号。
- **出现独立查询时做受控并发。** 已拿到 E1 后的地区、渠道、品类拆解可以在同一数据版本下分别执行。先处理并发额度、证据编号和失败合并，再评估是否需要模型并行选工具。当前示例的关键路径几乎无法并行。
- **出现独立业务域或跨系统复用时再考虑 Skills、MCP 和子代理。** 一套固定零售目录可继续用 Python 工具注册表。新增渠道维度不需要引入第二个 Agent。接入营销、库存等系统时仍要逐个落实数据权限。
- **新增外发或写操作时补审批。** 普通授权内只读查询不必逐次人工确认。发邮件、共享报表、更改业务配置等动作应有目标、范围预览、确认、幂等与审计。只有需要执行外部代码时再评估进程沙箱。

**推荐第一个改动**是在 [tests/test_loop.py](../tests/test_loop.py) 加入“真实证据但答非所问”的失败用例，再在 [retail.py](../src/askdata/tools/retail.py#L66) 增加业务校验。保持 [harness/loop.py](../src/askdata/harness/loop.py) 对指标名称和 SQL 无感。这样既能直接提高问数质量，也保留通用循环的可复用性。

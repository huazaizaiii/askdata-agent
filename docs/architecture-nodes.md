# AskData Agent 项目架构与逐节点源码解析

[项目首页](../README.md) · [启动与数据](#startup) · [请求入口](#request) · [决策循环](#agent) · [业务工具](#tools) · [计算与存储](#data) · [反馈与返回](#response) · [实测与断点](#debug)

## 项目架构

这是一个单进程零售问数应用。网页和命令行共用 `Service.ask`。一次提问可以触发多轮决策，一轮决策选择一个工具，一次工具调用可以执行多条 SQL。图中的编号对应下文的源码节点，箭头标出调用或数据流向。

### 启动时创建哪些对象

```mermaid
flowchart LR
    A["01 启动入口"] -->|CLI 直接进入| B["02 runtime"]
    A -->|Web| F["06 FastAPI lifespan"]
    F --> B
    B -->|默认路径| C["03 seed"]
    C --> D["04 Warehouse"]
    B -->|指定 DB_PATH| D
    D --> S["07 Service"]
    B -->|选择一种| M["10 Offline 或 11 OpenAI"]
    M --> S
    S --> H["08 Harness"]
    S --> R["12 Registry"]
    R --> H
```

### 一次提问怎么推进

```mermaid
flowchart TD
    B["05 浏览器"] -->|POST /api/ask| A["06 FastAPI"]
    A --> S["07 Service.ask"]
    C["01 命令行"] --> S
    S --> H["08 Harness.run 新建 State"]
    H --> L["09 每轮决定一个动作"]
    L -->|离线| O["10 Offline.decide"]
    L -->|模型| M["11 OpenAI.decide"]
    O -->|Call| R["12 Registry 查找和校验"]
    M -->|Call| R
    R --> D["13 查目录"]
    R --> Q["14 指标查询"]
    R --> K["15 变化拆解"]
    R --> F["22 finish"]
    R --> X["23 clarify"]
    Q --> W["16–20 计算与存储"]
    K --> W
    D --> T["21 记录观察与证据"]
    W --> T
    R -.可恢复错误.-> T
    T -->|Turn 写进 history| L
    F -->|报告| U["24 页面展示或 CLI 输出"]
    X -->|补充问题| U
```

上图将工具返回到 Harness、Service 和入口的过程合并成一条返回路径。工具只返回 `Result`。HTTP 响应由 API 层创建，页面在请求完成后一次性拿到轨迹。预算耗尽和异常的退出路径见节点 09、21。

### 一次数据工具调用怎么计算

```mermaid
flowchart TD
    Q["14 measure"] -->|Plan| W["17 query"]
    C["15 split"] -->|源证据和维度| D["18 contribution"]
    P["16 指标目录与 Plan"] -.范围与口径.-> W
    P -.范围与口径.-> D
    W -->|展示行、必要的汇总和上期| B["19 compile_query"]
    D -->|本期和上期分组| B
    P -.可信表达式.-> B
    B -->|SQL 和参数交回工作流| E["20 只读事务内执行"]
    E -->|聚合行| V["17 汇总 或 18 对齐分组"]
    V -->|完整结果交回工具| T["21 观察与证据"]
```

`compile_query` 只生成语句。`query` 先打开事务，在内部 `fetch` 中编译并执行。`contribution` 先编译两条语句，再打开事务执行。图中展示的是数据依赖。

以下源码片段直接从项目文件提取，去掉了公共缩进。链接标注对应行号。贯穿全文的示例是“分析近7天华东销售额变化原因”，数据截止日为 2026-12-23。

<a id="startup"></a>
## 一、启动与数据准备

### 01　启动入口如何区分命令行和网页

**输入**为进程参数。**输出**为一份打印到标准输出的 JSON，或一个持续运行的 HTTP 服务。

[`__main__.py` L19–31](../src/askdata/__main__.py#L19)

```python
if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(query())
    else:
        import uvicorn

        uvicorn.run(
            "askdata.api:app",
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "47321")),
            access_log=False,
            proxy_headers=False,
        )
```

- [Makefile](../Makefile#L8) 设置 `PYTHONPATH=src`，`make start` 和 `make ask` 都调用 `python -m askdata`。有参数时，[query()](../src/askdata/__main__.py#L8) 用空格拼接问句，通过 `async with runtime()` 获取 Service，构造 `Ask` 并等待 `service.ask`。
- 无参数时，Uvicorn 加载 `askdata.api:app`，默认监听 `127.0.0.1:47321`。此时节点 06 的生命周期管理器调用节点 02。CLI 跳过中间件和请求 ID，当前命令行入口每次只提交一个问题。

### 02　runtime 如何装配依赖

**输入**为进程环境变量。**输出**为已绑定数据仓库和决策器的 `Service`。

[service.py L44–51](../src/askdata/service.py#L44)

```python
path = os.getenv("DB_PATH")
db = Path(path) if path else ROOT / "data/demo.sqlite"
if not path:
    seed(db)
store = Warehouse(db, "demo")
mode = os.getenv("PLANNER", "offline")
if mode in {"rules", "offline"}:
    yield Service(store, Offline(), "offline")
```

`DB_PATH` 未设置时走节点 03，否则直接打开指定的已有库。两条路径都为节点 04 指定租户 `demo`。`offline` 与兼容值 `rules` 都创建本地规则对象。

[模型分支](../src/askdata/service.py#L52) 检查 `OPENAI_API_KEY`，创建带认证头的 `httpx.AsyncClient`，超时参数为 20 秒，默认模型为 `gpt-4.1-mini`。`yield` 期间客户端可复用，退出上下文时关闭。未知模式、缺少必需密钥会导致启动失败。模式在启动时选定，用户问句不能切换它。

### 03　seed 如何构造演示订单

**输入**为数据库路径和可选截止日。**输出**为含 `orders` 表和索引的 SQLite 文件。

[warehouse/demo.py L12–18](../src/askdata/warehouse/demo.py#L12)

```python
def seed(path: Path, end: date | None = None):
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    end = end or datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)
    state = 20250628
```

[rows()](../src/askdata/warehouse/demo.py#L25) 从截止日向前覆盖 450 天，用固定种子生成买家、地区、渠道、品类、支付分和退款分。每天还生成一笔其他租户的高金额订单，便于发现漏掉租户条件的计算。默认截止日取北京时间前一天。

[建表与发布](../src/askdata/warehouse/demo.py#L42) 在临时文件创建 STRICT 表，批量插入后建立 `(tenant, paid_day)` 索引，再用硬链接让目标路径指向已生成的文件。已有库直接复用，因此重启服务不会自动把数据更新到昨天。

### 04　Warehouse 如何确定“今天”

**输入**为文件路径和租户。**输出**为保存 `path`、`tenant` 和 `coverage` 的仓库对象。

[warehouse/sqlite.py L12–20](../src/askdata/warehouse/sqlite.py#L12)

```python
with self.snapshot() as db:
    self.coverage = dict(
        db.execute(
            "SELECT min(paid_day) AS start,max(paid_day) AS end FROM orders WHERE tenant=?",
            (tenant,),
        ).fetchone()
    )
if not self.coverage["start"]:
    raise RuntimeError("当前租户没有可用数据。")
```

构造时调用节点 20 的只读事务，按租户查询最早、最晚支付日。本次 `coverage` 为 `2025-09-30` 至 `2026-12-23`，离线解析用结束日计算相对日期。没有该租户的数据就停止启动。这里仅缓存首尾日期，无法说明中间每天都有数据。运行期间外部更新订单表也不会自动重算这两个字段。

<a id="request"></a>
## 二、请求入口与上下文

### 05　浏览器如何提交一问和追问

**输入**来自 [HTML 表单](../public/index.html#L32)、示例按钮或历史记录。**输出**为发往 `/api/ask` 的 JSON。

[public/app.js L33–37](../public/app.js#L33)

```javascript
const response = await fetch('/api/ask', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ question, previous, pending: unresolved }),
});
```

[init()](../public/app.js#L374) 先请求 `/api/catalog`，填充指标、范围和运行模式，离线模式会自动执行第一条趋势示例。[表单提交](../public/app.js#L364) 传入当前问题、所选报告的计划和待补充原句。示例按钮直接调用 `ask(question)`，不附带历史。`busy` 防止同页重复提交。

| 请求字段 | 来源 | 生命周期 |
|---|---|---|
| `question` | 输入框或示例文本 | 本次问题 |
| `previous` | `present(item)` 保存的 `item.plan` | 最近选中的主计划，可由历史记录切换 |
| `pending` | 收到澄清时保存的原问句 | 下一次补充时带回，展示新报告时清空 |

没有值的字段在 `JSON.stringify` 时被省略。浏览器没有把历史报告、证据表或 SQL 发回给决策器。

### 06　FastAPI 负责哪些检查

**输入**为 HTTP 请求。**输出**为带 `X-Request-Id` 的响应。启动时 [lifespan](../src/askdata/api.py#L14) 把节点 02 产生的服务保存到 `app.state.service`。

[api.py L100–108](../src/askdata/api.py#L100)

```python
@api.post("/api/ask")
async def ask(req: Request, body: Ask):
    try:
        return {"id": req.state.id, **await api.state.service.ask(body)}
    except (Stopped, Rejected) as exc:
        return JSONResponse(
            {"id": req.state.id, "error": str(exc), "trace": getattr(exc, "trace", [])},
            status_code=getattr(exc, "status", 422),
        )
```

[protect](../src/askdata/api.py#L24) 先生成请求 ID。问数接口并发计数超过 8 时返回 429。有 Origin 时检查同源，POST 必须为 JSON，提供合法长度且不超过 8192 字节。`finally` 中释放计数。限制作用于当前应用实例。请求体字段校验失败由 [invalid](../src/askdata/api.py#L84) 返回 400。

[其他路由](../src/askdata/api.py#L91) 分别负责健康状态、公开业务目录和静态资源。浏览器加载目录不会触发 Agent 决策。`/healthz` 返回服务状态、版本和模式，不执行实时数据库探测。

### 07　Service 如何形成决策上下文

**输入**为 [Ask](../src/askdata/service.py#L19)，其中问题限 1–300 字符且至少有一个非空白字符。**输出**为带 `mode` 和指标目录 `version` 的业务结果。

[service.py L31–39](../src/askdata/service.py#L31)

```python
async def ask(self, req: Ask):
    context = {"coverage": self.store.coverage}
    if req.previous:
        req.previous.validate_range(self.store.coverage)
        context["previous"] = req.previous.model_dump()
    if req.pending:
        context["unresolved_question"] = req.pending
    outcome = await self.agent.run(req.question.strip(), context)
    return dict(**outcome, mode=self.mode, version=CATALOG["version"])
```

[构造函数](../src/askdata/service.py#L25) 先把模型、`build_registry(store)`、固定权限和预算传给 Harness。到达请求时，`previous` 已通过 Pydantic 类型检查，还需复核日期和排名。`pending` 进入 `unresolved_question`。客户端不能自行提交租户、工具权限或证据集合。

示例首问传给节点 08 的两个实参是去掉首尾空格的问句和 `{"coverage":{"start":"2025-09-30","end":"2026-12-23"}}`。问句此时尚未转换成 SQL。

<a id="agent"></a>
## 三、决策循环

### 08　Harness.run 如何隔离不同请求

**输入**为问题与上下文。**输出**为终止工具的业务结果，附加 `trace` 和 `usage`。

[harness/loop.py L35–49](../src/askdata/harness/loop.py#L35)

```python
async def run(self, question: str, context: dict) -> dict:
    state = State(question, context)
    try:
        async with asyncio.timeout(self.budget.seconds):
            outcome = await self._loop(state)
            return {
                **outcome,
                "trace": state.trace,
                "usage": {"turns": len(state.trace), "tokens": state.tokens},
            }
    except TimeoutError as exc:
        raise Stopped("本轮分析超时，请缩小查询范围。", 504, state.trace) from exc
    except Stopped as exc:
        exc.trace = state.trace
        raise
```

每次调用都创建新的 [State](../src/askdata/harness/contracts.py#L35)。`history`、`trace`、`evidence` 使用 `default_factory`，不会在实例间共享。两个并发用户都可能看到 E1，各自引用不同的内容。

| [数据契约](../src/askdata/harness/contracts.py#L9) | 谁写入 | 谁读取 |
|---|---|---|
| `Args` | 输入校验层生成，严格类型、冻结、禁止额外字段 | 对应工具 |
| `Call` | 决策器写工具名、参数和可选的协议数据 | Harness 调度，远端适配器重放 |
| `Tool` | 注册表绑定名称、参数类、执行函数、权限和终止标记 | Registry 和 Harness |
| `Result` | 工具写入 observation、artifact、terminal | 节点 21 决定存证或返回 |
| `Turn` | Harness 把非终止 Call 和观察配对 | 下一轮决策器 |
| `State` | 每次 run 新建，循环持续更新 | 当前请求的模型和工具 |

### 09　Harness._loop 怎样保证一轮只执行一个动作

**输入**为 State 和授权工具。**输出**为终止结果，或一次反馈后进入下一轮。

[harness/loop.py L51–61](../src/askdata/harness/loop.py#L51)

```python
async def _loop(self, state: State) -> dict:
    errors = 0
    seen = set()
    schemas = self.registry.schemas(self.permissions)
    for index in range(1, self.budget.turns + 1):
        started = time.monotonic()
        call = await self.model.decide(state, schemas)
        decided = time.monotonic()
        state.tokens += call.tokens
        if state.tokens > self.budget.tokens:
            raise Stopped("模型消耗已超过本轮预算。", 429)
```

`schemas` 在一次运行开始时生成一次。每轮只等待一个 `Call`，然后累计 token，记录决策耗时，再交给节点 12。`await tool.execute` 完成后才进入下一轮，同一次问数的动作按顺序执行。不同请求可以并发。

[Budget 默认值](../src/askdata/harness/loop.py#L12) 与 [异常分支](../src/askdata/harness/loop.py#L86) 决定失败时谁还能继续。

| 触发条件 | 处理 |
|---|---|
| 总耗时超过 60 秒 | `run` 转成 504，并附已记录轨迹 |
| 9 轮包含终止轮仍未结束，或累计 token 超过 48,000 | 429。token 在模型返回后检查，当次消耗已经发生 |
| 工具等待超过 4 秒、参数不合规、业务拒绝 | 形成错误观察。累计第 3 次错误停止，默认 422 |
| 非终止观察序列化后超过 6,000 字节 | 拒绝该结果，发生在附加证据编号之前 |
| 工具声明与返回的 terminal 不一致 | 抛出 RuntimeError，HTTP 层按服务异常处理 |

### 10　Offline 如何把中文问题变成逐轮动作

**输入**为 `state.question`、`state.context` 和 `state.history`。**输出**为单个 `Call`。每轮都会重新解析问句，再按历史分支选择动作。

1. [period](../src/askdata/agents/offline.py#L29) 处理绝对日期、近 N 天、自然周月。没有日期时优先沿用有效追问的时间窗，否则默认近 30 天。
2. [parse](../src/askdata/agents/offline.py#L59) 去掉空格和部分标点，检查词表之外的残留内容，按别名识别指标。匹配“那”“改”“呢”等追问特征后才继承旧计划。
3. [分组、筛选与排名](../src/askdata/agents/offline.py#L72) 分别解析。“华东地区”会被识别为地区筛选。“销售额变化”默认按日，“销售额变化原因”触发诊断并打开环比。
4. [decide](../src/askdata/agents/offline.py#L119) 在补充内容恰好命中指标别名时合并待澄清原句。解析不通过时返回 `clarify`。诊断首轮强制查 `total`，原先指定的拆解维度在下一轮重新解析得到。

[agents/offline.py L145–155](../src/askdata/agents/offline.py#L145)

```python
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
```

有两期数值且不同才拆解。用户指定了可用维度就用它，否则按渠道、地区、品类的次序选择第一个未筛选维度。销售额诊断还有一次条件下钻。

[agents/offline.py L156–161](../src/askdata/agents/offline.py#L156)

```python
if turns[-1].call.name == "contribution" and plan.metric == "revenue":
    # Investigate order volume only for the segment identified by actual evidence.
    lead = last["items"][0]
    if lead["current"] and lead["previous"]:
        args = {**root["plan"], last["dimension"]: lead["label"], "metric": "orders"}
        return Call("query_metric", args)
```

本例 `root["plan"]` 保留华东和日期，`last["dimension"]` 是 `channel`，`lead["label"]` 是小程序。动态键写入 `channel="小程序"` 后，指标换成订单量。首组任一期为零时跳过这步。已有工具错误会触发澄清，其余路径进入 `finish`。

### 11　OpenAI 如何接替离线决策器

**输入**为同一 State 和授权工具 Schema。**输出**仍是 Call。`runtime` 只装配两种决策器中的一种，模型模式不会先跑离线解析。

[agents/openai.py L33–41](../src/askdata/agents/openai.py#L33)

```python
for turn in state.history:
    items.extend(turn.call.wire)
    items.append(
        {
            "type": "function_call_output",
            "call_id": turn.call.call_id,
            "output": json.dumps(turn.observation, ensure_ascii=False),
        }
    )
```

[首次调用](../src/askdata/agents/openai.py#L24) 用 JSON 序列化本次问题和上下文。后续按 Turn 顺序重放原始模型输出项 `wire`，再用相同 `call_id` 关联 `function_call_output`。远端接收工具观察，完整的 SQL 和未截断报告保留在宿主。进程内的 Model 接口本身仍收到整个 State。

[请求配置](../src/askdata/agents/openai.py#L43) 使用 `/v1/responses`、`store=False`、`tool_choice="required"`、`parallel_tool_calls=False`，单次输出上限 1,400 tokens。[响应解析](../src/askdata/agents/openai.py#L57) 要求 completed 且恰有一个函数调用，将参数字符串解析为字典，保留原始输出和用量。捕获到 HTTP 或解析错误时抛出 502，不会切换到离线规则。

### 12　Registry 与 Harness 怎样共同完成调度

**输入**为工具名、参数和权限集合。**输出**为具体执行函数产生的 Result，或由循环处理的错误。

[harness/registry.py L10–14](../src/askdata/harness/registry.py#L10)

```python
def resolve(self, name: str, permissions: frozenset[str]) -> Tool:
    tool = self._tools.get(name)
    if tool is None or tool.permission not in permissions:
        raise Rejected("工具不可用，请从本轮授权列表选择。")
    return tool
```

[build_registry](../src/askdata/tools/retail.py#L110) 把五个内部函数注册为 Tool。闭包捕获启动时的 `store`，模型不用传连接信息。Registry 用名称建字典并拒绝重名。[schemas](../src/askdata/harness/registry.py#L16) 先过滤权限，利用参数类生成严格 JSON Schema。调用时 `resolve` 再校验一次。

[harness/loop.py L69–77](../src/askdata/harness/loop.py#L69)

```python
tool = self.registry.resolve(call.name, self.permissions)
args = tool.arguments.model_validate(call.arguments)
identity = (tool.name, json.dumps(args.model_dump(), sort_keys=True))
if identity in seen:
    raise Rejected("已执行相同调用，请使用已有证据，改用不同参数或结束。")
seen.add(identity)
event["args"] = args.model_dump()
async with asyncio.timeout(self.budget.tool_seconds):
    result = await tool.execute(args, state)
```

`model_validate` 把参数字典变成工具要求的类型。对字段排序后，同样的键值即使顺序不同也有同样的调用标识。`seen.add` 位于实际执行之前，所以超时或业务拒绝后原样重试会被拦截。类型校验阶段就失败的参数没有进入 seen。

<a id="tools"></a>
## 四、三个产生观察的工具

| 注册名 | 处理函数 | 参数类型 | 权限 | 能否正常结束本次运行 |
|---|---|---|---|---|
| describe_catalog | describe | Empty | metadata | 否 |
| query_metric | measure | Plan | aggregate | 否 |
| contribution | split | Breakdown | aggregate | 否 |
| finish | finish | Finish | respond | 是，见 22 |
| clarify | clarify | Clarify | respond | 是，见 23 |

### 13　describe_catalog 给决策器哪些信息

**输入**为空对象。**输出**为业务目录和数据范围。

[tools/retail.py L33–34](../src/askdata/tools/retail.py#L33)

```python
async def describe(args, state):
    return Result({"catalog": CATALOG, "coverage": store.coverage})
```

`CATALOG` 公开指标名称、单位、口径、别名、分组和可选值。[目录推导式](../src/askdata/semantic/catalog.py#L63) 跳过底层 SQL 表达式。`store.coverage` 已由节点 04 缓存，无需再查库。没有 artifact，节点 21 只写入历史，不生成 E 编号。浏览器的 `GET /api/catalog` 直接读相同的数据，额外返回运行模式。

### 14　query_metric 如何把一次数据库工作流包装成工具

**输入**为校验过类型的 Plan。**输出**分为给决策器的观察与完整的 metric 报告。

[tools/retail.py L36–49](../src/askdata/tools/retail.py#L36)

```python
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
```

`asyncio.to_thread` 把同步节点 17 放到工作线程，事件循环可以继续处理其他请求。`rows[:10]` 只影响观察，`report` 仍包含完整的本次展示行、对比日期和 SQL。30 天趋势可给页面返回 30 行，决策器仅看到前 10 行和截断标记。若计划指定前 3 名，数据库已经执行 LIMIT，完整报告也只含 3 条排名行。

### 15　contribution 如何引用已有结果

**输入**为 `{"source":"E1","dimension":"channel"}`。**输出**为分组增减观察和带源编号的 contribution 证据。

[tools/retail.py L51–55](../src/askdata/tools/retail.py#L51)

```python
async def split(args: Breakdown, state: State):
    base = state.evidence.get(args.source)
    if not base or base["kind"] != "metric":
        raise Rejected("请引用本轮已成功的指标查询编号。")
    data = await asyncio.to_thread(contribution, store, base, args.dimension)
```

[Breakdown](../src/askdata/tools/retail.py#L18) 把维度限制为地区、渠道或品类。`split` 从当前 State 找主指标，拒绝不存在的编号和其他贡献证据。节点 18 读取真实的基准计划与汇总，调用方不能提交自算的增减额。[包装返回值](../src/askdata/tools/retail.py#L56) 时，观察含来源、维度、净变化及分组，完整结果另外保留 SQL 和摘要。

<a id="data"></a>
## 五、指标、工作流与 SQLite

### 16　Plan 如何限制能查什么

**输入**为查询参数字典。**输出**为字段类型合法的 Plan。业务范围由调用方显式调用 `validate_range` 检查。

[semantic/catalog.py L74–83](../src/askdata/semantic/catalog.py#L74)

```python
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
```

[METRICS](../src/askdata/semantic/catalog.py#L5) 将名称、单位、定义、聚合表达式和别名放在同一目录。`Literal[*METRICS]` 从字典键生成允许的指标集合。三个筛选和 top 的类型允许空值，但没有默认值，构造计划时仍需提供这些键。`tenant` 与自由 SQL 均未声明。

| 指标 | 实际口径 | 可按分类拆解增减额 |
|---|---|---|
| revenue | 实付分合计除以 100，含后来退款的订单 | 可 |
| orders | 订单行数，依赖一单一行 | 可 |
| refunds | 按支付日归属的退款分合计除以 100 | 可 |
| buyers | 时间窗与分组内按买家 ID 去重 | 否 |
| aov | 销售额除以去重支付人数，保留两位小数 | 否 |
| refundRate | 退款金额除以实付金额再乘 100，保留两位小数 | 否 |

[validate_range](../src/askdata/semantic/catalog.py#L85) 要求规范日期、首尾合计 1–366 天、两期均在覆盖范围内。Top N 仅限分类分组且在 1–50 之间。[prior](../src/askdata/semantic/catalog.py#L105) 取开始日前一天作为对比结束日，再向前移相同的日期差。[filters](../src/askdata/semantic/catalog.py#L114) 只保留有值的分类字段。

本次首轮真实工具参数如下。`compare` 来自诊断意图，`region` 来自“华东”。

```json
{
  "metric": "revenue", "group": "total",
  "start": "2026-12-17", "end": "2026-12-23",
  "region": "华东", "channel": null, "category": null,
  "top": null, "compare": true
}
```

### 17　query 与 summarize 怎样计算主结果

**输入**为 Warehouse 和 Plan。**输出**为 `plan / rows / summary / statements / comparison`。

[workflows/query.py L40–53](../src/askdata/workflows/query.py#L40)

```python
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
```

`fetch` 捕获连接、计划和语句列表，记录编译结果后再执行。总量查询复用当期行，分组查询单独重算总量。打开环比后再多查一次上期总量。于是汇总需 1 或 2 条 SQL，分组需 2 或 3 条。

[summarize](../src/askdata/workflows/query.py#L14) 只在本期有定义、上期有值且非零时计算相对增幅。空订单、分母为零、上期无基数各有单独文案。分组最高值从展示行选择。普通分组查询的环比针对总量，不逐行计算。

例如“近7天华东各渠道销售额前3，环比”只显示合计 37,763.67 元的三行，但汇总重新覆盖华东全部渠道，仍为 57,264.46 元。支付人数同样需要重算，五个渠道各自去重后合计 241 人次，整个窗口去重后只有 229 人。

### 18　contribution 如何定位变化最大的分组

**输入**为仓库、节点 15 找到的主指标证据和目标维度。**输出**为 `dimension / net / items / text / statements`。

[前置条件](../src/askdata/workflows/contribution.py#L7) 要求源计划为启用对比的可加指标汇总，目标维度未被筛选，两期都有值。复制源计划时仅修改分组，保留华东和时间窗。两条 SQL 分别计算本期和上期的各渠道值，按标签建字典。

[workflows/contribution.py L23–36](../src/askdata/workflows/contribution.py#L23)

```python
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
```

用标签并集避免丢掉只在一期出现的渠道，缺失值补零。变化额相加后按两位小数核对总差。整体上升时把增额最大的一组放在首位，下降时把降额最大的一组放在首位。

本例小程序增加 6,724.27 元，线下门店增加 112.87 元，另外三个渠道共减少 4,567.46 元，合计增加 2,269.68 元。节点 10 读取首组决定下钻目标。这个计算能定位变化发生在哪些渠道，不能单凭它证明促销或流量是原因。

### 19　compile_query 如何生成 SQL

**输入**为 Plan、服务端租户以及 `total`、`prior` 两个开关。**输出**为 `{"sql": ..., "params": [...]}`。

[semantic/compiler.py L13–22](../src/askdata/semantic/compiler.py#L13)

```python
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
```

[group 和 metric 表达式](../src/askdata/semantic/compiler.py#L23) 分别取自 `GROUP_SQL`、`METRICS`。租户、起止日、筛选值和 LIMIT 通过占位符绑定。时间按标签升序，分类按值降序再按标签升序。汇总用 `HAVING COUNT(*) > 0` 排除无订单的聚合行。

以 E2 本期查询为例，以下是实际返回的 SQL 与参数。上期复用语句结构，将日期换成 12 月 10 日至 16 日。

```sql
SELECT channel AS label, SUM(paid_cents)/100.0 AS value, COUNT(*) AS samples
FROM orders WHERE tenant = ? AND paid_day BETWEEN ? AND ? AND region = ?
GROUP BY 1 ORDER BY value DESC, label ASC LIMIT ?
```

```json
["demo", "2026-12-17", "2026-12-23", "华东", 366]
```

这里的 366 为非汇总、未指定排名时的最大行数。一个查询窗口只有 7 天也会使用这个默认行数上限。

### 20　Warehouse.snapshot 怎样控制连接和事务

**输入**为节点 04 保存的路径。**输出**为上下文管理器临时交给工作流的 SQLite 连接。

[warehouse/sqlite.py L22–38](../src/askdata/warehouse/sqlite.py#L22)

```python
@contextmanager
def snapshot(self):
    with closing(
        sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        deadline = time.monotonic() + 2
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        try:
            yield db
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_INTERRUPT, sqlite3.SQLITE_BUSY):
                raise Rejected("数据库超时，请缩小查询范围。") from exc
            raise
```

URI 以只读模式打开文件，连接再开启 `query_only`，关闭 `trusted_schema`。`sqlite3.Row` 允许工作流按名称读取字段。锁等待为 1 秒，每 1,000 条虚拟机指令检查约 2 秒的截止时间。工作流内的 SQLITE_INTERRUPT 和 SQLITE_BUSY 会被[转换为 Rejected](../src/askdata/warehouse/sqlite.py#L35)。

`closing` 在退出时关闭连接。E1 两条语句共享一个事务，E2 和 E3 各自另开事务。分析动态数据时，三份证据可能对应不同版本。工具等待超时也不会强行杀死工作线程，因而数据库自己的中断检查仍然有用。

<a id="response"></a>
## 六、反馈、终止与展示

### 21　Harness 怎么把上一次结果交给下一次决策

**输入**为 Result 和当前事件。**输出**为新 Turn 或终止工具的 artifact。

[harness/loop.py L101–113](../src/askdata/harness/loop.py#L101)

```python
event["ms"] = round((time.monotonic() - decided) * 1000, 2)
if result.terminal:
    event["status"] = "completed"
    return result.artifact
observation = dict(result.observation)
if result.artifact is not None:
    ref = f"E{len(state.evidence)+1}"
    state.evidence[ref] = result.artifact
    observation["ref"] = ref
event.update(status="error" if "error" in event else "ok", observation=observation)
if errors > self.budget.errors:
    raise Stopped("多次调用未成功，请补充时间、指标或分组。")
state.history.append(Turn(call, observation))
```

先检查终止标记，终止轮写入 trace 并直接返回。普通工具有完整产物时，运行时生成 E1、E2 等引用，将完整报告放入 `evidence`，仅把编号附在观察上。无产物时只记录观察。错误在[异常分支](../src/askdata/harness/loop.py#L86) 转换成 `{"error": ...}`，超过错误预算时最后一次事件仍在轨迹中，但不会进入下一轮历史。

| 华东销售额诊断执行后 | history 长度 | evidence 键 | trace 长度 |
|---|---:|---|---:|
| 查两期总额 | 1 | E1 | 1 |
| 拆解渠道 | 2 | E1、E2 | 2 |
| 查询小程序订单量 | 3 | E1、E2、E3 | 3 |
| finish 返回 | 3 | E1、E2、E3 | 4 |

这三份状态用途不同。`history` 决定下轮看到的调用和反馈，`evidence` 用于取回完整计算结果，`trace` 记录参数、状态和耗时。查目录也会增加历史，却不会分配证据编号。

### 22　finish 如何核验引用并生成回答

**输入**为 `{"primary":"E1","supporting":["E2","E3"]}`。**输出**为 `terminal=True` 的 completed 报告。

[tools/retail.py L66–72](../src/askdata/tools/retail.py#L66)

```python
async def finish(args: Finish, state: State):
    refs = [args.primary, *args.supporting]
    if len(set(refs)) != len(refs) or any(r not in state.evidence for r in refs):
        raise Rejected("仅能引用本轮已经产生的不同证据编号。")
    primary = state.evidence[args.primary]
    if primary["kind"] != "metric":
        raise Rejected("请选择指标查询作为主证据。")
```

[Finish 参数类](../src/askdata/tools/retail.py#L23) 限制补充证据最多五条。[辅助证据检查](../src/askdata/tools/retail.py#L74) 要求贡献证据的 source 指向当前主证据。若补充的是另一份指标查询，则拼上日期、筛选、分组和摘要。因此 E3 能在报告里明确写出“华东、小程序、订单量”。

[结果组装](../src/askdata/tools/retail.py#L86) 复制主报告，替换摘要，添加 citations 和 evidence。`statements` 遍历本次所有已存证据，可能包含未被最终引用的查询。程序核验编号存在和贡献来源，并未全面检查主计划与用户意图是否一致，普通辅助指标也没有强制的父子范围约束。

### 23　clarify 为什么会结束当前请求

**输入**为 1–240 字符的补充问题。**输出**为终止结果，业务状态为 `clarification`。

[tools/retail.py L107–108](../src/askdata/tools/retail.py#L107)

```python
async def clarify(args: Clarify, state: State):
    return Result({}, {"status": "clarification", "question": args.question}, True)
```

例如用户仅问“近7天华东”，离线规则缺少指标，立即返回澄清，业务 SQL 为零条。追踪事件标为 completed，表示工具执行完成。页面依据顶层 `status` 识别需要补充的业务状态。

[前端处理](../public/app.js#L44) 隐藏报告并保存原问句。补充“订单量”后，页面提交 `{"question":"订单量","pending":"近7天华东"}`，节点 07 新建上下文，节点 10 合并两个片段。新请求重新生成 E1，结果为 244 单。

### 24　结果如何回到页面和命令行

**输入**为终止工具的结果。节点 08 追加 trace 和 usage，节点 07 追加 mode 和 version，HTTP 路由再追加 id。**输出**为一份 CLI JSON 或页面里的主数字、图表、证据和执行记录。

[public/app.js L103–107](../public/app.js#L103)

```javascript
  $('#download').disabled = !rows.length;
  const chartable = rows.some((row) => row.value != null) && plan.group !== 'total';
  $('[data-view=chart]').disabled = !chartable;
  view(current.citations.length > 1 ? 'evidence' : chartable ? 'chart' : 'table');
}
```

| 页面功能 | 读取的字段 | 源码 |
|---|---|---|
| 主数字、对比期和摘要 | `summary`、`plan`、`comparison` | [present](../public/app.js#L65) |
| 表格和 CSV | 主查询 `rows`，不包含辅助证据明细 | [tabular](../public/app.js#L108) · [download](../public/app.js#L353) |
| SQL | `statements[].ref / sql / params` | [view 的 SQL 分支](../public/app.js#L127) |
| 执行过程 | `usage`、`trace` 中的参数、观察和两段耗时 | [trace 分支](../public/app.js#L136) |
| 证据 | 按 `citations` 顺序读取 `evidence`，展示两期分组差值 | [evidence 分支](../public/app.js#L178) |
| 图表 | 日、月按结果行顺序画 SVG 折线，分类画条形图 | [chart](../public/app.js#L207) · [样式](../public/app.css#L257) |

[历史记录](../public/app.js#L54) 只在页面内存保留最近 20 份完成报告。切换历史会改变下一问的 `previous`。[清除上下文](../public/app.js#L343) 重置 context 和 pending 并隐藏报告，已有历史仍能打开。CLI 在节点 01 直接打印 Service 结果，没有浏览器保存的上下文。

<a id="debug"></a>
## 七、沿一次真实请求打断点

在项目根目录执行以下命令。示例使用项目现有的演示库。日期与金额取决于该库的快照。

```bash
PLANNER=offline DB_PATH=data/demo.sqlite make ask Q='分析近7天华东销售额变化原因'
```

| 轮次 | 决策与调用 | 业务 SQL | 观察或终止结果 |
|---|---|---:|---|
| 1 | 10 → 12 → 14 → 17 → 21 | 2 | E1，54,994.78 元增至 57,264.46 元，增长 4.13% |
| 2 | 10 → 12 → 15 → 18 → 21 | 2 | E2，净增 2,269.68 元，小程序增额最大 |
| 3 | 10 → 12 → 14 → 17 → 21 | 2 | E3，华东小程序订单量从 36 单增至 62 单 |
| 4 | 10 → 12 → 22 → 21 → 24 | 0 | 引用 E1、E2、E3，完成报告 |

表中省略每轮共用的节点 09，以及数据工作流依赖的节点 16、19、20。启动时读取日期范围的 SQL 另计。若只问“近7天华东销售额环比”，首轮仍查两期总额，第二轮直接 finish。若问“分析近7天华东退款率变化原因”，第一轮就 clarify，因为退款率不可加。

**排查顺序**取决于症状。

1. **查错范围**。在 [offline.py L115](../src/askdata/agents/offline.py#L115) 对照 question、previous 和 plan。复现“所有渠道”和“全部渠道”差异时，先检查筛选继承与排名继承的两个条件，详见[追问对照实验](source-analysis.md)。
2. **执行了意外工具**。在 [loop.py L69](../src/askdata/harness/loop.py#L69) 检查 call.name 和 call.arguments，核对 [offline.py L158](../src/askdata/agents/offline.py#L158) 的 lead 或 [openai.py L63](../src/askdata/agents/openai.py#L63) 的 chosen。
3. **金额不符合预期**。在 [query.py L48](../src/askdata/workflows/query.py#L48) 查看 stmt，在 [contribution.py L33](../src/askdata/workflows/contribution.py#L33) 查看 items 与 net。先确认统计范围，再核对聚合表达式。
4. **结果丢失或引用错位**。在 [loop.py L108](../src/askdata/harness/loop.py#L108) 核查 ref，在 [retail.py L86](../src/askdata/tools/retail.py#L86) 核查 refs、primary 与 notes，最后对照 [app.js L106](../public/app.js#L106) 的展示分支。

### 项目外围与验证边界

- [Makefile](../Makefile) 提供安装、启动、单问、测试和评测目标。[Dockerfile](../Dockerfile) 将项目打包成非 root 服务，[compose.yaml](../compose.yaml) 把演示数据映射到独立卷，默认仅通过本机端口 47321 暴露服务。
- [CI 模板](../ci/github-actions.yml.example) 启用后执行安装、`make verify` 和 Compose 配置检查。开发环境下 `make verify` 先运行 [数据测试](../tests/test_data.py)、[接口测试](../tests/test_api.py)、[完整报告回归](../tests/test_reports.py) 和 [循环与模型协议测试](../tests/test_loop.py) 所在的 tests 集合，再运行 [离线解析评测](../evals/test_questions.py)。
- 本次使用本地演示库验证离线链路。远端分支依据源代码及 [MockTransport 测试](../tests/test_loop.py#L39) 解析，未向真实模型发请求。浏览器展示逻辑和容器配置按源码解读。

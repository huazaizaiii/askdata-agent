# 问数架构与职责

[首页](../README.md) · [代码走读](walkthrough.md) · [部署配置](operations.md)

## 目录与依赖方向

![浏览器和命令行共用运行循环。决策器、工具和只读数据层分别负责选择、执行和查询。](diagrams/architecture.svg)

仓库使用 [Python Packaging User Guide 描述的 src 布局](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)。应用代码位于 `src/askdata`，`tests` 运行行为测试，`evals` 单独维护中文问句。部署单元是一个进程，应用内部模块通过函数调用协作。启用 OpenAI 后，决策适配器通过 HTTP 请求外部 Responses API。

| 改动目标 | 应修改的模块 | 需要保留的边界 |
|---|---|---|
| 增加决策方式 | [agents](../src/askdata/agents) 和 [runtime](../src/askdata/service.py) | 实现 `Model.decide`，不在策略内执行数据库操作 |
| 新增分析工具 | [tools](../src/askdata/tools/retail.py) 与 [workflows](../src/askdata/workflows) | 注册参数模型、权限和终止标志。通用循环无需认识具体指标 |
| 调整指标口径 | [semantic](../src/askdata/semantic) | 在目录和编译器集中定义表达式。用固定快照验证汇总、分组和排名 |
| 替换数据源 | [warehouse](../src/askdata/warehouse) 和 [查询工作流](../src/askdata/workflows/query.py) | 当前工作流引用具体的 SQLite Warehouse。切换数据库时还要检查 SQL 方言和事务语义 |

**部署边界。** [API](../src/askdata/api.py) 从仓库根目录读取 `public/`，默认演示库也在根目录下。现有 Makefile 和 Dockerfile 配套使用这套目录。若将来发布可独立安装的 wheel，需要打包页面资源、单独配置可写数据目录，并在仓库外验证安装结果。

## 决策循环与查询工作流的边界

[完整执行流程](diagrams/flow.svg) · [一次离线问数的四轮调用](diagrams/example.svg) · [逐轮源码解析](architecture-nodes.md)

[Harness.run](../src/askdata/harness/loop.py) 为每次请求创建独立的 State。历史记录用于决策，证据字典用于核对引用，trace 记录各轮参数、耗时和状态。工具返回非终止结果时，观察上限为 6,000 字节。循环最多容许两次可修正错误，第三次会停止。整次运行另有 9 轮、60 秒和 48,000 token 的默认预算。

v1 的模型只负责翻译一份计划。v2 把单次查询收进 `query_metric`，并把下一步决策交还给模型。模型可以先查看目录、直接问数、基于观察拆解、纠正参数、继续查询、请求澄清或选择结束。每一次选择都要经过 Harness 的授权和预算检查。离线适配器用确定性规则实现相同接口，便于在没有密钥时检查工具和运行循环。

```mermaid
flowchart TD
    U[网页 / CLI] --> A[Service 验证上下文]
    A --> S[新建本次 State]
    S --> D[Agent 选择一个工具]
    D --> H[Harness 检查轮数、授权、参数、重复调用]
    H --> R{工具注册表}
    R --> M[describe_catalog]
    R --> Q[query_metric]
    R --> C[contribution]
    Q --> W[确定性工作流]
    C --> W
    W --> V[业务校验和参数化 SQL]
    V --> DB[(SQLite 只读快照)]
    DB --> E[保留完整证据，生成有限观察]
    M --> O[Observation]
    E --> O
    H -->|可修正错误| O
    O --> D
    R --> F[finish 核查证据引用]
    R --> X[clarify 请求补充]
    H -->|超出预算| B[停止]
    F --> U
    X --> U
```

## 设计依据

- [OpenAI Agents SDK 运行循环](https://openai.github.io/openai-agents-python/running_agents/) 提供模型调用、工具执行、结果回传与终止条件的参考。本项目用少量 Python 实现通用运行循环，便于单独阅读和测试。
- [OpenAI Function Calling](https://developers.openai.com/api/docs/guides/function-calling) 描述工具定义、调用编号和结果回传。此处每轮只接受一个调用，保留原始输出项和对应 call_id，采用无服务端会话依赖的请求方式。
- [Snowflake Semantic Views](https://docs.snowflake.com/en/user-guide/views-semantic/overview) 展示了业务维度和指标与物理数据的映射。本项目用版本化目录封装六个零售指标。
- [OWASP SQL 防护指南](https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html) 提供绑定值、标识符白名单和最小权限的设计依据。系统没有向模型开放任意 SQL 工具。

这些是公开实践的组合。项目未依赖特定 Agent 框架，也没有统一行业认证。

## 权限、上下文与数据流

| 模块 | 运行契约 | 约束 |
|---|---|---|
| [Service](../src/askdata/service.py) | HTTP 和 CLI 共用入口 | 服务端指定租户及权限。用户不能提交权限、SQL 或证据 |
| [Registry](../src/askdata/harness/registry.py) | 从参数模型生成 JSON Schema | 先过滤展示列表，执行时再校验权限。注册时拒绝重名 |
| [Harness](../src/askdata/harness/loop.py) | `Model.decide(State, schemas) → Call` | 运行时仅负责调用协议。新增工具不需要修改循环 |
| [OpenAI](../src/askdata/agents/openai.py) | 发送授权 schema、用户问题、上下文、已有调用与观察 | 只向模型反馈受限数据。模型异常返回 502，不自动降级 |
| [Retail](../src/askdata/tools/retail.py) | `execute(Args, State) → Result` | 模型观察与完整结果分离。终止工具需要注册为 terminal |
| [Warehouse](../src/askdata/warehouse/sqlite.py) | 一个工作流内复用只读事务 | 数据库按租户过滤，绑定参数、限制扫描时间、禁用写入 |

每次运行独立生成 State，包含问题、已验证上下文、Turn 列表、证据表、轨迹和 Token 计数。Turn 保存调用与观察，证据表保存完整聚合结果及 SQL。OpenAI 适配器仅序列化有限观察与模型返回项。浏览器保留至多 20 条结果，下一次只提交上一轮计划和可选待澄清问题。不同请求不共享证据编号。完整轨迹会返回给本机使用者，应用日志记录请求 ID、状态、耗时。

## 五个工具

| 工具 | 输入 | 观察与副作用 |
|---|---|---|
| describe_catalog | 空对象 | 可用范围、口径、维度值，无查询证据 |
| query_metric | 指标、分组、日期、筛选、排名、对比开关 | 查询明细聚合、必要时重算总量和上期。模型看到摘要及前 10 行，服务端保留最多 366 行 |
| contribution | 已有汇总环比证据、未筛选维度 | 对齐两期分组，缺失组按零处理，校验各组变化之和与总体变化一致。支持销售额、退款金额、订单量 |
| finish | 主证据和最多五条补充证据 | 拒绝伪造、重复引用和错配的贡献证据。由程序从已执行的结果生成最终数字 |
| clarify | 一条补充问题 | 返回 clarification 状态，终止当前调用，前端允许继续补充 |

## 运行约束

默认最多 9 轮决策，含终止轮。整体截止时间 60 秒，远端 HTTP 超时参数 20 秒，每工具等待最多 4 秒。SQLite 通过进度回调检查约 2 秒的执行时限，锁等待为 1 秒。异步取消不会强行杀死运行中的工作线程，数据库自身的中断机制仍然必要。

工具观察上限为 6000 个 UTF-8 字节。允许两次可恢复工具错误，第三次终止。相同工具和规范化参数的调用在一次运行内只执行一次。模型每轮输出上限 1400 Token，累计 usage 超过 48000 后不再执行工具。这是响应后检查，不能保证最后一次调用不超支。预算配置见 [Budget](../src/askdata/harness/loop.py)。

## 何时扩展

业务上新增一个可计算指标时同步更新指标目录、口径版本、离线解析、测试和评测。新增独立能力时实现 Args、异步执行函数和受限观察，注册 Tool 并选择权限。涉及写操作时还需要独立授权、用户确认、幂等和审计。当前项目只提供读能力。

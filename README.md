# AskData Agent · 可追溯的零售问数助手

用中文查询零售数据，沿着变化继续追问。每份报告都能展开查看**查询计划、SQL、分组证据和逐轮调用记录**。默认使用合成订单和离线策略，无需模型密钥。

[系统架构](#系统架构) · [快速启动](#快速启动) · [执行流程](#执行流程) · [代码导航](#代码导航) · [测试与评测](#测试与评测) · [逐轮源码解析](docs/architecture-nodes.md) · [全部文档](docs/README.md)

## 系统架构

![网页与 CLI 共用 Service。Harness 请求决策、校验工具调用并保存证据，查询工具通过只读事务访问 SQLite。](docs/diagrams/architecture.svg)

**网页和命令行共用一套问数逻辑。** 网页通过 [FastAPI](src/askdata/api.py) 调用 `POST /api/ask`，命令行直接进入 [Service](src/askdata/service.py)。Service 按配置选择离线策略或 OpenAI 适配器。只有后者需要访问外部模型服务。

[工具注册表](src/askdata/harness/registry.py) 按权限提供工具说明。决策器每轮选择一次调用，运行循环负责执行。查询结果分成两份，精简观察供下一轮决策使用，完整证据保存在本次请求的状态中，供报告引用。

| 要解决的问题 | 代码中的做法 |
|---|---|
| 谁控制一次运行？ | [Harness](src/askdata/harness/loop.py) 逐轮检查权限、参数、重复调用和预算。默认最多 9 轮、60 秒，单工具等待 4 秒。 |
| 用户能执行任意 SQL 吗？ | [Plan](src/askdata/semantic/catalog.py) 限制指标与维度，[编译器](src/askdata/semantic/compiler.py) 选择表达式并绑定参数。模型无法直接提交 SQL。 |
| 如何复核结论？ | [指标查询](src/askdata/workflows/query.py) 单独计算全量汇总，[贡献拆解](src/askdata/workflows/contribution.py) 核对各组增减额。[finish](src/askdata/tools/retail.py#L66) 根据引用生成报告。模型每次最多看到前 10 行指标观察，完整聚合结果与 SQL 留在应用端。 |

[架构分层与维护边界](docs/architecture.md#目录与依赖方向) · [五个工具的输入与输出](docs/architecture.md#五个工具)

## 快速启动

默认使用本地规则和 SQLite，不需要 API 密钥。准备 Python 3.12、SQLite 3.37+ 和 Make。

```bash
git clone https://github.com/huazaizaiii/askdata-agent.git
cd askdata-agent
make setup
make start
```

打开 [本地页面](http://127.0.0.1:47321)。首次启动会生成截至北京时间前一天的 450 天合成订单，随后复用 `data/demo.sqlite`。相对日期以数据库截止日为准。Python 可执行文件名称不同时，用 `make setup PYTHON=/path/to/python3.12`。

也可以直接用 Docker Compose 启动，或在安装依赖后从命令行查看完整 JSON。

```bash
docker compose up --build
```

```bash
make ask Q='分析近 7 天华东销售额变化原因'
make ask Q='近 7 天华东各渠道销售额前 3，环比'
```

在页面追问“改为按品类看”，观察查询计划怎样继承日期和地区。想核对排名与总额的区别，可以对照 [SQL 与原表复算示例](docs/source-analysis.md)。

## 执行流程

![每轮选择工具并校验调用。非终止工具把观察交给下一轮，报告或澄清结束运行，预算耗尽则中止。](docs/diagrams/flow.svg)

**何时继续，何时返回？** `query_metric` 和 `contribution` 生成可引用的证据。决策器可据此继续查询、调用 `finish` 生成报告，或调用 `clarify` 向用户确认问题。参数错误、重复调用和单工具超时会成为下一轮的反馈，同一请求累计到第三次可修正错误时中止。总时限和轮数另行限制。

### 离线示例

- **中文问数**　按时间、地区、渠道或品类统计 6 个零售指标，支持排名、趋势和等长窗口环比。
- **连续追问**　先查“近 7 天华东各渠道销售额前 3，环比”，再问“那所有渠道呢”。系统展开华东全部渠道，保留日期和对比条件。若同时要求前 3 和前 5，离线策略会请用户明确数量。
- **变化拆解**　先看整体增减，再按分组计算贡献，按观察结果选择下一次查询。

![固定快照中的四轮工具调用。销售额增长 4.13%，按渠道定位小程序，再查询订单量并核对引用。](docs/diagrams/example.svg)

### 同一句“分析近 7 天销售额变化原因”，换一个地区，Agent 会查什么？

以下是同一份合成订单快照上的两次离线运行。默认先查总量，再按渠道计算变化额，最后查变化贡献最大的同向渠道的订单量。

| 范围 | 销售额环比 | 渠道变化 | 下一步实际查询 |
|---|---:|---|---|
| 全国 | −3.18% | 抖音减少 5,368.82 元 | 抖音订单从 191 单降至 181 单 |
| 华东 | +4.13% | 小程序增加 6,724.27 元 | 华东小程序订单从 36 单增至 62 单 |

两次运行的查询对象都来自上一轮的结果。总量持平时，离线策略会直接结束。[对照测试](tests/test_loop.py#L25) 改变订单数据，验证下钻对象和终止条件。[报告测试](tests/test_reports.py) 固定截止日为 2026-12-23，复现上表的两条路径。

<details>
<summary>展开查看网页中的调用轨迹、趋势图与移动端界面</summary>

![全国销售额诊断的执行过程，展开第二轮可查看渠道拆解的输入与观察](docs/images/trace.png)

[查看趋势图](docs/images/desktop.png) · [查看移动端](docs/images/mobile.png)

</details>

## API 与配置

本地启动后可以直接发起查询。用响应中的 `plan` 作为下一次请求的 `previous` 即可追问。收到澄清请求时，用 `pending` 传入原问题。

```bash
curl -s http://127.0.0.1:47321/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"近7天华东各渠道销售额前3，环比"}'
```

`GET /api/catalog` 返回指标口径和数据范围，`GET /healthz` 查看模式与版本。完整接口见 [OpenAPI](http://127.0.0.1:47321/openapi.json)。

| `PLANNER` | 如何决策 | 适用场景 |
|---|---|---|
| `offline`（默认） | 本地规则解析有限的中文句式，根据观察选择后续动作 | 无密钥体验、固定快照回归 |
| `openai` | Responses API 每轮产生一次函数调用，用 `call_id` 关联工具反馈 | 测试模型选取工具及修正参数 |

在进程环境中设置 `OPENAI_API_KEY` 后执行 `PLANNER=openai make start`，可通过 `OPENAI_MODEL` 指定模型。程序不会自动加载 `.env`。模型模式会向 OpenAI 发送问题、上下文、工具定义和聚合观察，单次问数可能产生多次计费调用。上游失败会明确报错。详见 [配置与数据边界](docs/operations.md)。

## 代码导航

| 目录 | 主要职责 |
|---|---|
| [src/askdata](src/askdata) | CLI、FastAPI、依赖装配和请求上下文 |
| [harness](src/askdata/harness) / [agents](src/askdata/agents) | 决策循环、模型协议、工具注册、两种决策策略 |
| [tools](src/askdata/tools) / [workflows](src/askdata/workflows) | 五个工具、指标查询与变化拆解 |
| [semantic](src/askdata/semantic) / [warehouse](src/askdata/warehouse) | 六个指标、查询编译、演示数据与只读访问 |
| [public](public) | 原生 JavaScript 页面、SVG 图表、证据与 CSV 导出 |
| [tests](tests) / [evals](evals) | 数据与协议测试、报告回归、中文解析评测 |
| [docs](docs) | 架构图、源码节点、接口手册和演示截图 |

## 测试与评测

```bash
make test       # 31 个用例，含模拟模型协议、租户隔离、证据核验及完整报告
make eval       # 26 条固定日期中文问句，检查计划字段或拒绝行为
make verify     # 依次执行两组检查
```

模型协议测试使用模拟响应，以上用例不衡量真实模型准确率。可另行执行 `docker compose config -q` 检查容器配置。

仓库提供 [GitHub Actions 模板](ci/github-actions.yml.example)，默认未启用。要在推送和拉取请求时自动检查，可将模板复制到 `.github/workflows/ci.yml`，使用有工作流写入权限的账号提交。

## 使用边界

- 支持销售额、订单量、支付人数、客单价、退款金额和退款率。每次指标查询使用一个指标、一个分组，每种分类维度至多一个筛选值。
- 环比取紧邻的等长窗口。排名只截取展示行，普通分组查询的环比基于总量。贡献拆解支持销售额、订单量和退款金额，分组增减无法单独证明因果关系。
- 这是固定演示租户的单机项目。页面内存最多保留 20 份报告。没有用户登录和生产级数据权限。一次工作流内共用只读事务，多次工具调用分别打开事务。接入真实数据前应先处理授权、调试字段可见性与数据版本一致性。

## 参与开发

先读[架构与设计依据](docs/architecture.md)。新增指标时同步更新目录、编译规则和固定快照测试。调整追问逻辑时，附带首问、追问与预期计划。提交前运行 `make verify`，请勿提交密钥、数据库或真实订单。

后续可扩展多轮问句评测和跨工具的一致性快照。仓库暂未指定开源许可证。

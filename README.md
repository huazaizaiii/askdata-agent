<h1 align="center">AskData Agent</h1>
<p align="center"><strong>用中文追问零售指标，沿着每条结论查回 SQL 和数据证据。</strong></p>
<p align="center"><code>Python 3.12</code>　<code>FastAPI</code>　<code>SQLite</code>　<code>OpenAI 可选</code></p>

[快速启动](#快速启动) · [问数示例](#问数示例) · [系统架构](#系统架构) · [执行流程](#执行流程) · [API 与配置](#api-与配置) · [测试与评测](#测试与评测) · [文档索引](docs/README.md)

> **试着问**　分析近 7 天华东销售额变化原因。

AskData 先比较两个等长周期，再按渠道拆解差额，根据结果决定追查哪个渠道。报告可以展开查看每轮调用、查询计划和 SQL，也能导出 CSV。默认使用合成订单和离线策略，无需模型密钥。

## 快速启动

准备 Git 和 Docker Compose，在终端运行以下命令。

```bash
git clone https://github.com/huazaizaiii/askdata-agent.git
cd askdata-agent
docker compose up --build
```

打开 [问数页面](http://127.0.0.1:47321)，输入「近 7 天华东各渠道销售额前 3，环比」，再问「那所有渠道呢」。第二次查询会保留华东、日期和对比窗口，展开全部渠道。首次启动生成 450 天合成数据，**近 7 天以演示库截止日为准**。

<details>
<summary>使用 Python 本地开发或从命令行提问</summary>

准备 Python 3.12、SQLite 3.37+ 和 Make。在仓库根目录执行以下命令。若 Docker 已占用同一端口，先停止该实例。

```bash
make setup
make ask Q='分析近 7 天华东销售额变化原因'
make start
```

`make ask` 输出完整 JSON。`make start` 启动网页与 API。本地模式复用 `data/demo.sqlite`，Docker 使用独立的命名卷。解释器路径可通过 `make setup PYTHON=/path/to/python3.12` 指定。

</details>

## 问数示例

同一句问题只替换地区，离线策略就会依据查询结果选择不同的后续动作。下图使用[固定快照测试](tests/test_reports.py)中的华东样本，本机新生成数据的数值会随截止日变化。

[![华东销售额环比增长 4.13%，小程序贡献最大，订单从 36 单增至 62 单。报告引用三份证据。](docs/diagrams/example.svg)](docs/diagrams/example.svg)

| 查询范围 | 销售额环比 | 变化最大的同向渠道 | 继续查询该渠道订单 |
|---|---:|---|---:|
| 华东 | +4.13% | 小程序增加 6,724.27 元 | 36 → 62 单 |
| 全国 | −3.18% | 抖音减少 5,368.82 元 | 191 → 181 单 |

**为什么小程序增加了 6,724.27 元，华东却只增长 2,269.68 元？** 其他渠道合计减少了 4,454.59 元。贡献拆解核对的是金额变化，单凭这组结果无法判断变化的业务原因。

[查看真实界面](docs/images/trace.png) · [趋势图](docs/images/desktop.png) · [移动端](docs/images/mobile.png) · [从 SQL 复算](docs/source-analysis.md)

## 系统架构

网页和 CLI 共用一个 Python 进程内的问数实现。决策器选择工具，应用校验和执行调用。只有选择 OpenAI 模式时才向外部模型发送请求。

[![FastAPI 和命令行进入 Service。运行循环连接决策器、状态和工具，语义层编译查询并只读访问 SQLite。](docs/diagrams/architecture.svg)](docs/diagrams/architecture.svg)

| 从哪里开始读 | 负责什么 |
|---|---|
| [API](src/askdata/api.py) → [Service](src/askdata/service.py) | 接收问题，校验上次计划，选择运行模式并建立上下文 |
| [决策器](src/askdata/agents) ↔ [Harness](src/askdata/harness/loop.py) | 每轮选择一个动作，检查权限、调用预算与重复参数 |
| [工具注册表](src/askdata/harness/registry.py) → [零售工具](src/askdata/tools/retail.py) | 提供口径查询、指标查询、贡献拆解、报告和澄清五种动作 |
| [指标目录](src/askdata/semantic/catalog.py) → [编译器](src/askdata/semantic/compiler.py) → [Warehouse](src/askdata/warehouse) | 从受限的查询计划生成参数化 SQL，在只读事务中执行 |

## 执行流程

[![每轮执行一次工具调用。查询结果进入下一轮，终止工具返回报告或澄清，可修正的错误受预算限制。](docs/diagrams/flow.svg)](docs/diagrams/flow.svg)

- **继续查**　`query_metric` 生成指标证据，`contribution` 引用已有汇总，拆解各组增减。总量持平时，离线策略可以提前结束。
- **返回结果**　`finish` 核对本次请求中的证据编号和引用关系。条件有歧义时，`clarify` 请用户补充信息。
- **中止运行**　默认上限为 9 轮、60 秒、48,000 token，单个工具限时 4 秒。参数不合法、重复调用等可修正错误累计到第三次时停止。

[逐轮跟读源码](docs/architecture-nodes.md) · [五个工具的输入输出](docs/architecture.md#五个工具) · [运行约束](docs/architecture.md#运行约束)

## API 与配置

```bash
curl -s http://127.0.0.1:47321/healthz
curl -s http://127.0.0.1:47321/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"近7天华东各渠道销售额前3，环比"}'
```

健康检查应返回 `status=ok` 和当前 `mode`。成功报告中，`plan` 描述查询条件，`trace` 展示动作，`citations` 指向 `evidence`。追问时将上次的 `plan` 作为 `previous` 传入。需要澄清时用 `pending` 保留原问题。

<details>
<summary>选择离线模式或 OpenAI 模式，了解数据发送范围</summary>

默认 `PLANNER=offline` 使用有限的中文规则。选择外部模型时，在本地进程环境中设置 `OPENAI_API_KEY`，然后运行 `PLANNER=openai make start`。可通过 `OPENAI_MODEL` 更改模型。程序不会自动加载 `.env`。

OpenAI Responses API 接收问题、上下文、工具定义和聚合观察。每次指标观察最多包含前 10 行，完整聚合结果及 SQL 留在应用端。一次问数可能发起多次计费调用。上游失败会明确报错。

[运行手册](docs/operations.md) · [本机指标目录](http://127.0.0.1:47321/api/catalog) · [OpenAPI](http://127.0.0.1:47321/openapi.json)

</details>

## 测试与评测

完成 `make setup` 后运行 `make verify`，也可单独运行以下两组检查。

| 命令 | 检查范围 |
|---|---|
| `make test` | [应用测试](tests)覆盖报告复算、追问、租户隔离、工具预算和模拟模型协议 |
| `make eval` | [离线评测](evals)检查固定日期的中文问题能否得到预期计划或拒绝结果 |

这些用例不衡量在线模型准确率。演示库使用固定租户，没有登录系统。支持销售额、订单量、支付人数、客单价、退款金额、退款率，贡献拆解限销售额、订单量和退款金额。一个查询工作流共用只读事务，不同工具调用各自打开事务。

## 参与开发

新增指标时请同步更新口径、编译规则与快照测试。反馈问题时附脱敏问句、模式、数据截止日和预期结果。请勿提交密钥、数据库或真实订单。

[架构与扩展指南](docs/architecture.md) · [提交问题](https://github.com/huazaizaiii/askdata-agent/issues) · [维护者](https://github.com/huazaizaiii)

仓库暂未指定开源许可证。

# AskData Agent · 可追溯的零售问数助手

用中文查询零售指标，沿着数据变化追问。每份报告都可以展开查看**查询计划、实际 SQL、分组证据和逐轮工具调用**。

[快速启动](#快速启动) · [系统架构](#系统架构) · [测试与评测](#测试与评测) · [逐轮源码解析](docs/architecture-nodes.md) · [API 与部署](docs/operations.md) · [测试用例](tests/test_reports.py) · [全部文档](docs/README.md)

## 核心功能与示例

- **中文问数**。按时间、地区、渠道或品类统计 6 个零售指标，支持排名、趋势和等长窗口环比。
- **连续追问**。先查“近 7 天华东各渠道销售额前 3，环比”，再问“那所有渠道呢”。系统展开华东全部渠道，保留日期和对比条件。若同时要求前 3 和前 5，离线策略会请用户明确数量。
- **变化拆解**。先看整体增减，再按分组计算贡献，按观察结果选择下一次查询。

**同一句“分析近 7 天销售额变化原因”，换一个地区，Agent 会查什么？**

以下是同一份合成订单快照上的两次离线运行。默认先查总量，再按渠道计算变化额，最后查变化贡献最大的同向渠道的订单量。

| 范围 | 销售额环比 | 渠道变化 | 下一步实际查询 |
|---|---:|---|---|
| 全国 | −3.18% | 抖音减少 5,368.82 元 | 抖音订单从 191 单降至 181 单 |
| 华东 | +4.13% | 小程序增加 6,724.27 元 | 华东小程序订单从 36 单增至 62 单 |

两次运行的查询对象都来自上一轮的结果。总量持平时，离线策略会直接结束。[对照测试](tests/test_loop.py#L25) 改变订单数据，验证下钻对象和终止条件。[报告测试](tests/test_reports.py) 固定截止日为 2026-12-23，复现上表的两条路径。

![全国销售额诊断的执行过程，展开第二轮可查看渠道拆解的输入与观察](docs/images/trace.png)

[查看趋势图](docs/images/desktop.png) · [查看移动端](docs/images/mobile.png)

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

## 系统架构

Python 3.12 与 FastAPI 提供 HTTP 接口，Pydantic 校验计划和工具参数，SQLite 执行聚合查询。网页和 CLI 复用同一套运行逻辑。

```mermaid
flowchart TD
    U["网页 / CLI"] --> S["Service 构造请求上下文"]
    S --> H["Harness 新建本次运行状态"]
    H --> D["离线策略或 OpenAI 选择一个工具"]
    D --> V["执行前检查权限、参数、去重和预算"]
    V --> M["describe_catalog"]
    V --> Q["query_metric / contribution"]
    Q --> C["指标口径与参数化 SQL"]
    C --> W[("SQLite 只读事务")]
    W --> E["保存聚合证据与 SQL"]
    E --> R["观察结果与引用编号"]
    M --> R
    V -. 可修正错误 .-> R
    R --> D
    V --> F["finish 核验引用并生成报告"]
    V --> X["clarify 请求补充条件"]
```

### 关键设计

- **决策和执行分离。** [Harness](src/askdata/harness/loop.py) 管理状态、工具权限、重复调用、错误和时间预算。[离线策略](src/askdata/agents/offline.py) 与 [OpenAI 适配器](src/askdata/agents/openai.py) 共用同一套工具。
- **通过受限计划查数。** [Plan](src/askdata/semantic/catalog.py) 限定指标、时间、维度与排名。[编译器](src/askdata/semantic/compiler.py) 从目录选择表达式，绑定日期、租户及筛选值。模型没有任意 SQL 执行工具。
- **保留可以复算的结果。** [指标查询](src/askdata/workflows/query.py) 对全部匹配订单单独计算汇总。[贡献分析](src/askdata/workflows/contribution.py) 对齐两期分组，核对分组变化之和与总变化。[finish](src/askdata/tools/retail.py#L66) 根据已有证据编号拼装数字摘要。
- **控制模型输入。** 指标观察最多回传前 10 行。完整聚合行和 SQL 保留在应用端，供页面查看。一次运行默认最多 9 轮、60 秒，单工具等待 4 秒。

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

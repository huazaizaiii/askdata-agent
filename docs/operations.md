# 启动、接口与验证

[项目说明](../README.md) · [架构](architecture.md) · [源码解读](walkthrough.md)

## 启动

在项目根目录使用 Python 3.12 和 Make。先执行 `make setup`，再用 `make start` 启动，Ctrl+C 退出。没有 Make 时可先运行 `python3.12 -m venv .venv` 和 `.venv/bin/python -m pip install -r requirements-dev.txt`，再执行 `PYTHONPATH=src .venv/bin/python -m askdata`。

| 环境变量 | 默认 | 作用 |
|---|---|---|
| HOST | 127.0.0.1 | 监听地址 |
| PORT | 47321 | 端口，可临时使用 `PORT=47322 make start` |
| DB_PATH | 未指定 | 默认复用或创建 data/demo.sqlite，显式路径必须存在并匹配订单模型 |
| PLANNER | offline | 可选 openai，兼容旧值 rules |
| OPENAI_MODEL | gpt-4.1-mini | 需支持 Responses API 函数调用与严格工具 Schema |
| OPENAI_API_KEY | 无 | 仅模型模式必需，从进程环境获取 |

[.env.example](../.env.example) 用于说明变量，程序不会自动执行或加载项目目录中的 .env 文件。模型模式仅在允许发送业务聚合数据和承担模型调用费用时启用。密钥应由服务端环境注入。没有密钥时模型模式直接启动失败。

默认数据库位于 `data/demo.sqlite`，由首次启动生成，未随仓库分发。合成订单覆盖截至北京时间前一天的 450 天，已有文件不会自动刷新。单表结构见 [demo.py](../src/askdata/warehouse/demo.py)。当前服务固定查询 demo 租户，显式 DB_PATH 对应的文件应由可信人员配置并验证。

## HTTP

`GET /healthz` 返回服务版本和模式。`GET /api/catalog` 返回公开口径、维度、可选值和时间范围。`GET /openapi.json` 返回接口说明。`POST /api/ask` 接收 JSON，正文最多 8192 字节，需要 Content-Length。

```bash
curl -s http://127.0.0.1:47321/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"分析近 7 天销售额变化原因"}'
```

- `question` 为当前问题，1 至 300 个字符。`previous` 可选，使用上一轮返回的完整计划。独立提问可省略。`pending` 可选，为待澄清的原始问句。例如先提交“近7天”，再提交 `{"question":"销售额","pending":"近7天"}`。
- 完成时 `status=completed`。`plan/rows/summary/comparison` 为主结果，`citations/evidence` 为引用编号和对应证据，`statements` 为执行的聚合 SQL 与参数，`trace` 含各轮工具、决策和执行耗时、参数及观察，`usage` 为决策轮数和累计 Token。离线模式不产生模型 Token。
- `status=clarification` 时读取 `question` 提示用户补充。页面保留原问句便于接续。澄清时没有查询报告。
- 400 表示字段无效，403 跨站，411 缺少正文长度，413 过大，415 非 JSON，422 条件无效或修正次数耗尽，429 并发或预算限制，502 模型失败，504 整体超时，500 未预期异常。应用日志按请求 ID、状态和耗时记录，不记录问题与订单。

## 验证和部署

`make verify` 运行独立 SQLite 业务测试、HTTP 测试、模型模拟协议测试、工具预算和权限测试，以及 26 条离线问句评测。评测仅检查预期字段或拒绝行为。`make eval` 单独运行问句集，固定截止日为 2026-03-29。模拟模型测试不会发出外部请求。

容器使用 `docker compose config -q` 校验配置，`docker compose up --build` 启动，`docker compose down` 停止。容器使用独立数据卷，默认仅映射本机 47321。先停止相同端口的本地运行实例。镜像构建需能访问 Docker Hub 的 python:3.12-slim 和 PyPI。容器默认离线，不会自动传入模型密钥。

## 上线前

1. 将固定 demo 替换为认证服务提供的请求级主体。每个主体单独计算可见指标、租户范围和工具授权。在仓库侧落实只读账号、行级授权和敏感字段保护。调试 SQL 和证据导出需要单独授权。
2. 核对支付、退款、跨币种、部分退款、分区水位、日期缺口与订单粒度。跨表联查时先确认连接基数。时间分组目前只展示有订单的日期。按等长窗口对比并不等同于上一个自然月。
3. 替换 SQLite 时保留编译与授权边界，增加按仓库方言编译、可取消查询、扫描成本上限、跨工具一致性快照和租户限速。进程内并发计数仅适用于当前进程。
4. 对实际业务引入脱敏审计、外发策略、模型效果评测、成本监控、密钥轮换和部署回滚。多轮长期记忆、可恢复任务和水平扩容需要独立状态存储。

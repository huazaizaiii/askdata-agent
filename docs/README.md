# AskData 文档导航

[返回项目首页](../README.md)

| 要了解的问题 | 从哪里读 |
|---|---|
| 怎样启动、调用接口和部署？ | [操作手册](operations.md) |
| 一句话如何变成多轮工具调用？ | [逐轮示例](walkthrough.md) |
| 为什么要把决策、证据与查询分开？ | [架构与设计依据](architecture.md) |
| 从哪个函数打断点？ | [三张架构图与 24 个源码节点](architecture-nodes.md) |
| 为什么排名之和与总额不同，追问又如何继承范围？ | [查询口径与追问实验](source-analysis.md) |
| 如何理解 Harness 的实现与扩展边界？ | [运行循环与 Codex 公开实现对照](harness-deep-dive.md) |

## 复现演示数据

[趋势](images/desktop.png) · [工具轨迹](images/trace.png) · [移动端](images/mobile.png)

截图使用 2026-12-23 截止的演示快照。默认启动会使用本机数据截止日。安装依赖后，以下测试会在隔离的临时目录生成固定数据，无需改动本地数据库。

```bash
.venv/bin/python -m pytest -q tests/test_reports.py
```

[测试源码](../tests/test_reports.py) 覆盖全国与华东的下钻分支，以及渠道排名、汇总和上期值的关系。

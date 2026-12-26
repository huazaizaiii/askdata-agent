# 源码走读 · 同一问题怎样得到不同调用路径

[架构](architecture.md) · [操作手册](operations.md)

## 从入口读到循环

执行 `make ask Q='分析近 7 天销售额变化原因'`。也可以在页面点击同名的示例，然后打开“执行过程”。

1. [__main__.py](../src/askdata/__main__.py) 和 [api.py](../src/askdata/api.py) 共用 [Service.ask](../src/askdata/service.py)。启动时装配模型、数据仓库和工具注册表。每个请求新建 State，明细订单不进入上下文。
2. [Harness.run](../src/askdata/harness/loop.py) 设置总超时，调用 `_loop`。每轮调用 `await self.model.decide(state, schemas)`。运行时从注册表查找本轮选中的工具，用 Pydantic 验证参数，检查重复，再等待 `tool.execute(args, state)`。
3. 对于一般工具，运行时把完整 artifact 放入本轮证据表，只把受限 observation 和编号写进 `Turn`。`state.history.append(Turn(call, observation))` 使下一次决策可以读取上一次执行结果。这行是反馈循环的关键。
4. 终止工具返回 `terminal=True`。若工具声明与实际结果不一致，运行时视为程序错误。只有已经注册的终止工具可以正常结束本轮问数。

## 一次本地实测

数据截止 2026-12-23。下表为离线适配器在演示快照上的真实轨迹。OpenAI 模式会自行选择工具和顺序，可能先查看目录。

| 轮次 | 调用 | 返回及其对下轮的影响 |
|---|---|---|
| 1 | query_metric · 销售额、汇总、对比 | E1 本期 224,586.28 元，上期 231,963.02 元，减少 7,376.74 元，进入分组分析 |
| 2 | contribution · E1、渠道 | E2 抖音减少 5,368.82 元，是下降贡献最大的渠道 |
| 3 | query_metric · 抖音订单量、对比 | E3 本期 181 单，较上期下降 5.24%，可进一步查看成交订单数量变化 |
| 4 | finish · 主证据 E1、补充 E2 和 E3 | 核对证据，展示真实聚合结果与有范围限定的文字摘要 |

上述结果只定位到发生变化的渠道以及同步变化的订单量。要解释促销、流量、定价或投放因素，仍需要额外事实来源。

## 为什么下一步会变

[离线策略](../src/askdata/agents/offline.py) 读取第一轮的本期与上期值。无有效对比数据或数值持平时直接结束，避免无意义下钻。需要拆解时优先选择用户指定的维度，默认优先拆渠道。拿到拆解结果后，从 `last["items"][0]` 选择同方向贡献最大的分组，把该分组作为下一轮订单量筛选条件。离线策略的业务规则是预设的，具体下钻对象来自计算结果。

[对照测试](../tests/test_loop.py) 使用同一句“分析今天销售额变化原因”，仅调整底层数据。京东降幅最大时，第 3 轮查询京东。抖音降幅最大时，第 3 轮查询抖音。持平时，第 2 轮就结束。可单独运行：

```bash
.venv/bin/python -m pytest -q tests/test_loop.py -k same_question
```

## 模型怎样收到执行结果

[OpenAI.decide](../src/askdata/agents/openai.py) 每轮请求 Responses API。首次 input 包含用户输入和上下文。之后在 input 中重放前几轮 output 项，并为每次工具调用附加对应的结果。

```python
for turn in state.history:
    items.extend(turn.call.wire)
    items.append({
        "type": "function_call_output",
        "call_id": turn.call.call_id,
        "output": json.dumps(turn.observation, ensure_ascii=False),
    })
```

模型收到工具契约和观察，自己选择下一个函数与参数。`parallel_tool_calls=False` 让每轮只有一个动作，便于检查依赖关系。`tool_choice="required"` 使最终答案也要通过 finish 或 clarify 返回。模型未直接接入数据库，完整 SQL 和未截断结果只在本机保存。远端可见用户问题、目录、筛选条件、统计摘要、样本数、部分聚合行和变化拆解。

`test_model_round_trip_and_correction` 使用 HTTP 模拟响应验证五次调用。模型先查口径，提交非法日期，收到错误后修正，随后按地区拆解并选择证据结束。测试会检查调用 ID、回传观察、Schema 和计费字段。它验证交互协议，无法测量真实模型的推理质量。

## 查询和拆解怎样保证口径一致

- [Plan](../src/askdata/semantic/catalog.py) 限制指标、分组、有效日期和排名。任何跨界时间窗以及非法上期都在查询前拒绝。
- [compile_query](../src/askdata/semantic/compiler.py) 只从可信目录选择表达式。租户、日期、地区、渠道、品类和限制行数全部绑定。
- [query](../src/askdata/workflows/query.py) 对分组查询单独重算全量总值。前 3 名无法代表全部渠道，去重人数也不能相加。退款率必须从全量分子分母重算。
- [contribution](../src/askdata/workflows/contribution.py) 接受已经完成的汇总环比结果，对两期标签做并集，逐组计算本期值减上期值，并验证变化额之和等于主证据净变化。分组变化可能相互抵消，所以个别分组变化额可能大于整体净变化。
- [finish](../src/askdata/tools/retail.py) 校验引用并从证据中拼装回答。若模型选中了无关但合法的查询，引用检查无法识别所有问题，使用者仍应核对范围、单位和筛选条件。

## 验证扩展性

可阅读 `test_permission_and_tool_timeout`。测试只注册 admin、slow、done 三个工具，复用相同 Harness，完全不需要零售数据和 SQL。增加新业务工具时，继承 Args 定义输入，编写异步执行函数返回 Result，再把带权限名的 Tool 加入注册表。单步事实工具内部可以使用确定性工作流，避免把数据库细节放入模型提示词。

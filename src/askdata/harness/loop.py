"""One model decision per turn. No metric, SQL, or tool name is hard coded here."""

import asyncio
import json
import time
from dataclasses import dataclass
from pydantic import ValidationError
from .contracts import Model, State, Stopped, Turn, Rejected, Result
from .registry import Registry


@dataclass(frozen=True)
class Budget:
    turns: int = 9
    seconds: float = 60
    tool_seconds: float = 4
    tokens: int = 48000
    errors: int = 2
    observation_bytes: int = 6000


class Harness:
    def __init__(
        self,
        model: Model,
        registry: Registry,
        permissions: frozenset[str],
        budget: Budget = Budget(),
    ):
        self.model = model
        self.registry = registry
        self.permissions = permissions
        self.budget = budget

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
            event = {
                "turn": index,
                "step": call.name,
                "decisionMs": round((decided - started) * 1000, 2),
            }
            state.trace.append(event)
            try:
                tool = self.registry.resolve(call.name, self.permissions)
                args = tool.arguments.model_validate(call.arguments)
                identity = (tool.name, json.dumps(args.model_dump(), sort_keys=True))
                if identity in seen:
                    raise Rejected("已执行相同调用，请使用已有证据，改用不同参数或结束。")
                seen.add(identity)
                event["args"] = args.model_dump()
                async with asyncio.timeout(self.budget.tool_seconds):
                    result = await tool.execute(args, state)
                if tool.terminal != result.terminal:
                    raise RuntimeError("Terminal tool contract mismatch")
                if (
                    not result.terminal
                    and len(json.dumps(result.observation, ensure_ascii=False).encode())
                    > self.budget.observation_bytes
                ):
                    raise Rejected("观察结果过大，请缩小查询范围。")
            except (ValidationError, Rejected, TimeoutError) as exc:
                errors += 1
                if isinstance(exc, ValidationError):
                    fields = ", ".join(
                        str(e["loc"][0])
                        for e in exc.errors()
                        if e["loc"] and e["loc"][0] in tool.arguments.model_fields
                    )[:120]
                    message = "工具参数未通过校验，请修正字段 " + fields
                elif isinstance(exc, TimeoutError):
                    message = "工具执行超时，请缩小查询范围。"
                else:
                    message = str(exc)
                result = Result({"error": message})
                event["error"] = message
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
        raise Stopped("已达到最大决策轮数，请缩小提问范围。", 429)

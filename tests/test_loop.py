import asyncio
import json
import httpx
import pytest
from askdata.harness.contracts import Call, Stopped, Args, Tool, Result
from askdata.harness.registry import Registry
from askdata.harness.loop import Harness, Budget
from askdata.service import Service, Ask
from askdata.agents.openai import OpenAI
from askdata.agents.offline import Offline


def run(service, question="分析今天销售额变化原因"):
    return asyncio.run(service.ask(Ask(question=question)))


class Script:
    def __init__(self, calls):
        self.calls = iter(calls)

    async def decide(self, state, schemas):
        return next(self.calls)


def test_same_question_different_observations_change_actions(store_factory):
    def analyze(**kw):
        return run(Service(store_factory(**kw), Offline(), "offline"))

    a = analyze()
    b = analyze(after=10000, second=2000)
    flat = analyze(after=10000)
    assert a["trace"][2]["args"]["channel"] == "京东"
    assert b["trace"][2]["args"]["channel"] == "抖音"
    assert [t["step"] for t in flat["trace"]] == ["query_metric", "finish"]
    assert a["citations"] == ["E1", "E2", "E3"]
    assert sum(x["change"] for x in a["evidence"]["E2"]["items"]) == -50


def test_model_round_trip_and_correction(store, args):
    requests = []

    def handler(req):
        body = json.loads(req.content)
        requests.append(body)
        schemas = {x["name"]: x["parameters"] for x in body["tools"]}
        assert all(
            s["additionalProperties"] is False
            and set(s.get("required", [])) == set(s["properties"])
            for s in schemas.values()
        )
        assert not body["store"] and body["tool_choice"] == "required"
        n = len(requests)
        if n > 1:
            last = body["input"][-1]
            assert last["type"] == "function_call_output" and last["call_id"] == str(n - 1)
            obs = json.loads(last["output"])
            assert "statements" not in obs and "tenant" not in obs
        if n == 1:
            name, data = "describe_catalog", {}
        elif n == 2:
            assert obs["coverage"] == store.coverage
            name, data = "query_metric", {**args, "start": "2026-02-30"}
        elif n == 3:
            assert "error" in obs
            name, data = "query_metric", args
        elif n == 4:
            assert obs["summary"]["total"] == 150
            name, data = "contribution", dict(source=obs["ref"], dimension="region")
        else:
            assert obs["items"][0]["label"] == "华东"
            name, data = "finish", dict(primary="E1", supporting=[obs["ref"]])
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "usage": {"total_tokens": 20},
                "output": [
                    {
                        "type": "function_call",
                        "name": name,
                        "arguments": json.dumps(data),
                        "call_id": str(n),
                    }
                ],
            },
        )

    async def exercise():
        async with httpx.AsyncClient(
            base_url="https://mock.invalid", transport=httpx.MockTransport(handler)
        ) as client:
            return await Service(store, OpenAI(client, "test"), "openai").ask(
                Ask(question="分析今天销售额变化原因")
            )

    report = asyncio.run(exercise())
    assert report["usage"] == {"turns": 5, "tokens": 100}
    assert report["trace"][1]["status"] == "error"
    assert report["citations"] == ["E1", "E2"]


def test_no_implicit_fallback(store):
    async def exercise():
        async with httpx.AsyncClient(
            base_url="https://mock.invalid",
            transport=httpx.MockTransport(lambda req: httpx.Response(503)),
        ) as client:
            await Service(store, OpenAI(client, "test"), "openai").ask(Ask(question="今天销售额"))

    with pytest.raises(Stopped) as exc:
        asyncio.run(exercise())
    assert exc.value.status == 502


def test_invalid_evidence_and_unknown_tool(store, args):
    calls = [
        Call("run_sql", {}),
        Call("finish", dict(primary="E99", supporting=[])),
        Call("query_metric", args),
        Call("finish", dict(primary="E1", supporting=[])),
    ]
    response = run(Service(store, Script(calls), "mock"))
    assert [t["status"] for t in response["trace"]] == ["error", "error", "ok", "completed"]


def test_repeated_call_executes_once(store, args):
    with pytest.raises(Stopped) as exc:
        run(Service(store, Script([Call("query_metric", args)] * 5), "mock"))
    assert [t["status"] for t in exc.value.trace] == ["ok", "error", "error", "error"]


@pytest.mark.parametrize("limit", [Budget(turns=1), Budget(tokens=1)])
def test_budgets(store, args, limit):
    model = Script([Call("query_metric", args, tokens=2)])
    with pytest.raises(Stopped) as exc:
        run(Service(store, model, "mock", limit))
    assert exc.value.status == 429


def test_global_deadline():
    class Slow:
        async def decide(self, state, schemas):
            await asyncio.sleep(2)

    with pytest.raises(Stopped) as exc:
        asyncio.run(Harness(Slow(), Registry([]), frozenset(), Budget(seconds=0.02)).run("hi", {}))
    assert exc.value.status == 504


def test_permission_and_tool_timeout():
    async def slow(args, state):
        await asyncio.sleep(5)

    async def done(args, state):
        return Result({}, {"status": "done"}, True)

    registry = Registry(
        [
            Tool("admin", "admin", Args, slow, "admin"),
            Tool("slow", "slow", Args, slow, "read"),
            Tool("done", "done", Args, done, "read", True),
        ]
    )
    rights = frozenset({"read"})
    assert all(t["name"] != "admin" for t in registry.schemas(rights))
    agent = Harness(
        Script([Call("admin", {}), Call("slow", {}), Call("done", {})]),
        registry,
        rights,
        Budget(tool_seconds=0.01),
    )
    r = asyncio.run(agent.run("hi", {}))
    assert "不可用" in r["trace"][0]["error"] and "超时" in r["trace"][1]["error"]


def test_concurrent_run_isolation(store):
    service = Service(store, Offline(), "offline")

    async def pair():
        return await asyncio.gather(
            *(service.ask(Ask(question=q)) for q in ["今天华东销售额", "今天华南销售额"])
        )

    a, b = asyncio.run(pair())
    assert a["summary"]["total"] == 50 and b["summary"]["total"] == 100
    assert a["citations"] == b["citations"] == ["E1"]


def test_bounded_observation_full_report_retained(tmp_path):
    from datetime import date
    from askdata.warehouse.demo import seed
    from askdata.warehouse.sqlite import Warehouse

    path = tmp_path / "demo.sqlite"
    seed(path, date(2026, 12, 23))
    report = run(Service(Warehouse(path, "demo"), Offline(), "offline"), "近30天销售额趋势")
    observation = report["trace"][0]["observation"]
    assert observation["truncated"] and len(observation["rows"]) == 10
    assert len(report["rows"]) == observation["rowCount"] == 30
    assert "statements" not in observation


def test_tools_isolated_from_invalid_arguments(store, args):
    calls = [
        Call("query_metric", {**args, "tenant": "other"}),
        Call("query_metric", {**args, "group": "day", "top": 3}),
        Call("query_metric", args),
        Call("finish", {"primary": "E1", "supporting": []}),
    ]
    result = run(Service(store, Script(calls), "mock"))
    assert len(result["statements"]) == 2
    assert result["summary"]["total"] == 150
    assert result["trace"][0]["status"] == "error"

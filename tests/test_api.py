from contextlib import asynccontextmanager
import pytest
from httpx import ASGITransport, AsyncClient
from askdata.api import create_app
from askdata.service import Service
from askdata.agents.offline import Offline


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(store):
    @asynccontextmanager
    async def provider():
        yield Service(store, Offline(), "offline")

    app = create_app(provider)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            yield client


@pytest.mark.anyio
async def test_routes(client):
    for path in ["/", "/app.css", "/app.js", "/healthz", "/api/catalog", "/openapi.json"]:
        assert (await client.get(path)).status_code == 200
    assert (await client.get("/.env")).status_code == 404
    for kwargs, expected in [
        (dict(json={"question": "今天销售额", "tenant": "other"}), 400),
        (dict(json={"question": " "}), 400),
        (dict(json={"question": "x" * 9000}), 413),
        (dict(json={}, headers={"Origin": "https://external.invalid"}), 403),
        (dict(content="hi"), 415),
    ]:
        r = await client.post("/api/ask", **kwargs)
        assert r.status_code == expected and r.json()["id"] == r.headers["X-Request-Id"]


@pytest.mark.anyio
async def test_context_and_clarification(client):
    async def ask(q, **kw):
        return (await client.post("/api/ask", json={"question": q, **kw})).json()

    assert (await ask("今天"))["status"] == "clarification"
    assert (await ask("销售额", pending="今天"))["summary"]["total"] == 150
    first = await ask("今天各渠道销售额前1")
    second = await ask("改为按地区看", previous=first["plan"])
    assert second["plan"]["top"] == 1 and second["plan"]["group"] == "region"
    assert (await ask("那按天看呢", previous=second["plan"]))["plan"]["top"] is None
    assert (await ask("昨天订单量", previous=first["plan"]))["plan"]["group"] == "total"

import os
from contextlib import asynccontextmanager
from pathlib import Path
import httpx
from pydantic import Field
from .agents.offline import Offline
from .agents.openai import OpenAI
from .harness.contracts import Args
from .harness.loop import Harness, Budget
from .semantic.catalog import Plan, CATALOG
from .tools.retail import build_registry
from .warehouse.demo import seed
from .warehouse.sqlite import Warehouse

ROOT = Path(__file__).resolve().parents[2]
PERMISSIONS = frozenset({"metadata", "aggregate", "respond"})


class Ask(Args):
    question: str = Field(min_length=1, max_length=300, pattern=r"\S")
    previous: Plan | None = None
    pending: str | None = Field(default=None, max_length=300)


class Service:
    def __init__(self, store: Warehouse, model, mode: str, budget=Budget()):
        self.store = store
        self.mode = mode
        self.agent = Harness(model, build_registry(store), PERMISSIONS, budget)

    async def ask(self, req: Ask):
        context = {"coverage": self.store.coverage}
        if req.previous:
            req.previous.validate_range(self.store.coverage)
            context["previous"] = req.previous.model_dump()
        if req.pending:
            context["unresolved_question"] = req.pending
        outcome = await self.agent.run(req.question.strip(), context)
        return dict(**outcome, mode=self.mode, version=CATALOG["version"])


@asynccontextmanager
async def runtime():
    path = os.getenv("DB_PATH")
    db = Path(path) if path else ROOT / "data/demo.sqlite"
    if not path:
        seed(db)
    store = Warehouse(db, "demo")
    mode = os.getenv("PLANNER", "offline")
    if mode in {"rules", "offline"}:
        yield Service(store, Offline(), "offline")
    elif mode == "openai":
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("PLANNER=openai 需要 OPENAI_API_KEY")
        async with httpx.AsyncClient(
            base_url="https://api.openai.com",
            headers={"Authorization": "Bearer " + key},
            timeout=20,
        ) as client:
            yield Service(store, OpenAI(client, os.getenv("OPENAI_MODEL", "gpt-4.1-mini")), mode)
    else:
        raise RuntimeError("PLANNER 仅支持 offline 或 openai")

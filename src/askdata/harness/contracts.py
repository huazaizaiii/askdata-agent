"""Domain-independent ports. Only the observation is returned to the model."""

from dataclasses import dataclass, field
from typing import Any, Protocol
from collections.abc import Awaitable, Callable
from pydantic import BaseModel, ConfigDict


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


@dataclass(frozen=True)
class Call:
    name: str
    arguments: dict
    call_id: str = ""
    wire: list[dict] = field(default_factory=list, repr=False)
    tokens: int = 0


@dataclass(frozen=True)
class Result:
    observation: dict
    artifact: Any = None
    terminal: bool = False


@dataclass(frozen=True)
class Turn:
    call: Call
    observation: dict


@dataclass
class State:
    question: str
    context: dict
    history: list[Turn] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    trace: list[dict] = field(default_factory=list)
    tokens: int = 0


class Model(Protocol):
    async def decide(self, state: State, schemas: list[dict]) -> Call: ...


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[Args]
    execute: Callable[[Args, State], Awaitable[Result]]
    permission: str
    terminal: bool = False


class Rejected(Exception):
    """Recoverable error. Only put safe, actionable messages here."""


class Stopped(Exception):
    def __init__(self, reason: str, status: int = 422, trace=None):
        super().__init__(reason)
        self.status = status
        self.trace = trace or []

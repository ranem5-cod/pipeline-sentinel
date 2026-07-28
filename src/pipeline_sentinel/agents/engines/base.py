"""Provider-agnostic engine contract shared by every backend.

An engine turns (system prompt, user prompt, output schema) into validated JSON,
executing tool calls through the allowlist along the way. Providers differ in
wire format but not in this contract.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pipeline_sentinel.contracts.common import AgentKind

MAX_TOOL_ITERATIONS = 12


class BudgetExhausted(RuntimeError):
    """Raised when an agent would exceed its LLM call or token ceiling."""


class EngineUnavailable(RuntimeError):
    """Raised when a model call could not be completed."""


class CredentialsMissing(EngineUnavailable):
    """No usable credential. Retrying other agents will not help."""


class QuotaExhausted(EngineUnavailable):
    """The account has no remaining quota. Retrying other agents will not help."""


@dataclass
class EngineResponse:
    parsed: dict[str, Any]
    text: str
    tokens_used: int
    tool_calls: list[str] = field(default_factory=list)
    stop_reason: str | None = None


class Engine(Protocol):
    """What the agents require of any backend."""

    def run(
        self,
        agent: AgentKind,
        system: str,
        user_prompt: str,
        output_schema: dict[str, Any],
    ) -> EngineResponse: ...


class BudgetMixin:
    """Shared pre-call budget check. Providers supply _limits and _usage."""

    _limits: Any
    _usage: Any

    def _check_budget(self) -> None:
        if self._usage.llm_calls >= self._limits.max_llm_calls:
            raise BudgetExhausted(
                f"llm_calls budget exhausted "
                f"({self._usage.llm_calls}/{self._limits.max_llm_calls})"
            )
        if self._usage.tokens >= self._limits.max_tokens:
            raise BudgetExhausted(
                f"token budget exhausted ({self._usage.tokens}/{self._limits.max_tokens})"
            )

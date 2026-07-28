"""OpenAI-backed reasoning engine shared by all three agents.

Runs a manual agentic loop rather than a framework abstraction so that every
tool call passes through the allowlist in tools/registry.py. Structured output
is enforced with response_format=json_schema (strict mode), so agents return
validated JSON rather than prose we have to parse.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from pipeline_sentinel.agents.engines.base import (
    MAX_TOOL_ITERATIONS,
    BudgetMixin,
    CredentialsMissing,
    EngineResponse,
    EngineUnavailable,
    QuotaExhausted,
)
from pipeline_sentinel.constants import AGENT_EFFORT, DEFAULT_OPENAI_MODEL
from pipeline_sentinel.contracts.common import AgentKind
from pipeline_sentinel.contracts.run import BudgetLimits, BudgetUsage
from pipeline_sentinel.tools.registry import call_tool, tool_schemas_for

log = logging.getLogger(__name__)

def _to_openai_tools(schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert our tool schemas into OpenAI's function-calling wrapper format."""
    return [
        {
            "type": "function",
            "function": {
                "name": schema["name"],
                "description": schema["description"],
                "parameters": schema["input_schema"],
            },
        }
        for schema in schemas
    ]


def _strictify(schema: dict[str, Any]) -> dict[str, Any]:
    """Make a JSON schema satisfy OpenAI strict mode.

    Strict mode requires additionalProperties:false on every object and demands
    that `required` list *every* property. Our schemas already satisfy this at the
    top level; this walks nested objects (and array items) to be certain, since a
    violation is a hard 400 rather than a silent downgrade.
    """
    if not isinstance(schema, dict):
        return schema

    out = dict(schema)

    if out.get("type") == "object":
        properties = out.get("properties", {})
        out["properties"] = {k: _strictify(v) for k, v in properties.items()}
        out["additionalProperties"] = False
        out["required"] = list(properties)

    if "items" in out:
        out["items"] = _strictify(out["items"])

    # Nullable unions arrive as {"type": ["string", "null"]}, which strict mode
    # accepts as-is; nothing to rewrite there.
    return out


class OpenAIEngine(BudgetMixin):
    """Thin wrapper over Chat Completions with tool-loop and budget enforcement."""

    def __init__(
        self,
        limits: BudgetLimits,
        usage: BudgetUsage,
        model: str = DEFAULT_OPENAI_MODEL,
        client: Any | None = None,
    ) -> None:
        self._limits = limits
        self._usage = usage
        self._model = model
        self._client = client or self._build_client()

    @staticmethod
    def _build_client() -> Any:
        try:
            import openai
        except ImportError as exc:  # pragma: no cover - depends on install extras
            raise EngineUnavailable(
                "openai SDK not installed — run: pip install 'pipeline-sentinel[llm]'"
            ) from exc

        if not os.environ.get("OPENAI_API_KEY"):
            raise CredentialsMissing(
                "no OpenAI credentials found — set OPENAI_API_KEY"
            )
        return openai.OpenAI()

    def run(
        self,
        agent: AgentKind,
        system: str,
        user_prompt: str,
        output_schema: dict[str, Any],
    ) -> EngineResponse:
        """Run one agent turn to completion, executing tools as requested."""
        tools = _to_openai_tools(tool_schemas_for(agent))
        effort = AGENT_EFFORT.get(agent.value, "high")

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_prompt},
        ]
        tool_calls: list[str] = []
        tokens = 0

        for _ in range(MAX_TOOL_ITERATIONS):
            self._check_budget()

            request: dict[str, Any] = {
                "model": self._model,
                "messages": messages,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": f"{agent.value}_output",
                        "strict": True,
                        "schema": _strictify(output_schema),
                    },
                },
                "reasoning_effort": effort,
            }
            if tools:
                request["tools"] = tools

            try:
                response = self._client.chat.completions.create(**request)
            except Exception as exc:  # noqa: BLE001 — normalized below
                name = type(exc).__name__
                if name in ("AuthenticationError", "PermissionDeniedError"):
                    raise CredentialsMissing(f"{name}: {exc}") from exc
                # A 429 can mean "slow down" (retryable) or "no credit"
                # (permanent). Only the latter should abort the run.
                if getattr(exc, "code", None) == "insufficient_quota":
                    raise QuotaExhausted(f"{name}: {exc}") from exc
                raise EngineUnavailable(f"{name}: {exc}") from exc

            self._usage.llm_calls += 1

            usage = getattr(response, "usage", None)
            if usage is not None:
                turn_tokens = (getattr(usage, "prompt_tokens", 0) or 0) + (
                    getattr(usage, "completion_tokens", 0) or 0
                )
                tokens += turn_tokens
                self._usage.tokens += turn_tokens

            choice = response.choices[0]
            message = choice.message
            finish_reason = getattr(choice, "finish_reason", None)

            if finish_reason == "length":
                raise EngineUnavailable("response truncated — raise max_completion_tokens")

            # OpenAI surfaces safety refusals on a dedicated field.
            refusal = getattr(message, "refusal", None)
            if refusal:
                raise EngineUnavailable(f"request declined by safety system: {refusal}")

            requested = getattr(message, "tool_calls", None) or []
            if requested:
                # Echo the assistant turn back verbatim, including the tool calls.
                messages.append(
                    {
                        "role": "assistant",
                        "content": message.content,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.function.name,
                                    "arguments": tc.function.arguments,
                                },
                            }
                            for tc in requested
                        ],
                    }
                )

                for tc in requested:
                    name = tc.function.name
                    tool_calls.append(name)

                    # OpenAI sends arguments as a JSON *string*, which may be
                    # malformed. A bad payload must not abort the run.
                    try:
                        arguments = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError as exc:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": f"Error: arguments were not valid JSON ({exc})",
                            }
                        )
                        continue

                    outcome = call_tool(agent, name, **arguments)
                    is_error = hasattr(outcome, "category")
                    payload = (
                        outcome.model_dump_json()
                        if is_error
                        else json.dumps(outcome, default=str)
                    )
                    # Each tool result is its own message, keyed by call id.
                    messages.append(
                        {"role": "tool", "tool_call_id": tc.id, "content": payload}
                    )
                continue

            text = message.content or ""
            if not text:
                raise EngineUnavailable("model returned no content")

            return EngineResponse(
                parsed=json.loads(text),
                text=text,
                tokens_used=tokens,
                tool_calls=tool_calls,
                stop_reason=finish_reason,
            )

        raise EngineUnavailable(
            f"agent {agent.value} exceeded {MAX_TOOL_ITERATIONS} tool iterations"
        )


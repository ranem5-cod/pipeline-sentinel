"""A stand-in for openai.OpenAI that replays scripted responses.

Lets the orchestrator, tool loop, and alerting pipeline be tested end-to-end
with no API key and no network. Mirrors the Chat Completions response shape:
response.choices[0].message{.content,.tool_calls,.refusal} and .finish_reason.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StubFunction:
    name: str
    arguments: str  # OpenAI sends arguments as a JSON string, not a dict.


@dataclass
class StubToolCall:
    id: str
    function: StubFunction
    type: str = "function"


@dataclass
class StubMessage:
    content: str | None = None
    tool_calls: list[StubToolCall] | None = None
    refusal: str | None = None
    role: str = "assistant"


@dataclass
class StubChoice:
    message: StubMessage
    finish_reason: str = "stop"
    index: int = 0


@dataclass
class StubUsage:
    prompt_tokens: int = 1200
    completion_tokens: int = 400
    total_tokens: int = 1600


@dataclass
class StubResponse:
    choices: list[StubChoice]
    usage: StubUsage = field(default_factory=StubUsage)


class StubCompletions:
    def __init__(self, script: list[StubResponse]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> StubResponse:
        self.calls.append(kwargs)
        if not self._script:
            raise AssertionError("stub client ran out of scripted responses")
        return self._script.pop(0)


class StubChat:
    def __init__(self, script: list[StubResponse]) -> None:
        self.completions = StubCompletions(script)


class StubClient:
    """Mimics the surface the engine touches: client.chat.completions.create(...)."""

    def __init__(self, script: list[StubResponse]) -> None:
        self.chat = StubChat(script)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.chat.completions.calls


def json_response(payload: dict[str, Any], **usage: int) -> StubResponse:
    return StubResponse(
        choices=[StubChoice(message=StubMessage(content=json.dumps(payload)))],
        usage=StubUsage(**usage) if usage else StubUsage(),
    )


def tool_use_response(tool_id: str, name: str, tool_input: dict[str, Any]) -> StubResponse:
    return StubResponse(
        choices=[
            StubChoice(
                message=StubMessage(
                    content=None,
                    tool_calls=[
                        StubToolCall(
                            id=tool_id,
                            function=StubFunction(name=name, arguments=json.dumps(tool_input)),
                        )
                    ],
                ),
                finish_reason="tool_calls",
            )
        ]
    )


def malformed_tool_arguments_response(tool_id: str, name: str) -> StubResponse:
    """A tool call whose arguments are not valid JSON."""
    return StubResponse(
        choices=[
            StubChoice(
                message=StubMessage(
                    content=None,
                    tool_calls=[
                        StubToolCall(
                            id=tool_id,
                            function=StubFunction(name=name, arguments="{not valid json"),
                        )
                    ],
                ),
                finish_reason="tool_calls",
            )
        ]
    )


def refusal_response() -> StubResponse:
    return StubResponse(
        choices=[
            StubChoice(
                message=StubMessage(content=None, refusal="I can't help with that."),
                finish_reason="stop",
            )
        ]
    )

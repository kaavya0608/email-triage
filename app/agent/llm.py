"""LLM client abstraction.

The agent depends on the small `LLMClient` protocol, not on LangChain directly,
so tests can swap in `FakeLLM` and run instantly without Ollama.
"""

from collections import deque
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from app.agent.schemas import TOOL_ARG_MODELS, RawToolCall
from app.core.config import get_settings

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    async def structured(self, schema: type[T], system: str, user: str) -> T:
        """Return the model's answer parsed into `schema`."""
        ...

    async def tool_calls(self, tool_names: list[str], system: str, user: str) -> list[RawToolCall]:
        """Let the model pick tools (native function calling). Not validated yet."""
        ...


def _tool_spec(name: str) -> dict[str, Any]:
    model = TOOL_ARG_MODELS[name]
    schema = model.model_json_schema()
    schema.pop("title", None)
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": (model.__doc__ or name).strip(),
            "parameters": schema,
        },
    }


class OllamaLLM:
    def __init__(self, model: str | None = None, base_url: str | None = None):
        from langchain_ollama import ChatOllama

        settings = get_settings()
        self._chat = ChatOllama(
            model=model or settings.ollama_model,
            base_url=base_url or settings.ollama_base_url,
            temperature=0,
            num_ctx=8192,
        )

    async def structured(self, schema: type[T], system: str, user: str) -> T:
        runnable = self._chat.with_structured_output(schema, method="json_schema")
        try:
            result = await runnable.ainvoke([("system", system), ("human", user)])
        except Exception as exc:  # network errors, malformed JSON, validation errors
            raise LLMError(f"structured call failed: {exc}") from exc
        if result is None:
            raise LLMError("model returned no parsable output")
        return result  # type: ignore[return-value]

    async def tool_calls(self, tool_names: list[str], system: str, user: str) -> list[RawToolCall]:
        bound = self._chat.bind_tools([_tool_spec(n) for n in tool_names])
        try:
            message = await bound.ainvoke([("system", system), ("human", user)])
        except Exception as exc:
            raise LLMError(f"tool call failed: {exc}") from exc
        return [RawToolCall(name=c["name"], args=c.get("args") or {}) for c in message.tool_calls]


class FakeLLM:
    """Scripted LLM for tests: returns queued responses in order."""

    def __init__(self, responses: list[Any] | None = None):
        self._queue: deque[Any] = deque(responses or [])
        self.calls: list[dict[str, Any]] = []

    def push(self, *responses: Any) -> None:
        self._queue.extend(responses)

    def _next(self, kind: str, **info: Any) -> Any:
        self.calls.append({"kind": kind, **info})
        if not self._queue:
            raise LLMError(f"FakeLLM has no response queued for {kind}")
        item = self._queue.popleft()
        if isinstance(item, Exception):
            raise item
        return item

    async def structured(self, schema: type[T], system: str, user: str) -> T:
        item = self._next("structured", schema=schema.__name__, system=system, user=user)
        return item if isinstance(item, schema) else schema.model_validate(item)

    async def tool_calls(self, tool_names: list[str], system: str, user: str) -> list[RawToolCall]:
        item = self._next("tool_calls", tools=tool_names, system=system, user=user)
        return [c if isinstance(c, RawToolCall) else RawToolCall(**c) for c in item]

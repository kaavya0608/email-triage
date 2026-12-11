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


class LLMContentFiltered(LLMError):
    """The provider's own safety filter refused the input (e.g. Azure Prompt Shields).

    Treated as an attack signal: the email is quarantined, not marked failed.
    """


def _is_content_filter(exc: Exception) -> bool:
    text = str(exc).lower()
    return "content_filter" in text or "content management policy" in text


def _wrap(exc: Exception, what: str) -> LLMError:
    if _is_content_filter(exc):
        return LLMContentFiltered(f"{what} blocked by provider content filter")
    return LLMError(f"{what} failed: {exc}")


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


class LangChainLLM:
    """Shared implementation for any LangChain chat model with tool calling."""

    _structured_method = "json_schema"

    def __init__(self, chat: Any):
        self._chat = chat

    async def structured(self, schema: type[T], system: str, user: str) -> T:
        runnable = self._chat.with_structured_output(schema, method=self._structured_method)
        try:
            result = await runnable.ainvoke([("system", system), ("human", user)])
        except Exception as exc:  # network errors, malformed JSON, validation errors
            raise _wrap(exc, "structured call") from exc
        if result is None:
            raise LLMError("model returned no parsable output")
        return result  # type: ignore[return-value]

    async def tool_calls(self, tool_names: list[str], system: str, user: str) -> list[RawToolCall]:
        bound = self._chat.bind_tools([_tool_spec(n) for n in tool_names])
        try:
            message = await bound.ainvoke([("system", system), ("human", user)])
        except Exception as exc:
            raise _wrap(exc, "tool call") from exc
        return [RawToolCall(name=c["name"], args=c.get("args") or {}) for c in message.tool_calls]


class OllamaLLM(LangChainLLM):
    """Local model via Ollama (default for development)."""

    def __init__(self, model: str | None = None, base_url: str | None = None):
        from langchain_ollama import ChatOllama

        settings = get_settings()
        super().__init__(ChatOllama(
            model=model or settings.ollama_model,
            base_url=base_url or settings.ollama_base_url,
            temperature=0,
            num_ctx=8192,
        ))


class AzureOpenAILLM(LangChainLLM):
    """Azure OpenAI (used by the cloud deployment).

    Uses function calling for structured output: OpenAI's strict json_schema mode
    rejects schemas with optional fields and defaults, which ours use. Pydantic
    still validates every response afterwards.
    """

    _structured_method = "function_calling"

    def __init__(self) -> None:
        from langchain_openai import AzureChatOpenAI

        s = get_settings()
        if not (s.azure_openai_endpoint and s.azure_openai_api_key):
            raise LLMError("AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY must be set")
        super().__init__(AzureChatOpenAI(
            azure_endpoint=s.azure_openai_endpoint,
            api_key=s.azure_openai_api_key,
            azure_deployment=s.azure_openai_deployment,
            api_version=s.azure_openai_api_version,
            temperature=0,
            timeout=60,
            max_retries=2,
        ))


def make_llm() -> LangChainLLM:
    """Pick the backend from LLM_PROVIDER (ollama | azure_openai)."""
    provider = get_settings().llm_provider
    if provider == "ollama":
        return OllamaLLM()
    if provider == "azure_openai":
        return AzureOpenAILLM()
    raise LLMError(f"Unknown LLM_PROVIDER {provider!r} (use 'ollama' or 'azure_openai')")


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

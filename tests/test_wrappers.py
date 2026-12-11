"""Tests for thin wrappers around external services (Ollama, Google auth, provider wiring),
using stand-ins so no network or real account is needed."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.agent import llm as llm_module
from app.agent.llm import LLMError, OllamaLLM
from app.agent.schemas import Classification
from app.api import deps
from app.integrations import google_auth

# ---------- OllamaLLM ----------


class _Runnable:
    def __init__(self, result=None, exc=None):
        self.result, self.exc, self.messages = result, exc, None

    async def ainvoke(self, messages):
        self.messages = messages
        if self.exc:
            raise self.exc
        return self.result


class _FakeChat:
    def __init__(self, structured=None, tools=None):
        self.structured_runnable = structured or _Runnable()
        self.tools_runnable = tools or _Runnable()
        self.bound_tools = None

    def with_structured_output(self, schema, method):
        assert method == "json_schema"
        return self.structured_runnable

    def bind_tools(self, tools):
        self.bound_tools = tools
        return self.tools_runnable


def _ollama(chat: _FakeChat) -> OllamaLLM:
    client = OllamaLLM.__new__(OllamaLLM)  # skip connecting to a real server
    client._chat = chat
    return client


async def test_ollama_structured_returns_parsed_model():
    expected = Classification(intent="other", confidence=0.8, reasoning="x")
    chat = _FakeChat(structured=_Runnable(result=expected))
    result = await _ollama(chat).structured(Classification, "sys", "user")
    assert result == expected
    assert chat.structured_runnable.messages == [("system", "sys"), ("human", "user")]


async def test_ollama_structured_wraps_errors_and_empty_output():
    with pytest.raises(LLMError, match="structured call failed"):
        await _ollama(_FakeChat(structured=_Runnable(exc=ConnectionError("down")))
                      ).structured(Classification, "s", "u")
    with pytest.raises(LLMError, match="no parsable output"):
        await _ollama(_FakeChat(structured=_Runnable(result=None))
                      ).structured(Classification, "s", "u")


async def test_ollama_tool_calls_maps_langchain_message():
    message = SimpleNamespace(tool_calls=[{"name": "no_action", "args": {"reason": "spam"}},
                                          {"name": "draft_reply", "args": None}])
    chat = _FakeChat(tools=_Runnable(result=message))
    calls = await _ollama(chat).tool_calls(["no_action", "draft_reply"], "s", "u")
    assert [(c.name, c.args) for c in calls] == [("no_action", {"reason": "spam"}),
                                                 ("draft_reply", {})]
    assert [t["function"]["name"] for t in chat.bound_tools] == ["no_action", "draft_reply"]


async def test_ollama_tool_calls_wraps_errors():
    chat = _FakeChat(tools=_Runnable(exc=TimeoutError("slow")))
    with pytest.raises(LLMError, match="tool call failed"):
        await _ollama(chat).tool_calls(["no_action"], "s", "u")


def test_ollama_constructor_uses_settings():
    chat = OllamaLLM()._chat
    assert chat.temperature == 0 and chat.model == llm_module.get_settings().ollama_model


# ---------- Google auth ----------


@pytest.fixture
def google_paths(tmp_path, monkeypatch):
    settings = google_auth.get_settings()
    monkeypatch.setattr(settings, "google_token_file", str(tmp_path / "token.json"))
    monkeypatch.setattr(settings, "google_credentials_file", str(tmp_path / "credentials.json"))
    return tmp_path


def test_load_credentials_without_token_tells_you_what_to_run(google_paths):
    with pytest.raises(google_auth.GoogleAuthError, match="python -m app.integrations"):
        google_auth.load_credentials()


def test_interactive_login_needs_credentials_file(google_paths):
    with pytest.raises(google_auth.GoogleAuthError, match="Missing"):
        google_auth.load_credentials(interactive=True)


def test_valid_saved_token_is_reused(google_paths, monkeypatch):
    (google_paths / "token.json").write_text("{}")
    creds = SimpleNamespace(valid=True)
    monkeypatch.setattr(google_auth.Credentials, "from_authorized_user_file",
                        lambda path, scopes: creds)
    assert google_auth.load_credentials() is creds


def test_expired_token_is_refreshed_and_saved(google_paths, monkeypatch):
    (google_paths / "token.json").write_text("{}")

    class Expired:
        valid, expired, refresh_token = False, True, "r"
        refreshed = False

        def refresh(self, request):
            self.refreshed = True

        def to_json(self):
            return '{"refreshed": true}'

    creds = Expired()
    monkeypatch.setattr(google_auth.Credentials, "from_authorized_user_file",
                        lambda path, scopes: creds)
    assert google_auth.load_credentials() is creds and creds.refreshed
    assert "refreshed" in (google_paths / "token.json").read_text()


def test_scopes_are_least_privilege():
    assert not any("mail.google.com" in s for s in google_auth.SCOPES)  # no full mailbox
    assert not any(s.endswith("/gmail.modify") for s in google_auth.SCOPES)


# ---------- provider wiring in the API ----------


def test_google_providers_return_503_when_not_connected(monkeypatch):
    def broken():
        raise google_auth.GoogleAuthError("no token")

    monkeypatch.setattr(deps, "_google_credentials", broken)
    for provider in (deps.get_email_provider, deps.get_calendar_provider):
        with pytest.raises(HTTPException) as info:
            provider()
        assert info.value.status_code == 503


def test_google_providers_build_real_clients(monkeypatch):
    from app.integrations.calendar import GoogleCalendarClient
    from app.integrations.gmail import GmailClient

    monkeypatch.setattr(deps, "_google_credentials", lambda: "creds")
    monkeypatch.setattr(GmailClient, "from_credentials", classmethod(lambda cls, c: cls(c)))
    monkeypatch.setattr(GoogleCalendarClient, "from_credentials",
                        classmethod(lambda cls, c, cal, tz: cls(c, cal, tz)))
    assert isinstance(deps.get_email_provider(), GmailClient)
    assert isinstance(deps.get_calendar_provider(), GoogleCalendarClient)


# ---------- LLM provider switch ----------


def test_make_llm_picks_backend(monkeypatch):
    from app.agent.llm import AzureOpenAILLM, OllamaLLM, make_llm

    settings = llm_module.get_settings()
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    assert isinstance(make_llm(), OllamaLLM)

    monkeypatch.setattr(settings, "llm_provider", "azure_openai")
    monkeypatch.setattr(settings, "azure_openai_endpoint", "https://x.openai.azure.com/")
    monkeypatch.setattr(settings, "azure_openai_api_key", "test-key")
    llm = make_llm()
    assert isinstance(llm, AzureOpenAILLM)
    assert llm._structured_method == "function_calling"
    assert settings.llm_model_name == "azure_openai:gpt-4.1-mini"

    monkeypatch.setattr(settings, "llm_provider", "gpt-from-the-moon")
    with pytest.raises(LLMError, match="Unknown LLM_PROVIDER"):
        make_llm()


def test_azure_llm_requires_endpoint_and_key(monkeypatch):
    from app.agent.llm import AzureOpenAILLM

    settings = llm_module.get_settings()
    monkeypatch.setattr(settings, "azure_openai_endpoint", "")
    with pytest.raises(LLMError, match="AZURE_OPENAI_ENDPOINT"):
        AzureOpenAILLM()


def test_token_refresh_works_with_read_only_token_file(google_paths, monkeypatch):
    (google_paths / "token.json").write_text("{}")

    class Expired:
        valid, expired, refresh_token = False, True, "r"

        def refresh(self, request):
            pass

        def to_json(self):
            return "{}"

    creds = Expired()
    monkeypatch.setattr(google_auth.Credentials, "from_authorized_user_file",
                        lambda path, scopes: creds)

    def read_only(*args, **kwargs):
        raise PermissionError("read-only file system")

    monkeypatch.setattr(google_auth.Path, "write_text", read_only)
    assert google_auth.load_credentials() is creds


def test_content_filter_errors_are_recognised():
    from app.agent.llm import LLMContentFiltered, _wrap

    blocked = _wrap(Exception("Error code: 400 - {'code': 'content_filter'}"), "structured call")
    assert isinstance(blocked, LLMContentFiltered)
    other = _wrap(Exception("connection refused"), "structured call")
    assert type(other) is LLMError


def test_token_from_env_var_is_used_and_refreshed(google_paths, monkeypatch):
    settings = google_auth.get_settings()
    monkeypatch.setattr(settings, "google_token_json", '{"refresh_token": "r"}')
    refreshed = []

    class Creds:
        valid, refresh_token = False, "r"

        def refresh(self, request):
            refreshed.append(True)

    monkeypatch.setattr(google_auth.Credentials, "from_authorized_user_info",
                        lambda info, scopes: Creds())
    assert isinstance(google_auth.load_credentials(), Creds)
    assert refreshed == [True]

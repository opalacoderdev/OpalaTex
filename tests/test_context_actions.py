"""The context-menu model setting and the routes it gives each action.

`opalatex.context_actions` decides which model answers Translate, Look up and
the inline editor: the chat's (default), a catalog model, or the Claude Code
CLI. A setting that cannot be honoured fails the action; it never falls back
to the chat's model.
"""

import json
from types import SimpleNamespace

import pytest

from opalatex import context_actions
from opalatex.context_actions import (
    ContextActionError,
    ContextActionRoute,
    normalize_setting,
    resolve_route,
)


@pytest.fixture
def stored(monkeypatch, tmp_path):
    """A real ui_settings file in a temp folder, read through `_stored_value`."""
    from opalatex import ui_settings

    monkeypatch.setattr(ui_settings, "_SETTINGS_PATH", tmp_path / "ui_settings.json")

    def _from_file():
        return ui_settings.load_ui_settings().get(context_actions.SETTING_KEY)

    monkeypatch.setattr(context_actions, "_stored_value", _from_file)
    return tmp_path / "ui_settings.json"


@pytest.fixture
def catalog(monkeypatch):
    models = {"openai/gpt-x": {"id": "openai/gpt-x", "name": "gpt-x", "provider": "openai"}}
    monkeypatch.setattr("opalatex.models_store.get_model", lambda model_id: models.get(model_id))
    monkeypatch.setattr("opalatex.models_store.load_models", lambda: list(models.values()))
    return models


# ── the setting ──────────────────────────────────────────────────────────────

def test_an_absent_setting_follows_the_chat():
    assert normalize_setting(None) == {"source": "chat", "model": ""}
    assert normalize_setting({}) == {"source": "chat", "model": ""}


def test_chat_drops_a_stray_model_and_unknown_sources_are_refused():
    assert normalize_setting({"source": "chat", "model": "x"}) == {"source": "chat", "model": ""}
    with pytest.raises(ContextActionError, match="Unknown context-menu model source"):
        normalize_setting({"source": "agy"})


def test_a_catalog_choice_needs_a_model():
    with pytest.raises(ContextActionError, match="Choose a catalog model"):
        normalize_setting({"source": "catalog", "model": " "})


def test_save_and_load_round_trip(stored):
    context_actions.save_setting({"source": "claude_code", "model": " sonnet "})
    assert json.loads(stored.read_text())["context_actions_model"] == {
        "source": "claude_code", "model": "sonnet"}
    assert context_actions.load_setting() == {"source": "claude_code", "model": "sonnet"}


# ── routes ───────────────────────────────────────────────────────────────────

def test_the_default_route_is_the_chats_model():
    route = resolve_route("ollama/glm")
    assert route == ContextActionRoute("litellm", "ollama/glm", "chat")
    assert route.follows_chat


def test_a_catalog_route_ignores_the_chats_model(stored, catalog):
    context_actions.save_setting({"source": "catalog", "model": "openai/gpt-x"})
    assert resolve_route("ollama/glm") == ContextActionRoute("litellm", "openai/gpt-x", "catalog")


def test_a_deleted_catalog_model_fails_instead_of_using_the_chats(stored, catalog):
    context_actions.save_setting({"source": "catalog", "model": "openai/gone"})
    with pytest.raises(ContextActionError, match="no longer in the model catalog"):
        resolve_route("ollama/glm")


def test_a_claude_code_route_carries_its_model(stored):
    context_actions.save_setting({"source": "claude_code", "model": "haiku"})
    assert resolve_route("ollama/glm") == ContextActionRoute("claude_code", "haiku", "claude_code")


def test_an_invalid_stored_value_fails_the_action(monkeypatch):
    monkeypatch.setattr(context_actions, "_stored_value", lambda: {"source": "nope"})
    with pytest.raises(ContextActionError):
        resolve_route("ollama/glm")


# ── Claude Code ──────────────────────────────────────────────────────────────

def test_claude_code_missing_names_the_setting(monkeypatch):
    monkeypatch.setattr(context_actions, "_lookup_claude", lambda refresh=False: (None, ""))
    with pytest.raises(ContextActionError, match="Context-menu model"):
        context_actions.require_claude_executable()


def test_the_cli_agent_is_isolated_and_runs_outside_any_project(monkeypatch, tmp_path):
    monkeypatch.setattr(context_actions, "_lookup_claude",
                        lambda refresh=False: ("/opt/claude", "/opt:/usr/bin"))
    monkeypatch.setattr("opalatex.config.get_opalatex_home", lambda: str(tmp_path))

    agent = context_actions.build_claude_code_agent(
        ContextActionRoute("claude_code", "sonnet", "claude_code"),
        name="t", system_prompt="S",
    )

    assert agent.executable == "/opt/claude" and agent.model == "sonnet"
    assert agent.tools == [] and agent.isolated
    assert agent.cwd == str(tmp_path / "context_actions" / "claude-code")
    assert agent.env["PATH"].split(":")[-2:] == ["/opt", "/usr/bin"]


def test_the_cli_agent_with_tools_needs_a_folder(monkeypatch):
    monkeypatch.setattr(context_actions, "_lookup_claude",
                        lambda refresh=False: ("/opt/claude", ""))
    with pytest.raises(ContextActionError, match="project folder"):
        context_actions.build_claude_code_agent(
            ContextActionRoute("claude_code", "", "claude_code"),
            name="t", system_prompt="S", tools=["Read"],
        )


def test_a_found_claude_is_remembered_and_a_miss_is_not(monkeypatch, tmp_path):
    claude = tmp_path / "claude"
    claude.write_text("")
    calls = []

    def fake_find(agent, path):
        calls.append(path)
        return str(claude) if len(calls) > 1 else None

    monkeypatch.setattr("opalatex.agent_clis.terminal_search_path", lambda: "/x")
    monkeypatch.setattr("opalatex.agent_clis.find_cli", fake_find)
    monkeypatch.setattr(context_actions, "_claude_lookup", None)

    assert context_actions.find_claude_executable() is None
    assert context_actions.find_claude_executable() == str(claude)
    assert context_actions.find_claude_executable() == str(claude)
    assert len(calls) == 2


# ── the actions ──────────────────────────────────────────────────────────────

class FakeCliAgent:
    def __init__(self, response="", final_text=None, budget_exhausted=False, reads=()):
        self.response = response
        self.final_text = response if final_text is None else final_text
        self.budget_exhausted = budget_exhausted
        self.reads = reads
        self.on_tool_start = None
        self.prompts = []

    async def run(self, agent_input):
        self.prompts.append(agent_input.prompt)
        for path in self.reads:
            self.on_tool_start(SimpleNamespace(tool="Read", arguments=json.dumps({"file_path": path})))
        return SimpleNamespace(response=self.response, final_text=self.final_text,
                               budget_exhausted=self.budget_exhausted, truncated=False)


@pytest.fixture
def claude_route(stored):
    context_actions.save_setting({"source": "claude_code", "model": "haiku"})


@pytest.mark.asyncio
async def test_translation_goes_through_the_cli(monkeypatch, claude_route):
    import agenticblocks.blocks.llm.agent as agent_mod
    from opalatex.translation import execute_translation

    built = {}
    fake = FakeCliAgent("```\nO gato dorme.\n```")

    def fake_build(route, **kwargs):
        built.update(route=route, **kwargs)
        return fake

    def no_litellm(**_kwargs):  # pragma: no cover
        raise AssertionError("the LiteLLM agent must not be built")

    monkeypatch.setattr(context_actions, "build_claude_code_agent", fake_build)
    monkeypatch.setattr(agent_mod, "LLMAgentBlock", no_litellm)

    assert await execute_translation("The cat sleeps.", "Portuguese", model="ollama/glm") == "O gato dorme."
    assert built["route"].model == "haiku"
    assert "Portuguese" in built["system_prompt"] and "tools" not in built
    assert fake.prompts == ["The cat sleeps."]


@pytest.mark.asyncio
async def test_lookup_reads_the_project_with_claude_codes_tools(monkeypatch, claude_route, tmp_path):
    from opalatex.snippet_query import SNIPPET_QUERY_MAX_ITERATIONS, execute_snippet_query

    project = tmp_path / "proj"
    project.mkdir()
    built = {}
    fake = FakeCliAgent("It is **4721** (notes.md).",
                        reads=[str(project / "notes.md"), str(project / "notes.md"), "/etc/hosts"])

    def fake_build(route, **kwargs):
        built.update(kwargs)
        return fake

    monkeypatch.setattr(context_actions, "build_claude_code_agent", fake_build)

    result = await execute_snippet_query("excerpt", "What number?", project_path=str(project),
                                         model="ollama/glm")

    assert result.answer == "It is **4721** (notes.md)."
    assert result.files_read == ["notes.md", "/etc/hosts"]
    assert result.model == "Claude Code (haiku)"
    assert built["tools"] == ["Glob", "Grep", "Read"]
    assert built["cwd"] == str(project.resolve())
    assert built["max_turns"] == SNIPPET_QUERY_MAX_ITERATIONS
    assert "Glob, Grep and Read" in built["system_prompt"]
    assert "read_project_file" not in built["system_prompt"]


@pytest.mark.asyncio
async def test_lookup_without_a_project_gives_claude_code_no_tools(monkeypatch, claude_route):
    from opalatex.snippet_query import execute_snippet_query

    built = {}

    def fake_build(route, **kwargs):
        built.update(kwargs)
        return FakeCliAgent("Answer.")

    monkeypatch.setattr(context_actions, "build_claude_code_agent", fake_build)
    await execute_snippet_query("excerpt", "Q?", model="m")
    assert built["tools"] is None and built["cwd"] is None
    assert "read-only access" not in built["system_prompt"]


@pytest.mark.asyncio
async def test_lookup_reports_a_spent_turn_budget(monkeypatch, claude_route):
    from opalatex.snippet_query import execute_snippet_query

    monkeypatch.setattr(context_actions, "build_claude_code_agent",
                        lambda route, **kw: FakeCliAgent("", budget_exhausted=True))
    with pytest.raises(ValueError, match="research budget .*turns"):
        await execute_snippet_query("excerpt", "Q?", model="m")


def _server():
    from opalatex.ide_server import AsyncHTTPServer

    server = AsyncHTTPServer()
    responses = []
    server.send_response = lambda _w, status, body, content_type="text/plain": responses.append(
        (status, json.loads(body.decode("utf-8"))))
    return server, responses


async def _call(server, method, path, payload=None):
    from unittest.mock import AsyncMock

    body = json.dumps(payload or {}).encode("utf-8")
    await server.route_api(method, path, {}, {}, body, AsyncMock())


@pytest.mark.asyncio
async def test_translate_endpoint_reports_a_deleted_catalog_model_as_400(stored, catalog):
    context_actions.save_setting({"source": "catalog", "model": "openai/gone"})
    server, responses = _server()

    await _call(server, "POST", "/api/translate", {"text": "x", "model": "ollama/glm"})

    status, body = responses[0]
    assert status == 400
    assert "no longer in the model catalog" in body["error"]


@pytest.mark.asyncio
async def test_settings_endpoint_saves_and_describes(stored, catalog, monkeypatch):
    monkeypatch.setattr(context_actions, "_lookup_claude", lambda refresh=False: (None, ""))
    server, responses = _server()

    await _call(server, "POST", "/api/settings/context-actions",
                {"context_actions_model": {"source": "catalog", "model": "openai/gpt-x"}})
    await _call(server, "GET", "/api/settings/context-actions")
    await _call(server, "POST", "/api/settings/context-actions",
                {"context_actions_model": {"source": "catalog", "model": ""}})

    assert responses[0] == (200, {"success": True, "context_actions_model": {
        "source": "catalog", "model": "openai/gpt-x"}})
    status, info = responses[1]
    assert status == 200
    assert info["context_actions_model"] == {"source": "catalog", "model": "openai/gpt-x"}
    assert [m["id"] for m in info["models"]] == ["openai/gpt-x"]
    assert info["claude_code"]["found"] is False and "was not found" in info["claude_code"]["problem"]
    assert "sonnet" in info["claude_code"]["model_suggestions"]
    assert responses[2][0] == 400
    # The refused save left the setting as it was.
    assert context_actions.load_setting() == {"source": "catalog", "model": "openai/gpt-x"}


# ── the inline editor (agent_stdin) ──────────────────────────────────────────

def _inline_request(**extra):
    return {
        "agent": "inline_editor",
        "model": "ollama/chat-model",
        "system_prompt": "Return a replacement.",
        "prompt": "Replace this text.",
        "tools": [],
        "inline_response_contract": "replacement_only",
        "model_params": {"max_tokens": 123, "temperature": 0.9},
        **extra,
    }


@pytest.fixture
def stdin_env(monkeypatch):
    import opalatex.agent_stdin as stdin_mod

    events = []
    monkeypatch.setattr(stdin_mod, "print_event", lambda event, data: events.append((event, data)))
    monkeypatch.setattr(stdin_mod, "current_project", None)
    monkeypatch.setattr(stdin_mod, "current_store", None)
    monkeypatch.setattr(stdin_mod, "current_memgpt", None)
    return stdin_mod, events


@pytest.mark.asyncio
async def test_inline_editor_runs_on_claude_code(monkeypatch, claude_route, stdin_env):
    stdin_mod, events = stdin_env
    built = {}
    fake = FakeCliAgent("The system is functional.")
    fake.model = "haiku"
    fake.tools = []

    def fake_build(route, **kwargs):
        built.update(route=route, **kwargs)
        return fake

    def no_litellm(**_kwargs):  # pragma: no cover
        raise AssertionError("the LiteLLM agent must not be built")

    def no_wrap(_agent):  # pragma: no cover
        raise AssertionError("a CLI agent has no completion call to wrap")

    monkeypatch.setattr(context_actions, "build_claude_code_agent", fake_build)
    monkeypatch.setattr(stdin_mod, "LLMAgentBlock", no_litellm)
    monkeypatch.setattr("opalatex.litellm_compat.wrap_agent_litellm_compat", no_wrap)

    await stdin_mod.handle_run(_inline_request())

    assert events == [("agent_response", {"response": "The system is functional."})]
    assert built["route"].model == "haiku" and built["name"] == "inline_editor"
    assert built["system_prompt"].startswith("Return a replacement.")
    assert fake.prompts == ["Replace this text."]


@pytest.mark.asyncio
async def test_inline_editor_reports_a_missing_claude_code(monkeypatch, claude_route, stdin_env):
    stdin_mod, events = stdin_env
    monkeypatch.setattr(context_actions, "_lookup_claude", lambda refresh=False: (None, ""))

    await stdin_mod.handle_run(_inline_request())

    assert events[0][0] == "error" and "Claude Code was not found" in events[0][1]["message"]
    assert events[-1] == ("agent_finished", {"agent": "inline_editor"})


@pytest.mark.asyncio
async def test_inline_editor_on_a_catalog_model_drops_the_chats_parameters(
    monkeypatch, stored, catalog, stdin_env,
):
    import opalatex.config as config_mod

    stdin_mod, events = stdin_env
    context_actions.save_setting({"source": "catalog", "model": "openai/gpt-x"})
    captured = {}

    class FakeInlineAgent:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.model = kwargs["model"]
            self.model_kargs = kwargs["model_kwargs"]

        async def _acompletion(self, *args, **kwargs):
            return None

        async def run(self, agent_input):
            return SimpleNamespace(response="ok")

    def no_role_override(*_args, **_kwargs):  # pragma: no cover
        raise AssertionError("an explicit choice is not overridden by agents.yaml")

    monkeypatch.setattr(stdin_mod, "LLMAgentBlock", FakeInlineAgent)
    monkeypatch.setattr("opalatex.litellm_compat.wrap_agent_litellm_compat", lambda agent: agent)
    monkeypatch.setattr(config_mod, "get_agent_model", no_role_override)
    overrides = []

    def fake_kwargs(_name, model_override=None):
        overrides.append(model_override)
        return {}

    monkeypatch.setattr(config_mod, "get_agent_llm_kwargs", fake_kwargs)
    monkeypatch.setattr(config_mod, "model_supports_thinking", lambda _model: False)

    await stdin_mod.handle_run(_inline_request())

    assert events == [("agent_response", {"response": "ok"})]
    assert captured["model"] == "openai/gpt-x"
    assert overrides == ["openai/gpt-x"]
    assert "max_tokens" not in captured["model_kwargs"]
    assert "temperature" not in captured["model_kwargs"]
    assert captured["model_kwargs"]["stream"] is False

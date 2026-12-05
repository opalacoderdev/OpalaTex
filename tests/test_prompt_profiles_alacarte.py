"""The ``alacarte`` prompt profile: a bare chat prompt plus chosen feature groups.

With no feature selected the main agent holds no tools and its request is a
plain chat -- the date and one line, no tool declarations, no framework rules.
Each feature group the user adds in the Edit Models UI ("Add features") grants
its tools and the prompt text that describes them, and nothing else.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from opalatex.memgpt_runtime import build_chat_orchestrator
from opalatex.project import ProjectData
from opalatex.prompt_profiles import (
    ALACARTE_BASE_TOKENS,
    ALACARTE_TOOL_CONTRACT_TOKENS,
    BASELINE_SHARE,
    FEATURE_IDS,
    PROMPT_FEATURES,
    alacarte_estimated_tokens,
    alacarte_tool_names,
    get_feature,
    min_context_tokens,
    normalize_features,
    normalize_profile,
)

#: Same conservative estimate as tests/test_prompt_profiles_tiny.py.
_CHARS_PER_TOKEN = 3.4

#: Main-agent tools no feature group grants, and why: core memory is rendered
#: into the prompt with the memory feature, and `create_plan` is plan mode's own
#: affordance, held there whatever is selected.
_UNGROUPED = {"read_core_memory", "create_plan"}


def _project(tmp_path, mode="auto"):
    project = ProjectData(
        name="t", project_name="t",
        project_path=str(tmp_path), model="ollama_chat/small-model",
    )
    project.mode = mode
    return project


def _worst_case_project(tmp_path, mode="auto"):
    """The project a group costs the most in: one that writes to the user memory,
    so the memory group holds its tools too."""
    project = _project(tmp_path, mode)
    project.user_memory_mode = "write"
    return project


def _alacarte(monkeypatch, features):
    import opalatex.config as config
    monkeypatch.setattr(config, "model_prompt_profile", lambda _model: "alacarte")
    monkeypatch.setattr(config, "model_prompt_features", lambda _model: list(features))


def _full_toolset(tmp_path, monkeypatch, mode):
    """Every tool the main agent can hold, the user-memory tools included: a
    project holds those only when it writes to the user memory."""
    import opalatex.config as config
    monkeypatch.setattr(config, "model_prompt_profile", lambda _model: "full")
    project = _project(tmp_path, mode)
    project.user_memory_mode = "write"
    return {tool.name for tool in build_chat_orchestrator(project, None).tools}


def _request_tokens(agent):
    from agenticblocks.tools.a2a_bridge import block_to_tool_schema
    tools = [] if agent._runs_as_plain_chat() else agent.tools
    schemas = json.dumps([block_to_tool_schema(tool) for tool in tools]) if tools else ""
    return (len(agent._build_system_prompt()) + len(schemas)) / _CHARS_PER_TOKEN


def _answer(content):
    message = SimpleNamespace(content=content, tool_calls=None, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


# --- registry ---------------------------------------------------------------

def test_the_profile_is_registered():
    assert normalize_profile("alacarte") == "alacarte"
    assert normalize_profile(" ALACARTE ") == "alacarte"


def test_no_tool_belongs_to_two_groups():
    seen = {}
    for feature in PROMPT_FEATURES:
        for name in feature.tools:
            assert name not in seen, f"{name} in {seen.get(name)} and {feature.id}"
            seen[name] = feature.id


def test_every_grouped_tool_exists_and_every_tool_has_a_group(tmp_path, monkeypatch):
    """A renamed tool must be renamed in PROMPT_FEATURES too, and a new main-agent
    tool must be given a group (or a reason in _UNGROUPED)."""
    full = _full_toolset(tmp_path, monkeypatch, "auto") | _full_toolset(tmp_path, monkeypatch, "plan")
    grouped = {name for feature in PROMPT_FEATURES for name in feature.tools}
    assert grouped - full == set()
    assert full - grouped - _UNGROUPED == set()


@pytest.mark.parametrize("raw, expected", [
    (None, []), ([], []), (["web", "WEB", " read "], ["web", "read"]),
    (["ask", "web", "bogus"], ["web", "ask"]), ("web, memory", ["web", "memory"]),
])
def test_normalize_features_keeps_known_ids_in_dialog_order(raw, expected):
    assert normalize_features(raw) == expected


def test_min_context_grows_with_the_selection():
    assert min_context_tokens("alacarte") == 4096
    assert min_context_tokens("alacarte", ["web"]) == 4096
    everything = min_context_tokens("alacarte", FEATURE_IDS)
    assert everything >= alacarte_estimated_tokens(FEATURE_IDS) / BASELINE_SHARE
    assert min_context_tokens("full", FEATURE_IDS) == min_context_tokens("full")


# --- catalog and CLI --------------------------------------------------------

def test_the_catalog_keeps_the_selected_features():
    from opalatex.models_store import _model_extra_json, normalize_model_entry

    entry = normalize_model_entry({
        "id": "ollama/x", "name": "x", "prompt_profile": "alacarte",
        "prompt_features": ["read", "web", "nope"],
    })
    assert entry["prompt_profile"] == "alacarte"
    assert entry["prompt_features"] == ["web", "read"]
    # No column of its own: it travels in extra_json.
    assert json.loads(_model_extra_json(entry))["prompt_features"] == ["web", "read"]
    assert normalize_model_entry({"id": "ollama/x", "name": "x"})["prompt_features"] == []


def test_the_cli_reads_a_feature_list():
    from opalatex.cli_catalog import ArgumentError, _coerce

    assert _coerce("prompt_features", "read,web", "prompt_features") == ["web", "read"]
    assert _coerce("prompt_features", "none", "prompt_features") == []
    with pytest.raises(ArgumentError, match="web, memory"):
        _coerce("prompt_features", "web,teleport", "prompt_features")


# --- the agent --------------------------------------------------------------

def test_no_feature_is_a_plain_chat(tmp_path, monkeypatch):
    _alacarte(monkeypatch, [])
    agent = build_chat_orchestrator(_project(tmp_path, "auto"), None)

    assert agent.tools == []
    assert agent._runs_as_plain_chat()
    prompt = agent._build_system_prompt()
    assert prompt.startswith("Today is ")
    assert "You are a helpful assistant." in prompt
    for absent in ("MEMGPT", "## Current Project", "Mode:", "native tool", "Core Memory"):
        assert absent not in prompt, absent

    sent = []

    async def fake_acompletion(messages, **kwargs):
        sent.append(kwargs)
        return _answer("Hello!")

    agent._acompletion = fake_acompletion
    from agenticblocks.blocks.llm.agent import AgentInput
    asyncio.run(agent.run(AgentInput(prompt="hi")))
    assert "tools" not in sent[0] and "tool_choice" not in sent[0]


def test_no_feature_still_plans_with_create_plan(tmp_path, monkeypatch):
    _alacarte(monkeypatch, [])
    agent = build_chat_orchestrator(_project(tmp_path, "plan"), None)
    assert [tool.name for tool in agent.tools] == ["create_plan"]
    assert not agent._runs_as_plain_chat()
    assert "Mode: plan" in agent.system_prompt


@pytest.mark.parametrize("features", [["web"], ["web", "memory"], ["read", "write", "commands"], ["ide", "ask"]])
def test_the_agent_holds_exactly_the_selected_groups(tmp_path, monkeypatch, features):
    _alacarte(monkeypatch, features)
    project = _project(tmp_path, "auto")
    # A project that writes to the user memory holds every tool the groups grant.
    project.user_memory_mode = "write"
    agent = build_chat_orchestrator(project, None)
    assert {tool.name for tool in agent.tools} == alacarte_tool_names(features)


def test_the_user_memory_tools_need_the_project_to_write_to_it(tmp_path, monkeypatch):
    _alacarte(monkeypatch, ["memory"])
    for mode, held in (("off", False), ("read", False), ("write", True)):
        project = _project(tmp_path, "auto")
        project.user_memory_mode = mode
        names = {tool.name for tool in build_chat_orchestrator(project, None).tools}
        assert ("append_user_memory" in names) is held, mode
        assert ("forget_user_memory" in names) is held, mode


def test_planning_withholds_writes_and_commands(tmp_path, monkeypatch):
    _alacarte(monkeypatch, ["read", "write", "commands"])
    names = {tool.name for tool in build_chat_orchestrator(_project(tmp_path, "plan"), None).tools}
    assert "create_plan" in names and "read_file" in names
    assert not {"write_file", "edit_file", "run_command"} & names


def test_core_memory_is_shown_only_with_the_memory_feature(tmp_path, monkeypatch):
    project = _project(tmp_path)
    project.use_shared_memory = True
    project.core_memory = "The user prefers short answers."

    _alacarte(monkeypatch, ["web"])
    assert "short answers" not in build_chat_orchestrator(project, None).system_prompt
    _alacarte(monkeypatch, ["memory"])
    assert "short answers" in build_chat_orchestrator(project, None).system_prompt


def test_each_feature_brings_only_its_own_blocks(tmp_path, monkeypatch):
    _alacarte(monkeypatch, ["web"])
    web_only = build_chat_orchestrator(_project(tmp_path), None).system_prompt
    assert "web_search" in web_only
    for absent in ("## Current Project", "helper policy", "## The IDE you work in",
                   "start_team", "register_monitor", "edit_file"):
        assert absent not in web_only, absent

    _alacarte(monkeypatch, ["ide"])
    ide = build_chat_orchestrator(_project(tmp_path), None).system_prompt
    assert "## The IDE you work in" in ide
    # The map names only the window parts the agent holds.
    assert "reveal_in_pdf" in ide and "compile_latex" not in ide

    _alacarte(monkeypatch, ["skills"])
    assert "helper policy" in build_chat_orchestrator(_project(tmp_path), None).system_prompt


# --- size -------------------------------------------------------------------

def test_each_group_estimate_covers_what_it_adds(tmp_path, monkeypatch):
    """The dialog shows each group's cost and the form warns from their sum, so
    an estimate may round up but never fall below what the group adds."""
    _alacarte(monkeypatch, [])
    base = _request_tokens(build_chat_orchestrator(_project(tmp_path), None))
    assert base <= ALACARTE_BASE_TOKENS
    _alacarte(monkeypatch, ["ask"])
    with_ask = _request_tokens(build_chat_orchestrator(_project(tmp_path), None))
    contract = with_ask - base - get_feature("ask").tokens
    assert contract <= ALACARTE_TOOL_CONTRACT_TOKENS

    for feature in PROMPT_FEATURES:
        _alacarte(monkeypatch, [feature.id])
        added = _request_tokens(build_chat_orchestrator(_worst_case_project(tmp_path), None)) - base
        if feature.tools:
            added -= ALACARTE_TOOL_CONTRACT_TOKENS
        assert added <= feature.tokens, f"{feature.id}: adds ~{added:.0f}, estimated {feature.tokens}"
        assert feature.tokens <= max(added, 0) * 1.5 + 300, (
            f"{feature.id}: estimate {feature.tokens} is far above the ~{added:.0f} it adds"
        )


@pytest.mark.parametrize("mode", ["auto", "plan"])
def test_every_feature_fits_the_minimum_of_the_selection(tmp_path, monkeypatch, mode):
    _alacarte(monkeypatch, FEATURE_IDS)
    agent = build_chat_orchestrator(_worst_case_project(tmp_path, mode), None)
    budget = min_context_tokens("alacarte", FEATURE_IDS) * BASELINE_SHARE
    assert _request_tokens(agent) <= budget

"""The main agent's prompt: features say what it can do, the profile how much it is told.

Each model in the catalog carries a selection of feature groups
(`prompt_profiles.PROMPT_FEATURES`) and a profile, ``detailed`` or ``concise``.
With no feature selected the main agent holds no tools and its request is a
plain chat. Each selected group grants its tools and the prompt text that
describes them: the SKILL.md sections marked with it under ``detailed``, one
line under ``concise``. A new model starts with the default selection (web,
commands, latex, ask); catalogs written with the legacy profiles are migrated
to the features that keep their tools (tests/test_models_store.py).
"""
import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from opalatex.memgpt_runtime import build_chat_orchestrator
from opalatex.project import ProjectData
from opalatex.prompt_profiles import (
    BASE_TOKENS,
    BASELINE_SHARE,
    DEFAULT_FEATURES,
    DEFAULT_PROFILE,
    FEATURE_IDS,
    PROFILE_NAMES,
    PROMPT_FEATURES,
    TOOL_CONTRACT_TOKENS,
    estimated_tokens,
    feature_tool_names,
    migrate_profile,
    min_context_tokens,
    normalize_features,
    normalize_profile,
    render_detailed_body,
)

#: A conservative estimate of characters per token.
_CHARS_PER_TOKEN = 3.4

#: Main-agent tools no feature group grants: `create_plan` is plan mode's own
#: affordance, held there whatever is selected.
_UNGROUPED = {"create_plan"}

_ORCHESTRATOR_SKILL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills", "chat-orchestrator", "SKILL.md"
)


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


def _model(monkeypatch, profile, features):
    import opalatex.config as config
    monkeypatch.setattr(config, "model_prompt_profile", lambda _model: profile)
    monkeypatch.setattr(config, "model_prompt_features", lambda _model: list(features))


def _whole_toolset(tmp_path, monkeypatch, mode):
    """Every tool the main agent can hold, the user-memory tools included: a
    project holds those only when it writes to the user memory."""
    _model(monkeypatch, DEFAULT_PROFILE, FEATURE_IDS)
    return {tool.name for tool in build_chat_orchestrator(_worst_case_project(tmp_path, mode), None).tools}


def _request_tokens(agent):
    from agenticblocks.tools.a2a_bridge import block_to_tool_schema
    tools = [] if agent._runs_as_plain_chat() else agent.tools
    schemas = json.dumps([block_to_tool_schema(tool) for tool in tools]) if tools else ""
    return (len(agent._build_system_prompt()) + len(schemas)) / _CHARS_PER_TOKEN


def _answer(content):
    message = SimpleNamespace(content=content, tool_calls=None, reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _skill_body():
    from opalatex.skills import parse_skill_md
    return parse_skill_md(os.path.dirname(_ORCHESTRATOR_SKILL))["body"]


# --- registry ---------------------------------------------------------------

def test_two_profiles_in_interface_order():
    assert PROFILE_NAMES == ("detailed", "concise")
    assert DEFAULT_PROFILE == "detailed"
    assert normalize_profile(" CONCISE ") == "concise"
    assert normalize_profile("bogus") == "detailed"


def test_the_default_selection_talks_searches_runs_compiles_and_asks():
    assert DEFAULT_FEATURES == ("web", "commands", "latex", "ask")
    assert feature_tool_names(DEFAULT_FEATURES) == {
        "web_search", "run_command", "run_python_script", "run_background_command",
        "run_interactive_command", "compile_latex", "export_tex_to_docx", "ask_question",
    }


def test_latex_and_documents_are_separate_groups():
    assert feature_tool_names(["latex"]) == {"compile_latex", "export_tex_to_docx"}
    assert feature_tool_names(["documents"]) == {"create_docx_file", "create_pptx_file"}


def test_no_tool_belongs_to_two_groups():
    seen = {}
    for feature in PROMPT_FEATURES:
        for name in feature.tools:
            assert name not in seen, f"{name} in {seen.get(name)} and {feature.id}"
            seen[name] = feature.id


def test_every_grouped_tool_exists_and_every_tool_has_a_group(tmp_path, monkeypatch):
    """A renamed tool must be renamed in PROMPT_FEATURES too, and a new main-agent
    tool must be given a group (or a reason in _UNGROUPED)."""
    whole = _whole_toolset(tmp_path, monkeypatch, "auto") | _whole_toolset(tmp_path, monkeypatch, "plan")
    grouped = {name for feature in PROMPT_FEATURES for name in feature.tools}
    assert grouped - whole == set()
    assert whole - grouped - _UNGROUPED == set()


@pytest.mark.parametrize("raw, expected", [
    (None, []), ([], []), (["web", "WEB", " read "], ["web", "read"]),
    (["ask", "web", "bogus"], ["web", "ask"]), ("web, memory", ["web", "memory"]),
])
def test_normalize_features_keeps_known_ids_in_dialog_order(raw, expected):
    assert normalize_features(raw) == expected


@pytest.mark.parametrize("legacy, features, expected", [
    ("full", [], ("detailed", list(FEATURE_IDS))),
    ("light", ["web"], ("concise", list(FEATURE_IDS))),
    ("tiny", [], ("concise", ["web", "memory", "read", "write", "commands", "ask"])),
    ("alacarte", ["documents", "ask"], ("concise", ["latex", "documents", "ask"])),
    ("alacarte", None, ("concise", [])),
    ("concise", ["web"], ("concise", ["web"])),
    ("detailed", [], ("detailed", [])),
    ("detailed", None, ("detailed", list(DEFAULT_FEATURES))),
    (None, None, ("detailed", list(DEFAULT_FEATURES))),
])
def test_migrate_profile(legacy, features, expected):
    assert migrate_profile(legacy, features) == expected


def test_the_tiny_migration_keeps_every_tool_tiny_held():
    held_by_tiny = {
        "ask_question", "get_project_overview", "search_code", "read_file", "read_content_pos",
        "web_search", "append_core_memory", "search_conversation_history", "write_file",
        "edit_file", "run_command",
    }
    assert held_by_tiny <= feature_tool_names(migrate_profile("tiny", [])[1])


def test_min_context_grows_with_the_selection_and_the_profile():
    for profile in PROFILE_NAMES:
        assert min_context_tokens(profile, []) == 4096
        everything = min_context_tokens(profile, FEATURE_IDS)
        assert everything >= estimated_tokens(profile, FEATURE_IDS) / BASELINE_SHARE
    assert min_context_tokens("detailed", DEFAULT_FEATURES) >= min_context_tokens("concise", DEFAULT_FEATURES)
    # Every feature in detail is what the full profile asked for.
    assert min_context_tokens("detailed", FEATURE_IDS) == 65536  # every group, detailed: ~25.5k tokens, past 75% of a 32k window


# --- the detailed body ------------------------------------------------------

def test_the_markers_are_balanced_and_name_known_features():
    body = _skill_body()
    for features in ([], FEATURE_IDS, DEFAULT_FEATURES):
        for holds_tools in (False, True):
            rendered = render_detailed_body(body, features, holds_tools=holds_tools)
            assert "<!--" not in rendered


@pytest.mark.parametrize("text, error", [
    ("<!-- if teleport -->\nx\n<!-- endif -->", "unknown feature"),
    ("<!-- if web -->\nx", "without a matching"),
    ("x\n<!-- endif -->", "without a matching"),
])
def test_a_broken_marker_fails_loudly(text, error):
    with pytest.raises(ValueError, match=error):
        render_detailed_body(text, FEATURE_IDS, holds_tools=True)


def test_blocks_nest_and_any_listed_feature_opens_one():
    text = "a\n<!-- if web|read -->\nb\n<!-- if ask -->\nc\n<!-- endif -->\n<!-- endif -->\nd"
    assert render_detailed_body(text, ["read"], holds_tools=True) == "a\nb\nd"
    assert render_detailed_body(text, ["web", "ask"], holds_tools=True) == "a\nb\nc\nd"
    assert render_detailed_body(text, ["ask"], holds_tools=True) == "a\nd"


def test_the_detailed_body_names_only_tools_the_agent_holds_in_its_tool_list():
    """The *Your Direct Tools* section must not offer a tool the selection does not grant."""
    every_tool = {name for feature in PROMPT_FEATURES for name in feature.tools}
    for features in (DEFAULT_FEATURES, ["read"], ["web", "memory"], ["ide"]):
        rendered = render_detailed_body(_skill_body(), features, holds_tools=True)
        section = rendered.split("## Your Direct Tools", 1)[1].split("\n## ", 1)[0]
        named = {name for name in every_tool if f"`{name}`" in section}
        assert named <= feature_tool_names(features), (features, named - feature_tool_names(features))


def test_a_plain_chat_body_has_no_tool_contract():
    rendered = render_detailed_body(_skill_body(), [], holds_tools=False)
    for absent in ("## Your Direct Tools", "new_heartbeat", "PRIMARY RULE", "## Skills and Helpers",
                   "web_search", "Never serialize a tool call"):
        assert absent not in rendered, absent
    assert "## Native Commands" in rendered and "## User Communication" in rendered


# --- the agent --------------------------------------------------------------

@pytest.mark.parametrize("profile", PROFILE_NAMES)
def test_no_feature_is_a_plain_chat(tmp_path, monkeypatch, profile):
    _model(monkeypatch, profile, [])
    agent = build_chat_orchestrator(_project(tmp_path, "auto"), None)

    assert agent.tools == []
    assert agent._runs_as_plain_chat()
    prompt = agent._build_system_prompt()
    assert prompt.startswith("Today is ")
    for absent in ("MEMGPT", "Mode:", "SYSTEM ALERT", "provider-native", "Core Memory", "web_search"):
        assert absent not in prompt, absent

    sent = []

    async def fake_acompletion(messages, **kwargs):
        sent.append(kwargs)
        return _answer("Hello!")

    agent._acompletion = fake_acompletion
    from agenticblocks.blocks.llm.agent import AgentInput
    asyncio.run(agent.run(AgentInput(prompt="hi")))
    assert "tools" not in sent[0] and "tool_choice" not in sent[0]


@pytest.mark.parametrize("profile", PROFILE_NAMES)
def test_no_feature_still_plans_with_create_plan(tmp_path, monkeypatch, profile):
    _model(monkeypatch, profile, [])
    agent = build_chat_orchestrator(_project(tmp_path, "plan"), None)
    assert [tool.name for tool in agent.tools] == ["create_plan"]
    assert not agent._runs_as_plain_chat()
    assert "create_plan" in agent.system_prompt


@pytest.mark.parametrize("profile", PROFILE_NAMES)
@pytest.mark.parametrize("features", [
    ["web"], ["web", "memory"], ["read", "write", "commands"], ["ide", "ask"], list(DEFAULT_FEATURES),
])
def test_the_agent_holds_exactly_the_selected_groups(tmp_path, monkeypatch, profile, features):
    _model(monkeypatch, profile, features)
    agent = build_chat_orchestrator(_worst_case_project(tmp_path), None)
    assert {tool.name for tool in agent.tools} == feature_tool_names(features)


def test_every_feature_in_detail_holds_what_the_full_profile_held(tmp_path, monkeypatch):
    """The detailed profile with every feature is the prompt large models always
    got: the same toolset in every mode, and the same sections."""
    for mode in ("auto", "plan", "edit"):
        _model(monkeypatch, "detailed", FEATURE_IDS)
        agent = build_chat_orchestrator(_worst_case_project(tmp_path, mode), None)
        assert {tool.name for tool in agent.tools} == _whole_toolset(tmp_path, monkeypatch, mode)
        prompt = agent.system_prompt
        for heading in ("TOOL USE - web_search", "## PRIMARY RULE", "## Your Direct Tools",
                        "## Skills and Helpers", "### Routing procedure", "## Writing a Helper Context",
                        "## Paths: Verify", "## Large Files and Logs", "## Memory", "## Native Commands",
                        "SYSTEM ALERT", "helper policy", "## Current Project"):
            assert heading in prompt, (mode, heading)


def test_the_user_memory_tools_need_the_project_to_write_to_it(tmp_path, monkeypatch):
    _model(monkeypatch, "concise", ["memory"])
    for mode, held in (("off", False), ("read", False), ("write", True)):
        project = _project(tmp_path, "auto")
        project.user_memory_mode = mode
        names = {tool.name for tool in build_chat_orchestrator(project, None).tools}
        assert ("append_user_memory" in names) is held, mode
        assert ("forget_user_memory" in names) is held, mode


@pytest.mark.parametrize("profile", PROFILE_NAMES)
def test_planning_withholds_writes_and_commands(tmp_path, monkeypatch, profile):
    _model(monkeypatch, profile, ["read", "write", "commands"])
    names = {tool.name for tool in build_chat_orchestrator(_project(tmp_path, "plan"), None).tools}
    assert "create_plan" in names and "read_file" in names
    assert not {"write_file", "edit_file", "run_command"} & names


@pytest.mark.parametrize("profile", PROFILE_NAMES)
def test_core_memory_is_shown_only_with_the_memory_feature(tmp_path, monkeypatch, profile):
    project = _project(tmp_path)
    project.use_shared_memory = True
    project.core_memory = "The user prefers short answers."

    _model(monkeypatch, profile, ["web"])
    assert "short answers" not in build_chat_orchestrator(project, None).system_prompt
    _model(monkeypatch, profile, ["memory"])
    assert "short answers" in build_chat_orchestrator(project, None).system_prompt


@pytest.mark.parametrize("profile", PROFILE_NAMES)
def test_each_feature_brings_only_its_own_blocks(tmp_path, monkeypatch, profile):
    _model(monkeypatch, profile, ["web"])
    web_only = build_chat_orchestrator(_project(tmp_path), None).system_prompt
    assert "web_search" in web_only
    for absent in ("helper policy", "## The IDE you work in", "start_team", "register_monitor",
                   "edit_file", "compile_latex", "load_skill"):
        assert absent not in web_only, absent

    _model(monkeypatch, profile, ["ide"])
    ide = build_chat_orchestrator(_project(tmp_path), None).system_prompt
    assert "## The IDE you work in" in ide
    # The map names only the window parts the agent holds.
    assert "reveal_in_pdf" in ide and "compile_latex" not in ide

    _model(monkeypatch, profile, ["skills"])
    assert "helper policy" in build_chat_orchestrator(_project(tmp_path), None).system_prompt


def test_the_detailed_prompt_says_more_than_the_concise_one(tmp_path, monkeypatch):
    _model(monkeypatch, "concise", DEFAULT_FEATURES)
    concise = build_chat_orchestrator(_project(tmp_path), None).system_prompt
    _model(monkeypatch, "detailed", DEFAULT_FEATURES)
    detailed = build_chat_orchestrator(_project(tmp_path), None).system_prompt
    assert "## PRIMARY RULE" in detailed and "## PRIMARY RULE" not in concise
    assert "SYSTEM ALERT" in detailed and "Mode: auto." in concise
    assert len(detailed) > 2 * len(concise)


def test_the_framework_can_list_tool_names_without_restating_descriptions():
    from agenticblocks.blocks.llm.memgpt_agent import MemGPTAgentBlock
    from agenticblocks.core.function_block import as_tool

    @as_tool(name="read_file", description="Read a file in full, a long description.")
    def read_file(path: str) -> str:
        return ""

    kwargs = dict(name="o", system_prompt="s", tools=[read_file], tool_call_limits={"read_file": 2})
    described = MemGPTAgentBlock(**kwargs)._build_system_prompt()
    listed = MemGPTAgentBlock(**kwargs, describe_tools_in_system_prompt=False)._build_system_prompt()

    assert "a long description" in described
    assert "a long description" not in listed
    assert "- **read_file** [LIMIT: at most 2 call(s) per turn]" in listed
    assert "native declaration" in listed


# --- catalog and CLI --------------------------------------------------------

def test_the_catalog_keeps_the_selected_features():
    from opalatex.models_store import _model_extra_json, normalize_model_entry

    entry = normalize_model_entry({
        "id": "ollama/x", "name": "x", "prompt_profile": "concise",
        "prompt_features": ["read", "web", "nope"],
    })
    assert entry["prompt_profile"] == "concise"
    assert entry["prompt_features"] == ["web", "read"]
    # No column of its own: it travels in extra_json.
    assert json.loads(_model_extra_json(entry))["prompt_features"] == ["web", "read"]
    # A new entry starts with the default selection; an empty one stays empty.
    assert normalize_model_entry({"id": "ollama/x", "name": "x"})["prompt_features"] == list(DEFAULT_FEATURES)
    assert normalize_model_entry({"id": "ollama/x", "name": "x", "prompt_features": []})["prompt_features"] == []


def test_the_cli_reads_a_feature_list():
    from opalatex.cli_catalog import ArgumentError, _coerce

    assert _coerce("prompt_features", "read,web", "prompt_features") == ["web", "read"]
    assert _coerce("prompt_features", "none", "prompt_features") == []
    assert _coerce("prompt_profile", "Concise", "prompt_profile") == "concise"
    with pytest.raises(ArgumentError, match="web, memory"):
        _coerce("prompt_features", "web,teleport", "prompt_features")


# --- size -------------------------------------------------------------------

def _added_tokens(tmp_path, monkeypatch, profile, feature_id, base, contract):
    _model(monkeypatch, profile, [feature_id])
    added = max(
        _request_tokens(build_chat_orchestrator(_worst_case_project(tmp_path, mode), None))
        for mode in ("auto", "plan", "edit")
    ) - base
    # A group with tools brings the tool contract with it; the connectors group
    # holds tools only while a connector is enabled, so in plan mode
    # (`create_plan`) alone here.
    return added - contract


@pytest.mark.parametrize("profile", PROFILE_NAMES)
def test_each_group_estimate_covers_what_it_adds(tmp_path, monkeypatch, profile):
    """The dialog shows each group's cost and the form warns from their sum, so
    an estimate may round up but never fall below what the group adds."""
    _model(monkeypatch, profile, [])
    base = _request_tokens(build_chat_orchestrator(_project(tmp_path), None))
    assert base <= BASE_TOKENS[profile]
    contract = _request_tokens(build_chat_orchestrator(_project(tmp_path, "plan"), None)) - base
    assert contract <= TOOL_CONTRACT_TOKENS[profile]

    for feature in PROMPT_FEATURES:
        added = _added_tokens(tmp_path, monkeypatch, profile, feature.id, base, contract)
        estimate = feature.estimated_tokens(profile)
        assert added <= estimate, f"{profile}/{feature.id}: adds ~{added:.0f}, estimated {estimate}"
        assert estimate <= max(added, 0) * 1.5 + 300, (
            f"{profile}/{feature.id}: estimate {estimate} is far above the ~{added:.0f} it adds"
        )


@pytest.mark.parametrize("profile", PROFILE_NAMES)
@pytest.mark.parametrize("features", [FEATURE_IDS, DEFAULT_FEATURES])
@pytest.mark.parametrize("mode", ["auto", "plan"])
def test_the_request_fits_the_minimum_of_the_selection(tmp_path, monkeypatch, profile, features, mode):
    _model(monkeypatch, profile, features)
    agent = build_chat_orchestrator(_worst_case_project(tmp_path, mode), None)
    budget = min_context_tokens(profile, features) * BASELINE_SHARE
    assert _request_tokens(agent) <= budget


# --- the note on features that are switched off ------------------------------

def test_every_group_says_what_it_offers():
    from opalatex.prompt_profiles import FEATURE_OFFERS
    assert set(FEATURE_OFFERS) == set(FEATURE_IDS)


def test_the_detailed_prompt_names_the_off_features_and_how_to_enable_them(tmp_path, monkeypatch):
    _model(monkeypatch, "detailed", ["web", "ask"])
    prompt = build_chat_orchestrator(_project(tmp_path), None)._build_system_prompt()
    assert "Features switched off for this model" in prompt
    assert "**connector_setup**" in prompt and "**web**" not in prompt.split("switched off")[1]
    assert "Features…" in prompt and "prompt_features=" in prompt


def test_nothing_is_said_when_every_group_is_on_or_under_the_concise_profile(tmp_path, monkeypatch):
    _model(monkeypatch, "detailed", FEATURE_IDS)
    assert "switched off" not in build_chat_orchestrator(_project(tmp_path), None)._build_system_prompt()
    _model(monkeypatch, "concise", ["web"])
    assert "switched off" not in build_chat_orchestrator(_project(tmp_path), None)._build_system_prompt()

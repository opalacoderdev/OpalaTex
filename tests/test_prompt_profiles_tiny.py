"""The ``tiny`` prompt profile and the minimum context window of each profile.

``tiny`` exists for small or CPU-bound local models: the full and light chat
prompts were measured at ~26k tokens per request, ~80% of them tool
declarations, which such a host reads for minutes before the first token
(PROJECT_DESIGN 2.8). These tests pin the narrowed toolset, the short prompt,
and that every profile's fixed request fits its advertised minimum window.
"""
import json

import pytest

from opalatex.memgpt_runtime import build_chat_orchestrator
from opalatex.project import ProjectData
from opalatex.prompt_profiles import (
    MIN_CONTEXT_TOKENS,
    PROFILE_NAMES,
    TINY_PLANNING_TOOL_NAMES,
    TINY_TOOL_NAMES,
    get_profile,
    min_context_tokens,
    normalize_profile,
)

#: Characters per token used to estimate a request's size. Measured on the
#: real requests against lfm3 (Ollama): 3.4 for the full/light prompt, 4.2 for
#: tiny's; the lower one makes the estimate the conservative one.
_CHARS_PER_TOKEN = 3.4

#: The fixed request may take at most this share of the profile's minimum
#: window; the rest is the conversation, tool results and the answer.
_MAX_BASELINE_SHARE = 0.75


def _project(tmp_path, mode="auto"):
    project = ProjectData(
        name="t", project_name="t",
        project_path=str(tmp_path), model="ollama_chat/small-model",
    )
    project.mode = mode
    return project


def _with_profile(monkeypatch, profile):
    import opalatex.config as config
    monkeypatch.setattr(config, "model_prompt_profile", lambda _model: profile)


def _tool_names(agent):
    return [tool.name for tool in agent.tools]


def _request_chars(agent):
    from agenticblocks.tools.a2a_bridge import block_to_tool_schema
    schemas = json.dumps([block_to_tool_schema(tool) for tool in agent.tools])
    return len(agent._build_system_prompt()) + len(schemas)


def test_profiles_are_registered_in_interface_order():
    assert PROFILE_NAMES == ("full", "light", "tiny", "alacarte")
    assert set(MIN_CONTEXT_TOKENS) == set(PROFILE_NAMES)


@pytest.mark.parametrize("raw, expected", [
    ("tiny", "tiny"), (" TINY ", "tiny"), ("light", "light"), ("", "full"), (None, "full"), ("huge", "full"),
])
def test_normalize_profile(raw, expected):
    assert normalize_profile(raw) == expected


def test_min_context_is_ordered_by_profile_size():
    assert min_context_tokens("tiny") < min_context_tokens("light") <= min_context_tokens("full")
    assert min_context_tokens("unknown") == min_context_tokens("full")


def test_the_catalog_keeps_a_tiny_profile():
    from opalatex.models_store import normalize_model_entry

    assert normalize_model_entry({"id": "ollama/x", "name": "x", "prompt_profile": "tiny"})["prompt_profile"] == "tiny"
    assert normalize_model_entry({"id": "ollama/x", "name": "x", "prompt_profile": "bogus"})["prompt_profile"] == "full"


def test_the_cli_accepts_tiny_and_names_every_profile_when_refusing():
    from opalatex.cli_catalog import ArgumentError, _coerce

    assert _coerce("prompt_profile", "tiny", "prompt_profile") == "tiny"
    with pytest.raises(ArgumentError, match="full, light, tiny"):
        _coerce("prompt_profile", "huge", "prompt_profile")


def test_tiny_mode_instructions_name_only_tiny_tools():
    text = get_profile("tiny")["mode_instructions"]("plan")
    assert "create_plan" in text
    assert "web_search" in text
    for absent in ("inspect_git", "inspect_project", "read_document", "run_skill"):
        assert absent not in text


def test_tiny_main_agent_holds_the_core_toolset(tmp_path, monkeypatch):
    _with_profile(monkeypatch, "tiny")
    agent = build_chat_orchestrator(_project(tmp_path, "auto"), None)
    assert _tool_names(agent) == list(TINY_TOOL_NAMES)
    assert agent.describe_tools_in_system_prompt is False


def test_tiny_planning_withholds_writes_and_commands(tmp_path, monkeypatch):
    _with_profile(monkeypatch, "tiny")
    agent = build_chat_orchestrator(_project(tmp_path, "plan"), None)
    assert _tool_names(agent) == [*TINY_PLANNING_TOOL_NAMES, "create_plan"]
    assert not {"write_file", "edit_file", "run_command"} & set(_tool_names(agent))


def test_tiny_keeps_the_user_memory_tools_where_the_project_writes_to_it(tmp_path, monkeypatch):
    _with_profile(monkeypatch, "tiny")
    for mode in ("auto", "plan"):
        project = _project(tmp_path, mode)
        project.user_memory_mode = "write"
        names = _tool_names(build_chat_orchestrator(project, None))
        assert names[-2:] == ["append_user_memory", "forget_user_memory"], mode


def test_tiny_prompt_leaves_out_blocks_for_tools_it_does_not_hold(tmp_path, monkeypatch):
    _with_profile(monkeypatch, "tiny")
    prompt = build_chat_orchestrator(_project(tmp_path), None).system_prompt
    assert "## Current Project" in prompt
    assert "edit_file" in prompt  # SKILL.tiny.md names its tools
    assert "web_search" in prompt
    for absent in ("run_skill", "start_team", "register_monitor",
                   "## The IDE you work in", "Native commands"):
        assert absent not in prompt, absent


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


@pytest.mark.parametrize("profile", PROFILE_NAMES)
@pytest.mark.parametrize("mode", ["auto", "plan"])
def test_each_profile_fits_its_minimum_context(tmp_path, monkeypatch, profile, mode):
    _with_profile(monkeypatch, profile)
    project = _project(tmp_path, mode)
    # The largest fixed request: a project that writes to the user memory also
    # holds its two tools (the entries come on top, like core memory's).
    project.user_memory_mode = "write"
    agent = build_chat_orchestrator(project, None)
    estimated_tokens = _request_chars(agent) / _CHARS_PER_TOKEN
    budget = MIN_CONTEXT_TOKENS[profile] * _MAX_BASELINE_SHARE
    assert estimated_tokens <= budget, (
        f"{profile}/{mode}: fixed request ~{estimated_tokens:.0f} tokens exceeds "
        f"{_MAX_BASELINE_SHARE:.0%} of its minimum window {MIN_CONTEXT_TOKENS[profile]}; "
        "raise MIN_CONTEXT_TOKENS and the tutorial/GUI text with it"
    )

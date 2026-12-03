"""ClaudeCodeAgentBlock: an agent block backed by `claude -p`.

The block is run against a stand-in `claude` program (a Python script) that
records its argv, stdin and system-prompt file and prints a scripted
stream-json transcript, so the process handling is exercised for real without
a network or an account.
"""

import asyncio
import json
import os
import stat
import sys
import textwrap

import pytest

from agenticblocks.blocks.llm.agent import AgentInput
from agenticblocks.blocks.llm.claude_code import (
    ClaudeCodeAgentBlock,
    ClaudeCodeError,
    parse_stream_output,
)


def _events(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


INIT = {"type": "system", "subtype": "init", "model": "claude-haiku-5-5"}


def _result(text, *, subtype="success", is_error=False, stop_reason="end_turn", **extra):
    return {"type": "result", "subtype": subtype, "is_error": is_error,
            "stop_reason": stop_reason, "result": text, **extra}


def _tool_use(call_id, name, args):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": call_id, "name": name, "input": args}]}}


def _tool_result(call_id, is_error=False):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": call_id, "is_error": is_error, "content": "..."}]}}


@pytest.fixture
def fake_claude(tmp_path):
    """Build a stand-in `claude` that prints *stdout* and exits with *code*."""

    if sys.platform == "win32":
        pytest.skip("the stand-in program relies on a #! line")

    def make(stdout="", code=0, stderr="", sleep=0.0):
        record = tmp_path / "record.json"
        script = tmp_path / "claude"
        script.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import json, sys, time, os
            argv = sys.argv[1:]
            system = ""
            if "--system-prompt-file" in argv:
                with open(argv[argv.index("--system-prompt-file") + 1], encoding="utf-8") as f:
                    system = f.read()
            stdin = sys.stdin.read()
            with open({str(record)!r}, "w", encoding="utf-8") as f:
                json.dump({{"argv": argv, "stdin": stdin, "system": system, "cwd": os.getcwd(),
                            "pid": os.getpid()}}, f)
            time.sleep({sleep!r})
            sys.stdout.write({stdout!r})
            sys.stderr.write({stderr!r})
            sys.exit({code!r})
            """), encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        return str(script), record

    return make


def _read(record):
    return json.loads(record.read_text(encoding="utf-8"))


# ── parsing ──────────────────────────────────────────────────────────────────

def test_parse_reads_the_result_and_pairs_tool_calls_with_their_results():
    result = parse_stream_output(_events(
        INIT,
        _tool_use("t1", "Read", {"file_path": "/p/a.md"}),
        {"type": "rate_limit_event"},
        _tool_result("t1"),
        _tool_use("t2", "Grep", {"pattern": "x"}),
        _tool_result("t2", is_error=True),
        _result("Answer."),
    ) + "not json\n")

    assert result.has_result and result.text == "Answer." and not result.is_error
    assert result.model == "claude-haiku-5-5"
    assert [(c["name"], c["ok"]) for c in result.tool_calls] == [("Read", True), ("Grep", False)]


def test_parse_without_a_result_event_says_so():
    assert not parse_stream_output(_events(INIT)).has_result


# ── argv ─────────────────────────────────────────────────────────────────────

def test_argv_is_isolated_and_has_no_tools_by_default():
    argv = ClaudeCodeAgentBlock(executable="claude").build_argv()
    assert argv[:2] == ["claude", "-p"]
    assert argv[argv.index("--tools") + 1] == ""
    for flag in ("--safe-mode", "--restricted", "--strict-mcp-config", "--no-session-persistence",
                 "--verbose"):
        assert flag in argv
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    # Locks out a subscription sign-in: never used.
    assert "--bare" not in argv
    assert "--model" not in argv and "--max-turns" not in argv and "--effort" not in argv


def test_argv_carries_model_tools_turns_effort_and_system_prompt_file():
    block = ClaudeCodeAgentBlock(executable="claude", model="sonnet", tools=["Read", "Grep"],
                                 max_turns=7, effort="low", isolated=False)
    argv = block.build_argv("/tmp/sp.txt")
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--tools") + 1] == "Read,Grep"
    assert argv[argv.index("--max-turns") + 1] == "7"
    assert argv[argv.index("--effort") + 1] == "low"
    assert argv[argv.index("--system-prompt-file") + 1] == "/tmp/sp.txt"
    assert "--safe-mode" not in argv


# ── running ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_sends_the_prompt_on_stdin_and_the_system_prompt_in_a_file(fake_claude, tmp_path):
    executable, record = fake_claude(_events(INIT, _result("Olá.")))
    block = ClaudeCodeAgentBlock(
        executable=executable,
        system_prompt='Translate. "Quotes" & <tags> survive.',
        user_prompt_prefix="PREFIX",
        cwd=str(tmp_path),
    )

    out = await block.run(AgentInput(prompt="Hello."))

    assert out.response == "Olá." and out.final_text == "Olá."
    assert not out.budget_exhausted and not out.truncated
    seen = _read(record)
    assert seen["stdin"] == "PREFIX\n\nHello."
    assert seen["system"] == 'Translate. "Quotes" & <tags> survive.'
    assert os.path.realpath(seen["cwd"]) == os.path.realpath(str(tmp_path))
    # The temporary system-prompt file is removed afterwards.
    file_arg = seen["argv"][seen["argv"].index("--system-prompt-file") + 1]
    assert not os.path.exists(file_arg)


@pytest.mark.asyncio
async def test_run_reports_tool_calls_live_and_in_the_output(fake_claude):
    executable, _ = fake_claude(_events(
        INIT,
        _tool_use("t1", "Read", {"file_path": "/p/notes.md"}),
        _tool_result("t1"),
        _result("4721"),
    ))
    seen = []
    block = ClaudeCodeAgentBlock(
        executable=executable, tools=["Read"],
        on_tool_start=lambda e: seen.append(("start", e.tool, json.loads(e.arguments))),
        on_tool_end=lambda e: seen.append(("end", e.tool, e.ok)),
    )

    out = await block.run(AgentInput(prompt="?"))

    assert seen == [("start", "Read", {"file_path": "/p/notes.md"}), ("end", "Read", True)]
    assert out.tool_calls_made == 1 and out.tool_calls[0].tool == "Read" and out.tool_calls[0].ok


@pytest.mark.asyncio
async def test_a_spent_turn_budget_is_returned_not_raised(fake_claude):
    executable, _ = fake_claude(_events(
        INIT,
        {"type": "result", "subtype": "error_max_turns", "is_error": True,
         "stop_reason": "tool_use", "errors": ["Reached maximum number of turns (1)"]},
    ), code=1)

    out = await ClaudeCodeAgentBlock(executable=executable, max_turns=1).run(AgentInput(prompt="?"))

    assert out.budget_exhausted and out.final_text == "" and out.response == ""


@pytest.mark.asyncio
async def test_an_answer_cut_at_the_token_limit_is_marked_truncated(fake_claude):
    executable, _ = fake_claude(_events(_result("Partial", stop_reason="max_tokens")))
    out = await ClaudeCodeAgentBlock(executable=executable).run(AgentInput(prompt="?"))
    assert out.truncated and out.response == "Partial"


@pytest.mark.asyncio
async def test_an_error_result_is_raised_with_its_reason(fake_claude):
    executable, _ = fake_claude(_events(
        _result("Invalid API key · Please run /login", subtype="success", is_error=True),
    ), code=1)
    with pytest.raises(ClaudeCodeError, match="Invalid API key") as info:
        await ClaudeCodeAgentBlock(executable=executable).run(AgentInput(prompt="?"))
    assert info.value.kind == "failed"


@pytest.mark.asyncio
async def test_an_exit_without_a_result_quotes_stderr(fake_claude):
    executable, _ = fake_claude("", code=2, stderr="error: unknown option '--safe-mode'")
    with pytest.raises(ClaudeCodeError, match="unknown option '--safe-mode'"):
        await ClaudeCodeAgentBlock(executable=executable).run(AgentInput(prompt="?"))


@pytest.mark.asyncio
async def test_a_missing_executable_cannot_start(tmp_path):
    block = ClaudeCodeAgentBlock(executable=str(tmp_path / "no-such-claude"))
    with pytest.raises(ClaudeCodeError) as info:
        await block.run(AgentInput(prompt="?"))
    assert info.value.kind == "not_started"


@pytest.mark.asyncio
async def test_a_timeout_kills_the_process(fake_claude):
    executable, record = fake_claude(_events(_result("late")), sleep=30)
    block = ClaudeCodeAgentBlock(executable=executable, timeout_s=1.0)
    with pytest.raises(ClaudeCodeError) as info:
        await block.run(AgentInput(prompt="?"))
    assert info.value.kind == "timeout"
    _assert_gone(_read(record)["pid"])


@pytest.mark.asyncio
async def test_cancelling_the_run_kills_the_process(fake_claude):
    executable, record = fake_claude(_events(_result("late")), sleep=30)
    task = asyncio.create_task(ClaudeCodeAgentBlock(executable=executable).run(AgentInput(prompt="?")))
    for _ in range(100):
        if record.exists():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.2)
    _assert_gone(_read(record)["pid"])


@pytest.mark.asyncio
async def test_attachments_and_non_user_roles_are_refused():
    block = ClaudeCodeAgentBlock(executable="claude")
    with pytest.raises(ClaudeCodeError) as info:
        await block.run(AgentInput(prompt="?", attachments=[{"type": "image"}]))
    assert info.value.kind == "unsupported"
    with pytest.raises(ClaudeCodeError):
        await block.run(AgentInput(prompt="?", role="system"))


def _assert_gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    # A zombie still answers kill(0); its state says it has exited.
    if not os.path.exists(f"/proc/{pid}/stat"):
        return
    with open(f"/proc/{pid}/stat", encoding="utf-8") as handle:
        assert handle.read().split()[2] == "Z"

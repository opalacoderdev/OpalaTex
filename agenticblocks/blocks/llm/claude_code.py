"""An agent block backed by the Claude Code CLI (`claude -p`).

``LLMAgentBlock`` talks to a provider through LiteLLM. This block reaches a
model through the Claude Code command-line program instead, in its
non-interactive print mode, so a host can use whatever account the user signed
in to Claude Code with. It takes the same ``AgentInput`` and returns the same
``AgentOutput``, so a host can swap one for the other where it only needs a
prompt in and text out.

What it runs, and why each flag is there:

* ``-p --output-format stream-json --verbose``: one JSON event per line. The
  final ``result`` event carries the answer; the ``assistant`` / ``user``
  events in between carry the tool calls, which a host may want to observe
  (``on_tool_start`` / ``on_tool_end``). ``stream-json`` requires ``--verbose``
  in print mode.
* ``--system-prompt-file``: the block's system prompt *replaces* Claude Code's
  default one. Passed through a file rather than an argument so no shell or
  ``cmd.exe`` quoting ever reads it, and so its length is not bounded by the
  command line.
* ``--tools``: only the built-in tools named in ``tools``; ``""`` for none.
* With ``isolated`` (the default): ``--safe-mode`` (no CLAUDE.md, skills,
  plugins, hooks, MCP servers or custom agents of the user), ``--restricted``
  (no tool that runs code, user/project/local settings files ignored, file
  tools confined to the working directory), ``--strict-mcp-config`` and
  ``--no-session-persistence`` (the run is not saved as a resumable session).
  The user's authentication still works under these flags; ``--bare`` is not
  used because it reads only ``ANTHROPIC_API_KEY`` and would lock out a user
  signed in with a subscription.

The prompt goes through stdin, never the command line, for the same reasons as
the system prompt.

Failures are raised as ``ClaudeCodeError``, never turned into an answer. A run
that ends because ``max_turns`` was spent is not a failure: it is returned with
``budget_exhausted`` set and whatever text the model had written, exactly as
``LLMAgentBlock`` reports a spent budget, and the host decides what that means.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from agenticblocks.blocks.llm.agent import (
    AgentInput,
    AgentOutput,
    ToolCallEvent,
    ToolCallRecord,
    invoke_hook,
)
from agenticblocks.core.block import Block

#: How much of the CLI's stderr a diagnostic quotes.
_STDERR_TAIL_CHARS = 2000


class ClaudeCodeError(RuntimeError):
    """The CLI could not produce an answer.

    ``kind`` says why: ``"not_started"`` (the executable could not be run),
    ``"timeout"``, ``"failed"`` (the CLI reported an error, or exited without a
    result), ``"bad_output"`` (its output could not be read), ``"unsupported"``
    (the input asks for something this block cannot pass on).
    """

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class ClaudeCodeResult:
    """What one ``claude -p --output-format stream-json`` run reported."""

    text: str = ""
    is_error: bool = False
    subtype: str = ""
    stop_reason: str = ""
    errors: List[str] = field(default_factory=list)
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    """``{"id", "name", "input", "ok"}`` per call, in issue order; ``ok`` is None
    until its result arrives."""
    usage: Dict[str, Any] = field(default_factory=dict)
    total_cost_usd: Optional[float] = None
    model: str = ""
    has_result: bool = False


def _content_blocks(event: Dict[str, Any]) -> List[Dict[str, Any]]:
    message = event.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def parse_stream_event(event: Dict[str, Any], result: ClaudeCodeResult) -> List[tuple[str, Dict[str, Any]]]:
    """Fold one stream-json event into *result*.

    Returns the tool-call transitions it contained, as ``("start" | "end",
    call)`` pairs, so the caller can report them while the run is going on.
    Events of a type this block does not use (``system``, ``rate_limit_event``,
    and any added later) are ignored.
    """
    transitions: List[tuple[str, Dict[str, Any]]] = []
    kind = event.get("type")
    if kind == "system" and event.get("subtype") == "init":
        result.model = str(event.get("model") or result.model)
    elif kind == "assistant":
        for block in _content_blocks(event):
            if block.get("type") == "tool_use":
                call = {
                    "id": str(block.get("id") or ""),
                    "name": str(block.get("name") or ""),
                    "input": block.get("input") if isinstance(block.get("input"), dict) else {},
                    "ok": None,
                }
                result.tool_calls.append(call)
                transitions.append(("start", call))
    elif kind == "user":
        for block in _content_blocks(event):
            if block.get("type") != "tool_result":
                continue
            call_id = str(block.get("tool_use_id") or "")
            for call in result.tool_calls:
                if call["id"] == call_id and call["ok"] is None:
                    call["ok"] = not bool(block.get("is_error"))
                    transitions.append(("end", call))
                    break
    elif kind == "result":
        result.has_result = True
        result.text = str(event.get("result") or "")
        result.is_error = bool(event.get("is_error"))
        result.subtype = str(event.get("subtype") or "")
        result.stop_reason = str(event.get("stop_reason") or "")
        errors = event.get("errors")
        if isinstance(errors, list):
            result.errors = [str(e) for e in errors if str(e).strip()]
        usage = event.get("usage")
        if isinstance(usage, dict):
            result.usage = usage
        cost = event.get("total_cost_usd")
        if isinstance(cost, (int, float)):
            result.total_cost_usd = float(cost)
    return transitions


def parse_stream_output(text: str) -> ClaudeCodeResult:
    """Read a complete stream-json output. Lines that are not JSON are skipped."""
    result = ClaudeCodeResult()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            parse_stream_event(event, result)
    return result


class ClaudeCodeAgentBlock(Block[AgentInput, AgentOutput]):
    """Run one prompt through ``claude -p`` and return the answer."""

    name: str = "claude_code"
    description: str = "Agent backed by the Claude Code CLI in print mode."
    executable: str = "claude"
    """Path or name of the ``claude`` program. A bare name is looked up on the
    ``PATH`` of ``env`` (or of this process)."""
    model: str = ""
    """``--model``: an alias (``sonnet``, ``opus``, ``haiku``…) or a full model
    name. Empty uses the CLI's own default."""
    system_prompt: str = ""
    """Replaces Claude Code's default system prompt. Empty keeps the default."""
    user_prompt_prefix: str = ""
    """Fixed text put before the prompt, as ``LLMAgentBlock`` does."""
    tools: List[str] = []
    """Claude Code built-in tools to allow, e.g. ``["Read", "Grep", "Glob"]``.
    Empty means no tools at all."""
    cwd: Optional[str] = None
    """Working directory. With ``isolated``, the file tools cannot leave it."""
    max_turns: Optional[int] = None
    """``--max-turns``. A run that spends it is returned with
    ``budget_exhausted`` set, not raised."""
    effort: str = ""
    """``--effort`` (low, medium, high, xhigh, max). Empty keeps the default."""
    isolated: bool = True
    """Run without the user's customizations and confined to ``cwd`` (see the
    module docstring)."""
    extra_args: List[str] = []
    """More arguments, appended last."""
    env: Optional[Dict[str, str]] = None
    """Environment of the process. None inherits this process's."""
    timeout_s: Optional[float] = 600.0
    """Seconds before the process is killed and ``ClaudeCodeError("timeout")``
    is raised. None waits indefinitely."""
    on_tool_start: Optional[Callable[[ToolCallEvent], Any]] = None
    on_tool_end: Optional[Callable[[ToolCallEvent], Any]] = None

    def build_argv(self, system_prompt_file: Optional[str] = None) -> List[str]:
        argv = [
            self.executable,
            "-p",
            "--output-format", "stream-json",
            "--verbose",
            "--tools", ",".join(self.tools),
        ]
        if self.isolated:
            argv += ["--safe-mode", "--restricted", "--strict-mcp-config", "--no-session-persistence"]
        if self.model:
            argv += ["--model", self.model]
        if self.effort:
            argv += ["--effort", self.effort]
        if self.max_turns is not None:
            argv += ["--max-turns", str(int(self.max_turns))]
        if system_prompt_file:
            argv += ["--system-prompt-file", system_prompt_file]
        argv += list(self.extra_args)
        return argv

    def _prompt_text(self, input: AgentInput) -> str:
        if input.attachments:
            raise ClaudeCodeError(
                "unsupported",
                "The Claude Code CLI block does not accept attachments; send text only.",
            )
        if input.role != "user":
            raise ClaudeCodeError(
                "unsupported",
                f"The Claude Code CLI block has no conversation history and accepts only "
                f"user prompts, not role {input.role!r}.",
            )
        if self.user_prompt_prefix:
            return f"{self.user_prompt_prefix}\n\n{input.prompt}"
        return input.prompt

    async def run(self, input: AgentInput) -> AgentOutput:
        prompt = self._prompt_text(input)
        prompt_file = None
        try:
            if self.system_prompt:
                fd, prompt_file = tempfile.mkstemp(prefix="claude-system-", suffix=".txt")
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(self.system_prompt)
            return await self._run_process(prompt, self.build_argv(prompt_file))
        finally:
            if prompt_file:
                try:
                    os.unlink(prompt_file)
                except OSError:
                    pass

    async def _run_process(self, prompt: str, argv: List[str]) -> AgentOutput:
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.cwd or None,
                env=self.env,
            )
        except OSError as exc:
            raise ClaudeCodeError(
                "not_started", f"Could not start the Claude Code CLI ({self.executable}): {exc}",
            ) from exc

        result = ClaudeCodeResult()
        stderr_chunks: List[bytes] = []

        async def _feed_stdin() -> None:
            assert proc.stdin is not None
            try:
                proc.stdin.write(prompt.encode("utf-8"))
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        async def _read_stdout() -> None:
            assert proc.stdout is not None
            index = 0
            while True:
                line = await proc.stdout.readline()
                if not line:
                    return
                try:
                    event = json.loads(line.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                for phase, call in parse_stream_event(event, result):
                    if phase == "start":
                        index += 1
                        call["index"] = index
                    hook = self.on_tool_start if phase == "start" else self.on_tool_end
                    await invoke_hook(hook, ToolCallEvent(
                        call_id=call["id"],
                        index=call.get("index", 0),
                        tool=call["name"],
                        arguments=json.dumps(call["input"], ensure_ascii=False),
                        phase=phase,
                        ok=None if phase == "start" else bool(call["ok"]),
                    ))

        async def _read_stderr() -> None:
            assert proc.stderr is not None
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    return
                stderr_chunks.append(chunk)

        async def _communicate() -> int:
            await asyncio.gather(_feed_stdin(), _read_stdout(), _read_stderr())
            return await proc.wait()

        try:
            if self.timeout_s is None:
                returncode = await _communicate()
            else:
                returncode = await asyncio.wait_for(_communicate(), timeout=self.timeout_s)
        except asyncio.TimeoutError as exc:
            _kill(proc)
            await proc.wait()
            raise ClaudeCodeError(
                "timeout", f"The Claude Code CLI did not finish within {self.timeout_s:g} seconds.",
            ) from exc
        except BaseException:
            # Cancelled by the host (the user stopped the action): the process
            # must not keep running, and spending, after nobody waits for it.
            _kill(proc)
            raise

        stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        return self._output(result, returncode, stderr)

    def _output(self, result: ClaudeCodeResult, returncode: int, stderr: str) -> AgentOutput:
        if not result.has_result:
            detail = stderr[-_STDERR_TAIL_CHARS:] if stderr else "no output"
            raise ClaudeCodeError(
                "failed",
                f"The Claude Code CLI exited with code {returncode} without a result: {detail}",
            )
        budget_exhausted = result.subtype == "error_max_turns"
        if result.is_error and not budget_exhausted:
            reason = "; ".join(result.errors) or result.text.strip() or result.subtype or "unknown error"
            raise ClaudeCodeError("failed", f"The Claude Code CLI reported an error: {reason}")

        records = [
            ToolCallRecord(
                index=call.get("index", position),
                tool=call["name"],
                ok=bool(call["ok"]),
                error="" if call["ok"] else ("no result" if call["ok"] is None else "the tool returned an error"),
            )
            for position, call in enumerate(result.tool_calls, start=1)
        ]
        # On a spent budget the CLI puts no answer in `result`; whatever it says
        # there is about the budget, not an answer to the user.
        text = "" if budget_exhausted else result.text
        return AgentOutput(
            response=text,
            final_text=text,
            tool_calls_made=len(result.tool_calls),
            tool_calls=records,
            termination_reason=result.subtype or result.stop_reason,
            budget_exhausted=budget_exhausted,
            truncated=result.stop_reason == "max_tokens",
        )


def _kill(proc: "asyncio.subprocess.Process") -> None:
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass

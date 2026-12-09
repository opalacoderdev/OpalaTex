"""`opalatex agent-hook`: an external agent's turn starts or ends.

docs/specs/external_agents.md. An agent's own hooks run this command, from the
OpalaTex plugin installed in the agent or from the ``--settings`` of a Claude
Code session opened by OpalaTex (`opalatex.agent_clis`):

* **Claude Code**: ``UserPromptSubmit`` → ``turn-start``, ``Stop`` →
  ``turn-end``, ``SessionEnd`` → ``session-end``. Input: ``session_id``,
  ``cwd`` (``CLAUDE_PROJECT_DIR`` first), ``transcript_path``.
* **Antigravity CLI**: ``PreInvocation`` → ``turn-start``, ``Stop`` →
  ``turn-end``. ``PreInvocation`` runs before every model call of a turn; only
  the first (``invocationNum`` 0) starts one. Input: ``conversationId`` and
  ``rootConversationId`` (a subagent's hooks run too, under its own
  conversation; those are not turns of the user's), ``cwd`` or
  ``workspacePaths``, ``transcriptPath``.

It reads the hook's JSON from stdin, finds the running OpalaTex whose window has
the project open, as `opalatex mcp` does, and asks it to open or close the
checkpoints of that turn (`opalatex.external_turns`).

The plugin runs this in **every** session of the agent, most of them in folders
OpalaTex has nothing to do with. So "no OpalaTex window has this project open"
(OpalaTex closed, its external access off, another folder) is not an error: the
command exits 0 and says nothing. Any other failure is a line on stderr and exit
code 1, which both agents report as a non-blocking hook error.

It never blocks the agent: exit code 2, which blocks a Claude Code prompt, is
never used. Claude Code gets nothing on stdout (a ``UserPromptSubmit`` hook's
stdout is added to the prompt); Antigravity CLI parses stdout as the hook's
result, so it always gets ``{}``, the empty result.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

#: Seconds to wait for OpalaTex; under the agents' 30 s budget for the hook
#: that starts a turn. Taking a checkpoint of a large project takes a while.
REQUEST_TIMEOUT = 25.0

def build_parser() -> argparse.ArgumentParser:
    from .external_turns import AGENT_LABELS, EVENTS

    parser = argparse.ArgumentParser(
        prog="opalatex agent-hook",
        description=(
            "Run by a coding agent's hooks: opens or closes the OpalaTex checkpoints of the agent's "
            "turn, so Review shows it and can undo it. Reads the hook's JSON from stdin."
        ),
    )
    parser.add_argument("event", choices=EVENTS)
    parser.add_argument("--agent", required=True, choices=sorted(AGENT_LABELS))
    return parser


def _hook_input(stream) -> dict:
    try:
        text = stream.read() if stream is not None else ""
    except (OSError, ValueError):
        return {}
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def project_dir(hook: dict, environ=os.environ) -> str:
    """Where Claude Code works: its project root (``CLAUDE_PROJECT_DIR``, where
    the session started), else the hook's ``cwd``, else this process's."""
    return os.path.abspath(environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd") or os.getcwd())


class HookCall:
    """What one hook invocation asks for, read from the agent's input."""

    def __init__(self, session: str, project: str, transcript: str, skip: bool = False):
        self.session = session
        self.project = project
        self.transcript = transcript
        #: True when the event is not a turn boundary of the user's conversation.
        self.skip = skip


def read_call(agent: str, event: str, hook: dict, environ=os.environ) -> HookCall:
    if agent == "claude":
        return HookCall(
            session=str(hook.get("session_id") or "").strip(),
            project=project_dir(hook, environ),
            transcript=str(hook.get("transcript_path") or ""),
        )
    conversation = str(hook.get("conversationId") or "").strip()
    root = str(hook.get("rootConversationId") or conversation).strip()
    workspaces = hook.get("workspacePaths") if isinstance(hook.get("workspacePaths"), list) else []
    where = hook.get("cwd") or (workspaces[0] if workspaces else "") or os.getcwd()
    skip = bool(conversation and root and conversation != root)  # a subagent's own loop
    if event == "turn-start":
        number = hook.get("invocationNum")
        skip = skip or (isinstance(number, int) and number != 0)  # a later model call of the turn
    return HookCall(
        session=root,
        project=os.path.abspath(str(where)),
        transcript=str(hook.get("transcriptPath") or ""),
        skip=skip,
    )


def run(agent: str, event: str, hook: dict, environ=os.environ) -> int:
    call = read_call(agent, event, hook, environ)
    if call.skip:
        return 0
    if not call.session:
        field = "session_id" if agent == "claude" else "conversationId"
        print(f"opalatex agent-hook: the hook input has no {field}; this turn is not checkpointed.", file=sys.stderr)
        return 1

    from .external_mcp import InstanceError, NotOpen, RefusedStatus, _request, resolve

    try:
        instance, project = resolve(call.project)
        body = {"event": event, "agent": agent, "session": call.session, "project_path": project}
        if call.transcript:
            body["transcript_path"] = call.transcript
        _request(instance, "POST", "/api/external/turn", body, timeout=REQUEST_TIMEOUT)
    except NotOpen:
        return 0  # not a project open in OpalaTex: nothing to checkpoint
    except RefusedStatus as error:
        if error.status == 409:  # the window stopped listening for external agents
            return 0
        print(f"opalatex agent-hook: {error}", file=sys.stderr)
        return 1
    except InstanceError as error:
        print(f"opalatex agent-hook: {error}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str], *, stdin=None, stdout=None) -> int:
    args = build_parser().parse_args(argv)
    hook = _hook_input(sys.stdin if stdin is None else stdin)
    try:
        return run(args.agent, args.event, hook)
    finally:
        if args.agent == "antigravity":
            # Antigravity parses a hook's stdout as its result; `{}` changes nothing.
            out = sys.stdout if stdout is None else stdout
            try:
                out.write("{}\n")
                out.flush()
            except (OSError, ValueError, AttributeError):
                pass

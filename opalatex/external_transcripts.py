"""The conversations of external agents, mirrored into their project for the
mobile app (docs/specs/chats_export.md §7, docs/specs/external_agents.md).

Claude Code and Antigravity CLI keep each session's transcript as JSON lines in
their own data folders. When the user turned the mirror on
(`external_access.transcripts_shared`), the end of each of the agent's turns
(`opalatex.external_turns`) rewrites one file of the project,
``.opalatex/session/external/<agent>-<session>.json``, which the cloud sync
uploads like the project's own conversations and the app shows read-only.

What is exported, on purpose, is little: the user's messages, the agent's
answers, and one line per tool call (its name, and the file it worked on when
it names one). Tool output, reasoning, command lines and file contents are
never exported: they can carry anything the agent read, and the copy goes to
the user's cloud storage.

Neither transcript format is a published contract. Records this module does
not recognise are counted (``skipped_records``), never guessed at; a file in
which nothing is recognisable is an error, not an empty conversation.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterable

# Where the exported files live, relative to the project: synced as conversations.
from .cloud.state import EXTERNAL_TRANSCRIPTS_REL_DIR

#: The format of an exported file. Readers refuse a newer one.
FORMAT_VERSION = 1

#: The transcript format each agent writes, as the export names it.
SOURCE_FORMATS = {"claude": "claude-code-jsonl", "antigravity": "antigravity-transcript-jsonl"}

#: A session id becomes part of a file name: Claude Code's and Antigravity's are UUIDs.
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")

#: Arguments that name the file a tool works on (Claude Code, then Antigravity).
_PATH_ARGUMENTS = (
    "file_path", "notebook_path", "path", "filePath",
    "AbsolutePath", "TargetFile", "Path", "DirectoryPath", "SearchPath",
)

_SYSTEM_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
_COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
_COMMAND_OUTPUT = re.compile(r"<local-command-(?:stdout|stderr)>", re.DOTALL)
_USER_REQUEST = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.DOTALL)
_ADDITIONAL_METADATA = re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.DOTALL)

TITLE_MAX_CHARS = 80


class TranscriptError(ValueError):
    """The transcript cannot be exported; the message says why."""


# ─── Which files may be read ─────────────────────────────────────────────────

def transcript_roots(agent: str, home: str | os.PathLike | None = None) -> list[Path]:
    """The folders an agent keeps its transcripts in. Only files below them are
    read: the path comes from the agent's hook, through a local endpoint, and
    what is read here is then uploaded to the user's cloud storage."""
    base = Path(home) if home is not None else Path.home()
    if agent == "claude":
        return [base / ".claude" / "projects"]
    if agent == "antigravity":
        return [base / ".gemini" / "antigravity-cli" / "brain"]
    raise TranscriptError(f"Unknown agent '{agent}'.")


def checked_transcript_path(agent: str, path: str, home: str | os.PathLike | None = None) -> Path:
    """*path*, resolved, if it is a transcript file of *agent*; else TranscriptError."""
    if not path:
        raise TranscriptError("The hook gave no transcript path.")
    try:
        resolved = Path(path).resolve(strict=True)
    except (OSError, RuntimeError):
        raise TranscriptError(f"The transcript {path} does not exist.") from None
    if not resolved.is_file() or resolved.suffix != ".jsonl":
        raise TranscriptError(f"{path} is not a transcript file (.jsonl).")
    for root in transcript_roots(agent, home):
        try:
            root_resolved = root.resolve()
        except (OSError, RuntimeError):
            continue
        if resolved.is_relative_to(root_resolved):
            return resolved
    roots = ", ".join(str(root) for root in transcript_roots(agent, home))
    raise TranscriptError(f"{path} is outside the folders {agent} keeps its transcripts in ({roots}).")


def antigravity_full_transcript(path: Path) -> Path:
    """Antigravity's ``transcript.jsonl`` cuts long fields short
    (``truncated_fields``); ``transcript_full.jsonl`` beside it does not. Its
    hooks name the full one already; given the other, the full one is preferred."""
    if path.name == "transcript.jsonl":
        full = path.with_name("transcript_full.jsonl")
        if full.is_file():
            return full
    return path


# ─── Shared helpers ──────────────────────────────────────────────────────────

def timestamp(value) -> str:
    """An agent's time (``2026-12-07T13:10:17Z``) as the conversation files
    write it: Python's UTC ``isoformat`` with microseconds (chats_export.md §2.1)."""
    if not isinstance(value, str) or not value.strip():
        return ""
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _display_path(value: str, project_path: str | None) -> str:
    """A file a tool worked on: relative to the project when inside it, else its
    name only (a path outside the project says more about the machine than the
    conversation needs)."""
    text = value.strip()
    if not text:
        return ""
    if project_path:
        try:
            relative = os.path.relpath(os.path.abspath(text), os.path.abspath(project_path))
        except ValueError:  # another drive on Windows
            relative = ""
        if relative and not relative.startswith(".."):
            return PurePosixPath(*Path(relative).parts).as_posix()
    name = os.path.basename(text.rstrip("/\\"))
    return f".../{name}" if name else ""


def _argument_text(value) -> str:
    """Antigravity encodes each argument as JSON text (``"\\"C:\\\\x\\""``)."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith('"'):
            try:
                decoded = json.loads(stripped)
            except ValueError:
                return value
            return decoded if isinstance(decoded, str) else value
        return value
    return ""


def tool_line(name: str, arguments, project_path: str | None) -> str:
    """One line for a tool call: its name, and the file it worked on when an
    argument names one. Never the rest of its arguments."""
    name = str(name or "").strip() or "tool"
    if not isinstance(arguments, dict):
        return name
    if name == "call_mcp_tool":  # Antigravity's way of calling an MCP server's tool
        server = _argument_text(arguments.get("ServerName")).strip()
        tool = _argument_text(arguments.get("ToolName")).strip()
        if server and tool:
            return f"{server}.{tool}"
    for key in _PATH_ARGUMENTS:
        if key in arguments:
            shown = _display_path(_argument_text(arguments[key]), project_path)
            if shown:
                return f"{name} {shown}"
    return name


def _json_lines(lines: Iterable[str]) -> Iterable[dict | None]:
    """Each non-empty line as a JSON object, or None when it is not one."""
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            yield None
            continue
        yield record if isinstance(record, dict) else None


class _Conversation:
    """Messages in order; consecutive answers of one turn become one message."""

    def __init__(self):
        self.messages: list[dict] = []
        self.skipped = 0
        self.truncated = False

    def user(self, message_id: str, content: str, created_at: str) -> None:
        self.messages.append({
            "id": message_id, "role": "user", "content": content, "created_at": created_at, "tools": [],
        })

    def assistant(self, message_id: str, text: str, tools: list[str], created_at: str) -> None:
        if not text and not tools:
            return
        last = self.messages[-1] if self.messages else None
        if last is not None and last["role"] == "assistant":
            if text:
                last["content"] = f"{last['content']}\n\n{text}" if last["content"] else text
            last["tools"].extend(tools)
            return
        self.messages.append({
            "id": message_id, "role": "assistant", "content": text, "created_at": created_at, "tools": list(tools),
        })


# ─── Claude Code ─────────────────────────────────────────────────────────────

def _claude_user_text(content) -> str | None:
    """The text the user typed, or None when the record is no user message (a
    tool result, a command's output)."""
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if not parts:
            return None
    else:
        return None
    text = _SYSTEM_REMINDER.sub("", "\n\n".join(p for p in parts if isinstance(p, str))).strip()
    if _COMMAND_OUTPUT.search(text):
        return None
    command = _COMMAND_NAME.search(text)
    if command:
        arguments = _COMMAND_ARGS.search(text)
        text = " ".join(part for part in (command.group(1).strip(), (arguments.group(1).strip() if arguments else "")) if part)
    return text or None


def parse_claude(lines: Iterable[str], project_path: str | None = None) -> _Conversation:
    """Claude Code's session file (``~/.claude/projects/<folder>/<session>.jsonl``)."""
    conversation = _Conversation()
    recognised = 0
    for record in _json_lines(lines):
        if record is None or not isinstance(record.get("type"), str):
            conversation.skipped += 1
            continue
        recognised += 1
        kind = record["type"]
        if kind not in ("user", "assistant"):
            continue  # bookkeeping records: modes, titles, file history, costs
        if record.get("isSidechain") or record.get("isMeta") or record.get("isCompactSummary") \
                or record.get("isVisibleInTranscriptOnly"):
            continue
        message = record.get("message")
        if not isinstance(message, dict):
            conversation.skipped += 1
            continue
        created_at = timestamp(record.get("timestamp"))
        if kind == "user":
            text = _claude_user_text(message.get("content"))
            if text:
                conversation.user(str(record.get("uuid") or f"user-{len(conversation.messages)}"), text, created_at)
            continue
        blocks = message.get("content")
        if not isinstance(blocks, list):
            conversation.skipped += 1
            continue
        texts, tools = [], []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(block["text"].strip())
            elif block.get("type") == "tool_use":
                tools.append(tool_line(block.get("name"), block.get("input"), project_path))
        conversation.assistant(
            str(message.get("id") or record.get("uuid") or f"assistant-{len(conversation.messages)}"),
            "\n\n".join(t for t in texts if t), tools, created_at,
        )
    if conversation.skipped and not recognised:
        raise TranscriptError("No line of the transcript is a Claude Code record; its format is not recognised.")
    return conversation


# ─── Antigravity CLI ─────────────────────────────────────────────────────────

def _antigravity_request(content) -> str:
    if not isinstance(content, str):
        return ""
    found = _USER_REQUEST.search(content)
    text = found.group(1) if found else _ADDITIONAL_METADATA.sub("", content)
    return text.strip()


def _antigravity_tools(value, project_path: str | None) -> list[str]:
    calls = value
    if isinstance(value, str):
        try:
            calls = json.loads(value)
        except ValueError:
            return []
    if not isinstance(calls, list):
        return []
    return [tool_line(call.get("name"), call.get("args"), project_path) for call in calls if isinstance(call, dict)]


def parse_antigravity(lines: Iterable[str], project_path: str | None = None) -> _Conversation:
    """Antigravity CLI's ``transcript_full.jsonl`` (one record per step)."""
    conversation = _Conversation()
    recognised = 0
    for record in _json_lines(lines):
        if record is None or not isinstance(record.get("type"), str):
            conversation.skipped += 1
            continue
        recognised += 1
        kind = record["type"]
        if "content" in (record.get("truncated_fields") or ""):
            conversation.truncated = True
        created_at = timestamp(record.get("created_at"))
        step = str(record.get("step_index", len(conversation.messages)))
        if kind == "USER_INPUT":
            text = _antigravity_request(record.get("content"))
            if text:
                conversation.user(f"step-{step}", text, created_at)
        elif kind == "PLANNER_RESPONSE":
            text = record.get("content") if isinstance(record.get("content"), str) else ""
            conversation.assistant(
                f"step-{step}", text.strip(), _antigravity_tools(record.get("tool_calls"), project_path), created_at,
            )
        # GENERIC (tool output), SYSTEM_MESSAGE and the rest are not exported.
    if conversation.skipped and not recognised:
        raise TranscriptError("No line of the transcript is an Antigravity step; its format is not recognised.")
    return conversation


PARSERS = {"claude": parse_claude, "antigravity": parse_antigravity}


# ─── The exported file ───────────────────────────────────────────────────────

def export_path(project_path: str, agent: str, session: str) -> Path:
    if agent not in SOURCE_FORMATS:
        raise TranscriptError(f"Unknown agent '{agent}'.")
    if not _SESSION_ID.match(session or ""):
        raise TranscriptError(f"The session id {session!r} cannot name a file.")
    return Path(project_path, *EXTERNAL_TRANSCRIPTS_REL_DIR.split("/"), f"{agent}-{session}.json")


def _title(messages: list[dict]) -> str:
    for message in messages:
        if message["role"] == "user":
            line = message["content"].strip().splitlines()[0] if message["content"].strip() else ""
            return line if len(line) <= TITLE_MAX_CHARS else line[: TITLE_MAX_CHARS - 1].rstrip() + "…"
    return ""


def build_document(agent: str, agent_label: str, session: str, conversation: _Conversation, *, updated_at: str) -> dict:
    messages = conversation.messages
    return {
        "version": FORMAT_VERSION,
        "agent": agent,
        "agent_label": agent_label,
        "session": session,
        "title": _title(messages),
        "started_at": next((m["created_at"] for m in messages if m["created_at"]), ""),
        "updated_at": updated_at,
        "source_format": SOURCE_FORMATS[agent],
        "skipped_records": conversation.skipped,
        "truncated": conversation.truncated,
        "messages": messages,
    }


def export(agent: str, agent_label: str, session: str, transcript_path: str, project_path: str,
           *, home: str | os.PathLike | None = None) -> Path:
    """Rewrite the project's copy of one session's conversation. Returns its path."""
    from .atomic_file import write_text_atomic

    target = export_path(project_path, agent, session)
    source = checked_transcript_path(agent, transcript_path, home)
    if agent == "antigravity":
        source = antigravity_full_transcript(source)
    try:
        with open(source, encoding="utf-8", errors="replace") as handle:
            conversation = PARSERS[agent](handle, project_path)
    except OSError as error:
        raise TranscriptError(f"The transcript {source} could not be read: {error}") from None
    document = build_document(agent, agent_label, session, conversation, updated_at=now())
    target.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(str(target), json.dumps(document, ensure_ascii=False, indent=1) + "\n")
    return target


def remove_all(project_path: str) -> int:
    """Delete the project's copies (the user stopped sharing them). The sync then
    deletes them from the cloud as any deleted file. Returns how many were removed."""
    folder = Path(project_path, *EXTERNAL_TRANSCRIPTS_REL_DIR.split("/"))
    removed = 0
    if not folder.is_dir():
        return 0
    for entry in folder.glob("*.json"):
        try:
            entry.unlink()
            removed += 1
        except FileNotFoundError:
            continue
    return removed

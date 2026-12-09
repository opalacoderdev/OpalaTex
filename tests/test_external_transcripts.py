"""External agents' conversations mirrored for the mobile app
(opalatex/external_transcripts.py; docs/specs/chats_export.md §7).

Every transcript here is synthetic, written in the shape the agents use
(Claude Code 2.1.340, Antigravity CLI 1.5.27, inspected 2026-12-09): no real
conversation is read. What must hold:

* only the user's messages, the answers and one line per tool are exported --
  never tool output, reasoning, command lines or file contents;
* only files below the agents' own transcript folders are read;
* an unrecognisable file is an error, not an empty conversation;
* the copies sync under the conversations setting, and removing them deletes
  them from the cloud.
"""

import json
import os

import pytest

from opalatex import external_transcripts as et
from opalatex.cloud.state import (
    EXTERNAL_TRANSCRIPTS_REL_DIR,
    CloudSettings,
    is_external_transcript,
    load_state,
    save_settings,
)
from opalatex.cloud.scanner import scan_project

SECRET = "sk-THIS-MUST-NEVER-BE-EXPORTED"


def _lines(*records):
    return [json.dumps(record) + "\n" for record in records]


def _claude_transcript(project):
    tex = os.path.join(str(project), "chapters", "intro.tex")
    return _lines(
        {"type": "mode", "mode": "default"},
        {"type": "user", "uuid": "u1", "timestamp": "2026-12-09T14:00:00.000Z", "isSidechain": False,
         "message": {"role": "user", "content": "Fix the introduction\n<system-reminder>hidden</system-reminder>"}},
        {"type": "assistant", "uuid": "a1", "timestamp": "2026-12-09T14:00:01.000Z", "isSidechain": False,
         "message": {"id": "msg_1", "role": "assistant", "content": [
             {"type": "thinking", "thinking": f"reasoning with {SECRET}"},
             {"type": "text", "text": "Reading it first."},
             {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": tex}},
         ]}},
        {"type": "user", "uuid": "u2", "timestamp": "2026-12-09T14:00:02.000Z", "isSidechain": False,
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "t1", "content": f"file text {SECRET}"}]}},
        {"type": "assistant", "uuid": "a2", "timestamp": "2026-12-09T14:00:03.000Z", "isSidechain": False,
         "message": {"id": "msg_2", "role": "assistant", "content": [
             {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": f"echo {SECRET}"}},
             {"type": "tool_use", "id": "t3", "name": "Edit",
              "input": {"file_path": "/elsewhere/secret/notes.md", "old_string": SECRET, "new_string": "x"}},
         ]}},
        {"type": "assistant", "uuid": "a3", "timestamp": "2026-12-09T14:00:04.000Z", "isSidechain": False,
         "message": {"id": "msg_2", "role": "assistant", "content": [{"type": "text", "text": "Done."}]}},
        {"type": "user", "uuid": "side", "timestamp": "2026-12-09T14:00:05.000Z", "isSidechain": True,
         "message": {"role": "user", "content": "a subagent's prompt"}},
        {"type": "user", "uuid": "meta", "timestamp": "2026-12-09T14:00:05.000Z", "isMeta": True,
         "message": {"role": "user", "content": "injected context"}},
        {"type": "user", "uuid": "u3", "timestamp": "2026-12-09T14:00:06.000Z",
         "message": {"role": "user", "content": "<command-name>/review</command-name>\n<command-args>main</command-args>"}},
        {"type": "user", "uuid": "u4", "timestamp": "2026-12-09T14:00:07.000Z",
         "message": {"role": "user", "content": f"<local-command-stdout>{SECRET}</local-command-stdout>"}},
    )


def _antigravity_transcript(project):
    return _lines(
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
         "created_at": "2026-12-09T13:10:17Z",
         "content": "<USER_REQUEST>\nCheck the report\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\ntime\n</ADDITIONAL_METADATA>"},
        {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
         "created_at": "2026-12-09T13:10:18Z", "thinking": f"thinking {SECRET}",
         "tool_calls": json.dumps([
             {"name": "read_file", "args": {"Path": json.dumps(os.path.join(str(project), "report.tex"))}},
             {"name": "call_mcp_tool", "args": {"ServerName": '"opalatex"', "ToolName": '"get_window_state"',
                                                "Arguments": json.dumps({"x": SECRET})}},
             {"name": "run_command", "args": {"CommandLine": json.dumps(f"cat {SECRET}")}},
         ])},
        {"step_index": 2, "source": "MODEL", "type": "GENERIC", "status": "DONE",
         "created_at": "2026-12-09T13:10:19Z", "content": f"tool output {SECRET}"},
        {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
         "created_at": "2026-12-09T13:10:20Z", "content": "The report holds up."},
        {"step_index": 4, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "status": "DONE",
         "created_at": "2026-12-09T13:10:21Z", "content": f"system {SECRET}"},
    )


# ── Parsing ──────────────────────────────────────────────────────────────────

def test_claude_code_keeps_the_conversation_and_drops_everything_else(tmp_path):
    conversation = et.parse_claude(_claude_transcript(tmp_path), str(tmp_path))
    exported = json.dumps(conversation.messages)
    assert SECRET not in exported and "hidden" not in exported
    assert [(m["role"], m["content"], m["tools"]) for m in conversation.messages] == [
        ("user", "Fix the introduction", []),
        ("assistant", "Reading it first.\n\nDone.", ["Read chapters/intro.tex", "Bash", "Edit .../notes.md"]),
        ("user", "/review main", []),
    ]
    assert conversation.messages[0]["created_at"] == "2026-12-09T14:00:00.000000+00:00"
    assert conversation.skipped == 0


def test_antigravity_keeps_the_conversation_and_drops_everything_else(tmp_path):
    conversation = et.parse_antigravity(_antigravity_transcript(tmp_path), str(tmp_path))
    assert SECRET not in json.dumps(conversation.messages)
    assert [(m["role"], m["content"], m["tools"]) for m in conversation.messages] == [
        ("user", "Check the report", []),
        ("assistant", "The report holds up.", ["read_file report.tex", "opalatex.get_window_state", "run_command"]),
    ]
    assert conversation.messages[0]["created_at"] == "2026-12-09T13:10:17.000000+00:00"
    assert conversation.truncated is False


def test_unknown_records_are_counted_and_an_unrecognisable_file_is_an_error(tmp_path):
    lines = _claude_transcript(tmp_path) + ["not json\n", json.dumps([1, 2]) + "\n"]
    assert et.parse_claude(lines, str(tmp_path)).skipped == 2
    with pytest.raises(et.TranscriptError, match="format is not recognised"):
        et.parse_claude(["garbage\n", "{}\n"], str(tmp_path))
    with pytest.raises(et.TranscriptError, match="format is not recognised"):
        et.parse_antigravity(["garbage\n"], str(tmp_path))
    assert et.parse_claude([], str(tmp_path)).messages == []  # a session that has just begun


def test_a_truncated_antigravity_transcript_is_marked_and_the_full_one_preferred(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    short = logs / "transcript.jsonl"
    short.write_text(json.dumps({"type": "PLANNER_RESPONSE", "content": "cut", "truncated_fields": '["content"]'}) + "\n",
                     encoding="utf-8")
    assert et.parse_antigravity(short.read_text(encoding="utf-8").splitlines()).truncated is True
    assert et.antigravity_full_transcript(short) == short
    (logs / "transcript_full.jsonl").write_text("", encoding="utf-8")
    assert et.antigravity_full_transcript(short) == logs / "transcript_full.jsonl"


# ── Which files may be read ──────────────────────────────────────────────────

def test_only_the_agents_own_transcript_folders_are_read(tmp_path):
    home = tmp_path / "home"
    inside = home / ".claude" / "projects" / "folder" / "s.jsonl"
    inside.parent.mkdir(parents=True)
    inside.write_text("", encoding="utf-8")
    assert et.checked_transcript_path("claude", str(inside), home) == inside.resolve()

    outside = tmp_path / "secrets.jsonl"
    outside.write_text("", encoding="utf-8")
    with pytest.raises(et.TranscriptError, match="outside the folders"):
        et.checked_transcript_path("claude", str(outside), home)
    sneaky = home / ".claude" / "projects" / ".." / ".." / ".." / "secrets.jsonl"
    with pytest.raises(et.TranscriptError, match="outside the folders"):
        et.checked_transcript_path("claude", str(sneaky), home)
    # Claude Code's folder is not Antigravity's.
    with pytest.raises(et.TranscriptError, match="outside the folders"):
        et.checked_transcript_path("antigravity", str(inside), home)
    with pytest.raises(et.TranscriptError, match="not a transcript file"):
        notes = home / ".claude" / "projects" / "folder" / "notes.txt"
        notes.write_text("", encoding="utf-8")
        et.checked_transcript_path("claude", str(notes), home)
    with pytest.raises(et.TranscriptError, match="does not exist"):
        et.checked_transcript_path("claude", str(home / ".claude" / "projects" / "gone.jsonl"), home)


@pytest.mark.parametrize("session", ["", "../x", "a/b", "a b", "x" * 200])
def test_a_session_id_that_cannot_name_a_file_is_refused(tmp_path, session):
    with pytest.raises(et.TranscriptError):
        et.export_path(str(tmp_path), "claude", session)


# ── The exported file ────────────────────────────────────────────────────────

def _claude_home(tmp_path, project, session="0b1c2d3e-aaaa-bbbb-cccc-111122223333"):
    home = tmp_path / "home"
    transcript = home / ".claude" / "projects" / "proj" / f"{session}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("".join(_claude_transcript(project)), encoding="utf-8")
    return home, transcript, session


def test_export_writes_one_versioned_file_per_session(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    home, transcript, session = _claude_home(tmp_path, project)
    path = et.export("claude", "Claude Code", session, str(transcript), str(project), home=home)
    assert path == project / ".opalatex" / "session" / "external" / f"claude-{session}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert {k: document[k] for k in ("version", "agent", "agent_label", "session", "title", "source_format",
                                     "skipped_records", "truncated", "started_at")} == {
        "version": 1, "agent": "claude", "agent_label": "Claude Code", "session": session,
        "title": "Fix the introduction", "source_format": "claude-code-jsonl",
        "skipped_records": 0, "truncated": False, "started_at": "2026-12-09T14:00:00.000000+00:00",
    }
    assert len(document["messages"]) == 3
    assert SECRET not in path.read_text(encoding="utf-8")
    assert str(project) not in path.read_text(encoding="utf-8")  # paths are relative to the project


def test_removing_the_copies_deletes_only_them(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    home, transcript, session = _claude_home(tmp_path, project)
    et.export("claude", "Claude Code", session, str(transcript), str(project), home=home)
    assert et.remove_all(str(project)) == 1
    assert et.remove_all(str(project)) == 0
    assert (project / ".opalatex" / "session" / "external").is_dir()


# ── Sync ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rel_path, expected", [
    (".opalatex/session/external/claude-abc.json", True),
    (".opalatex/session/external/antigravity-1-2.json", True),
    (".opalatex/session/external/.claude-abc.json.tmp", False),
    (".opalatex/session/external/nested/x.json", False),
    (".opalatex/session/devices/phone.json", False),
])
def test_external_transcript_paths(rel_path, expected):
    assert is_external_transcript(rel_path) is expected


@pytest.mark.parametrize("include_chats", [True, False])
def test_the_copies_sync_under_the_conversations_setting(tmp_path, include_chats):
    project = tmp_path / "proj"
    folder = project / ".opalatex" / "session" / "external"
    folder.mkdir(parents=True)
    (folder / "claude-abc.json").write_text("{}", encoding="utf-8")
    save_settings(str(project), CloudSettings(enabled=True, provider="local_folder", remote_folder="p",
                                              include_chats=include_chats,
                                              provider_config={"base_dir": str(tmp_path / "remote")}))
    scan = scan_project(str(project), load_state(str(project)).settings)
    rel = f"{EXTERNAL_TRANSCRIPTS_REL_DIR}/claude-abc.json"
    if include_chats:
        assert rel in scan.entries
    else:
        assert rel not in scan.entries and scan.skipped[rel] == "chats"


def test_removed_copies_are_deleted_from_the_cloud(tmp_path, monkeypatch):
    from opalatex.cloud import chats, service
    from opalatex.project import ProjectStore

    project = tmp_path / "proj"
    project.mkdir()
    db = str(tmp_path / "sessions.db")
    store = ProjectStore(db)
    store.create("alpha", "plan", "ollama/test", project_name="alpha", project_path=str(project))
    store.close_activity_connection()
    remote = tmp_path / "remote"
    remote.mkdir()
    save_settings(str(project), CloudSettings(enabled=True, provider="local_folder", remote_folder="alpha",
                                              include_chats=True, provider_config={"base_dir": str(remote)}))
    monkeypatch.setattr(chats, "_default_db_path", lambda: db)
    home, transcript, session = _claude_home(tmp_path, project)
    et.export("claude", "Claude Code", session, str(transcript), str(project), home=home)

    service.sync_project("alpha", str(project))
    uploaded = remote / "alpha" / ".opalatex" / "session" / "external" / f"claude-{session}.json"
    assert uploaded.is_file()
    et.remove_all(str(project))
    service.sync_project("alpha", str(project))
    assert not uploaded.exists()

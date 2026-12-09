"""Opening a coding agent's CLI in a terminal tab, connected to `opalatex mcp`
(opalatex/agent_clis.py; docs/specs/external_agents.md, phase 3).

The CLIs are stand-ins (shell scripts), so nothing here starts a real agent or
touches the user's own configuration: HOME and OPALATEX_HOME point into tmp.
"""

import asyncio
import json
import os
import stat
import sys

import pytest

from opalatex import agent_clis, external_access
from opalatex.agent_clis import AGENT_CLIS, AgentCliError

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in CLIs are POSIX shell scripts")

CLAUDE = AGENT_CLIS["claude"]
AGY = AGENT_CLIS["antigravity"]
COMMAND = ["/usr/bin/python3", "/opt/opalatex/main.py", "mcp"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("OPALATEX_HOME", str(tmp_path / "opalatex-home"))
    monkeypatch.delenv("SNAP", raising=False)
    return user_home


def _script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


# ── Finding the CLI ──────────────────────────────────────────────────────────

def test_the_cli_is_found_on_the_path_the_terminal_shell_builds(home, monkeypatch):
    """A directory only ~/.bashrc puts on PATH (as installers do) is searched."""
    _script(home / "agentbin" / "claude", "exit 0\n")
    (home / ".bashrc").write_text('export PATH="$HOME/agentbin:$PATH"\n', encoding="utf-8")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert agent_clis.find_cli(CLAUDE) == str(home / "agentbin" / "claude")
    assert agent_clis.find_cli(AGY) is None


def test_not_found_says_what_to_do_and_mentions_the_snap_only_there(monkeypatch):
    monkeypatch.delenv("SNAP", raising=False)
    message = agent_clis.not_found_message(AGY)
    assert "no `agy` command on the PATH of the integrated terminal" in message
    assert "snap" not in message
    monkeypatch.setenv("SNAP", "/snap/opalatex/1")
    assert "snap's confinement" in agent_clis.not_found_message(AGY)


# ── Configuration ────────────────────────────────────────────────────────────

def test_claude_gets_a_session_config_file_in_opalatex_home(home):
    argv = agent_clis.launch_argv(CLAUDE, "/bin/claude", COMMAND)
    path = agent_clis.claude_mcp_config_path()
    assert argv == ["/bin/claude", "--mcp-config", str(path)]
    assert str(path).startswith(os.environ["OPALATEX_HOME"])
    assert json.loads(path.read_text(encoding="utf-8")) == {"mcpServers": {"opalatex": {
        "type": "stdio", "command": "/usr/bin/python3", "args": ["/opt/opalatex/main.py", "mcp"]}}}
    assert not (home / ".claude").exists() and not (home / ".claude.json").exists()


def _agy_config(home, document):
    path = home / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")


def test_antigravity_registration_states(home):
    assert agent_clis.antigravity_registration(COMMAND)["state"] == "missing"
    _agy_config(home, "")
    assert agent_clis.antigravity_registration(COMMAND)["state"] == "missing"
    _agy_config(home, {"mcpServers": {"other": {"command": "x"}}})
    assert agent_clis.antigravity_registration(COMMAND)["state"] == "missing"
    entry = {"command": COMMAND[0], "args": COMMAND[1:], "disabled": False}
    _agy_config(home, {"mcpServers": {"opalatex": entry}})
    assert agent_clis.antigravity_registration(COMMAND) == {"state": "registered", "current": entry}
    _agy_config(home, {"mcpServers": {"opalatex": {**entry, "disabled": True}}})
    assert agent_clis.antigravity_registration(COMMAND)["state"] == "different"
    _agy_config(home, {"mcpServers": {"opalatex": {**entry, "args": ["/old/main.py", "mcp"]}}})
    assert agent_clis.antigravity_registration(COMMAND)["state"] == "different"
    _agy_config(home, "{broken")
    assert agent_clis.antigravity_registration(COMMAND)["state"] == "different"


def test_shell_lines_for_bash_and_powershell():
    assert agent_clis.shell_line(["/a b/claude", "--mcp-config", "/x/it's.json"], windows=False) == (
        "'/a b/claude' --mcp-config '/x/it'\"'\"'s.json'")
    assert agent_clis.shell_line([r"C:\Program Files\claude.exe", "--mcp-config", r"C:\it's.json"], windows=True) == (
        r"& 'C:\Program Files\claude.exe' '--mcp-config' 'C:\it''s.json'")


# ── The launch endpoint, with a real terminal ────────────────────────────────

def _server():
    from opalatex.ide_server import AsyncHTTPServer

    server = AsyncHTTPServer()
    responses = []
    server.send_response = lambda _w, status, body, content_type="text/plain": responses.append(
        (status, json.loads(body.decode("utf-8"))))
    return server, responses


async def _launch(server, body):
    await server.route_api("POST", "/api/external-agents/launch", {}, {}, json.dumps(body).encode(), None)


async def _wait_for_output(term, text, timeout=10.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if text in term.buffer.decode("utf-8", "replace"):
            return term.buffer.decode("utf-8", "replace")
        await asyncio.sleep(0.1)
    raise AssertionError(f"{text!r} never appeared in the terminal: {term.buffer[-500:]!r}")


def test_launch_refusals(home, tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()

    async def scenario():
        server, responses = _server()
        await _launch(server, {"agent": "nope", "projectPath": str(project), "term_id": "main-2"})
        await _launch(server, {"agent": "claude", "projectPath": str(project), "term_id": "main"})
        await _launch(server, {"agent": "claude", "projectPath": str(tmp_path / "missing"), "term_id": "main-2"})
        await _launch(server, {"agent": "claude", "projectPath": str(project), "term_id": "main-2"})
        external_access.save_config({"enabled": True})
        monkeypatch.setattr(agent_clis, "find_cli", lambda agent, search_path=None: None)
        await _launch(server, {"agent": "claude", "projectPath": str(project), "term_id": "main-2"})
        assert server.temp_terminals == {}
        return responses

    responses = asyncio.run(scenario())
    assert [(status, body["code"]) for status, body in responses] == [
        (400, "unknown_agent"), (400, "bad_terminal"), (400, "bad_project"), (409, "access_off"), (404, "not_found")]
    assert "Claude Code was not found" in responses[-1][1]["error"]


def test_launching_claude_types_its_session_command_into_a_new_tab(home, tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    claude = _script(home / "bin" / "claude", 'echo "FAKE-CLAUDE $@ in $(pwd)"\n')
    monkeypatch.setattr(agent_clis, "find_cli", lambda agent, search_path=None: str(claude) if agent.id == "claude" else None)
    monkeypatch.setattr(agent_clis, "plugin_state", lambda *args, **kwargs: {"state": "missing"})
    external_access.save_config({"enabled": True})

    async def scenario():
        server, responses = _server()
        await _launch(server, {"agent": "claude", "projectPath": str(project), "term_id": "main-2"})
        term = server.temp_terminals["main-2"]
        try:
            output = await _wait_for_output(term, "FAKE-CLAUDE --mcp-config")
        finally:
            term.close()
        return responses, output

    responses, output = asyncio.run(scenario())
    [(status, body)] = responses
    assert status == 200 and body["label"] == "Claude Code"
    config = agent_clis.claude_mcp_config_path()
    settings = agent_clis.claude_settings_path()
    assert body["command_line"] == agent_clis.shell_line(
        [str(claude), "--mcp-config", str(config), "--settings", str(settings)])
    assert f"FAKE-CLAUDE --mcp-config {config} --settings {settings} in {project}" in output
    servers = json.loads(config.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["opalatex"]["args"][-1] == "mcp"
    # The session's hooks checkpoint its turns (opalatex/external_turns.py).
    hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    [stop] = hooks["Stop"][0]["hooks"]
    assert stop["args"][-4:] == ["agent-hook", "turn-end", "--agent", "claude"]


def test_launching_claude_with_the_plugin_installed_types_the_bare_command(home, tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    claude = _script(home / "bin" / "claude", 'echo "FAKE-CLAUDE $@ in $(pwd)"\n')
    monkeypatch.setattr(agent_clis, "find_cli", lambda agent, search_path=None: str(claude) if agent.id == "claude" else None)
    monkeypatch.setattr(agent_clis, "plugin_state", lambda *args, **kwargs: {"state": "installed"})
    external_access.save_config({"enabled": True})

    async def scenario():
        server, responses = _server()
        await _launch(server, {"agent": "claude", "projectPath": str(project), "term_id": "main-2"})
        server.temp_terminals["main-2"].close()
        return responses

    [(status, body)] = asyncio.run(scenario())
    assert status == 200 and body["plugin"] == "installed"
    assert body["command_line"] == agent_clis.shell_line([str(claude)])


def test_launching_antigravity_asks_before_installing_the_plugin(home, tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setattr(external_access, "mcp_command", lambda: list(COMMAND))
    agy = _script(home / "bin" / "agy", "exit 0\n")
    monkeypatch.setattr(agent_clis, "find_cli", lambda agent, search_path=None: str(agy) if agent.id == "antigravity" else None)
    monkeypatch.setattr(agent_clis, "plugin_state", lambda *args, **kwargs: {"state": "missing"})
    installs = []
    monkeypatch.setattr(agent_clis, "install_plugin", lambda agent, executable, command, hook: installs.append(executable))
    external_access.save_config({"enabled": True})

    async def scenario():
        server, responses = _server()
        await _launch(server, {"agent": "antigravity", "projectPath": str(project), "term_id": "main-3"})
        assert server.temp_terminals == {} and installs == []
        await _launch(server, {"agent": "antigravity", "projectPath": str(project), "term_id": "main-3", "install": True})
        server.temp_terminals["main-3"].close()
        return responses

    (first_status, first), (second_status, second) = asyncio.run(scenario())
    assert (first_status, first["code"], first["plugin"]) == (409, "needs_plugin", "missing")
    assert first["command_lines"] == [agent_clis.shell_line(
        [str(agy), "plugin", "install", str(agent_clis.plugin_dir("antigravity"))])]
    assert installs == [str(agy)]
    assert second_status == 200 and second["command_line"] == agent_clis.shell_line([str(agy)])

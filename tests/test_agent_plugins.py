"""The OpalaTex plugin of each coding agent (opalatex/agent_clis.py;
docs/specs/external_agents.md).

The agents' own commands are stand-ins (a recording `run`), so nothing here
installs anything or touches the user's configuration: HOME and OPALATEX_HOME
point into tmp. The facts the shapes rest on were verified with the real CLIs
(Claude Code 2.1.340, Antigravity CLI 1.5.27, 2026-12-09):

* Claude Code installs a local marketplace's plugin and loads it in place
  (``readFromFolder``); its exec-form hooks run in sessions started by hand.
* Antigravity takes no hooks per session, copies a plugin on install, and on
  Windows finds the plugin's script neither as ``./x.cmd`` nor as ``x.cmd``,
  only through ``%PLUGIN_ROOT%``.
"""

import json
import subprocess
from pathlib import Path

import pytest

from opalatex import agent_clis
from opalatex.config import get_opalatex_home
from opalatex.agent_clis import AGENT_CLIS, AgentCliError

CLAUDE = AGENT_CLIS["claude"]
AGY = AGENT_CLIS["antigravity"]
MCP = ["/opt/OpalaTex/OpalaTex", "mcp"]


def hook_command(event, agent_id):
    return ["/opt/OpalaTex/OpalaTex", "agent-hook", event, "--agent", agent_id]


@pytest.fixture
def home(tmp_path, monkeypatch):
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("USERPROFILE", str(user_home))
    monkeypatch.setenv("OPALATEX_HOME", str(tmp_path / "opalatex-home"))
    return user_home


class FakeCli:
    """Records each command and answers `plugin list --json` with *listed*."""

    def __init__(self, listed=None, fail=None):
        self.calls = []
        self.listed = listed if listed is not None else []
        self.fail = fail or set()

    def __call__(self, argv, timeout=120):
        self.calls.append(list(argv[1:]))
        code = 1 if tuple(argv[1:3]) in self.fail else 0
        stdout = json.dumps(self.listed) if argv[1:4] == ["plugin", "list", "--json"] else ""
        return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr="boom" if code else "")


# ── The files ────────────────────────────────────────────────────────────────

def test_claude_plugin_carries_the_session_hooks_and_the_server(home):
    folder = agent_clis.write_plugin("claude", MCP, hook_command)
    assert folder == agent_clis.claude_marketplace_dir() / "opalatex"
    hooks = json.loads((folder / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert hooks == agent_clis.claude_hook_settings(lambda event: hook_command(event, "claude"))
    assert json.loads((folder / ".mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"opalatex": {"command": MCP[0], "args": ["mcp"]}}}
    manifest = json.loads((folder / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "opalatex" and manifest["version"]
    marketplace = json.loads((agent_clis.claude_marketplace_dir() / ".claude-plugin" / "marketplace.json")
                             .read_text(encoding="utf-8"))
    assert marketplace["name"] == "opalatex-local"
    assert marketplace["plugins"] == [{"name": "opalatex", "source": "./opalatex", "description": manifest["description"]}]
    assert str(folder).startswith(str(Path(get_opalatex_home())))
    assert not (home / ".claude").exists() and not (home / ".gemini").exists()


def test_antigravity_hooks_start_and_end_turns_through_the_plugin_script():
    on_windows = agent_clis.antigravity_hooks(windows=True)["opalatex-checkpoints"]
    assert set(on_windows) == {"PreInvocation", "Stop"}
    assert on_windows["PreInvocation"] == [{
        "type": "command", "command": '"%PLUGIN_ROOT%\\opalatex-hook.cmd" turn-start', "timeout": 30}]
    assert on_windows["Stop"][0]["command"] == '"%PLUGIN_ROOT%\\opalatex-hook.cmd" turn-end'
    elsewhere = agent_clis.antigravity_hooks(windows=False)["opalatex-checkpoints"]
    assert elsewhere["Stop"][0]["command"] == 'sh "$PLUGIN_ROOT/opalatex-hook.sh" turn-end'


def test_antigravity_script_runs_this_installation_with_the_event_it_is_given():
    name, text = agent_clis.antigravity_wrapper(
        ["C:\\Program Files\\OpalaTex 100%\\OpalaTex.exe", "agent-hook"], windows=True)
    assert name == "opalatex-hook.cmd"
    assert text.splitlines() == [
        "@echo off",
        '"C:\\Program Files\\OpalaTex 100%%\\OpalaTex.exe" "agent-hook" %* --agent antigravity',
    ]
    name, text = agent_clis.antigravity_wrapper(["/usr/bin/python3", "/opt/my app/main.py", "agent-hook"], windows=False)
    assert name == "opalatex-hook.sh"
    assert text.splitlines() == [
        "#!/bin/sh", "exec /usr/bin/python3 '/opt/my app/main.py' agent-hook \"$@\" --agent antigravity"]


def test_antigravity_plugin_files(home):
    files = agent_clis.plugin_files("antigravity", MCP, hook_command, windows=True)
    # No MCP server in the plugin: agy starts a plugin's server in the plugin's own
    # folder, with no project (measured with agy 1.5.30), so it is `agy mcp add`ed.
    assert set(files) == {"plugin.json", "hooks.json", "opalatex-hook.cmd"}
    assert '"/opt/OpalaTex/OpalaTex" "agent-hook" %*' in files["opalatex-hook.cmd"]
    with pytest.raises(AgentCliError, match="Unexpected agent-hook command"):
        agent_clis.plugin_files("antigravity", MCP, lambda event, agent: ["x", event])


# ── State ────────────────────────────────────────────────────────────────────

def _claude_item(**changes):
    item = {"id": "opalatex@opalatex-local", "enabled": True,
            "readFromFolder": str(agent_clis.plugin_dir("claude"))}
    item.update(changes)
    return item


def test_claude_state_follows_its_plugin_list(home):
    state = lambda listed: agent_clis.plugin_state(CLAUDE, "claude", MCP, hook_command, run=FakeCli(listed))["state"]
    assert state([]) == "missing"
    assert state([{"id": "other@x", "enabled": True}]) == "missing"
    assert state([_claude_item()]) == "installed"
    assert state([_claude_item(enabled=False)]) == "different"
    assert state([_claude_item(readFromFolder="/old/opalatex-home/plugins/claude/opalatex")]) == "different"


def test_antigravity_state_compares_the_installed_copy(home, tmp_path):
    copy = tmp_path / "agy-copy"
    item = {"name": "opalatex", "enabled": True, "path": str(copy)}
    state = lambda: agent_clis.plugin_state(AGY, "agy", MCP, hook_command, run=FakeCli([item]))
    assert state() == {"state": "different", "reason": "outdated"}  # listed, but no files
    copy.mkdir()
    for relative, text in agent_clis.plugin_files("antigravity", MCP, hook_command).items():
        (copy / relative).write_text(text, encoding="utf-8")
    # The plugin alone is not enough: the server must be registered in agy.
    assert state() == {"state": "different", "reason": "server"}
    config = home / ".gemini" / "config" / "mcp_config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"mcpServers": {"opalatex": {"command": MCP[0], "args": ["mcp"]}}}), encoding="utf-8")
    assert state() == {"state": "installed"}
    # OpalaTex moved: the copy names the old place.
    other = agent_clis.plugin_files("antigravity", MCP, lambda event, agent: ["/new/OpalaTex", "agent-hook", event, "--agent", agent])
    (copy / "opalatex-hook.cmd").write_text(other["opalatex-hook.cmd"], encoding="utf-8")
    assert state() == {"state": "different", "reason": "outdated"}
    (copy / "opalatex-hook.cmd").write_text(
        agent_clis.plugin_files("antigravity", MCP, hook_command)["opalatex-hook.cmd"], encoding="utf-8")
    # A copy of an older plugin that still carries the server would start it twice.
    (copy / "mcp_config.json").write_text("{}", encoding="utf-8")
    assert state() == {"state": "different", "reason": "outdated"}
    (copy / "mcp_config.json").unlink()
    item["enabled"] = False
    assert state() == {"state": "different", "reason": "disabled"}


def test_a_plugin_list_that_fails_is_reported(home):
    with pytest.raises(AgentCliError, match="`plugin list` failed"):
        agent_clis.plugin_state(CLAUDE, "claude", MCP, hook_command, run=FakeCli(fail={("plugin", "list")}))


# ── Installing and removing, with the agents' own commands ───────────────────

def test_claude_is_installed_from_the_local_marketplace(home):
    cli = FakeCli()
    original = cli.__call__

    def run(argv, timeout=120):
        if argv[1:3] == ["plugin", "install"]:
            cli.listed = [_claude_item()]
        return original(argv, timeout)

    agent_clis.install_plugin(CLAUDE, "claude", MCP, hook_command, run=run)
    assert ["plugin", "install", "opalatex", "--marketplace", str(agent_clis.claude_marketplace_dir()),
            "--scope", "user"] in cli.calls


def test_a_claude_plugin_loaded_from_elsewhere_is_replaced(home):
    cli = FakeCli([_claude_item(readFromFolder="/old/place/opalatex")])
    original = cli.__call__

    def run(argv, timeout=120):
        if argv[1:3] == ["plugin", "install"]:
            cli.listed = [_claude_item()]
        return original(argv, timeout)

    agent_clis.install_plugin(CLAUDE, "claude", MCP, hook_command, run=run)
    commands = [call[:3] for call in cli.calls if call[:3] != ["plugin", "list", "--json"]]
    assert commands == [["plugin", "uninstall", "opalatex@opalatex-local"],
                        ["plugin", "marketplace", "remove"],
                        ["plugin", "install", "opalatex"]]


def test_antigravity_install_registers_the_server_and_replaces_an_older_plugin(home):
    plugin = ["agy", "plugin", "install", str(agent_clis.plugin_dir("antigravity"))]
    add = ["agy", "mcp", "add", "opalatex", "--", *MCP]
    assert agent_clis.plugin_commands(AGY, "agy", MCP) == [plugin, add]
    config = home / ".gemini" / "config" / "mcp_config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"mcpServers": {"opalatex": {"command": "/old/OpalaTex", "args": ["mcp"]}}}), encoding="utf-8")
    assert agent_clis.plugin_commands(AGY, "agy", MCP) == [plugin, add]  # `mcp add` replaces the entry
    config.write_text(json.dumps({"mcpServers": {"opalatex": {"command": MCP[0], "args": ["mcp"]}}}), encoding="utf-8")
    assert agent_clis.plugin_commands(AGY, "agy", MCP) == [plugin]
    old = home / ".gemini" / "config" / "plugins" / "opalatex"
    old.mkdir(parents=True)
    (old / "mcp_config.json").write_text("{}", encoding="utf-8")
    assert agent_clis.plugin_commands(AGY, "agy", MCP) == [["agy", "plugin", "uninstall", "opalatex"], plugin]


def test_a_stale_file_of_an_older_antigravity_plugin_is_not_installed_again(home):
    folder = agent_clis.write_plugin("antigravity", MCP, hook_command)
    (folder / "mcp_config.json").write_text("{}", encoding="utf-8")  # an older OpalaTex's file
    agent_clis.write_plugin("antigravity", MCP, hook_command)
    assert not (folder / "mcp_config.json").exists() and (folder / "hooks.json").exists()


def test_an_install_that_does_not_show_up_is_an_error(home):
    with pytest.raises(AgentCliError, match="does not show OpalaTex's plugin"):
        agent_clis.install_plugin(AGY, "agy", MCP, hook_command, run=FakeCli([]))
    with pytest.raises(AgentCliError, match="`plugin install"):
        agent_clis.install_plugin(AGY, "agy", MCP, hook_command, run=FakeCli(fail={("plugin", "install")}))


def test_a_disabled_plugin_is_enabled_after_installing(home):
    cli = FakeCli([_claude_item(enabled=False)])
    original = cli.__call__

    def run(argv, timeout=120):
        if argv[1:3] == ["plugin", "enable"]:
            cli.listed = [_claude_item()]
        return original(argv, timeout)

    agent_clis.install_plugin(CLAUDE, "claude", MCP, hook_command, run=run)
    assert ["plugin", "enable", "opalatex@opalatex-local"] in cli.calls


def test_uninstall_runs_the_agents_own_commands(home):
    cli = FakeCli()
    agent_clis.uninstall_plugin(CLAUDE, "claude", run=cli)
    agent_clis.uninstall_plugin(AGY, "agy", run=cli)
    assert cli.calls == [["plugin", "uninstall", "opalatex@opalatex-local"],
                         ["plugin", "marketplace", "remove", "opalatex-local"],
                         ["plugin", "uninstall", "opalatex"]]
    config = home / ".gemini" / "config" / "mcp_config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"mcpServers": {"opalatex": {"command": "x", "args": []}}}), encoding="utf-8")
    assert agent_clis.uninstall_commands(AGY, "agy")[-1] == ["agy", "mcp", "remove", "opalatex"]


# ── Launching ────────────────────────────────────────────────────────────────

def test_with_the_plugin_installed_claude_needs_no_session_files(home):
    assert agent_clis.launch_argv(CLAUDE, "claude", MCP, hook_command=lambda e: hook_command(e, "claude"),
                                  plugin_installed=True) == ["claude"]
    argv = agent_clis.launch_argv(CLAUDE, "claude", MCP, hook_command=lambda e: hook_command(e, "claude"))
    assert argv[1] == "--mcp-config" and argv[3] == "--settings"
    assert agent_clis.launch_argv(AGY, "agy", MCP) == ["agy"]

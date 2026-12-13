"""Coding agents OpalaTex opens in its terminal, connected to `opalatex mcp`.

docs/specs/external_agents.md, phase 3. The "open in terminal" button starts a
coding agent's own CLI in a terminal tab of the project, already configured
with OpalaTex's MCP server. Each agent takes that configuration differently:

* **Claude Code** (`claude`) loads MCP servers for one session from a file,
  ``--mcp-config <file>``. OpalaTex writes that file in its own data folder;
  nothing is written into Claude Code's configuration.
* **Antigravity CLI** (`agy`) has no per-session option for MCP servers or
  hooks (``--settings`` rejects ``mcpServers`` and ``hooks``, verified with agy
  1.5.16 and 1.5.27). It is connected by OpalaTex's plugin, installed with
  ``agy plugin install`` -- the CLI's own command, never by editing its files --
  and only after the user agreed to it.

The OpalaTex plugin (see *The OpalaTex plugin of each agent* below) also
connects Claude Code in every session, however it was started, and carries the
hooks that checkpoint both agents' turns.

The CLI is looked up on the ``PATH`` of the shell the terminal tab runs, which
is not the ``PATH`` of the window's process: a desktop launch usually lacks
what the user's shell startup files add (``~/.local/bin``, an npm prefix).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .atomic_file import write_text_atomic
from .config import get_opalatex_home

#: The name the server has in an agent's configuration.
SERVER_NAME = "opalatex"

_PATH_MARKER = "__OPALATEX_TERMINAL_PATH__="


@dataclass(frozen=True)
class AgentCli:
    id: str
    label: str
    executable: str


AGENT_CLIS = {
    "claude": AgentCli("claude", "Claude Code", "claude"),
    "antigravity": AgentCli("antigravity", "Antigravity CLI", "agy"),
}


class AgentCliError(ValueError):
    """The agent cannot be started; ``code`` says why, the message what to do."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.details = details


# ─── Finding the executable ──────────────────────────────────────────────────

def terminal_search_path() -> str:
    """The ``PATH`` of a shell started by the integrated terminal.

    On Unix the terminal runs an interactive ``/bin/bash`` (terminal_manager),
    which reads ``~/.bashrc``; the same shell is asked for its ``PATH``. If it
    cannot answer, the process's own ``PATH`` is searched, which finds less but
    never something the terminal would not run.
    """
    from .external_tools import environment_with_managed_tools

    env = environment_with_managed_tools()
    if sys.platform == "win32" or not os.path.exists("/bin/bash"):
        return env.get("PATH", "")
    try:
        completed = subprocess.run(
            ["/bin/bash", "-ic", f'printf "\\n{_PATH_MARKER}%s\\n" "$PATH"'],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return env.get("PATH", "")
    for line in completed.stdout.splitlines():
        if line.startswith(_PATH_MARKER):
            return line[len(_PATH_MARKER):]
    return env.get("PATH", "")


def find_cli(agent: AgentCli, search_path: str | None = None) -> str | None:
    path = terminal_search_path() if search_path is None else search_path
    return shutil.which(agent.executable, path=path)


def not_found_message(agent: AgentCli) -> str:
    message = (
        f"{agent.label} was not found: no `{agent.executable}` command on the PATH of the "
        f"integrated terminal. Install {agent.label}, make sure `{agent.executable}` runs in a new "
        "terminal, and try again."
    )
    if os.environ.get("SNAP"):
        message += (
            " OpalaTex runs as a snap here, and the snap's confinement may hide programs installed "
            "in hidden folders of your home (such as ~/.local/bin). If it is installed, start it "
            "from a terminal outside OpalaTex instead."
        )
    return message


# ─── Configuration ───────────────────────────────────────────────────────────

def claude_mcp_config_path() -> Path:
    return Path(get_opalatex_home()) / "external_access" / "claude-mcp.json"


def write_claude_mcp_config(mcp_command: list[str]) -> Path:
    """The ``--mcp-config`` file of a Claude Code session. Holds no secret: the
    server finds the instance and its token by itself."""
    path = claude_mcp_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {"mcpServers": {SERVER_NAME: {
        "type": "stdio", "command": mcp_command[0], "args": list(mcp_command[1:]),
    }}}
    write_text_atomic(str(path), json.dumps(document, indent=2) + "\n")
    return path


def claude_settings_path() -> Path:
    return Path(get_opalatex_home()) / "external_access" / "claude-settings.json"


#: Claude Code's hook events, and the `opalatex agent-hook` event each runs.
#: ``Stop`` does not run when the user interrupts the response; the next
#: prompt's ``turn-start`` closes that turn, or ``SessionEnd`` does.
CLAUDE_HOOK_EVENTS = {
    "UserPromptSubmit": "turn-start",
    "Stop": "turn-end",
    "SessionEnd": "session-end",
}
#: Seconds per hook. ``SessionEnd`` hooks otherwise share a 1.5 s budget, too
#: short for a checkpoint; ``UserPromptSubmit``'s own limit is 30 s.
CLAUDE_HOOK_TIMEOUTS = {"UserPromptSubmit": 30, "Stop": 60, "SessionEnd": 30}


def claude_hook_settings(hook_command) -> dict:
    """The ``--settings`` document of a Claude Code session: hooks that open and
    close OpalaTex checkpoints of its turns. *hook_command(event)* is the argv
    of ``opalatex agent-hook <event> --agent claude``. Claude Code merges these
    hooks with the user's own; nothing of the user's configuration changes.

    Each hook is in exec form (``command`` plus ``args``): Claude Code spawns
    the program directly, without a shell. A shell line would be read by a
    different shell per platform (``sh`` on Linux and macOS, Git Bash on
    Windows, PowerShell when Git Bash is missing), and no single quoting suits
    them all: Git Bash took the backslashes of an unquoted Windows path as
    escapes and ran ``C:UsersAppData...OpalaTex.exe``."""
    hooks = {}
    for claude_event, event in CLAUDE_HOOK_EVENTS.items():
        program, *args = (str(arg) for arg in hook_command(event))
        hooks[claude_event] = [{"hooks": [{
            "type": "command",
            "command": program,
            "args": args,
            "timeout": CLAUDE_HOOK_TIMEOUTS[claude_event],
        }]}]
    return {"hooks": hooks}


def write_claude_settings(hook_command) -> Path:
    """The ``--settings`` file of a Claude Code session (no secret in it)."""
    path = claude_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(str(path), json.dumps(claude_hook_settings(hook_command), indent=2) + "\n")
    return path


def antigravity_config_path() -> Path:
    return Path.home() / ".gemini" / "config" / "mcp_config.json"


def antigravity_registration(mcp_command: list[str]) -> dict:
    """Whether ``agy`` already starts this installation's ``opalatex mcp``.

    ``state`` is ``registered``, ``missing`` or ``different`` (another command,
    or disabled); ``current`` is the entry found, for the user to see.
    """
    try:
        text = antigravity_config_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"state": "missing", "current": None}
    except OSError:
        return {"state": "different", "current": None}
    if not text.strip():  # agy leaves an empty file behind when no server is configured
        return {"state": "missing", "current": None}
    try:
        document = json.loads(text)
    except ValueError:
        return {"state": "different", "current": None}
    servers = document.get("mcpServers") if isinstance(document, dict) else None
    entry = servers.get(SERVER_NAME) if isinstance(servers, dict) else None
    if not isinstance(entry, dict):
        return {"state": "missing", "current": None}
    matches = (
        entry.get("command") == mcp_command[0]
        and list(entry.get("args") or []) == list(mcp_command[1:])
        and entry.get("disabled") is not True
    )
    return {"state": "registered" if matches else "different", "current": entry}


# ─── The OpalaTex plugin of each agent ───────────────────────────────────────
#
# A session's ``--settings`` reaches only the Claude Code sessions OpalaTex
# starts, and Antigravity CLI takes no hooks there at all (``--settings``
# rejects ``hooks``, verified with agy 1.5.27). A plugin installed in the agent
# reaches every session, however it was started: it carries OpalaTex's MCP
# server and the hooks that checkpoint the agent's turns. OpalaTex writes the
# plugin into its own folder and installs it with the agent's own command, only
# after the user agreed; it never edits the agent's files.
#
# * Claude Code loads an installed local plugin in place, from the folder it was
#   installed from (``readFromFolder``), so rewriting that folder updates it.
# * Antigravity CLI copies the plugin into ``~/.gemini/config/plugins/``; a
#   changed plugin (OpalaTex moved) is installed again.

PLUGIN_NAME = "opalatex"
PLUGIN_VERSION = "1.0.0"
#: The local marketplace Claude Code installs the plugin from.
CLAUDE_MARKETPLACE = "opalatex-local"
#: The named hook of Antigravity's ``hooks.json``.
ANTIGRAVITY_HOOK_NAME = "opalatex-checkpoints"
#: Antigravity's hook events, and the `opalatex agent-hook` event each runs.
#: ``PreInvocation`` runs before every model call; the command acts on the
#: first of a turn only. There is no end-of-session event.
ANTIGRAVITY_HOOK_EVENTS = {"PreInvocation": "turn-start", "Stop": "turn-end"}
ANTIGRAVITY_HOOK_TIMEOUTS = {"PreInvocation": 30, "Stop": 60}
_PLUGIN_DESCRIPTION = (
    "Connects this agent to a running OpalaTex: its window tools over MCP, and checkpoints of "
    "each turn in OpalaTex's Review."
)


def plugins_root() -> Path:
    return Path(get_opalatex_home()) / "external_access" / "plugins"


def claude_marketplace_dir() -> Path:
    return plugins_root() / "claude"


def plugin_dir(agent_id: str) -> Path:
    """The folder of the agent's plugin, as OpalaTex writes it."""
    if agent_id == "claude":
        return claude_marketplace_dir() / PLUGIN_NAME
    return plugins_root() / agent_id / PLUGIN_NAME


def _write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(str(path), json.dumps(document, indent=2) + "\n")


def _mcp_servers(mcp_command: list[str]) -> dict:
    return {"mcpServers": {SERVER_NAME: {"command": mcp_command[0], "args": list(mcp_command[1:])}}}


def _cmd_quote(arg: str) -> str:
    """An argument of a line in a Windows batch file: quoted, ``%`` doubled."""
    return '"' + str(arg).replace("%", "%%") + '"'


def antigravity_wrapper(hook_command: list[str], *, windows: bool | None = None) -> tuple[str, str]:
    """(file name, text) of the script Antigravity's hooks run.

    A plugin's hook command must be a bare program name or a path inside the
    plugin, so the absolute path of this installation's ``opalatex`` lives in
    a script in the plugin. *hook_command* is the argv before the event
    (``opalatex agent-hook``); the script adds the event it is given and
    ``--agent antigravity``.
    """
    windows = sys.platform == "win32" if windows is None else windows
    if windows:
        line = " ".join(_cmd_quote(arg) for arg in hook_command)
        # Written in text mode: the newlines become CRLF on Windows.
        return "opalatex-hook.cmd", f"@echo off\n{line} %* --agent antigravity\n"
    import shlex

    line = " ".join(shlex.quote(str(arg)) for arg in hook_command)
    return "opalatex-hook.sh", f'#!/bin/sh\nexec {line} "$@" --agent antigravity\n'


def antigravity_hook_line(event: str, *, windows: bool | None = None) -> str:
    """The ``command`` of one Antigravity hook.

    Antigravity runs it with ``cmd /c`` on Windows, where neither ``./x.cmd``
    nor a bare ``x.cmd`` in the plugin folder is found (the hook's environment
    sets ``NoDefaultCurrentDirectoryInExePath``), so the script is named through
    ``PLUGIN_ROOT``, which Antigravity sets for a plugin's hooks; ``sh -c``
    elsewhere. Verified with agy 1.5.27 on Windows.
    """
    windows = sys.platform == "win32" if windows is None else windows
    if windows:
        return f'"%PLUGIN_ROOT%\\opalatex-hook.cmd" {event}'
    return f'sh "$PLUGIN_ROOT/opalatex-hook.sh" {event}'


def antigravity_hooks(*, windows: bool | None = None) -> dict:
    hooks = {
        agy_event: [{
            "type": "command",
            "command": antigravity_hook_line(event, windows=windows),
            "timeout": ANTIGRAVITY_HOOK_TIMEOUTS[agy_event],
        }]
        for agy_event, event in ANTIGRAVITY_HOOK_EVENTS.items()
    }
    return {ANTIGRAVITY_HOOK_NAME: hooks}


def plugin_files(agent_id: str, mcp_command: list[str], hook_command, *, windows: bool | None = None) -> dict[str, str]:
    """The plugin's files, relative path → text. *hook_command(event, agent_id)*
    is the argv of ``opalatex agent-hook <event> --agent <id>``."""
    manifest = {"name": PLUGIN_NAME, "version": PLUGIN_VERSION, "description": _PLUGIN_DESCRIPTION,
                "author": {"name": "OpalaTex"}}
    dump = lambda document: json.dumps(document, indent=2) + "\n"
    if agent_id == "claude":
        return {
            ".claude-plugin/plugin.json": dump(manifest),
            "hooks/hooks.json": dump(claude_hook_settings(lambda event: hook_command(event, "claude"))),
            ".mcp.json": dump(_mcp_servers(mcp_command)),
        }
    if agent_id == "antigravity":
        base = [str(arg) for arg in hook_command("turn-start", "antigravity")]
        if base[-3:] != ["turn-start", "--agent", "antigravity"]:
            raise AgentCliError("bad_hook_command", f"Unexpected agent-hook command: {base!r}.")
        # The script adds the event and the agent to `opalatex agent-hook`.
        wrapper_name, wrapper_text = antigravity_wrapper(base[:-3], windows=windows)
        return {
            # No mcp_config.json: agy starts a plugin's MCP server in the plugin's own
            # folder and passes no project, so `opalatex mcp` finds none (measured with
            # agy 1.5.30 on Windows). The server is registered with `agy mcp add`
            # instead (`plugin_commands`), which starts it in the folder agy runs in.
            "plugin.json": dump(manifest),
            "hooks.json": dump(antigravity_hooks(windows=windows)),
            wrapper_name: wrapper_text,
        }
    raise AgentCliError("unknown_agent", f"Unknown agent {agent_id!r}.")


def write_plugin(agent_id: str, mcp_command: list[str], hook_command) -> Path:
    """Write the agent's plugin (and Claude Code's marketplace) into OpalaTex's
    folder. Returns the plugin's folder. Holds no secret."""
    folder = plugin_dir(agent_id)
    files = plugin_files(agent_id, mcp_command, hook_command)
    for relative, text in files.items():
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(str(path), text)
        if relative.endswith(".sh"):
            path.chmod(0o755)
    if agent_id == "antigravity":
        # `agy plugin install` copies the whole folder: the `mcp_config.json` an older
        # OpalaTex wrote here would come back with it. The folder is OpalaTex's own.
        for path in folder.rglob("*"):
            if path.is_file() and path.relative_to(folder).as_posix() not in files:
                path.unlink()
    if agent_id == "claude":
        _write_json(claude_marketplace_dir() / ".claude-plugin" / "marketplace.json", {
            "name": CLAUDE_MARKETPLACE,
            "owner": {"name": "OpalaTex"},
            "description": "The OpalaTex plugin of this computer's OpalaTex installation.",
            "plugins": [{"name": PLUGIN_NAME, "source": f"./{PLUGIN_NAME}", "description": _PLUGIN_DESCRIPTION}],
        })
    return folder


def _run_cli(argv: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _cli_output(completed) -> str:
    return (completed.stderr or completed.stdout or "").strip() or f"exit code {completed.returncode}"


def _same_path(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(str(b)))
    except (OSError, ValueError):
        return False


def _listed_plugins(executable: str, run) -> list[dict]:
    try:
        completed = run([executable, "plugin", "list", "--json"])
    except (OSError, subprocess.SubprocessError) as error:
        raise AgentCliError("plugin_list_failed", f"`plugin list` could not run: {error}") from None
    if completed.returncode != 0:
        raise AgentCliError("plugin_list_failed", f"`plugin list` failed: {_cli_output(completed)}")
    try:
        listed = json.loads(completed.stdout or "[]")
    except ValueError:
        raise AgentCliError("plugin_list_failed", "`plugin list --json` did not print JSON.") from None
    if isinstance(listed, dict):
        listed = listed.get("plugins") or []
    return [item for item in listed if isinstance(item, dict)] if isinstance(listed, list) else []


def plugin_state(agent: AgentCli, executable: str, mcp_command: list[str], hook_command, *, run=_run_cli) -> dict:
    """Whether the agent has this installation's plugin.

    ``state`` is ``installed``, ``missing`` or ``different`` (disabled, installed
    from elsewhere, or an Antigravity copy of an older plugin, such as one that
    names OpalaTex where it was installed before).
    """
    expected = plugin_files(agent.id, mcp_command, hook_command)
    write_plugin(agent.id, mcp_command, hook_command)
    for item in _listed_plugins(executable, run):
        if agent.id == "claude" and item.get("id") == f"{PLUGIN_NAME}@{CLAUDE_MARKETPLACE}":
            loads_ours = _same_path(str(item.get("readFromFolder") or ""), plugin_dir("claude"))
            if item.get("enabled") is True and loads_ours:
                return {"state": "installed"}
            return {"state": "different", "reason": "disabled" if loads_ours else "elsewhere"}
        if agent.id == "antigravity" and item.get("name") == PLUGIN_NAME:
            if item.get("enabled") is not True:
                return {"state": "different", "reason": "disabled"}
            installed = Path(str(item.get("path") or ""))
            if (installed / "mcp_config.json").exists():  # a plugin that still carries the server
                return {"state": "different", "reason": "outdated"}
            for relative, text in expected.items():
                try:
                    current = (installed / relative).read_text(encoding="utf-8")
                except OSError:
                    return {"state": "different", "reason": "outdated"}
                if current.replace("\r\n", "\n") != text.replace("\r\n", "\n"):
                    return {"state": "different", "reason": "outdated"}
            if antigravity_registration(mcp_command)["state"] != "registered":
                return {"state": "different", "reason": "server"}
            return {"state": "installed"}
    return {"state": "missing"}


def plugin_commands(agent: AgentCli, executable: str, mcp_command: list[str]) -> list[list[str]]:
    """The agent's own commands that install the plugin, in order, for the
    user to see before agreeing."""
    if agent.id == "claude":
        return [[executable, "plugin", "install", PLUGIN_NAME, "--marketplace", str(claude_marketplace_dir()),
                 "--scope", "user"]]
    commands = []
    if (Path.home() / ".gemini" / "config" / "plugins" / PLUGIN_NAME / "mcp_config.json").exists():
        # The plugin an older OpalaTex installed carries the server too: installing
        # over it would keep that file and start the server twice.
        commands.append([executable, "plugin", "uninstall", PLUGIN_NAME])
    commands.append([executable, "plugin", "install", str(plugin_dir("antigravity"))])
    # `mcp add` replaces an entry of the same name.
    if antigravity_registration(mcp_command)["state"] != "registered":
        commands.append([executable, "mcp", "add", SERVER_NAME, "--", *mcp_command])
    return commands


def install_plugin(agent: AgentCli, executable: str, mcp_command: list[str], hook_command, *, run=_run_cli) -> None:
    """Install (or update) the agent's plugin with its own commands, then check it."""
    write_plugin(agent.id, mcp_command, hook_command)
    if agent.id == "claude":
        _uninstall_claude_if_elsewhere(executable, run)
    for argv in plugin_commands(agent, executable, mcp_command):
        try:
            completed = run(argv)
        except (OSError, subprocess.SubprocessError) as error:
            raise AgentCliError("install_failed", f"`{' '.join(argv[1:4])}` could not run: {error}") from None
        if completed.returncode != 0:
            raise AgentCliError("install_failed", f"`{' '.join(argv[1:4])}` failed: {_cli_output(completed)}")
    state = plugin_state(agent, executable, mcp_command, hook_command, run=run)
    if state["state"] == "different" and state.get("reason") == "disabled":
        argv = [executable, "plugin", "enable",
                f"{PLUGIN_NAME}@{CLAUDE_MARKETPLACE}" if agent.id == "claude" else PLUGIN_NAME]
        completed = run(argv)
        if completed.returncode != 0:
            raise AgentCliError("install_failed", f"`plugin enable` failed: {_cli_output(completed)}")
        state = plugin_state(agent, executable, mcp_command, hook_command, run=run)
    if state["state"] != "installed":
        raise AgentCliError(
            "install_failed",
            f"{agent.label} reported success, but its plugin list does not show OpalaTex's plugin as "
            f"installed and enabled ({state.get('reason') or state['state']}).",
        )


def _uninstall_claude_if_elsewhere(executable: str, run) -> None:
    """A plugin of the same id loaded from another folder (an OpalaTex home
    that moved) is removed first; installing over it would keep the old folder."""
    for item in _listed_plugins(executable, run):
        if item.get("id") == f"{PLUGIN_NAME}@{CLAUDE_MARKETPLACE}" \
                and not _same_path(str(item.get("readFromFolder") or ""), plugin_dir("claude")):
            uninstall_plugin(AGENT_CLIS["claude"], executable, run=run)
            return


def uninstall_commands(agent: AgentCli, executable: str) -> list[list[str]]:
    """The agent's own commands that remove the plugin, for the user to see first."""
    if agent.id == "claude":
        return [[executable, "plugin", "uninstall", f"{PLUGIN_NAME}@{CLAUDE_MARKETPLACE}"],
                [executable, "plugin", "marketplace", "remove", CLAUDE_MARKETPLACE]]
    commands = [[executable, "plugin", "uninstall", PLUGIN_NAME]]
    if antigravity_registration([""])["state"] != "missing":  # whatever command it names
        commands.append([executable, "mcp", "remove", SERVER_NAME])
    return commands


def uninstall_plugin(agent: AgentCli, executable: str, *, run=_run_cli) -> None:
    """Remove the plugin with the agent's own commands."""
    for argv in uninstall_commands(agent, executable):
        try:
            completed = run(argv)
        except (OSError, subprocess.SubprocessError) as error:
            raise AgentCliError("uninstall_failed", f"`{' '.join(argv[1:4])}` could not run: {error}") from None
        if completed.returncode != 0:
            raise AgentCliError("uninstall_failed", f"`{' '.join(argv[1:4])}` failed: {_cli_output(completed)}")


# ─── The command typed into the terminal ─────────────────────────────────────

def launch_argv(agent: AgentCli, executable: str, mcp_command: list[str], hook_command=None,
                plugin_installed: bool = False) -> list[str]:
    """The command line that starts *agent* connected to OpalaTex.

    With OpalaTex's plugin installed the agent needs nothing more. Without it,
    Claude Code gets its MCP server and, given *hook_command* (see
    `claude_hook_settings`), the hooks that checkpoint its turns, both for this
    session only. Antigravity CLI is started only once its plugin is installed.
    """
    if agent.id == "claude" and not plugin_installed:
        argv = [executable, "--mcp-config", str(write_claude_mcp_config(mcp_command))]
        if hook_command is not None:
            argv += ["--settings", str(write_claude_settings(hook_command))]
        return argv
    return [executable]


def _powershell_quote(arg: str) -> str:
    return "'" + arg.replace("'", "''") + "'"


def shell_line(argv: list[str], *, windows: bool | None = None) -> str:
    """*argv* as a line for the terminal's shell: bash, or PowerShell on Windows."""
    windows = sys.platform == "win32" if windows is None else windows
    if windows:
        return "& " + " ".join(_powershell_quote(str(arg)) for arg in argv)
    import shlex

    return shlex.join(str(arg) for arg in argv)


def describe(search_path: str | None = None) -> list[dict]:
    """Each agent with whether it was found, for the window's menu."""
    path = terminal_search_path() if search_path is None else search_path
    found = []
    for agent in AGENT_CLIS.values():
        executable = find_cli(agent, path)
        found.append({"id": agent.id, "label": agent.label, "executable": agent.executable, "path": executable or ""})
    return found

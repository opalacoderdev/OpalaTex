"""Which model answers the document and editor context-menu actions.

The actions are *Translate selection*, *Look up the selection…* and the inline
editor (*Generate Content*, *Refine Selection*, *Create Illustration*, and the
Ctrl+L inline prompt). *Ask about* is not one of them: it stages a turn of the
chat, which runs on the chat's model. *Pronounce* uses a speech model, set
apart in its own settings.

The setting (``context_actions_model`` in ``ui_settings.json``) names one of
three sources:

* ``chat`` (default): the model of the chat the action was started from, which
  the front-end sends with each request. This is how every action behaved
  before the setting existed.
* ``catalog``: a model of the catalog, by id, with that entry's own credentials
  and parameters.
* ``claude_code``: the Claude Code CLI (``claude -p``), through
  ``agenticblocks.blocks.llm.claude_code.ClaudeCodeAgentBlock``, with the CLI's
  own sign-in. ``model`` is passed to ``--model`` (an alias such as ``sonnet``,
  or a full name); empty uses the CLI's default.

A setting that cannot be honoured -- a catalog model that was deleted, a
``claude`` that is not installed -- fails the action with a diagnostic naming
the setting. It never falls back to the chat's model: the user chose another
one, and running the action on a different model (perhaps a paid one) without
saying so is a hidden substitution.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SETTING_KEY = "context_actions_model"

SOURCE_CHAT = "chat"
SOURCE_CATALOG = "catalog"
SOURCE_CLAUDE_CODE = "claude_code"
SOURCES = (SOURCE_CHAT, SOURCE_CATALOG, SOURCE_CLAUDE_CODE)

#: Suggestions the settings field offers for Claude Code's ``--model``; any
#: other name the CLI accepts can be typed.
CLAUDE_CODE_MODEL_SUGGESTIONS = ("sonnet", "opus", "haiku", "fable")

#: Seconds before a Claude Code run is abandoned. Generous: a lookup reads files.
CLAUDE_CODE_TIMEOUT_S = 600.0

SETTINGS_HINT = "Settings > General > Context-menu model"


class ContextActionError(ValueError):
    """The configured model cannot run the action; the message says what to do."""


@dataclass(frozen=True)
class ContextActionRoute:
    """How one action call reaches a model.

    ``kind`` is ``"litellm"`` (``model`` is a catalog id, or the chat's model)
    or ``"claude_code"`` (``model`` is the CLI's ``--model`` value, possibly
    empty). ``source`` is the setting it came from.
    """

    kind: str
    model: str
    source: str

    @property
    def follows_chat(self) -> bool:
        return self.source == SOURCE_CHAT


def normalize_setting(value: Any) -> dict[str, str]:
    """A stored or submitted setting in its canonical shape.

    Raises ``ContextActionError`` for an unknown source or a catalog choice
    without a model; anything absent or empty means ``chat``.
    """
    if value in (None, "", {}):
        return {"source": SOURCE_CHAT, "model": ""}
    if not isinstance(value, dict):
        raise ContextActionError("The context-menu model setting must be an object.")
    source = str(value.get("source") or SOURCE_CHAT).strip()
    model = str(value.get("model") or "").strip()
    if source not in SOURCES:
        raise ContextActionError(
            f"Unknown context-menu model source {source!r}; expected one of {', '.join(SOURCES)}."
        )
    if source == SOURCE_CHAT:
        model = ""
    if source == SOURCE_CATALOG and not model:
        raise ContextActionError("Choose a catalog model for the context-menu actions.")
    return {"source": source, "model": model}


def _stored_value() -> Any:
    from .ui_settings import load_ui_settings

    return load_ui_settings().get(SETTING_KEY)


def load_setting() -> dict[str, str]:
    try:
        return normalize_setting(_stored_value())
    except ContextActionError:
        # A hand-edited file with a value this version does not know. Reported
        # as such when an action runs (resolve_route reads it strictly).
        return {"source": SOURCE_CHAT, "model": ""}


def save_setting(value: Any) -> dict[str, str]:
    from .ui_settings import save_ui_settings

    setting = normalize_setting(value)
    save_ui_settings({SETTING_KEY: setting})
    return setting


def resolve_route(chat_model: str | None) -> ContextActionRoute:
    """The route an action takes, given the model of the chat it came from.

    Raises ``ContextActionError`` when the stored setting is invalid or names a
    catalog model that no longer exists.
    """
    from .models_store import get_model

    setting = normalize_setting(_stored_value())
    source = setting["source"]
    if source == SOURCE_CLAUDE_CODE:
        return ContextActionRoute("claude_code", setting["model"], source)
    if source == SOURCE_CATALOG:
        model_id = setting["model"]
        if get_model(model_id) is None:
            raise ContextActionError(
                f"The context-menu model {model_id!r} is no longer in the model catalog. "
                f"Choose another one in {SETTINGS_HINT}."
            )
        return ContextActionRoute("litellm", model_id, source)
    return ContextActionRoute("litellm", str(chat_model or "").strip(), source)


# ─── Claude Code ─────────────────────────────────────────────────────────────

_claude_lock = threading.Lock()
_claude_lookup: tuple[str, str] | None = None  # (executable, terminal PATH)


def _lookup_claude(*, refresh: bool = False) -> tuple[str | None, str]:
    """The ``claude`` program and the ``PATH`` it was found on.

    The same lookup as the terminal's agent button (``agent_clis.find_cli``),
    on the integrated terminal's ``PATH``, which an interactive shell is asked
    for -- slow enough that a hit is remembered for the process. A miss is not
    remembered, so installing Claude Code while OpalaTex runs is picked up at
    the next action.
    """
    global _claude_lookup
    from .agent_clis import AGENT_CLIS, find_cli, terminal_search_path

    with _claude_lock:
        cached = _claude_lookup
    if cached and not refresh and os.path.exists(cached[0]):
        return cached
    search_path = terminal_search_path()
    found = find_cli(AGENT_CLIS["claude"], search_path)
    with _claude_lock:
        _claude_lookup = (found, search_path) if found else None
    return found, search_path


def find_claude_executable(*, refresh: bool = False) -> str | None:
    return _lookup_claude(refresh=refresh)[0]


def require_claude_executable() -> str:
    from .agent_clis import AGENT_CLIS, not_found_message

    executable = find_claude_executable()
    if not executable:
        raise ContextActionError(
            not_found_message(AGENT_CLIS["claude"])
            + f" It is the context-menu model chosen in {SETTINGS_HINT}."
        )
    return executable


def claude_code_workdir() -> str:
    """An empty folder for Claude Code runs that must not see any project.

    With no tools the folder is never read; it is still not the user's home or
    a project, so nothing there can be picked up by the CLI.
    """
    from .config import get_opalatex_home

    path = Path(get_opalatex_home()) / "context_actions" / "claude-code"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def claude_code_label(model: str) -> str:
    """How an answer from the CLI is attributed (a saved lookup's "Model")."""
    return f"Claude Code ({model})" if model else "Claude Code"


def build_claude_code_agent(
    route: ContextActionRoute,
    *,
    name: str,
    system_prompt: str,
    tools: list[str] | None = None,
    cwd: str | None = None,
    max_turns: int | None = None,
    effort: str = "",
    user_prompt_prefix: str = "",
):
    """A ``ClaudeCodeAgentBlock`` for one action call, isolated and confined.

    Without ``tools`` it runs in ``claude_code_workdir()``; with tools, ``cwd``
    is required, because the file tools are confined to it.
    """
    from agenticblocks.blocks.llm.claude_code import ClaudeCodeAgentBlock

    from .external_tools import environment_with_managed_tools

    if tools and not cwd:
        raise ContextActionError("A Claude Code action with tools needs a project folder.")
    executable = require_claude_executable()
    # The CLI may itself start programs (Node, ripgrep for Grep); give it the
    # PATH it was found on, which a desktop launch's own PATH may lack.
    _, search_path = _lookup_claude()
    base_env = dict(os.environ)
    if search_path:
        base_env["PATH"] = search_path
    env = environment_with_managed_tools(base_env)
    return ClaudeCodeAgentBlock(
        name=name,
        executable=executable,
        model=route.model,
        system_prompt=system_prompt,
        user_prompt_prefix=user_prompt_prefix,
        tools=list(tools or []),
        cwd=cwd or claude_code_workdir(),
        max_turns=max_turns,
        effort=effort,
        env=env,
        timeout_s=CLAUDE_CODE_TIMEOUT_S,
    )


def describe_for_settings() -> dict[str, Any]:
    """What the settings field shows: the choice, the catalog, Claude Code's state."""
    from .agent_clis import AGENT_CLIS, not_found_message
    from .models_store import load_models

    executable = find_claude_executable(refresh=True)
    return {
        SETTING_KEY: load_setting(),
        "models": [
            {
                "id": m.get("id", ""),
                "name": m.get("name", ""),
                "provider": m.get("provider", ""),
                "connection_label": m.get("connection_label", ""),
            }
            for m in load_models()
        ],
        "claude_code": {
            "found": bool(executable),
            "path": executable or "",
            "problem": "" if executable else not_found_message(AGENT_CLIS["claude"]),
            "model_suggestions": list(CLAUDE_CODE_MODEL_SUGGESTIONS),
        },
    }

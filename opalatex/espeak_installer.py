"""Install the system espeak-ng when the user asks, through the platform's own
package manager.

espeak-ng is GPL-3.0 and is deliberately never bundled (see
``agenticblocks/blocks/speech/phonemes.py``): OpalaTex loads the copy the
system has. What this module adds is the step between "you need espeak-ng" and
having it: on the user's explicit request, it runs the install command the
platform's package manager would run anyway. That is still *use*, not
distribution -- the package comes from winget, apt, dnf, zypper, pacman or
Homebrew, never from OpalaTex.

Installing a system library needs the administrator, so the command is only
offered where the platform can ask for that permission itself:

* **Windows** -- ``winget`` installs the official eSpeak NG ``.msi`` and
  Windows raises its own UAC prompt for it.
* **Linux** -- ``pkexec`` (polkit) shows the graphical password prompt and runs
  the distribution's package manager. Without ``pkexec`` or without a
  graphical session there is nobody to ask, so the command is shown for a
  terminal instead of being run.
* **macOS** -- Homebrew installs into the user's prefix without elevation.

Inside the snap espeak-ng is staged with the app, so nothing is offered there:
a missing library would be a packaging fault, not something to install.

Success is judged by whether the phonemizer can load espeak-ng afterwards, not
by the installer's exit code alone: that is the only outcome the user cares
about, and a package manager can succeed while installing the wrong thing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass

WINGET_ID = "eSpeak-NG.eSpeak-NG"
MSI_URL = "https://github.com/espeak-ng/espeak-ng/releases"

# Package manager, the arguments of a non-interactive install, the package
# that provides libespeak-ng. Checked in this order.
_LINUX_MANAGERS = (
    ("apt-get", ("install", "-y"), "libespeak-ng1"),
    ("dnf", ("install", "-y"), "espeak-ng"),
    ("zypper", ("--non-interactive", "install"), "espeak-ng"),
    ("pacman", ("-S", "--noconfirm", "--needed"), "espeak-ng"),
)

# pkexec's documented exit statuses when the program never ran.
_PKEXEC_DISMISSED = 126
_PKEXEC_NOT_AUTHORIZED = 127

# A package manager that is still running after this long is not coming back.
_TIMEOUT_SECONDS = 30 * 60
# How much of the installer's output is kept for the error message.
_OUTPUT_TAIL = 1200


class EspeakInstallError(RuntimeError):
    """Raised when espeak-ng cannot be installed from here.

    ``kind`` is ``"busy"`` while an install is already running,
    ``"unsupported"`` when this platform offers no automatic install, and
    ``"failed"`` when the installer ran and espeak-ng is still not loadable.
    """

    def __init__(self, message: str, kind: str = "failed") -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class InstallPlan:
    """How espeak-ng would be installed on this machine.

    ``command`` is empty when it cannot be run from the app; ``reason`` then
    says why, and ``display`` is the command to run in a terminal instead.
    """

    command: tuple[str, ...]
    display: str
    reason: str = ""

    @property
    def automatic(self) -> bool:
        return bool(self.command)

    def as_dict(self) -> dict:
        return {"automatic": self.automatic, "command": self.display, "reason": self.reason}


def _platform_key(platform: str) -> str:
    if platform.startswith("linux"):
        return "linux"
    if platform == "darwin":
        return "darwin"
    if platform in ("win32", "cygwin"):
        return "win32"
    return "other"


def plan(platform: str | None = None, which=shutil.which, environ=None) -> InstallPlan:
    """Return how espeak-ng can be installed here (pure; nothing is run)."""
    platform = _platform_key(platform or sys.platform)
    environ = os.environ if environ is None else environ

    if platform == "win32":
        display = f"winget install --id {WINGET_ID} --exact"
        winget = which("winget")
        if not winget:
            return InstallPlan((), display, (
                "winget is not available on this system. Download the eSpeak NG "
                f".msi installer from {MSI_URL} and run it."
            ))
        return InstallPlan((
            winget, "install", "--id", WINGET_ID, "--exact", "--silent",
            "--accept-package-agreements", "--accept-source-agreements",
        ), display)

    if platform == "darwin":
        display = "brew install espeak-ng"
        brew = which("brew")
        if not brew:
            return InstallPlan((), display, (
                "Homebrew is not installed. Install it from https://brew.sh, "
                "then run the command below."
            ))
        return InstallPlan((brew, "install", "espeak-ng"), display)

    if platform != "linux":
        return InstallPlan((), "", "Installing espeak-ng from the app is not supported on this system.")

    if environ.get("SNAP"):
        return InstallPlan((), "", (
            "This snap ships espeak-ng itself, so there is nothing to install. "
            "If it cannot be loaded, reinstall the OpalaTex snap."
        ))

    for manager, arguments, package in _LINUX_MANAGERS:
        manager_path = which(manager)
        if not manager_path:
            continue
        display = f"sudo {manager} {' '.join(arguments)} {package}"
        pkexec = which("pkexec")
        if not pkexec:
            return InstallPlan((), display, (
                "pkexec (polkit) is not available to ask for the administrator "
                "password. Run the command below in a terminal."
            ))
        if not (environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY")):
            return InstallPlan((), display, (
                "There is no graphical session to ask for the administrator "
                "password. Run the command below in a terminal."
            ))
        return InstallPlan((pkexec, manager_path, *arguments, package), display)

    return InstallPlan((), "", (
        "No supported package manager (apt, dnf, zypper, pacman) was found. "
        "Install espeak-ng with your distribution's tools."
    ))


_lock = threading.Lock()
_running = False
_last = {"state": "idle", "error": ""}


def status() -> dict:
    """Return the install plan for this machine and the state of the last run."""
    with _lock:
        state = {"state": "running" if _running else _last["state"], "error": _last["error"]}
    return {**plan().as_dict(), **state}


def _tail(output: bytes) -> str:
    text = output.decode("utf-8", "replace").replace("\r", "\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)[-_OUTPUT_TAIL:]


def _run(command: tuple[str, ...]) -> subprocess.CompletedProcess:
    kwargs = {}
    if sys.platform == "win32":
        # winget is a console program; without this a console window flashes
        # up behind the app. UAC still shows its own prompt.
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        list(command),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=_TIMEOUT_SECONDS,
        check=False,
        **kwargs,
    )


def _failure(install_plan: InstallPlan, result: subprocess.CompletedProcess, problem: str) -> str:
    is_pkexec = os.path.basename(install_plan.command[0]) == "pkexec"
    if is_pkexec and result.returncode == _PKEXEC_DISMISSED:
        return "The administrator password prompt was dismissed, so nothing was installed."
    if is_pkexec and result.returncode == _PKEXEC_NOT_AUTHORIZED:
        return (
            "The system did not authorize the installation. Run "
            f"'{install_plan.display}' in a terminal instead."
        )
    output = _tail(result.stdout or b"")
    summary = f"The installer exited with code {result.returncode}"
    if result.returncode == 0:
        summary = "The installer finished"
    message = f"{summary}, but espeak-ng still cannot be loaded. {problem}"
    if output:
        message += f"\n\nInstaller output:\n{output}"
    return message


def install() -> dict:
    """Run the platform's install command and report whether espeak-ng loads.

    Blocking (it waits for the package manager), so call it off the event
    loop. Raises ``EspeakInstallError``.
    """
    global _running
    from agenticblocks.blocks.speech import availability_problem

    install_plan = plan()
    if not install_plan.automatic:
        raise EspeakInstallError(install_plan.reason, kind="unsupported")

    with _lock:
        if _running:
            raise EspeakInstallError("espeak-ng is already being installed.", kind="busy")
        _running = True
        _last.update(state="running", error="")

    outcome = {"state": "failed", "error": "The installation stopped unexpectedly."}
    try:
        try:
            result = _run(install_plan.command)
        except subprocess.TimeoutExpired:
            raise EspeakInstallError(
                f"The installer did not finish within {_TIMEOUT_SECONDS // 60} minutes."
            )
        except OSError as exc:
            raise EspeakInstallError(f"The installer could not be started: {exc}")

        problem = availability_problem()
        if problem:
            raise EspeakInstallError(_failure(install_plan, result, problem))
        outcome = {"state": "succeeded", "error": ""}
    except EspeakInstallError as exc:
        outcome = {"state": "failed", "error": str(exc)}
        raise
    finally:
        with _lock:
            _running = False
            _last.update(outcome)
    return status()

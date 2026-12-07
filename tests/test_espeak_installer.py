"""Installing the system espeak-ng from the app.

Nothing here installs anything: the platform is chosen by argument, executables
are looked up through a fake ``which``, and the package manager is replaced. What
is pinned down is the contract -- which command each platform runs, that the
app only runs one where the system can ask for administrator permission itself,
and that success means "espeak-ng now loads", not "the installer exited 0".
"""

import json
import subprocess
from unittest.mock import AsyncMock

import pytest

from opalatex import espeak_installer
from opalatex.espeak_installer import EspeakInstallError, plan

GRAPHICAL = {"DISPLAY": ":0"}


def _which(*available):
    table = {name: f"/usr/bin/{name}" for name in available}
    return lambda name: table.get(name)


# ─── Plans ───────────────────────────────────────────────────────────────────

def test_windows_installs_the_official_package_through_winget():
    p = plan("win32", which=lambda name: r"C:\WindowsApps\winget.exe" if name == "winget" else None, environ={})

    assert p.automatic
    assert p.command[:5] == (r"C:\WindowsApps\winget.exe", "install", "--id", "eSpeak-NG.eSpeak-NG", "--exact")
    # No prompt can be answered from a hidden process: agreements are accepted
    # up front and the MSI runs without its own UI (UAC still asks).
    assert "--silent" in p.command
    assert "--accept-package-agreements" in p.command
    assert "--accept-source-agreements" in p.command


def test_windows_without_winget_points_at_the_msi():
    p = plan("win32", which=lambda name: None, environ={})

    assert not p.automatic
    assert "github.com/espeak-ng/espeak-ng/releases" in p.reason


@pytest.mark.parametrize("manager,expected", [
    ("apt-get", ("/usr/bin/pkexec", "/usr/bin/apt-get", "install", "-y", "libespeak-ng1")),
    ("dnf", ("/usr/bin/pkexec", "/usr/bin/dnf", "install", "-y", "espeak-ng")),
    ("zypper", ("/usr/bin/pkexec", "/usr/bin/zypper", "--non-interactive", "install", "espeak-ng")),
    ("pacman", ("/usr/bin/pkexec", "/usr/bin/pacman", "-S", "--noconfirm", "--needed", "espeak-ng")),
])
def test_linux_asks_polkit_and_runs_the_distributions_package_manager(manager, expected):
    p = plan("linux", which=_which(manager, "pkexec"), environ=GRAPHICAL)

    assert p.command == expected
    # The package is the one that provides libespeak-ng, which is what is loaded.
    assert p.display.startswith(f"sudo {manager} ")


def test_wayland_is_a_graphical_session_too():
    assert plan("linux", which=_which("apt-get", "pkexec"), environ={"WAYLAND_DISPLAY": "wayland-0"}).automatic


def test_linux_without_pkexec_shows_the_terminal_command():
    p = plan("linux", which=_which("apt-get"), environ=GRAPHICAL)

    assert not p.automatic
    assert p.display == "sudo apt-get install -y libespeak-ng1"
    assert "pkexec" in p.reason


def test_linux_without_a_graphical_session_shows_the_terminal_command():
    # pkexec would have nowhere to show its password prompt.
    p = plan("linux", which=_which("apt-get", "pkexec"), environ={})

    assert not p.automatic
    assert p.display == "sudo apt-get install -y libespeak-ng1"


def test_linux_without_a_known_package_manager_says_so():
    p = plan("linux", which=_which("pkexec"), environ=GRAPHICAL)

    assert not p.automatic
    assert "package manager" in p.reason


def test_nothing_is_installed_into_the_snap():
    # The snap stages espeak-ng itself; a host package would not be visible to
    # it anyway.
    p = plan("linux", which=_which("apt-get", "pkexec"), environ={**GRAPHICAL, "SNAP": "/snap/opalatex/1"})

    assert not p.automatic
    assert "snap" in p.reason


def test_macos_uses_homebrew_without_elevation():
    p = plan("darwin", which=_which("brew"), environ={})

    assert p.command == ("/usr/bin/brew", "install", "espeak-ng")


# ─── Running it ──────────────────────────────────────────────────────────────

@pytest.fixture
def linux_host(monkeypatch):
    monkeypatch.setattr(espeak_installer, "plan", lambda: plan(
        "linux", which=_which("apt-get", "pkexec"), environ=GRAPHICAL))
    monkeypatch.setattr(espeak_installer, "_running", False)
    monkeypatch.setattr(espeak_installer, "_last", {"state": "idle", "error": ""})
    return monkeypatch


def _installer(returncode, output=b"", after=lambda: None):
    calls = []

    def run(command):
        calls.append(command)
        after()
        return subprocess.CompletedProcess(command, returncode, stdout=output)
    return run, calls


def test_success_means_espeak_now_loads(linux_host):
    problem = {"value": "espeak-ng was not found"}
    run, calls = _installer(0, after=lambda: problem.update(value=""))
    linux_host.setattr(espeak_installer, "_run", run)
    linux_host.setattr("agenticblocks.blocks.speech.availability_problem", lambda: problem["value"])

    result = espeak_installer.install()

    assert calls == [("/usr/bin/pkexec", "/usr/bin/apt-get", "install", "-y", "libespeak-ng1")]
    assert result["state"] == "succeeded"


def test_an_installer_that_exits_cleanly_but_leaves_espeak_unloadable_failed(linux_host):
    run, _ = _installer(0, output=b"Setting up something-else ...\n")
    linux_host.setattr(espeak_installer, "_run", run)
    linux_host.setattr("agenticblocks.blocks.speech.availability_problem",
                       lambda: "espeak-ng was not found (libasound.so.2: cannot open shared object file)")

    with pytest.raises(EspeakInstallError) as exc:
        espeak_installer.install()

    assert exc.value.kind == "failed"
    assert "libasound.so.2" in str(exc.value)
    assert "Setting up something-else" in str(exc.value)
    assert espeak_installer.status()["state"] == "failed"


def test_a_dismissed_password_prompt_is_reported_as_such(linux_host):
    run, _ = _installer(126)
    linux_host.setattr(espeak_installer, "_run", run)
    linux_host.setattr("agenticblocks.blocks.speech.availability_problem", lambda: "missing")

    with pytest.raises(EspeakInstallError) as exc:
        espeak_installer.install()

    assert "dismissed" in str(exc.value)


def test_an_unauthorized_install_points_at_the_terminal(linux_host):
    run, _ = _installer(127)
    linux_host.setattr(espeak_installer, "_run", run)
    linux_host.setattr("agenticblocks.blocks.speech.availability_problem", lambda: "missing")

    with pytest.raises(EspeakInstallError) as exc:
        espeak_installer.install()

    assert "sudo apt-get install -y libespeak-ng1" in str(exc.value)


def test_a_second_install_while_one_runs_is_refused(linux_host):
    linux_host.setattr(espeak_installer, "_running", True)

    with pytest.raises(EspeakInstallError) as exc:
        espeak_installer.install()

    assert exc.value.kind == "busy"


def test_a_platform_without_an_automatic_install_runs_nothing(monkeypatch):
    monkeypatch.setattr(espeak_installer, "plan", lambda: plan("linux", which=_which("apt-get"), environ={}))
    monkeypatch.setattr(espeak_installer, "_run", lambda command: pytest.fail("nothing may run"))

    with pytest.raises(EspeakInstallError) as exc:
        espeak_installer.install()

    assert exc.value.kind == "unsupported"


def test_an_unexpected_error_does_not_leave_the_install_marked_running(linux_host):
    def boom(command):
        raise RuntimeError("unexpected")
    linux_host.setattr(espeak_installer, "_run", boom)

    with pytest.raises(RuntimeError):
        espeak_installer.install()

    assert espeak_installer.status()["state"] == "failed"


# ─── HTTP boundary ───────────────────────────────────────────────────────────

def _server():
    from opalatex.ide_server import AsyncHTTPServer

    server = AsyncHTTPServer()
    responses = []
    server.send_response = lambda _w, status, body, content_type="text/plain": responses.append((status, body))
    return server, responses


@pytest.mark.asyncio
async def test_the_install_endpoint_reports_success(monkeypatch):
    monkeypatch.setattr(espeak_installer, "install", lambda: {"state": "succeeded", "automatic": True})
    server, responses = _server()

    await server.route_api("POST", "/api/speech/espeak/install", {}, {}, b"{}", AsyncMock())

    status, body = responses[-1]
    assert status == 200
    assert json.loads(body)["state"] == "succeeded"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,status", [("busy", 409), ("unsupported", 400), ("failed", 500)])
async def test_the_install_endpoint_classifies_failures(monkeypatch, kind, status):
    def install():
        raise EspeakInstallError("nope", kind=kind)
    monkeypatch.setattr(espeak_installer, "install", install)
    server, responses = _server()

    await server.route_api("POST", "/api/speech/espeak/install", {}, {}, b"{}", AsyncMock())

    assert responses[-1][0] == status
    assert json.loads(responses[-1][1])["kind"] == kind

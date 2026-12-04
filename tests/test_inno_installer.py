"""Contract tests for the Inno Setup installer (packaging/windows/OpalaTex.iss).

The setup program is what the winget manifest installs, so its identity and
its per-user, no-administrator behavior are part of a published contract.
"""

import os
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml


ROOT = pathlib.Path(__file__).resolve().parents[1]
ISS = ROOT / "packaging" / "windows" / "OpalaTex.iss"
WORKFLOW = ROOT / ".github" / "workflows" / "build.yml"

# The winget ProductCode is "{AppId}_is1": changing the AppId orphans every
# existing installation, which would then never be upgraded or uninstalled.
APP_ID = "{{8E4C2B71-5F3A-4D9E-B6A2-1C7F0E93D4A5}"


def _script() -> str:
    return ISS.read_text(encoding="utf-8")


def _setup_directive(name: str) -> str:
    match = re.search(rf"^{name}=(.*)$", _script(), re.MULTILINE)
    assert match, f"{name} is missing from [Setup]"
    return match.group(1).strip()


def test_app_id_is_stable():
    assert _setup_directive("AppId") == APP_ID


def test_installs_per_user_without_administrator_rights():
    assert _setup_directive("PrivilegesRequired") == "lowest"
    # Must not offer the per-machine elevation dialog: winget declares Scope: user.
    assert _setup_directive("PrivilegesRequiredOverridesAllowed") == ""
    assert _setup_directive("DefaultDirName").startswith("{localappdata}\\Programs\\")


def test_does_not_share_the_install_ps1_directory_or_uninstall_key():
    # install.ps1 owns %LOCALAPPDATA%\OpalaTex and the "OpalaTex" uninstall key;
    # so this installer must install elsewhere.
    assert _setup_directive("DefaultDirName") != "{localappdata}\\OpalaTex"


def test_output_name_matches_the_released_asset():
    assert _setup_directive("OutputBaseFilename") == "OpalaTex-windows-x64-setup"
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert "release-assets/OpalaTex-windows-x64/OpalaTex-windows-x64-setup.exe" in workflow


def test_version_is_required_rather_than_defaulted():
    assert "#ifndef AppVersion" in _script()
    assert "#error" in _script()


def test_creates_the_same_shortcuts_as_install_ps1():
    script = _script()
    assert '{userprograms}\\{#AppName}"; Filename: "{app}\\{#AppExeName}"' in script
    assert '{userdesktop}\\{#AppName}"; Filename: "{app}\\{#AppExeName}"' in script


def test_path_entry_is_removed_only_when_this_installer_added_it():
    script = _script()
    assert "RegWriteDWordValue(HKCU, SetupStateKey, 'PathAdded', 1)" in script
    assert "'PathAdded', Added) or (Added <> 1)" in script
    # An exact-entry comparison, never a substring replacement.
    assert "PathWithoutEntry" in script and "StringChangeEx(Paths" not in script
    assert _setup_directive("ChangesEnvironment") == "yes"


def test_uninstall_sweeps_only_the_bundle_subdirectory():
    script = _script()
    assert 'Type: filesandordirs; Name: "{app}\\_internal"' in script
    assert 'Type: filesandordirs; Name: "{app}"' not in script


def test_uninstall_mirrors_uninstall_ps1_cleanup():
    script = _script()
    ps1 = (ROOT / "uninstall.ps1").read_text(encoding="utf-8")
    for key in (
        "opalatex-monitor",
        "AppUserModelId\\com.opalacoder.OpalaTex",
        "Notifications\\Settings\\com.opalacoder.OpalaTex",
    ):
        assert key in ps1
        assert key in script
    assert "'OpalaTexMonitors'" in script
    # The running-process refusal must not count the uninstaller's own first phase.
    assert "{uninstallexe}" in script


def test_webview2_check_matches_install_ps1():
    script = _script()
    ps1 = (ROOT / "install.ps1").read_text(encoding="utf-8")
    for client in re.findall(r"\{[0-9A-F-]{36}\}", ps1):
        assert client in script
    assert "86.0.622.0" in ps1 and "86.0.622.0" in script


def test_release_workflow_builds_and_uploads_the_setup():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["build"]["steps"]
    setup_step = next(s for s in steps if s.get("name") == "Build Windows Setup (Inno Setup)")
    assert "packaging\\windows\\OpalaTex.iss" in setup_step["run"]
    assert "/DAppVersion=$version" in setup_step["run"]
    upload = next(s for s in steps if s.get("name") == "Upload Windows Asset")
    assert "OpalaTex-windows-x64-setup.exe" in upload["with"]["path"]


def _find_iscc():
    candidates = [
        shutil.which("iscc"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Inno Setup 6", "ISCC.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Inno Setup 6", "ISCC.exe"),
    ]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


@pytest.mark.skipif(_find_iscc() is None, reason="Inno Setup compiler (ISCC) is not installed")
def test_script_compiles(tmp_path):
    payload = tmp_path / "payload"
    payload.mkdir()
    (payload / "OpalaTex.exe").write_bytes(b"placeholder")
    (payload / "_internal").mkdir()
    (payload / "_internal" / "data.txt").write_text("x", encoding="utf-8")
    out = tmp_path / "out"

    result = subprocess.run(
        [
            _find_iscc(),
            "/Q",
            "/DAppVersion=1.2.3",
            f"/DSourceDir={payload}",
            f"/DOutputDir={out}",
            str(ISS),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (out / "OpalaTex-windows-x64-setup.exe").is_file()


@pytest.mark.skipif(_find_iscc() is None, reason="Inno Setup compiler (ISCC) is not installed")
def test_script_refuses_to_compile_without_a_version(tmp_path):
    result = subprocess.run(
        [_find_iscc(), "/Q", f"/DOutputDir={tmp_path}", str(ISS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_script_is_not_ignored_by_git():
    # .gitignore ignores *.iss; the release build checks this one out, so it
    # needs its exception, like OpalaTex.spec.
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", str(ISS.relative_to(ROOT))],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1, "packaging/windows/OpalaTex.iss is ignored by .gitignore"

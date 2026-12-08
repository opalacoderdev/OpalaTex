"""generate_snap.sh must not pack a snap without the Google OAuth client.

``bundled_google_client.json`` is git-ignored, so a fresh clone never has it.
The snap 0.2.55 was packed from such a clone: ``snapcraft.yaml`` only printed a
warning, and Cloud sync in the installed snap answered every download with
"packaged without its Google OAuth client". The script now injects the client
from ``OPALATEX_GDRIVE_CLIENT_ID``/``_SECRET`` the way ``build_exe.sh`` does,
and refuses to pack without one unless told to with ``--without-google-client``.

These tests run the real script against stand-ins for snapcraft, LXD, sudo and
iptables, so they need a Linux host with bash.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest


ROOT = pathlib.Path(__file__).resolve().parents[1]
CLIENT = pathlib.Path("opalatex/cloud/providers/bundled_google_client.json")

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None,
    reason="generate_snap.sh only runs on Linux",
)

_FAKES = {
    "snapcraft": '#!/bin/sh\necho "$@" > "$SNAPCRAFT_CALLED"\ntouch opalatex_test_amd64.snap\n',
    "lxc": '#!/bin/sh\n[ "$1" = profile ] && echo lxdbr0\nexit 0\n',
    "sudo": '#!/bin/sh\nexec "$@"\n',
    "iptables": '#!/bin/sh\necho "-P FORWARD ACCEPT"\n',
    "python3": f'#!/bin/sh\nexec "{sys.executable}" "$@"\n',
}


@pytest.fixture
def tree(tmp_path):
    work = tmp_path / "src"
    (work / "scripts").mkdir(parents=True)
    (work / CLIENT.parent).mkdir(parents=True)
    script = (ROOT / "generate_snap.sh").read_bytes().replace(b"\r\n", b"\n")
    (work / "generate_snap.sh").write_bytes(script)
    (work / "generate_snap.sh").chmod(0o755)
    shutil.copy(ROOT / "scripts" / "embed_google_client.py", work / "scripts")
    shutil.copy(ROOT / "snapcraft.yaml", work)
    fakes = tmp_path / "bin"
    fakes.mkdir()
    for name, body in _FAKES.items():
        (fakes / name).write_text(body)
        (fakes / name).chmod(0o755)
    return work, fakes, tmp_path / "snapcraft-called"


def _run(tree, *args, **env_extra):
    work, fakes, marker = tree
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPALATEX_GDRIVE_")}
    env.update(PATH=f"{fakes}:/usr/bin:/bin", SNAPCRAFT_CALLED=str(marker), **env_extra)
    return subprocess.run(
        ["bash", str(work / "generate_snap.sh"), *args],
        env=env, capture_output=True, text=True, timeout=60,
    )


def test_a_clone_without_a_client_is_not_packed(tree):
    result = _run(tree)
    assert result.returncode != 0
    assert "No Google OAuth client to package" in result.stderr
    assert not tree[2].exists(), "snapcraft pack ran without a client"


def test_the_client_is_injected_from_the_environment(tree):
    result = _run(
        tree,
        OPALATEX_GDRIVE_CLIENT_ID="id.apps.googleusercontent.com",
        OPALATEX_GDRIVE_CLIENT_SECRET="secret",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    written = json.loads((tree[0] / CLIENT).read_text())
    assert written == {"client_id": "id.apps.googleusercontent.com", "client_secret": "secret"}
    assert tree[2].read_text().startswith("pack")
    assert "secret" not in result.stdout.replace("client_secret", "")


def test_an_already_injected_client_is_used(tree):
    (tree[0] / CLIENT).write_text('{"client_id": "x", "client_secret": "y"}\n')
    result = _run(tree)
    assert result.returncode == 0, result.stdout + result.stderr
    assert tree[2].exists()


def test_building_without_a_client_must_be_asked_for(tree):
    result = _run(tree, "--without-google-client")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "building without a Google OAuth client" in result.stdout
    # The opt-out is the script's own flag, not something snapcraft receives.
    assert "--without-google-client" not in tree[2].read_text()

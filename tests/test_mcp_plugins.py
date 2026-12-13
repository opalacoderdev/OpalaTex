"""MCP plugins in the Asset Store: catalog, platform gate, install, connector."""

import json
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from opalatex import mcp_plugins
from opalatex.assetstore import VALID_TYPES, install_asset, list_assets
from opalatex.connectors import store
from opalatex.ide_server import AsyncHTTPServer

ROOT = Path(__file__).resolve().parent.parent

SIDECAR = """mcp_plugin:
  name: "Demo Plugin"
  version: "0.3.0"
  description: "A demo MCP plugin"
  platforms: [windows]
  platform_note: "Windows 11"
  connector_id: demo
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPALATEX_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def demo(tmp_path, monkeypatch, home):
    """A plugin in an isolated store; its requirements are empty so no network is needed."""
    import opalatex.assetstore as assetstore

    plugins = tmp_path / "store" / "mcp_plugins"
    plugins.mkdir(parents=True)
    monkeypatch.setattr(assetstore, "_STORE_ROOT", tmp_path / "store")
    monkeypatch.setattr(assetstore, "_REPO_ROOT", tmp_path / "norepo")
    (plugins / "demo-plugin.yaml").write_text(SIDECAR, encoding="utf-8")
    with zipfile.ZipFile(plugins / "demo-plugin.zip", "w") as zf:
        zf.writestr("server.py", "print('hi')\n")
        zf.writestr("requirements.txt", "# nothing to install\n")
    monkeypatch.setattr(mcp_plugins, "current_platform", lambda: "windows")
    return next(a for a in list_assets("mcp_plugin") if a["id"] == "demo-plugin")


def test_the_type_is_known():
    assert "mcp_plugin" in VALID_TYPES


def test_shipped_windows_plugin_is_in_the_catalog():
    plugin = next(a for a in list_assets("mcp_plugin") if a["id"] == "mcp_win_client")
    assert plugin["platforms"] == ["windows"]
    assert plugin["connector_id"] == "windows"
    with zipfile.ZipFile(plugin["_zip"]) as zf:
        names = set(zf.namelist())
    assert {"server.py", "requirements.txt", "README.md"} <= names
    # The package must be what the sources build, so a fix there is not shipped stale.
    source = ROOT / "assetstore_sources" / "mcp_plugins" / "mcp_win_client" / "server.py"
    with zipfile.ZipFile(plugin["_zip"]) as zf:
        assert zf.read("server.py") == source.read_bytes().replace(b"\r\n", b"\n")


def test_sidecar_fields_are_normalized(demo):
    assert demo["name"] == "Demo Plugin"
    assert demo["platforms"] == ["windows"]
    assert demo["entry"] == "server.py"
    assert demo["requirements"] == "requirements.txt"


def test_a_sidecar_without_a_package_is_not_listed(demo):
    demo["_zip"].unlink()
    assert list_assets("mcp_plugin") == []


def test_unsupported_platform_is_refused_before_anything_is_written(demo, home, monkeypatch):
    monkeypatch.setattr(mcp_plugins, "current_platform", lambda: "linux")
    assert mcp_plugins.is_supported(demo) is False
    with pytest.raises(mcp_plugins.PluginInstallError, match="windows only"):
        install_asset(demo, "")
    assert not (home / "mcp_plugins").exists()


def test_install_unpacks_builds_the_environment_and_registers_the_connector(demo, home):
    summary = install_asset(demo, "")

    folder = home / "mcp_plugins" / "demo-plugin"
    assert (folder / "server.py").is_file()
    assert mcp_plugins.venv_python(demo).is_file()
    connector = store.get_connector("demo")
    assert connector.transport == "stdio"
    assert connector.command == str(mcp_plugins.venv_python(demo))
    assert connector.args == [str(folder / "server.py")]
    assert connector.cwd == str(folder)
    # The agent must still ask before every call of a server that controls the machine.
    assert connector.approval == "always"
    assert "demo" in summary
    assert mcp_plugins.is_installed(demo)


def test_reinstall_keeps_the_users_connector(demo, home):
    install_asset(demo, "")
    store.update_connector("demo", {"name": "My name", "call_timeout": 30})

    summary = install_asset(demo, "")

    assert store.get_connector("demo").name == "My name"
    assert "kept" in summary


def test_a_package_entry_cannot_escape_the_plugin_folder(demo, home):
    with zipfile.ZipFile(demo["_zip"], "a") as zf:
        zf.writestr("../escaped.txt", "x")
    with pytest.raises(mcp_plugins.PluginInstallError, match="escapes"):
        install_asset(demo, "")
    assert not (home / "mcp_plugins" / "escaped.txt").exists()


def test_failing_requirements_are_reported_and_no_connector_is_registered(demo, home):
    with zipfile.ZipFile(demo["_zip"], "w") as zf:
        zf.writestr("server.py", "")
        zf.writestr("requirements.txt", "definitely-not-a-package-xyz==99.9\n")
    with pytest.raises(mcp_plugins.PluginInstallError, match="requirements"):
        install_asset(demo, "")
    assert store.list_connectors() == []
    assert not mcp_plugins.is_installed(demo)


def test_missing_python_is_a_clear_error(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(mcp_plugins.PluginInstallError, match="Python 3.10"):
        mcp_plugins.find_python()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


def _api_harness():
    server = AsyncHTTPServer()
    responses = []
    server.send_response = lambda _w, status, body, content_type="text/plain": responses.append(
        (status, json.loads(body.decode("utf-8")))
    )
    server._refresh_live_orchestrator = lambda: None
    return server, responses


@pytest.mark.asyncio
async def test_listing_reports_support_and_install_state_without_a_project(demo, home):
    server, responses = _api_harness()

    await server.route_api("GET", "/api/assets", {"type": ["mcp_plugin"]}, {}, b"", AsyncMock())
    entry = responses[-1][1]["assets"][0]
    assert (entry["id"], entry["supported"], entry["installed"]) == ("demo-plugin", True, False)
    assert entry["platformNote"] == "Windows 11"

    body = json.dumps({"id": "demo-plugin", "type": "mcp_plugin"}).encode()
    await server.route_api("POST", "/api/assets/install", {}, {}, body, AsyncMock())
    status, payload = responses[-1]
    assert status == 200 and payload["connectorId"] == "demo"

    await server.route_api("GET", "/api/assets", {"type": ["mcp_plugin"]}, {}, b"", AsyncMock())
    assert responses[-1][1]["assets"][0]["installed"] is True


@pytest.mark.asyncio
async def test_install_endpoint_answers_an_unsupported_platform_with_the_reason(demo, home, monkeypatch):
    monkeypatch.setattr(mcp_plugins, "current_platform", lambda: "macos")
    server, responses = _api_harness()

    body = json.dumps({"id": "demo-plugin", "type": "mcp_plugin"}).encode()
    await server.route_api("POST", "/api/assets/install", {}, {}, body, AsyncMock())

    status, payload = responses[-1]
    assert status == 400
    assert "windows only" in payload["error"]

"""Build the Asset Store's MCP plugin packages from ``assetstore_sources/mcp_plugins``.

Each directory there becomes ``mcp_plugins/<id>.zip`` (next to the hand-written
``<id>.yaml`` sidecar). Entries are written in sorted order with a fixed
timestamp and LF line endings, so rebuilding unchanged sources gives a
byte-identical zip.

    python scripts/build_mcp_plugins.py
"""

from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "assetstore_sources" / "mcp_plugins"
OUTPUT = ROOT / "mcp_plugins"
_SKIP_PARTS = {"__pycache__", ".venv", ".git"}


def build(plugin_dir: Path) -> Path:
    target = OUTPUT / f"{plugin_dir.name}.zip"
    files = sorted(
        p for p in plugin_dir.rglob("*")
        if p.is_file() and not (_SKIP_PARTS & set(p.relative_to(plugin_dir).parts)) and p.suffix != ".pyc"
    )
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(plugin_dir).as_posix(), (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            # Text is stored with LF endings whatever the checkout's autocrlf did.
            zf.writestr(info, path.read_bytes().replace(b"\r\n", b"\n"))
    return target


def main() -> None:
    OUTPUT.mkdir(exist_ok=True)
    for plugin_dir in sorted(p for p in SOURCES.iterdir() if p.is_dir()):
        print("built", build(plugin_dir))


if __name__ == "__main__":
    main()

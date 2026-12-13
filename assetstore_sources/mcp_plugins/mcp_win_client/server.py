"""MCP server that controls Windows (local machine only, stdio transport).

Tools exposed:
- run_powershell: runs a PowerShell command (destructive commands are refused
  unless `confirm=True`).
- system_info: basic machine information (OS, CPU, disks).
- list_processes: running processes.
- list_windows: visible windows with title and process id.
- focus_window: brings a window to the front by title.
- open_target: opens a program, file, folder or URL.
- get_volume / set_volume: read and set the system volume.
- clipboard_get / clipboard_set: read and write the clipboard.
- type_text / press_keys: type text or keys into the focused window (SendKeys).
- mouse_position / move_mouse / click_mouse / double_click_mouse / scroll_mouse /
  press_win_key: mouse and Windows key.
- mouse_down / mouse_up / drag_mouse / draw_path: press, drag and stroke with a
  button held (drawing, selecting, moving windows).
- screen_size / window_rect / pixel_color / screenshot: where things are on the
  screen and what it looks like.

Security: this server runs commands on your machine. Use it only with a
trusted MCP client, keep the list of blocked commands, and do not run it with
administrator privileges unless you need to.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import platform
import re
import os
import socket
import subprocess
import time
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("windows")

# Make window rectangles, cursor positions and screenshots use the same
# physical pixels on a scaled (HiDPI) display.
try:
    ctypes.windll.user32.SetProcessDPIAware()
except (AttributeError, OSError):
    pass

# Patterns of commands treated as destructive. They require confirm=True.
DANGEROUS_PATTERNS = [
    r"\bRemove-Item\b",
    r"\brm\b",
    r"\bdel\b",
    r"\bFormat-Volume\b",
    r"\bStop-Computer\b",
    r"\bRestart-Computer\b",
    r"\bShutdown\b",
    r"\bStop-Process\b",
    r"\breg(\.exe)?\s+delete\b",
    r"\bdiskpart\b",
    r"\bClear-Disk\b",
    r"\bInvoke-Expression\b",
    r"\biex\b",
    r"\bSet-ExecutionPolicy\b",
]
DANGEROUS_RE = re.compile("|".join(DANGEROUS_PATTERNS), re.IGNORECASE)


def _ps(command: str, timeout: int = 60) -> dict[str, Any]:
    """Run a PowerShell command and return stdout/stderr/exit_code."""
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    return {
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
        "exit_code": completed.returncode,
    }


def _ps_json(command: str, timeout: int = 60) -> Any:
    """Run a command and convert its output (ConvertTo-Json) to a Python object."""
    import json

    out = _ps(f"{command} | ConvertTo-Json -Depth 5 -Compress", timeout=timeout)
    if out["exit_code"] != 0:
        raise RuntimeError(out["stderr"] or out["stdout"] or "PowerShell failed")
    text = out["stdout"]
    return json.loads(text) if text else None


@mcp.tool()
def run_powershell(command: str, timeout: int = 60, confirm: bool = False) -> dict[str, Any]:
    """Run a PowerShell command.

    Potentially destructive commands (deleting files, shutting down, killing
    processes, editing the registry...) are refused unless confirm=True.
    """
    if DANGEROUS_RE.search(command) and not confirm:
        return {
            "refused": True,
            "reason": "Potentially destructive command. Send it again with confirm=True if that is really what you want.",
            "command": command,
        }
    return _ps(command, timeout=max(1, min(timeout, 600)))


@mcp.tool()
def system_info() -> dict[str, Any]:
    """Basic machine information: OS, architecture, CPU, disks."""
    cpu = _ps_json(
        "Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors"
    )
    os_info = _ps_json(
        "Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, LastBootUpTime"
    )
    disks = _ps_json(
        "Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | "
        "Select-Object DeviceID, VolumeName, "
        "@{n='TotalGB';e={[math]::Round($_.Size/1GB,1)}}, "
        "@{n='FreeGB';e={[math]::Round($_.FreeSpace/1GB,1)}}"
    )
    return {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "user": _ps("$env:USERNAME")["stdout"],
        "os": os_info,
        "cpu": cpu,
        "disks": disks if isinstance(disks, list) else ([disks] if disks else []),
    }


@mcp.tool()
def list_processes(name_filter: str = "", limit: int = 25) -> list[dict[str, Any]]:
    """List running processes, optionally filtered by name."""
    safe_filter = re.sub(r"[^A-Za-z0-9._\- ]", "", name_filter)
    where = f" | Where-Object {{ $_.ProcessName -like '*{safe_filter}*' }}" if safe_filter else ""
    result = _ps_json(
        "Get-Process" + where + " | Sort-Object -Property WorkingSet64 -Descending "
        "| Select-Object -First "
        + str(max(1, min(limit, 200)))
        + " Id, ProcessName, @{n='MemMB';e={[math]::Round($_.WorkingSet64/1MB,1)}}"
    )
    if result is None:
        return []
    return result if isinstance(result, list) else [result]


@mcp.tool()
def list_windows() -> list[dict[str, Any]]:
    """List visible windows (title and owning process id)."""
    user32 = ctypes.windll.user32
    windows: list[dict[str, Any]] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        windows.append({"hwnd": hwnd, "title": buffer.value, "pid": pid.value})
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return windows


@mcp.tool()
def focus_window(title: str) -> dict[str, Any]:
    """Bring to the front the first window whose title contains `title`."""
    target = None
    for win in list_windows():
        if title.lower() in win["title"].lower():
            target = win
            break
    if target is None:
        return {"found": False, "title": title}
    hwnd = target["hwnd"]
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    ok = bool(user32.SetForegroundWindow(hwnd))
    return {"found": True, "focused": ok, "window": target}


@mcp.tool()
def open_target(target: str) -> dict[str, Any]:
    """Open a program, file, folder or URL (e.g. 'notepad', 'C:\\Temp', 'https://...')."""
    return _ps(f"Start-Process '{target.replace(chr(39), chr(39) * 2)}'")


@mcp.tool()
def get_volume() -> dict[str, Any]:
    """Read the current system audio volume (0-100)."""
    out = _ps(
        "Add-Type -TypeDefinition 'using System.Runtime.InteropServices; "
        "public class Vol { [DllImport(\"winmm.dll\")] public static extern int waveOutGetVolume(System.IntPtr h, out uint v); }'; "
        "$v = 0; [Vol]::waveOutGetVolume([System.IntPtr]::Zero, [ref]$v) | Out-Null; "
        "$left = $v -band 0xFFFF; [math]::Round($left / 0xFFFF * 100)"
    )
    return {"volume": out["stdout"], "raw": out}


@mcp.tool()
def set_volume(level: int) -> dict[str, Any]:
    """Set the system volume to `level` (0-100)."""
    level = max(0, min(100, level))
    value = int(level / 100 * 0xFFFF)
    packed = value | (value << 16)
    out = _ps(
        "Add-Type -TypeDefinition 'using System.Runtime.InteropServices; "
        "public class Vol2 { [DllImport(\"winmm.dll\")] public static extern int waveOutSetVolume(System.IntPtr h, uint v); }'; "
        f"[Vol2]::waveOutSetVolume([System.IntPtr]::Zero, {packed}) | Out-Null"
    )
    return {"volume": level, "raw": out}


@mcp.tool()
def clipboard_get() -> str:
    """Read the text content of the clipboard."""
    return _ps("Get-Clipboard -Raw")["stdout"]


@mcp.tool()
def clipboard_set(text: str) -> dict[str, Any]:
    """Write `text` to the clipboard."""
    escaped = text.replace("'", "''")
    return _ps(f"Set-Clipboard -Value '{escaped}'")


@mcp.tool()
def type_text(text: str) -> dict[str, Any]:
    """Type `text` into the focused window (uses SendKeys)."""
    escaped = text.replace("'", "''")
    return _ps(
        "Add-Type -AssemblyName System.Windows.Forms; "
        f"[System.Windows.Forms.SendKeys]::SendWait('{escaped}')"
    )


@mcp.tool()
def press_keys(keys: str) -> dict[str, Any]:
    """Press keys in the focused window, using SendKeys syntax.

    Examples: '{ENTER}', '{ESC}', '^c' (Ctrl+C), '^({ESC})' (Ctrl+Esc).
    """
    escaped = keys.replace("'", "''")
    return _ps(
        "Add-Type -AssemblyName System.Windows.Forms; "
        f"[System.Windows.Forms.SendKeys]::SendWait('{escaped}')"
    )


@mcp.tool()
def mouse_position() -> dict[str, int]:
    """Return the current mouse cursor position (x, y)."""
    pt = wt.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return {"x": pt.x, "y": pt.y}


@mcp.tool()
def move_mouse(x: int, y: int) -> dict[str, int]:
    """Move the mouse cursor to screen coordinate (x, y)."""
    ok = bool(ctypes.windll.user32.SetCursorPos(int(x), int(y)))
    return {"moved": ok, "x": int(x), "y": int(y)}


@mcp.tool()
def click_mouse(x: int = -1, y: int = -1, button: str = "left") -> dict[str, Any]:
    """Click the mouse. If x/y >= 0 the cursor is moved first. button: left|right|middle."""
    user32 = ctypes.windll.user32
    if x >= 0 and y >= 0:
        user32.SetCursorPos(int(x), int(y))
    flags = {
        "left": (0x0002, 0x0004),
        "right": (0x0008, 0x0010),
        "middle": (0x0020, 0x0040),
    }.get(button.lower(), (0x0002, 0x0004))
    user32.mouse_event(flags[0], 0, 0, 0, 0)
    user32.mouse_event(flags[1], 0, 0, 0, 0)
    return {"clicked": button, "at": mouse_position()}


_BUTTON_FLAGS = {
    "left": (0x0002, 0x0004),
    "right": (0x0008, 0x0010),
    "middle": (0x0020, 0x0040),
}
_MAX_STROKE_POINTS = 5000


def _button(button: str) -> tuple[int, int]:
    try:
        return _BUTTON_FLAGS[button.lower()]
    except KeyError:
        raise ValueError(f"Unknown button {button!r}; use left, right or middle.") from None


def _glide(x0: int, y0: int, x1: int, y1: int, step_px: int, delay: float) -> None:
    """Move the cursor from (x0, y0) to (x1, y1) in small steps, so the target
    application receives intermediate mouse-move events (drawing needs them)."""
    distance = max(abs(x1 - x0), abs(y1 - y0))
    steps = max(1, distance // max(1, step_px))
    for i in range(1, steps + 1):
        ctypes.windll.user32.SetCursorPos(x0 + (x1 - x0) * i // steps, y0 + (y1 - y0) * i // steps)
        time.sleep(delay)


@mcp.tool()
def mouse_down(button: str = "left", x: int = -1, y: int = -1) -> dict[str, Any]:
    """Press and hold a mouse button (left|right|middle). If x/y >= 0 the cursor is moved first.

    Always pair it with mouse_up.
    """
    flags = _button(button)
    if x >= 0 and y >= 0:
        ctypes.windll.user32.SetCursorPos(int(x), int(y))
    ctypes.windll.user32.mouse_event(flags[0], 0, 0, 0, 0)
    return {"pressed": button, "at": mouse_position()}


@mcp.tool()
def mouse_up(button: str = "left", x: int = -1, y: int = -1) -> dict[str, Any]:
    """Release a mouse button (left|right|middle). If x/y >= 0 the cursor is moved first."""
    flags = _button(button)
    if x >= 0 and y >= 0:
        ctypes.windll.user32.SetCursorPos(int(x), int(y))
    ctypes.windll.user32.mouse_event(flags[1], 0, 0, 0, 0)
    return {"released": button, "at": mouse_position()}


@mcp.tool()
def drag_mouse(
    x1: int, y1: int, x2: int, y2: int, button: str = "left", step_px: int = 8, step_delay_ms: int = 5,
) -> dict[str, Any]:
    """Drag from (x1, y1) to (x2, y2) with a button held: a straight line in a
    drawing program, a selection, moving a window or an icon.

    The cursor glides in steps of `step_px` pixels, `step_delay_ms` apart.
    """
    flags = _button(button)
    user32 = ctypes.windll.user32
    delay = max(0, min(step_delay_ms, 1000)) / 1000
    user32.SetCursorPos(int(x1), int(y1))
    time.sleep(0.02)
    user32.mouse_event(flags[0], 0, 0, 0, 0)
    try:
        _glide(int(x1), int(y1), int(x2), int(y2), step_px, delay)
    finally:
        user32.mouse_event(flags[1], 0, 0, 0, 0)
    return {"dragged": button, "from": {"x": int(x1), "y": int(y1)}, "to": mouse_position()}


@mcp.tool()
def draw_path(
    points: list[list[int]], button: str = "left", step_px: int = 8, step_delay_ms: int = 5, close: bool = False,
) -> dict[str, Any]:
    """Press a button at the first point, glide through every point in order,
    and release at the last: a freehand stroke, a polyline or a polygon.

    points: [[x, y], [x, y], ...] in screen coordinates, at least two. A curve
    is a list of many close points. close=True returns to the first point
    before releasing (a closed shape).
    """
    if len(points) < 2:
        raise ValueError("draw_path needs at least two points.")
    if len(points) > _MAX_STROKE_POINTS:
        raise ValueError(f"draw_path accepts at most {_MAX_STROKE_POINTS} points; split the stroke.")
    path = [(int(p[0]), int(p[1])) for p in points]
    if close:
        path.append(path[0])
    flags = _button(button)
    user32 = ctypes.windll.user32
    delay = max(0, min(step_delay_ms, 1000)) / 1000
    user32.SetCursorPos(*path[0])
    time.sleep(0.02)
    user32.mouse_event(flags[0], 0, 0, 0, 0)
    try:
        for (x0, y0), (x1, y1) in zip(path, path[1:]):
            _glide(x0, y0, x1, y1, step_px, delay)
    finally:
        user32.mouse_event(flags[1], 0, 0, 0, 0)
    return {"stroked": len(path), "ended_at": mouse_position()}


@mcp.tool()
def double_click_mouse(x: int = -1, y: int = -1, button: str = "left") -> dict[str, Any]:
    """Double-click. If x/y >= 0 the cursor is moved first."""
    flags = _button(button)
    user32 = ctypes.windll.user32
    if x >= 0 and y >= 0:
        user32.SetCursorPos(int(x), int(y))
    for _ in range(2):
        user32.mouse_event(flags[0], 0, 0, 0, 0)
        user32.mouse_event(flags[1], 0, 0, 0, 0)
        time.sleep(0.05)
    return {"double_clicked": button, "at": mouse_position()}


@mcp.tool()
def scroll_mouse(clicks: int, x: int = -1, y: int = -1) -> dict[str, Any]:
    """Scroll the wheel by `clicks` notches (positive = up, negative = down).

    If x/y >= 0 the cursor is moved first.
    """
    if x >= 0 and y >= 0:
        ctypes.windll.user32.SetCursorPos(int(x), int(y))
    ctypes.windll.user32.mouse_event(0x0800, 0, 0, int(clicks) * 120, 0)  # MOUSEEVENTF_WHEEL
    return {"scrolled": int(clicks), "at": mouse_position()}


@mcp.tool()
def screen_size() -> dict[str, int]:
    """Size in pixels of the primary screen (the coordinates the mouse tools use)."""
    user32 = ctypes.windll.user32
    return {"width": user32.GetSystemMetrics(0), "height": user32.GetSystemMetrics(1)}


@mcp.tool()
def window_rect(title: str) -> dict[str, Any]:
    """Screen rectangle of the first visible window whose title contains `title`.

    Use it to place mouse coordinates inside a window (a Paint canvas, a button).
    """
    for win in list_windows():
        if title.lower() in win["title"].lower():
            rect = wt.RECT()
            ctypes.windll.user32.GetWindowRect(win["hwnd"], ctypes.byref(rect))
            return {
                "found": True, "window": win,
                "left": rect.left, "top": rect.top, "right": rect.right, "bottom": rect.bottom,
                "width": rect.right - rect.left, "height": rect.bottom - rect.top,
            }
    return {"found": False, "title": title}


@mcp.tool()
def pixel_color(x: int, y: int) -> dict[str, Any]:
    """Color of the screen pixel at (x, y), as {"r", "g", "b", "hex"}."""
    gdi32 = ctypes.windll.gdi32
    hdc = ctypes.windll.user32.GetDC(0)
    try:
        value = gdi32.GetPixel(hdc, int(x), int(y))
    finally:
        ctypes.windll.user32.ReleaseDC(0, hdc)
    if value == 0xFFFFFFFF:  # CLR_INVALID: outside the screen
        return {"found": False, "x": int(x), "y": int(y)}
    r, g, b = value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
    return {"found": True, "r": r, "g": g, "b": b, "hex": f"#{r:02x}{g:02x}{b:02x}"}


@mcp.tool()
def screenshot(path: str, left: int = 0, top: int = 0, width: int = 0, height: int = 0) -> dict[str, Any]:
    """Save a PNG of the screen (or of a region) at `path`, to check what a drawing looks like.

    width/height of 0 mean the whole primary screen. Parent folders are created.
    """
    if not path.lower().endswith(".png"):
        raise ValueError("screenshot path must end with .png")
    user32 = ctypes.windll.user32
    width = int(width) or user32.GetSystemMetrics(0)
    height = int(height) or user32.GetSystemMetrics(1)
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive.")
    target = os.path.abspath(path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    quoted = target.replace("'", "''")
    out = _ps(
        "Add-Type -AssemblyName System.Drawing; "
        f"$b = New-Object System.Drawing.Bitmap {width}, {height}; "
        "$g = [System.Drawing.Graphics]::FromImage($b); "
        f"$g.CopyFromScreen({int(left)}, {int(top)}, 0, 0, $b.Size); "
        f"$b.Save('{quoted}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $b.Dispose()"
    )
    if out["exit_code"] != 0:
        raise RuntimeError(out["stderr"] or "screenshot failed")
    return {"saved": target, "width": width, "height": height}


@mcp.tool()
def press_win_key() -> dict[str, Any]:
    """Press the Windows key (opens the Start menu / search)."""
    user32 = ctypes.windll.user32
    user32.keybd_event(0x5B, 0, 0, 0)  # VK_LWIN down
    user32.keybd_event(0x5B, 0, 2, 0)  # VK_LWIN up
    return {"pressed": "WIN"}


if __name__ == "__main__":
    mcp.run()

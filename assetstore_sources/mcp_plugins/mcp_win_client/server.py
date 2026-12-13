"""MCP server that automates the Windows desktop (local machine only, stdio transport).

Tool groups:

- Shell and system: run_powershell, system_info, list_processes, start_process,
  kill_process, open_target, get/set_volume, media_key, lock_workstation, wait.
- Windows: list_windows, get_foreground_window, focus_window, wait_for_window,
  window_action (minimize, maximize, restore, close, ...), move_window,
  window_rect, screen_size, list_monitors.
- UI Automation (read and drive controls by name, id and type, not by pixel):
  ui_tree, ui_find, ui_element_at, ui_click, ui_set_text, ui_get_text, ui_do,
  ui_wait.
- Keyboard: type_text (any Unicode text), hotkey ("ctrl+shift+esc"),
  press_keys (SendKeys syntax), key_down / key_up, press_win_key.
- Mouse: mouse_position, move_mouse, click_mouse, double_click_mouse,
  scroll_mouse, scroll_mouse_horizontal, mouse_down / mouse_up, drag_mouse,
  draw_path.
- Clipboard: clipboard_get, clipboard_set.
- Seeing the screen: screenshot (PNG file), screenshot_image (returned inline),
  pixel_color.

Prefer the ui_* tools to coordinates: they survive layout changes, DPI scaling and
window moves. Fall back to the mouse and screenshots for controls UI Automation
cannot see (games, canvases, some custom-drawn UIs).

Security: this server runs commands on your machine. Use it only with a
trusted MCP client, keep the list of blocked commands, and do not run it with
administrator privileges unless you need to.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wt
import io
import json
import os
import platform
import re
import socket
import subprocess
import time
from typing import Any

from mcp.server.fastmcp import FastMCP, Image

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


user32 = ctypes.windll.user32
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL


def _window_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length == 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def _window_info(hwnd: int) -> dict[str, Any]:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    if user32.IsIconic(hwnd):
        state = "minimized"
    elif user32.IsZoomed(hwnd):
        state = "maximized"
    else:
        state = "normal"
    return {
        "hwnd": int(hwnd),
        "title": _window_text(hwnd),
        "pid": pid.value,
        "class_name": _window_class(hwnd),
        "state": state,
        "left": rect.left,
        "top": rect.top,
        "right": rect.right,
        "bottom": rect.bottom,
    }


def _enum_windows(include_untitled: bool = False) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def callback(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd) and (include_untitled or user32.GetWindowTextLengthW(hwnd) > 0):
            found.append(_window_info(hwnd))
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return found


def _find_window(title: str = "", hwnd: int = 0, pid: int = 0, class_name: str = "") -> dict[str, Any] | None:
    """Resolve a window: by handle when given, else the first visible window matching
    every other criterion (title is a case-insensitive substring)."""
    if hwnd:
        return _window_info(int(hwnd)) if user32.IsWindow(int(hwnd)) else None
    if not (title or pid or class_name):
        return None
    for win in _enum_windows(include_untitled=bool(class_name and not title)):
        if title and title.lower() not in win["title"].lower():
            continue
        if pid and win["pid"] != pid:
            continue
        if class_name and class_name.lower() != win["class_name"].lower():
            continue
        return win
    return None


def _require_window(title: str, hwnd: int, pid: int = 0, class_name: str = "") -> dict[str, Any]:
    win = _find_window(title, hwnd, pid, class_name)
    if win is None:
        raise ValueError(
            f"No visible window found (title={title!r}, hwnd={hwnd}, pid={pid}, class_name={class_name!r}). "
            "Use list_windows to see what is open."
        )
    return win


def _force_foreground(hwnd: int) -> bool:
    """SetForegroundWindow is refused for a background process; attaching to the
    foreground thread's input queue for the call is the documented workaround."""
    kernel32 = ctypes.windll.kernel32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    foreground = user32.GetForegroundWindow()
    fg_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    this_thread = kernel32.GetCurrentThreadId()
    attached = bool(fg_thread and fg_thread != this_thread and user32.AttachThreadInput(this_thread, fg_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
    finally:
        if attached:
            user32.AttachThreadInput(this_thread, fg_thread, False)
    return ok and user32.GetForegroundWindow() == hwnd


@mcp.tool()
def list_windows(include_untitled: bool = False) -> list[dict[str, Any]]:
    """List visible top-level windows: hwnd, title, pid, class_name, state
    (normal|minimized|maximized) and the screen rectangle (left, top, right, bottom)."""
    return _enum_windows(include_untitled)


@mcp.tool()
def get_foreground_window() -> dict[str, Any]:
    """The window that currently has the keyboard focus."""
    hwnd = user32.GetForegroundWindow()
    return _window_info(hwnd) if hwnd else {"found": False}


@mcp.tool()
def focus_window(title: str = "", hwnd: int = 0, pid: int = 0) -> dict[str, Any]:
    """Bring a window to the front (restoring it if minimized). Select it by `title`
    (substring), `hwnd` or `pid`."""
    target = _find_window(title, hwnd, pid)
    if target is None:
        return {"found": False, "title": title, "hwnd": hwnd, "pid": pid}
    ok = _force_foreground(target["hwnd"])
    return {"found": True, "focused": ok, "window": _window_info(target["hwnd"])}


@mcp.tool()
def wait_for_window(title: str = "", hwnd: int = 0, pid: int = 0, timeout_s: float = 10, gone: bool = False) -> dict[str, Any]:
    """Wait until a window exists (or, with gone=True, until it no longer exists)."""
    deadline = time.monotonic() + max(0.0, min(timeout_s, 300))
    while True:
        win = _find_window(title, hwnd, pid)
        if (win is None) == gone:
            return {"ok": True, "window": win}
        if time.monotonic() >= deadline:
            return {"ok": False, "timeout": True, "window": win}
        time.sleep(0.1)


_WINDOW_ACTIONS = {
    "minimize": 6,   # SW_MINIMIZE
    "maximize": 3,   # SW_MAXIMIZE
    "restore": 9,    # SW_RESTORE
    "show": 5,       # SW_SHOW
    "hide": 0,       # SW_HIDE
}


@mcp.tool()
def window_action(action: str, title: str = "", hwnd: int = 0, pid: int = 0) -> dict[str, Any]:
    """Change a window's state. action: minimize | maximize | restore | show | hide |
    close | topmost | not_topmost.

    `close` posts WM_CLOSE: the application may ask to save first, exactly as if the
    user clicked the X. Select the window by `title`, `hwnd` or `pid`.
    """
    action = action.lower()
    win = _require_window(title, hwnd, pid)
    handle = win["hwnd"]
    if action in _WINDOW_ACTIONS:
        user32.ShowWindow(handle, _WINDOW_ACTIONS[action])
    elif action == "close":
        user32.PostMessageW(handle, 0x0010, 0, 0)  # WM_CLOSE
    elif action in ("topmost", "not_topmost"):
        insert_after = wt.HWND(-1 if action == "topmost" else -2)
        user32.SetWindowPos(handle, insert_after, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # NOSIZE|NOMOVE|NOACTIVATE
    else:
        raise ValueError(
            f"Unknown action {action!r}; use minimize, maximize, restore, show, hide, close, topmost or not_topmost."
        )
    time.sleep(0.1)
    return {"action": action, "window": _window_info(handle) if user32.IsWindow(handle) else None}


@mcp.tool()
def move_window(
    x: int, y: int, width: int = 0, height: int = 0, title: str = "", hwnd: int = 0, pid: int = 0
) -> dict[str, Any]:
    """Move a window so its top-left corner is at (x, y), and resize it when width and
    height are both greater than zero. Restores it first if it is minimized or maximized."""
    win = _require_window(title, hwnd, pid)
    handle = win["hwnd"]
    if win["state"] != "normal":
        user32.ShowWindow(handle, 9)
    resize = width > 0 and height > 0
    flags = 0x0004 | 0x0010 | (0 if resize else 0x0001)  # NOZORDER | NOACTIVATE | (NOSIZE)
    w = int(width) if resize else 0
    h = int(height) if resize else 0
    user32.SetWindowPos(handle, wt.HWND(0), int(x), int(y), w, h, flags)
    return {"window": _window_info(handle)}


@mcp.tool()
def screen_size() -> dict[str, int]:
    """Size in pixels of the primary screen (the coordinates the mouse tools use)."""
    return {"width": user32.GetSystemMetrics(0), "height": user32.GetSystemMetrics(1)}


@mcp.tool()
def list_monitors() -> list[dict[str, Any]]:
    """Every monitor with its rectangle in virtual-screen coordinates (the primary
    one starts at 0, 0; others can have negative coordinates)."""

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    monitors: list[dict[str, Any]] = []
    Proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

    def callback(hmon, _hdc, _rect, _lparam):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        r, w = info.rcMonitor, info.rcWork
        monitors.append({
            "primary": bool(info.dwFlags & 1),
            "left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
            "width": r.right - r.left, "height": r.bottom - r.top,
            "work_area": {"left": w.left, "top": w.top, "right": w.right, "bottom": w.bottom},
        })
        return True

    user32.EnumDisplayMonitors(None, None, Proc(callback), 0)
    return monitors


@mcp.tool()
def window_rect(title: str = "", hwnd: int = 0, pid: int = 0) -> dict[str, Any]:
    """Screen rectangle of a window, selected by `title` (substring), `hwnd` or `pid`.

    Use it to place mouse coordinates inside a window (a Paint canvas, a button).
    """
    win = _find_window(title, hwnd, pid)
    if win is None:
        return {"found": False, "title": title}
    return {
        "found": True, "window": win,
        "left": win["left"], "top": win["top"], "right": win["right"], "bottom": win["bottom"],
        "width": win["right"] - win["left"], "height": win["bottom"] - win["top"],
    }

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


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT_UNION(ctypes.Union):
    # MOUSEINPUT is the largest member: it fixes sizeof(INPUT), which SendInput checks.
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUT_UNION)]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_NAMED_KEYS = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "menu": 0x12,
    "win": 0x5B, "windows": 0x5B, "super": 0x5B, "meta": 0x5B, "cmd": 0x5B, "rwin": 0x5C,
    "lctrl": 0xA2, "rctrl": 0xA3, "lshift": 0xA0, "rshift": 0xA1, "lalt": 0xA4, "ralt": 0xA5, "altgr": 0xA5,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "spacebar": 0x20,
    "backspace": 0x08, "bksp": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "ins": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91, "printscreen": 0x2C, "prtsc": 0x2C,
    "pause": 0x13, "apps": 0x5D, "contextmenu": 0x5D,
    "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "medianext": 0xB0, "mediaprev": 0xB1, "mediastop": 0xB2, "mediaplaypause": 0xB3,
}
for _n in range(1, 25):
    _NAMED_KEYS[f"f{_n}"] = 0x6F + _n
_EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5, 0x90}


def _vk(name: str) -> int:
    key = name.strip().lower()
    if key in _NAMED_KEYS:
        return _NAMED_KEYS[key]
    if len(name.strip()) == 1:
        scan = user32.VkKeyScanW(ord(name.strip()))
        if scan != -1:
            return scan & 0xFF
    raise ValueError(f"Unknown key {name!r}. Use a letter, digit, F1-F24 or a name such as ctrl, shift, alt, win, enter, esc, tab, up.")


def _send(inputs: list[_INPUT]) -> None:
    if not inputs:
        return
    array = (_INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), array, ctypes.sizeof(_INPUT))
    if sent != len(inputs):
        raise OSError(
            f"SendInput injected {sent} of {len(inputs)} events: the target window is probably running "
            "with higher privileges than this server (UIPI)."
        )


def _key_event(vk: int = 0, up: bool = False, unicode_unit: int = 0) -> _INPUT:
    event = _INPUT(type=1)
    flags = _KEYEVENTF_KEYUP if up else 0
    if unicode_unit:
        event.u.ki = _KEYBDINPUT(0, unicode_unit, flags | _KEYEVENTF_UNICODE, 0, 0)
    else:
        if vk in _EXTENDED_VKS:
            flags |= _KEYEVENTF_EXTENDEDKEY
        event.u.ki = _KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0) & 0xFF, flags, 0, 0)
    return event


@mcp.tool()
def type_text(text: str, interval_ms: int = 0) -> dict[str, Any]:
    """Type `text` into the focused window, character by character, as Unicode input.

    Any character works (accents, symbols, emoji, `+ ^ % ~ { }`); a newline presses
    Enter and a tab presses Tab. `interval_ms` pauses between characters for
    applications that drop fast input.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    interval = max(0, min(interval_ms, 1000)) / 1000
    count = 0
    for char in text:
        if char == "\n":
            events = [_key_event(0x0D), _key_event(0x0D, up=True)]
        elif char == "\t":
            events = [_key_event(0x09), _key_event(0x09, up=True)]
        else:
            data = char.encode("utf-16-le")
            units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
            events = [_key_event(unicode_unit=u, up=up) for u in units for up in (False, True)]
        _send(events)
        count += 1
        if interval:
            time.sleep(interval)
    return {"typed": count}


@mcp.tool()
def hotkey(keys: str, hold_ms: int = 30) -> dict[str, Any]:
    """Press a key combination in the focused window, e.g. "ctrl+c", "alt+f4",
    "ctrl+shift+esc", "win+d", "enter", "f5". Separate keys with "+"; write "plus"
    for the + key itself. Modifiers are held while the other keys are pressed."""
    names = [part for part in re.split(r"\s*\+\s*", keys.strip()) if part]
    if not names:
        raise ValueError("hotkey needs at least one key.")
    codes = [_vk(name) for name in names]
    _send([_key_event(vk) for vk in codes])
    time.sleep(max(0, min(hold_ms, 2000)) / 1000)
    _send([_key_event(vk, up=True) for vk in reversed(codes)])
    return {"pressed": names}


@mcp.tool()
def key_down(key: str) -> dict[str, Any]:
    """Press and hold one key (ctrl, shift, a, f5, ...). Always pair it with key_up."""
    _send([_key_event(_vk(key))])
    return {"down": key}


@mcp.tool()
def key_up(key: str) -> dict[str, Any]:
    """Release a key held with key_down."""
    _send([_key_event(_vk(key), up=True)])
    return {"up": key}


@mcp.tool()
def media_key(name: str) -> dict[str, Any]:
    """Press a media key: play_pause | next | previous | stop | volume_up | volume_down | mute."""
    keys = {
        "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
        "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD,
    }
    try:
        vk = keys[name.lower()]
    except KeyError:
        raise ValueError(f"Unknown media key {name!r}; use {', '.join(keys)}.") from None
    _send([_key_event(vk), _key_event(vk, up=True)])
    return {"pressed": name}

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
def scroll_mouse_horizontal(clicks: int, x: int = -1, y: int = -1) -> dict[str, Any]:
    """Scroll the horizontal wheel by `clicks` notches (positive = right, negative = left).

    If x/y >= 0 the cursor is moved first.
    """
    if x >= 0 and y >= 0:
        ctypes.windll.user32.SetCursorPos(int(x), int(y))
    ctypes.windll.user32.mouse_event(0x1000, 0, 0, int(clicks) * 120, 0)  # MOUSEEVENTF_HWHEEL
    return {"scrolled_horizontally": int(clicks), "at": mouse_position()}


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


def _grab(left: int, top: int, width: int, height: int):
    """A PIL image of a screen rectangle, in virtual-screen coordinates."""
    from PIL import ImageGrab

    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive.")
    return ImageGrab.grab(bbox=(left, top, left + width, top + height), all_screens=True)


def _region(left: int, top: int, width: int, height: int, title: str, hwnd: int) -> tuple[int, int, int, int]:
    if title or hwnd:
        win = _require_window(title, hwnd)
        return win["left"], win["top"], win["right"] - win["left"], win["bottom"] - win["top"]
    return int(left), int(top), int(width) or user32.GetSystemMetrics(0), int(height) or user32.GetSystemMetrics(1)


@mcp.tool()
def screenshot(
    path: str, left: int = 0, top: int = 0, width: int = 0, height: int = 0, title: str = "", hwnd: int = 0,
) -> dict[str, Any]:
    """Save a PNG of the screen, of a region, or of a window (`title` / `hwnd`) at `path`.

    width/height of 0 mean the whole primary screen. Parent folders are created.
    Use screenshot_image to look at the result directly instead of saving a file.
    """
    if not path.lower().endswith(".png"):
        raise ValueError("screenshot path must end with .png")
    x, y, w, h = _region(left, top, width, height, title, hwnd)
    image = _grab(x, y, w, h)
    target = os.path.abspath(path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    image.save(target, "PNG")
    return {"saved": target, "left": x, "top": y, "width": w, "height": h}


@mcp.tool()
def screenshot_image(
    left: int = 0, top: int = 0, width: int = 0, height: int = 0, title: str = "", hwnd: int = 0,
    max_width: int = 1600,
) -> list:  # unparameterized: FastMCP cannot build an output schema for Image
    """Look at the screen: returns the screenshot itself (and a line saying what it covers).

    Captures the primary screen, a region, or a window (`title` / `hwnd`). An image wider than
    `max_width` is scaled down; the text line gives the scale, so a point (px, py) in the image
    is at (left + px * scale, top + py * scale) on the screen. Coordinates of the mouse tools
    are always screen coordinates.
    """
    x, y, w, h = _region(left, top, width, height, title, hwnd)
    image = _grab(x, y, w, h)
    scale = 1.0
    if max_width > 0 and image.width > max_width:
        scale = image.width / max_width
        image = image.resize((max_width, max(1, round(image.height / scale))))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "PNG", optimize=False)
    info = {"left": x, "top": y, "width": w, "height": h, "image_width": image.width,
            "image_height": image.height, "scale": round(scale, 4)}
    return [json.dumps(info), Image(data=buffer.getvalue(), format="png")]


# ---------------------------------------------------------------------------
# UI Automation: find and drive controls by name / id / type
# ---------------------------------------------------------------------------

_MAX_SCAN = 8000          # controls visited per search before giving up
_NAME_LIMIT = 160


def _uia():
    """The uiautomation module, with COM initialized on the calling thread."""
    import uiautomation as auto

    return auto


@contextlib.contextmanager
def _uia_thread():
    auto = _uia()
    with auto.UIAutomationInitializerInThread():
        yield auto


def _type_name(control) -> str:
    name = control.ControlTypeName or ""
    return name[:-7] if name.endswith("Control") else name


def _safe(read, default=None):
    try:
        return read()
    except Exception:  # a control can vanish between enumeration and the read
        return default


def _describe(control, auto, depth: int | None = None, with_patterns: bool = False) -> dict[str, Any]:
    rect = _safe(lambda: control.BoundingRectangle)
    info: dict[str, Any] = {}
    if depth is not None:
        info["depth"] = depth
    info["control_type"] = _type_name(control)
    info["name"] = (_safe(lambda: control.Name, "") or "")[:_NAME_LIMIT]
    automation_id = _safe(lambda: control.AutomationId, "")
    if automation_id:
        info["automation_id"] = automation_id
    class_name = _safe(lambda: control.ClassName, "")
    if class_name:
        info["class_name"] = class_name
    if rect is not None and rect.width() > 0 and rect.height() > 0:
        info["rect"] = [rect.left, rect.top, rect.right, rect.bottom]
        info["center"] = [rect.xcenter(), rect.ycenter()]
    if not _safe(lambda: control.IsEnabled, True):
        info["enabled"] = False
    if _safe(lambda: control.IsOffscreen, False):
        info["offscreen"] = True
    if with_patterns:
        found = [
            label for label, pid in (
                ("invoke", auto.PatternId.InvokePattern), ("value", auto.PatternId.ValuePattern),
                ("toggle", auto.PatternId.TogglePattern), ("expand_collapse", auto.PatternId.ExpandCollapsePattern),
                ("selection_item", auto.PatternId.SelectionItemPattern), ("scroll_item", auto.PatternId.ScrollItemPattern),
                ("text", auto.PatternId.TextPattern), ("range_value", auto.PatternId.RangeValuePattern),
            ) if _safe(lambda: control.GetPattern(pid)) is not None
        ]
        info["patterns"] = found
        value = _safe(lambda: control.GetValuePattern().Value) if "value" in found else None
        if value:
            info["value"] = value[:_NAME_LIMIT * 2]
    return info


def _root_for(auto, window: str, hwnd: int, pid: int):
    """The UIA element to search under: a window when one is named, else the desktop."""
    if window or hwnd or pid:
        win = _require_window(window, hwnd, pid)
        return auto.ControlFromHandle(win["hwnd"]), win
    return auto.GetRootControl(), None


def _matcher(name: str, exact: bool, automation_id: str, control_type: str, class_name: str):
    wanted_type = control_type.strip().lower()
    if wanted_type.endswith("control"):
        wanted_type = wanted_type[:-7]
    name_l = name.lower()

    def matches(control) -> bool:
        if wanted_type and _type_name(control).lower() != wanted_type:
            return False
        if automation_id and _safe(lambda: control.AutomationId, "") != automation_id:
            return False
        if class_name and _safe(lambda: control.ClassName, "") != class_name:
            return False
        if name:
            actual = _safe(lambda: control.Name, "") or ""
            if (actual.lower() != name_l) if exact else (name_l not in actual.lower()):
                return False
        return True

    return matches


def _search(
    auto, window: str, hwnd: int, pid: int, name: str, exact: bool, automation_id: str, control_type: str,
    class_name: str, max_depth: int, limit: int, timeout_s: float,
) -> tuple[list[Any], dict[str, Any] | None, bool]:
    """Controls matching every criterion, in document order. Returns (controls, window, truncated)."""
    root, win = _root_for(auto, window, hwnd, pid)
    matches = _matcher(name, exact, automation_id, control_type, class_name)
    found: list[Any] = []
    deadline = time.monotonic() + max(0.5, timeout_s)
    scanned = 0
    for control, _depth in auto.WalkControl(root, includeTop=False, maxDepth=max_depth):
        scanned += 1
        if matches(control):
            found.append(control)
            if len(found) >= limit:
                return found, win, False
        if scanned >= _MAX_SCAN or time.monotonic() > deadline:
            return found, win, True
    return found, win, False


def _pick(controls: list[Any], index: int, what: str):
    if not controls:
        raise LookupError(f"No control matched {what}. Use ui_tree or ui_find to see what is there.")
    if index < 0 or index >= len(controls):
        raise IndexError(f"index {index} is out of range: {len(controls)} control(s) matched {what}.")
    return controls[index]


def _selector_text(window: str, name: str, automation_id: str, control_type: str, class_name: str) -> str:
    parts = [f"{k}={v!r}" for k, v in (
        ("window", window), ("name", name), ("automation_id", automation_id),
        ("control_type", control_type), ("class_name", class_name)) if v]
    return ", ".join(parts) or "the selector"


@mcp.tool()
def ui_tree(
    window: str = "", hwnd: int = 0, pid: int = 0, max_depth: int = 4, max_nodes: int = 250,
    include_offscreen: bool = False, named_only: bool = False,
) -> dict[str, Any]:
    """Outline of a window's controls (UI Automation): the way to see what can be clicked or filled.

    Select the window by `window` (title substring), `hwnd` or `pid`; with none, the desktop's top
    levels are listed. Each node has depth, control_type, name, automation_id, class_name, rect
    [left, top, right, bottom] and center [x, y] in screen coordinates. Start shallow and raise
    `max_depth`, or use ui_find to go straight to a control. `named_only` hides unnamed containers.
    """
    with _uia_thread() as auto:
        root, win = _root_for(auto, window, hwnd, pid)
        nodes: list[dict[str, Any]] = []
        truncated = False
        scanned = 0
        deadline = time.monotonic() + 20
        for control, depth in auto.WalkControl(root, includeTop=False, maxDepth=max(1, min(max_depth, 30))):
            scanned += 1
            if scanned > _MAX_SCAN or time.monotonic() > deadline:
                truncated = True
                break
            if not include_offscreen and _safe(lambda: control.IsOffscreen, False):
                continue
            if named_only and not (_safe(lambda: control.Name, "") or _safe(lambda: control.AutomationId, "")):
                continue
            nodes.append(_describe(control, auto, depth=depth))
            if len(nodes) >= max(1, min(max_nodes, 2000)):
                truncated = True
                break
        return {"window": win, "count": len(nodes), "truncated": truncated, "nodes": nodes}


@mcp.tool()
def ui_find(
    window: str = "", hwnd: int = 0, pid: int = 0, name: str = "", automation_id: str = "",
    control_type: str = "", class_name: str = "", exact: bool = False, max_depth: int = 12, limit: int = 20,
) -> dict[str, Any]:
    """Find controls by name (substring, or exact with exact=True), automation_id, control_type
    (Button, Edit, CheckBox, MenuItem, ListItem, TabItem, Hyperlink, ...) and class_name.

    Each result has its rect/center, state and the patterns it supports (invoke, value, toggle,
    expand_collapse, selection_item, text...), and the value of text fields. The `index` of a result
    in this list is what the other ui_* tools take to disambiguate when several controls match.
    """
    with _uia_thread() as auto:
        controls, win, truncated = _search(
            auto, window, hwnd, pid, name, exact, automation_id, control_type, class_name,
            max(1, min(max_depth, 40)), max(1, min(limit, 200)), 15,
        )
        return {
            "window": win, "count": len(controls), "truncated": truncated,
            "controls": [{"index": i, **_describe(c, auto, with_patterns=True)} for i, c in enumerate(controls)],
        }


@mcp.tool()
def ui_element_at(x: int, y: int) -> dict[str, Any]:
    """The control under a screen point, its parents up to the window, and its patterns."""
    with _uia_thread() as auto:
        control = auto.ControlFromPoint(int(x), int(y))
        if control is None:
            return {"found": False, "x": int(x), "y": int(y)}
        chain = []
        node, guard = _safe(lambda: control.GetParentControl()), 0
        while node is not None and guard < 12:
            chain.append(_describe(node, auto))
            node, guard = _safe(lambda: node.GetParentControl()), guard + 1
        return {"found": True, "element": _describe(control, auto, with_patterns=True), "parents": chain}


def _click_point(control, auto) -> tuple[int, int]:
    rect = _safe(lambda: control.BoundingRectangle)
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        raise RuntimeError("The control has no on-screen rectangle (it is hidden, collapsed or scrolled out). "
                           "Try ui_do with action=scroll_into_view first.")
    return rect.xcenter(), rect.ycenter()


@mcp.tool()
def ui_click(
    window: str = "", hwnd: int = 0, pid: int = 0, name: str = "", automation_id: str = "",
    control_type: str = "", class_name: str = "", exact: bool = False, index: int = 0,
    mode: str = "auto", button: str = "left", double: bool = False,
) -> dict[str, Any]:
    """Click a control found by name / automation_id / control_type / class_name (see ui_find).

    mode: `auto` uses the control's Invoke action when it has one (no cursor movement, works when
    the window is covered) and a real mouse click at its center otherwise; `invoke` insists on Invoke;
    `mouse` always moves the cursor and clicks. A right button or `double` always uses the mouse.
    """
    mode = mode.lower()
    if mode not in ("auto", "invoke", "mouse"):
        raise ValueError("mode must be auto, invoke or mouse.")
    flags = _button(button)
    with _uia_thread() as auto:
        controls, win, _ = _search(
            auto, window, hwnd, pid, name, exact, automation_id, control_type, class_name, 40, index + 1, 15,
        )
        control = _pick(controls, index, _selector_text(window, name, automation_id, control_type, class_name))
        described = _describe(control, auto)
        use_mouse = mode == "mouse" or button.lower() != "left" or double
        if not use_mouse:
            invoke = _safe(lambda: control.GetPattern(auto.PatternId.InvokePattern))
            if invoke is not None:
                invoke.Invoke()
                return {"clicked": described, "via": "invoke"}
            if mode == "invoke":
                raise RuntimeError("The control does not support the Invoke action; use mode=auto or mouse.")
        x, y = _click_point(control, auto)
        user32.SetCursorPos(x, y)
        time.sleep(0.05)
        for _ in range(2 if double else 1):
            user32.mouse_event(flags[0], 0, 0, 0, 0)
            user32.mouse_event(flags[1], 0, 0, 0, 0)
            time.sleep(0.05)
        return {"clicked": described, "via": "mouse", "at": {"x": x, "y": y}}


@mcp.tool()
def ui_set_text(
    text: str, window: str = "", hwnd: int = 0, pid: int = 0, name: str = "", automation_id: str = "",
    control_type: str = "Edit", class_name: str = "", exact: bool = False, index: int = 0,
    method: str = "auto", clear: bool = True,
) -> dict[str, Any]:
    """Put `text` into an edit field found by name / automation_id (control_type defaults to Edit).

    method: `auto` sets the value directly through the Value pattern (instant, exact) and, when the
    field does not support it, focuses the field and types; `value` insists on the pattern; `type`
    focuses the field and types with the keyboard (clear=True selects the old content first).
    """
    method = method.lower()
    if method not in ("auto", "value", "type"):
        raise ValueError("method must be auto, value or type.")
    with _uia_thread() as auto:
        controls, win, _ = _search(
            auto, window, hwnd, pid, name, exact, automation_id, control_type, class_name, 40, index + 1, 15,
        )
        control = _pick(controls, index, _selector_text(window, name, automation_id, control_type, class_name))
        if method in ("auto", "value"):
            pattern = _safe(lambda: control.GetPattern(auto.PatternId.ValuePattern))
            if pattern is not None and not _safe(lambda: pattern.IsReadOnly, False):
                pattern.SetValue(text)
                return {"set": _describe(control, auto), "via": "value"}
            if method == "value":
                raise RuntimeError("The control has no writable Value pattern; use method=auto or type.")
        control.SetFocus()
        time.sleep(0.05)
        if clear:
            hotkey("ctrl+a")
            hotkey("delete")
        type_text(text)
        return {"set": _describe(control, auto), "via": "keyboard"}


@mcp.tool()
def ui_get_text(
    window: str = "", hwnd: int = 0, pid: int = 0, name: str = "", automation_id: str = "",
    control_type: str = "", class_name: str = "", exact: bool = False, index: int = 0,
) -> dict[str, Any]:
    """Read the text of a control: a field's value, a document's text, or a label's name."""
    with _uia_thread() as auto:
        controls, win, _ = _search(
            auto, window, hwnd, pid, name, exact, automation_id, control_type, class_name, 40, index + 1, 15,
        )
        control = _pick(controls, index, _selector_text(window, name, automation_id, control_type, class_name))
        value = _safe(lambda: control.GetPattern(auto.PatternId.ValuePattern).Value)
        if value is not None:
            return {"text": value, "via": "value"}
        text_pattern = _safe(lambda: control.GetPattern(auto.PatternId.TextPattern))
        if text_pattern is not None:
            return {"text": text_pattern.DocumentRange.GetText(-1), "via": "text"}
        return {"text": _safe(lambda: control.Name, "") or "", "via": "name"}


_UI_ACTIONS = ("toggle", "check", "uncheck", "expand", "collapse", "select", "focus", "scroll_into_view")


@mcp.tool()
def ui_do(
    action: str, window: str = "", hwnd: int = 0, pid: int = 0, name: str = "", automation_id: str = "",
    control_type: str = "", class_name: str = "", exact: bool = False, index: int = 0,
) -> dict[str, Any]:
    """Do a UI Automation action on a control: toggle | check | uncheck (checkboxes, switches) |
    expand | collapse (tree items, combo boxes, menus) | select (list items, tabs, radio buttons) |
    focus | scroll_into_view."""
    action = action.lower()
    if action not in _UI_ACTIONS:
        raise ValueError(f"Unknown action {action!r}; use one of {', '.join(_UI_ACTIONS)}.")
    with _uia_thread() as auto:
        controls, win, _ = _search(
            auto, window, hwnd, pid, name, exact, automation_id, control_type, class_name, 40, index + 1, 15,
        )
        control = _pick(controls, index, _selector_text(window, name, automation_id, control_type, class_name))
        pid_by_action = {
            "toggle": auto.PatternId.TogglePattern, "check": auto.PatternId.TogglePattern,
            "uncheck": auto.PatternId.TogglePattern, "expand": auto.PatternId.ExpandCollapsePattern,
            "collapse": auto.PatternId.ExpandCollapsePattern, "select": auto.PatternId.SelectionItemPattern,
            "scroll_into_view": auto.PatternId.ScrollItemPattern,
        }
        if action == "focus":
            control.SetFocus()
        else:
            pattern = _safe(lambda: control.GetPattern(pid_by_action[action]))
            if pattern is None:
                raise RuntimeError(f"The control does not support {action!r}. Check its patterns with ui_find.")
            if action == "toggle":
                pattern.Toggle()
            elif action in ("check", "uncheck"):
                want_on = action == "check"
                if (pattern.ToggleState == 1) != want_on:  # 1 = On
                    pattern.Toggle()
            elif action == "expand":
                pattern.Expand()
            elif action == "collapse":
                pattern.Collapse()
            elif action == "select":
                pattern.Select()
            else:
                pattern.ScrollIntoView()
        return {"done": action, "control": _describe(control, auto, with_patterns=True)}


@mcp.tool()
def ui_wait(
    window: str = "", hwnd: int = 0, pid: int = 0, name: str = "", automation_id: str = "",
    control_type: str = "", class_name: str = "", exact: bool = False, timeout_s: float = 10, gone: bool = False,
) -> dict[str, Any]:
    """Wait until a control exists (or, with gone=True, no longer exists): a dialog that must
    appear, a progress bar that must go away. Returns the control when found."""
    deadline = time.monotonic() + max(0.0, min(timeout_s, 300))
    while True:
        with _uia_thread() as auto:
            try:
                controls, win, _ = _search(
                    auto, window, hwnd, pid, name, exact, automation_id, control_type, class_name, 40, 1, 5,
                )
            except ValueError:  # the window itself is not there (yet, or any more)
                controls, win = [], None
            if bool(controls) != gone:
                return {"ok": True, "control": _describe(controls[0], auto) if controls else None}
        if time.monotonic() >= deadline:
            return {"ok": False, "timeout": True}
        time.sleep(0.2)


# ---------------------------------------------------------------------------
# Processes and session
# ---------------------------------------------------------------------------


@mcp.tool()
def start_process(
    command: str, args: list[str] | None = None, cwd: str = "", wait: bool = False, timeout_s: float = 60,
) -> dict[str, Any]:
    """Start a program without a shell: `command` is an executable (name on PATH or full path) and
    `args` its arguments, passed verbatim. wait=True waits for it and returns its output and exit code;
    otherwise it returns the new process id at once. (Use open_target for files, folders and URLs.)"""
    argv = [command, *[str(a) for a in (args or [])]]
    workdir = cwd or None
    if wait:
        done = subprocess.run(argv, cwd=workdir, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=max(1, min(timeout_s, 600)))
        return {"exit_code": done.returncode, "stdout": done.stdout.strip(), "stderr": done.stderr.strip()}
    process = subprocess.Popen(
        argv, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    )
    return {"pid": process.pid}


@mcp.tool()
def kill_process(pid: int = 0, name: str = "", force: bool = True, confirm: bool = False) -> dict[str, Any]:
    """End a process by `pid` or by image name (e.g. "notepad.exe", every instance) and its children.
    Refused unless confirm=True. Prefer window_action(close) so the application can save first."""
    if not pid and not name:
        raise ValueError("Give a pid or a name.")
    if not confirm:
        return {"refused": True, "reason": "Ending a process can lose unsaved work. Send it again with confirm=True."}
    argv = ["taskkill", "/T"] + (["/F"] if force else []) + (["/PID", str(int(pid))] if pid else ["/IM", name])
    done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=30)
    return {"exit_code": done.returncode, "output": (done.stdout or done.stderr).strip()}


@mcp.tool()
def lock_workstation() -> dict[str, Any]:
    """Lock the Windows session (the user must sign in again)."""
    return {"locked": bool(user32.LockWorkStation())}


@mcp.tool()
def wait(seconds: float) -> dict[str, float]:
    """Pause for `seconds` (at most 60), e.g. while an application finishes opening."""
    seconds = max(0.0, min(float(seconds), 60.0))
    time.sleep(seconds)
    return {"waited": seconds}

@mcp.tool()
def press_win_key() -> dict[str, Any]:
    """Press the Windows key (opens the Start menu / search)."""
    user32 = ctypes.windll.user32
    user32.keybd_event(0x5B, 0, 0, 0)  # VK_LWIN down
    user32.keybd_event(0x5B, 0, 2, 0)  # VK_LWIN up
    return {"pressed": "WIN"}


if __name__ == "__main__":
    mcp.run()

# mcp_win_client

An MCP server (stdio) that automates the local Windows desktop. Built for
Windows 11. Requires `mcp`, `uiautomation` (UI Automation over COM) and
`Pillow` (screenshots); the Asset Store installs them in a private venv.

## How an agent should use it

1. `list_windows` / `focus_window` to find and raise the application.
2. `ui_tree` (shallow) or `ui_find` to see its controls **by name, id and type**,
   then `ui_click`, `ui_set_text`, `ui_get_text`, `ui_do`. These do not depend on
   pixels, DPI scaling or where the window sits, and `ui_click` / `ui_set_text`
   work through the control's own actions when it has them.
3. `screenshot_image` to look at the result. Fall back to the mouse
   (`click_mouse`, `drag_mouse`, `draw_path`) for what UI Automation cannot see
   (games, canvases, custom-drawn UIs).
4. `ui_wait` / `wait_for_window` instead of fixed sleeps.

## Tools

| Group | Tool | What it does |
| --- | --- | --- |
| Shell | `run_powershell` | Runs a PowerShell command (destructive ones require `confirm=True`) |
| | `start_process` | Starts a program without a shell (optionally waits for its output) |
| | `kill_process` | Ends a process by pid or image name (requires `confirm=True`) |
| | `open_target` | Opens a file, folder or URL with its default program |
| System | `system_info`, `list_processes` | OS, CPU, disks, user; running processes |
| | `get_volume` / `set_volume`, `media_key` | Volume; play/pause, next, previous, mute... |
| | `lock_workstation`, `wait` | Locks the session; pauses |
| Windows | `list_windows`, `get_foreground_window` | Visible windows with class, state and rectangle |
| | `focus_window`, `wait_for_window` | Raises a window (even from the background); waits for one |
| | `window_action` | minimize, maximize, restore, show, hide, close, topmost |
| | `move_window`, `window_rect` | Move/resize; rectangle by title, hwnd or pid |
| | `screen_size`, `list_monitors` | Primary screen; every monitor (virtual coordinates) |
| UI Automation | `ui_tree` | Outline of a window's controls with rectangles |
| | `ui_find` | Controls by name / automation_id / control_type / class_name, with the patterns they support |
| | `ui_element_at` | The control under a point, and its parents |
| | `ui_click` | Invoke (or mouse click, right click, double click) a control |
| | `ui_set_text`, `ui_get_text` | Fill / read an edit field or document |
| | `ui_do` | toggle, check, uncheck, expand, collapse, select, focus, scroll_into_view |
| | `ui_wait` | Wait for a control to appear or go away |
| Keyboard | `type_text` | Types any Unicode text (accents, emoji, `+ ^ % ~ { }`; newline = Enter) |
| | `hotkey` | Key combinations: `ctrl+c`, `alt+f4`, `win+d`, `ctrl+shift+esc` |
| | `key_down` / `key_up`, `press_keys`, `press_win_key` | Held keys; SendKeys syntax; the Windows key |
| Mouse | `mouse_position`, `move_mouse`, `click_mouse`, `double_click_mouse` | Position, movement, clicks |
| | `scroll_mouse`, `scroll_mouse_horizontal` | Vertical / horizontal wheel |
| | `mouse_down` / `mouse_up`, `drag_mouse`, `draw_path` | Held button, drags, strokes, polygons |
| Clipboard | `clipboard_get` / `clipboard_set` | Text clipboard |
| Screen | `screenshot_image` | The screenshot itself (screen, region or window), scaled to `max_width` |
| | `screenshot`, `pixel_color` | PNG file of the screen, region or window; color of a pixel |

## Limits

- A window running as administrator ignores input from a non-elevated server
  (Windows UIPI): run the server elevated to drive it.
- UI Automation sees what an application exposes; browsers expose their page
  content only partly, and games and custom-drawn canvases not at all. Use
  screenshots and the mouse there.
- Only the primary screen is captured by default; pass a region in virtual
  coordinates (see `list_monitors`) for the others.

## Security

The server runs arbitrary commands and controls the machine. Destructive
commands (deleting files, shutting down, killing processes, editing the
registry) are refused unless the call passes `confirm=True`. Use it only with a
trusted MCP client, and do not run it as administrator unless you need to.
OpalaTex registers it with the approval policy "always": every call asks you
first.

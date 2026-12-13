# mcp_win_client

An MCP server (stdio) that controls the local Windows machine. Built for
Windows 11.

## Tools

| Tool | What it does |
| --- | --- |
| `run_powershell` | Runs a PowerShell command (destructive ones require `confirm=True`) |
| `system_info` | OS, CPU, disks, user |
| `list_processes` | Running processes (filter and limit) |
| `list_windows` | Visible windows (title + pid) |
| `focus_window` | Brings a window to the front by title |
| `open_target` | Opens a program, file, folder or URL |
| `get_volume` / `set_volume` | Reads / sets the volume (0-100) |
| `clipboard_get` / `clipboard_set` | Reads / writes the clipboard |
| `type_text` / `press_keys` | Types text / presses keys in the focused window |
| `mouse_position` / `move_mouse` / `click_mouse` | Mouse position, movement and clicks |
| `double_click_mouse` / `scroll_mouse` | Double click; wheel scroll |
| `mouse_down` / `mouse_up` | Holds / releases a button (pair them) |
| `drag_mouse` | Drags from one point to another with a button held |
| `draw_path` | Presses at the first point, glides through the list of points, releases: strokes, polylines, closed shapes |
| `screen_size` / `window_rect` | Screen size; rectangle of a window by title |
| `pixel_color` / `screenshot` | Color of a pixel; PNG of the screen or a region |
| `press_win_key` | Presses the Windows key |

## Security

The server runs arbitrary commands on the machine. Destructive commands
(deleting files, shutting down, killing processes, editing the registry) are
refused unless the call passes `confirm=True`. Use it only with a trusted MCP
client, and do not run it as administrator unless you need to. OpalaTex
registers it with the approval policy "always": every call asks you first.

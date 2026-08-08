"""Multi-monitor window placement.

Leading underscore keeps this out of the registry -- it backs
screen_layout.py.

Two things make this less trivial than it looks:

  * Monitor coordinates live in a single virtual desktop, and they are not
    all positive. On this machine screen 1 starts at x=-1920 and screen 3 at
    y=-818, so anything that assumes the desktop starts at (0, 0) puts
    windows on the wrong display. Always read the real rects.

  * Chrome frequently ignores --window-position. When Chrome is already
    running, a new invocation just hands the URL to the existing process,
    and the geometry flags go nowhere. So the flags are passed as a hint and
    then the window is moved explicitly through SetWindowPos, which works
    regardless of who created it.
"""

import subprocess
import time

import win32api
import win32con
import win32gui
import win32process

import config

_CHROME_CLASSES = ("Chrome_WidgetWin_1",)


def screens() -> list[dict]:
    """Monitors ordered left to right. Index 0 is the leftmost screen."""
    found = []
    for handle, _hdc, _rect in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        work = info["Work"]          # excludes the taskbar
        found.append({
            "device": info.get("Device", ""),
            "primary": bool(info.get("Flags", 0) & 1),
            "x": work[0],
            "y": work[1],
            "w": work[2] - work[0],
            "h": work[3] - work[1],
        })
    found.sort(key=lambda m: m["x"])
    return found


def _browser_windows() -> set[int]:
    """Visible top-level windows belonging to the configured browser."""
    exe = config.APP_PATHS.get(config.BROWSER, "")
    exe_name = str(exe).lower().rsplit("\\", 1)[-1] if exe else "chrome.exe"
    handles = set()

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
            return
        if win32gui.GetClassName(hwnd) not in _CHROME_CLASSES:
            return
        try:
            _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
            handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION,
                                          False, pid)
            try:
                path = win32process.GetModuleFileNameEx(handle, 0)
            finally:
                win32api.CloseHandle(handle)
            if path.lower().endswith(exe_name):
                handles.add(hwnd)
        except Exception:
            pass

    win32gui.EnumWindows(visit, None)
    return handles


def place(hwnd: int, screen: dict, maximize: bool = True) -> None:
    """Move a window onto a screen, then optionally maximize it there.

    Order matters: maximizing first would maximize on whichever screen the
    window currently occupies. Move, then maximize, and Windows expands it
    to fill the display it now sits on.
    """
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32gui.SetWindowPos(
        hwnd, 0, screen["x"], screen["y"], screen["w"], screen["h"],
        win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
    )
    if maximize:
        time.sleep(0.15)
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)


def open_on_screen(url: str, screen: dict) -> bool:
    """Open one URL in a new browser window on one screen.

    Returns False if no new window could be identified, in which case the
    page still opened -- it just landed wherever Chrome felt like putting it.
    """
    before = _browser_windows()

    exe = config.APP_PATHS.get(config.BROWSER)
    command = [
        exe,
        "--new-window",
        # Hints. Honoured on a cold start, ignored when an existing Chrome
        # process handles the request -- hence the explicit move below.
        f"--window-position={screen['x']},{screen['y']}",
        f"--window-size={screen['w']},{screen['h']}",
        url,
    ]
    subprocess.Popen(command, close_fds=True)

    # Poll for the window Chrome just created.
    deadline = time.time() + config.SCREEN_WINDOW_TIMEOUT_S
    while time.time() < deadline:
        new = _browser_windows() - before
        if new:
            place(new.pop(), screen, maximize=config.SCREEN_LAYOUT_MAXIMIZE)
            return True
        time.sleep(0.1)
    return False


def spread(urls: list[str]) -> tuple[int, int, list[str]]:
    """Open each URL on its own screen, left to right.

    Returns (placed, opened, notes).
    """
    displays = screens()
    if not displays:
        raise RuntimeError("no monitors detected")

    notes = []
    if len(urls) > len(displays):
        notes.append(
            f"{len(urls)} pages but only {len(displays)} screens; "
            f"the extra {len(urls) - len(displays)} were skipped"
        )
        urls = urls[: len(displays)]

    placed = 0
    for index, url in enumerate(urls):
        if open_on_screen(url, displays[index]):
            placed += 1
        else:
            notes.append(f"page {index + 1} opened but could not be positioned")
        # Chrome coalesces windows created in quick succession; a beat
        # between launches keeps them as separate, individually placeable
        # windows.
        time.sleep(config.SCREEN_LAUNCH_GAP_S)

    return placed, len(urls), notes

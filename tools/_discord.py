"""Drive the Discord desktop client via keyboard automation.

Leading underscore keeps the registry from treating this as a tool -- it
backs discord_message.py and discord_confirm.py.

Why keyboard automation rather than the API: sending through a bot token
would make messages arrive from a bot account, and sending through the
user's own token is a self-bot, which Discord's ToS prohibits and bans for.
Driving the client sends genuinely as the user with no credential involved.

The deliberate design choice here is that nothing is ever sent in one step.
stage() opens the conversation and types the message but does NOT press
Enter, so the recipient and text are visible on screen before anything is
committed. send() presses Enter only after the user says yes out loud.
Speech recognition mishears names constantly and a sent message cannot be
unsent -- the confirmation is the whole safety model.
"""

import ctypes
import time

import win32clipboard
import win32con
import win32gui
import win32process

import config

user32 = ctypes.windll.user32

VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_BACK = 0x08
VK_A = 0x41
VK_K = 0x4B
VK_V = 0x56
KEYEVENTF_KEYUP = 0x0002

# What was staged and when, so a stale "yes" minutes later cannot fire.
_staged: dict | None = None


# -- keyboard -------------------------------------------------------------

def _key(vk: int, up: bool = False) -> None:
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP if up else 0, 0)


def _tap(vk: int) -> None:
    _key(vk)
    _key(vk, up=True)


def _ctrl(vk: int) -> None:
    """Ctrl + key, releasing in the reverse order Windows expects."""
    _key(VK_CONTROL)
    _key(vk)
    _key(vk, up=True)
    _key(VK_CONTROL, up=True)


# -- clipboard ------------------------------------------------------------

def _get_clipboard() -> str | None:
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        pass
    return None


def _set_clipboard(text: str) -> None:
    # The clipboard is a shared, contended resource -- another app can hold
    # it open. Retry briefly rather than failing the whole command.
    for attempt in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
                return
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.05 * (attempt + 1))
    raise RuntimeError("could not access the clipboard")


def _paste(text: str) -> None:
    """Type text by pasting it.

    Pasting rather than synthesizing per-character keystrokes: keybd_event
    has no clean way to produce arbitrary Unicode, and names and messages
    routinely contain characters outside the US layout.

    This deliberately does NOT restore the clipboard afterwards. Ctrl+V is
    asynchronous -- the keystroke is queued and the target application reads
    the clipboard whenever it gets around to handling it. Restoring straight
    after sending the keystroke is a race, and losing it means the app pastes
    whatever was on the clipboard BEFORE, which in Discord means sending
    someone the last thing you happened to copy. Caller restores once, at the
    end, via restore_clipboard().
    """
    _set_clipboard(text)
    time.sleep(config.DISCORD_UI_DELAY_S)
    _ctrl(VK_V)
    # Give the target time to actually consume the clipboard before anything
    # else touches it.
    time.sleep(config.DISCORD_PASTE_SETTLE_S)


def restore_clipboard(previous: str | None) -> None:
    """Put the user's clipboard back. Best effort -- never raises."""
    if previous is None:
        return
    try:
        _set_clipboard(previous)
    except Exception:
        pass


# -- window ---------------------------------------------------------------

def find_window() -> int:
    """HWND of the main Discord window, or 0.

    Matched by owning process rather than title text, because the title is
    whatever channel is open ("#general | MyServer - Discord") and changes
    constantly.
    """
    found = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
            return
        try:
            _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return
            buf = ctypes.create_unicode_buffer(260)
            size = ctypes.c_ulong(260)
            ctypes.windll.kernel32.QueryFullProcessImageNameW(
                handle, 0, buf, ctypes.byref(size))
            ctypes.windll.kernel32.CloseHandle(handle)
            if buf.value.lower().endswith("discord.exe"):
                found.append(hwnd)
        except Exception:
            pass

    win32gui.EnumWindows(visit, None)
    return found[0] if found else 0


def focus(hwnd: int) -> None:
    """Bring Discord to the foreground.

    SetForegroundWindow refuses when the calling process does not already
    own the foreground window -- a Windows anti-focus-stealing rule. The
    documented workaround is to attach our input queue to the foreground
    thread's for the duration of the call, which makes Windows treat the two
    as one input context.
    """
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)

    foreground = user32.GetForegroundWindow()
    target_thread, _ = win32process.GetWindowThreadProcessId(hwnd)
    current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    foreground_thread, _ = (
        win32process.GetWindowThreadProcessId(foreground) if foreground else (0, 0)
    )

    attached = False
    if foreground_thread and foreground_thread != current_thread:
        attached = bool(user32.AttachThreadInput(current_thread, foreground_thread, True))
    try:
        win32gui.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(current_thread, foreground_thread, False)

    time.sleep(config.DISCORD_UI_DELAY_S * 2)
    if user32.GetForegroundWindow() != hwnd:
        raise RuntimeError("could not bring Discord to the foreground")


# -- staging --------------------------------------------------------------

def stage(recipient: str, message: str) -> None:
    """Open the conversation and type the message WITHOUT sending it."""
    hwnd = find_window()
    if not hwnd:
        raise RuntimeError("Discord is not running")

    # Grab the user's clipboard once, up front, and put it back only after
    # every paste has been consumed -- see _paste() for why restoring
    # in between is a race that pastes the wrong text.
    original_clipboard = _get_clipboard()

    try:
        focus(hwnd)
        pause = config.DISCORD_UI_DELAY_S

        # Escape first: a modal or a half-open switcher left over from
        # earlier would swallow the Ctrl+K.
        _tap(VK_ESCAPE)
        time.sleep(pause)

        _ctrl(VK_K)                      # quick switcher
        time.sleep(pause * 2)
        _paste(recipient)
        time.sleep(config.DISCORD_SEARCH_DELAY_S)   # let results filter
        _tap(VK_RETURN)                  # open the top result
        time.sleep(config.DISCORD_SEARCH_DELAY_S)

        _paste(message)                  # into the message box; NO Enter
    finally:
        restore_clipboard(original_clipboard)

    global _staged
    _staged = {"recipient": recipient, "message": message, "at": time.monotonic()}


def pending() -> dict | None:
    """The staged message, or None if nothing is staged or it went stale."""
    if _staged is None:
        return None
    if time.monotonic() - _staged["at"] > config.DISCORD_STAGE_TIMEOUT_S:
        return None
    return _staged


def send() -> dict:
    """Press Enter on the staged message."""
    item = pending()
    if item is None:
        raise RuntimeError("nothing is staged to send")

    hwnd = find_window()
    if not hwnd:
        raise RuntimeError("Discord is no longer running")
    focus(hwnd)
    _tap(VK_RETURN)

    global _staged
    _staged = None
    return item


def discard() -> dict | None:
    """Clear the staged text out of the message box without sending."""
    item = pending()
    global _staged
    _staged = None
    if item is None:
        return None

    hwnd = find_window()
    if hwnd:
        try:
            focus(hwnd)
            _ctrl(VK_A)              # select all in the message box
            time.sleep(config.DISCORD_UI_DELAY_S)
            _tap(VK_BACK)
        except Exception:
            pass                     # leaving stray text beats raising here
    return item

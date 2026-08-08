"""Launch any application installed on this PC.

Covers everything in the Start Menu -- desktop programs, Microsoft Store
apps, Steam games -- plus Desktop shortcuts, discovered at runtime rather
than hardcoded. See tools/_apps.py for how the index is built.

The tool description deliberately does NOT list the apps. There are 226 of
them on this machine, and inlining that list would add well over a thousand
tokens to every single request, including "what time is it". Instead Claude
passes whatever the user said and the fuzzy matcher resolves it here. A miss
comes back as an error listing near matches, which Claude can act on.
"""

import os
import subprocess

from tools import _apps

SCHEMA = {
    "name": "open_app",
    "description": (
        "Launch any application, game, or Store app installed on this "
        "Windows PC. Pass the name the user said, exactly as they said it - "
        "spelling and capitalisation do not need to be exact and partial "
        "names work. If the app is not found you will get back a list of "
        "close matches; either pick the obvious one or ask the user which "
        "they meant."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "description": "Application name, e.g. 'spotify', 'rocket league'.",
            }
        },
        "required": ["app_name"],
    },
}

_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
    subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def resolve(app_name: str):
    """Confident match for a spoken name, or None. Returns (key, entry).

    Deliberately returns None for a merely plausible match. Speech
    recognition mishears app names constantly, and launching the wrong
    program is a worse outcome than asking which one was meant -- run()
    turns a None into a suggestion list for Claude to put to the user.
    """
    hits = _apps.search(app_name, limit=1)
    if hits and hits[0][2] >= _apps.CONFIDENT:
        return hits[0][0], hits[0][1]
    return None


def _launch(target) -> None:
    """Start one app. `target` is an AppID, a path, or [exe, args...]."""
    # An explicit config.APP_PATHS list entry: run it directly with its args.
    if isinstance(target, list):
        subprocess.Popen(target, creationflags=_DETACHED, close_fds=True)
        return

    # A real file on disk -- an .exe or a .lnk shortcut. os.startfile hands
    # it to the shell, which resolves shortcuts and applies the registered
    # verb, and never leaves the child in our process group.
    if os.path.exists(target):
        os.startfile(target)
        return

    # A URL protocol handler, e.g. steam://rungameid/945360.
    if "://" in target:
        os.startfile(target)
        return

    # Anything else is an AppUserModelID. shell:AppsFolder is the one
    # mechanism that launches Store apps and Win32 shortcut IDs alike;
    # explorer.exe is what resolves that namespace.
    subprocess.Popen(
        ["explorer.exe", f"shell:AppsFolder\\{target}"],
        creationflags=_DETACHED | _NO_WINDOW,
        close_fds=True,
    )


def run(app_name: str) -> str:
    match = resolve(app_name)

    if match is None:
        near = [entry["name"] for _key, entry, _score in _apps.search(app_name, limit=6)]
        if near:
            raise ValueError(
                f"No confident match for {app_name!r}. Did the user mean one "
                f"of these? {', '.join(near)}. Ask them which, or call this "
                f"tool again with the exact name."
            )
        raise ValueError(f"Nothing installed matches {app_name!r}.")

    key, entry = match
    try:
        _launch(entry["target"])
    except OSError as exc:
        raise ValueError(f"{entry['name']} could not be launched: {exc}")

    return f"{entry['name']} launched"


def reindex() -> int:
    """Force a rescan. Call after installing something new."""
    return len(_apps.index(force=True))

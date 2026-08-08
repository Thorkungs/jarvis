"""Index of every launchable application on this PC.

Leading underscore keeps the registry from treating this as a tool -- it is a
helper for open_app.py.

Where the list comes from: Get-StartApps, the same source the Start Menu
itself uses. It returns a Name and an AppID for everything installed,
including Store apps and Steam games, which no amount of scanning
Program Files will find. Desktop shortcuts are folded in on top.

Every entry launches through `explorer.exe shell:AppsFolder\\<AppID>`. That
one mechanism covers all four AppID shapes on this machine:

    68  UWP          Microsoft.WindowsCalculator_8wekyb3d8bbwe!App
    74  Win32        {GUID}\\Blender Foundation\\Blender 2.83\\blender.exe
    20  URL protocol steam://rungameid/945360
    64  other

Indexing shells out to PowerShell, which costs about a second, so the result
is cached on disk and only rebuilt when stale or missing.
"""

import json
import re
import subprocess
import time
from difflib import SequenceMatcher
from pathlib import Path

import config

CACHE_FILE = config.PROJECT_ROOT / ".app_index.json"
CACHE_MAX_AGE_S = 24 * 60 * 60

# Suffixes that add nothing when matching a spoken name.
_NOISE = re.compile(
    r"\s*(\(\d+\s*bit\)|\(x86\)|\(x64\)|64bit|32bit|- shortcut|\.lnk)\s*",
    re.IGNORECASE,
)


def _normalize(name: str) -> str:
    return _NOISE.sub(" ", name).strip().lower()


def _query_start_apps() -> list[dict]:
    """Ask Windows for every app in the Start Menu."""
    result = subprocess.run(
        [
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        # Keep the console window from flashing when launched via pythonw.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    )
    if result.returncode != 0 or not result.stdout.strip():
        return []

    data = json.loads(result.stdout)
    # ConvertTo-Json emits a bare object rather than a list of one.
    return data if isinstance(data, list) else [data]


def _desktop_shortcuts() -> list[dict]:
    """Shortcuts sitting on the Desktop, which the user thinks of as apps."""
    entries = []
    for folder in (Path.home() / "Desktop", Path(r"C:\Users\Public\Desktop")):
        if not folder.is_dir():
            continue
        for link in folder.glob("*.lnk"):
            entries.append({"Name": link.stem, "AppID": str(link)})
    return entries


def build_index() -> dict:
    """Build {normalized name: {name, target}} and write it to the cache."""
    entries: dict[str, dict] = {}

    for source in (_query_start_apps(), _desktop_shortcuts()):
        for item in source:
            name = (item.get("Name") or "").strip()
            app_id = (item.get("AppID") or "").strip()
            if not name or not app_id:
                continue
            key = _normalize(name)
            # First writer wins: Start Menu entries are richer than the
            # Desktop shortcuts that usually duplicate them.
            entries.setdefault(key, {"name": name, "target": app_id})

    # config.APP_PATHS wins over anything discovered, so a hand-tuned entry
    # (Discord's updater indirection) is never clobbered by a scan.
    for key, target in config.APP_PATHS.items():
        entries[_normalize(key)] = {"name": key, "target": target, "explicit": True}

    payload = {"built_at": time.time(), "apps": entries}
    try:
        CACHE_FILE.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass  # a read-only install directory should not break launching
    return entries


def load_index(force: bool = False) -> dict:
    if not force and CACHE_FILE.exists():
        try:
            payload = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if time.time() - payload.get("built_at", 0) < CACHE_MAX_AGE_S:
                return payload["apps"]
        except (OSError, ValueError, KeyError):
            pass
    return build_index()


_INDEX: dict | None = None


def index(force: bool = False) -> dict:
    global _INDEX
    if _INDEX is None or force:
        _INDEX = load_index(force=force)
    return _INDEX


# Two different bars, because suggesting a wrong app is free and launching
# one is not.
#
# SUGGEST_FLOOR decides what shows up in "did you mean" lists. CONFIDENT is
# what it takes to launch something without asking. Measured motivation:
# "photoshoop" scores 0.748 against "Photos", which is plenty good enough to
# offer as a suggestion and nowhere near good enough to act on -- at a single
# 0.72 threshold, a misheard word silently launched an unrelated app.
SUGGEST_FLOOR = 0.72
CONFIDENT = 0.86


def search(query: str, limit: int = 5) -> list[tuple[str, dict, float]]:
    """Rank apps against a spoken name. Returns [(key, entry, score)].

    Scoring is tiered rather than pure fuzzy matching, because fuzzy ratios
    rank badly on short names -- "word" scores higher against "WordPad" than
    against "Word" on raw ratio alone.
    """
    q = _normalize(query)
    if not q:
        return []

    scored = []
    for key, entry in index().items():
        if key == q:
            score = 1.0
        elif entry.get("explicit") and (q in key or key in q):
            score = 0.97          # hand-configured aliases beat discovery
        elif key.startswith(q):
            score = 0.95
        elif re.search(rf"\b{re.escape(q)}\b", key):
            score = 0.90          # whole-word hit inside a longer name
        elif q in key:
            score = 0.80
        elif key in q:
            score = 0.75          # "open steam please" contains "steam"
        else:
            score = SequenceMatcher(None, q, key).ratio()
            if score < SUGGEST_FLOOR:
                continue
        # Prefer the shorter name among equals: "Word" over "WordPad Viewer".
        scored.append((key, entry, score - len(key) * 0.0004))

    scored.sort(key=lambda row: row[2], reverse=True)
    return scored[:limit]

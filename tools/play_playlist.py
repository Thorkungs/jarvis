"""Open a saved playlist, under the Google account it belongs to."""

import config
from tools import _chrome

SCHEMA = {
    "name": "play_playlist",
    "description": (
        "Open one of the user's saved playlists. Use when they ask to play "
        "their playlist by name, e.g. 'play my playlist'.\n"
        "\n"
        "Saved playlists: "
        + (", ".join(repr(name) for name in config.PLAYLISTS) or "none configured")
        + ".\n"
        "\n"
        "This is for SAVED playlists only. To search YouTube for a song, an "
        "artist, or any other video, use play_video instead."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": (
                    "Which saved playlist. Optional when only one exists."
                ),
            }
        },
    },
}


def _resolve(name: str | None) -> tuple[str, dict]:
    entries = {key.lower(): (key, value) for key, value in config.PLAYLISTS.items()}

    if not entries:
        raise ValueError("no playlists are configured")

    # "play my playlist" with exactly one saved is unambiguous.
    if not name:
        if len(entries) == 1:
            return next(iter(entries.values()))
        raise ValueError(
            "which playlist? " + ", ".join(config.PLAYLISTS)
        )

    key = name.strip().lower()
    if key in entries:
        return entries[key]

    for stored, pair in entries.items():
        if stored in key or key in stored:
            return pair

    raise ValueError(
        f"No playlist called {name!r}. Saved: {', '.join(config.PLAYLISTS)}"
    )


def run(name: str | None = None) -> str:
    label, entry = _resolve(name)

    url = entry.get("url") if isinstance(entry, dict) else entry
    if not url:
        raise ValueError(f"playlist {label!r} has no url configured")

    account = entry.get("account") if isinstance(entry, dict) else None
    profile = _chrome.launch(url, account=account)

    if account:
        return f"playing {label} in Chrome as {account} ({profile})"
    return f"playing {label}"

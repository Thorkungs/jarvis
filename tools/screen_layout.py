"""Open a named set of pages, one per monitor."""

import config
from tools import _monitors

SCHEMA = {
    "name": "screen_layout",
    "description": (
        "Open a saved multi-screen layout: a set of web pages, one on each "
        "monitor, left to right. Use when the user names a saved layout, "
        "for example 'activate work mode'.\n"
        "\n"
        "Saved layouts: "
        + (", ".join(f"{name!r} ({len(urls)} pages)"
                     for name, urls in config.SCREEN_PRESETS.items())
           or "none configured")
        + ".\n"
        "\n"
        "You can also pass urls directly to spread arbitrary pages across "
        "the screens without a saved layout."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "preset": {
                "type": "string",
                "description": "Name of a saved layout, e.g. 'work mode'.",
            },
            "urls": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Explicit list of URLs, first on the leftmost screen. "
                    "Use instead of preset, not as well as."
                ),
            },
        },
    },
}


def _entry(preset: str) -> dict:
    """Look up a layout. Returns {"urls": [...], "brief": str | None}.

    A preset may be a plain list of URLs or a dict with an optional brief,
    so both shapes are normalized here rather than at every call site.
    """
    key = preset.strip().lower()
    presets = {name.lower(): value for name, value in config.SCREEN_PRESETS.items()}

    found = presets.get(key)
    if found is None:
        # Tolerate the way it gets said out loud: "activate work mode",
        # "pull up stock news", "the stock news layout".
        for name, value in presets.items():
            if name in key or key in name:
                found = value
                break

    if found is None:
        raise ValueError(
            f"No layout called {preset!r}. Saved layouts: "
            + (", ".join(config.SCREEN_PRESETS) or "none")
        )

    if isinstance(found, dict):
        return {"urls": found.get("urls", []), "brief": found.get("brief")}
    return {"urls": list(found), "brief": None}


def run(preset: str | None = None, urls: list[str] | None = None) -> str:
    if not preset and not urls:
        raise ValueError("give either a preset name or a list of urls")

    brief = None
    if urls:
        targets = list(urls)
    else:
        entry = _entry(preset)
        targets, brief = entry["urls"], entry["brief"]

    if not targets:
        raise ValueError("that layout has no pages in it")

    placed, opened, notes = _monitors.spread(targets)

    label = f"{preset} " if preset else ""
    result = f"{label}opened: {opened} pages across {placed} screens"
    if notes:
        result += " (" + "; ".join(notes) + ")"

    # A layout with a brief wants a spoken follow-up, not a bare
    # confirmation. Returning the instruction as part of the tool result is
    # what makes Claude go and do the research before it says anything.
    if brief:
        result += "\n\n" + brief
    return result

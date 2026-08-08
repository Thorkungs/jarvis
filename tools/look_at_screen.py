"""Let JARVIS see the screen."""

import config
from tools import _capture

SCHEMA = {
    "name": "look_at_screen",
    "description": (
        "Take a screenshot and look at it. Use whenever answering needs you "
        "to SEE what is on screen - reading an error, identifying what is "
        "open, checking whether something finished, reading text the user "
        "cannot be bothered to type out.\n"
        "\n"
        "Screens are named left to right: "
        + ", ".join(f"'{label}'" for label in _capture.screen_labels())
        + ". Omit `which` for the primary screen, or pass 'all' to see every "
        "screen at once - only do that when the user clearly means all of "
        "them, since each screenshot costs time and tokens.\n"
        "\n"
        "Describe only what actually matters for the question asked. You are "
        "speaking aloud, so do not narrate the whole desktop."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "which": {
                "type": "string",
                "description": (
                    "Which screen: a name like 'left' or 'middle', "
                    "'primary', 'screen 2', or 'all'."
                ),
            }
        },
    },
}


def run(which: str | None = None) -> list[dict]:
    """Returns content blocks, not a string -- the image IS the result.

    The registry allows a tool to return a list of Anthropic content blocks
    instead of text, which is what makes it possible to hand Claude an image.
    """
    indices = _capture.resolve(which)
    labels = _capture.screen_labels()

    blocks: list[dict] = []
    for index in indices:
        data, width, height = _capture.capture(index)
        label = labels[index] if index < len(labels) else str(index + 1)
        blocks.append({
            "type": "text",
            "text": f"Screenshot of the {label} screen ({width}x{height}):",
        })
        blocks.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": data,
            },
        })

    return blocks


def enabled() -> bool:
    return config.SCREENSHOT_ENABLED

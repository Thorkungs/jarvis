"""Drop something from the long-term profile, on request."""

from brain import memory

SCHEMA = {
    "name": "forget",
    "description": (
        "Remove something from what you know about the user. Use when they "
        "say forget that, that's wrong, that's not true any more, or ask "
        "you to stop remembering something.\n"
        "\n"
        "Also use it to correct yourself: forget the wrong fact first, then "
        "call remember with the corrected one."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "description": {
                "type": "string",
                "description": (
                    "What to forget, in the user's words or close to the "
                    "stored wording, e.g. 'that I like early mornings'."
                ),
            }
        },
        "required": ["description"],
    },
}


def run(description: str) -> str:
    removed = memory.profile.forget(description)
    if not removed:
        return (
            f"nothing matching {description!r} was stored. Currently known: "
            + "; ".join(f["text"] for f in memory.profile.facts[:10])
        )
    return f"forgot: {'; '.join(removed)}"

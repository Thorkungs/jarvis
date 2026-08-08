"""Append a timestamped note to a local markdown file."""

from datetime import datetime

import config

SCHEMA = {
    "name": "take_note",
    "description": (
        "Append a note to the user's local notes file with a timestamp. Use "
        "when asked to note, remember, jot down or write something down."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "description": "The note text, cleaned up into a full sentence.",
            }
        },
        "required": ["text"],
    },
}


def run(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValueError("nothing to write down")

    path = config.NOTES_FILE
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Write the heading only when creating the file, so repeated notes append
    # cleanly rather than restacking headers.
    new_file = not path.exists()
    with path.open("a", encoding="utf-8") as handle:
        if new_file:
            handle.write("# Notes\n\n")
        handle.write(f"- **{stamp}** {text}\n")

    return f"noted in {path.name}"

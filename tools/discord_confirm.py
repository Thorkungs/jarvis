"""Send or discard the Discord message staged by discord_message."""

import config
from tools import _discord

SCHEMA = {
    "name": "discord_confirm",
    "description": (
        "Send or discard the Discord message that discord_message staged. "
        "Call with send=true ONLY after the user has explicitly confirmed - "
        "a clear yes, send it, go ahead. Call with send=false if they say "
        "no, cancel, or want to change it. If they want different wording, "
        "discard first and then stage the new version."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "send": {
                "type": "boolean",
                "description": "true to send, false to discard unsent.",
            }
        },
        "required": ["send"],
    },
}


def run(send: bool) -> str:
    if send:
        item = _discord.send()
        return f"sent to {item['recipient']}"

    item = _discord.discard()
    if item is None:
        return "nothing was staged"
    return f"discarded the message to {item['recipient']} without sending"


def enabled() -> bool:
    return config.DISCORD_ENABLED

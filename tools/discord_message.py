"""Compose a Discord message. Does NOT send it -- staging only."""

import config
from tools import _discord

SCHEMA = {
    "name": "discord_message",
    "description": (
        "Compose a Discord direct message to someone. This STAGES the "
        "message in Discord on screen but does NOT send it.\n"
        "\n"
        "Call this immediately, without writing any text first. Say nothing "
        "until it returns - anything you write beforehand gets spoken aloud "
        "and then repeated when you confirm, so the user hears it twice.\n"
        "\n"
        "Once it returns, read the recipient and the exact message back to "
        "the user, ask them to confirm, then call discord_confirm. Never "
        "describe the message as sent until discord_confirm has sent it.\n"
        "\n"
        "Clean the message up into what the user clearly meant to write - "
        "correct obvious speech-to-text errors, add punctuation - but never "
        "add content they did not say."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "recipient": {
                "type": "string",
                "description": (
                    "The person's Discord name as the user said it. This is "
                    "typed into Discord's quick switcher, which matches on "
                    "username, display name or nickname."
                ),
            },
            "message": {
                "type": "string",
                "description": "The message text to send.",
            },
        },
        "required": ["recipient", "message"],
    },
}


def run(recipient: str, message: str) -> str:
    recipient = recipient.strip()
    message = message.strip()

    if not recipient:
        raise ValueError("no recipient given")
    if not message:
        raise ValueError("no message text given")

    _discord.stage(recipient, message)

    # The wording matters: Claude must not report this as sent. Whoever
    # Discord's quick switcher actually landed on is now visible on screen,
    # which is the user's chance to catch a misheard name.
    return (
        f"STAGED but NOT SENT. Discord is showing a conversation matched "
        f"from {recipient!r}, with this text typed and waiting: {message!r}. "
        f"Read the recipient and message back to the user, ask them to "
        f"confirm, then call discord_confirm."
    )


def enabled() -> bool:
    return config.DISCORD_ENABLED

"""Control the TVs: open apps, play videos, work the remote."""

import config
from tools import _roku
from tools.play_video import top_video_id

# Spoken action -> Roku keypress name.
KEYS = {
    "pause": "Play",        # Roku's Play key toggles play/pause
    "play": "Play",
    "stop": "Home",
    "home": "Home",
    "back": "Back",
    "volume_up": "VolumeUp",
    "volume_down": "VolumeDown",
    "mute": "VolumeMute",
    "forward": "Fwd",
    "rewind": "Rev",
    "power_off": "PowerOff",
}

SCHEMA = {
    "name": "tv",
    "description": (
        "Control a TV on the network. Opens apps, plays videos on the TV "
        "itself, and works as a remote.\n"
        "\n"
        "Use for 'play YouTube on my TV', 'put lofi hip hop on the bedroom "
        "TV', 'pause the TV', 'turn the TV volume up'.\n"
        "\n"
        "This plays ON the television, which is different from audio_output "
        "(which redirects THIS PC's sound) and from play_video (which opens "
        "a video in the browser on this PC)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["play", "open_app", "pause", "resume", "stop", "home",
                         "back", "volume_up", "volume_down", "mute",
                         "forward", "rewind", "power_off", "status"],
                "description": (
                    "'play' searches YouTube and plays the top result on the "
                    "TV. 'open_app' just opens an app. The rest are remote "
                    "buttons."
                ),
            },
            "query": {
                "type": "string",
                "description": "For 'play': what to search YouTube for.",
            },
            "app": {
                "type": "string",
                "description": (
                    "For 'open_app': YouTube, Netflix, Spotify, and so on."
                ),
            },
            "device": {
                "type": "string",
                "description": (
                    "Which TV, by room - e.g. 'family room', 'bedroom'. "
                    "Omit for the default."
                ),
            },
        },
        "required": ["action"],
    },
}


def run(action: str, query: str | None = None, app: str | None = None,
        device: str | None = None) -> str:
    target = _roku.resolve(device)
    where = target["label"]

    if action == "status":
        return (f"the {where} TV is {target['power']}, currently showing "
                f"{_roku.active_app(target)}")

    if action == "play":
        if not query:
            raise ValueError("nothing given to play")
        # Reuse the resolver play_video already uses for the browser, so the
        # same phrase lands on the same video whether it plays here or there.
        video_id = top_video_id(query)
        _roku.launch(target, "youtube", content_id=video_id)
        if video_id:
            return f"playing {query!r} on the {where} TV"
        return (f"opened YouTube on the {where} TV, but could not resolve a "
                f"specific video for {query!r}")

    if action == "open_app":
        if not app:
            raise ValueError("no app given")
        _roku.launch(target, app)
        return f"opened {app} on the {where} TV"

    if action in ("pause", "resume"):
        _roku.keypress(target, "Play")
        return f"toggled play/pause on the {where} TV"

    key = KEYS.get(action)
    if key is None:
        raise ValueError(f"unknown action {action!r}")

    _roku.keypress(target, key)
    return f"{action.replace('_', ' ')} on the {where} TV"

"""Send sound to a different speaker, TV, or headset."""

import config
from tools import _audio_out

SCHEMA = {
    "name": "audio_output",
    "description": (
        "Switch where ALL sound on this PC comes out - the TV, a headset, a "
        "Bluetooth speaker, a monitor. Use for 'play this on the TV', "
        "'switch to my headset', 'put the sound back on my speakers'.\n"
        "\n"
        "This changes the Windows default output, so Spotify, YouTube, games "
        "and JARVIS all follow it. Known names: "
        + ", ".join(f"'{a}'" for a in config.AUDIO_ALIASES)
        + ". Call with no device to report where sound is currently going.\n"
        "\n"
        "This does NOT start anything playing. To switch output AND play "
        "something, call this first and then play_playlist or play_video."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "device": {
                "type": "string",
                "description": (
                    "Where to send sound, e.g. 'tv', 'headset', 'speaker'. "
                    "Omit to just report the current output."
                ),
            }
        },
    },
}


def run(device: str | None = None) -> str:
    if not device:
        available = _audio_out.devices()
        now = next((d["name"] for d in available if d["default"]), "unknown")
        others = [d["name"] for d in available if not d["default"]]
        return (f"sound is currently going to {now}. "
                f"Also available: {'; '.join(others) or 'nothing else'}")

    target = _audio_out.resolve(device)
    if target["default"]:
        return f"sound is already going to {target['name']}"

    _audio_out.set_default(target["id"])

    # Confirm rather than assume. IPolicyConfig is undocumented, and a
    # silent no-op would otherwise be reported as success.
    if _audio_out.current() != target["name"]:
        raise ValueError(f"Windows did not switch to {target['name']}")

    return f"sound now going to {target['name']}"

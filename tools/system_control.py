"""Volume, lock and sleep.

Volume works by synthesizing the media-key presses the keyboard would send.
That is the only approach here that needs no extra package: the proper route
is the IAudioEndpointVolume COM interface, which means pycaw or hand-rolled
comtypes bindings. Media keys are handled by the shell and adjust the system
mixer exactly as the physical keys do.
"""

import ctypes
import subprocess

SCHEMA = {
    "name": "system_control",
    "description": (
        "Control the PC itself: play, pause or skip whatever is playing, "
        "adjust or mute the volume, lock the screen, or put the machine to "
        "sleep.\n"
        "\n"
        "The media actions drive whatever app currently owns playback - "
        "Spotify, YouTube in Chrome, VLC - so use them for 'pause', "
        "'resume', 'skip this', 'next song', 'go back a track'. Use "
        "play_video or play_playlist instead when the user wants to START "
        "something specific that is not already playing."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "play_pause", "next_track", "previous_track", "stop_media",
                    "volume_up", "volume_down", "mute", "lock", "sleep",
                ],
                "description": "What to do.",
            },
            "value": {
                "type": "integer",
                "description": (
                    "For volume_up and volume_down only: how many steps to "
                    "move. Each step is about two percent. Defaults to 5."
                ),
            },
        },
        "required": ["action"],
    },
}

# Windows virtual-key codes for the media keys.
#
# These are the same keys a keyboard with media buttons sends. Windows
# routes them to whichever application currently holds the system media
# session, which is why one action works across Spotify, Chrome and VLC
# without knowing or caring which is playing.
VK_MEDIA_NEXT = 0xB0
VK_MEDIA_PREV = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
KEYEVENTF_KEYUP = 0x0002

_MAX_STEPS = 25  # ~50% of the range in one command


def _tap(vk: int, times: int = 1) -> None:
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def run(action: str, value: int | None = None) -> str:
    steps = max(1, min(int(value or 5), _MAX_STEPS))

    if action == "play_pause":
        _tap(VK_MEDIA_PLAY_PAUSE)
        # One key toggles both ways, so there is no way to report which it
        # did without querying the media session. Keep the wording neutral
        # rather than claiming "paused" and being wrong half the time.
        return "play/pause toggled"

    if action == "next_track":
        _tap(VK_MEDIA_NEXT)
        return "skipped to the next track"

    if action == "previous_track":
        # Exactly one tap, matching the physical media key.
        #
        # Players disagree about what "previous" means: some go straight to
        # the previous track, others restart the current one and only go
        # back on a second press. Double-tapping would make the second group
        # behave as expected but would skip back TWO tracks in the first,
        # which is the worse failure. One tap is at least predictable and
        # matches what the keyboard button does.
        _tap(VK_MEDIA_PREV)
        return "pressed previous track"

    if action == "stop_media":
        _tap(VK_MEDIA_STOP)
        return "playback stopped"

    if action == "volume_up":
        _tap(VK_VOLUME_UP, steps)
        return f"volume raised {steps} steps"

    if action == "volume_down":
        _tap(VK_VOLUME_DOWN, steps)
        return f"volume lowered {steps} steps"

    if action == "mute":
        _tap(VK_VOLUME_MUTE)
        return "volume muted (toggled)"

    if action == "lock":
        ctypes.windll.user32.LockWorkStation()
        return "workstation locked"

    if action == "sleep":
        # SetSuspendState(Hibernate=0, Force=1, WakeupEventsDisabled=0).
        # Note Windows will hibernate instead of sleeping if hibernation is
        # enabled on the machine; that is a system setting, not a bug here.
        subprocess.run(
            ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=False
        )
        return "sleeping"

    raise ValueError(f"unknown action {action!r}")

"""Background timers that announce themselves out loud.

The timer fires on its own thread and must reach the speaker, which the tool
has no reference to. jarvis.py calls set_announcer() at startup to inject one.
Without it the timer still fires and prints, it just cannot speak -- which
keeps --text mode working with no audio stack at all.
"""

import threading

import config

SCHEMA = {
    "name": "set_timer",
    "description": (
        "Set a countdown timer that announces itself out loud when it "
        "finishes. Convert whatever the user said into seconds."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "seconds": {
                "type": "integer",
                "description": "Duration in seconds.",
            },
            "label": {
                "type": "string",
                "description": (
                    "Optional short name, e.g. 'pasta'. Used in the "
                    "announcement: 'Your pasta timer has finished, sir.'"
                ),
            },
        },
        "required": ["seconds"],
    },
}

_announce = None
_active: list[threading.Timer] = []


def set_announcer(fn) -> None:
    """Inject the callable used to speak the announcement."""
    global _announce
    _announce = fn


def _fire(label: str | None, timer: threading.Timer) -> None:
    message = (
        f"Your {label} timer has finished, sir."
        if label
        else "Your timer has finished, sir."
    )
    print(f"\n[timer] {message}")
    if _announce is not None:
        try:
            _announce(message)
        except Exception as exc:
            print(f"[timer] could not announce: {exc}")
    if timer in _active:
        _active.remove(timer)


def _spoken_duration(seconds: int) -> str:
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" + ("s" if hours != 1 else ""))
    if minutes:
        parts.append(f"{minutes} minute" + ("s" if minutes != 1 else ""))
    if secs and not hours:
        parts.append(f"{secs} second" + ("s" if secs != 1 else ""))
    return " and ".join(parts) or "0 seconds"


def run(seconds: int, label: str | None = None) -> str:
    seconds = int(seconds)
    if seconds <= 0:
        raise ValueError("timer duration must be positive")
    if seconds > config.MAX_TIMER_SECONDS:
        raise ValueError(
            f"that is longer than the {config.MAX_TIMER_SECONDS // 3600} hour maximum"
        )

    # daemon=True so a pending timer never blocks the process from exiting.
    timer = threading.Timer(seconds, lambda: _fire(label, timer))
    timer.daemon = True
    _active.append(timer)
    timer.start()

    return f"timer set for {_spoken_duration(seconds)}" + (
        f" ({label})" if label else ""
    )

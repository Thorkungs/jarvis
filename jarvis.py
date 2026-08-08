"""JARVIS -- entry point and state machine loop.

Phase 1: wake word detection plus the --text dev mode. LISTENING, THINKING and
SPEAKING are stubs that land in later phases.

    python jarvis.py --wake-test        # print WAKE + score, nothing else
    python jarvis.py --text             # type commands, no mic, no TTS
    python jarvis.py --say "open chrome"
    python jarvis.py --list-devices
"""

import argparse
import sys
from enum import Enum, auto

import config


class State(Enum):
    IDLE = auto()       # waiting for the wake word
    LISTENING = auto()  # recording until VAD says the user stopped
    THINKING = auto()   # Claude call + tool loop
    SPEAKING = auto()   # streaming TTS
    FOLLOW_UP = auto()  # listening for a reply with no wake word needed


RESET_PHRASES = {"reset", "reset.", "start over", "forget everything"}


def print_emit(kind: str, payload) -> None:
    """Default event sink: write to the terminal.

    The UI swaps in its own sink that pushes onto a queue instead. Every
    stage reports through emit() so the engine has no idea whether it is
    driving a console or a window.
    """
    if kind == "state":
        return
    elif kind == "level":
        return
    elif kind == "you":
        print(f"  you said: {payload}")
    elif kind == "jarvis":
        print(f"  jarvis: {payload}\n")
    elif kind == "error":
        print(f"  [error] {payload}")
    elif kind == "alert":
        print(f"  ** {payload}")
    elif kind == "tool":
        print(f"  -> {payload}")
    elif kind == "tool_result":
        print(f"     {payload}")
    else:
        print(f"  {payload}")


def handle(agent, text: str, speaker=None, emit=print_emit) -> str:
    """Turn one user utterance into one spoken reply.

    THINKING and SPEAKING overlap on purpose: each sentence is handed to the
    speaker the instant it completes, so TTS starts talking while Claude is
    still generating the rest.

    speaker=None means print instead of speak (--text and --say modes).
    """
    if text.strip().lower() in RESET_PHRASES:
        agent.reset()
        reply = "Memory cleared, sir."
        if speaker:
            speaker.say(reply)
        return reply

    on_sentence = speaker.say if speaker else None
    reply = agent.respond(text, on_sentence=on_sentence, emit=emit)

    if agent.first_token_ms is not None:
        emit("info", f"[first token {agent.first_token_ms:.0f}ms]")
    return reply


def run_text_mode() -> None:
    """Type commands instead of speaking them. No microphone, no TTS."""
    from brain.agent import Agent

    agent = Agent()
    print("JARVIS text mode. 'reset' clears memory, Ctrl-C or 'quit' exits.\n")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        if text.lower() in {"quit", "exit"}:
            return
        try:
            print(f"jarvis> {handle(agent, text)}\n")
        except Exception as exc:
            # Never crash. Any stage failure gets reported and we loop.
            print(f"jarvis> Something went wrong, sir. ({exc})\n")


def run_say(text: str) -> None:
    """Run a single command and exit."""
    from brain.agent import Agent

    try:
        print(handle(Agent(), text))
    except Exception as exc:
        print(f"Something went wrong, sir. ({exc})")
        sys.exit(1)


def run_wake_test() -> None:
    """Print the wake score continuously and WAKE on each detection.

    This is the phase 1 acceptance test: say "hey Jarvis" and confirm it
    fires, then talk normally for a while and confirm it stays quiet. Tune
    WAKE_THRESHOLD and WAKE_VAD_THRESHOLD in config.py from what you see.
    """
    from audio.wake import WakeWordDetector

    print(
        f"Listening for {config.WAKE_MODEL!r}  "
        f"threshold={config.WAKE_THRESHOLD}  vad={config.WAKE_VAD_THRESHOLD}\n"
        "Say 'Jarvis'. Ctrl-C to stop.\n"
    )
    with WakeWordDetector() as detector:
        while True:
            try:
                detector.wait_for_wake(verbose=True)
            except KeyboardInterrupt:
                print("\nstopped")
                return
            except Exception as exc:
                print(f"[wake] error: {exc} -- returning to IDLE")


def capture_utterance(stream, emit=print_emit, on_level=None,
                      start_timeout=None, interrupt=None) -> str:
    """Record one utterance and transcribe it. Returns "" if nothing usable.

    Shared by the wake-word loop, --no-wake push-to-talk and the UI so all
    three paths behave identically.
    """
    import time

    from audio.listen import record_until_silence
    from brain.transcribe import transcribe

    audio = record_until_silence(
        stream, on_level=on_level, start_timeout=start_timeout,
        interrupt=interrupt,
    )
    if audio is None:
        return ""

    seconds = audio.size / config.SAMPLE_RATE
    t0 = time.monotonic()
    text = transcribe(audio)
    elapsed_ms = (time.monotonic() - t0) * 1000

    emit("info", f"[{seconds:.1f}s audio, transcribed in {elapsed_ms:.0f}ms]")
    if not text:
        emit("info", "(empty transcript)")
    return text


def run_voice_loop(emit=print_emit, on_level=None, should_stop=None,
                   text_queue=None) -> None:
    """The real state machine: wake -> record -> Claude -> speak -> repeat.

    emit(kind, payload) reports every transition and result. kinds are
    "state", "you", "jarvis", "info", "error", "level". The terminal sink
    prints; the UI sink pushes onto a queue for the Tk thread to drain.

    should_stop() is polled between stages so the UI can close the window
    without killing the process mid-utterance.

    text_queue is an optional queue of typed messages from the UI. Typed
    input skips the wake word and the microphone entirely but is otherwise
    an ordinary turn: same agent, same conversation history, same tools,
    same spoken reply. Because the loop spends most of its life blocked on
    a microphone read, the queue is also polled from inside those reads --
    see the interrupt argument to wait_for_wake and record_until_silence.
    """
    # Phone access shares the typed-input queue, so a command from the phone
    # is indistinguishable from one typed into the desktop box. Created here
    # if the caller did not supply one, so terminal mode gets it too.
    if text_queue is None:
        import queue as _queue

        text_queue = _queue.Queue()

    bridge = None
    if config.WEB_ENABLED:
        try:
            from web import WebBridge

            bridge = WebBridge(text_queue)
            url = bridge.start()
            if url:
                emit("info", f"Phone: {url}")
        except Exception as exc:
            emit("info", f"phone access unavailable: {exc}")

    if bridge is not None:
        # Mirror every event to the phone transcript. Wrapping rather than
        # replacing keeps the terminal and the desktop UI working unchanged.
        _emit = emit

        def emit(kind, payload, _inner=_emit, _b=bridge):
            _b.record(kind, payload)
            _inner(kind, payload)

    def typed_waiting() -> bool:
        return text_queue is not None and not text_queue.empty()

    def take_typed() -> str | None:
        if text_queue is None:
            return None
        try:
            return text_queue.get_nowait()
        except Exception:
            return None
    from audio.speak import Speaker
    from audio.wake import WakeWordDetector
    from brain.agent import Agent
    from brain.transcribe import warm_up

    emit("info", "Loading Whisper...")
    warm_up()
    agent = Agent()
    speaker = Speaker()
    speaker.start()

    # Timers fire on their own thread and need a way to speak. Injecting the
    # speaker here keeps tools/set_timer.py free of any audio dependency, so
    # it still works in --text mode with no audio stack at all.
    from tools import set_timer

    set_timer.set_announcer(speaker.say)

    state = State.IDLE
    text = ""

    # Proactive download announcements. can_speak closes over `state`, so it
    # reads the live value: nothing is spoken while the mic is open, or the
    # announcement would be recorded and transcribed as if you had said it.
    from watcher import DownloadWatcher

    watcher = DownloadWatcher(
        announce=speaker.say,
        emit=emit,
        can_speak=lambda: state not in (State.LISTENING, State.FOLLOW_UP),
    )
    watcher.start()

    emit("info", "JARVIS online, sir. Say 'Jarvis'.")

    try:
        with WakeWordDetector() as detector:
            while True:
                if should_stop is not None and should_stop():
                    return
                try:
                    if state is State.IDLE:
                        emit("state", "IDLE")
                        woke = detector.wait_for_wake(interrupt=typed_waiting)
                        if woke is None:
                            # Interrupted by something typed rather than said.
                            typed = take_typed()
                            if typed:
                                emit("you", typed)
                                text = typed
                                state = State.THINKING
                        else:
                            state = State.LISTENING

                    elif state is State.LISTENING:
                        emit("state", "LISTENING")
                        text = capture_utterance(
                            detector.stream, emit=emit, on_level=on_level,
                            interrupt=typed_waiting,
                        )
                        if not text and typed_waiting():
                            text = take_typed() or ""
                        state = State.THINKING if text else State.IDLE
                        if text:
                            emit("you", text)

                    elif state is State.THINKING:
                        emit("state", "THINKING")
                        # handle() speaks each sentence as it completes, so
                        # SPEAKING overlaps THINKING rather than following it.
                        reply = handle(agent, text, speaker, emit=emit)
                        emit("jarvis", reply)
                        state = State.SPEAKING

                    elif state is State.SPEAKING:
                        emit("state", "SPEAKING")
                        # Do not re-open the mic until the speaker is quiet,
                        # or JARVIS records and transcribes his own voice.
                        speaker.wait()
                        state = (
                            State.FOLLOW_UP
                            if config.FOLLOW_UP_ENABLED
                            else State.IDLE
                        )

                    elif state is State.FOLLOW_UP:
                        # Continued conversation: keep the mic open briefly
                        # so a reply needs no wake word. The window restarts
                        # after every answer, so only the first turn of a
                        # conversation ever needs "Jarvis".
                        emit("state", "FOLLOW_UP")
                        text = capture_utterance(
                            detector.stream,
                            emit=emit,
                            on_level=on_level,
                            start_timeout=config.FOLLOW_UP_WINDOW_S,
                            interrupt=typed_waiting,
                        )
                        if not text and typed_waiting():
                            text = take_typed() or ""
                        if text:
                            emit("you", text)
                            state = State.THINKING
                        else:
                            state = State.IDLE

                except KeyboardInterrupt:
                    emit("info", "shutting down")
                    return
                except Exception as exc:
                    # Any exception in any stage: report it, speak a short
                    # apology, return to IDLE. This runs all day and must
                    # not die.
                    emit("error", f"{state.name}: {exc}")
                    speaker.say("Something went wrong, sir.")
                    state = State.IDLE
    finally:
        if bridge is not None:
            bridge.stop()
        watcher.stop()
        speaker.shutdown()


def run_no_wake() -> None:
    """Push-to-talk: press space to record, no wake word needed."""
    import msvcrt

    from audio.listen import open_stream
    from audio.speak import Speaker
    from brain.agent import Agent
    from brain.transcribe import warm_up

    print("Loading Whisper...")
    warm_up()
    agent = Agent()
    speaker = Speaker()
    speaker.start()

    # Timers fire on their own thread and need a way to speak. Injecting the
    # speaker here keeps tools/set_timer.py free of any audio dependency, so
    # it still works in --text mode with no audio stack at all.
    from tools import set_timer

    set_timer.set_announcer(speaker.say)
    print("Push-to-talk. Press SPACE to speak, Q to quit.\n")

    stream = open_stream()
    try:
        while True:
            key = msvcrt.getch()
            if key in (b"q", b"Q", b"\x03"):  # q or Ctrl-C
                return
            if key != b" ":
                continue
            try:
                text = capture_utterance(stream)
                if not text:
                    continue
                print(f"  you said: {text}")
                print(f"  jarvis: {handle(agent, text, speaker)}")
                speaker.wait()
                print()
            except Exception as exc:
                print(f"[LISTENING] error: {exc}")
    finally:
        stream.stop()
        stream.close()
        speaker.shutdown()


def ensure_setup() -> bool:
    """Run the first-run wizard if no API key has been configured yet.

    Without this the first thing a new user sees is a stack trace about a
    missing key, which tells them nothing about what to do next.
    """
    import setup

    if setup.is_complete():
        return True
    print("No configuration found -- starting setup.\n")
    return setup.run()


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis")
    parser.add_argument("--text", action="store_true",
                        help="type commands instead of speaking; no mic, no TTS")
    parser.add_argument("--say", metavar="COMMAND",
                        help="run one command and exit")
    parser.add_argument("--no-wake", action="store_true",
                        help="skip wake word, push-to-talk on spacebar (phase 2)")
    parser.add_argument("--wake-test", action="store_true",
                        help="print wake scores and WAKE detections, nothing else")
    parser.add_argument("--list-devices", action="store_true",
                        help="list input devices, then exit")
    parser.add_argument("--list-voices", action="store_true",
                        help="list installed TTS voices, then exit")
    parser.add_argument("--list-audio", action="store_true",
                        help="list playback devices and where sound goes")
    parser.add_argument("--reindex", action="store_true",
                        help="rescan installed apps, then exit")
    parser.add_argument("--list-apps", metavar="QUERY", nargs="?", const="",
                        help="show indexed apps, optionally filtered")
    parser.add_argument("--calibrate", action="store_true",
                        help="measure the wake threshold on your own voice")
    parser.add_argument("--memory", action="store_true",
                        help="print everything JARVIS knows about you, then exit")
    parser.add_argument("--forget-all", action="store_true",
                        help="erase the long-term profile, then exit")
    parser.add_argument("--setup", action="store_true",
                        help="re-run the setup wizard")
    parser.add_argument("--list-accounts", action="store_true",
                        help="list Chrome profiles and their Google accounts")
    args = parser.parse_args()

    if args.setup:
        import setup
        sys.exit(0 if setup.run() else 1)
    if args.list_accounts:
        from tools import _chrome
        for email, directory in sorted(_chrome.profiles().items()):
            print(f"  {email:<36} {directory}")
        return
    # Anything that actually talks to Claude needs a key first.
    if not (args.list_devices or args.list_voices or args.list_audio
            or args.list_apps is not None or args.reindex):
        if not ensure_setup():
            sys.exit(1)

    if args.list_devices:
        from audio.wake import list_input_devices
        list_input_devices()
    elif args.list_voices:
        from audio.speak import list_voices
        list_voices()
    elif args.list_audio:
        from tools import _audio_out
        print("playback devices:\n")
        for device in _audio_out.devices():
            mark = "  <- sound goes here now" if device["default"] else ""
            print(f"  {device['name']}{mark}")
        print("\nspoken names (AUDIO_ALIASES in config.py):")
        for alias, needle in config.AUDIO_ALIASES.items():
            print(f"  {alias:<12} -> matches {needle!r}")
        print(f"\nJARVIS's own voice: "
              f"{config.TTS_OUTPUT_DEVICE or 'follows the system default'}")
    elif args.calibrate:
        import calibrate
        try:
            calibrate.run()
        except KeyboardInterrupt:
            print("\ncancelled")
    elif args.memory:
        from datetime import datetime

        from brain.memory import CATEGORIES, profile
        print(f"profile: {config.PROFILE_FILE}")
        print(f"{profile.summary()}   learning={'on' if config.MEMORY_ENABLED else 'off'}\n")
        for category in CATEGORIES:
            items = [f for f in profile.facts if f["category"] == category]
            if not items:
                continue
            print(f"{category.upper()}")
            for fact in items:
                when = datetime.fromtimestamp(fact["created"]).strftime("%Y-%m-%d")
                mark = "*" if fact.get("source") == "explicit" else " "
                print(f"  {mark} {fact['text']}   ({when}, seen {fact.get('hits', 1)}x)")
            print()
        if profile.facts:
            print("* = you told him explicitly; the rest he inferred")
            print("\nEverything above is sent to Anthropic on every request.")
            print("Edit the JSON directly, or run --forget-all to wipe it.")
    elif args.forget_all:
        from brain.memory import profile
        print(f"erased {profile.clear()} facts from {config.PROFILE_FILE}")
    elif args.reindex:
        from tools.open_app import reindex
        print(f"indexed {reindex()} applications")
    elif args.list_apps is not None:
        from tools import _apps
        if args.list_apps:
            for _key, entry, score in _apps.search(args.list_apps, limit=15):
                print(f"  {score:.2f}  {entry['name']}")
        else:
            for entry in sorted(_apps.index().values(), key=lambda e: e["name"].lower()):
                print(f"  {entry['name']}")
    elif args.say:
        run_say(args.say)
    elif args.text:
        run_text_mode()
    elif args.wake_test:
        run_wake_test()
    elif args.no_wake:
        run_no_wake()
    else:
        run_voice_loop()


if __name__ == "__main__":
    main()

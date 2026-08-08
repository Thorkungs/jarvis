"""Measure the wake threshold on YOUR voice and YOUR microphone.

The default threshold came from speech-synthesizer audio, which is far
cleaner than a person talking into a headset. That is why bare "Jarvis" can
score well in a test and still fail in the room. This records you saying it,
records you not saying it, and computes the number that separates the two.

    python jarvis.py --calibrate
"""

import statistics
import time

import numpy as np

import config
from audio.wake import WakeWordDetector

SAYS = 7            # how many times to say the wake word
SAY_WINDOW_S = 2.5  # listening window per attempt
NOISE_S = 20.0      # how long to listen to ordinary talking


def _peak_over(detector: WakeWordDetector, seconds: float,
               live: bool = False) -> float:
    """Highest wake score seen over a window."""
    detector.model.reset()
    best = 0.0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        score = detector.score_frame(detector.read_frame())
        best = max(best, score)
        if live:
            bar = "#" * int(score * 30)
            print(f"\r    {score:.3f} {bar:<30}", end="", flush=True)
    if live:
        print("\r" + " " * 44, end="\r")
    return best


def run() -> None:
    print("Wake word calibration")
    print("=" * 52)
    print(f"model {config.WAKE_MODEL}   current threshold {config.WAKE_THRESHOLD}")
    print("\nPart 1: say \"Jarvis\" when prompted. Speak the way you actually")
    print("would, from where you actually sit. Do not lean into the mic.\n")

    hits = []
    with WakeWordDetector() as detector:
        # Discard the first moment of audio: opening the stream produces a
        # burst of buffered samples that would skew the first reading.
        _peak_over(detector, 0.6)

        for i in range(1, SAYS + 1):
            print(f"  [{i}/{SAYS}] get ready...", end="", flush=True)
            time.sleep(0.7)
            print("\r" + " " * 30 + "\r", end="")
            print(f"  [{i}/{SAYS}] SAY IT NOW", end="", flush=True)
            score = _peak_over(detector, SAY_WINDOW_S, live=True)
            hits.append(score)
            print(f"\r  [{i}/{SAYS}] peak {score:.3f}"
                  f"  {'#' * int(score * 30)}")

        print(f"\nPart 2: now talk normally for {NOISE_S:.0f} seconds and do NOT")
        print("say Jarvis. Read something aloud, or just chat.\n")
        for i in range(3, 0, -1):
            print(f"  starting in {i}...", end="\r", flush=True)
            time.sleep(1)
        print("  talking window OPEN                ")
        noise = _peak_over(detector, NOISE_S, live=True)
        print(f"  highest score while talking: {noise:.3f}")

    print("\n" + "=" * 52)
    lo, med = min(hits), statistics.median(hits)
    print(f"  saying 'Jarvis': min {lo:.3f}  median {med:.3f}  max {max(hits):.3f}")
    print(f"  not saying it  : max {noise:.3f}")

    misses = sum(1 for h in hits if h < config.WAKE_THRESHOLD)
    if misses:
        print(f"\n  At the current threshold {config.WAKE_THRESHOLD}, "
              f"{misses} of {SAYS} attempts would have been MISSED.")

    if lo <= noise:
        print("\n  Your quietest 'Jarvis' scored no higher than your normal")
        print("  speech. No threshold separates them cleanly. Try speaking it")
        print("  a little more distinctly, or move the mic, and re-run.")
        return

    # Sit nearer the floor of the wake attempts than the noise ceiling:
    # a missed wake word is far more annoying than a rare false fire, and
    # a false fire just records a moment of silence and returns to standby.
    recommended = round(max(noise + (lo - noise) * 0.35, 0.05), 2)
    print(f"\n  RECOMMENDED THRESHOLD: {recommended}")
    print(f"  (below your weakest 'Jarvis' at {lo:.3f}, above your")
    print(f"   loudest normal speech at {noise:.3f})")

    answer = input("\n  Write this into config.py? [y/N] ").strip().lower()
    if answer != "y":
        print(f"  Left unchanged. Set WAKE_THRESHOLD = {recommended} yourself "
              f"to apply it.")
        return

    path = config.PROJECT_ROOT / "config.py"
    source = path.read_text(encoding="utf-8")
    marker = "WAKE_THRESHOLD = "
    index = source.rindex(marker)
    end = source.index("\n", index)
    updated = (source[:index] + f"{marker}{recommended}"
               f"   # calibrated on your voice" + source[end:])
    path.write_text(updated, encoding="utf-8")
    print(f"  config.py updated: WAKE_THRESHOLD = {recommended}")
    print("  Restart JARVIS for it to take effect.")

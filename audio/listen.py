"""Record one utterance, stopping when webrtcvad says you went quiet.

Audio notes:

  * webrtcvad is extremely strict about its input. is_speech() accepts ONLY
    10, 20 or 30 ms of 16-bit mono PCM at 8/16/32/48 kHz, passed as raw
    bytes. At 16 kHz a 30 ms frame is exactly 480 samples = 960 bytes. Pass
    481 samples and it raises; pass float32 and it raises; pass stereo and it
    silently reads garbage because it cannot tell interleaved stereo from
    mono. There is no partial-frame handling -- we only ever hand it exact
    frames.

  * We reuse the wake detector's already-open stream. sounddevice's blocking
    read(n) returns exactly n frames regardless of the stream's blocksize, so
    a stream opened with blocksize=1280 (openwakeword's requirement) happily
    serves 480-sample reads. This avoids closing and reopening the device on
    every wake, which costs ~200 ms on WASAPI and lands directly on the
    wake-to-record-start latency the user sees.

  * PRE_ROLL_MS of audio is buffered continuously and prepended to the
    recording. The VAD needs SPEECH_START_FRAMES consecutive speech frames
    before it believes you started, and without the pre-roll those frames are
    thrown away -- which eats the leading consonant. "open chrome" arrives at
    Whisper as "pen chrome".
"""

import time
from collections import deque

import numpy as np
import sounddevice as sd
import webrtcvad

import config

# Derived frame geometry. Computed once so the relationship between these
# three numbers stays visible and cannot drift apart.
VAD_FRAME_SAMPLES = config.SAMPLE_RATE * config.VAD_FRAME_MS // 1000  # 480
VAD_FRAME_BYTES = VAD_FRAME_SAMPLES * 2                              # int16
SILENCE_FRAMES = config.SILENCE_MS // config.VAD_FRAME_MS
PRE_ROLL_FRAMES = config.PRE_ROLL_MS // config.VAD_FRAME_MS
MAX_FRAMES = int(config.MAX_RECORDING_S * 1000) // config.VAD_FRAME_MS


def open_stream() -> sd.RawInputStream:
    """Open a standalone mic stream, for paths with no wake detector running.

    Used by --no-wake push-to-talk. The normal voice loop passes in the wake
    detector's stream instead.
    """
    stream = sd.RawInputStream(
        samplerate=config.SAMPLE_RATE,
        blocksize=VAD_FRAME_SAMPLES,
        dtype="int16",
        channels=config.CHANNELS,
        device=config.INPUT_DEVICE,
        latency="low",
    )
    stream.start()
    return stream


def record_until_silence(
    stream: sd.RawInputStream,
    on_level=None,
    start_timeout: float | None = None,
    interrupt=None,
) -> np.ndarray | None:
    """Block until the user finishes speaking. Returns int16 mono audio.

    Returns None if nobody spoke within start_timeout, which the caller
    should treat as "nothing was said" rather than an error -- after a wake
    word that means a false trigger, and during the follow-up window it just
    means the conversation is over.

    start_timeout defaults to LISTEN_START_TIMEOUT_S. The follow-up window
    passes a longer value so you get time to think between turns.

    on_level(float) is called once per 30 ms frame with the frame's amplitude
    normalized to roughly 0.0-1.0. The UI drives the reactor ring from it.
    """
    vad = webrtcvad.Vad(config.VAD_AGGRESSIVENESS)

    # Rolling buffer of the most recent pre-roll frames. Fixed-length deque so
    # it self-evicts and cannot grow without bound while we wait for speech.
    pre_roll: deque[bytes] = deque(maxlen=PRE_ROLL_FRAMES)

    frames: list[bytes] = []
    speech_started = False
    consecutive_speech = 0
    trailing_silence = 0

    if start_timeout is None:
        start_timeout = config.LISTEN_START_TIMEOUT_S
    start_deadline = time.monotonic() + start_timeout

    while True:
        data, overflowed = stream.read(VAD_FRAME_SAMPLES)
        if overflowed:
            print("[audio] input overflow during recording")

        # stream.read gives a CFFI buffer; webrtcvad wants real bytes of
        # exactly VAD_FRAME_BYTES length. bytes() makes the copy explicit.
        frame = bytes(data)
        if len(frame) != VAD_FRAME_BYTES:
            # Short read at device teardown. Cannot be fed to the VAD.
            continue

        is_speech = vad.is_speech(frame, config.SAMPLE_RATE)

        if on_level is not None:
            # RMS on the int16 frame, scaled so normal speech lands near 1.0.
            # float32 conversion first: squaring int16 overflows and wraps
            # negative, which produces a nonsense level and a frozen ring.
            samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(samples * samples)))
            on_level(min(rms / 3000.0, 1.0))

        if not speech_started:
            # Only interruptible before speech begins. Once you have started
            # talking, cutting the recording short would hand Whisper half a
            # sentence -- typed input can wait the second or two it takes to
            # finish.
            if interrupt is not None and interrupt():
                return None

            pre_roll.append(frame)
            consecutive_speech = consecutive_speech + 1 if is_speech else 0

            if consecutive_speech >= config.SPEECH_START_FRAMES:
                speech_started = True
                # Everything still in the pre-roll, including the frames that
                # tripped the debounce, becomes the head of the recording.
                frames.extend(pre_roll)
                pre_roll.clear()
            elif time.monotonic() > start_deadline:
                return None
            continue

        frames.append(frame)

        # Count trailing silence, resetting on any speech frame. This is what
        # lets you pause mid-sentence without being cut off, as long as the
        # pause is shorter than SILENCE_MS.
        trailing_silence = 0 if is_speech else trailing_silence + 1
        if trailing_silence >= SILENCE_FRAMES:
            break

        if len(frames) >= MAX_FRAMES:
            print(f"[audio] hit the {config.MAX_RECORDING_S}s recording cap")
            break

    return np.frombuffer(b"".join(frames), dtype=np.int16)

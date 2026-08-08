"""Wake word detection via openwakeword.

Blocks until the user says "hey Jarvis", then returns. Fully local -- the ONNX
models ship inside the openwakeword package, no network and no API key.

Audio notes, because audio bugs are miserable to debug:

  * We use RawInputStream, not InputStream. RawInputStream hands us a raw
    bytes buffer with no numpy conversion and no dtype guessing in the
    PortAudio callback thread. We do the frombuffer ourselves so the dtype is
    explicit and wrong-dtype bugs are impossible to introduce silently.

  * dtype is int16. openwakeword's melspectrogram model expects 16-bit signed
    PCM in the range [-32768, 32767]. If you hand it float32 in [-1.0, 1.0]
    it will not raise -- it will just return scores near zero forever, and you
    will spend an hour convincing yourself the microphone is broken.

  * We read blocking rather than using a callback. A callback runs on
    PortAudio's realtime thread, where allocating memory or running ONNX
    inference causes buffer underruns and audible dropouts. Blocking reads
    keep everything on the main thread where inference latency (~2-4 ms per
    frame) is comfortably under the 80 ms frame period.

  * latency="low" asks WASAPI for the smallest safe buffer. On Windows the
    default is often 100+ ms, which adds directly to wake-to-record latency.
"""

import os
import time

import numpy as np
import openwakeword
import sounddevice as sd
from openwakeword.model import Model

import config


def _resolve_model_path(model_name: str) -> str:
    """Find the pretrained .onnx inside the installed openwakeword package.

    We pass an absolute path rather than the bare name because openwakeword's
    name-to-path lookup silently falls back to loading *every* bundled model
    if the name does not match, which would have us listening for "alexa" and
    "hey mycroft" too.
    """
    models_dir = os.path.join(
        os.path.dirname(openwakeword.__file__), "resources", "models"
    )
    path = os.path.join(models_dir, f"{model_name}.onnx")
    if not os.path.exists(path):
        available = sorted(
            f[:-5]
            for f in os.listdir(models_dir)
            if f.endswith(".onnx") and not f.startswith(("melspectrogram", "embedding", "silero"))
        )
        raise FileNotFoundError(
            f"Wake model {model_name!r} not found in {models_dir}.\n"
            f"Available: {available}\n"
            f"If this list is empty, run: python -c "
            f'"import openwakeword.utils as u; u.download_models()"'
        )
    return path


class WakeWordDetector:
    """Owns the microphone stream and the wake model.

    Construct once and reuse. Building the Model takes ~1s (ONNX session
    warmup) and opening the stream takes ~200 ms, so doing either inside a
    loop would add that cost to every wake cycle.
    """

    def __init__(self):
        self.model_key = config.WAKE_MODEL
        self.model = Model(
            wakeword_models=[_resolve_model_path(config.WAKE_MODEL)],
            # tflite is openwakeword's default but tflite-runtime has no
            # Windows wheel. onnx is the supported path here.
            inference_framework="onnx",
            # Silero VAD gate. 0 disables. See config for tuning notes.
            vad_threshold=config.WAKE_VAD_THRESHOLD,
            enable_speex_noise_suppression=config.WAKE_ENABLE_NOISE_SUPPRESSION,
        )
        self.stream = None

    def open(self):
        if self.stream is not None:
            return
        self.stream = sd.RawInputStream(
            samplerate=config.SAMPLE_RATE,
            blocksize=config.FRAME_SAMPLES,
            dtype="int16",
            channels=config.CHANNELS,
            device=config.INPUT_DEVICE,
            latency="low",
        )
        self.stream.start()

    def close(self):
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def read_frame(self) -> np.ndarray:
        """Read exactly one 80 ms frame of int16 mono audio.

        `overflowed` is True when the OS input buffer filled before we drained
        it -- i.e. we fell behind realtime and audio was dropped. It is not
        fatal (openwakeword tolerates a lost frame) but a steady stream of
        these means something on the main thread is too slow.
        """
        data, overflowed = self.stream.read(config.FRAME_SAMPLES)
        if overflowed:
            print("[audio] input overflow -- dropped a frame")
        # `data` is a CFFI buffer of raw little-endian int16. frombuffer is a
        # zero-copy view; openwakeword does not mutate it, so no copy needed.
        return np.frombuffer(data, dtype=np.int16)

    def score_frame(self, frame: np.ndarray) -> float:
        """Score one frame. Returns the wake-word confidence in [0.0, 1.0].

        predict() is stateful -- it maintains a rolling feature buffer across
        calls, which is why frames must be fed in order and why reset() is
        needed after a detection.
        """
        return float(self.model.predict(frame)[self.model_key])

    def wait_for_wake(self, verbose: bool = False, interrupt=None) -> float | None:
        """Block until the wake word is heard. Returns the triggering score.

        With verbose=True, prints every score above WAKE_PRINT_FLOOR so you
        can watch how close your normal speech gets to the threshold.

        interrupt() is polled once per 80 ms frame; when it returns True this
        gives up and returns None. That is what lets typed input break into
        an otherwise indefinite block on the microphone -- without it, text
        would sit unhandled until someone happened to say the wake word.
        """
        self.open()
        # Clear any stale feature buffer from a previous detection so the tail
        # of the last "hey Jarvis" cannot re-trigger us.
        self.model.reset()

        while True:
            if interrupt is not None and interrupt():
                return None

            score = self.score_frame(self.read_frame())

            if verbose and score > config.WAKE_PRINT_FLOOR:
                bar = "#" * int(score * 40)
                print(f"  {score:.3f} {bar}")

            if score >= config.WAKE_THRESHOLD:
                print(f"WAKE  score={score:.3f}")
                self.model.reset()
                # Drain the mic during the cooldown instead of sleeping, so
                # the OS buffer does not fill and dump a burst of stale audio
                # into the model the moment we start listening again.
                deadline = time.monotonic() + config.WAKE_COOLDOWN_S
                while time.monotonic() < deadline:
                    self.read_frame()
                return score


def list_input_devices() -> None:
    """Print available input devices so INPUT_DEVICE can be set in config."""
    default_idx = sd.default.device[0]
    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] < 1:
            continue
        marker = " <- default" if idx == default_idx else ""
        print(f"  [{idx}] {dev['name']}  ({dev['max_input_channels']} ch){marker}")

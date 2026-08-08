"""Speech to text via faster-whisper. Local, no API key.

The model is loaded lazily and cached in a module global. Loading small.en
costs ~2-4 s (and a ~250 MB download on first ever run), so doing it per
utterance would dominate the latency budget.
"""

import numpy as np
from faster_whisper import WhisperModel

import config

_model: WhisperModel | None = None


def get_model() -> WhisperModel:
    """Load the Whisper model once, then return the cached instance.

    First call downloads the model into the HuggingFace cache
    (~/.cache/huggingface). Call warm_up() at startup so this cost lands
    before the user is waiting on it.
    """
    global _model
    if _model is None:
        _model = WhisperModel(
            config.WHISPER_MODEL,
            device=config.WHISPER_DEVICE,
            compute_type=config.WHISPER_COMPUTE_TYPE,
            cpu_threads=config.WHISPER_CPU_THREADS,
        )
    return _model


def warm_up() -> None:
    """Force the model load (and any download) up front."""
    get_model()


def transcribe(audio: np.ndarray) -> str:
    """Transcribe int16 mono 16 kHz audio. Returns stripped text, possibly "".

    faster-whisper wants float32 normalized to [-1.0, 1.0]. Handing it raw
    int16 does not raise -- it transcribes what it interprets as a wildly
    clipped signal and returns confident nonsense. 32768.0 is the correct
    divisor for signed 16-bit (int16 min is -32768).
    """
    if audio is None or audio.size == 0:
        return ""

    samples = audio.astype(np.float32) / 32768.0

    segments, _info = get_model().transcribe(
        samples,
        beam_size=config.WHISPER_BEAM_SIZE,
        language=config.WHISPER_LANGUAGE,
        # Our webrtcvad pass already trimmed the silence. Running Whisper's
        # own VAD again costs time and can clip short commands.
        vad_filter=False,
    )

    # transcribe() returns a lazy generator -- no inference happens until it
    # is consumed, so this join is where the actual work occurs.
    return " ".join(seg.text for seg in segments).strip()

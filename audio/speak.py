"""Text to speech via pyttsx3 (SAPI5 on Windows), on a worker thread.

Threading notes, because this is where pyttsx3 bites:

  * engine.runAndWait() BLOCKS until the queued speech finishes. Calling it
    inline from the streaming loop would stall consumption of Claude's token
    stream for the duration of every sentence -- which defeats the entire
    point of segmenting into sentences. So all speech happens on a worker
    thread fed by a queue.

  * SAPI5 is COM, and COM apartments are per-thread. The engine must be
    created on the same thread that drives it, and that thread must call
    CoInitialize first. Building the engine on the main thread and calling it
    from the worker produces intermittent silent failures -- speech simply
    does not come out, with no exception raised. Hence _worker() constructs
    its own engine.

  * Calling runAndWait() while its run loop is already active raises
    "run loop already started". A single worker thread that owns the engine
    and processes one item at a time makes that unreachable by construction.
"""

import asyncio
import io
import queue
import threading

import numpy as np
import pyttsx3
import sounddevice as sd

import config

# Sentinel pushed onto the queue to tell the worker to exit. A dedicated
# object rather than None, so None can never be mistaken for a shutdown.
_SHUTDOWN = object()

# Resolved output device index for JARVIS's voice. Cached because
# query_devices() enumerates the whole audio subsystem and would otherwise
# run before every single sentence.
_voice_device_index: int | None | str = "unresolved"


def _voice_device():
    """Device index for TTS_OUTPUT_DEVICE, or None to follow the default."""
    global _voice_device_index
    if _voice_device_index != "unresolved":
        return _voice_device_index

    _voice_device_index = None
    wanted = config.TTS_OUTPUT_DEVICE
    if wanted:
        try:
            for index, device in enumerate(sd.query_devices()):
                if (device["max_output_channels"] > 0
                        and wanted.lower() in device["name"].lower()):
                    _voice_device_index = index
                    break
            else:
                print(f"[tts] output device {wanted!r} not found; "
                      f"using the system default")
        except Exception as exc:
            print(f"[tts] could not resolve output device: {exc}")
    return _voice_device_index


class Sapi5Engine:
    """Local Windows voices through pyttsx3. Offline, instant, robotic."""

    name = "sapi5"

    def __init__(self):
        self.engine = pyttsx3.init()
        self.engine.setProperty("rate", config.TTS_RATE)
        self.engine.setProperty("volume", config.TTS_VOLUME)

        if config.TTS_VOICE:
            wanted = config.TTS_VOICE.lower()
            for voice in self.engine.getProperty("voices"):
                if wanted in voice.name.lower():
                    self.engine.setProperty("voice", voice.id)
                    break
            else:
                print(f"[tts] voice {config.TTS_VOICE!r} not found; using default")

    def speak(self, text: str) -> None:
        self.engine.say(text)
        self.engine.runAndWait()


class EdgeEngine:
    """Microsoft Edge neural voices. Free, no API key, but online.

    edge-tts returns MP3, and sounddevice only plays PCM, so PyAV decodes in
    between. PyAV is already present as a faster-whisper dependency, so this
    adds no package beyond edge-tts itself.
    """

    name = "edge"

    def __init__(self):
        # Imported here rather than at module scope so that selecting sapi5
        # in config keeps JARVIS working even with edge-tts uninstalled.
        import edge_tts

        self._edge_tts = edge_tts
        import av

        self._av = av

    async def _fetch(self, text: str) -> bytes:
        chunks = []
        comm = self._edge_tts.Communicate(
            text,
            config.TTS_EDGE_VOICE,
            rate=config.TTS_EDGE_RATE,
            pitch=config.TTS_EDGE_PITCH,
        )
        async for item in comm.stream():
            if item["type"] == "audio":
                chunks.append(item["data"])
        if not chunks:
            raise RuntimeError("edge-tts returned no audio")
        return b"".join(chunks)

    def _decode(self, mp3: bytes) -> tuple[np.ndarray, int]:
        """MP3 bytes -> (int16 mono PCM, sample rate)."""
        container = self._av.open(io.BytesIO(mp3))
        try:
            stream = container.streams.audio[0]
            rate = stream.rate
            # Edge returns 24 kHz mono float planar; sounddevice wants
            # interleaved int16, so resample the format, not the rate.
            resampler = self._av.audio.resampler.AudioResampler(
                format="s16", layout="mono", rate=rate
            )
            parts = [
                out.to_ndarray().reshape(-1)
                for frame in container.decode(stream)
                for out in resampler.resample(frame)
            ]
        finally:
            container.close()

        if not parts:
            raise RuntimeError("decoded no audio frames")
        return np.concatenate(parts), rate

    def _trim(self, pcm: np.ndarray, rate: int) -> np.ndarray:
        """Cut the silence edge-tts bakes into every clip.

        Measured on this voice: roughly 0.21 s of leading and 0.78 s of
        TRAILING silence per clip. Across a three-sentence reply that alone
        was 3.0 s of dead air, on 4.7 s of actual speech -- it is the single
        largest reason replies felt slow and gappy.

        A short pad is left on each end so consecutive sentences do not run
        into each other and sound clipped.
        """
        if not config.TTS_TRIM_SILENCE or pcm.size == 0:
            return pcm

        loud = np.flatnonzero(np.abs(pcm) > config.TTS_TRIM_THRESHOLD)
        if loud.size == 0:
            return pcm

        pad = int(rate * config.TTS_TRIM_PAD_MS / 1000)
        start = max(0, int(loud[0]) - pad)
        end = min(pcm.size, int(loud[-1]) + pad)
        trimmed = pcm[start:end]

        # Append real silence. sounddevice's play() stops whatever is already
        # playing, so the next sentence starting with no slack discards
        # whatever is still in the device buffer -- taking the end of this
        # sentence with it. The tail makes the discarded part silence.
        tail = int(rate * config.TTS_TAIL_SILENCE_MS / 1000)
        if tail > 0:
            trimmed = np.concatenate([trimmed, np.zeros(tail, dtype=pcm.dtype)])
        return trimmed

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        """Text -> ready-to-play PCM. Network bound; no audio device touched.

        Kept separate from play() so the Speaker can synthesize the NEXT
        sentence while the current one is still coming out of the speakers.
        """
        # asyncio.run per utterance: the worker thread is otherwise fully
        # synchronous, and one short-lived loop per sentence is far simpler
        # than keeping a persistent loop alive alongside a blocking queue.
        pcm, rate = self._decode(asyncio.run(self._fetch(text)))
        return self._trim(pcm, rate), rate

    def play(self, pcm: np.ndarray, rate: int) -> None:
        sd.play(pcm, rate, device=_voice_device())
        sd.wait()

    def speak(self, text: str) -> None:
        pcm, rate = self.synthesize(text)
        self.play(pcm, rate)

    def stop(self) -> None:
        sd.stop()


class Speaker:
    """Two-stage TTS pipeline. say() returns immediately.

    Synthesis and playback run on SEPARATE threads:

        say() -> [text queue] -> synth thread -> [audio queue] -> play thread

    They were one thread originally, which meant the network fetch for
    sentence two only began once sentence one had finished playing. Measured,
    that fetch cost 0.4-1.9 s of pure silence at every sentence boundary.
    Splitting them means sentence two is already decoded and waiting by the
    time sentence one stops.

    The audio queue is bounded: there is no point synthesizing six sentences
    ahead, and a bound keeps memory flat if Claude ever produces a long reply.
    """

    def __init__(self):
        self.queue: queue.Queue = queue.Queue()
        self.audio: queue.Queue = queue.Queue(maxsize=config.TTS_PREFETCH)
        self.synth_thread: threading.Thread | None = None
        self.play_thread: threading.Thread | None = None

        # Set while audio is actually coming out of the speakers. Barge-in
        # reads this to know whether there is anything to cut off.
        self.speaking = threading.Event()

        self._idle = threading.Event()
        self._idle.set()
        # Utterances accepted but not yet finished playing. Guards _idle,
        # which can no longer be inferred from one queue being empty now that
        # an utterance is briefly in flight between the two of them.
        self._outstanding = 0
        self._lock = threading.Lock()

    def start(self) -> None:
        if self.synth_thread is not None:
            return
        self.synth_thread = threading.Thread(target=self._synth_worker, daemon=True)
        self.play_thread = threading.Thread(target=self._play_worker, daemon=True)
        self.synth_thread.start()
        self.play_thread.start()

    def _build_engine(self):
        if config.TTS_ENGINE == "edge":
            try:
                return EdgeEngine()
            except Exception as exc:
                print(f"[tts] edge unavailable ({exc}); using local voices")
        return Sapi5Engine()

    def _finished_one(self) -> None:
        with self._lock:
            self._outstanding = max(0, self._outstanding - 1)
            if self._outstanding == 0:
                self._idle.set()

    def _synth_worker(self) -> None:
        """Text -> audio. Never touches the sound device."""
        engine = self._build_engine()

        while True:
            item = self.queue.get()
            if item is _SHUTDOWN:
                self.audio.put(_SHUTDOWN)
                return

            try:
                if hasattr(engine, "synthesize"):
                    pcm, rate = engine.synthesize(item)
                    self.audio.put(("pcm", pcm, rate))
                else:
                    # sapi5 does its own playback and cannot be split.
                    self.audio.put(("text", item, None))
            except Exception as exc:
                # Almost always a dropped network on the edge engine. Hand
                # the raw text downstream so the play thread can fall back to
                # local voices -- a robotic JARVIS beats a mute one.
                print(f"[tts] {engine.name} synthesis failed: {exc}")
                self.audio.put(("text", item, None))

    def _play_worker(self) -> None:
        # COM must be initialized on THIS thread before SAPI5 is touched, and
        # the SAPI engine must also be created here: COM apartments are
        # per-thread, and an engine built elsewhere fails silently.
        try:
            import pythoncom

            pythoncom.CoInitialize()
        except ImportError:
            pass

        fallback = None  # built lazily, only if something actually fails

        while True:
            item = self.audio.get()
            if item is _SHUTDOWN:
                return

            kind, payload, rate = item
            self.speaking.set()
            try:
                if kind == "pcm":
                    sd.play(payload, rate)
                    sd.wait()
                else:
                    if fallback is None:
                        fallback = Sapi5Engine()
                        if config.TTS_ENGINE == "edge":
                            print("[tts] falling back to local voices")
                    fallback.speak(payload)
            except Exception as exc:
                print(f"[tts] playback failed: {exc}")
            finally:
                self.speaking.clear()
                self._finished_one()

    def say(self, text: str) -> None:
        """Queue a sentence. Returns immediately."""
        if not text.strip():
            return
        self.start()
        with self._lock:
            self._outstanding += 1
            self._idle.clear()
        self.queue.put(text)

    def wait(self, timeout: float | None = None) -> None:
        """Block until everything queued has finished being spoken."""
        if self.synth_thread is None:
            return
        self._idle.wait(timeout)

    def shutdown(self) -> None:
        if self.synth_thread is None:
            return
        # The sentinel travels the same path the audio does: the synth thread
        # forwards it to the play thread, so anything already queued still
        # finishes rather than being cut off mid-word.
        self.queue.put(_SHUTDOWN)
        self.synth_thread.join(timeout=5.0)
        if self.play_thread is not None:
            self.play_thread.join(timeout=5.0)
        self.synth_thread = None
        self.play_thread = None


def list_voices() -> None:
    """Print every voice available to either engine."""
    print(f"active engine: {config.TTS_ENGINE}\n")

    print("edge neural voices (TTS_EDGE_VOICE) -- en-GB:")
    try:
        import edge_tts

        voices = asyncio.run(edge_tts.list_voices())
        for v in sorted(voices, key=lambda v: v["ShortName"]):
            if v["Locale"] == "en-GB":
                marker = " <-" if v["ShortName"] == config.TTS_EDGE_VOICE else ""
                print(f"  {v['ShortName']:<22}{v['Gender']}{marker}")
    except Exception as exc:
        print(f"  unavailable: {exc}")

    print("\nlocal SAPI5 voices (TTS_VOICE):")
    engine = pyttsx3.init()
    for voice in engine.getProperty("voices"):
        langs = ", ".join(
            lang.decode(errors="ignore") if isinstance(lang, bytes) else str(lang)
            for lang in (voice.languages or [])
        )
        print(f"  {voice.name}" + (f"  [{langs}]" if langs else ""))
    engine.stop()

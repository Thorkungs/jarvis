"""Proactive download announcements.

JARVIS speaks without being asked when a download starts or finishes.

How downloads are detected, with no dependencies and no browser plugin:

  * Browsers write a partial file while downloading and rename it on
    completion -- Chrome uses .crdownload, Edge .partial, Firefox .part. So
    a new partial appearing IS a download starting, and that partial
    vanishing while a same-named real file appears IS it finishing.

  * Very small files can finish between two polls, so a file that shows up
    complete without ever having been seen as a partial is also treated as
    finished. That is why the folder is snapshotted at startup: without it,
    every one of the 283 files already in Downloads would be announced on
    launch.

  * Steam stages downloads in steamapps/downloading/<appid>. The folder
    appearing and disappearing bracket the download, and the human-readable
    name comes out of appmanifest_<appid>.acf.

Two rules keep this from being infuriating:

  * Nothing is spoken while the microphone is open. An announcement played
    during LISTENING would be recorded and transcribed as if you had said
    it. Announcements are held and flushed once the mic is closed.

  * A burst is summarised rather than read out one by one. Downloading a
    folder of twelve files should cost one sentence, not twelve.
"""

import re
import threading
import time
from pathlib import Path

import config

# Partial-download extensions, lowercased.
PARTIAL_SUFFIXES = (".crdownload", ".partial", ".part", ".download")

_STEAM_NAME = re.compile(r'"name"\s+"([^"]+)"')


def _spoken_name(name: str) -> str:
    """Turn a filename into something that does not sound awful aloud.

    Strip the partial suffix FIRST, then the real extension. Doing it the
    other way round leaves "report.pdf" from "report.pdf.crdownload", and
    the punctuation cleanup below then turns that into "report pdf" -- so
    the start announcement said the extension aloud while the finish
    announcement did not.
    """
    lowered = name.lower()
    for suffix in PARTIAL_SUFFIXES:
        if lowered.endswith(suffix):
            name = name[: -len(suffix)]
            break

    stem = Path(name).stem
    stem = re.sub(r"[_\-.]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    if len(stem) > 45:
        stem = stem[:45].rsplit(" ", 1)[0] + "..."
    return stem or name


def _spoken_size(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    if size >= 1_000_000_000:
        return f", {size / 1_000_000_000:.1f} gigabytes"
    if size >= 1_000_000:
        return f", {size / 1_000_000:.0f} megabytes"
    return ""


class DownloadWatcher:
    """Polls for download activity and announces it out loud."""

    def __init__(self, announce, emit=None, can_speak=None):
        self.announce = announce
        self.emit = emit
        # Returns False while the microphone is open. Announcements wait.
        self.can_speak = can_speak or (lambda: True)

        self.folders = [Path(p).expanduser() for p in config.DOWNLOAD_FOLDERS]
        self.steam_dir = Path(config.STEAM_DOWNLOADING_DIR) \
            if config.DOWNLOAD_WATCH_STEAM else None

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

        self._partials: set[Path] = set()
        self._complete: set[Path] = set()
        self._steam: set[str] = set()
        self._pending: list[str] = []

    # -- scanning ---------------------------------------------------------

    def _scan_folders(self) -> tuple[set[Path], set[Path]]:
        partials, complete = set(), set()
        for folder in self.folders:
            if not folder.is_dir():
                continue
            try:
                entries = list(folder.iterdir())
            except OSError:
                continue
            for entry in entries:
                if not entry.is_file():
                    continue
                if entry.name.lower().endswith(PARTIAL_SUFFIXES):
                    partials.add(entry)
                else:
                    complete.add(entry)
        return partials, complete

    def _scan_steam(self) -> set[str]:
        if not self.steam_dir or not self.steam_dir.is_dir():
            return set()
        try:
            return {p.name for p in self.steam_dir.iterdir()
                    if p.is_dir() and p.name.isdigit()}
        except OSError:
            return set()

    def _steam_name(self, appid: str) -> str:
        manifest = self.steam_dir.parent / f"appmanifest_{appid}.acf"
        try:
            match = _STEAM_NAME.search(manifest.read_text(
                encoding="utf-8", errors="ignore"))
            if match:
                return match.group(1)
        except OSError:
            pass
        return f"app {appid}"

    # -- announcing -------------------------------------------------------

    def _queue(self, message: str) -> None:
        self._pending.append(message)

    def _flush(self) -> None:
        """Speak what is queued, if the microphone is closed."""
        if not self._pending or not self.can_speak():
            return

        messages, self._pending = self._pending, []

        if len(messages) > config.DOWNLOAD_BATCH_THRESHOLD:
            # A burst becomes one sentence rather than a recital.
            starts = sum(1 for m in messages if m.startswith("START:"))
            ends = len(messages) - starts
            parts = []
            if starts:
                parts.append(f"{starts} downloads started")
            if ends:
                parts.append(f"{ends} downloads finished")
            messages = [" and ".join(parts).capitalize() + ", sir."]
        else:
            messages = [m.split(":", 1)[1] for m in messages]

        for message in messages:
            if self.emit:
                self.emit("alert", message)
            try:
                self.announce(message)
            except Exception as exc:
                print(f"[watch] could not announce: {exc}")

    # -- loop -------------------------------------------------------------

    def _tick(self) -> None:
        partials, complete = self._scan_folders()

        if config.DOWNLOAD_ANNOUNCE_START:
            for path in partials - self._partials:
                self._queue(f"START:Download started, sir. {_spoken_name(path.name)}.")

        if config.DOWNLOAD_ANNOUNCE_FINISH:
            # A partial that vanished and left a real file behind is a
            # completed download. A partial that vanished leaving nothing was
            # cancelled, and is deliberately not announced.
            for path in self._partials - partials:
                stem = path.name
                for suffix in PARTIAL_SUFFIXES:
                    if stem.lower().endswith(suffix):
                        stem = stem[: -len(suffix)]
                        break
                final = path.with_name(stem)
                if final.exists():
                    self._queue(
                        f"END:{_spoken_name(stem)} has finished downloading, sir"
                        f"{_spoken_size(final)}."
                    )

            # Files that appeared complete without ever being seen partial:
            # a download too quick to catch mid-flight.
            for path in complete - self._complete:
                if path.with_name(path.name + ".crdownload") in self._partials:
                    continue  # already reported above
                if any(path.name == p.name.rsplit(".", 1)[0] for p in self._partials):
                    continue
                self._queue(
                    f"END:{_spoken_name(path.name)} has finished downloading, sir"
                    f"{_spoken_size(path)}."
                )

        self._partials, self._complete = partials, complete

        steam = self._scan_steam()
        for appid in steam - self._steam:
            if config.DOWNLOAD_ANNOUNCE_START:
                self._queue(f"START:Steam is downloading {self._steam_name(appid)}, sir.")
        for appid in self._steam - steam:
            if config.DOWNLOAD_ANNOUNCE_FINISH:
                self._queue(
                    f"END:{self._steam_name(appid)} has finished downloading, sir.")
        self._steam = steam

        self._flush()

    def _run(self) -> None:
        # Snapshot first, announce nothing. Everything already sitting in
        # Downloads is history, not news.
        self._partials, self._complete = self._scan_folders()
        self._steam = self._scan_steam()

        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:
                # A watcher fault must never disturb the assistant.
                print(f"[watch] {exc}")
            self._stop.wait(config.DOWNLOAD_POLL_S)

    def start(self) -> None:
        if not config.DOWNLOAD_WATCH_ENABLED or self._thread:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

"""Every tunable value in JARVIS lives here. Nothing else should hardcode a
constant. Secrets come from .env and are never written into this file.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).parent
load_dotenv(PROJECT_ROOT / ".env")

# --------------------------------------------------------------------------
# You
#
# Written by the setup wizard. USER_NAME is how JARVIS refers to you in its
# own head; ADDRESS_AS is what it calls you out loud.
# --------------------------------------------------------------------------
USER_NAME = ""
ADDRESS_AS = "sir"

# --------------------------------------------------------------------------
# Feature switches
#
# Tools are registered only when their switch is on, so a disabled feature is
# not merely refused -- Claude never learns it exists, and cannot try.
#
# The two that default to off both reach outside this machine, so they are an
# explicit opt-in rather than something you discover after the fact.
# --------------------------------------------------------------------------
SCREENSHOT_ENABLED = True    # look_at_screen: sends a screenshot to Anthropic
DISCORD_ENABLED = False      # sends messages as you, from your account

# --------------------------------------------------------------------------
# Secrets
# --------------------------------------------------------------------------
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# --------------------------------------------------------------------------
# Audio format
#
# These three values are locked together and are dictated by openwakeword's
# input contract -- do not change them independently.
#
#   16 kHz mono int16 is what the melspectrogram ONNX model was trained on.
#   Feeding it 44.1 kHz or float32 does not error, it just silently produces
#   garbage scores, which is the worst possible failure mode. If you change
#   SAMPLE_RATE you must retrain the wake model.
#
#   1280 samples @ 16 kHz = exactly 80 ms. openwakeword's internal feature
#   buffer advances in 80 ms steps; feeding a different chunk size still works
#   but shifts the alignment of the melspectrogram frames and measurably hurts
#   the detection score. Keep it at 1280.
# --------------------------------------------------------------------------
SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280
CHANNELS = 1

# Which input device to record from. None = the Windows default input device.
# Set to an integer index or a substring of the device name. Run
# `python jarvis.py --list-devices` to see what's available.
INPUT_DEVICE = None

# --------------------------------------------------------------------------
# Wake word
# --------------------------------------------------------------------------
# Pretrained model shipped inside the openwakeword package. Trained on the
# phrase "hey jarvis", but measured behaviour on this machine is that bare
# "Jarvis" also triggers it reliably -- peak 0.999, mean 0.705 across voices
# and speaking rates, against 0.000 for ordinary conversation. So just say
# "Jarvis".
WAKE_MODEL = "hey_jarvis_v0.1"

# Score in [0.0, 1.0] that counts as a detection.
#
# Lowered from 0.5 to 0.35 so bare "Jarvis" fires reliably. Measured on
# synthesized speech through this exact model:
#
#   "hey jarvis"          peak 0.999   mean 0.998
#   "jarvis"              peak 0.999   mean 0.705
#   "jarvis open spotify" peak 0.782   mean 0.380   <- run together, weakest
#   "javis" (confusable)  peak 0.401
#   ordinary conversation peak 0.000   <- nowhere near firing
#
# Those numbers come from a speech synthesizer, which is unnaturally clean;
# a real voice on a real microphone scores lower, which is why 0.5 wanted
# the "hey". Ordinary conversation sits at 0.000, so there is a lot of room
# below 0.5 before false fires become a risk.
#
# Do not guess at this value -- measure it on your own voice and mic:
#     python jarvis.py --calibrate
# That records you saying "Jarvis" several times, then records you talking
# normally, and computes the threshold that separates the two.
WAKE_THRESHOLD = 0.35

# Any score above this gets printed to the console during --wake-test, so you
# can watch how close your normal speech gets to the threshold. Purely
# diagnostic; has no effect on detection.
WAKE_PRINT_FLOOR = 0.05

# Silero VAD gate. openwakeword runs a speech-presence check before scoring the
# wake model, which kills a large fraction of false activations from music,
# keyboard noise, and fans. 0 disables it. 0.5 is a sane default; raise toward
# 0.7 if you still get false fires in a noisy room.
WAKE_VAD_THRESHOLD = 0.5

# SpeexDSP noise suppression. Left off because the `speexdsp-ns` package ships
# no Windows wheel for any Python version and requires a source build against
# libspeexdsp. Setting this True without that package installed raises at
# Model() construction. Silero VAD above is doing the false-activation work.
WAKE_ENABLE_NOISE_SUPPRESSION = False

# After a detection, ignore the mic for this long. Without it a single spoken
# "hey Jarvis" fires 3-4 times as the phrase rolls through the feature buffer.
WAKE_COOLDOWN_S = 1.5

# --------------------------------------------------------------------------
# Voice activity detection (webrtcvad) -- decides when you stopped talking
# --------------------------------------------------------------------------
# webrtcvad accepts ONLY 10, 20 or 30 ms frames of 16-bit mono PCM, and only
# at 8/16/32/48 kHz. 30 ms at 16 kHz = 480 samples = 960 bytes. Anything else
# raises. Longer frames = fewer decisions per second but more stable ones.
VAD_FRAME_MS = 30

# 0 = least aggressive at rejecting non-speech, 3 = most. Higher values cut
# background noise but start clipping quiet or trailing speech. 2 is a good
# middle for a headset mic; drop to 1 if it cuts you off mid-sentence.
VAD_AGGRESSIVENESS = 2

# How much trailing silence ends the recording. Too low and it cuts you off
# between words; too high and JARVIS feels sluggish. 800 ms is the tradeoff
# point for normal speech -- this is the first number to tune if the feel is
# wrong.
SILENCE_MS = 800

# Consecutive speech frames needed to decide you actually started talking.
# Debounces single-frame false positives from a cough or a door.
SPEECH_START_FRAMES = 3

# If you say nothing at all after the wake word, give up and go back to IDLE.
LISTEN_START_TIMEOUT_S = 5.0

# --------------------------------------------------------------------------
# Continued conversation
# --------------------------------------------------------------------------
# After JARVIS finishes speaking he keeps listening for this long, so a
# follow-up needs no wake word and you can go back and forth naturally. Say
# nothing for the whole window and he drops back to STANDBY.
#
# The window restarts after every reply, so a real conversation never has to
# re-trigger the wake word -- only the first turn does.
#
# Raise it if he stops listening while you are still thinking; lower it if he
# sits listening in a noisy room longer than you want.
FOLLOW_UP_ENABLED = True
FOLLOW_UP_WINDOW_S = 8.0

# Hard ceiling on one utterance, so a stuck-open VAD cannot record forever.
MAX_RECORDING_S = 20.0

# Audio kept from just *before* speech was detected, prepended to the
# recording. Without this the VAD's start-of-speech debounce eats the first
# consonant and Whisper hears "pen chrome" instead of "open chrome".
PRE_ROLL_MS = 300

# --------------------------------------------------------------------------
# Speech to text (faster-whisper)
# --------------------------------------------------------------------------
# small.en is the accuracy/speed sweet spot for English on CPU. base.en is
# ~2x faster and noticeably worse on proper nouns; medium.en is ~3x slower.
WHISPER_MODEL = "small.en"
WHISPER_DEVICE = "cpu"

# int8 quantization. Roughly 2x faster than float32 on CPU with no meaningful
# accuracy loss at this model size. Use "float32" if you suspect quantization
# artifacts.
WHISPER_COMPUTE_TYPE = "int8"

# Greedy decoding. beam_size=5 is the library default and is ~2x slower for a
# marginal gain on short command-style utterances.
WHISPER_BEAM_SIZE = 1

# Pinning the language skips Whisper's language-detection pass entirely.
WHISPER_LANGUAGE = "en"

# Number of CPU threads for inference. 0 = let ctranslate2 decide.
WHISPER_CPU_THREADS = 0

# --------------------------------------------------------------------------
# Claude backend
#
# "api"         -- Anthropic API with ANTHROPIC_API_KEY, billed per token.
#                  Fastest first word. The default.
# "claude_code" -- runs every turn through YOUR OWN Claude Code CLI, logged
#                  in with your Claude account, so usage comes out of your
#                  Pro/Max plan limits (shared with the Claude app) and no
#                  API key is needed. Costs roughly 1-2 s of CLI startup per
#                  turn. For personal use on your own machine.
#
# The setup wizard asks which you want. For claude_code: install Claude Code,
# run `claude` once in a terminal and log in. Nothing goes in .env.
# --------------------------------------------------------------------------
CLAUDE_BACKEND = os.getenv("JARVIS_BACKEND", "api")   # "api" | "claude_code"

# Path to the claude executable. Blank = find it on PATH, then the native
# installer's default location (~\.local\bin\claude.exe).
CLAUDE_CODE_PATH = os.getenv("CLAUDE_CODE_PATH", "")

# Model aliases Claude Code understands: "sonnet", "haiku", "opus".
# Sonnet matches the API path. Haiku is noticeably snappier for voice and
# lighter on plan limits; try it if replies feel slow.
CLAUDE_CODE_MODEL = "sonnet"

# The background "what did I learn about him" pass is a whole extra Claude
# call per turn. On the subscription that eats plan usage, so it runs on
# Haiku, and you can switch it off entirely here. Explicit "remember that..."
# still works either way because that is a tool, not this pass.
CLAUDE_CODE_MEMORY_EXTRACT = True
CLAUDE_CODE_MEMORY_MODEL = "haiku"

# Conversation continuity. Each turn resumes the previous Claude Code
# session; after this long idle, or this many turns, JARVIS starts fresh so
# the context (and old screenshots) does not grow forever.
CLAUDE_CODE_SESSION_IDLE_MIN = 10
CLAUDE_CODE_SESSION_MAX_TURNS = 20

# Hard ceiling on one turn, tool calls included.
CLAUDE_CODE_TIMEOUT_S = 180

# Scratch folder for the generated system prompt and MCP config. Gitignored;
# mcp.json holds a per-launch localhost token.
CLAUDE_CODE_WORKDIR = PROJECT_ROOT / ".claude_code"

# --------------------------------------------------------------------------
# Claude (API backend)
# --------------------------------------------------------------------------
CLAUDE_MODEL = "claude-sonnet-4-6"

# Replies are spoken aloud and capped at two sentences by the persona, so this
# only needs to be big enough that we never truncate mid-sentence. Small is
# also cheap insurance against a runaway response monologuing at you.
CLAUDE_MAX_TOKENS = 400

# Thinking off + effort low is the latency configuration. Sonnet 4.6 with
# thinking enabled spends 1-3 s reasoning before the first token, which blows
# the entire voice budget. Raise to effort "medium" if answers feel shallow;
# only enable thinking if you are willing to trade the snappiness for it.
CLAUDE_THINKING = "disabled"   # "disabled" | "adaptive"
CLAUDE_EFFORT = "low"          # low | medium | high | max

# How many past exchanges to keep. One turn = one user message plus one
# assistant reply, so this is 10 exchanges / 20 messages. Cleared on restart
# and when you say "reset".
HISTORY_TURNS = 10

# --------------------------------------------------------------------------
# Long-term memory
#
# What JARVIS remembers about you between sessions, as opposed to
# HISTORY_TURNS which is just the current conversation.
#
# PRIVACY: every fact in the profile is sent to Anthropic inside the system
# prompt on every request. It is stored as plain JSON at PROFILE_FILE -- open
# it and read exactly what is known, edit it, or delete the file. Say "forget
# that ..." to drop one fact, or run `python jarvis.py --forget-all` to wipe
# it. Set MEMORY_ENABLED = False to stop learning entirely; existing facts
# are still used until you clear them.
# --------------------------------------------------------------------------
MEMORY_ENABLED = True
PROFILE_FILE = PROJECT_ROOT / "profile.json"

# Model used for the background extraction pass. It is a small
# classification job, so a cheaper model is a reasonable swap here -- it
# never speaks to you and never sees a tool.
MEMORY_MODEL = CLAUDE_MODEL

# Hard caps. The profile rides in every request, so unbounded growth would
# quietly raise cost and latency on every single thing you say.
MEMORY_MAX_FACTS = 60
MEMORY_MAX_CHARS = 4000

# --------------------------------------------------------------------------
# Text to speech
#
# "edge"  -- Microsoft Edge's neural voices. Free, no API key, no account.
#            Genuine British neural speech. Costs ~440 ms before the first
#            word (measured: 413 ms network, 26 ms decode) and needs an
#            internet connection. This is the only online stage in JARVIS.
# "sapi5" -- pyttsx3 against local Windows voices. Instant and fully offline,
#            but this machine only has US voices (David, Zira, Mark) and they
#            sound robotic.
#
# If "edge" fails for any reason -- no network, service hiccup -- the speaker
# automatically falls back to sapi5 for that utterance rather than going
# silent, and says so once in the log.
# --------------------------------------------------------------------------
TTS_ENGINE = "edge"     # "edge" | "sapi5"

# British neural voices available from edge-tts:
#   en-GB-RyanNeural    male,   warm and even     <- default
#   en-GB-ThomasNeural  male,   drier and more clipped; the more butler-ish
#   en-GB-SoniaNeural   female, measured
#   en-GB-LibbyNeural   female, brighter
#   en-GB-MaisieNeural  female, youngest
TTS_EDGE_VOICE = "en-GB-RyanNeural"

# Speaking rate as a percentage offset.
#
# +10% originally felt sluggish, but that was the dead air between sentences
# rather than the voice itself. With the silence trimmed and synthesis
# pipelined, +22% turned out to be genuinely too quick. +14% is the settled
# pace: measurably faster than the original, unhurried enough to sound like a
# butler rather than a newsreader.
#
# Past roughly +35% the neural voice starts slurring consonants.
TTS_EDGE_RATE = "+14%"
TTS_EDGE_PITCH = "+0Hz"

# edge-tts bakes silence into the ends of every clip -- measured on this
# voice, roughly 0.21 s leading and 0.78 s TRAILING. Since each sentence is a
# separate clip, that silence lands at every sentence boundary: across a
# three-sentence reply it was 3.0 s of dead air on 4.7 s of speech. Trimming
# it is the single biggest thing that made replies feel snappy.
TTS_TRIM_SILENCE = True

# Amplitude below which a sample counts as silence, on the int16 scale.
#
# Was 200, which clipped 35-63 ms of real audio off the end of every clip.
# Speech does not stop abruptly -- final consonants fade out, and measured on
# this voice the last 50 ms of a sentence peaks around 60. 200 sat above that
# fade and cut it off mid-decay.
TTS_TRIM_THRESHOLD = 60

# Padding kept on each end of the detected speech.
TTS_TRIM_PAD_MS = 80

# Silence appended after every clip.
#
# This is not cosmetic. sounddevice's play() STOPS whatever is already
# playing, so starting the next sentence with zero slack discards whatever is
# still draining in the device buffer -- which chopped the end off the
# previous sentence. The tail guarantees that what gets discarded is silence.
#
# It also restores a natural beat between sentences: back-to-back clips with
# no gap at all ran together and sounded unnatural.
TTS_TAIL_SILENCE_MS = 90

# How many synthesized sentences may sit ready to play. Synthesis runs on its
# own thread, so sentence two is fetched while sentence one is speaking; this
# only bounds how far ahead it may run.
TTS_PREFETCH = 3

# Where JARVIS's own voice comes out. None follows the Windows default, so
# sending sound to the TV takes his voice with it.
#
# Set this to a device name substring -- "Arctis", "Kraken" -- to pin his
# voice to your headset while music, games and video play through whatever
# audio_output last switched to. Useful if the TV is in another room and you
# would otherwise stop being able to hear him. Run:
#     python jarvis.py --list-audio
TTS_OUTPUT_DEVICE = None

# --- sapi5 settings (used by the fallback, or if TTS_ENGINE = "sapi5") ---
# Words per minute. SAPI5's default is ~200, which sounds rushed for a butler.
TTS_RATE = 175
TTS_VOLUME = 1.0

# Substring match against installed SAPI5 voice names, case-insensitive.
# None = system default. `python jarvis.py --list-voices` shows what exists.
TTS_VOICE = None

# Minimum characters before a sentence fragment is flushed to TTS. Guards
# against shipping "Yes." as its own utterance and getting a stuttered,
# choppy delivery on short leading clauses.
TTS_MIN_SENTENCE_CHARS = 12

# --------------------------------------------------------------------------
# Applications JARVIS can launch (tools/open_app.py)
#
# Friendly name -> executable path, a bare command on PATH, or a list of
# [executable, arg, arg...] when the launcher needs arguments.
#
# The keys are what you say out loud. Matching is case-insensitive and
# tolerates partial names, so "open steam" and "launch Steam please" both
# resolve to "steam".
#
# YOU DO NOT NEED TO FILL THIS IN. Every app in your Start Menu, every
# Microsoft Store app and every Steam game is discovered automatically at
# startup -- see tools/_apps.py. This dict is only for OVERRIDES: an alias
# you prefer, or a launcher that needs arguments.
#
# Example of each:
#
#   "browser": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
#   "discord": [r"C:\Users\<you>\AppData\Local\Discord\Update.exe",
#               "--processStart", "Discord.exe"],
#
# (Discord installs into a version-stamped folder that changes on every
# auto-update, so Update.exe is the stable entry point. That is the kind of
# case this dict exists for.)
# --------------------------------------------------------------------------
APP_PATHS = {
    "file explorer": "explorer.exe",
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "task manager": "taskmgr.exe",
}

# Which browser opens URLs and videos. Must be a key in APP_PATHS. Set to
# None to use whatever Windows has registered as the default browser.
BROWSER = "chrome"

# --------------------------------------------------------------------------
# Multi-screen layouts (tools/screen_layout.py)
#
# A named set of pages, one per monitor, opened by one spoken phrase.
# Screens are ordered LEFT TO RIGHT, so entry 1 lands on the leftmost
# display. Monitor geometry is detected at runtime, including displays with
# negative coordinates or mismatched resolutions.
#
# The key is what you say out loud: "activate work mode".
#
# An entry is either a plain list of URLs, or a dict with "urls" and an
# optional "brief". A "brief" makes JARVIS research the topic and say
# something out loud once the pages are up, instead of opening them
# silently.
# --------------------------------------------------------------------------
SCREEN_PRESETS = {
    # Delete these and write your own -- they are only here to show the two
    # shapes an entry can take.
    "work mode": [
        "https://mail.google.com",
        "https://calendar.google.com",
        "https://github.com",
    ],
    "morning news": {
        "urls": [
            "https://www.bbc.co.uk/news",
            "https://www.cnbc.com/markets/",
            "https://news.ycombinator.com",
        ],
        "brief": (
            "Now use web_search to check what is actually happening today, "
            "then give a spoken briefing of at most three short sentences, "
            "one per screen. Lead with whatever is most consequential. Say "
            "nothing you did not find in the search results."
        ),
    },
}

# Maximize each window onto its screen after positioning it.
SCREEN_LAYOUT_MAXIMIZE = True

# How long to wait for a new browser window to appear before giving up on
# positioning it. Cold-start Chrome is much slower than a warm one.
SCREEN_WINDOW_TIMEOUT_S = 8.0

# Pause between launches. Chrome coalesces windows opened back to back,
# which would leave you with tabs in one window instead of three windows.
SCREEN_LAUNCH_GAP_S = 0.6

# --------------------------------------------------------------------------
# TVs / Roku (tools/tv.py)
#
# Roku control is plain HTTP on the local network -- no account, no API key,
# no cloud. Nothing about what you watch leaves the house.
#
# LEAVE THIS EMPTY unless you need to. Rokus are found automatically by
# network broadcast and identify themselves by the room name set on each
# ("Family room", "Bedroom"), which is what you say to address them. Addresses
# come from DHCP and move; discovery does not care.
#
# Only add entries here to pin an address or give a device your own name:
#
#   ROKU_DEVICES = {"living room": "192.168.1.50"}
#
# IMPORTANT, and the most common reason this appears not to work: "Control by
# mobile apps" is a PER-DEVICE Roku setting. On EACH Roku go to Settings,
# System, Advanced system settings, Control by mobile apps, Network access,
# and set it to Permissive. Until you do, that device answers read-only
# queries and refuses commands -- JARVIS will tell you so rather than
# failing silently.
# --------------------------------------------------------------------------
ROKU_DEVICES = {}

# Which TV "play it on the TV" means when no room is named. Empty string
# picks whichever Roku is already awake.
ROKU_DEFAULT = ""

# Discovery binds to this local address so the search goes out over the LAN.
# None auto-detects by asking the routing table, which is almost always
# right. Set it explicitly only if you run a VPN that captures the default
# route and discovery comes back empty.
ROKU_LAN_IP = None

ROKU_TIMEOUT_S = 8.0

# --------------------------------------------------------------------------
# Audio output switching (tools/audio_output.py)
#
# Spoken name -> a substring of the Windows playback device name. Run
#
#     python jarvis.py --list-audio
#
# to see yours, then map the words you actually use. For example, if the list
# shows "LG TV (NVIDIA High Definition Audio)" and "Speakers (Arctis 7)":
#
#   AUDIO_ALIASES = {"tv": "LG TV", "headset": "Arctis"}
#
# The setup wizard fills this in for you on first run.
#
# BLUETOOTH: a Bluetooth speaker is just another playback device once
# Windows has connected it, so it needs no special support -- pair it in
# Windows Settings, Bluetooth and devices, Add device, then add an alias for
# it here. Pairing itself is interactive (discovery, PIN confirmation) and
# stays a one-time manual job.
# --------------------------------------------------------------------------
AUDIO_ALIASES = {}

# --------------------------------------------------------------------------
# Screen vision (tools/look_at_screen.py)
#
# PRIVACY: a screenshot captures whatever happens to be on that screen at
# that moment -- passwords, messages, client files -- and it is sent to
# Anthropic. Nothing is captured unless you ask him to look, so asking IS the
# consent, but it is worth knowing that "what's on my screen" is not a local
# operation.
# --------------------------------------------------------------------------
# Long edge in pixels. 1568 is the size the API works at internally, so
# anything larger is uploaded and then discarded. Drop to 1024 for roughly
# half the tokens if you mostly want the gist rather than fine print.
SCREENSHOT_MAX_EDGE = 1568

# zlib level for the PNG. 9 costs about a second per screen; 6 is roughly
# three times faster for a few percent more bytes, which is the right trade
# when the user is waiting to hear an answer.
SCREENSHOT_PNG_LEVEL = 6

# Set to a Path to keep a copy of every capture on disk, for debugging what
# he actually saw. None writes nothing.
SCREENSHOT_SAVE_DIR = None

# Strip screenshots out of the conversation history once the turn is done.
#
# Leave this True. Images stay in the message list otherwise, and with
# HISTORY_TURNS at 10 that means re-uploading the same ~1,800-token
# screenshot on every subsequent request for the next ten exchanges.
SCREENSHOT_STRIP_FROM_HISTORY = True

# --------------------------------------------------------------------------
# Phone access (web.py)
#
# A small page served on the LAN so you can use JARVIS from your phone.
# Typed commands go onto the same queue the desktop text box uses, so they
# run through the identical agent, tools and memory.
#
# SECURITY: this is a listening socket that runs commands on this PC. Every
# request needs the token, and connections from outside a private address
# range are refused outright. The token is generated once into .web_token;
# set JARVIS_WEB_TOKEN in .env to pin your own instead.
#
# Your LAN address comes from DHCP and can move, so JARVIS prints the current
# URL at startup rather than assuming. Reserve the address in the TP-Link
# admin if you want the bookmark to stay valid forever.
# --------------------------------------------------------------------------
WEB_ENABLED = True
WEB_PORT = 8080
WEB_TOKEN = os.getenv("JARVIS_WEB_TOKEN", "")

# How many transcript lines the phone can scroll back through.
WEB_LOG_LINES = 200

# --------------------------------------------------------------------------
# Proactive download announcements (watcher.py)
#
# JARVIS speaks unprompted when a download starts or finishes. Nothing is
# ever spoken while the microphone is open -- announcements are held until
# the mic closes, because audio played during LISTENING gets recorded and
# transcribed as though you had said it.
# --------------------------------------------------------------------------
DOWNLOAD_WATCH_ENABLED = True

DOWNLOAD_FOLDERS = [
    Path.home() / "Downloads",
]

# Steam stages downloads here; the folder appearing and vanishing brackets
# the download, and the game's real name comes from its .acf manifest.
DOWNLOAD_WATCH_STEAM = True
STEAM_DOWNLOADING_DIR = r"C:\Program Files (x86)\Steam\steamapps\downloading"

# How often to look. Lower catches fast downloads mid-flight but wakes the
# thread more often; 2 seconds is unnoticeable either way.
DOWNLOAD_POLL_S = 2.0

DOWNLOAD_ANNOUNCE_START = True
DOWNLOAD_ANNOUNCE_FINISH = True

# More than this many events at once gets summarised into a single sentence
# instead of read out individually. Saving a folder of images should not
# cost you twelve spoken announcements.
DOWNLOAD_BATCH_THRESHOLD = 3

# --------------------------------------------------------------------------
# Saved playlists (tools/play_playlist.py)
#
# Each entry can name the Google account it belongs to. JARVIS opens it in
# the Chrome profile signed into that account, so a playlist on a secondary
# account plays under that account rather than whichever one Chrome happens
# to have open.
#
# The email -> Chrome profile mapping is read live from Chrome, so nothing
# here needs updating when you add or remove a Google account. Run
#
#     python jarvis.py --list-accounts
#
# to see which accounts Chrome has profiles for.
#
# Omit "account" to use whichever profile Chrome opens by default.
# --------------------------------------------------------------------------
PLAYLISTS = {
    # "my playlist": {
    #     "url": "https://www.youtube.com/watch?v=...&list=...",
    #     "account": "you@gmail.com",   # optional
    # },
}

# --------------------------------------------------------------------------
# Tool behaviour
# --------------------------------------------------------------------------
# take_note appends here, creating the file on first use.
NOTES_FILE = PROJECT_ROOT / "notes.md"

# Upper bound on set_timer, so a misheard "twenty" cannot schedule a thread
# for twenty hours.
MAX_TIMER_SECONDS = 6 * 60 * 60

# Seconds to wait for YouTube to answer when resolving a video to play.
# On timeout play_video falls back to opening the search results page.
VIDEO_LOOKUP_TIMEOUT_S = 5.0

# --------------------------------------------------------------------------
# Discord
#
# Messages are sent by driving the desktop client, so they genuinely come
# from you. That means synthetic keystrokes and real waits: the delays below
# are how long Discord's UI is given to catch up. If messages land in the
# wrong place or come out truncated, these are too short.
# --------------------------------------------------------------------------
# Between individual UI steps (focus, keypress, paste).
DISCORD_UI_DELAY_S = 0.35

# After typing into the quick switcher, and after opening the conversation.
# Longer because Discord filters results over the network on a cold cache.
DISCORD_SEARCH_DELAY_S = 0.9

# How long to let the target application actually consume the clipboard
# after Ctrl+V is sent. Ctrl+V is asynchronous: touching the clipboard again
# before Discord has read it makes it paste the PREVIOUS contents instead --
# i.e. sends someone the last thing you copied. Do not lower this.
DISCORD_PASTE_SETTLE_S = 0.6

# A staged message older than this will not send. Stops a stray "yes"
# minutes later from firing something you have forgotten about.
DISCORD_STAGE_TIMEOUT_S = 120.0


# --------------------------------------------------------------------------
# User overrides (settings.json)
#
# Everything above is a DEFAULT. The setup wizard writes your answers to
# settings.json, and they are applied here, on top.
#
# The split exists so upgrading is painless: pull a new version of this repo
# and your settings survive, because they were never in this file. Editing
# config.py directly still works and is fine -- just be aware that a value
# also present in settings.json will win.
#
# Only UPPERCASE names are applied, so nothing else in this module can be
# clobbered by a malformed file. A broken settings.json is reported and
# ignored rather than stopping JARVIS from starting.
# --------------------------------------------------------------------------
SETTINGS_FILE = PROJECT_ROOT / "settings.json"


def _apply_user_settings() -> None:
    if not SETTINGS_FILE.exists():
        return
    import json

    try:
        overrides = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[config] ignoring settings.json: {exc}")
        return

    for key, value in overrides.items():
        if key.isupper() and key in globals():
            globals()[key] = value


_apply_user_settings()

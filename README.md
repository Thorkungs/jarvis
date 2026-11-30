# JARVIS

A local, always-listening voice assistant for Windows. Say **"Jarvis"**, give it
a command, and it does the thing and answers in a dry British voice.

The wake word, speech recognition and the fallback voice all run on your own
machine. To reach Claude you need either an Anthropic API key, or your own
Claude subscription through Claude Code.

```
you     Jarvis... open Steam and set a timer for twenty minutes.
jarvis  Steam is open and your twenty minute timer is running, sir.

you     What's on my middle screen?
jarvis  Chrome, sir, on a property listing — and a Python traceback
        behind it about a missing module.

you     Play my playlist on the TV.
jarvis  Done, sir. Sound's on the TV and your playlist is running.
```

---

## Setup

Requires **Python 3.13** on Windows. Not 3.14 — `webrtcvad` has no wheel for it
and there is no compiler fallback that works.

```bash
git clone https://github.com/YOUR-USERNAME/jarvis.git
cd jarvis
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python setup.py
```

`setup.py` asks how to reach Claude, a few questions so it knows who you are,
and which optional features you want. About a minute.

### API key or Claude subscription

| | API key | Claude subscription |
|---|---|---|
| Billing | Pay per token | Counts against your Pro/Max plan limits |
| Setup | Paste a key | Install Claude Code, run `claude` once, log in |
| Speed | Fastest first word | About a second slower per reply (CLI startup) |

With the subscription option, every turn runs your own `claude` CLI in print
mode. JARVIS's tools are handed to it over a local MCP server bound to
`127.0.0.1` with a per-launch token, and Claude Code's shell and file editing
tools are switched off, so a misheard command can only reach JARVIS's own
tools. It is meant for personal use on your own machine. Switch any time with
`python jarvis.py --setup`, or set `CLAUDE_BACKEND` in `settings.json`.

```bash
python ui.py            # the desktop window
python jarvis.py        # voice, in the terminal
python jarvis.py --text # type instead of talking
```

Then say **"Jarvis"**, pause briefly, and give it a command. The pause matters —
running the wake word into the command scores badly.

Worth doing once:

```bash
python jarvis.py --calibrate
```

It records you saying "Jarvis" a few times, then records you talking normally,
and computes the detection threshold that separates the two. Tuning this by
guesswork does not work; every microphone and room is different.

---

## What it can do

| | |
|---|---|
| **Launch anything** | Every Start Menu app, Store app and Steam game, discovered at startup. No list to maintain |
| **See your screen** | *"What's this error?"* — screenshots a monitor you name and reads it |
| **Control TVs** | Rokus on your network: launch apps, play a video, work the remote |
| **Move sound around** | Switch output to a TV, headset or Bluetooth speaker mid-sentence |
| **Multi-screen layouts** | One phrase opens a different page on each monitor |
| **Play things** | YouTube by search, saved playlists, under a specific Google account |
| **Send Discord messages** | Types as *you*, reads it back, waits for your yes |
| **Remember you** | Learns durable facts across sessions; inspectable and erasable |
| **Timers and notes** | Background timers that announce themselves |
| **Answer questions** | Web search, spoken in two sentences |
| **Tell you things** | Announces downloads starting and finishing, unprompted |
| **Work from your phone** | A page on your LAN, same assistant |

Adding a capability is one file in `tools/` exporting a schema and a `run()`.
The registry finds it at startup — no wiring, no registration.

---

## How it works

```
IDLE ──"Jarvis"──> LISTENING ──silence──> THINKING ──> SPEAKING ──> FOLLOW-UP
 ^                                            │                        │
 └────────────────── 8s of quiet ─────────────┴────── you reply ───────┘
```

| Stage | What runs |
|---|---|
| Wake word | `openwakeword`, local ONNX, no account |
| Endpointing | `webrtcvad` decides when you stopped talking |
| Speech to text | `faster-whisper` `small.en`, local, on CPU |
| Reasoning | Claude, streaming, with tool use (API, or Claude Code over MCP) |
| Speech | Microsoft Edge neural voices, or local Windows voices offline |

Replies are streamed sentence by sentence, so speech starts before Claude has
finished thinking. Synthesis and playback run on separate threads, so the next
sentence is ready the instant the current one ends.

After a reply it keeps listening for eight seconds, so a conversation only
needs the wake word once.

---

## Privacy

Worth being precise about, since it listens all the time.

**Stays on your machine.** The wake word — audio is scored locally and
discarded, nothing is transmitted until it fires. Speech recognition, all
device and app control, timers, notes.

**Leaves your machine.** What you say after the wake word, as text, to
Anthropic. Your profile, in the system prompt on every request. Screenshots,
when you ask it to look. The text of replies, to Microsoft, if you use the
neural voice — turn it off with `TTS_ENGINE = "sapi5"`.

**Off by default:** Discord messaging and phone access, because both reach
outside this machine. A disabled tool is not registered at all, so Claude never
learns it exists.

```bash
python jarvis.py --memory      # everything it knows about you
python jarvis.py --forget-all  # erase it
```

`profile.json`, `settings.json`, `.env`, `.web_token` and `notes.md` are all
gitignored. Nothing personal ships with the repo.

---

## Configuration

`config.py` holds the defaults, every one commented with what it does and why
it is set there. `settings.json` holds your answers and is applied on top, so
pulling a new version never overwrites your setup.

```bash
python jarvis.py --setup          # re-run the wizard
python jarvis.py --list-devices   # microphones
python jarvis.py --list-audio     # speakers
python jarvis.py --list-voices    # available voices
python jarvis.py --list-apps      # what it found it can launch
python jarvis.py --list-accounts  # Chrome profiles and their Google accounts
python jarvis.py --reindex        # rescan after installing something
```

Desktop and Start Menu shortcuts:

```powershell
powershell -ExecutionPolicy Bypass -File install_shortcut.ps1
```

Add `-Startup` to launch at login. The icon is generated by `make_icon.py` —
numpy draws it, zlib encodes the PNG, no image library involved.

---

## Troubleshooting

**Wake word does not fire, or fires constantly.** Run `--calibrate`. If it still
misbehaves, a headset microphone is dramatically better than one built into a
monitor or webcam — those pick up the whole room.

**It cuts you off mid-sentence.** Raise `SILENCE_MS`. It is how long you may
pause before it decides you have finished.

**Roku commands are refused.** *Control by mobile apps* is a **per-device**
setting. On each Roku: Settings → System → Advanced system settings → Control by
mobile apps → Network access → **Permissive**.

**Phone page will not load.** Check the URL JARVIS prints at startup — your LAN
address may have moved. If you run a VPN, try it off; some configs block LAN
traffic.

**`pip install` fails on `webrtcvad`.** You are on Python 3.14. Use 3.13.

---

## Licence

MIT. See [LICENSE](LICENSE).

Built with [Claude Code](https://claude.com/claude-code).

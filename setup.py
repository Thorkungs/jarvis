"""First-run setup. Connects Claude, learns who you are, turns on what you want.

    python setup.py

Runs automatically the first time you start JARVIS. Safe to re-run at any
point -- it shows your current answers and lets you keep them by pressing
Enter.

Everything it writes:

    .env            your Anthropic API key, if you use one, and nothing else
    settings.json   feature toggles and device names
    profile.json    what JARVIS knows about you

All three are gitignored. None of them ever leave your machine except the
profile, which rides in the system prompt so Claude knows who it is talking
to -- and that is your call, made here, and reversible with --forget-all.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent
ENV = ROOT / ".env"
SETTINGS = ROOT / "settings.json"

C_DIM, C_CYAN, C_BOLD, C_OFF = "\033[2m", "\033[36m", "\033[1m", "\033[0m"


def banner(text: str) -> None:
    print(f"\n{C_CYAN}{'─' * 68}\n  {text}\n{'─' * 68}{C_OFF}")


def ask(prompt: str, default: str = "") -> str:
    hint = f" {C_DIM}[{default}]{C_OFF}" if default else ""
    try:
        answer = input(f"  {prompt}{hint}\n  > ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n\n  Cancelled. Nothing was saved.")
        sys.exit(1)
    return answer or default


def yes(prompt: str, default: bool = True) -> bool:
    suffix = "Y/n" if default else "y/N"
    while True:
        answer = ask(f"{prompt} ({suffix})").lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


def load_settings() -> dict:
    if SETTINGS.exists():
        try:
            return json.loads(SETTINGS.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {}


def save_settings(settings: dict) -> None:
    SETTINGS.write_text(json.dumps(settings, indent=2), encoding="utf-8")


# -- 1. Claude --------------------------------------------------------------

def step_brain() -> bool:
    banner("1 of 4   How JARVIS reaches Claude")
    print("  JARVIS uses Claude for everything it says and decides. Speech")
    print("  recognition and the wake word both run locally. Pick one:\n")
    print("  1. Anthropic API key   -- pay per use. Fastest replies.")
    print("  2. Claude subscription -- uses your own Claude Code login, so it")
    print("     counts against your Pro/Max plan limits. No key needed, about")
    print("     a second slower per reply.\n")

    current = load_settings().get("CLAUDE_BACKEND", "api")
    choice = ask("Which? (1/2)", "2" if current == "claude_code" else "1")
    settings = load_settings()
    if choice.strip() == "2":
        if not step_claude_code():
            return False
        settings["CLAUDE_BACKEND"] = "claude_code"
        save_settings(settings)
        return True

    settings["CLAUDE_BACKEND"] = "api"
    save_settings(settings)
    return step_api_key()


def step_claude_code() -> bool:
    sys.path.insert(0, str(ROOT))
    from brain import claude_code

    try:
        exe = claude_code.find_claude()
    except RuntimeError:
        print("\n  Claude Code is not installed. In PowerShell run:\n")
        print(f"    {C_CYAN}irm https://claude.ai/install.ps1 | iex{C_OFF}\n")
        print("  then run `claude` once, log in with your Claude account, and")
        print("  re-run this setup.")
        return False

    print(f"\n  Found Claude Code at {C_DIM}{exe}{C_OFF}")
    print("  Checking you are logged in...", end="", flush=True)
    try:
        reply = claude_code.complete("Reply with exactly: ok", timeout=120)
        if "ok" not in reply.lower():
            raise RuntimeError(reply[:110])
        print(f" {C_CYAN}works.{C_OFF}")
        return True
    except Exception as exc:
        print(f"\n  Could not verify: {str(exc)[:110]}")
        print("  Run `claude` in a terminal and log in, then try again.")
        return yes("  Use it anyway?", default=False)


def step_api_key() -> bool:
    print(f"\n  Get a key at {C_CYAN}https://console.anthropic.com/settings/keys{C_OFF}\n")

    existing = ""
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if line.startswith("ANTHROPIC_API_KEY="):
                existing = line.split("=", 1)[1].strip()

    if existing:
        print(f"  A key is already saved ({existing[:14]}...{existing[-4:]}).")
        if not yes("  Replace it?", default=False):
            return True

    key = ask("Paste your API key (starts with sk-ant-)")
    if not key:
        print("\n  No key given. JARVIS cannot run without one.")
        return False
    if not key.startswith("sk-ant-"):
        print(f"\n  {C_DIM}That does not look like an Anthropic key, but saving "
              f"it anyway.{C_OFF}")

    print("\n  Checking it works...", end="", flush=True)
    try:
        import anthropic

        anthropic.Anthropic(api_key=key).messages.create(
            model="claude-sonnet-4-6", max_tokens=8,
            messages=[{"role": "user", "content": "Reply with: ok"}])
        print(f" {C_CYAN}works.{C_OFF}")
    except Exception as exc:
        print(f"\n  Could not verify: {str(exc)[:110]}")
        if not yes("  Save it anyway?", default=True):
            return False

    lines = []
    if ENV.exists():
        lines = [ln for ln in ENV.read_text(encoding="utf-8").splitlines()
                 if not ln.startswith("ANTHROPIC_API_KEY=")]
    lines.insert(0, f"ANTHROPIC_API_KEY={key}")
    ENV.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    print(f"  Saved to {C_DIM}.env{C_OFF} (gitignored).")
    return True


# -- 2. Who you are ---------------------------------------------------------

# Facts are stored in the third person, because that is how they read back to
# Claude inside the system prompt. Answers are wrapped in a template rather
# than stored raw, or "I run a bakery" ends up in a profile written about you.
QUESTIONS = [
    ("What should I call you?", "identity",
     "His name is {}", True),
    ("What do you do? (job, studies, whatever fills your day)", "identity",
     "What he does: {}", False),
    ("Roughly where are you? (city or timezone -- helps with times and weather)",
     "identity", "Is based in {}", False),
    ("What do you spend your free time on?", "preferences",
     "In his free time: {}", False),
    ("Anything else worth knowing about you?", "identity",
     "Also worth knowing: {}", False),
]


def step_profile() -> None:
    banner("2 of 4   Who you are")
    print("  JARVIS keeps a small profile so he does not have to ask twice.")
    print("  Answer what you like and press Enter to skip the rest -- he also")
    print("  learns from conversation as you go.\n")
    print(f"  {C_DIM}This is stored in profile.json and is sent to Anthropic")
    print(f"  inside the system prompt. Review it any time with")
    print(f"  `python jarvis.py --memory`, erase it with --forget-all.{C_OFF}\n")

    sys.path.insert(0, str(ROOT))
    from brain.memory import profile

    name = ""
    for question, category, template, is_name in QUESTIONS:
        answer = ask(question)
        if not answer:
            continue
        if is_name:
            name = answer
        profile.add(template.format(answer), category, source="explicit")

    if name:
        settings = load_settings()
        settings["USER_NAME"] = name
        save_settings(settings)

    print(f"\n  {profile.summary()}.")

    banner("      How he should talk to you")
    print("  JARVIS is a dry, understated British butler by default, and")
    print("  addresses you as \"sir\".\n")
    address = ask("How should he address you? (blank keeps \"sir\")")
    if address:
        settings = load_settings()
        settings["ADDRESS_AS"] = address
        save_settings(settings)


# -- 3. Voice ---------------------------------------------------------------

def step_voice(settings: dict) -> None:
    banner("3 of 4   Voice")
    print("  1. British neural voice  -- sounds like a person. Free, no extra")
    print("     account, but each reply makes a short web request.")
    print("  2. Local Windows voice   -- instant and fully offline, but")
    print("     robotic, and you only get the voices Windows ships with.\n")

    choice = ask("Which? (1/2)", "1")
    if choice.strip() == "2":
        settings["TTS_ENGINE"] = "sapi5"
        print("  Using local voices.")
        return

    settings["TTS_ENGINE"] = "edge"
    print("\n  British neural voices:")
    voices = [
        ("en-GB-RyanNeural", "male, warm and even"),
        ("en-GB-ThomasNeural", "male, drier and more clipped -- most butler-ish"),
        ("en-GB-SoniaNeural", "female, measured"),
        ("en-GB-LibbyNeural", "female, brighter"),
        ("en-GB-MaisieNeural", "female, youngest"),
    ]
    for i, (voice, description) in enumerate(voices, 1):
        print(f"    {i}. {voice:<22} {description}")
    pick = ask("\n  Which voice? (1-5)", "1")
    try:
        settings["TTS_EDGE_VOICE"] = voices[int(pick) - 1][0]
    except (ValueError, IndexError):
        settings["TTS_EDGE_VOICE"] = voices[0][0]
    print(f"  Using {settings['TTS_EDGE_VOICE']}.")


# -- 4. Optional features ---------------------------------------------------

def step_features(settings: dict) -> None:
    banner("4 of 4   Optional features")
    print("  All of these are off-by-default where they touch something\n"
          "  sensitive. Say no to anything you are unsure about -- you can\n"
          "  turn it on later in settings.json.\n")

    settings["SCREENSHOT_ENABLED"] = yes(
        "Let JARVIS SEE YOUR SCREEN when you ask?\n"
        "    \"what's this error?\" -- sends a screenshot to Anthropic, only\n"
        "    when you ask him to look.", True)

    settings["DOWNLOAD_WATCH_ENABLED"] = yes(
        "\n  Announce DOWNLOADS starting and finishing?\n"
        "    Speaks up on its own. Entirely local.", True)

    settings["WEB_ENABLED"] = yes(
        "\n  Enable PHONE ACCESS?\n"
        "    Serves a page on your home network so you can use JARVIS from\n"
        "    your phone. Protected by a token, but it is a listening socket\n"
        "    that runs commands on this PC.", False)

    settings["DISCORD_ENABLED"] = yes(
        "\n  Enable DISCORD MESSAGING?\n"
        "    Sends messages as you by driving the desktop app. Always reads\n"
        "    the message back and waits for your yes before sending.", False)

    # --- devices found on this machine and network ---
    banner("      Devices")
    print("  Looking around...\n")
    sys.path.insert(0, str(ROOT))

    try:
        from tools import _audio_out

        outputs = _audio_out.devices()
        if outputs:
            print("  Sound can come out of:")
            for device in outputs:
                mark = "  (current)" if device["default"] else ""
                print(f"    {device['name']}{mark}")
            print("\n  Give the ones you use a name you would say out loud.")
            aliases = {}
            for label in ("tv", "headset", "speaker"):
                match = ask(f"  Part of the device name for '{label}' "
                            f"(blank to skip)")
                if match:
                    aliases[label] = match
            if aliases:
                settings["AUDIO_ALIASES"] = aliases
    except Exception as exc:
        print(f"  Could not list audio devices: {str(exc)[:70]}")

    print()
    if yes("  Look for Roku TVs on your network? (takes a few seconds)", True):
        try:
            from tools import _roku

            found = _roku.devices(force=True)
            if found:
                print(f"\n  Found {len(found)}:")
                for device in found.values():
                    print(f"    {device['label']:<18} {device['ip']:<15} "
                          f"{device['model']}")
                print(f"\n  {C_DIM}If commands are refused, set Control by "
                      f"mobile apps to Permissive")
                print(f"  on EACH device: Settings > System > Advanced system "
                      f"settings.{C_OFF}")
                default = ask("\n  Which is your main TV? (blank = whichever "
                              "is awake)")
                if default:
                    settings["ROKU_DEFAULT"] = default
            else:
                print("  None found. Discovery runs again every start.")
        except Exception as exc:
            print(f"  Roku discovery failed: {str(exc)[:70]}")

    print(f"\n  {C_DIM}Bluetooth speakers need no setup here -- pair one in")
    print(f"  Windows Settings > Bluetooth & devices, then add it as an audio")
    print(f"  alias above and JARVIS can switch to it by name.{C_OFF}")


# -- entry point ------------------------------------------------------------

def run() -> bool:
    print(f"""
{C_CYAN}{C_BOLD}
     ██  █████  ██████  ██    ██ ██ ███████
     ██ ██   ██ ██   ██ ██    ██ ██ ██
     ██ ███████ ██████  ██    ██ ██ ███████
██   ██ ██   ██ ██   ██  ██  ██  ██      ██
 █████  ██   ██ ██   ██   ████   ██ ███████
{C_OFF}
  A local voice assistant. Four short steps.
""")

    if not step_brain():
        return False

    settings = load_settings()
    step_profile()
    settings = load_settings()          # profile step may have written to it
    step_voice(settings)
    step_features(settings)
    settings["SETUP_COMPLETE"] = True
    save_settings(settings)

    banner("Done")
    print("  Start JARVIS with:\n")
    print(f"    {C_CYAN}python jarvis.py{C_OFF}          voice, in the terminal")
    print(f"    {C_CYAN}python ui.py{C_OFF}              the desktop window")
    print(f"    {C_CYAN}python jarvis.py --text{C_OFF}   type instead of talking\n")
    print(f"  Then say {C_BOLD}\"Jarvis\"{C_OFF}, pause, and give it a command.\n")
    print(f"  {C_DIM}Worth doing once: python jarvis.py --calibrate")
    print(f"  It measures the wake word on your voice and microphone.{C_OFF}\n")
    return True


def is_complete() -> bool:
    """Has setup been run? Used to trigger the wizard on first start."""
    if load_settings().get("CLAUDE_BACKEND") == "claude_code":
        return True
    if not ENV.exists():
        return False
    env = ENV.read_text(encoding="utf-8")
    return "ANTHROPIC_API_KEY=sk" in env or "JARVIS_BACKEND=claude_code" in env


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

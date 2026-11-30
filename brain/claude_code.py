"""The Claude Code brain: same job as agent.ApiAgent, billed to your Claude plan.

Instead of calling the Anthropic API with a key, each turn runs the `claude`
CLI in print mode. Claude Code is logged in with your Claude account, so the
usage comes out of your Pro/Max plan limits (the same pool as the Claude app)
rather than API credits.

The public surface matches ApiAgent exactly -- respond(), reset(),
first_token_ms -- so jarvis.py, the UI and the phone page do not know or care
which brain is running.

How a turn works:
  1. The persona + profile are written to .claude_code/system.md.
  2. `claude -p --output-format stream-json --include-partial-messages` runs,
     with the user's words on stdin and our tools attached over MCP
     (see tool_bridge.py).
  3. Text deltas are cut into sentences and handed to TTS as they finish,
     just like the API path, so speech still starts early.
  4. Tool calls arrive from Claude Code over MCP and are executed on THIS
     thread, then answered.
  5. The session id is kept so the next turn resumes the same conversation.

The trade-off versus the API: each turn pays the CLI's startup time, roughly
one to two seconds on Windows, before the first token.
"""

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time

import config
from brain import memory, persona
from brain.agent import _dedupe_key, split_sentences
from brain.tool_bridge import SERVER_NAME, get_bridge, run_tool

# Appended to the persona. Claude Code's tool names are prefixed, and its
# built-in web search is called WebSearch rather than web_search.
_RUNTIME_NOTE = """

Your tools are prefixed mcp__jarvis__ (open_app, set_timer, look_at_screen \
and so on). Use WebSearch for anything that needs current information from \
the internet. You are running on {user}'s Windows PC."""

# Built-in Claude Code tools JARVIS must never use. Voice is a lossy input:
# a misheard sentence must not be able to run shell commands or edit files.
_BLOCKED_BUILTINS = (
    "Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Task",
    "KillShell", "BashOutput",
)

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_claude() -> str:
    """Locate the claude executable, or explain how to install it."""
    configured = config.CLAUDE_CODE_PATH
    if configured and os.path.exists(configured):
        return configured

    found = shutil.which(configured or "claude")
    if found:
        return found

    # The native Windows installer puts it here and does not always manage
    # to add it to PATH for already-running programs.
    native = os.path.expanduser(r"~\.local\bin\claude.exe")
    if os.path.exists(native):
        return native

    raise RuntimeError(
        "Claude Code is not installed. In PowerShell run: "
        "irm https://claude.ai/install.ps1 | iex   then run `claude` once "
        "and log in with your Claude account."
    )


_help_cache: dict[str, str] = {}


def _supports(exe: str, flag: str) -> bool:
    """Does this installed claude know `flag`? Older versions lack some.

    Checked against `claude --help` once per launch rather than assumed, so
    an out-of-date install degrades gracefully instead of failing every turn
    with "unknown option".
    """
    if exe not in _help_cache:
        try:
            _help_cache[exe] = subprocess.run(
                [exe, "--help"], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=30,
                env=_child_env(), creationflags=_CREATE_NO_WINDOW,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            _help_cache[exe] = ""
    return flag in _help_cache[exe]


def _child_env() -> dict:
    """Environment for the claude process, with API credentials removed.

    load_dotenv() puts ANTHROPIC_API_KEY into this process's environment. If
    the child inherited it, Claude Code would bill the API key instead of
    your subscription -- the exact thing this backend exists to avoid.
    """
    env = os.environ.copy()
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(key, None)
    return env


def _workdir():
    path = config.CLAUDE_CODE_WORKDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def complete(prompt: str, model: str | None = None, timeout: float = 90) -> str:
    """One-shot, tool-less Claude call on the subscription. Used by memory.py."""
    workdir = _workdir()
    system_file = workdir / "oneshot_system.md"
    system_file.write_text(
        "Answer exactly as instructed. Output only what is asked for.",
        encoding="utf-8",
    )
    empty_mcp = workdir / "no_mcp.json"
    if not empty_mcp.exists():
        empty_mcp.write_text('{"mcpServers": {}}', encoding="utf-8")

    exe = find_claude()
    cmd = [
        exe, "-p",
        "--output-format", "text",
        "--model", model or config.CLAUDE_CODE_MEMORY_MODEL,
        "--system-prompt-file", str(system_file),
        "--mcp-config", str(empty_mcp), "--strict-mcp-config",
        "--disallowedTools", ",".join(_BLOCKED_BUILTINS + ("WebSearch", "WebFetch")),
    ]
    if _supports(exe, "--tools <"):
        cmd += ["--tools", ""]
    if _supports(exe, "--no-session-persistence"):
        # Do not litter `claude --resume` with a session per memory pass.
        cmd.append("--no-session-persistence")
    result = subprocess.run(
        cmd, input=prompt, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
        cwd=workdir, env=_child_env(), creationflags=_CREATE_NO_WINDOW,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip()[:300])
    return result.stdout.strip()


class ClaudeCodeAgent:
    """Drop-in replacement for ApiAgent that runs on the Claude Code CLI."""

    def __init__(self, user: str = ""):
        self.user = user
        self.exe = find_claude()
        self.bridge = get_bridge()
        self.workdir = _workdir()
        self.system_file = self.workdir / "system.md"
        self.mcp_file = self.workdir / "mcp.json"
        # The bridge token changes every launch, so rewrite this each start.
        self.mcp_file.write_text(json.dumps(self.bridge.mcp_config(), indent=2),
                                 encoding="utf-8")
        self.session_id: str | None = None
        self.turns = 0
        self.last_turn_at = 0.0
        self.first_token_ms = None

    def reset(self) -> None:
        """Forget the conversation. The next turn starts a fresh session."""
        self.session_id = None
        self.turns = 0

    def _maybe_expire(self) -> None:
        """Start a fresh session after a long gap or a long conversation.

        This stands in for the API path's HISTORY_TURNS trim. A resumed
        session keeps everything, including old screenshots, so letting it
        grow forever would make every turn slower and burn plan usage.
        """
        idle = time.time() - self.last_turn_at
        if self.session_id and (
            idle > config.CLAUDE_CODE_SESSION_IDLE_MIN * 60
            or self.turns >= config.CLAUDE_CODE_SESSION_MAX_TURNS
        ):
            self.reset()

    def _command(self) -> list[str]:
        allowed = [f"mcp__{SERVER_NAME}", "WebSearch", "WebFetch"]
        cmd = [
            self.exe, "-p",
            "--output-format", "stream-json",
            "--verbose",                      # required for stream-json
            "--include-partial-messages",     # token deltas for early TTS
            "--model", config.CLAUDE_CODE_MODEL,
            "--system-prompt-file", str(self.system_file),
            "--mcp-config", str(self.mcp_file), "--strict-mcp-config",
            "--allowedTools", ",".join(allowed),
            "--disallowedTools", ",".join(_BLOCKED_BUILTINS),
        ]
        if _supports(self.exe, "--tools <"):
            # Only these built-ins exist at all; everything else is gone.
            cmd += ["--tools", "WebSearch,WebFetch"]
        if _supports(self.exe, "--system-prompt-snapshot"):
            # Without this a resumed session replays the FIRST turn's system
            # prompt, so facts learned mid-conversation would be ignored.
            cmd += ["--system-prompt-snapshot", "off"]
        if self.session_id:
            cmd += ["--resume", self.session_id]
        return cmd

    def respond(self, text: str, on_sentence=None, emit=None) -> str:
        self._maybe_expire()

        # Rebuilt every turn so freshly learned facts apply immediately.
        system = persona.build(self.user, memory.profile.to_prompt())
        system += _RUNTIME_NOTE.format(user=self.user or config.USER_NAME or "the user")
        self.system_file.write_text(system, encoding="utf-8")

        events: queue.Queue = queue.Queue()
        parts: list[str] = []
        spoken: set[str] = set()
        stderr_lines: list[str] = []
        t0 = time.monotonic()
        self.first_token_ms = None

        def emit_sentence(sentence: str) -> None:
            key = _dedupe_key(sentence)
            if not key or key in spoken:
                return
            spoken.add(key)
            parts.append(sentence)
            if on_sentence:
                on_sentence(sentence)

        proc = subprocess.Popen(
            self._command(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            cwd=self.workdir, env=_child_env(), creationflags=_CREATE_NO_WINDOW,
        )

        def pump_stdout():
            for line in proc.stdout:
                events.put(("line", line))
            events.put(("eof", None))

        def pump_stderr():
            for line in proc.stderr:
                stderr_lines.append(line.rstrip())

        threading.Thread(target=pump_stdout, daemon=True).start()
        threading.Thread(target=pump_stderr, daemon=True).start()

        try:
            proc.stdin.write(text)
            proc.stdin.close()
        except OSError:
            pass  # process died at startup; stderr will say why

        self.bridge.active_queue = events
        buffer = ""
        final_text = ""
        failed = False
        deadline = time.monotonic() + config.CLAUDE_CODE_TIMEOUT_S

        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    proc.kill()
                    emit_sentence("That took far too long, sir. I have given up on it.")
                    break
                try:
                    kind, item = events.get(timeout=remaining)
                except queue.Empty:
                    continue

                if kind == "eof":
                    break

                if kind == "tool":
                    name, arguments, slot, done = item
                    short = name.split("__")[-1]
                    slot["content"], slot["is_error"] = run_tool(short, arguments, emit)
                    done.set()
                    continue

                try:
                    event = json.loads(item)
                except ValueError:
                    continue
                etype = event.get("type")

                if etype == "system" and event.get("session_id"):
                    self.session_id = event["session_id"]

                elif etype == "stream_event":
                    inner = event.get("event", {})
                    itype = inner.get("type")
                    if itype == "content_block_delta":
                        delta = inner.get("delta", {})
                        if delta.get("type") == "text_delta":
                            if self.first_token_ms is None:
                                self.first_token_ms = (time.monotonic() - t0) * 1000
                            buffer += delta.get("text", "")
                            sentences, buffer = split_sentences(buffer)
                            for sentence in sentences:
                                emit_sentence(sentence)
                    elif itype == "message_stop":
                        # End of one assistant message (it may be followed by
                        # a tool round). Flush the unpunctuated tail.
                        if buffer.strip():
                            emit_sentence(buffer.strip())
                        buffer = ""

                elif etype == "assistant" and emit:
                    # Built-in tools (WebSearch) never pass through the
                    # bridge, so surface them in the transcript from here.
                    for block in event.get("message", {}).get("content", []):
                        if (block.get("type") == "tool_use"
                                and not block.get("name", "").startswith("mcp__")):
                            emit("tool", f"{block.get('name')} {block.get('input')}")

                elif etype == "result":
                    self.session_id = event.get("session_id") or self.session_id
                    final_text = event.get("result") or ""
                    failed = bool(event.get("is_error"))
        finally:
            self.bridge.active_queue = None
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

        if buffer.strip():
            emit_sentence(buffer.strip())

        # If partial streaming produced nothing (older CLI, or an error that
        # came back as a result string), speak the final result instead.
        if not parts and final_text and not failed:
            sentences, rest = split_sentences(final_text)
            for sentence in sentences + ([rest.strip()] if rest.strip() else []):
                emit_sentence(sentence)

        if not parts and not failed:
            detail = " ".join(stderr_lines[-3:]) or f"exit code {proc.returncode}"
            if emit:
                emit("error", f"claude: {detail}")
            if "login" in detail.lower() or "auth" in detail.lower():
                raise RuntimeError("Claude Code is not logged in. Run `claude` once and log in.")
            raise RuntimeError(f"Claude Code failed: {detail}")

        if failed:
            # A failed resume (session file gone) should not poison every
            # turn after it.
            self.session_id = None
            if emit:
                emit("error", f"claude reported an error: {final_text[:200]}")
            lowered = final_text.lower()
            if "auth" in lowered or "log in" in lowered or "login" in lowered:
                raise RuntimeError(
                    "Claude Code is not logged in. Open a terminal, run "
                    "`claude`, and log in with your Claude account."
                )
            if not parts:
                # Usage limit reached, model unavailable, and so on. Say the
                # CLI's own message rather than going silent.
                emit_sentence(final_text.strip() or "Claude Code returned an error, sir.")

        self.turns += 1
        self.last_turn_at = time.time()
        reply = " ".join(parts).strip()

        if config.CLAUDE_CODE_MEMORY_EXTRACT:
            memory.learn_async(None, text, reply)

        return reply

"""The Claude call: streaming, conversation memory, sentence segmentation.

No tools yet -- phase 4 adds the tool loop here. The public surface is
Agent.respond(text, on_sentence), which streams the reply and hands each
complete sentence to the callback the moment it is finished, so TTS can start
speaking while Claude is still generating.
"""

import re
import time

try:
    import anthropic
except ImportError:  # only needed when CLAUDE_BACKEND = "api"
    anthropic = None

import config
import tools
from brain import memory, persona

# Safety net on the tool loop. Claude normally finishes in one or two rounds;
# this only trips if a tool keeps failing and it keeps retrying.
MAX_TOOL_ROUNDS = 6

# A sentence ends at . ! or ? followed by whitespace or end-of-string.
#
# The lookahead for whitespace is what keeps "20.5" and "3.14" intact -- a
# period wedged between two digits has no space after it, so it does not
# match. Abbreviations like "Dr." or "a.m." will still split early; that is
# accepted, because the cost is a slightly odd TTS pause rather than wrong
# words, and the persona keeps replies too short for it to come up often.
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")

# For duplicate detection: strip everything that is not a letter, digit or
# space so "Shall I send it, sir?" and "Shall I send it sir?" compare equal.
_DEDUPE_NOISE = re.compile(r"[^a-z0-9 ]+")


def _dedupe_key(sentence: str) -> str:
    return " ".join(_DEDUPE_NOISE.sub(" ", sentence.lower()).split())


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """Pull complete sentences off the front of a streaming buffer.

    Returns (finished_sentences, remaining_partial). A fragment shorter than
    TTS_MIN_SENTENCE_CHARS is held back and merged into the next one, so a
    lone "Yes." does not get shipped to TTS as its own choppy utterance.
    """
    sentences: list[str] = []
    start = 0

    for match in _SENTENCE_END.finditer(buffer):
        end = match.end()
        candidate = buffer[start:end].strip()
        if len(candidate) < config.TTS_MIN_SENTENCE_CHARS:
            continue  # too short on its own; roll it into the next sentence
        sentences.append(candidate)
        start = end

    return sentences, buffer[start:]


class ApiAgent:
    """The original brain: Anthropic API with an API key.

    Used when CLAUDE_BACKEND = "api". See brain/claude_code.py for the
    alternative that runs on your Claude subscription through Claude Code.
    """

    def __init__(self, user: str = ""):
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and "
                "fill it in."
            )
        self.client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
        self.user = user
        self.messages: list[dict] = []
        self._refresh_system()

    def _refresh_system(self) -> None:
        """Rebuild the system prompt from the current profile.

        Called per turn rather than once at startup so a fact learned in the
        background, or one added by the remember tool mid-conversation, takes
        effect on the very next thing you say.
        """
        self.system = persona.build(self.user, memory.profile.to_prompt())

    def reset(self) -> None:
        """Clear conversation memory."""
        self.messages = []

    def _strip_images(self) -> None:
        """Replace images in history with a text placeholder.

        Without this, a screenshot sits in the message list and gets
        re-uploaded on every subsequent request for the next HISTORY_TURNS
        exchanges -- roughly 1,800 tokens each time, for a picture of a screen
        that has since changed anyway. Claude keeps what it said ABOUT the
        image, which is the part worth remembering.
        """
        if not config.SCREENSHOT_STRIP_FROM_HISTORY:
            return

        for message in self.messages:
            content = message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                inner = block.get("content")
                if block.get("type") == "tool_result" and isinstance(inner, list):
                    block["content"] = [
                        {"type": "text", "text": "[screenshot, since discarded]"}
                        if b.get("type") == "image" else b
                        for b in inner
                    ]

    def _trim(self) -> None:
        """Keep only the last HISTORY_TURNS exchanges.

        Two messages per turn (user + assistant). Trimming from the front
        rather than summarizing is deliberate -- for a command-driven
        assistant, stale context is worth less than the tokens it costs.
        """
        limit = config.HISTORY_TURNS * 2
        if len(self.messages) > limit:
            self.messages = self.messages[-limit:]

    def _run_tools(self, blocks, emit=None) -> list[dict]:
        """Execute every tool_use block in one assistant message.

        All results must go back in a SINGLE user message. Splitting them
        across several messages is accepted by the API but quietly teaches
        Claude to stop issuing parallel calls, so "open Spotify and set a
        timer" degrades into two round trips on later turns.
        """
        results = []

        for block in blocks:
            if block.type != "tool_use":
                continue

            if emit:
                emit("tool", f"{block.name} {dict(block.input)}")

            try:
                output = tools.execute(block.name, dict(block.input))
                is_error = False
            except KeyError:
                output = f"{block.name} is not a tool on this machine"
                is_error = True
            except Exception as exc:
                # Hand the failure to Claude rather than raising. It can then
                # explain the problem in the persona's voice instead of the
                # user hearing a generic "something went wrong".
                output = f"{type(exc).__name__}: {exc}"
                is_error = True

            # A tool may return a list of content blocks instead of text --
            # that is how look_at_screen hands back an actual image. Pass it
            # through untouched, but never emit base64 into the transcript.
            if isinstance(output, list):
                content = output
                summary = ", ".join(
                    b.get("text", b.get("type", "?")) if b.get("type") == "text"
                    else f"[{b.get('type')}]"
                    for b in output
                )
            else:
                content = str(output)
                summary = content

            if emit:
                emit("tool_result", f"{'error: ' if is_error else ''}{summary}")

            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": content,
                "is_error": is_error,
            })

        return results

    def respond(self, text: str, on_sentence=None, emit=None) -> str:
        """Send one user message, stream the reply, run tools, return the text.

        on_sentence(str) fires as each sentence completes, before the stream
        has finished. That callback is what makes TTS start speaking early.

        Loops while Claude keeps calling tools, so "open Spotify and set a
        timer for twenty minutes" resolves in one turn.
        """
        # Pick up anything learned since the last turn, including facts the
        # background extractor stored while the previous reply was playing.
        self._refresh_system()
        self.messages.append({"role": "user", "content": text})

        parts: list[str] = []
        # Across tool rounds Claude sometimes writes a sentence before making
        # a tool call and then writes it again after seeing the result. On
        # screen that is untidy; spoken aloud the user hears the whole
        # confirmation twice. Track what has already been emitted this turn
        # and drop repeats.
        spoken: set[str] = set()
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

        for _round in range(MAX_TOOL_ROUNDS):
            buffer = ""

            with self.client.messages.stream(
                model=config.CLAUDE_MODEL,
                max_tokens=config.CLAUDE_MAX_TOKENS,
                system=self.system,
                messages=self.messages,
                tools=tools.SCHEMAS,
                thinking={"type": config.CLAUDE_THINKING},
                output_config={"effort": config.CLAUDE_EFFORT},
            ) as stream:
                for chunk in stream.text_stream:
                    if self.first_token_ms is None:
                        self.first_token_ms = (time.monotonic() - t0) * 1000
                    buffer += chunk
                    sentences, buffer = split_sentences(buffer)
                    for sentence in sentences:
                        emit_sentence(sentence)

                message = stream.get_final_message()

            # Flush whatever the segment ended on. It may have no terminal
            # punctuation if Claude broke off to call a tool or hit max_tokens.
            tail = buffer.strip()
            if tail:
                emit_sentence(tail)

            # Echo the assistant turn back verbatim. tool_use blocks must be
            # preserved exactly or the follow-up request is rejected for
            # having tool_results with no matching tool_use.
            self.messages.append({"role": "assistant", "content": message.content})

            if message.stop_reason == "tool_use":
                self.messages.append({
                    "role": "user",
                    "content": self._run_tools(message.content, emit=emit),
                })
                continue

            if message.stop_reason == "pause_turn":
                # A server-side tool (web_search) hit its per-turn iteration
                # limit. Re-send as-is and the server resumes where it left off.
                continue

            break
        else:
            parts.append("I seem to be going in circles, sir.")

        reply = " ".join(parts).strip()
        # Order matters: drop the image payloads before trimming, so what is
        # kept in history is already lightweight.
        self._strip_images()
        self._trim()

        # Learn from the exchange on a background thread. Deliberately after
        # the reply is assembled and returned, so the extraction round trip
        # never lands on the latency the user actually feels.
        memory.learn_async(self.client, text, reply)

        return reply


def Agent(user: str = ""):
    """Build whichever brain config.CLAUDE_BACKEND selects.

    "api" runs on an Anthropic API key. "claude_code" runs every turn through
    your own logged-in Claude Code CLI, billed to your Claude plan. Both
    expose the same respond() / reset() / first_token_ms surface.
    """
    if config.CLAUDE_BACKEND == "claude_code":
        from brain.claude_code import ClaudeCodeAgent
        return ClaudeCodeAgent(user)
    return ApiAgent(user)

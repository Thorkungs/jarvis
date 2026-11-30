"""Long-term memory: what JARVIS knows about you, across sessions.

Distinct from the conversation history in agent.py, which holds the last ten
exchanges and is cleared on restart. This is durable, and it survives.

Design constraints that shaped this:

  * Everything stored here is sent to Anthropic inside the system prompt on
    every single request. That makes the profile both a privacy surface and
    a latency cost, so it is hard-capped rather than allowed to grow forever.

  * It is plain JSON in the project directory, deliberately. You can open it,
    read exactly what JARVIS believes about you, edit a line, or delete the
    file. A memory system you cannot audit is one you cannot trust.

  * Extraction runs on a background thread AFTER the reply has been spoken,
    never inline. Learning must not cost the user latency.
"""

import json
import re
import threading
import time
from difflib import SequenceMatcher

import config

CATEGORIES = ("identity", "preferences", "people", "projects", "routines")

_lock = threading.Lock()


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split())


def _similar(a: str, b: str) -> bool:
    """Are these two facts the same thing said differently?

    Two signals, because character similarity alone misses paraphrases that
    insert words. Measured on real restatements of one seeded fact:

        "He works in publishing, in Boston"            0.907 / 0.833
        "Works in the publishing industry in Boston"   0.854 / 1.000
        "Prefers metric units"                                0.276 / 0.000

    The second variant is plainly a duplicate but sits close to the
    character threshold; its token overlap is total. Unrelated facts score
    near zero on both, so taking either signal is safe.
    """
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False

    if SequenceMatcher(None, na, nb).ratio() > 0.82:
        return True

    ta, tb = set(na.split()), set(nb.split())
    # Containment only, and only for facts long enough for full overlap to
    # mean something. On two- or three-word facts, "uses chrome" is wholly
    # contained in "uses chrome devtools daily" without being the same fact.
    if min(len(ta), len(tb)) >= 4:
        return len(ta & tb) / min(len(ta), len(tb)) >= 0.95

    return False


class Profile:
    """The set of durable facts JARVIS knows about the user."""

    def __init__(self):
        self.facts: list[dict] = []
        self.load()

    # -- persistence ------------------------------------------------------

    def load(self) -> None:
        path = config.PROFILE_FILE
        if not path.exists():
            self.facts = []
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.facts = data.get("facts", [])
        except (OSError, ValueError):
            # A corrupt profile must not stop JARVIS from starting.
            print("[memory] profile unreadable; starting empty")
            self.facts = []

    def save(self) -> None:
        payload = {"version": 1, "updated": time.time(), "facts": self.facts}
        try:
            config.PROFILE_FILE.write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
        except OSError as exc:
            print(f"[memory] could not save profile: {exc}")

    # -- mutation ---------------------------------------------------------

    def add(self, text: str, category: str = "identity", source: str = "learned") -> bool:
        """Store a fact. Returns False if it was a duplicate.

        Near-duplicates are merged rather than appended, because the same
        preference gets restated constantly in conversation and a profile
        full of fifteen phrasings of "prefers dark mode" is worse than one.
        """
        text = text.strip().rstrip(".")
        if not text:
            return False
        if category not in CATEGORIES:
            category = "identity"

        with _lock:
            for fact in self.facts:
                if _similar(text, fact["text"]):
                    # The stored wording is deliberately NOT updated. An
                    # earlier version replaced it with whichever phrasing was
                    # longest, which let the canonical text drift on each
                    # restatement -- and once it had drifted, the NEXT
                    # paraphrase no longer matched it and got stored as a
                    # separate fact. Stability beats marginal extra detail.
                    fact["last_seen"] = time.time()
                    fact["hits"] = fact.get("hits", 1) + 1
                    self.save()
                    return False

            self.facts.append({
                "text": text,
                "category": category,
                "source": source,
                "created": time.time(),
                "last_seen": time.time(),
                "hits": 1,
            })
            self._enforce_cap()
            self.save()
        return True

    def forget(self, query: str) -> list[str]:
        """Remove facts matching a description. Returns what was removed."""
        key = _norm(query)
        if not key:
            return []

        removed = []
        with _lock:
            kept = []
            for fact in self.facts:
                target = _norm(fact["text"])
                # Containment first (the usual case: Claude echoes back
                # close to the stored wording). The fuzzy fallback is
                # deliberately not loose -- forget() deletes every match, so
                # an over-eager threshold quietly destroys unrelated facts.
                if key in target or SequenceMatcher(None, key, target).ratio() > 0.72:
                    removed.append(fact["text"])
                else:
                    kept.append(fact)
            self.facts = kept
            if removed:
                self.save()
        return removed

    def clear(self) -> int:
        with _lock:
            count = len(self.facts)
            self.facts = []
            self.save()
        return count

    def _enforce_cap(self) -> None:
        """Keep the profile bounded. Assumes the lock is held.

        Evicts the least-reinforced facts first, and never evicts anything
        the user stated explicitly -- an inferred fact is a guess, but
        "remember that I hate mornings" was an instruction.
        """
        if len(self.facts) <= config.MEMORY_MAX_FACTS:
            return
        self.facts.sort(
            key=lambda f: (
                f.get("source") == "explicit",
                f.get("hits", 1),
                f.get("last_seen", 0),
            ),
            reverse=True,
        )
        self.facts = self.facts[: config.MEMORY_MAX_FACTS]

    # -- rendering --------------------------------------------------------

    def to_prompt(self) -> str:
        """The profile block injected into the system prompt."""
        if not self.facts:
            return ""

        lines = []
        for category in CATEGORIES:
            items = [f for f in self.facts if f["category"] == category]
            if not items:
                continue
            lines.append(f"{category.capitalize()}:")
            lines.extend(f"- {f['text']}" for f in items)

        block = "\n".join(lines)
        # Last-resort guard: the cap is on fact count, but one pathological
        # fact could still bloat every request.
        if len(block) > config.MEMORY_MAX_CHARS:
            block = block[: config.MEMORY_MAX_CHARS] + "\n- ..."
        return block

    def summary(self) -> str:
        counts = {c: sum(1 for f in self.facts if f["category"] == c) for c in CATEGORIES}
        parts = [f"{n} {c}" for c, n in counts.items() if n]
        return f"{len(self.facts)} facts ({', '.join(parts)})" if parts else "empty"


# Single shared instance -- the agent, the tools and the CLI all read it.
profile = Profile()


# -- background extraction ------------------------------------------------

_EXTRACT_PROMPT = """\
You maintain a long-term profile of a user for their voice assistant.

Read the exchange below and extract any DURABLE facts about the user worth \
remembering for months. Durable means it would still be true and useful next \
week.

Record: stable preferences, people in their life and who they are, ongoing \
projects, habits and routines, their work, their skill level, how they like \
to be spoken to.

Do NOT record: one-off requests, anything about what they asked you to do \
just now, transient state, facts about the world, or anything you are \
inferring rather than being told.

Facts already known -- do not repeat these or minor rephrasings of them:
{known}

Exchange:
user: {user}
assistant: {assistant}

Reply with ONLY a JSON array, no prose. Each element: {{"text": "...", \
"category": "identity|preferences|people|projects|routines"}}. Write each \
fact as a short third-person statement, e.g. "Prefers metric units" or \
"His sister is called Ana". If there is nothing durable, reply with []."""


def _extract(client, user_text: str, assistant_text: str) -> None:
    """Ask Claude what was worth learning. Runs on a background thread."""
    known = "\n".join(f"- {f['text']}" for f in profile.facts) or "(none yet)"

    prompt = _EXTRACT_PROMPT.format(
        known=known, user=user_text, assistant=assistant_text
    )

    try:
        if client is None:
            # Claude Code backend: no API client, run on the subscription.
            from brain.claude_code import complete
            raw = complete(prompt)
        else:
            raw = _extract_api(client, prompt)

        # Structured outputs are not available on every model, so the reply
        # is plain text. Pull the array out rather than trusting the whole
        # string to be clean JSON.
        match = re.search(r"\[.*\]", raw, re.DOTALL)
        if not match:
            return
        for item in json.loads(match.group(0)):
            text = (item.get("text") or "").strip()
            if text:
                if profile.add(text, item.get("category", "identity")):
                    print(f"[memory] learned: {text}")
    except Exception as exc:
        # Learning is best-effort. It must never affect the conversation.
        print(f"[memory] extraction skipped: {exc}")


def _extract_api(client, prompt: str) -> str:
    """The API-key extraction call."""
    response = client.messages.create(
        model=config.MEMORY_MODEL,
        max_tokens=500,
        thinking={"type": "disabled"},
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}],
    )
    return "".join(b.text for b in response.content if b.type == "text").strip()


def learn_async(client, user_text: str, assistant_text: str) -> None:
    """Kick off extraction without blocking the caller."""
    if not config.MEMORY_ENABLED or not user_text or not assistant_text:
        return
    threading.Thread(
        target=_extract, args=(client, user_text, assistant_text), daemon=True
    ).start()

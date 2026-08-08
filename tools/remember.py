"""Store something about the user permanently, on request."""

from brain import memory

SCHEMA = {
    "name": "remember",
    "description": (
        "Permanently remember a fact about the user, across all future "
        "sessions. Use when they say remember that, note that I, from now "
        "on, or otherwise tell you something about themselves they clearly "
        "expect you to retain.\n"
        "\n"
        "Only for durable facts about the person - preferences, people in "
        "their life, projects, routines, how they want to be treated. Not "
        "for one-off requests, and not for notes (use take_note for those)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "fact": {
                "type": "string",
                "description": (
                    "A short third-person statement, e.g. 'Prefers metric "
                    "units' or 'His brother is called Sam'."
                ),
            },
            "category": {
                "type": "string",
                "enum": list(memory.CATEGORIES),
                "description": "Which part of the profile this belongs in.",
            },
        },
        "required": ["fact"],
    },
}


def run(fact: str, category: str = "identity") -> str:
    # source="explicit" protects it from eviction when the profile fills up:
    # something the user told you to remember outranks anything inferred.
    added = memory.profile.add(fact, category, source="explicit")
    if not added:
        return f"already knew that ({memory.profile.summary()})"
    return f"remembered ({memory.profile.summary()})"

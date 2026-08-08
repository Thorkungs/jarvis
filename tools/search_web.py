"""Web search -- Anthropic's server-side tool.

This module deliberately has no run(). Anthropic executes the search on their
infrastructure and feeds the results back into the same response, so there is
nothing for the registry to dispatch locally. It still exports a SCHEMA so it
lands in the tools list and Claude knows the capability exists.

Requires no extra API key: it bills against ANTHROPIC_API_KEY like any other
request. That is why the whole build still needs exactly one credential.

The _20260209 variant adds dynamic filtering, where Claude filters results
before they reach the context window. Do not also declare code_execution
alongside it -- that creates a second execution environment and confuses the
model about which one to use.
"""

SCHEMA = {
    "type": "web_search_20260209",
    "name": "web_search",
    # Cap the searches per turn: every extra round trip is latency the user
    # hears as silence, and a spoken answer has no use for a ten-source
    # research pass.
    #
    # Was 3, which is exactly what a three-topic briefing needs and so left
    # no headroom -- "stock news" ran out mid-briefing and had to tell the
    # user it could not finish. 6 covers a multi-topic briefing plus a
    # follow-up, and costs nothing on ordinary one-shot questions because
    # the cap is a ceiling, not a target.
    "max_uses": 6,
}

# No run() on purpose -- see the module docstring.

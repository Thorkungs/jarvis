"""Open a URL in the browser.

Also handles "look it up in Chrome" -- Claude builds a search URL itself
(google.com/search?q=..., youtube.com/results?search_query=...) and passes it
here. That keeps one tool covering every browse-somewhere request rather than
one tool per website.
"""

import re
import subprocess
import webbrowser
from urllib.parse import urlparse

import config
from tools.open_app import _DETACHED

# Does the string already declare a URL scheme? Per RFC 3986 a scheme is
# letter followed by letters/digits/+/-/. and then a colon -- note there is
# no "//" requirement, which is exactly how "javascript:" and "file:" hide
# from a naive `"://" not in url` test.
_HAS_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")

# A hostname, optionally with a port. Rejects spaces, which is what a
# misheard phrase turns into once it is prefixed with https://.
_HOSTNAME = re.compile(r"^[A-Za-z0-9.\-]+(:\d+)?$")

SCHEMA = {
    "name": "open_url",
    "description": (
        "Open a web page in the browser. Use this to browse to a site, or to "
        "show search results on screen by constructing the search URL "
        "yourself (for example https://www.google.com/search?q=... or "
        "https://www.youtube.com/results?search_query=...). Do NOT use this "
        "to answer a factual question out loud -- use search_web for that. "
        "Do NOT use this to play a specific video -- use play_video."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "Full URL including https://",
            },
            "account": {
                "type": "string",
                "description": (
                    "Optional Google account email to open the page under, "
                    "for sites where which account is signed in matters. "
                    "Opens in the Chrome profile signed into that account. "
                    "Omit to use the default profile."
                ),
            },
        },
        "required": ["url"],
    },
}


def open_in_browser(url: str) -> None:
    """Open a URL in the configured browser, falling back to the default."""
    target = config.APP_PATHS.get(config.BROWSER) if config.BROWSER else None

    if isinstance(target, str):
        try:
            subprocess.Popen([target, url], creationflags=_DETACHED, close_fds=True)
            return
        except FileNotFoundError:
            pass  # configured browser is gone; fall through to the default

    webbrowser.open(url)


def run(url: str, account: str | None = None) -> str:
    url = url.strip()

    # Order matters. Check for a declared scheme BEFORE adding https://,
    # otherwise "javascript:alert(1)" (no "//") gets rewritten to
    # "https://javascript:alert(1)", which then parses as a perfectly valid
    # https URL and sails past the scheme check below.
    if _HAS_SCHEME.match(url):
        # Refuse anything that is not plain web browsing. file:// reads local
        # documents, and Windows lets installed programs register custom
        # schemes that launch them with attacker-chosen arguments.
        if not re.match(r"^https?://", url, re.IGNORECASE):
            raise ValueError(f"{url!r} is not a web address")
    else:
        url = "https://" + url  # tolerate a bare domain

    parsed = urlparse(url)
    if not parsed.netloc or not _HOSTNAME.match(parsed.netloc):
        raise ValueError(f"{url!r} is not a valid web address")

    if account:
        from tools import _chrome

        _chrome.launch(url, account=account)
        return f"opened {parsed.netloc} as {account}"

    open_in_browser(url)
    return f"opened {parsed.netloc}"

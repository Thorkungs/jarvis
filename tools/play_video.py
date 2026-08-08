"""Find a video on YouTube and open it playing.

Resolving the top result needs no API key: YouTube's search page embeds its
results as JSON inside the HTML, and the first "videoId" in that blob is the
top hit. If YouTube changes its markup, is slow, or blocks the request, we
fall back to opening the normal search results page -- degraded but never
broken, and the user still gets what they asked for one click away.
"""

import re
import urllib.error
import urllib.parse
import urllib.request

import config
from tools.open_url import open_in_browser

SCHEMA = {
    "name": "play_video",
    "description": (
        "Search YouTube and open the top result playing in the browser. Use "
        "for any request to play, watch or put on a video, song, or channel."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to search for, e.g. 'lofi hip hop radio'.",
            }
        },
        "required": ["query"],
    },
}

_VIDEO_ID = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')

# YouTube serves a stripped consent/interstitial page to unrecognised clients,
# and urllib's default User-Agent ("Python-urllib/3.13") is firmly in that
# bucket. A browser UA gets the real results page with the JSON payload.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def top_video_id(query: str) -> str | None:
    """Return the first video ID for a search, or None if it cannot be found."""
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode(
        {"search_query": query}
    )
    request = urllib.request.Request(url, headers=_HEADERS)

    try:
        with urllib.request.urlopen(
            request, timeout=config.VIDEO_LOOKUP_TIMEOUT_S
        ) as response:
            html = response.read().decode("utf-8", errors="ignore")
    except (urllib.error.URLError, TimeoutError, OSError):
        return None

    match = _VIDEO_ID.search(html)
    return match.group(1) if match else None


def run(query: str) -> str:
    query = query.strip()
    if not query:
        raise ValueError("no search terms given")

    video_id = top_video_id(query)

    if video_id:
        open_in_browser(f"https://www.youtube.com/watch?v={video_id}")
        return f"playing the top YouTube result for {query!r}"

    # Fallback: show the search results and let the user pick.
    search_url = "https://www.youtube.com/results?" + urllib.parse.urlencode(
        {"search_query": query}
    )
    open_in_browser(search_url)
    return (
        f"could not resolve a single video for {query!r}; "
        "opened the YouTube search results instead"
    )

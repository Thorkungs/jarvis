"""Launch Chrome under a specific Google account.

Leading underscore keeps this out of the registry.

Switching Google accounts means switching Chrome PROFILES, not appending
something to the URL. The `authuser=N` query parameter is the other common
trick, but N is an index into whatever order you happened to sign in, so it
silently points at the wrong account the moment that order changes.
`--profile-directory` names the profile explicitly and cannot drift.

The email -> profile map is read from Chrome's own Local State file rather
than hardcoded, so adding or removing a Google account in Chrome is picked
up with no code change.
"""

import json
import os
import subprocess
from pathlib import Path

import config

USER_DATA = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"

_profiles: dict[str, str] | None = None


def profiles(force: bool = False) -> dict[str, str]:
    """{lowercased email: profile directory} for every signed-in profile."""
    global _profiles
    if _profiles is not None and not force:
        return _profiles

    found: dict[str, str] = {}
    state = USER_DATA / "Local State"
    if state.exists():
        try:
            data = json.loads(state.read_text(encoding="utf-8", errors="ignore"))
            for directory, info in data.get("profile", {}).get("info_cache", {}).items():
                email = (info.get("user_name") or "").strip().lower()
                if email:
                    found[email] = directory
        except (OSError, ValueError) as exc:
            print(f"[chrome] could not read profiles: {exc}")

    _profiles = found
    return found


def profile_for(account: str) -> str:
    """Profile directory for an email address. Raises if not signed in."""
    key = account.strip().lower()
    known = profiles()

    if key in known:
        return known[key]

    # Tolerate the local part on its own, which is how it tends to be said.
    for email, directory in known.items():
        if key and (key == email.split("@")[0] or key in email):
            return directory

    raise ValueError(
        f"Chrome has no profile signed in as {account!r}. Signed-in "
        f"accounts: {', '.join(sorted(known)) or 'none'}. Sign that account "
        f"in as a Chrome profile first."
    )


def launch(url: str, account: str | None = None, new_window: bool = True) -> str:
    """Open a URL in Chrome, optionally under a particular Google account.

    Returns the profile directory used, or "" for the default profile.
    """
    exe = config.APP_PATHS.get("chrome")
    if not exe or not Path(exe).exists():
        raise ValueError("Chrome is not available at the path in APP_PATHS")

    command = [exe]
    directory = ""
    if account:
        directory = profile_for(account)
        # Must precede the URL: Chrome parses switches before positional
        # arguments, and a trailing --profile-directory is ignored.
        command.append(f"--profile-directory={directory}")
    if new_window:
        command.append("--new-window")
    command.append(url)

    subprocess.Popen(command, close_fds=True)
    return directory

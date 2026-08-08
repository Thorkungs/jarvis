"""Roku control over the local network.

Leading underscore keeps this out of the registry -- it backs tv.py.

Roku exposes ECP (External Control Protocol): plain HTTP on port 8060, no
authentication, no API key, no cloud. Everything here is urllib. It is also
entirely local -- nothing about what you watch leaves the house.

Two things learned the hard way on this machine:

  * SSDP discovery must be BOUND to the LAN interface. With NordVPN up, the
    default route is the tunnel, so the multicast search goes out the VPN and
    finds nothing. Binding to the LAN address fixes it.

  * "Control by mobile apps" is a PER-DEVICE Roku setting. Flipping it on one
    Roku does nothing for the others: /query/apps and /launch return 403 on
    any device still set to the restrictive default.

Devices identify themselves by user-device-location ("Family room",
"Bedroom"), which is what people actually call them.
"""

import re
import socket
import urllib.error
import urllib.parse
import urllib.request

import config

ECP_PORT = 8060
SSDP_ADDR, SSDP_PORT = "239.255.255.250", 1900

# Fallback app IDs for devices that will not serve /query/apps because their
# mobile-control setting is still restrictive. These IDs are stable across
# all Roku devices.
KNOWN_APPS = {
    "youtube": "837",
    "netflix": "12",
    "prime video": "13",
    "amazon prime": "13",
    "hulu": "2285",
    "disney plus": "291097",
    "max": "61322",
    "spotify": "22297",
    "plex": "13535",
    "twitch": "186839",
    "apple tv": "551012",
    "peacock": "593099",
    "paramount plus": "31440",
}

_cache: dict[str, dict] | None = None


def _lan_ip() -> str | None:
    """The address on the real LAN, ignoring VPN and virtual adapters.

    Deliberately not socket.gethostbyname(gethostname()) -- with a VPN up
    that returns the tunnel address, and discovery then searches the wrong
    network entirely.
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # Never actually sends; just asks the routing table which local
            # address would be used to reach the default gateway.
            s.connect(("8.8.8.8", 53))
            ip = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return None

    if config.ROKU_LAN_IP:
        return config.ROKU_LAN_IP
    return ip


def _http(url: str, method: str = "GET", timeout: float | None = None):
    request = urllib.request.Request(
        url, method=method, data=b"" if method == "POST" else None)
    with urllib.request.urlopen(
            request, timeout=timeout or config.ROKU_TIMEOUT_S) as response:
        return response.read().decode("utf-8", errors="ignore")


def discover(timeout: float = 4.0) -> list[str]:
    """SSDP search for Rokus. Returns base URLs."""
    lan = _lan_ip()
    message = ("M-SEARCH * HTTP/1.1\r\n"
               f"HOST: {SSDP_ADDR}:{SSDP_PORT}\r\n"
               'MAN: "ssdp:discover"\r\n'
               "ST: roku:ecp\r\nMX: 3\r\n\r\n").encode()

    found = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        if lan:
            sock.bind((lan, 0))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                            socket.inet_aton(lan))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(timeout)
        for _ in range(3):
            sock.sendto(message, (SSDP_ADDR, SSDP_PORT))
        while True:
            try:
                data, _addr = sock.recvfrom(2048)
            except socket.timeout:
                break
            match = re.search(rb"LOCATION:\s*(http://[^\s\r\n]+)", data, re.I)
            if match:
                found.add(match.group(1).decode().rstrip("/"))
    except OSError:
        pass
    finally:
        sock.close()
    return sorted(found)


def _describe(base: str) -> dict | None:
    try:
        info = _http(base + "/query/device-info")
    except Exception:
        return None

    def field(name: str) -> str:
        m = re.search(rf"<{name}>(.*?)</{name}>", info, re.S)
        return m.group(1).strip() if m else ""

    return {
        "base": base,
        "ip": urllib.parse.urlparse(base).hostname or "",
        "location": field("user-device-location"),
        "name": field("user-device-name") or field("friendly-device-name"),
        "model": field("model-name"),
        "power": field("power-mode"),
        "serial": field("default-device-name"),
    }


def devices(force: bool = False) -> dict[str, dict]:
    """{lowercased label: device}. Config entries first, then discovery."""
    global _cache
    if _cache is not None and not force:
        return _cache

    found: dict[str, dict] = {}

    # Configured addresses are authoritative and avoid a discovery round trip.
    for label, address in config.ROKU_DEVICES.items():
        base = address if address.startswith("http") else f"http://{address}:{ECP_PORT}"
        described = _describe(base)
        if described:
            described["label"] = label
            found[label.lower()] = described

    # Discovery fills in anything not configured, and rescues a device whose
    # DHCP address has changed since the config was written.
    for base in discover():
        described = _describe(base)
        if not described:
            continue
        if any(d["ip"] == described["ip"] for d in found.values()):
            continue
        label = (described["location"] or described["name"] or described["ip"])
        key = label.lower()
        # Two Rokus in the same room would otherwise collide.
        if key in found:
            key = f"{key} {described['model']}".lower()
        described["label"] = label
        found[key] = described

    _cache = found
    return found


def resolve(spoken: str | None) -> dict:
    """Pick a device by spoken name, falling back to the configured default."""
    available = devices()
    if not available:
        raise ValueError("No Roku found on the network")

    key = (spoken or config.ROKU_DEFAULT or "").strip().lower()

    if not key:
        # Prefer something already awake over waking a device in another room.
        awake = [d for d in available.values() if d["power"] == "PowerOn"]
        return (awake or list(available.values()))[0]

    if key in available:
        return available[key]
    for label, device in available.items():
        if key in label or label in key:
            return device
    for device in available.values():
        haystack = f"{device['location']} {device['name']} {device['model']}".lower()
        if any(word in haystack for word in key.split() if len(word) > 2):
            return device

    raise ValueError(
        f"No TV called {spoken!r}. Known: "
        + "; ".join(f"{d['label']} ({d['model']})" for d in available.values())
    )


def apps(device: dict) -> dict[str, str]:
    """Installed channels as {lowercased name: id}, or {} if not permitted."""
    try:
        xml = _http(device["base"] + "/query/apps")
    except urllib.error.HTTPError:
        return {}          # restrictive mobile-control setting on this device
    except Exception:
        return {}
    return {name.strip().lower(): app_id
            for app_id, name in re.findall(
                r'<app id="([^"]+)"[^>]*>([^<]*)</app>', xml)}


def app_id(device: dict, name: str) -> str:
    """Find an app's ID, falling back to the well-known table."""
    key = name.strip().lower()
    installed = apps(device)

    if key in installed:
        return installed[key]
    for title, value in installed.items():
        if key in title or title in key:
            return value
    for title, value in KNOWN_APPS.items():
        if key in title or title in key:
            return value

    raise ValueError(
        f"{name!r} is not something I can open on the {device['label']} TV."
    )


def _post(device: dict, path: str) -> None:
    try:
        _http(device["base"] + path, method="POST")
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise ValueError(
                f"The {device['label']} Roku is refusing remote control. On "
                f"that device: Settings, System, Advanced system settings, "
                f"Control by mobile apps, Network access, set to Permissive."
            )
        raise ValueError(f"the {device['label']} TV returned {exc.code}")
    except Exception as exc:
        raise ValueError(f"could not reach the {device['label']} TV: {exc}")


def launch(device: dict, app: str, content_id: str | None = None) -> None:
    path = f"/launch/{app_id(device, app)}"
    if content_id:
        path += "?" + urllib.parse.urlencode(
            {"contentId": content_id, "mediaType": "video"})
    _post(device, path)


def keypress(device: dict, key: str) -> None:
    _post(device, f"/keypress/{key}")


def active_app(device: dict) -> str:
    try:
        xml = _http(device["base"] + "/query/active-app")
    except Exception:
        return "unknown"
    match = re.search(r"<app[^>]*>([^<]*)</app>", xml)
    return match.group(1).strip() if match else "unknown"

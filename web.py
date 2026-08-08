"""Phone access: a small web page on the LAN that talks to the same JARVIS.

Typed commands from a phone browser land on the SAME queue the desktop text
box uses, so they run through the identical agent, tools, memory and voice.
There is no second brain and no duplicated logic -- the phone is just
another way into the one that already exists.

Security, because this is a listening socket that runs commands on the PC:

  * Every request needs a token. Without one, anything on the Wi-Fi -- the
    Rokus, the Chromecasts, a guest's laptop -- could open apps, read the
    screen, or send Discord messages as the user. The token is generated
    once and kept in .web_token.

  * Connections are refused unless they come from a private address. That
    stops a misconfigured router or UPnP rule from exposing this to the
    internet, where the token would be the only thing standing in the way.

The server runs on a daemon thread and never touches Tk.
"""

import json
import queue
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config

_PRIVATE_PREFIXES = ("192.168.", "10.", "127.")


def _is_private(host: str) -> bool:
    if host.startswith(_PRIVATE_PREFIXES):
        return True
    # 172.16.0.0 - 172.31.255.255
    parts = host.split(".")
    return (len(parts) == 4 and parts[0] == "172"
            and parts[1].isdigit() and 16 <= int(parts[1]) <= 31)


def lan_ip() -> str:
    """This machine's address on the real LAN, not the VPN tunnel.

    Asks the routing table which local address would be used to reach the
    default gateway. socket.gethostbyname(gethostname()) returns the NordVPN
    address here, which is useless for a phone on the house Wi-Fi.
    """
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 53))     # never actually sends anything
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return "127.0.0.1"


def token() -> str:
    """Shared secret. From .env if set, else generated once and persisted."""
    if config.WEB_TOKEN:
        return config.WEB_TOKEN

    path = config.PROJECT_ROOT / ".web_token"
    if path.exists():
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing

    generated = secrets.token_urlsafe(12)
    try:
        path.write_text(generated, encoding="utf-8")
    except OSError:
        pass
    return generated


PAGE = """<!doctype html><html><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#05080e">
<title>JARVIS</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:#05080e;color:#a5c9d8;
     font:15px/1.5 ui-monospace,Consolas,monospace;
     display:flex;flex-direction:column;height:100dvh}
header{padding:14px 18px;color:#22d3ee;font-weight:700;letter-spacing:.32em;
       border-bottom:1px solid #0f1b26;display:flex;justify-content:space-between}
#state{letter-spacing:0;font-weight:400;color:#4b6479;font-size:12px}
#log{flex:1;overflow-y:auto;padding:14px 18px;-webkit-overflow-scrolling:touch}
.l{margin:0 0 9px;word-wrap:break-word;white-space:pre-wrap}
.you{color:#e2e8f0}.jarvis{color:#22d3ee}.info{color:#3f5666;font-size:13px}
.tool{color:#a78bfa;font-size:13px}.alert{color:#fbbf24}.error{color:#f87171}
form{display:flex;gap:8px;padding:12px 14px calc(12px + env(safe-area-inset-bottom));
     border-top:1px solid #0f1b26;background:#0a1018}
input{flex:1;background:#05080e;border:1px solid #172836;border-radius:10px;
      color:#dbeafe;padding:14px;font:15px ui-monospace,Consolas,monospace;
      outline:none}
input:focus{border-color:#22d3ee}
button{background:#22d3ee;color:#04222a;border:0;border-radius:10px;
       padding:0 20px;font-weight:700;font-size:15px}
button:disabled{opacity:.4}
</style></head><body>
<header><span>J A R V I S</span><span id="state">connecting</span></header>
<div id="log"></div>
<form id="f" autocomplete="off">
  <input id="i" placeholder="type to Jarvis…" autocapitalize="sentences">
  <button id="b">Send</button>
</form>
<script>
const K=new URLSearchParams(location.search).get('k')||'';
const log=document.getElementById('log'),state=document.getElementById('state');
let since=0;
function add(kind,text){
  const p=document.createElement('p');
  p.className='l '+kind;
  p.textContent=(kind==='you'?'you    ':kind==='jarvis'?'jarvis ':'       ')+text;
  log.appendChild(p);
  // only autoscroll if already near the bottom, so reading history is not
  // yanked away every time a new line arrives
  if(log.scrollHeight-log.scrollTop-log.clientHeight<160)
    log.scrollTop=log.scrollHeight;
}
async function poll(){
  try{
    const r=await fetch('/api/poll?since='+since+'&k='+encodeURIComponent(K));
    if(r.status===403){state.textContent='bad token';return;}
    const d=await r.json();
    since=d.next; state.textContent=d.state||'';
    for(const e of d.events) add(e.kind,e.text);
  }catch(e){state.textContent='offline';}
  setTimeout(poll,900);
}
document.getElementById('f').onsubmit=async ev=>{
  ev.preventDefault();
  const i=document.getElementById('i'),t=i.value.trim();
  if(!t)return;
  i.value='';
  await fetch('/api/say?k='+encodeURIComponent(K),{method:'POST',body:t});
};
poll();
</script></body></html>"""


class WebBridge:
    """Holds the shared transcript and the queue the engine drains."""

    def __init__(self, text_queue: queue.Queue):
        self.text_queue = text_queue
        self.token = token()
        self.log: list[dict] = []
        self.first_seq = 0          # sequence number of log[0]
        self.state = "IDLE"
        self.lock = threading.Lock()
        self.server: ThreadingHTTPServer | None = None

    # -- called from the engine thread ------------------------------------

    def record(self, kind: str, payload) -> None:
        if kind == "level":
            return                  # 30 per second; useless over polling
        with self.lock:
            if kind == "state":
                self.state = str(payload)
                return
            self.log.append({"kind": kind, "text": str(payload)})
            # Keep the buffer bounded. first_seq tracks what was dropped so
            # a client's `since` cursor stays meaningful after trimming.
            excess = len(self.log) - config.WEB_LOG_LINES
            if excess > 0:
                del self.log[:excess]
                self.first_seq += excess

    def since(self, cursor: int) -> tuple[list[dict], int]:
        with self.lock:
            start = max(0, cursor - self.first_seq)
            return list(self.log[start:]), self.first_seq + len(self.log)

    # -- lifecycle --------------------------------------------------------

    def start(self) -> str | None:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass                # silence per-request stderr spam

            def _authorised(self) -> bool:
                if not _is_private(self.client_address[0]):
                    return False
                from urllib.parse import parse_qs, urlparse
                given = parse_qs(urlparse(self.path).query).get("k", [""])[0]
                return secrets.compare_digest(given, bridge.token)

            def _send(self, code, body: bytes, ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/":
                    self._send(200, PAGE.encode("utf-8"),
                               "text/html; charset=utf-8")
                    return
                if path == "/api/poll":
                    if not self._authorised():
                        self._send(403, b'{"error":"forbidden"}')
                        return
                    from urllib.parse import parse_qs, urlparse
                    cursor = parse_qs(urlparse(self.path).query).get("since", ["0"])[0]
                    events, nxt = bridge.since(int(cursor or 0))
                    self._send(200, json.dumps({
                        "events": events, "next": nxt, "state": bridge.state,
                    }).encode("utf-8"))
                    return
                self._send(404, b'{"error":"not found"}')

            def do_POST(self):
                if self.path.split("?")[0] != "/api/say":
                    self._send(404, b'{"error":"not found"}')
                    return
                if not self._authorised():
                    self._send(403, b'{"error":"forbidden"}')
                    return
                length = int(self.headers.get("Content-Length") or 0)
                text = self.rfile.read(length).decode("utf-8", "replace").strip()
                if text:
                    bridge.text_queue.put(text)
                self._send(200, b'{"ok":true}')

        try:
            self.server = ThreadingHTTPServer(("0.0.0.0", config.WEB_PORT), Handler)
        except OSError as exc:
            print(f"[web] could not listen on port {config.WEB_PORT}: {exc}")
            return None

        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return f"http://{lan_ip()}:{config.WEB_PORT}/?k={self.token}"

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server = None

#!/usr/bin/env python3
"""Kilojoin Relay page: what the relay is, its onion address, NIP-11, usage, and the settings.

Reads the relay's numbers from /run/kj/stats.sock (the supervisor) and the onion from
/run/kj/onion (written by the Tor container). Checks every few minutes that the relay answers
over its own onion, through Tor's SOCKS socket /run/kj/socks.sock. Writes only the settings
file. Never logs requests.
"""

import json
import os
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import onionkey  # noqa: E402
import settings  # noqa: E402
import peers  # noqa: E402

RUN = "/run/kj"
HS_KEY = "/hs/hs_ed25519_secret_key"
HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel.html")
selftest = {"ok": None, "at": None, "seconds": None, "error": None}


def onion():
    try:
        with open(RUN + "/onion", encoding="ascii") as f:
            h = f.read().strip()
        return h if h.endswith(".onion") and len(h) == 62 else None
    except OSError:
        return None


def unix_get(sock_path, path, timeout=10):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: kjrelay\r\nConnection: close\r\n\r\n".encode())
        raw = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            raw += chunk
        return json.loads(raw.split(b"\r\n\r\n", 1)[1])
    except Exception:
        return None
    finally:
        s.close()


def read_http(s):
    """An HTTP/1.1 response's body, by Content-Length (strfry keeps the connection open)."""
    raw = b""
    while b"\r\n\r\n" not in raw:
        c = s.recv(65536)
        if not c: break
        raw += c
    head, _, body = raw.partition(b"\r\n\r\n")
    length = None
    for line in head.split(b"\r\n")[1:]:
        k, _, v = line.partition(b":")
        if k.strip().lower() == b"content-length": length = int(v.strip())
    while length is not None and len(body) < length:
        c = s.recv(65536)
        if not c: break
        body += c
    return body


def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    return buf


def onion_nip11(host, timeout=90):
    """GET the relay's NIP-11 over its own onion, through Tor (SOCKS5 on a Unix socket)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(RUN + "/socks.sock")
        s.sendall(b"\x05\x01\x00")
        if recv_exact(s, 2) != b"\x05\x00":
            raise ConnectionError("SOCKS refused")
        h = host.encode()
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(h)]) + h + struct.pack(">H", 80))
        rep = recv_exact(s, 4)
        if rep[1] != 0:
            raise ConnectionError(f"Tor could not reach the onion (SOCKS error {rep[1]})")
        if rep[3] == 1:
            recv_exact(s, 4 + 2)
        elif rep[3] == 4:
            recv_exact(s, 16 + 2)
        else:
            recv_exact(s, recv_exact(s, 1)[0] + 2)
        s.sendall(f"GET / HTTP/1.1\r\nHost: {host}\r\nAccept: application/nostr+json\r\nConnection: close\r\n\r\n".encode())
        return json.loads(read_http(s))
    finally:
        s.close()


def selftest_loop():
    time.sleep(30)
    while True:
        host = onion()
        if host:
            t0 = time.time()
            try:
                info = onion_nip11(host)
                selftest.update(ok=bool(info and info.get("name")), error=None)
            except Exception as e:
                selftest.update(ok=False, error=str(e)[:200])
            selftest.update(at=int(time.time()), seconds=round(time.time() - t0, 1))
        time.sleep(300 if selftest["ok"] else 60)


def status():
    stats = unix_get(RUN + "/stats.sock", "/stats")
    nip11 = unix_get(RUN + "/stats.sock", "/nip11")
    host = onion()
    return {
        "onion": host,
        "url": f"ws://{host}" if host else None,
        "relay": stats,
        "nip11": nip11,
        "onion_check": selftest,
        "importing": os.path.exists(RUN + "/import.key"),
        "settings": settings.load(),
        "peers": peers.load(),
        "peer_defaults": peers.DEFAULTS,
        "fields": {k: {"default": v[0], "min": v[1], "max": v[2], "applied": v[3]} for k, v in settings.FIELDS.items()},
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "kjrelay"
    sys_version = ""

    def log_message(self, *args):  # no access log
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/status":
            return self.send(200, status())
        if self.path in ("/", "/index.html"):
            with open(HTML, "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api/onion-key":
            # Only the page's own export button sends this header (after a checkbox and a
            # confirmation): a plain link or a cross-site request can't.
            if self.headers.get("X-Kjrelay-Confirm") != "export-secret-key":
                return self.send(403, {"error": "confirm the export on the app's page"})
            try:
                with open(HS_KEY, "rb") as f:
                    key = f.read(4096)
                onionkey.check(key)
            except (OSError, ValueError):
                return self.send(404, {"error": "Tor has not made the onion key yet"})
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="hs_ed25519_secret_key"')
            self.send_header("Content-Length", str(len(key)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(key)
            return
        if self.path == "/icon.png":
            with open(os.path.join(os.path.dirname(HTML), "icon.png"), "rb") as f:
                return self.send(200, f.read(), "image/png")
        self.send(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/api/onion-key":
            return self.import_key()
        if self.path == "/api/peers":
            return self.save_peers()
        if self.path != "/api/settings":
            return self.send(404, {"error": "not found"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(415, {"error": "JSON only"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 8192)))
            current = settings.load()
            for key in settings.FIELDS:
                if key in body:
                    v = body[key]
                    if not isinstance(v, int) or isinstance(v, bool):
                        return self.send(400, {"error": f"{key} must be a whole number"})
                    _, lo, hi, _ = settings.FIELDS[key]
                    if not lo <= v <= hi:
                        return self.send(400, {"error": f"{key} must be between {lo} and {hi}"})
                    current[key] = v
            settings.save(current)
            return self.send(200, {"saved": settings.load()})
        except Exception as e:
            return self.send(400, {"error": str(e)[:200]})


def _import_key(handler):
    if handler.headers.get("X-Kjrelay-Confirm") != "replace-onion-key":
        return handler.send(403, {"error": "confirm the import on the app's page"})
    if not handler.headers.get("Content-Type", "").startswith("application/octet-stream"):
        return handler.send(415, {"error": "send the key file itself"})
    n = int(handler.headers.get("Content-Length", "0"))
    if n > 1024:
        return handler.send(400, {"error": "not a Tor onion key file (too big)"})
    data = handler.rfile.read(n)
    try:
        address = onionkey.check(data)
    except ValueError as e:
        return handler.send(400, {"error": str(e)})
    tmp = RUN + "/import.key.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, RUN + "/import.key")  # the Tor container takes it within seconds
    return handler.send(200, {"onion": address})


def _save_peers(handler):
    """POST {"peers": [addresses]} (the whole list, in order) or {"reset": true}."""
    if not handler.headers.get("Content-Type", "").startswith("application/json"):
        return handler.send(415, {"error": "JSON only"})
    try:
        n = int(handler.headers.get("Content-Length", "0"))
        body = json.loads(handler.rfile.read(min(n, 16384)))
        if body.get("reset") is True:
            peers.save(peers.DEFAULTS)
            return handler.send(200, {"peers": peers.load()})
        raw = body.get("peers")
        if not isinstance(raw, list) or len(raw) > peers.MAX:
            return handler.send(400, {"error": f"a list of at most {peers.MAX} relays"})
        clean = []
        for u in raw:
            v = peers.normalize(u) if isinstance(u, str) else None
            if v is None:
                return handler.send(400, {"error": f"not a relay address: {str(u)[:80]} (ws://….onion or wss://host)"})
            if v == f"ws://{onion()}":
                return handler.send(400, {"error": "that is this relay itself"})
            if v not in clean:
                clean.append(v)
        peers.save(clean)
        return handler.send(200, {"peers": peers.load()})
    except Exception as e:
        return handler.send(400, {"error": str(e)[:200]})


Handler.import_key = _import_key
Handler.save_peers = _save_peers


if __name__ == "__main__":
    threading.Thread(target=selftest_loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PANEL_PORT", "8080"))), Handler).serve_forever()

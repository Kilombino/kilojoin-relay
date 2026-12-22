"""Kilojoin Relay sync: this relay and its sister relays carry each other's Kilojoin events.

For every sister relay in the list (peers.py), over Tor (SOCKS5 on /run/kj/socks.sock):
  - pull: ask it for Kilojoin events (kinds 32022 and 2023) since the last one seen from it (on
    the first connection, the last PULL_DAYS days, page by page), then stay subscribed, and store
    each one here (through strfry itself, which checks signatures and our write policy);
  - push: every event stored here from now on (by a wallet or by another sister) goes to every
    sister, except the one it came from.
strfry drops an event it already has, so an event goes round the sisters once and stops.

A wallet that only knows one relay of the network sees the pools of all of them. Nothing but
kinds 32022 and 2023 is asked for or sent; nothing is logged but the sisters' addresses and counts.
"""

import asyncio
import base64
import json
import os
import random
import ssl
import struct
import time
from collections import OrderedDict

import peers

SOCKS = os.environ.get("KJRELAY_SOCKS", "/run/kj/socks.sock")
LOCAL = ("127.0.0.1", 7777)
STATE_FILE = os.environ.get("KJRELAY_SYNC_STATE", "/app/strfry-db/sync-state.json")
OWN_ONION = "/run/kj/onion"
KINDS = [32022, 2023]
PULL_DAYS = 7
PAGE = 500
MAX_EVENT = 512 * 1024
PER_PEER_PER_MIN = 1200  # events taken from one sister in a minute, at most

status = {}  # url -> {"connected", "pulled", "pushed", "error", "since"} for the page


class Closed(Exception):
    pass


class WebSocket:
    """A small RFC 6455 client over an asyncio stream: text frames, masked, pings answered."""

    def __init__(self, reader, writer):
        self.r, self.w = reader, writer

    @classmethod
    async def handshake(cls, reader, writer, host, path="/"):
        key = base64.b64encode(os.urandom(16)).decode()
        writer.write((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: KilojoinRelay\r\n\r\n").encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 60)
        if b" 101" not in head.split(b"\r\n")[0]:
            raise ConnectionError("no WebSocket: " + head.split(b"\r\n")[0].decode(errors="replace")[:80])
        return cls(reader, writer)

    async def send(self, obj):
        data = json.dumps(obj, separators=(",", ":")).encode()
        await self._frame(0x1, data)

    async def _frame(self, op, data):
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x80 | op])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.w.write(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        await self.w.drain()

    async def recv(self):
        """The next text message as JSON (None for one that is not JSON)."""
        buf = b""
        while True:
            h = await self.r.readexactly(2)
            fin, op, n = h[0] & 0x80, h[0] & 0x0F, h[1] & 0x7F
            if n == 126:
                n = struct.unpack(">H", await self.r.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", await self.r.readexactly(8))[0]
            if n > MAX_EVENT * 2:
                raise ConnectionError("frame too large")
            mask = await self.r.readexactly(4) if h[1] & 0x80 else None
            data = await self.r.readexactly(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 0x8:
                raise Closed()
            if op == 0x9:
                await self._frame(0xA, data)
                continue
            if op in (0x0, 0x1):
                buf += data
                if fin:
                    try:
                        return json.loads(buf)
                    except ValueError:
                        return None

    def close(self):
        try:
            self.w.close()
        except Exception:
            pass


async def socks_open(host, port, tls):
    """A stream to host:port through Tor's SOCKS5 Unix socket (Tor resolves the name); TLS for wss."""
    r, w = await asyncio.wait_for(asyncio.open_unix_connection(SOCKS), 10)
    w.write(b"\x05\x01\x00")
    await w.drain()
    if await asyncio.wait_for(r.readexactly(2), 30) != b"\x05\x00":
        raise ConnectionError("SOCKS refused")
    h = host.encode()
    w.write(b"\x05\x01\x00\x03" + bytes([len(h)]) + h + struct.pack(">H", port))
    await w.drain()
    rep = await asyncio.wait_for(r.readexactly(4), 120)
    if rep[1] != 0:
        raise ConnectionError(f"Tor could not reach it (SOCKS error {rep[1]})")
    skip = {1: 4, 4: 16}.get(rep[3])
    if skip is None:
        skip = (await r.readexactly(1))[0]
    await r.readexactly(skip + 2)
    if tls:
        await w.start_tls(ssl.create_default_context(), server_hostname=host)
    return r, w


def split(url):
    """(host, port, path, tls) of a sister's address (already checked by peers.valid)."""
    scheme, rest = url.split("://", 1)
    hostport, _, path = rest.partition("/")
    host, _, port = hostport.partition(":")
    tls = scheme == "wss"
    return host, int(port) if port else (443 if tls else 80), "/" + path, tls


def own_onion():
    """This relay's own onion host, or None before Tor has written it."""
    try:
        with open(OWN_ONION, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def is_self(url, own=None):
    """True for a sister address that is this relay itself (it is skipped, never synced)."""
    own = own if own is not None else own_onion()
    return bool(own) and split(url)[0] == own


class Sync:
    def __init__(self):
        self.cursor = self._load()
        self.queues = {}          # url -> asyncio.Queue of events to push to that sister
        self.origin = OrderedDict()  # event id -> url it came from (the newest 20000)
        self.local_ws = None
        self.local_lock = asyncio.Lock()
        self.tasks = {}

    def _load(self):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                return {k: int(v) for k, v in json.load(f).items() if isinstance(v, int)}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self):
        tmp = STATE_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cursor, f)
            os.replace(tmp, STATE_FILE)
        except OSError:
            pass

    # --- this relay ---------------------------------------------------------------------------

    async def local(self):
        """Stays subscribed to this relay: every new Kilojoin event goes to every sister but its origin.
        Also the connection events pulled from sisters are stored through."""
        while True:
            try:
                r, w = await asyncio.open_connection(*LOCAL)
                ws = await WebSocket.handshake(r, w, "localhost")
                self.local_ws = ws
                await ws.send(["REQ", "live", {"kinds": KINDS, "since": int(time.time()) - 5}])
                while True:
                    m = await ws.recv()
                    if isinstance(m, list) and len(m) >= 3 and m[0] == "EVENT" and isinstance(m[2], dict):
                        ev = m[2]
                        src = self.origin.get(ev.get("id"))
                        for url, q in self.queues.items():
                            if url != src and q.qsize() < 5000:
                                q.put_nowait(ev)
            except (OSError, asyncio.IncompleteReadError, Closed, ConnectionError, asyncio.TimeoutError):
                pass
            self.local_ws = None
            await asyncio.sleep(3)

    async def store(self, ev, url):
        """Hands an event from sister [url] to this relay (strfry checks it and drops repeats)."""
        if not isinstance(ev, dict) or ev.get("kind") not in KINDS or len(json.dumps(ev)) > MAX_EVENT:
            return
        self.origin[ev.get("id")] = url
        while len(self.origin) > 20000:
            self.origin.popitem(last=False)
        async with self.local_lock:
            if self.local_ws:
                try:
                    await self.local_ws.send(["EVENT", ev])
                except (OSError, ConnectionError):
                    pass

    # --- one sister ---------------------------------------------------------------------------

    async def peer(self, url):
        st = status.setdefault(url, {"connected": False, "pulled": 0, "pushed": 0, "error": None, "since": None})
        q = self.queues.setdefault(url, asyncio.Queue())
        delay = 10
        while True:
            ws = None
            try:
                host, port, path, tls = split(url)
                r, w = await socks_open(host, port, tls)
                ws = await WebSocket.handshake(r, w, host, path)
                st.update(connected=True, error=None, since=int(time.time()))
                delay = 10
                await self.session(url, ws, q, st)
            except asyncio.CancelledError:
                if ws:
                    ws.close()
                raise
            except Exception as e:  # noqa: BLE001 — any failure: wait and try again
                st["error"] = (type(e).__name__ + (": " + str(e) if str(e) else ""))[:160]
            st["connected"] = False
            if ws:
                ws.close()
            await asyncio.sleep(delay + random.uniform(0, 5))
            delay = min(delay * 2, 600)

    async def session(self, url, ws, q, st):
        now = int(time.time())
        since = max(self.cursor.get(url, 0) - 600, now - PULL_DAYS * 86400)
        # Pull what it has, newest page first, then stay subscribed for what comes.
        until, budget = None, [time.monotonic(), 0]

        async def take(ev):
            if time.monotonic() - budget[0] > 60:
                budget[0], budget[1] = time.monotonic(), 0
            budget[1] += 1
            if budget[1] > PER_PEER_PER_MIN:
                await asyncio.sleep(max(0, 60 - (time.monotonic() - budget[0])))
                budget[0], budget[1] = time.monotonic(), 0
            await self.store(ev, url)
            st["pulled"] += 1
            t = ev.get("created_at")
            if isinstance(t, int) and t <= now + 600 and t > self.cursor.get(url, 0):
                self.cursor[url] = t

        for _ in range(40):  # at most 40 pages on one connection
            f = {"kinds": KINDS, "since": since, "limit": PAGE}
            if until is not None:
                f["until"] = until
            await ws.send(["REQ", "page", f])
            got, oldest = 0, None
            while True:
                m = await asyncio.wait_for(ws.recv(), 120)
                if not isinstance(m, list) or not m:
                    continue
                if m[0] == "EVENT" and len(m) >= 3 and m[1] == "page":
                    got += 1
                    t = m[2].get("created_at") if isinstance(m[2], dict) else None
                    if isinstance(t, int):
                        oldest = t if oldest is None else min(oldest, t)
                    await take(m[2])
                elif m[0] in ("EOSE", "CLOSED") and len(m) >= 2 and m[1] == "page":
                    break
            await ws.send(["CLOSE", "page"])
            if got < PAGE or oldest is None or oldest <= since:
                break
            until = oldest - 1
        self._save()
        await ws.send(["REQ", "live", {"kinds": KINDS, "since": now}])

        async def pusher():
            while True:
                ev = await q.get()
                await ws.send(["EVENT", ev])
                st["pushed"] += 1

        push = asyncio.create_task(pusher())
        try:
            last_save = time.monotonic()
            while True:
                if push.done():
                    push.result()
                m = await asyncio.wait_for(ws.recv(), 600)  # Tor keeps quiet links; strfry pings
                if isinstance(m, list) and len(m) >= 3 and m[0] == "EVENT" and m[1] == "live":
                    await take(m[2])
                    if time.monotonic() - last_save > 60:
                        self._save()
                        last_save = time.monotonic()
        finally:
            push.cancel()
            self._save()

    # --- the list -----------------------------------------------------------------------------

    async def run(self):
        asyncio.create_task(self.local())
        while True:
            own = own_onion()
            want = [u for u in peers.load() if not is_self(u, own)]
            for url in list(self.tasks):
                if url not in want:
                    self.tasks.pop(url).cancel()
                    self.queues.pop(url, None)
                    status.pop(url, None)
            for url in want:
                if url not in self.tasks:
                    self.tasks[url] = asyncio.create_task(self.peer(url))
            await asyncio.sleep(30)

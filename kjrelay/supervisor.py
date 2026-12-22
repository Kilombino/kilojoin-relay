#!/usr/bin/env python3
"""Kilojoin Relay supervisor: runs strfry and everything around it, in a container with no network.

- strfry listens on 127.0.0.1:7777 inside this container only (network_mode: none).
- Tor reaches it through a Unix socket, /run/kj/relay.sock, proxied here to strfry. The proxy
  refuses connections over MAX_CONNECTIONS and counts connections and bytes.
- Every hour it purges events older than RETENTION_DAYS (`strfry delete --age`).
- Every 10 s it measures the database. At STORAGE_CAP_MB it raises /tmp/kjrelay-full and the
  write policy refuses new events until the hourly purge brings it below 95 % of the cap
  (refuse new writes; nothing younger than the retention is ever deleted to make room, so a
  pool in progress is never cut short).
- /run/kj/stats.sock answers the app's page: GET /stats (JSON) and GET /nip11.
- sync.py keeps this relay and its sister relays (peers.py) in step over Tor: Kilojoin events
  stored on any of them end up on all of them.

Nothing here logs addresses: every connection comes from Tor, through the socket.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings  # noqa: E402
import peers  # noqa: E402
import sync  # noqa: E402

STRFRY = ["/app/strfry", "--config=/opt/kjrelay/strfry.conf"]
DB_DIR = "/app/strfry-db"
RUN_DIR = "/run/kj"
RELAY_SOCK = RUN_DIR + "/relay.sock"
STATS_SOCK = RUN_DIR + "/stats.sock"
FULL_FLAG = "/tmp/kjrelay-full"
CGROUP = "/sys/fs/cgroup"
VERSION = os.environ.get("KJRELAY_VERSION", "dev")

state = {
    "started": int(time.time()),
    "connections": 0,
    "connections_total": 0,
    "connections_refused": 0,
    "bytes_in": 0,
    "bytes_out": 0,
    "events": None,
    "events_at": None,
    "db_used_bytes": None,
    "db_file_bytes": None,
    "full": False,
    "last_purge": None,
    "last_purge_ok": None,
    "cpu_percent": None,
    "memory_bytes": None,
    "memory_limit_bytes": None,
    "cpu_limit": None,
}
conf = settings.load()


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


# --- database size ---------------------------------------------------------------------------

def db_usage():
    """(bytes in use by the database, size of the file). LMDB's file never shrinks: deleted
    events free pages that are reused, so the cap is measured on the pages in use."""
    path = os.path.join(DB_DIR, "data.mdb")
    try:
        st = os.stat(path)
        file_bytes = st.st_blocks * 512
    except OSError:
        return None, None
    try:
        import lmdb

        env = lmdb.open(DB_DIR, readonly=True, lock=True, max_dbs=4096, subdir=True)
        try:
            psize = env.stat()["psize"]
            pages = 0
            with env.begin() as txn:
                s = env.stat()  # the main database: the names of the others
                pages += s["branch_pages"] + s["leaf_pages"] + s["overflow_pages"]
                names = [k for k, _ in txn.cursor()]
                for name in names:
                    try:
                        db = env.open_db(name, txn=txn, create=False)
                        s = txn.stat(db)
                        pages += s["branch_pages"] + s["leaf_pages"] + s["overflow_pages"]
                    except Exception:
                        pass
            return pages * psize, file_bytes
        finally:
            env.close()
    except Exception:
        return file_bytes, file_bytes


# --- resources (this container's cgroup) -------------------------------------------------------

_cpu_prev = None


def resources():
    global _cpu_prev
    usage = None
    for line in (read(CGROUP + "/cpu.stat") or "").splitlines():
        if line.startswith("usage_usec "):
            usage = int(line.split()[1])
    now = time.monotonic()
    if usage is not None:
        if _cpu_prev:
            du, dt = usage - _cpu_prev[0], now - _cpu_prev[1]
            state["cpu_percent"] = round(du / 1e6 / dt * 100, 1) if dt > 0 else None
        _cpu_prev = (usage, now)
    mem = read(CGROUP + "/memory.current")
    state["memory_bytes"] = int(mem) if mem and mem.isdigit() else None
    lim = read(CGROUP + "/memory.max")
    state["memory_limit_bytes"] = int(lim) if lim and lim.isdigit() else None
    cpu_max = (read(CGROUP + "/cpu.max") or "").split()
    if len(cpu_max) == 2 and cpu_max[0].isdigit():
        state["cpu_limit"] = round(int(cpu_max[0]) / int(cpu_max[1]), 2)


# --- strfry commands ---------------------------------------------------------------------------

async def run(*args, timeout=600):
    proc = await asyncio.create_subprocess_exec(
        *STRFRY, *args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    return out.decode(errors="replace") if proc.returncode == 0 else None


async def count_events():
    out = await run("scan", "--count", "{}", timeout=300)
    if out is not None:
        digits = [w for w in out.split() if w.isdigit()]
        if digits:
            state["events"] = int(digits[-1])
            state["events_at"] = int(time.time())


async def purge():
    age = conf["RETENTION_DAYS"] * 86400
    out = await run("delete", f"--age={age}", timeout=1800)
    state["last_purge"] = int(time.time())
    state["last_purge_ok"] = out is not None


def check_cap():
    used, file_bytes = db_usage()
    state["db_used_bytes"], state["db_file_bytes"] = used, file_bytes
    cap = conf["STORAGE_CAP_MB"] * 1024 * 1024
    if used is None:
        return
    if used >= cap and not state["full"]:
        open(FULL_FLAG, "w").close()
        state["full"] = True
    elif state["full"] and used < cap * 0.95:
        try:
            os.unlink(FULL_FLAG)
        except FileNotFoundError:
            pass
        state["full"] = False


async def housekeeping():
    """Every 10 s: settings, resources and the storage cap; every 5 min: the event count;
    every hour (and 20 s after start): the retention purge."""
    global conf
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, check_cap)
    await asyncio.sleep(20)
    await purge()
    n = 0
    while True:
        conf = settings.load()
        resources()
        await loop.run_in_executor(None, check_cap)
        if n % 30 == 0:
            await count_events()
        if n % 360 == 359:
            await purge()
            await loop.run_in_executor(None, check_cap)
            await count_events()
        n += 1
        await asyncio.sleep(10)


# --- Tor -> strfry proxy -----------------------------------------------------------------------

async def pipe(reader, writer, key):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            state[key] += len(data)
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def on_client(reader, writer):
    if state["connections"] >= conf["MAX_CONNECTIONS"]:
        state["connections_refused"] += 1
        writer.close()
        return
    state["connections"] += 1
    state["connections_total"] += 1
    try:
        up_r, up_w = await asyncio.open_connection("127.0.0.1", 7777)
    except OSError:
        state["connections"] -= 1
        writer.close()
        return
    try:
        await asyncio.gather(pipe(reader, up_w, "bytes_in"), pipe(up_r, writer, "bytes_out"))
    finally:
        state["connections"] -= 1


# --- stats for the page ------------------------------------------------------------------------

async def nip11():
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", 7777), 5)
        w.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nAccept: application/nostr+json\r\nConnection: close\r\n\r\n")
        await w.drain()
        head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
        length = 0
        for line in head.split(b"\r\n")[1:]:
            k, _, v = line.partition(b":")
            if k.strip().lower() == b"content-length":
                length = int(v.strip())
        body = await asyncio.wait_for(r.readexactly(length), 5)
        w.close()
        return json.loads(body)
    except Exception:
        return None


async def on_stats(reader, writer):
    try:
        line = await asyncio.wait_for(reader.readline(), 5)
        while (await asyncio.wait_for(reader.readline(), 5)) not in (b"\r\n", b"\n", b""):
            pass
        path = line.split()[1].decode() if len(line.split()) > 1 else "/"
        if path == "/nip11":
            body = await nip11()
        else:
            body = dict(state, version=VERSION, settings=conf,
                        sisters=[dict(sync.status.get(u, {}), url=u, **({"self": True} if sync.is_self(u, own) else {}))
                                 for own in [sync.own_onion()] for u in peers.load()],
                        uptime=int(time.time()) - state["started"],
                        cap_bytes=conf["STORAGE_CAP_MB"] * 1024 * 1024)
        data = json.dumps(body).encode()
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                     + str(len(data)).encode() + b"\r\nConnection: close\r\n\r\n" + data)
        await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()


# --- main --------------------------------------------------------------------------------------

async def main():
    os.umask(0o077)
    for path in (RELAY_SOCK, STATS_SOCK, FULL_FLAG):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
    strfry = await asyncio.create_subprocess_exec(*STRFRY, "relay", stdout=subprocess.DEVNULL)
    for _ in range(100):
        try:
            _, w = await asyncio.open_connection("127.0.0.1", 7777)
            w.close()
            break
        except OSError:
            if strfry.returncode is not None:
                sys.exit(1)
            await asyncio.sleep(0.2)
    relay_srv = await asyncio.start_unix_server(on_client, RELAY_SOCK)
    stats_srv = await asyncio.start_unix_server(on_stats, STATS_SOCK)
    print(f"Kilojoin Relay {VERSION}: strfry up, listening on {RELAY_SOCK}", flush=True)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    tasks = [asyncio.create_task(housekeeping()), asyncio.create_task(strfry.wait()),
             asyncio.create_task(sync.Sync().run())]
    await asyncio.wait([asyncio.create_task(stop.wait()), tasks[1]], return_when=asyncio.FIRST_COMPLETED)
    relay_srv.close()
    stats_srv.close()
    if strfry.returncode is None:
        strfry.terminate()
        try:
            await asyncio.wait_for(strfry.wait(), 20)
        except asyncio.TimeoutError:
            strfry.kill()
        return 0
    return 1  # strfry died on its own: let Docker restart the container


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

"""The sister relays this Kilojoin Relay syncs with (sync.py): one address per line in
/settings/peers.txt, written by the app's page. No file: the defaults. Each line is checked
again here: only wss:// to a host name or ws:// to a v3 .onion, at most MAX of them.
"""

import os
import re

PATH = os.environ.get("KJRELAY_PEERS", "/settings/peers.txt")
DEFAULTS = [
    # Kilowallet's relay (relay.kilombino.com) by its onion: the same strfry, without leaving Tor
    "ws://pf7d47aytdrrlmoa6f23gpsi7bjwvpeo27gnuz4vhh44rtn2r4bdy6qd.onion",
    "ws://p3xwqgeozjqfi5z4yv3hz4ynioyqorkyv7v4abqozs3s3x7gzdzacbad.onion",
]
MAX = 10

_ONION = re.compile(r"ws://[a-z2-7]{56}\.onion(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?")
_WSS = re.compile(r"wss://[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?")


def valid(url):
    return isinstance(url, str) and len(url) <= 200 and bool(_ONION.fullmatch(url) or _WSS.fullmatch(url))


def normalize(raw):
    """What someone typed, tidied (scheme added, host lower-case, no trailing slash); None if not valid."""
    u = (raw or "").strip().rstrip("/")
    if "://" not in u:
        host = u.split("/")[0].split(":")[0]
        u = ("ws://" if host.endswith(".onion") else "wss://") + u
    scheme, _, rest = u.partition("://")
    hostport, sep, path = rest.partition("/")
    u = scheme.lower() + "://" + hostport.lower() + (sep + path if path else "")
    return u if valid(u) else None


def parse(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and valid(line) and line not in out:
            out.append(line)
    return out[:MAX]


def load(path=PATH):
    """The list in use: the file's, or the defaults when there is none. An empty file: no sisters."""
    try:
        with open(path, encoding="utf-8") as f:
            return parse(f.read(65536))
    except OSError:
        return list(DEFAULTS)


def save(urls, path=PATH):
    clean = []
    for u in urls:
        if valid(u) and u not in clean:
            clean.append(u)
    if clean == DEFAULTS:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# Kilojoin Relay sister relays, written by the app's page. One per line.\n")
        f.write("".join(u + "\n" for u in clean[:MAX]))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)

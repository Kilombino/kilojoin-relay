#!/usr/bin/env python3
"""strfry write policy for Kilojoin Relay: only Kilojoin's events, a daily limit per key.

Accepts:
  kind 32022  a pool announcement, with a "d" tag and the tag ["t", "kilojoin"]
  kind 2023   a pool message (NIP-44 encrypted), with a "p" tag (a 64-hex key)
Rejects everything else, events older than the retention (they would be purged at once),
more than PUBKEY_DAILY_LIMIT events per key per UTC day, and every write while the
database is at its storage cap (the supervisor raises /tmp/kjrelay-full).

Nothing is logged: the input carries the connection's source, which this script never reads.
"""

import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings  # noqa: E402

FULL_FLAG = "/tmp/kjrelay-full"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def tag_values(event, name):
    return [t[1] for t in event.get("tags", []) if isinstance(t, list) and len(t) >= 2 and t[0] == name]


def verdict(event, conf, counts, now):
    kind = event.get("kind")
    if kind == 32022:
        if "kilojoin" not in tag_values(event, "t") or not tag_values(event, "d"):
            return "blocked: a kind 32022 event here must be a Kilojoin pool (tags d and t=kilojoin)"
    elif kind == 2023:
        if not any(HEX64.match(str(p)) for p in tag_values(event, "p")):
            return "blocked: a kind 2023 event here must be a Kilojoin message (a p tag)"
    else:
        return "blocked: this relay only keeps Kilojoin events (kinds 2023 and 32022)"
    created = event.get("created_at")
    if not isinstance(created, int) or created < now - conf["RETENTION_DAYS"] * 86400:
        return "invalid: older than this relay keeps events"
    if os.path.exists(FULL_FLAG):
        return "blocked: this relay is full for now, try another relay"
    pubkey = event.get("pubkey", "")
    if counts.get(pubkey, 0) >= conf["PUBKEY_DAILY_LIMIT"]:
        return "rate-limited: too many events from this key today"
    counts[pubkey] = counts.get(pubkey, 0) + 1
    return ""


def main():
    conf, conf_at = settings.load(), time.time()
    counts, day = {}, int(time.time() // 86400)
    for line in sys.stdin:
        now = time.time()
        if now - conf_at > 30:
            conf, conf_at = settings.load(), now
        if int(now // 86400) != day:
            counts, day = {}, int(now // 86400)
        try:
            event = json.loads(line)["event"]
            msg = verdict(event, conf, counts, int(now))
            out = {"id": event["id"], "action": "reject" if msg else "accept", "msg": msg}
        except Exception:  # malformed input: reject what we can identify
            out = {"id": "", "action": "reject", "msg": "error: bad request"}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()

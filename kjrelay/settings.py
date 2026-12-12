"""Kilojoin Relay settings: one KEY=VALUE file written by the panel, read by everything else.

The file is never executed or sourced: every value is parsed as an integer and clamped to its
range, and anything else falls back to the default. The same rules are in the Umbrel app's
exports.sh for the three limits that Docker applies (CPU, memory, Tor bandwidth).
"""

import os

PATH = os.environ.get("KJRELAY_SETTINGS", "/settings/relay.env")

# name: (default, minimum, maximum, applied)
#   applied "live": the relay picks it up within a minute
#   applied "restart": Docker applies it when the app starts (restart the app in Umbrel)
FIELDS = {
    "RETENTION_DAYS": (14, 7, 365, "live"),
    "STORAGE_CAP_MB": (2048, 256, 1048576, "live"),
    "MAX_CONNECTIONS": (300, 16, 5000, "live"),
    "PUBKEY_DAILY_LIMIT": (20000, 1000, 1000000, "live"),
    "CPU_PERCENT": (100, 25, 800, "restart"),
    "MEMORY_MB": (512, 256, 8192, "restart"),
    "BANDWIDTH_KBPS": (1024, 100, 100000, "restart"),
}


def parse(text):
    values = {k: v[0] for k, v in FIELDS.items()}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip()
        if key not in FIELDS:
            continue
        raw = raw.strip().strip("'\"")
        if not raw.isdigit() or len(raw) > 9:
            continue
        _, lo, hi, _ = FIELDS[key]
        values[key] = max(lo, min(hi, int(raw)))
    return values


def load(path=PATH):
    try:
        with open(path, encoding="utf-8") as f:
            return parse(f.read(65536))
    except OSError:
        return parse("")


def render(values):
    lines = ["# Kilojoin Relay settings, written by the app's page. Integers only."]
    for key, (default, lo, hi, applied) in FIELDS.items():
        v = values.get(key, default)
        lines.append(f"{key}={max(lo, min(hi, int(v)))}")
    return "\n".join(lines) + "\n"


def save(values, path=PATH):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(render(values))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)

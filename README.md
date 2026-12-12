# Kilojoin Relay

A Nostr relay only for [Kilojoin](https://github.com/Kilombino/kilojoin) coinjoins, reached only over Tor.
Image: `ghcr.io/kilombino/kilojoin-relay` (amd64 + arm64). Umbrel app: `kilombino-kilojoin-relay` in
[Kilombino's Umbrel store](https://github.com/Kilombino/umbrel-store).

- **strfry** (`ghcr.io/hoytech/strfry`, pinned by digest) with a write policy (`kjrelay/policy.py`) that keeps only
  Kilojoin's events: kind 32022 (a pool, tags `d` and `t=kilojoin`) and kind 2023 (a pool message, a `p` tag), at most
  `PUBKEY_DAILY_LIMIT` per key per UTC day; reads are limited to the same kinds (`filterValidation`).
- **supervisor** (`kjrelay/supervisor.py`) runs strfry on 127.0.0.1 in a container with no network and proxies a Unix
  socket (`/run/kj/relay.sock`, Tor's onion target) to it, refusing connections over `MAX_CONNECTIONS`. Every hour it
  runs `strfry delete --age=<RETENTION_DAYS>`; every 10 s it measures the pages the database uses (LMDB) and, at
  `STORAGE_CAP_MB`, makes the policy refuse new events until the purge brings it under 95 % (refuse new writes: nothing
  younger than the retention is deleted to make room, so a pool in progress is never cut short).
- **page** (`kjrelay/panel.py`): onion address, NIP-11, events, database size, connections, CPU and memory, the
  settings (`/settings/relay.env`, integers only, clamped), a check of the relay over its own onion, and export/import
  of the onion key (`hs_ed25519_secret_key`, checked and its address derived before Tor is restarted with it).

Settings and defaults: retention 14 days (7–365), storage cap 2048 MB, 300 connections, 20,000 events per key per day,
and the Docker limits applied by the Umbrel app on start: 100 % of one CPU, 512 MB, Tor bandwidth 1024 KB/s.

No logs with addresses: strfry and the page run with Docker's `none` logging driver, every client comes through Tor,
and Tor scrubs addresses from its own log (`SafeLogging`).

License: GPL-3.0 (strfry is GPL-3.0).

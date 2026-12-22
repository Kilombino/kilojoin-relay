# Changelog

## 0.2.1
- Sister relays: when the list includes this relay's own onion, the page shows it as "this relay (skipped)" instead of "connecting…" forever. It was always skipped by the sync; now it says so.

## 0.2.0
- Sister relays: the relay keeps the Kilojoin pools and their messages in step with other Kilojoin Relays over Tor, with the list on the page.
- Standalone Docker Compose version and guide (STANDALONE.md).

## 0.1.1
- Exporting and importing the onion key need a confirmation; the page's API is reachable only from Umbrel's app proxy.

## 0.1.0
- First release: a Nostr relay only for Kilojoin (kinds 2023 and 32022), reached only over its own Tor onion.

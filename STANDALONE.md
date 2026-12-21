# Run Kilojoin Relay yourself (no Umbrel, no StartOS)

Kilojoin Relay runs on any Linux machine with Docker: a home server, a Raspberry Pi 4/5 (arm64) or a VPS.
It is the same image and the same three containers as the Umbrel app, and it is reached only over Tor, so you
don't need a domain, a certificate or an open port.

The more relays there are, the more people can find each other's pools. Each Kilojoin Relay keeps in step with
its sister relays (Kilowallet's relay and the community relays by default), so a wallet that knows any one of
them sees every pool.

## What you need

- Linux on amd64 or arm64, with about 512 MB of free memory and 3 GB of disk.
- Docker Engine and Docker Compose v2 (`docker compose version` works). See
  https://docs.docker.com/engine/install/.

## Install

```sh
git clone https://github.com/Kilombino/kilojoin-relay.git
cd kilojoin-relay/standalone
./setup.sh
docker compose up -d
```

`setup.sh` creates `./data` (the database, the onion key, the settings) and gives it to user 1000, which the
containers run as. Tor needs a minute or two to publish the relay's onion address.

## Your relay's address

Open the page at http://127.0.0.1:7177 on the same machine. It shows the relay's address (`ws://….onion`),
whether it answers over Tor, its sister relays and the settings.

The page only listens on 127.0.0.1, because it can export the relay's secret onion key. Never publish port 7177.
From another computer, use an SSH tunnel:

```sh
ssh -L 7177:127.0.0.1:7177 you@your-server
```

and open http://127.0.0.1:7177 on that computer.

To give your relay to the wallets, add its `ws://….onion` address in Kilowallet: Settings → Kilojoin relays →
add. Share it with whoever you want to coinjoin with.

## Sister relays

On the page, under **Sister relays**, you can add other Kilojoin Relays (`ws://….onion`) or `wss://` relays,
remove them, change their order, or go back to the defaults. Only Kilojoin events (kinds 2023 and 32022) are
exchanged, always over Tor.

## Settings

On the page: how many days to keep events (at least 7), the storage cap, connections, and events per key per day.
They apply within a minute.

CPU, memory and Tor bandwidth are Docker limits in `.env` (`KJRELAY_CPUS`, `KJRELAY_MEMORY`,
`KJRELAY_BANDWIDTH_KBPS`). After changing them run `docker compose up -d` again.

## Update

Change `KJRELAY_VERSION` in `.env` to the new version, then:

```sh
git pull
docker compose pull
docker compose up -d
```

The onion key and the database stay in `./data`, so the address doesn't change.

## Back up and move

The relay's address comes from its onion key, `data/tor/relay/hs_ed25519_secret_key`. Keep a copy of it
somewhere safe: it is secret, whoever has it can run a relay at your address. To move the relay to another
machine, export the key on the page (or copy that file) and import it on the new one. Run the relay at one
place at a time.

## Stop or remove

```sh
docker compose down          # stop
docker compose down && rm -rf data   # remove everything, the onion key included
```

## Privacy

There are no accounts and no payments. strfry and the page log nothing, every client comes through Tor, and
Tor removes addresses from its own log. The relay never sees a wallet's IP address.

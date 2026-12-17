# Two-player relay pilot

The normal room still works without a relay. For this pilot, one trusted operator
starts a short-lived UDP forwarder and gives each participant a different pass.
Use matching desktop builds. A six-character Match Lab room code by itself
does not provision a relay. The service does not require Firebase credentials.

## Start a test

On a trusted machine with Python 3.10 or newer, use a new private folder for
each session. The following command only listens on the same machine.

```sh
python3 game_relay.py --passes "$HOME/strikers-pair-1" --minutes 60 --mib 128
```

For an internet test, run the operator command on a host with a reachable
public IPv4 address, replacing the example address. Allow only the chosen UDP
port for the service. Run as a non-administrator. Keep the pass folder outside
the game and web directories and out of shared folders and build archives.

```sh
python3 game_relay.py --bind 0.0.0.0 --public 203.0.113.12 --port 41220 --passes "$HOME/strikers-pair-2" --direct 198.51.100.5:41212
```

- Supply the host's actual public game address and port as `--direct`. The guest
  tries it first and retries through the relay after 1.6 seconds without a welcome.
  Other addresses stay direct. This only handles the initial connection.
- For a forced relay test, omit `--direct` and use the relay address as the
  invitation. This also works when the host has no usable public address.
- Share `relay-host.pass` with the host and `relay-guest.pass` with the guest over
  private channels. These are credentials. Keep each file with its intended player.
  Each player puts their own file beside the executable before creating or joining.
- The host opens F5 and chooses Create room. Wait for the relay-ready message.
  The guest opens F5 and enters the operator's printed address in Join by address.
  Check the lobby route. On Windows the linked private room flow still checks
  approval. If its direct port is unavailable it can advertise the ready relay.
- Keep both clocks accurate. Do not start a match near expiry. At the default
  60 minutes or 128 MiB of outgoing UDP payloads the relay stops, even in play.
  These limits do not include network headers, inbound traffic or VM charges.
  Stop earlier with Ctrl+C. Remove both pass files after testing and shut down
  any rented host separately. A new run makes fresh credentials.
- After a socket change wait eight seconds for the old binding to expire.
  An established match cannot migrate routes. A network blocking outbound UDP
  can prevent both routes. Relay operators see network addresses and timing.
  Only use an operator you trust. A normal direct room can still accept
  direct guests. Use private rooms when approval is required.

## Repeatable checks

From the port folder with an existing test executable and game data, run

```sh
python3 tools/test_game_relay.py
python3 tools/online_smoke.py --relay direct --case pause
python3 tools/online_smoke.py --relay fallback --case pause --netsim 25,5,1
python3 tools/online_smoke.py --relay forced --case guest-leaves
python3 tools/online_smoke.py --relay fallback --case match --record --seed 902
```

Supply `--exe` and `--data` to the smoke tests when the defaults differ. The
tests use loopback, disposable controller identities and no cloud uploads.
Random inputs can produce long overtime. Record route, ping, jitter, drops,
rematch and final hashes in any two-network test. Omit addresses and pass data.

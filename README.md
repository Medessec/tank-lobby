# tank-lobby

The online lobby server for **Tank Starter**, a Godot 4 tank game. This repo is only the server; the game is separate.

One Python file, `tank_lobby_server.py`, no dependencies. It lets copies of the game find each other and
play over the internet where the only way in is HTTPS:

- **game tags**: player names, no two in use at once, no accounts;
- **the list of games** being hosted through it;
- **a relay**: each player, the host included, holds one WebSocket to it, and it passes the game's
  messages between them. The host's game stays the authority, exactly as on a LAN. (Option 1 of the
  three in Kian's brief: the lightest on the machine.)

**The live lobby at https://tank.kian.club is open to everyone.** Leave the join
code blank, open Multiplayer, enter a public Game Tag and press Set.
On private installations players need a **join code** in Settings to claim a tag,
list joinable games or play.
Health and aggregate status are public. The optional `--public-rooms` flag also
publishes connected game tags, map, phase and observer counts at `/tanks/status`.
The relay keeps all player data in memory.

For the live nginx deployment on tanks, see [DEPLOYMENT.md](DEPLOYMENT.md).
It uses port 80 with a loopback relay and enables the public room page.
The instructions below describe the standalone private installation.

## On the "tanks" VM (exe.dev)

Everything below follows Kian's hosting brief.

| | |
|---|---|
| Listens on | **TCP 24547**, all interfaces. exe.dev's HTTPS proxy should forward to this port (it is currently pointed at 80: Kian's side changes that) |
| Health check | `GET /healthz` returns 200 while it runs, for the external monitor at `https://tanks.exe.xyz/healthz` |
| Runs as | system user `tanklobby` (no login, no home), under systemd as `tank-lobby.service`, enabled at boot, `Restart=on-failure` |
| Sandbox | `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, kernel and cgroup protection, only IP and Unix sockets, a system-call filter, no capabilities. `systemd-analyze security` rates it 1.3 ("OK", 0 is best) |
| Limits | `MemoryMax=300M`, 32 tasks. Idle it uses no CPU beyond a keep-alive ping every 15 s per connected player |
| Files | `/opt/tank-lobby/tank_lobby_server.py` (root-owned) and `/etc/tank-lobby/env` (the join code, root:tanklobby 0640). Nothing else |
| Logs | journald only, `journalctl -u tank-lobby`. No names, tags or addresses: lines like "game 3fa2c1d0: a player joined (3 in it)", and one summary every 10 minutes while there is anything going on |
| Client addresses | read from `X-Forwarded-For` (`--trust-proxy`), used only to cap connections and requests per address, never stored or logged |

### Installing (and updating)

From a login on the VM (`ssh exedev@tank.kian.club`; user `exedev` has sudo):

    git clone https://github.com/Medessec/tank-lobby.git ~/tank-lobby     # first time
    cd ~/tank-lobby && git pull                                        # later times
    sudo ./install.sh

`install.sh` creates the user, copies the server to `/opt/tank-lobby/`, installs and enables the unit,
restarts it, and checks that `http://127.0.0.1:24547/healthz` answers. **The first time** it also makes
a random join code in `/etc/tank-lobby/env` and prints it: give that to the players. It never overwrites
that file afterwards. To change the code:

    sudoedit /etc/tank-lobby/env                 # TANKS_JOIN_CODE=whatever-you-like
    sudo systemctl restart tank-lobby

Then ask Kian to point the HTTPS proxy at **port 24547**, and check from anywhere:

    https://tank.kian.club/healthz        ->  {"ok":true}
    https://tank.kian.club/tanks/         ->  {"ok":true,"name":"Tank Starter lobby server","version":2,"code":true,...}

Restarting the service drops games in progress (players return to their menus); the games claim their
tags again by themselves. Kian's overnight reboots therefore end any game still running then.

### Removing it

    sudo systemctl disable --now tank-lobby
    sudo rm -rf /etc/systemd/system/tank-lobby.service /opt/tank-lobby /etc/tank-lobby
    sudo systemctl daemon-reload
    sudo userdel tanklobby

## What it defends against

Everything from the network is treated as hostile:

| | |
|---|---|
| Private installations | Health, aggregate status and the optional public room feed are available. Tag claims, the joinable game list and the relay require the code. |
| Plain requests from one address | 150 a minute, then 429 (`/healthz` is never limited) |
| Connections from one address | 40 at once |
| Tags | 2,000 in all, 12 per address, 2 to 16 characters from a fixed set; free again 90 s after their game stops renewing them |
| Games | 100 at once, 24 connections each |
| Messages | 1 MB at most each. Through the relay, a host may pass 600 a second (bursts of 1,500) and 3 MB/s, a player 240 a second and 400 kB/s. Beyond that, messages are dropped; a connection that keeps it up is closed |
| Slow readers | a player 4 MB behind is dropped; position updates are skipped for one 128 kB behind |
| Idle connections | a WebSocket silent for 75 s is closed (the game answers the server's pings by itself); an HTTP request must arrive within 10 s |
| Bad input | malformed JSON, WebSocket frames or headers end that one connection, never the process |

It never runs a command, never touches the disk after starting, and has no admin endpoints. Players can
only send messages to the others in the game they are in. Inside a game the host's game is trusted, as
on a LAN: a player could cheat at movement (the host does check shots and damage).

## Running it anywhere else

    python3 tank_lobby_server.py                 # port 24547, no join code: anyone can use it
    TANKS_JOIN_CODE=secret python3 tank_lobby_server.py --port 8080

Players then put `http://THAT-MACHINE:24547` (or `:8080`) in the game's Settings, with the code.

## The paths

Each works with or without `/tanks` in front; the game uses `/tanks`.
Join codes in the requests below are only required in private mode.

    GET  /healthz        200 {"ok":true}
    GET  /               status: version, whether a code is needed, how many games
    GET  /status         public room summaries when --public-rooms is enabled
    GET  /games          the list of games                          header X-Join-Code
    POST /tag            {"tag", "token"} -> {"ok", "tag", "token"} or {"ok": false, "reason": "taken" | "invalid" | "full" | "code"}
    POST /release        {"token"}
    GET  /ws             the relay (WebSocket); its first message carries {"op": "host" | "join", "token", "code", ...}

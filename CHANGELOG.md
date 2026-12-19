# Changes

## 3 (game Build 44)
- The game list carries each game's build number (`build`), so players can see which build a game needs.
- Public room page (`--public-rooms`, `/tanks/status`) and the nginx setup for tank.kian.club; open play (`public-play.conf`).

## 2 (game v25)
- Fitted to the "tanks" VM on exe.dev: `/healthz`, HTTPS/WSS only, `--trust-proxy` for X-Forwarded-For.
- Friends only: join code (`TANKS_JOIN_CODE`), checked on tags, the game list and the relay.
- Rate limits per address (requests, connections, tags) and per connection (relay messages and bytes).
- Logs without names, tags or addresses; quiet when idle.
- systemd unit with sandboxing, and `install.sh`.

## 1 (game v24)
- Game tags, the list of online games, and the WebSocket relay.

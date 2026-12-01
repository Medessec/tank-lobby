# Changes

## 2 (game v25)
- Fitted to the "tanks" VM on exe.dev: `/healthz`, HTTPS/WSS only, `--trust-proxy` for X-Forwarded-For.
- Friends only: join code (`TANKS_JOIN_CODE`), checked on tags, the game list and the relay.
- Rate limits per address (requests, connections, tags) and per connection (relay messages and bytes).
- Logs without names, tags or addresses; quiet when idle.
- systemd unit with sandboxing, and `install.sh`.

## 1 (game v24)
- Game tags, the list of online games, and the WebSocket relay.

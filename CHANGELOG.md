# Changes

## 9 (game Build 79)
- The public room page and the game list say "Rain" when a room plays in the rain (the game has had weather since Build 71). Nothing else changes, and nothing needs installing to play: games of Build 79, like those of Builds 70 to 78, can be hosted and joined through versions 3 to 8 too, each build with its own kind. Build 79 sends a few more small messages while vehicles push each other (at most 30 a second) and one a second to compare clocks: well within the limits. (The page's script changed, so `tanks.nginx` has a new hash: `install.sh` puts both in place.)

## 8 (game Build 69)
- The public room page knows the game's one Test mode ("CEF-HQ"; since Build 68 there is no choice of maps for it any more), and says "Night" when a room plays at night. Before this it showed a Test room as "Custom map". Nothing else changes: games of Build 69 can be hosted and joined through versions 3 to 7 too. (The page's script changed, so `tanks.nginx` has a new hash: `install.sh` puts both in place.)

## 7 (game Build 61)
- The public room page knows the game's new Checkpoint Theft mode. Before this it showed such a room as "Custom map". Nothing else changes: games of Build 61 can be hosted and joined through versions 3 to 6 too. (The page's script changed, so `tanks.nginx` has a new hash: `install.sh` puts both in place.)

## Still 6 (game Builds 58 to 60)
- Nothing to install. Builds 58, 59 and 60 speak the same version, so their games can be joined by one another, through lobby versions 3 to 6.

## 6 (game Build 57)
- The public room page knows Test mode on the Hollow. Before this it showed such a room as "Custom map". Nothing else changes: games of Build 57 can be hosted and joined through versions 3 to 5 too.

## 5 (game Build 54)
- The public room page knows the game's new Survival mode ("The Hollow"). Before this it showed such a room as "Custom map". Nothing else changes: games of Build 54 can be hosted and joined through versions 3 and 4 too.

## 4 (game Build 50)
- The public room page knows the game's new Test mode (four maps). Before this it showed such a room as "Custom map". Nothing else changes: games of Build 50 can be hosted and joined through version 3 too.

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

#!/bin/bash
# Installs or updates the Tank Starter lobby server on this machine (the "tanks" VM, Debian 13).
# Run from the git checkout:   cd ~/tank-lobby && git pull && sudo ./install.sh
# Safe to run again: it only copies what changed, and only restarts the service when the server,
# its unit or its drop-ins changed.
#
# What it does:
#   - creates the system user "tanklobby" (no login, no home) if it is not there yet
#   - copies tank_lobby_server.py to /opt/tank-lobby/ (root-owned, read-only to the service)
#   - creates /etc/tank-lobby/env with a random join code, the first time only (it is never overwritten)
#   - installs tank-lobby.service and enables it at boot
#   - on the live nginx setup (/etc/nginx/sites-available/tanks exists, see DEPLOYMENT.md):
#       loopback.conf -> tank-lobby.service.d/local.conf (127.0.0.1, --public-rooms, code required)
#       public-play.conf -> tank-lobby.service.d/public-play.conf, kept in step if it is already
#         installed (open play), or added/removed with --public / --private
#       status.html -> /var/www/tanks/status.html, tanks.nginx -> sites-available/tanks
#         (checked with nginx -t, then nginx reloaded)
#   - restarts the service if needed, and checks /healthz answers
#
# Options:
#   --public    open play: install public-play.conf (no join code)
#   --private   private play: remove public-play.conf (the code in /etc/tank-lobby/env is required)
#   --force     restart even while games are running (restarting drops them)
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mode=keep
force=no
for arg in "$@"; do
	case "$arg" in
		--public) mode=public ;;
		--private) mode=private ;;
		--force) force=yes ;;
		*) echo "unknown option: $arg (use --public, --private, --force)" >&2; exit 2 ;;
	esac
done
if [[ $EUID -ne 0 ]]; then
	echo "Run with sudo: sudo $0 $*" >&2
	exit 1
fi
command -v python3 >/dev/null || { echo "python3 is missing (apt install python3)" >&2; exit 1; }

if git -C "$here" rev-parse --git-dir >/dev/null 2>&1; then
	echo "installing from $(git -C "$here" log -1 --format='%h %s' 2>/dev/null || echo '?')"
	if [[ -n "$(git -C "$here" status --porcelain --untracked-files=no 2>/dev/null)" ]]; then
		echo "warning: the checkout has uncommitted changes; they are installed as they are" >&2
	fi
fi

restart=no
# put SRC at DEST (owner root, MODE) if it differs; returns 0 if it changed
put() {
	local src="$1" dest="$2" mode="$3" group="${4:-root}"
	if [[ -f "$dest" ]] && cmp -s "$src" "$dest"; then
		return 1
	fi
	install -o root -g "$group" -m "$mode" "$src" "$dest"
	echo "updated $dest"
	return 0
}

if ! id -u tanklobby >/dev/null 2>&1; then
	useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin tanklobby
	echo "created user tanklobby"
fi

install -d -o root -g root -m 0755 /opt/tank-lobby
put "$here/tank_lobby_server.py" /opt/tank-lobby/tank_lobby_server.py 0644 && restart=yes

install -d -o root -g tanklobby -m 0750 /etc/tank-lobby
if [[ ! -f /etc/tank-lobby/env ]]; then
	code="$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')"
	umask 027
	printf 'TANKS_JOIN_CODE=%s\n' "$code" > /etc/tank-lobby/env
	chown root:tanklobby /etc/tank-lobby/env
	chmod 0640 /etc/tank-lobby/env
	echo "made a join code: $code   (players put it in the game's Settings; change it in /etc/tank-lobby/env)"
fi

put "$here/tank-lobby.service" /etc/systemd/system/tank-lobby.service 0644 && restart=yes

port=24547
if [[ -f /etc/nginx/sites-available/tanks ]]; then
	dropins=/etc/systemd/system/tank-lobby.service.d
	install -d -o root -g root -m 0755 "$dropins"
	put "$here/loopback.conf" "$dropins/local.conf" 0644 && restart=yes
	if [[ $mode == public || ( $mode == keep && -f "$dropins/public-play.conf" ) ]]; then
		put "$here/public-play.conf" "$dropins/public-play.conf" 0644 && restart=yes
	elif [[ $mode == private && -f "$dropins/public-play.conf" ]]; then
		rm -f "$dropins/public-play.conf"
		echo "removed $dropins/public-play.conf (private play: the join code is required)"
		restart=yes
	fi

	install -d -o root -g root -m 0755 /var/www/tanks
	put "$here/status.html" /var/www/tanks/status.html 0644 || true
	tmp="$(mktemp)"
	cp -p /etc/nginx/sites-available/tanks "$tmp"
	if put "$here/tanks.nginx" /etc/nginx/sites-available/tanks 0644; then
		if nginx -t 2>/dev/null; then
			systemctl reload nginx
			echo "nginx reloaded"
		else
			cp -p "$tmp" /etc/nginx/sites-available/tanks
			echo "nginx -t failed with the new tanks.nginx; put the old one back. nginx -t says:" >&2
			nginx -t >&2 || true
			rm -f "$tmp"
			exit 1
		fi
	fi
	rm -f "$tmp"
fi

systemctl daemon-reload
systemctl enable tank-lobby.service >/dev/null

if ! systemctl is-active --quiet tank-lobby.service; then
	restart=yes
fi
if [[ $restart == yes ]] && systemctl is-active --quiet tank-lobby.service && [[ $force != yes ]]; then
	games="$(python3 -c 'import json,urllib.request; print(json.load(urllib.request.urlopen("http://127.0.0.1:'$port'/tanks/", timeout=2)).get("games", 0))' 2>/dev/null || echo 0)"
	if [[ "$games" != 0 ]]; then
		echo "not restarting: $games game(s) running, and a restart drops them. Run again later, or with --force." >&2
		exit 3
	fi
fi
if [[ $restart == yes ]]; then
	systemctl restart tank-lobby.service
	echo "restarted tank-lobby"
else
	echo "tank-lobby unchanged: not restarted"
fi

for _ in $(seq 1 20); do
	if python3 -c 'import urllib.request,sys; sys.exit(0 if urllib.request.urlopen("http://127.0.0.1:'$port'/healthz", timeout=1).status == 200 else 1)' 2>/dev/null; then
		echo "tank-lobby is running: http://127.0.0.1:$port/healthz answers 200"
		systemctl --no-pager --lines=3 status tank-lobby.service | head -n 3
		exit 0
	fi
	sleep 0.5
done
echo "tank-lobby did not answer on port $port. Its log:" >&2
journalctl -u tank-lobby.service --no-pager -n 30 >&2
exit 1

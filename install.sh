#!/bin/bash
# Installs or updates the Tank Starter lobby server on this machine (the "tanks" VM, Debian 13).
# Run from a checkout of the repo:   sudo ./server/install.sh
# Safe to run again after a `git pull`: it copies the new server over and restarts it.
#
# What it does:
#   - creates the system user "tanklobby" (no login, no home) if it is not there yet
#   - copies tank_lobby_server.py to /opt/tank-lobby/ (root-owned, read-only to the service)
#   - creates /etc/tank-lobby/env with a random join code, the first time only (it is never overwritten)
#   - installs tank-lobby.service, enables it at boot, restarts it, and checks /healthz answers
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ $EUID -ne 0 ]]; then
	echo "Run with sudo: sudo $0" >&2
	exit 1
fi
command -v python3 >/dev/null || { echo "python3 is missing (apt install python3)" >&2; exit 1; }

if ! id -u tanklobby >/dev/null 2>&1; then
	useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin tanklobby
	echo "created user tanklobby"
fi

install -d -o root -g root -m 0755 /opt/tank-lobby
install -o root -g root -m 0644 "$here/tank_lobby_server.py" /opt/tank-lobby/tank_lobby_server.py

install -d -o root -g tanklobby -m 0750 /etc/tank-lobby
if [[ ! -f /etc/tank-lobby/env ]]; then
	code="$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')"
	umask 027
	printf 'TANKS_JOIN_CODE=%s\n' "$code" > /etc/tank-lobby/env
	chown root:tanklobby /etc/tank-lobby/env
	chmod 0640 /etc/tank-lobby/env
	echo "made a join code: $code   (players put it in the game's Settings; change it in /etc/tank-lobby/env)"
fi

install -o root -g root -m 0644 "$here/tank-lobby.service" /etc/systemd/system/tank-lobby.service
systemctl daemon-reload
systemctl enable tank-lobby.service >/dev/null
systemctl restart tank-lobby.service

for _ in $(seq 1 20); do
	if python3 -c 'import urllib.request,sys; sys.exit(0 if urllib.request.urlopen("http://127.0.0.1:24547/healthz", timeout=1).status == 200 else 1)' 2>/dev/null; then
		echo "tank-lobby is running: http://127.0.0.1:24547/healthz answers 200"
		systemctl --no-pager --lines=3 status tank-lobby.service | head -n 3
		exit 0
	fi
	sleep 0.5
done
echo "tank-lobby did not answer on port 24547. Its log:" >&2
journalctl -u tank-lobby.service --no-pager -n 30 >&2
exit 1

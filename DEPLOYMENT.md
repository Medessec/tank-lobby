## Live tanks.exe.xyz deployment

The VM uses nginx on port 80 for both hostnames. Keep the exe.dev port at 80.
The local systemd override in `loopback.conf` lives at
`/etc/systemd/system/tank-lobby.service.d/local.conf`. On its own it requires a
nonempty join code and binds the Python service to 127.0.0.1 on port 24547.
It also enables `--public-rooms` for the website. That flag controls visibility only.

The live VM also loads `public-play.conf` from the same drop-in directory,
after local.conf. This explicitly disables the code requirement for tag claims,
game browsing, hosting and joining. It leaves the private code file on disk
and excludes it from the service environment. Everyone can join any open room.

To restore private play, check /etc/tank-lobby/env for a nonempty code,
update the homepage instructions and run `sudo ./install.sh --private`.
To reopen, run `sudo ./install.sh --public`. Verify the code flag at /tanks/ and
test /tanks/games without credentials. Private mode returns a code error in
the JSON body even though HTTP reports 200.

The VM runs from a git checkout of this repo in ~/tank-lobby (it used to be a
hand-copied tarball; that copy is kept in ~/old-tarball-install). To update:

    cd ~/tank-lobby && git pull && sudo ./install.sh

`install.sh` installs everything above from the checkout: the server,
the unit, local.conf (from loopback.conf), public-play.conf if it is already
installed, status.html and tanks.nginx (after `nginx -t`). It copies only what
changed and restarts the service only when the server, unit or drop-ins
changed. It refuses to restart while games are running unless given
`--force`. `--private` removes public-play.conf; `--public` installs it.
Do not edit the installed copies; edit the repo and run install.sh again.

`tanks.nginx` mirrors /etc/nginx/sites-available/tanks. It proxies /healthz
and /tanks to the service and serves `/var/www/tanks/status.html` at /.
The original site config is saved as tanks.pre-lobby in sites-available.
The public page polls /tanks/status every 15 seconds. It displays the tags
of people currently in rooms, including observers, with the host first.
The host's game tag supplies the room title. The relay only knows how many
people are watching, so it cannot label individual observers. The public
feed has no addresses, room IDs, peer IDs, tag tokens or join credentials.
Run `python3 -m unittest test_public_rooms` to check the public response.

When changing status.html, run `python3 update_csp.py` to refresh the hashes
in tanks.nginx. Install both files together, run sudo nginx -t and then
sudo systemctl reload nginx. Check both public health URLs and confirm the
homepage displays rooms. The previous server, override, page and nginx site
are backed up together in /opt/tank-lobby/before-public-rooms on the VM.

## Live tanks.exe.xyz deployment

The VM uses nginx on port 80 for both hostnames. Keep the exe.dev port at 80.
The local systemd override in `loopback.conf` lives at
`/etc/systemd/system/tank-lobby.service.d/local.conf`. It requires a nonempty
join code and binds the Python service to 127.0.0.1 on port 24547.
The override also enables `--public-rooms`. The VM has a copy of the source
in ~/tank-lobby, based on 29da841 plus the public rooms update. It has no
Git metadata. Keep the updated Python file and override together. Older
versions of the server cannot start with this flag. Use Unix line endings
when uploading sources. Before running sudo bash install.sh, check that the
game count at /tanks/ is zero because restarting disconnects active players.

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

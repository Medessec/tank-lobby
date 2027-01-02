#!/usr/bin/env python3
"""
Tank Starter lobby server
=========================

Lets copies of the game find each other and play over the internet when the only way in is HTTPS:
everything (the list of games, game tags, and the game traffic itself) goes over plain HTTP requests
and WebSockets, which a TLS-terminating proxy such as exe.dev's passes through.

  1. GAME TAGS   A player claims a name ("game tag"). No two players can hold the same one at once.
                 No accounts or passwords; a tag is held while its owner's game keeps checking in, and is
                 free again about a minute and a half after it stops.
  2. GAME LIST   Games being hosted through this server, with their host's tag, map and head count.
  3. RELAY       The host and everyone who joins hold one WebSocket each, and the server passes the game's
                 messages between them. The host's game stays the authority, exactly as on a LAN.

Friends only: set a JOIN CODE (environment variable TANKS_JOIN_CODE, normally from the systemd
EnvironmentFile). Players put the same code in the game's Settings. The public status line and
/healthz need no code. --public-rooms also publishes game tags and room details through /status.

It needs Python 3.8 or newer and nothing else, keeps nothing on disk, and logs no names or addresses.

    python3 tank_lobby_server.py --port 24547 --trust-proxy

Paths (each also works under /tanks/, which is where the game looks):
    GET  /healthz           200 while the server is running (for the host's monitoring)
    GET  /                  a line of status
    GET  /status            public room summary (only with --public-rooms)
    GET  /games             the list of games                     (join code needed)
    POST /tag               claim, keep or change a tag           (join code needed)
    POST /release           give a tag up
    GET  /ws                the relay (a WebSocket)               (join code needed, in its first message)
The join code goes in an "X-Join-Code" header, or in the first WebSocket message as "code".
"""
import argparse
import collections
import hmac
import os
import asyncio
import base64
import hashlib
import json
import logging
import re
import secrets
import socket
import struct
import time

VERSION = 9
PREFIX = "/tanks"
TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-\.]{1,15}$")     # 2 to 16 characters
TAG_SECONDS = 90.0            # a tag nobody has checked in for is free again after this
PUBLIC_MAPS = {"tdm", "race", "theft", "soccer", "rum", "survival", "test", "test_tdm", "test_hill", "test_soccer", "test_range", "test_hollow"}
PUBLIC_STATES = {"lobby", "playing"}
IP_LIKE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
MAX_TAGS = 2000
MAX_GAMES = 100
MAX_IN_GAME = 24              # connections in one game, the host included
MAX_FRAME = 1 << 20           # 1 MB: the largest single message accepted
MAX_BACKLOG = 1 << 22         # 4 MB waiting to be sent to one player: that player is dropped
DROP_BACKLOG = 1 << 17        # 128 kB waiting: position updates (which go stale anyway) are skipped
PING_SECONDS = 15.0           # keeps proxies from closing a quiet connection (a room with nothing happening)
SILENT_SECONDS = 75.0         # a connection that has sent nothing at all for this long is closed
MAX_PER_ADDRESS = 40          # connections from one address at a time
MAX_TAGS_PER_ADDRESS = 12
HTTP_PER_MINUTE = 150         # plain requests from one address (a game browser asks every 3 s, tags every 25 s)
# What one connection may send through the relay, as a steady rate and a burst. Beyond it, messages are
# dropped; a connection that keeps it up for long is closed. (A host of 20 sends around 100 messages and
# 150 kB a second; a player a third of that.)
HOST_RATE = (600, 1500, 3_000_000, 6_000_000)       # messages/s, burst, bytes/s, burst
PLAYER_RATE = (240, 600, 400_000, 1_000_000)
DROPS_BEFORE_CLOSE = 3000

log = logging.getLogger("tanks")


class Tag:
    def __init__(self, tag, address):
        self.tag = tag
        self.token = secrets.token_urlsafe(18)
        self.seen = time.monotonic()
        self.address = address
        self.conn = None          # the relay connection using it, if any (which keeps it alive)


class Game:
    def __init__(self, gid, host):
        self.id = gid
        self.host = host
        self.clients = {}         # peer id -> Conn
        self.info = {"map": "", "night": False, "rain": False, "players": 1, "observers": 0, "slots": 20, "state": "lobby", "v": 0, "build": 0}
        self.started = time.time()

    def listing(self):
        out = dict(self.info)
        out["id"] = self.id
        out["host"] = self.host.tag.tag
        out["connected"] = 1 + len(self.clients)
        return out


class Conn:
    """One player's WebSocket."""
    def __init__(self, reader, writer, address):
        self.reader = reader
        self.writer = writer
        self.address = address
        self.tag = None
        self.game = None
        self.peer = 0             # 1 = the host of its game; otherwise a number the server made up
        self.heard = time.monotonic()
        self.closed = False
        self.rate = PLAYER_RATE
        self.allow_msgs = PLAYER_RATE[1]
        self.allow_bytes = PLAYER_RATE[3]
        self.refilled = time.monotonic()
        self.dropped = 0

    def may_send(self, n):
        """Token buckets: may this connection pass on another message of n bytes?"""
        now = time.monotonic()
        dt, self.refilled = now - self.refilled, now
        r = self.rate
        self.allow_msgs = min(r[1], self.allow_msgs + dt * r[0])
        self.allow_bytes = min(r[3], self.allow_bytes + dt * r[2])
        if self.allow_msgs >= 1 and self.allow_bytes >= n:
            self.allow_msgs -= 1
            self.allow_bytes -= n
            return True
        self.dropped += 1
        return False

    def backlog(self):
        return self.writer.transport.get_write_buffer_size()

    def send(self, opcode, payload):
        if self.closed:
            return
        n = len(payload)
        if n < 126:
            head = struct.pack("!BB", 0x80 | opcode, n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
        try:
            self.writer.write(head + payload)
        except Exception:
            self.closed = True

    def say(self, **message):
        self.send(0x1, json.dumps(message, separators=(",", ":")).encode())

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.writer.write(struct.pack("!BB", 0x88, 0))
            self.writer.close()
        except Exception:
            pass


class Server:
    def __init__(self, args):
        self.args = args
        self.tags = {}            # tag in lower case -> Tag
        self.tokens = {}          # token -> Tag
        self.games = {}           # id -> Game
        self.per_address = {}
        self.relayed = 0
        self.code = os.environ.get("TANKS_JOIN_CODE", "").strip()
        self.asked = {}           # address -> recent request times (plain HTTP)
        self.activity = 0

    def code_ok(self, given):
        if not self.code:
            return True
        return hmac.compare_digest(str(given or "").strip().encode(), self.code.encode())

    def public_name(self, tag):
        # Even a valid game tag could contain an address or a pasted join code.
        name = tag.tag
        if (not TAG_PATTERN.fullmatch(name) or IP_LIKE.search(name.replace(" ", ""))
                or (self.code and self.code.casefold() in name.casefold())):
            return "Anonymous"
        return name

    def public_room(self, game):
        # Build a separate allowlist. The authenticated listing contains a join ID
        # and host-supplied strings, neither of which belongs in the public feed.
        info = game.info
        return {
            "host": self.public_name(game.host.tag),
            "guests": [self.public_name(c.tag) for c in game.clients.values()],
            "map": info["map"] if info["map"] in PUBLIC_MAPS else "unknown",
            "night": info["night"],
            "rain": info["rain"],
            "state": info["state"] if info["state"] in PUBLIC_STATES else "unknown",
            "observers": min(info["observers"], 1 + len(game.clients)),
        }

    def too_many(self, address):
        now = time.monotonic()
        q = self.asked.setdefault(address, collections.deque())
        while q and now - q[0] > 60.0:
            q.popleft()
        q.append(now)
        if len(self.asked) > 5000:
            for a in [a for a, d in self.asked.items() if not d or now - d[-1] > 60.0]:
                del self.asked[a]
        return len(q) > HTTP_PER_MINUTE

    # ------------------------------------------------------------------ tags
    def expire(self):
        now = time.monotonic()
        for key in [k for k, t in self.tags.items() if t.conn is None and now - t.seen > TAG_SECONDS]:
            t = self.tags.pop(key)
            self.tokens.pop(t.token, None)

    def claim(self, wanted, token, address):
        """Returns (Tag or None, reason)."""
        self.expire()
        wanted = " ".join(str(wanted).split())
        if not TAG_PATTERN.match(wanted):
            return None, "invalid"
        mine = self.tokens.get(str(token)) if token else None
        holder = self.tags.get(wanted.lower())
        if holder is not None and holder is not mine:
            return None, "taken"
        if mine is not None:
            if mine.tag.lower() != wanted.lower():          # changing tag: the old one is free at once
                del self.tags[mine.tag.lower()]
                self.tags[wanted.lower()] = mine
            mine.tag = wanted
            mine.seen = time.monotonic()
            return mine, ""
        if len(self.tags) >= MAX_TAGS:
            return None, "full"
        if sum(1 for t in self.tags.values() if t.address == address) >= MAX_TAGS_PER_ADDRESS:
            return None, "full"
        t = Tag(wanted, address)
        self.tags[wanted.lower()] = t
        self.tokens[t.token] = t
        self.activity += 1
        return t, ""

    def release(self, token):
        t = self.tokens.pop(str(token), None)
        if t is not None and t.conn is None:
            self.tags.pop(t.tag.lower(), None)
        elif t is not None:
            self.tokens[t.token] = t

    # ------------------------------------------------------------------ plain HTTP
    async def handle(self, reader, writer):
        peer = writer.get_extra_info("peername") or ("?", 0)
        address = peer[0]
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10.0)
            if len(head) > 8192:
                return
            lines = head.decode("latin-1").split("\r\n")
            parts = lines[0].split(" ")
            if len(parts) < 2:
                return
            method, path = parts[0].upper(), parts[1].split("?")[0]
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            if self.args.trust_proxy and "x-forwarded-for" in headers:
                address = headers["x-forwarded-for"].split(",")[0].strip()
            if path.startswith(PREFIX):
                path = path[len(PREFIX):]
            path = "/" + path.strip("/")
            if path == "/healthz":
                return await self.reply(writer, 200, {"ok": True})
            if path != "/ws" and self.too_many(address):
                return await self.reply(writer, 429, {"ok": False, "reason": "slow down"})
            given_code = headers.get("x-join-code", "")
            body = b""
            length = int(headers.get("content-length", "0") or 0)
            if length > 4096:
                return await self.reply(writer, 413, {"ok": False, "reason": "too long"})
            if length > 0:
                body = await asyncio.wait_for(reader.readexactly(length), 10.0)

            if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                key = headers.get("sec-websocket-key", "")
                accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
                if self.per_address.get(address, 0) >= MAX_PER_ADDRESS:
                    return await self.reply(writer, 429, {"ok": False, "reason": "too many connections"})
                writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % accept).encode())
                self.per_address[address] = self.per_address.get(address, 0) + 1
                try:
                    await self.relay(Conn(reader, writer, address))
                finally:
                    self.per_address[address] -= 1
                    if self.per_address[address] <= 0:
                        del self.per_address[address]
                return
            if method == "OPTIONS":
                return await self.reply(writer, 204, None)
            if method == "GET" and path == "/status" and self.args.public_rooms:
                rooms = [self.public_room(g) for g in self.games.values()]
                return await self.reply(writer, 200, {"ok": True, "rooms": rooms})
            if path == "/" or path == "/hello":
                self.expire()
                players = sum(1 + len(g.clients) for g in self.games.values())
                return await self.reply(writer, 200, {"ok": True, "name": "Tank Starter lobby server", "version": VERSION,
                                                      "code": bool(self.code), "games": len(self.games), "in_games": players})
            if path in ("/games", "/tag") and not self.code_ok(given_code):
                return await self.reply(writer, 200, {"ok": False, "reason": "code"})
            if path == "/games":
                return await self.reply(writer, 200, {"ok": True, "version": VERSION, "games": [g.listing() for g in self.games.values()]})
            if path in ("/tag", "/release") and method == "POST":
                try:
                    data = json.loads(body.decode("utf-8") or "{}")
                    if not isinstance(data, dict):
                        raise ValueError
                except Exception:
                    return await self.reply(writer, 400, {"ok": False, "reason": "bad request"})
                if path == "/release":
                    self.release(data.get("token", ""))
                    return await self.reply(writer, 200, {"ok": True})
                tag, reason = self.claim(data.get("tag", ""), data.get("token", ""), address)
                if tag is None:
                    return await self.reply(writer, 200, {"ok": False, "reason": reason})
                return await self.reply(writer, 200, {"ok": True, "tag": tag.tag, "token": tag.token, "version": VERSION})
            await self.reply(writer, 404, {"ok": False, "reason": "not found"})
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, ValueError):
            pass
        except Exception:
            log.exception("request failed")
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def reply(self, writer, status, data):
        body = b"" if data is None else json.dumps(data, separators=(",", ":")).encode()
        text = {200: "OK", 204: "No Content", 400: "Bad Request", 404: "Not Found", 413: "Too Large", 429: "Too Many Requests"}.get(status, "OK")
        head = ("HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\nCache-Control: no-store\r\n"
                "Access-Control-Allow-Origin: *\r\nAccess-Control-Allow-Headers: Content-Type\r\nConnection: close\r\n\r\n" % (status, text, len(body)))
        writer.write(head.encode() + body)
        try:
            await asyncio.wait_for(writer.drain(), 10.0)
        except Exception:
            pass

    # ------------------------------------------------------------------ the relay
    async def read_message(self, conn):
        """One whole WebSocket message: (opcode, bytes), or (None, None) when the connection is over."""
        r = conn.reader
        opcode = None
        whole = b""
        while True:
            b0, b1 = await r.readexactly(2)
            fin, op = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", await r.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", await r.readexactly(8))[0]
            if n + len(whole) > MAX_FRAME:
                return None, None
            mask = await r.readexactly(4) if b1 & 0x80 else None
            data = await r.readexactly(n) if n else b""
            if mask is not None and n:
                # (undo the masking every WebSocket client applies to what it sends)
                stream = (mask * (n // 4 + 1))[:n]
                data = (int.from_bytes(data, "big") ^ int.from_bytes(stream, "big")).to_bytes(n, "big")
            conn.heard = time.monotonic()
            if op == 0x8:
                return None, None
            if op == 0x9:
                conn.send(0xA, data)
                continue
            if op == 0xA:
                continue
            if op != 0x0:
                opcode = op
                whole = data
            else:
                whole += data
            if fin:
                return opcode, whole

    async def relay(self, conn):
        pinger = asyncio.ensure_future(self.keep_alive(conn))
        try:
            # The first message says who this is and what they want.
            op, data = await asyncio.wait_for(self.read_message(conn), 15.0)
            if op != 0x1:
                return
            hello = json.loads(data.decode("utf-8"))
            if not isinstance(hello, dict):
                return
            if not self.code_ok(hello.get("code", "")):
                conn.say(op="error", reason="code")
                return
            tag = self.tokens.get(str(hello.get("token", "")))
            if tag is None:
                conn.say(op="error", reason="tag")           # no tag, or it ran out: claim one again
                return
            if tag.conn is not None:
                conn.say(op="error", reason="in a game")      # this tag is already connected
                return
            if hello.get("op") == "host":
                if len(self.games) >= MAX_GAMES:
                    conn.say(op="error", reason="full")
                    return
                game = Game(secrets.token_hex(4), conn)
                self.note_info(game, hello.get("info"))
                self.games[game.id] = game
                conn.peer = 1
                conn.rate = HOST_RATE
                conn.allow_msgs, conn.allow_bytes = HOST_RATE[1], HOST_RATE[3]
                self.activity += 1
                log.info("game %s opened (%d games now)", game.id, len(self.games))
            elif hello.get("op") == "join":
                game = self.games.get(str(hello.get("game", "")))
                if game is None:
                    conn.say(op="error", reason="gone")       # that game has ended
                    return
                if 1 + len(game.clients) >= MAX_IN_GAME:
                    conn.say(op="error", reason="full")
                    return
                while True:
                    conn.peer = secrets.randbelow(2 ** 31 - 3) + 2
                    if conn.peer not in game.clients:
                        break
                game.clients[conn.peer] = conn
                game.host.say(op="peer", id=conn.peer, tag=tag.tag)
                self.activity += 1
                log.info("game %s: a player joined (%d in it)", game.id, 1 + len(game.clients))
            else:
                return
            conn.tag = tag
            conn.game = game
            tag.conn = conn
            conn.say(op="ok", id=conn.peer, game=game.id, tag=tag.tag)

            while True:
                op, data = await self.read_message(conn)
                if op is None:
                    break
                if not conn.may_send(len(data)):
                    if conn.dropped > DROPS_BEFORE_CLOSE:
                        log.info("game %s: a connection sent far too much and was closed", game.id)
                        break
                    continue
                if op == 0x2 and len(data) >= 5:
                    self.pass_on(conn, game, data)
                elif op == 0x1 and conn.peer == 1:
                    message = json.loads(data.decode("utf-8"))
                    if not isinstance(message, dict):
                        continue
                    if message.get("op") == "info":
                        self.note_info(game, message.get("info"))
                    elif message.get("op") == "kick":
                        other = game.clients.get(int(message.get("id", 0)))
                        if other is not None:
                            other.close()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, UnicodeDecodeError, json.JSONDecodeError):
            pass
        except Exception:
            log.exception("relay failed")
        finally:
            pinger.cancel()
            self.gone(conn)

    def pass_on(self, conn, game, data):
        """A game message: 4 bytes of who it is for, 1 byte of how it was sent, then the message. It is
        passed on with the 4 bytes changed to who it is FROM."""
        dest = struct.unpack_from("<i", data, 0)[0]
        skippable = (data[4] & 3) != 2                 # position updates: fine to skip for someone who is behind
        out = struct.pack("<i", conn.peer) + data[4:]
        if conn.peer != 1:
            targets = [game.host]                      # players only ever talk to the host
        elif dest > 0:
            targets = [game.clients[dest]] if dest in game.clients else []
        else:
            targets = [c for p, c in game.clients.items() if p != -dest]
        for t in targets:
            waiting = t.backlog()
            if waiting > MAX_BACKLOG:
                log.info("game %s: a player could not keep up and was dropped", game.id)
                t.close()
            elif skippable and waiting > DROP_BACKLOG:
                continue
            else:
                t.send(0x2, out)
                self.relayed += len(out)

    def note_info(self, game, info):
        if not isinstance(info, dict):
            return
        for key, kind, limit in (("map", str, 24), ("state", str, 24)):
            if isinstance(info.get(key), kind):
                game.info[key] = info[key][:limit]
        for key in ("night", "rain"):
            if isinstance(info.get(key), bool):
                game.info[key] = info[key]
        for key in ("players", "observers", "slots", "v", "build"):
            if isinstance(info.get(key), (int, float)):
                game.info[key] = max(0, min(int(info[key]), 9999))

    def gone(self, conn):
        conn.close()
        game = conn.game
        if conn.dropped and game is not None:
            log.info("game %s: %d messages from one connection were over the rate limit and dropped", game.id, conn.dropped)
        if conn.tag is not None:
            conn.tag.conn = None
            conn.tag.seen = time.monotonic()
        if game is None:
            return
        conn.game = None
        if conn.peer == 1:
            # The host has gone: the game is over for everyone in it.
            self.games.pop(game.id, None)
            for c in list(game.clients.values()):
                c.say(op="gone", id=1)
                c.close()
            log.info("game %s closed: the host left after %d min", game.id, (time.time() - game.started) / 60)
        else:
            if game.clients.pop(conn.peer, None) is not None:
                game.host.say(op="gone", id=conn.peer)
                log.info("game %s: a player left (%d in it)", game.id, 1 + len(game.clients))

    async def keep_alive(self, conn):
        try:
            while not conn.closed:
                await asyncio.sleep(PING_SECONDS)
                if time.monotonic() - conn.heard > SILENT_SECONDS:
                    conn.close()
                    return
                conn.send(0x9, b"")
        except asyncio.CancelledError:
            pass

    async def report(self):
        while True:
            await asyncio.sleep(600)
            self.expire()
            if self.activity or self.games:          # (quiet when nothing is happening)
                log.info("last 10 min: %d games now, %d players in them, %d tags held, %.1f MB relayed",
                         len(self.games), sum(1 + len(g.clients) for g in self.games.values()), len(self.tags), self.relayed / 1e6)
            self.relayed = 0
            self.activity = 0


async def run(args):
    server = Server(args)
    listener = await asyncio.start_server(server.handle, args.bind, args.port, limit=1 << 16)
    log.info("Tank Starter lobby server v%d listening on %s:%d; join code %s", VERSION, args.bind, args.port,
             "required" if server.code else "NOT SET (anyone can use it)")
    asyncio.ensure_future(server.report())
    async with listener:
        await listener.serve_forever()


def main():
    p = argparse.ArgumentParser(description="Tank Starter lobby server: game tags, the list of online games, and the relay.")
    p.add_argument("--port", type=int, default=24547)
    p.add_argument("--bind", default="0.0.0.0", help="address to listen on")
    p.add_argument("--trust-proxy", action="store_true", help="take players' addresses from X-Forwarded-For (only behind a proxy you trust, e.g. exe.dev's)")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--public-rooms", action="store_true", help="publish connected game tags and room details at /status")
    args = p.parse_args()
    # (Under systemd the journal adds its own timestamps.)
    stamp = "" if os.environ.get("INVOCATION_ID") else "%(asctime)s "
    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO, format=stamp + "%(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

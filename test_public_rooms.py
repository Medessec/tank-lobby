"""Public feed contract. Run with python3 -m unittest test_public_rooms."""
import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from tank_lobby_server import PUBLIC_MAPS, Game, Server, Tag


class PublicRooms(unittest.TestCase):
    def setUp(self):
        self.server = Server(SimpleNamespace(public_rooms=True, trust_proxy=False))
        self.server.code = "test-code"
        host = SimpleNamespace(tag=Tag("Alice", "192.0.2.1"))
        self.game = Game("private-id", host)
        self.game.clients[4321] = SimpleNamespace(tag=Tag("Bob", "2001:db8::1"))
        self.server.games[self.game.id] = self.game
        self.server.claim("Browsing", "", "192.0.2.2")
        self.server.note_info(self.game, {"map": "race", "state": "playing", "observers": 1})

    async def get(self, path):
        listener = await asyncio.start_server(self.server.handle, "127.0.0.1", 0)
        async with listener:
            reader, writer = await asyncio.open_connection(*listener.sockets[0].getsockname())
            writer.write(("GET /tanks/" + path + " HTTP/1.1\r\nHost: localhost\r\n\r\n").encode())
            header, body = (await reader.read()).split(b"\r\n\r\n", 1)
            writer.close()
            await writer.wait_closed()
            self.assertIn(b"Cache-Control: no-store", header)
            return int(header.split()[1]), json.loads(body)

    def test_public_fields_only(self):
        self.game.info["extra"] = "private"
        self.assertEqual(asyncio.run(self.get("status")), (200, {"ok": True, "rooms": [
            {"host": "Alice", "guests": ["Bob"], "map": "race", "night": False, "rain": False, "state": "playing", "observers": 1}
        ]}))
        self.assertEqual(asyncio.run(self.get("games"))[1], {"ok": False, "reason": "code"})

    def test_game_list_carries_build(self):
        self.server.note_info(self.game, {"v": 32, "build": 44})
        self.assertEqual((self.game.listing()["v"], self.game.listing()["build"]), (32, 44))
        self.server.note_info(self.game, {"build": "44; rm -rf"})
        self.assertEqual(self.game.listing()["build"], 44)
        self.assertNotIn("build", self.server.public_room(self.game))

    def test_rain_is_yes_or_no(self):
        self.server.note_info(self.game, {"map": "test", "rain": True})
        self.assertIs(self.server.public_room(self.game)["rain"], True)
        self.assertIs(self.game.listing()["rain"], True)
        self.server.note_info(self.game, {"rain": "192.0.2.1"})
        self.assertIs(self.server.public_room(self.game)["rain"], True)

    def test_night_is_yes_or_no(self):
        self.server.note_info(self.game, {"map": "test", "night": True})
        self.assertIs(self.server.public_room(self.game)["night"], True)
        self.assertIs(self.game.listing()["night"], True)
        self.server.note_info(self.game, {"night": "192.0.2.1"})
        self.assertIs(self.server.public_room(self.game)["night"], True)

    def test_sensitive_strings(self):
        self.game.host.tag.tag = "192.0.2.1"
        self.game.clients[4321].tag.tag = "test-code"
        self.server.note_info(self.game, {"map": "secret", "state": "192.0.2.1", "observers": 999})
        self.assertEqual(self.server.public_room(self.game), {
            "host": "Anonymous", "guests": ["Anonymous"], "map": "unknown", "night": False, "rain": False,
            "state": "unknown", "observers": 2
        })

    def test_every_public_map_has_a_name_on_the_page(self):
        page = (Path(__file__).resolve().parent / "status.html").read_text(encoding="utf-8")
        for name in PUBLIC_MAPS:
            self.assertIn("['%s', '" % name, page)
            self.server.note_info(self.game, {"map": name})
            self.assertEqual(self.server.public_room(self.game)["map"], name)

    def test_empty_and_opt_in(self):
        self.server.games.clear()
        self.assertEqual(asyncio.run(self.get("status")), (200, {"ok": True, "rooms": []}))
        self.server.args.public_rooms = False
        self.assertEqual(asyncio.run(self.get("status"))[0], 404)

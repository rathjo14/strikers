"""Local Match Lab profiles. Serve only the private viewer and the current game's controller slots."""
import json
import re
import secrets
import sqlite3
import time
import unicodedata
import uuid
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Profiles:
    def __init__(self, path, pads):
        self.path = path
        self.pads = pads
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS players (
                    id TEXT PRIMARY KEY, nickname TEXT NOT NULL, lookup TEXT UNIQUE NOT NULL
                );
                CREATE TABLE IF NOT EXISTS assignments (
                    game TEXT NOT NULL, pad INTEGER NOT NULL, player TEXT NOT NULL REFERENCES players(id),
                    PRIMARY KEY (game, pad), UNIQUE (game, player)
                );
            """)

    def read(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            players = dict(db.execute("SELECT id, nickname FROM players ORDER BY lookup"))
            assignments = {}
            for game, pad, player in db.execute("SELECT game, pad, player FROM assignments"):
                if game in self.pads and self.pads[game][pad] in (0, 1):
                    assignments.setdefault(game, {})[str(pad)] = player
            return {"players": players, "assignments": assignments, "revision": db.execute("PRAGMA user_version").fetchone()[0]}

    def save(self, change):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            revision = db.execute("PRAGMA user_version").fetchone()[0]
            if change.get("revision") != revision:
                raise ValueError("Another window saved a change. Refresh this page before editing.")
            if change.get("action") == "player":
                name = change.get("name")
                if not isinstance(name, str):
                    raise ValueError("Enter a nickname.")
                name = " ".join(unicodedata.normalize("NFKC", name).split())
                if not 1 <= len(name) <= 24 or not name.isprintable() or "@" in name:
                    raise ValueError("Use a nickname of 1 to 24 characters. Leave out email addresses.")
                key = name.casefold()
                player = change.get("id")
                if key in ("cpu", "guest") or db.execute(
                        "SELECT 1 FROM players WHERE lookup=? AND id<>?", (key, player or "")).fetchone():
                    raise ValueError("Choose a different nickname. This one is in use.")
                if player:
                    if not db.execute("UPDATE players SET nickname=?, lookup=? WHERE id=?", (name, key, player)).rowcount:
                        raise ValueError("Unknown profile.")
                else:
                    player = uuid.uuid4().hex
                    db.execute("INSERT INTO players VALUES (?,?,?)", (player, name, key))
            elif change.get("action") == "assign":
                game, slots = change.get("game"), change.get("slots")
                if game not in self.pads or not isinstance(slots, dict):
                    raise ValueError("Unknown game or controller.")
                allowed = {str(i) for i, side in enumerate(self.pads[game]) if side in (0, 1)}
                if not allowed or set(slots) != allowed:
                    raise ValueError("Choose a player or Guest for each controller.")
                active = [v for v in slots.values() if v]
                if len(set(active)) != len(active):
                    raise ValueError("A player can use only one controller per game.")
                db.execute("DELETE FROM assignments WHERE game=?", (game,))
                for pad, player in slots.items():
                    if player != "":
                        db.execute("INSERT INTO assignments VALUES (?,?,?)", (game, int(pad), player))
            else:
                raise ValueError("Unknown change.")
            db.execute("PRAGMA user_version = %d" % (revision + 1))
        return self.read()


class Viewer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, mime="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        if self.headers.get("Host") != self.server.host or not self.path.startswith(self.server.prefix):
            return None
        self.server.last_use = time.monotonic()
        return self.path[len(self.server.prefix):]

    def do_GET(self):
        route = self.route()
        if route == "profiles":
            self.reply(json.dumps(self.server.profiles.read()).encode())
        elif route == "ping":
            self.reply(b"{}")
        elif route in ("", "index.html"):
            self.reply((self.server.folder / "index.html").read_bytes(), "text/html")
        elif route == "data/index.js" or (route and re.fullmatch(r"data/\d+-\d+\.js", route)
                                          and route[5:-3] in self.server.profiles.pads):
            self.reply((self.server.folder / route).read_bytes(), "text/javascript")
        else:
            self.send_error(404)

    def do_POST(self):
        if (self.route() != "profiles" or self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get_content_type() != "application/json"):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError("Invalid change.")
            change = json.loads(self.rfile.read(size))
            if not isinstance(change, dict):
                raise ValueError("Invalid change.")
            data = self.server.profiles.save(change)
        except ValueError as error:
            self.reply(json.dumps({"error": str(error)}).encode(), status=400)
        except (sqlite3.Error, TypeError):
            self.reply(b'{"error":"Could not save. Refresh and try again."}', status=400)
        else:
            self.reply(json.dumps(data).encode())


def local_server(folder, database, rows):
    profiles = Profiles(database, {row[0]: row[-1]["pads"] for row in rows})
    server = ThreadingHTTPServer(("127.0.0.1", 0), Viewer)
    server.folder = folder
    server.profiles = profiles
    server.host = "127.0.0.1:%d" % server.server_port
    server.prefix = "/" + secrets.token_hex(16) + "/"
    server.last_use = time.monotonic()
    server.timeout = 5
    return server


def open_viewer(folder, database, rows):
    with local_server(folder, database, rows) as server:
        url = "http://" + server.host + server.prefix
        print("My Matches is open on this PC. Close this window to stop it.\n" + url, flush=True)
        webbrowser.open(url)
        try:
            while time.monotonic() - server.last_use < 240:
                server.handle_request()
        except KeyboardInterrupt:
            pass

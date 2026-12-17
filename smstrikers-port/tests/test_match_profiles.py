"""Local profile persistence, controller attribution and the private viewer."""
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from match_profiles import Profiles, local_server


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "profiles.sqlite3"
        self.pads = {"10-1": [0, 1, -1, -1], "10-2": [-1, 1, 1, -1]}
        self.store = Profiles(self.path, self.pads)
        self.a = next(iter(self.save(action="player", name="  Alex ")["players"]))
        self.b = next(k for k in self.save(action="player", name="Sam")["players"] if k != self.a)

    def save(self, **change):
        return self.store.save(dict(revision=self.store.read()["revision"], **change))

    def test_rename_and_guest_removal_persist(self):
        self.save(action="assign", game="10-1", slots={"0": self.a, "1": self.b})
        self.save(action="assign", game="10-2", slots={"1": self.a, "2": self.b})
        self.save(action="player", id=self.b, name="Lee")
        state = Profiles(self.path, self.pads).read()
        self.assertEqual({self.a: "Alex", self.b: "Lee"}, state["players"])
        self.assertEqual({"10-1": {"0": self.a, "1": self.b},
                          "10-2": {"1": self.a, "2": self.b}}, state["assignments"])
        state = self.save(action="assign", game="10-1", slots={"0": "", "1": self.a})
        self.assertEqual({"1": self.a}, state["assignments"]["10-1"])
        self.assertEqual({}, Profiles(self.path, {}).read()["assignments"])

    def test_stale_and_invalid_updates_leave_history_alone(self):
        state = self.save(action="assign", game="10-1", slots={"0": self.a, "1": self.b})
        for slots in [{"0": self.a}, {"0": self.a, "2": self.b}, {"0": self.a, "1": self.a},
                      {"0": self.b, "1": "unknown"}]:
            with self.assertRaises((ValueError, sqlite3.IntegrityError)):
                self.save(action="assign", game="10-1", slots=slots)
        with self.assertRaises(ValueError):
            self.store.save(dict(action="player", revision=2, name="Stale"))
        for name in ("ALEX", "Guest", "cpu", "a@b.invalid", " ", "x"*25):
            with self.assertRaises(ValueError):
                self.save(action="player", name=name)
        self.assertEqual(self.store.read(), state)

    def test_private_routes(self):
        with local_server(self.folder, self.path, [[k, {"pads": v}] for k, v in self.pads.items()]) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def request(path, origin=None):
                    conn = HTTPConnection(server.host, timeout=5)
                    with closing(conn):
                        if origin:
                            change = dict(action="player", name="New", revision=2)
                            conn.request("POST", path, json.dumps(change),
                                         {"Content-Type": "application/json", "Origin": origin})
                        else:
                            conn.request("GET", path)
                        result = conn.getresponse()
                        return result.status, result.read()
                url = server.prefix + "profiles"
                self.assertEqual(404, request("/profiles")[0])
                self.assertEqual(404, request(server.prefix + "profiles.sqlite3")[0])
                self.assertEqual(403, request(url, "https://example.invalid")[0])
                self.assertEqual(self.store.read(), json.loads(request(url)[1]))
                self.assertEqual(200, request(url, "http://" + server.host)[0])
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()

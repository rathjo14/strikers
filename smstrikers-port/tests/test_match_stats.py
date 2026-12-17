"""Match lab tests. Run with python -B tests/test_match_stats.py from smstrikers-port."""
import collections
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import match_stats as lab
import match_history as history


class MatchLabTests(unittest.TestCase):
    def test_repeat_schedule(self):
        standard = lab.schedule(lab.games_per_team())
        games = lab.schedule(lab.games_per_team(per_pair=20))
        self.assertEqual(992, len(standard))
        self.assertEqual(standard, games[:992])
        self.assertEqual(9920, len({m["seed"] for m in games}))
        counts = collections.Counter(((m["team1"], m["sidekick1"]), (m["team2"], m["sidekick2"])) for m in games)
        self.assertEqual({(a, b): 10 for a in lab.COMBOS for b in lab.COMBOS if a != b}, counts)
        self.assertEqual(256, len(lab.schedule(lab.games_per_team(16))))
        for n in (0, -2, 3, 4.5):
            with self.assertRaises(SystemExit):
                lab.games_per_team(per_pair=n)
        with self.assertRaises(SystemExit):
            lab.games_per_team(62, 4)

    def test_targeted_schedule(self):
        pair = lab.matchup(["peach:toad", "luigi:koopa"], 100)
        games = lab.schedule(lab.games_per_team(per_pair=100), pair)
        self.assertEqual(100, len(games))
        self.assertEqual(50, sum(m["team1"] == "luigi" for m in games))
        self.assertEqual(100, len({m["seed"] for m in games}))
        league = lab.schedule(lab.games_per_team(per_pair=4))
        self.assertEqual(games[:4], [league[m["index"]] for m in games[:4]])
        for teams in (["peach:toad"] * 2, ["toad:peach", "luigi:koopa"]):
            with self.assertRaises(SystemExit):
                lab.matchup(teams, 4)
        with self.assertRaises(SystemExit):
            lab.matchup(pair, None)
        with self.assertRaises(SystemExit):
            lab.compare("league", {}, "pair", {"pair": pair})

    def test_queue_sizes(self):
        path = self.root / "runs.json"
        path.write_text(json.dumps([{"label": "league", "per_pair": 20, "headless": True},
                                    {"label": "pair", "per_pair": 100, "pair": ["peach:toad", "luigi:koopa"]}]))
        args = mock.Mock(file=path, out=self.root, exe=str(self.exe), data=str(self.exe), jobs=10)
        with mock.patch.object(lab.subprocess, "call", return_value=0) as call, contextlib.redirect_stdout(io.StringIO()):
            lab.queue(args)
        progress = json.loads((self.root / "progress" / "queue.json").read_text())
        self.assertIn("--headless", call.call_args_list[0].args[0])
        self.assertNotIn("--headless", call.call_args_list[1].args[0])
        self.assertEqual([9920, 100], [r["total"] for r in progress["runs"]])
        self.assertEqual(["--pair", "peach:toad", "luigi:koopa", "--per-pair", "100"], call.call_args.args[0][-5:])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.batch = self.root / "sample"
        self.exe = self.root / "build"
        self.exe.write_bytes(b"test")

    def run_lab(self, *args):
        cmd = ["match_stats.py", "--exe", str(self.exe), "--data", str(self.exe),
               "--out", str(self.root), "run", "sample", "--jobs", "1", *args]
        with mock.patch.object(sys, "argv", cmd), mock.patch.object(lab, "git", return_value=""), \
                mock.patch.object(lab, "write_tables"), mock.patch.object(lab, "summary"), contextlib.redirect_stdout(io.StringIO()):
            lab.main()

    def test_headless_settings(self):
        with mock.patch.object(lab, "play", side_effect=lambda job: job[0]) as play:
            self.run_lab("--limit", "1", "--headless")
            switches = play.call_args.args[0][-1]
            self.assertEqual("null", switches["STRIKERS_BACKEND"])
            self.assertEqual("dummy", switches["SDL_VIDEO_DRIVER"])
            self.assertEqual("software", switches["SDL_RENDER_DRIVER"])
            with self.assertRaisesRegex(SystemExit, "different settings"):
                self.run_lab("--limit", "2")
            with self.assertRaisesRegex(SystemExit, "null backend"):
                self.run_lab("--headless", "--set", "STRIKERS_BACKEND=vulkan")

    def test_resume_before_first_checkpoint(self):
        first = lab.schedule(1)[0]
        report = ["[report] match format=4"]
        for side in (1, 2):
            names = [first["team%d" % side]] + [first["sidekick%d" % side]] * 3 + ["goalie"]
            report.extend("[report] player class=" + name for name in names)
        report.append("[report] end")

        def interrupt(job):
            self.assertEqual("1", job[-1]["STRIKERS_MATCH_FAST"])
            path = self.batch / "raw" / "0000.txt"
            path.parent.mkdir()
            path.write_text("\n".join(report))
            raise RuntimeError("interrupted")

        with mock.patch.object(lab, "play", side_effect=interrupt), self.assertRaises(RuntimeError):
            self.run_lab("--limit", "1")
        with mock.patch.object(lab, "play", side_effect=lambda job: job[0]) as play, mock.patch.object(lab, "derive"):
            self.run_lab("--limit", "2", "--per-pair", "4")
            self.assertEqual(1, play.call_count)
            self.assertEqual(2, play.call_args.args[0][0]["seed"])
        current = json.loads((self.batch / "matches.json").read_text())
        self.assertEqual([1, 2], [m["seed"] for m in current["matches"]])
        self.assertEqual(124, current["games"])
        self.exe.write_bytes(b"different")
        with self.assertRaisesRegex(SystemExit, "rebuilt"):
            self.run_lab("--limit", "3")

    def recording(self, stamp):
        lines = ["[history] mode=grudge id=%d-111 started=%d build=test stadium=1 pad0=0 pad1=1 pad2=-1 pad3=-1" % (stamp, stamp)]
        for t in ("0.1", "0.2"):
            lines.append("[track] t=%s o=- b=80080000a p=%s" % (t, "8008000" * 10))
        lines.extend(["[play] t=0.2 k=goal s=0 p=0 x=1 y=1 for=0 by_s=0 by_p=0 worth=2",
                      "[report] match format=5 n=1 score0=2 score1=0 time=120 capped=0 roles=1 goalie0=wall goalie1=standard"])
        for side, team in enumerate([["mario", "toad"], ["luigi", "koopa"]]):
            for slot, name in enumerate([team[0]] + [team[1]] * 3 + ["goalie"]):
                lines.append("[report] player side=%d slot=%d class=%s" % (side, slot, name))
        lines.append("[report] end n=1")
        return "\n".join(lines) + "\n"

    def test_private_history(self):
        target = self.root / "board"
        self.assertEqual(0, history.build(self.root, target)[1])
        for name, stamp in (("first.txt", 10), ("copy.txt", 10), ("rematch.txt", 15), ("active.part", 20)):
            (self.root / name).write_text(self.recording(stamp))
        for _ in range(2):
            page, count = history.build(self.root, target)
            self.assertEqual(2, count)
            self.assertTrue(page.is_file())
            index = (target / "data" / "index.js").read_text()
            data = json.loads(index[len("BOARD.index("):-3])
            self.assertEqual([], data["versions"])
            self.assertEqual(["15-111", "10-111"], [r[0] for r in data["history"]])
        row, plays, track = history.read_game(self.root / "first.txt")
        self.assertEqual([0, 1, -1, -1], row[-1]["pads"])
        self.assertEqual([2, 0], row[5:7])
        self.assertEqual(2, plays[0][10])
        self.assertTrue(track)

    def test_incomplete_history(self):
        raw = self.recording(12)
        path = self.root / "bad.txt"
        for broken in (raw.split("[report] end")[0], raw + raw, raw.replace("capped=0", "capped=1"),
                       raw.replace("slot=4", "slot=3"), raw.replace("end n=1", "end n=2"),
                       raw.replace("mode=grudge", "mode=demo")):
            path.write_text(broken)
            with self.assertRaises(ValueError):
                history.read_game(path)

    def test_verify_checks_track_and_seed(self):
        data = {"matches": lab.schedule(1)[:1]}
        report = "[report] match format=4\n" + "[report] player\n" * 10 + "[report] end\n"
        original = self.root / "original"
        for folder in (self.batch, original):
            lab.save(self.root, folder.name, data)
            (folder / "raw").mkdir()
            (folder / "raw" / "0000.txt").write_text("[track] t=0\n" + report)
        with contextlib.redirect_stdout(io.StringIO()):
            lab.verify(self.batch, original)
        (self.batch / "raw" / "0000.txt").write_text(report)
        with self.assertRaisesRegex(SystemExit, "differs"):
            lab.verify(self.batch, original)
        data["matches"][0]["seed"] = 9
        lab.save(self.root, "sample", data)
        with self.assertRaisesRegex(SystemExit, "seeds"):
            lab.verify(self.batch, original)


if __name__ == "__main__":
    unittest.main()

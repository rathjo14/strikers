"""Offline checks for linked local matches. No calls to Firebase."""
from contextlib import ExitStack
import io
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock
from urllib.error import HTTPError

import test_match_stats
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import match_link as m


class ResponseTests(unittest.TestCase):
    def test_self_test_reports_last_step_before_keychain_wait(self):
        output = io.StringIO()
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(sys, "stdout", output), \
                mock.patch.object(m, "mac_https"), mock.patch.object(m, "matrix", return_value=(1, "1")), \
                mock.patch.object(m, "protect", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                m.self_test()
        self.assertIn("Keychain", output.getvalue().splitlines()[-1])
        self.assertNotIn("passed", output.getvalue())

    def test_self_test_without_console(self):
        with mock.patch.object(sys, "stdout", None), mock.patch.object(m, "mac_https"), \
                mock.patch.object(m, "matrix", return_value=(1, "1")) as qr, \
                mock.patch.object(m, "protect", return_value=b"test") as protect:
            self.assertEqual(m.self_test(), 0)
            protect.reset_mock()
            qr.return_value = (0, "")
            self.assertEqual(m.self_test(), 1)
            protect.assert_not_called()

    def test_pairing_opens_on_firebase_auth_domain(self):
        key = "fe" * 32
        url = m.make_url(key, 3, 123)
        self.assertTrue(url.startswith("https://strikers-match-lab.firebaseapp.com/#pair="))
        self.assertTrue(url.endswith("&pad=3&at=123"))
        self.assertNotIn(key, url)

    def test_only_explicit_refusal_discards_a_result(self):
        with mock.patch.object(m.request, "build_opener") as opener:
            for body, expected in [(b"<html>Forbidden</html>", HTTPError),
                                   (b'{"error":{"status":"PERMISSION_DENIED"}}', m.Rejected)]:
                opener.return_value.open.side_effect = HTTPError(m.ENDPOINT, 403, "", {}, io.BytesIO(body))
                with self.assertRaises(expected):
                    m.call("submit", game={})


@unittest.skipUnless(sys.platform == "darwin", "macOS login Keychain")
class MacTests(unittest.TestCase):
    def test_authenticated_storage(self):
        from cryptography.exceptions import InvalidTag
        payload = b"private queued game" * 10000
        saved = m.protect(payload)
        self.assertNotEqual(saved, m.protect(payload))
        m.mac_key.cache_clear()
        self.assertEqual(m.protect(saved, True), payload)
        with self.assertRaises(InvalidTag):
            m.protect(saved[:-1] + bytes([saved[-1] ^ 1]), True)

    def test_guest_needs_no_keychain(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(m, "mac_key") as key:
            folder = Path(temp)
            app = m.Companion(folder, folder)
            self.assertFalse(app.vault.exists())
            key.assert_not_called()


class LinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ipc = self.root / "ipc"
        self.ipc.mkdir()
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        if sys.platform == "darwin":
            contexts.enter_context(mock.patch.object(m, "mac_key", return_value=bytes(range(32))))
        elif sys.platform != "win32":
            import base64
            contexts.enter_context(mock.patch.object(m, "protect",
                lambda b, decrypt=False: base64.b64decode(b) if decrypt else base64.b64encode(b)))
        self.api = contexts.enter_context(mock.patch.object(m, "call"))
        self.app = m.Companion(self.root, self.ipc)

    def link(self, pad, remember=True):
        self.api.return_value = dict(pad=pad, alias=f"Test{pad}", expires=int(time.time())+600,
                                     remember=remember)
        self.app.status(str(pad), str(pad)*64)

    def test_presence_only_during_online_play(self):
        self.link(1)
        self.api.reset_mock()
        self.app.presence()
        self.api.assert_not_called()
        activity = self.ipc / "activity.txt"
        activity.write_text("ready")
        self.api.return_value = dict(alias="Test1", players=[
            dict(id="a"*24, alias="Some Friend", state="playing")],
            invite=dict(alias="Host",code="ABC234"))
        self.app.presence()
        directory = self.ipc / "directory.txt"
        snapshot = directory.read_text()
        self.assertIn("invite ABC234 Host",snapshot)
        self.assertIn("playing "+"a"*24+" Some Friend",snapshot)
        self.assertNotIn("1"*64,snapshot)
        self.app.presence()
        self.api.assert_called_once_with("room",key="1"*64,op="presence",state="ready")
        activity.write_text("off")
        self.app.presence()
        self.api.assert_called_with("room",key="1"*64,op="leave")
        self.assertFalse(directory.exists())

    def test_revoked_and_targeted_invites(self):
        self.link(1)
        (self.ipc/"activity.txt").write_text("ready")
        self.api.return_value = dict(code="ABCD23")
        (self.ipc/"room.txt").write_text("10 invite "+"f"*24)
        self.app.rooms()
        self.api.assert_called_with("room", op="invite", key="1"*64, target="f"*24)
        self.assertEqual((self.ipc/"invite.txt").read_text().strip(),"10 sent ABCD23")
        self.api.side_effect=m.Rejected("PERMISSION_DENIED")
        self.app.presence()
        self.assertEqual(self.app.roster,"off")
        self.assertFalse((self.ipc/"directory.txt").exists())

    def test_room_commands(self):
        self.link(1)
        def command(line, response):
            self.api.return_value = response
            if line:
                (self.ipc/"room.txt").write_text("77 "+line+"\n")
            else:
                self.app.room["poll"] = 0
            self.app.rooms()
            return (self.ipc/"invite.txt").read_text().strip()
        public = "ab"*32
        self.assertEqual(command("create", {"code":"ABCD23"}),"77 code ABCD23")
        self.assertEqual(command("", {"alias":"Test2","public":public}),"77 ask "+public+" Test2")
        self.assertEqual(command("approve 8.8.8.8:41210", {}),"77 approved")
        self.api.assert_called_with("room", op="approve",key="1"*64,code="ABCD23",
                                    public=public,address="8.8.8.8:41210")
        command("close", {})
        self.assertIsNone(self.app.room)
        command("request ABCD23 "+public,{})
        self.assertEqual(command("", {"address":"8.8.8.8:41210"}),"77 join 8.8.8.8:41210")
        self.assertIsNone(self.app.room)

    def record(self, stamp, roster, suffix="txt"):
        text = test_match_stats.MatchLabTests().recording(stamp)
        path = self.root / f"{stamp}-111.{suffix}"
        path.write_text(text.replace("pad3=-1", f"pad3=-1 lab={roster}"))
        return path

    def test_reel_favorite_uses_play_time_and_kickoff_player(self):
        self.link(1)
        self.api.reset_mock()
        self.api.return_value = {"saved": True}
        path = self.record(1797336000, self.app.roster)
        request = self.ipc/"favorite.txt"
        request.write_text(f"7 {path.stem} 1 120 8\n")
        self.app.favorite()
        self.api.assert_called_once_with("favorite", key="1"*64, t=20,
            id=m.hashlib.sha256(("grudge:"+path.stem).encode()).hexdigest())
        self.assertEqual((self.ipc/"favorite-result.txt").read_text().strip(),"7 saved")
        self.api.reset_mock()
        for pad,t,kind in [(2,120,8),(1,120,6),(1,1000,8)]:
            request.write_text(f"8 {path.stem} {pad} {t} {kind}\n")
            self.app.favorite()
            self.api.assert_not_called()

    def test_only_requested_cuts_are_queued_and_y_can_follow_later(self):
        self.link(1)
        self.link(2)
        path = self.record(1797336000,self.app.roster)
        self.app.scan()
        recorder = self.app.recorder = mock.Mock()
        recorder.available.return_value = True
        job = dict(pad=2,clip="oops",cuts=[dict(t=20,start=0,end=170)])
        self.api.return_value = dict(saved=True,clips=[job])
        self.app.flush()
        ref = m.hashlib.sha256(("grudge:"+path.stem).encode()).hexdigest()
        mid,match,jobs,options = recorder.pending.put.call_args[0][0]
        self.assertEqual((mid,match,jobs),(path.stem,ref,[("2"*64,job)]))
        self.assertTrue(options)
        (self.ipc/"favorite.txt").write_text(f"7 {mid} 1 120 8\n")
        favorite = dict(clip="y20",cuts=[dict(t=20,start=0,end=170)])
        self.api.return_value = dict(saved=True,job=favorite)
        self.app.favorite()
        recorder.pending.put.assert_called_with((mid,ref,[("1"*64,favorite)],None))

    def test_badges_are_private_to_the_completed_match(self):
        self.link(1)
        path = self.record(1797336000, self.app.roster)
        self.app.scan()
        game = self.app.queue[path.stem]
        receipt = self.ipc / f"awards-{path.stem}.txt"
        self.api.return_value = {"saved":False}
        self.app.flush()
        self.assertFalse(receipt.exists())
        award = dict(pad=1, key="muda", title="7 Page Muda")
        self.api.return_value = dict(saved=True, awards=[award])
        self.app.flush()
        self.assertEqual(receipt.read_bytes(), b"confirmed\n1 muda 7 Page Muda\n")
        for item in (dict(award,pad=2),dict(award,title="bad\nline"),None):
            self.assertEqual(m.badge_receipt(game,dict(saved=True,awards=[item])), b"saved\n")
        self.assertEqual(m.badge_receipt(game,dict(saved=True)),b"saved\n")
        self.assertEqual(m.badge_receipt(game,dict(saved=True,awards=[])),b"confirmed\n")
        self.assertEqual(m.badge_receipt(game,{}),b"local\n")

    def test_online_only_uses_confirmed_local_slots(self):
        self.link(1)
        path = self.record(1797336000, self.app.roster)
        text = path.read_text().replace("mode=grudge", "mode=online session=m123 slot0=2")
        path.write_text(text)
        with self.assertRaises(ValueError):
            m.result(path, self.app.snapshots)
        path.write_text(text.replace("[report] match", "[confirmed] tick=51 hash=h0123456789abcdef\n[report] match"))
        self.app.scan()
        game = self.app.queue[path.stem]
        self.assertEqual(game["online"]["slots"], [2])
        self.assertEqual(game["build"], "test")
        self.assertEqual(len(game["pads"]), 1)
        self.assertNotIn("session", game["detail"][0][-1])

    def test_offline_retry_and_controller_identity(self):
        self.link(1)
        self.link(2, remember=False)
        self.link(3)  # Unused controller
        path = self.record(1797336000, self.app.roster)
        self.app.scan()
        self.api.side_effect = OSError("offline")
        with self.assertRaises(OSError):
            self.app.flush()
        if self.app.session_only:
            self.assertFalse(self.app.vault.exists())
            self.assertFalse(m.Companion(self.root, self.ipc).players)
            self.assertIn(path.stem, self.app.queue)
            self.api.side_effect = None
            self.api.return_value = {"saved": True}
            self.app.flush()
            self.assertFalse(self.app.queue)
            return
        self.assertNotIn(b"1"*64, self.app.vault.read_bytes())
        self.assertNotIn("1"*64, (self.ipc / "state.txt").read_text())
        restarted = m.Companion(self.root, self.ipc)
        self.assertEqual({"1", "3"}, set(restarted.players))
        self.assertEqual([path.stem], list(restarted.queue))
        game = restarted.queue[path.stem]
        self.assertEqual([dict(pad=1, side=0, key="1"*64), dict(pad=2, side=1, key="2"*64)], game["pads"])
        self.assertEqual({"id","started","homeTeam","awayTeam","homeGoals","awayGoals","pads","detail","build"}, set(game))
        row, plays, track = game["detail"]
        self.assertTrue(plays and track)
        self.assertNotIn("pads", row[-1])
        self.assertEqual(row[3:7], [game[k] for k in ("homeTeam","awayTeam","homeGoals","awayGoals")])
        self.api.reset_mock()
        self.api.side_effect = None
        self.api.return_value = {"saved": True}
        restarted.flush()
        restarted.scan()
        m.Companion(self.root, self.ipc).flush()
        self.api.assert_called_once_with("submit", game=game)

    def test_guest_partial_and_later_login(self):
        self.record(1797336000, "off")
        self.link(1)
        self.record(1797336001, self.app.roster, "part")
        game = self.record(1797336002, self.app.roster)
        self.link(2)
        self.app.scan()
        self.assertEqual([game.stem], list(self.app.queue))
        self.assertEqual([1], [p["pad"] for p in self.app.queue[game.stem]["pads"]])

    def test_sign_out_cancels_offline_results(self):
        self.link(1)
        roster = self.app.roster
        self.record(1797336000, roster)
        self.app.scan()
        self.assertTrue(self.app.queue)
        self.api.side_effect = OSError("offline")
        (self.ipc / "command.txt").write_text("1 forget\n")
        self.app.commands()
        self.record(1797336001, roster)
        restarted = m.Companion(self.root, self.ipc)
        self.assertFalse(restarted.players)
        self.assertFalse(restarted.queue)


if __name__ == "__main__":
    unittest.main()

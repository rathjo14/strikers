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

    def test_incomplete_room_replies_are_connection_errors(self):
        with mock.patch.object(m.request, "build_opener") as opener, mock.patch.object(m, "mac_https"):
            for body in (b'{"result":', b'{"result":null}', b'[]'):
                opener.return_value.open.return_value = io.BytesIO(body)
                with self.assertRaises(OSError):
                    m.call("room", op="poll")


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

    def queue_clip(self, pad=1, clip="muda"):
        movie = dict(id="a"*64, clip=clip, video="test-private-video",
                     markers=[dict(start=0,t=100,at=25)], partial=False)
        self.app.clips.enqueue("film", key=str(pad)*64, **movie)
        return movie

    def test_interrupted_clip_recovers_without_resubmitting_result(self):
        self.link(1)
        self.api.reset_mock()
        movie = self.queue_clip()
        self.queue_clip()
        self.assertEqual(len(self.app.clips.entries),1)
        self.api.side_effect = OSError("offline")
        self.assertTrue(self.app.clips.deliver())
        self.assertFalse(self.app.clips.deliver())  # backoff
        self.assertIn("waiting",self.app.clips.status())
        self.api.side_effect = None
        self.api.return_value = {"complete":True}
        if self.app.session_only:
            self.assertFalse(self.app.clips.folder.exists())
            return
        path, = self.app.clips.folder.glob("*.bin")
        self.assertNotIn(b"test-private-video",path.read_bytes())
        self.assertNotIn(b"1"*64, m.protect(path.read_bytes(),True))
        reopened = m.Companion(self.root,self.ipc)
        self.assertTrue(reopened.clips.deliver())
        self.assertFalse(path.exists())
        self.assertFalse(reopened.clips.deliver())
        self.assertEqual(self.api.call_args_list, [mock.call("film",key="1"*64,**movie)]*2)

    def test_clip_retry_does_not_block_another_controller(self):
        self.link(1)
        self.link(2,remember=False)
        self.queue_clip()
        self.queue_clip(2,"y200")
        self.api.side_effect = [{}, {"complete":True}, m.Rejected("PERMISSION_DENIED")]
        out = self.app.clips
        self.assertTrue(out.deliver())
        self.assertTrue(out.deliver())
        self.assertEqual(self.api.call_args.kwargs["key"], "2"*64)
        self.assertFalse(out.deliver())
        with mock.patch.object(m.time, "monotonic", return_value=time.monotonic()+10):
            self.assertTrue(out.deliver())
        self.assertFalse(out.entries)
        self.assertFalse(list(out.folder.glob("*.bin")))

    def test_clips_forget_expiry_and_no_remember(self):
        self.link(1)
        self.link(2,remember=False)
        self.queue_clip(2)
        self.assertFalse(self.app.clips.folder.exists())
        self.queue_clip()
        (self.ipc/"command.txt").write_text("1 forget\n")
        self.app.commands()
        self.queue_clip()  # late edit after sign-out
        self.assertEqual(len(self.app.clips.entries),1)
        self.assertFalse(list(self.app.clips.folder.glob("*.bin")))
        with mock.patch.object(m.time, "time",return_value=time.time()+601):
            self.app.clips.deliver()
        self.assertFalse(self.app.clips.entries)
        self.assertFalse(any(c.args[0]=="film" for c in self.api.call_args_list))

    def test_clip_storage_failure_never_writes_plaintext(self):
        self.link(1)
        with mock.patch.object(m,"protect",side_effect=OSError("unavailable")):
            self.queue_clip()
        self.assertFalse(list(self.app.clips.folder.glob("*")))
        self.api.return_value={"complete": True}
        self.assertTrue(self.app.clips.deliver())
        self.assertFalse(self.app.clips.entries)

    def test_paused_clip_never_moves_to_a_replacement_account(self):
        self.link(1)
        self.queue_clip()
        if self.app.session_only:
            return
        with mock.patch.dict(m.os.environ, STRIKERS_MATCH_VIDEO="0"):
            paused = m.Companion(self.root,self.ipc)
            self.assertIn("paused", paused.clips.status())
            self.assertFalse(paused.clips.deliver())
        path, = self.app.clips.folder.glob("*.bin")
        replacement = {"1":dict(self.app.players["1"],key="9"*64)}
        reopened = m.ClipOutbox(self.root,replacement,False)
        self.assertFalse(reopened.deliver())
        self.assertFalse(path.exists())
        self.assertFalse(any(c.args[0]=="film" for c in self.api.call_args_list))

    def test_clip_limits_and_restart_cleanup(self):
        self.link(1)
        self.app.players["1"]["expires"] = int(time.time()+2*86400)
        self.app.clips.MAX_CLIPS = 1
        self.queue_clip()
        self.queue_clip(clip="evil")
        self.assertEqual(len(self.app.clips.entries),1)
        if not self.app.session_only:
            folder = self.app.clips.folder
            (folder/("f"*64+".tmp")).write_bytes(b"incomplete")
            (folder/"unrelated.tmp").touch()
            with mock.patch.object(m.time,"time",return_value=time.time()+86401):
                expired = m.ClipOutbox(self.root,self.app.players,False)
            self.assertFalse(expired.entries)
            self.assertEqual([p.name for p in folder.iterdir()],["unrelated.tmp"])
        self.assertFalse(any(c.args[0]=="film" for c in self.api.call_args_list))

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

    def test_interrupted_invite_wait_recovers_on_both_sides(self):
        self.link(1)
        public = "ab"*32
        for command, reply, expected in [
            ("invite "+"f"*24, dict(public=public, alias="Test2"), "ask "+public+" Test2"),
            ("request ABCD23 "+public, dict(address="8.8.8.8:41210"), "join 8.8.8.8:41210")
        ]:
            with self.subTest(command=command):
                self.api.reset_mock()
                self.api.side_effect = [dict(code="ABCD23"), TimeoutError(), reply]
                (self.ipc/"room.txt").write_text("77 "+command+"\n")
                self.app.rooms()
                deadline = self.app.room["until"]
                self.app.room["poll"] = 0
                self.app.rooms()
                self.assertIsNotNone(self.app.room)
                self.assertEqual(self.app.room["until"], deadline)
                self.app.rooms()  # no immediate retry
                self.assertEqual(self.api.call_count, 2)
                self.app.room["poll"] = 0
                self.app.rooms()
                self.assertEqual((self.ipc/"invite.txt").read_text().strip(), "77 "+expected)
                self.assertEqual([c.kwargs["op"] for c in self.api.call_args_list],
                                 [command.split()[0], "poll", "poll"])
                self.api.side_effect = None
                self.app.close_room()

    def test_invite_network_error_and_refusal_are_distinct(self):
        self.link(1)
        command = self.ipc/"room.txt"
        response = self.ipc/"invite.txt"
        command.write_text("77 invite "+"f"*24)
        self.api.side_effect = TimeoutError()
        self.app.rooms()
        self.assertIn("connection", response.read_text())
        self.assertIsNone(self.app.room)
        self.api.side_effect = [dict(code="ABCD23"), m.Rejected("PERMISSION_DENIED"), {}]
        command.write_text("78 invite "+"f"*24)
        self.app.rooms()
        self.app.room["poll"] = 0
        self.app.rooms()
        self.assertIn("no longer available", response.read_text())
        self.assertIsNone(self.app.room)

    def test_room_poll_retry_is_bounded_and_resets_on_success(self):
        self.link(1)
        (self.ipc/"room.txt").write_text("77 request ABCD23 "+"ab"*32)
        self.api.side_effect = [{}, TimeoutError(), TimeoutError(), {"address":None},
                                TimeoutError(), TimeoutError(), TimeoutError()]
        self.app.rooms()
        for _ in range(6):
            self.assertIsNotNone(self.app.room)
            self.app.room["poll"] = 0
            self.app.rooms()
        self.assertIsNone(self.app.room)
        self.assertIn("connection", (self.ipc/"invite.txt").read_text())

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

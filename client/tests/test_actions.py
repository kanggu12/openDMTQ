"""What the buttons do, without a window: the ready check, connecting, signing in, the app, PLAY, and the player."""

import json
import os
import threading
import unittest
from unittest import mock

from opendmtq_client import actions, apps, i18n, player
from opendmtq_client import server as srv
from opendmtq_client import state as st
from tests import stub
from tests.base import Folder, begin, full_disk


class Actions(Folder):
    def setUp(self):
        super().setUp()
        self.site = stub.Site().start()
        self.state = st.LauncherState()

    def tearDown(self):
        self.site.stop()
        super().tearDown()

    def keys(self, checks):
        return {c.key: c for c in checks}

    def test_the_ready_check_from_nothing(self):
        checks = self.keys(actions.readiness(self.state))
        self.assertTrue(checks["player"].ok)
        self.assertFalse(checks["server"].ok)
        self.assertFalse(actions.can_play(list(checks.values())))

    def test_no_player_stops_play(self):
        os.environ["OPENDMTQ_PLAYER"] = os.path.join(self.home, "nothing.exe")
        checks = self.keys(actions.readiness(self.state))
        self.assertFalse(checks["player"].ok)
        self.assertFalse(actions.can_play(list(checks.values())))

    def test_from_connecting_to_playing(self):
        actions.connect(self.state, self.site.url.replace("http://", ""))
        self.assertEqual(self.state.server()["name"], "Stand-in")
        # Connected, signed out, no app: PLAY cannot get the app by itself yet.
        self.assertFalse(actions.can_play(actions.readiness(self.state)))
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        checks = self.keys(actions.readiness(self.state))
        # Signed in: PLAY gets the app it lacks.
        self.assertTrue(checks["app"].play_fixes)
        self.assertTrue(actions.can_play(list(checks.values())))
        steps = []
        session = actions.play(self.state, report=lambda step, done=None, total=None: steps.append(step))
        record = actions.finish(self.state, session)
        self.assertIn("download", steps)
        self.assertFalse(record["crashed"])
        started = self.started()
        folder = apps.folder(self.state.current)
        self.assertEqual(started["args"][:2], ["--app", folder])
        self.assertIn("display=fullscreen", started["settings"])
        # The launcher following Windows' display language: none for the player either, which follows Windows too.
        self.assertNotIn("language=", started["settings"])
        # The server's folder: the app and player.conf naming it, as the player reads it.
        with open(os.path.join(folder, "player.conf"), encoding="utf-8") as f:
            conf = f.read()
        info = self.site.describe()
        self.assertIn("package=%s\n" % info["package"], conf)
        self.assertIn("apk=%s\n" % info["file"], conf)
        self.assertTrue(apps.current(self.state.current, info))
        # The player's standard output went to its own log for the app.
        with open(player.log_path(info["package"]), encoding="utf-8") as f:
            self.assertIn("stand-in player: started", f.read())

    def test_a_server_that_does_not_answer_is_said_and_does_not_stop_play(self):
        # The ready check asks the server (reach): one that answers is fine; one that does not is said, and PLAY still
        # plays the app this PC has; without an app it cannot be got from a server that does not answer.
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        self.assertIs(actions.reach(self.state), True)
        down = srv.ServerError("Cannot reach it.", "error.server.unreachable", base=self.site.url)
        checks = self.keys(actions.readiness(self.state, reached=down))
        self.assertFalse(checks["server"].ok)
        self.assertFalse(checks["server"].blocks)
        self.assertFalse(checks["app"].play_fixes)
        self.assertFalse(actions.can_play(list(checks.values())))
        actions.get_app(self.state)
        checks = actions.readiness(self.state, reached=down)
        self.assertTrue(actions.can_play(checks))
        # A server that stopped answering, asked for real.
        self.site.stop()
        reached = actions.reach(self.state, timeout=2)
        self.assertIsInstance(reached, srv.ServerError)
        self.site.start()

    def test_a_full_disk_does_not_stop_play(self):
        # A newer app that the disk has no room for, and the settings that it does not take: the game starts with the app and
        # the settings there are, said so, and never that the server did not answer.
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        actions.finish(self.state, actions.play(self.state))
        self.assertIn("\nvolume=100\n", self.started()["settings"])
        self.site.app = stub.APP + b"newer"
        self.state.set_value("volume", 50)
        steps = []
        really = open

        def no_room(path, mode="r", *given, **more):
            f = really(path, mode, *given, **more)
            if not str(path).endswith(".apk.part"):
                return f
            f.close()
            full = mock.MagicMock()
            full.__enter__.return_value.write.side_effect = OSError(28, "No space left on device")
            full.__exit__.return_value = False
            return full
        with full_disk(), mock.patch("builtins.open", no_room):
            session = actions.play(self.state, report=lambda *step: steps.append(step))
            actions.finish(self.state, session)
        self.assertEqual([step[0] for step in steps if step[0] != "download"], ["app", "kept", "starting", "kept"])
        for step in steps:
            if step[0] == "kept":
                self.assertEqual(i18n.Words("en").say(i18n.why(step[1])), "There is not enough space on the disk.")
        self.assertIn("\nvolume=100\n", self.started()["settings"])
        self.assertEqual(self.state.values["volume"], 50)

    def test_the_players_language_is_the_launchers(self):
        # A language chosen in the launcher (Launcher page, the guide, --language) goes to the player's settings, so the
        # game and the bar over it speak it; "Same as Windows" (none kept) leaves the player to follow Windows.
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        for picked, line in (("ko", "language=ko\n"), ("en", "language=en\n")):
            self.state.language = picked
            actions.finish(self.state, actions.play(self.state))
            self.assertIn(line, self.started()["settings"])
        self.state.language = None
        actions.finish(self.state, actions.play(self.state))
        self.assertNotIn("language=", self.started()["settings"])

    def test_a_newer_app_replaces_the_old_one(self):
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        first = actions.get_app(self.state)
        self.site.app = stub.APP + b"newer"
        info = actions.check_app(self.state)
        # The ready check sees the newer one the server offered; PLAY gets it.
        checks = self.keys(actions.readiness(self.state))
        self.assertIn("app_update", checks)
        self.assertTrue(checks["app_update"].play_fixes)
        second = actions.get_app(self.state, info)
        self.assertEqual(second["sha256"], info["sha256"])
        # One app in the folder, the same file name (the server's name for it did not change).
        self.assertEqual([n for n in os.listdir(apps.folder(self.state.current)) if n.endswith(".apk")],
                         [first["file"]])

    def test_play_with_the_app_it_has_when_the_server_is_away(self):
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        actions.get_app(self.state)
        self.site.stop()
        self.site = stub.Site().start()  # another port: the old address answers no more
        session = actions.play(self.state)
        actions.finish(self.state, session)
        self.assertIsNotNone(self.started())

    def test_a_sign_in_that_ended_still_plays_the_app_it_has(self):
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        actions.get_app(self.state)
        self.site.signed_cookies.clear()
        session = actions.play(self.state)
        actions.finish(self.state, session)
        self.assertIsNotNone(self.started())
        self.assertFalse(self.state.signed_in())

    def test_a_crash_is_noted(self):
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        os.environ["FAKE_PLAYER_EXIT"] = str(0xC0000005 & 0x7F)
        record = actions.finish(self.state, actions.play(self.state))
        self.assertTrue(record["crashed"])
        self.assertTrue(self.state.last_session["crashed"])

    def test_an_app_for_the_old_address_does_not_start(self):
        # The server is building its app again for a new address: the app this PC has would not reach it.
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        actions.get_app(self.state)
        self.site.app_state = "stale"
        with self.assertRaises(srv.ServerError) as caught:
            actions.play(self.state)
        self.assertEqual(caught.exception.key, "error.app.stale")
        self.assertIsNone(self.started())

    def test_a_server_that_does_not_answer_plays_this_pcs_app(self):
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        actions.get_app(self.state)
        # The server goes away: PLAY starts the app this PC has, and says the server did not answer.
        self.site.stop()
        steps = []
        try:
            session = actions.play(self.state, report=lambda step, done=None, total=None: steps.append(step))
            actions.finish(self.state, session)
        finally:
            # tearDown stops self.site: a fresh one, since this one is stopped already.
            self.site = stub.Site().start()
        self.assertIn("offline", steps)
        self.assertIsNotNone(self.started())

    def test_an_app_kept_with_no_package_name_does_not_start(self):
        # The game's data folder is made of the app's package name: one an older launcher kept without checking the
        # server's answer may name a path. With the server away, the app this PC has is what PLAY would start: it does
        # not, and says why; nothing is shown of a log for it, and a download replaces it.
        for name in ("com.example.game", "jp.co.example.Game_2"):
            self.assertTrue(player.data_folder(name).startswith(os.path.join(st.local_dir(), "OpenDMTQ") + os.sep))
        for name in ("..\\..\\Elsewhere", "../elsewhere", "C:\\Windows", "/tmp/x", "com", "com.example/../x", "",
                     None):
            with self.assertRaises(player.NotAPackage):
                player.data_folder(name)
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        actions.get_app(self.state)
        details = os.path.join(apps.folder(self.state.current), apps.DETAILS)
        with open(details, encoding="utf-8") as f:
            kept = json.load(f)
        kept["package"] = "..\\..\\..\\Elsewhere"
        with open(details, "w", encoding="utf-8") as f:
            json.dump(kept, f)
        info = self.site.describe()
        self.site.stop()
        try:
            with self.assertRaises(player.NotAPackage) as caught:
                actions.play(self.state)
        finally:
            # tearDown stops self.site: a fresh one, since this one is stopped already.
            self.site = stub.Site().start()
        self.assertIsNone(self.started())
        self.assertIn("Get the app again", i18n.Words("en").error(caught.exception))
        self.assertIsNone(player.app_log(apps.local(self.state.current)))
        self.assertFalse(apps.current(self.state.current, info))

    def test_could_not_start_is_no_crash(self):
        # 1 is the player's own "could not start": told apart from a crash, which ends with Windows' fault code.
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        os.environ["FAKE_PLAYER_EXIT"] = "1"
        record = actions.finish(self.state, actions.play(self.state))
        self.assertFalse(record["crashed"])
        self.assertTrue(record["failed_start"])

    def test_a_game_ended_from_outside_after_its_first_frame_is_no_failed_start(self):
        # Task Manager's End task and taskkill end the player with 1 too: after the game's first frame (the player's own
        # line in its log), the game ran, and it is no start that failed (before, it said "The game could not start" after
        # minutes of play); nor a crash.
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        os.environ["FAKE_PLAYER_EXIT"] = "1"
        os.environ["FAKE_PLAYER_FRAME"] = "1"
        record = actions.finish(self.state, actions.play(self.state))
        self.assertEqual((record["crashed"], record["failed_start"]), (False, False))
        # The next game that cannot start, after it in the same log, is one that could not start again.
        os.environ.pop("FAKE_PLAYER_FRAME")
        record = actions.finish(self.state, actions.play(self.state))
        self.assertTrue(record["failed_start"])

    def test_the_first_frame_is_read_from_this_games_part_of_the_log(self):
        # The log as the player leaves it: an earlier game's first frame before this one's start counts for nothing; a
        # log that started over past its limit during the game (player.log.1 and a new player.log) is read across both.
        import types
        log = os.path.join(self.home, "player.log")
        with open(log, "wb") as f:
            f.write(b"player: the game's first frame\nan earlier game\n")
        start = os.path.getsize(log)
        with open(log, "ab") as f:
            f.write(b"player: cannot open a window\n")
        session = types.SimpleNamespace(log_file=log, log_start=start)
        self.assertFalse(player.first_frame(session))
        with open(log, "ab") as f:
            f.write(b"player: the game's first frame\n")
        self.assertTrue(player.first_frame(session))
        # Started over: the game's start in player.log.1, its first frame in either part.
        with open(log, "rb") as f:
            whole = f.read()
        with open(log + ".1", "wb") as f:
            f.write(whole)
        with open(log, "wb") as f:
            f.write(b"the rest\n")
        self.assertTrue(player.first_frame(session))
        self.assertFalse(player.first_frame(types.SimpleNamespace(log_file=None, log_start=0)))

    def test_the_player_writes_the_first_frames_line(self):
        # The launcher reads the player's own line for the game's first frame: the player's code writes it as it is.
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "arm32", "desktop", "frames.cpp"),
                  encoding="utf-8") as f:
            self.assertIn('log("%s");' % player.FIRST_FRAME.decode(), f.read())

    def test_play_refuses_when_not_ready(self):
        with self.assertRaises(actions.NotReady):
            actions.play(self.state)

    def test_audio_devices(self):
        devices = player.audio_devices()
        self.assertEqual([d["name"] for d in devices], ["Speakers (made up)", "Headphones (made up)"])
        self.assertTrue(devices[0]["default"])

    def test_no_player_lists_no_devices(self):
        self.assertEqual(player.audio_devices(os.path.join(self.home, "none.py")), [])

    def test_a_player_that_cannot_list_its_devices_says_why_in_the_log(self):
        # The Sound page then offers Windows' default device alone: the log says why there are no others.
        broken = os.path.join(self.home, "player", "OpenDMTQ-Player.exe")
        with open(broken, "wb") as f:
            f.write(b"MZ")
        with self.assertLogs("opendmtq_client", level="WARNING") as said:
            self.assertEqual(player.audio_devices(broken), [])
        self.assertIn("could not list the sound devices", said.output[0])
        # One that stops part way: what it listed counts, and its last words are in the log.
        stops = os.path.join(self.home, "player", "stops.py")
        with open(stops, "w", encoding="utf-8") as f:
            f.write("import json, sys\nprint(json.dumps({'id': 'a', 'name': 'Speakers', 'default': True}))\n"
                    "sys.stderr.write('the sound system went away\\n')\nsys.exit(3)\n")
        with self.assertLogs("opendmtq_client", level="WARNING") as said:
            self.assertEqual([d["name"] for d in player.audio_devices(stops)], ["Speakers"])
        self.assertIn("ended with 3 listing the sound devices: the sound system went away", said.output[0])

    def test_an_app_that_cannot_go_stays_and_is_logged(self):
        # Forget and Start over remove a server's app: a file the game still has open stays, and the log names it.
        url = "http://127.0.0.1:1"
        held = os.path.join(apps.folder(url), "app.apk")
        os.makedirs(os.path.dirname(held))
        open(held, "wb").close()
        real = os.unlink

        def unlink(path, *args, **kwargs):
            # Windows' answer for a file another program has open.
            if os.path.basename(path) == "app.apk":
                raise PermissionError(13, "in use", path)
            return real(path, *args, **kwargs)

        with mock.patch.object(os, "unlink", unlink), self.assertLogs("opendmtq_client", level="WARNING") as said:
            apps.remove(url)
        self.assertTrue(os.path.isfile(held))
        self.assertTrue(any("could not delete" in line and "app.apk" in line for line in said.output), said.output)
        # Nothing to remove for a server this PC never had an app from, and nothing said.
        apps.remove("http://127.0.0.1:2")

    def test_forget_and_start_over(self):
        # Online's Forget and --forget, Help's Start over and --reset: the same steps, from actions.
        first, second = "http://127.0.0.1:1", "http://127.0.0.1:2"
        for url in (first, second):
            self.state.add_server(url, url)
            os.makedirs(apps.folder(url))
            open(os.path.join(apps.folder(url), "app.apk"), "wb").close()
        self.state.current, self.state.picked_language, self.state.guide_done = first, "ko", True
        actions.forget(self.state, first)
        self.assertIsNone(self.state.server(first))
        self.assertFalse(os.path.exists(apps.folder(first)))
        # The next one known is the one PLAY plays on, its app kept.
        self.assertEqual(self.state.current, second)
        self.assertTrue(os.path.isdir(apps.folder(second)))
        actions.reset(self.state)
        self.assertEqual((self.state.servers, self.state.guide_done), ([], False))
        self.assertFalse(os.path.exists(apps.folder(second)))
        # The language stays as it was chosen: the guide that follows speaks it.
        self.assertEqual(self.state.picked_language, "ko")

    def test_each_change_is_made_where_it_is_handed(self):
        # The window's workers hand every change to the window's own thread (app.post), the one that saves: until that
        # thread makes it, the state is as it was. The command line makes each at once (actions.at_once).
        handed = []

        def made():
            # The window's task pump: what was handed over, in order.
            while handed:
                handed.pop(0)()

        actions.connect(self.state, self.site.url, change=handed.append)
        self.assertEqual((self.state.servers, self.state.current), ([], None))
        made()
        self.assertEqual(self.state.server()["name"], "Stand-in")
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD, change=handed.append)
        self.assertFalse(self.state.signed_in())
        made()
        self.assertTrue(self.state.signed_in())
        # PLAY: the app the server offers is kept with the server on that thread too, the download and the game alike.
        session = actions.play(self.state, change=handed.append)
        actions.finish(self.state, session)
        self.assertIsNotNone(self.started())
        self.assertIsNone(self.state.server()["app"])
        made()
        self.assertEqual(self.state.server()["app"]["sha256"], self.site.describe()["sha256"])
        # A sign-in the server no longer takes is forgotten there as well.
        self.site.signed_cookies.clear()
        with self.assertRaises(srv.SignedOut):
            actions.get_app(self.state, change=handed.append)
        self.assertTrue(self.state.signed_in())
        made()
        self.assertFalse(self.state.signed_in())

    def test_sign_in_needs_a_server(self):
        with self.assertRaises(srv.ServerError):
            actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)

    def test_the_cookie_is_kept_not_the_password(self):
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        self.state.save()
        with open(st.LauncherState.path(), encoding="utf-8") as f:
            kept = f.read()
        self.assertNotIn(stub.PASSWORD, kept)
        self.assertEqual(json.loads(kept)["servers"][0]["cookie"], self.site.cookie)


class ThePump(unittest.TestCase):
    """The window's look at what its workers handed over: soon while one is at work, seldom while the window only stands."""

    def test_soon_with_a_worker_and_seldom_without(self):
        import queue
        import time
        import types
        from opendmtq_client import app as launcher
        looks, done = [], []
        gone = []
        app = types.SimpleNamespace(tasks=queue.Queue(), preset_at=time.monotonic(), pump_job=None,
                                    root=types.SimpleNamespace(after=lambda ms, fn: looks.append(ms) or "job %d" % len(looks), after_cancel=gone.append))
        app._pump = types.MethodType(launcher.LauncherApp._pump, app)
        # The window alone (asked before its tasks and after them); a worker beside it; the worker gone, its last word in the queue; the
        # window alone.
        with mock.patch.object(launcher.threading, "active_count", side_effect=[1, 1, 2, 1, 1, 1, 1]):
            app._pump()
            app._pump()
            app.tasks.put(lambda: done.append(len(looks)))
            app._pump()
            app._pump()
        self.assertEqual(looks, [launcher.PUMP_AT_REST, launcher.PUMP, launcher.PUMP_AT_REST, launcher.PUMP_AT_REST])
        # Taken by the look that was due soon.
        self.assertEqual(done, [2])
        self.assertGreaterEqual(launcher.PUMP_AT_REST, 4 * launcher.PUMP)
        # A worker begun while the window rests: the look that was far off is taken back for one that is soon.
        ran = threading.Event()
        launcher.LauncherApp.begin(app, ran.set, "test")
        self.assertTrue(ran.wait(5))
        self.assertEqual((gone, looks[4:]), (["job 4"], [launcher.PUMP]))


class LinkSaidInTheWindow(Folder):
    """The window says the link once, after the game: with the line of how the game ended while it stands, alone once the
    player has moved on, nothing for no link; PLAY's records asked for again after it, saved."""

    def window(self, state):
        """A stand-in for the window with its game's-end methods and the status line's; its tasks kept for the test."""
        import types
        from opendmtq_client import app as launcher
        app = types.SimpleNamespace(state=state, words=i18n.Words("en"), status_message=None, status_tone="normal",
                                    status_action=None, status_transient=False, status_sticky=False, tasks=[],
                                    asked=[], checked=[], begin=begin, guide=None, not_kept=False, dialog=None, _paint_status=lambda: None)
        app.post = app.tasks.append
        app.refresh_records = lambda force=False: app.asked.append(force)
        app.refresh_checks = lambda force=False: app.checked.append(force)
        for name in ("after_game", "_linked_after_game", "set_status", "keep", "_not_kept"):
            setattr(app, name, getattr(launcher.LauncherApp, name).__get__(app))
        app.text = lambda: launcher.LauncherApp.status_text.fget(app)
        return app

    def ended(self, app, linked=None, sticky=True):
        """The game's end as the window's watch leaves it, then its link's worker and its tasks run in order."""
        import threading
        app.set_status(i18n.Said("status.ended", time=i18n.span(300)), "ok", sticky=sticky)
        app.play_linked = linked
        app.after_game()
        for thread in [t for t in threading.enumerate() if t.name == "link"]:
            thread.join(10)
        for task in list(app.tasks):
            task()

    def test_said_once_after_how_the_game_ended(self):
        state = st.LauncherState()
        app = self.window(state)
        with mock.patch.object(actions, "link_player", return_value=None) as asked:
            # A link PLAY made at its start: said, nothing asked again.
            self.ended(app, linked=stub.ACCOUNT)
            asked.assert_not_called()
        self.assertEqual(app.text(), "The game closed after 5 min. This PC's player is now linked to your site account %s."
                         % stub.ACCOUNT)
        self.assertEqual(app.status_tone, "ok")
        self.assertTrue(app.status_sticky)
        self.assertEqual(app.asked, [True])
        # In Korean too, as the window's language says it.
        app.words = i18n.Words("ko")
        self.assertTrue(app.text().endswith("이 PC의 플레이어를 사이트 계정 %s에 연결했습니다." % stub.ACCOUNT), app.text())

    def test_the_first_game_here_and_a_player_who_moved_on(self):
        state = st.LauncherState()
        app = self.window(state)
        # The game's end made it (the PC's first game): the link alone once the player has moved on (nothing sticky).
        with mock.patch.object(actions, "link_player", return_value=stub.ACCOUNT):
            self.ended(app, sticky=False)
        self.assertEqual(app.text(), "This PC's player is now linked to your site account %s." % stub.ACCOUNT)
        # No link: the line of how the game ended stays as it was, and the records are asked for all the same.
        app = self.window(state)
        with mock.patch.object(actions, "link_player", return_value=None):
            self.ended(app)
        self.assertEqual(app.text(), "The game closed after 5 min.")
        self.assertEqual(app.asked, [True])

    def test_a_sign_in_that_ended_meanwhile_is_said(self):
        # The server no longer takes the sign-in when the game's end asks it: said as the records' answer says one, the
        # ready check asked again (before, it was said through the records' answer, which the game's end asked first).
        app = self.window(st.LauncherState())
        with mock.patch.object(actions, "link_player", side_effect=srv.SignedOut("ended", "error.signin.ended")):
            self.ended(app)
        self.assertEqual(app.status_message.key, "status.signed_out")
        self.assertEqual((app.status_tone, app.status_sticky, app.checked, app.asked), ("warn", True, [False], [True]))


class LinkAtPlay(Folder):
    """PLAY links the signed-in site account to this PC's game player on the server (client.php?claim), when the account
    has no player and that player no account: at PLAY when a game played here before gave the id the game signs in by,
    else at the end of the PC's first game; once the server settled it, PLAY asks no more (before: never linked, both
    the launcher's My records and the site's MY PAGE saying the account is linked to no player)."""

    # The id this PC's game signs in by, as the player keeps it (sixteen hex digits), and its player on the server.
    DEVICE, PLAYER = "0a1b2c3d4e5f6071", 7

    def setUp(self):
        super().setUp()
        self.site = stub.Site().start()
        self.addCleanup(self.site.stop)
        self.site.devices = {self.DEVICE: self.PLAYER}
        self.state = st.LauncherState()
        actions.connect(self.state, self.site.url)
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)

    def played_here(self):
        """The id the player writes in the game's data folder of the server's app at the game's first start, as the
        player for Windows leaves it (a run under Wine read for its form: the sixteen digits, then Windows' line end)."""
        folder = os.path.join(player.data_folder(self.site.describe()["package"]), "data")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "android_id"), "w", encoding="utf-8", newline="") as f:
            f.write(self.DEVICE + "\r\n")

    def claims(self):
        return [r for r in self.site.requests if r[1] == "/opendmtq/client.php?claim"]

    def test_play_links_them_when_a_game_played_here_before(self):
        actions.get_app(self.state)
        self.played_here()
        session = actions.play(self.state)
        actions.finish(self.state, session)
        self.assertEqual(session.linked, stub.ACCOUNT)
        self.assertEqual((self.site.linked, self.state.server()["linked"]), (self.PLAYER, stub.ACCOUNT))
        # Settled for the account: the next PLAY asks no more, and says nothing.
        asked = len(self.claims())
        session = actions.play(self.state)
        actions.finish(self.state, session)
        self.assertIsNone(session.linked)
        self.assertEqual(len(self.claims()), asked)

    def test_the_first_game_here_links_them_at_its_end(self):
        # No game yet with this app: nothing to link at PLAY, nothing asked; the game's first start gave the id, and its
        # end links them (the window and --play ask link_player then).
        session = actions.play(self.state)
        self.assertIsNone(session.linked)
        self.assertEqual(self.claims(), [])
        actions.finish(self.state, session)
        self.played_here()
        self.assertEqual(actions.link_player(self.state), stub.ACCOUNT)
        self.assertEqual(self.site.linked, self.PLAYER)
        # Asked again: settled, nothing asked.
        self.assertIsNone(actions.link_player(self.state))
        self.assertEqual(len(self.claims()), 1)

    def test_an_account_linked_already_is_left_as_it_is(self):
        # The owner linked it on the Accounts page: nothing made, nothing said, settled.
        self.site.linked = 3
        actions.get_app(self.state)
        self.played_here()
        self.assertIsNone(actions.link_player(self.state))
        self.assertEqual((self.site.linked, self.state.server()["linked"]), (3, stub.ACCOUNT))

    def test_what_is_never_linked_and_what_is_asked_again(self):
        actions.get_app(self.state)
        self.played_here()
        # The player has another account: never linked, settled.
        self.site.taken = {self.PLAYER}
        self.assertIsNone(actions.link_player(self.state))
        self.assertEqual(self.state.server()["linked"], stub.ACCOUNT)
        # No player plays by this id yet (the game has not signed in), a server older than such links, no answer: asked
        # again at the next PLAY, nothing settled.
        self.state.server()["linked"] = None
        self.site.taken, self.site.devices = set(), {}
        self.assertIsNone(actions.link_player(self.state))
        self.site.claims = False
        self.assertIsNone(actions.link_player(self.state))
        self.assertIsNone(self.state.server()["linked"])
        self.assertEqual(len(self.claims()), 3)
        # Another account signed in: asked for it (settled was the other's).
        self.state.server()["linked"] = "someone.else"
        self.site.claims, self.site.devices = True, {self.DEVICE: self.PLAYER}
        self.assertEqual(actions.link_player(self.state), stub.ACCOUNT)
        # A sign-in that ended: said (SignedOut) and forgotten where changes are made, as every answer's.
        self.state.server()["linked"] = None
        self.site.linked = None
        self.site.signed_cookies.clear()
        handed = []
        with self.assertRaises(srv.SignedOut):
            actions.link_player(self.state, change=handed.append)
        self.assertTrue(self.state.signed_in())
        for change in handed:
            change()
        self.assertFalse(self.state.signed_in())
        # Not signed in, or no game's id of a proper form: nothing asked.
        asked = len(self.claims())
        self.assertIsNone(actions.link_player(self.state))
        actions.sign_in(self.state, stub.ACCOUNT, stub.PASSWORD)
        self.site.signed_cookies.add(self.site.cookie)
        with open(os.path.join(player.data_folder(self.site.describe()["package"]), "data", "android_id"), "w") as f:
            f.write("short\n")
        self.assertIsNone(actions.link_player(self.state))
        self.assertEqual(len(self.claims()), asked)

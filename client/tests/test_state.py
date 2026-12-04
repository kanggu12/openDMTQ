"""What the launcher remembers: reading and writing it, servers and sign-ins, and the installer's hand-over."""

import contextlib
import io
import itertools
import json
import os
import queue
import threading
import time
import types
from unittest import mock

from opendmtq_client import errors, preset
from opendmtq_client import server as srv
from opendmtq_client import state as st
from tests.base import Folder, begin, full_disk


class State(Folder):
    def test_a_first_start(self):
        s = st.LauncherState.load()
        self.assertFalse(s.guide_done)
        self.assertEqual(s.servers, [])
        self.assertIsNone(s.server())

    def test_round_trip(self):
        s = st.LauncherState()
        s.language = "ko"
        s.set_value("fps", "144")
        entry = s.add_server("http://example.test:8080", "A server", "example.test:8080")
        entry.update(account="player1", cookie="secret", expires=4000000000)
        s.save()
        again = st.LauncherState.load()
        self.assertEqual(again.language, "ko")
        self.assertEqual(again.values["fps"], "144")
        self.assertEqual(again.server()["name"], "A server")
        self.assertTrue(again.signed_in())

    def test_keyboard_play_kept_and_read_again(self):
        # Kept as chosen, in the names the player takes; a file from before keyboard play has its defaults; a value
        # edited by hand that no lane takes keeps that setting's default, the others as they were.
        s = st.LauncherState()
        s.set_value("keys_3line", "s/d f j")
        s.set_value("keyboard", "off")
        s.save()
        again = st.LauncherState.load()
        self.assertEqual((again.values["keys_3line"], again.values["keyboard"]), ("S/D F J", "off"))
        self.assertTrue({"keys_3line", "keyboard"} <= again.chosen)
        for written, read in (({"volume": 40}, ("on", "F J", "D F J K")),
                              ({"keys_2line": "F F", "keys_4line": "Q W E R"}, ("on", "F J", "Q W E R"))):
            with open(st.LauncherState.path(), "w", encoding="utf-8") as f:
                json.dump({"version": 1, "values": written}, f)
            values = st.LauncherState.load().values
            self.assertEqual((values["keyboard"], values["keys_2line"], values["keys_4line"]), read, written)

    def test_the_counters_corner_from_before_0_9_3(self):
        # A launcher before 0.9.3 wrote its default corner, the top left, whether or not the player chose it: read as no
        # choice, the bottom right now. Another corner was the player's choice and stays.
        os.makedirs(os.path.dirname(st.LauncherState.path()), exist_ok=True)
        for written, read in (("top_left", "bottom_right"), ("top_right", "top_right"), ("bottom_left", "bottom_left"),
                              ("bottom_right", "bottom_right")):
            with open(st.LauncherState.path(), "w", encoding="utf-8") as f:
                json.dump({"version": 1, "values": {"show_fps": "on", "fps_position": written}}, f)
            self.assertEqual(st.LauncherState.load().values["fps_position"], read, written)
        # The top left chosen from now on stays: the file says the player chose it.
        s = st.LauncherState()
        s.set_value("fps_position", "top_left")
        s.save()
        self.assertEqual(st.LauncherState.load().values["fps_position"], "top_left")
        # So does one chosen as show_fps's value (as --set takes it).
        s = st.LauncherState()
        s.set_value("show_fps", "top_left")
        s.save()
        again = st.LauncherState.load()
        self.assertEqual((again.values["show_fps"], again.values["fps_position"]), ("on", "top_left"))
        # The counter turned on alone chooses no corner: the default's.
        s = st.LauncherState()
        s.set_value("show_fps", "on")
        s.save()
        self.assertEqual(st.LauncherState.load().values["fps_position"], "bottom_right")
        self.assertEqual(sorted(st.LauncherState.load().chosen), ["show_fps"])

    def test_the_language_follows_windows_until_one_is_picked(self):
        # Windows' display language stands in through system_language: no test depends on this computer's.
        saved = st.system_language
        try:
            st.system_language = lambda: "ko"
            s = st.LauncherState.load()
            self.assertEqual(s.language, "ko")
            s.save()
            with open(st.LauncherState.path(), encoding="utf-8") as f:
                # Nothing picked yet: the file keeps no language, so the launcher goes on following Windows.
                self.assertIsNone(json.load(f)["language"])
            st.system_language = lambda: "en"
            self.assertEqual(st.LauncherState.load().language, "en")
            # A language the player picks wins over Windows' from then on.
            s.language = "ko"
            s.save()
            self.assertEqual(st.LauncherState.load().language, "ko")
        finally:
            st.system_language = saved

    def test_off_windows_the_language_is_english(self):
        if os.name == "nt":
            self.skipTest("Windows answers with its own display language")
        self.assertEqual(st.system_language(), "en")

    def test_a_newer_file_is_refused(self):
        os.makedirs(st.config_dir())
        with open(st.LauncherState.path(), "w") as f:
            json.dump({"version": st.VERSION + 1}, f)
        with self.assertRaises(st.StateError) as caught:
            st.LauncherState.load()
        self.assertTrue(caught.exception.newer)

    def test_a_broken_file_is_refused(self):
        os.makedirs(st.config_dir())
        with open(st.LauncherState.path(), "w") as f:
            f.write("{not json")
        with self.assertRaises(st.StateError) as caught:
            st.LauncherState.load()
        self.assertFalse(caught.exception.newer)

    def test_a_file_windows_refuses_for_a_moment(self):
        # Windows refuses to open a file, and to put another in its place, while another program does so: the game's player
        # looks at its settings file four times a second and writes it, and the command line has both files too.
        from opendmtq_client import actions, player
        s = st.LauncherState()
        s.set_value("fps", "144")
        s.save()
        really = {"replace": os.replace, "open": open}

        def refused(name, times):
            left = [times]

            def step(*given, **more):
                if left[0]:
                    left[0] -= 1
                    raise PermissionError(13, "being used by another process")
                return really[name](*given, **more)
            return step
        s.set_value("fps", "120")
        with mock.patch("os.replace", refused("replace", 3)):
            s.save()
        with mock.patch("builtins.open", refused("open", 3)):
            self.assertEqual(st.LauncherState.load().values["fps"], "120")
        # What the game's own panel wrote meanwhile comes back to the launcher, and the launcher's next change reaches the game.
        path = player.write_settings(s.values)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("gamma=0", "gamma=15"))
        with mock.patch("builtins.open", refused("open", 3)):
            self.assertEqual(actions.take_back(s), {"gamma": 15})
        with mock.patch("os.replace", refused("replace", 3)):
            player.write_settings(s.values)
        with open(path, encoding="utf-8") as f:
            self.assertIn("gamma=15\n", f.read())
        # Refused for good is said as before.
        with mock.patch("os.replace", refused("replace", 1000)), self.assertRaises(PermissionError):
            player.write_settings(s.values)

    def test_a_full_disk_leaves_the_files_as_they_were(self):
        # A change that the disk does not take is an error that says which file and what kind; what was kept before stays
        # whole, and nothing half written is left (before, each try left an empty file beside it).
        from opendmtq_client import player
        s = st.LauncherState()
        s.set_value("volume", 40)
        s.save()
        player.write_settings(s.values)

        def files():
            found = {}
            for name in os.listdir(st.config_dir()):
                with open(os.path.join(st.config_dir(), name), encoding="utf-8") as f:
                    found[name] = f.read()
            return found
        before = files()
        self.assertEqual(sorted(before), [player.SETTINGS, st.FILE_NAME])
        s.set_value("volume", 50)
        with full_disk():
            for path, step in ((st.LauncherState.path(), s.save), (player.settings_path(), lambda: player.write_settings(s.values))):
                with self.assertRaises(OSError) as caught:
                    step()
                self.assertEqual((caught.exception.filename, errors.fault(caught.exception, network=False)), (path, "disk_full"))
        self.assertEqual(files(), before)
        # With room again, the next change writes it.
        s.save()
        self.assertEqual(st.LauncherState.load().values["volume"], 50)

    def test_what_two_commands_keep_stays(self):
        # One of them waits for a game and has something of its own to keep at its end; another changed the rest meanwhile.
        first = st.LauncherState.load()
        for name in ("one", "two", "three"):
            first.add_server("http://%s.test" % name, name)
        first.set_value("volume", 40)
        first.save()
        other = st.LauncherState.load()
        other.set_value("vsync", "off")
        other.set_value("volume", 70)
        other.language = "ko"
        other.server("http://one.test").update(account="player", cookie="c", expires=9)
        other.remove_server("http://two.test")
        other.add_server("http://four.test", "four")
        other.keep()
        first.last_session = {"seconds": 12, "exit_code": 0, "crashed": False}
        first.set_value("gamma", 5)
        first.set_value("volume", 30)
        first.server("http://one.test")["linked"] = "player"
        first.keep()
        now = st.LauncherState.load()
        # Each setting, and each thing of a server's, as the one that changed it has it; as the last where both did.
        self.assertEqual([now.values[name] for name in ("vsync", "gamma", "volume")], ["off", 5, 30])
        self.assertEqual(now.chosen, {"vsync", "gamma", "volume"})
        self.assertEqual((now.language, now.last_session["seconds"]), ("ko", 12))
        self.assertEqual([s["name"] for s in now.servers], ["one", "three", "four"])
        one = now.server("http://one.test")
        self.assertEqual((one["account"], one["cookie"], one["linked"]), ("player", "c", "player"))
        self.assertEqual(now.current, "http://four.test")
        # The first one goes on with all of it, and writes nothing while there is nothing new.
        self.assertEqual(first.values, now.values)
        os.utime(st.LauncherState.path(), ns=(5, 5))
        first.keep()
        st.LauncherState.load().keep()
        self.assertEqual(os.stat(st.LauncherState.path()).st_mtime_ns, 5)
        # Started over: nothing of before comes back.
        from opendmtq_client import actions
        actions.reset(first)
        first.keep()
        self.assertEqual((st.LauncherState.load().servers, st.LauncherState.load().values["vsync"]), ([], "on"))

    def test_nothing_changed_keeps_nothing(self):
        # A first look (--status) on a PC without settings makes none; nor does one whose folder went meanwhile.
        st.LauncherState.load().keep()
        self.assertFalse(os.path.exists(st.LauncherState.path()))

    def test_an_earlier_default_not_chosen_takes_todays(self):
        # 0.10.0 kept its plain stretch in its file whether or not the player chose it: read as no choice, today's
        # default (AMD FSR 1); one the player chose stays.
        os.makedirs(st.config_dir())
        for chosen, upscaler, expected in (([], "bilinear", "fsr1"), (["upscaler"], "bilinear", "bilinear"),
                                          ([], "nis", "nis")):
            with open(st.LauncherState.path(), "w", encoding="utf-8") as f:
                json.dump({"version": 1, "values": {"upscaler": upscaler}, "chosen": chosen}, f)
            self.assertEqual(st.LauncherState.load().values["upscaler"], expected, (chosen, upscaler))

    def test_a_file_saved_again_by_notepad_is_read(self):
        # Notepad saves with a byte-order mark and Windows' line ends; a person types a language in capitals with spaces:
        # the launcher reads it as it reads its own, its settings, servers and language as they were.
        os.makedirs(st.config_dir())
        s = st.LauncherState()
        s.language = "ko"
        s.set_value("music_volume", 40)
        s.add_server("http://example.test:8080", "A server", "example.test:8080")
        s.save()
        with open(st.LauncherState.path(), encoding="utf-8") as f:
            data = json.load(f)
        data["language"] = " KO "
        with open(st.LauncherState.path(), "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(json.dumps(data, indent=2))
        again = st.LauncherState.load()
        self.assertEqual(again.language, "ko")
        self.assertEqual(again.values["music_volume"], 40)
        self.assertEqual(again.server()["name"], "A server")
        # The installer's hand-over and the trusted authorities, saved again the same way, are read too.
        os.makedirs(st.config_dir(), exist_ok=True)
        with open(os.path.join(st.config_dir(), preset.FILE_NAME), "w", encoding="utf-8-sig", newline="\r\n") as f:
            json.dump({"version": preset.FORMAT, "url": "http://192.168.1.10:8080", "name": "Club"}, f)
        self.assertEqual(preset.take()["name"], "Club")

    def test_the_players_settings_written_back_by_hand(self):
        # The settings file the player writes back, edited in Notepad: a byte-order mark, Windows' line ends, spaces
        # and quotes round a value; the sound's keys are taken, nothing else.
        from opendmtq_client import values as choices
        text = "\ufeffvolume = 40\r\nmusic_volume=\"55\"\r\neq=' bass '\r\ndisplay=window\r\n"
        found = choices.took_back(choices.normalize({}), text.lstrip("\ufeff"))
        self.assertEqual(found, {"volume": 40, "music_volume": 55, "eq": "bass", "eq_low": 6})

    def test_a_bad_setting_keeps_its_default(self):
        os.makedirs(st.config_dir())
        with open(st.LauncherState.path(), "w") as f:
            json.dump({"version": 1, "values": {"fps": "9000", "volume": 20}}, f)
        s = st.LauncherState.load()
        self.assertEqual(s.values["fps"], "auto")
        self.assertEqual(s.values["volume"], 20)

    def test_sign_in_runs_out_and_is_forgotten(self):
        s = st.LauncherState()
        entry = s.add_server("http://example.test")
        entry.update(account="player1", cookie="c", expires=100)
        self.assertFalse(s.signed_in(now=200))
        self.assertTrue(s.signed_in(now=50))
        s.forget_sign_in()
        self.assertIsNone(s.server()["cookie"])
        # The account's ID stays, to fill the form in again.
        self.assertEqual(s.server()["account"], "player1")

    def test_no_secrets_in_what_is_shown(self):
        # --status shows what the launcher keeps, and its log keeps all it printed: the account, never the sign-in's
        # cookie (the settings file holds it, to stay signed in).
        from opendmtq_client import main
        s = st.LauncherState()
        s.add_server("http://example.test", "Example").update(account="player1", cookie="secret-cookie",
                                                               expires=4000000000)
        s.save()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            main.main(["--status"])
        self.assertIn("signed in: player1", out.getvalue())
        self.assertNotIn("secret-cookie", out.getvalue())
        with open(os.path.join(st.config_dir(), "logs", "launcher.log"), encoding="utf-8") as f:
            self.assertNotIn("secret-cookie", f.read())

    def test_removing_the_current_server(self):
        s = st.LauncherState()
        s.add_server("http://a.test")
        s.add_server("http://b.test")
        s.remove_server("http://b.test")
        self.assertEqual(s.current, "http://a.test")
        s.remove_server("http://a.test")
        self.assertIsNone(s.current)

    def test_a_server_without_a_name_is_said_by_its_address_once(self):
        # A site without SERVER_NAME answers its address (PUBLIC_HOST) for its name; an entry kept without a name has
        # its address for one: the address alone then, not "192.168.0.5:8080 (http://192.168.0.5:8080)".
        s = st.LauncherState()
        named = s.add_server("http://club.test:8790", "Club", "club.test:8790")
        self.assertTrue(st.has_own_name(named))
        self.assertEqual(st.label(named), "Club (http://club.test:8790)")
        for name, address in (("192.0.2.5:8080", "192.0.2.5:8080"), ("http://192.0.2.5:8080", ""),
                              ("192.0.2.5", ""), ("Site.Test:8080", "site.test:8080"), ("", "")):
            url = "http://site.test:8080" if "Site" in name else "http://192.0.2.5:8080"
            server = st._server({"url": url, "name": name, "address": address})
            self.assertFalse(st.has_own_name(server), name)
            self.assertEqual(st.label(server), url, name)

    def test_an_installers_id_fills_the_sign_in_until_one_works(self):
        # Play on this PC brings the owner's ID: the sign-in form has it, and nothing says a sign-in ended (nobody signed
        # in with it yet).
        s = st.LauncherState()
        s.add_server("http://192.168.1.10:8791", "Club")
        self.assertTrue(s.fill_account("http://192.168.1.10:8791", "admin"))
        server = s.server()
        self.assertEqual((server["fill"], server["account"]), ("admin", None))
        # The same again changes nothing; a server this launcher does not know takes nothing.
        self.assertFalse(s.fill_account("http://192.168.1.10:8791", "admin"))
        self.assertFalse(s.fill_account("http://other.test", "admin"))
        # Kept across a start, as the rest of the server is.
        s.save()
        self.assertEqual(st.LauncherState.load().server()["fill"], "admin")
        # A sign-in that holds stays as it is, whoever it is for: nothing to fill in there.
        server.update(account="player1", cookie="c", expires=time.time() + 3600, fill=None)
        self.assertFalse(s.fill_account("http://192.168.1.10:8791", "admin"))
        self.assertIsNone(server["fill"])
        # Once it has ended, the next ID brought fills the form again.
        s.forget_sign_in(server)
        self.assertTrue(s.fill_account("http://192.168.1.10:8791", "admin"))

    def test_the_installers_server_is_taken_once(self):
        preset.hand_over({"url": "http://example.test:8790", "name": "Club"})
        self.assertEqual(preset.take(), {"url": "http://example.test:8790", "name": "Club"})
        self.assertIsNone(preset.take())

    def test_the_installers_server_as_notepad_leaves_it(self):
        # The file the installer left, saved again by hand before the launcher's start: a byte order mark, Windows' line
        # ends, spaces round the address and the name. The same server all the same.
        import json
        os.makedirs(st.config_dir(), exist_ok=True)
        with open(os.path.join(st.config_dir(), preset.FILE_NAME), "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(json.dumps({"version": preset.FORMAT, "url": " http://example.test:8790/ ", "name": " Club "},
                               indent=2))
        self.assertEqual(preset.take(), {"url": "http://example.test:8790", "name": "Club"})

    def test_the_settings_as_notepad_leaves_them(self):
        # The launcher's settings saved again by hand: a byte order mark, Windows' line ends, the language in capitals
        # with spaces round it. Read as they were, never set aside as broken.
        s = st.LauncherState()
        s.language = "ko"
        s.save()
        with open(st.LauncherState.path(), encoding="utf-8") as f:
            text = f.read()
        with open(st.LauncherState.path(), "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(text.replace('"language": "ko"', '"language": "Ko "'))
        self.assertEqual(st.LauncherState.load().picked_language, "ko")


class WindowThread(Folder):
    """The window saves the state on its own thread while its worker threads ask servers (app.py)."""

    def test_a_save_never_catches_a_connect_half_made(self):
        # The window's Connect (the Online page's and the guide's) gets its answer on a worker thread while the
        # window's thread saves (a setting changed, a language picked, a game that ended). Each answer takes a moment,
        # as a server's does, so it comes among the saves; fifty rounds. A worker that changed the state itself left
        # saves listing the new server while "current" still named the one before, or naming a server without its own
        # name yet: the file half of one change.
        from opendmtq_client import i18n, pages
        state = st.LauncherState()
        # The window's task pump: what the worker threads hand over (app.post), run on this thread.
        tasks = queue.Queue()
        app = types.SimpleNamespace(words=i18n.Words("en"), state=state, post=tasks.put, begin=begin, server_check=None,
                                    download_error=None, app_note=None, user_acted=lambda: None,
                                    refresh_checks=lambda: None, keep=state.save)
        rounds = 50

        # Up to 2 ms, a different wait each round: where the answer lands among the saves differs too.
        waits = itertools.cycle([n / 10000.0 for n in range(20)])

        def about(base):
            time.sleep(next(waits))
            # Each server named after its own address: a name that is not its own was saved before it was set.
            return {"opendmtq": "0.8.0", "name": "Club at " + base, "address": base[len("http://"):], "app": True,
                    "providers": []}

        half_made = []
        with mock.patch.object(srv, "about", about):
            for i in range(rounds):
                answered = threading.Event()
                pages.check_server(app, "http://club%d.test" % i, then=answered.set)
                while not answered.is_set():
                    # The window's thread meanwhile: a save, then the task pump's turn.
                    state.save()
                    with open(st.LauncherState.path(), encoding="utf-8") as f:
                        saved = json.load(f)
                    servers = saved["servers"]
                    # Each Connect adds a server and plays on it: a whole save lists it last and names it current.
                    if servers and (saved["current"] != servers[-1]["url"]
                                    or any(s["name"] != "Club at " + s["url"] for s in servers)):
                        half_made.append((i, saved["current"], servers[-1]["url"], servers[-1]["name"]))
                    while not tasks.empty():
                        tasks.get_nowait()()
        self.assertEqual(half_made, [])
        # Every Connect went through, the last one played on.
        self.assertEqual(len(state.servers), rounds)
        self.assertEqual(state.current, "http://club%d.test" % (rounds - 1))

    def test_the_window_goes_on_when_its_settings_cannot_be_kept(self):
        # A full disk: each change is the window's all the same and says why it was not kept, on the status line or, from the
        # guide, which has none, in one dialog; the window closes as ever. (Before, the step that kept it stopped there: the
        # window could not be closed, and a game's end was never noticed.) With room again, the next change keeps them all.
        from opendmtq_client import app as launcher, dialogs, i18n
        state = st.LauncherState()
        state.save()
        said, gone = [], []
        words = i18n.Words("ko")
        app = types.SimpleNamespace(state=state, words=words, guide=None, dialog=None, not_kept=False, keep_open=False,
                                    user_acted=lambda: None, cancel_download=lambda: None, cancel_sign_in=lambda: None,
                                    _game_open=lambda: False, _go=lambda: gone.append(True), took_mtime=None,
                                    set_status=lambda message, tone="normal", **more: said.append((words.say(message), tone)))
        for name in ("changed", "keep", "_not_kept", "write_settings", "close", "_settings_mtime"):
            setattr(app, name, getattr(launcher.LauncherApp, name) if name == "_settings_mtime" else getattr(launcher.LauncherApp, name).__get__(app))
        why = "설정을 저장하지 못했습니다. 디스크 공간이 부족합니다."
        told = []
        with full_disk(), mock.patch.object(dialogs, "tell", lambda app, kind, title, message, *more: told.append((title, message))), \
                self.assertLogs("opendmtq_client", "ERROR"):
            app.changed("volume", 50)
            self.assertEqual((said, told), ([(why, "bad")], []))
            app.guide = object()
            app.changed("volume", 60)
            app.changed("volume", 70)
            self.assertEqual(told, [("저장 실패", why)])
            app.guide = None
            del said[:]
            app.close()
            self.assertEqual((said, gone), ([], [True]))
        self.assertEqual(st.LauncherState.load().values["volume"], 100)
        app.changed("gamma", 5)
        self.assertEqual(said, [(words("status.saved_now"), "normal")])
        self.assertEqual([st.LauncherState.load().values[name] for name in ("volume", "gamma")], [70, 5])

    def test_an_older_ready_check_never_replaces_a_newer_one(self):
        # Help's Check again pressed just before a download ends: the check asked first may answer last (a disk that
        # has not read the app's folder lately). Its answer is about the state before, and stays on screen until the
        # next check if it is taken: only the last check asked is.
        from opendmtq_client import actions
        from opendmtq_client import app as launcher
        state = st.LauncherState()
        tasks = []
        slow = threading.Event()
        asked = []

        def readiness(state, reached=None):
            # What the check reads when it runs: the server played on then.
            seen = state.current
            asked.append(seen)
            if len(asked) == 1:
                # The first check waits until the second has answered.
                slow.wait(5)
            return [actions.Check("server", True, seen)]

        # The server is not asked here (actions.reach): whether it answers is not what this test is about.
        app = types.SimpleNamespace(state=state, checks=None, checks_asked=0, post=tasks.append, begin=begin, status_sticky=True,
                                    guide=None, check_box=None, _paint_play=lambda: None, _reach=lambda force: None,
                                    page="play", page_follow=None, browser_signin=None, signin_ways=None)
        for name in ("refresh_checks", "_checked", "_say_state"):
            setattr(app, name, getattr(launcher.LauncherApp, name).__get__(app))

        def answers(count):
            # The worker threads' answers handed over (app.post), in the order they came.
            end = time.time() + 5
            while len(tasks) < count and time.time() < end:
                time.sleep(0.005)
            self.assertEqual(len(tasks), count)

        with mock.patch.object(actions, "readiness", readiness):
            state.add_server("http://first.test")
            app.refresh_checks()
            state.add_server("http://second.test")
            app.refresh_checks()
            answers(1)
            slow.set()
            answers(2)
        # The window's task pump runs them as they came: the second check's answer, then the first's.
        for task in tasks:
            task()
        self.assertEqual(asked, ["http://first.test", "http://second.test"])
        self.assertEqual([c.detail for c in app.checks], ["http://second.test"])


class StatusLine(Folder):
    """The window's status line: what it keeps gives way once the player does something, and says itself again in the
    language the window switches to."""

    def window(self, state, checks):
        """A stand-in for the window with the status line's own methods, the last ready check `checks`, no work under
        way and nothing drawn."""
        from opendmtq_client import app as launcher, i18n
        app = types.SimpleNamespace(state=state, checks=checks, busy=False, download=None, session=None,
                                    words=i18n.Words("en"), status_message=None, status_tone="normal",
                                    status_action=None, status_transient=False, status_sticky=False,
                                    update_found=None, _paint_status=lambda: None)
        for name in ("set_status", "user_acted", "_say_state", "ready", "busy_now", "_game_open", "server_answers",
                     "signed_in_now", "update_on_offer", "update_now"):
            setattr(app, name, getattr(launcher.LauncherApp, name).__get__(app))
        # The line's words as the window draws them (a property of the window's class).
        app.text = lambda: launcher.LauncherApp.status_text.fget(app)
        return app

    def test_an_outcome_gives_way_once_the_player_acts(self):
        # An installer's server taken while the window was open says "you play on it from now on"; the player then
        # picks another server (Online's Play here, which is acting): the line no longer claims the first.
        from opendmtq_client import actions, i18n
        state = st.LauncherState()
        state.add_server("http://stand.in", "Stand-in")
        state.add_server("http://club.test", "Club")
        app = self.window(state, [actions.Check("server", True, "Club")])
        app.set_status(i18n.Said("status.preset", name="Club"), "ok", sticky=True)
        self.assertIn("Club", app.text())
        state.current = "http://stand.in"
        app.user_acted()
        self.assertEqual((app.status_message.key, app.status_tone), ("status.ready", "normal"))
        # A red outcome gives way the same way: a failure is about its moment, not about every page after it.
        app.set_status(i18n.Said("status.error", error=srv.ServerError("x", "error.app.failed")), "bad", sticky=True)
        app.user_acted()
        self.assertEqual(app.status_message.key, "status.ready")

    def test_what_is_kept_waits_for_the_player(self):
        # The ready check that comes right after an outcome (a game that ended) does not take its place: only the
        # player doing something does.
        from opendmtq_client import actions, i18n
        state = st.LauncherState()
        state.add_server("http://stand.in", "Stand-in")
        app = self.window(state, [actions.Check("server", True, "Stand-in")])
        app.set_status(i18n.Said("status.ended", time=i18n.span(130)), "ok", sticky=True)
        app._say_state()
        self.assertEqual(app.text(), "The game closed after 2 min.")
        # Work under way says its own words: the state is not said over them.
        app.user_acted()
        app.busy = True
        app.set_status(i18n.Said("status.app_check"), "normal")
        app._say_state()
        self.assertEqual(app.status_message.key, "status.app_check")

    def test_a_newer_launcher_is_said_while_play_is_ready(self):
        # The look at the start found one: the line says it, with its update, in PLAY's ready state; a state to fix and
        # a kept outcome come first, and it comes back once they give way.
        from opendmtq_client import actions, i18n, updates
        state = st.LauncherState()
        state.add_server("http://stand.in", "Stand-in")
        app = self.window(state, [actions.Check("server", True, "Stand-in")])
        app.set_status(i18n.Said("status.ended", time=i18n.span(130)), "ok", sticky=True)
        app.update_on_offer(updates.Result("available", version="9.9.9"))
        self.assertEqual(app.text(), "The game closed after 2 min.")
        app.user_acted()
        self.assertEqual(app.text(), "OpenDMTQ 9.9.9 is available.")
        words, action = app.status_action
        self.assertEqual(app.words.say(words), "Update to 9.9.9")
        # Something to fix first: said instead, the update waiting for PLAY to be ready again.
        app.checks = [actions.Check("app", False, "none on this PC", page="online")]
        app._say_state()
        self.assertEqual(app.status_message.key, "status.fix_first")
        self.assertIsNone(app.status_action)

    def test_a_kept_line_says_itself_again_in_the_new_language(self):
        # The window switched to Korean redraws its line from what it kept, not from the English sentence it showed.
        from opendmtq_client import actions, i18n
        state = st.LauncherState()
        state.add_server("http://stand.in", "Stand-in")
        app = self.window(state, [actions.Check("server", True, "Stand-in")])
        app.set_status(i18n.Said("status.error", error=srv.ServerError("x", "error.app.failed")), "bad", sticky=True)
        english = app.text()
        app.words = i18n.Words("ko")
        self.assertNotEqual(app.text(), english)
        self.assertEqual(app.text(), i18n.Words("ko")("error.app.failed"))
        # A span of time inside the words is said in the new language too.
        app.set_status(i18n.Said("status.ended", time=i18n.span(130)), "ok", sticky=True)
        self.assertEqual(app.text(), i18n.Words("ko")("status.ended", time=i18n.Words("ko")("common.minutes", m=2)))

    def test_a_sign_in_that_ended_is_said_while_play_can_go(self):
        # Ready with the app this PC has, the sign-in gone (the ready check's Sign-in row a yellow ring): the line says
        # what that row says, in the warning's tone (before, it said "Ready to play." under a yellow row and a yellow card).
        from opendmtq_client import actions
        state = st.LauncherState()
        state.add_server("http://stand.in", "Stand-in")
        checks = [actions.Check("server", True, "Stand-in"), actions.Check("account", False, "player1", page="online"),
                  actions.Check("app", True, "2026-11-09")]
        # An account signed in before: its sign-in ended.
        state.server()["account"] = "player1"
        app = self.window(state, checks)
        app._say_state()
        self.assertEqual((app.status_message.key, app.status_tone), ("status.signin_ended", "warn"))
        self.assertEqual(app.text(), "Your sign-in ended. PLAY starts the app on this PC.")
        # None yet: said as the PLAY page's card says it.
        state.server()["account"] = None
        app._say_state()
        self.assertEqual(app.text(), "Not signed in yet. PLAY starts the app on this PC.")
        # Signed in again: ready.
        app.checks = [checks[0], actions.Check("account", True, "player1"), checks[2]]
        app._say_state()
        self.assertEqual(app.status_message.key, "status.ready")

    def test_a_connection_test_that_finds_the_server_gone_is_said_at_once(self):
        # The test of the server PLAY plays on finds nothing answering at its port: the ready check takes that as its
        # last answer from the server and is made again, so the status line says the server does not answer at once
        # (before: "Ready to play." and a lit Server row until the window's next look, a minute later); a test that finds
        # it answering again says it is back. A test of another address leaves the ready check as it is.
        from opendmtq_client import actions, connection
        from opendmtq_client import app as launcher
        state = st.LauncherState()
        state.add_server("http://stand.in", "Stand-in")
        app = self.window(state, [actions.Check("server", True, "Stand-in"), actions.Check("app", True, "2026-11-09")])
        app._say_state()
        self.assertEqual(app.status_message.key, "status.ready")
        asked = []
        app.refresh_checks = lambda force=False: asked.append(force)
        app.server_reached = None
        for name in ("_test_done", "_test_reached"):
            setattr(app, name, getattr(launcher.LauncherApp, name).__get__(app))
        gone = connection.Result("http://stand.in")
        gone.step("port").done("bad", "refused_none", 1.0, host="stand.in", port=80, url="", first=8791, last=8799,
                               seconds=5, why="")
        test = {"id": 1, "url": "http://stand.in", "running": True, "steps": {}, "result": None}
        app._test_done(test, gone)
        self.assertEqual(asked, [False])
        reached = app.server_reached["reached"]
        self.assertIsInstance(reached, BaseException)
        # The ready check made with that answer: its Server row not answering (PLAY still goes, with this PC's app), the
        # status line saying so.
        server = next(c for c in actions.readiness(state, reached=reached) if c.key == "server")
        self.assertEqual((server.ok, server.blocks), (False, False))
        app.checks = [server, actions.Check("app", True, "2026-11-09")]
        app._say_state()
        self.assertEqual((app.status_message.key, app.status_tone), ("status.server_down", "warn"))
        # Back: a test whose server step got through.
        back = connection.Result("http://stand.in")
        back.step("server").done("ok", "ok", 1.0, name="Stand-in", version="0.11.3")
        app._test_done(dict(test, running=True), back)
        self.assertIs(app.server_reached["reached"], True)
        # Another address tested: nothing of the ready check changed.
        app._test_done(dict(test, url="http://other.test", running=True), gone)
        self.assertIs(app.server_reached["reached"], True)
        self.assertEqual(len(asked), 2)

    def test_a_server_that_does_not_answer_is_said_while_play_can_go(self):
        # Ready with the app this PC has, the server not answering: the line says so, in the warning's tone.
        from opendmtq_client import actions
        state = st.LauncherState()
        state.add_server("http://stand.in", "Stand-in")
        down = actions.Check("server", False, "Cannot reach it.", page="online", blocks=False)
        app = self.window(state, [down, actions.Check("app", True, "2026-11-09")])
        app._say_state()
        self.assertEqual((app.status_message.key, app.status_tone), ("status.server_down", "warn"))

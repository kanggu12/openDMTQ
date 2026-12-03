"""Tests for `opendmtq doctor`: each mismatch that leaves phones unable to connect or update fails."""

import hashlib
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from opendmtq_cli import app, checks, env

from .sandbox import Sandbox


def install(sb, key=b"key", signed_with=None):
    """A complete install: client data, base APK, a running server, and an app built for .env's
    address and signed with signed_with (the key in data/apk/keystore by default)."""
    host = sb.env()["PUBLIC_HOST"]
    sb.write("data/content/web/patch/phone_new/1.003.005/android/patch_new.csv.lz4", b"")
    sb.write("data/apk/base/client.apk", b"apk")
    if key is not None:
        sb.write("data/apk/keystore/opendmtq.jks", key)
    sb.write("data/apk/out/OpenDMTQ-x.apk", b"app")
    sb.write("data/apk/out/latest.json", json.dumps({
        "file": "OpenDMTQ-x.apk", "host": host, "runtime": None,
        "key_sha256": hashlib.sha256(signed_with or key).hexdigest()}))
    sb.state = "running"


class DoctorTest(unittest.TestCase):
    def test_a_complete_install_passes(self):
        with Sandbox() as sb:
            install(sb)
            self.assertEqual(checks.doctor(), 0, sb.output())
            # CLI-237: the Docker Compose it found, new enough for compose.yaml.
            self.assertIn("Docker Compose 2.29.7", sb.output())

    def test_a_docker_compose_too_old_for_compose_yaml_fails(self):
        # CLI-237: 2.19 cannot read compose.yaml (depends_on with required: false): doctor says which version it needs.
        with Sandbox() as sb:
            install(sb)
            sb.programs[("docker", "compose", "version")] = subprocess.CompletedProcess([], 0, "v2.19.1\n", "")
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("Docker Compose 2.19.1 cannot read this server's compose.yaml: it needs Docker Compose 2.20 or newer",
                          sb.output())

    def test_a_desktop_compose_reads_as_its_numbers(self):
        # CLI-237: Docker Desktop's own spelling of a new enough one (2.20.2-desktop.1) passes.
        with Sandbox() as sb:
            install(sb)
            sb.programs[("docker", "compose", "version")] = subprocess.CompletedProcess([], 0, "2.20.2-desktop.1\n", "")
            self.assertEqual(checks.doctor(), 0, sb.output())
            self.assertIn("Docker Compose 2.20.2-desktop.1", sb.output())

    def test_an_app_signed_with_another_key_fails(self):
        # restore --with-key put the old key back, but /apk still offers the app signed with the new one.
        with Sandbox() as sb:
            install(sb, key=b"old key", signed_with=b"key made by setup")
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("./opendmtq apk", sb.output())

    def test_a_missing_key_fails(self):
        # The key alone comes back: the database and the rest stay (CLI-241).
        with Sandbox() as sb:
            install(sb, key=None, signed_with=b"lost key")
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("./opendmtq restore <backup> --key-only puts a backup's key back", sb.output())
            self.assertNotIn("--with-key", sb.output())

    @staticmethod
    def backup_with_players(sb, name, players):
        """A backup archive in data/backups whose database holds players (and the check account, which counts for none)."""
        import io
        import sqlite3
        import tarfile
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dmtq.db3")
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE Member (id INTEGER PRIMARY KEY, nickname TEXT, guid TEXT, udid TEXT)")
            con.executemany("INSERT INTO Member (id, nickname, guid, udid) VALUES (?, ?, ?, ?)",
                            [(n, f"p{n}", str(n), f"phone-{n}") for n in range(1, players + 1)]
                            + [(99, "check", "99", checks.CHECK_UDID)])
            con.commit()
            con.close()
            with open(path, "rb") as f:
                data = f.read()
        folder = sb.path("data/backups")
        os.makedirs(folder, exist_ok=True)
        with tarfile.open(os.path.join(folder, name), "w:gz") as tar:
            for member, content in (("dmtq.db3", data), ("custom/ids.json", b"{}")):
                info = tarfile.TarInfo(member)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))

    def test_a_missing_database_beside_the_servers_backups_fails(self):
        # The server down, its database gone, its backups beside it: said with the restore of the newest one of its own
        # (CLI-242; before, nothing said it, and the server's next start made a new, empty one in its place).
        with Sandbox() as sb:
            install(sb)
            sb.state = "exited"
            self.backup_with_players(sb, "opendmtq-server-backup-20261126-191900-stop.tar.gz", 5)
            self.backup_with_players(sb, "opendmtq-server-backup-20261127-080000-uploaded.tar.gz", 1)
            self.assertGreaterEqual(checks.doctor(), 2, sb.output())
            self.assertIn("the database data/state/dmtq.db3 is missing; the newest backup, "
                          "opendmtq-server-backup-20261126-191900-stop.tar.gz, holds the server's data: ./opendmtq restore "
                          "opendmtq-server-backup-20261126-191900-stop.tar.gz puts it back", sb.output())

    def test_another_servers_data_is_never_the_way_back(self):
        # A move that replaced another server's data kept it here (before-replace), newer than this server's own backup:
        # doctor names this server's own, and with that one alone none (DB-170; before, it named the other server's data
        # as holding this server's, whose restore would bring back that server's players).
        with Sandbox() as sb:
            install(sb)
            sb.state = "exited"
            self.backup_with_players(sb, "opendmtq-server-backup-20261126-191900-stop.tar.gz", 5)
            self.backup_with_players(sb, "opendmtq-server-backup-20261201-181548-before-replace.tar.gz", 2)
            self.assertGreaterEqual(checks.doctor(), 2, sb.output())
            self.assertIn("the newest backup, opendmtq-server-backup-20261126-191900-stop.tar.gz, holds the server's data",
                          sb.output())
            self.assertNotIn("before-replace", sb.output())
        with Sandbox() as sb:
            install(sb)
            sb.write("data/state/dmtq.db3", b"made anew")
            self.backup_with_players(sb, "opendmtq-server-backup-20261201-181548-before-replace.tar.gz", 2)
            self.assertEqual(checks.doctor(), 0, sb.output())
            self.assertNotIn("holds no players", sb.output())

    def test_no_players_beside_a_backup_that_holds_them_fails(self):
        # The server's start made a new, empty database in the lost one's place: it answers with no players, while the
        # newest backup of its own holds five (CLI-242; before, doctor said "All good").
        with Sandbox() as sb:
            install(sb)
            sb.write("data/state/dmtq.db3", b"made anew")
            self.backup_with_players(sb, "opendmtq-server-backup-20261126-191900-stop.tar.gz", 5)
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("the server's database holds no players, while the newest backup, "
                          "opendmtq-server-backup-20261126-191900-stop.tar.gz, holds 5: ./opendmtq restore "
                          "opendmtq-server-backup-20261126-191900-stop.tar.gz puts that backup's data back", sb.output())

    def test_a_backup_before_a_change_made_on_purpose_or_with_no_players_says_nothing(self):
        # The newest backup taken before a deletion (the players deleted on purpose), and one with no players: nothing.
        for name, players in (("opendmtq-server-backup-20261126-191900-before-delete.tar.gz", 5),
                              ("opendmtq-server-backup-20261126-191900-daily.tar.gz", 0)):
            with self.subTest(name=name), Sandbox() as sb:
                install(sb)
                sb.write("data/state/dmtq.db3", b"in use")
                self.backup_with_players(sb, name, players)
                self.assertEqual(checks.doctor(), 0, sb.output())
                self.assertNotIn("holds no players", sb.output())

    def test_a_stopped_edge_fails(self):
        with Sandbox() as sb:
            install(sb)
            sb.edge = "exited"
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("edge proxy", sb.output())

    def test_a_broken_https_door_fails(self):
        with Sandbox() as sb:
            install(sb)
            sb.https = "HTTPS does not answer on port 80"
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("HTTPS does not answer", sb.output())

    def test_lan_address_and_listen_port_must_agree(self):
        # The app calls port 80 (no port in the address), the server listens on 8790.
        with Sandbox("PUBLIC_HOST=192.168.0.20\nLISTEN_PORT=8790\n", detected="192.168.0.20") as sb:
            install(sb)
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("8790", sb.output())

    def test_a_port_in_the_lan_address_is_not_a_new_address(self):
        with Sandbox("PUBLIC_HOST=192.168.0.10:8080\nLISTEN_PORT=8080\n") as sb:
            install(sb)
            self.assertEqual(checks.doctor(), 0, sb.output())
            self.assertNotIn("now uses", sb.output())

    def test_docker_desktop_nat_address_is_not_offered_as_the_new_one(self):
        # WSL in NAT mode with Docker Desktop: phones use the Windows address, WSL routes from 172.x.
        with Sandbox(detected="172.22.80.5", wsl=True) as sb:
            install(sb)
            checks.doctor()
            self.assertNotIn("172.22.80.5", sb.output())

    def test_repository_on_a_windows_drive_is_flagged(self):
        with Sandbox() as sb:
            install(sb)
            with mock.patch.object(env, "windows_drive", return_value=True, create=True):
                checks.doctor()
            self.assertIn("Windows drive", sb.output())


def game_server(host):
    """checks.http in place of a working server on 127.0.0.1:80 that sends phones to host."""
    def answer(url, data=None, json_body=None, method=None, timeout=10, headers=None):
        prefix = "http://127.0.0.1:80"
        if not url.startswith(prefix + "/"):
            return 0, b""
        path = url[len(prefix):]
        if path == "/opendmtq/health.php":
            return 200, json.dumps({"ok": True, "host": host}).encode()
        if path == "/DMQ/rpc":
            results = {
                "service.getInfo": {"api_url": f"http://{host}/DMQ/rpc", "file_server_url": f"http://{host}/",
                                    "event_url": f"http://{host}/event/", "file_manage_ver": "1.003.005"},
                "user.loginV2": {"guid": "7"},
                "game.getSongUrl": {"pmang": [f"http://{host}/DMQ/Songs/1/1.fpk"]},
                "game.getPatternUrl": f"http://{host}/DMQ/Patterns/1",
            }
            return 200, json.dumps([{"id": 1, "result": results[json_body[0]["method"]]}]).encode()
        if path.endswith("/login_dmq"):
            return 200, json.dumps({"value": {"access_token": "token"}}).encode()
        files = {"/DMQ/Patterns/1", "/apk"} | {f"/DMQ/Songs/{i}/{i}.fpk" for i in (1, 2)} \
            | {f"/viewImg/eye/{name}.png" for name in ("paperplanes", "neonrain")}
        return (200, b"") if path in files else (404, b"")
    return answer


class WithoutItsDatabaseTest(unittest.TestCase):
    """CLI-264: a server that answers without its database (its file gone under it), in status's and doctor's words."""

    def test_status_says_the_database_missing_and_no_players_none(self):
        # Before: "players  None", and the database line as if its file were there.
        with Sandbox("PUBLIC_HOST=192.168.0.10\nADMIN_PASSWORD=pw\n") as sb:
            install(sb)
            sb.write("data/backups/opendmtq-server-backup-20261126-191900-stop.tar.gz", b"x")
            answer = json.dumps({"ok": False, "host": "192.168.0.10", "songs": 3, "patch": "1.003.005", "game_data": True,
                                 "database": False, "players": None, "writable": False}).encode()
            with mock.patch.object(checks, "http", lambda url, **k: (503, answer)):
                app.cmd_status(None)
            said = " ".join(sb.output().split())
            self.assertIn("players not known: no database answers", said)
            self.assertNotIn("None", said)
            self.assertIn("database missing: the newest backup, opendmtq-server-backup-20261126-191900-stop.tar.gz, holds "
                          "its data (./opendmtq restore opendmtq-server-backup-20261126-191900-stop.tar.gz puts it back)",
                          said)

    def test_doctor_says_why_the_server_is_unhealthy_in_words(self):
        # Before, it printed the health page's JSON as the reason ("server unhealthy: {...}").
        with Sandbox() as sb:
            install(sb)
            answer = json.dumps({"ok": False, "host": sb.env()["PUBLIC_HOST"], "songs": 3, "patch": "1.003.005",
                                 "game_data": False, "database": False, "players": None}).encode()
            with mock.patch.object(checks, "http", lambda url, **k: (503, answer)):
                checks.doctor()
            self.assertIn("server unhealthy: it answers without its database; no client data yet (./opendmtq import "
                          "<folder>)", sb.output())
            self.assertNotIn('"players"', sb.output())


class EndToEndTest(unittest.TestCase):
    def test_a_working_server_passes_every_step(self):
        # The walk reaches the song files and the download, all on this machine's server.
        with Sandbox() as sb:
            sb.write("data/content/songs.json",
                     json.dumps([{"song_id": 1, "name": "paperplanes"}, {"song_id": 2, "name": "neonrain"}]))
            sb.state = "running"
            # The download is behind the site's sign-in: a stranger is sent to it.
            to_sign_in = lambda method, path, *a, **k: (302, {"Location": "/opendmtq/login.php?next=%2Fapk"}, b"") if path == "/apk" else (404, {}, b"")
            with mock.patch.object(checks, "http", game_server("192.168.0.10")), mock.patch.object(checks, "_raw", to_sign_in):
                self.assertEqual(checks.end_to_end(), 0, sb.output())
            self.assertIn("all 2 songs", sb.output())

    def test_the_walk_fetches_the_served_lists_first_song_and_none_without_songs(self):
        # CLI-261: the song and chart the walk downloads are the served list's first and its first chart (before, it asked
        # for song 1 and chart 1 whatever the list held): a setup without the song data (--no-songs, the client data alone)
        # ended "error: 3 checks of the self-check failed above" on a server that works.
        asked = []
        server = game_server("192.168.0.10")

        def answer(url, data=None, json_body=None, method=None, timeout=10, headers=None):
            # The URLs the server hands out are those of the song and the chart asked for.
            if url.endswith("/DMQ/rpc") and json_body[0]["method"] in ("game.getSongUrl", "game.getPatternUrl"):
                call = json_body[0]
                asked.append((call["method"], call["params"][1]))
                n = call["params"][1]
                result = ({"pmang": [f"http://192.168.0.10/DMQ/Songs/{n}/{n}.fpk"]} if call["method"] == "game.getSongUrl"
                          else f"http://192.168.0.10/DMQ/Patterns/{n}")
                return 200, json.dumps([{"id": 1, "result": result}]).encode()
            if url.endswith(("/DMQ/Songs/2/2.fpk", "/DMQ/Patterns/2001", "/viewImg/eye/neonrain.png")):
                return 200, b""
            return server(url, data=data, json_body=json_body, method=method, timeout=timeout, headers=headers)

        def to_sign_in(method, path, *a, **k):
            # The download behind the site's sign-in, as the server has it.
            return (302, {"Location": "/opendmtq/login.php?next=%2Fapk"}, b"") if path == "/apk" else (404, {}, b"")

        for listed in ([], None):
            with Sandbox() as sb:
                if listed is not None:
                    sb.write("data/content/songs.json", json.dumps(listed))
                sb.state = "running"
                del asked[:]
                with mock.patch.object(checks, "http", answer), mock.patch.object(checks, "_raw", to_sign_in):
                    self.assertEqual(checks.end_to_end(), 0, sb.output())
                self.assertEqual(asked, [])
                self.assertNotIn("missing file", sb.output())
        with Sandbox() as sb:
            sb.write("data/content/songs.json", json.dumps([
                {"song_id": 2, "name": "neonrain", "song_patterns": [{"pattern_id": 2001, "line": 4}]},
                {"song_id": 1, "name": "paperplanes", "song_patterns": [{"pattern_id": 1, "line": 4}]}]))
            sb.state = "running"
            with mock.patch.object(checks, "http", answer), mock.patch.object(checks, "_raw", to_sign_in):
                self.assertEqual(checks.end_to_end(), 0, sb.output())
            self.assertEqual(asked, [("game.getSongUrl", 2), ("game.getPatternUrl", 2001)])
            self.assertIn("song and pattern downloads: 2 files", sb.output())

    def test_lan_address_and_listen_port_must_agree(self):
        # Every request of the walk goes to LISTEN_PORT, so only this check can see it.
        with Sandbox("PUBLIC_HOST=192.168.0.20\nLISTEN_PORT=8790\n") as sb:
            sb.state = "running"
            # Nothing answers RPC here; the walk stops after the boot call.
            self.assertGreaterEqual(checks.end_to_end(), 2, sb.output())
            self.assertIn("8790", sb.output())


class BuildStatusTest(unittest.TestCase):
    """The builder's last run (data/apk/out/build.json): when it failed, ./opendmtq up stops on it and
    the portal may tell players to ask the owner, so doctor and status say why."""

    def status(self, sb, **fields):
        sb.write("data/apk/out/build.json", json.dumps({"host": sb.env()["PUBLIC_HOST"], "time": int(time.time()),
                                                        **fields}))

    def test_doctor_says_why_there_is_no_app(self):
        # "run ./opendmtq apk" alone would fail the same way.
        with Sandbox() as sb:
            install(sb)
            os.remove(sb.path("data/apk/out/latest.json"))
            self.status(sb, state="failed", error="data/apk/base holds different clients; choose one with "
                                                  "BASE_APK=<file name> in .env: a.apk, b.apk")
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("holds different clients", sb.output())

    def test_doctor_says_when_the_game_data_came_without_its_screens(self):
        with Sandbox() as sb:
            install(sb)
            sb.write("data/custom/missing-game-files.json", json.dumps(["dlc/d_screens.unity3d"]))
            self.assertGreaterEqual(checks.doctor(), 1, sb.output())
            self.assertIn("of the game's own files are missing (dlc/d_screens.unity3d", sb.output())
            self.assertIn("Import the client data again", sb.output())

    def test_doctor_fails_on_a_failed_rebuild(self):
        # An app for this address exists, but rebuilding it failed: every up stops on that.
        with Sandbox() as sb:
            install(sb)
            self.status(sb, state="failed", error="smali: the clipboard read as empty: expected 1 match(es), found 0; unsupported base APK")
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("expected 1 match(es), found 0", sb.output())
            self.assertIn("phones still get OpenDMTQ-x.apk", sb.output())

    def test_a_build_cut_off_long_ago_is_a_failure(self):
        with Sandbox() as sb:
            install(sb)
            self.status(sb, state="building", time=int(time.time()) - checks.STALE_BUILD - 60)
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn("stopped part-way", sb.output())

    def test_a_build_under_way_or_done_is_no_problem(self):
        with Sandbox() as sb:
            install(sb)
            self.status(sb, state="building")
            self.assertEqual(checks.doctor(), 0, sb.output())
            self.status(sb, state="done")
            self.assertEqual(checks.doctor(), 0, sb.output())

    def test_a_failure_for_another_address_is_not_this_ones(self):
        with Sandbox() as sb:
            install(sb)
            sb.write("data/apk/out/build.json", json.dumps({"state": "failed", "host": "10.0.0.1", "error": "x"}))
            self.assertEqual(checks.doctor(), 0, sb.output())

    def test_status_shows_a_failed_build(self):
        with Sandbox() as sb:
            install(sb)
            self.status(sb, state="failed", error="signing failed")
            sb.call(app.cmd_status)
            self.assertIn("FAILED: signing failed", sb.output())


class SignInServicesTest(unittest.TestCase):
    """The sign-in services that are on and sign nobody in, in doctor's and status's words (before: everything was fine)."""

    def test_doctor_and_status_name_them(self):
        says = 'nobody can sign in until its client secret is entered again: ./opendmtq signin change "Keycloak" --client-secret-file -'
        with Sandbox() as sb:
            install(sb)
            # Asked where the admin pages run: nothing more is started for a look.
            sb.programs[("docker", "exec")] = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "items": [{"name": "Keycloak", "says": says}]}) + "\n", "")
            self.assertEqual(checks.doctor(), 1, sb.output())
            self.assertIn(f"Keycloak: {says}", sb.output())
            self.assertEqual(sb.tool_calls, [])
        with Sandbox() as sb:
            install(sb)
            sb.programs[("docker", "exec")] = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "items": [{"name": "Keycloak", "says": says}]}) + "\n", "")
            sb.call(app.cmd_status)
            self.assertIn(f"sign-in Keycloak: {says}", " ".join(sb.output().split()))
            # A server without services, or whose database cannot say it now: no line.
            for answer in ('{"ok": true, "items": []}', '{"ok": false, "why": "old_schema"}', "Traceback", ""):
                sb.programs[("docker", "exec")] = subprocess.CompletedProcess([], 0, answer, "")
                before = len(sb.output())
                sb.call(app.cmd_status)
                self.assertNotIn("sign-in", sb.output()[before:])


class WordingTest(unittest.TestCase):
    def test_an_app_without_the_runtime_is_for_phones_that_run_32_bit_apps(self):
        # It runs on 64-bit phones that still run 32-bit apps too, not on 32-bit phones only.
        with Sandbox() as sb:
            install(sb)
            checks.doctor()
            self.assertIn("phones that still run 32-bit apps", sb.output())
            self.assertNotIn("32-bit phones only", sb.output())


if __name__ == "__main__":
    unittest.main()

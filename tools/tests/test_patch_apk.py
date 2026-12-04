"""Tests for the patcher's bookkeeping around a build: the signing key, its scratch space, which
builds it keeps, and how it finds the base APK. apktool, the signer and keytool are faked."""

import contextlib
import errno
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import struct
import subprocess
import tempfile
import zipfile
import threading
import time
import unittest
from unittest import mock

from opendmtq_tools import unity_assets, builder, client_marks, patch_apk

HOST = "192.168.0.10"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Workshop:
    """data/apk in a temporary folder; the external programs write what they would."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.apk = self._tmp.name
        for d in ("base", "out", "keystore"):
            os.makedirs(os.path.join(self.apk, d))
        self.base = self.write("base/client.apk", b"base")
        self.work = os.path.join(self.apk, "scratch")
        # Make apktool's rebuild fail, as a client it cannot rebuild would.
        self.fail_rebuild = False
        # What the signer writes: each build can tell its app apart from the last one's.
        self.signed = b"signed"
        # keytool's command lines and environments, as it was run.
        self.keytool_runs = []
        # The signer's command lines, with the arguments its file held and that file's mode, as it was run.
        self.signer_runs = []

    def path(self, rel):
        return os.path.join(self.apk, rel)

    def write(self, rel, data):
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb" if isinstance(data, bytes) else "w") as f:
            f.write(data)
        return path

    def manifest(self, rel="out/latest.json"):
        with open(self.path(rel), encoding="utf-8") as f:
            return json.load(f)

    def run(self, cmd, *args, **kwargs):
        if cmd[0] == "java" and cmd[1].startswith("@"):
            # Java's argument file (java @file): its arguments in double quotes, a backslash escaping what follows.
            with open(cmd[1][1:], encoding="utf-8") as f:
                held = [re.sub(r"\\(.)", r"\1", a) for a in re.findall(r'"((?:[^"\\]|\\.)*)"', f.read())]
            self.signer_runs.append((list(cmd), held, stat.S_IMODE(os.stat(cmd[1][1:]).st_mode)))
            cmd = ["java"] + held

        def arg(flag):
            return cmd[cmd.index(flag) + 1]
        if cmd[0] == "keytool":
            self.keytool_runs.append((list(cmd), dict(kwargs.get("env") or {})))
            self.write(os.path.relpath(arg("-keystore"), self.apk), b"new key")
        elif cmd[:3] == ["java", "-jar", patch_apk.APKTOOL] and cmd[3] == "d":
            os.makedirs(arg("-o"))
        elif cmd[:3] == ["java", "-jar", patch_apk.APKTOOL] and cmd[3] == "b":
            if self.fail_rebuild:
                raise subprocess.CalledProcessError(1, cmd)
            self.write(os.path.relpath(arg("-o"), self.apk), b"unsigned")
        elif cmd[:3] == ["java", "-jar", patch_apk.SIGNER]:
            self.write(os.path.relpath(os.path.join(arg("-o"), "unsigned-aligned-signed.apk"), self.apk), self.signed)
        else:
            raise AssertionError(f"unexpected program: {cmd}")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def build(self, *args):
        return patch_apk.main(["--host", HOST, "--stamp", "2026.11.01", *args])

    def status(self):
        """data/apk/out/build.json, as the builder left it."""
        with open(self.path("out/build.json"), encoding="utf-8") as f:
            return json.load(f)

    def __enter__(self):
        self._patches = [
            mock.patch.multiple(patch_apk, APK_DIR=self.apk, WORK=self.work, RUNTIME_DIR=self.path("arm32"),
                                inspect=lambda path: {"kind": "original", "version": "1.3.4", "hosts": [], "known": True},
                                patch_metadata=mock.DEFAULT, redirect_smali=mock.DEFAULT,
                                patch_smali=mock.DEFAULT, patch_il2cpp=mock.DEFAULT, patch_assets=mock.DEFAULT, patch_settings=mock.DEFAULT, log=mock.DEFAULT),
            mock.patch.object(patch_apk, "patch_label", return_value="TECHNIKA Q (test)"),
            mock.patch.object(patch_apk, "patch_package"),
            mock.patch.object(patch_apk, "patch_target"),
            mock.patch.object(patch_apk, "patch_entries"),
            mock.patch.object(patch_apk.qr, "write", create=True),
            mock.patch.object(builder, "OUT", self.path("out")),
            # The installer for Windows only where a test puts one, and no release to fetch it from: no test reaches the
            # internet.
            mock.patch.object(builder.windows_client, "HERE", self.path("no-code")),
            mock.patch.object(builder.windows_client, "RELEASES", "file:///nowhere"),
            mock.patch("subprocess.run", self.run),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()
        return False


class KeyTest(unittest.TestCase):
    def test_first_build_creates_the_key_and_records_it(self):
        with Workshop() as w:
            w.build()
            self.assertEqual(w.manifest()["key_sha256"], sha256(b"new key"))

    def test_a_lost_key_is_not_replaced(self):
        # Phones hold apps signed with the old key; an app signed with a new one cannot update them.
        with Workshop() as w:
            w.write("out/latest.json", json.dumps({"file": "OpenDMTQ-old.apk", "host": HOST,
                                                   "key_sha256": sha256(b"lost key")}))
            with self.assertRaises(SystemExit) as e:
                w.build()
            # The key alone back from a backup, the way each install has (CLI-244): the Backups page's on every one, the
            # command line's on Docker Compose; never a whole restore, which takes the database back too.
            self.assertIn("the admin pages' Backups page", str(e.exception))
            self.assertIn("Restore the signing key", str(e.exception))
            self.assertIn("./opendmtq restore <backup> --key-only", str(e.exception))
            self.assertNotIn("--with-key", str(e.exception))
            self.assertFalse(os.path.exists(w.path("keystore/opendmtq.jks")))

    def test_the_builder_reports_a_lost_key_at_start(self):
        with Workshop() as w:
            w.write("out/OpenDMTQ-old.apk", b"app")
            w.write("out/latest.json", json.dumps({
                "file": "OpenDMTQ-old.apk", "host": HOST, "base_sha256": sha256(b"base"),
                "patcher": patch_apk.VERSION, "key_sha256": sha256(b"lost key"), "runtime": None,
                "label": "TECHNIKA Q (192.168.0.10)"}))
            self.assertIsNotNone(builder.reason_to_build(HOST, w.base))
            # With the key in place the same app is current.
            w.write("keystore/opendmtq.jks", b"lost key")
            self.assertIsNone(builder.reason_to_build(HOST, w.base))

    def test_the_signer_does_not_get_the_password_on_its_command_line(self):
        # Every user of the machine can read a process's command line: the signer's arguments go in a file of this
        # user's alone, gone once it has run.
        with Workshop() as w:
            w.build()
            [(cmd, held, mode)] = w.signer_runs
            with open(w.path("keystore/password.txt"), encoding="utf-8") as f:
                password = f.read().strip()
            self.assertFalse([part for part in cmd if password in part], cmd)
            # Each password joined to its option: apart from it, one that begins with a dash is read as an option, and the
            # signer then signs nothing and says it ended well.
            self.assertIn(f"--ksPass={password}", held)
            self.assertIn(f"--ksKeyPass={password}", held)
            self.assertNotIn(password, held)
            self.assertEqual(held[:2], ["-jar", patch_apk.SIGNER])
            self.assertEqual(mode, 0o600)
            self.assertFalse(os.path.exists(cmd[1][1:]))

    def test_keytool_does_not_get_the_password_on_its_command_line(self):
        # A failed run's error (recorded in build.json, shown on the admin pages) and the process
        # list would show it.
        with Workshop() as w:
            w.build()
            [(cmd, env)] = w.keytool_runs
            with open(w.path("keystore/password.txt"), encoding="utf-8") as f:
                password = f.read().strip()
            self.assertNotIn(password, cmd)
            self.assertIn("-storepass:env", cmd)
            self.assertEqual(env.get(cmd[cmd.index("-storepass:env") + 1]), password)


class ScratchTest(unittest.TestCase):
    def test_removed_after_a_build(self):
        with Workshop() as w:
            w.build()
            self.assertFalse(os.path.exists(w.work))

    def test_removed_after_a_failed_build(self):
        with Workshop() as w:
            w.fail_rebuild = True
            with self.assertRaises(subprocess.CalledProcessError):
                w.build()
            self.assertFalse(os.path.exists(w.work))


class KeepTest(unittest.TestCase):
    def test_a_build_for_another_address_keeps_the_portal_download(self):
        with Workshop() as w:
            w.write("keystore/opendmtq.jks", b"key")
            w.write("keystore/password.txt", "pw\n")
            # The portal offers the oldest of ten builds.
            for i in range(10):
                name = f"OpenDMTQ-10.0.0.{i}-v2026.10.{10 + i}.apk"
                os.utime(w.write(f"out/{name}", b"app"), (1_700_000_000 + i, 1_700_000_000 + i))
            offered = "OpenDMTQ-10.0.0.0-v2026.10.10.apk"
            w.write("out/latest.json", json.dumps({"file": offered, "host": "10.0.0.0", "key_sha256": sha256(b"key")}))
            patch_apk.main(["--host", "friend.example.com", "--stamp", "2026.11.01", "--keep-latest"])
            self.assertTrue(os.path.exists(w.path("out/" + offered)))
            self.assertEqual(w.manifest()["file"], offered)
            # Still only the newest ten besides it.
            builds = [f for f in os.listdir(w.path("out")) if f.endswith(".apk")]
            self.assertEqual(len(builds), 11)


class BaseTest(unittest.TestCase):
    def test_a_misspelt_base_apk_says_so(self):
        # BASE_APK=<file name> in .env reaches find_base as given.
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "game.apk"), "wb").close()
            with self.assertRaises(SystemExit) as e:
                patch_apk.find_base(d, "gmae.apk")
            self.assertIn("gmae.apk", str(e.exception))
            self.assertIn("game.apk", str(e.exception))

    def test_of_different_clients_the_newest_is_used(self):
        # A build must still work from the setup pages, which have no way to edit .env. Two clients alike (test_clients
        # has the other orders): the newest.
        alike = {"kind": "original", "version": "1.3.4", "hosts": [], "known": True}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "inspect", return_value=alike):
            for name, text, age in (("older.apk", b"one", 100), ("newer.apk", b"two", 0)):
                path = os.path.join(d, name)
                with open(path, "wb") as f:
                    f.write(text)
                os.utime(path, (time.time() - age, time.time() - age))
            with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
                self.assertEqual(os.path.basename(patch_apk.find_base(d)), "newer.apk")
            self.assertIn("using newer.apk", said.getvalue())

    def test_no_base_folder_says_what_to_do(self):
        # A fresh install before the import: a message, not a traceback.
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as e:
                patch_apk.find_base(os.path.join(d, "base"))
            self.assertIn("opendmtq import", str(e.exception))

    def test_unusable_apks_are_named(self):
        # An APK patched for another server (or another version) in base/: the import would skip it
        # too, so the message names it instead of only sending the owner back to the import. The text
        # also shows on the admin pages: the command is written as typed, without Markdown quotes.
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "changed-client.apk"), "wb").close()
            other = {"kind": "not the game", "version": None, "hosts": [], "known": False}
            with mock.patch.object(patch_apk, "inspect", return_value=other):
                with self.assertRaises(SystemExit) as e:
                    patch_apk.find_base(d)
            self.assertIn("changed-client.apk", str(e.exception))
            self.assertIn("./opendmtq import", str(e.exception))
            self.assertNotIn("`", str(e.exception))


class ReplaceTest(unittest.TestCase):
    """A build for the same address on the same day has the same file name as the app the portal
    offers: it must take that file's place whole, never rewrite it."""

    def test_a_download_in_progress_keeps_the_old_app(self):
        with Workshop() as w:
            w.signed = b"first build"
            name = w.build()
            # A phone halfway through the download holds the file open.
            with open(w.path("out/" + name), "rb") as download:
                w.signed = b"second build, another size"
                self.assertEqual(w.build(), name)
                self.assertEqual(download.read(), b"first build")
            with open(w.path("out/" + name), "rb") as f:
                self.assertEqual(f.read(), b"second build, another size")
            self.assertEqual(w.manifest()["size"], len(b"second build, another size"))

    def test_a_copy_that_fails_half_way_keeps_the_offered_app(self):
        with Workshop() as w:
            w.signed = b"first build"
            name = w.build()
            out = w.path("out")
            real = shutil.copyfile

            def full_disk(src, dst, *args, **kwargs):
                # Into data/apk/out the copy stops after two bytes, as on a full disk.
                if os.path.dirname(os.path.abspath(dst)) == out:
                    with open(dst, "wb") as f:
                        f.write(b"se")
                    raise OSError(errno.ENOSPC, "No space left on device")
                return real(src, dst, *args, **kwargs)

            w.signed = b"second build"
            with mock.patch("shutil.copyfile", full_disk), self.assertRaises(OSError):
                w.build()
            with open(w.path("out/" + name), "rb") as f:
                self.assertEqual(f.read(), b"first build")
            self.assertEqual(w.manifest()["size"], len(b"first build"))
            # Nothing half-copied is left next to it.
            self.assertEqual([f for f in os.listdir(out) if f.endswith(".part")], [])

    def test_a_stop_as_the_new_app_takes_the_old_ones_place_leaves_it_described(self):
        # docker stop's SIGTERM, or Ctrl-C, right after a same-day rebuild's app took the old file's place: latest.json went
        # on describing the old app (its size and hash) until the builder ran again, and a PC client without the app found
        # the new one damaged against it. The stop now waits for the manifests and ends the run after them.
        for signum, stop in ((signal.SIGTERM, SystemExit), (signal.SIGINT, KeyboardInterrupt)):
            with self.subTest(signal=signum.name), Workshop() as w, \
                    mock.patch.object(builder.runtime, "add_or_note"), contextlib.redirect_stdout(io.StringIO()):
                # The builder's first app, then the same day's rebuild under the same name, as at every start after an
                # update.
                w.signed = b"first build"
                builder.main(["--host", HOST])
                name = w.manifest()["file"]
                real = os.replace

                def replace(src, dst, *args, **kwargs):
                    real(src, dst, *args, **kwargs)
                    # The stop, the moment the new app is in the old one's place.
                    if os.path.basename(dst) == name:
                        os.kill(os.getpid(), signum)
                w.signed = b"second build, another size"
                with mock.patch("os.replace", replace), self.assertRaises(stop):
                    builder.main(["--host", HOST, "--force"])
                with open(w.path("out/" + name), "rb") as f:
                    app = f.read()
                # The new app is there, and what latest.json and its own manifest say is that app.
                self.assertEqual(app, b"second build, another size")
                for rel in ("out/latest.json", "out/" + name + ".json"):
                    self.assertEqual((w.manifest(rel)["sha256"], w.manifest(rel)["size"]), (sha256(app), len(app)), rel)
                # The run says it was stopped, and the next one finds nothing damaged; nothing half made is left.
                self.assertEqual(w.status()["state"], "failed")
                self.assertNotIn("damaged", builder.reason_to_build(HOST, w.base) or "")
                self.assertEqual([f for f in os.listdir(w.path("out")) if f.endswith((".part", ".tmp"))], [])

    def test_a_stop_while_the_new_app_is_hashed_leaves_latest_json_true(self):
        # The second that hashing a hundred MB takes was the gap: the new app was in place by then, and a stop left
        # latest.json describing the old one under its name. The hashing comes before the swap now, and a stop then leaves
        # the old app and its manifests as they were, and nothing of the new one.
        with Workshop() as w, mock.patch.object(builder.runtime, "add_or_note"), contextlib.redirect_stdout(io.StringIO()):
            w.signed = b"first build"
            builder.main(["--host", HOST])
            before = w.manifest()
            real = patch_apk.sha256

            def hashing(path):
                # docker stop's SIGTERM while the new app is hashed, wherever it is then.
                with open(path, "rb") as f:
                    if f.read() == b"second build, another size":
                        os.kill(os.getpid(), signal.SIGTERM)
                return real(path)
            w.signed = b"second build, another size"
            with mock.patch.object(patch_apk, "sha256", hashing), self.assertRaises(SystemExit):
                builder.main(["--host", HOST, "--force"])
            m = w.manifest()
            with open(w.path("out/" + m["file"]), "rb") as f:
                app = f.read()
            # What latest.json says is the file under its name: the old app, as it was.
            self.assertEqual((m["sha256"], m["size"]), (sha256(app), len(app)))
            self.assertEqual((m, app), (before, b"first build"))
            self.assertEqual([f for f in os.listdir(w.path("out")) if f.endswith((".part", ".tmp"))], [])

    def test_a_damaged_app_is_built_again(self):
        # The size the manifest records no longer fits the file (a copy cut short before builds
        # swapped their file in whole): phones would download a broken app.
        with Workshop() as w:
            w.build()
            w.write("out/" + w.manifest()["file"], b"si")
            self.assertIn("damaged", builder.reason_to_build(HOST, w.base) or "")

    def test_builds_wait_for_each_other(self):
        # The builder, the admin pages and ./opendmtq apk may start one each.
        with Workshop() as w:
            with open(w.path("out/.build.lock"), "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                done = []
                worker = threading.Thread(target=lambda: done.append(w.build()))
                worker.start()
                worker.join(0.5)
                # Still waiting, and nothing written yet.
                self.assertTrue(worker.is_alive())
                self.assertFalse(os.path.exists(w.path("out/latest.json")))
                fcntl.flock(held, fcntl.LOCK_UN)
            worker.join(10)
            self.assertFalse(worker.is_alive())
            self.assertEqual(done, [w.manifest()["file"]])


class StatusTest(unittest.TestCase):
    """data/apk/out/build.json: what the portal, the admin pages and ./opendmtq read about the builder's
    last run."""

    def run_builder(self, w, outcome, why="no app built yet"):
        """builder.main with the patcher replaced by outcome (a function standing in for its main), and what it returns.
        why: the reason to build, None for an app that is up to date."""
        with mock.patch.object(builder.patch_apk, "main", outcome), \
                mock.patch.object(builder, "reason_to_build", return_value=why), \
                mock.patch.object(builder.runtime, "add_or_note"), \
                contextlib.redirect_stdout(io.StringIO()):
            return builder.main(["--host", HOST])

    @staticmethod
    def with_an_installer(w):
        """An installer for Windows beside the code, as a release's tools image has one (windows_client.py), and a stand-in
        for the patcher that leaves the app and latest.json as it does: (the patch for the installer's place, the
        stand-in)."""
        code = w.path("code")
        os.makedirs(code, exist_ok=True)
        # The smallest installer the builder takes: a Windows program's first bytes at a believable size, and its version.
        w.write("code/" + builder.windows_client.SETUP_NAME, b"MZ" + bytes(builder.windows_client.SMALLEST))
        w.write("code/" + builder.windows_client.VERSION_NAME, "0.8.0\n")

        def patcher(argv):
            # The app, and latest.json naming it, as the patcher leaves them.
            w.write("out/OpenDMTQ-new.apk", b"PK an app")
            w.write("out/latest.json", json.dumps({"file": "OpenDMTQ-new.apk", "host": HOST, "sha256": sha256(b"PK an app"),
                                                   "label": "TECHNIKA Q (test)", "package": "com.example.app.s1234"}))
            return "OpenDMTQ-new.apk"
        return mock.patch.object(builder.windows_client, "HERE", code), patcher

    def test_the_runtime_for_newer_phones_comes_before_the_question_whether_to_build(self):
        # A runtime that has just come is a reason to build: asked the other way round, the app would go without it until
        # the next start.
        with Workshop() as w:
            order = []
            with mock.patch.object(builder.patch_apk, "main", lambda argv: "OpenDMTQ-new.apk"), \
                    mock.patch.object(builder.runtime, "add_or_note", lambda folder: order.append(("runtime", folder))), \
                    mock.patch.object(builder, "reason_to_build", lambda host, base: order.append(("asked", host)) or "a reason"), \
                    contextlib.redirect_stdout(io.StringIO()):
                builder.main(["--host", HOST])
            self.assertEqual(order, [("runtime", builder.patch_apk.APK_DIR), ("asked", HOST)])
            self.assertEqual(w.status()["state"], "done")

    def test_with_no_app_for_the_address_it_says_building_before_the_runtime(self):
        # The runtime's download can take a minute: all that time the site said nothing was making an app.
        with Workshop() as w:
            seen = []
            with mock.patch.object(builder.patch_apk, "main", lambda argv: "OpenDMTQ-new.apk"), \
                    mock.patch.object(builder.runtime, "add_or_note", lambda folder: seen.append(dict(w.status()))), \
                    mock.patch.object(builder, "reason_to_build", return_value="no app built yet"), \
                    contextlib.redirect_stdout(io.StringIO()):
                builder.main(["--host", HOST])
            self.assertEqual([(s["state"], s["host"]) for s in seen], [("building", HOST)])
            self.assertEqual(w.status()["state"], "done")

    def test_with_an_app_for_the_address_it_says_nothing_until_it_knows(self):
        # An app up to date: no "building" at every start, which the site would show for nothing.
        with Workshop() as w:
            w.write("out/OpenDMTQ-old.apk", b"PK an app")
            w.write("out/latest.json", json.dumps({"file": "OpenDMTQ-old.apk", "host": HOST}))
            seen = []
            with mock.patch.object(builder.runtime, "add_or_note", lambda folder: seen.append(os.path.exists(w.path("out/build.json")))), \
                    mock.patch.object(builder, "reason_to_build", return_value=None), \
                    contextlib.redirect_stdout(io.StringIO()):
                builder.main(["--host", HOST])
            self.assertEqual(seen, [False])
            self.assertEqual(w.status()["state"], "done")

    def test_a_runtime_that_cannot_be_had_stops_no_build(self):
        # The whole way through runtime.py, with nothing at hand and the release out of reach, as on a closed network.
        with Workshop() as w:
            with mock.patch.object(builder.patch_apk, "main", lambda argv: "OpenDMTQ-new.apk"), \
                    mock.patch.object(builder, "reason_to_build", return_value="no app built yet"), \
                    mock.patch.object(builder.runtime, "HERE", "/nowhere"), \
                    mock.patch.object(builder.runtime.urllib.request, "urlopen", side_effect=OSError("no way out")), \
                    contextlib.redirect_stdout(io.StringIO()):
                builder.main(["--host", HOST])
            self.assertEqual((w.status()["state"], w.status()["file"]), ("done", "OpenDMTQ-new.apk"))
            with open(os.path.join(builder.patch_apk.APK_DIR, "runtime-error.txt"), encoding="utf-8") as f:
                self.assertIn("no way out", f.read())

    def test_a_new_app_is_recorded_with_its_file(self):
        with Workshop() as w:
            self.run_builder(w, lambda argv: "OpenDMTQ-new.apk")
            self.assertEqual((w.status()["state"], w.status()["file"]), ("done", "OpenDMTQ-new.apk"))

    def test_a_failing_installer_for_windows_leaves_the_app_done(self):
        # The installer for Windows comes after the app, and whatever goes wrong with it (a full disk, a damaged file,
        # anything at all) leaves phones their app: build.json says done, as it said before the step, for a new app and
        # one up to date.
        for err in (OSError(errno.ENOSPC, "No space left on device"), ValueError("anything"), RuntimeError("anything else")):
            for why in ("no app built yet", None):
                with self.subTest(err=err, why=why), Workshop() as w, \
                        mock.patch.object(builder.windows_client, "keep", side_effect=err):
                    # The run ends as a run that worked: the app is what it is for.
                    self.assertEqual(self.run_builder(w, lambda argv: "OpenDMTQ-new.apk", why), 0)
                    self.assertEqual(w.status()["state"], "done")
                    # "file" only for a new app: the command line tells built from up to date by it.
                    self.assertEqual(w.status().get("file"), "OpenDMTQ-new.apk" if why else None)

    def test_the_app_is_done_before_the_installer_for_windows_is_put_beside_it(self):
        # Phones can have the app while the installer is copied: build.json says so first, on both paths.
        for why in ("no app built yet", None):
            with self.subTest(why=why), Workshop() as w:
                # What build.json said when the step began.
                seen = []
                with mock.patch.object(builder.windows_client, "keep", lambda out, retry=False: seen.append(w.status()["state"])):
                    self.run_builder(w, lambda argv: "OpenDMTQ-new.apk", why)
                self.assertEqual(seen, ["done"])

    def test_a_build_asked_for_by_hand_downloads_the_installer_again(self):
        # DEP-364: --force (the App page's Build, ./opendmtq apk) hands the installer's step its retry, which a download
        # that failed within the day does not hold off; the builder's own runs (a start) wait the day as before.
        for argv, retry in ((["--host", HOST, "--force"], True), (["--host", HOST], False)):
            with self.subTest(argv=argv), Workshop() as w:
                seen = []
                with mock.patch.object(builder.windows_client, "keep", lambda out, retry=False: seen.append(retry)), \
                        mock.patch.object(builder.patch_apk, "main", lambda a: "OpenDMTQ-new.apk"), \
                        mock.patch.object(builder, "reason_to_build", return_value="no app built yet"), \
                        mock.patch.object(builder.runtime, "add_or_note"), contextlib.redirect_stdout(io.StringIO()):
                    builder.main(argv)
                self.assertEqual(seen, [retry])

    def test_docker_stop_while_the_installer_is_copied_leaves_the_app_done(self):
        # docker stop waits ten seconds, then kills: the step ends at once under the builder's handler, with its file half
        # copied removed, and the app stays done. The next run puts the installer there.
        with Workshop() as w:
            here, patcher = self.with_an_installer(w)

            def stopped(*args, **kwargs):
                # SIGTERM as docker stop sends it, while the installer is copied.
                handler = signal.getsignal(signal.SIGTERM)
                self.assertTrue(callable(handler), "no SIGTERM handler while the installer for Windows is copied")
                handler(signal.SIGTERM, None)
            with here, mock.patch.object(builder.windows_client.shutil, "copyfile", stopped):
                self.assertEqual(self.run_builder(w, patcher), 0)
            self.assertEqual((w.status()["state"], w.status()["file"]), ("done", "OpenDMTQ-new.apk"))
            # Nothing half made, and no windows.json for an installer that is not there.
            self.assertEqual(sorted(os.listdir(w.path("out"))), ["OpenDMTQ-new.apk", "build.json", "latest.json"])
            # The next run, with the app up to date, puts the installer beside it.
            with here:
                self.run_builder(w, patcher, None)
            self.assertIn(builder.windows_client.SETUP_NAME, os.listdir(w.path("out")))
            self.assertEqual(builder.windows_client.current(w.path("out"))["version"], "0.8.0")

    def test_ctrl_c_is_recorded(self):
        # Without it build.json said "building" until the portal gave up on it fifteen minutes later.
        def interrupted(argv):
            raise KeyboardInterrupt
        with Workshop() as w:
            with self.assertRaises(KeyboardInterrupt):
                self.run_builder(w, interrupted)
            self.assertEqual(w.status()["state"], "failed")
            self.assertIn("interrupted", w.status()["error"])

    def test_docker_stop_is_recorded(self):
        # docker stop sends SIGTERM, which Python as a container's first process would ignore.
        def stopped(argv):
            handler = signal.getsignal(signal.SIGTERM)
            self.assertTrue(callable(handler), "no SIGTERM handler while building")
            handler(signal.SIGTERM, None)
        with Workshop() as w:
            with self.assertRaises(SystemExit):
                self.run_builder(w, stopped)
            self.assertEqual(w.status()["state"], "failed")
            self.assertIn("stopped", w.status()["error"])

    def test_a_failed_program_is_recorded_without_its_command_line(self):
        # keytool's command line carried the signing key's password; build.json is readable by every
        # user on the server PC and its error is shown on the admin pages.
        def keytool_failed(argv):
            raise subprocess.CalledProcessError(1, ["keytool", "-genkeypair", "-storepass", "S3cret", "-keypass", "S3cret"])
        with Workshop() as w:
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_builder(w, keytool_failed)
            self.assertEqual(w.status()["state"], "failed")
            self.assertNotIn("S3cret", json.dumps(w.status()))
            self.assertIn("keytool", w.status()["error"])

    def test_the_patchers_advice_is_written_whole(self):
        # The patcher's own words say what to do: written to build.json whole, however long (CLI-244; before, they were
        # cut at 300 characters, and a lost key's advice ended "delete the .json files in data/apk/out t"). Anything else
        # an error carries (a tool's long output in an exception) stays one line of 300 characters.
        with Workshop() as w:
            w.write("out/OpenDMTQ-old.apk", b"app")
            w.write("out/latest.json", json.dumps({"file": "OpenDMTQ-old.apk", "host": HOST,
                                                   "key_sha256": sha256(b"lost key")}))
            with self.assertRaises(SystemExit) as e:
                self.run_builder(w, patch_apk.main)
            self.assertEqual(w.status()["state"], "failed")
            self.assertGreater(len(str(e.exception.code)), 300)
            self.assertEqual(w.status()["error"], " ".join(str(e.exception.code).split()))
            self.assertTrue(w.status()["error"].endswith("can remove the old one afterwards."), w.status()["error"])
        long = "x" * 900
        self.assertEqual(builder.short_reason(SystemExit(long)), long)
        self.assertEqual(builder.short_reason(ValueError(long)), "x" * 300)

    def test_a_jar_is_named_by_its_file(self):
        err = subprocess.CalledProcessError(1, ["java", "-jar", "/opt/apktool.jar", "b", "-o", "x.apk"])
        self.assertEqual(builder.short_reason(err), "apktool.jar failed (exit status 1)")


class SmaliTest(unittest.TestCase):
    """The SDK edits on a made-up tree where each original text appears as often as expected: every
    test above replaces patch_smali, so this is where its counting and the table are exercised."""

    def tree(self, d):
        files = {}
        for rel, old, _new, expected in patch_apk.smali_edits(HOST):
            files.setdefault(rel, []).append(old * expected)
        for rel, parts in files.items():
            path = os.path.join(d, "smali", rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n# --\n".join(parts))

    def test_every_edit_applies(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "log"):
            self.tree(d)
            patch_apk.patch_smali(d, HOST)
            for rel, old, new, expected in patch_apk.smali_edits(HOST):
                with open(os.path.join(d, "smali", rel), encoding="utf-8") as f:
                    text = f.read()
                if new:
                    self.assertIn(new, text, rel)

    def test_a_different_client_is_refused_with_what_the_edit_does(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "log"):
            self.tree(d)
            # The clipboard's edits' file (client_marks), written as a client without those methods has it.
            rel = next(edit[2] for edit in client_marks.SDK_EDITS if edit[0] == "the clipboard read as empty")
            with open(os.path.join(d, "smali", rel), "w", encoding="utf-8") as f:
                f.write("a client without the clipboard methods\n")
            with self.assertRaises(SystemExit) as e:
                patch_apk.patch_smali(d, HOST)
            # Said by what the edit does: the file is named after the SDK's code, which no message names.
            self.assertIn("the clipboard read as empty", str(e.exception))
            self.assertNotIn(rel.rsplit("/", 1)[-1], str(e.exception))



class PackageTest(unittest.TestCase):
    """Each server's app has a package of its own, fixed by its signing key."""

    def test_follows_the_key(self):
        self.assertEqual(patch_apk.package_id("abcdef0123456789"), patch_apk.BASE_PACKAGE + ".sabcdef0123")
        self.assertNotEqual(patch_apk.package_id("aa" * 16), patch_apk.package_id("bb" * 16))


class LabelTest(unittest.TestCase):
    """The name in the app's title."""

    def label(self, host, name=""):
        with mock.patch.dict(os.environ, {"SERVER_NAME": name}):
            return patch_apk.app_label(host)

    def test_from_the_address(self):
        self.assertEqual(self.label("jg.example.com:8790"), "TECHNIKA Q (jg.example.com:8790)")
        self.assertEqual(self.label("192.168.0.10"), "TECHNIKA Q (192.168.0.10)")
        self.assertEqual(self.label("192.168.0.10:8000"), "TECHNIKA Q (192.168.0.10:8000)")

    def test_a_set_name_wins(self):
        self.assertEqual(self.label("jg.example.com", "우리 서버"), "TECHNIKA Q (우리 서버)")

    def test_a_bad_name_stops_the_build(self):
        with self.assertRaises(SystemExit):
            self.label("a.b", "x" * 81)
        with self.assertRaises(SystemExit):
            self.label("a.b", "a\nb")


class CodeEditTest(unittest.TestCase):
    """The game code's edits: what they write, and that a client with other bytes keeps its code."""

    def test_branches_are_encoded_as_the_processor_reads_them(self):
        # The one the first version of this edit wrote by hand: b 0xEF42D0 from 0xEF40F0.
        self.assertEqual(patch_apk.arm_branch(0xEF40F0, 0xEF42D0).hex(), "760000ea")
        # Backwards, and with link.
        self.assertEqual(patch_apk.arm_branch(0xD2F4B4, 0x9D735C).hex(), "a89ff2ea")
        self.assertEqual(patch_apk.arm_branch(0xCF9254, 0xCFD45C, link=True).hex(), "801000eb")

    def test_an_edit_writes_as_many_bytes_as_it_checks(self):
        for what, versions in patch_apk.IL2CPP_EDITS:
            for version, parts in versions.items():
                for _, old, new in parts:
                    self.assertEqual(len(old), len(new), f"{what} ({version})")

    def test_every_edit_is_made_for_both_versions(self):
        for what, versions in patch_apk.IL2CPP_EDITS:
            self.assertEqual(sorted(versions), ["1.3.4", "1.3.5"], what)

    def test_the_servers_locks_quests_and_mails_are_one_edit(self):
        # Pieces of added code, and single instructions of the game's own code that become a branch to one of them. The pieces
        # call one another, so a client has all of it or none.
        (name, versions), = patch_apk.goal_edits.GOAL_EDITS
        self.assertIn(name, dict(patch_apk.IL2CPP_EDITS))
        counts = set()
        for version, parts in versions.items():
            pieces = {offset for offset, old, _ in parts if len(old) > 4}
            hooks = [(offset, new) for offset, old, new in parts if len(old) == 4]
            # Each piece is gone to from somewhere, from the game's code or from another piece; but for two, which the game calls back by
            # their addresses: the popup's button that buys a song, and the purchase's end.
            gone_to = set()
            for offset, _, new in parts:
                for at in range(0, len(new), 4):
                    word = int.from_bytes(new[at:at + 4], "little")
                    if word >> 25 & 7 == 5:
                        # A branch: 24 bits of words, signed, from two instructions on.
                        gone_to.add(offset + at + 8 + 4 * ((word & 0xFFFFFF) - ((word & 0x800000) << 1)))
            self.assertEqual(len(pieces - gone_to), 2, version)
            for offset, new in hooks:
                word = int.from_bytes(new, "little")
                self.assertEqual(word >> 25 & 7, 5, f"{version} {offset:#x} is a branch")
                self.assertIn(offset + 8 + 4 * ((word & 0xFFFFFF) - ((word & 0x800000) << 1)), pieces, f"{version} {offset:#x}")
            # None lies over another.
            spans = sorted((offset, offset + len(new)) for offset, _, new in parts)
            self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), version)
            counts.add((len(pieces), len(hooks)))
        # The same pieces and places in both versions.
        self.assertEqual(len(counts), 1)

    def test_only_an_app_with_that_edit_says_that_it_shows_the_words(self):
        # A client the edit does not fit asks the server as an app of before: it gets no quests and no mails it cannot show.
        for code, mark in (({patch_apk.goal_edits.GOALS, "another edit"}, patch_apk.APP_MARK), ({"another edit"}, "")):
            with Workshop() as w, mock.patch.object(patch_apk, "patch_il2cpp", return_value=code), mock.patch.object(patch_apk, "patch_metadata") as metadata:
                w.build()
            self.assertEqual(metadata.call_args.args[1:], (HOST, mark))
        for mark in (patch_apk.APP_MARK, ""):
            self.assertIn(f"http://{HOST}/DMQ/rpc{mark}", patch_apk.metadata_edits(HOST, mark).values())

    def test_the_menu_rate_code_is_the_one_written_by_hand_for_1_3_4(self):
        # Its branch back and its literal (the distance to the class's slot in the GOT), as the first version had them.
        code = patch_apk._menu_rate(0x9D736C, 0x9AFE64, 0x1452058)
        self.assertEqual(code[-8:].hex(), "af62ffeadcaca700")
        self.assertEqual(len(code), 60)

    def test_a_client_with_other_bytes_keeps_that_edit_whole(self):
        edits = [("both parts", {"1": [(0, b"AAAA", b"BBBB"), (8, b"CCCC", b"DDDD")]}), ("one part", {"1": [(12, b"EEEE", b"FFFF")]})]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "IL2CPP_EDITS", edits), mock.patch.object(patch_apk, "log"):
            path = os.path.join(d, "lib.so")
            # The first edit's second part does not match: neither part is written.
            with open(path, "wb") as f:
                f.write(b"AAAAxxxxZZZZEEEE")
            self.assertEqual(patch_apk.patch_il2cpp(path), {"one part"})
            with open(path, "rb") as f:
                self.assertEqual(f.read(), b"AAAAxxxxZZZZFFFF")

    def test_each_client_takes_the_version_whose_bytes_it_has(self):
        # The same edit at another place in each version; a client has the bytes of one of them.
        edits = [("the edit", {"old": [(0, b"AAAA", b"BBBB")], "new": [(8, b"CCCC", b"DDDD")]})]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "IL2CPP_EDITS", edits), \
                mock.patch.object(patch_apk, "log") as log:
            for code, after, version in ((b"AAAAxxxxCCCC", b"BBBBxxxxCCCC", "old"), (b"xxxxyyyyCCCC", b"xxxxyyyyDDDD", "new")):
                path = os.path.join(d, "lib.so")
                with open(path, "wb") as f:
                    f.write(code)
                self.assertEqual(patch_apk.code_versions(code), {"the edit": version})
                patch_apk.patch_il2cpp(path)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), after, version)
                self.assertIn(f"the edit ({version})", log.call_args_list[-1].args[0])

    def test_the_music_list_keeps_its_page_after_a_download(self):
        # 1.3.4's method that brings the music list up to date ends by turning the list to its first page, wherever the
        # song it looked for is: the edit hands the method that turns the list's page that song's page, and List.get_Item
        # the page it set, and changes nothing else there. Each word decoded as the processor reads it, so that a wrong
        # register or offset shows.
        versions = dict(patch_apk.IL2CPP_EDITS)["the music list stays at its page after a download"]
        (_, old, new), = versions["1.3.4"]
        before, after = arm_words(old), arm_words(new)
        # Four instructions change; the method's calls, branches and returns stay as they were.
        self.assertEqual([i for i, (a, b) in enumerate(zip(before, after)) if a != b], [0, 4, 10, 12])
        # The groups from the frame into r4 (sp + 4) become the method's closure (sp + 0x10).
        self.assertEqual(ldr_fields(before[0]), (4, SP, 0x4))
        self.assertEqual(ldr_fields(after[0]), (4, SP, 0x10))
        # The first page (mov r1, #0) becomes the closure's page of the song it found.
        self.assertEqual(before[4], MOV_R1_0)
        self.assertEqual(ldr_fields(after[4]), (1, 4, 0x8))
        # The first group (mov r1, #0) becomes the page's current group, at 0x2c of the page the method runs on (sl).
        self.assertEqual(before[10], MOV_R1_0)
        self.assertEqual(ldr_fields(after[10]), (1, SL, 0x2C))
        # The groups from r4 (mov r0, r4) become the groups from the frame, where r4 had them from.
        self.assertEqual(before[12], 0xE1A00004)
        self.assertEqual(ldr_fields(after[12]), (0, SP, 0x4))
        # 1.3.5 keeps the page in its own code: its parts only read that code and write it back as it is.
        self.assertTrue(versions["1.3.5"])
        for _, read, written in versions["1.3.5"]:
            self.assertEqual(read, written)

    def test_what_game_over_sells_is_put_on(self):
        # One word of each version changes: the comparison of the state the purchase window closed in (cmp r5, #state), from
        # "succeeded" (5), which that window never closes in, to "complete" (9). The branch that leaves the item off follows it.
        for version, parts in dict(patch_apk.IL2CPP_EDITS)["what GAME OVER sells is put on"].items():
            (_, old, new), = parts
            before, after = arm_words(old), arm_words(new)
            self.assertEqual([i for i, w in enumerate(before) if after[i] != w], [1], version)
            self.assertEqual((before[1], after[1], after[2] >> 24), (0xE3550005, 0xE3550009, 0x1A), version)

    def test_the_game_sends_no_report_when_it_ends_by_an_error(self):
        # One word of each version changes: what becomes of a report (mov r3, #n), from "send it" (1) to "keep it as a file" (2), as
        # the fourth argument of the call that follows.
        for version, parts in dict(patch_apk.IL2CPP_EDITS)["the game sends no report when it ends by an error"].items():
            (_, old, new), = parts
            before, after = arm_words(old), arm_words(new)
            self.assertEqual([i for i, w in enumerate(before) if after[i] != w], [1], version)
            self.assertEqual((before[1], after[1], after[-1] >> 24), (0xE3A03001, 0xE3A03002, 0xEB), version)

    def test_what_told_others_of_the_player_returns_before_it_says_a_word(self):
        # Each method's own first words, run: back to its caller at once, with nothing called and the registers as they were.
        edits = dict(patch_apk.IL2CPP_EDITS)
        for what, places in (("nobody is told of a start, a sign-in or a purchase", 6), ("nobody is told of a screen, a song or an error", 6),
                             ("no advertising is started or fetched", 3), ("the second reporter keeps and sends nothing", 1)):
            for version, parts in edits[what].items():
                for at, old, new in parts[:places]:
                    # It is a method's start: it saved registers with where to return to, then set its frame.
                    saved, frame = arm_words(old)
                    self.assertEqual((saved & 0xFFFF4000, frame & 0xFFFFFF00), (0xE92D4000, 0xE28DB000), f"{what} ({version})")
                    run = ArmRun(new, at, {}, r0=1, r1=2, r2=3, r3=4)
                    self.assertEqual((run.left, run.calls, run.stack, run.r[:4]), (ArmRun.RETURN, [], [], [1, 2, 3, 4]), f"{what} ({version})")
                    self.assertEqual(arm_words(new)[1], frame)
                # Only the advertising's and the second reporter's edits have more.
                self.assertEqual(len(parts) - places, {3: 1, 1: 2}.get(places, 0), f"{what} ({version})")

    def test_the_page_that_shows_an_advertisement_shows_the_games_own_video(self):
        # The page calls one of two methods, next to each other and alike (0xb4 bytes each): the first asks the network and waits for
        # its answer, the second plays the video that is in the game.
        for version, parts in dict(patch_apk.IL2CPP_EDITS)["no advertising is started or fetched"].items():
            at, old, new = parts[-1]
            asked, plays = ArmRun(old, at, {}).calls[0], ArmRun(new, at, {}).calls[0]
            self.assertEqual(plays - asked, 0xB4, version)

    def test_the_second_reporter_looks_for_no_files_and_starts_nothing(self):
        for version, parts in dict(patch_apk.IL2CPP_EDITS)["the second reporter keeps and sends nothing"].items():
            _, (_, looked, looks), (_, called, calls) = parts
            # Past the files whatever its setting says: a branch if equal (0x0a) becomes one for always (0xea), to the same place.
            self.assertEqual([hex(w) for w in arm_words(looks)], ["0xe5d40021", "0xe3500000", hex(arm_words(looked)[2] | 0xE0000000)], version)
            self.assertEqual(arm_words(looked)[2] >> 24, 0x0A, version)
            # Its other half's start, a call with three things given, becomes nothing (mov r0, r0); the words around it stay.
            self.assertEqual((arm_words(called)[1] >> 24, arm_words(calls)[1]), (0xEB, 0xE1A00000), version)
            self.assertEqual((arm_words(called)[0], arm_words(called)[2]), (arm_words(calls)[0], arm_words(calls)[2]), version)

    def test_the_pause_button_waits_until_the_song_runs(self):
        # The button's method in both versions, run word by word: the scene (r0), what is loaded for it, the part that plays, its state.
        SCENE, SONG, LOADED, PLAYER = 0x4000, 0x5000, 0x6000, 0x7000
        for version, parts in dict(patch_apk.IL2CPP_EDITS)["the pause button waits until the song runs"].items():
            (at, _, new), = parts
            memory = {SCENE + 0x3C: SONG, SONG + 0x34: LOADED, LOADED + 0x10: PLAYER}
            # 0 plays, 1 is paused: on to the pause page, whose method starts right after this one, with the song's scene. 2 is stopped,
            # 3 is not open yet, as behind the loading screen: back to the game (RETURN), and nothing called.
            for state, left in ((0, at + len(new)), (1, at + len(new)), (2, ArmRun.RETURN), (3, ArmRun.RETURN)):
                run = ArmRun(new, at, memory | {PLAYER + 0x88: state}, r0=SCENE)
                self.assertEqual((run.left, run.calls), (left, []), f"{version}, state {state}")
                if left != ArmRun.RETURN:
                    self.assertEqual(run.r[0], SONG, version)
            # An object that is not there yet counts as a song that does not run.
            for missing in memory:
                run = ArmRun(new, at, memory | {missing: 0, PLAYER + 0x88: 0}, r0=SCENE)
                self.assertEqual((run.left, run.calls), (ArmRun.RETURN, []), version)

    def test_a_message_closes_the_waiting_spinner_before_it_takes_the_taps(self):
        # The message's opening calls the added code in place of the lock's lift; run word by word, that closes the spinner, then
        # goes on to the lift with the arguments the opening gave it, and to nothing else.
        for version, parts in dict(patch_apk.IL2CPP_EDITS)["a message's buttons can be tapped while the game waits for an answer"].items():
            (at, lift, call), (room, _, new) = parts
            opening = ArmRun(call, at, {})
            self.assertEqual(opening.calls, [room], version)
            run = ArmRun(new, room, {}, r0=0, r1=1, r2=0, r11=0x1234)
            close, = run.calls
            self.assertEqual(run.left, ArmRun(lift, at, {}).calls[0], version)
            self.assertNotEqual(run.left, close)
            # Static: no object (r0), "on" (r1), no description of the method (r2); the caller's frame and its own way back as they were.
            self.assertEqual((run.r[:3], run.r[11], run.r[14]), ([0, 1, 0], 0x1234, ArmRun.RETURN), version)

    def test_a_partners_gauge_and_recovery_reach_the_song(self):
        # The song's start in both versions, run word by word with the game's own methods answered: what it leaves in the
        # coroutine for the gauge (longer by 0x20, faster by 0x24) and for the add-on's look-up, which goes on after it.
        for version, parts in dict(patch_apk.IL2CPP_EDITS)["a partner's life gauge and recovery count in a song"].items():
            (at, old, new), = parts
            self.assertEqual(len(old), len(new), version)
            for kind, figure, longer, faster in ((3, 10.0, 10.0, 0.0), (2, 25.0, 0.0, 0.25), (0, 15.0, 0.0, 0.0), (1, 3.0, 0.0, 0.0)):
                # A worn partner that does this much of that: its kind and its figure as the item table has them.
                song = PartnerSong(new, at, worn=30007, items={30007: (kind, figure), 40001: (8, 1.0)})
                self.assertAlmostEqual(song.float(song.SONG + 0x20), longer, 5, f"{version}, kind {kind}")
                self.assertAlmostEqual(song.float(song.SONG + 0x24), faster, 5, f"{version}, kind {kind}")
                # The add-on's kind is none again, the items are in r6, and the add-on's look-up comes next.
                self.assertEqual((song.word(song.SONG + 0x28), song.r[6]), (0xFFFFFFFF, song.ITEMS), version)
                addon = song.left
                self.assertGreaterEqual(addon, at + len(new), version)
            # Nothing worn, and an item the table does not have: nothing for the gauge, and on to the add-on.
            for worn in (0, 39101):
                song = PartnerSong(new, at, worn=worn, items={40001: (8, 1.0)})
                self.assertEqual((song.float(song.SONG + 0x20), song.float(song.SONG + 0x24), song.left), (0.0, 0.0, addon), version)
            # An item with nothing it does: the same.
            song = PartnerSong(new, at, worn=30007, items={30007: None})
            self.assertEqual((song.float(song.SONG + 0x20), song.float(song.SONG + 0x24), song.left), (0.0, 0.0, addon), version)
            # No item table at all: past the add-on's look-up too, as the game does.
            song = PartnerSong(new, at, worn=30007, items=None)
            self.assertGreater(song.left, addon, version)


class ArmRun:
    """ARM words run one by one, on registers and a memory of words: loads, comparisons and moves of small numbers, branches and
    calls (noted in `calls`), saving and restoring registers. `left` is the address it goes on at outside its own words."""

    RETURN = 0xFFFFFFF0

    def __init__(self, code, at, memory, **registers):
        self.memory, self.calls, self.stack = memory, [], []
        self.r = [registers.get(f"r{n}", 0) for n in range(14)] + [self.RETURN, 0]
        self.equal = self.carry = False
        words, pc = arm_words(code), at
        while at <= pc < at + len(code):
            pc = self.step(words[(pc - at) // 4], pc)
        self.left = pc

    def step(self, w, pc):
        """One instruction: the next one's address."""
        # Its condition: equal, not equal, lower (the last comparison borrowed), always.
        if not {0: self.equal, 1: not self.equal, 3: not self.carry, 14: True}[w >> 28]:
            return pc + 4
        body, rd, rn, imm = w & 0x0FFFFFFF, w >> 12 & 15, w >> 16 & 15, w & 0xFFF
        if body >> 24 in (10, 11):
            to = pc + 8 + ((w & 0xFFFFFF) - ((w & 0x800000) << 1)) * 4
            if body >> 24 == 10:
                return to
            # A call leaves nothing in the registers a call may change.
            self.calls.append(to)
            self.r[:4], self.r[12], self.r[14] = [0xBAD] * 4, 0xBAD, pc + 4
        elif body == 0x012FFF1E:
            return self.r[14]
        elif body >> 20 == 0x59:
            self.r[rd] = self.memory[self.r[rn] + imm]
        elif body >> 20 == 0x35:
            self.equal, self.carry = self.r[rn] == imm, self.r[rn] >= imm
        elif body >> 20 == 0x3A:
            self.r[rd] = imm
        elif body >> 16 == 0x92D:
            self.stack.append([self.r[n] for n in range(16) if w >> n & 1])
        elif body >> 16 == 0x8BD:
            for n, value in zip([n for n in range(16) if w >> n & 1], self.stack.pop()):
                self.r[n] = value
        else:
            raise AssertionError(f"an instruction this does not know: {w:08x}")
        return pc + 4


class PartnerSong:
    """The ARM words of the partner's edit run one by one: the few instructions it uses, on registers and a memory of words,
    its calls answered here in the order it makes them. `left` is the address it goes on at, outside its own words."""

    # Made-up addresses: the coroutine (sb), the item table, its items, the player, their items, an item and what it does.
    SONG, TABLE, ITEMS, MY, WORN, ITEM, BUFF = (0x10000 * n for n in range(0x4001, 0x4008))

    def __init__(self, code, at, worn, items):
        self.items, self.worn = items, worn
        # The coroutine starts with no figure for the gauge and no add-on; the table holds its items at 8.
        self.mem = {self.SONG + 0x20: 0, self.SONG + 0x24: 0, self.SONG + 0x28: 0xFFFFFFFF, self.TABLE + 8: self.ITEMS}
        self.r, self.s, self.equal = [0] * 16, {}, False
        self.r[9] = self.SONG
        self.calls = [self.table, self.my, self.own, self.partner, self.has, self.item]
        words, pc = arm_words(code), at
        while at <= pc < at + len(code):
            pc = self.step(words[(pc - at) // 4], pc)
        self.left = pc

    # The game's methods, in the order the edit calls them; each gets what the game's has and leaves its answer in r0.
    def table(self):
        return self.TABLE if self.items is not None else 0

    def my(self):
        return self.MY

    def own(self):
        return self.WORN if self.r[0] == self.MY else 0

    def partner(self):
        return self.worn if self.r[0] == self.WORN else 0

    def has(self):
        # The dictionary and the number, as Dictionary<int, ItemInfo>.ContainsKey takes them, with its description.
        assert self.r[0] == self.ITEMS and self.r[2], "ContainsKey on something else"
        return int(self.r[1] in self.items)

    def item(self):
        assert self.r[0] == self.ITEMS and self.r[1] in self.items and self.r[2], "get_Item of something else"
        does = self.items[self.r[1]]
        self.mem[self.ITEM + 0x2C] = self.BUFF if does else 0
        if does:
            self.mem[self.BUFF + 8], self.mem[self.BUFF + 0x10] = does[0], struct.unpack("<I", struct.pack("<f", does[1]))[0]
        return self.ITEM

    def word(self, address):
        return self.mem[address]

    def float(self, address):
        return struct.unpack("<f", struct.pack("<I", self.mem[address]))[0]

    def step(self, w, pc):
        """One instruction: the next one's address."""
        # Its condition: always, equal or not equal, the three the edit uses.
        if not {14: True, 0: self.equal, 1: not self.equal}[w >> 28]:
            return pc + 4
        rd, rn, imm = w >> 12 & 15, w >> 16 & 15, w & 0xFFF
        if w >> 24 & 15 in (10, 11):
            to = pc + 8 + ((w & 0xFFFFFF) - ((w & 0x800000) << 1)) * 4
            if w >> 24 & 15 == 10:
                return to
            # A call: its answer, and the registers a call may change changed, so that nothing is kept in them.
            answer = self.calls.pop(0)()
            self.r[:4], self.s = [answer, 0xBAD, 0xBAD, 0xBAD], {}
        elif w & 0x0FF00000 == 0x03A00000:
            self.r[rd] = imm
        elif w & 0x0FF00000 == 0x03E00000:
            self.r[rd] = ~imm & 0xFFFFFFFF
        elif w & 0x0FF00FF0 == 0x01A00000:
            self.r[rd] = self.r[w & 15]
        elif w & 0x0FF0F000 == 0x03500000:
            self.equal = self.r[rn] == imm
        elif w & 0x0FB00000 == 0x03000000:
            half = rn << 12 | imm
            self.r[rd] = self.r[rd] & 0xFFFF | half << 16 if w & 0x00400000 else half
        elif w & 0x0FF00000 == 0x05900000:
            # The GOT and what it points at are no words of this memory: any address there answers a description.
            self.r[rd] = self.mem.get(self.r[rn] + imm, 1)
        elif w & 0x0FFF0FF0 == 0x079F0000:
            self.r[rd] = self.mem.get(pc + 8 + self.r[w & 15], 1)
        elif w & 0x0FF00000 == 0x05800000:
            self.mem[self.r[rn] + imm] = self.r[rd]
        elif w & 0x0FB00F00 == 0x0D900A00:
            self.s[rd << 1 | w >> 22 & 1] = self.float(self.r[rn] + (w & 0xFF) * 4)
        elif w & 0x0FB00F00 == 0x0D800A00:
            self.mem[self.r[rn] + (w & 0xFF) * 4] = struct.unpack("<I", struct.pack("<f", self.s[rd << 1 | w >> 22 & 1]))[0]
        elif w & 0x0FF00F7F == 0x0E000A10:
            self.s[rn << 1 | w >> 7 & 1] = struct.unpack("<f", struct.pack("<I", self.r[rd]))[0]
        elif w & 0x0FB00FD0 == 0x0E200A00:
            self.s[rd << 1 | w >> 22 & 1] = self.s[rn << 1 | w >> 7 & 1] * self.s[(w & 15) << 1 | w >> 5 & 1]
        else:
            raise AssertionError(f"an instruction the edit is not known to use: {w:08x}")
        return pc + 4


# Registers by number, as an ARM instruction names them, and mov r1, #0 as the processor reads it.
SP, SL = 13, 10
MOV_R1_0 = 0xE3A01000


def arm_words(code):
    """The ARM instructions of a piece of code, each a 32-bit word in the processor's (little-endian) order."""
    return [int.from_bytes(code[i:i + 4], "little") for i in range(0, len(code), 4)]


def ldr_fields(word):
    """(rd, rn, offset) of LDR rd, [rn, #offset] (always, an immediate offset added, no write-back), else None."""
    # The condition (always), the kind (a word loaded with an immediate offset, added, before the access, no write-back).
    if word & 0xFFF00000 != 0xE5900000:
        return None
    return (word >> 12) & 0xF, (word >> 16) & 0xF, word & 0xFFF


def settings_file(objects):
    """A Unity 5.6 asset file holding objects of other kinds than screens: [(Unity class number, its bytes)]."""
    meta = b"5.6.5f1\0" + struct.pack("<i", 13) + b"\0"
    kinds = sorted({kind for kind, _ in objects})
    meta += struct.pack("<i", len(kinds))
    for kind in kinds:
        meta += struct.pack("<i", kind) + b"\0" + struct.pack("<h", -1) + b"\0" * 16
    meta += struct.pack("<i", len(objects))
    body = b""
    for n, (kind, blob) in enumerate(objects):
        meta += b"\0" * (-(20 + len(meta)) % 4)
        meta += struct.pack("<qIIi", n + 1, len(body), len(blob), kinds.index(kind))
        body += blob + b"\0" * (-len(blob) % 8)
    data_offset = 20 + len(meta)
    data_offset += -data_offset % 16
    header = struct.pack(">IIII", len(meta), data_offset + len(body), unity_assets.FORMAT, data_offset) + b"\0" * 4
    return header + meta + b"\0" * (data_offset - 20 - len(meta)) + body


class SettingEditTest(unittest.TestCase):
    """The game's project settings: found by their object, wherever the file has it, and left alone when it differs."""

    def setUp(self):
        self.edits = {"Player.flag": (129, 16, 5, 0, 1), "Quality.level": (47, 8, 2, 1, 0)}
        patcher = mock.patch.object(patch_apk, "SETTING_EDITS", self.edits)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_each_setting_is_found_in_its_object_wherever_that_is(self):
        player, quality = bytes(16), b"\0\0\1" + bytes(5)
        seen = set()
        for objects in ([(129, player), (47, quality)], [(47, quality), (30, bytes(40)), (129, player)]):
            data = settings_file(objects)
            places = patch_apk.setting_places(data)
            self.assertEqual(sorted(places), ["Player.flag", "Quality.level"])
            # In the objects' bytes, after the file's header and tables, at the place in the object.
            body = struct.unpack_from(">I", data, 12)[0]
            place = places["Quality.level"][0]
            self.assertGreaterEqual(place, body)
            self.assertEqual(data[place - 2:place + 6], quality)
            seen.add(place)
        # The two files have it at two places.
        self.assertEqual(len(seen), 2)

    def test_an_object_of_another_size_or_byte_keeps_its_setting(self):
        data = settings_file([(129, bytes(17)), (47, b"\0\0\7" + bytes(5))])
        self.assertEqual(patch_apk.setting_places(data), {})
        self.assertEqual(patch_apk.setting_places(b"not an asset file"), {})

    def test_the_settings_land_and_the_rest_of_the_file_stays(self):
        data = settings_file([(129, bytes(16)), (47, b"\0\0\1" + bytes(5))])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "log"):
            folder = os.path.join(d, patch_apk.ASSET_DIR)
            os.makedirs(folder)
            path = os.path.join(folder, patch_apk.SETTINGS_FILE)
            with open(path, "wb") as f:
                f.write(data)
            patch_apk.patch_settings(d)
            with open(path, "rb") as f:
                after = f.read()
        changed = [i for i in range(len(data)) if data[i] != after[i]]
        self.assertEqual(len(after), len(data))
        self.assertEqual([(after[i], data[i]) for i in changed], [(1, 0), (0, 1)])


class ScreenEditTest(unittest.TestCase):
    """The game's screens: the edits land in the file, and a client without that screen keeps going."""

    def test_edits_land_and_a_missing_file_is_only_reported(self):
        data = unity_assets.build([(1, "Root", 0, True, (0, 0)), (2, "Button", 1, True, (5, 5))])
        edits = {"screen": [("hide", "Root/Button")], "not-there": [("hide", "Root/Button")], "other": [("hide", "Root/Nothing")]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "ASSET_EDITS", edits), mock.patch.object(patch_apk, "log") as log:
            folder = os.path.join(d, patch_apk.ASSET_DIR)
            os.makedirs(folder)
            for name in ("screen", "other"):
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(data)
            patch_apk.patch_assets(d)
            with open(os.path.join(folder, "screen"), "rb") as f:
                self.assertFalse(unity_assets.SerializedFile(f.read()).is_active("Root/Button"))
            # The file whose object is missing stays as it was.
            with open(os.path.join(folder, "other"), "rb") as f:
                self.assertEqual(f.read(), data)
            said = " ".join(str(c) for c in log.call_args_list)
            self.assertIn("skipped not-there", said)
            self.assertIn("skipped other", said)
            # One edit is said as one.
            self.assertIn("screen: 1 edit'", said)

    def test_every_screen_edit_is_written_correctly(self):
        for name, edits in patch_apk.ASSET_EDITS.items():
            self.assertRegex(name, r"^[0-9a-f]{32}$")
            for edit in edits:
                self.assertIn(edit[0], ("hide", "hide if there", "move", "move if there"))
                self.assertTrue(edit[1].count("/") >= 1, edit)


# A table of the game's words as the client's is written, made up: a byte order mark, a header of the key, five
# languages' words and a note, lines ending in a carriage return and a line feed and none after the last, a field
# quoted where it holds a comma. Its tips: one on where MAX Point comes from, two that send a player to quests for it
# (the second with its Japanese words already true), one of another kind; a string of another kind on quests stays.
WORDS_HEADER = "id,text_KR,text_US,text_JP,text_CN,text_TW,comment"
WORDS_ROWS = [
    'TIP_001,"맥스 포인트는 플레이로, 모아요",Max Points come from play.,プレイでMAX Point,玩游戏获得MAX Point,玩遊戲獲得MAX Point,tip',
    "TIP_002,MAX Point? 퀘스트로도 얻어요,MAX Point? Earn it from quests too.,クエストでMAX Point,完成任务获得MAX Point,完成任務獲得MAX Point,tip",
    "TIP_003,MAX Point? 퀘스트로도 얻어요,MAX Point? Earn it from quests too.,曲をクリアでMAX Point,完成任务获得MAX Point,完成任務獲得MAX Point,tip",
    "TIP_004,이어폰을 써 보세요,Try earphones.,イヤホン,耳机,耳機,tip",
    "QUEST_REWARD_001,퀘스트 보상 MAX Point,Quest reward: MAX Point,報酬,奖励,獎勵,quest",
    "NOTE_002,요청,A request for MAX Point,要求,请求,請求,note",
]
WORDS_TABLE = "﻿" + "\r\n".join([WORDS_HEADER] + WORDS_ROWS)


class WordsEditTest(unittest.TestCase):
    """The game's loading tips that send a player to quests for MAX Point (this server has none) take the words of a tip of
    their kind that says where MAX Point comes from, in every language; nothing else of the table changes (GAME-161)."""

    def test_the_quest_tips_take_the_words_of_the_max_point_tip(self):
        new, changed = patch_apk.quest_free_words(WORDS_TABLE[1:])
        self.assertEqual(changed, 2)
        lines, old = new.split("\r\n"), WORDS_TABLE[1:].split("\r\n")
        # The two tips: their keys and notes kept, the first tip's words in every language, quoted as it is quoted.
        self.assertEqual(lines[2], 'TIP_002,"맥스 포인트는 플레이로, 모아요",Max Points come from play.,プレイでMAX Point,玩游戏获得MAX Point,玩遊戲獲得MAX Point,tip')
        self.assertEqual(lines[3], lines[2].replace("TIP_002", "TIP_003"))
        # Every other line as it was, the line ends too, none after the last.
        self.assertEqual([line for i, line in enumerate(lines) if i not in (2, 3)], [line for i, line in enumerate(old) if i not in (2, 3)])
        self.assertFalse(new.endswith("\r\n"))
        # A quest of another kind (no tip on where MAX Point comes from among its own) and a request are no tips to change.
        self.assertIn("QUEST_REWARD_001,퀘스트 보상 MAX Point", new)
        self.assertIn("A request for MAX Point", new)

    def test_a_table_of_another_form_or_without_a_tip_to_take_stays(self):
        # No columns of words: a song list.
        self.assertEqual(patch_apk.quest_free_words("song_id,name\r\n1,quest MAX Point"), ("song_id,name\r\n1,quest MAX Point", 0))
        # No tip of the kind that says where MAX Point comes from without quests.
        alone = "\r\n".join([WORDS_HEADER, WORDS_ROWS[1], WORDS_ROWS[3]])
        self.assertEqual(patch_apk.quest_free_words(alone), (alone, 0))
        # A field that holds a line break: not read a line at a time.
        broken = WORDS_TABLE[1:].replace("Max Points come from play.", '"Max Points\r\ncome from play."')
        self.assertEqual(patch_apk.quest_free_words(broken), (broken, 0))

    def test_a_sentence_the_english_game_had_in_korean_is_in_english(self):
        # Its English cell alone changes, and the line's end stays the game's.
        row = "EQUIPPED_001,아이템을 장착 했습니다.,아이템을 장착 했습니다.,セット,完成,完成,note"
        new, changed = patch_apk.english_words("\r\n".join([WORDS_HEADER, row, WORDS_ROWS[0]]))
        self.assertEqual(changed, 1)
        self.assertEqual(new, "\r\n".join([WORDS_HEADER, row.replace(",아이템을 장착 했습니다.,セ", ",The item is equipped.,セ"), WORDS_ROWS[0]]))
        # A table that has its own English, and one without the columns, stay as they are.
        for text in (new, "song_id,name\r\n1,아이템을 장착 했습니다."):
            self.assertEqual(patch_apk.english_words(text), (text, 0))

    def test_the_mail_screen_opens_a_mail(self):
        # The screen's own words were for gifts alone; a mail here may be words alone.
        rows = [f"{patch_apk.client_marks.MAIL_ROWS[role]},하나,one,一,一,一,note" for role in ("open", "heading")]
        table = "\r\n".join([WORDS_HEADER, rows[0], *WORDS_ROWS, rows[1]])
        new, changed = patch_apk.mail_words(table)
        self.assertEqual(changed, 2)
        lines = new.split("\r\n")
        self.assertEqual(lines[1], f"{patch_apk.client_marks.MAIL_ROWS['open']},열기,OPEN,開く,打开,打開,note")
        self.assertEqual(lines[2:-1], WORDS_ROWS)
        self.assertIn(",기간이 지난 우편은 사라집니다.,A mail goes away when its days are over.,", lines[-1])
        # Once more, and a table of another kind or form: as it was.
        self.assertEqual(patch_apk.mail_words(new)[0], new)
        for other in ("song_id,name\r\n1,quest", WORDS_TABLE[1:], table.replace("one", '"o\r\nne"'), ""):
            self.assertEqual(patch_apk.mail_words(other), (other, 0))

    def test_the_build_writes_the_table_back_as_it_was_but_the_tips(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(patch_apk, "log") as log:
            folder = os.path.join(d, "assets", "words")
            os.makedirs(folder)
            path = os.path.join(folder, "table.csv")
            with open(path, "wb") as f:
                f.write(WORDS_TABLE.encode("utf-8"))
            # A table in another encoding, which is none of the game's words, is left alone.
            with open(os.path.join(folder, "other.csv"), "wb") as f:
                f.write(b"\xff\xfeq\x00")
            patch_apk.patch_words(d)
            with open(path, "rb") as f:
                after = f.read()
            with open(os.path.join(folder, "other.csv"), "rb") as f:
                self.assertEqual(f.read(), b"\xff\xfeq\x00")
        self.assertTrue(after.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(after.decode("utf-8")[1:], patch_apk.quest_free_words(WORDS_TABLE[1:])[0])
        self.assertIn("2 tips", " ".join(str(c) for c in log.call_args_list))


if __name__ == "__main__":
    unittest.main()


class AppIconTest(unittest.TestCase):
    """The app's launcher icon beside it, for the download page: the largest one the app has."""

    def test_the_largest_icon_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            apk = os.path.join(d, "app.apk")
            with zipfile.ZipFile(apk, "w") as z:
                z.writestr("res/drawable-mdpi-v4/app_icon.png", b"small")
                z.writestr("res/drawable-xxxhdpi-v4/app_icon.png", b"the largest one")
                z.writestr("res/drawable-xxxhdpi-v4/other.png", b"something else that is even larger than the icon")
            self.assertTrue(patch_apk.write_icon(apk, os.path.join(d, "app-icon.png")))
            with open(os.path.join(d, "app-icon.png"), "rb") as f:
                self.assertEqual(f.read(), b"the largest one")

    def test_an_app_without_one_or_a_broken_file_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            apk = os.path.join(d, "app.apk")
            with zipfile.ZipFile(apk, "w") as z:
                z.writestr("res/drawable-mdpi-v4/launcher.png", b"x")
            self.assertFalse(patch_apk.write_icon(apk, os.path.join(d, "app-icon.png")))
            with open(apk, "wb") as f:
                f.write(b"not a zip")
            self.assertFalse(patch_apk.write_icon(apk, os.path.join(d, "app-icon.png")))
            self.assertFalse(os.path.exists(os.path.join(d, "app-icon.png")))


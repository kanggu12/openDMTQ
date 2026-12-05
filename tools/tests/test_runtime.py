"""The arm32 runtime, ready-made: one zip with everything in it, from a copy at hand or the latest release, swapped in whole."""

import contextlib
import hashlib
import http.server
import io
import json
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest import mock

from opendmtq_tools import runtime

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def bundle(folder, version="v1", leave_out=()):
    """A runtime bundle as arm32/bundle.sh makes it, small."""
    for rel in runtime.HANDED_OUT + ("sysroot/lib/libEGL.so", "sysroot/lib/libm.so"):
        if rel in leave_out:
            continue
        path = os.path.join(folder, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"version": version}) if rel == "bundle.json" else "---- libc++" if rel.endswith("NOTICES.txt") else rel)


class PackTest(unittest.TestCase):
    def test_a_release_hands_out_all_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            bundle(os.path.join(d, "b"))
            out = os.path.join(d, "runtime.zip")
            with mock.patch.object(runtime, "log"):
                runtime.pack(os.path.join(d, "b"), out)
            with zipfile.ZipFile(out) as z:
                names = set(z.namelist())
            # Android's libraries, and what lets them be handed out.
            for rel in ("sysroot/lib/libc.so", "sysroot/bin/linker", "notices/NOTICES.txt", "notices/android-NOTICE.html.gz",
                        "arm64-v8a/libarm32.so", "armeabi-v7a/libopendmtq.so", "sysroot/lib/libEGL.so"):
                self.assertIn(rel, names)

    def test_a_half_bundle_stops_a_release(self):
        # Above all one without its licenses: they are what allows handing the rest out.
        with tempfile.TemporaryDirectory() as d:
            bundle(os.path.join(d, "b"), leave_out=("notices/android-NOTICE.html.gz",))
            with self.assertRaises(SystemExit) as e:
                runtime.pack(os.path.join(d, "b"), os.path.join(d, "runtime.zip"))
            self.assertIn("android-NOTICE", str(e.exception))
            self.assertFalse(os.path.exists(os.path.join(d, "runtime.zip")))

    def test_a_bundle_made_before_libcxxs_license_stops_a_release_too(self):
        with tempfile.TemporaryDirectory() as d:
            bundle(os.path.join(d, "b"))
            with open(os.path.join(d, "b", "notices", "NOTICES.txt"), "w", encoding="utf-8") as f:
                f.write("---- OpenDMTQ\n---- dynarmic\n")
            with self.assertRaises(SystemExit) as e:
                runtime.pack(os.path.join(d, "b"), os.path.join(d, "runtime.zip"))
            self.assertIn("libc++", str(e.exception))


class Answer(io.BytesIO):
    """What urlopen gives: the body, and the address the redirects ended at."""

    def __init__(self, body, url):
        super().__init__(body)
        self.url = url

    def geturl(self):
        return self.url


# A key made for these tests: the signing module takes it in place of the project's while they run.
TEST_SEED = bytes(range(32))
TEST_KEY = runtime.signing.public_key(TEST_SEED).hex()


def signed_sums(files, seed=TEST_SEED):
    """A release's checksums of {name: bytes} as sha256sum writes them, and their signature with `seed`."""
    sums = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files.items()).encode()
    return sums, runtime.signing.sign(seed, sums)


class AddTest(unittest.TestCase):
    """The whole way, with the release's server stood in for: its signed checksums of the zip as it was released
    (self.signed, or the zip it serves when that is None), signed with the test's key (self.seed)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.apk = os.path.join(self.root, "apk")
        # The folder beside the program, empty: nothing is at hand unless a test puts it there.
        self.here = os.path.join(self.root, "program")
        os.makedirs(self.here)
        self.fetched = []
        self.asked = []
        self.signed_asked = []
        self.release = None
        self.signed = None
        self.seed = TEST_SEED
        self.no_sums = False
        for patch in (mock.patch.object(runtime, "HERE", self.here), mock.patch.object(runtime, "log"),
                      mock.patch.object(runtime.urllib.request, "urlopen", self.urlopen),
                      mock.patch.object(runtime.signing, "KEYS", (TEST_KEY,)),
                      # No version of the server's own unless a test gives one.
                      mock.patch.dict(os.environ, {"OPENDMTQ_VERSION": ""})):
            patch.start()
            self.addCleanup(patch.stop)

    # The release the stand-in server calls the latest, and where it keeps the zip.
    LATEST = "1.2.3"
    RELEASE_URL = "https://github.com/kanggu12/openDMTQ/releases/download/v1.2.3/opendmtq-phone-runtime-1.2.3-android-arm64-armv7.zip"

    def urlopen(self, url, timeout=None):
        """The release's server: which release is the latest (a HEAD request, answered by a redirect to its tag), then
        its zip; no answer when there is none."""
        if self.release is None:
            raise urllib.error.URLError("no way out")
        if isinstance(url, urllib.request.Request):
            self.asked.append((url.get_method(), url.full_url))
            return Answer(b"", runtime.RELEASES + "/tag/v" + self.LATEST)
        if url.endswith(("-sha256sums.txt", "-sha256sums.txt.sig")):
            # The release's checksums and their signature: of the zip as released, by the test's key unless said.
            self.signed_asked.append(url)
            if self.no_sums:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            with open(self.signed or self.release, "rb") as f:
                sums, signature = signed_sums({runtime.RELEASE_NAME.format(version=self.LATEST): f.read()}, self.seed)
            return io.BytesIO(signature if url.endswith(".sig") else sums)
        self.fetched.append(url)
        with open(self.release, "rb") as f:
            return io.BytesIO(f.read())

    def made_zip(self, version="v1", leave_out=()):
        """A runtime zip in a folder of its own, as a release's job makes it."""
        folder = tempfile.mkdtemp(dir=self.root)
        bundle(os.path.join(folder, "b"), version, leave_out)
        path = os.path.join(folder, runtime.ZIP_NAME)
        # Compressed, as a release's is: a damaged one fails in the decompressor, not only in the zip's own records.
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for rel in runtime.HANDED_OUT:
                if rel not in leave_out:
                    z.write(os.path.join(folder, "b", rel), rel)
        return path

    def in_place(self):
        return runtime.version_in_place(os.path.join(self.apk, "arm32"))

    def test_first_time_it_comes_from_the_latest_release_and_leaves_nothing_on_the_way(self):
        self.release = self.made_zip()
        runtime.add_runtime(self.apk)
        self.assertEqual(self.fetched, [self.RELEASE_URL])
        self.assertEqual(self.in_place(), "v1")
        self.assertEqual(os.listdir(self.apk), ["arm32"])
        with open(os.path.join(self.apk, "arm32", "sysroot/lib/libc.so"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "sysroot/lib/libc.so")

    def test_the_latest_release_is_asked_for_by_its_tag_and_its_zip_by_the_versioned_name(self):
        self.release = self.made_zip()
        runtime.add_runtime(self.apk)
        # One HEAD to the releases' /latest, then the zip under the name the release gives it (.github/release_assets.py).
        self.assertEqual(self.asked, [("HEAD", runtime.RELEASES + "/latest")])
        self.assertEqual(self.fetched, [self.RELEASE_URL])
        # Without a release, the repository's /latest stays on the releases' page: said, and nothing fetched.
        with mock.patch.object(runtime.urllib.request, "urlopen", return_value=Answer(b"", runtime.RELEASES)):
            with self.assertRaises(runtime.RuntimeError_) as e:
                runtime.latest_version()
        self.assertIn("has no release", str(e.exception))

    def test_the_releases_signed_checksums_come_first_and_the_zip_is_the_file_they_sum(self):
        # DEP-63: the checksums and their signature before the zip; a zip that is not the one the release signed is
        # refused in the words the setup page shows (admin/core.py REFUSALS), and nothing is in place.
        self.release = self.made_zip("v2")
        self.signed = self.made_zip("v1")
        with self.assertRaises(runtime.RuntimeError_) as e:
            runtime.add_runtime(self.apk)
        self.assertEqual(str(e.exception), "opendmtq-phone-runtime-1.2.3-android-arm64-armv7.zip is not the file the release signed")
        self.assertIsNone(self.in_place())
        self.assertEqual([u.rsplit("/", 1)[1] for u in self.signed_asked],
                         ["opendmtq-1.2.3-sha256sums.txt", "opendmtq-1.2.3-sha256sums.txt.sig"])
        # The one it signed is taken.
        self.signed = None
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "v2")

    def test_a_release_its_project_did_not_sign_gives_nothing(self):
        # By another key: refused before the zip is asked for.
        self.release = self.made_zip()
        self.seed = bytes(32)
        with self.assertRaises(runtime.RuntimeError_) as e:
            runtime.add_runtime(self.apk)
        self.assertEqual(str(e.exception), "opendmtq-1.2.3-sha256sums.txt is not signed by the OpenDMTQ project")
        self.assertEqual(self.fetched, [])
        # A release without checksums (every one before 0.11.0): nothing of it either.
        self.seed, self.no_sums = TEST_SEED, True
        with self.assertRaises(runtime.RuntimeError_) as e:
            runtime.add_runtime(self.apk)
        self.assertEqual(str(e.exception), "the release 1.2.3 has no signed checksums")
        self.assertEqual(self.fetched, [])
        self.assertIsNone(self.in_place())

    def test_a_copy_by_hand_with_its_releases_checksums_beside_it_is_checked_against_them(self):
        # A host install's kit carries the checksums and their signature: the zip is the one they sum, or it is refused
        # and stays where it was put.
        os.makedirs(self.apk)
        name = runtime.RELEASE_NAME.format(version="0.11.0")
        shutil.copy(self.made_zip("kit"), os.path.join(self.apk, name))
        with open(self.made_zip("other"), "rb") as f:
            sums, signature = signed_sums({name: f.read()})
        with open(os.path.join(self.apk, "opendmtq-0.11.0-sha256sums.txt"), "wb") as f:
            f.write(sums)
        with open(os.path.join(self.apk, "opendmtq-0.11.0-sha256sums.txt.sig"), "wb") as f:
            f.write(signature)
        self.assertFalse(runtime.add_or_note(self.apk))
        with open(os.path.join(self.apk, runtime.NOTE), encoding="utf-8") as f:
            self.assertEqual(f.read(), name + " is not the file the release signed")
        self.assertIsNone(self.in_place())
        self.assertTrue(os.path.isfile(os.path.join(self.apk, name)))
        # With the checksums of the file put there, it is taken.
        with open(os.path.join(self.apk, name), "rb") as f:
            sums, signature = signed_sums({name: f.read()})
        with open(os.path.join(self.apk, "opendmtq-0.11.0-sha256sums.txt"), "wb") as f:
            f.write(sums)
        with open(os.path.join(self.apk, "opendmtq-0.11.0-sha256sums.txt.sig"), "wb") as f:
            f.write(signature)
        self.assertTrue(runtime.add_or_note(self.apk))
        self.assertEqual(self.in_place(), "kit")
        self.assertEqual(self.fetched, [])

    def test_a_copy_downloaded_from_a_release_and_put_there_by_hand_is_taken_the_newest_first(self):
        os.makedirs(self.apk)
        shutil.copy(self.made_zip("older"), os.path.join(self.apk, runtime.RELEASE_NAME.format(version="0.9.0")))
        shutil.copy(self.made_zip("newer"), os.path.join(self.apk, runtime.RELEASE_NAME.format(version="0.11.0")))
        runtime.add_runtime(self.apk)
        self.assertEqual(self.fetched, [])
        # 0.11.0 after 0.9.0: by the numbers, not the letters.
        self.assertEqual(self.in_place(), "newer")
        # The one taken goes, and the older with it: the next build would take that one back.
        self.assertEqual(os.listdir(self.apk), ["arm32"])

    def test_what_runs_on_the_phone_stays_executable(self):
        # The packer reads the modes where a host has them, and a zip does not bring them back.
        self.release = self.made_zip()
        runtime.add_runtime(self.apk)
        for rel in ("sysroot/lib/libc.so", "sysroot/bin/linker", "arm32-agent"):
            self.assertTrue(os.stat(os.path.join(self.apk, "arm32", rel)).st_mode & stat.S_IXUSR, rel)

    def test_the_copy_that_came_with_the_program_needs_no_network(self):
        shutil.copy(self.made_zip(), self.here)
        runtime.add_runtime(self.apk)
        self.assertEqual(self.fetched, [])
        self.assertEqual(self.in_place(), "v1")

    def test_a_copy_put_there_by_hand_needs_no_network_and_is_taken(self):
        os.makedirs(self.apk)
        shutil.copy(self.made_zip("by hand"), self.apk)
        runtime.add_runtime(self.apk)
        self.assertEqual(self.fetched, [])
        self.assertEqual(self.in_place(), "by hand")
        # Gone once it is in: left there it would hold back every later runtime, without a word.
        self.assertEqual(os.listdir(self.apk), ["arm32"])
        self.release = self.made_zip("newer")
        runtime.add_runtime(self.apk, refresh=True)
        self.assertEqual(self.in_place(), "newer")

    def test_a_damaged_copy_put_there_by_hand_stays_to_be_replaced_and_changes_nothing(self):
        bundle(os.path.join(self.apk, "arm32"), "v1")
        with open(os.path.join(self.apk, runtime.ZIP_NAME), "w", encoding="utf-8") as f:
            f.write("not a zip")
        self.assertFalse(runtime.add_or_note(self.apk))
        self.assertEqual(self.in_place(), "v1")
        with open(os.path.join(self.apk, runtime.NOTE), encoding="utf-8") as f:
            self.assertIn("damaged", f.read())

    def test_the_copy_that_came_with_the_program_comes_before_one_by_hand(self):
        # The one tested with this program. Taking turns would change the app at every start.
        shutil.copy(self.made_zip("from the program"), self.here)
        os.makedirs(self.apk)
        shutil.copy(self.made_zip("by hand"), self.apk)
        runtime.add_runtime(self.apk)
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "from the program")

    def test_a_new_program_brings_its_runtime_along_whole(self):
        shutil.copy(self.made_zip("v1"), self.here)
        runtime.add_runtime(self.apk)
        leftover = os.path.join(self.apk, "arm32", "old-file")
        with open(leftover, "w", encoding="utf-8") as f:
            f.write("x")
        shutil.copy(self.made_zip("v2"), self.here)
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "v2")
        self.assertFalse(os.path.exists(leftover))

    def test_the_same_version_is_not_unpacked_again(self):
        shutil.copy(self.made_zip(), self.here)
        runtime.add_runtime(self.apk)
        with mock.patch.object(runtime, "install") as install:
            runtime.add_runtime(self.apk)
        install.assert_not_called()

    def test_a_release_that_did_not_touch_the_runtime_changes_nothing(self):
        # The hash at the end of a version is that of its files. A new commit with the same files stays out, or the app would be
        # built again, and every phone asked to install it, for nothing.
        shutil.copy(self.made_zip("aaaa111-1f7557a4"), self.here)
        runtime.add_runtime(self.apk)
        shutil.copy(self.made_zip("bbbb222-1f7557a4"), self.here)
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "aaaa111-1f7557a4")
        shutil.copy(self.made_zip("cccc333-99999999"), self.here)
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "cccc333-99999999")

    def test_a_runtime_built_here_stays_and_no_network_is_asked(self):
        # arm32/bundle.sh on this machine: replacing it behind its builder's back would throw their work away.
        bundle(os.path.join(self.apk, "arm32"), "built here")
        self.release = self.made_zip("v9")
        runtime.add_runtime(self.apk)
        self.assertEqual(self.fetched, [])
        self.assertEqual(self.in_place(), "built here")

    def test_asked_to_look_it_takes_the_latest_release(self):
        bundle(os.path.join(self.apk, "arm32"), "v1")
        self.release = self.made_zip("v2")
        runtime.add_runtime(self.apk, refresh=True)
        self.assertEqual(self.in_place(), "v2")

    def updated(self, have, own="1.2.3", mark=False):
        """A server updated to `own` with the runtime `have` in place: what is there after its next build."""
        bundle(os.path.join(self.apk, "arm32"), have)
        if mark:
            with open(os.path.join(self.apk, "arm32", runtime.MADE_HERE), "w", encoding="utf-8") as f:
                f.write("made here")
        os.environ["OPENDMTQ_VERSION"] = own
        self.assertTrue(runtime.add_or_note(self.apk))
        return self.in_place()

    def test_an_updated_server_has_the_runtime_of_its_release(self):
        self.release = self.made_zip("v1.2.3-22222222")
        self.assertEqual(self.updated("v1.0.0-11111111"), "v1.2.3-22222222")
        # The release of its own version, by its name: the latest is not asked for.
        self.assertEqual(self.asked, [])
        self.assertEqual(self.fetched, [self.RELEASE_URL])
        # There now: the next build asks nobody.
        self.signed_asked.clear()
        runtime.add_runtime(self.apk)
        self.assertEqual((self.signed_asked, len(self.fetched)), ([], 1))

    def test_an_update_whose_release_did_not_touch_the_runtime_looks_once(self):
        self.release = self.made_zip("v1.2.3-11111111")
        self.assertEqual(self.updated("v1.0.0-11111111"), "v1.0.0-11111111")
        runtime.add_runtime(self.apk)
        self.assertEqual(len(self.fetched), 1)
        # The next release: looked for again.
        os.environ["OPENDMTQ_VERSION"] = "1.3.0"
        self.assertTrue(runtime.behind(self.apk, os.path.join(self.apk, "arm32"), self.in_place()))

    def test_one_made_here_stays_through_an_update(self):
        self.release = self.made_zip("v1.2.3-22222222")
        # By its mark; and, from before there was one, by a version between two releases or of a changed copy.
        for have, mark in (("v1.0.0-11111111", True), ("v1.0.0-195-gfbc77fd0-11111111", False), ("v1.0.0-dirty-11111111", False), ("fbc77fd0-11111111", False)):
            with self.subTest(have=have):
                self.assertEqual(self.updated(have, mark=mark), have)
        self.assertEqual(self.signed_asked, [])

    def test_one_of_this_release_or_a_later_one_stays(self):
        self.release = self.made_zip("v1.2.3-22222222")
        for have in ("v1.2.3-11111111", "v1.10.0-11111111"):
            with self.subTest(have=have):
                self.assertEqual(self.updated(have), have)
        self.assertEqual(self.signed_asked, [])

    def test_an_update_without_a_way_out_keeps_what_is_there_and_tries_a_day_later(self):
        self.assertEqual(self.updated("v1.0.0-11111111"), "v1.0.0-11111111")
        # No fault to the owner's pages: the app has its runtime.
        self.assertFalse(os.path.exists(os.path.join(self.apk, runtime.NOTE)))
        self.release = self.made_zip("v1.2.3-22222222")
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "v1.0.0-11111111")
        looked = os.path.join(self.apk, runtime.LOOKED)
        os.utime(looked, (os.path.getmtime(looked) - runtime.LOOK_AGAIN - 60,) * 2)
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "v1.2.3-22222222")

    def test_a_copy_past_its_last_release_takes_the_latest_and_looks_for_its_own_a_day_later(self):
        # The stand-in's only release is 1.2.3, and the server names 1.3.0 already.
        self.release = self.made_zip("v1.2.3-22222222")
        sums = runtime.release_sums

        def only_the_latest(version, releases=None):
            if version != self.LATEST:
                raise runtime.Missing("not there")
            return sums(version, releases)
        with mock.patch.object(runtime, "release_sums", only_the_latest):
            self.assertEqual(self.updated("v1.0.0-11111111", own="1.3.0-abcdef0"), "v1.2.3-22222222")
            self.assertEqual(len(self.asked), 1)
            runtime.add_runtime(self.apk)
            self.assertEqual(len(self.asked), 1)

    def test_half_a_bundle_in_place_is_none(self):
        bundle(os.path.join(self.apk, "arm32"), "v1", leave_out=("sysroot/lib/libc.so",))
        self.release = self.made_zip("v2")
        runtime.add_runtime(self.apk)
        self.assertEqual(self.in_place(), "v2")

    def test_a_zip_without_the_licenses_or_the_libraries_replaces_nothing(self):
        bundle(os.path.join(self.apk, "arm32"), "v1")
        for missing in ("notices/android-NOTICE.html.gz", "sysroot/lib/libc.so", "arm64-v8a/libarm32.so"):
            self.release = self.made_zip("v2", leave_out=(missing,))
            with self.assertRaises(runtime.RuntimeError_) as e:
                runtime.add_runtime(self.apk, refresh=True)
            self.assertIn(missing, str(e.exception))
            self.assertEqual(self.in_place(), "v1")

    def test_a_damaged_download_replaces_nothing_and_leaves_nothing(self):
        bundle(os.path.join(self.apk, "arm32"), "v1")
        self.release = self.made_zip("v2")
        with open(self.release, "rb") as f:
            whole = f.read()
        # Cut short, as a connection that dropped leaves it; then with a byte changed inside.
        with open(self.release, "wb") as f:
            f.write(whole[:len(whole) // 2])
        with self.assertRaises(runtime.RuntimeError_):
            runtime.add_runtime(self.apk, refresh=True)
        changed = bytearray(whole)
        changed[len(whole) // 4] ^= 0xFF
        with open(self.release, "wb") as f:
            f.write(changed)
        with self.assertRaises(runtime.RuntimeError_):
            runtime.add_runtime(self.apk, refresh=True)
        self.assertEqual(self.in_place(), "v1")
        self.assertEqual(os.listdir(self.apk), ["arm32"])

    def test_damage_the_decompressor_finds_is_noted_like_any_other(self):
        # Zeros over the compressed bytes: it used to escape as zlib's own error and stop every start of the server.
        self.release = self.made_zip()
        with open(self.release, "rb") as f:
            whole = bytearray(f.read())
        names = zipfile.ZipFile(self.release).infolist()
        for info in names:
            at = info.header_offset + 30 + len(info.filename)
            whole[at:at + 8] = bytes(8)
        with open(self.release, "wb") as f:
            f.write(whole)
        self.assertFalse(runtime.add_or_note(self.apk))
        with open(os.path.join(self.apk, runtime.NOTE), encoding="utf-8") as f:
            self.assertIn("damaged", f.read())

    def test_what_goes_wrong_at_the_swap_leaves_the_old_one(self):
        dest = os.path.join(self.apk, "arm32")
        bundle(dest, "v1")
        self.release = self.made_zip("v2")
        real = os.rename

        def rename(src, dst):
            # The new one will not move in, as when a scanner holds a file on Windows.
            if dst == dest and ".runtime-new-" in src:
                raise OSError("a program holds a file")
            real(src, dst)

        with mock.patch.object(runtime.os, "rename", rename):
            self.assertFalse(runtime.add_or_note(self.apk, refresh=True))
        self.assertEqual(self.in_place(), "v1")
        self.assertEqual(sorted(os.listdir(self.apk)), ["arm32", runtime.NOTE])

    def test_two_runs_at_once_leave_a_whole_bundle(self):
        # The setup's button just as the server's own builder starts. With one shared folder they left half of one, which then
        # looked whole enough to stay.
        for version in ("a", "b"):
            shutil.copy(self.made_zip(version), os.path.join(self.root, version + ".zip"))
        dest = os.path.join(self.apk, "arm32")
        os.makedirs(self.apk)
        for _ in range(15):
            errors = []

            def one(version):
                try:
                    runtime.install(os.path.join(self.root, version + ".zip"), dest)
                except OSError as e:
                    errors.append(e)

            runs = [threading.Thread(target=one, args=(v,)) for v in ("a", "b")]
            for run in runs:
                run.start()
            for run in runs:
                run.join()
            self.assertEqual(errors, [])
            self.assertIn(self.in_place(), ("a", "b"))
            for rel in runtime.HANDED_OUT:
                self.assertTrue(os.path.isfile(os.path.join(dest, rel)), rel)
            self.assertEqual(os.listdir(self.apk), ["arm32"])

    def test_with_no_way_out_it_says_where_it_tried(self):
        with self.assertRaises(runtime.RuntimeError_) as e:
            runtime.add_runtime(self.apk)
        self.assertIn(runtime.RELEASES, str(e.exception))
        self.assertIn("no way out", str(e.exception))
        self.assertEqual(os.listdir(self.apk), [])

    def test_a_failure_is_noted_for_the_owner_and_goes_with_the_next_try_that_works(self):
        self.assertFalse(runtime.add_or_note(self.apk))
        with open(os.path.join(self.apk, runtime.NOTE), encoding="utf-8") as f:
            self.assertIn("no way out", f.read())
        self.release = self.made_zip()
        self.assertTrue(runtime.add_or_note(self.apk))
        self.assertFalse(os.path.exists(os.path.join(self.apk, runtime.NOTE)))

    def test_a_disk_that_says_no_is_noted_too_and_stops_nothing(self):
        self.release = self.made_zip()
        with mock.patch.object(runtime, "install", side_effect=OSError("disk full")):
            self.assertFalse(runtime.add_or_note(self.apk))
        with open(os.path.join(self.apk, runtime.NOTE), encoding="utf-8") as f:
            self.assertIn("disk full", f.read())

    def test_the_command_line_says_how_it_went(self):
        with mock.patch.object(runtime, "APK_DIR", self.apk):
            self.assertEqual(runtime.main([]), 1)
            self.release = self.made_zip()
            self.assertEqual(runtime.main([]), 0)
            self.fetched.clear()
            # Asked to look, it does, and the same version changes nothing.
            with mock.patch.object(runtime, "install") as install:
                self.assertEqual(runtime.main(["--refresh"]), 0)
            self.assertEqual(self.fetched, [self.RELEASE_URL])
            install.assert_not_called()

    def test_the_command_line_says_the_runtime_once(self):
        # A new one put in place says it is ready; one there already says it is in place: one line either way (the Linux
        # line's update said both for the same runtime, DEP-115).
        said = []
        with mock.patch.object(runtime, "APK_DIR", self.apk), mock.patch.object(runtime, "log", said.append):
            self.release = self.made_zip()
            self.assertEqual(runtime.main(["--refresh"]), 0)
            self.assertEqual([line for line in said if line.startswith("The runtime")],
                             ["The runtime for newer phones is ready (v1)."])
            said.clear()
            self.assertEqual(runtime.main(["--refresh"]), 0)
            self.assertEqual([line for line in said if line.startswith("The runtime")],
                             ["The runtime for newer phones is in place (v1)."])


@contextlib.contextmanager
def trickling(body, gap):
    """A release's server on this machine that answers at once with its headers, then sends `body` a byte every `gap`
    seconds, each well within a read's wait: its address."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                for i in range(len(body)):
                    self.wfile.write(body[i:i + 1])
                    self.wfile.flush()
                    time.sleep(gap)
            # The fetch gave up and went: nothing more to send.
            except OSError:
                pass

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/file"
    finally:
        server.shutdown()
        server.server_close()


class TrickleTest(unittest.TestCase):
    """DEP-118: a release's file that comes a byte at a time, each within a read's wait, stops at its deadline, its
    headers' time counted: the runtime, the checksums and the PC client's update packages (before, read a megabyte at a
    time, or the whole file, with no deadline at all, for as long as the server went on)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_the_runtime_that_trickles_in_stops_at_its_deadline(self):
        with trickling(b"x" * 400, 0.02) as url, mock.patch.object(runtime, "FILE_SECONDS", 0.5, create=True), \
                mock.patch.object(runtime, "log"):
            began = time.monotonic()
            with self.assertRaises(runtime.RuntimeError_) as refused:
                runtime.fetch(url, os.path.join(self._tmp.name, "runtime.zip"))
        self.assertLess(time.monotonic() - began, 4)
        self.assertIn("did not come whole within 0.5 seconds", str(refused.exception))

    def test_a_small_file_and_an_update_package_stop_at_theirs(self):
        from opendmtq_tools import client_updates
        with trickling(b"y" * 400, 0.02) as url, mock.patch.object(runtime, "SMALL_SECONDS", 0.5, create=True):
            began = time.monotonic()
            with self.assertRaises(runtime.RuntimeError_):
                runtime._small(url, 1000)
        self.assertLess(time.monotonic() - began, 4)
        with trickling(b"z" * 400, 0.02) as url, mock.patch.object(runtime, "FILE_SECONDS", 0.5, create=True), \
                mock.patch.object(client_updates, "log"):
            began = time.monotonic()
            # runtime.Late, an OSError as any failure of a download.
            with self.assertRaises(OSError):
                client_updates._download(url, os.path.join(self._tmp.name, "package.nupkg"), 1000)
        self.assertLess(time.monotonic() - began, 4)

    def test_the_installer_for_windows_stops_at_its_deadline_and_leaves_nothing(self):
        from opendmtq_tools import windows_client
        path = os.path.join(self._tmp.name, "installer.exe")
        with trickling(b"v" * 400, 0.02) as url, mock.patch.object(runtime, "FILE_SECONDS", 0.5, create=True), \
                mock.patch.object(windows_client, "wanted_release", return_value=("1.2.3", {})), \
                mock.patch.object(windows_client.runtime, "release_url", return_value=url), \
                mock.patch("builtins.print"):
            began = time.monotonic()
            # runtime.Late, an OSError as a download's failures are; before, it read on and called the file damaged.
            with self.assertRaises(OSError):
                windows_client.fetch(None, path)
        self.assertLess(time.monotonic() - began, 4)
        # Neither the installer nor the part of it that came.
        self.assertEqual(os.listdir(self._tmp.name), [])

    def test_a_file_that_comes_in_time_comes_whole(self):
        with trickling(b"w" * 50, 0.001) as url, mock.patch.object(runtime, "log"):
            path = os.path.join(self._tmp.name, "runtime.zip")
            runtime.fetch(url, path)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"w" * 50)


@unittest.skipUnless(os.path.isfile(os.path.join(ROOT, "arm32", "build.sh")), "the runtime's sources are not at hand")
class WhatIsHandedOutTest(unittest.TestCase):
    def test_every_system_library_the_build_takes_has_its_license_with_the_bundle(self):
        # The image's own notices name all of them but libc++: its text has to travel with the bundle, by name.
        with open(os.path.join(ROOT, "arm32", "bundle.sh"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn("libc++-LICENSE.txt", script)
        self.assertIn("android-NOTICE.html.gz", script)
        with open(os.path.join(ROOT, "arm32", "libc++-LICENSE.txt"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("University of Illinois", text)
        self.assertIn("Permission is hereby granted", text)
        with open(os.path.join(ROOT, "arm32", "NOTICES.txt"), encoding="utf-8") as f:
            notices = f.read()
        with open(os.path.join(ROOT, "arm32", "build.sh"), encoding="utf-8") as f:
            build = f.read()
        for name in ("libc", "libm", "libdl", "libstdc++", "libc++", "libz", "liblog"):
            self.assertIn(f"{name}.so", build)
            self.assertIn(name, notices)


if __name__ == "__main__":
    unittest.main()

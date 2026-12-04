"""Every edit of the patcher against the real clients: its code bytes are where the patcher expects them in the client's
version, its settings are in their objects, and every object it hides or moves exists in that screen. Then the app itself,
built from each and read again: what was to be in it is, and what was to go is gone. The game is not in this repository, so this only runs where a client is named: OPENDMTQ_BASE_APK, the one tests/qa.sh finds in data/apk/base,
and every APK in the folder OPENDMTQ_CLIENTS (tests/qa.sh: CLIENTS=<folder>), other versions or copies changed for another
server. Each test runs per client, in a subtest of its own, so that one client's failure does not hide another's."""

import contextlib
import io
import os
import re
import struct
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

from opendmtq_tools import axml, client_marks, patch_apk, unity_assets

# Where the player keeps the places it reaches the game's code at (arm32/desktop/keyplay.cpp reads them).
KEYBOARD_PLAY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "arm32", "desktop", "keyboard_play.h")
BASE = os.environ.get("OPENDMTQ_BASE_APK", "")
MORE = os.environ.get("OPENDMTQ_CLIENTS", "")


def clients():
    """The base client, then the folder's."""
    paths = [BASE] if BASE and os.path.isfile(BASE) else []
    if MORE and os.path.isdir(MORE):
        paths += sorted(os.path.join(MORE, f) for f in os.listdir(MORE) if f.lower().endswith(".apk"))
    return paths


@unittest.skipUnless(clients(), "needs a client: OPENDMTQ_BASE_APK or OPENDMTQ_CLIENTS")
class RealClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.apks = {path: zipfile.ZipFile(path) for path in clients()}

    def test_the_app_says_it_is_for_android_9_with_all_it_then_needs(self):
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                # Android 14 and later show older apps a notice at their start, and the game was made for 8.1.
                manifest = apk.read("AndroidManifest.xml")
                out = axml.add_optional_library(axml.set_target_sdk(manifest, patch_apk.TARGET_SDK), "org.apache.http.legacy")
                self.assertIn(b"org.apache.http.legacy", out.replace(b"\0", b""))
                # The game's own config, where a client has one, is what decides about plain HTTP, and takes the flag.
                if "res/xml/network_security_config.xml" in apk.namelist():
                    config = apk.read("res/xml/network_security_config.xml")
                    flagged = axml.set_plain_flag(config, "base-config", "cleartextTrafficPermitted")
                    self.assertIn(b"cleartextTrafficPermitted", flagged.replace(b"\0", b""))

    def test_it_is_taken_for_a_client_every_code_edit_fits(self):
        # The order among several clients, and what the setup says of each, rest on this.
        for path in self.apks:
            with self.subTest(client=os.path.basename(path)):
                info = patch_apk.inspect(path)
                self.assertIn(info["kind"], ("original", "other server"))
                self.assertTrue(info["known"])

    def test_every_code_edit_fits_in_the_clients_own_version(self):
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                version = axml.manifest_info(apk.read("AndroidManifest.xml"))["version"]
                code = apk.read(patch_apk.CODE_FILE)
                # Each edit in the version the client says it is: no other version's bytes are taken for it.
                self.assertEqual(patch_apk.code_versions(code), {what: version for what, _ in patch_apk.IL2CPP_EDITS})
                for what, versions in patch_apk.IL2CPP_EDITS:
                    for offset, old, new in versions[version]:
                        self.assertEqual(code[offset:offset + len(old)], old, what)
                        self.assertEqual(len(old), len(new), what)

    def test_what_android_starts_for_others_is_found_and_goes(self):
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                manifest = apk.read("AndroidManifest.xml")
                before, after = axml.entries(manifest), axml.entries(axml.take_out(manifest, set(client_marks.QUIET_ENTRIES)))
                # Each is there, once, and what is left is the rest in its order.
                self.assertEqual(sorted(name for name in before if name in client_marks.QUIET_ENTRIES), sorted(client_marks.QUIET_ENTRIES))
                self.assertEqual(after, [name for name in before if name not in client_marks.QUIET_ENTRIES])
                # Nothing of those who count and advertise is among the rest, under another name of theirs.
                theirs = {name.rpartition(".")[0] for name in client_marks.QUIET_ENTRIES}
                self.assertFalse([name for name in after if name.rpartition(".")[0] in theirs])

    def test_keyboard_plays_table_has_the_clients_own_version_and_its_methods_places(self):
        # WIN-601: the player for Windows reaches the game's input at places of its code that are each version's own
        # (keyboard_play.h's table); a version with no row would be played by touch alone.
        with open(KEYBOARD_PLAY, encoding="utf-8") as f:
            rows = re.findall(r'\{"([\d.]+)", \{((?:0x[0-9a-f]+(?:, )?){8})\}\}', f.read())
        places = {version: [int(at, 16) for at in at8.split(", ")] for version, at8 in rows}
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                version = axml.manifest_info(apk.read("AndroidManifest.xml"))["version"]
                self.assertIn(version, places)
                code = apk.read(patch_apk.CODE_FILE)
                # The methods are the same in every version, so each starts as it does in the others: the reset, the pause
                # and the stop are a return alone (bx lr); the rest save their registers and set their frame (push, add fp).
                for i, at in enumerate(places[version]):
                    first, second = struct.unpack_from("<II", code, at)
                    if i in (0, 2, 3):
                        self.assertEqual(first, 0xE12FFF1E, hex(at))
                    else:
                        self.assertEqual((first & 0xFFFFF000, second & 0xFFFFFF00), (0xE92D4000, 0xE28DB000), hex(at))

    def test_every_setting_edit_finds_its_byte(self):
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                places = patch_apk.setting_places(apk.read(f"{patch_apk.ASSET_DIR}/{patch_apk.SETTINGS_FILE}"))
                self.assertEqual(sorted(places), sorted(patch_apk.SETTING_EDITS))

    def test_every_screen_edit_finds_its_object(self):
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                for name, edits in patch_apk.ASSET_EDITS.items():
                    data = apk.read(f"{patch_apk.ASSET_DIR}/{name}")
                    # apply() raises for an object that is not there; the file keeps its size.
                    self.assertEqual(len(unity_assets.apply(data, edits)), len(data), name)

    def test_the_loading_tips_that_send_players_to_quests_are_found_and_alone_changed(self):
        # GAME-161: the client's tables of words hold tips that send a player to quests for MAX Point (this server has
        # none); the words edit finds them by their words and changes those lines alone, each then free of quests.
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                found = 0
                for name in apk.namelist():
                    if not name.endswith(".csv"):
                        continue
                    raw = apk.read(name)
                    # As the build reads it: UTF-8 with its byte order mark or not; anything else is no table of words.
                    try:
                        text = raw[3:].decode("utf-8") if raw.startswith(b"\xef\xbb\xbf") else raw.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    new, changed = patch_apk.quest_free_words(text)
                    if not changed:
                        continue
                    eol = "\r\n" if "\r\n" in text else "\n"
                    before, after = text.split(eol), new.split(eol)
                    self.assertEqual(len(before), len(after), name)
                    lines = [(a, b) for a, b in zip(before, after) if a != b]
                    self.assertEqual(len(lines), changed, name)
                    for a, b in lines:
                        self.assertRegex(a, patch_apk.QUEST_WORDS)
                        self.assertNotRegex(b, patch_apk.QUEST_WORDS)
                    found += changed
                self.assertGreater(found, 0)

    def test_the_mail_screens_two_lines_are_found(self):
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                tables = [apk.read(name) for name in apk.namelist() if name.endswith(".csv")]
                changed = [patch_apk.mail_words(raw.decode("utf-8-sig"))[1] for raw in tables if raw.startswith(b"\xef\xbb\xbf") or raw.isascii()]
                self.assertEqual(sum(changed), len(patch_apk.MAIL_WORDS))

    def test_the_chart_pages_buttons_are_where_the_price_boxes_go(self):
        # The added code has eight places of price boxes at its end, sideways: those of the page with three buttons, where the game has
        # them (EASY's never shows there), then those under the four buttons of the page that has EASY.
        codes = [new for parts in dict(patch_apk.goal_edits.GOAL_EDITS)[patch_apk.goal_edits.GOALS].values() for _, old, new in parts if len(old) > 4]
        # The same numbers in both versions, and in no other piece.
        ends = [struct.unpack("<8f", code[-32:]) for code in codes if len(code) > 32]
        places = [end for end in ends if all(abs(x) < 2000 and x == round(x) for x in end) and end[4:] == tuple(sorted(end[4:])) and end[4] < -600]
        self.assertEqual((len(places), len(set(places))), (2, 1))
        three, four = places[0][1:4], places[0][4:]
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                found = []
                for name in patch_apk.ASSET_EDITS:
                    asset = unity_assets.SerializedFile(apk.read(f"{patch_apk.ASSET_DIR}/{name}"))
                    groups = {}
                    for at, place in asset._position_at.items():
                        if place is not None and asset._active_at.get(at) is not None:
                            x, y, _ = asset.position(at)
                            groups.setdefault(at.rpartition("/")[0], {}).setdefault(round(y), []).append(round(x))
                    for group, rows in groups.items():
                        # The priced page is this much higher than the others, and its boxes are this far down in it.
                        if rows.get(-442) and sorted(rows[-442]) == list(three):
                            found.append(("three", asset.position(group)[1]))
                        elif set(rows.get(-240, [])) == set(four):
                            found.append(("four", asset.position(group)[1]))
                self.assertEqual(sorted(found), [("four", 0), ("three", 38)])

    def test_what_is_hidden_is_not_already_hidden(self):
        for path, apk in self.apks.items():
            with self.subTest(client=os.path.basename(path)):
                for name, edits in patch_apk.ASSET_EDITS.items():
                    asset = unity_assets.SerializedFile(apk.read(f"{patch_apk.ASSET_DIR}/{name}"))
                    # An object the game turns on by itself as the screen opens (PLAY FOR FREE in 1.3.5) may start
                    # hidden: what takes it off the screen is its move off it, to the left.
                    off_screen = {e[1] for e in edits if e[0].startswith("move") and e[2] is not None and e[2] <= -4000}
                    for edit in edits:
                        if edit[0] == "hide" and edit[1] not in off_screen:
                            self.assertTrue(asset.is_active(edit[1]), edit[1])


@unittest.skipUnless(clients() and os.path.isfile(patch_apk.APKTOOL), "needs a client (OPENDMTQ_BASE_APK) and the tools' image")
class FinishedAppTest(unittest.TestCase):
    """The app as a phone gets it, built from each real client by the patcher itself, then opened and read."""

    def test_the_finished_app_has_every_edit_and_starts_nothing_for_others(self):
        for path in clients():
            with self.subTest(client=os.path.basename(path)), tempfile.TemporaryDirectory() as folder:
                base = os.path.join(folder, "apk", "base")
                os.makedirs(base)
                os.symlink(path, os.path.join(base, "client.apk"))
                said = io.StringIO()
                with mock.patch.multiple(patch_apk, APK_DIR=os.path.join(folder, "apk"), WORK=os.path.join(folder, "work"),
                                         RUNTIME_DIR=os.path.join(folder, "none")), contextlib.redirect_stdout(said):
                    name = patch_apk.main(["--host", "192.0.2.10:8791"])
                app = os.path.join(folder, "apk", "out", name)
                with zipfile.ZipFile(app) as apk:
                    code, manifest = apk.read(patch_apk.CODE_FILE), apk.read("AndroidManifest.xml")
                # The game's code: every edit's words are there, in the client's version.
                version = axml.manifest_info(manifest)["version"]
                for what, versions in patch_apk.IL2CPP_EDITS:
                    for offset, _, new in versions[version]:
                        self.assertEqual(code[offset:offset + len(new)], new, what)
                # The manifest: nothing that Android would start for anybody but this server.
                self.assertEqual([entry for entry in axml.entries(manifest) if entry in client_marks.QUIET_ENTRIES], [])
                self.assertTrue(axml.entries(manifest))
                # The SDK's code, taken apart again: what each edit took out is gone, and what it wrote is there.
                read = os.path.join(folder, "read")
                subprocess.run([patch_apk.JAVA, "-jar", patch_apk.APKTOOL, "d", "-q", "-f", "-r", "-o", read, app], check=True)
                for (rel, old, new, count), role in zip(patch_apk.smali_edits("192.0.2.10:8791"), patch_apk.smali_roles()):
                    with open(os.path.join(read, "smali", rel), encoding="utf-8") as f:
                        text = f.read()
                    self.assertGreaterEqual(text.count(new) if new else count, count, role)
                    if old not in new:
                        self.assertNotIn(old, text, role)


if __name__ == "__main__":
    unittest.main()

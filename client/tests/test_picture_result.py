"""The last game's HD textures as the player writes them (last-game-picture.txt beside the settings file), and what the
Screen page and --status say of them: nothing while all were shown, else which were held back and why, in both languages."""

import contextlib
import io
import os
import re
import unittest

from opendmtq_client import i18n, main, player
from opendmtq_client import state as st
from tests.base import Folder

# The player's own words for them.
PLAYER = os.path.join(os.path.dirname(__file__), "..", "..", "arm32", "desktop", "sharper_win32.cpp")
RESULT = """# The last game's HD textures, as the player had them.
time=2026-12-03T21:00:00
hd_textures=on
pictures=ok
film=ok
made=12
kept=160
"""


class PictureResult(Folder):
    def said(self, text, language="en"):
        path = os.path.join(os.path.dirname(player.settings_path()), player.PICTURE_RESULT)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return player.picture_words(i18n.Words(language), player.last_picture())

    def test_nothing_to_say(self):
        # Before any game; with all of them shown; switched off, whatever held them back before.
        self.assertIsNone(player.last_picture())
        self.assertIsNone(player.picture_words(i18n.Words("en"), None))
        self.assertIsNone(self.said(RESULT))
        self.assertEqual(player.last_picture(), {"on": True, "pictures": "ok", "film": "ok", "made": 12, "kept": 160})
        self.assertIsNone(self.said(RESULT.replace("hd_textures=on\npictures=ok", "hd_textures=off\npictures=memory")))

    def test_what_was_held_back(self):
        for state in player.PICTURE_STATES[1:]:
            for language in ("en", "ko"):
                words = self.said(RESULT.replace("pictures=ok\nfilm=ok", "pictures=%s\nfilm=slow" % state), language)
                # The pictures before the song's video: one line.
                self.assertEqual(words, i18n.Words(language)("screen.hd.last." + state))
        for state in player.FILM_STATES[1:]:
            self.assertEqual(self.said(RESULT.replace("film=ok", "film=" + state)), i18n.Words("en")("screen.hd.last.film"))

    def test_the_command_line_names_the_setting(self):
        # The Screen page has the line under the setting's name; --status, where it stands alone, names it, and has none
        # while the setting is off (as the page).
        self.said(RESULT.replace("pictures=ok", "pictures=memory"))

        def status():
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                main.main(["--status"])
            return out.getvalue()
        self.assertIn("\nHD textures, last game: there was not enough graphics memory for all of them.\n", status())
        s = st.LauncherState.load()
        s.set_value("hd_textures", "off")
        s.save()
        self.assertNotIn("HD textures, last game", status())

    def test_a_file_the_player_did_not_write(self):
        for text in ("", "pictures=lovely\nfilm=ok\n", RESULT.replace("made=12", "made=many"), RESULT.replace("film=ok\n", "")):
            self.assertIsNone(self.said(text))
            self.assertIsNone(player.last_picture())

    def test_the_players_own_words(self):
        # The file's name and every state the player writes are the ones read here.
        with open(PLAYER, encoding="utf-8") as f:
            source = f.read()
        with open(PLAYER.replace("sharper_win32", "window_win32"), encoding="utf-8") as f:
            self.assertIn('"%s"' % player.PICTURE_RESULT, f.read())
        wrote = set(re.findall(r'"(ok|memory|software|cannot|slow|busy)"', source))
        self.assertEqual(wrote, set(player.PICTURE_STATES) | set(player.FILM_STATES))


if __name__ == "__main__":
    unittest.main()

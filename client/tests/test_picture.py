"""The picture's colour (picture.py): what the Screen page's still shows is what the player shows."""

import itertools
import os
import re
import unittest

from PIL import Image

from opendmtq_client import picture

# The player's own arithmetic, whose numbers this file's must be.
COLOUR_H = os.path.join(os.path.dirname(__file__), "..", "..", "arm32", "desktop", "picture_colour.h")
OWN = dict.fromkeys(picture.NAMES, 0)
# Each of the four at its ends and half way, alone, and all of them at once.
SETS = [dict(OWN, **{name: n}) for name in picture.NAMES for n in (-100, -50, 50, 100)]
SETS += [dict(zip(picture.NAMES, four)) for four in itertools.product((-100, 100), repeat=4)]
GRID = [i / 8.0 for i in range(9)]


class Arithmetic(unittest.TestCase):
    def test_the_ends_stay_and_nothing_turns_round(self):
        for values in SETS:
            how = picture.amounts(values)
            # Black black and white white, whatever is set.
            for end in (0.0, 1.0):
                for channel in picture.coloured(end, end, end, how):
                    self.assertAlmostEqual(channel, end, delta=1e-4, msg=values)
            # A grey stays a grey, and a lighter one lighter: nothing of a dark or a bright part runs together.
            last = -1.0
            for i in range(256):
                r, g, b = picture.coloured(i / 255.0, i / 255.0, i / 255.0, how)
                self.assertAlmostEqual(r, g, delta=1e-6)
                self.assertAlmostEqual(r, b, delta=1e-6)
                self.assertGreater(r, last, values)
                last = r

    def test_the_games_own_is_itself(self):
        how = picture.amounts(OWN)
        for colour in itertools.product(GRID, repeat=3):
            for was, now in zip(colour, picture.coloured(*colour, how)):
                self.assertAlmostEqual(was, now, delta=1e-5)

    def test_the_players_numbers(self):
        """The constants of the player's header are the ones here: the exponents, the weights of the light, the range."""
        with open(COLOUR_H, encoding="utf-8") as f:
            source = f.read()
        self.assertEqual([int(n) for n in re.search(r"kColourLeast = (-?\d+), kColourMost = (\d+)", source).groups()], list(picture.RANGE))
        for number in ("0.2126f", "0.7152f", "0.0722f", "2.2f", "1 / 2.2f", "1e-5f", "1e-4f"):
            self.assertIn(number, source)
        # What each does at its end, as amounts() has it.
        stops, power = (float(n) for n in re.search(r"kStops = ([\d.]+)f, kPowerLog = ([\d.]+)f", source).groups())
        most = picture.amounts(dict.fromkeys(picture.NAMES, 100))
        self.assertAlmostEqual(most[0], 2.0 ** stops, places=5)
        self.assertAlmostEqual(most[2], 2.0 ** power, places=5)
        self.assertAlmostEqual(most[3], 2.0 ** -power, places=5)


class Still(unittest.TestCase):
    def test_the_left_one_is_the_games_own_and_the_right_one_as_set(self):
        # Two pictures of the game's shape side by side, the card's deck between them, at an even width and an odd one.
        for width in (664, 665):
            still = picture.Still(width, 24)
            own = still.shown(OWN)
            self.assertEqual(own.size, (width, 180))
            ends = (0, 0, 320, 180), (width - 320, 0, width, 180)
            self.assertEqual(len(set(own.crop((320, 0, width - 320, 180)).getdata())), 1)
            # Both the same scene while the four stand in the middle.
            left, right = (own.crop(end).tobytes() for end in ends)
            self.assertEqual(left, right)
            for name in picture.NAMES:
                for n in (-50, 50):
                    whole = still.shown(dict(OWN, **{name: n}))
                    self.assertEqual(whole.crop(ends[0]).tobytes(), left, name)
                    self.assertNotEqual(whole.crop(ends[1]).tobytes(), right, name)

    def test_the_table_is_the_arithmetic(self):
        """The still goes through a table of colours: a level from the arithmetic itself at most colours, a few at nearly all
        (the farthest are a strong colour's weakest channel, where its curve is steepest, on a still that is looked at)."""
        colours = [(r, g, b) for r in range(0, 256, 23) for g in range(0, 256, 23) for b in range(0, 256, 23)]
        strip = Image.new("RGB", (len(colours), 1))
        strip.putdata(colours)
        for values in (dict(OWN, brightness=60), dict(OWN, contrast=60), dict(OWN, saturation=40), dict(OWN, gamma=-60)):
            how = picture.amounts(values)
            shown = picture.through(strip, values)
            off = sorted(abs(a - 255.0 * b) for i, c in enumerate(colours)
                         for a, b in zip(shown.getpixel((i, 0)), picture.coloured(*(v / 255.0 for v in c), how)))
            self.assertLess(off[int(len(off) * 0.95)], 8.0, values)
            self.assertLess(off[len(off) // 2], 1.5, values)


if __name__ == "__main__":
    unittest.main()

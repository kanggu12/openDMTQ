"""The picture's colour: brightness, contrast, saturation and gamma, as the player does them over the game's finished
picture (arm32/desktop/picture_colour.h has the same arithmetic, where each choice is explained), and the still the
Screen page shows them on.

The still is drawn here: no picture of the game ships with the launcher. It has what a song has for the four to change:
a dark part with shapes hardly lighter than the dark, a middle with skin and cloth and sky, notes in their strong colours
with a white middle, and a bright line. Its left half is as the game has it, its right half the same scene as set.
"""

import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from opendmtq_client import theme

# The four by the names of the settings file, in the order of the page, and their range; 0 is the game's own.
NAMES = ("brightness", "contrast", "saturation", "gamma")
RANGE = (-100, 100)
# The still's shape: the game's own.
SHAPE = (16, 9)
# How many steps a side the table of colours has: the curves bend gently, so that between these the straight line of the
# table is within a level of 255 of the arithmetic at most colours (tests/test_picture.py), and a table is made in less
# than a frame of the launcher's, so that the still follows a slider as it moves.
STEPS = 17
# What the still is drawn larger by, then brought down: smooth edges.
SS = 2


def amounts(values):
    """What the arithmetic takes for the four settings: the light's gain near black, the saturation's factor, and the
    powers of the contrast and the gamma."""
    b, c, s, g = (values[name] / 100.0 for name in NAMES)
    return 2.0 ** (1.5 * b), 1.0 + s, 1.8 ** c, 1.8 ** -g


def coloured(r, g, b, how):
    """One colour (0 to 1 a channel) through the four: picture_colour.h's coloured, line for line."""
    gain, saturation, contrast, power = how
    light = [r ** 2.2, g ** 2.2, b ** 2.2]
    # Brightness, on the light of the strongest channel: 0 stays 0 and 1 stays 1.
    m = max(light)
    share = gain / (1.0 + (gain - 1.0) * m)
    light = [v * share for v in light]
    # Saturation, as far as the first channel's end.
    y = 0.2126 * light[0] + 0.7152 * light[1] + 0.0722 * light[2]
    high, low = max(light), min(light)
    s = min(saturation, (1.0 - y) / max(high - y, 1e-5), y / max(y - low, 1e-5))
    light = [max(0.0, y + (v - y) * s) for v in light]
    # Contrast and gamma, on the encoded values of the strongest channel, the others in its share.
    e = [v ** (1 / 2.2) for v in light]
    top = min(1.0, max(1e-4, max(e)))
    t = 0.5 * (2.0 * top) ** contrast if top < 0.5 else 1.0 - 0.5 * (2.0 - 2.0 * top) ** contrast
    t = t ** power
    return tuple(min(1.0, max(0.0, v * t / top)) for v in e)


def own(values):
    """Whether the four are the game's own."""
    return all(values[name] == 0 for name in NAMES)


def through(picture, values):
    """A picture (RGB) as the player would show it with the settings."""
    if own(values):
        return picture
    how = amounts(values)
    table = ImageFilter.Color3DLUT.generate(STEPS, lambda r, g, b: coloured(r, g, b, how))
    return picture.filter(table)


# ------------------------------------------------------------------------------------------------ the still

# The notes' colours: the pink of a tap, the blue of a drag, the green of a hold, the orange of a repeat.
_NOTES = ("#ff2f7a", "#2a7dff", "#3fd03a", "#ff9d1a")


def _rgb(colour):
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _across(size, left, right):
    """A gradient from `left` to `right` colour."""
    ramp = Image.linear_gradient("L").rotate(90, expand=True).resize(size, Image.BILINEAR)
    return Image.composite(Image.new("RGB", size, _rgb(right)), Image.new("RGB", size, _rgb(left)), ramp)


def _down(size, top, foot):
    """A gradient from `top` to `foot` colour."""
    ramp = Image.linear_gradient("L").resize(size, Image.BILINEAR)
    return Image.composite(Image.new("RGB", size, _rgb(foot)), Image.new("RGB", size, _rgb(top)), ramp)


def _glow(picture, shape, colour, reach):
    """Light added round a shape (an L mask), as the game's own glows are added to what is under them."""
    soft = shape.filter(ImageFilter.GaussianBlur(reach))
    lit = Image.composite(Image.new("RGB", picture.size, _rgb(colour)), Image.new("RGB", picture.size), soft)
    return ImageChops.add(picture, lit)


def _note(picture, x, y, r, colour):
    """A round note: a pale rim, its colour lit from above inside, a white bar in the middle."""
    draw = ImageDraw.Draw(picture)
    mask = Image.new("L", picture.size, 0)
    ImageDraw.Draw(mask).ellipse([x - r, y - r, x + r, y + r], fill=255)
    picture = _glow(picture, mask.point(lambda v: v // 3), colour, r * 0.35)
    draw = ImageDraw.Draw(picture)
    draw.ellipse([x - r, y - r, x + r, y + r], fill=(196, 200, 206))
    draw.ellipse([x - r * 0.92, y - r * 0.92, x + r * 0.92, y + r * 0.92], fill=(246, 247, 249))
    inner = r * 0.76
    box = [int(x - inner), int(y - inner), int(x + inner), int(y + inner)]
    size = (box[2] - box[0], box[3] - box[1])
    disc = Image.new("L", size, 0)
    ImageDraw.Draw(disc).ellipse([0, 0, size[0] - 1, size[1] - 1], fill=255)
    base = _rgb(colour)
    light = "#%02x%02x%02x" % tuple(int(v + (255 - v) * 0.30) for v in base)
    deep = "#%02x%02x%02x" % tuple(int(v * 0.74) for v in base)
    picture.paste(_down(size, light, deep), box[:2], disc)
    bar = r * 0.13
    ImageDraw.Draw(picture).rounded_rectangle([x - bar, y - r * 0.48, x + bar, y + r * 0.48], radius=bar, fill=(255, 255, 255))
    return picture


def scene(width, height):
    """The still's one half, as the game has it: the same on both sides, so that what differs between them is the
    settings alone."""
    w, h = width * SS, height * SS
    # A night sky down to a lit horizon: the dark, then the middle.
    picture = _down((w, h), "#04060c", "#31506e")
    draw = ImageDraw.Draw(picture)
    # Towers in the dark, each hardly lighter than the one behind it: what a raised black or a crushed one shows first.
    for i, (left, right, top, colour) in enumerate((
            (0.00, 0.20, 0.20, "#080b12"), (0.16, 0.40, 0.34, "#0c1119"), (0.36, 0.56, 0.12, "#10161f"),
            (0.52, 0.80, 0.30, "#151c27"), (0.76, 1.00, 0.18, "#1b2431"))):
        draw.rectangle([left * w, top * h, right * w, h * 0.66], fill=_rgb(colour))
        for n in range(3):
            # A few windows, dim and warm.
            x, y = (left + 0.04 + 0.05 * n) * w, (top + 0.07 + 0.06 * ((n + i) % 3)) * h
            draw.rectangle([x, y, x + 0.018 * w, y + 0.022 * h], fill=_rgb(("#4a3a1c", "#2c3440", "#5c4a26")[(n + i) % 3]))
    # A sun low behind them, soft, then the ground: the middle colours of a song's film, skin, cloth and leaves.
    sun = Image.new("L", (w, h), 0)
    ImageDraw.Draw(sun).ellipse([w * 0.58, h * 0.42, w * 0.82, h * 0.42 + w * 0.24], fill=120)
    picture = _glow(picture, sun, "#b9774a", h * 0.05)
    for i, (left, right) in enumerate((("#8a5a4c", "#e6b79a"), ("#5d3350", "#b0708e"), ("#274d3a", "#7fae6d"))):
        # Hills one before the other, each a long wave of its own.
        hill = Image.new("L", (w, h), 0)
        edge = [(x, h * (0.665 + 0.075 * i + 0.028 * math.sin(2.2 * math.pi * x / w + 2.1 * i + 0.4))) for x in range(0, w + 8, 8)]
        ImageDraw.Draw(hill).polygon(edge + [(w, h), (0, h)], fill=255)
        picture.paste(_across((w, h), left, right), (0, 0), hill)
    # Greys from black to white in even steps: the ends stay apart from their neighbours whatever is set.
    n, y0 = 12, int(h * 0.90)
    draw = ImageDraw.Draw(picture)
    for i in range(n):
        v = int(round(255.0 * i / (n - 1)))
        draw.rectangle([int(w * i / n), y0, int(w * (i + 1) / n), h], fill=(v, v, v))
    # The sweeping line: white with a blue light to its left.
    x = w * 0.80
    trail = _across((int(w * 0.20), int(h * 0.90)), "#000000", "#1f3fb4")
    lit = Image.new("RGB", (w, h))
    lit.paste(trail, (int(x - w * 0.20), 0))
    picture = ImageChops.add(picture, lit)
    line = Image.new("L", (w, h), 0)
    ImageDraw.Draw(line).rectangle([x - w * 0.008, 0, x + w * 0.008, h * 0.90], fill=255)
    picture = _glow(picture, line, "#3fa9ff", w * 0.012)
    ImageDraw.Draw(picture).rectangle([x - w * 0.004, 0, x + w * 0.004, h * 0.90], fill=(244, 251, 255))
    # The notes over the dark, the middle and the line's light.
    r = h * 0.105
    for (cx, cy), colour in zip(((0.17, 0.22), (0.42, 0.44), (0.60, 0.17), (0.87, 0.46)), _NOTES):
        picture = _note(picture, cx * w, cy * h, r, colour)
    return picture.resize((width, height), Image.LANCZOS)


class Still:
    """The still at one size: its half drawn once, the other coloured again as the settings change."""

    def __init__(self, width):
        self.width, self.height = width, int(round(width * SHAPE[1] / float(SHAPE[0])))
        self.half = self.width // 2
        self.own = scene(self.half, self.height)

    def shown(self, values):
        """The still with the right half as `values` have it."""
        whole = Image.new("RGB", (self.width, self.height))
        whole.paste(self.own, (0, 0))
        whole.paste(through(self.own, values), (self.width - self.half, 0))
        # The line between the halves, as wide as the launcher's own edges.
        seam = max(1, int(math.ceil(self.width / 480.0)))
        ImageDraw.Draw(whole).rectangle([self.width - self.half - seam, 0, self.width - self.half - 1 + (seam > 1), self.height], fill=_rgb(theme.PANEL))
        return whole

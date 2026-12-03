"""How the command line looks in a terminal: the OpenDMTQ wordmark, state colours, aligned label and value lines and the
block with the addresses. Shared by ./opendmtq (Docker) and the host install's program (the Windows bundle's window too).
Standard library only. Colour only on a terminal that shows it (not in a pipe, a log file, NO_COLOR or TERM=dumb); the
wordmark only on a terminal at all, plain lines everywhere else."""

import logging
import os
import re
import shutil
import sys
import textwrap
import unicodedata

# The product's colours (server/portal/style.css): its lime, the warning yellow, the error red, the grey of quiet text.
# A terminal without 24-bit colour (macOS Terminal) gets the nearest of the 256 every terminal has (nearest_256).
COLOURS = {"ok": "#8cf23d", "warn": "#ffcf3d", "bad": "#ff5f72", "dim": "#8f99a4", "ash": "#aeb8c3", "accent": "#8cf23d"}

# The wordmark's letters, four rows each: the site's logo (DMTQ in its wide italic, under a small OPEN with a line that
# runs from grey into lime). The italic lean comes from starting each row one column further left than the one above.
LETTERS = {
    "D": ["█████▄ ", "██   ██", "██   ██", "█████▀ "],
    "M": ["███▄ ▄███", "██ ▀█▀ ██", "██     ██", "██     ██"],
    "T": ["████████", "   ██   ", "   ██   ", "   ██   "],
    "Q": ["▄█████▄ ", "██   ██ ", "██  ▄██ ", "▀█████▀▄"],
}
# The same letters in ASCII, for a console that draws the blocks above two columns wide (ambiguous_wide): each mark keeps
# one column, so the wordmark keeps its width and its lean.
ASCII_LETTERS = {
    "D": ["#####, ", "##   ##", "##   ##", "#####' "],
    "M": ["###, ,###", "## '#' ##", "##     ##", "##     ##"],
    "T": ["########", "   ##   ", "   ##   ", "   ##   "],
    "Q": [",#####, ", "##   ## ", "##  ,## ", "'#####',"],
}
# Each row's colour, top to bottom: the letters' metal (white, a dark band, light again) and the Q's white into lime,
# as the logo's own gradients on the site.
METAL = ["#ffffff", "#e4e9ee", "#9aa4ae", "#d5dbe1"]
LIME = ["#f0ffe0", "#c4f78f", "#8cf23d", "#8cf23d"]
# Columns between letters, and how far the top row starts right of the bottom one (the lean).
GAP, LEAN = "  ", 3

# The one left edge: every line starts this far in (the wordmark, the state words, the headings and what stands under
# them, the sentences); only a wrapped line goes further, under its own text. Blocks are apart by exactly one blank
# line.
INDENT = "  "

# The one right edge: as far from the window's right side as INDENT is from its left (a line that fills the last column
# makes some consoles add an empty line after it, too), and within this many columns, a comfortable line to read. The
# headings' lines end there too.
READ_WIDTH = 80

# A colour or style code, which takes no room on the screen.
_CODE = re.compile(r"\033\[[0-9;]*m")

# Whether the terminal was set up for colour already (Windows' virtual terminal), and the answer, per stream.
_decided = {}

# The console code pages of Japanese, simplified Chinese, Korean and traditional Chinese, and the console fonts made for
# them (their names as the console gives them, in lower case): with either, Windows' own console window draws East Asian
# ambiguous-width characters, the wordmark's blocks and the headings' lines among them, two columns wide.
CJK_CODE_PAGES = (932, 936, 949, 950)
CJK_FONTS = ("gulimche", "굴림체", "gulim", "굴림", "batangche", "바탕체", "dotumche", "돋움체", "gungsuhche", "궁서체",
             "ms gothic", "ｍｓ ゴシック", "ms mincho", "ｍｓ 明朝", "nsimsun", "新宋体", "simsun", "宋体", "mingliu",
             "細明體", "simhei", "黑体")
# The answer of ambiguous_wide, per stream.
_wide = {}


def _console_font(kernel, stream):
    """The name of the font Windows' console draws the stream in, in lower case; "" when it does not say."""
    import ctypes
    import msvcrt

    class FontInfo(ctypes.Structure):
        # CONSOLE_FONT_INFOEX: its size, the font's number, its cell size (a COORD), family, weight and face name.
        _fields_ = [("cbSize", ctypes.c_ulong), ("nFont", ctypes.c_ulong), ("dwFontSize", ctypes.c_short * 2),
                    ("FontFamily", ctypes.c_uint), ("FontWeight", ctypes.c_uint), ("FaceName", ctypes.c_wchar * 32)]
    info = FontInfo()
    info.cbSize = ctypes.sizeof(FontInfo)
    if not kernel.GetCurrentConsoleFontEx(msvcrt.get_osfhandle(stream.fileno()), False, ctypes.byref(info)):
        return ""
    return info.FaceName.strip().lower()


def ambiguous_wide(stream=None):
    """True where the console draws East Asian ambiguous-width characters two columns wide: Windows' own console window
    with a CJK code page (932, 936, 949, 950) or a CJK font. Windows Terminal draws them in one column whatever its code
    page, and so do the terminals of Linux and macOS as they come. The wordmark and the headings' lines are then drawn in
    ASCII, which keeps their width."""
    stream = stream or sys.stdout
    key = id(stream)
    if key not in _wide:
        wide = False
        if os.name == "nt" and not os.environ.get("WT_SESSION"):
            try:
                import ctypes
                kernel = ctypes.windll.kernel32
                wide = kernel.GetConsoleOutputCP() in CJK_CODE_PAGES or _console_font(kernel, stream) in CJK_FONTS
            except (AttributeError, OSError, ValueError, ImportError):
                wide = False
        _wide[key] = wide
    return _wide[key]


def _windows_vt(stream):
    """Turns on Windows' virtual terminal for the console the stream writes to, so it draws colour codes instead of
    printing them; False when it cannot (an old Windows, no console)."""
    try:
        import ctypes
        import msvcrt
        # Wine takes the setting but its console window prints the codes as text: no colour there.
        if hasattr(ctypes.windll.ntdll, "wine_get_version"):
            return False
        kernel = ctypes.windll.kernel32
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING: the console reads ANSI codes.
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))
    except (AttributeError, OSError, ValueError, ImportError):
        return False


def is_terminal(stream=None):
    """True when the stream is a terminal a person reads (not a pipe or a file)."""
    stream = stream or sys.stdout
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def colour_on(stream=None):
    """True when the stream shows colour: a terminal, NO_COLOR unset (https://no-color.org), TERM not dumb, and on
    Windows its virtual terminal turned on."""
    stream = stream or sys.stdout
    key = id(stream)
    if key not in _decided:
        on = is_terminal(stream) and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb"
        if on and os.name == "nt":
            on = _windows_vt(stream)
        _decided[key] = on
    return _decided[key]


def _code(rgb):
    """The escape code for a colour, #rrggbb: 24-bit where the terminal has it (Windows' console, a terminal that says
    so in COLORTERM), else the nearest of the 256."""
    if os.name == "nt" or os.environ.get("COLORTERM") in ("truecolor", "24bit"):
        return "\033[38;2;%d;%d;%dm" % tuple(int(rgb[i:i + 2], 16) for i in (1, 3, 5))
    return f"\033[38;5;{nearest_256(rgb)}m"


def paint(text, role, stream=None, bold=False):
    """text in a role's colour (COLOURS), or as it is where colour is off."""
    if not colour_on(stream):
        return text
    return ("\033[1m" if bold else "") + _code(COLOURS[role]) + text + "\033[0m"


def settle_columns():
    """A terminal that says it is 0 columns wide (a serial console, a terminal a script opened; Python 3.10 and older give
    its 0 rather than the fallback): COLUMNS set to the usual width for this process, so that argparse's help and usage are
    drawn at it, as this module's own lines are (before: squeezed to a dozen columns, a page of help two hundred lines
    long). A COLUMNS the caller set, or a terminal that says its width, as they are."""
    if os.environ.get("COLUMNS", "").strip().isdigit() and int(os.environ["COLUMNS"]) > 0:
        return
    try:
        columns = os.get_terminal_size(sys.__stdout__.fileno()).columns
    except (AttributeError, ValueError, OSError):
        return
    if columns <= 0:
        os.environ["COLUMNS"] = "100"


def width(stream=None):
    """The terminal's width in columns, 100 when it does not say: Python 3.10 and older give a terminal's own 0 (a
    serial console, a terminal a script opened) rather than the fallback."""
    columns = shutil.get_terminal_size((100, 24)).columns
    return columns if columns > 0 else 100


def nearest_256(rgb):
    """The index of the 256-colour palette's entry nearest to #rrggbb: one of its 6x6x6 cube or of its 24 greys."""
    r, g, b = (int(rgb[i:i + 2], 16) for i in (1, 3, 5))
    steps = [0, 95, 135, 175, 215, 255]
    # The cube's nearest step for each channel, and how far that entry is.
    cube = [min(range(6), key=lambda k, v=v: abs(steps[k] - v)) for v in (r, g, b)]
    cube_far = sum((steps[k] - v) ** 2 for k, v in zip(cube, (r, g, b)))
    # The grey ramp (8, 18, ... 238) at the channels' average.
    grey = min(range(24), key=lambda k: abs(8 + 10 * k - (r + g + b) / 3))
    grey_far = sum((8 + 10 * grey - v) ** 2 for v in (r, g, b))
    return 16 + 36 * cube[0] + 6 * cube[1] + cube[2] if cube_far <= grey_far else 232 + grey


def _mix(a, b, share):
    """The colour share of the way from a to b, all #rrggbb."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * share) for x, y in zip(ca, cb))


def wordmark(version="", stream=None):
    """The wordmark's lines, the version beside its foot as on the site; on something that is not a terminal (a pipe,
    the log) one plain line with the name and the version instead."""
    if not is_terminal(stream):
        return [f"OpenDMTQ {version}".rstrip()]
    colour = colour_on(stream)
    letters = "DMTQ"
    # In ASCII where the console draws the blocks two columns wide (ambiguous_wide): the same width and lean.
    wide = ambiguous_wide(stream)
    font, mark = (ASCII_LETTERS, "=") if wide else (LETTERS, "━")
    span = sum(len(font[c][0]) for c in letters) + len(GAP) * (len(letters) - 1)
    head = "O P E N "
    # The line after OPEN runs to the wordmark's right end, grey into lime.
    run = span - len(head)
    if colour:
        rule = "".join(_code(_mix("#5d6670", "#8cf23d", i / max(run - 1, 1))) + mark for i in range(run)) + "\033[0m"
        head = paint(head, "ash", stream)
    else:
        rule = mark * run
    lines = [INDENT + " " * LEAN + head + rule]
    for row in range(4):
        parts = []
        for c in letters:
            glyph = font[c][row]
            parts.append(_code((LIME if c == "Q" else METAL)[row]) + glyph + "\033[0m" if colour else glyph)
        line = INDENT + " " * (LEAN - row) + GAP.join(parts)
        # The version beside the last row, as the site's logo carries it: one blank from the Q, as OPEN is from its line.
        if row == 3 and version:
            line += " " + paint("v" + version.lstrip("v"), "ash", stream)
        lines.append(line)
    return lines


# Once per run: `setup` runs `up`, and each would show it.
_shown = []


def banner(version="", stream=None, gap=True):
    """Prints the wordmark once per run, with the blank line under it unless what follows brings its own (gap=False).
    True when it printed."""
    if _shown:
        return False
    _shown.append(True)
    out = stream or sys.stdout
    for line in wordmark(version, stream) + ([""] if gap else []):
        print(line, file=out, flush=True)
    return True


def room(stream=None):
    """The most columns a line takes: the terminal's width (READ_WIDTH at most) less the margin on the right, the same as
    the one on the left; 20 at least, as a window a few columns wide still takes words."""
    return max(min(width(stream), READ_WIDTH) - len(INDENT), 20)


def visible(text):
    """How many columns text takes on the screen: its colour codes take none."""
    return len(_CODE.sub("", text))


def _wrap(text, columns, first, rest):
    """text in lines of at most columns, the first after first spaces, the others after rest; a URL or a path never cut.
    A word or two alone on the last line reads as a mistake: a little narrower brings more of the text down to it, as
    long as that adds no line."""
    def wrapped(width):
        return textwrap.wrap(text, width, initial_indent=" " * first, subsequent_indent=" " * rest,
                             break_on_hyphens=False, break_long_words=False) or [" " * first]
    lines = wrapped(columns)
    for narrower in range(columns - 4, max(columns - 40, rest + 20), -4):
        if len(lines) < 2 or len(lines[-1].strip()) >= 16:
            break
        tried = wrapped(narrower)
        if len(tried) == len(lines):
            lines = tried
    return lines


def hang(text, first, indent, stream=None):
    """text after first (the start of its first line, colour codes and all) and, when it is longer than room(), wrapped
    with each further line indent columns in, under the text's own start: a long line never runs back to the window's
    first column. Lines of its own (a newline in text) stay lines. As it is, after first, anywhere that is not a terminal."""
    if not is_terminal(stream):
        return first + text
    lead = visible(first)
    out = []
    for n, part in enumerate(text.split("\n")):
        # Spaces stand in for first while wrapping, so its colour codes are not counted as columns.
        out += _wrap(part, room(stream), lead if n == 0 else indent, indent)
    out[0] = first + out[0][lead:]
    return "\n".join(out)


def tag(kind, stream=None):
    """The word that starts a state line, padded to one width and coloured by what it says: ok, note (or warn), error
    (or FAIL)."""
    role = {"ok": "ok", "note": "warn", "warn": "warn", "error": "bad", "FAIL": "bad"}[kind]
    return paint(kind, role, stream, bold=role == "bad") + " " * (6 - len(kind))


def state_line(kind, msg, stream=None):
    """One state line: the tag, then the message, on the common left edge; on a terminal a long message goes on under
    its own start, not under the tag."""
    return hang(msg, f"{INDENT}{tag(kind, stream)}", len(INDENT) + 6, stream)


def columns(text):
    """How many columns a text takes: two for each Korean, Chinese or Japanese letter."""
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def rows(pairs, stream=None, indent=INDENT):
    """Label and value lines, the values in one column after the longest label; labels in quiet grey. A value may be a
    (text, role) pair to colour it by its state."""
    pairs = [(label, value) for label, value in pairs if value is not None]
    column = max((columns(label) for label, _ in pairs), default=0) + 2
    out = []
    for label, value in pairs:
        head = indent + paint(label + " " * (column - columns(label)), "dim", stream)
        if isinstance(value, tuple):
            # A state word: short, in its colour.
            out.append(head + paint(value[0], value[1], stream))
        else:
            # A long value goes on under the values' column.
            out.append(hang(str(value), head, len(indent) + column, stream))
    return out


def rule(title="", stream=None):
    """A section's heading: its title, then a line to the one right edge (room())."""
    span = room(stream) - len(INDENT)
    head = f"{title} " if title else ""
    # ASCII where the console draws box lines two columns wide (ambiguous_wide): the line then ends where it should.
    line = ("-" if ambiguous_wide(stream) else "─") * max(span - len(head), 4)
    if not is_terminal(stream):
        # A pipe or a log: a plain heading line, nothing drawn.
        return f"{INDENT}{title}" if title else ""
    return INDENT + paint(head, "ash", stream, bold=True) + paint(line, "dim", stream)


def para(text, stream=None):
    """A sentence or two for a person: on a terminal wrapped to its width on the common left edge, so a long line does not
    run back to the first column; as it is anywhere else."""
    if not is_terminal(stream):
        return [text]
    return _wrap(text, room(stream), len(INDENT), len(INDENT))


def item(number, text, stream=None):
    """One step of a numbered list, one indent step in, a long one going on under its own text."""
    return hang(text, f"{INDENT}{number}. ", len(INDENT) + len(f"{number}. "), stream)


def address_block(site, admin, user, password=None, where=None, stream=None, title="Addresses"):
    """The block a start ends with: where players go, where the admin pages are, and how the owner signs in. password is
    shown when given (the first setup's window), else where it is kept (where)."""
    pairs = [("Players' site", site), ("Admin pages", admin), ("Admin ID", user)]
    if password:
        pairs.append(("Password", password + (f"  ({where})" if where else "")))
    elif where:
        pairs.append(("Password", where))
    # The rows on the same left edge as their heading and every other line: one indent for everything.
    lines = [rule(title, stream)] + rows(pairs, stream)
    # A closing line on a terminal; nothing more in a pipe or a log.
    return lines + ([rule("", stream)] if is_terminal(stream) else [])


class ConsoleFormatter(logging.Formatter):
    """The running server's lines in its window: the time in grey and a state word for a warning or an error; plain,
    with the date, anywhere else (the log file has its own formatter)."""

    def __init__(self, stream=None):
        super().__init__("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S")
        self.stream = stream

    def format(self, record):
        if not is_terminal(self.stream):
            return super().format(record)
        when = paint(self.formatTime(record, "%H:%M:%S"), "dim", self.stream)
        kind = "error" if record.levelno >= logging.ERROR else "note" if record.levelno >= logging.WARNING else None
        first = f"{INDENT}{when}  " + (tag(kind, self.stream) if kind else "")
        # A long line goes on under the message's own start, not under the time.
        shown = hang(record.getMessage(), first, visible(first), self.stream)
        if record.exc_info:
            # A traceback as Python wrote it, one indent step further in: its lines are code, not to be wrapped.
            shown += "\n" + "\n".join(INDENT * 2 + line for line in self.formatException(record.exc_info).splitlines())
        return shown

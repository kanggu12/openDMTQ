"""What the launcher remembers between runs: the servers it knows and the one it plays on, the sign-in it keeps for
each (the site's cookie, never the password), the PC settings, the language, and how the last game went.

Kept in one small JSON file per Windows user, %LOCALAPPDATA%\\OpenDMTQ\\client\\settings.json, beside the folders it
keeps each server's app in (apps.py) and next to the player's own data (%LOCALAPPDATA%\\OpenDMTQ\\<package>). The
installed program lives elsewhere (%LOCALAPPDATA%\\OpenDMTQ.Client), so an update or a reinstall keeps all of it. Writes
go through a temporary file so a crash never leaves half of it.
"""

import copy
import json
import os
import sys
import tempfile
import time

from opendmtq_client import sso
from opendmtq_client import values as choices

FILE_NAME = "settings.json"
# Bumped when a field changes meaning; an older file is read and upgraded, a newer one is refused.
VERSION = 1
LANGUAGES = ("en", "ko")
# How often, and how many seconds apart, a step with a settings file that Windows refuses is tried again.
TRIES, MOMENT = 10, 0.01


def patiently(step):
    """step(), again for a tenth of a second while Windows refuses it: a file that another program replaces or reads in that
    moment (the game's player and the command line have the settings files too) can be neither opened nor replaced. Then
    the refusal itself."""
    for _ in range(TRIES - 1):
        try:
            return step()
        except PermissionError:
            time.sleep(MOMENT)
    return step()


def put(path, text):
    """A small file of the launcher's, whole or not at all: written beside it, then put in its place. Whatever stops it (a
    full disk, a folder that takes no files) leaves the file as it was and nothing beside it, and is raised as the system's
    own error with the file's path (errors.fault names its kind)."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = None
    try:
        # The name of the file in the temporary one's: what a launcher ended in the middle left is known by it (removal.py).
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".%s-" % os.path.splitext(os.path.basename(path))[0])
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        patiently(lambda: os.replace(tmp, path))
    except OSError as e:
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                # Held by a virus scanner, say: it goes with the launcher's data.
                pass
        # A write that the disk refuses names no file of its own.
        e.filename = path
        e.filename2 = None
        raise


def _merged(base, mine, theirs):
    """What two changed from `base`, together: each thing as the one that changed it has it, and as `mine` where both did;
    things by their names, at every depth. A name one of them does not have is None there."""
    if mine == base:
        return theirs
    if theirs == base or not all(isinstance(one, dict) for one in (base, mine, theirs)):
        return mine
    names = list(theirs) + [name for name in mine if name not in theirs]
    return {name: _merged(base.get(name), mine.get(name), theirs.get(name)) for name in names}


def system_language():
    """The language Windows is shown in, as the launcher's: "ko" when the user's first display language is Korean,
    "en" for any other, the way the player picks the game's own (arm32/desktop/java_lang.cpp, host_locale). "en" off
    Windows. The tests put their own in its place: none of them depends on the computer's language."""
    if sys.platform != "win32":
        return "en"
    try:
        tag = _windows_display_language()
    except (AttributeError, OSError, ValueError):
        # No answer from Windows: English, the launcher's own first language.
        return "en"
    # "ko-KR", "ko": the language is the part before the first hyphen.
    return "ko" if tag.split("-")[0].lower() == "ko" else "en"


def _windows_display_language():
    """The first of the user's display languages as Windows names it ("ko-KR"), or "ko"/"en" from the older call."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.windll.kernel32
    mui_language_name = 0x8
    count, size = wintypes.ULONG(0), wintypes.ULONG(0)
    # Asked twice: first for the size of the list, then for the list itself (names, each ended by a NUL).
    if kernel.GetUserPreferredUILanguages(mui_language_name, ctypes.byref(count), None, ctypes.byref(size)) and size.value:
        names = ctypes.create_unicode_buffer(size.value)
        if kernel.GetUserPreferredUILanguages(mui_language_name, ctypes.byref(count), names, ctypes.byref(size)) \
                and count.value and names.value:
            # The buffer's value stops at the first NUL: the first language alone.
            return names.value
    # Older Windows: the display language as a number, whose low 10 bits name the language (0x12 is Korean).
    return "ko" if kernel.GetUserDefaultUILanguage() & 0x3FF == 0x12 else "en"


def local_dir():
    """The user's own folder for programs' data: %LOCALAPPDATA% on Windows, the XDG data folder elsewhere."""
    if sys.platform == "win32":
        return os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")


def config_dir():
    """The folder for the launcher's settings, logs and servers' apps.

    OPENDMTQ_CLIENT_DIR overrides it (the tests use a temporary folder); otherwise %LOCALAPPDATA%\\OpenDMTQ\\client,
    beside the player's own folders for each app.
    """
    override = os.environ.get("OPENDMTQ_CLIENT_DIR")
    if override:
        return override
    return os.path.join(local_dir(), "OpenDMTQ", "client")


def launcher_log():
    """The launcher's log, in its folder's logs (main._logging writes it, the two before it beside it): what Help opens,
    --open-log launcher and --status name, and the dialogs for an error say."""
    return os.path.join(config_dir(), "logs", "launcher.log")


class StateError(Exception):
    """The settings file is from a newer launcher (`newer`), or broken beyond reading."""

    def __init__(self, message, path, newer=False):
        super().__init__(message)
        self.path, self.newer = path, newer


def _server(entry):
    """A server as the file keeps it, with every field there (a hand-edited or older entry gets the defaults)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("url"), str) or not entry["url"]:
        raise ValueError("a server without an address")
    app = entry.get("app")
    return {
        "url": entry["url"],                                  # the site's address: http(s)://host[:port]
        "name": str(entry.get("name") or entry["url"]),      # what the server calls itself (client.php?about)
        "address": str(entry.get("address") or ""),          # the host and port its app is built for
        "account": entry.get("account") or None,              # the site account signed in as, or None
        "fill": entry.get("fill") or None,                    # the ID to fill the form in with (an installer's, or the
                                                              # one signed out with), or None
        "cookie": entry.get("cookie") or None,                # the site's sign-in cookie for it, or None
        "expires": int(entry.get("expires") or 0),            # when that sign-in ends (Unix time; 0: none)
        # The sign-in providers the server last listed for this launcher (client.php?about), and the one the account
        # signed in with (its ID; None: an ID and password), which the form then offers first.
        "providers": sso.listed(entry.get("providers")),
        "provider": entry.get("provider") if isinstance(entry.get("provider"), str) else None,
        "app": app if isinstance(app, dict) else None,        # the server's app as it last described it
        # The site account whose link to this PC's game player the server has settled (actions.link_player), or None:
        # PLAY asks no more for it.
        "linked": entry.get("linked") if isinstance(entry.get("linked"), str) else None,
    }


def has_own_name(server):
    """False for a server that gave no name of its own: a site without SERVER_NAME calls itself by its address (its
    PUBLIC_HOST), and an entry kept without a name has its address for one. Its address alone is said then, once."""
    import urllib.parse
    name = (server.get("name") or "").strip().lower().rstrip("/")
    parts = urllib.parse.urlsplit(server["url"])
    # Every way the launcher may hold the server's address: as it writes it, its host and port, its host, and the
    # address the server says its app is built for.
    addresses = {server["url"].lower(), parts.netloc.lower(), (parts.hostname or "").lower(),
                 str(server.get("address") or "").strip().lower()}
    return bool(name) and name not in addresses


def label(server):
    """A server as one line names it (a ready check's line, --status, --servers): its name and its address, or its
    address alone when it has no name of its own (has_own_name)."""
    return "%s (%s)" % (server["name"], server["url"]) if has_own_name(server) else server["url"]


class LauncherState:
    """The remembered settings. Each field has a safe default, so a missing file means a first start.

    One thread changes and saves them: the command line's, or the window's own (its worker threads hand every change
    to it, actions.py's `change`), so a save never meets a change half made. Other threads only read them."""

    def __init__(self):
        self.picked_language = None             # the language the player chose; None: Windows' display language
        self.guide_done = False                 # the first-start guide was finished or skipped
        self.values = choices.normalize({})     # the PC settings for the picture and the sound, all filled in
        self.chosen = set()                     # the settings the player chose (from 0.9.3 on), by name
        self.servers = []                       # the servers this launcher knows (see _server)
        self.current = None                     # the address of the one PLAY plays on, or None
        self.last_session = None                # {"seconds", "exit_code", "crashed"} of the last game
        self.discarded = False                  # Delete all removed the folder (removal.py): nothing is written again
        self.kept = None                        # what the file held when this last read or wrote it (keep), or None
        self.told = False                       # the command line said that they cannot be written

    @property
    def language(self):
        """The launcher's language: the one the player chose, else the one Windows is shown in (system_language)."""
        return self.picked_language or system_language()

    @language.setter
    def language(self, value):
        # Setting it is the player's choice, kept from then on; anything but a known language goes back to Windows'.
        self.picked_language = value if value in LANGUAGES else None

    # ------------------------------------------------------------------------------------------- files

    @classmethod
    def path(cls):
        return os.path.join(config_dir(), FILE_NAME)

    @classmethod
    def load(cls, path=None):
        """The saved state, or a fresh one when there is no file yet."""
        path = path or cls.path()
        state = cls()
        if not os.path.isfile(path):
            # Nothing kept yet, and nothing to keep until something changes.
            state.kept = state._data()
            return state
        try:
            # utf-8-sig: a file saved again by Notepad starts with a byte order mark, which JSON alone refuses.
            with patiently(lambda: open(path, encoding="utf-8-sig")) as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise StateError("cannot read %s: %s" % (path, e), path) from None
        if not isinstance(data, dict):
            raise StateError("cannot read %s: not a settings file" % path, path)
        version = data.get("version", 1)
        if not isinstance(version, int) or isinstance(version, bool):
            # A version that is no whole number is damage: a newer launcher writes a larger whole number.
            raise StateError("cannot read %s: its version is %r" % (path, version), path)
        if version > VERSION:
            # A newer launcher wrote it; reading it with old rules could drop what it added.
            raise StateError("%s is from a newer OpenDMTQ; update the launcher" % path, path, newer=True)
        try:
            cls._from(data, state)
        except (TypeError, AttributeError, ValueError) as e:
            # A field of the wrong kind (a hand-edited file): the same as a file that cannot be read.
            raise StateError("cannot read %s: %s" % (path, e), path) from None
        state.kept = state._data()
        return state

    @classmethod
    def _from(cls, data, state):
        """Fill `state` from a settings file's data (a field of the wrong kind raises)."""
        # Kept only once the player chose one: without it, the launcher follows Windows' display language.
        # A hand-edited language with spaces round it or in capitals ("Ko ") is still that language.
        language = data.get("language")
        language = language.strip().lower() if isinstance(language, str) else None
        state.picked_language = language if language in LANGUAGES else None
        state.guide_done = bool(data.get("guide_done", False))
        # A hand-edited value the launcher does not offer keeps that setting's default, the others stay.
        state.values = choices.normalize(data.get("values") or {}, strict=False)
        chosen = data.get("chosen")
        state.chosen = {name for name in chosen if name in choices.NAMES} if isinstance(chosen, list) else set()
        # The counter's corner as a launcher before 0.9.3 wrote it, its default then, with no word that the player chose
        # it: the default now (another corner was the player's choice, and stays).
        if "fps_position" not in state.chosen and state.values["fps_position"] == choices.OLD_FPS_POSITION:
            state.values["fps_position"] = choices.DEFAULTS["fps_position"]
        # An earlier default kept without the player choosing it: today's default (values.OLD_DEFAULTS).
        for name, old in choices.OLD_DEFAULTS.items():
            if name not in state.chosen and state.values[name] == old:
                state.values[name] = choices.DEFAULTS[name]
        state.servers = [_server(entry) for entry in (data.get("servers") or [])]
        current = data.get("current")
        state.current = current if any(s["url"] == current for s in state.servers) else None
        last = data.get("last_session")
        state.last_session = last if isinstance(last, dict) else None
        return state

    def _data(self):
        """The state as the file has it: a copy of its own, which later changes leave as it is."""
        return copy.deepcopy({
            "version": VERSION,
            "language": self.picked_language,
            "guide_done": self.guide_done,
            "values": self.values,
            "chosen": sorted(self.chosen),
            "servers": self.servers,
            "current": self.current,
            "last_session": self.last_session,
        })

    def save(self, path=None):
        """Write the state, whole or not at all (put): an OSError when it cannot be, and the file as it was."""
        if self.discarded:
            # The player deleted everything OpenDMTQ keeps: writing would bring the folder back, sign-ins and all.
            return
        data = self._data()
        put(path or self.path(), json.dumps(data, indent=2, ensure_ascii=False))
        self.kept = data

    def keep(self):
        """save() for the command line, whose commands run beside one another: --play waits for its game, and what --set
        changed meanwhile stays when it ends (catch_up). Nothing is written when there is nothing new to keep."""
        self.catch_up()
        if self.kept != self._data():
            self.save()

    def catch_up(self):
        """What another command kept since this one last read or wrote the file, taken over wherever this one has changed
        nothing itself."""
        if self.kept is None or self.discarded or not os.path.isfile(self.path()):
            # Started over here, or nothing kept there (any more).
            return
        try:
            theirs = LauncherState.load().kept
        except StateError:
            # Not one to read: this one's own is written over it.
            return
        if theirs == self.kept:
            return
        # The servers by their addresses, so that each is taken with its own changes.
        base, mine, now = ({**one, "servers": {s["url"]: s for s in one["servers"]}} for one in (self.kept, self._data(), theirs))
        merged = _merged(base, mine, now)
        merged["servers"] = [s for s in merged["servers"].values() if s is not None]
        # A setting chosen in either is the player's choice.
        merged["chosen"] = sorted(set(mine["chosen"]) | set(now["chosen"]))
        self._from(copy.deepcopy(merged), self)
        self.kept = theirs

    # ------------------------------------------------------------------------------------------- servers

    def server(self, url=None):
        """The server with this address (the current one by default), or None."""
        url = url or self.current
        return next((s for s in self.servers if s["url"] == url), None)

    def add_server(self, url, name=None, address=None, providers=None):
        """Know a server (or update what it said of itself) and play on it from now on; returns its entry. `providers`:
        the sign-in providers it lists ([] for none), None when it was not asked."""
        found = self.server(url)
        if found is None:
            found = _server({"url": url})
            self.servers.append(found)
        if name:
            found["name"] = name
        if address:
            found["address"] = address
        if providers is not None:
            found["providers"] = providers
        self.current = url
        return found

    def remove_server(self, url):
        """Forget a server, its sign-in with it; the first one left becomes the current one."""
        self.servers = [s for s in self.servers if s["url"] != url]
        if self.current == url:
            self.current = self.servers[0]["url"] if self.servers else None

    def signed_in(self, server=None, now=None):
        """True while the server's sign-in has not run out (the server may still have ended it: a new password)."""
        server = server or self.server()
        return bool(server and server.get("cookie") and server.get("expires", 0) > (now or time.time()))

    def fill_account(self, url, account):
        """The site ID an installer brought for the server at `url` (Play on this PC, on the server PC itself), in its
        sign-in form from now on (its "fill", until a sign-in there works), so that only the password is left to type.
        Kept apart from the account signed in before: nobody signed in with it yet, and the PLAY page says no sign-in
        ended. A sign-in that holds stays as it is, whoever it is for. True when it changed."""
        server = self.server(url)
        if server is None or not account or self.signed_in(server) or server.get("fill") == account:
            return False
        server["fill"] = account
        return True

    def forget_sign_in(self, server=None):
        """The server no longer takes the sign-in: only the account's name stays, to fill the form in again and to say
        whose sign-in ended (actions.sign_out: the player ended it)."""
        server = server or self.server()
        if server:
            server["cookie"] = None
            server["expires"] = 0

    def set_value(self, name, value):
        """Change one PC setting; a value the launcher does not offer raises ChoiceError and changes nothing. The setting
        is the player's choice from then on (a corner given as show_fps's value chooses the counter's corner too)."""
        merged = dict(self.values)
        merged[name] = value
        if name in choices.EQ_BANDS:
            # A band set by itself is the player's own equaliser: a preset would put its own bands back over it.
            merged["eq"] = "custom"
        self.values = choices.normalize(merged)
        self.chosen.add(name)
        if name == "show_fps" and str(value).strip().lower() in choices.FPS_POSITION:
            self.chosen.add("fps_position")

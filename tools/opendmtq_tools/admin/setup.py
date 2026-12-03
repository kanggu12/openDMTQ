"""The setup pages (/opendmtq/admin/setup): a server's first steps in the browser, for an owner who has the game's APK,
its client data and its song data, and nothing else. Four steps, each done once and checked again on every visit:

  files     the APK, the client data and the song data, found on this PC or chosen there, then imported
  address   the address phones use, this PC's own on the local network
  players   an account for each player (the site and the app download open to them only)
  app       the phone app, built for that address, with the QR code and what to do on the phone

On a host install and in the Windows bundle these pages run on the server PC itself, as its user: they look in its
Downloads and on its Desktop, let the owner pick any folder there, run the import, change the address and restart the
server (host/opendmtq_host starts them with OPENDMTQ_HOST_INSTALL=yes). In a container they see only their own
folders: the files and the address are then ./opendmtq import and ./opendmtq host, which the pages name.
"""

import ipaddress
import json
import os
import re
import secrets
import socket
import string
import subprocess
import threading
import time
import urllib.parse

from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for

from .. import importer, patch_apk, shared, songs
from . import accounts, apps, auth, core, jobs
from .core import Refused, app, BASE, changed, same_text, t

# What the API says where only a host install can do a thing (the pages answer 404 there, and name the command instead).
HOST_ONLY = "Only a host install (or the Windows bundle) does this from its pages. With Docker Compose and Kubernetes it is a command on the server PC."

# ------------------------------------------------------------------------------ where these pages run

# On the server PC itself (a host install, the Windows bundle): its folders can be looked at and imported from.
HOST_INSTALL = os.environ.get("OPENDMTQ_HOST_INSTALL") == "yes"
# In a Kubernetes pod (the cluster sets this in every container): the files and the address are the Helm chart's, not
# ./opendmtq's.
IN_KUBERNETES = bool(os.environ.get("KUBERNETES_SERVICE_HOST"))
# The settings (.env) and the run folder of a host install: the address is changed in the one, a restart asked for in
# the other, and the one-time sign-in that opens these pages the first time is a file there.
ENV_FILE = os.environ.get("OPENDMTQ_ENV_FILE", "")
RUN_DIR = os.environ.get("OPENDMTQ_RUN", "")
SIGNIN_FILE = os.path.join(RUN_DIR, "signin.token") if RUN_DIR else ""
# A one-time sign-in is good for this long after it was made.
SIGNIN_LIFE = 3600
# This process: a restart is over when a new one answers.
STARTED = f"{os.getpid()}-{int(time.time())}"
# The steps, in order, with the words for each.
STEPS = ("files", "address", "players", "app")

# The game's files as people keep them: the client (an APK, alone or in a bundle), the iPhone app often beside it (said
# to be of no use), and archives of the client data and the song data, whole or in parts (cli/opendmtq_cli/discover.py
# looks for them on the command line; importer.what_is says what each one is).
# Words the game's files are usually named with: an archive with one of them in its name is taken for the game's.
GAME_WORDS = ("dmtq", "djmax", "technika")
APK_SUFFIX = ".apk"
APP_SUFFIXES = (".apk",) + importer.APK_BUNDLES
IPA_SUFFIX = ".ipa"
ARCHIVE_SUFFIXES = (".rar", ".zip", ".7z")
# This project's own downloads start with its name: the apps it builds, its Windows bundle. They are none of the game's.
OWN = "opendmtq"
# What a file or folder is (importer.what_is), kept by its path, size and time: the lists ask for each again at every
# visit, and an archive's look takes 7-Zip a second. A folder's answer is kept this many seconds only.
WHAT_LIFE = 60
_what = {}
_what_lock = threading.Lock()
# The client in data/apk/base and what it is, kept while the folder and the last build stay as they were.
_base = {"key": None, "client": None}
# A folder listing shows at most this many entries (a Downloads folder can hold thousands).
MAX_LISTED = 400
# Windows file attributes of entries that are no place for the game's files: hidden ones and the system's own (the old
# names such as "Documents and Settings" and "Application Data" among them, which refuse to open).
HIDDEN_OR_SYSTEM = 0x2 | 0x4
# What the look through the usual places found, kept this many seconds: each click in the folder picker draws the page
# again, and the look reads every folder in the home.
SCAN_LIFE = 10
_scan = {"key": None, "at": 0.0, "found": []}
_scan_lock = threading.Lock()
class BusyLock:
    """One job at a time from these pages, on every replica: an import, a build, or an address change (which restarts the
    server, and would cut off whatever runs). Its holder looks at what runs (busy()) and starts its job while it holds this
    process's lock and the admin pages' lease (Lease admin-job), which another replica's look waits for (WAIT seconds at
    most). A database that cannot be asked leaves this process's lock alone, as before 0.12.0."""

    # The lease, and how long a look waits for another replica's.
    NAME, WAIT, SECONDS = "admin-job", 10, 30

    def __init__(self):
        self._here = threading.Lock()
        self._held = False

    def __enter__(self):
        self._here.acquire()
        self._held = False
        deadline = time.monotonic() + self.WAIT
        try:
            while True:
                try:
                    with core.db() as con:
                        self._held = shared.take_lease(con, self.NAME, self.SECONDS, note="setup")
                except core.DB_ERRORS:
                    # No database to share the lease through: this process's lock alone.
                    return self
                if self._held or time.monotonic() >= deadline:
                    return self
                time.sleep(0.1)
        except BaseException:
            self._here.release()
            raise

    def __exit__(self, *exc):
        try:
            if self._held:
                with core.db() as con:
                    shared.give_back(con, self.NAME)
        except core.DB_ERRORS:
            # Its time runs out by itself.
            pass
        finally:
            self._held = False
            self._here.release()
        return False


_busy_lock = BusyLock()


# ------------------------------------------------------------------------------ the state of each step

def base_client():
    """The client the app is built from and what it is: {"name", "info"}; {"name": None, "unusable": [(name, info)]}
    when data/apk/base holds only APKs that are no client to build from; None when it holds none."""
    base = os.path.join(core.APK, "base")
    try:
        names = sorted(f for f in os.listdir(base) if f.lower().endswith(APK_SUFFIX))
        stats = [(f, os.stat(os.path.join(base, f)).st_size, os.stat(os.path.join(base, f)).st_mtime_ns) for f in names]
        last = os.stat(os.path.join(core.APK, "out", "latest.json")).st_mtime_ns if os.path.isfile(
            os.path.join(core.APK, "out", "latest.json")) else 0
    except OSError:
        return None
    if not names:
        return None
    key = (tuple(stats), last)
    if _base["key"] != key:
        infos = patch_apk.clients(base)
        best, _ = patch_apk.choose(base, infos)
        _base["client"] = ({"name": os.path.basename(best), "info": infos[best]} if best else
                           {"name": None, "unusable": [(os.path.basename(f), i) for f, i in infos.items()]})
        _base["key"] = key
    return _base["client"]


def has_base_apk():
    """True when data/apk/base holds a client to build the app from."""
    client = base_client()
    return bool(client and client["name"])


def app_ready():
    """True when the app on offer is for this server's address and its last build did not fail."""
    offer = next((b for b in apps.builds() if b["current"]), None)
    return bool(offer) and offer["host"] == core.PUBLIC_HOST and not apps.build_error()


def builder_running():
    """True while the app builder the server runs at its start is building for this address: data/apk/out/build.json
    says so, and for no longer than a build can take (after that it was cut off)."""
    try:
        with open(os.path.join(core.APK, "out", "build.json"), encoding="utf-8") as f:
            status = json.load(f)
        return (status.get("state") == "building" and status.get("host") == core.PUBLIC_HOST
                and time.time() - float(status.get("time") or 0) < apps.STALE_BUILD)
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def runtime_in_place():
    """True when data/apk/arm32 holds the runtime the app builder adds for phones without 32-bit support."""
    return os.path.isfile(os.path.join(core.APK, "arm32", "bundle.json"))


def runtime_failure():
    """Why the last try to add the runtime did not work (data/apk/runtime-error.txt, which it writes), or nothing."""
    try:
        with open(os.path.join(core.APK, "runtime-error.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def steps_done():
    """Each step's state: {step: True when done}."""
    accounts, _ = auth.accounts_count()
    return {
        # The game's start files, all of them, and a client: songs are optional.
        "files": songs.has_game_data() and not songs.missing_game_files() and has_base_apk(),
        # The address is set as soon as the server runs; it is the owner's to check.
        "address": bool(core.PUBLIC_HOST),
        "players": bool(accounts),
        "app": app_ready(),
    }


def step_words():
    """Each step's name, in the page's language."""
    return {"files": t("setup.step_files"), "address": t("setup.step_address"), "players": t("setup.step_players"),
            "app": t("setup.step_app")}


def setup_complete():
    """True when every step is done (the status page asks the owner to finish otherwise)."""
    return all(steps_done().values())


# ------------------------------------------------------------------------------ the game's files on this PC

def is_game_folder(path):
    """True when path is a folder of the client data, with the song data or alone, in any of the forms the import
    takes."""
    return importer.is_game_folder(path)


def shown(entry):
    """False for a folder entry that is no place for the game's files: hidden ones, the system's own, and on Windows
    the links it keeps for old programs (which refuse to open)."""
    if entry.name.startswith((".", "$")):
        return False
    if os.name == "nt":
        try:
            # On Windows the listing already carries the attributes: no second look at the disk.
            st = entry.stat(follow_symlinks=False)
        except OSError:
            return False
        if getattr(st, "st_file_attributes", 0) & HIDDEN_OR_SYSTEM:
            return False
        # Junctions and links lead elsewhere, or nowhere this user may go. (OneDrive's folders are neither.)
        if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
            return False
    return True


def printable(name):
    """True for a name the page can show: a Linux file system may hold any bytes, which Python keeps as surrogates that
    no page can carry."""
    try:
        name.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def entries(path):
    """The entries of a folder that are shown, in name order, or None when it cannot be read."""
    try:
        with os.scandir(path) as it:
            return sorted((e for e in it if printable(e.name) and shown(e)), key=lambda e: e.name.lower())
    except OSError:
        return None


def network_refusal():
    """What a path on another computer gets: refused before anything looks at it. A look at a network share (even a
    stat) makes Windows sign in to that computer with this PC's own credentials."""
    return Refused(400, "network_path", t("setup.network_path"))


def clean_path(text):
    """A path as people paste it, made one the system takes: spaces and quotes around it gone (Windows' Copy as path puts
    it in quotes), a file:// address made a path, ~ made the home folder, a drive letter alone made its top folder, and a
    path from no drive's top or root taken from the home folder (Downloads/DMTQ). Empty when nothing is left. $NAME and
    %NAME% stay as they are written: a path never brings out a value of this program's environment (its passwords are
    there). Refused (network_refusal): a path on another computer, on any system, and on Windows any path but a drive
    letter's (C:\\...)."""
    # No system's paths hold a NUL, and the calls that read folders raise ValueError on one rather than OSError.
    text = (text or "").replace("\0", "").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        return ""
    # A file's address, as a browser's address bar shows it: file:///C:/Users/..., file:///home/...
    if text.lower().startswith("file:"):
        url = urllib.parse.urlparse(text)
        # A host before the path (file://nas/share/...) is another computer's share.
        if url.netloc and url.netloc.lower() != "localhost":
            raise network_refusal()
        text = urllib.parse.unquote(url.path)
        # On Windows the drive comes after the address's own slash.
        if os.name == "nt" and re.match(r"/[A-Za-z]:", text):
            text = text[1:]
    # Two slashes or backslashes first: a share (\\server\share, //server/share) or Windows' long forms of one
    # (\\?\UNC\server\share), refused on every system, as the same text means the same on all of them.
    if re.match(r"[\\/]{2}", text):
        raise network_refusal()
    # The home folder: ~ alone or before a separator. Nothing else in the text is worked out (~name included).
    if text == "~" or re.match(r"~[\\/]", text):
        text = os.path.expanduser("~") + text[1:]
    if os.name == "nt" and len(text) == 2 and text[1] == ":":
        text += "\\"
    # Relative to the server program's own folder it would mean nothing to the person: their home is where they start.
    if not os.path.isabs(text):
        text = os.path.join(os.path.expanduser("~"), text)
    text = os.path.normpath(text)
    # Once more on what came out: no way of writing it may end on another computer.
    if re.match(r"[\\/]{2}", text):
        raise network_refusal()
    # On Windows a drive letter's path and nothing else. Windows passes other forms by rules of its own: \??\UNC\host\share
    # (or /??/..., the same once normalised) reaches a share as two backslashes do. A path from the top of no named drive
    # (\Users) goes with them: the picker's own paths all start with a drive letter.
    if os.name == "nt" and not re.match(r"[A-Za-z]:\\", text):
        raise network_refusal()
    return text


def too_wide(path):
    """True for a folder too big to look through for the game's files: a drive's top or the home folder itself (the
    import goes four folders down, and opens every archive on the way)."""
    here = os.path.normcase(os.path.normpath(path))
    home = os.path.normcase(os.path.normpath(os.path.expanduser("~")))
    return parent_of(path) is None or here == home or here == os.path.normcase(os.path.dirname(home))


def crumbs(path):
    """The way to a folder, each step with its own path: [(name, path)]. From the home folder for one in it, as people
    know their files' places, else from the top of its drive; a place people know by name (the home, Downloads, a
    drive's top...) named so (place_name), every other folder by its own name."""
    out = []
    here = os.path.normpath(path)
    home = os.path.normcase(os.path.normpath(os.path.expanduser("~")))
    while True:
        up = parent_of(here)
        out.append((place_name(here) or os.path.basename(here) or here, here))
        # The home folder is where the way starts for what is in it: the folders above it say nothing to its owner.
        if up is None or os.path.normcase(here) == home:
            break
        here = up
    return list(reversed(out))


def default_folder():
    """Where the folder picker opens when nothing was asked for: Downloads, where most people's files are, else home."""
    homes = home_folders()
    return next((p for p in homes if os.path.basename(p).lower() == "downloads"), homes[0] if homes else os.path.expanduser("~"))


def is_dir(entry):
    """True for a folder; False also when the entry went away or cannot be looked at."""
    try:
        return entry.is_dir()
    except OSError:
        return False


def is_file(entry):
    """True for a file; False also when the entry went away or cannot be looked at."""
    try:
        return entry.is_file()
    except OSError:
        return False


def game_files_in(path, listed=None):
    """(the game's files, the songs alone) in path itself or up to two levels down (an archive unpacked into a folder
    of its own, with one more around the game's: a web server's htdocs, say), as the import takes them, each the
    nearest or None: the whole files before the client data alone (the patch folder copied by itself); the songs alone
    (their DMQ folder) when the files found have no songs of their own. listed: path's entries when the caller has
    them already. A folder is asked for the songs' folder by its name only, as its parent's listing has it."""
    whole = alone = songs = None
    # Each folder asked once what it is: the search asks this of every folder it passes, and the second level again.
    kinds = {}

    def kind(folder):
        """"whole" (the whole files), "alone" (the client data alone) or None."""
        if folder not in kinds:
            kinds[folder] = (None if importer.host_folder(folder) is None
                             else "whole" if importer.whole_host_folder(folder) else "alone")
        return kinds[folder]

    def note(folder, names):
        """Note what folder holds (names: its folders' names, when listed); True for the whole files with their songs,
        after which there is nothing more to look for."""
        nonlocal whole, alone, songs
        if kind(folder) == "whole":
            whole = whole or folder
            return importer.dmq_of(importer.host_folder(folder)) is not None
        if kind(folder) == "alone":
            alone = alone or folder
        elif (songs is None and names is not None and (importer.SONGS_DIR in names
                                                       or os.path.basename(folder.rstrip("/\\")) == importer.SONGS_DIR)
              and importer.songs_host(folder)):
            songs = folder
        return False

    here = listed if listed is not None else entries(path) or []
    if note(path, {e.name for e in here if is_dir(e)}) or importer.patch_itself(path):
        return (whole or alone or None), None
    subs = [e.path for e in here if is_dir(e)]
    for sub in subs:
        if note(sub, None):
            return whole, None
    # Two levels down, past the patch folders themselves: a folder that holds one may hold the whole files beside it,
    # as the import finds them.
    for sub in subs:
        if importer.patch_itself(sub) or kind(sub) == "whole":
            continue
        listed_sub = entries(sub) or []
        note(sub, {e.name for e in listed_sub if is_dir(e)})
        for e in listed_sub:
            if is_dir(e) and note(e.path, None):
                return whole, None
    game = whole or alone
    has_songs = game is not None and importer.dmq_of(importer.host_folder(game)) is not None
    return game, (None if has_songs else songs)


def game_folder_in(path, listed=None):
    """The folder of the game's files game_files_in finds: the game's files, else the songs alone; or None."""
    game, songs = game_files_in(path, listed)
    return game or songs


def same_files(tree):
    """What a folder of the game's files is, to tell two places of the same files apart from two of the same kind: its
    patch folder (a folder and the patch folder copied into it share one), or its songs' folder for the songs alone;
    the folder itself when it is gone or changed since it was found."""
    host = importer.host_folder(tree)
    return (importer.patch_of(host) if host else importer.dmq_of(tree)) or os.path.normpath(tree)


def own_folders():
    """The server's own folders, real paths as the system compares them: its data folder on the server PC (the host program
    names it, OPENDMTQ_DATA) and the ones the pages work on in any install (the client data and the songs imported, the
    client the app is built from, the songs added). What the import put there is the server's copy: none of it is a
    file to import."""
    folders = [os.environ.get("OPENDMTQ_DATA", ""), songs.CONTENT, os.path.join(core.APK, "base"), songs.CUSTOM]
    return [os.path.normcase(os.path.realpath(f)) for f in folders if f]


def is_own(path):
    """True for one of the server's own folders (own_folders), or anything inside one."""
    real = os.path.normcase(os.path.realpath(path))
    return any(real == own or real.startswith(own.rstrip(os.sep) + os.sep) for own in own_folders())


def look_in(folder, listed=None):
    """What a folder holds of the game's files: {path, apks, archives, tree}, or None when nothing. listed: the
    folder's entries when the caller has them already. The server's own folders hold nothing to import (is_own): the
    folder of a host install, found in its owner's home, is looked in without them."""
    if is_own(folder):
        return None
    if listed is None:
        listed = entries(folder)
    if listed is None:
        return None
    # Not this project's own downloads (its apps, OpenDMTQ-windows.zip), which are very likely in Downloads too.
    files = [e.name for e in listed if is_file(e) and not e.name.lower().startswith(OWN)]
    # Clients: an APK, or a bundle with one in it.
    apks = [n for n in files if n.lower().endswith(APP_SUFFIXES)]
    # Archives named like the game's, or any archive next to an APK: what else would it be. One in parts by its first.
    archives = [n for n in files if importer.archive_role(n) == "first" and not n.lower().endswith(importer.APK_BUNDLES)
                and (any(word in n.lower() for word in GAME_WORDS) or apks)]
    # The iPhone app, named like the game's or beside its files: listed, to be said to be of no use.
    iphone = [n for n in files if n.lower().endswith(IPA_SUFFIX) and (any(word in n.lower() for word in GAME_WORDS)
                                                                      or apks or archives)]
    tree, songs_tree = game_files_in(folder, listed)
    # The server's own copy of the client data or the songs (the install's data/content beside its program): not offered.
    tree = None if tree and is_own(tree) else tree
    songs_tree = None if songs_tree and is_own(songs_tree) else songs_tree
    if not (apks or archives or tree or songs_tree or iphone):
        return None
    return {"path": folder, "apks": apks, "archives": archives, "tree": tree, "tree_kind": tree_kind(tree),
            "songs_tree": songs_tree, "iphone": iphone, "parts": {n: len(importer.parts_with(n, files)) for n in archives}}


def tree_kind(tree):
    """What a folder of the game's files holds, for its label: "whole", "game" (the client data alone) or "songs". The
    game host's folder is whole only with its songs' folder in it: without one it holds the client data alone, and was
    named the client data and song data folder beside a look that found no song data in it."""
    if tree is None:
        return None
    host = importer.whole_host_folder(tree)
    if host:
        return "whole" if importer.dmq_of(host) else "game"
    return "game" if importer.host_folder(tree) else "songs"


def known_folders():
    """Where Windows keeps this user's Downloads, Desktop and Documents: they can be moved to another drive or into
    OneDrive. Nothing elsewhere, or when Windows does not say."""
    if os.name != "nt":
        return []
    try:
        import ctypes
        import uuid

        class GUID(ctypes.Structure):
            # The layout Windows expects for a folder's id.
            _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

        out = []
        # FOLDERID_Downloads, FOLDERID_Desktop, FOLDERID_Documents.
        for fid in ("374DE290-123F-4565-9164-39C4925E467B", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
                    "FDD39AD0-238F-46AF-ADB4-6C85480369C7"):
            guid = GUID.from_buffer_copy(uuid.UUID(fid).bytes_le)
            where = ctypes.c_wchar_p()
            # 0 is S_OK; the path Windows hands back is freed with CoTaskMemFree.
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(where)) == 0:
                out.append(where.value)
                ctypes.windll.ole32.CoTaskMemFree(where)
        return [p for p in out if p]
    except (OSError, AttributeError, ValueError):
        return []


# The places people keep files in, each by its part of the home folder and the key of its name on the page: the home
# itself, Downloads, the Desktop, Documents, and the ones OneDrive keeps (its own Korean names among them).
HOME_PLACES = (("", "setup.place_home"), ("Downloads", "setup.place_downloads"), ("Desktop", "setup.place_desktop"),
               ("Documents", "setup.place_documents"),
               (os.path.join("OneDrive", "Desktop"), "setup.place_onedrive_desktop"),
               (os.path.join("OneDrive", "Documents"), "setup.place_onedrive_documents"),
               (os.path.join("OneDrive", "바탕 화면"), "setup.place_onedrive_desktop"),
               (os.path.join("OneDrive", "문서"), "setup.place_onedrive_documents"))
# What Windows says of its known folders (known_folders), in its order, by the keys of their names.
KNOWN_ROLES = ("setup.place_downloads", "setup.place_desktop", "setup.place_documents")


def home_places():
    """The folders people keep files in, there on this computer, with the key of each one's name: [(path, key)]
    (HOME_PLACES), then the ones Windows keeps elsewhere (another drive, OneDrive)."""
    home = os.path.expanduser("~")
    found = [(os.path.join(home, part) if part else home, role) for part, role in HOME_PLACES]
    found += list(zip(known_folders(), KNOWN_ROLES))
    out, seen = [], set()
    for path, role in found:
        if path not in seen and os.path.isdir(path):
            seen.add(path)
            out.append((path, role))
    return out


def home_folders():
    """The folders people keep files in: their home, Downloads, Desktop and Documents (wherever Windows keeps them),
    and the ones OneDrive keeps."""
    return [path for path, _ in home_places()]


def found_on_this_pc():
    """The folders with the game's files in the usual places, the most complete first: [look_in() result]. Kept for
    SCAN_LIFE seconds, for the same places: each click in the folder picker draws the page again."""
    tops = home_folders()
    with _scan_lock:
        if _scan["key"] == tops and time.time() - _scan["at"] < SCAN_LIFE:
            return _scan["found"]
        seen, found = set(), []
        for top in tops:
            listed = entries(top)
            if listed is None:
                continue
            # The place itself, with the listing just read, then each folder in it.
            for folder, inside in [(top, listed)] + [(e.path, None) for e in listed if is_dir(e)]:
                # Downloads, the Desktop and Documents are folders of the home as well: each is looked in once.
                if folder in seen:
                    continue
                seen.add(folder)
                hit = look_in(folder, inside)
                if hit:
                    found.append(hit)
        # The same folder of the client data seen from two places (Downloads, and the folder in it): said once, by the
        # folder with files of its own beside it, else the one nearest to it. The same by their patch folder, which a
        # folder and the patch folder copied into it share, and the songs alone by their folder.
        for key in ("tree", "songs_tree"):
            best, same = {}, {}
            for h in found:
                if h[key]:
                    same[id(h)] = same_files(h[key])
                    score = (bool(h["apks"] or h["archives"] or h["iphone"]), len(h["path"]))
                    if same[id(h)] not in best or score > best[same[id(h)]][0]:
                        best[same[id(h)]] = (score, h)
            for h in found:
                if h[key] and best[same[id(h)]][1] is not h:
                    h[key] = None
        found = [h for h in found if h["apks"] or h["archives"] or h["iphone"] or h["tree"] or h["songs_tree"]]
        # A folder with both the client and the client data first, then by how much it has; the iPhone app alone last.
        found.sort(key=lambda h: (not (h["apks"] and (h["archives"] or h["tree"])),
                                  not (h["apks"] or h["archives"] or h["tree"] or h["songs_tree"]),
                                  -(len(h["apks"]) + len(h["archives"]))))
        _scan.update(key=tops, at=time.time(), found=found[:8])
        return _scan["found"]


def drives():
    """The drives of a Windows PC (C:\\ and the others there), or the file system's root elsewhere."""
    if os.name != "nt":
        return ["/"]
    # Asked of Windows, not tried letter by letter: a network drive that is not connected can hang a look for seconds.
    if hasattr(os, "listdrives"):
        try:
            return os.listdrives()
        except OSError:
            pass
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except (OSError, AttributeError):
        return ["C:\\"]
    return [f"{c}:\\" for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1]


def places():
    """Where the folder picker goes in one step: the folders people keep files in (home_folders), then the drives. The
    setup page shows them as buttons above the picker (named: place_name), and the API lists them with each folder."""
    return home_folders() + drives()


def place_name(path):
    """A folder the picker names in the page's words, as people know it, or None: the home folder, Downloads, the Desktop
    and Documents (OneDrive's too), a drive by its letter, the file system's top. Any other folder goes by its own name."""
    here = os.path.normcase(os.path.normpath(path))
    for place, key in home_places():
        if os.path.normcase(os.path.normpath(place)) == here:
            return t(key)
    if parent_of(path) is None:
        # A drive's top on Windows (C:\), named by its letter; elsewhere the file system's one top (/).
        drive = os.path.splitdrive(os.path.normpath(path))[0]
        return t("setup.place_drive", drive=drive) if drive else t("setup.place_top")
    return None


def named_places():
    """The places (places()) with their names on the page: [(path, name)]."""
    return [(p, place_name(p) or os.path.basename(os.path.normpath(p)) or p) for p in places()]


def parent_of(path):
    """The folder above path, or None at the top of a drive, a network share or the file system."""
    here = os.path.normpath(path)
    up = os.path.dirname(here)
    return up if up != here else None


def nearest_open(path):
    """The folder the picker opens when path cannot be opened: the nearest folder above it that can be read (a typo near
    the end leaves the person close to where they meant), else where the picker opens by default."""
    near = parent_of(path)
    # Up one folder at a time, until one can be read or there is none above.
    while near and listing(near) is None:
        near = parent_of(near)
    return near or default_folder()


def listing(path):
    """A folder for the folder picker: its subfolders and the game's files in it, or None when it cannot be read."""
    listed = entries(path)
    if listed is None:
        return None
    folders, files = [], []
    names = [e.name for e in listed]
    for e in listed:
        try:
            # Each with its full path, joined the system's way.
            if e.is_dir():
                folders.append((e.name, os.path.join(path, e.name)))
            # The game's kinds of file; an archive in parts by its first part, which says how many more there are.
            elif e.name.lower().endswith(APP_SUFFIXES + (IPA_SUFFIX,)) or importer.archive_role(e.name) == "first":
                files.append((e.name, e.stat().st_size, os.path.join(path, e.name)))
        except OSError:
            continue
    tree, songs_tree = game_files_in(path, listed)
    # The server's own folders are listed to go through, never offered to import from: the import would copy its own copy
    # onto itself.
    own = is_own(path)
    tree = None if tree and (own or is_own(tree)) else tree
    songs_tree = None if songs_tree and (own or is_own(songs_tree)) else songs_tree
    return {"path": path, "parent": parent_of(path), "folders": folders[:MAX_LISTED], "files": files[:MAX_LISTED],
            "more": len(folders) > MAX_LISTED or len(files) > MAX_LISTED, "tree": tree, "tree_kind": tree_kind(tree),
            "songs_tree": songs_tree,
            "parts": {n: len(importer.parts_with(n, names)) for n, _, _ in files[:MAX_LISTED]},
            # Whether the folder itself is one to import from: something in it (the import looks four folders down), and
            # not a drive's top or the home folder, which the import refuses as too wide. A folder said to be empty, or
            # one the import would refuse, offers no import; nor does one of the server's own.
            "importable": bool(folders or files or tree or songs_tree) and not too_wide(path) and not own,
            # The files in it offered to import one by one: none in one of the server's own.
            "own": own}


def what_is(path):
    """importer.what_is for one file or folder, kept a while (WHAT_LIFE for a folder, while a file stays the same)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    folder = os.path.isdir(path)
    key = (path, 0 if folder else st.st_size, 0 if folder else st.st_mtime_ns)
    with _what_lock:
        hit = _what.get(key)
        if hit and (not folder or time.time() - hit[0] < WHAT_LIFE):
            return hit[1]
    answer = importer.what_is(path)
    with _what_lock:
        # A few hundred at most: a picker's folder of files at a time.
        if len(_what) > 500:
            _what.clear()
        _what[key] = (time.time(), answer)
    return answer


def client_words(info):
    """inspect()'s answer for a client, in the page's words."""
    version = info.get("version") or "?"
    if info["kind"] == "original":
        words = t("setup.what_original", version=version)
    elif info["kind"] == "other server":
        words = t("setup.what_changed", version=version, host=", ".join(info["hosts"]))
    elif info["kind"] == "built here":
        return t("setup.what_built")
    else:
        return t("setup.what_not_game")
    # A client the code edits were not made for plays the same, with a few of its own screens as they were.
    return words if info.get("known") else f"{words}. {t('setup.what_fewer_fixes')}"


def what_words(w):
    """what_is()'s answer in the page's words."""
    if w is None:
        return t("setup.what_gone")
    if w["kind"] == "app":
        return client_words(w["client"])
    if w["kind"] in ("server files", "songs"):
        if w["kind"] == "songs":
            words = t("setup.what_songs", n=w["songs"])
        else:
            words = t("setup.what_files", n=w["songs"]) if w["songs"] else t("setup.what_files_no_songs")
        return f"{words}. {t('setup.what_with_app')}" if w["apps"] else words
    return t({"iphone app": "setup.what_ipa", "part": "setup.what_part", "unreadable": "setup.what_unreadable",
              "archive": "setup.what_inner" if w["ok"] else "setup.what_neither"}.get(w["kind"], "setup.what_neither"))


# ------------------------------------------------------------------------------ the address

# Interfaces no phone is on: those of containers, of virtual machines, and tunnels. The command line has the same list
# (cli/opendmtq_cli/env.py): these two packages do not import each other.
VIRTUAL_INTERFACES = re.compile(r"^(docker|br-|veth|virbr|vnet|vboxnet|vmnet|lxdbr|lxcbr|podman|cni|flannel|kube|cali|wg|tun|tap|tailscale|zt)")


def interface_addresses():
    """What `ip` lists on real interfaces (Linux). On a network with no default route, with the computer's name on 127.0.1.1 as
    usual on Debian and Ubuntu, the other two ways below find nothing. Elsewhere there is no `ip`, and they do."""
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"],
                             capture_output=True, text=True, timeout=5, errors="replace").stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = re.findall(r"^\d+:\s+(\S+)\s+inet (\d+\.\d+\.\d+\.\d+)", out, re.M)
    return [address for name, address in found if not VIRTUAL_INTERFACES.match(name)]


def this_pcs_addresses():
    """This computer's IPv4 addresses on its local networks, the one towards the internet first."""
    out = []
    try:
        # Connecting a UDP socket picks the address of the default route and sends nothing.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 53))
            out.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            out.append(info[4][0])
    except OSError:
        pass
    out += interface_addresses()
    good = []
    for a in out:
        try:
            ip = ipaddress.IPv4Address(a)
        except ValueError:
            continue
        # Phones reach private addresses only, never loopback or link-local ones.
        if ip.is_private and not ip.is_loopback and not ip.is_link_local and a not in good:
            good.append(a)
    return good


def address_parts(address):
    """("host", port) of "host" or "host:port" (port 80 when none)."""
    host, sep, port = address.rpartition(":")
    return (host, int(port)) if sep and port.isdigit() else (address, 80)


# One change of .env at a time in this service (the Server page's port and password, the setup's address): two at once
# would each write the file as it read it, and one change would be lost.
_env_lock = threading.Lock()


def save_env(updates):
    """Set keys in .env, keeping every other line as it is (as cli/opendmtq_cli/env.save does). One at a time (_env_lock),
    through a file of this writer's own, swapped in whole."""
    with _env_lock:
        _save_env(updates)


def _save_env(updates):
    """save_env()'s work, with the lock held."""
    try:
        # Without a byte order mark in front (Notepad's), which would join the first line's key; written back without it.
        with open(ENV_FILE, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []
    done = set()
    for i, line in enumerate(lines):
        # The key as compose and the command line read it: spaces and "export" around it do not make it another.
        key = line.split("=", 1)[0].strip().removeprefix("export ").strip()
        if key in updates and "=" in line:
            lines[i] = f"{key}={updates[key]}"
            done.add(key)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in done]
    # The passwords live here: readable by its owner only, as the command line writes it, and through a sibling of this
    # writer's own swapped in, so an interrupted write never leaves half a file and two writers never share one.
    temp = f"{ENV_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with core.private_file(temp, encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(temp, ENV_FILE)
    except OSError:
        # .env stays as it was; this writer's half-written file goes, and the caller hears why.
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------------------ the one-time sign-in

def new_signin_key():
    """A one-time sign-in for these pages, kept in the run folder: the host program opens the browser with it, and a
    restart asked for here comes back signed in with it."""
    key = secrets.token_urlsafe(24)
    # Readable by this user only: for an hour it opens these pages signed in, to whoever can read it on this PC.
    with core.private_file(SIGNIN_FILE + ".tmp", encoding="ascii") as f:
        f.write(key)
    os.replace(SIGNIN_FILE + ".tmp", SIGNIN_FILE)
    return key


def take_signin_key(key):
    """True, once, for the key in the run folder while it is fresh; the file goes either way."""
    if not SIGNIN_FILE or not key:
        return False
    try:
        with open(SIGNIN_FILE, encoding="ascii") as f:
            kept = f.read().strip()
        fresh = time.time() - os.path.getmtime(SIGNIN_FILE) < SIGNIN_LIFE
    except OSError:
        return False
    # Compared as bytes, in constant time: a key with other characters in it is a wrong key, not a crash.
    if not same_text(kept, key):
        return False
    try:
        os.remove(SIGNIN_FILE)
    except OSError:
        pass
    return fresh


def sign_in_owner():
    """Sign this browser in as the owner, as the sign-in page does."""
    session.clear()
    session.permanent = True
    sid = auth.session_begin()
    # With the stamp of the owner's password, as the sign-in page's: a new password ends this sign-in too.
    session.update(ok=True, sid=sid, csrf=secrets.token_urlsafe(24), who=core.ADMIN_USER, stamp="owner", pw=auth.owner_stamp())


def from_this_pc():
    """True when the request comes from this computer itself."""
    try:
        return ipaddress.ip_address(auth.client_ip()).is_loopback
    except ValueError:
        return False


# ------------------------------------------------------------------------------ the pages

@app.route(BASE + "/setup/start")
def setup_start():
    """The way in the host program opens the browser with: a one-time key, from this PC only, signs the owner in."""
    if HOST_INSTALL and not from_this_pc():
        # The link is for the server PC's own browser (the key stays unused); anywhere else the password signs in.
        flash(t("setup.key_here_only"), "bad")
        return redirect(url_for("login", next=url_for("setup_page")))
    if not (HOST_INSTALL and take_signin_key(request.args.get("key", ""))):
        flash(t("setup.key_used"), "bad")
        return redirect(url_for("login", next=url_for("setup_page")))
    sign_in_owner()
    changed("setup:signin", auth.client_ip())
    # The step the link names, or (none named) the first one left.
    return redirect(url_for("setup_page", step=request.args.get("step") or None, moved=request.args.get("moved") or None))


def database_choice():
    """The address step's line of where the server keeps its data (the first setup's choice): the file on this
    PC, or the database it names; and what changes it from here: the Database group's move form's fields, opened by a
    quiet link (a host install and the Windows zip, where these pages keep the database's settings: no step more for
    whoever keeps the file), or the commands that do it (Docker Compose, Kubernetes). The words a move that ended said
    first, once (the Database group's landing: the maintenance notice as it was before it)."""
    from . import database_card
    for words in database_card.landing():
        flash(words, "ok")
    group = database_card.view()
    words = t("setup.db_file")
    if group.get("network"):
        # Another database already (a move made before): named as the Database group names it, its password never.
        try:
            words = t("setup.db_in", where=database_card.named(core.database_settings()))
        except core.DB_ERRORS:
            pass
    return {"words": words, "here": bool(group["here"]), "by_words": group["by_words"], "commands": group["commands"],
            # Elsewhere the commands that do it, each named by what it is for (db use: one on this PC, beside the server).
            "ways": [] if group["here"] else database_card.setup_ways(),
            "tls_choices": group["tls_choices"], "tls_default": group.get("tls_default", "prefer"),
            # The whole group, for the move's steps the step's sheet takes from the Settings card (settings_macros.html).
            "group": group}


def back_after_restart(step, moved=None):
    """Where the setup goes on after a restart it asked for: on the server PC signed in again by a one-time key (these
    pages' sessions may end with it); from anywhere else the sign-in page, which leads back to the setup. moved: 1 where the
    step then names the sign-in services whose redirect address is another now."""
    if from_this_pc():
        return url_for("setup_start", key=new_signin_key(), step=step, moved=moved)
    return url_for("setup_page", step=step, moved=moved)


@app.route(BASE + "/setup/database/test", methods=["POST"])
def setup_database_test():
    """The address step's Test of another database (the move's fields, as the Database group's Move form has them): what
    came of it, said on the step, the fields as they were typed (the button answers in place)."""
    from . import database_card, lifecycle
    try:
        target = database_card.target_from_form(request.form, request.files, prefix="target")[0]
        # A move's check: the database the server keeps its data in already is refused here, as the move refuses it.
        out = database_card.test(target, move=True)
        if lifecycle.checking():
            # The sheet's check step: its list, drawn on the step's next look (as the Settings card's is).
            lifecycle.keep_check("setup-db-check", out.get("ok"), database_card.checklist(out, database_card.described(target)),
                                 has_data=bool(out.get("has_data")) and out.get("dialect") != "sqlite")
            return redirect(url_for("setup_page", step="address") + "#setup-db-sheet")
        flash(out["words"], "ok" if out.get("ok") else "bad")
        # Another server's data there: the box under the fields says what the move then does with it.
        if out.get("ok") and out.get("has_data") and out.get("dialect") != "sqlite":
            flash(t("db.move_replace"), "bad")
    except Refused as e:
        if lifecycle.checking():
            lifecycle.keep_check("setup-db-check", False, [{"key": "reach", "label": str(t("db.check_reach")), "state": "bad",
                                                            "note": str(e.words or e.sentence())}])
            return redirect(url_for("setup_page", step="address") + "#setup-db-sheet")
        flash(e.words, e.tone)
    return redirect(url_for("setup_page", step="address") + "#setup-db-sheet")


@app.route(BASE + "/setup/database/move", methods=["POST"])
def setup_database_move():
    """The address step's Use this database: the Database group's move (tested first; a new server has no data to copy:
    the database is prepared and the server starts on it), followed on the step, then the restart's wait and the step
    again on the new database."""
    from . import database_card
    try:
        job_id = database_card.start_move(request.form, request.files)
    except Refused as e:
        flash(e.words, e.tone)
        return redirect(url_for("setup_page", step="address") + "#setup-db-sheet")
    return redirect(url_for("setup_page", step="address", job=job_id))


@app.route(BASE + "/setup/database/restarting")
def setup_database_restarting():
    """The restart's wait after the move ended (the move restarts the server on the new database itself): the process
    that ran it (?instance=, the step's page names it) is the one the page waits to see replaced, then the address step
    again, signed in."""
    # Its own title: the server starts again on another database, not with another address.
    return render_template("setup_restart.html", back=back_after_restart("address"),
                           instance=request.args.get("instance") or STARTED, title=t("setup.db_restarting"))


@app.route(BASE + "/setup/ping")
def setup_ping():
    """Which process answers: a restart asked for on these pages is over when the answer changes."""
    return jsonify(instance=STARTED)


@app.route(BASE + "/setup")
def setup_page():
    """The setup: the step asked for, or the first one not done."""
    done = steps_done()
    step = request.args.get("step", "")
    if step not in STEPS:
        step = next((s for s in STEPS if not done[s]), "app")
    # Back from a change of the address with sign-in services that know this server by the one before.
    if request.args.get("moved"):
        from . import lifecycle
        words = lifecycle.signin_words(lifecycle.signin_addresses(core.PUBLIC_HOST))
        if words:
            flash(words, "note")
    job_id = request.args.get("job", "")
    job = jobs._jobs.get(job_id)
    view = {"step": step, "done": done, "steps": STEPS, "words": step_words(), "host_install": HOST_INSTALL,
            "kubernetes": IN_KUBERNETES, "job": job_id if job else None, "sep": os.sep,
            # This process, which the restart's wait after a job of the step sees replaced.
            "instance": STARTED}
    if step == "files":
        view["has_data"] = songs.has_game_data()
        # What of it the files given did not have: the game stops at its start without it.
        view["data_missing"] = songs.missing_game_files() if view["has_data"] else []
        view["client"] = base_client()
        view["has_apk"] = has_base_apk()
        view["client_words"] = client_words(view["client"]["info"]) if view["has_apk"] else ""
        view["song_count"] = len(songs.catalog()) if view["has_data"] else 0
        if HOST_INSTALL:
            view["found"] = found_on_this_pc()
            asked = request.args.get("dir", "")
            try:
                browse = clean_path(asked) or default_folder()
            except Refused as e:
                # A path on another computer: said why, above the picker, which opens where it opens by default.
                view["path_refused"], browse = e.words, default_folder()
            view["picked"] = None
            # A file's path opens its folder, with the file marked to import.
            if os.path.isfile(browse):
                view["picked"], browse = os.path.basename(browse), os.path.dirname(browse)
            view["listing"] = listing(browse)
            view["asked"] = asked
            # A folder that cannot be opened: said whether it is not there or not to be read, and the picker opens at the
            # nearest folder above it that can be (a typo near the end leaves the person close to where they meant).
            if view["listing"] is None:
                view["cannot_open"], view["cannot_up"] = browse, parent_of(browse)
                view["not_there"] = not os.path.exists(browse)
                browse = nearest_open(browse)
                view["listing"] = listing(browse)
            if view["listing"] is not None:
                view["crumbs"] = crumbs(browse)
            # The places to go in one step, as the API lists them too, each by its name on the page.
            view["places"] = named_places()
            # Importing again once the files are in waits behind a disclosure, open while the owner is at it: going
            # through the picker, or a path typed that could not be opened.
            view["again_open"] = bool(asked or view.get("cannot_open") or view.get("path_refused"))
            view["path_example"] = ("C:\\Users\\you\\Downloads\\DMTQ" if os.name == "nt"
                                    else os.path.join(os.path.expanduser("~"), "Downloads", "DMTQ"))
    elif step == "address":
        view["addresses"] = this_pcs_addresses() if HOST_INSTALL else []
        view["current"] = address_parts(core.PUBLIC_HOST)[0]
        view["port"] = address_parts(core.PUBLIC_HOST)[1]
        # The server's own port (on Kubernetes the router Service's, which the chart gives these pages): the command that
        # changes the address keeps the Service on it. A router.service.port that --reuse-values keeps from a values
        # file of before 0.11.0 (80) would otherwise take the Service back there beside an address with a port.
        view["own_port"] = core.own_port() or view["port"]
        # Where the server keeps its data, one line under the address (the first setup's choice).
        view["db"] = database_choice()
        # The sheet's check, once, in its step's list (lifecycle.keep_check).
        view["check"] = session.pop("settings_check", None)
    elif step == "players":
        count, _ = auth.accounts_count()
        view["accounts"] = count or 0
        # The account just made, with its password: kept on the server for this one page (admin.keep_once).
        view["made"] = accounts.take_once()
        if view["made"]:
            view["message"] = apps.invite_text(apps.friends_address(core.server_health()), view["made"]["name"],
                                          view["made"]["password"])
    elif step == "app":
        view["offer"] = next((b for b in apps.builds() if b["current"]), None)
        # The words for the build button, put back on it when a build fails.
        view["build_word"] = t("app.rebuild") if view["offer"] else t("app.build")
        view["failed"] = apps.build_error_sentence()
        # A build these pages started, or the one the server runs at its start (after a new address, say).
        view["running"] = bool(jobs.running_build()) or builder_running()
        # The runtime for phones without 32-bit support: in the app when it is here.
        view["runtime"] = runtime_in_place()
        # Refused for its signature: said in the page's words, without the sentence's own full stop (the line has one).
        failed = runtime_failure()
        refused = core.refusal(failed)
        view["runtime_failed"] = refused.rstrip(".") if refused is not None else failed
        view["has_apk"] = has_base_apk()
        # The app ready for this address: the download page players get it from, by the address this page was opened
        # with (as the Status page's button), and the code a phone scans for it, as the builder drew it.
        view["download_url"] = f"{core.public_url()}/opendmtq/download.php"
        view["qr"] = view["done"]["app"] and os.path.isfile(os.path.join(core.APK, "out", "download-qr.svg"))
        # Play on this PC, for a visit from the server PC (this_pc.py), and its press while it runs.
        from . import this_pc
        view["here"] = this_pc.offer()
        view["here_job"] = this_pc.following(request.args.get("here", ""))
    return render_template("setup.html", **view)


def busy():
    """What runs now that another job must wait for, in the page's words, or None: an import, or an app build (these
    pages' own, or the one the server runs at its start)."""
    # Every replica's running jobs (their rows), this process's among them.
    kinds = {j["kind"] for j in jobs.listing() if j["state"] == "running"}
    if "import" in kinds:
        return t("setup.importing")
    if "build" in kinds or builder_running():
        return t("setup.building_now")
    return None


@app.route(BASE + "/setup/what")
def setup_what():
    """What one file or folder on this PC is to the import, in the page's words: the setup's lists ask for each of
    theirs, so that the page shows at once and fills in. On a host install only."""
    if not HOST_INSTALL:
        abort(404)
    try:
        w = what_is(clean_path(request.args.get("path", "")))
        return jsonify(ok=bool(w and w["ok"]), text=what_words(w))
    except Refused as e:
        # A path on another computer: never looked at, and said so in the list's own words.
        return jsonify(ok=False, text=e.words)
    except Exception:  # noqa: BLE001 - a file nobody foresaw (7-Zip missing, a device, a name the system refuses)
        app.logger.exception("setup/what")
        return jsonify(ok=False, text=t("setup.what_error"))


def import_failure(lines):
    """Why an import failed, in the page's words, from what the importer said (in English); None when it does not say."""
    from . import apps
    text = "\n".join(lines)
    # A full disk (no space, or the user's share of it): the words every page has for it (the importer's own line, with
    # the file it was writing, stays in the job's log).
    if "[Errno 28]" in text or "No space left on device" in text or "[Errno 122]" in text:
        return apps.as_sentence(core.tp("err.disk_full"))
    # A file or folder this server's user may not read or write, named as the importer named it; of a move into place
    # ("'content.new/web' -> 'content/web'") the place, not the importer's own work beside it.
    denied = re.search(r"\[Errno (?:1|13)\][^\n]*?: ['\"]([^'\"\n]+)['\"](?: -> ['\"]([^'\"\n]+)['\"])?", text)
    if denied:
        return apps.as_sentence(core.tp("setup.why_denied", path=denied.group(2) or denied.group(1)))
    for mark, key in (("cannot read", "setup.why_cannot_read"),
                      ("import the client data first", "setup.why_game_data_first"),
                      ("7-Zip could not unpack", "setup.why_archive"), ("7-Zip cannot list", "setup.why_archive")):
        if mark in text:
            return t(key)
    if "game files: none found" in text:
        return t("setup.why_nothing" if "base APK: none found" in text else "setup.why_no_files")
    return None


@app.route(BASE + "/setup/import", methods=["POST"])
def setup_import():
    """Import the game's files from a folder or file on this PC: the APK, the files the game needs to start, and the
    songs when asked; then the song list. On a host install only."""
    try:
        job = import_files(request.form.get("path", ""), request.form.get("songs") == "yes")
    except Refused as e:
        if e.code == "host_only":
            abort(404)
        flash(e.words, e.tone)
        # A folder that cannot be read or is too wide: the picker opens there.
        return redirect(url_for("setup_page", step="files", dir=e.extra["path"]) if "path" in e.extra else url_for("setup_page", step="files"))
    return redirect(url_for("setup_page", step="files", job=job))


def import_files(typed, with_songs):
    """Starts the import of the game's files from a folder or file on this PC, as the setup's form does: the path as
    typed or pasted (clean_path), and the songs too when with_songs (the songs alone are imported as the songs whatever
    it says). Then the song list. Returns the job's id. On a host install only."""
    if not HOST_INSTALL:
        raise Refused(404, "host_only", message=HOST_ONLY)
    path = clean_path(typed)
    if not path or not os.path.exists(path):
        raise Refused(404 if path else 400, "path_not_found" if path else "no_path", t("setup.no_path"))
    if not os.access(path, os.R_OK) or (os.path.isdir(path) and not os.access(path, os.X_OK)):
        raise Refused(400, "cannot_read", t("setup.cannot_read", path=path), path=path)
    if os.path.isdir(path) and too_wide(path):
        raise Refused(400, "too_wide", t("setup.too_wide", path=path), path=path)
    env = dict(os.environ)
    if os.path.isfile(path):
        # A single file: its folder, and only that file in it.
        env.update(OPENDMTQ_IMPORT_IN=os.path.dirname(path), IMPORT_ONLY=os.path.basename(path))
    else:
        env["OPENDMTQ_IMPORT_IN"] = path
        env.pop("IMPORT_ONLY", None)
    # The songs alone are imported as the songs, whatever the box: there is nothing else in them.
    songs_alone = (os.path.isdir(path) and importer.host_folder(path, chosen=True) is None
                   and importer.songs_host(path, chosen=True) is not None)
    env.update(IMPORT_GAME="yes", IMPORT_SONGS="yes" if with_songs or songs_alone else "no")
    # The importer, then the song list the site and the game read (as ./opendmtq import does).
    cmds = [core.PYTHON + ["-m", "opendmtq_tools.importer"], core.PYTHON + ["-m", "opendmtq_tools.songs"]]
    # The check and the start under one lock: two clicks, or two pages, cannot start two jobs at once.
    with _busy_lock:
        why = busy()
        if why:
            raise Refused(409, "busy", why)
        job = jobs.start_job("import", cmds, env=env, explain=import_failure, path=path)
    changed("setup:import", path)
    return job


@app.route(BASE + "/setup/address", methods=["POST"])
def setup_address():
    """Change the address phones use and restart the server for it (host install only): the app is built again for it
    at the start."""
    back = []
    try:
        change_address(request.form.get("host", ""), lambda moved: back.append(back_after_restart("players", 1 if moved else None)))
    except Refused as e:
        if e.code == "host_only":
            abort(404)
        # The address in use already: nothing to change, and no restart for it.
        if e.code == "same_address":
            return redirect(url_for("setup_page", step="players"))
        flash(e.words, e.tone)
        return redirect(url_for("setup_page", step="address"))
    return render_template("setup_restart.html", back=back[0], instance=STARTED)


def change_address(typed, before_restart=None):
    """Changes the address phones use to another private address of this PC (typed: an IPv4 address; the port stays as
    it is), writes it to .env and asks the host program to start every program again for it. before_restart: what to do
    once the address is written, before the restart is asked for (the page makes its way back in), with the sign-in
    services' new addresses. Returns the new address and those (lifecycle.signin_addresses). On a host install only."""
    if not (HOST_INSTALL and ENV_FILE and RUN_DIR):
        raise Refused(404, "host_only", message=HOST_ONLY)
    host = (typed or "").strip()
    port = address_parts(core.PUBLIC_HOST)[1]
    try:
        ip = ipaddress.IPv4Address(host)
        ok = ip.is_private and not ip.is_loopback and not ip.is_link_local
    except ValueError:
        ok = False
    if not ok:
        raise Refused(400, "bad_address", t("setup.bad_address", host=host))
    new = host if port == 80 else f"{host}:{port}"
    # The address in use already: nothing to change, and no restart for it.
    if new == core.PUBLIC_HOST:
        raise Refused(409, "same_address", message=f"The server uses {new} already.")
    from . import lifecycle
    moved = lifecycle.signin_addresses(new)
    with _busy_lock:
        # A restart now would cut off the import or the build that runs.
        why = busy()
        if why:
            raise Refused(409, "busy", why)
        save_env({"PUBLIC_HOST": new})
        if before_restart:
            before_restart(moved)
        with open(os.path.join(RUN_DIR, "restart.request"), "w", encoding="ascii") as f:
            f.write(str(int(time.time())))
    # The address as it now is, its port too: the one the pages and phones use from here.
    changed("setup:address", new)
    return new, moved


@app.route(BASE + "/server/stop", methods=["POST"])
def server_stop():
    """Stop the server (a host install: the Windows bundle, Linux, macOS): the program that runs it stops every part, as
    closing its window or Ctrl+C would. These pages stop with it, so the answer comes first and says how to start again."""
    try:
        stop_server()
    except Refused as e:
        if e.code == "host_only":
            abort(404)
        flash(e.words, e.tone)
        return redirect(url_for("server_page"))
    # How to start it again: OpenDMTQ.exe on Windows, the command elsewhere. The page looks for these pages to answer
    # (data-ping): it says when the server has stopped, and when it runs again.
    from .lifecycle import command_words, start_command
    return render_template("server_stopped.html", windows=os.name == "nt", ping=url_for("setup_ping"), instance=STARTED,
                           address=f"http://{core.PUBLIC_HOST}/", start=command_words(start_command()))


def stop_server():
    """Asks the program that runs the server to stop every part of it (a host install only): it reads stop.request in its
    run folder within a second or two, and these pages stop with it."""
    if not (HOST_INSTALL and RUN_DIR):
        raise Refused(404, "host_only", message=HOST_ONLY)
    try:
        with open(os.path.join(RUN_DIR, "stop.request"), "w", encoding="ascii") as f:
            f.write(str(int(time.time())))
    except OSError as e:
        raise Refused(500, "stop_failed", t("server.stop_failed", why=e.strerror or str(e)))
    changed("server:stop", auth.client_ip())


@app.route(BASE + "/setup/player", methods=["POST"])
def setup_player():
    """An account for a player, made here as on the Accounts page; its ID and password are shown once."""
    name = request.form.get("name", "").strip()
    try:
        password = make_player(name)
    except Refused as e:
        flash(e.words, e.tone)
        return redirect(url_for("setup_page", step="players"))
    # The password waits on the server for the next page only, never in the session's cookie.
    accounts.keep_once(name, password, accounts.SETUP_NOTE, "acc.made")
    return redirect(url_for("setup_page", step="players"))


def make_player(name):
    """An account for a player, as the setup's players step makes one: a password made here, the setup's note, no admin
    rights, no game player linked. Returns the password."""
    if not auth.ACCOUNT_NAME.fullmatch(name):
        raise Refused(400, "bad_id", t("acc.bad_id"))
    password = auth.account_password()
    # The setup's note in English, whatever the page's language: the pages show it in their reader's.
    auth.new_account(name, password, accounts.SETUP_NOTE)
    changed("accounts_page:create", name)
    return password


@app.route(BASE + "/setup/build", methods=["POST"])
def setup_build():
    """Build the phone app for this server's address, as the App page does."""
    try:
        job = start_build()
    except Refused as e:
        # One build at a time: the page follows the one running.
        if e.words is not None:
            flash(e.words, e.tone)
        return redirect(url_for("setup_page", step="app"))
    return redirect(url_for("setup_page", step="app", job=job))


def start_build():
    """Starts the setup's build of the app, for this server's address. Returns the job's id. Refused: no client to build
    from, a build running already (the setup's or the server's own at its start), or an import that runs (it may be
    bringing the client in)."""
    if not has_base_apk():
        raise Refused(409, "no_client", t("app.no_base"))
    cmd = core.PYTHON + ["-m", "opendmtq_tools.builder", "--force", "--host", core.PUBLIC_HOST]
    with _busy_lock:
        # One build at a time: the page follows the one running.
        if jobs.running_build() or builder_running():
            raise Refused(409, "build_running", message="An app build runs already.")
        # An import first ends: it may be bringing the client in.
        why = busy()
        if why:
            raise Refused(409, "busy", why)
        from . import apps
        # Why it failed, said as it ends, as the App page's own builds say it.
        job = jobs.start_job("build", cmd, explain=apps.build_failure(core.PUBLIC_HOST), host=core.PUBLIC_HOST)
    changed("app_page:", core.PUBLIC_HOST)
    return job


@app.template_filter("setup_url")
def setup_url(path):
    """The setup page with the folder picker at path."""
    return url_for("setup_page", step="files", dir=path) + "#picker"


def short_size(n):
    """A file's size in the words of the pages."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


app.jinja_env.filters["short_size"] = short_size

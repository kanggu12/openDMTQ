"""The server's database, its cache and its settings on a host install and the Windows bundle: where they are set
(.env, as every other setting), how the server's parts are told (their environment), and the commands that show, test,
move and change them (cli/opendmtq_cli/db.py, run here in this program's own Python, which finds the data layer and the
drivers).

    ./opendmtq db [test | move | set | migrate | dump]     (OpenDMTQ.exe db ... on Windows)
    ./opendmtq cache [test | use | off | empty]
    ./opendmtq settings [set | unset]
    ./opendmtq metrics
"""

import contextlib
import os
import subprocess
import urllib.error
import urllib.request

from .paths import APP, CLI, DATA, ENV_FILE, ROOT, WINDOWS
# After .paths, which puts the command line's modules on the path.
from opendmtq_cli import db, env, game, look, one_file, signin
from .output import die, ok, say, warn
from .settings import listen_port, settings

# The install's own SQLite file, which the server keeps its data in unless DATABASE_URL names another database.
SQLITE_FILE = os.path.join(DATA, "state", "dmtq.db3")


def part_settings(values):
    """The database's, the cache's and the behaviour settings .env has, for the server's programs (Apache with PHP, the
    admin pages, the tools): those the process's own environment does not set already, which count over .env. Empty
    lines are no setting."""
    return {k: values[k] for k in db.PART_KEYS if values.get(k, "") != "" and os.environ.get(k, "") == ""}


def database_environ(values=None):
    """The data layer's environment for the server's database and cache on this install: the process's own settings over
    .env's, and the install's own SQLite file and folders (what server_env and tools_env give the programs)."""
    values = settings() if values is None else values
    out = {k: os.environ[k] for k in db.PART_KEYS if os.environ.get(k, "") != ""}
    out.update(part_settings(values))
    out.update({"OPENDMTQ_DB": SQLITE_FILE, "OPENDMTQ_STATE": os.path.join(DATA, "state"), "OPENDMTQ_ROOT": ROOT})
    return out


def database_settings(values=None):
    """The server database's settings (the data layer's DbSettings), or raises its SettingsError: what the server's
    start and the keeper go by."""
    from opendmtq_tools.data import settings as data_settings
    return data_settings.parse_env(database_environ(values))


def on_sqlite(values=None):
    """True when the server keeps its data in a SQLite file (the default, and DATABASE_URL=sqlite:...)."""
    try:
        return database_settings(values).dialect == "sqlite"
    except ValueError:
        # A DATABASE_URL that names nothing: the start says why (database_problem); no SQLite file to keep open.
        return False


def database_problem(values):
    """Why the server's network database cannot be used, in the Database group's words, or None (always None on SQLite,
    whose file the start makes or upgrades itself). Asked before the start prepares it: a database that is away is said
    in words, not in PHP's."""
    if on_sqlite(values):
        return None
    try:
        look = db.step_look(database_environ(values))
    except ImportError:
        # This Python has no driver for it (an install from before the drivers): host/install.sh brings them.
        return "the program this PC needs to reach that kind of database is not installed (run host/install.sh again)"
    if look.get("state") in ("ok", "preparing"):
        return None
    if look.get("state") == "newer":
        return f"it was prepared by a newer OpenDMTQ (version {look.get('schema')}): start that release or a newer one"
    if look.get("state") == "read_only":
        return "it takes no writes (a replica)"
    return f"{db.where_shown(look) or 'DATABASE_URL'}: {db.why_words(look.get('why'), look.get('detail', ''), db.where_of(look))}"


class HostPlace(db.Place):
    """A host install's or the Windows bundle's settings (.env), data (data/) and server (this program's run)."""

    cli = CLI
    kind = "host"
    start_words = "close its window and start OpenDMTQ.exe again" if WINDOWS else f"{CLI} restart does that"

    def values(self):
        return settings()

    def save(self, updates, drop=()):
        # Out first what goes (but what is written anew), then the new lines: one file, its other lines as they are.
        gone = [k for k in drop if k not in updates]
        if gone:
            env.drop(ENV_FILE, gone)
        if updates:
            env.save(ENV_FILE, updates)

    def environ(self):
        return database_environ(self.values())

    def default_sqlite(self):
        return SQLITE_FILE

    def secrets(self):
        return os.path.join(DATA, "secrets")

    def work(self):
        # Beside the backups, on the data's own disk: a database may be larger than the system's temporary folder.
        return os.path.join(DATA, "backups")

    def running(self):
        from .server import running_pid
        return running_pid() is not None

    def keep_before_update(self):
        from .programs import find_programs
        return kept_before_update(self.values(), find_programs())

    def stop(self):
        if WINDOWS:
            # The server runs in its window, which ends when it stops: the window is closed first, by its owner.
            die("close the server's window first (OpenDMTQ.exe stops with it), then run this again; "
                "nothing has changed yet")
        from .commands import cmd_stop
        cmd_stop(None)

    def start(self):
        if WINDOWS:
            say("Start OpenDMTQ.exe again: the server starts on it then.")
            return
        from .commands import cmd_start
        cmd_start(None)

    def restart(self):
        # The running program starts every part again with .env as it is now (as the Server page asks it to), on Windows
        # too: its window stays.
        if self.running():
            from .commands import restart_running
            restart_running(self.values())

    def migrate(self, environ, args):
        """setup-db.php with the bundle's PHP (its php.ini on Windows), on the database environ names: the server's
        programs' own environment without the database's settings of .env, then environ's."""
        from .folders import make_folders, php_command, server_env
        from .programs import programs
        # The programs' environment names the address phones use, which a move before the setup has none of yet: the
        # migrations note no address (--migrate-only), so any stands in.
        values = dict(self.values())
        values.setdefault("PUBLIC_HOST", "localhost")
        found = programs()
        if WINDOWS and found.get("phpext"):
            # The bundle's php.ini (its extensions: PDO's drivers among them), which a start writes: a move before the
            # first start, or with the window closed since an update, has it as this release makes it.
            # In the code page PHP reads its extensions' folder in, as a start writes it (apache.php_ini_bytes): in UTF-8,
            # a folder with Korean letters loads none of them on a Korean Windows.
            from .apache import php_ini_bytes
            make_folders()
            data = php_ini_bytes(values, found)
            with open(os.path.join(found["phpini"], "php.ini"), "wb") as f:
                f.write(data)
        e = server_env(values, found)
        # The database the step is for, and only it: none of .env's (or the process's) DATABASE_* is left to count over it.
        for key in db.DATABASE_KEYS + ("OPENDMTQ_DB",):
            e.pop(key, None)
        e.update(environ)
        r = subprocess.run(php_command(found) + [os.path.join(APP, "server", "game", "bin", "setup-db.php"), *args],
                           env=e, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    def fetch(self, path, token=None):
        """The server's answer on its one port, from this PC's loopback (the server PC's own visit)."""
        from .server import running_port
        request = urllib.request.Request(f"http://127.0.0.1:{running_port() or listen_port(self.values())}{path}")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=10) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except (OSError, ValueError):
            return 0, ""

    def ok(self, msg):
        ok(msg)

    def warn(self, msg):
        warn(msg)

    def say(self, msg=""):
        say(msg)

    def rows(self, pairs):
        for line in look.rows(pairs):
            say(line)

    def die(self, msg):
        die(msg)


class GamePlace(HostPlace):
    """This install for the game's commands: their steps run the admin pages' own code, which reads the songs too."""

    def environ(self):
        return {**super().environ(), "OPENDMTQ_CONTENT": os.path.join(DATA, "content"), "OPENDMTQ_CUSTOM": os.path.join(DATA, "custom")}


def run_game(name, args):
    """One of the game's commands (cli/opendmtq_cli/game.py add_commands' names), here."""
    return here(lambda: game.dispatch(game.Game(GamePlace(), db.InProcess()), name, args))


def run_signin(name, args):
    """One of the sign-in services' commands (cli/opendmtq_cli/signin.py add_commands' names), here."""
    return here(lambda: signin.dispatch(signin.SignIn(HostPlace(), db.InProcess()), name, args))


def signin_moved(before):
    """After the server's address changed from before: what its sign-in services need (signin.SignIn.moved)."""
    now = settings().get("PUBLIC_HOST", "")
    if before and now != before:
        with contextlib.suppress(ImportError):
            signin.SignIn(HostPlace(), db.InProcess()).moved(now)


def signin_attention():
    """The sign-in services that are on and sign nobody in as they stand, as the Status page says them: [(name, why and what there is
    to do)], [] for none and where the database cannot say it now."""
    try:
        return signin.SignIn(HostPlace(), db.InProcess()).attention()
    except ImportError:
        # (A library this Python lacks: the commands of the services and the database say which.)
        return []


def run(name, args):
    """One of the database's, the cache's or the settings' commands (cli/opendmtq_cli/db.py add_commands' names), here."""
    return here(lambda: db.dispatch(db.Commands(HostPlace(), db.InProcess()), name, args))


def here(work):
    """work() in this program's own Python, its exit status."""
    try:
        return work()
    except ImportError as e:
        # A driver this Python lacks (pymysql, pg8000, redis): the install brings them.
        die(f"this install lacks {e.name or 'a library'} for that (run host/install.sh again"
            + (", or unpack the newest Windows zip over this folder)" if WINDOWS else ")"))


def lost_at_start(values, found):
    """A start's look at the database before its runner makes or upgrades it: a SQLite file that is gone while the server
    had one (opendmtq_tools.repair.missing: its backups, its signing key or its app beside it) is noted beside it for the
    admin pages (database-lost.json, which their Status page says), and its newest backup's name returned ("" for none);
    None otherwise. The start goes on: the runner makes a new, empty database, and the Backups page or the restore command
    puts the data back."""
    from opendmtq_tools import repair, server_data
    from .folders import tools_env
    layout = server_data.Layout(tools_env(values, found))
    backup = repair.missing(layout)
    if backup is None:
        return None
    repair.note_lost(layout, backup)
    return backup


def kept_before_update(values, found):
    """An older release's SQLite file kept as a backup before this release changes its tables (opendmtq_tools.server_data
    before_update): (its name, "") where one was made, ("", why) where it could not be, ("", "") where there is none to make."""
    import sqlite3
    import tarfile

    from opendmtq_tools import server_data
    from opendmtq_tools.data import db as data_db, move
    from .folders import tools_env
    try:
        return server_data.before_update(server_data.Layout(tools_env(values, found))) or "", ""
    except (data_db.DbError, sqlite3.Error, move.MoveError, OSError, tarfile.TarError) as e:
        return "", str(e) or type(e).__name__


def damaged_words(values, found):
    """What puts the data back where SQLite's file is damaged (opendmtq_tools.repair's check): the newest backup's restore; "" where
    the file is whole."""
    from opendmtq_tools import repair, server_data
    from .folders import tools_env
    layout = server_data.Layout(tools_env(values, found))
    if layout.network or repair.database(layout)[0] != "bad":
        return ""
    newest = repair.newest_backup(layout.backups)
    return "The database's file is damaged. " + (f"{CLI} restore {newest} puts the newest backup back" if newest else
                                                 "No backup of this server's is here to put back")


def lost_now(values):
    """The newest backup's name ("" for none) while the SQLite file is gone though the server had one (repair.missing),
    else None: for status, which says it in place of the file's description."""
    from opendmtq_tools import repair, server_data
    from .folders import tools_env
    from .programs import find_programs
    return repair.missing(server_data.Layout(tools_env(values, find_programs())))


def lost_note(values=None):
    """The note a start left beside the SQLite file when it found the file gone and went on with a new, empty one
    (opendmtq_tools.repair.LOST_FILE: when, and the newest backup then), or None. It stays until a restore or the data
    deleted on purpose takes it away, or the Status page takes the new database as it is."""
    from opendmtq_tools import repair
    try:
        s = database_settings(values)
    except ValueError:
        return None
    if s.dialect != "sqlite":
        return None
    return repair.lost_note(os.path.dirname(os.path.abspath(s.path)))


def lost_words(note):
    """A lost database's note (lost_note) in the terminal's words: when a start found it gone, and the backup that holds the
    data from before (by its name, while it is among the backups), or that none is here."""
    import time
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(note.get("at") or 0)))
    backup = os.path.basename(str(note.get("backup") or ""))
    if backup and os.path.isfile(os.path.join(DATA, "backups", backup)):
        back = f"the newest backup then, {backup}, holds the data from before: {CLI} restore {backup} puts it back"
    else:
        back = ("no backup of this server's is here to bring the data back: Go on with the new database, on the admin "
                "pages' Status page, ends this note")
    return f"the database was gone at the start of {when}, so the server runs on a new, empty one; {back}"


def keeper_file(values=None):
    """The SQLite file the database keeper holds open while the server runs, or None on a network database (the
    keeper is SQLite's alone: a save waits for the disk once instead of twice there)."""
    try:
        s = database_settings(values)
    except ValueError:
        return None
    return s.path if s.dialect == "sqlite" else None


def database_in_one_file(values=None):
    """The stopped server's SQLite database in one file (cli/opendmtq_cli/one_file.py), so that a copy of dmtq.db3 is all of it.
    Returns "" or why it could not be; "" on a network database, which has no file here."""
    path = keeper_file(values)
    return one_file.fold(path) if path else ""


def accounts(values=None):
    """How many site accounts the server's database has (0 when it has none yet, or cannot be asked)."""
    from opendmtq_tools.data import db as data_db
    try:
        d = data_db.Database.connect(database_settings(values).for_tool(), "cli", timed=False)
    except (ValueError, ImportError, data_db.DbError):
        return 0
    try:
        return int(d.value("SELECT COUNT(*) FROM SiteUser") or 0)
    except data_db.DbError:
        # No table yet: no account.
        return 0
    finally:
        d.close()


def described(values=None):
    """The server's database in one line for status: SQLite's file, or the kind and address (never a password)."""
    try:
        s = database_settings(values)
    except ValueError as e:
        return f"DATABASE_URL cannot be used: {e}"
    return "SQLite, a file on this PC" if s.dialect == "sqlite" else s.shown()

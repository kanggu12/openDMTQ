"""The command line: which command runs what."""

import argparse
import os
import sqlite3
import sys

from .paths import CLI, DATA, WINDOWS
from .output import die
# After .paths, which puts the command line's modules on the path.
from opendmtq_cli import db, ended, env, game, https, look, signin
from . import certificate, database
from .server import cmd_run
from .commands import (cmd_apk, cmd_backup, cmd_backups, cmd_check, cmd_delete_data, cmd_host, cmd_import, cmd_name, cmd_password, cmd_port,
                       cmd_repair, cmd_restart, cmd_restore, cmd_runtime, cmd_service, cmd_start, cmd_status, cmd_stop, cmd_uninstall)
from .settings import settings
from .setup import cmd_setup


# The commands that do their work before the setup too: those that begin a server here, bring the game's files, look at the backups,
# or take it all away; a stop has nothing to stop; the HTTPS group answers alike on every install without containers.
BEFORE_SETUP = ("setup", "run", "stop", "import", "backups", "uninstall", "service", "https")


def parser():
    """Every command with what it takes."""
    p = argparse.ArgumentParser(prog=CLI, description="Run an OpenDMTQ server without containers.")
    sub = p.add_subparsers(dest="cmd", metavar="<command>")
    s = sub.add_parser("setup", help="first run, or again at any time: settings, game files, server, phone app")
    s.add_argument("--from", dest="from_folder", metavar="FOLDER", help="folder (or file) with your game files")
    s.add_argument("--host", help="the address phones use, if not this computer's own (host:port for another port)")
    s.add_argument("--database", metavar="URL", help="keep the data in this database instead of a file on this PC: "
                                                     "mysql://user@host:3306/name, mariadb://, postgres:// (db move's own)")
    s.add_argument("--password-file", metavar="FILE", help="with --database: a file whose first line is its password")
    # Another OpenDMTQ server's data there (db move's own choices): used as it is by this new server, or replaced.
    there = s.add_mutually_exclusive_group()
    there.add_argument("--use-data", action="store_true", help="with --database: use another OpenDMTQ server's data there "
                                                              "as it is")
    there.add_argument("--replace", action="store_true", help="with --database: replace another OpenDMTQ server's data "
                                                             "there with this server's (a backup of it made first)")
    songs = s.add_mutually_exclusive_group()
    songs.add_argument("--songs", dest="songs", action="store_true", default=None, help="import the songs too")
    songs.add_argument("--no-songs", dest="songs", action="store_false", help="leave the songs out")
    s.set_defaults(fn=cmd_setup)
    r = sub.add_parser("run", help="run the server in the foreground (for services, and the Windows window)")
    r.add_argument("--log-to-file", action="store_true", help=argparse.SUPPRESS)
    r.set_defaults(fn=cmd_run)
    sub.add_parser("start", help="start the server in the background").set_defaults(fn=cmd_start)
    sub.add_parser("stop", help="stop the server").set_defaults(fn=cmd_stop)
    sub.add_parser("restart", help="stop, then start").set_defaults(fn=cmd_restart)
    sub.add_parser("status", help="one-screen summary").set_defaults(fn=cmd_status)
    i = sub.add_parser("import", help="take the base APK and the client data (with --songs the song data) from a folder")
    i.add_argument("path")
    i.add_argument("--songs", action="store_true", help="import the songs too")
    i.add_argument("--no-game-data", action="store_true", help="leave the client data as it is")
    i.add_argument("--check", action="store_true", help="only say what each file there is and whether it can be used")
    i.set_defaults(fn=cmd_import)
    sub.add_parser("apk", help="build the phone app now").set_defaults(fn=cmd_apk)
    r = sub.add_parser("runtime", help="get the newest runtime for phones without 32-bit support, then build the app")
    r.add_argument("--no-app", action="store_true", help="only the runtime: the server's next start builds the app")
    r.set_defaults(fn=cmd_runtime)
    sub.add_parser("backup", help="back up the database, the signing key and the added songs").set_defaults(fn=cmd_backup)
    sub.add_parser("backups", help="list the backups").set_defaults(fn=cmd_backups)
    b = sub.add_parser("restore", help="restore a backup, also where the server does not start (the current state is kept)")
    b.add_argument("name", help=f"a name from {CLI} backups, or the path of an archive copied here")
    b.add_argument("--with-key", action="store_true", help="also replace the signing key (moving to a new computer: phones keep their app)")
    b.add_argument("--key-only", action="store_true", help="put back the signing key alone: the database and the rest stay as they are")
    b.set_defaults(fn=cmd_restore)
    w = sub.add_parser("password", help="change the owner's password for the admin pages and the players' site (typed, or one made)")
    w.set_defaults(fn=cmd_password)
    n = sub.add_parser("name", help="show or change the server's name in the app's title (from the next start, with the app built again)")
    n.add_argument("name", nargs="?", help='what goes in "TECHNIKA Q (name)"; empty: the address')
    n.set_defaults(fn=cmd_name)
    o = sub.add_parser("port", help="show the server's one port, or move it to another (from the next start, with a new app)")
    o.add_argument("port", nargs="?", type=int, help="the new port, 1 to 65535; one another program holds is refused")
    o.set_defaults(fn=cmd_port)
    h = sub.add_parser("host", help="show or change the address phones use")
    h.add_argument("address", nargs="?")
    h.set_defaults(fn=cmd_host)
    sub.add_parser("check", help="walk the game's whole path against the running server").set_defaults(fn=cmd_check)
    sub.add_parser("repair", help="check and repair the folders, database, song list, app and program files").set_defaults(
        fn=cmd_repair)
    d = sub.add_parser("delete-data", help="list the server's data by part, or delete parts of it (a backup first)")
    d.add_argument("parts", nargs="*", metavar="part", help="database, recordings, songs, apps, backups, logs or game")
    d.add_argument("--no-backup", action="store_true", help="no backup first")
    d.add_argument("--yes", action="store_true", help="do not ask")
    d.set_defaults(fn=cmd_delete_data)
    u = sub.add_parser("uninstall", help="remove the server from this computer")
    u.add_argument("--keep-data", action="store_true", help="leave data/ and .env in the folder")
    u.add_argument("--yes", action="store_true", help="do not ask")
    u.set_defaults(fn=cmd_uninstall)
    v = sub.add_parser("service", help="start the server with the computer (systemd or launchd)")
    v.add_argument("--remove", action="store_true", help="stop starting it with the computer")
    v.set_defaults(fn=cmd_service)
    # The database, the cache and the settings, as the admin pages' Settings card has them (the Docker command line has
    # the same ones, in the same words).
    db.add_commands(sub, database.run)
    # The server's HTTPS certificate, as the HTTPS group says it: this install answers on plain HTTP alone.
    https.add_commands(sub, certificate.run)
    # The sign-in services, as the Sign-in page has them.
    signin.add_commands(sub, database.run_signin)
    # What is locked in the game, its quests and its mails, likewise.
    game.add_commands(sub, database.run_game)
    return p


def main(argv=None):
    # Help and usage at the usual width on a terminal that says it has none (look.settle_columns).
    look.settle_columns()
    p = parser()
    argv = sys.argv[1:] if argv is None else argv
    commands = next(a for a in p._actions if isinstance(a, argparse._SubParsersAction)).choices
    if len(argv) == 1 and argv[0] not in commands and os.path.exists(argv[0]):
        # A folder or file dropped on OpenDMTQ.exe: imported, the songs with it.
        status = cmd_import(argparse.Namespace(path=argv[0], songs=True, no_game_data=False, names=None))
        if WINDOWS and sys.stdin and sys.stdin.isatty():
            try:
                input("Imported. Start OpenDMTQ.exe to run the server. Press Enter to close this window.")
            except EOFError:
                pass
        return status
    args = p.parse_args(argv)
    # As root Apache would have to be told whom to become, and every file would end up root's.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        die("please run this as a normal user, not as root (host/install.sh asks for sudo when it needs it)")
    if not args.cmd:
        # No command (OpenDMTQ.exe double-clicked): set up what is missing, then run.
        args = p.parse_args(["setup"])
    # Every other one is about a server that is set up: said in the same words whatever was asked.
    if args.cmd not in BEFORE_SETUP and not settings().get("PUBLIC_HOST"):
        die(env.not_set_up(CLI))
    try:
        return args.fn(args)
    except (OSError, sqlite3.Error) as e:
        # A disk that filled up, wherever the command was: said, not shown as a traceback.
        if not ended.disk_full(e, DATA):
            raise
        die(ended.DISK_FULL)

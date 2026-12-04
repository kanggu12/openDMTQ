"""The running server: Apache with PHP, the admin pages and the database keeper, watched and started again."""

import glob
import hashlib
import json
import logging
import logging.handlers
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from opendmtq_cli import ended, env, look, one_file, ports
from opendmtq_cli.db import damaged_words
from .paths import ADMIN_WAIT, APP, CLI, DATA, LOGS, PYTHON, ROOT, RUN, START_WAIT, WINDOWS
from .output import die, say, warn
from .programs import programs
from .settings import (DEFAULT_PORT, admin_port, admin_url, choose_admin_port, forget_old_admin_port, leave_port_80, listen_port,
                       require_settings, settings, site_url)
from .folders import php_command, server_env, tool, tools_env
from . import apache
from .apache import check_code_page, log_settings, write_configs
from .database import before_start, database_in_one_file, database_problem, keeper_file, lost_at_start

# How often the running server looks at LOG_FORMAT and LOG_LEVEL again (seconds): a change on the admin pages holds
# within it, as the image's watcher (server/game/src/data/logs.php --watch) has it.
LOGS_EVERY = 10

# How old a request of the admin pages (stop, restart, uninstall) is before it is done, in seconds: a page writes it and
# answers then, and an answer cut off by the stop it asked for is an empty page.
ANSWER_FIRST = 1.5

# The PHP program that keeps one database handle open while the server runs (server/entrypoint.sh says why: a save
# then waits for the disk once instead of twice). odq:sqlite: it runs only while the data is in a SQLite file.
KEEPER = ('$db = new SQLite3($argv[1]); $db->busyTimeout(5000); '
          '@$db->querySingle("SELECT 1 FROM sqlite_master LIMIT 1"); while (true) { sleep(86400); }')

# Where the fingerprint of the configuration Apache's last check passed is kept, in the run folder (check_apache).
CHECKED = "httpd.checked"
# The lines of Apache's configuration that name a file it reads: the value, quoted or not, is the file (for PHPIniDir
# the folder whose php.ini PHP reads).
_READS = re.compile(r'^\s*(Include|IncludeOptional|LoadModule\s+\S+|TypesConfig|PHPIniDir)\s+("(?:[^"\\]|\\.)*"|\S+)\s*$')


def apache_fingerprint(conf, httpd):
    """What Apache's check of the configuration in the file `conf` depends on, as one SHA-256: that file and every one it
    includes and the php.ini PHP reads, by their bytes; Apache's program and every module it loads, by their size and
    time. A file that is not there counts as missing, so that its coming or going changes the fingerprint too."""
    digest = hashlib.sha256()
    seen = set()

    def add(kind, path, whole):
        """One file into the fingerprint: its bytes (whole) or its size and time; "missing" when it cannot be read."""
        try:
            if whole:
                with open(path, "rb") as f:
                    part = hashlib.sha256(f.read()).hexdigest()
            else:
                st = os.stat(path)
                part = f"{st.st_size} {st.st_mtime_ns}"
        except OSError:
            part = "missing"
        digest.update(f"{kind}\0{path}\0{part}\n".encode("utf-8", "surrogateescape"))

    def configuration(path):
        """A configuration file, then the files it names, in their order (an included one's own files too, once)."""
        if path in seen:
            return
        seen.add(path)
        add("conf", path, True)
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            return
        for line in lines:
            m = _READS.match(line)
            if not m:
                continue
            what, value = m.group(1).split()[0], m.group(2)
            if value.startswith('"'):
                # Quoted as apache.quoted() writes it: a backslash or a quote inside escaped.
                value = re.sub(r"\\(.)", r"\1", value[1:-1])
            # A path that is not whole is from the server's root, the run folder (Apache's ServerRoot here).
            value = value if os.path.isabs(value) else os.path.join(RUN, value)
            if what == "PHPIniDir":
                add("conf", os.path.join(value, "php.ini"), True)
            elif what == "LoadModule":
                add("module", value, False)
            elif what == "TypesConfig":
                add("conf", value, True)
            else:
                configuration(value)

    add("program", httpd, False)
    configuration(conf)
    return digest.hexdigest()


def check_apache(found, senv):
    """Apache's check of its configuration, before it starts: a problem reported here, readable. Not run again for the
    configuration the last check passed, the same byte for byte with the same Apache, modules and files
    (apache_fingerprint): the check is a start of Apache's of its own, which under Wine took half a minute on a busy
    machine (APR seeds its random numbers through thousands of crypto contexts there, each loading its DLLs again), and
    a start or a restart starts Apache twice more on Windows (its parent, then its child). True when it ran."""
    conf = os.path.join(RUN, "httpd.conf")
    checked = os.path.join(RUN, CHECKED)
    fingerprint = apache_fingerprint(conf, found["httpd"])
    try:
        with open(checked, encoding="ascii") as f:
            if f.read().strip() == fingerprint:
                return False
    except OSError:
        pass
    # Apache writes in the system's code page, this program reads UTF-8: its message must not stop this one.
    r = subprocess.run([found["httpd"], "-t", "-f", conf], env=senv, capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if r.returncode != 0:
        # Nothing kept: the next start checks again.
        try:
            os.remove(checked)
        except OSError:
            pass
        die("Apache refused its configuration: " + (r.stderr or r.stdout).strip())
    try:
        with open(checked, "w", encoding="ascii") as f:
            f.write(fingerprint + "\n")
    except OSError:
        # Not kept (a run folder that cannot be written): the next start checks again, nothing else changes.
        pass
    return True


def end_with_this_program():
    """Make every program started from here end when this one ends, however it ends.

    Windows: this process joins a job object that ends all of its processes when the last handle to it closes, which
    happens when this process ends, its window closed included; the programs started later are in it too, Apache's
    worker process with them, which would otherwise keep the port. Linux asks the kernel per program instead (see
    die_with_parent); macOS has neither, and a start ends what an earlier run left (end_leftovers)."""
    if not WINDOWS:
        return
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Handles are 64 bits: without these declarations ctypes passes and returns them as 32-bit ints, and they break.
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL

    class Basic(ctypes.Structure):
        # JOBOBJECT_BASIC_LIMIT_INFORMATION
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: the basic limits, IO counters (six 64-bit counts) and memory figures.
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_ulonglong * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    job = k32.CreateJobObjectW(None, None)
    info = Extended()
    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, and JOB_OBJECT_LIMIT_BREAKAWAY_OK: a program started on purpose outside the job
    # (CREATE_BREAKAWAY_FROM_JOB) outlives this one, as the uninstall's script that deletes the folder once this has ended
    # must (remove.py). Every other program started here stays in the job.
    info.BasicLimitInformation.LimitFlags = 0x2000 | 0x800
    # JobObjectExtendedLimitInformation is information class 9.
    if not job or not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) \
            or not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        logging.warning("could not tie the server's programs to this window (error %d)", ctypes.get_last_error())
    # The handle stays open (and the job alive) for as long as this process runs.
    end_with_this_program.job = job


def die_with_parent():
    """Linux: the program being started gets SIGTERM when this one ends, even when this one is killed outright."""
    import ctypes
    # prctl(PR_SET_PDEATHSIG, SIGTERM)
    ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM, 0, 0, 0)


def child_setup():
    """In a program being started, before it runs (Linux and macOS). A process group of its own: Apache's shutdown
    signals its whole group, which would otherwise be this program and every other one too (a restart would stop the
    server), and Ctrl+C in a terminal then reaches this program alone, which stops the others in order. On Linux it
    also ends with this program."""
    os.setpgid(0, 0)
    if sys.platform.startswith("linux"):
        die_with_parent()


def spawn(cmd, env_vars, log):
    """Start one of the server's programs in the background, its output into the log. It shares this program's
    window on Windows, so Ctrl+C and closing the window reach it as well."""
    extra = {} if WINDOWS else {"preexec_fn": child_setup}
    return subprocess.Popen(cmd, env=env_vars, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **extra)


def stop_process(p, name, timeout=15, asked=True):
    """Ask a program to stop, and end it when it does not. On Windows nothing asks it: Ctrl+C and the window's closing
    reach it as they reach this program (asked), and a stop of this program's own (a restart) ends it at once."""
    if p is None or p.poll() is not None:
        return
    try:
        if not WINDOWS:
            # SIGTERM on Linux and macOS: Apache stops its workers, the builder notes where it stopped.
            p.send_signal(signal.SIGTERM)
            p.wait(timeout)
        elif asked:
            p.wait(5)
        else:
            raise subprocess.TimeoutExpired(p.args, 0)
    except (OSError, subprocess.TimeoutExpired):
        end_tree(p)
    logging.info("%s stopped", name)


def end_tree(p):
    """End a program and the programs it started. On Windows Apache's worker is a process of its own that outlives its
    parent and keeps the port: taskkill /T ends both."""
    if WINDOWS:
        # CREATE_NO_WINDOW: no console flashing up for it.
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=0x08000000)
    else:
        p.kill()
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        # taskkill could not: the process itself at least.
        p.kill()
        p.wait(5)


def end_leftovers():
    """End the programs an earlier run left behind when it was killed outright (macOS has nothing like the job object
    or Linux's parent death signal): Apache by its pid file, the others by the list a run keeps."""
    if WINDOWS:
        return
    for pid in leftover_pids():
        try:
            os.kill(pid, signal.SIGTERM)
            logging.info("ended process %d, left by an earlier run", pid)
        except OSError:
            pass


def leftover_pids():
    """The processes an earlier run noted (run/children.json, Apache's pid file) that still run this install's
    programs."""
    pids = []
    try:
        with open(os.path.join(RUN, "children.json"), encoding="utf-8") as f:
            pids += [int(p) for p in json.load(f)]
    except (OSError, ValueError, TypeError):
        pass
    try:
        with open(os.path.join(RUN, "httpd.pid"), encoding="ascii") as f:
            pids.append(int(f.read().strip()))
    except (OSError, ValueError):
        pass
    # Only processes whose command names this install's files: a pid may have been reused by anything since.
    return [p for p in dict.fromkeys(pids) if p != os.getpid() and ROOT in command_of(p)]


def command_of(pid):
    """The command line of a process, or "" when there is none (or it cannot be read)."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        pass
    try:
        # macOS has no /proc.
        return subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, encoding="utf-8",
                              errors="replace").stdout
    except OSError:
        return ""


def windows_restart_event(pid):
    """Windows' Apache (its parent's pid): its restart event set, as its own -k restart sets a service's (mpm_winnt waits
    on ap<pid>_restart). True when it was there and set."""
    import ctypes
    kernel32 = ctypes.windll.kernel32
    # EVENT_MODIFY_STATE: the right to set the event, no more.
    handle = kernel32.OpenEventW(0x0002, False, f"ap{pid}_restart")
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def health(values, timeout=3):
    """The server's health page, as a dict, or None when nothing answers."""
    try:
        url = f"http://127.0.0.1:{running_port() or listen_port(values)}/opendmtq/health.php"
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        # 503: up, and saying what is missing.
        try:
            return json.loads(e.read())
        except ValueError:
            return None
    except (OSError, ValueError):
        return None


def wait_healthy(values, timeout=START_WAIT, gone=None):
    """Wait for the server to answer; its health, or None when it never did. gone: asked at each look, True when what
    was started has ended, so that nobody waits out the time for a server that is no longer coming."""
    end = time.time() + timeout
    while time.time() < end:
        h = health(values)
        if h is not None:
            return h
        if gone and gone():
            return None
        time.sleep(1)
    return None


def builder_outcome(code):
    """The window's line for the app builder's end at a start, in words: a first start has no game files yet, and the
    builder ending without them is the wait for them (the setup's first step imports them, and the app is built then),
    never a failure to show by its exit status."""
    if code == 0:
        # Built, or already the app for this address (build.json says which; the admin pages show it).
        return "the phone app is ready"
    if not glob.glob(os.path.join(DATA, "apk", "base", "*.apk")):
        # No game client to build from: the import brings it (setup.py have_base_apk() looks the same way).
        return "the phone app waits for the game files: it is built once they are imported"
    try:
        # The builder's own reason, as the admin pages show it, from the status it wrote as it ended.
        with open(os.path.join(DATA, "apk", "out", "build.json"), encoding="utf-8") as f:
            reason = json.load(f).get("error")
    except (OSError, ValueError, AttributeError):
        # No status to read: the log has the builder's own lines.
        reason = None
    # Where the builder's own lines went (Server.log), for the details the window has no room for.
    where = os.path.join(LOGS, "programs.log")
    if reason:
        return f"the phone app could not be built: {reason} (the details are in {where})"
    return f"the phone app could not be built (the details are in {where})"


def announce_when_up(server, open_the_setup):
    """Say when the server first answers, and only then open the setup in the browser (its pages take their look from
    the server). The first start can be slow, as an antivirus looks at every new program, so this goes on looking for
    as long as the server runs and says once that it still does. It runs beside Server.watch(), which meanwhile starts
    again a program that stops, and gives up when one keeps stopping."""
    started = time.time()
    said = False
    # Until asked to stop, a look a second (each may take as long as health() allows).
    while not server.stopping.wait(1):
        # The settings as they are now: a restart may have changed them.
        values = server.values
        if health(values) is not None:
            logging.info("serving %s (admin pages: %s)", site_url(values), admin_url(values))
            if open_the_setup:
                # The setup in the browser, signed in by a one-time link: the files, the address, the players, the app.
                open_setup(values)
            return
        # Once, past the time a start usually takes: what is going on, and where to read more.
        if not said and time.time() - started > START_WAIT:
            said = True
            logging.warning("no answer from the server after %d s, still waiting. The first start can be slow while an "
                            "antivirus checks Apache; the details are in %s", START_WAIT,
                            os.path.join(LOGS, "server.log"))


def asked(name):
    """The path of the request of that name in the run folder once its page has had the time to answer, else None."""
    path = os.path.join(RUN, name)
    try:
        # Either way: a clock set back meanwhile holds a request no longer than that.
        young = abs(time.time() - os.path.getmtime(path)) < ANSWER_FIRST
    except OSError:
        # Nothing is asked.
        return None
    return None if young else path


class Server:
    """The running server: Apache with PHP, the admin pages and the database keeper, watched and started again when one
    of them stops by itself."""

    def __init__(self, values, found):
        self.values, self.found = values, found
        self.procs = {}
        # The app builder's run, while there is one (a restart ends it: its address is no longer the server's).
        self.builder = None
        # The program that kept stopping when watch() gave up on it; cmd_run says so once everything has stopped.
        self.gave_up = None
        # True when the admin pages asked for the stop (stop.request in the run folder).
        self.stopped_by_page = False
        # What the admin pages' Server page asked of an uninstall (uninstall.request: {"keep_data": ...}), or None: done
        # once every part has stopped (cmd_run).
        self.uninstall_asked = None
        self.stopping = threading.Event()
        # The logs' settings Apache's configuration was last written with (LOG_FORMAT, LOG_LEVEL), and when to look again.
        self.logs = None
        self.logs_look = 0.0
        # Every program's output goes to one log beside the server's, kept to 3 files of 10 MB.
        os.makedirs(LOGS, exist_ok=True)
        self.log = open(os.path.join(LOGS, "programs.log"), "ab", buffering=0)

    def commands(self):
        """The programs to run, by name: (command, environment). The database keeper only while the data is in a SQLite
        file: a network database has no file to keep open."""
        senv = server_env(self.values, self.found)
        tenv = tools_env(self.values, self.found)
        conf = os.path.join(RUN, "httpd.conf")
        httpd = [self.found["httpd"], "-f", conf] + ([] if WINDOWS else ["-DFOREGROUND"])
        # What Apache says of a visit (the name it came to, a proxy or tunnel before it) reaches the pages: waitress 3 leaves
        # it out unless told not to, and they then take this service's own address for the browser's, and a visit that a
        # tunnel brought from elsewhere for this PC's own. Nobody but Apache reaches this port.
        admin = PYTHON + ["-m", "waitress", f"--listen=127.0.0.1:{admin_port(self.values)}", "--threads=8",
                          "--no-clear-untrusted-proxy-headers", "opendmtq_tools.admin:app"]
        run = {}
        # The SQLite file the server keeps its data in (data/state/dmtq.db3, or the one a sqlite: DATABASE_URL names).
        db = keeper_file(self.values)
        if db:
            run["keeper"] = (php_command(self.found) + ["-r", KEEPER, db], senv)
        run["admin"] = (admin, tenv)
        run["apache"] = (httpd, senv)
        return run

    def prepare(self):
        """What a start does before the server runs (server/entrypoint.sh in the image): the database, the song list,
        the live view's folders, the download sign-in key, Apache's configuration."""
        # The server's port: what has it already is said here, as Apache would only stop again and again.
        problem = port_problem(self.values)
        if problem:
            die(problem)
        # The admin service's own port for this run, on loopback, before anything is written that names it.
        choose_admin_port(self.values)
        senv = server_env(self.values, self.found)
        # Apache's configuration first: on Windows it brings the php.ini the database's setup needs. Its logs as
        # LOG_FORMAT and LOG_LEVEL say (the environment, .env, else the admin pages' own), kept to see a change.
        write_configs(self.values, self.found)
        self.logs = apache.WRITTEN_LOGS[0]
        self.logs_look = time.time() + LOGS_EVERY
        # The site's document root: empty, every path has its own door (site.conf). Git keeps no empty folder, so a
        # clone has none; the image makes its own.
        os.makedirs(os.path.join(APP, "server", "game", "public"), exist_ok=True)
        # A network database that does not answer (or cannot be used) is said in the Database group's words, before
        # PHP would say it in its own.
        problem = database_problem(self.values)
        if problem:
            die(f"the database cannot be used: {problem}. The server keeps its data there (DATABASE_URL in .env); "
                f"{CLI} db says more")
        # A SQLite file gone while the server had one: the start goes on with a new, empty one, and says so here, with the
        # command that puts the data back, and on the Status page.
        lost = lost_at_start(self.values, self.found)
        if lost is not None:
            path = os.path.join(DATA, "state", "dmtq.db3")
            logging.warning("the database %s was %s: the server starts with a new, empty one. %s", path, "empty" if os.path.exists(path) else "gone",
                            f"The newest backup, {lost}, holds the data from before: {CLI} restore {lost} puts it back."
                            if lost else "No backup of this server's is here to restore it from.")
        # An older release's file, kept as it is before its tables change: what going back to that release takes. A damaged one is
        # said where the server starts all the same, on the rest of it.
        looked = before_start(self.values, self.found)
        damaged = damaged_words(looked["damaged"], CLI) if looked["damaged"] else ""
        if looked["kept"]:
            logging.info("the database as it was before this release is kept as the backup %s", looked["kept"])
        elif looked["why"]:
            logging.warning("the database before this release could not be kept as a backup (%s); the start goes on", looked["why"])
        # The database, by the migrations' runner: the one the programs' environment names (DATABASE_URL, else the
        # SQLite file OPENDMTQ_DB names: created on a first start, its journal mode picked for this disk, repairs and
        # additions), brought to this release's schema under the lock every part shares.
        r = subprocess.run(php_command(self.found) + [os.path.join(APP, "server", "game", "bin", "setup-db.php")],
                           env=senv, capture_output=True)
        # What it said, into the programs' log as before.
        self.log.write(r.stdout + r.stderr)
        if r.returncode != 0:
            # Its own words where it ends with a reason of its own ("opendmtq: ..." on its errors' stream: another server
            # on this database, say), else how it ended and the last it said, as it is.
            said = ended.of_lines(r.stderr.decode("utf-8", "replace").splitlines(), r.returncode)
            last = ended.end_of((r.stdout + r.stderr).decode("utf-8", "replace").splitlines(),
                                f"all of it: {os.path.join(LOGS, 'programs.log')}")
            if damaged:
                # The command that puts a backup back, as nothing here answers until then.
                die(f"the server does not start: {damaged}")
            die("the database could not be prepared" + (f": {said}" if said else f" ({ended.how(r.returncode)}). {last}"))
        if damaged:
            logging.warning("%s", damaged)
        # The song list and the client's tables, from what was imported and added.
        tool("songs", values=self.values, found=self.found, to_log=True)
        # The live view's window starts empty; the recordings stay.
        live = os.path.join(DATA, "state", "live")
        shutil.rmtree(live, ignore_errors=True)
        os.makedirs(live, exist_ok=True)
        os.makedirs(os.path.join(DATA, "state", "live-rec"), exist_ok=True)
        # The key that signs the download sign-in cookie, made once (portal/auth.php): readable by this user only, as
        # whoever reads it could sign in to the site as anyone. Apache runs as this user, and still reads it.
        key = os.path.join(DATA, "state", "download.key")
        if not os.path.isfile(key) or os.path.getsize(key) == 0:
            env.write_private(key, secrets.token_hex(32))
        elif not WINDOWS:
            # One made before it was kept so: narrowed now (Windows has no such modes; its folder keeps it).
            os.chmod(key, 0o600)
        # Apache checks its configuration before it starts, unless it passed that check as it is now (check_apache).
        check_apache(self.found, senv)

    def start(self):
        """Start every program; the app builder runs once beside them."""
        for name, (cmd, e) in self.commands().items():
            self.procs[name] = spawn(cmd, e, self.log)
            logging.info("%s started (pid %d)", name, self.procs[name].pid)
        self.note_children()
        # The phone app for this address, built when it is missing or out of date (the builder decides).
        threading.Thread(target=self.build_app, daemon=True).start()

    def build_app(self):
        """The app builder, as at every start with Docker Compose: it writes data/apk/out/build.json as it goes."""
        self.builder = spawn(PYTHON + ["-m", "opendmtq_tools.builder"], tools_env(self.values, self.found), self.log)
        logging.info(builder_outcome(self.builder.wait()))

    def watch(self):
        """Until asked to stop: a program that stopped by itself is started again, at most five times a minute."""
        restarts = []
        while not self.stopping.wait(2):
            # Stop, asked on the admin pages (the Server page): as Ctrl+C or the window's closing would.
            stop = asked("stop.request")
            if stop:
                try:
                    os.remove(stop)
                except OSError:
                    pass
                logging.info("stopping, as asked on the admin pages")
                self.stopped_by_page = True
                self.stopping.set()
                break
            # Uninstall, asked on the Server page: a stop as above, and then the removal (cmd_run).
            removal = asked("uninstall.request")
            if removal:
                try:
                    with open(removal, encoding="utf-8") as f:
                        self.uninstall_asked = json.load(f)
                except (OSError, ValueError):
                    self.uninstall_asked = {}
                try:
                    os.remove(removal)
                except OSError:
                    pass
                logging.info("stopping to uninstall, as asked on the admin pages")
                self.stopped_by_page = True
                self.stopping.set()
                break
            again = asked("restart.request")
            if again:
                os.remove(again)
                self.restart()
                continue
            # The logs' form and detail, which the admin pages may have changed since.
            if time.time() >= self.logs_look:
                self.logs_look = time.time() + LOGS_EVERY
                self.follow_logs()
            for name, (cmd, e) in self.commands().items():
                p = self.procs.get(name)
                if p is not None and p.poll() is None:
                    continue
                # Restarts of the last minute only.
                restarts = [t for t in restarts if time.time() - t < 60]
                if len(restarts) >= 5:
                    self.gave_up = name
                    self.stopping.set()
                    break
                restarts.append(time.time())
                logging.warning("%s stopped (status %s); starting it again", name, p.returncode if p else "?")
                self.procs[name] = spawn(cmd, e, self.log)
                self.note_children()

    def follow_logs(self):
        """LOG_FORMAT and LOG_LEVEL read again (a database that does not answer changes nothing): when they changed,
        Apache's configuration written with them and Apache restarted gracefully (the requests under way finish)."""
        now = log_settings(self.values, self.found, strict=True)
        if now is None or now == self.logs:
            return
        logging.info("the logs are %s at %s now", *now)
        self.logs = now
        conf = write_configs(self.values, self.found, logs=now)
        apache = self.procs.get("apache")
        if apache is None or apache.poll() is not None:
            # Not running: its next start reads the new configuration.
            return
        if WINDOWS:
            # Windows' Apache has no signal: its parent waits on an event of its own (ap<pid>_restart), which its
            # httpd -k restart sets for a service alone. Set here for this one, it starts a new child with the new
            # configuration, the old one finishing what it serves; if it cannot be set, Apache is started again.
            if not windows_restart_event(apache.pid):
                stop_process(apache, "apache", asked=False)
                cmd, e = self.commands()["apache"]
                self.procs["apache"] = spawn(cmd, e, self.log)
                self.note_children()
        else:
            # Apache's graceful restart: its configuration read again, the requests under way finished.
            os.kill(apache.pid, signal.SIGUSR1)

    def restart(self):
        """Every program stopped and started again with the settings in .env as they are now (the setup pages changed
        the address): the app builder then makes the app for it."""
        logging.info("starting again with the new settings")
        # A build for the old address first: the new start builds for the new one.
        stop_process(self.builder, "app builder", asked=False)
        for name in ("apache", "admin", "keeper"):
            stop_process(self.procs.get(name), name, asked=False)
        # The programs of this run (a move to another database takes the keeper away, or brings it).
        self.procs = {}
        self.values = settings()
        note_port(self.values)
        self.prepare()
        self.start()
        logging.info("serving http://%s/", self.values["PUBLIC_HOST"])

    def note_children(self):
        """The programs' processes, for the next start to end should this run be killed outright (end_leftovers)."""
        with open(os.path.join(RUN, "children.json"), "w", encoding="utf-8") as f:
            json.dump([p.pid for p in self.procs.values()], f)

    def stop(self):
        """Stop every program, Apache first (no new requests), the database keeper last."""
        self.stopping.set()
        # On Windows Ctrl+C and the window's closing reach every program, as they reach this one; a stop asked on the
        # admin pages reaches none of them, so they are ended at once rather than waited for.
        asked = not self.stopped_by_page
        for name in ("apache", "admin", "keeper"):
            stop_process(self.procs.get(name), name, asked=asked)
        # A build part-way stops too (it says so in build.json), rather than run on without the server.
        stop_process(self.builder, "app builder", asked=asked)
        self.log.close()
        # Nothing has the database open now: its log goes into it.
        why = database_in_one_file(self.values)
        if why:
            logging.warning("the newest changes stay in the database's log, beside it (%s-wal): %s", keeper_file(self.values), why)


def port_problem(values):
    """Why the server cannot answer on its port, with what has it and the ways on, or "" when it can."""
    port = listen_port(values)
    why = ports.why_not(port)
    if not why:
        return ""
    free = next((p for p in range(max(port + 1, DEFAULT_PORT), 65536) if not ports.why_not(p)), DEFAULT_PORT)
    start = "Start OpenDMTQ.exe" if WINDOWS else f"{CLI} start starts it"
    return (f"{ports.words(port, why, ports.holder(port))}. " + ("Stop that, or move the server: " if why == "taken" else "To move the server: ")
            + f"{CLI} port {free}. {start} then")


def pid_file():
    """Where a server started in the background notes its process."""
    return os.path.join(RUN, "host.pid")


def running_pid():
    """The process of this install's running server, or None."""
    try:
        with open(pid_file(), encoding="ascii") as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return None
    # A process of this program, not whatever got the number since (a PC switched off at the wall leaves the file there).
    if WINDOWS:
        return pid if same_folder(windows_program_of(pid), sys.executable) else None
    return pid if "opendmtq_host" in command_of(pid) else None


def note_port(values):
    """The port a run serves, noted beside its process."""
    with open(os.path.join(RUN, "host.port"), "w", encoding="ascii") as f:
        f.write(str(listen_port(values)))


def running_port():
    """The port this install's running server is on: another than .env's while a move waits for its next start. None while none runs."""
    try:
        with open(os.path.join(RUN, "host.port"), encoding="ascii") as f:
            return int(f.read().strip()) if running_pid() else None
    except (OSError, ValueError):
        return None


def windows_program_of(pid):
    """The program a Windows process runs, by its whole path; "" when there is none, or one Windows does not let this user
    ask (a service's, or another user's: not this install's server)."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Handles are 64 bits: see end_with_this_program().
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    # PROCESS_QUERY_LIMITED_INFORMATION: the little that is asked below, which a program of the same user always allows.
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        code, size = wintypes.DWORD(), wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        # One that has ended is still there while anybody holds it: 259 is what a running one answers.
        running = k32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259
        return path.value if running and k32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) else ""
    finally:
        k32.CloseHandle(handle)


def same_folder(one, other):
    """Two programs of the same folder: the bundle's Python with a window and without one, however the folder is written."""
    if not one or not other:
        return False
    try:
        return os.path.samefile(os.path.dirname(one), os.path.dirname(other))
    except OSError:
        return False


def setup_logging(to_file):
    """This program's own messages: to the terminal, or (in the background) to data/state/logs/host.log, kept to 3
    files of 10 MB."""
    os.makedirs(LOGS, exist_ok=True)
    if to_file:
        handler = logging.handlers.RotatingFileHandler(os.path.join(LOGS, "host.log"), maxBytes=10 * 1024 * 1024,
                                                       backupCount=2, encoding="utf-8")
    else:
        handler = logging.StreamHandler(sys.stdout)
    # In a terminal (the Windows window) the time alone in grey and a state word for warnings; plain lines with the
    # date in the log file and in a pipe.
    handler.setFormatter(look.ConsoleFormatter(sys.stdout) if not to_file else
                         logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    if to_file:
        # Nobody sees this program's errors in the background: an error in it is in its log too, from which `start` says it.
        sys.excepthook = lambda kind, error, trace: logging.critical("the host program stopped", exc_info=(kind, error, trace))


def check_address(values):
    """Warn when the local network address phones use is no longer this computer's: a router may hand out a new one
    after a restart, and the players' app still calls the old one."""
    host, port = env.split(values["PUBLIC_HOST"])
    now = env.detect_host()
    if not env.is_lan_only(values["PUBLIC_HOST"]) or not now or now == host or env.check_host(now) or env.has_address(host):
        return
    # After the setup's summary, which ends with a blank line: none more before it.
    warn(f"this computer's address is now {now}, but the players' app calls {host}. To move the server, run "
         f"{CLI} host {env.join(now, port)} (the app is built again; players install it over the old one).")
    say("")


def check_folder():
    """The install's folder must be writable (data/ is in it), and on Windows its path one PHP can be given; on Windows,
    better outside OneDrive."""
    probe = os.path.join(ROOT, ".write-test")
    try:
        with open(probe, "w", encoding="ascii") as f:
            f.write("ok")
        os.remove(probe)
    except OSError:
        die(f"OpenDMTQ cannot write in {ROOT}. Move the OpenDMTQ folder to one of your own (for example "
            "C:\\OpenDMTQ or your Documents) and start it there.")
    database = os.path.join(DATA, "state", "dmtq.db3")
    if not one_file.allow(database):
        # A copy from elsewhere, or an earlier run as another user.
        die(f"OpenDMTQ may not read and write its database {database}, which belongs to another user"
            + ("" if WINDOWS else f". Take it back once: sudo chown {os.getuid()}:{os.getgid()} {database}"))
    if WINDOWS:
        # Its letters in the code page PHP reads its extensions' folder in (apache.check_code_page).
        check_code_page(ROOT)


def cmd_run(args, values=None, found=None):
    """Run the server in the foreground until Ctrl+C, a stop signal or (Windows) the window closing."""
    found = found or programs()
    values = values or require_settings()
    check_folder()
    # Off port 80 first, while .env still names the admin pages' old port (the one it moves to): as a service, a run is
    # the first start after an update.
    leave_port_80()
    # An install from before 0.11.0: its admin pages' own port out of .env (they are on the server's one port now).
    values = forget_old_admin_port()
    if running_pid() and running_pid() != os.getpid():
        die("OpenDMTQ is already running in another window: use that one, or close it first" if WINDOWS else
            f"the server already runs ({CLI} stop stops it)")
    setup_logging(getattr(args, "log_to_file", False))
    check_address(values)
    # What an earlier run left, and this run's programs tied to it.
    end_leftovers()
    end_with_this_program()
    # What the admin pages asked of an earlier run that ended before it read it (its window closed at once): not this
    # run's to do, or a stop asked then would end this run as it starts.
    for left in ("stop.request", "restart.request", "uninstall.request"):
        try:
            os.remove(os.path.join(RUN, left))
        except OSError:
            pass
    note_port(values)
    with open(pid_file(), "w", encoding="ascii") as f:
        f.write(str(os.getpid()))
    server = Server(values, found)
    try:
        server.prepare()
    except SystemExit:
        # It ends here, with why: nothing of it runs that a later command could stop.
        os.remove(pid_file())
        raise
    server.start()
    # SIGTERM (systemd, launchd, stop) ends the run like Ctrl+C.
    if not WINDOWS:
        signal.signal(signal.SIGTERM, lambda *_: server.stopping.set())
    # The first answer is awaited beside the watch, in a thread that ends with the first answer or with the server.
    threading.Thread(target=announce_when_up, args=(server, getattr(args, "open_setup", False)), daemon=True).start()
    try:
        server.watch()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        try:
            os.remove(pid_file())
        except OSError:
            pass
    if server.uninstall_asked is not None:
        # Every part has stopped: now the removal the Server page asked for.
        from .remove import uninstall
        uninstall(bool(server.uninstall_asked.get("keep_data")))
        return 0
    if server.stopped_by_page:
        say("Stopped from the admin pages. " + ("Start OpenDMTQ.exe to run it again." if WINDOWS else
                                                 f"{CLI} start runs it again."))
    if server.gave_up:
        # Why the server is gone: a program that took its port meanwhile, where that is it. die() keeps the Windows window open to read
        # it, and the command that started a background server shows this line from the log.
        cause = port_problem(server.values) if server.gave_up == "apache" else ""
        die(cause or f"{server.gave_up} keeps stopping. The details are in {os.path.join(LOGS, 'server.log')} and "
            f"{os.path.join(LOGS, 'programs.log')}")
    return 0


def setup_link(values):
    """A one-time link that opens the setup pages signed in: its key goes into the run folder, where they take it once
    (it works from this PC only, for an hour)."""
    key = secrets.token_urlsafe(24)
    # Readable by this user only: for an hour it opens the setup signed in, to whoever can read it on this PC.
    env.write_private(os.path.join(RUN, "signin.token"), key)
    # Through the server's one port, as every other visit (the admin service's own port is Apache's business).
    return f"http://localhost:{listen_port(values)}/opendmtq/admin/setup/start?key={key}"


def admin_answers(values):
    """True when the admin pages answer: the setup's question about which process runs, which needs no sign-in."""
    try:
        url = f"http://127.0.0.1:{admin_port(values)}/opendmtq/admin/setup/ping"
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.status == 200
    except (OSError, ValueError):
        return False


def wait_admin(values, timeout=ADMIN_WAIT, gone=None):
    """True once the admin pages answer: they start beside Apache, which answers first (503 for them until then). A short
    wait at most, as the server runs without them. gone: as wait_healthy's."""
    end = time.time() + timeout
    while time.time() < end:
        if admin_answers(values):
            return True
        if gone and gone():
            return False
        time.sleep(0.5)
    return False


def open_setup(values):
    """The setup pages in this computer's browser, with their one-time link and the way in from another computer
    written out as well: a browser may say it opened and show nothing (a session over SSH, a screen no longer there)."""
    # A browser that came before the pages answer could find nobody there; the link printed below still works once they
    # are up.
    wait_admin(values)
    url = setup_link(values)
    say("")
    say("Finish the setup in the browser: the game's files, the address, the players' accounts and the app.")
    # A browser only where one can show: Windows, macOS, or a desktop session on Linux. Without one, Python would start
    # a text browser in this terminal.
    if WINDOWS or sys.platform == "darwin" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        import webbrowser
        webbrowser.open(url)
    say(f"If no browser opened, open this link in one on this computer (it works once, for an hour): {url}")
    # From another computer only where the admin pages answer it (a local network address).
    if not admin_url(values).startswith("http://localhost:"):
        say(f"From another computer: {admin_url(values)}setup, user "
            f"{values.get('ADMIN_USER') or 'admin'}, password {values.get('ADMIN_PASSWORD')} (kept in .env).")

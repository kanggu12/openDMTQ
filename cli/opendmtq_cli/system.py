"""Running things: docker compose, Windows PowerShell (from WSL), and console output."""

import base64
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys

from . import ended, look, one_file, ports
from .env import DEFAULT_PORT
from .env import listen_port
from .env import load as load_env
from .env import save as save_env
from .env import tidy as tidy_env

# Repository root (two levels above this file), or the folder the host program names: the Windows bundle keeps its
# settings and data/ beside its programs (host/opendmtq_host sets it).
ROOT = os.environ.get("OPENDMTQ_ROOT") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENV_FILE = os.path.join(ROOT, ".env")
DATA = os.path.join(ROOT, "data")
# What this copy's containers are called, unless .env says otherwise (COMPOSE_PROJECT_NAME).
DEFAULT_PROJECT = "opendmtq"


def firewall_rule_name(port):
    """Display name of the Windows firewall rule cli/firewall.ps1 creates for a port."""
    return f"OpenDMTQ (TCP {port})"

def ok(msg):
    # The state words in their colours on a terminal, plain in a pipe (look.py).
    print(look.state_line("ok", msg))


def warn(msg):
    print(look.state_line("warn", msg))


def fail(msg):
    print(look.state_line("FAIL", msg))


def step(msg):
    # On a terminal a heading with its line; in a pipe or a log, as it always read there.
    print("\n" + look.rule(msg) if look.is_terminal() else f"\n== {msg}")


def count(n, one, many=None):
    """A number with its word, the word for one when it is 1: "1 file", "2 files"."""
    return f"{n} {one if n == 1 else (many or one + 's')}"


def die(msg, code=1):
    print(look.paint(f"error: {msg}", "bad", sys.stderr), file=sys.stderr)
    raise SystemExit(code)


def run_ids():
    """uid/gid the containers run as: the invoking user, or www-data (33) when that is root."""
    uid, gid = os.getuid(), os.getgid()
    # Never run the containers as root, even when the CLI itself is run as root.
    return (33, 33) if uid == 0 else (uid, gid)


# Folders compose.yaml mounts from data/. All are made before any container starts: Docker would
# make a missing one as root, and the containers, which run as the invoking user, could then not
# write there. secrets holds the passwords' files and the certificates the database's and the cache's
# addresses name (the server's containers read it, the bundled database and cache their passwords);
# mariadb and postgres the bundled databases' files (the import's container covers all three).
DATA_DIRS = ("state", "apk", os.path.join("apk", "base"), os.path.join("apk", "out"), "custom", "content",
             "backups", "https", os.path.join("https", "public"), os.path.join("https", "serve"), "secrets", "mariadb",
             "postgres")
# The folders the owner's passwords and keys are in: theirs alone (nobody else lists what is kept there).
PRIVATE_DIRS = ("secrets",)


def make_data_dirs():
    """Every folder the containers mount, owned by the user they run as; data/secrets its owner's alone."""
    for sub in DATA_DIRS:
        try:
            os.makedirs(os.path.join(DATA, sub), exist_ok=True)
        except PermissionError:
            # data/ belongs to another user (an earlier run with sudo made it www-data's), and a folder
            # this version mounts is not there yet: say how to take it back, not a traceback.
            uid, gid = run_ids()
            die(data_owner_problem() or f"cannot create data/{sub} as uid {os.getuid()} (data/ belongs to another "
                f"user: an earlier run with sudo?). Take it back once: sudo chown -R {uid}:{gid} {DATA}")
    for sub in PRIVATE_DIRS:
        try:
            os.chmod(os.path.join(DATA, sub), 0o700)
        except PermissionError:
            # Another user's folder (an earlier run with sudo): data_owner_problem says so where it counts.
            pass
    own_data_dirs()
    # The database's file too, which a copy from elsewhere may have brought without its owner's right to read and write it.
    one_file.allow(os.path.join(DATA, "state", "dmtq.db3"), *(run_ids() if os.getuid() == 0 else ()))


def data_owner_problem():
    """None when the containers (running as run_ids()) own data/state, else what to do. A run
    as root hands data/ to www-data; the containers of a later run as a user then cannot write
    the database, and the server answers but keeps no player or score."""
    uid, gid = run_ids()
    if os.getuid() == 0:
        return None
    database = os.path.join(DATA, "state", "dmtq.db3")
    try:
        owner = os.stat(os.path.join(DATA, "state")).st_uid
        if owner == uid:
            # The folder is the server's, its database's file is another user's, which keeps it to itself.
            if not os.path.exists(database) or os.access(database, os.R_OK | os.W_OK):
                return None
            return (f"the server runs as uid {uid} and may not read and write its database, which belongs to uid {os.stat(database).st_uid}. "
                    f"Take it back once: sudo chown {uid}:{gid} {database}")
    except OSError:
        return None
    return (f"data/state belongs to uid {owner}, but the server runs as uid {uid} and could not save players "
            f"or scores (an earlier run with sudo?). Take it back once: sudo chown -R {uid}:{gid} {DATA}")


def own_data_dirs(uid=None, gid=None, subs=("state", "apk", "content", "backups", "custom", "https", "secrets", "mariadb",
                                             "postgres")):
    """When run as root, hand data/ to the container user, which writes, replaces and deletes there.

    With uid/gid given, hand the named folders to that owner instead (used around the import).
    """
    if os.getuid() != 0:
        return
    if uid is None:
        uid, gid = run_ids()
    os.makedirs(DATA, exist_ok=True)
    os.chown(DATA, uid, gid)
    for sub in subs:
        top = os.path.join(DATA, sub)
        os.makedirs(top, exist_ok=True)
        for d, dirs, files in os.walk(top):
            os.chown(d, uid, gid, follow_symlinks=False)
            for f in files:
                os.chown(os.path.join(d, f), uid, gid, follow_symlinks=False)


def host_timezone():
    """IANA zone name of this machine (for dates in file names), UTC when unknown."""
    if os.environ.get("TZ"):
        return os.environ["TZ"]
    link = os.path.realpath("/etc/localtime")
    return link.split("zoneinfo/", 1)[1] if "zoneinfo/" in link else "UTC"


def code_version():
    """This copy's version as the pages show it, the same for the same code however it was installed (the host install's
    folders.version(), the Windows bundle's build.sh): the release at its tag ("0.9.3"), past it the release and the
    commit ("0.9.3-16e0b56"), which the pages show as v0.9.3 with the commit under the pointer. The release is the one the
    tree names (release_of()). A copy with no git (a release's source archive, GitHub's Download ZIP, the one carried to a
    closed network) is the release it names, as host/get.sh writes it to a release's VERSION; '' when it names none."""
    def git_says(*args):
        # One line from git, or '' when it fails or this is no checkout.
        try:
            r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return ""
        return r.stdout.strip() if r.returncode == 0 else ""
    commit = git_says("rev-parse", "--short=7", "HEAD")
    if not commit:
        # No commit to name (no .git, or no git to ask): the release alone, which the tree's chart names.
        return release_of(ROOT)
    release = release_of(ROOT)
    # A tree from before its chart named the release: the date and commit of its code, as such trees always said.
    if not release:
        return git_says("log", "-1", "--format=%cd-%h", "--date=format:%Y.%m.%d")
    # At the release's own commit (its tag, wherever it was fetched from): the release alone.
    at_tag = git_says("rev-parse", "-q", "--verify", f"refs/tags/v{release}^{{commit}}") == git_says("rev-parse", "HEAD")
    return release if at_tag else f"{release}-{commit}"


def release_of(root):
    """The release a tree is, or comes after: the appVersion of its Helm chart (deploy/helm/opendmtq/Chart.yaml), which
    each release sets. '' when the tree has none."""
    try:
        with open(os.path.join(root, "deploy", "helm", "opendmtq", "Chart.yaml"), encoding="utf-8") as f:
            for line in f:
                # appVersion: "0.9.3"
                if line.startswith("appVersion:"):
                    return line.split(":", 1)[1].strip().strip('"')
    except OSError:
        pass
    return ""


def git(*args):
    """A git command's output in this copy; empty when it fails or this is no checkout."""
    r = run_program(["git", "-C", str(ROOT), *args])
    return r.stdout.strip() if r and r.returncode == 0 else ""


def run_program(cmd, timeout=60, cwd=None):
    """Another program's result, its output captured; None when it is not there or does not finish in time."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None


def compose_env(extra=None):
    """Environment for docker compose: the caller's, plus our uid/gid so tool output is ours."""
    env = dict(os.environ)
    uid, gid = run_ids()
    env["OPENDMTQ_UID"] = str(uid)
    env["OPENDMTQ_GID"] = str(gid)
    env["TZ"] = host_timezone()
    env["OPENDMTQ_VERSION"] = code_version()
    # .env decides, also over a name left in the caller's shell: the CLI looks containers up by this one.
    env["COMPOSE_PROJECT_NAME"] = project()
    # Container create/start chatter is noise here; errors still reach stderr. In the environment, not as compose's
    # --progress flag: the Compose of Docker 23 has no such flag and stops at it, and ignores a variable it does not know.
    env["COMPOSE_PROGRESS"] = "quiet"
    # Whether the server may take a visit from its network's gateway as the server PC's own (the admin pages on the one
    # port, server/entrypoint.sh): Docker Engine passes only this machine's own visits that way, Docker Desktop and
    # rootless Docker's port driver every one (cannot_tell).
    env["ADMIN_LOCAL"] = "none" if cannot_tell() else "gateway"
    # data/secrets in the server's, the admin pages' and the builder's containers at its own path on this PC
    # (compose.yaml mounts OPENDMTQ_SECRETS so): a certificate or key the database's or the cache's address names there
    # by that path is found there too. Only a folder that is there: Docker would make a missing one as root.
    secrets = os.path.join(DATA, "secrets")
    if os.path.isdir(secrets):
        env["OPENDMTQ_SECRETS"] = os.path.abspath(secrets)
    env.update(extra or {})
    return env


_desktop = None


def _docker_info():
    """What `docker info` says of the system and its security options, asked once per run ("" when it cannot be
    asked)."""
    global _desktop
    if _desktop is None:
        try:
            r = subprocess.run(["docker", "info", "--format", "{{.OperatingSystem}}|{{json .SecurityOptions}}"],
                               capture_output=True, text=True, timeout=20)
            _desktop = r.stdout
        except (OSError, subprocess.SubprocessError):
            _desktop = ""
    return _desktop


def docker_desktop():
    """True when Docker here is Docker Desktop."""
    return "Docker Desktop" in _docker_info()


def docker_rootless():
    """True when Docker here runs rootless: its port driver hands the server every visit, from anywhere, from one address
    of its own."""
    return "name=rootless" in _docker_info()


def cannot_tell():
    """The name of the Docker here when it hands the server every visit from one address of its own, so that the server
    cannot tell the server PC's visits from the internet's ("Docker Desktop", "rootless Docker"); None for Docker
    Engine, which passes only this machine's own visits so."""
    if docker_desktop():
        return "Docker Desktop"
    return "rootless Docker" if docker_rootless() else None


# Why Docker cannot be used here, asked once a run (docker_problem); None before.
_docker_why = None


def docker_problem():
    """Why Docker cannot be used here, with what there is to do, or "" when it can: it is not installed, this user may not use it, or
    it does not run. Asked once a run, of Docker's own program: every command that needs Docker says the same of it."""
    global _docker_why
    if _docker_why is not None:
        return _docker_why
    if not shutil.which("docker"):
        _docker_why = ("Docker is not installed or not on PATH: https://docs.docker.com/engine/install/. "
                       "To run without it: host/install.sh, then ./opendmtq setup")
        return _docker_why
    try:
        r = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True, timeout=30)
        said = "" if r.returncode == 0 else ((r.stderr or r.stdout).strip().splitlines() or ["it says nothing"])[-1]
    except subprocess.TimeoutExpired:
        said = "no answer in 30 seconds"
    except OSError as e:
        said = str(e)
    if not said:
        _docker_why = ""
    elif "permission denied" in said.lower():
        _docker_why = "this user may not use Docker: sudo usermod -aG docker $USER, then sign out of this computer and in again"
    else:
        _docker_why = f"Docker does not run: start it (sudo systemctl start docker, or Docker Desktop). It says: {said}"
    return _docker_why


def require_docker():
    """Stop with what there is to do when Docker cannot be used."""
    problem = docker_problem()
    if problem:
        die(problem)


# The oldest Docker Compose that reads this server's compose.yaml: 2.20 takes depends_on's required: false (the optional
# services under their profiles: a database or a cache on this PC), which 2.19 refuses.
COMPOSE_OLDEST = (2, 20)
_compose_checked = []


def compose_version():
    """Docker Compose's version as (major, minor, patch, its text), or None when `docker compose` is none (Docker without
    its Compose plugin, or the old docker-compose alone)."""
    try:
        r = subprocess.run(["docker", "compose", "version", "--short"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = r.stdout.strip()
    # "2.19.1", "v2.20.2", or Docker Desktop's "2.20.2-desktop.1": its numbers first.
    m = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", text)
    if r.returncode != 0 or not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0), text.lstrip("v")


def compose_problem(version=None):
    """Why this Docker Compose cannot run this server ("" when it can): none at all, or one older than COMPOSE_OLDEST."""
    version = compose_version() if version is None else version
    oldest = ".".join(str(n) for n in COMPOSE_OLDEST)
    if not version:
        return (f"Docker Compose is not here (docker compose answers no version): this server needs Docker Compose "
                f"{oldest} or newer: https://docs.docker.com/compose/install/")
    if version[:2] < COMPOSE_OLDEST:
        return (f"Docker Compose {version[3]} cannot read this server's compose.yaml: it needs Docker Compose {oldest} "
                f"or newer: https://docs.docker.com/compose/install/")
    return ""


def require_compose():
    """Stop with words when this Docker Compose cannot run this server; asked once a run."""
    if _compose_checked:
        return
    require_docker()
    problem = compose_problem()
    if problem:
        die(problem)
    _compose_checked.append(True)


def image_names():
    """This copy's two images: those .env names (a release's, brought here, docs/closed-network.md), or those built here."""
    values = load_env(ENV_FILE)
    return [values.get("OPENDMTQ_SERVER_IMAGE") or f"{project()}-server:local",
            values.get("OPENDMTQ_TOOLS_IMAGE") or f"{project()}-tools:local"]


# What this copy's containers were made from when this command began to change them (note_images): {the image: its name}.
_ran = {}


def images_run(everyone=False):
    """{an image, by what it is: the name a container of this copy was made from it by}, of every container there is, running or not;
    everyone: of every container on this machine."""
    ensure_own_project()
    ours = [] if everyone else ["--filter", f"label=com.docker.compose.project={project()}"]
    r = subprocess.run(["docker", "ps", "-aq", "--no-trunc", *ours], capture_output=True, text=True)
    containers = r.stdout.split()
    if r.returncode != 0 or not containers:
        return {}
    r = subprocess.run(["docker", "inspect", "-f", "{{.Image}} {{.Config.Image}}", *containers], capture_output=True, text=True)
    return dict(line.split(" ", 1) for line in r.stdout.splitlines() if " " in line)


# What ran until ./opendmtq down took its containers, for the start after it, which may be another version's: in data/state.
IMAGES_FILE = "images.json"


def note_images(stopping=False):
    """Before an update (or a stop, whose containers go) changes what runs: what it ran until now, for old_images. stopping: for a start to
    come, too."""
    path = os.path.join(DATA, "state", IMAGES_FILE)
    with contextlib.suppress(OSError, ValueError, TypeError):
        with open(path, encoding="utf-8") as f:
            _ran.update({str(image): str(name) for image, name in json.load(f).items()})
    _ran.update(images_run())
    if stopping and _ran:
        with contextlib.suppress(OSError), open(path, "w", encoding="utf-8") as f:
            json.dump(_ran, f)


def old_images():
    """What this copy ran before this command and runs no more, and what it built and gave up the name of to a newer build: the
    names of those that have one, the images themselves of the others. (Compose writes the project on each image it builds. One
    that was given another name by someone is theirs.) None that a container of anything on this machine is made from: Docker itself
    keeps the last of an image's names alone."""
    now = images_run(everyone=True)
    found = []
    for image, name in _ran.items():
        if image in now:
            continue
        r = subprocess.run(["docker", "image", "inspect", "-f", "{{json .RepoTags}}", image], capture_output=True, text=True)
        if r.returncode != 0:
            continue
        names = json.loads(r.stdout.strip() or "null") or []
        if name in names or not names:
            found.append(name if names else image)
    r = subprocess.run(["docker", "image", "ls", "-q", "--no-trunc", "--filter", "dangling=true", "--filter",
                        f"label=com.docker.compose.project={project()}"], capture_output=True, text=True)
    return found + [image for image in dict.fromkeys(r.stdout.split()) if image not in now and image not in found]


def remove_images(images):
    """Takes images away, all in one call; how many went. Docker keeps one that a container still uses, another copy's say."""
    if not images:
        return 0
    r = subprocess.run(["docker", "image", "rm", *images], capture_output=True, text=True)
    # An image's lines: "Untagged: <its name>" where it had one, "Deleted: <the image>" and one for each layer that went with it.
    gone = r.stdout.split()
    return sum(1 for image in images if image in gone)


def drop_old_images():
    """Once the server runs: the images it replaced go (old_images). The release before is built or fetched again by who goes back to it."""
    count = remove_images(old_images())
    # Done with: the next stop notes what runs then.
    with contextlib.suppress(OSError):
        os.remove(os.path.join(DATA, "state", IMAGES_FILE))
    if count:
        ok(f"removed {count} image{'s' if count > 1 else ''} this server ran before")


def unused(names):
    """Of images by their names, those no container on this machine is made from, by that name or any other of the same image."""
    now = images_run(everyone=True)
    free = []
    for name in names:
        r = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", name], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip() not in now and name not in now.values():
            free.append(name)
    return free


def service_images():
    """The images compose.yaml names for what .env asks for (the edge's, a database's or a cache's on this PC), besides this copy's two."""
    r = compose("--profile", "tools", *[word for s in backing_services() for word in ("--profile", s)], "config", "--images",
                check=False, capture=True)
    return [name for name in dict.fromkeys((r.stdout or "").split()) if name not in image_names()] if r.returncode == 0 else []


_first_build_said = False


def first_build_notice():
    """Say so before the first image build, which takes a few minutes with no other output. True while an image is still
    to be built for the first time; the words once per command, which builds the tools image first and the server's
    after."""
    global _first_build_said
    r = subprocess.run(["docker", "image", "inspect", *image_names()], capture_output=True)
    if r.returncode != 0:
        if not _first_build_said:
            print("  First run: building the server and tools images. This takes a few minutes.", flush=True)
            _first_build_said = True
        return True
    return False


def project():
    """The compose project of this copy of the repository: its containers are <project>-<service>."""
    return load_env(ENV_FILE).get("COMPOSE_PROJECT_NAME") or DEFAULT_PROJECT


def container(service="server"):
    """The name of one of this copy's containers. Asked before anything is looked up by it: under another copy's name, a
    backup or a restore here would reach that copy's database."""
    ensure_own_project()
    return f"{project()}-{service}"


def project_folder(name):
    """The folder of the copy whose containers carry this project name, or None when no container does."""
    try:
        r = subprocess.run(["docker", "inspect", "-f", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}',
                            f"{name}-server"], capture_output=True, text=True)
    except OSError:
        return None
    return (r.stdout.strip() or None) if r.returncode == 0 else None


def held_elsewhere(name):
    """The other copy's folder when containers under this project name came from anywhere but here, else None. A folder
    that cannot be seen from here still counts: it may be another user's or another WSL distribution's, and taking over
    those containers would replace a running server."""
    folder = project_folder(name)
    if not folder or os.path.realpath(folder) == os.path.realpath(ROOT):
        return None
    return folder


_project_checked = False


def ensure_own_project():
    """Before compose touches anything: two copies under one project name would replace each other's containers. Nothing
    but the containers' names hangs on it (data stays in this folder), so this copy just takes the next free name."""
    global _project_checked
    if _project_checked:
        return
    _project_checked = True
    current = project()
    other = held_elsewhere(current)
    if not other:
        return
    number = 2
    while held_elsewhere(f"{DEFAULT_PROJECT}{number}"):
        number += 1
    name = f"{DEFAULT_PROJECT}{number}"
    save_env(ENV_FILE, {"COMPOSE_PROJECT_NAME": name})
    ok(f"the server in {other} is called {current}: this one is {name} (COMPOSE_PROJECT_NAME in .env)")
    # A copy that moved leaves its containers behind, under the folder it had.
    if not os.path.isdir(other):
        print(f"  If {other} was this copy before it moved, stop what it left running: docker compose -p {current} down")


def compose(*args, extra_env=None, check=True, capture=False, send=None):
    """Run `docker compose <args>` in the repository. send: the text its standard input has; None leaves this command's own."""
    require_docker()
    # A Compose too old for compose.yaml refuses it in its own words, which say nothing of the version needed.
    require_compose()
    ensure_own_project()
    # Compose reads .env itself: in the one form it reads as this program does, whatever an editor left (Notepad's byte
    # order mark, Windows line ends, spaces around "=").
    tidy_env(ENV_FILE)
    cmd = ["docker", "compose", *args]
    # The edge's start, which takes the port: what Docker says against it is put into this program's words.
    edge = args[:1] == ("up",) and "edge" in args and not capture
    r = subprocess.run(cmd, cwd=ROOT, env=compose_env(extra_env), text=True,
                       capture_output=capture, input=send, **({"stderr": subprocess.PIPE} if edge else {}))
    if edge:
        refused = port_refused(r.stderr) if r.returncode != 0 else ""
        if refused:
            die(refused)
        sys.stderr.write(r.stderr or "")
    if check and r.returncode != 0:
        if capture:
            if ended.disk_full(r.stdout + r.stderr):
                die(ended.DISK_FULL)
            sys.stderr.write(r.stdout + r.stderr)
        die(f"`docker compose {' '.join(args)}` failed (exit {r.returncode})")
    return r


# The setting in .env that names the image a service runs in place of the one built here.
NAMED_IMAGES = {"server": "OPENDMTQ_SERVER_IMAGE", "tools": "OPENDMTQ_TOOLS_IMAGE"}


def build(*services, profile=None, strict=False):
    """Build images, or confirm they are up to date. With no network (a LAN server whose router lost the internet, a
    registry down) a build fails even when nothing changed, as Docker asks for the base images' current versions: images
    already here are good enough then, and the server still starts. strict: not for a deploy, which would run the old code
    under the new commit's name. An image .env names is not built: it is fetched where it is not here."""
    values = load_env(ENV_FILE)
    named = {values[key]: service for service in services if values.get(key := NAMED_IMAGES.get(service, ""))}
    if named:
        require_docker()
        for image, service in sorted(named.items()):
            fetch_named(image, service)
    services = [service for service in services if not values.get(NAMED_IMAGES.get(service, ""))]
    if not services:
        return
    first = first_build_notice()
    words = (["--profile", profile] if profile else []) + ["build"] + ([] if first else ["--quiet"]) + list(services)
    r = compose(*words, check=False, capture=not first)
    if r.returncode == 0:
        return
    if first or strict or not images_present():
        if not first:
            sys.stderr.write((r.stdout or "") + (r.stderr or ""))
        die(f"could not build the images (exit {r.returncode}); the first build needs the internet")
    # One command can build more than once (the server's images, then the tools'): one warning is enough.
    global _offline_said
    if not _offline_said:
        warn("could not check the images for updates (no internet?); using the ones already built")
        _offline_said = True


_offline_said = False


def fetch_named(image, service):
    """An image .env names, fetched for the service it is for (compose.yaml says for which processor) where it is not here; where it cannot
    be, what brings it."""
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0:
        return
    step(f"Fetching the image {image}, named in .env")
    r = compose("--profile", "tools", "pull", service, check=False, capture=True)
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0:
        return
    said = [line.strip() for line in (r.stderr or "").splitlines() if line.strip()]
    die(f"the image {image}, named in .env, is not here" + (f" and could not be fetched ({said[-1]})" if said else "") +
        ": docker load or docker pull it first (docs/closed-network.md)")


def images_present():
    """Both of this copy's images are here."""
    return subprocess.run(["docker", "image", "inspect", *image_names()], capture_output=True).returncode == 0


_tools_built = False


def tool(module, *args, extra_env=None, as_invoker=False, service="tools", capture=False, container_env=None):
    """Run one tools-container module (opendmtq_tools.<module>).

    container_env: variables for the module itself, inside the container (extra_env is compose's own, which reaches the
    container only where compose.yaml names it). Their names go on the command line, their values through compose's
    environment, so that a password among them is never in a process list.

    as_invoker runs it with the caller's own uid, even root: the import must read the user's
    folder, which (on WSL's /mnt/c, for one) only that user can read. It still has no
    capabilities and a read-only view of the input.

    service is the compose service to run it in: "tools" sees all of data/; "importer" (for the
    import, which unpacks the owner's archives) sees the folder it imports from, data/content and
    data/apk/base, while the keys, the backups, the database and what phones download are hidden
    from it.

    capture keeps its output (stdout and stderr in the result) instead of showing it, for a caller
    that reads what the module says it did.
    """
    global _tools_built
    # Build (or confirm up to date) once per command, quietly, instead of on every run.
    if not _tools_built:
        make_data_dirs()
        # Shown the first time (minutes), quiet when it only confirms the cache.
        build("tools", profile="tools")
        _tools_built = True
    env = dict(extra_env or {})
    if as_invoker:
        env.update(OPENDMTQ_UID=str(os.getuid()), OPENDMTQ_GID=str(os.getgid()))
        # The import writes data/content and data/apk/base; let the invoking user own them meanwhile.
        own_data_dirs(os.getuid(), os.getgid(), subs=("content", os.path.join("apk", "base")))
    passed = []
    for key, value in (container_env or {}).items():
        env[key] = value
        passed += ["-e", key]
    r = compose("--profile", "tools", "run", "--rm", *passed, service,
                f"opendmtq_tools.{module}", *args, extra_env=env, check=False, capture=capture)
    if as_invoker:
        # Whatever it wrote goes back to the container user.
        own_data_dirs()
    return r


# Where the tools container sees this command line's own modules and the database's schema (both mounted read-only from
# this folder for the database's steps): the image's data layer does the work, and reads the schema this copy has.
CLI_IN_TOOLS = "/opt/opendmtq-cli"
SCHEMA_IN_TOOLS = "/opt/opendmtq-schema"

# The tools container's Python, isolated (-I: nothing of the mounted folders' own is imported by accident), running one
# step of cli/opendmtq_cli/db.py: the step's inputs on its standard input, its answer one JSON line.
DB_STEP_BOOT = (f"import sys; sys.path.insert(0, {CLI_IN_TOOLS!r}); from opendmtq_cli.db import main; "
                "sys.exit(main())")


def tools_mounts():
    """compose run's options that give the tools container this command line's modules and the schema, and the
    variable that tells the data layer where the schema is."""
    return (["-v", f"{os.path.join(ROOT, 'cli')}:{CLI_IN_TOOLS}:ro",
             "-v", f"{os.path.join(ROOT, 'server', 'schema')}:{SCHEMA_IN_TOOLS}:ro"],
            {"OPENDMTQ_SCHEMA": f"{SCHEMA_IN_TOOLS}/schema.json"})


# The database and cache services of this PC's own that compose.yaml has, each under a profile of its name: .env asks for
# them in COMPOSE_PROFILES (./opendmtq db use and cache use write it).
BACKING = ("mariadb", "postgres", "valkey")
# Those this command started (backing_up), for its end (backing_left).
_backing_started = []


def every_profile():
    """The words that name every service there is to Docker Compose, whatever .env asks for now: its profiles, and any more .env has (a
    profile named on the command line takes the place of those)."""
    asked = [p.strip() for p in load_env(ENV_FILE).get("COMPOSE_PROFILES", "").split(",") if p.strip()]
    return [word for p in dict.fromkeys(("tools", *BACKING, *asked)) for word in ("--profile", p)]


def backing_services():
    """The database and cache services of this PC's own that .env asks for, in compose.yaml's order."""
    asked = [p.strip() for p in load_env(ENV_FILE).get("COMPOSE_PROFILES", "").split(",")]
    return [s for s in BACKING if s in asked]


def health_of(service):
    """A service's container's health as its own check says it ('healthy', 'starting', 'unhealthy'), its state where it
    has no check, or None where there is no container."""
    r = subprocess.run(["docker", "inspect", "-f", "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
                        container(service)], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def backing_up():
    """Each database or cache service of this PC's own that .env asks for, answering before a step reads the database: a
    step runs in a container of its own that starts none of them (--no-deps), and after ./opendmtq down there is none, so
    its name was not found. Started where it is not running, and waited for until its own check says healthy (compose up
    --wait). Those it started are noted: the command's end stops them again where the server does not run
    (backing_left)."""
    waiting = [s for s in backing_services() if health_of(s) != "healthy"]
    if not waiting:
        return
    started = [s for s in waiting if container_state(s) != "running"]
    profiles = [word for s in waiting for word in ("--profile", s)]
    r = compose(*profiles, "up", "-d", "--wait", *waiting, check=False, capture=True)
    _backing_started.extend(s for s in started if s not in _backing_started)
    if r.returncode != 0:
        # Compose's own words first (an image it could not pull, a check that failed), then which service and where its
        # log is.
        sys.stderr.write((r.stdout or "") + (r.stderr or ""))
        die(f"the {' and '.join(waiting)} service of this PC's own did not start: ./opendmtq logs {waiting[0]} says more")


def backing_left():
    """At a command's end: the database and cache services it started (backing_up) stopped again where the server does
    not run, so that a backup or a look after ./opendmtq down leaves them as down did; with the server running they are
    its own, and stay."""
    started = list(_backing_started)
    del _backing_started[:]
    if not started:
        return
    try:
        if container_state("server") == "running":
            return
        still = [s for s in started if container_state(s) == "running"]
        if still:
            compose(*[word for s in still for word in ("--profile", s)], "stop", *still, check=False, capture=True)
    except SystemExit:
        # Docker gone meanwhile: nothing to stop with, and the command's own end comes first.
        pass


def db_step(step):
    """One step of the database's commands (cli/opendmtq_cli/db.py main()) in the tools container, whose Python has the
    data layer and the drivers: step is its JSON, which goes in on standard input (a password in it never stands on a
    command line or among the container's variables, and a certificate in it may be longer than a variable can be). Its
    output captured: the step's answer is its last line. This server's own database or cache service answers first
    (backing_up)."""
    global _tools_built
    # The image built (or confirmed up to date) once per command, as tool() does.
    if not _tools_built:
        make_data_dirs()
        build("tools", profile="tools")
        _tools_built = True
    backing_up()
    mounts, env = tools_mounts()
    passed = []
    for key in env:
        passed += ["-e", key]
    # -T: no terminal, whose standard input would not be the step.
    return compose("--profile", "tools", "run", "--rm", "--no-deps", "-T", *mounts, *passed, "--entrypoint", "python3", "tools",
                   "-I", "-c", DB_STEP_BOOT, extra_env=env, check=False, capture=True, send=step)


def run_bundle():
    """arm32/bundle.sh, with its output on the screen. Its exit status."""
    require_docker()
    return subprocess.run([os.path.join(ROOT, "arm32", "bundle.sh"), os.path.join(DATA, "apk", "arm32")], check=False).returncode


def container_state(service="server"):
    """'running', another docker state, or None when this copy has no such container."""
    require_docker()
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}}", container(service)],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def last_start(service="server"):
    """This copy's container's last start, as Docker and its log tell it: {"ended", "code" (its exit status), "memory" (the system ended
    it for lack of memory), "log" (ended.lines_of)}; None when there is no such container."""
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}} {{.RestartCount}} {{.State.StartedAt}}",
                        container(service)], capture_output=True, text=True)
    told = r.stdout.split()
    if r.returncode != 0 or len(told) != 5:
        return None
    state, code, memory, again, since = told
    # One that Docker starts again each time it ends (RESTART) runs between two ends: the start that ended is the one before.
    ended_before = state == "running" and again != "0"
    log = subprocess.run(["docker", "logs", "--timestamps", "--tail", "200", "--until" if ended_before else "--since", since,
                          container(service)], capture_output=True, text=True, errors="replace")
    return {"ended": state != "running" or ended_before, "code": 1 if ended_before else int(code), "memory": memory == "true",
            "log": ended.lines_of(log.stdout, log.stderr)}


def port_busy(port):
    """True when something on this machine already answers on the port, on any of its addresses."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0 or ports.why_not(port) == "taken"


def port_problem():
    """Why the edge cannot have the server's port, in words, before anything is started for it; "" when it can: nothing has it, or this
    copy's own containers do. A port the system keeps from this user is Docker's to take, not theirs."""
    values = load_env(ENV_FILE)
    port = listen_port(values)
    if ports.why_not(port, values.get("BIND_ADDRESS") or "0.0.0.0") != "taken" or edge_holds(port) or admin_holds(port):
        return ""
    return port_taken(port)


def port_holder(port):
    """What has a port on this computer, where it tells: a container's name, else a program's; "" where it does not."""
    r = subprocess.run(["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"], capture_output=True, text=True)
    names = r.stdout.split() if r.returncode == 0 else []
    return f"the container {names[0]}" if names else ports.holder(port)


def port_taken(port):
    """The words for the server's port where something else has it: what, and the two ways on."""
    return (f"{ports.words(port, 'taken', port_holder(port))}. Stop that, or move the server: ./opendmtq port {free_port(port + 1)}. "
            "./opendmtq up starts it then")


def port_refused(said):
    """What Docker says as it cannot publish the server's port, in this program's words; "" for words of anything else. The edge it has
    made by then has no network and would start again without one: it goes, and the next start makes it."""
    why = ports.docker_refused(said or "")
    if not why:
        return ""
    compose("rm", "-sf", "edge", check=False, capture=True)
    values = load_env(ENV_FILE)
    port = listen_port(values)
    if why == "taken":
        return port_taken(port)
    return ports.words(port, why, address=values.get("BIND_ADDRESS", "")) + (
        "" if why == "absent" else f". ./opendmtq port {free_port(max(port, DEFAULT_PORT - 1) + 1)} moves the server to another; ./opendmtq up starts it then")


def edge_ports():
    """The ports this copy's own edge proxy answers on, none while it does not run."""
    r = subprocess.run(["docker", "port", container("edge"), "8790/tcp"], capture_output=True, text=True)
    return {int(port) for line in r.stdout.splitlines() if (port := line.rsplit(":", 1)[-1].strip()).isdigit()} if r.returncode == 0 else set()


def edge_holds(port):
    """True when this copy's own edge proxy is what answers on the port."""
    return port in edge_ports()


def admin_holds(port):
    """True when this copy's own admin pages hold the port on this machine: a server set up before 0.11.0 published them
    on a port of their own (127.0.0.1:ADMIN_PORT), which an update moves the server to."""
    r = subprocess.run(["docker", "port", container("admin"), "8000/tcp"], capture_output=True, text=True)
    return r.returncode == 0 and any(line.rsplit(":", 1)[-1].strip() == str(port) for line in r.stdout.splitlines())


def free_port(start):
    """The first port from `start` on that nothing answers on."""
    port = start
    while port < 65535 and port_busy(port):
        port += 1
    return port


# Where Windows keeps PowerShell, for when it is not on PATH: sudo resets PATH, and
# appendWindowsPath=false in /etc/wsl.conf leaves Windows out of it.
WINDOWS_POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"


def powershell(script, timeout=60):
    """Run PowerShell on the Windows side of WSL; returns CompletedProcess or None if unavailable."""
    exe = shutil.which("powershell.exe") or (WINDOWS_POWERSHELL if os.path.isfile(WINDOWS_POWERSHELL) else None)
    if not exe:
        return None
    # PowerShell writes in the console's code page (949 on a Korean Windows, for one); ask for UTF-8
    # so names outside ASCII, like a profile folder's, come through. Anything else is replaced, not fatal.
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script
    try:
        r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return subprocess.CompletedProcess(r.args, r.returncode, r.stdout.decode("utf-8", "replace"),
                                       r.stderr.decode("utf-8", "replace"))


def _ps_text(text):
    """text as a PowerShell string literal."""
    return "'" + text.replace("'", "''") + "'"


def firewall_rule_present(port, internet):
    """True when the Windows rule for the port exists with the right scope; None when unknown."""
    r = powershell(f"$r = Get-NetFirewallRule -DisplayName '{firewall_rule_name(port)}' -EA SilentlyContinue | "
                   "? Enabled -eq 'True'; if ($r) { ($r | Get-NetFirewallAddressFilter).RemoteAddress } "
                   "else { 'none' }")
    if r is None or r.returncode != 0:
        return None
    scope = r.stdout.strip()
    # Exposed needs "Any"; LAN-only needs "LocalSubnet" (an "Any" rule would also work, but is wider).
    return scope == ("Any" if internet else "LocalSubnet")


def firewall_rule_exists(port):
    """True when Windows has this server's rule for the port (in any scope), False when not, None when unknown. Read
    without administrator rights: only a rule that is there is then removed with them."""
    r = powershell(f"if (Get-NetFirewallRule -DisplayName {_ps_text(firewall_rule_name(port))} -EA SilentlyContinue) "
                   "{ 'yes' } else { 'no' }")
    if r is None or r.returncode != 0:
        return None
    return r.stdout.strip() == "yes"


def firewall_command(port=DEFAULT_PORT, internet=False, remove=False, replaces=None):
    """cli/firewall.ps1 as one PowerShell command, with its parameters: the script as a script block, called with them as
    -File would pass them (its param() block takes them, its exit codes end the PowerShell that runs it). Its comment and
    blank lines are left out, the code as it is: the command goes on the elevated PowerShell's command line, through
    ShellExecute, whose parameters some Windows versions cut at 2,048 characters."""
    with open(os.path.join(ROOT, "cli", "firewall.ps1"), encoding="utf-8") as f:
        # Each line without the spaces around it (a line's ending backtick stays its last character).
        lines = [line.strip() for line in f.read().splitlines()]
    code = [line for line in lines if line and not line.startswith("#")]
    # Numbers made numbers here and switches by name: nothing typed reaches the command.
    params = ["-Port", str(int(port))]
    if internet:
        params.append("-Internet")
    if remove:
        params.append("-Remove")
    if replaces and int(replaces) != int(port):
        params += ["-Replaces", str(int(replaces))]
    return "& {\n" + "\n".join(code) + "\n} " + " ".join(params)


def run_firewall_script(port=DEFAULT_PORT, internet=False, remove=False, replaces=None):
    """Run cli/firewall.ps1 elevated (Windows shows one UAC prompt). replaces: the port this server used until now.

    The script goes inside the elevated PowerShell's own command (-EncodedCommand), never as a file: a copy in the
    user's temp folder could be swapped by any program of the same user while Windows asks for permission, and the
    swap would run as administrator.

    Returns None on success, else what went wrong (with the way to do it by hand).
    """
    by_hand = "run cli/firewall.ps1 as administrator yourself"
    # OPENDMTQ_NO_FIREWALL: no command asks Windows to change its firewall, whichever it is (up, setup, expose, port,
    # uninstall, firewall). The repository's tests set it for every command they run on this computer, so that a test
    # on a WSL machine never changes that Windows' firewall or brings up its administrator prompt.
    if os.environ.get("OPENDMTQ_NO_FIREWALL"):
        return f"skipped, as OPENDMTQ_NO_FIREWALL asks; {by_hand}"
    try:
        command = firewall_command(port, internet, remove, replaces)
    except OSError as e:
        return f"cannot read cli/firewall.ps1 ({e}); {by_hand}"
    # PowerShell takes an encoded command as Base64 of its UTF-16LE text: one argument, no quoting, nothing to read
    # from anywhere else.
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    script_args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
    # The exit code comes back as text: WSL keeps only its low 8 bits, and PowerShell's own failures
    # (-196608 for a command it cannot start) would read as 0.
    r = powershell("try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
                   f"-ArgumentList {','.join(_ps_text(a) for a in script_args)}; 'exit ' + $p.ExitCode }} "
                   "catch { 'declined' }", timeout=300)
    if r is None:
        return f"cannot reach Windows PowerShell from here; {by_hand}"
    result = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    if result == "exit 0":
        return None
    if result == "declined":
        return f"Windows did not get administrator permission (declined?); {by_hand}"
    return f"cli/firewall.ps1 failed ({result or 'no answer from PowerShell'}); {by_hand}"

#!/usr/bin/env bash
# The life of a server without containers that people sign in to through services: tests/signin/life.sh's, as it goes on a Linux
# install and, with --windows, on the Windows bundle under Wine. A container stands in for the server's computer: the install as
# the README's one command makes it, or the bundle unpacked. A first start, a stop and a start, a move to MariaDB and back, a
# backup made and restored on the Backups page, and put back at the command line after the database's file was damaged, the
# database deleted, uninstalled with its data kept and installed again, another port, and its backup restored on a second
# computer. After each (tests/signin/life.py): the owner and an account of the server's own sign in; Keycloak's and OpenLDAP's
# people do, to the accounts they had, or the tile says what has to be done, which is then done. The services are the ones
# tests/signin/run.sh starts.
#
# Usage: tests/signin/life_host.sh [--windows] [--from RELEASE]
#   --from RELEASE  the start alone, from that release (v0.12.0, v0.11.4; needs git with its tag): installed as its own README said
#                   and run, this tree's over it, the services set then
#   DISTRO          the Linux (default ubuntu:24.04; debian:12, ubuntu:22.04)
#   BUNDLE          the Windows bundle's folder (default _work/windows/OpenDMTQ: host/windows/build.sh makes it), with --from
#                   also OLD_BUNDLE, the release's unpacked, and
#   WINE_IMAGE      the image with Wine (default opendmtq-wine:$TAG: tests/windows/wine.sh makes it)
#   NAME_PREFIX, TAG, SIGNIN_SUBNET   as tests/signin/run.sh takes them; KEEP=1 leaves everything up
# Needs Docker. Wine is not Windows: the bundle's copy is changed for it as tests/windows/wine.sh says.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
WHERE=linux FROM=
while [ $# -gt 0 ]; do
  case "$1" in
    --windows) WHERE=windows; shift ;;
    --from) FROM=$2; shift 2 ;;
    *) echo "life_host.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
export NAME_PREFIX=${NAME_PREFIX:-odq} TAG=${TAG:-local}
NET=$NAME_PREFIX-signin-net
TLS=${TMPDIR:-/tmp}/$NAME_PREFIX-signin-tls
PASSWORD=Made-up-1
OWNER_PASSWORD=the-owners-own-pass
DATABASE_PASSWORD="made-up-database-pass"
NAME=dmtq.example.test
DISTRO=${DISTRO:-ubuntu:24.04}
BUNDLE=${BUNDLE:-$ROOT/_work/windows/OpenDMTQ}
WINE_IMAGE=${WINE_IMAGE:-opendmtq-wine:$TAG}
MARIADB=$NAME_PREFIX-signin-life-mariadb
IMAGE=$NAME_PREFIX-signin-pc:$(echo "$DISTRO" | tr ':/' '--')
WORK=$(mktemp -d)
failures=0

pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }
# expect <name> <command...>: PASS when the command succeeds, its words shown where it does not.
expect() {
  local name=$1
  shift
  if "$@" > "$WORK/last.log" 2>&1; then pass "$name"; else
    fail "$name"
    tail -n 25 "$WORK/last.log" | sed 's/^/    /'
  fi
}

cleanup() {
  docker rm -f -v "$NAME_PREFIX-signin-life-a" "$NAME_PREFIX-signin-life-b" "$MARIADB" >/dev/null 2>&1 || true
  docker image rm "$IMAGE" >/dev/null 2>&1 || true
  rm -rf "$WORK"
  "$ROOT/tests/signin/run.sh" --down
}
[ -n "${KEEP:-}" ] || trap cleanup EXIT

# ------------------------------------------------------------------------------ the two computers

if [ "$WHERE" = linux ]; then
  # A user who may use sudo without a password, as tests/host/database.sh has.
  docker build -q -t "$IMAGE" - >/dev/null <<EOF
FROM $DISTRO
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo ca-certificates curl >/dev/null \
    && useradd -m -s /bin/bash player && echo 'player ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/player
EOF
  AS=(-u player)
  # inside <command>: as that user, in the install's folder where there is one.
  inside() { docker exec -u player -w /home/player -e OPENDMTQ_NO_FIREWALL=1 -e PEOPLES_PASSWORD="$PASSWORD" "$PC" bash -lc "cd OpenDMTQ 2>/dev/null; $1"; }
  computer() {
    docker run -d --name "$PC" --network "$NET" --add-host "$NAME:127.0.0.1" "$IMAGE" sleep infinity >/dev/null
    tar -C "$ROOT" --exclude=./data --exclude=./_work --exclude=./.host --exclude=./.git --exclude=./.env --exclude=__pycache__ \
      --transform 's,^\.,openDMTQ-main,' -czf - . | docker exec -i -u player "$PC" sh -c 'cat > /tmp/release.tar.gz'
    tar -C "$ROOT" -cf - host/get.sh | docker exec -i -u player "$PC" tar -C /tmp -xf -
    if [ -n "$FROM" ]; then
      git -C "$ROOT" archive --prefix="openDMTQ-${FROM#v}/" "$FROM" | gzip | docker exec -i -u player "$PC" sh -c 'cat > /tmp/old.tar.gz'
      git -C "$ROOT" show "$FROM:host/get.sh" | docker exec -i -u player "$PC" sh -c 'cat > /tmp/old-get.sh'
    fi
  }
  # The one command, up to where it would start the setup. (Over a folder that kept its data: installed again.)
  installs() {
    expect "$1" timeout 1200 docker exec -u player -w /home/player "$PC" bash -lc \
      "cat /tmp/${2:-host/get.sh} | OPENDMTQ_TARBALL=file:///tmp/${3:-release.tar.gz} OPENDMTQ_DIR=\$HOME/OpenDMTQ OPENDMTQ_NO_SETUP=1 bash"
  }
  installs_release() { installs "$FROM installed" old-get.sh old.tar.gz; }
  content() { inside 'mkdir -p data/content && php tests/ui/make_content.php "$PWD/data/content"' >/dev/null; }
  command_line() { inside "./opendmtq $*"; }
  starts() { expect "started" command_line start; }
  stops() { expect "stopped" command_line stop; }
  stops_release() { stops; }
  uninstalls() { expect "uninstall --keep-data" command_line uninstall --keep-data --yes; }
  # run <life.py's stage> <when> [more]
  run() { inside ".host/venv/bin/python /tmp/look/life_here.py . $(printf '%q ' "$@")"; }
else
  AS=()
  inside() { docker exec -e OPENDMTQ_NO_FIREWALL=1 -e PEOPLES_PASSWORD="$PASSWORD" "$PC" bash -c "cd \"\$D\" 2>/dev/null; $1"; }
  computer() {
    # Its user's name has Korean letters, and so has the folder the bundle lies in.
    docker run -d --name "$PC" --network "$NET" --add-host "$NAME:127.0.0.1" -e WINEDEBUG=-all -e LANG=ko_KR.UTF-8 -e USER=홍길동 \
      -e WINEUSERNAME=홍길동 -e WINEPREFIX=/tmp/wine -e D="/tmp/wine/drive_c/users/홍길동/Open DMTQ" \
      -e WINEDLLOVERRIDES="vcruntime140=n;vcruntime140_1=n" -v "$BUNDLE:/bundle:ro" -v "${OLD_BUNDLE:-$BUNDLE}:/old:ro" -v "$ROOT:/repo:ro" "$WINE_IMAGE" sleep infinity >/dev/null
    docker exec "$PC" bash -c 'wine cmd /c ver' >/dev/null 2>&1 || true
  }
  # (Unpacked over what is there, as the guide says of an update too.)
  installs() {
    expect "$1" inside 'mkdir -p "$D" && cp -r '"${2:-/bundle}"'/. "$D" && cd "$D" && rm -f runtime/python/_wmi.pyd \
      && sed -i "/runtime\/python\/_wmi\.pyd$/d" app/MANIFEST.sha256'
  }
  installs_release() { installs "$FROM installed" /old; }
  # Its window closed.
  stops_release() { inside 'wineserver -k; sleep 3' || true; }
  content() { inside 'mkdir -p data/content && php /repo/tests/ui/make_content.php "$PWD/data/content"' >/dev/null; }
  # Through a pipe: under Wine, Python cannot start with its output sent to a file. The pipe is read to the program's end, not to
  # its own: Wine's services, which a program starts with it where none run any more, hold it open after it.
  UNTIL_ENDED="awk '/^ended [0-9]+\$/ { exit \$2 } { gsub(/\r/, \"\"); print }'"
  command_line() { inside "{ timeout 900 wine OpenDMTQ.exe $* 2>&1; echo ended \$?; } | $UNTIL_ENDED"; }
  # As a double-click does; whether it answers is the next look's.
  starts() { docker exec -d "$PC" bash -c 'cd "$D" && OPENDMTQ_NO_FIREWALL=1 wine OpenDMTQ.exe 2>&1 | cat > /tmp/run.log'; }
  gone() {
    expect "and nothing of it is left running" inside 'for _ in $(seq 120); do
      grep -qaiE "httpd\.exe|php[a-z-]*\.exe|opendmtq\.exe" /proc/[0-9]*/cmdline 2>/dev/null || exit 0; sleep 1; done; exit 1'
  }
  # Stopped on the Maintenance page, and every program of it gone.
  stops() {
    look stop "stopped on the admin pages"
    gone
  }
  # Its window closes, and a script of its own then empties the folder but for data and .env. (Wine's cmd finds nothing where the
  # script looks for what is in the folder, a quoted path with a star, which Windows' does: done here in its place.)
  uninstalls() {
    expect "uninstall --keep-data" command_line uninstall --keep-data --yes
    gone
    inside 'find . -mindepth 1 -maxdepth 1 ! -name data ! -name .env -exec rm -rf {} +'
  }
  run() { inside "{ wine runtime/python/python.exe 'Z:\\tmp\\look\\life_here.py' app $(printf '%q ' "$@") 2>&1; echo ended \$?; } | $UNTIL_ENDED"; }
fi

# The computer that the functions are about.
at() { PC=$NAME_PREFIX-signin-life-$1; }

# Its settings with its port, and the stand-in game files.
set_up() {
  inside "printf 'PUBLIC_HOST=%s\nLISTEN_PORT=%s\nADMIN_PASSWORD=%s\n' '$NAME:$1' '$1' '$OWNER_PASSWORD' > .env"
  content
}

# A look at it: look <stage of life.py> <when> [more], run where its admin pages run, with their settings.
look() {
  tar -C "$ROOT/tests/signin" -cf - check.py life.py life_here.py -C "$TLS" ca.pem other.pem \
    | docker exec -i "$PC" sh -c 'mkdir -p /tmp/look && tar -x -C /tmp/look --no-same-owner && chmod -R a+rwX /tmp/look'
  run "$@" | tee "$WORK/look.txt" || true
  failures=$((failures + $(grep -c '^FAIL' "$WORK/look.txt" || true)))
  # (A look that ended before its first line is a failure too.)
  grep -q '^PASS' "$WORK/look.txt" || fail "$2: nothing was looked at"
}

# ------------------------------------------------------------------------------ a server's life

"$ROOT/tests/signin/run.sh" --up
if [ -n "$FROM" ]; then
  # The release, set up and run; an account of its own, as it kept one; then this tree over it.
  at a
  computer
  installs_release
  set_up 8791
  starts
  expect "$FROM answers" inside "for _ in \$(seq 300); do curl -sf -m 5 -o /dev/null http://127.0.0.1:8791/opendmtq/health.php && exit 0; sleep 1; done; exit 1"
  stops_release
  docker exec -i "${AS[@]}" "$PC" bash -c 'cd "${D:-/home/player/OpenDMTQ}" && python3 -' <<'EOF'
import hashlib, sqlite3, time
salt = bytes(range(16))
kept = "pbkdf2_sha256$600000$" + salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", b"friends-own-pass", salt, 600000).hex()
with sqlite3.connect("data/state/dmtq.db3") as con:
    con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES ('friend', ?, '', 0, ?)", (kept, int(time.time())))
EOF
  installs "this tree installed over it"
  starts
  look first "updated from $FROM"
  look set "updated from $FROM, two services set"
  # And back, as the guide says it: the newer tables' file aside, that release over this one, and on its Backups page the backup that
  # this one's first start made of them as they were.
  before=$(inside 'ls data/backups | grep -e -update' || true)
  expect "the first start kept the database of $FROM as it was: $before" test -n "$before"
  rows() { inside "python3 -c \"import glob, sqlite3; con = sqlite3.connect(glob.glob('data/$1/dmtq.db3')[0]); print(*(con.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0] for t in ('SiteUser', 'IdentityProvider')))\"" | tr -d '\r'; }
  played=$(rows state)
  stops
  expect "the stop left the database in one file" inside 'cd data/state && test -s dmtq.db3 && ! ls dmtq.db3-* 2>/dev/null'
  # (The guide's Windows line is the same steps in PowerShell.)
  expect "its files put aside" inside 'aside=data/newer-$(date +%Y%m%d-%H%M%S) && mkdir "$aside" && mv data/state/dmtq.db3* "$aside"'
  installs_release
  starts
  cat > "$WORK/back.sh" <<'EOF'
at=http://127.0.0.1:8791/opendmtq
web() { curl -sL -m 120 -c /tmp/jar -b /tmp/jar -H "Origin: http://127.0.0.1:8791" "$@"; }
up() { curl -sf -m 5 -o /dev/null $at/health.php && [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' $at/admin/login)" = 200 ]; }
for _ in $(seq 300); do up && break; sleep 1; done
web -o /dev/null $at/admin/login
web -o /dev/null --data-urlencode name=admin --data-urlencode "password=$OWNER_PASSWORD" $at/admin/login
token=$(web $at/admin/backups | grep -o 'name="csrf" value="[^"]*"' | head -n 1 | cut -d'"' -f4)
web -o /tmp/restored.html --data-urlencode "csrf=$token" -d action=restore "$at/admin/backups/$BEFORE"
rm -f /tmp/jar
for _ in $(seq 60); do
  web -o /dev/null $at/login.php
  web -o /dev/null -d user=friend -d password=friends-own-pass -d next=/opendmtq/ $at/login.php
  web $at/me.php | tr -d '\n' | grep -qE '>[[:space:]]*friend[[:space:]]*<' && exit 0
  sleep 2
done
sed 's/<[^>]*>//g' /tmp/restored.html | grep . | head -n 40
exit 1
EOF
  comes_back() { docker exec -i "${AS[@]}" -e BEFORE="$before" -e OWNER_PASSWORD="$OWNER_PASSWORD" "$PC" bash -s < "$WORK/back.sh"; }
  expect "back to $FROM with the backup made before the update: its account signs in" comes_back
  expect "the newer tables' file is whole ($played)" test "$(rows 'newer-*')" = "$played"
  echo "$([ $failures = 0 ] && echo PASS || echo FAIL) sign-in services on a server updated from $FROM ($WHERE): $failures failure(s)"
  exit $((failures > 0))
fi

docker run -d --name "$MARIADB" --network "$NET" -e MARIADB_RANDOM_ROOT_PASSWORD=1 -e MARIADB_DATABASE=opendmtq -e MARIADB_USER=opendmtq \
  -e MARIADB_PASSWORD="$DATABASE_PASSWORD" mariadb:10.11.19 >/dev/null
at a
computer
installs "installed"
set_up 8791
starts
look first "a new server"
look set "two services set"
stops
starts
look all "stopped and started again"
# (By its number: a program under Wine asks the system's resolver, which knows no container's name.)
look move "moved to MariaDB on the Server page" mysql "$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$MARIADB")" \
  "$DATABASE_PASSWORD"
look all "moved to MariaDB"
expect "a backup at the command line" command_line backup
there=$(inside 'ls -t data/backups | grep -e -manual | head -n 1' | tr -d '\r')
expect "put back at the command line on MariaDB, the server running" command_line restore "$there"
look all "its own backup restored on MariaDB at the command line"
look move "moved back to SQLite's file on the Server page" sqlite
look all "and back to SQLite's file"
look backup "with two services"
made=$(tail -n 1 "$WORK/look.txt")
look restore "its own backup" "$made"
look all "its own backup restored"
# The file's first bytes gone while the server was stopped: its start names the command that puts a backup back, which does. (The key
# of the services' secrets was in that file alone.)
stops
inside 'dd if=/dev/zero of=data/state/dmtq.db3 bs=4096 count=1 conv=notrunc 2>/dev/null; rm -f data/state/dmtq.db3-wal data/state/dmtq.db3-shm'
command_line run > "$WORK/damaged.txt" 2>&1 || true
expect "a damaged database: the start names the command that puts a backup back" sh -c "tr -d '\r' < '$WORK/damaged.txt' | tr '\n' ' ' | tr -s ' ' \
  | grep -q \"the database is damaged ([^)]*). The newest backup puts the data back: [^ ]* restore opendmtq-server-backup-\" || { cat '$WORK/damaged.txt'; exit 1; }"
command_line restore "$made" > "$WORK/restored.txt" 2>&1 || true
expect "restore at the command line puts it back, and names the secrets to be entered again" sh -c "tr -d '\r' < '$WORK/restored.txt' | tr '\n' ' ' | tr -s ' ' \
  | grep -q 'ok restored $made.*signin change \"Office\" --client-secret-file -.*signin change \"Library\" --bind-password-file -' || { cat '$WORK/restored.txt'; exit 1; }"
starts
look keyless "a damaged database, its backup put back at the command line"
inside 'cat "data/backups/'"$made"'"' > "$WORK/kept.tar.gz"
expect "delete-data database" command_line delete-data database --yes
look deleted "the database deleted"
uninstalls
expect "its programs are gone, its data is there" inside '[ ! -e app ] && [ ! -e host ] && [ -s .env ] && [ -s data/state/dmtq.db3 ]'
installs "installed again"
starts
look all "uninstalled with the data kept, and installed again"
stops
expect "port 8792" command_line port 8792
starts
look moved "at another address"
# The second computer, new, beside it: the first one's backup put there.
at b
computer
installs "installed on a second computer"
set_up 8793
starts
look new "another server, new"
docker exec -i "$PC" sh -c 'cat > /tmp/kept.tar.gz && chmod a+r /tmp/kept.tar.gz' < "$WORK/kept.tar.gz"
inside "mkdir -p data/backups && cp /tmp/kept.tar.gz 'data/backups/$made'"
look restore "the first server's backup" "$made" Office Library
look secrets "the first server's backup restored on it"

what=$([ "$WHERE" = linux ] && echo "an install on $DISTRO" || echo "the Windows bundle under Wine")
echo "$([ $failures = 0 ] && echo PASS || echo FAIL) the life of $what with sign-in services: $failures failure(s)"
exit $((failures > 0))

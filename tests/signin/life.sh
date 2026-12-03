#!/usr/bin/env bash
# The life of a Docker Compose server that people sign in to through services, as its owner goes through it on the command line:
# a first start, a stop and a start, a move to MariaDB, to PostgreSQL and back to SQLite, a backup restored on it, the database
# deleted and that backup restored after people signed in again, uninstalled with its data kept and installed again, another
# address, and its backup restored on another server, a new one and one whose services were set up already. After
# each (tests/signin/life.py): the owner and an account of the server's own sign in, as they always do; Keycloak's and OpenLDAP's
# people do, to the accounts they had, or the tile says what has to be done, which is then done. The services are the ones
# tests/signin/run.sh starts; the servers are folders of this tree with the pages' stand-in game files, under Compose projects of
# their own.
#
# Usage: tests/signin/life.sh [--from RELEASE]
#   --from RELEASE  the start alone, from that release (v0.12.0, v0.11.4): set up and run, this tree put over it, the services
#                   set then, the backup the release made when it stopped restored, and back to that release with the backup this
#                   tree made before it changed the database (needs git with that tag)
#   PORT            the servers' ports: this one and the two after it (default 18751)
#   NAME_PREFIX, TAG, SIGNIN_SUBNET   as tests/signin/run.sh takes them; KEEP=1 leaves everything up
#   NO_BUILD=1      this tree's images are those already tagged opendmtq-server:$TAG and opendmtq-tools:$TAG
# Needs Docker with Compose.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
FROM=
while [ $# -gt 0 ]; do
  case "$1" in
    --from) FROM=$2; shift 2 ;;
    *) echo "life.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
PORT=${PORT:-18751}
export NAME_PREFIX=${NAME_PREFIX:-odq} TAG=${TAG:-local}
NET=$NAME_PREFIX-signin-net
TLS=${TMPDIR:-/tmp}/$NAME_PREFIX-signin-tls
PASSWORD=Made-up-1
OWNER_PASSWORD=the-owners-own-pass
NAME=dmtq.example.test
WORK=$(mktemp -d)
failures=0

pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }

# The server that the functions below are about: server <a or b> <its port>.
server() {
  PROJECT=$NAME_PREFIX-signin-life-$1 SRV=$WORK/$1/OpenDMTQ AT=$2
}
# Its command line, in its folder, as its owner runs it; never changing Windows' firewall on a WSL machine.
cli() { (cd "$SRV" && OPENDMTQ_NO_FIREWALL=1 ./opendmtq "$@"); }
# One command of it, its words shown only where it fails.
runs() {
  if cli "$@" > "$WORK/last.log" 2>&1; then pass "./opendmtq $*"; else
    fail "./opendmtq $*"
    sed 's/^/    /' "$WORK/last.log"
  fi
}

# Started, whatever it says about the phone app, for which these servers have no client.
starts() {
  cli up --no-firewall > "$WORK/up.log" 2>&1 || true
  if grep -q 'ok    server up' "$WORK/up.log"; then pass "./opendmtq up"; else
    fail "./opendmtq up"
    sed 's/^/    /' "$WORK/up.log"
  fi
}

# An older release on a newer one's database: it does not serve, and the file is as it was.
starts_not() {
  cli up --no-firewall > "$WORK/up.log" 2>&1 || true
  if ! grep -q 'ok    server up' "$WORK/up.log"; then pass "$1"; else
    fail "$1"
    sed 's/^/    /' "$WORK/up.log"
  fi
}

cleanup() {
  local s
  for s in a b; do
    server "$s" 0
    (cd "$SRV" 2>/dev/null && COMPOSE_PROJECT_NAME=$PROJECT docker compose --profile '*' down -v --remove-orphans >/dev/null 2>&1) || true
    docker ps -aq --filter "name=^$PROJECT-" | xargs -r docker rm -f -v >/dev/null 2>&1 || true
  done
  # What the containers wrote belongs to their user: removed from inside an image.
  docker run --rm -u 0 -v "$WORK:/w" --entrypoint sh nginxinc/nginx-unprivileged:1.27.5-alpine -c 'rm -rf /w/* /w/.[!.]*' >/dev/null 2>&1 || true
  for s in a b; do docker image rm "$NAME_PREFIX-signin-life-$s-server:local" "$NAME_PREFIX-signin-life-$s-tools:local" >/dev/null 2>&1 || true; done
  rm -rf "$WORK" 2>/dev/null || true
  "$ROOT/tests/signin/run.sh" --down
}
[ -n "${KEEP:-}" ] || trap cleanup EXIT

# This tree in the server's folder, as a clone or a release's zip unpacks, in place of what is there (its data and .env stay). And
# what puts the admin pages on the services' network, where this computer's port is the server's address.
put_this_tree() {
  mkdir -p "$SRV"
  find "$SRV" -mindepth 1 -maxdepth 1 ! -name data ! -name .env -exec rm -rf {} +
  tar -C "$ROOT" --exclude=./data --exclude=./_work --exclude=./.host --exclude=./.git --exclude=./.env -cf - . | tar -x -C "$SRV"
  if [ "${NO_BUILD:-0}" = 1 ]; then
    docker tag "opendmtq-server:$TAG" "$PROJECT-server:local"
    docker tag "opendmtq-tools:$TAG" "$PROJECT-tools:local"
  fi
  cat > "$SRV/compose.override.yaml" <<EOF
services:
  admin:
    networks: [default, services]
    extra_hosts: ["$NAME:host-gateway"]
networks:
  services: {external: true, name: $NET}
EOF
}

# A new folder's settings, and the stand-in game files.
set_up() {
  mkdir -p "$SRV/data/content"
  printf 'COMPOSE_PROJECT_NAME=%s\nPUBLIC_HOST=%s\nLISTEN_PORT=%s\nADMIN_PASSWORD=%s\n' "$PROJECT" "$NAME:$AT" "$AT" "$OWNER_PASSWORD" > "$SRV/.env"
  docker image inspect "$PROJECT-server:local" >/dev/null 2>&1 || docker build -q -t "$PROJECT-server:local" "$SRV/server" >/dev/null
  docker run --rm -u "$(id -u):$(id -g)" -v "$SRV/data/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php \
    "$PROJECT-server:local" /ui/make_content.php /content >/dev/null
}

# A look at it: look <stage of life.py> <when>, run where its admin pages run, with their settings.
look() {
  tar -C "$ROOT/tests/signin" -cf - check.py life.py -C "$TLS" ca.pem other.pem \
    | docker exec -i "$PROJECT-admin" sh -c 'mkdir -p /tmp/look && tar -x -C /tmp/look'
  docker exec -e PYTHONDONTWRITEBYTECODE=1 -e PEOPLES_PASSWORD="$PASSWORD" -e ADMIN_URL=http://127.0.0.1:8000 -e TLS=/tmp/look -e OUT=/tmp/look \
    "$PROJECT-admin" python3 /tmp/look/life.py "$1" "$2" | tee "$WORK/look.txt" || true
  failures=$((failures + $(grep -c '^FAIL' "$WORK/look.txt" || true)))
  # (A look that ended before its first line is a failure too.)
  grep -q '^PASS' "$WORK/look.txt" || fail "$2: nothing was looked at"
}

# A command that also says what is right to say: says <words> <./opendmtq's...>; without words, nothing that is left to do.
says() {
  local words=$1
  shift
  runs "$@"
  if [ -n "$words" ] && grep -qF -- "$words" "$WORK/last.log"; then pass "./opendmtq $1 says: $words"
  elif [ -z "$words" ] && ! grep -qE 'not taken from|is entered again|of the same name' "$WORK/last.log"; then pass "./opendmtq $1 leaves nothing to do"
  else
    fail "./opendmtq $1: ${words:-nothing is left to do}"
    sed 's/^/    /' "$WORK/last.log"
  fi
}

# The release in the server's folder, as git checkout puts its files there.
put_the_release() {
  mkdir -p "$SRV"
  find "$SRV" -mindepth 1 -maxdepth 1 ! -name data ! -name .env -exec rm -rf {} +
  git -C "$ROOT" archive "$FROM" | tar -x -C "$SRV"
}
# The server's own account signs in to the players' site, by its form and nothing of this tree's, where the site sends a browser
# for it (HTTPS, with the certificate the server made for itself).
friend_signs_in() {
  local jar="$WORK/jar" form
  local browser=(curl -skL -m 20 --resolve "$NAME:$AT:127.0.0.1" -c "$jar" -b "$jar")
  rm -f "$jar"
  form=$("${browser[@]}" -o /dev/null -w '%{url_effective}' "http://$NAME:$AT/opendmtq/login.php" || true)
  "${browser[@]}" -o /dev/null -H "Origin: ${form%%/opendmtq/*}" -d user=friend -d password=friends-own-pass -d next=/opendmtq/ "$form" || true
  if "${browser[@]}" "${form%login.php*}me.php" | tr -d '\n' | grep -qE '>[[:space:]]*friend[[:space:]]*<'; then pass "$1"; else fail "$1 ($form)"; fi
}

newest_backup() { find "$SRV/data/backups" -maxdepth 1 -name '*.tar.gz' -printf '%T@ %p\n' | sort -n | tail -n 1 | cut -d' ' -f2-; }

"$ROOT/tests/signin/run.sh" --up
server a "$PORT"

if [ -n "$FROM" ]; then
  # The release as it was, set up and run, with an account of its own; then this tree over it.
  put_the_release
  set_up
  starts
  for _ in $(seq 1 120); do [ "$(curl -s -o /dev/null -w '%{http_code}' -m 10 "http://127.0.0.1:$PORT/opendmtq/health.php")" = 200 ] && break; sleep 1; done
  docker exec -i "$PROJECT-admin" python3 - <<'EOF'
import hashlib, sqlite3, time
salt = bytes(range(16))
kept = "pbkdf2_sha256$600000$" + salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", b"friends-own-pass", salt, 600000).hex()
with sqlite3.connect("/data/dmtq.db3") as con:
    con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES ('friend', ?, '', 0, ?)", (kept, int(time.time())))
EOF
  runs down
  old=$(newest_backup)
  put_this_tree
  starts
  # What that start kept before it changed the tables, named after the release that made them (from 0.12.0 on they say it).
  before=$(basename "$(find "$SRV/data/backups" -name '*-update*.tar.gz')")
  if grep -q "kept as the backup $before" "$WORK/up.log" && [[ $before =~ -update(-from-${FROM#v})?\.tar\.gz$ ]]; then pass "the start kept the database of $FROM as it was: $before"
  else fail "the start kept the database of $FROM as it was: ${before:-no backup}"; fi
  look first "updated from $FROM"
  look set "updated from $FROM, two services set"
  runs restore "$(basename "$old")"
  look all "the backup of $FROM restored"
  # And back, as the guide says it.
  runs down
  put_the_release
  starts_not "$FROM does not start on the newer tables"
  runs restore "$before"
  starts
  friend_signs_in "back to $FROM with the backup made before the update: its account signs in"
else
  put_this_tree
  set_up
  starts
  look first "a new server"
  look set "two services set"
  runs down
  starts
  look all "stopped and started again"
  with_services=$(newest_backup)
  runs db use mariadb
  look all "moved to MariaDB"
  runs db use postgres
  look all "moved on to PostgreSQL"
  # A server that people signed in to before its backup is back is as new as one that nobody visited.
  runs backup
  with_services=$(newest_backup)
  runs delete-data database --yes
  look visited "the database deleted on PostgreSQL, and people signed in"
  says "" restore "$(basename "$with_services")"
  look back "its own backup restored there"
  runs db use sqlite
  look all "and back to SQLite's file"
  runs backup
  with_services=$(newest_backup)
  says "" restore "$(basename "$with_services")"
  look all "its own backup restored"
  runs delete-data database --yes
  look visited "the database deleted on SQLite, and people signed in"
  says "" restore "$(basename "$with_services")"
  look back "its own backup restored after them"
  runs delete-data database --yes
  look deleted "the database deleted"
  runs uninstall --keep-data --yes
  put_this_tree
  starts
  look all "uninstalled with the data kept, and installed again"
  runs port "$((PORT + 1))"
  server a $((PORT + 1))
  starts
  look moved "at another address"
  # Another server, new, beside it: the first one's backup restored there.
  cp "$with_services" "$WORK/from-another-server.tar.gz"
  server b $((PORT + 2))
  put_this_tree
  set_up
  starts
  look new "another server, new"
  says './opendmtq signin change "Library" --bind-password-file -' restore "$WORK/from-another-server.tar.gz"
  look secrets "the first server's backup restored on it"
  # The services set up by hand first, people signed in, and the backup after it.
  runs delete-data database --yes
  runs signin remove Office --yes
  runs signin remove Library --yes
  look anew "another server with the same services set up"
  says "" restore "$WORK/from-another-server.tar.gz"
  look back "the first server's backup restored where its services were already"
fi

echo "$([ $failures = 0 ] && echo PASS || echo FAIL) the life of a server with sign-in services${FROM:+ from $FROM}: $failures failure(s)"
exit $((failures > 0))

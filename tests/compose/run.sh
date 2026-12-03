#!/usr/bin/env bash
# Docker Compose's stack with each of its database and cache choices, on a folder of this tree with the pages' stand-in game
# files, under a compose project of its own: nothing set (the SQLite file, the same three services as before, none of the
# optional ones started), then each optional service of this PC's own (MariaDB, PostgreSQL, Valkey) as the command line
# sets one up: its profile, the address and the password's file in .env, the password in data/secrets. Each optional
# service runs unprivileged and read-only with no port on this PC; the server's and the admin pages' data layers reach it
# with the password from data/secrets; the migrations' runner in the tools image prepares it; the import sees none of the
# secrets and the databases' files. Then the command line's own moves on one server (cli): ./opendmtq db use mariadb,
# postgres and sqlite again, and cache use valkey, each ending with the server up on it and the data the same.
#
# Usage: tests/compose/run.sh [sqlite|mariadb|postgres|valkey|cli]...   (default: all five, in that order)
#   PORT=18751          the server's one port on 127.0.0.1
#   NAME_PREFIX=odq     names the compose projects (<prefix>-compose-<case>) and the images built here
#   TAG=x NO_BUILD=1    this tree's images are those already tagged opendmtq-server:x and opendmtq-tools:x
#   KEEP=1              leaves the last case's stack and folder up
# Needs Docker with Compose 2.20 or later (a dependency in a profile nobody asked for is left out: required: false).
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PORT=${PORT:-18751}
NAME_PREFIX=${NAME_PREFIX:-odq}
TAG=${TAG:-compose}
SERVER_IMAGE=opendmtq-server:$TAG
TOOLS_IMAGE=opendmtq-tools:$TAG
# A made-up local network address: what phones would use.
HOST=192.168.1.10:$PORT
PASSWORD=compose-pass
# The containers' user, as the command line picks it: the invoking user, or www-data (33) when that is root (a container
# never runs as root; the edge's nginx could not even start its workers then).
RUN_UID=$(id -u)
RUN_GID=$(id -g)
if [ "$RUN_UID" = 0 ]; then
  RUN_UID=33
  RUN_GID=33
fi
WORK=$(mktemp -d)
# The version of this tree's schema, which every database here is brought to.
VERSION=$(sed -n 's/^  "version": \([0-9]*\),$/\1/p' "$ROOT/server/schema/schema.json")
failures=0
cases=("$@")
[ ${#cases[@]} -gt 0 ] || cases=(sqlite mariadb postgres valkey cli)

pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }
# expect <name> <command...>: PASS when the command succeeds.
expect() {
  local name=$1
  shift
  if "$@"; then pass "$name"; else fail "$name"; fi
}
# The HTTP status of an address (000 when nothing answers).
code() { curl -s -o /dev/null -w '%{http_code}' -m 10 "$@" || true; }
# answers <address>: waits until the address answers 200 (two minutes at most).
answers() {
  for _ in $(seq 1 120); do
    [ "$(code "$1")" = 200 ] && return 0
    sleep 1
  done
  return 1
}

# The case's folder and compose project, set by each case below.
SRV=
PROJECT=
dc() { (cd "$SRV" && docker compose "$@"); }
# Everything of a case: its containers and network, then its folder (what the containers wrote is their user's: removed
# from inside an image).
down() {
  [ -n "$SRV" ] && [ -d "$SRV" ] || return 0
  dc --profile tools --profile mariadb --profile postgres --profile valkey down -v --remove-orphans >/dev/null 2>&1 || true
  docker run --rm -u 0 -v "$SRV:/w" --entrypoint sh "$SERVER_IMAGE" -c 'rm -rf /w/data /w/.env' >/dev/null 2>&1 || true
  rm -rf "$SRV"
}
cleanup() {
  if [ -n "${KEEP:-}" ]; then
    echo "kept: $SRV (its stack is up: cd there and docker compose down -v when done)"
    return 0
  fi
  down
  rm -rf "$WORK" 2>/dev/null || true
}
trap cleanup EXIT

if [ -z "${NO_BUILD:-}" ]; then
  docker build -q -t "$SERVER_IMAGE" "$ROOT/server" >/dev/null
  docker build -q -t "$TOOLS_IMAGE" -f "$ROOT/tools/Dockerfile" "$ROOT" >/dev/null
fi

# A case's folder: this tree as a clone has it, the data folders the command line makes before any container starts
# (Docker would make a missing one as root), the stand-in game files, and .env with what the case adds to it.
prepare() {
  local name=$1
  shift
  PROJECT=$NAME_PREFIX-compose-$name
  SRV=$WORK/$name
  mkdir -p "$SRV"
  tar -C "$ROOT" --exclude=./data --exclude=./_work --exclude=./.host --exclude=./.git --exclude=./.env -cf - . | tar -x -C "$SRV"
  for d in state apk/base apk/out custom content backups https/public https/serve secrets mariadb postgres; do
    mkdir -p "$SRV/data/$d"
  done
  chmod 700 "$SRV/data/secrets"
  # The containers' user owns data/, as the command line hands it over when it runs as root.
  [ "$(id -u)" != 0 ] || chown -R "$RUN_UID:$RUN_GID" "$SRV/data"
  docker run --rm -u "$RUN_UID:$RUN_GID" -v "$SRV/data/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php \
    "$SERVER_IMAGE" /ui/make_content.php /content >/dev/null
  {
    printf 'COMPOSE_PROJECT_NAME=%s\nPUBLIC_HOST=%s\nLISTEN_PORT=%s\nBIND_ADDRESS=127.0.0.1\nADMIN_PASSWORD=%s\n' \
      "$PROJECT" "$HOST" "$PORT" "$PASSWORD"
    printf 'OPENDMTQ_SERVER_IMAGE=%s\nOPENDMTQ_TOOLS_IMAGE=%s\nOPENDMTQ_UID=%s\nOPENDMTQ_GID=%s\n' \
      "$SERVER_IMAGE" "$TOOLS_IMAGE" "$RUN_UID" "$RUN_GID"
    for line in "$@"; do printf '%s\n' "$line"; done
  } > "$SRV/.env"
}

# A random password in data/secrets/<name>, one line, readable by its owner alone, as the command line makes it.
secret() {
  (umask 077 && head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$SRV/data/secrets/$1" && echo >> "$SRV/data/secrets/$1")
  [ "$(id -u)" != 0 ] || chown "$RUN_UID:$RUN_GID" "$SRV/data/secrets/$1"
}

# The stack as ./opendmtq up starts it, and the server's one port answering.
up() {
  dc up -d server admin edge > "$WORK/up.log" 2>&1 || { sed 's/^/    /' "$WORK/up.log"; return 1; }
}

# The services running in the case's project, by name, sorted.
running() { dc ps --format '{{.Service}}' | sort | tr '\n' ' '; }
# A service's container's settings: its user, whether its root filesystem is read-only, its capabilities and its ports.
locked() {
  local c=$PROJECT-$1
  [ "$(docker inspect -f '{{.Config.User}}' "$c")" = "$RUN_UID:$RUN_GID" ] &&
    [ "$(docker inspect -f '{{.HostConfig.ReadonlyRootfs}}' "$c")" = true ] &&
    [ "$(docker inspect -f '{{json .HostConfig.CapDrop}}' "$c")" = '["ALL"]' ] &&
    [ -z "$(docker port "$c")" ]
}
# PHP in the server's container: the data layer's dialect and schema version on the database the settings name.
server_db() {
  dc exec -T server php -r 'require "/opt/opendmtq/game/src/data/db.php"; $d = OdqDb::main(); echo $d->dialect(), " ", $d->schemaVersion();'
}
# One value the server's data layer reads from its database ($1, a statement): 0 when it cannot say.
server_rows() {
  # shellcheck disable=SC2016  # PHP code: its $variables are PHP's, not the shell's.
  dc exec -T server php -r 'require "/opt/opendmtq/game/src/data/db.php"; try { echo (int)OdqDb::main()->value($argv[1]); }
    catch (Throwable $e) { echo 0; }' "$1" 2>/dev/null || echo 0
}
# Python in the admin pages' container: the same, by the Python data layer.
admin_db() {
  dc exec -T admin python3 -I -c 'from opendmtq_tools.data import db, settings
d = db.connect(settings.from_environment(), "check")
print(d.dialect, d.schema_version())'
}
# The migrations' runner in the tools image, on the database .env names, handed to the container as the command line
# hands a step its settings (the address, and the password read from its file here): --migrate-only, then --check, then
# the container's own look at it (its dialect and version, which say that it was that database the runner prepared).
tools_php() {
  local url password
  url=$(sed -n 's/^DATABASE_URL=//p' "$SRV/.env")
  password=$(head -n 1 "$SRV/data/secrets/db-password")
  (cd "$SRV" && DATABASE_URL=$url DATABASE_PASSWORD=$password docker compose --profile tools run --rm --no-deps \
    -e DATABASE_URL -e DATABASE_PASSWORD --entrypoint php tools "$@")
}
migrate() {
  tools_php /opt/opendmtq/game/bin/setup-db.php --migrate-only > "$WORK/migrate.log" 2>&1 &&
    tools_php /opt/opendmtq/game/bin/setup-db.php --check >> "$WORK/migrate.log" 2>&1 &&
    [ "$(tools_php -r 'require "/opt/opendmtq/game/src/data/db.php"; $d = OdqDb::main(); echo $d->dialect(), " ", $d->schemaVersion();' 2>/dev/null | tail -n 1)" = "$1 $VERSION" ]
}
# The server's command line in the case's folder, as its owner runs it; never changing Windows' firewall on a WSL machine.
cli() { (cd "$SRV" && OPENDMTQ_NO_FIREWALL=1 ./opendmtq "$@"); }
# What the import's container sees of data/secrets and the databases' folders: nothing (each covered by an empty folder).
import_sees_nothing() {
  local seen
  seen=$(dc --profile tools run --rm --no-deps --entrypoint sh importer -c 'ls -A /data/secrets /data/mariadb /data/postgres' 2>/dev/null \
    | grep -v -e '^/data/' -e '^$' | wc -l)
  [ "$seen" = 0 ]
}
# A service healthy within three minutes.
healthy() {
  for _ in $(seq 1 90); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$PROJECT-$1" 2>/dev/null)" = healthy ] && return 0
    sleep 2
  done
  return 1
}

for case in "${cases[@]}"; do
  echo "== $case"
  case "$case" in
    sqlite)
      # DEP-330: nothing set, as an owner who never touches the database has it.
      prepare sqlite
      expect "the stack starts" up
      expect "the server answers on its port" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
      expect "the admin pages answer on it" answers "http://127.0.0.1:$PORT/opendmtq/admin/login"
      expect "the same three services run as before, no database or cache of its own" test "$(running)" = "admin edge server "
      expect "the data is the SQLite file in data/state" test -s "$SRV/data/state/dmtq.db3"
      expect "and nothing is in the databases' folders" test -z "$(find "$SRV/data/mariadb" "$SRV/data/postgres" -mindepth 1 | head -n 1)"
      expect "the server's settings name no database, cache or figures' setting" \
        test -z "$(dc exec -T server sh -c 'env | grep -E "^(DATABASE|CACHE)_[A-Z_]*=.+|^(METRICS|METRICS_FROM|LOG_FORMAT|LOG_LEVEL)=.+"' || true)"
      expect "the server's data layer is on SQLite at the schema's version" test "$(server_db)" = "sqlite $VERSION"
      # The command line moves a database only where compose.yaml hands the setting to the server and the admin pages.
      expect "the command line finds every setting handed to the server and the admin pages" \
        python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from opendmtq_cli import app
sys.exit(any(app.ComposePlace().unheard(k) for k in sys.argv[2:]))' "$SRV/cli" DATABASE_URL DATABASE_PASSWORD_FILE \
        DATABASE_KEY_PASSWORD_FILE CACHE_URL CACHE_PASSWORD_FILE METRICS METRICS_FROM LOG_FORMAT LOG_LEVEL
      ;;
    mariadb | postgres)
      # DEP-331: a database server of this PC's own, as ./opendmtq db use mariadb (or postgres) sets it up.
      port=3306
      [ "$case" = postgres ] && port=5432
      prepare "$case" "COMPOSE_PROFILES=$case" "DATABASE_URL=$case://opendmtq@$case:$port/opendmtq" \
        "DATABASE_PASSWORD_FILE=$WORK/$case/data/secrets/db-password"
      secret db-password
      expect "the stack starts, the database first" up
      expect "the database is healthy" healthy "$case"
      expect "it runs as the owner, read-only, with no capability and no port on this PC" locked "$case"
      expect "its files are in data/$case, the owner's" test "$(stat -c %u "$SRV/data/$case")" = "$RUN_UID" -a -n "$(find "$SRV/data/$case" -mindepth 1 | head -n 1)"
      dialect=$case
      [ "$case" = postgres ] && dialect=pgsql
      expect "the migrations' runner in the tools image prepares it" migrate "$dialect"
      expect "the server's data layer reaches it at the schema's version" test "$(server_db)" = "$dialect $VERSION"
      expect "and the admin pages' data layer" test "$(admin_db)" = "$dialect $VERSION"
      expect "the server answers on its port" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
      expect "the admin pages answer on it" answers "http://127.0.0.1:$PORT/opendmtq/admin/login"
      expect "the import sees none of the secrets and the databases' files" import_sees_nothing
      # Another password is refused: the server's account is the one in data/secrets.
      expect "a wrong password is refused" sh -c "! (cd '$SRV' && docker compose exec -T -e DATABASE_PASSWORD_FILE= -e DATABASE_PASSWORD=wrong server php -r 'require \"/opt/opendmtq/game/src/data/db.php\"; OdqDb::main()->value(\"SELECT 1\");') >/dev/null 2>&1"
      ;;
    valkey)
      # DEP-332: a cache of this PC's own, as ./opendmtq cache use valkey sets it up.
      prepare valkey "COMPOSE_PROFILES=valkey" "CACHE_URL=redis://opendmtq@valkey:6379/0" \
        "CACHE_PASSWORD_FILE=$WORK/valkey/data/secrets/cache-password"
      secret cache-password
      expect "the stack starts, the cache first" up
      expect "the cache is healthy" healthy valkey
      expect "it runs as the owner, read-only, with no capability and no port on this PC" locked valkey
      # Once the server has prepared its database at its start: the cache's keys carry the database's own id.
      expect "the server answers on its port" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
      # The cache's keys carry the database's own id (ServerState db_id): the data layer is loaded beside the cache.
      expect "the server's cache answers with the password from data/secrets" \
        test "$(dc exec -T server php -r 'require "/opt/opendmtq/game/src/data/db.php"; require "/opt/opendmtq/game/src/data/cache.php"; $c = OdqCache::main(); $c->set("compose-check", "yes", 60); echo $c->state(), " ", $c->get("compose-check");')" = "ok yes"
      expect "the admin pages' cache reads what the server wrote" \
        test "$(dc exec -T admin python3 -I -c 'from opendmtq_tools.data import cache, db, settings
d = db.connect(settings.from_environment(), "check")
print(cache.Cache.main(database=lambda: d).get("compose-check"))')" = yes
      expect "without the server's account it refuses" sh -c "(cd '$SRV' && docker compose exec -T valkey valkey-cli ping) 2>&1 | grep -q NOAUTH"
      expect "and the account touches no key but its own" sh -c "(cd '$SRV' && docker compose exec -T valkey sh -c 'REDISCLI_AUTH=\"\$(head -n 1 /run/secrets/cache-password)\" valkey-cli --user opendmtq set other:key 1') 2>&1 | grep -q NOPERM"
      expect "it keeps nothing on disk" test -z "$(dc exec -T valkey sh -c 'ls -A /data 2>/dev/null' || true)"
      ;;
    cli)
      # DEP-333: ./opendmtq db use and cache use on a running server, end to end: the bundled service started with its
      # password made, the data moved there and checked the same, .env written, the server started again on it.
      prepare cli
      expect "the stack starts on SQLite" up
      expect "the server answers on its port" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
      # DB-151: the server's secrets are there from its start (made with the database), before any part asks for one: a
      # key a part made at its first ask (the worker's first look at the figures) came into the data at any moment, and
      # the dump taken before it was not the dump after.
      expect "DB-151 the server's secrets are made with its database, before any part asks" \
        test "$(server_rows "SELECT COUNT(*) FROM ServerKey WHERE name IN ('site_cookie', 'admin_cookie', 'internal')")" = 3
      # DB-148: players, plays and accounts as the game makes them (the game's contract against this server), so that
      # the moves carry something; the canonical dump (./opendmtq db dump) made on SQLite first and after each move, the
      # same bytes every time: SQLite, MariaDB, PostgreSQL and SQLite again.
      python3 "$ROOT/tests/game/protocol.py" "http://127.0.0.1:$PORT" > "$WORK/cli-protocol.log" 2>&1 || true
      expect "the game made players and plays there" test "$(server_rows 'SELECT COUNT(*) FROM PlayLog')" -gt 0
      cli db dump "$WORK/dump-first.jsonl" > "$WORK/dump-first.log" 2>&1 || true
      expect "a canonical dump of the SQLite file" test -s "$WORK/dump-first.jsonl"
      for target in mariadb postgres sqlite; do
        cli db use "$target" > "$WORK/use-$target.log" 2>&1 || true
        sed 's/^/    /' "$WORK/use-$target.log" | tail -n 6
        dialect=$target
        [ "$target" = postgres ] && dialect=pgsql
        expect "db use $target moves the data and says so" grep -q "now keeps its data in" "$WORK/use-$target.log"
        expect "the server answers on its port again" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
        expect "the server's data layer is on $target at the schema's version" test "$(server_db)" = "$dialect $VERSION"
        expect "and the admin pages'" test "$(admin_db)" = "$dialect $VERSION"
        cli db dump "$WORK/dump-$target.jsonl" > "$WORK/dump-$target.log" 2>&1 || true
        expect "DB-148 the dump on $target is SQLite's of before, byte for byte" cmp -s "$WORK/dump-first.jsonl" "$WORK/dump-$target.jsonl"
        # Where they differ, when they do.
        cmp -s "$WORK/dump-first.jsonl" "$WORK/dump-$target.jsonl" \
          || { diff "$WORK/dump-first.jsonl" "$WORK/dump-$target.jsonl" | head -n 12 | cut -c1-200 | sed 's/^/    /' || true; }
        [ "$target" != sqlite ] || continue
        # CLI-260: down, then up again; down, then restart, as the Server page names them: the database of this PC's own
        # is started before up's look at it and the backup down makes (before: "the name $target is not found").
        cli down > "$WORK/down-$target.log" 2>&1 || true
        expect "CLI-260 down stops every part, the $target service too" test -z "$(running)"
        cli up > "$WORK/up-$target.log" 2>&1 || true
        sed 's/^/    /' "$WORK/up-$target.log" | grep -E 'error|server up' || true
        expect "CLI-260 up after down starts the server on $target again" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
        expect "CLI-260 the server's data layer is on $target" test "$(server_db)" = "$dialect $VERSION"
        cli down > "$WORK/down2-$target.log" 2>&1 || true
        cli restart > "$WORK/restart-$target.log" 2>&1 || true
        sed 's/^/    /' "$WORK/restart-$target.log" | grep -E 'error|backup|server up' || true
        expect "CLI-260 restart after down backs $target up first" grep -q '^  *ok *backup data/backups/' "$WORK/restart-$target.log"
        expect "CLI-260 and starts the server on it again" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
        expect "CLI-260 the dump on $target after both is the same" sh -c "cd '$SRV' && OPENDMTQ_NO_FIREWALL=1 ./opendmtq db dump '$WORK/dump-$target-after.jsonl' >/dev/null 2>&1 && cmp -s '$WORK/dump-first.jsonl' '$WORK/dump-$target-after.jsonl'"
      done
      expect "back on SQLite the bundled databases are stopped" test "$(running)" = "admin edge server "
      cli cache use valkey > "$WORK/use-valkey.log" 2>&1 || true
      sed 's/^/    /' "$WORK/use-valkey.log" | tail -n 4
      expect "cache use valkey starts the cache and the server uses it" \
        test "$(dc exec -T server php -r 'require "/opt/opendmtq/game/src/data/db.php"; require "/opt/opendmtq/game/src/data/cache.php"; echo OdqCache::main()->state();')" = ok
      ;;
    *)
      fail "no case named $case (sqlite, mariadb, postgres, valkey, cli)"
      continue
      ;;
  esac
  # The next case on the same port, unless this is the last one and KEEP asks for it.
  if [ -z "${KEEP:-}" ] || [ "$case" != "${cases[-1]}" ]; then
    down
    SRV=
  fi
done

echo "$([ $failures = 0 ] && echo PASS || echo FAIL) Docker Compose's database and cache choices: $failures failure(s)"
exit $((failures > 0))

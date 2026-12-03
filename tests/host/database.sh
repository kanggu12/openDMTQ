#!/usr/bin/env bash
# A host install moved to MariaDB and to PostgreSQL and back, as an owner does it with ./opendmtq db move: a container
# stands in for the computer (Ubuntu 24.04 by default), beside a MariaDB and a PostgreSQL server of the test's own, each
# with an account that has only the rights an owner's database account needs, on a network of the test's own. The one
# command installs everything (host/get.sh, host/install.sh, the database drivers among it); the stand-in game files go
# in and the game server's contract (tests/game/protocol.py) makes players and plays; then the data goes from SQLite to
# MariaDB, from MariaDB to PostgreSQL and back to SQLite, the server stopped for each copy and started again on the new
# database, and the canonical dump (./opendmtq db dump) is the same bytes at every step. On the way: the database's state
# and test in the Database group's words, the refusals (a wrong password, a name that is not found), the move back to a
# database that holds this server's own older copy, the database keeper on SQLite alone, the settings kept in the
# database, the migrations, and PHP saying nothing in the server's log. Needs Docker; nothing of the game's own.
#
# Usage: tests/host/database.sh   (DISTRO=debian:12 for another system; PORT, default 18741; NAME_PREFIX names the
#                                  containers, the network and the image; SUBNET the network's addresses;
#                                  MARIADB_IMAGE, POSTGRES_IMAGE the servers, default the oldest supported MariaDB and the
#                                  newest PostgreSQL; KEEP=1 leaves everything up)
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
GAME_HOST=$(python3 "$ROOT/tests/game_host.py")
DISTRO=${DISTRO:-ubuntu:24.04}
PORT=${PORT:-18741}
NAME_PREFIX=${NAME_PREFIX:-odq}
NET=$NAME_PREFIX-hostdb
PC=$NAME_PREFIX-hostdb-pc
MARIADB=$NAME_PREFIX-hostdb-mariadb
POSTGRES=$NAME_PREFIX-hostdb-postgres
IMAGE=$NAME_PREFIX-hostdb:$(echo "$DISTRO" | tr ':/' '--')
MARIADB_IMAGE=${MARIADB_IMAGE:-mariadb:10.11.19}
POSTGRES_IMAGE=${POSTGRES_IMAGE:-postgres:19.0}
# The database account's password and the servers' own: made up, the servers live as long as the run.
PASSWORD=odq-hostdb-test
ROOT_PASSWORD=odq-hostdb-root
# The databases as the owner names them; the password from a file of the owner's, never in .env.
MARIADB_URL=mariadb://opendmtq@$MARIADB:3306/opendmtq
POSTGRES_URL=postgres://opendmtq@$POSTGRES:5432/opendmtq
failures=0

pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }
# expect <name> <command...>: PASS when the command succeeds, FAIL otherwise.
expect() {
  local name=$1
  shift
  if "$@"; then pass "$name"; else fail "$name"; fi
}
# A command as the user inside the computer, in their home folder, never changing a firewall.
inside() { docker exec -u player -w /home/player -e OPENDMTQ_NO_FIREWALL=1 "$PC" bash -lc "$1"; }
# says <command> <words>: the command, as the user inside the computer, says the words (its output and its errors).
says() {
  local out
  # Its output whatever its exit status (a refusal ends with 1, and is what is looked at).
  out=$(inside "$1" 2>&1) || true
  grep -q -- "$2" <<<"$out" || { printf '%s\n' "$out" | tail -n 5; return 1; }
}
# True while the database keeper runs (its PHP's own command line holds the statement it keeps the file open with; the
# bracket keeps the look's own command line from matching itself).
keeper() { inside "grep -l 'sqlite_maste[r] LIMIT 1' /proc/[0-9]*/cmdline >/dev/null 2>&1"; }
no_keeper() { ! keeper; }
# The HTTP status of an address on the computer (000 when nothing answers).
code() { curl -s -o /dev/null -w '%{http_code}' -m 10 "$1" || true; }
# Waits for the server's health page to answer 200 (two minutes at most).
healthy() {
  local _
  for _ in $(seq 120); do
    [ "$(code "http://127.0.0.1:$PORT/opendmtq/health.php")" = 200 ] && return 0
    sleep 1
  done
  return 1
}
# The canonical dump of the server's database now, into the computer's /tmp/<name>.
dump() { inside "opendmtq db dump /tmp/$1.jsonl >/dev/null"; }
# Two dumps the same bytes.
same() { inside "cmp -s /tmp/$1.jsonl /tmp/$2.jsonl"; }

cleanup() {
  docker rm -f -v "$PC" "$MARIADB" "$POSTGRES" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
if [ -z "${KEEP:-}" ]; then
  trap cleanup EXIT
fi

# 1. The network and the two database servers, each with the rights an owner's account has: MariaDB's
#    binary log on (an account without SUPER may then make no trigger), PostgreSQL's account the owner of its database.
docker network inspect "$NET" >/dev/null 2>&1 || docker network create ${SUBNET:+--subnet "$SUBNET"} "$NET" >/dev/null
docker rm -f -v "$MARIADB" "$POSTGRES" >/dev/null 2>&1 || true
docker run -d --name "$MARIADB" --network "$NET" -e MARIADB_ROOT_PASSWORD=$ROOT_PASSWORD -e MARIADB_DATABASE=opendmtq \
  -e MARIADB_USER=opendmtq -e MARIADB_PASSWORD=$PASSWORD "$MARIADB_IMAGE" --log-bin=odq-bin --server-id=1 \
  --innodb-use-native-aio=0 >/dev/null
docker run -d --name "$POSTGRES" --network "$NET" -e POSTGRES_PASSWORD=$ROOT_PASSWORD "$POSTGRES_IMAGE" >/dev/null

# 2. The computer: the system, sudo, and a user who may use it without a password; on the test's network, its server's
#    one port published on this machine's loopback.
docker build -q -t "$IMAGE" - >/dev/null <<EOF
FROM $DISTRO
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo ca-certificates curl >/dev/null \
    && useradd -m -s /bin/bash player && echo 'player ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/player
EOF
docker rm -f "$PC" >/dev/null 2>&1 || true
docker run -d --name "$PC" --network "$NET" -p "127.0.0.1:$PORT:$PORT" "$IMAGE" sleep infinity >/dev/null
# This working tree as GitHub hands out a release, and the script the README's one command runs.
tar -C "$ROOT" --exclude=./data --exclude=./_work --exclude=./.host --exclude=./.git --exclude=./.env \
  --transform 's,^\.,openDMTQ-main,' -czf - . | docker exec -i -u player -w /home/player "$PC" sh -c 'cat > /tmp/release.tar.gz'
tar -C "$ROOT" -cf - host/get.sh | docker exec -i -u player "$PC" sh -c 'tar -C /tmp -xf -'

# The servers take connections, and get their accounts' rights.
for _ in $(seq 180); do
  docker exec "$MARIADB" mariadb -h127.0.0.1 -uroot -p$ROOT_PASSWORD -e 'SELECT 1' >/dev/null 2>&1 \
    && docker exec "$POSTGRES" psql -h 127.0.0.1 -U postgres -c 'SELECT 1' >/dev/null 2>&1 && break
  sleep 1
done
docker exec -i "$MARIADB" mariadb -h127.0.0.1 -uroot -p$ROOT_PASSWORD >/dev/null <<SQL
REVOKE ALL PRIVILEGES ON opendmtq.* FROM 'opendmtq'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES ON opendmtq.* TO 'opendmtq'@'%';
FLUSH PRIVILEGES;
SQL
docker exec "$POSTGRES" psql -q -h 127.0.0.1 -U postgres -c "CREATE ROLE opendmtq LOGIN PASSWORD '$PASSWORD'" >/dev/null
docker exec "$POSTGRES" psql -q -h 127.0.0.1 -U postgres -c "CREATE DATABASE opendmtq OWNER opendmtq" >/dev/null
pass "MariaDB and PostgreSQL take connections, each with its owner's account"

# 3. The install, as the README says: the one command, up to where it would start the setup.
if timeout 1200 docker exec -u player -w /home/player "$PC" bash -lc \
    "cat /tmp/host/get.sh | OPENDMTQ_TARBALL=file:///tmp/release.tar.gz OPENDMTQ_DIR=\$HOME/OpenDMTQ OPENDMTQ_NO_SETUP=1 bash" \
    > "/tmp/$PC-install.log" 2>&1 && inside "test -f OpenDMTQ/.host/installed"; then
  pass "the one command installs everything on $DISTRO, the database drivers with it"
else
  tail -n 30 "/tmp/$PC-install.log"
  fail "the one command on $DISTRO"
  exit 1
fi
expect "PHP has PDO's drivers for SQLite, MySQL and PostgreSQL" inside "php -m | grep -qx pdo_sqlite && php -m | grep -qx pdo_mysql && php -m | grep -qx pdo_pgsql"
expect "the install's Python has PyMySQL and a pg8000 that signs in to PostgreSQL 14 and later" \
  inside "OpenDMTQ/.host/venv/bin/python -c 'import pymysql, pg8000, scramp; v = tuple(int(p) for p in pg8000.__version__.split(\".\")[:2]); assert v >= (1, 30), v'"
expect "the install's Python has the sign-in providers' libraries" inside "OpenDMTQ/.host/venv/bin/python -c 'import jwt, cryptography, ldap3'"

# 4. The stand-in game files, imported; the settings setup would write, with this test's port; the server started on
#    SQLite, and the game's contract makes players and plays.
inside "mkdir -p /tmp/content && php OpenDMTQ/tests/ui/make_content.php /tmp/content >/dev/null \
  && mkdir -p Downloads/DMTQ/dmtq/$GAME_HOST Downloads/DMTQ/dmtq/_info \
  && cp -r /tmp/content/web/. Downloads/DMTQ/dmtq/$GAME_HOST/ && cp /tmp/content/songs.json Downloads/DMTQ/dmtq/_info/songList.json"
inside "printf 'PUBLIC_HOST=127.0.0.1:$PORT\nLISTEN_PORT=$PORT\nADMIN_PASSWORD=hostdbtest\n' > OpenDMTQ/.env"
expect "the game files go in" inside "opendmtq import Downloads/DMTQ --songs > /tmp/import.log 2>&1"
expect "the server starts on SQLite" inside "opendmtq start > /tmp/start.log 2>&1"
expect "and answers" healthy
if python3 "$ROOT/tests/game/protocol.py" "http://127.0.0.1:$PORT" > "/tmp/$PC-protocol.log" 2>&1; then
  pass "the game's contract on SQLite: players and plays made"
else
  grep '^FAIL' "/tmp/$PC-protocol.log" | head -n 20
  fail "the game's contract on SQLite"
fi
expect "the database keeper holds SQLite's file open" keeper
inside "opendmtq db" > /tmp/$PC-db0.log 2>&1 || true
expect "db names SQLite's file, connected, with its plays and players" sh -c \
  "grep -q 'SQLite, a file on this PC' /tmp/$PC-db0.log && grep -q 'Connected' /tmp/$PC-db0.log && grep -Eq 'Size .*[1-9][0-9]* plays, [1-9][0-9]* players' /tmp/$PC-db0.log"
figures=$(grep -o '[0-9,]* plays, [0-9,]* players' /tmp/$PC-db0.log || true)
dump sqlite0
inside "printf '%s\n' '$PASSWORD' > db-password && chmod 600 db-password && printf 'wrong-password\n' > wrong-password"

# 5. The tests and the refusals, nothing changed by any of them.
before=$(inside "sha256sum OpenDMTQ/.env")
expect "db test says MariaDB answered" says "opendmtq db test $MARIADB_URL --password-file db-password" \
  "The database answered in .* ms: MariaDB 10.11"
expect "a wrong password is said in the Database group's words" says \
  "opendmtq db test $MARIADB_URL --password-file wrong-password" "the user or the password is not right"
expect "a name that is not found, the same" says \
  "opendmtq db move mariadb://opendmtq@nowhere.invalid/opendmtq --password-file db-password" \
  "The move stopped: the name nowhere.invalid is not found. Nothing changed"
expect "and .env is as it was" test "$before" = "$(inside "sha256sum OpenDMTQ/.env")"

# 6. SQLite to MariaDB: stopped, prepared, copied, both the same, .env written, started again on it.
if inside "opendmtq db move $MARIADB_URL --password-file db-password" > /tmp/$PC-move1.log 2>&1; then
  pass "db move to MariaDB"
else
  cat /tmp/$PC-move1.log
  fail "db move to MariaDB"
fi
expect "the move says where the data is now and that the old stays" grep -q "The server now keeps its data in mariadb://opendmtq@$MARIADB:3306/opendmtq. The data in /home/player/OpenDMTQ/data/state/dmtq.db3 stays as it was." /tmp/$PC-move1.log
# The password kept in data/secrets as a typed one is, which .env names (DB-161): a file of the home folder would not come
# with data/ and .env to another PC.
expect ".env names the database and its password's file in data/secrets, never the password" inside "grep -qx 'DATABASE_URL=$MARIADB_URL' OpenDMTQ/.env && grep -qx 'DATABASE_PASSWORD_FILE=data/secrets/database-password' OpenDMTQ/.env && head -n 1 OpenDMTQ/data/secrets/database-password | grep -qx '$PASSWORD' && ! grep -q '$PASSWORD' OpenDMTQ/.env"
expect "the server is up again" healthy
expect "no database keeper on a network database" no_keeper
inside "opendmtq db" > /tmp/$PC-db1.log 2>&1 || true
expect "db names MariaDB, connected, at this release's schema, with the same plays and players" sh -c \
  "grep -q 'MariaDB 10.11' /tmp/$PC-db1.log && grep -q 'Connected' /tmp/$PC-db1.log && grep -q 'Schema *version 1' /tmp/$PC-db1.log \
   && grep -q '$figures' /tmp/$PC-db1.log && grep -q 'Set in .*\.env' /tmp/$PC-db1.log"
dump mariadb1
expect "MariaDB's dump is SQLite's, byte for byte" same sqlite0 mariadb1
inside "opendmtq status" > /tmp/$PC-status.log 2>&1 || true
expect "status names the database by its address" grep -Eq "Database +mariadb://opendmtq@$MARIADB:3306/opendmtq" /tmp/$PC-status.log

# 7. MariaDB to PostgreSQL, a network database to another.
if inside "opendmtq db move $POSTGRES_URL --password-file db-password" > /tmp/$PC-move2.log 2>&1; then
  pass "db move from MariaDB to PostgreSQL"
else
  cat /tmp/$PC-move2.log
  fail "db move from MariaDB to PostgreSQL"
fi
expect "the server is up again on PostgreSQL" healthy
inside "opendmtq db" > /tmp/$PC-db2.log 2>&1 || true
expect "db names PostgreSQL, connected, with the same plays and players" sh -c \
  "grep -q 'PostgreSQL 19' /tmp/$PC-db2.log && grep -q 'Connected' /tmp/$PC-db2.log && grep -q '$figures' /tmp/$PC-db2.log"
dump postgres2
expect "PostgreSQL's dump is SQLite's, byte for byte" same sqlite0 postgres2
# The settings the pages keep, in the database whichever it is; the migrations run again find nothing to do.
expect "settings set keeps a setting in the database" inside "opendmtq settings set METRICS_FROM local > /dev/null && opendmtq settings | grep -q 'METRICS_FROM.*local  (these pages)'"
# Back to its default, which the list names by the Settings card's short word.
expect "settings unset takes it out" inside "opendmtq settings unset METRICS_FROM > /dev/null && opendmtq settings | grep -q 'METRICS_FROM.*lan  (Default)'"
expect "db migrate: the database is at this release's schema" inside "opendmtq db migrate | grep -q \"the database is at this release's schema (version 1)\""

# 8. Back to SQLite: the file that was there kept aside, DATABASE_URL and the password's file out of .env, the keeper
#    again, and the data the same.
if inside "opendmtq db move sqlite:" > /tmp/$PC-move3.log 2>&1; then
  pass "db move back to SQLite"
else
  cat /tmp/$PC-move3.log
  fail "db move back to SQLite"
fi
expect "the file that was there is kept aside" inside "ls OpenDMTQ/data/state | grep -q '^dmtq.db3.before-move-'"
expect ".env has no database and no password's file again" inside "! grep -q '^DATABASE_' OpenDMTQ/.env"
expect "the server is up again on SQLite" healthy
expect "the keeper holds the file open again" keeper
dump sqlite3
expect "SQLite's dump after the round is the one before it, byte for byte" same sqlite0 sqlite3

# 9. MariaDB again: it holds this server's own older copy (its database id, from the move there), no other server's:
#    replaced without a question and without a backup (DB-156; another server's data: tools/tests/test_admin_backends.py).
expect "back to MariaDB, which holds this server's older copy, with no question" inside "opendmtq db move $MARIADB_URL --password-file db-password > /tmp/move5.log 2>&1"
expect "and no backup of its own older copy" inside "! ls OpenDMTQ/data/backups | grep -q before-replace"
dump mariadb5
expect "and the data is the same again" same sqlite0 mariadb5
expect "and back to SQLite" inside "opendmtq db move sqlite: > /tmp/move6.log 2>&1"
expect "the server is up at the end" healthy

# 10. PHP said nothing in the server's log.
if inside "grep -E 'PHP (Warning|Notice|Deprecated|Fatal error|Parse error)' OpenDMTQ/data/state/logs/server.log"; then
  fail "PHP complained in the server's log (above)"
else
  pass "PHP said nothing in the server's log"
fi
inside "opendmtq stop" >/dev/null 2>&1 || true

echo "$([ $failures = 0 ] && echo PASS || echo FAIL) a host install on $DISTRO moved to MariaDB and PostgreSQL and back: $failures failure(s)"
exit $((failures > 0))

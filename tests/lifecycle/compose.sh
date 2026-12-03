#!/usr/bin/env bash
# The server's life with Docker Compose, as its owner goes through it with the commands the admin pages' Server page names:
# delete-data (the parts listed, then some deleted with a backup made first), repair (the images built again, the data's
# checks, every part started again), an update (the images it replaced go), down (the database left in one file) and
# uninstall (keeping the data, then whole). On a folder of this tree with the pages'
# stand-in game files, under a compose project of its own.
#
# Usage: tests/lifecycle/compose.sh     (PORT, default 18741, the server's one port; NAME_PREFIX names the compose project;
#                                         KEEP=1 leaves what is left)
# Needs Docker with Compose; builds this tree's images under the project's own names.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PORT=${PORT:-18741}
# The compose project: its containers, network and images carry this name, and nothing else's.
PROJECT=${NAME_PREFIX:-odq}-compose-life
PASSWORD=compose-pass
# A made-up local network address: what phones would use, the address written into the app.
HOST=192.168.1.10:$PORT
WORK=$(mktemp -d)
SRV=$WORK/OpenDMTQ
failures=0

pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }
# expect <name> <command...>: PASS when the command succeeds.
expect() {
  local name=$1
  shift
  if "$@"; then pass "$name"; else fail "$name"; fi
}
# The HTTP status of an address (000 when nothing answers); more curl options after it.
code() { curl -s -o /dev/null -w '%{http_code}' -m 10 "$@" || true; }
# answers <address>: waits until the address answers 200 (two minutes at most).
answers() {
  for _ in $(seq 1 120); do
    [ "$(code "$1")" = 200 ] && return 0
    sleep 1
  done
  return 1
}
# The server's command line, in the server's folder, as its owner runs it; never changing Windows' firewall on a WSL
# machine (OPENDMTQ_NO_FIREWALL), uninstall and port included.
cli() { (cd "$SRV" && OPENDMTQ_NO_FIREWALL=1 ./opendmtq "$@"); }

cleanup() {
  (cd "$SRV" 2>/dev/null && COMPOSE_PROJECT_NAME=$PROJECT docker compose --profile tools down -v --remove-orphans >/dev/null 2>&1) || true
  # What the containers wrote belongs to their user: removed from inside an image (the edge's, which stays here).
  docker run --rm -u 0 -v "$WORK:/w" --entrypoint sh nginxinc/nginx-unprivileged:1.27.5-alpine -c 'rm -rf /w/* /w/.[!.]*' \
    >/dev/null 2>&1 || true
  docker image rm "$PROJECT-server:local" "$PROJECT-tools:local" >/dev/null 2>&1 || true
  rm -rf "$WORK" 2>/dev/null || true
}
if [ -z "${KEEP:-}" ]; then
  trap cleanup EXIT
fi

# This tree as a folder of its own, as a clone or a release's zip unpacks (without data/ and the scratch folders).
copy_tree() {
  mkdir -p "$SRV"
  tar -C "$ROOT" --exclude=./data --exclude=./_work --exclude=./.host --exclude=./.git --exclude=./.env -cf - . | tar -x -C "$SRV"
}

# The admin pages' Server page, signed in as the owner: on Docker Compose it names the commands.
server_page() {
  local jar
  jar=$(mktemp)
  curl -s -m 30 -c "$jar" -b "$jar" -o /dev/null "http://127.0.0.1:$PORT/opendmtq/admin/login"
  curl -s -m 30 -c "$jar" -b "$jar" -o /dev/null --data-urlencode "name=admin" --data-urlencode "password=$PASSWORD" \
    "http://127.0.0.1:$PORT/opendmtq/admin/login"
  curl -s -m 30 -c "$jar" -b "$jar" "http://127.0.0.1:$PORT/opendmtq/admin/server"
  rm -f "$jar"
}

# 1. A server set up and running, with the stand-in game files.
copy_tree
printf 'COMPOSE_PROJECT_NAME=%s\nPUBLIC_HOST=%s\nLISTEN_PORT=%s\nADMIN_PASSWORD=%s\n' "$PROJECT" "$HOST" "$PORT" "$PASSWORD" \
  > "$SRV/.env"
mkdir -p "$SRV/data/content"
(cd "$SRV" && docker compose build -q server)
docker run --rm -u "$(id -u):$(id -g)" -v "$SRV/data/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php \
  "$PROJECT-server:local" /ui/make_content.php /content >/dev/null
cli up > "$WORK/up.log" 2>&1 || true
expect "the server answers on its port" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
expect "the admin pages answer on it" answers "http://127.0.0.1:$PORT/opendmtq/admin/login"
page=$(server_page)
names() { for c in "./opendmtq down" "./opendmtq restart" "./opendmtq repair" "./opendmtq uninstall"; do grep -qF "$c" <<<"$page" || return 1; done; }
expect "the Server page names the commands that stop, restart, repair and uninstall it (ADM-115)" names

# 2. The data: listed by part with its size, then the logs deleted, a backup made first and kept (SRV-48).
cli delete-data > "$WORK/list.log" 2>&1 || true
expect "delete-data lists the parts with their size" grep -q '^database' "$WORK/list.log"
expect "and the game files" grep -q '^game' "$WORK/list.log"
# The owner's sign-in above is in the log of changes: what the deletion of the logs must empty.
rows() { python3 -I -c 'import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute(sys.argv[2]).fetchone()[0])' "$1" "$2"; }
signed_in="SELECT COUNT(*) FROM AuditLog WHERE what = 'login:ok'"
expect "the log of changes has the owner's sign-in" test "$(rows "$SRV/data/state/dmtq.db3" "$signed_in")" = 1
cli delete-data logs recordings --yes > "$WORK/delete.log" 2>&1 || true
sed 's/^/    /' "$WORK/delete.log"
expect "delete-data logs recordings --yes makes a backup first" grep -q 'backup data/backups/opendmtq-server-backup-.*-before-delete' "$WORK/delete.log"
expect "and deletes them" grep -q 'deleted: logs, recordings' "$WORK/delete.log"
expect "the backup is kept" sh -c "ls '$SRV/data/backups' | grep -q before-delete"
expect "the log of changes is empty now" test "$(rows "$SRV/data/state/dmtq.db3" "$signed_in")" = 0
expect "the database was not touched" grep -q 'database' "$WORK/list.log"
expect "the server still answers" answers "http://127.0.0.1:$PORT/opendmtq/health.php"

# 3. The repair: a data folder gone, then everything again (SRV-49).
rm -rf "$SRV/data/state/live-rec"
cli repair > "$WORK/repair.log" 2>&1 || true
sed 's/^/    /' "$WORK/repair.log"
expect "repair builds the images again" grep -q 'images built from this folder' "$WORK/repair.log"
expect "and starts the server again with them" grep -q 'the server runs again' "$WORK/repair.log"
expect "every step of the data's checks found it right or put it right" sh -c "! grep -q '^  error ' '$WORK/repair.log'"
expect "the database was looked at" grep -q 'ok    the database is whole' "$WORK/repair.log"
expect "the data folder is there again" test -d "$SRV/data/state/live-rec"
expect "and the owner's sign-in for the site is in place" grep -q "ok    the owner's sign-in for the players' site is in place" "$WORK/repair.log"
expect "the server answers" answers "http://127.0.0.1:$PORT/opendmtq/admin/login"

# 4. An update while it runs: other programs in both images. The images it replaced go, and nobody else's without a name (CLI-342).
ran() { docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" | xargs docker inspect -f '{{.Image}}' | sort -u; }
nameless() { docker image ls -q --no-trunc --filter dangling=true "$@" | sort; }
others() { comm -23 <(nameless) <(nameless --filter "label=com.docker.compose.project=$PROJECT"); }
before=$(docker image inspect -f '{{.Id}}' "$PROJECT-server:local" "$PROJECT-tools:local")
others > "$WORK/others.txt"
echo '<?php // The next release.' > "$SRV/server/game/next_release.php"
echo '# The next release.' > "$SRV/tools/opendmtq_tools/next_release.py"
cli up > "$WORK/update.log" 2>&1 || true
tail -n 12 "$WORK/update.log" | sed 's/^/    /'
expect "an update: the server answers" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
expect "it runs on other images" test -z "$(comm -12 <(ran) <(sort <<<"$before"))"
expect "each of the two images is built once ($(docker image ls -q --no-trunc --filter "label=com.docker.compose.project=$PROJECT" | wc -l))" \
  test "$(docker image ls -q --no-trunc --filter "label=com.docker.compose.project=$PROJECT" | wc -l)" = 2
expect "the images it ran before are gone" sh -c "! docker image inspect $(tr '\n' ' ' <<<"$before") 2>/dev/null | grep -q '\"Id\"'"
expect "and it says so" grep -q 'removed 2 images this server ran before' "$WORK/update.log"
expect "none of its own is left without a name" test -z "$(nameless --filter "label=com.docker.compose.project=$PROJECT")"
# (Other builds on this computer may add some meanwhile.)
expect "and every other image without one is there" sh -c "test -z \"\$(docker image ls -q --no-trunc --filter dangling=true | sort | comm -13 - '$WORK/others.txt')\""

# 5. down: what was played last is in the database's file, not in a log beside it (CLI-341).
expect "while it runs, the newest changes are in the log" test -s "$SRV/data/state/dmtq.db3-wal"
server_page >/dev/null
cli down > "$WORK/down.log" 2>&1 || true
sed 's/^/    /' "$WORK/down.log"
expect "down: the database is in one file" sh -c "cd '$SRV/data/state' && test -s dmtq.db3 && ! ls dmtq.db3-* 2>/dev/null"
mkdir "$WORK/backup" && tar -C "$WORK/backup" -xzf "$(ls -t "$SRV"/data/backups/*-stop.tar.gz | head -n 1)" dmtq.db3
expect "with the owner's last sign-in in it, as its backup has" \
  test "$(rows "$SRV/data/state/dmtq.db3" "$signed_in") $(rows "$WORK/backup/dmtq.db3" "$signed_in")" = "1 1"
cli up > "$WORK/up1.log" 2>&1 || true
expect "and the server goes on with it" answers "http://127.0.0.1:$PORT/opendmtq/health.php"

# 6. A server that does not start: up says the words of what failed, and for one ended from outside how it ended (CLI-344).
cli down > /dev/null 2>&1 || true
mv "$SRV/data/state/dmtq.db3" "$WORK/whole.db3"
printf 'No database at all. %.0s' $(seq 1 200) > "$SRV/data/state/dmtq.db3"
chmod 666 "$SRV/data/state/dmtq.db3"
damaged='error: the server does not start: cannot prepare the database: .*file is not a database$'
expect "a damaged database: up fails" sh -c "cd '$SRV' && ! OPENDMTQ_NO_FIREWALL=1 ./opendmtq up > '$WORK/damaged.log' 2>&1"
expect "and says what is wrong with it" grep -q "$damaged" "$WORK/damaged.log"
LOG_FORMAT=json cli up > "$WORK/damaged-json.log" 2>&1 || true
expect "the same where the log is JSON lines" grep -q "$damaged" "$WORK/damaged-json.log"
tail -n 2 "$WORK/damaged-json.log" | sed 's/^/    /'
rm -f "$SRV/data/state/dmtq.db3"*
mv "$WORK/whole.db3" "$SRV/data/state/dmtq.db3"
cli down > /dev/null 2>&1 || true
# Ended as soon as it runs, before its database is ready.
(for _ in $(seq 1 600); do docker kill "$PROJECT-server" >/dev/null 2>&1 && break; sleep 0.1; done) &
killer=$!
cli up > "$WORK/killed.log" 2>&1 || true
wait "$killer"
tail -n 4 "$WORK/killed.log" | sed 's/^/    /'
expect "one ended from outside: how, and no line of its log for the reason" \
  grep -q 'error: the server ended (ended from outside by signal 9) and gave no reason' "$WORK/killed.log"
cli up > "$WORK/up2.log" 2>&1 || true
expect "and the next start goes on" answers "http://127.0.0.1:$PORT/opendmtq/health.php"

# 7. Uninstall, keeping the data: the containers and the images go, data/ and .env stay (DEP-49).
cli uninstall --keep-data --yes > "$WORK/uninstall.log" 2>&1 || true
sed 's/^/    /' "$WORK/uninstall.log"
expect "uninstall --keep-data removes the containers" test -z "$(docker ps -aq --filter "name=^$PROJECT-")"
expect "and the images built for it" sh -c "! docker image inspect '$PROJECT-server:local' >/dev/null 2>&1 && ! docker image inspect '$PROJECT-tools:local' >/dev/null 2>&1"
expect "every one of them" test -z "$(docker image ls -q --filter "label=com.docker.compose.project=$PROJECT")"
# (Docker keeps the edge's for another server on this computer that runs it.)
expect "and the edge's" sh -c "grep -q 'removed the image nginxinc/' '$WORK/uninstall.log' || docker ps -a --format '{{.Image}}' | grep -q '^nginxinc/'"
expect "and leaves only data/ and .env in the folder" test "$(ls -A "$SRV" | tr '\n' ' ')" = ".env data "
expect "nothing answers on the port" test "$(code "http://127.0.0.1:$PORT/opendmtq/health.php")" = 000

# 8. The program put back over the data, the server as it was, then uninstalled whole.
copy_tree
cli up > "$WORK/up2.log" 2>&1 || true
expect "put back over the data kept, the server answers" answers "http://127.0.0.1:$PORT/opendmtq/health.php"
cli uninstall --yes > "$WORK/uninstall2.log" 2>&1 || true
sed 's/^/    /' "$WORK/uninstall2.log"
expect "uninstall --yes removes the folder, the data with it" test ! -e "$SRV"
expect "and the containers" test -z "$(docker ps -aq --filter "name=^$PROJECT-")"

echo "$([ $failures = 0 ] && echo PASS || echo FAIL) the server's life with Docker Compose: $failures failure(s)"
exit $((failures > 0))

#!/usr/bin/env bash
# The Windows bundle under Wine, on Linux: a smoke test for when no Windows is at hand (CI's windows job runs the bundle
# on Windows itself, tests/windows/run.ps1). Builds the bundle (host/windows/build.sh), lays out the pages' stand-in game
# files like the game's client data and song data, starts OpenDMTQ.exe as a double-click does, and checks the game
# server's contract (tests/game/protocol.py), the admin pages, and the setup pages: the one-time sign-in, the import
# from the folder, and another address with the restart it makes. Needs Docker; nothing of the game's own, but with APK=
# the game's client goes through the setup too and the phone app is built with the bundle's Java, Apktool and signer.
#
# Wine is not Windows. Four things differ, and the test changes only its own copy of the bundle for them:
# - Wine (8.0 at least) lacks propsys' VariantToString, which Python's WMI module calls for platform details: it goes,
#   and so does its line in the bundle's list of its files (the repair would rightly call it missing).
# - Wine prefers its own C runtime, whose version PHP refuses: Wine is told to take the bundle's copies.
# - Under Wine, Python cannot start with its output sent to a file: the output goes through a pipe.
# - PHP's opcache cannot share its memory between Apache's processes there; it is off by default anyway.
#
# Usage: tests/windows/wine.sh      (NO_BUILD=1 tests the bundle already in OUT, default _work/windows; PORT, default 18731;
#                                    CLOSED=1 runs all of it on a network with no way out, as docs/closed-network.md says it works;
#                                    APK=<the game's client> also imports it in the setup and builds the phone app with it)
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=${OUT:-$ROOT/_work/windows}
PORT=${PORT:-18731}
# NAME_PREFIX names this run's container and network, TAG its Wine image, apart from another run's on the same machine.
NAME_PREFIX=${NAME_PREFIX:-odq}
WINE_IMAGE=opendmtq-wine:${TAG:-local}

# ------------------------------------------------------------------------------ outside: build, then the Wine container

if [ -z "${IN_WINE:-}" ]; then
  if [ -z "${NO_BUILD:-}" ]; then
    "$ROOT/host/windows/build.sh" "$OUT"
  fi
  [ -f "$OUT/OpenDMTQ/OpenDMTQ.exe" ] || { echo "FAIL no bundle in $OUT (run host/windows/build.sh)"; exit 1; }
  # WineHQ's stable Wine, at a fixed version. Debian's own (8.0) lacks a network call Java makes when it seeds its random
  # numbers (java.net.NetworkInterface.getAll), so keytool and the signer died there and the app's build could not be tried.
  docker build -q -t "$WINE_IMAGE" - >/dev/null <<'DOCKERFILE'
FROM debian:12
RUN dpkg --add-architecture i386 && apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
      --no-install-recommends ca-certificates curl gnupg python3 php-cli >/dev/null \
    && mkdir -pm755 /etc/apt/keyrings \
    && curl -fsSL https://dl.winehq.org/wine-builds/winehq.key | gpg --dearmor -o /etc/apt/keyrings/winehq-archive.key \
    && curl -fsSL -o /etc/apt/sources.list.d/winehq-bookworm.sources \
      https://dl.winehq.org/wine-builds/debian/dists/bookworm/winehq-bookworm.sources \
    && apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --install-recommends \
      winehq-stable=11.0.0.0~bookworm-1 wine-stable=11.0.0.0~bookworm-1 wine-stable-amd64=11.0.0.0~bookworm-1 \
      wine-stable-i386=11.0.0.0~bookworm-1 >/dev/null \
    && rm -rf /var/lib/apt/lists/*
ENV PATH=/opt/wine-stable/bin:$PATH
# The Korean locale, which Wine takes its code page for programs that are not Unicode from (949, as a Korean Windows has).
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends locales >/dev/null \
    && sed -i 's/^# ko_KR.UTF-8 UTF-8/ko_KR.UTF-8 UTF-8/' /etc/locale.gen && locale-gen >/dev/null && rm -rf /var/lib/apt/lists/*
DOCKERFILE
  status=0
  if [ -n "${CLOSED:-}" ]; then
    # An internal network: the container gets a private address, and nothing it sends gets past this machine.
    net=$NAME_PREFIX-closed
    docker network inspect "$net" >/dev/null 2>&1 || docker network create --internal --subnet "${CLOSED_SUBNET:-192.168.98.0/24}" "$net" >/dev/null
  else
    # A network of this run's own, which the database below shares (WINE_SUBNET names its addresses where Docker's own
    # choice would meet another's).
    net=$NAME_PREFIX-wine-net
    docker network inspect "$net" >/dev/null 2>&1 || docker network create ${WINE_SUBNET:+--subnet "$WINE_SUBNET"} "$net" >/dev/null
  fi
  network=(--network "$net")
  # A MariaDB server on the same network, which the admin pages move the server's data to near the end, as an owner moves
  # it from the Server page (its address handed in: Wine's programs ask the system's resolver, which needs no name then).
  docker rm -f "$NAME_PREFIX-wine-db" >/dev/null 2>&1 || true
  docker run -d --name "$NAME_PREFIX-wine-db" "${network[@]}" -e MARIADB_DATABASE=opendmtq -e MARIADB_USER=opendmtq \
    -e MARIADB_PASSWORD=winetest-db -e MARIADB_RANDOM_ROOT_PASSWORD=1 mariadb:12.3.3 >/dev/null
  db_host=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$NAME_PREFIX-wine-db")
  for _ in $(seq 1 60); do
    docker exec "$NAME_PREFIX-wine-db" healthcheck.sh --connect --innodb_initialized >/dev/null 2>&1 && break
    sleep 2
  done
  client=()
  if [ -n "${APK:-}" ]; then
    [ -f "$APK" ] || { echo "FAIL no such client: $APK"; exit 1; }
    client=(-v "$(cd "$(dirname "$APK")" && pwd)/$(basename "$APK"):/client.apk:ro" -e CLIENT=/client.apk)
  fi
# A Korean Windows: its language (LANG) and a user whose name, and so whose folder, has Korean letters (WINEUSERNAME).
  docker run --rm --name "$NAME_PREFIX-wine" "${network[@]}" "${client[@]}" -e IN_WINE=1 -e PORT="$PORT" -e CLOSED="${CLOSED:-}" -e WINEDEBUG=-all \
    -e LANG=ko_KR.UTF-8 -e USER=홍길동 -e WINEUSERNAME=홍길동 -e DB_HOST="$db_host" \
    -e WINEPREFIX=/tmp/wine -v "$OUT/OpenDMTQ:/bundle:ro" -v "$ROOT:/repo:ro" "$WINE_IMAGE" bash /repo/tests/windows/wine.sh \
    || status=$?
  docker rm -f "$NAME_PREFIX-wine-db" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  exit "$status"
fi

# ------------------------------------------------------------------------------ inside: the bundle under Wine

failures=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }
# expect <name> <command...>: PASS when the command succeeds.
expect() {
  local name=$1
  shift
  if "$@"; then pass "$name"; else fail "$name"; fi
}
code() { curl -s -o /dev/null -w '%{http_code}' -m 10 "$1"; }
is() { [ "$(code "$2")" = "$1" ]; }

# Closed means closed, or this test would prove nothing.
if [ -n "${CLOSED:-}" ]; then
  expect "this container has no way out" sh -c '! curl -s -m 5 -o /dev/null https://github.com'
fi
export WINEDLLOVERRIDES="vcruntime140=n;vcruntime140_1=n"
# What a window that went wrong shows: a Python error, a line with "error:", or the program's own stop line ("  error ...").
WENT_WRONG='Traceback|error:|^ *error '
# Wine sets itself up on its first program, with a line or two about it: not part of what is checked. Its user folder is
# named after USER (a Korean name, outside), and its code page for programs that are not Unicode is the one LANG's
# language has: 949, as on a Korean Windows.
wine cmd /c ver >/dev/null 2>&1 || true
# The bundle's copy, with the Wine changes above, where the README's way puts it: unpacked in the user's own folder,
# whose name has Korean letters (and a space in the bundle's), as C:\Users\<name>\Open DMTQ. Every path the bundle
# writes, every one its Apache reads, and the folder PHP loads its extensions from (in that code page) must survive it.
D="$WINEPREFIX/drive_c/users/$USER/Open DMTQ"
cp -r /bundle "$D"
cd "$D"
rm -f runtime/python/_wmi.pyd
sed -i '/runtime\/python\/_wmi\.pyd$/d' app/MANIFEST.sha256 2>/dev/null || true
# Or the folder would prove nothing: the code page is the one a Korean Windows has.
code_page() { wine runtime/python/python.exe -I -c "import ctypes; print(ctypes.windll.kernel32.GetACP())" 2>/dev/null | tr -d '\r'; }
expect "Wine's code page for programs that are not Unicode is Korean's, 949" test "$(code_page)" = 949

expect "OpenDMTQ.exe starts the bundle's Python and the host program" sh -c 'wine OpenDMTQ.exe --help 2>&1 | grep -q "Run an OpenDMTQ server without containers"'

# The pages' stand-in game files, laid out like the game's client data and song data.
# Under the name of the game host's folder, which the import knows them by (tests/game_host.py: the repository's text
# names none of the game's own).
GAME_HOST=$(python3 /repo/tests/game_host.py)
mkdir -p /tmp/content "/tmp/game/$GAME_HOST" /tmp/game/_info
php /repo/tests/ui/make_content.php /tmp/content >/dev/null
cp -r /tmp/content/web/. "/tmp/game/$GAME_HOST/"
cp /tmp/content/songs.json /tmp/game/_info/songList.json
# A first start as a person makes it: no .env yet. OpenDMTQ.exe writes one (this PC's address, a free port, a password)
# and runs the server, the setup pages opened. Windows' Python lacks some of Linux's calls for that file (no fchmod, no
# user ids), and the address is found on Windows' own terms, also on a network with no way out.
(OPENDMTQ_START_WAIT=5 timeout 900 wine OpenDMTQ.exe 2>&1 | cat > /tmp/first.log &)
for _ in $(seq 1 150); do
  grep -q '^ADMIN_PASSWORD=' .env 2>/dev/null && break
  grep -qE "$WENT_WRONG" /tmp/first.log 2>/dev/null && break
  sleep 2
done
expect "a first start with no .env writes one: the address, the port, a password" \
  sh -c "grep -q '^PUBLIC_HOST=' .env && grep -q '^LISTEN_PORT=' .env && grep -q '^ADMIN_PASSWORD=' .env"
# (Nothing written: the checks below say so too, and the test goes on to the rest.)
first=$(sed -n 's/^LISTEN_PORT=\([0-9]*\).*/\1/p' .env 2>/dev/null | tr -d '\r' || true)
for _ in $(seq 1 150); do
  case "$(code "http://127.0.0.1:${first:-1}/opendmtq/health.php")" in 200 | 503) break ;; esac
  grep -qE "$WENT_WRONG" /tmp/first.log 2>/dev/null && break
  sleep 2
done
expect "and runs the server on the port it chose (${first:-none})" sh -c "case \$(curl -s -o /dev/null -w '%{http_code}' -m 10 \
  http://127.0.0.1:${first:-1}/opendmtq/health.php) in 200 | 503) exit 0 ;; esac; exit 1"
expect "with nothing gone wrong in its window" sh -c "! grep -qE '$WENT_WRONG' /tmp/first.log"
grep -qE "$WENT_WRONG" /tmp/first.log && tail -n 30 /tmp/first.log
# PHP's own parts (its database and multibyte text functions) load from the Korean user folder: php.ini names their folder
# in the code page PHP reads it in (before 0.11.4 not one loaded there, and the server never started).
php_has() { wine runtime/php/php.exe -c .host/run/php.ini -m 2>/dev/null | tr -d '\r' | grep -qx "$1"; }
php_loads_its_parts() { php_has sqlite3 && php_has mbstring; }
expect "PHP loads its extensions from the user folder" php_loads_its_parts
# A new install's one port is 8791: the players' site, the admin pages and the API on it (DEP-46), the admin service's own
# port elsewhere on loopback, never shown.
expect "a new install takes port 8791 (${first:-none})" test "${first:-}" = 8791
inner=$(tr -d '\r\n' < .host/run/admin.port 2>/dev/null || true)
expect "the admin service's own port is another, chosen at the start and not in .env (${inner:-none})" \
  sh -c "test -n '$inner' && test '$inner' != 8791 && ! grep -q '^ADMIN_PORT=' .env"
expect "the window names the admin pages on that port" grep -q "/opendmtq/admin/" /tmp/first.log
expect "and no other port" sh -c "! grep -q ':$inner' /tmp/first.log"
expect "the admin pages answer on it" is 200 "http://127.0.0.1:${first:-1}/opendmtq/admin/login"
# owner_signs_in <port> <password> <when>: the ID and password the window and .env name open the admin pages and the
# players' site alike (ADM-105), each in a browser of its own. The owner's own case: the site refused them.
owner_signs_in() {
  local jar code
  jar=$(mktemp)
  curl -s -m 30 -c "$jar" -b "$jar" -o /dev/null "http://127.0.0.1:$1/opendmtq/admin/login"
  code=$(curl -s -m 30 -c "$jar" -b "$jar" -o /dev/null -w '%{http_code}' --data-urlencode "name=admin" \
    --data-urlencode "password=$2" "http://127.0.0.1:$1/opendmtq/admin/login")
  expect "$3, the owner signs in to the admin pages with .env's password ($code)" test "$code" = 302
  rm -f "$jar"
  jar=$(mktemp)
  curl -s -m 30 -c "$jar" -b "$jar" -o /dev/null "http://127.0.0.1:$1/opendmtq/login.php"
  code=$(curl -s -m 30 -c "$jar" -b "$jar" -o /dev/null -w '%{http_code}' --data-urlencode "user=admin" \
    --data-urlencode "password=$2" -d "next=/opendmtq/" "http://127.0.0.1:$1/opendmtq/login.php")
  expect "$3, the owner signs in to the players' site with the same ID and password ($code)" test "$code" = 303
  rm -f "$jar"
}
made=$(sed -n 's/^ADMIN_PASSWORD=//p' .env 2>/dev/null | tr -d '\r' || true)
owner_signs_in "${first:-1}" "$made" "on a first start"
# Its window closed: everything it started stops with it. The rest runs with this test's own ports and settings.
wineserver -k 2>/dev/null || true
sleep 3
rm -rf .env .host/run

# The settings setup would write, with this test's ports.
ADMIN=$((PORT + 1))
printf 'PUBLIC_HOST=127.0.0.1:%s\r\nLISTEN_PORT=%s\r\nADMIN_PORT=%s\r\nADMIN_PASSWORD=winetest\r\n' "$PORT" "$PORT" "$ADMIN" > .env
# A stop the admin pages asked of an earlier run whose window closed before it read it: not this run's to do.
mkdir -p .host/run && echo 0 > .host/run/stop.request
# The number of an earlier run that the PC was switched off under, which another program has had since: no running server.
taken=$(wine tasklist /NH /FO CSV 2>/dev/null | tr -d '\r' | sed -n 's/^"services.exe","\([0-9]*\)".*/\1/p')
printf %s "$taken" > .host/run/host.pid

# OpenDMTQ.exe as a double-click starts it: setup, then the server in its window, the setup pages opened for what is
# left. Its output goes through a pipe (see above). The wait for the first answer is cut to a few seconds, far less than
# Apache takes here: this is the slow first start of a PC whose antivirus looks at every new program. Until it answers:
# with nothing imported yet, its health page says so (503, no client data).
(OPENDMTQ_START_WAIT=5 timeout 1500 wine OpenDMTQ.exe 2>&1 | cat > /tmp/run.log &)
for _ in $(seq 1 150); do
  case "$(code "http://127.0.0.1:$PORT/opendmtq/health.php")" in 200 | 503) break ;; esac
  sleep 2
done
if [ "$(code "http://127.0.0.1:$PORT/opendmtq/health.php")" = 503 ]; then
  pass "a double-click on OpenDMTQ.exe runs the server on the bundle's Apache and PHP, waiting for the game's files"
  # Two of the watch's rounds later: the earlier run's stop did not end this one.
  sleep 5
  expect "a stop asked of an earlier run is not this run's" is 503 "http://127.0.0.1:$PORT/opendmtq/health.php"
  expect "nor is an earlier run's number, another program's by now ($taken)" test -n "$taken" -a "$(cat .host/run/host.pid)" != "$taken"
else
  tail -n 30 /tmp/run.log data/state/logs/server.log data/state/logs/programs.log 2>/dev/null || true
  fail "a double-click on OpenDMTQ.exe runs the server on the bundle's Apache and PHP, waiting for the game's files"
  exit 1
fi
expect "the admin pages answer on the server's one port" is 200 "http://127.0.0.1:$PORT/opendmtq/admin/login"
# The figures' reader (metrics.php --log on the bundle's windowless php-win.exe, Apache's piped log of every request)
# runs and counts what Apache served: it marks the counters' start in the run folder, and its lines come in its folder
# (or, once folded, in the base it keeps).
counted() { test -f .host/run/metrics/started && { ls .host/run/metrics/apache-*.log || ls .host/run/metrics/base.ser; } >/dev/null 2>&1; }
for _ in $(seq 1 20); do
  counted && break
  sleep 1
done
expect "Apache's log of every request reaches the figures' reader (php-win.exe metrics.php --log)" counted
# The database the server keeps its data in, through the bundle's own PDO drivers: SQLite's file (DEP-307).
expect "OpenDMTQ.exe db names SQLite's file, connected" sh -c "wine OpenDMTQ.exe db 2>&1 | tr -d '\r' | grep -q 'SQLite, a file on this PC' \
  && wine OpenDMTQ.exe db 2>&1 | grep -q 'Connected'"
# The settings above are a server set up before 0.11.0 (ADMIN_PORT beside the rest, Windows line ends): that line leaves
# .env at the start, and nothing answers on the admin pages' old port (DEP-47).
expect "an ADMIN_PORT from before 0.11.0 leaves .env at the start" sh -c "! grep -q '^ADMIN_PORT=' .env && grep -q '^ADMIN_PASSWORD=winetest' .env"
expect "and nothing answers on the admin pages' old port" is 000 "http://127.0.0.1:$ADMIN/opendmtq/admin/login"
expect "signed out, the site asks to sign in" is 302 "http://127.0.0.1:$PORT/opendmtq/index.php"

# The setup pages, as the browser the window opened sees them: signed in by the one-time key it carries (the file the
# window wrote, though the server answered only after the wait ran out), the PC's drives to pick from, and the import of
# the folder.
A="http://127.0.0.1:$PORT/opendmtq/admin"
jar=/tmp/admin.cookies
web() { curl -s -m 60 -c "$jar" -b "$jar" "$@"; }
token() { grep -o 'name="csrf" value="[^"]*"' | head -n 1 | cut -d'"' -f4; }
for _ in $(seq 1 30); do
  [ -s .host/run/signin.token ] && break
  sleep 1
done
expect "a first start slower than the wait: the window says it is still waiting" grep -q "still waiting" /tmp/run.log
went=$(web -o /dev/null -w '%{http_code} %{redirect_url}' "$A/setup/start?key=$(cat .host/run/signin.token 2>/dev/null)")
expect "the window's one-time link signs the browser in ($went)" test "$went" = "302 $A/setup"
files=$(web "$A/setup")
# Each drive among the picker's places, named as people know it, its path in the link's title.
expect "the setup offers the PC's drives to pick a folder from" grep -qE 'title="Z:\\">(Drive Z:|Z: 드라이브)</a>' <<<"$files"
job=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(token <<<"$files")" --data-urlencode 'path=Z:\tmp\game' \
  -d "songs=yes" "$A/setup/import" | sed -n 's/.*[?&]job=\([0-9a-f]*\).*/\1/p')
expect "the setup starts the import" test -n "$job"
state=running
for _ in $(seq 1 300); do
  state=$(web "$A/jobs/$job" | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo gone)
  [ "$state" = running ] || break
  sleep 1
done
[ "$state" = "done" ] || web "$A/jobs/$job" | python3 -c 'import json, sys; print("\n".join(json.load(sys.stdin)["log"][-30:]))' || true
expect "the import from Z:\\tmp\\game ends well ($state)" test "$state" = "done"
expect "with the game's files in, the server is healthy" is 200 "http://127.0.0.1:$PORT/opendmtq/health.php"
expect "a song's jacket is served from the imported content" is 200 "http://127.0.0.1:$PORT/viewImg/eye/fixture1.png"
# An archive of them, as many people have them: Windows' 7-Zip lists its paths with backslashes.
wine runtime/7zip/7z.exe a -tzip -bso0 -bsp0 'Z:\tmp\game-files.zip' 'Z:\tmp\game' >/dev/null 2>&1
job=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/setup" | token)" --data-urlencode 'path=Z:\tmp\game-files.zip' \
  -d "songs=yes" "$A/setup/import" | sed -n 's/.*[?&]job=\([0-9a-f]*\).*/\1/p')
state=running
for _ in $(seq 1 300); do
  state=$(web "$A/jobs/$job" | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo gone)
  [ "$state" = running ] || break
  sleep 1
done
[ "$state" = "done" ] || web "$A/jobs/$job" | python3 -c 'import json, sys; print("\n".join(json.load(sys.stdin)["log"][-30:]))' || true
expect "the import from an archive ends well ($state)" test "$state" = "done"
expect "and it found the game's files in the archive" sh -c "web() { curl -s -m 60 -b $jar \"\$@\"; }; web '$A/jobs/$job' | grep -q 'game-files.zip'"
expect "with the archive's files in, the server is healthy" is 200 "http://127.0.0.1:$PORT/opendmtq/health.php"
# What the setup says of each file, as its lists ask (Windows' 7-Zip lists the archive): the folder and the archive of the
# client data and the song data, and the iPhone app, which is of no use.
: > /tmp/game.ipa
what() { web -G --data-urlencode "path=$1" "$A/setup/what"; }
# said <path> <true|false> <words>: the setup's answer for that file, shown, has that verdict and those words.
said() {
  what "$1" > /tmp/said.json
  echo "    $(cat /tmp/said.json)"
  grep -q "\"ok\": *$2" /tmp/said.json && grep -q "$3" /tmp/said.json
}
expect "the setup says the folder holds the client data" said 'Z:\tmp\game' true 'Client data'
expect "and so does the archive, read by Windows' 7-Zip" said 'Z:\tmp\game-files.zip' true 'Client data'
expect "and the iPhone app is of no use" said 'Z:\tmp\game.ipa' false 'iPhone app'
# The game server's contract, as on the image and on a host install.
if python3 /repo/tests/game/protocol.py "http://127.0.0.1:$PORT"; then
  pass "the game server's contract on the Windows bundle"
else
  fail "the game server's contract on the Windows bundle"
fi

# The game's locks, quests and mails from the command line while the window runs the server (WIN-603): a song by its Korean
# title, words in both languages, what there is of it afterwards, and all of it off again.
game() { timeout 300 wine OpenDMTQ.exe game "$@" 2>&1 | tr -d '\r'; }
said_of_it() { tee -a /tmp/game.log | grep -q "$1"; }
game songs 정원 | said_of_it '새벽의 정원' && pass "WIN-603 OpenDMTQ.exe game songs lists a song by its Korean title" || fail "WIN-603 OpenDMTQ.exe game songs lists a song by its Korean title"
game lock '새벽의 정원' --level 20 | said_of_it 'ok *1 lock kept' && pass "WIN-603 locks it" || fail "WIN-603 locks it"
game quest add --goal clear,count=2 --gift max=500 --name 'Two songs' --name-ko '두 곡' | said_of_it 'Gives *500 MAX POINT' && pass "WIN-603 makes a quest" || fail "WIN-603 makes a quest"
game mail send Hello --text 'See you' --gift q=5 | said_of_it 'To *everybody, ' && pass "WIN-603 writes a mail" || fail "WIN-603 writes a mail"
game > /tmp/game-now.log
cat /tmp/game-now.log >> /tmp/game.log
expect "WIN-603 and all three are there" sh -c "grep -q 'Locked *1 song' /tmp/game-now.log && grep -q 'Two songs' /tmp/game-now.log && grep -q 'Mails *1 there' /tmp/game-now.log"
game unlock --all | said_of_it 'ok *1 lock taken off' && pass "WIN-603 and the lock is off again" || fail "WIN-603 and the lock is off again"
grep -qE "$WENT_WRONG" /tmp/game.log && cat /tmp/game.log || true

# Another address, chosen in the setup: the window starts every program again for it (on Windows, Apache's worker is
# ended with its parent, or the new Apache would find the port taken), and the page comes back signed in.
lan=$(hostname -I | tr ' ' '\n' | grep -E '^(10|172\.(1[6-9]|2[0-9]|3[01])|192\.168)\.' | head -n 1 || true)
if [ -n "$lan" ]; then
  before=$(web "$A/setup/ping")
  # What Apache's configuration last passed its check as (server.py check_apache), and when the restart was asked for.
  checked=$(stat -c %y .host/run/httpd.checked 2>/dev/null || echo none)
  asked_at=$(date +%s)
  page=$(web --data-urlencode "csrf=$(web "$A/setup?step=address" | token)" -d "host=$lan" "$A/setup/address")
  expect "the setup saves the new address to .env" grep -q "^PUBLIC_HOST=$lan:$PORT" .env
  # The way back, as the page's script reads it: its data-back attribute, its HTML escapes undone as a browser does.
  back=$(grep -o 'data-back="[^"]*"' <<<"$page" | sed -e 's/^data-back="//' -e 's/"$//' -e 's/&amp;/\&/g')
  expect "the page that waits for the restart carries the way back, with its one-time key" \
    test "${back#/opendmtq/admin/setup/start?key=}" != "$back"
  restarted=no
  # Through the server's one port: the answer comes once Apache is back too, which takes longer under Wine than the
  # admin service alone (the page itself waits for as long as it takes).
  for _ in $(seq 1 300); do
    now=$(curl -s -m 3 "$A/setup/ping" || true)
    if [ -n "$now" ] && [ "$now" != "$before" ]; then restarted=yes; break; fi
    sleep 1
  done
  expect "the window starts the server again by itself ($(( $(date +%s) - asked_at )) s)" test "$restarted" = yes
  # The address is in Apache's configuration: a configuration its check never passed, checked before Apache starts.
  expect "another address: Apache's configuration is checked again" \
    test "$(stat -c %y .host/run/httpd.checked 2>/dev/null || echo none)" != "$checked"
  for _ in $(seq 1 60); do
    [ "$(code "http://$lan:$PORT/opendmtq/health.php")" = 200 ] && break
    sleep 2
  done
  expect "the server answers at the new address" is 200 "http://$lan:$PORT/opendmtq/health.php"
  went=$(web -o /dev/null -w '%{http_code} %{redirect_url}' "http://127.0.0.1:$PORT$back")
  expect "the page comes back signed in, at the players' step ($went)" test "$went" = "302 $A/setup?step=players"
else
  echo "SKIP no private address in this container: the address change is not tried"
fi
# The runtime for newer phones, from the bundle alone (it has one when the PC that built it had one). The app's build after it
# needs a client, which this test has not got.
if [ -f app/tools/opendmtq_tools/opendmtq-arm32-runtime.zip ]; then
  # Through a pipe, as the start above: Python under Wine cannot start with its output going straight to a file.
  timeout 300 wine OpenDMTQ.exe runtime 2>&1 | cat > /tmp/runtime.log || true
  tail -n 6 /tmp/runtime.log
  expect "the runtime comes out of the bundle: Android's libraries" test -s data/apk/arm32/sysroot/lib/libc.so
  expect "the translator" test -s data/apk/arm32/arm64-v8a/libarm32.so
  expect "and every license" test -s data/apk/arm32/notices/android-NOTICE.html.gz
  expect "nothing was fetched for it" sh -c '! grep -q "Fetching" /tmp/runtime.log'
  sha256sum data/apk/arm32/sysroot/lib/libc.so data/apk/arm32/arm64-v8a/libarm32.so
else
  echo "SKIP this bundle has no runtime: the PC that built it had none"
fi
# The phone app, built from a real client (APK=...): imported in the setup, said to be the original or a copy changed for
# another server, then the setup's own build with the bundle's Java, Apktool and signer, and the runtime above.
if [ -n "${CLIENT:-}" ]; then
  mkdir -p /tmp/client
  cp "$CLIENT" /tmp/client/game.apk
  expect "the setup says what the client is" said 'Z:\tmp\client\game.apk' true 'original: ready\|changed for another server'
  job=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/setup" | token)" --data-urlencode 'path=Z:\tmp\client' \
    "$A/setup/import" | sed -n 's/.*[?&]job=\([0-9a-f]*\).*/\1/p')
  state=running
  for _ in $(seq 1 300); do
    state=$(web "$A/jobs/$job" | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo gone)
    [ "$state" = running ] || break
    sleep 1
  done
  expect "the client is imported ($state)" test -f data/apk/base/game.apk
  job=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/setup?step=app" | token)" "$A/setup/build" \
    | sed -n 's/.*[?&]job=\([0-9a-f]*\).*/\1/p')
  expect "the setup starts the app's build" test -n "$job"
  state=running
  for _ in $(seq 1 1500); do
    state=$(web "$A/jobs/$job" | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo gone)
    [ "$state" = running ] || break
    sleep 1
  done
  web "$A/jobs/$job" | python3 -c 'import json, sys; print("\n".join(json.load(sys.stdin)["log"][-40:]))' > /tmp/build.log 2>&1 || true
  grep -E "base |code |skipped|signing|adding|done|error" /tmp/build.log | head -20
  expect "the app's build ends well ($state)" test "$state" = "done"
  built=$(ls -t data/apk/out/opendmtq-phone-app-*.apk 2>/dev/null | head -n 1 || true)
  expect "the app is there (${built:-none})" test -n "$built"
  if [ -n "$built" ]; then
    list=$(python3 -m zipfile -l "$built" | awk '{print $1}')
    expect "it is signed" grep -q '^META-INF/.*\.RSA$' <<<"$list"
    expect "it carries the runtime for newer phones" grep -qx 'lib/arm64-v8a/libarm32.so' <<<"$list"
    expect "every code edit of the client went in" sh -c "! grep -q 'skipped' /tmp/build.log"
  fi
fi

# Apache's logs through logpipe.py on pythonw.exe (no console window of their own): written, the requests above in them
# (the health checks are left out of the access log on purpose).
expect "Apache writes its logs through logpipe.py on pythonw.exe" grep -q 'pythonw\.exe.* -I .*logpipe\.py' .host/run/httpd.conf
expect "Apache's error log is written" test -s data/state/logs/server.log
expect "and its access log, with the requests above" grep -q "GET /viewImg/eye/fixture1.png" data/state/logs/access.log
if grep -E "PHP (Warning|Notice|Deprecated|Fatal error|Parse error)" data/state/logs/server.log; then
  fail "PHP complained in the server's log (above)"
else
  pass "PHP said nothing in the server's log"
fi
# WIN-492: the figures' reader's child (metrics.php --setting) finds its file in the user folder with Korean letters: PHP
# gives a child its command line in the code page (949), where the file's path in UTF-8 came out garbled at every start.
if grep -a "Could not open input file" data/state/logs/server.log data/state/logs/programs.log 2>/dev/null; then
  fail "WIN-492 a PHP child of the server's could not open its file (above)"
else
  pass "WIN-492 every PHP child of the server's found its file in the Korean folder"
fi

# The logs for a log collector (MON-063): LOG_FORMAT=json set with OpenDMTQ.exe settings (the database,
# as the admin pages keep it). Within ten seconds the requests are JSON lines in access.jsonl beside access.log, which
# goes on in Apache's combined lines (the Logs page's), and Apache's own lines JSON lines in server.jsonl, written by the
# bundle's windowless php-win.exe; back to text, the lines as always again.
timeout 300 wine OpenDMTQ.exe settings set LOG_FORMAT json 2>&1 | cat > /tmp/logs-json.log || true
seen=no
for _ in $(seq 1 40); do
  curl -s -o /dev/null -m 10 "http://127.0.0.1:$PORT/opendmtq/login.php?from=logs" || true
  if grep -qF '"path":"/opendmtq/login.php","query":"from=logs","status":200' data/state/logs/access.jsonl 2>/dev/null; then
    seen=yes
    break
  fi
  sleep 1
done
expect "MON-063 LOG_FORMAT=json: within ten seconds the requests are JSON lines in access.jsonl" test "$seen" = yes
if [ "$seen" != yes ]; then
  # What the settings' reader says here, and Apache's own restart's words, for the failure's reason.
  tail -n 12 /tmp/logs-json.log data/state/logs/*.log 2>/dev/null || true
  grep -n 'jsonl\|LogLevel' .host/run/httpd.conf || true
  echo "logs.php --settings: $(wine runtime/php/php.exe -c .host/run/php.ini app/server/game/src/data/logs.php --settings 2>&1 | tr -d '\r')" || true
  wine runtime/apache/bin/httpd.exe -k restart -f "$(winepath -w .host/run/httpd.conf 2>/dev/null)" 2>&1 | tr -d '\r' | tail -n 4 || true
fi
expect "MON-063 written by the bundle's php-win.exe" grep -q 'php-win\.exe.*logs\.php.* --access --to' .host/run/httpd.conf
expect "MON-063 and access.log goes on in Apache's combined lines" grep -q '"GET /opendmtq/login.php?from=logs HTTP/1.1" 200' data/state/logs/access.log
expect "MON-063 Apache's own lines JSON lines in server.jsonl" grep -qF '"logger":"apache' data/state/logs/server.jsonl
timeout 300 wine OpenDMTQ.exe settings unset LOG_FORMAT 2>&1 | cat >> /tmp/logs-json.log || true
back=no
for _ in $(seq 1 40); do
  grep -q 'logpipe\.py.*server\.log' .host/run/httpd.conf && back=yes && break
  sleep 1
done
expect "MON-063 back to text within ten seconds: Apache's logs through logpipe.py again" test "$back" = yes
for _ in $(seq 1 30); do
  is 200 "http://127.0.0.1:$PORT/opendmtq/health.php" && break
  sleep 1
done
expect "MON-063 and the server answered through both changes" is 200 "http://127.0.0.1:$PORT/opendmtq/health.php"

# A backup of the server's own first (the Backups page's Back up now): what says the server had a database, below.
web -o /dev/null --data-urlencode "csrf=$(web "$A/backups" | token)" -d action=create "$A/backups"
# Stopped from the admin pages (Maintenance): the window's program stops every part, says so, and ends.
stopped=$(web -o /tmp/stopped.html -w '%{http_code}' --data-urlencode "csrf=$(web "$A/maintenance" | token)" "$A/server/stop")
expect "the admin pages' Stop the server answers ($stopped)" test "$stopped" = 200
expect "and says to start OpenDMTQ.exe to run it again" grep -q "start OpenDMTQ.exe" /tmp/stopped.html
for _ in $(seq 1 60); do
  [ "$(code "http://127.0.0.1:$PORT/opendmtq/health.php")" = 000 ] && break
  sleep 1
done
expect "and the server stops" is 000 "http://127.0.0.1:$PORT/opendmtq/health.php"
# Its last words come once every part has stopped: within seconds, not one wait for each program.
for _ in $(seq 1 30); do
  grep -q "Stopped from the admin pages" /tmp/run.log && break
  sleep 1
done
expect "its window says it was stopped from the admin pages" grep -q "Stopped from the admin pages" /tmp/run.log
# The bundle's programs still running, from /proc (the image has no ps): each pattern in brackets, so that the grep
# does not find itself.
left() {
  for f in /proc/[0-9]*/cmdline; do tr '\0' ' ' < "$f" 2>/dev/null; echo; done |
    grep -i -E '[o]pendmtq\.exe|[h]ttpd\.exe|[p]hp\.exe|[p]ython\.exe|[p]ythonw\.exe|[r]otatelogs\.exe' || true
}
for _ in $(seq 1 15); do
  [ -z "$(left)" ] && break
  sleep 1
done
left
expect "and nothing of it is left running" test -z "$(left)"
# DEP-400: what was played last is in the file, not in a log beside it.
expect "the database is in one file ($(cd data/state && echo dmtq.db3*))" sh -c 'cd data/state && ! ls dmtq.db3-* 2>/dev/null'

# A command of the program's, its output through a pipe (as above) and its lines as one.
says() { timeout 600 wine OpenDMTQ.exe "$@" 2>&1 < /dev/null | tr -d '\r' | tr '\n' ' ' | tr -s ' ' || true; }
# CLI-350: the number of a server that was ended, which another program run by this install's own Python has by now: no command takes it for
# the server. (The program ends by itself.)
(timeout 120 wine runtime/python/python.exe -c "import time; time.sleep(60)" 2>&1 | cat > /dev/null &)
other=
for _ in $(seq 1 30); do
  other=$(wine tasklist /NH /FO CSV 2>/dev/null | tr -d '\r' | sed -n 's/^"python.exe","\([0-9]*\)".*/\1/p' | tail -n 1)
  [ -n "$other" ] && break
  sleep 1
done
mkdir -p .host/run && printf %s "$other" > .host/run/host.pid
said=$(says stop)
echo "    $other: $said"
expect "CLI-350 stop: an earlier run's number, another program's of the install's Python by now, is no running server" grep -q 'ok not running' <<<"$said"
still() { [ -n "$other" ] && wine tasklist /NH /FO CSV 2>/dev/null | grep -q "\"$other\""; }
expect "CLI-350 and that program goes on" still
rm -f .host/run/host.pid

# DEP-402: another program on the server's port (of Windows' own, which is what its table of them has; on IPv4 and IPv6 at once, as many
# listen): the window says which, what to do, and ends.
(timeout 900 wine runtime/python/python.exe -m http.server "$PORT" 2>&1 | cat > /dev/null &)
for _ in $(seq 1 60); do
  is 200 "http://127.0.0.1:$PORT/" && break
  sleep 1
done
said=$(says run)
echo "    $said"
expect "DEP-402 the port taken: the window says so, and how to move" \
  grep -Eq "port $PORT is taken on this computer by python\\.exe \\(process [0-9]+\\)\\. Stop that, or move the server: OpenDMTQ\\.exe port [0-9]+\\. Start OpenDMTQ\\.exe then" <<<"$said"
expect "DEP-402 and no number of it stays" test ! -e .host/run/host.pid
# (Until it is gone: what follows needs the port.)
for _ in $(seq 1 30); do
  wine taskkill /F /IM python.exe 2>&1 | tr -d '\r' | sed 's/^/    /' || true
  is 000 "http://127.0.0.1:$PORT/" && break
  sleep 1
done

# DEP-404: the database's file gone bad: from what the window says to the data back, by the command it names alone.
cp data/state/dmtq.db3 /tmp/whole.db3
says backup > /dev/null
for kind in start half text folder; do
  rm -rf data/state/dmtq.db3*
  cp /tmp/whole.db3 data/state/dmtq.db3
  python3 /repo/tools/tests/spoil.py data/state/dmtq.db3 "$kind"
  said=$(says run)
  echo "    $said"
  command=$(echo "$said" | grep -o 'OpenDMTQ.exe restore opendmtq-server-backup-[^ ]*\.tar\.gz' | head -n 1 || true)
  expect "DEP-404 $kind: the window says that the database is damaged, and names the backup" \
    grep -Eq 'the server does not start: the database is damaged \(.+\)\. The newest backup puts the data back: OpenDMTQ\.exe restore ' <<<"$said"
  # shellcheck disable=SC2086  # The command as it stands there: its words.
  said=$(says ${command#OpenDMTQ.exe })
  echo "    $said"
  expect "DEP-404 $kind: which puts it back" grep -q 'ok restored' <<<"$said"
  expect "DEP-404 $kind: the damaged one is beside it" sh -c 'ls -d data/state/dmtq.db3.damaged-* >/dev/null && cmp -n 16 data/state/dmtq.db3 /tmp/whole.db3'
done
rm -rf data/state/dmtq.db3*
cp /tmp/whole.db3 data/state/dmtq.db3

# CLI-265 on the Windows zip: the database's file gone while the window was closed. OpenDMTQ.exe repair names the newest
# backup and the restore in the install's words, and ends with its own status; the start below notes the lost
# database for the admin pages and says it in its window (before, it started on a new, empty database without a word).
rm -f data/state/dmtq.db3 data/state/dmtq.db3-wal data/state/dmtq.db3-shm
# (Through a pipe, as above: Python under Wine cannot start with its output going straight to a file.)
repaired=0
timeout 600 wine OpenDMTQ.exe repair 2>&1 | cat > /tmp/repair-lost.log || repaired=${PIPESTATUS[0]}
tr -d '\r' < /tmp/repair-lost.log | tail -n 8
expect "CLI-265 OpenDMTQ.exe repair with the database gone ends with its own status ($repaired)" test "$repaired" = 3
expect "CLI-265 and names the newest backup and its restore" \
  sh -c "tr -d '\r' < /tmp/repair-lost.log | grep -q \"^  error the database is missing; the newest backup, .*, holds the server's data: OpenDMTQ.exe restore .* puts it back\""
# Started again as the owner did (a double-click on OpenDMTQ.exe), with the .env the first run used, Windows line ends
# and all: the same ID and password open both doors (the owner's report: they did not).
# As long as the first run's window may live: the steps after it take their time on a busy machine, where Wine starts each
# program slowly, and a window ended by this wait would read as a server that did not start again.
(timeout 1500 wine OpenDMTQ.exe 2>&1 | cat > /tmp/again.log &)
for _ in $(seq 1 150); do
  case "$(code "http://127.0.0.1:$PORT/opendmtq/health.php")" in 200 | 503) break ;; esac
  sleep 2
done
for _ in $(seq 1 30); do
  is 200 "http://127.0.0.1:$PORT/opendmtq/admin/login" && break
  sleep 1
done
owner_signs_in "$PORT" winetest "stopped from the admin pages and started again"
expect "CLI-265 the start notes the lost database for the admin pages" test -s data/state/database-lost.json
expect "CLI-265 and says it in its window" grep -q "was gone: the server starts with a new, empty one" /tmp/again.log

# The Server page: Restart (every part again, the window stays), then Uninstall: the window's program stops every part,
# and a script of its own outside the folder deletes it once the window has closed (ADM-114).
rm -f "$jar"
web -o /dev/null "$A/login"
web -o /dev/null -d "name=admin&password=winetest" "$A/login"
page=$(web "$A/server")
offers() { grep -q 'action="/opendmtq/admin/server/restart"' <<<"$page" && grep -q 'action="/opendmtq/admin/server/uninstall"' <<<"$page"; }
expect "the Server page offers Restart and Uninstall here" offers
before=$(web "$A/setup/ping")
checked=$(stat -c %y .host/run/httpd.checked 2>/dev/null || echo none)
asked_at=$(date +%s)
web -o /dev/null --data-urlencode "csrf=$(token <<<"$page")" "$A/server/restart"
# A restart starts every program of the server again, which takes Wine half a minute on an idle machine and minutes on a
# busy one: five minutes, so that only a restart that does not come fails.
restarted=no
for _ in $(seq 1 300); do
  now=$(curl -s -m 3 "$A/setup/ping" || true)
  if [ -n "$now" ] && [ "$now" != "$before" ]; then restarted=yes; break; fi
  sleep 1
done
expect "Restart on the Server page starts every part again in the same window ($(( $(date +%s) - asked_at )) s)" \
  test "$restarted" = yes
# The settings as they were: Apache's configuration as its last check passed it, not checked again (each check is a
# start of Apache's of its own, half a minute here on a busy machine).
expect "with the settings as they were, Apache's configuration is not checked again" \
  test "$(stat -c %y .host/run/httpd.checked 2>/dev/null || echo none)" = "$checked"
if [ "$restarted" != yes ]; then
  tail -n 25 /tmp/again.log | tr -d '\r'
  tail -n 15 data/state/logs/programs.log 2>/dev/null | tr -d '\r' || true
fi
rm -f "$jar"
for _ in $(seq 1 30); do
  is 200 "$A/login" && break
  sleep 1
done
web -o /dev/null "$A/login"
web -o /dev/null -d "name=admin&password=winetest" "$A/login"
# job_state <redirect> [page]: how a job a page started ended: followed while it runs, or what the page (the Server page
# unless named) then says.
job_state() {
  local job state said page=${2:-$A/server}
  job=$(sed -n 's/.*[?&]job=\([0-9a-f]*\).*/\1/p' <<<"$1")
  if [ -n "$job" ]; then
    state=running
    for _ in $(seq 1 600); do
      state=$(web "$A/jobs/$job" | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo gone)
      [ "$state" = running ] || break
      sleep 1
    done
    [ "$state" = "done" ] || web "$A/jobs/$job" | python3 -c 'import json, sys; print("\n".join(json.load(sys.stdin)["log"][-20:]))' || true
    echo "$state"
    return
  fi
  said=$(web "$page")
  if grep -q 'class="flash bad"' <<<"$said"; then
    grep -o '<p class="flash bad"[^>]*>[^<]*' <<<"$said" | sed 's/<[^>]*>//' >&2
    echo failed
  else
    echo "done"
  fi
}
# Check and repair, and the data, from the Server page, and the same from the command line (OpenDMTQ.exe repair and
# delete-data, through a pipe as above).
went=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/server" | token)" "$A/server/repair")
state=$(job_state "$went")
expect "Check and repair on the Server page ends ($state)" test "$state" = "done"
echo old > data/backups/opendmtq-20200101-000000-manual.tar.gz
went=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/server" | token)" -d part=backups -d part=logs \
  -d backup=yes -d confirm=delete "$A/server/data")
state=$(job_state "$went")
expect "deleting the backups and the logs on the Server page ends ($state)" test "$state" = "done"
expect "the old backup is gone, the one made first stays" sh -c "test ! -e data/backups/opendmtq-20200101-000000-manual.tar.gz && ls data/backups | grep -q before-delete"
timeout 300 wine OpenDMTQ.exe delete-data recordings --yes 2>&1 | cat > /tmp/delete.log || true
expect "OpenDMTQ.exe delete-data recordings --yes deletes them" grep -q "deleted: recordings" /tmp/delete.log
tail -n 4 /tmp/delete.log
before=$(web "$A/setup/ping")
asked_at=$(date +%s)
timeout 600 wine OpenDMTQ.exe repair 2>&1 | cat > /tmp/repair.log || true
tail -n 8 /tmp/repair.log
# Its last words say the server started again, or (past its own wait, on a busy machine) that it is still starting: both
# are right, and the next check is whether it answers.
expect "OpenDMTQ.exe repair checks everything and the window starts the server again with it" \
  grep -qE "the server started again with it|the server is still starting again" /tmp/repair.log
restarted=no
for _ in $(seq 1 300); do
  now=$(curl -s -m 3 "$A/setup/ping" || true)
  if [ -n "$now" ] && [ "$now" != "$before" ]; then restarted=yes; break; fi
  sleep 1
done
expect "and it answers again ($(( $(date +%s) - asked_at )) s from the repair's start)" test "$restarted" = yes
# When it does not: what the window and its programs said meanwhile, for the run's log.
if [ "$restarted" != yes ]; then
  tail -n 25 /tmp/again.log | tr -d '\r'
  tail -n 15 data/state/logs/programs.log 2>/dev/null | tr -d '\r' || true
fi
rm -f "$jar"
for _ in $(seq 1 30); do
  is 200 "$A/login" && break
  sleep 1
done
web -o /dev/null "$A/login"
web -o /dev/null -d "name=admin&password=winetest" "$A/login"
# A backup made on the Backups page, then restored from it as the owner does: the restore checks the backup's database with
# the migrations' runner in the bundle's PHP (WIN-490: the admin pages found no PHP here before, and every restore failed,
# with no other way on Windows to put the data back).
went=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/backups" | token)" -d action=create "$A/backups")
state=$(job_state "$went" "$A/backups")
expect "Back up now on the Backups page ends ($state)" test "$state" = "done"
made=$(find data/backups -maxdepth 1 -name '*-admin.tar.gz' -printf '%T@ %f\n' 2>/dev/null | sort -rn | head -n 1 | cut -d' ' -f2)
expect "and the backup is there (${made:-none})" test -n "$made"
went=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/backups" | token)" -d action=restore "$A/backups/$made")
state=$(job_state "$went" "$A/backups")
expect "WIN-490 restoring it on the Backups page ends ($state)" test "$state" = "done"
for _ in $(seq 1 60); do
  is 200 "http://127.0.0.1:$PORT/opendmtq/health.php" && break
  sleep 2
done
expect "WIN-490 and the server answers on the data put back" is 200 "http://127.0.0.1:$PORT/opendmtq/health.php"
# The server's data moved to MariaDB on the Server page, as the owner moves it (its sheet's fields: the kind, the address,
# the database's name, the account and its password): the target prepared by the migrations' runner in the bundle's PHP
# (WIN-490: before, the move stopped there, "PHP's command line ... is not on this PC"), every table copied and compared,
# .env written, and every part started again on it in the same window.
before=$(web "$A/setup/ping")
asked_at=$(date +%s)
went=$(web -o /dev/null -w '%{redirect_url}' --data-urlencode "csrf=$(web "$A/server" | token)" -d kind=mysql -d by=fields \
  --data-urlencode "host=$DB_HOST" -d port=3306 -d name=opendmtq -d user=opendmtq -d password=winetest-db -d tls=prefer \
  "$A/server/settings/db/move")
job=$(sed -n 's/.*[?&]job=\([0-9a-f]*\).*/\1/p' <<<"$went")
state=running
for _ in $(seq 1 600); do
  state=$(web "$A/jobs/$job" | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo gone)
  [ "$state" = running ] || break
  sleep 1
done
# Done, or already gone with the restart it asks for 3 s after its end (the job's row is the old database's): the
# checks below say which database the server came back on.
[ "$state" = "done" ] || [ "$state" = gone ] || web "$A/jobs/$job" | python3 -c 'import json, sys; print("\n".join(json.load(sys.stdin)["log"][-20:]))' || true
expect "WIN-490 moving the data to MariaDB on the Server page ends (${state:-none})" sh -c "test -n '$job' && { test '$state' = done || test '$state' = gone; }"
restarted=no
for _ in $(seq 1 300); do
  now=$(curl -s -m 3 "$A/setup/ping" || true)
  if [ -n "$now" ] && [ "$now" != "$before" ]; then restarted=yes; break; fi
  sleep 1
done
expect "WIN-490 and the window starts every part again on it ($(( $(date +%s) - asked_at )) s)" test "$restarted" = yes
for _ in $(seq 1 60); do
  is 200 "http://127.0.0.1:$PORT/opendmtq/health.php" && break
  sleep 2
done
expect "WIN-490 the server answers on MariaDB" is 200 "http://127.0.0.1:$PORT/opendmtq/health.php"
timeout 300 wine OpenDMTQ.exe db 2>&1 | tr -d '\r' > /tmp/db.log || true
expect "WIN-490 OpenDMTQ.exe db names MariaDB, connected" sh -c "grep -q 'mariadb://opendmtq@$DB_HOST' /tmp/db.log && grep -q Connected /tmp/db.log"
grep -q Connected /tmp/db.log || tail -n 12 /tmp/db.log
owner_signs_in "$PORT" winetest "on MariaDB"
rm -f "$jar"
web -o /dev/null "$A/login"
web -o /dev/null -d "name=admin&password=winetest" "$A/login"
# The folder the uninstall is to take away, there just before it is asked for, with the program, the server's data and its
# settings in it, as the test made it: a folder that is gone afterwards proves the uninstall only if it was there (the
# check once looked at a path that never existed, and passed).
there() { test -f "$D/OpenDMTQ.exe" && test -d "$D/data/state" && test -f "$D/.env"; }
expect "the bundle's folder is there before its uninstall is asked for ($D)" there
asked=$(web -o /tmp/uninstall.html -w '%{http_code}' --data-urlencode "csrf=$(web "$A/server" | token)" -d confirm=uninstall \
  "$A/server/uninstall")
expect "Uninstall on the Server page is asked for ($asked)" test "$asked" = 200
# The folder goes once the window has closed: its script tries again every two seconds.
for _ in $(seq 1 180); do
  [ -e "$D" ] || break
  sleep 1
done
expect "and the bundle's folder is gone once its window has closed" test ! -e "$D"
[ -e "$D" ] && { ls -A "$D"; tail -n 8 /tmp/again.log; }
cd /tmp
wineserver -k 2>/dev/null || true

echo "$([ $failures = 0 ] && echo PASS || echo FAIL) the Windows bundle under Wine: $failures failure(s)"
exit $((failures > 0))

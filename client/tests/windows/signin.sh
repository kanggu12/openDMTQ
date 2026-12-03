#!/bin/bash
# The sign-in with a server's sign-in service in the PC's browser, as the built PC client does it under Wine, against a
# stand-in site (signin_site.py) on the same loopback: no network, no account, no game.
#   1. OpenDMTQ-cmd.exe --sign-in-with: Windows' own call opens the browser (Wine hands the address to a script here that
#      goes where a browser would); signed in, the browser's page says so, --status has the account
#   2. while it waits, one port more listens, on 127.0.0.1 alone, and no other program can listen on it
#   3. refused, stopped with Ctrl+C, and the program killed: each with its exit and its words, nothing listening after it
#   4. the launcher's window: the service's button pressed on the Online page, the wait, signed in; the window closed while
#      the browser has a sign-in, nothing listening after it
#   5. no address of a sign-in and no code in the launcher's log or its settings
# Each screen of the window is in OUT_DIR, and the logs.
#
#   client/tests/windows/signin.sh BUILD_DIR OUT_DIR
#
# BUILD_DIR is client/packaging/windows/build.sh's OUT_DIR (its dist/OpenDMTQ; the player is not needed). NAME_PREFIX keeps
# this run's containers apart from another's.
set -u
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
BUILD=$(realpath -m "${1:?usage: signin.sh BUILD_DIR OUT_DIR}")
OUT=$(realpath -m "${2:?usage: signin.sh BUILD_DIR OUT_DIR}")
NAME=${NAME_PREFIX:-odq}-signin
[ -f "$BUILD/dist/OpenDMTQ/OpenDMTQ-cmd.exe" ] || { echo "no $BUILD/dist/OpenDMTQ/OpenDMTQ-cmd.exe: run build.sh first" >&2; exit 1; }
rm -rf "$OUT" && mkdir -p "$OUT"
# The test machine, as e2e.sh makes it: the player's Wine image with xdotool and screenshots.
docker image inspect opendmtq-arm32-wine >/dev/null 2>&1 \
  || docker build -q -t opendmtq-arm32-wine -f "$ROOT/arm32/wine.Dockerfile" "$ROOT/arm32" >/dev/null
docker image inspect opendmtq-client-e2e:local >/dev/null 2>&1 \
  || docker build -q -t opendmtq-client-e2e:local "$ROOT/client/tests/windows" >/dev/null
docker image inspect opendmtq-client-ui:local >/dev/null 2>&1 \
  || docker build -q -t opendmtq-client-ui:local "$ROOT/client/tests/ui" >/dev/null

cleanup() { docker rm -f "$NAME-pc" "$NAME-site" >/dev/null 2>&1; }
trap cleanup EXIT
cleanup
# The site first: the PC shares its network, so that 127.0.0.1 is one for both, with no way out.
docker run -d --name "$NAME-site" --network none -e PYTHONDONTWRITEBYTECODE=1 -v "$ROOT:/src:ro" -v "$OUT:/out" \
  --entrypoint python opendmtq-client-ui:local /src/client/tests/windows/signin_site.py /out >/dev/null
for _ in $(seq 100); do [ -s "$OUT/site.url" ] && break; sleep 0.1; done
[ -s "$OUT/site.url" ] || { echo "FAIL: no stand-in site" >&2; docker logs "$NAME-site" >&2; exit 1; }

docker run --rm -i --name "$NAME-pc" --network "container:$NAME-site" -e WINEDEBUG=-all -e WINEDLLOVERRIDES=mscoree,mshtml= \
  -v "$ROOT/client/tests/windows:/t:ro" -v "$BUILD/dist/OpenDMTQ:/p:ro" -v "$OUT:/out" --entrypoint bash opendmtq-client-e2e:local /t/signin_pc.sh
code=$?
# What the container wrote, for whoever runs this script.
docker run --rm --network none -v "$OUT:/out" --entrypoint chown opendmtq-client-ui:local -R "$(id -u):$(id -g)" /out
exit "$code"

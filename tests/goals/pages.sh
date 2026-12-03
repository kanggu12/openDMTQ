#!/usr/bin/env bash
# The Game page, the Songs page's locks and a player's page in a browser: every moment of a server (nothing of it yet, a bit of
# everything, a full one, one with songs and quests that are gone) and every sheet, at a laptop's width, a phone's and a laptop's
# window at twice the size, in Korean and in English, and what an owner does there with real presses, counted. The server is made up
# for it (tests/goals/made.py with the moments of stand.py); tests/goals/pages.js walks the pages, measures them with the pages' own
# measurers and takes a picture where something is not right.
#
# Usage: tests/goals/pages.sh [scene ...]   (none: every scene. SHOTS=folder keeps the pictures; LANGS=ko,en; VIEWS=1280,360,640;
#                                           LOUD=1 lists what passes too; NAME_PREFIX, TAG, SUBNET (default: Docker's choice);
#                                           KEEP=1 leaves the service up; NO_BUILD=1 uses the image opendmtq-tools:$TAG as it is;
#                                           BROWSER_IMAGE as tests/ui/run.sh's)
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq-goals}
TAG=${TAG:-goals}
NET=$NAME_PREFIX-net
ADMIN=$NAME_PREFIX-admin
TOOLS=opendmtq-tools:$TAG
BROWSER_IMAGE=${BROWSER_IMAGE:-zenika/alpine-chrome:with-puppeteer}
WORK=$(mktemp -d)
SHOTS=${SHOTS:-$WORK/shots}

cleanup() {
  docker rm -f -v "$ADMIN" "$NAME_PREFIX-browser" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  # The browser's pictures are its own user's: removed from inside an image.
  docker run --rm -u 0 -v "$WORK:/w" --entrypoint sh "$TOOLS" -c 'rm -rf /w/* /w/.[!.]*' >/dev/null 2>&1 || true
  rmdir "$WORK" 2>/dev/null || true
}
if [ -z "${KEEP:-}" ]; then
  trap cleanup EXIT
fi

if [ -z "${NO_BUILD:-}" ]; then
  # From the repository's root: the image takes the server's migrations' runner and schema too (tools/Dockerfile).
  docker build -q -t "$TOOLS" -f "$ROOT/tools/Dockerfile" "$ROOT" >/dev/null
fi
docker rm -f -v "$ADMIN" "$NAME_PREFIX-browser" >/dev/null 2>&1 || true
. "$ROOT/tests/net.sh"
docker network inspect "$NET" >/dev/null 2>&1 || make_net "$NET" "${SUBNET:-}"
mkdir -p "$SHOTS"
chmod a+rwx "$SHOTS"

# The admin service on its made-up server, which is a temporary one inside. It has a version, as a release's does: the bar has it.
docker run -d --name "$ADMIN" --network "$NET" --cpus 2 --memory 1g -e PYTHONDONTWRITEBYTECODE=1 -e TZ=Asia/Seoul \
  -e OPENDMTQ_NO_FIREWALL=1 -e OPENDMTQ_VERSION=0.14.0 -v "$ROOT/tests:/repo/tests:ro" -v "$ROOT/tools:/repo/tools:ro" -v "$ROOT/server:/repo/server:ro" \
  --entrypoint python3 "$TOOLS" /repo/tests/goals/made.py 8000 >/dev/null
up=
for _ in $(seq 1 60); do
  if docker exec "$ADMIN" python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/opendmtq/admin/login', timeout=3)" >/dev/null 2>&1; then
    up=1
    break
  fi
  sleep 1
done
if [ -z "$up" ]; then
  echo "FAIL $ADMIN did not come up" >&2
  docker logs --tail 30 "$ADMIN" >&2
  exit 1
fi

status=0
docker run --rm --name "$NAME_PREFIX-browser" --network "$NET" --cpus 3 --memory 2g -e ADMIN="http://$ADMIN:8000" \
  -e UI=/tests/ui -e OUT=/out -e LANGS="${LANGS:-ko,en}" -e VIEWS="${VIEWS:-1280,360,640}" -e LOUD="${LOUD:-}" \
  -e NODE_PATH=/usr/src/app/node_modules -v "$ROOT/tests:/tests:ro" -v "$SHOTS:/out" \
  --entrypoint node "$BROWSER_IMAGE" /tests/goals/pages.js "$@" || status=$?
if [ "$status" -ne 0 ]; then
  echo "--- the admin service's last lines"
  # What it answered well says nothing here.
  docker logs "$ADMIN" 2>&1 | grep -v '" [23][0-9][0-9] ' | tail -20 | cut -c1-240 || true
fi
exit "$status"

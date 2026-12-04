#!/usr/bin/env bash
# The sign-in services' pages in a browser: the admin pages' Sign-in page (its tiles, its details, every step of adding a
# service and of changing one), the sign-in pages of the admin pages and of the site, the page between a service and this
# server, and the Accounts page's links, at a laptop's width and a phone's, in Korean and in English. The services are made
# up, for the looks alone: the admin service with those of a moment (tests/signin/stand.py), and the site on the server's own
# image with tests/signin/stand.php's. tests/signin/look.js walks them with real presses, measures them with the pages' own
# measurers and takes a picture of every state.
#
# Usage: tests/signin/pages.sh [scene ...]   (none: every scene. SHOTS=folder keeps the pictures; LANGS=ko,en; VIEWS=1280,360; SCALE=2;
#                                           HEIGHT=860;
#                                           NAME_PREFIX, TAG, VERSION, SUBNET (default: Docker's choice); KEEP=1 leaves the two services
#                                           up; NO_BUILD=1 uses the images opendmtq-server:$TAG and opendmtq-tools:$TAG as they
#                                           are; BROWSER_IMAGE as tests/ui/run.sh's)
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
HERE=$ROOT/tests/signin
NAME_PREFIX=${NAME_PREFIX:-odq-signin}
TAG=${TAG:-signin}
NET=$NAME_PREFIX-net
ADMIN=$NAME_PREFIX-admin
SITE=$NAME_PREFIX-site
TOOLS=opendmtq-tools:$TAG
SERVER=opendmtq-server:$TAG
BROWSER_IMAGE=${BROWSER_IMAGE:-zenika/alpine-chrome:with-puppeteer}
WORK=$(mktemp -d)
SHOTS=${SHOTS:-$WORK/shots}
# The version the pages say: the repository's own (its chart has it), or VERSION's.
VERSION=${VERSION:-$(sed -n 's/^version: *"\{0,1\}\([0-9.]*\).*/\1/p' "$ROOT/deploy/helm/opendmtq/Chart.yaml")}

cleanup() {
  docker rm -f -v "$ADMIN" "$SITE" "$NAME_PREFIX-browser" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  # What the containers wrote is their users': removed from inside an image.
  docker run --rm -u 0 -v "$WORK:/w" --entrypoint sh "$TOOLS" -c 'rm -rf /w/* /w/.[!.]*' >/dev/null 2>&1 || true
  rmdir "$WORK" 2>/dev/null || true
}
if [ -z "${KEEP:-}" ]; then
  trap cleanup EXIT
fi

if [ -z "${NO_BUILD:-}" ]; then
  docker build -q -t "$SERVER" "$ROOT/server" >/dev/null
  # From the repository's root: the image takes the server's migrations' runner and schema too (tools/Dockerfile).
  docker build -q -t "$TOOLS" -f "$ROOT/tools/Dockerfile" "$ROOT" >/dev/null
fi
docker rm -f -v "$ADMIN" "$SITE" "$NAME_PREFIX-browser" >/dev/null 2>&1 || true
# The network, unless a kept run left it. Both services have an address of their own in it, and know each other's.
. "$ROOT/tests/net.sh"
docker network inspect "$NET" >/dev/null 2>&1 || make_net "$NET" "${SUBNET:-}"
BASE=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' "$NET" | cut -d/ -f1 | cut -d. -f1-3)
ADMIN_IP=$BASE.10
SITE_IP=$BASE.11
mkdir -p "$SHOTS" "$WORK/state" "$WORK/content"
chmod a+rwx "$SHOTS" "$WORK/state" "$WORK/content"

# The admin service with the made-up services; its install is a temporary one inside. It has a version, as a release's
# does: the bar has it by the name, beside every page's entry.
docker run -d --name "$ADMIN" --network "$NET" --ip "$ADMIN_IP" --cpus 2 --memory 1g -e PYTHONDONTWRITEBYTECODE=1 \
  -e OPENDMTQ_NO_FIREWALL=1 -e OPENDMTQ_VERSION="$VERSION" -v "$ROOT/tests:/repo/tests:ro" -v "$ROOT/tools:/repo/tools:ro" -v "$ROOT/server:/repo/server:ro" \
  --entrypoint python3 "$TOOLS" /repo/tests/signin/stand.py 8000 >/dev/null

# The site, as it starts: this tree's pages, with stand.php beside them to keep a moment's services.
cp -r "$ROOT/server/portal" "$WORK/portal"
cp "$HERE/stand.php" "$WORK/portal/stand.php"
chmod -R a+rX "$WORK/portal" "$WORK"
docker run -d --name "$SITE" --network "$NET" --ip "$SITE_IP" --cpus 2 --memory 1g -u 33:33 --read-only \
  --tmpfs /var/opendmtq:mode=1777 --tmpfs /tmp:mode=1777 -e PUBLIC_HOST=play.example.com:8791 -e ADMIN_PASSWORD=owner-pass-1 \
  -e ADMIN_URL="http://$ADMIN_IP:8000" -e TZ=Asia/Seoul -v "$WORK/portal:/opt/opendmtq/portal:ro" -v "$WORK/state:/data" \
  -v "$WORK/content:/srv/content:ro" "$SERVER" >/dev/null

# Until both answer, or give up with the last lines of the one that does not.
for where in "$ADMIN http://$ADMIN_IP:8000/opendmtq/admin/login" "$SITE http://$SITE_IP:8080/opendmtq/login.php"; do
  name=${where%% *}
  url=${where#* }
  up=
  for _ in $(seq 1 90); do
    if docker run --rm --network "$NET" --entrypoint python3 "$TOOLS" -c "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=3)" "$url" >/dev/null 2>&1; then
      up=1
      break
    fi
    sleep 1
  done
  if [ -z "$up" ]; then
    echo "FAIL $name did not come up" >&2
    docker logs --tail 30 "$name" >&2
    exit 1
  fi
done

status=0
docker run --rm --name "$NAME_PREFIX-browser" --network "$NET" --cpus 3 --memory 2g -e ADMIN="http://$ADMIN_IP:8000" \
  -e SITE="http://$SITE_IP:8080" -e UI=/tests/ui -e OUT=/out -e LANGS="${LANGS:-ko,en}" -e VIEWS="${VIEWS:-1280,360}" -e SCALE="${SCALE:-1}" -e HEIGHT="${HEIGHT:-860}" \
  -e NODE_PATH=/usr/src/app/node_modules -v "$ROOT/tests:/tests:ro" -v "$SHOTS:/out" \
  --entrypoint node "$BROWSER_IMAGE" /tests/signin/look.js "$@" || status=$?
if [ "$status" -ne 0 ]; then
  echo "--- the admin service's last lines"
  # What it answered well says nothing here.
  docker logs "$ADMIN" 2>&1 | grep -v '" [23][0-9][0-9] ' | tail -20 | cut -c1-240 || true
fi
exit "$status"

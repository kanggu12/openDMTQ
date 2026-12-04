#!/usr/bin/env bash
# The site's pages on each database (PAGE-304): the server image started on SQLite and on each network database given,
# the same made-up rows written into each (tests/site/seed.php), and every page a signed-in player reads fetched from each
# and compared with SQLite's, byte for byte once the parts that change with every look are taken out (the home page's
# wall of jackets is shuffled at each look).
#
# Usage: tests/site/pages.sh [--url URL --dialect NAME]...   (servers the containers reach on NETWORK)
#   NETWORK (default: the data tests' network, <NAME_PREFIX>-data-net), NAME_PREFIX (default odq), TAG (default local),
#   PORT (default 18821), NO_BUILD=1 for the image already built
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq}
TAG=${TAG:-local}
PORT=${PORT:-18821}
NETWORK=${NETWORK:-$NAME_PREFIX-data-net}
IMAGE=opendmtq-server:$TAG
NAME=$NAME_PREFIX-pages
DATA=$(mktemp -d)
failed=0
urls=()
dialects=()
while [ $# -gt 0 ]; do
  case "$1" in
    --url) urls+=("$2"); dialects+=(""); shift 2 ;;
    --dialect) dialects[${#urls[@]} - 1]=$2; shift 2 ;;
    *) echo "pages.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done

cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run --rm -u 0 -v "$DATA:/d" --entrypoint sh "$IMAGE" -c 'rm -rf /d/* /d/.[!.]*' >/dev/null 2>&1 || true
  rmdir "$DATA" 2>/dev/null || true
}
trap cleanup EXIT

[ -n "${NO_BUILD:-}" ] || docker build -q -t "$IMAGE" "$ROOT/server" >/dev/null
# The two PDO drivers the network databases need, added in a layer while the image has none.
if ! docker run --rm --entrypoint php "$IMAGE" -m | grep -q '^pdo_pgsql$'; then
  docker build -q -t "$IMAGE-drivers" - >/dev/null <<DOCKERFILE
FROM $IMAGE
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libpq-dev libpq5 \\
    && docker-php-ext-install pdo_mysql pdo_pgsql && apt-get purge -y --auto-remove libpq-dev \\
    && apt-get install -y --no-install-recommends libpq5 && rm -rf /var/lib/apt/lists/*
USER www-data
DOCKERFILE
  IMAGE=$IMAGE-drivers
fi
mkdir -p "$DATA/content" "$DATA/apk" "$DATA/custom"
chmod -R a+rwX "$DATA"
docker run --rm -u 33:33 -v "$DATA/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php "$IMAGE" /ui/make_content.php /content >/dev/null

# The pages a signed-in player reads, each by its address (the home page, the rankings' tabs, the songs, a song's
# boards, players' pages, MY PAGE's tabs and its JSON twin, the live page's look, the PC client's records), with the owner's
# locks, quests and mails of tests/ui/goals.php in place.
PAGES=(/opendmtq/ /opendmtq/ranking.php "/opendmtq/ranking.php?sort=month" "/opendmtq/ranking.php?sort=s_count" /opendmtq/songs.php
  "/opendmtq/song.php?id=12" "/opendmtq/song.php?id=12&chart=103" "/opendmtq/player.php?id=1" "/opendmtq/player.php?id=4"
  "/opendmtq/player.php?id=9" /opendmtq/me.php "/opendmtq/me.php?tab=plays" "/opendmtq/me.php?tab=records" "/opendmtq/me.php?tab=account"
  "/opendmtq/me.php?json" "/opendmtq/song.php?id=1&chart=3" "/opendmtq/me.php?tab=quests" "/opendmtq/me.php?tab=mail" "/opendmtq/me.php?tab=mail&id=5" "/opendmtq/me.php?tab=mail&id=10"
  "/opendmtq/me.php?json&tab=quests" "/opendmtq/me.php?json&tab=mail" "/opendmtq/me.php?json&tab=locks" "/opendmtq/mail-picture.php?id=3"
  "/opendmtq/live.php?list=1" "/opendmtq/client.php?records" /opendmtq/download.php)

# One database's pages into $DATA/<name>: the server started on it, the rows written, Ann signed in, every page fetched.
pages_of() {
  local name=$1 url=$2 out=$DATA/$1 env=()
  mkdir -p "$out" "$DATA/state-$name"
  chmod a+rwX "$out" "$DATA/state-$name"
  # A network database by its URL; SQLite: the server's own file (OPENDMTQ_DB, the image's).
  [ -z "$url" ] || env=(-e "DATABASE_URL=$url")
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run -d --name "$NAME" --network "$NETWORK" -u 33:33 --read-only --tmpfs /var/opendmtq:mode=1777 --tmpfs /tmp:mode=1777 \
    -e PUBLIC_HOST="127.0.0.1:$PORT" -e TZ=Asia/Seoul "${env[@]}" -v "$DATA/content:/srv/content:ro" -v "$DATA/state-$name:/data" \
    -v "$DATA/apk:/srv/apk:ro" -v "$DATA/custom:/srv/custom:ro" -v "$ROOT:/repo:ro" -p "127.0.0.1:$PORT:8080" "$IMAGE" >/dev/null
  for _ in $(seq 1 60); do
    curl -sf -m 3 -o /dev/null "http://127.0.0.1:$PORT/opendmtq/health" && break
    sleep 0.5
  done
  # The same rows, at the same moment for every database (OPENDMTQ_SITE_NOW), nobody uploading now (on air moves with the
  # clock); the server's own SQLite file on SQLite.
  docker exec -e "OPENDMTQ_SITE_NOW=$NOW" "$NAME" php /repo/tests/site/seed.php >/dev/null
  docker exec "$NAME" php -r 'require "/opt/opendmtq/portal/lib.php"; site_db()->run("UPDATE LiveSwitch SET stream_at = NULL");'
  docker exec -i -e "OPENDMTQ_SITE_NOW=$NOW" "$NAME" php -- some 1 < "$ROOT/tests/ui/goals.php" >/dev/null
  # Ann's cookie, as the sign-in page makes it, made at the same moment for every database (MY PAGE's JSON twin says when).
  local cookie
  cookie=$(docker exec -e "OPENDMTQ_SITE_NOW=$NOW" "$NAME" php -r 'require "/opt/opendmtq/portal/lib.php";
    dl_cookie("Ann", (int)getenv("OPENDMTQ_SITE_NOW")); echo $_COOKIE[DL_COOKIE];')
  local i=0
  for page in "${PAGES[@]}"; do
    curl -s -m 20 -H "Cookie: opendmtq_dl=$cookie" -H 'Accept: text/html' "http://127.0.0.1:$PORT$page" > "$out/$i.html"
    i=$((i + 1))
  done
  docker logs "$NAME" 2>&1 | grep -i 'PHP \(Warning\|Fatal\|Notice\)\|a statement of the site failed' > "$out/errors.txt" || true
}

NOW=$(date +%s)
pages_of sqlite ""
for i in "${!urls[@]}"; do
  name=${dialects[$i]:-server}$i
  pages_of "$name" "${urls[$i]}"
  j=0
  for page in "${PAGES[@]}"; do
    # The home page's jackets are a different few at every look: the wall's images compared as a count.
    if cmp -s <(sed -E 's#<img src="[^"]*" alt=""[^>]*loading="lazy"[^>]*>#<img>#g' "$DATA/sqlite/$j.html") \
              <(sed -E 's#<img src="[^"]*" alt=""[^>]*loading="lazy"[^>]*>#<img>#g' "$DATA/$name/$j.html"); then
      echo "PASS [$name] PAGE-304 $page as on SQLite"
    else
      echo "FAIL [$name] PAGE-304 $page as on SQLite:"
      diff <(sed -E 's#<img src="[^"]*" alt=""[^>]*loading="lazy"[^>]*>#<img>#g; s#><#>\n<#g' "$DATA/sqlite/$j.html") \
           <(sed -E 's#<img src="[^"]*" alt=""[^>]*loading="lazy"[^>]*>#<img>#g; s#><#>\n<#g' "$DATA/$name/$j.html") | head -8 | sed 's/^/    /' || true
      failed=1
    fi
    j=$((j + 1))
  done
  if [ -s "$DATA/$name/errors.txt" ]; then
    echo "FAIL [$name] PAGE-304 the server's log has no warning or failed statement:"; head -5 "$DATA/$name/errors.txt" | sed 's/^/    /'
    failed=1
  else
    echo "PASS [$name] PAGE-304 the server's log has no warning or failed statement"
  fi
done
# SQLite's own pages: each a whole page (or the JSON twin's object), with no warning in the log.
for j in "${!PAGES[@]}"; do
  # A mail's picture is whole by its name (a PNG's end).
  if grep -qa '</html>\|^{\|IEND' "$DATA/sqlite/$j.html"; then echo "PASS [sqlite] PAGE-304 ${PAGES[$j]} is whole"; else echo "FAIL [sqlite] PAGE-304 ${PAGES[$j]} is whole"; failed=1; fi
done
[ ! -s "$DATA/sqlite/errors.txt" ] && echo "PASS [sqlite] PAGE-304 the server's log has no warning" \
  || { echo "FAIL [sqlite] PAGE-304 the server's log:"; head -5 "$DATA/sqlite/errors.txt"; failed=1; }
exit "$failed"

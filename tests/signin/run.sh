#!/usr/bin/env bash
# Signing in through a sign-in service, against real ones in containers: Keycloak (OpenID Connect), OpenLDAP and Samba as an
# Active Directory domain controller, each with a certificate of a test authority, people, nested groups, and accounts that are
# switched off, locked or out of date. Beside them a server as Docker Compose starts one (the edge with HTTPS, the server, the
# admin pages, on stand-in game files). First an owner and their people in a real browser, from a server without a service to
# everyone signed in (tests/signin/walk.js); then its doors by their requests (tests/signin/check.py): every way in, every
# refusal, what changes at the service, and how long the owner and an account of the server's own wait while a service is
# stopped or takes connections and never answers. What no service can be made to do (a token signed wrong) is
# tools/tests/test_signin_providers.py's and test_sso.py's.
#
# Usage: tests/signin/run.sh [--up | --down]
#   --up            starts the services alone, writes what they are, and leaves them up
#   --down          removes what --up or KEEP=1 left
#   NAME_PREFIX     names the containers, the network and the images (default odq): <prefix>-signin-<name>
#   TAG             the server's and the tools' images' tag, and the services' images' (default local)
#   SIGNIN_SUBNET   the network's addresses (default: Docker's choice)
#   NO_BUILD=1      the server's and the tools' images are those already tagged opendmtq-server:$TAG and opendmtq-tools:$TAG
#   KEEP=1          leaves everything up after the run
#   BROWSER_IMAGE   as tests/ui/run.sh's
# Needs Docker.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME_PREFIX=${NAME_PREFIX:-odq}
TAG=${TAG:-local}
NET=$NAME_PREFIX-signin-net
KEYCLOAK=quay.io/keycloak/keycloak:26.8.2
# Everyone's password at every provider (the containers live as long as the run, on a network of their own), in the form
# Active Directory asks for.
PASSWORD=Made-up-1
# The authority and the certificates.
TLS=${TMPDIR:-/tmp}/$NAME_PREFIX-signin-tls
# The server beside them: its address, its owner's password, and what it keeps.
HOST=dmtq.example.test:8790
OWNER_PASSWORD=the-owners-own-pass
DATA=${TMPDIR:-/tmp}/$NAME_PREFIX-signin-data
BROWSER_IMAGE=${BROWSER_IMAGE:-zenika/alpine-chrome:with-puppeteer}
name_of() { echo "$NAME_PREFIX-signin-$1"; }

down() {
  for c in edge admin server check walk keycloak ldap samba; do docker rm -f -v "$(name_of "$c")" >/dev/null 2>&1 || true; done
  docker network rm "$NET" >/dev/null 2>&1 || true
  # What the containers wrote is their user's: removed from inside an image.
  [ ! -d "$DATA" ] || docker run --rm -u 0 -v "$DATA:/d" --entrypoint sh "opendmtq-server:$TAG" -c 'rm -rf /d/*' >/dev/null 2>&1 || true
  rm -rf "$DATA" "$TLS"
}

up() {
  docker build -q -t "$(name_of ldap):$TAG" "$ROOT/tests/signin/ldap" >/dev/null &
  local ldap_build=$!
  docker build -q -t "$(name_of samba):$TAG" "$ROOT/tests/signin/samba" >/dev/null
  wait "$ldap_build"
  mkdir -p "$TLS"
  docker run --rm --user "$(id -u):$(id -g)" -v "$TLS:/tls" -v "$ROOT/tests/signin/certs.sh:/certs.sh:ro" "$(name_of ldap):$TAG" \
    bash /certs.sh /tls
  # shellcheck source=tests/net.sh
  . "$ROOT/tests/net.sh"
  docker network inspect "$NET" >/dev/null 2>&1 || make_net "$NET" "${SIGNIN_SUBNET:-}"
  # Keycloak under the one name its certificate has, with the realm of tests/signin/keycloak/realm.json.
  docker run -d --name "$(name_of keycloak)" --network "$NET" --network-alias id.example.test \
    -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD="$PASSWORD" -v "$TLS:/tls:ro" \
    -v "$ROOT/tests/signin/keycloak:/opt/keycloak/data/import:ro" "$KEYCLOAK" start-dev --import-realm \
    --hostname=https://id.example.test --https-port=443 --https-certificate-file=/tls/id.pem \
    --https-certificate-key-file=/tls/id.key >/dev/null
  docker run -d --name "$(name_of ldap)" --network "$NET" --network-alias ldap.example.test \
    -e LDAP_PASSWORD="$PASSWORD" -v "$TLS:/tls:ro" "$(name_of ldap):$TAG" >/dev/null
  docker run -d --name "$(name_of samba)" --network "$NET" --network-alias dc1.ad.example.test --hostname dc1 \
    -e AD_PASSWORD="$PASSWORD" -v "$TLS:/tls:ro" "$(name_of samba):$TAG" >/dev/null
  all_ready
}

# Until each service says that it is ready: three minutes at most (a runner with four cores makes the domain in one).
all_ready() {
  ready keycloak 'started in'
  ready ldap 'OpenLDAP is ready'
  ready samba 'The domain is ready'
}

# Waits until the log of the container $1 has $2 since it was started last; one that ended, or takes too long, shows its log.
ready() {
  local c i since
  c=$(name_of "$1")
  since=$(docker inspect -f '{{.State.StartedAt}}' "$c")
  for i in $(seq 1 180); do
    if docker logs --since "$since" "$c" 2>&1 | grep -q "$2"; then return 0; fi
    [ "$(docker inspect -f '{{.State.Running}}' "$c")" = true ] || break
    sleep 1
  done
  echo "run.sh: $1 did not start ($i s)" >&2
  docker logs --tail 40 "$c" >&2
  return 1
}

# The server beside them as compose.yaml starts it: read-only, unprivileged, HTTPS at the edge with a certificate of the test
# authority, one port for all.
server_up() {
  mkdir -p "$DATA"/{content,state,apk/base,apk/out,custom,backups,https/public,https/serve,out}
  cp "$TLS/server.pem" "$DATA/https/serve/server.crt"
  cp "$TLS/server.key" "$DATA/https/serve/server.key"
  cp "$TLS/ca.pem" "$DATA/https/public/ca.crt"
  chmod -R a+rwX "$DATA"
  docker run --rm -u 33:33 -v "$DATA/content:/content" -v "$ROOT/tests/ui:/ui:ro" --entrypoint php "opendmtq-server:$TAG" \
    /ui/make_content.php /content >/dev/null
  docker run -d --name "$(name_of server)" --network "$NET" --network-alias server -u 33:33 --read-only \
    --tmpfs /var/opendmtq:mode=1777 --tmpfs /tmp:mode=1777 -e PUBLIC_HOST="$HOST" -e ADMIN_URL=http://admin:8000 \
    -e ADMIN_ON_PUBLIC_PORT=yes -v "$DATA/content:/srv/content:ro" -v "$DATA/state:/data" -v "$DATA/apk/out:/srv/apk:ro" \
    -v "$DATA/custom:/srv/custom:ro" -v "$DATA/https/public:/srv/https:ro" "opendmtq-server:$TAG" >/dev/null
  # The admin pages with the threads compose.yaml gives them: what a service that hangs could take of them is what is measured.
  docker run -d --name "$(name_of admin)" --network "$NET" --network-alias admin -u 33:33 --read-only --tmpfs /tmp:mode=1777 \
    -e HOME=/tmp -e PUBLIC_HOST="$HOST" -e LISTEN_PORT="${HOST##*:}" -e ADMIN_PASSWORD="$OWNER_PASSWORD" -e SERVER_URL=http://server:8080 \
    -v "$DATA/state:/data" -v "$DATA/apk:/apk" -v "$DATA/custom:/custom" -v "$DATA/backups:/backups" \
    -v "$DATA/content:/srv/content:ro" -v "$DATA/https/public:/srv/https:ro" --entrypoint gunicorn "opendmtq-tools:$TAG" \
    -w 1 --threads 8 -b 0.0.0.0:8000 --timeout 120 --access-logfile - opendmtq_tools.admin:app >/dev/null
  docker run -d --name "$(name_of edge)" --network "$NET" --network-alias dmtq.example.test -u 33:33 --read-only \
    --tmpfs /tmp:mode=1777 -v "$ROOT/server/edge:/etc/opendmtq/edge:ro" -v "$DATA/https/public:/etc/opendmtq/state" \
    -v "$DATA/https/serve:/etc/opendmtq/https:ro" --entrypoint /bin/sh nginxinc/nginx-unprivileged:1.27.5-alpine \
    /etc/opendmtq/edge/start.sh >/dev/null
  answers
}

# Until both parts answer through the one port: a minute and a half at most.
answers() {
  local c
  for _ in $(seq 1 90); do
    if docker exec "$(name_of server)" curl -skf -m 3 -o /dev/null "https://$HOST/opendmtq/health.php" \
      && docker exec "$(name_of server)" curl -skf -m 3 -o /dev/null "https://$HOST/opendmtq/admin/login"; then
      return 0
    fi
    sleep 1
  done
  echo "run.sh: the server did not start" >&2
  for c in server admin edge; do docker logs --tail 20 "$(name_of "$c")" >&2; done
  return 1
}

# What a stage prints, kept. One that ended with an error and named nothing that failed has failed as a whole.
failures() { grep -c '^FAIL' "$DATA/out/results.txt" 2>/dev/null || true; }
kept() {
  local name=$1 before
  shift
  before=$(failures)
  "$@" | tee -a "$DATA/out/results.txt" || [ "$(failures)" != "$before" ] || fail "$name: ended with an error"
}

# A stage of check.py, doors.py or terminal.py, from the server PC itself: its localhost is the edge's.
check() { stage check.py "$@"; }
doors() { stage doors.py "$@"; }
terminal() { stage terminal.py "$@"; }
stage() {
  local script=$1
  shift
  kept "$script $*" docker run --rm --name "$(name_of check)" --network "container:$(name_of edge)" -u 33:33 -e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp \
    -e PUBLIC_HOST="$HOST" -e ADMIN_PASSWORD="$OWNER_PASSWORD" -e PEOPLES_PASSWORD="$PASSWORD" -e ADMIN_URL=http://admin:8000 \
    -v "$DATA/state:/data" -v "$DATA/out:/out" -v "$TLS:/tls:ro" -v "$ROOT/tests/signin:/signin:ro" -v "$ROOT/cli:/cli:ro" --entrypoint python3 \
    "opendmtq-tools:$TAG" "/signin/$script" "$@"
}

# The pages in a real browser, in the same place: it finds every service by its own name.
walk() {
  kept "the walk in a browser" docker run --rm --name "$(name_of walk)" --network "container:$(name_of edge)" --memory 2g -e HOME_URL="https://$HOST" \
    -e ADMIN_PASSWORD="$OWNER_PASSWORD" -e PEOPLES_PASSWORD="$PASSWORD" -e CA=/tls/ca.pem -e UI=/tests/ui -e OUT=/out \
    -e NODE_PATH=/usr/src/app/node_modules -v "$ROOT/tests:/tests:ro" -v "$TLS:/tls:ro" -v "$DATA/out:/out" \
    --entrypoint node "$BROWSER_IMAGE" /tests/signin/walk.js
}

# The server with nothing of its own again.
anew() {
  docker stop -t 3 "$(name_of admin)" "$(name_of server)" >/dev/null
  docker run --rm -u 33:33 -v "$DATA/state:/data" --entrypoint sh "opendmtq-server:$TAG" -c 'rm -rf /data/* 2>/dev/null; :'
  docker start "$(name_of server)" "$(name_of admin)" >/dev/null
  answers
}

pass() { echo "PASS $*" | tee -a "$DATA/out/results.txt"; }
fail() { echo "FAIL $*" | tee -a "$DATA/out/results.txt"; }

# No secret of the run in any log of the server's parts, nor in what it keeps: the passwords typed right and wrong, the
# client's and the reader's secrets, the services' one-time codes.
told_nothing() {
  local c all=$DATA/out/all-logs.txt
  : > "$all"
  for c in server admin edge; do docker logs "$(name_of "$c")" >> "$all" 2>&1; done
  docker run --rm -u 33:33 -v "$DATA/state:/data:ro" --entrypoint sh "opendmtq-server:$TAG" -c 'cat /data/logs/*' >> "$all" 2>/dev/null || true
  # (The database's record of changes and of sign-ins among what it keeps.)
  docker run --rm -u 33:33 -v "$DATA/state:/data:ro" --entrypoint sh "opendmtq-server:$TAG" -c 'cat /data/dmtq.db3*' >> "$all"
  if [ "$(grep -ac 'sso/start' "$all")" -lt 20 ]; then
    fail "the logs to look through do not have the run's own requests"
  fi
  if grep -aFq -e "$PASSWORD" -e "$OWNER_PASSWORD" -e friends-own-pass -e not-their-pass- -e opendmtq-client-secret "$all"; then
    fail "a password or a secret is in a log or in the database in clear"
  else
    pass "no password and no secret in any log, nor in the database in clear"
  fi
  if [ "$(wc -l < "$DATA/out/codes")" -gt 20 ] && ! grep -aFq -f "$DATA/out/codes" "$all"; then
    pass "none of the $(wc -l < "$DATA/out/codes") one-time codes of the services is in a log"
  else
    fail "a service's one-time code is in a log"
  fi
}

case "${1:-}" in
  --down) down; exit 0 ;;
  --up) up; echo "up on $NET, the authority in $TLS, everyone's password $PASSWORD"; exit 0 ;;
  "") ;;
  *) echo "run.sh: unknown argument $1" >&2; exit 2 ;;
esac

if [ "${NO_BUILD:-0}" != 1 ]; then
  docker build -q -t "opendmtq-server:$TAG" "$ROOT/server" >/dev/null
  # From the repository's root: the image takes the server's migrations' runner and schema too (tools/Dockerfile).
  docker build -q -t "opendmtq-tools:$TAG" -f "$ROOT/tools/Dockerfile" "$ROOT" >/dev/null
fi
[ "${KEEP:-0}" = 1 ] || trap down EXIT
up
server_up
echo "-- from a server without a service to everyone signed in, in a browser"
walk || true
anew
echo "-- every way in and every refusal"
check sign-in || true
echo "-- the players' site and the PC client"
doors site || true
doors client || true
docker stop -t 3 "$(name_of admin)" >/dev/null
doors alone || true
docker start "$(name_of admin)" >/dev/null
answers
echo "-- the command line"
terminal || true
echo "-- how long the owner and an account of this server's own wait, with eight visitors at the services"
check services off || true
check speed none-set || true
check services on || true
check speed answering || true
docker stop -t 1 "$(name_of ldap)" "$(name_of samba)" "$(name_of keycloak)" >/dev/null
check speed stopped || true
check away || true
docker start "$(name_of ldap)" "$(name_of samba)" "$(name_of keycloak)" >/dev/null
all_ready
check back || true
# Paused, a service's computer takes the connection, as nobody has told the network otherwise, and never answers.
docker pause "$(name_of ldap)" "$(name_of samba)" "$(name_of keycloak)" >/dev/null
check speed hanging || true
# And the admin service started anew: it knows nothing of them, and has nothing of Keycloak's document left to send a browser
# there with.
docker restart -t 5 "$(name_of admin)" >/dev/null
answers
check speed hanging-anew || true
docker unpause "$(name_of ldap)" "$(name_of samba)" "$(name_of keycloak)" >/dev/null
check back || true
check compare || true
told_nothing
failed=$(grep -c '^FAIL' "$DATA/out/results.txt" || true)
echo "sign-in services: $(grep -c '^PASS' "$DATA/out/results.txt") passed, $failed failed"
[ "$failed" = 0 ]

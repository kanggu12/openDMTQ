#!/usr/bin/env bash
# Signing in through a provider, against real ones in containers: Keycloak (OpenID Connect), OpenLDAP and Samba as an Active
# Directory domain controller, each with a certificate of a test authority, people, nested groups, and accounts that are
# switched off, locked or out of date. What none of them can be made to do (a token signed wrong, an answer that never
# comes) is tools/tests/test_signin_oidc.py's and test_signin_ldap.py's.
#
# Usage: tests/signin/run.sh [--up | --down]
#   --up            starts the providers, writes what they are, and leaves them up
#   --down          removes what --up left
#   NAME_PREFIX     names the containers, the network and the images (default odq): <prefix>-signin-<name>
#   TAG             the server's and the tools' images' tag, and the providers' images' (default local)
#   SIGNIN_SUBNET   the network's addresses (default: Docker's choice)
#   NO_BUILD=1      uses the providers' images as they were built before
# Needs Docker and the images opendmtq-tools:$TAG and opendmtq-server:$TAG.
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
name_of() { echo "$NAME_PREFIX-signin-$1"; }

down() {
  for c in keycloak ldap samba; do docker rm -f -v "$(name_of "$c")" >/dev/null 2>&1 || true; done
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$TLS"
}

up() {
  if [ "${NO_BUILD:-0}" != 1 ]; then
    docker build -q -t "$(name_of ldap):$TAG" "$ROOT/tests/signin/ldap" >/dev/null &
    local ldap_build=$!
    docker build -q -t "$(name_of samba):$TAG" "$ROOT/tests/signin/samba" >/dev/null
    wait "$ldap_build"
  fi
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
  # Until each says that it is ready: three minutes at most (a runner with four cores makes the domain in one).
  ready keycloak 'started in'
  ready ldap 'OpenLDAP is ready'
  ready samba 'The domain is ready'
}

# Waits until the log of the container $1 has $2; one that ended, or takes too long, shows its log.
ready() {
  local c i
  c=$(name_of "$1")
  for i in $(seq 1 180); do
    if docker logs "$c" 2>&1 | grep -q "$2"; then return 0; fi
    [ "$(docker inspect -f '{{.State.Running}}' "$c")" = true ] || break
    sleep 1
  done
  echo "run.sh: $1 did not start ($i)" >&2
  docker logs --tail 40 "$c" >&2
  return 1
}

case "${1:-}" in
  --down) down; exit 0 ;;
  --up) up; echo "up on $NET, the authority in $TLS, everyone's password $PASSWORD"; exit 0 ;;
esac

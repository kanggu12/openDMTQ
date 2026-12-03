#!/usr/bin/env bash
# The test authority, the three providers' certificates and the server's, made once into the folder given: an authority as an office has
# its own (no system trusts it), and for each provider a certificate of its name alone. Runs in the OpenLDAP test's image,
# which has openssl. Usage: certs.sh FOLDER
set -euo pipefail
cd "$1"
# A folder made before is used as it is: its servers may be running with these certificates.
if [ -f made ]; then exit 0; fi

# An authority: its key, and a certificate that says it is one. $1: the files' name, $2: its own name.
authority() {
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$1.key" -out "$1.pem" -days 30 \
    -subj "/CN=$2" -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
}
# One certificate signed by the authority. $1: the files' name, $2: its names, $3: what it is for, $4...: the dates.
issue() {
  local name=$1 names=$2 use=$3
  shift 3
  openssl req -newkey rsa:2048 -nodes -keyout "$name.key" -out "$name.csr" -subj "/CN=$name.example.test" 2>/dev/null
  printf 'basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=%s\nsubjectAltName=%s\n' \
    "$use" "$names" > "$name.ext"
  openssl x509 -req -in "$name.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -out "$name.pem" -extfile "$name.ext" "$@" 2>/dev/null
  rm -f "$name.csr" "$name.ext"
}

authority ca "Sign-in test authority"
# Another authority, for a certificate this server was not told to trust.
authority other "Another authority"
issue id "DNS:id.example.test" serverAuth -days 30
issue ldap "DNS:ldap.example.test" serverAuth -days 30
issue dc1 "DNS:dc1.ad.example.test,DNS:ad.example.test" serverAuth -days 30
# This server's, for its one port.
issue server "DNS:dmtq.example.test,DNS:localhost" serverAuth -days 30
# The server's own, for a provider that asks who connects.
issue client "DNS:dmtq.example.test" clientAuth -days 30
# Every server reads its key as an account of its own inside its container; the folder is the test's alone.
chmod 644 ./*.key
touch made

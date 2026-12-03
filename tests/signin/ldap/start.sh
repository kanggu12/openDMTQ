#!/usr/bin/env bash
# Starts OpenLDAP with the configuration and the people beside this file. The certificates are in /tls (tests/signin/certs.sh),
# the password of everyone in it and of its own administrator in LDAP_PASSWORD.
set -euo pipefail
# The directory is made at the first start; started again, it is as it was.
new=yes
[ ! -f /setup/made ] || new=no
if [ "$new" = yes ]; then
  # Nothing of the directory the package made.
  rm -rf /etc/ldap/slapd.d /var/lib/ldap
  mkdir -p /etc/ldap/slapd.d /var/lib/ldap /run/slapd
  # The configuration with the administrator's password as a hash, put in before the server starts.
  sed "s|@ROOTPW@|$(slappasswd -s "$LDAP_PASSWORD")|" /setup/config.ldif > /tmp/config.ldif
  slapadd -n 0 -F /etc/ldap/slapd.d -l /tmp/config.ldif
fi
chown -R openldap:openldap /etc/ldap/slapd.d /var/lib/ldap /run/slapd
# In front, its operations in the container's log; LDAP (with StartTLS), LDAPS and the machine's own socket.
slapd -h "ldap:/// ldaps:/// ldapi:///" -u openldap -g openldap -F /etc/ldap/slapd.d -d 256 &
server=$!
# Until it answers: ten seconds at most.
for _ in $(seq 1 50); do
  ldapsearch -Q -Y EXTERNAL -H ldapi:/// -b cn=config -s base dn >/dev/null 2>&1 && break
  sleep 0.2
done
if [ "$new" = yes ]; then
  # The people go in through the running server, which writes their groups onto them. The passwords in clear over the local
  # socket: the server hashes none of them itself, so each is a hash made here.
  sed "s|@PW@|$(slappasswd -s "$LDAP_PASSWORD")|" /setup/data.ldif > /tmp/data.ldif
  ldapadd -x -H ldapi:/// -D cn=admin,dc=example,dc=test -w "$LDAP_PASSWORD" -f /tmp/data.ldif >/dev/null
  # yuri's password set by the administrator: to be changed first. And the two groups in each other.
  ldapmodify -x -H ldapi:/// -D cn=admin,dc=example,dc=test -w "$LDAP_PASSWORD" >/dev/null <<LDIF
dn: uid=yuri,ou=people,dc=example,dc=test
changetype: modify
replace: pwdReset
pwdReset: TRUE

dn: cn=about,ou=groups,dc=example,dc=test
changetype: modify
add: member
member: cn=round,ou=groups,dc=example,dc=test
LDIF
  touch /setup/made
fi
# What tests/signin/run.sh waits for.
echo "OpenLDAP is ready"
wait "$server"

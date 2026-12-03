#!/usr/bin/env bash
# Makes a new Active Directory domain with Samba and starts its controller, with the made-up people and groups of the sign-in
# tests. The certificates are in /tls (tests/signin/certs.sh), the password of everyone in AD_PASSWORD.
set -euo pipefail
# The domain is made at the first start; started again, it is as it was.
new=yes
[ ! -f /setup/made ] || new=no
if [ "$new" = yes ]; then
  rm -f /etc/samba/smb.conf
  # The domain. The files' rights in the user's own attributes: an ordinary container may not write the system's.
  samba-tool domain provision --realm=AD.EXAMPLE.TEST --domain=EXAMPLE --server-role=dc --dns-backend=SAMBA_INTERNAL \
    --host-name=dc1 --adminpass="$AD_PASSWORD" --option="acl_xattr:security_acl_name = user.NTACL" >/tmp/provision.log 2>&1 \
    || { cat /tmp/provision.log; exit 1; }
  # The test authority's certificate; Samba takes a key that its owner alone reads.
  install -d -m 700 /var/lib/samba/private/tls
  install -m 600 /tls/ca.pem /tls/dc1.pem /tls/dc1.key /var/lib/samba/private/tls/
  sed -i '/^\[global\]/a\
	tls enabled = yes\
	tls keyfile = /var/lib/samba/private/tls/dc1.key\
	tls certfile = /var/lib/samba/private/tls/dc1.pem\
	tls cafile = /var/lib/samba/private/tls/ca.pem' /etc/samba/smb.conf
fi
samba --foreground --no-process-group --debug-stdout -d 1 &
server=$!
# Until its LDAP answers: a minute at most.
for _ in $(seq 1 120); do
  ldapsearch -x -H ldap://127.0.0.1 -b '' -s base dnsHostName >/dev/null 2>&1 && break
  sleep 0.5
done
if [ "$new" = yes ]; then
  # What the server reads the directory as.
  samba-tool user create reader "$AD_PASSWORD"
  # sena: in the admins' group; juno: in a group that is in the players' group; mina: in no group of theirs.
  samba-tool user create sena "$AD_PASSWORD" --given-name=Sena --surname=Example --mail-address=sena@example.test
  samba-tool user create juno "$AD_PASSWORD" --given-name=Juno --surname=Example --mail-address=juno@example.test
  samba-tool user create mina "$AD_PASSWORD" --given-name=Mina --surname=Example
  # dain: switched off; hara: locked by the tests; bora: must change the password first; yuri: the account itself ran out.
  samba-tool user create dain "$AD_PASSWORD"
  samba-tool user disable dain
  samba-tool user create hara "$AD_PASSWORD"
  samba-tool user create bora "$AD_PASSWORD" --must-change-at-next-login
  samba-tool user create yuri "$AD_PASSWORD"
  samba-tool user setexpiry yuri --days=-1
  # Three wrong passwords lock an account.
  samba-tool domain passwordsettings set --account-lockout-threshold=3
  for group in opendmtq-admins players regulars; do samba-tool group add "$group"; done
  samba-tool group addmembers opendmtq-admins sena
  samba-tool group addmembers regulars juno
  samba-tool group addmembers players regulars
  touch /setup/made
fi
# What tests/signin/run.sh waits for.
echo "The domain is ready"
wait "$server"

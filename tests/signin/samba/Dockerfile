# Samba as an Active Directory domain controller for the sign-in tests, from Debian's own packages. It runs in an ordinary
# container: no privilege, no systemd.
FROM debian:trixie-slim
# No questions from the Kerberos packages.
ENV DEBIAN_FRONTEND=noninteractive
# The controller, what a new domain is made of, and the LDAP tools its start waits with.
RUN apt-get update \
    && apt-get install -y --no-install-recommends samba-ad-dc samba-ad-provision ldap-utils ldb-tools ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY start.sh /setup/
CMD ["/bin/bash", "/setup/start.sh"]

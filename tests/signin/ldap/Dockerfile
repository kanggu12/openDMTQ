# OpenLDAP for the sign-in tests, from Debian's own packages: configured at its start by the files beside this one.
FROM debian:trixie-slim
# No questions from the package: its ready-made directory is thrown away at the start.
ENV DEBIAN_FRONTEND=noninteractive
# The server, its command line tools, and openssl for the test authority's certificates (tests/signin/certs.sh).
RUN apt-get update \
    && apt-get install -y --no-install-recommends slapd ldap-utils openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY start.sh config.ldif data.ldif /setup/
CMD ["/bin/bash", "/setup/start.sh"]

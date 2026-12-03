# OpenDMTQ tools: content import (7-Zip), APK patching (apktool, signer), QR codes, the admin pages and the worker.
# Java for apktool and the signer; pinned to the Ubuntu 24.04 flavour for reproducible builds.
# Built from the repository's root (docker build -f tools/Dockerfile .): it takes the server's migrations' runner and
# schema too, which live under server/. The root's .dockerignore lets only what is copied below through.
FROM eclipse-temurin:21-jre-noble

# Python runs the tools; qrcode draws the download QR, lz4 reads and writes the client's patch
# tables, Flask and gunicorn serve the admin pages.
# The data layer's drivers for the network databases and the cache: PyMySQL (MySQL, MariaDB), pg8000 (PostgreSQL) and
# redis-py (Valkey, Redis), all pure Python. For signing in through a provider: PyJWT (OpenID Connect's tokens), ldap3 (a
# directory) and cryptography (the tokens' signatures, the providers' secrets in the database).
# PHP's command line with SQLite's, MySQL's and PostgreSQL's PDO drivers runs the server's migrations' runner
# (setup-db.php), which the admin service runs at its start, before a restore and for a move, so that the schema has one
# runner, in PHP, for every part (mbstring: the runner's text repairs).
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-qrcode python3-lz4 python3-flask gunicorn python3-pil \
       python3-pymysql python3-pg8000 python3-redis \
       python3-jwt python3-cryptography python3-ldap3 \
       php8.3-cli php8.3-sqlite3 php8.3-mbstring php8.3-mysql php8.3-pgsql \
       xz-utils tzdata \
    && rm -rf /var/lib/apt/lists/*

# Pinned releases, verified against the hashes of the copies that were tested: each from its maker, and when the maker's
# address fails (a first setup with Docker Compose builds this image), from a second one with the same file, as
# host/install.sh fetches them: this repository's build-inputs release for apktool and the signer, 7-Zip's own releases
# on GitHub for 7-Zip (the official one: the distribution's p7zip cannot open RAR5 archives). The makers' addresses are
# arguments, so that a build can be shown the second one taking over.
ARG APKTOOL_URL=https://github.com/iBotPeaches/Apktool/releases/download/v2.12.1/apktool_2.12.1.jar
ARG SIGNER_URL=https://github.com/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar
ARG SEVENZIP_URL=https://www.7-zip.org/a/7z2501-linux-x64.tar.xz
RUN set -eu; \
    mirror=https://github.com/kanggu12/openDMTQ/releases/download/build-inputs; \
    fetch() { \
      dest=$1; sha=$2; shift 2; \
      for url in "$@"; do \
        if curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 30 -o "$dest" "$url" \
           && echo "$sha  $dest" | sha256sum -c --quiet -; then chmod 0644 "$dest"; return 0; fi; \
        echo "note: $url failed or is not the tested file; trying the next address" >&2; rm -f "$dest"; \
      done; \
      echo "error: could not download $dest as tested" >&2; return 1; \
    }; \
    fetch /opt/apktool.jar 66cf4524a4a45a7f56567d08b2c9b6ec237bcdd78cee69fd4a59c8a0243aeafa "$APKTOOL_URL" "$mirror/apktool.jar"; \
    fetch /opt/uber-apk-signer.jar e1299fd6fcf4da527dd53735b56127e8ea922a321128123b9c32d619bba1d835 "$SIGNER_URL" \
      "$mirror/uber-apk-signer.jar"; \
    fetch /tmp/7z.tar.xz 4ca3b7c6f2f67866b92622818b58233dc70367be2f36b498eb0bdeaaa44b53f4 "$SEVENZIP_URL" \
      https://github.com/ip7z/7zip/releases/download/25.01/7z2501-linux-x64.tar.xz
# Its license stays in the image with it.
RUN tar -xJf /tmp/7z.tar.xz -C /usr/local/bin 7zz \
    && mkdir -p /usr/local/share/doc/7-zip && tar -xJf /tmp/7z.tar.xz -C /usr/local/share/doc/7-zip License.txt readme.txt \
    && rm /tmp/7z.tar.xz

# The server's code the tools run, where the server image keeps it (OPENDMTQ_APP): the database's schema, the
# settings' table and the figures' list (schema/), the migrations' runner with the data layer it loads (game/bin,
# game/src), and the check of an owner's own HTTPS certificate before it is used (edge/check.php). The tools find them
# by OPENDMTQ_APP: setup-db.php in game/bin, schema.json and metrics.json in schema/.
COPY server/schema /opt/opendmtq/schema
COPY server/game/bin /opt/opendmtq/game/bin
COPY server/game/src /opt/opendmtq/game/src
COPY server/edge/check.php /opt/opendmtq/edge/check.php
ENV OPENDMTQ_APP=/opt/opendmtq

# The tool package, installed where the system Python finds it even in isolated mode.
COPY tools/opendmtq_tools /usr/lib/python3/dist-packages/opendmtq_tools
# The release this image is (release.yml passes it), for the version the admin pages show when nothing else names one: a
# plain docker run. The command line and the Helm chart pass their own (OPENDMTQ_VERSION), which wins. Empty for an image
# built here. After the package, so that a new number rebuilds no layer above.
ARG OPENDMTQ_VERSION=
ENV OPENDMTQ_VERSION=${OPENDMTQ_VERSION}
# -I keeps Python from importing anything from the mounted, untrusted folders.
# The CLI passes the module to run: opendmtq_tools.patch_apk, .importer or .qr.
ENTRYPOINT ["python3", "-I", "-m"]

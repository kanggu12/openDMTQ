#!/bin/sh
# Prepares the database and the server's settings, then hands over to Apache.
set -eu

# The server's part: all, the default, every part in one Apache as one PC runs it (api, its name in the Helm
# chart before the parts, is the same); or one alone, as the Helm chart runs them with a network database: game (the
# phones' and the PC client's requests), site (the players' pages and downloads), live (the broadcasts' uploads and video)
# or assets (a replica that only serves the game's files). ROLE itself stays as it was given: PHP reads it too.
case "${ROLE:-all}" in
    all|api) PART=all ;;
    game|site|live|assets) PART=$ROLE ;;
    *) echo "opendmtq: ROLE=$ROLE names no part of the server: all, game, site, live or assets" >&2; exit 2 ;;
esac

# The address the game will be sent to; compose passes it from .env.
: "${PUBLIC_HOST:?PUBLIC_HOST is not set (run ./opendmtq setup)}"

# The writable folder for the settings made below and Apache's own files.
mkdir -p /var/opendmtq/run

# The start's own lines: JSON lines for a log collector when the environment asks for them (LOG_FORMAT=json, as Docker
# Compose's .env and the Helm chart set it), else as always. The admin pages' own setting is in the database, which this
# start prepares first: Apache's logs follow it from their start (logs.conf, below).
LOGS=/opt/opendmtq/game/src/data/logs.php
case "$(printf '%s' "${LOG_FORMAT:-}" | tr -d ' ' | tr '[:upper:]' '[:lower:]')" in
    json) START_JSON=yes ;;
    *) START_JSON=no ;;
esac
# say <line> [warning]: one line of the start's, a problem's on standard error as before (JSON lines all go to standard
# output, where a collector reads them).
say() {
    if [ "$START_JSON" = yes ]; then
        printf '%s\n' "$1" | php "$LOGS" --lines "${2:-info}"
    elif [ "${2:-info}" = warning ]; then
        printf '%s\n' "$1" >&2
    else
        printf '%s\n' "$1"
    fi
}

# The parts this Apache serves, for site.conf (opendmtq.conf includes this file before the doors): every one for all.
ROLES=/var/opendmtq/run/roles.conf
{
    echo "# ROLE=${ROLE:-all}: the parts of the server this Apache serves (site.conf)."
    echo "Define OPENDMTQ_ROLES"
    for part in game site live assets; do
        if [ "$PART" = all ] || [ "$PART" = "$part" ]; then
            echo "Define OPENDMTQ_ROLE_$(echo "$part" | tr '[:lower:]' '[:upper:]')"
        fi
    done
} > "$ROLES"

# Without the client data the game cannot start (it downloads the images of its screens from here): say what to do. A
# server without songs works: the game starts with an empty song list.
if ! ls "${OPENDMTQ_CONTENT:-/srv/content}"/web/patch/phone_new/*/android/patch_new.csv.lz4 >/dev/null 2>&1; then
    say "opendmtq: no client data yet; import it with ./opendmtq import <folder with your game files>"
elif [ ! -s "${OPENDMTQ_CONTENT:-/srv/content}/songs.json" ]; then
    say "opendmtq: no songs yet; add them with ./opendmtq import --songs <folder> or on the admin pages"
fi

# The edge doors (8081 for plain HTTP, 8443 for decrypted HTTPS, opendmtq.conf) take each visitor's
# address from a PROXY protocol header, whoever sends it. They are for compose's edge proxy only:
# Kubernetes sets EDGE_DOORS=no, as its router uses 8080 and any pod of the cluster could reach the
# doors there and claim any address (or the HTTPS door's admin pages).
DOORS=/var/opendmtq/run/doors.conf
if [ "${EDGE_DOORS:-yes}" = no ]; then
    echo "# EDGE_DOORS=no: no edge proxy in front of this server, so only the 8080 door." > "$DOORS"
else
    echo "Define OPENDMTQ_EDGE_DOORS" > "$DOORS"
fi

# PHP's dates (the in-game ranking's day) follow TZ when it names a zone PHP knows (compose passes
# the host's zone); otherwise they stay in UTC, the default in php/opendmtq.ini. Read at Apache's
# start from a folder of extra settings next to the image's own.
PHP_EXTRA=/var/opendmtq/run/php
mkdir -p "$PHP_EXTRA"
rm -f "$PHP_EXTRA"/*.ini
# shellcheck disable=SC2016  # PHP code: its $variables are PHP's, not the shell's.
if [ -n "${TZ:-}" ] && php -r 'exit(in_array(getenv("TZ"), timezone_identifiers_list(), true) ? 0 : 1);'; then
    echo "date.timezone = \"$TZ\"" > "$PHP_EXTRA/timezone.ini"
fi
export PHP_INI_SCAN_DIR="/usr/local/etc/php/conf.d:$PHP_EXTRA"

# The address phones use, split for the doors' own names (opendmtq.conf): the port is 80 when the
# address has none, as a URL without a port means (the owner's own port 80; a new one always names its port).
case "$PUBLIC_HOST" in
    *:*) OPENDMTQ_NAME=${PUBLIC_HOST%:*}; OPENDMTQ_PORT=${PUBLIC_HOST##*:} ;;
    *) OPENDMTQ_NAME=$PUBLIC_HOST; OPENDMTQ_PORT=80 ;;
esac
export OPENDMTQ_NAME OPENDMTQ_PORT
# The server's own port, where it answers on the server PC (Docker Compose and the Helm chart give it): the address's
# port may be a router's, which a visit to localhost does not reach. Without it, the address's.
OWN_PORT=${LISTEN_PORT:-$OPENDMTQ_PORT}

# Only the server PC may use the admin pages and the API on this door (written into the doors' configuration); anyone
# else is told where they open. A visit with a header that a proxy adds to say whom it passes on is one from elsewhere
# that a proxy on the server PC passes on, whatever address it comes from: never the server PC's own. (A browser sends
# none of these; the doors' own X-Forwarded-Proto is set after this rule is checked.)
# A refusal of the API as the API itself words one ({"error": {"code", "message"}}), for an ErrorDocument: its quotes
# escaped for Apache, which takes the text between the outer ones. The words hold no quote or backslash of their own.
api_refusal() {
    printf '{\\"error\\": {\\"code\\": \\"%s\\", \\"message\\": \\"%s\\"}}' "$1" "$2"
}
NOT_FORWARDED='-z %{HTTP:X-Forwarded-For} && -z %{HTTP:Forwarded} && -z %{HTTP:X-Real-IP} && -z %{HTTP:X-Forwarded-Host} && -z %{HTTP:X-Forwarded-Proto} && -z %{HTTP:Via}'
local_only() {
    cat <<CONF
<LocationMatch "^/(opendmtq/)?admin(/|\$)">
    <RequireAll>
        Require ip $LOCAL_FROM
        Require expr "$NOT_FORWARDED"
    </RequireAll>
    ErrorDocument 403 "The admin pages open on the server PC: http://localhost:$OWN_PORT/opendmtq/admin/"
</LocationMatch>
<LocationMatch "^/opendmtq/api(/|\$)">
    <RequireAll>
        Require ip $LOCAL_FROM
        Require expr "$NOT_FORWARDED"
    </RequireAll>
    Header always set Content-Type "application/json" "expr=%{REQUEST_STATUS} == 403"
    ErrorDocument 403 "$(api_refusal server_pc_only "The API answers on the server PC: http://localhost:$OWN_PORT/opendmtq/api/v1/")"
</LocationMatch>
CONF
}

# The admin pages (/opendmtq/admin, and /admin, their address until 2026-11, which leads there) and their API
# (/opendmtq/api) go to the admin service (compose service "admin", or a sidecar in Kubernetes), on the server's one port:
# the admin service has no port of its own anybody uses.
PASS=/var/opendmtq/run/admin-pass.conf
PROXY=/var/opendmtq/run/admin-proxy.conf
SSO=/var/opendmtq/run/sso-pass.conf
rm -f "$PASS" "$PROXY" "$SSO"
# The server PC itself, as this server sees its visits (compose only): the gateway of the stack's network, through which
# Docker Engine on Linux passes a visit to localhost. ADMIN_LOCAL=gateway says so (the CLI sets it); Docker Desktop
# passes every visit, from anywhere, from such an address, so there the CLI sets none and no visit counts as local.
LOCAL_FROM=
if [ "${ADMIN_LOCAL:-}" = gateway ] && [ "${EDGE_DOORS:-yes}" = yes ]; then
    # The default route's gateway, from the kernel's table (hexadecimal, its bytes in reverse order).
    gw_hex=$(awk '$2 == "00000000" { print $3; exit }' /proc/net/route 2>/dev/null || true)
    if [ -n "$gw_hex" ]; then
        # In a function of its own: its arguments are its own, and the script's (Apache's command) stay as they are.
        dotted() {
            # shellcheck disable=SC2046  # Split into its four bytes on purpose.
            set -- $(echo "$1" | sed 's/../& /g')
            printf '%d.%d.%d.%d' "0x$4" "0x$3" "0x$2" "0x$1"
        }
        LOCAL_FROM=$(dotted "$gw_hex")
    fi
fi
if [ -n "${ADMIN_URL:-}" ]; then
    # The sign-ins through a sign-in service (/opendmtq/sso/) are the admin service's too, and players' as well as the
    # owner's: on every door and from anywhere, also where the admin pages are kept to the server PC. The addresses a browser
    # goes through and no other: the site's own questions to the admin service (/opendmtq/sso/check, known) are never passed on.
    cat > "$SSO" <<CONF
<LocationMatch "^/opendmtq/sso/(?:start|callback/[a-z0-9-]{1,40}|open|out)\$">
    # The visitor's own address, as on the admin pages' paths.
    RequestHeader set X-Real-IP "expr=%{REMOTE_ADDR}"
    RequestHeader unset X-Server-PC
    # A one-time key is the most that is sent here.
    LimitRequestBody 8192
</LocationMatch>
# As long as a service is waited for (ten seconds, and the code's exchange after it), not as long as an upload takes.
ProxyPassMatch "^/opendmtq/sso/(?:start|callback/[a-z0-9-]{1,40}|open|out)\$" "$ADMIN_URL" timeout=40 disablereuse=On
ProxyPassReverse "/opendmtq" "$ADMIN_URL/opendmtq"
CONF
    cat > "$PASS" <<CONF
# The visitor's real address for the admin's sign-in throttle; any client-sent value is replaced. On the paths passed to
# the admin service alone: the server's own pages take a visit with that header for one a proxy passed on, and the
# figures (/opendmtq/metrics) are then refused to a scrape from the local network.
<LocationMatch "^/(?:opendmtq/admin|admin|opendmtq/api)">
    RequestHeader set X-Real-IP "expr=%{REMOTE_ADDR}"
    # Nothing behind the server takes a visit for the server PC's by a header: one a visitor sends with that name goes.
    RequestHeader unset X-Server-PC
</LocationMatch>
# Sign-in forms are tiny; uploads (songs, backups) go to their own pages.
<LocationMatch "^/(opendmtq/)?admin/login">
    LimitRequestBody 8192
</LocationMatch>
# disablereuse: a fresh connection (and name lookup) per request, so a re-created admin container
# with a new address is found again without restarting the server.
ProxyPass "/opendmtq/admin" "$ADMIN_URL/opendmtq/admin" timeout=900 disablereuse=On
ProxyPassReverse "/opendmtq/admin" "$ADMIN_URL/opendmtq/admin"
# Their address until 2026-11: the admin service answers it with a permanent redirect to the same page here.
ProxyPass "/admin" "$ADMIN_URL/admin" disablereuse=On
ProxyPassReverse "/admin" "$ADMIN_URL/admin"
# The API, on the same terms as the pages: its uploads and downloads (song packages, backups) take as long.
ProxyPass "/opendmtq/api" "$ADMIN_URL/opendmtq/api" timeout=900 disablereuse=On
ProxyPassReverse "/opendmtq/api" "$ADMIN_URL/opendmtq/api"
CONF
    if [ "${ADMIN_ON_PUBLIC_PORT:-yes}" = yes ]; then
        # From anywhere (over HTTPS on this door).
        echo "Include $PASS" > "$PROXY"
    elif [ -n "$LOCAL_FROM" ]; then
        # Exposed to the internet with the admin pages kept to the server PC: that one visitor only, on this same port.
        {
            echo "Include $PASS"
            local_only
        } > "$PROXY"
    fi
fi


# The admin pages on the plain doors. With HTTPS working they go there, so the admin password never travels
# in clear; the edge ends HTTPS on the same port. Without HTTPS it is proxied as on the HTTPS door
# for a local network address, and refused for an internet one.
#
# Whether HTTPS works is decided per request, not now: the server follows the certificate and the
# edge without a restart. It counts as working while the authority's certificate is there
# (/srv/https/ca.crt, made by ./opendmtq up), or the edge says it answers with the owner's own certificate
# (/srv/https/edge-owner), and the edge has not said it runs without HTTPS
# (/srv/https/edge-plain, which an edge that fell back to plain HTTP leaves there).
# The portal's pages on the plain door: a browser that asks for them goes to HTTPS while it works (the same
# test per request as the admin pages below). Only pages a person reads, only GET and HEAD. The game's paths, /apk,
# /ca.crt (how a phone comes to trust HTTPS at all), the assets and the health check stay as they are, and
# so do apps' own browsers (the messengers by name, any other Android WebView by its "; wv)"): they may not offer a
# way past the certificate warning, so they would never reach the button that opens the page in a real browser.
# To the address that was asked for, not the public name: on the server's own network that name may not even lead here.
# With its port: HTTPS is on the same port, so a visit on port 80 (no port in the address) goes to https://host:80/ and not
# to 443, where nothing answers.
# Not on a local network address: it brings nothing there but a certificate warning on every new player's first visit,
# between them and the app. HTTPS still answers for whoever asks for it.
#
# On the Helm chart with router.tls (ROUTER_TLS=yes) the router ends HTTPS and says how each visit came, in a header
# only it sets (visitors reach this door through it). So there the test is that header, on the one door.
https_works='RewriteCond /srv/https/ca.crt -f [OR]
RewriteCond /srv/https/edge-owner -f
RewriteCond /srv/https/edge-plain !-f'
# The same test as an expression, for an <If>: the API's refusals on a plain door say which way in works.
https_expr="(-f '/srv/https/ca.crt' || -f '/srv/https/edge-owner') && ! -f '/srv/https/edge-plain'"
ROUTER_TLS_CONF=/var/opendmtq/run/router-tls.conf
rm -f "$ROUTER_TLS_CONF"
if [ "${ROUTER_TLS:-no}" = yes ]; then
    https_works='RewriteCond %{HTTP:X-Forwarded-Proto} =http'
    https_expr="%{HTTP:X-Forwarded-Proto} == 'http'"
    # shellcheck disable=SC2016  # Apache's own $1.
    cat > "$ROUTER_TLS_CONF" <<'CONF'
# The visit is HTTPS even though it reaches Apache decrypted: PHP sees so, and the admin session cookie stays on HTTPS.
SetEnvIfExpr "%{HTTP:X-Forwarded-Proto} == 'https'" HTTPS=on
Header always edit Set-Cookie "^(session=(?!.*;\s*Secure).*)$" "$1; Secure" "expr=%{HTTP:X-Forwarded-Proto} == 'https'"
Header onsuccess edit Set-Cookie "^(session=(?!.*;\s*Secure).*)$" "$1; Secure" "expr=%{HTTP:X-Forwarded-Proto} == 'https'"
CONF
fi
plain_pages() {
    cat <<PAGES
RewriteEngine On
$https_works
RewriteCond %{REQUEST_METHOD} ^(GET|HEAD)$
RewriteCond %{HTTP_USER_AGENT} !(KAKAOTALK|NAVER\\(inapp|\\bBAND\\b|Instagram|\\bLine/|FBAN|FBAV|FB_IAB|FB4A|;.wv\\)) [NC]
RewriteCond %{HTTP_HOST} !^(?:10\\.[0-9]+\\.[0-9]+\\.[0-9]+|192\\.168\\.[0-9]+\\.[0-9]+|172\\.(?:1[6-9]|2[0-9]|3[01])\\.[0-9]+\\.[0-9]+|127\\.[0-9]+\\.[0-9]+\\.[0-9]+|localhost)(?::|\$)
RewriteCond %{HTTP_HOST}:80 ^([^:]+:[0-9]+)
RewriteRule ^/(?:opendmtq/(?:(?:index|download|ranking|songs|song|player|live|login|licenses)\\.php)?)?\$ https://%1%{REQUEST_URI} [R=302,L]
PAGES
}
plain_pages > /var/opendmtq/run/plain-pages.conf
if [ "${ROUTER_TLS:-no}" = yes ]; then
    plain_pages >> "$ROUTER_TLS_CONF"
    # Apache's own redirect from /opendmtq to /opendmtq/ says http, as this door's name does, and a Header rule does not
    # reach it (it is made as an error reply). The one a person types, answered first, so a visit over HTTPS stays there.
    cat >> "$ROUTER_TLS_CONF" <<'CONF'
RewriteCond %{HTTP:X-Forwarded-Proto} =https
RewriteRule ^/opendmtq$ https://%{HTTP_HOST}/opendmtq/ [R=301,L]
CONF
fi
PLAIN_ADMIN=/var/opendmtq/run/plain-admin.conf
rm -f "$PLAIN_ADMIN"
if [ -f "$PASS" ]; then
    case "$OPENDMTQ_NAME" in
        10.*|192.168.*|127.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*|localhost) lan=yes ;;
        *) lan=no ;;
    esac
    # A visit to localhost is the server PC's own: nothing of it travels, so it stays on plain HTTP, where the browser has
    # no certificate to warn about. (A visitor from elsewhere who names localhost only sends their own password in clear.)
    not_local='RewriteCond %{HTTP_HOST} !^(?:localhost|127\.[0-9.]+)(?::[0-9]+)?$'
    # Only where this server tells the server PC's own visits apart (LOCAL_FROM), which then open the admin pages here:
    # elsewhere (Docker Desktop) a visit naming localhost may be anyone's and is refused on plain HTTP, so it goes to the
    # HTTPS door with the others, where the admin pages open.
    [ -n "$LOCAL_FROM" ] || not_local=''
    {
        # Sent to the HTTPS door while it works (a redirect answers before any access rule below).
        echo "$https_works"
        echo "$not_local"
        # The old address (/admin) straight to the new one there.
        echo "RewriteRule ^/(?:opendmtq/)?admin(/.*)?\$ https://$OPENDMTQ_NAME:$OPENDMTQ_PORT/opendmtq/admin\$1 [R=302,L]"
        # The API is refused here while HTTPS works (403 use_https, with the address to use). Its token has gone out in
        # clear already: a redirect would have a script send it again, and curl -L would do so without a word. (Each
        # rule needs the test again: a condition only holds for the rule right after it.)
        echo "$https_works"
        echo "$not_local"
        echo "RewriteRule ^/opendmtq/api(/.*)?\$ - [F]"
        # Its refusals on this door are worded as the API words them: JSON, with the reason. use_https while HTTPS
        # works; no_https where it is needed and is not working (an internet address, below).
        cat <<CONF
<LocationMatch "^/opendmtq/api(/|\$)">
    Header always set Content-Type "application/json" "expr=%{REQUEST_STATUS} == 403"
    <If "$https_expr">
        ErrorDocument 403 "$(api_refusal use_https "This address takes the API over HTTPS only: https://$OPENDMTQ_NAME:$OPENDMTQ_PORT/opendmtq/api/v1/")"
    </If>
    <Else>
        ErrorDocument 403 "$(api_refusal no_https "The API needs HTTPS on this address, and it is not working. Run ./opendmtq up (or ./opendmtq doctor) on the server PC, or use http://localhost:$OWN_PORT/opendmtq/api/v1/ there. In Kubernetes, use kubectl port-forward to port 8000 of the api pod.")"
    </Else>
</LocationMatch>
CONF
        if [ "${ADMIN_ON_PUBLIC_PORT:-yes}" = yes ] && { [ "$lan" = yes ] || [ "${ROUTER_TLS:-no}" = yes ]; }; then
            # Otherwise, on a local network address: proxied in clear, as it was before HTTPS. Behind the chart's
            # router this door also takes the visits it decrypted, which the line above lets through.
            echo "Include $PASS"
        elif [ -n "$LOCAL_FROM" ]; then
            # Otherwise the server PC itself, on this same port; anyone else is told where they open.
            echo "Include $PASS"
            local_only
        else
            # Otherwise refused, with the ways in that still work (the API's words above).
            cat <<'CONF'
<LocationMatch "^/(opendmtq/)?admin(/|$)">
    Require all denied
    ErrorDocument 403 "The admin pages need HTTPS on this address, and it is not working. Run ./opendmtq up (or ./opendmtq doctor) on the server PC. In Kubernetes, use kubectl port-forward to port 8000 of the api pod and open http://localhost:8000/opendmtq/admin/."
</LocationMatch>
<LocationMatch "^/opendmtq/api(/|$)">
    Require all denied
</LocationMatch>
CONF
        fi
    } > "$PLAIN_ADMIN"
    # Which certificate the edge answers with as this start finds it (the owner's, when the edge last said so).
    if [ -f /srv/https/edge-owner ]; then
        say "opendmtq: HTTPS on the public port too (the owner's certificate); /opendmtq/admin and /opendmtq/api over HTTPS only, but from localhost on the server PC"
    elif [ -f /srv/https/ca.crt ]; then
        say "opendmtq: HTTPS on the public port too (own certificate); /opendmtq/admin and /opendmtq/api over HTTPS only, but from localhost on the server PC"
    fi
fi

# Log copy for the admin page (the folder may not exist on a fresh volume).
mkdir -p /data/logs 2>/dev/null || true

# The database, wherever the server keeps it (DATABASE_URL: SQLite as now, else MySQL, MariaDB or PostgreSQL), brought to
# this code's version: on SQLite created on a first start, its journal mode picked for this disk, the tables and indexes
# later versions added, and repairs of what older versions or forged results left; on every database the schema's
# migrations, under a lock the whole database shares, so that the parts starting at once migrate once
# (game/bin/setup-db.php). Every part that uses the database; asset replicas never touch it.
if [ "$PART" != assets ]; then
    if [ "$START_JSON" = yes ]; then
        # Its lines as JSON lines too, its exit status kept through the pipe: a start that cannot prepare the database
        # stops, as before.
        # (The status is taken in a list, which set -e leaves alone: a failing command alone would end the pipe's side
        # before its status is written.)
        { php /opt/opendmtq/game/bin/setup-db.php 2>/var/opendmtq/run/setup-db.errors && code=0 || code=$?
          echo "$code" > /var/opendmtq/run/setup-db.exit; } | php "$LOGS" --lines info
        prepared=$(cat /var/opendmtq/run/setup-db.exit 2>/dev/null || echo 1)
        # What it wrote to its errors, at their level: why it stopped is there.
        if [ -s /var/opendmtq/run/setup-db.errors ]; then
            php "$LOGS" --lines warning < /var/opendmtq/run/setup-db.errors
        fi
        if [ "$prepared" != 0 ]; then
            say "opendmtq: the database could not be prepared (setup-db.php ended with $prepared)" warning
            exit "$prepared"
        fi
    else
        php /opt/opendmtq/game/bin/setup-db.php
    fi
fi

# The live view's window: nothing in it outlives a restart (a stream would have stopped anyway). The
# recordings stay, as links to the same files; ones a restart left open are closed by the sweep. The live view's own.
if [ "$PART" = all ] || [ "$PART" = live ]; then
    mkdir -p /data/live /data/live-rec 2>/dev/null && find /data/live -mindepth 1 -delete 2>/dev/null \
        || say "opendmtq: could not prepare data/state/live; the live view cannot store video" warning
    # And in the database, which the site and the admin pages read who is on air from: every stream of before ended.
    php -r 'require "/opt/opendmtq/portal/live_lib.php"; live_window_cleared();'
fi

# One handle kept open for as long as the server runs, on SQLite alone (a network database has no file to fold). Every PHP
# request opens and closes its own, and in write-ahead mode the last handle to close folds the log into the database and
# removes it, waiting for the disk: a lone player's save then took as long as without the mode. With this one open that
# never happens on a close; SQLite folds the log in now and then during a commit instead. Should it die, requests still
# work, as slowly as before. Holds no read open, so it blocks nothing. The file the data layer opens (DATABASE_URL's
# sqlite: path, else OPENDMTQ_DB), or nothing for a network database.
# shellcheck disable=SC2016  # PHP code: its $variables are PHP's, not the shell's.
SQLITE_FILE=$(php -r 'require "/opt/opendmtq/game/src/data/settings.php";
    try { $s = OdqDbSettings::current(); echo $s->driver === "sqlite" ? $s->path : ""; } catch (Throwable $e) { }')
if [ "$PART" != assets ] && [ -n "$SQLITE_FILE" ]; then
    # shellcheck disable=SC2016  # PHP code: its $variables are PHP's, not the shell's.
    php -r '
        $db = new SQLite3($argv[1]);
        $db->busyTimeout(5000);
        // odq:sqlite: the keeper runs on SQLite alone (the mark the SQL scanner reads right above a statement).
        @$db->querySingle("SELECT 1 FROM sqlite_master LIMIT 1");
        while (true) {
            sleep(86400);
        }
    ' "$SQLITE_FILE" &
fi

# The logs' form and detail (LOG_FORMAT, LOG_LEVEL: the environment, else what the admin pages keep in the database):
# Apache's logging written from them (game/src/data/logs.php: lines as always, or JSON lines for a log collector), and a
# watcher that writes it again and has Apache restart gracefully within ten seconds of a change on the pages.
php "$LOGS" --conf /var/opendmtq/run/logs.conf
php "$LOGS" --watch /var/opendmtq/run/logs.conf &

say "opendmtq: $PART serving http://$PUBLIC_HOST/ as uid $(id -u)"

# The container's standard error, kept open for Apache as descriptor 3: its own descriptor 2 becomes its error log (a pipe
# to the JSON lines' reader while they are asked for), and the lines as always go back here after a change from JSON.
exec 3>&2
# Apache (or the command compose passed) becomes PID 1.
exec docker-php-entrypoint "$@"

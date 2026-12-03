"""Apache's configuration, written at every start from the settings and the repository's own."""

import os
import subprocess
import sys

from opendmtq_cli import env
from .paths import APP, LOGS, ROOT, RUN, WINDOWS
from .settings import admin_port, listen_port
from .folders import make_folders, slashes
from .output import die

# Apache's modules the site uses (site.conf), by the name each is loaded as and its file.
MODULES = [
    ("authz_core_module", "mod_authz_core.so"), ("authz_host_module", "mod_authz_host.so"),
    ("mime_module", "mod_mime.so"), ("log_config_module", "mod_log_config.so"), ("setenvif_module", "mod_setenvif.so"),
    ("env_module", "mod_env.so"), ("alias_module", "mod_alias.so"), ("dir_module", "mod_dir.so"),
    ("rewrite_module", "mod_rewrite.so"), ("headers_module", "mod_headers.so"), ("expires_module", "mod_expires.so"),
    ("filter_module", "mod_filter.so"), ("deflate_module", "mod_deflate.so"), ("proxy_module", "mod_proxy.so"),
    ("proxy_http_module", "mod_proxy_http.so"),
]

# On Linux and macOS: one process per connection (PHP's module is not thread-safe there), and the user switch module.
POSIX_MODULES = [("mpm_prefork_module", "mod_mpm_prefork.so"), ("unixd_module", "mod_unixd.so")]


def quoted(text):
    """A value in double quotes for Apache's configuration (a backslash or a quote inside is escaped)."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def load_module(name, folder, file):
    """A module, loaded unless this Apache has it built in (Debian's has unixd, others have more)."""
    return f"<IfModule !{name}>\n    LoadModule {name} {quoted(slashes(os.path.join(folder, file)))}\n</IfModule>"


# How much of each log is kept: this many files of this size, written in a circle.
LOG_FILES = 3
LOG_BYTES = 10 * 1024 * 1024


def log_pipe(found, name):
    """A piped log: LOG_FILES files of LOG_BYTES at most, data/state/logs/<name> and <name>.1, .2. On Windows through
    logpipe.py on pythonw.exe: rotatelogs.exe, a console program, opens an empty window of its own there when Apache's
    worker starts it. Elsewhere through rotatelogs."""
    target = slashes(os.path.join(LOGS, name))
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if WINDOWS and os.path.isfile(pythonw):
        script = slashes(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logpipe.py"))
        # Each path in quotes inside the quoted directive: any of them may hold spaces.
        return quoted(f'|"{slashes(pythonw)}" -I "{script}" "{target}" {LOG_FILES} {LOG_BYTES}')
    program = slashes(found["rotatelogs"])
    return quoted(f'|"{program}" -n {LOG_FILES} "{target}" {LOG_BYTES // (1024 * 1024)}M')


# Apache's own view of every request for the server's figures (server/game/src/data/metrics.php --log reads it): the
# status, the bytes, the time, the method, the handler, the type, PHP's note that it counted the request itself, the
# path. The same format as the image's (server/apache/opendmtq.conf).
METRICS_FORMAT = 'LogFormat "%>s\\t%B\\t%D\\t%m\\t%R\\t%{Content-Type}o\\t%{odq_metrics}n\\t%U" opendmtq-metrics'


def metrics_pipe(found):
    """The piped log that hands Apache's view of every request to the figures' reader: this install's PHP (on Windows the
    bundle's windowless php-win.exe, as a console program would open an empty window of its own when Apache's worker
    starts it, with the bundle's php.ini), running metrics.php --log."""
    script = slashes(os.path.join(APP, "server", "game", "src", "data", "metrics.php"))
    if WINDOWS and found.get("phpini"):
        php = found.get("phpwin") or found["php"]
        # Each path in quotes inside the quoted directive: any of them may hold spaces.
        return quoted(f'|"{slashes(php)}" -c "{slashes(os.path.join(found["phpini"], "php.ini"))}" "{script}" --log')
    return quoted(f'|"{slashes(found["php"])}" "{script}" --log')


# The logs' reader for JSON lines (LOG_FORMAT=json), the image's own: it writes them into files here.
LOGS_SCRIPT = os.path.join(APP, "server", "game", "src", "data", "logs.php")
# The JSON lines' own format of a request (server/game/src/data/logs.php reads it).
JSON_FORMAT = ('LogFormat "%{msec}t\\t%a\\t%>s\\t%B\\t%D\\t%{Content-Type}o\\t%r\\t%{Referer}i\\t%{User-Agent}i" '
               'opendmtq-json')
# PHP's levels below a warning (notices, deprecations), out of the log at LOG_LEVEL=warning: E_ALL without E_NOTICE,
# E_USER_NOTICE, E_DEPRECATED and E_USER_DEPRECATED, as the image's (logs.php QUIET_PHP).
QUIET_PHP = 32767 & ~(8 | 1024 | 8192 | 16384)


def log_settings(values, found, strict=False):
    """LOG_FORMAT and LOG_LEVEL as the server's parts take them: the process's environment, then .env (both handed to
    PHP as the server's programs get them), then what the admin pages keep in the database, then the defaults; read by
    the image's own reader (logs.php --settings), so that both installs read them alike. (format, level); with strict,
    None when the database was needed and did not answer (the watch keeps what it has then)."""
    from .folders import php_command, server_env
    try:
        # CREATE_NO_WINDOW on Windows: the running server asks every ten seconds, and no console may flash up for it.
        r = subprocess.run(php_command(found) + [LOGS_SCRIPT, "--settings"] + (["--strict"] if strict else []),
                           env=server_env(values, found), capture_output=True, text=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if WINDOWS else 0)
    except (OSError, subprocess.TimeoutExpired):
        return None if strict else ("text", "info")
    words = r.stdout.split()
    if r.returncode != 0 or len(words) != 2:
        return None if strict else ("text", "info")
    return words[0], words[1]


def logs_pipe(found, mode, name):
    """The piped log of the JSON lines' reader (logs.php --access or --error) writing into data/state/logs/<name> itself,
    in the same circle of LOG_FILES files of LOG_BYTES as the other logs: this install's PHP, on Windows the bundle's
    windowless php-win.exe with its php.ini (a console program would open an empty window of its own)."""
    script = slashes(LOGS_SCRIPT)
    target = slashes(os.path.join(LOGS, name))
    rest = f'"{script}" {mode} --to "{target}" --files {LOG_FILES} --bytes {LOG_BYTES}'
    if WINDOWS and found.get("phpini"):
        php = found.get("phpwin") or found["php"]
        # Each path in quotes inside the quoted directive: any of them may hold spaces.
        return quoted(f'|"{slashes(php)}" -c "{slashes(os.path.join(found["phpini"], "php.ini"))}" {rest}')
    return quoted(f'|"{slashes(found["php"])}" {rest}')


def log_lines(found, logs):
    """The logs' part of the configuration for logs = (LOG_FORMAT, LOG_LEVEL). The request log the admin pages read
    (access.log, Apache's combined lines) and server.log stay as always; json adds the requests as JSON lines in
    access.jsonl and Apache's and PHP's lines in server.jsonl beside them, for a log collector, with the requests
    LOG_LEVEL asks for (as the image's: every one for debug, those answered 500 and above for warning, else those the
    request log has). LOG_LEVEL sets what Apache and PHP say."""
    form, level = logs
    lines = [
        # What Apache says: as always (warn), with its informative lines too for debug.
        f"LogLevel {'info' if level == 'debug' else 'warn'}",
        'LogFormat "%h %l %u %t \\"%r\\" %>s %b \\"%{Referer}i\\" \\"%{User-Agent}i\\"" combined',
        # Apache's and PHP's own messages: in server.log as always, and as JSON lines beside it with json.
        f"ErrorLog {logs_pipe(found, '--error', 'server.log') if form == 'json' else log_pipe(found, 'server.log')}",
    ]
    if level == "warning":
        # PHP's notices and deprecations out when only the problems are wanted.
        lines.append(f"php_admin_value error_reporting {QUIET_PHP}")
    if form == "json":
        # Never a request whose address holds a sign-in's one-time code (unlogged, httpd_conf).
        which = {"debug": " env=!unlogged",
                 "warning": ' "expr=%{REQUEST_STATUS} >= 500 && -z reqenv(\'unlogged\')"'}.get(level, " env=!nolog")
        lines += [JSON_FORMAT, f"CustomLog {logs_pipe(found, '--access', 'access.jsonl')} opendmtq-json{which}"]
    return lines


def httpd_conf(values, found, logs=("text", "info")):
    """The whole of Apache's configuration for this server: the modules, the logs (logs: LOG_FORMAT and LOG_LEVEL as
    log_settings() reads them), one door on the public port with the site (server/apache/site.conf), and the admin
    pages behind it."""
    port = listen_port(values)
    bind = values.get("BIND_ADDRESS") or "0.0.0.0"
    host, _ = env.split(values["PUBLIC_HOST"])
    mods = found["modules"]
    lines = [
        "# Written by host/opendmtq_host at every start; changes here are lost.",
        "# The site itself is server/apache/site.conf.",
        f"ServerRoot {quoted(slashes(RUN))}",
        f"PidFile {quoted(slashes(os.path.join(RUN, 'httpd.pid')))}",
        f"Listen {bind}:{port}",
        f"ServerName {host}",
        # Not the Apache, OS or PHP version in headers and error pages.
        "ServerTokens Prod",
        "ServerSignature Off",
    ]
    if not WINDOWS:
        # Its lock files and sockets in the run folder, not in the system's (which needs root).
        lines.append(f"DefaultRuntimeDir {quoted(slashes(RUN))}")
        lines += [load_module(name, mods, f) for name, f in POSIX_MODULES]
        # Some processes ready, as many as a home server needs.
        lines += ["StartServers 4", "MinSpareServers 4", "MaxSpareServers 16", "MaxRequestWorkers 64"]
    else:
        # Windows: one process with threads; PHP's module is the thread-safe build.
        lines += ["ThreadsPerChild 64"]
    lines += [load_module(name, mods, f) for name, f in MODULES]
    lines.append(f"LoadModule php_module {quoted(slashes(found['phpmod']))}")
    if found.get("phpini"):
        # The bundle's php.ini (its extensions: SQLite, mbstring, opcache).
        lines.append(f"PHPIniDir {quoted(slashes(found['phpini']))}")
    tz = values.get("TZ") or ""
    lines += [
        f"TypesConfig {quoted(slashes(found['mime']))}",
        "DirectoryIndex index.php index.html",
        # PHP runs every .php file the site lets through.
        '<FilesMatch "\\.php$">',
        "    SetHandler application/x-httpd-php",
        "</FilesMatch>",
        # PHP as in the image (server/php/opendmtq.ini): warnings never in a reply (the game reads JSON), to the log.
        "php_admin_flag display_errors off",
        "php_admin_flag display_startup_errors off",
        "php_admin_flag log_errors on",
        "php_admin_value output_buffering 4096",
        "php_admin_flag expose_php off",
        # The in-game ranking's day follows the zone in TZ, when set; UTC otherwise.
        f"php_admin_value date.timezone {quoted(tz if tz else 'UTC')}",
        # A kept connection holds a process until this runs out (opendmtq.conf says why it is short).
        "KeepAliveTimeout 2",
        # Nothing outside the folders the site names is ever served.
        "<Directory />",
        "    AllowOverride None",
        "    Require all denied",
        "</Directory>",
        # The logs: the request log the admin pages read, and Apache's and PHP's own messages (with JSON lines beside
        # them for a log collector when LOG_FORMAT asks: log_lines).
        *log_lines(found, logs),
        # Health checks and the live view's constant polls stay out of the request log (opendmtq.conf says why).
        'SetEnvIf Request_URI "^/opendmtq/health\\.php$" nolog',
        'SetEnvIf Request_URI "^/(?:live/|opendmtq/live-media\\.php)" nolog',
        "SetEnvIfExpr \"%{REQUEST_URI} == '/opendmtq/live.php' && %{QUERY_STRING} =~ /^list=/\" nolog",
        "SetEnvIfExpr \"%{QUERY_STRING} == 'live=1' && %{REQUEST_URI} =~ m#^/opendmtq/(index\\.php)?$#\" nolog",
        # The way back from a sign-in service: its address has the service's one-time code.
        'SetEnvIf Request_URI "^/opendmtq/sso/callback" nolog unlogged',
        f"CustomLog {log_pipe(found, 'access.log')} combined env=!nolog",
        # Every request to the figures' reader, the health checks and the live view's polls too (each a route there).
        METRICS_FORMAT,
        f"CustomLog {metrics_pipe(found)} opendmtq-metrics",
        f"<VirtualHost *:{port}>",
        f"    ServerName http://{values['PUBLIC_HOST']}",
        f"    Include {quoted(slashes(os.path.join(APP, 'server', 'apache', 'site.conf')))}",
        f"    Include {quoted(slashes(os.path.join(RUN, 'admin.conf')))}",
        "</VirtualHost>",
    ]
    return "\n".join(lines) + "\n"


# An Apache expression true for a visit that carries none of the headers a proxy adds to say whom it passes on (a browser
# sends none of them), as the server image's doors have it (server/entrypoint.sh).
NOT_FORWARDED = ("-z %{HTTP:X-Forwarded-For} && -z %{HTTP:Forwarded} && -z %{HTTP:X-Real-IP} && "
                 "-z %{HTTP:X-Forwarded-Host} && -z %{HTTP:X-Forwarded-Proto} && -z %{HTTP:Via}")


def api_refusal(code, message):
    """A refusal of the API as the API itself words one ({"error": {"code", "message"}}), for an ErrorDocument: its quotes
    escaped for Apache, which takes the text between the outer ones (as server/entrypoint.sh's api_refusal)."""
    return '{\\"error\\": {\\"code\\": \\"%s\\", \\"message\\": \\"%s\\"}}' % (code, message)


# The addresses a browser goes through on its way to a sign-in service and back (tools/opendmtq_tools/admin/sso.py).
SSO_PATHS = "^/opendmtq/sso/(?:start|callback/[a-z0-9-]{1,40}|open|out)$"


def admin_conf(values):
    """The admin pages (/opendmtq/admin) and their API (/opendmtq/api) on the server's one port, passed to the admin
    service on loopback: from anywhere on a local network address; on an internet one (or with ADMIN_ON_PUBLIC_PORT=no)
    from the server PC only, as this install has no HTTPS to keep the password and the tokens safe on the way. The sign-ins
    through a sign-in service (/opendmtq/sso/) from anywhere, as players go through them too."""
    target = f"http://127.0.0.1:{admin_port(values)}"
    port = listen_port(values)
    lines = [
        # The visitor's real address for the sign-in throttle; whatever the visitor sent is replaced. On the paths passed
        # to the admin service alone: the server's own pages take a visit with that header for one a proxy passed on, and
        # the figures (/opendmtq/metrics) then refused every scrape, this PC's ./opendmtq metrics among them.
        '<LocationMatch "^/(?:opendmtq/admin|admin|opendmtq/api)">',
        '    RequestHeader set X-Real-IP "expr=%{REMOTE_ADDR}"',
        # Nothing behind the server takes a visit for the server PC's by a header: one a visitor sends with that name goes.
        "    RequestHeader unset X-Server-PC",
        "</LocationMatch>",
        # Sign-in forms are tiny; uploads (songs, backups) go to their own pages.
        '<LocationMatch "^/(opendmtq/)?admin/login">',
        "    LimitRequestBody 8192",
        "</LocationMatch>",
        # The addresses a browser goes through to a sign-in service and back, and no other there: the site's own questions to
        # the admin service (/opendmtq/sso/check, known) are never passed on. As the server image's (server/entrypoint.sh).
        f'<LocationMatch "{SSO_PATHS}">',
        '    RequestHeader set X-Real-IP "expr=%{REMOTE_ADDR}"',
        "    RequestHeader unset X-Server-PC",
        "    LimitRequestBody 8192",
        "</LocationMatch>",
        f'ProxyPassMatch "{SSO_PATHS}" "{target}" timeout=40',
        f'ProxyPass "/opendmtq/admin" "{target}/opendmtq/admin" timeout=900',
        f'ProxyPassReverse "/opendmtq/admin" "{target}/opendmtq/admin"',
        # Their address until 2026-11, which the admin service sends on to the new one.
        f'ProxyPass "/admin" "{target}/admin"',
        f'ProxyPassReverse "/admin" "{target}/admin"',
        # The API, on the same terms as the pages: its uploads and downloads take as long.
        f'ProxyPass "/opendmtq/api" "{target}/opendmtq/api" timeout=900',
        f'ProxyPassReverse "/opendmtq/api" "{target}/opendmtq/api"',
        # A sign-in that ended goes on to a page of the site or of the admin pages.
        f'ProxyPassReverse "/opendmtq" "{target}/opendmtq"',
    ]
    if not (values.get("ADMIN_ON_PUBLIC_PORT", "yes") == "yes" and env.is_lan_only(values["PUBLIC_HOST"])):
        # The server PC only (Apache's "local": loopback), on this same port; anyone else is told where they open. A
        # visit with a header that a proxy adds to say whom it passes on comes from elsewhere through a proxy on the
        # server PC, though from loopback: never the server PC's own.
        server_pc = ["    <RequireAll>", "        Require local", f'        Require expr "{NOT_FORWARDED}"',
                     "    </RequireAll>"]
        lines += [
            '<LocationMatch "^/(opendmtq/)?admin(/|$)">',
            *server_pc,
            f'    ErrorDocument 403 "The admin pages open on the server PC: http://localhost:{port}/opendmtq/admin/"',
            "</LocationMatch>",
            '<LocationMatch "^/opendmtq/api(/|$)">',
            *server_pc,
            # The API's refusal in its own form, JSON with its code and words, as Docker Compose's server answers it.
            '    Header always set Content-Type "application/json" "expr=%{REQUEST_STATUS} == 403"',
            f'    ErrorDocument 403 "{api_refusal("server_pc_only", f"The API answers on the server PC: http://localhost:{port}/opendmtq/api/v1/")}"',
            "</LocationMatch>",
        ]
    return "\n".join(lines) + "\n"


def php_ini(values, found):
    """The Windows bundle's php.ini: its extensions, and the settings the image has (server/php/opendmtq.ini)."""
    tz = values.get("TZ") or "UTC"
    return "\n".join([
        "; Written by host/opendmtq_host at every start; changes here are lost.",
        f'extension_dir = "{slashes(found["phpext"])}"',
        # The database (SQLite's own for its first steps, and PDO's for every database the data layer opens: SQLite,
        # MySQL and MariaDB, PostgreSQL) and the multibyte text functions (Korean names). PDO itself is in php8ts.dll.
        "extension = sqlite3",
        "extension = pdo_sqlite",
        "extension = pdo_mysql",
        "extension = pdo_pgsql",
        "extension = mbstring",
        # TLS for a database or a cache that encrypts (and MySQL's sign-in over it), through the zip's OpenSSL.
        "extension = openssl",
    ] + ([] if values.get("PHP_OPCACHE", "off") != "on" else [
        # Compiled scripts kept between requests, with PHP_OPCACHE=on in .env. Off by default: its memory shared between
        # Apache's processes is known to fail on some Windows setups, and a home server does not miss it.
        "zend_extension = opcache",
    ]) + [
        # Never a warning in a reply (the game reads JSON): to the log instead.
        "display_errors = Off",
        "display_startup_errors = Off",
        "log_errors = On",
        # The same buffering as the image, so a header still works after a stray warning.
        "output_buffering = 4096",
        f'date.timezone = "{tz}"',
        "expose_php = Off",
        "opcache.enable = 1",
        "opcache.memory_consumption = 64",
        "opcache.max_accelerated_files = 4000",
        # The code does not change while the server runs.
        "opcache.validate_timestamps = 0",
    ]) + "\n"


# Python's name for Windows' ANSI code page, the one the system gives programs that are not Unicode (949 on a Korean
# Windows, 1252 on most Western ones, UTF-8 where that option is set). The tests set another, as a PC of another
# language has it.
CODE_PAGE = "mbcs"


def check_code_page(folder):
    """Stops the start, in words, when folder's path has a letter the system's code page lacks: PHP could not be given
    the folder of its extensions inside it (php_ini_bytes), and would say only "could not find driver" later."""
    try:
        # Strict: a letter the code page lacks is an error here, never a look-alike that names another folder.
        folder.encode(CODE_PAGE)
    except UnicodeEncodeError:
        # The bundle's own folder is the one to move (runtime\php\ext inside it is plain letters).
        die(f"the server cannot start in {ROOT}: Windows gives PHP this folder's path in the language set for programs "
            "that are not Unicode, which has no letters for some in it. Move the OpenDMTQ folder to one whose path has "
            "plain letters, such as C:\\OpenDMTQ, and start it there")


def php_ini_bytes(values, found):
    """php.ini as its file holds it. PHP on Windows loads its extensions with the ANSI functions (LoadLibraryA), which
    read extension_dir's bytes in the system's code page, not in UTF-8: a folder with Korean letters, such as a user
    folder C:\\Users\\홍길동, written in UTF-8 names a folder that is not there, and not one extension loads. PHP opens
    php.ini itself and its other paths through Unicode, so only that line matters; everything else in the file is plain
    letters, which read alike in every code page, so the file is written in the system's code page whole."""
    check_code_page(found["phpext"])
    # The time zone comes from .env: a letter the code page lacks there becomes a question mark, which PHP takes for a
    # zone it does not know (UTC, with a line in the log), rather than stopping the start.
    return php_ini(values, found).encode(CODE_PAGE, "replace")


def write_configs(values, found, logs=None):
    """Apache's configuration and the admin pages' part of it in the run folder, and on Windows PHP's php.ini; logs: the
    logs' settings when the caller read them already (the watch), else read now."""
    make_folders()
    if WINDOWS and found.get("phpext"):
        # Bytes, in the code page PHP reads its folder of extensions in (php_ini_bytes), made before the file is opened:
        # a start stopped there leaves no empty php.ini behind.
        data = php_ini_bytes(values, found)
        with open(os.path.join(RUN, "php.ini"), "wb") as f:
            f.write(data)
    with open(os.path.join(RUN, "admin.conf"), "w", encoding="utf-8") as f:
        f.write(admin_conf(values))
    conf = os.path.join(RUN, "httpd.conf")
    # The logs as LOG_FORMAT and LOG_LEVEL say now (after php.ini, which the reader's PHP takes on Windows), kept for the
    # running server's watch (WRITTEN_LOGS).
    logs = logs if logs is not None else log_settings(values, found)
    WRITTEN_LOGS[0] = logs
    text = httpd_conf(values, found, logs)
    with open(conf, "w", encoding="utf-8") as f:
        f.write(text)
    return conf


# The logs' settings Apache's configuration was last written with (LOG_FORMAT, LOG_LEVEL), for server.py's watch.
WRITTEN_LOGS = [None]

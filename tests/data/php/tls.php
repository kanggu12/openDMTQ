<?php
/*
 * DB-018 and DB-019: TLS with the owner's own authority and a client certificate, against a server of
 * the run's own that asks for one: tests/data/run.sh starts each backend a second time with the certificates
 * tests/data/php/tls-make.php made (OPENDMTQ_TEST_TLS), MySQL's and MariaDB's account odq_x509 REQUIRE X509, PostgreSQL's
 * odq_x509 by its certificate over TLS only. DB-018: the client's side (every mode, a certificate missing, of another
 * authority, ended, a key that is not its own, an encrypted key and its password); DB-019: the server's certificate (a
 * wrong authority, a wrong name, ended, the system's authorities).
 *
 * Usage: php tests/data/php/tls.php   (OPENDMTQ_TEST_TLS: the files' folder; OPENDMTQ_TEST_TLS_URL: odq_x509 at the
 *        server's IP address; OPENDMTQ_TEST_TLS_ROOT_URL: the server's administrator, for the ended certificate's swap;
 *        OPENDMTQ_TEST_TLS_HOST_NAME: a name of the server that its certificate does not hold. Nothing without them.)
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';

// The run's files and server; SQLite and a server of someone else's have none: nothing to check.
$dir = getenv('OPENDMTQ_TEST_TLS') ?: '';
$url = getenv('OPENDMTQ_TEST_TLS_URL') ?: '';
if ($dir === '' || $url === '' || !is_file("$dir/ca.pem")) {
    finish();
}
$rootUrl = getenv('OPENDMTQ_TEST_TLS_ROOT_URL') ?: '';
$hostName = getenv('OPENDMTQ_TEST_TLS_HOST_NAME') ?: '';
// MySQL and MariaDB answer every refused client certificate with 1045 (login); PostgreSQL says which.
$my = !str_starts_with($url, 'postgres');

/* The URL's options from $options (name => value), as an owner writes them. */
function options(array $options): string
{
    $pairs = [];
    foreach ($options as $k => $v) {
        // A value as the parser takes it (a path keeps its slashes).
        $pairs[] = $k . '=' . str_replace('%2F', '/', rawurlencode($v));
    }
    return $pairs ? '?' . implode('&', $pairs) : '';
}

/*
 * What a connection to $base (the server's URL, else the test's) with these options and this environment comes to:
 * "encrypted" (PostgreSQL: with the client certificate's subject the server saw), "plain", or the refusal's reason
 * (settings: for one the parser refused).
 */
function attempt(array $options, array $env = [], ?string $base = null): string
{
    global $url;
    try {
        $s = OdqDbSettings::parse(['DATABASE_URL' => ($base ?? $url) . options($options)] + $env);
    } catch (OdqDbSettingsError $e) {
        return 'settings:' . $e->why;
    }
    // A short wait: every refusal here is the server's or the files', never the network's.
    $s->connectTimeout = 3;
    $db = OdqDb::open($s, 'opendmtq-test');
    try {
        if ($db->dialect() === 'pgsql') {
            $row = $db->row('SELECT ssl, client_dn FROM pg_stat_ssl WHERE pid = pg_backend_pid()');
            return $row['ssl'] ? 'encrypted' . ((string)$row['client_dn'] !== '' ? ' as ' . $row['client_dn'] : '') : 'plain';
        }
        $cipher = (string)($db->native("SHOW SESSION STATUS LIKE 'Ssl_cipher'")->fetch()['Value'] ?? '');
        return $cipher !== '' ? 'encrypted' : 'plain';
    } catch (OdqDbError $e) {
        return $e->reason !== '' ? $e->reason : $e->kind;
    } finally {
        $db->close();
    }
}

// The client certificate and its key, and with them the owner's authority checking the server's.
$client = ['cert' => "$dir/client.pem", 'key' => "$dir/client.key"];
$verify = ['tls' => 'verify', 'ca' => "$dir/ca.pem"] + $client;

// ---------------------------------------------------------------------------------------------- DB-018 the client's side

// The answer of a connection the server took with the certificate (MySQL's account takes none without one; PostgreSQL
// says the subject it saw): the checks after it that should connect compare with it.
$got = attempt($verify);
check("DB-018 tls=verify with the owner's authority and the client certificate: encrypted, the certificate taken",
    str_starts_with($got, 'encrypted') && ($my || str_contains($got, 'CN=odq_x509')), $got);
check_same('DB-018 tls=on with the client certificate: encrypted', $my ? 'encrypted' : $got, attempt(['tls' => 'on'] + $client));
check_same('DB-018 no tls= with a client certificate: on (encrypted, never plain)', $my ? 'encrypted' : $got, attempt($client));
check_same('DB-018 tls=off with a client certificate: refused before anything', 'settings:url_cert', attempt(['tls' => 'off'] + $client));
// The account's server takes it over TLS only, and only with a certificate.
check_same('DB-018 tls=off without a certificate: the server takes no plain connection of that account',
    $my ? 'login' : 'tls_needed', attempt(['tls' => 'off']));
check_same('DB-018 a client certificate required and missing', $my ? 'login' : 'client_cert_needed', attempt(['tls' => 'on']));
// A certificate the server refuses ends the encrypted handshake: PostgreSQL's alert says why, MySQL and MariaDB break
// it off (mysqlnd says 2006, OpenSSL that the handshake was shut down).
check_same('DB-018 a client certificate of another authority: refused by the server', 'client_cert_refused',
    attempt(['tls' => 'on', 'cert' => "$dir/other-client.pem", 'key' => "$dir/other-client.key"]));
check_same('DB-018 an ended client certificate: refused by the server', 'client_cert_refused',
    attempt(['tls' => 'on', 'cert' => "$dir/client-expired.pem", 'key' => "$dir/client-expired.key"]));
// The same refusal when nothing of it arrives but the cut connection (the reset overtakes the alert on a busy computer): the
// server behind a listener that cuts the first connection there, as no server does it every time.
foreach ($my ? ['mysql' => 'client_cert_refused', 'mysql-plain' => 'no_tls'] : ['pgsql' => 'client_cert_refused'] as $server => $want) {
    $port = 19410 + random_int(0, 80);
    [$cuts, $pipes] = odq_test_spawn(__DIR__ . '/process.php', ['cuts', (string)$port, $server, '30']);
    // Its word that it listens.
    fgets($pipes[1]);
    $there = preg_replace('#@[^/]+#', "@127.0.0.1:$port", $url, 1);
    check_same('DB-018 ' . ($want === 'no_tls' ? 'a server without TLS, with a client certificate given: said so'
        : 'a refused client certificate whose alert is lost: refused all the same'), $want, attempt(['tls' => 'on'] + $client, [], $there));
    proc_terminate($cuts);
    proc_close($cuts);
}
check_same('DB-018 a key that is not the certificate\'s: said before the server is asked', 'client_cert',
    attempt(['tls' => 'on', 'cert' => "$dir/client.pem", 'key' => "$dir/client-other.key"]));
check_same('DB-018 a certificate file that holds no certificate', 'client_cert',
    attempt(['tls' => 'on', 'cert' => "$dir/client.key", 'key' => "$dir/client.key"]));
check_same('DB-018 a certificate file that is not there', 'client_cert',
    attempt(['tls' => 'on', 'cert' => "$dir/no-such.pem", 'key' => "$dir/client.key"]));
// The key under a password: from its variable and from its file; refused without it or with another.
$password = trim((string)file_get_contents("$dir/key-password.txt"));
$encrypted = ['cert' => "$dir/client.pem", 'key' => "$dir/client-encrypted.key"];
check_same("DB-018 an encrypted key with its password from DATABASE_KEY_PASSWORD", $my ? 'encrypted' : $got,
    attempt(['tls' => 'verify', 'ca' => "$dir/ca.pem"] + $encrypted, ['DATABASE_KEY_PASSWORD' => $password]));
check_same('DB-018 and from DATABASE_KEY_PASSWORD_FILE', $my ? 'encrypted' : $got,
    attempt(['tls' => 'on'] + $encrypted, ['DATABASE_KEY_PASSWORD_FILE' => "$dir/key-password.txt"]));
check_same('DB-018 an encrypted key without its password: said before the server is asked', 'client_cert',
    attempt(['tls' => 'on'] + $encrypted));
check_same('DB-018 an encrypted key with a wrong password', 'client_cert',
    attempt(['tls' => 'on'] + $encrypted, ['DATABASE_KEY_PASSWORD' => 'not-the-password']));
// The key's copy (an encrypted key; PostgreSQL's key file of 0644) is gone once the connection is made.
$copies = glob(rtrim(sys_get_temp_dir(), '/') . '/opendmtq-keys-*/key-*.pem') ?: [];
check('DB-018 no copy of a key is left behind', !$copies, implode(', ', $copies));

// ---------------------------------------------------------------------------------------------- DB-019 the server's side

check_same('DB-019 tls=verify against another authority: the server\'s certificate', 'certificate',
    attempt(['tls' => 'verify', 'ca' => "$dir/other-ca.pem"] + $client));
check_same('DB-019 tls=verify with no authority of the owner\'s: the system\'s know none of the test\'s', 'certificate',
    attempt(['tls' => 'verify'] + $client));
check_same('DB-019 tls=verify against an authority whose certificate has ended', 'certificate',
    attempt(['tls' => 'verify', 'ca' => "$dir/ca-expired.pem"] + $client));
if ($hostName !== '') {
    // The certificate names only the servers' IP addresses: the host's name is a wrong one.
    $byName = preg_replace('#@[^/:]+#', '@' . $hostName, $url, 1);
    check_same('DB-019 tls=verify under a name the certificate does not hold', 'certificate', attempt($verify, [], $byName));
    check_same('DB-019 tls=on under that name: not checked, taken', $my ? 'encrypted' : $got, attempt(['tls' => 'on'] + $client, [], $byName));
}
if ($rootUrl !== '') {
    // The server's certificate swapped for one that has ended (the same key), the server told to read it again.
    $admin = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => $rootUrl])->forTool(), 'opendmtq-test');
    $reload = function () use ($admin, $my) {
        // Each server's way to read its certificate again: MySQL's, MariaDB's, PostgreSQL's (a signal: its new
        // connections have it a moment later).
        if (!$my) {
            $admin->native('SELECT pg_reload_conf()')->all();
            usleep(500000);
        } elseif ($admin->dialect() === 'mariadb') {
            $admin->native('FLUSH SSL');
        } else {
            $admin->native('ALTER INSTANCE RELOAD TLS');
        }
    };
    /* $from's certificate as the servers' server.pem: a new file (the folder is the run's; its files may be root's). */
    $put = function (string $from) use ($dir) {
        @unlink("$dir/server.pem");
        copy("$dir/$from", "$dir/server.pem");
    };
    $put('server-expired.pem');
    try {
        if ($admin->dialect() === 'mysql') {
            // MySQL checks its own certificate's dates when it loads one (3888): it never serves an ended one, and
            // keeps the one it has.
            $kind = 'loaded';
            try {
                $reload();
            } catch (OdqDbError $e) {
                $kind = $e->driverCode === 3888 ? 'refused' : $e->getMessage();
            }
            check_same('DB-019 MySQL refuses to load an ended certificate of its own', 'refused', $kind);
            check_same('DB-019 and keeps serving the valid one', $got, attempt($verify));
        } else {
            $reload();
            check_same('DB-019 tls=verify against a server whose certificate has ended', 'certificate', attempt($verify));
            check_same('DB-019 tls=on against it: not checked, taken', $my ? 'encrypted' : $got, attempt(['tls' => 'on'] + $client));
        }
    } finally {
        // The valid one back, whatever the checks did.
        $put('server-valid.pem');
        $reload();
        $admin->close();
    }
    check_same('DB-019 and with its certificate back, verify takes it again', $got, attempt($verify));
}

finish();

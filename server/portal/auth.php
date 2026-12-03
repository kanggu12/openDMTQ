<?php
/* The site's sign-in: who a browser is signed in as, the gate of every page with content, signing in and out, and the
   limit on wrong passwords.
   Accounts are made on the admin pages' Accounts page; nobody makes their own. Apart from lib.php so that the game's own
   window (/score, server/game/pages/score.php) can be put behind it too without loading the portal's pages into it. */

// Where everything is: the game server's settings, which every part of the server shares.
require_once __DIR__ . '/../game/src/config.php';
// The database, through the data layer (site_db()): the request's one handle.
require_once __DIR__ . '/site_db.php';
// A player's ban (site_ban()).
require_once __DIR__ . '/../game/src/player.php';

// Cookie that marks a browser as signed in to the site (30 days): when it ends, whose account it is, and a signature
// over both and the account's password as kept, so that a new password, or the account switched off or deleted, ends it.
const DL_COOKIE = 'opendmtq_dl';
const DL_DAYS = 30;
// Rounds of the stand-in check for an ID that is not there: as many as the admin pages give a password (ACCOUNT_ROUNDS).
const SITE_ROUNDS = 120000;

/* True when this visit came over HTTPS (the edge proxy says so, and entrypoint.sh passes that on to PHP). */
function visit_is_https(): bool
{
    return ($_SERVER['HTTPS'] ?? '') === 'on';
}

/* Key that signs the cookie: from the server's own secret (ServerKey site_cookie: 64 hex digits, as download.key held it,
   which the migrations took in), so that a cookie seen on the network (plain HTTP) lets nobody test password guesses
   offline, and nobody without the server's database can make one. Made with the database by the migrations; where a
   database lacks it, by the first request that needs it, once: every copy of the site takes the one that stayed, so that
   a cookie one made, another takes. Empty while the database cannot give one: then nobody can be signed in. */
function dl_key(): string
{
    static $key = null;
    if ($key === null) {
        $secret = trim((string)server_key('site_cookie', fn() => bin2hex(random_bytes(32))));
        $key = $secret !== '' ? hash_hmac('sha256', 'opendmtq-site', $secret, true) : '';
    }
    return $key;
}

/* An account by its ID, whatever the letter case: ['name', 'pass', 'off', 'admin', 'guid', 'signed_out_at'] as the admin
   pages keep it (their Accounts page makes them; nobody makes their own), or null. signed_out_at: the moment its owner
   pressed Sign out everywhere else on MY PAGE (null before), sign-ins made before which no longer count. */
function site_account(string $name): ?array
{
    // The owner's account, from .env (the admin pages write its ID and password, as this table keeps one, into the
    // database: the server's owner key). Whatever the table holds: no account may have the owner's ID.
    $owner = site_owner();
    if ($owner !== null && strcasecmp($owner['name'], $name) === 0) {
        return $owner;
    }
    $db = site_db();
    if (!$db || !preg_match('/^[A-Za-z0-9._-]{3,20}$/', $name)) {
        return null;
    }
    // With its admin rights (guesses at such an account's password count for the whole server, dl_attempt_begin()
    // below), the game player it is linked to and the moment from which its sign-ins count. Every column is there: the
    // start's migrations give a table from before the link or before Sign out everywhere else the columns it lacked
    // (server/schema/schema.json).
    try {
        $row = $db->row('SELECT name, pass, off, admin, admin_until, guid, signed_out_at FROM SiteUser WHERE name = :name', [':name' => $name]);
        return $row === null ? null : ['admin' => account_rights($row) ? 1 : 0] + $row;
    } catch (OdqDbError $e) {
        // No table to read (a database the start has not prepared): no accounts, and why in the log.
        site_db_error('the site cannot read its accounts', $e);
        return null;
    }
}

/* Whether an account's row has admin rights now: those that a sign-in service's rules gave end a while after the person's last
   sign-in through it (admin_until; null for rights that the Accounts page gave), as the admin pages take them. */
function account_rights(array $row): bool
{
    return !empty($row['admin']) && (!isset($row['admin_until']) || (int)$row['admin_until'] > time());
}

/* The owner's account as the admin pages wrote it into the database (the server's owner key: {"name", "pass"}, the ID and
   the password as account_hash() keeps one; owner.pass beside the database before 0.12.0, which the migrations took in),
   with admin rights and on; null when there is none. Read once per request, the same on every copy of the site: a new
   password the Server page gives the owner signs in everywhere at once, and the old one nowhere. */
function site_owner(): ?array
{
    static $owner = false;
    if ($owner === false) {
        $owner = null;
        $kept = json_decode((string)server_key('owner'), true);
        if (is_array($kept) && is_string($kept['name'] ?? null) && is_string($kept['pass'] ?? null)
                && preg_match('/^[A-Za-z0-9._-]{1,40}$/', $kept['name']) && strpos($kept['pass'], 'pbkdf2_sha256$') === 0) {
            $owner = ['name' => $kept['name'], 'pass' => $kept['pass'], 'off' => 0, 'admin' => 1, 'guid' => null,
                      'signed_out_at' => owner_signed_out_at()];
        }
    }
    return $owner;
}

/* Whether an ID is the owner's, in any letter case: as the admin pages wrote it with the password (site_owner()) or, as none
   is kept while no password is set or the admin pages have not started on this database yet, as the server was told it
   (ADMIN_USER, "admin" unless set). No account may take it: it would be in the way of the owner's own sign-in. */
function is_owner_id(string $name): bool
{
    $owner = site_owner();
    // The process's own environment first, then Apache's, as the other settings are read.
    $told = trim((string)(getenv('ADMIN_USER', true) ?: getenv('ADMIN_USER'))) ?: 'admin';
    return strcasecmp($told, $name) === 0 || ($owner !== null && strcasecmp($owner['name'], $name) === 0);
}

/* The moment the owner's sign-ins count from (Sign out everywhere else), or null when the owner never pressed it: the
   owner's account has no row in the accounts' table to keep it in (it lives in .env), so it is a key of the server's own
   (owner_signed_out_at: the Unix time), which the admin pages read too, for the owner's sign-ins there. Read afresh each
   time: this request may have just written it. */
function owner_signed_out_at(): ?int
{
    $at = trim((string)server_key('owner_signed_out_at'));
    return ctype_digit($at) ? (int)$at : null;
}

/* When this browser's sign-in was made, from its cookie's end (dl_cookie() makes it DL_DAYS from then): null without one. */
function dl_signed_in_at(): ?int
{
    $c = (string)($_COOKIE[DL_COOKIE] ?? '');
    return preg_match('/^(\d{10})\./', $c, $m) ? (int)$m[1] - DL_DAYS * 86400 : null;
}

/* Whether $password is the one kept as $stored: PBKDF2-SHA256, as the admin pages write it (account_hash()). */
function site_pass_ok(string $stored, string $password): bool
{
    $p = explode('$', $stored);
    if (count($p) !== 4 || $p[0] !== 'pbkdf2_sha256' || !ctype_digit($p[1]) || (int)$p[1] < 1000 || (int)$p[1] > 5000000
        || !ctype_xdigit($p[2]) || strlen($p[2]) % 2 !== 0 || strlen($p[3]) !== 64) {
        return false;
    }
    return hash_equals($p[3], hash_pbkdf2('sha256', $password, (string)hex2bin($p[2]), (int)$p[1], 64));
}

/* The account an ID and a password are right for, as site_account() gives it, whether it is on or switched off, or null.
   As slow for an ID that is not there as for one that is, so that the time taken does not tell which IDs there are. */
function site_password_row(string $name, string $password): ?array
{
    $row = site_account($name);
    $ok = site_pass_ok($row ? (string)$row['pass'] : 'pbkdf2_sha256$' . SITE_ROUNDS . '$' . str_repeat('0', 32) . '$' . str_repeat('0', 64), $password);
    return $row && $ok ? $row : null;
}

/* The account an ID and a password sign in as (its ID as kept), or null: the password right and the account on. */
function site_check(string $name, string $password): ?string
{
    $row = site_password_row($name, $password);
    return $row && !$row['off'] && dl_key() !== '' ? (string)$row['name'] : null;
}

/*
 * The ban of the game player an account is linked to (the Accounts page links one), while it lasts: ['reason', 'since',
 * 'until', 'by'] as the admin pages keep it (src/player.php odq_ban_of()), or null. A banned player's accounts do not sign
 * in to the site, nor to the PC client, and a browser signed in to one is signed out at its next page.
 */
function site_ban(?array $row): ?array
{
    if (!$row || ($row['guid'] ?? null) === null) {
        return null;
    }
    $db = site_db();
    return $db ? odq_ban_of((int)$row['guid'], $db) : null;
}

/* The words of a ban on the sign-in page: the owner's reason, with its end when it has one, in the page's language. */
function site_ban_words(array $ban): string
{
    $reason = trim(preg_replace('/\s+/u', ' ', $ban['reason']) ?? '');
    if ($ban['until'] === null) {
        return t('signin.banned', ['reason' => $reason]);
    }
    // Its end written as every other date of the site and the admin pages (2026-12-01 11:34), in either language.
    return t('signin.banned_until', ['reason' => $reason, 'when' => date('Y-m-d H:i', $ban['until'])]);
}

/* The cookie's signature: when it ends, whose it is, and the account's password as kept. */
function dl_mac(string $expires, string $name, string $pass): string
{
    return hash_hmac('sha256', "$expires|$name|$pass", dl_key());
}

/* The account this browser is signed in as, or null: a cookie that has not run out, of an account that is there and on,
   signed with its password as it is now, made since the account's Sign out everywhere else. Worked out once per page;
   $again works it out anew (MY PAGE, after a change that made this browser's cookie again). */
function site_user(bool $again = false): ?string
{
    static $who = false;
    if ($who === false || $again) {
        $who = null;
        $c = (string)($_COOKIE[DL_COOKIE] ?? '');
        // The ID in hex, of the lengths an ID may have: 3 to 20 for an account, 1 to 40 for the owner's (site_owner()).
        if (dl_key() !== '' && preg_match('/^(\d{10})\.((?:[0-9a-f]{2}){1,40})\.([0-9a-f]{64})$/', $c, $m) && (int)$m[1] >= time()) {
            $row = site_account((string)hex2bin($m[2]));
            // When this sign-in was made: the cookie's end less its days. One made before Sign out everywhere else was
            // pressed for the account no longer counts.
            $made = (int)$m[1] - DL_DAYS * 86400;
            $since = $row && $row['signed_out_at'] !== null ? (int)$row['signed_out_at'] : 0;
            // A banned player's account is signed out, as one switched off is.
            if ($row && !$row['off'] && $made >= $since && hash_equals(dl_mac($m[1], (string)$row['name'], (string)$row['pass']), $m[3])
                    && site_ban($row) === null) {
                $who = (string)$row['name'];
            }
        }
    }
    return $who;
}

/* The game player the signed-in account is (the owner linked them on the Accounts page), or null. */
function site_me(): ?int
{
    $who = site_user();
    $row = $who !== null ? site_account($who) : null;
    return $row && $row['guid'] !== null ? (int)$row['guid'] : null;
}

/* True when this browser may see the site and download: signed in to an account. */
function dl_signed_in(): bool
{
    return site_user() !== null;
}

/* The site's pages are for those signed in: anyone else goes to the sign-in page, which brings them back to the page
   they asked for. What a page's own script asks for ($json) answers 403 instead. Open without it:
   the sign-in page and its language switch, the licenses, the page for addresses that lead nowhere, the health check,
   and the game's own paths, which are not the site's. Call before any output. */
function require_sign_in(bool $json = false): void
{
    if (dl_signed_in()) {
        return;
    }
    // Neither the refusal nor the way to the sign-in may stay in a cache past signing in.
    header('Cache-Control: no-store');
    if ($json) {
        http_response_code(403);
        exit;
    }
    header('Location: /opendmtq/login.php?next=' . rawurlencode(safe_next((string)($_SERVER['REQUEST_URI'] ?? '/opendmtq/'))), true, 302);
    exit;
}

/* This browser's cookie for the account $name, as the account is now: made again after its password or its ID changed on
   MY PAGE, so that this browser stays signed in while every other one's sign-in ends. $made: the moment it counts as made
   from; when not given, now, or the account's own moment from which sign-ins count when that is later (a Sign out
   everywhere else or an ID's change in this very second set it to the next one): a cookie made before it would not count.
   False when there is no such account. */
function dl_cookie(string $name, ?int $made = null): bool
{
    $row = site_account($name);
    if (!$row) {
        return false;
    }
    // The server's own account keeps its moment as a key of the server's, read afresh: this request may have just written it.
    $owner = site_owner();
    $cut = $owner !== null && strcasecmp($owner['name'], (string)$row['name']) === 0 ? owner_signed_out_at() : $row['signed_out_at'];
    $expires = (string)(($made ?? max(time(), (int)$cut)) + DL_DAYS * 86400);
    setcookie(DL_COOKIE, $expires . '.' . bin2hex((string)$row['name']) . '.' . dl_mac($expires, (string)$row['name'], (string)$row['pass']),
        ['expires' => (int)$expires, 'path' => '/', 'httponly' => true, 'samesite' => 'Lax', 'secure' => visit_is_https()]);
    // The rest of this request reads the new cookie as the browser will send it: MY PAGE's answer shows the account as it is.
    $_COOKIE[DL_COOKIE] = $expires . '.' . bin2hex((string)$row['name']) . '.' . dl_mac($expires, (string)$row['name'], (string)$row['pass']);
    return true;
}

/* Mark this browser as signed in to the account $name (as site_check() gave it), and note when, for the owner's list. */
function dl_sign_in(string $name): void
{
    $row = site_account($name);
    if (!$row || !dl_cookie((string)$row['name'])) {
        return;
    }
    // A database this page cannot write does not stop the sign-in: the cookie is made already.
    $db = site_db();
    try {
        $db?->run('UPDATE SiteUser SET signed_in_at = :at WHERE name = :name', [':at' => time(), ':name' => (string)$row['name']]);
    } catch (OdqDbError $e) {
        // Not even said in the log: the moment is for the owner's list alone, as before.
    }
}

/* Forget the sign-in. */
function dl_sign_out(): void
{
    setcookie(DL_COOKIE, '', ['expires' => 1, 'path' => '/', 'httponly' => true, 'samesite' => 'Lax', 'secure' => visit_is_https()]);
}

/* True when the browser says this request comes from a page of another site, which may not sign anyone in or out: a form
   there would sign a visitor in to an account of its own choosing, or out. Asked of every sign-in and sign-out. */
function from_another_site(): bool
{
    // What a browser says about where the request comes from: only this site's own pages, or the visitor's own typing
    // and bookmarks, are this site.
    $site = $_SERVER['HTTP_SEC_FETCH_SITE'] ?? null;
    if ($site !== null) {
        return $site !== 'same-origin' && $site !== 'none';
    }
    // A browser too old to say that still names the page a form came from (Origin). A request that names neither (the PC
    // client, a script) comes from no other site's page.
    $origin = $_SERVER['HTTP_ORIGIN'] ?? null;
    if ($origin === null) {
        return false;
    }
    // That page's host against the one this request was sent to, ports aside (a proxy in front may leave the port out).
    // A page with no origin of its own ("null") names no host at all.
    $from = strtolower((string)parse_url((string)$origin, PHP_URL_HOST));
    $here = strtolower((string)preg_replace('/:\d+$/', '', (string)($_SERVER['HTTP_HOST'] ?? '')));
    return $from === '' || $from !== $here;
}

/* ---------------------------------------------------------------------- one-time sign-in links

   A link that signs a browser in to an account once, for the minute after it was made: the PC client asks for one for
   its own sign-in (client.php?link: My page on the site), the admin API for its token's admin (POST /site/link), and the
   browser opens login.php?once=<token>. Kept in the database (OneTimeLink), where the admin pages write theirs too
   (tools/opendmtq_tools/admin/site_links.py): a row a link under the SHA-256 of its token (the token itself is written
   nowhere), with its account, where it leads and its end; taken by deleting the row in the transaction that reads it, so
   that the same link opened twice, on any copy of the site, signs in once. */

// How long a link works after it was made (seconds): the launcher opens the browser with it at once.
const ONCE_LIFE = 60;

/* A new link for the account $name, to go on to $next (a page of this site) once it has signed in: its token, or null
   when it cannot be kept (a database that takes no write now). The links that ran out go first. */
function once_issue(string $name, string $next): ?string
{
    $db = site_db();
    if ($db === null) {
        return null;
    }
    // 32 random bytes, in the letters an address keeps as they are (base64url without its padding): 43 of them.
    $token = rtrim(strtr(base64_encode(random_bytes(32)), '+/', '-_'), '=');
    try {
        $db->run('DELETE FROM OneTimeLink WHERE expires < :now', [':now' => time()]);
        $db->run('INSERT INTO OneTimeLink (hash, account, next, expires) VALUES (:h, :a, :n, :e)',
            [':h' => hash('sha256', $token), ':a' => $name, ':n' => safe_next($next), ':e' => time() + ONCE_LIFE]);
    } catch (OdqDbError $e) {
        site_db_error('the site cannot keep a one-time link', $e);
        return null;
    }
    return $token;
}

/* The link of $token, taken once: ['account', 'next'], or null (no such link, used already, or run out). */
function once_take(string $token): ?array
{
    $db = site_db();
    if (!preg_match('/^[A-Za-z0-9_-]{43}$/', $token) || $db === null) {
        return null;
    }
    $hash = hash('sha256', $token);
    try {
        // Read and deleted in one transaction: of two takings at once, the one whose delete took the row gets it.
        $link = $db->write('', function (OdqDb $db) use ($hash): ?array {
            $row = $db->row('SELECT account, next, expires FROM OneTimeLink WHERE hash = :h', [':h' => $hash]);
            if ($row === null) {
                return null;
            }
            $db->run('DELETE FROM OneTimeLink WHERE hash = :h', [':h' => $hash]);
            return $db->changes() === 1 ? $row : null;
        });
    } catch (OdqDbError $e) {
        site_db_error('the site cannot take a one-time link', $e);
        return null;
    }
    if ($link === null || (int)$link['expires'] < time()) {
        return null;
    }
    return ['account' => (string)$link['account'], 'next' => safe_next((string)($link['next'] ?? '/opendmtq/'))];
}

/* ---------------------------------------------------------------------- wrong passwords

   How many guesses a sign-in takes: the sign-in page's (login.php) and the PC client's (client.php) alike, beside the
   accounts they are guesses at. Counted in the database (SignInTry, the site's door: the admin pages count theirs at
   doors of their own), so that every copy of the site counts the same guesses: two replicas let no more through than
   one. */

// The site's door in the server's record of refused sign-ins, and how long a refusal counts (seconds).
const DL_DOOR = 'site';
const DL_WINDOW = 600;
// Failures in ten minutes: from one address, and at accounts with admin rights from all addresses together (as many as
// the admin pages' own sign-in allows through the server: OVERALL in tools/opendmtq_tools/admin/auth.py).
const DL_PER_ADDRESS = 10;
const DL_ADMIN_OVERALL = 30;

/* Sign-in attempts, for the account named $name: at most DL_PER_ADDRESS failures in ten minutes from one address (the
   edge proxy passes each visitor's own), and every failure waits a second (login.php). For the whole server, a limit on
   the accounts with admin rights alone: they open the admin pages too, whose own sign-in holds guesses from everywhere
   together to DL_ADMIN_OVERALL, and this sign-in must not be the way around that. No such limit on the other accounts:
   the whole site is behind this sign-in, and it would let anyone lock every player out.

   An attempt takes its place in the count before the password is compared, in one write transaction under the door's
   own guard, so that attempts sent at the same moment (to any copy of the site) cannot all pass the check before any is
   counted; a right password gives the place back (dl_attempt_succeeded()). Returns the attempt's id, or null when this
   address, or the account's admin rights, is throttled. */
function dl_attempt_begin(string $name = ''): ?string
{
    // The address as the record keeps one (an IPv6 address fits; anything longer is cut, never refused).
    $ip = substr((string)($_SERVER['REMOTE_ADDR'] ?? '?'), 0, 64);
    $id = bin2hex(random_bytes(8));
    // Whether the name typed is an account with admin rights, switched off or not: a guess at its password is one all the same.
    $row = site_account($name);
    $admin = $row !== null && !empty($row['admin']);
    $db = site_db();
    if ($db === null) {
        // Nowhere to count (no database: then no account to check either): let it through, as before the throttle.
        return $id;
    }
    try {
        $granted = $db->write('sign-in-try:' . DL_DOOR, function (OdqDb $db) use ($ip, $id, $admin): bool {
            $now = time();
            // The refusals of the last ten minutes count (a refusal made 600 seconds ago no longer does); older ones go.
            $since = $now - DL_WINDOW + 1;
            $db->run('DELETE FROM SignInTry WHERE door = :door AND at < :since', [':door' => DL_DOOR, ':since' => $since]);
            $mine = (int)$db->value('SELECT COUNT(*) FROM SignInTry WHERE door = :door AND address = :ip AND at >= :since',
                [':door' => DL_DOOR, ':ip' => $ip, ':since' => $since]);
            if ($mine >= DL_PER_ADDRESS) {
                return false;
            }
            // The failures at accounts with admin rights, from anywhere.
            if ($admin && (int)$db->value('SELECT COUNT(*) FROM SignInTry WHERE door = :door AND at_admin = 1 AND at >= :since',
                    [':door' => DL_DOOR, ':since' => $since]) >= DL_ADMIN_OVERALL) {
                return false;
            }
            $db->run('INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES (:door, :ip, :id, :admin, :now)',
                [':door' => DL_DOOR, ':ip' => $ip, ':id' => $id, ':admin' => $admin ? 1 : 0, ':now' => $now]);
            return true;
        });
    } catch (OdqDbError $e) {
        // A database that cannot count now (read-only, another writer past the wait): let it through, as before when the
        // count's file could not be used.
        site_db_error('the site cannot count a sign-in attempt', $e);
        return $id;
    }
    if (!$granted) {
        // Refused before the password is compared: counted as such (opendmtq_refusals_total), whichever form it came from
        // (the sign-in page, the PC client, MY PAGE's changes); the sign-in's own figure says throttled too.
        OdqMetrics::refusal('throttle');
        return null;
    }
    return $id;
}

/* The password was right: the attempt is not a failure. */
function dl_attempt_succeeded(string $id): void
{
    try {
        site_db()?->run('DELETE FROM SignInTry WHERE door = :door AND attempt = :id', [':door' => DL_DOOR, ':id' => $id]);
    } catch (OdqDbError $e) {
        // Left counted: it runs out with the others, in ten minutes.
    }
}

/* Whether signing in can work at all: the accounts can be read and the server's secret is there. Otherwise the sign-in
   page says so, instead of calling a right password wrong. */
function site_sign_in_works(): bool
{
    $db = site_db();
    if ($db === null || dl_key() === '') {
        return false;
    }
    // The accounts' table read once: a database without it (or one that stopped answering) checks no password.
    try {
        $db->value('SELECT COUNT(*) FROM SiteUser');
        return true;
    } catch (OdqDbError $e) {
        return false;
    }
}

/* A local path to return to after signing in; anything else goes home. */
function safe_next(string $next): string
{
    return (preg_match('#^/(?!/)[A-Za-z0-9/_.?=&%-]*$#', $next)) ? $next : '/opendmtq/';
}

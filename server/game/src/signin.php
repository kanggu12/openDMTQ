<?php
/*
 * Whose game a call comes from. What the game carries per sign-in, as it really sends it: the platform's login hands the
 * phone an access token (platform.php), the game's own login (user.loginV2) takes it and hands back the key the game signs
 * with (SECRET_KEY), and every request after it carries Fp, MD5 of that key and the request's body (before its login the
 * game signs with an empty key). The server hands each sign-in a key of its own and keeps it (SignIn, with the access token
 * as its SHA-256 and the player), so that a signature tells which player's game made a request:
 *
 *   - the game's login takes only an access token the platform's login handed out for the account it names;
 *   - a request with a call that spends or earns a player's currency, or changes what the player has or shows (a chart's
 *     start, a save, the shop, the items equipped, the name, the transfer code's two calls: odq_signed_call()), is taken
 *     only signed with the key of a sign-in of the very player that call names;
 *   - a save earns MAX POINT and experience only for the play its sign-in started last (game.getPreviewPlayInfo's
 *     game_token, which the save sends back), and only once.
 *
 * What the server cannot tell apart: the platform's login trusts the phone's device id, so whoever has a phone's device id
 * signs in as its player; and a player's own game, or anyone who reads its requests (the game speaks plain HTTP), can send
 * results and purchases for that player that no play made. Each account keeps its newest sign-ins (OPENDMTQ_SIGN_INS):
 * a phone signs in at every start of the game.
 */

require_once __DIR__ . '/config.php';
require_once __DIR__ . '/db.php';

// The sign-ins an account keeps, its newest: more phones of one player, and a game left open while others start.
const OPENDMTQ_SIGN_INS = 8;

// The table of the sign-ins, as SQLite's start step made it before the schema (bin/setup-db.php, which runs it on every
// SQLite database at its start: odq_sign_in_table()). Every other database has it from the schema (server/schema), and no
// request makes a table. access: the SHA-256 of the access token, in hex; key: the key the game login handed
// out for it (null before); guid: the player that login gave; play_*: the play the game started last.
const OPENDMTQ_SIGN_IN_TABLE = [
    // odq:sqlite: SQLite's start step alone.
    'CREATE TABLE IF NOT EXISTS SignIn (access TEXT PRIMARY KEY, puid TEXT NOT NULL, at INTEGER NOT NULL, key TEXT, guid INTEGER,
     play_token TEXT, play_pattern INTEGER, play_at INTEGER)',
    // odq:sqlite: its indexes, by the account and by the player.
    'CREATE INDEX IF NOT EXISTS SignIn_puid ON SignIn (puid, at)',
    // odq:sqlite
    'CREATE INDEX IF NOT EXISTS SignIn_guid ON SignIn (guid)',
];

/* Makes the sign-ins' table where it is not, on SQLite's start step's own handle: true when it is there. */
function odq_sign_in_table(SQLite3 $db): bool
{
    foreach (OPENDMTQ_SIGN_IN_TABLE as $sql) {
        if (!@$db->exec($sql)) {
            return false;
        }
    }
    return true;
}

/*
 * Notes the access token the platform's login hands out for the account $puid, in the caller's transaction on $db; the
 * account's sign-ins before its newest OPENDMTQ_SIGN_INS go. Throws (OdqDbError) when the database does not take it: no
 * token is handed out that the game's login would refuse.
 */
function odq_sign_in_note(OdqDb $db, string $puid, string $access): void
{
    // Kept as its SHA-256: the database never holds a token that signs in.
    $db->run('INSERT INTO SignIn (access, puid, at) VALUES (:a, :p, :now)', [':a' => hash('sha256', $access), ':p' => $puid, ':now' => time()]);
    // The account's older sign-ins, past its newest ones (this one among them). The newest are read through a table of
    // their own (keep): MySQL and MariaDB take no LIMIT inside IN, nor a DELETE whose subquery reads the table it deletes
    // from; SQLite reads it the same.
    $db->run('DELETE FROM SignIn WHERE puid = :p AND access NOT IN (SELECT access FROM
              (SELECT access FROM SignIn WHERE puid = :p ORDER BY at DESC, rowid DESC LIMIT ' . OPENDMTQ_SIGN_INS . ') AS keep)', [':p' => $puid]);
}

/* True when the platform's login handed out the access token $access for the account $puid (the game's login takes no
   other). */
function odq_sign_in_known(string $access, string $puid): bool
{
    // A database that cannot say knows no sign-in.
    $rows = odq_try_rows(odq_db(), 'SELECT 1 FROM SignIn WHERE access = :a AND puid = :p', [':a' => hash('sha256', $access), ':p' => $puid]);
    return (bool)$rows;
}

/*
 * The game's login of the access token $access (one the platform's login handed out) as player $guid: the key the game is
 * to sign with, made at its first login and the same at each login after it with that token (the game logs in twice at its
 * start, with the same token); null when the database does not take it, or the platform's login did not hand the token out.
 * Two logins with one token at the same moment hand out one key: the first written stays, and each reads back what was
 * written, so that neither reply's key is one the server no longer has.
 */
function odq_sign_in_key(string $access, int $guid): ?string
{
    $db = odq_db();
    // A key of its own for this sign-in, 32 hex characters, random: written only where the sign-in has none yet (an empty
    // one counts as none), in the same statement that looks, so that no other login can write between the look and the
    // write. No read comes before it: a read still open holds this handle's view of the database from its start, and the
    // write then fails at once ("database is locked") whenever another phone's sign-in wrote meanwhile, where it would
    // wait its turn (eight phones signing in at once lost some of their sign-ins). On the network databases a write of its
    // own transaction (the layer's), counted as SQLite counts it: the row it matched.
    $written = odq_try_run($db, "UPDATE SignIn SET key = COALESCE(NULLIF(key, ''), :k), guid = :g WHERE access = :a",
        [':k' => bin2hex(random_bytes(16)), ':g' => $guid, ':a' => hash('sha256', $access)]);
    // Not taken, or no such sign-in (gone since the look the login made: the account's newest ones are kept).
    if (!$written || $db->changes() !== 1) {
        return null;
    }
    // The key the sign-in holds now: this login's, or the one another login wrote first. All of it read at once (the
    // layer's rows()), so that no read stays open before the request's next write, as the rule above has it.
    $row = (odq_try_rows($db, 'SELECT key FROM SignIn WHERE access = :a', [':a' => hash('sha256', $access)]) ?? [])[0] ?? null;
    return $row && is_string($row['key']) && $row['key'] !== '' ? $row['key'] : null;
}

// The calls of a player's that the game's signature guards besides the shop's and the saves': a chart's start, which takes
// its price; the items the player equips; the transfer code's two calls, the one that shows the player's code and the one
// that moves the phone's account onto a code's player; the name the player picks.
const OPENDMTQ_SIGNED_CALLS = ['game.getpreviewplayinfo', 'game.setslotitem', 'user.getconnectuuid', 'user.setconnectuuid', 'user.setnickname'];

/*
 * The calls the game's signature guards (a request with one of them is refused whole without it, rpc.php): a chart's start;
 * a save and its log; every call of the shop; the items equipped; the transfer code's calls; the player's name. Each names
 * its player first, and is taken only signed with the key of a sign-in of that player (the game signs every request after
 * its login).
 */
function odq_signed_call(string $method): bool
{
    return in_array($method, OPENDMTQ_SIGNED_CALLS, true) || strpos($method, 'game.saveplayresult') === 0 || strpos($method, 'shop.') === 0;
}

/* The request's body and its signature (the Fp header), as rpc.php gave them to odq_signed_by_own_game(): [body, given]. */
function odq_request_signature(?string $body = null, ?string $given = null): array
{
    static $kept = ['', ''];
    if ($body !== null) {
        $kept = [$body, (string)$given];
    }
    return $kept;
}

/*
 * The sign-in of player $guid whose key signed $body with $given (MD5 of the key and the body, in hex, as the game signs):
 * its access (the SHA-256 the platform's login noted), or null for none.
 */
function odq_signing_sign_in(int $guid, string $body, string $given): ?string
{
    if ($guid <= 0 || $given === '') {
        return null;
    }
    // At most the account's newest eight, by the index on the player (SignIn_guid), read whole before the request's writes
    // (a read left open holds this handle's view of the database). A database that cannot say signs for nobody.
    $found = null;
    foreach (odq_try_rows(odq_db(), 'SELECT access, key FROM SignIn WHERE guid = :g AND key IS NOT NULL', [':g' => $guid]) ?? [] as $row) {
        // Compared in constant time; the first that signed it.
        if ($found === null && hash_equals(md5($row['key'] . $body), $given)) {
            $found = (string)$row['access'];
        }
    }
    return $found;
}

/*
 * True when this request was signed by a sign-in of player $guid, whatever its calls (the live view takes a player's state
 * from that player's own game alone, live.php): the sign-in odq_signed_by_own_game() found for a guarded call, or else the
 * request's signature checked against the player's sign-ins, once per player and request.
 */
function odq_request_signed_by(int $guid): bool
{
    // What a request was found to be signed by, by player and by the request's body and signature (one process may answer
    // more than one request, as a test does).
    static $seen = [];
    $sign_in = odq_request_sign_in();
    if ($sign_in !== null) {
        return $sign_in['guid'] === $guid;
    }
    [$body, $given] = odq_request_signature();
    $which = $guid . ' ' . md5($body) . ' ' . $given;
    if (!array_key_exists($which, $seen)) {
        $seen[$which] = odq_signing_sign_in($guid, $body, $given) !== null;
    }
    return $seen[$which];
}

/* The sign-in that signed this request, ['access', 'guid'], when one did (odq_signed_by_own_game() found it); else null. */
function odq_request_sign_in(?array $found = null, bool $set = false): ?array
{
    static $sign_in = null;
    if ($set) {
        $sign_in = $found;
    }
    return $sign_in;
}

/*
 * True when the request $body, with its signature $given (the Fp header), may run its calls $calls: none of them is one the
 * signature guards for a player (a guarded call that names nobody, id 0 or none, changes nobody's state and runs as any
 * call does), or each such call names one player, one of whose sign-ins' keys signed the body. Notes the sign-in that
 * signed it for the request (odq_request_sign_in()).
 */
function odq_signed_by_own_game(string $body, $calls, string $given): bool
{
    odq_request_sign_in(null, true);
    // Kept for the checks a call may make later of whose game signed it (odq_request_signed_by()).
    odq_request_signature($body, $given);
    if (!is_array($calls)) {
        return true;
    }
    // The players the guarded calls name, as the handlers read them (odq_intval()).
    $players = [];
    foreach ($calls as $call) {
        $method = is_array($call) && isset($call['method']) && is_string($call['method']) ? ltrim(strtolower($call['method']), '\\') : '';
        $params = is_array($call) && is_array($call['params'] ?? null) ? array_values($call['params']) : [];
        $guid = odq_intval($params[0] ?? null);
        if ($method !== '' && odq_signed_call($method) && $guid > 0) {
            $players[$guid] = true;
        }
    }
    if (!$players) {
        return true;
    }
    // One signature for the whole request, from one sign-in: a request of the game's names one player.
    if (count($players) !== 1 || $given === '') {
        return false;
    }
    $guid = array_key_first($players);
    // The game's signature: MD5 of the key of one of the player's sign-ins and the body.
    $access = odq_signing_sign_in($guid, $body, $given);
    if ($access === null) {
        return false;
    }
    odq_request_sign_in(['access' => $access, 'guid' => $guid], true);
    return true;
}

/*
 * A play started by this request's sign-in (game.getPreviewPlayInfo) for player $guid on chart $pattern (0: a start that pays
 * for no save): its token, new and random, which the game sends back with the play's save, kept with the sign-in until a save
 * pays for it. A sign-in starts one play at a time: a new start takes the place of the last. In the caller's transaction where
 * one is handed in ($db), which then keeps nothing when this is not kept.
 */
function odq_play_start(int $guid, int $pattern, ?OdqDb $db = null): string
{
    // 36 hex characters, as the official server's tokens were.
    $token = bin2hex(random_bytes(18));
    $sign_in = odq_request_sign_in();
    if ($sign_in !== null && $sign_in['guid'] === $guid) {
        $values = [':t' => $token, ':p' => $pattern, ':now' => time(), ':a' => $sign_in['access']];
        if ($db !== null) {
            $db->run('UPDATE SignIn SET play_token = :t, play_pattern = :p, play_at = :now WHERE access = :a', $values);
        } else {
            // On its own, a start the database did not take leaves its save earning nothing, never the reply refused.
            odq_try_run(odq_db(), 'UPDATE SignIn SET play_token = :t, play_pattern = :p, play_at = :now WHERE access = :a', $values);
        }
    }
    return $token;
}

// Seconds in which a START on the same chart is the play that is on, asked for again: the game waits a minute for an answer that was
// lost on the way, then offers to try again, which sends the same request. A play that was saved, failed, left or begun over in them is
// over (odq_play_over(), odq_play_left()), and the next START is another.
const OPENDMTQ_START_AGAIN = 120;

/* In the caller's transaction: the token of the play on chart $pattern this request's sign-in started moments ago and is still at, or null for none. */
function odq_play_again(OdqDb $db, int $guid, int $pattern): ?string
{
    $sign_in = odq_request_sign_in();
    $row = $sign_in === null || $sign_in['guid'] !== $guid ? null
        : $db->row('SELECT play_token, play_at FROM SignIn WHERE access = :a AND play_token IS NOT NULL AND play_pattern = :p', [':a' => $sign_in['access'], ':p' => $pattern]);
    return $row && (int)$row['play_at'] > time() - OPENDMTQ_START_AGAIN ? (string)$row['play_token'] : null;
}

/* The play of this token failed or was given up: a START on its chart is a new one. The token stays, as no other play has begun. */
function odq_play_over(int $guid, $token): void
{
    $sign_in = odq_request_sign_in();
    if ($sign_in !== null && $sign_in['guid'] === $guid && is_string($token) && $token !== '') {
        odq_try_run(odq_db(), 'UPDATE SignIn SET play_at = 0 WHERE access = :a AND play_token = :t', [':a' => $sign_in['access'], ':t' => $token]);
    }
}

/*
 * The player's game asks for the balance alone: it is in a menu again, or the player said yes to what RESTART of the pause's and
 * GAME OVER's window costs, and START follows. A play of theirs that is on is over with that. START itself asks for the balance in
 * the same request, also when it is sent again. Only a play that can have cost something is written about.
 */
function odq_play_left(int $guid): void
{
    [$body, $given] = odq_request_signature();
    if ($guid <= 0 || $given === '' || stripos($body, 'game.getPreviewPlayInfo') !== false) {
        return;
    }
    foreach (odq_try_rows(odq_db(), 'SELECT access, key, play_pattern FROM SignIn WHERE guid = :g AND play_token IS NOT NULL AND play_at > :since',
        [':g' => $guid, ':since' => time() - OPENDMTQ_START_AGAIN]) ?? [] as $row) {
        // Of the phone that asks, not of another one of theirs.
        $chart = (int)$row['play_pattern'];
        if (hash_equals(md5($row['key'] . $body), $given) && (isset(odq_own_prices()[$chart]) || isset(odq_set_prices()[$chart]))) {
            odq_try_run(odq_db(), 'UPDATE SignIn SET play_at = 0 WHERE access = :a', [':a' => $row['access']]);
        }
    }
}

/*
 * In the caller's transaction on $db: true when the save of player $guid on chart $pattern with the token $token is of the
 * play this request's sign-in started last, and that play is not paid for yet; it is paid then (its token taken), so a
 * second save of it earns nothing.
 */
function odq_play_take(OdqDb $db, int $guid, int $pattern, $token): bool
{
    $sign_in = odq_request_sign_in();
    if ($sign_in === null || $sign_in['guid'] !== $guid || !is_string($token) || $token === '') {
        return false;
    }
    // A database that does not take it throws (OdqDbError): the save's transaction keeps nothing then, and is offered again.
    $db->run('UPDATE SignIn SET play_token = NULL WHERE access = :a AND play_token = :t AND play_pattern = :p',
        [':a' => $sign_in['access'], ':t' => $token, ':p' => $pattern]);
    // The one save that took the token; another of the same play finds none (MySQL counts the rows matched, as SQLite).
    return $db->changes() === 1;
}

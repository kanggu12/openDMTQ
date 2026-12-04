<?php
/*
 * The kind of device each account plays on, for the owner's Accounts page: its list of the players an account can be
 * linked to names each with its device and its last play, where every new player is NewUser. Noted at each platform login
 * (platform.php) from the login's User-Agent, in the login's own transaction; the newest kind of an account is kept.
 */

require_once __DIR__ . '/db.php';

// The table: one row per account (its puid), the kind of device it last signed in from and when. Every database has it from
// the schema (server/schema; on SQLite its first version adds it where an older start did not make it), and no request
// makes a table: this is the statement SQLite's platform login ran before the schema, which the schema's
// SQLite form keeps word for word (tests/data/php/schema.php compares the two).
// odq:sqlite: never run by the server now.
const OPENDMTQ_DEVICE_TABLE = 'CREATE TABLE IF NOT EXISTS PlayerDevice (puid TEXT PRIMARY KEY, kind TEXT NOT NULL, at INTEGER NOT NULL)';

/*
 * The kind of device a login's User-Agent names: "pc" for the player for Windows (its own agent names OpenDMTQ's build),
 * "android" for a phone's or a tablet's game (Android's HTTP clients), '' for anything else (the server's own check, a
 * script), which is not noted.
 */
function odq_device_kind(string $agent): string
{
    if (strpos($agent, 'OpenDMTQ Build/') !== false) {
        return 'pc';
    }
    return preg_match('/Android|Dalvik|okhttp|UnityPlayer/i', $agent) ? 'android' : '';
}

/*
 * Notes the kind of device the account $puid signs in from ($agent: the login's User-Agent), in the caller's transaction
 * on $db. Nothing for an agent that names no kind; a database that does not take it leaves the login as it is (the list
 * then shows no device for the account until its next start): a statement the transaction may lose (the layer's soft(),
 * which keeps the rest of it on PostgreSQL too).
 */
function odq_device_note(OdqDb $db, string $puid, string $agent): void
{
    $kind = odq_device_kind($agent);
    if ($kind === '') {
        return;
    }
    // What the app can show stays as its last sign-in to the game said it: the game's login, which comes next, says it anew.
    $db->soft('INSERT INTO PlayerDevice (puid, kind, at) VALUES (:p, :k, :now) ON CONFLICT (puid) DO UPDATE SET kind = excluded.kind, at = excluded.at',
        [':p' => $puid, ':k' => $kind, ':now' => time()]);
}

/*
 * Notes which of the server's words the app of the account $puid can show ($app: the number in the address it asks,
 * odq_app()), at the game's own login (user.php): for the owner's Game page, which says how many players have an app that
 * shows locks and mails. Written only when it changed; never in the way of the login.
 */
function odq_device_app(string $puid, int $app): void
{
    // Looked at first: it hardly ever changes, and a write that changes nothing waits for the other writers all the same.
    $kept = (odq_try_rows(odq_db(), 'SELECT app FROM PlayerDevice WHERE puid = :p', [':p' => $puid]) ?? [])[0] ?? null;
    if ($kept !== null && (int)$kept['app'] !== $app) {
        odq_try_run(odq_db(), 'UPDATE PlayerDevice SET app = :a WHERE puid = :p', [':a' => $app, ':p' => $puid]);
    }
}

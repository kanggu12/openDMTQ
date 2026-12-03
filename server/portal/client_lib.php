<?php
/* What client.php (the PC client's requests) works out from the database: the code of a sign-in through a service's own page,
   the link of a signed-in account to the PC's game player at the launcher's first PLAY, and a player's latest plays and best
   records with their places. Loaded by
   client.php after lib.php; never a page of its own (server/apache/site.conf). */

// How many of each list the launcher's PLAY page shows: a few, the rest is on the player's page.
const CLIENT_RECORDS = 5;

/* What a browser's sign-in through a service left for the launcher that began it, taken with the code the browser brought:
   ['account', 'provider'], or null (no such code, used, more than a minute old, or a $verifier that is not the one the
   sign-in was begun for). The admin service keeps it (ShownOnce, by the SHA-256 of the code); the first try takes it, right or
   wrong, so that a code seen on its way can be tried against no second verifier. */
function client_code_take(string $code, string $verifier): ?array
{
    $db = site_db();
    if ($db === null || !preg_match('/^[A-Za-z0-9_-]{16,128}$/', $code) || !preg_match('/^[A-Za-z0-9._~-]{43,128}$/', $verifier)) {
        return null;
    }
    $hash = hash('sha256', $code);
    try {
        $kept = $db->write('', function (OdqDb $db) use ($hash): ?array {
            $row = $db->row("SELECT value, expires FROM ShownOnce WHERE token_hash = :h AND kind = 'sso_launcher'", [':h' => $hash]);
            if ($row === null) {
                return null;
            }
            // Of two takings at once, the one whose delete took the row has it.
            $db->run('DELETE FROM ShownOnce WHERE token_hash = :h', [':h' => $hash]);
            return $db->changes() === 1 ? $row : null;
        });
    } catch (OdqDbError $e) {
        site_db_error('the site cannot take a sign-in code', $e);
        return null;
    }
    $value = $kept !== null && (int)$kept['expires'] >= time() ? json_decode((string)$kept['value'], true) : null;
    if (!is_array($value) || !is_string($value['account'] ?? null)) {
        return null;
    }
    // The pair's public half, as the launcher made it (RFC 7636's S256): base64url without its padding.
    $half = rtrim(strtr(base64_encode(hash('sha256', $verifier, true)), '+/', '-_'), '=');
    return hash_equals((string)($value['challenge'] ?? ''), $half) ? ['account' => $value['account'], 'provider' => (string)($value['provider'] ?? '')] : null;
}

/* The signed-in account $who linked to the game player who plays by $device on this server, at the PC client's first
   PLAY: $device is the id the PC's game signs in by (its platform login's udid), which makes whoever holds it that player
   in the game. Linked only when the account has no player and that player has no account either; never the owner's
   account (kept in .env, linked to no player) or a banned player's. One statement makes the link and checks both, so
   that two launchers at once never link one player twice. ['linked' => true, 'now' => true when this call made it,
   'player' => ['id', 'name']] for an account that has its player; ['linked' => false, 'why' => 'none' (no player plays by
   that id yet), 'taken' (another account has that player), 'owner' or 'banned']; null when the database cannot be
   written. A link made goes in the admin pages' log of changes, as MY PAGE's changes do. */
function client_claim(string $who, string $device): ?array
{
    // The change log's line, as MY PAGE has it.
    require_once __DIR__ . '/me_lib.php';
    $owner = site_owner();
    if ($owner !== null && strcasecmp($owner['name'], $who) === 0) {
        return ['linked' => false, 'why' => 'owner'];
    }
    $db = site_db();
    if ($db === null) {
        return null;
    }
    // The player of a name, as the site names one: a new player's blank nickname as its number.
    $named = function (int $guid) use ($db): array {
        $row = rows($db, 'SELECT nickname FROM Member WHERE CAST(guid AS INTEGER) = :g ORDER BY (id = :g) DESC, id ASC LIMIT 1',
            [':g' => $guid])[0] ?? [];
        return ['id' => $guid, 'name' => player_name(['nickname' => $row['nickname'] ?? '', 'id' => $guid])];
    };
    $mine = rows($db, 'SELECT guid FROM SiteUser WHERE name = :name', [':name' => $who])[0] ?? null;
    if ($mine === null) {
        // Not an account of the table (it went a moment ago): nothing to link.
        return ['linked' => false, 'why' => 'none'];
    }
    if ($mine['guid'] !== null) {
        // Linked already, by the owner or an earlier PLAY: as it is.
        return ['linked' => true, 'now' => false, 'player' => $named((int)$mine['guid'])];
    }
    // The player the game of this id signs in as, as its platform login finds the account (the first row of the id), a
    // player of the server's (never the server's own check account); an id of no form a phone or a PC gives is nobody's.
    $found = preg_match('/^[A-Za-z0-9_-]{1,64}$/', $device) ? rows($db,
        'SELECT CAST(guid AS INTEGER) AS guid FROM Member WHERE udid = :u AND udid IS NOT :check AND guid IS NOT NULL ORDER BY rowid LIMIT 1',
        [':u' => $device, ':check' => CHECK_UDID])[0] ?? null : null;
    if ($found === null || (int)$found['guid'] <= 0) {
        return ['linked' => false, 'why' => 'none'];
    }
    $guid = (int)$found['guid'];
    if (odq_ban_of($guid, $db) !== null) {
        // Linked, the account would be refused as the player is: the owner links one by hand on the Accounts page.
        return ['linked' => false, 'why' => 'banned'];
    }
    // One statement makes the link and checks both, under the player's own guard ('player:<guid>', which the admin pages'
    // link of a player takes too): on a network database two launchers' claims of one player at once wait for each other
    // there, as SQLite's one writer made them, and the second finds the player taken. The account's own table is read
    // through a derived table (MySQL and MariaDB refuse an UPDATE that reads its own table otherwise); SQLite reads it the
    // same.
    try {
        $made = $db->write('player:' . $guid, function (OdqDb $db) use ($guid, $who): int {
            $db->run('UPDATE SiteUser SET guid = :g WHERE name = :name AND guid IS NULL
                       AND NOT EXISTS (SELECT 1 FROM (SELECT guid FROM SiteUser WHERE guid = :g) AS linked)', [':g' => $guid, ':name' => $who]);
            return $db->changes();
        });
    } catch (OdqDbError $e) {
        site_db_error('the launcher could not link an account to its player', $e);
        return null;
    }
    if ($made === 1) {
        $player = $named($guid);
        me_note('site:claim', $who . ' > ' . $player['name'], $who);
        return ['linked' => true, 'now' => true, 'player' => $player];
    }
    // Not made: the account got its player meanwhile (another launcher's PLAY), or that player has an account.
    $mine = rows($db, 'SELECT guid FROM SiteUser WHERE name = :name', [':name' => $who])[0] ?? null;
    return $mine !== null && $mine['guid'] !== null ? ['linked' => true, 'now' => false, 'player' => $named((int)$mine['guid'])]
        : ['linked' => false, 'why' => 'taken'];
}

/* A player's latest plays and best records as the PC client shows them, CLIENT_RECORDS of each: the chart (its song's
   title and its name in the game's words), the score, the grade, whether the keyboard played it, and the player's place
   on that chart's leaderboard (as song.php ranks it: by score, then accuracy, then the older account) out of how many
   have a record there; a play also when it was and whether it set a record, a best when it was set (null for records
   older than the play log). */
function client_records(OdqDb $db, int $me): array
{
    $charts = charts();
    $songs = songs_by_id();
    // The chart as a list names it; a chart the song list has no more stays by its number.
    $chart = function (int $pid) use ($charts, $songs): array {
        [$sid, $line, $diff, $sig] = $charts[$pid] ?? [0, 0, 0, 0];
        $song = $songs[$sid] ?? null;
        return ['chart' => $pid, 'title' => $song ? song_title($song) : null,
            'chart_name' => $song ? chart_label($line, $diff, $sig) : null];
    };
    // Each chart's place once, from the player's best there: [place, how many have a record].
    $places = [];
    $place = function (int $pid) use ($db, $me, &$places): array {
        if (!isset($places[$pid])) {
            $mine = rows($db, 'SELECT score, judgement FROM Play WHERE user_id = :me AND pattern_id = :pid', [':me' => $me, ':pid' => $pid])[0] ?? null;
            $all = rows($db, "SELECT COUNT(*) AS n FROM Play p JOIN (" . PLAYER_ROWS . ") m ON m.guid = p.user_id WHERE p.pattern_id = :pid",
                [':check' => CHECK_UDID, ':pid' => $pid])[0]['n'] ?? 0;
            $ahead = $mine === null ? null : rows($db,
                "SELECT COUNT(*) AS n FROM Play p JOIN (" . PLAYER_ROWS . ") m ON m.guid = p.user_id
                  WHERE p.pattern_id = :pid AND (p.score > :score OR (p.score = :score AND p.judgement > :j)
                        OR (p.score = :score AND p.judgement = :j AND p.user_id < :me))",
                [':check' => CHECK_UDID, ':pid' => $pid, ':score' => (int)$mine['score'], ':j' => (int)$mine['judgement'], ':me' => $me])[0]['n'] ?? 0;
            $places[$pid] = [$ahead === null ? null : (int)$ahead + 1, (int)$all];
        }
        return $places[$pid];
    };
    $recent = [];
    if (has_playlog($db)) {
        foreach (rows($db, 'SELECT * FROM PlayLog WHERE user_id = :me ORDER BY played_at DESC, id DESC LIMIT ' . CLIENT_RECORDS, [':me' => $me]) as $r) {
            [$rank, $of] = $place((int)$r['pattern_id']);
            $recent[] = $chart((int)$r['pattern_id']) + ['score' => (int)$r['score'], 'grade' => (string)$r['grade'],
                'keys' => !empty($r['keys']), 'new_record' => (bool)$r['is_record'], 'at' => (int)$r['played_at'],
                'rank' => $rank, 'players' => $of];
        }
    }
    // When each best was set: the newest play that set a record on its chart.
    $set_at = [];
    if (has_playlog($db)) {
        foreach (rows($db, 'SELECT pattern_id, MAX(played_at) AS at FROM PlayLog WHERE user_id = :me AND is_record = 1 GROUP BY pattern_id', [':me' => $me]) as $r) {
            $set_at[(int)$r['pattern_id']] = (int)$r['at'];
        }
    }
    $best = [];
    foreach (rows($db, 'SELECT ' . play_columns() . ' FROM Play WHERE user_id = :me ORDER BY score DESC, pattern_id ASC LIMIT ' . CLIENT_RECORDS, [':me' => $me]) as $r) {
        [$rank, $of] = $place((int)$r['pattern_id']);
        $best[] = $chart((int)$r['pattern_id']) + ['score' => (int)$r['score'], 'grade' => (string)$r['grade'],
            'keys' => !empty($r['keys']), 'all_combo' => ($r['isAllCombo'] ?? 'N') === 'Y',
            'perfect_play' => ($r['isPerfectPlay'] ?? 'N') === 'Y', 'set_at' => $set_at[(int)$r['pattern_id']] ?? null,
            'rank' => $rank, 'players' => $of];
    }
    return ['recent' => $recent, 'best' => $best];
}

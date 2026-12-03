<?php
/*
 * The site's lists as its library works them out (portal/lib.php, ranking_lib.php, me_lib.php, live_lib.php, auth.php), on
 * the database tests/site/seed.php filled, printed as one JSON object: what tests/site/run.php compares between SQLite and
 * each network database (and, with OPENDMTQ_SITE_TREE, between this code and an earlier release's on the same SQLite
 * file). Only what does not move with the clock is printed: values, ranks, counts, the rows' own times.
 *
 * Usage: DATABASE_URL=... OPENDMTQ_STATE=<folder> OPENDMTQ_RUN=<folder> php tests/site/lists.php
 *   OPENDMTQ_SITE_TREE  another tree's server/ to load the site from (an earlier release's checkout), else this one's
 */

// The tree whose site is asked: this repository's, or the one named.
$tree = rtrim(getenv('OPENDMTQ_SITE_TREE') ?: dirname(__DIR__, 2), '/');
// An earlier release's site reads the SQLite file OPENDMTQ_DB names; this one DATABASE_URL (the same file on SQLite).
require $tree . '/server/portal/lib.php';
require_once $tree . '/server/portal/me_lib.php';

// Every warning is a failure of the run: the site must leave none in a server's log.
$warned = [];
set_error_handler(function (int $level, string $message, string $file = '', int $line = 0) use (&$warned): bool {
    if (error_reporting() & $level) {
        $warned[] = "$message ($file:$line)";
    }
    return true;
});

$db = db();
// The live view's window as the seed's players on air have it now: players 1, 2 and 5 uploading, none ended. An earlier
// release's site reads who is on air from these files; this one from the database (LiveSwitch.stream_at), noted now as
// an upload notes it.
foreach ([1, 2, 5] as $guid) {
    @mkdir(LIVE_DIR . "/$guid", 0777, true);
    file_put_contents(LIVE_DIR . "/$guid/stream.json", json_encode(['next' => 2, 'last_seq' => 1, 'target' => 2, 'disc_seq' => 0,
        'ended' => false, 'updated' => time(), 'segs' => [], 'rec' => 0]));
    if (function_exists('live_stream_note')) {
        live_stream_note($guid, time());
    }
}

$out = ['database' => $db !== null];
// The players and their figures, the boards of the rankings, the months.
$guids = [1, 2, 3, 4, 5, 6, 7, 9, 11, 12];
$out['player_count'] = player_count($db);
$out['players'] = players($db);
$out['top_players'] = top_players($db, 8);
foreach ($guids as $g) {
    $out["player_figures $g"] = player_figures($db, $g);
}
$totals = play_totals($db);
ksort($totals);
$out['play_totals'] = $totals;
$keys = keys_bests($db);
ksort($keys);
$out['keys_bests'] = $keys;
$out['month_keys this'] = month_keys($db, odq_month_start(), PHP_INT_MAX, [1, 2, 3, 4, 11]);
$out['month_keys last'] = month_keys($db, odq_month_start(1), odq_month_start(), [1, 2, 3, 4, 6, 11]);
$out['month_keys before'] = month_keys($db, odq_month_start(2), odq_month_start(1), [1, 2]);
$out['month_players this'] = month_players($db, odq_month_start(), PHP_INT_MAX);
$out['month_players last, 3'] = month_players($db, odq_month_start(1), odq_month_start(), 3);
$out['past_months'] = past_months($db);
// The home page's newest records, each with the player's best before it.
$out['recent_records'] = rows($db, recent_records_sql(), [':shown' => 8, ':check' => CHECK_UDID]);
// One row per player, as every list joins them (sorted here: the statement itself orders nothing).
$picked = rows($db, PLAYER_ROWS, [':check' => CHECK_UDID]);
usort($picked, fn($a, $b) => $a['guid'] <=> $b['guid']);
$out['player_rows'] = $picked;
$out['has_playlog'] = has_playlog($db);
// MY PAGE's lists, a page at a time, and where the player stands.
foreach ([1, 2, 4, 7] as $g) {
    $out["me_plays $g"] = me_plays($db, $g, 1);
    $out["me_records $g"] = me_records($db, $g, 1);
    $out["me_ranks $g"] = me_ranks($db, $g);
    $out["me_broadcasts $g"] = me_broadcasts($db, $g);
}
$out['me_plays 1, page past the last'] = me_plays($db, 1, 9);
// The PC client's lists of a player (client.php?records), when this tree has them in their library.
if (is_file($tree . '/server/portal/client_lib.php')) {
    require_once $tree . '/server/portal/client_lib.php';
    foreach ([1, 2, 4] as $g) {
        $out["client_records $g"] = client_records($db, $g);
    }
}
// Accounts by their ID in any letter case, and the owner's absence (no owner set in these tests).
foreach (['Ann', 'ann', 'ANN', 'bob', 'carol', 'dave', 'nobody', 'eve', 'gina', 'hugo'] as $name) {
    $out["site_account $name"] = site_account($name);
}
// The live view: the player of a phone's device ids (a second phone's, the check account's, nobody's), the settings,
// who is on air (the banned player never), and their names and songs.
foreach ([['dev-1'], ['dev-8'], ['dev-8', 'dev-1'], [OPENDMTQ_CHECK_UDID], ['dev-10'], ['dev-2', 'dev-3'], ['nobody']] as $ids) {
    $out['live_player ' . implode(',', $ids)] = live_player($db, $ids);
}
$out['live_settings'] = live_settings();
$on = live_on_air($db);
ksort($on);
$out['live_on_air'] = $on;
$out['live_now'] = live_now($db);
// A player's ban as the site reads it (the banned one, one whose ban ended, one never banned).
foreach ([5, 6, 1] as $g) {
    $out["ban $g"] = site_ban(['guid' => $g]);
}
$out['warnings'] = $warned;

echo json_encode($out, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT), "\n";

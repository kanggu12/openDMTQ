<?php
/*
 * The crowd's checks (tests/game/crowd.py's JSON line on standard input, A.4's checks) against the server's own database,
 * whichever it is, through the data layer: inside the running server (tests/game/protocol.sh with CROWD set).
 *
 *   - every phone signed in and saved every play, nothing refused (tries made again are counted, not failures);
 *   - one account per device id, the two phones of one player on one account; the crowd's numbers unique and without
 *     gaps, one after another;
 *   - every save kept with its log row, and every play paid once: each account's MAX POINT exactly the start plus 150 a
 *     play of its phones, its experience 10 a play, each save's reply saying 150 and 10;
 *   - each account's sign-ins its newest 8 at most;
 *   - with what crowd_goals.php wrote: every account's quests counted and done exactly once each, their gifts and the mail's given
 *     once, the song that opens after four plays open and noted once (two phones of one player save and open at the same moment);
 *   - the numbers: logins', lists' and saves' median and 95th percentile, the wall time.
 *
 * Usage: php tests/game/crowd_check.php <start MAX POINT> <start experience> [crowd.py's output file; else standard input]
 */

// The server's own code: the image's, or a host install's (OPENDMTQ_APP names its server/ folder).
$app = getenv('OPENDMTQ_APP') ?: '/opt/opendmtq';
require_once "$app/game/src/db.php";
[$start_mpoint, $start_exp] = [(int)($argv[1] ?? 0), (int)($argv[2] ?? 0)];

// One line per check, as protocol.py prints them; the count of failures decides the exit status.
$failures = 0;
function check(string $name, bool $ok, string $detail = ''): void
{
    global $failures;
    if (!$ok) {
        $failures++;
    }
    echo ($ok ? 'PASS ' : 'FAIL ') . $name . ($detail !== '' && !$ok ? " | $detail" : '') . "\n";
}

/* The $p-th percentile of $values (0 to 100), in milliseconds, 0 for none. */
function percentile(array $values, float $p): int
{
    if (!$values) {
        return 0;
    }
    sort($values);
    return (int)round(1000 * $values[(int)min(count($values) - 1, floor($p / 100 * count($values)))]);
}

// crowd.py's line: from its file when one is named (protocol.sh hands the script itself on standard input), else read here.
$run = json_decode((string)(isset($argv[3]) ? file_get_contents($argv[3]) : stream_get_contents(STDIN)), true);
$phones = $run['phones'] ?? [];
$plays = (int)($run['plays'] ?? 0);
$db = OdqDb::main();
$dialect = $db->dialect();

// Every phone through, nothing refused.
$errors = array_merge(...array_map(fn($p) => array_map(fn($e) => "{$p['udid']}: $e", $p['errors'] ?? ['no answer']), $phones ?: [[]]));
$saves = array_sum(array_map(fn($p) => count($p['saves'] ?? []), $phones));
check("GAME-302 [$dialect] every phone of the crowd signed in and saved every play", $phones && !$errors && $saves === count($phones) * $plays,
    count($phones) . " phones, $saves saves, " . implode('; ', array_slice($errors, 0, 3)));

// One account per device id; the crowd's numbers one after another.
$udids = array_values(array_unique(array_column($phones, 'udid')));
$accounts = $db->rows("SELECT id, guid, puid, udid FROM Member WHERE udid LIKE 'crowd-phone-%' ORDER BY id");
$ids = array_map('intval', array_column($accounts, 'id'));
$by_udid = array_count_values(array_column($accounts, 'udid'));
check("GAME-302 [$dialect] one account per device id, numbered one after another without a gap",
    count($accounts) === count($udids) && max($by_udid ?: [0]) === 1 && $ids && $ids === range($ids[0], $ids[0] + count($ids) - 1)
    && array_column($accounts, 'guid') === array_map('strval', $ids),
    json_encode([count($accounts), count($udids), $ids]));
// The two phones of one player on one account.
$guid_of = [];
foreach ($phones as $p) {
    $guid_of[$p['udid']][] = $p['guid'];
}
check("GAME-302 [$dialect] the two phones of one player sign in as the one account",
    count(array_filter($guid_of, fn($g) => count(array_unique($g)) !== 1)) === 0, json_encode(array_slice($guid_of, 0, 3)));

// Every save kept with its log row; every play paid once, each save's reply saying what it earned.
$paid = [];
$earned_right = true;
foreach ($phones as $p) {
    foreach ($p['saves'] ?? [] as $s) {
        $paid[$p['guid']] = ($paid[$p['guid']] ?? 0) + 1;
        $earned_right = $earned_right && $s['mpoint'] === 150 && $s['exp'] === 10;
    }
}
$logged = (int)$db->value("SELECT COUNT(*) FROM PlayLog WHERE user_id IN (SELECT CAST(guid AS INTEGER) FROM Member WHERE udid LIKE 'crowd-phone-%')");
check("GAME-302 [$dialect] every save is kept with its log row", $logged === $saves, "$logged logged, $saves saved");
$wrong = [];
foreach ($paid as $guid => $n) {
    $s = $db->row('SELECT mpoint, exp FROM PlayerState WHERE guid = :g', [':g' => (int)$guid]);
    if (!$s || (int)$s['mpoint'] !== $start_mpoint + 150 * $n || (int)$s['exp'] !== $start_exp + 10 * $n) {
        $wrong[$guid] = [$s, $n];
    }
}
check("GAME-302 [$dialect] every play paid once: each account's MAX POINT the start plus 150 a play, its experience 10 a play",
    $paid && !$wrong && $earned_right, json_encode(array_slice($wrong, 0, 3, true)));
// Each account's sign-ins its newest 8 at most.
$most = (int)$db->value("SELECT MAX(n) FROM (SELECT COUNT(*) AS n FROM SignIn WHERE puid IN
    (SELECT puid FROM Member WHERE udid LIKE 'crowd-phone-%') GROUP BY puid) AS c");
check("GAME-302 [$dialect] each account keeps its newest sign-ins, 8 at most", $most >= 1 && $most <= 8, (string)$most);

// Quests, the mail and the lock that opens, on a server that has them (crowd_goals.php's, in the order it writes them).
$quests = array_map('intval', array_column($db->rows("SELECT id FROM Quest WHERE is_on = 1 ORDER BY id"), 'id'));
if (count($quests) === 4) {
    [$six, $twelve, $weekly, $combos] = $quests;
    $wrong = [];
    foreach ($paid as $guid => $n) {
        $rows = [];
        foreach ($db->rows('SELECT quest_id, counts, done_at FROM PlayerQuest WHERE guid = :g', [':g' => (int)$guid]) as $row) {
            $rows[(int)$row['quest_id']][] = [$row['done_at'] !== null, (int)(array_values(json_decode($row['counts'], true) ?: [])[0] ?? 0)];
        }
        $done = array_keys(array_filter($rows, static fn (array $of): bool => count($of) === 1 && $of[0][0]));
        $should = array_merge($n >= 6 ? [$six] : [], $n >= 12 ? [$twelve] : [], $n >= 2 ? [$weekly] : []);
        sort($done);
        $told = array_sum(array_map(static fn (array $p): int => (string)$p['guid'] === (string)$guid ? $p['quests'] : 0, $phones));
        $q = (int)$db->value('SELECT qpoint FROM PlayerState WHERE guid = :g', [':g' => (int)$guid]);
        if ($done !== $should || $told !== count($should) || ($rows[$combos] ?? null) !== [[false, $n]]
            || $q !== 100 + 11 + ($n >= 6 ? 7 : 0) + ($n >= 12 ? 5 : 0) + ($n >= 2 ? 3 : 0)) {
            $wrong[$guid] = [$n, $done, $told, $rows[$combos] ?? null, $q];
        }
    }
    check("GAME-327 [$dialect] every quest counted, done and told once, its gift and the mail's given once", $paid && !$wrong, json_encode(array_slice($wrong, 0, 3, true)));
    $open = array_filter($phones, static fn (array $p): bool => count($p['saves']) < 4 || in_array(1, $p['songs'], true));
    $noted = $db->rows("SELECT guid, state, how FROM PlayerOpen WHERE kind = 'song' AND target = 1 AND guid IN (SELECT CAST(guid AS INTEGER) FROM Member WHERE udid LIKE 'crowd-phone-%')");
    check("GAME-327 [$dialect] the song that opens after four plays is open for each and noted once", count($open) === count($phones)
        && count($noted) === count($accounts) && array_unique(array_column($noted, 'how')) === ['rule'], json_encode([count($open), count($noted)]));
}

// The numbers, for the log of the run.
$logins = array_values(array_filter(array_column($phones, 'login_s'), 'is_float'));
$times = array_merge(...array_map(fn($p) => $p['save_s'] ?? [], $phones ?: [[]]));
$again = array_sum(array_column($phones, 'again'));
$lists = array_values(array_filter(array_column($phones, 'list_s'), 'is_float'));
printf("NUMBERS [%s] %d phones, %d plays each, %d locks: logins median %d ms, 95th %d ms; lists median %d ms, 95th %d ms; saves median %d ms, 95th %d ms; wall %.1f s; tried again %d\n",
    $dialect, count($phones), $plays, (int)$db->value('SELECT COUNT(*) FROM PlayLock'), percentile($logins, 50), percentile($logins, 95), percentile($lists, 50), percentile($lists, 95),
    percentile($times, 50), percentile($times, 95),
    (float)($run['wall_s'] ?? 0), $again);

exit($failures ? 1 : 0);

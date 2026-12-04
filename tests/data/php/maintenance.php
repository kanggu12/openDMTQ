<?php
/*
 * DB-047 to DB-049: the clean-ups on the backend under test: a year of plays and purchases kept (the rows a day past it
 * gone, the ones a day inside it kept), what has run out deleted and what has not kept, the jobs and the record of changes
 * kept to their newest, every account's game sign-ins kept to its newest eight (by time, then by row), and nothing more
 * the second time. DB-191: the sign-ins under way at a provider that ran out, and the record of the ones that came back: a
 * month of it, and each provider's newest 1,000. DB-233: the plays an older copy of the server saved after the update, counted
 * once more for the charts they were on, and nothing else.
 *
 * Usage: php tests/data/php/maintenance.php      (OPENDMTQ_TEST_DATABASE_URL: the backend; SQLite without it)
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';
require_once ODQ_REPO . '/server/game/src/data/maintenance.php';

$db = odq_test_db();
OdqMigrate::run($db, ['step0' => false, 'state' => odq_test_dir() . '/none']);
$now = 1795400000;
$year = OdqMaintenance::YEAR;

// DB-047: a year of plays and purchases.
foreach ([$now - $year - 86400, $now - $year + 86400, $now] as $k => $at) {
    $db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, :p, 1, 'A', 1, 0, :t)", [':p' => $k, ':t' => $at]);
    $db->run("INSERT INTO PlayerPurchase (guid, product_id, item_id, currency, price, paid, at) VALUES (1, :p, 1, 'max', 10, 10, :t)", [':p' => $k, ':t' => $at]);
}
// What runs out, one row run out and one not of each.
foreach ([[$now - 1, 'gone'], [$now + 3600, 'kept']] as [$until, $tag]) {
    $db->run('INSERT INTO AdminSession (id_hash, who, made_at, until) VALUES (:h, :w, 0, :u)', [':h' => "s-$tag", ':w' => 'owner', ':u' => $until]);
    $db->run('INSERT INTO OneTimeLink (hash, account, next, expires) VALUES (:h, :a, :n, :e)', [':h' => "l-$tag", ':a' => 'ann', ':n' => '', ':e' => $until]);
    $db->run('INSERT INTO ShownOnce (token_hash, kind, value, expires) VALUES (:h, :k, :v, :e)', [':h' => "o-$tag", ':k' => 'password', ':v' => '"x"', ':e' => $until]);
    $db->run('INSERT INTO Lease (name, holder, until, note) VALUES (:n, :h, :u, NULL)', [':n' => "lease-$tag", ':h' => 'worker', ':u' => $until]);
    $db->run("INSERT INTO SignInFlow (state_hash, provider, door, nonce, verifier, return_url, carry, expires) VALUES (:h, 'p1', 'site', 'n', 'v', 'u', '{}', :e)",
        [':h' => "f-$tag", ':e' => $until]);
}
$db->run("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES ('site', '192.168.1.20', '', 0, :t)", [':t' => $now - 1801]);
$db->run("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES ('site', '192.168.1.20', '', 0, :t)", [':t' => $now - 30]);
// Jobs: 25 ended and one running; the record of changes: 5,003 rows.
for ($i = 1; $i <= 25; $i++) {
    $db->run("INSERT INTO Job (id, kind, state, started, ended, holder) VALUES (:i, 'backup', 'done', :s, :e, 'admin')", [':i' => "job$i", ':s' => $i, ':e' => 100 + $i]);
}
$db->run("INSERT INTO Job (id, kind, state, started, ended, holder) VALUES ('running', 'build', 'running', 1, NULL, 'admin')");
$db->write('', function (OdqDb $d) {
    for ($i = 1; $i <= 5003; $i++) {
        $d->run("INSERT INTO AuditLog (at, what, target, named, who, extra) VALUES (:a, 'x', '', 1, 'owner', NULL)", [':a' => $i]);
    }
});
// The record of sign-ins through two providers: one of them with a line past the month and 1,002 inside it, the other three.
$event = "INSERT INTO SignInEvent (at, provider, door, who, account, outcome, why, address) VALUES (:t, :p, 'site', :w, '', 'wrong', 'nobody', '192.168.1.20')";
$db->write('', function (OdqDb $d) use ($event, $now) {
    $d->run($event, [':t' => $now - OdqMaintenance::PROVIDER_DAYS - 60, ':p' => 'p1', ':w' => 'old']);
    for ($i = 1; $i <= 1002; $i++) {
        $d->run($event, [':t' => $now - 1002 + $i, ':p' => 'p1', ':w' => "w$i"]);
    }
    for ($i = 1; $i <= 3; $i++) {
        $d->run($event, [':t' => $now - 60, ':p' => 'p2', ':w' => "x$i"]);
    }
});
// Sign-ins: account 7 with eleven (six at one time, five at a later one), account 8 with three.
for ($i = 1; $i <= 11; $i++) {
    $db->run('INSERT INTO SignIn (access, puid, at) VALUES (:a, :p, :t)', [':a' => sprintf('a%02d', $i), ':p' => '7', ':t' => $i <= 6 ? 100 : 200]);
}
for ($i = 1; $i <= 3; $i++) {
    $db->run('INSERT INTO SignIn (access, puid, at) VALUES (:a, :p, :t)', [':a' => "b$i", ':p' => '8', ':t' => 100]);
}
// Quests of a day: one left undone for more than a month, one for less, one done long ago; and one done once for good, left undone.
foreach ([[1, 20260901, null, $now - OdqMaintenance::MONTH - 60], [2, 20261120, null, $now - OdqMaintenance::MONTH + 60], [3, 20260901, 900, 900], [4, 0, null, 900]] as [$q, $round, $at, $changed]) {
    $db->run("INSERT INTO PlayerQuest (guid, quest_id, round, counts, done_at, changed_at) VALUES (1, :q, :r, '[1]', :d, :c)", [':q' => $q, ':r' => $round, ':d' => $at, ':c' => $changed]);
}

$done = OdqMaintenance::run($db, $now);
check_same('DB-230 a quest of a round left undone for a month goes; one done, and one for good, stay', [2, 3, 4],
    array_map('intval', array_column($db->rows('SELECT quest_id FROM PlayerQuest ORDER BY quest_id'), 'quest_id')));
check_same('DB-047 the plays a day past the year go, the ones inside it stay', [$now - $year + 86400, $now],
    array_map('intval', array_column($db->rows('SELECT played_at FROM PlayLog ORDER BY played_at'), 'played_at')));
check_same('DB-047 the purchases the same', [$now - $year + 86400, $now],
    array_map('intval', array_column($db->rows('SELECT at FROM PlayerPurchase ORDER BY at'), 'at')));
check_same('DB-048 what has run out goes, what has not stays',
    [['s-kept'], ['l-kept'], ['o-kept'], ['lease-kept']],
    [array_column($db->rows('SELECT id_hash FROM AdminSession'), 'id_hash'), array_column($db->rows('SELECT hash FROM OneTimeLink'), 'hash'),
     array_column($db->rows('SELECT token_hash FROM ShownOnce'), 'token_hash'), array_column($db->rows('SELECT name FROM Lease'), 'name')]);
check_same('DB-048 half an hour of sign-in tries', [$now - 30], array_map('intval', array_column($db->rows('SELECT at FROM SignInTry'), 'at')));
check_same('DB-048 the running job and the newest twenty ended', array_merge(['running'], array_map(fn($i) => "job$i", range(6, 25))),
    array_column($db->rows('SELECT id FROM Job ORDER BY ended IS NULL DESC, ended'), 'id'));
check_same('DB-048 the newest 5,000 changes', [5000, 4, 5003], array_map('intval', array_values($db->row('SELECT COUNT(*) AS n, MIN(at) AS a, MAX(at) AS b FROM AuditLog'))));
check_same('DB-191 a sign-in under way that ran out goes, one that has not stays', ['f-kept'], array_column($db->rows('SELECT state_hash FROM SignInFlow'), 'state_hash'));
check_same("DB-191 a provider's newest 1,000 sign-ins of the month, another's all", ['p1' => [1000, 'w3'], 'p2' => [3, 'x1']],
    array_column(array_map(fn(string $p) => [$p, [(int)$db->value('SELECT COUNT(*) FROM SignInEvent WHERE provider = :p', [':p' => $p]),
        $db->value('SELECT who FROM SignInEvent WHERE provider = :p ORDER BY id LIMIT 1', [':p' => $p])]], ['p1', 'p2']), 1, 0));
check_same("DB-049 an account's newest eight sign-ins, by time and then by row", array_merge(['a04', 'a05', 'a06'], array_map(fn($i) => sprintf('a%02d', $i), range(7, 11))),
    array_column($db->rows("SELECT access FROM SignIn WHERE puid = '7' ORDER BY access"), 'access'));
check_same("DB-049 another account's three kept", 3, (int)$db->value("SELECT COUNT(*) FROM SignIn WHERE puid = '8'"));
check_same('DB-049 what each clean-up deleted', ['plays' => 1, 'purchases' => 1, 'quests left undone' => 1, 'admin sign-ins' => 1, 'one-time links' => 1,
    'values shown once' => 1, 'sign-in tries' => 1, 'provider sign-ins under way' => 1, 'old provider sign-ins' => 1,
    'provider sign-ins' => 2, 'leases' => 1, 'jobs' => 5, 'game sign-ins' => 3, 'changes' => 3], $done);
$again = OdqMaintenance::run($db, $now);
check_same('DB-049 the second time deletes nothing', 0, array_sum($again));

// DB-233: an update at $now - 5000, and a copy of 0.13.0 that went on saving: its plays say nothing of the count (NULL).
$db->run('UPDATE OdqSchema SET applied_at = :t WHERE version = 3', [':t' => $now - 5000]);
$log = fn(int $who, int $chart, string $grade, int $ago, ?int $counted) => $db->run('INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, counted)
    VALUES (:u, :p, 1, :g, 1, 0, :t, :c)', [':u' => $who, ':p' => $chart, ':g' => $grade, ':t' => $now - $ago, ':c' => $counted]);
$best = fn(int $who, int $chart, int $plays, int $clears) => $db->run("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, plays, clears)
    VALUES (:p, :u, 1, 'A', 'N', 'N', 1, :n, :c)", [':p' => $chart, ':u' => $who, ':n' => $plays, ':c' => $clears]);
// Chart 1: two plays before the update; one of the new copy, one no START began there, and one of the old copy.
foreach ([['A', 90000, null], ['F', 80000, null], ['A', 900, 1], ['A', 800, 0], ['B', 700, null]] as [$grade, $ago, $counted]) {
    $log(21, 1, $grade, $ago, $counted);
}
$best(21, 1, 3, 2);
// Chart 2: the old copy's alone, the best among it; one of them failed.
$log(21, 2, 'A', 600, null);
$log(21, 2, 'F', 500, null);
$best(21, 2, 0, 0);
// Chart 3: played more often than the log still knows; another player's chart, saved while the update was counting, which took a while.
$log(21, 3, 'A', 400, null);
$best(21, 3, 40, 30);
$log(22, 1, 'A', 7000, null);
$best(22, 1, 0, 0);
// And what is none of it: plays from before the update, and a chart whose saves no START began.
$log(23, 1, 'A', 90000, null);
$best(23, 1, 5, 1);
$log(23, 2, 'A', 300, 0);
$best(23, 2, 0, 0);
// One whose plays from before are a year old now: they go with this clean-up, and count all the same.
$log(24, 1, 'A', $year + 60, null);
$log(24, 1, 'A', 200, null);
$best(24, 1, 1, 1);
// What every start of SQLite asks first goes by the time, not through a log of a million plays.
preg_match_all("/'(SELECT [^']*played_at >= :from AND counted IS NULL)'/", file_get_contents(ODQ_REPO . '/server/game/src/data/maintenance.php'), $first);
check_same('DB-233 one statement looks for them', 1, count($first[1]));
if (!odq_test_network()) {
    $plan = implode('; ', array_column($db->rows('EXPLAIN QUERY PLAN ' . $first[1][0], [':from' => $now]), 'detail'));
    check('DB-233 SQLite finds them by the time', str_contains($plan, 'PlayLog_time') && !str_contains($plan, 'SCAN'), $plan);
}
$counts = fn() => array_map(fn(array $r) => array_map('intval', array_values($r)), $db->rows('SELECT user_id, pattern_id, plays, clears FROM Play WHERE user_id > 20 ORDER BY user_id, pattern_id'));
$right = [[21, 1, 4, 3], [21, 2, 2, 1], [21, 3, 40, 30], [22, 1, 1, 1], [23, 1, 5, 1], [23, 2, 0, 0], [24, 1, 2, 2]];
$done = OdqMaintenance::run($db, $now);
check_same('DB-233 the plays an older copy saved are counted, and no save that counts for nothing', [$right, 4], [$counts(), $done[OdqMaintenance::COUNTED] ?? 0]);
$stamp = (int)$db->value('SELECT SUM(n) FROM BoardStamp');
$done = OdqMaintenance::run($db, $now);
check_same('DB-233 the same the next day, and the rankings are not worked out again for it', [$right, 0, $stamp],
    [$counts(), $done[OdqMaintenance::COUNTED] ?? 0, (int)$db->value('SELECT SUM(n) FROM BoardStamp')]);

finish();

<?php
/*
 * DB-020 to DB-039: the data layer on the backend under test, each statement's result set against what SQLite gives for
 * the same statement on the same rows (a SQLite file of the test's own, migrated the same way): the types, the rows
 * changed and the ids made, text compared byte for byte and case-free names, NULLs' order, the NULL-safe comparisons,
 * SQLite's integer cast, max and min of two, the save's UPDATE, upserts and insert-if-absent, the hard statements of the
 * design's probes, soft statements, a lost statement on PostgreSQL, time limits, local dates, refusals, the change number,
 * the connection's opening and its loss, TLS and the reasons a connection fails.
 *
 * Usage: php tests/data/php/layer.php      (OPENDMTQ_TEST_DATABASE_URL: the backend; SQLite without it)
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';

// Local dates follow the process's zone: one that is not UTC, as the owner's would be.
date_default_timezone_set('Asia/Seoul');
putenv('TZ=Asia/Seoul');

$db = odq_test_db();
OdqMigrate::run($db, ['step0' => false, 'state' => odq_test_dir() . '/none']);
$lite = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => 'sqlite:' . odq_test_dir() . '/reference.db3'])->forTool(), 'opendmtq-test');
OdqMigrate::run($lite, ['step0' => false, 'state' => odq_test_dir() . '/none']);
$dialect = $db->dialect();

/* The same statement on the backend and on SQLite: their rows must be identical (values and types). */
function same_rows(string $name, string $sql, array $params = []): void
{
    global $db, $lite;
    try {
        $want = $lite->rows($sql, $params);
    } catch (Throwable $e) {
        check($name, false, 'SQLite refused it: ' . $e->getMessage());
        return;
    }
    try {
        $got = $db->rows($sql, $params);
    } catch (Throwable $e) {
        check($name, false, $e->getMessage() . ' | ' . substr($db->sql($sql), 0, 300));
        return;
    }
    check_same($name, $want, $got);
}

/*
 * The same write on both: the rows it changed must be what SQLite says, and for an INSERT into a table whose id the
 * database hands out (its auto id, or the rowid the network databases make explicit) the id too. (SQLite also names the
 * row of a table whose key is an INTEGER PRIMARY KEY given by the code: the code never reads that, insertId() does not.)
 */
function same_write(string $name, string $sql, array $params = []): void
{
    global $db, $lite;
    $lite->run($sql, $params);
    $want = [$lite->changes(), $lite->insertId()];
    try {
        $db->run($sql, $params);
        $got = [$db->changes(), $db->insertId()];
    } catch (Throwable $e) {
        check($name, false, $e->getMessage() . ' | ' . substr($db->sql($sql), 0, 300));
        return;
    }
    $def = preg_match('/^\s*(INSERT|REPLACE)\b/i', $sql) ? OdqSchema::main()->table((string)OdqSql::changedTable($sql)) : null;
    $ids = $def !== null && (!empty($def['rowid']) || in_array('auto', array_column($def['columns'], 'type'), true));
    if (!$ids) {
        $want = $want[0];
        $got = $got[0];
    }
    check_same("$name: rows changed" . ($ids ? ' and the id made' : ''), $want, $got);
}

/* Runs $sql on both handles (setting rows up). */
function both(string $sql, array $params = []): void
{
    global $db, $lite;
    $lite->run($sql, $params);
    $db->run($sql, $params);
}

// ---------------------------------------------------------------------------------------------- DB-020 the connection

check('DB-020 the dialect is told from the server', in_array($dialect, ['sqlite', 'mysql', 'mariadb', 'pgsql'], true), $dialect);
check_same('DB-020 the test names the dialect it runs on', odq_test_dialect(), $dialect);
check('DB-020 the server says its version', $db->serverVersion() !== '', $db->serverVersion());
$lazy = OdqDb::open(odq_test_settings(), 'opendmtq-test');
check_same('DB-020 a handle opens no connection before its first statement', 0, $lazy->connects);
$lazy->value('SELECT 1');
check_same('DB-020 its first statement opens one', 1, $lazy->connects);
$lazy->value('SELECT 2');
check_same('DB-020 and the next statements use it', 1, $lazy->connects);
$lazy->close();

// ---------------------------------------------------------------------------------------------- DB-021 types

foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM Play');
    $h->run("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) VALUES (1, 1, 2147483647, 'S', 'Y', 'N', 1000)");
    $h->run("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) VALUES (2, 1, 2147483647, 'A', 'N', 'N', 901)");
}
same_rows('DB-021 COUNT, SUM past 32 bits, AVG, MAX, MIN as SQLite types them',
    'SELECT COUNT(*) AS c, SUM(score) AS s, CAST(SUM(score) AS INTEGER) AS si, AVG(judgement) AS a, MAX(score) AS m, MIN(grade) AS g FROM Play');
same_rows('DB-021 EXISTS and a comparison used as values are 0 or 1',
    'SELECT (SELECT EXISTS (SELECT 1 FROM Play WHERE score > 0)) AS e, (score = 2147483647) AS t, (judgement > 950) AS f FROM Play ORDER BY pattern_id');
same_rows('DB-021 an average with no fraction is still a float', 'SELECT AVG(user_id) AS a FROM Play');

// ---------------------------------------------------------------------------------------------- DB-022 rows changed, ids

foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM PlayerState');
    $h->run('DELETE FROM PlayLog');
    $h->run('DELETE FROM PlayerUnlock');
}
same_write('DB-022 an INSERT', 'INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 5, 5, 5)');
same_write('DB-022 an UPDATE that changes nothing still counts the row it matched', 'UPDATE PlayerState SET mpoint = 5 WHERE guid = 1');
same_write("DB-022 an upsert's update is one row", 'INSERT INTO PlayerState (guid, mpoint, qpoint, exp, changed_at) VALUES (1, 7, 5, 5, 1) ON CONFLICT (guid) DO UPDATE SET mpoint = excluded.mpoint, changed_at = excluded.changed_at');
same_write("DB-022 an upsert's insert is one row", 'INSERT INTO PlayerState (guid, mpoint, qpoint, exp, changed_at) VALUES (2, 7, 5, 5, 1) ON CONFLICT (guid) DO UPDATE SET mpoint = excluded.mpoint');
same_write('DB-022 an id the database hands out', "INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 1, 100, 'A', 900, 1, 1000)");
same_write('DB-022 the next one', "INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 2, 200, 'S', 950, 0, 1001)");
same_write('DB-022 insert-if-absent of a row that is there: none changed, the last id kept', 'INSERT OR IGNORE INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 9, 9, 9)');
same_write('DB-022 insert-if-absent of a new row', 'INSERT OR IGNORE INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (3, 9, 9, 9)');
same_write('DB-022 DO NOTHING of a row that is there', 'INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 9, 9, 9) ON CONFLICT (guid) DO NOTHING');
same_write('DB-022 insert-if-absent of several rows, one there', 'INSERT OR IGNORE INTO PlayerUnlock (guid, product_id, at) VALUES (1, 2, 3), (1, 4, 3)');
same_write('DB-022 insert-if-absent of several rows, both there', 'INSERT OR IGNORE INTO PlayerUnlock (guid, product_id, at) VALUES (1, 2, 3), (1, 4, 3)');
same_write('DB-022 a SELECT inserted where absent', 'INSERT INTO PlayerState (guid, mpoint, qpoint, exp) SELECT guid + 10, 1, 1, 1 FROM PlayerState WHERE guid > 0 ON CONFLICT (guid) DO NOTHING');
same_write('DB-022 INSERT OR REPLACE of a row that is there is one row', "INSERT OR REPLACE INTO PlayerDevice (puid, kind, at) VALUES ('7', 'pc', 1)");
same_write('DB-022 and again', "INSERT OR REPLACE INTO PlayerDevice (puid, kind, at) VALUES ('7', 'android', 2)");
same_write('DB-022 an id of SQLite\'s rowid: a player\'s row', "INSERT INTO Member (id, nickname, guid, puid, udid, code) VALUES (5, 'A', '5', '5', 'u5', 'c5')");
same_write('DB-022 a DELETE of several', 'DELETE FROM PlayerState WHERE guid > 10');
same_rows('DB-022 the rows after all of it', 'SELECT guid, mpoint, qpoint, exp, changed_at FROM PlayerState ORDER BY guid');
same_rows('DB-022 OR REPLACE left the last row whole', 'SELECT puid, kind, at FROM PlayerDevice ORDER BY puid');
// A column the statement does not name takes its default in the new row, as SQLite's REPLACE makes a new row.
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM LiveSwitch');
    $h->run("INSERT INTO LiveSwitch (guid, live, token, toast, toast_id, playing) VALUES (8, 1, 'k', 'on', 4, 1)");
}
same_write('DB-022 OR REPLACE naming some columns', "INSERT OR REPLACE INTO LiveSwitch (guid, live, token) VALUES (8, 0, 'k2')");
same_rows('DB-022 the columns it did not name are back at their defaults', 'SELECT guid, live, token, toast, toast_id, playing FROM LiveSwitch');
$refused = '';
try {
    $db->run('INSERT OR IGNORE INTO PlayerUnlock (guid, product_id, at) VALUES (1, 9, NULL), (1, 10, 3)');
} catch (OdqDbError $e) {
    $refused = $e->kind;
}
check('DB-022 insert-if-absent of a row that breaks NOT NULL is refused, never quietly dropped', $dialect === 'sqlite' || $refused === 'constraint', $refused);

// ---------------------------------------------------------------------------------------------- DB-023 text

foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM SiteUser');
    $h->run('DELETE FROM Member');
    $h->run('DELETE FROM GameSetting');
}
both("INSERT INTO GameSetting (name, value) VALUES ('a', '1'), ('a ', '2'), ('A', '3'), ('a_b', '4'), ('a-b', '5'), ('가', '6'), ('😀', '7')");
same_rows('DB-023 text compares byte for byte: case and a trailing space count', "SELECT value FROM GameSetting WHERE name = 'a'");
same_rows('DB-023 a trailing space is its own key', "SELECT value FROM GameSetting WHERE name = 'a '");
same_rows('DB-023 Korean and four-byte characters come back as they went', "SELECT name, value FROM GameSetting WHERE value IN ('6', '7') ORDER BY value");
same_rows('DB-023 a binary order of lower() as SQLite\'s NOCASE order', 'SELECT name FROM GameSetting ORDER BY name COLLATE NOCASE, value');
foreach (['Ann', 'bob', 'Cid', 'adam', 'Bea'] as $i => $n) {
    both('INSERT INTO SiteUser (name, pass, created_at) VALUES (:n, :p, :t)', [':n' => $n, ':p' => 'x', ':t' => $i]);
}
same_rows('DB-023 a case-free name is found in any case', "SELECT name FROM SiteUser WHERE name = 'ANN'");
same_rows('DB-023 the accounts in the Accounts page\'s order', 'SELECT name FROM SiteUser ORDER BY name COLLATE NOCASE');
$dup = '';
try {
    $db->run("INSERT INTO SiteUser (name, pass, created_at) VALUES ('ann', 'x', 9)");
} catch (OdqDbError $e) {
    $dup = $e->kind;
}
check_same('DB-023 a case-free name is unique in any case', 'constraint', $dup);
$weird = "back\\slash 'single' \"double\" %percent _under ; -- dash /* c */ \x01";
both('INSERT INTO GameSetting (name, value) VALUES (:n, :v)', [':n' => 'weird', ':v' => $weird]);
same_rows('DB-023 a value with backslashes, quotes and comment marks comes back as it went', "SELECT value FROM GameSetting WHERE name = 'weird'");
same_rows('DB-023 a backslash in a literal is a backslash', "SELECT 'a\\b' AS v, length('a\\b') AS n");
$long = '';
try {
    $db->run('INSERT INTO GameSetting (name, value) VALUES (:n, :v)', [':n' => str_repeat('n', 65), ':v' => '1']);
} catch (OdqDbError $e) {
    $long = $e->kind;
}
check('DB-023 a key longer than its column takes is refused, never cut (strict)', $dialect === 'sqlite' || $dialect === 'pgsql' || $long !== '', $long);

// ---------------------------------------------------------------------------------------------- DB-024 NULLs

foreach ([1 => null, 2 => 30, 3 => 10, 4 => null, 5 => 20] as $id => $v) {
    both("INSERT INTO Member (id, nickname, guid, puid, udid, code, slot_item1) VALUES (:i, :n, :g, :g, :u, NULL, :v)",
        [':i' => $id, ':n' => "p$id", ':g' => (string)$id, ':u' => $id === 4 ? null : "u$id", ':v' => $v]);
}
same_rows('DB-024 NULLs first going up, as SQLite', 'SELECT id FROM Member ORDER BY slot_item1, id');
same_rows('DB-024 NULLs last going down, as SQLite', 'SELECT id FROM Member ORDER BY slot_item1 DESC, id DESC');
same_rows('DB-024 IS NOT a value takes a NULL as different', 'SELECT id FROM Member WHERE udid IS NOT :check ORDER BY id', [':check' => 'u2']);
same_rows('DB-024 IS a value takes NULL as NULL', 'SELECT id FROM Member WHERE udid IS :v ORDER BY id', [':v' => null]);
same_rows('DB-024 max and min of two are NULL when one is', 'SELECT id, max(slot_item1, 15) AS a, min(slot_item1, 15) AS b FROM Member ORDER BY id');
same_rows('DB-024 ifnull is COALESCE', "SELECT id, ifnull(udid, 'none') AS u FROM Member ORDER BY id");

// ---------------------------------------------------------------------------------------------- DB-025 SQLite's cast

foreach ([10 => '12ab', 11 => '', 12 => ' 7', 13 => 'x', 14 => '-3', 15 => '+4', 16 => '1e3', 17 => null] as $id => $g) {
    both("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (:i, 'c', :g, :p, NULL)", [':i' => $id, ':g' => $g, ':p' => (string)$id]);
}
same_rows("DB-025 CAST(x AS INTEGER) by SQLite's leading digits", 'SELECT id, CAST(guid AS INTEGER) AS g FROM Member WHERE id >= 10 ORDER BY id');
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM PlayerState');
}
same_write('DB-025 the same cast inside an INSERT ... SELECT (strict mode refuses MySQL\'s own)',
    'INSERT INTO PlayerState (guid, mpoint, qpoint, exp) SELECT id, CAST(guid AS INTEGER), 0, 0 FROM Member WHERE id >= 10 AND guid IS NOT NULL');
same_rows('DB-025 what it stored', 'SELECT guid, mpoint FROM PlayerState ORDER BY guid');

// ---------------------------------------------------------------------------------------------- DB-026 the hard ones

foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM Play');
    $h->run("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys) VALUES (1, 1, 100, 'B', 'N', 'N', 800, 0)");
}
// The save's UPDATE in the order every backend reads the same way (keys, grade, the marks, then score and judgement).
$save = 'UPDATE Play SET keys = CASE WHEN :score > score THEN :keys ELSE keys END,
         grade = CASE WHEN :ratio > judgement THEN :grade ELSE grade END,
         isAllCombo = CASE WHEN :ac = \'Y\' THEN \'Y\' ELSE isAllCombo END,
         isPerfectPlay = CASE WHEN :pp = \'Y\' THEN \'Y\' ELSE isPerfectPlay END,
         score = max(score, :score), judgement = max(judgement, :ratio)
         WHERE pattern_id = :p AND user_id = :u';
foreach ([[150, 900, 'A', 1], [120, 950, 'S', 0], [200, 850, 'A', 1]] as [$score, $ratio, $grade, $keys]) {
    same_write("DB-026 the save's UPDATE with $score and $ratio", $save, [':score' => $score, ':ratio' => $ratio, ':grade' => $grade,
        ':keys' => $keys, ':ac' => 'Y', ':pp' => 'N', ':p' => 1, ':u' => 1]);
}
same_rows("DB-026 the best row after three saves", 'SELECT score, judgement, grade, isAllCombo, isPerfectPlay, keys FROM Play');
// The month's board with ties, as the rankings read it (every derived table named, as the code writes them).
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM PlayLog');
    $h->run('DELETE FROM Member');
    foreach ([[1, 'one'], [2, 'two'], [3, 'three'], [4, 'four']] as [$g, $n]) {
        $h->run("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (:g, :n, :s, :s, :u)", [':g' => $g, ':n' => $n, ':s' => (string)$g, ':u' => "u$g"]);
    }
    foreach ([[1, 1, 500], [1, 2, 500], [2, 1, 1000], [3, 1, 700], [3, 2, 300], [4, 1, 999], [1, 1, 400]] as $k => [$u, $p, $s]) {
        $h->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:u, :p, :s, 'A', 900, 0, :t)",
            [':u' => $u, ':p' => $p, ':s' => $s, ':t' => 2000 + $k]);
    }
}
$board = 'SELECT guid, SUM(best) AS score, COUNT(*) AS charts FROM (SELECT l.user_id AS guid, MAX(MIN(MAX(l.score, 0), 2147483647)) AS best
          FROM PlayLog l WHERE l.played_at >= :since AND l.user_id IN (SELECT CAST(guid AS INTEGER) FROM Member WHERE udid IS NOT :check)
          GROUP BY l.user_id, l.pattern_id) AS b GROUP BY guid ORDER BY score DESC, guid';
same_rows("DB-026 the month's board with ties, the older account first", $board, [':since' => 0, ':check' => 'opendmtq-check']);
// The players' preferred rows (one per player, its own row first, a NULL id last), as the site's PLAYER_ROWS has it.
both("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (NULL, 'moved', '2', '20', 'u20'), (7, 'other', '2', '21', 'u21')");
same_rows("DB-026 one row per player, the player's own first", "SELECT guid, nickname FROM (SELECT CAST(guid AS INTEGER) AS guid, nickname,
           ROW_NUMBER() OVER (PARTITION BY CAST(guid AS INTEGER) ORDER BY (id = CAST(guid AS INTEGER)) DESC, id ASC) AS pick
           FROM Member WHERE udid IS NOT :check AND guid IS NOT NULL) AS r WHERE pick = 1 ORDER BY guid", [':check' => 'opendmtq-check']);
// The live view's upsert, as the game's state call writes it.
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM LiveSwitch');
}
$live = 'INSERT INTO LiveSwitch (guid, live, token, toast, changed_at) VALUES (:g, 1, :t, :n, :c)
         ON CONFLICT (guid) DO UPDATE SET live = 1, token = excluded.token, toast = excluded.toast, toast_id = LiveSwitch.toast_id + 1, changed_at = excluded.changed_at';
same_write('DB-026 the live switch\'s first upsert', $live, [':g' => 5, ':t' => 'k1', ':n' => 'on', ':c' => 1]);
same_write('DB-026 its second', $live, [':g' => 5, ':t' => 'k2', ':n' => 'on', ':c' => 2]);
same_rows('DB-026 the switch after both', 'SELECT guid, live, token, toast, toast_id, changed_at FROM LiveSwitch');
// The sign-ins' trim through a derived table: the newest eight kept, by time and then by row.
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM SignIn');
    for ($i = 1; $i <= 11; $i++) {
        $h->run('INSERT INTO SignIn (access, puid, at) VALUES (:a, :p, :t)', [':a' => "a$i", ':p' => '7', ':t' => $i <= 6 ? 100 : 200]);
    }
}
same_write("DB-026 the sign-ins' trim", 'DELETE FROM SignIn WHERE puid = :p AND access NOT IN (SELECT access FROM (SELECT access FROM SignIn
            WHERE puid = :p ORDER BY at DESC, rowid DESC LIMIT 8) AS keep)', [':p' => '7']);
same_rows('DB-026 the sign-ins kept', 'SELECT access FROM SignIn ORDER BY at, rowid');

// ---------------------------------------------------------------------------------------------- DB-027 soft, lost

foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM PlayerState');
}
$soft = $db->write('player:2', function (OdqDb $d) {
    $d->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (2, 1, 1, 1)');
    $kept = $d->soft('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (2, 1, 1, 1)');
    $d->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (3, 1, 1, 1)');
    return $kept;
});
check_same('DB-027 a soft statement that failed says so', false, $soft);
check_same('DB-027 and the transaction kept its other rows', 2, (int)$db->value('SELECT COUNT(*) FROM PlayerState'));
check_same('DB-027 a soft statement that ran says so', true, $db->soft('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (4, 1, 1, 1)'));
$lost = '';
try {
    $db->write('player:5', function (OdqDb $d) {
        $d->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (5, 1, 1, 1)');
        try {
            // A failed statement the code lets go without soft().
            $d->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (5, 1, 1, 1)');
        } catch (OdqDbError $e) {
        }
        $d->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (6, 1, 1, 1)');
    });
} catch (OdqDbError $e) {
    $lost = $e->kind;
}
if ($dialect === 'pgsql') {
    check('DB-027 PostgreSQL: a statement let fail without soft() loses the transaction, and the caller hears of it',
        in_array($lost, ['lost'], true), $lost);
    check_same('DB-027 and nothing of it is kept', 0, (int)$db->value('SELECT COUNT(*) FROM PlayerState WHERE guid IN (5, 6)'));
} else {
    check_same('DB-027 elsewhere the transaction goes on, as SQLite\'s does', '', $lost);
    check_same('DB-027 and keeps its rows', 2, (int)$db->value('SELECT COUNT(*) FROM PlayerState WHERE guid IN (5, 6)'));
}

// ---------------------------------------------------------------------------------------------- DB-028 time limits

if (odq_test_network()) {
    $quick = odq_test_settings();
    $quick->statementTimeout = 1;
    $q = OdqDb::open($quick, 'opendmtq-test');
    $sleep = $dialect === 'pgsql' ? 'SELECT pg_sleep(3)' : 'SELECT SLEEP(3)';
    $t0 = microtime(true);
    $kind = '';
    try {
        $r = $q->native($sleep)->fetch();
        // MySQL's SLEEP cut short answers 1 instead of an error.
        $kind = $r !== null && (int)array_values($r)[0] === 1 ? 'timeout' : 'ran';
    } catch (OdqDbError $e) {
        $kind = $e->kind;
    }
    check_same("DB-028 a request's statement stops at its time limit", 'timeout', $kind);
    check('DB-028 within it', microtime(true) - $t0 < 2.5, sprintf('%.1f s', microtime(true) - $t0));
    $q->close();
}

// ---------------------------------------------------------------------------------------------- DB-029 local dates

foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM PlayLog');
    // 2026-11-23 15:30 UTC is the 24th, a Tuesday, at 00:30 in Seoul; 2026-11-28 23:59 UTC the 29th, a Sunday, at 08:59.
    foreach ([1795447800, 1795910340] as $k => $t) {
        $h->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, :p, 1, 'A', 1, 0, :t)", [':p' => $k, ':t' => $t]);
    }
}
$dates = fn(OdqDb $h) => 'SELECT ' . $h->localDay('played_at') . ' AS d, ' . $h->localWeekday('played_at') . ' AS w, '
    . $h->localHour('played_at') . ' AS h FROM PlayLog ORDER BY played_at';
check_same("DB-029 a time's day, weekday and hour in the server's zone, as SQLite's 'localtime' gives them",
    $lite->rows($dates($lite)), $db->rows($dates($db)));

// ---------------------------------------------------------------------------------------------- DB-030 refusals

$kind = '';
try {
    $db->run('SELECT COUNT(*) FROM (SELECT guid FROM Member)');
} catch (OdqDbError $e) {
    $kind = $e->kind;
}
check_same('DB-030 a statement with no form for the dialect is refused before it runs', $dialect === 'sqlite' ? '' : 'refused', $kind);

// ---------------------------------------------------------------------------------------------- DB-031 the change number

$stamp = fn() => (int)$db->value('SELECT SUM(n) FROM BoardStamp');
$before = $stamp();
$db->write('player:1', function (OdqDb $d) {
    $d->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 9, 1, 'A', 1, 0, 5)");
    $d->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 9, 2, 'A', 1, 0, 6)");
    $d->run('UPDATE Play SET score = score WHERE user_id = 1');
});
// SQLite's triggers raise it once per row; the network databases once per transaction: higher either way.
$raised = $stamp() - $before;
check('DB-031 a transaction that changed the plays raises the change number', $dialect === 'sqlite' ? $raised === 3 : $raised === 1, "by $raised");
$before = $stamp();
$db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 9, 3, 'A', 1, 0, 7)");
check_same('DB-031 a lone write to the plays raises it by one', 1, $stamp() - $before);
$before = $stamp();
$db->run("UPDATE GameSetting SET value = '2' WHERE name = 'a'");
$db->run('UPDATE Play SET score = score WHERE user_id = 999');
check_same('DB-031 a write to anything else, or one that changed no row, leaves it', 0, $stamp() - $before);
$before = $stamp();
try {
    $db->write('player:1', function (OdqDb $d) {
        $d->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 9, 4, 'A', 1, 0, 8)");
        throw new RuntimeException('the work gave up');
    });
} catch (RuntimeException $e) {
}
check_same('DB-031 a transaction rolled back leaves it', 0, $stamp() - $before);

// ---------------------------------------------------------------------------------------------- DB-032 a connection lost

if (odq_test_network()) {
    $victim = OdqDb::open(odq_test_settings(), 'opendmtq-test');
    $id = (int)$victim->value($dialect === 'pgsql' ? 'SELECT pg_backend_pid()' : 'SELECT CONNECTION_ID()');
    $killer = OdqDb::open(odq_test_settings(), 'opendmtq-test');
    $killer->native($dialect === 'pgsql' ? 'SELECT pg_terminate_backend(:p)' : "KILL $id", $dialect === 'pgsql' ? [':p' => $id] : []);
    usleep(200000);
    $ok = '';
    try {
        $ok = (string)$victim->value('SELECT 42');
    } catch (OdqDbError $e) {
        $ok = $e->kind . ': ' . $e->getMessage();
    }
    check_same('DB-032 a connection the server closed is opened again for the next statement', '42', $ok);
    check_same('DB-032 once', 2, $victim->connects);
    // The same before a write of its own and before a write transaction: the work runs on a new connection.
    foreach (['a lone write' => fn(OdqDb $v) => $v->run("UPDATE GameSetting SET value = value WHERE name = 'a'"),
              'a write transaction' => fn(OdqDb $v) => $v->write('player:1', fn(OdqDb $d) => $d->run("UPDATE GameSetting SET value = value WHERE name = 'a'"))]
             as $what => $write) {
        $id = (int)$victim->value($dialect === 'pgsql' ? 'SELECT pg_backend_pid()' : 'SELECT CONNECTION_ID()');
        $killer->native($dialect === 'pgsql' ? 'SELECT pg_terminate_backend(:p)' : "KILL $id", $dialect === 'pgsql' ? [':p' => $id] : []);
        usleep(200000);
        $done = 'done';
        try {
            $write($victim);
        } catch (OdqDbError $e) {
            $done = $e->kind . ': ' . $e->getMessage();
        }
        check_same("DB-032 $what on a connection the server closed is done on a new one", 'done', $done);
    }
}

// ---------------------------------------------------------------------------------------------- DB-033 TLS and failures

if (odq_test_network()) {
    $tls = function (string $mode) use ($dialect) {
        $s = odq_test_settings();
        $s->tls = $mode;
        $h = OdqDb::open($s, 'opendmtq-test');
        try {
            $on = $dialect === 'pgsql' ? (string)$h->value('SELECT ssl::text FROM pg_stat_ssl WHERE pid = pg_backend_pid()')
                : (string)($h->native("SHOW SESSION STATUS LIKE 'Ssl_cipher'")->fetch()['Value'] ?? '');
            return $on === '' || $on === 'false' ? 'plain' : 'encrypted';
        } catch (OdqDbError $e) {
            return 'refused:' . $e->reason;
        } finally {
            $h->close();
        }
    };
    // Which of the test's servers offer TLS: MySQL's always, MariaDB from 11.4, PostgreSQL's images none.
    $offers = $dialect === 'mysql' || ($dialect === 'mariadb' && version_compare(explode('-', $db->serverVersion())[0], '11.4', '>='));
    check_same('DB-033 tls=prefer: encrypted when the server offers it, else plain', $offers ? 'encrypted' : 'plain', $tls('prefer'));
    check_same('DB-033 tls=prefer a second time (remembered, no second try)', $offers ? 'encrypted' : 'plain', $tls('prefer'));
    check_same('DB-033 tls=off: plain', 'plain', $tls('off'));
    $on = $tls('on');
    check_same('DB-033 tls=on: encrypted, or no connection because the server has no TLS', $offers ? 'encrypted' : 'refused:no_tls', $on);
    // The reasons a connection fails, in the Database card's words.
    $fail = function (callable $change) {
        $s = odq_test_settings();
        $change($s);
        $s->connectTimeout = 2;
        try {
            OdqDb::open($s, 'opendmtq-test')->value('SELECT 1');
            return 'connected';
        } catch (OdqDbError $e) {
            return $e->reason;
        }
    };
    check_same('DB-033 a wrong password: login', 'login', $fail(fn($s) => $s->password = 'not-the-password'));
    // MySQL tells an account without rights on a database nothing of whether it is there (1044).
    $none = $fail(fn($s) => $s->name = 'opendmtq_none');
    check('DB-033 no such database: no_database (MySQL and MariaDB: privileges, to an account of its own)',
        $none === 'no_database' || ($dialect !== 'pgsql' && $none === 'privileges'), $none);
    check_same('DB-033 no such name: name', 'name', $fail(fn($s) => $s->host = 'odq-no-such-host.invalid'));
    check_same('DB-033 nothing listening: refused', 'refused', $fail(fn($s) => $s->port = 1));
}

// ---------------------------------------------------------------------------------------------- DB-034 a request's

// The request's handle on the server's own settings (the environment), as the game's code takes it.
$url = getenv('OPENDMTQ_TEST_DATABASE_URL') ?: 'sqlite:' . $db->settings()->path;
putenv("DATABASE_URL=$url");
$main = OdqDb::main();
check('DB-034 the request\'s handle is one per request', $main === OdqDb::main());
check_same('DB-034 it opens no connection while no statement asks', 0, $main->connects);
$main->value('SELECT 1');
check_same('DB-034 its first statement opens one', 1, $main->connects);
OdqDb::closeMain();
check('DB-034 closed at the request\'s end, the next request has a handle of its own', $main !== OdqDb::main());
OdqDb::closeMain();
putenv('DATABASE_URL');

// ---------------------------------------------------------------------------------------------- DB-035 persistent

if (odq_test_network()) {
    $p = odq_test_settings();
    $p->persistent = true;
    $idq = $dialect === 'pgsql' ? 'SELECT pg_backend_pid()' : 'SELECT CONNECTION_ID()';
    $a = OdqDb::open($p, 'opendmtq-test');
    $ida = $a->value($idq);
    // A request that ends inside a transaction (its handle dropped with the transaction open).
    $a->pdo()->beginTransaction();
    $a->pdo()->exec($a->sql("INSERT INTO GameSetting (name, value) VALUES ('left-open', '1')"));
    $a->close();
    $b = OdqDb::open($p, 'opendmtq-test');
    check('DB-035 DATABASE_PERSISTENT: the next request takes the same connection', $ida === $b->value($idq));
    check('DB-035 and finds no transaction of the last one, nor its rows', !$b->pdo()->inTransaction()
        && (int)$b->value("SELECT COUNT(*) FROM GameSetting WHERE name = 'left-open'") === 0);
    $b->close();
}

// ---------------------------------------------------------------------------------------------- DB-036 the password

if (odq_test_network()) {
    $plain = odq_test_settings();
    $bare = preg_replace('#//([^:@/]+):[^@]*@#', '//$1@', getenv('OPENDMTQ_TEST_DATABASE_URL'));
    $file = odq_test_dir() . '/db-password';
    file_put_contents($file, $plain->password . "\n");
    foreach (['DATABASE_PASSWORD' => ['DATABASE_URL' => $bare, 'DATABASE_PASSWORD' => $plain->password],
              'DATABASE_PASSWORD_FILE' => ['DATABASE_URL' => $bare, 'DATABASE_PASSWORD_FILE' => $file]] as $how => $env) {
        $ok = '';
        try {
            $ok = (string)OdqDb::open(OdqDbSettings::parse($env), 'opendmtq-test')->value('SELECT 7');
        } catch (OdqDbError $e) {
            $ok = $e->reason;
        }
        check_same("DB-036 the password from $how signs in", '7', $ok);
    }
}

// ---------------------------------------------------------------------------------------------- DB-037 verify

if (odq_test_network()) {
    // None of the test's servers has a certificate the system's authorities sign: verify refuses each.
    $v = odq_test_settings();
    $v->tls = 'verify';
    $v->connectTimeout = 3;
    $reason = 'connected';
    try {
        OdqDb::open($v, 'opendmtq-test')->value('SELECT 1');
    } catch (OdqDbError $e) {
        $reason = $e->reason;
    }
    check('DB-037 tls=verify refuses a server whose certificate no authority signed (or that has none)',
        $reason !== 'connected', $reason);
    // MySQL's and MariaDB 12.3's own certificates are made up at their start; the others have no TLS at all.
    $offers = $dialect === 'mysql' || ($dialect === 'mariadb' && version_compare(explode('-', $db->serverVersion())[0], '11.4', '>='));
    check_same('DB-037 and says why: the certificate, or no TLS there', $offers ? 'certificate' : 'no_tls', $reason);
}

// ---------------------------------------------------------------------------------------------- DB-038 the observer

$seen = [];
OdqDb::$observer = function (string $event, array $data) use (&$seen) {
    $seen[] = $event . ':' . ($data['kind'] ?? $data['outcome'] ?? $data['why'] ?? '');
};
$o = OdqDb::open(odq_test_settings(), 'opendmtq-test');
$o->value('SELECT 1');
$o->write('player:9', fn(OdqDb $d) => $d->run("UPDATE GameSetting SET value = value WHERE name = 'a'"));
try {
    $o->run('SELECT no_such_column FROM GameSetting');
} catch (OdqDbError $e) {
}
OdqDb::$observer = null;
check_same('DB-038 the metrics hear of the connection, each statement, the transaction and an error',
    ['connect:', 'query:read', 'query:write', 'transaction:committed', 'error:other'], $seen);

// ---------------------------------------------------------------------------------------------- DB-039 parameters

foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM WebhookMessage');
}
same_write('DB-039 a named parameter used twice, a float, a bool and NULL',
    "INSERT INTO WebhookMessage (hook, key, kind, event, made_at, next_at, tries, claim) VALUES (:h, :k, 'discord', :k, :t, :f, :b, :n)",
    [':h' => 1, ':k' => 'event-1', ':t' => 100, ':f' => 1.5, ':b' => true, ':n' => null]);
same_rows('DB-039 they come back as they went', 'SELECT hook, key, event, next_at, tries, claim FROM WebhookMessage');
same_rows('DB-039 LIMIT and OFFSET bound as integers', 'SELECT name FROM SiteUser ORDER BY name LIMIT :n OFFSET :o', [':n' => 2, ':o' => 1]);
same_rows('DB-039 a number given as text compares as text with a text column', "SELECT id FROM Member WHERE guid = :g ORDER BY id", [':g' => '2']);

// ---------------------------------------------------------------------------------------------- DB-058 read-only, size

check_same('DB-058 a database that takes writes is not read-only', false, $db->readOnly());
if (odq_test_network()) {
    // A session made read-only, as a replica's is: readiness must see it.
    $ro = OdqDb::open(odq_test_settings(), 'opendmtq-test');
    $ro->native($dialect === 'pgsql' ? 'SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY' : 'SET SESSION TRANSACTION READ ONLY');
    check_same('DB-058 a session that takes no writes is read-only', true, $ro->readOnly());
    $ro->close();
}
// The server made read-only, as a replica is (OPENDMTQ_TEST_ROOT_URL: run.sh's own MySQL and MariaDB containers): MariaDB
// 11 and later say ON, which is 0 as a number.
$root = getenv('OPENDMTQ_TEST_ROOT_URL') ?: '';
if ($root !== '' && ($dialect === 'mysql' || $dialect === 'mariadb')) {
    $admin = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => $root])->forTool(), 'opendmtq-test');
    $admin->native('SET GLOBAL read_only = ON');
    try {
        $fresh = OdqDb::open(odq_test_settings(), 'opendmtq-test');
        check_same('DB-058 a server made read-only is read-only', true, $fresh->readOnly());
        $kind = 'written';
        try {
            $fresh->run("INSERT INTO GameSetting (name, value) VALUES ('ro-try', '1')");
        } catch (OdqDbError $e) {
            $kind = $e->kind;
        }
        check_same('DB-058 and a write there is refused as read_only', 'read_only', $kind);
        $fresh->close();
    } finally {
        // Writable again, whatever the checks did.
        $admin->native('SET GLOBAL read_only = OFF');
        $admin->close();
    }
}
if ($dialect === 'sqlite') {
    // SQLite's own read-only error (a file or a connection that takes no writes) is the same kind as the servers'.
    $ro = OdqDb::open(odq_test_settings(), 'opendmtq-test');
    $ro->native('PRAGMA query_only = ON');
    $kind = 'written';
    try {
        $ro->run("INSERT INTO GameSetting (name, value) VALUES ('ro-try', '1')");
    } catch (OdqDbError $e) {
        $kind = $e->kind;
    }
    check_same("DB-058 SQLite's refused write is read_only", 'read_only', $kind);
    $ro->close();
}
$size = $db->size();
check('DB-059 the database says its size', $size > 0, (string)$size);
if ($dialect === 'sqlite') {
    check_same("DB-059 SQLite's size is its file's (and its log's)", (int)filesize($db->settings()->path) + (int)@filesize($db->settings()->path . '-wal'), $size);
}

// ---------------------------------------------------------------------------------- DB-021 to DB-039: more of each

// A float as a double, as SQLite3 bound it (PDO binds it as text: SQLite then took it as greater than every number, and
// PostgreSQL as an integer next to one). max()'s own type is SQLite's alone (the other databases' GREATEST of an integer
// and a double is a double): its value is what is compared.
same_rows('DB-039 a float compares as a number', 'SELECT max(900, :r) = 900 AS m, (:r < 900) AS lt, :f AS f, 5 - :g AS d, :r * 3 AS t',
    [':r' => 850.1, ':f' => 1795447800.123456, ':g' => -1.5]);
check_same("DB-039 and is SQLite3's answer", ['m' => 1, 'lt' => 1, 'f' => 1795447800.123456, 'd' => 6.5, 't' => 850.1 * 3],
    $db->row('SELECT max(900, :r) = 900 AS m, (:r < 900) AS lt, :f AS f, 5 - :g AS d, :r * 3 AS t', [':r' => 850.1, ':f' => 1795447800.123456, ':g' => -1.5]));
// Positional values around a float keep their places (a bare one in a SELECT list is text on PostgreSQL: + 0 types it).
same_rows('DB-039 a float next to positional values', 'SELECT ? + 0 AS a, ? AS b, ? AS c', [1, 2.25, 'x']);
// A moment with its fraction (microtime(true)) against a column of whole seconds: a number there too, SQLite's rows (the
// Python layer's driver once sent such a float as text, which PostgreSQL took for the column's type and refused).
same_rows('DB-039 a float against a column of whole numbers', 'SELECT COUNT(*) AS n, MIN(played_at) AS m FROM PlayLog WHERE played_at >= :t AND played_at < :u',
    [':t' => 1000.5, ':u' => 1001.5]);
// Two columns of one name: each value with its own column's type, the later one naming it.
same_rows('DB-021 two columns of one name', 'SELECT 1 AS n, COUNT(*) AS n, SUM(score) AS s FROM Play');
same_rows('DB-021 two columns of one name, the later one a text, with another column after them', 'SELECT score AS n, grade AS n, judgement AS j FROM Play ORDER BY pattern_id');
// The type of a column is asked by its first value that is there: not by a row without one, nor for a text that only reads as a number.
same_rows('DB-021 a sum that the first row has not', 'SELECT p.pattern_id AS p, (SELECT SUM(q.score) FROM Play q WHERE q.pattern_id < p.pattern_id) AS s,
    (SELECT AVG(q.judgement) FROM Play q WHERE q.pattern_id < p.pattern_id) AS a FROM Play p ORDER BY p.pattern_id');
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM GameSetting');
    $h->run("INSERT INTO GameSetting (name, value) VALUES ('a', '0012'), ('b', '1.50'), ('c', '1e5'), ('d', '')");
}
same_rows('DB-021 texts that read as numbers stay texts', 'SELECT name, value, LENGTH(value) AS n FROM GameSetting ORDER BY name');
same_rows('DB-021 no row at all', "SELECT name, SUM(LENGTH(value)) AS s FROM GameSetting WHERE name = 'none' GROUP BY name");
// One row at a time gives what all of them in one go give.
foreach (['SELECT p.pattern_id AS p, (SELECT SUM(q.score) FROM Play q WHERE q.pattern_id < p.pattern_id) AS s FROM Play p ORDER BY p.pattern_id',
          'SELECT AVG(judgement) AS a, MIN(grade) AS g, COUNT(*) > 1 AS b FROM Play'] as $sql) {
    check_same('DB-021 a row at a time as all at once', $db->rows($sql), iterator_to_array($db->run($sql), false));
}
// MySQL and MariaDB name a column without a name by its text, which is a number here.
if (in_array($dialect, ['mysql', 'mariadb'], true)) {
    check('DB-021 a column whose name is a number', array_map('intval', array_values($db->row('SELECT 1, 2'))) === [1, 2]);
}
// Text in byte order, as SQLite sorts and compares it (PostgreSQL's database collation would put a before B).
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM GameSetting');
    foreach (['b', 'B', 'a', 'A', '_', 'a b', 'Z', 'ä', '가'] as $k => $name) {
        $h->run('INSERT INTO GameSetting (name, value) VALUES (:n, :v)', [':n' => $name, ':v' => (string)$k]);
    }
}
same_rows('DB-023 text sorts byte by byte', 'SELECT name FROM GameSetting ORDER BY name');
same_rows('DB-023 and compares byte by byte', "SELECT COUNT(*) AS n FROM GameSetting WHERE name < 'a'");

/*
 * Writes $sql on both handles right after a row of PlayLog of their own, and compares the rows it changed and how far
 * past that row's id the id it made is (the two tables' ids differ by what the tests before wrote) with $expect, what
 * SQLite itself counts, and with each other.
 */
function same_write_after(string $name, string $sql, array $expect): void
{
    global $db, $lite;
    $seen = [];
    foreach (['want' => $lite, 'got' => $db] as $which => $h) {
        $h->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (0, 0, 0, 'A', 0, 0, 0)");
        $before = $h->insertId();
        try {
            $h->run($sql);
            $seen[$which] = [$h->changes(), $h->insertId() - $before];
        } catch (Throwable $e) {
            $seen[$which] = $e->getMessage();
        }
    }
    check_same("$name: rows changed and the id made, on SQLite", $expect, $seen['want']);
    check_same("$name: rows changed and the id made", $seen['want'], $seen['got']);
}

// A statement after a comment, and one ending in ";": still a write, its rows and its id counted.
same_write_after('DB-022 a write after a comment', "/* a note */ INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (3, 3, 3, 'A', 3, 0, 3)", [1, 1]);
same_write_after('DB-022 a write ending in ;', "INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (4, 4, 4, 'A', 4, 0, 4);", [1, 1]);
same_write_after('DB-022 an INSERT of two rows: the last id, as SQLite', "INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (5, 5, 5, 'A', 5, 0, 5), (6, 6, 6, 'A', 6, 0, 6)", [2, 2]);
foreach ([$db, $lite] as $h) {
    $h->run('DELETE FROM PlayerState');
    $h->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 0, 0, 0)');
}
// An UPDATE after a comment counts its rows too: none here (the INSERT before it counted one).
foreach (['SQLite' => $lite, $dialect => $db] as $which => $h) {
    $h->run('/* a note */ UPDATE PlayerState SET exp = exp + 1 WHERE guid = 99');
    check_same("DB-022 an UPDATE after a comment counts its own rows ($which)", 0, $h->changes());
}
same_write('DB-022 an upsert of two rows, one there', 'INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 5, 5, 5), (2, 5, 5, 5) ON CONFLICT (guid) DO UPDATE SET mpoint = excluded.mpoint');
same_write('DB-022 OR REPLACE of two rows, one there', "INSERT OR REPLACE INTO PlayerDevice (puid, kind, at) VALUES ('7', 'pc', 3), ('8', 'pc', 3)");
// An upsert whose SET reads the row there unqualified, as SQLite reads it (ambiguous on MySQL's alias and PostgreSQL).
same_write('DB-026 an upsert reading the row there by its bare names', 'INSERT INTO PlayerState (guid, mpoint, qpoint, exp) VALUES (1, 1, 1, 1) ON CONFLICT (guid) DO UPDATE SET mpoint = mpoint + excluded.mpoint, exp = exp + 10');
same_rows('DB-026 and what it made', 'SELECT guid, mpoint, exp FROM PlayerState ORDER BY guid');
if ($dialect !== 'mysql' && $dialect !== 'mariadb') {
    // The caller's own RETURNING comes back to the caller (MySQL has none).
    check_same("DB-022 the caller's own RETURNING", [['user_id' => 9]], $db->rows("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (9, 9, 9, 'A', 9, 0, 9) RETURNING user_id"));
}
if (odq_test_network()) {
    // A connect's time limit, against a listener that says nothing (pdo_pgsql's own 30 s used to win).
    $silent = odq_test_spawn(__DIR__ . '/process.php', ['silent', '19409', '20']);
    usleep(500000);
    $s = odq_test_settings();
    $s->host = '127.0.0.1';
    $s->port = 19409;
    $s->connectTimeout = 2;
    // MySQL waits for an answer as long as a statement may take (connect, statement and lock times): 4 s here.
    $s->statementTimeout = 1;
    $s->lockTimeout = 1;
    $s->tls = 'off';
    $t0 = microtime(true);
    $reason = 'connected';
    try {
        OdqDb::open($s, 'opendmtq-test')->value('SELECT 1');
    } catch (OdqDbError $e) {
        $reason = $e->reason;
    }
    $took = microtime(true) - $t0;
    proc_terminate($silent[0]);
    odq_test_wait($silent);
    check('DB-033 a server that says nothing is given up on in time', $took < 6.5 && $reason !== 'connected', sprintf('%.1f s, %s', $took, $reason));
    // A database's name with a space reaches the server as that name (libpq's values in quotes).
    $s = odq_test_settings();
    $s->name = 'no such db';
    $reason = 'connected';
    try {
        OdqDb::open($s, 'opendmtq-test')->value('SELECT 1');
    } catch (OdqDbError $e) {
        $reason = $e->reason;
    }
    check('DB-033 a database\'s name with a space is asked for as it is', in_array($reason, ['no_database', 'privileges'], true), $reason);
}
if ($dialect === 'pgsql') {
    // A schema the path cannot reach: refused, never public in its place.
    $s = odq_test_settings();
    $s->schema = 'odq_not_there';
    $reason = 'connected';
    try {
        OdqDb::open($s, 'opendmtq-test')->value('SELECT 1');
    } catch (OdqDbError $e) {
        $reason = $e->reason;
    }
    check_same('DB-033 schema= naming no schema there: refused', 'no_schema', $reason);
}
// A zone with summer time: the local hours of a summer and a winter play, and a summer midnight, as SQLite's.
$zone = odq_test_wait(odq_test_spawn(__DIR__ . '/process.php', ['local-hours', 'Europe/Berlin']));
$zoned = json_decode(trim(explode("\n", trim($zone[0]))[0] ?? ''), true) ?: ['error' => $zone[1]];
check_same("DB-029 in a zone with summer time, local days and hours as SQLite's 'localtime'", $zoned['sqlite'] ?? 'none', $zoned['layer'] ?? $zoned);

finish();

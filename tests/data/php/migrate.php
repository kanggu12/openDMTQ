<?php
/*
 * DB-050 to DB-059: the migrations and their lock on the backend under test. From nothing to the schema's version with
 * its row in OdqSchema, and nothing done the second time; two starts at once (the second waits for the first and finds
 * nothing to do); a start killed while it holds the lock frees it at once; a database newer than the code is left as it
 * is, with the start's words; the files beside an old database copied into their tables (and not twice), the files left
 * where they are; a migration cut short is done again whole; --check's answers; two databases on one server never wait
 * for each other's lock. DB-151: the server's secrets made with the database, which a part's first ask then reads. DB-182:
 * a database of 0.12.0 (version 1) brought to this release's version with everything it holds.
 *
 * Usage: php tests/data/php/migrate.php      (OPENDMTQ_TEST_DATABASE_URL: the backend; SQLite without it)
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';

$db = odq_test_db();
$dialect = $db->dialect();
$schema = OdqSchema::main();
$process = __DIR__ . '/process.php';
putenv('OPENDMTQ_TEST_DATABASE_URL=' . (getenv('OPENDMTQ_TEST_DATABASE_URL') ?: 'sqlite:' . $db->settings()->path));
$none = odq_test_dir() . '/none';
// The code's version, and every version's row in OdqSchema as a run from nothing writes them.
$newest = $schema->version();
$applied = fn(string $by) => array_map(fn(int $v) => ['version' => $v, 'applied_by' => $by], range(1, $newest));

/* The JSON line another process printed last, or what went wrong. */
function result(array $spawned): array
{
    [$out, $err, $code] = odq_test_wait($spawned);
    $lines = array_values(array_filter(explode("\n", trim($out)), fn($l) => str_starts_with($l, '{')));
    return $lines ? json_decode(end($lines), true) : ['error' => trim($err . ' ' . $out), 'code' => $code];
}

/* Waits until another process printed $word, at most 20 s. */
function wait_for(array $spawned, string $word): bool
{
    $deadline = microtime(true) + 20;
    $seen = '';
    stream_set_blocking($spawned[1][1], false);
    while (microtime(true) < $deadline) {
        $seen .= (string)fgets($spawned[1][1]);
        if (str_contains($seen, $word)) {
            stream_set_blocking($spawned[1][1], true);
            return true;
        }
        usleep(20000);
    }
    stream_set_blocking($spawned[1][1], true);
    return false;
}

// ---------------------------------------------------------------------------------------------- DB-050 from nothing

check_same('DB-050 an empty database is behind the code', OdqMigrate::BEHIND, OdqMigrate::status($db));
$report = OdqMigrate::run($db, ['step0' => false, 'state' => $none, 'by' => 'test']);
check_same('DB-050 from nothing to the schema\'s version', [null, $schema->version()], [$report['from'], $report['to']]);
check_same('DB-050 its rows in OdqSchema, one a version, with who applied them', $applied('test'),
    $db->rows('SELECT version, applied_by FROM OdqSchema ORDER BY version'));
check_same('DB-050 the database is at the code\'s version now', OdqMigrate::CURRENT, OdqMigrate::status($db));
check('DB-050 a random id of the database is made with it', preg_match('/^"[0-9a-f]{16}"$/', (string)$db->value("SELECT value FROM ServerState WHERE name = 'db_id'")) === 1);
// DB-151: the server's secrets come with the database, so that no part that runs adds one to the data later (a canonical
// dump taken before a part's first ask and one taken after were not the same bytes).
$made = array_column($db->rows('SELECT name, secret, made_at FROM ServerKey ORDER BY name'), null, 'name');
check_same("DB-151 the server's secrets are made with it, 64 hexadecimal digits each", ['admin_cookie', 'internal', 'secrets', 'site_cookie'],
    array_keys(array_filter($made, fn(array $r) => preg_match('/^[0-9a-f]{64}$/', (string)$r['secret']) === 1)));
// The parts' first asks: the figures' internal key (the worker's first look, a signed scrape) reads the one made.
require_once ODQ_REPO . '/server/game/src/data/metrics.php';
$asked = OdqMetrics::internalKey($db);
check_same("DB-151 the figures' first ask takes the internal key made with the database", (string)($made['internal']['secret'] ?? 'none'), $asked);
check_same('DB-151 and adds or changes no row', $made, array_column($db->rows('SELECT name, secret, made_at FROM ServerKey ORDER BY name'), null, 'name'));
$again = OdqMigrate::run($db, ['step0' => false, 'state' => $none]);
check_same('DB-050 the second run does nothing', [$newest, $newest, []], [$again['from'], $again['to'], $again['steps']]);
check_same('DB-050 and adds no row', $newest, (int)$db->value('SELECT COUNT(*) FROM OdqSchema'));

// ---------------------------------------------------------------------------------------------- DB-051 two at once

odq_test_empty($db);
$first = odq_test_spawn($process, ['migrate-hold', '1.5']);
check('DB-051 the first start holds the lock and migrates', wait_for($first, 'migrated'));
$second = odq_test_spawn($process, ['migrate']);
[$r1, $r2] = [result($first), result($second)];
check_same('DB-051 the first start migrated from nothing', [null, $newest], array_key_exists('from', $r1) ? [$r1['from'], $r1['to']] : $r1);
check_same('DB-051 the second found the database at its version and did nothing', [$newest, $newest, []],
    array_key_exists('from', $r2) ? [$r2['from'], $r2['to'], $r2['steps']] : $r2);
check('DB-051 after waiting for the first', ($r2['waited'] ?? 0) > 0.8, json_encode($r2));
check_same('DB-051 one row a version in OdqSchema, the first start\'s', $applied('first'),
    $db->rows('SELECT version, applied_by FROM OdqSchema ORDER BY version'));

// The lock given back when a migration ends, the connection still open (a part that migrates and then serves keeps it):
// another connection takes it at once.
$keeper = odq_test_db();
OdqMigrate::run($keeper, ['step0' => false, 'state' => odq_test_dir() . '/none', 'by' => 'keeper']);
$t0 = microtime(true);
$taken = 'taken';
try {
    $release = OdqMigrate::lock(OdqDb::open(odq_test_settings()->forTool(), 'opendmtq-test'), 0);
    $release();
} catch (OdqMigrateBusy $e) {
    $taken = 'busy';
}
check_same('DB-051 a migration gives its lock back as it ends, its connection still open', 'taken', $taken);
$keeper->close();

// ---------------------------------------------------------------------------------------------- DB-052 killed

$holder = odq_test_spawn($process, ['lock-forever']);
check('DB-052 a start holds the lock', wait_for($holder, 'locked'));
$t0 = microtime(true);
$busy = false;
try {
    OdqMigrate::lock(OdqDb::open(odq_test_settings()->forTool(), 'opendmtq-test'), 1);
} catch (OdqMigrateBusy $e) {
    $busy = true;
}
check('DB-052 another start waits for it (and gives up after its wait)', $busy && microtime(true) - $t0 >= 0.9);
// Killed: its connection (or its file's lock) goes with it.
$status = proc_get_status($holder[0]);
posix_kill($status['pid'], 9);
odq_test_wait($holder);
$t0 = microtime(true);
$release = OdqMigrate::lock(OdqDb::open(odq_test_settings()->forTool(), 'opendmtq-test'), 10);
$took = microtime(true) - $t0;
$release();
check('DB-052 a start killed while it held the lock frees it at once', $took < 2, sprintf('%.2f s', $took));

// ---------------------------------------------------------------------------------------------- DB-053 newer

$db->native('INSERT INTO ' . $db->q('OdqSchema') . ' (' . $db->q('version') . ', ' . $db->q('name') . ', ' . $db->q('applied_at') . ', '
    . $db->q('applied_by') . ") VALUES (99, '0.99.0: a release from the future', 1, 'test')");
check_same('DB-053 a database newer than the code is ahead of it', OdqMigrate::AHEAD, OdqMigrate::status($db));
$newer = null;
try {
    OdqMigrate::run($db, ['step0' => false, 'state' => $none]);
} catch (OdqMigrateNewer $e) {
    $newer = $e;
}
check('DB-053 the start refuses it', $newer !== null);
check_same('DB-053 with its version and the release that made it', [99, '0.99.0'], [$newer?->version, $newer?->release]);
check_same('DB-053 in the start\'s words', 'This database was prepared by a newer OpenDMTQ (version 99). Start OpenDMTQ 0.99.0 or newer.', $newer?->getMessage());
check_same('DB-053 and leaves it as it was', $newest + 1, (int)$db->value('SELECT COUNT(*) FROM OdqSchema'));

// ---------------------------------------------------------------------------------------------- DB-054 the files

odq_test_empty($db);
$state = odq_test_dir() . '/state';
mkdir("$state/signin-links", 0777, true);
mkdir("$state/live-rec", 0777, true);
$hash = hash('sha256', 'made-up-link-token');
$files = [
    'notice.json' => json_encode(['text' => 'Back at 9', 'until' => 0, 'at' => 1795400000, 'by' => 'owner']),
    'address.json' => json_encode(['host' => '192.168.1.10:8791']),
    'address-moved.json' => json_encode(['from' => '192.168.1.9:8791', 'to' => '192.168.1.10:8791', 'at' => 1795400000]),
    'port-moved.json' => json_encode(['from' => 80, 'to' => 8791, 'address' => '192.168.1.10', 'at' => 1795400000, 'said' => ['status']]),
    'admin-settings.json' => json_encode(['auto_backup' => false, 'owner_password_at' => 1795400000, 'maintenance_message' => '점검 중입니다']),
    'owner.pass' => "owner\npbkdf2_sha256\$120000\$c2FsdA\$aGFzaA\n",
    'owner-signed-out' => "1795400001\n",
    'download.key' => str_repeat('ab', 32) . "\n",
    'admin-session.key' => str_repeat('cd', 32),
    'admin-sessions.json' => json_encode(['made-up-session' => time() + 3600, 'run-out-session' => time() - 10]),
    "signin-links/$hash.json" => json_encode(['account' => 'ann', 'next' => '/opendmtq/me.php', 'expires' => time() + 60]),
    'signin-links/' . hash('sha256', 'old') . '.json' => json_encode(['account' => 'bob', 'next' => '', 'expires' => time() - 60]),
    'changes.log.1' => json_encode(['at' => 1795400000, 'what' => 'accounts_new:', 'target' => 'ann', 'named' => true, 'who' => 'owner']) . "\n",
    'changes.log' => json_encode(['at' => 1795400100, 'what' => 'game_player:', 'target' => 'two', 'named' => true, 'who' => 'owner', 'player' => 2, 'before' => 0, 'after' => 150]) . "\nnot json\n",
    'live-rec/limits.json' => json_encode(['cap_gb' => 12, 'days' => 7]),
];
foreach ($files as $name => $text) {
    file_put_contents("$state/$name", $text);
}
$report = OdqMigrate::run($db, ['step0' => false, 'state' => $state]);
$kv = fn(string $table, string $key, string $value) => array_column($db->rows("SELECT $key AS k, $value AS v FROM $table ORDER BY $key"), 'v', 'k');
$stateRows = $kv('ServerState', 'name', 'value');
check_same('DB-054 the notice, as its file had it', json_decode($files['notice.json'], true), json_decode($stateRows['notice'] ?? 'null', true));
check_same('DB-054 the address records', ['host' => '192.168.1.10:8791'], json_decode($stateRows['address'] ?? 'null', true));
check_same('DB-054 the move from port 80', json_decode($files['port-moved.json'], true), json_decode($stateRows['port_moved'] ?? 'null', true));
check_same("DB-054 the admin pages' settings, one row each", [false, 1795400000, '점검 중입니다'],
    [json_decode($stateRows['auto_backup'] ?? 'null'), json_decode($stateRows['owner_password_at'] ?? 'null'), json_decode($stateRows['maintenance_message'] ?? 'null')]);
$keys = $kv('ServerKey', 'name', 'secret');
check_same("DB-054 the owner's sign-in", ['name' => 'owner', 'pass' => 'pbkdf2_sha256$120000$c2FsdA$aGFzaA'], json_decode($keys['owner'] ?? 'null', true));
check_same('DB-054 the keys and the owner\'s sign-out', [str_repeat('ab', 32), str_repeat('cd', 32), '1795400001'],
    [$keys['site_cookie'] ?? null, $keys['admin_cookie'] ?? null, $keys['owner_signed_out_at'] ?? null]);
check_same("DB-054 the admin pages' sign-in that has not run out, by its hash", [hash('sha256', 'made-up-session')],
    array_column($db->rows('SELECT id_hash FROM AdminSession'), 'id_hash'));
check_same('DB-054 the one-time link that has not run out', [['hash' => $hash, 'account' => 'ann', 'next' => '/opendmtq/me.php']],
    $db->rows('SELECT hash, account, next FROM OneTimeLink'));
check_same('DB-054 the record of changes, oldest first, its line that is no JSON left out',
    [['what' => 'accounts_new:', 'named' => 1, 'extra' => null], ['what' => 'game_player:', 'named' => 1, 'extra' => '{"player":2,"before":0,"after":150}']],
    $db->rows('SELECT what, named, extra FROM AuditLog ORDER BY id'));
check_same("DB-054 the recordings' limits", ['rec_cap_gb' => '12', 'rec_days' => '7'], $kv('LiveSetting', 'name', 'value'));
$left = true;
foreach (array_keys($files) as $name) {
    $left = $left && is_file("$state/$name");
}
check('DB-054 the files stay where they were', $left);
// A second database brought up from the same files later, and this one migrated again: nothing twice.
$db->native('DELETE FROM ' . $db->q('OdqSchema'));
OdqMigrate::run($db, ['step0' => false, 'state' => $state]);
check_same('DB-054 run again, nothing comes twice', [1, 2, 1], [(int)$db->value('SELECT COUNT(*) FROM AdminSession'),
    (int)$db->value('SELECT COUNT(*) FROM AuditLog'), (int)$db->value('SELECT COUNT(*) FROM OneTimeLink')]);

// ---------------------------------------------------------------------------------------------- DB-055 cut short

odq_test_empty($db);
// A schema whose version 1 fails at its last step: nothing of the version is recorded, and the next run does it whole.
$doc = json_decode(file_get_contents(ODQ_REPO . '/server/schema/schema.json'), true);
$doc['migrations'][0]['steps'][] = ['do' => 'php', 'name' => 'no_such_step'];
file_put_contents(odq_test_dir() . '/broken.json', json_encode($doc));
$broken = OdqSchema::load(odq_test_dir() . '/broken.json');
$cut = false;
try {
    OdqMigrate::run($db, ['step0' => false, 'state' => $none, 'schema' => $broken]);
} catch (RuntimeException $e) {
    $cut = str_contains($e->getMessage(), 'no_such_step');
}
check('DB-055 a migration that fails stops with its reason', $cut);
check_same('DB-055 and records no version', null, $db->schemaVersion());
$whole = OdqMigrate::run($db, ['step0' => false, 'state' => $none]);
check_same('DB-055 the next start does it whole', [null, $newest], [$whole['from'], $whole['to']]);
check_same('DB-055 every table is there', count($schema->tableNames($dialect)), count(array_intersect(OdqMigrate::tablesOf($db), $schema->tableNames($dialect))));

// ---------------------------------------------------------------------------------------------- DB-182 from 0.12.0

odq_test_empty($db);
// 0.12.0's schema: this one without what came after version 1.
$doc = json_decode(file_get_contents(ODQ_REPO . '/server/schema/schema.json'), true);
$doc['version'] = 1;
$doc['migrations'] = array_slice($doc['migrations'], 0, 1);
$later = array_column(array_filter($doc['tables'], fn(array $t) => ($t['since'] ?? 0) > 1), 'name');
$doc['tables'] = array_values(array_filter($doc['tables'], fn(array $t) => ($t['since'] ?? 0) <= 1));
foreach ($doc['tables'] as &$table) {
    $table['columns'] = array_values(array_filter($table['columns'], fn(array $c) => ($c['since'] ?? 0) <= 1));
    // MySQL and MariaDB had each index's columns as the other databases have them.
    foreach ($table['indexes'] as &$index) {
        unset($index['mysql']);
    }
    unset($index);
}
unset($table);
file_put_contents(odq_test_dir() . '/version-1.json', json_encode($doc));
$old = OdqMigrate::run($db, ['step0' => false, 'state' => $none, 'by' => '0.12.0', 'schema' => OdqSchema::load(odq_test_dir() . '/version-1.json')]);
check_same('DB-182 a database of 0.12.0 is at version 1, without the sign-in providers\' tables', [1, [], OdqMigrate::BEHIND],
    [$old['to'], array_values(array_intersect($later, OdqMigrate::tablesOf($db))), OdqMigrate::status($db)]);
$my = in_array($dialect, ['mysql', 'mariadb'], true);
$board = ['user_id', 'played_at', 'pattern_id', 'score'];
if ($my) {
    check_same('DB-231 there the index of a month\'s ranking has no mark of a keyboard play', $board, OdqMigrate::indexColumnsOf($db, 'PlayLog', 'PlayLog_board'));
}
// A server's own rows there: an account, its token, a play, a setting; and the keys the version made.
$db->run("INSERT INTO SiteUser (name, pass, admin, created_at) VALUES ('Ann', 'a-made-up-hash', 1, 1)");
$db->run("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t1', 'script', 'read', 'h1', 'Ann', 0, 1)");
// Chart 1 played three times, failed once; the plays on 2 and 3, one of them failed, are older than the log.
foreach (['A', 'F', 'B'] as $grade) {
    $db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (1, 1, 1, '$grade', 1, 0, 1)");
}
foreach ([1 => 'A', 2 => 'F', 3 => 'S'] as $chart => $grade) {
    $db->run("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) VALUES ($chart, 1, 1, '$grade', 'N', 'N', 1)");
}
$db->run('INSERT INTO AchievementDate (user_id, achievement_id, earned_at) VALUES (1, 13, 5)');
$held = fn() => [$db->rows('SELECT name, pass, admin FROM SiteUser'), $db->rows('SELECT id, hash, admin FROM ApiToken'),
    $db->rows('SELECT user_id, score FROM PlayLog'), $db->rows('SELECT name, value FROM ServerState ORDER BY name'),
    $db->rows("SELECT name, secret FROM ServerKey WHERE name <> 'secrets' ORDER BY name")];
$before = $held();
$report = OdqMigrate::run($db, ['step0' => false, 'state' => $none, 'by' => '0.13.0']);
check_same('DB-182 it is brought to this release\'s version', [1, $newest, OdqMigrate::CURRENT], [$report['from'], $report['to'], OdqMigrate::status($db)]);
if ($my) {
    check_same('DB-231 the index of a month\'s ranking has it after the update', [...$board, 'keys'], OdqMigrate::indexColumnsOf($db, 'PlayLog', 'PlayLog_board'));
    $indexes = fn(OdqDb $of) => $of->native('SELECT index_name AS i, GROUP_CONCAT(column_name ORDER BY seq_in_index) AS c FROM information_schema.statistics
        WHERE table_schema = DATABASE() AND table_name = :t GROUP BY index_name ORDER BY index_name', [':t' => 'PlayLog'])->all();
    $new = odq_test_db(true);
    OdqMigrate::run($new, ['step0' => false, 'state' => $none]);
    check_same('DB-231 and the play log has the indexes of a new database', $indexes($new), $indexes($db));
    odq_test_empty($new);
}
check_same('DB-182 every version\'s row says which release applied it', ['0.12.0', '0.13.0'],
    array_column($db->rows('SELECT applied_by FROM OdqSchema WHERE version <= 2 ORDER BY version'), 'applied_by'));
check_same('DB-182 with the sign-in providers\' tables, empty', [$later, 0], [array_values(array_intersect($later, OdqMigrate::tablesOf($db))),
    array_sum(array_map(fn(string $t) => (int)$db->native('SELECT COUNT(*) AS n FROM ' . $db->q($t))->fetch()['n'], $later))]);
check_same('DB-182 everything it held is as it was, its keys among it', $before, $held());
check_same('DB-182 each best has how often its chart was played and cleared, and an achievement opens locks', [[[1, 3, 2], [2, 1, 0], [3, 1, 1]], [[13, 5, 1]]],
    array_map(fn(string $sql) => array_map(fn(array $r) => array_map(intval(...), array_values($r)), $db->rows($sql)),
        ['SELECT pattern_id, plays, clears FROM Play ORDER BY pattern_id', 'SELECT achievement_id, earned_at, counted FROM AchievementDate']));
check('DB-182 and the key of the providers\' secrets is made', preg_match('/^[0-9a-f]{64}$/', (string)$db->value("SELECT secret FROM ServerKey WHERE name = 'secrets'")) === 1);
// What the new tables hold a person by: the same subject at two providers is two people, the same at one is one; an
// account's ID in any letter case is the same account.
$link = "INSERT INTO IdentityLink (provider, subject, account, made_at) VALUES (:p, :s, :a, 1)";
$db->run($link, [':p' => 'p1', ':s' => str_repeat('s', 255), ':a' => 'Ann']);
$db->run($link, [':p' => 'p2', ':s' => str_repeat('s', 255), ':a' => 'ann']);
$twice = false;
try {
    $db->run($link, [':p' => 'p1', ':s' => str_repeat('s', 255), ':a' => 'bob']);
} catch (OdqDbError $e) {
    $twice = $e->kind === 'constraint';
}
check('DB-182 a provider\'s person has one account', $twice);
check_same('DB-182 an account\'s people are found whatever its letters\' case', 2, (int)$db->value("SELECT COUNT(*) FROM IdentityLink WHERE account = 'ANN'"));

// ---------------------------------------------------------------------------------------------- DB-056 two databases

$holder = odq_test_spawn($process, ['lock-forever']);
check('DB-056 a start holds the first database\'s lock', wait_for($holder, 'locked'));
$second = odq_test_db(true);
$t0 = microtime(true);
$report = OdqMigrate::run($second, ['step0' => false, 'state' => $none, 'wait' => 5]);
$took = microtime(true) - $t0;
posix_kill(proc_get_status($holder[0])['pid'], 9);
odq_test_wait($holder);
check_same('DB-056 a second database on the same server is migrated meanwhile', $newest, $report['to']);
check('DB-056 without waiting for the first one\'s lock', $report['waited'] < 1, sprintf('%.2f s', $report['waited']));
odq_test_empty($second);

// ---------------------------------------------------------------------------------------------- DB-057 a schema of its own

if ($dialect === 'pgsql') {
    // PostgreSQL's schema= option: the whole schema made in a schema of the database's own, its catalogue read there.
    $db->native('DROP SCHEMA IF EXISTS odqtest CASCADE');
    $db->native('CREATE SCHEMA odqtest');
    $in = odq_test_settings()->forTool();
    $in->schema = 'odqtest';
    $other = OdqDb::open($in, 'opendmtq-test');
    $report = OdqMigrate::run($other, ['step0' => false, 'state' => $none]);
    check_same('DB-057 schema=: migrated in a schema of its own', $newest, $report['to']);
    check_same('DB-057 every table is made there', count($schema->tableNames('pgsql')),
        (int)$db->value("SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'odqtest'"));
    $other->run("INSERT INTO GameSetting (name, value) VALUES ('where', 'odqtest')");
    check_same('DB-057 and the statements run there', 'odqtest', $other->value("SELECT value FROM GameSetting WHERE name = 'where'"));
    $other->close();
    $db->native('DROP SCHEMA odqtest CASCADE');
}

finish();

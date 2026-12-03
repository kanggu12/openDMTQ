<?php
/*
 * Made-up players, plays, accounts and broadcasts for the site's tests (tests/site/run.php), written through the data
 * layer into the database DATABASE_URL names, after emptying it and bringing it to the schema's version (the migrations,
 * as a start does): the same rows on every backend, so that the site's lists can be compared between them. The rows are
 * chosen for what the site's statements must get right: a second phone's row sharing its player's guid (counted once,
 * the older row's name), the server's check account and a row without a guid (never listed), a tie (the older account
 * first), a forged score (capped as the rankings cap it), a best without a grade (counted as SQLite counts it), keyboard
 * plays this month and before, a banned player, accounts in other letter cases, players on air.
 *
 * Times are taken from this month's first moment (the rankings' own month), so that every backend's run in the same
 * month sees the same months.
 *
 * Usage: DATABASE_URL=... php tests/site/seed.php
 */

// The data layer, its migrations, and the rankings' months (util.php: odq_month_start()).
require_once __DIR__ . '/../../server/game/src/data/db.php';
require_once __DIR__ . '/../../server/game/src/data/migrate.php';
require_once __DIR__ . '/../../server/game/src/config.php';
require_once __DIR__ . '/../../server/game/src/util.php';
// The emptying of a database, as the data layer's own tests do it.
require_once __DIR__ . '/../data/php/lib.php';

// The database under test, emptied of every table, then migrated to the schema's version (no SQLite step 0: a new file).
$db = OdqDb::open(OdqDbSettings::current()->forTool(), 'opendmtq-site-seed');
odq_test_empty($db);
OdqMigrate::run($db, ['step0' => false, 'by' => 'tests/site', 'state' => sys_get_temp_dir() . '/odq-site-none']);

// Now, as the run that compares this database with another gives it (OPENDMTQ_SITE_NOW), so that the two hold the very
// same times; this month's first moment, and each of the two months before.
$now = (int)(getenv('OPENDMTQ_SITE_NOW') ?: time());
$month = odq_month_start();
$last = odq_month_start(1);
$before = odq_month_start(2);

// The players: id, nickname, guid (text, as the game keeps it), device id. Rows 8 to 10 are the ones the lists must
// leave out or fold: a second phone of player 1 (its guid, a later id), the check account, a row with no guid.
$members = [
    [1, 'Sena', '1', 'dev-1'], [2, '민호', '2', 'dev-2'], [3, '유나', '3', 'dev-3'], [4, str_repeat('W', 20), '4', 'dev-4'],
    [5, 'Doyun', '5', 'dev-5'], [6, '', '6', 'dev-6'], [7, 'Riku', '7', 'dev-7'], [8, 'Sena on a phone', '1', 'dev-8'],
    [9, 'check', '9', OPENDMTQ_CHECK_UDID], [10, 'nobody', null, 'dev-10'], [11, 'Mia', '11', 'dev-11'],
];
foreach ($members as [$id, $name, $guid, $udid]) {
    $db->run('INSERT INTO Member (id, nickname, guid, puid, udid, code) VALUES (:id, :n, :g, :p, :u, :c)',
        [':id' => $id, ':n' => $name, ':g' => $guid, ':p' => "puid-$id", ':u' => $udid, ':c' => "code$id"]);
}

// Each player's bests (Play: chart, player's guid, score, grade, all combo, perfect, judgement, keyboard). Player 3 and
// player 11 tie on their total (11 is the newer account); player 4 has a forged score past the cap and a best without a
// grade; player 2's bests were set with the keyboard.
$bests = [
    [101, 1, 980000, 'S', 'Y', 'N', 985, 0], [102, 1, 951000, 'S', 'Y', 'Y', 1000, 0], [103, 1, 700000, 'B', 'N', 'N', 790, 0],
    [101, 2, 960000, 'S', 'N', 'N', 962, 1], [104, 2, 910000, 'A', 'N', 'N', 915, 1], [105, 2, 600000, 'C', 'N', 'N', 700, 0],
    [101, 3, 800000, 'B', 'N', 'N', 810, 0], [102, 3, 300000, 'D', 'N', 'N', 420, 0],
    [101, 11, 700000, 'B', 'N', 'N', 805, 0], [103, 11, 400000, 'D', 'N', 'N', 512, 0],
    [101, 4, 9999999999, 'S', 'Y', 'Y', 1000, 0], [104, 4, 500000, null, null, null, 640, 0],
    [102, 5, 990000, 'S', 'Y', 'N', 997, 0], [103, 6, 100000, 'D', 'N', 'N', 300, 0],
    // The check account's best: never counted.
    [101, 9, 999999, 'S', 'Y', 'Y', 1000, 0],
];
foreach ($bests as [$chart, $guid, $score, $grade, $ac, $pp, $judgement, $keys]) {
    $db->run('INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys)
              VALUES (:c, :u, :s, :g, :a, :p, :j, :k)',
        [':c' => $chart, ':u' => $guid, ':s' => $score, ':g' => $grade, ':a' => $ac, ':p' => $pp, ':j' => $judgement, ':k' => $keys]);
}

// The plays (PlayLog: player, chart, score, grade, judgement, record, when, keyboard): this month, last month and the one
// before, with records among them and the keyboard's now and then. Two plays of one player on one chart in one second
// (the later id wins the tie, as the board takes the first to get there).
$plays = [
    [1, 101, 950000, 'S', 960, 1, $month + 3600, 0], [1, 101, 980000, 'S', 985, 1, $month + 7200, 0], [1, 102, 951000, 'S', 1000, 1, $month + 9000, 0],
    [2, 101, 960000, 'S', 962, 1, $month + 4000, 1], [2, 104, 910000, 'A', 915, 1, $month + 4100, 1], [2, 104, 900000, 'A', 905, 0, $month + 4200, 0],
    [3, 101, 800000, 'B', 810, 1, $month + 5000, 0], [3, 101, 800000, 'B', 811, 0, $month + 5000, 1],
    [11, 101, 700000, 'B', 805, 1, $month + 6000, 0], [4, 101, 9999999999, 'S', 1000, 1, $month + 6500, 0],
    [5, 102, 990000, 'S', 997, 1, $month + 7000, 0], [9, 101, 999999, 'S', 1000, 1, $month + 7100, 0],
    [1, 103, 700000, 'B', 790, 1, $last + 3600, 0], [2, 105, 600000, 'C', 700, 1, $last + 3700, 1], [3, 102, 300000, 'D', 420, 1, $last + 3800, 0],
    [11, 103, 400000, 'D', 512, 1, $last + 3900, 0], [6, 103, 100000, 'D', 300, 1, $last + 4000, 0], [4, 104, 500000, null, 640, 1, $last + 4100, 0],
    [1, 101, 900000, 'A', 930, 1, $before + 100, 0], [2, 101, 950000, 'S', 955, 1, $before + 200, 1],
];
foreach ($plays as [$guid, $chart, $score, $grade, $judgement, $record, $at, $keys]) {
    $db->run('INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys)
              VALUES (:u, :c, :s, :g, :j, :r, :t, :k)',
        [':u' => $guid, ':c' => $chart, ':s' => $score, ':g' => $grade, ':j' => $judgement, ':r' => $record, ':t' => $at, ':k' => $keys]);
}

// The site's accounts (made on the Accounts page): one linked to player 1, one to none, one with admin rights linked to
// player 3, one switched off linked to player 2, one linked to the banned player 5, one more linked to none. Their
// passwords are made-up hashes
// of the site's own form (pbkdf2_sha256$rounds$salt$hash) of "pass-<name>", 1,000 rounds to keep the tests quick.
$accounts = [['Ann', 1, 0, 0], ['bob', null, 0, 0], ['Carol', 3, 1, 0], ['dave', 2, 0, 1], ['eve', 5, 0, 0], ['fred', null, 0, 0],
    ['gina', null, 1, 0], ['hugo', null, 1, 0]];
foreach ($accounts as [$name, $guid, $admin, $off]) {
    $salt = substr(hash('sha256', "salt-$name"), 0, 32);
    $pass = 'pbkdf2_sha256$1000$' . $salt . '$' . hash_pbkdf2('sha256', "pass-$name", hex2bin($salt), 1000, 64);
    $db->run('INSERT INTO SiteUser (name, pass, note, admin, created_at, off, guid) VALUES (:n, :p, :note, :a, :t, :o, :g)',
        [':n' => $name, ':p' => $pass, ':note' => '', ':a' => $admin, ':t' => $month, ':o' => $off, ':g' => $guid]);
}
// The last two's admin rights came from a sign-in service: gina's are over, hugo's last a while.
$db->run("UPDATE SiteUser SET admin_by = 'a-service', admin_until = :t WHERE name = 'gina'", [':t' => $now - 1]);
$db->run("UPDATE SiteUser SET admin_by = 'a-service', admin_until = :t WHERE name = 'hugo'", [':t' => $now + 86400]);
// Carol's API token, kept under her ID (it moves with a new ID); the owner's, which never does.
$db->run("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t1', 'nightly', 'read', 'h1', 'Carol', 0, :t)", [':t' => $month]);
$db->run("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('t2', 'owner', 'write', 'h2', 'Carol', 1, :t)", [':t' => $month]);

// Player 5 banned for good; player 6's ban ended a day ago (no ban any more).
$db->run('INSERT INTO PlayerBan (guid, reason, since, until, by) VALUES (5, :r, :s, NULL, :b)', [':r' => 'made-up reason', ':s' => $month, ':b' => 'admin']);
$db->run('INSERT INTO PlayerBan (guid, reason, since, until, by) VALUES (6, :r, :s, :u, :b)',
    [':r' => 'ended', ':s' => $last, ':u' => $now - 86400, ':b' => 'admin']);

// Broadcasts on for the server; players 1 and 2 switched on (2 in a song now), 3 switched off, 5 on but banned.
$db->run("INSERT INTO LiveSetting (name, value) VALUES ('on', '1')");
$db->run("INSERT INTO LiveSwitch (guid, live, token, playing, pattern_id, play_at) VALUES (1, 1, 'token-1', 0, NULL, NULL)");
$db->run("INSERT INTO LiveSwitch (guid, live, token, playing, pattern_id, play_at) VALUES (2, 1, 'token-2', 1, 104, :t)", [':t' => $now - 30]);
$db->run("INSERT INTO LiveSwitch (guid, live, token, playing, pattern_id, play_at) VALUES (3, 0, NULL, 0, NULL, NULL)");
$db->run("INSERT INTO LiveSwitch (guid, live, token, playing, pattern_id, play_at) VALUES (5, 1, 'token-5', 0, NULL, NULL)");

echo "seeded " . $db->dialect() . "\n";

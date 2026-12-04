<?php
/*
 * The site's changes on the database under test (DATABASE_URL, as tests/site/run.php sets it), on tests/site/seed.php's
 * rows: what the site writes, and what it decides from what is written, as one copy of the site and as several at the same
 * moment (processes of tests/site/attempt.php started together, as two browsers or two replicas would be).
 *
 *   PAGE-310  the sign-in's limit on wrong passwords, counted in the database: ten from one address, thirty at accounts
 *             with admin rights from everywhere, a right password giving its place back, ten minutes' worth, and no more
 *             let through by twenty attempts at once
 *   PAGE-311  the launcher's link of an account to its player: two accounts claiming one player at once, one gets it
 *   PAGE-312  MY PAGE's changes of an account: a new ID taken by two at once goes to one; a password changed only while
 *             it is the one checked; Sign out everywhere else
 *   LIVE-200  who is on air, as the live view notes it in the database with each upload and end: on air at once on a copy
 *             of the site that has none of the live view's files, off air at the end or 15 seconds after the last upload,
 *             every stream ended at the live view's start, and how long a broadcast has been on air from its recording
 *   PAGE-314  the one-time links (the PC client's My page, the admin API's), kept in the database: taken once, on any
 *             copy of the site; of two takings at once one gets it; run out, none; one the admin pages wrote, taken
 *   PAGE-316  the owner's site account as the admin pages keep it in the database: signs in, has its ID for itself, a new
 *             password taken by every copy of the site at once, and the owner's Sign out everywhere else kept there too;
 *             while nothing is kept there (no password set, or the admin pages not started on this database yet), the ID is
 *             the owner's all the same, as the server was told it
 *   PAGE-317  the owner's notice as the admin pages keep it in the database: on every copy of the site, gone at its end
 *   PAGE-318  MY PAGE's changes and the launcher's claims in the server's record of changes, in the database
 *   PAGE-319  a month that is over, kept while others play this month, and worked out again when one of its plays or a player goes
 *   PAGE-321  whatever is kept of the rankings and the song list while a read of it fails (a statement ended, the database gone for a moment): the next look
 *             has what is there, and a month that is over is not away until a player joins
 *   PAGE-322  the folder of the kept boards: the same players in another order are the same board, and the oldest boards go
 *   LIVE-201  the recordings' limits as the Broadcasts page keeps them among the broadcasts' settings
 *   LIVE-202  the in-game maintenance's last change, as the admin pages keep it in the database
 *   PAGE-315  the cookie's key, made once in the database: two copies of the site asking for it at once take the one that
 *             stayed, and a cookie one of them made signs the browser in on the other; a key the migrations took in from
 *             download.key signs as that file did
 *
 * Usage: DATABASE_URL=... php tests/site/changes.php   (run.php runs it; its lines as the other tests print them)
 */

// The checks' lines (the data layer's tests' own), then the rows, then the site as a page loads it.
require_once __DIR__ . '/../data/php/lib.php';
$seeded = shell_exec(escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg(__DIR__ . '/seed.php'));
check('PAGE-310 the rows for the changes are there', str_starts_with((string)$seeded, 'seeded '), (string)$seeded);
require __DIR__ . '/../../server/portal/lib.php';
require_once __DIR__ . '/../../server/portal/me_lib.php';
require_once __DIR__ . '/../../server/portal/client_lib.php';
$db = site_db();

/* Starts $n processes of attempt.php ($each($i) gives the i-th's arguments, $env($i) what its environment has besides
   this one's) at one moment, and returns their answers, one line each, in their order. */
function at_once(int $n, callable $each, ?callable $env = null): array
{
    // Half a second from now: every process is up and waiting by then.
    $start = (string)(int)(microtime(true) * 1e6 + 500000);
    $running = [];
    for ($i = 0; $i < $n; $i++) {
        $pipes = [];
        $p = proc_open(array_merge([PHP_BINARY, __DIR__ . '/attempt.php', $start], $each($i)), [1 => ['pipe', 'w'], 2 => ['pipe', 'w']],
            $pipes, null, ($env ? $env($i) : []) + getenv());
        $running[] = [$p, $pipes];
    }
    return array_map(fn($p) => trim(odq_test_wait($p)[0]), $running);
}

/* A made-up account of these tests' own: its name, linked to $guid (or none), with the password "pass-<name>". */
function account(OdqDb $db, string $name, ?int $guid = null, int $admin = 0): string
{
    $salt = substr(hash('sha256', "salt-$name"), 0, 32);
    $pass = 'pbkdf2_sha256$1000$' . $salt . '$' . hash_pbkdf2('sha256', "pass-$name", hex2bin($salt), 1000, 64);
    $db->run('INSERT INTO SiteUser (name, pass, note, admin, created_at, off, guid) VALUES (:n, :p, :note, :a, :t, 0, :g)',
        [':n' => $name, ':p' => $pass, ':note' => '', ':a' => $admin, ':t' => time(), ':g' => $guid]);
    return $pass;
}

// ---------------------------------------------------------------------------------------------- PAGE-310 the limit
$_SERVER['REMOTE_ADDR'] = '192.0.2.10';
$granted = 0;
for ($i = 0; $i < 12; $i++) {
    $granted += dl_attempt_begin('bob') !== null ? 1 : 0;
}
check_same('PAGE-310 ten wrong passwords from one address, then no more', 10, $granted);
check_same('PAGE-310 counted in the database, the site\'s door', 10, (int)$db->value("SELECT COUNT(*) FROM SignInTry WHERE door = 'site' AND address = '192.0.2.10'"));
$_SERVER['REMOTE_ADDR'] = '192.0.2.11';
check('PAGE-310 another address still signs in', dl_attempt_begin('bob') !== null);
// A right password gives its place back: nine more fit after it.
$right = dl_attempt_begin('bob');
dl_attempt_succeeded((string)$right);
$more = 0;
for ($i = 0; $i < 10; $i++) {
    $more += dl_attempt_begin('bob') !== null ? 1 : 0;
}
check_same('PAGE-310 a right password gives its place back', 9, $more);
// Refusals older than ten minutes count no more (and go).
$db->run("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES ('site', '192.0.2.12', 'old', 0, :t)", [':t' => time() - 600]);
for ($i = 0; $i < 9; $i++) {
    $db->run("INSERT INTO SignInTry (door, address, attempt, at_admin, at) VALUES ('site', '192.0.2.12', 'old', 0, :t)", [':t' => time() - 700]);
}
$_SERVER['REMOTE_ADDR'] = '192.0.2.12';
check('PAGE-310 ten refusals of more than ten minutes ago count no more', dl_attempt_begin('bob') !== null);
check_same('PAGE-310 and they are gone', 1, (int)$db->value("SELECT COUNT(*) FROM SignInTry WHERE address = '192.0.2.12'"));
// Thirty wrong passwords at accounts with admin rights, from thirty addresses: the next one at such an account, from yet
// another address, is refused; one at another account is not.
for ($i = 0; $i < 30; $i++) {
    $_SERVER['REMOTE_ADDR'] = "198.51.100.$i";
    dl_attempt_begin('Carol');
}
$_SERVER['REMOTE_ADDR'] = '198.51.100.99';
check('PAGE-310 the thirty-first at an account with admin rights is refused, from anywhere', dl_attempt_begin('Carol') === null);
check('PAGE-310 one at an account without them is not', dl_attempt_begin('bob') !== null);
// Twenty attempts from one address at the same moment, ten to each of two copies of the site (each with a run folder of
// its own, as two replicas have): ten are let through in all.
$runs = [odq_test_dir() . '/run-a', odq_test_dir() . '/run-b'];
foreach ($runs as $r) {
    @mkdir($r, 0777, true);
}
$answers = at_once(20, fn($i) => ['sign-in', '203.0.113.7', 'bob'], fn($i) => ['OPENDMTQ_RUN' => $runs[$i % 2]]);
check_same('PAGE-310 twenty attempts at once from one address to two copies of the site: ten let through', 10, count(array_keys($answers, 'granted', true)));
check_same('PAGE-310 and ten refused', 10, count(array_keys($answers, 'throttled', true)));

// ---------------------------------------------------------------------------------------------- PAGE-311 the claim
// Players 4, 6, 7 and 11 have no account; each round two new accounts claim one of them at the same moment.
foreach ([[4, 'dev-4'], [6, 'dev-6'], [7, 'dev-7'], [11, 'dev-11']] as $round => [$guid, $device]) {
    account($db, "race-$round-a");
    account($db, "race-$round-b");
    $answers = array_map(fn($a) => json_decode($a, true), at_once(2, fn($i) => ['claim', "race-$round-" . ($i ? 'b' : 'a'), $device]));
    $made = array_filter($answers, fn($a) => ($a['linked'] ?? false) && ($a['now'] ?? false));
    $taken = array_filter($answers, fn($a) => ($a['linked'] ?? true) === false && ($a['why'] ?? '') === 'taken');
    check_same("PAGE-311 two accounts claim player $guid at once: one is linked now", 1, count($made));
    check_same("PAGE-311 and the other hears the player is taken", 1, count($taken));
    check_same("PAGE-311 and the player has one account", 1, (int)$db->value('SELECT COUNT(*) FROM SiteUser WHERE guid = :g', [':g' => $guid]));
}
check_same('PAGE-311 a banned player is never claimed', ['linked' => false, 'why' => 'banned'],
    (function () use ($db) { account($db, 'race-ban'); return client_claim('race-ban', 'dev-5'); })());

// ---------------------------------------------------------------------------------------------- PAGE-312 MY PAGE
// Two accounts take one new ID at the same moment, in other letters each: one gets it, the other hears it is taken.
$a = account($db, 'name-a');
$b = account($db, 'name-b');
$answers = at_once(2, fn($i) => ['rename', $i ? 'name-b' : 'name-a', $i ? $b : $a, $i ? 'Wanted' : 'wanted']);
sort($answers);
check_same('PAGE-312 two renames to one ID at once: one moved, one taken', ['moved', 'taken'], $answers);
check_same('PAGE-312 one account has the ID, in its own letters', 1, (int)$db->value("SELECT COUNT(*) FROM SiteUser WHERE name = 'wanted'"));
// Carol's own API token moves with her new ID; the owner's token (owner = 1) stays.
$carol = (string)$db->value("SELECT pass FROM SiteUser WHERE name = 'Carol'");
// Who Carol is at a sign-in provider moves with her too, and another account's person stays another's.
foreach ([['s1', 'Carol'], ['s2', 'bob']] as [$subject, $account]) {
    $db->run("INSERT INTO IdentityLink (provider, subject, account, name, made_at) VALUES ('p', :s, :a, '', 1)", [':s' => $subject, ':a' => $account]);
}
check_same('PAGE-312 an account renamed', 'moved', me_rename('Carol', $carol, 'Carol2'));
check_same('SSO-054 its person at a sign-in provider under its new ID', ['s1' => 'Carol2', 's2' => 'bob'],
    array_column($db->rows('SELECT subject, account FROM IdentityLink ORDER BY subject'), 'account', 'subject'));
check_same('PAGE-312 its own token under its new ID', ['t1' => 'Carol2', 't2' => 'Carol'],
    array_column($db->rows('SELECT id, admin FROM ApiToken ORDER BY id'), 'admin', 'id'));
check('PAGE-312 its sign-ins from before end (their moment is the next second)', (int)$db->value("SELECT signed_out_at FROM SiteUser WHERE name = 'Carol2'") > time() - 2);
check_same('PAGE-312 a rename with a password changed meanwhile does nothing', 'failed', me_rename('Carol2', 'pbkdf2_sha256$1$00$' . str_repeat('0', 64), 'Carol3'));
// A password written only while it is the one checked.
$bob = (string)$db->value("SELECT pass FROM SiteUser WHERE name = 'bob'");
check('PAGE-312 a new password, the one checked still there', me_write_password('bob', $bob, 'pbkdf2_sha256$1000$aa$' . str_repeat('1', 64)));
check('PAGE-312 and not after another changed it', !me_write_password('bob', $bob, 'pbkdf2_sha256$1000$aa$' . str_repeat('2', 64)));
check_same('PAGE-312 the first new one stands', 'pbkdf2_sha256$1000$aa$' . str_repeat('1', 64), (string)$db->value("SELECT pass FROM SiteUser WHERE name = 'bob'"));

// ---------------------------------------------------------------------------------------------- LIVE-200 on air
// The seed's switches: players 1 and 2 on, 5 on but banned. Nobody has uploaded in this run's database yet.
$db->run('UPDATE LiveSwitch SET stream_at = NULL, stream_ended = NULL');
$elsewhere = fn() => at_once(1, fn($i) => ['onair'], fn($i) => ['OPENDMTQ_STATE' => odq_test_dir() . '/state-elsewhere'])[0];
@mkdir(odq_test_dir() . '/state-elsewhere', 0777, true);
check_same('LIVE-200 nobody uploading: nobody on air', '[]', $elsewhere());
// Player 1's phone sends a segment (as /live/upload stores one): on air on a copy of the site with none of its files.
check('LIVE-200 a segment stored', live_add_segment(1, 0, 2000, str_repeat("\0", 1880)));
check_same('LIVE-200 on air at once on another copy of the site, from the database', '[1]', $elsewhere());
check('LIVE-200 its time noted', abs((int)$db->value('SELECT stream_at FROM LiveSwitch WHERE guid = 1') - time()) <= 1);
// The phone ends the broadcast: off air at once.
live_end_stream(1);
check_same('LIVE-200 ended: off air at once', '[]', $elsewhere());
check('LIVE-200 its end noted', (int)$db->value('SELECT stream_ended FROM LiveSwitch WHERE guid = 1') > 0);
// Uploading again starts a new stream; a phone that goes silent is off air 15 seconds after its last segment.
check('LIVE-200 a new segment after the end', live_add_segment(1, 1, 2000, str_repeat("\0", 1880)));
check_same('LIVE-200 on air again', '[1]', $elsewhere());
// (12 seconds: the other copy asks a second or so later, its process started apart.)
$db->run('UPDATE LiveSwitch SET stream_at = :t WHERE guid = 1', [':t' => time() - 12]);
check_same('LIVE-200 12 seconds after its last segment: still on air', '[1]', $elsewhere());
$db->run('UPDATE LiveSwitch SET stream_at = :t WHERE guid = 1', [':t' => time() - 15]);
check_same('LIVE-200 15 seconds after: off air', '[]', $elsewhere());
// The banned player's phone uploading: never on air.
$db->run('UPDATE LiveSwitch SET stream_at = :t, stream_ended = NULL WHERE guid IN (1, 5)', [':t' => time()]);
check_same('LIVE-200 a banned player uploading is not on air', '[1]', $elsewhere());
// The live view's start empties its window: every stream the database has going ended.
live_window_cleared();
check_same('LIVE-200 the live view started again: nobody on air', '[]', $elsewhere());
check_same('LIVE-200 every stream of before ended', 0, (int)$db->value('SELECT COUNT(*) FROM LiveSwitch WHERE stream_at IS NOT NULL AND stream_ended IS NULL'));
// How long a broadcast has been on air: from the recording it goes into, the newest of the player's still open.
@mkdir(LIVE_REC_DIR . '/2/1700000000', 0777, true);
@mkdir(LIVE_REC_DIR . '/2/1700000100', 0777, true);
touch(LIVE_REC_DIR . '/2/1700000100/.open');
@mkdir(LIVE_REC_DIR . '/2/1700000200', 0777, true);
check_same('LIVE-200 the recording a broadcast goes into: the open one', 1700000100, live_rec_current(2));
check_same('LIVE-200 none for a player recording nothing', 0, live_rec_current(3));

// ---------------------------------------------------------------------------------------------- PAGE-314 the links
$token = once_issue('Ann', '/opendmtq/me.php');
check('PAGE-314 a link made', is_string($token) && strlen($token) === 43);
check_same('PAGE-314 kept under its hash alone', 1, (int)$db->value('SELECT COUNT(*) FROM OneTimeLink WHERE hash = :h AND account = :a',
    [':h' => hash('sha256', (string)$token), ':a' => 'Ann']));
// Taken on another copy of the site (a state folder of its own), once.
$other = fn(string $t) => at_once(1, fn($i) => ['take', $t], fn($i) => ['OPENDMTQ_STATE' => odq_test_dir() . '/state-elsewhere'])[0];
check_same('PAGE-314 taken on another copy of the site', 'Ann', $other((string)$token));
check_same('PAGE-314 and not again', 'none', $other((string)$token));
// Two takings of one link at the same moment: one gets it.
$token = (string)once_issue('Ann', '/opendmtq/me.php');
$answers = at_once(2, fn($i) => ['take', $token]);
sort($answers);
check_same('PAGE-314 two takings at once: one signs in', ['Ann', 'none'], $answers);
// Run out: nothing (and gone with the next link made).
$token = (string)once_issue('Ann', '/opendmtq/me.php');
$db->run('UPDATE OneTimeLink SET expires = :t WHERE hash = :h', [':t' => time() - 1, ':h' => hash('sha256', $token)]);
check_same('PAGE-314 a link run out signs nobody in', null, once_take($token));
// One the admin pages wrote (site_links.py: the same row), taken by the site's sign-in page.
$admins = rtrim(strtr(base64_encode(random_bytes(32)), '+/', '-_'), '=');
$db->run('INSERT INTO OneTimeLink (hash, account, next, expires) VALUES (:h, :a, :n, :e)',
    [':h' => hash('sha256', $admins), ':a' => 'Carol2', ':n' => '/opendmtq/ranking.php', ':e' => time() + 60]);
check_same('PAGE-314 a link the admin pages wrote, taken', ['account' => 'Carol2', 'next' => '/opendmtq/ranking.php'], once_take($admins));
check('PAGE-314 no file beside the database holds them', !is_dir(odq_state_dir() . '/signin-links'));

// ---------------------------------------------------------------------------------------------- PAGE-315 the key
// Two copies of the site, each with a state folder of its own (as two replicas have), make Ann's cookie at the same
// moment: a third, with yet another, takes both.
$states = [odq_test_dir() . '/state-a', odq_test_dir() . '/state-b', odq_test_dir() . '/state-c'];
foreach ($states as $st) {
    @mkdir($st, 0777, true);
}
$db->run("DELETE FROM ServerKey WHERE name = 'site_cookie'");
$cookies = at_once(2, fn($i) => ['cookie', 'Ann'], fn($i) => ['OPENDMTQ_STATE' => $states[$i]]);
check_same('PAGE-315 the key made once, by one of the two', 1, (int)$db->value("SELECT COUNT(*) FROM ServerKey WHERE name = 'site_cookie'"));
$who = at_once(2, fn($i) => ['who', $cookies[$i]], fn($i) => ['OPENDMTQ_STATE' => $states[2]]);
check_same('PAGE-315 a cookie of either copy signs the browser in on a third', ['Ann', 'Ann'], $who);
check('PAGE-315 no file beside the database holds it', !is_file($states[0] . '/download.key') && !is_file($states[2] . '/download.key'));
// The key of a server from before 0.12.0, as the migrations take download.key's text in: a cookie signed with it as the
// site of then signed one stays good.
$db->run("UPDATE ServerKey SET secret = :s WHERE name = 'site_cookie'", [':s' => str_repeat('ab', 32)]);
$ann = $db->row("SELECT name, pass FROM SiteUser WHERE name = 'Ann'");
$expires = (string)(time() + 86400);
$then = $expires . '.' . bin2hex($ann['name']) . '.' . hash_hmac('sha256', "$expires|{$ann['name']}|{$ann['pass']}",
    hash_hmac('sha256', 'opendmtq-site', str_repeat('ab', 32), true));
check_same('PAGE-315 a cookie signed with the key of before signs in', ['Ann'], at_once(1, fn($i) => ['who', $then]));

// ---------------------------------------------------------------------------------------------- PAGE-316 the owner
// The owner's account as the admin pages write it (at their start, from .env, and on the Server page's new password).
$ownerPass = function (string $password): string {
    $salt = random_bytes(16);
    return 'pbkdf2_sha256$1000$' . bin2hex($salt) . '$' . hash_pbkdf2('sha256', $password, $salt, 1000, 64);
};
// (Each look in a request of its own, as a page is: a request reads the owner once.)
$one = fn(array $args) => at_once(1, fn($i) => $args)[0];
server_key_set('owner', json_encode(['name' => 'boss', 'pass' => $ownerPass('owner-pass-1')]));
check_same('PAGE-316 the owner signs in with the password the admin pages keep', 'boss', $one(['check', 'boss', 'owner-pass-1']));
$found = json_decode($one(['account', 'BOSS']), true);
check_same('PAGE-316 by its ID in any letter case, with admin rights, on, linked to no player', ['boss', 1, 0, null],
    [$found['name'] ?? null, $found['admin'] ?? null, $found['off'] ?? null, array_key_exists('guid', (array)$found) ? $found['guid'] : 'x']);
account($db, 'Boss2');
check_same('PAGE-316 an account of the table never has the owner\'s ID', 'boss', json_decode($one(['account', 'Boss']), true)['name'] ?? null);
$ownerCookie = at_once(1, fn($i) => ['cookie', 'boss'])[0];
check_same('PAGE-316 its cookie signs it in on another copy of the site', 'boss',
    at_once(1, fn($i) => ['who', $ownerCookie], fn($i) => ['OPENDMTQ_STATE' => odq_test_dir() . '/state-elsewhere'])[0]);
// A new password on the Server page: every copy takes it at once, the old cookie (signed with the old one) nowhere.
server_key_set('owner', json_encode(['name' => 'boss', 'pass' => $ownerPass('owner-pass-2')]));
check_same('PAGE-316 a new password: the old one signs in nowhere', ['nobody', 'nobody'],
    at_once(2, fn($i) => ['who', $ownerCookie], fn($i) => ['OPENDMTQ_STATE' => $states[$i]]));
check('PAGE-316 and the new one signs in', at_once(1, fn($i) => ['cookie', 'boss'])[0] !== '');
// The owner's Sign out everywhere else (MY PAGE): the moment kept in the database, every cookie of before ended.
$before = $one(['cookie', 'boss']);
[$said, $after] = explode(' ', $one(['signout', $before]), 2) + [1 => ''];
check_same('PAGE-316 the owner signs out everywhere else', '""', $said);
check('PAGE-316 its moment kept in the database', (int)$db->value("SELECT secret FROM ServerKey WHERE name = 'owner_signed_out_at'") > time() - 3);
check_same('PAGE-316 a cookie of before signs in nowhere', 'nobody', $one(['who', $before]));
check_same('PAGE-316 this browser\'s own, made again, still signs in', 'boss', $one(['who', $after]));
check('PAGE-316 no file beside the database holds the owner', !is_file(odq_state_dir() . '/owner.pass') && !is_file(odq_state_dir() . '/owner-signed-out'));
// Nothing kept of the owner: no account may take the ID on MY PAGE for that (before, it could, and the owner's own sign-in
// was then in its way). The ID is the one the server was told (ADMIN_USER), "admin" where it was told none.
$db->run("DELETE FROM ServerKey WHERE name = 'owner'");
account($db, 'newcomer');
$as = fn(string $owner, string $new, string $now = 'newcomer') => at_once(1, fn($i) => ['new-id', $now, 'pass-newcomer', $new], fn($i) => ['ADMIN_USER' => $owner])[0];
check_same('PAGE-316 without it, no account takes the owner\'s ID', '["id","me.id_taken"]', $as('boss', 'BOSS'));
check_same('PAGE-316 nor "admin" where no other ID is set', '["id","me.id_taken"]', $as('', 'Admin'));
check_same('PAGE-316 and "admin" is an ID as any other where the owner\'s is another', '""', $as('boss', 'admin'));

// ---------------------------------------------------------------------------------------------- PAGE-317 the notice
// A notice file beside the database is no notice (0.12.0 reads it no more); the row the admin pages write is.
file_put_contents(odq_state_dir() . '/notice.json', json_encode(['text' => 'From a file', 'until' => null, 'at' => time(), 'by' => 'owner']));
$db->run("DELETE FROM ServerState WHERE name = 'notice'");
check_same('PAGE-317 no notice kept: none shown (a file beside the database is not read)', 'null', $one(['notice']));
$db->run('INSERT INTO ServerState (name, value, changed_at) VALUES (:n, :v, :t)', [':n' => 'notice', ':t' => time(),
    ':v' => json_encode(['text' => '  Back at nine, 아홉 시에 돌아옵니다  ', 'until' => time() + 3600, 'at' => time(), 'by' => 'owner'], JSON_UNESCAPED_UNICODE)]);
$shown = at_once(2, fn($i) => ['notice'], fn($i) => ['OPENDMTQ_STATE' => $states[$i]]);
check_same('PAGE-317 the notice on two copies of the site, its words as one line', array_fill(0, 2,
    json_encode(['text' => 'Back at nine, 아홉 시에 돌아옵니다', 'id' => substr(hash('sha256', 'Back at nine, 아홉 시에 돌아옵니다'), 0, 12)])),
    array_map(fn($j) => json_encode(json_decode($j, true)), $shown));
$db->run("UPDATE ServerState SET value = :v WHERE name = 'notice'", [':v' => json_encode(['text' => 'Ended', 'until' => time() - 1])]);
check_same('PAGE-317 past its end: none', 'null', $one(['notice']));
$db->run("UPDATE ServerState SET value = :v WHERE name = 'notice'", [':v' => json_encode(['text' => 'No end', 'until' => null])]);
check_same('PAGE-317 one without an end stays', 'No end', json_decode($one(['notice']), true)['text'] ?? null);

// ---------------------------------------------------------------------------------------------- PAGE-318 the record
$noted = (int)$db->value('SELECT COUNT(*) FROM AuditLog');
$annCookie = $one(['cookie', 'Ann']);
[$said] = explode(' ', $one(['signout', $annCookie]), 2);
$row = $db->row("SELECT what, target, named, who FROM AuditLog WHERE what = 'site:signout' ORDER BY id DESC LIMIT 1");
check_same('PAGE-318 MY PAGE\'s change in the record of changes, by the account', ['""', ['what' => 'site:signout', 'target' => 'Ann', 'named' => 1, 'who' => 'Ann']], [$said, $row]);
$claims = (int)$db->value("SELECT COUNT(*) FROM AuditLog WHERE what = 'site:claim'");
check('PAGE-318 the launcher\'s claims are there too', $claims >= 4, "$claims");
check('PAGE-318 one row a change, in the database alone', (int)$db->value('SELECT COUNT(*) FROM AuditLog') === $noted + 1
    && !is_file(odq_state_dir() . '/changes.log'));

// ---------------------------------------------------------------------------------------------- PAGE-319 a month that is over
$last = [odq_month_start(1), odq_month_start()];
$plays = function (int $guid, int $chart, int $score, int $at) use ($db): void {
    $db->run('INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:g, :c, :s, :r, 900, 0, :t)',
        [':g' => $guid, ':c' => $chart, ':s' => $score, ':r' => 'A', ':t' => $at]);
};
// Three players of last month, the first of them with the most by far.
foreach ([[5101, 2000000000], [5102, 1900000000], [5103, 1800000000]] as [$guid, $score]) {
    $db->run("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (:i, :n, :g, :p, :u)", [':i' => $guid, ':n' => "Month $guid", ':g' => (string)$guid, ':p' => (string)$guid, ':u' => "month-$guid"]);
    $plays($guid, 1, $score, $last[0] + 100);
    $plays($guid, 2, $score, $last[0] + 200);
}
$made = 0;
$ask = function (array $month) use ($db, &$made): int {
    return odq_kept_of_month($db, $month[0], $month[1], 'a test', function () use (&$made) {
        return [++$made];
    })[0];
};
$first = fn(): array => array_map(fn($p) => [$p['id'], $p['score']], month_players($db, $last[0], $last[1], 3));
$three = [[5101, 4000000000], [5102, 3800000000], [5103, 3600000000]];
check_same('PAGE-319 last month\'s first three', [$three, 1], [$first(), $ask($last)]);
$stamp = odq_board_stamp($db);
$plays(5103, 3, 2000000000, time());
check('PAGE-319 a play of this month raises the rankings\' change number', odq_board_stamp($db) > $stamp);
check_same('PAGE-319 and last month is as it was kept', [$three, 1], [$first(), $ask($last)]);
check_same('PAGE-319 this month is worked out each time it is asked for', [2, 3], [$ask([$last[1], PHP_INT_MAX]), $ask([$last[1], PHP_INT_MAX])]);
check_same('PAGE-319 with the new play', 2000000000, array_column(month_players($db, $last[1], PHP_INT_MAX), 'score', 'id')[5103] ?? null);
// A player reset: their plays go, the player stays. Then one deleted.
$db->run('DELETE FROM PlayLog WHERE user_id = 5101');
check_same('PAGE-319 a player who was reset is on last month\'s list no more', [[5102, 3800000000], [5103, 3600000000]], array_slice($first(), 0, 2));
check_same('PAGE-319 for it was worked out again', 4, $ask($last));
$db->run("DELETE FROM Member WHERE guid = '5102'");
check_same('PAGE-319 nor one who was deleted', [5103, 3600000000], $first()[0]);
check_same('PAGE-319 whatever was left of their plays', [5, 5], [$ask($last), $ask($last)]);
check_same('PAGE-319 whether anybody has a best at all is asked without adding them up', [true, true],
    [anybody_played($db), count(array_filter(players($db), fn($p) => $p['charts'] > 0)) > 0]);
$db->run('DELETE FROM PlayLog WHERE user_id IN (5102, 5103)');
$db->run("DELETE FROM Member WHERE guid = '5103'");

// ---------------------------------------------------------------------------------------------- PAGE-321 a read that failed
$raise = fn() => $db->run("UPDATE Member SET nickname = nickname WHERE guid = '1'");
/* $ask with a table of the database away: its reads fail as they do where the database ends a statement or is gone for a moment. */
$without = function (string $table, callable $ask) use ($db) {
    [$here, $there] = [$db->q($table), $db->q("{$table}Away")];
    $db->native("ALTER TABLE $here RENAME TO $there");
    try {
        return $ask();
    } finally {
        $db->native("ALTER TABLE $there RENAME TO $here");
    }
};
$kinds = [
    'the rankings' => ['Play', fn() => array_map(fn($p) => [$p['id'], $p['total'], $p['rank'], $p['keys']], players($db))],
    'the best on the front page' => ['Play', fn() => array_map(fn($p) => [$p['id'], $p['total'], $p['keys']], top_players($db, 3))],
    "the keyboard's bests" => ['Play', fn() => keys_bests($db)],
    'the records on each chart' => ['Play', fn() => array_column(chart_records($db), 'n', 'pattern_id')],
    'this month' => ['PlayLog', fn() => array_map(fn($p) => [$p['id'], $p['score'], $p['keys']], month_players($db, odq_month_start(), PHP_INT_MAX))],
    'the month before' => ['PlayLog', fn() => array_map(fn($p) => [$p['id'], $p['score'], $p['keys']], month_players($db, $last[0], $last[1], 3))],
    "the month's keyboard plays" => ['PlayLog', fn() => month_keys($db, $last[0], $last[1], range(1, 9))],
];
foreach ($kinds as $what => [$table, $ask]) {
    $raise();
    $is = $ask();
    $raise();
    $failed = $without($table, $ask);
    check("PAGE-321 $what: something is there, and not while its read fails", $is !== [] && $failed !== $is, json_encode([$is, $failed]));
    check_same("PAGE-321 $what, at the next look", $is, $ask());
}
// The one statement ended, with the month's plays and the players counted before it.
foreach (['a month that is over' => [$last[0], $last[1]], 'this month' => [$last[1], PHP_INT_MAX]] as $what => $month) {
    $ended = true;
    $make = function () use ($db, &$ended) {
        $sql = $ended ? 'SELECT n FROM NoSuchTable' : 'SELECT 7 AS n';
        $ended = false;
        return array_column(rows($db, $sql), 'n');
    };
    $look = fn() => odq_kept($db, "a read that fails $what", fn() => odq_kept_of_month($db, $month[0], $month[1], 'a read that fails', $make));
    check_same("PAGE-321 $what whose one statement was ended: nothing then, all of it at the next look, and kept", [[], [7], [7]], [$look(), $look(), $look()]);
}

// ---------------------------------------------------------------------------------------------- PAGE-322 the folder of the boards
$boards = odq_run_dir() . '/boards';
$count = fn() => count(glob("$boards/*.kept"));
@mkdir($boards, 0700, true);
month_keys($db, $last[0], $last[1], [1, 2, 3, 4, 5, 6, 7]);
$of = $count();
foreach ([[7, 6, 5, 4, 3, 2, 1], [2, 1, 3, 4, 5, 7, 6], [1, 3, 2, 4, 5, 6, 7]] as $order) {
    month_keys($db, $last[0], $last[1], $order);
}
check_same('PAGE-322 the same players in three other orders are the same board', $of, $count());
// As many as are kept and twenty more, each two seconds younger than the one before; the first of them is asked for in between.
$kept = fn(int $i) => odq_kept_here($db, "board $i", fn() => [$i], 0);
$file = fn(int $i) => "$boards/" . md5("board $i") . '.kept';
$there = fn(array $of) => array_map(fn(int $i) => is_file($file($i)), $of);
for ($i = 1; $i <= OPENDMTQ_BOARDS - 1; $i++) {
    $kept($i);
    touch($file($i), time() - 4000 + 2 * $i);
}
file_put_contents("$boards/half.kept.4711", 'x');
touch("$boards/half.kept.4711", time() - 4000);
$kept(1);
for ($i = OPENDMTQ_BOARDS; $i <= OPENDMTQ_BOARDS + 20; $i++) {
    $kept($i);
    touch($file($i), time() - 4000 + 2 * $i);
}
check_same('PAGE-322 so many boards stay, the oldest go with their locks', [OPENDMTQ_BOARDS, OPENDMTQ_BOARDS, [false, false], [true, true]],
    [$count(), count(glob("$boards/*.lock")), $there([2, 3]), $there([OPENDMTQ_BOARDS, OPENDMTQ_BOARDS + 20])]);
check_same('PAGE-322 one that is asked for stays, and half a board goes', [[true], false], [$there([1]), is_file("$boards/half.kept.4711")]);

// ---------------------------------------------------------------------------------------------- LIVE-201 the limits
// Three closed recordings of 40, 20 and 1 days ago; the owner's limit of 10 days (a limits.json saying 100 is not read).
foreach ([40, 20, 1] as $days) {
    $id = time() - $days * 86400;
    @mkdir(LIVE_REC_DIR . "/7/$id", 0777, true);
    file_put_contents(LIVE_REC_DIR . "/7/$id/meta.json", json_encode(['guid' => 7, 'id' => $id, 'started' => $id, 'ended' => $id + 60,
        'duration_ms' => 60000, 'size' => 1000, 'segments' => 30, 'songs' => []]));
}
file_put_contents(LIVE_REC_DIR . '/limits.json', json_encode(['cap_gb' => 20, 'days' => 100]));
$db->run("INSERT OR REPLACE INTO LiveSetting (name, value) VALUES ('rec_days', '10')");
// (Player 7's alone: the other recordings above are a broadcast's still open, which no limit cuts.)
$left = array_column(array_filter(json_decode($one(['enforce']), true) ?: [], fn($r) => $r[0] === 7), 1);
check_same('LIVE-201 the owner\'s limit in days, as the broadcasts\' settings keep it: the recording of a day ago stays', 1,
    count(array_filter($left, fn($id) => $id > time() - 2 * 86400)));
check_same('LIVE-201 and those of 20 and 40 days ago go', [], array_values(array_filter($left, fn($id) => $id < time() - 10 * 86400)));

// ---------------------------------------------------------------------------------------------- LIVE-202 maintenance
// A maintenance.json in the overlay is not read; the row the admin pages write is.
@mkdir(odq_custom_dir(), 0777, true);
@file_put_contents(odq_custom_dir() . '/maintenance.json', json_encode(['id' => 5, 'kind' => 'on', 'on' => true, 'message' => 'file', 'at' => 1]));
$db->run("DELETE FROM ServerState WHERE name = 'maintenance'");
check_same('LIVE-202 no change kept: none', 'null', $one(['maintenance']));
$stamp = ['id' => 1795400000, 'kind' => 'on', 'on' => true, 'message' => '점검 중', 'at' => time(), 'since' => 1795400000];
$db->run('INSERT INTO ServerState (name, value, changed_at) VALUES (:n, :v, :t)',
    [':n' => 'maintenance', ':v' => json_encode($stamp, JSON_UNESCAPED_UNICODE), ':t' => time()]);
check_same('LIVE-202 the change the admin pages keep, as the live view reads it', $stamp, json_decode($one(['maintenance']), true));

finish();

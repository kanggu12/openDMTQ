<?php
/*
 * DB-120 to DB-135: the game server's own code (server/game/src) on the database the data tests are given, each scenario's
 * results against the same scenario's on SQLite, where the server ran alone before 0.12.0: the request's values compared
 * with the players' text and number columns, a save's best row through a run of saves, the sign-ins' trim, the ban's notice,
 * the live view's marks, the month's board with its ties, the rankings' change number, the transfer code, the platform's
 * login and its numbers, the shop, the achievements' dates, the live view's song, the start's address record, the players'
 * names on the rankings, a chart's price, the items equipped and a name. Each scenario runs the server's own functions in
 * a process of its own on a database made from nothing (SQLite: the start's step 0 and the versions, as a start makes it;
 * a network database: the versions), with a song list and a catalog of its own (made up). tests/data/game.sh runs it on
 * every backend (tests/data/run.sh).
 *
 * Usage: php tests/game/backends.php                (OPENDMTQ_TEST_DATABASE_URL: the backend; none: SQLite against itself)
 *        php tests/game/backends.php --scenarios    (the scenarios on DATABASE_URL, as one JSON line: the processes above)
 */

require __DIR__ . '/../data/php/lib.php';
// The data layer itself (lib.php loads its settings and its rewriter): the database's handle.
require_once ODQ_REPO . '/server/game/src/data/db.php';

if (($argv[1] ?? '') === '--scenarios') {
    scenarios();
    exit(0);
}

/* The scenarios on $url (a database emptied first), in a process of their own: their results by name, or why it failed. */
function scenarios_on(string $url): array
{
    // The made-up song list and catalog, and a run folder, in a folder of the run's own.
    $dir = odq_test_dir() . '/' . bin2hex(random_bytes(4));
    @mkdir("$dir/custom", 0777, true);
    @mkdir("$dir/run", 0777, true);
    file_put_contents("$dir/custom/songList.json", json_encode([
        ['song_id' => 1, 'name' => 'One', 'song_patterns' => [['pattern_id' => 11, 'line' => 3, 'signature' => 1],
            ['pattern_id' => 12, 'line' => 4, 'signature' => 2]]],
        ['song_id' => 2, 'name' => 'Two', 'song_patterns' => [['pattern_id' => 21, 'line' => 3, 'signature' => 1],
            ['pattern_id' => 61, 'line' => 5, 'signature' => 3]]],
    ]));
    // As protocol.sh's: an item everyone has, notes for MAX POINT nobody has at first, a pack of MAX POINT for Q, a chart
    // that costs MAX POINT.
    file_put_contents("$dir/custom/catalog.json", json_encode(['items' => [30001, 30002], 'unlock_product' => null,
        'point_charts' => [['pattern_id' => 61, 'song_id' => 2, 'point_type' => 1, 'point_value' => 350]],
        'products' => ['90001' => ['item' => 90001, 'kind' => 'N', 'point' => 2000, 'cash' => 0, 'amount' => 0],
                       '90002' => ['item' => 90002, 'kind' => 'N', 'point' => 2000, 'cash' => 0, 'amount' => 0],
                       '50001' => ['item' => 50001, 'kind' => 'M', 'point' => 0, 'cash' => 10, 'amount' => 2500]]]));
    $env = getenv() + [];
    $env['DATABASE_URL'] = $url;
    $env['OPENDMTQ_CUSTOM'] = "$dir/custom";
    $env['OPENDMTQ_CONTENT'] = "$dir/content";
    $env['OPENDMTQ_RUN'] = "$dir/run";
    $env['OPENDMTQ_STATE'] = $dir;
    $env['TZ'] = 'Asia/Seoul';
    $p = proc_open([PHP_BINARY, __FILE__, '--scenarios'], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, $env);
    $out = stream_get_contents($pipes[1]);
    $err = stream_get_contents($pipes[2]);
    $code = proc_close($p);
    $results = json_decode(trim($out), true);
    return is_array($results) && $code === 0 ? $results : ['failed' => "exit $code: " . substr($out . $err, 0, 600)];
}

/* In the scenarios' own process: the database made from nothing, then each scenario, its results as one JSON line. */
function scenarios(): void
{
    $settings = OdqDbSettings::current();
    $tool = OdqDb::open($settings->forTool(), 'opendmtq-test');
    // From nothing: a network database emptied; SQLite a new file, its start's step 0 and the versions, as a start makes it.
    odq_test_empty($tool);
    require_once ODQ_REPO . '/server/game/src/data/migrate.php';
    // What the start's step says ("created an empty database") is not this process's answer, which is its one JSON line.
    ob_start();
    OdqMigrate::run($tool, ['state' => '/nonexistent', 'by' => 'backends.php']);
    ob_end_clean();
    $tool->close();
    // The game server's own code, on the request's own handle (OdqDb::main(): DATABASE_URL), as a request runs it.
    require_once ODQ_REPO . '/server/game/src/rpc.php';
    require_once ODQ_REPO . '/server/game/src/platform.php';
    $out = [];
    foreach (['compared', 'save', 'trim', 'ban_notice', 'live_marks', 'board', 'stamp', 'transfer', 'login', 'shop',
              'achievements', 'live_seen', 'address', 'profiles', 'chart_price', 'slots_name'] as $name) {
        try {
            $out[$name] = ('scenario_' . $name)(odq_db());
        } catch (Throwable $e) {
            $out[$name] = ['threw' => get_class($e) . ': ' . $e->getMessage()];
        }
    }
    echo json_encode($out, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), "\n";
}

/* A player's account as the platform's login makes one: id, guid and puid the number, a device id and a code of its own. */
function member(OdqDb $db, int $id, string $name, ?string $guid = null, ?string $udid = null): void
{
    $db->run('INSERT INTO Member (id, nickname, guid, puid, udid, code) VALUES (:id, :n, :g, :g, :u, :c)',
        [':id' => $id, ':n' => $name, ':g' => $guid ?? (string)$id, ':u' => $udid ?? "phone-$id", ':c' => sprintf('c%09d', $id)]);
}

/* A sign-in of the player's game, as the game's login leaves it, taken as this request's own (what a signed call is). */
function signed_in(OdqDb $db, int $guid): void
{
    $db->run('INSERT INTO SignIn (access, puid, at, key, guid) VALUES (:a, :p, :t, :k, :g)',
        [':a' => "access-$guid", ':p' => (string)$guid, ':t' => time(), ':k' => "key-$guid", ':g' => $guid]);
    odq_request_sign_in(['access' => "access-$guid", 'guid' => $guid], true);
}

/* DB-120: a request's value as each column compares it: the player found by their guid, and their best rows counted. */
function scenario_compared(OdqDb $db): array
{
    member($db, 5, 'Five');
    member($db, 6, 'Six');
    $db->run("INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement) VALUES (11, 5, 1000, 'A', 'N', 'N', 900)");
    $values = ['int 5' => 5, 'text 5' => '5', 'real 5.0' => 5.0, 'text 5.0' => '5.0', 'text space 5' => ' 5', 'text 5 space' => '5 ',
               'text 5x' => '5x', 'text 05' => '05', 'text +5' => '+5', 'text 5e0' => '5e0', 'real 5.5' => 5.5, 'true' => true,
               'false' => false, 'null' => null, 'a list' => [5], 'empty' => '', 'infinity' => INF, 'int 6' => 6, 'int 7' => 7];
    $out = [];
    foreach ($values as $name => $value) {
        $out[$name] = [odq_member_by('guid', $value)['id'] ?? null, count(odq_game_own_pattern_scores([$value]))];
    }
    return $out;
}

/* A play's save as the result screen sends it: $notes at 100 %, $breaks breaks, $low notes at 10 %; [reply's part, best row]. */
function save_once(OdqDb $db, int $guid, int $chart, int $notes, int $breaks, int $low, bool $keys): array
{
    $stat = array_fill(0, 13, 0);
    [$stat[1], $stat[3], $stat[12]] = [$breaks, $low, $notes];
    // A play started by this request's sign-in (its token, which the save sends back), with the keyboard or by touch.
    $token = odq_play_start($guid, $chart);
    if ($keys) {
        $_SERVER['HTTP_X_OPENDMTQ_KEYS'] = '1';
    } else {
        unset($_SERVER['HTTP_X_OPENDMTQ_KEYS']);
    }
    $r = odq_game_save_play([$guid, $chart, $stat, $notes, 0, [0, 0, 0], [0, 0, 0], $token]);
    $reply = $r instanceof OdqReply ? ['error' => $r->error]
        : array_intersect_key($r, array_flip(['is_first_pattern', 'is_new_record', 'judgement_name', 'allcom_yn', 'perfect_yn',
            'score', 'exp', 'total_exp', 'mpoint', 'total_mpoint', 'lev'])) + ['new' => array_column($r['new_achievements'], 'achievement_id')];
    $best = $db->row('SELECT score, judgement, grade, isAllCombo, isPerfectPlay, keys FROM Play WHERE user_id = :g AND pattern_id = :p',
        [':g' => $guid, ':p' => $chart]);
    return [$reply, $best];
}

/* DB-121: a save's best row (the score, the accuracy, the grade, the two marks, the keyboard's mark) through seven saves. */
function scenario_save(OdqDb $db): array
{
    member($db, 100, 'Saver');
    signed_in($db, 100);
    $out = [];
    // A first play with the keyboard, worse by touch, a better accuracy with a lower score by touch, a new best score by
    // touch with breaks, an ALL COMBO, a PERFECT PLAY with the keyboard, a tie by touch.
    foreach ([[100, 0, 20, true], [90, 10, 0, false], [60, 0, 0, false], [150, 5, 0, false], [140, 0, 30, false], [200, 0, 0, true],
              [200, 0, 0, false]] as [$notes, $breaks, $low, $keys]) {
        $out[] = save_once($db, 100, 11, $notes, $breaks, $low, $keys);
    }
    // What the plays left: their log rows, and what the player holds.
    $out[] = $db->rows('SELECT score, grade, judgement, is_record, keys FROM PlayLog WHERE user_id = 100 ORDER BY id');
    $out[] = $db->row('SELECT mpoint, qpoint, exp FROM PlayerState WHERE guid = 100');
    return $out;
}

/* DB-122: ten platform logins of one account: the newest eight sign-ins kept, as SQLite keeps them. */
function scenario_trim(OdqDb $db): array
{
    for ($i = 1; $i <= 10; $i++) {
        $db->write('member', fn(OdqDb $db) => odq_sign_in_note($db, '7', "7|576|IPHONE|KR|token-$i|1"));
    }
    $kept = array_column($db->rows("SELECT access FROM SignIn WHERE puid = '7'"), 'access');
    sort($kept);
    $want = array_map(fn($i) => hash('sha256', "7|576|IPHONE|KR|token-$i|1"), range(3, 10));
    sort($want);
    return ['kept the newest eight' => $kept === $want, 'count' => count($kept)];
}

/* DB-123: the ban's notice: a new one each refused sign-in, one only where none waits for the other calls. */
function scenario_ban_notice(OdqDb $db): array
{
    $row = fn(int $g) => $db->row('SELECT toast, toast_id FROM LiveSwitch WHERE guid = :g', [':g' => $g]);
    $out = [];
    // A sign-in refused twice: a notice each time.
    odq_ban_notice(201, true);
    odq_ban_notice(201, true);
    $out['two sign-ins'] = $row(201);
    // A refused call with no row yet: the notice made.
    odq_ban_notice(202, false);
    $out['a call, no row'] = $row(202);
    // A refused call while the ban's notice waits: none more.
    $db->run("INSERT INTO LiveSwitch (guid, live, toast, toast_id) VALUES (203, 0, 'ban', 4)");
    odq_ban_notice(203, false);
    $out['a call, the ban waiting'] = $row(203);
    // A refused call while another notice waits, and one with no notice: the ban's in its place, its number up.
    $db->run("INSERT INTO LiveSwitch (guid, live, toast, toast_id) VALUES (204, 0, 'on', 7), (205, 1, NULL, 2)");
    odq_ban_notice(204, false);
    odq_ban_notice(205, false);
    $out['a call, another waiting'] = $row(204);
    $out['a call, none waiting'] = $row(205);
    return $out;
}

/* DB-124: the live view's two conditional writes: the maintenance's mark and a new player's switch, each once. */
function scenario_live_marks(OdqDb $db): array
{
    $row = fn(int $g) => $db->row('SELECT live, token, toast, toast_id, maint_seen, changed_at IS NULL AS untouched FROM LiveSwitch WHERE guid = :g', [':g' => $g]);
    $out = [];
    // The maintenance's changes 5, 5 again, 6, then 4 (older): marked for 5 and 6 alone.
    $out['marks'] = [odq_live_mark_maintenance($db, 301, 5), odq_live_mark_maintenance($db, 301, 5), odq_live_mark_maintenance($db, 301, 6),
                     odq_live_mark_maintenance($db, 301, 4)];
    $out['marked row'] = $row(301);
    // A new player switched on once (no row, then the row it made); one untouched, off; one the admin pages set (changed_at).
    $db->run('INSERT INTO LiveSwitch (guid, live, toast_id) VALUES (303, 0, 2)');
    $db->run('INSERT INTO LiveSwitch (guid, live, toast_id, changed_at) VALUES (304, 0, 2, 1700000000)');
    $out['switched'] = [odq_live_switch_new($db, 302, 'key-302', 'on'), odq_live_switch_new($db, 302, 'key-302b', 'on'),
                        odq_live_switch_new($db, 303, 'key-303', 'wait'), odq_live_switch_new($db, 304, 'key-304', 'on')];
    // Each row as the writes left it (when it was switched only as whether it was: the time is the write's own).
    $out['rows'] = [$row(302), $row(303), $row(304)];
    return $out;
}

/* DB-125: this month's boards, TOTAL and a line's, ties to the older account, without the check account, the deleted, or
   last month's plays; and the game's reply of the TOTAL board with names and levels. */
function scenario_board(OdqDb $db): array
{
    $now = time();
    foreach ([401 => 'Ann', 402 => 'Ben', 403 => 'Cy', 404 => 'Dee'] as $id => $name) {
        member($db, $id, $name);
    }
    // The server's own check account, never ranked.
    member($db, 405, 'Check', null, OPENDMTQ_CHECK_UDID);
    $plays = [
        // Ann: 900 on 11, 800 on 21 (two plays of 11: the best counts), 1,700 in all.
        [401, 11, 900], [401, 11, 500], [401, 21, 800],
        // Ben and Cy: 1,500 each, a tie the older account wins (Ben's number is lower).
        [402, 11, 1000], [402, 12, 500], [403, 21, 1500],
        // Dee: one play on the 4LINE chart.
        [404, 12, 300],
        // The check account, and a player whose account is gone: neither ranked.
        [405, 11, 99999], [406, 11, 99999],
    ];
    foreach ($plays as [$g, $chart, $score]) {
        $db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:g, :p, :s, 'A', 900, 1, :t)",
            [':g' => $g, ':p' => $chart, ':s' => $score, ':t' => $now]);
    }
    // A play of last month: not on this month's boards.
    $db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (404, 11, 50000, 'A', 900, 1, :t)",
        [':t' => odq_month_start() - 10]);
    $db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES (401, 1, 1, 644, 0, 1)');
    return ['total' => odq_month_board(odq_db(), odq_month_start(), PHP_INT_MAX, null),
            '2line' => odq_board(odq_patterns(3)), 'song 1 4line' => odq_board(odq_song_patterns(1, 4)),
            'reply' => array_map(fn($r) => [$r['rank'], $r['guid'], $r['score'], $r['display_name'], $r['lev']],
                odq_line_top_rank([0, 1, 20, [404]])['ranks'])];
}

/* DB-126: the rankings' change number: up after a change of the players or the plays, not after the live view's. */
function scenario_stamp(OdqDb $db): array
{
    member($db, 501, 'Stamp');
    $s0 = odq_board_stamp();
    $db->run("UPDATE Member SET nickname = 'Stamped' WHERE guid = '501'");
    $s1 = odq_board_stamp();
    $db->run('INSERT INTO LiveSwitch (guid, live) VALUES (501, 0)');
    $s2 = odq_board_stamp();
    $db->write('player:501', fn(OdqDb $db) => $db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at)
        VALUES (501, 11, 1, 'F', 0, 1, 1)"));
    $s3 = odq_board_stamp();
    return ['a number' => is_int($s0), 'after a player' => $s1 > $s0, 'not after the live view' => $s2 === $s1, 'after a play' => $s3 > $s2];
}

/* DB-127: a transfer code made from the number, replaced when its player's game asks for it; a phone moved onto a code. */
function scenario_transfer(OdqDb $db): array
{
    member($db, 601, 'Mover');
    member($db, 602, 'Phone');
    $number_code = substr(md5('CODE_601'), -10);
    $db->run("UPDATE Member SET code = :c WHERE guid = '601'", [':c' => $number_code]);
    $shown = odq_user_transfer_code([601, 'ANDROID'])['uuid'] ?? null;
    $stored = $db->value("SELECT code FROM Member WHERE guid = '601'");
    $moved = odq_user_use_transfer_code([602, $shown, 'ANDROID']);
    return ['a new code' => is_string($shown) && preg_match('/^[0-9a-f]{10}$/', $shown) === 1 && $shown !== $number_code,
            'stored as shown' => $stored === $shown, 'moved' => $moved['status'] ?? null,
            'the phone now' => $db->rows("SELECT id, guid, nickname FROM Member WHERE id IN (601, 602) ORDER BY id")];
}

/* DB-128: the platform's login: a new device a new number, the same device the same account, each sign-in noted. */
function scenario_login(OdqDb $db): array
{
    $_SERVER['HTTP_USER_AGENT'] = 'Dalvik/2.1.0 (Linux; U; Android 13; SM-A000N Build/TP1A.220624.014)';
    $puids = [];
    foreach (['login-a', 'login-a', 'login-b'] as $udid) {
        ob_start();
        odq_platform_login("app_id=576&udid=$udid&device_cd=ANDROID", false);
        $reply = json_decode((string)ob_get_clean(), true);
        $puids[] = (int)explode('|', (string)($reply['value']['access_token'] ?? ''))[0];
    }
    return ['puids' => $puids, 'the highest kept' => (int)$db->value('SELECT MAX(last) FROM MemberNumber'),
            'sign-ins' => array_map(fn($p) => (int)$db->value('SELECT COUNT(*) FROM SignIn WHERE puid = :p', [':p' => (string)$p]), $puids),
            'devices' => $db->rows('SELECT puid, kind FROM PlayerDevice ORDER BY puid'),
            'accounts' => $db->rows("SELECT id, guid, puid, nickname FROM Member WHERE udid IN ('login-a', 'login-b') ORDER BY id")];
}

/* DB-129: the shop: a note for MAX POINT, a pack of MAX POINT for Q, the same note again, one bought while unlimited. */
function scenario_shop(OdqDb $db): array
{
    member($db, 701, 'Buyer');
    $db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES (701, 3000, 20, 0, 0, 1)');
    $state = fn() => $db->row('SELECT mpoint, qpoint, unlimited FROM PlayerState WHERE guid = 701');
    $out = [];
    $out[] = [odq_shop_buy(701, 90001, null), $state()];
    $out[] = [odq_shop_buy(701, 50001, null), $state()];
    $out[] = [odq_shop_buy(701, 90001, null), $state()];
    $db->run('UPDATE PlayerState SET unlimited = 1 WHERE guid = 701');
    $out[] = [odq_shop_buy(701, 90002, null), $state()];
    $out[] = $db->rows('SELECT product_id, item_id, currency, price, paid FROM PlayerPurchase WHERE guid = 701 ORDER BY id');
    $out[] = odq_owned_items(701);
    return $out;
}

/* DB-130: the achievements' dates: each stored once, the first save's date standing. */
function scenario_achievements(OdqDb $db): array
{
    odq_store_achievements(801, [11 => 1000, 13 => 2000]);
    odq_store_achievements(801, [11 => 3000, 14 => 4000]);
    return [$db->rows('SELECT achievement_id, earned_at FROM AchievementDate WHERE user_id = 801 ORDER BY achievement_id'),
            odq_stored_achievements(801)];
}

/* DB-131: the live view's song: the player's own signed start puts them in it, their save takes them out. */
function scenario_live_seen(OdqDb $db): array
{
    member($db, 901, 'Live');
    signed_in($db, 901);
    $row = fn() => $db->row('SELECT playing, pattern_id FROM LiveSwitch WHERE guid = 901');
    $out = [];
    odq_live_seen('game.getPreviewPlayInfo', [901, 61]);
    $out['started'] = $row();
    odq_live_seen('game.savePlayResult', [901, 61]);
    $out['saved'] = $row();
    // A number nobody plays by: no row made for it.
    odq_live_seen('game.getPreviewPlayInfo', [999, 61]);
    $out['nobody'] = $db->value('SELECT COUNT(*) FROM LiveSwitch WHERE guid = 999');
    return $out;
}

/* DB-132: the start's address record: a first start, the same address again, then another one. */
function scenario_address(OdqDb $db): array
{
    $out = [odq_note_address($db, '192.168.1.10:8791'), odq_note_address($db, '192.168.1.10:8791')];
    $moved = odq_note_address($db, '192.168.1.11:8791');
    unset($moved['at']);
    $out[] = $moved;
    $seen = odq_address_moved($db, '192.168.1.11:8791');
    unset($seen['at']);
    $out[] = $seen;
    $out[] = odq_address_moved($db, '192.168.1.10:8791');
    $out[] = odq_server_state($db, 'address');
    return $out;
}

/* DB-133: the names on the rankings: of two rows of one guid (a transfer), the row whose id is the guid; the level. */
function scenario_profiles(OdqDb $db): array
{
    member($db, 1001, 'First');
    member($db, 1002, 'Second', '1001');
    member($db, 1003, 'Moved', '1004');
    member($db, 1004, 'Own');
    member($db, 1005, '  ');
    $db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES (1001, 1, 1, 30, 0, 1)');
    return odq_profiles([1001, 1004, 1005, 1099]);
}

/* DB-134: a chart's price taken as its play starts, and nothing from a player who has less than it. */
function scenario_chart_price(OdqDb $db): array
{
    member($db, 1101, 'Payer');
    member($db, 1102, 'Poor');
    $db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES (1101, 1000, 5, 0, 0, 1), (1102, 100, 5, 0, 0, 1)');
    odq_pay_for_play(1101, 61);
    odq_pay_for_play(1102, 61);
    odq_pay_for_play(1101, 11);
    return $db->rows('SELECT guid, mpoint, qpoint FROM PlayerState WHERE guid IN (1101, 1102) ORDER BY guid');
}

/* DB-135: the items equipped (the player's own only) and the name, on every row of the player. */
function scenario_slots_name(OdqDb $db): array
{
    member($db, 1201, 'Old name');
    member($db, 1202, 'Second phone', '1201');
    $reply = odq_game_set_slots([1201, 30001, '30002', 0, 99999]);
    odq_user_set_nickname([1201, '새 이름']);
    return [$reply, $db->rows("SELECT id, nickname, slot_item1, slot_item2, slot_item3, slot_item4 FROM Member WHERE guid = '1201' ORDER BY id")];
}

// The scenarios on SQLite, where the server ran alone before 0.12.0, and on the database under test (SQLite again
// without one: then the check is that both runs agree).
$sqlite = scenarios_on('sqlite:' . odq_test_dir() . '/reference.db3');
$url = getenv('OPENDMTQ_TEST_DATABASE_URL') ?: 'sqlite:' . odq_test_dir() . '/under-test.db3';
$tested = scenarios_on($url);
check('DB-120 the scenarios ran on SQLite', !isset($sqlite['failed']), $sqlite['failed'] ?? '');
check('DB-120 the scenarios ran on the database under test', !isset($tested['failed']), $tested['failed'] ?? '');
$names = [
    'compared' => "DB-120 a request's value compared with the players' text and number columns finds what SQLite finds",
    'save' => "DB-121 a save's best row, its log rows and what it earns through seven saves, as on SQLite",
    'trim' => "DB-122 the sign-ins' trim keeps an account's newest eight, as on SQLite",
    'ban_notice' => "DB-123 the ban's notice, each refused sign-in a new one, the other calls one where none waits, as on SQLite",
    'live_marks' => "DB-124 the maintenance's mark and a new player's switch, each written once, as on SQLite",
    'board' => "DB-125 this month's boards, their ties and who is left out, and the game's reply of them, as on SQLite",
    'stamp' => "DB-126 the rankings' change number goes up after a player's or a play's change, not the live view's",
    'transfer' => "DB-127 a transfer code made from the number is replaced, and a phone moves onto the new one, as on SQLite",
    'login' => "DB-128 the platform's login numbers new devices and finds a known one, each sign-in noted, as on SQLite",
    'shop' => 'DB-129 the shop takes and gives what SQLite takes and gives',
    'achievements' => "DB-130 each achievement's date stored once, the first standing, as on SQLite",
    'live_seen' => "DB-131 the live view's song opened by the player's own start and closed by their save, as on SQLite",
    'address' => "DB-132 the start's address record and a move, as on SQLite",
    'profiles' => "DB-133 the rankings' names and levels, a transfer's two rows the row whose id is the guid, as on SQLite",
    'chart_price' => "DB-134 a chart's price taken as its play starts, nothing from who has less, as on SQLite",
    'slots_name' => "DB-135 the items equipped and the name, on every row of the player, as on SQLite",
];
foreach ($names as $key => $name) {
    // A run that failed, or a scenario that threw, is no result: it fails whatever the other run gave.
    $ran = !isset($sqlite['failed']) && !isset($tested['failed']) && array_key_exists($key, $sqlite) && array_key_exists($key, $tested);
    $threw = isset($sqlite[$key]['threw']) || isset($tested[$key]['threw']);
    $same = $ran && !$threw && $sqlite[$key] === $tested[$key];
    check($name, $same, 'SQLite ' . json_encode($sqlite[$key] ?? null, JSON_UNESCAPED_UNICODE) . ' / '
        . odq_test_dialect() . ' ' . json_encode($tested[$key] ?? null, JSON_UNESCAPED_UNICODE));
}
// What SQLite itself gave, where the contract says what it is: the two players' rows found by every number form the
// requests send as SQLite3 bound them (a text column compares a number as text: 5 and "5" find player 5, 5.0 does not).
$c = $sqlite['compared'] ?? [];
check("DB-120 SQLite's own: 5 and \"5\" find player 5 and their best, 5.0 their best alone, \"5x\" neither",
    ($c['int 5'] ?? null) === [5, 1] && ($c['text 5'] ?? null) === [5, 1] && ($c['real 5.0'] ?? null) === [null, 1]
    && ($c['text 5x'] ?? null) === [null, 0] && ($c['int 7'] ?? null) === [null, 0], json_encode($c));
// And the price of a play, 350 MAX POINT: from the one who has it, once; the other's 100 stay, and a chart without a price costs none.
check("DB-134 SQLite's own: 1000 less 350, and 100 as they were", array_map(static fn (array $r): int => (int)$r['mpoint'], $sqlite['chart_price'] ?? []) === [650, 100],
    json_encode($sqlite['chart_price'] ?? null));
finish();

<?php
/*
 * Locks, quests and mails as a game meets them (server/game/src/locks.php, quests.php, mails.php): tests/game/protocol.sh runs this
 * inside the throwaway server, on its stand-in songs and catalog. The rows are written as the admin pages write them, and what
 * the game is told is read through its own calls, each signed as the game signs, from an app that shows the words ("?app=1") and
 * from one of before. The rules and sentences themselves have their cases in conditions.json and quests.json.
 *
 * Usage: php tests/game/goals.php <database file> <base address of the server>      (exit status 0 when every check passed)
 */

$app = getenv('OPENDMTQ_APP') ?: '/opt/opendmtq';
require_once "$app/game/src/goals.php";
[$_, $path, $base] = $argv;
// A quest's days are the server's: the entrypoint gives its PHP the zone TZ names, and this runs by docker exec without that setting (as
// moved.php and signin.php do).
$zone = getenv('TZ');
if ($zone && in_array($zone, timezone_identifiers_list(), true)) {
    date_default_timezone_set($zone);
}

// One line per check, as protocol.py prints them; the count of failures decides the exit status.
$failures = 0;
function check(string $name, bool $ok, $detail = ''): void
{
    global $failures;
    if (!$ok) {
        $failures++;
    }
    echo ($ok ? 'PASS ' : 'FAIL ') . $name . ($ok ? '' : ' | ' . (is_string($detail) ? $detail : json_encode($detail, JSON_UNESCAPED_UNICODE))) . "\n";
}

$db = OdqDb::main();
// Players of these checks alone, each with an account as the game's login makes one.
$players = [9571 => 'Kim', 9572 => 'Lee', 9573 => 'Moon'];
// Nothing of an earlier run on the same server (KEEP=1).
foreach (['Member WHERE id', 'Play WHERE user_id', 'PlayLog WHERE user_id', 'PlayerState WHERE guid', 'PlayerItem WHERE guid', 'PlayerPurchase WHERE guid', 'LiveSwitch WHERE guid'] as $of) {
    $db->run("DELETE FROM $of IN (9571, 9572, 9573)");
}
foreach (['PlayLock', 'ChartPrice', 'PlayerOpen', 'Quest', 'PlayerQuest', 'Mail', 'PlayerMail'] as $table) {
    $db->run("DELETE FROM $table");
}
foreach ($players as $id => $name) {
    $db->run("INSERT INTO Member (id, nickname, guid, puid, udid, code) VALUES ($id, '$name', '$id', '$id', 'protocol-goals-$id', 'goalscode$id')");
}

// The key each player's game login gave: the game signs every request after its login with it.
$KEYS = [];

/* One request of the game's, its calls signed for the first one's player: the replies in order. $app: the number in the app's address. */
function batch(array $calls, int $app = 1, ?string $key = null): array
{
    global $KEYS, $base;
    $list = [];
    foreach ($calls as $i => [$method, $params]) {
        $list[] = ['id' => $i, 'method' => $method, 'params' => $params];
    }
    $body = json_encode($list);
    $first = $calls[0][1][0] ?? null;
    $key ??= is_int($first) ? ($KEYS[$first] ?? '') : '';
    $context = stream_context_create(['http' => ['method' => 'POST', 'content' => $body, 'ignore_errors' => true, 'timeout' => 15,
        'header' => "Content-Type: application/json\r\nFp: " . md5($key . $body) . "\r\n"]]);
    return json_decode((string)@file_get_contents("$base/DMQ/rpc" . ($app > 0 ? "?app=$app" : ''), false, $context), true) ?: [];
}

/* One call's result, or its error's code as text. */
function call(string $method, array $params, int $app = 1, ?string $key = null): mixed
{
    $reply = batch([[$method, $params]], $app, $key)[0] ?? null;
    return isset($reply['error']['code']) ? (string)$reply['error']['code'] : ($reply['result'] ?? null);
}

/* A closed song bought from its popup: OK sends the text of its setting back twice. */
function buy(int $guid, string $product): mixed
{
    return call('shop.buyProductByQPoint', [$guid, $product, $product]);
}

/* A phone's sign-in as the game makes it, the platform's login then the game's; its answer. */
function sign_in(int $guid, int $app = 1): array
{
    global $KEYS, $base;
    $context = stream_context_create(['http' => ['method' => 'POST', 'content' => "app_id=576&udid=protocol-goals-$guid&device_cd=ANDROID", 'ignore_errors' => true,
        'timeout' => 15, 'header' => "Content-Type: application/x-www-form-urlencoded\r\nUser-Agent: Dalvik/2.1.0 (Linux; U; Android 14)\r\n"]]);
    $token = (string)(json_decode((string)@file_get_contents("$base/api/accounts/v3/global/login_dmq", false, $context), true)['value']['access_token'] ?? '');
    $login = call('user.loginV2', [$token, ' ', '', '1.3.4', 'ANDROID', 'KR'], $app);
    $KEYS[$guid] = (string)($login['SECRET_KEY'] ?? '');
    return is_array($login) ? $login : [];
}

/* START on a chart: the play's token. */
function start(int $guid, int $chart): string
{
    return (string)(call('game.getPreviewPlayInfo', [$guid, $chart])['game_token'] ?? '');
}

/* The save of a play: $max notes at 100 %, $break of them missed, with the longest combo $combo. The result, or the error's code. */
function save(int $guid, int $chart, string $token, int $max = 100, int $break = 0, ?int $combo = null, int $app = 1): mixed
{
    $stat = array_fill(0, 13, 0);
    [$stat[1], $stat[12]] = [$break, $max];
    return call('game.savePlayResult', [$guid, $chart, $stat, $combo ?? $max, 0, [0, 0, 0], [0, 0, 0], $token], $app);
}

/* A player's state as the admin pages keep it. */
function keep(int $guid, int $mpoint, int $qpoint, int $level): void
{
    global $db, $base;
    $exp = odq_level_exp($level);
    $db->run("INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES ($guid, $mpoint, $qpoint, $exp, 0, " . time() . ')
              ON CONFLICT (guid) DO UPDATE SET mpoint = excluded.mpoint, qpoint = excluded.qpoint, exp = excluded.exp, unlimited = 0');
}

/* MAX POINT, Q POINT and level as the game's top bar shows them. */
function asset(int $guid): array
{
    $a = call('game.getUserAsset', [$guid]);
    return [$a['mpoint'] ?? null, (int)($a['amt_total'] ?? -1), $a['lev'] ?? null];
}

/* The songs a player has. */
function songs(int $guid): array
{
    return call('game.getOwnSongList', [$guid])['song_ids'] ?? [];
}

/* The settings the app's edits read, number => text: those asked beside a call that names the player, as the game asks. */
function words(int $guid, int $app = 1): array
{
    $replies = batch([['game.getUserAsset', [$guid]], ['game.getDefaultSetting', []]], $app);
    $out = [];
    foreach ($replies[1]['result']['defaultKeyValue'] ?? [] as $pair) {
        if (preg_match('/^-?\d+$/', $pair['key']) && !in_array($pair['key'], ['1'], true)) {
            $out[$pair['key']] = $pair['value'];
        }
    }
    return $out;
}

/* A lock as the admin pages write it. */
function lock(string $kind, int $target, array $rules, string $mode = 'any', int $keep = 0): void
{
    global $db;
    $db->run("INSERT INTO PlayLock (kind, target, mode, rules, keep_played, changed_at, changed_by) VALUES (:k, :t, :m, :r, $keep, :now, 'test')
              ON CONFLICT (kind, target) DO UPDATE SET mode = excluded.mode, rules = excluded.rules, keep_played = excluded.keep_played",
        [':k' => $kind, ':t' => $target, ':m' => $mode, ':r' => json_encode($rules), ':now' => time()]);
}

/* A quest as the admin pages write it: its number. */
function quest(string $place, int $pos, array $goals, array $gifts, array $more = []): int
{
    global $db;
    $row = $more + ['words' => [], 'who' => 'all', 'since_guid' => 0, 'players' => [], 'level' => $place === 'level' ? 1 : null];
    $db->run("INSERT INTO Quest (place, pos, set_key, is_on, words, goals, gifts, who, since_guid, players, level, made_at, changed_at)
        VALUES (:p, :pos, '', 1, :w, :g, :gifts, :who, :since, :players, :level, :now, :now)", [':p' => $place, ':pos' => $pos, ':w' => json_encode($row['words']),
        ':g' => json_encode($goals), ':gifts' => json_encode($gifts), ':who' => $row['who'], ':since' => $row['since_guid'], ':players' => json_encode($row['players']),
        ':level' => $row['level'], ':now' => time()]);
    return $db->insertId();
}

/* A mail as the admin pages write it: its number. */
function mail_to(array $words, ?array $gift, array $more = []): int
{
    global $db;
    $row = $more + ['who' => 'all', 'players' => [], 'notice' => 0, 'show_at' => time() - 5, 'until_at' => time() + 7 * 86400];
    $db->run("INSERT INTO Mail (set_key, words, gift, who, since_guid, players, notice, show_at, until_at, made_at, made_by)
        VALUES ('', :w, :g, :who, 0, :players, :n, :s, :u, :now, 'test')", [':w' => json_encode($words), ':g' => json_encode($gift), ':who' => $row['who'],
        ':players' => json_encode($row['players']), ':n' => $row['notice'], ':s' => $row['show_at'], ':u' => $row['until_at'], ':now' => time()]);
    return $db->insertId();
}

/* What the live view's poll hands a player's game: [its words, its kind]. */
function notice(int $guid, string $lang = 'en'): array
{
    global $base;
    $reply = json_decode((string)@file_get_contents("$base/live/state?ids=protocol-goals-$guid&lang=$lang"), true) ?: [];
    return [(string)($reply['toast'] ?? '?'), (string)($reply['toast_kind'] ?? '')];
}

/* The notice of what a play opened, its wait for the result screen's own messages over: the seconds it was to wait, 0 for none. */
function waited(int $guid): int
{
    global $db;
    $toast = (string)$db->value("SELECT toast FROM LiveSwitch WHERE guid = $guid");
    if (preg_match('/^open:(\d+) (.*)$/', $toast, $m) !== 1) {
        return 0;
    }
    $db->run("UPDATE LiveSwitch SET toast = :t WHERE guid = $guid", [':t' => 'open:' . (time() - 1) . " $m[2]"]);
    return (int)$m[1] - time();
}

foreach ($players as $id => $_) {
    sign_in($id);
}

// ------------------------------------------------------------------ GAME-315: a server without any of it

$all = songs(9571);
check('GAME-315 without a lock, quest or mail the settings are those of before, whatever the app', words(9571) === [] && words(9571, 0) === [], words(9571));
check('GAME-315 the QUEST screen has its three places, all empty', call('game.getOwnQuestList', [9571]) === ['period_quest' => null, 'level_quest' => null, 'repeat_quest' => null],
    call('game.getOwnQuestList', [9571]));
check('GAME-315 and MESSAGE has none', call('memo.getMemoList', [9571, 0, 20]) === []);

// ------------------------------------------------------------------ GAME-316: a song closed until a level

lock('song', 1, [['type' => 'level', 'value' => 50], ['type' => 'max', 'value' => 3000]]);
keep(9571, 1000, 50, 1);
keep(9572, 5000, 50, 60);
check('GAME-316 a closed song is not among the songs of a player below its level, and is of one above',
    songs(9571) === array_values(array_diff($all, [1])) && songs(9572) === $all, [songs(9571), songs(9572), words(9572)]);
$w = words(9571);
check('GAME-316 the words that open it go with the settings, in both languages; with one button, as the player cannot pay',
    str_contains($w['10'] ?? '', '3,000 MAX') && str_contains($w['11'] ?? '', '3,000 MAX') && str_contains($w['12'] ?? '', '레벨 50') && str_contains($w['13'] ?? '', 'Level 50')
    && $w['14'] === '1' && $w['15'] === '' && $w['16'] === '1' && $w['-1'] === '' && $w['-2'] === '' && $w['-3'] === '', $w);
$w = words(9572);
check('GAME-316 for a player it is open to the same numbers are empty: they take back what an earlier answer said',
    array_unique(array_values($w)) === [''] && isset($w['10'], $w['16']), $w);
check('GAME-316 an app of before is told none of it, and has the song no more than the new one', words(9571, 0) === []
    && call('game.getOwnSongList', [9571], 0)['song_ids'] === songs(9571));
check('GAME-316 START on its chart pays for no play, and its save is refused and not kept', save(9571, 1, start(9571, 1)) === 'SVC.05008'
    && (int)$db->value('SELECT COUNT(*) FROM Play WHERE user_id = 9571') === 0 && (int)$db->value('SELECT COUNT(*) FROM PlayLog WHERE user_id = 9571') === 0);
$db->run("DELETE FROM PlayLock WHERE kind = 'song' AND target = 1");
$token = start(9571, 1);
lock('song', 1, [['type' => 'level', 'value' => 50], ['type' => 'max', 'value' => 3000]]);
check('GAME-316 a play that was on as the song was closed is kept, and earns', is_array(save(9571, 1, $token)) && asset(9571)[0] === 1150, asset(9571));
check('GAME-316 a second save of it is not', save(9571, 1, $token) === 'SVC.05008' && asset(9571)[0] === 1150);
check('GAME-316 how often a chart was played is kept beside its best', is_array(save(9572, 1, start(9572, 1))) && is_array(save(9572, 1, start(9572, 1), 10, 90))
    && (int)$db->value('SELECT plays FROM Play WHERE user_id = 9572 AND pattern_id = 1') === 2);
lock('song', 1, [['type' => 'level', 'value' => 50], ['type' => 'max', 'value' => 3000]], 'any', 1);
check('GAME-316 whoever has played it keeps it where the lock says so', in_array(1, songs(9571), true));
lock('song', 1, [['type' => 'level', 'value' => 50], ['type' => 'max', 'value' => 3000]]);

// ------------------------------------------------------------------ GAME-317: bought from its popup

check('GAME-317 a song the player cannot pay for is not sold', buy(9571, '1000001:max:3000') === 'SVC.05008' && !in_array(1, songs(9571), true));
keep(9571, 5000, 50, 1);
$w = words(9571);
check('GAME-317 with enough of it the popup has its price and sells it', $w['14'] === '' && $w['15'] === '1000001:max:3000', $w);
$bought = buy(9571, $w['15']);
check('GAME-317 bought: the price is taken, the song is theirs, and the purchase is kept', is_array($bought) && asset(9571)[0] === 2000 && songs(9571) === $all
    && $db->row('SELECT item_id, currency, price, paid FROM PlayerPurchase WHERE guid = 9571 AND product_id = 1000001') == ['item_id' => 0, 'currency' => 'max', 'price' => 3000, 'paid' => 3000],
    [$bought, asset(9571)]);
check('GAME-317 bought again takes nothing', buy(9571, $w['15']) === 'SVC.05008' && asset(9571)[0] === 2000);
check('GAME-317 it stays theirs whatever the lock asks later', (function (): bool {
    lock('song', 1, [['type' => 'nobody']]);
    return in_array(1, songs(9571), true) && !in_array(1, songs(9572), true);
})());
$db->run("UPDATE PlayerOpen SET hand = 'closed' WHERE guid = 9571 AND kind = 'song' AND target = 1");
check('GAME-317 closed for them by hand it is closed, also one they paid for', !in_array(1, songs(9571), true));
$db->run("DELETE FROM PlayerOpen WHERE guid = 9571");
$db->run('DELETE FROM PlayLock');
check('GAME-317 without its lock everything is as it was', songs(9571) === $all && words(9571) === []);

// ------------------------------------------------------------------ GAME-347: a song costs what its popup asked

// The popup is open with 1,000 MAX POINT on it while the owner changes what the song asks.
keep(9571, 10000, 500, 1);
lock('song', 1, [['type' => 'max', 'value' => 1000]]);
$asked = words(9571)['15'];
lock('song', 1, [['type' => 'max', 'value' => 9000]]);
check('GAME-347 the price raised while the popup was open takes nothing, and the next popup has the price of now', $asked === '1000001:max:1000' && buy(9571, $asked) === 'SVC.05008'
    && asset(9571) === [10000, 500, 1] && !in_array(1, songs(9571), true) && words(9571)['15'] === '1000001:max:9000', [$asked, asset(9571)]);
lock('song', 1, [['type' => 'max', 'value' => 10]]);
check('GAME-347 so does one that was lowered', buy(9571, $asked) === 'SVC.05008' && asset(9571) === [10000, 500, 1]);
lock('song', 1, [['type' => 'max', 'value' => 900]]);
check('GAME-347 a popup that asked for Q POINT never takes MAX POINT', buy(9571, '1000001:q:50') === 'SVC.05008' && asset(9571) === [10000, 500, 1], asset(9571));
// With both prices the popup of a player who has too little MAX POINT asks for Q POINT; a play earns the rest before OK.
lock('song', 1, [['type' => 'max', 'value' => 6000], ['type' => 'q', 'value' => 60]]);
keep(9571, 5900, 500, 1);
$asked = words(9571)['15'];
keep(9571, 10000, 500, 1);
check('GAME-347 of two prices the one the popup asked is taken, whatever the player has by then', $asked === '1000001:q:60' && words(9571)['15'] === '1000001:max:6000' && is_array(buy(9571, $asked))
    && asset(9571) === [10000, 440, 1] && in_array(1, songs(9571), true), [$asked, asset(9571)]);
$db->run('DELETE FROM PlayerOpen');
// All of its rules: the price is asked only once the others hold, and no longer when they do not.
lock('song', 1, [['type' => 'max', 'value' => 1000], ['type' => 'level', 'value' => 5]], 'all');
check('GAME-347 a price with a rule beside it that does not hold takes nothing', buy(9571, '1000001:max:1000') === 'SVC.05008' && asset(9571)[0] === 10000);
check('GAME-347 a text that names no price buys no song', buy(9571, '1000001') === 'SVC.05008' && buy(9571, '1000001:free:0') === 'SVC.05008' && buy(9571, '1000001:max:0') === 'SVC.05008'
    && buy(9571, "1000001:max:1000\n") === 'SVC.05008' && asset(9571)[0] === 10000 && !in_array(1, songs(9571), true));
$db->run('DELETE FROM PlayLock');
// As they were before.
keep(9571, 2000, 50, 1);

// ------------------------------------------------------------------ GAME-318: charts and items

lock('chart', 61, [['type' => 'record', 'what' => 'clear', 'song' => 7]]);
lock('chart', 4, [['type' => 'plays', 'value' => 3]]);
lock('chart', 999999, [['type' => 'nobody']]);
$prices = function (int $app): array {
    $replies = batch([['game.getUserAsset', [9571]], ['game.getPatternUsePointData', []]], $app);
    return array_column($replies[1]['result']['getPatternUsePointData'] ?? [], 'point_value', 'pattern_id');
};
$p1 = $prices(1);
ksort($p1);
check('GAME-318 a closed chart has the price that names its words, in place of its own; one of no song is not listed',
    $p1 === [4 => 0x70000000 + 40, 61 => 0x70000000 + 610], $p1);
// The game starts a play with as much as its price: the figure of a player without an end to it, and the most of any other, are less.
$db->run('UPDATE PlayerState SET unlimited = 1 WHERE guid = 9571');
[$shown] = asset(9571);
check('GAME-318 an app of before shows a price nobody has, also not with currency without an end', min($prices(0)) > $shown && $shown === 99999999 && max($prices(0)) < 0x70000000, [$prices(0), $shown]);
$db->run('UPDATE PlayerState SET unlimited = 0 WHERE guid = 9571');
$w = words(9571);
check('GAME-318 its words: the price\'s place, then the popup\'s', ($w[(string)(0x70000000 + 40)] ?? 'x') === '' && ($w[(string)(0x70000000 + 42)] ?? '') !== ''
    && ($w[(string)(0x70000000 + 44)] ?? '') !== '' && ($w[(string)(0x70000000 + 45)] ?? '') !== '', $w);
$db->run("INSERT INTO ChartPrice (pattern_id, point, changed_at, changed_by) VALUES (7, 120, 1, 'test'), (61, 0, 1, 'test')");
$db->run("DELETE FROM PlayLock WHERE target = 61");
[$before] = asset(9571);
$p1 = $prices(1);
start(9571, 7);
check('GAME-323 a chart costs what the owner set, and nothing where they set 0', $p1[7] === 120 && !isset($p1[61]) && asset(9571)[0] === $before - 120
    && (function () use ($before): bool {
        start(9571, 61);
        return asset(9571)[0] === $before - 120;
    })(), [$prices(1), asset(9571), $before]);
$db->run('DELETE FROM ChartPrice');

// ------------------------------------------------------------------ GAME-348: a play costs what the song's page showed

/* The price of a chart as the admin pages set it: what it was before goes with it. */
function price(int $chart, ?int $point): void
{
    global $db;
    $at = max(time(), 1 + (int)$db->value('SELECT COALESCE(MAX(changed_at), 0) FROM ChartPrice'));
    $was = $db->row('SELECT point, changed_at, former FROM ChartPrice WHERE pattern_id = :p', [':p' => $chart]);
    $former = $was === null ? [] : [[(int)$was['changed_at'], $was['point'] === null ? null : (int)$was['point']], ...json_decode((string)($was['former'] ?? '[]'), true)];
    $db->run("INSERT INTO ChartPrice (pattern_id, point, changed_at, changed_by, former) VALUES (:p, :n, :at, 'test', :f)
              ON CONFLICT (pattern_id) DO UPDATE SET point = excluded.point, changed_at = excluded.changed_at, former = excluded.former",
        [':p' => $chart, ':n' => $point, ':at' => $at, ':f' => json_encode($former)]);
}

/* What START on a chart takes from a player with 10,000 MAX POINT; the play fails, so that the next one is another. */
function cost(int $chart): int
{
    keep(9571, 10000, 50, 1);
    call('game.savePlayResultFailLog', [9571, $chart, start(9571, $chart), 0]);
    return 10000 - asset(9571)[0];
}

$shown = fn (int $chart): int => $prices(1)[$chart] ?? 0;
// The plays begun above are over.
$db->run('UPDATE SignIn SET play_at = 0');
check('GAME-348 before any change a play takes the client\'s own price', $shown(61) === 350 && cost(61) === 350 && cost(7) === 0, [$shown(61), cost(61), cost(7)]);
price(7, 100);
price(61, 5000);
check('GAME-348 a price set while a game is on is not taken by it: it shows the one before', cost(7) === 0 && cost(61) === 350, [cost(7), cost(61)]);
check('GAME-348 once the game was told of it, it is', $shown(7) === 100 && $shown(61) === 5000 && cost(7) === 100 && cost(61) === 5000, [cost(7), cost(61)]);
price(7, 5000);
price(7, 0);
price(61, null);
check('GAME-348 raised, then set to nothing: what the game shows, through any number of changes', cost(7) === 100 && cost(61) === 5000, [cost(7), cost(61)]);
check('GAME-348 told again: nothing for the one, the client\'s own for the other', $shown(7) === 0 && $shown(61) === 350 && cost(7) === 0 && cost(61) === 350, [cost(7), cost(61)]);
// A second phone of the player's that signs in now is told the price of now; the first still shows the one before.
price(7, 700);
$first = $KEYS[9571];
sign_in(9571);
$shown(7);
$second = cost(7);
$KEYS[9571] = $first;
check('GAME-348 each phone of a player pays what it shows itself', $second === 700 && cost(7) === 0, [$second, cost(7)]);
$db->run("UPDATE ChartPrice SET former = '[[0,-1]]' WHERE pattern_id = 7");
check('GAME-348 what a game shows is further back than the server keeps: nothing is taken', cost(7) === 0);
price(61, 900);
sign_in(9571);
check('GAME-348 a sign-in that never asks what the charts cost pays the price of now', cost(7) === 700 && cost(61) === 900, [cost(7), cost(61)]);
price(7, 800);
check('GAME-348 also after the next change', cost(7) === 800, cost(7));
$shown(7);
price(7, 900);
check('GAME-348 and once it asked, what it was told', cost(7) === 800, cost(7));
price(7, 700);
price(61, null);

// ------------------------------------------------------------------ GAME-349: START asked again

$shown(7);
// What the player has, read behind the game's back: asking for the balance alone ends a play.
$has = static fn (): int => (int)$db->value('SELECT mpoint FROM PlayerState WHERE guid = 9571');
// START as the game sends it, with the balance asked in the same request; its token.
$press = static fn (int $chart): string => (string)(batch([['game.getPreviewPlayInfo', [9571, $chart]], ['game.getUserAsset', [9571]]])[0]['result']['game_token'] ?? '');
keep(9571, 1000, 50, 1);
$token = $press(7);
check('GAME-349 START asked again for an answer that was lost costs once, and is the same play', $token !== '' && $press(7) === $token && $has() === 300, $has());
$earned = save(9571, 7, $token);
check('GAME-349 its save earns', is_array($earned) && $earned['mpoint'] === 150 && $has() === 450, $earned);
keep(9571, 3000, 50, 1);
$token = $press(7);
check('GAME-349 after it was saved the next START is another play', $has() === 2300, $has());
asset(9571);
check('GAME-349 begun over from the pause, where the game asks for the balance alone and then for START, it is paid for again', $press(7) !== $token && $has() === 1600, $has());
call('game.savePlayResultFailLog', [9571, 7, 'made-up', 'GO']);
$press(7);
check('GAME-349 a failed play of another token ends none', $has() === 1600, $has());
// Another phone of the player's, which stands in its menu.
$first = $KEYS[9571];
sign_in(9571);
asset(9571);
$KEYS[9571] = $first;
$press(7);
check('GAME-349 nor does the menu of their other phone', $has() === 1600, $has());
$press(61);
$there = $has();
$press(7);
check('GAME-349 another chart between them: each is paid for', $there === 1250 && $has() === 550, [$there, $has()]);
keep(9571, 1000, 50, 1);
$db->run('UPDATE SignIn SET play_at = play_at - 121 WHERE guid = 9571');
$press(7);
check('GAME-349 one that was begun minutes ago is over too', $has() === 300, $has());
keep(9571, 699, 50, 1);
$db->run('UPDATE SignIn SET play_at = 0');
$token = $press(7);
$kept = save(9571, 7, $token);
check('GAME-349 with less than it costs nothing is taken, and no play is started that a save could earn for', $token !== '' && is_array($kept) && $kept['mpoint'] === 0 && $has() === 699, [$kept, $has()]);
$db->run('UPDATE PlayerState SET unlimited = 1 WHERE guid = 9571');
start(9571, 7);
$db->run('UPDATE PlayerState SET unlimited = 0 WHERE guid = 9571');
check('GAME-349 with currency without an end nothing is taken', asset(9571)[0] === 699);
$db->run('DELETE FROM ChartPrice');
keep(9571, 2000, 50, 1);
lock('chart', 61, [['type' => 'record', 'what' => 'clear', 'song' => 7]]);
$before = asset(9571)[0];
check('GAME-318 START on it takes no price and its save is refused', save(9571, 61, start(9571, 61)) === 'SVC.05008' && asset(9571)[0] === $before);
$db->run('DELETE FROM PlayLock');
call('game.setSlotItem', [9571, 30001, 0, 0, 100001]);
lock('item', 30001, [['type' => 'level', 'value' => 10]]);
lock('item', 90001, [['type' => 'nobody']]);
$items = array_column(call('shop.getOwnItemList', [9571]), 'item_id');
check('GAME-318 a closed item is not among the player\'s, and one worn is taken off', !in_array(30001, $items, true) && in_array(30002, $items, true)
    && call('game.getUserAsset', [9571])['slot_item1'] === null && call('game.getUserAsset', [9571])['slot_item4'] == 100001, call('game.getUserAsset', [9571]));
check('GAME-318 it cannot be put on, and is not for sale to them', call('game.setSlotItem', [9571, 30001, 0, 0, 100001])['slot_item1'] === null
    && is_string(call('shop.buyFreeProduct', [9571, 90001])) && !in_array(90001, array_column(call('shop.getOwnItemList', [9571]), 'item_id'), true),
    [call('game.setSlotItem', [9571, 30001, 0, 0, 100001]), call('shop.buyFreeProduct', [9571, 90001])]);
$db->run('DELETE FROM PlayLock');

// ------------------------------------------------------------------ GAME-319: what a play opens, and the notice of it

lock('song', 2, [['type' => 'record', 'what' => 'grade', 'value' => 'S', 'song' => 3]]);
lock('chart', 31, [['type' => 'record', 'what' => 'clear', 'song' => 3]]);
notice(9571);
// Three songs' first charts: 19 is song 3's.
check('GAME-319 closed before the play', !in_array(2, songs(9571), true));
$level = asset(9571)[2];
$r = save(9571, 19, start(9571, 19));
check('GAME-319 the play that fulfils it opens it at once', is_array($r) && in_array(2, songs(9571), true) && $prices(1) === [61 => 350], $prices(1));
// The play is a new best and the player's next level: the result screen says the rank first, then the level, as long as two.
$wait = waited(9571);
check('GAME-319 its notice waits for the new best and the new level', asset(9571)[2] > $level && ($r['new_achievements'] ?? null) === [] && abs($wait - 12) <= 1, [$wait, $level, asset(9571)]);
[$said, $kind] = notice(9571, 'ko');
check('GAME-319 the player\'s game is told by name, once', $kind === 'open' && str_starts_with($said, "새로 열렸어요\n") && str_contains($said, 'Paper Planes')
    && str_contains($said, 'Glass Garden 3 LINE NORMAL') && notice(9571)[0] === '', $said);
check('GAME-319 noted for the owner, and settling nothing', array_column($db->rows('SELECT kind, target, state, how FROM PlayerOpen WHERE guid = 9571 ORDER BY kind, target'), 'state', 'kind')
    === ['chart' => 'told', 'song' => 'told'] && (function () use ($db): bool {
        lock('song', 2, [['type' => 'nobody']]);
        return !in_array(2, songs(9571), true);
    })());
$db->run('DELETE FROM PlayLock');
$db->run('DELETE FROM PlayerOpen');

// ------------------------------------------------------------------ GAME-320: quests

keep(9571, 1000, 50, 5);
$first = quest('level', 0, [['what' => 'play', 'count' => 2]], [['type' => 'max', 'value' => 500], ['type' => 'song', 'value' => 5]],
    ['words' => ['name' => ['ko' => '첫 걸음', 'en' => 'First steps'], 'text' => ['ko' => '두 곡을 해 봐요', 'en' => 'Play two songs']]]);
$second = quest('level', 1, [['what' => 'combo', 'value' => 80]], [['type' => 'q', 'value' => 7]], ['level' => 6]);
quest('weekly', 0, array_fill(0, 6, ['what' => 'play', 'count' => 1]), [['type' => 'max', 'value' => 1]]);
$day = quest('game', 0, [['what' => 'all_combo'], ['what' => 'play', 'count' => 5]], [['type' => 'exp', 'value' => 3]]);
lock('song', 5, [['type' => 'quest', 'value' => $first]]);
$list = call('game.getOwnQuestList', [9571]);
$level = $list['level_quest'] ?? [];
check('GAME-320 the place has its first quest, its words in both languages and how far the player is',
    ($level['quest_name'] ?? '') === "첫 걸음\x1eFirst steps" && ($level['description'] ?? '') === "두 곡을 해 봐요\x1ePlay two songs" && $level['quest_id'] === 46
    && $level['quest_complete_yn'] === 'N' && count($level['own_quest_missions']) === 1 && $level['own_quest_missions'][0]['play_count'] === 0
    && $level['own_quest_missions'][0]['condition_count'] === 2 && $level['start_date'] === null, $level);
check('GAME-320 its rewards: the currency by its amount, the song by the number of its words', array_column($level['quest_rewards'] ?? [], 'reward_value', 'reward_type')
    === ['MP' => 500, 'IT' => 0x60000000 + 2 * 1000005], $level['quest_rewards'] ?? null);
$reward = words(9571);
check('GAME-320 and those words are there, short enough for their place', ($reward[(string)(0x60000000 + 2 * 1000005)] ?? '') === '곡'
    && ($reward[(string)(0x60000000 + 2 * 1000005 + 1)] ?? '') === 'SONG' && $reward['-1'] === '1', $reward);
check('GAME-320 a quest the client would end at is never sent: its place is empty', array_key_exists('period_quest', $list) && $list['period_quest'] === null);
check('GAME-320 a day\'s quest has its day', preg_match('/^\d{8}000000$/', $list['repeat_quest']['start_date'] ?? '') === 1
    && substr($list['repeat_quest']['end_date'], 8) === '235959' && $list['repeat_quest']['start_date'] < $list['repeat_quest']['end_date'], $list['repeat_quest']);
$turn = json_decode((string)$db->value("SELECT value FROM GameSetting WHERE name = 'quest_turn_game'"), true);
check('GAME-320 and whose turn it is is kept', ($turn['quest'] ?? 0) === $day, $turn);
check('GAME-320 an app of before gets none and counts none', call('game.getOwnQuestList', [9571], 0) === ['period_quest' => null, 'level_quest' => null, 'repeat_quest' => null]
    && is_array(save(9571, 10, start(9571, 10), 100, 0, 100, 0)) && (int)$db->value('SELECT COUNT(*) FROM PlayerQuest WHERE guid = 9571') === 0);
[$max] = asset(9571);
$one = save(9571, 10, start(9571, 10), 60, 40, 60);
check('GAME-320 a play moves what it counts for, and the save says so', ($one['own_quests']['going']['level_quest']['own_quest_missions'][0]['play_count'] ?? null) === 1
    && ($one['own_quests']['complete'] ?? null) === ['period_quest' => null, 'level_quest' => null, 'repeat_quest' => null]
    && ($one['own_quests']['going']['repeat_quest']['own_quest_missions'][1]['play_count'] ?? null) === 1, $one['own_quests'] ?? $one);
notice(9571);
check('GAME-320 the song it gives is closed until then', !in_array(5, songs(9571), true));
$token = start(9571, 10);
$two = save(9571, 10, $token);
check('GAME-320 the play that finishes it says so and gives it in the same moment', ($two['own_quests']['complete']['level_quest']['quest_complete_yn'] ?? null) === 'Y'
    && asset(9571)[0] === $max + 2 * 150 + 500 && in_array(5, songs(9571), true), [$two['own_quests'] ?? $two, asset(9571), $max]);
// The result screen says the quest first: one message for each of the two gifts, one for the quest that may come next, one for the day's, which went on.
$none = notice(9571);
$wait = waited(9571);
check('GAME-320 the notice of the song it gave waits for the result\'s own messages', $none === ['', ''] && abs($wait - 15) <= 1, [$none, $wait]);
check('GAME-320 the song it gave is in the notice', notice(9571)[0] === "Unlocked\nMidnight Relay");
save(9571, 10, $token);
check('GAME-320 the same save again counts for nothing and gives nothing', asset(9571)[0] === $max + 2 * 150 + 500
    && (int)$db->value("SELECT COUNT(*) FROM PlayerQuest WHERE guid = 9571 AND quest_id = $first") === 1);
check('GAME-320 the next of the line waits for its level', call('game.getOwnQuestList', [9571])['level_quest'] === null);
keep(9571, 1000, 50, 6);
$next = call('game.getOwnQuestList', [9571])['level_quest'];
check('GAME-320 and is there with it', $next['quest_id'] === 47 && $next['quest_order'] === 6, $next);
save(9571, 10, start(9571, 10), 100, 0, 999999);
check('GAME-320 a combo longer than the notes is no more than them', asset(9571)[1] === 57 && call('game.getOwnQuestList', [9571])['level_quest'] === null, asset(9571));
check('GAME-320 another player begins at its first', call('game.getOwnQuestList', [9572])['level_quest']['quest_id'] === 46);
$db->run("UPDATE Quest SET goals = 'not a list' WHERE id = $first");
check('GAME-320 one whose row is damaged stands aside', call('game.getOwnQuestList', [9572])['level_quest']['quest_id'] === 46
    && call('game.getOwnQuestList', [9572])['level_quest']['own_quest_missions'][0]['condition_count'] === 1);
foreach (['Quest', 'PlayerQuest', 'PlayLock', 'PlayerOpen'] as $table) {
    $db->run("DELETE FROM $table");
}
$db->run("DELETE FROM GameSetting WHERE name LIKE 'quest_%'");

// A week's quest with days of its own within the week: today alone.
$now = time();
$own = quest('weekly', 0, [['what' => 'play', 'count' => 1]], [['type' => 'max', 'value' => 1]]);
$db->run('UPDATE Quest SET from_at = ?, until_at = ? WHERE id = ?', [$now - 60, $now + 60, $own]);
$own = call('game.getOwnQuestList', [9571])['period_quest'];
check('GAME-320 one that begins or ends within its round says its own days', $own['start_date'] === date('Ymd', $now - 60) . '000000' && $own['end_date'] === date('Ymd', $now + 59) . '235959', $own);
$db->run('DELETE FROM Quest');
$db->run("DELETE FROM GameSetting WHERE name LIKE 'quest_%'");

// ------------------------------------------------------------------ GAME-321: mails

keep(9571, 1000, 50, 5);
$plain = mail_to(['line' => ['ko' => '환영해요', 'en' => 'Welcome'], 'text' => ['ko' => '즐겁게 플레이해요', 'en' => 'Have fun']], ['type' => 'max', 'value' => 300]);
$mine = mail_to(['line' => ['ko' => '선물', 'en' => ''], 'text' => ['ko' => '{server}에서 드려요', 'en' => '']], ['type' => 'item', 'value' => 90002], ['who' => 'some', 'players' => [9571], 'notice' => 1]);
mail_to(['line' => ['ko' => '지난 것', 'en' => 'Over']], ['type' => 'max', 'value' => 9], ['show_at' => time() - 90, 'until_at' => time() - 60]);
mail_to(['line' => ['ko' => '올 것', 'en' => 'To come']], ['type' => 'max', 'value' => 9], ['show_at' => time() + 900]);
$mails = call('memo.getMemoList', [9571, 0, 20]);
check('GAME-321 a player\'s mails are those for them that are there now, with both languages; one alone goes to both',
    array_column($mails, 'memo_id') === [$mine, $plain] && $mails[1]['sender_display_name'] === "환영해요\x1eWelcome" && $mails[1]['content'] === "즐겁게 플레이해요\x1eHave fun"
    && $mails[0]['sender_display_name'] === '선물' && str_ends_with($mails[0]['content'], '에서 드려요') && !str_contains($mails[0]['content'], '{server}'), $mails);
// What the list says of each: whole days and under a day whole hours, the rest left out by the game; one that stays says none.
$kept = [mail_to(['line' => ['ko' => '가', 'en' => 'A']], null, ['until_at' => time() + 7 * 86400]), mail_to(['line' => ['ko' => '나', 'en' => 'B']], null, ['until_at' => time() + 7100]),
         mail_to(['line' => ['ko' => '다', 'en' => 'C']], null, ['until_at' => null])];
$left = array_column(call('memo.getMemoList', [9571, 0, 20]), 'remain_sec', 'memo_id');
check('GAME-321 a mail of seven days says seven, one of two hours less a little two, one that stays no time',
    [intdiv($left[$kept[0]], 86400), intdiv($left[$kept[1]], 3600), $left[$kept[2]]] === [7, 2, -1], $left);
$db->run('DELETE FROM Mail WHERE id IN (' . implode(',', $kept) . ')');
check('GAME-321 another player has only what is for everybody', array_column(call('memo.getMemoList', [9572, 0, 20]), 'memo_id') === [$plain]);
check('GAME-321 the count without their words is of the same mails, in the same order', (function (): bool {
    foreach ([9571, 9572, 9573] as $guid) {
        if (array_map('intval', array_column(odq_mails_waiting($guid), 'id')) !== array_column(odq_mails_for($guid), 'id')) {
            return false;
        }
    }
    return count(odq_mails_waiting(9571)) > 1;
})(), array_map('odq_mails_waiting', [9571, 9572, 9573]));
check('GAME-321 nobody else reads them: a request that is not signed by that player gets none', call('memo.getMemoList', [9571, 0, 20], 1, 'made-up') === []
    && call('memo.getMemoList', [9571, 0, 20], 1, $KEYS[9572]) === []);
check('GAME-321 an app of before gets none: they wait', call('memo.getMemoList', [9571, 0, 20], 0) === []);
check('GAME-321 the menu has MESSAGE', (words(9571)['-2'] ?? null) === '1' && (words(9571)['-1'] ?? null) === '');
$r = call('shop.receiveItem', [9571, $plain]);
check('GAME-321 opened, its gift is given', ($r['is_success'] ?? null) === true && asset(9571)[0] === 1300, [$r, asset(9571)]);
check('GAME-321 opened again, nothing is', call('shop.receiveItem', [9571, $plain]) === 'SVC.05008' && asset(9571)[0] === 1300
    && array_column(call('memo.getMemoList', [9571, 0, 20]), 'memo_id') === [$mine]);
check('GAME-321 nobody opens another\'s', call('shop.receiveItem', [9572, $mine]) === 'SVC.05008' && call('shop.receiveItem', [9571, $mine], 1, $KEYS[9572]) === null
    && (int)$db->value("SELECT COUNT(*) FROM PlayerMail WHERE mail_id = $mine") === 0, call('shop.receiveItem', [9571, $mine], 1, $KEYS[9572]));
check('GAME-321 the game is told of one its owner wants told, once, and only its player\'s', notice(9571, 'ko') === ["우편이 왔어요\n선물", 'mail'] && notice(9571, 'ko')[0] === ''
    && notice(9572, 'ko')[0] === '');
call('shop.receiveItem', [9571, $mine]);
check('GAME-321 an item it gives is the player\'s', in_array(90002, array_column(call('shop.getOwnItemList', [9571]), 'item_id'), true));
$db->run('UPDATE Mail SET withdrawn_at = ' . time() . " WHERE id = $plain");
check('GAME-321 taken back, it is gone from those who did not open it', call('memo.getMemoList', [9572, 0, 20]) === [] && is_string(call('shop.receiveItem', [9572, $plain])));

// ------------------------------------------------------------------ GAME-322: an app of before

check('GAME-322 the app\'s number is kept with the player\'s device', (int)$db->value("SELECT app FROM PlayerDevice WHERE puid = '9573'") === 1);
quest('level', 0, [['what' => 'play']], [['type' => 'max', 'value' => 1]]);
notice(9573);
$login = sign_in(9573, 0);
check('GAME-322 one of before hears at its sign-in that there is a new one', notice(9573, 'ko')[1] === 'app' && (int)$db->value("SELECT app FROM PlayerDevice WHERE puid = '9573'") === 0);
// The shop of songs an app of before leads to: nothing sold, nothing taken, the notice again; none without a closed song.
lock('song', 4, [['type' => 'nobody']]);
$had = asset(9573);
check('GAME-322 buying in its shop of songs takes nothing and says so again', call('shop.buyMultiProductByQPoint', [9573, '{"product_id":[1000004]}'], 0) === 'SVC.05008'
    && notice(9573, 'ko')[1] === 'app' && asset(9573) === $had && !in_array(4, songs(9573), true));
$db->run('DELETE FROM PlayLock');
call('shop.buyMultiProductByQPoint', [9573, '{"product_id":[1000004]}'], 0);
check('GAME-322 not with every song open', notice(9573)[0] === '');
check('GAME-322 a new one does not, and its next calls carry its number', (function (): bool {
    $login = sign_in(9573, 1);
    return notice(9573)[0] === '' && in_array('1', array_map(static fn ($v): string => is_string($v) && str_ends_with($v, '/DMQ/rpc?app=1') ? '1' : '', $login), true);
})(), $login);
foreach (['Quest', 'Mail', 'PlayerMail', 'PlayerQuest'] as $table) {
    $db->run("DELETE FROM $table");
}
check('GAME-322 with all of it gone nothing says so', (function (): bool {
    sign_in(9573, 0);
    return notice(9573)[0] === '';
})());

// ------------------------------------------------------------------ GAME-340: a quest its owner changes while players are at it

/* A quest's goals as the admin pages change them. */
function ask(int $quest, array $goals): void
{
    global $db;
    $db->run('UPDATE Quest SET goals = :g WHERE id = :q', [':g' => json_encode($goals), ':q' => $quest]);
}

/* How far a player is with a place's quest, goal by goal; null where the place has none for them. */
function far(int $guid, string $place = 'level_quest'): ?array
{
    $quest = call('game.getOwnQuestList', [$guid])[$place] ?? null;
    return $quest === null ? null : array_column($quest['own_quest_missions'], 'play_count');
}

keep(9571, 1000, 50, 5);
$easier = quest('level', 0, [['what' => 'play', 'count' => 5]], [['type' => 'q', 'value' => 7]]);
$after = quest('level', 1, [['what' => 'grade', 'value' => 'S', 'count' => 2], ['what' => 'play', 'count' => 9]], []);
foreach (range(1, 4) as $_) {
    save(9571, 10, start(9571, 10));
}
$four = far(9571);
ask($easier, [['what' => 'play', 'count' => 3]]);
$shown = far(9571);
$r = save(9571, 10, start(9571, 10));
check('GAME-340 a quest made easier than a player is far is done with their next play, and the line goes on', $four === [4] && $shown === [3]
    && ($r['own_quests']['complete']['level_quest']['quest_complete_yn'] ?? null) === 'Y' && asset(9571)[1] === 57 && far(9571) === [0, 0], [$four, $shown, $r, asset(9571), far(9571)]);
save(9571, 10, start(9571, 10), 60, 40);
ask($after, [['what' => 'play', 'count' => 9], ['what' => 'clear', 'song' => 7], ['what' => 'grade', 'value' => 'S', 'count' => 3]]);
check('GAME-340 its goals in another order keep their counts, and a new one among them begins at 0', far(9571) === [1, 0, 0], far(9571));
save(9571, 10, start(9571, 10));
ask($after, [['what' => 'all_combo', 'count' => 4]]);
check('GAME-340 another goal in the place of the others begins at 0', far(9571) === [0], far(9571));
ask($after, [['what' => 'clear', 'count' => 3, 'different' => 1]]);
foreach ([1, 10, 19] as $i => $chart) {
    // Three songs; the second one's play does not count, so that two are kept.
    save(9571, $chart, start(9571, $chart), $i === 1 ? 10 : 100, $i === 1 ? 90 : 0);
}
$two = far(9571);
ask($after, [['what' => 'clear', 'count' => 2]]);
$r = save(9571, 10, start(9571, 10), 10, 90);
check('GAME-340 each song once no longer, it goes on from how many songs there were', $two === [2] && ($r['own_quests']['complete']['level_quest']['quest_complete_yn'] ?? null) === 'Y', [$two, $r['own_quests'] ?? $r]);
foreach (['Quest', 'PlayerQuest'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-341: a quest that is deleted

$gone = quest('level', 0, [['what' => 'play']], [['type' => 'q', 'value' => 5]]);
lock('song', 5, [['type' => 'quest', 'value' => $gone]]);
lock('song', 6, [['type' => 'quest', 'value' => $gone], ['type' => 'level', 'value' => 90]]);
save(9571, 10, start(9571, 10));
// As the admin pages delete one: how far the others were goes with it.
$db->run("DELETE FROM PlayerQuest WHERE quest_id = $gone AND done_at IS NULL");
$db->run("DELETE FROM Quest WHERE id = $gone");
$w = words(9572);
check('GAME-341 what a deleted quest opened stays open to who had done it; the others read that it opens nothing any more', in_array(5, songs(9571), true)
    && in_array(6, songs(9571), true) && !in_array(5, songs(9572), true) && str_contains($w['53'] ?? '', 'can no longer be opened')
    && ($w['61'] ?? '') === 'LV.90' && str_contains($w['63'] ?? '', 'A deleted quest (opens it no more)'), [songs(9571), songs(9572), $w]);
$db->run('DELETE FROM PlayLock');
$db->run('DELETE FROM PlayerQuest');
// The request read the quests before the deletion, and saves after it.
$late = quest('level', 0, [['what' => 'play']], [['type' => 'q', 'value' => 5]]);
$_GET['app'] = '1';
OdqOnce::forget();
odq_quests();
$db->run("DELETE FROM Quest WHERE id = $late");
[, $q] = asset(9571);
$said = $db->write('player:9571', static fn (OdqDb $db): array => odq_quests_play($db, 9571, 5, [10, 'S', 1000, 1000, true, true, 100]));
OdqOnce::forget();
check('GAME-341 a play saved as its quest is deleted keeps nothing of it and gives nothing', $said['complete']['level_quest'] === null && $said['going']['level_quest'] === null
    && (int)$db->value("SELECT COUNT(*) FROM PlayerQuest WHERE quest_id = $late") === 0 && asset(9571)[1] === $q, [$said, $q]);
foreach (['Quest', 'PlayerQuest'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-342: a number nobody has

/* A fingerprint of every table's rows. */
function tables(): array
{
    global $db, $app;
    $out = [];
    foreach (array_column(json_decode((string)file_get_contents("$app/schema/schema.json"), true)['tables'], 'name') as $table) {
        $out[$table] = md5(json_encode(odq_try_rows($db, "SELECT * FROM $table")));
    }
    return $out;
}

require_once "$app/game/src/rpc.php";
$open = mail_to(['line' => ['en' => 'For everybody']], ['type' => 'song', 'value' => 3]);
quest('game', 0, [['what' => 'play']], [['type' => 'max', 'value' => 5]]);
lock('song', 2, [['type' => 'max', 'value' => 10]]);
$db->run("INSERT INTO ChartPrice (pattern_id, point, changed_at, changed_by) VALUES (7, 120, 1, 'test')");
call('game.getOwnQuestList', [9571]);
$stat = array_fill(0, 12, 0) + [12 => 100];
$wrote = [];
$before = tables();
foreach (array_keys(odq_methods()) as $method) {
    foreach ([0, -7, '-8', null, 'x', 987654321] as $nobody) {
        // What a mail, a song's price, a product, an item, a chart's start and a save are asked with.
        foreach ([[$open, 1], ['1000002:max:1', '1000002:max:1'], [90001, 1], [30001, 0, 0, 100001], [7], [7, $stat, 100, 0, [0, 0, 0], [0, 0, 0], 'made-up']] as $rest) {
            call($method, [$nobody, ...$rest], 1, '');
        }
    }
    $after = tables();
    if ($after !== $before) {
        $wrote[$method] = array_keys(array_diff_assoc($after, $before));
        $before = $after;
    }
}
check('GAME-342 no call of the game\'s keeps anything for a number nobody has', $wrote === [], $wrote);
check('GAME-342 and it has no quest, no mail, and opens none', call('game.getOwnQuestList', [987654321]) === call('game.getOwnQuestList', [-7]) && call('game.getOwnQuestList', [-7])['repeat_quest'] === null
    && call('memo.getMemoList', [-7, 0, 20], 1, '') === [] && call('shop.receiveItem', [-7, $open], 1, '') === 'SVC.05008', [call('game.getOwnQuestList', [987654321]), call('shop.receiveItem', [-7, $open], 1, '')]);
foreach (['Quest', 'PlayerQuest', 'Mail', 'PlayerMail', 'PlayLock', 'PlayerOpen', 'ChartPrice'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-343: a quest whose song nobody can open

lock('song', 4, [['type' => 'given']]);
$own = quest('level', 0, [['what' => 'clear', 'song' => 4]], [['type' => 'song', 'value' => 4]]);
$next = quest('level', 1, [['what' => 'all_combo']], []);
$has = static fn (): string => (string)(call('game.getOwnQuestList', [9571])['level_quest']['quest_name'] ?? '');
check('GAME-343 a quest that asks for the very song it gives stands aside, and the line goes on', str_contains($has(), 'ALL COMBO'), $has());
$mail = mail_to(['line' => ['en' => 'A song']], ['type' => 'song', 'value' => 4], ['who' => 'some', 'players' => [9572]]);
check('GAME-343 with a mail that gives the song it is there', str_contains($has(), "Clear '"), $has());
$db->run("DELETE FROM Mail WHERE id = $mail");
lock('song', 4, [['type' => 'nobody'], ['type' => 'level', 'value' => 99]]);
check('GAME-343 and where a level opens it', str_contains($has(), "Clear '"), $has());
foreach (['Quest', 'PlayLock'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-344: an admin's hand over what was paid for and given

/* What an admin settles for a player by hand, as the admin pages write it: open, closed, or nothing any more (rule). */
function by_hand(int $guid, string $kind, int $target, string $hand): void
{
    global $db;
    if ($hand === 'rule') {
        $db->run("UPDATE PlayerOpen SET hand = '' WHERE guid = $guid AND kind = '$kind' AND target = $target");
        $db->run("DELETE FROM PlayerOpen WHERE guid = $guid AND kind = '$kind' AND target = $target AND state = ''");
        return;
    }
    $db->run("INSERT INTO PlayerOpen (guid, kind, target, state, how, hand, at) VALUES ($guid, '$kind', $target, '', '', '$hand', " . time() . ')
              ON CONFLICT (guid, kind, target) DO UPDATE SET hand = excluded.hand');
}

keep(9571, 5000, 50, 1);
foreach ([1, 2] as $song) {
    lock('song', $song, [['type' => 'max', 'value' => 400]]);
}
words(9571);
buy(9571, words(9571)['15']);
by_hand(9571, 'song', 1, 'closed');
by_hand(9571, 'song', 2, 'closed');
check('GAME-344 a song that was paid for is closed by hand, and not sold again meanwhile', !in_array(1, songs(9571), true) && words(9571)['15'] === ''
    && buy(9571, '1000001:max:400') === 'SVC.05008' && asset(9571)[0] === 4600, [songs(9571), words(9571), asset(9571)]);
$gift = mail_to(['line' => ['en' => 'A song for all']], ['type' => 'song', 'value' => 2]);
check('GAME-344 a gift of a song that is closed by hand leaves it closed', (call('shop.receiveItem', [9571, $gift])['is_success'] ?? null) === true && !in_array(2, songs(9571), true), songs(9571));
by_hand(9571, 'song', 1, 'rule');
by_hand(9571, 'song', 2, 'rule');
check('GAME-344 left to its lock again what was paid for and what was given is open, and costs nothing', in_array(1, songs(9571), true) && in_array(2, songs(9571), true)
    && asset(9571)[0] === 4600, [songs(9571), asset(9571)]);
foreach (['PlayLock', 'PlayerOpen', 'Mail', 'PlayerMail'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-346: closed for one player by hand, without a lock

// Nothing is locked but another song, then nothing at all: what is closed by hand is closed either way.
foreach ([[['type' => 'nobody']], []] as $other) {
    $other ? lock('song', 3, $other) : $db->run('DELETE FROM PlayLock');
    $with = $other ? 'beside another lock' : 'without any lock';
    foreach ([['song', 1], ['chart', 13], ['item', 90001]] as [$kind, $target]) {
        by_hand(9571, $kind, $target, 'closed');
    }
    $w = words(9571);
    $n = 0x70000000 + 130;
    check("GAME-346 $with a song closed by hand is not the player's and says what one that opens for nobody says", !in_array(1, songs(9571), true) && in_array(1, songs(9572), true)
        && $w['11'] === '[sub]LOCKED[/sub]' && $w['13'] !== '' && $w['14'] === '1' && $w['15'] === '' && $w['16'] === '1', $w);
    check("GAME-346 $with so does a chart, and it has the price that names its words; for another player neither", $w[(string)($n + 3)] === '[sub]LOCKED[/sub]' && $w[(string)($n + 5)] !== ''
        && ($prices(1)[13] ?? 0) === $n && !isset(words(9572)[(string)($n + 3)]), [$w, $prices(1)]);
    check("GAME-346 $with an item is not theirs, not for sale and not worn", !in_array(90001, array_column(call('shop.getOwnItemList', [9571]), 'item_id'), true) && $w['900014'] === '1'
        && is_string(call('shop.buyFreeProduct', [9571, 90001])) && call('game.setSlotItem', [9571, 90001, 0, 0, 0])['slot_item1'] === null, $w);
    $logged = (int)$db->value('SELECT COUNT(*) FROM PlayLog WHERE user_id = 9571');
    check("GAME-346 $with no play on them is kept", save(9571, 2, start(9571, 2)) === 'SVC.05008' && save(9571, 13, start(9571, 13)) === 'SVC.05008' && (int)$db->value('SELECT COUNT(*) FROM PlayLog WHERE user_id = 9571') === $logged);
    foreach ([['song', 1], ['chart', 13], ['item', 90001]] as [$kind, $target]) {
        by_hand(9571, $kind, $target, 'rule');
    }
    check("GAME-346 $with everything is open once it is left to the locks again", in_array(1, songs(9571), true) && !isset($prices(1)[13]) && is_array(save(9571, 2, start(9571, 2))));
}

// ------------------------------------------------------------------ GAME-350: what of a player's plays counts for a lock

// Chart 22 is song 3's, and of no other check. START begins a play; a save is counted once for it, as quests and money are.
$db->run('DELETE FROM Play WHERE user_id = 9572');
$db->run("DELETE FROM PlayerOpen");
lock('song', 4, [['type' => 'plays', 'value' => 3, 'song' => 3]]);
lock('song', 5, [['type' => 'record', 'what' => 'all_combo', 'song' => 3]]);
lock('song', 6, [['type' => 'record', 'what' => 'clear', 'song' => 3]]);
// Whoever has played it keeps it; from later on, so that it is open for now.
lock('chart', 22, [['type' => 'nobody']], 'any', 1);
$db->run("UPDATE PlayLock SET from_at = " . (time() + 9000) . " WHERE kind = 'chart'");
$open = static fn (): array => array_values(array_intersect([4, 5, 6], songs(9572)));
$row = static fn (): array => array_values($db->row('SELECT isAllCombo, isPerfectPlay, judgement, plays, counted FROM Play WHERE user_id = 9572 AND pattern_id = 22') ?? []);
$made = save(9572, 22, 'made-up');
check('GAME-350 a save no START began is kept as a best, and opens nothing', is_array($made) && $made['is_new_record'] === true && $row() === ['Y', 'Y', 1000, 0, '[]'] && $open() === [], [$row(), $open()]);
$token = start(9572, 22);
$play = save(9572, 22, $token, 80, 20);
check('GAME-350 one that a START began counts: its own result, not the best of the other', is_array($play) && $play['is_new_record'] === false && array_slice($row(), 0, 4) === ['Y', 'Y', 1000, 1]
    && str_starts_with($row()[4] ?? '', '["B",') && $open() === [6], [$row(), $open()]);
foreach (range(1, 5) as $_) {
    save(9572, 22, $token, 80, 20);
}
check('GAME-350 sent again, as the game does when the answer was lost, it counts once', $row()[3] === 1 && $open() === [6], [$row(), $open()]);
save(9572, 22, start(9572, 22), 90, 10);
save(9572, 22, start(9572, 22));
check('GAME-350 an all combo in a play of three opens both, and the best is one again', $row() === ['Y', 'Y', 1000, 3, null] && $open() === [4, 5, 6], [$row(), $open()]);
$db->run("UPDATE PlayLock SET from_at = NULL WHERE kind = 'chart'");
check('GAME-350 who has played it keeps it by a play that counts', is_array(save(9572, 22, start(9572, 22))) && (function () use ($db): bool {
    $db->run("UPDATE Play SET counted = '[]' WHERE user_id = 9572 AND pattern_id = 22");
    return save(9572, 22, start(9572, 22)) === 'SVC.05008';
})(), $row());
foreach (['PlayLock', 'PlayerOpen'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-363: an achievement opens a lock by the plays that count

foreach (['Play', 'PlayLog', 'AchievementDate'] as $table) {
    $db->run("DELETE FROM $table WHERE user_id IN (9572, 9573)");
}
keep(9572, 0, 0, 10);
keep(9573, 0, 0, 10);
// A clear in 3 LINE, an all combo, a perfect play, and fifty clears in NORMAL: chart 22 can give each.
foreach ([4 => 12, 5 => 13, 6 => 14, 7 => 23] as $song => $achievement) {
    lock('song', $song, [['type' => 'achievement', 'value' => $achievement]]);
}
$open = static fn (int $guid): array => array_values(array_intersect([4, 5, 6, 7], songs($guid)));
$has = static fn (int $guid): array => array_values(array_intersect([12, 13, 14, 23], array_column(call('game.getOwnAchievementList', [$guid])['own_achievements'], 'achievement_id')));
$made = save(9572, 22, 'made-up');
foreach (range(2, 50) as $_) {
    save(9572, 22, 'made-up');
}
check('GAME-363 saves no START began give the achievements, and open nothing that asks for them', array_column($made['new_achievements'] ?? [], 'achievement_id') === [12, 13, 14]
    && $has(9572) === [12, 13, 14, 23] && $open(9572) === [], [$made, $has(9572), $open(9572)]);
save(9572, 22, start(9572, 22), 80, 20);
check('GAME-363 a play that a START began opens what it would have earned', $open(9572) === [4], $open(9572));
$db->run('UPDATE Play SET clears = 49 WHERE user_id = 9572');
save(9572, 22, start(9572, 22), 10, 90);
check('GAME-363 one that failed is no clear', $open(9572) === [4] && $db->value('SELECT clears FROM Play WHERE user_id = 9572') === 49, $open(9572));
save(9572, 22, start(9572, 22));
check('GAME-363 the fiftieth clear, an all combo and a perfect play', $open(9572) === [4, 5, 6, 7], $open(9572));
save(9573, 22, start(9573, 22));
$db->run('DELETE FROM Play WHERE user_id = 9573');
check('GAME-363 what such plays earned stays, whatever the records say later', $has(9573) === [12, 13, 14] && $open(9573) === [4, 5, 6], [$has(9573), $open(9573)]);
$db->run('UPDATE AchievementDate SET counted = 0 WHERE user_id = 9573');
check('GAME-363 and what others did does not', $has(9573) === [12, 13, 14] && $open(9573) === [], [$has(9573), $open(9573)]);
foreach (['PlayLock', 'PlayerOpen'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-345: a mail without a text, and one before the first play

$db->run('DELETE FROM LiveSwitch WHERE guid IN (9571, 9572)');
$bare = [mail_to(['line' => ['ko' => '고마워요', 'en' => 'Thank you']], ['type' => 'q', 'value' => 1500]), mail_to(['line' => ['en' => 'A new song']], ['type' => 'chart', 'value' => 13]),
         mail_to(['line' => ['ko' => '경험', 'en' => 'Experience']], ['type' => 'exp', 'value' => 20]), mail_to(['line' => ['ko' => '안녕', 'en' => 'Hello']], null, ['notice' => 1])];
$says = array_column(call('memo.getMemoList', [9571, 0, 20]), 'content', 'memo_id');
check('GAME-345 a mail without a text says its line and what it gives', [$says[$bare[0]], $says[$bare[2]], $says[$bare[3]]] === ["고마워요\nQ POINT 1,500\x1eThank you\n1,500 Q POINT", "경험\nEXP 20\x1eExperience\n20 EXP",
    "안녕\x1eHello"] && $says[$bare[1]] === "A new song\nPaper Planes 3 LINE NORMAL", $says);
check('GAME-345 a player who has not played yet is told of a mail, once', notice(9571)[0] === "You have a mail\nHello" && notice(9571)[0] === '' && notice(9572, 'ko')[0] === "우편이 왔어요\n안녕",
    $db->rows('SELECT guid, live, toast_id, mail_at, changed_at FROM LiveSwitch WHERE guid IN (9571, 9572)'));
foreach (['Mail', 'PlayerMail'] as $table) {
    $db->run("DELETE FROM $table");
}

// ------------------------------------------------------------------ GAME-369: the bests a save keeps

/* A play of a player's on a chart as a save writes it (its best row alone), and the row as the save reads it back for what is judged after it. */
function counted(int $guid, int $chart, int $score): array
{
    global $db;
    $db->run("UPDATE Play SET plays = plays + 1, clears = clears + 1, score = $score WHERE user_id = $guid AND pattern_id = $chart");
    return $db->row('SELECT pattern_id, grade, score, judgement, isAllCombo, isPerfectPlay, plays, clears, counted,
        (SELECT SUM(plays) FROM Play WHERE user_id = :g) AS played FROM Play WHERE pattern_id = :p AND user_id = :g', [':p' => $chart, ':g' => $guid]) + ['took' => 1];
}
/* What the rules read of a player's bests, each list by the chart's number. */
function bests(OdqFacts $facts): array
{
    $bests = $facts->get('bests');
    foreach ($bests as &$list) {
        ksort($list);
    }
    return $bests;
}
$db->run('DELETE FROM Play WHERE user_id = 9573');
foreach ([1, 10, 19] as $chart) {
    save(9573, $chart, start(9573, $chart));
}
OdqOnce::forget();
$before = bests(odq_facts_now(9573));
odq_forget_player(9573, true, counted(9573, 10, 777));
$kept = odq_facts_now(9573)->known('bests') !== null;
check('GAME-369 after a play the rules have the new best beside the others, which are not read again', $kept && bests(odq_facts_now(9573)) === bests(odq_facts(9573))
    && bests(odq_facts_now(9573)) !== $before && count($before['records']) === 3, [$before, $kept, bests(odq_facts_now(9573)), bests(odq_facts(9573))]);
// The other phone's play on another chart is in the database before this one's save.
counted(9573, 19, 555);
odq_forget_player(9573, true, counted(9573, 10, 888));
$kept = odq_facts_now(9573)->known('bests') !== null;
check('GAME-369 another phone of theirs had a play counted meanwhile: all of them are read again', !$kept && bests(odq_facts_now(9573)) === bests(odq_facts(9573))
    && bests(odq_facts_now(9573))['records'][19][2] === 555, [$kept, bests(odq_facts_now(9573)), bests(odq_facts(9573))]);
OdqOnce::forget();

echo $failures ? "$failures failed\n" : "all passed\n";
exit($failures ? 1 : 0);

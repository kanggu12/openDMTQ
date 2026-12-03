<?php
/*
 * What the owner of the crowd's server has closed, asks for and sends (crowd.py, GAME-327), written as the admin pages write it:
 * a hundred and fifty locks of every kind of condition on the songs and charts the crowd does not play, one song that opens for
 * who has played four times, quests in the three places whose gifts are Q POINT alone (crowd_check.php counts those), and a mail
 * with a gift. Every new player starts with 100 Q.
 */

$app = getenv('OPENDMTQ_APP') ?: '/opt/opendmtq';
require_once "$app/game/src/config.php";
require_once "$app/game/src/db.php";
require_once "$app/game/src/content.php";

$db = OdqDb::main();
$db->run("INSERT INTO GameSetting (name, value) VALUES ('start_qpoint', '100') ON CONFLICT (name) DO UPDATE SET value = excluded.value");

$lock = static function (string $kind, int $target, array $rules, string $mode) use ($db): void {
    $db->run("INSERT INTO PlayLock (kind, target, mode, rules, keep_played, changed_at, changed_by) VALUES (:k, :t, :m, :r, 1, :now, 'crowd')",
        [':k' => $kind, ':t' => $target, ':m' => $mode, ':r' => json_encode($rules), ':now' => time()]);
};
// One of each kind, over and over; a price is a song's alone.
$rules = [['type' => 'level', 'value' => 60], ['type' => 'record', 'what' => 'grade', 'value' => 'S', 'count' => 40], ['type' => 'plays', 'value' => 5000],
    ['type' => 'record', 'what' => 'accuracy', 'value' => 100, 'count' => 60, 'line' => 5], ['type' => 'achievement', 'value' => 10],
    ['type' => 'date', 'value' => time() + 30 * 86400], ['type' => 'given'], ['type' => 'nobody']];
$prices = [['type' => 'max', 'value' => 5000], ['type' => 'q', 'value' => 2000]];
// The crowd plays the charts 100 to 199, of the songs 12 to 23.
$index = odq_song_index();
$played = [];
foreach ($index['charts'] as $chart => $of) {
    if ($chart >= 100 && $chart <= 199) {
        $played[$of[0]] = true;
    }
}
$n = 0;
foreach (array_keys($index['titles']) as $song) {
    if ($song === 1) {
        $lock('song', 1, [['type' => 'plays', 'value' => 4]], 'any');
    } elseif (!isset($played[$song])) {
        $lock('song', $song, [$rules[$n % count($rules)], $prices[$n % 2]], $n % 3 ? 'any' : 'all');
        $n++;
    }
}
foreach ($index['charts'] as $chart => $of) {
    if ($chart < 100 || $chart > 199) {
        $lock('chart', $chart, [$rules[$n % count($rules)], $rules[($n + 3) % count($rules)]], $n % 2 ? 'any' : 'all');
        $n++;
    }
}

$quest = static function (string $place, int $pos, array $goals, int $q) use ($db): void {
    $db->run("INSERT INTO Quest (place, pos, set_key, is_on, words, goals, gifts, who, since_guid, players, level, made_at, changed_at)
        VALUES (:p, :pos, '', 1, '[]', :g, :gifts, 'all', 0, '[]', :level, :now, :now)", [':p' => $place, ':pos' => $pos, ':g' => json_encode($goals),
        ':gifts' => json_encode([['type' => 'q', 'value' => $q]]), ':level' => $place === 'level' ? 1 : null, ':now' => time()]);
};
// Six plays, then six more, which only a player with two phones has; two different songs; more than anybody plays.
$quest('level', 0, [['what' => 'play', 'count' => 6]], 7);
$quest('level', 1, [['what' => 'play', 'count' => 6]], 5);
$quest('weekly', 0, [['what' => 'clear', 'count' => 2, 'different' => true]], 3);
$quest('game', 0, [['what' => 'all_combo', 'count' => 900]], 1000);
$db->run("INSERT INTO Mail (set_key, words, gift, who, since_guid, players, notice, show_at, until_at, made_at, made_by)
    VALUES ('', :w, :g, 'all', 0, '[]', 1, :from, NULL, :now, 'crowd')", [':w' => json_encode(['line' => ['ko' => '환영', 'en' => 'Welcome'], 'text' => ['ko' => '반가워요', 'en' => 'Hello']]),
    ':g' => json_encode(['type' => 'q', 'value' => 11]), ':from' => time() - 5, ':now' => time()]);

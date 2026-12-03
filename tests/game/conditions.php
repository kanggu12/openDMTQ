<?php
/*
 * Locks judged for a player and said in words (server/game/src/conditions.php), against the cases the admin pages' judge is
 * tested with as well (tests/game/conditions.json, tools/tests/test_conditions.py): the same lock and the same player give the
 * same answer, the same order and the same sentences in both. tests/game/protocol.sh runs this inside the throwaway server.
 *
 * Usage: php tests/game/conditions.php <the cases' file>      (exit status 0 when every check passed)
 */

$app = getenv('OPENDMTQ_APP') ?: '/opt/opendmtq';
require_once "$app/game/src/conditions.php";

// One line per check that fails, and one for all that passed: there are dozens.
$failures = 0;
$passed = 0;
function check(string $name, mixed $got, mixed $want): void
{
    global $failures, $passed;
    if ($got === $want) {
        $passed++;
        return;
    }
    $failures++;
    echo "FAIL $name\n  got  " . json_encode($got, JSON_UNESCAPED_UNICODE) . "\n  want " . json_encode($want, JSON_UNESCAPED_UNICODE) . "\n";
}

$book = json_decode((string)file_get_contents($argv[1]), true);
// A file that is no JSON would be zero cases, which is no pass.
if (!is_array($book) || !$book['cases']) {
    echo "FAIL the cases cannot be read\n";
    exit(1);
}
// The sentences of a day are in the server's time zone: the cases' own here.
date_default_timezone_set($book['zone']);
$names = $book['names'];
foreach ($book['cases'] as $case) {
    $known = $book['players'][$case['who']];
    // As the server reads them: what is held, as keys.
    $known['achievements'] = array_fill_keys($known['achievements'], true);
    $known['quests'] = array_fill_keys($known['quests'], true);
    $judged = odq_lock_judge($case['lock'], $case['kind'], $case['target'], new OdqFacts($known), $names['charts']);
    $says = null;
    if ($judged !== null) {
        $left = array_map(static function (array $one) use ($case): array {
            $at = array_search($one[0], $case['lock']['rules'], true);
            return [$at === false ? -1 : $at, $one[1], $one[2]];
        }, $judged['left']);
        $says = ['left' => $left, 'price' => $judged['price']] + odq_lock_words($judged, $names, $known['now']);
    }
    check($case['about'], $says, $case['says']);
    check($case['about'] . ', as its owner reads it', odq_lock_sentence($case['lock'], $names, $known['now']), $case['owner']);
}

/* Each part of what is known of a player is read when a rule asks for it, once: a level asks for no records. */
$read = [];
$facts = new OdqFacts(['now' => 1000, 'open' => []], static function (string $part) use (&$read): array {
    $read[] = $part;
    return $part === 'player' ? ['level' => 3, 'mpoint' => 0, 'qpoint' => 0, 'unlimited' => false] : [];
});
$level = ['mode' => 'any', 'rules' => [['type' => 'level', 'value' => 5]]];
odq_lock_judge($level, 'song', 1, $facts, []);
odq_lock_judge($level, 'song', 2, $facts, []);
check('a lock on a level reads the player once and nothing else', $read, ['player']);
odq_lock_judge(['mode' => 'any', 'rules' => [['type' => 'record', 'what' => 'clear']]], 'song', 1, $facts, []);
check('a lock on a record reads the records then', $read, ['player', 'records']);

echo $failures === 0 ? "PASS $passed checks of locks judged and said as the admin pages judge and say them\n" : "FAIL $failures checks of locks\n";
exit($failures === 0 ? 0 : 1);

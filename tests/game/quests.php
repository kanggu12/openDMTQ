<?php
/*
 * The quests' rules (server/game/src/quest_rules.php) against the cases the admin pages' are tested with as well
 * (tests/game/quests.json, tools/tests/test_quest_rules.py): the rounds of a day and a week over every edge of the calendar,
 * whose turn it is, which quest a player has, what a play counts for, and the goals' words. tests/game/protocol.sh runs this
 * inside the throwaway server.
 *
 * Usage: php tests/game/quests.php <the cases' file>      (exit status 0 when every check passed)
 */

$app = getenv('OPENDMTQ_APP') ?: '/opt/opendmtq';
require_once "$app/game/src/quest_rules.php";
require_once "$app/game/src/achievement.php";

// One line per check that fails, and one for all that passed: there are over a hundred.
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
if (!is_array($book) || !$book['rounds']) {
    echo "FAIL the cases cannot be read\n";
    exit(1);
}
date_default_timezone_set($book['zone']);
foreach ($book['rounds'] as $case) {
    check('round: ' . $case['about'], odq_round($case['rule'], $case['now']), $case['round']);
}
foreach ($book['turns'] as $case) {
    check('turn: ' . $case['about'], odq_turn($case['last'], $case['quests'], $case['number']), $case['turn']);
}
foreach ($book['lines'] as $case) {
    $now = odq_quest_now($case['line'], $case['round'], $case['turn'], $case['guid'], $case['level'], array_fill_keys($case['done'], true), $book['now']);
    check('line: ' . $case['about'], $now === null ? null : [$now[0]['id'], $now[1], $now[2]], $case['now']);
}
foreach ($book['kept'] as $case) {
    $counts = odq_quest_counts($case['goals'], $case['kept']);
    check('kept: ' . $case['about'], $counts, $case['counts']);
    check('kept again: ' . $case['about'], odq_quest_kept($case['goals'], $counts), $case['again']);
}
foreach ($book['counted'] as $case) {
    check('play: ' . $case['about'], odq_quest_counted($case['goals'], $case['counts'], $case['play'], $book['names']['charts'][$case['play'][0]]),
        [$case['after'], $case['moved'], $case['reached']]);
}
$fits = odq_chart_fits($book['names']['charts'], array_fill_keys($book['hidden'], true));
foreach ($book['sound'] as $case) {
    check('can be done: ' . $case['about'], odq_quest_sound(['goals' => $case['goals']], $book['names']['charts'], $fits), $case['sound']);
}
foreach ($book['shut'] as $case) {
    $locks = array_combine(array_map(static fn (array $lock): string => "$lock[kind]:$lock[target]", $case['locks']), $case['locks']);
    $quests = array_column($case['quests'], null, 'id');
    $shut = odq_shut($locks, $quests, $book['names']['charts'], $fits, array_fill_keys($case['given'], true), $book['now']);
    check('nobody can open: ' . $case['about'], array_keys(array_filter($quests, static fn (array $quest): bool => $quest['on']
        && odq_quest_sound($quest, $book['names']['charts'], $fits, $shut))), $case['can']);
}
foreach ($book['detail'] as $case) {
    check('the detail: ' . $case['about'], odq_quest_detail($case['goals'], $case['dates'], $case['text']), $case['shown']);
}
foreach ($book['words'] as $case) {
    check('words: ' . $case['says']['name']['en'], odq_quest_words($case['quest'], $book['names']), $case['says']);
    check('lines: ' . $case['says']['name']['en'], array_map(static fn (array $goal): array => odq_goal_line($goal, $book['names']), $case['quest']['goals']), $case['goals']);
}

/* The achievements a lock can ask for are the ones this server gives, with the game's own conditions (achievement.php). */
$given = array_filter(OPENDMTQ_ACHIEVEMENTS, static fn (array $one): bool => !in_array($one[0], ['EFFECTOR', 'ITEM_USE', 'BREAK'], true));
check('the achievements in goals.json', array_map(static fn (array $one): array => array_slice($one, 0, 3), $given), odq_goal_book()['achievements']);

echo $failures === 0 ? "PASS $passed checks of quests as the admin pages have them\n" : "FAIL $failures checks of quests\n";
exit($failures === 0 ? 0 : 1);

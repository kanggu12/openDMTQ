<?php
/*
 * Quests, their rules: which one is on, what a play counts for, and what its goals are called. Worked out from what it is
 * handed alone, so that the admin pages (tools/opendmtq_tools/quest_rules.py) say the same quest with the same words:
 * tests/game/quests.json has the cases both are tested with. The places of the game's QUEST screen, what a goal may ask and
 * the ready-made lines are in server/schema/goals.json.
 *
 * quest  ["id", "pos", "words" => [] or ["name" => words, "text" => words], "goals" => [goal, ...], "gifts" => [gift, ...],
 *         "who" => "all"|"new"|"some", "since_guid", "players" => [guid, ...], "level" => null|number, "from_at", "until_at"]
 * goal   what a record's rule asks (conditions.php), of one play: ["what" => also "play" and "combo", "value"?, "song"?, "line"?,
 *         "signature"?, "stars"?, "count"?: so many plays, "different"?: 1 where each song counts once]
 * gift   ["type" => "max"|"q"|"exp"|"item"|"song"|"chart", "value" => amount or number]
 * rule   of a place: ["each" => "day"|"week"|"done", "day" => 1 to 7 from Monday, "hour" => 0 to 23]
 */

require_once __DIR__ . '/conditions.php';

/*
 * The round a place's line is in at $now, in the server's time zone: ['id' => its first day as a number (20261204), 'number' =>
 * one more each round, 'from' => when it began, 'until' => when the next one begins]. Null for a line whose quests are done
 * once, one after the other.
 */
function odq_round(array $rule, int $now): ?array
{
    $each = $rule['each'] ?? 'done';
    if ($each !== 'day' && $each !== 'week') {
        return null;
    }
    $hour = (int)($rule['hour'] ?? 0);
    [$y, $m, $d] = array_map('intval', explode(' ', date('Y n j', $now)));
    // Today's round begins at its hour: before it, yesterday's goes on.
    $back = $now < mktime($hour, 0, 0, $m, $d, $y) ? 1 : 0;
    if ($each === 'week') {
        // Back to the line's day of the week, 1 is Monday.
        $today = (int)date('N', mktime(12, 0, 0, $m, $d - $back, $y));
        $back += ($today - (int)($rule['day'] ?? 1) + 7) % 7;
    }
    // By the calendar and never by seconds: a day with a clock change has 23 or 25 hours.
    $from = mktime($hour, 0, 0, $m, $d - $back, $y);
    $days = intdiv(gmmktime(0, 0, 0, (int)date('n', $from), (int)date('j', $from), (int)date('Y', $from)), 86400);
    return ['id' => (int)date('Ymd', $from), 'number' => $each === 'week' ? intdiv($days + 3, 7) : $days,
            'from' => $from, 'until' => mktime($hour, 0, 0, $m, $d - $back + ($each === 'week' ? 7 : 1), $y)];
}

/*
 * Whose turn it is in a line that goes round: the id of one of $quests (in their order), or null without any. $last: the turn
 * kept last, ["number" => its round's, "quest" => its id, "pos" => its place in the line]. The quest of a round stays for it
 * whatever is added to the line meanwhile; one that is gone hands over to the next after its place.
 */
function odq_turn(?array $last, array $quests, int $number): ?int
{
    $quests = array_values($quests);
    $many = count($quests);
    if ($many === 0) {
        return null;
    }
    if ($last === null) {
        return $quests[0]['id'];
    }
    $on = max(0, $number - (int)$last['number']);
    $at = array_search((int)$last['quest'], array_column($quests, 'id'), true);
    if ($at === false) {
        // The first one after its place, which is already the next.
        $at = 0;
        foreach ($quests as $i => $quest) {
            if ($quest['pos'] > (int)$last['pos']) {
                $at = $i;
                break;
            }
        }
        $on = max(0, $on - 1);
    }
    return $quests[($at + $on) % $many]['id'];
}

/* Whether a quest or a mail is for a player: everybody, the players numbered after its since_guid, or those it names. */
function odq_for_player(array $row, int $guid): bool
{
    return match ($row['who'] ?? 'all') {
        'all' => true,
        'new' => $guid > (int)$row['since_guid'],
        default => in_array($guid, $row['players'], true),
    };
}

/* Whether something with from_at and until_at is there at $now. */
function odq_is_time(array $row, int $now): bool
{
    return ($row['from_at'] === null || $now >= $row['from_at']) && ($row['until_at'] === null || $now < $row['until_at']);
}

/*
 * The quest a place has for a player now: [the quest, its round (0 for one done once), its place in the line from 0], or null.
 * $line: the place's quests that are on, in their order; $round: odq_round(); $turn: odq_turn()'s id for the line's quests for
 * everybody; $done: ["<id>:<round>" => true]. One for new players or for this one by name comes first, until it is done.
 */
function odq_quest_now(array $line, ?array $round, ?int $turn, int $guid, int $level, array $done, int $now): ?array
{
    $line = array_values(array_filter($line, static fn (array $quest): bool => odq_is_time($quest, $now)));
    foreach ($line as $at => $quest) {
        if ($quest['who'] !== 'all' && odq_for_player($quest, $guid) && !isset($done[$quest['id'] . ':0'])) {
            return [$quest, 0, $at];
        }
    }
    foreach ($line as $at => $quest) {
        if ($quest['who'] !== 'all') {
            continue;
        }
        if ($round !== null) {
            if ($quest['id'] === $turn) {
                return [$quest, $round['id'], $at];
            }
        } elseif (!isset($done[$quest['id'] . ':0'])) {
            // One after the other; the line waits for the level its next one begins at.
            return $level >= (int)$quest['level'] ? [$quest, 0, $at] : null;
        }
    }
    return null;
}

/* How often a goal is reached: its count kept as a number, or as the songs it was reached on. */
function odq_goal_count($kept): int
{
    return is_array($kept) ? count($kept) : (int)$kept;
}

/*
 * How many songs the server has for each chart a goal can ask for: ["<line>:<difficulty>:<stars>" => songs], each part as a
 * goal has it, '' for any line or difficulty and 0 for any stars, and "song:<id>" for each song. $hidden: [song id => true], the
 * songs the list hides, which nobody finds to play. Kept with the song list's index (content.php).
 */
function odq_chart_fits(array $charts, array $hidden = []): array
{
    $songs = [];
    foreach ($charts as [$song, $line, $signature, $stars]) {
        if (isset($hidden[$song])) {
            continue;
        }
        $songs["song:$song"][$song] = true;
        // Every goal this chart fulfils: its own line or any, its own difficulty or any, its stars and all below.
        foreach ([$line, ''] as $l) {
            foreach ([$signature, ''] as $s) {
                for ($n = 0; $n <= $stars; $n++) {
                    $songs["$l:$s:$n"][$song] = true;
                }
            }
        }
    }
    return array_map('count', $songs);
}

/*
 * Whether the server has the songs a goal asks for: none of a kind it names, and nobody could ever reach it. $shut: the songs with
 * something nobody can open (odq_shut()).
 */
function odq_goal_possible(array $goal, array $charts, array $fits, array $shut = []): bool
{
    // Any of those charts that is of the kind asked.
    $any = static function (array $charts) use ($goal): bool {
        foreach ($charts as $chart) {
            if (odq_play_meets(['what' => 'play'] + $goal, [0, 'S', 0, 0, true, true], $chart)) {
                return true;
            }
        }
        return false;
    };
    if (isset($goal['song'])) {
        $song = (int)$goal['song'];
        return isset($fits["song:$song"]) && $any($shut[$song]['left'] ?? $charts);
    }
    $songs = $fits[($goal['line'] ?? '') . ':' . ($goal['signature'] ?? '') . ':' . (int)($goal['stars'] ?? 0)] ?? 0;
    // Without the songs whose charts of that kind are all among what nobody can open.
    foreach ($shut as $song => $of) {
        $songs -= isset($fits["song:$song"]) && $any($of['all']) && !$any($of['left']) ? 1 : 0;
    }
    return $songs >= (empty($goal['different']) ? 1 : max(1, (int)($goal['count'] ?? 1)));
}

/*
 * The songs with something nobody can open now, song => ['all' => its charts, 'left' => those that are not so]: closed by a lock none
 * of whose rules can ever hold, and given by nothing. A rule or a gift of a quest is a way only where the quest can be done, so one
 * that asks for the very song it alone opens shuts it. $locks: odq_locks(); $quests: every quest, by id; $given: "song:12" => true of
 * what a mail that is there gives. Worked out from nothing that can be done: each quest found to be so may open the song of another.
 */
function odq_shut(array $locks, array $quests, array $charts, array $fits, array $given, int $now): array
{
    $tight = [];
    foreach ($locks as $name => $lock) {
        $rules = $lock['rules'] ?: [['type' => 'nobody']];
        // The kinds of rule that can be no way; any other may hold some day.
        $hard = count(array_filter($rules, static fn (array $rule): bool => in_array($rule['type'] ?? '', ['nobody', 'given', 'quest'], true)));
        if ($lock['kind'] !== 'item' && ($lock['mode'] === 'all' ? $hard > 0 : $hard === count($rules)) && !isset($given[$name]) && odq_is_time($lock, $now)) {
            $tight[$name] = ['rules' => $rules] + $lock;
        }
    }
    $gives = [];
    foreach ($tight ? $quests : [] as $id => $quest) {
        foreach ($quest['gifts'] as $gift) {
            $gives[($gift['type'] ?? '') . ':' . (int)($gift['value'] ?? 0)][] = $id;
        }
    }
    // One that is off was on for some, and its turn may come again.
    $can = array_filter($quests, static fn (array $quest): bool => !$quest['on']);
    do {
        $closed = array_filter($tight, static function (array $lock) use ($gives, $can): bool {
            $by = $gives["$lock[kind]:$lock[target]"] ?? [];
            if (array_intersect_key(array_flip($by), $can)) {
                return false;
            }
            $ways = count(array_filter($lock['rules'], static fn (array $rule): bool => match ($rule['type'] ?? '') {
                'nobody' => false,
                'quest' => isset($can[(int)($rule['value'] ?? 0)]),
                // With no quest that gives it, the owner does, by name or with a mail to come.
                'given' => !$by,
                default => true,
            }));
            return $lock['mode'] === 'all' ? $ways < count($lock['rules']) : $ways === 0;
        });
        if (!$closed) {
            return [];
        }
        $songs = [];
        foreach ($closed as $lock) {
            $songs[$lock['kind'] === 'song' ? $lock['target'] : ($charts[$lock['target']][0] ?? 0)] = ['all' => [], 'left' => []];
        }
        foreach ($charts as $id => $chart) {
            if (isset($songs[$chart[0]])) {
                $songs[$chart[0]]['all'][] = $chart;
                if (!isset($closed["song:$chart[0]"]) && !isset($closed["chart:$id"])) {
                    $songs[$chart[0]]['left'][] = $chart;
                }
            }
        }
        $more = array_filter(array_diff_key($quests, $can), static fn (array $quest): bool => odq_quest_sound($quest, $charts, $fits, $songs));
        $can += $more;
    } while ($more);
    return $songs;
}

/*
 * Whether a quest can be shown and done: one to five goals, each of a kind this version knows and possible with the server's
 * songs, but for those nobody can open ($shut). Any other stands aside in its line, which goes on without it: the game ends at a
 * quest of more goals or of none, and a line whose next quest nobody can do would end there for everyone.
 */
function odq_quest_sound(array $quest, array $charts, array $fits, array $shut = []): bool
{
    $asks = odq_goal_book()['goal'];
    if (!is_array($quest['goals']) || count($quest['goals']) < 1 || count($quest['goals']) > $asks['most']) {
        return false;
    }
    foreach ($quest['goals'] as $goal) {
        if (!is_array($goal) || !in_array($goal['what'] ?? null, $asks['what'], true) || !odq_goal_possible($goal, $charts, $fits, $shut)) {
            return false;
        }
    }
    return true;
}

/* Which goal it is, whatever its target and its place in the list: what it asks of a play, as "clear, line 4, signature 2". */
function odq_goal_key(array $goal): string
{
    $key = (string)($goal['what'] ?? 'clear');
    foreach (['value', 'song', 'line', 'signature', 'stars'] as $part) {
        $key .= isset($goal[$part]) ? ", $part $goal[$part]" : '';
    }
    return $key;
}

/*
 * How far each goal of a quest is, in their order, from what is kept of them by what they ask (odq_quest_kept()). So a goal goes on
 * from its count when its target changes or it moves in the list, and one that was not there before begins at 0. Where each song
 * counts once its songs are kept, under a name of their own: without that from now on, the goal goes on from their number.
 */
function odq_quest_counts(array $goals, array $kept): array
{
    return array_map(static function (array $goal) use ($kept, $goals): int|array {
        $key = odq_goal_key($goal);
        $songs = is_array($kept["songs: $key"] ?? null) ? $kept["songs: $key"] : [];
        if (!empty($goal['different'])) {
            return $songs;
        }
        // Beside a goal of the same that still counts each song once, the songs are that one's.
        $theirs = array_filter($goals, static fn (array $other): bool => !empty($other['different']) && odq_goal_key($other) === $key);
        $many = $kept[$key] ?? ($theirs ? 0 : count($songs));
        return is_int($many) ? $many : 0;
    }, array_values($goals));
}

/* The counts of a quest's goals as they are kept: by what each asks, and two that ask the same of a play as one, the further. */
function odq_quest_kept(array $goals, array $counts): array
{
    $out = [];
    foreach (array_values($goals) as $i => $goal) {
        $key = (empty($goal['different']) ? '' : 'songs: ') . odq_goal_key($goal);
        if (!isset($out[$key]) || odq_goal_count($counts[$i]) > odq_goal_count($out[$key])) {
            $out[$key] = $counts[$i];
        }
    }
    return $out;
}

/*
 * A play counted into a quest: [the counts after it, whether any goal went on, whether all are reached]. $play: as a best's
 * row, with the longest combo at its end (conditions.php); $chart: [song, line, signature, stars].
 */
function odq_quest_counted(array $goals, array $counts, array $play, array $chart): array
{
    $moved = false;
    $reached = true;
    $out = [];
    foreach ($goals as $i => $goal) {
        $need = max(1, (int)($goal['count'] ?? 1));
        $kept = $counts[$i] ?? (empty($goal['different']) ? 0 : []);
        $counts_now = odq_goal_count($kept) < $need && odq_play_meets($goal, $play, $chart);
        if ($counts_now && is_array($kept)) {
            // Each song once.
            $counts_now = !in_array($chart[0], $kept, true);
            $kept = $counts_now ? [...$kept, $chart[0]] : $kept;
        } elseif ($counts_now) {
            $kept = (int)$kept + 1;
        }
        $moved = $moved || $counts_now;
        $reached = $reached && odq_goal_count($kept) >= $need;
        $out[] = $kept;
    }
    return [$out, $moved, $reached && $out !== []];
}

/* A goal's line: "HARD 3곡 클리어", "Clear 3 songs in HARD". */
function odq_goal_line(array $goal, array $names): array
{
    $book = odq_goal_book();
    $what = isset($book['what'][$goal['what'] ?? '']) ? $goal['what'] : 'clear';
    $many = max(1, (int)($goal['count'] ?? 1));
    $of = isset($goal['song']) ? ($many > 1 ? 'times' : 'here') : ($many > 1 ? (empty($goal['different']) ? 'many' : 'different') : 'any');
    return odq_goal_fill($book['words'][odq_record_kind($what) . $of]['line'], odq_record_marks($goal, $what, $many, $names));
}

/*
 * What the game's detail of a quest shows over its goals: the goals always, its round's days where they fit with an empty line
 * after them, then its text where it fits likewise. What does not fit stays on the site.
 */
function odq_quest_detail(int $goals, bool $dates, array $text): array
{
    ['lines' => $room, 'wide' => $wide] = odq_goal_book()['detail'];
    $room -= $goals;
    $dates = $dates && $room >= 2;
    $room -= $dates ? 2 : 0;
    // The lines of the longer of its two languages, a wide letter taking two places.
    $lines = 0;
    foreach ($text as $said) {
        $lines = max($lines, $said === '' ? 0 : array_sum(array_map(static fn (string $line): int => max(1, intdiv(mb_strwidth($line, 'UTF-8') + $wide - 1, $wide)), explode("\n", $said))));
    }
    return ['dates' => $dates, 'text' => $lines > 0 && $lines < $room];
}

/* What a quest is called and says: the owner's words, else its one goal's line or how many goals it has. */
function odq_quest_words(array $quest, array $names): array
{
    $goals = $quest['goals'];
    $said = static fn ($words): ?array => is_array($words) && trim(($words['ko'] ?? '') . ($words['en'] ?? '')) !== ''
        // One language alone goes to both.
        ? ['ko' => trim($words['ko'] ?? '') !== '' ? trim($words['ko']) : trim($words['en']), 'en' => trim($words['en'] ?? '') !== '' ? trim($words['en']) : trim($words['ko'])]
        : null;
    return ['name' => $said($quest['words']['name'] ?? null)
                ?? (count($goals) === 1 ? odq_goal_line($goals[0], $names) : odq_goal_fill(odq_goal_book()['goals'], ['n' => count($goals)])),
            'text' => $said($quest['words']['text'] ?? null) ?? ['ko' => '', 'en' => '']];
}

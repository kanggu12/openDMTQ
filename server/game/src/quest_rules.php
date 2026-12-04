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

/* The kind of chart a goal or a rule asks for, [song, line, difficulty, stars and more]: null for any song, line or difficulty. */
function odq_goal_kind(array $goal): array
{
    return [isset($goal['song']) ? (int)$goal['song'] : null, isset($goal['line']) ? (int)$goal['line'] : null,
            isset($goal['signature']) ? (int)$goal['signature'] : null, (int)($goal['stars'] ?? 0)];
}

/* Whether one of these charts is of a kind. */
function odq_kind_in(array $kind, array $charts): bool
{
    [$song, $line, $signature, $stars] = $kind;
    foreach ($charts as $chart) {
        if (($song === null || $chart[0] === $song) && ($line === null || $chart[1] === $line) && ($signature === null || $chart[2] === $signature) && $chart[3] >= $stars) {
            return true;
        }
    }
    return false;
}

/* How many songs the server has with a chart of a kind that is not shut. $shut: the songs with something closed (odq_shut()). */
function odq_kind_songs(array $kind, array $charts, array $fits, array $shut): int
{
    [$song, $line, $signature, $stars] = $kind;
    if ($song !== null) {
        return isset($fits["song:$song"]) && odq_kind_in($kind, $shut[$song]['left'] ?? $charts) ? 1 : 0;
    }
    $songs = $fits["$line:$signature:$stars"] ?? 0;
    // Without the songs whose charts of that kind are all among what is closed.
    foreach ($shut as $song => $of) {
        $songs -= isset($fits["song:$song"]) && odq_kind_in($kind, $of['all']) && !odq_kind_in($kind, $of['left']) ? 1 : 0;
    }
    return $songs;
}

/* How many songs of its kind a goal needs: one, however often it is to be played, or as many as it counts once each. */
function odq_goal_needs(array $goal): int
{
    return empty($goal['different']) || isset($goal['song']) ? 1 : max(1, (int)($goal['count'] ?? 1));
}

/*
 * Whether the server has the songs a goal asks for: none of a kind it names, and nobody could ever reach it. $shut: the songs with
 * something that is closed for good (odq_shut()).
 */
function odq_goal_possible(array $goal, array $charts, array $fits, array $shut = []): bool
{
    $kind = odq_goal_kind($goal);
    $need = odq_goal_needs($goal);
    $songs = $fits["$kind[1]:$kind[2]:$kind[3]"] ?? 0;
    // Enough whatever is shut, or too few without it: no chart is looked at.
    if ($kind[0] === null && ($songs < $need || $songs - count($shut) >= $need)) {
        return $songs >= $need;
    }
    return odq_kind_songs($kind, $charts, $fits, $shut) >= $need;
}

/*
 * What is closed for good: no player who begins anew ever opens it by playing, "song:12" => its lock. Worked out from what is open to them
 * at first, one thing after the other, until nothing more comes in. A thing comes in when a mail or a quest that can be done gives it, or
 * when as many of its rules as its lock asks for can hold: a price, a day and an achievement as they are; a level once there is a song to
 * play, or at once where players begin at it ($level); a number of plays and a record once what is in has the songs for it; a quest once
 * its goals can be reached with what is in; "given" where no quest gives it, as the owner does then, by name or with a mail to come. A lock
 * that is over or has not begun closes nothing. $locks: odq_locks(); $quests: every quest, by id, one that is off as well, as its turn may
 * come again; $given: "song:12" => true of what a mail that is there gives; $done: quests taken as done, id => true.
 */
function odq_closed_for_good(array $locks, array $quests, array $charts, array $fits, array $given, int $now, int $level = 1, array $done = []): array
{
    $closed = array_filter($locks, static fn (array $lock, string $name): bool => !isset($given[$name]) && odq_is_time($lock, $now), ARRAY_FILTER_USE_BOTH);
    if (!$closed) {
        return [];
    }
    $shut = odq_shut($closed, $charts);
    // Each song's charts: what names a song looks at no other.
    $of = [];
    foreach ($charts as $id => $chart) {
        $of[$chart[0]][$id] = $chart;
    }
    // Of each thing ("song:12") and each quest (its id) that is not in yet, how much is missing for it. Who waits for a quest; who waits for so
    // many songs of a kind, with the kinds by the song they name (0 for none) and how many songs of each are in. What is to come in next.
    $missing = $after = $wait = $kinds = $have = $next = [];
    // Whether what a goal asks for is in; where it can come in later, whoever asks waits for it.
    $asks = static function (string|int $who, array $goal) use ($charts, $fits, $shut, $of, &$wait, &$kinds, &$have): bool {
        $kind = odq_goal_kind($goal);
        $need = odq_goal_needs($goal);
        [$song, $line, $signature, $stars] = $kind;
        $all = $song === null ? $fits["$line:$signature:$stars"] ?? 0 : odq_kind_songs($kind, $of[$song] ?? [], $fits, []);
        // So many that the closed ones are not needed: nothing is counted.
        if ($song === null && $all - count($shut) >= $need) {
            return true;
        }
        $key = "$song:$line:$signature:$stars";
        $have[$key] ??= odq_kind_songs($kind, $song === null ? $charts : $of[$song] ?? [], $fits, $shut);
        if ($have[$key] < $need && $need <= $all) {
            $kinds[$song ?? 0][$key] = $kind;
            $wait[$key][$need][] = $who;
        }
        return $have[$key] >= $need;
    };
    // The quests that are a way to something of it: what each gives, and what waits for it.
    $gives = [];
    foreach ($quests as $id => $quest) {
        foreach ($quest['gifts'] as $gift) {
            $name = ($gift['type'] ?? '') . ':' . (int)($gift['value'] ?? 0);
            if (isset($closed[$name])) {
                $gives[$name] = true;
                $after[$id][$name] = true;
            }
        }
    }
    foreach ($closed as $name => $lock) {
        $held = 0;
        foreach ($lock['rules'] as $rule) {
            $type = $rule['type'] ?? '';
            $value = (int)($rule['value'] ?? 0);
            if ($type === 'quest') {
                $held += isset($done[$value]) ? 1 : 0;
                $after[$value][] = $name;
                continue;
            }
            $held += match ($type) {
                'nobody' => false,
                'given' => !isset($gives[$name]),
                'level' => $value <= $level || $asks($name, []),
                'plays' => $asks($name, array_intersect_key($rule, ['song' => true])),
                'record' => $asks($name, ['different' => 1] + $rule),
                default => true,
            } ? 1 : 0;
        }
        // All of its rules, or any one; a lock without a rule opens for nobody.
        $missing[$name] = $lock['mode'] === 'all' || !$lock['rules'] ? max(1, count($lock['rules'])) - $held : ($held > 0 ? 0 : 1);
        if ($missing[$name] === 0) {
            $next[] = $name;
        }
    }
    foreach (array_intersect_key($quests, $after) as $id => $quest) {
        if (isset($done[$id])) {
            $next[] = $id;
        } elseif (odq_quest_sound($quest, $charts, $fits)) {
            $missing[$id] = count(array_filter($quest['goals'], static fn (array $goal): bool => !$asks($id, $goal)));
            if ($missing[$id] === 0) {
                $next[] = $id;
            }
        }
    }
    while ($next) {
        $who = array_pop($next);
        $less = [];
        if (is_int($who)) {
            // A quest can be done: what it gives is in, and those that ask for it have one rule less to go; of those taken as done that is counted.
            foreach ($after[$who] as $name => $for) {
                if ($for === true) {
                    $next[] = $name;
                } elseif (!isset($done[$who])) {
                    $less[] = $for;
                }
            }
        } elseif (isset($closed[$who])) {
            ['kind' => $kind, 'target' => $target] = $closed[$who];
            unset($closed[$who]);
            $song = $kind === 'song' ? $target : $charts[$target][0] ?? 0;
            if ($kind !== 'item' && !isset($closed["song:$song"]) && isset($fits["song:$song"])) {
                // The charts that can be played now, and the kinds this song had none of before them.
                $new = array_filter($kind === 'song' ? $of[$song] : [$target => $charts[$target]], static fn (int $id): bool => !isset($closed["chart:$id"]), ARRAY_FILTER_USE_KEY);
                foreach (($kinds[0] ?? []) + ($kinds[$song] ?? []) as $key => $asked) {
                    if (odq_kind_in($asked, $new) && !odq_kind_in($asked, $shut[$song]['left'])) {
                        array_push($less, ...$wait[$key][++$have[$key]] ?? []);
                    }
                }
                $shut[$song]['left'] += $new;
            }
        }
        foreach ($less as $one) {
            if (--$missing[$one] === 0) {
                $next[] = $one;
            }
        }
    }
    return $closed;
}

/* The songs with something closed, song => ['all' => its charts, 'left' => those that are not so], by what is closed ("song:12" => its lock). */
function odq_shut(array $closed, array $charts): array
{
    $songs = [];
    foreach ($closed as $lock) {
        if ($lock['kind'] !== 'item') {
            $songs[$lock['kind'] === 'song' ? $lock['target'] : $charts[$lock['target']][0] ?? 0] = ['all' => [], 'left' => []];
        }
    }
    foreach ($songs ? $charts : [] as $id => $chart) {
        if (isset($songs[$chart[0]])) {
            $songs[$chart[0]]['all'][$id] = $chart;
            if (!isset($closed["song:$chart[0]"]) && !isset($closed["chart:$id"])) {
                $songs[$chart[0]]['left'][$id] = $chart;
            }
        }
    }
    return $songs;
}

/*
 * Whether a quest can be shown and done: one to five goals, each of a kind this version knows and possible with the server's
 * songs, but for those closed for good ($shut). Any other stands aside in its line, which goes on without it: the game ends at a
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

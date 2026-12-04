<?php
/*
 * Conditions: what closes a song, a chart or an item until it is so, how far a player is with it, and the sentences about it
 * in both languages. Worked out from what it is handed alone (a lock, what is known of a player, the server's names), so
 * that the admin pages' judge (tools/opendmtq_tools/conditions.py) gives the same for the same: tests/game/conditions.json
 * has the cases both are tested with. The kinds of rule and every word of a sentence are in server/schema/goals.json.
 *
 * lock   {"mode": "any"|"all", "rules": [rule, ...], "keep_played": 0|1, "from_at": null|unix time, "until_at": null|unix time}
 * rule   {"type": "level"|"max"|"q"|"quest"|"achievement"|"date", "value": whole number}
 *        {"type": "plays", "value": number, "song"?: song id}
 *        {"type": "record", "what": "grade"|"clear"|"all_combo"|"perfect"|"score"|"accuracy", "value"?: "S" or a number,
 *         "song"?, "line"?: 3|4|5, "signature"?: 0 to 3, "stars"?: at least that many, "count"?: that many songs}
 *        {"type": "given"}, {"type": "nobody"}
 * names  ["charts" => [chart => [song, line, signature, stars]], "songs" => [song => title],
 *         "quests" => [quest => ["ko", "en"]], "achievements" => ["ko" => [id => name], "en" => [id => name]]]
 */

require_once __DIR__ . '/config.php';

/* server/schema/goals.json, kept as the song list's index is (config.php's odq_made_of()). */
function odq_goal_book(): array
{
    static $book = null;
    return $book ??= odq_made_of('goals', __DIR__ . '/../../schema/goals.json', static function (string $text): array {
        $book = json_decode($text, true);
        // A file that cannot be read would leave every sentence empty: said as a fault, not served as silence.
        return is_array($book) ? $book : throw new RuntimeException('server/schema/goals.json cannot be read');
    });
}

/*
 * What is known of one player, each part read when a rule first asks for it and kept for the rules after it (the reader is handed
 * these facts too, for a part made of another):
 *   player        ['level', 'mpoint', 'qpoint', 'unlimited']
 *   records       [[chart, grade, score, accuracy in tenths of a percent, all combo, perfect play], ...], their best of each chart
 *   plays         [chart => how often they played it]
 *   achievements  [id => true], those the server keeps for them
 *   quests        [quest id => true], done in any round
 *   open          ["song:187" => ["open"|"closed", how]], what is settled for them by name
 *   now           the time it is judged for
 */
final class OdqFacts
{
    /* @param array<string,mixed> $known parts known already; $read: fn (string $part, OdqFacts $facts): mixed, for the others */
    public function __construct(private array $known, private ?Closure $read = null)
    {
    }

    public function get(string $part): mixed
    {
        // array_key_exists: a part that was read and is empty is not read again.
        if (!array_key_exists($part, $this->known)) {
            $this->known[$part] = $this->read === null ? [] : ($this->read)($part, $this);
        }
        return $this->known[$part];
    }

    /* A part if it was read already, else null. */
    public function known(string $part): mixed
    {
        return $this->known[$part] ?? null;
    }

    /* How far the player is with rules asked about before: the same rule on two hundred songs is worked out once. */
    public array $have = [];
}

/* Whether a best play or a play of now is one a rule or a goal asks for: $play as a row of "records". */
function odq_play_meets(array $asked, array $play, array $chart): bool
{
    [, $grade, $score, $accuracy, $combo, $perfect] = $play;
    // The chart: its song, LINE, difficulty and at least so many stars, each only when asked.
    if ((isset($asked['song']) && $chart[0] !== (int)$asked['song']) || (isset($asked['line']) && $chart[1] !== (int)$asked['line'])
        || (isset($asked['signature']) && $chart[2] !== (int)$asked['signature']) || (isset($asked['stars']) && $chart[3] < (int)$asked['stars'])) {
        return false;
    }
    $value = $asked['value'] ?? 0;
    switch ($asked['what'] ?? 'clear') {
        case 'grade':
            $grades = odq_goal_book()['grades'];
            return array_search($grade, $grades, true) >= array_search((string)$value, $grades, true);
        case 'clear':
            return $grade !== 'F';
        case 'all_combo':
            return (bool)$combo;
        case 'perfect':
            return (bool)$perfect;
        case 'score':
            return $score >= (int)$value;
        case 'accuracy':
            return $accuracy >= (int)$value * 10;
        case 'play':
            return true;
        case 'combo':
            // A play's alone: a best keeps no combo.
            return ($play[6] ?? 0) >= (int)$value;
    }
    // A part a later version knows: not met here.
    return false;
}

/*
 * How far a player is with a rule: [what they have, what it asks, whether it holds]. A price never holds by itself: having the
 * money is not having paid, which is kept by name.
 */
function odq_rule_have(array $rule, OdqFacts $facts, array $charts): array
{
    // Every field of a rule, as one text: rules that ask the same are told together.
    $key = json_encode($rule);
    return $facts->have[$key] ??= odq_rule_worked($rule, $facts, $charts);
}

function odq_rule_worked(array $rule, OdqFacts $facts, array $charts): array
{
    $value = $rule['value'] ?? 0;
    switch ($rule['type'] ?? '') {
        case 'level':
            $have = $facts->get('player')['level'];
            return [$have, (int)$value, $have >= (int)$value];
        case 'max':
        case 'q':
            $player = $facts->get('player');
            $have = $player['unlimited'] ? (int)$value : min((int)$value, $player[$rule['type'] === 'max' ? 'mpoint' : 'qpoint']);
            return [$have, (int)$value, false];
        case 'quest':
            $done = isset($facts->get('quests')[(int)$value]);
            return [(int)$done, 1, $done];
        case 'achievement':
            $held = isset($facts->get('achievements')[(int)$value]);
            return [(int)$held, 1, $held];
        case 'plays':
            $have = 0;
            foreach ($facts->get('plays') as $chart => $n) {
                $have += !isset($rule['song']) || ($charts[$chart][0] ?? 0) === (int)$rule['song'] ? $n : 0;
            }
            return [$have, (int)$value, $have >= (int)$value];
        case 'record':
            // Each song once, however many of its charts it was done on. On one song there is nothing to count.
            $songs = [];
            foreach ($facts->get('records') as $row) {
                $chart = $charts[$row[0]] ?? null;
                if ($chart !== null && odq_play_meets($rule, $row, $chart)) {
                    $songs[$chart[0]] = true;
                }
            }
            $need = isset($rule['song']) ? 1 : max(1, (int)($rule['count'] ?? 1));
            return [min($need, count($songs)), $need, count($songs) >= $need];
        case 'date':
            $come = $facts->get('now') >= (int)$value;
            return [(int)$come, 1, $come];
    }
    // Given, nobody, and a kind a later version knows: only what is settled for the player by name opens it.
    return [0, 1, false];
}

/* The songs and charts a player has a record on, as ["song:1" => true, "chart:101" => true], worked out once. */
function odq_played(OdqFacts $facts, array $charts): array
{
    if (!isset($facts->have['played'])) {
        $played = [];
        foreach ($facts->get('records') as $row) {
            $played['chart:' . $row[0]] = true;
            $played['song:' . ($charts[$row[0]][0] ?? 0)] = true;
        }
        $facts->have['played'] = $played;
    }
    return $facts->have['played'];
}

/*
 * A lock judged for a player: null when it is open to them, else
 *   ['left' => [[rule, have, need], ...] the rules that do not hold, the nearest first, 'mode' => 'any'|'all',
 *    'price' => ['max'|'q', amount] they can open it for now, or null]
 * $kind and $target: what it closes. What is settled for the player by name comes first, then the lock's own time, then a
 * record of theirs on it, then the rules.
 */
function odq_lock_judge(array $lock, string $kind, int $target, OdqFacts $facts, array $charts): ?array
{
    $mode = ($lock['mode'] ?? 'any') === 'all' ? 'all' : 'any';
    $named = $facts->get('open')["$kind:$target"][0] ?? null;
    if ($named === 'open') {
        return null;
    }
    if ($named === 'closed') {
        return ['left' => [[['type' => 'nobody'], 0, 1]], 'mode' => $mode, 'price' => null];
    }
    $now = $facts->get('now');
    if (($lock['from_at'] ?? null) !== null && $now < (int)$lock['from_at'] || ($lock['until_at'] ?? null) !== null && $now >= (int)$lock['until_at']) {
        return null;
    }
    if (!empty($lock['keep_played']) && isset(odq_played($facts, $charts)["$kind:$target"])) {
        return null;
    }
    // What the rules say is the same for all songs of one lock, and one lock is often on many.
    if (!isset($lock['same'])) {
        return odq_rules_judge($lock, $kind, $mode, $facts, $charts);
    }
    $same = 'lock ' . $lock['same'];
    if (!array_key_exists($same, $facts->have)) {
        $facts->have[$same] = odq_rules_judge($lock, $kind, $mode, $facts, $charts);
    }
    return $facts->have[$same];
}

/* That lock's rules alone, whoever it is settled for by name: null where they open it. */
function odq_rules_judge(array $lock, string $kind, string $mode, OdqFacts $facts, array $charts): ?array
{
    // A lock without a rule opens for nobody.
    $rules = is_array($lock['rules'] ?? null) && $lock['rules'] ? $lock['rules'] : [['type' => 'nobody']];
    $left = [];
    $held = 0;
    foreach ($rules as $rule) {
        [$have, $need, $holds] = odq_rule_have($rule, $facts, $charts);
        if ($holds) {
            $held++;
        } else {
            $left[] = [$rule, $have, $need];
        }
    }
    if ($mode === 'all' ? !$left : $held > 0) {
        return null;
    }
    // What a song can be opened for now: a price the player has, MAX POINT before Q POINT, with nothing else asked beside it.
    $price = null;
    if ($kind === 'song' && ($mode === 'any' || count($left) === 1)) {
        foreach (['max', 'q'] as $currency) {
            foreach ($left as [$rule, $have, $need]) {
                if ($price === null && $rule['type'] === $currency && $have >= $need && $need > 0) {
                    $price = [$currency, $need];
                }
            }
        }
    }
    // The nearest first, in their own order where two are as near: what can be paid now before all, and a price last while
    // other rules have to hold as well, since it is paid when they do.
    $near = static fn (array $one): float => match (true) {
        [$one[0]['type'] ?? '', $one[2]] === $price => 2.0,
        $mode === 'all' && in_array($one[0]['type'] ?? '', ['max', 'q'], true) => -1.0,
        default => $one[1] / max(1, $one[2]),
    };
    usort($left, static fn (array $a, array $b): int => $near($b) <=> $near($a));
    return ['left' => $left, 'mode' => $mode, 'price' => $price];
}

/* Whether a closed song (odq_lock_judge()'s answer) opens now for this price, which the player has: of two prices it has, either. */
function odq_lock_sells(array $judged, string $currency, int $price): bool
{
    foreach ($judged['price'] === null ? [] : $judged['left'] as [$rule, $have, $need]) {
        if ($rule['type'] === $currency && $need === $price && $have >= $need) {
            return true;
        }
    }
    return false;
}

/* A sentence of goals.json with its marks filled in, in both languages. */
function odq_goal_fill(array $words, array $marks): array
{
    $out = [];
    foreach ($words as $lang => $text) {
        $swap = [];
        foreach ($marks as $mark => $value) {
            // A mark can have words of its own in each language.
            $swap['{' . $mark . '}'] = (string)(is_array($value) ? ($value[$lang] ?? '') : $value);
        }
        $out[$lang] = strtr($text, $swap);
    }
    return $out;
}

/* The ending a number takes in Korean for "with": 으로 after a closing sound (3, 6, and what ends in 0), 로 after the others and after ㄹ. */
function odq_number_ro(int $n): string
{
    return in_array($n % 10, [0, 3, 6], true) ? '으로' : '로';
}

/* A name of the server's, in both languages: a song's title, a quest's or an achievement's name, or that it is gone. */
function odq_goal_name(string $of, int $id, array $names): array
{
    $gone = odq_goal_fill(odq_goal_book()['unnamed'][$of], ['n' => $id]);
    if ($of === 'song') {
        $title = trim((string)($names['songs'][$id] ?? ''));
        return $title === '' ? $gone : ['ko' => $title, 'en' => $title];
    }
    if ($of === 'quest') {
        return ($names['quests'][$id] ?? []) + $gone;
    }
    // An achievement's: the game's own in the language, the English one where that has none.
    $en = (string)($names['achievements']['en'][$id] ?? '');
    $ko = (string)($names['achievements']['ko'][$id] ?? '');
    return ['ko' => $ko !== '' ? $ko : ($en !== '' ? $en : $gone['ko']), 'en' => $en !== '' ? $en : $gone['en']];
}

/* Which sentences a result of a play is said with: a clear and a play have their own, any other is named in those of a record. */
function odq_record_kind(string $what): string
{
    return $what === 'clear' || $what === 'play' ? $what . '_' : 'record_';
}

/* The marks of a sentence about a play: how many, the result it names, the song's title, the chart it has to be. */
function odq_record_marks(array $asked, string $what, int $many, array $names): array
{
    $book = odq_goal_book();
    $value = $asked['value'] ?? '';
    $marks = ['n' => number_format($many), 'value' => $what === 'score' ? number_format((int)$value) : (string)$value];
    foreach (['what', 'if'] as $part) {
        if (isset($book['what'][$what][$part])) {
            $marks[$part] = odq_goal_fill($book['what'][$what][$part], $marks);
        }
    }
    if (isset($marks['what'])) {
        // At the beginning of an English line.
        $marks['What'] = ['ko' => $marks['what']['ko'], 'en' => ucfirst($marks['what']['en'])];
    }
    // The chart's LINE and difficulty: after a song's title, else before the number of songs in Korean and after it in English.
    $chart = trim(($book['lines'][(string)($asked['line'] ?? '')] ?? '') . ' ' . ($book['signatures'][(string)($asked['signature'] ?? '')] ?? ''));
    if (isset($asked['song'])) {
        return $marks + ['name' => odq_goal_name('song', (int)$asked['song'], $names), 'chart' => $chart === '' ? '' : " $chart"];
    }
    $of = $chart === '' ? ['ko' => '', 'en' => ''] : odq_goal_fill($book['chart'], ['chart' => $chart]);
    // Every chart has one star: asked for no more than that, nothing is said of it.
    $stars = (int)($asked['stars'] ?? 1) > 1 ? odq_goal_fill($book['stars'], ['n' => (int)$asked['stars']]) : ['ko' => '', 'en' => ''];
    return $marks + ['chart' => ['ko' => $of['ko'] . $stars['ko'], 'en' => $of['en'] . $stars['en']]];
}

/*
 * A rule in words, with how far a player is ($have, null for the rule alone, as the admin pages say it):
 *   short  a word or two for a jacket or a price's place
 *   line   its line among several
 *   say    its sentence when it is the only one
 *   ask    a price's question, while the player can pay it
 * each ['ko', 'en'].
 */
function odq_rule_words(array $rule, ?int $have, array $names, int $now): array
{
    $book = odq_goal_book();
    $type = (string)($rule['type'] ?? '');
    $value = $rule['value'] ?? 0;
    $marks = ['n' => number_format((int)$value), 'ro' => odq_number_ro((int)$value), 'have' => number_format((int)$have)];
    $short = null;
    if ($type === 'quest' && !isset($names['quests'][(int)$value])) {
        // Whoever did it before it was deleted has what it opens; for everybody else it is no way any more, and that is said.
        $type = 'quest_gone';
    } elseif ($have !== null && isset($rule['song']) && !isset($names['songs'][(int)$rule['song']])) {
        // The song a player is asked to play is gone from the server: nothing to say of it, the thing is closed.
        $type = 'nobody';
    }
    if ($type === 'quest' || $type === 'achievement') {
        $marks['name'] = odq_goal_name($type, (int)$value, $names);
    } elseif ($type === 'plays' && isset($rule['song'])) {
        $type = 'plays_song';
        $marks['name'] = odq_goal_name('song', (int)$rule['song'], $names);
    } elseif ($type === 'date') {
        $at = (int)$value;
        $marks += ['year' => date('Y', $at), 'month' => date('n', $at), 'day' => date('j', $at), 'time' => date('H:i', $at),
                   'monthname' => $book['months'][(int)date('n', $at) - 1]];
        // The year only when it is another one.
        $type = date('Y', $at) === date('Y', $now) ? 'date' : 'date_year';
    } elseif ($type === 'record') {
        $many = isset($rule['song']) ? 1 : max(1, (int)($rule['count'] ?? 1));
        $what = isset($book['what'][$rule['what'] ?? '']) ? $rule['what'] : 'clear';
        $marks = odq_record_marks($rule, $what, $many, $names) + $marks;
        $type = odq_record_kind($what) . (isset($rule['song']) ? 'here' : ($many > 1 ? 'many' : 'any'));
        $short = odq_goal_fill($book['what'][$what][$many > 1 ? 'many' : 'short'], $marks);
    }
    $words = $book['words'][$type] ?? $book['words']['nobody'];
    $out = ['short' => $short ?? odq_goal_fill($words['short'], $marks)];
    foreach (['line' => ['now', ''], 'say' => ['say_now', "\n"]] as $part => [$beside, $between]) {
        $out[$part] = odq_goal_fill($words[$part], $marks);
        // How far the player is, where the rule counts something.
        if ($have !== null && isset($words[$beside])) {
            foreach (odq_goal_fill($words[$beside], $marks) as $lang => $text) {
                $out[$part][$lang] .= $between . $text;
            }
        }
    }
    if (isset($words['ask'])) {
        $out['ask'] = odq_goal_fill($words['ask'], $marks);
    }
    return $out;
}

/* A judged lock in words (odq_lock_judge()'s answer): ['short' => the nearest rule's, 'long' => the popup's whole text], each ['ko', 'en']. */
function odq_lock_words(array $judged, array $names, int $now): array
{
    $left = $judged['left'];
    $words = array_map(static fn (array $one): array => odq_rule_words($one[0], $one[1], $names, $now), $left);
    $long = [];
    foreach (['ko', 'en'] as $lang) {
        // One rule as its sentence; several under a line that says whether one is enough.
        $lines = count($left) === 1 ? [$words[0]['say'][$lang]]
            : [odq_goal_book()['heads'][$judged['mode']][$lang], ...array_map(static fn (array $one): string => $one['line'][$lang], $words)];
        if ($judged['price'] !== null) {
            foreach ($left as $i => [$rule, , $need]) {
                if ([$rule['type'], $need] === $judged['price']) {
                    // The popup's OK buys it, so its text ends with the question; alone, the question says it all.
                    $lines = count($left) === 1 ? [$words[$i]['ask'][$lang]] : [...$lines, $words[$i]['ask'][$lang]];
                    break;
                }
            }
        }
        $long[$lang] = implode("\n", $lines);
    }
    // The nearest one's, past those that can never be so (a quest that is gone beside a level).
    $shorts = array_column($words, 'short');
    $ways = array_filter($shorts, static fn (array $short): bool => $short !== odq_goal_book()['words']['nobody']['short']);
    return ['short' => array_values($ways ?: $shorts)[0], 'long' => $long];
}

/* A lock as its owner reads it, for nobody in particular: its one rule's line, or all of them under the head. */
function odq_lock_sentence(array $lock, array $names, int $now): array
{
    $rules = is_array($lock['rules'] ?? null) && $lock['rules'] ? $lock['rules'] : [['type' => 'nobody']];
    $lines = array_map(static fn (array $rule): array => odq_rule_words($rule, null, $names, $now)['line'], $rules);
    $out = [];
    foreach (['ko', 'en'] as $lang) {
        $out[$lang] = count($lines) === 1 ? $lines[0][$lang]
            : implode("\n", [odq_goal_book()['heads'][($lock['mode'] ?? 'any') === 'all' ? 'all' : 'any'][$lang], ...array_column($lines, $lang)]);
    }
    return $out;
}

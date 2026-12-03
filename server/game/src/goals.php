<?php
/*
 * Quests, the game's own mail, and what is locked until a condition holds: first cut. Everything is off until the
 * server's goals.json (in the state folder, beside the database) says otherwise; without that file every function
 * here answers as a server without any of it.
 *
 * goals.json:
 *   locks   {"song:187": {"join": "any"|"all", "rules": [rule, ...]}, "chart:1157": .., "item:30002": ..}
 *   quests  {"period"|"repeat"|"level": {"each": "day"|"week"|"done", "list": [quest, ...]}}
 *   mails   [{"id", "to": null|[guid, ..], "line": words, "text": words, "gift": thing|null, "until": unix time|null}]
 * rule      {"type": "level"|"max"|"q"|"quest"|"record"|"plays"|"achievement"|"date"|"given", "value": .., and for a
 *           record "grade", "song", "signature", "line", "count"}
 * quest     {"id", "name": words, "text": words, "goals": [goal, ..], "gifts": [thing, ..]}
 * goal      {"count", "words": words, and any of "signature", "line", "song", "grade", "combo", "all_combo", "perfect"}
 * thing     {"type": "max"|"q"|"exp"|"item"|"song"|"chart", "value"}
 * words     {"ko", "en"}
 *
 * What a player has of it (a quest's counts, what is open to them beside its rule, the mails they opened) is one JSON
 * row of GameSetting named "goals:<guid>", written inside the transaction of the play, purchase or mail it comes from.
 */

require_once __DIR__ . '/player.php';

// The grades from the lowest, to compare two.
const OPENDMTQ_GRADES = ['F', 'E', 'D', 'C', 'B', 'A', 'S'];
// Where the numbers of a chart's words begin (the app's own edits: tools/opendmtq_tools/goal_edits.py): a price nobody has.
const OPENDMTQ_CHART_WORDS = 0x70000000;
// Where the numbers of the rewards' words begin: an item or a song as a quest's reward has none in the game.
const OPENDMTQ_REWARD_WORDS = 0x60000000;
// Between a text's Korean and its other words, in the replies the app's edits take apart.
const OPENDMTQ_WORDS_SPLIT = "\x1e";
// The quest numbers of the client's tables each place shows its quests under: the first, and how many in a row.
const OPENDMTQ_QUEST_IDS = ['period' => [129, 25], 'repeat' => [14, 30], 'level' => [46, 10]];

/* The server's goals.json, once a request: null without one. */
function odq_goals(): ?array
{
    static $goals = false;
    if ($goals === false) {
        $file = odq_state_dir() . '/goals.json';
        $goals = is_file($file) ? json_decode((string)file_get_contents($file), true) : null;
        $goals = is_array($goals) ? $goals : null;
    }
    return $goals;
}

/* Both languages of words as one text of a reply. */
function odq_both($words): string
{
    $ko = (string)($words['ko'] ?? $words['en'] ?? '');
    $en = (string)($words['en'] ?? $ko);
    // The same in both, or only one given: no need of two.
    return $ko === $en ? $ko : $ko . OPENDMTQ_WORDS_SPLIT . $en;
}

/* The player a batch is for: the calls without a player of their own (the settings, the charts' prices) answer for them. */
function odq_batch_player(?array $calls = null): int
{
    static $guid = 0;
    foreach ($calls ?? [] as $call) {
        $params = is_array($call) && is_array($call['params'] ?? null) ? array_values($call['params']) : [];
        $one = is_array($call) ? odq_call_player(odq_method_key($call['method'] ?? null), $params) : 0;
        if ($one > 0) {
            $guid = $one;
            break;
        }
    }
    return $guid;
}

/* What a player has of the goals: ['counts' => [quest key => [..]], 'done' => [quest key => time], 'open' => [target => how], 'mails' => [id => time]]. */
function odq_goals_state(int $guid, ?OdqDb $db = null): array
{
    $rows = odq_try_rows($db ?? odq_db(), 'SELECT value FROM GameSetting WHERE name = :n', [':n' => "goals:$guid"]) ?? [];
    $state = $rows ? json_decode((string)$rows[0]['value'], true) : null;
    return (is_array($state) ? $state : []) + ['counts' => [], 'done' => [], 'open' => [], 'mails' => []];
}

/* Keeps it, in the caller's transaction. */
function odq_goals_keep(OdqDb $db, int $guid, array $state): void
{
    $db->run('INSERT INTO GameSetting (name, value) VALUES (:n, :v) ON CONFLICT (name) DO UPDATE SET value = excluded.value',
        [':n' => "goals:$guid", ':v' => json_encode($state, JSON_UNESCAPED_UNICODE)]);
}

/* ------------------------------------------------------------------------------------------------------------- rules */

/*
 * How far a player is with a rule: [how much they have, how much it asks]. Open when the first reaches the second. $read
 * keeps what was read for the rules before it: their records and number of plays are read once, however many rules ask.
 */
function odq_rule_have(array $rule, int $guid, array $state, array &$read): array
{
    $value = $rule['value'] ?? 0;
    switch ($rule['type'] ?? '') {
        case 'level':
            $read['player'] ??= odq_player_state($guid);
            return [$read['player']['level'], (int)$value];
        case 'quest':
            // Done once in any of its rounds.
            foreach ($state['done'] as $key => $_) {
                if (strtok((string)$key, ':') === (string)$value) {
                    return [1, 1];
                }
            }
            return [0, 1];
        case 'record':
            // The player's best on each chart, against the rule's; a number of songs counts each song once.
            $songs = [];
            $kinds = odq_chart_kinds();
            $read['records'] ??= odq_try_rows(odq_db(), 'SELECT pattern_id, grade, isAllCombo, isPerfectPlay FROM Play WHERE user_id = :g', [':g' => $guid]) ?? [];
            foreach ($read['records'] as $row) {
                $pattern = (int)$row['pattern_id'];
                $song = odq_chart_song($pattern);
                if (array_search((string)$row['grade'], OPENDMTQ_GRADES, true) >= array_search($rule['grade'] ?? 'E', OPENDMTQ_GRADES, true)
                    && (!isset($rule['song']) || $song === (int)$rule['song'])
                    && (!isset($rule['line']) || (int)$kinds[$pattern][0] === (int)$rule['line'])
                    && (!isset($rule['signature']) || (int)$kinds[$pattern][1] === (int)$rule['signature'])
                    && (empty($rule['all_combo']) || $row['isAllCombo'] === 'Y')
                    && (empty($rule['perfect']) || $row['isPerfectPlay'] === 'Y')) {
                    $songs[$song] = true;
                }
            }
            return [count($songs), max(1, (int)($rule['count'] ?? 1))];
        case 'plays':
            $read['plays'] ??= (int)((odq_try_rows(odq_db(), 'SELECT COUNT(*) AS n FROM PlayLog WHERE user_id = :g', [':g' => $guid]) ?? [])[0]['n'] ?? 0);
            return [$read['plays'], (int)$value];
        case 'achievement':
            return [isset(odq_stored_achievements($guid)[(int)$value]) ? 1 : 0, 1];
        case 'date':
            return [time() >= (int)$value ? 1 : 0, 1];
    }
    // Paid for or given: what is open to the player by name (odq_locked()) has answered already.
    return [0, 1];
}

/* A price as a sentence takes it: "MAX POINT 500으로", "500 MAX POINT". The ending goes by how the number is read. */
function odq_price_words(string $currency, int $value): array
{
    $name = $currency === 'max' ? 'MAX POINT' : 'Q POINT';
    $n = number_format($value);
    return ['ko' => "$name $n" . (in_array($value % 10, [0, 3, 6], true) ? '으로' : '로'), 'en' => "$n $name"];
}

/* A rule in words: ['short' => words for a jacket or a price's place, 'long' => words of a line, 'one' => a popup's own sentence]. */
function odq_rule_words(array $rule, array $have): array
{
    $words = odq_rule_lines($rule, $have);
    $line = $words['long'];
    $n = number_format((int)($rule['value'] ?? 0));
    // A record or a number of plays has its sentence beside its line already.
    $words['one'] ??= match ($rule['type'] ?? '') {
        'level' => ['ko' => "레벨 {$n}부터 열립니다.\n지금 레벨은 $have[0]입니다.", 'en' => "Opens at level $n.\nYou are at level $have[0]."],
        'max', 'q' => ['ko' => odq_price_words($rule['type'], (int)($rule['value'] ?? 0))['ko'] . ' 열립니다.', 'en' => 'Opens for ' . odq_price_words($rule['type'], (int)($rule['value'] ?? 0))['en'] . '.'],
        'quest' => ['ko' => "{$line['ko']} 완료로 열립니다.", 'en' => "{$line['en']}\nopens it."],
        'date' => ['ko' => "{$line['ko']} 열립니다.", 'en' => 'Opens ' . lcfirst($line['en']) . '.'],
        'achievement' => ['ko' => "{$line['ko']}로 열립니다.", 'en' => "{$line['en']} opens it."],
        default => ['ko' => "{$line['ko']}으로 열립니다.", 'en' => "{$line['en']} opens it."],
    };
    return $words;
}

/* The same two, kind by kind. */
function odq_rule_lines(array $rule, array $have): array
{
    $n = number_format((int)($rule['value'] ?? 0));
    $small = fn (string $ko, string $en): array => ['ko' => "[sub]{$ko}[/sub]", 'en' => "[sub]{$en}[/sub]"];
    $line = [3 => '2 LINE', 4 => '3 LINE', 5 => '4 LINE'][(int)($rule['line'] ?? 0)] ?? '';
    $chart = trim($line . ' ' . ([1 => 'NORMAL', 2 => 'HARD', 3 => 'EXPERT'][(int)($rule['signature'] ?? 0)] ?? ''));
    switch ($rule['type'] ?? '') {
        case 'level':
            return ['short' => ['ko' => "LV.$n", 'en' => "LV.$n"], 'long' => ['ko' => "레벨 $n (지금 $have[0])", 'en' => "Level $n (now $have[0])"]];
        case 'max':
            return ['short' => $small("$n MAX", "$n MAX"), 'long' => ['ko' => "MAX POINT $n", 'en' => "$n MAX POINT"]];
        case 'q':
            return ['short' => ['ko' => "$n Q", 'en' => "$n Q"], 'long' => ['ko' => "Q POINT $n", 'en' => "$n Q POINT"]];
        case 'quest':
            $name = odq_quest_named((string)($rule['value'] ?? ''));
            return ['short' => $small('퀘스트', 'QUEST'), 'long' => ['ko' => "퀘스트 '{$name['ko']}'", 'en' => "The quest '{$name['en']}'"]];
        case 'record':
            $grade = (string)($rule['grade'] ?? 'E');
            $what = !empty($rule['perfect']) ? 'PERFECT PLAY' : (!empty($rule['all_combo']) ? 'ALL COMBO' : "$grade");
            $many = max(1, (int)($rule['count'] ?? 1));
            $song = isset($rule['song']) ? odq_song_named((int)$rule['song']) : '';
            // Where: the song and the chart, when the rule names them; what: the rank, or the play it has to be.
            $where = trim(($song !== '' ? "'$song' " : '') . $chart);
            $ko = $what === $grade ? "$grade 랭크" : $what;
            $en = $what === $grade ? "rank $grade" : $what;
            return ['short' => $many > 1 ? ['ko' => "$what x$many", 'en' => "$what x$many"] : $small($what === $grade ? "$grade 랭크" : $what, $what === $grade ? "RANK $grade" : $what),
                    'long' => ['ko' => ($where !== '' ? "{$where}에서 " : '') . $ko . ($many > 1 ? " {$many}곡 (지금 $have[0]곡)" : ''),
                               'en' => ucfirst($en) . ($many > 1 ? " on $many songs (now $have[0])" : '') . ($where !== '' ? " on $where" : '')],
                    'one' => ['ko' => ($where !== '' ? "{$where}에서\n" : '') . ($many > 1 ? "{$many}곡에서 {$ko}를 받으면 열립니다.\n지금은 $have[0]곡입니다." : "{$ko}를 받으면 열립니다."),
                              'en' => "Opens with $en" . ($where !== '' ? "\non $where" : '') . ($many > 1 ? " on $many songs.\nYou have $have[0]." : '.')]];
        case 'plays':
            return ['short' => $small("{$n}번", "$n PLAYS"), 'long' => ['ko' => "{$n}번 플레이 (지금 $have[0]번)", 'en' => "$n plays (now $have[0])"],
                    'one' => ['ko' => "{$n}번 플레이하면 열립니다.\n지금은 $have[0]번입니다.", 'en' => "Opens after $n plays.\nYou have $have[0]."]];
        case 'achievement':
            return ['short' => $small('도전 과제', 'GOAL'), 'long' => ['ko' => 'MY PAGE의 도전 과제', 'en' => 'An achievement of MY PAGE']];
        case 'date':
            $at = (int)($rule['value'] ?? 0);
            return ['short' => ['ko' => date('n.j', $at), 'en' => date('n.j', $at)], 'long' => ['ko' => date('n월 j일 H:i', $at) . '부터', 'en' => 'From ' . date('j F, H:i', $at)]];
    }
    return ['short' => $small('잠김', 'LOCKED'), 'long' => ['ko' => '우편이나 퀘스트의 보상', 'en' => 'A gift of a mail or a quest']];
}

/*
 * What is closed for a player: target ("song:187") => ['short' => words, 'long' => words, 'price' => null or what they can
 * open it for now: ['max'|'q', the amount]]. What is open to them by name (bought, given) and what its rules open is not in it.
 * Once a request and player, unless asked again after a change ($fresh).
 */
function odq_locked(int $guid, bool $fresh = false): array
{
    static $seen = [];
    if (isset($seen[$guid]) && !$fresh) {
        return $seen[$guid];
    }
    $out = $read = [];
    $state = null;
    foreach (odq_goals()['locks'] ?? [] as $target => $lock) {
        $state = $state ?? odq_goals_state($guid);
        if (isset($state['open'][$target])) {
            continue;
        }
        $rules = is_array($lock['rules'] ?? null) && $lock['rules'] ? $lock['rules'] : [['type' => 'given']];
        $all = ($lock['join'] ?? 'any') === 'all';
        $left = [];
        $open = 0;
        foreach ($rules as $rule) {
            $have = odq_rule_have($rule, $guid, $state, $read);
            if ($have[0] >= $have[1]) {
                $open++;
            } else {
                $left[] = [$rule, odq_rule_words($rule, $have), $have[1] > 0 ? $have[0] / $have[1] : 0];
            }
        }
        if ($all ? !$left : $open > 0) {
            continue;
        }
        // The nearest one is the jacket's; the popup has each on a line of its own.
        usort($left, fn (array $a, array $b): int => $b[2] <=> $a[2]);
        // What a song can be bought for now: a price among its rules that the player has, MAX POINT before Q, and nothing
        // else asked with it. Only a song: what a chart and an item cost is settled by the game's own screens.
        $has = $read['player'] ??= odq_player_state($guid);
        $price = null;
        foreach (['max' => 'mpoint', 'q' => 'qpoint'] as $type => $purse) {
            $value = (int)(array_column(array_column($left, 0), 'value', 'type')[$type] ?? 0);
            if ($price === null && $value > 0 && strncmp((string)$target, 'song:', 5) === 0 && !($all && count($left) > 1) && ($has['unlimited'] || $has[$purse] >= $value)) {
                $price = [$type, $value];
            }
        }
        // The popup: one rule as a sentence; several under a line that says whether one is enough; a question while its OK buys.
        $head = $all ? ['ko' => '다음이 모두 되면 열립니다.', 'en' => 'Opens once all of these are so.'] : ['ko' => '다음 중 하나로 열립니다.', 'en' => 'Opens with any one of these.'];
        $ask = $price === null ? null : odq_price_words($price[0], $price[1]);
        $long = [];
        foreach ($head as $lang => $line) {
            $lines = [count($left) === 1 ? $left[0][1]['one'][$lang] : $line . "\n" . implode("\n", array_map(fn (array $one): string => $one[1]['long'][$lang], $left))];
            if ($ask !== null) {
                // With the price as the one rule the question says it all.
                $lines = [...(count($left) === 1 ? [] : $lines), $lang === 'ko' ? $ask['ko'] . ' 열까요?' : 'Open it for ' . $ask['en'] . '?'];
            }
            $long[$lang] = implode("\n", $lines);
        }
        $out[(string)$target] = ['short' => $left[0][1]['short'], 'long' => $long, 'price' => $price];
    }
    return $seen[$guid] = $out;
}

/* The numbers of what is closed for a player of one kind: [187 => [...], ...]. */
function odq_locked_of(int $guid, string $kind): array
{
    $out = [];
    foreach (odq_locked($guid) as $target => $lock) {
        [$of, $id] = explode(':', $target, 2) + ['', '0'];
        if ($of === $kind) {
            $out[(int)$id] = $lock;
        }
    }
    return $out;
}

/* The song a chart is of, and a song's title, from the list the server serves. */
function odq_chart_song(int $pattern): int
{
    static $songs = null;
    if ($songs === null) {
        $songs = [];
        foreach (odq_songs() as $song) {
            foreach ($song['song_patterns'] ?? [] as $one) {
                $songs[(int)$one['pattern_id']] = (int)$song['song_id'];
            }
        }
    }
    return $songs[$pattern] ?? 0;
}

function odq_song_named(int $id): string
{
    foreach (odq_songs() as $song) {
        if ((int)$song['song_id'] === $id) {
            return trim((string)($song['full_name'] ?? ''));
        }
    }
    return '';
}

/* ------------------------------------------------------------------------------------------ the words beside the sign-in */

/*
 * The settings the app's edits read (game.getDefaultSetting), number => text. A number that is not sent keeps what the game
 * had, so everything the server can lock is sent each time, empty while it is open.
 */
function odq_goal_words(int $guid): array
{
    $goals = odq_goals();
    if ($goals === null || $guid <= 0 || odq_app() === 0) {
        return [];
    }
    $out = ['-1' => array_filter($goals['quests'] ?? [], fn ($place) => !empty($place['list'])) ? '1' : '',
            '-2' => ($goals['mails'] ?? []) ? '1' : '', '-3' => ''];
    // What quests give that is no currency, by name.
    foreach ($goals['quests'] ?? [] as $place) {
        foreach (array_merge(...array_column($place['list'] ?? [], 'gifts')) as $gift) {
            if (in_array($gift['type'] ?? '', ['item', 'song', 'chart'], true)) {
                $words = odq_reward_words($gift);
                $out += [(string)odq_reward_number($gift) => $words['ko'], (string)(odq_reward_number($gift) + 1) => $words['en']];
            }
        }
    }
    $locked = odq_locked($guid);
    foreach ($goals['locks'] ?? [] as $target => $_) {
        [$kind, $id] = explode(':', (string)$target, 2) + ['', '0'];
        $lock = $locked[$target] ?? null;
        $n = (int)$id * 10;
        if ($kind === 'chart') {
            // The price's box: what is needed at its right; its left stays empty.
            $n += OPENDMTQ_CHART_WORDS;
            $out += ["$n" => '', (string)($n + 1) => '', (string)($n + 2) => $lock['short']['ko'] ?? '', (string)($n + 3) => $lock['short']['en'] ?? '',
                     (string)($n + 4) => $lock['long']['ko'] ?? '', (string)($n + 5) => $lock['long']['en'] ?? ''];
            continue;
        }
        $out += ["$n" => $lock['short']['ko'] ?? '', (string)($n + 1) => $lock['short']['en'] ?? '',
                 (string)($n + 2) => $lock['long']['ko'] ?? '', (string)($n + 3) => $lock['long']['en'] ?? '',
                 // One button while it cannot be bought.
                 (string)($n + 4) => $lock !== null && $lock['price'] === null ? '1' : ''];
        if ($kind === 'song') {
            // Bought straight from its popup, for either currency: the MUSIC SHOP has the prices of the client's own table
            // and only Q, so it stays out of sight and lists none of these.
            $out[(string)($n + 5)] = $lock !== null && $lock['price'] !== null ? (string)(1000000 + (int)$id) : '';
            $out[(string)($n + 6)] = $lock !== null ? '1' : '';
        }
    }
    return $out;
}

/* ------------------------------------------------------------------------------------------------------------ quests */

/* A quest's name by its id. */
function odq_quest_named(string $id): array
{
    foreach (odq_goals()['quests'] ?? [] as $place) {
        foreach ($place['list'] ?? [] as $quest) {
            if ((string)$quest['id'] === $id) {
                return $quest['name'] + ['ko' => $id, 'en' => $id];
            }
        }
    }
    return ['ko' => $id, 'en' => $id];
}

/* The quest of each place now: place => [quest, its key in the player's state, its place in the line, the round's first day and last]. */
function odq_quests_now(array $state): array
{
    $out = [];
    foreach (OPENDMTQ_QUEST_IDS as $place => $_) {
        $line = odq_goals()['quests'][$place] ?? null;
        $list = array_values($line['list'] ?? []);
        if (!$list) {
            continue;
        }
        $each = $line['each'] ?? 'done';
        if ($each === 'done') {
            // The first of the line that is not done; the line is at its end after the last.
            foreach ($list as $at => $quest) {
                if (!isset($state['done'][$quest['id'] . ':0'])) {
                    $out[$place] = [$quest, $quest['id'] . ':0', $at, null, null];
                    break;
                }
            }
            continue;
        }
        // A day's or a week's, in turn, from the top again after the last.
        $first = $each === 'week' ? strtotime('monday this week') : strtotime('today');
        $round = intdiv((int)date('Z', $first) + $first, $each === 'week' ? 7 * 86400 : 86400);
        $at = $round % count($list);
        $out[$place] = [$list[$at], $list[$at]['id'] . ':' . date('Ymd', $first), $at, $first, $first + ($each === 'week' ? 6 * 86400 : 0)];
    }
    return $out;
}

/* A quest as the client reads it. */
function odq_quest_reply(string $place, array $now, array $state): array
{
    [$quest, $key, $at, $from, $to] = $now;
    [$first, $many] = OPENDMTQ_QUEST_IDS[$place];
    $id = $first + $at % $many;
    $done = isset($state['done'][$key]);
    $missions = [];
    foreach (array_slice($quest['goals'] ?? [], 0, 5) as $i => $goal) {
        $count = max(1, (int)($goal['count'] ?? 1));
        $have = $done ? $count : min($count, (int)($state['counts'][$key][$i] ?? 0));
        $missions[] = ['quest_mission_id' => $i + 1, 'quest_mission_complete_yn' => $have >= $count ? 'Y' : 'N', 'play_count' => $have, 'song_id' => 0,
                       'play_special' => null, 'condition_random_song_yn' => 'N', 'condition_song_id' => null, 'condition_signature' => null,
                       'condition_line' => null, 'condition_difficulty' => null, 'condition_type' => 'CLEAR', 'condition_value' => null,
                       'condition_count' => $count, 'condition_special' => null, 'description' => odq_both($goal['words'] ?? [])];
    }
    $rewards = [];
    foreach ($quest['gifts'] ?? [] as $i => $gift) {
        // A currency or experience by its amount; anything else says the server's words of its number (odq_goal_words()).
        $type = ['max' => 'MP', 'q' => 'CA', 'exp' => 'EX'][$gift['type'] ?? ''] ?? 'IT';
        $rewards[] = ['quest_reward_id' => $i + 1, 'quest_id' => $id, 'reward_type' => $type,
                      'reward_value' => $type === 'IT' ? odq_reward_number($gift) : (int)$gift['value']];
    }
    return ['quest_order' => $place === 'level' ? min(99, 10 * ($at + 1)) : $at + 1, 'quest_id' => $id, 'quest_type' => 'P',
            'quest_name' => odq_both($quest['name'] ?? []), 'description' => odq_both($quest['text'] ?? []),
            'start_date' => $from === null ? null : date('Ymd', $from) . '000000', 'end_date' => $to === null ? null : date('Ymd', $to) . '235959',
            'quest_complete_yn' => $done ? 'Y' : 'N', 'own_quest_missions' => $missions, 'quest_rewards' => $rewards];
}

/* The number of a reward's words: by its kind and its own number, so that every quest that gives it says the same. */
function odq_reward_number(array $gift): int
{
    return OPENDMTQ_REWARD_WORDS + 2 * ((int)$gift['value'] + (['item' => 0, 'song' => 1000000, 'chart' => 2000000][$gift['type'] ?? ''] ?? 0));
}

/* A reward's words for its place of some ten letters: a song's title when it is short enough, else that it is one. */
function odq_reward_words(array $gift): array
{
    $id = (int)$gift['value'];
    $type = (string)($gift['type'] ?? '');
    if ($type === 'item') {
        $names = odq_catalog()['names'] ?? [];
        return ['ko' => (string)($names['ko'][(string)$id] ?? '아이템'), 'en' => (string)($names['en'][(string)$id] ?? 'ITEM')];
    }
    $title = odq_song_named($type === 'chart' ? odq_chart_song($id) : $id);
    return mb_strlen($title) > 0 && mb_strlen($title) <= 12 ? ['ko' => $title, 'en' => $title] : ($type === 'chart' ? ['ko' => '채보', 'en' => 'CHART'] : ['ko' => '곡', 'en' => 'SONG']);
}

/* The three places of a quest list: place_quest => a quest or null, in the order a save's reply has them. */
function odq_quest_places(array $quests): array
{
    return ['period_quest' => $quests['period'] ?? null, 'level_quest' => $quests['level'] ?? null, 'repeat_quest' => $quests['repeat'] ?? null];
}

/* game.getOwnQuestList for a player. */
function odq_quest_list(int $guid): array
{
    $out = ['period_quest' => null, 'repeat_quest' => null, 'level_quest' => null];
    // An app of before shows the words of its own table in place of these: it gets none, and they wait for the new app.
    $state = odq_goals() === null || $guid <= 0 || odq_app() === 0 ? null : odq_goals_state($guid);
    foreach ($state === null ? [] : odq_quests_now($state) as $place => $now) {
        $out[$place . '_quest'] = odq_quest_reply($place, $now, $state);
    }
    return $out;
}

/*
 * A play kept: counted into the player's quests, and a quest it finishes pays, all in the play's own transaction on $db.
 * $play: pattern, song, line, signature, grade, combo, all_combo, perfect. Answers the save's own_quests.
 */
function odq_quests_play(OdqDb $db, int $guid, array $play): array
{
    $complete = $going = [];
    if (odq_goals() !== null && odq_app() > 0 && ($places = odq_quests_now($state = odq_goals_state($guid, $db)))) {
        foreach ($places as $place => $now) {
            [$quest, $key] = $now;
            if (isset($state['done'][$key])) {
                continue;
            }
            $moved = false;
            $left = 0;
            foreach (array_slice($quest['goals'] ?? [], 0, 5) as $i => $goal) {
                $count = max(1, (int)($goal['count'] ?? 1));
                $have = (int)($state['counts'][$key][$i] ?? 0);
                if ($have < $count && odq_goal_met($goal, $play)) {
                    $state['counts'][$key][$i] = ++$have;
                    $moved = true;
                }
                $left += $have < $count ? 1 : 0;
            }
            if (!$moved) {
                continue;
            }
            if ($left === 0) {
                $state['done'][$key] = time();
                foreach ($quest['gifts'] ?? [] as $gift) {
                    odq_goal_give($db, $guid, $gift, 'quest', $state);
                }
                $complete[$place] = odq_quest_reply($place, $now, $state);
            } else {
                $going[$place] = odq_quest_reply($place, $now, $state);
            }
        }
        if ($complete || $going) {
            odq_goals_keep($db, $guid, $state);
        }
    }
    return ['complete' => odq_quest_places($complete), 'going' => odq_quest_places($going)];
}

/* Whether a play counts for a goal: every part the goal names. A clear is a play graded above F. */
function odq_goal_met(array $goal, array $play): bool
{
    return array_search($play['grade'], OPENDMTQ_GRADES, true) >= array_search($goal['grade'] ?? 'E', OPENDMTQ_GRADES, true)
        && (!isset($goal['song']) || (int)$goal['song'] === $play['song'])
        && (!isset($goal['line']) || (int)$goal['line'] === $play['line'])
        && (!isset($goal['signature']) || (int)$goal['signature'] === $play['signature'])
        && $play['combo'] >= (int)($goal['combo'] ?? 0)
        && (empty($goal['all_combo']) || $play['all_combo'])
        && (empty($goal['perfect']) || $play['perfect']);
}

/* Gives one thing, in the caller's transaction: currency and experience to the player's state, an item to their items, a song or a chart open to them. */
function odq_goal_give(OdqDb $db, int $guid, array $gift, string $how, array &$state): void
{
    $type = (string)($gift['type'] ?? '');
    $value = (int)($gift['value'] ?? 0);
    if ($type === 'item') {
        odq_item_owned($db, $guid, $value, 'given');
        $state['open']["item:$value"] = $how;
    } elseif ($type === 'song' || $type === 'chart') {
        $state['open']["$type:$value"] = $how;
    } elseif ($value > 0) {
        odq_state_add($db, $guid, $type === 'max' ? $value : 0, $type === 'q' ? $value : 0, $type === 'exp' ? $value : 0);
    }
}

/* ------------------------------------------------------------------------------------------------------------- mails */

/* The mails waiting for a player, as goals.json has them: theirs, not opened, not over. */
function odq_mails_for(int $guid, array $state): array
{
    return array_values(array_filter(odq_goals()['mails'] ?? [], fn (array $mail): bool => !isset($state['mails'][$mail['id']])
        && (!is_array($mail['to'] ?? null) || in_array($guid, $mail['to'], true)) && (($mail['until'] ?? null) === null || (int)$mail['until'] > time())));
}

/* memo.getMemoList for a player. */
function odq_mail_list(int $guid): array
{
    // An app of before would show a mail without its text: they wait too.
    if (odq_goals() === null || $guid <= 0 || odq_app() === 0) {
        return [];
    }
    $out = [];
    foreach (odq_mails_for($guid, odq_goals_state($guid)) as $mail) {
        $gift = $mail['gift'] ?? null;
        // The row's picture: a song's jacket, an item, or the nearest of the client's own packs of a currency.
        $value = (int)($gift['value'] ?? 0);
        $product = match ($gift['type'] ?? '') {
            'song' => 1000000 + $value, 'item' => $value, 'max' => $value >= 30000 ? 59005 : ($value >= 10000 ? 59004 : ($value >= 5000 ? 59007 : 59006)),
            'q' => 61001, default => 0,
        };
        $out[] = ['memo_id' => (int)$mail['id'], 'sender_guid' => 1, 'sender_display_name' => odq_both($mail['line'] ?? []), 'content' => odq_both($mail['text'] ?? []),
                  'memo_type' => 'G', 'btn_type' => 'C', 'product_id' => $product, 'admin_yn' => 'Y',
                  'remain_sec' => ($mail['until'] ?? null) === null ? 365 * 86400 : max(0, (int)$mail['until'] - time()), 'reg_date' => date('Ymd')];
    }
    return $out;
}

/* shop.receiveItem [guid, memoId]: a mail opened: its gift given once, and the mail gone from the list. */
function odq_shop_receive(array $p)
{
    $guid = odq_intval($p[0] ?? null);
    $id = odq_intval($p[1] ?? null);
    try {
        $given = odq_db()->write("player:$guid", function (OdqDb $db) use ($guid, $id): bool {
            $state = odq_goals_state($guid, $db);
            foreach (odq_goals() === null ? [] : odq_mails_for($guid, $state) as $mail) {
                if ((int)$mail['id'] === $id) {
                    $state['mails'][$id] = time();
                    if (is_array($mail['gift'] ?? null)) {
                        odq_goal_give($db, $guid, $mail['gift'], 'mail', $state);
                    }
                    odq_goals_keep($db, $guid, $state);
                    return true;
                }
            }
            return false;
        });
    } catch (Throwable $e) {
        error_log('opendmtq: receiveItem: ' . $e->getMessage());
        odq_count_error($e);
        $given = false;
    }
    odq_locked($guid, true);
    // The game says the mail's words whatever comes; one that is gone already leaves the list at its next question.
    return $given ? ['is_success' => true, 'new_achievements' => [], 'own_quests' => null]
        : odq_error('SVC.05008', 'OpenDMTQ: this mail is not there for this player');
}

/* ----------------------------------------------------------------------------------------------------- a song bought */

/*
 * A locked song bought from its popup (shop.buyProductByQPoint), for the price the popup asked: all or nothing. Null when the
 * product is no locked song, false when it is one that cannot be bought (now).
 */
function odq_buy_song(int $guid, int $product): ?bool
{
    $song = $product - 1000000;
    $lock = odq_locked_of($guid, 'song')[$song] ?? null;
    if ($lock === null) {
        return null;
    }
    if ($lock['price'] === null) {
        return false;
    }
    [$currency, $price] = $lock['price'];
    $bought = odq_db()->write("player:$guid", function (OdqDb $db) use ($guid, $product, $song, $price, $currency): bool {
        $has = odq_player_state($guid, $db);
        $state = odq_goals_state($guid, $db);
        $paid = $has['unlimited'] ? 0 : $price;
        // Tapped twice, or spent elsewhere in between: nothing is taken.
        if (isset($state['open']["song:$song"]) || $paid > $has[$currency === 'max' ? 'mpoint' : 'qpoint']) {
            return false;
        }
        odq_state_add($db, $guid, $currency === 'max' ? -$paid : 0, $currency === 'q' ? -$paid : 0, 0);
        $state['open']["song:$song"] = 'paid';
        $db->run('INSERT INTO PlayerPurchase (guid, product_id, item_id, currency, price, paid, at) VALUES (:g, :p, :i, :c, :price, :paid, :now)',
            [':g' => $guid, ':p' => $product, ':i' => $song, ':c' => $currency, ':price' => $price, ':paid' => $paid, ':now' => time()]);
        odq_goals_keep($db, $guid, $state);
        return true;
    });
    odq_locked($guid, true);
    return $bought;
}

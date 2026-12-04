<?php
/*
 * The quests of the game's QUEST screen: the owner's lines of them (Quest), which one each of the three places has for a player
 * now, how far they are (PlayerQuest, a row a quest and round), and what a saved play counts for, with the gift of a finished one
 * in the play's own transaction. The rules are quest_rules.php's.
 *
 * The client takes a doubtful reply badly: a quest of six goals, an error or an empty list in place of the three places ends the
 * game at the sign-in, for every player who has it. So what could be one never gets here (odq_quest_sound()), and the three places
 * are always there, null where there is none.
 */

require_once __DIR__ . '/goals.php';

/* Every quest the owner has, id => quest (quest_rules.php's shape with 'place', 'set' and 'on'), each place's in its order. Read once a request. */
function odq_quests(): array
{
    return OdqOnce::get('quests', static function (): array {
        $quests = [];
        $rows = !odq_owner_set('quests') ? [] : odq_try_rows(odq_db(), 'SELECT id, place, pos, set_key, is_on, words, goals, gifts, who, since_guid, players, level, from_at, until_at
                                        FROM Quest ORDER BY place, pos, id') ?? [];
        foreach ($rows as $row) {
            $quests[(int)$row['id']] = [
                'id' => (int)$row['id'], 'place' => (string)$row['place'], 'pos' => (int)$row['pos'], 'set' => (string)$row['set_key'], 'on' => (int)$row['is_on'] === 1,
                'words' => odq_json_row($row['words']), 'goals' => odq_json_row($row['goals']), 'gifts' => odq_json_row($row['gifts']),
                'who' => (string)$row['who'], 'since_guid' => (int)$row['since_guid'], 'players' => array_map('intval', odq_json_row($row['players'])),
                'level' => $row['level'] === null ? null : (int)$row['level'], 'from_at' => $row['from_at'] === null ? null : (int)$row['from_at'],
                'until_at' => $row['until_at'] === null ? null : (int)$row['until_at'],
            ];
        }
        return $quests;
    });
}

/*
 * The quests that are on and can be done with what is closed for good (odq_closed_for_good()), their ids. Among many locks and quests that takes
 * longer than all else of a save, and it is the same at every request until the owner changes one of them: worked out once and kept by what it is
 * made of, these rules among it.
 */
function odq_quests_open(): array
{
    $quests = odq_quests();
    $on = array_filter($quests, static fn (array $quest): bool => $quest['on']);
    ['charts' => $charts, 'fits' => $fits, 'mark' => $mark] = odq_song_index();
    $sound = static fn (array $shut): array => array_keys(array_filter($on, static fn (array $quest): bool => odq_quest_sound($quest, $charts, $fits, $shut)));
    if (!$on || !odq_locks()) {
        return $sound([]);
    }
    $now = time();
    // A lock that is not on yet or no longer closes nothing: the time matters by which ones those are.
    $locks = array_filter(odq_locks(), static fn (array $lock): bool => odq_is_time($lock, $now));
    $given = odq_mails_give();
    $level = odq_game_settings()['start_level'];
    $rules = __DIR__ . '/quest_rules.php';
    return odq_made_for('quests', hash('xxh128', serialize([filemtime($rules), filesize($rules), $mark, $locks, $quests, $given, $level])),
        static fn (): array => $sound(odq_shut(odq_closed_for_good($locks, $quests, $charts, $fits, $given, $now, $level), $charts)));
}

/*
 * The lines of the three places, place => ['line' => quests that are on and can be done, 'round' => odq_round() or null, 'turn' =>
 * the id of the round's quest or null]; a place without a quest is not in it. Worked out once a request. The turn of a round is
 * kept (GameSetting's quest_turn_<place>) as the round is first met, so that it stays whatever is added to the line meanwhile.
 */
function odq_quest_lines(): array
{
    return OdqOnce::get('quest lines', static function (): array {
        $of = [];
        foreach (odq_quests_open() as $id) {
            $quest = odq_quests()[$id];
            $of[$quest['place']][] = $quest;
        }
        $lines = [];
        $now = time();
        foreach ($of === [] ? [] : odq_goal_book()['places'] as $place => $about) {
            if (!isset($of[$place])) {
                continue;
            }
            $kept = odq_game_settings()['quests'][$place] ?? [];
            // The place's own rule where the owner set one, else the one it comes with.
            $round = odq_round(($kept['rule'] ?? []) + $about, $now);
            $turn = null;
            if ($round !== null) {
                // The turns are of those for everybody: one for new players or by name comes beside them.
                $all = array_values(array_filter($of[$place], static fn (array $quest): bool => $quest['who'] === 'all' && odq_is_time($quest, $now)));
                $last = $kept['turn'] ?? null;
                $turn = odq_turn($last, $all, $round['number']);
                if ($turn !== null && ($last === null || $last['number'] !== $round['number'] || $last['quest'] !== $turn)) {
                    // Whoever asks first keeps it; two at once keep the same.
                    $this_one = ['number' => $round['number'], 'quest' => $turn, 'pos' => odq_quests()[$turn]['pos']];
                    odq_try_run(odq_db(), 'INSERT INTO GameSetting (name, value) VALUES (:n, :v) ON CONFLICT (name) DO UPDATE SET value = excluded.value',
                        [':n' => "quest_turn_$place", ':v' => json_encode($this_one)]);
                }
            }
            $lines[$place] = ['line' => $of[$place], 'round' => $round, 'turn' => $turn];
        }
        return $lines;
    });
}

/*
 * What each place has for a player now, place => ['quest', 'round' => its round's number (0: once for good), 'at' => its place in
 * the line, 'counts', 'done']; a place with nothing for them is not in it. Through $db inside the player's transaction. $level: theirs,
 * when the caller has it.
 */
function odq_quests_now(int $guid, ?OdqDb $db = null, ?int $level = null): array
{
    $lines = $guid > 0 ? odq_quest_lines() : [];
    if (!$lines) {
        return [];
    }
    $db ??= odq_db();
    // The player's rows of now: those for good, and those since the oldest round that is on.
    $since = min([PHP_INT_MAX, ...array_map(static fn (array $line): int => $line['round']['id'] ?? PHP_INT_MAX, array_values($lines))]);
    $rows = [];
    foreach (odq_try_rows($db, 'SELECT quest_id, round, counts, done_at FROM PlayerQuest WHERE guid = :g AND (round = 0 OR round >= :s)', [':g' => $guid, ':s' => $since]) ?? [] as $row) {
        $rows[(int)$row['quest_id'] . ':' . (int)$row['round']] = ['counts' => odq_json_row($row['counts']), 'done' => $row['done_at'] !== null];
    }
    $done = array_filter(array_map(static fn (array $row): bool => $row['done'], $rows));
    $level ??= odq_player_state($guid, $db)['level'];
    $out = [];
    foreach ($lines as $place => $line) {
        $now = odq_quest_now($line['line'], $line['round'], $line['turn'], $guid, $level, $done, time());
        if ($now !== null) {
            [$quest, $round, $at] = $now;
            $row = $rows[$quest['id'] . ':' . $round] ?? ['counts' => [], 'done' => false];
            // The goals' counts in the goals' order as it is now.
            $out[$place] = ['quest' => $quest, 'round' => $round, 'at' => $at, 'counts' => odq_quest_counts($quest['goals'], $row['counts']), 'done' => $row['done']];
        }
    }
    return $out;
}

/* One of those as the client reads it. */
function odq_quest_reply(string $place, array $now): array
{
    $quest = $now['quest'];
    $about = odq_goal_book()['places'][$place];
    // The number of a quest of the client's own tables, which it looks up: its place's first, and so many after it.
    $id = $about['first'] + $now['at'] % $about['many'];
    $names = odq_goal_names();
    $missions = [];
    foreach ($quest['goals'] as $i => $goal) {
        $count = max(1, (int)($goal['count'] ?? 1));
        $have = $now['done'] ? $count : min($count, odq_goal_count($now['counts'][$i] ?? 0));
        $missions[] = ['quest_mission_id' => $i + 1, 'quest_mission_complete_yn' => $have >= $count ? 'Y' : 'N', 'play_count' => $have, 'song_id' => 0,
                       'play_special' => null, 'condition_random_song_yn' => 'N', 'condition_song_id' => null, 'condition_signature' => null,
                       'condition_line' => null, 'condition_difficulty' => null, 'condition_type' => 'CLEAR', 'condition_value' => null,
                       'condition_count' => $count, 'condition_special' => null, 'description' => odq_both(odq_goal_line($goal, $names))];
    }
    $rewards = [];
    foreach ($quest['gifts'] as $i => $gift) {
        // A currency or experience by its amount; anything else says the server's words of its number (odq_goal_words()).
        $type = ['max' => 'MP', 'q' => 'CA', 'exp' => 'EX'][$gift['type'] ?? ''] ?? 'IT';
        $rewards[] = ['quest_reward_id' => $i + 1, 'quest_id' => $id, 'reward_type' => $type,
                      'reward_value' => $type === 'IT' ? odq_reward_number($gift) : (int)$gift['value']];
    }
    $words = odq_quest_words($quest, $names);
    // A round's days, the first and the last that is whole: a week from Monday 05:00 ends on a Sunday.
    $round = $now['round'] > 0 ? odq_quest_lines()[$place]['round'] ?? null : null;
    $shown = odq_quest_detail(count($quest['goals']), $round !== null, $words['text']);
    // Noon of the day before the next round's: its own day whatever the clocks did. The quest's own days where they are fewer.
    $last = $round === null ? 0 : min($round['until'] - 3600 * (int)date('G', $round['until']) - 43200, ($quest['until_at'] ?? PHP_INT_MAX) - 1);
    $first = $round === null ? 0 : max($round['from'], $quest['from_at'] ?? 0);
    return ['quest_order' => $place === 'level' ? max(1, min(99, (int)($quest['level'] ?? 1))) : $now['at'] + 1, 'quest_id' => $id, 'quest_type' => 'P',
            'quest_name' => odq_both($words['name']),
            'description' => $shown['text'] ? odq_both($words['text']) : '',
            'start_date' => $shown['dates'] ? date('Ymd', $first) . '000000' : null,
            'end_date' => $shown['dates'] ? date('Ymd', $last) . '235959' : null,
            'quest_complete_yn' => $now['done'] ? 'Y' : 'N', 'own_quest_missions' => $missions, 'quest_rewards' => $rewards];
}

/* The number of a reward's words: by its kind and its own number, so that every quest that gives it says the same. */
function odq_reward_number(array $gift): int
{
    return OPENDMTQ_REWARD_WORDS + 2 * ((int)$gift['value'] + (['item' => 0, 'song' => 1000000, 'chart' => 2000000][$gift['type'] ?? ''] ?? 0));
}

/* A reward's words for its place of some twelve letters: an item's name, a song's title when it is short enough, else what it is. */
function odq_reward_words(array $gift): array
{
    $type = (string)($gift['type'] ?? '');
    $id = (int)$gift['value'];
    if ($type === 'item') {
        return odq_target_name('item', $id);
    }
    $index = odq_song_index();
    $title = (string)($index['titles'][$type === 'chart' ? ($index['charts'][$id][0] ?? 0) : $id] ?? '');
    return $title !== '' && mb_strlen($title) <= 12 ? ['ko' => $title, 'en' => $title] : odq_goal_book()['rewards'][$type === 'chart' ? 'chart' : 'song'];
}

/* Replies by place as the client has them, in the order a save's answer has the three: null for a place without one. */
function odq_quest_places(array $replies): array
{
    $out = [];
    foreach (['weekly', 'level', 'game'] as $place) {
        $out[odq_goal_book()['places'][$place]['reply']] = $replies[$place] ?? null;
    }
    return $out;
}

/*
 * How many messages the result screen has about a save's quests: one for each thing a finished one gives and one for the next one in its
 * place, which the game finds in the list it asks for again; one for a quest that went on.
 */
function odq_quest_bands(array $quests): int
{
    $given = array_map(static fn (array $quest): int => count($quest['quest_rewards']) + 1, array_filter($quests['complete']));
    return array_sum($given) + count(array_filter($quests['going']));
}

/* game.getOwnQuestList for a player: always the three places. */
function odq_quest_list(int $guid): array
{
    $replies = [];
    // An app of before shows the words of its own table in place of these: it gets none, and they wait for the new app.
    // Nor does a number nobody has.
    foreach (odq_app() === 0 || !odq_quest_lines() || odq_account_known($guid) === false ? [] : odq_quests_now($guid) as $place => $now) {
        $replies[$place] = odq_quest_reply($place, $now);
    }
    return odq_quest_places($replies);
}

/*
 * A play kept: counted into the player's quests, and what one it finishes gives, all in the play's own transaction on $db.
 * $level: the player's before this play; $play: as conditions.php has a play, with the longest combo at its end. Answers the save's
 * own_quests: those it finished, and those it moved on.
 */
function odq_quests_play(OdqDb $db, int $guid, int $level, array $play): array
{
    $complete = $going = [];
    $chart = odq_song_index()['charts'][$play[0]] ?? null;
    foreach ($chart === null || odq_app() === 0 ? [] : odq_quests_now($guid, $db, $level) as $place => $now) {
        if ($now['done']) {
            continue;
        }
        [$counts, $moved, $reached] = odq_quest_counted($now['quest']['goals'], $now['counts'], $play, $chart);
        // Nothing of it, unless its owner made it easier and the player has all it asks by now: then any play finishes it.
        if (!$moved && !$reached) {
            continue;
        }
        // Deleted since this request read the quests: nothing of it is kept or given.
        if ($db->value('SELECT COUNT(*) FROM Quest WHERE id = :q', [':q' => $now['quest']['id']]) == 0) {
            continue;
        }
        $db->run('INSERT INTO PlayerQuest (guid, quest_id, round, counts, done_at, changed_at) VALUES (:g, :q, :r, :c, :d, :now)
                  ON CONFLICT (guid, quest_id, round) DO UPDATE SET counts = excluded.counts, done_at = excluded.done_at, changed_at = excluded.changed_at',
            [':g' => $guid, ':q' => $now['quest']['id'], ':r' => $now['round'], ':c' => json_encode(odq_quest_kept($now['quest']['goals'], $counts)), ':d' => $reached ? time() : null, ':now' => time()]);
        foreach ($reached ? $now['quest']['gifts'] : [] as $gift) {
            odq_give($db, $guid, $gift, 'quest');
        }
        $reply = odq_quest_reply($place, ['counts' => $counts, 'done' => $reached] + $now);
        if ($reached) {
            $complete[$place] = $reply;
        } else {
            $going[$place] = $reply;
        }
    }
    return ['complete' => odq_quest_places($complete), 'going' => odq_quest_places($going)];
}

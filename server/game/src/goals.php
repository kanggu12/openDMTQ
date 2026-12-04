<?php
/*
 * What the locks (locks.php), the quests (quests.php) and the mails (mails.php) share: the server's names, what is known of
 * one player, a gift given, a notice left for their game, and the words the app's own edits read beside the settings
 * (tools/opendmtq_tools/goal_edits.py). The rules themselves and every sentence are conditions.php's and quest_rules.php's.
 *
 * A server whose owner made no lock, quest or mail answers as one without any of it: one question a request tells that there is
 * none (odq_owner_set()), and nothing else is asked.
 */

require_once __DIR__ . '/config.php';
require_once __DIR__ . '/db.php';
require_once __DIR__ . '/content.php';
require_once __DIR__ . '/quest_rules.php';
require_once __DIR__ . '/player.php';
require_once __DIR__ . '/achievement.php';

// Where the numbers of a chart's words begin, as the app's edits know them: a price nobody has.
const OPENDMTQ_CHART_WORDS = 0x70000000;
// Where the numbers of the rewards' words begin: an item or a song as a quest's reward has none in the game.
const OPENDMTQ_REWARD_WORDS = 0x60000000;
// Between a text's Korean and its other words, in the replies the app's edits take apart.
const OPENDMTQ_WORDS_SPLIT = "\x1e";
// A locked song is sold as a product of its own: this and the song's number.
const OPENDMTQ_SONG_PRODUCT = 1000000;

/*
 * Whether the server has any of what its owner can set: 'locks', 'quests', 'prices' (of charts), 'mails' (there now, for whomever), and 'settled',
 * something that is open or closed to a player by name. One question a request: a server that uses none of it asks no more, whatever the game asks for.
 * A database that cannot be read has none.
 */
function odq_owner_set(string $what): bool
{
    $set = OdqOnce::get('owner set', static fn (): array => (odq_try_rows(odq_db(), 'SELECT EXISTS (SELECT 1 FROM PlayLock) AS locks, EXISTS (SELECT 1 FROM Quest) AS quests,
        EXISTS (SELECT 1 FROM ChartPrice) AS prices, EXISTS (SELECT 1 FROM PlayerOpen) AS settled,
        EXISTS (SELECT 1 FROM Mail WHERE withdrawn_at IS NULL AND show_at <= :now AND (until_at IS NULL OR until_at > :now)) AS mails', [':now' => time()]) ?? [])[0] ?? []);
    return !empty($set[$what]);
}

/* Both languages of words as one text of a reply: the app's edits show the player's. */
function odq_both(array $words): string
{
    $ko = (string)($words['ko'] ?? $words['en'] ?? '');
    $en = (string)($words['en'] ?? $ko);
    // The same in both: no need of two.
    return $ko === $en ? $ko : $ko . OPENDMTQ_WORDS_SPLIT . $en;
}

/* The player a batch is for ($calls, as it comes in): the calls without a player of their own (the settings, the charts' prices) answer for them. */
function odq_batch_player(?array $calls = null): int
{
    static $guid = 0;
    static $batch = [];
    if ($calls !== null) {
        // A batch that names nobody is nobody's, whoever the one before it was for. Looked for when a call asks: most batches have none that does.
        $guid = 0;
        $batch = $calls;
        return 0;
    }
    [$calls, $batch] = [$batch, []];
    foreach ($calls as $call) {
        $params = is_array($call) && is_array($call['params'] ?? null) ? array_values($call['params']) : [];
        $one = is_array($call) ? odq_call_player(odq_method_key($call['method'] ?? null), $params) : 0;
        if ($one > 0) {
            $guid = $one;
            break;
        }
    }
    return $guid;
}

/* A JSON column as an array; anything else in it is an empty one. */
function odq_json_row(?string $text): array
{
    $value = $text === null || $text === '' ? [] : json_decode($text, true);
    return is_array($value) ? $value : [];
}

/*
 * The server's names for the sentences (conditions.php's $names): the charts and songs from the song list's index, the
 * achievements from the client's own tables (catalog.json), and the quests', asked for alone when a lock has one for a
 * condition ($quests).
 */
function odq_goal_names(bool $quests = false): array
{
    return OdqOnce::get($quests ? 'names with quests' : 'names', static function () use ($quests): array {
        $index = odq_song_index();
        $names = ['charts' => $index['charts'], 'songs' => $index['titles'], 'quests' => [], 'achievements' => odq_catalog()['achievements'] ?? []];
        if ($quests) {
            // Those that are off as well: one done while it was on still opens what it opens.
            $names['quests'] = array_map(static fn (array $quest): array => odq_quest_words($quest, $names)['name'], odq_quests());
        }
        return $names;
    });
}

/*
 * What is known of a player, for the rules (conditions.php's OdqFacts): each part read when a rule first asks for it, and a
 * player's bests once for all of them. Through $db inside its transaction, which then reads what it has written. $known: parts that
 * are known already.
 */
function odq_facts(int $guid, ?OdqDb $db = null, array $known = []): OdqFacts
{
    $db ??= odq_db();
    $read = static function (string $part, OdqFacts $facts) use ($guid, $db): mixed {
        switch ($part) {
            case 'player':
                return odq_player_state($guid, $db->inTransaction() ? $db : null);
            case 'bests':
                return odq_bests_of(odq_try_rows($db, 'SELECT pattern_id, grade, score, judgement, isAllCombo, isPerfectPlay, plays, clears, counted FROM Play WHERE user_id = :g',
                    [':g' => $guid]) ?? []);
            case 'records':
            case 'plays':
            case 'clears':
                return $facts->get('bests')[$part];
            case 'achievements':
                // By the plays that count: the stored ones they earned, and those they give now.
                $stored = odq_try_rows($db, 'SELECT achievement_id FROM AchievementDate WHERE user_id = :g AND counted = 1', [':g' => $guid]) ?? [];
                return array_fill_keys(array_map('intval', array_column($stored, 'achievement_id')), true)
                    + odq_achievements_counted($facts->get('records'), $facts->get('clears'), $facts->get('player'));
            case 'quests':
                $done = odq_try_rows($db, 'SELECT DISTINCT quest_id FROM PlayerQuest WHERE guid = :g AND done_at IS NOT NULL', [':g' => $guid]) ?? [];
                return array_fill_keys(array_map('intval', array_column($done, 'quest_id')), true);
            case 'open':
                $open = [];
                // An item that is theirs (bought, given) stays theirs when it is locked later.
                foreach (odq_try_rows($db, 'SELECT item_id, how FROM PlayerItem WHERE guid = :g AND owned = 1', [':g' => $guid]) ?? [] as $row) {
                    $open['item:' . (int)$row['item_id']] = ['open', (string)$row['how']];
                }
                // What is settled by name comes over it, an admin's hand before a payment and a gift; "told" settles nothing (its rules
                // opened it, and they still do).
                foreach (odq_try_rows($db, "SELECT kind, target, how, hand FROM PlayerOpen WHERE guid = :g AND (state = 'open' OR hand <> '')", [':g' => $guid]) ?? [] as $row) {
                    $open[$row['kind'] . ':' . (int)$row['target']] = $row['hand'] !== '' ? [(string)$row['hand'], 'hand'] : ['open', (string)$row['how']];
                }
                return $open;
        }
        return [];
    };
    return new OdqFacts(['now' => time()] + $known, $read);
}

/* A player's best rows as the rules read them: their 'records', and how often each chart was played ('plays') and cleared ('clears'), all by the chart. */
function odq_bests_of(array $rows): array
{
    $records = $plays = $clears = [];
    foreach ($rows as $row) {
        $chart = (int)$row['pattern_id'];
        $plays[$chart] = (int)$row['plays'];
        $clears[$chart] = (int)$row['clears'];
        if ($row['counted'] === null) {
            $records[$chart] = [$chart, (string)$row['grade'], (int)$row['score'], (int)$row['judgement'], $row['isAllCombo'] === 'Y', $row['isPerfectPlay'] === 'Y'];
        } elseif ($counted = odq_json_row($row['counted'])) {
            // Their best is of a play no START began (game.php's odq_best_counted()): the best of the others.
            $records[$chart] = [$chart, ...$counted];
        }
    }
    return ['records' => $records, 'plays' => $plays, 'clears' => $clears];
}

/* The same outside a transaction, once a request: what one rule asked for is there for the next one. */
function odq_facts_now(int $guid): OdqFacts
{
    return OdqOnce::get("facts:$guid", static fn (): OdqFacts => odq_facts($guid));
}

/*
 * Gives one thing in the caller's transaction: currency and experience to the player's state, an item to their items, and a
 * song, a chart or an item open to them from then on, whatever its lock asks. $how: quest or mail.
 */
function odq_give(OdqDb $db, int $guid, array $gift, string $how): void
{
    $type = (string)($gift['type'] ?? '');
    $value = (int)($gift['value'] ?? 0);
    if ($value <= 0) {
        return;
    }
    if (in_array($type, ['song', 'chart', 'item'], true)) {
        if ($type === 'item') {
            odq_item_owned($db, $guid, $value, 'given');
        }
        odq_open_for($db, $guid, $type, $value, $how);
    } elseif (in_array($type, ['max', 'q', 'exp'], true)) {
        odq_state_add($db, $guid, $type === 'max' ? $value : 0, $type === 'q' ? $value : 0, $type === 'exp' ? $value : 0);
    }
}

/*
 * Leaves a notice for a player's game (the live view's, server/game/live/state.php), unless another one waits: what it says
 * is in the game's own lists as well, so it takes no other's place. Never in the way of a reply.
 */
function odq_notice(int $guid, string $notice): void
{
    $db = odq_db();
    // The row's update by its condition first, then the row made where there was none: the form every database takes alike.
    if (odq_try_run($db, "UPDATE LiveSwitch SET toast = :t, toast_id = toast_id + 1 WHERE guid = :g AND (toast IS NULL OR toast = '')", [':t' => $notice, ':g' => $guid])
        && $db->changes() === 0) {
        odq_try_run($db, 'INSERT OR IGNORE INTO LiveSwitch (guid, live, toast, toast_id) VALUES (:g, 0, :t, 1)', [':t' => $notice, ':g' => $guid]);
    }
}

/*
 * The settings the app's edits read (game.getDefaultSetting), number => text. A number that is not sent keeps what the game
 * had, so everything the server can lock is sent each time, empty while it is open. None for an app without those edits.
 */
function odq_goal_words(int $guid): array
{
    if ($guid <= 0 || odq_app() === 0) {
        return [];
    }
    $locks = odq_locks_for($guid);
    $quests = array_filter(odq_quests(), static fn (array $quest): bool => $quest['on']);
    $mails = odq_mails_any();
    if (!$locks && !$quests && !$mails) {
        return [];
    }
    // The buttons QUEST, MESSAGE and MUSIC SHOP: the shop stays hidden, as a locked song is bought from its own popup.
    $out = ['-1' => $quests ? '1' : '', '-2' => $mails ? '1' : '', '-3' => ''];
    // What quests give that is no currency, by name.
    foreach ($quests as $quest) {
        foreach ($quest['gifts'] as $gift) {
            if (in_array($gift['type'] ?? '', ['item', 'song', 'chart'], true)) {
                $words = odq_reward_words($gift);
                $out += [(string)odq_reward_number($gift) => $words['ko'], (string)(odq_reward_number($gift) + 1) => $words['en']];
            }
        }
    }
    $closed = odq_closed($guid);
    $names = $locks ? odq_lock_names() : [];
    $now = time();
    // One lock is often on many songs: what is the same of them is put into words once. One the owner closed by hand says its own.
    $made = [];
    foreach ($locks as $target => $lock) {
        $judged = $closed[$target] ?? null;
        $words = $judged === null ? null : $made[count($judged['left']) === 1 && $judged['left'][0][0]['type'] === 'nobody' ? 'nobody' : $lock['same']] ??= odq_lock_words($judged, $names, $now);
        $n = 10 * $lock['target'];
        if ($lock['kind'] === 'chart') {
            // The price's box: what is needed at its right, its left empty; then START's popup.
            $n += OPENDMTQ_CHART_WORDS;
            $out += ["$n" => '', (string)($n + 1) => '', (string)($n + 2) => $words['short']['ko'] ?? '', (string)($n + 3) => $words['short']['en'] ?? '',
                     (string)($n + 4) => $words['long']['ko'] ?? '', (string)($n + 5) => $words['long']['en'] ?? ''];
            continue;
        }
        $out += ["$n" => $words['short']['ko'] ?? '', (string)($n + 1) => $words['short']['en'] ?? '',
                 (string)($n + 2) => $words['long']['ko'] ?? '', (string)($n + 3) => $words['long']['en'] ?? '',
                 // One button while it cannot be bought.
                 (string)($n + 4) => $judged !== null && $judged['price'] === null ? '1' : ''];
        if ($lock['kind'] === 'song') {
            // Bought from its popup, for what the popup asks: its OK sends this text back as it is (locks.php's odq_buy_song()). And left
            // out of the MUSIC SHOP's list.
            $out[(string)($n + 5)] = $judged !== null && $judged['price'] !== null ? (OPENDMTQ_SONG_PRODUCT + $lock['target']) . ':' . implode(':', $judged['price']) : '';
            $out[(string)($n + 6)] = $judged !== null ? '1' : '';
        }
    }
    return $out;
}

require_once __DIR__ . '/locks.php';
require_once __DIR__ . '/quests.php';
require_once __DIR__ . '/mails.php';

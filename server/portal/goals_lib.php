<?php
/* What the owner's locks, quests and mails look like to a player of the site: the song list, a song's page, MY PAGE and the
   number of unopened mails in the menu. What is closed, what is asked and what is given is the game server's to say
   (server/game/src/locks.php, quests.php, mails.php), and so are the sentences about it, so that the site and the game say the
   same; here they are put together for the pages and for MY PAGE's JSON. All of it is empty on a server that uses none of it,
   and while the database cannot be read. Loaded by the pages after lib.php; never a page of its own (server/apache/site.conf). */

require_once __DIR__ . '/../game/src/goals.php';

// How many mails the mailbox lists at once, and how many finished quests are named.
const MAILS_PER_PAGE = 12;
const QUESTS_PAST = 12;
// The marks of these pages, the admin pages' own (goals_macros.html): angular strokes in the text's colour.
const GOAL_MARKS = [
    'lock' => '<path d="M5 11h14v10H5z"/><path d="M8 11V7l2.500-3h3L16 7v4"/><path d="M12 14.500v3"/>',
    'mail' => '<path d="M3 5h15l3 3v11H3z"/><path d="M3.500 7.500 12 13.500l8.500-5.500"/>',
    'gift' => '<path d="M4 8h16v4H4zM5 12h14v9H5zM12 8v13"/><path d="M12 8 9 3.500 6.500 5 8 8M12 8l3-4.500L17.500 5 16 8"/>',
    'item' => '<path d="M12 3l8 4.500v9L12 21l-8-4.500v-9z"/><path d="M4 7.500l8 4.500 8-4.500M12 12v9"/>',
    'max' => '<path d="M8 3h8l5 5v8l-5 5H8l-5-5V8z"/><path d="M8 15V9.500l4 4 4-4V15"/>',
    'q' => '<path d="M8 3h8l5 5v8l-5 5H8l-5-5V8z"/><path d="M10 8h4l2 2v4l-2 2h-4l-2-2v-4zM13.500 13.500l3 3"/>',
    'exp' => '<path d="M13 3 5 13.500h6L10 21l8.500-11H12.500z"/>',
    'back' => '<path d="M15 5l-7 7 7 7"/>',
];
// What a gift that is no currency is on the violet box of a quest, where its name is too long for it.
const GIFT_KINDS = ['song' => 'gift.song', 'chart' => 'gift.chart', 'item' => 'gift.item'];

/* One of those marks, drawn. */
function goal_mark(string $name): string
{
    return '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">' . GOAL_MARKS[$name] . '</svg>';
}

/* Words the game server has in both languages, in the page's; the game's own line breaks are for its narrow window. */
function own_words(array $words): string
{
    return trim(str_replace("\n", ' ', (string)($words[lang()] ?? $words['en'] ?? '')));
}

/* A moment as these pages say it: 12월 7일 05:00, 7 December, 05:00; its year only when it is another one. */
function day_words(int $at): string
{
    // A month is its name in English, its number in Korean.
    return tp(date('Y', $at) === date('Y') ? 'day' : 'day.year', ['year' => date('Y', $at), 'month' => lang() === 'en' ? odq_goal_book()['months'][(int)date('n', $at) - 1] : date('n', $at),
        'day' => date('j', $at), 'time' => date('H:i', $at)]);
}

/* How long something is still there: whole days from two on, whole hours under that, then minutes. */
function left_words(int $seconds): string
{
    return $seconds >= 2 * 86400 ? tp('left.d', ['n' => intdiv($seconds, 86400)])
        : ($seconds >= 3600 ? tp('left.h', ['n' => intdiv($seconds, 3600)]) : tp('left.min', ['n' => max(1, intdiv($seconds, 60))]));
}

// ------------------------------------------------------------------------------------------------------- what is closed

/* The names the locks' sentences need. An achievement has what it asks beside the game's name for it, as MY PAGE lists them by that alone. */
function lock_names(): array
{
    static $names = null;
    if ($names === null) {
        $names = odq_lock_names();
        $asked = [];
        foreach (odq_locks() as $lock) {
            foreach ($lock['rules'] as $rule) {
                if (($rule['type'] ?? '') === 'achievement') {
                    $asked[(int)($rule['value'] ?? 0)] = true;
                }
            }
        }
        if ($asked) {
            require_once __DIR__ . '/me_lib.php';
        }
        foreach (array_keys($asked) as $id) {
            $name = (string)($names['achievements'][lang()][$id] ?? $names['achievements']['en'][$id] ?? '');
            $asks = me_achievement_words($id);
            // One the server never sees earned has no words of its own here: the game's name alone, or its number.
            if ($asks !== tp('me.ach_other', ['n' => $id])) {
                // In the page's language, the only one read here; without the word the Korean sentences say after the name.
                $asks = preg_replace('/ 달성$/u', '', $asks);
                $names['achievements'][lang()][$id] = $name === '' ? $asks : "$name ($asks)";
            }
        }
    }
    return $names;
}

/*
 * A lock as the pages show it: ['word' => the word or two on a jacket, 'small' => whether the game writes it small, 'head' => what
 * stands over several conditions or the one's sentence, 'rules' => [['line', 'have', 'need', 'met', 'pay'], ...], 'until' => when it
 * opens to everybody by itself or null]. $judged: odq_lock_judge()'s answer for the player, or null for nobody in particular,
 * who is told what is asked and not how far anyone is. have and need are null where there is nothing to count.
 */
function lock_view(array $lock, ?array $judged): array
{
    $names = lock_names();
    $now = time();
    // What is left for a player, the nearest first; then what already holds, where all of them have to.
    $rules = $judged === null ? array_map(static fn (array $rule): array => [$rule, null, null, false], $lock['rules'] ?: [['type' => 'nobody']])
        : array_map(static fn (array $one): array => [$one[0], $one[1], $one[2], false], $judged['left']);
    $left = $judged === null ? [] : array_column($judged['left'], 0);
    foreach ($judged !== null && $judged['mode'] === 'all' ? $lock['rules'] : [] as $rule) {
        if (!in_array($rule, $left, true)) {
            $rules[] = [$rule, null, null, true];
        }
    }
    // What asks for a song or a quest that is gone can be met by nobody: out, unless nothing else is asked.
    $there = array_values(array_filter($rules, static fn (array $one): bool => !(isset($one[0]['song']) && !isset($names['songs'][(int)$one[0]['song']]))
        && !(($one[0]['type'] ?? '') === 'quest' && !isset($names['quests'][(int)$one[0]['value']]))));
    $all = $judged === null ? $lock['mode'] === 'all' : $judged['mode'] === 'all';
    $rules = $there === [] || $all && count($there) < count($rules) ? [[['type' => 'nobody'], null, null, false]] : $there;
    $out = [];
    foreach ($rules as [$rule, $have, $need, $met]) {
        $type = (string)($rule['type'] ?? '');
        $counts = $have !== null && (in_array($type, ['level', 'max', 'q', 'plays'], true) || $type === 'record' && $need > 1);
        $pay = $judged !== null && $judged['price'] !== null && [$type, $need] === $judged['price'];
        $words = odq_rule_words($rule, null, $names, $now);
        $out[] = ['line' => own_words($words['line']), 'say' => own_words($words['say']), 'short' => $words['short'], 'have' => $counts ? $have : null, 'need' => $counts ? $need : null, 'met' => $met, 'pay' => $pay];
    }
    $short = (string)($out[0]['short'][lang()] ?? '');
    $view = ['word' => str_replace(['[sub]', '[/sub]'], '', $short), 'small' => str_contains($short, '[sub]'),
             'head' => count($out) === 1 ? $out[0]['say'] : own_words(odq_goal_book()['heads'][$all ? 'all' : 'any']),
             'rules' => array_map(static fn (array $one): array => array_diff_key($one, ['say' => 1, 'short' => 1]), $out), 'until' => $lock['until_at']];
    return $view;
}

/* Where each item a player equips goes, item => the words for it: a character, an add-on, notes or a skin, by the client's own tables. */
function item_slots(): array
{
    static $slots = null;
    if ($slots === null) {
        $slots = [];
        foreach (odq_catalog()['gear'] ?? [] as $kind => $list) {
            foreach ($list as $one) {
                $slots[(int)($one[0] ?? 0)] = ['C' => 'me.slot_character', 'F' => 'me.slot_addon', 'N' => 'me.slot_note', 'K' => 'me.slot_skin'][$kind] ?? '';
            }
        }
    }
    return $slots;
}

/* Whether the server still has what a lock is on: a lock stays when its song, chart or item goes, and is of nothing anybody sees then. */
function still_here(string $kind, int $id): bool
{
    $index = odq_song_index();
    return match ($kind) {
        'song' => isset($index['titles'][$id]),
        'chart' => isset($index['charts'][$id]),
        // Without the client's tables nothing is known of any item.
        default => !item_slots() || isset(item_slots()[$id]),
    };
}

/*
 * Everything closed to the signed-in player now, "song:187" => its lock as lock_view() has it. For an account that is no player, and
 * so has nothing done: every lock that is in force.
 */
function site_closed(?OdqDb $db, ?int $guid): array
{
    if ($db === null) {
        return [];
    }
    $out = [];
    if ($guid !== null) {
        // With what was closed for them by hand, which need not have a lock.
        foreach (odq_closed($guid) as $target => $judged) {
            $lock = odq_locks_for($guid)[$target];
            if (still_here($lock['kind'], $lock['target'])) {
                $out[$target] = lock_view($lock, $judged);
            }
        }
        return $out;
    }
    foreach (odq_locks() as $target => $lock) {
        if (odq_is_time($lock, time()) && still_here($lock['kind'], $lock['target'])) {
            $out[$target] = lock_view($lock, null);
        }
    }
    return $out;
}

/* How far a player is with a lock, from 0 to 1: its nearest condition's share, null where none of it is counted. */
function lock_share(array $view): ?float
{
    $one = $view['rules'][0] ?? [];
    return $one && $one['need'] ? min(1.0, $one['have'] / $one['need']) : null;
}

/* A lock in one sentence, for a tooltip and a screen reader: what opens it and how far the player is. */
function lock_line(array $view): string
{
    $parts = [$view['head']];
    foreach ($view['rules'] as $one) {
        $far = $one['pay'] ? tp('lock.now') : ($one['met'] ? tp('lock.met') : ($one['need'] ? number_format($one['have']) . ' / ' . number_format($one['need']) : ''));
        // A single condition is said by its sentence already.
        $parts[] = count($view['rules']) === 1 ? ($far !== '' ? "($far)" : '') : $one['line'] . ($far !== '' ? " ($far)" : '') . ',';
    }
    $line = rtrim(implode(' ', array_filter($parts)), ',');
    return $view['until'] !== null ? "$line " . tp('lock.until', ['when' => day_words($view['until'])]) : $line;
}

/* How many of a number, drawn: a thin bar and its figures (the admin pages' .share). */
function share_bar(int $have, int $need): string
{
    return '<span class="share"><span class="share-bar" aria-hidden="true"><i style="width:' . round(100 * min(1, $have / max(1, $need)), 1) . '%"></i></span><b>'
        . number_format($have) . ' <small>/ ' . number_format($need) . '</small></b></span>';
}

/* What opens something, in full: its sentence, and each condition with how far the player is. $what: the words before it, HTML. */
function lock_how(array $view, string $what = ''): string
{
    $one = count($view['rules']) === 1;
    $out = '<div class="how">' . goal_mark('lock') . '<div><p>' . $what . h($view['head']) . ($view['until'] !== null ? ' <span>' . t('lock.until', ['when' => day_words($view['until'])]) . '</span>' : '') . '</p>';
    $rules = '';
    foreach ($view['rules'] as $rule) {
        $far = $rule['pay'] ? '<span class="how-now">' . t('lock.now') . '</span>' : ($rule['met'] ? '<span class="how-met">' . t('lock.met') . '</span>' : ($rule['need'] ? share_bar($rule['have'], $rule['need']) : ''));
        // One condition is its sentence: only how far it is comes under it.
        $rules .= $one ? ($far !== '' ? "<li>$far</li>" : '') : '<li' . ($rule['met'] ? ' class="met"' : '') . '><span>' . h($rule['line']) . "</span>$far</li>";
    }
    return $out . ($rules !== '' ? '<ul>' . $rules . '</ul>' : '') . '</div></div>';
}

/* The items that have a lock, for the player: ['closed' => [...], 'open' => [...]], each with its number, its name, its slot's words and its lock or how it was opened. */
function item_views(?OdqDb $db, int $guid): array
{
    $out = ['closed' => [], 'open' => []];
    $locks = $db === null ? [] : array_filter(odq_locks_for($guid), static fn (array $lock): bool => $lock['kind'] === 'item' && odq_is_time($lock, time()) && still_here('item', $lock['target']));
    if (!$locks) {
        return $out;
    }
    $slots = item_slots();
    $closed = site_closed($db, $guid);
    $open = odq_facts($guid)->get('open');
    $told = [];
    foreach (rows($db, "SELECT target, at, how FROM PlayerOpen WHERE guid = :g AND kind = 'item'", [':g' => $guid]) as $row) {
        $told[(int)$row['target']] = (int)$row['at'];
    }
    foreach ($locks as $target => $lock) {
        $id = $lock['target'];
        $one = ['id' => $id, 'name' => odq_target_name('item', $id)[lang()], 'slot' => ($slots[$id] ?? '') !== '' ? tp($slots[$id]) : ''];
        if (isset($closed[$target])) {
            $out['closed'][] = $one + ['lock' => $closed[$target]];
        } else {
            // Settled by name (paid, a gift, the owner), else its condition is met.
            $how = $open[$target][1] ?? 'rule';
            $out['open'][] = $one + ['how' => isset(STRINGS['en']["lock.how_$how"]) ? $how : 'rule', 'at' => $told[$id] ?? null];
        }
    }
    // The nearest first; what was opened last first.
    usort($out['closed'], static fn (array $a, array $b): int => [lock_share($b['lock']) ?? 0, $a['name']] <=> [lock_share($a['lock']) ?? 0, $b['name']]);
    usort($out['open'], static fn (array $a, array $b): int => [$b['at'] ?? 0, $a['name']] <=> [$a['at'] ?? 0, $b['name']]);
    return $out;
}

// ------------------------------------------------------------------------------------------------------- gifts

/* A gift as the pages show it, null for a song or a chart that was removed from the server: ['type', 'value', 'words' => "5,000 MAX POINT" or its name, 'short' => the violet box's, 'song' => the song it is or is of]. */
function gift_view(array $gift): ?array
{
    $type = (string)($gift['type'] ?? '');
    $value = (int)($gift['value'] ?? 0);
    if ($value <= 0 || !in_array($type, ['max', 'q', 'exp', 'song', 'chart', 'item'], true)) {
        return null;
    }
    if (!isset(GIFT_KINDS[$type])) {
        return ['type' => $type, 'value' => $value, 'words' => number_format($value) . ' ' . ['max' => 'MAX POINT', 'q' => 'Q POINT', 'exp' => 'EXP'][$type],
                'short' => number_format($value) . ' ' . strtoupper($type), 'song' => null];
    }
    $song = $type === 'item' ? null : songs_by_id()[$type === 'song' ? $value : (charts()[$value][0] ?? 0)] ?? null;
    if ($type !== 'item' && $song === null) {
        return null;
    }
    $name = odq_target_name($type, $value)[lang()];
    return ['type' => $type, 'value' => $value, 'words' => $name, 'short' => mb_strlen($name) > 12 ? tp(GIFT_KINDS[$type]) : $name, 'song' => $song];
}

/* A gift's picture: the song's jacket, else its mark. */
function gift_pic(array $gift): string
{
    return $gift['song'] ? '<img src="' . h(jacket($gift['song'])) . '" alt="" loading="lazy" decoding="async"' . JACKET_ONERROR . '>'
        : goal_mark(isset(GOAL_MARKS[$gift['type']]) ? $gift['type'] : 'gift');
}

// ------------------------------------------------------------------------------------------------------- quests

/* Whether the server has quests to do: MY PAGE has their tab then. */
function site_quests(?OdqDb $db): bool
{
    return $db !== null && odq_quest_lines() !== [];
}

/*
 * A player's quests as the game's QUEST screen has them, one for each place the server uses: [['place', 'id', 'name', 'text', 'level',
 * 'goals' => [['line', 'have', 'need']], 'gifts', 'done', 'until' => when its time is over, 'next' => when the place's next one comes (a
 * done one's), 'from_level' => the level it begins at, for one that waits for the player]].
 */
function quest_views(int $guid): array
{
    $out = [];
    $now = odq_quests_now($guid);
    $names = odq_goal_names();
    foreach (odq_quest_lines() as $place => $line) {
        $one = $now[$place] ?? null;
        $from = null;
        if ($one === null) {
            // A line done one after the other waits for the level its next one begins at.
            $done = array_fill_keys(array_map('intval', array_column(rows(odq_db(), 'SELECT quest_id FROM PlayerQuest WHERE guid = :g AND round = 0 AND done_at IS NOT NULL', [':g' => $guid]), 'quest_id')), true);
            foreach ($line['round'] === null ? $line['line'] : [] as $quest) {
                if ($quest['who'] === 'all' && odq_is_time($quest, time()) && !isset($done[$quest['id']])) {
                    $one = ['quest' => $quest, 'round' => 0, 'counts' => [], 'done' => false];
                    $from = (int)$quest['level'];
                    break;
                }
            }
            if ($one === null) {
                continue;
            }
        }
        $quest = $one['quest'];
        $words = odq_quest_words($quest, $names);
        $goals = [];
        foreach ($quest['goals'] as $i => $goal) {
            $need = max(1, (int)($goal['count'] ?? 1));
            $goals[] = ['line' => own_words(odq_goal_line($goal, $names)), 'have' => $one['done'] ? $need : min($need, odq_goal_count($one['counts'][$i] ?? 0)), 'need' => $need];
        }
        // The round's end and the quest's own, whichever comes first.
        $ends = array_filter([$one['round'] > 0 ? $line['round']['until'] : null, $quest['until_at']]);
        $out[] = ['place' => $place, 'id' => $quest['id'], 'name' => own_words($words['name']), 'text' => trim((string)$words['text'][lang()]), 'level' => $quest['level'], 'goals' => $goals,
                  'gifts' => array_values(array_filter(array_map('gift_view', $quest['gifts']))), 'done' => $one['done'],
                  'until' => $ends && !$one['done'] ? min($ends) : null, 'next' => $one['done'] && $one['round'] > 0 ? $line['round']['until'] : null, 'from_level' => $from];
    }
    return $out;
}

/* The quests a player has finished, the newest first: ['total', 'items' => [['id', 'name', 'gifts', 'at']]]. One the owner deleted since has no name to show and is left out. */
function quests_past(OdqDb $db, int $guid): array
{
    $quests = odq_quests();
    $names = odq_goal_names();
    $items = [];
    $total = 0;
    foreach (rows($db, 'SELECT quest_id, done_at FROM PlayerQuest WHERE guid = :g AND done_at IS NOT NULL ORDER BY done_at DESC, quest_id DESC', [':g' => $guid]) as $row) {
        $quest = $quests[(int)$row['quest_id']] ?? null;
        if ($quest === null) {
            continue;
        }
        if (++$total <= QUESTS_PAST) {
            $items[] = ['id' => $quest['id'], 'name' => own_words(odq_quest_words($quest, $names)['name']), 'gifts' => array_values(array_filter(array_map('gift_view', $quest['gifts']))), 'at' => (int)$row['done_at']];
        }
    }
    return ['total' => $total, 'items' => $items];
}

/* Whether every phone and PC a player signed in from has an app of before, which plays without quests (odq_quests_play()). */
function app_before(OdqDb $db, int $guid): bool
{
    $apps = array_column(rows($db, 'SELECT d.app FROM PlayerDevice d JOIN Member m ON m.puid = d.puid WHERE m.guid = :guid', [':guid' => (string)$guid]), 'app');
    return $apps !== [] && max(array_map('intval', $apps)) === 0;
}

// ------------------------------------------------------------------------------------------------------- mails

// How long a mail that was not opened in its time is still in the mailbox, in seconds.
const MAILS_MISSED = 90 * 86400;

/* How many mails wait for a player: the menu's number. One small read on a server without mails. */
function mails_unopened(?OdqDb $db, ?int $guid): int
{
    return $db === null || $guid === null || !odq_mails_any() ? 0 : count(odq_mails_waiting($guid));
}

/* Whether MY PAGE has the mailbox: the server has a mail now, or the player opened or missed one before. */
function site_mails(?OdqDb $db, int $guid): bool
{
    return $db !== null && (odq_mails_any() || rows($db, 'SELECT mail_id FROM PlayerMail WHERE guid = :g LIMIT 1', [':g' => $guid]) !== [] || mails_missed($db, $guid) !== []);
}

/* The mails that were there for a player and whose days ended before they opened them, without their words: id, show_at, until_at. One that
 * was taken back was theirs no more, and one that ended before they came never was. */
function mails_missed(OdqDb $db, int $guid): array
{
    $rows = rows($db, 'SELECT id, who, since_guid, players, show_at, until_at FROM Mail
        WHERE withdrawn_at IS NULL AND until_at <= :now AND until_at > :old
        AND NOT EXISTS (SELECT 1 FROM PlayerMail WHERE PlayerMail.mail_id = Mail.id AND PlayerMail.guid = :g)', [':now' => time(), ':old' => time() - MAILS_MISSED, ':g' => $guid]);
    if (!$rows) {
        return [];
    }
    // A player on two phones has a row for each: they came with the first. None says when for whoever was there before it was noted.
    $came = array_map(static fn (array $row): int => (int)$row['joined_at'], rows($db, 'SELECT joined_at FROM Member WHERE guid = :guid', [':guid' => (string)$guid]));
    return array_values(array_filter($rows, static fn (array $row): bool => $came && min($came) < (int)$row['until_at']
        && odq_for_player(['players' => array_map('intval', odq_json_row($row['players']))] + $row, $guid)));
}

/* The pictures of these mails, those that have one: [mail => ['src' => where it is, 'width', 'height' => in pixels]]. Another picture is at
 * another address, also under a number that was another mail's before a backup was restored. */
function mail_pictures(OdqDb $db, array $ids): array
{
    $out = [];
    foreach ($ids ? rows($db, 'SELECT mail_id, width, height, digest FROM MailPicture WHERE mail_id IN (' . implode(',', array_map('intval', $ids)) . ')') : [] as $row) {
        $out[(int)$row['mail_id']] = ['src' => "/opendmtq/mail-picture.php?id=$row[mail_id]&v=$row[digest]", 'width' => (int)$row['width'], 'height' => (int)$row['height']];
    }
    return $out;
}

/* A mail as the pages show it: its row of Mail and its picture (mail_pictures()), with when it was opened and where (null: it waits, or with
 * missed its days ended before). */
function mail_view(array $row, ?array $picture, ?int $opened, ?string $how): array
{
    $mail = odq_mail_row($row);
    $words = static fn (string $part): string => trim((string)odq_mail_words($mail, $part)[lang()]);
    return ['id' => $mail['id'], 'line' => $words('line'), 'text' => $words('text'), 'gift' => $mail['gift'] ? gift_view($mail['gift']) : null, 'picture' => $picture, 'at' => $mail['show_at'],
            'until' => $opened === null ? $mail['until_at'] : null, 'missed' => $opened === null && $mail['until_at'] !== null && $mail['until_at'] <= time(), 'opened' => $opened, 'how' => $how];
}

/*
 * A page of a player's mailbox, every mail of theirs, opened, waiting or missed, the newest first: ['items', 'page', 'pages', 'total', 'unopened'].
 * Their numbers are read first and the words of this page's alone after them: an old player's mailbox is long.
 */
function mails_page(OdqDb $db, int $guid, int $page): array
{
    $all = [];
    foreach (odq_mails_waiting($guid) as $row) {
        $all[(int)$row['id']] = [(int)$row['show_at'], null, null];
    }
    $unopened = count($all);
    foreach (mails_missed($db, $guid) as $row) {
        $all[(int)$row['id']] = [(int)$row['show_at'], null, null];
    }
    foreach (rows($db, 'SELECT p.mail_id, p.opened_at, p.how, m.show_at FROM PlayerMail p JOIN Mail m ON m.id = p.mail_id WHERE p.guid = :g', [':g' => $guid]) as $row) {
        $all[(int)$row['mail_id']] = [(int)$row['show_at'], (int)$row['opened_at'], (string)$row['how']];
    }
    uksort($all, static fn (int $a, int $b): int => [$all[$b][0], $b] <=> [$all[$a][0], $a]);
    $pages = max(1, intdiv(count($all) + MAILS_PER_PAGE - 1, MAILS_PER_PAGE));
    $page = min($page, $pages);
    $here = array_slice($all, ($page - 1) * MAILS_PER_PAGE, MAILS_PER_PAGE, true);
    $rows = [];
    foreach ($here ? rows($db, 'SELECT id, words, gift, who, since_guid, players, show_at, until_at FROM Mail WHERE id IN (' . implode(',', array_keys($here)) . ')') : [] as $row) {
        $rows[(int)$row['id']] = $row;
    }
    $items = [];
    $pictures = mail_pictures($db, array_keys($rows));
    foreach ($here as $id => [, $opened, $how]) {
        if (isset($rows[$id])) {
            $items[] = mail_view($rows[$id], $pictures[$id] ?? null, $opened, $how);
        }
    }
    return ['items' => $items, 'page' => $page, 'pages' => $pages, 'total' => count($all), 'unopened' => $unopened];
}

/* One of the player's mails, opened, waiting or missed, or null: another's, taken back before it was opened, or over for long. */
function mail_one(OdqDb $db, int $guid, int $id): ?array
{
    $row = rows($db, 'SELECT id, words, gift, who, since_guid, players, show_at, until_at FROM Mail WHERE id = :m', [':m' => $id])[0] ?? null;
    $opened = $row === null ? null : rows($db, 'SELECT opened_at, how FROM PlayerMail WHERE guid = :g AND mail_id = :m', [':g' => $guid, ':m' => $id])[0] ?? null;
    if ($row === null || ($opened === null && !in_array($id, array_map('intval', array_column([...odq_mails_waiting($guid), ...mails_missed($db, $guid)], 'id')), true))) {
        return null;
    }
    return mail_view($row, mail_pictures($db, [$id])[$id] ?? null, $opened === null ? null : (int)$opened['opened_at'], $opened === null ? null : (string)$opened['how']);
}

/* A mail's text as HTML: its own lines, with the web addresses in it as links that open beside the site. */
function mail_html(string $text): string
{
    $out = '';
    // An address ends before what closes the sentence it stands in.
    foreach (preg_split('~(https?://[^\s<>"\']+[^\s<>"\'.,;:!?)\]}…。、])~u', $text, -1, PREG_SPLIT_DELIM_CAPTURE) ?: [$text] as $i => $part) {
        $out .= $i % 2 ? '<a href="' . h($part) . '" target="_blank" rel="noopener noreferrer nofollow">' . h($part) . '</a>' : h($part);
    }
    return $out;
}

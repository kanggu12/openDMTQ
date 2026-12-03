<?php
/*
 * The mails of the game's MESSAGE (Mail): the list a player has waiting, and one opened, with its gift given once in the same
 * moment, whether in the game or on the site (PlayerMail). A mail is a player's own business: the game's list is answered only to
 * their own game, by its signature (signin.php).
 */

require_once __DIR__ . '/goals.php';

/* Whether the server has any mail that is there now, for whomever: the game's menu then has MESSAGE. Read once a request. */
function odq_mails_any(): bool
{
    return OdqOnce::get('mails', static fn (): bool => (odq_try_rows(odq_db(), 'SELECT 1 AS one FROM Mail
        WHERE withdrawn_at IS NULL AND show_at <= :now AND (until_at IS NULL OR until_at > :now) LIMIT 1', [':now' => time()]) ?? []) !== []);
}

/* What the mails that are there now give, "song:12" => true, to whomever. */
function odq_mails_give(): array
{
    $out = [];
    foreach (odq_try_rows(odq_db(), "SELECT gift FROM Mail WHERE withdrawn_at IS NULL AND show_at <= :now AND (until_at IS NULL OR until_at > :now)", [':now' => time()]) ?? [] as $row) {
        $gift = odq_json_row($row['gift']);
        $out[($gift['type'] ?? '') . ':' . (int)($gift['value'] ?? 0)] = true;
    }
    return $out;
}

/* A mail's row as the rules and the pages take it. */
function odq_mail_row(array $row): array
{
    return ['id' => (int)$row['id'], 'words' => odq_json_row($row['words']), 'gift' => odq_json_row($row['gift']), 'who' => (string)$row['who'],
            'since_guid' => (int)$row['since_guid'], 'players' => array_map('intval', odq_json_row($row['players'])), 'show_at' => (int)$row['show_at'],
            'until_at' => $row['until_at'] === null ? null : (int)$row['until_at']];
}

/* The mails waiting for a player: theirs, there now, not opened; the newest first. Through $db inside their transaction. */
function odq_mails_for(int $guid, ?OdqDb $db = null): array
{
    $rows = odq_try_rows($db ?? odq_db(), 'SELECT id, words, gift, who, since_guid, players, show_at, until_at FROM Mail
        WHERE withdrawn_at IS NULL AND show_at <= :now AND (until_at IS NULL OR until_at > :now)
        AND NOT EXISTS (SELECT 1 FROM PlayerMail WHERE PlayerMail.mail_id = Mail.id AND PlayerMail.guid = :g) ORDER BY show_at DESC, id DESC',
        [':now' => time(), ':g' => $guid]) ?? [];
    return array_values(array_filter(array_map('odq_mail_row', $rows), static fn (array $mail): bool => odq_for_player($mail, $guid)));
}

/*
 * The mails waiting for a player without their words, the newest first: id, show_at, until_at. For a count and for a long mailbox,
 * which reads the words of its page alone.
 */
function odq_mails_waiting(int $guid): array
{
    $rows = odq_try_rows(odq_db(), 'SELECT id, who, since_guid, players, show_at, until_at FROM Mail
        WHERE withdrawn_at IS NULL AND show_at <= :now AND (until_at IS NULL OR until_at > :now)
        AND NOT EXISTS (SELECT 1 FROM PlayerMail WHERE PlayerMail.mail_id = Mail.id AND PlayerMail.guid = :g) ORDER BY show_at DESC, id DESC',
        [':now' => time(), ':g' => $guid]) ?? [];
    return array_values(array_filter($rows, static fn (array $row): bool => odq_for_player(['players' => array_map('intval', odq_json_row($row['players']))] + $row, $guid)));
}

/* The words of one part of a mail (line, text), in both languages: one of them alone goes to both, and {server} is the server's name. */
function odq_mail_words(array $mail, string $part): array
{
    $words = $mail['words'][$part] ?? [];
    $ko = trim((string)($words['ko'] ?? ''));
    $en = trim((string)($words['en'] ?? ''));
    $out = ['ko' => $ko !== '' ? $ko : $en, 'en' => $en !== '' ? $en : $ko];
    if (!str_contains($out['ko'] . $out['en'], '{server}')) {
        return $out;
    }
    // The name as the site shows it, from the site's own library: loaded only for a mail that says it.
    require_once __DIR__ . '/../../portal/lib.php';
    return array_map(static fn (string $text): string => strtr($text, ['{server}' => server_name()]), $out);
}

/*
 * What the game's window says of a mail as it is opened, in both languages: its text, or its line and what it gives where the owner wrote
 * none. The game has a sentence of its own for an empty one, which speaks of a gift with every mail.
 */
function odq_mail_says(array $mail): array
{
    $text = odq_mail_words($mail, 'text');
    if ($text['ko'] !== '') {
        return $text;
    }
    ['type' => $type, 'value' => $value] = $mail['gift'] + ['type' => '', 'value' => 0];
    $book = odq_goal_book();
    $gift = match ($type) {
        'max', 'q' => odq_goal_fill($book['words'][$type]['line'], ['n' => number_format((int)$value)]),
        'exp' => odq_goal_fill($book['rewards']['exp'], ['n' => number_format((int)$value)]),
        'song', 'chart', 'item' => odq_target_name($type, (int)$value),
        default => ['ko' => '', 'en' => ''],
    };
    return odq_goal_fill(['ko' => "{line}\n{gift}", 'en' => "{line}\n{gift}"], ['line' => odq_mail_words($mail, 'line'), 'gift' => $gift]);
}

/* memo.getMemoList [guid, fromMemoId, limit]: the mails waiting for the player. */
function odq_memo_list(array $p)
{
    $guid = odq_intval($p[0] ?? null);
    // An app of before would show a mail without its text: they wait too. And a mail is for its player's own game alone.
    if ($guid <= 0 || odq_app() === 0 || !odq_mails_any() || !odq_request_signed_by($guid)) {
        return [];
    }
    $out = [];
    foreach (odq_mails_for($guid) as $mail) {
        // Never an empty line: the row would be a blank one.
        $line = odq_mail_words($mail, 'line');
        $out[] = ['memo_id' => $mail['id'], 'sender_guid' => 1, 'sender_display_name' => odq_both($line), 'content' => odq_both(array_map('trim', odq_mail_says($mail))),
                  'memo_type' => 'G', 'btn_type' => 'C',
                  // The row's picture is the same for every gift, and its words are the line's.
                  'product_id' => 0, 'admin_yn' => 'Y',
                  'remain_sec' => odq_mail_left($mail['until_at']), 'reg_date' => date('Ymd', $mail['show_at'])];
    }
    return $out;
}

/*
 * The seconds a mail is still there, as the game's list wants them: it says whole days, under a day whole hours, and leaves the rest
 * out, so half of one more is added and a mail of seven days says seven. Below zero, and no time said, for one that stays.
 */
function odq_mail_left(?int $until): int
{
    $left = $until === null ? -1 : max(0, $until - time());
    return $left < 0 ? -1 : $left + ($left >= 86400 ? 43200 : ($left >= 3600 ? 1800 : 0));
}

/*
 * A mail opened by its player, in the game or on the site ($how: game, site): noted, and its gift given, once, behind the player's
 * guard. False when it is not there for them (opened already, taken back, over, another's) or nobody has that number, null when the
 * database did not take it.
 */
function odq_mail_open(int $guid, int $id, string $how): ?bool
{
    // A request without a signature can name a number below 1: nobody's, so nothing is kept for it.
    $known = $guid > 0 ? odq_account_known($guid) : false;
    if ($known !== true) {
        return $known;
    }
    try {
        $given = odq_db()->write("player:$guid", static function (OdqDb $db) use ($guid, $id, $how): bool {
            foreach (odq_mails_for($guid, $db) as $mail) {
                if ($mail['id'] === $id) {
                    $db->run('INSERT INTO PlayerMail (guid, mail_id, opened_at, how) VALUES (:g, :m, :now, :h)', [':g' => $guid, ':m' => $id, ':now' => time(), ':h' => $how]);
                    odq_give($db, $guid, $mail['gift'], 'mail');
                    return true;
                }
            }
            return false;
        });
    } catch (Throwable $e) {
        error_log('opendmtq: mail: ' . $e->getMessage());
        odq_count_error($e);
        $given = null;
    }
    // What its gift opened shows in the rest of the request.
    odq_forget_player($guid);
    return $given;
}

/* shop.receiveItem [guid, memoId]: a mail opened in the game. The game then says the mail's words, whatever this answers, so the gift is given first. */
function odq_shop_receive(array $p)
{
    $given = odq_mail_open(odq_intval($p[0] ?? null), odq_intval($p[1] ?? null), 'game');
    if ($given === null) {
        // The code the client offers to retry: the mail is still there, and nothing of it was given.
        return odq_error('SVC.05099', 'OpenDMTQ: the mail could not be opened; try again');
    }
    // One that is gone already leaves the list at the game's next question.
    return $given ? ['is_success' => true, 'new_achievements' => [], 'own_quests' => null]
        : odq_error('SVC.05008', 'OpenDMTQ: this mail is not there for this player');
}

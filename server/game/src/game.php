<?php
/*
 * The game.* methods: a player's assets and scores, the song and chart addresses, saving a play, and the
 * fixed answers for features this server does not run (advertising tickets, migrations from older editions).
 * The rankings are in ranking.php and the achievements in achievement.php; rpc.php names every method.
 *
 * Every handler takes the call's parameter list (the JSON list the game sent, missing values read as null)
 * and returns the call's result, or an OdqReply for an error. The reply shapes are the client's: its
 * response classes and their JSON names (client 1.3.4).
 */

require_once __DIR__ . '/client_names.php';
require_once __DIR__ . '/db.php';
require_once __DIR__ . '/content.php';
require_once __DIR__ . '/util.php';
require_once __DIR__ . '/achievement.php';
require_once __DIR__ . '/player.php';
require_once __DIR__ . '/signin.php';
require_once __DIR__ . '/goals.php';

/*
 * A call's result and error, for the replies that are not a plain result: an error (result null, error with its
 * code and message) or, once, neither.
 */
final class OdqReply
{
    public $result;
    public $error;

    public function __construct($result, $error)
    {
        $this->result = $result;
        $this->error = $error;
    }
}

/* An error reply: the client reads the code (see rpc.php for the codes it knows). */
function odq_error(string $code, string $message): OdqReply
{
    return new OdqReply(null, ['code' => $code, 'message' => $message]);
}

/* The error for a player id the server has no account for, in the words of the platform's own error for it. */
function odq_no_account(): OdqReply
{
    return odq_error('SVC.05001', 'Error (Invalid platform member_id user id)');
}

/* game.checkKakao2Global, checkPmang2Global, checkOld2Global [puid]: is there a player of an older edition to bring over? Never. */
function odq_game_check_migration(array $p)
{
    return false;
}

/* game.getAdSongList [guid]: songs unlocked by watching an advertisement. None: every song is free here. */
function odq_game_ad_songs(array $p)
{
    return ['status' => 200, 'message' => 'Ad song list', 'info' => ['songList' => []]];
}

/* game.getAdTicketChecked [guid]: the player's advertisement ticket. None; the guid comes back as it was sent. */
function odq_game_ad_ticket_checked(array $p)
{
    return ['status' => 200, 'message' => 'Check Ad ticket info',
            'info' => ['ticket' => ['guid' => $p[0] ?? null, 'song_id' => 0, 'has_ticket' => 'N', 'reg_date' => '20170101000000']]];
}

/* game.getAdTicketRequest [guid, songId]: the player starts an advertisement for a ticket. Granted at once. */
function odq_game_ad_ticket_request(array $p)
{
    return ['status' => 200, 'message' => 'I am watching ad movie', 'info' => ['has_ticket' => true, 'state' => 'S']];
}

/* game.getAdTicketReceived [guid, songId]: the advertisement ended and the ticket is the player's. */
function odq_game_ad_ticket_received(array $p)
{
    return ['status' => 200, 'message' => 'I got a ticket to play', 'info' => ['has_ticket' => true, 'state' => 'Y']];
}

/* game.getAdTicketUsed [guid, songId]: the ticket was spent on a play. */
function odq_game_ad_ticket_used(array $p)
{
    return ['status' => 200, 'message' => 'I used to play', 'info' => ['ticket' => ['use_ticket' => true, 'state' => 'N']]];
}

/*
 * game.getDefaultSetting []: settings the client reads at its start, as key and value pairs, all text. The two
 * "how to play" pages are images the client fetches from the server: offered only when the content has them.
 */
function odq_game_default_setting(array $p)
{
    // The two pages of the "how to play" popup and two banners of old screens, at the original server's paths, each by
    // its role (client_names.php keeps them encoded).
    $play = odq_client_path('howto_play');
    $note = odq_client_path('howto_note');
    $tstop = odq_client_path('tstop');
    $twc = odq_client_path('twc');
    // Without the images the popup would show two empty pages: it is not offered then.
    $howto = odq_served_file($play) && odq_served_file($note) ? 'Y' : 'N';
    $pairs = [
        '1' => '1',
        'gamesuggest_popup' => 'N',
        'howtoplay_page1' => odq_base() . $play,
        'howtoplay_page2' => odq_base() . $note,
        'howtoplay_popup' => $howto,
        'tstop_url' => odq_base() . $tstop,
        'twc_url' => odq_base() . $twc,
    ];
    $list = [];
    foreach ($pairs as $key => $value) {
        // The key "1" must stay text: PHP turns a numeric array key into a number.
        $list[] = ['key' => (string)$key, 'value' => $value];
    }
    // What the app's own edits read beside them: the words of what is closed for this player (goals.php).
    foreach (odq_goal_words(odq_batch_player()) as $key => $value) {
        $list[] = ['key' => (string)$key, 'value' => $value];
    }
    return ['defaultKeyValue' => $list];
}

/* game.getFirstResourceSongList []: the song a phone downloads on its very first start. None without songs. */
function odq_game_first_resource_songs(array $p)
{
    $song = odq_first_song();
    return ['first_resource_songs' => $song ? [['song_id' => (int)$song['song_id'], 'name' => (string)($song['name'] ?? '')]] : []];
}

/*
 * game.getGameAssetByPuid [puid]: what a player of an older edition would bring over. Everyone has everything
 * here; song_count is the highest song id the server has (at least 1).
 */
function odq_game_asset_by_puid(array $p)
{
    $puid = $p[0] ?? null;
    // The account's player, as the server keeps them (player.php): its level and currencies as getUserAsset tells them.
    $member = odq_member_by('puid', $puid);
    $state = odq_player_state($member ? odq_intval($member['guid']) : 0);
    [$mpoint, $qpoint] = odq_shown_points($state);
    return ['status' => 'SUCCESS', 'code' => 200, 'myAssetInfo' => [
        // The puid as text, the guid as a number: the shapes the client reads.
        'puid' => odq_text($puid), 'guid' => odq_intval($puid),
        'exp' => $state['exp'], 'mpoint' => $mpoint, 'score' => 9999999, 'lev' => $state['level'],
        'amt_total' => $qpoint, 'amt_cash' => $qpoint, 'amt_point' => $qpoint,
        'song_count' => max(1, odq_max_song_id()), 'migrated_yn' => 'Y',
    ]];
}

/* game.getGameAssetForMigByToken [guid, copy]: bring a player over with a token. There is nothing to bring. */
function odq_game_asset_for_migration(array $p)
{
    return odq_no_account();
}

/* game.getGameSettingInfo [key]: one setting by name. The client asks for the level above which HARD and EXPERT warn. */
function odq_game_setting_info(array $p)
{
    return ['status' => 200, 'code' => 200, 'message' => 'FOUND THE KEY', 'info' => ['key' => 'HARDEXPERT_ALERT_LEVEL', 'value' => 4]];
}

/* game.getLineScoreMyRank [guid, songId, line]: the client's old ranking call without levels. Unranked. */
function odq_game_old_my_rank(array $p)
{
    return ['rank' => 0];
}

/* game.getLineScoreRange [songId, line, fromRank, range]: the old ranking call without levels. Empty. */
function odq_game_old_rank_range(array $p)
{
    return ['scores' => []];
}

/*
 * game.getPatternUsePointData []: the charts that cost MAX POINT to open, and what they cost. From the client's
 * own chart table (catalog.json, written by the tools from the operator's tables); none without it.
 */
function odq_game_point_charts(array $p)
{
    $prices = odq_chart_prices();
    odq_prices_listed();
    foreach (odq_closed_of(odq_batch_player(), 'chart') as $pattern => $_) {
        // A closed chart has a price nobody can pay, which is the number of its words too (goals.php), in place of its own. One whose
        // song is gone is in no list to have a price. An app that cannot say the words shows the price itself, and starts a play with as
        // much as that: one more than the most anybody is shown, also with no end to it.
        $song = odq_song_index()['charts'][$pattern][0] ?? 0;
        if ($song > 0) {
            $prices[$pattern] = ['song_id' => $song, 'point_type' => 1, 'point_value' => odq_app() > 0 ? OPENDMTQ_CHART_WORDS + 10 * $pattern : 1 + max(OPENDMTQ_POINTS_MAX, OPENDMTQ_POINTS_UNLIMITED)];
        }
    }
    $charts = [];
    foreach ($prices as $pattern => $price) {
        $charts[] = ['pattern_id' => $pattern] + $price;
    }
    return ['getPatternUsePointData' => $charts];
}

/* game.getOwnItemList [guid]: an older item call the client no longer makes; shop.getOwnItemList is the real one. */
function odq_game_own_items(array $p)
{
    return [];
}

/*
 * game.getOwnPatternScore [guid]: the player's best on every chart they played (MAX SCORE, the marks on the song
 * list), by chart id. judgement is the accuracy in percent: 872 tenths give 87.2, 1000 give 100.
 */
function odq_game_own_pattern_scores(array $p)
{
    $guid = $p[0] ?? null;
    $rows = [];
    // The guid as it was sent, compared as SQLite compares it with the player's rows (odq_compared()); a database that
    // cannot be read gives no scores.
    $found = odq_try_rows(odq_db(), 'SELECT pattern_id, score, grade, isAllCombo, isPerfectPlay, judgement FROM Play WHERE user_id = :g ORDER BY pattern_id',
        [':g' => odq_compared($guid, 'int')]);
    foreach ($found ?? [] as $row) {
        $rows[] = [
            // The guid comes back as it was sent (number or text).
            'guid' => $guid,
            'pattern_id' => $row['pattern_id'],
            'score' => $row['score'],
            'judgement_name' => $row['grade'],
            'allcom_yn' => $row['isAllCombo'],
            'perfect_yn' => $row['isPerfectPlay'],
            // PHP's division gives an int when it is exact (98) and a float otherwise (87.2), as the client reads it.
            'judgement' => (int)$row['judgement'] / 10,
        ];
    }
    return $rows;
}

/* game.getOwnQuestList [guid]: the player's quests, one in each of the three places the owner has a line for (quests.php). */
function odq_game_own_quests(array $p)
{
    return odq_quest_list(odq_intval($p[0] ?? null));
}

/*
 * game.getOwnSongList [guid]: the songs the player owns. Everyone owns everything: every id from 1 to the highest
 * song id, so that a song added later is owned at once too.
 */
function odq_game_own_songs(array $p)
{
    $songs = range(1, max(1, odq_max_song_id()));
    // Without what is closed for this player; the game shows those after the others, with what opens them.
    $closed = odq_closed_of(odq_intval($p[0] ?? null), 'song');
    return ['song_ids' => $closed ? array_values(array_diff($songs, array_keys($closed))) : $songs];
}

/* game.getPatternUrl [guid, patternId, earphoneMode, deviceType]: where a chart's file is. "e" asks for the earphone timing. */
function odq_game_pattern_url(array $p)
{
    return odq_base() . 'DMQ/Patterns/' . odq_text($p[1] ?? null) . (($p[2] ?? null) === 'e' ? '_EARPHONE' : '');
}

/*
 * game.getPreviewPlayInfo [guid, patternId]: what a play starts with, asked when the player presses START: the
 * equipped items' effects (fever plus, gauge refill and anti break at their highest level for everyone) and a
 * token for the play, which the play's save sends back: the save earns for the play its sign-in started last, once
 * (signin.php). Taken only from the player's own game, signed with their sign-in's key (rpc.php).
 */
function odq_game_preview_play(array $p)
{
    $guid = odq_intval($p[0] ?? null);
    $pattern = odq_intval($p[1] ?? null);
    // A chart closed for the player starts no play: the game offers none, and one asked all the same costs nothing and has a
    // token that pays for no save (below).
    // A chart that costs MAX POINT (game.getPatternUsePointData, which the song's page shows by its button) is paid for as
    // its play starts, as the game asks for the player's balance right after this to show it.
    $token = odq_chart_closed($guid, $pattern) ? odq_play_start($guid, 0) : odq_pay_for_play($guid, $pattern);
    // The partner, the add-on and the note skin the player wears, each as the list of its effects. The game takes off, for
    // this song and until it asks for the player's items again, whatever this reply has null for: what is worn must be in
    // it, or an Anti Gameover does nothing. An empty slot is null; so is every slot of a player the server does not know.
    $member = odq_member_by('guid', $p[0] ?? null);
    $worn = static function (int $n) use ($member, $guid): ?array {
        // An item that was closed since it was put on does nothing.
        $item = odq_intval(odq_worn($member, $n, $guid));
        if ($item <= 0) {
            return null;
        }
        // An item with no effect of its own (a note skin) goes as kind N, which the game reads nothing more from.
        [$kind, $figure] = OPENDMTQ_ITEM_EFFECTS[$item] ?? ['N', 1];
        return [['item_id' => $item, 'effect_type' => $kind, 'effect_point' => $figure, 'effect_count' => 1, 'effect_special' => '']];
    };
    return [
        'note_count' => 3,
        'slot_item_effect' => ['slot_item1' => $worn(1), 'slot_item2' => $worn(2), 'slot_item3' => $worn(3)],
        'in_game_item' => [
            'in_game_item1' => ['item_type' => 'FP', 'item_level' => 10, 'product_id' => 70020,
                                'item_effects' => [['item_id' => 70020, 'effect_type' => 'F', 'effect_point' => 5, 'effect_count' => 3, 'effect_special' => '']]],
            'in_game_item2' => ['item_type' => 'GR', 'item_level' => 10, 'product_id' => 70030,
                                'item_effects' => [['item_id' => 70030, 'effect_type' => 'G', 'effect_point' => 100, 'effect_count' => 1, 'effect_special' => '']]],
            'in_game_item3' => ['item_type' => 'AB', 'item_level' => 10, 'product_id' => 70010,
                                'item_effects' => [['item_id' => 70010, 'effect_type' => 'A', 'effect_point' => 12, 'effect_count' => 10, 'effect_special' => 'JUDGEMENT_MAX100']]],
        ],
        // 36 hex characters, like the official server's tokens: the play's own, kept with its sign-in until its save.
        'game_token' => $token,
        'freepass' => false,
    ];
}

/*
 * Starts a play (game.getPreviewPlayInfo) and takes what the chart costs, as the song's page shows it (locks.php's
 * odq_chart_cost()): MAX POINT, or Q; its token. Nothing for any other chart, for a player whose currency is unlimited, or for
 * an id without an account. The song's page lets a play start only with enough: with less (a balance lowered on the admin
 * pages, or spent by the player's other phone) nothing is taken and no play is started, so its token pays for no save. Asked
 * again for an answer that was lost it has the same token and costs no more (signin.php's odq_play_again()). Never in the way of the reply: a database that does
 * not take it leaves the play free.
 */
function odq_pay_for_play(int $guid, int $pattern): string
{
    $cost = $guid > 0 ? odq_chart_cost($pattern) : null;
    if ($cost === null || odq_account_known($guid) !== true) {
        return odq_play_start($guid, $pattern);
    }
    [$type, $value] = $cost;
    try {
        // Behind the player's guard (their currency), the price and the play's start, or neither; run again whole on a deadlock.
        return odq_db()->write("player:$guid", static function (OdqDb $db) use ($guid, $pattern, $value, $type): string {
            $token = odq_play_again($db, $guid, $pattern);
            if ($token !== null) {
                return $token;
            }
            $state = odq_player_state($guid, $db);
            if (!$state['unlimited']) {
                if ($value > ($type === 1 ? $state['mpoint'] : $state['qpoint'])) {
                    return odq_play_start($guid, 0, $db);
                }
                odq_state_add($db, $guid, $type === 1 ? -$value : 0, $type === 2 ? -$value : 0, 0);
            }
            return odq_play_start($guid, $pattern, $db);
        });
    } catch (Throwable $e) {
        // Not taken (another writer past the wait, a full disk): the play is free, and its start goes on.
        error_log('opendmtq: getPreviewPlayInfo: ' . $e->getMessage());
        odq_count_error($e);
        return odq_play_start($guid, $pattern);
    }
}

/*
 * What of a player's best on a chart counts for a lock once this play is in it: null where that is the row's own best, else the best of
 * the plays that count, as JSON ([] for none). $row: their row before the play, null for a first one; $play: [grade, score,
 * accuracy, all combo, perfect play]; $counts: whether the play does.
 */
function odq_best_counted(?array $row, array $play, bool $counts): ?string
{
    // As the row's own UPDATE does it: the score and the accuracy keep their best, the grade follows the accuracy, the marks stay.
    $with = static fn (?array $best): array => $best === null ? $play
        : [$play[2] > $best[2] ? $play[0] : $best[0], max($best[1], $play[1]), max($best[2], $play[2]), $best[3] || $play[3], $best[4] || $play[4]];
    $best = $row === null ? null : [(string)$row['grade'], (int)$row['score'], (int)$row['judgement'], $row['isAllCombo'] === 'Y', $row['isPerfectPlay'] === 'Y'];
    $counted = ($row['counted'] ?? null) === null ? $best : (odq_json_row($row['counted']) ?: null);
    $counted = $counts ? $with($counted) : $counted;
    return $counted === $with($best) ? null : json_encode($counted ?? []);
}

/* game.getSongList []: every song the server offers, as the list has it (hidden ones marked hidden_yn Y). */
function odq_game_song_list(array $p)
{
    return ['songs' => odq_songs()];
}

/* game.getSongUrl [guid, songId, clientOS, version]: where a song's music and video are, for both stores' builds. */
function odq_game_song_url(array $p)
{
    $id = odq_text($p[1] ?? null);
    $files = [odq_base() . "DMQ/Songs/$id/$id.fpk", odq_base() . "DMQ/Songs/$id/$id.webm"];
    return ['pmang' => $files, 'amazon' => $files];
}

/*
 * game.getUserAsset [guid]: the player's level, experience, currencies and equipped items, which the game's top bar shows
 * (the level and its gauge, Q and MAX) and the shop checks prices against. The level, experience and currencies are the
 * player's as the server keeps them (player.php), the figure of no end while their currency is unlimited; every in-game
 * item is at its highest level, 10; the equipped items are the player's own (game.setSlotItem). The game takes all of it
 * from this reply alone: it asks again after every play, purchase and upgrade, and never works a balance out itself.
 */
function odq_game_user_asset(array $p)
{
    $member = odq_member_by('guid', $p[0] ?? null);
    // A stored NULL stays null, and an item closed since it was put on is an empty slot; no account reads as nothing equipped.
    $slot = function ($n) use ($member, $p) {
        return $member ? odq_worn($member, $n, odq_intval($p[0] ?? null)) : 0;
    };
    odq_play_left(odq_intval($p[0] ?? null));
    $state = odq_player_state(odq_intval($p[0] ?? null));
    [$mpoint, $qpoint] = odq_shown_points($state);
    return [
        'exp' => $state['exp'], 'mpoint' => $mpoint, 'score' => 9999999,
        'slot_item1' => $slot(1), 'slot_item2' => $slot(2), 'slot_item3' => $slot(3), 'slot_item4' => $slot(4),
        'in_game_item1' => 10, 'in_game_item2' => 10, 'in_game_item3' => 10, 'lev' => $state['level'],
        // Text here, numbers in getGameAssetByPuid: the shapes the client reads (it reads Q from amt_total alone, as a
        // whole number it parses; the other three go with it as they always did).
        'amt_total' => (string)$qpoint, 'amt_cash' => (string)$qpoint, 'amt_point' => (string)$qpoint, 'amt_mileage' => (string)$qpoint,
    ];
}

// The most notes of one judgement a save may count: far more than any chart has (a long one has a few thousand), so that
// no real play is refused, and few enough that the score of a save stays far inside what the client reads.
const OPENDMTQ_NOTES_MAX = 10000;

/*
 * True when a save's parameters describe a play: a player, a chart and the 12 counts of judged notes the score is made
 * of, each a whole number from 0 to OPENDMTQ_NOTES_MAX, at least one note in all. The client always sends that. Anything
 * else is no play and would store one nobody made: negative breaks gave an S at 100 %, a count of 1e308 a score of 0
 * with PERFECT PLAY; and the accuracy divides by the number of notes.
 */
function odq_save_valid($guid, $pattern, $stat): bool
{
    if (!is_numeric($guid) || (int)$guid <= 0 || !is_numeric($pattern) || (int)$pattern <= 0 || !is_array($stat)) {
        return false;
    }
    // The 12 counters the score is made of, 1 to 12; all there.
    $notes = 0;
    for ($i = 1; $i <= 12; $i++) {
        // An int, as JSON gives a whole number: a float (1e308, 0.5) or a text counts no notes.
        if (!isset($stat[$i]) || !is_int($stat[$i]) || $stat[$i] < 0 || $stat[$i] > OPENDMTQ_NOTES_MAX) {
            return false;
        }
        $notes += $stat[$i];
    }
    return $notes > 0;
}

/*
 * True when the request that brings a save says the play was made with the keyboard: the PC client's player sends
 * X-OpenDMTQ-Keys: 1 with the save when any lane key was pressed during that song, and no such header otherwise; a phone
 * never sends it. Only the value 1 marks a play. The mark is kept with the play and its best (game.savePlayResult) for
 * the site and the admin pages to show; nothing the game reads, its rankings among them, depends on it.
 */
function odq_save_by_keys(): bool
{
    // Apache gives each header of the request as HTTP_ and its name in capitals, its dashes as underscores.
    return trim((string)($_SERVER['HTTP_X_OPENDMTQ_KEYS'] ?? '')) === '1';
}

/*
 * The reply for a save the database did not take. A code the client does not know opens its "retry?" popup
 * (see rpc.php), which sends the same result again: the score is not lost as long as the player retries,
 * instead of being shown as saved and gone.
 */
function odq_save_failed(): OdqReply
{
    // Monitoring: a play the database did not take.
    OdqMetrics::save('failed');
    return odq_error('SVC.05099', 'OpenDMTQ: the result could not be saved; try again');
}

/*
 * game.savePlayResult [guid, patternId, judgementStat, maxCombo, luckyBonus, effector, ingameItem, gameToken]:
 * the end of a play. judgementStat counts the notes by judgement: index 1 the breaks, 2 the 1 % judgement, 3 to
 * 12 the 10 % to 100 % ones. The score and the accuracy are worked out here from those counts, as the official
 * server did; the best of each per chart is kept (Play), every play is logged (PlayLog), and the reply names the
 * achievements the play earned. A play the request marks as made with the keyboard (odq_save_by_keys()) is marked on
 * its log row, and on the best row when it sets the best score; a new best by touch clears the mark again. The reply
 * is the same either way. MAX POINT and experience are earned once for the play the save's sign-in started (its
 * gameToken, signin.php): a save of no play started, or of one paid for already, is kept and earns nothing.
 */
function odq_game_save_play(array $p)
{
    [$guid, $pattern, $s] = [$p[0] ?? null, $p[1] ?? null, $p[2] ?? null];
    if (!odq_save_valid($guid, $pattern, $s)) {
        // Handled by the client without a popup: the result screen goes on, nothing is stored (monitoring: refused).
        OdqMetrics::save('refused');
        return odq_error('SVC.05008', 'OpenDMTQ: game.savePlayResult is not available on this server');
    }
    $guid = (int)$guid;
    $pattern = (int)$pattern;
    // A chart no song of this server has, imported or added: no play on this server, and the month's TOTAL would count
    // it. A hidden song's charts are the server's (the list keeps a hidden song, marked hidden), so that a play finished
    // while the owner hid its song is kept. The list's charts are read once a request: the achievements below read them too.
    if (!isset(odq_chart_kinds()[$pattern])) {
        OdqMetrics::save('refused');
        return odq_error('SVC.05008', 'OpenDMTQ: no song of this server has this chart; the result is not stored');
    }
    $known = odq_account_known($guid);
    // A player the server has no account for (an id made up, or a player the owner deleted): handled the same way.
    if ($known === false) {
        OdqMetrics::save('refused');
        return odq_error('SVC.05008', 'OpenDMTQ: no player has this id on this server; the result is not stored');
    }
    // The database could not say: the code the client retries, as when the database does not take the save (below).
    if ($known === null) {
        error_log('opendmtq: savePlayResult: ' . odq_db_said());
        OdqMetrics::error('database');
        return odq_save_failed();
    }
    // Points per judgement, 1 % to 100 %: the notes' share of the score.
    $raw = $s[2] * 1 + $s[3] * 20 + $s[4] * 40 + $s[5] * 60 + $s[6] * 80 + $s[7] * 100 + $s[8] * 120
         + $s[9] * 140 + $s[10] * 160 + $s[11] * 180 + $s[12] * 200;
    // ALL COMBO: no break at all (the integer 0, as the client sends it). PERFECT PLAY: every note at 100 %.
    $allCombo = $s[1] === 0;
    $perfect = true;
    for ($i = 1; $i <= 11; $i++) {
        $perfect = $perfect && $s[$i] === 0;
    }
    $bonus = ($allCombo ? 15000 : 0) + ($perfect ? 30000 : 0);
    $total = $raw + $bonus;
    // The accuracy in tenths of a percent: the points won against the most a play of these notes can win.
    $maxPoint = ($s[1] + $s[2] + $s[3] + $s[4] + $s[5] + $s[6] + $s[7] + $s[8] + $s[9] + $s[10] + $s[11] + $s[12]) * 100;
    $nowPoint = ($raw - $s[2]) / 2 + $s[2];
    $ratio = (int)floor($nowPoint / $maxPoint * 1000);
    // The grade from the accuracy before it is capped.
    $grade = $ratio >= 980 ? 'S' : ($ratio >= 900 ? 'A' : ($ratio >= 800 ? 'B' : ($ratio >= 700 ? 'C' : ($ratio >= 600 ? 'D' : ($ratio >= 500 ? 'E' : 'F')))));
    // What may be stored: the client reads 32-bit numbers, and an accuracy is at most 100 %.
    $total = odq_clamp_score($total);
    $ratio = odq_clamp($ratio, 0, 1000);
    // The longest combo the game says, never more than the notes it judged.
    $longest = odq_clamp($p[3] ?? null, 0, array_sum(array_slice($s, 1, 12)));
    // What the player held before this play, to tell what it earns.
    $had = odq_achievement_ids($guid);
    // Whether this play was made with the keyboard, as the request says: 1 or 0, the column's values.
    $keys = odq_save_by_keys() ? 1 : 0;
    // What the play earns, with what the partner the player wears adds to it.
    [$play_mpoint, $play_exp] = odq_play_earns(odq_intval(odq_worn(odq_member_by('guid', $p[0] ?? null), 1, $guid)));
    // What is closed for the player before this play, to tell what it opens (locks.php), and whether its chart is: such a play is
    // kept only when it was open as the play started (its token says so, below).
    $closed_before = odq_closed($guid);
    $shut = $closed_before !== [];
    $closed = odq_chart_closed($guid, $pattern);
    // The places' lines, with the turn of a round first met kept: before the player's transaction, as it is everybody's.
    odq_quest_lines();

    // The best row, the log row and what the play earns together or not at all, behind the player's guard (their bests and
    // currency), waiting out other writers (SQLite's busy timeout, a lock's wait elsewhere). The work runs again whole on a
    // deadlock, so what it found comes back as its result, never through a variable of the request.
    try {
        $kept = odq_db()->write("player:$guid", function (OdqDb $db) use ($guid, $pattern, $total, $grade, $allCombo, $perfect, $ratio, $keys, $p, $play_mpoint, $play_exp, $closed, $longest, $shut) {
            // Whether it is the play this sign-in started (its token, the save's last parameter: signin.php), not paid for yet: only
            // that one earns. A save of no play started, or of one paid for already, is kept as a play and earns nothing; on a chart
            // that is closed for the player it is not kept either.
            $took = odq_play_take($db, $guid, $pattern, $p[7] ?? null);
            if ($closed && !$took) {
                return null;
            }
            // The player's best on this chart so far.
            $row = $db->row('SELECT score, grade, judgement, isAllCombo, isPerfectPlay, counted FROM Play WHERE pattern_id = :p AND user_id = :g', [':p' => $pattern, ':g' => $guid]);
            $last = $row ? $row['score'] : null;
            $first = $last === null;
            $record = $first || $total > $last;
            $values = [':p' => $pattern, ':g' => $guid, ':score' => $total, ':grade' => $grade, ':combo' => $allCombo ? 'Y' : 'N',
                       ':perfect' => $perfect ? 'Y' : 'N', ':ratio' => $ratio, ':keys' => $keys,
                       // For the locks (goals.php's odq_facts()) a play counts as for quests: once, and only one the game started.
                       ':plays' => $took ? 1 : 0, ':clears' => $took && $grade !== 'F' ? 1 : 0,
                       ':counted' => odq_best_counted($row, [$grade, $total, $ratio, $allCombo, $perfect], $took)];
            if ($first) {
                // The first play on the chart is its best: its keyboard mark with it. A second save of the same first play at
                // the same moment is refused by the index Play_one, and nothing of it kept.
                $db->run('INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys, plays, clears, counted)
                          VALUES (:p, :g, :score, :grade, :combo, :perfect, :ratio, :keys, :plays, :clears, :counted)', $values);
            } else {
                // Every expression sees the old row: the score and the accuracy keep their best, the grade follows the best
                // accuracy, and the two marks only ever turn on. The keyboard's mark follows the best score: the mark of the
                // play that beats it (one by touch clears it), the old one's while no play does (a tie keeps the play that
                // got there first). Each column after the expressions that read it: MySQL and MariaDB work SET out from left
                // to right, where an expression after score's would see the new best; SQLite and PostgreSQL
                // read the old row in every one, in any order.
                $db->run("UPDATE Play SET keys = CASE WHEN :score > score THEN :keys ELSE keys END,
                          grade = CASE WHEN :ratio > judgement THEN :grade ELSE grade END,
                          isAllCombo = CASE WHEN isAllCombo = 'N' THEN :combo ELSE isAllCombo END,
                          isPerfectPlay = CASE WHEN isPerfectPlay = 'N' THEN :perfect ELSE isPerfectPlay END,
                          score = max(score, :score), judgement = max(judgement, :ratio), plays = plays + :plays, clears = clears + :clears,
                          counted = :counted
                          WHERE pattern_id = :p AND user_id = :g", $values);
            }
            // Every play is logged, for the monthly rankings and the achievements' dates; a failure here loses no score (a
            // statement the transaction may lose: the layer's soft(), under a savepoint on PostgreSQL, which keeps nothing of
            // a transaction one statement failed in otherwise). With the keyboard's mark: the site marks the play itself,
            // and the month's best when this play set it.
            // And whether the counts above have it: a play that says neither is one of a copy of 0.13.0 (maintenance.php's countPlays()).
            $db->soft('INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at, keys, counted)
                       VALUES (:g, :p, :score, :grade, :ratio, :record, :at, :keys, :counted)',
                [':g' => $guid, ':p' => $pattern, ':score' => $total, ':grade' => $grade, ':ratio' => $ratio, ':record' => $record ? 1 : 0,
                 ':at' => time(), ':keys' => $keys, ':counted' => $took ? 1 : 0]);
            // What the play earns, kept with it (player.php): MAX POINT and experience, the level following the experience.
            // The state before it too, for the reply's figures of what was earned (none past the most the game shows).
            $before = odq_player_state($guid, $db);
            // The play is not kept without what it earned: a failure here throws, and the client offers to retry, which sends the
            // same result again.
            $after = $took ? odq_state_add($db, $guid, $play_mpoint, 0, $play_exp, $before) : $before;
            // The player's quests this play counts for, and what one it finishes gives (quests.php); the figures above are the play's
            // own. A play that earns nothing counts for none. Its longest combo is at most its notes, as any game can send any.
            $quests = $took ? odq_quests_play($db, $guid, $before['level'], [$pattern, $grade, $total, $ratio, $allCombo, $perfect, $longest])
                : ['complete' => odq_quest_places([]), 'going' => odq_quest_places([])];
            // What is judged after the play asks for their bests again: this row as it is now, and whether another play of theirs was counted
            // since they were read (locks.php's odq_forget_player()), in place of all of them.
            $best = $shut ? $db->row('SELECT pattern_id, grade, score, judgement, isAllCombo, isPerfectPlay, plays, clears, counted,
                                      (SELECT SUM(plays) FROM Play WHERE user_id = :g) AS played FROM Play WHERE pattern_id = :p AND user_id = :g', [':p' => $pattern, ':g' => $guid]) : null;
            return [$first, $record, [$before, $after], $took, $quests, $best === null ? null : $best + ['took' => $took ? 1 : 0]];
        });
    } catch (Throwable $e) {
        // Kept only when the best row was written and the commit worked; otherwise nothing of it.
        error_log('opendmtq: savePlayResult: ' . $e->getMessage());
        odq_count_error($e);
        return odq_save_failed();
    }
    if ($kept === null) {
        // A play on what is closed for the player, which was closed as it started: handled as a chart the server does not have.
        OdqMetrics::save('refused');
        return odq_error('SVC.05008', 'OpenDMTQ: this chart is closed for this player; the result is not stored');
    }
    [$first, $record, $earned, $took, $quests, $best] = $kept;
    // Their bests and figures are others now; what is settled for them by name only where a quest gave something.
    odq_forget_player($guid, !array_filter($quests['complete']), $best);
    // The achievements it earned, kept with their date; then what it opened, which an achievement can be the reason for.
    $achievements = odq_new_achievements($guid, $had);
    // The result screen's own messages come before its notice: the rank a new best rose to, a new level's, as long as two of the others,
    // then the quests' and achievements'.
    odq_opened_now($guid, $closed_before, odq_quest_bands($quests) + count($achievements) + ($record ? 1 : 0) + ($earned[1]['level'] > $earned[0]['level'] ? 2 : 0));
    // Monitoring: one outcome a save, the first that applies: no reward (its play paid for already, or never started),
    // a new best, else kept; and a reward given counted apart, once more.
    OdqMetrics::save(!$took ? 'unpaid' : ($record ? 'record' : 'stored'));
    if ($took) {
        OdqMetrics::save('paid');
    }
    return [
        'is_success' => true,
        'is_first_pattern' => $first,
        'is_new_record' => $record,
        'judgement_name' => $grade,
        'allcom_yn' => $allCombo ? 'Y' : 'N',
        'perfect_yn' => $perfect ? 'Y' : 'N',
        'bonus_score' => $bonus,
        // The official server gave 300 points per lucky bonus; the score here never included them.
        'lucky_bonus_score' => 0,
        'score' => $total,
        'total_score' => $total,
        // What the play earned, which the result screen shows (EXP and MAX POINT), and the player's figures after it: their
        // experience, what the game is told they hold (the figure of no end while unlimited) and their level. The game
        // reads the two earned figures here and the rest from getUserAsset, which it asks next.
        'exp' => $earned[1]['exp'] - $earned[0]['exp'],
        'total_exp' => $earned[1]['exp'],
        'mpoint' => $earned[1]['mpoint'] - $earned[0]['mpoint'],
        'total_mpoint' => odq_shown_points($earned[1])[0],
        'lev' => $earned[1]['level'],
        // What this play earned, shown by the game at once; always a list.
        'new_achievements' => $achievements,
        // The quests this play finished, and those it moved on.
        'own_quests' => $quests,
    ];
}

/*
 * game.savePlayResultFailLog [guid, patternId, gameToken, logType]: a play that failed or was given up. Nothing of it is kept, but that it
 * is over: the next START is another play.
 */
function odq_game_save_fail_log(array $p)
{
    odq_play_over(odq_intval($p[0] ?? null), $p[2] ?? null);
    return ['status' => true];
}

/*
 * game.setSlotItem [guid, slotItem1, slotItem2, slotItem3, slotItem4]: the partner, skin and note items the player
 * equips. Stored on every row of the player (a transfer code can give a player two); an empty slot is stored as
 * NULL. Only the player's own items are equipped (player.php's odq_owned_items(): what everyone has but those taken from
 * them, and what they bought or were given); any other id leaves its slot empty, as the game's own lists never offer it.
 * The reply gives the four values back as they were kept: as sent, and null for one that was not the player's. Taken only
 * from the player's own game (signin.php).
 */
function odq_game_set_slots(array $p)
{
    // The player's items by number, looked up once for the four slots, without those closed for them (locks.php).
    $owned = array_diff_key(array_flip(odq_owned_items(odq_intval($p[0] ?? null))), odq_closed_of(odq_intval($p[0] ?? null), 'item'));
    $kept = [];
    for ($n = 1; $n <= 4; $n++) {
        $value = $p[$n] ?? null;
        // 0, "0", "", false and null all mean an empty slot, kept as sent; an item is kept when it is one of the player's,
        // by its number (the game sends numbers), and an empty slot otherwise.
        $kept[$n] = !$value ? $value : (is_numeric($value) && isset($owned[(int)$value]) ? $value : null);
    }
    $values = [];
    for ($n = 1; $n <= 4; $n++) {
        // An empty slot, or an item that was not the player's, as NULL; an item as it was sent (a number, as the game sends).
        $values[":s$n"] = $kept[$n] ? odq_bound($kept[$n]) : null;
    }
    // On every row of the player: the guid as it was sent, compared as SQLite compares it with the text the column holds.
    // A database that does not take it leaves the items as they were.
    odq_try_run(odq_db(), 'UPDATE Member SET slot_item1 = :s1, slot_item2 = :s2, slot_item3 = :s3, slot_item4 = :s4 WHERE guid = :guid',
        $values + [':guid' => odq_compared($p[0] ?? null, 'text')]);
    return ['slot_item1' => $kept[1], 'slot_item2' => $kept[2], 'slot_item3' => $kept[3], 'slot_item4' => $kept[4]];
}

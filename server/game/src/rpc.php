<?php
/*
 * The game's RPC (POST /DMQ/rpc): a JSON list of calls in, a JSON list of results out, one per call and in the
 * same order. A call is {"id": .., "method": "<prefix>.<action>", "params": [..]}; its result goes back as
 * {"result": .., "error": .., "id": <the call's id>}.
 *
 * Errors the client knows: with an error the client skips the method's own handler. SVC.05008 it treats as
 * handled (no popup, the screen goes on); any other code opens its "retry?" popup, whose other button quits the
 * game. SVC.001 means "update required" to it and makes it quit: never sent. SVC.05403, a code it does not know, is
 * what a banned player's calls get: that popup, with OpenDMTQ's notice saying why over the game (odq_banned_reply()).
 * The client reads a missing list as null and stops, so every list in a reply is present, even when empty.
 */

require_once __DIR__ . '/config.php';
require_once __DIR__ . '/game.php';
require_once __DIR__ . '/shop.php';
require_once __DIR__ . '/user.php';
require_once __DIR__ . '/ranking.php';
require_once __DIR__ . '/achievement.php';
require_once __DIR__ . '/live.php';
require_once __DIR__ . '/player.php';
require_once __DIR__ . '/signin.php';
require_once __DIR__ . '/goals.php';

/*
 * Every method this server answers, by its name in lower case (the game sends them in camel case; the name is
 * matched whatever its case). Anything else gets SVC.05008: the client goes on without it. So does what client 1.3.5
 * adds for FREE PASS, a time pass sold for real money: game.getUserFreePass, asked at every sign-in, leaves the client
 * with no pass, and every song is free here anyway; shop.buyFreePass and the purchase check shop.checkPurchasePayId
 * follow a Google Play purchase, which never happens here.
 */
function odq_methods(): array
{
    return [
        'game.checkkakao2global' => 'odq_game_check_migration',
        'game.checkpmang2global' => 'odq_game_check_migration',
        'game.checkold2global' => 'odq_game_check_migration',
        'game.getachievementcount' => 'odq_achievement_count',
        'game.getadsonglist' => 'odq_game_ad_songs',
        'game.getadticketchecked' => 'odq_game_ad_ticket_checked',
        'game.getadticketrequest' => 'odq_game_ad_ticket_request',
        'game.getadticketreceived' => 'odq_game_ad_ticket_received',
        'game.getadticketused' => 'odq_game_ad_ticket_used',
        'game.getdefaultsetting' => 'odq_game_default_setting',
        'game.getfirstresourcesonglist' => 'odq_game_first_resource_songs',
        'game.getgameassetbypuid' => 'odq_game_asset_by_puid',
        'game.getgameassetformigbytoken' => 'odq_game_asset_for_migration',
        'game.getgamesettinginfo' => 'odq_game_setting_info',
        'game.getlinescoremyrank' => 'odq_game_old_my_rank',
        'game.getlinescorerange' => 'odq_game_old_rank_range',
        'game.getlinescorerangewithlevel' => 'odq_song_rank_range',
        'game.getlinetoprankwithlevel' => 'odq_line_top_rank',
        'game.getlinescoremyrankwithnext' => 'odq_song_my_rank_with_next',
        'game.getlinescoremyrankwithlevel' => 'odq_song_my_rank',
        'game.getpatternusepointdata' => 'odq_game_point_charts',
        'game.getownachievementlist' => 'odq_own_achievements',
        'game.getownitemlist' => 'odq_game_own_items',
        'game.getownpatternscore' => 'odq_game_own_pattern_scores',
        'game.getownquestlist' => 'odq_game_own_quests',
        'game.getownsonglist' => 'odq_game_own_songs',
        'game.getpatternurl' => 'odq_game_pattern_url',
        'game.getpreviewplayinfo' => 'odq_game_preview_play',
        'game.getsonglist' => 'odq_game_song_list',
        'game.getsongurl' => 'odq_game_song_url',
        'game.getuserasset' => 'odq_game_user_asset',
        'game.saveplayresult' => 'odq_game_save_play',
        'game.saveplayresultfaillog' => 'odq_game_save_fail_log',
        'game.setslotitem' => 'odq_game_set_slots',
        'shop.buyfreeproduct' => 'odq_shop_buy_free',
        'shop.buyproductbyqpoint' => 'odq_shop_buy_with_points',
        'shop.getpackageinfobyguid' => 'odq_shop_packages',
        'shop.getproductforunlock' => 'odq_shop_unlock_product',
        'shop.getownitemlist' => 'odq_shop_own_items',
        'shop.getunlockedproductlist' => 'odq_shop_unlocked',
        'shop.receiveitem' => 'odq_shop_receive',
        'shop.buymultiproductbyqpoint' => 'odq_shop_songs',
        'shop.upgradeingameitem' => 'odq_shop_upgrade_item',
        'shop.usecoupon' => 'odq_shop_use_coupon',
        'user.getconnectuuid' => 'odq_user_transfer_code',
        'user.getusersbypuid' => 'odq_user_by_puid',
        'user.loginv2' => 'odq_user_login',
        'user.setnickname' => 'odq_user_set_nickname',
        'user.setconnectuuid' => 'odq_user_use_transfer_code',
        'board.getnoticelist' => 'odq_board_news',
        'memo.getmemolist' => 'odq_memo_list',
        'service.getinfo' => 'odq_service_info',
    ];
}

/* A method's name as it is matched: lower case, without the leading backslashes PHP would ignore in a class name. */
function odq_method_key($method): string
{
    return is_string($method) ? ltrim(strtolower($method), '\\') : '';
}

/* The most calls one request may hold: the game's largest batch (14, right after its login) with room to spare. */
const ODQ_MAX_CALLS = 64;

/*
 * The game signs each request: an Fp header with md5(secret key + body), the key being the one its login reply gave it,
 * a key of that sign-in's own (signin.php). It is checked for what spends or earns a player's currency, changes what the
 * player has or shows, or cannot be undone by a look at the rankings: a chart's start, saving a play, the shop, the items
 * equipped, the player's name and the transfer code's two calls (which show the code that moves the player to another
 * phone, and move a phone's account onto a code's player), each taken only signed with the key of a sign-in of the player
 * it names. That stops anything that merely posts to the address and anyone without that player's sign-in, and it leaves
 * health checks and other reads open. One such call makes the whole batch need the signature.
 */
function odq_signature_ok(string $body, $calls): bool
{
    // Header names arrive in any case; PHP gives them as HTTP_FP.
    $given = isset($_SERVER['HTTP_FP']) ? strtolower((string)$_SERVER['HTTP_FP']) : '';
    return odq_signed_by_own_game($body, $calls, $given);
}

/* The reply for a method this server does not have; the message only shows in the phone's log, next to the code. */
function odq_unknown_method($method): OdqReply
{
    $name = is_string($method) ? $method : '?';
    return odq_error('SVC.05008', "OpenDMTQ: $name is not available on this server");
}

/*
 * The reply to a call of a banned player's (player.php's PlayerBan): an error the client does not know, which opens its own
 * popup (Network connection error, RETRY and CLOSE, which quits the game) and keeps it from going on: the game's sign-in
 * stops there, and a game already in goes no further than its next request. What the ban says, in the owner's words,
 * shows over the game at the same time (odq_ban_notice()).
 */
function odq_banned_reply(): OdqReply
{
    return odq_error(OPENDMTQ_BANNED_CODE, 'OpenDMTQ: this player cannot play on this server now');
}

// The error code of a banned player's calls: none the client knows (rpc.php's header says what it does with those).
const OPENDMTQ_BANNED_CODE = 'SVC.05403';

// What monitoring counts each call as (opendmtq_game_calls_total's kind, server/schema/metrics.json): the game's login, a
// chart's start, a save, the rankings, the song list and its files, the achievements by their method; the rest of user.*
// and the player's own assets "user", shop.* "shop", anything else "other".
const OPENDMTQ_CALL_KINDS = [
    'user.loginv2' => 'login', 'game.getpreviewplayinfo' => 'start',
    'game.saveplayresult' => 'save', 'game.saveplayresultfaillog' => 'save',
    'game.getlinetoprankwithlevel' => 'ranking', 'game.getlinescorerangewithlevel' => 'ranking',
    'game.getlinescoremyrankwithlevel' => 'ranking', 'game.getlinescoremyrankwithnext' => 'ranking',
    'game.getlinescoremyrank' => 'ranking', 'game.getlinescorerange' => 'ranking',
    'game.getsonglist' => 'songs', 'game.getsongurl' => 'songs', 'game.getpatternurl' => 'songs', 'game.getownsonglist' => 'songs',
    'game.getfirstresourcesonglist' => 'songs', 'game.getpatternusepointdata' => 'songs', 'game.getadsonglist' => 'songs',
    'game.getownpatternscore' => 'songs',
    'game.getachievementcount' => 'achievements', 'game.getownachievementlist' => 'achievements',
    'game.getuserasset' => 'user', 'game.setslotitem' => 'user', 'game.getgameassetbypuid' => 'user', 'game.getownitemlist' => 'user',
];

/* What monitoring counts the call of $key (odq_method_key()) as: OPENDMTQ_CALL_KINDS, else by its prefix. */
function odq_call_kind(string $key): string
{
    if (isset(OPENDMTQ_CALL_KINDS[$key])) {
        return OPENDMTQ_CALL_KINDS[$key];
    }
    return str_starts_with($key, 'user.') ? 'user' : (str_starts_with($key, 'shop.') ? 'shop' : 'other');
}

/*
 * What came of a call, as monitoring counts it (opendmtq_game_calls_total's outcome): answered (ok); the database too
 * busy, which the client offers to retry (SVC.05099); refused for a ban or a sign-in the server has no note of; any other
 * answer of the game's own error kind (handled: a method this server lacks, a save of no play, no such player); and a
 * fault of the server's (error).
 */
function odq_call_outcome(?array $error, bool $fault): string
{
    if ($fault) {
        return 'error';
    }
    if ($error === null) {
        return 'ok';
    }
    return match ($error['code'] ?? '') {
        'SVC.05099' => 'retry',
        OPENDMTQ_BANNED_CODE => 'refused_ban',
        'SVC.05401' => 'refused_sign_in',
        default => 'handled',
    };
}

/* One call: its handler's result as {result, error}, never an exception. */
function odq_call($method, $params): array
{
    // The request's calls refused for a ban so far: the request counts as refused for it once (monitoring).
    static $banned = false;
    $t0 = hrtime(true);
    $fault = false;
    $handler = odq_methods()[odq_method_key($method)] ?? null;
    // A parameter list that is not a list counts as an empty one: every value then reads as missing.
    $list = is_array($params) ? array_values($params) : [];
    try {
        // A banned player's game gets no further: their sign-in, and any call of theirs, refused, with a notice that says
        // why: a new one at each sign-in, and at any other refused call one unless one is waiting already (the calls of a
        // request are refused together, and say it once), so that the game's error comes with the reason every time.
        $player = $handler ? odq_call_player(odq_method_key($method), $list) : 0;
        if ($player > 0 && odq_ban_of($player) !== null) {
            odq_ban_notice($player, odq_method_key($method) === 'user.loginv2');
            $reply = odq_banned_reply();
            // Monitoring: a banned player's sign-in at the game's door, or their save refused; the request refused for the
            // ban, once.
            if (odq_method_key($method) === 'user.loginv2') {
                OdqMetrics::signin('game', 'banned');
            } elseif (odq_method_key($method) === 'game.saveplayresult') {
                OdqMetrics::save('refused');
            }
            if (!$banned) {
                $banned = true;
                OdqMetrics::refusal('ban');
            }
        } else {
            $reply = $handler ? $handler($list) : odq_unknown_method($method);
        }
    } catch (Throwable $e) {
        // A fault here must not cost the rest of the batch: logged, and answered like an unknown method.
        error_log("opendmtq: $method: " . $e->getMessage());
        // Monitoring: the error written to the log, the database's or the code's.
        odq_count_error($e);
        $reply = odq_unknown_method($method);
        $fault = true;
    }
    $out = $reply instanceof OdqReply ? ['result' => $reply->result, 'error' => $reply->error] : ['result' => $reply, 'error' => null];
    // Monitoring: the call's kind, what came of it and how long it took.
    OdqMetrics::game(odq_call_kind(odq_method_key($method)), odq_call_outcome(is_array($out['error']) ? $out['error'] : null, $fault),
        (hrtime(true) - $t0) / 1e9);
    return $out;
}

/*
 * The whole request: [HTTP status, JSON body]. A bad signature refuses the batch before any call runs. A body that
 * is not a list of calls (empty, not JSON) gets an empty list back.
 */
function odq_rpc(string $body): array
{
    $data = json_decode($body, true);
    // More calls than the game ever sends in one request (its start batch has 14) are no game's: refused whole before any
    // runs, so that one request cannot hold a worker for thousands of calls.
    if (is_array($data) && count($data) > ODQ_MAX_CALLS) {
        OdqMetrics::refusal('too_large');
        return [413, '[]'];
    }
    if (!odq_signature_ok($body, $data)) {
        // Monitoring: the request refused for its signature, and each of its calls with it, by kind (a save among them a
        // save refused).
        OdqMetrics::refusal('signature');
        foreach (is_array($data) ? $data : [] as $call) {
            $key = odq_method_key(is_array($call) ? ($call['method'] ?? null) : null);
            OdqMetrics::game(odq_call_kind($key), 'refused_signature', 0.0);
            if ($key === 'game.saveplayresult') {
                OdqMetrics::save('refused');
            }
        }
        return [403, '[]'];
    }
    // Nothing to do: an empty body, a body that is not JSON, an empty list.
    if (!$data) {
        return [200, '[]'];
    }
    // A single value instead of a list (a number, a text) is one call nobody can answer.
    if (!is_array($data)) {
        return [200, json_encode([['result' => null, 'error' => odq_unknown_method(null)->error, 'id' => null]])];
    }
    $out = [];
    // What the locks, quests and mails keep for one request is read anew for this one (goals.php).
    OdqOnce::forget();
    // Whose game it is, for the calls that do not say (the settings, the charts' prices).
    odq_batch_player($data);
    // By position: a JSON object instead of a list has no call at position 0, 1, ..., and each of its places
    // answers as an unknown call without an id.
    $count = count($data);
    for ($i = 0; $i < $count; $i++) {
        $call = $data[$i] ?? null;
        $id = is_array($call) ? ($call['id'] ?? null) : null;
        $method = is_array($call) ? ($call['method'] ?? null) : null;
        $params = is_array($call) ? ($call['params'] ?? null) : null;
        // The live view follows who is in a song by these very calls (live.php); it never changes a reply.
        odq_live_seen($method, $params);
        $reply = odq_call($method, $params);
        $out[] = ['result' => $reply['result'], 'error' => $reply['error'], 'id' => $id];
    }
    return [200, odq_json_list($out)];
}

/*
 * The replies as the JSON the client reads. A stored text that is no UTF-8 (a player's name in the database of an older
 * server, which bin/setup-db.php writes as UTF-8 at the next start) goes out with U+FFFD in place of each bad byte:
 * json_encode() would otherwise give false, an empty body for every phone whose ranking lists that name. Anything else
 * JSON cannot hold (a number that is not finite) goes out as null or 0 instead of the whole batch, and is logged.
 */
function odq_json_list(array $out): string
{
    // Letters as they are: an escape is twice a Korean letter's size, and a server's locks are said in both languages.
    $json = json_encode($out, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE | JSON_PARTIAL_OUTPUT_ON_ERROR);
    // Said once per batch: what JSON could not hold, for the owner to find in the server's log.
    if (json_last_error() !== JSON_ERROR_NONE) {
        error_log('opendmtq: rpc: part of a reply could not be written as JSON: ' . json_last_error_msg());
    }
    // False only past json_encode()'s nesting limit, which no reply comes near; even then the client gets a list.
    return $json === false ? '[]' : $json;
}

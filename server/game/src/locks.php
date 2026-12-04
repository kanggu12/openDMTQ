<?php
/*
 * The owner's locks (PlayLock): songs, charts and items closed until a condition holds, judged for one player as their game
 * asks (conditions.php), and what is settled for a player by name (PlayerOpen: paid, given, or by the owner's hand). Nothing is
 * worked out ahead of time: a lock the owner changed holds for everybody at their next question.
 *
 * What is closed for a player is not in their songs or items, has a price nobody has (a chart), is not for sale and not worn,
 * and a play on it is not kept. The words that say what opens it go with the settings (goals.php's odq_goal_words()).
 */

require_once __DIR__ . '/goals.php';

/*
 * The locks, "song:187" => ['kind', 'target', 'mode', 'rules', 'keep_played', 'from_at', 'until_at', 'same' => what those have in common whose
 * rules say the same to a player], read once a request.
 */
function odq_locks(): array
{
    return OdqOnce::get('locks', static function (): array {
        $locks = $rules = [];
        // A database that cannot be read locks nothing.
        foreach (odq_owner_set('locks') ? odq_try_rows(odq_db(), 'SELECT kind, target, mode, rules, keep_played, from_at, until_at FROM PlayLock ORDER BY kind, target') ?? [] : [] as $row) {
            $locks[$row['kind'] . ':' . (int)$row['target']] = [
                'kind' => (string)$row['kind'], 'target' => (int)$row['target'], 'mode' => (string)$row['mode'], 'rules' => $rules[$row['rules']] ??= odq_json_row($row['rules']),
                // A song can be bought for a price, so its lock's answer is not a chart's.
                'same' => ($row['kind'] === 'song' ? 'song ' : '') . $row['mode'] . ' ' . $row['rules'],
                'keep_played' => (int)$row['keep_played'], 'from_at' => $row['from_at'] === null ? null : (int)$row['from_at'],
                'until_at' => $row['until_at'] === null ? null : (int)$row['until_at'],
            ];
        }
        return $locks;
    });
}

/*
 * The locks one player meets: the owner's, and for what an admin closed for them by hand where there is none, one that opens by nothing.
 */
function odq_locks_for(int $guid): array
{
    if ($guid <= 0) {
        return odq_locks();
    }
    return OdqOnce::get("locks:$guid", static function () use ($guid): array {
        $locks = odq_locks();
        // With any lock the judge reads all that is settled for them anyway; without one, what was closed is all there is to know.
        $shut = $locks ? array_keys(array_filter(odq_facts_now($guid)->get('open'), static fn (array $settled): bool => $settled[0] === 'closed'))
            : array_map(static fn (array $row): string => $row['kind'] . ':' . (int)$row['target'],
                odq_owner_set('settled') ? odq_try_rows(odq_db(), "SELECT kind, target FROM PlayerOpen WHERE guid = :g AND hand = 'closed'", [':g' => $guid]) ?? [] : []);
        foreach ($shut as $name) {
            [$kind, $target] = explode(':', $name, 2);
            $locks += [$name => ['kind' => $kind, 'target' => (int)$target, 'mode' => 'any', 'rules' => [['type' => 'nobody']], 'same' => "$kind by hand", 'keep_played' => 0,
                                 'from_at' => null, 'until_at' => null]];
        }
        return $locks;
    });
}

/* The names the locks' sentences need: the quests' only when a lock asks for one. */
function odq_lock_names(): array
{
    foreach (odq_locks() as $lock) {
        if (in_array('quest', array_column($lock['rules'], 'type'), true)) {
            return odq_goal_names(true);
        }
    }
    return odq_goal_names();
}

/* What is closed for a player now, "song:187" => odq_lock_judge()'s answer: every lock of theirs judged once a request, the player read once for all. */
function odq_closed(int $guid): array
{
    $closed = [];
    foreach (['chart', 'item', 'song'] as $kind) {
        foreach (odq_closed_of($guid, $kind) as $id => $judged) {
            $closed["$kind:$id"] = $judged;
        }
    }
    return $closed;
}

/* The same of one kind alone, by number ([187 => its judgement, ...]): the items of a player need no song's lock judged, nor what it asks read. */
function odq_closed_of(int $guid, string $kind): array
{
    if ($guid <= 0 || !odq_locks_for($guid)) {
        return [];
    }
    return OdqOnce::get("closed:$guid:$kind", static function () use ($guid, $kind): array {
        $facts = odq_facts_now($guid);
        $charts = odq_song_index()['charts'];
        $closed = [];
        foreach (odq_locks_for($guid) as $lock) {
            $judged = $lock['kind'] === $kind ? odq_lock_judge($lock, $kind, $lock['target'], $facts, $charts) : null;
            if ($judged !== null) {
                $closed[$lock['target']] = $judged;
            }
        }
        return $closed;
    });
}

/* Whether one thing ("song:187") is closed for a player now. Its lock is judged alone, unless all of its kind were for this request. */
function odq_is_closed(int $guid, string $target): bool
{
    $lock = $guid > 0 ? odq_locks_for($guid)[$target] ?? null : null;
    if ($lock === null) {
        return false;
    }
    return OdqOnce::has("closed:$guid:{$lock['kind']}") ? isset(odq_closed_of($guid, $lock['kind'])[$lock['target']])
        : odq_lock_judge($lock, $lock['kind'], $lock['target'], odq_facts_now($guid), odq_song_index()['charts']) !== null;
}

/*
 * What is known of a player and what is closed for them, read anew from here on: after a play ($play: it settled nothing by name), a purchase, a
 * gift. $best: after a play, their best row on its chart as it is now, with 'played' (how many plays of theirs count, all charts together) and
 * 'took' (whether this one does): their other rows are as they were read unless another phone of theirs had a play counted meanwhile.
 */
function odq_forget_player(int $guid, bool $play = false, ?array $best = null): void
{
    $facts = OdqOnce::has("facts:$guid") ? odq_facts_now($guid) : null;
    $known = [];
    if ($play && $facts?->known('open') !== null) {
        $known['open'] = $facts->known('open');
    }
    $bests = $best === null ? null : $facts?->known('bests');
    if ($bests !== null && array_sum($bests['plays']) + (int)$best['took'] === (int)$best['played']) {
        $new = odq_bests_of([$best]);
        $known['bests'] = ['records' => $new['records'] + $bests['records'], 'plays' => $new['plays'] + $bests['plays'], 'clears' => $new['clears'] + $bests['clears']];
    }
    foreach (['song', 'chart', 'item'] as $kind) {
        OdqOnce::forget("closed:$guid:$kind");
    }
    OdqOnce::forget("facts:$guid");
    OdqOnce::forget("achievements:$guid");
    OdqOnce::forget("state:$guid");
    if ($known) {
        OdqOnce::put("facts:$guid", odq_facts($guid, null, $known));
    }
}

/* Whether a player cannot play a chart now: the chart or its song is closed for them. */
function odq_chart_closed(int $guid, int $chart): bool
{
    return odq_is_closed($guid, "chart:$chart") || odq_is_closed($guid, 'song:' . (odq_song_index()['charts'][$chart][0] ?? 0));
}

/* The item a player wears in slot $n of their row, as it was kept: null where it is one that is closed for them now. */
function odq_worn(?array $member, int $n, int $guid)
{
    $item = $member["slot_item$n"] ?? null;
    return odq_intval($item) > 0 && odq_is_closed($guid, 'item:' . odq_intval($item)) ? null : $item;
}

/* What a play of a chart costs by the client's own table (the catalog's point_charts), as odq_chart_prices() has it. */
function odq_own_prices(): array
{
    return OdqOnce::get('own prices', static function (): array {
        $prices = [];
        foreach (odq_catalog()['point_charts'] as $chart) {
            $prices[(int)($chart['pattern_id'] ?? 0)] = ['song_id' => (int)($chart['song_id'] ?? 0), 'point_type' => (int)($chart['point_type'] ?? 0),
                                                         'point_value' => max(0, (int)($chart['point_value'] ?? 0))];
        }
        return $prices;
    });
}

/* What the owner set of it, chart => [MAX POINT, or null for the client's own again; the change's number], read once a request. */
function odq_set_prices(): array
{
    return OdqOnce::get('set prices', static function (): array {
        $set = [];
        foreach (odq_owner_set('prices') ? odq_try_rows(odq_db(), 'SELECT pattern_id, point, changed_at FROM ChartPrice') ?? [] : [] as $row) {
            $set[(int)$row['pattern_id']] = [$row['point'] === null ? null : (int)$row['point'], (int)$row['changed_at']];
        }
        return $set;
    });
}

/*
 * What a play of a chart costs, chart => ['song_id', 'point_type' (1 MAX POINT, 2 Q POINT), 'point_value']: the client's own table,
 * with what the owner set instead (ChartPrice, in MAX POINT; 0 is nothing).
 */
function odq_chart_prices(): array
{
    return OdqOnce::get('chart prices', static function (): array {
        $prices = odq_own_prices();
        foreach (odq_set_prices() as $chart => [$point, ]) {
            if ($point === null) {
                continue;
            }
            $song = odq_song_index()['charts'][$chart][0] ?? 0;
            unset($prices[$chart]);
            // A chart whose song is gone is in no list to have a price.
            if ($song > 0 && $point > 0) {
                $prices[$chart] = ['song_id' => $song, 'point_type' => 1, 'point_value' => $point];
            }
        }
        return $prices;
    });
}

/*
 * The charts' prices go to this request's game (game.getPatternUsePointData): up to which change it has them is kept with its
 * sign-in, as a play costs what that game shows; 1 where the owner had set none. Written once a sign-in and once after a change.
 */
function odq_prices_listed(): void
{
    $newest = max([1, ...array_column(odq_set_prices(), 1)]);
    // The sign-in found for a guarded call beside this one, as the game has one each time; else by the signature as well.
    $access = odq_request_sign_in()['access'] ?? odq_signing_sign_in(odq_batch_player(), ...odq_request_signature());
    $told = $access === null ? null : odq_try_rows(odq_db(), 'SELECT prices_at FROM SignIn WHERE access = :a', [':a' => $access])[0]['prices_at'] ?? null;
    if ($told !== null && (int)$told < $newest) {
        odq_try_run(odq_db(), 'UPDATE SignIn SET prices_at = :n WHERE access = :a', [':n' => $newest, ':a' => $access]);
    }
}

/*
 * What this request's game shows that a play of a chart costs, [1 MAX POINT or 2 Q POINT, how much], or null for nothing: what was
 * told to it last, whatever the owner set since. START carries no price, and the game asks for the prices after a play, not
 * before it. Null too where that is further back than the server keeps: a play takes what was shown, or nothing. A sign-in that never
 * asked for the prices shows none: its plays cost what they cost now.
 */
function odq_chart_cost(int $chart): ?array
{
    $price = odq_chart_prices()[$chart] ?? null;
    [, $changed] = odq_set_prices()[$chart] ?? [null, 0];
    if ($changed > 0) {
        $sign_in = odq_request_sign_in();
        $told = $sign_in === null ? 0 : (int)(odq_try_rows(odq_db(), 'SELECT prices_at FROM SignIn WHERE access = :a', [':a' => $sign_in['access']])[0]['prices_at'] ?? 0);
        if ($told > 0 && $told < $changed) {
            // Before its first change it was the client's own.
            $price = odq_own_prices()[$chart] ?? null;
            foreach (odq_json_row(odq_try_rows(odq_db(), 'SELECT former FROM ChartPrice WHERE pattern_id = :p', [':p' => $chart])[0]['former'] ?? null) as [$from, $point]) {
                if ($from <= $told) {
                    $price = $point === null ? $price : ['point_type' => 1, 'point_value' => $point];
                    break;
                }
            }
        }
    }
    return $price !== null && $price['point_value'] > 0 && in_array($price['point_type'], [1, 2], true) ? [$price['point_type'], $price['point_value']] : null;
}

/* Settles in the caller's transaction that something is open to a player from now on: $how is paid, quest or mail. Closed by an admin's hand it stays so, and this is there for later. */
function odq_open_for(OdqDb $db, int $guid, string $kind, int $target, string $how): void
{
    $db->run("INSERT INTO PlayerOpen (guid, kind, target, state, how, at) VALUES (:g, :k, :t, 'open', :h, :now)
              ON CONFLICT (guid, kind, target) DO UPDATE SET state = excluded.state, how = excluded.how, at = excluded.at",
        [':g' => $guid, ':k' => $kind, ':t' => $target, ':h' => $how, ':now' => time()]);
}

/*
 * A closed song bought from its popup (shop.buyProductByQPoint), for what the popup asked, "1000187:max:5000" (odq_goal_words()):
 * its number, the currency and the amount. All or nothing: where the song does not open for that any more, nothing is taken,
 * and the game has the price of now with the reply, as it asks for its settings in the same request.
 * Null when the product is no such text, else what came of it: 'bought', 'unlimited' (nothing taken while the player's
 * currency has no end), 'refused', 'failed'; with the currency.
 */
function odq_buy_song(int $guid, $product): ?array
{
    // As many digits as a number of the database's has.
    if (!is_string($product) || preg_match('/^(\d{7,9}):(max|q):(\d{1,9})$/D', $product, $asked) !== 1) {
        return null;
    }
    [, $product, $currency, $price] = [0, (int)$asked[1], $asked[2], (int)$asked[3]];
    $song = $product - OPENDMTQ_SONG_PRODUCT;
    if (!odq_is_closed($guid, "song:$song") || odq_account_known($guid) !== true) {
        return ['refused', $currency];
    }
    try {
        $outcome = odq_db()->write("player:$guid", static function (OdqDb $db) use ($guid, $product, $song, $currency, $price): string {
            // Judged behind the player's guard: tapped twice, or the money spent elsewhere meanwhile, takes nothing.
            $now = odq_lock_judge(odq_locks_for($guid)["song:$song"], 'song', $song, odq_facts($guid, $db), odq_song_index()['charts']);
            if ($now === null || !odq_lock_sells($now, $currency, $price)) {
                return 'refused';
            }
            $paid = odq_player_state($guid, $db)['unlimited'] ? 0 : $price;
            odq_state_add($db, $guid, $currency === 'max' ? -$paid : 0, $currency === 'q' ? -$paid : 0, 0);
            odq_open_for($db, $guid, 'song', $song, 'paid');
            // Among their purchases as the shop's are, with no item of its own.
            $db->run('INSERT INTO PlayerPurchase (guid, product_id, item_id, currency, price, paid, at) VALUES (:g, :p, 0, :c, :price, :paid, :now)',
                [':g' => $guid, ':p' => $product, ':c' => $currency, ':price' => $price, ':paid' => $paid, ':now' => time()]);
            return $paid === 0 ? 'unlimited' : 'bought';
        });
    } catch (Throwable $e) {
        error_log('opendmtq: shop: ' . $e->getMessage());
        odq_count_error($e);
        $outcome = 'failed';
    }
    odq_forget_player($guid);
    return [$outcome, $currency];
}

/*
 * After a play (and odq_forget_player()): what it opened, against what was closed before it ($before, odq_closed()'s). What a rule opened is noted for the
 * owner's webhooks (PlayerOpen, "told": it settles nothing), and the player's game gets a notice of all of it: the game shows
 * no name of its own accord. The result screen says a new rank, a new level, the quests and the achievements of the play first, one
 * after another ($bands of them, from five seconds after the save, two and a half each): the notice waits, as it would lie over them.
 * Never in the way of the save, which is kept by then.
 */
function odq_opened_now(int $guid, array $before, int $bands = 0): void
{
    if (!$before) {
        return;
    }
    $opened = array_keys(array_diff_key($before, odq_closed($guid)));
    if (!$opened) {
        return;
    }
    // One lock is often on many songs, and one play opens them all: noted in one statement, a commit in place of one each. One opened by a
    // quest's gift has its row already.
    foreach (array_chunk($opened, 100) as $some) {
        $rows = [];
        $values = [':g' => $guid, ':now' => time()];
        foreach ($some as $n => $target) {
            [$kind, $id] = explode(':', $target, 2);
            $rows[] = "(:g, :k$n, :t$n, 'told', 'rule', :now)";
            $values += [":k$n" => $kind, ":t$n" => (int)$id];
        }
        odq_try_run(odq_db(), 'INSERT OR IGNORE INTO PlayerOpen (guid, kind, target, state, how, at) VALUES ' . implode(', ', $rows), $values);
    }
    // From when, then three by name and how many more.
    odq_notice($guid, 'open:' . ($bands > 0 ? time() + 5 + intdiv(5 * $bands, 2) . ' ' : '') . implode(' ', array_slice($opened, 0, 3)) . (count($opened) > 3 ? ' +' . (count($opened) - 3) : ''));
}

/* What something that can be locked is called, in both languages: a song's title, with a chart its LINE and difficulty, an item's name. */
function odq_target_name(string $kind, int $id): array
{
    $index = odq_song_index();
    if ($kind === 'item') {
        $names = odq_catalog()['names'] ?? [];
        $en = (string)($names['en'][(string)$id] ?? '');
        $ko = (string)($names['ko'][(string)$id] ?? '');
        return ['ko' => $ko !== '' ? $ko : ($en !== '' ? $en : "아이템 $id"), 'en' => $en !== '' ? $en : "Item $id"];
    }
    $book = odq_goal_book();
    [$song, $line, $signature] = $kind === 'chart' ? ($index['charts'][$id] ?? [0, 0, -1]) : [$id, 0, -1];
    $of = trim(($book['lines'][(string)$line] ?? '') . ' ' . ($book['signatures'][(string)$signature] ?? ''));
    return array_map(static fn (string $title): string => trim("$title $of"), odq_goal_name('song', $song, ['songs' => $index['titles']]));
}

/* The notice of what a play opened (odq_opened_now()'s text after "open:", its time passed over), in one language: [title, second line]. */
function odq_opened_words(string $what, string $lang): array
{
    $names = [];
    $more = 0;
    foreach (explode(' ', $what) as $part) {
        if ($part !== '' && $part[0] === '+') {
            $more = (int)substr($part, 1);
        } elseif (preg_match('/^(song|chart|item):(\d+)$/', $part, $m)) {
            $names[] = odq_target_name($m[1], (int)$m[2])[$lang];
        }
    }
    $words = odq_goal_fill(odq_goal_book()['notices'][$more > 0 ? 'open_more' : 'open'], ['names' => implode(', ', $names), 'n' => $more]);
    return explode("\n", $words[$lang], 2) + [1 => ''];
}

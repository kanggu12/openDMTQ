<?php
/*
 * The shop.* methods. Every player owns every song and most items from the start (content.php's catalog), and the
 * patched app removed the screens that would take money. What the shop still sells (the note skins nobody owns at first,
 * an item the owner took from a player, a pack of MAX POINT, a level unlock) is paid for with the currencies the server
 * keeps (player.php): MAX POINT (shop.buyFreeProduct) or Q (shop.buyProductByQPoint), the price the client's own tables
 * give it, nothing while the player's currency is unlimited. A purchase is kept either way: the item is the player's, and
 * PlayerPurchase notes it with what was paid. The game asks for the balance and the items right after (in the same
 * request), and shows them. Every shop call is signed (rpc.php refuses a batch with an unsigned one).
 */

require_once __DIR__ . '/content.php';
require_once __DIR__ . '/game.php';
require_once __DIR__ . '/player.php';

/*
 * shop.buyFreeProduct [guid, productId]: buy with MAX POINT, the game's free currency. The client sends here every
 * purchase whose price is in MAX POINT (a product with a MAX POINT cost: the first kind of a product's price) and sends the
 * others to buyProductByQPoint. A purchase the player cannot pay for is handled without a popup and changes nothing.
 */
function odq_shop_buy_free(array $p)
{
    if (!odq_shop_buy(odq_intval($p[0] ?? null), odq_intval($p[1] ?? null), null)) {
        return odq_error('SVC.05008', 'OpenDMTQ: this purchase is not possible on this server; nothing was bought');
    }
    // What this call answered before purchases were kept: the client reads nothing of it.
    return true;
}

/*
 * shop.buyProductByQPoint [guid, productId, extra]: buy with Q, the game's paid currency: every product without a MAX POINT
 * cost (a pack of MAX POINT, a partner, a level unlock). The client reads nothing of the reply, then asks for the balance
 * and the items; a purchase the player cannot pay for, or of a product the catalog does not have, is handled without a
 * popup and changes nothing.
 */
function odq_shop_buy_with_points(array $p)
{
    // A closed song bought from its popup (locks.php); null for anything that is not one.
    $song = odq_buy_song(odq_intval($p[0] ?? null), odq_intval($p[1] ?? null));
    if ($song !== null) {
        // Monitoring counts it as the shop's purchases are: its currency and what came of it.
        [$outcome, $currency] = $song;
        OdqMetrics::purchase($currency, $outcome);
        return $outcome === 'bought' || $outcome === 'unlimited' ? ['status' => true, 'product_id' => $p[1] ?? null, 'message' => 'SUCCESS']
            : odq_error('SVC.05008', 'OpenDMTQ: this purchase is not possible on this server; nothing was bought');
    }
    if (!odq_shop_buy(odq_intval($p[0] ?? null), odq_intval($p[1] ?? null), $p[2] ?? null)) {
        return odq_error('SVC.05008', 'OpenDMTQ: this purchase is not possible on this server; nothing was bought');
    }
    // The product id comes back as it was sent.
    return ['status' => true, 'product_id' => $p[1] ?? null, 'message' => 'SUCCESS'];
}

/*
 * One purchase, all of it or nothing: the price taken unless the player's currency is unlimited (or it is free), then what
 * the product gives: a pack of MAX POINT its amount (none while unlimited, which leaves the player's own balance as it
 * was), a level unlock the product it unlocks (extra, the product's id when it names none), anything else its item. Noted in PlayerPurchase with what was paid. The currency is the product's, as
 * the client decides it (MAX POINT when it has a MAX POINT cost, else Q), whichever of the two calls it came through: a
 * call sent to the other one takes the same price. False when nothing was bought: no such product, no account, a price
 * the player cannot pay, or a database that did not take it.
 */
function odq_shop_buy(int $guid, int $product_id, $extra): bool
{
    $product = odq_catalog()['products'][(string)$product_id] ?? null;
    // The price in the currency it is in: MAX POINT when the product has a MAX POINT cost, else Q (the client's rule).
    $point = max(0, (int)($product['point'] ?? 0));
    $cash = max(0, (int)($product['cash'] ?? 0));
    $currency = $point > 0 ? 'max' : ($cash > 0 ? 'q' : 'free');
    $price = $point > 0 ? $point : $cash;
    // An item closed for this player is not for sale, whatever a game asks (locks.php).
    if (!is_array($product) || $guid <= 0 || odq_account_known($guid) !== true || odq_is_closed($guid, 'item:' . (int)($product['item'] ?? 0))) {
        // Monitoring counts every purchase asked, by its currency and what came of it.
        OdqMetrics::purchase($currency, 'refused');
        return false;
    }
    try {
        // Behind the player's guard (their currency and items), the whole of it or nothing; run again whole on a deadlock.
        // The work answers what came of it: refused (it has written nothing, so its empty transaction commits as nothing),
        // bought, or taken for nothing while the player's currency is unlimited.
        $outcome = odq_db()->write("player:$guid", function (OdqDb $db) use ($guid, $product, $product_id, $extra, $currency, $price) {
            $state = odq_player_state($guid, $db);
            // What is taken: the price, unless their currency is unlimited; more than they have is no purchase.
            $paid = $state['unlimited'] ? 0 : $price;
            $has = $currency === 'max' ? $state['mpoint'] : ($currency === 'q' ? $state['qpoint'] : 0);
            if ($paid > $has) {
                return 'refused';
            }
            $kind = (string)($product['kind'] ?? '');
            // A partner, note skin or skin the player has already is no purchase (the shop says so itself, as it does
            // for a song they own); an add-on's uses may be bought again. Their items as this transaction reads them.
            if (in_array($kind, ['C', 'N', 'K'], true) && in_array((int)($product['item'] ?? 0), odq_owned_items($guid), true)) {
                return 'refused';
            }
            // A pack of MAX POINT gives its amount when it has a price: the free ones in the tables were the publisher's
            // gifts, which the shop never sells. Nothing while the player's currency is unlimited: nothing is paid then,
            // and their own balance stays as it was (player.php), so a pack never adds to it for free.
            $amount = $kind === 'M' && $price > 0 && !$state['unlimited'] ? max(0, (int)($product['amount'] ?? 0)) : 0;
            // The price out, and a pack's MAX POINT in, in one change.
            odq_state_add($db, $guid, ($currency === 'max' ? -$paid : 0) + $amount, $currency === 'q' ? -$paid : 0, 0);
            $item = (int)($product['item'] ?? 0);
            if ($kind === 'L') {
                // A level unlock: what it unlocks, as the shop names it (the product the player wanted before their level).
                $unlocked = is_numeric($extra) && (int)$extra > 0 ? (int)$extra : $product_id;
                $db->run('INSERT OR IGNORE INTO PlayerUnlock (guid, product_id, at) VALUES (:g, :p, :now)',
                    [':g' => $guid, ':p' => $unlocked, ':now' => time()]);
            } elseif ($kind !== 'M' && $item > 0) {
                // An item: the player's from now on, whether everyone else has it or not.
                odq_item_owned($db, $guid, $item, 'bought');
            }
            // Noted with what was paid; a database that does not take it throws, and nothing of the purchase is kept.
            $db->run('INSERT INTO PlayerPurchase (guid, product_id, item_id, currency, price, paid, at)
                      VALUES (:g, :p, :i, :c, :price, :paid, :now)',
                [':g' => $guid, ':p' => $product_id, ':i' => $item, ':c' => $currency, ':price' => $price, ':paid' => $paid, ':now' => time()]);
            return $paid === 0 && $price > 0 ? 'unlimited' : 'bought';
        });
    } catch (Throwable $e) {
        error_log('opendmtq: shop: ' . $e->getMessage());
        odq_count_error($e);
        $outcome = 'failed';
    }
    // What they can pay for shows in the rest of the request.
    odq_forget_player($guid);
    OdqMetrics::purchase($currency, $outcome);
    return $outcome === 'bought' || $outcome === 'unlimited';
}

/*
 * shop.getPackageInfoByGuid [guid]: the song packages on sale and those bought. None: every song is owned anyway,
 * and the patched app has no package screen.
 */
function odq_shop_packages(array $p)
{
    return ['packageInfo' => [], 'packageInfoCount' => 0, 'purchasedPackageInfo' => [], 'purchasedPackageInfoCount' => 0,
            'packageItemList' => []];
}

/*
 * shop.getProductForUnlock [guid, productId]: the product that opens the next level band, for the unlock screen.
 * From the client's own product tables (catalog.json); without them an empty product of the same shape.
 */
function odq_shop_unlock_product(array $p)
{
    $product = odq_catalog()['unlock_product'];
    if (is_array($product)) {
        return $product;
    }
    return ['product_id' => 80002, 'platform_product_id' => 0, 'store_product_id' => '', 'product_type' => 'I',
            'cost_game_point' => 0, 'cost_game_cash' => 0, 'item_id' => 80002, 'item_name' => '', 'img_url_1' => '',
            'img_url_2' => '', 'summary' => '', 'description' => '', 'repeat_count' => 0, 'item_type' => 'L',
            'limit_minute' => 0, 'status' => 'N', 'buy_level' => 0, 'buy_limit_count' => 0, 'buy_limit_type' => '',
            'reg_date' => '', 'sale_start_date' => '', 'sale_end_date' => '', 'display_order' => 0];
}

/*
 * shop.getOwnItemList [guid]: every item the player owns (player.php's odq_owned_items()): the partners, skins, note skins,
 * MAX POINT packs and level unlocks of the client's tables that everyone has (catalog.json), but those the owner took from
 * them, and what they bought or were given; each with plenty of uses.
 */
function odq_shop_own_items(array $p)
{
    $items = [];
    $closed = odq_closed_of(odq_intval($p[0] ?? null), 'item');
    foreach (odq_owned_items(odq_intval($p[0] ?? null)) as $id) {
        // An item closed for this player is in the shop, with what opens it.
        if (isset($closed[(int)$id])) {
            continue;
        }
        $items[] = ['item_id' => (int)$id, 'own_count' => 99, 'repeat_count' => 999, 'using_yn' => 'Y',
                    'reg_date' => '20170709025007', 'end_date' => ''];
    }
    return $items;
}

/*
 * shop.buyMultiProductByQPoint [guid, products]: songs of the MUSIC SHOP, which the app hides: what is closed opens by its own lock. An
 * app of before still leads there from a closed song, and says "purchased" whatever the answer is: nothing is taken, and the notice
 * of the new app comes over the game.
 */
function odq_shop_songs(array $p)
{
    $guid = odq_intval($p[0] ?? null);
    if ($guid > 0 && odq_app() === 0 && odq_closed_of($guid, 'song') && odq_request_signed_by($guid)) {
        odq_notice($guid, 'app');
    }
    return odq_error('SVC.05008', 'OpenDMTQ: shop.buyMultiProductByQPoint is not available on this server');
}

/*
 * shop.getUnlockedProductList [guid]: the products the player unlocked one by one with a level unlock (an item their level
 * did not reach yet, which the shop then sells them), as numbers: the list the client keeps them in.
 */
function odq_shop_unlocked(array $p)
{
    $ids = [];
    // A database that cannot be read gives none.
    foreach (odq_try_rows(odq_db(), 'SELECT product_id FROM PlayerUnlock WHERE guid = :g ORDER BY product_id', [':g' => odq_intval($p[0] ?? null)]) ?? [] as $row) {
        $ids[] = (int)$row['product_id'];
    }
    // An item the server closes says the server's words alone: without the client's own level lock over them (locks.php).
    $closed = odq_closed_of(odq_intval($p[0] ?? null), 'item');
    // Every product of such an item: the tables have one for each store, and the shop shows its own store's.
    foreach ($closed === [] ? [] : odq_catalog()['products'] as $id => $product) {
        if (isset($closed[(int)($product['item'] ?? 0)])) {
            $ids[] = (int)$id;
        }
    }
    // One the player unlocked and the server closes is in it once.
    return array_values(array_unique($ids));
}

/*
 * shop.upgradeInGameItem [guid, itemType, itemLevel]: raise an in-game item's level. Every item is at its highest
 * level already (game.getUserAsset), so the client has nothing to raise; the reply has neither result nor error.
 */
function odq_shop_upgrade_item(array $p)
{
    return new OdqReply(null, null);
}

/*
 * shop.useCoupon [guid, code]: this server has no coupons, so every code is invalid. With error_Invalid true the
 * game shows its own "Invalid Coupon Code" popup. The capital I in error_Invalid is the client's.
 */
function odq_shop_use_coupon(array $p)
{
    return [
        // Nothing was given.
        'is_rewarded' => false,
        'reward_type' => '',
        'reward_value' => 0,
        // Only one of the three errors may be set; the client checks them in this order.
        'error_Invalid' => true,
        'error_limited' => false,
        'error_expired' => false,
    ];
}

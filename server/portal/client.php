<?php
/* What the PC client (the launcher, client/opendmtq_client) asks the site, as JSON:

     GET  client.php?about    whether this is an OpenDMTQ server, its name and address, and the sign-in services that serve
                              the PC client (no sign-in)
     POST client.php?signin   an account's ID and password (user, password): the site's sign-in cookie, as the sign-in
                              page gives a browser, which the launcher keeps instead of the password; 403 {"error":
                              "banned", ...} for a banned player's account, 403 {"error": "off"} for an account switched
                              off on the Accounts page (both said only after the right password). An ID that is no
                              account's goes to the directories that serve the PC client: 403 {"error": "off" or
                              "not_allowed", "why", "name"} for a person of one who may not sign in, 401 {"error":
                              "wrong", "why": "person_stopped", "name"} for one whom one more wrong password would lock
                              there, 503 {"error": "provider_down", "name"} while it does not answer
     POST client.php?sso      code, verifier: the same cookie for a sign-in through a service's own page, which the
                              launcher opened in the browser (from 0.13.0)
     GET  client.php?app      the app on offer for this address, to download from /apk (signed in)
     POST client.php?link     a one-time link that signs a browser in to the same account and opens the player's page
                              (My page on the site): {"url", "page", "expires"} (signed in)
     GET  client.php?records  the account's player's latest plays and best records, each with its place on the chart
                              and the keyboard's mark, as the player's page lists them (signed in)
     POST client.php?claim    device: the PC's game player linked to the account, at the launcher's first PLAY, when
                              the account has no player and that player no account (client_claim): {"linked", "now",
                              "player"} or {"linked": false, "why"} (signed in; from 0.11.3)

   The app itself comes from /apk with the cookie, as a phone's browser gets it. */
require __DIR__ . '/lib.php';
// The link of an account to the PC's player and the player's records: a library of their own, which the site's tests load
// too.
require __DIR__ . '/client_lib.php';
// An ID and a password checked, and the sign-in services.
require_once __DIR__ . '/signin_lib.php';

/* One answer as JSON with its status, and the end. Never kept by a cache: each says how things stand now. */
function answer(int $status, array $body): void
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($body, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    exit;
}

/* Signed in as $account: the cookie, as the sign-in page gives it, and its end. $more: what else the answer has. */
function client_signed_in(string $account, array $more = []): void
{
    dl_sign_in($account);
    answer(200, ['account' => $account, 'expires' => time() + DL_DAYS * 86400] + $more);
}

/* Why nobody is signed in (password_sign_in()'s answer, or one of its form), as the launcher knows it, and the end. $count:
   whether the figures have it still to be counted. */
function client_refused(array $in, bool $count = false): void
{
    if ($count) {
        OdqMetrics::signin('launcher', $in['came']);
    }
    $way = $in['way'];
    if ($in['ban'] !== null) {
        // With the owner's reason and the end when there is one (Unix time, or null).
        answer(403, ['error' => 'banned', 'reason' => $in['ban']['reason'], 'until' => $in['ban']['until']]);
    }
    // A directory's person: which directory, and why in one of the sign-in module's names for a person's own reasons.
    $named = $way !== null ? ['why' => (string)$way['why'], 'name' => (string)$way['name']] : [];
    switch ($in['came']) {
        case 'down':
            // This server's own trouble, or a directory's that did not answer.
            answer(503, $way !== null ? ['error' => 'provider_down', 'name' => (string)$way['name']] : ['error' => 'down']);
            // no break: answer() ends the request.
        case 'throttled':
            $minutes = $way !== null ? max(1, (int)($way['minutes'] ?? 30)) : 10;
            header('Retry-After: ' . $minutes * 60);
            answer(429, ['error' => 'throttled', 'minutes' => $minutes]);
            // no break
        case 'off':
            answer(403, ['error' => 'off'] + $named);
            // no break
        case 'not_allowed':
        case 'refused':
            answer(403, ['error' => 'not_allowed'] + $named);
    }
    // (Of a person whose directory would lock them after one more, why too: they sign in somewhere else first.)
    answer(401, ['error' => 'wrong'] + (($named['why'] ?? '') === 'person_stopped' ? $named : []));
}

// A browser's request from another site (it says so) is no launcher's: nobody's browser gets signed in from elsewhere.
// The same rule as the sign-in page's (auth.php).
if (from_another_site()) {
    // Refused before any work (the server's figures count it).
    OdqMetrics::refusal('cross_site');
    answer(403, ['error' => 'cross-site']);
}

if (isset($_GET['about'])) {
    $m = apk_manifest();
    // The app is there for this address, and the builder has not given up on it.
    $app = $m && $m['host'] === public_host() && !build_failed();
    answer(200, ['opendmtq' => server_version()[0], 'name' => server_name(), 'address' => public_host(), 'app' => (bool)$app,
        'providers' => array_map(fn($w) => ['id' => $w['id'], 'name' => $w['name'], 'preset' => $w['preset'], 'kind' => $w['kind']], sign_in_ways('launcher'))]);
}

if (isset($_GET['signin'])) {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        answer(405, ['error' => 'post']);
    }
    $user = trim((string)($_POST['user'] ?? ''));
    $password = (string)($_POST['password'] ?? '');
    // As the sign-in page does it: the same limit, the same accounts and directories, the same ban, the same cookie.
    $in = password_sign_in($user, $password, 'launcher');
    if ($in['account'] !== '') {
        client_signed_in($in['account'], $in['way'] !== null ? ['provider' => $in['way']['name']] : []);
    }
    client_refused($in);
}

if (isset($_GET['sso'])) {
    // The code the browser brought the launcher, and the secret half of the pair it was asked for with: whoever saw the code
    // on its way cannot use it.
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        answer(405, ['error' => 'post']);
    }
    if (!site_sign_in_works()) {
        OdqMetrics::signin('launcher', 'down');
        answer(503, ['error' => 'down']);
    }
    $kept = client_code_take((string)($_POST['code'] ?? ''), (string)($_POST['verifier'] ?? ''));
    $row = $kept !== null ? site_account((string)$kept['account']) : null;
    if ($row === null) {
        // Used, run out, another's, or an account that went in this minute.
        OdqMetrics::signin('launcher', 'wrong');
        answer(400, ['error' => 'code']);
    }
    if ($row['off']) {
        client_refused(['came' => 'off', 'ban' => null, 'way' => null], true);
    }
    $ban = site_ban($row);
    if ($ban !== null) {
        client_refused(['came' => 'banned', 'ban' => $ban, 'way' => null], true);
    }
    OdqMetrics::signin('launcher', 'ok');
    client_signed_in((string)$row['name'], ['provider' => sign_in_name((string)$kept['provider'])]);
}

if (isset($_GET['app'])) {
    if (!dl_signed_in()) {
        answer(403, ['error' => 'signin']);
    }
    $m = apk_manifest();
    if (!$m) {
        answer(build_failed() ? 503 : 404, ['error' => build_failed() ? 'failed' : 'none']);
    }
    // Built for another address: it cannot reach this server (the builder is making the one for this address).
    if ($m['host'] !== public_host()) {
        answer(build_failed() ? 503 : 409, ['error' => build_failed() ? 'failed' : 'stale']);
    }
    answer(200, ['file' => basename((string)$m['file']), 'sha256' => (string)($m['sha256'] ?? ''), 'size' => (int)($m['size'] ?? 0),
        'built_at' => (string)($m['built_at'] ?? ''), 'label' => (string)($m['label'] ?? app_name()), 'package' => (string)($m['package'] ?? ''),
        'address' => public_host()]);
}

if (isset($_GET['link'])) {
    // A link is a sign-in: asked for with a POST, as client.php?signin is.
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        answer(405, ['error' => 'post']);
    }
    $who = site_user();
    if ($who === null) {
        answer(403, ['error' => 'signin']);
    }
    // MY PAGE, the account's own page: its game player's profile, plays and records when the account is linked to one,
    // and the account's settings in any case (the owner's account, linked to no player, included).
    $page = '/opendmtq/me.php';
    $token = once_issue($who, $page);
    if ($token === null) {
        answer(503, ['error' => 'down']);
    }
    answer(200, ['url' => '/opendmtq/login.php?once=' . $token, 'page' => $page, 'expires' => time() + ONCE_LIFE]);
}

if (isset($_GET['records'])) {
    $who = site_user();
    if ($who === null) {
        answer(403, ['error' => 'signin']);
    }
    $me = site_me();
    $db = db();
    // An account linked to no game player has no records of its own to show: said so, with nothing in the lists.
    $figures = ($me !== null && $db) ? player_figures($db, $me) : null;
    if ($me === null || !$figures) {
        answer(200, ['account' => $who, 'player' => null, 'recent' => [], 'best' => []]);
    }
    answer(200, ['account' => $who, 'player' => ['id' => $me, 'name' => (string)$figures['name'], 'rank' => $figures['rank'],
        'total' => (int)$figures['total'], 'charts' => (int)$figures['charts']], 'page' => '/opendmtq/player.php?id=' . $me]
        + client_records($db, $me));
}

if (isset($_GET['claim'])) {
    // A link is a change: asked for with a POST, as client.php?signin is.
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        answer(405, ['error' => 'post']);
    }
    $who = site_user();
    if ($who === null) {
        answer(403, ['error' => 'signin']);
    }
    $claimed = client_claim($who, (string)($_POST['device'] ?? ''));
    if ($claimed === null) {
        answer(503, ['error' => 'down']);
    }
    answer(200, $claimed);
}

answer(404, ['error' => 'unknown']);

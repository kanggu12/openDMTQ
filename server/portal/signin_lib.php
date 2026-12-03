<?php
/* Signing in at the site's doors, the sign-in page (login.php) and the PC client's (client.php): an ID and a password checked
   at the accounts here and then at the owner's directories (password_sign_in), and the sign-in services on the page: the
   buttons under its form, the line that says whose ID and password work in it as well, and what a sign-in through a
   directory says when it does not go through. The services are the owner's, set up on the admin pages' Sign-in page; a
   sign-in on a service's own page is theirs and the admin service's (/opendmtq/sso/). Loaded after lib.php; never a page of
   its own (server/apache/site.conf). */

// A service's mark by what it is, in the pages' own letters (no service's logo): the Sign-in page's marks (PRESETS in
// tools/opendmtq_tools/admin/signin_page.py).
const WAY_MARKS = ['keycloak' => 'K', 'entra' => 'E', 'google' => 'G', 'authentik' => 'A', 'adfs' => 'FS', 'okta' => 'O', 'oidc' => 'ID'];

// The words for a reason or an outcome of a sign-in through a directory (the sign-in module's names): a person's own
// sign-in's, never one of the directory's setup.
const WAY_WORDS = ['person_off' => 'signin.way_person_off', 'person_expired' => 'signin.way_person_expired', 'person_locked' => 'signin.way_person_locked',
    'password_expired' => 'signin.way_password_expired', 'rules_refuse' => 'signin.way_rules_refuse',
    'no_account' => 'signin.way_no_account', 'no_free_id' => 'signin.way_no_free_id', 'account_off' => 'signin.off',
    'person_tries' => 'signin.way_person_tries', 'person_stopped' => 'signin.way_person_stopped', 'down' => 'signin.way_down', 'not_allowed' => 'signin.way_rules_refuse',
    'off' => 'signin.off', 'refused' => 'signin.way_refused'];

// How long the admin service may take for its answer, in seconds: it gives the directories three.
const WAY_SECONDS = 4;

/* The services that sign people in at a door ('site' or 'launcher'), in the owner's order: [['id', 'kind' ('oidc' or 'ldap'),
   'name', 'preset']...]. None until the owner adds one, and none while the database cannot say: the accounts' own sign-in is
   then as it is without services. Read once a request. */
function sign_in_ways(string $door = 'site'): array
{
    static $rows = null;
    if ($rows === null) {
        $rows = [];
        try {
            // (off is 2 for one the owner never turned on.) No secret is among what is read.
            $rows = site_db()?->rows('SELECT id, kind, name, doors, settings FROM IdentityProvider WHERE off = 0 ORDER BY position, id') ?? [];
        } catch (OdqDbError $e) {
            site_db_error('the site cannot read its sign-in services', $e);
        }
    }
    $ways = [];
    foreach ($rows as $row) {
        if (in_array($door, (array)json_decode((string)$row['doors'], true), true)) {
            // What it was set up as, for its mark; its kind where it does not say.
            $settings = json_decode((string)$row['settings'], true);
            $ways[] = ['id' => (string)$row['id'], 'kind' => (string)$row['kind'], 'name' => (string)$row['name'],
                       'preset' => (string)($settings['preset'] ?? '') ?: (string)$row['kind']];
        }
    }
    return $ways;
}

/* The name of a service by its id, '' for one that is gone. */
function sign_in_name(string $id): string
{
    try {
        return (string)(site_db()?->value('SELECT name FROM IdentityProvider WHERE id = :id', [':id' => $id]) ?? '');
    } catch (OdqDbError $e) {
        return '';
    }
}

/* Whether a directory is asked for a typed ID that no account's own password signed in: one serves the door, the ID is not the
   owner's, and no account here has a password of its own under it, or that account is linked to a person of a directory. The
   admin service holds to the same rule; this look saves the question. */
function directory_asked(string $user, string $door): bool
{
    $owner = site_owner();
    if (!in_array('ldap', array_column(sign_in_ways($door), 'kind'), true) || ($owner !== null && strcasecmp($owner['name'], $user) === 0)) {
        return false;
    }
    $row = site_account($user);
    // An account made at a first sign-in through a service has no password here ("external:" in its place).
    if ($row === null || strpos((string)$row['pass'], 'external:') === 0) {
        return true;
    }
    foreach (account_ways((string)$row['name']) as $way) {
        if ($way['kind'] === 'ldap') {
            return true;
        }
    }
    return false;
}

/* The services an account signs in with, in the owner's order: [['name' (the service's), 'kind', 'as' (who they are there)]...];
   those switched off are left out. */
function account_ways(string $name): array
{
    try {
        $rows = site_db()?->rows('SELECT p.name, p.kind, l.name AS person FROM IdentityLink l JOIN IdentityProvider p ON p.id = l.provider '
            . 'WHERE l.account = :a AND p.off = 0 ORDER BY p.position, p.id', [':a' => $name]) ?? [];
    } catch (OdqDbError $e) {
        site_db_error('the site cannot read how an account signs in', $e);
        return [];
    }
    return array_map(fn($r) => ['name' => (string)$r['name'], 'kind' => (string)$r['kind'], 'as' => (string)$r['person']], $rows);
}

/* A question the directories answer, asked through the admin service (they are its to reach): $what is its name there ('check',
   'known'), $body its JSON. The answer, null where that service gives none in time. The question is signed with the server's
   internal key, its name and its body's digest among what is signed: another part of the network can neither ask nor use one
   again with other words. */
function directories_asked(string $what, string $body): ?array
{
    $at = (string)(getenv('ADMIN_URL', true) ?: getenv('ADMIN_URL'));
    $key = $at === '' ? '' : OdqMetrics::internalKey();
    if ($key === '') {
        // A server without its key or that service asks nobody.
        return null;
    }
    $t = time();
    $ctx = stream_context_create(['http' => ['method' => 'POST', 'timeout' => WAY_SECONDS, 'ignore_errors' => true, 'follow_location' => 0, 'content' => $body,
        'header' => "Content-Type: application/json\r\nConnection: close\r\nX-OpenDMTQ-Internal: $t:"
            . hash_hmac('sha256', "sso-$what:$t:" . hash('sha256', $body), $key)]]);
    $text = @file_get_contents(rtrim($at, '/') . "/opendmtq/sso/$what", false, $ctx);
    // The answer's status is the first of the headers the request leaves behind.
    $status = preg_match('#^HTTP/\S+\s+(\d{3})#', $http_response_header[0] ?? '', $m) ? (int)$m[1] : 0;
    if ($status === 403) {
        // Its signature was refused: the one thing that is the owner's to put right.
        error_log('opendmtq: the admin service refused a sign-in check: the two parts of the server have another clock or another database');
        OdqMetrics::error('exception');
    }
    $answer = $status === 200 ? json_decode((string)$text, true) : null;
    return is_array($answer) ? $answer : null;
}

/* An ID and a password asked at the directories that serve a door: ['outcome', 'why', 'name' (the directory's), 'account',
   'counts' (whether the try stays counted as a wrong one), ...]. Without an answer, as a directory that does not answer,
   without a name. */
function directory_sign_in(string $user, string $password, string $door): array
{
    // No answer: whoever typed it may have an account of this server's under that ID, whose password was wrong then.
    $row = site_account($user);
    $none = ['outcome' => 'down', 'why' => '', 'name' => '', 'account' => '', 'counts' => $row !== null && strpos((string)$row['pass'], 'external:') !== 0];
    $body = json_encode(['login' => $user, 'password' => $password, 'door' => $door, 'address' => (string)($_SERVER['REMOTE_ADDR'] ?? '')],
        JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
    if ($body === false) {
        // Bytes that are no text are nobody's ID or password.
        return ['outcome' => 'wrong', 'counts' => true] + $none;
    }
    $answer = directories_asked('check', $body);
    return is_string($answer['outcome'] ?? null) ? $answer + $none : $none;
}

/* Whether a directory in use knows a new ID as somebody else's than $account's, whose person it would keep out: they sign in
   with that ID, and their account gets it. No directory, or none that answers in time, knows nobody. */
function directory_knows(string $new, string $account): bool
{
    if (!in_array('ldap', array_merge(...array_map(fn($door) => array_column(sign_in_ways($door), 'kind'), ['site', 'launcher', 'admin'])), true)) {
        return false;
    }
    return (directories_asked('known', (string)json_encode(['login' => $new, 'account' => $account], JSON_UNESCAPED_SLASHES))['known'] ?? false) === true;
}

/* An ID and a password at one of the site's doors (the sign-in page, the PC client), from the limit on wrong ones to the ban:
   ['came' => what came of it, as the figures name it, 'account' => who is signed in with it ('' for nobody), 'ban' => a banned
   player's, 'way' => a directory's answer where one was asked]. It signs nobody in by itself. */
function password_sign_in(string $user, string $password, string $door): array
{
    $end = function (string $came, array $more = []) use ($door): array {
        // Each sign-in counted at its door by what came of it (opendmtq_signins_total).
        OdqMetrics::signin($door, $came);
        return $more + ['came' => $came, 'account' => '', 'ban' => null, 'way' => null];
    };
    if (!site_sign_in_works()) {
        // Nothing to check the password against: the server's trouble, said as such, and not counted as a guess.
        return $end('down');
    }
    // Counted before the password is compared, so a burst of guesses cannot pass the limit together; for the account
    // typed, whose admin rights put it under a limit for the whole server too.
    $attempt = dl_attempt_begin($user);
    if ($attempt === null) {
        return $end('throttled');
    }
    $row = site_password_row($user, $password);
    // No account's here: a directory's person's, perhaps.
    $way = $row === null && directory_asked($user, $door) ? directory_sign_in($user, $password, $door) : null;
    if ($way !== null && $way['outcome'] === 'ok') {
        $row = site_account($way['account']);
    }
    if ($row === null) {
        if ($way !== null && empty($way['counts'])) {
            // The right password of someone who may not sign in, or nobody there to look at it: no guess.
            dl_attempt_succeeded($attempt);
        } else {
            // The attempt stays counted as a failure. Slow down guessing.
            sleep(1);
        }
        $came = $way !== null && $way['outcome'] !== 'ok' ? $way['outcome'] : 'wrong';
        return $end(($way['why'] ?? '') === 'person_tries' ? 'throttled' : $came, ['way' => $way]);
    }
    // A right password is not a failure.
    dl_attempt_succeeded($attempt);
    if ($row['off']) {
        // An account switched off on the Accounts page: no sign-in, said in its own words to whoever knows the password
        // alone (a wrong one is told only that it is wrong).
        return $end('off');
    }
    // A banned player's account: no sign-in, with the owner's reason.
    $ban = site_ban($row);
    return $ban !== null ? $end('banned', ['ban' => $ban]) : $end('ok', ['account' => (string)$row['name'], 'way' => $way]);
}

/* Where a browser goes once it is signed out: by the sign-out address of the sign-in services, where one of them is set to sign
   people out there too (it knows which one this browser came in with, and comes back); else straight home. */
function signed_out_to(): string
{
    try {
        foreach (site_db()?->rows("SELECT settings FROM IdentityProvider WHERE off = 0 AND kind = 'oidc'") ?? [] as $row) {
            if (!empty(json_decode((string)$row['settings'], true)['sign_out_there'])) {
                return '/opendmtq/sso/out?door=site';
            }
        }
    } catch (OdqDbError $e) {
        // Signed out here all the same.
        site_db_error('the site cannot read its sign-in services', $e);
    }
    return '/opendmtq/';
}

/* Whose ID and password work in the form beside this server's own, as a sentence after the form's lead ('' for nobody's). */
function directories_line(array $ways): string
{
    $names = array_column(array_filter($ways, fn($w) => $w['kind'] === 'ldap'), 'name');
    return $names ? ' ' . t('signin.ldap_too', ['names' => implode(', ', $names)]) : '';
}

/* The other ways to sign in, under the form ('' where there are none): up to three, each in a sentence of its own; from
   four on, by their names alone, two side by side, under the words they share. $next: the page the sign-in is on the way to. */
function other_ways(array $ways, string $next): string
{
    $ways = array_values(array_filter($ways, fn($w) => $w['kind'] === 'oidc'));
    if (!$ways) {
        return '';
    }
    $many = count($ways) > 3;
    $out = '<p class="or-rule" id="ways-of">' . t($many ? 'signin.others' : 'signin.or') . '</p>'
        . '<ul class="ways' . ($many ? ' many" aria-labelledby="ways-of' : '') . '">';
    foreach ($ways as $w) {
        $mark = WAY_MARKS[$w['preset']] ?? WAY_MARKS['oidc'];
        $out .= '<li><a class="way-button" href="/opendmtq/sso/start?provider=' . h(rawurlencode($w['id'])) . '&amp;door=site&amp;next=' . h(rawurlencode($next)) . '">'
            . '<span class="way-mark' . (strlen($mark) > 1 ? ' n' . strlen($mark) : '') . '" aria-hidden="true">' . $mark . '</span>'
            . '<span class="way-name">' . ($many ? h($w['name']) : t('signin.with', ['name' => $w['name']])) . '</span></a></li>';
    }
    return $out . '</ul>';
}

/* What a person is told of a sign-in through a directory that did not go through, from its answer (directory_sign_in) and the
   ID they typed. A wrong ID or password is said as always. */
function way_words(array $answer, string $typed): string
{
    $key = WAY_WORDS[$answer['why'] ?? ''] ?? WAY_WORDS[$answer['outcome'] ?? ''] ?? 'signin.wrong';
    $name = (string)($answer['name'] ?? '');
    if ($name === '') {
        // Nothing was asked by name: the server's own part that asks did not answer.
        $key = ['signin.way_down' => 'signin.way_down_all'][$key] ?? $key;
    }
    return t($key, ['name' => $name, 'who' => $typed, 'minutes' => max(2, (int)($answer['minutes'] ?? 30))]);
}

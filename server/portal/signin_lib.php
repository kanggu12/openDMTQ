<?php
/* The sign-in services on the site's sign-in page (login.php): the buttons under its form, the line that says whose ID and
   password work in it as well, and what a sign-in through a directory says when it does not go through. The services are
   the owner's, set up on the admin pages' Sign-in page; the sign-in itself is theirs and the admin service's
   (/opendmtq/sso/). Loaded by login.php after lib.php; never a page of its own (server/apache/site.conf). */

// A service's mark by what it is, in the pages' own letters (no service's logo): the Sign-in page's marks (PRESETS in
// tools/opendmtq_tools/admin/signin_page.py).
const WAY_MARKS = ['keycloak' => 'K', 'entra' => 'E', 'google' => 'G', 'authentik' => 'A', 'adfs' => 'FS', 'okta' => 'O', 'oidc' => 'ID'];

// The words for a reason or an outcome of a sign-in through a directory (the sign-in module's names): a person's own
// sign-in's, never one of the directory's setup.
const WAY_WORDS = ['person_off' => 'signin.way_person_off', 'person_locked' => 'signin.way_person_locked',
    'password_expired' => 'signin.way_password_expired', 'rules_refuse' => 'signin.way_rules_refuse',
    'no_account' => 'signin.way_no_account', 'no_free_id' => 'signin.way_no_free_id', 'account_off' => 'signin.off',
    'down' => 'signin.way_down', 'not_allowed' => 'signin.way_rules_refuse', 'off' => 'signin.off'];

/* The services that sign people in on the site, in the owner's order: [['id', 'kind' ('oidc' or 'ldap'), 'name', 'preset']...].
   None until the owner adds one. */
function sign_in_ways(): array
{
    return [];
}

/* An ID and password that are no account's of this server, asked at the directories that serve the site: what came of it
   (['outcome', 'why', 'name' (the directory's), 'account']); null where no directory serves it. */
function directory_sign_in(string $user, string $password): ?array
{
    return null;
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

/* What a person is told of a sign-in through a directory that did not go through, from the admin service's answer
   (['outcome', 'why', 'name' (the directory's), 'account']) and the ID they typed. A wrong ID or password is said as always. */
function way_words(array $answer, string $typed): string
{
    $key = WAY_WORDS[$answer['why'] ?? ''] ?? WAY_WORDS[$answer['outcome'] ?? ''] ?? 'signin.wrong';
    return t($key, ['name' => (string)($answer['name'] ?? ''), 'who' => $typed]);
}

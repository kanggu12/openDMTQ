<?php
/* The site's sign-in services for tests/signin/pages.sh, in place of the owner's: which ones serve the site by the moment the
   browser asks for (its cookie "stand"), and what a directory answers by the ID typed. Loaded by the copy of signin_lib.php
   the run makes, whose two functions that read them ask these. */

function stand_ways(): array
{
    $ko = lang() === 'ko';
    $all = ['keycloak' => ['oidc', 'Keycloak', 'keycloak'], 'entra' => ['oidc', 'Microsoft Entra ID', 'entra'], 'google' => ['oidc', 'Google', 'google'],
        'authentik' => ['oidc', 'Authentik', 'authentik'], 'okta' => ['oidc', 'Okta', 'okta'], 'adfs' => ['oidc', 'AD FS', 'adfs'],
        'school' => ['oidc', $ko ? '학교 계정' : 'School account', 'oidc'], 'ad' => ['ldap', 'Active Directory', 'ad']];
    $moments = ['one' => ['keycloak'], 'trio' => ['keycloak', 'google', 'school', 'ad'], 'ldap' => ['ad'],
        'seven' => ['keycloak', 'entra', 'google', 'authentik', 'okta', 'adfs', 'school']];
    return array_map(fn($id) => ['id' => $id, 'kind' => $all[$id][0], 'name' => $all[$id][1], 'preset' => $all[$id][2]],
        $moments[$_COOKIE['stand'] ?? ''] ?? []);
}

function stand_answer(string $user): ?array
{
    // Every refusal looked at comes from the run's one address: login.php's attempt does not count toward the limit, which
    // would say "Too many failed sign-ins" in place of the words looked at.
    dl_attempt_succeeded($GLOBALS['attempt']);
    // The IDs that are refused, each for its reason; any other is a wrong password.
    $why = ['seoyeon' => 'rules_refuse', 'dohyun.lee' => 'person_locked', 'jiho' => 'down', 'haneul.kim' => 'no_account'][$user] ?? 'password_wrong';
    return ['outcome' => $why === 'down' ? 'down' : 'refused', 'why' => $why, 'name' => 'Active Directory', 'account' => ''];
}

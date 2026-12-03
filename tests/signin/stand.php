<?php
/* The players' site at a moment, for tests/signin/pages.sh: ?m=<moment> keeps that moment's sign-in services in the site's
   database in place of the ones there, and goes on to the sign-in page. Put beside the site's own pages by the run, which reads
   them as it reads any; who may sign in with a directory's is answered by tests/signin/stand.py. */
require __DIR__ . '/lib.php';

$ko = lang() === 'ko';
// Each service: its kind, its name, what it was set up as.
$all = ['keycloak' => ['oidc', 'Keycloak', 'keycloak'], 'entra' => ['oidc', 'Microsoft Entra ID', 'entra'], 'google' => ['oidc', 'Google', 'google'],
    'authentik' => ['oidc', 'Authentik', 'authentik'], 'okta' => ['oidc', 'Okta', 'okta'], 'adfs' => ['oidc', 'AD FS', 'adfs'],
    'school' => ['oidc', $ko ? '학교 계정' : 'School account', 'oidc'], 'ad' => ['ldap', 'Active Directory', 'ad']];
$moments = ['one' => ['keycloak'], 'trio' => ['keycloak', 'google', 'school', 'ad'], 'ldap' => ['ad'],
    'seven' => ['keycloak', 'entra', 'google', 'authentik', 'okta', 'adfs', 'school']];

$db = site_db();
$db->run('DELETE FROM IdentityProvider', []);
$db->run('DELETE FROM IdentityLink', []);
foreach ($moments[$_GET['m'] ?? ''] ?? [] as $at => $id) {
    [$kind, $name, $preset] = $all[$id];
    $db->run('INSERT INTO IdentityProvider (id, kind, name, position, off, doors, settings, secrets, make_accounts, rules, made_at, changed_at) '
        . 'VALUES (:id, :kind, :name, :at, 0, :doors, :settings, :none, 1, :none, :now, :now)',
        [':id' => $id, ':kind' => $kind, ':name' => $name, ':at' => $at, ':doors' => '["site","launcher"]', ':settings' => json_encode(['preset' => $preset]),
         ':none' => '{}', ':now' => time()]);
}
// The account MY PAGE is looked at with: one made at its first sign-in, or one with a password here too ("both").
$db->run("DELETE FROM SiteUser WHERE name = 'minseo'", []);
if (in_array($_GET['m'] ?? '', ['one', 'trio'], true)) {
    $db->run("INSERT INTO SiteUser (name, pass, note, admin, created_at, signed_in_at) VALUES ('minseo', :pass, '', 0, :made, :now)",
        [':pass' => $_GET['m'] === 'one' ? 'external:none' : 'pbkdf2_sha256$120000$00$' . str_repeat('0', 64), ':made' => time() - 12 * 86400, ':now' => time() - 720]);
    $db->run("INSERT INTO IdentityLink (provider, subject, account, name, made_at) VALUES ('keycloak', 'id-minseo', 'minseo', 'minseo', :now)", [':now' => time()]);
    if (!empty($_GET['in'])) {
        dl_sign_in('minseo');
    }
}
header('Location: ' . (empty($_GET['in']) ? '/opendmtq/login.php' : '/opendmtq/me.php?tab=account'), true, 303);

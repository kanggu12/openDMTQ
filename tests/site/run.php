<?php
/*
 * The site's tests on the database tests/site/run.sh names (OPENDMTQ_TEST_DATABASE_URL, as tests/data/run.sh sets it; none:
 * SQLite alone), each part in a PHP process of its own:
 *
 *   PAGE-300  the site's lists (tests/site/lists.php on tests/site/seed.php's rows) on this database are SQLite's, list for
 *             list, value for value and type for type
 *   PAGE-301  with OPENDMTQ_SITE_BEFORE (an earlier release's checkout): this site's lists on SQLite are that release's
 *   PAGE-302  the lists leave no PHP warning
 *   PAGE-303  what the lists must get right, by hand: a second phone's row counted once, the check account and a row with
 *             no guid never listed, a tie to the older account, a forged score capped, a best without a grade counted as
 *             SQLite counts it, the banned player never on air, an account found in any letter case
 *   PAGE-310 and on: the site's changes on this database (tests/site/changes.php)
 *
 * Usage: php tests/site/run.php     (exit status 1 when any check failed)
 */

// The checks' lines and counts, as the data layer's tests print them.
require_once __DIR__ . '/../data/php/lib.php';

/* Runs one PHP file of these tests with $env added to this process's environment: its standard output (its errors go to
   this process's, so that a fatal error shows). */
function site_run(string $file, array $env): string
{
    $pipes = [];
    // $env's values win over this process's own.
    $p = proc_open([PHP_BINARY, __DIR__ . "/$file"], [1 => ['pipe', 'w']], $pipes, null, $env + getenv());
    $out = stream_get_contents($pipes[1]);
    proc_close($p);
    return $out;
}

/* Fresh folders for one run of the site (its state folder, its run folder, the admin pages' overlay): no run sees
   another's files, kept boards among them. */
function site_folders(string $name): array
{
    $base = odq_test_dir() . "/$name";
    foreach (['state', 'run', 'custom'] as $f) {
        @mkdir("$base/$f", 0777, true);
    }
    return ['OPENDMTQ_STATE' => "$base/state", 'OPENDMTQ_RUN' => "$base/run", 'OPENDMTQ_CUSTOM' => "$base/custom"];
}

/* Seeds the database of $env (DATABASE_URL and the rest), unless $seed is false (the same rows read again), and returns
   the site's lists on it, decoded (null when the run printed no JSON: its errors are above). Every seed of this run holds
   the same times (OPENDMTQ_SITE_NOW). */
function site_lists(array $env, string $name, bool $seed = true): ?array
{
    static $now = null;
    $now ??= (string)time();
    $env += ['OPENDMTQ_SITE_NOW' => $now];
    $seeded = $seed ? site_run('seed.php', $env) : 'seeded before';
    if (!str_starts_with($seeded, 'seeded ')) {
        echo $seeded;
        return null;
    }
    $json = site_run('lists.php', $env + site_folders($name));
    $lists = json_decode($json, true);
    if (!is_array($lists)) {
        echo $json;
    }
    return is_array($lists) ? $lists : null;
}

$dialect = odq_test_dialect();
// SQLite first: the lists every other database's are held to.
$file = odq_test_dir() . '/site.db3';
$sqlite = site_lists(['DATABASE_URL' => "sqlite:$file", 'OPENDMTQ_DB' => $file], 'sqlite');
check('PAGE-300 the site lists its rows on SQLite', $sqlite !== null && $sqlite['database'] === true);
$sqlite ??= [];

if (odq_test_network()) {
    // The same rows on this database, the same lists.
    $env = ['DATABASE_URL' => (string)getenv('OPENDMTQ_TEST_DATABASE_URL')];
    if (getenv('OPENDMTQ_TEST_DATABASE_PASSWORD')) {
        $env['DATABASE_PASSWORD'] = (string)getenv('OPENDMTQ_TEST_DATABASE_PASSWORD');
    }
    $here = site_lists($env, 'network') ?? [];
    check('PAGE-300 the site lists its rows here', ($here['database'] ?? false) === true);
    foreach ($sqlite as $key => $want) {
        check_same("PAGE-300 $key as on SQLite", $want, $here[$key] ?? null);
    }
    check_same('PAGE-302 the lists warned about nothing', [], $here['warnings'] ?? ['no run']);
} else {
    check_same('PAGE-302 the lists warned about nothing', [], $sqlite['warnings'] ?? ['no run']);
}

// An earlier release's site on the same SQLite rows, when its checkout is named: the same lists.
$before = getenv('OPENDMTQ_SITE_BEFORE');
if ($before && !odq_test_network()) {
    // The very rows the lists above were read from (no second seed).
    $then = site_lists(['DATABASE_URL' => "sqlite:$file", 'OPENDMTQ_DB' => $file, 'OPENDMTQ_SITE_TREE' => $before], 'before', false) ?? [];
    check('PAGE-301 the release before lists the rows', ($then['database'] ?? false) === true);
    foreach ($sqlite as $key => $want) {
        // What that release lists at all (a list this one added, the PC client's from its own library, it has not).
        if ($key !== 'warnings' && array_key_exists($key, $then)) {
            check_same("PAGE-301 $key as the release before", $then[$key], $want);
        }
    }
}

// What the lists must get right whatever the database, on SQLite's lists (each backend's are held to them above).
$players = array_column($sqlite['players'] ?? [], null, 'id');
check_same('PAGE-303 a second phone counts once, with its player\'s own row\'s name', 'Sena', $players[1]['name'] ?? null);
check('PAGE-303 the check account and a row without a guid are no players', !isset($players[9]) && !isset($players[10]));
check_same('PAGE-303 players with an account, the check account aside', 8, $sqlite['player_count'] ?? null);
// Player 3 and player 11 tie on 1,100,000: the older account first.
$order = array_column($sqlite['players'] ?? [], 'id');
check('PAGE-303 a tie goes to the older account', array_search(3, $order, true) !== false
    && array_search(3, $order, true) < array_search(11, $order, true));
check_same('PAGE-303 a forged score counts as the most the game shows', 2147483647 + 500000, $players[4]['total'] ?? null);
check_same('PAGE-303 a best without a grade is counted as no S, as SQLite counts it', 1, $players[4]['s_count'] ?? null);
check_same('PAGE-303 the banned player is never on air', [1 => true, 2 => true], $sqlite['live_on_air'] ?? null);
check_same('PAGE-303 an account in other letters is the same account', $sqlite['site_account Ann'] ?? 'none', $sqlite['site_account ANN'] ?? null);
check_same('PAGE-303 admin rights that a sign-in service gave: over, and not yet', [0, 1],
    [(int)($sqlite['site_account gina']['admin'] ?? -1), (int)($sqlite['site_account hugo']['admin'] ?? -1)]);
check('PAGE-303 a second phone\'s device id finds its player', ($sqlite['live_player dev-8']['guid'] ?? null) === 1);

// The site's changes, on this database (its rows seeded again by them): SQLite's own file, else the server under test.
$target = odq_test_network() ? ['DATABASE_URL' => (string)getenv('OPENDMTQ_TEST_DATABASE_URL')]
    + (getenv('OPENDMTQ_TEST_DATABASE_PASSWORD') ? ['DATABASE_PASSWORD' => (string)getenv('OPENDMTQ_TEST_DATABASE_PASSWORD')] : [])
    : ['DATABASE_URL' => 'sqlite:' . odq_test_dir() . '/changes.db3', 'OPENDMTQ_DB' => odq_test_dir() . '/changes.db3'];
$changes = site_run('changes.php', $target + site_folders('changes') + ['OPENDMTQ_SITE_NOW' => (string)time()]);
echo $changes;
// A run that died before its last line (a fatal error) is a failure of its own.
check('PAGE-310 the changes ran to their end', str_contains($changes, 'PHP warned about nothing'));
finish();

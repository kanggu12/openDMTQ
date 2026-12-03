<?php
/*
 * MON-001 to MON-015: the PHP metrics without Apache: the registry (every figure with its type and its labels' fixed
 * lists), a request's line, the fold (exact under writers at once, a crash's leftovers, a cut line, a key
 * the registry does not take), the text (the shared fixture both languages write alike, OpenMetrics), Apache's log lines,
 * the routes, who may read the figures (the shared table), API tokens, METRICS off, the settings' sources, the numbers'
 * form, the fold of a log past 1 MB, the internal key and its signature, another part's figures merged, and a whole scrape.
 *
 * Usage: php tests/metrics/php/unit.php
 */

require __DIR__ . '/lib.php';

$run = fresh_run('unit');
$r = OdqMetrics::registry();

// MON-001: every figure the server gives, with its type: a change of the registry is a change here too.
$listed = ['opendmtq_build_info' => 'gauge', 'opendmtq_uptime_seconds' => 'gauge', 'opendmtq_http_requests_total' => 'counter',
    'opendmtq_http_request_duration_seconds' => 'histogram', 'opendmtq_http_response_bytes_total' => 'counter',
    'opendmtq_game_calls_total' => 'counter', 'opendmtq_game_call_duration_seconds' => 'histogram', 'opendmtq_signins_total' => 'counter',
    'opendmtq_saves_total' => 'counter', 'opendmtq_purchases_total' => 'counter', 'opendmtq_refusals_total' => 'counter',
    'opendmtq_errors_total' => 'counter', 'opendmtq_players_signed_in' => 'gauge', 'opendmtq_players_in_song' => 'gauge',
    'opendmtq_broadcasts_on_air' => 'gauge', 'opendmtq_players' => 'gauge', 'opendmtq_db_queries_total' => 'counter',
    'opendmtq_db_query_duration_seconds' => 'histogram', 'opendmtq_db_transactions_total' => 'counter',
    'opendmtq_db_retries_total' => 'counter', 'opendmtq_db_errors_total' => 'counter',
    'opendmtq_db_connect_duration_seconds' => 'histogram', 'opendmtq_db_up' => 'gauge', 'opendmtq_db_size_bytes' => 'gauge',
    'opendmtq_db_schema_version' => 'gauge', 'opendmtq_cache_requests_total' => 'counter', 'opendmtq_cache_up' => 'gauge',
    'opendmtq_cache_memory_bytes' => 'gauge', 'opendmtq_cache_keys' => 'gauge', 'opendmtq_webhook_messages' => 'gauge',
    'opendmtq_webhook_sends_total' => 'counter', 'opendmtq_builds_total' => 'counter', 'opendmtq_build_duration_seconds' => 'histogram',
    'opendmtq_build_last_success_timestamp_seconds' => 'gauge', 'opendmtq_backup_last_timestamp_seconds' => 'gauge',
    'opendmtq_backup_last_size_bytes' => 'gauge', 'opendmtq_backups_total' => 'counter', 'opendmtq_data_size_bytes' => 'gauge',
    'opendmtq_data_free_bytes' => 'gauge', 'opendmtq_live_uploads_total' => 'counter', 'opendmtq_live_upload_bytes_total' => 'counter',
    'opendmtq_jobs_running' => 'gauge', 'opendmtq_lease_held' => 'gauge'];
$types = array_column($r['metrics'], 'type', 'name');
check_same('MON-001 the registry is the listed figures with their types', $listed, array_intersect_key($types, $listed));
check_same('MON-001 and no more', count($listed), count($types));
$codes = array_filter(array_column($r['metrics'], 'code'));
check_same('MON-001 each line code names one figure', count($codes), count(array_unique($codes)));
foreach (['h', 'hd', 'hb', 'g', 'gd', 'si', 'sv', 'pu', 'rf', 'er', 'q', 'qd', 'tx', 'rt', 'de', 'cd', 'c', 'lu', 'lb'] as $code) {
    check("MON-001 the code $code the PHP side writes is the registry's", isset($r['byCode'][$code]));
}
check_same('MON-001 the requests\' bounds are the registry\'s', $r['buckets']['request'], OdqMetrics::REQUEST_BOUNDS);
check_same('MON-001 the database\'s bounds are the registry\'s', $r['buckets']['database'], OdqMetrics::DATABASE_BOUNDS);
// No label is a player's, an account's, a device's or an address's: by its name, and by its values (fixed lists, or
// the version and status patterns).
$personal = [];
foreach ($r['metrics'] as $m) {
    foreach ($m['labels'] as [$name, $spec]) {
        $values = is_string($spec) ? $r['labels'][$spec] : $spec;
        if (in_array($name, ['guid', 'player', 'nickname', 'address', 'ip', 'udid', 'device', 'token', 'account', 'user', 'id'], true)
            || (is_string($values) && !in_array($spec, ['code', 'version'], true))) {
            $personal[] = "{$m['name']}:$name";
        }
    }
}
check('MON-001 every label a fixed list (or a status or a version), none a person\'s', !$personal, implode(', ', $personal));

// MON-002: a request's observations, its one line, every key one the registry takes.
OdqMetrics::start('game');
OdqMetrics::game('save', 'ok', 0.012);
OdqMetrics::game('save', 'ok', 0.02);
OdqMetrics::signin('platform', 'ok');
OdqMetrics::save('record');
OdqMetrics::purchase('max', 'bought');
OdqMetrics::refusal('signature');
OdqMetrics::error('database');
OdqMetrics::liveUpload('stored', 1000);
OdqMetrics::cache('get', 'hit');
OdqMetrics::db('query', ['kind' => 'read', 'ms' => 0.5]);
OdqMetrics::db('query', ['kind' => 'write', 'ms' => 3.0]);
OdqMetrics::db('connect', ['ms' => 2.0]);
OdqMetrics::db('transaction', ['guard' => 'player', 'outcome' => 'committed']);
OdqMetrics::db('transaction', ['guard' => 'something-new', 'outcome' => 'committed']);
OdqMetrics::db('retry', ['why' => 'deadlock']);
OdqMetrics::db('error', ['kind' => 'busy']);
// A PHP warning that reaches the log is counted (and still goes where it went: here, the test's own handler).
trigger_error('a made-up warning of the test', E_USER_NOTICE);
array_pop($GLOBALS['odq_complaints']);
OdqMetrics::flush();
$logs = glob("$run/metrics/*.log") ?: [];
$line = $logs ? (string)file_get_contents($logs[0]) : '';
check('MON-002 one line in the process\'s own log', count($logs) === 1 && substr_count($line, "\n") === 1
    && basename($logs[0]) === getmypid() . '.log', json_encode($logs));
$keys = array_map(fn($p) => explode('=', $p)[0], explode(' ', trim($line)));
check('MON-002 every key of it one the registry takes', $keys && !array_filter($keys, fn($k) => !OdqMetrics::validKey($k)),
    implode(' ', array_filter($keys, fn($k) => !OdqMetrics::validKey($k))));
$totals = OdqMetrics::fold();
$want = ['g|save|ok' => 2, 'gd|save|b2' => 2, 'gd|save|s' => 32000, 'si|platform|ok' => 1, 'sv|record' => 1,
    'pu|max|bought' => 1, 'rf|signature' => 1, 'er|game|database' => 1, 'er|game|php' => 1, 'lu|stored' => 1, 'lb' => 1000,
    'c|game|get|hit' => 1, 'q|game|read' => 1, 'q|game|write' => 1, 'qd|game|read|b0' => 1, 'qd|game|write|b2' => 1,
    'qd|game|read|s' => 500, 'qd|game|write|s' => 3000, 'cd|game|b1' => 1, 'cd|game|s' => 2000,
    'tx|game|player|committed' => 1, 'tx|game|other|committed' => 1, 'rt|game|deadlock' => 1, 'de|game|other' => 1];
check_same_map('MON-002 the fold gives what the request observed', $want, $totals);
check_same('MON-002 nothing is left to fold', [], glob("$run/metrics/*.{log,fold}", GLOB_BRACE) ?: []);

// MON-003: eight processes appending at once while the parent folds: every line counted once, nothing torn.
$run = fresh_run('fold');
$writer = "$run/writer.php";
file_put_contents($writer, '<?php require "' . ODQ_REPO . '/server/game/src/data/metrics.php"; OdqMetrics::useRun($argv[1]);'
    . 'for ($i = 0; $i < 2000; $i++) { OdqMetrics::append(["h|game|rpc|POST|200" => 1, "hd|game|rpc|b0" => 1,'
    . ' "hd|game|rpc|s" => 100, "g|save|ok" => 1]); }');
$procs = [];
for ($i = 0; $i < 8; $i++) {
    $procs[] = proc_open([PHP_BINARY, $writer, $run], [], $pipes);
}
$folds = 0;
while (array_filter($procs, fn($p) => proc_get_status($p)['running'])) {
    OdqMetrics::fold();
    $folds++;
    usleep(2000);
}
array_map('proc_close', $procs);
$totals = OdqMetrics::fold();
check_same_map('MON-003 16,000 lines from 8 processes at once, folded ' . $folds . ' times meanwhile, each counted once',
    ['g|save|ok' => 16000, 'h|game|rpc|POST|200' => 16000, 'hd|game|rpc|b0' => 16000, 'hd|game|rpc|s' => 1600000], $totals);
// A fold that crashed after writing its base left its moved file: deleted, not counted again.
$base = unserialize(file_get_contents("$run/metrics/base.ser"));
$base['done'] = ['999.cafe0001.fold'];
file_put_contents("$run/metrics/base.ser", serialize($base));
file_put_contents("$run/metrics/999.cafe0001.fold", "g|save|ok=5\n");
// A line cut short by a process killed while it wrote, and keys the registry does not take.
file_put_contents("$run/metrics/998.log", "g|save|ok=1\ng|save|ok=1 h|game|rpc|POST|200=");
file_put_contents("$run/metrics/997.log", "g|save|Kim=1 si|site|ok=1 zz|x=4 h|game|rpc|POST|999=1 er|game|php=1x\n");
$totals = OdqMetrics::fold();
check_same('MON-003 a crash\'s leftover deleted, not counted twice; a cut line left out', 16001, $totals['g|save|ok']);
check_same('MON-003 a label value outside its list, an unknown code, a bad status and a bad number never counted',
    [false, 1], [isset($totals['g|save|Kim']) || isset($totals['zz|x']) || isset($totals['h|game|rpc|POST|999'])
        || isset($totals['er|game|php']), $totals['si|site|ok'] ?? 0]);
check_same('MON-003 the files never pile up', ['base.lock', 'base.ser', 'started'],
    array_values(array_diff(scandir("$run/metrics"), ['.', '..'])));

// MON-004: the text of the shared fixture, as Python writes it too (tools/tests/test_metrics.py).
$fx = json_decode(file_get_contents(ODQ_REPO . '/tests/metrics/render.json'), true);
$totals = [];
foreach ($fx['counters'] as [$name, $values, $n]) {
    $totals[implode('|', array_merge([$r['byName'][$name]['code']], $values))] = $n;
}
foreach ($fx['histograms'] as [$name, $values, $counts, $us]) {
    $code = implode('|', array_merge([$r['byName'][$name]['code']], $values));
    foreach ($counts as $i => $n) {
        if ($n > 0) {
            $totals["$code|b$i"] = $n;
        }
    }
    $totals["$code|s"] = $us;
}
$gauges = [];
foreach ($fx['gauges'] as [$name, $values, $v]) {
    $gauges[$name][] = [$values, $v];
}
$text = OdqMetrics::render($totals, $gauges);
$samples = array_values(array_filter(explode("\n", trim($text)), fn($l) => $l !== '' && $l[0] !== '#'));
check_same('MON-004 the shared fixture\'s sample lines, as both languages write them', $fx['expect'], $samples);
$typeLines = array_values(array_filter(explode("\n", $text), fn($l) => str_starts_with($l, '# TYPE ')));
check_same('MON-004 one TYPE line a family, in the registry\'s order', array_map(fn($m) => "# TYPE {$m['name']} {$m['type']}",
    $r['metrics']), $typeLines);
check_same('MON-004 one HELP line a family', count($r['metrics']), count(array_filter(explode("\n", $text), fn($l) => str_starts_with($l, '# HELP '))));
$open = OdqMetrics::render($totals, $gauges, [], true);
check('MON-004 OpenMetrics: a counter\'s family without _total, its samples with it, # EOF at the end',
    str_contains($open, "# TYPE opendmtq_http_requests counter\n") && str_contains($open, 'opendmtq_http_requests_total{')
    && str_ends_with($open, "# EOF\n"));
$odd = OdqMetrics::render([], ['opendmtq_build_info' => [[['0.12.0', 'game', 'sqlite', "8\"3\\x", ''], 1]]]);
check('MON-004 a label value\'s quote and backslash escaped', str_contains($odd, 'php="8\\"3\\\\x"'), $odd);

// MON-005: Apache's log lines: route, method, status, time and bytes; what the admin service counts left out.
$sums = [];
foreach (["200\t1234\t5000\tGET\t-\ttext/html; charset=utf-8\t-\t/opendmtq/index.php",
          "200\t300\t20000\tGET\tapplication/x-httpd-php\tapplication/json\t-\t/opendmtq/live.php",
          "200\t5000000\t250000\tGET\t-\taudio/ogg\t-\t/DMQ/Songs/1/a.ogg",
          "302\t0\t1000\tPOST\tproxy-server\ttext/html\t-\t/opendmtq/admin/login",
          "404\t0\t800\tFOO\t-\ttext/html\t-\t/nothing",
          "200\t77\t9000\tPOST\tapplication/x-httpd-php\tapplication/json\t1\t/DMQ/rpc",
          "-\t0\t1\tGET\t-\t-\t-\t/x",
          "not a line of this format"] as $l) {
    OdqMetrics::logLine($sums, $l);
}
check_same_map('MON-005 Apache\'s lines summed by part, route, method and status, the admin service\'s left out, a request PHP counted itself its bytes only', [
    'h|assets|songs_file|GET|200' => 1, 'h|site|other|other|404' => 1, 'h|site|site_json|GET|200' => 1, 'h|site|site_page|GET|200' => 1,
    'hb|assets|songs_file' => 5000000, 'hb|site|site_json' => 300, 'hb|site|site_page' => 1234, 'hb|game|rpc' => 77,
    'hd|assets|songs_file|b5' => 1, 'hd|assets|songs_file|s' => 250000, 'hd|site|other|b0' => 1, 'hd|site|other|s' => 800,
    'hd|site|site_json|b2' => 1, 'hd|site|site_json|s' => 20000, 'hd|site|site_page|b0' => 1, 'hd|site|site_page|s' => 5000], $sums);

// MON-006: the routes: a fixed list, by path alone (never anything of the request itself).
$routes = ['/DMQ/rpc' => ['game', 'rpc'], '/DMQ/rpc.php/x' => ['game', 'rpc'], '/api/accounts/v3/global/login_dmq' => ['game', 'platform_login'],
    '/accounts/v3/global/login_dmq' => ['game', 'platform_login'], '/api/apps/1' => ['game', 'platform'], '/members' => ['game', 'platform'],
    '/product/x' => ['game', 'platform'], '/inspection/status.json' => ['game', 'inspection'], '/score/' => ['game', 'score'],
    '/djmaxQ/x' => ['game', 'score'], '/DMQ/Songs/1/x' => ['assets', 'songs_file'], '/DMQ/Patterns/1/x' => ['assets', 'patterns_file'],
    '/patch/phone_new/x' => ['assets', 'patch_file'], '/viewImg/x.png' => ['assets', 'viewimg_file'], '/static/x' => ['assets', 'static_file'],
    '/live/state' => ['live', 'live_state'], '/live/upload' => ['live', 'live_upload'], '/live/end.php' => ['live', 'live_end'],
    '/opendmtq/live-media.php/x/y.ts' => ['live', 'live_media'], '/opendmtq/metrics' => ['site', 'metrics'],
    '/opendmtq/health.php' => ['site', 'health'], '/opendmtq/ready' => ['site', 'ready'], '/opendmtq/client.php' => ['site', 'client'],
    '/apk' => ['site', 'apk'], '/windows' => ['site', 'windows'], '/updates/a.zip' => ['site', 'updates'], '/thumbs/1.webp' => ['site', 'thumbs'],
    '/ca.crt' => ['site', 'ca'], '/opendmtq/' => ['site', 'site_page'], '/opendmtq/ranking.php' => ['site', 'site_page'],
    '/opendmtq/admin/players' => ['admin', 'admin_page'], '/admin' => ['admin', 'admin_page'], '/opendmtq/api/v1/status' => ['admin', 'api'],
    '/opendmtq/sso/start' => ['admin', 'sso'], '/opendmtq/style.css' => ['site', 'other'], '/' => ['site', 'other'],
    '/opendmtq/player.php/Kim' => ['site', 'other'], '/wp-login.php' => ['site', 'other']];
$wrong = [];
foreach ($routes as $path => $want) {
    if (OdqMetrics::classify($path) !== $want) {
        $wrong[] = "$path: " . json_encode(OdqMetrics::classify($path));
    }
}
check('MON-006 every path to its part and route', !$wrong, implode('; ', $wrong));
$all = array_unique(array_map(fn($w) => $w[1], $routes));
check('MON-006 every route of the list is one a path gives (but json, sso\'s door)', !array_diff(array_diff($r['labels']['route'],
    ['site_json']), $all), json_encode(array_values(array_diff($r['labels']['route'], $all))));

// MON-007: who may read the figures, the table both languages run.
$acc = json_decode(file_get_contents(ODQ_REPO . '/tests/metrics/access.json'), true);
foreach ($acc['cases'] as $n => $c) {
    $headers = $c['headers'] ?? [];
    if (isset($c['token'])) {
        $headers['Authorization'] = 'Bearer odq_' . ($c['token'] === 'good' ? 'aaaaaaaaaaaa' : 'bbbbbbbbbbbb') . '_' . str_repeat('x', 43);
    }
    $got = OdqMetrics::allowed($c['from'], server_of($c['addr'], $headers), fn($t) => str_starts_with($t, 'odq_aaaaaaaaaaaa_'));
    check_same("MON-007 case $n ({$c['about']})", $c['expect'], [$got[0], $got[0] ? 200 : $got[1]]);
}

// MON-008: an API token reads the figures while it works, as the API's own rule says (admin/tokens.py).
$run = fresh_run('tokens');
$db = fresh_db($run);
$tok = fn(string $id) => "odq_{$id}_" . str_repeat('A', 43);
$put = function (string $id, string $scope, string $admin, int $owner, ?int $since) use ($db, $tok) {
    $db->run('INSERT INTO ApiToken (id, name, scope, hash, admin, owner, admin_since, created_at) VALUES (:i, :n, :s, :h, :a, :o, :since, 1)',
        [':i' => $id, ':n' => "made-up $id", ':s' => $scope, ':h' => hash('sha256', $tok($id)), ':a' => $admin, ':o' => $owner, ':since' => $since]);
};
$db->run("INSERT INTO SiteUser (name, pass, admin, created_at, off) VALUES ('ann', 'x', 1, 1000, 0)");
$db->run("INSERT INTO SiteUser (name, pass, admin, created_at, off) VALUES ('bob', 'x', 1, 1000, 1)");
$db->run("INSERT INTO SiteUser (name, pass, admin, created_at, off) VALUES ('cid', 'x', 0, 1000, 0)");
$put('000000000001', 'metrics', 'ann', 0, 1000);
$put('000000000002', 'read', 'ann', 0, 1000);
$put('000000000003', 'write', 'ann', 0, 1000);
$put('000000000004', 'metrics', 'bob', 0, 1000);
$put('000000000005', 'metrics', 'cid', 0, 1000);
$put('000000000006', 'metrics', 'ann', 0, 999);
$put('000000000007', 'other', 'ann', 0, 1000);
$put('000000000008', 'metrics', 'owner', 1, null);
$db->run("INSERT INTO SiteUser (name, pass, admin, created_at, off, admin_by, admin_until) VALUES ('dan', 'x', 1, 1000, 0, 'a-service', :t)", [':t' => time() - 1]);
$db->run("INSERT INTO SiteUser (name, pass, admin, created_at, off, admin_by, admin_until) VALUES ('eli', 'x', 1, 1000, 0, 'a-service', :t)", [':t' => time() + 3600]);
$put('000000000009', 'metrics', 'dan', 0, 1000);
$put('00000000000a', 'metrics', 'eli', 0, 1000);
check_same('MON-008 admin rights that a sign-in service gave: over, and not yet',
    [false, true], [OdqMetrics::tokenWorks($tok('000000000009'), $db), OdqMetrics::tokenWorks($tok('00000000000a'), $db)]);
check_same('MON-008 an account\'s token of the metrics, read and write scopes works',
    [true, true, true], [OdqMetrics::tokenWorks($tok('000000000001'), $db), OdqMetrics::tokenWorks($tok('000000000002'), $db),
        OdqMetrics::tokenWorks($tok('000000000003'), $db)]);
check_same('MON-008 not an account switched off, without admin rights, made again, nor another scope',
    [false, false, false, false], [OdqMetrics::tokenWorks($tok('000000000004'), $db), OdqMetrics::tokenWorks($tok('000000000005'), $db),
        OdqMetrics::tokenWorks($tok('000000000006'), $db), OdqMetrics::tokenWorks($tok('000000000007'), $db)]);
check_same('MON-008 the owner\'s token while the owner\'s account has a password', false, OdqMetrics::tokenWorks($tok('000000000008'), $db));
$db->run("INSERT INTO ServerKey (name, secret, made_at) VALUES ('owner', :s, 1)", [':s' => json_encode(['name' => 'owner', 'pass' => 'made-up-hash'])]);
check_same('MON-008 and works once it has one', true, OdqMetrics::tokenWorks($tok('000000000008'), $db));
check_same('MON-008 a wrong secret, an unknown id, no token\'s form', [false, false, false],
    [OdqMetrics::tokenWorks('odq_000000000001_' . str_repeat('B', 43), $db), OdqMetrics::tokenWorks($tok('0000000000ff'), $db),
        OdqMetrics::tokenWorks('Bearer x', $db)]);

// MON-009 and MON-010: METRICS where the pages keep it, the environment's first; off writes nothing and answers 404.
putenv('METRICS');
putenv('METRICS_FROM');
check_same('MON-010 nothing set: the defaults', ['on', 'lan'], [OdqMetrics::setting('METRICS', 'on'), OdqMetrics::setting('METRICS_FROM', 'lan')]);
$db->run('INSERT INTO ServerState (name, value, changed_at) VALUES (:n, :v, 1)', [':n' => 'METRICS_FROM', ':v' => json_encode('token')]);
check_same('MON-010 the pages\' value (ServerState)', 'token', OdqMetrics::setting('METRICS_FROM', 'lan'));
putenv('METRICS_FROM=local');
check_same('MON-010 the environment beats it', 'local', OdqMetrics::setting('METRICS_FROM', 'lan'));
putenv('METRICS_FROM');
// MON-065: an asset replica asks no database for it (it has none): its environment or the default; and a command line's
// look at a SQLite file that is not there makes none.
putenv('ROLE=assets');
check_same('MON-065 an asset replica: the default, not the pages\' value', 'lan', OdqMetrics::setting('METRICS_FROM', 'lan'));
putenv('ROLE');
$keep = getenv('OPENDMTQ_DB');
$missing = sys_get_temp_dir() . '/odq-metrics-none-' . getmypid() . '.db3';
$url = getenv('DATABASE_URL');
putenv('DATABASE_URL');
putenv("OPENDMTQ_DB=$missing");
check_same('MON-065 no SQLite file: the default', 'lan', OdqMetrics::setting('METRICS_FROM', 'lan'));
check('MON-065 and no file made by the look', !is_file($missing));
@unlink($missing);
putenv($keep === false ? 'OPENDMTQ_DB' : "OPENDMTQ_DB=$keep");
if ($url !== false) {
    putenv("DATABASE_URL=$url");
}
$db->run('INSERT INTO ServerState (name, value, changed_at) VALUES (:n, :v, 1)', [':n' => 'METRICS', ':v' => json_encode('off')]);
[$status] = OdqMetrics::scrape(server_of('127.0.0.1'));
check_same('MON-009 off on the pages: 404', 404, $status);
check('MON-009 and the marker every request looks at is written', is_file("$run/metrics/off") && OdqMetrics::off());
OdqMetrics::start('site');
OdqMetrics::save('stored');
OdqMetrics::flush();
check_same('MON-009 while off a request writes nothing', [], glob("$run/metrics/*.log") ?: []);
$db->run("UPDATE ServerState SET value = :v WHERE name = 'METRICS'", [':v' => json_encode('on')]);
$db->run("DELETE FROM ServerState WHERE name = 'METRICS_FROM'");
[$status] = OdqMetrics::scrape(server_of('127.0.0.1'));
check('MON-009 on again: the scrape answers and takes the marker away', $status === 200 && !is_file("$run/metrics/off"), (string)$status);
putenv('METRICS=off');
check('MON-009 METRICS=off in the environment: off at once', OdqMetrics::off());
[$status] = OdqMetrics::scrape(server_of('127.0.0.1'));
check_same('MON-009 and the scrape answers 404', 404, $status);
putenv('METRICS');
@unlink("$run/metrics/off");

// MON-011: numbers in one form, the fixture both languages run.
foreach ($fx['numbers'] as [$n, $want]) {
    check_same('MON-011 ' . var_export($n, true) . ' written as ' . $want, $want, OdqMetrics::number($n));
}

// MON-012: a request whose own log passed 1 MB folds it, unless another fold runs then (it never waits).
$run = fresh_run('big');
$lock = fopen("$run/metrics/base.lock", 'c');
flock($lock, LOCK_EX);
$line = ['h|game|rpc|POST|200' => 1, 'hd|game|rpc|b0' => 1, 'hd|game|rpc|s' => 123456, 'g|save|ok' => 1];
while (OdqMetrics::append($line) <= OdqMetrics::FOLD_BYTES) {
}
OdqMetrics::start('game');
OdqMetrics::save('stored');
OdqMetrics::flush();
check('MON-012 with the fold taken by another, the request does not wait and leaves its log', count(glob("$run/metrics/*.log") ?: []) === 1);
flock($lock, LOCK_UN);
fclose($lock);
OdqMetrics::save('stored');
OdqMetrics::flush();
check('MON-012 with the fold free, the request past 1 MB folds its log', glob("$run/metrics/*.log") === [] && is_file("$run/metrics/base.ser"));

// MON-013: the internal key, made once and read back by every part; its signature as the admin service checks it.
$run = fresh_run('key');
$db = fresh_db($run);
$k1 = OdqMetrics::internalKey($db);
$k2 = OdqMetrics::internalKey($db);
check('MON-013 the internal key is made once and read back', preg_match('/^[0-9a-f]{64}$/', $k1) === 1 && $k1 === $k2);
check_same('MON-013 the signature both languages make of one key and time', '587c0efd41d477c74e4760beabadee0a56d3a3674ed90d1143f5b378266a3713',
    hash_hmac('sha256', 'metrics:1700000000', 'made-up-internal-key'));
$header = '1700000000:587c0efd41d477c74e4760beabadee0a56d3a3674ed90d1143f5b378266a3713';
check_same('MON-013 a signed header within a minute, an old one, another key\'s, a malformed one', [true, false, false, false],
    [OdqMetrics::signed($header, 'made-up-internal-key', 1700000030), OdqMetrics::signed($header, 'made-up-internal-key', 1700000100),
        OdqMetrics::signed($header, 'another-key', 1700000000), OdqMetrics::signed('1700000000:zz', 'made-up-internal-key', 1700000000)]);
// The server's own parts, signed, read the figures from anywhere, whatever METRICS_FROM says.
$t = time();
putenv('METRICS_FROM=token');
[$status] = OdqMetrics::scrape(server_of('203.0.113.7', ['X-OpenDMTQ-Internal' => "$t:" . hash_hmac('sha256', "metrics:$t", $k1)]));
check_same('MON-013 a part of this server, signed with the internal key, reads them from anywhere', 200, $status);
[$status] = OdqMetrics::scrape(server_of('203.0.113.7', ['X-OpenDMTQ-Internal' => "$t:" . hash_hmac('sha256', "metrics:$t", 'not-the-key')]));
check_same('MON-013 one signed with another key does not', 401, $status);
putenv('METRICS_FROM');

// MON-014: another part's figures merged: only the registry's families, each TYPE line once, its samples kept.
$python = "# HELP opendmtq_signins_total x\n# TYPE opendmtq_signins_total counter\nopendmtq_signins_total{door=\"admin\",outcome=\"ok\"} 4\n"
    . "opendmtq_db_query_duration_seconds_bucket{part=\"admin\",kind=\"read\",le=\"+Inf\"} 2\n"
    . "opendmtq_db_query_duration_seconds_sum{part=\"admin\",kind=\"read\"} 0.01\n"
    . "opendmtq_db_query_duration_seconds_count{part=\"admin\",kind=\"read\"} 2\nsomething_else 1\nnot a sample\n";
$families = OdqMetrics::parseFamilies($python);
check_same('MON-014 the families another part gives, by name', ['opendmtq_db_query_duration_seconds', 'opendmtq_signins_total'],
    (function () use ($families) {
        $k = array_keys($families);
        sort($k);
        return $k;
    })());
$merged = OdqMetrics::render(['si|platform|ok' => 2], [], $families);
check('MON-014 merged: one TYPE line a family, both parts\' samples in it', substr_count($merged, '# TYPE opendmtq_signins_total ') === 1
    && str_contains($merged, "opendmtq_signins_total{door=\"platform\",outcome=\"ok\"} 2\nopendmtq_signins_total{door=\"admin\",outcome=\"ok\"} 4\n")
    && !str_contains($merged, 'something_else'));

// MON-015: a whole scrape: 200, every family, the parts' versions and uptime; OpenMetrics when asked; refused from elsewhere.
$run = fresh_run('scrape');
$db = fresh_db($run);
putenv('OPENDMTQ_VERSION=0.12.0');
putenv('ROLE');
putenv('ADMIN_URL');
[$status, $headers, $body] = OdqMetrics::scrape(server_of('127.0.0.1'));
check_same('MON-015 200 in Prometheus\' text format', [200, 'Content-Type: text/plain; version=0.0.4; charset=utf-8'], [$status, $headers[0]]);
check_same('MON-015 every family\'s TYPE line', count($r['metrics']), count(array_filter(explode("\n", $body), fn($l) => str_starts_with($l, '# TYPE '))));
foreach (['game', 'site', 'live', 'assets'] as $part) {
    check("MON-015 build_info and uptime of the part $part", str_contains($body, "opendmtq_build_info{version=\"0.12.0\",part=\"$part\",database=\"sqlite\",php=\"" . PHP_VERSION . '",python=""} 1')
        && preg_match('/^opendmtq_uptime_seconds\{part="' . $part . '"\} \d+$/m', $body) === 1);
}
[$status, $headers, $body] = OdqMetrics::scrape(server_of('127.0.0.1', ['Accept' => 'application/openmetrics-text; version=1.0.0']));
check('MON-015 OpenMetrics when asked', $status === 200 && str_starts_with($headers[0], 'Content-Type: application/openmetrics-text')
    && str_ends_with($body, "# EOF\n"));
[$status, $headers, $body] = OdqMetrics::scrape(server_of('203.0.113.7'));
check_same('MON-015 from the internet without a token: 403, with no figures', [403, false], [$status, str_contains($body, 'opendmtq_')]);
putenv('ROLE=live');
check_same('MON-015 a pod of one role gives that part only', ['live'], OdqMetrics::parts());
putenv('ROLE');
finish();

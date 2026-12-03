<?php
/*
 * MON-020 to MON-029: the figures under Apache's many processes, in phases tests/metrics/run.sh calls around its own load
 * (ab inside the Apache container), its graceful restart and its loopback looks. This test runs in a container of its own
 * on the run's network: its address is a private one of the local network, never the server PC's.
 *
 *   warm        the server answers; the counts before the load are kept (base.json)
 *   exact N     the N requests of the load counted exactly: Apache's own count of them, the game's call and save each
 *               made, their statements, the histograms' counts; the scrape kept for promtool (scrape.txt)
 *   access      who may read them as METRICS_FROM says (lan, local, token, a token that works, one that does not)
 *   lan         METRICS_FROM back to the default
 *   off         METRICS off on the pages: 404, the marker, the logs' sizes kept (off.json)
 *   off-check   nothing was written while off (run.sh made requests meanwhile)
 *   on          on again: the figures answer, the marker gone
 *   private     requests that carry a made-up player's name, device id and address: none of it in the figures
 *   merge       the admin service's figures in the same answer (one PC), each family's TYPE once
 *   proxied     what Apache passes to the admin service is not counted by Apache's reader
 *   files       the folds leave no file behind
 *
 * Usage: OPENDMTQ_TEST_APACHE=http://ADDRESS:8080 php tests/metrics/php/apache.php PHASE [N]
 */

require __DIR__ . '/lib.php';

$base = rtrim((string)getenv('OPENDMTQ_TEST_APACHE'), '/');
$out = '/out';
$phase = $argv[1] ?? '';
putenv("DATABASE_URL=sqlite:$out/data/dmtq.db3");
$db = OdqDb::open(OdqDbSettings::current()->forTool(), 'opendmtq-test');

/* One request to the server: [status, body, headers]. */
function fetch(string $url, array $headers = []): array
{
    $lines = '';
    foreach ($headers as $name => $value) {
        $lines .= "$name: $value\r\n";
    }
    $ctx = stream_context_create(['http' => ['ignore_errors' => true, 'timeout' => 10, 'header' => $lines]]);
    $body = @file_get_contents($url, false, $ctx);
    $status = isset($http_response_header[0]) && preg_match('#^HTTP/\S+\s+(\d{3})#', $http_response_header[0], $m) ? (int)$m[1] : 0;
    return [$status, (string)$body, $http_response_header ?? []];
}

/* The figures: series (name{labels}) => value. */
function figures(string $text): array
{
    $out = [];
    foreach (explode("\n", $text) as $line) {
        if ($line === '' || $line[0] === '#') {
            continue;
        }
        $at = strrpos($line, ' ');
        $out[substr($line, 0, $at)] = (float)substr($line, $at + 1);
    }
    return $out;
}

/* A scrape from this container (the default METRICS_FROM lets the local network read): its figures and text. */
function scrape(string $base, array $headers = []): array
{
    [$status, $body] = fetch("$base/opendmtq/metrics", $headers);
    return [$status, figures($body), $body];
}

/* The counts the load must move, from figures. */
function counts(array $f): array
{
    return [
        'requests' => $f['opendmtq_http_requests_total{part="game",route="rpc",method="GET",code="200"}'] ?? 0,
        'duration' => $f['opendmtq_http_request_duration_seconds_count{part="game",route="rpc"}'] ?? 0,
        'calls' => $f['opendmtq_game_calls_total{kind="save",outcome="ok"}'] ?? 0,
        'call_time' => $f['opendmtq_game_call_duration_seconds_count{kind="save"}'] ?? 0,
        'saves' => $f['opendmtq_saves_total{outcome="stored"}'] ?? 0,
        'statements' => $f['opendmtq_db_queries_total{part="game",kind="read"}'] ?? 0,
        'statement_time' => $f['opendmtq_db_query_duration_seconds_count{part="game",kind="read"}'] ?? 0,
    ];
}

/* A setting where the admin pages keep it (ServerState; null takes it away). */
function set_setting(OdqDb $db, string $name, ?string $value): void
{
    $db->run('DELETE FROM ServerState WHERE name = :n', [':n' => $name]);
    if ($value !== null) {
        $db->run('INSERT INTO ServerState (name, value, changed_at) VALUES (:n, :v, :t)', [':n' => $name, ':v' => json_encode($value), ':t' => time()]);
    }
}

// The reader writes its sums once a second: a scrape after a load waits for the last second's.
$settle = fn() => usleep(2500000);

switch ($phase) {
    case 'warm':
        [$status] = fetch("$base/DMQ/rpc");
        check_same('MON-020 the game\'s stand-in answers', 200, $status);
        [$status, $body] = fetch("$base/DMQ/Songs/sample.bin");
        check('MON-020 a file Apache serves itself answers', $status === 200 && $body !== '');
        $settle();
        [$status, $f] = scrape($base);
        check_same('MON-020 the scrape answers the local network', 200, $status);
        check('MON-020 the file PHP never saw is counted (Apache\'s reader)',
            ($f['opendmtq_http_requests_total{part="assets",route="songs_file",method="GET",code="200"}'] ?? 0) >= 1
            && ($f['opendmtq_http_response_bytes_total{part="assets",route="songs_file"}'] ?? 0) > 0);
        file_put_contents("$out/base.json", json_encode(counts($f)));
        break;
    case 'exact':
        $n = (int)($argv[2] ?? 0);
        $settle();
        [$status, $f, $text] = scrape($base);
        file_put_contents("$out/scrape.txt", $text);
        $before = json_decode((string)file_get_contents("$out/base.json"), true);
        $now = counts($f);
        $delta = array_map(fn($k) => (int)round($now[$k] - $before[$k]), array_combine(array_keys($now), array_keys($now)));
        check_same("MON-020 $n requests from many Apache processes, every count exact", array_fill_keys(array_keys($now), $n), $delta);
        // A histogram's buckets add up to its count, and +Inf is its count (nothing torn).
        $inf = $f['opendmtq_http_request_duration_seconds_bucket{part="game",route="rpc",le="+Inf"}'] ?? -1;
        check('MON-020 the histogram\'s +Inf bucket is its count', $inf === $f['opendmtq_http_request_duration_seconds_count{part="game",route="rpc"}']);
        file_put_contents("$out/base.json", json_encode($now));
        break;
    case 'access':
        set_setting($db, 'METRICS_FROM', 'local');
        check_same('MON-025 METRICS_FROM=local: the local network is refused', 403, scrape($base)[0]);
        set_setting($db, 'METRICS_FROM', 'lan');
        check_same('MON-025 lan: the local network reads them', 200, scrape($base)[0]);
        set_setting($db, 'METRICS_FROM', 'token');
        [$status, , ] = scrape($base);
        check_same('MON-025 token: none sent, 401', 401, $status);
        // A token of the metrics scope, the owner's, while the owner's account has a password (made-up material).
        $token = 'odq_00000000000a_' . str_repeat('C', 43);
        $db->run("DELETE FROM ApiToken WHERE id = '00000000000a'");
        $db->run("INSERT INTO ApiToken (id, name, scope, hash, admin, owner, created_at) VALUES ('00000000000a', 'scraper', 'metrics', :h, 'owner', 1, 1)",
            [':h' => hash('sha256', $token)]);
        $db->run("INSERT OR IGNORE INTO ServerKey (name, secret, made_at) VALUES ('owner', :s, 1)",
            [':s' => json_encode(['name' => 'owner', 'pass' => 'made-up-hash'])]);
        check_same('MON-025 token: one that reads figures, 200 (Apache hands PHP the Authorization header)', 200,
            scrape($base, ['Authorization' => "Bearer $token"])[0]);
        check_same('MON-025 token: one that does not work, 401', 401,
            scrape($base, ['Authorization' => 'Bearer odq_00000000000b_' . str_repeat('C', 43)])[0]);
        // run.sh looks from the server PC itself (loopback) while it is local.
        set_setting($db, 'METRICS_FROM', 'local');
        break;
    case 'lan':
        set_setting($db, 'METRICS_FROM', null);
        check_same('MON-025 back to the default: the local network reads them', 200, scrape($base)[0]);
        break;
    case 'off':
        set_setting($db, 'METRICS', 'off');
        [$status] = scrape($base);
        check_same('MON-026 METRICS off on the pages: 404', 404, $status);
        check('MON-026 the marker every request looks at', is_file("$out/run/run/metrics/off"));
        // The reader's last second before the switch goes out; then nothing more may come.
        $settle();
        $sizes = [];
        foreach (glob("$out/run/run/metrics/*.log") ?: [] as $log) {
            $sizes[basename($log)] = filesize($log);
        }
        file_put_contents("$out/off.json", json_encode($sizes));
        break;
    case 'off-check':
        $settle();
        $was = json_decode((string)file_get_contents("$out/off.json"), true);
        $now = [];
        clearstatcache();
        foreach (glob("$out/run/run/metrics/*.log") ?: [] as $log) {
            $now[basename($log)] = filesize($log);
        }
        check_same('MON-026 while off, requests and Apache\'s reader write nothing', $was, $now);
        break;
    case 'on':
        set_setting($db, 'METRICS', null);
        [$status] = scrape($base);
        check('MON-026 on again: 200 and the marker gone', $status === 200 && !is_file("$out/run/run/metrics/off"));
        break;
    case 'private':
        // A made-up player's name and device id in the address, an address in a proxy's header, a cookie: never in a label.
        fetch("$base/DMQ/rpc?nickname=Kim-made-up&udid=made-up-phone-id");
        fetch("$base/opendmtq/player.php/Kim-made-up");
        fetch("$base/DMQ/Songs/made-up-phone-id.bin", ['X-Forwarded-For' => '203.0.113.99', 'Cookie' => 'opendmtq_dl=made-up-token']);
        $settle();
        [, , $text] = scrape($base);
        $mine = gethostbyname(gethostname());
        foreach (['Kim-made-up', 'made-up-phone-id', '203.0.113.99', 'made-up-token', $mine] as $word) {
            check("MON-023 no player's name, id or address in the figures ($word)", !str_contains($text, $word));
        }
        // Every label's value is one of the registry's lists (or a status, or a version).
        $bad = [];
        foreach (array_keys(figures($text)) as $series) {
            if (!preg_match('/^([a-z_]+)(?:\{(.*)\})?$/', $series, $m)) {
                $bad[] = $series;
                continue;
            }
            // Each label="value" pair, an empty value and an escaped quote in it read right.
            preg_match_all('/([a-z_]+)="((?:[^"\\\\]|\\\\.)*)"/', $m[2] ?? '', $pairs, PREG_SET_ORDER);
            foreach ($pairs as [, $label, $value]) {
                $name = preg_replace('/_(bucket|sum|count)$/', '', $m[1]);
                $metric = OdqMetrics::registry()['byName'][$name] ?? OdqMetrics::registry()['byName'][$m[1]] ?? null;
                $spec = null;
                foreach ($metric['labels'] ?? [] as [$l, $s]) {
                    if ($l === $label) {
                        $spec = $s;
                    }
                }
                if ($label !== 'le' && ($spec === null || !OdqMetrics::labelOk($spec, $value))) {
                    $bad[] = "$series ($label=$value)";
                }
            }
        }
        check('MON-023 every label value of the scrape one its list takes', !$bad, implode('; ', array_slice($bad, 0, 5)));
        break;
    case 'merge':
        [$status, $f, $text] = scrape($base);
        check('MON-028 one PC: the admin service\'s figures in the same answer (its part, its Python)', (bool)preg_grep(
            '/^opendmtq_build_info\{version="0\.12\.0-test",part="admin",database="sqlite",php="",python="3\.[0-9.]+"\}$/', array_keys($f)));
        $schema = (float)json_decode((string)file_get_contents(ODQ_REPO . '/server/schema/schema.json'), true)['version'];
        check_same('MON-028 and the database\'s gauges it gives', [1.0, $schema], [$f['opendmtq_db_up'] ?? null,
            $f['opendmtq_db_schema_version'] ?? null]);
        check('MON-028 the admin\'s sign-in counted where it happened', ($f['opendmtq_signins_total{door="admin",outcome="ok"}'] ?? 0) === 1.0);
        $types = array_filter(explode("\n", $text), fn($l) => str_starts_with($l, '# TYPE '));
        check_same('MON-028 each family\'s TYPE line once in the merged answer', count($types), count(array_unique($types)));
        check_same('MON-022 every figure of the registry there with its type', 43, count($types));
        file_put_contents("$out/scrape-merged.txt", $text);
        break;
    case 'proxied':
        [$status] = fetch("$base/opendmtq/admin/players");
        check_same('MON-027 the admin pages through Apache\'s proxy (no service there): 503', 503, $status);
        $settle();
        [, $f] = scrape($base);
        check('MON-027 what Apache passes to the admin service is not counted by Apache\'s reader',
            !preg_grep('/route="admin_page"/', array_keys($f)));
        break;
    case 'files':
        scrape($base);
        $left = array_map('basename', glob("$out/run/run/metrics/*") ?: []);
        check('MON-029 the folds leave no moved file behind', !preg_grep('/\.fold$/', $left), implode(' ', $left));
        check('MON-029 only the base, its lock, the start\'s time and the logs written since the last fold',
            !array_diff($left, ['base.lock', 'base.ser', 'started']) || !preg_grep('/^(?!base\.|started$|[0-9]+\.log$|apache-[0-9]+\.log$)/', $left),
            implode(' ', $left));
        break;
    default:
        check("a phase this test knows ($phase)", false);
}
finish();

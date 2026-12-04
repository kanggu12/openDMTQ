<?php
/*
 * CACHE-006 to CACHE-016, CACHE-037, CACHE-038, CACHE-042, CACHE-043: the cache on every store as the limited ACL user: its keys
 * (<prefix><db_id>:<key> in the URL's database, with their expiry), the counter with its expiry, leases, the boards
 * kept under the change number (one maker across processes, the others waiting for it; nothing made while a read of the database failed), info, emptying, the ACL's
 * limits, a user without a password, a wrong password, readiness's word, and the metrics' counts.
 *
 * Usage: php tests/cache/php/cache.php
 */

require __DIR__ . '/lib.php';
// The database's errors, which the boards' keeper counts.
require_once __DIR__ . '/../../../server/game/src/data/db.php';

// The metrics of this process, as a request's are kept (written at the end; looked at here as they stand).
OdqMetrics::useRun(test_run() . '/metrics-run');
OdqMetrics::start('game');

foreach (test_main_stores() as $store) {
    $GLOBALS['odq_where'] = "{$store['name']} {$store['version']}";
    $admin = admin($store);
    $admin->command('FLUSHDB');
    $c = test_cache($store);
    check_same('CACHE-038 readiness\'s word: ok', 'ok', $c->state());

    // CACHE-006: a value under <prefix><db_id>:<key>, in the URL's database, with its expiry.
    check('CACHE-006 set takes a value', $c->set('k1', 'v1', 60));
    check_same('CACHE-006 get gives it back', 'v1', $c->get('k1'));
    check_same('CACHE-006 a key that is not there is a miss', null, $c->get('nothing'));
    check_same('CACHE-006 under the prefix and the database\'s id, in database 2', ['v1', null],
        [$admin->command('GET', 'odqt:feedc0de:k1'), $admin->command('GET', 'k1')]);
    $ttl = $admin->command('TTL', 'odqt:feedc0de:k1');
    check('CACHE-006 with its expiry', $ttl > 0 && $ttl <= 60, "ttl $ttl");
    check('CACHE-006 delete forgets it', $c->delete('k1') && $c->get('k1') === null);
    // Another database's id is another server's keys: never read.
    $other = test_cache($store);
    $other->useDbId('0ddba11ed');
    $c->set('shared', 'mine', 60);
    check_same('CACHE-006 another database\'s id sees none of these keys', null, $other->get('shared'));

    // CACHE-007: a counter with its expiry set once, in one round trip.
    $counts = [$c->incr('try:site:addr', 600), $c->incr('try:site:addr', 600), $c->incr('try:site:addr', 600)];
    check_same('CACHE-007 the counter counts 1, 2, 3', [1, 2, 3], $counts);
    $ttl = $admin->command('TTL', 'odqt:feedc0de:try:site:addr');
    check('CACHE-007 its expiry is set by the first and kept (EXPIRE NX)', $ttl > 590 && $ttl <= 600, "ttl $ttl");

    // CACHE-008: a lease: taken; refused to another; renewed by its holder; not given back by another; given back by its
    // holder; free again by itself after its time.
    check_same('CACHE-008 a free lease is taken', true, $c->lease('worker', 'holder-a', 30000));
    check_same('CACHE-008 refused to another holder', false, $c->lease('worker', 'holder-b', 30000));
    $admin->command('PEXPIRE', 'odqt:feedc0de:lease:worker', '1000');
    check_same('CACHE-008 renewed by its holder', true, $c->lease('worker', 'holder-a', 30000));
    $pttl = $admin->command('PTTL', 'odqt:feedc0de:lease:worker');
    check('CACHE-008 the renewal set its time again', $pttl > 20000, "pttl $pttl");
    check_same('CACHE-008 not given back by another holder', false, $c->release('worker', 'holder-b'));
    check_same('CACHE-008 given back by its holder', true, $c->release('worker', 'holder-a'));
    check_same('CACHE-008 then free for another', true, $c->lease('worker', 'holder-b', 200));
    usleep(350000);
    check_same('CACHE-008 a lease ends by the store\'s clock', true, $c->lease('worker', 'holder-c', 30000));

    // CACHE-009: a board kept under the change number: made once, taken while the number has not risen past it.
    $made = 0;
    $make = function () use (&$made) {
        $made++;
        return [[5, 1000, 3], [7, 900, 2]];
    };
    $first = $c->kept('month [1,2,null]', 10, $make);
    $again = $c->kept('month [1,2,null]', 10, $make);
    $older = $c->kept('month [1,2,null]', 9, $make);
    check_same('CACHE-009 made once, then taken at the same number and below', [1, $first, $first], [$made, $again, $older]);
    $c->kept('month [1,2,null]', 11, $make);
    check_same('CACHE-009 made again when the number rose past it', 2, $made);
    $raw = $admin->command('GET', 'odqt:feedc0de:board:' . md5('month [1,2,null]'));
    check_same('CACHE-009 kept as [number, value], serialized as odq_kept() writes it', [11, $first],
        unserialize((string)$raw, ['allowed_classes' => false]));
    check('CACHE-009 the maker\'s lock went back', $admin->command('EXISTS', 'odqt:feedc0de:lock:' . md5('month [1,2,null]')) === 0);

    // CACHE-010: two processes at once: one makes the board, the other waits for it and takes it (made once).
    $script = sys_get_temp_dir() . '/odq-kept-' . getmypid() . '.php';
    file_put_contents($script, '<?php require "' . __DIR__ . '/lib.php"; $s = json_decode($argv[1], true);'
        . '$c = test_cache($s); $v = $c->kept("total", 50, function () { file_put_contents($GLOBALS["argv"][2], "x", FILE_APPEND);'
        . ' usleep(400000); return ["total" => 42]; }); echo json_encode($v);');
    $log = sys_get_temp_dir() . '/odq-kept-made-' . getmypid();
    @unlink($log);
    $procs = [];
    foreach ([1, 2, 3] as $i) {
        $procs[$i] = proc_open([PHP_BINARY, $script, json_encode($store), $log], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes[$i]);
    }
    $answers = [];
    foreach ($procs as $i => $p) {
        $answers[] = stream_get_contents($pipes[$i][1]);
        proc_close($p);
    }
    check_same('CACHE-010 three processes at once: every one gets the board', array_fill(0, 3, '{"total":42}'), $answers);
    check_same('CACHE-010 made by one of them only', 'x', (string)@file_get_contents($log));
    @unlink($script);
    @unlink($log);

    // CACHE-042: the maker keeps the board before its lock goes back, so that a process waiting for it that finds the lock
    // gone finds the board. With the lock given back first there was a moment with neither, in which every waiting
    // process made its own (CACHE-010 on a busy machine: made three times). The store's MONITOR lists the commands in the
    // order it runs them.
    $mon = monitor($store);
    $c->kept('order', 60, function () { return ['total' => 1]; });
    $lines = $mon !== null ? monitor_lines($mon) : [];
    $at = function (string $command, string $key) use ($lines): ?int {
        foreach ($lines as $i => $line) {
            if (strpos($line, "\"$command\"") !== false && strpos($line, $key) !== false) {
                return $i;
            }
        }
        return null;
    };
    $set = $at('SET', 'odqt:feedc0de:board:' . md5('order'));
    $release = $at('EVAL', 'odqt:feedc0de:lock:' . md5('order'));
    check('CACHE-042 the maker keeps the board before its lock goes back', $set !== null && $release !== null && $set < $release,
        'the board at ' . var_export($set, true) . ', the lock given back at ' . var_export($release, true) . ' of ' . count($lines));
    if ($mon !== null) {
        fclose($mon);
    }

    // CACHE-043: a read of the database that failed while the board was made, and was let go (its answer: nothing).
    $ended = true;
    $board = function () use (&$ended) {
        if ($ended) {
            new OdqDbError('canceling statement due to statement timeout', '57014', 0, 'timeout');
        }
        return $ended ? [] : [[5, 1000, 3]];
    };
    $failed = $c->kept('a read that failed', 20, $board);
    $key = md5('a read that failed');
    $left = [$admin->command('EXISTS', "odqt:feedc0de:board:$key"), $admin->command('EXISTS', "odqt:feedc0de:lock:$key")];
    $ended = false;
    $next = $c->kept('a read that failed', 20, $board);
    check_same('CACHE-043 what was made while a read failed is returned and not kept, and the maker\'s lock goes back', [[], [0, 0]], [$failed, $left]);
    check_same('CACHE-043 the next one makes it, and that is kept', [[[5, 1000, 3]], 1], [$next, $admin->command('EXISTS', "odqt:feedc0de:board:$key")]);

    // CACHE-011: kept() with $without when the store cannot be asked (another address that refuses): the caller's way.
    $refused = OdqCache::open(settings_for('redis://127.0.0.1:1/0?prefix=odqt:'), test_run() . '/refused');
    $refused->useDbId('feedc0de');
    check_same('CACHE-011 kept() takes the caller\'s own way when the store fails', 'the run folder',
        $refused->kept('b', 1, fn() => 'made', 60, fn() => 'the run folder'));

    // CACHE-012: info: the store's server and version, its memory, the keys under the prefix.
    $info = $c->info();
    check('CACHE-012 info names the store and its version', is_array($info) && $info['server'] === $store['server']
        && $info['version'] === $store['version'], json_encode($info));
    $under = count((array)$admin->command('KEYS', 'odqt:*'));
    check('CACHE-012 and counts the keys under the prefix', is_array($info) && $info['keys'] === $under && $info['memory'] > 0,
        json_encode($info) . " keys under the prefix: $under");

    // CACHE-013: emptying: every key under the prefix goes, and none of another prefix's.
    $admin->command('SET', 'opendmtq:feedc0de:theirs', 'x');
    $n = $c->empty();
    check_same('CACHE-013 emptying says how many keys went', $under, $n);
    check_same('CACHE-013 none is left under the prefix', 0, count((array)$admin->command('KEYS', 'odqt:*')));
    check_same('CACHE-013 another prefix\'s key stays', 'x', $admin->command('GET', 'opendmtq:feedc0de:theirs'));

    // CACHE-014: the ACL user limited to its prefixes: a key outside them refused, counted, the store not left alone; what
    // the user may not run at all (FLUSHALL, KEYS) refused too.
    $outside = OdqCache::open(settings_for("redis://odq@{$store['ip']}/2?prefix=elsewhere:", ['CACHE_PASSWORD' => 'odq-cache-test']),
        test_run());
    $outside->useDbId('feedc0de');
    check_same('CACHE-014 a key outside the user\'s prefixes is refused: a miss', false, $outside->set('k', 'v', 10));
    check_same('CACHE-014 its reason is permission', 'permission', $outside->why());
    check('CACHE-014 a refusal by the store does not leave it alone', $outside->usable());
    $r = new OdqResp(['host' => $store['ip'], 'port' => $store['port'], 'user' => 'odq', 'password' => 'odq-cache-test', 'db' => 2]);
    foreach ([['FLUSHALL'], ['KEYS', 'odqt:*'], ['CONFIG', 'GET', 'maxmemory']] as $cmd) {
        try {
            $r->command(...$cmd);
            check('CACHE-014 the user may not run ' . $cmd[0], false);
        } catch (OdqRespError $e) {
            check_same('CACHE-014 the user may not run ' . $cmd[0], 'permission', $e->reason);
        }
    }

    // CACHE-015: a user the store keeps without a password signs in by its name.
    $nopass = OdqCache::open(settings_for("redis://odqnopass@{$store['ip']}/2?prefix=odqt:"), test_run());
    $nopass->useDbId('feedc0de');
    check('CACHE-015 a user without a password signs in', $nopass->set('nopass', 'yes', 10) && $nopass->get('nopass') === 'yes');

    // CACHE-016: a wrong password: down, its reason login, and the store is left alone (every call after is free).
    $wrong = OdqCache::open(settings_for("redis://odq:not-the-password@{$store['ip']}/2?prefix=odqt:"), test_run() . '/wrong');
    $wrong->useDbId('feedc0de');
    check_same('CACHE-016 a wrong password is a miss', null, $wrong->get('x'));
    check_same('CACHE-016 its reason is login', 'login', $wrong->why());
    check_same('CACHE-016 readiness\'s word: down', 'down', $wrong->state());
    $admin->command('FLUSHDB');
    $admin->close();
}

// CACHE-037: every operation counted in the metrics by part, operation and outcome (this process's request line).
$seen = (new ReflectionProperty(OdqMetrics::class, 'seen'))->getValue();
$cache = array_filter($seen, fn($k) => str_starts_with($k, 'c|'), ARRAY_FILTER_USE_KEY);
$GLOBALS['odq_where'] = 'php';
check('CACHE-037 hits, misses, sets, counters, leases and deletes are counted', isset($cache['c|game|get|hit'],
    $cache['c|game|get|miss'], $cache['c|game|set|ok'], $cache['c|game|incr|ok'], $cache['c|game|lease|ok'],
    $cache['c|game|delete|ok'], $cache['c|game|get|error']), json_encode($cache));
check('CACHE-037 every key a metric of the registry takes', !array_filter(array_keys($cache), fn($k) => !OdqMetrics::validKey($k)));
// The error a refusal of the store gives is in the log's count once a minute (errors_total kind cache).
check('CACHE-037 the cache\'s failures in the errors\' count', ($seen['er|game|cache'] ?? 0) >= 1, json_encode($seen['er|game|cache'] ?? null));
finish();

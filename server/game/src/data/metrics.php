<?php
/*
 * The server's figures for monitoring: what each PHP request observed, counted right across Apache's many
 * processes with nothing new to install, and given at /opendmtq/metrics in Prometheus' text format (OpenMetrics when the
 * scraper asks for it).
 *
 *   - Each request keeps what it observes in memory (its route, method, status and time; the game's calls, sign-ins,
 *     saves, purchases, refusals, errors; the database's statements, transactions, retries and connections through
 *     OdqDb's observer; the cache's use) and at its end appends one line of it to <run>/metrics/<pid>.log, opened for
 *     appending and locked for the write (16.7 us a request, measured; on Windows' one process of 64 threads the lock is
 *     per handle, so threads exclude each other as processes do, and appends from two handles are not atomic without
 *     it). These counts are exact through a graceful restart and a process killed (it loses only its own request).
 *   - What PHP never runs (the files Apache serves itself, Apache's own refusals) and every answer's bytes come from
 *     Apache's log: a CustomLog piped to this file (php metrics.php --log) sums it and appends a line four times a second;
 *     a request PHP counted itself carries an Apache note (odq_metrics), so that nothing is counted twice. Apache ends its
 *     piped reader at a graceful restart (even one that ignores SIGTERM: measured), so these lose at most a quarter of a
 *     second then. The reader also folds every minute and reads the METRICS setting from the database, so that a switch
 *     on the admin pages takes effect within a minute without any request asking the database for it.
 *   - The fold: under base.lock every log is renamed aside, waited for (its lock), checked against the registry
 *     (server/schema/metrics.json: a label value outside its fixed list is never counted) and added into base.ser, which
 *     is written whole with the names it took in; the moved files are deleted after (a crash between the two leaves names
 *     the base holds, which the next fold deletes without adding them twice). A scrape folds; so does the log's reader
 *     every minute, and a request whose own log passed 1 MB (only when nobody else folds then).
 *   - Nothing is written while METRICS is off. The base stays in the run folder (the image's RAM disk): a container's
 *     restart starts the counters from 0, which Prometheus takes as a counter's reset.
 *
 * The hooks the game and the site call (each a few array operations): OdqMetrics::begin() at a request's start, then
 * game(), signin(), save(), purchase(), refusal(), error(), liveUpload(); the cache counts itself (cache.php).
 */

require_once __DIR__ . '/db.php';

final class OdqMetrics
{
    // The histograms' bounds in seconds (server/schema/metrics.json's "buckets"; the test checks they are the same).
    public const REQUEST_BOUNDS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10];
    public const DATABASE_BOUNDS = [0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5];
    // A process's own log is folded by its request past this size, so that the run folder never fills without a scrape.
    public const FOLD_BYTES = 1048576;
    // The log's reader writes its sums this often (what Apache's end of it at a graceful restart may take with it) and
    // folds (and reads the setting) this often, in seconds.
    public const LOG_EVERY = 0.25;
    public const FOLD_EVERY = 60;
    // The headers a proxy adds to say whom it passes on: a visit that carries one is not counted as the server PC's nor
    // the local network's (X-Forwarded-Proto is left out: the server's own doors set it on every visit).
    private const FORWARDED = ['HTTP_X_FORWARDED_FOR', 'HTTP_FORWARDED', 'HTTP_X_REAL_IP', 'HTTP_X_FORWARDED_HOST', 'HTTP_VIA'];
    // The write transactions' guards the metric names (the data layer's families); any other is counted as other.
    private const GUARDS = ['member', 'player', 'site_user', 'game_settings', 'live_settings', 'webhooks', 'restore', 'migrate',
        'none'];
    // How long the admin service may take to give its figures for a one-PC scrape, and how far apart two clocks of one
    // server may be for the internal key's signature.
    public const ADMIN_SECONDS = 1.0;
    public const SIGNED_SECONDS = 60;

    // Started for this request (begin()), and the part it belongs to (game, site, live, assets) by its address.
    private static bool $started = false;
    private static string $part = 'site';
    // The request's own path and method when it counts itself (begin() under Apache; null for the tests and tools).
    private static ?string $path = null;
    private static string $method = 'GET';
    // What this request observed: series key => a whole number to add (a histogram: a count per bucket and the sum in
    // microseconds, so that sums stay exact).
    private static array $seen = [];
    // The shutdown step runs once more at the very end (after whatever registered after it), then writes.
    private static int $shutdowns = 0;
    // The error handler that was there before ours (called after ours counts).
    private static $previousHandler = null;
    // The run folder (OPENDMTQ_RUN), and the registry once read (at a fold or a scrape, never in a plain request).
    private static ?string $run = null;
    private static ?array $registry = null;

    // ------------------------------------------------------------------------------------------- a request's hooks

    /*
     * The start of a request: the part it belongs to, the database's observer and the error handler set, and its line
     * written at its end. Nothing at all while METRICS=off is in the environment, nor on the command line (setup-db.php,
     * the tools), whose work is no request.
     */
    public static function begin(): void
    {
        if (self::$started || PHP_SAPI === 'cli' || self::envOff()) {
            return;
        }
        $path = (string)parse_url((string)($_SERVER['REQUEST_URI'] ?? '/'), PHP_URL_PATH);
        self::start(self::classify($path)[0]);
        // This request counts itself: its route, method, status and time at its end. Apache's log reader is told so by a
        // note it logs (%{odq_metrics}n), and counts only its bytes.
        self::$path = $path;
        self::$method = (string)($_SERVER['REQUEST_METHOD'] ?? 'GET');
        if (function_exists('apache_note')) {
            apache_note('odq_metrics', '1');
        }
    }

    /* The same for a given part (the tests, and the log's reader for its own figures). */
    public static function start(string $part): void
    {
        self::$part = $part;
        // Every statement, transaction, retry, connection and error of the data layer.
        OdqDb::$observer = [self::class, 'db'];
        // Once a process's request: the handler and the end's step are set once (a second start only names the part, so
        // that the handler never calls itself as the one before it).
        if (self::$started) {
            return;
        }
        self::$started = true;
        // PHP's warnings and notices that reach the log are counted, then go where they went before.
        self::$previousHandler = set_error_handler([self::class, 'onError']);
        register_shutdown_function([self::class, 'shutdown']);
    }

    /* A call of the game's batch: its kind, what came of it and how long it took. */
    public static function game(string $kind, string $outcome, float $seconds): void
    {
        self::begin();
        self::add("g|$kind|$outcome", 1);
        self::observe('gd', $kind, $seconds, self::REQUEST_BOUNDS);
    }

    /* A sign-in at a door (platform, game, site, launcher, admin, api) and its outcome. */
    public static function signin(string $door, string $outcome): void
    {
        self::begin();
        self::add("si|$door|$outcome", 1);
    }

    /* A play saved, and how (stored, record, paid, unpaid, refused, failed). */
    public static function save(string $outcome): void
    {
        self::begin();
        self::add("sv|$outcome", 1);
    }

    /* A purchase in the shop: its currency (max, q, free) and its outcome (bought, unlimited, refused, failed). */
    public static function purchase(string $currency, string $outcome): void
    {
        self::begin();
        self::add("pu|$currency|$outcome", 1);
    }

    /* A request refused before any work, and why (too_large, signature, ban, throttle, cross_site, csrf, use_https, not_local). */
    public static function refusal(string $why): void
    {
        self::begin();
        self::add("rf|$why", 1);
    }

    /* An error written to the log, by kind (php, exception, database, cache). */
    public static function error(string $kind): void
    {
        self::begin();
        self::add('er|' . self::$part . "|$kind", 1);
    }

    /* A broadcast's segment: what came of it (stored, refused, too_large), and its bytes when it was stored. */
    public static function liveUpload(string $outcome, int $bytes = 0): void
    {
        self::begin();
        self::add("lu|$outcome", 1);
        if ($outcome === 'stored' && $bytes > 0) {
            self::add('lb', $bytes);
        }
    }

    /* The cache's use (cache.php calls it): get, set, incr, lease, delete; hit, miss, ok, error. */
    public static function cache(string $op, string $outcome): void
    {
        self::begin();
        self::add('c|' . self::$part . "|$op|$outcome", 1);
    }

    /* The data layer's observer (OdqDb::$observer): its events and their figures. */
    public static function db(string $event, array $data): void
    {
        $p = self::$part;
        switch ($event) {
            case 'query':
                $kind = ($data['kind'] ?? '') === 'write' ? 'write' : 'read';
                self::add("q|$p|$kind", 1);
                self::observe('qd', "$p|$kind", ((float)($data['ms'] ?? 0)) / 1000, self::DATABASE_BOUNDS);
                break;
            case 'connect':
                self::observe('cd', $p, ((float)($data['ms'] ?? 0)) / 1000, self::DATABASE_BOUNDS);
                break;
            case 'transaction':
                // The guard's family as the layer names it (player:5 is player); one the metric does not list is other.
                $guard = (string)($data['guard'] ?? 'none');
                $guard = in_array($guard, self::GUARDS, true) ? $guard : 'other';
                self::add("tx|$p|$guard|" . ($data['outcome'] ?? 'committed'), 1);
                break;
            case 'retry':
                self::add("rt|$p|" . ($data['why'] ?? 'busy'), 1);
                break;
            case 'error':
                // The layer's kinds, as the metric counts them: a connection, a time limit, a key's or a value's rule, else.
                $kind = match ($data['kind'] ?? '') {
                    'connect' => 'connect',
                    'timeout' => 'timeout',
                    'constraint' => 'constraint',
                    default => 'other',
                };
                self::add("de|$p|$kind", 1);
                break;
        }
    }

    /* PHP's error handler: a message that reaches the log is counted, then handled as it was before. */
    public static function onError(int $level, string $message, string $file = '', int $line = 0): bool
    {
        // Silenced with @ (or below error_reporting): the code chose not to log it.
        if (error_reporting() & $level) {
            self::add('er|' . self::$part . '|php', 1);
        }
        if (self::$previousHandler !== null) {
            return (bool)(self::$previousHandler)($level, $message, $file, $line);
        }
        // PHP's own handling goes on (the log line).
        return false;
    }

    /* The end of the request: once more at the very end, then a fatal error counted and the line written. */
    public static function shutdown(): void
    {
        if (++self::$shutdowns === 1) {
            // Whatever registered after us (the data layer's close, a page's own step) runs first and is counted too.
            register_shutdown_function([self::class, 'shutdown']);
            return;
        }
        if (self::$path !== null) {
            // The request itself: its route by its path and its answer's type, its method, its status, and its time from
            // its arrival (Apache's own time of it) to now.
            $type = '';
            foreach (headers_list() as $header) {
                if (stripos($header, 'Content-Type:') === 0) {
                    $type = substr($header, 13);
                }
            }
            [$part, $route] = self::classify(self::$path, $type);
            $method = in_array(self::$method, ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'], true) ? self::$method : 'other';
            $code = http_response_code();
            $code = is_int($code) && $code >= 100 && $code <= 599 ? $code : 200;
            self::add("h|$part|$route|$method|$code", 1);
            $since = (float)($_SERVER['REQUEST_TIME_FLOAT'] ?? microtime(true));
            self::observe('hd', "$part|$route", max(0.0, microtime(true) - $since), self::REQUEST_BOUNDS);
        }
        $last = error_get_last();
        // Only what no handler sees (the handler counted the rest, an E_USER_ERROR included).
        if ($last !== null && in_array($last['type'], [E_ERROR, E_PARSE, E_CORE_ERROR, E_COMPILE_ERROR], true)) {
            // A fatal error is no warning the handler saw: an uncaught exception's or PHP's own.
            self::add('er|' . self::$part . '|' . (str_starts_with((string)$last['message'], 'Uncaught ') ? 'exception' : 'php'), 1);
        }
        self::flush();
    }

    /* Writes what this request observed (one line), and folds when its own log passed FOLD_BYTES. */
    public static function flush(): void
    {
        $seen = self::$seen;
        self::$seen = [];
        if (!$seen || self::off()) {
            return;
        }
        $size = self::append($seen);
        if ($size > self::FOLD_BYTES) {
            // Only if nobody folds now: a request never waits for a fold.
            self::fold(false);
        }
    }

    /* Adds $n to a series of this request. */
    private static function add(string $key, int $n): void
    {
        self::$seen[$key] = (self::$seen[$key] ?? 0) + $n;
    }

    /* A histogram's observation: one in its bucket and its microseconds in its sum. */
    private static function observe(string $code, string $labels, float $seconds, array $bounds): void
    {
        $b = count($bounds);
        foreach ($bounds as $i => $le) {
            if ($seconds <= $le) {
                $b = $i;
                break;
            }
        }
        self::add("$code|$labels|b$b", 1);
        self::add("$code|$labels|s", (int)round(max(0.0, $seconds) * 1e6));
    }

    // --------------------------------------------------------------------------------------------- files and folds

    /* The run folder's metrics folder. */
    public static function dir(): string
    {
        if (self::$run === null) {
            $run = getenv('OPENDMTQ_RUN', true);
            if ($run === false || $run === '') {
                $run = getenv('OPENDMTQ_RUN');
            }
            self::$run = rtrim($run === false || $run === '' ? '/var/opendmtq/run' : $run, '/\\');
        }
        return self::$run . '/metrics';
    }

    /* Another run folder (the tests). */
    public static function useRun(string $run): void
    {
        self::$run = rtrim($run, '/\\');
    }

    /* True when METRICS=off is in the environment (the Helm chart, Compose, .env on a host install). */
    private static function envOff(): bool
    {
        $v = getenv('METRICS', true);
        if ($v === false) {
            $v = getenv('METRICS');
        }
        return $v !== false && strtolower(trim($v)) === 'off';
    }

    /* True while nothing may be written: METRICS=off in the environment, or the admin pages' off (the marker). */
    public static function off(): bool
    {
        if (self::envOff()) {
            return true;
        }
        $marker = self::dir() . '/off';
        clearstatcache(true, $marker);
        return is_file($marker);
    }

    /*
     * Appends one line of key=value pairs to this process's log, under its lock: its size after the write (0 when nothing
     * could be written). The fold may move the file aside between our open and our lock: then the line goes to a new file.
     */
    public static function append(array $seen, ?string $name = null): int
    {
        $dir = self::dir();
        $path = $dir . '/' . ($name ?? (string)getmypid()) . '.log';
        $parts = [];
        foreach ($seen as $k => $v) {
            $parts[] = "$k=$v";
        }
        $line = implode(' ', $parts) . "\n";
        for ($try = 0; $try < 3; $try++) {
            $h = @fopen($path, 'a');
            if (!$h) {
                // The folder is made at the first line after a start (a fresh RAM disk).
                @mkdir($dir, 0777, true);
                continue;
            }
            flock($h, LOCK_EX);
            // Still the file at this path after the lock (st_ino is the NTFS file index on Windows, so this holds there).
            clearstatcache(true, $path);
            $st = @stat($path);
            $fs = fstat($h);
            if ($st && $fs && $st['ino'] === $fs['ino'] && $st['dev'] === $fs['dev']) {
                fwrite($h, $line);
                fflush($h);
                $size = (int)(fstat($h)['size'] ?? 0);
                flock($h, LOCK_UN);
                fclose($h);
                return $size;
            }
            flock($h, LOCK_UN);
            fclose($h);
        }
        return 0;
    }

    /*
     * The fold: every log added into the base (above). $wait false: only when nobody else folds now (null then). The
     * totals, series key => whole number, every key one the registry takes.
     */
    public static function fold(bool $wait = true): ?array
    {
        $dir = self::dir();
        @mkdir($dir, 0777, true);
        $bl = @fopen("$dir/base.lock", 'c');
        if (!$bl) {
            return null;
        }
        if (!flock($bl, $wait ? LOCK_EX : LOCK_EX | LOCK_NB)) {
            fclose($bl);
            return null;
        }
        try {
            $base = self::readBase($dir);
            // What a fold that crashed after writing the base left: already counted, only deleted.
            foreach ($base['done'] as $name) {
                @unlink("$dir/$name");
            }
            // Every live log moved aside under a name of its own, then waited for: an append in flight finishes first.
            foreach (glob("$dir/*.log") ?: [] as $log) {
                $fold = substr($log, 0, -4) . '.' . bin2hex(random_bytes(4)) . '.fold';
                if (@rename($log, $fold)) {
                    $h = @fopen($fold, 'r');
                    if ($h) {
                        flock($h, LOCK_EX);
                        flock($h, LOCK_UN);
                        fclose($h);
                    }
                }
            }
            $names = [];
            $valid = [];
            foreach (glob("$dir/*.fold") ?: [] as $fold) {
                $h = @fopen($fold, 'r');
                if (!$h) {
                    continue;
                }
                while (($line = fgets($h)) !== false) {
                    // A line cut short (a process killed while it wrote) has no newline: left out.
                    if (substr($line, -1) !== "\n") {
                        continue;
                    }
                    foreach (explode(' ', rtrim($line, "\n")) as $pair) {
                        $eq = strrpos($pair, '=');
                        if ($eq === false) {
                            continue;
                        }
                        $key = substr($pair, 0, $eq);
                        $n = substr($pair, $eq + 1);
                        // A key the registry does not take (a label value outside its list) is never counted.
                        $ok = $valid[$key] ??= self::validKey($key);
                        if ($ok && preg_match('/^[0-9]{1,18}$/', $n)) {
                            $base['totals'][$key] = ($base['totals'][$key] ?? 0) + (int)$n;
                        }
                    }
                }
                fclose($h);
                $names[] = basename($fold);
            }
            $base['done'] = $names;
            $base['folded_at'] = time();
            if (@file_put_contents("$dir/base.ser.tmp", serialize($base)) !== false) {
                @rename("$dir/base.ser.tmp", "$dir/base.ser");
                // Counted in the base now: the moved files go.
                foreach ($names as $name) {
                    @unlink("$dir/$name");
                }
            }
            // The counters' start, for the parts' uptime: the first fold after a start writes it when nothing else did.
            if (!is_file("$dir/started")) {
                @file_put_contents("$dir/started", (string)($base['since'] ?? time()));
            }
            return $base['totals'];
        } finally {
            flock($bl, LOCK_UN);
            fclose($bl);
        }
    }

    /* The base: the totals so far, the names the last fold took in, when it began. */
    private static function readBase(string $dir): array
    {
        $base = @unserialize((string)@file_get_contents("$dir/base.ser"), ['allowed_classes' => false]);
        if (!is_array($base) || !is_array($base['totals'] ?? null) || !is_array($base['done'] ?? null)) {
            $base = ['v' => 1, 'since' => time(), 'totals' => [], 'done' => []];
        }
        return $base;
    }

    /* When the counters started (the parts' uptime): the reader's or the first fold's time after the run folder was made. */
    public static function started(): int
    {
        $t = (int)@file_get_contents(self::dir() . '/started');
        return $t > 0 ? $t : time();
    }

    // --------------------------------------------------------------------------------------------------- registry

    /* server/schema/metrics.json, read once (by a fold, a scrape or a test: never by a plain request). */
    public static function registry(): array
    {
        if (self::$registry === null) {
            $file = __DIR__ . '/../../../schema/metrics.json';
            $r = json_decode((string)@file_get_contents($file), true);
            if (!is_array($r) || !is_array($r['metrics'] ?? null)) {
                throw new RuntimeException("cannot read the metrics' registry: $file");
            }
            // By name and by the short code the lines write.
            $r['byName'] = [];
            $r['byCode'] = [];
            foreach ($r['metrics'] as $m) {
                $r['byName'][$m['name']] = $m;
                if (isset($m['code'])) {
                    $r['byCode'][$m['code']] = $m;
                }
            }
            self::$registry = $r;
        }
        return self::$registry;
    }

    /* The values a label may take: a list, or a pattern (versions, status codes). */
    private static function takes($spec)
    {
        $r = self::registry();
        return is_string($spec) ? $r['labels'][$spec] : $spec;
    }

    /* True when a label's value is one its metric takes. */
    public static function labelOk($spec, string $value): bool
    {
        $allowed = self::takes($spec);
        return is_array($allowed) ? in_array($value, $allowed, true) : preg_match('/' . str_replace('/', '\/', $allowed) . '/', $value) === 1;
    }

    /* True when a line's key is one the registry takes: its code, every label's value, a histogram's bucket or sum. */
    public static function validKey(string $key): bool
    {
        $parts = explode('|', $key);
        $m = self::registry()['byCode'][$parts[0]] ?? null;
        if ($m === null) {
            return false;
        }
        $labels = $m['labels'];
        $values = array_slice($parts, 1, count($labels));
        if (count($values) !== count($labels)) {
            return false;
        }
        foreach ($labels as $i => [$name, $spec]) {
            if (!self::labelOk($spec, $values[$i])) {
                return false;
            }
        }
        $rest = array_slice($parts, 1 + count($labels));
        if ($m['type'] === 'histogram') {
            // Its bucket (b0 to b<bounds>, the last one +Inf) or its sum (s).
            $bounds = self::registry()['buckets'][$m['buckets']];
            return count($rest) === 1 && ($rest[0] === 's' || (preg_match('/^b([0-9]{1,2})$/', $rest[0], $b) && (int)$b[1] <= count($bounds)));
        }
        return $rest === [];
    }

    // --------------------------------------------------------------------------------------------------- the routes

    /*
     * The part and the route of a request by its path (and its answer's type, which tells the site's JSON from its pages):
     * a fixed list, never anything of the request itself.
     */
    public static function classify(string $path, string $type = ''): array
    {
        $json = stripos($type, 'json') !== false;
        return match (true) {
            (bool)preg_match('#^/DMQ/rpc(?:\.php)?(?:/|$)#', $path) => ['game', 'rpc'],
            (bool)preg_match('#^/(?:api/)?accounts/v3/global/login_dmq#', $path) => ['game', 'platform_login'],
            (bool)preg_match('#^/(?:api|accounts|apps|product)/|^/members(?:/|$)#', $path) => ['game', 'platform'],
            str_starts_with($path, '/inspection/') => ['game', 'inspection'],
            (bool)preg_match('#^/(?:score|djmaxQ)(?:/|$)#', $path) => ['game', 'score'],
            str_starts_with($path, '/www/mobile/help') => ['game', 'other'],
            str_starts_with($path, '/DMQ/Songs/') => ['assets', 'songs_file'],
            str_starts_with($path, '/DMQ/Patterns/') => ['assets', 'patterns_file'],
            str_starts_with($path, '/patch/') => ['assets', 'patch_file'],
            str_starts_with($path, '/viewImg/') => ['assets', 'viewimg_file'],
            str_starts_with($path, '/static/') => ['assets', 'static_file'],
            (bool)preg_match('#^/live/state(?:\.php)?$#', $path) => ['live', 'live_state'],
            (bool)preg_match('#^/live/upload(?:\.php)?$#', $path) => ['live', 'live_upload'],
            (bool)preg_match('#^/live/end(?:\.php)?$#', $path) => ['live', 'live_end'],
            str_starts_with($path, '/opendmtq/live-media.php') => ['live', 'live_media'],
            (bool)preg_match('#^/opendmtq/metrics(?:\.php)?$#', $path) => ['site', 'metrics'],
            (bool)preg_match('#^/opendmtq/health(?:\.php)?$#', $path) => ['site', 'health'],
            (bool)preg_match('#^/opendmtq/ready(?:\.php)?$#', $path) => ['site', 'ready'],
            (bool)preg_match('#^/(?:opendmtq/)?admin(?:/|$)#', $path) => ['admin', 'admin_page'],
            (bool)preg_match('#^/opendmtq/api(?:/|$)#', $path) => ['admin', 'api'],
            (bool)preg_match('#^/opendmtq/sso(?:/|$)#', $path) => ['admin', 'sso'],
            str_starts_with($path, '/opendmtq/client.php') => ['site', 'client'],
            $path === '/apk' || str_starts_with($path, '/apk/') => ['site', 'apk'],
            $path === '/windows' || str_starts_with($path, '/windows/') => ['site', 'windows'],
            str_starts_with($path, '/updates/') => ['site', 'updates'],
            str_starts_with($path, '/thumbs/') => ['site', 'thumbs'],
            $path === '/ca.crt' => ['site', 'ca'],
            // The site's pages and its JSON answers (the live list, the home page's look at who is on air).
            (bool)preg_match('#^/opendmtq/(?:[A-Za-z0-9_-]+\.php|)$#', $path) => ['site', $json ? 'site_json' : 'site_page'],
            default => ['site', 'other'],
        };
    }

    // ------------------------------------------------------------------------------------------- Apache's log reader

    /*
     * Reads Apache's log of every request from $in (a CustomLog piped to "php metrics.php --log", its format below) until
     * Apache closes it, summing a quarter of a second's requests into one line; folds and reads the METRICS setting every
     * minute.
     *
     *   LogFormat "%>s\t%B\t%D\t%m\t%R\t%{Content-Type}o\t%{odq_metrics}n\t%U" opendmtq-metrics
     *
     * A request PHP counted itself (its note odq_metrics is 1) adds only its bytes here. The admin pages' and the API's
     * requests that Apache passes to the admin service (handler proxy-server) are the admin service's to count; they are
     * left out, so that nothing is counted twice.
     */
    public static function readLog($in, ?int $foldEvery = null): void
    {
        $foldEvery = $foldEvery ?? self::FOLD_EVERY;
        @mkdir(self::dir(), 0777, true);
        // The counters' start (the parts' uptime), unless a reader before this one (before a graceful restart) wrote it.
        if (!is_file(self::dir() . '/started')) {
            @file_put_contents(self::dir() . '/started', (string)time());
        }
        $sums = [];
        $wrote = microtime(true);
        $folded = microtime(true);
        $name = 'apache-' . getmypid();
        // The setting is read by a child of its own, so that a database slow to answer never holds the log back (Apache
        // waits on a full pipe, and so would every request).
        $child = self::settingChild(null);
        // Windows has no select on a pipe: there the reader waits for each line, and writes its sums as lines come.
        $select = true;
        while (true) {
            // At most a second's wait for a line, so that the sums go out even when nobody asks for anything.
            $ready = 1;
            if ($select) {
                $r = [$in];
                $w = $e = null;
                $ready = @stream_select($r, $w, $e, 0, (int)(self::LOG_EVERY * 1e6));
                if ($ready === false) {
                    $select = false;
                    $ready = 1;
                }
            }
            if ($ready > 0) {
                $line = fgets($in);
                if ($line === false) {
                    // Apache closed the log: its last sums written, then the end.
                    if ($sums && !self::off()) {
                        self::append($sums, $name);
                    }
                    break;
                }
                self::logLine($sums, $line);
            }
            $now = microtime(true);
            if ($now - $wrote >= self::LOG_EVERY) {
                if ($sums && !self::off()) {
                    self::append($sums, $name);
                }
                $sums = [];
                $wrote = $now;
            }
            if ($now - $folded >= $foldEvery) {
                $folded = $now;
                $child = self::settingChild($child);
                if (!self::off()) {
                    self::fold();
                }
            }
        }
        // The last child's end waited for (it is quick, or its database's time limit ends it).
        if ($child !== null) {
            proc_close($child);
        }
    }

    /* A child that reads the METRICS setting (php metrics.php --setting), unless the one before is still at it. */
    private static function settingChild($child)
    {
        if ($child !== null) {
            if ((proc_get_status($child)['running'] ?? false)) {
                return $child;
            }
            proc_close($child);
        }
        // This file by its name, in its own folder as the child's: on Windows PHP gives a child its command line in the
        // system's code page for programs that are not Unicode (949 on a Korean Windows), and this file's path in UTF-8
        // came out garbled there in a folder with Korean letters ("Could not open input file"); its folder goes over
        // whole, as the child's working folder.
        $p = @proc_open([PHP_BINARY, basename(__FILE__), '--setting'], [0 => ['file', PHP_OS_FAMILY === 'Windows' ? 'NUL' : '/dev/null', 'r'],
            1 => ['file', PHP_OS_FAMILY === 'Windows' ? 'NUL' : '/dev/null', 'w'], 2 => STDERR], $pipes, __DIR__);
        return is_resource($p) ? $p : null;
    }

    /* One line of Apache's log added into $sums (a line in another form is left out). */
    public static function logLine(array &$sums, string $line): void
    {
        $f = explode("\t", rtrim($line, "\r\n"));
        if (count($f) < 8) {
            return;
        }
        // The path last: the only field that may hold a tab is none of these (Apache writes one as \t).
        [$code, $bytes, $us, $method, $handler, $type, $note] = $f;
        $path = implode("\t", array_slice($f, 7));
        // The admin service counts what Apache passes to it.
        if ($handler === 'proxy-server') {
            return;
        }
        if (!preg_match('/^[1-5][0-9][0-9]$/', $code)) {
            return;
        }
        [$part, $route] = self::classify($path, $type);
        // %B is 0 for an answer with no body (a 304, a HEAD), never "-".
        if ((int)$bytes > 0) {
            $sums["hb|$part|$route"] = ($sums["hb|$part|$route"] ?? 0) + (int)$bytes;
        }
        // A request PHP counted itself: its bytes only.
        if ($note === '1') {
            return;
        }
        $method = in_array($method, ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'], true) ? $method : 'other';
        $sums["h|$part|$route|$method|$code"] = ($sums["h|$part|$route|$method|$code"] ?? 0) + 1;
        $seconds = ((int)$us) / 1e6;
        $b = count(self::REQUEST_BOUNDS);
        foreach (self::REQUEST_BOUNDS as $i => $le) {
            if ($seconds <= $le) {
                $b = $i;
                break;
            }
        }
        $sums["hd|$part|$route|b$b"] = ($sums["hd|$part|$route|b$b"] ?? 0) + 1;
        $sums["hd|$part|$route|s"] = ($sums["hd|$part|$route|s"] ?? 0) + max(0, (int)$us);
    }

    /* METRICS read where the pages keep it (the environment first): the off marker written or removed to match. */
    public static function refreshSetting(): void
    {
        $on = self::setting('METRICS', 'on') !== 'off';
        $marker = self::dir() . '/off';
        if ($on) {
            @unlink($marker);
        } else {
            @mkdir(self::dir(), 0777, true);
            @touch($marker);
        }
    }

    // ------------------------------------------------------------------------------------------------ the settings

    /*
     * A behaviour setting: the environment (the Helm chart's, Compose's, .env's on a host install), then the
     * database (ServerState, where the admin pages keep it: name = the setting's key, value = its JSON text), then $default.
     * A database that does not answer gives the default (and the figures go on).
     */
    public static function setting(string $name, string $default): string
    {
        $v = getenv($name, true);
        if ($v === false) {
            $v = getenv($name);
        }
        if ($v !== false && trim($v) !== '') {
            return strtolower(trim($v));
        }
        // An asset replica has no database: its environment or the default, nothing asked of one.
        if (self::parts() === ['assets']) {
            return $default;
        }
        $db = null;
        try {
            // A command line's SQLite file that is not there yet keeps nothing, and is not made by this look.
            $settings = OdqDbSettings::current();
            if (PHP_SAPI === 'cli' && $settings->driver === 'sqlite' && !is_file($settings->path)) {
                return $default;
            }
            $db = self::database();
            $raw = $db->value('SELECT value FROM ServerState WHERE name = :n', [':n' => $name]);
            $kept = is_string($raw) ? json_decode($raw, true) : null;
            if (is_string($kept) && $kept !== '') {
                return strtolower($kept);
            }
        } catch (Throwable $e) {
            // Not prepared yet, or not answering: the default.
        } finally {
            // A command line's own handle is closed at once (a request's closes at its end).
            if ($db !== null && PHP_SAPI === 'cli') {
                $db->close();
            }
        }
        return $default;
    }

    /* The database handle the figures read through: the request's (a scrape), or one of its own (a command line). */
    private static function database(): OdqDb
    {
        return PHP_SAPI === 'cli' ? OdqDb::open(OdqDbSettings::current()->forTool(), 'opendmtq-metrics') : OdqDb::main();
    }

    // ------------------------------------------------------------------------------------------------ the scrape

    /*
     * One scrape of /opendmtq/metrics (server/portal/metrics.php answers with it): [status, headers, body]. 404 while
     * METRICS is off; 403 or 401 for who may not read them (allowed()); else the figures: the folded counters, the
     * parts' version and uptime, and on one PC the admin service's figures (its own and its worker's), fetched over
     * loopback within a second, so that the whole server is in one answer. $server: $_SERVER's form.
     */
    public static function scrape(array $server): array
    {
        $plain = 'Content-Type: text/plain; charset=utf-8';
        if (self::setting('METRICS', 'on') === 'off') {
            // Nothing is written from now on (every request looks at this marker).
            @mkdir(self::dir(), 0777, true);
            @touch(self::dir() . '/off');
            return [404, [$plain, 'Cache-Control: no-store'], "Not Found\n"];
        }
        @unlink(self::dir() . '/off');
        // A part of this server asking (the admin service's worker, for the Cache group's last hour): signed with the
        // internal key, it may always read them, and gets this Apache's own figures only.
        $internal = (string)($server['HTTP_X_OPENDMTQ_INTERNAL'] ?? '');
        $signed = $internal !== '' && self::signed($internal, self::internalKey());
        $ok = $signed ? [true] : self::allowed(self::setting('METRICS_FROM', 'lan'), $server, fn(string $t) => self::tokenWorks($t));
        if (!$ok[0]) {
            self::refusal('not_local');
            $headers = [$plain, 'Cache-Control: no-store'];
            if ($ok[1] === 401) {
                // A scraper is told it needs a token (Prometheus' authorization: credentials of an API token).
                $headers[] = 'WWW-Authenticate: Bearer realm="OpenDMTQ figures"';
                return [401, $headers, "This server's figures are read with an API token that reads figures.\n"
                    . "이 서버의 지표는 지표를 읽는 API 토큰으로 읽습니다.\n"];
            }
            return [403, $headers, "This server's figures are read on its own network, or with an API token that reads figures.\n"
                . "이 서버의 지표는 이 서버의 네트워크에서 읽거나, 지표를 읽는 API 토큰으로 읽습니다.\n"];
        }
        $totals = self::fold() ?? [];
        $open = stripos((string)($server['HTTP_ACCEPT'] ?? ''), 'application/openmetrics-text') !== false;
        $body = self::render($totals, self::ownGauges(), $signed ? [] : self::adminFigures(), $open);
        $type = $open ? 'Content-Type: application/openmetrics-text; version=1.0.0; charset=utf-8'
            : 'Content-Type: text/plain; version=0.0.4; charset=utf-8';
        return [200, [$type, 'Cache-Control: no-store'], $body];
    }

    /* The gauges this Apache gives of itself: which release each of its parts is and runs on, and their uptime. */
    public static function ownGauges(): array
    {
        $version = trim((string)(getenv('OPENDMTQ_VERSION', true) ?: getenv('OPENDMTQ_VERSION')));
        // Only a version's own characters (a value the registry would not take leaves the label empty).
        $version = self::labelOk('version', $version) ? $version : '';
        $database = 'none';
        try {
            $database = match (OdqDbSettings::current()->driver) {
                'sqlite' => 'sqlite',
                'pgsql' => 'postgres',
                'mariadb' => 'mariadb',
                // MySQL's URL may be a MariaDB: the connection says (one the scrape has open already).
                default => PHP_SAPI === 'cli' ? 'mysql' : (OdqDb::main()->dialect() === 'mariadb' ? 'mariadb' : 'mysql'),
            };
        } catch (Throwable $e) {
            // A DATABASE_URL that names nothing usable, or a server that does not answer: none.
        }
        $php = self::labelOk('version', PHP_VERSION) ? PHP_VERSION : '';
        $up = max(0, time() - self::started());
        $gauges = ['opendmtq_build_info' => [], 'opendmtq_uptime_seconds' => []];
        foreach (self::parts() as $part) {
            $gauges['opendmtq_build_info'][] = [[$version, $part, $database, $php, ''], 1];
            $gauges['opendmtq_uptime_seconds'][] = [[$part], $up];
        }
        return $gauges;
    }

    /*
     * The admin service's figures (and its worker's, inside it on one PC) as sample lines by family: fetched from
     * ADMIN_URL's /opendmtq/admin/metrics within a second, signed with the server's internal key. None in Kubernetes,
     * where each pod is scraped on its own, and none when it does not answer in time.
     */
    public static function adminFigures(): array
    {
        $url = (string)(getenv('ADMIN_URL', true) ?: getenv('ADMIN_URL'));
        if ($url === '' || (getenv('KUBERNETES_SERVICE_HOST', true) ?: getenv('KUBERNETES_SERVICE_HOST')) !== false) {
            return [];
        }
        $key = self::internalKey();
        if ($key === '') {
            return [];
        }
        $t = time();
        $ctx = stream_context_create(['http' => ['timeout' => self::ADMIN_SECONDS, 'ignore_errors' => true,
            'header' => "X-OpenDMTQ-Internal: $t:" . hash_hmac('sha256', "metrics:$t", $key) . "\r\nAccept: text/plain\r\n"]]);
        $text = @file_get_contents(rtrim($url, '/') . '/opendmtq/admin/metrics', false, $ctx);
        // Only a 200's text (http_response_header is what the http wrapper says of the answer).
        $status = isset($http_response_header[0]) && preg_match('#^HTTP/\S+\s+200\b#', $http_response_header[0]);
        return is_string($text) && $status ? self::parseFamilies($text) : [];
    }

    /*
     * True when $header (X-OpenDMTQ-Internal: <Unix time>:<hex HMAC-SHA256 of "metrics:<time>" by the internal key>) was
     * made by a part of this server within SIGNED_SECONDS (both languages make and check it alike).
     */
    public static function signed(string $header, string $key, ?int $now = null): bool
    {
        if ($key === '' || !preg_match('/^([0-9]{1,12}):([0-9a-f]{64})$/', trim($header), $m)) {
            return false;
        }
        if (abs(($now ?? time()) - (int)$m[1]) > self::SIGNED_SECONDS) {
            return false;
        }
        return hash_equals(hash_hmac('sha256', 'metrics:' . $m[1], $key), $m[2]);
    }

    /*
     * The server's internal key (ServerKey's internal row, made with the database by the migrations; made here by
     * insert-if-absent and read back only where a database lacks it, so that every part and replica takes the winner's),
     * which signs the one-PC scrape's request to the admin service. '' when the database cannot give it.
     */
    public static function internalKey(?OdqDb $db = null): string
    {
        try {
            $db = $db ?? OdqDb::main();
            $key = $db->value("SELECT secret FROM ServerKey WHERE name = 'internal'");
            if (!is_string($key) || $key === '') {
                // Written only when it is not there (a database the migrations did not make it in): a scrape takes no
                // write lock once it is.
                $db->run('INSERT OR IGNORE INTO ServerKey (name, secret, made_at) VALUES (:n, :s, :t)',
                    [':n' => 'internal', ':s' => bin2hex(random_bytes(32)), ':t' => time()]);
                $key = $db->value("SELECT secret FROM ServerKey WHERE name = 'internal'");
            }
            return is_string($key) ? $key : '';
        } catch (Throwable $e) {
            return '';
        }
    }

    // ------------------------------------------------------------------------------------------------ who may read

    /*
     * Whether a scrape may read the figures: an API token that reads figures always may (from anywhere);
     * without one, METRICS_FROM says who: local (the server PC: loopback, or the stack's gateway under ADMIN_LOCAL=gateway,
     * as the admin pages), lan (and the private addresses: a cluster's Prometheus scrapes pods' addresses), token (nobody
     * without a token). A visit a proxy passed on (one of its headers) is never local nor the network's.
     * [true] or [false, 401 | 403, why]. $tokenWorks: fn(string $token): bool.
     */
    public static function allowed(string $from, array $server, callable $tokenWorks): array
    {
        $auth = (string)($server['HTTP_AUTHORIZATION'] ?? $server['REDIRECT_HTTP_AUTHORIZATION'] ?? '');
        if (preg_match('/^Bearer\s+(\S+)\s*$/i', $auth, $m)) {
            // A token sent is a token checked: a wrong or revoked one is refused even where the address would do.
            return $tokenWorks($m[1]) ? [true] : [false, 401, 'token'];
        }
        $addr = (string)($server['REMOTE_ADDR'] ?? '');
        $forwarded = false;
        foreach (self::FORWARDED as $h) {
            $forwarded = $forwarded || (string)($server[$h] ?? '') !== '';
        }
        $local = !$forwarded && self::isLocal($addr);
        $lan = !$forwarded && ($local || self::isPrivate($addr));
        $ok = match ($from) {
            'local' => $local,
            'token' => false,
            default => $lan,
        };
        return $ok ? [true] : [false, $from === 'token' ? 401 : 403, 'not_local'];
    }

    /* The server PC's own visit: loopback, or the stack network's gateway where ADMIN_LOCAL=gateway says Docker Engine
       passes this PC's visits from it (server/entrypoint.sh's rule for the admin pages). */
    public static function isLocal(string $addr): bool
    {
        $addr = self::plainAddress($addr);
        if ($addr === '::1' || (filter_var($addr, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) && str_starts_with($addr, '127.'))) {
            return true;
        }
        $mode = getenv('ADMIN_LOCAL', true) ?: getenv('ADMIN_LOCAL');
        $doors = getenv('EDGE_DOORS', true) ?: getenv('EDGE_DOORS');
        return $mode === 'gateway' && ($doors === false || $doors === '' || $doors === 'yes') && $addr !== ''
            && $addr === self::gateway();
    }

    /* A private address of the local network: 10/8, 172.16/12, 192.168/16, link-local, IPv6's unique local and link-local. */
    public static function isPrivate(string $addr): bool
    {
        $addr = self::plainAddress($addr);
        $packed = @inet_pton($addr);
        if ($packed === false) {
            return false;
        }
        if (strlen($packed) === 4) {
            $b = array_values(unpack('C4', $packed));
            return $b[0] === 10 || ($b[0] === 172 && $b[1] >= 16 && $b[1] <= 31) || ($b[0] === 192 && $b[1] === 168)
                || ($b[0] === 169 && $b[1] === 254);
        }
        $first = ord($packed[0]);
        // fc00::/7 (unique local), fe80::/10 (link-local).
        return ($first & 0xfe) === 0xfc || ($first === 0xfe && (ord($packed[1]) & 0xc0) === 0x80);
    }

    /* An IPv4 address written as IPv6 (::ffff:192.168.1.10) as the IPv4 address it is. */
    private static function plainAddress(string $addr): string
    {
        return preg_match('/^::ffff:([0-9.]+)$/i', $addr, $m) ? $m[1] : $addr;
    }

    /* The default route's gateway, from the kernel's table (Linux: hexadecimal, its bytes in reverse order), or ''. */
    private static function gateway(): string
    {
        foreach (@file('/proc/net/route', FILE_IGNORE_NEW_LINES) ?: [] as $line) {
            $f = preg_split('/\s+/', trim($line));
            if (($f[1] ?? '') === '00000000' && preg_match('/^[0-9A-Fa-f]{8}$/', $f[2] ?? '')) {
                return implode('.', array_reverse(array_map('hexdec', str_split($f[2], 2))));
            }
        }
        return '';
    }

    /*
     * True when $sent is an API token of this server that reads figures (scope metrics, read or write) and works now: the
     * owner's while the owner's account has a password, an account's while it is there, enabled, with admin rights, and
     * the same account its token was made for (tools/opendmtq_tools/admin/tokens.py's rule).
     */
    public static function tokenWorks(string $sent, ?OdqDb $db = null): bool
    {
        if (!preg_match('/^odq_([0-9a-f]{12})_[A-Za-z0-9_-]{43}$/', $sent, $m)) {
            return false;
        }
        try {
            $db = $db ?? self::database();
            $row = $db->row('SELECT scope, hash, admin, owner, admin_since FROM ApiToken WHERE id = :id', [':id' => $m[1]]);
            if ($row === null || !hash_equals((string)$row['hash'], hash('sha256', $sent))
                || !in_array($row['scope'], ['metrics', 'read', 'write'], true)) {
                return false;
            }
            if ((int)$row['owner'] === 1) {
                // The owner's account from .env, as the admin pages keep it beside the database (ServerKey's owner row:
                // {"name", "pass"}, the password's hash): its token works while that account has a password.
                $owner = json_decode((string)$db->value("SELECT secret FROM ServerKey WHERE name = 'owner'"), true);
                return is_array($owner) && is_string($owner['pass'] ?? null) && $owner['pass'] !== '';
            }
            $account = $db->row('SELECT admin, admin_until, off, created_at FROM SiteUser WHERE name = :n', [':n' => (string)$row['admin']]);
            // (Rights that a sign-in service's rules gave have an end.)
            return $account !== null && (int)$account['admin'] === 1 && (int)$account['off'] === 0
                && ($account['admin_until'] === null || (int)$account['admin_until'] > time())
                && $row['admin_since'] !== null && (int)$account['created_at'] === (int)$row['admin_since'];
        } catch (Throwable $e) {
            // A database that cannot say: no token works now.
            return false;
        }
    }

    // ------------------------------------------------------------------------------------------------ exposition

    /* The parts this Apache serves (ROLE: all, the default, is every server role; api is all's older name). */
    public static function parts(): array
    {
        $role = getenv('ROLE', true) ?: getenv('ROLE') ?: 'all';
        return in_array($role, ['game', 'site', 'live', 'assets'], true) ? [$role] : ['game', 'site', 'live', 'assets'];
    }

    /*
     * The text a scraper reads: every metric of the registry with its help and type, the folded series ($totals), the
     * gauges ($gauges: name => [[labels], value]...) and series another part gave ($extra: family => sample lines), in
     * Prometheus' text format, or OpenMetrics' ($open).
     */
    public static function render(array $totals, array $gauges = [], array $extra = [], bool $open = false): string
    {
        $r = self::registry();
        // The totals by metric: [label values] => number, and a histogram's buckets and sums.
        $by = [];
        foreach ($totals as $key => $n) {
            $parts = explode('|', $key);
            $m = $r['byCode'][$parts[0]] ?? null;
            if ($m === null) {
                continue;
            }
            $count = count($m['labels']);
            $values = array_slice($parts, 1, $count);
            $id = implode('|', $values);
            if ($m['type'] === 'histogram') {
                $tail = $parts[1 + $count] ?? '';
                $by[$m['name']][$id]['labels'] = $values;
                if ($tail === 's') {
                    $by[$m['name']][$id]['sum'] = ($by[$m['name']][$id]['sum'] ?? 0) + $n;
                } else {
                    $by[$m['name']][$id]['b'][(int)substr($tail, 1)] = $n;
                }
            } else {
                $by[$m['name']][$id] = ['labels' => $values, 'value' => $n];
            }
        }
        $out = [];
        foreach ($r['metrics'] as $m) {
            $name = $m['name'];
            $names = array_map(fn($l) => $l[0], $m['labels']);
            // OpenMetrics names a counter's family without its _total, which its samples keep.
            $family = $open && $m['type'] === 'counter' && str_ends_with($name, '_total') ? substr($name, 0, -6) : $name;
            $out[] = "# HELP $family " . self::escapeHelp($m['help']);
            $out[] = "# TYPE $family {$m['type']}";
            if ($m['type'] === 'histogram') {
                $bounds = $r['buckets'][$m['buckets']];
                foreach (self::sorted($by[$name] ?? []) as $h) {
                    $cum = 0;
                    foreach ($bounds as $i => $le) {
                        $cum += $h['b'][$i] ?? 0;
                        $out[] = $name . '_bucket' . self::labels($names, $h['labels'], ['le' => self::number((float)$le)]) . " $cum";
                    }
                    $cum += $h['b'][count($bounds)] ?? 0;
                    $out[] = $name . '_bucket' . self::labels($names, $h['labels'], ['le' => '+Inf']) . " $cum";
                    $out[] = $name . '_sum' . self::labels($names, $h['labels']) . ' ' . self::number(($h['sum'] ?? 0) / 1e6);
                    $out[] = $name . '_count' . self::labels($names, $h['labels']) . " $cum";
                }
            } else {
                // The folded counters and the gauges given, one series list, in one order.
                $series = $by[$name] ?? [];
                foreach ($gauges[$name] ?? [] as [$values, $value]) {
                    $series[implode('|', $values)] = ['labels' => $values, 'value' => $value];
                }
                foreach (self::sorted($series) as $s) {
                    $out[] = $name . self::labels($names, $s['labels']) . ' ' . self::number($s['value']);
                }
            }
            foreach ($extra[$name] ?? [] as $line) {
                $out[] = $line;
            }
        }
        if ($open) {
            $out[] = '# EOF';
        }
        return implode("\n", $out) . "\n";
    }

    /* A family's series in the order of their label values, value by value, byte for byte (as Python sorts its tuples:
       both languages write one text for the same figures). */
    private static function sorted(array $series): array
    {
        usort($series, function (array $a, array $b): int {
            foreach ($a['labels'] as $i => $v) {
                $c = strcmp((string)$v, (string)($b['labels'][$i] ?? ''));
                if ($c !== 0) {
                    return $c;
                }
            }
            return count($a['labels']) <=> count($b['labels']);
        });
        return $series;
    }

    /* {a="x",b="y"} from the label names and values (and any more, such as le), or '' when there are none. */
    private static function labels(array $names, array $values, array $more = []): string
    {
        $pairs = [];
        foreach ($names as $i => $n) {
            $pairs[] = $n . '="' . self::escapeValue((string)($values[$i] ?? '')) . '"';
        }
        foreach ($more as $n => $v) {
            $pairs[] = $n . '="' . self::escapeValue($v) . '"';
        }
        return $pairs ? '{' . implode(',', $pairs) . '}' : '';
    }

    /* A number as both languages write it: an integer as it is, a real in its shortest exact form with a point (1.0). */
    public static function number($v): string
    {
        if (is_int($v)) {
            return (string)$v;
        }
        $f = (float)$v;
        if (is_nan($f)) {
            return 'NaN';
        }
        if (is_infinite($f)) {
            return $f > 0 ? '+Inf' : '-Inf';
        }
        // var_export writes a float's shortest exact form, with ".0" for a whole one, as Python's repr does; both write an
        // exponent for some (1.0E-6 here, 1e-06 there), which goes into plain decimals, so that one text comes of both.
        return self::plain(var_export($f, true));
    }

    /* A number's shortest form without its exponent: 1.0E-6 is 0.000001, 1.0E+20 is 100000000000000000000.0. */
    public static function plain(string $s): string
    {
        if (!preg_match('/^(-?)([0-9]+)(?:\.([0-9]*))?[eE]([-+]?[0-9]+)$/', $s, $m)) {
            return $s;
        }
        [, $sign, $whole, $fraction, $exp] = $m + [3 => ''];
        $digits = $whole . $fraction;
        // Where the point goes in the digits once the exponent is applied.
        $point = strlen($whole) + (int)$exp;
        if ($point <= 0) {
            $out = '0.' . str_repeat('0', -$point) . $digits;
        } elseif ($point >= strlen($digits)) {
            $out = $digits . str_repeat('0', $point - strlen($digits)) . '.0';
        } else {
            $out = substr($digits, 0, $point) . '.' . substr($digits, $point);
        }
        // No zeros at either end that say nothing (one digit stays on each side of the point).
        $out = ltrim($out, '0');
        $out = ($out === '' || $out[0] === '.') ? '0' . $out : $out;
        $out = rtrim($out, '0');
        return $sign . (str_ends_with($out, '.') ? $out . '0' : $out);
    }

    /* A label's value as the format writes it: backslash, quote and line end escaped. */
    private static function escapeValue(string $v): string
    {
        return str_replace(["\\", '"', "\n"], ["\\\\", '\\"', '\\n'], $v);
    }

    /* A help line as the format writes it: backslash and line end escaped. */
    private static function escapeHelp(string $v): string
    {
        return str_replace(["\\", "\n"], ["\\\\", '\\n'], $v);
    }

    /*
     * Another part's figures (the admin service's, over loopback on one PC) as sample lines by family, from its text in
     * Prometheus' format: only the families the registry names, only samples whose labels it takes.
     */
    public static function parseFamilies(string $text): array
    {
        $r = self::registry();
        $out = [];
        foreach (preg_split('/\r?\n/', $text) as $line) {
            if ($line === '' || $line[0] === '#') {
                continue;
            }
            if (!preg_match('/^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+(\S+)(?:\s+\S+)?$/', $line, $m)) {
                continue;
            }
            $sample = $m[1];
            // A histogram's sample is its family's with _bucket, _sum or _count after it.
            $family = $sample;
            if (!isset($r['byName'][$family])) {
                $family = preg_replace('/_(?:bucket|sum|count)$/', '', $sample);
                if (!isset($r['byName'][$family]) || $r['byName'][$family]['type'] !== 'histogram') {
                    continue;
                }
            }
            $out[$family][] = $line;
        }
        return $out;
    }
}

// Run as Apache's piped log ("|php .../metrics.php --log"): reads the log until Apache closes it. --setting: the log
// reader's child, which reads METRICS where the pages keep it and writes the off marker to match.
if (PHP_SAPI === 'cli' && realpath((string)($_SERVER['argv'][0] ?? '')) === __FILE__) {
    if (in_array('--log', $_SERVER['argv'], true)) {
        OdqMetrics::readLog(STDIN);
    } elseif (in_array('--setting', $_SERVER['argv'], true)) {
        OdqMetrics::refreshSetting();
    }
}

<?php
/*
 * The cache: none by default, and then every call is a miss that costs nothing; with CACHE_URL set, a
 * Redis-protocol store (Valkey 7.2 and later, Redis 7 and later) the replicas share. It holds only what the database can
 * give again (the computed boards, figures, sign-in tries, leases, presence): emptying it loses time, never a score, a
 * currency, an item or a setting. Every failure of the store is a miss for the caller, counted and logged at most once
 * a minute, never thrown; a store that failed is left alone for 10 seconds (a marker in the run folder every request
 * looks at first), so that an address that dropped costs one connect's wait per 10 seconds, not one per request.
 *
 *   OdqCache::main()->kept($name, $stamp, $make, $ttl, $without)   a board kept under the rankings' change number
 *   ->get($key), ->set($key, $value, $ttl), ->delete($key)          text values under this server's keys
 *   ->incr($key, $ttl)                                              a counter with its expiry (sign-in tries)
 *   ->lease($name, $holder, $ms), ->release($name, $holder)         one holder at a time, the store's own expiry
 *   ->state(), ->why(), ->info(), ->empty()                         readiness, the Cache group, the metrics
 *
 * Keys are <prefix><db_id>:<key>: the prefix (CACHE_URL's prefix=, opendmtq: by default) lets two servers share one store,
 * db_id (ServerState's, a random id made with the database) keeps another database's boards out (one deleted and made
 * again starts its change number from 0).
 *
 * CACHE_URL, in DATABASE_URL's forms (both cache layers parse it alike: server/schema/settings.json's cache_examples run
 * in each language's test):
 *   redis://[user[:password]@]host[:6379][/database]   plain TCP
 *   rediss://...                                       TLS, the store's certificate checked (tls=on: not checked)
 *   ?prefix=opendmtq:&tls=off|on|verify&ca=PATH&cert=PATH&key=PATH&connect_timeout=0.05&timeout=0.1
 * The password from CACHE_PASSWORD_FILE (its first line), else CACHE_PASSWORD, else the URL's own; a client key's
 * password from CACHE_KEY_PASSWORD_FILE, else CACHE_KEY_PASSWORD.
 */

require_once __DIR__ . '/resp.php';
// A password's file read as the database's are (OdqDbSettings::installFile: relative from the install's folder).
require_once __DIR__ . '/settings.php';

/* A CACHE_URL (or one of its passwords' files) that names nothing the cache can use: $why says which part. */
final class OdqCacheSettingsError extends RuntimeException
{
    // url_scheme, url_host, url_port, url_db, url_option, url_value, url_cert, password_file, key_password_file: the same
    // in both languages.
    public string $why;

    public function __construct(string $why, string $message)
    {
        parent::__construct($message);
        $this->why = $why;
    }
}

final class OdqCacheSettings
{
    // none (no cache) or redis (a Redis-protocol store).
    public string $kind = 'none';
    // The store's address and port, its database number, the ACL user (empty: the store's default user).
    public string $host = '';
    public int $port = 0;
    public int $db = 0;
    public string $user = '';
    // Never shown, never in a log line; where it came from: file, env, url or '' (none).
    public string $password = '';
    public string $passwordFrom = '';
    // off (plain TCP), on (TLS, the certificate not checked), verify (TLS, checked against ca or the system's, and the name).
    public string $tls = 'off';
    public string $ca = '';
    // A client certificate and its key (both or neither), and the key's password with where it came from (file, env, '').
    public string $cert = '';
    public string $key = '';
    public string $keyPassword = '';
    public string $keyPasswordFrom = '';
    // Before every key; letters, digits and . _ : - only, so that it is also a pattern of its own in SCAN and an ACL.
    public string $prefix = 'opendmtq:';
    // Seconds: to connect (TLS's handshake with it), and for every read and write after it.
    public float $connectTimeout = 0.05;
    public float $timeout = 0.1;

    // The options after "?", each with what it takes: a list of values, 'text' (any but none), 'seconds', 'prefix'.
    private const OPTIONS = ['prefix' => 'prefix', 'tls' => ['off', 'on', 'verify'], 'ca' => 'text', 'cert' => 'text',
        'key' => 'text', 'connect_timeout' => 'seconds', 'timeout' => 'seconds'];
    // The environment's names the settings come from (the Python layer reads the same ones).
    public const NAMES = ['CACHE_URL', 'CACHE_PASSWORD', 'CACHE_PASSWORD_FILE', 'CACHE_KEY_PASSWORD', 'CACHE_KEY_PASSWORD_FILE'];

    /* The settings of this process: its environment (the real one first, then Apache's own, as odq_env() reads them). */
    public static function current(): OdqCacheSettings
    {
        $env = [];
        foreach (self::NAMES as $name) {
            $value = getenv($name, true);
            if ($value === false) {
                $value = getenv($name);
            }
            if ($value !== false) {
                $env[$name] = $value;
            }
        }
        // The install's folder, which a relative password's file is read from (secret()).
        $root = getenv('OPENDMTQ_ROOT', true) ?: getenv('OPENDMTQ_ROOT');
        if ($root !== false && $root !== '') {
            $env['OPENDMTQ_ROOT'] = $root;
        }
        return self::parse($env);
    }

    /* The settings $env (name => value, as the environment has them) gives; unset or empty CACHE_URL: none. */
    public static function parse(array $env): OdqCacheSettings
    {
        $s = new OdqCacheSettings();
        $url = trim((string)($env['CACHE_URL'] ?? ''));
        if ($url === '') {
            return $s;
        }
        $colon = strpos($url, ':');
        $scheme = $colon === false ? '' : strtolower(substr($url, 0, $colon));
        if (!in_array($scheme, ['redis', 'rediss'], true) || substr($url, $colon, 3) !== '://') {
            throw new OdqCacheSettingsError('url_scheme', 'CACHE_URL names no store this server works with: it starts with '
                . 'redis:// or rediss://');
        }
        $s->kind = 'redis';
        // rediss:// is TLS with the certificate checked unless tls= says otherwise; redis:// is plain unless tls= says so.
        $s->tls = $scheme === 'rediss' ? 'verify' : 'off';
        $rest = substr($url, $colon + 3);
        // The options: from the first "?" that an option's name and "=" follow (a password may hold a "?", an option's
        // value an "@"), else none.
        $query = '';
        if (preg_match('/\?(?=(?:' . implode('|', array_keys(self::OPTIONS)) . ')=)/', $rest, $m, PREG_OFFSET_CAPTURE)) {
            $query = substr($rest, $m[0][1] + 1);
            $rest = substr($rest, 0, $m[0][1]);
        }
        // The account: everything before the last "@" of what is left (a password may hold "@", "/", "?" or "#").
        $at = strrpos($rest, '@');
        if ($at !== false) {
            $account = substr($rest, 0, $at);
            $rest = substr($rest, $at + 1);
            $c = strpos($account, ':');
            $s->user = rawurldecode($c === false ? $account : substr($account, 0, $c));
            if ($c !== false && substr($account, $c + 1) !== '') {
                $s->password = rawurldecode(substr($account, $c + 1));
                $s->passwordFrom = 'url';
            }
        }
        // A "?" that no option follows ends the address too (an unknown option is said below).
        $q = strpos($rest, '?');
        if ($q !== false) {
            $query = substr($rest, $q + 1) . ($query !== '' ? "&$query" : '');
            $rest = substr($rest, 0, $q);
        }
        // The database's number after the first "/" (none, or nothing after it: 0).
        $slash = strpos($rest, '/');
        $hostPort = $slash === false ? $rest : substr($rest, 0, $slash);
        $dbText = $slash === false ? '' : substr($rest, $slash + 1);
        // [IPv6]:port, host:port, or a host alone.
        if (str_starts_with($hostPort, '[')) {
            $end = strpos($hostPort, ']');
            if ($end === false) {
                throw new OdqCacheSettingsError('url_host', 'CACHE_URL has an address that opens "[" and does not close it');
            }
            $s->host = substr($hostPort, 1, $end - 1);
            $portText = substr($hostPort, $end + 1);
            $portText = str_starts_with($portText, ':') ? substr($portText, 1) : ($portText === '' ? '' : '!');
        } else {
            $c = strrpos($hostPort, ':');
            $s->host = rawurldecode($c === false ? $hostPort : substr($hostPort, 0, $c));
            $portText = $c === false ? '' : substr($hostPort, $c + 1);
        }
        if ($s->host === '') {
            throw new OdqCacheSettingsError('url_host', 'CACHE_URL names no address of the store');
        }
        if ($portText === '') {
            $s->port = 6379;
        } elseif (preg_match('/^[0-9]{1,5}$/', $portText) && (int)$portText >= 1 && (int)$portText <= 65535) {
            $s->port = (int)$portText;
        } else {
            throw new OdqCacheSettingsError('url_port', "CACHE_URL has a port that is no number from 1 to 65535: $portText");
        }
        if ($dbText !== '') {
            if (!preg_match('/^[0-9]{1,5}$/', $dbText)) {
                throw new OdqCacheSettingsError('url_db', "CACHE_URL has a database that is no number: $dbText");
            }
            $s->db = (int)$dbText;
        }
        $tlsSet = null;
        foreach ($query === '' ? [] : explode('&', $query) as $pair) {
            $eq = strpos($pair, '=');
            $key = rawurldecode($eq === false ? $pair : substr($pair, 0, $eq));
            $value = rawurldecode($eq === false ? '' : substr($pair, $eq + 1));
            if (!array_key_exists($key, self::OPTIONS)) {
                throw new OdqCacheSettingsError('url_option', "CACHE_URL has an option this server does not know: $key");
            }
            $takes = self::OPTIONS[$key];
            $ok = match (true) {
                is_array($takes) => in_array($value, $takes, true),
                $takes === 'seconds' => self::seconds($value) !== null,
                $takes === 'prefix' => preg_match('/^[A-Za-z0-9._:-]{1,64}$/', $value) === 1,
                default => $value !== '',
            };
            if (!$ok) {
                throw new OdqCacheSettingsError('url_value', "CACHE_URL's option $key has a value it does not take: $value");
            }
            match ($key) {
                'prefix' => $s->prefix = $value,
                'tls' => $tlsSet = $value,
                'ca' => $s->ca = $value,
                'cert' => $s->cert = $value,
                'key' => $s->key = $value,
                'connect_timeout' => $s->connectTimeout = self::seconds($value),
                'timeout' => $s->timeout = self::seconds($value),
            };
        }
        if ($tlsSet !== null) {
            // rediss:// is TLS itself: a tls=off with it says two things at once.
            if ($scheme === 'rediss' && $tlsSet === 'off') {
                throw new OdqCacheSettingsError('url_value', 'CACHE_URL is rediss:// (TLS) with tls=off: write redis:// for a '
                    . 'connection without TLS');
            }
            $s->tls = $tlsSet;
        }
        // A client certificate and its key go together, and need TLS.
        if (($s->cert === '') !== ($s->key === '')) {
            throw new OdqCacheSettingsError('url_cert', 'CACHE_URL names a client certificate without its key, or a key without '
                . 'its certificate: cert= and key= go together');
        }
        if ($s->cert !== '' && $s->tls === 'off') {
            throw new OdqCacheSettingsError('url_cert', 'CACHE_URL names a client certificate on a connection without TLS: '
                . 'rediss:// or tls=on');
        }
        // The password: its file's first line, else its variable, else the URL's.
        [$password, $from] = self::secret($env, 'CACHE_PASSWORD', 'password_file');
        if ($from !== '') {
            [$s->password, $s->passwordFrom] = [$password, $from];
        }
        // The key's password, the same way (never in the URL).
        [$s->keyPassword, $s->keyPasswordFrom] = self::secret($env, 'CACHE_KEY_PASSWORD', 'key_password_file');
        return $s;
    }

    /* A number of seconds as an option writes it (0.001 to 60, at most three decimals), or null. */
    private static function seconds(string $text): ?float
    {
        if (!preg_match('/^[0-9]{1,2}(?:\.[0-9]{1,3})?$/', $text)) {
            return null;
        }
        $s = (float)$text;
        return $s > 0 && $s <= 60 ? $s : null;
    }

    /* A secret from <name>_FILE's first line, else <name>: [value, 'file' | 'env' | ''] ($why for a file not there). */
    private static function secret(array $env, string $name, string $why): array
    {
        // A relative file from the install's folder, as the database's (OdqDbSettings::installFile).
        $file = OdqDbSettings::installFile((string)($env[$name . '_FILE'] ?? ''), $env);
        if ($file !== '') {
            $text = @file_get_contents($file);
            if ($text === false) {
                throw new OdqCacheSettingsError($why, "cannot read {$name}_FILE: $file");
            }
            return [preg_split('/\r?\n/', $text, 2)[0], 'file'];
        }
        if ((string)($env[$name] ?? '') !== '') {
            return [(string)$env[$name], 'env'];
        }
        return ['', ''];
    }

    /* The store as the pages and the logs show it: rediss://opendmtq@192.168.1.30:6379/0, never a password. */
    public function shown(): string
    {
        if ($this->kind === 'none') {
            return '';
        }
        $host = str_contains($this->host, ':') ? "[{$this->host}]" : $this->host;
        return ($this->tls === 'off' ? 'redis' : 'rediss') . '://' . ($this->user !== '' ? rawurlencode($this->user) . '@' : '')
            . "$host:{$this->port}/{$this->db}";
    }

    /* The options of the RESP client (resp.php) for this store. */
    public function respOptions(): array
    {
        return ['host' => $this->host, 'port' => $this->port, 'tls' => $this->tls, 'ca' => $this->ca, 'cert' => $this->cert,
            'key' => $this->key, 'key_password' => $this->keyPassword, 'user' => $this->user, 'password' => $this->password,
            'db' => $this->db, 'connect_timeout' => $this->connectTimeout, 'timeout' => $this->timeout, 'persistent' => true];
    }

    /* Every setting as the examples' table (settings.json's cache_examples) writes them, the made-up passwords included. */
    public function described(): array
    {
        return ['kind' => $this->kind, 'host' => $this->host, 'port' => $this->port, 'db' => $this->db, 'user' => $this->user,
            'password' => $this->password, 'password_from' => $this->passwordFrom, 'tls' => $this->tls, 'ca' => $this->ca,
            'cert' => $this->cert, 'key' => $this->key, 'key_password' => $this->keyPassword,
            'key_password_from' => $this->keyPasswordFrom, 'prefix' => $this->prefix,
            'connect_timeout' => $this->connectTimeout, 'timeout' => $this->timeout, 'shown' => $this->shown()];
    }
}

final class OdqCache
{
    // How long a store that failed is left alone: one connect's wait per this long, not one per request.
    public const AWAY_SECONDS = 10;
    // A failure is written to the log at most this often (the counter counts every one).
    public const LOG_SECONDS = 60;
    // How long one replica may take to make a board while the others wait for it (the lock's own expiry), and how often
    // a waiting one looks again.
    public const MAKE_MS = 5000;
    public const WAIT_STEP_US = 25000;

    // The lease's taking: the holder's own renews it, a free one is taken, another's is left (one round trip).
    private const LUA_LEASE = "local v = redis.call('GET', KEYS[1]) if v == ARGV[1] then redis.call('PEXPIRE', KEYS[1], ARGV[2]) "
        . "return 1 end if v then return 0 end redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2]) return 1";
    // A lease or a lock given back only by its own holder: compare and delete in one step.
    private const LUA_RELEASE = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end";

    // The settings (kind none without a cache), or the error a CACHE_URL that names nothing usable gave.
    private ?OdqCacheSettings $settings;
    private ?OdqCacheSettingsError $settingsError;
    // The client, made at the first use.
    private ?OdqResp $resp = null;
    // The database's id under every key (null until read; '' when it cannot be read: no key, so no use of the store).
    private ?string $dbId = null;
    // What the last failure said (the reason the RESP client gave), for the Cache group and readiness.
    private string $why = '';
    // The run folder, where the away marker is.
    private string $run;
    // The request's own handle.
    private static ?OdqCache $main = null;

    private function __construct(?OdqCacheSettings $settings, ?OdqCacheSettingsError $error, string $run)
    {
        $this->settings = $settings;
        $this->settingsError = $error;
        $this->run = rtrim($run, '/\\');
        // A CACHE_URL that names nothing usable: down with its reason, never a store.
        if ($error !== null) {
            $this->why = $error->why;
        }
    }

    /* The request's handle, on the server's own settings (CACHE_URL unset: none, every call a miss costing nothing). */
    public static function main(): OdqCache
    {
        if (self::$main === null) {
            try {
                self::$main = new OdqCache(OdqCacheSettings::current(), null, self::runDir());
            } catch (OdqCacheSettingsError $e) {
                self::$main = new OdqCache(null, $e, self::runDir());
            }
        }
        return self::$main;
    }

    /* A handle of its own, for a tool or a test ($run: the folder of its away marker). */
    public static function open(OdqCacheSettings $settings, ?string $run = null): OdqCache
    {
        return new OdqCache($settings, null, $run ?? self::runDir());
    }

    /* The server's run folder (OPENDMTQ_RUN, as config.php's odq_run_dir() reads it). */
    public static function runDir(): string
    {
        $run = getenv('OPENDMTQ_RUN', true);
        if ($run === false || $run === '') {
            $run = getenv('OPENDMTQ_RUN');
        }
        return rtrim($run === false || $run === '' ? '/var/opendmtq/run' : $run, '/\\');
    }

    /* The settings it runs on (null when CACHE_URL named nothing usable). */
    public function settings(): ?OdqCacheSettings
    {
        return $this->settings;
    }

    /* True when a store is set (a CACHE_URL that names nothing usable counts: it is set, and down). */
    public function on(): bool
    {
        return $this->settingsError !== null || ($this->settings !== null && $this->settings->kind !== 'none');
    }

    /* True when the store may be asked now: set, usable, and not left alone after a failure. */
    public function usable(): bool
    {
        return $this->settings !== null && $this->settings->kind !== 'none' && !$this->away();
    }

    /* none (no cache), ok (it answers now) or down (it failed, or failed within the last 10 seconds): readiness's word. */
    public function state(): string
    {
        if (!$this->on()) {
            return 'none';
        }
        if (!$this->usable()) {
            return 'down';
        }
        try {
            return $this->client()->command('PING') === 'PONG' ? 'ok' : 'down';
        } catch (OdqRespError $e) {
            $this->failed($e, 'get');
            return 'down';
        }
    }

    /* What the last failure was (refused, name, timeout, certificate, login, permission, ..., or a CACHE_URL's error). */
    public function why(): string
    {
        // Left alone after another process's failure: the reason that process gave is in the marker.
        if ($this->why === '' && $this->settings !== null && $this->away()) {
            $this->why = trim((string)@file_get_contents($this->marker())) ?: 'other';
        }
        return $this->why;
    }

    /* The id of the database under every key (tests and tools that have it give it; else read from ServerState once). */
    public function useDbId(string $id): void
    {
        $this->dbId = $id;
    }

    /* The key as the store holds it: <prefix><db_id>:<key>. */
    public function key(string $key): string
    {
        return $this->settings->prefix . $this->dbId() . ':' . $key;
    }

    /* A text value, or null (none there, no cache, or the store failed). */
    public function get(string $key): ?string
    {
        if (!$this->ready('get')) {
            return null;
        }
        try {
            $value = $this->client()->command('GET', $this->key($key));
            $this->count('get', $value === null ? 'miss' : 'hit');
            return $value;
        } catch (OdqRespError $e) {
            $this->failed($e, 'get');
            return null;
        }
    }

    /* Keeps a text value for $ttl seconds: true when the store took it. */
    public function set(string $key, string $value, int $ttl): bool
    {
        if (!$this->ready('set')) {
            return false;
        }
        try {
            $ok = $this->client()->command('SET', $this->key($key), $value, 'EX', (string)max(1, $ttl)) === 'OK';
            $this->count('set', 'ok');
            return $ok;
        } catch (OdqRespError $e) {
            $this->failed($e, 'set');
            return false;
        }
    }

    /* Forgets a value: true when the store answered (whether or not it was there). */
    public function delete(string $key): bool
    {
        if (!$this->ready('delete')) {
            return false;
        }
        try {
            $this->client()->command('UNLINK', $this->key($key));
            $this->count('delete', 'ok');
            return true;
        } catch (OdqRespError $e) {
            $this->failed($e, 'delete');
            return false;
        }
    }

    /*
     * A counter with its expiry: INCR, and an expiry only when the key has none (EXPIRE NX), in one round trip, so that a
     * process that dies after the INCR still leaves it set and no lockout lasts for good. The count, or null when the
     * cache cannot count (none, or the store failed: the caller counts in the database then).
     */
    public function incr(string $key, int $ttl): ?int
    {
        if (!$this->ready('incr')) {
            return null;
        }
        try {
            $k = $this->key($key);
            [$n, $e] = $this->client()->pipeline([['INCR', $k], ['EXPIRE', $k, (string)max(1, $ttl), 'NX']]);
            foreach ([$n, $e] as $reply) {
                if ($reply instanceof OdqRespError) {
                    throw $reply;
                }
            }
            $this->count('incr', 'ok');
            return (int)$n;
        } catch (OdqRespError $e) {
            $this->failed($e, 'incr');
            return null;
        }
    }

    /*
     * A lease for $holder for $ms milliseconds, ending by the store's own clock: taken when free, renewed when $holder has
     * it, refused when another has it (true, true, false). Null when the cache cannot say (the caller takes the database's
     * Lease row then).
     */
    public function lease(string $name, string $holder, int $ms): ?bool
    {
        if (!$this->ready('lease')) {
            return null;
        }
        try {
            $got = $this->client()->command('EVAL', self::LUA_LEASE, '1', $this->key("lease:$name"), $holder, (string)max(1, $ms));
            $this->count('lease', 'ok');
            return (int)$got === 1;
        } catch (OdqRespError $e) {
            $this->failed($e, 'lease');
            return null;
        }
    }

    /* Gives a lease back if $holder still has it: true when it did, false when it had not, null when the store failed. */
    public function release(string $name, string $holder): ?bool
    {
        if (!$this->ready('lease')) {
            return null;
        }
        try {
            $gone = $this->client()->command('EVAL', self::LUA_RELEASE, '1', $this->key("lease:$name"), $holder);
            $this->count('lease', 'ok');
            return (int)$gone === 1;
        } catch (OdqRespError $e) {
            $this->failed($e, 'lease');
            return null;
        }
    }

    /*
     * A board kept under the rankings' change number: taken from the store while the number it was made at
     * is not below $stamp (the number this request read from the database, never one from the cache); else one replica
     * makes it under a short lock while the others wait for it (up to 5 seconds, then they make their own), and it is
     * kept for $ttl seconds. Without a usable store: $without() (the run folder's way, as before a cache) or $make().
     * $make's own exceptions go up as they are. What it made while a read of the database failed is this request's alone: it
     * is returned and not kept, as the read that failed may have answered with nothing.
     */
    public function kept(string $name, int $stamp, callable $make, int $ttl = 3600, ?callable $without = null)
    {
        if (!$this->ready('get')) {
            return $without !== null ? $without() : $make();
        }
        $id = md5($name);
        $board = "board:$id";
        try {
            $found = $this->fresh($board, $stamp);
            if ($found !== null) {
                $this->count('get', 'hit');
                return $found[0];
            }
            $this->count('get', 'miss');
            // One maker across the replicas: the lock is the store's, ending by itself if its maker dies.
            $token = bin2hex(random_bytes(8));
            $mine = $this->client()->command('SET', $this->key("lock:$id"), $token, 'NX', 'PX', (string)self::MAKE_MS) === 'OK';
            if (!$mine) {
                // Another replica makes it: its board is taken as soon as it is there and new enough.
                $until = hrtime(true) + self::MAKE_MS * 1000000;
                while (hrtime(true) < $until) {
                    usleep(self::WAIT_STEP_US);
                    $found = $this->fresh($board, $stamp);
                    if ($found !== null) {
                        $this->count('get', 'hit');
                        return $found[0];
                    }
                    // The maker gave up or is gone without a board: this one makes its own at once.
                    if ($this->client()->command('EXISTS', $this->key("lock:$id")) === 0) {
                        break;
                    }
                }
            }
        } catch (OdqRespError $e) {
            $this->failed($e, 'get');
            return $without !== null ? $without() : $make();
        }
        try {
            $failed = self::readsFailed();
            $value = $make();
            // Kept under the number read before it was made: what $make read is at least as new as that. Kept before the
            // lock goes back: a replica waiting for this board that finds the lock gone finds the board (with the lock
            // given back first there was a moment with neither, in which every waiting replica made its own).
            if ($failed === self::readsFailed() && $this->usable()) {
                try {
                    $this->client()->command('SET', $this->key($board), serialize([$stamp, $value]), 'EX', (string)max(1, $ttl));
                    $this->count('set', 'ok');
                } catch (OdqRespError $e) {
                    $this->failed($e, 'set');
                }
            }
        } finally {
            // The lock goes back whatever $make did (only this maker's own: compare and delete).
            if ($mine && $this->usable()) {
                try {
                    $this->client()->command('EVAL', self::LUA_RELEASE, '1', $this->key("lock:$id"), $token);
                } catch (OdqRespError $e) {
                    $this->failed($e, 'delete');
                }
            }
        }
        return $value;
    }

    /* How many statements and connections of the database failed in this process so far (data/db.php; none where it was never asked). */
    public static function readsFailed(): int
    {
        return class_exists('OdqDbError', false) ? OdqDbError::$count : 0;
    }

    /* A kept board's value in a one-item array when it is there and its number is not below $stamp, else null. */
    private function fresh(string $board, int $stamp): ?array
    {
        $raw = $this->client()->command('GET', $this->key($board));
        if (!is_string($raw)) {
            return null;
        }
        $kept = @unserialize($raw, ['allowed_classes' => false]);
        return is_array($kept) && isset($kept[0]) && is_int($kept[0]) && array_key_exists(1, $kept) && $kept[0] >= $stamp
            ? [$kept[1]] : null;
    }

    /*
     * The store as the Cache group and the metrics show it: its server (valkey or redis) and version, the memory it uses
     * and may use, its own hits and misses, and the keys under this server's prefix (null when counting them took more
     * than $budget seconds: a store shared with much else). Null when it cannot be asked.
     */
    public function info(float $budget = 0.5): ?array
    {
        if (!$this->usable()) {
            return null;
        }
        try {
            $text = (string)$this->client()->command('INFO');
            $kv = [];
            foreach (preg_split('/\r?\n/', $text) as $line) {
                // "name:value" lines; the sections' "# Server" headings and empty lines are skipped.
                if ($line !== '' && $line[0] !== '#' && ($c = strpos($line, ':')) !== false) {
                    $kv[substr($line, 0, $c)] = substr($line, $c + 1);
                }
            }
            $valkey = isset($kv['valkey_version']) || ($kv['server_name'] ?? '') === 'valkey';
            return ['server' => $valkey ? 'valkey' : 'redis',
                'version' => (string)($kv['valkey_version'] ?? $kv['redis_version'] ?? ''),
                'memory' => (int)($kv['used_memory'] ?? 0), 'max_memory' => (int)($kv['maxmemory'] ?? 0),
                'hits' => (int)($kv['keyspace_hits'] ?? 0), 'misses' => (int)($kv['keyspace_misses'] ?? 0),
                'keys' => $this->countKeys($budget)];
        } catch (OdqRespError $e) {
            $this->failed($e, 'get');
            return null;
        }
    }

    /* The keys under the prefix, by SCAN (never KEYS, which stops the store), or null past $budget seconds. */
    private function countKeys(float $budget): ?int
    {
        $until = hrtime(true) + (int)($budget * 1e9);
        $cursor = '0';
        $n = 0;
        do {
            [$cursor, $keys] = $this->client()->command('SCAN', $cursor, 'MATCH', $this->settings->prefix . '*', 'COUNT', '1000');
            $n += count((array)$keys);
            if ($cursor !== '0' && hrtime(true) > $until) {
                return null;
            }
        } while ($cursor !== '0');
        return $n;
    }

    /* Empties every key under the prefix (SCAN and UNLINK): how many went, or null when the store cannot be asked. */
    public function empty(): ?int
    {
        if (!$this->usable()) {
            return null;
        }
        try {
            $cursor = '0';
            $n = 0;
            do {
                [$cursor, $keys] = $this->client()->command('SCAN', $cursor, 'MATCH', $this->settings->prefix . '*', 'COUNT', '500');
                if ($keys) {
                    $n += (int)$this->client()->command('UNLINK', ...$keys);
                }
            } while ($cursor !== '0');
            return $n;
        } catch (OdqRespError $e) {
            $this->failed($e, 'delete');
            return null;
        }
    }

    // ------------------------------------------------------------------------------------------------------- inside

    /* True when an operation may ask the store now; otherwise the operation is counted as an error (no cache: nothing). */
    private function ready(string $op): bool
    {
        if (!$this->on()) {
            return false;
        }
        // A store set and down (or left alone after a failure, or with no database id to key by): counted, not asked.
        if (!$this->usable() || $this->dbId() === '') {
            $this->count($op, 'error');
            return false;
        }
        return true;
    }

    /* The RESP client, made at the first use. */
    private function client(): OdqResp
    {
        if ($this->resp === null) {
            $this->resp = new OdqResp($this->settings->respOptions());
        }
        return $this->resp;
    }

    /* The database's id, read once from ServerState through the request's database handle ('' when it cannot be). */
    private function dbId(): string
    {
        if ($this->dbId === null) {
            $this->dbId = '';
            try {
                if (class_exists('OdqDb')) {
                    $value = OdqDb::main()->value("SELECT value FROM ServerState WHERE name = 'db_id'");
                    $id = is_string($value) ? json_decode($value, true) : null;
                    // Hex only, as the migration makes it: nothing else ever goes into a key.
                    $this->dbId = is_string($id) && preg_match('/^[0-9a-f]{8,64}$/', $id) ? $id : '';
                }
            } catch (Throwable $e) {
                // A database that cannot say (not prepared yet, or not answering): no keys this request, so no cache.
                $this->dbId = '';
            }
        }
        return $this->dbId;
    }

    /* The marker that says the store is left alone: one per store, so that two stores of a test never meet. */
    private function marker(): string
    {
        return $this->run . '/cache-away.' . substr(md5($this->settings->shown()), 0, 8);
    }

    /* True while the store is left alone (its marker's time, set 10 seconds ahead, is still to come). */
    private function away(): bool
    {
        if ($this->settings === null || $this->settings->kind === 'none') {
            return false;
        }
        $marker = $this->marker();
        // Another process may have written it during this request: never PHP's stat cache.
        clearstatcache(true, $marker);
        $until = @filemtime($marker);
        return $until !== false && $until > time();
    }

    /* A failure: counted, the store left alone for 10 seconds (the marker holds the reason), logged once a minute. */
    private function failed(OdqRespError $e, string $op): void
    {
        $this->why = $e->reason;
        $this->count($op, 'error');
        // A reply of the error kind (an ACL refusal, a full store) is the store answering: no need to leave it alone.
        if ($e->kind === 'reply') {
            $this->logOnce('the cache refused a command: ' . $e->getMessage());
            return;
        }
        @mkdir($this->run, 0777, true);
        $marker = $this->marker();
        if (@file_put_contents($marker, $e->reason) !== false) {
            // The marker's time is the end of the wait: one stat tells every request whether it is over.
            @touch($marker, time() + self::AWAY_SECONDS);
        }
        $this->logOnce("the cache at {$this->settings->shown()} did not answer ({$e->reason}): the server works without it "
            . 'and tries again in ' . self::AWAY_SECONDS . ' seconds');
    }

    /* A line in PHP's log, at most once a minute for the server (a marker beside the away marker keeps the time). */
    private function logOnce(string $line): void
    {
        $mark = $this->run . '/cache-logged.' . substr(md5($this->settings->shown()), 0, 8);
        clearstatcache(true, $mark);
        $last = @filemtime($mark);
        if ($last !== false && time() - $last < self::LOG_SECONDS) {
            return;
        }
        @touch($mark);
        error_log("OpenDMTQ: $line");
        if (class_exists('OdqMetrics', false)) {
            OdqMetrics::error('cache');
        }
    }

    /* The operation's outcome in the metrics, when they are loaded. */
    private function count(string $op, string $outcome): void
    {
        if (class_exists('OdqMetrics', false)) {
            OdqMetrics::cache($op, $outcome);
        }
    }
}

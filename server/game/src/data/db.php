<?php
/*
 * The PHP data layer: one handle on whichever database the settings name (SQLite as now, MySQL, MariaDB
 * or PostgreSQL), through which every statement of the game, the site and the start runs.
 *
 *   - Statements are SQLite's text as the code writes it. On SQLite they run byte for byte as written; elsewhere OdqSql
 *     renders the forms that have no portable spelling (sql.php), and native() runs a dialect's own text as it is.
 *   - Results come back in SQLite's types (an int, a float, a string, null) whatever the driver gives (2.6).
 *   - write($guard, $work) is a write transaction for one purpose (2.5): SQLite's BEGIN IMMEDIATE, a row of OdqLock on
 *     MySQL and MariaDB, an advisory lock on PostgreSQL, each behind the global guard a restore takes alone; the work
 *     runs again on a deadlock, a lock wait or a serialisation failure. A write outside write() is one of its own.
 *   - soft() is a statement a transaction may lose (PostgreSQL: under a SAVEPOINT, as a failed statement there aborts
 *     the whole transaction otherwise).
 *   - The rankings' change number (BoardStamp) rises once per transaction that changed PlayLog, Play or Member on the
 *     network databases, which have no trigger for it (2.7); SQLite keeps its triggers.
 *   - One connection per request, opened at its first statement and closed at the request's end (DATABASE_PERSISTENT
 *     keeps one per process); a request that touches no data opens none.
 */

require_once __DIR__ . '/settings.php';
require_once __DIR__ . '/schema.php';
require_once __DIR__ . '/sql.php';

/* A database error with what a caller decides by: the SQLSTATE, the driver's code, and its kind. */
final class OdqDbError extends RuntimeException
{
    // SQLSTATE (five characters) and the driver's own number.
    public string $state;
    public int $driverCode;
    // busy, deadlock, lock_wait, serialization, connect, gone, timeout, constraint, read_only, refused, lost, other.
    public string $kind;
    // For a connection that failed: refused, name, timeout, login, no_database, privileges, certificate (the server's own
    // failed the check: another authority, another name, ended), tls_needed (the server takes encrypted connections
    // only), no_tls (TLS asked for, the server has none), no_schema, client_cert (the client certificate or its key
    // cannot be used: said before the server is asked), client_cert_refused (the server refused it), client_cert_needed
    // (the server asks for one and none was given; MySQL and MariaDB say only 1045: login), other (the Database card's
    // words, its db.why_* lines).
    public string $reason = '';
    // True when the failure came before the busy timeout ran out (SQLite only: such a BUSY is worth another try).
    public bool $quick = false;
    // How many there have been in this process, on any handle. Many a read lets one go and answers with nothing (odq_try_rows(), the site's rows()):
    // whoever keeps what was worked out from reads compares this before and after, and keeps nothing made while one failed.
    public static int $count = 0;

    public function __construct(string $message, string $state, int $driverCode, string $kind, ?Throwable $previous = null)
    {
        parent::__construct($message, 0, $previous);
        self::$count++;
        $this->state = $state;
        $this->driverCode = $driverCode;
        $this->kind = $kind;
    }

    /* True for a failure a whole transaction run again can get past: a deadlock, a lock wait that timed out, a
       serialisation failure (and on SQLite a BUSY that came before its wait ran out). */
    public function retryable(): bool
    {
        return in_array($this->kind, ['deadlock', 'lock_wait', 'serialization'], true)
            || ($this->kind === 'busy' && $this->quick);
    }

    /* The error a PDOException is, in the layer's terms ($dialect: whose codes they are; $connecting: at the connect). */
    public static function from(PDOException $e, string $dialect, bool $connecting = false): OdqDbError
    {
        $info = $e->errorInfo ?? [];
        $state = (string)($info[0] ?? '');
        $code = (int)($info[1] ?? 0);
        // A connect's failure carries no errorInfo: its SQLSTATE and number are in the message ("SQLSTATE[HY000] [2002]").
        if ($state === '' && preg_match('/SQLSTATE\[(\w{5})\](?: \[(\d+)\])?/', $e->getMessage(), $m)) {
            $state = $m[1];
            $code = (int)($m[2] ?? 0);
        }
        $kind = self::kindOf($state, $code, $dialect, $connecting, $e->getMessage());
        $err = new OdqDbError($e->getMessage(), $state, $code, $kind, $e);
        if ($kind === 'connect') {
            $err->reason = self::reasonOf($state, $code, $e->getMessage());
        }
        return $err;
    }

    /* The kind of an error by its SQLSTATE and number. */
    private static function kindOf(string $state, int $code, string $dialect, bool $connecting, string $message): string
    {
        if ($connecting) {
            return 'connect';
        }
        if ($dialect === 'sqlite') {
            // SQLITE_BUSY and SQLITE_LOCKED (another writer), SQLITE_READONLY (a file or a connection that takes no
            // writes: as the other databases' read-only server), else a constraint, else anything.
            if ($code === 5 || $code === 6) {
                return 'busy';
            }
            if ($code === 8) {
                return 'read_only';
            }
            return str_starts_with($state, '23') ? 'constraint' : 'other';
        }
        if ($dialect === 'pgsql') {
            // libpq's words when the server went away (PDO gives these as HY000 with libpq's own number).
            $m = strtolower($message);
            if (str_contains($m, 'server closed the connection') || str_contains($m, 'terminating connection')
                || str_contains($m, 'no connection to the server') || str_contains($m, 'connection to server was lost')
                || str_contains($m, 'could not receive data from server') || str_contains($m, 'ssl connection has been closed')) {
                return 'gone';
            }
            return match (true) {
                $state === '40P01' => 'deadlock',
                $state === '55P03' => 'lock_wait',
                $state === '40001' => 'serialization',
                $state === '57014' => 'timeout',
                $state === '25006' => 'read_only',
                $state === '25P02' => 'lost',
                str_starts_with($state, '23') => 'constraint',
                str_starts_with($state, '08') || in_array($state, ['57P01', '57P02', '57P03'], true) => 'gone',
                default => 'other',
            };
        }
        // MySQL and MariaDB: the server's numbers (and mysqlnd's own for a connection gone).
        return match (true) {
            $code === 1213 => 'deadlock',
            $code === 1205 => 'lock_wait',
            in_array($code, [3024, 1969, 1317], true) => 'timeout',
            in_array($code, [1290, 1792, 1836], true) => 'read_only',
            in_array($code, [2006, 2013, 2055], true) || str_contains($message, 'server has gone away') => 'gone',
            str_starts_with($state, '23') => 'constraint',
            default => 'other',
        };
    }

    /* Why a connection failed, in the words the Database card has for it. */
    private static function reasonOf(string $state, int $code, string $message): string
    {
        $m = strtolower($message);
        // A TLS alert from the server about the client's certificate (libpq and mysqlnd give OpenSSL's words): one it
        // asked for and did not get, or one it refused (another authority, ended, revoked).
        $alert = preg_match('/alert (unknown ca|certificate expired|bad certificate|certificate unknown|certificate revoked|'
            . 'unsupported certificate|certificate required|access denied)/', $m, $am) === 1;
        return match (true) {
            // The server's words that it asks for a client certificate (PostgreSQL's cert authentication), or TLS's.
            str_contains($m, 'requires a valid client certificate') || ($alert && $am[1] === 'certificate required') => 'client_cert_needed',
            // The server refused the one given: its alert, or PostgreSQL's cert authentication (another CN).
            $alert || str_contains($m, 'certificate authentication failed') => 'client_cert_refused',
            // Nothing listens at the address, or the name has no address.
            $code === 2002 && (str_contains($m, 'refused') || str_contains($m, 'no route')) || str_contains($m, 'connection refused') => 'refused',
            $code === 2002 && (str_contains($m, 'getaddrinfo') || str_contains($m, 'name or service')) || str_contains($m, 'could not translate host name') => 'name',
            str_contains($m, 'timed out') || str_contains($m, 'timeout expired') => 'timeout',
            // A server that takes encrypted connections only (MySQL 3159, PostgreSQL's pg_hba "no encryption", which
            // comes as 28000: before the account's own check).
            $code === 3159 || str_contains($m, 'no encryption') || str_contains($m, 'secure transport') => 'tls_needed',
            // The account or its password (MySQL 1045, PostgreSQL 28P01 and 28000).
            $code === 1045 || $state === '28P01' || ($state === '28000' && !str_contains($m, 'ssl')) || str_contains($m, 'password authentication failed') => 'login',
            $code === 1049 || $state === '3D000' || (str_contains($m, 'database') && str_contains($m, 'does not exist')) => 'no_database',
            // MySQL's account without rights on that database (1044: it does not say whether the database is there).
            $code === 1044 => 'privileges',
            // The server's own certificate failed the check: its authority, its date, or its name (libpq: "does not match
            // host name"; PHP's streams: "did not match expected CN").
            str_contains($m, 'certificate') || str_contains($m, 'verify failed') => 'certificate',
            default => 'other',
        };
    }
}

/* A statement's rows, read one by one in SQLite's types (foreach works on it), and the rows it changed. */
final class OdqResult implements IteratorAggregate
{
    // The driver's statement, the handle it came from (its dialect decides the types).
    private PDOStatement $st;
    private OdqDb $db;
    // What a network database's columns are beside what PHP has them as, once a value of theirs was seen: 'real', 'number', 'bool', or ''.
    private array $kinds = [];

    public function __construct(PDOStatement $st, OdqDb $db)
    {
        $this->st = $st;
        $this->db = $db;
    }

    /* The next row (column name => value), or null after the last. */
    public function fetch(): ?array
    {
        // SQLite's rows as PDO names them, as today's code reads them.
        if ($this->db->dialect() === 'sqlite') {
            $row = $this->st->fetch(PDO::FETCH_ASSOC);
            return $row === false ? null : $row;
        }
        // Elsewhere two columns of one name both come, in a list, so that the later one has its own type (typed()).
        $row = $this->st->fetch(PDO::FETCH_NAMED);
        return $row === false ? null : $this->typed([$row])[0];
    }

    /* Every row left, read in one go: a player's bests are a thousand rows, and a row at a time costs more than the statement. */
    public function all(): array
    {
        return $this->db->dialect() === 'sqlite' ? $this->st->fetchAll(PDO::FETCH_ASSOC) : $this->typed($this->st->fetchAll(PDO::FETCH_NAMED));
    }

    /* foreach ($db->run(...) as $row). */
    public function getIterator(): Generator
    {
        while (($row = $this->fetch()) !== null) {
            yield $row;
        }
    }

    /*
     * Rows as SQLite would give them: MySQL's DECIMAL and PostgreSQL's numeric (SUM, AVG) as an int when they have no
     * point (a sum of integers) and a float when they have one (an average, as SQLite's is a float), PostgreSQL's double
     * precision (which PDO gives as text) as a float, its booleans (a comparison used as a value) as 0 or 1. SQLite's own
     * rows are as they come.
     */
    private function typed(array $rows): array
    {
        $names = $rows === [] ? [] : array_keys($rows[0]);
        if (array_filter($names, static fn (int|string $name): bool => is_string($name) && ctype_digit($name))) {
            // A column named by a number (MySQL's of SELECT 1): these rows have it as a text, which no key of PHP's is.
            foreach ($rows as &$row) {
                $row = array_combine(array_map(static fn (int|string $name): int|string => ctype_digit((string)$name) ? (int)$name : $name, $names), array_values($row));
            }
            unset($row);
            $names = array_keys($rows[0]);
        }
        // Fewer names than columns: two share one, and a name's place has to be looked for.
        $placed = count($names) === $this->st->columnCount();
        foreach ($names as $at => $name) {
            if (is_array($rows[0][$name])) {
                // The later one's value has the key, as PDO's own named rows have it.
                foreach ($rows as &$row) {
                    $row[$name] = end($row[$name]);
                }
                unset($row);
            }
            if (!isset($this->kinds[$name])) {
                // By the column's first value that is one: a row of NULLs says nothing of it yet.
                foreach ($rows as $row) {
                    if ($row[$name] !== null) {
                        $this->kinds[$name] = $this->kindOf($row[$name], $placed ? $at : null, (string)$name);
                        break;
                    }
                }
            }
            $kind = $this->kinds[$name] ?? '';
            if ($kind === '') {
                continue;
            }
            foreach ($rows as &$row) {
                $v = $row[$name];
                $row[$name] = match (true) {
                    $v === null => null,
                    $kind === 'bool' => $v ? 1 : 0,
                    // PostgreSQL's double precision comes through PDO as text: a real, as SQLite's.
                    $kind === 'real' || strpbrk($v, '.eE') !== false => (float)$v,
                    default => PHP_INT_SIZE >= 8 && preg_match('/^-?[0-9]{1,18}$/', $v) ? (int)$v : (float)$v,
                };
            }
            unset($row);
        }
        return $rows;
    }

    /*
     * What a column is, by a value of it. The driver is asked for its type only where the value is a text that reads as a number, which a
     * text column may have as well: PostgreSQL's driver asks the server for a column's table and type, two statements a column, which
     * took longer than the statement itself. $at: the column's place, null where two have its name and its place has to be looked for.
     */
    private function kindOf(mixed $v, ?int $at, string $name): string
    {
        if (is_bool($v)) {
            return 'bool';
        }
        if (!is_string($v) || !is_numeric($v) && !in_array($v, ['NaN', 'Infinity', '-Infinity'], true)) {
            return '';
        }
        if ($at === null) {
            // The last of that name.
            for ($at = $this->st->columnCount() - 1; $at > 0 && ($this->st->getColumnMeta($at)['name'] ?? null) !== $name; $at--) {
            }
        }
        return match (strtolower((string)(($this->st->getColumnMeta($at) ?: [])['native_type'] ?? ''))) {
            'float4', 'float8' => 'real',
            'newdecimal', 'decimal', 'numeric' => 'number',
            default => '',
        };
    }
}

final class OdqDb
{
    // The settings it was opened with, the role it names itself by to the server (application_name), the connection.
    private OdqDbSettings $settings;
    private string $role;
    private ?PDO $pdo = null;
    // sqlite, mysql, mariadb or pgsql (MariaDB told from MySQL by the server's version), once connected.
    private string $dialect;
    private string $version = '';
    // Rows the last INSERT, UPDATE or DELETE changed, as SQLite counts them; the id the last INSERT made.
    private int $changes = 0;
    private int $lastId = 0;
    // MySQL's step between the ids it hands out (auto_increment_increment), read at the first INSERT of several rows.
    private ?int $idStep = null;
    // The open write transaction's depth (0: none), its guards, whether it changed a table the boards are made of, and
    // the error that broke it, if one did: on PostgreSQL any failed statement (it then commits nothing), on MySQL and
    // MariaDB a deadlock (InnoDB rolls the whole transaction back and frees its locks, and what came after would run in
    // autocommit). No statement runs on a broken transaction: the next one, and its COMMIT, throw brokenError() (a
    // deadlock's own error, which write() answers by running the work again), however the work caught the first.
    private int $depth = 0;
    private array $guards = [];
    private bool $stampDue = false;
    private ?OdqDbError $broken = null;
    // Savepoints made by soft(), numbered within the handle.
    private int $savepoints = 0;
    // True while plain() runs the migrations' work on MySQL or MariaDB: their writes take no guard (the migration's own
    // lock keeps every other migration out, and the guards' table may not be there yet).
    private bool $bare = false;
    // What happened, for the probes and the metrics: retries taken, statements run, connections opened.
    public int $retries = 0;
    public int $statements = 0;
    public int $connects = 0;

    // Whoever wants to know what the layer does (the metrics, server/game/src/data/metrics.php): called with an event
    // (connect, query, transaction, retry, error) and its figures. Nothing is called while it is null.
    public static $observer = null;

    // The request's own handle (main()), made at the first statement and closed at the request's end.
    private static ?OdqDb $main = null;

    // How long a write waits between tries: 2 to 10 ms times the try, at random, so that two losers do not meet again.
    private const WAIT_MIN_US = 2000, WAIT_MAX_US = 10000;
    // MySQL's session: strict (a value too long is refused, never cut), full GROUP BY (MariaDB too), || joins texts as in
    // SQLite, a backslash in a literal is a backslash as in SQLite and PostgreSQL; a division by zero is NULL, as SQLite's.
    private const MYSQL_MODE = 'STRICT_ALL_TABLES,ONLY_FULL_GROUP_BY,NO_ZERO_IN_DATE,NO_ZERO_DATE,NO_ENGINE_SUBSTITUTION,'
        . 'PIPES_AS_CONCAT,NO_BACKSLASH_ESCAPES';

    private function __construct(OdqDbSettings $settings, string $role)
    {
        $this->settings = $settings;
        $this->role = $role;
        // MariaDB is told from MySQL at the connect; until then the URL's kind.
        $this->dialect = $settings->driver;
    }

    /* The request's handle, on the server's own settings: opened at its first statement, closed when the request ends. */
    public static function main(): OdqDb
    {
        if (self::$main === null) {
            self::$main = new OdqDb(OdqDbSettings::current(), 'opendmtq-' . (PHP_SAPI === 'cli' ? 'cli' : 'web'));
            // The end of the request closes it (a persistent connection goes back to its process).
            register_shutdown_function([self::class, 'closeMain']);
        }
        return self::$main;
    }

    /* Closes the request's handle (its next use opens a new one). */
    public static function closeMain(): void
    {
        if (self::$main !== null) {
            self::$main->close();
            self::$main = null;
        }
    }

    /* A handle of its own, for a tool or a test; $role names it to the server. Opened at its first statement. */
    public static function open(OdqDbSettings $settings, string $role = 'opendmtq-tool'): OdqDb
    {
        return new OdqDb($settings, $role);
    }

    /* The settings it runs on. */
    public function settings(): OdqDbSettings
    {
        return $this->settings;
    }

    /* sqlite, mysql, mariadb or pgsql: the connection is opened to tell MySQL from MariaDB. */
    public function dialect(): string
    {
        if ($this->dialect === 'mysql' && $this->pdo === null) {
            $this->connect();
        }
        return $this->dialect;
    }

    /* The server's version as it says it ("8.4.13", "10.11.19-MariaDB-log", "14.25 ..."; SQLite's library). */
    public function serverVersion(): string
    {
        $this->connect();
        // SQLite's library, asked only here (a request's handle runs no statement it does not need).
        if ($this->version === '' && $this->dialect === 'sqlite') {
            $this->version = (string)$this->pdo->query('SELECT sqlite_version()')->fetchColumn();
        }
        return $this->version;
    }

    /* The driver's connection, for what the layer has no method for (the migrations' catalogue reads). */
    public function pdo(): PDO
    {
        $this->connect();
        return $this->pdo;
    }

    /* True while a write transaction is open. */
    public function inTransaction(): bool
    {
        return $this->depth > 0;
    }

    /* Closes the connection (a transaction left open is rolled back by the server, or by PDO for a persistent one). */
    public function close(): void
    {
        $this->pdo = null;
        $this->depth = 0;
        $this->guards = [];
        // The next connection may be another server's.
        $this->idStep = null;
    }

    // ---------------------------------------------------------------------------------------------- the connection

    /* Opens the connection when it is not open: the driver's, then the session as the code expects it. */
    public function connect(): void
    {
        if ($this->pdo !== null) {
            return;
        }
        $s = $this->settings;
        $t0 = hrtime(true);
        $common = [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
                   PDO::ATTR_STRINGIFY_FETCHES => false];
        // A client certificate: its files checked before the server is asked, and its key as the driver takes it.
        $client = null;
        if ($s->driver !== 'sqlite' && $s->cert !== '') {
            try {
                $client = self::clientFiles($s);
            } catch (OdqDbError $err) {
                self::observe('error', ['kind' => 'connect', 'reason' => $err->reason]);
                throw $err;
            }
        }
        // OpenSSL's queue emptied (of the files' reading too): what it holds after a failure is this connection's.
        $openssl = function_exists('openssl_error_string');
        while ($openssl && openssl_error_string() !== false) {
        }
        try {
            if ($s->driver === 'sqlite') {
                $this->connectSqlite($s, $common);
            } elseif ($s->driver === 'pgsql') {
                $this->connectPgsql($s, $common, $client);
            } else {
                $this->connectMysql($s, $common, $client);
            }
        } catch (PDOException $e) {
            $this->pdo = null;
            $err = OdqDbError::from($e, $s->driver, true);
            // TLS asked for and not set up: mysqlnd says only that (a server without TLS ends the handshake, 2006; one
            // whose certificate failed the check, 2002 "using SSL"), libpq that the server does not support it.
            $m = $e->getMessage();
            // What OpenSSL saw meanwhile: a server that has TLS and refused the client's certificate breaks the
            // handshake off (mysqlnd says 2006 then too; OpenSSL "shutdown while in init"), one without TLS leaves none.
            $ssl = '';
            while ($openssl && ($line = openssl_error_string()) !== false) {
                $ssl .= " $line";
            }
            if ($s->tls !== 'off' && $err->reason === 'other') {
                if ($client !== null && ($ssl !== '' && $s->driver !== 'pgsql' ? str_contains($m, '[2006]')
                    : $this->answersWithoutCertificate($s, $common))) {
                    $err->reason = 'client_cert_refused';
                } elseif (str_contains($m, '[2006]') || stripos($m, 'does not support SSL') !== false) {
                    $err->reason = 'no_tls';
                } elseif (stripos($m, 'using SSL') !== false) {
                    $err->reason = 'certificate';
                }
            }
            self::observe('error', ['kind' => 'connect', 'reason' => $err->reason]);
            throw $err;
        } finally {
            // The key's copy is needed only while the driver opens the connection: never left behind.
            if ($client !== null && $client[2] !== '') {
                @unlink($client[2]);
            }
        }
        $this->connects++;
        self::observe('connect', ['ms' => (hrtime(true) - $t0) / 1e6, 'dialect' => $this->dialect]);
    }

    /*
     * Whether the server answers over TLS the one that asks without the client certificate: it signs them in or refuses them in
     * words. Asked where a connection with one was cut off and neither the driver nor OpenSSL says why: the server's alert is
     * lost when the closed connection's reset overtakes it (a busy computer), and what is left reads like a server that has no
     * TLS. One that does not answer this either is not refusing the certificate.
     */
    private function answersWithoutCertificate(OdqDbSettings $s, array $common): bool
    {
        // A connection of its own, never one that a later request is given.
        $common = [PDO::ATTR_PERSISTENT => false] + $common;
        try {
            $s->driver === 'pgsql' ? $this->connectPgsql($s, $common) : $this->connectMysql($s, $common);
            return true;
        } catch (PDOException $e) {
            $reason = OdqDbError::from($e, $s->driver, true)->reason;
            return in_array($reason, ['login', 'client_cert_needed', 'no_database', 'privileges'], true);
        } finally {
            $this->pdo = null;
        }
    }

    /*
     * SQLite as odq_db() opens it today: five seconds' wait for another writer instead of failing at once, and in
     * write-ahead mode (setup-db.php turns it on where the disk allows it) no second wait for the disk per commit.
     */
    private function connectSqlite(OdqDbSettings $s, array $common): void
    {
        $this->pdo = new PDO('sqlite:' . $s->path, null, null, $common + [PDO::ATTR_TIMEOUT => max(1, $s->lockTimeout)]);
        $this->dialect = 'sqlite';
        // odq_tune_db(): synchronous = NORMAL only in write-ahead mode (in the older mode it could damage the file).
        if ($this->pdo->query('PRAGMA journal_mode')->fetchColumn() === 'wal') {
            $this->pdo->exec('PRAGMA synchronous = NORMAL');
        }
    }

    /*
     * MySQL and MariaDB: emulated prepares (PDO's default there: they take a named parameter twice, which native ones
     * refuse), the rows an UPDATE matched counted as SQLite counts them (FOUND_ROWS), utf8mb4, one statement a call. TLS
     * as the settings say: mysqlnd does not fall back to plain by itself when the server has none, so "prefer" tries TLS
     * and, refused, connects plain and remembers it a while (no second try per request).
     */
    private function connectMysql(OdqDbSettings $s, array $common, ?array $client = null): void
    {
        $dsn = "mysql:host={$s->host};port={$s->port};dbname={$s->name};charset=utf8mb4";
        $opts = $common + [PDO::ATTR_EMULATE_PREPARES => true, PDO::MYSQL_ATTR_FOUND_ROWS => true,
                           PDO::MYSQL_ATTR_MULTI_STATEMENTS => false, PDO::ATTR_TIMEOUT => max(1, $s->connectTimeout),
                           PDO::ATTR_PERSISTENT => $s->persistent];
        // A client certificate needs TLS: never the plain try of prefer then (parse() makes prefer on with one).
        $plain = $s->tls === 'off' || ($s->tls === 'prefer' && $client === null && self::knownPlain($s));
        // The certificate and the key mysqlnd hands OpenSSL (the key a copy without its password when it has one).
        $certOpts = $client === null ? [] : [PDO::MYSQL_ATTR_SSL_CERT => $client[0], PDO::MYSQL_ATTR_SSL_KEY => $client[1]];
        // A server that takes the connection and then says nothing (a hung one, another service on that port): mysqlnd's
        // connect timeout covers the TCP connect alone, and its read timeout (a day) every answer after it, the greeting
        // too. A request's connection waits for an answer at most as long as its longest statement may rightly take (its
        // connect, statement and lock times); a tool's (no statement time) keeps mysqlnd's own. mysqlnd reads the
        // setting when it opens the connection, which keeps it.
        $readTimeout = $s->statementTimeout > 0 ? max(1, $s->connectTimeout) + $s->statementTimeout + max(1, $s->lockTimeout) : 0;
        $before = $readTimeout > 0 ? ini_get('mysqlnd.net_read_timeout') : false;
        if ($before !== false) {
            ini_set('mysqlnd.net_read_timeout', (string)$readTimeout);
        }
        try {
            if ($plain) {
                $this->pdo = new PDO($dsn, $s->user, $s->password, $opts);
            } else {
                try {
                    $this->pdo = new PDO($dsn, $s->user, $s->password, $opts + self::mysqlTls($s) + $certOpts);
                } catch (PDOException $e) {
                    // prefer: a server without TLS ends the encrypted handshake (2006, or SSL in the words): plain then
                    // (not with a client certificate, which a plain connection cannot show).
                    $noTls = (int)($e->errorInfo[1] ?? 0) === 2006 || str_contains($e->getMessage(), '[2006]')
                        || stripos($e->getMessage(), 'ssl') !== false;
                    if ($s->tls !== 'prefer' || !$noTls || $client !== null) {
                        throw $e;
                    }
                    $this->pdo = new PDO($dsn, $s->user, $s->password, $opts);
                    self::knownPlain($s, true);
                }
            }
        } finally {
            // The process's own setting again, for whatever else it connects to.
            if ($before !== false) {
                ini_set('mysqlnd.net_read_timeout', $before);
            }
        }
        $this->version = (string)$this->pdo->getAttribute(PDO::ATTR_SERVER_VERSION);
        $this->dialect = stripos($this->version, 'mariadb') !== false ? 'mariadb' : 'mysql';
        // The session in one statement: read committed, the modes above, a lock waited for as long as SQLite's busy
        // timeout, the process's own zone for local dates, a request's statement time, text compared byte for byte.
        $maria = $this->dialect === 'mariadb';
        $sets = [
            ($maria ? 'tx_isolation' : 'transaction_isolation') . " = 'READ-COMMITTED'",
            "sql_mode = '" . self::MYSQL_MODE . "'",
            'innodb_lock_wait_timeout = ' . max(1, $s->lockTimeout),
            'lock_wait_timeout = ' . max(1, $s->lockTimeout),
            $maria ? 'max_statement_time = ' . $s->statementTimeout : 'max_execution_time = ' . ($s->statementTimeout * 1000),
            "collation_connection = '" . OdqSchema::BINARY[$this->dialect] . "'",
        ];
        // The process's zone by its name, so that a time in summer and one in winter both read as SQLite's 'localtime'
        // reads them (the official images load the zones' tables); a server without them takes the offset of now.
        $zone = date_default_timezone_get();
        $offset = (new DateTime())->format('P');
        $byName = $zone !== 'UTC' && !self::knownNoZones($s);
        try {
            $this->pdo->exec('SET SESSION ' . implode(', ', array_merge($sets, ["time_zone = " . $this->pdo->quote($byName ? $zone : $offset)])));
        } catch (PDOException $e) {
            // 1298: no such zone there; the offset then, and no second try for a while.
            if (!$byName || (int)($e->errorInfo[1] ?? 0) !== 1298) {
                throw $e;
            }
            self::knownNoZones($s, true);
            $this->pdo->exec('SET SESSION ' . implode(', ', array_merge($sets, ["time_zone = '$offset'"])));
        }
    }

    /* Whether a MySQL server is known to have no zones' tables ($mark: note it), for ten minutes, in this process. */
    private static function knownNoZones(OdqDbSettings $s, bool $mark = false): bool
    {
        static $known = [];
        $key = "{$s->host}:{$s->port}";
        if ($mark) {
            $known[$key] = time();
        }
        return isset($known[$key]) && $known[$key] > time() - 600;
    }

    /*
     * The client certificate and its key as the driver takes them, checked before the server is asked (client_cert): the
     * certificate a PEM certificate, the key a PEM key opened with its password (DATABASE_KEY_PASSWORD_FILE or
     * DATABASE_KEY_PASSWORD) when it has one, and the certificate's own. The key goes to the driver as its file where the
     * driver takes that; else (an encrypted key, which mysqlnd has no way to open; on PostgreSQL a file whose mode libpq
     * refuses, as Kubernetes mounts a secret, 0644) as a copy without its password in a folder of this account's alone,
     * which connect() removes as soon as the connection is made. [the certificate's file, the key's file, the copy or ''].
     */
    private static function clientFiles(OdqDbSettings $s): array
    {
        // One error for each way the files fail: the Database card says client_cert and these words.
        $fail = function (string $why): OdqDbError {
            $err = new OdqDbError("the client certificate cannot be used: $why", '08000', 0, 'connect');
            $err->reason = 'client_cert';
            return $err;
        };
        if (!function_exists('openssl_x509_read')) {
            throw $fail('this PHP has no openssl to read it with');
        }
        // The certificate: its file, and a certificate in it (the first; a chain may follow).
        $certText = @file_get_contents($s->cert);
        if ($certText === false) {
            throw $fail("cannot read {$s->cert}");
        }
        $cert = @openssl_x509_read($certText);
        if ($cert === false) {
            throw $fail("{$s->cert} holds no PEM certificate");
        }
        // The key: its file, encrypted or not (PKCS#8's ENCRYPTED PRIVATE KEY, the older Proc-Type: 4,ENCRYPTED).
        $keyText = @file_get_contents($s->key);
        if ($keyText === false) {
            throw $fail("cannot read {$s->key}");
        }
        $encrypted = str_contains($keyText, 'ENCRYPTED');
        // The password always as text, '' for none: given none at all, OpenSSL would ask for one on a terminal.
        $key = @openssl_pkey_get_private($keyText, $s->keyPassword);
        if ($key === false) {
            throw $fail(!$encrypted ? "{$s->key} holds no PEM key"
                : ($s->keyPassword === '' ? "{$s->key} is encrypted and no password is given (DATABASE_KEY_PASSWORD_FILE or DATABASE_KEY_PASSWORD)"
                : "the password of {$s->key} is not right"));
        }
        if (!openssl_x509_check_private_key($cert, $key)) {
            throw $fail("{$s->key} is not the key of {$s->cert}");
        }
        // The file itself where the driver takes it.
        if (!$encrypted && ($s->driver !== 'pgsql' || self::libpqTakes($s->key))) {
            return [$s->cert, $s->key, ''];
        }
        // Else the copy: a folder of this account's alone in the temporary folder (Windows: the account's own %TEMP%,
        // whose files have no such modes, and whose libpq checks none).
        $windows = PHP_OS_FAMILY === 'Windows';
        $uid = function_exists('posix_geteuid') ? posix_geteuid() : getmyuid();
        $dir = rtrim(sys_get_temp_dir(), '/\\') . '/opendmtq-keys-' . $uid;
        @mkdir($dir, 0700);
        clearstatcache(true, $dir);
        if (!is_dir($dir) || (!$windows && ((fileperms($dir) & 0077) !== 0 || (function_exists('posix_geteuid') && fileowner($dir) !== $uid)))) {
            throw $fail("cannot make a folder of this account's alone for the key's copy: $dir");
        }
        // Copies a process left when it died while connecting: gone after ten minutes (longer than a connect waits).
        foreach (glob("$dir/key-*.pem") ?: [] as $old) {
            if (@filemtime($old) < time() - 600) {
                @unlink($old);
            }
        }
        // One name for each process and key, so that a persistent connection's address stays the same.
        $copy = "$dir/key-" . getmypid() . '-' . sha1($s->key) . '.pem';
        if (!openssl_pkey_export($key, $pem) || @file_put_contents($copy, $pem) === false || !@chmod($copy, 0600)) {
            @unlink($copy);
            throw $fail("cannot write the key's copy in $dir");
        }
        return [$s->cert, $copy, $copy];
    }

    /*
     * Whether libpq opens the key file as it is (fe-secure-openssl.c): no access for the group or others when the file is
     * the process's own, at most the group's reading when root owns it. Windows' libpq checks nothing.
     */
    private static function libpqTakes(string $path): bool
    {
        if (PHP_OS_FAMILY === 'Windows') {
            return true;
        }
        $st = @stat($path);
        if ($st === false) {
            return false;
        }
        $euid = function_exists('posix_geteuid') ? posix_geteuid() : -1;
        $mode = $st['mode'] & 0777;
        return !(($st['uid'] === $euid && ($mode & 0077) !== 0) || ($st['uid'] === 0 && ($mode & 0037) !== 0));
    }

    /* The system's authorities' file, as OpenSSL knows it ('' where PHP has no openssl: verify then names no file). */
    private static function systemAuthorities(): string
    {
        return function_exists('openssl_get_cert_locations') ? (string)(openssl_get_cert_locations()['default_cert_file'] ?? '') : '';
    }

    /* The PDO options of MySQL's TLS: on and prefer encrypt without checking; verify checks against ca or the system's. */
    private static function mysqlTls(OdqDbSettings $s): array
    {
        if ($s->tls === 'verify') {
            $ca = $s->ca !== '' ? $s->ca : self::systemAuthorities();
            return [PDO::MYSQL_ATTR_SSL_CA => $ca, PDO::MYSQL_ATTR_SSL_VERIFY_SERVER_CERT => true];
        }
        // An empty authority turns TLS on in mysqlnd (the check is off): what "encrypted, not checked" needs.
        return [PDO::MYSQL_ATTR_SSL_CA => $s->ca, PDO::MYSQL_ATTR_SSL_VERIFY_SERVER_CERT => false];
    }

    /*
     * Whether a MySQL server is known to have no TLS ($mark: note that it has none), for ten minutes: in this process, and
     * in the run folder for the next requests (a file per server; nothing when the folder cannot be written).
     */
    private static function knownPlain(OdqDbSettings $s, bool $mark = false): bool
    {
        static $known = [];
        $key = "{$s->host}:{$s->port}";
        $run = getenv('OPENDMTQ_RUN') ?: '';
        $file = $run !== '' ? rtrim($run, '/') . '/db-plain-' . md5($key) : '';
        if ($mark) {
            $known[$key] = time();
            if ($file !== '') {
                @touch($file);
            }
            return true;
        }
        if (isset($known[$key]) && $known[$key] > time() - 600) {
            return true;
        }
        $at = $file !== '' ? @filemtime($file) : false;
        return $at !== false && $at > time() - 600;
    }

    /*
     * PostgreSQL: libpq's own TLS modes (prefer is its default, and falls back by itself), the role's application_name,
     * then the session: read committed, a lock waited for as long as SQLite's busy timeout, a request's statement time, the
     * process's zone, UTF-8, the schema when the settings name one.
     */
    private function connectPgsql(OdqDbSettings $s, array $common, ?array $client = null): void
    {
        // libpq's own modes; with a client certificate prefer is require (parse() makes it on: this for a hand-made one).
        $mode = ['prefer' => $client === null ? 'prefer' : 'require', 'off' => 'disable', 'on' => 'require',
                 'verify' => 'verify-full'][$s->tls];
        // libpq's values in quotes, a backslash and a quote escaped (a Windows path, a name with a space).
        $v = fn(string $x) => "'" . str_replace(['\\', "'"], ['\\\\', "\\'"], $x) . "'";
        $dsn = 'pgsql:host=' . $v($s->host) . ";port={$s->port};dbname=" . $v($s->name) . ';application_name=' . $v($this->role)
            . ";sslmode=$mode";
        if ($s->tls === 'verify') {
            // The owner's authority, else the system's (libpq's own default is a file in the account's home).
            $ca = $s->ca !== '' ? $s->ca : self::systemAuthorities();
            $dsn .= ';sslrootcert=' . $v($ca);
        }
        if ($client !== null) {
            // The client certificate and its key (a copy libpq takes when the file is not one: see clientFiles()).
            $dsn .= ';sslcert=' . $v($client[0]) . ';sslkey=' . $v($client[1]);
        }
        // The connect timeout as PDO's own: pdo_pgsql adds its own connect_timeout (30) after the DSN's otherwise.
        $this->pdo = new PDO($dsn, $s->user, $s->password, $common + [PDO::ATTR_PERSISTENT => $s->persistent,
            PDO::ATTR_TIMEOUT => max(1, $s->connectTimeout)]);
        $this->dialect = 'pgsql';
        $this->version = (string)$this->pdo->getAttribute(PDO::ATTR_SERVER_VERSION);
        $sets = [
            'SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL READ COMMITTED',
            "SET lock_timeout = '" . max(1, $s->lockTimeout) . "s'",
            "SET statement_timeout = '" . $s->statementTimeout . "s'",
            'SET TIME ZONE ' . $this->pdo->quote(date_default_timezone_get()),
            "SET client_encoding = 'UTF8'",
        ];
        if ($s->schema !== '') {
            // The schema first, then public, where an extension made before (citext of another schema's server in the same
            // database) stays: CREATE EXTENSION makes one per database, in the first schema of the path then.
            $sets[] = 'SET search_path TO ' . OdqSchema::q('pgsql', $s->schema) . ($s->schema !== 'public' ? ', public' : '');
        }
        // One round trip: PostgreSQL takes several statements in one simple query.
        $this->pdo->exec(implode('; ', $sets));
        // A schema the path skipped (not there, or not the account's to use): PostgreSQL would quietly use public.
        if ($s->schema !== '' && $this->pdo->query('SELECT current_schema()')->fetchColumn() !== $s->schema) {
            $this->pdo = null;
            $err = new OdqDbError("there is no schema {$s->schema} this account may use", '3F000', 0, 'connect');
            $err->reason = 'no_schema';
            throw $err;
        }
    }

    // ---------------------------------------------------------------------------------------------- statements

    /* $sql as this dialect runs it (the rewriter; SQLite's text as it is). Throws OdqDbError (kind refused) for a form
       with no rendering. */
    public function sql(string $sql): string
    {
        $dialect = $this->dialect();
        try {
            return OdqSql::render($sql, $dialect);
        } catch (OdqSqlRefused $e) {
            throw new OdqDbError($e->getMessage(), 'HY000', 0, 'refused', $e);
        }
    }

    /* A name quoted for this dialect (for the few statements that name tables from a list). */
    public function q(string $name): string
    {
        return OdqSchema::q($this->dialect(), $name);
    }

    /*
     * Runs one statement of SQLite's text with its parameters (:name => value, or values for ?): an int binds as an
     * integer, a float as a real, null as NULL, a bool as 0 or 1, anything else as text. A write outside write() on a
     * network database is a transaction of its own behind the global guard (a restore waits for it, and it for a
     * restore); any statement that lost a deadlock or a lock wait had no effect and runs again.
     */
    public function run(string $sql, array $params = []): OdqResult
    {
        return $this->execute($sql, $params, true);
    }

    /* The same for a statement already in this dialect's own words (a hand-made form, the migrations): not rendered. */
    public function native(string $sql, array $params = []): OdqResult
    {
        return $this->execute($sql, $params, false);
    }

    /* Every row, in SQLite's types. */
    public function rows(string $sql, array $params = []): array
    {
        return $this->run($sql, $params)->all();
    }

    /* The first row, or null. */
    public function row(string $sql, array $params = []): ?array
    {
        return $this->run($sql, $params)->fetch();
    }

    /* The first column of the first row (null when it is NULL), or $default when there is no row. */
    public function value(string $sql, array $params = [], $default = null)
    {
        $row = $this->row($sql, $params);
        return $row === null ? $default : array_values($row)[0];
    }

    /* Rows the last INSERT, UPDATE or DELETE changed, as SQLite counts them (an upsert's update is 1, a matched row 1). */
    public function changes(): int
    {
        return $this->changes;
    }

    /* The id the last INSERT made (a table's auto id or its rowid), kept when an INSERT made none, as SQLite keeps it. */
    public function insertId(): int
    {
        return $this->lastId;
    }

    /* A statement, rendered or native, run with the rules of run() (the write's own transaction, the retries). */
    private function execute(string $sql, array $params, bool $render): OdqResult
    {
        $this->connect();
        // A lone write on a network database: its own transaction, behind the global guard, retried as write() retries.
        if ($this->depth === 0 && !$this->bare && $this->dialect !== 'sqlite' && OdqSql::isWrite($sql)) {
            return $this->write('', fn(OdqDb $db) => $db->once($sql, $params, $render));
        }
        for ($attempt = 1; ; $attempt++) {
            try {
                return $this->once($sql, $params, $render);
            } catch (OdqDbError $e) {
                // A connection gone before the statement ran (a persistent one the server closed): a new one, once.
                if ($e->kind === 'gone' && $this->depth === 0 && $attempt === 1) {
                    $this->close();
                    $this->connect();
                    continue;
                }
                if ($this->depth > 0 || !$e->retryable() || $attempt >= 5) {
                    throw $e;
                }
                $this->retried($e, $attempt);
            }
        }
    }

    /* Notes a retry and waits before it: 2 to 10 ms times the try, at random. */
    private function retried(OdqDbError $e, int $attempt): void
    {
        $this->retries++;
        self::observe('retry', ['why' => $e->kind === 'busy' ? 'busy' : $e->kind]);
        usleep(random_int(self::WAIT_MIN_US, self::WAIT_MAX_US) * $attempt);
    }

    /* One statement, once: rendered, bound, run; its changed rows, its id, the change number's mark. */
    private function once(string $sql, array $params, bool $render): OdqResult
    {
        // A transaction a statement broke runs nothing more: the work hears of it at once, and write() at its COMMIT.
        if ($this->depth > 0 && $this->broken !== null) {
            throw $this->brokenError();
        }
        $text = $render ? $this->sql($sql) : $sql;
        // A float bound as a value: PDO binds it as text (SQLite then compares it as text, PostgreSQL types it by its
        // column), so it goes into the statement as its own literal, a real everywhere, as SQLite3 bound it.
        [$text, $params] = self::floatsInline($text, $params, $this->dialect);
        $my = $this->dialect === 'mysql' || $this->dialect === 'mariadb';
        // MySQL's insert-if-absent of one row (the rewriter's mark): a duplicate key is the row SQLite ignores.
        $ignoreOne = $my && str_contains($text, '/* odq-ignore */');
        // Of several rows: INSERT IGNORE in a savepoint, refused when a warning other than a duplicate came.
        $ignoreMany = $my && str_contains($text, '/* odq-ignore-many */');
        $verb = OdqSql::verb($text)[0];
        $insert = $verb === 'INSERT' || $verb === 'REPLACE';
        // PostgreSQL gives an INSERT's id by RETURNING (lastval() would abort a transaction where no id was drawn), added
        // by the layer before the statement's closing ";", and read only when the layer added it.
        $idColumn = $insert ? $this->idColumn($sql) : null;
        $returning = false;
        if ($idColumn !== null && $this->dialect === 'pgsql') {
            $tokens = OdqSql::tokens($text);
            $words = array_map('strtoupper', array_column(array_filter($tokens, fn($tok) => $tok[0] === OdqSql::WORD), 1));
            // A statement with a RETURNING of its own (a word, not a text that says it) gives its rows to the caller.
            if (!in_array('RETURNING', $words, true)) {
                // The end: before a closing ";" (and a comment after it), else after the last token.
                $end = count($tokens);
                for ($k = count($tokens) - 1; $k >= 0; $k--) {
                    if ($tokens[$k][0] === OdqSql::WS || $tokens[$k][0] === OdqSql::CMT) {
                        continue;
                    }
                    if ($tokens[$k][0] === OdqSql::OP && $tokens[$k][1] === ';') {
                        $end = $k;
                    }
                    break;
                }
                $text = implode('', array_column(array_slice($tokens, 0, $end), 1))
                    . "\nRETURNING " . OdqSchema::q('pgsql', $idColumn) . ', (xmax = 0) AS odq_inserted';
                $returning = true;
            }
        }
        $t0 = hrtime(true);
        try {
            if ($ignoreMany) {
                $this->pdo->exec('SAVEPOINT odq_ignore');
            }
            $st = $this->prepare($text);
            foreach ($params as $k => $v) {
                $st->bindValue(is_int($k) ? $k + 1 : ':' . ltrim((string)$k, ':'), self::bound($v), self::paramType($v));
            }
            try {
                $st->execute();
            } catch (PDOException $e) {
                // A duplicate key of an insert-if-absent: nothing changed, the last id stays (as SQLite keeps both).
                if ($ignoreOne && (int)($e->errorInfo[1] ?? 0) === 1062) {
                    $this->changes = 0;
                    $this->statements++;
                    return new OdqResult($st, $this);
                }
                throw $e;
            }
            if ($ignoreMany) {
                $warnings = $this->pdo->query('SHOW WARNINGS')->fetchAll(PDO::FETCH_NUM);
                $other = array_values(array_filter($warnings, fn($w) => (int)$w[1] !== 1062));
                if ($other) {
                    $this->pdo->exec('ROLLBACK TO SAVEPOINT odq_ignore');
                    throw new OdqDbError("an insert-if-absent's row was refused: {$other[0][1]} {$other[0][2]}", '23000',
                        (int)$other[0][1], 'constraint');
                }
                $this->pdo->exec('RELEASE SAVEPOINT odq_ignore');
            }
        } catch (PDOException $e) {
            $err = OdqDbError::from($e, $this->dialect);
            // A transaction this statement broke: PostgreSQL's by any failure (COMMIT would keep nothing and say nothing),
            // MySQL's by a deadlock (the server rolled all of it back).
            if ($this->depth > 0 && ($this->dialect === 'pgsql' || ($my && $err->kind === 'deadlock'))) {
                $this->broken = $err;
            }
            self::observe('error', ['kind' => $err->kind]);
            throw $err;
        }
        $this->statements++;
        $write = in_array($verb, ['INSERT', 'UPDATE', 'DELETE', 'REPLACE'], true);
        self::observe('query', ['kind' => $write ? 'write' : 'read', 'ms' => (hrtime(true) - $t0) / 1e6]);
        if ($write) {
            $this->changes = $st->rowCount();
            // MySQL counts an upsert's updated row and a REPLACE of a row there as 2, SQLite every row it inserted or
            // updated as 1: of VALUES, the rows given (an INSERT ... SELECT's count stays MySQL's).
            if ($my && $this->changes > 0 && (stripos($text, 'ON DUPLICATE KEY UPDATE') !== false || $verb === 'REPLACE')) {
                $this->changes = OdqSql::valuesRows($text) ?? $this->changes;
            }
            if ($insert) {
                // A plain INSERT's rows of VALUES (its ids are handed out together); none for an upsert, a REPLACE or an
                // insert-if-absent, whose rows are not all new.
                // (MySQL's alone: SQLite and PostgreSQL name the last row themselves.)
                $plainRows = $my && $verb === 'INSERT' && !$ignoreOne && !$ignoreMany && stripos($text, 'ON DUPLICATE KEY UPDATE') === false
                    ? OdqSql::valuesRows($text) : null;
                $this->noteId($st, $returning ? $idColumn : null, $plainRows);
            }
            $this->noteStamp($sql);
        }
        return new OdqResult($st, $this);
    }

    /*
     * $text with every finite float of $params written in as a literal of $dialect's double (in parentheses: a minus
     * after a minus would start a comment), and those parameters taken out: PDO has no real type to bind one with.
     * Integers, texts and NULLs stay bound (an integer bound to a text column compares as text, as on SQLite).
     */
    private static function floatsInline(string $text, array $params, string $dialect): array
    {
        $floats = array_filter($params, fn($v) => is_float($v) && is_finite($v));
        if (!$floats) {
            return [$text, $params];
        }
        $out = '';
        $position = 0;
        $kept = [];
        foreach (OdqSql::tokens($text) as [$type, $tok]) {
            if ($type !== OdqSql::PARAM) {
                $out .= $tok;
                continue;
            }
            // ? takes the next positional value (0-based keys), :name its own (with or without its colon).
            $key = $tok[0] === '?' ? $position++ : (array_key_exists($tok, $params) ? $tok : substr($tok, 1));
            $value = $params[$key] ?? null;
            if (is_float($value) && is_finite($value)) {
                // var_export writes the shortest text that reads back as the same float (850.5, 1.0E+25). A double, as
                // SQLite3 bound it: SQLite's is any such literal, MySQL's one with an exponent (850.5 alone is a DECIMAL),
                // PostgreSQL's a cast (its literal is a numeric).
                $literal = var_export($value, true);
                if ($dialect === 'mysql' || $dialect === 'mariadb') {
                    $literal .= stripos($literal, 'E') === false ? 'E0' : '';
                } elseif ($dialect === 'pgsql') {
                    $literal = "CAST($literal AS DOUBLE PRECISION)";
                }
                $out .= "($literal)";
                continue;
            }
            $out .= $tok;
            // A positional value kept moves to its new place; a named one stays named.
            if ($tok[0] === '?') {
                $kept[] = $value;
            }
        }
        // Named values that are no float stay as they were; positional ones are the kept list.
        $named = array_filter($params, fn($v, $k) => !is_int($k) && !(is_float($v) && is_finite($v)), ARRAY_FILTER_USE_BOTH);
        return [$out, $named + $kept];
    }

    /* A prepared statement: PostgreSQL's without a named statement of the server's (one round trip, not two). */
    private function prepare(string $text): PDOStatement
    {
        return $this->dialect === 'pgsql' ? $this->pdo->prepare($text, [PDO::PGSQL_ATTR_DISABLE_PREPARES => true])
            : $this->pdo->prepare($text);
    }

    /* A parameter's value as it is bound: a bool as 0 or 1 (SQLite3 bound it as an integer), anything else as it is (a
       finite float is no parameter by now: floatsInline() wrote it into the statement; INF and NAN go as their text). */
    private static function bound($v)
    {
        return is_bool($v) ? (int)$v : $v;
    }

    /* A parameter's PDO type: an int (and a bool) an integer, null NULL, anything else text. */
    private static function paramType($v): int
    {
        if (is_int($v) || is_bool($v)) {
            return PDO::PARAM_INT;
        }
        return $v === null ? PDO::PARAM_NULL : PDO::PARAM_STR;
    }

    /* The column whose value an INSERT into the statement's table makes: its auto id, else its rowid (network). */
    private function idColumn(string $sql): ?string
    {
        if ($this->dialect === 'sqlite') {
            return 'rowid';
        }
        $table = OdqSql::changedTable($sql);
        $def = $table !== null ? OdqSchema::main()->table($table) : null;
        if ($def === null) {
            return null;
        }
        foreach ($def['columns'] as $col) {
            if ($col['type'] === 'auto') {
                return $col['name'];
            }
        }
        return !empty($def['rowid']) ? 'rowid' : null;
    }

    /*
     * The id an INSERT made: SQLite's and MySQL's from the connection, PostgreSQL's from the RETURNING the layer added
     * ($idColumn null: none added, the caller's own RETURNING left to the caller). MySQL names the first of the rows a plain
     * INSERT of VALUES inserted ($rows of them), SQLite the last: the last, as SQLite.
     */
    private function noteId(PDOStatement $st, ?string $idColumn, ?int $rows = null): void
    {
        if ($this->dialect === 'pgsql') {
            if ($idColumn === null) {
                return;
            }
            // The last row it inserted (an upsert's updated row is no new one: SQLite keeps the id then).
            foreach ($st->fetchAll(PDO::FETCH_NUM) as $r) {
                if ($r[1] === true || $r[1] === 't' || $r[1] === 1) {
                    $this->lastId = (int)$r[0];
                }
            }
            return;
        }
        // SQLite: the connection's last rowid; MySQL: the AUTO_INCREMENT value this statement made (0 when it made none).
        $id = (int)$this->pdo->lastInsertId();
        if ($id > 0 && $this->dialect !== 'sqlite' && $rows !== null && $rows > 1 && $this->changes === $rows) {
            // Their ids follow each other by the server's step (InnoDB hands a statement's out together; replication may
            // set a step of more than 1), read the first time it is needed.
            $this->idStep ??= max(1, (int)$this->pdo->query('SELECT @@auto_increment_increment')->fetchColumn());
            $id += ($rows - 1) * $this->idStep;
        }
        if ($id > 0 && ($this->changes > 0 || $this->dialect === 'sqlite')) {
            $this->lastId = $id;
        }
    }

    /*
     * The rankings' change number on a network database: a statement that changed PlayLog, Play or Member marks its
     * transaction, whose commit raises one of BoardStamp's 16 rows. SQLite's triggers do it there.
     */
    private function noteStamp(string $sql): void
    {
        if ($this->dialect === 'sqlite' || $this->changes === 0) {
            return;
        }
        $table = OdqSql::changedTable($sql);
        if ($table !== null && in_array($table, OdqSchema::main()->stampTables(), true)) {
            $this->stampDue = true;
        }
    }

    /* Raises the change number: one of the 16 rows, at random, so that two savers seldom wait for each other's row. */
    private function raiseStamp(): void
    {
        $slots = (int)(OdqSchema::main()->table('BoardStamp')['slots'] ?? 16);
        $this->pdo->exec('UPDATE ' . $this->q('BoardStamp') . ' SET ' . $this->q('n') . ' = ' . $this->q('n') . ' + 1 WHERE '
            . $this->q('slot') . ' = ' . random_int(0, $slots - 1));
        $this->stampDue = false;
    }

    // ---------------------------------------------------------------------------------------------- transactions

    /*
     * A write transaction for $guard (what it keeps others out of: 'member' for the accounts' numbers, 'player:5' for one
     * player's state; '' for none but the global guard): $work($db) runs inside it and its result is returned. SQLite:
     * BEGIN IMMEDIATE, the whole file, as now. MySQL and MariaDB: the global row of OdqLock shared (a restore takes it
     * alone), then the guard's own row, both held until COMMIT or ROLLBACK whatever becomes of the request. PostgreSQL:
     * the same as advisory locks of the transaction. The work runs again, whole, on a deadlock, a lock wait or a
     * serialisation failure, up to $tries times: it must hold no effect outside the database. A write() inside a write()
     * joins it (its guard taken too).
     */
    public function write(string $guard, callable $work, int $tries = 5)
    {
        $this->connect();
        if ($this->depth > 0) {
            // Joined: the outer transaction's commit and retries are this one's too.
            $this->takeGuard($guard);
            $this->depth++;
            try {
                return $work($this);
            } finally {
                $this->depth--;
            }
        }
        for ($attempt = 1; ; $attempt++) {
            $committing = false;
            $t0 = microtime(true);
            try {
                // A connection a lost one left closed (below) is opened again here.
                $this->connect();
                $this->begin($guard);
                $out = $work($this);
                if ($this->stampDue) {
                    $this->raiseStamp();
                }
                // A statement broke the transaction (and the work went on): its error now, a deadlock's to be run again; a
                // PostgreSQL failure the work let go would otherwise COMMIT nothing and say nothing.
                if ($this->broken !== null) {
                    throw $this->brokenError();
                }
                $committing = true;
                $this->commit();
                self::observe('transaction', ['guard' => self::guardKind($guard), 'outcome' => 'committed']);
                return $out;
            } catch (Throwable $e) {
                $this->rollback();
                $err = $e instanceof PDOException ? OdqDbError::from($e, $this->dialect) : $e;
                // SQLite's BUSY after its whole wait is today's one wait: no more tries (tests/game/lock.php).
                if ($err instanceof OdqDbError && $err->kind === 'busy') {
                    $err->quick = microtime(true) - $t0 < max(1, $this->settings->lockTimeout) - 0.5;
                }
                // A connection lost before COMMIT was sent lost the transaction with it (the server rolls back what it
                // had): a new connection runs the work again. Lost at the COMMIT, the outcome is unknown: no second run.
                $gone = $err instanceof OdqDbError && $err->kind === 'gone' && !$committing;
                if ($gone) {
                    $this->close();
                }
                $again = $err instanceof OdqDbError && ($err->retryable() || $gone) && !$committing && $attempt < $tries;
                self::observe('transaction', ['guard' => self::guardKind($guard), 'outcome' => $again ? 'retried' : 'rolled_back']);
                if (!$again) {
                    throw $err;
                }
                $this->retried($err, $attempt);
            }
        }
    }

    /*
     * A transaction with no guard, for the migrations alone (they hold the migration's own lock, and the guards' table may
     * not be there yet): SQLite's BEGIN IMMEDIATE, PostgreSQL's BEGIN (its schema statements are transactional); on MySQL
     * and MariaDB none, as a schema statement commits there whatever is open (each step is written to be run again). The
     * work runs once.
     */
    public function plain(callable $work)
    {
        $this->connect();
        if ($this->depth > 0) {
            return $work($this);
        }
        if ($this->dialect === 'mysql' || $this->dialect === 'mariadb') {
            // No transaction to open; the work's writes are their own statements, without the guards.
            $this->bare = true;
            try {
                return $work($this);
            } finally {
                $this->bare = false;
            }
        }
        try {
            if ($this->dialect === 'sqlite') {
                $this->pdo->exec('BEGIN IMMEDIATE');
            } else {
                $this->pdo->beginTransaction();
            }
        } catch (PDOException $e) {
            throw OdqDbError::from($e, $this->dialect);
        }
        $this->depth = 1;
        $this->stampDue = false;
        $this->broken = null;
        try {
            $out = $work($this);
            if ($this->stampDue) {
                $this->raiseStamp();
            }
            if ($this->broken !== null) {
                throw $this->brokenError();
            }
            $this->commit();
            return $out;
        } catch (Throwable $e) {
            $this->rollback();
            throw $e instanceof PDOException ? OdqDbError::from($e, $this->dialect) : $e;
        }
    }

    /* The guard's family for the metrics' label (player:5 is player; '' is none). */
    private static function guardKind(string $guard): string
    {
        $family = explode(':', $guard, 2)[0];
        return $family === '' ? 'none' : str_replace('-', '_', $family);
    }

    /* Opens the transaction and takes its guards. */
    private function begin(string $guard): void
    {
        $this->stampDue = false;
        $this->broken = null;
        $this->guards = [];
        try {
            if ($this->dialect === 'sqlite') {
                // The database's write lock at once (a deferred BEGIN could fail at its first write, past the busy wait).
                $this->pdo->exec('BEGIN IMMEDIATE');
            } else {
                $this->pdo->beginTransaction();
            }
            $this->depth = 1;
            if ($this->dialect !== 'sqlite') {
                $this->takeGlobal($guard === 'restore');
                if ($guard !== 'restore') {
                    $this->takeGuard($guard);
                }
            }
        } catch (PDOException $e) {
            throw OdqDbError::from($e, $this->dialect);
        }
    }

    /* The global guard: shared by every write, alone for a restore (which then needs no other). */
    private function takeGlobal(bool $alone): void
    {
        if ($this->dialect === 'pgsql') {
            $this->pdo->query($alone ? "SELECT pg_advisory_xact_lock(hashtextextended('opendmtq:global', 0))"
                : "SELECT pg_advisory_xact_lock_shared(hashtextextended('opendmtq:global', 0))")->fetchAll();
            return;
        }
        $this->pdo->query("SELECT name FROM `OdqLock` WHERE name = 'global' " . ($alone ? 'FOR UPDATE' : 'LOCK IN SHARE MODE'))->fetchAll();
    }

    /* A guard's own lock, held to the end of the transaction (taken once per transaction; '' takes none). */
    private function takeGuard(string $guard): void
    {
        // One lock whatever the case of its ASCII letters ('site-user:Ann' is 'site-user:ann': the accounts' names are
        // case-free, and SQLite's one lock kept both out), and a long one by its hash (OdqLock's key takes 191 characters).
        $guard = strtolower($guard);
        if ($guard === '' || $this->dialect === 'sqlite' || isset($this->guards[$guard])) {
            return;
        }
        if ($this->dialect === 'pgsql') {
            $st = $this->pdo->prepare('SELECT pg_advisory_xact_lock(hashtextextended(:g, 0))', [PDO::PGSQL_ATTR_DISABLE_PREPARES => true]);
            $st->execute([':g' => 'opendmtq:' . $guard]);
            $st->fetchAll();
        } else {
            // The row's lock is taken by the upsert itself (an exclusive lock on the key, made where it is missing).
            $st = $this->pdo->prepare('INSERT INTO `OdqLock` (name) VALUES (:g) ON DUPLICATE KEY UPDATE name = name');
            // Bytes are never fewer than characters: a name of 191 bytes fits the key's 191 characters.
            $st->execute([':g' => strlen($guard) <= 191 ? $guard : 'sha256:' . hash('sha256', $guard)]);
        }
        $this->guards[$guard] = true;
    }

    /* Commits the open transaction. */
    private function commit(): void
    {
        try {
            if ($this->dialect === 'sqlite') {
                $this->pdo->exec('COMMIT');
            } else {
                $this->pdo->commit();
            }
        } catch (PDOException $e) {
            throw OdqDbError::from($e, $this->dialect);
        } finally {
            $this->depth = 0;
            $this->guards = [];
        }
    }

    /* Rolls back the open transaction, if any (quietly: the error that led here is the one that matters). */
    private function rollback(): void
    {
        $this->depth = 0;
        $this->guards = [];
        $this->stampDue = false;
        $this->broken = null;
        if ($this->pdo === null) {
            return;
        }
        try {
            if ($this->dialect === 'sqlite') {
                // SQLite says when none is open (BEGIN IMMEDIATE may be what failed): that is no error here.
                $this->pdo->exec('ROLLBACK');
            } elseif ($this->pdo->inTransaction()) {
                $this->pdo->rollBack();
            }
        } catch (Throwable $ignored) {
            // The connection may be gone: the server rolled it back then.
        }
    }

    /*
     * A statement a transaction may lose (the play's log row): true when it ran, false when it failed and left the rest of
     * the transaction as it was. On PostgreSQL under a SAVEPOINT. A deadlock, a lock wait or a lost connection is no such
     * failure: it goes up, and write() runs the whole work again.
     */
    public function soft(string $sql, array $params = []): bool
    {
        $this->connect();
        // On a broken transaction not even a savepoint is taken (PostgreSQL refuses every statement there).
        if ($this->depth > 0 && $this->broken !== null) {
            throw $this->brokenError();
        }
        $savepoint = $this->dialect === 'pgsql' && $this->depth > 0;
        // A statement the code let fail before this one still broke the transaction: that stays.
        $brokenBefore = $this->broken;
        $name = 'odq_soft_' . (++$this->savepoints);
        if ($savepoint) {
            $this->pdo->exec("SAVEPOINT $name");
        }
        try {
            $this->run($sql, $params);
            if ($savepoint) {
                $this->pdo->exec("RELEASE SAVEPOINT $name");
            }
            return true;
        } catch (OdqDbError $e) {
            if ($e->retryable() || in_array($e->kind, ['gone', 'connect', 'refused'], true)) {
                throw $e;
            }
            if ($savepoint) {
                // Back to before it: the transaction goes on, its other statements kept.
                $this->pdo->exec("ROLLBACK TO SAVEPOINT $name");
                $this->broken = $brokenBefore;
            }
            return false;
        }
    }

    /*
     * What a statement on a broken transaction, and its COMMIT, throw: a deadlock's or a serialization failure's own error
     * (write() runs the work again), else 'lost' (the database keeps none of the transaction), the first error inside.
     */
    private function brokenError(): OdqDbError
    {
        if ($this->broken->retryable()) {
            return $this->broken;
        }
        return new OdqDbError('a statement of the transaction failed, so the database keeps none of it', '25P02', 0, 'lost', $this->broken);
    }

    // ---------------------------------------------------------------------------------------------- the schema

    /* True when the database has the table (the schema's name, in its case). */
    public function tableExists(string $table): bool
    {
        $this->connect();
        if ($this->dialect === 'sqlite') {
            return (bool)$this->native("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :t", [':t' => $table])->fetch();
        }
        if ($this->dialect === 'pgsql') {
            // In this server's own schema only (the path also holds public, for an extension made there).
            return (bool)$this->native('SELECT 1 FROM pg_tables WHERE schemaname = current_schema() AND tablename = :t', [':t' => $table])->fetch();
        }
        return (bool)$this->native('SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = :t',
            [':t' => $table])->fetch();
    }

    /* The schema's version this database is at (OdqSchema's newest row), or null before its first migration. */
    public function schemaVersion(): ?int
    {
        if (!$this->tableExists('OdqSchema')) {
            return null;
        }
        $v = $this->native('SELECT MAX(' . $this->q('version') . ') AS v FROM ' . $this->q('OdqSchema'))->fetch()['v'] ?? null;
        return $v === null ? null : (int)$v;
    }

    /*
     * True when the database takes no writes (readiness says read_only then: a replica would take every read
     * and lose every save): MySQL's and MariaDB's read_only (super_read_only with it) or a read-only session, PostgreSQL in
     * recovery (a standby) or a read-only session, a SQLite file the process may not write (or its folder, for its
     * journal).
     */
    public function readOnly(): bool
    {
        $this->connect();
        if ($this->dialect === 'sqlite') {
            $path = $this->settings->path;
            return !is_writable($path) || !is_writable(dirname($path));
        }
        if ($this->dialect === 'pgsql') {
            return $this->native("SELECT (pg_is_in_recovery() OR current_setting('transaction_read_only') = 'on') AS ro")->fetch()['ro'] === 1;
        }
        // The server's read_only and the session's own (MySQL's transaction_read_only, MariaDB's tx_read_only), each as
        // text: MySQL's read_only is 0 or 1, MariaDB's from 11.0 on OFF, ON, NO_LOCK or NO_LOCK_NO_ADMIN (and ON is 0 as a
        // number). Read-only unless 0 or OFF.
        $session = $this->dialect === 'mariadb' ? '@@session.tx_read_only' : '@@session.transaction_read_only';
        $row = $this->native("SELECT @@global.read_only AS g, $session AS s")->fetch();
        $on = fn($v) => !in_array(strtoupper(trim((string)$v)), ['', '0', 'OFF'], true);
        return $on($row['g']) || $on($row['s']);
    }

    /*
     * The database's size in bytes, for the Database card and the metrics: the SQLite file (with its write-ahead log), the
     * data and indexes of this database's tables on MySQL and MariaDB, pg_database_size on PostgreSQL.
     */
    public function size(): int
    {
        $this->connect();
        if ($this->dialect === 'sqlite') {
            $path = $this->settings->path;
            return (int)@filesize($path) + (int)@filesize("$path-wal");
        }
        if ($this->dialect === 'pgsql') {
            return (int)$this->native('SELECT pg_database_size(current_database()) AS n')->fetch()['n'];
        }
        return (int)$this->native('SELECT COALESCE(SUM(data_length + index_length), 0) AS n FROM information_schema.tables
            WHERE table_schema = DATABASE()')->fetch()['n'];
    }

    // ---------------------------------------------------------------------------------------------- local dates

    /* A Unix time column's day in the server's zone, as SQLite's date(col, 'unixepoch', 'localtime') gives it. */
    public function localDay(string $col): string
    {
        return match ($this->dialect()) {
            'sqlite' => "date($col, 'unixepoch', 'localtime')",
            'pgsql' => "to_char(to_timestamp($col), 'YYYY-MM-DD')",
            default => "DATE_FORMAT(FROM_UNIXTIME($col), '%Y-%m-%d')",
        };
    }

    /* Its weekday, '0' for Sunday to '6', as SQLite's strftime('%w', ...) gives it (text). */
    public function localWeekday(string $col): string
    {
        return match ($this->dialect()) {
            'sqlite' => "strftime('%w', $col, 'unixepoch', 'localtime')",
            'pgsql' => "CAST(CAST(EXTRACT(DOW FROM to_timestamp($col)) AS integer) AS text)",
            default => "DATE_FORMAT(FROM_UNIXTIME($col), '%w')",
        };
    }

    /* Its hour, '00' to '23', as SQLite's strftime('%H', ...) gives it (text). */
    public function localHour(string $col): string
    {
        return match ($this->dialect()) {
            'sqlite' => "strftime('%H', $col, 'unixepoch', 'localtime')",
            'pgsql' => "to_char(to_timestamp($col), 'HH24')",
            default => "DATE_FORMAT(FROM_UNIXTIME($col), '%H')",
        };
    }

    /* Tells the observer, if any. */
    private static function observe(string $event, array $data): void
    {
        if (self::$observer !== null) {
            (self::$observer)($event, $data);
        }
    }
}

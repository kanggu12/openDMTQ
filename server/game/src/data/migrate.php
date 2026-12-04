<?php
/*
 * The migrations: whichever part starts first brings the database to the schema's version, under a lock
 * the whole database shares, so that two starts at once never migrate twice (the second waits, then finds nothing to do)
 * and a start killed while it holds the lock frees it at once (the lock is the connection's, or the process's file).
 *
 *   1. The lock: SQLite a flock on dmtq.db3.lock beside the database (LockFileEx on Windows), MySQL and MariaDB
 *      GET_LOCK, PostgreSQL a session advisory lock; waited for up to $options['wait'] seconds (600 by default).
 *   2. SQLite only, step 0, at every start as now: odq_sqlite_upgrade() (sqlite_upgrade.php: today's setup-db.php, moved
 *      whole), when it is there.
 *   3. The versions of server/schema/schema.json above the database's, in order, each in a transaction where the dialect
 *      allows it (SQLite, PostgreSQL; MySQL commits at each schema statement, so each step is written to be run again),
 *      each ending with its row in OdqSchema.
 *   A database newer than the code is left as it is: OdqMigrateNewer, with the words the start says.
 */

require_once __DIR__ . '/db.php';
// Today's setup-db.php, moved whole (after 0.11.3): step 0 of SQLite.
if (is_file(__DIR__ . '/sqlite_upgrade.php')) {
    require_once __DIR__ . '/sqlite_upgrade.php';
}

/* A database prepared by a newer OpenDMTQ than this one: the part does not start, and says so. */
final class OdqMigrateNewer extends RuntimeException
{
    // The database's version, the code's, and the release that made the database's (from its OdqSchema row's name, which
    // starts with it: "0.12.0: ..."), '' when it does not say.
    public int $version;
    public int $codeVersion;
    public string $release;

    public function __construct(int $version, int $code, string $release)
    {
        // The start's words (the Database card's db.newer_start says the same in both languages).
        parent::__construct("This database was prepared by a newer OpenDMTQ (version $version). Start OpenDMTQ "
            . ($release !== '' ? "$release or newer." : 'of that version or newer.'));
        $this->version = $version;
        $this->codeVersion = $code;
        $this->release = $release;
    }
}

/* The migration lock was not taken in time (another start holds it). */
final class OdqMigrateBusy extends RuntimeException
{
}

final class OdqMigrate
{
    // --check's answers: the database at the code's version, behind it (or empty), ahead of it.
    public const CURRENT = 0, BEHIND = 3, AHEAD = 4;

    /*
     * Brings $db to the schema's version and returns what it did: ['from' => version or null, 'to' => version, 'steps' =>
     * [what each did], 'waited' => seconds for the lock]. $options: wait (seconds for the lock, 600), by (who applies it:
     * the part, for OdqSchema.applied_by), state (the folder of the files import_files copies: OPENDMTQ_STATE, else the
     * SQLite file's), step0 (false: no SQLite step 0, for a caller that ran setup-db.php itself), lock (false: the caller
     * holds the migration lock already, from lock()), log (a callable for each line said), schema (another OdqSchema, a
     * test's).
     */
    public static function run(OdqDb $db, array $options = []): array
    {
        $schema = $options['schema'] ?? OdqSchema::main();
        $log = $options['log'] ?? fn(string $line) => null;
        $t0 = microtime(true);
        $release = ($options['lock'] ?? true) ? self::lock($db, (int)($options['wait'] ?? 600)) : fn() => null;
        $waited = microtime(true) - $t0;
        try {
            $from = $db->schemaVersion();
            // Newer than the code: nothing is touched.
            if ($from !== null && $from > $schema->version()) {
                // The release that made it, from its version's own row.
                $name = (string)$db->native('SELECT ' . $db->q('name') . ' FROM ' . $db->q('OdqSchema') . ' WHERE '
                    . $db->q('version') . ' = :v', [':v' => $from])->fetch()['name'];
                throw new OdqMigrateNewer($from, $schema->version(), preg_match('/^(\d+\.\d+\.\d+)/', $name, $m) ? $m[1] : '');
            }
            $steps = [];
            // SQLite's step 0: today's setup-db.php from its folder check to its name repairs, as at every start now.
            if ($db->dialect() === 'sqlite' && ($options['step0'] ?? true) && function_exists('odq_sqlite_upgrade')) {
                // Step 0 opens the file itself and may make it anew (a missing or empty one, through a scratch file put
                // in its place): the layer's own connection, which would still read the file it replaced, is closed first
                // and opened again on what step 0 left. The lock is its own file's: it stays held.
                $db->close();
                odq_sqlite_upgrade($db->settings()->path);
                $steps[] = 'sqlite step 0';
            }
            foreach ($schema->migrations() as $m) {
                if ($from !== null && $m['version'] <= $from) {
                    continue;
                }
                $done = $db->plain(function (OdqDb $db) use ($m, $schema, $options) {
                    $out = [];
                    foreach ($m['steps'] as $step) {
                        $out[] = self::step($db, $schema, (int)$m['version'], $step, $options);
                    }
                    // The version's row, last: a migration cut short is done again from its start (its steps are).
                    $db->native('INSERT INTO ' . $db->q('OdqSchema') . ' (' . implode(', ', array_map([$db, 'q'], ['version', 'name', 'applied_at', 'applied_by']))
                        . ') VALUES (:v, :n, :t, :b)', [':v' => (int)$m['version'], ':n' => mb_substr((string)$m['name'], 0, 191),
                        ':t' => time(), ':b' => mb_substr((string)($options['by'] ?? 'opendmtq'), 0, 191)]);
                    return $out;
                });
                $steps[] = "version {$m['version']}: " . implode('; ', array_filter($done));
                $log("opendmtq: the database is at schema version {$m['version']} now");
            }
            return ['from' => $from, 'to' => $db->schemaVersion(), 'steps' => $steps, 'waited' => $waited];
        } finally {
            $release();
        }
    }

    /* Where the database stands against the code: CURRENT, BEHIND (an empty one too) or AHEAD (--check's exit status). */
    public static function status(OdqDb $db, ?OdqSchema $schema = null): int
    {
        $schema ??= OdqSchema::main();
        $v = $db->schemaVersion();
        if ($v === null || $v < $schema->version()) {
            return self::BEHIND;
        }
        return $v > $schema->version() ? self::AHEAD : self::CURRENT;
    }

    // ------------------------------------------------------------------------------------------------- the lock

    /*
     * Takes the migration lock, waiting up to $wait seconds; returns what gives it back. Tried every 100 ms, so that the
     * wait has an end on every dialect (a lock of the session: DDL commits a transaction, so a row's lock would not hold).
     */
    public static function lock(OdqDb $db, int $wait): callable
    {
        $deadline = microtime(true) + max(0, $wait);
        $dialect = $db->dialect();
        if ($dialect === 'sqlite') {
            // A file beside the database that every part of a one-PC install shares (PHP's flock is LockFileEx on Windows).
            $path = $db->settings()->path . '.lock';
            $fh = @fopen($path, 'c');
            if ($fh === false) {
                throw new OdqMigrateBusy("cannot open the migration's lock file $path");
            }
            while (!flock($fh, LOCK_EX | LOCK_NB)) {
                if (microtime(true) >= $deadline) {
                    fclose($fh);
                    throw new OdqMigrateBusy("another start held the database's migration lock for $wait s");
                }
                usleep(100000);
            }
            return function () use ($fh) {
                flock($fh, LOCK_UN);
                fclose($fh);
            };
        }
        if ($dialect === 'pgsql') {
            // The advisory lock of the session, in this database's own lock space.
            $take = "SELECT pg_try_advisory_lock(hashtextextended('opendmtq:migrate', 0)) AS got";
            $give = "SELECT pg_advisory_unlock(hashtextextended('opendmtq:migrate', 0))";
        } else {
            // A named lock of the server: named after this database, so that two OpenDMTQ databases on one server never
            // wait for each other (GET_LOCK's names are at most 64 characters).
            $take = "SELECT GET_LOCK(LEFT(CONCAT('opendmtq:migrate:', DATABASE()), 64), 0) AS got";
            $give = "SELECT RELEASE_LOCK(LEFT(CONCAT('opendmtq:migrate:', DATABASE()), 64))";
        }
        while ((int)($db->native($take)->fetch()['got'] ?? 0) !== 1) {
            if (microtime(true) >= $deadline) {
                throw new OdqMigrateBusy("another start held the database's migration lock for $wait s");
            }
            usleep(100000);
        }
        return function () use ($db, $give) {
            try {
                // Read whole, so that the lock is given back now (a connection kept open would hold it till its end).
                $db->native($give)->all();
            } catch (Throwable $ignored) {
                // The connection gone: the server gave the lock back with it.
            }
        };
    }

    // ------------------------------------------------------------------------------------------------- the steps

    /* One step of a version; what it did, in words for the start's log ('' for nothing). */
    private static function step(OdqDb $db, OdqSchema $schema, int $version, array $step, array $options): string
    {
        $dialect = $db->dialect();
        switch ($step['do']) {
            case 'create':
                return self::create($db, $schema, $version);
            case 'add_column':
                // One column, only where it is missing (its default fills the rows there).
                $col = null;
                foreach ($schema->columns($step['table'], $dialect, $version) as $c) {
                    if ($c['name'] === $step['column']) {
                        $col = $c;
                    }
                }
                if ($col === null || in_array($col['name'], self::columnsOf($db, $step['table']), true)) {
                    return '';
                }
                $db->native($schema->addColumnSql($step['table'], $col, $dialect));
                return "{$step['table']}.{$step['column']} added";
            case 'add_index':
                foreach ($schema->table($step['table'])['indexes'] as $index) {
                    if ($index['name'] === $step['index'] && !in_array($index['name'], self::indexesOf($db, $step['table']), true)) {
                        $db->native($schema->indexSql($step['table'], $index, $dialect));
                        return "{$index['name']} made";
                    }
                }
                return '';
            case 'remake_index':
                // An index the schema has other columns for on MySQL and MariaDB than a release before had: one of these it lacks was
                // made by the step before, and one made right is left.
                foreach ($dialect === 'mysql' || $dialect === 'mariadb' ? $schema->table($step['table'])['indexes'] : [] as $index) {
                    if ($index['name'] === $step['index'] && self::indexColumnsOf($db, $step['table'], $index['name']) !== OdqSchema::indexColumns($index, $dialect)) {
                        $db->native($schema->remakeIndexSql($step['table'], $index, $dialect));
                        return "{$index['name']} made again";
                    }
                }
                return '';
            case 'drop_index':
                if (!in_array($step['index'], self::indexesOf($db, $step['table']), true)) {
                    return '';
                }
                // MySQL and MariaDB drop an index of a table; the others by its name alone.
                $db->native($dialect === 'mysql' || $dialect === 'mariadb'
                    ? 'DROP INDEX ' . $db->q($step['index']) . ' ON ' . $db->q($step['table']) : 'DROP INDEX ' . $db->q($step['index']));
                return "{$step['index']} dropped";
            case 'sql':
                // A dialect's own statements (none for a dialect the step does not name).
                foreach ($step[$dialect] ?? [] as $sql) {
                    $db->native($sql);
                }
                return '';
            case 'php':
                $method = 'php_' . $step['name'];
                if (!method_exists(self::class, $method)) {
                    throw new RuntimeException("the migration names a step this code does not have: {$step['name']}");
                }
                return self::$method($db, $options);
        }
        throw new RuntimeException("the migration has a step of a kind this code does not know: {$step['do']}");
    }

    /*
     * Every function, table, column and index of the schema (as of $version) the database lacks, and a new table's first
     * rows: a new network database gets all of it, an SQLite one the tables and columns that are new (and any of the admin
     * pages' own it lacks: they were made where first needed until now). Run again, it makes nothing.
     */
    private static function create(OdqDb $db, OdqSchema $schema, int $version): string
    {
        $dialect = $db->dialect();
        $made = [];
        foreach ($schema->functionsSql($dialect) as $sql) {
            $db->native($sql);
        }
        $existing = self::tablesOf($db);
        foreach ($schema->tableNames($dialect, $version) as $table) {
            if (!in_array($table, $existing, true)) {
                $db->native($schema->tableSql($table, $dialect, $version));
                $made[] = $table;
            } else {
                // A table from before: the columns it lacks, with their defaults.
                $have = self::columnsOf($db, $table);
                foreach ($schema->columns($table, $dialect, $version) as $col) {
                    if (!in_array($col['name'], $have, true)) {
                        $db->native($schema->addColumnSql($table, $col, $dialect));
                        $made[] = "$table.{$col['name']}";
                    }
                }
            }
            $indexes = self::indexesOf($db, $table);
            foreach ($schema->table($table)['indexes'] ?? [] as $index) {
                if (!in_array($index['name'], $indexes, true)) {
                    $db->native($schema->indexSql($table, $index, $dialect));
                }
            }
            foreach ($schema->triggerSql($table, $dialect) as $sql) {
                $db->native($sql);
            }
            foreach ($schema->seedSql($table, $dialect) as [$sql, $params]) {
                $db->native($sql, $params);
            }
        }
        return $made ? 'made ' . implode(', ', $made) : '';
    }

    // ------------------------------------------------------------------------------------------------- the catalogue

    /* The tables the database has (its own schema's on PostgreSQL, its database's on MySQL). */
    public static function tablesOf(OdqDb $db): array
    {
        $sql = match ($db->dialect()) {
            'sqlite' => "SELECT name FROM sqlite_master WHERE type = 'table'",
            'pgsql' => 'SELECT tablename FROM pg_tables WHERE schemaname = current_schema()',
            default => 'SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()',
        };
        return array_map(fn($r) => (string)array_values($r)[0], $db->native($sql)->all());
    }

    /* A table's columns, by name. */
    public static function columnsOf(OdqDb $db, string $table): array
    {
        if ($db->dialect() === 'sqlite') {
            // PRAGMA table_info: SQLite's own, as setup-db.php reads it.
            return array_column($db->native('PRAGMA table_info(' . $table . ')')->all(), 'name');
        }
        // In the table's own order (the catalogue's rows come in any order without it: MySQL 8.4 gave them by name).
        $sql = $db->dialect() === 'pgsql'
            ? 'SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :t ORDER BY ordinal_position'
            : 'SELECT column_name FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = :t ORDER BY ordinal_position';
        return array_map(fn($r) => (string)array_values($r)[0], $db->native($sql, [':t' => $table])->all());
    }

    /* A table's indexes, by name (the keys' own as each database names them, which the schema's never are). */
    public static function indexesOf(OdqDb $db, string $table): array
    {
        $sql = match ($db->dialect()) {
            'sqlite' => "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = :t",
            'pgsql' => 'SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND tablename = :t',
            default => 'SELECT DISTINCT index_name FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = :t',
        };
        return array_map(fn($r) => (string)array_values($r)[0], $db->native($sql, [':t' => $table])->all());
    }

    /* The columns of one index on MySQL or MariaDB, in its order. */
    public static function indexColumnsOf(OdqDb $db, string $table, string $index): array
    {
        $sql = 'SELECT column_name FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = :t AND index_name = :i ORDER BY seq_in_index';
        return array_map(fn($r) => (string)array_values($r)[0], $db->native($sql, [':t' => $table, ':i' => $index])->all());
    }

    // ------------------------------------------------------------------------------------------------- php steps

    /* ServerState's db_id: a random id made with the database, the part of the cache's keys that tells two servers apart. */
    private static function php_db_id(OdqDb $db, array $options): string
    {
        $db->run('INSERT OR IGNORE INTO ServerState (name, value, changed_at) VALUES (:n, :v, :t)',
            [':n' => 'db_id', ':v' => json_encode(bin2hex(random_bytes(8))), ':t' => time()]);
        return $db->changes() > 0 ? 'db_id made' : '';
    }

    /*
     * The server's secrets made with the database (ServerKey site_cookie, admin_cookie and internal: 64 hexadecimal digits
     * each, the form the parts that read them take), where none was taken in from its files: a part that runs makes none
     * later. A key made at a part's first ask came into the data at any moment (the worker's first look at the figures, the
     * site's first sign-in), so that two canonical dumps of the same data, one taken before it and one after, differed.
     */
    private static function php_keys(OdqDb $db, array $options): string
    {
        return self::makeKeys($db, ['site_cookie', 'admin_cookie', 'internal']);
    }

    /*
     * The key the sign-in providers' secrets are encrypted with (ServerKey secrets: 32 random bytes as 64 hexadecimal
     * digits, read by tools/opendmtq_tools/signin/secrets.py alone), made with the database for php_keys()'s reason.
     */
    private static function php_signin_key(OdqDb $db, array $options): string
    {
        return self::makeKeys($db, ['secrets']);
    }

    /*
     * How often each player has played each chart and cleared it (Play's plays and clears), counted from the plays kept so
     * far, at least once for a record: the saves count on from there (game.php), so that a year later, when the play log has
     * let go of these plays, the numbers stay. A best that has its numbers already keeps them. What another copy of 0.13.0 still
     * saves after this is counted by the daily clean-up (OdqMaintenance::countPlays()).
     */
    private static function php_play_counts(OdqDb $db, array $options): string
    {
        $db->run("UPDATE Play SET plays = max(1, (SELECT COUNT(*) FROM PlayLog WHERE PlayLog.user_id = Play.user_id AND PlayLog.pattern_id = Play.pattern_id)),
                  clears = max(CASE WHEN grade = 'F' THEN 0 ELSE 1 END,
                               (SELECT COUNT(*) FROM PlayLog WHERE PlayLog.user_id = Play.user_id AND PlayLog.pattern_id = Play.pattern_id AND PlayLog.grade <> 'F'))
                  WHERE plays = 0");
        return $db->changes() > 0 ? 'the plays of ' . $db->changes() . ' records counted' : '';
    }

    /* The keys of $names that the database does not have yet, each 64 hexadecimal digits: what was made, for the
       migration's report. */
    private static function makeKeys(OdqDb $db, array $names): string
    {
        $made = [];
        foreach ($names as $name) {
            // Insert-if-absent: a key the files gave (import_files runs first) or a part already made stays as it is.
            $db->run('INSERT OR IGNORE INTO ServerKey (name, secret, made_at) VALUES (:n, :s, :t)',
                [':n' => $name, ':s' => bin2hex(random_bytes(32)), ':t' => time()]);
            // What this step made, for the migration's report.
            if ($db->changes() > 0) {
                $made[] = $name;
            }
        }
        return $made ? 'keys made: ' . implode(', ', $made) : '';
    }

    /*
     * The files beside the database, copied into their tables where a row is not there yet; the files stay (an install
     * that goes back to 0.11 reads them as it did), and 0.12.0 reads them no more. The rows' forms are what the parts that
     * read them take (see "state" in server/schema/schema.json's ServerState and ServerKey):
     *   notice.json, address.json, address-moved.json, port-moved.json  ServerState notice, address, address_moved,
     *                                                                     port_moved: the file's JSON as it is
     *   admin-settings.json                                              ServerState auto_backup, owner_password_at,
     *                                                                     maintenance_message: each key's value as JSON
     *   owner.pass (the ID, then the password's hash)                    ServerKey owner: {"name", "pass"} as JSON
     *   owner-signed-out (a Unix time)                                   ServerKey owner_signed_out_at: the time
     *   download.key, admin-session.key                                  ServerKey site_cookie, admin_cookie: the key
     *   admin-sessions.json ({id: until})                                AdminSession: SHA-256 of the id, until, who ''
     *   signin-links/<sha256>.json ({"account", "next", "expires"})      OneTimeLink, the ones not run out
     *   changes.log.1, changes.log (JSON lines)                          AuditLog, the newest 5,000, oldest first
     *   live-rec/limits.json ({"cap_gb", "days"})                        LiveSetting rec_cap_gb, rec_days
     */
    private static function php_import_files(OdqDb $db, array $options): string
    {
        $dir = $options['state'] ?? (getenv('OPENDMTQ_STATE') ?: ($db->dialect() === 'sqlite' ? dirname($db->settings()->path) : ''));
        if ($dir === '' || !is_dir($dir)) {
            return '';
        }
        $dir = rtrim($dir, '/\\');
        $now = time();
        $took = [];
        // One row a name, made only where there is none (a part of 0.12.0 may have written it first).
        $state = function (string $name, string $json, int $at) use ($db, &$took) {
            $db->run('INSERT OR IGNORE INTO ServerState (name, value, changed_at) VALUES (:n, :v, :t)', [':n' => $name, ':v' => $json, ':t' => $at]);
            if ($db->changes() > 0) {
                $took[] = $name;
            }
        };
        $key = function (string $name, string $secret, int $at) use ($db, &$took) {
            $db->run('INSERT OR IGNORE INTO ServerKey (name, secret, made_at) VALUES (:n, :s, :t)', [':n' => $name, ':s' => $secret, ':t' => $at]);
            if ($db->changes() > 0) {
                $took[] = $name;
            }
        };
        // A JSON file's text when it is JSON, else null (a file cut short is no value).
        $json = function (string $file) {
            $text = @file_get_contents($file);
            return $text !== false && json_decode($text) !== null ? $text : null;
        };
        foreach (['notice.json' => 'notice', 'address.json' => 'address', 'address-moved.json' => 'address_moved',
                  'port-moved.json' => 'port_moved'] as $file => $name) {
            if (($text = $json("$dir/$file")) !== null) {
                $state($name, json_encode(json_decode($text, true), JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), (int)@filemtime("$dir/$file"));
            }
        }
        if (($text = $json("$dir/admin-settings.json")) !== null) {
            foreach ((array)json_decode($text, true) as $k => $v) {
                if (in_array($k, ['auto_backup', 'owner_password_at', 'maintenance_message'], true)) {
                    $state($k, json_encode($v, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), (int)@filemtime("$dir/admin-settings.json"));
                }
            }
        }
        $lines = @file("$dir/owner.pass", FILE_IGNORE_NEW_LINES);
        if ($lines && count($lines) >= 2 && trim($lines[0]) !== '' && trim($lines[1]) !== '') {
            $key('owner', json_encode(['name' => trim($lines[0]), 'pass' => trim($lines[1])], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE),
                (int)@filemtime("$dir/owner.pass"));
        }
        $out = @file_get_contents("$dir/owner-signed-out");
        if ($out !== false && preg_match('/^\s*([0-9]+)/', $out, $m)) {
            $key('owner_signed_out_at', $m[1], (int)@filemtime("$dir/owner-signed-out"));
        }
        foreach (['download.key' => 'site_cookie', 'admin-session.key' => 'admin_cookie'] as $file => $name) {
            $text = @file_get_contents("$dir/$file");
            if ($text !== false && trim($text) !== '') {
                $key($name, trim($text), (int)@filemtime("$dir/$file"));
            }
        }
        if (($text = $json("$dir/admin-sessions.json")) !== null) {
            $n = 0;
            foreach ((array)json_decode($text, true) as $sid => $until) {
                if (is_string($sid) && is_numeric($until) && (int)$until > $now) {
                    $db->run('INSERT OR IGNORE INTO AdminSession (id_hash, who, made_at, until) VALUES (:h, :w, :m, :u)',
                        [':h' => hash('sha256', $sid), ':w' => '', ':m' => (int)@filemtime("$dir/admin-sessions.json"), ':u' => (int)$until]);
                    $n += $db->changes();
                }
            }
            if ($n) {
                $took[] = "$n admin sign-ins";
            }
        }
        $n = 0;
        foreach (glob("$dir/signin-links/*.json") ?: [] as $file) {
            $link = json_decode((string)@file_get_contents($file), true);
            if (is_array($link) && isset($link['account'], $link['expires']) && (int)$link['expires'] > $now) {
                $db->run('INSERT OR IGNORE INTO OneTimeLink (hash, account, next, expires) VALUES (:h, :a, :x, :e)',
                    [':h' => basename($file, '.json'), ':a' => (string)$link['account'], ':x' => (string)($link['next'] ?? ''),
                     ':e' => (int)$link['expires']]);
                $n += $db->changes();
            }
        }
        if ($n) {
            $took[] = "$n one-time links";
        }
        // The record of changes, only into an empty AuditLog (its rows have no key of their own to tell one from another).
        if ((int)$db->value('SELECT COUNT(*) FROM AuditLog') === 0) {
            $rows = [];
            foreach (['changes.log.1', 'changes.log'] as $file) {
                foreach (@file("$dir/$file", FILE_IGNORE_NEW_LINES) ?: [] as $line) {
                    $row = json_decode($line, true);
                    if (is_array($row) && isset($row['at'], $row['what'])) {
                        $rows[] = $row;
                    }
                }
            }
            foreach (array_slice($rows, -5000) as $row) {
                $extra = array_diff_key($row, array_flip(['at', 'what', 'target', 'named', 'who']));
                $db->run('INSERT INTO AuditLog (at, what, target, named, who, extra) VALUES (:a, :w, :t, :n, :o, :x)',
                    [':a' => (int)$row['at'], ':w' => mb_substr((string)$row['what'], 0, 191), ':t' => (string)($row['target'] ?? ''),
                     ':n' => !empty($row['named']) ? 1 : 0, ':o' => mb_substr((string)($row['who'] ?? ''), 0, 255),
                     ':x' => $extra ? json_encode($extra, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) : null]);
            }
            if ($rows) {
                $took[] = count(array_slice($rows, -5000)) . ' changes';
            }
        }
        if (($text = $json("$dir/live-rec/limits.json")) !== null) {
            $limits = (array)json_decode($text, true);
            foreach (['cap_gb' => 'rec_cap_gb', 'days' => 'rec_days'] as $k => $name) {
                if (isset($limits[$k]) && is_numeric($limits[$k])) {
                    $db->run('INSERT OR IGNORE INTO LiveSetting (name, value) VALUES (:n, :v)', [':n' => $name, ':v' => (string)$limits[$k]]);
                    if ($db->changes() > 0) {
                        $took[] = $name;
                    }
                }
            }
        }
        return $took ? 'from the files: ' . implode(', ', $took) : '';
    }
}

<?php
/*
 * The schema, defined once in server/schema/schema.json and rendered here for each dialect: SQLite's
 * tables exactly as the server makes them today (each column's own definition from the file, word for word), MySQL's and
 * MariaDB's with BIGINT, MEDIUMTEXT, VARCHAR keys and utf8mb4 with binary NO PAD collations, PostgreSQL's with its names
 * in double quotes in the code's case, citext for the case-free names and NULLS FIRST indexes. The migrations
 * (migrate.php) run what this renders; the Python layer (tools/opendmtq_tools/data/schema.py) reads the same file.
 */

final class OdqSchema
{
    // The text collation of every MySQL and MariaDB table: byte for byte, no padding with spaces (as SQLite compares text;
    // utf8mb4_bin is PAD SPACE).
    public const BINARY = ['mysql' => 'utf8mb4_0900_bin', 'mariadb' => 'utf8mb4_nopad_bin'];
    // The case-free names' collation there (NO PAD as well).
    public const NOCASE = ['mysql' => 'utf8mb4_0900_as_ci', 'mariadb' => 'utf8mb4_general_nopad_ci'];
    // The dialects that are not SQLite: "network" in the schema's words.
    public const NETWORK = ['mysql', 'mariadb', 'pgsql'];

    // The file as read, and its tables by name.
    private array $doc;
    private array $tables = [];

    // The process's schema (the file beside the code: server/schema, /opt/opendmtq/schema in the images).
    private static ?OdqSchema $main = null;

    /* The schema the code was written for: OPENDMTQ_SCHEMA names another file (a test's). */
    public static function main(): OdqSchema
    {
        if (self::$main === null) {
            $path = getenv('OPENDMTQ_SCHEMA') ?: __DIR__ . '/../../../schema/schema.json';
            self::$main = self::load($path);
        }
        return self::$main;
    }

    /* The schema in the file $path (a test may load another). */
    public static function load(string $path): OdqSchema
    {
        $text = @file_get_contents($path);
        // Without its schema the layer can do nothing right: one clear error, naming the file.
        if ($text === false) {
            throw new RuntimeException("cannot read the database's schema at $path");
        }
        $doc = json_decode($text, true);
        if (!is_array($doc) || !isset($doc['version'], $doc['tables'])) {
            throw new RuntimeException("the database's schema at $path is not one");
        }
        $schema = new OdqSchema();
        $schema->doc = $doc;
        foreach ($doc['tables'] as $table) {
            $schema->tables[$table['name']] = $table;
        }
        return $schema;
    }

    /* The schema's newest version: what the code needs the database at. */
    public function version(): int
    {
        return (int)$this->doc['version'];
    }

    /* The migrations, oldest first: [{version, name, steps}]. */
    public function migrations(): array
    {
        $out = $this->doc['migrations'] ?? [];
        usort($out, fn($a, $b) => $a['version'] <=> $b['version']);
        return $out;
    }

    /* One table's definition as the file has it, or null for a name the schema does not have. */
    public function table(string $name): ?array
    {
        return $this->tables[$name] ?? null;
    }

    /*
     * The names of the tables $dialect has (OdqLock is MySQL's and MariaDB's alone), in the file's order; as of $version
     * when given (a table's "since" is the version that made it; 0, the default, the tables from before the versions).
     */
    public function tableNames(string $dialect, ?int $version = null): array
    {
        $out = [];
        foreach ($this->tables as $name => $table) {
            if (self::onDialect($table, $dialect) && self::asOf($table, $version)) {
                $out[] = $name;
            }
        }
        return $out;
    }

    /* True when a table or a column exists as of $version (null: the newest). */
    public static function asOf(array $item, ?int $version): bool
    {
        return $version === null || (int)($item['since'] ?? 0) <= $version;
    }

    /* The tables a backup carries (the others hold secrets, sessions, throttles, jobs, leases and locks). */
    public function backupTables(string $dialect = 'sqlite'): array
    {
        return array_values(array_filter($this->tableNames($dialect), fn($n) => !empty($this->tables[$n]['backup'])));
    }

    /* The tables whose changes raise the rankings' change number (PlayLog, Play, Member). */
    public function stampTables(): array
    {
        return array_keys(array_filter($this->tables, fn($t) => !empty($t['stamp'])));
    }

    /* True when a table or a column exists on $dialect ("only" lists the dialects it is limited to). */
    public static function onDialect(array $item, string $dialect): bool
    {
        return !isset($item['only']) || in_array($dialect, $item['only'], true);
    }

    /*
     * A table's columns on $dialect, in order: the file's, those of other dialects left out, and on the network
     * databases the explicit rowid first where SQLite's implicit one is part of the table ("rowid": the code orders by it).
     */
    public function columns(string $table, string $dialect, ?int $version = null): array
    {
        $def = $this->tables[$table] ?? null;
        if ($def === null) {
            throw new InvalidArgumentException("no table $table in the schema");
        }
        $out = [];
        if ($dialect !== 'sqlite' && !empty($def['rowid'])) {
            $out[] = ['name' => 'rowid', 'type' => 'rowid', 'null' => false];
        }
        foreach ($def['columns'] as $col) {
            if (self::onDialect($col, $dialect) && self::asOf($col, $version)) {
                $out[] = $col;
            }
        }
        return $out;
    }

    /* A table's key on $dialect: its primary key, else (the network databases) the rowid; [] on SQLite without one. */
    public function primary(string $table, string $dialect): array
    {
        $def = $this->tables[$table];
        if ($def['primary']) {
            return $def['primary'];
        }
        return $dialect !== 'sqlite' && !empty($def['rowid']) ? ['rowid'] : [];
    }

    /* A name as $dialect quotes it: as written on SQLite (today's statements), in backticks or double quotes elsewhere. */
    public static function q(string $dialect, string $name): string
    {
        if ($dialect === 'sqlite') {
            return $name;
        }
        return $dialect === 'pgsql' ? '"' . str_replace('"', '""', $name) . '"' : '`' . str_replace('`', '``', $name) . '`';
    }

    // ---------------------------------------------------------------------------------------------------- rendering

    /* The statements that make what PostgreSQL needs before the tables (citext, the rewriter's functions); none elsewhere. */
    public function functionsSql(string $dialect): array
    {
        return $this->doc['functions'][$dialect] ?? [];
    }

    /*
     * One column's definition after its name. SQLite: the file's own text (today's statement), or for a new column its
     * type with NOT NULL, DEFAULT and a lone key. MySQL and MariaDB, PostgreSQL: the abstract type's rendering.
     */
    public function columnType(string $table, array $col, string $dialect): string
    {
        $def = $this->tables[$table];
        [$kind, $arg] = array_pad(explode(':', $col['type'], 2), 2, null);
        $notNull = isset($col['null']) && $col['null'] === false;
        $default = $col['default'] ?? null;
        if ($dialect === 'sqlite') {
            if (isset($col['sqlite'])) {
                return $col['sqlite'];
            }
            // A new table's column: SQLite's type, its key when it is the table's only key column, NOT NULL, DEFAULT.
            if ($kind === 'auto') {
                return 'INTEGER PRIMARY KEY';
            }
            $type = ['int' => 'INTEGER', 'real' => 'REAL', 'nocase' => 'TEXT COLLATE NOCASE'][$kind] ?? 'TEXT';
            $lone = count($def['primary']) === 1 && $def['primary'][0] === $col['name'];
            return $type . ($lone ? ' PRIMARY KEY' : '') . ($notNull ? ' NOT NULL' : '')
                . ($default !== null ? ' DEFAULT ' . $default : '');
        }
        if ($dialect === 'pgsql') {
            // Identities: the row's own number, handed out by default and taken when given (a move gives every id).
            if ($kind === 'auto' || $kind === 'rowid') {
                return 'BIGINT GENERATED BY DEFAULT AS IDENTITY';
            }
            // Text in byte order, as SQLite's and MySQL's binary collations compare and sort it (the database's own
            // collation, en_US in the images, would put 'a' before 'B').
            $type = ['int' => 'BIGINT', 'real' => 'DOUBLE PRECISION', 'nocase' => 'citext COLLATE "C"'][$kind] ?? 'TEXT COLLATE "C"';
            return $type . ($notNull ? ' NOT NULL' : '') . ($default !== null ? ' DEFAULT ' . $default : '');
        }
        // MySQL and MariaDB.
        if ($kind === 'auto' || $kind === 'rowid') {
            return 'BIGINT NOT NULL AUTO_INCREMENT';
        }
        if ($kind === 'hash') {
            // The SHA-256 of another column, stored, for a unique key on text an index cannot hold whole.
            return 'BINARY(32) AS (UNHEX(SHA2(' . self::q($dialect, $arg) . ', 256))) STORED';
        }
        $type = [
            'int' => 'BIGINT', 'real' => 'DOUBLE', 'text' => 'MEDIUMTEXT', 'prefix' => 'MEDIUMTEXT',
            'key' => "VARCHAR($arg)", 'flag' => "VARCHAR($arg)",
            'nocase' => "VARCHAR($arg) COLLATE " . self::NOCASE[$dialect],
        ][$kind];
        // A literal default on TEXT is refused (1101): an expression's is taken (DEFAULT ('')).
        $text = $kind === 'text' || $kind === 'prefix';
        return $type . ($notNull ? ' NOT NULL' : '') . ($default !== null ? ' DEFAULT ' . ($text ? "($default)" : $default) : '');
    }

    /*
     * The statement that makes a table on $dialect: CREATE TABLE IF NOT EXISTS on SQLite as today's statements have it,
     * CREATE TABLE elsewhere (the migrations make a table only where it is missing).
     */
    public function tableSql(string $table, string $dialect, ?int $version = null): string
    {
        $def = $this->tables[$table];
        $parts = [];
        foreach ($this->columns($table, $dialect, $version) as $col) {
            $parts[] = self::q($dialect, $col['name']) . ' ' . $this->columnType($table, $col, $dialect);
        }
        if ($dialect === 'sqlite') {
            // Today's table constraints as written, else a new table's: a key of several columns, its unique keys.
            if (array_key_exists('sqlite_constraints', $def)) {
                array_push($parts, ...$def['sqlite_constraints']);
            } else {
                if (count($def['primary']) > 1) {
                    $parts[] = 'PRIMARY KEY (' . implode(', ', $def['primary']) . ')';
                }
                foreach ($def['unique'] ?? [] as $u) {
                    $parts[] = 'UNIQUE (' . implode(', ', $u['columns']) . ')';
                }
            }
            return "CREATE TABLE IF NOT EXISTS $table (" . implode(', ', $parts) . ')';
        }
        $q = fn($n) => self::q($dialect, $n);
        $key = $this->primary($table, $dialect);
        $parts[] = 'PRIMARY KEY (' . implode(', ', array_map($q, $key)) . ')';
        // The rowid of a table with a key of its own: unique, so that it orders and names rows as SQLite's does.
        if (!empty($def['rowid']) && $def['primary']) {
            $parts[] = $dialect === 'pgsql' ? 'CONSTRAINT ' . $q("{$table}_rowid") . ' UNIQUE (' . $q('rowid') . ')'
                : 'UNIQUE KEY ' . $q("{$table}_rowid") . ' (' . $q('rowid') . ')';
        }
        foreach ($def['unique'] ?? [] as $u) {
            // MySQL's and MariaDB's own columns for it where the schema names them (a hash of a long text).
            $cols = $dialect !== 'pgsql' && isset($u['mysql']) ? $u['mysql'] : $u['columns'];
            $parts[] = $dialect === 'pgsql' ? 'CONSTRAINT ' . $q($u['name']) . ' UNIQUE (' . implode(', ', array_map($q, $cols)) . ')'
                : 'UNIQUE KEY ' . $q($u['name']) . ' (' . implode(', ', array_map($q, $cols)) . ')';
        }
        $tail = $dialect === 'pgsql' ? '' : ' ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=' . self::BINARY[$dialect];
        return 'CREATE TABLE ' . $q($table) . ' (' . implode(', ', $parts) . ')' . $tail;
    }

    /*
     * The statement that makes one of a table's indexes. MySQL and MariaDB have no partial index: a full one on the same
     * columns serves the same statements, or one with other columns where the schema names them (mysql); an unlimited text
     * column is indexed by its first characters. PostgreSQL's are NULLS FIRST, so that SQLite's two orders (NULLs first going up, last going down) both read them.
     */
    public function indexSql(string $table, array $index, string $dialect): string
    {
        $unique = !empty($index['unique']) ? 'UNIQUE ' : '';
        if ($dialect === 'sqlite') {
            return "CREATE {$unique}INDEX IF NOT EXISTS {$index['name']} ON $table (" . implode(', ', $index['columns']) . ')'
                . (isset($index['where']) ? " WHERE {$index['where']}" : '');
        }
        $where = $dialect === 'pgsql' && isset($index['where']) ? ' WHERE ' . OdqSql::render($index['where'], 'pgsql') : '';
        return "CREATE {$unique}INDEX " . self::q($dialect, $index['name']) . ' ON ' . self::q($dialect, $table)
            . ' (' . $this->indexColumnsSql($table, $index, $dialect) . ')' . $where;
    }

    /* The columns an index has on a network database, by name. */
    public static function indexColumns(array $index, string $dialect): array
    {
        return $dialect !== 'pgsql' && isset($index['mysql']) ? $index['mysql'] : $index['columns'];
    }

    /* Those as its statement has them. */
    private function indexColumnsSql(string $table, array $index, string $dialect): string
    {
        $types = array_column($this->columns($table, $dialect), 'type', 'name');
        $cols = [];
        foreach (self::indexColumns($index, $dialect) as $c) {
            [$kind, $arg] = array_pad(explode(':', $types[$c], 2), 2, null);
            if ($dialect === 'pgsql') {
                $cols[] = self::q($dialect, $c) . ' NULLS FIRST';
            } else {
                $cols[] = self::q($dialect, $c) . ($kind === 'prefix' ? "($arg)" : '');
            }
        }
        return implode(', ', $cols);
    }

    /* MySQL's and MariaDB's statement that makes an index of a table again: the one there is used until the new one is whole. */
    public function remakeIndexSql(string $table, array $index, string $dialect): string
    {
        $name = self::q($dialect, $index['name']);
        return 'ALTER TABLE ' . self::q($dialect, $table) . " DROP INDEX $name, ADD INDEX $name (" . $this->indexColumnsSql($table, $index, $dialect) . ')';
    }

    /* The statement that adds a column to a table that lacks it, with its default for the rows there. */
    public function addColumnSql(string $table, array $col, string $dialect): string
    {
        return 'ALTER TABLE ' . self::q($dialect, $table) . ' ADD COLUMN ' . self::q($dialect, $col['name']) . ' '
            . $this->columnType($table, $col, $dialect);
    }

    /*
     * SQLite's triggers of a table whose changes raise the rankings' change number, as setup-db.php makes them; none on
     * the other databases (MySQL and MariaDB refuse a trigger to an account without SUPER while the binary log is on:
     * the data layer raises the number there).
     */
    public function triggerSql(string $table, string $dialect): array
    {
        // The file's own statements (setup-db.php's, word for word), so that the Python layer's snapshot runs the same.
        return $dialect === 'sqlite' ? ($this->tables[$table]['sqlite_triggers'] ?? []) : [];
    }

    /*
     * The rows a table starts with, as [statement, params] pairs that insert them only into an empty table (or, for a key,
     * only where it is missing): BoardStamp's one row on SQLite (setup-db.php's own statement) and its 16 slots elsewhere,
     * OdqLock's global row.
     */
    public function seedSql(string $table, string $dialect): array
    {
        $seed = $this->tables[$table]['seed'] ?? [];
        $rows = $dialect === 'sqlite' ? ($seed['sqlite'] ?? []) : ($seed['network'] ?? []);
        if (!$rows) {
            return [];
        }
        $q = fn($n) => self::q($dialect, $n);
        $out = [];
        foreach ($rows as $row) {
            $cols = array_keys($row);
            if ($dialect === 'sqlite') {
                // INSERT INTO BoardStamp (n) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM BoardStamp), as setup-db.php has it.
                $out[] = ["INSERT INTO $table (" . implode(', ', $cols) . ') SELECT ' . implode(', ', array_map('strval', $row))
                    . " WHERE NOT EXISTS (SELECT 1 FROM $table)", []];
                continue;
            }
            // One row a statement, only where its key is not there (the slot, the name): run again, it adds nothing.
            $key = $this->primary($table, $dialect);
            $params = [];
            foreach ($row as $c => $v) {
                $params[":$c"] = $v;
            }
            $where = implode(' AND ', array_map(fn($k) => $q($k) . " = :$k", $key));
            $values = implode(', ', array_map(fn($c) => ":$c", $cols));
            // MySQL wants a FROM for a SELECT with a WHERE before 8.0: DUAL works everywhere it is needed.
            $from = $dialect === 'pgsql' ? '' : ' FROM DUAL';
            $out[] = ['INSERT INTO ' . $q($table) . ' (' . implode(', ', array_map($q, $cols)) . ") SELECT $values$from WHERE NOT EXISTS (SELECT 1 FROM "
                . $q($table) . " WHERE $where)", $params];
        }
        return $out;
    }

    /*
     * Everything a new database at the schema's version (or as of $version) is made of on $dialect, in order: functions,
     * then each table with its indexes, triggers and first rows. What a test compares SQLite's with; the migrations make the
     * same pieces where they are missing.
     */
    public function createAll(string $dialect, ?int $version = null): array
    {
        $out = array_map(fn($s) => [$s, []], $this->functionsSql($dialect));
        foreach ($this->tableNames($dialect, $version) as $table) {
            $out[] = [$this->tableSql($table, $dialect, $version), []];
            foreach ($this->tables[$table]['indexes'] ?? [] as $index) {
                $out[] = [$this->indexSql($table, $index, $dialect), []];
            }
            foreach ($this->triggerSql($table, $dialect) as $sql) {
                $out[] = [$sql, []];
            }
            array_push($out, ...$this->seedSql($table, $dialect));
        }
        return $out;
    }
}

require_once __DIR__ . '/sql.php';

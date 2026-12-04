"""The database's schema, defined once in server/schema/schema.json and read here as the PHP layer reads it
(server/game/src/data/schema.php, OdqSchema): its tables with their columns in abstract types, keys and indexes, the rows a
new database starts with, PostgreSQL's functions, and its version. Rendered for SQLite as the server makes its tables
today (each old column's own SQLite definition, word for word), and for MySQL, MariaDB and PostgreSQL by the types' table
(schema.json's "types"). The Python layer renders it to make a backup's SQLite file from any database (move.py) and the tables of a
test's database; the migrations themselves are the PHP runner's (server/game/bin/setup-db.php).

The folder holding schema.json: $OPENDMTQ_APP/schema where OPENDMTQ_APP names the server's code (the images'
/opt/opendmtq), else server/schema beside this package's tools/ folder (the repository, the Windows zip's app/, a host
install, and CI's container with tools at /t and the server's files at /server); OPENDMTQ_SCHEMA names another
schema.json, as it does for the PHP layer.
"""

import json
import os

from . import sql

# The engine and the text's collation of every MySQL and MariaDB table: text compared byte for byte with no padding, as
# SQLite's (utf8mb4_bin would pad with spaces).
TABLE_OPTIONS = {"mysql": " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin",
                 "mariadb": " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_nopad_bin"}

# The case-free names' collations: accent-sensitive, case-free, no padding (MariaDB has no as_ci of that kind).
NOCASE_COLLATION = {"mysql": "utf8mb4_0900_as_ci", "mariadb": "utf8mb4_general_nopad_ci"}

# SQLite's triggers that raise the rankings' change number at every change of a table marked "stamp", as
# setup-db.php writes them (the network databases have no trigger: MySQL with its binary log on refuses one to an
# account without SUPER, so the data layer raises the number).
STAMP_TRIGGER = ("CREATE TRIGGER IF NOT EXISTS {table}_stamp_{lower} AFTER {change} ON {table} "
                 "BEGIN UPDATE BoardStamp SET n = n + 1; END")
STAMP_CHANGES = ("INSERT", "UPDATE", "DELETE")

# The tables of process state, which a dump leaves out and a move does not copy: the guards' rows, the
# leases and the jobs belong to the server that runs, not to its data.
PROCESS_TABLES = frozenset(("OdqLock", "Lease", "Job"))


def schema_folder():
    """The folder that holds schema.json (the module's docstring says where it is looked for)."""
    app = os.environ.get("OPENDMTQ_APP", "")
    if app and os.path.isfile(os.path.join(app, "schema", "schema.json")):
        return os.path.join(app, "schema")
    # This file is tools/opendmtq_tools/data/schema.py: three folders up is tools/, and server/ is beside it.
    tools = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(os.path.dirname(tools), "server", "schema")


def quote(name, dialect):
    """A name as a schema statement writes it: in backticks on MySQL and MariaDB, in double quotes on PostgreSQL (the
    code's case kept), as it is on SQLite."""
    if dialect == "pgsql":
        return '"' + name + '"'
    if dialect in ("mysql", "mariadb"):
        return "`" + name + "`"
    return name


class Column:
    """A column: its name, its abstract type (kind and size), its SQLite definition as today's statement writes it (None
    for a column 0.12.0 adds, rendered from the type), whether it may be NULL, its default (SQL text), the dialects it
    exists on, and the schema version that added it."""

    def __init__(self, d):
        self.name = d["name"]
        # "key:255" is kind key and size 255; "hash:url" the hash of column url.
        kind, _, size = d["type"].partition(":")
        self.kind = kind
        self.size = int(size) if size.isdigit() else size
        self.sqlite = d.get("sqlite")
        # NULL allowed unless the schema says null: false.
        self.nullable = d.get("null", True) is not False
        self.default = d.get("default")
        self.only = tuple(d["only"]) if d.get("only") else None
        self.since = d.get("since", 0)

    def on(self, dialect):
        """True when the column exists on dialect."""
        return self.only is None or dialect in self.only

    def is_int(self):
        """True for an integer column (a number the dump writes as an int)."""
        return self.kind in ("int", "auto")

    def is_real(self):
        """True for a real column."""
        return self.kind == "real"

    def is_text(self):
        """True for a text column of any kind."""
        return self.kind in ("text", "key", "prefix", "nocase", "flag")

    def is_derived(self):
        """True for a column the database computes (MySQL's url_hash): never written, dumped or copied."""
        return self.kind == "hash"

    def max_length(self):
        """The most characters the network databases take in it (a key's length), or None for no limit."""
        return self.size if self.kind in ("key", "nocase", "flag") and isinstance(self.size, int) else None

    def __repr__(self):
        return f"<Column {self.name} {self.kind}>"


class Index:
    """An index: its name, its columns, whether it is unique, its WHERE (a partial index, SQLite and PostgreSQL), and the
    columns MySQL and MariaDB index instead (a hash of a long text; one column more where a partial index serves the others)."""

    def __init__(self, d, unique=False):
        self.name = d["name"]
        self.columns = list(d["columns"])
        self.unique = bool(d.get("unique", unique))
        self.where = d.get("where")
        self.mysql = list(d["mysql"]) if d.get("mysql") else None


class Table:
    """A table of the schema (schema.json's form: name, columns, primary, indexes, unique, sqlite_constraints, rowid,
    seed, slots, only, since, backup, stamp)."""

    def __init__(self, d):
        self.name = d["name"]
        self.columns = [Column(c) for c in d["columns"]]
        self.primary = list(d.get("primary") or [])
        self.indexes = [Index(i) for i in d.get("indexes") or []]
        self.unique = [Index(u, unique=True) for u in d.get("unique") or []]
        # SQLite's table constraints as today's statement writes them, after its columns.
        self.sqlite_constraints = list(d.get("sqlite_constraints") or [])
        # SQLite's own row number counts for this table (the code orders by it, or the table has no key): the network
        # databases get a rowid column for it, and a move copies it.
        self.rowid = bool(d.get("rowid"))
        self.seed = d.get("seed") or {}
        self.slots = d.get("slots")
        self.only = tuple(d["only"]) if d.get("only") else None
        self.since = d.get("since", 0)
        # In a backup (and put back by a restore), or kept out of it (the secrets, sessions, throttles, jobs, leases).
        self.backup = d.get("backup", True) is not False
        # A change to it raises the rankings' change number.
        self.stamp = bool(d.get("stamp"))
        # SQLite's own triggers for it, as the server's start writes them (the change number's), when the file gives
        # them; else made by the rule below (STAMP_TRIGGER).
        self.sqlite_triggers = list(d["sqlite_triggers"]) if d.get("sqlite_triggers") is not None else None

    def on(self, dialect):
        """True when the table exists on dialect."""
        return self.only is None or dialect in self.only

    def columns_on(self, dialect):
        """Its columns on dialect, in the schema's order."""
        return [c for c in self.columns if c.on(dialect)]

    def column(self, name):
        """The column named name, or None."""
        return next((c for c in self.columns if c.name == name), None)

    def auto(self):
        """Its auto column (the id the database hands out), or None."""
        return next((c for c in self.columns if c.kind == "auto"), None)

    def has_rowid_column(self, dialect):
        """True when the table carries SQLite's row number as a column of its own on dialect (the network databases)."""
        return self.rowid and dialect != "sqlite" and self.auto() is None

    def data_columns(self, dialect):
        """The columns a copy and a dump carry, in their order: rowid first where the table keeps SQLite's row number,
        then every column of dialect that is no derived one."""
        names = ["rowid"] if self.rowid and self.auto() is None else []
        return names + [c.name for c in self.columns_on(dialect) if not c.is_derived()]

    def order(self, dialect):
        """The columns its rows are read in, for a copy and a dump: its primary key (its columns on dialect), else its
        auto id, else its row number."""
        key = [c for c in self.primary if self.column(c) is not None and self.column(c).on(dialect)]
        if key:
            return key
        if self.auto() is not None:
            return [self.auto().name]
        return ["rowid"]

    def __repr__(self):
        return f"<Table {self.name}>"


class Schema:
    """The schema: its version, its tables in their order, PostgreSQL's functions, the migrations' list."""

    def __init__(self, d):
        self.version = int(d["version"])
        self.tables = [Table(t) for t in d["tables"]]
        self.by_name = {t.name: t for t in self.tables}
        functions = d.get("functions") or {}
        # The statements each dialect runs before its tables (PostgreSQL's citext and the rewriter's functions).
        self.functions = {k: list(v) for k, v in functions.items() if isinstance(v, list)}
        self.migrations = list(d.get("migrations") or [])

    @classmethod
    def load(cls, path=None):
        """The schema in schema.json: path, else the file OPENDMTQ_SCHEMA names (the PHP layer reads the same
        variable), else the one in the folder schema_folder() finds."""
        path = path or os.environ.get("OPENDMTQ_SCHEMA") or os.path.join(schema_folder(), "schema.json")
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    def table(self, name):
        """The table named name, or None."""
        return self.by_name.get(name)

    def tables_on(self, dialect):
        """The tables that exist on dialect, in the schema's order."""
        return [t for t in self.tables if t.on(dialect)]

    def replace_shape(self, name):
        """For the rewriter's INSERT OR REPLACE on PostgreSQL (sql.py): the table's key and its columns on PostgreSQL,
        or None for a table the schema does not have."""
        table = self.table(name)
        if table is None:
            return None
        # A table keyed only by SQLite's row number has no key a conflict can name.
        key = table.order("pgsql") if table.primary or table.auto() else []
        return key, [c.name for c in table.columns_on("pgsql") if not c.is_derived()]

    # ---------------------------------------------------------------------------------------------------- rendering

    def column_sql(self, table, col, dialect):
        """One column's definition in a CREATE TABLE."""
        if dialect == "sqlite":
            if col.sqlite is not None:
                # Today's own words for it.
                return f"{col.name} {col.sqlite}"
            kind = {"int": "INTEGER", "auto": "INTEGER PRIMARY KEY", "real": "REAL", "nocase": "TEXT COLLATE NOCASE"}
            text = kind.get(col.kind, "TEXT")
            return col.name + " " + text + self.null_default(col, dialect, text)
        my = dialect in ("mysql", "mariadb")
        name = quote(col.name, dialect)
        if col.kind == "hash":
            # MySQL's stored SHA-256 of a long text, so that a unique key can hold it (an index takes 3,072 bytes).
            return f"{name} BINARY(32) AS (UNHEX(SHA2({quote(str(col.size), dialect)}, 256))) STORED"
        if col.kind == "auto":
            return name + (" BIGINT NOT NULL AUTO_INCREMENT" if my else " BIGINT GENERATED BY DEFAULT AS IDENTITY")
        if my:
            text = {"int": "BIGINT", "real": "DOUBLE", "text": "MEDIUMTEXT", "prefix": "MEDIUMTEXT",
                    "key": f"VARCHAR({col.size})", "flag": f"VARCHAR({col.size})",
                    "nocase": f"VARCHAR({col.size}) COLLATE {NOCASE_COLLATION.get(dialect, '')}"}[col.kind]
        else:
            # Text in byte order, as SQLite's and MySQL's binary collations compare and sort it (the database's own
            # collation, en_US in the official images, would put 'a' before 'B'), as the PHP layer makes it.
            text = {"int": "BIGINT", "real": "DOUBLE PRECISION", "text": 'TEXT COLLATE "C"', "prefix": 'TEXT COLLATE "C"',
                    "key": 'TEXT COLLATE "C"', "flag": 'TEXT COLLATE "C"', "nocase": 'citext COLLATE "C"'}[col.kind]
        return name + " " + text + self.null_default(col, dialect, text)

    @staticmethod
    def null_default(col, dialect, text):
        """A column's NOT NULL and DEFAULT. MySQL takes a default on a TEXT column only as an expression in parentheses
        (error 1101 for a literal)."""
        out = "" if col.nullable else " NOT NULL"
        if col.default is not None:
            parens = dialect == "mysql" and text.endswith("TEXT")
            out += f" DEFAULT ({col.default})" if parens else f" DEFAULT {col.default}"
        return out

    def create_table(self, table, dialect):
        """The CREATE TABLE of table on dialect."""
        cols = [self.column_sql(table, c, dialect) for c in table.columns_on(dialect)]
        if dialect == "sqlite":
            # Today's table constraints; a table 0.12.0 adds gets its key here when no column names it.
            parts = cols + table.sqlite_constraints
            inline = any(c.sqlite and "PRIMARY KEY" in c.sqlite.upper() for c in table.columns_on(dialect)) \
                or any(c.kind == "auto" for c in table.columns_on(dialect))
            key = [c for c in table.primary if table.column(c) and table.column(c).on(dialect)]
            if key and not inline and not any("PRIMARY KEY" in s.upper() for s in table.sqlite_constraints):
                parts.append("PRIMARY KEY (" + ", ".join(key) + ")")
            return f"CREATE TABLE IF NOT EXISTS {table.name} (" + ", ".join(parts) + ")"
        my = dialect in ("mysql", "mariadb")
        key = [c for c in table.primary if table.column(c) and table.column(c).on(dialect)]
        if table.has_rowid_column(dialect):
            # SQLite's row number as a column: the key of a table without one, else a unique key beside it.
            rowid = quote("rowid", dialect) + (" BIGINT NOT NULL AUTO_INCREMENT" if my else
                                               " BIGINT GENERATED BY DEFAULT AS IDENTITY")
            cols.insert(0, rowid)
            if key:
                cols.append("UNIQUE (" + quote("rowid", dialect) + ")")
            else:
                key = ["rowid"]
        if not key and table.auto() is not None:
            key = [table.auto().name]
        if key:
            cols.append("PRIMARY KEY (" + ", ".join(quote(c, dialect) for c in key) + ")")
        for u in table.unique:
            # MySQL's unique key on the hash of a long text (the generated column) instead of the text.
            columns = u.mysql if my and u.mysql else u.columns
            cols.append("CONSTRAINT " + quote(u.name, dialect) + " UNIQUE (" +
                        ", ".join(quote(c, dialect) for c in columns) + ")")
        return f"CREATE TABLE {quote(table.name, dialect)} (" + ", ".join(cols) + ")" + TABLE_OPTIONS.get(dialect, "")

    def create_index(self, table, index, dialect):
        """The CREATE INDEX of index on dialect. MySQL and MariaDB have no partial index: a full one serves the same
        statements, or one with other columns where the schema names them; a text with no limit is indexed by its first characters there. PostgreSQL's index columns are NULLS
        FIRST, so that SQLite's two orders (NULLs first going up, last going down) both read them."""
        unique = "UNIQUE " if index.unique else ""
        if dialect == "sqlite":
            where = f" WHERE {index.where}" if index.where else ""
            return f"CREATE {unique}INDEX IF NOT EXISTS {index.name} ON {table.name} ({', '.join(index.columns)}){where}"
        parts = []
        for c in index.mysql if index.mysql and dialect != "pgsql" else index.columns:
            col = table.column(c)
            if dialect == "pgsql":
                parts.append(quote(c, dialect) + " NULLS FIRST")
            elif col is not None and col.kind == "prefix":
                parts.append(f"{quote(c, dialect)}({col.size})")
            else:
                parts.append(quote(c, dialect))
        where = ""
        if index.where and dialect == "pgsql":
            # The partial index's condition with its names as PostgreSQL's statements write them (rule 10).
            where = " WHERE " + "".join(text for _, text in sql.names(sql.tokens(index.where), False))
        return f"CREATE {unique}INDEX {quote(index.name, dialect)} ON {quote(table.name, dialect)} ({', '.join(parts)}){where}"

    def seed_rows(self, table, dialect):
        """The rows a new table starts with on dialect (BoardStamp's one row on SQLite and its slots elsewhere, OdqLock's
        global row)."""
        return list(self.seed_of(table, dialect))

    @staticmethod
    def seed_of(table, dialect):
        """The seed's rows for dialect: its own list, else the network databases' one, else none."""
        if dialect == "sqlite":
            return table.seed.get("sqlite", [])
        return table.seed.get(dialect, table.seed.get("network", []))

    def insert_sql(self, table, row, dialect):
        """An INSERT of one seed row (its values are numbers and texts of the schema itself)."""
        cols = list(row)
        values = []
        for c in cols:
            v = row[c]
            values.append(str(int(v)) if isinstance(v, (int, bool)) else "'" + str(v).replace("'", "''") + "'")
        return (f"INSERT INTO {quote(table.name, dialect)} (" + ", ".join(quote(c, dialect) for c in cols) +
                ") VALUES (" + ", ".join(values) + ")")

    def create(self, dialect, tables=None, tables_too=True, indexes=True, seeds=True, triggers=True):
        """Every statement a new database of dialect needs at this schema's version: PostgreSQL's functions, then each
        table with its indexes and first rows, then SQLite's triggers. tables: only these (names), else every table. The
        parts can be asked for apart (a snapshot makes its indexes and triggers after its rows: faster, and a trigger
        would count every copied row)."""
        # PostgreSQL's functions and citext first: the tables' columns and the rewriter's statements name them.
        out = list(self.functions.get(dialect, [])) if tables_too else []
        chosen = [t for t in self.tables_on(dialect) if tables is None or t.name in tables]
        for table in chosen:
            if tables_too:
                out.append(self.create_table(table, dialect))
            # Its indexes right after it, as setup-db.php makes them.
            if indexes:
                for index in table.indexes:
                    out.append(self.create_index(table, index, dialect))
            # The rows a new table starts with (BoardStamp's, OdqLock's global row).
            if seeds:
                for row in self.seed_rows(table, dialect):
                    out.append(self.insert_sql(table, row, dialect))
        # SQLite's triggers last, once every table they write (BoardStamp) is there.
        if dialect == "sqlite" and triggers:
            for table in chosen:
                if table.sqlite_triggers is not None:
                    # The file's own words for them, as setup-db.php writes them.
                    out += table.sqlite_triggers
                elif table.stamp:
                    for change in STAMP_CHANGES:
                        out.append(STAMP_TRIGGER.format(table=table.name, lower=change.lower(), change=change))
        return out

    def drop(self, dialect):
        """Statements that drop every table of the schema on dialect (a test's database made again from nothing)."""
        cascade = " CASCADE" if dialect == "pgsql" else ""
        return [f"DROP TABLE IF EXISTS {quote(t.name, dialect)}{cascade}" for t in reversed(self.tables_on(dialect))]

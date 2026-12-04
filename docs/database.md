# The database

For the server's owner: where the server keeps its data, and how to keep it in MySQL, MariaDB or PostgreSQL instead and
move it there and back. Every install keeps it in one SQLite file, `data/state/dmtq.db3`, with nothing to set up, and an
owner who never sets `DATABASE_URL` meets nothing of this page. A database server is for an owner who runs one already,
or who runs the [Helm chart](kubernetes.md#with-a-database-server) with the game, the site and the admin pages on
several pods.

| Database | Versions | The server's account there |
| :--- | :--- | :--- |
| SQLite, the default | the one the install brings | none: a file in `data/state` |
| MySQL | 8.4 and later | `SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES` on its database |
| MariaDB | 10.11 and later | the same |
| PostgreSQL | 14 and later | the owner of its database, no superuser |

The tests run on MariaDB 10.11 and 12.3, MySQL 8.4 and 9.7 and PostgreSQL 14 and 19, where the game, the players'
site, the admin pages, moves, backups and restores answer as on SQLite ([testing](testing.md)).

## The server's account

On MySQL or MariaDB, as its administrator:

```sql
CREATE DATABASE opendmtq CHARACTER SET utf8mb4;
CREATE USER 'opendmtq'@'%' IDENTIFIED BY '<password>';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, CREATE TEMPORARY TABLES ON opendmtq.* TO 'opendmtq'@'%';
```

On PostgreSQL:

```sql
CREATE ROLE opendmtq LOGIN PASSWORD '<password>';
CREATE DATABASE opendmtq OWNER opendmtq;
```

The server makes its tables at its first start there, and on PostgreSQL the `citext` extension and a few functions,
which a database's owner may make. PostgreSQL 15 and later let only the database's owner make tables in its `public`
schema: the account above owns it.

## DATABASE_URL

`.env` (a host install, the Windows zip, Docker Compose) or the environment names the database:

```sh
DATABASE_URL=mysql://opendmtq@192.168.1.20:3306/opendmtq
DATABASE_PASSWORD_FILE=/srv/opendmtq/db-password
```

| `DATABASE_URL` | Where the data is |
| :--- | :--- |
| unset or empty | `data/state/dmtq.db3`, as before 0.12.0 |
| `sqlite:<path>` | another SQLite file, by an absolute path or one in the install's folder (`sqlite:data/state/dmtq.db3`); on Docker Compose the containers see `data/state/dmtq.db3` alone |
| `mysql://<user>@<host>[:3306]/<database>` | MySQL (a MariaDB server answering there is taken as MariaDB) |
| `mariadb://<user>@<host>[:3306]/<database>` | MariaDB |
| `postgres://<user>@<host>[:5432]/<database>` | PostgreSQL; `postgresql://` too |

The password comes from the first line of the file `DATABASE_PASSWORD_FILE` names (a Docker or Kubernetes secret; a
relative path from the install's folder), else from `DATABASE_PASSWORD`, else from the address itself, percent-encoded
(`mysql://opendmtq:pa%40ss@192.168.1.20/opendmtq`). The address the pages, the logs and `./opendmtq db` show never holds
it. Options go after `?`, joined by `&`:

| Option | Takes | Unset |
| :--- | :--- | :--- |
| `tls` | `prefer`, `off`, `on` or `verify` (below) | `prefer`, `on` with a client certificate |
| `ca` | the authority that signs the server's certificate: a PEM file, one certificate or a bundle | the system's authorities |
| `cert`, `key` | a client certificate and its key, both or neither | none |
| `connect_timeout` | seconds to connect | 5 |
| `lock_timeout` | seconds a write waits for another write | 5 |
| `statement_timeout` | seconds one statement of a request may take; 0 for none (the tools have none) | 30 |
| `schema` | PostgreSQL's schema for the tables | the database's own, `public` |
| `persistent` | `yes`: each of Apache's processes keeps its connection open, `no`: one a request (`DATABASE_PERSISTENT` counts over it) | `no` |

## Encryption, authorities and client certificates

| `tls` | The connection |
| :--- | :--- |
| `prefer` | Encrypted when the server offers it, its certificate not checked; plain when it offers none |
| `off` | Plain |
| `on` | Encrypted, or no connection; the certificate not checked |
| `verify` | Encrypted, the server's certificate checked against `ca` (or the system's authorities) and its name against the address |

A server that asks for a client certificate (MySQL's and MariaDB's `REQUIRE X509`, PostgreSQL's `cert` authentication)
takes `cert` and `key`; with them `prefer` is `on`, and `off` is refused. An encrypted key's password comes from the
first line of `DATABASE_KEY_PASSWORD_FILE`, else `DATABASE_KEY_PASSWORD`, never from the address:

```sh
DATABASE_URL=postgres://opendmtq@db.example.com/opendmtq?tls=verify&ca=/srv/opendmtq/db-ca.pem&cert=/srv/opendmtq/db-client.pem&key=/srv/opendmtq/db-client.key
```

On Docker Compose the server's containers see `data/secrets` at its own path on this PC and no other folder: the
authority, the certificate and the key go there, and the address names them by that path (the commands refuse one
elsewhere, or by a relative path, before they ask anything of the database). The Helm chart takes each from
a Secret ([its values](kubernetes.md#with-a-database-server)).

## The first setup

- **Windows and a host install:** the setup's address step says where the server keeps its data, with **Use another
  database** under it: the database's kind, address, port, name, user and password (or its whole address), its
  encryption and certificates, a test, and **Use this database**. A new server has nothing to copy: the database is
  prepared, and the server starts on it. A database that holds another OpenDMTQ server's data is used as it is
  (**Use the data there**) or replaced with this server's after a backup of it (**Replace it with this server's**). On
  the command line, `./opendmtq setup --database <url> [--password-file <file>] [--use-data | --replace]`
  (`OpenDMTQ.exe setup --database <url>` on Windows).
- **Docker Compose:** after the setup, `./opendmtq db move <url>` (a database of yours) or `./opendmtq db use mariadb` (one on
  this PC, [below](#a-database-on-this-pc-with-docker-compose)).
- **Kubernetes:** the chart's `database` values ([Kubernetes](kubernetes.md#with-a-database-server)).

## Moving the data

On the server PC, in the install's folder (`OpenDMTQ.exe db ...` on Windows); on Windows and a host install the
Database tile's **Change the database**, on the admin pages' Server page, does the same step by step
([the server's settings](admin.md#the-servers-settings)):

```sh
./opendmtq db test mysql://opendmtq@192.168.1.20/opendmtq --password-file ~/db-password
./opendmtq db move mysql://opendmtq@192.168.1.20/opendmtq --password-file ~/db-password
```

1. It tests the new database: it answers, its version is one the server works with, the account may make tables
   there, and it is empty or holds this server's tables and nothing else. Another OpenDMTQ server's data there is
   replaced only with `--replace`, after a backup of it beside this server's backups
   (`opendmtq-server-backup-<time>-before-replace.tar.gz`, which the Backups page lists as another server's data and
   restores, and which never counts as this server's newest backup); a server with no players, plays, accounts or
   webhooks of its own yet uses that data as it is with `--use-data` instead. An earlier copy of this server's own data
   there is replaced without asking. A database another OpenDMTQ server is running on is refused, and a server whose
   start finds another server at another address running on its database does not start on it until that one has
   stopped ("another OpenDMTQ server, at `<address>`, is using this database now").
2. It checks this server's data: values longer than the new database takes in a key stop the move before anything is
   written, each named with its table and row; texts that are not UTF-8 are stored as UTF-8, and the move says how
   many.
3. It stops the server (the admin pages turn the maintenance notice on instead where players could start a song, and
   the game starts no song meanwhile; from their last copy to the restart the old database takes no write, and the
   server's start on the new one ends the notice).
4. It prepares the new database, copies every table into it and compares the two databases' dumps, byte for byte.
5. It writes the new database into `.env` and starts the server on it: "The server now keeps its data in
   mysql://opendmtq@192.168.1.20:3306/opendmtq. The data in `<the old one>` stays as it was."

A move that stops at any step changes nothing: the server keeps its data where it was. The old database keeps its data
after the move too. The password, from `--password-file` or asked once when there is none, is kept in
`data/secrets/database-password`, readable by its owner alone, which `.env` names from the install's folder as
`DATABASE_PASSWORD_FILE=data/secrets/database-password`: data/ and `.env` taken to another folder or PC keep it.

- **Back to SQLite:** `./opendmtq db move sqlite:` (`./opendmtq db use sqlite` from Docker Compose's own database). A
  `dmtq.db3` already in `data/state`, the data from before an earlier move, is kept as `dmtq.db3.before-move-<time>`.
- **The same database another way** (a new password, its encryption, authority or client certificate, its time limits):
  `./opendmtq db set <url>`. It tests the database with the new settings, writes them into `.env` and starts the server
  again; an address of another database is refused (that is a move). The address may be another name for the same
  database. Where its server has a new address and the one in `.env` does not answer, `--new-address` takes it; the
  command says first what the database there holds.
- **Kubernetes:** a move is a backup, `helm upgrade` with the new `database` values, and that backup restored
  ([Kubernetes](kubernetes.md#moving-to-a-database-server-and-back)).

`./opendmtq db`, and the Database tile with its **Details**, say which database the server uses, its version,
encryption, certificates with their end, time limits, state, size with its plays and players, and where it is set;
`./opendmtq status` says where the data is. `./opendmtq db dump <file>` writes every table in its key's order, one JSON
line a row: two databases hold the same data when their dumps are the same bytes.

## A database on this PC with Docker Compose

```sh
./opendmtq db use mariadb      # or postgres
./opendmtq db use sqlite       # back to the file
```

`db use mariadb` adds the `mariadb` profile to `COMPOSE_PROFILES` in `.env`, makes a random password in
`data/secrets/db-password`, starts MariaDB 12.3.3 with its data in `data/mariadb` (`postgres`: PostgreSQL 19.0 in
`data/postgres`), waits until it answers, and moves the data there as `db move` does
(`mariadb://opendmtq@mariadb:3306/opendmtq`). It runs as your user, read-only and with no capability, and has no port on
this PC: the server's containers reach it on the stack's own network. `db use sqlite` moves the data back and stops it;
its files stay in `data/`.

## Backups and restores

A backup is the same archive from every database: its `dmtq.db3` is a SQLite file of every table a backup holds, made in
one consistent read while the server goes on. A restore takes a backup of any release, brings it to this release's
tables, and loads it into whichever database the server uses now, keeping what a restore keeps on SQLite: today's API
tokens, accounts, webhooks, sign-in services, the game's sign-ins, broadcast switches and settings
([backups](install.md#backups-and-a-new-computer)). A database with nothing of its own yet (no account, player or
play) keeps the backup's accounts, services and game sign-ins. Where nobody ever was (a new PC, the new database of a move by
backup and restore) it keeps the backup's API tokens, webhooks and broadcast settings too, with any API token or sign-in service
made on it since. An API token that was revoked on the server stays revoked whatever is restored. `./opendmtq backup` and `./opendmtq restore` do it on the server PC, on any database, with Docker
Compose in the tools container. A damaged SQLite file has [its own way back](troubleshooting.md#restoring).

## The tables and their version

Every start brings the database to the release's tables (`setup-db.php`, in whichever part starts first, under a lock
the whole database shares: two parts starting together prepare it once). `./opendmtq db migrate` does it at any time;
the Helm chart runs it as a Job before each install and upgrade. A database a newer release prepared is left as it is,
and the server does not start on it: "This database was prepared by a newer OpenDMTQ (version `<n>`). Start OpenDMTQ
`<release>` or newer." The SQLite file is kept as a backup before a newer release changes it, and a database server's is not:
[going back](install.md#going-back-to-the-release-before) says what each takes.

## What stays SQLite's

- The one handle the server keeps open on its file between requests, and the journal mode picked for its disk.
- The repairs of what older releases left in a database (a player's rows on one chart merged, forged scores capped,
  names that were not UTF-8): they run on SQLite's file at its start. A database server only ever takes data from a
  SQLite file at this release's tables (a move, a restore), which has them already.
- The clean-ups at every start (a year of plays and purchases kept, the sign-ins, links and tries that ran out). The
  worker runs them once a day on every database (`setup-db.php --maintenance`), which is all a database server gets,
  whatever the number of pods. With them go the plays a pod of 0.13.0 saved while an update replaced the pods one by one:
  it knew nothing of how often a chart was played, and they are counted from the play log.
- A backup's database, always a SQLite file.
- The Helm chart's Litestream, which copies the file to S3-compatible storage.

On SQLite a change to `Play`, `PlayLog` or `Member` raises the rankings' change number by the database's own triggers,
whoever makes it. On MySQL, MariaDB and PostgreSQL the server raises it with its own writes, so a change made by hand
there shows on the rankings after the next save.

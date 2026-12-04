<?php
/*
 * Prepares the database before the server starts, on SQLite as before and on MySQL, MariaDB and PostgreSQL: the schema's
 * migrations under the lock the whole database shares (OdqMigrate::run()), which on SQLite first run step
 * 0, what this program did before 0.12.0 (src/data/sqlite_upgrade.php: the folder, a new file, the journal mode, the
 * tables and indexes of every older version, the repairs); then, at a start on SQLite, the year's clean-up and the rest of
 * the maintenance, as before; then the address this start serves. Safe to run at every start, by whichever part starts
 * first: a second start at the same moment waits for the first and finds nothing to do.
 *
 * Usage: php bin/setup-db.php [database file] [--migrate-only] [--snapshot FILE] [--check] [--wait SECONDS] [--maintenance]
 *   database file    a SQLite file of its own instead of the server's database (DATABASE_URL, else OPENDMTQ_DB, else
 *                    /data/dmtq.db3)
 *   --migrate-only   the migrations alone: no clean-up, no address noted (the admin service's start, the Helm chart's Job)
 *   --snapshot FILE  a SQLite file apart from the server (a backup's, before its restore): step 0 and the versions on it,
 *                    its own folder's files taken in, nothing else
 *   --check          whether the database is at the code's version (exit 0), behind it or empty (3) or ahead of it (4)
 *   --wait SECONDS   how long to wait for another start's migration lock (600 by default)
 *   --maintenance    the clean-ups alone (the worker's daily run), each one said with what it deleted
 * Exit status: 0 done, 1 the database cannot be prepared (its words on stderr), 2 a wrong command line, 4 a database a newer
 * release prepared (left as it is), 5 a database another OpenDMTQ server is using now (a start's: left as it is).
 */

require_once __DIR__ . '/../src/config.php';
require_once __DIR__ . '/../src/data/migrate.php';
require_once __DIR__ . '/../src/data/maintenance.php';

// The command line: a file and the options, in any order (a file alone is what every caller before 0.12.0 gives).
$file = null;
$options = ['migrate-only' => false, 'snapshot' => null, 'check' => false, 'wait' => '600', 'maintenance' => false];
for ($i = 1; $i < count($argv); $i++) {
    $arg = $argv[$i];
    if ($arg === '--migrate-only' || $arg === '--check' || $arg === '--maintenance') {
        $options[substr($arg, 2)] = true;
    } elseif ($arg === '--snapshot' || $arg === '--wait') {
        // The value after it; none is a wrong command line.
        if (!isset($argv[$i + 1])) {
            fwrite(STDERR, "opendmtq: setup-db.php's $arg needs a value\n");
            exit(2);
        }
        $options[substr($arg, 2)] = $argv[++$i];
    } elseif (str_starts_with($arg, '--')) {
        fwrite(STDERR, "opendmtq: setup-db.php has no option $arg\n");
        exit(2);
    } else {
        $file = $arg;
    }
}
if (!preg_match('/^[0-9]+$/', (string)$options['wait'])) {
    fwrite(STDERR, "opendmtq: setup-db.php's --wait takes a number of seconds\n");
    exit(2);
}

// The database: a snapshot's file, the file named, else the server's own settings (DATABASE_URL and the rest).
$path = $options['snapshot'] ?? $file;
try {
    $settings = $path !== null ? OdqDbSettings::parse(['DATABASE_URL' => 'sqlite:' . $path]) : OdqDbSettings::current();
} catch (OdqDbSettingsError $e) {
    // DATABASE_URL (or its password's file) names nothing a server can open: the start says what.
    fwrite(STDERR, 'opendmtq: ' . $e->getMessage() . "\n");
    exit(1);
}
$sqlite = $settings->driver === 'sqlite';
// The folder of the files the migrations take in and the address is noted in: the SQLite file's, as before 0.12.0 (the
// state folder), else the state folder.
$state = $sqlite ? dirname($settings->path) : odq_state_dir();
// A SQLite database's folder must be there and writable (the database, its journal, the migration's lock and the
// write-ahead probe go there): otherwise the one line that said so before 0.12.0, rather than SQLite's own error.
if ($sqlite && !$options['check'] && (!is_dir($state) || !is_writable($state))) {
    fwrite(STDERR, "opendmtq: cannot write the database's folder $state; mount a writable folder there"
        . " (data/state with Docker Compose)\n");
    exit(1);
}
// A tool's connection: no time limit on one statement (a migration of a large database takes its time).
$db = OdqDb::open($settings->forTool(), 'opendmtq-migrate');

try {
    if ($options['check']) {
        // A SQLite file that is not there, or empty, is a database from nothing: behind, and not made by the look.
        if ($sqlite && (!is_file($settings->path) || filesize($settings->path) === 0)) {
            exit(OdqMigrate::BEHIND);
        }
        // 0: at the code's version; 3: behind it (or empty); 4: ahead of it.
        exit(OdqMigrate::status($db));
    }
    if ($options['maintenance']) {
        // The worker's daily run: what each clean-up deleted, and for how many records it found plays that were not counted.
        foreach (OdqMaintenance::run($db) as $what => $n) {
            if ($n > 0) {
                echo $what === OdqMaintenance::COUNTED ? "opendmtq: plays an older copy of the server saved are counted now (records: $n)\n" : "opendmtq: deleted $n $what\n";
            }
        }
        $db->close();
        exit(0);
    }
    // A start on a database another OpenDMTQ server is using now (another address's, its worker's lease renewed): not
    // migrated, nothing of it written, and this server does not start on it (odq_used_by_another). A start's alone:
    // the migrations' own runs, a snapshot's and the worker's are this server's own work.
    if (!$options['migrate-only'] && $options['snapshot'] === null) {
        $other = odq_used_by_another($db);
        if ($other !== null) {
            fwrite(STDERR, "opendmtq: another OpenDMTQ server, at $other, is using this database now: this server starts on"
                . " it once that one has stopped\n");
            $db->close();
            exit(5);
        }
    }
    // Step 0 on SQLite (its own lines, as before), then the versions, each said once.
    OdqMigrate::run($db, ['wait' => (int)$options['wait'], 'by' => 'setup-db.php', 'state' => $state,
        'log' => function (string $line) {
            echo "$line\n";
        }]);
    // A start on SQLite cleans up as it did (a year of plays and purchases, and what ran out); on a network database the
    // worker does it, once a day, whatever the number of the server's copies.
    if ($sqlite && !$options['migrate-only'] && $options['snapshot'] === null) {
        OdqMaintenance::run($db);
    }
} catch (OdqMigrateNewer $e) {
    // A newer release's database: this one does not start on it, and says so.
    fwrite(STDERR, 'opendmtq: ' . $e->getMessage() . "\n");
    exit(4);
} catch (OdqMigrateBusy $e) {
    // Another start held the lock past the wait.
    fwrite(STDERR, 'opendmtq: ' . $e->getMessage() . "\n");
    exit(1);
} catch (OdqDbError $e) {
    // The database's own words: what the start cannot get past.
    fwrite(STDERR, 'opendmtq: cannot prepare the database: ' . ($sqlite ? odq_sqlite_says($e->getMessage(), $settings->path) : $e->getMessage()) . "\n");
    exit(1);
}
$db->close();

// The address this start serves, and a move from the one the last start served (the site's download page then tells
// players to install the app built for the new one): a start's, not a snapshot's or the migrations' alone.
if ($options['snapshot'] === null && !$options['migrate-only']) {
    $moved = odq_note_address($state);
    if ($moved !== null) {
        echo "opendmtq: the server moved from {$moved['from']} to {$moved['to']}; phones need the app built for the new address\n";
    }
}

<?php
/*
 * SQLite's step 0: what setup-db.php did at every start before 0.12.0, moved here whole, so that every
 * old database it upgraded is upgraded the same way, under the migration lock, before the schema's versions
 * (OdqMigrate::run() calls it on SQLite). It creates the database on a first start, picks the journal mode the disk
 * allows, adds what later versions needed (tables, indexes), and repairs what older versions or forged results left
 * behind; every step does nothing when there is nothing to do. Its lines and its exits are the ones setup-db.php had. The
 * year's clean-up of plays and purchases, which ran in the middle of it, is the maintenance's now (OdqMaintenance::run(),
 * which setup-db.php runs right after the versions at every start on SQLite), and the address a start serves is noted by
 * setup-db.php itself.
 */

require_once __DIR__ . '/../config.php';

/*
 * The game's two tables, as earlier DMTQ servers made them (the column names and types are what the game's
 * data has always been read with): Member holds one row per account and phone, Play each player's best on
 * each chart. A new database gets them here; an existing one keeps its own.
 */
const GAME_TABLES = [
    'CREATE TABLE IF NOT EXISTS Member (id INTEGER, nickname NVARCHAR(255), guid VARCHAR(255), puid VARCHAR(255),
     udid TEXT, code TEXT, slot_item1 INTEGER, slot_item2 INTEGER, slot_item3 INTEGER, slot_item4 INTEGER)',
    'CREATE TABLE IF NOT EXISTS Play (pattern_id INTEGER, user_id INTEGER, score INTEGER, grade CHAR(1),
     isAllCombo CHAR(1), isPerfectPlay CHAR(1), judgement INTEGER)',
];

/* SQLite's words for what it could not do on the file $path; that the disk is full, where that is the reason. It says so itself, or (a
   file beside the database that could not grow, or not be made) only that something went wrong, or nothing: then the disk is asked. */
function odq_sqlite_says(string $words, string $path): string
{
    $free = preg_match('~disk I/O error|unable to open database file|not an error~', $words) ? @disk_free_space(dirname($path)) : false;
    // Less than SQLite's log and its index grow by.
    return str_contains($words, 'disk is full') || ($free !== false && $free < 1048576) ? 'the disk is full' : $words;
}

/* Step 0 on the SQLite file $path: today's setup-db.php from its folder check to its repair of the players' names. */
function odq_sqlite_upgrade(string $path): void
{
    // The database's folder must be there and writable (the database, its journal and the probe below go there):
    // otherwise one line that says so, rather than SQLite's own error, and the server does not start.
    $dir = dirname($path);
    if (!is_dir($dir) || !is_writable($dir)) {
        fwrite(STDERR, "opendmtq: cannot write the database's folder $dir; mount a writable folder there"
            . " (data/state with Docker Compose)\n");
        exit(1);
    }

    // A file that is missing or empty (an interrupted first start) is a new database.
    $fresh = !is_file($path) || filesize($path) === 0;
    if ($fresh) {
        // Built in a scratch file that replaces the target only when complete.
        @unlink("$path.new");
        $new = new SQLite3("$path.new");
        foreach (GAME_TABLES as $sql) {
            $new->exec($sql);
        }
        $new->close();
        rename("$path.new", $path);
        echo "opendmtq: created an empty database at " . basename(dirname($path)) . '/' . basename($path) . "\n";
    }

    /*
     * Write-ahead mode: readers no longer wait for a commit nor a commit for readers, and a save takes one wait for
     * the disk instead of several. Its shared memory file does not work on every disk (a folder of a Windows drive,
     * some network disks), and there a database in this mode fails on its first use: it is tried on a scratch
     * database in the same folder first. Anywhere it fails the database stays in (or returns to) the older mode,
     * which works everywhere. A restored database may come in either mode. With Litestream (Kubernetes) the
     * database is already in this mode, which it needs.
     */
    $probe = dirname($path) . '/.wal-probe.db3';
    // The scratch database and every file SQLite may leave next to it.
    $clean = function () use ($probe) {
        foreach (['', '-wal', '-shm', '-journal'] as $end) {
            @unlink($probe . $end);
        }
    };
    $clean();
    $works = false;
    try {
        $a = @new SQLite3($probe);
        $a->enableExceptions(true);
        $works = $a->querySingle('PRAGMA journal_mode = WAL') === 'wal';
        if ($works) {
            $a->exec('CREATE TABLE t (x)');
            $a->exec('INSERT INTO t VALUES (1)');
            // A second handle must see it: that goes through the shared memory file.
            $b = new SQLite3($probe, SQLITE3_OPEN_READONLY);
            $b->enableExceptions(true);
            $works = (int)$b->querySingle('SELECT x FROM t') === 1;
            $b->close();
        }
        $a->close();
    } catch (Throwable $e) {
        $works = false;
    }
    $clean();

    $db = new SQLite3($path);
    $db->busyTimeout(5000);
    $mode = @$db->querySingle('PRAGMA journal_mode = ' . ($works ? 'WAL' : 'DELETE'));
    if (!$works) {
        echo "opendmtq: this disk cannot use SQLite write-ahead mode; database mode: $mode\n";
    }

    // An older database has the game's tables already; these statements only add them where they are missing.
    foreach (GAME_TABLES as $sql) {
        $db->exec($sql);
    }

    // Every saved play, for the monthly rankings, the achievements' dates and the web pages: the game's own table
    // keeps only each player's best. A year of it is kept (below).
    $db->exec('CREATE TABLE IF NOT EXISTS PlayLog (id INTEGER PRIMARY KEY, user_id INTEGER, pattern_id INTEGER,
               score INTEGER, grade TEXT, judgement INTEGER, is_record INTEGER, played_at INTEGER,
               keys INTEGER NOT NULL DEFAULT 0)');
    $db->exec('CREATE INDEX IF NOT EXISTS PlayLog_time ON PlayLog (played_at)');
    /*
     * Whether a play was made with the keyboard: 1 when the save said so (the PC client's X-OpenDMTQ-Keys header,
     * src/game.php), on the play's own row and on the best row that play set. A table from before it gets the column here,
     * with 0 in every row it has, so that every older play and best reads as one made by touch; the game's own Play table
     * gets it this way on a new database too, which keeps that table as earlier servers made it otherwise. Before the merge
     * below, which reads it. The same as keys_columns() in the admin pages (backups.py), which a restored database goes
     * through.
     */
    foreach (['Play', 'PlayLog'] as $table) {
        // The table's columns now: added only where it is missing, as SQLite has no "add a column unless it is there".
        $has_keys = function () use ($db, $table): bool {
            $columns = @$db->query("PRAGMA table_info($table)");
            while ($columns && ($column = $columns->fetchArray(SQLITE3_ASSOC))) {
                if ($column['name'] === 'keys') {
                    return true;
                }
            }
            return false;
        };
        $why = '';
        // Silenced: another start at the same moment may have added it first, which the look below finds.
        if (!$has_keys() && !@$db->exec("ALTER TABLE $table ADD COLUMN keys INTEGER NOT NULL DEFAULT 0")) {
            // Now: the look below, which works, leaves nothing to say.
            $why = $db->lastErrorMsg();
        }
        // Without the column every save would be refused (it writes the mark): the server does not start, and says why.
        if (!$has_keys()) {
            fwrite(STDERR, "opendmtq: cannot add the column keys to the table $table: " . odq_sqlite_says($why ?: $db->lastErrorMsg(), $path) . "\n");
            exit(1);
        }
    }
    // When each player earned each achievement (MY PAGE): the save that earns one stores it, once. Apart from
    // PlayLog, which keeps a year: an achievement once earned stays, with its date. Only the admin pages reset or
    // delete the rows of a player. The same statement as ACHIEVEMENT_TABLE in the admin pages.
    $db->exec('CREATE TABLE IF NOT EXISTS AchievementDate (user_id INTEGER NOT NULL, achievement_id INTEGER NOT NULL,
               earned_at INTEGER NOT NULL, PRIMARY KEY (user_id, achievement_id))');
    $db->exec('CREATE INDEX IF NOT EXISTS Play_pattern ON Play (pattern_id, score)');

    // Each player has one row per chart. Two saves at the same moment once made two, which the rankings summed:
    // such rows become one, the best of each (the same as PLAY_MERGE in the admin pages, for a database restored
    // while the server runs), and the unique index below keeps it so. The keyboard's mark is the top score's, as the
    // play that set that score marked it.
    $db->exec('BEGIN IMMEDIATE');
    $db->exec('CREATE TEMP TABLE PlayMerged AS
               SELECT p.pattern_id, p.user_id, MAX(p.score) AS score,
                      (SELECT q.grade FROM Play q WHERE q.pattern_id = p.pattern_id AND q.user_id = p.user_id
                        ORDER BY q.judgement DESC LIMIT 1) AS grade,
                      MAX(p.isAllCombo) AS isAllCombo, MAX(p.isPerfectPlay) AS isPerfectPlay, MAX(p.judgement) AS judgement,
                      (SELECT q.keys FROM Play q WHERE q.pattern_id = p.pattern_id AND q.user_id = p.user_id
                        ORDER BY q.score DESC LIMIT 1) AS keys
                 FROM Play p WHERE p.pattern_id IS NOT NULL AND p.user_id IS NOT NULL
                GROUP BY p.pattern_id, p.user_id HAVING COUNT(*) > 1');
    $merged = (int)$db->querySingle('SELECT COUNT(*) FROM PlayMerged');
    $kept = true;
    if ($merged) {
        $kept = $db->exec('DELETE FROM Play WHERE (pattern_id, user_id) IN (SELECT pattern_id, user_id FROM PlayMerged)')
            && $db->exec('INSERT INTO Play (pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys)
                          SELECT pattern_id, user_id, score, grade, isAllCombo, isPerfectPlay, judgement, keys FROM PlayMerged');
    }
    @$db->exec('DROP TABLE PlayMerged');
    // All of it or nothing: the removal alone would lose the scores.
    $db->exec($kept ? 'COMMIT' : 'ROLLBACK');
    if ($merged && $kept) {
        echo "opendmtq: merged $merged player and chart pair(s) that had more than one score row\n";
    }
    $db->exec('CREATE UNIQUE INDEX IF NOT EXISTS Play_one ON Play (pattern_id, user_id)');
    // Every in-game ranking adds up scores per player: from this index alone, without reading the table. It does
    // what the earlier index on the player alone did too.
    $db->exec('CREATE INDEX IF NOT EXISTS Play_board ON Play (user_id, pattern_id, score)');
    $db->exec('DROP INDEX IF EXISTS Play_user');
    // Every monthly ranking, the game's and the site's, adds up each player's best per chart since the month began: from
    // this index alone, without reading the table once per play (the player, the time, the chart and the score are all in
    // it). It also does what the index on the player and the time did, which it replaces: under a new name, as one of the
    // old name would stay as it was made.
    $db->exec('CREATE INDEX IF NOT EXISTS PlayLog_board ON PlayLog (user_id, played_at, pattern_id, score)');
    $db->exec('DROP INDEX IF EXISTS PlayLog_user');
    // A chart's own ranking, and the admin pages' plays per song and last played: from this index, not the whole log.
    $db->exec('CREATE INDEX IF NOT EXISTS PlayLog_chart ON PlayLog (pattern_id, played_at)');
    // Every save works out the player's achievements twice, before it and after it (src/achievement.php,
    // odq_achievements_held()): their clears counted chart by chart and their best rows with the grade and the two flags.
    // From these two indexes alone, in the order they are counted in: without them each save read the table once for
    // every play the player had and every chart they had played (on a million plays, 19 ms a save against 1.6).
    $db->exec('CREATE INDEX IF NOT EXISTS PlayLog_clears ON PlayLog (user_id, pattern_id, grade)');
    $db->exec('CREATE INDEX IF NOT EXISTS Play_held ON Play (user_id, pattern_id, score, grade, isAllCombo, isPerfectPlay)');
    $db->exec('CREATE INDEX IF NOT EXISTS Member_id ON Member (id)');
    $db->exec('CREATE INDEX IF NOT EXISTS Member_udid ON Member (udid)');
    // A player by their player id or their platform account (src/db.php odq_member_by(): the game's sign-in, every call of a
    // player's that asks for a ban, getUserAsset, a save's check that the player has an account): from these, not a look
    // through every player, which took 20 to 35 microseconds a look at 1,000 players and grows with them. The same statements
    // as SCHEMA in the admin pages (backups.py), which a restored database gets.
    $db->exec('CREATE INDEX IF NOT EXISTS Member_guid ON Member (guid)');
    $db->exec('CREATE INDEX IF NOT EXISTS Member_puid ON Member (puid)');
    // The home page's newest records: the few newest rows with is_record from an index of those rows alone. Without it the
    // page read the log back from its newest play until it had found them, all of it on a server whose plays were seldom
    // records (2.4 s a page on a million plays, against 0.06).
    $db->exec('CREATE INDEX IF NOT EXISTS PlayLog_records ON PlayLog (played_at, id) WHERE is_record = 1');
    // The site's keyboard marks on the rankings (portal/ranking_lib.php): how many of each player's bests a keyboard play set,
    // and whether anybody played with the keyboard in a month, the one look a month nobody did costs. From indexes of the
    // keyboard's rows alone, which a save by touch never writes to: on a server where nobody plays with the keyboard the rankings
    // read nothing more for it. A month with keyboard plays then reads the month's plays of the players a page shows, through
    // PlayLog_board.
    $db->exec('CREATE INDEX IF NOT EXISTS Play_keys ON Play (user_id) WHERE keys = 1');
    $db->exec('CREATE INDEX IF NOT EXISTS PlayLog_keys ON PlayLog (played_at, user_id, pattern_id) WHERE keys = 1');
    // The rankings' change number: one row, raised by these triggers at every change of the play log, the best scores and
    // the players, whoever makes it (a save, the admin pages, a start's repairs). A month's board worked out once is kept
    // with the number it was worked out at (src/ranking.php, odq_month_board()) and served again while the number stays,
    // which spares adding up every play of the month at each look at a ranking. The same statements as BOARD_STAMP in the
    // admin pages (backups.py), which a restored database gets.
    $db->exec('CREATE TABLE IF NOT EXISTS BoardStamp (n INTEGER NOT NULL)');
    $db->exec('INSERT INTO BoardStamp (n) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM BoardStamp)');
    foreach (['PlayLog', 'Play', 'Member'] as $table) {
        foreach (['INSERT', 'UPDATE', 'DELETE'] as $change) {
            $db->exec("CREATE TRIGGER IF NOT EXISTS {$table}_stamp_" . strtolower($change)
                . " AFTER $change ON $table BEGIN UPDATE BoardStamp SET n = n + 1; END");
        }
    }
    // The live view: the switch per player (the admin writes it), the upload key of the phone, the notice waiting
    // to be shown and its number, and whether the player is in a song (the game's requests keep that, src/live.php). The same
    // statement as LIVE_TABLE in the admin pages.
    $db->exec('CREATE TABLE IF NOT EXISTS LiveSwitch (guid INTEGER PRIMARY KEY, live INTEGER NOT NULL DEFAULT 0,
               token TEXT, toast TEXT, changed_at INTEGER, playing INTEGER NOT NULL DEFAULT 0,
               pattern_id INTEGER, play_at INTEGER, toast_id INTEGER NOT NULL DEFAULT 0, maint_seen INTEGER NOT NULL DEFAULT 0)');
    // The waiting notice's number (higher for each new one, so the player can tell a new notice from one it showed): a table
    // from before it gets the column, 0 in every row. Silenced: another start at the same moment may have added it first.
    $live_columns = [];
    $found = @$db->query('PRAGMA table_info(LiveSwitch)');
    while ($found && ($column = $found->fetchArray(SQLITE3_ASSOC))) {
        $live_columns[] = $column['name'];
    }
    if (!in_array('toast_id', $live_columns, true)) {
        @$db->exec('ALTER TABLE LiveSwitch ADD COLUMN toast_id INTEGER NOT NULL DEFAULT 0');
    }
    // The number of the last change of the maintenance notice the player was told of in the game (state.php), the same way.
    if (!in_array('maint_seen', $live_columns, true)) {
        @$db->exec('ALTER TABLE LiveSwitch ADD COLUMN maint_seen INTEGER NOT NULL DEFAULT 0');
    }
    // The owner's settings for broadcasts as a whole (whether there are any, what new players start with, the quality): a
    // name and its value per row, which the admin pages' Broadcasts page writes and portal/live_lib.php reads. The same
    // statement as SETTING_TABLE in the admin pages.
    $db->exec('CREATE TABLE IF NOT EXISTS LiveSetting (name TEXT PRIMARY KEY, value TEXT NOT NULL)');
    // A player's game state beyond their scores (src/player.php): what they hold of the two currencies, their experience (the
    // level comes from it) and their own unlimited switch; the items they bought, were given or had taken beyond what everyone
    // has; the products a level unlock opened for them; what they bought and paid; a ban, with its reason, start and end; and
    // the server's own settings for it all (unlimited for everyone, what a new player starts with). A player without a row of
    // PlayerState has the server's start values. The same statements as GAME_TABLES in the admin pages (backups.py, which
    // game.py uses too), which a restored database gets.
    foreach (['CREATE TABLE IF NOT EXISTS PlayerState (guid INTEGER PRIMARY KEY, mpoint INTEGER NOT NULL, qpoint INTEGER NOT NULL,
               exp INTEGER NOT NULL, unlimited INTEGER NOT NULL DEFAULT 0, changed_at INTEGER)',
              'CREATE TABLE IF NOT EXISTS PlayerItem (guid INTEGER NOT NULL, item_id INTEGER NOT NULL, owned INTEGER NOT NULL,
               how TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY (guid, item_id))',
              'CREATE TABLE IF NOT EXISTS PlayerUnlock (guid INTEGER NOT NULL, product_id INTEGER NOT NULL, at INTEGER NOT NULL,
               PRIMARY KEY (guid, product_id))',
              'CREATE TABLE IF NOT EXISTS PlayerPurchase (id INTEGER PRIMARY KEY, guid INTEGER NOT NULL, product_id INTEGER NOT NULL,
               item_id INTEGER NOT NULL, currency TEXT NOT NULL, price INTEGER NOT NULL, paid INTEGER NOT NULL, at INTEGER NOT NULL)',
              'CREATE INDEX IF NOT EXISTS PlayerPurchase_guid ON PlayerPurchase (guid, at)',
              "CREATE TABLE IF NOT EXISTS PlayerBan (guid INTEGER PRIMARY KEY, reason TEXT NOT NULL, since INTEGER NOT NULL,
               until INTEGER, by TEXT NOT NULL DEFAULT '')",
              'CREATE TABLE IF NOT EXISTS GameSetting (name TEXT PRIMARY KEY, value TEXT NOT NULL)'] as $sql) {
        // Without these the server cannot answer a player's state: it does not start, and says why.
        if (!$db->exec($sql)) {
            fwrite(STDERR, "opendmtq: cannot add the players' game state to the database: " . odq_sqlite_says($db->lastErrorMsg(), $path) . "\n");
            exit(1);
        }
    }
    // A year of purchases is kept, as of plays: the maintenance deletes the older ones after this step (OdqMaintenance::run(),
    // which setup-db.php runs at every start on SQLite).
    // The game's sign-ins (src/signin.php): the access token each platform login handed out, as its SHA-256, and the key the
    // game's login gave for it, which then tells a player's own game by its signature. The platform login makes the table too,
    // where a database restored from before it lacks it.
    require_once __DIR__ . '/../signin.php';
    if (!odq_sign_in_table($db)) {
        // Without it no game signs in: the server does not start, and says why.
        fwrite(STDERR, "opendmtq: cannot add the game's sign-ins to the database: " . odq_sqlite_says($db->lastErrorMsg(), $path) . "\n");
        exit(1);
    }
    // The highest player number ever handed out (src/account.php): a new account takes the one after it, never a deleted
    // player's. A database from before it starts from the highest number it shows was handed out (its players, the players
    // its sign-ins and its site accounts name), so that a player deleted before keeps their number too.
    require_once __DIR__ . '/../account.php';
    if (!odq_number_table($db)) {
        // Without it no new phone gets an account: the server does not start, and says why.
        fwrite(STDERR, "opendmtq: cannot add the players' numbers to the database: " . odq_sqlite_says($db->lastErrorMsg(), $path) . "\n");
        exit(1);
    }
    // Transfer codes made from a player's number, as earlier servers made every code (anyone who knows the number, which the
    // rankings show, works it out): each gets a random one in its place. The new code shows in the game's OPTION.
    $replaced = odq_replace_number_codes($db);
    if ($replaced > 0) {
        echo "opendmtq: gave $replaced account(s) a new random transfer code in place of one made from the player's number\n";
    } elseif ($replaced < 0) {
        // Not replaced now (the database busy past the wait): the transfer code's calls take and show none of them meanwhile.
        fwrite(STDERR, "opendmtq: could not replace the transfer codes made from players' numbers: " . odq_sqlite_says($db->lastErrorMsg(), $path) . "\n");
    }
    // The accounts of the site, made on the Accounts page of the admin pages and checked by the site's sign-in:
    // every page of it is behind that. The same statement as ACCOUNT_TABLE there (which also adds guid).
    $db->exec("CREATE TABLE IF NOT EXISTS SiteUser (name TEXT PRIMARY KEY COLLATE NOCASE, pass TEXT NOT NULL,
               note TEXT NOT NULL DEFAULT '', admin INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
               signed_in_at INTEGER, off INTEGER NOT NULL DEFAULT 0)");
    // The moment from which an account's sign-ins to the site count: its owner's Sign out everywhere else on MY PAGE
    // (portal/me_lib.php) sets it, and a sign-in made before it no longer counts (portal/auth.php site_user()). A table from
    // before it gets the column, empty in every row: every sign-in counts. Silenced: another start at the same moment may have
    // added it first. The admin pages add it the same way (account_table()), for a database restored while the server runs.
    $site_columns = [];
    $found = @$db->query('PRAGMA table_info(SiteUser)');
    while ($found && ($column = $found->fetchArray(SQLITE3_ASSOC))) {
        $site_columns[] = $column['name'];
    }
    if (!in_array('signed_out_at', $site_columns, true)) {
        @$db->exec('ALTER TABLE SiteUser ADD COLUMN signed_out_at INTEGER');
    }
    // The admin pages' API tokens, made on their Accounts page: only a hash of each, with whose it is. The game and the site
    // never read it. The same statement as TOKEN_TABLE in the admin pages (tokens.py).
    $db->exec('CREATE TABLE IF NOT EXISTS ApiToken (id TEXT PRIMARY KEY, name TEXT NOT NULL, scope TEXT NOT NULL,
               hash TEXT NOT NULL, admin TEXT NOT NULL COLLATE NOCASE, owner INTEGER NOT NULL DEFAULT 0,
               admin_since INTEGER, created_at INTEGER NOT NULL, used_at INTEGER)');
    // Earlier versions logged through triggers (best score only); the save code does it now.
    $db->exec('DROP TRIGGER IF EXISTS PlayLog_insert');
    $db->exec('DROP TRIGGER IF EXISTS PlayLog_update');
    // A year of plays is kept: the maintenance deletes the older ones after this step, as the purchases above.
    // Scores and accuracies outside what a real play gives (stored before the save code clamped them, or restored
    // from such a backup) are capped the same way: forged scores made the rankings' sums overflow. The rankings
    // cap them as they read too; this keeps every page sane.
    $capped = 0;
    foreach (['Play', 'PlayLog'] as $t) {
        if (@$db->exec("UPDATE $t SET score = MIN(MAX(score, 0), 2147483647) WHERE score > 2147483647 OR score < 0")) {
            $capped += $db->changes();
        }
        @$db->exec("UPDATE $t SET judgement = MIN(MAX(judgement, 0), 1000) WHERE judgement > 1000 OR judgement < 0");
    }
    if ($capped) {
        echo "opendmtq: capped $capped score(s) outside 0 to 2147483647 (forged results)\n";
    }
    // Players' names that are no UTF-8, which another program can have written into the database of an older server (the
    // game's own requests only ever bring UTF-8): the game gets U+FFFD in place of their bad bytes (src/rpc.php), the site an
    // empty name. Each is stored as UTF-8 once: read as CP949, the Korean encoding older Korean programs wrote, when it is
    // that, else with U+FFFD in place of each bad byte, as the game shows it.
    $broken = [];
    $names = @$db->query('SELECT rowid, nickname FROM Member WHERE nickname IS NOT NULL');
    while ($names && ($row = $names->fetchArray(SQLITE3_ASSOC))) {
        // A blob or a number reads as its bytes or digits: only text that is no UTF-8 needs anything.
        if (!mb_check_encoding((string)$row['nickname'], 'UTF-8')) {
            $broken[$row['rowid']] = (string)$row['nickname'];
        }
    }
    if ($broken) {
        // What mb_scrub() puts in place of a bad byte: the mark JSON_INVALID_UTF8_SUBSTITUTE puts there too.
        mb_substitute_character(0xFFFD);
        $fixed = $korean = 0;
        $write = $db->prepare('UPDATE Member SET nickname = :name WHERE rowid = :row');
        // All of them together, waiting out the game's writers (the busy timeout above).
        $db->exec('BEGIN IMMEDIATE');
        foreach ($broken as $rowid => $name) {
            $cp949 = mb_check_encoding($name, 'CP949');
            $write->bindValue(':name', $cp949 ? mb_convert_encoding($name, 'UTF-8', 'CP949') : mb_scrub($name, 'UTF-8'), SQLITE3_TEXT);
            $write->bindValue(':row', $rowid, SQLITE3_INTEGER);
            // Counted only when written, so that the line below says what happened.
            if ($write->execute()) {
                $fixed++;
                $korean += $cp949 ? 1 : 0;
            }
            $write->reset();
        }
        $db->exec('COMMIT');
        echo "opendmtq: stored $fixed player name(s) that were not UTF-8 as UTF-8, $korean of them from CP949\n";
    }
    $db->close();
}

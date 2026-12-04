<?php
/*
 * Where everything is and what the game is told: one place for the addresses, folders and constants every
 * part of the game server reads. Everything comes from the environment, so the same code runs in the
 * container (the defaults below are its paths), on a host install and under Windows (their start scripts
 * set the variables).
 */

// The data layer: the start's address record lives in the database (odq_note_address()).
require_once __DIR__ . '/data/db.php';

// The key the official server's login handed every player, which the game signed its requests with until each sign-in got
// a key of its own (src/signin.php): no request signed with it is taken now.
const OPENDMTQ_SECRET_KEY = 'DMQGLBlive1';
// The client patch folder version phones download from when the content has none of its own.
const OPENDMTQ_PATCH_ID = '1.003.005';
// The older patch folder, for the one old client version that asks for it (service.getInfo).
const OPENDMTQ_OLD_PATCH_ID = '1.000.030';
// The client version that gets the older patch folder.
const OPENDMTQ_OLD_CLIENT = '1.0.17';
// The account the server's own check (./opendmtq check) logs in with; never ranked, as on the web.
const OPENDMTQ_CHECK_UDID = 'opendmtq-check';

/*
 * One setting from the environment, $default when it is not set. Apache passes the variables named in
 * site.conf (PassEnv); the command line scripts see the process environment.
 */
function odq_env(string $name, string $default): string
{
    // getenv() with true reads the real environment first, then Apache's own.
    $value = getenv($name, true);
    // Apache's variables are only visible without the flag.
    if ($value === false) {
        $value = getenv($name);
    }
    // Unset or empty: the default.
    return ($value === false || $value === '') ? $default : $value;
}

/* The address phones use, host and port as in PUBLIC_HOST ("192.168.1.10:8791", or a name without a port for 80). */
function odq_host(): string
{
    return odq_env('PUBLIC_HOST', '127.0.0.1');
}

/* The base of every address the server hands out. The game always speaks plain HTTP. */
function odq_base(): string
{
    return 'http://' . odq_host() . '/';
}

/*
 * Which of the server's words the asking app can show: the number the app's build added to the address it asks (tools:
 * patch_apk.APP_MARK), 0 for an app of before, which shows none.
 */
function odq_app(): int
{
    return max(0, (int)(is_string($_GET['app'] ?? null) ? $_GET['app'] : 0));
}

/* The game's own address, as it is told to a game: with its app's mark, which its next calls carry too. */
function odq_rpc_address(): string
{
    return odq_base() . 'DMQ/rpc' . (odq_app() > 0 ? '?app=' . odq_app() : '');
}

/* The imported content (songs, charts, jackets, the client's tables), read only. Empty on a server without songs. */
function odq_content_dir(): string
{
    return rtrim(odq_env('OPENDMTQ_CONTENT', '/srv/content'), '/');
}

/* What the admin pages add over the content (added songs, rebuilt tables, the song list, the maintenance notice). */
function odq_custom_dir(): string
{
    return rtrim(odq_env('OPENDMTQ_CUSTOM', '/srv/custom'), '/');
}

/* The server's own writable folder: the database, the live view's streams and recordings, the logs, keys. */
function odq_state_dir(): string
{
    return rtrim(odq_env('OPENDMTQ_STATE', '/data'), '/');
}

/* The database file every part of the server shares. */
function odq_db_path(): string
{
    return odq_env('OPENDMTQ_DB', odq_state_dir() . '/dmtq.db3');
}

/*
 * Where the builder puts the phone app (the site's download offers it): OPENDMTQ_APK_OUT where it is not the image's
 * mount (the Helm chart, a host install), APK_DIR in charts from before 2026-11. (OPENDMTQ_APK is the tools' name for
 * all of data/apk.)
 */
function odq_apk_dir(): string
{
    return rtrim(odq_env('OPENDMTQ_APK_OUT', odq_env('APK_DIR', '/srv/apk')), '/');
}

/* The server's scratch files (the download sign-in throttle): the image's writable tree, a host install's run folder. */
function odq_run_dir(): string
{
    return rtrim(odq_env('OPENDMTQ_RUN', '/var/opendmtq/run'), '/');
}

/*
 * What $make makes of a file's text, kept as a PHP file in the run folder, which PHP's opcache keeps compiled: what most requests
 * need of it is then there in microseconds, where decoding the file took a tenth of a millisecond to three. Named after the file's
 * identity (its inode, size and time: whoever changes one of these puts a whole new file in its place), in a folder of its own,
 * $name: a changed file is another name, and the ones of earlier files go. $whole tells whether a kept one has all that this
 * version of the code looks for. Without the file $make gets an empty text; without a run folder to write to, it is made each time.
 */
function odq_made_of(string $name, string $path, callable $make, ?callable $whole = null): array
{
    // The file opened once: the name it is kept under and what it is made from both come from this one file. A request that read it
    // before may have had the file before: what is made from that under the new one's name would stay until the file changed again.
    $from = @fopen($path, 'rb');
    $stat = $from ? @fstat($from) : false;
    $file = $stat ? odq_run_dir() . "/$name/index-" . $stat['ino'] . '-' . $stat['size'] . '-' . $stat['mtime'] . '.php' : null;
    if ($file !== null && is_file($file)) {
        // The file this very code wrote (below): an array, nothing else.
        $kept = @include $file;
        if (is_array($kept) && ($whole === null || $whole($kept))) {
            fclose($from);
            return $kept;
        }
    }
    $made = $make($from ? (string)stream_get_contents($from) : '');
    if ($from) {
        fclose($from);
    }
    if ($file !== null && $made) {
        odq_made_keep($file, $made);
    }
    return $made;
}

/* The same for what is made of what the owner has set: kept under $key, a digest of all $make looks at. */
function odq_made_for(string $name, string $key, callable $make): array
{
    $file = odq_run_dir() . "/$name/index-$key.php";
    $kept = is_file($file) ? @include $file : null;
    if (!is_array($kept)) {
        $kept = $make();
        odq_made_keep($file, $kept);
    }
    return $kept;
}

/* Puts what was made in its file, in place of those of before in its folder. */
function odq_made_keep(string $file, array $made): void
{
    // Written whole under another name, then put in place: a request that includes it never reads half of it.
    @mkdir(dirname($file), 0700, true);
    $part = $file . '.' . getmypid();
    if (@file_put_contents($part, '<?php return ' . var_export($made, true) . ';') !== false && @rename($part, $file)) {
        // Those of earlier files go: one file, one of it.
        foreach (glob(dirname($file) . '/index-*.php') ?: [] as $old) {
            if ($old !== $file) {
                @unlink($old);
            }
        }
    } else {
        @unlink($part);
    }
}

/* The server's own certificate authority for HTTPS (ca.crt is offered to phones; the key never leaves). */
function odq_https_dir(): string
{
    return rtrim(odq_env('OPENDMTQ_HTTPS', '/srv/https'), '/');
}

/*
 * The song list the server offers: the admin's merged list (the imported songs, the added ones, which are
 * hidden), written by the tools at every start; before the first of those, the imported list itself.
 */
function odq_song_list_path(): string
{
    $custom = odq_custom_dir() . '/songList.json';
    return is_file($custom) ? $custom : odq_content_dir() . '/songs.json';
}

/*
 * The patch folder version the server announces: the newest one the content or the admin's tables have
 * (a folder phone_new/<version>/android with a manifest in it), else the default.
 */
function odq_patch_id(): string
{
    // Once per request: the folders do not change while it runs.
    static $id = null;
    if ($id !== null) {
        return $id;
    }
    $found = [];
    // The admin's rebuilt tables first, then the imported ones; both use the same layout.
    foreach ([odq_custom_dir() . '/web', odq_content_dir() . '/web'] as $root) {
        foreach (glob($root . '/patch/phone_new/*/android/patch_new.csv.lz4') ?: [] as $manifest) {
            // The version is the folder two levels above the manifest.
            $found[] = basename(dirname($manifest, 2));
        }
    }
    // Versions compare as numbers part by part (1.003.005 > 1.000.030).
    usort($found, 'version_compare');
    $id = $found ? end($found) : OPENDMTQ_PATCH_ID;
    return $id;
}

/*
 * A file the server serves, looked up as Apache looks it up: the admin's overlay first, then the content.
 * $path is the URL path without its leading slash. Null when neither has it.
 */
function odq_served_file(string $path): ?string
{
    foreach ([odq_custom_dir() . '/web/', odq_content_dir() . '/web/'] as $root) {
        if (is_file($root . $path)) {
            return $root . $path;
        }
    }
    return null;
}

/*
 * A move of the server to another address (another port, another PC): the phones' app calls the old one, so players need
 * the app built for the new one. Noted at each start (bin/setup-db.php), in the database, which every part and every copy
 * of the server reads alike (ServerState): the address the last start served ('address': {"host"}); when this
 * start's differs, the move ('address_moved': {"from", "to", "at"}), which the site's download page says for a month.
 * Before 0.12.0 they were address.json and address-moved.json in the state folder, which the first start of 0.12.0 copies
 * in as they are (the migrations' import_files); 0.12.0 reads them no more.
 */
const ODQ_MOVED_DAYS = 30;

/*
 * At a start: the address served now noted, and a move noted when the last start served another one. Returns the move,
 * or null. A first start, and the first start of a server from before this was noted, note no move. $db: the database the
 * start prepared (setup-db.php's own handle); anything else (the state folder, which setup-db.php named while the record
 * was a file there) stands for the server's own database. A database that does not take the note leaves it to the next
 * start, as a file that could not be written did.
 */
function odq_note_address($db = null, ?string $now = null): ?array
{
    $db = $db instanceof OdqDb ? $db : OdqDb::main();
    $now = $now ?? odq_host();
    $last = odq_server_state($db, 'address');
    $moved = null;
    if (is_array($last) && is_string($last['host'] ?? null) && $last['host'] !== '' && $last['host'] !== $now) {
        $moved = ['from' => $last['host'], 'to' => $now, 'at' => time()];
    }
    try {
        // The move and the address it was noted at, both or neither (the site never reads half of it).
        $db->write('', function (OdqDb $db) use ($moved, $last, $now) {
            if ($moved !== null) {
                odq_server_state_set($db, 'address_moved', $moved);
            }
            if (!is_array($last) || ($last['host'] ?? null) !== $now) {
                odq_server_state_set($db, 'address', ['host' => $now]);
            }
        });
    } catch (OdqDbError $e) {
        // Not noted now: the next start notes it.
    }
    return $moved;
}

/*
 * Another OpenDMTQ server at work on this database now, which a start does not start on (this server's writes would go
 * into that server's data, and each start would note the other's address as a move): that server's address, or null.
 * Another server is one whose last start served another address than this start's ('address') and whose worker holds
 * its lease here now and renews it while this start watches (a server that stopped without giving it back renews
 * nothing, and its lease runs out by itself): $watch seconds at most, a look a second. A first start (no address noted),
 * the same address (this server's own run before, its other parts and copies), a lease not held, one held by a worker
 * that serves this start's address (this server's own, up before this part after its address changed: a container or a
 * pod of its own): none. $db: the start's own handle; a database that cannot say (not prepared yet) holds none.
 */
function odq_used_by_another(OdqDb $db, ?string $here = null, int $watch = 15): ?string
{
    $here = $here ?? odq_host();
    $last = odq_server_state($db, 'address');
    $there = is_array($last) && is_string($last['host'] ?? null) ? $last['host'] : '';
    if ($there === '' || $there === $here) {
        return null;
    }
    [$until, $for] = odq_worker_lease($db);
    if ($until === null || $until < time() || $for === $here) {
        return null;
    }
    // Renewed while this start watches: a server that runs (its worker renews the lease every few seconds).
    $end = time() + $watch;
    while (time() < $end) {
        sleep(1);
        [$now, $for] = odq_worker_lease($db);
        if ($now === null || $now < time() || $for === $here) {
            // Given back, or run out: that server stopped (and this one's own worker may have taken the work over).
            return null;
        }
        if ($now > $until) {
            return $there;
        }
    }
    // Not renewed in all that time: a server that stopped without giving it back.
    return null;
}

/* The worker's lease here: [when it runs out (Unix seconds), the address its holder serves], or [null, '']: none, or a
   database that cannot say (not prepared). */
function odq_worker_lease(OdqDb $db): array
{
    try {
        $row = $db->row("SELECT until, note FROM Lease WHERE name = 'worker'");
    } catch (OdqDbError $e) {
        return [null, ''];
    }
    return is_array($row) && is_numeric($row['until'] ?? null) ? [(int)$row['until'], (string)($row['note'] ?? '')] : [null, ''];
}

/* The last move of the server, while it is recent (ODQ_MOVED_DAYS) and to the address served now: ['from', 'to', 'at'],
   or null (none, or a database that cannot say). $db: another handle than the request's own (a test's). */
function odq_address_moved($db = null, ?string $now = null): ?array
{
    $now = $now ?? odq_host();
    $m = odq_server_state($db instanceof OdqDb ? $db : OdqDb::main(), 'address_moved');
    if (!is_array($m) || !is_string($m['from'] ?? null) || ($m['to'] ?? null) !== $now || !is_int($m['at'] ?? null)) {
        return null;
    }
    return time() - $m['at'] < ODQ_MOVED_DAYS * 86400 ? $m : null;
}

/* One of the server's named values (ServerState: its JSON as PHP reads it), or null when there is none, or no database
   (or table) to ask. */
function odq_server_state(OdqDb $db, string $name)
{
    try {
        $value = $db->value('SELECT value FROM ServerState WHERE name = :n', [':n' => $name]);
    } catch (OdqDbError $e) {
        // A database that cannot say holds no such value.
        return null;
    }
    return is_string($value) ? json_decode($value, true) : null;
}

/* Sets one of the server's named values (ServerState) to $value, as JSON, whether it was there or not; throws (OdqDbError)
   when the database does not take it. */
function odq_server_state_set(OdqDb $db, string $name, $value): void
{
    $db->run('INSERT INTO ServerState (name, value, changed_at) VALUES (:n, :v, :t)
              ON CONFLICT (name) DO UPDATE SET value = excluded.value, changed_at = excluded.changed_at',
        [':n' => $name, ':v' => json_encode($value, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), ':t' => time()]);
}

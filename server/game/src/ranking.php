<?php
/*
 * The in-game rankings: this month's, from the log of every play (PlayLog). The game counts down to the moment
 * they start anew (odq_month_start() in util.php, which the site's months share); the web pages and a player's own best
 * keep every month. The monthly board itself (odq_month_board()) is the site's too: its This month tab and the months
 * before (portal/ranking_lib.php).
 */

require_once __DIR__ . '/db.php';
require_once __DIR__ . '/content.php';
require_once __DIR__ . '/util.php';
require_once __DIR__ . '/player.php';
// The cache store, where the server has one: the kept boards of every copy of the server in one place
// (odq_kept()).
require_once __DIR__ . '/data/cache.php';

/*
 * The pattern ids (charts) a ranking counts: those of one line ($line 3, 4 or 5), optionally of one
 * song only. An empty list means "none", never "all".
 */
function odq_patterns($line, $songId = NULL)
{
    // From the song list's index (content.php): every difficulty of the asked line, in the list's order, of every song
    // or of the asked one only.
    $index = odq_song_index();
    $line = (int)$line;
    return $songId === NULL ? ($index['lines'][$line] ?? []) : ($index['songs'][(int)$songId][$line] ?? []);
}

/*
 * One month's ranked players for a set of charts, from the plays from $since to before $until: [[guid, score, charts],
 * ...], best first. The one monthly board of the game and the site: the in-game rankings (odq_board(), this month) and
 * the site's This month tab and the months before (portal/ranking_lib.php), on the handle the caller passes (the site's,
 * the same OdqDb::main(); none: the request's). A player's score is the sum of their best scores that month on those charts, from the log of every
 * play (PlayLog), and charts is how many charts that is; for the total ranking ($patterns null) every chart counts.
 * Ties go to the older account. Players who did not play these charts that month are not ranked, nor players without
 * an account, nor the server's own check account. A player's own best (MAX SCORE, NEW RECORD) and the site's other
 * rankings keep every month: they come from the best scores (Play), not from here.
 *
 * PlayLog.user_id is the player's guid (the game saves with it); after a transfer code a second Member
 * row shares the guid, so players are matched by guid, not by Member.id. The log is read through its indexes
 * with the time of the play in them: by the player (PlayLog_board, which holds all a board reads), or for a chart
 * of its own (PlayLog_chart).
 */
function odq_month_board(?OdqDb $db, int $since, int $until, ?array $patterns): array
{
    $db = $db ?? odq_db();
    // A line or song with no charts in the list has nobody ranked.
    if ($patterns !== NULL && !$patterns) {
        return [];
    }
    // A song's line has a few charts and costs little; a month's whole board or a line's adds up the month's every play.
    if ($patterns !== NULL && count($patterns) < 50) {
        return odq_month_board_made($db, $since, $until, $patterns);
    }
    return odq_kept($db, 'month ' . json_encode([$since, $until, $patterns]), fn() => odq_kept_of_month($db, $since, $until,
        'month ' . json_encode($patterns), fn() => odq_month_board_made($db, $since, $until, $patterns)));
}

/*
 * What $make works out from the play log, the bests and the players, kept by $name with the rankings' change number it was
 * worked out at, and served again while that number stays: a month's board, the site's totals. With a cache store
 * (CACHE_URL: data/cache.php) every replica of the server keeps it there, one making it while the others wait for it
 * (OdqCache::kept()); without one, or while the store is away, in the server's run folder (a RAM disk in the container), as
 * before. Without the number (a database restored from before it, until the server's next start) it is worked out each
 * time, as before. The number is the one this request read from the database, never one the cache holds: a request after
 * a save always sees the save.
 */
function odq_kept(?OdqDb $db, string $name, callable $make)
{
    // The number through the handle the caller passed (odq_board_stamp()).
    $stamp = odq_board_stamp($db);
    if ($stamp === null) {
        return $make();
    }
    // Through the cache store; with none (CACHE_URL unset), or while it is away, the run folder's way, as before.
    return OdqCache::main()->kept($name, $stamp, $make, 3600, fn() => odq_kept_here($db, $name, $make, $stamp));
}

/*
 * What $make works out from the plays of one month, kept by $name for longer than odq_kept() keeps it once that month is over: a save adds to the month it
 * is made in, and the change number rises all the same, so that each month before it was added up anew after every play. Kept for as long as that month
 * has as many plays (a player's go with their reset) and the server has the same players: both are asked, from indexes alone.
 */
function odq_kept_of_month(OdqDb $db, int $since, int $until, string $name, callable $make)
{
    // This month: worked out, and nothing more is read for it.
    if ($until > time()) {
        return $make();
    }
    // Asked once a request while the change number stays: a page has two things of each month, its board and its keyboard marks.
    static $asked = [];
    $stamp = odq_board_stamp($db);
    $at = json_encode([$stamp, $since, $until]);
    if (!isset($asked[$at])) {
        $plays = odq_try_rows($db, 'SELECT COUNT(*) AS n FROM PlayLog WHERE played_at >= :since AND played_at < :until', [':since' => $since, ':until' => $until]);
        $players = $plays ? odq_try_rows($db, 'SELECT COUNT(*) AS n, SUM(CAST(guid AS INTEGER)) AS numbers FROM Member WHERE udid IS NOT :check', [':check' => OPENDMTQ_CHECK_UDID]) : NULL;
        $asked[$at] = $players ? [(int)$plays[0]['n'], (int)$players[0]['n'], (int)$players[0]['numbers']] : NULL;
    }
    $is = $asked[$at] ?? NULL;
    // One that cannot be asked: worked out, as before.
    if ($is === NULL || $stamp === NULL) {
        return $make();
    }
    // Kept with what it was made from, whatever the change number was then.
    $name = "over: $name " . json_encode([$since, $until]);
    $made = fn() => [$is, $make()];
    $keep = fn(int $from) => OdqCache::main()->kept($name, $from, $made, 86400, fn() => odq_kept_here($db, $name, $made, $from));
    $kept = $keep(0);
    if ($kept[0] !== $is) {
        // Made from other plays or players: again, under the number of now, in the place of the one before.
        $kept = $keep($stamp);
    }
    return $kept[0] === $is ? $kept[1] : $make();
}

// So many boards are kept in the run folder, those last asked for: the site and the game have some fifty that are, with six months before this one.
const OPENDMTQ_BOARDS = 100;

/*
 * odq_kept() in the server's run folder: kept at $stamp or a later number, the board is served from its file. One request
 * works it out again; others asking meanwhile wait for it and take what it kept when that is as new as what they found.
 * What was made while a read of the database failed is returned and not kept (OdqCache::kept()).
 * $db: the caller's handle, as odq_kept() took it.
 */
function odq_kept_here(?OdqDb $db, string $name, callable $make, int $stamp)
{
    $file = odq_run_dir() . '/boards/' . md5($name) . '.kept';
    // Kept at this number or a later one: nothing in the log, the bests or the players has changed since.
    $kept = odq_board_kept($file);
    if ($kept !== null && $kept[0] >= $stamp) {
        // Asked for: its file is young again, the old ones go first (odq_boards_bound()). Not at every look.
        if ((int)@filemtime($file) < time() - 600) {
            @touch($file);
        }
        return $kept[1];
    }
    @mkdir(dirname($file), 0700, true);
    $lock = @fopen($file . '.lock', 'c');
    if ($lock) {
        flock($lock, LOCK_EX);
    }
    try {
        $kept = odq_board_kept($file);
        if ($kept !== null && $kept[0] >= $stamp) {
            return $kept[1];
        }
        // The number first: what $make reads is at least as new as it, so it is kept under it.
        $failed = OdqCache::readsFailed();
        $now = odq_board_stamp($db) ?? $stamp;
        $value = $make();
        if ($failed !== OdqCache::readsFailed()) {
            return $value;
        }
        // Written whole under another name, then put in place: a reader never sees half of it.
        $part = $file . '.' . getmypid();
        $new = !is_file($file);
        if (@file_put_contents($part, serialize([$now, $value])) === false || !@rename($part, $file)) {
            @unlink($part);
        } elseif ($new) {
            odq_boards_bound(dirname($file));
        }
        return $value;
    } finally {
        if ($lock) {
            flock($lock, LOCK_UN);
            fclose($lock);
        }
    }
}

/* Keeps the newest OPENDMTQ_BOARDS boards of the run folder: the folder is memory in the container, and a board of other players has another name. */
function odq_boards_bound(string $dir): void
{
    $files = [];
    foreach (@scandir($dir) ?: [] as $name) {
        if (str_ends_with($name, '.kept')) {
            $files["$dir/$name"] = (int)@filemtime("$dir/$name");
        } elseif (preg_match('/\.kept\.\d+$/', $name) && (int)@filemtime("$dir/$name") < time() - 600) {
            // A half of one whose request was ended.
            @unlink("$dir/$name");
        }
    }
    if (count($files) <= OPENDMTQ_BOARDS) {
        return;
    }
    arsort($files);
    foreach (array_slice(array_keys($files), OPENDMTQ_BOARDS) as $file) {
        // Its lock with it: somebody who holds that one makes the board once more than needed, and nothing else.
        @unlink($file);
        @unlink("$file.lock");
    }
}

/*
 * The rankings' change number, or null without it: BoardStamp's rows added up. SQLite raises its one row by triggers at
 * every change of the play log, the bests and the players (setup-db.php); the network databases have 16 rows, one of which
 * the data layer raises once per transaction that changed them: the sum goes up either way, which is all a
 * kept board asks of it. Through the request's handle unless another is passed.
 */
function odq_board_stamp(?OdqDb $db = null): ?int
{
    // No row (or no table, or a database that cannot be read): no number, every board worked out each time.
    $rows = odq_try_rows($db ?? odq_db(), 'SELECT SUM(n) FROM BoardStamp');
    $n = $rows ? array_values($rows[0])[0] : null;
    return $n === null ? null : (int)$n;
}

/* What is kept in $file: [the change number it was worked out at, the value], or null when there is none or it is not one. */
function odq_board_kept(string $file): ?array
{
    $raw = @file_get_contents($file);
    $kept = $raw === false ? false : @unserialize($raw, ['allowed_classes' => false]);
    return is_array($kept) && isset($kept[0], $kept[1]) && is_int($kept[0]) && is_array($kept[1]) ? $kept : null;
}

/* A month's board as odq_month_board() returns it, worked out from the log now. */
function odq_month_board_made(OdqDb $db, int $since, int $until, ?array $patterns): array
{
    $sql = odq_month_board_sql($patterns);
    $bound = [':since' => $since, ':until' => $until, ':check' => OPENDMTQ_CHECK_UDID];
    // Every play of a month on a network database: with the players named.
    $players = $db->dialect() !== 'sqlite' && ($patterns === NULL || count($patterns) >= 50) ? odq_month_board_players($db) : NULL;
    if ($players) {
        // odq:sqlite: the piece of the statement that the guids take the place of (the one that runs has none of it).
        $sql = str_replace('SELECT CAST(guid AS INTEGER) FROM Member WHERE udid IS NOT :check', implode(', ', $players), $sql);
        unset($bound[':check']);
    }
    // A database problem (or one older than the play log) ranks nobody rather than breaking the reply.
    $rows = odq_try_rows($db, $sql, $bound) ?? [];
    $board = [];
    foreach ($rows as $row) {
        $board[] = [(int)$row['guid'], (int)$row['score'], (int)$row['charts']];
    }
    return $board;
}

/*
 * The players a month's board names one by one (their guids), NULL to leave them to the statement's own question. Named, MySQL and MariaDB read
 * each one's month in PlayLog_board, which holds all a board needs; with the question they go through the month's plays by their time and look
 * each up in the table, which for the plays of a month that are on the disk alone takes seconds. SQLite goes by the player either way. Not
 * for a server with more players than a statement should name.
 */
function odq_month_board_players(OdqDb $db): ?array
{
    $guids = array_map('intval', array_column(odq_try_rows($db, 'SELECT DISTINCT CAST(guid AS INTEGER) AS guid FROM Member WHERE guid IS NOT NULL AND udid IS NOT :check',
        [':check' => OPENDMTQ_CHECK_UDID]) ?? [], 'guid'));
    return $guids && count($guids) <= 5000 ? $guids : NULL;
}

/*
 * The statement of a monthly board for a set of charts ($patterns null: every chart), with :since, :until and :check
 * to bind. Each player's best on each chart that month, each stored score capped (odq_sql_score) so that old forged rows
 * cannot overflow the sum; then those added up per player, and counted. tests/game/protocol.sh checks the plan SQLite
 * makes of it.
 */
function odq_month_board_sql(?array $patterns): string
{
    // The chart filter, from ints only (safe to write into the query).
    $filter = $patterns === NULL ? '' : ' AND l.pattern_id IN (' . implode(',', array_map('intval', $patterns)) . ')';
    return 'SELECT guid, SUM(best) AS score, COUNT(*) AS charts FROM ('
        . 'SELECT l.user_id AS guid, MAX(' . odq_sql_score('l.score') . ') AS best FROM PlayLog l'
        . ' WHERE l.played_at >= :since AND l.played_at < :until'
        // Only players who still have an account, without the server's own check account.
        . ' AND l.user_id IN (SELECT CAST(guid AS INTEGER) FROM Member WHERE udid IS NOT :check)'
        . $filter
        // The bests by name (MySQL, MariaDB and PostgreSQL 14 take no table in FROM without one).
        . ' GROUP BY l.user_id, l.pattern_id) AS b'
        . ' GROUP BY guid ORDER BY score DESC, guid ASC';
}

/* This month's board, as the game's ranking screens show it: from the first of the month at midnight UTC, with no end. */
function odq_board($patterns)
{
    return odq_month_board(odq_db(), odq_month_start(), PHP_INT_MAX, $patterns);
}

/*
 * Name, partner/add-on icons and level of the given players: guid => [name, slot_item1, slot_item2, level].
 * With two Member rows on one guid (a transfer), the row whose id is the guid wins. The level is the player's as the
 * server keeps it (player.php), the start level for a player it has kept nothing of.
 */
function odq_profiles(array $guids)
{
    $guids = array_values(array_unique(array_map('intval', $guids)));
    if (!$guids) {
        return [];
    }
    // Ints only, so they can be written into the query.
    $sql = 'SELECT CAST(m.guid AS INTEGER) AS guid, m.id, m.nickname, m.slot_item1, m.slot_item2, s.exp FROM Member m'
        . ' LEFT JOIN PlayerState s ON s.guid = CAST(m.guid AS INTEGER)'
        . ' WHERE CAST(m.guid AS INTEGER) IN (' . implode(',', $guids) . ')'
        . ' ORDER BY (m.id = CAST(m.guid AS INTEGER)) DESC, m.id ASC';
    $rows = odq_try_rows(odq_db(), $sql);
    // A database from before the players' state was kept (restored, until the next start adds it): without the level.
    if ($rows === null) {
        $rows = odq_try_rows(odq_db(), str_replace([', s.exp', ' LEFT JOIN PlayerState s ON s.guid = CAST(m.guid AS INTEGER)'], [', NULL AS exp', ''], $sql));
    }
    $start = odq_level_exp(odq_game_settings()['start_level']);
    $out = [];
    foreach ($rows ?? [] as $row) {
        $guid = (int)$row['guid'];
        // The first row per guid is the preferred one (see ORDER BY).
        if (isset($out[$guid])) {
            continue;
        }
        // A nickname is blank until the player sets one; the web pages say "Player <n>" then too.
        $name = trim((string)$row['nickname']);
        $level = odq_level_of($row['exp'] === null ? $start : odq_clamp($row['exp'], 0, OPENDMTQ_EXP_MAX));
        $out[$guid] = [$name !== '' ? $name : "Player $guid", (int)$row['slot_item1'], (int)$row['slot_item2'], $level];
    }
    return $out;
}

/*
 * Reply rows for the given board positions (0-based indexes into $board).
 * Shape, as the client reads a ranking's row: (rank, fluctuation, guid, score, slot_item1, slot_item2, lev,
 * display_name); profile_img is the one extra key the official server always sent.
 */
function odq_rows(array $board, array $indexes)
{
    // Names and icons for just these players.
    $profiles = odq_profiles(array_map(fn($i) => $board[$i][0], $indexes));
    $rows = [];
    foreach ($indexes as $i) {
        [$guid, $score] = $board[$i];
        // A player whose Member row vanished meanwhile still gets a name.
        [$name, $slot1, $slot2, $level] = $profiles[$guid] ?? ["Player $guid", 0, 0, odq_level_of(odq_level_exp(odq_game_settings()['start_level']))];
        $rows[] = [
            // Position on the board, 1 for the best.
            'rank' => $i + 1,
            // Rank change since the last ranking: this server keeps no history.
            'fluctuation' => 0,
            'guid' => odq_int32($guid),
            'score' => odq_int32($score),
            'slot_item1' => odq_int32($slot1),
            'slot_item2' => odq_int32($slot2),
            'lev' => $level,
            'display_name' => $name,
            'profile_img' => '',
        ];
    }
    return $rows;
}

/* Board positions $from..$to (1-based ranks, inclusive), at most OPENDMTQ_PAGE_MAX of them. */
function odq_page(array $board, $from, $to)
{
    $from = max(1, $from);
    $to = min(count($board), $to, $from + OPENDMTQ_PAGE_MAX - 1);
    return $to >= $from ? range($from - 1, $to - 1) : [];
}

/* The board position of $guid, or null when that player is not ranked. */
function odq_position(array $board, $guid)
{
    foreach ($board as $i => [$g, $_]) {
        if ($g === $guid) {
            return $i;
        }
    }
    return NULL;
}

/*
 * The charts a song ranking counts ($line 3, 4 or 5), or an empty list for anything else.
 * A song's ranking on a line sums each player's best score on every difficulty of that line.
 */
function odq_song_patterns($songId, $line)
{
    return in_array($line, OPENDMTQ_LINES, true) ? odq_patterns($line, $songId) : [];
}

/*
 * game.getLineTopRankWithLevel [line, fromRank, toRank, guids]: the TOTAL RANKING screen (line 0 for
 * TOTAL, 3/4/5 for its 2/3/4 LINE tabs) and, with guids holding the player's own guid, their own
 * rank (the top bar's RANK and "MY RANK"). The client picks a player's row by guid, so the reply is
 * the asked ranks followed by the asked players' rows that are not among them.
 * Shape, as the client reads it: {ranks: [a ranking's row], rank_day: "YYYYMMDD"}.
 */
function odq_line_top_rank(array $params)
{
    $line = odq_int($params, 0, 0);
    // The day the ranking is for: rankings here are live, so today.
    $reply = ['ranks' => [], 'rank_day' => date('Ymd')];
    try {
        // Line 0 counts every chart; 3, 4 and 5 their line's; any other line nothing.
        $patterns = $line === 0 ? NULL : (in_array($line, OPENDMTQ_LINES, true) ? odq_patterns($line) : []);
        $board = odq_board($patterns);
        // The asked ranks.
        $indexes = odq_page($board, odq_int($params, 1, 1), odq_int($params, 2, 1));
        // Then the asked players (normally the player's own guid), when ranked and not listed yet.
        $guids = (isset($params[3]) && is_array($params[3])) ? $params[3] : [];
        foreach (array_slice($guids, 0, OPENDMTQ_PAGE_MAX) as $guid) {
            $i = is_numeric($guid) ? odq_position($board, (int)$guid) : NULL;
            if ($i !== NULL && !in_array($i, $indexes, true)) {
                $indexes[] = $i;
            }
        }
        $reply['ranks'] = odq_rows($board, $indexes);
    } catch (Throwable $e) {
        // Never break the batch: the player sees an empty ranking instead.
        error_log('opendmtq: getLineTopRankWithLevel: ' . $e->getMessage());
        odq_count_error($e);
    }
    return $reply;
}

/*
 * game.getLineScoreRangeWithLevel [songId, line, fromRank, count]: a song's ranking on one line (the
 * song's RANK screen, the loading screen's top 5, the result screen's RANKINGS). The fourth value
 * is a count, not a last rank (the client sends toRank - fromRank + 1).
 * Shape, as the client reads it: {scores: [a ranking's row]}.
 */
function odq_song_rank_range(array $params)
{
    $reply = ['scores' => []];
    try {
        $board = odq_board(odq_song_patterns(odq_int($params, 0, 0), odq_int($params, 1, 0)));
        $from = odq_int($params, 2, 1);
        $count = max(0, odq_int($params, 3, 0));
        $reply['scores'] = $count > 0 ? odq_rows($board, odq_page($board, $from, $from + $count - 1)) : [];
    } catch (Throwable $e) {
        error_log('opendmtq: getLineScoreRangeWithLevel: ' . $e->getMessage());
        odq_count_error($e);
    }
    return $reply;
}

/*
 * game.getLineScoreMyRankWithLevel [guid, songId, line]: the player's own row in a song's ranking
 * ("MY RANK" on the song's RANK screen); no row when the player is not ranked (OUT OF RANK).
 * Shape, as the client reads it: {scores: [a ranking's row]}.
 */
function odq_song_my_rank(array $params)
{
    $reply = ['scores' => []];
    try {
        $board = odq_board(odq_song_patterns(odq_int($params, 1, 0), odq_int($params, 2, 0)));
        $i = odq_position($board, odq_int($params, 0, -1));
        $reply['scores'] = $i === NULL ? [] : odq_rows($board, [$i]);
    } catch (Throwable $e) {
        error_log('opendmtq: getLineScoreMyRankWithLevel: ' . $e->getMessage());
        odq_count_error($e);
    }
    return $reply;
}

/*
 * game.getLineScoreMyRankWithNext [guid, songId, line]: after a play, the player's row and the row
 * of the player one place above (the result screen shows the points still needed to pass them, and
 * "RANK CHANGED" when the rank improved). The client takes the last row that is not the player's
 * as the one to beat, so the order is: the player above, then the player.
 * Shape, as the client reads it: {scores: [a ranking's row]}.
 */
function odq_song_my_rank_with_next(array $params)
{
    $reply = ['scores' => []];
    try {
        $board = odq_board(odq_song_patterns(odq_int($params, 1, 0), odq_int($params, 2, 0)));
        $i = odq_position($board, odq_int($params, 0, -1));
        // Unranked: no rows. First place: only the player's own.
        $reply['scores'] = $i === NULL ? [] : odq_rows($board, $i > 0 ? [$i - 1, $i] : [$i]);
    } catch (Throwable $e) {
        error_log('opendmtq: getLineScoreMyRankWithNext: ' . $e->getMessage());
        odq_count_error($e);
    }
    return $reply;
}

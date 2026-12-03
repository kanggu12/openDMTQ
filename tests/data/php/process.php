<?php
/*
 * The other processes of the data layer's concurrency tests (guards.php and migrate.php start them): each opens its own
 * handle on the database under test (the same environment) and does one thing, then prints one JSON line of what it did.
 *
 *   deadlock-a / deadlock-b         two transactions taking PlayerState's rows 1 and 2 in opposite orders
 *   heavy                           a transaction holding row 2 (after 20 log rows), then asking for row 1
 *   login N                         N logins under the member guard: the next number from MAX(id) + 1, one Member row each
 *   hold-player G SECONDS           the guard player:G held that long
 *   lone N START FOR                lone INSERTs into PlayLog from START for FOR seconds, as a sign-in's note is
 *   saver N START FOR               saves of player N under its guard (currency + 150 and a log row) for that long
 *   hold-row SECONDS                a transaction holding a lock on PlayerState's row 1 that long (SQLite: the whole file)
 *   migrate-hold SECONDS            the migration lock taken, the migration run, the lock held that long more
 *   migrate                         the migration, as a start runs it: what it found and how long it waited
 *   lock-forever                    the migration lock taken and held until the process is killed
 *   deadlock-swallow                deadlock-b, but its work catches the error of its second UPDATE and goes on to write
 *                                   a row of its own (code that lets a statement fail inside a transaction)
 *   hold-guard NAME SECONDS         the guard NAME held that long
 *   silent PORT SECONDS             a listener on 127.0.0.1:PORT that takes connections and says nothing
 *   cuts PORT SERVER SECONDS        a listener on 127.0.0.1:PORT that passes connections on to the TLS server of the run
 *                                   (mysql, pgsql), but cuts the first one off once its client certificate has come, as
 *                                   a refusal arrives whose alert is lost; mysql-plain: a server without TLS, passing none
 *   local-hours ZONE                in the zone ZONE from the start: local hours of a summer and a winter time, by the
 *                                   layer on the backend and by SQLite's own 'localtime'
 *
 * Usage: php tests/data/php/process.php MODE [ARGS]
 */

require __DIR__ . '/lib.php';
require_once ODQ_REPO . '/server/game/src/data/db.php';
require_once ODQ_REPO . '/server/game/src/data/migrate.php';

$mode = $argv[1] ?? '';
$db = OdqDb::open(odq_test_settings()->forTool(), 'opendmtq-test-process');
$out = ['mode' => $mode];
switch ($mode) {
    case 'deadlock-a':
    case 'deadlock-b':
        // a takes row 1 then row 2; b row 2 then row 1; each waits between so that both hold one.
        $order = $mode === 'deadlock-a' ? [1, 2] : [2, 1];
        $runs = 0;
        $db->write("dead-$mode", function (OdqDb $d) use ($order, &$runs) {
            $runs++;
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = :g', [':g' => $order[0]]);
            usleep(400000);
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = :g', [':g' => $order[1]]);
        });
        $out += ['runs' => $runs, 'retries' => $db->retries];
        break;
    case 'heavy':
        // The heavier of the two (20 log rows first), so that a database rolls back the lone statement it meets.
        $runs = 0;
        $db->write('heavy', function (OdqDb $d) use (&$runs) {
            $runs++;
            for ($i = 0; $i < 20; $i++) {
                $d->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (9, 9, 1, 'A', 1, 0, 1)");
            }
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 2');
            usleep(500000);
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1');
        });
        $out += ['runs' => $runs, 'retries' => $db->retries];
        break;
    case 'login':
        // As the platform's login numbers a new account: under the member guard, the next number is free and is taken.
        $made = [];
        $errors = [];
        for ($i = 0; $i < (int)$argv[2]; $i++) {
            try {
                $made[] = $db->write('member', function (OdqDb $d) {
                    $next = (int)$d->value('SELECT COALESCE(MAX(id), 0) + 1 FROM Member');
                    $d->run("INSERT INTO Member (id, nickname, guid, puid, udid) VALUES (:i, 'NewUser', :g, :g, :u)",
                        [':i' => $next, ':g' => (string)$next, ':u' => 'device-' . bin2hex(random_bytes(6))]);
                    return $next;
                });
            } catch (Throwable $e) {
                $errors[] = substr($e->getMessage(), 0, 160);
            }
        }
        $out += ['made' => $made, 'errors' => $errors, 'retries' => $db->retries];
        break;
    case 'hold-player':
        // One player's guard, held a while: another player's guard must not wait for it.
        $t0 = microtime(true);
        $db->write('player:' . (int)$argv[2], function (OdqDb $d) use ($argv) {
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = :g', [':g' => (int)$argv[2]]);
            usleep((int)((float)$argv[3] * 1e6));
        });
        $out += ['seconds' => microtime(true) - $t0];
        break;
    case 'lone':
    case 'saver':
        [$n, $start, $for] = [(int)$argv[2], (float)$argv[3], (float)$argv[4]];
        while (microtime(true) < $start) {
            usleep(500);
        }
        $ids = [];
        $errors = [];
        while (microtime(true) < $start + $for) {
            try {
                if ($mode === 'lone') {
                    // One lone INSERT: its id is what the writer was told it wrote.
                    $db->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:w, 1, 1, 'A', 1, 0, :t)",
                        [':w' => $n, ':t' => (int)(microtime(true) * 1e6)]);
                    $ids[] = $db->insertId();
                } else {
                    // A save: the player's currency and a log row, under the player's guard.
                    $ids[] = $db->write("player:$n", function (OdqDb $d) use ($n) {
                        $d->run('UPDATE PlayerState SET mpoint = mpoint + 150 WHERE guid = :g', [':g' => $n]);
                        $d->run("INSERT INTO PlayLog (user_id, pattern_id, score, grade, judgement, is_record, played_at) VALUES (:w, 2, 1, 'A', 1, 0, :t)",
                            [':w' => $n, ':t' => (int)(microtime(true) * 1e6)]);
                        return $d->insertId();
                    });
                }
            } catch (Throwable $e) {
                $errors[] = substr($e->getMessage(), 0, 160);
            }
            usleep(3000);
        }
        $out += ['ids' => $ids, 'errors' => $errors, 'retries' => $db->retries];
        break;
    case 'hold-row':
        // Another writer, holding its lock while the test's own write waits for it.
        $db->write('player:1', function (OdqDb $d) use ($argv) {
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1');
            echo "held\n";
            usleep((int)((float)$argv[2] * 1e6));
        });
        break;
    case 'migrate-hold':
        // A start that migrates and keeps the lock a while: a second start waits for it.
        $release = OdqMigrate::lock($db, 30);
        $t0 = microtime(true);
        $report = OdqMigrate::run($db, ['lock' => false, 'step0' => false, 'by' => 'first']);
        echo "migrated\n";
        usleep((int)((float)$argv[2] * 1e6));
        $release();
        $out += ['from' => $report['from'], 'to' => $report['to'], 'held' => microtime(true) - $t0];
        break;
    case 'migrate':
        $report = OdqMigrate::run($db, ['step0' => false, 'wait' => 60, 'by' => 'second']);
        $out += ['from' => $report['from'], 'to' => $report['to'], 'steps' => $report['steps'], 'waited' => $report['waited']];
        break;
    case 'lock-forever':
        // Kept: on SQLite the lock is the open file's, which goes when nothing holds the closure any more.
        $release = OdqMigrate::lock($db, 30);
        echo "locked\n";
        sleep(60);
        break;
    case 'deadlock-swallow':
        // As deadlock-b; the work lets its second statement fail and writes on: the layer must run it again whole.
        $runs = 0;
        $db->write('dead-swallow', function (OdqDb $d) use (&$runs) {
            $runs++;
            $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 2');
            usleep(400000);
            try {
                $d->run('UPDATE PlayerState SET mpoint = mpoint + 1 WHERE guid = 1');
            } catch (OdqDbError $e) {
                // Let go, as code that thinks a failed statement leaves the rest of its transaction as it was.
            }
            $d->run("INSERT INTO GameSetting (name, value) VALUES (:n, '1') ON CONFLICT (name) DO UPDATE SET value = value || '1'", [':n' => 'swallow-mark']);
        });
        $out += ['runs' => $runs, 'retries' => $db->retries];
        break;
    case 'hold-guard':
        $db->write($argv[2], function (OdqDb $d) use ($argv) {
            echo "held\n";
            usleep((int)((float)$argv[3] * 1e6));
        });
        break;
    case 'silent':
        // Takes every connection and answers nothing, for a connect's time limit.
        $server = stream_socket_server('tcp://127.0.0.1:' . (int)$argv[2]);
        echo "listening\n";
        $held = [];
        $until = microtime(true) + (float)$argv[3];
        while (microtime(true) < $until) {
            $c = @stream_socket_accept($server, 0.2);
            if ($c) {
                $held[] = $c;
            }
        }
        break;
    case 'cuts':
        $server = stream_socket_server('tcp://127.0.0.1:' . (int)$argv[2]);
        echo "listening\n";
        // What a client sends before TLS begins: MySQL's question for it, PostgreSQL's.
        $before = $argv[3] === 'pgsql' ? 8 : 36;
        $there = parse_url((string)getenv('OPENDMTQ_TEST_TLS_URL'));
        $taken = 0;
        $until = microtime(true) + (float)$argv[4];
        while (microtime(true) < $until) {
            $c = @stream_socket_accept($server, 0.2);
            if (!$c) {
                continue;
            }
            // Nothing is read ahead: what is left unread makes the close a reset, with nothing said before it.
            stream_set_read_buffer($c, 0);
            if ($argv[3] === 'mysql-plain') {
                // A MySQL server's greeting without TLS among what it can (0x800), and the end for who asks for it.
                $says = "\x0a8.4.0\0" . pack('V', 1) . "abcdefgh\0" . pack('v', 0xa20f) . "\x2d" . pack('v', 2) . pack('v', 0x2a)
                    . "\x15" . str_repeat("\0", 10) . "ijklmnopqrst\0mysql_native_password\0";
                fwrite($c, substr(pack('V', strlen($says)), 0, 3) . "\0" . $says);
                fread($c, $before);
                fclose($c);
                continue;
            }
            $first = $taken++ === 0;
            $up = stream_socket_client("tcp://$there[host]:$there[port]", $no, $why, 5);
            stream_set_read_buffer($up, 0);
            $sent = 0;
            $answered = false;
            while (true) {
                $r = [$c, $up];
                $w = $e = null;
                if (!stream_select($r, $w, $e, 5)) {
                    break;
                }
                if (in_array($up, $r, true)) {
                    $bytes = (string)fread($up, 65536);
                    if ($bytes === '') {
                        break;
                    }
                    fwrite($c, $bytes);
                    // The server's side of the handshake, with its question for a certificate.
                    $answered = $answered || $sent > $before;
                } elseif ($first && $answered) {
                    // The certificate has come: the first connection is cut here, its answer never sent.
                    break;
                } else {
                    $bytes = (string)fread($c, 65536);
                    if ($bytes === '') {
                        break;
                    }
                    fwrite($up, $bytes);
                    $sent += strlen($bytes);
                }
            }
            fclose($c);
            fclose($up);
        }
        break;
    case 'local-hours':
        // The zone before anything reads the clock (SQLite's localtime reads TZ once, the layer at its connect).
        date_default_timezone_set($argv[2]);
        putenv('TZ=' . $argv[2]);
        $lite = OdqDb::open(OdqDbSettings::parse(['DATABASE_URL' => 'sqlite:' . sys_get_temp_dir() . '/odq-zone-' . getmypid() . '.db3'])->forTool());
        $lite->native('CREATE TABLE IF NOT EXISTS PlayLog (user_id INTEGER, played_at INTEGER)');
        $out['layer'] = [];
        $out['sqlite'] = [];
        // 2026-07-01 12:30 UTC (summer) and 2026-11-24 12:30 UTC (winter), and just before a summer midnight there.
        foreach ([1782909000, 1795437000, 1782858600] as $t) {
            $out['layer'][] = $db->value('SELECT ' . $db->localDay(':t') . ' || \' \' || ' . $db->localHour(':t') . ' AS v', [':t' => $t]);
            $out['sqlite'][] = $lite->value('SELECT ' . $lite->localDay(':t') . " || ' ' || " . $lite->localHour(':t') . ' AS v', [':t' => $t]);
        }
        @unlink(sys_get_temp_dir() . '/odq-zone-' . getmypid() . '.db3');
        break;
    default:
        fwrite(STDERR, "process.php: no mode $mode\n");
        exit(2);
}
echo json_encode($out), "\n";

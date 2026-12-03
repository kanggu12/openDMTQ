<?php
/*
 * The server's logs for a log collector: LOG_FORMAT (text, json) and LOG_LEVEL (info, debug, warning) as
 * the environment sets them or, where it sets none, as the admin pages keep them (ServerState: name = the setting's key,
 * value = its JSON text). Apache's logging is written from them into logs.conf in the run folder, which opendmtq.conf
 * includes:
 *
 *   - text, the logs as they always were: the requests in Apache's combined format on standard output, Apache's own
 *     lines and PHP's (its error_log is standard error) on standard error;
 *   - json: both piped through this file, which writes each line as one JSON object on standard output (time, level,
 *     part, logger, message, and a request's address, method, path, query, status, bytes, referrer, agent and
 *     milliseconds), as the admin service's own lines are written then.
 *
 * LOG_LEVEL: info is the server as it always was (Apache at warn, PHP's every line, the requests but the health checks'
 * and the live view's); debug says everything (Apache at info, every request); warning only the problems (Apache at warn,
 * PHP's warnings and errors and the server's own lines, the requests answered 500 and above).
 *
 * The start writes logs.conf before Apache starts (--conf); a watcher of its own reads the settings again every ten
 * seconds (--watch) and, when they changed, writes the file again and has Apache restart gracefully (the requests under
 * way finish; nothing else stops), so that a change on the admin pages holds within ten seconds. A database that does
 * not answer changes nothing. An asset replica reads the environment alone (it has no database).
 *
 *   php logs.php --conf FILE     the configuration of the settings now, into FILE
 *   php logs.php --watch FILE    the same every ten seconds, Apache restarted gracefully when it changed
 *   php logs.php --access        Apache's request log (LogFormat opendmtq-json) on standard input, as JSON lines
 *   php logs.php --error         Apache's error log (with PHP's own lines in it) on standard input, as JSON lines
 *   php logs.php --lines LEVEL   the start's own lines on standard input, as JSON lines at LEVEL: entrypoint.sh's, when
 *                                the environment asks for JSON (the pages' setting is in the database, which the start
 *                                prepares first: it holds from Apache's start on)
 *   php logs.php --settings      LOG_FORMAT and LOG_LEVEL now, as "json info" (--strict: exit 3 when the database did not
 *                                answer): a host install's start and watch (host/opendmtq_host/apache.py)
 *   --to FILE [--files N --bytes N]   a host install's files instead of standard output: --access writes its JSON lines
 *                                into FILE (access.jsonl, beside the access.log the admin pages read); --error writes
 *                                each line as it came into FILE (server.log, as before) and its JSON into server.jsonl;
 *                                each a circle of N files of N bytes, as the host install's other logs
 */

require_once __DIR__ . '/db.php';
require_once __DIR__ . '/metrics.php';

final class OdqLogs
{
    // The settings, each with its choices; the first is the default (server/schema/settings.json says the same).
    public const CHOICES = ['LOG_FORMAT' => ['text', 'json'], 'LOG_LEVEL' => ['info', 'debug', 'warning']];
    // How often the watcher reads the settings again, in seconds (what the admin pages' change waits at most).
    public const WATCH_EVERY = 10;
    // How long a PHP message's later lines (a stack trace) are waited for before it is written, in seconds.
    public const LINES_WAIT = 0.05;
    // Where Apache's own processes write: this file run by PHP's command line.
    private const PHP = '/usr/local/bin/php';
    // Apache's graceful restart (SIGUSR1 on Linux: the pcntl extension that names it is not in the image).
    private const GRACEFUL = 10;
    // PHP's levels below a warning (notices, deprecations): out of the log at LOG_LEVEL=warning.
    private const QUIET_PHP = E_ALL & ~(E_NOTICE | E_USER_NOTICE | E_DEPRECATED | E_USER_DEPRECATED);

    /*
     * LOG_FORMAT and LOG_LEVEL now: ['format' => ..., 'level' => ...]. The environment first (Compose's and the chart's,
     * an empty one being none), then the database where the admin pages keep them, then the defaults. null when the
     * database was needed and did not answer ($strict: the watcher keeps what it has then; the start takes the defaults).
     */
    public static function settings(bool $strict = false): ?array
    {
        $out = [];
        $wanted = [];
        foreach (self::CHOICES as $key => $choices) {
            $v = self::env($key);
            if ($v !== null && in_array($v, $choices, true)) {
                $out[$key] = $v;
            } else {
                $wanted[] = $key;
            }
        }
        // An asset replica has no database: its environment or the defaults.
        if ($wanted && self::part() !== 'assets') {
            $db = null;
            try {
                $settings = OdqDbSettings::current();
                // A SQLite file that is not there yet (a host install's first start reads this before the database is
                // made) keeps nothing, and is not made here.
                if ($settings->driver !== 'sqlite' || is_file($settings->path)) {
                    $db = OdqDb::open($settings->forTool(), 'opendmtq-logs');
                    foreach ($db->rows("SELECT name, value FROM ServerState WHERE name IN ('LOG_FORMAT', 'LOG_LEVEL')") as $row) {
                        $kept = json_decode((string)$row['value'], true);
                        $key = (string)$row['name'];
                        if (in_array($key, $wanted, true) && is_string($kept) && in_array(strtolower($kept), self::CHOICES[$key], true)) {
                            $out[$key] = strtolower($kept);
                        }
                    }
                }
            } catch (Throwable $e) {
                // Not answering (or not prepared yet): the watcher waits for the next look, the start takes the defaults.
                if ($strict) {
                    return null;
                }
            } finally {
                if ($db !== null) {
                    $db->close();
                }
            }
        }
        // What is still unset: the default, the first of its choices.
        foreach (self::CHOICES as $key => $choices) {
            $out[$key] = $out[$key] ?? $choices[0];
        }
        return ['format' => $out['LOG_FORMAT'], 'level' => $out['LOG_LEVEL']];
    }

    /* A setting of the environment in small letters, or null when it is unset or empty (Compose passes an empty one). */
    private static function env(string $name): ?string
    {
        $v = getenv($name, true);
        if ($v === false) {
            $v = getenv($name);
        }
        $v = $v === false ? '' : strtolower(trim($v));
        return $v === '' ? null : $v;
    }

    /* The server's part this Apache serves (ROLE, as entrypoint.sh reads it): all for every part in one. */
    public static function part(): string
    {
        $role = self::env('ROLE') ?? 'all';
        return in_array($role, ['game', 'site', 'live', 'assets'], true) ? $role : 'all';
    }

    /* Whether every setting comes from the environment: nothing the pages change can then change the logs. */
    public static function fixed(): bool
    {
        foreach (self::CHOICES as $key => $choices) {
            $v = self::env($key);
            if ($v === null || !in_array($v, $choices, true)) {
                return false;
            }
        }
        return true;
    }

    /*
     * Apache's logging for $format and $level (logs.conf): the error log, its level and PHP's, the request log. $stderr is
     * where text's error lines go (the container's standard error, which entrypoint.sh keeps open as descriptor 3 for
     * Apache: its own descriptor 2 becomes the error log, so that a change back from json still finds the container's).
     */
    public static function conf(string $format, string $level, string $stderr = '/proc/self/fd/3'): string
    {
        $self = __FILE__;
        $lines = ["# Written by game/src/data/logs.php from LOG_FORMAT=$format and LOG_LEVEL=$level (the environment, else the admin",
                  '# pages\' own), at the start and when they change; read again at a graceful restart.'];
        // What Apache says: as always (warn) but with debug, which says its informative lines too.
        $lines[] = 'LogLevel ' . ($level === 'debug' ? 'info' : 'warn');
        // PHP's notices and deprecations: out when only the problems are wanted.
        if ($level === 'warning') {
            $lines[] = 'php_admin_value error_reporting ' . self::QUIET_PHP;
        }
        // The requests: info keeps what the log always left out (text: the live view's polls; json: those and the
        // health checks, as the admin pages' copy of the log), debug keeps every one, warning those answered 500 and
        // above. None of them has a request whose address holds a sign-in's one-time code (unlogged, opendmtq.conf).
        $which = match ($level) {
            'debug' => ' env=!unlogged',
            'warning' => ' "expr=%{REQUEST_STATUS} >= 500 && -z reqenv(\'unlogged\')"',
            default => $format === 'json' ? ' env=!nolog' : ' env=!liveview',
        };
        if ($format === 'json') {
            $lines[] = 'ErrorLog "|' . self::PHP . " $self --error\"";
            // Each field Apache escapes (\" \\ \xhh) is read back to its bytes by the reader; the line's own tabs are
            // escaped by Apache too (\t), so a tab only ever parts two fields.
            $lines[] = 'LogFormat "%{msec}t\t%a\t%>s\t%B\t%D\t%{Content-Type}o\t%r\t%{Referer}i\t%{User-Agent}i" opendmtq-json';
            $lines[] = 'CustomLog "|' . self::PHP . " $self --access\" opendmtq-json$which";
        } else {
            $lines[] = "ErrorLog $stderr";
            $lines[] = "CustomLog /proc/self/fd/1 combined$which";
        }
        return implode("\n", $lines) . "\n";
    }

    /* The configuration of the settings now into $file (written beside it, then put in place in one step). */
    public static function write(string $file, ?array $now = null): string
    {
        $now = $now ?? self::settings();
        $text = self::conf($now['format'], $now['level']);
        $part = $file . '.part';
        file_put_contents($part, $text);
        rename($part, $file);
        return $text;
    }

    /* The watcher: every WATCH_EVERY seconds the settings again; a change written, Apache restarted gracefully. */
    public static function watch(string $file): void
    {
        // Nothing the pages change can change logs the environment fixes whole, nor an asset replica's (it reads the
        // environment alone): no need to look.
        if (self::fixed() || self::part() === 'assets') {
            return;
        }
        while (true) {
            sleep(self::WATCH_EVERY);
            $now = self::settings(true);
            // A database that did not answer changes nothing.
            if ($now === null) {
                continue;
            }
            $text = self::conf($now['format'], $now['level']);
            if ($text === @file_get_contents($file)) {
                continue;
            }
            self::write($file, $now);
            self::graceful();
        }
    }

    /* Apache's graceful restart: its parent, as its pid file names it (the image's APACHE_PID_FILE), told to read its
       configuration again. */
    public static function graceful(): bool
    {
        $file = getenv('APACHE_PID_FILE');
        $pid = (int)trim((string)@file_get_contents($file === false || $file === '' ? '/var/opendmtq/run/apache2.pid' : $file));
        return $pid > 0 && posix_kill($pid, self::GRACEFUL);
    }

    // ---------------------------------------------------------------------------------------------- the JSON lines

    /* A moment as the admin service's JSON lines write theirs: ISO 8601 in UTC, to the millisecond. */
    public static function time(float $at): string
    {
        $seconds = (int)floor($at);
        return gmdate('Y-m-d\TH:i:s', $seconds) . sprintf('.%03d+00:00', min(999, (int)round(($at - $seconds) * 1000)));
    }

    /* One record as a line of JSON: a text that is not UTF-8 is written with U+FFFD for each bad byte. */
    public static function json(array $record): string
    {
        return json_encode($record, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE) . "\n";
    }

    /* A field as Apache wrote it into a log (\" \\ \n \r \t \b \v \xhh) read back to its bytes. */
    public static function unescape(string $text): string
    {
        return preg_replace_callback('/\\\\(x[0-9a-fA-F]{2}|[\\\\"nrtbv])/', function (array $m): string {
            if ($m[1][0] === 'x') {
                return chr((int)hexdec(substr($m[1], 1)));
            }
            return ['\\' => '\\', '"' => '"', 'n' => "\n", 'r' => "\r", 't' => "\t", 'b' => "\x08", 'v' => "\x0b"][$m[1]];
        }, $text);
    }

    /*
     * One request of the log (LogFormat opendmtq-json: time in ms, address, status, bytes, microseconds, the answer's
     * type, the request's line, referrer, agent) as its record, or null for a line of another form. Its part and route as
     * the server's figures name them.
     */
    public static function request(string $line): ?array
    {
        $f = explode("\t", rtrim($line, "\r\n"));
        if (count($f) !== 9 || !ctype_digit($f[0]) || !preg_match('/^[1-5][0-9][0-9]$/', $f[2])) {
            return null;
        }
        [$ms, $address, $status, $bytes, $us, $type, $requestLine, $referrer, $agent] = $f;
        // The request's line: its method, its target as it was sent (path and query) and its protocol.
        $words = explode(' ', self::unescape($requestLine));
        $method = $words[0] ?? '';
        $target = $words[1] ?? '';
        [$path, $query] = array_pad(explode('?', $target, 2), 2, '');
        [$part, $route] = OdqMetrics::classify($path, $type === '-' ? '' : $type);
        $code = (int)$status;
        return [
            'time' => self::time(((int)$ms) / 1000), 'level' => $code >= 500 ? 'error' : 'info', 'part' => $part,
            'logger' => 'access', 'message' => trim("$method $path $code"), 'address' => $address, 'method' => $method,
            'path' => $path, 'query' => $query, 'status' => $code, 'bytes' => (int)$bytes,
            // A header the request did not carry is "-" in Apache's log.
            'referrer' => $referrer === '-' ? null : self::unescape($referrer),
            'agent' => $agent === '-' ? null : self::unescape($agent),
            'milliseconds' => round(((int)$us) / 1000, 3), 'route' => $route,
        ];
    }

    /*
     * One line of Apache's error log as its record: Apache's own ("[time] [module:level] [pid N:tid M] [client a:p]
     * message", the message escaped by Apache), PHP's ("[26-Nov-2026 08:00:00 UTC] message", as PHP's error_log writes to
     * standard error), or any other line as it is. ['record', 'php'] (a PHP message may go on in the lines after it).
     */
    public static function errorLine(string $line, float $at, string $part): array
    {
        $line = rtrim($line, "\r\n");
        if (preg_match('/^\[[^\]]*\] \[([^:\]]*):([a-z0-9]+)\] \[pid [0-9]+(?::tid [0-9]+)?\] (.*)$/s', $line, $m)) {
            // Apache's default form: the time, the module and level, the process, then what it names of the request
            // ("(111)Connection refused: " for a system error, "[client a:p] " for a request's) and the message.
            $rest = $m[3];
            $address = null;
            if (preg_match('/^((?:[^\[]*?: )?)\[client ([^\]]+)\] (.*)$/s', $rest, $c)) {
                $rest = $c[1] . $c[3];
                // The client's address without its port.
                $address = preg_replace('/:[0-9]+$/', '', $c[2]);
            }
            $message = self::unescape($rest);
            $record = ['time' => self::time($at), 'level' => self::apacheLevel($m[2]), 'part' => $part,
                       'logger' => $m[1] === '' ? 'apache' : 'apache.' . $m[1], 'message' => $message];
            // PHP's own lines where its messages go to Apache's error log (a host install, which sets no error_log):
            // PHP's, with PHP's level, as the image's are.
            if ($m[1] === 'php') {
                $record['logger'] = 'php';
                $record['level'] = $m[2] === 'error' ? 'error' : self::phpLevel($message);
            }
            if ($address !== null) {
                $record['address'] = $address;
            }
            return [$record, false];
        }
        if (preg_match('/^\[[0-9]{2}-[A-Za-z]{3}-[0-9]{4} [0-9:]{8} [^\]]+\] (.*)$/s', $line, $m)) {
            return [['time' => self::time($at), 'level' => self::phpLevel($m[1]), 'part' => $part, 'logger' => 'php',
                     'message' => $m[1]], true];
        }
        return [['time' => self::time($at), 'level' => 'info', 'part' => $part, 'logger' => 'stderr', 'message' => $line], false];
    }

    /* Apache's level in the names of the admin service's lines. */
    private static function apacheLevel(string $level): string
    {
        return match (true) {
            in_array($level, ['emerg', 'alert', 'crit', 'error'], true) => 'error',
            $level === 'warn' => 'warning',
            in_array($level, ['notice', 'info'], true) => 'info',
            default => 'debug',
        };
    }

    /* A PHP line's level: its own word for it, the server's own lines (opendmtq: ...) being its problems. */
    private static function phpLevel(string $message): string
    {
        return match (true) {
            (bool)preg_match('/^PHP (Fatal|Parse|Core|Compile|Recoverable fatal) error\b/', $message) => 'error',
            str_starts_with($message, 'PHP Warning') || str_starts_with($message, 'opendmtq: ') => 'warning',
            default => 'info',
        };
    }

    /* The start's own lines (entrypoint.sh's, the database's preparation) from $in to $out as JSON lines at $level. */
    public static function readLines($in, $out, string $level, string $part): void
    {
        $level = in_array($level, ['debug', 'info', 'warning', 'error'], true) ? $level : 'info';
        while (($line = fgets($in)) !== false) {
            $line = rtrim($line, "\r\n");
            if ($line !== '') {
                fwrite($out, self::json(['time' => self::time(microtime(true)), 'level' => $level, 'part' => $part,
                                         'logger' => 'start', 'message' => $line]));
            }
        }
    }

    /* Text to where a log goes: a stream (standard output in the image) or a circle of files (a host install's). */
    private static function put($out, string $text): void
    {
        if ($out instanceof OdqLogCircle) {
            $out->write($text);
        } else {
            fwrite($out, $text);
        }
    }

    /* The request log from $in to $out as JSON lines, until Apache closes it. */
    public static function readAccess($in, $out): void
    {
        while (($line = fgets($in)) !== false) {
            $record = self::request($line);
            if ($record !== null) {
                self::put($out, self::json($record));
            }
        }
    }

    /*
     * The error log from $in to $out as JSON lines, until Apache closes it. A PHP message's later lines (a stack trace:
     * lines that start with no "[") join it, which is written once the next line starts something else or none came
     * within LINES_WAIT. $plain, when given, also takes each line as it came (a host install's server.log, which people
     * read beside the JSON lines).
     */
    public static function readErrors($in, $out, string $part, $plain = null): void
    {
        $held = null;
        while (true) {
            if ($held !== null) {
                $r = [$in];
                $w = $e = null;
                // Nothing more within the wait: the message is whole.
                if (@stream_select($r, $w, $e, 0, (int)(self::LINES_WAIT * 1e6)) === 0) {
                    self::put($out, self::json($held));
                    $held = null;
                    continue;
                }
            }
            $line = fgets($in);
            if ($line === false) {
                break;
            }
            if ($plain !== null) {
                self::put($plain, $line);
            }
            if ($held !== null && $line !== '' && $line[0] !== '[') {
                $held['message'] .= "\n" . rtrim($line, "\r\n");
                continue;
            }
            if ($held !== null) {
                self::put($out, self::json($held));
                $held = null;
            }
            [$record, $php] = self::errorLine($line, microtime(true), $part);
            if ($php) {
                $held = $record;
            } else {
                self::put($out, self::json($record));
            }
        }
        if ($held !== null) {
            self::put($out, self::json($held));
        }
    }
}

/*
 * A log written into a circle of a few files of a set size, as rotatelogs -n and the host install's logpipe.py write
 * theirs (FILE, then FILE.1, then FILE.2, then FILE again): a host install's logs beside its other ones, which no program
 * but this one writes. Each line at once: the admin pages and a collector read the newest lines as they come.
 */
final class OdqLogCircle
{
    private array $names;
    private int $at;
    private int $limit;
    private int $size = 0;
    /** @var resource|null */
    private $out = null;

    public function __construct(string $path, int $count, int $limit)
    {
        $count = max(1, $count);
        $this->limit = max(1024, $limit);
        $this->names = [$path];
        for ($i = 1; $i < $count; $i++) {
            $this->names[] = "$path.$i";
        }
        @mkdir(dirname($path), 0777, true);
        // Where to go on: the file of the circle written last, or the first when there is none yet.
        $this->at = 0;
        $newest = -1;
        foreach ($this->names as $i => $name) {
            $t = @filemtime($name);
            if ($t !== false && $t > $newest) {
                [$newest, $this->at] = [$t, $i];
            }
        }
        $this->open('ab');
    }

    private function open(string $mode): void
    {
        $this->out = @fopen($this->names[$this->at], $mode) ?: null;
        $this->size = $this->out === null ? 0 : (int)(@fstat($this->out)['size'] ?? 0);
    }

    /* One line (or a few): into the next file of the circle, emptied, once this one is full (a line longer than the limit
       still fits). */
    public function write(string $text): void
    {
        if ($this->size > 0 && $this->size + strlen($text) > $this->limit) {
            if ($this->out !== null) {
                fclose($this->out);
            }
            $this->at = ($this->at + 1) % count($this->names);
            $this->open('wb');
        }
        if ($this->out !== null) {
            fwrite($this->out, $text);
            fflush($this->out);
            $this->size += strlen($text);
        }
    }
}

// Run by the start (--conf FILE, --watch FILE) and by Apache as its piped logs (--access, --error).
if (PHP_SAPI === 'cli' && realpath((string)($_SERVER['argv'][0] ?? '')) === __FILE__) {
    $args = $_SERVER['argv'];
    $at = static fn(string $flag): ?string => ($i = array_search($flag, $args, true)) !== false ? ($args[$i + 1] ?? null) : null;
    if (($file = $at('--conf')) !== null) {
        OdqLogs::write($file);
    } elseif (($file = $at('--watch')) !== null) {
        OdqLogs::watch($file);
    } elseif (in_array('--settings', $args, true)) {
        // LOG_FORMAT and LOG_LEVEL as the server's parts take them, for a host install's start and its watch: "json info".
        // --strict: exit 3 when the database was needed and did not answer (the watch then keeps what it has).
        $now = OdqLogs::settings(in_array('--strict', $args, true));
        if ($now === null) {
            exit(3);
        }
        echo $now['format'], ' ', $now['level'], "\n";
    } elseif (in_array('--access', $args, true) || in_array('--error', $args, true)) {
        // --to FILE: a host install's circle of files (FILE and FILE.1, .2: --files of --bytes each); else standard output.
        $to = $at('--to');
        $files = (int)($at('--files') ?? 3);
        $bytes = (int)($at('--bytes') ?? 10485760);
        if (in_array('--access', $args, true)) {
            OdqLogs::readAccess(STDIN, $to === null ? STDOUT : new OdqLogCircle($to, $files, $bytes));
        } elseif ($to === null) {
            OdqLogs::readErrors(STDIN, STDOUT, OdqLogs::part());
        } else {
            // The lines as they came into FILE, as before; their JSON beside it, in FILE with .jsonl for its extension.
            $json = preg_replace('/\.[A-Za-z0-9]+$/', '', $to) . '.jsonl';
            OdqLogs::readErrors(STDIN, new OdqLogCircle($json, $files, $bytes), OdqLogs::part(), new OdqLogCircle($to, $files, $bytes));
        }
    } elseif (($level = $at('--lines')) !== null) {
        OdqLogs::readLines(STDIN, STDOUT, $level, OdqLogs::part());
    } else {
        fwrite(STDERR, "usage: php logs.php --conf FILE | --watch FILE | --settings [--strict] | --access [--to FILE] |"
            . " --error [--to FILE] | --lines LEVEL\n");
        exit(2);
    }
}

<?php
/*
 * Locks, quests and mails for the site's tests, put in place of those that are there, over whatever songs and players the
 * server has (tests/ui/seed.php's, or the made-up ones of the docs' pictures). One moment at a time:
 *
 *   nothing   a server whose owner uses none of it
 *   some      a bit of everything, as a server has it after a few weeks
 *   locks     the locks of "some" alone: no quest, no mail
 *   mails     the mails of "some" alone
 *   plenty    nearly every song closed, forty quests, sixty mails, the longest words there may be
 *   gone      what is asked for and given is no longer on the server: a removed song, a deleted quest
 *   done      "some" with its quests finished and its mails opened
 *
 * Usage: docker exec -i <server container> php -- <moment> [player, 1 without] < goals.php
 * The player's level and points are set too: level 26 with 3,200 MAX POINT, so that some of it is near and some far.
 */

require_once '/opt/opendmtq/game/src/goals.php';

// The server's clock, as the pages have it.
date_default_timezone_set(getenv('TZ') ?: 'Asia/Seoul');
$moment = $argv[1] ?? 'some';
$me = (int)($argv[2] ?? 1);
// Now, or the one moment several databases are filled at (tests/site/pages.sh).
$now = (int)(getenv('OPENDMTQ_SITE_NOW') ?: time());
// The songs in their numbers' order, each with its charts in theirs: $song(0) is the first song's number, $chart(0, 2) its third chart's.
$index = odq_song_index();
$songs = array_keys($index['titles']);
sort($songs);
$charts = [];
foreach ($index['charts'] as $number => $of) {
    $charts[$of[0]][] = $number;
}
$song = static fn (int $n): int => $songs[$n % count($songs)];
$chart = static fn (int $n, int $m): int => $charts[$song($n)][$m % count($charts[$song($n)])];
// A day from today on (back, below zero), at an hour of the server's clock.
$day = static fn (int $days, int $hour = 0, int $minute = 0): int => mktime($hour, $minute, 0, (int)date('n'), (int)date('j') + $days, (int)date('Y'));
$both = static fn (string $ko, string $en): array => ['ko' => $ko, 'en' => $en];
// Items the client's tables have a name for, whatever they are: the last of each kind first, so that a few are of every kind.
$items = [];
$gear = array_map(static fn (array $list): array => array_reverse(array_column($list, 0)), odq_catalog()['gear'] ?? []);
for ($n = 0; $n < 20; $n++) {
    foreach ($gear as $list) {
        $items = isset($list[$n]) ? [...$items, $list[$n]] : $items;
    }
}
$item = static fn (int $n): int => (int)($items[$n % max(1, count($items))] ?? 30001);

$rows = ['Quest' => [], 'PlayerQuest' => [], 'Mail' => [], 'PlayerMail' => [], 'PlayLock' => [], 'PlayerOpen' => [], 'ChartPrice' => [], 'GameSetting' => [], 'MailPicture' => []];
$lock = static function (string $kind, int $target, array $rules, array $more = []) use (&$rows, $day): void {
    $rows['PlayLock']["$kind:$target"] = $more + ['kind' => $kind, 'target' => $target, 'mode' => 'any', 'rules' => $rules, 'keep_played' => 0, 'from_at' => null, 'until_at' => null,
                                                  'changed_at' => $day(-5), 'changed_by' => 'admin'];
};
$open = static function (string $kind, int $target, string $how, string $state = 'open', int $days = -2) use (&$rows, $me, $day): void {
    $rows['PlayerOpen'][] = ['guid' => $me, 'kind' => $kind, 'target' => $target, 'state' => $state, 'how' => $how, 'at' => $day($days, 20, 14)];
};
$quest = static function (int $id, string $place, int $pos, ?array $name, array $goals, array $gifts, array $more = []) use (&$rows, $day): void {
    $rows['Quest'][$id] = $more + ['id' => $id, 'place' => $place, 'pos' => $pos, 'set_key' => '', 'is_on' => 1, 'words' => $name === null ? [] : ['name' => $name], 'goals' => $goals, 'gifts' => $gifts,
                                   'who' => 'all', 'since_guid' => 0, 'players' => [], 'level' => null, 'from_at' => null, 'until_at' => null, 'made_at' => $day(-20), 'changed_at' => $day(-20)];
};
$mail = static function (int $id, int $at, array $line, array $text, array $gift = [], array $more = []) use (&$rows, $now): void {
    $rows['Mail'][$id] = $more + ['id' => $id, 'set_key' => '', 'words' => ['line' => $line, 'text' => $text], 'gift' => $gift, 'who' => 'all', 'since_guid' => 0, 'players' => [], 'notice' => 0,
                                  'show_at' => $at, 'until_at' => $at + 14 * 86400, 'made_at' => min($at, $now), 'made_by' => 'admin', 'withdrawn_at' => null];
};
$opened = static function (int $id, int $at, string $how = 'game') use (&$rows, $me): void {
    $rows['PlayerMail'][] = ['guid' => $me, 'mail_id' => $id, 'opened_at' => $at, 'how' => $how];
};
// A mail's picture, drawn here: a winter night over hills, with its lights and snow. A PNG, as this PHP has no library for pictures.
$picture = static function (int $id, int $w, int $h) use (&$rows): void {
    $lines = '';
    for ($y = 0; $y < $h; $y++) {
        $lines .= "\0";
        for ($x = 0; $x < $w; $x++) {
            [$u, $v] = [$x / $w, $y / $h];
            // The sky, its light in a band across it, the moon.
            $band = exp(-(($v - 0.34 - 0.11 * sin($u * 7 + 0.6) - 0.04 * sin($u * 17)) ** 2) / 0.011) * (0.8 + 0.2 * sin($u * 46 + 3 * sin($u * 9)));
            $moon = hypot(($u - 0.81) * $w / $h, $v - 0.24);
            $c = [12 + 22 * $v + 46 * $band, 20 + 34 * $v + 176 * $band, 52 + 58 * $v + 120 * $band];
            $c = $moon < 0.085 ? [244, 240, 222] : array_map(static fn (float $one): float => $one + 60 * exp(-$moon * 9), $c);
            // Two hills, the near one under snow.
            if ($v > 0.7 + 0.07 * sin($u * 5 + 1) + 0.02 * sin($u * 19)) {
                $c = [26, 40, 74];
            }
            if ($v > ($near = 0.83 + 0.06 * sin($u * 4 + 3.4))) {
                $c = [172 + 60 * ($v - $near), 192 + 60 * ($v - $near), 226];
            }
            // Snow: one flake in some of the squares of a grid, each at a place of its own.
            [$gx, $gy] = [intdiv($x, 26), intdiv($y, 26)];
            $seed = crc32("$gx.$gy");
            if ($seed % 3 === 0 && hypot($x - $gx * 26 - 4 - ($seed >> 4) % 18, $y - $gy * 26 - 4 - ($seed >> 9) % 18) < 1.1 + ($seed >> 14) % 3 * 0.6) {
                $c = [232, 240, 252];
            }
            $lines .= chr((int)max(0, min(255, $c[0]))) . chr((int)max(0, min(255, $c[1]))) . chr((int)max(0, min(255, $c[2])));
        }
    }
    $part = static fn (string $name, string $data): string => pack('N', strlen($data)) . $name . $data . pack('N', crc32($name . $data));
    $file = "\x89PNG\r\n\x1a\n" . $part('IHDR', pack('NNCCCCC', $w, $h, 8, 2, 0, 0, 0)) . $part('IDAT', gzcompress($lines, 6)) . $part('IEND', '');
    $rows['MailPicture'][] = ['mail_id' => $id, 'type' => 'image/png', 'width' => $w, 'height' => $h, 'digest' => substr(hash('sha256', $file), 0, 16), 'data' => base64_encode($file)];
};
$state = static function (int $id, int $round, array $counts, ?int $done) use (&$rows, $me, $now): void {
    $rows['PlayerQuest'][] = ['guid' => $me, 'quest_id' => $id, 'round' => $round, 'counts' => $counts, 'done_at' => $done, 'changed_at' => $done ?? $now];
};
$gift = static fn (string $type, int $value): array => ['type' => $type, 'value' => $value];
$book = odq_goal_book();
$week = odq_round(['each' => 'week'] + $book['places']['weekly'], $now)['id'];
$today = odq_round(['each' => 'day'] + $book['places']['game'], $now)['id'];

$make_locks = static function () use ($lock, $open, $me, $song, $chart, $item, $day, &$rows): void {
    foreach ([2, 6, 11] as $n) {
        $lock('song', $song($n), [['type' => 'level', 'value' => 30]]);
    }
    foreach ([1, 8, 13, 14] as $n) {
        $lock('song', $song($n), [['type' => 'max', 'value' => 5000]]);
    }
    // One they have the points for, and one they paid.
    $lock('song', $song(20), [['type' => 'max', 'value' => 3000]]);
    $open('song', $song(13), 'paid');
    // Closed for this player by an admin's hand, without a lock.
    $rows['PlayerOpen'][] = ['guid' => $me, 'kind' => 'song', 'target' => $song(19), 'state' => '', 'how' => '', 'hand' => 'closed', 'at' => $day(-1, 19)];
    $lock('song', $song(17), [['type' => 'date', 'value' => $day(20, 18)]]);
    $lock('song', $song(4), [['type' => 'record', 'what' => 'grade', 'value' => 'S', 'signature' => 3, 'count' => 25], ['type' => 'level', 'value' => 50], ['type' => 'q', 'value' => 60]]);
    $lock('song', $song(9), [['type' => 'record', 'what' => 'all_combo', 'song' => $song(0)], ['type' => 'plays', 'value' => 300]], ['mode' => 'all']);
    $lock('song', $song(10), [['type' => 'quest', 'value' => 60]]);
    $lock('song', $song(22), [['type' => 'nobody']], ['until_at' => $day(9, 12)]);
    // Charts: one closed by what is done on another of its song, one by the level; and what a play costs.
    $lock('chart', $chart(0, 2), [['type' => 'record', 'what' => 'score', 'value' => 900000, 'song' => $song(0), 'signature' => 2]]);
    $lock('chart', $chart(0, 5), [['type' => 'level', 'value' => 50]]);
    $lock('chart', $chart(3, 2), [['type' => 'level', 'value' => 40]]);
    foreach ([[0, 1, 200], [0, 3, 500], [3, 1, 200]] as [$n, $m, $point]) {
        $rows['ChartPrice'][] = ['pattern_id' => $chart($n, $m), 'point' => $point, 'changed_at' => $day(-5), 'changed_by' => 'admin'];
    }
    foreach ([[0, [['type' => 'level', 'value' => 50]]], [1, [['type' => 'achievement', 'value' => 14]]], [2, [['type' => 'quest', 'value' => 60]]], [3, [['type' => 'given']]]] as [$n, $rules]) {
        $lock('item', $item($n), $rules);
    }
    $open('item', $item(2), 'quest', 'open', -3);
};
$make_quests = static function () use ($quest, $state, $gift, $song, $both, $book, $week, $today): void {
    $id = 0;
    foreach (['weekly', 'daily', 'licences'] as $key) {
        foreach ($book['sets'][$key]['quests'] as $n => $one) {
            $quest(++$id, $book['sets'][$key]['place'], 10 * ($n + 1), $one['name'], $one['goals'], $one['gifts'], ['set_key' => $key, 'level' => $one['level'] ?? null]);
        }
    }
    $quest(60, 'weekly', 5, $both('12월의 밤', 'A night in December'), [
        ['what' => 'grade', 'value' => 'S', 'signature' => 2, 'count' => 3, 'different' => 1], ['what' => 'combo', 'value' => 300], ['what' => 'all_combo'],
    ], [$gift('song', $song(10)), $gift('max', 5000)], ['words' => ['name' => $both('12월의 밤', 'A night in December'), 'text' => $both('올해의 마지막 도전입니다.', 'The last challenge of the year.')]]);
    $state(60, $week, [[$song(0), $song(2)], 1, 0], null);
    $first = count($book['sets']['weekly']['quests']) + 1;
    $goals = $book['sets']['daily']['quests'][0]['goals'];
    $state($first, $today, array_map(static fn (array $one): int => max(0, (int)($one['count'] ?? 1) - 1), $goals), null);
};
$make_mails = static function () use ($picture, $mail, $opened, $gift, $song, $item, $both, $day, $me, $now): void {
    $mail(1, $day(-30, 20), $both('환영 이벤트 안내', 'The welcome event'), $both("이번 달에는 매주 새 퀘스트가 나옵니다.\nQUEST에서 확인하세요.", "A new quest comes every week this month.\nSee QUEST."), $gift('q', 20));
    $opened(1, $day(-29, 21, 3));
    $mail(2, $day(-12, 19, 30), $both('주말 대회 참가 감사합니다', 'Thank you for the weekend cup'),
        $both("주말 대회에 참가해 주셔서 감사합니다.\n작은 선물을 드립니다.", "Thank you for playing in the weekend cup.\nHere is a small gift."), $gift('max', 10000), ['who' => 'some', 'players' => [$me]]);
    $opened(2, $day(-11, 8, 40), 'site');
    $mail(3, $day(-3, 18), $both('겨울 대회를 엽니다', 'The winter cup'),
        $both("12월 19일 토요일 저녁 8시, 4 LINE 네 곡의 합계 점수로 겨룹니다.\n\n참가 신청: https://example.com/winter-cup\n규칙: https://example.com/winter-cup/rules?lang=ko&year=2026#scores\n\n모두 환영합니다!",
            "Saturday, December 19 at 8 pm: four songs on 4 LINE, the best total wins.\n\nSign up: https://example.com/winter-cup\nRules: https://example.com/winter-cup/rules?lang=en&year=2026#scores\n\nEverybody is welcome!"));
    $mail(4, $day(-1, 18), $both('새 곡이 열렸습니다', 'A new song is open'), $both("기다려 주셔서 감사합니다.\n즐겁게 플레이하세요!", "Thank you for waiting.\nHave fun!"), $gift('song', $song(18)));
    $mail(5, $day(0, 0, 1), $both('새 노트를 선물합니다', 'New notes for you'), $both('이번 주 랭킹 1위를 축하합니다.', 'First place this week, well done.'), $gift('item', $item(2)),
        ['who' => 'some', 'players' => [$me], 'until_at' => $now + 5 * 3600]);
    $mail(6, $day(-20), $both('환영합니다', 'Welcome'), $both("{server}에 오신 것을 환영합니다.\nMAX POINT 5,000을 선물로 드립니다.", "Welcome to {server}.\nHere are 5,000 MAX POINT as a gift."), $gift('max', 5000),
        ['set_key' => 'welcome', 'who' => 'new', 'until_at' => null]);
    $opened(6, $day(-20, 13, 5));
    $picture(3, 1120, 480);
    // Two that were not opened in time, one of them without a gift, and one that ended longer ago than the mailbox has them.
    $mail(10, $day(-19, 18), $both('가을 대회에 와 주셔서 감사합니다', 'Thank you for the autumn cup'),
        $both("모두 24명이 겨뤘습니다.\n다음 대회에서 또 만나요!", "Twenty-four players took part.\nSee you at the next one!"), $gift('max', 3000), ['until_at' => $day(-12, 18)]);
    $picture(10, 1120, 480);
    $mail(11, $day(-16, 12), $both('서버 점검 안내', 'The server pauses on Sunday'), $both('일요일 새벽 3시부터 30분 동안 점검합니다.', 'On Sunday from 3 am, for half an hour.'), [], ['until_at' => $day(-9, 12)]);
    $mail(12, $day(-101), $both('여름 대회', 'The summer cup'), $both('여름 대회를 엽니다.', 'The summer cup begins.'), $gift('max', 3000), ['until_at' => $day(-91)]);
    // Not there yet, taken back, and somebody else's: none of them on the page.
    $mail(7, $day(20, 18), $both('크리스마스 이브 선물', 'A gift for Christmas Eve'), $both('즐거운 크리스마스 되세요.', 'Merry Christmas!'), $gift('max', 5000));
    $mail(8, $day(-2), $both('거둔 우편', 'Taken back'), $both('거두었습니다.', 'Taken back.'), [], ['withdrawn_at' => $day(-1)]);
    $mail(9, $day(-2), $both('다른 사람의 우편', "Another player's"), $both('다른 사람의 것입니다.', "Another player's."), [], ['who' => 'some', 'players' => [$me + 1]]);
};

if (in_array($moment, ['some', 'done', 'locks'], true)) {
    $make_locks();
}
if (in_array($moment, ['some', 'done'], true)) {
    $make_quests();
}
if (in_array($moment, ['some', 'done', 'mails'], true)) {
    $make_mails();
}
if ($moment === 'done') {
    $rows['PlayerQuest'] = [];
    foreach ($rows['Quest'] as $id => $one) {
        $full = array_map(static fn (array $goal): int => (int)($goal['count'] ?? 1), $one['goals']);
        // The licences done once, up to the level; the week's and the day's one of now.
        if ($one['set_key'] === 'licences' && $one['level'] <= 26) {
            $state($id, 0, $full, $day(-9 + $one['level'] % 7, 20, 30));
        } elseif ($id === 60) {
            $state($id, $week, $full, $day(0, 0, 12));
        } elseif ($one['place'] === 'game' && $one['pos'] === 10) {
            $state($id, $today, $full, $day(0, 0, 31));
        }
    }
    $rows['PlayerMail'] = array_values(array_filter($rows['PlayerMail'], static fn (array $row): bool => false));
    foreach ([1 => -29, 2 => -11, 3 => -2, 4 => 0, 5 => 0, 6 => -20] as $id => $days) {
        $opened($id, $day($days, $days === 0 ? 0 : 21, 20 + $id), $id % 2 ? 'game' : 'site');
    }
}
if ($moment === 'plenty') {
    $long = $both('스물네 글자까지 들어가는 아주 긴 이름의 퀘스트입니다', 'A quest with a name as long as anybody would ever write it');
    $rules = [[['type' => 'max', 'value' => 99999999]], [['type' => 'level', 'value' => 99]],
              [['type' => 'record', 'what' => 'accuracy', 'value' => 99, 'line' => 5, 'signature' => 3, 'stars' => 9, 'count' => 120]],
              [['type' => 'record', 'what' => 'score', 'value' => 1250000, 'song' => $song(3)]], [['type' => 'achievement', 'value' => 35]], [['type' => 'quest', 'value' => 1]],
              [['type' => 'plays', 'value' => 10000], ['type' => 'level', 'value' => 80], ['type' => 'max', 'value' => 250000], ['type' => 'record', 'what' => 'perfect', 'count' => 50], ['type' => 'quest', 'value' => 2]]];
    // Every song but the first three, at most as many locks as a server may well have.
    foreach (array_slice($songs, 3, 148) as $n => $number) {
        $lock('song', $number, $rules[$n % count($rules)], ['mode' => $n % 14 === 6 ? 'all' : 'any']);
    }
    foreach ([2, 4, 6, 8] as $m) {
        $lock('chart', $chart(0, $m), $rules[$m % count($rules)]);
    }
    foreach (array_keys($items) as $n) {
        $lock('item', $item($n), $rules[$n % count($rules)]);
    }
    foreach ([0, 1, 3, 5, 7] as $m) {
        $rows['ChartPrice'][] = ['pattern_id' => $chart(0, $m), 'point' => 99999999, 'changed_at' => $now, 'changed_by' => 'admin'];
    }
    $goal = ['what' => 'accuracy', 'value' => 99, 'line' => 5, 'signature' => 3, 'stars' => 1, 'count' => 1000];
    for ($n = 1; $n <= 40; $n++) {
        $place = ['weekly', 'game', 'level'][$n % 3];
        // The bar of a quest names its first gift: a song's name in two places, the longest figure in the third.
        $gifts = [$gift('song', $song($n)), $gift('max', 99999999), $gift('item', $item($n))];
        $quest($n, $place, 10 * $n, $long, array_fill(0, 5, $goal), $place === 'game' ? [$gifts[1], $gifts[0], $gifts[2]] : $gifts,
            ['words' => ['name' => $long, 'text' => $both(str_repeat('이 퀘스트의 설명은 아주 깁니다. ', 8), str_repeat('The words of this quest are very long. ', 8))]]);
        // Those of the week and the day behind it, done in their rounds.
        $state($n, $place === 'level' && $n > 30 ? 20260101 : ($place === 'level' ? 0 : 20261000 + $n % 28), array_fill(0, 5, 1000), $day(-$n, 20, $n));
    }
    $rows['PlayerQuest'] = array_values(array_filter($rows['PlayerQuest'], static fn (array $row): bool => $row['round'] !== 20260101));
    for ($n = 1; $n <= 60; $n++) {
        $mail($n, $day(-$n, 18, $n), $n % 5 === 0 ? $both('마흔 글자까지 들어가는 줄에 꽉 차게 쓴 우편의 아주 긴 제목입니다 정말로', 'Forty letters of a line, as many as fit.') : $both("우편 $n", "Mail $n"),
            $both(str_repeat("열두 줄까지 들어가는 본문입니다. 한 줄이 깁니다.\n", 11) . 'https://example.com/' . str_repeat('very-long-path/', 12), str_repeat("A text of up to twelve lines, each of them rather long.\n", 11) . 'https://example.com/' . str_repeat('very-long-path/', 12)),
            $n % 3 === 0 ? $gift(['max', 'song', 'item'][$n % 9 / 3], [99999999, $song($n), $item($n)][$n % 9 / 3]) : [], ['until_at' => $n % 4 === 0 ? null : $day(90)]);
        if ($n > 12) {
            $opened($n, $day(-$n, 19), $n % 2 ? 'game' : 'site');
        }
    }
    // A very high picture and a very small one.
    $picture(10, 400, 1200);
    $picture(5, 64, 48);
}
if ($moment === 'gone') {
    $lock('song', $song(1), [['type' => 'record', 'what' => 'clear', 'song' => 999999]]);
    $lock('song', $song(2), [['type' => 'quest', 'value' => 999], ['type' => 'level', 'value' => 60]]);
    $lock('song', 999999, [['type' => 'level', 'value' => 60]]);
    $lock('chart', 999999, [['type' => 'level', 'value' => 60]]);
    $lock('item', 999999, [['type' => 'level', 'value' => 60]]);
    $quest(1, 'weekly', 10, null, [['what' => 'clear', 'song' => 999999]], [$gift('max', 500)]);
    $quest(2, 'game', 10, null, [['what' => 'clear', 'count' => 3]], [$gift('song', 999999)]);
    $state(3, 0, [1], $day(-5, 20));
    $state(1, 20261005, [1], $day(-50, 20));
    $mail(1, $day(-2, 18), $both('없어진 곡을 선물로', 'A gift that is gone'), $both('선물한 곡이 서버에서 지워졌습니다.', 'The song it gives was removed.'), $gift('song', 999999));
    $mail(2, $day(-3, 18), $both('없어진 아이템을 선물로', 'Another one'), $both('', ''), $gift('item', 999999));
    $opened(2, $day(-1));
}

$db = odq_db();
$db->write('goals', static function (OdqDb $db) use ($rows, $me, $moment, $week, $now, $day): void {
    foreach (['Quest', 'PlayerQuest', 'Mail', 'MailPicture', 'PlayerMail', 'PlayLock', 'PlayerOpen', 'ChartPrice'] as $table) {
        $db->run("DELETE FROM $table");
    }
    $db->run("DELETE FROM GameSetting WHERE name LIKE 'quest%'");
    if (isset($rows['Quest'][60])) {
        // This week's turn is the owner's own quest.
        $rows['GameSetting'][] = ['name' => 'quest_turn_weekly', 'value' => ['number' => odq_round(['each' => 'week'] + odq_goal_book()['places']['weekly'], $now)['number'], 'quest' => 60, 'pos' => 5]];
    }
    foreach ($rows as $table => $some) {
        foreach ($some as $row) {
            if ($table === 'PlayerQuest') {
                // Kept by what each goal asks, as a play keeps them; none of a quest that is gone.
                $row['counts'] = odq_quest_kept($rows['Quest'][$row['quest_id']]['goals'] ?? [], $row['counts']);
            }
            $row = array_map(static fn ($value) => is_array($value) ? json_encode($value, JSON_UNESCAPED_UNICODE) : $value, $row);
            $db->run("INSERT INTO $table (" . implode(', ', array_keys($row)) . ') VALUES (:' . implode(', :', array_keys($row)) . ')', array_combine(array_map(static fn (string $name): string => ":$name", array_keys($row)), array_values($row)));
        }
    }
    // With all of it done the player is one who came ten days ago: what ended before was never theirs.
    $db->run('UPDATE Member SET joined_at = :at WHERE guid = :g', [':at' => $moment === 'done' ? $day(-10) : null, ':g' => (string)$me]);
    if ($moment !== 'nothing') {
        // Level 26, 3,200 MAX POINT, 45 Q POINT.
        $db->run('INSERT INTO PlayerState (guid, mpoint, qpoint, exp, unlimited, changed_at) VALUES (:g, 3200, 45, 2600, 0, :now)
                  ON CONFLICT (guid) DO UPDATE SET mpoint = excluded.mpoint, qpoint = excluded.qpoint, exp = excluded.exp, unlimited = 0', [':g' => $me, ':now' => $now]);
    }
});
echo $moment, ': ', implode(', ', array_map(static fn (string $table): string => "$table " . count($rows[$table]), array_keys($rows))), ', level ', odq_player_state($me)['level'], "\n";

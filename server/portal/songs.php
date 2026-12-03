<?php
/* Song catalog with jackets; each song links to its leaderboards. */
require __DIR__ . '/lib.php';
require __DIR__ . '/goals_lib.php';
// For those signed in only (a stranger goes to the sign-in page and comes back here).
require_sign_in();

$db = db();
// Plays per song, through the chart map.
$plays = [];
if ($db) {
    $charts = charts();
    // Players who have a record on each chart, counted by guid like the rest of the portal: Play's
    // user_id is the guid, and PLAYER_ROWS already leaves the check account out. Kept while nothing in the log, the bests
    // or the players changes (odq_kept()): every look at the list would count all the bests again. The derived table named
    // (every database but SQLite wants one).
    $counts = odq_kept($db, 'site chart records', fn() => rows($db, "SELECT p.pattern_id, COUNT(*) AS n FROM Play p
                         WHERE p.user_id IN (SELECT guid FROM (" . PLAYER_ROWS . ") AS r) GROUP BY p.pattern_id", [':check' => CHECK_UDID]));
    foreach ($counts as $r) {
        $sid = $charts[(int)$r['pattern_id']][0] ?? 0;
        $plays[$sid] = ($plays[$sid] ?? 0) + (int)$r['n'];
    }
}
$songs = array_filter(song_list(), fn($s) => ($s['hidden_yn'] ?? 'N') !== 'Y');
usort($songs, fn($a, $b) => strcasecmp(song_title($a), song_title($b)));
// What is closed to this player, song => its lock (goals_lib.php); none on a server without locks.
$closed = [];
foreach (site_closed($db, site_me()) as $target => $lock) {
    if (str_starts_with($target, 'song:')) {
        $closed[(int)substr($target, 5)] = $lock;
    }
}
$closed = array_intersect_key($closed, array_flip(array_map(fn($s) => (int)$s['song_id'], $songs)));

page_header(t('songs.title'), 'songs');
?>
  <?= masthead('SONGS') ?>
  <?php // data-of: how the count reads while a search narrows the list ({shown} of {all}); data-all and data-one: without
        // a search, for many songs and for one. ?>
  <?php if (!$songs): ?><section class="card"><p class="empty"><?= t('songs.none') ?></p></section><?php endif; ?>
  <div class="songs-tools"<?= $songs ? '' : ' hidden' ?>>
    <input class="search" id="search" type="search" placeholder="<?= h(tp('songs.search')) ?>" aria-label="<?= h(tp('songs.search_label')) ?>" oninput="filterSongs()">
    <?php // Which of them, on a server that has closed songs: each key with how many the search leaves of them, in place of the count. ?>
    <?php if ($closed): ?>
      <div class="chips" id="which" role="radiogroup" aria-label="<?= h(tp('songs.which')) ?>">
        <?php foreach (['all' => count($songs), 'open' => count($songs) - count($closed), 'closed' => count($closed)] as $key => $n): ?>
          <label><input type="radio" name="which" value="<?= $key === 'all' ? '' : $key ?>"<?= $key === 'all' ? ' checked' : '' ?> onchange="filterSongs()"><span><?= t("songs.which_$key") ?><i><?= $n ?></i></span></label>
        <?php endforeach; ?>
      </div>
    <?php endif; ?>
    <span class="meta-inline<?= $closed ? ' unseen' : '' ?>" id="song-count" role="status" data-of="<?= h(tp('songs.of')) ?>" data-all="<?= h(tp('songs.all')) ?>" data-one="<?= h(tp('songs.all', ['n' => 1])) ?>"><?= t('songs.all', ['n' => count($songs)]) ?></span>
  </div>
  <p class="empty" id="no-match" role="status" data-none="<?= h(tp('songs.nomatch')) ?>" data-open="<?= h(tp('songs.none_open')) ?>" data-closed="<?= h(tp('songs.none_closed')) ?>" hidden></p>
  <div class="songs" id="songs">
    <?php foreach ($songs as $s): $n = (int)($plays[(int)$s['song_id']] ?? 0); $lock = $closed[(int)$s['song_id']] ?? null; ?>
      <?php // A closed one as the game's song list has it: its jacket dark, with what opens it on it, and along the foot how far the
            // player is. The whole condition is the tile's own words, under a pointer, on the focus and for a screen reader. ?>
      <a class="song<?= $lock ? ' closed' : '' ?>" href="song.php?id=<?= (int)$s['song_id'] ?>" data-k="<?= h(strtolower(song_title($s) . ' ' . $s['artist_name'] . ' ' . $s['genre'])) ?>"<?= $lock ? ' data-tip="' . h(lock_line($lock)) . '"' : '' ?>>
        <span class="song-pic"><img loading="lazy" decoding="async" src="<?= h(jacket($s)) ?>" alt=""<?= JACKET_ONERROR ?>><?php if ($lock): $share = lock_share($lock); ?><span class="gj-word<?= $lock['small'] ? ' small' : '' ?>" aria-hidden="true"><?= h($lock['word']) ?></span><?php if ($share !== null): ?><i class="song-far<?= $lock['rules'][0]['pay'] ? ' now' : '' ?>" aria-hidden="true"><i style="width:<?= round(100 * $share, 1) ?>%"></i></i><?php endif; ?><?php endif; ?></span>
        <span class="t"><?= h(song_title($s)) ?><?php if ($lock): ?><span class="unseen"> (<?= t('songs.closed', ['how' => lock_line($lock)]) ?>)</span><?php endif; ?></span>
        <span class="a"><?= h($s['artist_name']) ?></span>
        <?php // Only songs somebody has a record on say so; the line stays, so that all tiles of a row end together. ?>
        <span class="p"><?= $db && $n > 0 ? t('records', ['n' => $n]) : '' ?></span>
      </a>
    <?php endforeach; ?>
  </div>
  <script>
    // Client-side filter; the list is small enough to keep in the page. The counts follow it, and
    // a search that finds nothing says so.
    function filterSongs() {
      const q = document.getElementById('search').value.trim().toLowerCase();
      // All of them, the open ones or the closed ones: a server without closed songs has no such keys.
      const picked = document.querySelector('#which input:checked');
      const which = picked ? picked.value : '';
      const all = document.querySelectorAll('#songs .song');
      const count = document.getElementById('song-count');
      const found = {'': 0, open: 0, closed: 0};
      let shown = 0;
      for (const el of all) {
        const hit = !q || el.dataset.k.includes(q);
        const is = el.classList.contains('closed') ? 'closed' : 'open';
        found[''] += hit;
        found[is] += hit;
        const show = hit && (!which || which === is);
        el.style.display = show ? '' : 'none';
        shown += show;
      }
      // How many the search leaves of each.
      for (const key of document.querySelectorAll('#which input')) key.parentElement.querySelector('i').textContent = found[key.value];
      // The page's own wording for "12 of 191" (data-of), filled in here.
      count.textContent = q || which ? count.dataset.of.replace('{shown}', shown).replace('{all}', all.length)
        : all.length === 1 ? count.dataset.one : count.dataset.all.replace('{n}', all.length);
      const none = document.getElementById('no-match');
      none.hidden = shown > 0;
      // What was looked for and is not there: a word's, or a whole kind that has none.
      if (!shown) none.textContent = !q && which ? none.dataset[which] : none.dataset.none;
    }
    // A browser that comes back to the page keeps what was typed and picked: the list follows it.
    addEventListener('pageshow', filterSongs);
  </script>
<?php page_footer();

// The Game page, the Songs page's locks and a player's page in a browser, on the admin service over a made-up server
// (tests/goals/made.py): every moment of stand.py and every sheet measured by the pages' own measurers (tests/ui layout.js and
// spacing.js), and what an owner does there done with real presses, counted: a daily quest, a quest of their own, a mail with a gift
// and a picture, songs locked by a level, a price, a day, all of it open again, a song opened for one player. At a laptop's width and
// a phone's, in both languages.
//   node pages.js [scene ...]     the scenes (none: all). Reads ADMIN, OUT (pictures), UI (tests/ui), LANGS and VIEWS.
// Prints PASS and FAIL lines; exit status 1 when one failed.
const puppeteer = require('puppeteer');
const fs = require('fs');
const path = require('path');

const HOST = process.env.ADMIN;
const A = `${HOST}/opendmtq/admin`;
const OUT = process.env.OUT || '/out';
const UI = process.env.UI || '/ui';
const only = process.argv.slice(2);
const measurers = `${fs.readFileSync(path.join(UI, 'layout.js'), 'utf8')}\n${fs.readFileSync(path.join(UI, 'spacing.js'), 'utf8')}`;
const VIEWS = [
  { tag: '1280', width: 1280, height: 860, scale: 1 },
  { tag: '360', width: 360, height: 780, scale: 2, mobile: true },
  { tag: '640', width: 640, height: 430, scale: 1 },   // a laptop's window at twice the size
].filter(v => (process.env.VIEWS || '1280,360,640').split(',').includes(v.tag));
const LANGS = (process.env.LANGS || 'ko,en').split(',');
const MOMENTS = ['nothing', 'top', 'some', 'many', 'trouble'];

let failed = 0, passed = 0;
const check = (name, ok, detail = '') => {
  if (!ok || process.env.LOUD) console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : ` (${String(detail).slice(0, 700)})`}`);
  if (ok) passed++; else failed++;
};
const pause = ms => new Promise(done => setTimeout(done, ms));

(async () => {
  const browser = await puppeteer.launch({ args: ['--no-sandbox', '--disable-dev-shm-usage', '--hide-scrollbars'] });
  try {
    const page = await browser.newPage();
    page.on('pageerror', e => check('the pages run without an error of their own', false, e.stack || e));
    page.on('response', r => { if (r.status() >= 500) check('no answer of 500', false, `${r.status()} ${r.url()}`); });
    await page.goto(`${A}/login`, { waitUntil: 'domcontentloaded' });
    await page.type('input[name=name]', 'admin');
    await page.type('input[name=password]', 'pw');
    await Promise.all([page.waitForNavigation({ waitUntil: 'domcontentloaded' }), page.click('form button[type=submit]')]);

    let tag = '', file = '', presses = 0;
    const en = () => file.startsWith('en');
    const OPEN = 'dialog.sheet[open]';
    const shot = name => page.screenshot({ path: path.join(OUT, `${name}-${file}.png`) });
    const measure = async label => {
      // A sheet slides in: measured where it stands.
      await page.evaluate(() => Promise.all(document.getAnimations().filter(a => a.effect && a.effect.getComputedTiming().iterations !== Infinity).map(a => a.finished.catch(() => {}))));
      await page.addScriptTag({ content: measurers });
      const found = await page.evaluate(() => [...window.layoutAudit(), ...window.spacingAudit()]);
      // (The bar's and the foot's own words are the other pages' to look at.)
      const mine = found.filter(f => !/^(a|span|div|p)?\.?(facets|foot-)/.test(f.at));
      check(`${tag} ${label}: the measurers find nothing`, mine.length === 0, mine.slice(0, 8).map(f => `${f.kind} ${f.at} ${f.detail}`).join(' ; '));
      const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      check(`${tag} ${label}: no wider than its window`, wide <= 0, wide);
      const mains = await page.evaluate(open => {
        const on = document.querySelector(open) || document;
        return [...on.querySelectorAll('.btn-primary')].filter(b => b.checkVisibility({ visibilityProperty: true }) && b.getBoundingClientRect().width).map(b => b.textContent.trim());
      }, OPEN);
      check(`${tag} ${label}: one main button at the most`, mains.length < 2, mains.join(' | '));
    };
    // A page at a moment of the server.
    const at = async (where, moment) => {
      if (moment) await page.goto(`${A}/looks/${moment}`, { waitUntil: 'domcontentloaded' });
      await page.goto(`${A}${where}`, { waitUntil: 'networkidle0' });
      await page.evaluate(() => document.fonts.ready);
      presses = 0;
    };
    const press = async sel => {
      await page.waitForSelector(sel, { visible: true, timeout: 8000 });
      await page.$eval(sel, el => { if (!el.closest('.sheet-foot, .pick-bar, .sheet-head')) el.scrollIntoView({ block: 'center' }); });
      await page.click(sel);
      presses++;
      await pause(140);
    };
    const type = async (sel, text) => { await page.click(sel, { clickCount: 3 }); await page.type(sel, text); };
    // Until a page's part says it, after a form sent in place.
    const says = async (label, sel, text) => {
      const found = await page.waitForFunction((where, want) => [...document.querySelectorAll(where)].some(el => el.textContent.replace(/\s+/g, ' ').includes(want)), { timeout: 8000 }, sel, text).then(() => true, () => false);
      check(`${tag} ${label}`, found, found || await page.evaluate(where => [...document.querySelectorAll(where)].map(el => el.textContent.replace(/\s+/g, ' ').trim().slice(0, 160)).join(' | '), sel));
    };
    const closed = async label => {
      const gone = await page.waitForFunction(open => !document.querySelector(open), { timeout: 8000 }, OPEN).then(() => true, () => false);
      check(`${tag} ${label}: the sheet closes`, gone, gone || await page.evaluate(open => document.querySelector(open).textContent.replace(/\s+/g, ' ').slice(0, 300), OPEN));
    };
    const counted = (label, most) => check(`${tag} ${label}: ${most} presses at the most`, presses <= most, presses);
    const wrongAt = async (label, name, words) => {
      const at_field = await page.waitForFunction((open, want) => {
        const said = document.querySelector(`${open} .field-error`);
        return said && said.textContent.includes(want);
      }, { timeout: 8000 }, OPEN, words).then(() => true, () => false);
      const marked = await page.evaluate((open, field) => [...document.querySelectorAll(`${open} [name="${field}"], ${open} .song-field:has([name="${field}"]) .song-key`)].some(f => f.getAttribute('aria-invalid') === 'true'), OPEN, name);
      check(`${tag} ${label}: said at the field`, at_field && marked, `${at_field} ${marked} ${await page.evaluate(open => document.querySelector(open).innerText.slice(-400), OPEN)}`);
    };

    const scenes = {
      // Every page at every moment.
      async pages() {
        for (const moment of MOMENTS) {
          await at('/game', moment);
          await measure(`Game, ${moment}`);
          await at('/songs');
          await measure(`Songs, ${moment}`);
          await at('/players/3');
          await measure(`a player, ${moment}`);
        }
      },
      // Every sheet as it opens, on a server with a bit of everything and on a full one.
      async sheets() {
        for (const moment of ['some', 'many', 'trouble']) {
          await at('/game', moment);
          for (const key of ['weekly', 'game', 'level']) {
            await press(`#place-${key} .place-open`);
            await measure(`the quests' sheet, ${key}, ${moment}`);
            if (key === 'weekly') await shot(`quests-${moment}`);
            await press(`${OPEN} [data-close]`);
          }
          for (const [name, sel] of [['mails', '#game-mails .goal-foot .tile-more'], ['welcome', '#game-mails .ready a'], ['locks', '#game-locks .goal-foot .tile-more'], ['items', '#game-locks .goal-foot a[data-sheet=items-sheet]']]) {
            await press(sel);
            await measure(`the sheet of ${name}, ${moment}`);
            await press(`${OPEN} [data-close]`);
          }
          await at('/songs');
          await press('#song-1 .song-charts button');
          await page.waitForSelector('#charts-sheet .chart-tile');
          await measure(`a song's charts, ${moment}`);
          await press('#charts-sheet .chart-tile');
          await press('#charts-sheet [data-price]');
          await measure(`what a play costs, ${moment}`);
          await at('/players/3');
          await press('#player-locks .tile-more');
          await measure(`what is closed for a player, ${moment}`);
        }
      },
      // The ready-made lines: a daily quest by one switch; off and on again, it is as it was.
      async ready() {
        await at('/game', 'nothing');
        await press('#place-game .flip-key');
        await says('a daily quest is on', '#place-game .flip-key[aria-checked=true] ~ *, #place-game:not(.off) .gq-place, #place-game', en() ? 'Three songs a day' : '오늘의 세 곡');
        check(`${tag} it is on`, await page.$eval('#place-game .flip-key', b => b.getAttribute('aria-checked')) === 'true');
        counted('a daily quest', 1);
        await press('#place-game .flip-key');
        await page.waitForSelector('#place-game.off');
        await press('#place-game .flip-key');
        await page.waitForSelector('#place-game:not(.off)');
        await press('#game-mails .flip-key');
        await page.waitForSelector('#game-mails .flip-key[aria-checked=true]');
        check(`${tag} the welcome mail is on`, true);
      },
      // A quest of the owner's own, as it is typed, refused, saved, changed and deleted.
      async quest() {
        await at('/game', 'some');
        await press('#game-quests .goal-foot .btn');
        await measure('a new quest, its goals');
        // A goal that cannot be reached here is said at its field as it is typed.
        await type('#quest-form [name=count_0]', '900');
        await press('#quest-form [data-different]');
        await wrongAt('too many different songs', 'count_0', en() ? 'kind to play here' : '이 서버');
        await shot('quest-wrong');
        await type('#quest-form [name=count_0]', '5');
        await says('the game\'s row says it', '#quest-look', en() ? 'Clear 5' : '5곡');
        // All four steps, each measured with what stands beside it.
        for (const step of ['gifts', 'words', 'who']) {
          await press('#quest-sheet [data-next]');
          await pause(250);
          check(`${tag} the step ${step}`, await page.$eval('#quest-sheet .on[data-page]', p => p.dataset.page) === step);
          await measure(`a new quest, ${step}`);
          if (step === 'words') await type(`#quest-name-${en() ? 'en' : 'ko'}`, en() ? 'The winter line' : '겨울의 도전');
        }
        await says('its own name is on the row', '#quest-look', en() ? 'The winter line' : '겨울의 도전');
        await press('#quest-sheet [data-next]');
        await closed('a quest saved');
        await press('#place-weekly .place-open');
        await says('the quest is in the line', '#line-weekly .turns', en() ? 'The winter line' : '겨울의 도전');
        // Changed, then deleted, which asks first.
        await page.evaluate(name => { [...document.querySelectorAll('#line-weekly .turns li')].find(li => li.textContent.includes(name)).querySelector('a').id = 'the-one'; }, en() ? 'The winter line' : '겨울의 도전');
        await press('#the-one');
        await says('its sheet has what it asks', '#quest-sheet [data-goal-line]', en() ? 'Clear 5' : '5곡');
        await press('#quest-sheet [name=action][value=delete]');
        await page.waitForSelector('#ask[open]', { timeout: 3000 });
        await shot('quest-delete');
        await yes();
        await page.waitForFunction(name => !document.querySelector('#line-weekly').textContent.includes(name), { timeout: 8000 }, en() ? 'The winter line' : '겨울의 도전').then(() => check(`${tag} a quest is gone once it is deleted`, true), () => check(`${tag} a quest is gone once it is deleted`, false, 'still there'));
      },
      // As few presses as a weekly quest can have: its goal and its reward as they stand.
      async quick() {
        await at('/game', 'nothing');
        await press('#game-quests .goal-foot .btn');
        await press('#quest-sheet [data-now]');
        await closed('a quest from its first step');
        counted('a quest of one\'s own', 2);
        await page.waitForSelector('#place-weekly:not(.off)');
      },
      // A mail: its words as the game shows them, a gift, a picture, sent to everybody.
      async mail() {
        const code = en() ? 'en' : 'ko';
        await at('/game', 'nothing');
        await press('#game-mails .goal-foot .btn-primary');
        await measure('a new mail, its words');
        // Without its line it goes no further.
        await press('#mail-sheet [data-next]');
        check(`${tag} a mail needs its line`, await page.$eval('#mail-sheet .on[data-page]', p => p.dataset.page) === 'words');
        await type(`#mail-line-${code}`, en() ? 'The winter event' : '겨울 이벤트');
        await type(`#mail-text-${code}`, en() ? 'It begins on Saturday.' : '토요일에 시작합니다.');
        await says('the game\'s window says it', '#mail-sheet .gw-text', en() ? 'It begins on Saturday.' : '토요일에 시작합니다.');
        // A file that is no picture is said at its field, a picture is shown as the site will.
        const bad = path.join(OUT, 'words.png');
        fs.writeFileSync(bad, 'no picture');
        const good = path.join(OUT, 'dawn.png');
        fs.writeFileSync(good, Buffer.from(await page.evaluate(() => { const c = document.createElement('canvas'); c.width = 640; c.height = 360; const g = c.getContext('2d'); g.fillStyle = '#2b3564'; g.fillRect(0, 0, 640, 360); g.fillStyle = '#f0c08a'; g.fillRect(0, 250, 640, 110); return c.toDataURL('image/png').split(',')[1]; }), 'base64'));
        const box = await page.$('#mail-form [name=picture]');
        await box.uploadFile(bad);
        await wrongAt('a file that is no picture', 'picture', 'PNG');
        await box.uploadFile(good);
        await page.waitForFunction(() => { const i = document.querySelector('#mail-sheet .site-letter img'); return i && i.naturalWidth === 640; }, { timeout: 8000 });
        await measure('a new mail with a picture');
        await shot('mail-picture');
        await press('#mail-sheet [data-next]');
        await press('#mail-sheet .pick-tile:has([value=max])');
        await measure('a new mail, its gift');
        await press('#mail-sheet [data-next]');
        await measure('a new mail, to whom');
        await press('#mail-sheet [data-next]');
        await closed('a mail sent');
        counted('a gift to everybody (with a press for what it was refused for)', 6);
        await says('the mail is listed', '#game-mails .mails', en() ? 'The winter event' : '겨울 이벤트');
        await press('#game-mails .mails a');
        await says('its picture is in the list', '#mails-all', en() ? 'On the site' : '사이트에서');
        await page.waitForFunction(() => { const i = document.querySelector('#mails-all .fold-pic img'); return i && i.naturalWidth > 0; }, { timeout: 8000 });
        await says('who has not opened it yet', '#mails-all .people', 'Sena');
        await measure('the mails\' sheet with a picture');
        await press('#mails-all [name=action][value=back]');
        await page.waitForFunction(() => !document.querySelector('#game-mails .mails'), { timeout: 8000 }).then(() => check(`${tag} a mail taken back is gone`, true), () => check(`${tag} a mail taken back is gone`, false, 'still there'));
      },
      // Songs: ticked, locked by a level, a price and a day, and all of them open again.
      async songs() {
        const tick = n => `#song-${n} .tick-box`;
        await at('/songs', 'nothing');
        await press(tick(4));
        await press('[data-pick-bar] [data-of-picks]');
        await press('#lock-sheet .pick-tile:has([value=level])');
        await says('the lock as the game shows it', '#lock-look', 'LV.20');
        await measure('a lock by a level');
        await press('#lock-sheet .btn-primary');
        await closed('a song locked');
        counted('a song until level 20', 4);
        await says('the song says what opens it', '#song-4 .song-state', en() ? 'Level 20' : '레벨 20');
        // A category: what the filter leaves, by the head's box. What is ticked stays so while the list is narrowed.
        await at('/songs');
        await page.select('select.genre', 'g-2');
        presses++;
        await pause(200);
        const pop = await page.$$eval('#songs-list tbody tr', rows => rows.filter(r => r.getBoundingClientRect().height).length);
        // (On a phone it stands over the list, as the table has no head there.)
        await press(await page.$eval('#songs-list thead', h => h.getBoundingClientRect().height > 2) ? '#songs-list thead .tick-box' : '.tick-all');
        await page.select('select.genre', '');
        await pause(200);
        check(`${tag} what is ticked stays ticked while the list is narrowed`, await page.$$eval('#songs-list tbody input[type=checkbox]:checked', b => b.length) === pop, pop);
        await press('[data-pick-bar] [data-of-picks]');
        await press('#lock-sheet .pick-tile:has([value=max])');
        await measure('a lock by a price');
        await press('#lock-sheet .btn-primary');
        await closed('a category locked');
        counted('a category for 5,000 MAX POINT', 6);
        const prices = await page.$$eval('#songs-list .song-state', all => all.filter(s => s.textContent.includes('5,000')).length);
        check(`${tag} the whole category has its price`, prices === pop, `${prices} of ${pop}`);
        // On a day, with two conditions beside it, refused together and kept as one of them.
        await at('/songs');
        await press(tick(6));
        await press('[data-pick-bar] [data-of-picks]');
        await press('#lock-sheet .pick-tile:has([value=date])');
        await press('#lock-sheet .pick-tile:has([value=given])');
        await press('#lock-sheet [data-show-many] label:has([value=all])');
        await wrongAt('a gift cannot stand beside another', 'mode', en() ? 'cannot stand among' : '잠그기만');
        await measure('a lock that cannot be');
        await press('#lock-sheet [data-show-many] label:has([value=any])');
        await press('#lock-sheet .pick-tile:has([value=given])');
        // A record, which a play of the locked song itself cannot be: no song of its own to choose, and too many songs refused.
        await press('#lock-sheet .pick-tile:has([value=record])');
        check(`${tag} a whole song's own record is not offered`, await page.$eval('#lock-sheet label:has([name=record_on][value=this])', l => l.hidden));
        await press('#lock-sheet label:has([name=record_on][value=song])');
        await press('#lock-sheet [data-show="record_on=song"] .song-key');
        const offered = await page.$$eval('#lock-sheet .song-list li', all => all.map(li => li.dataset.id));
        check(`${tag} nor is it among the songs to pick`, offered.length > 1 && !offered.includes('6'), offered.join(' '));
        await press('#lock-sheet .song-list li:nth-child(2)');
        await press('#lock-sheet label:has([name=record_on][value=any])');
        await press('#lock-sheet .rule-record .seg label:has([value=clear])');
        await type('#lock-sheet [name=record_count]', String(offered.length + 1));
        await wrongAt('a record on every song, the locked one too', 'record_count', en() ? 'cannot be played while it is locked' : '잠긴 동안에는');
        await measure('a lock that asks for itself');
        await press('#lock-sheet .pick-tile:has([value=record])');
        await press('#lock-sheet .btn-primary');
        await closed('a song on a day');
        // Its charts: one locked by a record on the song itself, the price of a play.
        await press('#song-1 .song-charts button');
        await press('#charts-sheet .chart-tile.sig3');
        await press('#charts-sheet .btn-primary');
        await press('#lock-sheet .pick-tile:has([value=record])');
        await press('#lock-sheet label:has([name=record_on][value=this])');
        await measure('a chart by a record on its song');
        await press('#lock-sheet .sheet-foot .btn-primary');
        await page.waitForFunction(() => !document.querySelector('#lock-sheet[open]'), { timeout: 8000 });
        await page.waitForSelector('#charts-sheet .chart-tile.locked, #song-1 .song-charts .state-key', { timeout: 8000 });
        check(`${tag} a chart is locked`, true);
        // Everything open again, which asks once.
        await at('/game');
        await press('#game-locks .goal-foot .tile-more');
        await press('#locks-sheet [value="open-all"]');
        await yes();
        counted('everything open again', 3);
        await says('nothing is locked', '#game-locks .set-state', en() ? 'Everything is open' : '모두 열려 있음');
      },
      // One player: a song opened by hand and left to its condition again, a mail for them alone.
      async player() {
        await at('/players/3', 'some');
        const first = await page.$eval('#player-locks b', b => b.textContent.trim());
        await press('#player-locks form button');
        counted('a song for one player', 1);
        await page.waitForFunction(name => { const b = document.querySelector('#player-locks b'); return !b || b.textContent.trim() !== name; }, { timeout: 8000 }, first).then(() => check(`${tag} what was opened is closed no more`, true), () => check(`${tag} what was opened is closed no more`, false, first));
        await press('#player-locks .tile-more');
        await press('#their-tools label:has([value=opened])');
        await measure('what was opened by hand');
        await press(`${OPEN} [data-close]`);
        await press('#player-mails .btn');
        await type(`#mail-line-${en() ? 'en' : 'ko'}`, en() ? 'For you' : '축하합니다');
        await press('#mail-sheet [data-next]');
        await press('#mail-sheet [data-next]');
        await measure('a mail to one player');
        await press('#mail-sheet [data-next]');
        await closed('a mail to one player');
        await says('it waits for them', '#player-mails', en() ? 'For you' : '축하합니다');
      },
      // The keyboard alone: a sheet opens, holds the focus, closes with Escape and gives it back; tiles and tabs go by their keys.
      async keys() {
        await at('/game', 'some');
        const now = () => page.evaluate(() => { const a = document.activeElement; return a.id || a.getAttribute('href') || a.className || a.tagName; });
        await page.focus('#place-weekly .place-open');
        await page.keyboard.press('Enter');
        await pause(300);
        check(`${tag} Enter opens a quest's sheet with the focus in it`, await page.evaluate(() => !!document.querySelector('#quests-sheet[open]') && document.querySelector('#quests-sheet').contains(document.activeElement)), await now());
        await page.focus('#tab-weekly');
        await page.keyboard.press('ArrowRight');
        await pause(150);
        check(`${tag} an arrow goes to the next place`, await page.$eval('#line-game', s => !s.hidden && document.activeElement.id === 'tab-game'), await now());
        for (let i = 0; i < 40; i++) await page.keyboard.press('Tab');
        check(`${tag} the focus stays in the sheet`, await page.evaluate(() => document.querySelector('#quests-sheet').contains(document.activeElement) || document.activeElement === document.body), await now());
        await page.keyboard.press('Escape');
        await pause(300);
        check(`${tag} Escape closes it, and the focus is where it was`, await page.evaluate(() => !document.querySelector('#quests-sheet[open]') && document.activeElement.matches('#place-weekly .place-open')), await now());
        await at('/songs');
        await page.focus('#song-4 input[type=checkbox]');
        await page.keyboard.press('Space');
        await pause(150);
        await page.focus('[data-pick-bar] [data-of-picks]');
        await page.keyboard.press('Enter');
        await pause(300);
        await page.focus('#lock-sheet [name=rule][value=level]');
        await page.keyboard.press('Space');
        await says('a condition by the space bar', '#lock-look', 'LV.20');
        await page.focus('#lock-sheet [name=level]');
        await page.keyboard.press('Enter');
        await closed('Enter in a field saves');
        await says('the song is locked by the keyboard alone', '#song-4 .song-state', en() ? 'Level 20' : '레벨 20');
      },
    };
    // A lock on a quest that was deleted: changed, it still asks for it, and the sheet of another lock does not offer it; then two songs
    // that would ask for each other.
    scenes.kept = async () => {
      await at('/songs', 'trouble');
      await press('#song-20 .song-state button');
      const asked = () => page.$eval('#lock-sheet [name=quest]', s => `${s.selectedOptions[0].hidden} ${s.selectedOptions[0].textContent}`);
      const lost = `true ${en() ? 'A deleted quest' : '삭제한 퀘스트'}`;
      check(`${tag} a lock still has the quest that was deleted`, await asked() === lost, await asked());
      await measure('a lock on a deleted quest');
      await shot('lock-kept');
      await press('#lock-sheet .pick-tile:has([value=level])');
      await says('what it would say', '#lock-look', 'LV.20');
      await press('#lock-sheet .sheet-foot .btn-primary');
      await closed('a lock on a deleted quest changed');
      await press('#song-20 .song-state button');
      check(`${tag} changed it asks for it as before`, await asked() === lost, await asked());
      await press(`${OPEN} [data-close]`);
      await press('#song-4 .song-state button');
      check(`${tag} another lock begins with a quest that is there`, (await asked()).startsWith('false '), await asked());
      const record = async (other, done) => {
        await press('#lock-sheet .pick-tile:has([value=record])');
        await press('#lock-sheet .rule-record .seg label:has([value=clear])');
        await press('#lock-sheet label:has([name=record_on][value=song])');
        await press('#lock-sheet [data-show="record_on=song"] .song-key');
        await press(`#lock-sheet .song-list li[data-id="${other}"]`);
        await done();
      };
      await record(6, async () => { await press('#lock-sheet .sheet-foot .btn-primary'); await closed('a song by another one'); });
      await press('#song-6 .song-state button');
      await record(4, () => wrongAt('and that one by the first', 'record_song', en() ? 'nobody could ever open' : '아무도 열 수 없게'));
      await measure('a lock that leaves two songs closed for good');
      await shot('lock-ring');
    };
    // The question the pages ask before what cannot be undone, answered.
    async function yes() {
      await press('#ask[open] [value=yes]');
    }

    for (const view of VIEWS) {
      await page.setViewport({ width: view.width, height: view.height, deviceScaleFactor: view.scale, isMobile: !!view.mobile, hasTouch: !!view.mobile });
      for (const lang of LANGS) {
        await page.setCookie({ name: 'opendmtq_lang', value: lang, url: HOST });
        tag = `${lang} ${view.tag}`;
        file = `${lang}-${view.tag}`;
        for (const [name, scene] of Object.entries(scenes)) {
          if (only.length && !only.includes(name)) continue;
          // Twice the size: whether it fits, not again what is done.
          if (view.tag === '640' && !['pages', 'sheets'].includes(name)) continue;
          try { await scene(); } catch (e) {
            check(`${tag} ${name}: goes through`, false, e.stack || e);
            await shot(`broke-${name}`).catch(() => {});
          }
        }
      }
    }
  } finally {
    await browser.close();
  }
  console.log(`${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });

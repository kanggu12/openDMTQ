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

    // A page that is left with something written in a sheet asks in the browser's own words: it is left all the same.
    let leaving = '';
    page.on('dialog', async d => { leaving = d.type(); await d.accept(); });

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
      await settled();
      // (A sheet that closes at this very moment takes its step out of the history over the page asked for: asked for once more then.)
      if (moment) await page.goto(`${A}/looks/${moment}`, { waitUntil: 'domcontentloaded' }).catch(async () => {
        await pause(500);
        await page.goto(`${A}/looks/${moment}`, { waitUntil: 'domcontentloaded' });
      });
      await page.goto(`${A}${where}`, { waitUntil: 'networkidle0' });
      await page.evaluate(() => document.fonts.ready);
      presses = 0;
    };
    // A sheet that was just closed takes its step out of the browser's history first, which puts the page where it was scrolled to before: a
    // page asked for meanwhile would not come, and a key would not be where it just was.
    const settled = () => page.waitForFunction(() => !(history.state && history.state.sheets) || document.querySelector('dialog.sheet[open]'), { timeout: 4000 }).catch(() => {});
    const press = async sel => {
      await page.waitForSelector(sel, { visible: true, timeout: 8000 });
      await settled();
      await page.$eval(sel, el => { if (!el.closest('.sheet-foot, .pick-bar, .sheet-head')) el.scrollIntoView({ block: 'center' }); });
      // Where it stays: a sheet that still slides in, or a row that still unfolds, has another key there a moment later.
      await page.$eval(sel, async el => {
        for (let last = '', same = 0, n = 0; same < 3 && n < 120; n++) {
          const r = el.getBoundingClientRect(), now = `${r.x} ${r.y} ${r.width}`;
          same = now === last ? same + 1 : 0;
          last = now;
          await new Promise(requestAnimationFrame);
        }
      });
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
        // The place shows its ready-made quest, dim, while it is off too: on it is once its switch says so.
        await page.waitForSelector('#place-game .flip-key[aria-checked=true]', { timeout: 8000 }).catch(() => {});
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
        // Taken back it asks, with how many have not opened it; it stays in the list until it is taken off it.
        await press('#mails-all [name=action][value=back]');
        await says('how many have not opened it is in the question', '#ask[open]', en() ? '16 players' : '16명');
        await yes();
        await says('a mail taken back says so', '#mails-all', en() ? 'Taken back' : '거둠');
        check(`${tag} and is on the card no more`, await page.evaluate(() => !document.querySelector('#game-mails .mails')));
        await press('#mails-all [name=action][value=remove]');
        await yes();
        await page.waitForFunction(() => !document.querySelector('#mails-all details'), { timeout: 8000 }).then(() => check(`${tag} a mail is off the list`, true), () => check(`${tag} a mail is off the list`, false, 'still there'));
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
        await wrongAt('a gift cannot stand beside another', 'mode', en() ? 'cannot stand among' : '잠가 두기');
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
        await press('#charts-sheet .sheet-foot .btn-primary');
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
        await says('nothing is locked', '#game-locks .set-state', en() ? 'Everything is unlocked' : '모두 열려 있음');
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
    const back = async () => { await page.evaluate(() => history.back()); await pause(350); };
    const open = sel => page.evaluate(s => !!document.querySelector(`${s}[open]`), sel);
    const focused = () => page.evaluate(() => { const a = document.activeElement; return `${a.closest('[id]') ? a.closest('[id]').id : ''} ${a.tagName} ${a.name || a.value || a.textContent.trim().slice(0, 30)}`; });
    // What is written in a sheet is not lost by a slip: Escape, the cross, a press beside it and Back ask first, Back closes the sheet and not
    // the page, and a sheet opens at its first step each time.
    scenes.written = async () => {
      const code = en() ? 'en' : 'ko', name = `#quest-name-${code}`;
      await at('/game', 'some');
      await press('#game-quests .goal-foot .btn');
      await press('#quest-sheet [data-next]');
      await press('#quest-sheet [data-next]');
      await back();
      check(`${tag} Back closes an untouched sheet without a question`, !await open('#quest-sheet') && !await open('#ask') && page.url().includes('/game'), page.url());
      await press('#game-quests .goal-foot .btn');
      check(`${tag} a sheet begins at its first step`, await page.$eval('#quest-sheet .on[data-page]', p => p.dataset.page) === 'goals');
      await press('#quest-sheet [data-next]');
      await press('#quest-sheet [data-next]');
      await type(name, en() ? 'The winter line' : '겨울의 도전');
      const ways = { Escape: () => page.keyboard.press('Escape'), 'the cross': () => page.click('#quest-sheet [data-close]'), Back: back };
      if (!(await page.evaluate(() => document.querySelector('#quest-sheet').getBoundingClientRect().left < 20))) ways['a press beside it'] = () => page.mouse.click(6, 300);
      for (const [way, go] of Object.entries(ways)) {
        await go();
        await pause(250);
        check(`${tag} ${way} asks first`, await open('#ask') && await page.$eval('#ask', a => a.textContent.includes(a.dataset.written)), await focused());
        check(`${tag} ${way}: the keyboard is at what goes on writing`, await page.evaluate(() => document.activeElement.value === 'no'), await focused());
        if (way === 'Escape') { await measure('the question before what is written is lost'); await shot('written'); }
        await page.keyboard.press('Enter');
        await pause(250);
        check(`${tag} ${way}: what was written is there`, await open('#quest-sheet') && await page.$eval(name, f => f.value.length > 3));
      }
      await back();
      await yes();
      check(`${tag} discarded, the page is the same one`, !await open('#quest-sheet') && page.url().includes('/game'), page.url());
      await press('#game-quests .goal-foot .btn');
      check(`${tag} and the next one is empty, at its first step`, await page.$eval('#quest-sheet .on[data-page]', p => p.dataset.page) === 'goals' && await page.$eval(name, f => !f.value));
      // The window itself, left with something written: the browser asks.
      await type('#quest-form [name=count_0]', '4');
      leaving = '';
      await page.goto(`${A}/songs`, { waitUntil: 'domcontentloaded' });
      check(`${tag} the browser asks before the page is left`, leaving === 'beforeunload', leaving);
      // A mail cannot go before it has its words: pressed on the last step, the key leads to the field and says it.
      await at('/game', 'some');
      await press('#game-mails .goal-foot .btn-primary');
      await page.click('#mail-sheet .sheet-steps li:nth-child(3) button');
      await pause(250);
      check(`${tag} a step that needs something is shown with it`, await page.$eval('#mail-sheet .on[data-page]', p => p.dataset.page) === 'words' && await page.evaluate(c => document.activeElement.id === `mail-line-${c}`, code), await focused());
      await page.keyboard.press('Escape');
      await pause(400);
    };
    // What was unlocked can be locked again by the line that says so; a group asks first, and nothing unfolds by itself.
    scenes.undo = async () => {
      const locked = n => page.$eval(`#song-${n} .song-state`, s => !!s.querySelector('.state-key.closed, .state-key.locked') || !s.textContent.includes(document.documentElement.lang === 'en' ? 'Unlocked' : '열림'));
      await at('/songs', 'some');
      await press('#song-2 .tick-box');
      await press('#song-3 .tick-box');
      await press('.pick-bar [value=open]');
      await says('a line says what was unlocked', '.undo-bar', en() ? 'Unlocked' : '해제했습니다');
      check(`${tag} two songs are open`, !await locked(2) && !await locked(3));
      await shot('undo');
      await page.evaluate(() => scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }));
      const under = await page.evaluate(() => [...document.querySelectorAll('.undo-bar')].filter(bar => { const r = bar.getBoundingClientRect(), foot = document.querySelector('footer').getBoundingClientRect(); return r.top < foot.bottom; }).length);
      check(`${tag} at the page's end that line covers nothing`, under === 0, under);
      await press('.undo-bar [value=again]');
      await says('they are locked as they were', '#song-2 .song-state', '5,000');
      await says('each by its own condition', '#song-3 .song-state', '20');
      check(`${tag} and nothing is left to undo`, await page.evaluate(() => !document.querySelector('.undo-bar')));
      await at('/game');
      await press('#game-locks .goal-foot .tile-more');
      check(`${tag} no group of locks unfolds by itself`, await page.$$eval('#locks-sheet details[open]', all => all.length) === 0);
      await press('#locks-sheet details:has(.lock-list li:nth-child(3)) summary');
      await press('#locks-sheet details[open] [value=open]');
      check(`${tag} a group asks before it is unlocked`, await open('#ask'));
      await yes();
      await says('and can be locked again in the same sheet', '#locks-sheet .undo-bar', en() ? 'Undo' : '되돌리기');
      const undo = await page.waitForFunction(() => document.activeElement.matches('#locks-sheet [value=again]'), { timeout: 4000 }).then(() => true, () => false);
      check(`${tag} the keyboard is at the key that does`, undo, await focused());
      await measure('a group unlocked, in its sheet');
      // Everything: its own key goes with the last of them, and the next one is at hand.
      await press('#locks-off button');
      await yes();
      await page.waitForSelector('#locks-sheet .all-open', { timeout: 8000 });
      check(`${tag} with nothing locked there is no key for it`, await page.$eval('#locks-off', f => !f.checkVisibility()));
      await press('#locks-sheet .undo-bar form:last-child [value=again], #locks-sheet form.undo-bar:last-child [value=again]');
      await page.waitForSelector('#locks-sheet details', { timeout: 8000 });
      check(`${tag} and one again once they are locked`, await page.$eval('#locks-off', f => f.checkVisibility()));
    };
    // A line's quests put in another order by their keys, kept at once.
    scenes.order = async () => {
      await at('/game', 'some');
      await press('#place-weekly .place-open');
      const order = () => page.$$eval('#line-weekly .turns li', all => all.map(li => li.querySelector('.line-name b').firstChild.textContent.trim()));
      const before = await order();
      await press('#line-weekly .turns li:nth-child(3) .turn-keys button:first-child');
      await page.waitForFunction(second => document.querySelector('#line-weekly .turns li:nth-child(2) .line-name b').firstChild.textContent.trim() === second, { timeout: 8000 }, before[2]).catch(() => {});
      const after = await order();
      check(`${tag} a quest goes one place up`, after[1] === before[2] && after[2] === before[1], after.join(' | '));
      check(`${tag} the keyboard stays with it`, await page.evaluate(() => !!document.activeElement.closest('.turn-keys')), await focused());
      await at('/game');
      await press('#place-weekly .place-open');
      check(`${tag} and it is kept`, (await order()).slice(0, 4).join() === after.slice(0, 4).join());
      // Further down: the list stands where it stood.
      const stands = () => page.$eval('#quests-sheet .sheet-body', b => b.scrollTop);
      await press('#line-weekly .turns li:nth-child(6) .turn-keys button:last-child');
      const stood = await stands();
      await page.waitForFunction(name => document.querySelector('#line-weekly .turns li:nth-child(7) .line-name b').firstChild.textContent.trim() === name, { timeout: 8000 }, after[5]).catch(() => {});
      await pause(100);
      check(`${tag} the list stays where it stood`, stood > 0 && Math.abs(await stands() - stood) < 2, `${stood} ${await stands()}`);
    };
    // From the Game page to a lock: the songs' list at its head under the bar, what to do said in the selection's own bar; by the keyboard
    // that bar is the next stop after the ticks, and the focus is back on the row afterwards.
    scenes.lock = async () => {
      await at('/game', 'some');
      await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), press('#game-locks .goal-foot .btn')]);
      await pause(300);
      const seen = await page.evaluate(() => {
        const bar = document.querySelector('.pick-bar'), list = document.querySelector('#songs-list').getBoundingClientRect(), head = document.elementFromPoint(list.left + 30, Math.max(0, list.top) + 4);
        return { bar: bar.checkVisibility() && bar.textContent.replace(/\s+/g, ' '), off: bar.querySelector('.btn-primary').disabled, top: list.top, clear: !!head && !!head.closest('#songs-list') };
      });
      check(`${tag} the bar says what to do, its key off`, seen.bar && seen.bar.includes(en() ? 'Pick the songs to lock' : '잠글 곡을 고르세요') && seen.off, JSON.stringify(seen));
      check(`${tag} the list begins under the page's bar`, seen.clear && seen.top >= 0 && seen.top < 200, JSON.stringify(seen));
      const mains = await page.$$eval('.btn-primary', all => all.filter(b => b.checkVisibility() && !b.closest('dialog')).length);
      check(`${tag} its key is the page's one main one`, mains === 1, mains);
      await page.focus('#song-4 input[type=checkbox]');
      await page.keyboard.press('Space');
      await page.keyboard.press('Tab');
      check(`${tag} the bar is the next stop after a tick`, await page.evaluate(() => !!document.activeElement.closest('.pick-bar')), await focused());
      for (let i = 0; i < 4 && !await page.evaluate(() => document.activeElement.matches('.pick-bar .btn-primary')); i++) await page.keyboard.press('Tab');
      await page.keyboard.press('Enter');
      await pause(300);
      await page.focus('#lock-sheet [name=rule][value=level]');
      await page.keyboard.press('Space');
      await page.focus('#lock-sheet [name=level]');
      await page.keyboard.press('Enter');
      await closed('a song locked by the keyboard');
      await pause(200);
      check(`${tag} the keyboard is back at the song`, await page.evaluate(() => !!document.activeElement.closest('#song-4')), await focused());
    };
    // What a play of a chart costs: the field has the real price, and its own key is the sheet's yellow one while it is touched.
    scenes.price = async () => {
      await at('/songs', 'some');
      await press('#song-4 .song-charts button');
      await page.waitForSelector('#charts-sheet .chart-tile');
      await press('#charts-sheet .chart-tile');
      await press('#charts-sheet [data-price]');
      const own = await page.$eval('#price-panel [name=price]', f => f.value);
      const real = await page.$eval('#charts-sheet .chart-tile input', b => b.dataset.prices);
      check(`${tag} the price's field has the chart's own`, own.replace(/\D/g, '') === real.split(':')[1], `${own} ${real}`);
      await type('#price-panel [name=price]', '300');
      const mains = await page.$$eval('#charts-sheet .btn-primary', all => all.filter(b => b.checkVisibility()).map(b => b.closest('form, .sheet-foot').id));
      check(`${tag} its own key is the yellow one`, mains.join() === 'price-panel', mains.join());
      await measure('a price that is touched');
      await press('#price-panel [value=set]');
      await says('the list says how many charts have a price of their own', '#song-4 .song-charts', en() ? '1 paid' : '1개 유료');
      const back = () => page.waitForFunction(() => document.activeElement.matches('#charts-sheet .chart-tile input'), { timeout: 4000 }).then(() => true, () => false);
      check(`${tag} the keyboard is back at the chart`, await back(), await focused());
      // The charts come again at once, before the browser has drawn the page without the key that was pressed.
      await page.evaluate(async () => {
        const own = window.fetch, sheet = document.getElementById('charts-sheet'), body = new FormData();
        body.append('csrf', document.querySelector('input[name=csrf]').value);
        body.append('target', sheet.songs.join(' '));
        const charts = await (await own(sheet.dataset.charts, { method: 'POST', body })).text();
        window.fetch = (url, how) => String(url) === sheet.dataset.charts ? Promise.resolve({ ok: true, text: () => Promise.resolve(charts) }) : own(url, how);
      });
      await press('#charts-sheet .chart-tile:has(input)');
      if (!await page.$('#charts-sheet .chart-tile input:checked')) await press('#charts-sheet .chart-tile');
      await press('#charts-sheet [data-price]');
      await type('#price-panel [name=price]', '400');
      await page.focus('#price-panel [value=set]');
      await press('#price-panel [value=set]');
      await page.waitForFunction(() => document.getElementById('price-panel').hidden, { timeout: 8000 });
      await pause(300);
      check(`${tag} so it is when they come at once`, await back(), await focused());
    };
    // What a lock is chosen from is the page's as it is now: a quest that was just put in is there without the page loaded again, and
    // the sheet of items opens with nothing ticked.
    scenes.fresh = async () => {
      const ticks = () => page.$$eval('#items-sheet input:checked', all => all.length);
      const offered = () => page.$eval('#lock-sheet [name=rule][value=quest]', b => b.closest('label').checkVisibility());
      const item = async () => { await press('#game-locks .goal-foot a[data-sheet=items-sheet]'); const was = await ticks(); await press('#items-sheet .item-tile'); await press('#items-sheet [data-of-picks]'); await page.waitForSelector('#lock-sheet[open]'); return was; };
      const away = async () => { for (let i = 0; i < 3 && await page.$(OPEN); i++) { await page.keyboard.press('Escape'); await pause(400); } };
      await at('/game', 'nothing');
      await item();
      check(`${tag} without a quest none is offered to a lock`, !await offered());
      await away();
      await press('#place-weekly .flip-key');
      await page.waitForSelector('#place-weekly .flip-key[aria-checked=true]', { timeout: 8000 });
      check(`${tag} the items open with nothing ticked`, await item() === 0);
      check(`${tag} a quest just put in is offered at once`, await offered());
      await away();
      // What a choice brings with it is seen, above the sheet's foot.
      await press('#game-mails .goal-foot .btn-primary');
      await type(`#mail-line-${en() ? 'en' : 'ko'}`, en() ? 'Game night' : '게임하는 밤');
      await press('#mail-sheet [data-next]');
      await press('#mail-sheet [data-next]');
      await press('#mail-sheet label:has([name=when][value=at])');
      await pause(700);
      const seen = await page.evaluate(() => { const f = document.querySelector('#mail-sheet [name=at]').getBoundingClientRect(), foot = document.querySelector('#mail-sheet .sheet-foot').getBoundingClientRect(); return [f.top, f.bottom, foot.top].map(Math.round); });
      check(`${tag} the field a choice brings is in view`, seen[1] > seen[0] && seen[1] <= seen[2], seen.join());
    };
    // What only one quest opens goes with it: the question names it, and unlocks it with the same press; left, it is a fault on the page.
    scenes.only = async () => {
      const lost = () => page.evaluate(() => [...document.querySelectorAll('#game-locks .no-way')].map(e => e.textContent.trim()).join());
      await at('/game', 'some');
      await press('#place-weekly .place-open');
      await page.evaluate(() => { [...document.querySelectorAll('#line-weekly .turns li')].find(li => li.querySelector('.own-mark')).querySelector('a').id = 'the-one'; });
      await press('#the-one');
      await press('#quest-sheet [name=action][value=delete]');
      await says('the question names what only it opens', '#ask[open] .ask-more', 'Long Way Home');
      await shot('only');
      await yes();
      await says('the song is unlocked with it', '.flash, .sheet-said', en() ? 'Unlocked Long Way Home too' : 'Long Way Home의 잠금도 해제');
      check(`${tag} nothing is left that nobody can open`, await lost() === '', await lost());
      await at('/game', 'some');
      await press('#place-weekly .flip-key');
      await says('a place asks as well', '#ask[open]', 'Long Way Home');
      await press('#ask .ask-also');
      await yes();
      await says('left locked it is said as a fault', '#game-locks .no-way', en() ? 'Nothing opens it' : '열 방법이 없음');
      await measure('a lock nobody can open');
      await press('#game-locks .lock-group');
      await page.waitForSelector('#locks-sheet details[open] .lost-why', { timeout: 4000 }).then(() => check(`${tag} one press leads to it and says why`, true), () => check(`${tag} one press leads to it and says why`, false));
      await at('/songs');
      await says('the songs\' list says it too', '#song-12 .song-state .no-way, .song-state .no-way', en() ? 'Nothing opens it' : '열 방법이 없음');
      await at('/game');
      await press('#place-weekly .flip-key');
      await page.waitForSelector('#place-weekly:not(.off)');
      check(`${tag} on again it can be opened`, await lost() === '', await lost());
    };
    // A mail that is planned: changed in its own form, as it was written, then not sent.
    scenes.planned = async () => {
      const code = en() ? 'en' : 'ko';
      await at('/game', 'some');
      await press('#game-mails .mails li:nth-child(1) a');
      await press('#mails-all details[open] [data-sheet=mail-sheet]');
      const line = await page.$eval(`#mail-line-${code}`, f => f.value);
      check(`${tag} a planned mail's form has its words`, line.length > 3, line);
      await type(`#mail-line-${code}`, en() ? 'A gift for the eve' : '이브의 선물');
      await measure('a planned mail, changed');
      await press('#mail-sheet [data-now]');
      await page.waitForFunction(() => !document.querySelector('#mail-sheet[open]'), { timeout: 8000 }).then(() => check(`${tag} a planned mail is saved`, true), () => check(`${tag} a planned mail is saved`, false, 'the sheet stays'));
      await says('the list has its new words', '#game-mails .mails', en() ? 'A gift for the eve' : '이브의 선물');
      // (The mails' sheet is still there under the form, the mail unfolded in it.)
      await press('#mails-all details[open] [value=stop]');
      await yes();
      await says('not sent, it says so', '#mails-all', en() ? 'Not sent' : '보내지 않음');
    };
    // Two admins at once: what somebody else changed meanwhile is not written over unseen.
    scenes.two = async () => {
      await at('/songs', 'some');
      await press('#song-2 .song-state button');
      await page.evaluate(async () => {
        const form = new FormData();
        form.append('csrf', document.querySelector('#lock-form [name=csrf]').value);
        for (const [name, value] of [['action', 'lock'], ['target', 'song:2'], ['rule', 'level'], ['level', '33'], ['mode', 'any']]) form.append(name, value);
        await fetch(document.querySelector('#lock-form').getAttribute('action'), { method: 'POST', body: form });
      });
      await press('#lock-sheet .sheet-foot .btn-primary');
      await says('another admin\'s change is said', OPEN, en() ? 'Another admin changed this' : '다른 관리자가 변경');
      await says('and is on the page', '#song-2 .song-state', '33');
      await measure('a lock that another admin changed');
      await press('#lock-sheet .sheet-foot .btn-primary');
      await closed('pressed again');
      await says('it is kept as it is here', '#song-2 .song-state', '5,000');
    };
    // A new season, by its name: how many players and plays go is in the question, whose key waits for the word.
    scenes.season = async () => {
      await at('/server');
      await press('#season .btn-danger');
      await says('a new season says how many players go', '#ask[open]', en() ? '16 players' : '플레이어 16명');
      await says('and asks for its own name to be typed', '#ask[open] .ask-type', en() ? 'new season' : '새 시즌');
      check(`${tag} its key waits for the word`, await page.$eval('#ask [value=yes]', b => b.disabled));
      await measure('a new season, asked');
      await shot('season');
      await page.keyboard.press('Escape');
      await pause(200);
      await page.click('label[for=part-logs]');
      await page.click('label[for=part-recordings]');
      await press('#data .data-go .btn-danger');
      await says('what is ticked is named in the question', '#ask[open] .ask-more', en() ? 'Recordings, Logs' : '녹화, 로그');
      await page.keyboard.press('Escape');
    };
    // On a server with many plays for how many players a lock is open comes after the page: its place is kept, and nothing moves when it is there.
    scenes.late = async () => {
      await page.goto(`${A}/looks/some?late`, { waitUntil: 'domcontentloaded' });
      let free, held = new Promise(done => { free = done; });
      const keep = async r => { if (/locks\/(open|look\?wait)/.test(r.url())) await held; r.continue(); };
      await page.setRequestInterception(true);
      page.on('request', keep);
      const places = () => page.evaluate(() => [...document.querySelectorAll('main *, dialog[open] *')].filter(e => e.checkVisibility() && !e.closest('svg, .share-bar')).map(e => {
        const at = e.getBoundingClientRect();
        return [at.x, at.y + scrollY, at.width, at.height].map(n => Math.round(n * 4) / 4).join(' ');
      }));
      const coming = () => page.$$eval('.coming', all => all.filter(e => e.checkVisibility()).length);
      const comes = async (label, words) => {
        await page.evaluate(() => document.fonts.ready);
        await pause(500);
        const there = await coming(), was = await places();
        check(`${tag} ${label}: there are numbers to come`, there > 0, there);
        check(`${tag} ${label}: a place says nothing yet`, await page.$$eval('.coming', all => all.every(e => getComputedStyle(e).color === 'rgba(0, 0, 0, 0)' && e.ariaHidden === 'true')));
        await measure(`${label}, its numbers to come`);
        await shot(`late-${label.replace(/\W+/g, '-')}`);
        free();
        await page.waitForFunction(() => !document.querySelector('.coming, [data-coming]'), { timeout: 15000 }).catch(() => {});
        check(`${tag} ${label}: all of them came`, await coming() === 0, await coming());
        const now = await places();
        check(`${tag} ${label}: nothing moved`, was.length === now.length && was.every((at, i) => at === now[i]), was.map((at, i) => [at, now[i]]).filter(([x, y]) => x !== y).slice(0, 3).join(' ; '));
        check(`${tag} ${label}: in words`, words.test(await page.evaluate(() => ([...document.querySelectorAll('dialog[open]')].pop() || document.querySelector('main')).innerText)));
        await measure(`${label}, its numbers there`);
        held = new Promise(done => { free = done; });
      };
      const open = en() ? /Unlocked for \d+ of \d+/ : /\d+명 중 \d+명에게 열림/;
      try {
        await page.goto(`${A}/songs`, { waitUntil: 'load' });
        await comes('the songs', open);
        await page.goto(`${A}/game`, { waitUntil: 'load' });
        await comes('the locks on the page', open);
        await page.goto(`${A}/game`, { waitUntil: 'load' });
        await press('#game-locks .goal-foot a[data-sheet=locks-sheet]');
        await comes('the locks', open);
        // A lock in its sheet, changed: the number of the new one comes after the rest of its look.
        await page.evaluate(() => document.querySelector('#locks-all .fold:has(.mail-when:not(.no-way)) [data-sheet=lock-sheet]').click());
        await page.waitForSelector('#lock-look .coming', { visible: true, timeout: 8000 });
        await comes('a lock', en() ? /Once locked, \d+ of \d+ players/ : /잠그면 \d+명 중 \d+명에게/);
      } finally {
        free();
        page.off('request', keep);
        await page.setRequestInterception(false);
        await page.goto(`${A}/looks/nothing`, { waitUntil: 'domcontentloaded' });
      }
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

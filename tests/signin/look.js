// The Sign-in page and its steps in a browser, on the admin service with made-up services (tests/signin/stand.py): each
// moment's tiles and details, and every step of adding a service and of changing one, walked with real presses, at a
// laptop's width and a phone's, in both languages. Measured by the pages' own measurers (tests/ui layout.js and spacing.js),
// and held to the page's rules: one main button on the screen, an open sheet on top, the steps' parts following the choice.
// The sign-in pages, the page between a service and this server and the Accounts page's links are look_doors.js's.
//   node look.js [scene ...]     the scenes to look at (none: all). Reads ADMIN, OUT (pictures), UI (tests/ui), LANGS, VIEWS,
//                                SCALE and HEIGHT (the laptop's pictures twice as fine, or higher, for a guide).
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
  { tag: '1280', width: 1280, height: Number(process.env.HEIGHT || 860), scale: Number(process.env.SCALE || 1) },
  { tag: '360', width: 360, height: 780, scale: 2, mobile: true },
  { tag: '768', width: 768, height: 1024, scale: 1, mobile: true },
  { tag: '1024', width: 1024, height: 768, scale: 1 },
  { tag: '1100', width: 1100, height: 800, scale: 1 },
].filter(v => (process.env.VIEWS || '1280,360').split(',').includes(v.tag));
const LANGS = (process.env.LANGS || 'ko,en').split(',');

// A certificate authority's file, as an owner gives it: made up, and good for a hundred years.
const CA = path.join(require('os').tmpdir(), 'example-ca.pem');
fs.writeFileSync(CA, ['-----BEGIN CERTIFICATE-----',
  'MIIBizCCATGgAwIBAgIUVzjBm0oxryuuPVDwXcFY1eF1hYQwCgYIKoZIzj0EAwIw',
  'GjEYMBYGA1UEAwwPRXhhbXBsZSBSb290IENBMCAXDTI2MTIwMzE2MDc0N1oYDzIx',
  'MjYxMTA5MTYwNzQ3WjAaMRgwFgYDVQQDDA9FeGFtcGxlIFJvb3QgQ0EwWTATBgcq',
  'hkjOPQIBBggqhkjOPQMBBwNCAAQTZL7WG/51g8Q/Yb74mhd1QNRSMsc/V2KAriPj',
  'ZKWhjkffP4ItFDKTcw42IkTu88U/Qd1R4gAZCQd1RcUnsSmPo1MwUTAdBgNVHQ4E',
  'FgQUs8vrFYu+lZZfWpm2If5dAhL9vAUwHwYDVR0jBBgwFoAUs8vrFYu+lZZfWpm2',
  'If5dAhL9vAUwDwYDVR0TAQH/BAUwAwEB/zAKBggqhkjOPQQDAgNIADBFAiEAsXC3',
  '5o+hF+1zQBb09Idz0UCFzNvg5OISbSSHn7optigCIAOSVqhVHS1HlEGa1JzW2x4L',
  '4nLhbdHGd5ojYWyegF2w',
  '-----END CERTIFICATE-----', ''].join('\n'));

let failed = 0;
const check = (name, ok, detail = '') => {
  if (!ok || process.env.LOUD) console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : ` (${String(detail).slice(0, 600)})`}`);
  if (ok) passed++; else failed++;
};
let passed = 0;
const pause = ms => new Promise(done => setTimeout(done, ms));

(async () => {
  const browser = await puppeteer.launch({ args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  try {
    const page = await browser.newPage();
    page.on('pageerror', e => check('the page runs without an error of its own', false, e.stack || e));
    await page.goto(`${A}/login`, { waitUntil: 'domcontentloaded' });
    await page.type('input[name=name]', 'admin');
    await page.type('input[name=password]', 'pw');
    await Promise.all([page.waitForNavigation({ waitUntil: 'domcontentloaded' }), page.click('form button[type=submit]')]);

    let tag = '';
    let file = '';
    const lang_of = () => file.split('-')[0];
    const shot = async (name, whole, where = page) => {
      // The bar stays at the top of a whole page's picture, where it stands.
      if (whole) await where.addStyleTag({ content: '.bar { position: static !important; }' });
      await where.screenshot({ path: path.join(OUT, `${name}-${file}.png`), fullPage: !!whole });
    };
    const measure = async (label, where = page, but = []) => {
      await where.addScriptTag({ content: measurers });
      const found = await where.evaluate(() => [...window.layoutAudit(), ...window.spacingAudit()]);
      // With a sheet open, the page darkened behind it is not looked at again.
      const mine = found.filter(f => !/^(a|span|div|p)?\.?(facets|foot-)/.test(f.at) && !but.includes(f.kind));
      check(`${tag} ${label}: the measurers find nothing`, mine.length === 0, mine.slice(0, 6).map(f => `${f.kind} ${f.at} ${f.detail}`).join(' ; '));
    };
    const mains = async label => {
      const found = await page.evaluate(() => {
        const sheet = document.querySelector('dialog.sheet[open]');
        return [...document.querySelectorAll('.btn-primary')].filter(b => {
          const s = getComputedStyle(b), r = b.getBoundingClientRect();
          return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && (!sheet || sheet.contains(b));
        }).length;
      });
      check(`${tag} ${label}: one main button`, found === 1, found);
    };
    const onTop = async label => {
      const hit = await page.evaluate(() => {
        const sheet = document.querySelector('dialog.sheet[open]');
        if (!sheet) return 'no sheet open';
        const r = sheet.getBoundingClientRect();
        return sheet.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)) ? 'sheet' : 'something else';
      });
      check(`${tag} ${label}: the sheet is on top`, hit === 'sheet', hit);
    };
    // A page at a moment, in a window that has typed nothing into its steps yet. The first time after a page before it is read
    // whole: the faces are font-display: optional, so a first visit may draw with the fallback.
    let faces = false;
    const at = async (name, where = '/signin') => {
      await page.goto(`${HOST}/stand/${name}`, { waitUntil: faces ? 'domcontentloaded' : 'networkidle0' });
      faces = true;
      await page.evaluate(() => sessionStorage.clear());
      await page.goto(`${A}${where}`, { waitUntil: 'networkidle0' });
      await page.evaluate(() => document.fonts.ready);
      await pause(120);
    };
    const open = async (sel) => {
      await page.$eval(sel, a => a.scrollIntoView({ block: 'center' }));
      await page.click(sel);
      await pause(320);
    };
    const next = async () => { await page.click('dialog.sheet[open] [data-next]'); await pause(220); };
    const at_step = () => page.$eval('dialog.sheet[open] .on[data-page]', p => p.dataset.page);
    const checked = async () => {
      await page.waitForFunction(() => {
        const w = document.querySelector('dialog.sheet[open] .step.on .check-wrap');
        return w && w.dataset.ok !== '' && w.dataset.state !== 'running';
      }, { timeout: 20000 }).catch(() => {});
      await pause(150);
    };
    const type = async (sel, text) => {
      await page.$eval(`dialog.sheet[open] ${sel}`, f => { f.value = ''; });
      await page.type(`dialog.sheet[open] ${sel}`, text);
    };
    const step = async (name, label, want) => {
      if (want) check(`${tag} ${label}: the step ${want}`, await at_step() === want, await at_step());
      await onTop(label);
      // The steps' line at the head: each number and the name of the one now on it, beside the one before, none over another.
      const line = await page.$$eval('dialog.sheet[open] .sheet-steps li:not([hidden])', all => {
        const parts = all.flatMap(li => [...li.querySelectorAll('.n, .name')]).map(e => e.getBoundingClientRect()).filter(r => r.width);
        const head = all[0].parentElement;
        const end = head.getBoundingClientRect().right - parseFloat(getComputedStyle(head).paddingRight);
        return parts.every((r, i) => r.right <= (i + 1 < parts.length ? parts[i + 1].left : end + 1));
      });
      check(`${tag} ${label}: the steps' line has room`, line);
      await measure(label);
      await mains(label);
      await shot(name);
    };
    const pick = async value => { await page.$eval(`dialog.sheet[open] input[value="${value}"]`, f => f.closest('.pick-card').scrollIntoView({ block: 'center' })); await page.click(`dialog.sheet[open] .pick-card:has(input[value="${value}"]) b`); await pause(120); };
    // What loads the page anew, done and waited for.
    // The page come anew after it: a page of its own, not a step back in the history, which a sheet makes as it closes.
    const anew = async work => {
      await page.evaluate(() => { window.asItWas = true; });
      await work();
      await page.waitForFunction(() => !window.asItWas && document.readyState === 'complete', { timeout: 20000 });
      await page.waitForNetworkIdle({ idleTime: 300 }).catch(() => {});
      await pause(250);
    };
    // The open sheet's one main button.
    const mainButton = async () => (await page.evaluateHandle(() => [...document.querySelectorAll('dialog.sheet[open] .btn-primary')].find(b => b.getClientRects().length))).asElement();
    // Each tile's state, in their order.
    const tiles = () => page.$$eval('.set-tile[data-state]', all => all.map(t => t.dataset.state));
    const toggle = async value => { await page.click(`dialog.sheet[open] .switch:has(input[value="${value}"]) .track`); await pause(150); };

    const scenes = {
      // The tiles of each moment.
      tiles: async () => {
        for (const name of ['none', 'one', 'three', 'trouble', 'unfinished', 'seven']) {
          await at(name);
          await measure(`tiles ${name}`);
          await mains(`tiles ${name}`);
          await shot(`signin-tiles-${name}`, true);
        }
      },
      // The bar with all it can have: the version by the name, every page, the light of a game server that does not answer.
      // One row from 1241 px, two below, and on a phone, upright and on its side, the pages in even rows.
      bar: async () => {
        await at('dark');
        const own = page.viewport();
        for (const width of own.width >= 1000 ? [1280, 1241, 1240, 861, 744, 721, 640] : [own.width]) {
          await page.setViewport({ ...own, width, height: width > 720 || own.mobile ? own.height : 360 });
          await pause(150);
          const off = await page.evaluate(() => {
            const bar = document.querySelector('.bar'), all = [...bar.querySelectorAll('.nav.pages > a')], r = e => e.getBoundingClientRect();
            const tops = [...new Set(all.map(a => Math.round(r(a).top)))], end = r(bar.querySelector('.bar-end')), nav = r(all[0].parentElement);
            const rows = tops.map(t => all.filter(a => Math.round(r(a).top) === t)), wide = innerWidth > 720;
            const found = [];
            if (!bar.querySelector('.server-ver b') || !bar.querySelector('.state.down')) found.push('no version or no light');
            if (document.documentElement.scrollWidth > innerWidth) found.push(`the page is ${document.documentElement.scrollWidth} wide`);
            if (wide && rows.length > 1) found.push(`${rows.length} rows`);
            // Nothing over another, and nothing past the row's own end.
            if (all.some((a, i) => i && r(a).left < r(all[i - 1]).right - 0.5 && r(a).top === r(all[i - 1]).top)) found.push('two names over each other');
            if (Math.max(...all.map(a => r(a).right)) > innerWidth - 4) found.push('a name at the screen\'s edge');
            if (Math.abs(nav.top - end.top) < 20 && Math.max(...all.map(a => r(a).right)) > end.left - 8) found.push(`${Math.round(end.left - Math.max(...all.map(a => r(a).right)))} px before the light`);
            if (all.some(a => a.scrollWidth > a.clientWidth + 1)) found.push('a name cut');
            // A phone's rows end where the first does.
            if (!wide && rows.some(row => Math.abs(r(row[row.length - 1]).right - r(rows[0][rows[0].length - 1]).right) > 1)) found.push('rows of different widths');
            return found;
          });
          check(`${tag} bar at ${width}: all of it has room`, !off.length, off.join(', '));
          await page.screenshot({ path: path.join(OUT, `signin-bar-${width}-${lang_of()}.png`), clip: { x: 0, y: 0, width, height: width > 720 ? 110 : 190 } });
        }
        await page.setViewport(own);
      },
      // A service's details: OpenID Connect's, a directory's with its authority, one that does not answer, one with nothing yet.
      details: async () => {
        for (const [name, id, word] of [['three', 'keycloak', 'keycloak'], ['three', 'ad', 'directory'], ['three', 'google', 'new'], ['trouble', 'ad', 'down']]) {
          await at(name);
          await open(`.tile-more[aria-controls="way-${id}-more-wrap"]`);
          await measure(`details ${word}`);
          await shot(`signin-details-${word}`, true);
          // Its place among the sign-in pages' buttons: on a phone its words on one line, its buttons under them as wide as the others.
          // The one directory has no order.
          const row = await page.$eval(`#way-${id}-more-wrap .set-acts`, acts => {
            const order = acts.querySelector('.order'), r = e => e.getBoundingClientRect();
            if (!order) return 'none';
            const words = order.querySelector('span'), keys = [...order.querySelectorAll('button')], other = acts.querySelector(':scope > form button');
            const lines = Math.round(r(words).height / parseFloat(getComputedStyle(words).lineHeight));
            const under = keys.every(k => r(k).top >= r(words).bottom), wide = keys.every(k => Math.abs(r(k).width - r(other).width) < 1);
            return `${lines} line${keys.every(k => r(k).right <= r(acts).right + 0.5) ? '' : ', past the end'}${innerWidth < 700 ? `${under ? ', under' : ''}${wide ? ', as wide' : ''}` : ''}`;
          });
          const want = id === 'ad' ? 'none' : page.viewport().width < 700 ? '1 line, under, as wide' : '1 line';
          check(`${tag} details ${word}: the order's words and buttons`, row === want, row);
        }
      },
      // Adding Keycloak, step by step, with the groups and the admin pages chosen on the way.
      add: async () => {
        await at('none');
        await open('[data-sheet="sheet-add"]');
        await step('signin-add-1-service', 'add service', 'service');
        await next();
        check(`${tag} add: no service chosen is said`, !!(await page.$('dialog.sheet[open] .field-error')));
        await shot('signin-add-1-service-none-chosen');
        await pick('keycloak');
        await shot('signin-add-1-service-chosen');
        await next();
        await step('signin-add-2-where', 'add where', 'where');
        await next();
        const empty = await page.$$eval('dialog.sheet[open] .step.on .field-error', all => all.map(e => e.textContent));
        check(`${tag} add: every empty field is said, in the same words`, empty.length === 2 && new Set(empty).size === 1, empty);
        await shot('signin-add-2-where-empty');
        // The realm's address copied whole has both answers: each comes into its own field.
        await type('input[name=keycloak_address]', 'https://auth.example.com/realms/main%20hall/.well-known/openid-configuration');
        await page.keyboard.press('Tab');
        const parts = await page.$$eval('dialog.sheet[open] .step.on input[name^=keycloak_]', all => all.filter(f => f.type !== 'hidden').map(f => f.value).join(' | '));
        check(`${tag} add: the realm is read from an address copied whole`, parts === 'https://auth.example.com | main hall', parts);
        await type('input[name=keycloak_address]', 'https://auth.example.com');
        await type('input[name=keycloak_realm]', 'studio');
        // (The red edge of the empty field fades.)
        await pause(300);
        await shot('signin-add-2-where-typed');
        // Enter goes on, as Next does.
        await page.keyboard.press('Enter');
        await pause(250);
        await step('signin-add-3-client', 'add client', 'client');
        await page.click('dialog.sheet[open] .step.on details summary');
        await pause(120);
        await step('signin-add-3-client-more', 'add client more');
        await page.click('dialog.sheet[open] .step.on details summary');
        await type('input[name=client_id]', 'opendmtq');
        await type('input[name=client_secret]', 'typed-before');
        // Loaded anew before its check: the steps go on where they were, with what was typed but the secret.
        await page.reload({ waitUntil: 'networkidle0' });
        await open('[data-sheet="sheet-add"]');
        const back = await page.$$eval('#add-form', ([f]) => ['preset', 'keycloak_address', 'keycloak_realm', 'client_id', 'client_secret', 'name'].map(n => f.elements[n].value).join(' '));
        check(`${tag} add: loaded anew, what was typed is there, but the secret`, await at_step() === 'client' && back === 'keycloak https://auth.example.com studio opendmtq  Keycloak', back);
        await type('input[name=client_secret]', 'kq7Yb1vTz0wPn4');
        await shot('signin-add-3-client-typed');
        await next();
        await checked();
        await step('signin-add-4-check', 'add check', 'check');
        await next();
        await step('signin-add-5-who', 'add who', 'who');
        await pick('groups');
        await toggle('admin');
        await type('input[name=groups]', 'dmtq-players, Studio');
        await type('input[name=admins]', 'dmtq-admins');
        await page.$eval('dialog.sheet[open] .sheet-body', b => { b.scrollTop = 0; });
        await step('signin-add-5-who-groups', 'add who groups', 'who');
        await page.$eval('dialog.sheet[open] .sheet-body', b => { b.scrollTop = b.scrollHeight; });
        await pause(80);
        await shot('signin-add-5-who-groups-foot');
        // No place chosen: said under the places.
        for (const v of ['site', 'launcher', 'admin']) await toggle(v);
        await next();
        check(`${tag} add: no place chosen is said`, !!(await page.$('dialog.sheet[open] .switches .field-error')));
        await shot('signin-add-5-who-nowhere');
        for (const v of ['site', 'launcher', 'admin']) await toggle(v);
        await next();
        await step('signin-add-6-go', 'add go', 'go');
        // Its sign-in can be tried before anyone sees it; then it is turned on, and the page comes as it is now.
        check(`${tag} add: a trial sign-in is there before it is turned on`, !!(await page.$('dialog.sheet[open] .step.on button[name=step][value=try]')));
        await anew(async () => (await mainButton()).click());
        check(`${tag} add: its tile is there, in use`, (await tiles()).join() === 'on', await tiles());
        await measure('added');
        await shot('signin-add-7-done', true);
        await open('[data-sheet="sheet-add"]');
        await pick('keycloak');
        await next();
        await type('input[name=keycloak_address]', 'http://auth.example.com');
        await type('input[name=keycloak_realm]', 'studio');
        await next();
        await type('input[name=client_id]', 'opendmtq');
        await type('input[name=client_secret]', 'x');
        await next();
        await page.waitForSelector('dialog.sheet[open] .step.on .field-error', { timeout: 10000 }).catch(() => {});
        await pause(200);
        await step('signin-add-8-refused', 'add refused', 'where');
        check(`${tag} add: what the server refuses is said beside its field`, !!(await page.$('dialog.sheet[open] .step.on .field:has(input[name=keycloak_address]) .field-error')));
      },
      // Steps closed after their check: the tile that goes on from there, its steps with what was typed, and its way out.
      unfinished: async () => {
        await at('none');
        await open('[data-sheet="sheet-add"]');
        await pick('keycloak');
        await next();
        await type('input[name=keycloak_address]', 'https://auth.example.com');
        await type('input[name=keycloak_realm]', 'studio');
        await next();
        await type('input[name=client_id]', 'opendmtq');
        await type('input[name=client_secret]', 'kq7Yb1vTz0wPn4');
        await next();
        await checked();
        await anew(() => page.click('dialog.sheet[open] .sheet-close'));
        check(`${tag} unfinished: closed after its check, its tile is there`, (await tiles()).join() === 'unfinished', await tiles());
        await measure('unfinished');
        await shot('signin-unfinished-1-tile', true);
        await open('.set-tile[data-state=unfinished] [data-sheet]');
        await step('signin-unfinished-2-who', 'unfinished who', 'who');
        // Back to its first step: the check is looked at again on the way.
        await page.click('dialog.sheet[open] [data-back]');
        await checked();
        for (let i = 0; i < 2; i++) { await page.click('dialog.sheet[open] [data-back]'); await pause(150); }
        await step('signin-unfinished-2-where', 'unfinished where', 'where');
        const dash = await page.$eval('dialog.sheet[open] .sheet-steps li:not([hidden])', li => getComputedStyle(li, '::before').content);
        check(`${tag} unfinished: no line leads into its first step`, dash === 'none', dash);
        const typed = await page.$eval('dialog.sheet[open] input[name=keycloak_address]', f => f.value);
        check(`${tag} unfinished: what was typed is there`, typed === 'https://auth.example.com', typed);
        await next();
        await step('signin-unfinished-3-client', 'unfinished client', 'client');
        await next();
        await checked();
        await next();
        await next();
        await step('signin-unfinished-4-go', 'unfinished go', 'go');
        await at('unfinished');
        // Asked first: what was entered goes with it.
        await page.click('.set-tile[data-state=unfinished] .btn-danger');
        await page.waitForSelector('#ask[open]');
        await pause(200);
        await shot('signin-unfinished-5-remove');
        await anew(() => page.click('#ask [value=yes]'));
        check(`${tag} unfinished: removed, its tile is gone`, (await tiles()).join() === 'on', await tiles());
      },
      // Adding a directory: its own steps, one person looked up, the summary with its line.
      directory: async () => {
        await at('none');
        await open('[data-sheet="sheet-add"]');
        await pick('ad');
        await next();
        await step('signin-add-ad-2-where', 'ad where', 'where_ldap');
        const example = await page.$eval('dialog.sheet[open] input[name=host]', f => f.placeholder);
        check(`${tag} directory: its own example of an address`, example === 'dc1.corp.example', example);
        await next();
        // The empty address is said under it, and the port's box stays beside it.
        const [drop, told] = await page.$eval('dialog.sheet[open] .step.on', s => [s.querySelector('input[name=port]').getBoundingClientRect().top - s.querySelector('input[name=host]').getBoundingClientRect().top,
          s.querySelector('.field-error') && s.querySelector('.field-error').textContent]);
        check(`${tag} directory: the port stays beside an empty address`, Math.abs(drop) < 1 && told === await page.$eval('#add-form input[name=bind_dn]', f => f.dataset.bad), [drop, told]);
        await shot('signin-add-ad-2-where-empty');
        await type('input[name=host]', 'dc1.corp.example');
        await next();
        await step('signin-add-ad-3-account', 'ad account', 'account');
        await page.click('dialog.sheet[open] .step.on details summary');
        await pause(120);
        await step('signin-add-ad-3-account-more', 'ad account more');
        await type('input[name=bind_dn]', 'dmtq@corp.example');
        await type('input[name=bind_password]', 'Summer-rain-42');
        await next();
        await checked();
        await step('signin-add-ad-4-check', 'ad check', 'check_ldap');
        // A person is looked up under the field that asks for them: one who is not there is an answer, and stops nothing.
        for (const [login, word, state] of [['nobody.here', 'nobody', 'bad'], ['t.cho', 'disabled', 'bad'], ['dohyun.lee', 'person', 'ok']]) {
          await type('input[name=try_login]', login);
          await page.click('dialog.sheet[open] .try-one button');
          await pause(300);
          await checked();
          await step(`signin-add-ad-4-check-${word}`, `ad ${word}`, 'check_ldap');
          const found = await page.$$eval('dialog.sheet[open] .step.on .person-found li', all => all.map(li => li.className));
          const goes = await page.$eval('dialog.sheet[open] [data-next]', b => !b.disabled);
          check(`${tag} directory: ${word} is said under the field, and the steps go on`, found.join() === `c-${state}` && goes, found);
        }
        await next();
        // Two groups of one name: said where it was typed, before the next step, with the places of both.
        await pick('groups');
        await type('input[name=groups]', 'dmtq-players, Studio');
        await next();
        await page.waitForSelector('dialog.sheet[open] .step.on .places', { timeout: 10000 }).catch(() => {});
        await pause(200);
        await step('signin-add-ad-7-which', 'ad which group', 'who');
        const places = await page.$$eval('dialog.sheet[open] .step.on .places .choice', all => all.map(c => c.textContent.trim()));
        check(`${tag} directory: two groups of one name, both places to choose from`, places.length === 2 && places.every(p => p.startsWith('CN=Studio,')), places);
        await next();
        check(`${tag} directory: none of them chosen is said`, !!(await page.$('dialog.sheet[open] .step.on .field-error')));
        await page.click('dialog.sheet[open] .step.on .places .choice:last-child');
        await pause(150);
        check(`${tag} directory: one chosen is the answer`, !(await page.$('dialog.sheet[open] .step.on .field-error')));
        await shot('signin-add-ad-7-which-chosen');
        await next();
        await page.waitForSelector('dialog.sheet[open] .step.on[data-page=go]', { timeout: 10000 }).catch(() => {});
        await step('signin-add-ad-6-go', 'ad go', 'go');
        await anew(async () => (await mainButton()).click());
        check(`${tag} directory: added`, (await tiles()).join() === 'on', await tiles());
        await page.click('.tile-more');
        await pause(300);
        await measure('ad details');
        await shot('signin-add-ad-8-details', true);
      },
      // Where a check stops: nothing there, an authority not known (and its certificate given), a wrong secret.
      stops: async () => {
        const fill = async (host, secret) => {
          await at('none');
          await open('[data-sheet="sheet-add"]');
          await pick('keycloak');
          await next();
          await type('input[name=keycloak_address]', `https://${host}`);
          await type('input[name=keycloak_realm]', 'studio');
          await next();
          await type('input[name=client_id]', 'opendmtq');
          await type('input[name=client_secret]', secret);
          await next();
          await checked();
        };
        // The list's one button is the step that puts it right, where there is one, and Check again beside it.
        const buttons = () => page.$$eval('dialog.sheet[open] .step.on .check-acts button', all => all.filter(b => b.getClientRects().length).map(b => `${b.dataset.put || 'again'} ${b.classList.contains('btn') ? 'button' : 'link'}`).join());
        const offers = async (word, want) => { const got = await buttons(); check(`${tag} stop ${word}: ${want}`, got === want, got); };
        await fill('down.example.com', 'x');
        await step('signin-stop-no-answer', 'stop no answer', 'check');
        await offers('no answer', 'again button');
        await fill('auth.example.com', 'wrong');
        await step('signin-stop-client', 'stop client', 'check');
        await offers('client', 'client button,again link');
        await page.click('dialog.sheet[open] .step.on button[data-put=client]');
        await pause(200);
        check(`${tag} stop client: its button leads to the secret`, await at_step() === 'client', await at_step());
        await fill('elsewhere.example.com', 'x');
        await step('signin-stop-return', 'stop return', 'check');
        await offers('return', 'return button,again link');
        await page.click('dialog.sheet[open] .step.on button[data-put=return]');
        await pause(200);
        check(`${tag} stop return: its button leads to the redirect address`, await at_step() === 'where', await at_step());
        // Registered there, with nothing changed here: the check is asked again by itself on the way back to it.
        let asked = 0;
        const counts = r => { if (r.method() === 'POST') asked++; };
        page.on('request', counts);
        await next();
        check(`${tag} stop return: nothing is asked before its step`, asked === 0, asked);
        await next();
        await checked();
        check(`${tag} stop return: come to again, it is checked again, once`, await at_step() === 'check' && asked === 1, [await at_step(), asked]);
        page.off('request', counts);
        await fill('tls.elsewhere.example.com', 'x');
        await step('signin-stop-authority', 'stop authority', 'check');
        await offers('authority', 'certs button,again link');
        await page.click('dialog.sheet[open] .step.on button[data-put=certs]');
        await pause(200);
        await step('signin-stop-certs', 'stop certs', 'certs');
        await page.click('dialog.sheet[open] .step.on details summary');
        await pause(120);
        await step('signin-stop-certs-client', 'stop certs client');
        // Loaded anew at the check: the secret and the file are not kept, so that the steps go on at the first one that had either,
        // and nothing is asked before they are there again.
        await (await page.$('dialog.sheet[open] .step.on input[name=ca_file]')).uploadFile(CA);
        await next();
        await checked();
        await offers('return after the authority', 'return button,again link');
        let sent = 0;
        page.on('request', r => { if (r.method() === 'POST') sent++; });
        await page.reload({ waitUntil: 'networkidle0' });
        await open('[data-sheet="sheet-add"]');
        check(`${tag} loaded anew: the steps go on where the secret was`, await at_step() === 'client' && sent === 0, [await at_step(), sent]);
        await shot('signin-stop-again-client');
        await type('input[name=client_secret]', 'kq7Yb1vTz0wPn4');
        await next();
        check(`${tag} loaded anew: then where the file was`, await at_step() === 'certs' && sent === 0, [await at_step(), sent]);
      },
      // The other presets' addresses, and what a service takes where this server's address does not fit it.
      where: async () => {
        for (const [name, list] of [['none', ['entra', 'google', 'authentik', 'adfs', 'okta', 'oidc']], ['lan', ['google', 'entra']]]) {
          for (const preset of list) {
            await at(name === 'lan' ? 'lan' : 'none');
            await open('[data-sheet="sheet-add"]');
            await pick(preset);
            await next();
            await step(`signin-where-${preset}${name === 'lan' ? '-lan' : ''}`, `where ${preset} ${name}`, 'where');
          }
        }
        // Google's people: a company's domain in place of groups.
        await at('none');
        await open('[data-sheet="sheet-add"]');
        await pick('google');
        await next();
        await next();
        await type('input[name=client_id]', '401822-dmtq.apps.googleusercontent.com');
        await type('input[name=client_secret]', 'made-up-secret-1');
        await next();
        await checked();
        await next();
        await pick('domain');
        await type('input[name=domain]', 'corp.example');
        await step('signin-where-google-who', 'google who', 'who');
        await next();
        await step('signin-where-google-go', 'google go', 'go');
        // Microsoft's own words for the client.
        await at('none');
        await open('[data-sheet="sheet-add"]');
        await pick('entra');
        await next();
        await type('input[name=entra_tenant]', '8f0c2a41-5b7e-4d39-9a16-2c53d7e0b4f8');
        await next();
        await step('signin-where-entra-client', 'entra client', 'client');
      },
      // Changing one: what changes, the connection's last page, the people, the name; and a secret to type again.
      change: async () => {
        await at('three');
        await open('#way-keycloak [data-sheet]');
        await step('signin-change-1-what', 'change what', 'what');
        await next(); await next(); await next(); await checked(); await next();
        await step('signin-change-2-apply', 'change apply', 'apply');
        await anew(async () => (await mainButton()).click());
        check(`${tag} change: kept, said on the page as it is now`, (await tiles()).join() === 'on,on,on' && !!(await page.$('.flash.ok, .flash-ok')), await tiles());
        // One place later among the buttons of the sign-in pages (the directory between them has none), with its details still open and
        // the keyboard on the button that is at hand now: the one back.
        await at('three');
        await open('.tile-more[aria-controls="way-keycloak-more-wrap"]');
        await anew(() => page.click('#way-keycloak-more-wrap .set-acts form:has(input[value=down]) button'));
        const order = await page.$$eval('.set-tile[data-state]', all => all.map(t => t.id).join());
        check(`${tag} order: one place later, its details open`, order === 'way-ad,way-google,way-keycloak' && await page.$eval('#way-keycloak-more-wrap', w => !w.hidden), order);
        const held = await page.evaluate(() => { const f = document.activeElement.closest('form'); return f ? `${f.elements.service.value} ${f.elements.action.value}` : document.activeElement.tagName; });
        check(`${tag} order: the keyboard stays with it`, held === 'keycloak up', held);
        const seen = await page.$eval('#way-keycloak', e => { const r = e.getBoundingClientRect(); return e.classList.contains('moved') && r.top >= 0 && r.top < innerHeight - 60; });
        check(`${tag} order: the moved tile is on the screen`, seen);
        await shot('signin-order-moved');
        // A certificate that is kept: taken out, and kept after all, before anything is saved.
        await at('three');
        await open('#way-ad [data-sheet]');
        await next(); await next(); await next();
        await step('signin-change-9-certs', 'change certs', 'certs');
        const kept = () => page.$eval('dialog.sheet[open] .step.on [data-drop]', d => `${d.querySelector('[data-name]').textContent} | ${d.querySelector('[data-out]').textContent}`);
        const before = await kept();
        await page.click('dialog.sheet[open] .step.on [data-out]');
        await pause(150);
        const out = await kept();
        // Its path's field, left empty, is none then, and not the one that was kept.
        const left = () => page.$eval('dialog.sheet[open] .step.on [data-drop] input.path', f => f.placeholder === f.dataset.keeps);
        const gone = !(await left());
        await shot('signin-change-9-certs-out');
        await page.click('dialog.sheet[open] .step.on [data-out]');
        await pause(150);
        check(`${tag} change: a kept certificate is taken out, and kept after all`, out !== before && await kept() === before && gone && await left(), [before, out, gone]);
        await at('three');
        await open('#way-ad [data-sheet]');
        await pick('who');
        await next();
        await step('signin-change-3-who', 'change who', 'who');
        await next();
        await step('signin-change-4-name', 'change name', 'name');
        // Another address: its secret again, beside its field, and whose the linked accounts are.
        await at('three');
        await open('#way-keycloak [data-sheet]');
        await next();
        await type('input[name=keycloak_address]', 'https://id.example.net');
        await next(); await next();
        await page.waitForSelector('dialog.sheet[open] .step.on .field-error', { timeout: 10000 }).catch(() => {});
        await pause(200);
        await step('signin-change-7-again', 'change secret again', 'client');
        check(`${tag} change: a secret saved for another address is asked for in its place`, !!(await page.$('dialog.sheet[open] .step.on .field:has(input[name=client_secret]) .field-error')));
        await type('input[name=client_secret]', 'Nw41xKe8pTz7Qs');
        await next();
        await checked();
        await next();
        await step('signin-change-8-links', 'change links', 'links');
        await next();
        check(`${tag} change: neither answer chosen is said`, !!(await page.$('dialog.sheet[open] .step.on .field-error')));
        await shot('signin-change-8-links-none');
        await pick('keep');
        await next();
        await anew(async () => (await mainButton()).click());
        check(`${tag} change: kept at its new address`, !!(await page.$('.flash.ok, .flash-ok')) && (await page.$eval('#way-keycloak', e => e.textContent)).includes('id.example.net'));
        await at('trouble');
        await open('#way-entra [data-sheet]');
        await step('signin-change-5-secret', 'change secret', 'client');
        await at('password');
        await open('#way-ad [data-sheet]');
        await step('signin-change-6-password', 'change password', 'account');
      },
    };
    const extra = path.join(__dirname, 'look_doors.js');
    if (fs.existsSync(extra)) require(extra)({ scenes, page, at, open, next, step, shot, measure, mains, check, pause, HOST, A, tagged: () => tag });
    for (const lang of LANGS) {
      for (const v of VIEWS) {
        await page.setViewport({ width: v.width, height: v.height, deviceScaleFactor: v.scale, isMobile: !!v.mobile, hasTouch: !!v.mobile });
        await page.setCookie({ name: 'opendmtq_lang', value: lang, url: HOST });
        tag = `${lang} ${v.tag}`;
        file = `${lang}-${v.tag}`;
        for (const [name, look] of Object.entries(scenes)) {
          if (only.length && !only.includes(name)) continue;
          const began = Date.now();
          try { await look(); } catch (e) { check(`${tag} ${name}: walked to its end`, false, e.stack || e); }
          console.log(`${tag} ${name}: ${Math.round((Date.now() - began) / 1000)} s`);
        }
      }
    }
  } finally {
    await browser.close();
  }
  console.log(`${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
})().catch(e => { console.log(`FAIL the look itself (${String(e).slice(0, 300)})`); process.exit(2); });

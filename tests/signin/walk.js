// Sign-in services from nothing to people signed in, in a real browser against the real services tests/signin/run.sh
// started: the owner adds Keycloak and an OpenLDAP on the Sign-in page as it is served, tries the one and looks a person up
// in the other, then people sign in at each door with them, read why where they may not, and the owner removes one again.
// What each request of it answers is check.py's and doors.py's; here the pages, their script and the services' own pages are
// one way, pressed and typed as a person does it.
//   node walk.js      Reads HOME_URL (the server), PEOPLES_PASSWORD, ADMIN_PASSWORD, CA (the authority's certificate), OUT
//                     (a picture where something failed), UI (tests/ui).
// Prints PASS and FAIL lines; exit status 1 when one failed.
const puppeteer = require('puppeteer');
const fs = require('fs');
const path = require('path');
const os = require('os');
const crypto = require('crypto');

const HOME = process.env.HOME_URL;
const PASSWORD = process.env.PEOPLES_PASSWORD;
const UI = process.env.UI || '/ui';
const measurers = `${fs.readFileSync(path.join(UI, 'layout.js'), 'utf8')}\n${fs.readFileSync(path.join(UI, 'spacing.js'), 'utf8')}`;
const pause = ms => new Promise(done => setTimeout(done, ms));
// How long a page or a service has to answer on a runner with much else to do.
const LONG = 30000;

let failed = 0;
const check = (name, ok, detail = '') => {
  console.log(`${ok ? 'PASS' : 'FAIL'} walk: ${name}${ok ? '' : ` (${String(detail).replace(/\s+/g, ' ').slice(0, 400)})`}`);
  if (!ok) failed++;
};

(async () => {
  // The services' certificates are of the run's own authority, which no browser knows.
  const browser = await puppeteer.launch({ ignoreHTTPSErrors: true, args: ['--no-sandbox', '--disable-dev-shm-usage', '--ignore-certificate-errors'] });
  let last = null;
  // Someone with a browser of their own: no cookie of anyone else's.
  const person = async () => {
    const own = await (browser.createBrowserContext || browser.createIncognitoBrowserContext).call(browser);
    const page = await own.newPage();
    await page.setViewport({ width: 1280, height: 860 });
    page.setDefaultTimeout(LONG);
    page.on('pageerror', e => check('a page runs without an error of its own', false, e.stack || e));
    page.own = own;
    last = page;
    return page;
  };
  const text = (page, sel = 'body') => page.$eval(sel, e => e.innerText).catch(() => '');
  // What leads to another page, done and waited for, whatever pages are on the way.
  const leads = async (page, work, where) => {
    await work();
    await page.waitForFunction(w => document.readyState === 'complete' && location.href.includes(w), { timeout: LONG }, where).catch(() => {});
    await pause(300);
    return page.url();
  };
  const go = (page, at) => page.goto(HOME + at, { waitUntil: 'networkidle0', timeout: LONG });
  // At Keycloak's own page.
  const at_keycloak = async (page, who, where) => {
    await page.waitForSelector('#username', { timeout: LONG });
    await page.type('#username', who);
    await page.type('#password', PASSWORD);
    return leads(page, () => page.click('#kc-login'), where);
  };
  // Another account there: its form comes with the name of who is signed in, and a button to an empty one.
  const another = async (page, button, who, where) => {
    await leads(page, () => page.click(button), '/realms/');
    check('another account there is asked for', !!(await page.$('#password')), page.url());
    await leads(page, () => page.click('#reset-login'), '/realms/');
    await page.waitForSelector('#username', { visible: true, timeout: LONG });
    return at_keycloak(page, who, where);
  };
  const with_button = async (page, at, name) => {
    await go(page, at);
    const words = await page.$$eval('.way-button', all => all.map(b => b.innerText.trim()));
    check(`${at}: the button of ${name}`, words.some(w => w.includes(name)), words.join(', '));
    const button = (await page.evaluateHandle(n => [...document.querySelectorAll('.way-button')].find(b => b.innerText.includes(n)), name)).asElement();
    if (button) await button.click();
  };

  // The sheet that is open.
  const S = 'dialog.sheet[open]';
  let owner = null;
  const next = async () => { await owner.click(`${S} [data-next]`); await pause(250); };
  const type = async (name, value) => {
    await owner.$eval(`${S} [name=${name}]`, f => { f.value = ''; });
    await owner.type(`${S} [name=${name}]`, value);
  };
  const at_step = () => owner.$eval(`${S} .on[data-page]`, p => p.dataset.page).catch(() => 'no step');
  const pick = async value => { await owner.$eval(`${S} .pick-card:has(input[value="${value}"]) b`, b => { b.scrollIntoView({ block: 'center' }); b.click(); }); await pause(150); };
  const toggle = async value => { await owner.$eval(`${S} .switch:has(input[value="${value}"]) .track`, t => { t.scrollIntoView({ block: 'center' }); t.click(); }); await pause(150); };
  // What the check found, once it is over: its state and its lines.
  const checked = async () => {
    await owner.waitForFunction(sel => { const w = document.querySelector(`${sel} .step.on .check-wrap`); return w && w.dataset.ok !== '' && w.dataset.state !== 'running'; }, { timeout: LONG }, S).catch(() => {});
    await pause(200);
    return owner.$eval(`${S} .step.on .check-wrap`, w => ({ ok: w.dataset.ok, state: w.dataset.state, words: w.innerText })).catch(() => ({ words: 'no check' }));
  };
  // The check stopped at the certificate's authority: its file given in the step the button leads to, as it is dropped there;
  // a file before it that is none (wrong), which is said under its box and is in the way of nothing after it.
  const authority = async wrong => {
    const stopped = await checked();
    check('the check stops at an authority this server does not know, and says so', stopped.words.includes('authority'), stopped.words);
    await owner.click(`${S} .step.on [data-add=certs]`);
    await pause(250);
    if (wrong) {
      await (await owner.$(`${S} .step.on input[type=file]`)).uploadFile(wrong);
      await next();
      await owner.waitForSelector(`${S} .step.on .field-error`, { timeout: LONG }).catch(() => {});
      const box = await owner.$eval(`${S} .step.on [data-drop]`, d => ({ at: d.closest('[data-page]').dataset.page, named: d.querySelector('[data-name]').textContent, shown: !!d.querySelector('.pem-box').getClientRects().length, why: d.querySelector('.field-error')?.textContent }));
      check('a file that is no certificate is said under its box, which keeps its name', box.at === 'certs' && box.shown && box.named.startsWith(path.basename(wrong)) && box.why === 'There is no certificate in it.', JSON.stringify(box));
      if (process.env.OUT) await owner.screenshot({ path: path.join(process.env.OUT, 'walk-wrong-file.png') });
    }
    await (await owner.$(`${S} .step.on input[type=file]`)).uploadFile(process.env.CA);
    await pause(300);
    await next();
    return checked();
  };
  const turn_on = async () => {
    const main = (await owner.evaluateHandle(sel => [...document.querySelectorAll(`${sel} .btn-primary`)].find(b => b.getClientRects().length), S)).asElement();
    await Promise.all([owner.waitForNavigation({ waitUntil: 'networkidle0', timeout: LONG }).catch(() => {}), main.click()]);
    await pause(300);
  };
  const tiles = () => owner.$$eval('.set-tile[data-state]', all => all.map(t => `${t.querySelector('h2, h3, .tile-name')?.innerText.trim() || ''}:${t.dataset.state}`));
  const measured = async label => {
    await owner.addScriptTag({ content: measurers });
    const found = (await owner.evaluate(() => [...window.layoutAudit(), ...window.spacingAudit()])).filter(f => !/^(a|span|div|p)?\.?(facets|foot-)/.test(f.at));
    check(`${label}: the measurers find nothing`, !found.length, found.slice(0, 4).map(f => `${f.kind} ${f.at} ${f.detail}`).join(' ; '));
  };

  try {
    // ---- the owner, on a server without a service
    owner = await person();
    await go(owner, '/opendmtq/login.php');
    check('without a service the sign-in page has no other way', !(await owner.$('.way-button')));
    await go(owner, '/opendmtq/admin/login');
    await owner.type('input[name=name]', 'admin');
    await owner.type('input[name=password]', process.env.ADMIN_PASSWORD);
    await leads(owner, () => owner.click('form button[type=submit]'), '/opendmtq/admin/');
    await go(owner, '/opendmtq/admin/signin');
    check('the Sign-in page has the server\'s own accounts alone', (await tiles()).length === 0, await tiles());

    // ---- Keycloak, step by step
    await owner.click('[data-sheet="sheet-add"]');
    await pause(400);
    await pick('keycloak');
    await next();
    const back = await text(owner, `${S} .step.on .copy-box code`);
    check('its redirect address is shown before anything is kept', back === `${HOME}/opendmtq/sso/callback/keycloak`, back);
    await type('keycloak_address', 'https://id.example.test');
    await type('keycloak_realm', 'main');
    await next();
    await type('client_id', 'opendmtq');
    await type('client_secret', 'opendmtq-client-secret');
    await next();
    // (The file beside it on many a server: its key.)
    const key = path.join(os.tmpdir(), 'id.example.test.key');
    fs.writeFileSync(key, crypto.generateKeyPairSync('ec', { namedCurve: 'P-256' }).privateKey.export({ type: 'pkcs8', format: 'pem' }));
    const through = await authority(key);
    check('with that authority\'s certificate every line of the check passes', through.state === 'ok' || through.ok === '1', JSON.stringify(through));
    await next();
    check('then who may sign in is asked', await at_step() === 'who', await at_step());
    await pick('groups');
    await toggle('admin');
    await type('groups', '/players, /players/regulars');
    await type('admins', 'opendmtq-admins');
    await next();
    check('then it is ready to turn on', await at_step() === 'go', await at_step());
    // One sign-in of the owner's own, in a window of its own, before anyone sees it.
    const [trial] = await Promise.all([
      new Promise(done => browser.once('targetcreated', async t => done(await t.page()))),
      owner.click(`${S} .step.on button[name=step][value=try]`),
    ]);
    trial.setDefaultTimeout(LONG);
    last = trial;
    await at_keycloak(trial, 'juno', '/opendmtq/sso/');
    const said = await text(trial);
    check('the owner\'s trial goes there and back, and says who it was', said.includes('The sign-in works') && said.includes('juno'), said);
    await trial.close();
    last = owner;
    await turn_on();
    check('turned on, its tile is there, in use', (await tiles()).join().endsWith(':on'), await tiles());
    await measured('the page with Keycloak');

    // ---- a directory, with one person looked up
    await owner.click('[data-sheet="sheet-add"]');
    await pause(400);
    await pick('openldap');
    await next();
    await type('host', 'ldap.example.test');
    await next();
    await type('bind_dn', 'cn=reader,ou=services,dc=example,dc=test');
    await type('bind_password', PASSWORD);
    await next();
    const reached = await authority();
    check('the directory\'s check passes', reached.state === 'ok' || reached.ok === '1', JSON.stringify(reached));
    const look_up = async who => {
      await type('try_login', who);
      await owner.click(`${S} .try-one button`);
      // The answer about them stands under the field, whoever was asked for before.
      await owner.waitForFunction((sel, login) => document.querySelector(sel)?.innerText.includes(login), { timeout: LONG }, `${S} .step.on .person-found`, who).catch(() => {});
      await checked();
      return text(owner, `${S} .step.on .person-found`);
    };
    const nobody = await look_up('nobody-here');
    check('an ID that nobody has is said, and is in the way of nothing', nobody.includes('nobody-here') && !(await owner.$eval(`${S} [data-next]`, b => b.disabled)), nobody);
    const someone = await look_up('hara');
    check('one person is looked up by their ID', someone.includes('hara'), someone);
    // Closed here and gone on with from its tile: after the check it passed.
    await Promise.all([owner.waitForNavigation({ waitUntil: 'networkidle0', timeout: LONG }).catch(() => {}), owner.click(`${S} [data-close]`)]);
    check('closed before its end, it is a tile that says so', (await tiles()).join().endsWith(':unfinished'), await tiles());
    await owner.$$eval('.set-tile[data-state=unfinished] [data-sheet]', all => all[0].click());
    await pause(400);
    check('its steps go on after the check', await at_step() === 'who', await at_step());
    await next();
    check('the directory is ready to turn on', await at_step() === 'go', await at_step());
    await turn_on();
    check('both are there, in use', (await tiles()).length === 2 && (await tiles()).every(t => t.endsWith(':on')), await tiles());

    // ---- people, at the players' site
    const player = await person();
    await with_button(player, '/opendmtq/login.php?next=%2Fopendmtq%2Franking.php', 'Keycloak');
    const landed = await at_keycloak(player, 'juno', '/opendmtq/ranking.php');
    check('a player comes back signed in, on the page they asked for', landed.startsWith(`${HOME}/opendmtq/ranking.php`) && (await text(player)).includes('juno'), landed);
    await go(player, '/opendmtq/me.php?tab=account');
    check('MY PAGE says what the account signs in with', (await text(player)).includes('Keycloak'), await text(player, 'main'));

    const outsider = await person();
    await with_button(outsider, '/opendmtq/login.php?next=%2Fopendmtq%2Franking.php', 'Keycloak');
    await at_keycloak(outsider, 'mina', '/opendmtq/sso/');
    const why = await text(outsider);
    check('who is in no group that may sign in reads so, with the way back', why.includes('mina of Keycloak may not sign in to this server.') && why.includes('Sign in again'), why);
    // Keycloak would let the same person in again by itself.
    const other = await another(outsider, 'main:not([hidden]) .way-button', 'juno', `${HOME}/opendmtq/`);
    check('and somebody else signs in with it, on the page that was asked for', other.startsWith(`${HOME}/opendmtq/ranking.php`) && (await text(outsider)).includes('juno'), other);

    const typed = await person();
    await go(typed, '/opendmtq/login.php');
    const form = await text(typed);
    check('the form says that the directory\'s ID and password work too', form.includes('OpenLDAP'), form);
    await typed.type('form.signin-form input:not([type=hidden]):not([type=password])', 'hara');
    await typed.type('input[type=password]', PASSWORD);
    await leads(typed, () => typed.keyboard.press('Enter'), '/opendmtq/');
    check('a directory\'s person is signed in by the server\'s own form', (await text(typed)).includes('hara') && !(await typed.$('input[type=password]')), typed.url());

    // ---- what stopped working, put right from its tile
    last = owner;
    await go(owner, '/opendmtq/admin/signin');
    const tile = '.set-tile[data-state]';
    const id = (await owner.$eval(tile, t => t.id)).slice(4);
    const asked = [];
    owner.on('request', r => { if (r.method() === 'POST' && /name="step"\r\n\r\ncheck/.test(r.postData() || '')) asked.push(r.url()); });
    await owner.click(`#way-${id} [data-sheet]`);
    await pause(400);
    for (let n = 0; n < 3; n++) await next();
    check('its certificate has a step of its own now', await at_step() === 'certs', await at_step());
    await next();
    await checked();
    // Back, a path in place of the kept file and none typed: what is kept stays, and the check is made again all the same.
    const once = asked.length;
    await owner.click(`${S} [data-back]`);
    await pause(200);
    // (The path is offered where the server reads the server PC's files. The page does the same with it there, so it is asked for here.)
    await owner.$eval(`${S} .step.on [data-way]`, b => { b.hidden = b.parentElement.hidden = false; });
    await owner.click(`${S} .step.on [data-way]`);
    await pause(150);
    await next();
    const anew = await checked();
    check('another way to give a certificate is checked again, and a path left empty keeps the saved one',
      asked.length === once + 1 && (anew.state === 'ok' || anew.ok === '1'), JSON.stringify([once, asked.length, anew]));
    await owner.click(`${S} [data-close]`);
    await pause(200);
    // The secret is another at Keycloak: kept here with the old one, as it is once somebody there made a new one.
    await owner.evaluate(async sheet => {
      const form = [...document.querySelectorAll(`#${sheet} form`)].find(f => f.elements.client_secret);
      const body = new FormData(form);
      body.set('client_secret', 'the-one-before');
      await fetch(location.href, { method: 'POST', body });
    }, `sheet-${id}`);
    await go(owner, '/opendmtq/admin/signin');
    await owner.click(`#way-${id} .tile-more`);
    await pause(400);
    await owner.click(`#way-${id}-more form:has(input[name=action][value=test]) button`);
    await owner.waitForFunction(sel => document.querySelector(sel).dataset.state === 'down', { timeout: LONG }, `#way-${id}`).catch(() => {});
    await pause(300);
    const broken = await owner.$eval(`#way-${id}`, t => ({ words: t.innerText, at: t.querySelector('.tile-foot [data-sheet]')?.dataset.at, button: t.querySelector('.tile-foot .btn').innerText.trim() }));
    check('a tile whose secret is wrong says so, with Change for it', broken.words.includes('Cannot connect') && broken.button === 'Change' && broken.at === 'client', JSON.stringify(broken));
    await owner.click(`#way-${id} .tile-foot [data-sheet]`);
    await pause(400);
    check('which opens at the secret', await at_step() === 'client', await at_step());
    await type('client_secret', 'opendmtq-client-secret');
    await next();
    if (await at_step() === 'certs') await next();
    const mended = await checked();
    check('the check passes with the right one', mended.state === 'ok' || mended.ok === '1', JSON.stringify(mended));
    await next();
    await turn_on();
    check('and its tile is in use at once', (await owner.$eval(`#way-${id}`, t => t.dataset.state)) === 'on', await tiles());

    // ---- an admin, by their group there
    const admin = outsider;
    await with_button(admin, '/opendmtq/admin/login', 'Keycloak');
    await admin.waitForSelector('[role=alert]', { timeout: LONG });
    const none = await text(admin);
    check('who has no admin rights reads so at the form', none.includes('juno') && none.includes('Sign in with another account'), none);
    await another(admin, '.way-button', 'sena', '/opendmtq/admin/');
    check('who is in the admins\' group is on the admin pages', !!(await admin.$('.bar nav a')) && !admin.url().includes('login'), admin.url());
    await go(admin, '/opendmtq/admin/accounts');
    const rows = await text(admin, 'table.accounts');
    check('the accounts have their people, and the admin\'s rights their end', ['juno', 'hara', 'sena'].every(w => rows.includes(w)) && /Keycloak, until \d{4}-\d\d-\d\d/.test(rows), rows);

    // ---- removed again
    last = owner;
    await go(owner, '/opendmtq/admin/signin');
    await owner.$$eval('.tile-more', all => all[0].click());
    await pause(400);
    await owner.$$eval('.btn-danger', all => all.find(b => b.getClientRects().length && b.innerText.trim() === 'Remove').click());
    await pause(400);
    await Promise.all([owner.waitForNavigation({ waitUntil: 'networkidle0', timeout: LONG }).catch(() => {}), owner.click('#ask [value=yes]')]);
    await pause(300);
    check('one removed, the other stays', (await tiles()).length === 1, await tiles());
    const later = await person();
    await go(later, '/opendmtq/login.php');
    check('its button is gone from the sign-in page', !(await later.$('.way-button')), await text(later));
  } catch (e) {
    check('went through to its end', false, e.stack || e);
  }
  if (failed && last && process.env.OUT) await last.screenshot({ path: path.join(process.env.OUT, 'walk-failed.png'), fullPage: true }).catch(() => {});
  await browser.close();
  process.exit(failed ? 1 : 0);
})();

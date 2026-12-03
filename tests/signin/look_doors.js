// The sign-in pages and what hangs on them, for look.js: the admin pages' own and the site's with none, one, three and seven
// services and with a directory, and what they say when a sign-in does not go through; the page between a service and this
// server in each state; the Accounts page's links. Adds its scenes to look.js's.
module.exports = ({ scenes, page, at, open, next, step, shot, measure, mains, check, pause, HOST, A, tagged }) => {
  // The admin pages' sign-in page is for a browser that is not signed in: another one beside, with the same size and language.
  const outside = async work => {
    const context = await (page.browser().createBrowserContext || page.browser().createIncognitoBrowserContext).call(page.browser());
    const own = await context.newPage();
    await own.setViewport(page.viewport());
    await own.setCookie(...(await page.cookies(HOST)).filter(c => c.name === 'opendmtq_lang').map(c => ({ name: c.name, value: c.value, url: HOST })));
    try { await work(own); } finally { await context.close(); }
  };
  const see = async (own, url, name, label, whole = true) => {
    await own.goto(url, { waitUntil: 'networkidle0' });
    // Again in a new browser: the faces are font-display: optional, so a first visit may draw with the fallback.
    if (!own.faces) await own.goto(own.url(), { waitUntil: 'networkidle0' });
    own.faces = true;
    await own.evaluate(() => document.fonts.ready);
    await pause(120);
    await measure(label, own);
    await shot(name, whole, own);
  };
  scenes.door = async () => {
    await outside(async own => {
      for (const [moment, word] of [['none', '0'], ['one', '1'], ['trio', '3-directory'], ['seven', '7'], ['ldap', 'directory'], ['eight', '7-directory']]) {
        await page.goto(`${HOST}/stand/${moment}`, { waitUntil: 'domcontentloaded' });
        await see(own, `${A}/login`, `door-admin-${word}`, `admin sign-in ${word}`);
      }
    });
  };
  scenes.said = async () => {
    await page.goto(`${HOST}/stand/three`, { waitUntil: 'domcontentloaded' });
    for (const why of ['rules_refuse', 'not_admin', 'timeout', 'rights_by_service']) {
      await outside(async own => {
        await own.goto(`${A}/login`, { waitUntil: 'networkidle0' });
        await own.goto(`${HOST}/stand-said/${why}`, { waitUntil: 'networkidle0' });
        await own.evaluate(() => document.fonts.ready);
        await pause(120);
        await measure(`admin sign-in says ${why}`, own);
        await shot(`door-admin-says-${why.replace(/_/g, '-')}`, true, own);
      });
    }
  };
  // The players' site, on the server's own image (SITE): its services and its one account by tests/signin/stand.php.
  if (process.env.SITE) scenes.site = async () => {
    const SITE = process.env.SITE, at = `${SITE}/opendmtq/login.php`;
    const there = async (own, moment, more = '') => {
      await own.setCookie(...(await own.cookies(HOST)).filter(c => c.name === 'opendmtq_lang').map(c => ({ name: c.name, value: c.value, url: SITE })));
      await own.goto(`${SITE}/opendmtq/stand.php?m=${moment}${more}`, { waitUntil: 'networkidle0' });
    };
    await outside(async own => {
      for (const [moment, word] of [['none', '0'], ['one', '1'], ['trio', '3-directory'], ['seven', '7'], ['ldap', 'directory']]) {
        await there(own, moment);
        await see(own, at, `door-site-${word}`, `site sign-in ${word}`);
      }
    });
    // A directory's person whose sign-in does not go through, told in the form itself.
    for (const [login, word] of [['seoyeon', 'rules'], ['dohyun.lee', 'locked'], ['t.cho', 'stopped'], ['haneul.kim', 'account'], ['jiho', 'down']]) {
      await outside(async own => {
        await there(own, 'trio');
        await own.goto(at, { waitUntil: 'networkidle0' });
        await own.type('#signin-user', login);
        await own.type('#signin-password', 'not-it-1');
        await Promise.all([own.waitForNavigation({ waitUntil: 'networkidle0' }), own.click('.signin-form button[type=submit]')]);
        await own.evaluate(() => document.fonts.ready);
        await pause(120);
        const said = await own.$eval('.signin .error', p => p.textContent).catch(() => '');
        check(`${tagged()} site says ${word}`, said.includes('Active Directory'), said);
        await measure(`site sign-in says ${word}`, own);
        await shot(`door-site-says-${word}`, true, own);
      });
    }
  };
  // How an account signs in, on its own page: one with no password here, and one with both.
  if (process.env.SITE) scenes.mine = async () => {
    for (const [moment, word] of [['one', 'service'], ['trio', 'both']]) {
      await outside(async own => {
        await own.setCookie(...(await own.cookies(HOST)).map(c => ({ name: c.name, value: c.value, url: process.env.SITE })));
        await own.goto(`${process.env.SITE}/opendmtq/stand.php?m=${moment}&in=1`, { waitUntil: 'networkidle0' });
        await own.goto(own.url(), { waitUntil: 'networkidle0' });
        await own.evaluate(() => document.fonts.ready);
        check(`${tagged()} my page ${word}: signed in`, own.url().includes('me.php'), own.url());
        await measure(`my page ${word}`, own);
        await shot(`door-mine-${word}`, true, own);
      });
    }
  };
  scenes.land = async () => {
    await outside(async own => {
      for (const state of ['hand', 'open', 'refused-rules', 'refused-account', 'refused-late', 'refused-owner', 'tried', 'tried-nowhere', 'tried-return', 'link', 'ask', 'linked',
        'refused-taken', 'refused-nobody', 'refused-waited', 'gone']) {
        await see(own, `${HOST}/stand-land/${state}`, `land-${state}`, `landing ${state}`);
        // One that goes on by itself is gone in a moment; on the others the other language is one press away.
        const other = { ko: 'en', en: 'ko' }[await own.$eval('html', h => h.lang)];
        const there = await own.$(`.lang-switch a[lang=${other}]`);
        check(`${tagged()} landing ${state}: ${['hand', 'open'].includes(state) ? 'no switch' : 'a switch of the language'}`, !!there !== ['hand', 'open'].includes(state));
        if (!there) continue;
        await there.click();
        const shown = await own.$$eval('main', all => all.filter(m => m.getClientRects().length).map(m => m.lang).join());
        // An account's link: whom it would link is named before it does, and whoever is the wrong one has the service asked again.
        const keys = await own.$$eval('main:not([hidden]) :is(.button, .way-button)', all => all.map(b => `${b.form ? b.form.elements.length - 1 : 0}${b.classList.contains('button') ? ' main' : ''}`).join(', '));
        const want = { ask: '2 main, 3', 'refused-taken': '3 main', 'refused-nobody': '3 main', 'refused-waited': '', tried: '3', 'tried-nowhere': '3' }[state];
        if (want !== undefined) check(`${tagged()} landing ${state}: its buttons`, keys === want, keys);
        check(`${tagged()} landing ${state}: the other language, at once`, shown === other && await own.$eval('html', h => h.lang) === other && (await own.title()).includes('OpenDMTQ'), shown);
        await measure(`landing ${state} in the other language`, own);
      }
    });
  };
  scenes.accounts = async () => {
    await at('three', '/accounts');
    await measure('accounts');
    await shot('accounts-linked', true);
    const more = async who => {
      await page.$eval(`#acc-${who.replace('.', '\\.')} .row-more summary`, s => { s.scrollIntoView({ block: 'center' }); s.click(); });
      await pause(300);
    };
    await more('dohyun.lee');
    // The panel floats over the rows under it: what it covers is meant to be.
    await measure('accounts more', page, ['covered']);
    await shot('accounts-more');
    const link = async who => {
      await page.$eval(`#acc-${who.replace('.', '\\.')} [data-sheet="sheet-link"]`, a => a.click());
      await pause(350);
    };
    // Linked to two of the three already: the third alone is there to choose.
    const choices = () => page.$$eval('#sheet-link input[name="service"]', all => all.filter(i => i.closest('.pick-card').getClientRects().length).map(i => `${i.value}${i.checked ? ' chosen' : ''}`).join(', '));
    await link('dohyun.lee');
    const left = await choices();
    check(`${tagged()} a service the account is linked to is no choice`, left === 'google chosen', left);
    await at('three', '/accounts');
    await link('taemin');
    const all = await choices();
    check(`${tagged()} an account linked to none has them all`, all.split(', ').length === 3, all);
    await step('accounts-link-1-service', 'link service', 'service');
    const title = await page.$eval('#sheet-link-title', h => h.textContent);
    check(`${tagged()} the sheet names the account`, title.includes('taemin'), title);
    // At a service of its own page: the link.
    await next();
    await step('accounts-link-2-once', 'link once', 'once');
    await next();
    await page.waitForSelector('.account-made #link-message', { timeout: 10000 }).catch(() => {});
    await pause(300);
    await measure('link made');
    const gap = await page.evaluate(() => document.querySelector('#link-message').getBoundingClientRect().top - document.querySelector('.account-made .meta').getBoundingClientRect().bottom);
    check(`${tagged()} link made: room between the line and the message`, gap >= 10, gap);
    await shot('accounts-link-3-made');
    // In a directory: the person looked up, then linked.
    for (const [login, word] of [['taemin.k', 'found'], ['yuna.s', 'taken'], ['yerin', 'nobody']]) {
      await at('three', '/accounts');
      await link('taemin');
      await page.click('#sheet-link .pick-card:has(input[value="ad"]) b');
      await next();
      if (word === 'found') await step('accounts-link-4-login', 'link login', 'login');
      await page.type('#link-login', login);
      await next();
      await page.waitForFunction(() => { const w = document.querySelector('#link-check'); return w && w.dataset.ok !== '' && w.dataset.state !== 'running'; }, { timeout: 15000 }).catch(() => {});
      await pause(200);
      await step(`accounts-link-5-${word}`, `link ${word}`, 'found');
      const can = await page.$$eval('#sheet-link .btn-primary', all => all.filter(b => b.getClientRects().length).every(b => !b.disabled));
      check(`${tagged()} link ${word}: linked only where there is somebody for it`, can === (word === 'found'), can);
      // An ID that is nobody's, or somebody's who has an account: the button is the one that changes it.
      const acts = await page.$$eval('#sheet-link .step.on .check-acts button', all => all.filter(b => b.getClientRects().length).map(b => `${b.dataset.put || 'again'} ${b.classList.contains('btn') ? 'button' : 'link'}`).join());
      check(`${tagged()} link ${word}: what puts it right`, acts === (word === 'found' ? 'again button' : 'login button,again link'), acts);
      const said = await page.$eval('#sheet-link .step.on .checks .what', e => e.textContent);
      check(`${tagged()} link ${word}: the ID that was looked up`, said === login, said);
      if (word === 'found') continue;
      await page.click('#sheet-link .step.on .check-acts [data-put=login]');
      await pause(200);
      check(`${tagged()} link ${word}: its button leads to the ID`, await page.$eval('#sheet-link .on[data-page]', p => p.dataset.page) === 'login');
    }
  };
};

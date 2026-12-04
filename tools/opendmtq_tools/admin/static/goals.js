// The Game page, the condition's sheet (the Songs page's and a player's too) and what their sheets have that the settings' sheets do
// not: sheets without steps (data-own) with their tabs and folds, numbers with their keys, a song to pick, the goals of a quest, the
// conditions that go together, and what the player will see of it all, asked of the server as the form changes (data-look) and said
// by the same words as the game's. The sheets with steps are admin.js's.
(() => {
  const $ = (q, from = document) => from.querySelector(q), $$ = (q, from = document) => [...from.querySelectorAll(q)];
  const digits = text => Number(String(text).replace(/\D/g, '')) || 0;
  const commas = n => n.toLocaleString('en-US');

  // ---- what the page had of a thing goes with each change of it (data-seen on its form): changed meanwhile by somebody else, it is left as it
  // is, and the page has the new state and says so
  document.addEventListener('formdata', e => {
    const form = e.target, at = document.getElementById('seen'), sent = e.formData;
    if (!at || form.dataset.seen === undefined) return;
    const all = JSON.parse(at.dataset.of), of = kind => sent.getAll(kind).filter(Boolean).map(n => `${kind}:${n}`);
    const named = [...sent.getAll('target').flatMap(box => box.split(' ')), ...of('quest'), ...of('mail'), form.dataset.seen];
    for (const name of new Set(named)) if (name) sent.append('seen', `${name} ${all[name] || ''}`);
  });

  // ---- the sheets without steps
  const tab = (sheet, key) => {
    // The place's tab and its page; the first one where none is asked for.
    const tabs = $$('[data-tab-key]', sheet);
    if (!tabs.length) return;
    const now = tabs.find(b => b.dataset.tabKey === key) || tabs.find(b => b.getAttribute('aria-selected') === 'true') || tabs[0];
    for (const b of tabs) {
      b.setAttribute('aria-selected', b === now ? 'true' : 'false');
      b.tabIndex = b === now ? 0 : -1;
    }
    for (const page of $$('[data-tab-page]', sheet)) page.hidden = page.dataset.tabPage !== now.dataset.tabKey;
  };
  const open = (sheet, from) => {
    const at = from && from.dataset.tab;
    tab(sheet, at);
    // A mail or a lock of the list: open, and in sight.
    const fold = at && $(`[data-fold="${CSS.escape(at)}"]`, sheet);
    if (fold) fold.open = true;
    const targets = from && (from.dataset.targets || ('ofPicks' in from.dataset ? ticked(from.closest('[data-picks]')).join(' ') : ''));
    if (targets) aim(sheet, targets.split(' '), from);
    if (from && from.dataset.songs && sheet.dataset.charts) charts(sheet, from.dataset.songs === 'picks' ? ticked(from.closest('[data-picks]')) : [`song:${from.dataset.songs}`]);
    // Over another sheet: that one stays open behind it, and is there again once this one closes.
    sheet.classList.toggle('over', !!$('dialog.sheet[open]'));
    sheetsUp.show(sheet, from);
    // A list that begins narrowed (what is locked for a player): as its keys say.
    for (const search of $$('input[type=search][data-narrow]', sheet)) search.dispatchEvent(new Event('input'));
    if (fold) fold.scrollIntoView({ block: 'nearest' });
  };
  document.addEventListener('click', e => {
    const a = e.target.closest('[data-sheet]');
    const sheet = a && document.getElementById(a.dataset.sheet);
    if (!sheet) return;
    // One with steps opens over this one too; admin.js opens it, here it is filled first.
    if (!('own' in sheet.dataset)) {
      const form = $('form[data-flow-form]', sheet);
      if (form) begin(form, a);
      sheet.classList.toggle('over', !!$('dialog.sheet[open]'));
      return;
    }
    e.preventDefault();
    open(sheet, a);
  }, true);
  for (const sheet of $$('dialog.sheet[data-own]')) {
    $('[data-close]', sheet).addEventListener('click', () => sheetsUp.leave(sheet));
    for (const b of $$('[data-tab-key]', sheet)) b.addEventListener('click', () => { tab(sheet, b.dataset.tabKey); $('.sheet-body', sheet).scrollTop = 0; });
    // The arrow keys go along the tabs.
    sheet.addEventListener('keydown', e => {
      const b = e.target.closest('[data-tab-key]');
      const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (!b || !step) return;
      const tabs = $$('[data-tab-key]', sheet), next = tabs[(tabs.indexOf(b) + step + tabs.length) % tabs.length];
      tab(sheet, next.dataset.tabKey);
      next.focus();
    });
  }
  // Parts that came anew from a change made in place: the tab shown stays the one shown, and the sheet whose form was sent closes
  // where its work is done with it.
  document.addEventListener('odq:swapped', e => {
    for (const sheet of $$('dialog.sheet[data-own][open]')) tab(sheet);
    // What was open in a part that came anew is open again.
    for (const key of folds) for (const one of $$(`[data-fold="${CSS.escape(key)}"]`)) one.open = true;
    const form = e.detail && e.detail.form, sheet = form && form.closest('dialog[data-own]');
    if (sheet && refused(form)) told(form, refused(form));
    else if (sheet && 'closeAfter' in form.dataset) sheet.close();
    pressed();
    // A quest that was moved keeps the keyboard's place, at its own key.
    if (form && 'moves' in form.dataset && moved) {
      const keys = $$(`[name=move][value^="${CSS.escape(moved[0])}:"]`), key = keys.find(b => b.value === moved.join(':') && !b.disabled) || keys.find(b => !b.disabled);
      if (key) key.focus({ preventScroll: true });
      moved = null;
    }
    // A list that came anew stands where it stood.
    if (!form || !refused(form)) for (const [sheet, at] of stood) if (sheet.open) $('.sheet-body', sheet).scrollTop = at;
  });
  let moved = null, stood = [];
  document.addEventListener('submit', () => { stood = $$('dialog.sheet[open]').filter(sheet => $('.sheet-body', sheet)).map(sheet => [sheet, $('.sheet-body', sheet).scrollTop]); }, true);
  document.addEventListener('click', e => { const b = e.target.closest('[name=move]'); if (b) moved = b.value.split(':'); }, true);
  let folds = [];
  document.addEventListener('submit', () => { folds = $$('[data-fold][open]').map(one => one.dataset.fold); }, true);

  // ---- what was unlocked, and the key that locks it again: at the page's foot for as long as the page is there, in an open sheet's foot
  // while that is over it
  const undos = document.createElement('div');
  undos.className = 'undo-bars';
  const undoHere = () => {
    const sheet = sheetsUp.top(), foot = sheet && ($('.sheet-foot', sheet));
    let into = undos;
    if (sheet) {
      into = $('.sheet-undo', sheet) || Object.assign(document.createElement('div'), { className: 'sheet-undo' });
      if (!into.isConnected) { if (foot) foot.before(into); else sheet.append(into); }
    } else if (!undos.isConnected) document.body.append(undos);
    for (const one of $$('form[data-undo]')) if (one.parentElement !== into) into.append(one);
    for (const old of $$('.sheet-undo')) if (!old.childElementCount) old.remove();
    document.body.classList.toggle('undoing', undos.isConnected && undos.childElementCount > 0);
  };
  for (const sheet of $$('dialog.sheet')) sheet.addEventListener('close', () => setTimeout(undoHere));
  document.addEventListener('odq:swapped', e => {
    const { form, doc } = e.detail || {};
    // Locked again: its line is done with. (Refused: it stays, and the page says why.)
    if (form && 'undo' in form.dataset && !$('.flash.bad[data-said]', doc)) form.remove();
    for (const one of doc ? $$('form[data-undo]', doc) : []) document.body.append(document.importNode(one, true));
    setTimeout(() => {
      undoHere();
      // Unlocked in a sheet, its group is gone from there with the key that was pressed: the keyboard goes on at the one that undoes it.
      const sheet = sheetsUp.top(), key = sheet && $('.sheet-undo form:last-child [value=again]', sheet);
      if (key && form && !form.isConnected && !('undo' in form.dataset)) key.focus({ preventScroll: true });
    });
  });
  document.addEventListener('click', e => { const b = e.target.closest('[data-undo-out]'); if (b) { b.closest('form').remove(); undoHere(); } });
  undoHere();

  // Enter in a field does what the sheet's main button does, not the first one the form has.
  document.addEventListener('keydown', e => {
    if (e.key !== 'Enter' || e.isComposing || !e.target.matches('dialog[data-own] form input')) return;
    const main = $('.btn-primary', e.target.form);
    if (!main || main === e.target) return;
    e.preventDefault();
    if (!main.disabled) e.target.form.requestSubmit(main);
  });

  // ---- what the server does not keep as it is, said at its field; about none of the form's, over the sheet's buttons
  const refused = form => { const w = $('[data-wrong][data-form]'); return w && w.dataset.form === form.id ? { field: w.dataset.field, words: w.dataset.words } : null; };
  const told = (form, wrong, quiet = false) => {
    const field = wrong.field && $$(`[name="${CSS.escape(wrong.field)}"]`, form).find(f => !f.disabled);
    const at = field && (field.type === 'hidden' ? $('button', field.parentElement) : field);
    if (!at || !at.getClientRects().length) {
      // (While a form is being filled only what its fields show is said.)
      if (!quiet) formSays(form, wrong.words, $('.sheet-foot', form.closest('dialog')));
      return;
    }
    const own = at.dataset.bad;
    at.dataset.bad = wrong.words;
    sayWrong(form, at, quiet);
    if (own === undefined) delete at.dataset.bad; else at.dataset.bad = own;
    if (quiet) at.dataset.looked = '';
  };
  // Changed: what was said over the buttons was about the form as it was.
  document.addEventListener('input', e => {
    const foot = e.target.form && e.target.closest('dialog[data-own]') && $('.sheet-foot', e.target.closest('dialog')), says = foot && foot.previousElementSibling;
    if (says && says.matches('.form-says')) says.remove();
  });

  // ---- who did something and when, read as it is opened; the rest of a long list
  document.addEventListener('toggle', async e => {
    const list = e.target.open && $('[data-people]', e.target);
    if (!list || list.children.length) return;
    const r = await fetch(list.dataset.people, { headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' }).catch(() => null);
    if (r && r.ok) list.innerHTML = await r.text();
  }, true);
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-show-rest]');
    if (!b) return;
    const rest = $$('[data-rest]', b.parentElement);
    for (const one of rest) one.hidden = false;
    b.remove();
    $('a', rest[0]).focus({ preventScroll: true });
  });

  // ---- the numbers that take longer to work out than their page (for how many players a lock is open): asked for once the page is there, or has
  // changed, and put where their place is kept (data-coming)
  const came = all => {
    // Each place stays as large as it was: nothing beside or below it moves. All are measured before any is written to: the page is laid out once.
    const places = all.map(([el]) => el.getBoundingClientRect());
    all.forEach(([el, words, part], i) => {
      Object.assign(el.style, { display: 'inline-block', minWidth: `${places[i].width}px`, minHeight: `${places[i].height}px` });
      el.textContent = words;
      el.classList.remove('coming');
      el.removeAttribute('data-coming');
      el.removeAttribute('aria-hidden');
      const bar = el.matches('.share-words') && $('.share-bar i', el.parentElement);
      if (bar) bar.style.width = `${part}%`;
    });
  };
  const come = async () => {
    const from = $('[data-coming-from]'), waiting = () => $$('[data-coming]:not([data-coming=look])');
    if (!from || !waiting().length) return;
    const asked = come.last = Symbol('asked');
    let said = null;
    try {
      const r = await fetch(from.dataset.comingFrom, { headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin', cache: 'no-store' });
      if (r.ok) said = await r.json();
    } catch (_) { /* Away a moment: asked again below. */ }
    // The page has changed since, and asked anew.
    if (come.last !== asked) return;
    if (!said) { setTimeout(() => { if (come.last === asked) come(); }, 10000); return; }
    came(waiting().map(el => [el, ...(said[el.dataset.coming] || ['', 0])]));
  };
  document.addEventListener('odq:swapped', come);
  come();

  // ---- a quest moved along its line with the mouse: where it is let go it stays, sent as its keys send it
  let held = null;
  const rows = list => $$(':scope > li[draggable]', list);
  document.addEventListener('dragstart', e => {
    const li = e.target.closest && e.target.closest('.turns > li[draggable]');
    if (!li) return;
    held = { li, list: li.parentElement, at: rows(li.parentElement).indexOf(li), next: li.nextElementSibling };
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', '');
    requestAnimationFrame(() => li.classList.add('held'));
  });
  document.addEventListener('dragover', e => {
    const li = held && e.target.closest && e.target.closest('.turns > li[draggable]');
    if (!held || !e.target.closest || !held.list.contains(e.target)) return;
    e.preventDefault();
    if (!li || li === held.li) return;
    const box = li.getBoundingClientRect();
    li[e.clientY < box.top + box.height / 2 ? 'before' : 'after'](held.li);
  });
  document.addEventListener('drop', e => { if (held && held.list.contains(e.target)) { e.preventDefault(); held.done = true; } });
  document.addEventListener('dragend', () => {
    if (!held) return;
    const { li, list, at, next, done } = held, by = rows(list).indexOf(li) - at;
    held = null;
    li.classList.remove('held');
    if (!done || !by) { if (next) next.before(li); else list.append(li); return; }
    const form = li.closest('form'), key = Object.assign(document.createElement('button'), { name: 'move', value: `${li.dataset.quest}:${by}`, hidden: true });
    form.append(key);
    form.requestSubmit(key);
    key.remove();
  });

  // ---- numbers: the keys at each side, the ones often wanted, the thousands parted as they are typed
  const setNumber = (field, n) => {
    const value = Math.min(Number(field.dataset.high), Math.max(Number(field.dataset.low), n));
    field.value = commas(value);
    field.dispatchEvent(new Event('input', { bubbles: true }));
  };
  const often = field => {
    for (const b of $$('[data-set]', field.closest('.amount'))) b.classList.toggle('on', digits(b.dataset.set) === digits(field.value));
  };
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-step], [data-set]');
    const field = b && $('.stepper .input', b.closest('.amount'));
    if (!field) return;
    if (b.dataset.set) { setNumber(field, Number(b.dataset.set)); return; }
    // From 1 the steps go to whole ones: 1, 50, 100.
    const step = Number(b.dataset.step), now = digits(field.value);
    setNumber(field, Math.abs(step) > 1 && now % Math.abs(step) ? Math[step > 0 ? 'ceil' : 'floor'](now / Math.abs(step)) * Math.abs(step) : now + step);
  });
  document.addEventListener('input', e => {
    if (!e.target.matches('.stepper .input')) return;
    const field = e.target, n = digits(field.value), end = field.value.length - field.selectionEnd;
    if (field.value !== '') {
      field.value = commas(Math.min(Number(field.dataset.high), n));
      const at = Math.max(0, field.value.length - end);
      if (document.activeElement === field) field.setSelectionRange(at, at);
    }
    often(field);
  });
  // Left empty or too low: the least there is.
  document.addEventListener('focusout', e => { if (e.target.matches('.stepper .input') && digits(e.target.value) < Number(e.target.dataset.low)) setNumber(e.target, 0); });

  // ---- a song to pick
  const shut = but => { for (const list of $$('.song-field > .song-list')) if (list !== but) { $('.song-key', list.parentElement).setAttribute('aria-expanded', 'false'); list.remove(); } };
  const pick = (field, id) => {
    const all = $('#songs-all');
    const li = id && all && $(`li[data-id="${CSS.escape(String(id))}"]`, all.content);
    const now = $('.song-now', field);
    $('input[type=hidden]', field).value = li ? id : '';
    now.textContent = li ? '' : now.dataset.none;
    if (li) now.append($('b', li).cloneNode(true));
    // A gift of what everybody has gives nothing: said beside it.
    if (li && $('.for-all', li) && field.matches('.of-gift')) now.append($('.for-all', li).cloneNode(true));
    if (li && $('img', li)) {
      const img = document.createElement('img');
      img.src = $('img', li).getAttribute('src');
      img.alt = '';
      now.prepend(img);
    }
  };
  document.addEventListener('click', e => {
    const key = e.target.closest('.song-key'), li = e.target.closest('.song-list li');
    if (li) {
      const field = li.closest('.song-field');
      pick(field, li.dataset.id);
      shut();
      $('.song-key', field).focus();
      $('input[type=hidden]', field).dispatchEvent(new Event('change', { bubbles: true }));
      return;
    }
    if (!key) { if (!e.target.closest('.song-list')) shut(); return; }
    const field = key.parentElement, old = $('.song-list', field);
    shut();
    if (old) return;
    const list = document.importNode($('#songs-all').content, true).firstElementChild;
    // (The songs a lock is being made for are not there: they cannot be played while they are locked.)
    for (const own of $$('[data-targets-here] input', field.closest('form'))) {
      const li = own.value.startsWith('song:') && $(`li[data-id="${CSS.escape(own.value.slice(5))}"]`, list);
      if (li) li.remove();
    }
    // One that is gone: only where it is what is asked for now.
    for (const li of $$('li[data-gone]', list)) if (li.dataset.id !== $('input[type=hidden]', field).value) li.remove();
    const none = $('.song-now', field).dataset.none;
    // No song in particular, where that is a choice: the first one of the list.
    if (none) {
      const any = document.createElement('li');
      any.setAttribute('role', 'option');
      any.tabIndex = -1;
      any.dataset.id = any.dataset.k = '';
      any.append(Object.assign(document.createElement('span'), { className: 'gj-none' }), Object.assign(document.createElement('b'), { textContent: none }));
      $('ul', list).prepend(any);
    }
    for (const one of $$('li', list)) one.setAttribute('aria-selected', one.dataset.id === $('input[type=hidden]', field).value ? 'true' : 'false');
    field.append(list);
    key.setAttribute('aria-expanded', 'true');
    const search = $('input[type=search]', list);
    search.addEventListener('input', () => { const q = search.value.trim().toLowerCase(); for (const one of $$('li', list)) one.hidden = !!q && !one.dataset.k.includes(q); });
    search.focus({ preventScroll: true });
    // Over what stands under the field; upward where the window ends under it.
    const box = list.getBoundingClientRect(), body = field.closest('.sheet-body, .sheet-split') || document.documentElement, room = body.getBoundingClientRect();
    if (box.bottom > room.bottom && key.getBoundingClientRect().top - room.top > box.height + 8) list.classList.add('up'); else list.scrollIntoView({ block: 'nearest' });
  });
  document.addEventListener('keydown', e => {
    const list = e.target.closest && e.target.closest('.song-list');
    if (!list) return;
    const rows = $$('li', list).filter(li => !li.hidden), at = rows.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); (rows[at + (e.key === 'ArrowDown' ? 1 : -1)] || (e.key === 'ArrowUp' ? $('input', list) : rows[at])).focus(); }
    else if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); (rows[at] || rows[0])?.click(); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); const key = $('.song-key', list.parentElement); shut(); key.focus(); }
  }, true);

  // ---- players to tick: found by name, counted on their card
  document.addEventListener('input', e => {
    if (!e.target.matches('[data-filter]')) return;
    const q = e.target.value.trim().toLowerCase();
    // (Those picked stay in sight, before the ones that are found.)
    for (const one of $$(e.target.dataset.filter)) {
      const on = $('input', one).checked;
      one.hidden = !!q && !on && !one.dataset.k.includes(q);
      one.classList.toggle('first', !!q && on);
    }
  });
  const counted = form => {
    const says = $('[data-count]', form);
    if (!says) return;
    const n = $$('.player-boxes input:checked', form).length;
    if (!says.dataset.none) says.dataset.none = says.textContent;
    says.textContent = n ? says.dataset.count.replace('{n}', n) : says.dataset.none;
  };

  // ---- a form's parts that go with what is chosen in it (the sheets with steps have admin.js's own for this)
  const chosen = (form, name) => $$(`[name="${CSS.escape(name)}"]`, form).filter(f => !['radio', 'checkbox'].includes(f.type) || f.checked).map(f => f.value);
  const follow = form => {
    for (const part of $$('[data-show]', form)) {
      const [name, wanted] = part.dataset.show.split('=');
      part.hidden = !chosen(form, name).some(v => wanted.split(',').includes(v));
    }
    const many = chosen(form, 'rule').length > 1;
    for (const part of $$('[data-show-many]', form)) part.hidden = !many;
  };

  // ---- a quest's goals
  const only = goal => { for (const one of $$('.goal', goal.parentElement)) one.classList.toggle('shut', one !== goal); };
  const numbered = list => $$('.goal', list).forEach((goal, i) => { $('.goal-n', goal).textContent = i + 1; });
  const addGoal = list => {
    // The next number none of the form's goals has had: their fields' names go with it.
    const n = 1 + Math.max(-1, ...$$('[name^="what_"]', list).map(f => Number(f.name.slice(5))));
    const box = document.createElement('div');
    box.innerHTML = $('#goal-new').innerHTML.replace(/_N\b/g, `_${n}`);
    list.append(box.firstElementChild);
    numbered(list);
    only(list.lastElementChild);
    return n;
  };
  // Each song once: only where a goal is done several times, and on no song in particular.
  const different = form => {
    for (const goal of $$('.goal', form)) {
      const tick = $('[data-different]', goal);
      tick.hidden = digits($('[name^="count_"]', goal).value) < 2 || !!$('[name^="song_"]', goal).value;
    }
  };
  // Every step has its sensible values: Save is there from the first one on, and Next's place has it in the last.
  for (const now of $$('[data-now]')) {
    const sheet = now.closest('dialog');
    now.addEventListener('click', () => { const go = $('.go-inline button', sheet); go.form.requestSubmit(go); });
    sheet.addEventListener('odq:step', e => { now.hidden = !!e.detail.page.dataset.go || 'noneHere' in now.dataset; });
    document.addEventListener('odq:swapped', e => {
      const form = e.detail && e.detail.form;
      if (sheet.open && form && sheet.contains(form) && !refused(form)) sheet.close();
    });
  }
  const roomForGoals = form => { const add = $('[data-goal-add]', form), list = $('[data-goals]', form); if (add) add.hidden = $$('.goal', list).length >= Number(list.dataset.most); };
  document.addEventListener('click', e => {
    const add = e.target.closest('[data-goal-add]'), out = e.target.closest('[data-goal-out]'), says = e.target.closest('.goal-says');
    const form = (add || out || says) && e.target.closest('form');
    if (!form) return;
    if (add) {
      addGoal($('[data-goals]', form));
      $('[data-goals]', form).lastElementChild.scrollIntoView({ block: 'nearest' });
    } else if (out) {
      const list = $('[data-goals]', form);
      out.closest('.goal').remove();
      numbered(list);
      if (!$('.goal:not(.shut)', list)) only(list.lastElementChild);
    } else { only(says.closest('.goal')); return; }
    roomForGoals(form);
    form.dispatchEvent(new Event('change', { bubbles: true }));
  });

  // ---- gifts: so many kinds at most
  const room = form => {
    const gives = $('.gives[data-most]', form);
    if (!gives) return;
    const boxes = $$('input[name=gift]', gives), full = boxes.filter(b => b.checked).length >= Number(gives.dataset.most);
    for (const b of boxes) b.disabled = full && !b.checked;
  };

  // ---- the conditions: locked and nothing else, or one or several
  document.addEventListener('change', e => {
    if (e.target.name !== 'rule') return;
    const boxes = $$('[name=rule]', e.target.form), nobody = boxes.find(b => b.value === 'nobody');
    if (e.target === nobody && nobody.checked) { for (const b of boxes) if (b !== nobody) b.checked = false; }
    else if (boxes.some(b => b !== nobody && b.checked)) nobody.checked = false;
    else nobody.checked = true;
    follow(e.target.form);
  });
  // The field that came with what was chosen is seen, above the sheet's foot.
  document.addEventListener('change', e => {
    const part = e.isTrusted && e.target.checked && e.target.closest('dialog form[data-seen]') && $(`[data-show="${CSS.escape(e.target.name)}=${CSS.escape(e.target.value)}"]`, e.target.form);
    if (part) requestAnimationFrame(() => { if (part.checkVisibility()) part.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); });
  });
  // What the sheet is for now: the songs, charts or items ticked, or the one whose button was pressed.
  // (A box may stand for several: the charts of a LINE and difficulty of all the songs ticked.)
  const ticked = from => $$('input[name=target]:checked', from).flatMap(b => b.value.split(' '));
  // Its condition, where it is locked: the button's own, or that of the one thing ticked.
  const kept = from => {
    if (!('ofPicks' in from.dataset)) return from.dataset.values;
    // (Of several, where all have the same one.)
    const all = $$('input[name=target]:checked', from.closest('[data-picks]')).map(b => b.dataset.values || (b.closest('tr') && $('.song-state .state-key', b.closest('tr')).dataset.values) || '');
    return all.every(one => one === all[0]) && all[0] || undefined;
  };
  const aim = (sheet, targets, from) => {
    const form = $('form', sheet), here = $('[data-targets-here]', form), kind = targets[0].split(':')[0];
    here.replaceChildren(...targets.map(t => Object.assign(document.createElement('input'), { type: 'hidden', name: 'target', value: t })));
    for (const part of $$('[data-for]', form)) {
      const fits = part.dataset.for.split(' ').includes(kind), box = part.matches('input') ? part : $('input', part);
      (part.matches('input') ? part.closest('label') : part).hidden = !fits;
      box.disabled = !fits;
      if (!fits && part.name === 'rule') part.checked = false;
    }
    const now = kept(from), title = $('[data-title]', sheet);
    // (Which one it is stands with its picture.)
    title.textContent = now ? title.dataset.change : targets.length > 1 ? title.dataset[kind].replace('{n}', commas(targets.length)) : title.dataset.one;
    fill(form, now ? JSON.parse(now) : {});
    for (const field of $$('.song-field', form)) {
      const other = targets.includes(`song:${$('input[type=hidden]', field).value}`) && $$('li:not([data-gone])', $('#songs-all').content).find(li => !targets.includes(`song:${li.dataset.id}`));
      if (other) pick(field, other.dataset.id);
    }
    // Something that is locked already: opened here too, and its condition saved.
    const locked = !!now, go = $('[data-locked]', form);
    $('[data-if-locked]', form).hidden = !locked;
    go.dataset.one = go.dataset.one || go.textContent;
    go.textContent = locked ? go.dataset.locked : go.dataset.one;
  };

  // ---- a form filled with what something has now, or back to what it begins with
  const fill = (form, values) => {
    // What it is chosen from, as the page has it now: a quest made since it was loaded, an item that is locked by now.
    for (const list of $$('select[data-options]', form)) list.innerHTML = $(`#${list.dataset.options}`).innerHTML;
    form.reset();
    // What was said of the form before.
    for (const f of $$('[aria-invalid]', form)) unmark(f);
    for (const says of $$(':scope .form-says', form.closest('dialog'))) says.remove();
    for (const f of $$('[data-of-values]', form)) { f.value = values[f.name] ?? ''; if (f.dataset.named) f.dataset.name = values[f.dataset.named] || ''; }
    const list = $('[data-goals]', form);
    if (list) {
      const many = Object.keys(values).filter(k => k.startsWith('what_')).length || 1;
      while ($$('.goal', list).length > 1) list.lastElementChild.remove();
      while ($$('.goal', list).length < many) addGoal(list);
      only(list.firstElementChild);
      numbered(list);
      roomForGoals(form);
    }
    for (const field of $$('.song-field', form)) pick(field, values[$('input[type=hidden]', field).name] ?? $('input[type=hidden]', field).defaultValue);
    for (const f of form.elements) {
      if (!f.name || !(f.name in values) || f.closest('.song-field')) continue;
      const want = [].concat(values[f.name]).map(String);
      if (['radio', 'checkbox'].includes(f.type)) f.checked = want.includes(f.value);
      else f.value = f.closest('.stepper') ? commas(Number(want[0])) : want[0];
      // (One a list does not have any more: its first, as the look of it has it.)
      if (f.tagName === 'SELECT' && f.selectedIndex < 0) f.selectedIndex = 0;
    }
    // What needs something to choose, and is there without it only in a form that has it already.
    for (const tile of $$('[data-had]', form)) tile.hidden = !$('input', tile).checked && !(tile.dataset.had && $('option:not([hidden])', document.getElementById(tile.dataset.had).content));
    // A gift the form has a row for only where there is one, by its name; and the parts folded in, open where they say something.
    for (const part of $$('[data-with]', form)) {
      part.hidden = ![].concat(values.gift || []).includes(part.dataset.with);
      $('[data-with-name]', part).textContent = values[`${part.dataset.with}_name`] || '';
    }
    for (const more of $$('details.more-settings', form)) more.open = $$('input, select', more).some(f => f.type === 'radio' ? f.checked && !f.defaultChecked : f.tagName === 'SELECT' ? !!f.value : false);
    // Several of a kind (the gifts, the conditions): those not named are not chosen.
    for (const field of $$('.stepper .input', form)) often(field);
    form.dispatchEvent(new Event('change', { bubbles: true }));
    form.dispatchEvent(new Event('input', { bubbles: true }));
  };
  const begin = (form, from) => {
    const sheet = form.closest('dialog'), title = $('.sheet-head h2', sheet);
    title.dataset.one = title.dataset.one || title.textContent;
    title.textContent = from.dataset.title || title.dataset.one;
    const values = from.dataset.values ? JSON.parse(from.dataset.values) : {};
    // A new one from a place's own sheet: for that place.
    if ('here' in from.dataset) values.place = $('[data-tab-key][aria-selected=true]', from.closest('dialog')).dataset.tabKey;
    // What is only there for a new one, for the owner's own, or for one of a ready-made line.
    const kind = !values.quest && !values.mail ? 'new' : values.own ? 'own' : 'ready';
    for (const part of $$('[data-if]', sheet)) { part.hidden = !part.dataset.if.split(' ').includes(kind); part.toggleAttribute('data-none-here', part.hidden); }
    // One that is there is saved, a new one sent: the last step's own word.
    for (const step of $$('[data-go-change]', sheet)) {
      step.dataset.goNew = step.dataset.goNew || step.dataset.go;
      step.dataset.go = values.mail ? step.dataset.goChange : step.dataset.goNew;
      $('.go-inline button', step).textContent = step.dataset.go;
    }
    // What only this quest opens is in the question before it goes; taken out of its line it asks for that alone.
    const only = values.only || {};
    for (const b of $$('[data-only]', sheet)) {
      b.dataset.askMore = only.more || '';
      b.dataset.askTick = only.tick || '';
      if (b.dataset.only) { if (only.more) b.dataset.ask = b.dataset.only; else delete b.dataset.ask; }
    }
    fill(form, values);
  };

  // ---- what the player will see, as the form is now
  const waits = new WeakMap();
  const look = form => {
    clearTimeout(waits.get(form));
    waits.set(form, setTimeout(async () => {
      const body = new FormData(form), asked = Symbol('asked');
      look.last = asked;
      let html;
      try {
        const r = await fetch(form.dataset.look, { method: 'POST', body, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' });
        if (!r.ok) return;
        html = await r.text();
      } catch (_) { return; /* away: what it showed last stays */ }
      // A later one was asked for meanwhile: its answer is the one to show.
      if (look.last !== asked) return;
      const into = document.getElementById(form.dataset.lookInto), box = document.createElement('template');
      box.innerHTML = html;
      // What of it the server would not keep, at its field while it is typed; refused whole, what was shown last stays.
      for (const f of $$('[data-looked]', form)) { unmark(f); delete f.dataset.looked; }
      const wrong = $('[data-look-wrong]', box.content);
      if (wrong) told(form, JSON.parse(wrong.dataset.lookWrong), true);
      if (wrong && box.content.childElementCount === 1) return;
      into.replaceChildren(box.content);
      const number = $('[data-coming=look]', into);
      if (number) playersOf(form, body, asked, number);
      // Each goal's own line, and the name that stands where the owner writes none.
      const said = $('[data-lines]', into);
      if (!said) return;
      for (const hint of $$('[data-room-says]', form)) { hint.textContent = said.dataset.room; hint.hidden = !said.dataset.room; }
      const lines = JSON.parse(said.dataset.lines), names = JSON.parse(said.dataset.names);
      $$('[data-goal-line]', form).forEach((b, i) => { b.textContent = lines[i] || b.textContent; });
      for (const code of ['ko', 'en']) { const f = $(`[name="name_${code}"]`, form); if (f) f.placeholder = names[code]; }
    }, 180));
  };
  // A condition nobody has asked yet takes a while on a server with many plays: its number is asked for when the form has stood still.
  const playersOf = async (form, body, asked, number) => {
    await new Promise(done => setTimeout(done, 400));
    if (look.last !== asked) return;
    const r = await fetch(`${form.dataset.look}?wait`, { method: 'POST', body, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' }).catch(() => null);
    const box = document.createElement('template');
    if (r && r.ok) box.innerHTML = await r.text();
    const words = $('.share-words', box.content), bar = $('.share-bar i', box.content);
    if (look.last === asked && words && number.isConnected) came([[number, words.textContent, parseFloat(bar.style.width) || 0]]);
  };
  for (const kind of ['input', 'change']) {
    document.addEventListener(kind, e => {
      const form = e.target.form || (e.target.matches && e.target.matches('form') ? e.target : null);
      if (!form || !form.closest('dialog.sheet')) return;
      if (form.closest('[data-own]')) follow(form);
      room(form);
      counted(form);
      different(form);
      if (form.dataset.look) look(form);
      if ('mail' in form.dataset) mail(form);
    });
  }

  // ---- a mail's picture: small in its field, and in the letter as the players' site has it
  const shown = new WeakMap();
  const pictured = (form, letter) => {
    const input = form.elements.picture, box = input.closest('.pic-field'), file = input.files[0] || null, small = $('img', box), large = $('[data-letter-pic]', letter);
    // The one it has already, where none was chosen in its place.
    const kept = form.elements.picture_kept, had = (!file && kept && kept.value && form.elements.picture_at.value) || '';
    if (shown.get(form) === (file || had)) return;
    shown.set(form, file || had);
    $('.field-error', box)?.remove();
    if (small.src.startsWith('blob:')) URL.revokeObjectURL(small.src);
    unmark(input);
    for (const img of [small, large]) img.removeAttribute('src');
    const there = !!(file || had);
    for (const part of [letter, small, $('[data-pic-out]', box)]) part.hidden = !there;
    $('.pem-box > .ico', box).toggleAttribute('hidden', there);
    $('.what b', box).textContent = file ? file.name : had ? $('.what b', box).dataset.there : $('.what b', box).dataset.none;
    $('.act', box).textContent = $('.act', box).dataset[there ? 'some' : 'none'];
    if (!there) return;
    small.src = large.src = file ? URL.createObjectURL(file) : had;
    // Not a picture: said at once, and nothing stands in the letter.
    small.onerror = () => {
      input.value = '';
      pictured(form, letter);
      const at = $('.pem-box', box), says = Object.assign(document.createElement('span'), { className: 'field-error', id: 'mail-pic-error', textContent: input.dataset.unread });
      says.setAttribute('role', 'alert');
      at.after(says);
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-describedby', says.id);
    };
  };
  document.addEventListener('click', e => {
    const out = e.target.closest('[data-pic-out]');
    if (!out) return;
    const input = $('input[type=file]', out.parentElement), kept = input.form.elements.picture_kept;
    input.value = '';
    if (kept) kept.value = '';
    input.dispatchEvent(new Event('change', { bubbles: true }));
    input.focus();
  });

  // ---- a mail as it is written: the game's own list line and window, in the language being written; one left empty has the other's
  const mail = form => {
    const tongue = chosen(form, 'tongue')[0], stage = $('.scene', form.closest('dialog'));
    const text = part => {
      const of = code => $(`[data-of="${part}"][data-tongue="${code}"]`, form).value;
      return of(tongue) || of(tongue === 'ko' ? 'en' : 'ko');
    };
    // Its title in one of the two languages is enough.
    for (const f of $$('[data-of=line]', form)) f.required = f.dataset.tongue === tongue && !text('line');
    // What it gives: its kind's mark in the list's picture, and under the window what is in it.
    const gift = chosen(form, 'gift')[0], tile = gift && $(`[name=gift][value="${gift}"]`, form).closest('.pick-tile'), box = $('.scene-gift', stage);
    const much = gift && form.elements[`gift_${gift}`], field = much && much.closest('.song-field');
    $('.gm-pic', stage).replaceChildren($('svg', tile || $('[name=gift][value=""]', form).closest('.pick-tile')).cloneNode(true));
    box.hidden = !gift;
    const gives = !gift ? '' : 'named' in much.dataset ? much.dataset.name : field ? $('.song-now b', field)?.textContent || $('.song-now', field).textContent : much.matches('select') ? much.selectedOptions[0].textContent
      : box.dataset[tongue].replace('{n}', much.value).replace('{of}', $('span', tile).textContent);
    $('span', box).textContent = gives;
    // The list's line and the window's words: the text, or without one the line again and what the mail gives.
    for (const el of $$('[data-says]', stage)) {
      const says = text(el.dataset.says) || (el.dataset.says === 'text' && text('line') ? [text('line'), gives].filter(Boolean).join('\n') : '');
      el.textContent = says || el.dataset.none;
      el.classList.toggle('none', !says);
    }
    // The letter on the players' site, where it has a picture.
    for (const el of $$('[data-letter]', stage)) el.textContent = text(el.dataset.letter);
    pictured(form, $('.site-letter', stage));
    const days = $('[data-says-days]', stage);
    days.hidden = chosen(form, 'who')[0] === 'new';
    days.textContent = days.dataset.saysDays.replace('{n}', digits(form.elements.days.value) || 1);
  };

  // ---- things ticked in a sheet or on the page: how many, and the keys that go with them
  const pressed = () => {
    for (const of of $$('[data-picks]')) {
      const boxes = $$('input[name=target]:checked', of), n = ticked(of).length, bar = $('[data-pick-bar]', of);
      for (const says of $$('[data-picked]', of)) says.textContent = !n && says.dataset.nothing || n === 1 && says.dataset.one || says.dataset.picked.replace('{n}', commas(n));
      for (const b of $$('[data-of-picks], [data-of-any]', of)) b.disabled = !n;
      // Unlocked is only what is locked.
      for (const b of $$('[data-of-closed]', of)) b.disabled = !boxes.some(one => 'closed' in one.dataset);
      // The bar at the window's foot comes with the first tick, or is there from the start where the page was opened to lock songs
      // (data-asked), and leaves the page's last rows their room.
      if (bar) {
        const on = n > 0 || 'asked' in bar.dataset;
        bar.hidden = !on;
        $('[data-pick-none]', bar).hidden = !n;
        for (const at of [of, document.body]) at.classList.toggle('picking', on);
        // The bar's is the page's one main key meanwhile.
        for (const main of $$('.btn-primary, [data-main-later]')) if (!main.closest('dialog, .pick-bar')) { main.classList.toggle('btn-primary', !on); main.toggleAttribute('data-main-later', on); }
      }
      // The box at the list's head: all that is shown, some of it, or none.
      const every = $$('[data-pick-all]', of);
      if (!every.length) continue;
      const shown = $$('input[name=target]', of).filter(b => b.getClientRects().length);
      for (const all of every) {
        all.checked = shown.length > 0 && shown.every(b => b.checked);
        all.indeterminate = !all.checked && boxes.length > 0;
      }
    }
  };
  document.addEventListener('change', e => {
    if (e.target.matches('[data-pick-all]')) { for (const b of $$('input[name=target]', e.target.closest('[data-picks]'))) if (b.getClientRects().length) b.checked = e.target.checked; pressed(); }
    if (e.target.name === 'target' && $('[data-prices-here]:not([hidden])')?.closest('dialog').contains(e.target)) priced(e.target.closest('dialog'));
    if (e.target.name === 'target') { last = e.target.value; pressed(); }
    // From how many stars: each box stands for its charts of as many and more.
    if (e.target.name === 'stars') {
      for (const b of $$('[data-charts-of]', e.target.closest('dialog'))) {
        const fits = b.dataset.chartsOf.split(' ').map(x => x.split(':')).filter(x => Number(x[1]) >= Number(e.target.value));
        b.value = fits.map(x => `chart:${x[0]}`).join(' ');
        b.disabled = !fits.length;
        if (b.disabled) b.checked = false;
        $('b', b.parentElement).textContent = !fits.length ? '' : fits[0][1] === fits[fits.length - 1][1] ? fits[0][1] : `${fits[0][1]}~${fits[fits.length - 1][1]}`;
      }
      pressed();
    }
  });
  // ---- by the keyboard: the arrows go along the ticks, and the bar of what is ticked comes right after them
  let last = '';
  const lastTick = of => $$('input[name=target]', of).find(b => b.value === last && b.getClientRects().length);
  // Once its sheet is done with there is nothing ticked and no bar: back on the row it was for.
  sheetsUp.home = () => $$('[data-picks]').map(lastTick).find(Boolean);
  document.addEventListener('keydown', e => {
    const bar = $('[data-pick-bar]');
    if (!bar || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    const of = bar.closest('[data-picks]'), tick = e.target.matches('input[name=target]') && of.contains(e.target) ? e.target : null;
    const keys = $$('button', bar).filter(b => !b.disabled && b.getClientRects().length);
    const go = el => { if (el) { e.preventDefault(); el.focus(); el.scrollIntoView({ block: 'nearest' }); } };
    if (tick && ['ArrowDown', 'ArrowUp'].includes(e.key)) {
      const ticks = $$('input[name=target]', of).filter(b => b.getClientRects().length);
      go(ticks[ticks.indexOf(tick) + (e.key === 'ArrowDown' ? 1 : -1)]);
    } else if (e.key === 'Tab' && !bar.hidden && keys.length) {
      if (tick && !e.shiftKey && ticked(of).length) { last = tick.value; go(keys[0]); }
      else if (e.target === keys[0] && e.shiftKey) go(lastTick(of));
      else if (e.target === keys[keys.length - 1] && !e.shiftKey) {
        // On with the row after the tick it came from.
        const tick = lastTick(of), row = tick && tick.closest('tr');
        go(row && $$('a[href], button', row).find(b => b.getClientRects().length));
      }
    }
  });
  const clear = of => { for (const b of $$('input[name=target]:checked', of)) b.checked = false; pressed(); };
  document.addEventListener('click', e => { const b = e.target.closest('[data-pick-none]'); if (b) clear(b.closest('[data-picks]')); });
  // A sheet of things to tick opens with none of them ticked.
  for (const sheet of $$('dialog[data-picks]')) sheet.addEventListener('close', () => clear(sheet));
  document.addEventListener('odq:narrowed', pressed);
  // A change of all that is ticked, sent without a sheet of its own: what is ticked goes along.
  document.addEventListener('submit', e => {
    if (!('withPicks' in e.target.dataset)) return;
    for (const old of $$('input[name=target]', e.target)) old.remove();
    e.target.append(...ticked(e.target.closest('[data-picks]')).map(t => Object.assign(document.createElement('input'), { type: 'hidden', name: 'target', value: t })));
  }, true);
  // What a play costs, over the sheet's foot: opened and closed by its button there.
  const price = (sheet, on) => {
    const b = $('[data-price]', sheet), panel = document.getElementById(b.getAttribute('aria-controls'));
    b.setAttribute('aria-expanded', on ? 'true' : 'false');
    panel.hidden = !on;
    // While the price is what is being changed, its own Save is the sheet's main button.
    $('[data-main]', sheet).classList.toggle('btn-primary', !on);
    if (on) { priced(sheet); $('.input', panel).focus(); }
  };
  // What a play of the charts ticked costs now: in the field where they all cost the same, else as the field's example.
  const priced = sheet => {
    const panel = $('[data-prices-here]', sheet), field = $('[name=price]', panel);
    const all = $$('input[name=target]:checked', sheet).flatMap(b => (b.dataset.prices || '').split(' ').filter(Boolean).map(one => one.split(':')));
    const max = all.filter(one => one[2] === 'max').map(one => Number(one[1])).sort((a, b) => a - b), same = max.length === all.length && max[0] === max[max.length - 1];
    field.value = same && max.length ? commas(max[0]) : '';
    field.placeholder = same || !max.length ? '' : `${commas(max[0])}~${commas(max[max.length - 1])}`;
    often(field);
    // The game's own price: where one of them has another.
    $('[value=own]', panel).hidden = !all.some(one => one[3] === '1');
    sheetsUp.clean(panel);
  };
  document.addEventListener('click', e => { const b = e.target.closest('[data-price]'); if (b) price(b.closest('dialog'), b.getAttribute('aria-expanded') !== 'true'); });
  // Done with them: nothing is ticked any more.
  document.addEventListener('odq:swapped', e => {
    const form = e.detail && e.detail.form;
    if (!form || refused(form) || !(form.closest('#lock-sheet') || 'withPicks' in form.dataset)) return;
    for (const bar of $$('[data-pick-bar]')) delete bar.dataset.asked;
    for (const of of $$('[data-picks]')) clear(of);
    const open = $('dialog[data-charts][open]');
    if (!open) return;
    price(open, false);
    // The key pressed in it is hidden now and keeps the focus until the page is drawn again: given up here, as the charts may be back before.
    if (!document.activeElement.checkVisibility()) document.activeElement.blur();
    // Its charts came anew: the keyboard is back at the one that was ticked last.
    charts(open, open.songs).then(() => { if (!open.contains(document.activeElement)) (lastTick(open) || $('.sheet-close', open)).focus({ preventScroll: true }); });
  });

  // ---- the charts of a song, or of those ticked, as the sheet opens
  const charts = async (sheet, songs) => {
    sheet.songs = songs;
    const into = $('.sheet-body', sheet), body = new FormData();
    body.append('csrf', $('input[name=csrf]').value);
    body.append('target', songs.join(' '));
    const r = await fetch(sheet.dataset.charts, { method: 'POST', body, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' }).catch(() => null);
    if (!r || !r.ok) { sheet.close(); return; }
    into.innerHTML = await r.text();
    $('h2', sheet).textContent = $('[data-sheet-title]', into).dataset.sheetTitle;
    pressed();
  };
  // Come to lock songs: the list's bar is there at once and says what to do.
  const asked = location.hash === '#songs-list' && $('[data-pick-bar]');
  if (asked) asked.dataset.asked = '';
  // The address without the list's name once the browser is there: a sheet that closes goes back in its history, which would go to the
  // list anew and take the keyboard from its row.
  if (asked) addEventListener('load', () => setTimeout(() => history.replaceState(history.state, '', location.pathname + location.search)));
  pressed();
})();

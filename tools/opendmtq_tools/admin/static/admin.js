// The admin pages' script: one file that every page loads (defer, after the page is read) and the browser keeps. First what
// every page does (the bar, its forms, upload boxes, tooltips, copy buttons, lists that sort), then what one page does,
// each part only where its page has what it works on, and last the way back to where a form was sent from. The page's
// words come from the page itself, in its language (data-* attributes).

// The bar's shadow once the page has moved under it.
(() => {
  const bar = document.querySelector('.bar');
  const under = () => bar.classList.toggle('under', scrollY > 2);
  addEventListener('scroll', under, { passive: true });
  // Also at once: a page shown again may come back scrolled.
  under();
})();

// A form the page checks itself (novalidate): what is wrong is said in the page's own look and language, not in the
// browser's bubble in the browser's. A field with a rule carries the words for it (data-bad): the server's own for the same
// check, which the server still makes. The first field that breaks its rule is said right under it and gets the focus, and
// nothing is sent. In the capture phase: before the question of what cannot be undone and the busy button.
//
// Right under it: in a form of fields one under the other (the sign-in, a phone's narrow forms), inside the field under its
// box; in a form of fields side by side, on a line of its own right under that field's row, across the form, so that the
// fields of the row stay in line. A field that is not in a labelled box of its own is said just above its form.
document.addEventListener('submit', e => {
  const form = e.target;
  // A button that needs none of the fields (formnovalidate: taking a notice down) sends the form unchecked.
  if (!form.noValidate || (e.submitter && e.submitter.formNoValidate)) return;
  // A field that must say what another says (a password typed again, data-same names the other): different, it breaks its
  // rule, with its own words for that (data-same-bad).
  for (const f of form.querySelectorAll('[data-same]')) {
    const other = form.elements[f.dataset.same];
    f.setCustomValidity(other && f.value !== other.value ? f.dataset.sameBad : '');
  }
  // The first field that breaks its rule: empty, too short, not the pattern, out of range, a date typed in part.
  const wrong = [...form.elements].find(f => f.willValidate && !f.validity.valid);
  if (!wrong) return;
  e.preventDefault();
  // Nothing else hears of this press: no question opens, no button says it is busy.
  e.stopPropagation();
  // One of another step of its sheet: that step is shown first, where the words can be read.
  const step = wrong.closest('.step'), sheet = step && step.closest('dialog.sheet');
  if (sheet && sheet.showStep) sheet.showStep(step);
  sayWrong(form, wrong);
}, true);
// What is wrong with a field, said in the page's look under it (or above its form), the field marked and focused: for a
// form sent, and for a step of a sheet's change before its Next (settings_sheets.html).
// also: one more of them, beside those said already; the keyboard stays where it is.
function sayWrong(form, wrong, also = false) {
  if (!also) for (const f of form.querySelectorAll('[aria-invalid]')) unmark(f);
  // The field's own box: its labelled field, or the drop box a file field is in.
  const holder = wrong.closest('.field, .drop, .pem-drop');
  let says;
  if (holder && form.contains(holder)) {
    says = document.createElement('span');
    says.className = 'field-error';
    says.id = `${wrong.id || wrong.name}-error`;
    const look = getComputedStyle(form);
    const columns = look.display.includes('grid') ? look.gridTemplateColumns.split(' ').length : 1;
    const row = look.display.includes('flex') && !look.flexDirection.startsWith('column');
    if (columns > 1) {
      // Fields side by side in a grid: a line across the form, placed right after the field's row (dense).
      says.classList.add('field-error-row');
      form.classList.add('says-in-grid');
      holder.after(says);
    } else if (row) {
      // Fields side by side in a row that wraps: a line of its own right after the field's line (the last of the form's
      // parts that stand on it, whose feet are in line with the field's), so a row wrapped on a phone keeps it under the field.
      says.classList.add('field-error-row');
      form.classList.add('says-in-row');
      const foot = holder.getBoundingClientRect().bottom;
      let last = holder;
      for (const part of [...form.children].filter(c => c.getClientRects().length && (holder.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING))) {
        if (Math.abs(part.getBoundingClientRect().bottom - foot) < 2) last = part;
      }
      last.after(says);
    } else if (holder.matches('.field')) {
      // One under the other: in the field, under its box.
      holder.append(says);
    } else if (holder.matches('.pem-drop')) {
      // A certificate's file: under its box, which keeps the file's name, above the other way to give it.
      holder.querySelector('.drop-ways').before(says);
    } else {
      // A drop box: right under it.
      holder.after(says);
    }
    // The server's last word (a wrong password, a refusal) was about the last try.
    const last = form.previousElementSibling;
    if (last && last.matches('.signin .error, .signin .done, .form-says')) last.remove();
  } else {
    says = form.previousElementSibling;
    if (!says || !says.matches('.form-says, .signin .error, .signin .done')) {
      says = document.createElement('p');
      form.before(says);
    }
    // The sign-in box's own error look, as its server message has; the message look of the other pages.
    says.className = form.closest('.signin') ? 'form-says error' : 'form-says flash bad';
    says.id = says.id || `${wrong.id || wrong.name}-error`;
  }
  says.setAttribute('role', 'alert');
  // The rule's words; an empty field's own where its rule is about what is typed; the browser's only for a field that has none.
  says.textContent = (wrong.validity.customError && wrong.validationMessage) || (wrong.validity.valueMissing && wrong.dataset.empty)
    || wrong.dataset.bad || wrong.validationMessage;
  // The field itself, marked, named by its words, and in reach of the keyboard.
  wrong.setAttribute('aria-invalid', 'true');
  wrong.setAttribute('aria-describedby', says.id);
  if (also) return;
  wrong.focus();
  // The field alone comes into view by that: its words may still be under a sheet's foot.
  says.scrollIntoView({ block: 'nearest' });
}
// A field's mark gone, and its own words with it (wherever they were put: the field names them).
function unmark(field) {
  field.removeAttribute('aria-invalid');
  const id = field.getAttribute('aria-describedby');
  const line = id && document.getElementById(id);
  if (line && line.matches('.field-error')) {
    line.remove();
    field.removeAttribute('aria-describedby');
  }
  if (field.form && !field.form.querySelector('.field-error-row')) field.form.classList.remove('says-in-grid', 'says-in-row');
}
// A field put right: its mark and its form's message go.
document.addEventListener('input', e => {
  const field = e.target;
  // A typed-again password is checked against the other again at the next press, not while it is typed.
  if (field.form) for (const f of field.form.querySelectorAll('[data-same]')) if (f === field || f.dataset.same === field.name) f.setCustomValidity('');
  if (!field.form || field.getAttribute('aria-invalid') !== 'true' || !field.validity.valid) return;
  unmark(field);
  const says = field.form.previousElementSibling;
  if (says && says.classList.contains('form-says')) says.remove();
});
// A file chosen in a drop box puts its field right too.
document.addEventListener('change', e => {
  const field = e.target;
  if (field.matches && field.matches('input[type=file]') && field.getAttribute('aria-invalid') === 'true' && field.validity.valid) unmark(field);
});

// A password field's Show (.pw-toggle, inside the field): the password as typed, until pressed again. The field keeps the
// focus and its cursor, so typing goes on; a form that goes takes the password hidden again. The button's words and its
// name for screen readers come from the page (data-show, data-hide, data-show-label, data-hide-label).
for (const toggle of document.querySelectorAll('.pw-toggle')) {
  const field = document.getElementById(toggle.getAttribute('aria-controls'));
  if (!field) continue;
  toggle.hidden = false;
  const set = shown => {
    field.type = shown ? 'text' : 'password';
    toggle.classList.toggle('on', shown);
    toggle.textContent = shown ? toggle.dataset.hide : toggle.dataset.show;
    toggle.setAttribute('aria-label', shown ? toggle.dataset.hideLabel : toggle.dataset.showLabel);
  };
  // A press with the mouse leaves the focus in the field.
  toggle.addEventListener('mousedown', e => e.preventDefault());
  toggle.addEventListener('click', () => {
    const at = [field.selectionStart, field.selectionEnd];
    set(field.type === 'password');
    if (document.activeElement !== toggle) {
      field.focus();
      try { field.setSelectionRange(at[0], at[1]); } catch (_) { /* a field that keeps no cursor */ }
    }
  });
  if (field.form) field.form.addEventListener('submit', e => { if (!e.defaultPrevented) set(false); });
}

// The ID last used to sign in on this browser, back in a sign-in form marked data-remember: the focus then on the password.
// Browser storage may be off (a private window): then nothing is kept and nothing breaks.
for (const form of document.querySelectorAll('form[data-remember]')) {
  const key = `opendmtq.id.${form.dataset.remember}`;
  const id = form.querySelector('input[autocomplete=username]'), password = form.querySelector('input[type=password]');
  if (!id) continue;
  let kept = '';
  try { kept = localStorage.getItem(key) || ''; } catch (_) { /* storage off */ }
  if (!id.value && kept) id.value = kept;
  // The first field left to fill takes the focus, not where a finger is the pointer (a phone's keyboard would cover the
  // page), and not over the field the server's answer chose (autofocus).
  if (!matchMedia('(pointer: coarse)').matches && !form.querySelector('[autofocus]')) (id.value && password ? password : id).focus();
  form.addEventListener('submit', e => {
    if (e.defaultPrevented || !id.value.trim()) return;
    try { localStorage.setItem(key, id.value.trim()); } catch (_) { /* storage off */ }
  });
}

// Upload boxes: name the chosen or dropped file, refuse one over the size limit, and enable the form's button only when
// there is something to send. The box says its limit (data-max) and its words for a file that is too big (data-too-big,
// with {size} and {max}) and for its button once a file is there (data-change).
for (const box of document.querySelectorAll('.drop')) {
  const input = box.querySelector('input[type=file]');
  const title = box.querySelector('.drop-title'), hint = box.querySelector('.drop-hint');
  // The box's own texts, markup included (the hint's drop-only part hides on touch screens).
  const blank = [title.innerHTML, hint.innerHTML];
  // The visible "Choose file" button: "Change" once a file is there.
  const pick = box.querySelector('.drop-pick'), pickLabel = pick ? pick.textContent : '';
  const button = box.closest('form').querySelector('button');
  const max = Number(box.dataset.max) || Infinity;
  const size = n => n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB'
    : n < 1073741824 ? (n / 1048576).toFixed(1).replace(/\.0$/, '') + ' MB' : (n / 1073741824).toFixed(1).replace(/\.0$/, '') + ' GB';
  const show = () => {
    const f = input.files[0];
    const tooBig = !!f && f.size > max;
    box.classList.toggle('has-file', !!f && !tooBig);
    box.classList.toggle('too-big', tooBig);
    button.disabled = !f || tooBig;
    // A file's name and size go in as text; only the box's own markup is put back as HTML.
    if (f) {
      title.textContent = f.name;
      hint.textContent = tooBig ? box.dataset.tooBig.replace('{size}', size(f.size)).replace('{max}', size(max)) : size(f.size);
    } else {
      title.innerHTML = blank[0];
      hint.innerHTML = blank[1];
    }
    if (pick) pick.textContent = f ? box.dataset.change : pickLabel;
  };
  input.addEventListener('change', show);
  box.addEventListener('dragover', e => { e.preventDefault(); box.classList.add('over'); });
  box.addEventListener('dragleave', () => box.classList.remove('over'));
  box.addEventListener('drop', e => {
    e.preventDefault();
    box.classList.remove('over');
    if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); }
  });
  // Also right after a reload, when the browser may have kept the file. At once: the button's colours ease from one
  // state to the other, and it would show in the main colour first and fade to grey on every load.
  button.style.transition = 'none';
  show();
  // (Reading its size makes the browser lay it out as it now is, before the easing comes back.)
  void button.offsetWidth;
  button.style.transition = '';
}

// The question's words in its box: in bold the words up to the first question mark, then what it means under them ("Delete the ticked
// parts of the server's data? They cannot be brought back but from a backup."); words with no question are all the question. Returns
// the button that goes ahead.
function askWords(words) {
  const ask = document.getElementById('ask'), split = words.match(/^(.*?\?)\s+(\S[\s\S]*)$/);
  ask.querySelector('.ask-q').textContent = split ? split[1] : words;
  ask.querySelector('.ask-more').textContent = split ? split[2] : '';
  ask.querySelector('.ask-also').hidden = true;
  const no = ask.querySelector('[value=no]');
  // Its own word again, after a question that had another one for it.
  no.dataset.word = no.dataset.word || no.textContent;
  no.textContent = no.dataset.word;
  return ask.querySelector('[value=yes]');
}

// The sheets that are open, one over the other. The browser's Back, a phone's too, closes the topmost one and not the page: each has a
// step of its own in the browser's history while it is open. And what is written in one is not lost by a slip: a form marked
// data-written that is not as it was when its sheet opened asks before the sheet closes by Escape, its cross, a press beside it or Back,
// and the browser asks in its own words before the page is left.
const sheetsUp = (() => {
  const up = [];
  // Going back through the history is not done at once; until it is, nothing else is done with it.
  let going = false, then = [];
  // How many sheets the browser's place in its history stands for.
  const kept = () => (history.state && history.state.sheets) || 0;
  const level = () => {
    if (going) return;
    for (let n = kept() + 1; n <= up.length; n++) history.pushState({ ...history.state, sheets: n }, '');
    if (kept() > up.length) { going = true; history.go(up.length - kept()); return; }
    for (const work of then.splice(0)) work();
  };
  addEventListener('popstate', () => {
    if (going) { going = false; level(); return; }
    if (kept() >= up.length) return;
    const ask = document.getElementById('ask');
    // A question over the sheet is answered by it: no.
    if (ask.open) { ask.close('no'); level(); return; }
    if (leave(up[up.length - 1])) return;
    level();
  });
  // A page that was loaded anew while a sheet was open: without it now.
  if (kept()) level();

  // What a form says, without what only shows it another way (the language being written, a search).
  const quiet = ['csrf', 'tongue', 'find', 'seen', 'free'];
  const says = form => JSON.stringify([...new FormData(form)].filter(([name]) => !quiet.includes(name)).map(([name, v]) => [name, typeof v === 'string' ? v : `${v.name} ${v.size}`]));
  const was = new WeakMap();
  const clean = form => was.set(form, says(form));
  const written = sheet => [...sheet.querySelectorAll('form[data-written]')].some(form => was.has(form) && !form.hidden && was.get(form) !== says(form));
  // Closes a sheet, or asks first. Returns whether it is closed.
  const leave = sheet => {
    if (!written(sheet)) { sheet.close(); return true; }
    const ask = document.getElementById('ask');
    if (ask.open) return false;
    const yes = askWords(ask.dataset.written);
    ask.querySelector('[value=no]').textContent = ask.dataset.writtenNo;
    ask.querySelector('.lamp').className = 'lamp wait';
    yes.className = 'btn';
    yes.textContent = ask.dataset.writtenYes;
    yes.disabled = false;
    ask.querySelector('.ask-type').hidden = true;
    ask.returnValue = '';
    ask.onclose = () => { if (ask.returnValue === 'yes') sheet.close(); };
    ask.showModal();
    return false;
  };
  // The keyboard's place goes back to what opened the sheet; to the same one of a part that came anew meanwhile; else where the page
  // says it goes on (home).
  const controls = part => (part ? [...part.querySelectorAll('button, a[href], input, select, textarea, summary, [tabindex]')] : []);
  const from = new WeakMap();
  const seen = el => !!el && el.isConnected && !el.disabled && el.getClientRects().length > 0;
  const home = sheet => {
    const at = from.get(sheet);
    if (!at) return;
    const there = [at.el, controls(document.getElementById(at.part))[at.n], api.home && api.home(sheet)].find(seen);
    if (there) there.focus({ preventScroll: there === at.el });
  };
  const show = (sheet, opener) => {
    if (!sheet.open) {
      const part = opener && opener.closest('[data-region][id]');
      if (opener) from.set(sheet, { el: opener, part: part ? part.id : '', n: part ? controls(part).indexOf(opener) : -1 }); else from.delete(sheet);
      sheet.showModal();
    }
    if (!up.includes(sheet)) up.push(sheet);
    for (const form of sheet.querySelectorAll('form[data-written]')) clean(form);
    level();
    if (sheet.dataset.upReady) return;
    sheet.dataset.upReady = '1';
    sheet.addEventListener('keydown', e => {
      // (A list that is open over a field closes first: its own part stops the key.)
      if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented) return;
      e.preventDefault();
      leave(sheet);
    });
    // A phone's own way back, which is no key.
    sheet.addEventListener('cancel', e => {
      if (e.target !== sheet || !written(sheet)) return;
      e.preventDefault();
      leave(sheet);
    });
    sheet.addEventListener('close', e => {
      if (e.target !== sheet) return;
      up.splice(up.indexOf(sheet), 1);
      sheet.querySelector('.sheet-said')?.remove();
      home(sheet);
      level();
    });
  };
  // A press on the dark beside one closes it, as Escape does: one that began there (words marked past the sheet's edge do not).
  let pressed = null;
  document.addEventListener('pointerdown', e => { pressed = e.target; }, true);
  document.addEventListener('click', e => {
    const sheet = e.target;
    if (sheet === pressed && sheet.matches && sheet.matches('dialog.sheet[data-own], dialog.sheet[data-fresh]') && e.clientX < sheet.getBoundingClientRect().left) leave(sheet);
  });
  // Kept by the server, or sent the usual way: nothing is lost by going on.
  let sent = false;
  document.addEventListener('odq:swapped', e => {
    const form = e.detail && e.detail.form;
    for (const sheet of up) for (const one of sheet.querySelectorAll('form[data-written]')) if (!was.has(one) || (one === form && !document.querySelector('[data-wrong][data-form]'))) clean(one);
  });
  addEventListener('submit', e => { if (!e.defaultPrevented && e.target.method !== 'dialog') sent = true; });
  addEventListener('beforeunload', e => { if (!sent && up.some(written)) e.preventDefault(); });
  addEventListener('pageshow', () => { sent = false; });
  const api = {
    show, leave, clean, top: () => [...up].reverse().find(sheet => sheet.open) || null, sent: () => { sent = true; },
    // What is done once the browser is back at the page's own place in its history; the page is left without a question.
    // (Not at once: asked for as a sheet closes, it would begin before that sheet's own step back, which would break it off.)
    after: work => { sent = true; then.push(work); setTimeout(level); },
    home: null,
  };
  return api;
})();

// What cannot be undone asks first, in the site's own look: data-ask on the button or its form says what is lost, data-yes
// names the button that goes ahead. A form that was asked about comes back through here with its answer.
// What deletes for good asks for a word to be typed as well (data-type on the button, data-type-label its label): the
// button that goes ahead waits for it, Enter in the field goes ahead once it is right, and the word goes with the form
// (its confirm field), which the server checks again. A button with data-need asks only once a box of that name is
// ticked; without one, its form says so (data-need-words) and nothing opens. What else is lost with it is a line of its own
// (data-ask-more), and what can be done about that a choice in the same question, on (data-ask-tick): the form's "free", or the
// field that data-ask-name says. data-ask-names: what is ticked is named in it.
document.addEventListener('submit', e => {
  const form = e.target, button = e.submitter, ask = document.getElementById('ask');
  if (form.method === 'dialog') return;
  const question = (button && button.dataset.ask) || form.dataset.ask;
  if (!question || form.dataset.answered) { delete form.dataset.answered; return; }
  e.preventDefault();
  const need = button && button.dataset.need;
  if (need && !form.querySelector(`input[name="${need}"]:checked`)) {
    // Said beside the button that was pressed, where the eyes are; the first box takes the keyboard, the page stays.
    formSays(form, button.dataset.needWords || '', button.closest('.btn-line'));
    form.querySelector(`input[name="${need}"]`)?.focus({ preventScroll: true });
    return;
  }
  const yes = askWords(question.replace('{n}', form.querySelectorAll('input[name=sel]:checked').length));
  // What it is about, by the look of the button pressed (or data-tone="danger" where a plain button deletes): red where it
  // removes or stops something, its button the red one; amber for a change, its button the page's main colour.
  const danger = Boolean((button && (button.classList.contains('btn-danger') || button.dataset.tone === 'danger'))
    || form.dataset.tone === 'danger');
  ask.querySelector('.lamp').className = `lamp ${danger ? 'bad' : 'wait'}`;
  yes.className = `btn ${danger ? 'btn-danger' : 'btn-primary'}`;
  yes.textContent = (button && button.dataset.yes) || form.dataset.yes || yes.dataset.word;
  // The word to type, when there is one; otherwise the field stays hidden and the button ready.
  const word = (button && button.dataset.type) || '';
  const typed = ask.querySelector('.ask-type'), field = typed.querySelector('input');
  typed.hidden = !word;
  field.value = '';
  yes.disabled = Boolean(word);
  if (word) {
    // The label's words with the word to type in them, that word set apart ({word} in data-type-label).
    const [before, after] = (button.dataset.typeLabel || '{word}').split('{word}');
    const label = typed.querySelector('span'), strong = document.createElement('b');
    strong.textContent = word;
    label.replaceChildren(before || '', strong, after || '');
    field.oninput = () => { yes.disabled = field.value.trim().toLowerCase() !== word.toLowerCase(); };
    field.onkeydown = ev => {
      if (ev.key !== 'Enter') return;
      // Not the dialog form's own Enter, whose first button is Cancel.
      ev.preventDefault();
      if (!yes.disabled) ask.close('yes');
    };
  }
  const more = (button && button.dataset.askMore) || form.dataset.askMore || '', tick = (button && button.dataset.askTick) || form.dataset.askTick || '';
  const under = ask.querySelector('.ask-more'), also = ask.querySelector('.ask-also'), tickName = (button && button.dataset.askName) || 'free';
  const named = button && 'askNames' in button.dataset ? [...form.querySelectorAll(`input[name="${need}"]:checked`)].map(box => box.labels[0].textContent.trim()).join(', ') : '';
  under.textContent = [named, under.textContent, more].filter(Boolean).join('\n');
  also.hidden = !tick;
  also.querySelector('span').textContent = tick;
  also.querySelector('input').checked = true;
  form.querySelector(`input[type=hidden][name=${tickName}]`)?.remove();
  ask.returnValue = '';
  ask.onclose = () => {
    if (ask.returnValue !== 'yes') return;
    if (tick && also.querySelector('input').checked) form.append(Object.assign(document.createElement('input'), { type: 'hidden', name: tickName, value: 'yes' }));
    if (word) {
      const confirm = form.querySelector('input[name=confirm]');
      if (confirm) confirm.value = field.value.trim();
    }
    form.dataset.answered = '1';
    form.requestSubmit(button || undefined);
  };
  ask.showModal();
  // A band of words up meanwhile stays over the question, readable, not dimmed under its scrim.
  bandOnTop();
  // The field first, where there is one: the keyboard types the word at once.
  if (word) field.focus();
});

// A message said in the page's look (as the page's own checks say theirs), one per form: just above the form, or above
// the part of it given (the line of the button that was pressed).
function formSays(form, words, at) {
  const place = at || form;
  let says = place.previousElementSibling;
  if (!says || !says.matches('.form-says')) {
    says = document.createElement('p');
    place.before(says);
  }
  says.className = 'form-says flash bad';
  says.setAttribute('role', 'alert');
  says.textContent = words;
}
// A box ticked: the form's message about it goes.
document.addEventListener('change', e => {
  const box = e.target;
  if (box.type !== 'checkbox' || !box.form || !box.form.querySelector('input[type=checkbox]:checked')) return;
  for (const says of box.form.parentElement.querySelectorAll('.form-says')) {
    if (says.closest('form') === box.form || says.nextElementSibling === box.form) says.remove();
  }
});

// Forms: a button that was pressed shows that it is working (a backup or an upload takes a while; its data-busy says what
// is happening), and a second press sends nothing.
document.addEventListener('submit', e => {
  const form = e.target, button = e.submitter;
  if (e.defaultPrevented || form.method === 'dialog') return;
  // One whose answer comes in a window of its own leaves this page as it is, and can be sent again.
  if (((button && button.formTarget) || form.target) === '_blank') return;
  if (form.dataset.sent) { e.preventDefault(); return; }
  form.dataset.sent = '1';
  if (button) {
    button.setAttribute('aria-busy', 'true');
    if (button.dataset.busy) button.textContent = button.dataset.busy;
  }
  // After a change the page comes back as it was: same place in the list, same search (the end of this file).
  if (form.method === 'post') {
    const search = document.querySelector('input[type=search]');
    // And where the button pressed stood on the screen, for the band of the answer's words to keep clear of it.
    const at = button ? button.getBoundingClientRect() : null;
    sessionStorage.setItem('odq-back', JSON.stringify({ path: location.pathname, y: scrollY, q: search ? search.value : '',
      pressed: at ? { top: at.top, bottom: at.bottom } : null }));
  }
});
// Back to a page whose form was sent: it may be shown again as it was, and works again.
addEventListener('pageshow', e => {
  if (!e.persisted) return;
  for (const f of document.forms) delete f.dataset.sent;
  for (const b of document.querySelectorAll('[aria-busy]')) b.removeAttribute('aria-busy');
});

// One tooltip for every mark with words of its own (data-tip), on every page: what a mark means, a day's plays, a level's
// records. Nothing is said only under a mouse pointer, where a finger and the keyboard never reach:
// - a mouse pointer over a mark shows its words until the pointer leaves it;
// - a finger's press shows them beside the mark, and a second press on it, a press anywhere else or Escape takes them away;
// - the keyboard's focus on a mark (each one can be reached with Tab) shows them until the focus moves on, or Escape.
// A mark that is itself a link or a button does what it does when pressed; its words show to the pointer and the focus.
// The box is the page's one, on top of everything and inside the window; its words go in as text, and a screen reader hears
// them as the mark's description while they show. The same as the site's tips.js, which these pages do not load.
(() => {
  const box = document.createElement('div');
  box.className = 'chart-tip';
  box.id = 'odq-tip';
  box.setAttribute('role', 'tooltip');
  box.hidden = true;
  document.body.append(box);
  // The mark whose words show, and whether a press or the focus holds them up (a pointer's leaving then does not end them).
  let shown = null;
  let held = false;
  // The mark an element belongs to, if any.
  const markOf = el => (el && el.closest ? el.closest('[data-tip]') : null);
  // Marks a press already does something with: their words are for the pointer and the focus only.
  const acts = mark => mark.matches('a, button, summary, input, select, textarea, label');
  // The words of a mark, over the point given (a mouse pointer), or else just over the mark, below it when there is no room
  // above; never past the window's edges.
  const show = (mark, x, y) => {
    if (shown && shown !== mark) shown.removeAttribute('aria-describedby');
    shown = mark;
    box.textContent = mark.dataset.tip;
    box.hidden = false;
    mark.setAttribute('aria-describedby', box.id);
    const w = box.offsetWidth, h = box.offsetHeight;
    let top;
    if (x === undefined) {
      const r = mark.getBoundingClientRect();
      x = r.left + r.width / 2;
      top = r.top - h - 8 >= 4 ? r.top - h - 8 : r.bottom + 8;
    } else {
      top = y - h - 12 >= 4 ? y - h - 12 : y + 18;
    }
    box.style.left = `${Math.min(innerWidth - w - 8, Math.max(8, x - w / 2))}px`;
    box.style.top = `${Math.min(innerHeight - h - 4, Math.max(4, top))}px`;
  };
  const hide = () => {
    box.hidden = true;
    held = false;
    if (shown) shown.removeAttribute('aria-describedby');
    shown = null;
  };
  // A mouse (or a pen held over the screen): the words of the mark under it, gone when it leaves. Words a press or the focus
  // holds up stay, until the pointer comes over another mark.
  document.addEventListener('pointermove', e => {
    if (e.pointerType === 'touch') return;
    const mark = markOf(e.target);
    if (held) {
      if (mark && mark !== shown) { held = false; show(mark, e.clientX, e.clientY); }
      return;
    }
    if (mark) show(mark, e.clientX, e.clientY); else if (shown) hide();
  }, { passive: true });
  // A press: a finger's on a mark shows its words, or takes them away when they already show; a press anywhere else takes
  // them away.
  document.addEventListener('pointerdown', e => {
    const mark = markOf(e.target);
    if (e.pointerType === 'mouse') {
      if (held && mark !== shown) hide();
      return;
    }
    if (!mark || acts(mark)) { if (shown) hide(); return; }
    if (held && shown === mark) { hide(); return; }
    show(mark);
    held = true;
  }, { passive: true });
  // The focus (the keyboard's, or a press that gave it): the words of the mark it is on, until it moves on.
  document.addEventListener('focusin', e => {
    const mark = markOf(e.target);
    if (!mark) return;
    show(mark);
    held = true;
  });
  document.addEventListener('focusout', e => {
    if (shown && !(e.relatedTarget && shown.contains(e.relatedTarget)) && shown.contains(e.target)) hide();
  });
  // Escape takes them away, wherever the focus is.
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && shown) hide();
  });
  // Marks that come many together (a chart's, a grid of days: data-tips on their box) are one stop of the Tab key, not one
  // each: the arrow keys go from mark to mark by where they are drawn (the next one to the right, below and so on), Home and
  // End to the first and the last, and the mark reached shows its words. The stop is the mark last reached.
  const marksIn = group => [...group.querySelectorAll('[data-tip]')].filter(m => m.getClientRects().length);
  const rove = group => {
    const marks = marksIn(group);
    const current = marks.find(m => m.tabIndex === 0 && m.dataset.stop) || marks[0];
    for (const m of group.querySelectorAll('[data-tip]')) m.tabIndex = m === current ? 0 : -1;
    if (current) current.dataset.stop = '1';
  };
  for (const group of document.querySelectorAll('[data-tips]')) rove(group);
  // The nearest mark in a direction (dx, dy: -1, 0 or 1) from one, on its row or its column.
  const toward = (marks, from, dx, dy) => {
    const a = from.getBoundingClientRect(), ax = a.left + a.width / 2, ay = a.top + a.height / 2;
    let best = null, far = Infinity;
    for (const m of marks) {
      if (m === from) continue;
      const b = m.getBoundingClientRect(), bx = b.left + b.width / 2, by = b.top + b.height / 2;
      const along = dx ? (bx - ax) * dx : (by - ay) * dy, across = dx ? Math.abs(by - ay) : Math.abs(bx - ax);
      if (along <= 0 || across > (dx ? a.height : a.width) / 2) continue;
      if (along < far) { far = along; best = m; }
    }
    return best;
  };
  document.addEventListener('keydown', e => {
    const mark = markOf(e.target);
    const group = mark && mark.closest('[data-tips]');
    if (!group || e.altKey || e.ctrlKey || e.metaKey) return;
    const marks = marksIn(group);
    const ways = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] };
    const next = e.key === 'Home' ? marks[0] : e.key === 'End' ? marks[marks.length - 1]
      : ways[e.key] ? toward(marks, mark, ...ways[e.key]) : undefined;
    if (next === undefined) return;
    // At the edge: nothing moves, and the page does not scroll either.
    e.preventDefault();
    if (!next) return;
    for (const m of group.querySelectorAll('[data-tip]')) { m.tabIndex = -1; delete m.dataset.stop; }
    next.tabIndex = 0;
    next.dataset.stop = '1';
    next.focus();
  });
  // Words held up follow their mark as the page scrolls; a pointer's go.
  addEventListener('scroll', () => {
    if (held && shown) show(shown); else if (shown) hide();
  }, { passive: true, capture: true });
  addEventListener('resize', () => { if (shown) hide(); }, { passive: true });
})();

// A list of choices sent once (a <template> of its options) and put into every <select> that names it (data-choice): the
// Accounts page's players, which in every row made the page grow as accounts times players. Each keeps the choice it came
// with; one the list does not have reads as its first, none.
function fillChoices(root) {
  for (const select of root.querySelectorAll('select[data-choice]')) {
    const kept = select.value, list = document.getElementById(select.dataset.choice);
    if (!list) continue;
    select.replaceChildren(list.content.cloneNode(true));
    select.value = kept;
    if (select.selectedIndex < 0) select.selectedIndex = 0;
    shortChoice(select);
  }
}
// The Accounts page's lists of players (data-details): while one is chosen from, each player with their kind of device and
// their last play (data-long), so that the many NewUser can be told apart; at rest the one chosen by their name alone
// (data-name), which the list's box has room for. Opened by a press or the keyboard's keys that open a list; at rest again
// once a player is chosen or the list is left.
function shortChoice(select) {
  if (select.dataset.details === undefined) return;
  for (const o of select.options) if (o.dataset.long) o.textContent = o.selected ? o.dataset.name : o.dataset.long;
}
function longChoice(select) {
  for (const o of select.options) if (o.dataset.long) o.textContent = o.dataset.long;
}
(() => {
  const list = e => e.target.closest && e.target.closest('select[data-details]');
  document.addEventListener('pointerdown', e => { const s = list(e); if (s) longChoice(s); }, true);
  document.addEventListener('keydown', e => {
    const s = list(e);
    if (s && (e.key === ' ' || e.key === 'Enter' || e.key === 'F4' || (e.altKey && /^Arrow(Down|Up)$/.test(e.key)))) longChoice(s);
  }, true);
  for (const type of ['change', 'focusout']) document.addEventListener(type, e => { const s = list(e); if (s) shortChoice(s); }, true);
})();
fillChoices(document);
for (const select of document.querySelectorAll('select[data-details]:not([data-choice])')) shortChoice(select);

// A button with data-copy copies what the element it names holds, or with none named the code in its own box (the
// Settings card's commands and addresses, settings_sheets.html). Over plain HTTP the browser only has the older way.
document.addEventListener('click', async e => {
  const b = e.target.closest && e.target.closest('[data-copy]');
  if (!b) return;
  const from = b.dataset.copy ? document.querySelector(b.dataset.copy) : b.parentElement.querySelector('pre, code');
  if (!from) return;
  const text = 'value' in from ? from.value : from.textContent;
  let copied = true;
  try {
    await navigator.clipboard.writeText(text);
  } catch (_) {
    // A field selects its own text; other text is selected as a range.
    if (from.select) from.select();
    else {
      const range = document.createRange();
      range.selectNodeContents(from);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    }
    // The older way says whether it worked; where it did not, the text stays selected to copy by hand.
    try { copied = document.execCommand('copy'); } catch (_) { copied = false; }
  }
  // The button's own words, kept once: a second press while it says it copied gives them back all the same.
  if (!b.dataset.words) b.dataset.words = b.textContent;
  b.textContent = copied ? b.dataset.done : (b.dataset.fail || b.dataset.done);
  clearTimeout(b.copiedFor);
  b.copiedFor = setTimeout(() => { b.textContent = b.dataset.words; }, 1600);
});

// A message in a box at its full height, while it is typed too: it wraps differently on every screen. Each box as the page
// comes and again when a part of the page is changed in place (fitBoxes), as it is typed, and when the window changes.
const fitBox = box => { box.style.height = 'auto'; box.style.height = `${box.scrollHeight + 2}px`; };
function fitBoxes(root) { for (const box of root.querySelectorAll('textarea')) fitBox(box); }
fitBoxes(document);
document.addEventListener('input', e => { if (e.target.matches && e.target.matches('textarea')) fitBox(e.target); });
addEventListener('resize', () => fitBoxes(document));

// A job a page started (the app's build, the setup's import, a backup, a restore, a change to the songs), followed in its
// log box until it ends. The box says where to ask (data-job), where to go once the job is done (data-done) or has failed
// (data-failed, where the page itself says why), and where once this service no longer knows it (data-gone: it started
// again). A look that fails, on the network or in a reply that does not read, is tried again 3 seconds later: one blip,
// or this service starting again, must not leave the log frozen and the buttons waiting.
function followJob(log) {
  // A job followed by its stages (job_wait.html: an import, an app's build): its lamp, its bar and its stages say where it
  // is, from the stage the job says it is at (jobs.STAGES); its output stays behind Details.
  const wait = log.closest('.job-wait');
  const stages = wait ? [...wait.querySelectorAll('[data-stage]')] : [];
  const showStage = j => {
    if (!wait) return;
    const at = Number.isInteger(j.stage) ? j.stage : 0, ended = j.state !== 'running', done = j.state === 'done';
    // Where it failed: the stage it had come to, or the one its failure belongs to (jobs.FAILS_AT: a build refused for
    // its signing key before its first stage's work, the stages before that not reached).
    const bad = j.state !== 'failed' ? -1 : Number.isInteger(j.failed_at) ? j.failed_at : at;
    stages.forEach((li, i) => {
      li.classList.toggle('is-done', done || i < at);
      li.classList.toggle('is-now', !ended && i === at);
      li.classList.toggle('is-bad', i === bad);
    });
    // Half of the stage under way, the whole once done; where it stopped, as far as it came.
    const share = done ? 100 : Math.round(100 * (at + (ended ? 0 : 0.5)) / Math.max(1, stages.length));
    const bar = wait.querySelector('.job-bar');
    bar.style.setProperty('--done', `${share}%`);
    bar.setAttribute('aria-valuenow', String(share));
    wait.querySelector('.job-head .lamp').className = `lamp ${done ? 'on' : j.state === 'failed' ? 'bad' : 'wait'}`;
    wait.classList.toggle('failed', j.state === 'failed');
    // Failed: the head says so in place of what it was doing, where the page gave it the words (data-failed-title).
    const head = wait.querySelector('.job-head');
    if (j.state === 'failed' && head.dataset.failedTitle) head.querySelector('b').textContent = head.dataset.failedTitle;
  };
  const look = async () => {
    try {
      // Asked as the page's own look: signed out meanwhile, the answer is a plain 401, not the sign-in page.
      const r = await fetch(log.dataset.job, { headers: { 'X-Requested-With': 'fetch' }, cache: 'no-store' });
      // Gone with a restart of this service: the page as it is now.
      if (r.status === 404) { location.replace(log.dataset.gone); return; }
      // Signed out meanwhile: the whole page finds out, with the sign-in's own words on why.
      if (r.status === 401) { location.reload(); return; }
      // A proxy's error while this service starts, say: the next look.
      if (!r.ok) { setTimeout(look, 3000); return; }
      const j = await r.json();
      // The job's last lines, the newest in sight.
      log.textContent = j.log.join('\n') || '…';
      log.scrollTop = log.scrollHeight;
      showStage(j);
      if (j.state === 'running') { setTimeout(look, 1000); return; }
      // Its end in the box's colour: done or failed.
      log.classList.add(j.state);
      // Done: the page again, which now says what came of it; failed too where the page says why itself (data-failed).
      const next = j.state === 'done' ? log.dataset.done : log.dataset.failed;
      if (next) { setTimeout(() => location.replace(next), 800); return; }
      // Failed: the log stays, and the buttons work again with their own words back (a build's said "Building…").
      for (const b of document.querySelectorAll('button[disabled][data-again]')) {
        b.disabled = false;
        if (b.dataset.label) b.textContent = b.dataset.label;
      }
      // Why, in the page's words, where the page has a place for it and the job's own lines say it.
      const failed = document.getElementById('job-failed');
      if (failed) {
        if (j.why) failed.textContent = j.why;
        failed.hidden = false;
      }
    } catch (_) {
      // No answer at all, or one that is not the job's: the next look.
      setTimeout(look, 3000);
    }
  };
  look();
}
for (const log of document.querySelectorAll('.log[data-job]')) followJob(log);

// Tables with headings that say data-sort: a click puts the rows in that column's order, a second reverses it.
for (const table of document.querySelectorAll('table.sortable')) {
  const heads = [...table.tHead.rows[0].cells], sortKey = `opendmtq.sort.${location.pathname}`;
  let kept = null;
  try { kept = JSON.parse(sessionStorage.getItem(sortKey)); } catch (_) { /* No storage here. */ }
  heads.forEach((th, col) => {
    if (!th.dataset.sort) return;
    // A key can sort it too; its look (admin.css) is the markup's, there from the start.
    th.tabIndex = 0;
    const go = () => {
      const down = th.getAttribute('aria-sort') !== 'descending';
      for (const other of heads) other.removeAttribute('aria-sort');
      th.setAttribute('aria-sort', down ? 'descending' : 'ascending');
      const body = table.tBodies[0];
      const value = r => (r.cells[col].dataset.v !== undefined ? r.cells[col].dataset.v : r.cells[col].textContent).trim();
      const rows = [...body.rows].sort((a, b) => {
        const order = th.dataset.sort === 'num' ? Number(value(a)) - Number(value(b)) : value(a).localeCompare(value(b));
        return down ? -order : order;
      });
      body.append(...rows);
      // Remembered for this tab: a form on the page brings it back as it was.
      try { sessionStorage.setItem(sortKey, JSON.stringify([col, down])); } catch (_) { /* No storage here. */ }
    };
    th.addEventListener('click', go);
    th.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    // As it was left. A first press sorts downwards, so an upward order is two.
    if (kept && kept[0] === col) { go(); if (!kept[1]) go(); }
  });
}

// A list narrowed to a word as it is typed (the Players and Songs pages): the rows whose data-k has it, or whose number
// (data-n, the songs' # column) is the one typed, a count of those shown (the count's data-of says it, with {shown} and
// {all}; the number alone without), and the line that says none was found. The page's own search box names them:
// data-rows, data-count, data-none, and data-scroll for a box to hide too. What narrows the list beside it (data-narrow: keys of
// one choice, a list to choose from) goes by the words in a row's data-is.
for (const search of document.querySelectorAll('input[type=search][data-rows]')) {
  const narrowing = () => (search.dataset.narrow ? [...document.querySelectorAll(search.dataset.narrow)] : []).filter(f => f.type !== 'radio' || f.checked).map(f => f.value).filter(Boolean);
  const narrow = () => {
    const q = search.value.trim().toLowerCase(), rows = document.querySelectorAll(search.dataset.rows), wanted = narrowing();
    let shown = 0;
    for (const r of rows) {
      // A number typed is that row's number, whole: 12 is song 12, not 112 too.
      const hit = (!q || r.dataset.k.includes(q) || r.dataset.n === q) && wanted.every(w => (r.dataset.is || '').split(' ').includes(w));
      r.style.display = hit ? '' : 'none';
      shown += hit;
    }
    const count = document.querySelector(search.dataset.count);
    count.textContent = q || wanted.length ? (count.dataset.of || '{shown} / {all}').replace('{shown}', shown).replace('{all}', rows.length) : rows.length;
    const none = document.querySelector(search.dataset.none);
    none.hidden = shown > 0;
    // Nothing was searched: what there is none of, by what is chosen beside the search.
    if (none.dataset.of) none.textContent = (!q && JSON.parse(none.dataset.of)[wanted[0]]) || none.dataset.words;
    // No empty table under the message.
    if (search.dataset.scroll) document.querySelector(search.dataset.scroll).hidden = !shown;
    // Who goes by what is shown (the Songs page's ticks) hears of it.
    document.dispatchEvent(new CustomEvent('odq:narrowed'));
  };
  search.addEventListener('input', narrow);
  if (search.dataset.narrow) {
    document.addEventListener('change', e => { if (e.target.matches(search.dataset.narrow)) narrow(); });
    // Rows that came anew from a change in place: as narrow as the list was.
    document.addEventListener('odq:swapped', narrow);
  }
}

// A row's More (the Players page's, the Accounts page's). On the Players page a row's panel is made from the page's one
// (the template player-more) when its More first opens, for that row's player as its data-* say: the address it sends to
// (data-act), the name to change (data-name), the name its questions say (data-who) and the number in its words
// (data-id). A row the owner never opens carries none of it: four forms in every row made a page of many players slow to
// lay out. The Accounts page's rows carry their own panel, its four buttons, from the start. One open at a time, and it
// closes by a press anywhere else or Esc. Rename does nothing until the name has changed.
(() => {
  const made = document.getElementById('player-more');
  if (!document.querySelector('.row-more')) return;
  // A row's own panel: the page's one, its places filled in for the row's player.
  const panel = more => {
    const { act, name, who, id } = more.dataset;
    const form = made.content.firstElementChild.cloneNode(true);
    // Rename, Reset and Delete go to this player's address, which says whom the page saw the number belong to.
    // By its attribute: its buttons named "action" stand in for form.action.
    form.setAttribute('action', act);
    const field = form.querySelector('input[name=name]'), rename = form.querySelector('button[value=rename]');
    // The name as it is now; none yet leaves the field empty, its placeholder the "Player <n>" the pages show.
    field.value = name;
    field.placeholder = field.placeholder.replace('{id}', id);
    field.setAttribute('aria-label', field.getAttribute('aria-label').replace('{id}', id));
    // The questions before what cannot be undone name the player (by a function: a name with a $ in it stays as typed).
    for (const b of form.querySelectorAll('[data-ask]')) b.dataset.ask = b.dataset.ask.replace('{who}', () => who);
    const check = () => { rename.disabled = field.value.trim() === name; };
    field.addEventListener('input', check);
    check();
    return form;
  };
  // The panel floats over the page, not inside its card: a card is clipped to its cut corner and blurs what is behind it,
  // so anything inside it that reaches past its edge is cut off or drawn under the next card, and the table's own scroll
  // box cuts it too (a list of one or two players opened it below the card). So the panel goes on the page's top layer (a
  // popover), placed by hand under its More, right-aligned to it, or above it when the window has no room below; on a
  // phone across the whole row, as it opened in place before. Placed again as the page or the table scrolls, or the
  // window changes size. A browser without popovers keeps the panel where it is.
  const floats = 'showPopover' in HTMLElement.prototype;
  const place = more => {
    const box = more.querySelector('.row-more-in');
    if (!floats || !box || !more.open) return;
    // On the top layer by the page itself (a scroll may place it before its toggle has made it one).
    if (!box.popover) box.popover = 'manual';
    if (!box.matches(':popover-open')) box.showPopover();
    const at = more.querySelector('summary').getBoundingClientRect();
    // On a phone the row's width, as it was; elsewhere the panel's own 300 px; never wider than the window allows.
    const row = more.closest('tr').getBoundingClientRect();
    const phone = matchMedia('(max-width: 700px)').matches;
    const width = Math.min(phone ? row.width : 300, innerWidth - 16);
    box.style.width = `${width}px`;
    // Its right edge on More's (a phone: the row's left), and inside the window by 8 px on both sides.
    const left = phone ? row.left : at.right - width;
    box.style.left = `${Math.max(8, Math.min(left, innerWidth - width - 8))}px`;
    // Below More, overlapping its foot a little as before; above it when the panel would pass the window's foot and fits
    // above; otherwise as low as it fits.
    const high = box.offsetHeight;
    const below = at.bottom - 4, above = at.top + 4 - high;
    const top = below + high <= innerHeight - 8 ? below : above >= 8 ? above : Math.max(8, innerHeight - 8 - high);
    box.style.top = `${top}px`;
  };
  // A details' toggle does not bubble: heard on its way down, once for every row.
  document.addEventListener('toggle', e => {
    const more = e.target;
    if (!more.matches || !more.matches('.row-more')) return;
    if (!more.open) {
      // Closed: its panel leaves the top layer with it.
      const box = more.querySelector('.row-more-in');
      if (floats && box && box.matches(':popover-open')) box.hidePopover();
      return;
    }
    // Made once: closed and opened again, the row keeps what was typed in it, as a form of its own did. A row that carries
    // its own (the Accounts page's) has it already.
    let box = more.querySelector('.row-more-in');
    if (!box) {
      if (!made) return;
      box = panel(more);
      more.append(box);
    }
    // Shown and hidden by the page itself (manual): a press elsewhere closes it through the details, below.
    if (floats && !box.popover) box.popover = 'manual';
    for (const other of document.querySelectorAll('.row-more[open]')) if (other !== more) other.open = false;
    place(more);
  }, true);
  // Kept beside its More while anything scrolls (the page, the table's own box) or the window changes.
  const follow = () => { for (const open of document.querySelectorAll('.row-more[open]')) place(open); };
  document.addEventListener('scroll', follow, { capture: true, passive: true });
  addEventListener('resize', follow, { passive: true });
  document.addEventListener('pointerdown', e => {
    if (e.target.closest('.row-more') || document.getElementById('ask').open) return;
    for (const open of document.querySelectorAll('.row-more[open]')) open.open = false;
  });
  // Esc closes an open panel too, as a press elsewhere does, the keyboard's place back on its More (a disclosure's own
  // close; the question a panel's button asks closes first, by itself).
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || document.getElementById('ask').open) return;
    const open = document.querySelector('.row-more[open]');
    if (!open) return;
    e.preventDefault();
    open.open = false;
    open.querySelector('summary').focus();
  });
})();

// The Recordings page's delete of those ticked: the button says how many it would delete (data-n, with {n}; data-none
// before any), waits until there is at least one, and stays at the screen's foot once something is ticked.
// Heard on the page, and counted again when the list is changed in place (bulkCount).
function bulkCount() {
  const bulk = document.getElementById('rec-bulk');
  if (!bulk) return;
  const n = bulk.form.querySelectorAll('input[name=sel]:checked').length;
  bulk.disabled = n === 0;
  bulk.parentElement.classList.toggle('on', n > 0);
  bulk.textContent = n ? bulk.dataset.n.replace('{n}', n) : bulk.dataset.none;
}
document.addEventListener('change', e => { if (e.target.matches && e.target.matches('input[name=sel]')) bulkCount(); });
bulkCount();

// A recording to watch (the Recordings page, data-src): hls.js where it works; Safari plays HLS itself.
(() => {
  const video = document.getElementById('rec-video');
  if (!video) return;
  const url = video.dataset.src;
  // The box takes the recording's shape (admin.css has the usual phone stream's).
  video.addEventListener('resize', () => {
    if (video.videoWidth && video.videoHeight) video.style.setProperty('--ar', video.videoWidth / video.videoHeight);
  });
  if (window.Hls && Hls.isSupported()) {
    // Ten seconds fetched ahead, as on the portal: left alone hls.js fetches half a minute at once, right as the sound starts.
    const ahead = 10;
    // The sound is AAC-LC, as phones encode it. Unnamed, hls.js takes it for HE-AAC in Chrome and fills the gap where a
    // recording's sound starts after its picture with HE-AAC silence, which garbles all the sound after it (as on the portal).
    const hls = new Hls({ defaultAudioCodec: 'mp4a.40.2', maxBufferLength: ahead, maxMaxBufferLength: ahead * 2 });
    hls.loadSource(url);
    hls.attachMedia(video);
    // Watch was just clicked: straight on, if the browser lets it, once that stretch is in. If that takes a while, the
    // network paces the fetching: a few seconds in hand are enough then (or after a while what there is: a very short
    // recording). From where the media starts, which can be a little after 0: hls.js would stall there and seek over it.
    const clicked = performance.now();
    let started = false;
    const begin = () => {
      if (started) return;
      started = true;
      if (video.buffered.length && video.currentTime < video.buffered.start(0)) video.currentTime = video.buffered.start(0);
      video.play().catch(() => {});
    };
    setTimeout(begin, 6000);
    hls.on(Hls.Events.FRAG_BUFFERED, () => {
      if (!video.buffered.length) return;
      const left = video.buffered.end(video.buffered.length - 1) - video.currentTime;
      if (left >= 3 && (left >= ahead - 2 || performance.now() - clicked > 1500)) begin();
    });
  } else {
    video.src = url;
  }
})();

// The game server's state as a page just fetched shows it (this page again, or the frame alone: look() in status.py): the
// bar's word for a server that is not answering and the sentence above the page, put in place or taken away, every time.
// Only from a whole page: a refusal (signed out meanwhile) has neither, and must not take them away.
function serverState(page) {
  if (!page.querySelector('.bar-end')) return;
  const end = document.querySelector('.bar-end');
  const now = end && end.querySelector(':scope > .state'), fresh = page.querySelector('.bar-end > .state');
  if (end) {
    // The word where it stands, at the bar's end before the language keys, as the page itself puts it.
    if (fresh && now) now.replaceWith(fresh);
    else if (fresh) end.prepend(fresh);
    else if (now) now.remove();
  }
  const slot = document.getElementById('server-alert'), said = page.getElementById('server-alert');
  if (slot && said) slot.replaceChildren(...said.childNodes);
}

// The status page's tiles and resources look again by themselves: an owner may keep this page open on the side. A new
// point every five minutes in the resources' charts. The things to look at first, the bar's word and the sentence above the
// page with them.
if (document.getElementById('tiles')) {
  const lookAgain = async () => {
    if (document.hidden) return;
    try {
      const page = new DOMParser().parseFromString(await (await fetch(location.href, { headers: { 'X-Requested-With': 'fetch' } })).text(), 'text/html');
      const fresh = page.getElementById('tiles');
      if (fresh) document.getElementById('tiles').replaceChildren(...fresh.children);
      const res = page.getElementById('resources');
      if (res) document.getElementById('resources').replaceChildren(...res.children);
      const attention = page.getElementById('attention');
      if (attention) document.getElementById('attention').replaceChildren(...attention.childNodes);
      serverState(page);
    } catch (_) { /* The next look. */ }
  };
  setInterval(lookAgain, 30000);
  // A tab out of sight asks nothing; looked at again, it catches up at once.
  document.addEventListener('visibilitychange', () => { if (!document.hidden) lookAgain(); });
} else if (document.querySelector('.auth-form') && document.getElementById('server-alert')) {
  // Every other page signed in looks at the frame alone, as often: the bar's word and the sentence come and go with the
  // game server while the page stays open. Asked for this page (for=), whose own rules say which sentence it shows.
  const look = new URL('look', document.querySelector('.bar .logo').href);
  look.searchParams.set('for', document.body.dataset.page || '');
  const lookAgain = async () => {
    if (document.hidden) return;
    try {
      const r = await fetch(look, { headers: { 'X-Requested-With': 'fetch' }, cache: 'no-store' });
      if (r.ok) serverState(new DOMParser().parseFromString(await r.text(), 'text/html'));
    } catch (_) { /* The admin service itself away a moment: the next look. */ }
  };
  setInterval(lookAgain, 30000);
  // A tab out of sight asks nothing; looked at again, it catches up at once.
  document.addEventListener('visibilitychange', () => { if (!document.hidden) lookAgain(); });
}

// The Logs page's requests: new ones come in by themselves while Keep updating is ticked, and a tap on an address filters
// by it.
(() => {
  const box = document.getElementById('log-rows'), follow = document.getElementById('log-follow');
  if (!box || !follow) return;
  // On a phone the list a page of 50 at a time (a laptop's has a box of its own that scrolls): all of them in one column
  // made the page 48 screens long. Newer and Older under it, as the Plays tab has them; the newest page first, and kept
  // while new requests come in. The list's top is brought into view at each other page.
  const PER = 50, phone = matchMedia('(max-width: 700px)');
  let page = 0;
  const pager = document.createElement('p');
  pager.className = 'pager';
  const newer = document.createElement('button'), older = document.createElement('button'), where = document.createElement('span');
  newer.type = older.type = 'button';
  newer.className = older.className = 'btn btn-sm';
  newer.textContent = box.dataset.newer;
  older.textContent = box.dataset.older;
  where.className = 'meta-inline';
  pager.append(newer, where, older);
  const paged = () => {
    const rows = box.querySelectorAll('tbody tr');
    const pages = Math.max(1, Math.ceil(rows.length / PER));
    page = Math.min(page, pages - 1);
    rows.forEach((row, i) => row.classList.toggle('paged-out', phone.matches && Math.floor(i / PER) !== page));
    if (!phone.matches || pages < 2) { pager.remove(); return; }
    where.textContent = `${page + 1} / ${pages}`;
    newer.hidden = page === 0;
    older.hidden = page === pages - 1;
    box.after(pager);
  };
  const turn = by => {
    page += by;
    paged();
    box.scrollIntoView({ block: 'start' });
  };
  newer.addEventListener('click', () => turn(-1));
  older.addEventListener('click', () => turn(1));
  phone.addEventListener('change', paged);
  paged();
  const url = () => { const u = new URL(location.href); u.searchParams.set('rows', '1'); return u; };
  try { follow.checked = !!localStorage.getItem('opendmtq.follow'); } catch (_) { /* No storage here. */ }
  follow.addEventListener('change', () => { try { localStorage.setItem('opendmtq.follow', follow.checked ? '1' : ''); } catch (_) { /* No storage here. */ } });
  // What the page has of the list, by its tag (ETag): asked with it, the answer is 304 and nothing until a request comes in.
  let have = box.dataset.have || '';
  setInterval(async () => {
    if (!follow.checked || document.hidden) return;
    try {
      const r = await fetch(url(), { headers: have ? { 'If-None-Match': have } : {} });
      // Nothing new.
      if (r.status === 304) return;
      // Signed out meanwhile, or the page failed: the whole page finds out, not a sign-in form in the middle of the list.
      if (r.redirected || !r.ok) { location.reload(); return; }
      box.innerHTML = await r.text();
      have = r.headers.get('ETag') || '';
      paged();
    } catch (_) { /* The next look. */ }
  }, 4000);
  box.addEventListener('click', e => {
    const ip = e.target.dataset && e.target.dataset.filter;
    if (!ip) return;
    document.querySelector('#log-form [name=q]').value = ip;
    document.getElementById('log-form').submit();
  });
})();

// The Maintenance page: a ready-made message in the field, to change or send as it is. Heard on the page, so that it works
// in a part of the page changed in place too.
document.addEventListener('click', e => {
  const b = e.target.closest && e.target.closest('.presets button[data-text]');
  if (!b) return;
  const f = document.querySelector('textarea[name=message]');
  f.value = b.dataset.text;
  f.dispatchEvent(new Event('input', { bubbles: true }));
  f.focus();
});

// The setup's first step. A typed path that named a file: that file in sight in the list.
(() => {
  const picked = document.getElementById('picked');
  if (picked) picked.scrollIntoView({ block: 'nearest' });
})();
// What each file is, two at a time: an archive's look takes 7-Zip a moment, and the page is usable meanwhile. Asked of the
// address its card names (data-what-at).
(() => {
  const queue = Array.from(document.querySelectorAll('[data-what]'));
  async function next() {
    const el = queue.shift();
    if (!el) return;
    try {
      const r = await fetch(el.closest('[data-what-at]').dataset.whatAt + '?path=' + encodeURIComponent(el.dataset.what));
      const j = await r.json();
      el.textContent = j.text;
      el.classList.add(j.ok ? 'ok' : 'bad');
      // A file of no use here: its own import goes (the import would find nothing in it), and the choice of its songs
      // with it, which would do nothing. In the list of what was found, a row goes once none of its files is of use.
      const own = el.closest('li.file') || el.closest('.setup-found > li');
      if (!j.ok && own && ![...own.querySelectorAll('[data-what]')].some(w => !w.classList.contains('bad'))) {
        for (const b of own.querySelectorAll('button')) b.disabled = true;
        for (const choice of own.querySelectorAll('.setup-import label.check')) choice.hidden = true;
      }
    } catch (e) {
      el.textContent = '';
    }
    next();
  }
  next();
  next();
})();

// A page that looks again by itself after a while (data-reload, in milliseconds): the setup's step while the server's own
// build at its start runs, which has no output to follow.
for (const el of document.querySelectorAll('[data-reload]')) setTimeout(() => location.reload(), Number(el.dataset.reload));

// A restart the setup asked for (a new address): which process answers is asked (data-ping) until it is a new one (not
// data-instance) on two looks in a row, then the page goes on (data-back), signed in by the one-time key it carries: a
// new process that answered once may still be bringing the server's other parts up, and the page it went on to was then
// an error. After a minute it says that this takes longer than usual.
(() => {
  const wait = document.getElementById('restart-wait');
  if (!wait) return;
  const started = Date.now();
  let seen = null;
  (async function look() {
    try {
      const r = await fetch(wait.dataset.ping, { cache: 'no-store' });
      const now = r.ok ? (await r.json()).instance : null;
      // The same new process a second time: it has stayed up, and the way back is open.
      if (now && now !== wait.dataset.instance && now === seen) { location.replace(wait.dataset.back); return; }
      seen = now && now !== wait.dataset.instance ? now : null;
    } catch (e) {
      // Not answering yet: it is starting.
      seen = null;
    }
    if (Date.now() - started > 60000) document.getElementById('slow').hidden = false;
    setTimeout(look, 1500);
  })();
})();

// The server stopping (or removing itself) from the Server page: which process answers is asked (data-ping), as a
// restart's page does. Once nothing answers, it has stopped: the heading says so (data-stopped, data-stopped-lead) and
// its light goes off. Should another process answer later (the server started again on its PC), it runs again
// (data-again), with the way back to the Server page.
(() => {
  const wait = document.getElementById('stop-wait');
  if (!wait) return;
  const head = document.getElementById('stop-head'), lead = document.getElementById('stop-lead');
  const lamp = document.getElementById('stop-lamp');
  let stopped = false;
  (async function look() {
    let instance = null;
    try {
      const r = await fetch(wait.dataset.ping, { cache: 'no-store' });
      if (r.ok) instance = (await r.json()).instance;
    } catch (e) {
      // Nothing answers: the server has stopped.
    }
    if (instance === null && !stopped) {
      stopped = true;
      head.textContent = wait.dataset.stopped;
      if (wait.dataset.stoppedLead) lead.textContent = wait.dataset.stoppedLead;
      lamp.className = 'lamp off';
    } else if (instance !== null && instance !== wait.dataset.instance && wait.dataset.again) {
      head.textContent = wait.dataset.again;
      lamp.className = 'lamp on';
      document.getElementById('stop-back').hidden = false;
      return;
    }
    setTimeout(look, 2000);
  })();
})();

// The server's words on what was just done, as a band under the bar when the page changed in place or came back further
// down (where the words at the page's top are out of sight): part of the bar, across it, over the page for a few seconds
// with nothing under it moving; its words where the page's text starts. Several at once (a repair's steps, a restore's
// lines) stand one under another in one place under the bar, each in its own colour: each laid over the last, only the
// last could be read. A press takes them away (each one's cross says so), and they go together by themselves, sooner
// when all went well, later the more there are to read.
// The band is on the page's top layer (a popover the page shows and hides itself), at the bar's foot where the bar stays on
// the screen (--under-bar, measured as it shows), at the screen's foot where the bar goes with the page: a question that
// opens while it shows stands under it, not over it (it was dimmed under the question's scrim). A browser without popovers
// keeps it in the bar, as before. pressed: where the button pressed for this answer stood on the screen (its top and
// foot), when there was one: at the screen's foot the band stands at the screen's top for this answer instead, where it
// would have covered that button and what it changed.
function band(said, pressed) {
  // With a sheet open over the page: a line of its own over the sheet's foot, beside nothing it could cover.
  const sheet = sheetsUp.top();
  if (sheet) { sheetSays(sheet, said); return; }
  const words = document.createElement('span');
  words.className = 'wrap';
  words.append(...said.childNodes);
  said.append(words);
  said.classList.add('float');
  // The one place under the bar for the messages of one answer.
  const bar = document.querySelector('.bar');
  let stack = bar.querySelector(':scope > .said-stack');
  if (!stack) {
    stack = document.createElement('div');
    stack.className = 'said-stack';
    stack.addEventListener('click', () => stack.remove());
    if ('showPopover' in HTMLElement.prototype) stack.popover = 'manual';
    bar.append(stack);
  }
  stack.append(said);
  bandOnTop(stack);
  // At the screen's foot (a phone's) over the button just pressed: at the screen's top for this answer, when the top
  // leaves the button clear. A band as tall as the room above the button too (a repair's seven steps over a button in the
  // middle) stays at the foot, where an answer's words stand: at the top it would cover as much. Weighed again from the
  // foot with each line the answer adds, so the whole answer decides, and an earlier answer's place is not kept.
  stack.classList.remove('at-top');
  const at = stack.getBoundingClientRect();
  if (pressed && Math.abs(at.bottom - innerHeight) < 2 && pressed.bottom > at.top - 8 && at.height + 8 <= pressed.top) stack.classList.add('at-top');
  // Five seconds for one good message, fifteen when one went wrong, and two more for each further line to read.
  const lines = stack.querySelectorAll('.flash.float');
  const wait = ([...lines].every(m => m.classList.contains('ok')) ? 5000 : 15000) + 2000 * (lines.length - 1);
  clearTimeout(stack.leaving);
  stack.leaving = setTimeout(() => stack.remove(), wait);
}
// What was done, said in the sheet that stays open: over its buttons, or at its end where it has none. What is above it stays where it is.
function sheetSays(sheet, said) {
  let line = sheet.querySelector('.sheet-said');
  if (!line) {
    line = document.createElement('div');
    line.className = 'sheet-said';
    const foot = sheet.querySelector(':scope > .sheet-foot, :scope > form > .sheet-foot');
    if (foot) foot.before(line); else sheet.append(line);
  }
  line.append(said);
  const lines = line.querySelectorAll('.flash');
  clearTimeout(line.leaving);
  line.leaving = setTimeout(() => { for (const one of line.querySelectorAll('.flash')) one.remove(); if (!line.childElementCount) line.remove(); },
    ([...lines].every(m => m.classList.contains('ok')) ? 5000 : 15000) + 2000 * (lines.length - 1));
}
// The band shown, or shown again, on the top of the page's top layer: over whatever opened there before it (a question).
function bandOnTop(stack = document.querySelector('.bar > .said-stack')) {
  if (!stack || !stack.popover) return;
  stack.style.setProperty('--under-bar', `${Math.max(0, stack.parentElement.getBoundingClientRect().bottom)}px`);
  if (stack.matches(':popover-open')) stack.hidePopover();
  stack.showPopover();
}

// A switch or a small change (a form marked data-inplace) changes the page where it is: sent in the background, the page as
// the server now has it is read, and the parts of this page that show what changed (marked data-region, each by its id)
// are put in place of their old selves; a part the page no longer has (a player deleted) goes. The server's words on
// what was done (data-said) come as the pages' message at the foot of the screen. Nothing else moves: no white flash, the
// same place on the page, the same search, the focus on the same button. The form works as before without scripts (the
// page loads again), and does so here too when the sending fails or the sign-in has ended (the server then says why).
// An answer that is a job to follow (data-job) or another page loads that page.
(() => {
  // The message at the foot of the screen, as the pages float the server's words: a press takes it away, and it goes by
  // itself, a good one sooner.
  const say = (doc, pressed) => {
    for (const old of document.querySelectorAll('.flash[data-said]')) old.remove();
    // What was undone, or can be (goals.js), is said in a line of its own.
    for (const m of doc.querySelectorAll('.flash[data-said]')) band(document.importNode(m, true), pressed);
  };
  // The parts that changed, put in place; the focus kept on the same control of a part that was replaced.
  const swap = (doc, which = '[data-region][id]') => {
    const active = document.activeElement;
    let refocus = null;
    for (const old of document.querySelectorAll(which)) {
      const fresh = doc.getElementById(old.id);
      if (!fresh) { old.remove(); continue; }
      if (fresh.outerHTML === old.outerHTML) continue;
      // Which of the part's controls had the focus, by its place among them. One in a row's More panel (a switch pressed
      // there) gives its More's place instead: the part comes back with that panel closed, which holds no focus, and the
      // keyboard's place goes back to the More it opened, as Esc takes it there; the same keys then open it again.
      if (active && old.contains(active)) {
        const all = [...old.querySelectorAll('button, a[href], input, select, textarea, summary, [tabindex]')];
        const more = active.closest('.row-more');
        refocus = [old.id, all.indexOf(more ? more.querySelector('summary') : active)];
      }
      old.replaceWith(document.importNode(fresh, true));
    }
    // What the pages do to their parts as they come: the players' choices, the boxes' height, the list's search, the count
    // on the recordings' delete.
    fillChoices(document);
    fitBoxes(document);
    for (const search of document.querySelectorAll('input[type=search][data-rows]')) if (search.value) search.dispatchEvent(new Event('input'));
    bulkCount();
    if (refocus) {
      const part = document.getElementById(refocus[0]);
      const all = part ? [...part.querySelectorAll('button, a[href], input, select, textarea, summary, [tabindex]')] : [];
      const next = all[refocus[1]] || all[0];
      if (next) next.focus({ preventScroll: true });
      // That control is gone with what it changed (everything is unlocked): in a sheet, on with the first one at its foot.
      const sheet = part && part.closest('dialog[open]');
      if (sheet && !sheet.contains(document.activeElement)) ([...sheet.querySelectorAll('.sheet-foot button, .sheet-foot a[href]')].find(b => b.checkVisibility() && !b.disabled) || sheet.querySelector('.sheet-close')).focus({ preventScroll: true });
    }
  };
  document.addEventListener('submit', async e => {
    const form = e.target, button = e.submitter;
    // The form's own attributes, not its properties: a field named "action" (most of these forms have one) stands in for
    // form.action.
    const method = (form.getAttribute('method') || 'get').toLowerCase();
    if (e.defaultPrevented || method !== 'post' || !(form.dataset.inplace !== undefined || (button && button.dataset.inplace !== undefined))) return;
    // Sent the usual way once: after a failure here, or for the sign-in that ended.
    if (form.dataset.plain) { delete form.dataset.plain; return; }
    e.preventDefault();
    // Where it goes: the pressed button's own address, or the form's, or this page's when it names none, as a browser sends it.
    const url = button && button.hasAttribute('formaction') ? button.formAction : new URL(form.getAttribute('action') || location.href, location.href).href;
    const body = new FormData(form);
    if (button && button.name) body.append(button.name, button.value);
    // Where the page is now, for an answer that is this page anew.
    const back = sessionStorage.getItem('odq-back');
    // Done, either way: the form can be sent again, and the page is not taken back to where it was (nothing moved).
    const done = () => {
      delete form.dataset.sent;
      if (button) button.removeAttribute('aria-busy');
      sessionStorage.removeItem('odq-back');
    };
    // The usual way: the page loads again with the answer. A question asked before (data-ask) is not asked twice.
    const plain = () => {
      done();
      form.dataset.plain = '1';
      if ((button && button.dataset.ask) || form.dataset.ask) form.dataset.answered = '1';
      form.requestSubmit(button || undefined);
    };
    let r, html;
    try {
      r = await fetch(url, { method: 'POST', body, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' });
      html = await r.text();
    } catch (_) {
      plain();
      return;
    }
    // The sign-in ended: nothing was done, and the usual way says so on the sign-in page.
    if (r.status === 401) { plain(); return; }
    done();
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const there = new URL(r.url, location.href);
    // Done, and more of the page changed than its parts (a tile that came or went): it loads anew, where it was, and says it.
    const load = doc.querySelector('[data-load]');
    if (load) {
      if (back) sessionStorage.setItem('odq-back', back);
      sheetsUp.sent();
      location.assign(new URL(load.dataset.load, location.href).href);
      return;
    }
    // A job to follow, or another page: that page, as it would have come.
    if (doc.querySelector('[data-job]') || there.pathname !== location.pathname) { sheetsUp.sent(); location.assign(there.href); return; }
    // An answer without any of the parts this changes in place (the service's own error page, or a list now empty): the
    // page as it would have come.
    if (!doc.querySelector('[data-region][id]')) { document.open(); document.write(html); document.close(); window.odqChanges = (window.odqChanges || 0) + 1; return; }
    // Where the button pressed stands (the page does not move, and its new self stands there too).
    const pressed = button && button.isConnected ? button.getBoundingClientRect() : null;
    swap(doc);
    // The page's own parts that follow what changed (the Settings card's sheets) hear of it, with the form that was sent and the answer.
    document.dispatchEvent(new CustomEvent('odq:swapped', { detail: { form, doc } }));
    // Said once the sheet that is done with is closed: on the page then, and in the one that stays open.
    say(doc, pressed);
    // How many changes the page has made in place: the pages' tests wait for the next one.
    window.odqChanges = (window.odqChanges || 0) + 1;
  });
  // A trial sign-in made in a window of its own: back on this page, its tile says what came of it.
  let away = false;
  document.addEventListener('submit', e => {
    if (!e.defaultPrevented && ((e.submitter && e.submitter.formTarget) || e.target.target) === '_blank') away = true;
  });
  addEventListener('focus', async () => {
    if (!away) return;
    away = false;
    try {
      const r = await fetch(location.href, { headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' });
      // The tiles alone: a sheet that is open keeps what is in it.
      if (r.ok) swap(new DOMParser().parseFromString(await r.text(), 'text/html'), '.set-tiles [data-region][id]');
    } catch (_) { /* away: the page stays as it was */ }
  });
})();

// Back to a page whose form was sent (the busy button's part above kept where it was): the same search, the same place in
// the list. Last, once the lists above can narrow to a search. A page that answers with what it shows only once (a new
// password, a new token: data-once) shows that instead, wherever the form was sent from.
(() => {
  const back = JSON.parse(sessionStorage.getItem('odq-back') || 'null');
  sessionStorage.removeItem('odq-back');
  const once = document.querySelector('[data-once]');
  if (once) {
    // Its top just under the bar where the bar stays on the screen (wider screens); on a phone the bar scrolls away.
    const bar = document.querySelector('.bar');
    const cover = bar && getComputedStyle(bar).position === 'sticky' ? bar.offsetHeight : 0;
    // Where the page arrives (its top), it may be whole on the screen already, under the bar and the menu: then the page
    // stays there. Otherwise its top comes up, with a little room above it, so that its edge and heading read as the top
    // of what is on the screen.
    const at = once.getBoundingClientRect();
    if (at.top < cover || at.bottom > innerHeight) scrollTo(0, Math.max(0, at.top + scrollY - cover - 14));
    // The focus on it too, already in place: the next Tab reaches its copy button, and a screen reader says its heading.
    once.focus({ preventScroll: true });
    return;
  }
  if (!back || back.path !== location.pathname) return;
  const search = document.querySelector('input[type=search]');
  if (search && back.q) { search.value = back.q; search.dispatchEvent(new Event('input')); }
  // Further down the page, the message about what was done comes as a band under the bar: it would be out of sight at the
  // top. A good one leaves by itself. Floated before the page goes back to where it was: left at the page's top until
  // then, the messages pushed everything under them down by their own height and gaps, and the page came back that much
  // short (a repair's seven steps: its button about 410 px lower, on a phone out of sight under the band).
  if (back.y > 0) {
    // The band under the bar, as a change made in place says it.
    for (const m of document.querySelectorAll('main .flash[data-said]')) band(m, back.pressed);
  }
  scrollTo(0, back.y);
  // An answer about one card (the Server page's port, name, password: its address names the card): the card's top just
  // under the bar and the band, where it lay under them, its heading and first lines hidden.
  const card = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (card) {
    const bar = document.querySelector('.bar');
    const stack = bar.querySelector(':scope > .said-stack');
    const cover = (getComputedStyle(bar).position === 'sticky' ? bar.getBoundingClientRect().bottom : 0)
      + (stack && getComputedStyle(stack).position !== 'fixed' ? stack.getBoundingClientRect().height : 0);
    const top = card.getBoundingClientRect().top;
    if (top < cover + 14 || top > innerHeight - 60) scrollBy(0, top - cover - 14);
  }
})();

// The Server page's Settings card (settings_card.html) and its changes (settings_sheets.html). A tile's Details opens its
// part under the tile's row (its wrapper keeps it open while the part itself comes anew with each change in place). A
// tile's button opens its change in a sheet at the window's right edge: a dialog over the page darkened behind it, which
// goes through the change's steps one page at a time. Its head says where it is among them (the steps on its path: the
// change chosen on its first page, the kind of database chosen, the certificates' step where it was asked for); its foot
// has Back and the page's one main button: Next, or the step's own action (Move, Apply, Save), which sends its form through
// the form's own checks. A step's check runs by itself as it is reached (again after its fields changed, and after it stopped), and its
// list comes back from the server in place; Next waits for it to pass. Esc or Close closes the sheet, the keyboard's place
// back on the button that opened it; what was typed stays for the next time it opens.
(() => {
  // (The sheets without steps are a page's own: goals.js.)
  const sheets = [...document.querySelectorAll('dialog.sheet:not([data-own])')];
  // Details: open or closed, said on its button; said again once the tiles come anew from a change made in place.
  const syncMore = () => {
    for (const b of document.querySelectorAll('.tile-more[aria-controls]')) {
      const wrap = document.getElementById(b.getAttribute('aria-controls'));
      if (wrap) b.setAttribute('aria-expanded', wrap.hidden ? 'false' : 'true');
    }
  };
  document.addEventListener('click', e => {
    const b = e.target.closest('.tile-more[aria-controls]');
    if (!b) return;
    const wrap = document.getElementById(b.getAttribute('aria-controls'));
    if (!wrap) return;
    const opening = wrap.hidden;
    // One part open at a time: the one asked for, under its tile's row.
    for (const other of document.querySelectorAll('.set-more')) other.hidden = true;
    wrap.hidden = !opening;
    syncMore();
  });
  document.addEventListener('odq:swapped', syncMore);
  // Back on the details that were open when the page was sent: their last button, pressed again.
  const again = document.querySelector('.set-more:not([hidden]) [autofocus]');
  if (again) again.focus({ preventScroll: true });
  // The tile it was pressed for, which may stand in another place now: on the screen, where its light shows it.
  document.querySelector('.set-tile.moved')?.scrollIntoView({ block: 'nearest' });
  // Code to copy: the page's one copy button (data-copy with no element named copies the code in its own box).
  if (!sheets.length) return;
  for (const sheet of sheets) setUp(sheet);
  // A tile's button: its sheet, at the page it was left on (or its first). A sheet the address names (its link followed
  // before this script ran) opens too, as does the database's while a move it started runs (its stages).
  document.addEventListener('click', e => {
    const a = e.target.closest('[data-sheet]');
    if (!a) return;
    const sheet = document.getElementById(a.dataset.sheet);
    if (!sheet || !sheet.openSheet) return;
    e.preventDefault();
    // Some buttons name the step they are about (a service's secret to type again: data-at).
    sheet.openSheet(a.dataset.at, a);
  });
  const named = location.hash.length > 1 && sheets.find(s => `#${s.id}` === location.hash);
  const moving = sheets.find(s => s.dataset.openAt);
  if (moving) moving.openSheet();
  else if (named) named.openSheet();

  function setUp(sheet) {
    const pages = [...sheet.querySelectorAll('[data-page]')];
    const list = sheet.querySelector('.sheet-steps');
    const body = sheet.querySelector('.sheet-body');
    const back = sheet.querySelector('[data-back]');
    const next = sheet.querySelector('[data-next]');
    const nextWords = next.textContent;
    const closeWords = sheet.querySelector('[data-close]').getAttribute('aria-label');
    // The steps asked for on the way (the certificates'), and the forms' fields changed since their last check.
    const added = new Set(pages.filter(p => p.hasAttribute('data-added')).map(p => p.dataset.page));
    const dirty = new WeakMap();
    let at = null;
    let sending = null;
    // The step that comes once the server has looked at the answers of the one before it.
    let ahead = null;
    const formOf = page => page.closest('form');
    // The change chosen on the first page, else the sheet's one form's.
    const path = () => {
      const chosen = sheet.querySelector('input[data-flow]:checked');
      if (chosen) return chosen.value;
      const form = sheet.querySelector('[data-flow-form]');
      return form ? form.dataset.flowForm : '*';
    };
    // A step that is for one kind of what was chosen (data-when="kind=mysql,pgsql").
    // Before anything is chosen, a step marked so counts as on the path (the network kinds' Where, which come first).
    const when = page => {
      if (!page.dataset.when) return true;
      const [name, values] = page.dataset.when.split('=');
      const form = formOf(page);
      const field = form && form.elements[name];
      const value = field ? field.value : '';
      if (!value && page.hasAttribute('data-when-unset')) return true;
      return values.split(',').includes(value);
    };
    // Whether the move's check found another server's data where it goes (its list's data-has-data).
    const dataThere = () => {
      const wrap = sheet.querySelector('.check-wrap[data-has-data]');
      return !!wrap && wrap.dataset.hasData === '1';
    };
    const onPath = page => {
      if (page.dataset.path === 'job') return !!sheet.dataset.openAt;
      if (sheet.dataset.openAt) return false;
      if (page.dataset.path !== '*' && page.dataset.path !== path()) return false;
      if (!when(page)) return false;
      // The question about the data there, only where the check found some.
      if (page.hasAttribute('data-if-data') && !dataThere()) return false;
      return !page.hasAttribute('data-optional') || added.has(page.dataset.page);
    };
    const route = () => pages.filter(onPath);
    const checkOf = page => page.querySelector('.check-wrap');
    const passed = page => {
      const wrap = checkOf(page);
      return !wrap || wrap.dataset.ok === '1';
    };
    // The foot for the page: Back from the second page on; Next, the step's own action, or Close on the last page that
    // has none; Next waits for the check to pass.
    const foot = () => {
      const steps = route();
      const i = steps.indexOf(at);
      // A step asked for on the way is offered only where it can be on the path (no certificates for a file on this PC).
      for (const add of sheet.querySelectorAll('[data-add]')) {
        const target = pages.find(p => p.dataset.page === add.dataset.add);
        add.hidden = !target || !when(target) || (added.has(target.dataset.page) && at === target);
        // On a check's page only where it stopped at encryption or a certificate (its list's data-certs).
        if (add.hasAttribute('data-certs-only')) {
          const wrap = add.closest('[data-page]') && add.closest('[data-page]').querySelector('.check-wrap');
          if (!wrap || wrap.dataset.certs !== '1') add.hidden = true;
        }
      }
      // Where a check stopped, the step that puts it right is its list's one button (data-put), and Check again a quiet one.
      const result = at.hasAttribute('data-check') && checkOf(at);
      if (result && result.dataset.put !== undefined) {
        const put = result.dataset.put;
        for (const to of at.querySelectorAll('button[data-put]')) to.hidden = to.dataset.put !== put;
        const again = at.querySelector('.check-acts [data-run]');
        for (const look of ['btn', 'btn-sm']) again.classList.toggle(look, !put);
        again.classList.toggle('linkish', !!put);
      }
      // An authority's file only for a certificate that is checked.
      for (const part of sheet.querySelectorAll('[data-tls]')) {
        const form = part.closest('form');
        const mode = form && form.elements.tls ? form.elements.tls.value : '';
        if (part.querySelector('input.path') && part.querySelector('input.path').value) part.hidden = false;
        else part.hidden = mode !== part.dataset.tls;
      }
      back.hidden = i <= 0;
      next.textContent = at.dataset.go || (i === steps.length - 1 ? (at.dataset.doneWords || closeWords) : nextWords);
      next.disabled = at.hasAttribute('data-check') && !passed(at);
      // What a check offers once it passed (a person to look up in a directory).
      for (const part of at.querySelectorAll('[data-after-check]')) part.hidden = !passed(at);
      // What happens, by what the check found and the choice made for it on the page before: another server's data
      // there used as it is, or replaced; else the plain lines.
      const form = sheet.querySelector('[data-happens]') && sheet.querySelector('[data-happens]').closest('form');
      if (form) {
        const there = form.querySelector('input[name=there]:checked');
        const mode = !dataThere() ? 'plain' : there && there.value === 'use' ? 'use' : 'replace';
        for (const li of form.querySelectorAll('[data-happens]')) li.hidden = li.dataset.happens !== mode;
      }
    };
    // The steps' names where they fit on the sheet's one line; else the step now's alone, the others by their numbers
    // (a long last step, "Use this database", in a sheet as narrow as a laptop's gives it); and where seven steps leave no
    // room even so (a phone), the numbers smaller and closer.
    const fit = () => {
      if (!list || list.hidden) return;
      list.classList.remove('tight', 'tighter');
      const shown = [...list.children].filter(li => !li.hidden);
      // A number or a name past its step's own box (the steps squeezed together), or the last step past the line's room.
      const room = list.getBoundingClientRect().right - parseFloat(getComputedStyle(list).paddingRight);
      const past = el => el && el.getBoundingClientRect().right > room + 1;
      const squeezed = () => past(shown[shown.length - 1])
        || shown.some(li => [...li.querySelectorAll('.n, .name')].some(part => part.getBoundingClientRect().right > li.getBoundingClientRect().right + 1));
      if (squeezed()) list.classList.add('tight');
      if (squeezed()) list.classList.add('tighter');
    };
    addEventListener('resize', () => { if (sheet.open) fit(); });
    // The steps' list for the path as it is now, page the one under way: each numbered, done, under way or to come.
    const mark = page => {
      const steps = route();
      if (list) {
        let n = 0;
        let before = null;
        const now = steps.indexOf(page);
        for (const li of list.children) {
          const p = steps.find(x => x.dataset.page === li.dataset.for);
          li.hidden = !p;
          if (!p) continue;
          n += 1;
          li.querySelector('.n').textContent = n;
          const k = steps.indexOf(p);
          li.classList.toggle('is-done', k < now);
          li.classList.toggle('is-now', k === now);
          // The line into it, none into the first one shown, filled where the step shown before it is done (hidden steps in between
          // do not count).
          li.classList.toggle('first', !before);
          li.classList.toggle('joined', !!before && before.classList.contains('is-done'));
          before = li;
          if (k === now) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
        }
        list.hidden = steps.length < 2;
        fit();
      }
    };
    const show = page => {
      leave(page);
      at = page;
      const steps = route();
      for (const p of pages) p.classList.toggle('on', p === page);
      // A step off the path sends none of its fields and is not checked.
      for (const step of sheet.querySelectorAll('fieldset.step')) step.disabled = !steps.includes(step);
      mark(page);
      foot();
      body.scrollTop = 0;
      // The keyboard's place at the step's title, which a screen reader says; the step's fields are the next Tab away.
      const title = page.querySelector('.step-title');
      if (title && sheet.open) {
        title.tabIndex = -1;
        title.focus({ preventScroll: true });
      }
      if (page.hasAttribute('data-check')) run(page, false);
      // What was chosen, on the last page: the kind and the address (or the file), from the form's fields.
      const recap = page.querySelector('[data-recap]');
      if (recap) recap.textContent = chosen(formOf(page));
      // A step that reads what the others hold fills it in as it comes (followChoices).
      sheet.dispatchEvent(new CustomEvent('odq:step', { detail: { page } }));
    };
    const chosen = form => {
      const kind = form.querySelector('input[name=kind]:checked');
      if (!kind) return '';
      const label = kind.closest('.pick-card').querySelector('b').textContent;
      if (kind.value === 'sqlite') return `${label} · ${form.elements.file.value || form.elements.file.placeholder || ''}`.replace(/ · $/, '');
      const url = form.elements.url && form.elements.url.value.trim();
      if (url) return `${label} · ${url.replace(/(:\/\/[^:@/]*):[^@]*@/, '$1@')}`;
      const host = form.elements.host.value.trim(), port = form.elements.port.value, name = form.elements.name.value;
      return `${label} · ${host}${port ? `:${port}` : ''}${name ? `/${name}` : ''}`;
    };
    // A check that stopped and is left: what put it right may have been done elsewhere (the redirect address registered at the
    // service), with nothing changed here. It runs again when its step is come to again.
    const leave = to => { if (at && at !== to && at.hasAttribute('data-check') && !passed(at)) dirty.set(formOf(at), true); };
    // The check of a step, run where it has not run or its form's fields changed since.
    const run = (page, again) => {
      const wrap = checkOf(page);
      const form = formOf(page);
      if (!wrap || !form) return;
      if (!again && wrap.dataset.ok !== '' && !dirty.get(form)) return;
      dirty.set(form, false);
      wrap.dataset.state = 'running';
      next.disabled = true;
      sending = form;
      form.requestSubmit(page.querySelector('[data-run]'));
    };
    // An address that has the next field's answer in it (a realm's, copied whole): each in its own field, as the server would read it
    // (data-parts: the field's name, what stands in front of its answer, and what may stand there that is none).
    const parts = f => {
      const [name, before, ...none] = f.dataset.parts.split(' ');
      const at = f.value.indexOf(before);
      const other = f.form.elements[name];
      if (at < 0 || !other) return;
      const part = f.value.slice(at + before.length).split(/[/?#]/)[0];
      let text = part;
      try { text = decodeURIComponent(part); } catch (_) { /* a percent sign of its own */ }
      if (text && !none.includes(text) && !other.value.trim()) {
        other.value = text;
        other.dispatchEvent(new Event('input', { bubbles: true }));
      }
      if (other.value.trim()) f.value = f.value.slice(0, at);
    };
    sheet.addEventListener('change', e => { if (e.target.dataset.parts) parts(e.target); });
    sheet.addEventListener('input', e => { if (e.target.dataset.parts && e.inputType === 'insertFromPaste') parts(e.target); });
    // A step's fields as its form's checks hold them, before Next: each that breaks its rule is said under it, the keyboard on the
    // first.
    const valid = page => {
      const form = formOf(page);
      if (!form || page.tagName !== 'FIELDSET') return true;
      for (const f of page.querySelectorAll('[data-parts]')) parts(f);
      const mode = form.querySelector('input[name=by]:checked');
      for (const f of page.querySelectorAll('[data-need]')) f.required = !!mode && f.dataset.need === mode.value;
      const wrong = [...page.querySelectorAll('input, select, textarea')].filter(f => f.willValidate && !f.validity.valid);
      if (!wrong.length) return true;
      sayWrong(form, wrong[0]);
      // (The cards of one choice are one answer.)
      for (const f of wrong.slice(1)) if (f.name !== wrong[0].name && f.closest('.field') !== wrong[0].closest('.field')) sayWrong(form, f, true);
      return false;
    };
    next.addEventListener('click', () => {
      const steps = route();
      const i = steps.indexOf(at);
      if (at.dataset.go) {
        const form = formOf(at);
        const go = at.querySelector('.go-inline button');
        if (!form || !go) return;
        sending = form;
        form.requestSubmit(go);
        return;
      }
      if (i === steps.length - 1) { sheet.close(); return; }
      if (!valid(at)) return;
      // Answers that the server looks at first (the groups of a directory, which may have none of that name): the next step
      // comes with its answer.
      const look = at.querySelector('[data-look]');
      const form = look && !look.matches(':disabled') && formOf(at);
      if (form && [...form.querySelectorAll('[data-places]')].some(p => { const f = form.elements[p.dataset.places]; return !f.matches(':disabled') && f.value.trim(); })) {
        ahead = steps[i + 1];
        sending = form;
        next.disabled = true;
        form.requestSubmit(look);
        return;
      }
      show(steps[i + 1]);
    });
    back.addEventListener('click', () => {
      const steps = route();
      const i = steps.indexOf(at);
      if (i > 0) show(steps[i - 1]);
    });
    sheet.querySelector('[data-close]').addEventListener('click', () => sheetsUp.leave(sheet));
    // A field's step, shown for what is said at the field (a form sent from another step).
    sheet.showStep = page => { if (page !== at && onPath(page)) show(page); };
    // The steps' names, where they are keys (data-fresh): back to any, and ahead as Next goes, past steps that hold what they need.
    if (list) list.addEventListener('click', e => {
      const li = e.target.closest('button') && e.target.closest('li');
      const to = li && pages.find(p => p.dataset.page === li.dataset.for);
      if (!to || to === at) return;
      const steps = route(), short = steps.slice(steps.indexOf(at), steps.indexOf(to)).find(page => [...page.querySelectorAll('input, select, textarea')].some(f => f.willValidate && !f.validity.valid));
      if (short && short !== at) show(short);
      if (short) valid(short); else show(to);
    });
    sheet.addEventListener('close', e => {
      if (e.target !== sheet) return;
      leave(null);
      // The address without the sheet's name.
      if (location.hash === `#${sheet.id}`) history.replaceState(history.state, '', location.pathname + location.search);
      // What its steps kept on their way has a tile of its own, which the page shows once it comes anew.
      if (sheet.querySelector('[data-draft] input')) sheetsUp.after(() => location.assign(location.pathname));
    });
    // A step asked for on the way (Give certificates): on the path from now, and shown.
    sheet.addEventListener('click', e => {
      const add = e.target.closest('[data-add]');
      if (!add) return;
      added.add(add.dataset.add);
      const page = pages.find(p => p.dataset.page === add.dataset.add);
      if (page && onPath(page)) show(page);
    });
    // Back to a step of the path to change it (the last page's recap).
    sheet.addEventListener('click', e => {
      const to = e.target.closest('[data-goto]');
      if (!to) return;
      const page = route().find(p => p.dataset.page === to.dataset.goto);
      if (page) show(page);
    });
    // The encryption's mode: the authority's file where the certificate is checked.
    sheet.addEventListener('change', e => { if (e.target.name === 'tls') foot(); });
    // Check again, pressed: the list turns while it runs.
    sheet.addEventListener('click', e => {
      const again = e.target.closest('[data-run]');
      if (!again) return;
      e.preventDefault();
      run(again.closest('[data-page]'), true);
    });
    // What was typed since a check: the next time its step is reached it runs again.
    sheet.addEventListener('input', e => { if (e.target.form && !e.target.matches('input[name=by]')) dirty.set(e.target.form, true); });
    sheet.addEventListener('change', e => { if (e.target.form && e.target.type === 'file') dirty.set(e.target.form, true); });
    // The check's answer came back in place: the foot follows it; a form whose step closes the sheet once sent (Save)
    // closes it, so that the page's own words at the foot of the screen say what changed.
    document.addEventListener('odq:swapped', e => {
      if (!sheet.open || !at) return;
      // Something the server does not take as it is: said beside its field, in the step that asks it.
      const wrong = document.querySelector('[data-wrong][data-form]');
      const form = wrong && document.getElementById(wrong.dataset.form);
      const to = ahead;
      ahead = null;
      if (form && sheet.contains(form)) {
        sending = null;
        const field = [...form.querySelectorAll(`[name="${CSS.escape(wrong.dataset.field)}"]`)].find(f => !f.matches(':disabled')) || null;
        const page = field && field.closest('[data-page]');
        if (page && onPath(page)) {
          show(page);
          // Its More, or the path of a file, open where it is.
          const more = field.closest('details');
          if (more) more.open = true;
          // (Of a file that was chosen, at its box: its path was not asked for. Of something picked from a list, at its button.)
          const told = field.hidden ? field.closest('[data-drop]').querySelector('input[type=file]') : field.type === 'hidden' ? field.parentElement.querySelector('button') : field;
          told.setCustomValidity(wrong.dataset.words);
          // A button has no check of its own: the words are its field's.
          if (!told.willValidate) told.dataset.bad = wrong.dataset.words;
          // Several groups of one name: their places, to choose one, under the field that names them. One chosen is its answer.
          for (const pick of wrong.querySelectorAll('[data-group]')) {
            const at = form.querySelector(`[data-places="${CSS.escape(pick.dataset.of)}"]`);
            for (const old of at.querySelectorAll(`[data-group="${CSS.escape(pick.dataset.group)}"]`)) old.remove();
            at.append(pick);
            pick.addEventListener('change', () => { const f = form.elements[pick.dataset.of]; f.setCustomValidity(''); unmark(f); });
          }
          // "Left empty, it stays" is not so any more.
          if (field.type === 'password') field.placeholder = '';
          sayWrong(form, told);
          // It stands until anything of the form is changed, which the server looks at anew: another file puts this one right,
          // and the old address the secret that the new one asked for.
          const changed = () => {
            told.setCustomValidity('');
            unmark(told);
            for (const kind of ['input', 'change']) form.removeEventListener(kind, changed);
          };
          for (const kind of ['input', 'change']) form.addEventListener(kind, changed);
          return;
        }
        // About no field of it: over the sheet's buttons, until anything of the form is changed.
        if (wrong.hasAttribute('data-over')) {
          const foot = sheet.querySelector('.sheet-foot');
          formSays(form, wrong.dataset.words, foot);
          form.addEventListener('input', () => { if (foot.previousElementSibling.matches('.form-says')) foot.previousElementSibling.remove(); }, { once: true });
          return;
        }
      }
      if (sending && e.detail && e.detail.form === sending && at.hasAttribute('data-close-after')) {
        sending = null;
        sheet.close();
        return;
      }
      sending = null;
      // An address as the server understood it, in place of the whole one that was pasted.
      const draft = sheet.querySelector('[data-draft] input[data-answers]');
      for (const [name, value] of Object.entries(draft ? JSON.parse(draft.dataset.answers) : {})) {
        for (const f of sheet.querySelectorAll(`input[name="${CSS.escape(name)}"]`)) f.value = value;
      }
      if (to && onPath(to)) { show(to); return; }
      // The path may have changed with the answer (another server's data there adds its step): the list follows it.
      mark(at);
      foot();
      // What was found of one person, under the field that asked for them.
      const person = at.querySelector('.person-found li:last-child');
      // Where a check stopped, the button that puts it right is seen with it, on a phone too.
      const next = person || at.querySelector('.check-wrap[data-put][data-ok="0"] ~ .check-acts');
      if (next) next.scrollIntoView({ block: 'nearest' });
    });
    // A pick's fact on its own line under the pick (an encryption mode's, who may read the figures).
    for (const field of sheet.querySelectorAll('.seg-field')) {
      const fact = field.querySelector('.seg-fact');
      if (!fact) continue;
      field.addEventListener('change', e => { if (e.target.dataset.fact !== undefined) fact.textContent = e.target.dataset.fact; });
    }
    // The change chosen on the first page, or the kind chosen: the steps on the path follow it.
    sheet.addEventListener('change', e => {
      if (e.target.matches('input[data-flow], input[name=kind]')) foot();
    });
    // The kind: its own port (unless another was typed) and its own example of a whole address.
    for (const kind of sheet.querySelectorAll('input[name=kind]')) {
      kind.addEventListener('change', () => {
        const form = kind.form;
        const port = form.querySelector('[data-ports]');
        const url = form.querySelector('[data-examples]');
        const which = kind.value === 'pgsql' ? 1 : 0;
        if (port) {
          const ports = port.dataset.ports.split(' ');
          if (!port.value || ports.includes(port.value)) port.value = ports[which];
        }
        if (url) url.placeholder = url.dataset.examples.split(' ')[which];
      });
    }
    // Field by field or the whole address: the other's place hidden. A whole address pasted fills the fields for the
    // way back (and is not sent once the fields are the way); the fields give the whole address its start.
    for (const by of sheet.querySelectorAll('input[name=by]')) {
      by.addEventListener('change', () => {
        const form = by.form;
        const step = by.closest('.step');
        for (const part of step.querySelectorAll('[data-by]')) part.hidden = part.dataset.by !== by.value;
        const url = form.elements.url;
        const host = form.elements.host, port = form.elements.port, name = form.elements.name, user = form.elements.user;
        if (by.value === 'fields' && url && url.value.trim()) {
          try {
            const u = new URL(url.value.trim());
            if (host && u.hostname) host.value = u.hostname.replace(/^\[|\]$/g, '');
            if (port && u.port) port.value = u.port;
            if (name && u.pathname.length > 1 && form.elements.kind) name.value = decodeURIComponent(u.pathname.slice(1));
            if (user && u.username) user.value = decodeURIComponent(u.username);
          } catch (_) { /* not an address the fields can take: the fields stay as they were */ }
          url.value = '';
        } else if (by.value === 'url' && url && !url.value && host && host.value) {
          const kind = form.elements.kind ? form.elements.kind.value : '';
          const scheme = kind === 'pgsql' ? 'postgres' : kind ? 'mariadb' : (form.elements.tls && form.elements.tls.value !== 'off' ? 'rediss' : 'redis');
          const who = user && user.value ? `${encodeURIComponent(user.value)}@` : '';
          const rest = form.elements.kind ? (name && name.value ? `/${encodeURIComponent(name.value)}` : '') : `/${form.elements.db ? form.elements.db.value || 0 : 0}`;
          url.value = `${scheme}://${who}${host.value}${port && port.value ? `:${port.value}` : ''}${rest}`;
        }
        dirty.set(form, true);
      });
    }
    // A certificate's or a key's file: dropped or chosen, named in its box with its size; or a path typed instead.
    for (const drop of sheet.querySelectorAll('[data-drop]')) {
      const file = drop.querySelector('input[type=file]');
      const path = drop.querySelector('input.path');
      const box = drop.querySelector('.pem-box');
      const way = drop.querySelector('[data-way]');
      const name = drop.querySelector('[data-name]');
      const act = drop.querySelector('.act');
      // A file kept in the server itself has no path: it stays while nothing is given in its place, until it is taken out.
      const kept = path.defaultValue === '#kept' ? name.textContent : '';
      const out = drop.querySelector('[data-out]');
      let stays = !!kept;
      if (kept) path.value = '';
      const said = () => {
        const f = file.files[0];
        if (f) name.textContent = `${f.name} · ${f.size < 1024 ? `${f.size} B` : `${(f.size / 1024).toFixed(1)} KB`}`;
        else if (!path.value) name.textContent = stays ? kept : name.dataset.none;
        drop.classList.toggle('picked', !!f || !!path.value || stays);
        act.textContent = f || path.value || stays ? act.dataset.change : act.dataset.pick;
        // Left empty, its path's field is what it is now: the one that is kept, or none.
        if (kept) path.placeholder = stays ? path.dataset.keeps : path.dataset.example;
      };
      // Sent as what it is: kept, while neither a file nor a path takes its place.
      if (kept) path.form.addEventListener('formdata', e => { if (stays && !file.files.length && !path.value.trim() && e.formData.has(path.name)) e.formData.set(path.name, '#kept'); });
      if (out) {
        out.addEventListener('click', () => {
          stays = !stays;
          out.textContent = stays ? out.dataset.take : out.dataset.stay;
          dirty.set(path.form, true);
          said();
        });
      }
      file.addEventListener('change', said);
      for (const kind of ['dragenter', 'dragover']) box.addEventListener(kind, e => { e.preventDefault(); box.classList.add('over'); });
      for (const kind of ['dragleave', 'drop']) box.addEventListener(kind, () => box.classList.remove('over'));
      box.addEventListener('drop', e => {
        e.preventDefault();
        if (!e.dataTransfer || !e.dataTransfer.files.length) return;
        file.files = e.dataTransfer.files;
        file.dispatchEvent(new Event('change', { bubbles: true }));
      });
      way.addEventListener('click', () => {
        const toPath = path.hidden;
        // Another file or none goes with it, with no key pressed: its step is checked again.
        if (path.form) dirty.set(path.form, true);
        path.hidden = !toPath;
        box.hidden = toPath;
        way.textContent = toPath ? way.dataset.toFile : way.dataset.toPath;
        if (toPath) {
          file.value = '';
          path.focus();
        }
        said();
      });
    }
    // The cache's last page names the store as typed: the whole address (without a password), else the fields'.
    const line = sheet.querySelector('[data-address-line]');
    if (line) {
      const form = line.closest('form');
      const fill = () => {
        const url = (form.elements.url && form.elements.url.value.trim()) || '';
        const host = (form.elements.host && form.elements.host.value.trim()) || '';
        const tls = form.elements.tls ? form.elements.tls.value : 'off';
        const where = url ? url.replace(/(:\/\/[^:@/]*):[^@]*@/, '$1@')
          : host ? `${tls === 'off' ? 'redis' : 'rediss'}://${host}:${form.elements.port.value || 6379}/${form.elements.db.value || 0}` : '';
        if (where) line.textContent = line.dataset.template.replace('{address}', where);
      };
      form.addEventListener('input', fill);
      form.addEventListener('change', fill);
    }
    // A move under way: its stages as its log names them, the last one named under way, those before it done.
    const stages = sheet.querySelector('[data-stages]');
    const log = sheet.querySelector('.log[data-job]');
    if (stages && log) {
      const items = [...stages.children].map(li => {
        const escaped = li.dataset.line.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace('\\{n\\}', '[\\d,.\\s]+');
        return { li, rule: new RegExp(`^${escaped}`) };
      });
      const follow = () => {
        const lines = log.textContent.split('\n');
        let last = -1;
        items.forEach((it, i) => {
          const line = lines.find(l => it.rule.test(l.trim()));
          if (!line) return;
          last = i;
          // The stage says what its line says (the rows' count the copy has).
          it.li.lastElementChild.textContent = line.trim();
        });
        const ended = log.classList.contains('done');
        items.forEach((it, i) => {
          it.li.classList.toggle('is-done', ended ? i <= last : i < last);
          it.li.classList.toggle('is-now', !ended && i === last);
        });
      };
      new MutationObserver(follow).observe(log, { childList: true, characterData: true, subtree: true, attributes: true });
      follow();
    }
    sheet.openSheet = (where, from) => {
      // One sheet for every account of the list: whose it is now, from the button that opened it.
      const account = from && from.dataset.account;
      if (account) {
        const form = sheet.querySelector('form');
        if (form.elements.name.value !== account) dirty.set(form, true);
        form.elements.name.value = account;
        const title = sheet.querySelector('[data-title]');
        title.textContent = title.dataset.title.replace('{name}', account);
        // The services it is linked to already are no choice; the last of an odd number is as wide as the pair above it.
        const linked = (from.dataset.linked || '').split(',');
        const cards = [...sheet.querySelectorAll('.pick-card:has(input[name="service"])')];
        for (const card of cards) card.hidden = card.querySelector('input').disabled = linked.includes(card.querySelector('input').value);
        const free = cards.filter(card => !card.hidden);
        cards.forEach(card => card.classList.toggle('across', free.length % 2 === 1 && card === free[free.length - 1]));
        if (free.length && !free.some(card => card.querySelector('input').checked)) {
          const first = free[0].querySelector('input');
          first.checked = true;
          first.dispatchEvent(new Event('change', { bubbles: true }));
        }
        at = null;
      }
      // One that is filled anew each time (a quest, a mail) begins at its first step each time.
      if ('fresh' in sheet.dataset && !sheet.open) at = null;
      sheetsUp.show(sheet, from);
      // The step asked for, with the change it belongs to chosen on the first page.
      const asked = where && pages.find(p => p.dataset.page === where);
      const flow = asked && sheet.querySelector(`input[data-flow][value="${asked.dataset.path}"]`);
      if (flow) flow.checked = true;
      if (asked && asked.hasAttribute('data-optional')) added.add(where);
      const steps = route();
      show(asked && steps.includes(asked) ? asked : at && steps.includes(at) ? at : steps[0]);
    };
    // The rest is for the sheets whose steps follow a choice made in them (the Sign-in page's, the Accounts page's).
    if (!sheet.querySelector('[data-show], [data-fill]')) return;
    followChoices(sheet);
    keepTyped();
    // Enter in a field goes on as Next does (the browser's own choice would be the form's first button, a check's); in the
    // check's own field, its button.
    sheet.addEventListener('keydown', e => {
      if (e.key !== 'Enter' || e.isComposing || !e.target.matches('input:not([type=file])')) return;
      e.preventDefault();
      const own = e.target.closest('[data-after-check]');
      if (own) own.querySelector('button').click();
      else if (!next.disabled) next.click();
    });

    // What was typed into steps whose check has not passed yet (data-keep) is there again when the page was loaded anew, at the
    // step it was left at: in this window alone, and never a password or a file. Where one of those had been given, it is the first
    // such step instead: the check would stop for want of it. A check that passed keeps it in the server.
    function keepTyped() {
      const name = sheet.dataset.keep;
      if (!name) return;
      const form = sheet.querySelector('form');
      const fields = [...form.elements].filter(f => f.name && f.matches('input, select, textarea') && !f.matches('[type=hidden], [type=password], [type=file]'));
      const unkept = [...form.elements].filter(f => f.name && f.matches('[type=password], [type=file]'));
      const picked = f => f.matches('[type=radio], [type=checkbox]');
      const key = f => `${f.name}|${picked(f) ? f.value : f.id}`;
      let kept = null;
      try { kept = JSON.parse(sessionStorage.getItem(name)); } catch (_) { /* a browser that keeps nothing for pages: as before */ }
      // Kept in the server by now, or added: nothing more to bring back.
      const over = () => !!sheet.querySelector('[data-draft] input');
      const keep = () => {
        try {
          if (over()) sessionStorage.removeItem(name);
          else if (at) sessionStorage.setItem(name, JSON.stringify({ at: at.dataset.page, added: [...added], gone: unkept.filter(f => f.value).map(key), fields: Object.fromEntries(fields.map(f => [key(f), picked(f) ? f.checked : f.value])) }));
        } catch (_) { /* as above */ }
      };
      if (kept && kept.fields) {
        const back = fields.filter(f => key(f) in kept.fields && (picked(f) ? f.checked : f.value) !== kept.fields[key(f)]);
        for (const f of back) if (picked(f)) f.checked = kept.fields[key(f)]; else f.value = kept.fields[key(f)];
        // The parts that go with a choice follow it, and then what was typed into them.
        for (const f of back.filter(one => picked(one) && one.checked)) f.dispatchEvent(new Event('change', { bubbles: true }));
        for (const f of back.filter(one => !picked(one))) { f.value = kept.fields[key(f)]; f.dispatchEvent(new Event('input', { bubbles: true })); }
        // The path of a certificate's file, in the place of its box.
        for (const f of back.filter(one => one.matches('.path') && one.value)) f.closest('[data-drop]').querySelector('[data-way]').click();
        for (const page of kept.added || []) added.add(page);
        const steps = route();
        const left = steps.findIndex(p => p.dataset.page === kept.at);
        const gone = unkept.filter(f => (kept.gone || []).includes(key(f))).map(f => f.closest('[data-page]'));
        at = steps.slice(0, left + 1).find(p => gone.includes(p)) || steps[left] || null;
      }
      for (const kind of ['input', 'change', 'odq:step']) sheet.addEventListener(kind, keep);
      document.addEventListener('odq:swapped', keep);
    }
  }

  // The parts of a sheet's steps that go with a choice made in its form (the Sign-in page's: signin_macros.html), and what
  // its last step says of the choices made:
  //   data-show="preset=keycloak,okta", "who=groups", "door=admin&preset!=google": the part shown while that is chosen;
  //     the fields of a set (fieldset) that is not are neither sent nor checked;
  //   data-hints="ad|an example ;; openldap|another": a field's example, the chosen preset's;
  //   data-open="preset=ldap": More open from the start for that preset;
  //   data-port-of: a port that follows its encryption until another is typed;
  //   data-one-of: boxes of which one at least is ticked, with the words for none;
  //   data-service-name, data-preview, data-preview-mark: the name on the sign-in pages, and how it looks there;
  //   data-fill: what was chosen, in the summary.
  function followChoices(sheet) {
    const values = (form, name) => [...form.querySelectorAll(`[name="${name}"]`)]
      .filter(f => !['radio', 'checkbox'].includes(f.type) || f.checked).map(f => f.value);
    const holds = (form, rule) => rule.split('&').every(part => {
      const [, name, not, wanted] = part.match(/^([\w-]+)(!?)=(.*)$/);
      const hit = values(form, name).some(v => wanted.split(',').includes(v));
      return not ? !hit : hit;
    });
    const follow = form => {
      for (const part of form.querySelectorAll('[data-show]')) {
        const shown = holds(form, part.dataset.show);
        part.hidden = !shown;
        if (part.tagName === 'FIELDSET') part.disabled = !shown;
      }
      // A choice made on a card that is not offered now (a group's, then Google): the first of those that are.
      const gone = form.querySelector('[data-show][hidden] .pick-card input[name=who]:checked');
      if (gone) {
        const first = [...form.querySelectorAll('input[name=who]')].find(f => !f.closest('[data-show][hidden]'));
        if (first) { first.checked = true; follow(form); }
      }
      for (const group of form.querySelectorAll('[data-one-of]')) {
        const boxes = [...group.querySelectorAll('input[type=checkbox]')];
        boxes[0].setCustomValidity(boxes.some(b => b.checked) ? '' : group.dataset.oneOf);
        if (boxes[0].validity.valid) unmark(boxes[0]);
      }
    };
    const preview = form => {
      const field = form.querySelector('[data-service-name]');
      if (!field) return;
      for (const el of form.querySelectorAll('[data-preview]')) el.textContent = el.dataset.preview.replace('{name}', field.value.trim());
    };
    // Another preset: its own examples, More as it needs it, its name and mark until the owner types a name.
    const another = radio => {
      const form = radio.form;
      for (const f of form.querySelectorAll('[data-hints]')) {
        const mine = f.dataset.hints.split(' ;; ').find(h => h.startsWith(`${radio.value}|`));
        if (mine) f.placeholder = mine.slice(radio.value.length + 1);
      }
      for (const more of form.querySelectorAll('[data-open]')) more.open = holds(form, more.dataset.open);
      const name = form.querySelector('[data-service-name]');
      if (name && !name.dataset.typed) name.value = radio.dataset.button || '';
      // Who may sign in starts as fits the service, until the owner chooses (a service the whole world has accounts at makes
      // no accounts of its own).
      const who = [...form.querySelectorAll('input[name=who]')];
      if (who.length && !who.some(f => f.dataset.touched)) (who.find(f => f.dataset.start && holds(form, f.dataset.start)) || who[0]).checked = true;
      const mark = form.querySelector('[data-preview-mark]');
      if (mark) {
        mark.textContent = radio.dataset.mark || '';
        mark.className = `way-mark${mark.textContent.length > 1 ? ` n${mark.textContent.length}` : ''}`;
      }
      preview(form);
    };
    // What was chosen, for the summary: a card's name, a step's fields, one field, the people's short line, the boxes.
    const filled = (form, what) => {
      const [kind, name] = what.split(':');
      if (kind === 'card') {
        const f = form.querySelector(`[name="${name}"]:checked`);
        return f ? f.closest('.pick-card').querySelector('b').textContent : '';
      }
      if (kind === 'value') return form.elements[name] ? form.elements[name].value.trim() : '';
      if (kind === 'short') {
        const f = form.querySelector(`[name="${name}"]:checked`);
        if (!f) return '';
        if (f.dataset.short) return f.dataset.short.replace(/\{(\w+)\}/g, (_, n) => (form.elements[n] ? form.elements[n].value.trim() : ''));
        // The card's own words, the part of them that goes with the service chosen.
        const words = f.closest('.pick-card').querySelector('b');
        return ([...words.children].find(part => !part.hidden) || words).textContent;
      }
      if (kind === 'boxes') return [...form.querySelectorAll(`[name="${name}"]:checked`)].map(f => f.closest('label').querySelector('[data-word]').textContent).join(', ');
      const step = form.querySelector(`[data-page="${name}"]`);
      const typed = [...step.querySelectorAll('input.input')].filter(f => !f.closest('[data-show][hidden], details, .seg-field') && f.value.trim());
      // A host and its port are one address.
      return typed.map(f => f.value.trim()).join(typed.some(f => f.closest('.port')) ? ':' : ' · ');
    };
    for (const form of sheet.querySelectorAll('form')) {
      form.addEventListener('change', e => {
        // The question that comes with a choice just made (the admin pages' own group) is brought above the sheet's foot.
        if (e.target.matches('input[type=checkbox]') && e.target.checked && e.isTrusted) {
          for (const part of form.querySelectorAll(`[data-show^="${e.target.name}=${e.target.value}"]`)) {
            requestAnimationFrame(() => { if (!part.hidden) part.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); });
          }
        }
        if (e.target.matches('input[name=preset]')) another(e.target);
        if (e.target.matches('input[name=who]')) e.target.dataset.touched = '1';
        for (const port of form.querySelectorAll(`[data-port-of="${e.target.name}"]`)) {
          const own = [port.dataset.ldaps, port.dataset.starttls];
          if (!port.value || own.includes(port.value)) port.value = port.dataset[e.target.value];
        }
        follow(form);
      });
      form.addEventListener('input', e => {
        // A group's place goes with its name.
        const places = form.querySelector(`[data-places="${CSS.escape(e.target.name || '')}"]`);
        if (places) {
          const names = e.target.value.toLowerCase().split(/[,\n]/).map(n => n.trim());
          for (const part of places.children) {
            part.hidden = !names.includes(part.dataset.group.toLowerCase());
            for (const f of part.querySelectorAll('input')) f.disabled = part.hidden;
          }
        }
        if (!e.target.matches('[data-service-name]')) return;
        // Emptied, the preset's own name comes back with the next preset chosen.
        if (e.target.value) e.target.dataset.typed = '1'; else delete e.target.dataset.typed;
        preview(form);
      });
      // As the page came (a browser may bring a form's choices back by itself).
      follow(form);
      const chosen = form.querySelector('input[type=radio][name=preset]:checked');
      if (chosen) another(chosen);
    }
    sheet.addEventListener('odq:step', e => {
      const form = e.detail.page.closest('form');
      if (!form) return;
      for (const el of e.detail.page.querySelectorAll('[data-fill]')) {
        const text = filled(form, el.dataset.fill);
        // In words of its own, with others for a field left empty (the group that gets admin rights).
        el.textContent = !el.dataset.words ? text : text ? el.dataset.words.replace('{group}', text) : el.dataset.none;
        // Nothing to say of it (Google's address is always the same): no row.
        const row = el.closest('div');
        if (!el.textContent) row.hidden = true;
        else if (!row.dataset.show) row.hidden = false;
      }
    });
  }
})();

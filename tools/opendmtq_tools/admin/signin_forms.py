"""The forms of the Sign-in page: what its steps and its tiles' buttons send, read into the owner's names (signin/owner.py) and
done by signin_work.py; and a kept service's settings as the steps show them again.

The steps send their form without the page moving (admin.js). What is not right comes back beside its field, in the step it is
asked in; what is done loads the page anew, as a tile comes, goes or moves. The check of the steps that add a service keeps it
as soon as it passes, not finished and off: a trial sign-in can then be made before anyone else sees it, and steps that are
closed before their end go on from there."""

import re
import ssl
import urllib.parse

from flask import flash, redirect, request, session, url_for
from markupsafe import Markup, escape

from ..signin import certs, mapping, owner, presets, providers
from ..signin.errors import BadFields
from . import signin_work
from .core import Refused, t

# A directory's two ways to encrypt, as the steps have them: how an address of theirs begins, and its usual port.
DIRECTORY_TLS = {"ldaps": ("ldaps", 636), "starttls": ("ldap", 389)}

# The settings the steps ask by their own name; the rest are asked another way (given_of).
PLAIN = {"oidc": ("client_id", "scopes", "claim_login", "claim_groups"),
         "ldap": ("bind_dn", "base", "filter", "groups_base", "attr_login", "attr_id", "tries")}

# What a certificate's or a key's field holds while it stands for the one kept in the server itself, whose text no field can
# show: sent back as it is, it is left as it is.
KEPT = "#kept"


# ------------------------------------------------------------------------------------------------ a directory's addresses

def addresses(text, port, tls):
    """A directory's addresses of the steps' fields: the host or hosts (spaces or commas between them, one with a port of its
    own or a whole address taken as it is), their port and their encryption."""
    scheme, usual = DIRECTORY_TLS.get(tls, DIRECTORY_TLS["ldaps"])
    out = []
    for host in text.replace(",", " ").split():
        if "://" in host:
            out.append(host)
            continue
        # An IPv6 address without its brackets has colons of its own, and no port.
        host = f"[{host}]" if host.count(":") > 1 and not host.startswith("[") else host
        alone = host.endswith("]") or ":" not in host
        out.append(f"{scheme}://{host}:{port or usual}" if alone else f"{scheme}://{host}")
    return out


def hosts(urls):
    """The same back: {"host", "port", "tls"} of a directory's addresses. One that is reached otherwise than the first is named
    with what differs."""
    first = urllib.parse.urlsplit((urls or ["ldaps://"])[0])
    tls = "starttls" if first.scheme == "ldap" else "ldaps"
    port = first.port or DIRECTORY_TLS[tls][1]
    names = []
    for url in urls or []:
        at = urllib.parse.urlsplit(url)
        host = f"[{at.hostname}]" if ":" in (at.hostname or "") else at.hostname or ""
        own = at.port or (389 if at.scheme == "ldap" else 636)
        names.append(url if at.scheme != first.scheme else host if own == port else f"{host}:{own}")
    return {"host": ", ".join(names), "port": port, "tls": tls}


# ------------------------------------------------------------------------------------------------ what a form says

def pem(name):
    """A certificate's or a key's field: the text of the file that was chosen, the path that was typed, "" where it was emptied,
    None where it is to stay as it is. A certificate in the binary form Windows writes by itself is read as well."""
    sent = request.files.get(name + "_file")
    if sent is not None and sent.filename:
        data = sent.read(certs.MAX + 1)
        if len(data) > certs.MAX:
            raise BadFields({name: "too_long"})
        if name != "client_key" and data[:1] == b"\x30":
            try:
                return ssl.DER_cert_to_PEM_cert(data)
            except ValueError:
                pass
        return data.decode("ascii", "replace")
    typed = request.form.get(name + "_path")
    return None if typed in (None, KEPT) else typed.strip()


def groups_of(form, name):
    """The groups of a field, a directory's by the place that was shown or chosen under it (<name>_place and what comes after it)."""
    at = {mapping.own_name(place).casefold(): place for key, sent in form.lists() if key.startswith(f"{name}_place") for place in sent}
    return [at.get(group.casefold(), group) for group in owner.names_of(form.get(name, ""))]


def groups_shown(groups):
    """The same back: {"text", "places"} of a field's groups. One whose name would not say which it is (two of one name, a comma in
    it) stands there with its whole place."""
    names = [owner.called(group) for group in groups]
    alone = [names.count(name) == 1 and "," not in name for name in names]
    return {"text": ", ".join(name if ok else group for name, group, ok in zip(names, groups, alone)),
            "places": [{"name": name, "place": group} for name, group, ok in zip(names, groups, alone) if ok and mapping.is_place(group)]}


def given_of(form, preset_id, kept=True):
    """What a form of the steps says, in the owner's names; a step that was not on its way sends nothing, and leaves its part
    as it is. preset_id: the service it is about; the form names the one its first answers are asked as (the issuer whole, for
    one that was set so). kept: there is a service with a secret of its own, which an empty field leaves as it is."""
    chosen, asks = presets.preset(preset_id), form.get("preset", "")
    if chosen is None:
        raise BadFields({"preset": "missing" if not preset_id else "unknown"})
    out = {"preset": preset_id}
    out.update({name: form[f"{asks}_{name}"].strip() for name in owner.ANSWERS if f"{asks}_{name}" in form})
    if "host" in form and chosen["kind"] == "ldap":
        out["address"] = " ".join(addresses(form["host"], form.get("port", "").strip(), form.get("directory_tls", "")))
    out.update({name: form[name].strip() for name in PLAIN[chosen["kind"]] if name in form})
    if re.fullmatch("[0-9]{1,9}", out.get("tries", "")):
        # The one that is a number; another text stays, to be said beside its field.
        out["tries"] = int(out["tries"])
    for name in providers.SECRETS[chosen["kind"]]:
        if name != "client_key" and name in form and (form[name] or not kept):
            # A password as it was typed, its spaces with it.
            out[name] = form[name]
    if chosen["kind"] == "oidc" and "client_id" in form:
        out["sign_out_there"] = form.get("sign_out_there") == "1"
    for name in ("ca", "client_cert", "client_key"):
        text = pem(name)
        if text is not None:
            out[name] = text
    if "who" in form:
        out.update(who=form["who"], groups=groups_of(form, "groups"), domain=form.get("domain", "").strip(),
                   doors=form.getlist("door"), admin_groups=groups_of(form, "admins"))
    if form.get("links"):
        out["links"] = form["links"]
    if not kept and form.get(f"{asks}_key"):
        # The end of the return address the steps showed, so that it is the one registered there.
        out["key"] = form[f"{asks}_key"]
    if form.get("name", "").strip():
        out["name"] = form["name"].strip()
    return out


def values(row):
    """A service's settings as the steps that change it start with: the first answers, and the rest as it is kept, empty where
    it is the preset's own (its field then says what that is). A certificate kept as its own text is KEPT."""
    # settings.py is imported once the API's table is there, as lifecycle.py does it.
    from . import settings
    s = row["settings"]
    own = owner.of_preset(row["preset"]) if presets.preset(row["preset"]) else {}
    plain = {k: "" if s.get(k) == own.get(k) else s.get(k) or "" for k in PLAIN[row["kind"]]}
    people = owner.rules_of(row.get("rules"), row.get("make_accounts", True))
    kept = {name: KEPT if certs.is_text(s.get(name)) else s.get(name) or "" for name in ("ca", "client_cert")}
    key = KEPT if (row.get("secrets") or {}).get("client_key") == "set" else ""
    # A kept certificate by its subject, as no file names it.
    subject = {name: (settings.describe_cert(s[name]) or {}).get("subject") or name for name in kept if kept[name] == KEPT}
    return {**(row.get("answers") or {}), "issuer": s.get("issuer", ""), **plain, "sign_out_there": bool(s.get("sign_out_there")), **hosts(s.get("urls")),
            "ca": kept["ca"], "ca_kept": subject.get("ca", ""), "cert": kept["client_cert"], "cert_kept": subject.get("client_cert", ""), "key": key, "who": people["who"], "groups": groups_shown(people["groups"]),
            "domain": people["domain"], "admins": groups_shown(people["admin_groups"]), "doors": list(row.get("doors") or []), "name": row["name"]}


# ------------------------------------------------------------------------------------------------ what came of it

def field_of(name, form):
    """The form's field for one of the owner's names."""
    if name in owner.ANSWERS:
        asks = form.get("preset", "")
        mine = [f"{asks}_{n}" for n in (name, "issuer", "address", "tenant") if f"{asks}_{n}" in form]
        return mine[0] if mine else "host"
    if name == "key":
        return f"{form.get('preset', '')}_key"
    return {"doors": "door", "admin_groups": "admins", "ca": "ca_path", "client_cert": "client_cert_path", "client_key": "client_key_path"}.get(name, name)


def in_place():
    """Whether the page's script sent the form, and waits for the answer with the page as it is."""
    return request.headers.get("X-Requested-With") == "fetch"


def whole(anchor=""):
    """Back to the page after a change that its parts cannot show in place: the script is told to load it anew, so that what was
    done is said on the page that shows it."""
    to = url_for("signin_page") + anchor
    return Markup('<p data-load="{}"></p>').format(to) if in_place() else redirect(to)


def keep(name, kept):
    """What the steps' next look at their page shows, once: on this server (accounts.py's way for a new password), as the list of
    a check or of the groups of one name can be longer than a browser keeps in a cookie. kept: plain values, its words escaped."""
    from . import accounts
    accounts._keep(name, kept)


def taken(name):
    """What keep() kept under name, gone with this look; None for nothing."""
    from . import accounts
    return accounts.take_once(name)


def keep_check(region, ok, lines, has_data=False, person=()):
    """A check of the steps, for their list (region): its lines as signin_page.check_lines() makes them, and what was found of
    the person who was looked up (person), lines as well. put: the step that puts right what it stopped at."""
    shown = lambda lines: [{**one, "label": str(escape(one["label"])), "note": str(escape(one["note"]))} for one in lines]
    keep("signin_check", {"region": region, "ok": bool(ok), "has_data": bool(has_data), "items": shown(lines), "person": shown(person),
                          "put": next((one["put"] for one in lines if one.get("put")), "")})


def taken_check():
    """The check that was kept, as the steps' list reads it (settings_macros.html checklist()); None for none."""
    kept = taken("signin_check")
    return kept and {**kept, **{part: [{**one, "label": Markup(one["label"]), "note": Markup(one["note"])} for one in kept[part]]
                                for part in ("items", "person")}}


def taken_wrong():
    """What was not right in a form of the steps, for its field; None for nothing."""
    kept = taken("signin_wrong")
    return kept and {**kept, "words": Markup(kept["words"])}


def say_wrong(error, form_id, form):
    """A refusal of a form of the steps: beside the field it is about, else as the page's own words."""
    name = next(iter(error.extra.get("fields") or {}), "")
    # (The groups are asked in a step of their own: another change finds one gone, or twice, as well.)
    if name and in_place() and (name not in ("groups", "admin_groups") or "who" in form):
        # With the places to choose from, where several groups have one name.
        keep("signin_wrong", {"form": form_id, "field": field_of(name, form), "words": str(escape(error.extra["says"])),
                              "places": [[field_of(c["field"], form), c["group"], c["places"]] for c in error.extra.get("choices", ())]})
    elif error.words is not None:
        flash(error.words, error.tone)


def check(form, service, preset_id, form_id, region):
    """A step's check: what was typed tried at the service, said in the step's list (keep_check). The steps that add
    one keep it once it passes: its id is then in their form (the page's draft)."""
    from . import signin_page
    kind = (presets.preset(preset_id) or {"kind": "oidc"})["kind"]
    region += "-ldap" if kind == "ldap" else ""
    try:
        given = given_of(form, preset_id, bool(service))
        answer = signin_work.test(given, service, form.get("try_login", "").strip()[:200])
        lines = signin_page.check_lines(kind, answer)
        # What comes of one person is an answer about them, under the field that asks for them: the connection is as good as
        # without them. (What the rules make of them is said where there are rules: who may sign in is asked after this step.)
        person = [line for line in lines if line["key"] == "person" or line["key"] == "rights" and form.get("action") != "add"]
        lines = [line for line in lines if line["key"] not in signin_page.ASKED_FOR]
        ok = not any(line["state"] == "bad" for line in lines)
        if ok and form.get("action") == "add":
            # (Who may sign in is asked after it, and looked at when they are kept.)
            service = keep_draft({k: v for k, v in given.items() if k not in owner.PEOPLE}, service).id
    except (BadFields, Refused) as e:
        refused = signin_work.refusal(e, preset_id) if isinstance(e, BadFields) else e
        say_wrong(refused, form_id, form)
        ok, lines, person = False, [{"state": "bad", "label": t("sso.step_reach"), "note": refused.words}], []
    # Another service's people may only look like the ones of this one: asked about on a step of its own.
    keep_check(region, ok, lines, has_data=ok and bool(answer["linked"]), person=person)
    if form.get("action") == "add":
        session["signin_draft"] = service


def draft_of(service, preset_id):
    """The service that the steps that add one kept before, where it is still the one they are about: its id, else "". Another
    card chosen since makes it another service, and the one kept goes."""
    try:
        old = signin_work.found(service) if service else None
    except Refused as e:
        if e.code != "provider_not_found":
            raise
        old = None
    if old is None or not old.never_on:
        return ""
    if old.preset == preset_id:
        return old.id
    signin_work.remove(old.id)
    return ""


def keep_draft(given, service):
    """The service of the steps that add one kept as they have it, in the place of the one kept before (service): the
    Provider."""
    return signin_work.change(service, given) if service else signin_work.add({**given, "draft": True})


def act(form):
    """What a form of the Sign-in page asks for, done: the answer to it."""
    action, service = form.get("action", ""), form.get("service", "")
    if action in ("add", "connect", "who"):
        return step_form(form, action, service)
    try:
        if action == "try":
            # In a window of its own, which goes on to the service.
            return redirect(signin_work.trial(service)["url"], 303)
        if action == "test":
            say_test(service)
        elif action in ("on", "off"):
            turned = signin_work.turn(service, action == "on")
            flash(t("sso.done_on" if turned.on else "sso.done_off", name=turned.name), "ok")
        elif action in ("up", "down"):
            signin_work.move(service, -1 if action == "up" else 1)
            # Its details stay open, the keyboard on the same button, and the eye is taken to its new place.
            session["signin_open"] = [service, action]
            return whole()
        elif action == "remove":
            flash(t("sso.done_remove", name=signin_work.remove(service)[0]), "ok")
            return whole()
    except Refused as e:
        if e.words is not None:
            flash(e.words, e.tone)
        if action == "try":
            # That window is the one that shows it.
            return redirect(url_for("signin_page"), 303)
    return redirect(url_for("signin_page"))


def step_form(form, action, service):
    """A form of the steps: its check, its people's groups looked for, a trial sign-in with what it holds, or its last step."""
    prefix = f"w-{service}" if form.get("of") == "service" else "add"
    form_id = {"add": f"{prefix}-form", "connect": f"{prefix}-connect", "who": f"{prefix}-who"}[action]
    preset_id = form.get("preset", "")
    try:
        # Which service it is: the form's card where one is added, else the kept one's own.
        preset_id = preset_id if prefix == "add" else signin_work.found(service).preset
        service = draft_of(service, preset_id) if action == "add" else service
        if form.get("step") == "check":
            check(form, service, preset_id, form_id, f"{prefix}-check")
            return redirect(url_for("signin_page"))
        given = given_of(form, preset_id, bool(service))
        if form.get("step") == "people":
            # Between the step of who may sign in and the next: a group the directory has none of is said where it was typed.
            signin_work.look(given, service)
            if action == "add":
                session["signin_draft"] = service
            return redirect(url_for("signin_page"), 303)
        if action == "add":
            if form.get("step") == "try":
                return redirect(signin_work.trial(keep_draft(given, service).id)["url"], 303)
            done = keep_draft({**given, "on": True}, service)
            flash(t("sso.done_on", name=done.name), "ok")
        else:
            done = signin_work.change(service, given, action)
            flash(t("sso.done_change_unlinked" if done.unlinked else "sso.done_change", name=done.name, n=done.unlinked), "ok")
        return whole()
    except (BadFields, Refused) as e:
        refused = signin_work.refusal(e, preset_id) if isinstance(e, BadFields) else e
        say_wrong(refused, form_id, form)
        if action == "add" and service:
            # What was kept is still what the form is about.
            session["signin_draft"] = service
        return redirect(url_for("signin_page"), 303)


def say_test(service):
    """A tile's Test: the service as it is kept, tried, and what came of it said on the page."""
    from . import signin_page
    row = signin_work.found(service)
    answer = signin_work.test({}, service)
    stopped = next((s for s in answer["steps"] if s["state"] == "bad"), None)
    if stopped is None:
        flash(t("sso.test_ok", name=row.name), "ok")
        return
    values_ = {"name": row.name, **stopped["values"]}
    fix = f"sso.fix_{stopped['why']}"
    said = signin_page.stop_words(stopped["why"], values_)
    # (On a line of its own, as in the steps' check: the first may end in an address, which has no full stop.)
    flash(Markup("{}: {}").format(row.name, said) + (Markup("<br>") + signin_page.filled(fix, values_) if signin_page.has_line(fix) else Markup("")), "bad")


def kept_rows():
    """Every service as the Sign-in page reads it. [] while the database is away (its own tile's numbers say nothing then
    either)."""
    from . import signin_page
    try:
        return signin_work.rows(signin_page.AMONG)
    except Refused:
        return []

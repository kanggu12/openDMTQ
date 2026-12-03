"""The Accounts page: the sign-ins of the site and of these pages, and each new password shown once; the API's tokens too.
Each form's work is a function of its own (create, change, link, and tokens.make and tokens.revoke), which the API calls
as well (api.py): the page and the API cannot differ."""

import secrets
import threading
import time

from flask import flash, redirect, render_template, request, session, url_for

from .. import shared, strings
from . import apps, auth, core, signin_forms, signin_page, signin_work, tokens
from .core import DB_ERRORS, Refused, ago, app, BASE, changed, db, t, tp, why

# A new account's password, or a new password, shown on the next page only: never in the session's cookie (the browser
# keeps that, and only the way to it) and never twice. Waits ten minutes at most. In the server's database (ShownOnce), so
# that the next page shows it whichever replica answers it; in this process's memory only while the database cannot keep
# it. A new API token waits here the same way.
_shown = {}
_shown_lock = threading.Lock()

# The buttons of an account's row, by the form's action.
ACTIONS = ("password", "off", "on", "delete", "admin", "player")

# The note the setup's Players step gives the accounts it makes, kept in English whatever the page's language was: the
# pages show it in their reader's (note_words). Earlier versions kept it in the page's language: those count too.
SETUP_NOTE = strings.STRINGS["en"]["setup.made_note"]
SETUP_NOTES = {table["setup.made_note"] for table in strings.STRINGS.values()}


def note_words(note):
    """An account's note as its reader reads it: the setup's own in the page's language (the API's, English), any other as
    it was typed."""
    return tp("setup.made_note") if note in SETUP_NOTES else note


# The shortest password typed for an account with admin rights. It opens these pages too, and the site's sign-in, which
# takes the same password, lets more guesses through than theirs. The passwords made here are as long
# (auth.account_password), so only a typed one can be shorter.
ADMIN_PASSWORD_MIN = 10


def keep_once(name, password, note, word):
    """Keeps an account's password for the next page to show, once: the session holds only the way to it."""
    _keep("shown", {"name": name, "password": password, "note": note, "word": word})


def _keep(key, shown):
    """Keeps what one page is to show once, under key in the session: ten minutes at most (ShownOnce, kind key)."""
    now = time.time()
    try:
        with db() as con:
            session[key] = shared.keep_once(con, key, dict(shown, at=int(now)))
        return
    except DB_ERRORS:
        pass
    # The database cannot keep it: this process does, as it did before 0.12.0.
    token = "here:" + secrets.token_urlsafe(16)
    with _shown_lock:
        for old in [k for k, v in _shown.items() if now - v["at"] > 600]:
            del _shown[old]
        _shown[token] = dict(shown, at=now)
    session[key] = token


def take_once(key="shown"):
    """The account keep_once kept for this page (or the token kept under key), once and for ten minutes at most, or None."""
    token = session.pop(key, "")
    if not token:
        return None
    if token.startswith("here:"):
        with _shown_lock:
            shown = _shown.pop(token, None)
        return shown if shown and time.time() - shown["at"] <= 600 else None
    try:
        with db() as con:
            return shared.take_once(con, key, token)
    except DB_ERRORS:
        return None


def show_once(name, password, note, word):
    """Has the Accounts page show this account's password and the message for its owner, once."""
    keep_once(name, password, note, word)
    return redirect(url_for("accounts_page"))


def player_details(con):
    """Each game player's kind of device and last play, for the lists an account is linked from (the page's and the API's):
    {guid: (kind or None, last play or None)}. Every new player is NewUser: these tell them apart. The kind is the one
    the platform's login noted last for any of the player's devices (PlayerDevice, server/game/src/device.php), "pc" or
    "android"; nothing of a table the database does not have yet (no login since it came, no plays)."""
    last, kinds = {}, {}
    try:
        last = {guid: at for guid, at in con.execute("SELECT user_id, MAX(played_at) FROM PlayLog GROUP BY user_id")}
    except DB_ERRORS:
        pass
    try:
        # The oldest first: the newest login's kind is the one kept for a player of several devices.
        for guid, kind in con.execute("SELECT CAST(m.guid AS INTEGER), d.kind FROM PlayerDevice d JOIN Member m ON m.puid = d.puid "
                                      "WHERE m.guid IS NOT NULL ORDER BY d.at"):
            kinds[guid] = kind
    except DB_ERRORS:
        pass
    return {guid: (kinds.get(guid), last.get(guid)) for guid in set(kinds) | set(last)}


# The words for each kind of device a player's line names.
DEVICE_WORDS = {"pc": "acc.device_pc", "android": "acc.device_android"}


def player_lines(players, details):
    """The Accounts page's players to link an account to: their number, their name, and the line their list shows while it
    is chosen from, the name with the kind of device and the last play beside it (Sena · Android · last played 3 h ago)."""
    out = []
    for guid, name in players:
        kind, last = details.get(guid, (None, None))
        parts = [name] + ([t(DEVICE_WORDS[kind])] if kind in DEVICE_WORDS else [])
        parts.append(t("acc.played", ago=ago(last)) if last else t("acc.not_played"))
        out.append({"id": guid, "name": name, "line": " · ".join(parts)})
    return out


@app.route(BASE + "/accounts", methods=["GET", "POST"])
def accounts_page():
    """The site's accounts: made here and nowhere else, each with its ID and password, some with admin rights."""
    if request.method == "POST":
        return accounts_action()
    shown = take_once()
    # A token just made: shown here once, as a new password is. So is the link that connects an account to a service.
    shown_token = take_once("shown_token")
    shown_link = take_once("shown_link")
    rows, broken, players, listed_tokens = [], False, [], []
    try:
        with db() as con:
            # The game's players, to link an account to the one it is, each with their device and their last play.
            players = player_lines(auth.game_players(con), player_details(con))
            # When each last signed in, as long ago as that was; the moment itself under the pointer.
            # The setup's note in the reader's language.
            # own: whether it has a password of its own (one made at a sign-in service's first sign-in has none); the
            # password's hash itself is no page's.
            rows = [dict({k: r[k] for k in r.keys() if k != "pass"}, last=ago(r["signed_in_at"]) if r["signed_in_at"] else "",
                         note=note_words(r["note"]), own=not signin_work.no_password(r)) for r in listing(con)]
        # The API's tokens, with when each was last used, as long ago as that was.
        listed_tokens = [dict(r, last=ago(r["used_at"]) if r["used_at"] else "") for r in tokens.listing()]
    except DB_ERRORS:
        broken = True
    message = apps.invite_text(apps.friends_address(core.server_health()), shown["name"], shown["password"]) if shown else ""
    # Each player's name by their number, for the player a row is linked to now.
    return render_template("accounts.html", accounts=rows, broken=broken, shown=shown, message=message, owner=core.ADMIN_USER, players=players,
                           names={p["id"]: p["name"] for p in players}, tokens=listed_tokens, shown_token=shown_token, scopes=tokens.SCOPES,
                           scope_words=tokens.SCOPE_WORDS, shown_link=shown_link, app_name=core.app_name(),
                           # The sign-in services an account can be linked to, and whom each account is at them; the check
                           # of a person looked up in a directory, in the sheet that asked for it.
                           services=signin_page.linkable(), links=signin_page.account_links(), check=signin_forms.taken_check(),
                           link_to=request.args.get("link", "")[:40])


def listing(con):
    """Every account, by ID, for the page and the API. admin: whether it has the rights now; admin_service and admin_until: the
    sign-in service that gave them ("" for one that was removed) and when they end, or ended, unless the person signs in through
    it again; admin_until is None for rights given here and for an account without any. (pass, the password's hash, is for
    whoever asks whether there is one: never for a page or an answer.)"""
    return con.execute("SELECT u.name, u.pass, u.note, " + auth.ADMIN_NOW + ", u.created_at, u.signed_in_at, u.off, u.guid, u.admin_until, "
                       "COALESCE((SELECT p.name FROM IdentityProvider p WHERE p.id = u.admin_by), '') AS admin_service "
                       "FROM SiteUser u ORDER BY u.name COLLATE NOCASE", (int(time.time()),)).fetchall()


def accounts_action():
    """The forms of the Accounts page. An ID that is not there, or a form left open while someone else changed it, is
    said so; nothing that changes nothing goes into the log of changes."""
    action = request.form.get("action", "")
    name = request.form.get("name", "").strip()
    # The API's tokens: made for the admin signed in, shown once; revoked by their id.
    if action == "token":
        try:
            row, token = tokens.make(request.form.get("token_name", ""), request.form.get("scope", ""), tokens.acting_admin())
        except Refused as e:
            flash(e.words, e.tone)
            return redirect(url_for("accounts_page"))
        _keep("shown_token", {"name": row["name"], "scope": row["scope"], "token": token})
        return redirect(url_for("accounts_page"))
    if action == "revoke":
        try:
            flash(t("tok.revoked", name=tokens.revoke(request.form.get("token", ""))), "ok")
        except Refused as e:
            flash(e.words, e.tone)
        return redirect(url_for("accounts_page"))
    if action == "create":
        note = request.form.get("note", "").strip()[:40]
        try:
            password = create(name, request.form.get("password", ""), request.form.get("password2", ""), note,
                              request.form.get("admin") == "1", request.form.get("player", ""))
        except Refused as e:
            flash(e.words, e.tone)
            return redirect(url_for("accounts_page"))
        return show_once(name, password, note, "acc.made")
    # The game player the account is: any account, the one these pages are open with too.
    if action == "link":
        try:
            name, guid, player = link(name, request.form.get("player", ""))
        except Refused as e:
            # Linked to that player already: nothing to say.
            if e.words is not None:
                flash(e.words, e.tone)
            return redirect(url_for("accounts_page"))
        flash(t("acc.done_link", name=name, player=player) if guid is not None else t("acc.done_unlink", name=name), "ok")
        return redirect(url_for("accounts_page"))
    # Who it is at a sign-in service.
    if action in ("sso_link", "sso_unlink"):
        return service_action(action, name, request.form.get("service", ""))
    try:
        done = change(name, action if action in ACTIONS else "", page_acting())
    except Refused as e:
        # Enabling what is enabled, giving rights it has: nothing happens, and nothing is said.
        if e.words is not None:
            flash(e.words, e.tone)
        return redirect(url_for("accounts_page"))
    # The account these pages are open with: a new password for it keeps this sign-in (the session takes the new one).
    if done["own"]:
        session["stamp"] = auth.account_stamp(done["stored"])
    if action == "password":
        return show_once(done["name"], done["password"], done["note"], "acc.new_done")
    # Admin rights that had an end have none now; anyone else's are new.
    flash(t("sso.done_rights_keep", name=done["name"]) if action == "admin" and done["kept"] else
          t({"off": "acc.done_off", "on": "acc.done_on", "delete": "acc.done_delete", "admin": "acc.done_admin", "player": "acc.done_player"}[action],
            name=done["name"]), "ok")
    return redirect(url_for("accounts_page"))


def service_action(action, name, service):
    """The Accounts page's link of an account to a sign-in service: a directory's person looked up first (step=check), then
    linked; for a service with a page of its own the one-time link, shown once as a new password is; or the link taken off."""
    login = request.form.get("login", "").strip()[:200]
    try:
        if action == "sso_unlink":
            flash(t("sso.done_unlink", account=name, name=signin_work.unlink(name, service)), "ok")
        elif request.form.get("step") == "check":
            look_up(name, service, login)
        else:
            made = signin_work.link(name, service, login)
            if "url" in made:
                _keep("shown_link", {"account": name, "service": signin_work.found(service).name, "until": made["expires"], "url": made["url"]})
            else:
                flash(t("sso.done_link", account=name, person=made["person"], name=signin_work.found(service).name), "ok")
    except Refused as e:
        # Not linked to it any more: nothing to say.
        if e.words is not None:
            flash(e.words, e.tone)
    return redirect(url_for("accounts_page"))


def look_up(account, service, login):
    """A directory's person by their ID there, said in the sheet's list before they are linked; why not, for one who signs in to
    another account, and for an account that has its person there. The ID typed is what is looked at, and changed where it is
    nobody's, or somebody's who has an account."""
    try:
        person, _ = signin_work.person(service, login, account)
        lines = [{"state": "ok", "label": person.who, "note": person.name if person.name != person.who else "", "certs": False}]
    except Refused as e:
        lines = [{"state": "bad", "label": login, "note": e.words, "certs": False, "put": "login" if e.code in ("nobody", "several", "person_linked") else ""}]
    signin_forms.keep_check("link-check", lines[0]["state"] != "bad", lines)


def page_acting():
    """Who acts on the Accounts page: (ID, owner) of the admin signed in."""
    return str(session.get("who", "")), session.get("stamp") == "owner"


def create(name, password, password2, note, admin_rights, player):
    """Makes an account, as the Accounts page's form does: an ID, a password typed (twice) or, empty, made here, a note,
    admin rights or not, and the game player it is (a guid, or empty for none). Returns the password."""
    if not auth.ACCOUNT_NAME.fullmatch(name):
        raise Refused(400, "bad_id", t("acc.bad_id"))
    if password and not 6 <= len(password) <= 64:
        raise Refused(400, "bad_password", t("acc.bad_password"))
    # With admin rights, longer: what one guess on the site's sign-in may open is these pages.
    if password and admin_rights and len(password) < ADMIN_PASSWORD_MIN:
        raise Refused(400, "bad_password", t("acc.bad_admin_password", n=ADMIN_PASSWORD_MIN))
    if password and password2 != password:
        raise Refused(400, "password_mismatch", t("acc.mismatch"))
    guid = account_player(player)
    if guid is False:
        raise Refused(400, "bad_player", t("acc.bad_player"))
    # An empty password field: one is made, easy to read off a phone.
    password = password or auth.account_password()
    auth.new_account(name, password, note, admin_rights, guid)
    changed("accounts_page:create", name)
    return password


def change(name, action, acting):
    """One of an account's buttons: a new password (password), off, on, delete, admin (give admin rights) or player (take
    them away). acting: (ID, owner) of who does it: an admin cannot disable, delete or demote their own account, which is
    for another admin or the owner. Returns {name, password (new, or empty), note, stored (its hash), own, kept (it had the
    admin rights it is given now)}."""
    row = auth.account_find(name)
    if not row or action not in ACTIONS:
        raise Refused(404, "account_not_found", t("acc.gone", name=name))
    name = row["name"]
    who, owner = acting
    own = not owner and name.lower() == who.lower()
    if own and action != "password":
        raise Refused(409, "own_account", t("acc.self", name=name))
    # Enabling what is enabled, giving rights it has: nothing happens, and nothing goes into the log of changes.
    already = {"off": (row["off"], f"The account “{name}” is disabled already."),
               "on": (not row["off"], f"The account “{name}” is enabled already."),
               # (Rights that a sign-in service gave have an end: given here they have none.)
               "admin": (row["admin"] and row["admin_until"] is None, f"The account “{name}” has admin rights already."),
               "player": (not row["admin"], f"The account “{name}” has no admin rights.")}
    if action in already and already[action][0]:
        raise Refused(409, "already_so", message=already[action][1])
    password = auth.account_password() if action == "password" else ""
    stored = auth.account_hash(password) if password else ""
    def work(tx):
        """The change, in one transaction under the account's guard (MY PAGE's rename or new password waits for it)."""
        if action == "password":
            tx.execute("UPDATE SiteUser SET pass = ? WHERE name = ?", (stored, name))
        elif action == "delete":
            tx.execute("DELETE FROM SiteUser WHERE name = ?", (name,))
            # Its API tokens with it: the ID may go to someone else later.
            tokens.drop_for(tx, name)
            # And who it was at the sign-in providers, for the same reason.
            tx.execute("DELETE FROM IdentityLink WHERE account = ?", (name,))
        elif action in ("admin", "player"):
            tx.execute("UPDATE SiteUser SET admin = ?, admin_by = '', admin_until = NULL WHERE name = ?", (1 if action == "admin" else 0, name))
        else:
            tx.execute("UPDATE SiteUser SET off = ? WHERE name = ?", (1 if action == "off" else 0, name))

    try:
        with db() as con:
            con.write("site-user:" + name, work)
    except DB_ERRORS as e:
        raise Refused(503, "database_unavailable", t("err.db_title") + f": {why(e)}")
    changed(f"accounts_page:{action}", name)
    return {"name": name, "password": password, "note": row["note"], "stored": stored, "own": own, "kept": bool(row["admin"])}


def account_player(value):
    """The player a form picked: None for none, a player's guid, or False when it names no player there is."""
    try:
        with db() as con:
            return auth.player_choice(value, auth.game_players(con))
    except DB_ERRORS:
        return False if value else None


def link(name, value):
    """Links an account to the game player it is (value: a guid), or unlinks it (empty). Returns (the account's ID as
    kept, guid or None, the player's name). Refused: no such account, no such player, or linked so already (nothing to say
    then)."""
    row = auth.account_find(name)
    if not row:
        raise Refused(404, "account_not_found", t("acc.gone", name=name))
    name = row["name"]
    guid = account_player(value)
    if guid is False:
        raise Refused(400, "bad_player", t("acc.bad_player"))
    if guid == (row["guid"] if "guid" in row.keys() else None):
        raise Refused(409, "already_so", message=f"The account “{name}” is linked so already.")
    # The players it was linked to and is linked to now, each under its own guard (player:<guid>), as the site's claim of
    # a player takes it (portal/client_lib.php): a claim and a link of the same player wait for each other. Taken in one
    # order (sorted), so that two links that swap two players wait rather than lock each other out.
    was = row["guid"] if "guid" in row.keys() else None
    guards = sorted({f"player:{g}" for g in (was, guid) if g is not None}) or ["site-user:" + name]

    def work(tx):
        """The link, with every guard taken: each guard after the first joins the transaction the first opened."""
        for more in guards[1:]:
            tx.write(more, lambda inner: None)
        tx.execute("UPDATE SiteUser SET guid = ? WHERE name = ?", (guid, name))

    try:
        with db() as con:
            con.write(guards[0], work)
            player = dict(auth.game_players(con)).get(guid, "")
    except DB_ERRORS as e:
        raise Refused(503, "database_unavailable", t("err.db_title") + f": {why(e)}")
    changed("accounts_page:link", name)
    return name, guid, player

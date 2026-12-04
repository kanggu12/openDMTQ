"""OpenDMTQ's HTTP API, at /opendmtq/api/v1 beside the admin pages: everything the admin pages show and do, and what the
players' site shows, as JSON (docs/api.md).

The routes come from the route table (api_routes.py), which also makes the OpenAPI document and the reference in the docs.
Each route here calls the same function as the page with that action (accounts.create, players.act, backups.create...):
a page and the API cannot differ. A token on every request (Authorization: Bearer odq_...), made on the Accounts page or
through the API: read tokens answer GET only, write tokens everything. No session, no cookie, no form token. Refusals
answer {"error": {"code", "message"}}."""

import datetime
import importlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import threading
import time

from flask import g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from .. import conditions, metrics, server_data, songs
from . import accounts, api_routes, apps, auth, backups, core, game, goals, insights, jobs, lifecycle, locks, logs, mails, players, quests, recordings, setup, signin_page, signin_work, site, site_links, song_pages, this_pc, tokens
# The site's notice by another name: notice() here is the maintenance notice's answer.
from . import notice as site_notice
from . import webhooks
# The status page's module by another name: the route's handler is called status.
from . import status as status_page
from .core import Refused, app, changed, db, json_error, plain, tp

# The handlers by their name in the route table.
HANDLERS = {}

# The methods a read token may use: those that change nothing.
READS = ("GET", "HEAD", "OPTIONS")

# The OpenAPI document's address: the one route that answers without a token, as it holds no data.
OPENAPI = core.API_V1 + "/openapi.json"

# How long a throttled caller is told to wait (Retry-After): the sign-in throttle's window.
RETRY_AFTER = str(auth.WINDOW)

# Refused tokens noted in the log of changes, by address: when each address's last line was written (note_refused).
_refused_noted = {}
_refused_lock = threading.Lock()

# The largest whole number the database keeps (SQLite's 64-bit integers). A number past it in a path is no player,
# song or recording (404), and in a body it is refused (400): handed to the database it would only fail.
INT_MAX = api_routes.INT_MAX

# The scope each route takes, by its endpoint: a read token is refused on a write route, whatever its method (a
# backup's download, and the setup's looks at the server PC's folders, are GETs that take a write token).
SCOPES = {"api_" + route.name: route.scope for route in api_routes.ROUTES}

# The routes that take a file, with the page's limit for the same file (core.AdminRequest reads these); a backup waits on
# the backups disk while it comes, as on the Backups page.
core.API_LIMITS.update({"api_songs_add": songs.MAX_PACKAGE, "api_backups_upload": core.MAX_BACKUP})
core.API_TO_BACKUPS.add("api_backups_upload")


def handler(fn):
    """Registers fn as the handler of the route with its name (api_routes.ROUTES)."""
    HANDLERS[fn.__name__] = fn
    return fn


# ------------------------------------------------------------------------------ the token

@app.before_request
def check_token():
    """Every request to the API but the OpenAPI document needs a token that works, and a write needs a write token. The
    token is looked at first: one that works is never held back by the sign-in throttle, whatever else came from the same
    address. A wrong one counts as a failed sign-in there (auth.py), so that guessing one stays as slow as guessing a
    password, and over the throttle's limit wrong ones are answered 429."""
    if not core.is_api(request.path):
        return None
    if request.path == OPENAPI and request.method in ("GET", "HEAD"):
        return None
    # No password for the admin pages: they are off, and the API with them.
    if not core.PASSWORD:
        return json_error(503, "admin_off", "The admin pages have no password (ADMIN_PASSWORD in .env), so the API is off too.")
    sent = request.headers.get("Authorization", "")
    if not sent.strip():
        return json_error(401, "no_token", "Send a token: Authorization: Bearer <token>. Tokens are made on the admin pages' Accounts page.",
                          {"WWW-Authenticate": 'Bearer realm="OpenDMTQ API"'})
    scheme, _, token = sent.strip().partition(" ")
    try:
        row = tokens.check(token.strip()) if scheme.lower() == "bearer" else None
    except core.DB_ERRORS as e:
        return json_error(503, "database_unavailable", plain(core.database_words(e)))
    if row is None:
        ip = auth.client_ip()
        # Over the limit: answered without another count, as a sign-in over it is not counted either.
        if auth.throttled(ip):
            metrics.signin("api", "throttled")
            return json_error(429, "throttled", "Too many wrong tokens or passwords from here lately. Try again later.",
                              {"Retry-After": RETRY_AFTER})
        metrics.signin("api", "wrong")
        # A guess, or a token revoked or mistyped: counted, and in the log of changes by its address alone (the token
        # itself is never written anywhere).
        auth.note_failure(ip)
        note_refused(ip)
        return json_error(401, "bad_token", "That token is not one of this server's: it was revoked, or it is mistyped.",
                          {"WWW-Authenticate": 'Bearer realm="OpenDMTQ API", error="invalid_token"'})
    if not row["works"]:
        metrics.signin("api", "off")
        return json_error(401, "token_stopped", f"The token's admin ({row['admin']}) cannot use the admin pages now: their account is "
                          "disabled or has no admin rights.", {"WWW-Authenticate": 'Bearer realm="OpenDMTQ API", error="invalid_token"'})
    # A token for the figures alone reads them at their own addresses (metrics.py), and nothing here.
    if row["scope"] == "metrics":
        metrics.signin("api", "not_allowed")
        return json_error(403, "metrics_only", "This token reads the server's figures only (/opendmtq/metrics), and no "
                          "route of the API.")
    metrics.signin("api", "ok")
    # The route's own scope; an address no route has (answered 404 or 405 next) by its method.
    needs = SCOPES.get(request.endpoint) or ("read" if request.method in READS else "write")
    if needs == "write" and row["scope"] != "write":
        return json_error(403, "read_only", "This is a read token, and this route takes a write token: every change, a "
                          "backup's download, and a look at the server PC's folders.")
    # Who acts, for the log of changes (core.changed): the admin, and which of their tokens.
    g.api_token, g.api_who = row, f"{row['admin']} ({row['name']})"
    tokens.touch(row)
    return None


def note_refused(ip):
    """A refused token in the log of changes, as the sign-in page notes a failed sign-in: by "API", with the address it
    came from. At most once per address in the throttle's window, so that a flood of guesses cannot fill the log."""
    now = time.time()
    with _refused_lock:
        # Addresses whose window has passed are forgotten: this stays as small as the throttle's own count.
        for old in [a for a, at in _refused_noted.items() if now - at >= auth.WINDOW]:
            del _refused_noted[old]
        if ip in _refused_noted:
            return
        _refused_noted[ip] = now
    # Who acted, for core.changed: no admin is known, only that it came through the API.
    g.api_who = "API"
    changed("api:refused", ip)


@app.after_request
def private_answers(response):
    """The API's answers are this server's own data: never kept by a cache on the way."""
    if core.is_api(request.path):
        response.headers["Cache-Control"] = "no-store"
    return response


def acting():
    """Who acts, as the Accounts page's actions take it: (ID, owner)."""
    return g.api_token["admin"], g.api_token["owner"]


# ------------------------------------------------------------------------------ what a request sends

def bad(code, message):
    """A request that cannot be done as sent."""
    return Refused(400, code, message=message)


# What each basic type of a body or a query is, in JSON.
IS_TYPE = {"string": lambda v: isinstance(v, str),
           "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
           "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v),
           "boolean": lambda v: isinstance(v, bool),
           "value": lambda v: isinstance(v, (int, str)) and not isinstance(v, bool)}
# The words for a type in a refusal.
TYPE_WORDS = {"integer": "an integer", "value": "an integer or a string"}


def check_type(kind, value, name, where):
    """value as a type of the route table asks for it, or Refused (400): a basic one, a list ([kind]), or a shape, field by field.
    name: what the refusal calls it."""
    if kind.startswith("["):
        if not isinstance(value, list):
            raise bad(where, f"{name} must be a list{' of strings' if kind == '[string]' else ''}.")
        return [check_type(kind[1:-1], one, "Each of " + name if kind[1:-1] in IS_TYPE else f"{name}[{i}]", where) for i, one in enumerate(value)]
    if kind in api_routes.SHAPES:
        if not isinstance(value, dict):
            raise bad(where, f"{name} must be an object.")
        return check_fields(api_routes.SHAPES[kind].fields, value, where, name + ".", f"{name} takes")
    if not IS_TYPE[kind](value):
        raise bad(where, f"{name} must be {TYPE_WORDS.get(kind, 'a ' + kind)}.")
    # A whole number the database can keep: a larger one would make the lookup there fail with no answer.
    if isinstance(value, int) and not isinstance(value, bool) and kind != "number" and not -INT_MAX - 1 <= value <= INT_MAX:
        raise bad(where, f"{name} is out of range.")
    return value


def check_value(field, value, where, within=""):
    """value as field asks for it, or Refused (400): its type, null, its values. within: the object it is in, for the refusal."""
    name = within + field.name
    if value is None:
        if field.nullable:
            return None
        raise bad(where, f"{name} cannot be null.")
    value = check_type(field.type, value, name, where)
    if field.enum and value not in field.enum:
        raise bad(where, f"{name} must be one of: {', '.join(field.enum)}.")
    # Text the page would cut to its field's length is refused here instead: a program is told, a person sees the field.
    if field.max_length is not None and len(value) > field.max_length:
        raise bad(where, f"{name} is longer than {field.max_length} characters.")
    return value


def check_fields(fields, data, where, within="", takes="This route takes"):
    """A body's or a shape's fields out of data: unknown ones and missing ones are refused."""
    known = {f.name: f for f in fields}
    unknown = sorted(set(data) - set(known))
    if unknown:
        raise bad(where, f"Unknown field: {', '.join(within + name for name in unknown)}. {takes} {', '.join(known)}.")
    out = {}
    for name, field in known.items():
        if name not in data:
            if not field.optional:
                raise bad(where, f"{within}{name} is missing.")
            continue
        out[name] = check_value(field, data[name], where, within)
    return out


def read_body(route):
    """The JSON body a route takes, checked field by field: unknown fields and missing ones are refused. A route whose
    every field is optional also takes no body at all."""
    if not route.body:
        return {}
    raw = request.get_data(cache=True)
    if not raw.strip():
        data = {}
    else:
        if not request.is_json:
            raise bad("bad_json", "Send the body as JSON (Content-Type: application/json).")
        try:
            data = json.loads(raw)
            # JSON can name half of an emoji (\ud83d alone), which is no text: nothing could keep it or show it.
            json.dumps(data, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            raise bad("bad_json", "The body has half of a character in it (\\ud800 to \\udfff alone).")
        except ValueError:
            raise bad("bad_json", "The body is not JSON.")
    if not isinstance(data, dict):
        raise bad("bad_json", "The body must be a JSON object.")
    return check_fields(route.body, data, "bad_field")


def read_query(route):
    """The query a route takes, each value of its type: integers in digits, booleans as true or false."""
    out = {}
    for field in route.query:
        raw = request.args.get(field.name)
        if raw is None:
            if not field.optional:
                raise bad("bad_query", f"?{field.name}= is missing.")
            continue
        if field.type == "integer":
            if not re.fullmatch(r"[0-9]{1,12}", raw):
                raise bad("bad_query", f"?{field.name}= must be a whole number.")
            value = int(raw)
        elif field.type == "boolean":
            if raw.lower() not in ("true", "false", "1", "0"):
                raise bad("bad_query", f"?{field.name}= must be true or false.")
            value = raw.lower() in ("true", "1")
        else:
            value = raw
        out[field.name] = check_value(field, value, "bad_query")
    return out


def dispatch(route, **params):
    """One request to a route: its query and body checked, its handler called with them and the path's own parts, and
    what it gives back as JSON (or the file it gives). A refusal answers as the route table says."""
    # A number in the path past the largest the database keeps names nothing there: answered as an address that leads
    # nowhere, whatever the method (a converter's own limit would answer some methods 405).
    if any(isinstance(v, int) and v > INT_MAX for v in params.values()):
        return json_error(404, "not_found", "There is nothing at this address.")
    try:
        args = dict(params, **read_query(route), **read_body(route))
        answer = HANDLERS[route.name](args)
    except Refused as e:
        # With what the route table names for the error besides its words (the folder the picker opens instead, say).
        return json_error(e.status, e.code, e.sentence(), extra={k: v for k, v in e.extra.items() if k in api_routes.ERROR_FIELDS})
    if isinstance(answer, tuple):
        body, code = answer
        response = jsonify(body)
        response.status_code = code
        return response
    if isinstance(answer, dict):
        return jsonify(answer)
    return answer


def register():
    """Each route of the table as a Flask rule under /opendmtq/api/v1: {name} parts of type integer as <int:name>, others
    as one part of the path. The endpoint is api_<name>."""
    for route in api_routes.ROUTES:
        rule = core.API_V1 + re.sub(r"{(\w+)}", lambda m: f"<int:{m.group(1)}>" if route.param(m.group(1))[0] == "integer"
                                    else f"<{m.group(1)}>", route.path)

        # The route is bound now (a default value): a closure would see only the loop's last one.
        def view(_route=route, **params):
            return dispatch(_route, **params)

        app.add_url_rule(rule, endpoint="api_" + route.name, view_func=view, methods=[route.method])


def the_file(storage_field):
    """The file a route's upload sent (None when there is none). Read before anything else: a body over the route's
    limit is refused (413) here, as on the pages; a backup the backups disk could not hold while it came is refused in
    the page's words (core.AdminRequest)."""
    sent = request.files.get(storage_field)
    if request.upload_failed is not None:
        raise Refused(500, "upload_failed", core.t("bak.upload_failed", detail=core.why(request.upload_failed)))
    return sent


# ------------------------------------------------------------------------------ status

@handler
def openapi(args):
    """GET /openapi.json: the OpenAPI document, made from the route table each time, so it cannot differ from the routes."""
    return api_routes.openapi(os.environ.get("OPENDMTQ_VERSION") or "1")


def game_server(health):
    """The game server's health as the status page reads it."""
    problem = core.server_problem(health)
    return {"answering": health is not None, "ok": bool(health and health.get("ok")), "problem": plain(problem) if problem else None,
            "waiting_for_files": core.waiting_for_files(health), "health": health}


def build_view(b):
    """A build of the app."""
    return {"file": b["file"], "address": b["host"], "built_at": b["built_at"], "size": b["size"], "sha256": b["sha256"],
            "runtime": b["runtime"], "label": b["label"], "on_offer": b["current"], "made_at": int(b["mtime"])}


@handler
def status(args):
    """GET /status: what the Status page shows, from the same facts (status.facts) and the same list of what needs a look."""
    f = status_page.facts()
    health, saved, build, usage = f["health"], f["saved"], f["build"], f["usage"]
    use = status_page.disk_use(usage)
    attention = status_page.attention(health, f["counts"], saved, f["backup_age"], f["maintenance"], build, f["failed"], usage)
    return {
        "version": os.environ.get("OPENDMTQ_VERSION") or None, "address": core.PUBLIC_HOST, "instance": setup.STARTED,
        "game_server": game_server(health), "counts": f["counts"],
        "recent": [{"player": r["id"], "name": str(r["who"]), "song": r["song"], "chart": r["chart"], "score": r["score"], "grade": r["grade"],
                    "new_record": bool(r["new"]), "keys": r["keyboard"], "at": r["at"]} for r in f["recent"]],
        "backups": {"newest": saved[0][0] if saved else None, "newest_at": int(saved[0][1]) if saved else None,
                    "daily": bool(core.settings().get("auto_backup")), "daily_failure": backups.auto_failure() or None},
        "app": {"on_offer": build_view(build) if build else None, "build_error": plain(f["failed"]) if f["failed"] else None,
                "other_address": (health or {}).get("apk_matches_host") is False, "client": f["client"]},
        "maintenance": f["maintenance"], "recordings": f["recordings"],
        "disk": {"total": usage.total, "used": usage.used, "free": usage.free,
                 "parts": {"recordings": use["recordings"], "backups": use["backups"], "builds": use["builds"], "songs": use["songs"],
                           "database": use["db"], "game": use["game"], "rest": use["rest"], "other": use["other"], "free": use["free"]}},
        "attention": [{"level": level, "text": plain(text), "link": link} for level, text, link, _ in attention],
    }


@handler
def status_lost_taken(args):
    """DELETE /status/database-lost: the status page's Go on with the new database."""
    if status_page.lost_database() is None:
        raise Refused(404, "not_lost", message="No database was found gone at the server's last start.")
    status_page.forget_lost_database()
    return {"deleted": "database-lost"}


@handler
def status_health(args):
    """GET /status/health: the game server asked now, past the pages' short cache. 503 while it is not well, so a
    monitor needs only the status."""
    health = core.server_health(fresh=True)
    if health is None:
        raise Refused(503, "server_down", message="The game server does not answer.")
    if not health.get("ok"):
        raise Refused(503, "server_unwell", message=plain(core.server_problem(health)))
    return health


@handler
def status_machine(args):
    """GET /status/machine: the Status page's machine figures, for the disk the database is on."""
    return status_page.machine_figures(shutil.disk_usage(os.path.dirname(core.DB)))


@handler
def status_activity(args):
    """GET /status/activity: the numbers behind the Status page's charts; days as dates, the same in any language."""
    with db() as con:
        a = status_page.activity(con)
    return {"days": [{"day": d.isoformat(), "plays": n} for d, n in a["days"]], "hours": a["hours"],
            "players": [{"player": guid, "name": name or tp("player.fallback", id=guid), "plays": n} for guid, name, n in a["players"]],
            "songs": [{"title": title, "plays": n} for title, n in a["songs"]],
            "grades": [{"grade": grade, "records": n} for grade, n in a["grades"]]}


# ------------------------------------------------------------------------------ jobs

@handler
def jobs_list(args):
    """GET /jobs: the jobs this service keeps, as the pages' job views see them."""
    return {"items": [jobs.view(j) for j in jobs.listing()]}


@handler
def job_get(args):
    """GET /jobs/{job}: one job, which a caller asks for after a 202 until it ends."""
    job = jobs._jobs.get(args["job"])
    if not job:
        # The jobs are the server's database's (Job): every running one and the newest that ended, whichever copy of the
        # admin service ran them, kept over its restarts (the daily clean-up keeps the newest twenty that ended).
        raise Refused(404, "job_not_found", message="There is no such job. The server keeps every running job and the newest "
                                                    "twenty that ended.")
    return {"job": jobs.view(job)}


def started(job_id):
    """The answer to what started a job: 202 with the job."""
    return {"job": jobs.view(jobs._jobs[job_id])}, 202


# ------------------------------------------------------------------------------ the app and its builds

@handler
def app_get(args):
    """GET /app: the top of the App page: the build players get, whether it fits this address, a build running now."""
    listed = apps.builds()
    offer, state, failed = apps.offer_state(listed)
    running = jobs.running_build()
    return {"name": core.app_name(), "address": core.PUBLIC_HOST, "on_offer": build_view(offer) if offer else None,
            "state": {"on": "fits", "wait": "rebuild_failed", "bad": "other_address"}[state[0]] if state else None,
            "says": plain(state[1]) if state else None, "build_error": plain(failed) if failed else None,
            "icon": os.path.isfile(os.path.join(core.APK, "out", "app-icon.png")), "windows": windows_view(apps.windows_offer(offer)),
            "building": jobs.view(running) if running else None}


def windows_view(made):
    """The installer for Windows as the API shows it (WindowsInstaller), or None."""
    if not made:
        return None
    return {"file": made["file"], "size": made["size"], "sha256": made["sha256"], "version": made.get("version") or None,
            "copied_at": made.get("copied_at")}


@handler
def app_windows_updates(args):
    """GET /app/windows/updates: what the App page says of the PC client's updates the site hands out (apps.pc_updates),
    file by file, and what the tools refused for its signature."""
    kept, refused = apps.pc_updates()
    kept = kept or {}
    return {"version": kept.get("version"),
            "files": [{"file": name, "size": about.get("size"), "sha256": about.get("sha256")}
                      for name, about in sorted((kept.get("files") or {}).items())],
            "full": kept.get("full"), "delta": kept.get("delta"), "delta_from": kept.get("delta_from"),
            "signed_by": kept.get("signed_by"), "source": kept.get("source"), "kept_at": kept.get("kept_at"),
            "refused": [plain(said) for said in refused], "installer_not_fetched": not_fetched_view()}


def not_fetched_view():
    """The installer's fetch that failed within the day, as GET /app/windows/updates says it (apps.installer_not_fetched),
    or None."""
    failed = apps.installer_not_fetched()
    if not failed:
        return None
    # Times as the API's other ones (kept_at): the server's clock, to the second.
    def iso(at):
        return datetime.datetime.fromtimestamp(at).replace(microsecond=0).isoformat()
    return {"at": iso(failed["at"]), "next": iso(failed["next"]), "words": plain(failed["words"])}


@handler
def app_windows(args):
    """GET /app/windows: the App page's Download for Windows (apps.windows_download), as the site hands it out."""
    if not apps.windows_offer():
        raise Refused(404, "not_found", message="This server keeps no installer for Windows.")
    return apps.windows_download()


def kept_file(*parts, mimetype):
    """A file the builder keeps in data/apk/out, or 404."""
    path = os.path.join(core.APK, "out", *parts)
    if not os.path.isfile(path):
        raise Refused(404, "not_found", message="It is not there.")
    return send_file(path, mimetype=mimetype, max_age=0)


@handler
def app_play_here(args):
    """POST /app/play-here: the App page's Play on this PC (this_pc.start): the same checks, the same job."""
    return started(this_pc.start())


@handler
def app_icon(args):
    """GET /app/icon: the launcher icon the builder kept, as the App page shows it."""
    return kept_file("app-icon.png", mimetype="image/png")


@handler
def builds_list(args):
    """GET /builds: the App page's list of builds."""
    return {"items": [build_view(b) for b in apps.builds()]}


@handler
def builds_start(args):
    """POST /builds: the App page's Build (apps.start_build): the same checks, the same job."""
    job, _ = apps.start_build(args.get("host") or "")
    return started(job)


def find_build(name):
    """A build by its file name, or 404."""
    b = next((b for b in apps.builds() if b["file"] == name), None)
    if not b:
        raise Refused(404, "build_not_found", plain(core.t("app.gone")))
    return b


@handler
def build_get(args):
    """GET /builds/{file}: one build of the list."""
    return {"build": build_view(find_build(args["file"]))}


@handler
def build_download(args):
    """GET /builds/{file}/download: the App page's download link (apps.download)."""
    return apps.download(args["file"])


@handler
def build_delete(args):
    """DELETE /builds/{file}: the App page's Delete (apps.delete), which keeps the build on offer."""
    apps.delete(args["file"])
    return {"deleted": args["file"]}


@handler
def builds_prune(args):
    """POST /builds/prune: the App page's Delete old builds (apps.prune)."""
    n, freed = apps.prune()
    return {"deleted": n, "freed": freed}


@handler
def invite_get(args):
    """GET /invite: the address the invite message sends players to, and whether its QR code was made."""
    return {"url": apps.friends_address(core.server_health()), "qr": os.path.isfile(os.path.join(core.APK, "out", "download-qr.svg"))}


@handler
def invite_qr(args):
    """GET /invite/qr: that address's QR code, as the builder made it."""
    return kept_file("download-qr.svg", mimetype="image/svg+xml")


# ------------------------------------------------------------------------------ songs

def song_view(s):
    """A song as the Songs page lists it."""
    return {"id": s["song_id"], "name": s["name"], "title": s["title"], "artist": s["artist"], "charts": s["charts"],
            "hidden": s["hidden"], "source": "added" if s["added"] else "imported", "plays": s["plays"],
            "last_played": s["last_at"] or None}


def find_song(song_id):
    """A song of the Songs page's list, or 404."""
    s = next((s for s in song_pages.listed_songs() if s["song_id"] == song_id), None)
    if not s:
        raise Refused(404, "song_not_found", plain(core.t("songs.no_such", id=song_id)))
    return s


def song_work(fn, *values):
    """A song's action, as the Songs page answers one: a reason of its own (a full disk) in the page's words."""
    try:
        return fn(*values)
    except (Refused, HTTPException):
        raise
    except Exception as e:  # noqa: BLE001 - anything else still gets a readable answer, as on the page
        raise song_pages.failed(e)


@handler
def songs_list(args):
    """GET /songs: the Songs page's list (song_pages.listed_songs), with the page's warnings as fields."""
    return {"items": [song_view(s) for s in song_pages.listed_songs()], "client_data": songs.has_game_data(),
            "tile_failures": [str(x) for x in songs.tile_failures()]}


@handler
def songs_add(args):
    """POST /songs: the Songs page's Add (song_pages.add_package): the same size limit and the same checks of each file."""
    package = the_file("package")
    rec = song_work(song_pages.add_package, package)
    return {"song": song_view(find_song(rec["song_id"]))}, 201


@handler
def song_get(args):
    """GET /songs/{song}: one song of the list."""
    return {"song": song_view(find_song(args["song"]))}


@handler
def song_hide(args):
    """POST /songs/{song}/hide: the Songs page's Hide (song_pages.set_hidden). A hidden song stays hidden and the
    answer is the same, as on the page."""
    title = song_work(song_pages.set_hidden, args["song"], True)
    return {"id": args["song"], "title": title, "hidden": True}


@handler
def song_show(args):
    """POST /songs/{song}/show: the Songs page's Show, the other way."""
    title = song_work(song_pages.set_hidden, args["song"], False)
    return {"id": args["song"], "title": title, "hidden": False}


@handler
def song_remove(args):
    """DELETE /songs/{song}: the Songs page's Remove (song_pages.remove), for added songs only."""
    song_work(song_pages.remove, args["song"])
    return {"deleted": str(args["song"])}


# ------------------------------------------------------------------------------ the notice, and stopping

def notice():
    """The maintenance notice as the game reads it, with the number and the time of its last change (songs.py
    maintenance_stamp())."""
    on, message = songs.maintenance()
    stamp = songs.maintenance_stamp() or {}
    # The usual words of a notice turned on without any (songs.DEFAULT_MAINTENANCE) are no message of the owner's: "".
    message = "" if message == songs.DEFAULT_MAINTENANCE else message
    return {"on": on, "message": message, "change": stamp.get("id", 0), "changed_at": stamp.get("at")}


@handler
def maintenance_get(args):
    """GET /maintenance: the Notices page's maintenance card."""
    return notice()


@handler
def maintenance_set(args):
    """PUT /maintenance: the maintenance card's On, with its message (song_pages.set_notice, which refuses a long one)."""
    song_pages.set_notice(True, args.get("message") or "")
    return notice()


@handler
def maintenance_clear(args):
    """DELETE /maintenance: the maintenance card's Off."""
    song_pages.set_notice(False, "")
    return notice()


# ------------------------------------------------------------------------------ the site's notice (notice.py)

@handler
def notice_get(args):
    """GET /notice: the Notices page's notice card."""
    return site_notice.view()


@handler
def notice_set(args):
    """PUT /notice: the notice card's Show, with its words and its end (notice.put, which refuses what the card refuses)."""
    return site_notice.view(site_notice.put(args["text"], args.get("until"), core.acting_who()))


@handler
def notice_clear(args):
    """DELETE /notice: the notice card's Take down; none up is no error."""
    site_notice.clear()
    return site_notice.view()


# ------------------------------------------------------------------------------ Discord and Slack (webhooks.py)

@handler
def webhooks_list(args):
    """GET /webhooks: the card's list, addresses masked."""
    return {"items": webhooks.listing()}


@handler
def webhooks_add(args):
    """POST /webhooks: the card's Add (webhooks.add, which refuses what is no webhook's address)."""
    return {"webhook": webhooks.add(args["url"], args.get("language", "en"), args.get("events", list(webhooks.DEFAULT_EVENTS)))}, 201


@handler
def webhook_set(args):
    """PUT /webhooks/{webhook}: the card's Save, of what is given."""
    return {"webhook": webhooks.change(args["webhook"], args.get("language"), args.get("events"))}


@handler
def webhook_delete(args):
    """DELETE /webhooks/{webhook}: the card's Delete; the address masked as what was deleted."""
    return {"deleted": webhooks.delete(args["webhook"])}


@handler
def webhook_test(args):
    """POST /webhooks/{webhook}/test: the card's Send a test, its result as the card says it."""
    return webhooks.send_test(args["webhook"])


# ------------------------------------------------------------------------------ the server page

@handler
def server_get(args):
    """GET /server: the Server page's state and data (lifecycle.py)."""
    started = int(setup.STARTED.rsplit("-", 1)[1]) if "-" in setup.STARTED else None
    return {"install": lifecycle.install_kind(), "address": f"http://{core.PUBLIC_HOST}/",
            "version": os.environ.get("OPENDMTQ_VERSION") or None, "started": started,
            "runs_itself": lifecycle.can_run_itself(), "commands": lifecycle.commands(), "data": lifecycle.data_parts(),
            # Its own port, and the one in its address that the phones' app calls (a router's, forwarded to it, or the same).
            "port": lifecycle.port_now(), "public_port": lifecycle.public_port(),
            # The app's name, as the Server page's card shows it: now, and from the next start when another.
            "name": lifecycle.name_now(), "app_name": lifecycle.app_title(lifecycle.name_now()), "next_name": lifecycle.next_name(),
            # A URL as the other addresses are (lifecycle.next_address gives host:port).
            "next_address": f"http://{lifecycle.next_address()}/" if lifecycle.next_address() else None,
            # Its own port from the next start, also where its address stays (a router's own port in it).
            "next_port": lifecycle.next_port(),
            "moved_from": (lifecycle.moved_off_80(once=False) or {}).get("was"),
            # The notice of that move while it is open (the Server page and the Status page show it), with its words.
            "move_off_80": open_move_off_80(),
            # What the site's download page says of a move to this address, and the uninstall card's list.
            "moved": lifecycle.address_moved(), "removes": lifecycle.removes()}


def open_move_off_80():
    """The notice of the move off port 80 as the Server page shows it while it is open (lifecycle.moved_off_80), or None:
    the port it left and the one it took, the address, whether the address stayed (a router's own port in it), the step
    for the router where there is one, and the words."""
    moved = lifecycle.moved_off_80()
    if not moved:
        return None
    return {"from": moved["was"], "to": moved["now"], "address": moved["address"], "address_stays": moved["stays"],
            "router": {"public": moved["public"], "to": moved["now"], "was": moved["was"]} if moved["router"] else None,
            "words": plain(lifecycle.moved_off_80_words(moved))}


@handler
def server_moved_80_close(args):
    """POST /server/moved-80/close: Done on the Server page's notice of the move off port 80 (lifecycle.close_moved_off_80)."""
    lifecycle.close_moved_off_80()
    return {"closed": True}


@handler
def server_stop(args):
    """POST /server/stop: the Server page's Stop the server (setup.stop_server). 202: the answer leaves before the
    server stops."""
    setup.stop_server()
    return {"stopping": True}, 202


@handler
def server_port(args):
    """POST /server/port: the Server page's Move to this port (lifecycle.move_port), from the server's next start."""
    return lifecycle.move_port(args["port"])


@handler
def server_name(args):
    """POST /server/name: the Server page's Change the name (lifecycle.rename_server), from the server's next start."""
    return lifecycle.rename_server(args["name"])


@handler
def server_password(args):
    """POST /server/password: the Server page's Change the password (lifecycle.change_owner_password), with the owner's own
    token only. Typed once here: a program does not mistype."""
    password = args.get("password") or ""
    lifecycle.change_owner_password(password, password, bool(g.api_token["owner"]))
    return {"changed": True, "user": core.ADMIN_USER}


@handler
def server_restart(args):
    """POST /server/restart: the Server page's Restart (lifecycle.restart_server). 202: the answer leaves first."""
    lifecycle.restart_server()
    # This run's, as PUT /setup/address answers it: GET /status gives another once the new one answers.
    return {"restarting": True, "instance": setup.STARTED}, 202


@handler
def server_repair(args):
    """POST /server/repair: the Server page's Check and repair, the same job (lifecycle.start_repair)."""
    return started(lifecycle.start_repair())


@handler
def server_data_get(args):
    """GET /server/data: the Server page's data, part by part."""
    return {"items": lifecycle.data_parts()}


@handler
def server_data_delete(args):
    """POST /server/data/delete: the Server page's Delete, the same job (lifecycle.start_delete): a backup first unless
    backup is false. Parts this server has not, and parts it cannot delete here (the page offers no box for them: with
    Docker Compose the game files are the command line's), are refused with the ones it can delete."""
    deletable = [p["part"] for p in lifecycle.data_parts() if p["can_delete"]]
    unknown = [p for p in args["parts"] if p not in deletable]
    if unknown or not args["parts"]:
        raise Refused(400, "no_parts", message=f"Name parts to delete, of: {', '.join(deletable)}"
                      + (f" (not {', '.join(unknown)})." if unknown else "."))
    return started(lifecycle.start_delete(args["parts"], args.get("backup", True), args["confirm"]))


@handler
def server_uninstall(args):
    """POST /server/uninstall: the Server page's Uninstall (lifecycle.uninstall_server). 202: the answer leaves first."""
    keep = bool(args.get("keep_data", False))
    lifecycle.uninstall_server(keep, args["confirm"])
    return {"uninstalling": True, "keep_data": keep}, 202


# ------------------------------------------------------------------------------ players

def player_views(only=None):
    """The players as the Players page lists them (only: one number's, worked out for that player alone)."""
    rows, live, seen, activity, phones = players.player_rows(only=only)
    # Broadcasts off for the server: a switch that is on is held for then (the Players page's "held").
    held = not recordings.live_settings()["on"]
    out = []
    for p in rows:
        if only is not None and p["id"] != only:
            continue
        a = activity[p["id"]]
        out.append({"id": p["id"], "name": p["nickname"].strip() or tp("player.fallback", id=p["id"]), "nickname": p["nickname"].strip(),
                    "charts": p["charts"], "total": p["total"], "last_played": a["last"], "plays_30_days": a["recent"], "days": list(a["days"]),
                    "phones": phones.get(p["id"], 0),
                    "broadcast": "held" if held and p["id"] in live else "on_air" if live.get(p["id"]) else "waiting" if p["id"] in live else "off",
                    # Their own switch, whatever the server's says: with the server's off it is kept for when it is on.
                    "switch": p["id"] in live,
                    "seen": seen.get(p["id"], "")})
    return out


def one_player(guid):
    """A player as the Players page lists them, or 404."""
    found = player_views(guid)
    if not found:
        raise Refused(404, "player_not_found", message=f"There is no player {guid}.")
    return found[0]


@handler
def players_list(args):
    """GET /players: the Players page's list (players.player_rows)."""
    return {"items": player_views()}


@handler
def players_download(args):
    """GET /players/download: the Players page's spreadsheet, the same file."""
    rows, _, _, activity, _ = players.player_rows()
    return players.players_csv(rows, activity)


@handler
def player_get(args):
    """GET /players/{player}: one row of the list."""
    return {"player": one_player(args["player"])}


@handler
def player_rename(args):
    """POST /players/{player}/rename: the Players page's Rename (players.act), ?seen= as the page's form sends it."""
    players.act(args["player"], "rename", args.get("seen"), args["name"])
    return {"player": one_player(args["player"])}


@handler
def player_reset(args):
    """POST /players/{player}/reset: the Players page's Reset scores, which makes a backup first: its name comes back."""
    done = players.act(args["player"], "reset", args.get("seen"))
    return {"player": one_player(args["player"]), "backup": done["backup"]}


@handler
def player_delete(args):
    """DELETE /players/{player}: the Players page's Delete, which makes a backup first."""
    done = players.act(args["player"], "delete", args.get("seen"))
    return {"deleted": args["player"], "backup": done["backup"]}


@handler
def player_live_on(args):
    """POST /players/{player}/live: the Players page's broadcast switch, on."""
    players.act(args["player"], "live-on", args.get("seen"))
    return {"player": one_player(args["player"])}


@handler
def player_live_off(args):
    """DELETE /players/{player}/live: the broadcast switch, off."""
    players.act(args["player"], "live-off", args.get("seen"))
    return {"player": one_player(args["player"])}


# ------------------------------------------------------------------------------ a player's game state

def game_view(pid):
    """A player's game state as the player's page reads it (game.player_view), in the API's shape (PlayerGame)."""
    try:
        v = game.player_view(pid)
    except Refused:
        raise Refused(404, "player_not_found", message=f"There is no player {pid}.")
    s = v["state"]
    return {"player": pid, "name": v["name"], "mpoint": s["mpoint"], "qpoint": s["qpoint"], "shown_mpoint": s["shown_mpoint"],
            "shown_qpoint": s["shown_qpoint"], "unlimited": s["unlimited"], "own_unlimited": s["own_unlimited"], "level": s["level"],
            "exp": s["exp"], "level_start": s["level_start"], "level_next": s["level_next"], "kept": s["kept"],
            "items": [{"id": i["id"], "kind": g["kind"], "name": i["name"], "owned": i["owned"], "how": i["how"] if i["owned"] else ""}
                      for g in v["gear"] for i in g["items"]],
            "ban": v["ban"], "purchases": v["purchases"], "seen": v["seen"]}


@handler
def player_game_get(args):
    """GET /players/{player}/game: the player's page."""
    return {"game": game_view(args["player"])}


@handler
def player_game_currency(args):
    """POST /players/{player}/game/currency: the page's Set, Add and Take of a currency (game.change_currency)."""
    game.change_currency(args["player"], args["currency"], args["how"], args["amount"], args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_game_unlimited_on(args):
    """POST /players/{player}/game/unlimited: the page's unlimited switch, on."""
    game.change_unlimited(args["player"], True, args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_game_unlimited_off(args):
    """DELETE /players/{player}/game/unlimited: the switch, off."""
    game.change_unlimited(args["player"], False, args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_game_level(args):
    """POST /players/{player}/game/level: the page's Set level or Set EXP (game.change_level), one of the two."""
    game.change_level(args["player"], level=args.get("level"), exp=args.get("exp"), seen=args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_game_give(args):
    """POST /players/{player}/game/items/{item}: the page's Give."""
    game.change_item(args["player"], args["item"], True, args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_game_take(args):
    """DELETE /players/{player}/game/items/{item}: the page's Take."""
    game.change_item(args["player"], args["item"], False, args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_ban(args):
    """POST /players/{player}/ban: the page's Ban, with days from now or a moment (until) for its end."""
    game.ban(args["player"], args["reason"], days=args.get("days", 0), until=args.get("until"), seen=args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_unban(args):
    """DELETE /players/{player}/ban: the page's Lift the ban."""
    game.unban(args["player"], args.get("seen"))
    return {"game": game_view(args["player"])}


@handler
def player_game_reset(args):
    """POST /players/{player}/game/reset: the page's Reset, which makes a backup first: its name comes back."""
    done = game.reset_game(args["player"], args.get("seen"))
    return {"game": game_view(args["player"]), "backup": done["backup"]}


@handler
def bans_list(args):
    """GET /bans: the Players page's banned players."""
    with db() as con:
        return {"items": [{k: b[k] for k in ("id", "name", "reason", "since", "until", "by", "seen")} for b in game.banned(con)]}


@handler
def game_get(args):
    """GET /game: the Players page's game card."""
    with db() as con:
        return game.settings(con)


@handler
def game_set(args):
    """PUT /game: the game card's switch and its start values (game.save_settings). What is left out stays as it is."""
    if not any(name in args for name in ("unlimited", "start_mpoint", "start_qpoint", "start_level")):
        raise bad("bad_body", "Send unlimited, start_mpoint, start_qpoint or start_level.")
    return game.save_settings(unlimited=args.get("unlimited"), start_mpoint=args.get("start_mpoint"),
                              start_qpoint=args.get("start_qpoint"), start_level=args.get("start_level"))


# ------------------------------------------------------------------------------ locks, quests and mails

@handler
def locks_list(args):
    """GET /game/locks: what is locked."""
    return locks.listed()


@handler
def locks_save(args):
    """PUT /game/locks: the same lock on each target."""
    return {"changed": locks.save(args["targets"], args)}


@handler
def locks_preview(args):
    """POST /game/locks/preview: the lock's sentence and for how many it would be open."""
    return locks.preview(args, args["targets"])


@handler
def locks_remove(args):
    """POST /game/locks/remove: some locks off, or all."""
    if bool(args.get("all")) == ("targets" in args):
        raise bad("bad_target", "Send targets, or all: true.")
    return {"changed": locks.remove(None if args.get("all") else args["targets"], args.get("if_version"))}


@handler
def game_choices(args):
    """GET /game/choices: the songs with their charts, the items and the achievements by name, what of it is open to everybody, and how many
    players' apps show the words."""
    known, seen = goals.Known(), goals.apps()
    with db() as con:
        locked = {one for one, lock in locks.read(con).items() if lock["until_at"] is None or time.time() < lock["until_at"]}
    unnamed = conditions.book()["unnamed"]["achievement"]
    charts = {}
    for i, (song, line, signature, stars) in sorted(known.charts.items()):
        charts.setdefault(song, []).append({"id": i, "line": line, "signature": signature, "stars": stars,
                                             "open": not {("chart", i), ("song", song)} & locked})
    return {"songs": [{"id": i, "title": title, "hidden": i in known.hidden, "open": ("song", i) not in locked, "charts": charts.get(i, [])} for i, title in sorted(known.songs.items(), key=lambda one: (one[1].casefold(), one[0]))],
            "items": [{"id": i, "name": name, "open": ("item", i) not in locked} for i, name in sorted(known.items.items())],
            "achievements": [{"id": i, "name": {lang: known.achievements[lang].get(i) or known.achievements["en"].get(i) or unnamed[lang].replace("{n}", str(i)) for lang in ("ko", "en")}}
                             for i in sorted(known.achievement_ids)],
            "seen_players": seen["players"], "new_app_players": seen["new"]}


@handler
def prices_list(args):
    """GET /game/prices: what a play of each chart costs."""
    return {"items": locks.prices()}


@handler
def prices_set(args):
    """PUT /game/prices: the price of some charts."""
    return {"changed": locks.set_price(args["charts"], args["price"])}


def player_goals(player, of):
    """What locks.py, quests.py or mails.py says of one player, as the API has it: their number and name beside it."""
    said = of(player)
    return {"player": player, "name": said.pop("who"), **said}


@handler
def player_locks_get(args):
    """GET /players/{player}/locks: the locks as they stand for them."""
    return player_goals(args["player"], locks.player_locks)


@handler
def player_locks_set(args):
    """PUT /players/{player}/locks: opened, closed or left to the locks by hand."""
    locks.settle(args["player"], args["targets"], args["state"], args.get("seen"))
    return player_goals(args["player"], locks.player_locks)


def to_change(args, number):
    """What a request sends to be changed of one thing (number: its part of the path): nothing is refused."""
    sent = {name: value for name, value in args.items() if name != number}
    if not set(sent) - {"if_version"}:
        raise bad("bad_body", "Send what to change.")
    return sent


@handler
def quests_list(args):
    """GET /game/quests: the places, their quests and the ready-made lines."""
    return quests.listed()


@handler
def quests_add(args):
    """POST /game/quests: a quest of one's own."""
    return {"quest": quests.save(None, args)}, 201


@handler
def quests_change(args):
    """PUT /game/quests/{quest}: what was sent of it."""
    sent = to_change(args, "quest")
    return {"quest": quests.save(args["quest"], sent)}


@handler
def quests_delete(args):
    """DELETE /game/quests/{quest}."""
    quests.delete(args["quest"], args.get("if_version"))
    return {"changed": 1}


@handler
def quests_done(args):
    """GET /game/quests/{quest}/done: who did it."""
    return {"items": quests.who_did(args["quest"])}


@handler
def quests_place(args):
    """PUT /game/quests/places/{place}: the place on or off, and when its next quest comes."""
    if not any(name in args for name in ("on", "each", "day", "hour")):
        raise bad("bad_body", "Send on, each, day or hour.")
    seen = args.get("if_version")
    if "on" in args:
        # Another version once it is done: the rule beside it is the same request's.
        quests.switch_place(args["place"], args["on"], seen)
        seen = None
    return quests.set_place(args["place"], args.get("each"), args.get("day"), args.get("hour"), seen)


@handler
def quests_order(args):
    """PUT /game/quests/places/{place}/order."""
    quests.order(args["place"], args["quests"])
    return quests.listed()


@handler
def quests_set(args):
    """PUT /game/quests/sets/{set}: a ready-made line on or off."""
    quests.switch_set(args["set"], args["on"])
    return quests.listed()


@handler
def player_quests_get(args):
    """GET /players/{player}/quests."""
    return player_goals(args["player"], quests.player_quests)


@handler
def mails_list(args):
    """GET /game/mails: every mail and the ready-made ones."""
    return mails.listed()


@handler
def mails_send(args):
    """POST /game/mails: a mail written."""
    return {"mail": mails.send(args)}, 201


@handler
def mails_change(args):
    """PUT /game/mails/{mail}: what was sent of one whose time is to come."""
    return {"mail": mails.change(args["mail"], to_change(args, "mail"))}


@handler
def mails_delete(args):
    """DELETE /game/mails/{mail}: taken back, or gone from the list where it was."""
    number, seen = args["mail"], args.get("if_version")
    with db() as con:
        gone = bool(mails.one(con, number, seen)["withdrawn_at"])
    (mails.remove if gone else mails.withdraw)(number, seen)
    return {"mail": None if gone else next(m for m in mails.listed()["items"] if m["id"] == number)}


@handler
def mails_picture(args):
    """GET /game/mails/{mail}/picture: the picture itself. Asked again each time: its number can be another mail's once a backup was
    restored (its digest is in the mail)."""
    kind, data = mails.picture(args["mail"])
    return send_file(io.BytesIO(data), mimetype=kind)


@handler
def mails_opened(args):
    """GET /game/mails/{mail}/opened: who opened it."""
    return {"items": mails.opened(args["mail"])}


@handler
def mails_set(args):
    """PUT /game/mails/sets/{set}: a ready-made mail on or off."""
    mails.switch_set(args["set"], args["on"])
    return mails.listed()


@handler
def player_mails_get(args):
    """GET /players/{player}/mails."""
    return player_goals(args["player"], mails.player_mails)


# ------------------------------------------------------------------------------ accounts

def account_rows():
    """Every account, and the game's players to link one to, as the Accounts page reads them."""
    with db() as con:
        choices = auth.game_players(con)
        rows = accounts.listing(con)
    # Each with the sign-in services it signs in with.
    links = signin_page.account_links()
    return [{**{k: r[k] for k in r.keys()}, "links": links.get(r["name"].lower(), [])} for r in rows], choices


def account_view(row, choices):
    """An account."""
    names = dict(choices)
    # The setup's note in English, whichever language it was made in.
    return {"name": row["name"], "note": accounts.note_words(row["note"]), "admin": bool(row["admin"]),
            "admin_until": row["admin_until"], "admin_service": row["admin_service"] or None, "enabled": not row["off"], "created_at": row["created_at"],
            "signed_in_at": row["signed_in_at"], "player": row["guid"], "player_name": names.get(row["guid"]) if row["guid"] is not None else None, "password": not signin_work.no_password(row),
            "sign_in": [{"provider": one["id"], "name": one["service"], "as": one["who"]} for one in row["links"]]}


def one_account(name):
    """An account, or 404."""
    rows, choices = account_rows()
    row = next((r for r in rows if r["name"].lower() == name.lower()), None)
    if not row:
        raise Refused(404, "account_not_found", plain(core.t("acc.gone", name=name)))
    return account_view(row, choices)


def with_password(name, password):
    """An account with its password and the message to send its player, as the Accounts page shows them once."""
    account = one_account(name)
    return {"account": account, "password": password,
            "message": apps.invite_text(apps.friends_address(core.server_health()), account["name"], password)}


@handler
def accounts_list(args):
    """GET /accounts: the Accounts page's list, with the players an account can be linked to, each with the kind of device
    it signs in from and its last play, as the page's lists show them."""
    rows, choices = account_rows()
    with db() as con:
        details = accounts.player_details(con)
    return {"items": [account_view(r, choices) for r in rows], "owner": core.ADMIN_USER,
            "players": [{"id": guid, "name": name, "device": details.get(guid, (None, None))[0], "last_play": details.get(guid, (None, None))[1]}
                        for guid, name in choices]}


@handler
def accounts_create(args):
    """POST /accounts: the Accounts page's form (accounts.create). The password, typed or made, is in this answer only."""
    name = (args["name"] or "").strip()
    password = args.get("password") or ""
    # Typed once here: an API call has no slip of the finger to catch. A note over 40 characters was refused already.
    made = accounts.create(name, password, password, (args.get("note") or "").strip(), bool(args.get("admin")), args.get("player"))
    return with_password(name, made), 201


@handler
def account_get(args):
    """GET /accounts/{account}: one account of the list."""
    return {"account": one_account(args["account"])}


@handler
def account_password(args):
    """POST /accounts/{account}/password: the Accounts page's New password (accounts.change), in this answer only."""
    done = accounts.change(args["account"], "password", acting())
    return with_password(done["name"], done["password"])


def account_change(action):
    """The handler of an account's button: off, on, admin or player."""
    def run(args):
        # The same change as the page's button, then the account as it is after it.
        done = accounts.change(args["account"], action, acting())
        return {"account": one_account(done["name"])}
    return run


HANDLERS["account_disable"] = account_change("off")
HANDLERS["account_enable"] = account_change("on")
HANDLERS["account_make_admin"] = account_change("admin")
HANDLERS["account_make_player"] = account_change("player")


@handler
def account_link(args):
    """POST /accounts/{account}/link: the Accounts page's choice of the player an account is (accounts.link)."""
    name, _, _ = accounts.link(args["account"], args["player"])
    return {"account": one_account(name)}


@handler
def account_delete(args):
    """DELETE /accounts/{account}: the Accounts page's Delete, which takes the account's tokens with it."""
    done = accounts.change(args["account"], "delete", acting())
    return {"deleted": done["name"]}


# ------------------------------------------------------------------------------ tokens

def token_view(row):
    """A token: never its hash, never the token."""
    return {k: row[k] for k in ("id", "name", "scope", "admin", "owner", "created_at", "used_at", "works")}


@handler
def tokens_list(args):
    """GET /tokens: the tokens on the Accounts page."""
    return {"items": [token_view(r) for r in tokens.listing()]}


@handler
def tokens_create(args):
    """POST /tokens: a token for the admin whose token asks, as the Accounts page makes one for the admin signed in.
    The token is in this answer only."""
    row, secret = tokens.make(args["name"], args["scope"], (g.api_token["admin"], g.api_token["owner"], g.api_token["admin_since"]))
    return {"token": token_view(row), "secret": secret}, 201


@handler
def token_revoke(args):
    """DELETE /tokens/{token}: the Accounts page's Revoke."""
    tokens.revoke(args["token"])
    return {"deleted": args["token"]}


# ------------------------------------------------------------------------------ recordings

def recording_view(r, names):
    """A recording, as the Recordings page lists it."""
    return {"key": f"{r['guid']}/{r['id']}", "player": r["guid"], "id": r["id"], "name": names.get(r["guid"]) or tp("player.fallback", id=r["guid"]),
            "started": int(r.get("started") or r["id"]), "ended": int(r["ended"]) if r.get("ended") and not r["open"] else None,
            "duration_ms": int(r.get("duration_ms") or 0), "size": int(r.get("size") or 0),
            "songs": [{"title": str(s.get("title", "")), "chart": str(s.get("chart", "")), "at": int(s["at"]) if s.get("at") is not None else None}
                      for s in r.get("songs", []) if isinstance(s, dict)],
            "open": r["open"], "hidden": r["hidden"]}


def find_recording(guid, rid):
    """A recording, or 404. Only its own folder is read, not every recording's."""
    r = recordings.rec_item(guid, rid)
    if not r:
        raise Refused(404, "recording_not_found", plain(core.t("rec.nothing")))
    return r


@handler
def recordings_list(args):
    """GET /recordings: the Recordings page's list, with the page's names (recordings.player_names)."""
    names = recordings.player_names()
    return {"items": [recording_view(r, names) for r in recordings.rec_all()]}


def limits_view():
    """The limits, and what the recordings take of the disk, as the Recordings page shows them: the same function
    (recordings.rec_room), at the quality the phones are asked for now."""
    return recordings.rec_room()


@handler
def recordings_limits(args):
    """GET /recordings/limits: the Recordings page's limits, and what still fits."""
    return limits_view()


def broadcasts_view():
    """The Broadcasts page's settings, as it shows them: on or off, what new players start with, the quality and each
    quality's costs, and who is switched on and on air."""
    settings = recordings.live_settings()
    try:
        with db() as con:
            counts = recordings.live_counts(con)
    except core.DB_ERRORS:
        counts = {"switched_on": 0, "on_air": 0}
    # Each quality's costs, as the page lists them (the same function).
    qualities = recordings.quality_costs()
    return {"on": settings["on"], "new_players": settings["new_players"], "quality": settings["quality"], "qualities": qualities,
            "switched_on": counts["switched_on"], "on_air": counts["on_air"] if settings["on"] else 0}


@handler
def broadcasts_get(args):
    """GET /broadcasts: the Broadcasts page's settings (broadcasts_view)."""
    return broadcasts_view()


@handler
def broadcasts_set(args):
    """PUT /broadcasts: turns broadcasts on or off for the server, sets what new players start with and the quality, as the
    Broadcasts page's two forms do (recordings.live_settings_save). What is left out stays as it is."""
    if not any(name in args for name in ("on", "new_players", "quality")):
        raise bad("bad_body", "Send on, new_players or quality.")
    recordings.live_settings_save(on=args.get("on"), new_players=args.get("new_players"), quality=args.get("quality"))
    return broadcasts_view()


@handler
def recordings_set_limits(args):
    """PUT /recordings/limits: the Recordings page's limits (recordings.set_limits). Limits that would delete
    recordings answer 409 until confirm is true, as the page asks first."""
    deleted = recordings.set_limits(str(args["cap_gb"]), str(args["days"]), bool(args.get("confirm")))
    return dict(limits_view(), deleted=deleted)


def recordings_done(done, kept):
    """What an action on recordings did, refused when it did nothing: none there, or all still being made."""
    if not done and not kept:
        raise Refused(404, "recording_not_found", plain(core.t("rec.nothing")))
    if not done:
        raise Refused(409, "recording_open", message="They are still being made: a recording can be deleted once it is closed.")
    return {"done": done, "kept": kept}


@handler
def recordings_delete(args):
    """POST /recordings/delete: the Recordings page's Delete selected, or all of a player's."""
    if ("items" in args) == ("player" in args):
        raise bad("bad_body", "Send items (the recordings) or player (all of theirs), one of the two.")
    if "player" in args:
        # The page's "Delete all" itself: the same function, so the two cannot pick differently.
        return recordings_done(*recordings.rec_delete_player(args["player"]))
    return recordings_done(*recordings.act_on("delete", args["items"]))


@handler
def recording_get(args):
    """GET /recordings/{player}/{recording}: one recording, with its files in the order its playlist names them."""
    r = find_recording(args["player"], args["recording"])
    files = []
    if not r["open"]:
        folder = recordings.rec_folder(r["guid"], r["id"])
        try:
            with open(os.path.join(folder, "index.m3u8"), encoding="utf-8") as f:
                parts = [line.strip() for line in f if re.fullmatch(r"\d{1,12}\.ts", line.strip())]
            files = [{"name": n, "size": os.path.getsize(os.path.join(folder, n))} for n in ["index.m3u8"] + parts
                     if os.path.isfile(os.path.join(folder, n))]
        except OSError:
            files = []
    return {"recording": recording_view(r, recordings.player_names()), "files": files}


@handler
def recording_download(args):
    """GET /recordings/{player}/{recording}/download: the Recordings page's download as one file."""
    return recordings.recording_download(args["player"], args["recording"])


@handler
def recording_file(args):
    """GET /recordings/{player}/{recording}/files/{part}: what the page's player plays (recordings.recording_media)."""
    return recordings.recording_media(args["player"], args["recording"], args["part"])


def recording_flag(verb):
    """The handler of a recording's Hide or Show."""
    def run(args):
        # 404 for a recording that is not there, before the page's action, which would only find nothing to do.
        find_recording(args["player"], args["recording"])
        recordings_done(*recordings.act_on(verb, [f"{args['player']}/{args['recording']}"]))
        return {"recording": recording_view(find_recording(args["player"], args["recording"]), recordings.player_names())}
    return run


HANDLERS["recording_hide"] = recording_flag("hide")
HANDLERS["recording_show"] = recording_flag("show")


@handler
def recording_delete(args):
    """DELETE /recordings/{player}/{recording}: the Recordings page's Delete of one."""
    key = f"{args['player']}/{args['recording']}"
    find_recording(args["player"], args["recording"])
    recordings_done(*recordings.act_on("delete", [key]))
    return {"deleted": key}


# ------------------------------------------------------------------------------ backups

KINDS = {"bak.kind_auto": "daily", "bak.kind_uploaded": "uploaded", "bak.kind_other": "other_server", "bak.kind_before": "before",
         "bak.kind_deploy": "deploy", "bak.kind_hand": "hand"}


def backup_view(f):
    """A backup."""
    return {"name": f["name"], "size": f["size"], "made": int(f["made"]), "kind": KINDS[f["kind"]], "key": bool(f.get("key"))}


def one_backup(name):
    """A backup of the list, or 404."""
    f = next((f for f in backups.listing() if f["name"] == name), None)
    if not f:
        raise Refused(404, "backup_not_found", plain(core.t("bak.gone")))
    return backup_view(f)


@handler
def backups_list(args):
    """GET /backups: the Backups page's list."""
    return {"items": [backup_view(f) for f in backups.listing()]}


@handler
def backups_create(args):
    """POST /backups: the Backups page's Back up now (backups.create). It is done when it answers: 201 with the backup."""
    return {"backup": one_backup(backups.create())}, 201


@handler
def backups_upload(args):
    """POST /backups/upload: the Backups page's Upload (backups.upload): the same limit, the same check that it is a
    backup."""
    archive = the_file("file")
    return {"backup": one_backup(backups.upload(archive))}, 201


def daily_view():
    """The daily backup, as the Backups page shows it."""
    daily, next_due = backups.dailies(backups.listing())
    return {"on": bool(core.settings().get("auto_backup")), "kept": [f["name"] for f in daily], "next": int(next_due) if next_due else None,
            "failure": backups.auto_failure() or None}


@handler
def backups_auto_get(args):
    """GET /backups/auto: the Backups page's daily backup."""
    return daily_view()


@handler
def backups_auto_set(args):
    """PUT /backups/auto: the daily backup's switch."""
    backups.set_auto(args["on"])
    return daily_view()


@handler
def backup_download(args):
    """GET /backups/{backup}/download: the Backups page's download."""
    return send_file(backups.backup_path(args["backup"]), as_attachment=True, mimetype="application/gzip", download_name=args["backup"])


@handler
def backup_restore(args):
    """POST /backups/{backup}/restore: the Backups page's Restore, the same job (backups.start_restore): a restore can
    take longer than a request may wait. What the page would say goes into the job's log, in English."""
    return started(backups.start_restore(args["backup"]))


@handler
def backup_key(args):
    """POST /backups/{backup}/key: the Backups page's Restore the signing key (backups.restore_key): the key alone, and the
    app built again with it."""
    _, job, kept = backups.restore_key(args["backup"])
    return {"key": args["backup"], "kept": os.path.basename(kept) if kept else None, "build": job}


@handler
def backup_delete(args):
    """DELETE /backups/{backup}: the Backups page's Delete."""
    backups.delete(args["backup"])
    return {"deleted": args["backup"]}


# ------------------------------------------------------------------------------ logs

@handler
def logs_requests(args):
    """GET /logs/requests: the Logs page's Requests tab, with its filters."""
    rows, picked = logs.requests_found((args.get("q") or "").strip(), args.get("status", ""), args.get("kind", ""))
    limit = args.get("limit", logs.REQUESTS_SHOWN)
    if not 1 <= limit <= logs.REQUESTS_SHOWN:
        raise bad("bad_query", f"?limit= must be 1 to {logs.REQUESTS_SHOWN}.")
    day, last_day, covered = logs.requests_day(rows, picked)
    return {"items": [{"at": int(r["at"]), "address": r["ip"], "method": r["method"], "path": r["path"], "status": r["status"], "size": r["size"],
                       "referrer": r["ref"], "agent": r["ua"], "kind": r["kind"], "device": r["device"], "line": r["line"]}
                      for r in picked[-limit:][::-1]],
            "matched": len(picked), "kept": len(rows), "covered_from": int(covered) if covered else None,
            "hours": [{"at": int(at), "fine": fine, "failed": failed} for at, fine, failed in day],
            "top_paths": [{"name": p, "requests": n} for p, n in insights.top_pages(last_day)],
            "top_devices": [{"name": d, "requests": n} for d, n in insights.top(last_day, "device")],
            "top_addresses": [{"name": ip, "requests": n} for ip, n in insights.top(last_day, "ip")]}


@handler
def logs_requests_download(args):
    """GET /logs/requests/download: the Requests tab's download, the same file."""
    return logs.logs_download()


def is_day(text):
    """True for a day of the calendar written YYYY-MM-DD (2026-02-30 is none)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return False
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return True


def plays_wanted(args):
    """The Plays tab's filter from the query, as the page reads its own address. A day that is none is refused here,
    where the page would only leave it out of the filter."""
    for day in ("from", "to"):
        if day in args and not is_day(args[day]):
            raise bad("bad_query", f"?{day}= must be a day, YYYY-MM-DD.")
    return logs.plays_filter({"q": args.get("q", ""), "player": str(args["player"]) if "player" in args else "",
                              "from": args.get("from"), "to": args.get("to")})


@handler
def logs_plays(args):
    """GET /logs/plays: the Logs page's Plays tab, a page at a time, with its filters. A player with no plays gives none
    (strict), where the tab lists every play."""
    wanted = plays_wanted(args)
    page = logs.plays_page_number(str(args.get("page", 1)))
    found = logs.plays_found_page(wanted, page, strict=True)
    if found["broken"]:
        raise Refused(503, "database_unavailable", plain(core.database_words()))
    # Past the last page: the last page there is, as the tab's own address leads there.
    if page > found["last_page"]:
        page = found["last_page"]
        found = logs.plays_found_page(wanted, page, strict=True)
    summed = found["summed"]
    summary = None
    if summed.n:
        summary = {"plays": summed.n, "records": summed.records, "accuracy": site.accuracy(summed.judged / summed.n), "players": len(summed.people),
                   "grades": [{"grade": g_, "plays": summed.grades[g_]} for g_ in site.GRADES if summed.grades.get(g_)],
                   "days": [{"day": d.isoformat(), "plays": n} for d, n in sorted(summed.days.items()) if n]}
    return {"items": [{"player": p["id"], "name": str(p["who"]), "song": p["song"], "chart": p["chart"], "score": p["score"], "grade": p["grade"],
                       "accuracy": site.accuracy(p["judgement"] or 0), "new_record": bool(p["new"]), "keys": p["keyboard"], "at": p["when"]}
                      for p in found["plays"]],
            "total": found["total"], "page": page, "pages": found["last_page"],
            "players": [{"id": guid, "name": name} for guid, name in found["people"]], "summary": summary}


@handler
def logs_plays_download(args):
    """GET /logs/plays/download: the Plays tab's spreadsheet of what its filters find; a player with no plays gives an
    empty one (strict)."""
    wanted = plays_wanted(args)
    with db() as con:
        return logs.plays_file(con, wanted, strict=True)


@handler
def logs_changes(args):
    """GET /logs/changes: the Logs page's Changes tab."""
    return {"items": [{"at": c["at"], "what": c["what"], "words": plain(c["words"]), "target": str(c["target"]), "who": c["who"]}
                      for c in logs.changes()]}


# ------------------------------------------------------------------------------ the setup

@handler
def setup_get(args):
    """GET /setup: where the setup is: each step done or not, and what each step's page shows."""
    done = setup.steps_done()
    client = setup.base_client()
    has_data = songs.has_game_data()
    offer = next((b for b in apps.builds() if b["current"]), None)
    failed = apps.build_error()
    return {
        "steps": done, "next": next((s for s in setup.STEPS if not done[s]), None), "host_install": setup.HOST_INSTALL,
        "kubernetes": setup.IN_KUBERNETES,
        "files": {"client": client["name"] if client and client["name"] else None,
                  "client_says": plain(setup.client_words(client["info"])) if client and client["name"] else None,
                  "unusable": [n for n, _ in client["unusable"]] if client and not client["name"] else [],
                  "client_data": has_data, "missing": songs.missing_game_files() if has_data else [],
                  "songs": len(song_pages.listed_catalog()) if has_data else 0,
                  # The places the files step's picker goes to in one step, where the page shows them: on the server PC.
                  "places": setup.places() if setup.HOST_INSTALL else []},
        "address": {"address": core.PUBLIC_HOST, "port": setup.address_parts(core.PUBLIC_HOST)[1],
                    "choices": setup.this_pcs_addresses() if setup.HOST_INSTALL else []},
        "accounts": auth.accounts_count()[0] or 0,
        "app": {"on_offer": build_view(offer) if offer else None, "build_error": plain(failed) if failed else None,
                "building": bool(jobs.running_build()) or setup.builder_running(), "client": setup.has_base_apk(),
                "runtime": setup.runtime_in_place(), "runtime_error": setup.runtime_failure() or None,
                "qr": os.path.isfile(os.path.join(core.APK, "out", "download-qr.svg"))},
    }


def host_only():
    """Refused where the setup cannot look at the server PC's folders: anywhere but a host install."""
    if not setup.HOST_INSTALL:
        raise Refused(404, "host_only", message=setup.HOST_ONLY)


@handler
def setup_found(args):
    """GET /setup/found: the files the setup finds on the server PC (a host install only, as the setup's search)."""
    host_only()
    return {"items": [{"path": h["path"], "apps": h["apks"], "archives": h["archives"], "iphone": h["iphone"], "folder": h["tree"],
                       "folder_kind": h["tree_kind"], "songs_folder": h["songs_tree"], "parts": h["parts"]} for h in setup.found_on_this_pc()]}


@handler
def setup_folder(args):
    """GET /setup/folder: the setup's folder picker, one folder at a time (a host install only)."""
    host_only()
    # A path on another computer is refused here (400 network_path), before anything looks at it.
    path = setup.clean_path(args.get("path", "")) or setup.default_folder()
    picked = None
    # A file's path opens its folder, with the file marked, as the picker does.
    if os.path.isfile(path):
        picked, path = os.path.basename(path), os.path.dirname(path)
    listed = setup.listing(path)
    if listed is None:
        # Why, as the page says it, and the folder the page opens instead.
        raise Refused(404, "cannot_open", plain(core.t("setup.not_there" if not os.path.exists(path) else "setup.cannot_open_path", path=path)),
                      nearest=setup.nearest_open(path))
    return {"path": listed["path"], "parent": listed["parent"], "folders": [{"name": n, "path": p} for n, p in listed["folders"]],
            "files": [{"name": n, "size": size, "path": p, "parts": listed["parts"].get(n, 0)} for n, size, p in listed["files"]],
            "more": listed["more"], "folder": listed["tree"], "folder_kind": listed["tree_kind"], "songs_folder": listed["songs_tree"],
            "picked": picked, "places": setup.places()}


@handler
def setup_what(args):
    """GET /setup/what: what the setup says of a path before it is imported (a host install only)."""
    host_only()
    path = setup.clean_path(args["path"])
    try:
        w = setup.what_is(path)
        return {"path": path, "ok": bool(w and w["ok"]), "text": plain(setup.what_words(w))}
    except Exception:  # noqa: BLE001 - a file nobody foresaw, as on the page
        app.logger.exception("api setup/what")
        return {"path": path, "ok": False, "text": plain(core.t("setup.what_error"))}


@handler
def setup_import(args):
    """POST /setup/import: the setup's Import (setup.import_files), the same job. The Songs page's import of the song
    data from a folder is this one too."""
    return started(setup.import_files(args["path"], args.get("songs", True)))


@handler
def setup_address(args):
    """PUT /setup/address: the setup's address step (setup.change_address). The server starts again: 202, with the
    instance that changes once it has."""
    new, moved = setup.change_address(args["address"])
    return {"address": new, "restarting": True, "instance": setup.STARTED, "sign_in_addresses": moved}, 202


@handler
def setup_player(args):
    """POST /setup/player: the setup's first player (setup.make_player), with the password and the message to send."""
    name = (args["name"] or "").strip()
    return with_password(name, setup.make_player(name)), 201


@handler
def setup_build(args):
    """POST /setup/build: the setup's app step (setup.start_build)."""
    return started(setup.start_build())


# ------------------------------------------------------------------------------ the players' site

@handler
def site_home(args):
    """GET /site/home: what the site's home page shows (index.php)."""
    with db() as con:
        return site.home(con)


@handler
def site_songs(args):
    """GET /site/songs: the site's song list (songs.php)."""
    # As the site: the songs without counts while the database cannot be read.
    try:
        with db() as con:
            return {"items": site.song_page_list(con)}
    except core.DB_ERRORS:
        return {"items": site.song_page_list(None)}


@handler
def site_song(args):
    """GET /site/songs/{song}: a song's page on the site (song.php): its charts, with each one's best."""
    with db() as con:
        page = site.song_page(con, args["song"])
    if not page:
        raise Refused(404, "song_not_found", message=f"There is no song {args['song']}.")
    return page


@handler
def site_chart_ranking(args):
    """GET /site/charts/{chart}/ranking: a chart's leaderboard, as song.php shows it."""
    with db() as con:
        b = site.board(con, args["chart"])
    if not b:
        raise Refused(404, "chart_not_found", message=f"There is no chart {args['chart']}.")
    return b


@handler
def site_rankings(args):
    """GET /site/rankings: the site's rankings (ranking.php), in the order asked."""
    with db() as con:
        return site.rankings(con, args.get("sort", "total"))


@handler
def site_rankings_month(args):
    """GET /site/rankings/month: this month's ranking, as the game ranks it, and the months before."""
    with db() as con:
        out = site.rankings(con, "month")
    return {"items": out["items"], "starts_anew": out["starts_anew"], "past_months": out["past_months"]}


@handler
def site_player(args):
    """GET /site/players/{player}: a player's page on the site (player.php)."""
    with db() as con:
        page = site.player_page(con, args["player"])
    if not page:
        raise Refused(404, "player_not_found", message=f"There is no player {args['player']}.")
    return page


@handler
def site_player_records(args):
    """GET /site/players/{player}/records: a player's best on each chart, as player.php lists them."""
    with db() as con:
        items = site.player_records(con, args["player"])
    if items is None:
        raise Refused(404, "player_not_found", message=f"There is no player {args['player']}.")
    return {"items": items}


@handler
def site_plays_recent(args):
    """GET /site/plays/recent: the site's newest plays; only new records, or one player's, when asked."""
    limit = args.get("limit", 20)
    if not 1 <= limit <= 100:
        raise bad("bad_query", "?limit= must be 1 to 100.")
    with db() as con:
        return {"items": site.recent_plays(con, limit, bool(args.get("records")), args.get("player"))}


@handler
def site_link(args):
    """POST /site/link: a one-time link that signs a browser in to the players' site as the token's admin (site_links.py),
    as client.php?link gives the PC client one for its own sign-in."""
    account = g.api_token["admin"]
    url, expires = site_links.issue(account, args.get("next") or "/opendmtq/")
    changed("site:link", account)
    return {"url": url, "account": account, "expires": expires}


@handler
def site_live(args):
    """GET /site/live: the site's broadcasts (live.php): who is on air now, and the past ones players may watch, with the
    sign of that list the live page compares (past_rev, as live.php?list=1 gives it)."""
    with db() as con:
        past = site.live_past(con)
        # With broadcasts off for the server the site shows none, and says why. The sign is of the list sent, as the site's
        # is with the list: the two always go together.
        return {"on": recordings.live_settings()["on"], "live": site.live_now(con), "past": past, "past_rev": site.past_rev(past)}


@handler
def site_live_file(args):
    """GET /site/live/{player}/files/{part}: a broadcast's playlist and segments, as live-media.php gives them to
    the site."""
    guid, part = args["player"], args["part"]
    # Exactly the two shapes live-media.php takes: nothing else of the folder comes out.
    if not re.fullmatch(r"index\.m3u8|\d{1,12}\.ts", part):
        raise Refused(404, "not_found", message="No such file.")
    with db() as con:
        try:
            on = con.execute("SELECT live FROM LiveSwitch WHERE guid = ?", (guid,)).fetchone()
        except core.DB_ERRORS:
            on = None
    # Once the owner switches the broadcast off, or broadcasts for the whole server, nothing more is shown, also of what is
    # still on disk.
    path = os.path.join(recordings.live_folder(guid), part)
    if not (on and on[0]) or not recordings.live_settings()["on"] or not os.path.isfile(path):
        raise Refused(404, "not_found", message="That broadcast is off, or the file is not there.")
    if part != "index.m3u8":
        return send_file(path, mimetype="video/mp2t", max_age=60)
    with open(path, encoding="utf-8") as f:
        playlist = f.read()
    # A phone that went silent never says the stream ended: after a while players are told, instead of waiting for more.
    if site.live_stopped(guid):
        playlist += "#EXT-X-ENDLIST\n"
    return app.response_class(playlist, mimetype="application/vnd.apple.mpegurl")


# The handlers of routes kept in modules of their own (the server's settings: the database, the cache, the figures; the sign-in
# services; their pages are their own), which register with @handler as this module's do: imported here, where they are there, before
# the route table is bound to them.
HANDLER_MODULES = ("settings", "database_card", "signin_api")
for _name in HANDLER_MODULES:
    if importlib.util.find_spec(f"{__package__}.{_name}") is not None:
        importlib.import_module(f"{__package__}.{_name}")


register()

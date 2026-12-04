"""The API's route table: every route of /opendmtq/api/v1 with what it does, what it takes and what it answers. The one
source of the routes api.py registers, of the OpenAPI document it serves (openapi()) and of the reference in docs/api.md
(reference()). The standard library only, and Python 3.9: the repository's checks read it without Flask
(cli/tests/test_repo.py).

Write the reference in docs/api.md again after a change here:

    python3 tools/opendmtq_tools/admin/api_routes.py docs/api.md
"""

import json
import re
import sys

# Where the API is, beside the admin pages (core.API_V1 says the same).
BASE = "/opendmtq/api/v1"

# The marks around the reference in docs/api.md: what is between them is made here.
REFERENCE_START = "<!-- reference: made from tools/opendmtq_tools/admin/api_routes.py -->"
REFERENCE_END = "<!-- reference: end -->"


class Field:
    """A field of a body or an answer: its name, its type, what it is. type: string, integer, number, boolean, object (any
    object), value (an integer or a string), a shape's name, [type] for a list, or {type} for an object of named values. nullable: it may be null.
    optional: it may be left out (a body's field, or an answer's that only some answers have). enum: the values it takes.
    max_length: the most characters a string of a body may have (longer ones are refused, 400 bad_field)."""

    def __init__(self, name, type, doc, nullable=False, optional=False, enum=None, max_length=None):
        self.name, self.type, self.doc, self.nullable, self.optional, self.enum = name, type, doc, nullable, optional, enum
        self.max_length = max_length


class Shape:
    """An object the API answers with, or a part of a body: its fields. open: other fields may come with it (the game server's own answer)."""

    def __init__(self, doc, fields, open=False):
        self.doc, self.fields, self.open = doc, fields, open


class Route:
    """One route: its method, its path (after BASE, {name} for a part of it, PARAMS says what each is, unless parts says
    otherwise for this route), the scope a token needs (None: no token), its handler's name in api.py (also its
    operationId), its section, what it does (summary, one sentence; doc, more when there is more to say), its query
    (Fields), its JSON body (Fields), its upload (a multipart field's name and what it is), what it answers (a shape's
    name, with status), or the file it gives (download, its content types: a playlist's route gives its segments too; ranges,
    True where a Range header gets the part it asks for, 206), and the errors it has besides those every route has:
    [(status, code, when)]."""

    def __init__(self, method, path, scope, name, tag, summary, doc="", query=(), body=(), upload=None, answer=None,
                 status=200, download=None, errors=(), parts=None, ranges=False):
        self.method, self.path, self.scope, self.name, self.tag = method, path, scope, name, tag
        self.summary, self.doc, self.query, self.body, self.upload = summary, doc, list(query), list(body), upload
        self.answer, self.status, self.errors, self.parts = answer, status, list(errors), dict(parts or {})
        # A file whose part a broken download may ask for: 206 besides the whole.
        self.ranges = ranges
        # One content type or several: always a list here.
        self.download = [download] if isinstance(download, str) else list(download) if download else None

    def params(self):
        """The names of the path's own parts, in order."""
        return re.findall(r"{(\w+)}", self.path)

    def param(self, name):
        """A part of this route's path: (its type, what it is), this route's own words first."""
        return self.parts.get(name) or PARAMS[name]


# The parts of a path, by their name: their type and what they are.
PARAMS = {
    "job": ("string", "A job's id, as the answer that started it gives it."),
    "file": ("string", "A build's file name, as the list of builds gives it (opendmtq-phone-app-<date>-android-<address>.apk)."),
    "song": ("integer", "A song's id."),
    "player": ("integer", "A player's number (the game's player id, which the site's player.php?id= takes too)."),
    "account": ("string", "An account's ID, in any letter case."),
    "token": ("string", "A token's id (the 12 hex digits after odq_ in the token)."),
    "recording": ("integer", "A recording's id: the moment it began, in seconds since 1970."),
    "part": ("string", "A recording's playlist (index.m3u8) or one of its segments (<n>.ts)."),
    "backup": ("string", "A backup's file name, as the list of backups gives it."),
    "chart": ("integer", "A chart's id (the song list's pattern id)."),
    "item": ("integer", "An item's id, as a player's game state lists it (items)."),
    "webhook": ("integer", "A webhook's id, as the list of webhooks gives it."),
    "provider": ("string", "A sign-in service's id, as the list of them gives it."),
    "trial": ("string", "A trial sign-in's id, as the answer that made it gives it."),
    "quest": ("integer", "A quest's id, as the list of quests gives it."),
    "place": ("string", "One of the QUEST screen's places: weekly, game or level."),
    "set": ("string", "A ready-made one's key, as the list gives it (sets)."),
    "mail": ("integer", "A mail's id, as the list of mails gives it."),
}

# The kinds of what can be locked, and of what a quest or a mail gives.
LOCK_KINDS = ["song", "chart", "item"]
GIFT_TYPES = ["max", "q", "exp", "song", "chart", "item"]
# What a record or a quest's goal can ask of a play.
RECORD_WHAT = ["clear", "grade", "all_combo", "perfect", "score", "accuracy"]
# The day and hour of a body: as the answers have it, or as a person writes it.
MOMENT = "Unix time, or a day and an hour of the server's time zone (2026-12-24 18:00)"
LOCK_BODY = [
    Field("rules", "[LockRule]", "What opens it, 1 to 5 of them. What is given is open whatever the rules say: with any, nobody and given are left out beside another rule; with all, they are refused there."),
    Field("mode", "string", "Whether any one of the rules opens it or all of them together. any when left out.", enum=["any", "all"], optional=True),
    Field("keep_played", "boolean", "Whether it stays open for those who have a record on it. True when left out.", optional=True),
    Field("from", "value", f"The lock begins then ({MOMENT}); null or left out: now.", nullable=True, optional=True),
    Field("until", "value", "The lock ends then, likewise; null or left out: it stays.", nullable=True, optional=True)]
LOCK_BAD = [(400, "bad_target", "No target, more than 5,000, or one that is no song, chart or item."), (404, "target_not_found", "The server has no such song, chart or item."),
            (400, "bad_rules", "No rule, or no list of them."), (400, "bad_many", "More than 5 rules."), (400, "bad_type", "No such rule."),
            (400, "bad_not_for", "A price (max, q) on a chart or an item: the game asks it for a song alone."),
            (400, "bad_level", "A value outside the rule's range; the code is bad_ and the rule's type (bad_max, bad_plays, bad_score, bad_stars and so on)."),
            (400, "bad_no_chart", "The server has fewer songs of that kind than the rule asks for."),
            (400, "bad_alone", "nobody or given beside another rule, with all."), (400, "bad_two_prices", "Two prices (max, q) with all: the game asks for one."),
            (400, "bad_quest_gone", "No such quest; bad_song_gone and bad_achievement_gone likewise."),
            (400, "bad_own_condition", "A play that nothing but what is locked could be, as a song locked until it is cleared itself; or a lock with which something could never be opened any more, as two songs that ask for each other: its words name up to three such things and how many more there are."),
            (400, "bad_time", "A time that is none."), (400, "bad_until", "until is not after from, is already past, or is before the day of a date rule."),
            (400, "bad_date", "The day of a date rule is not after from.")]
QUEST_BAD = [(400, "bad_goals", "No goal, or more than 5."), (400, "bad_what", "No such result of a play; a value outside its range is bad_ and what was asked (bad_score, bad_count)."),
             (400, "bad_no_chart", "The server has fewer songs of that kind than the goal asks for."),
             (400, "bad_own_way", "A goal on a song that only this quest opens, which nobody could do."),
             (400, "bad_gifts", "More than 3 gifts."), (400, "bad_gift", "No such gift; bad_gift_max, bad_gift_q, bad_gift_exp: an amount outside its range."),
             (400, "bad_gift_gone", "The server has no such song, chart or item."), (400, "bad_gift_twice", "The same gift twice."),
             (400, "bad_name", "A name past 40 letters or of two lines."), (400, "bad_text", "A text past 300 letters."), (400, "bad_players", "some without players, or more than 500."),
             (404, "player_not_found", "No such player."), (400, "bad_level", "A level outside 1 to 99, or one for a quest of another place than level."), (400, "bad_time", "A time that is none."),
             (400, "bad_until", "until is not after from, or a new one is already past.")]
WHO = ["all", "new", "some"]
# The version of what is changed, as the list had it: two admins at once do not undo each other's change unseen.
IF_VERSION = Field("if_version", "string", "The version it had in the list. When given, nothing is changed if it is another one by now (409 changed_meanwhile).", optional=True)
MEANWHILE = (409, "changed_meanwhile", "It is not the version of if_version any more: changed or deleted since.")
MAIL_BAD = [(400, "bad_line", "No line, or one past 40 letters."), (400, "bad_text", "A text past 600 letters or 12 lines."), (400, "bad_days", "days outside 1 to 365."),
            (400, "bad_picture", "No picture that can be read, or one past 8 MB or 32 million pixels."),
            (400, "bad_gift", "No such gift; bad_gift_max, bad_gift_q, bad_gift_exp: an amount outside its range."), (400, "bad_gift_gone", "The server has no such song, chart or item."),
            (400, "bad_players", "some without players, or more than 500."), (404, "player_not_found", "No such player."), (400, "bad_time", "A time that is none."),
            (400, "bad_from", "from is already past, by a minute or more.")]

# Whether a play was made with the keyboard, which the PC client's player says with its save (the header X-OpenDMTQ-Keys):
# on a play, and on a best for the play that set it. The site marks such a score with a small keyboard.
KEYS_PLAY = "True when it was played with the keyboard of the PC client's player."
KEYS_BEST = "True when the play that set it was played with the keyboard of the PC client's player."

# A player's own token of who a number belongs to (?seen=), for the players' writes.
SEEN = Field("seen", "string", "The player's seen value from the list. When given, the change happens only while the number "
             "still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings "
             "back the backup's players.",
             optional=True)

# What a sign-in service is set to, in the Sign-in page's order: the body of the routes that add, change and test one
# (signin/owner.py). Every one is optional, and "" is what the service's preset has.
SIGN_IN_PRESETS = ["keycloak", "entra", "google", "authentik", "adfs", "okta", "oidc", "ad", "openldap", "freeipa", "389ds", "ldap"]
SIGN_IN_DOORS = ["admin", "site", "launcher"]
SIGN_IN_SETTINGS = [
    Field("name", "string", "Its name on the sign-in pages, 40 characters at most. Left out when it is added: the preset's own.", optional=True),
    Field("doors", "[string]", "Where it signs people in: admin (the admin pages), site (the players' site), launcher (the PC client). "
          "Left out when it is added: site and launcher.", optional=True),
    Field("address", "string", "Where it is (keycloak, authentik, adfs, okta, and a directory's host, host:port or whole address, several with "
          "spaces between them: the next is asked where one does not answer).", optional=True),
    Field("realm", "string", "keycloak: the realm.", optional=True),
    Field("tenant", "string", "entra: the directory (tenant) ID, or one of its domains.", optional=True),
    Field("application", "string", "authentik: the application's slug.", optional=True),
    Field("issuer", "string", "oidc: the issuer, letter for letter as the service has it. Any other with its own page takes it in place of its answers.",
          optional=True),
    Field("client_id", "string", "With a page of its own: the client's ID there.", optional=True),
    Field("client_secret", "string", "And its secret.", optional=True),
    Field("scopes", "string", "What its sign-in asks for, with spaces between them.", optional=True),
    Field("claim_login", "string", "The claim a new account's ID is made of.", optional=True),
    Field("claim_groups", "string", "The claim that lists a person's groups; a dot goes into an object (realm_access.roles).", optional=True),
    Field("sign_out_there", "boolean", "True to sign out there too, with the sign-out here.", optional=True),
    Field("bind_dn", "string", "A directory: the service account it is read with.", optional=True),
    Field("bind_password", "string", "And its password.", optional=True),
    Field("base", "string", "Where its people are. Left out: the directory's own place.", optional=True),
    Field("filter", "string", "How a person is found by the ID they type, {login} in its place.", optional=True),
    Field("group_lookup", "string", "How their groups are found: chain (Active Directory's own rule), memberof (the person's own list), "
          "search (the groups that name the person), auto (the person's list where there is one, else search).", optional=True),
    Field("groups_base", "string", "Where its groups are. Left out: where its people are.", optional=True),
    Field("groups_filter", "string", "How the groups that name a person are found, {dn} and {login} in their places.", optional=True),
    Field("attr_id", "string", "The attribute that never changes of a person.", optional=True),
    Field("attr_login", "string", "The attribute with a person's ID.", optional=True),
    Field("attr_name", "string", "The attribute with a person's name.", optional=True),
    Field("attr_mail", "string", "The attribute with a person's e-mail address.", optional=True),
    Field("tries", "integer", "The wrong passwords of one person in 30 minutes, 1 to 20, after which a directory is not asked for them; 4 unless "
          "set, 2 for 389ds. Where the directory's own count can be read, it is not asked for one that could lock them there either.", optional=True),
    Field("ca", "string", "The authority's certificate that signed its own, where it is no public one: its text (PEM), or, on a host install and the "
          "Windows zip, its file's path on the server PC. \"\" for none.", optional=True),
    Field("client_cert", "string", "This server's own certificate, where the service asks who connects: its text, or its path as with ca.", optional=True),
    Field("client_key", "string", "That certificate's key: its text, or its path as with ca. The text is kept encrypted, as every secret is.", optional=True),
    Field("client_key_password", "string", "The key's password.", optional=True),
    Field("who", "string", "Who may sign in: all (everyone with an account there), groups, domain (google: one Google Workspace domain), or linked "
          "(only accounts linked to them on the Accounts page). Left out when it is added: all, and linked for google, where anyone has an account.", optional=True, enum=["all", "groups", "domain", "linked"]),
    Field("groups", "[string]", "With groups: whose people. The whole of what the service calls a group: its name, its path (/staff/players) or its place in a "
          "directory. A directory's group is kept by its place: a name that several have is refused with the places.", optional=True),
    Field("domain", "string", "With domain: which one.", optional=True),
    Field("admin_groups", "[string]", "The groups that get admin rights, named as groups are. Empty: the Accounts page says who has them.", optional=True)]
SIGN_IN_KEY = Field("key", "string", "With a page of its own: the end of its return address, /opendmtq/sso/callback/<key>: lower-case letters, digits and "
                    "hyphens. Left out: the one GET /sign-in/presets gives. It never changes.", optional=True)
SIGN_IN_LOGIN = Field("login", "string", "A directory: one person's ID there to look up, with no password.", optional=True)
SIGN_IN_BAD = [(400, "bad_fields", "Settings that cannot be kept as they are (fields names each and why).")]
SIGN_IN_GONE = (404, "provider_not_found", "No such sign-in service.")

# The objects the API answers with, by name.
SHAPES = {
    # What every refusal answers, and the jobs.
    "Error": Shape("What every refusal answers.", [
        Field("error", "ErrorBody", "The refusal.")]),
    "ErrorBody": Shape("A refusal.", [
        Field("code", "string", "What went wrong, as a short word (snake_case). Each route lists its own."),
        Field("message", "string", "The same in an English sentence, for a person."),
        Field("nearest", "string", "With 404 cannot_open from GET /setup/folder: the folder the setup's picker opens instead, "
              "the nearest one above that can be read.", optional=True),
        Field("fields", "{string}", "With 400 bad_fields: each setting of a sign-in service that cannot be kept, and why "
              "(missing, unknown, other_kind, taken, not_https, not_address, secret_again, group_unknown, group_twice...).", optional=True),
        Field("choices", "[GroupPlaces]", "With group_twice: the groups of that name in the directory, to send the place of one instead.", optional=True),
        Field("linked", "integer", "With 409 links_asked: how many accounts are linked to the service's people.", optional=True)]),
    "GroupPlaces": Shape("Groups of one name in a directory.", [
        Field("field", "string", "The setting that names it.", enum=["groups", "admin_groups"]),
        Field("group", "string", "The name, as it was sent."),
        Field("places", "[string]", "Where each of them is (cn=players,ou=groups,dc=example,dc=com).")]),
    "Job": Shape("Work that runs in the background: an app build, an import, a restore, and on the admin pages a backup made, "
                 "a change to the songs, a repair or a deletion of the server's data, and Play on this PC.", [
        Field("id", "string", "Its id, for GET /jobs/{job}."),
        Field("kind", "string", "What it does.", enum=["build", "import", "restore", "backup", "songs", "repair", "delete-data",
                                                       "pc-client", "db-move", "db-migrate"]),
        Field("state", "string", "Where it is.", enum=["running", "done", "failed"]),
        Field("started", "integer", "When it started (Unix time)."),
        Field("log", "[string]", "Its last 200 lines of output."),
        Field("why", "string", "Why it failed, when that can be said in words.", nullable=True),
        Field("host", "string", "A build's address.", optional=True),
        Field("path", "string", "An import's folder or file on the server PC.", optional=True),
        Field("backup", "string", "A restore's backup.", optional=True),
        Field("parts", "[string]", "A deletion's parts of the server's data.", optional=True),
        Field("target", "string", "A move's new database, as the Database tile shows it (never a password).", optional=True),
        Field("stage", "integer", "Where an import or a build is, by its own output: an import 0 (taking the game's Android "
              "app), 1 (copying the client data and the song data), 2 (making the song list); a build 0 (unpacking the game's "
              "Android app), 1 (setting it to the address), 2 (packing it again and signing it).", optional=True),
        Field("failed_at", "integer", "The stage a failure belongs to where it is not the one the job had come to: a build "
              "refused for its signing key before its first stage's work, 2.", optional=True)]),
    "JobAnswer": Shape("A job.", [Field("job", "Job", "The job.")]),
    "JobList": Shape("The jobs this service keeps.", [Field("items", "[Job]", "The last twenty, and every one running, newest first.")]),
    # The Status page.
    "StatusFacts": Shape("What the status page says.", [
        Field("version", "string", "The version of OpenDMTQ this server runs, when known.", nullable=True),
        Field("address", "string", "The address phones use (PUBLIC_HOST)."),
        Field("instance", "string", "Which run of the admin service answers: it changes when the service starts again."),
        Field("game_server", "GameServer", "How the game server answered just now."),
        Field("counts", "Counts", "The numbers; null while the database cannot be read.", nullable=True),
        Field("recent", "[DashPlay]", "The newest plays."),
        Field("backups", "BackupFacts", "The backups made here."),
        Field("app", "AppFacts", "The app on offer."),
        Field("maintenance", "boolean", "True while the maintenance notice is on."),
        Field("recordings", "integer", "How many recordings are kept, counted with the disk's figures: at most every minute, and "
              "again after one is deleted."),
        Field("disk", "Disk", "The data disk."),
        Field("attention", "[Attention]", "What needs a look, as the status page lists it.")]),
    "GameServer": Shape("The game server's health, as the status page reads it.", [
        Field("answering", "boolean", "True when it answered."),
        Field("ok", "boolean", "True when it answered that all is well."),
        Field("problem", "string", "What it says is wrong, when it answered and is not well.", nullable=True),
        Field("waiting_for_files", "boolean", "True when only the client data is missing: a server being set up."),
        Field("health", "Health", "Its own answer, as /opendmtq/health.php gives it.", nullable=True)]),
    "Health": Shape("The game server's health check (/opendmtq/health.php).", [
        Field("ok", "boolean", "True when the server can serve the game."),
        Field("host", "string", "The address phones use."),
        Field("songs", "integer", "Songs on offer (hidden ones not counted)."),
        Field("game_data", "boolean", "True when the client data is there."),
        Field("patch", "string", "The client data's version the game is told of."),
        Field("database", "boolean", "True when the database can be read."),
        Field("players", "integer", "Players.", nullable=True),
        Field("apk", "object", "The app on offer: file, host, built_at.", nullable=True),
        Field("apk_matches_host", "boolean", "True when that app is for this address.", nullable=True),
        Field("https", "boolean", "True when browsers are sent to HTTPS."),
        Field("role", "string", "api, or assets for a replica that serves files only."),
        Field("writable", "boolean", "True when the database can be written.", nullable=True)], open=True),
    "Counts": Shape("The status page's numbers.", [
        Field("players", "integer", "Players."),
        Field("records", "integer", "Best records: one per player and chart."),
        Field("plays_today", "integer", "Plays in the last 24 hours."),
        Field("plays_week", "integer", "Plays in the last 7 days."),
        Field("active_week", "integer", "Players who played in the last 7 days."),
        Field("live", "integer", "Players on air now (none while broadcasts are off)."),
        Field("broadcasts", "boolean", "True while broadcasts are on for the server (GET /broadcasts).")]),
    "DashPlay": Shape("A play on the status page.", [
        Field("player", "integer", "The player's number."),
        Field("name", "string", "The player's name."),
        Field("song", "string", "The song's title (empty for a chart the server does not list)."),
        Field("chart", "string", "The chart, as the game names it (2LINE Hard 5)."),
        Field("score", "integer", "The score."),
        Field("grade", "string", "The grade."),
        Field("new_record", "boolean", "True when it beat the player's best."),
        Field("keys", "boolean", KEYS_PLAY),
        Field("at", "integer", "When (Unix time).")]),
    "BackupFacts": Shape("The backups, as the status page counts them.", [
        Field("newest", "string", "The newest backup made here (uploaded ones do not count).", nullable=True),
        Field("newest_at", "integer", "When it was made (Unix time).", nullable=True),
        Field("daily", "boolean", "True while the daily backup is on."),
        Field("daily_failure", "string", "Why the last look could not make the daily backup.", nullable=True)]),
    "AppFacts": Shape("The app on offer, as the status page has it.", [
        Field("on_offer", "Build", "The build the site offers.", nullable=True),
        Field("build_error", "string", "Why the last build for this address failed; null without a client to build from "
              "(the builder's try at a new server's first start is the setup's next step, not a failure).", nullable=True),
        Field("other_address", "boolean", "True when the app on offer is for another address."),
        Field("client", "boolean", "True when there is a client to build from (the game's Android app, which the setup's "
              "first step imports).")]),
    "Disk": Shape("The data disk.", [
        Field("total", "integer", "Its size (bytes)."),
        Field("used", "integer", "In use (bytes)."),
        Field("free", "integer", "Free (bytes)."),
        Field("parts", "DiskParts", "What takes it.")]),
    "DiskParts": Shape("What takes the data disk (bytes), counted at most every minute: OpenDMTQ's parts, each folder as it is on "
                       "this disk, a file linked twice once; then what is not OpenDMTQ's, and what is free.", [
        Field("recordings", "integer", "Recordings."),
        Field("backups", "integer", "Backups."),
        Field("builds", "integer", "The apps for players and what the builder keeps to make them: the installer for Windows, the runtime "
              "for newer phones, the signing key (data/apk, but the game's client)."),
        Field("songs", "integer", "Added songs."),
        Field("database", "integer", "The database."),
        Field("game", "integer", "The game's files brought in: the client data, the song data and the client (data/content, data/apk/base)."),
        Field("rest", "integer", "The rest of what OpenDMTQ keeps: logs, settings, the site's copies of the jackets, broadcasts on their way."),
        Field("other", "integer", "Everything else on the disk."),
        Field("free", "integer", "Free.")]),
    "Attention": Shape("A thing to look at.", [
        Field("level", "string", "How much it matters.", enum=["warn", "bad"]),
        Field("text", "string", "What it is, in words."),
        Field("link", "string", "The admin page that deals with it, or backup-now: POST /backups makes one, or lost-ok: "
                                "DELETE /status/database-lost takes a lost database as it is.")]),
    "Activity": Shape("What the status page's charts draw.", [
        Field("days", "[DayCount]", "Plays on each of the last 30 days, oldest first, on this server's clock."),
        Field("hours", "[[integer]]", "Plays by weekday (Monday first) and hour (0 to 23), over the last 4 weeks."),
        Field("players", "[PlayerCount]", "Who played most over the last 30 days."),
        Field("songs", "[SongCount]", "The most played songs over the last 30 days."),
        Field("grades", "[GradeCount]", "Best records by grade, S first.")]),
    "DayCount": Shape("A day's plays.", [Field("day", "string", "The day (YYYY-MM-DD)."), Field("plays", "integer", "Plays.")]),
    "PlayerCount": Shape("A player's plays.", [Field("player", "integer", "The player's number."),
                                               Field("name", "string", "The player's name."), Field("plays", "integer", "Plays.")]),
    "SongCount": Shape("A song's plays.", [Field("title", "string", "The song's title."), Field("plays", "integer", "Plays, every chart of it together.")]),
    "GradeCount": Shape("Records at a grade.", [Field("grade", "string", "The grade."), Field("records", "integer", "Best records at it.")]),
    "GradePlays": Shape("Plays at a grade.", [Field("grade", "string", "The grade."), Field("plays", "integer", "Plays at it.")]),
    "Machine": Shape("The machine the server runs on.", [
        Field("cores", "integer", "Processors."),
        Field("uptime", "integer", "Seconds since it started.", nullable=True),
        Field("cpu", "number", "Processor use now (percent), null while measuring.", nullable=True),
        Field("cpu_wait", "number", "The part of it waiting for the disk (percent).", nullable=True),
        Field("memory", "Amount", "Memory (bytes).", nullable=True),
        Field("swap", "Amount", "Swap (bytes).", nullable=True),
        Field("disk", "DiskSize", "The data disk (bytes)."),
        Field("load", "[number]", "The load over 1, 5 and 15 minutes.", nullable=True),
        Field("since", "integer", "Since when the points are kept (Unix time)."),
        Field("points", "[MachinePoint]", "The last day, a point every five minutes.")]),
    "Amount": Shape("An amount and how much of it is in use.", [Field("total", "integer", "All of it."), Field("used", "integer", "In use.")]),
    "DiskSize": Shape("A disk's size.", [Field("total", "integer", "Its size."), Field("used", "integer", "In use."), Field("free", "integer", "Free.")]),
    "MachinePoint": Shape("Five minutes of the machine.", [
        Field("at", "integer", "When (Unix time)."),
        Field("cpu", "number", "Average processor use (percent)."),
        Field("peak", "number", "Highest processor use (percent)."),
        Field("wait", "number", "Waiting for the disk (percent)."),
        Field("mem", "number", "Memory in use (percent).", nullable=True),
        Field("game", "string", "How the game server answered; null while it waited for the game's files (a server being "
              "set up: nothing to keep yet).", nullable=True, enum=["ok", "warn", "bad"])]),
    # The App page, and what a delete answers anywhere.
    "AppOnOffer": Shape("The app players get.", [
        Field("name", "string", "The app's name on phones: TECHNIKA Q (<server name>)."),
        Field("address", "string", "The address it should be built for: this server's."),
        Field("on_offer", "Build", "The build the site offers.", nullable=True),
        Field("state", "string", "What can be said of it: right for this server, a rebuild that failed, or for another address.",
              nullable=True, enum=["fits", "rebuild_failed", "other_address"]),
        Field("says", "string", "The same in words.", nullable=True),
        Field("build_error", "string", "Why the last build for this address failed.", nullable=True),
        Field("icon", "boolean", "True when its icon is kept (GET /app/icon)."),
        Field("windows", "WindowsInstaller", "The installer for Windows (the PC client) that the site offers computers "
              "(GET /app/windows); null on a server without it.", nullable=True),
        Field("building", "Job", "A build running now.", nullable=True)]),
    "WindowsInstaller": Shape("The installer for Windows (the PC client) as the builder keeps it, before the server's address "
                              "goes on its end as it is handed out.", [
        Field("file", "string", "Its file name as kept: OpenDMTQ-Setup.exe."),
        Field("size", "integer", "Its size as kept (bytes); handed out, it is longer by the server's address."),
        Field("sha256", "string", "Its SHA-256 as kept."),
        Field("version", "string", "The OpenDMTQ version it is from; null for a copy put on the server by hand.", nullable=True),
        Field("copied_at", "string", "When the builder put it beside the app (YYYY-MM-DDTHH:MM:SS).")]),
    "PcClientUpdates": Shape("The PC client's updates the site hands to the launchers that play on this server, at /updates/ on "
                             "its one port, as the builder keeps them: those of the installer's version, checked against the "
                             "OpenDMTQ project's signature.", [
        Field("version", "string", "The version they update to; null when the site hands out none (the launchers then look "
              "at GitHub's releases, up to this server's version).", nullable=True),
        Field("files", "[UpdateFile]", "Each file the site hands out: the update feed, the full package, the delta "
              "package, the release's checksums and their signature."),
        Field("full", "string", "The full package's file name.", nullable=True),
        Field("delta", "string", "The delta package's file name; null when there is none.", nullable=True),
        Field("delta_from", "string", "The version the delta package starts from: a launcher of that version downloads it "
              "instead of the full package.", nullable=True),
        Field("signed_by", "string", "The public key (hex) whose signature the checksums carry.", nullable=True),
        Field("source", "string", "Where the builder took them from.", nullable=True,
              enum=["beside the code", "data/apk", "the release"]),
        Field("kept_at", "string", "When the builder put them there (YYYY-MM-DDTHH:MM:SS).", nullable=True),
        Field("refused", "[string]", "What the builder refused of a release, the installer or these updates, each said "
              "in a sentence: a file the OpenDMTQ project did not sign, or any other refusal with the builder's own words "
              "after what it was of. A fetch that only failed is not among them: what was handed out stays."),
        Field("installer_not_fetched", "InstallerNotFetched", "The installer's fetch that failed within the day while the "
              "site hands out none, as the App page says it; null otherwise.", nullable=True)]),
    "InstallerNotFetched": Shape("The installer for Windows that could not be fetched: the next app build after a day "
                                 "tries again by itself, and a build asked for now (POST /builds) tries at once.", [
        Field("at", "string", "When the fetch failed (YYYY-MM-DDTHH:MM:SS)."),
        Field("next", "string", "When an app build tries again by itself (YYYY-MM-DDTHH:MM:SS)."),
        Field("words", "string", "The App page's sentence for it.")]),
    "UpdateFile": Shape("One file of the PC client's updates.", [
        Field("file", "string", "Its name, as the release has it and /updates/ hands it out."),
        Field("size", "integer", "Its size (bytes)."),
        Field("sha256", "string", "Its SHA-256.")]),
    "Build": Shape("A build of the app.", [
        Field("file", "string", "Its file name."),
        Field("address", "string", "The address it is built for."),
        Field("built_at", "string", "When it was built, as its manifest says (YYYY-MM-DDTHH:MM:SS)."),
        Field("size", "integer", "Its size (bytes)."),
        Field("sha256", "string", "Its SHA-256, as its manifest says (empty for an older build)."),
        Field("runtime", "string", "The version of the arm32 runtime inside, for phones without 32-bit support.", nullable=True),
        Field("label", "string", "The app's name on phones.", nullable=True),
        Field("on_offer", "boolean", "True for the one the site offers."),
        Field("made_at", "integer", "When the file was written (Unix time).")]),
    "BuildList": Shape("The builds.", [Field("items", "[Build]", "Every build, newest first.")]),
    "BuildAnswer": Shape("A build.", [Field("build", "Build", "The build.")]),
    "Pruned": Shape("What a prune removed.", [Field("deleted", "integer", "Builds deleted."), Field("freed", "integer", "Bytes freed.")]),
    "Deleted": Shape("What was deleted.", [Field("deleted", "string", "Its name or id.")]),
    "Invite": Shape("Where players get the app.", [
        Field("url", "string", "The download page by the address all phones use."),
        Field("qr", "boolean", "True when its QR code is there (GET /invite/qr).")]),
    # The Songs page and the Notices page's maintenance card.
    "Song": Shape("A song on the Songs page.", [
        Field("id", "integer", "Its id."),
        Field("name", "string", "Its key in the song data."),
        Field("title", "string", "Its title."),
        Field("artist", "string", "Its artist."),
        Field("charts", "integer", "Its charts."),
        Field("hidden", "boolean", "True when it is hidden from the game's song list and the site."),
        Field("source", "string", "Where it came from: imported with the song data, or added as a song package.", enum=["imported", "added"]),
        Field("plays", "integer", "Plays over the last 30 days, every chart together."),
        Field("last_played", "integer", "When it was last played (Unix time).", nullable=True)]),
    "SongList": Shape("The Songs page's list.", [
        Field("items", "[Song]", "Every song, imported ones first."),
        Field("client_data", "boolean", "True when the client data is there: without it the game cannot start."),
        Field("tile_failures", "[string]", "Why songs have no picture on their tile in the game's song list.")]),
    "SongAnswer": Shape("A song.", [Field("song", "Song", "The song.")]),
    "SongHidden": Shape("A song hidden or shown.", [
        Field("id", "integer", "Its id."), Field("title", "string", "Its title (its id when it is not listed)."),
        Field("hidden", "boolean", "True when it is hidden now.")]),
    "Notice": Shape("The in-game maintenance notice.", [
        Field("on", "boolean", "True while it is on: players see it and cannot start the game."),
        Field("message", "string", "What it says (empty: the usual words)."),
        Field("change", "integer", "The number of its last change (turned on, a new message, ended), higher with each one; 0 before the "
              "first. The game's notice page is asked for under it, and players in the game are told of each change once."),
        Field("changed_at", "integer", "When that change was made (Unix time); null before the first.", nullable=True)]),
    # The Notices page's notice on the site (notice.py).
    "SiteNotice": Shape("The notice on the site: one line at the top of every page of the players' site, for everyone signed in.", [
        Field("text", "string", "What it says; empty when there is none."),
        Field("shown", "boolean", "True while it is up: there is one, and its end has not come."),
        Field("until", "integer", "When it ends by itself (Unix time); null for no end.", nullable=True),
        Field("set_at", "integer", "When it was set (Unix time); null when there is none.", nullable=True),
        Field("by", "string", "Who set it: the admin, or through the API the admin whose token it was.", nullable=True)]),
    # The Notices page's Discord and Slack (webhooks.py).
    "Webhook": Shape("A chat the server sends messages to, through its webhook.", [
        Field("id", "integer", "Its id."),
        Field("address", "string", "Its address masked: the host and the path, the secret at the path's end as dots and its last four "
              "characters. The whole address never leaves the server but for the chat."),
        Field("kind", "string", "The format its messages take, by its host: Discord's for Discord's hosts, Slack's for every other.",
              enum=["discord", "slack"]),
        Field("language", "string", "The language of its messages.", enum=["en", "ko"]),
        Field("events", "[string]", "What it hears of, in the card's order: live_on (a player starts broadcasting), live_off (their "
              "broadcast ends), chart_top (a new #1 on a song's chart, taken from another player), month_top (a new #1 of the month), "
              "quest_done (a player finishes a quest), song_opened (a locked song opens for a player), maint_on and maint_off (maintenance begins, ends)."),
        Field("made_by", "string", "Who added it."),
        Field("made_at", "integer", "When it was added (Unix time)."),
        Field("last_sent", "integer", "When its last message went through (Unix time).", nullable=True),
        Field("last_failure", "WebhookFailure", "Its last failure, while nothing went through since.", nullable=True),
        Field("waiting", "integer", "Its messages waiting to be sent (tried again after a failure, or queued just now)."),
        Field("given_up", "integer", "Its messages given up on, not sent within half an hour of what they tell.")]),
    "WebhookFailure": Shape("A message a chat did not take.", [
        Field("at", "integer", "When (Unix time)."),
        Field("code", "string", "What happened: gone (404: no such webhook), refused (401, 403: its address is wrong or no longer "
              "valid), bad (another 4xx: the message refused), limited (429: the chat asked to wait), server (5xx), timeout, "
              "unreachable, redirect (the address leads elsewhere), local (its name leads to the server itself or its network "
              "link's own address).",
              enum=["gone", "refused", "bad", "limited", "server", "timeout", "unreachable", "redirect", "local"]),
        Field("status", "integer", "The chat's HTTP status; null without an answer.", nullable=True),
        Field("message", "string", "The same in a sentence.")]),
    "WebhookList": Shape("The webhooks.", [Field("items", "[Webhook]", "Every one, the first added first.")]),
    "WebhookAnswer": Shape("A webhook.", [Field("webhook", "Webhook", "The webhook.")]),
    "WebhookTest": Shape("A test message sent.", [
        Field("sent", "boolean", "True when the chat took it."),
        Field("status", "integer", "The chat's HTTP status; null without an answer.", nullable=True),
        Field("code", "string", "When it did not go through, what happened, as a failure's code.", nullable=True),
        Field("message", "string", "How it went, in a sentence.")]),
    # The owner's password on the Server page (lifecycle.py).
    "PasswordChanged": Shape("The owner's password changed.", [
        Field("changed", "boolean", "True: the new password works from now on, for the admin pages and the players' site alike."),
        Field("user", "string", "The owner's ID (ADMIN_USER), which signs in with it.")]),
    "Stopping": Shape("A stop asked for.", [Field("stopping", "boolean", "True: the server stops within a few seconds, these pages and the API with it.")]),
    # The Server page.
    "ServerState": Shape("The server as the Server page shows it.", [
        Field("install", "string", "How it is installed.", enum=["windows", "host", "docker", "kubernetes"]),
        Field("address", "string", "Its one address: the players' site, with the admin pages under /opendmtq/admin/ and this API under /opendmtq/api/."),
        Field("version", "string", "Its version.", nullable=True),
        Field("started", "integer", "When the admin service started, with the server (Unix time).", nullable=True),
        Field("runs_itself", "boolean", "True where this API can stop, restart and uninstall the server (a host install, the Windows bundle)."),
        Field("commands", "{string}", "Where it cannot: the command for each action, on the server PC or the cluster. With Docker Compose stop, restart, repair, delete_data, uninstall, port and name; on Kubernetes stop, restart, delete_data, uninstall, port and name; on a host install, which does each through this API, none, or the install's own command for what this API cannot do when its pages were started without the install's run folder or .env."),
        Field("port", "integer", "Its one port, its own: the game, the players' site, the admin pages and this API, the port POST /server/port moves."),
        Field("public_port", "integer", "The port in its address, the one the phones' app calls: the same as port, or another that is forwarded to port (a router's)."),
        Field("name", "string", "Its name in the app's title, TECHNIKA Q (name) on phones (SERVER_NAME): \"\" while it has none, its address naming the app then."),
        Field("app_name", "string", "The app's name on phones now: TECHNIKA Q and the name, or the address while there is none."),
        Field("next_name", "string", "The name it takes at its next start (POST /server/name), when another than now: \"\" for none; null otherwise.", nullable=True),
        Field("next_address", "string", "The address it moves to at its next start (http://host:port/), when it was moved (POST /server/port); null otherwise.", nullable=True),
        Field("next_port", "integer", "Its own port from its next start, when another than now (POST /server/port), also where its address stays (a router's own port in it); null otherwise.", nullable=True),
        Field("moved_from", "integer", "The port it left at its first start with this version: 80, for a server set up on it before 0.11.0 without its owner choosing it, which moved to the port its admin pages had; null for one that never moved.", nullable=True),
        Field("move_off_80", "MoveOff80", "The notice of that move while it is open, as the Server page and the Status page show it: until POST /server/moved-80/close or a month after the move; null otherwise.", nullable=True),
        Field("moved", "Moved", "Its last move to another address, which the site's download page tells players of for a month: null otherwise.", nullable=True),
        Field("removes", "[string]", "What Uninstall removes on this install, as the Server page lists it: of folder, firewall, startup, service, link, containers, images, clone and release."),
        Field("data", "[DataPart]", "The server's data, part by part.")]),
    "MoveOff80": Shape("The notice of a move off port 80, open.", [
        Field("from", "integer", "The port it left: 80."),
        Field("to", "integer", "The port it took."),
        Field("address", "string", "Its address since (http://host:port/)."),
        Field("address_stays", "boolean", "True when the address stayed as it was: a router's own port in it, which goes on to the new port."),
        Field("router", "RouterForward", "For an address the internet reaches through a router, the forward to set there; null on a local network address.", nullable=True),
        Field("words", "string", "What the Server page says of it.")]),
    "RouterForward": Shape("A forward the router makes to the server.", [
        Field("public", "integer", "The port phones call on the router."),
        Field("to", "integer", "The server's own port it goes to."),
        Field("was", "integer", "The server's port it went to until then.")]),
    "Closed": Shape("A notice closed.", [Field("closed", "boolean", "True: it no longer shows on the Server page and the Status page.")]),
    "Moved": Shape("A move of the server to another address.", [
        Field("from", "string", "The address it served before (host:port)."),
        Field("to", "string", "The address it serves now (host:port)."),
        Field("at", "integer", "When its first start there noted it (Unix time).")]),
    "DataPart": Shape("One part of the server's data.", [
        Field("part", "string", "Which part.", enum=["database", "recordings", "songs", "apps", "backups", "logs", "game"]),
        Field("bytes", "integer", "How much it holds."),
        Field("can_delete", "boolean", "True when this API can delete it here (with Docker Compose the game files are the command line's)."),
        Field("command", "string", "Where this API cannot delete it, the command that does on the server PC, with the part's name; \"\" where it can.")]),
    "DataParts": Shape("The server's data.", [Field("items", "[DataPart]", "Every part, in the Server page's order.")]),
    "Renamed": Shape("The server's name in the app's title, from its next start.", [
        Field("name", "string", "The new name: \"\" for none, its address naming the app then."),
        Field("app_name", "string", "The app's name on phones from the next start, when the app is built again with it."),
        Field("from_next_start", "boolean", "True: the server takes it at its next start, and builds the app again with it then. False: the name was the one it runs with, and the change that waited for the next start is taken back.")]),
    "PortMoved": Shape("A move to another port, from the server's next start.", [
        Field("port", "integer", "The new port."),
        Field("address", "string", "The server's address from its next start: the players' site, with the admin pages and this API under it."),
        Field("from_next_start", "boolean", "True: the server answers there from its next start. False: the port was the one it serves, and the move that waited for the next start is taken back."),
        Field("new_app", "boolean", "True when its address moves with the port, and the app is built again for it at the next start (phones install it); false where the address stays (a router's own port in it) and phones keep the app they have."),
        Field("router", "RouterForward", "For an address the internet reaches through a router, the forward to set there from the next start; null on a local network address, and for a move taken back.", nullable=True),
        Field("sign_in_addresses", "[SignInAddress]", "The sign-in services that know this server by another address, each with the redirect address to register there; none for a server without them.")]),
    "SignInAddress": Shape("What another address of the server asks of a sign-in service.", [
        Field("name", "string", "The service's name."),
        Field("return_url", "string", "The redirect address to register with the client there: people can sign in with it again then."),
        Field("says", "string", "Why the service takes no such address (one that is not https, or no name on the internet); empty where it does.")]),
    "ServerRestarting": Shape("A restart asked for.", [Field("restarting", "boolean", "True: every part stops and starts again within seconds, this API with it."),
        Field("instance", "string", "This run's: GET /status gives another once the new one answers.")]),
    "Uninstalling": Shape("An uninstall asked for.", [
        Field("uninstalling", "boolean", "True: the server stops, then its program removes itself."),
        Field("keep_data", "boolean", "True when the data folder and .env stay.")]),
    # The Server page's Settings card (admin/settings.py, database_card.py, cache_card.py, https_card.py).
    "SettingList": Shape("Every server setting.", [
        Field("settings", "[Setting]", "In the registry's order (server/schema/settings.json).")]),
    "Setting": Shape("A server setting, its value and where it comes from.", [
        Field("key", "string", "Its name, as .env and the environment write it."),
        Field("kind", "string", "connection: read at a part's start; behaviour: read as the server runs.",
              enum=["connection", "behaviour"]),
        Field("value", "string", "Its value now; a secret's is \"set\" or \"\" (never itself); an address without its password."),
        Field("source", "string", "Where the value comes from: the process's environment (env), .env (env_file), the Helm "
              "chart's values (helm), these pages (db, behaviour settings only), or nothing (default).",
              enum=["env", "env_file", "helm", "db", "default"]),
        Field("default", "string", "Its value when nothing sets it."),
        Field("choices", "[string]", "The values it takes, where it is one of a few.", nullable=True),
        Field("change", "string", "What a change needs: nothing, a reload of the parts that read it, or a restart.",
              enum=["nothing", "reload", "restart"]),
        Field("parts", "[string]", "The parts that read it."),
        Field("may_change", "boolean", "True where this API changes it: a behaviour setting nothing outside these pages "
              "sets (PUT /settings/{name}); a connection setting on a host install or the Windows bundle (its own route).")]),
    "SettingChanged": Shape("A behaviour setting kept by these pages, or back to its default.", [
        Field("key", "string", "Its name."), Field("value", "string", "Its value now."),
        Field("source", "string", "db: kept by these pages; default: nothing sets it now.", enum=["db", "default"])]),
    "Database": Shape("The server's database, as the Database tile shows it. Never a password or a key's password: only "
                      "where each comes from.", [
        Field("dialect", "string", "Which kind.", enum=["sqlite", "mysql", "mariadb", "pgsql", ""]),
        Field("shown", "string", "Where it is, as the tile shows it: the SQLite file, or the address without its password "
              "(postgres://opendmtq@192.168.1.20:5432/opendmtq)."),
        Field("path", "string", "SQLite: its file; \"\" otherwise.", nullable=True),
        Field("host", "string", "Its server's address.", nullable=True),
        Field("port", "integer", "Its server's port.", nullable=True),
        Field("name", "string", "The database's name on its server.", nullable=True),
        Field("user", "string", "The account the server signs in with.", nullable=True),
        Field("tls", "string", "Its encryption: prefer (when the server offers it, its certificate not checked), off, on (its "
              "certificate not checked), verify (checked against the authority or the system's, and its name).",
              enum=["prefer", "off", "on", "verify"], nullable=True),
        Field("ca", "string", "The authority's certificate its certificate is checked against (a path), \"\" for the system's.",
              nullable=True),
        Field("cert", "string", "The client certificate the server signs in with (a path), \"\" for none.", nullable=True),
        Field("key", "string", "That certificate's key (a path), \"\" for none.", nullable=True),
        Field("password_from", "string", "Where its password comes from: file (DATABASE_PASSWORD_FILE), env "
              "(DATABASE_PASSWORD), url (in the address), \"\" for none.", nullable=True),
        Field("key_password_from", "string", "Where the key's password comes from: file, env, \"\" for none.", nullable=True),
        Field("persistent", "boolean", "True when each of the game server's processes keeps one connection.", nullable=True),
        Field("timeouts", "[integer]", "Its time limits in seconds: connecting, waiting for a lock, a query (0: none).",
              nullable=True),
        Field("state", "string", "ok; preparing (behind this release's schema: the migrations prepare it); newer (a newer "
              "release prepared it); read_only (it takes no writes: scores are not saved); down (it cannot be reached).",
              enum=["ok", "preparing", "newer", "read_only", "down"]),
        Field("why", "string", "Why it cannot be reached (refused, name, timeout, login, login_cert, no_database, "
              "no_access, privileges, certificate, tls_needed, no_tls, no_schema, ca, client_cert, client_cert_refused, "
              "client_cert_needed, driver, old, other), else null.", nullable=True),
        Field("why_words", "string", "The same, as the tile says it.", nullable=True),
        Field("version", "string", "Its server's version.", nullable=True),
        Field("schema", "integer", "The schema's version it is at.", nullable=True),
        Field("code_schema", "integer", "The schema's version this release needs.", nullable=True),
        Field("size", "integer", "Its size in bytes.", nullable=True),
        Field("plays", "integer", "The plays it holds.", nullable=True),
        Field("players", "integer", "The players it holds.", nullable=True),
        Field("source", "string", "Where DATABASE_URL comes from (as Setting's source).", enum=["env", "env_file", "helm", "default"]),
        Field("may_change", "boolean", "True where this API changes it (PUT /server/database, POST /server/database/move): a "
              "host install and the Windows bundle, unless the environment sets it.")]),
    "DatabaseTest": Shape("A database's test.", [
        Field("ok", "boolean", "True when it answered (and, for another database, could take this server's data)."),
        Field("why", "string", "Why not (Database's why, and for another database also privileges, public, read_only, "
              "other_data, newer, old, in_use: another OpenDMTQ server is running on it), else null.", nullable=True),
        Field("message", "string", "What the Database tile says of it."),
        Field("ms", "integer", "How long it took to answer.", nullable=True),
        Field("dialect", "string", "Which kind it is.", nullable=True),
        Field("version", "string", "Its server's version.", nullable=True),
        Field("size", "integer", "Its size in bytes.", nullable=True),
        Field("has_data", "boolean", "For another database: true when it holds another OpenDMTQ server's data (its "
              "players, plays, accounts or webhooks; a move replaces it only with replace, after a backup of it, or a server "
              "with nothing of its own uses it with use_data). False for an earlier copy of this server's own data, which a "
              "move replaces without asking.", nullable=True)]),
    "SettingApplied": Shape("A change applied: the server restarts with it.", [
        Field("message", "string", "What the Settings card says of it."),
        Field("restarting", "boolean", "True: every part stops and starts again within seconds, this API with it.")]),
    "Cache": Shape("The server's cache, as the Cache tile shows it. Never a password.", [
        Field("kind", "string", "none, or redis (a Redis-protocol store: Valkey, Redis).", enum=["none", "redis"], nullable=True),
        Field("shown", "string", "Where it is, without its password (rediss://opendmtq@192.168.1.30:6379/0).", nullable=True),
        Field("host", "string", "Its address.", nullable=True),
        Field("port", "integer", "Its port.", nullable=True),
        Field("db", "integer", "Its database number.", nullable=True),
        Field("user", "string", "Its ACL user, \"\" for none.", nullable=True),
        Field("prefix", "string", "This server's key prefix.", nullable=True),
        Field("tls", "string", "Its encryption: off, on (its certificate not checked), verify.", enum=["off", "on", "verify"],
              nullable=True),
        Field("ca", "string", "The authority's certificate (a path), \"\" for the system's.", nullable=True),
        Field("cert", "string", "The client certificate (a path), \"\" for none.", nullable=True),
        Field("key", "string", "Its key (a path), \"\" for none.", nullable=True),
        Field("password_from", "string", "Where its password comes from: file, env, url, \"\" for none.", nullable=True),
        Field("state", "string", "none (no cache: every replica works out its own), ok, or down (the server works without it).",
              enum=["none", "ok", "down"]),
        Field("why", "string", "Why it cannot be reached (refused, name, timeout, certificate, client_cert, "
              "client_cert_refused, tls, login, permission, busy, full, read_only, redis, other), else null.", nullable=True),
        Field("why_words", "string", "The same, as the tile says it.", nullable=True),
        Field("server", "string", "valkey or redis.", nullable=True),
        Field("version", "string", "Its version.", nullable=True),
        Field("memory", "integer", "The memory it uses (bytes).", nullable=True),
        Field("max_memory", "integer", "The most it may use (bytes), 0 for no limit.", nullable=True),
        Field("keys", "integer", "Its keys under this server's prefix.", nullable=True),
        Field("hits_last_hour", "CacheLooks", "Its looks over the last hour, where the worker counts them in this service.",
              nullable=True),
        Field("source", "string", "Where CACHE_URL comes from (as Setting's source).", enum=["env", "env_file", "helm", "default"]),
        Field("may_change", "boolean", "True where this API changes it (PUT and DELETE /server/cache).")]),
    "CacheLooks": Shape("The cache's looks over the last hour.", [
        Field("rate", "number", "The share found in it, in percent.", nullable=True),
        Field("looks", "integer", "How many looks.")]),
    "CacheTest": Shape("A cache's test.", [
        Field("ok", "boolean", "True when it answered and took a key of this server's."),
        Field("why", "string", "Why not (Cache's why), else null.", nullable=True),
        Field("message", "string", "What the Cache tile says of it."),
        Field("ms", "number", "How long it took.", nullable=True),
        Field("server", "string", "valkey or redis.", nullable=True),
        Field("version", "string", "Its version.", nullable=True)]),
    "CacheEmptied": Shape("The cache emptied.", [Field("message", "string", "What the Cache tile says of it: the keys that went.")]),
    "Https": Shape("The certificate the server answers HTTPS with, as the edge says it uses it.", [
        Field("state", "string", "own (the server's own authority), owner (a certificate of the owner's, checked before use), "
              "plain (no certificate the edge can use: plain HTTP), none (before the first ./opendmtq up: no certificate yet), "
              "host (a host install or the Windows bundle: plain HTTP), helm (the chart's router.tls).",
              enum=["own", "owner", "plain", "none", "host", "helm"]),
        Field("certificate", "Certificate", "The certificate (the owner's) or the authority (the server's own) in use.", nullable=True),
        Field("authority", "string", "What /ca.crt hands out: own, owner (the owner's authority), public (nothing: a public "
              "authority signed it).", enum=["own", "owner", "public"], nullable=True),
        Field("commands", "[string]", "The commands that change it, on the server PC or the cluster.")]),
    "Certificate": Shape("A certificate.", [
        Field("subject", "string", "Its subject (CN=..., O=...)."),
        Field("issuer", "string", "Who signed it.", nullable=True),
        Field("names", "[string]", "The names and addresses it covers, as a person reads them (play.example.org, "
              "192.168.1.10; no DNS: or IP Address: before them).", nullable=True),
        Field("fingerprint", "string", "Its SHA-256 fingerprint (AB:CD:...)."),
        Field("begins", "integer", "When it begins (Unix time).", nullable=True),
        Field("ends", "integer", "When it ends (Unix time).", nullable=True),
        Field("authority", "string", "A checked certificate's: owner (it ends at the owner's authority) or public.",
              enum=["owner", "public"], optional=True)]),
    "HttpsCheck": Shape("A certificate of the owner's, checked as the server's HTTPS takes one.", [
        Field("ok", "boolean", "True when the server's HTTPS can use it."),
        Field("why", "string", "Why not: not_certificate, no_key, key_encrypted, key_mismatch, not_yet, expired, names, chain, "
              "no_openssl, no_php (this PC has no PHP command line or no server/edge/check.php), other; else null.",
              nullable=True),
        Field("message", "string", "What the HTTPS tile says of it."),
        Field("certificate", "Certificate", "What it is, when it can be used.", nullable=True)]),
    # The Players page.
    "Player": Shape("A player on the Players page.", [
        Field("id", "integer", "Their number."),
        Field("name", "string", "Their name as the pages show it (Player <n> until one is set)."),
        Field("nickname", "string", "Their name as they set it (empty until then)."),
        Field("charts", "integer", "Charts they hold a record on."),
        Field("total", "integer", "Their best scores summed."),
        Field("last_played", "integer", "When they last played (Unix time).", nullable=True),
        Field("plays_30_days", "integer", "Plays over the last 30 days."),
        Field("days", "[integer]", "Plays on each of the last 14 days, oldest first."),
        Field("phones", "integer", "Phones they have played on."),
        Field("broadcast", "string", "Their broadcast: off, switched on and waiting for video, on air, or switched on and held while "
              "broadcasts are off for the server.", enum=["off", "waiting", "on_air", "held"]),
        Field("switch", "boolean", "Their own switch (POST or DELETE /players/{player}/live). A player is on air only while it and the "
              "server's (GET /broadcasts, on) are both on; while the server's is off, theirs is kept for then."),
        Field("seen", "string", "Who the number belongs to now: send it as ?seen= with a change.")]),
    "PlayerList": Shape("The players.", [Field("items", "[Player]", "Every player, by number.")]),
    "PlayerAnswer": Shape("A player.", [Field("player", "Player", "The player.")]),
    "PlayerReset": Shape("A player's records reset.", [
        Field("player", "Player", "The player now."), Field("backup", "string", "The backup made first.")]),
    "PlayerDeleted": Shape("A player deleted.", [
        Field("deleted", "integer", "Their number."), Field("backup", "string", "The backup made first.")]),
    # A player's game state (game.py): what the game keeps of them besides their scores.
    "PlayerGame": Shape("A player's game state: the currencies and the level the game's top bar shows, their items, a ban.", [
        Field("player", "integer", "Their number."),
        Field("name", "string", "Their name as the pages show it."),
        Field("mpoint", "integer", "Their MAX POINT, 0 to 99,999,999."),
        Field("qpoint", "integer", "Their Q POINT, 0 to 99,999,999."),
        Field("shown_mpoint", "integer", "The MAX POINT the game is told: 99,999,999 while their currency is unlimited, else mpoint."),
        Field("shown_qpoint", "integer", "The Q POINT the game is told, likewise."),
        Field("unlimited", "boolean", "True while their currency is unlimited: their own switch or the server's (GET /game)."),
        Field("own_unlimited", "boolean", "Their own switch (POST or DELETE /players/{player}/game/unlimited)."),
        Field("level", "integer", "Their level, 1 to 99, worked out of their experience by the game's own table."),
        Field("exp", "integer", "Their experience, 0 to 130,408 (level 99's start)."),
        Field("level_start", "integer", "The experience their level starts at."),
        Field("level_next", "integer", "The experience the next level starts at; null at the top.", nullable=True),
        Field("kept", "boolean", "False while the server keeps nothing of theirs yet: they have what a new player starts with."),
        Field("items", "[GameItem]", "The items a player equips, kind by kind, each with whether they have it."),
        Field("ban", "Ban", "Their ban while it lasts.", nullable=True),
        Field("purchases", "[Purchase]", "What they bought in the game, newest first (20 at most)."),
        Field("seen", "string", "Who the number belongs to now: send it as ?seen= with a change.")]),
    "GameItem": Shape("An item a player equips.", [
        Field("id", "integer", "Its id."),
        Field("kind", "string", "C a character, F an add-on, N a note, K a skin: the four places on the game's top bar.", enum=["C", "F", "N", "K"]),
        Field("name", "string", "Its name, as the client's tables give it."),
        Field("owned", "boolean", "True when the player has it."),
        Field("how", "string", "How they have it: everyone (every player has it), bought, given; empty when they have not.",
              enum=["everyone", "bought", "given", ""])]),
    "Ban": Shape("A ban.", [
        Field("reason", "string", "The owner's reason, which the game shows the player."),
        Field("since", "integer", "When it began (Unix time)."),
        Field("until", "integer", "When it ends (Unix time); null until it is lifted.", nullable=True),
        Field("by", "string", "Who made it: the admin, or the admin and their token's name.")]),
    "Purchase": Shape("A purchase in the game.", [
        Field("at", "integer", "When (Unix time)."),
        Field("product", "integer", "The shop's product."),
        Field("item", "integer", "The item it gave (a pack of MAX POINT its own id)."),
        Field("name", "string", "The item's name."),
        Field("currency", "string", "What its price is in.", enum=["max", "q", "free"]),
        Field("price", "integer", "Its price."),
        Field("paid", "integer", "What was taken: 0 while the player's currency was unlimited.")]),
    "PlayerGameAnswer": Shape("A player's game state.", [Field("game", "PlayerGame", "The player's game state now.")]),
    "PlayerGameReset": Shape("A player's game state reset.", [
        Field("game", "PlayerGame", "The player's game state now."), Field("backup", "string", "The backup made first.")]),
    "BannedPlayer": Shape("A banned player.", [
        Field("id", "integer", "Their number."), Field("name", "string", "Their name."),
        Field("reason", "string", "The owner's reason."), Field("since", "integer", "When the ban began (Unix time)."),
        Field("until", "integer", "When it ends (Unix time); null until it is lifted.", nullable=True),
        Field("by", "string", "Who made it."), Field("seen", "string", "Who the number belongs to now: send it as ?seen= with a change.")]),
    "BanList": Shape("The bans that last.", [Field("items", "[BannedPlayer]", "Every banned player, the newest ban first.")]),
    "GameSettings": Shape("The server's game settings.", [
        Field("unlimited", "boolean", "True while every player's currency is unlimited, whatever their own switch says."),
        Field("start_mpoint", "integer", "The MAX POINT a new player starts with."),
        Field("start_qpoint", "integer", "The Q POINT a new player starts with."),
        Field("start_level", "integer", "The level a new player starts at.")]),
    # Locks, quests and mails (locks.py, quests.py, mails.py).
    "Words": Shape("A text in both languages. In a body one of the two may be left out: the other is then shown in both.", [
        Field("ko", "string", "In Korean.", optional=True), Field("en", "string", "In English.", optional=True)]),
    "Target": Shape("Something that can be locked.", [
        Field("kind", "string", "What it is.", enum=LOCK_KINDS), Field("id", "integer", "Its id: a song's, a chart's (the song list's pattern id), an item's.")]),
    "LockTarget": Shape("Something to lock or to unlock.", [
        Field("kind", "string", "What it is.", enum=LOCK_KINDS), Field("id", "integer", "Its id, as a Target has it."),
        Field("if_version", "string", "The version of the lock it had in the list, \"\" for none. When given, nothing is changed if it is another one by now (409 changed_meanwhile).", optional=True)]),
    "Opened": Shape("Something a quest opens, by a lock that asks for it or as its gift.", [
        Field("kind", "string", "What it is.", enum=LOCK_KINDS), Field("id", "integer", "Its id."), Field("name", "Words", "Its name."),
        Field("only", "boolean", "True when nothing else opens it: without the quest nobody could.")]),
    "LockRule": Shape("One thing that opens a lock.", [
        Field("type", "string", "level: the player's level is value; max, q: value is paid, once, in MAX POINT or Q POINT (a song alone); quest: the quest value is done; "
              "record: a best play is what the fields below ask; achievement: the achievement value is held; plays: value plays (of song, when given); "
              "date: the time is value; given: the player has it given, by a quest, a mail or by hand; nobody: it stays locked.",
              enum=["level", "max", "q", "quest", "record", "achievement", "plays", "date", "given", "nobody"]),
        Field("value", "value", "The number the type asks for; of a record the grade (E to S), the score or the accuracy in percent.", optional=True),
        Field("what", "string", "record: what the best play is. clear when left out.", enum=RECORD_WHAT, optional=True),
        Field("song", "integer", "record, plays: on this song alone.", optional=True),
        Field("line", "integer", "record: on charts of this LINE: 3 (2 LINE), 4 (3 LINE), 5 (4 LINE).", optional=True),
        Field("signature", "integer", "record: on charts of this difficulty: 0 (EASY), 1 (NORMAL), 2 (HARD), 3 (EXPERT).", optional=True),
        Field("stars", "integer", "record: on charts of at least so many stars, 1 to 10.", optional=True),
        Field("count", "integer", "record: on so many different songs, 1 to 500 (1 when left out).", optional=True)]),
    "LockRules": Shape("What opens a lock, and when it holds.", [
        Field("mode", "string", "Whether any one of the rules opens it or all of them together.", enum=["any", "all"]),
        Field("rules", "[LockRule]", "The rules."), Field("keep_played", "boolean", "True when it stays open for those who have a record on it."),
        Field("from", "integer", "When the lock begins (Unix time); null: it has.", nullable=True), Field("until", "integer", "When it ends (Unix time); null: it stays.", nullable=True)]),
    "Lock": Shape("A lock on a song, a chart or an item.", [
        Field("kind", "string", "What is locked.", enum=LOCK_KINDS), Field("id", "integer", "Its id."),
        Field("name", "Words", "Its name; null for one the server no longer has.", nullable=True), Field("gone", "boolean", "True for one the server no longer has."),
        Field("quest_gone", "boolean", "True when a quest its rules ask for was deleted: it stays open for those who had done it, and opens for nobody else by that rule."),
        Field("song", "integer", "The song it is of; null for an item, and for a chart that is gone.", nullable=True),
        Field("mode", "string", "Whether any one of the rules opens it or all of them together.", enum=["any", "all"]),
        Field("rules", "[LockRule]", "The rules."), Field("keep_played", "boolean", "True when it stays open for those who have a record on it."),
        Field("from", "integer", "When the lock begins (Unix time); null: it has.", nullable=True), Field("until", "integer", "When it ends (Unix time); null: it stays.", nullable=True),
        Field("on", "boolean", "True while it holds, by from and until."),
        Field("short", "Words", "The word or two the game shows on a locked jacket."), Field("line", "Words", "What opens it, in a few words for a list."), Field("says", "Words", "What the game says of it as a player taps it."),
        Field("open", "integer", "For how many players it is open now."),
        Field("closed_for_good", "boolean", "True when nobody can open it any more: its rules ask for a quest that is off, over or deleted, or for a gift that no quest and no mail gives. "
              "False for one that is there to open for nobody."),
        Field("version", "string", "What tells it from what it was before a change, for if_version. Things locked together have the same."),
        Field("changed", "integer", "When it was last changed (Unix time)."), Field("by", "string", "Who changed it: the admin, or the admin and their token's name.")]),
    "LockList": Shape("What is locked.", [
        Field("items", "[Lock]", "Every lock."), Field("players", "integer", "How many players the server has."),
        Field("counts", "{integer}", "How many songs, charts and items are locked (song, chart, item)."),
        Field("version", "string", "The version of them all, for if_version where all of them are unlocked.")]),
    "LockPreview": Shape("A lock as it would be, with nothing kept.", [
        Field("line", "Words", "What opens it, in a few words for a list."), Field("says", "Words", "What the game would say of it."), Field("short", "Words", "What a locked jacket would show."),
        Field("open", "integer", "For how many players all of the targets would be open now."), Field("players", "integer", "How many players the server has."),
        Field("closed_for_good", "boolean", "True when nobody could open it as it stands: it waits for a gift that no quest and no mail gives, or for a quest that is off or over."),
        Field("lock", "LockRules", "The lock as it would be kept.")]),
    "Changed": Shape("How many things were changed.", [Field("changed", "integer", "How many.")]),
    "ChartPrice": Shape("What a play of a chart costs.", [
        Field("chart", "integer", "The chart's id."), Field("song", "integer", "The song's id."), Field("name", "Words", "The song's title, the LINE and the difficulty."),
        Field("price", "integer", "What a play costs; 0: nothing."), Field("currency", "string", "In what.", enum=["max", "q"]),
        Field("own", "boolean", "True when it was set here; false for the price the client's own table has.")]),
    "ChartPriceList": Shape("What plays cost.", [Field("items", "[ChartPrice]", "Every chart with a price, or with one set to nothing here.")]),
    "Choice": Shape("Something that can be picked.", [Field("id", "integer", "Its id."), Field("name", "Words", "Its name in the game.")]),
    "ChoiceItem": Shape("An item that can be picked.", [Field("id", "integer", "Its id."), Field("name", "Words", "Its name in the game."),
        Field("open", "boolean", "True when it is open to everybody: without a lock, now and later.")]),
    "ChoiceChart": Shape("A chart that can be picked.", [
        Field("id", "integer", "Its id."), Field("line", "integer", "Its LINE as a rule has it: 3 (2 LINE), 4 (3 LINE), 5 (4 LINE)."),
        Field("signature", "integer", "Its difficulty as a rule has it: 0 (EASY), 1 (NORMAL), 2 (HARD), 3 (EXPERT)."), Field("stars", "integer", "Its stars."),
        Field("open", "boolean", "True when it is open to everybody: without a lock on it and on its song, now and later.")]),
    "ChoiceSong": Shape("A song that can be picked.", [
        Field("id", "integer", "Its id."), Field("title", "string", "Its title."), Field("hidden", "boolean", "True when it is hidden from the game's song list: it can be locked, not asked for or given."),
        Field("open", "boolean", "True when it is open to everybody: without a lock, now and later. A gift of it gives nothing then."),
        Field("charts", "[ChoiceChart]", "Its charts.")]),
    "GameChoices": Shape("What can be locked, asked for and given.", [
        Field("songs", "[ChoiceSong]", "The songs, by title."), Field("items", "[ChoiceItem]", "The items a player equips."), Field("achievements", "[Choice]", "The achievements this server gives."),
        Field("seen_players", "integer", "How many players were in the game in the last 30 days."),
        Field("new_app_players", "integer", "How many of them with an app that shows locks' words, quests and mails.")]),
    "RuleLeft": Shape("A rule that does not hold for a player yet.", [
        Field("says", "Words", "The rule, and how far they are."), Field("have", "integer", "How far they are."), Field("need", "integer", "What it asks for.")]),
    "PlayerLock": Shape("A lock as it stands for one player.", [
        Field("kind", "string", "What is locked.", enum=LOCK_KINDS), Field("id", "integer", "Its id."),
        Field("name", "Words", "Its name; null for one the server no longer has.", nullable=True),
        Field("state", "string", "Whether it is open for them, or closed: locked.", enum=["open", "closed"]),
        Field("how", "string", "How it was settled: rule (its own rules hold), paid, quest, mail, hand (an admin), bought, given; null while its rules leave it locked.", nullable=True),
        Field("hand", "boolean", "True when an admin settled it for them."), Field("locked", "boolean", "True while there is a lock on it; false for something locked for them alone."),
        Field("says", "Words", "What the game says to them; null when it is open.", nullable=True),
        Field("left", "[RuleLeft]", "The rules that do not hold yet.")]),
    "PlayerLockList": Shape("The locks as they stand for one player.", [
        Field("player", "integer", "Their number."), Field("name", "string", "Their name as the pages show it."), Field("items", "[PlayerLock]", "Every lock, and what is locked for them alone.")]),
    "QuestGoal": Shape("One goal of a quest.", [
        Field("what", "string", "What each play must be: play (to its end or not), clear, grade (value: E to S), all_combo, perfect, score, accuracy (percent), combo. clear when left out.",
              enum=["play", "clear", "grade", "all_combo", "perfect", "score", "accuracy", "combo"], optional=True),
        Field("value", "value", "The grade, the score, the accuracy or the combo.", optional=True),
        Field("count", "integer", "How many plays, 1 to 1,000 (1 when left out).", optional=True),
        Field("different", "boolean", "True: each song counts once.", optional=True),
        Field("song", "integer", "On this song alone.", optional=True), Field("line", "integer", "On charts of this LINE: 3 (2 LINE), 4 (3 LINE), 5 (4 LINE).", optional=True),
        Field("signature", "integer", "On charts of this difficulty: 0 (EASY), 1 (NORMAL), 2 (HARD), 3 (EXPERT).", optional=True),
        Field("stars", "integer", "On charts of at least so many stars, 1 to 10.", optional=True),
        Field("says", "Words", "The goal as the game words it (an answer's; taken in a body and left aside).", optional=True)]),
    "Gift": Shape("What a quest or a mail gives.", [
        Field("type", "string", "MAX POINT, Q POINT, EXP, a song, a chart or an item.", enum=GIFT_TYPES),
        Field("value", "integer", "The amount, or the song's, chart's or item's id."),
        Field("name", "Words", "The gift in words (an answer's; taken in a body and left aside).", optional=True)]),
    "QuestWords": Shape("A quest's own words, where its owner wrote any.", [
        Field("name", "Words", "Its name, 40 letters at most.", optional=True), Field("text", "Words", "Its text, 300 letters at most.", optional=True)]),
    "PlayerName": Shape("A player a quest or a mail names.", [Field("id", "integer", "Their number."), Field("name", "string", "Their name as the pages show it."),
        Field("gone", "boolean", "True once the player was deleted.")]),
    "Quest": Shape("A quest.", [
        Field("id", "integer", "Its id."), Field("place", "string", "Where the QUEST screen has it.", enum=["weekly", "game", "level"]),
        Field("pos", "integer", "Where it stands in its place's line."), Field("set", "string", "The ready-made line it is of; null for one's own.", nullable=True),
        Field("on", "boolean", "Whether it is on."), Field("name", "Words", "Its name as the game shows it."), Field("text", "Words", "Its text; empty for the goals alone."),
        Field("words", "QuestWords", "What of these was written; the rest is made of its goals."),
        Field("goals", "[QuestGoal]", "Its goals: all of them are to be reached."), Field("gifts", "[Gift]", "What it gives."),
        Field("who", "string", "Whose it is: everybody's, of players who came after it was made, or of some by name.", enum=WHO),
        Field("players", "[PlayerName]", "The players of some."), Field("level", "integer", "level: the level it is the licence of.", nullable=True),
        Field("from", "integer", "It is there from then (Unix time).", nullable=True), Field("until", "integer", "It is there until then (Unix time).", nullable=True),
        Field("shown", "QuestShown", "What fits the game's own detail of it, over its goals."),
        Field("can", "boolean", "False while this server's songs cannot finish it: it stands aside and the next one is shown."),
        Field("done", "integer", "How many players have done it: in the round that is on, or once, where it is for good.", nullable=True),
        Field("opens", "[Opened]", "What it opens by the locks there are."),
        Field("version", "string", "What tells it from what it was before a change, for if_version.")]),
    "QuestShown": Shape("What the game's detail of a quest shows over its goals; the rest is on the site.", [
        Field("dates", "boolean", "The days of its round."), Field("text", "boolean", "Its text.")]),
    "QuestRound": Shape("A round: the time one quest stays.", [Field("from", "integer", "Its beginning (Unix time)."), Field("until", "integer", "Its end (Unix time).")]),
    "QuestPlace": Shape("A place of the QUEST screen and its line.", [
        Field("place", "string", "Which.", enum=["weekly", "game", "level"]), Field("name", "Words", "Its name."),
        Field("each", "string", "When the next quest comes: each day, each week, or as the one before is done.", enum=["day", "week", "done"]),
        Field("day", "integer", "week: from this day, 1 (Monday) to 7 (Sunday)."), Field("hour", "integer", "day, week: from this hour."),
        Field("round", "QuestRound", "The round that is on; null with done.", nullable=True),
        Field("now", "integer", "The id of the quest everybody has in it; null with none, and with done, where each player has their own.", nullable=True),
        Field("quests", "[Quest]", "Its quests, in their order."),
        Field("opens", "[Opened]", "What its quests open by the locks there are; only: nothing but quests of this place does."),
        Field("version", "string", "What tells its rule, and whether it is on, from what they were before a change, for if_version.")]),
    "QuestSet": Shape("A ready-made line of quests.", [
        Field("key", "string", "Its key."), Field("place", "string", "Where it goes.", enum=["weekly", "game", "level"]), Field("name", "Words", "Its name."),
        Field("each", "string", "When its next quest comes.", enum=["day", "week", "done"]), Field("n", "integer", "How many quests it has here."),
        Field("on", "boolean", "Whether it is on."), Field("first", "Words", "Its first quest's name; null with none.", nullable=True),
        Field("why", "string", "Why it cannot be on: level (no licence is above the level new players start at); null when it can.", nullable=True),
        Field("start_level", "integer", "The level new players start at.")]),
    "QuestList": Shape("The quests.", [
        Field("places", "[QuestPlace]", "The three places of the QUEST screen."), Field("sets", "[QuestSet]", "The ready-made lines."),
        Field("players", "integer", "How many players the server has.")]),
    "QuestAnswer": Shape("A quest.", [Field("quest", "Quest", "The quest.")]),
    "QuestRule": Shape("When a place's next quest comes.", [
        Field("each", "string", "Each day, each week, or as the one before is done.", enum=["day", "week", "done"]),
        Field("day", "integer", "week: from this day, 1 (Monday) to 7 (Sunday)."), Field("hour", "integer", "day, week: from this hour.")]),
    "QuestDone": Shape("A player who did a quest.", [
        Field("id", "integer", "Their number."), Field("name", "string", "Their name."),
        Field("round", "integer", "The round, as the day it began (20261201); null where it is for good.", nullable=True), Field("at", "integer", "When (Unix time).")]),
    "QuestDoneList": Shape("Who did a quest.", [Field("items", "[QuestDone]", "The newest first, 500 at most.")]),
    "PlayerQuestNow": Shape("A quest a player has now.", [
        Field("place", "string", "Where.", enum=["weekly", "game", "level"]), Field("quest", "integer", "Its id."), Field("name", "Words", "Its name."),
        Field("round", "integer", "The round; null where it is for good.", nullable=True),
        Field("counts", "[RuleLeft]", "Each goal, and how far they are."), Field("done", "integer", "When they did it (Unix time).", nullable=True)]),
    "PlayerQuestDone": Shape("A quest a player did.", [
        Field("quest", "integer", "Its id."), Field("name", "Words", "Its name; null for a deleted one.", nullable=True),
        Field("round", "integer", "The round; null where it is for good.", nullable=True), Field("at", "integer", "When (Unix time).")]),
    "PlayerQuests": Shape("A player's quests.", [
        Field("player", "integer", "Their number."), Field("name", "string", "Their name as the pages show it."),
        Field("now", "[PlayerQuestNow]", "What each place has for them."), Field("finished", "[PlayerQuestDone]", "What they did, the newest first, 200 at most.")]),
    "MailPicture": Shape("A mail's picture: its size and what tells it from another. GET /game/mails/{mail}/picture gives the picture.", [
        Field("width", "integer", "In pixels."), Field("height", "integer", "In pixels."),
        Field("digest", "string", "The first 16 hex digits of the SHA-256 of its contents.")]),
    "MailWords": Shape("A mail's own words, as they were written.", [
        Field("line", "Words", "Its line in the game's list.", optional=True), Field("text", "Words", "What is in it.", optional=True)]),
    "Mail": Shape("A mail of the game's MESSAGE.", [
        Field("id", "integer", "Its id."), Field("set", "string", "The ready-made mail it is; null for one's own.", nullable=True),
        Field("state", "string", "on: it can be opened; later: its time is still to come; over: its time has passed; taken_back: taken back from those who had not opened it; "
              "not_sent: taken back before its time came.", enum=["on", "later", "over", "taken_back", "not_sent"]),
        Field("line", "Words", "Its line in the game's list."), Field("text", "Words", "What is in it."),
        Field("words", "MailWords", "What of these was written: a text in one language alone is shown in both."),
        Field("gift", "Gift", "What it gives; null for none.", nullable=True), Field("picture", "MailPicture", "The picture in it, which the players' site shows; null for none.", nullable=True),
        Field("who", "string", "Whose it is: everybody's, of players who came after it was written, or of some by name.", enum=WHO), Field("players", "[PlayerName]", "The players of some."),
        Field("to", "integer", "To how many players it is now."), Field("opened", "integer", "How many opened it."),
        Field("notice", "boolean", "Whether a line over the game tells of it."), Field("from", "integer", "It is there from then (Unix time)."),
        Field("until", "integer", "It is there until then (Unix time); null: it stays.", nullable=True),
        Field("made", "integer", "When it was written (Unix time)."), Field("by", "string", "Who wrote it."),
        Field("taken_back", "integer", "When it was taken back (Unix time).", nullable=True),
        Field("version", "string", "What tells it from what it was before a change, for if_version.")]),
    "MailSet": Shape("A ready-made mail.", [
        Field("key", "string", "Its key."), Field("line", "Words", "Its line in the game's list."), Field("text", "Words", "What is in it ({server}: the server's name)."),
        Field("gift", "Gift", "What it gives."), Field("who", "string", "Whose it is.", enum=WHO), Field("on", "boolean", "Whether it is on.")]),
    "MailList": Shape("The mails.", [Field("items", "[Mail]", "The newest first."), Field("sets", "[MailSet]", "The ready-made ones.")]),
    "MailAnswer": Shape("A mail.", [Field("mail", "Mail", "The mail.")]),
    "MailTaken": Shape("A mail taken back, or gone from the list.", [Field("mail", "Mail", "The mail as it is in the list now; null when it is gone from it.", nullable=True)]),
    "MailOpened": Shape("A player who opened a mail.", [
        Field("id", "integer", "Their number."), Field("name", "string", "Their name."), Field("at", "integer", "When (Unix time)."),
        Field("how", "string", "In the game or on the players' site.", enum=["game", "site"])]),
    "MailOpenedList": Shape("Who opened a mail.", [Field("items", "[MailOpened]", "The newest first, 500 at most.")]),
    "PlayerMail": Shape("A player's mail.", [
        Field("id", "integer", "Its id."), Field("line", "Words", "Its line in the game's list."), Field("text", "Words", "What is in it."),
        Field("gift", "Gift", "What it gives; null for none.", nullable=True), Field("picture", "MailPicture", "The picture in it, which the players' site shows; null for none.", nullable=True),
        Field("from", "integer", "It is there from then (Unix time)."),
        Field("until", "integer", "It is there until then (Unix time); null: it stays.", nullable=True),
        Field("opened", "integer", "When they opened it (Unix time); null while it waits.", nullable=True), Field("how", "string", "In the game or on the players' site.", nullable=True)]),
    "PlayerMailList": Shape("A player's mails.", [
        Field("player", "integer", "Their number."), Field("name", "string", "Their name as the pages show it."), Field("items", "[PlayerMail]", "Those waiting and those opened, the newest first.")]),
    # The Accounts page: accounts, then tokens.
    "Account": Shape("An account of the site.", [
        Field("name", "string", "Its ID."),
        Field("note", "string", "Whom it is for (admins only see this)."),
        Field("admin", "boolean", "True when it also opens the admin pages."),
        Field("admin_until", "integer", "When the admin rights that a sign-in service gave end, or ended, unless the person signs in through it "
                                        "again (Unix time). Null for rights given here, which have no end, and for an account without any.", nullable=True),
        Field("admin_service", "string", "The name of that service.", nullable=True),
        Field("enabled", "boolean", "True when it can sign in."),
        Field("created_at", "integer", "When it was made (Unix time)."),
        Field("signed_in_at", "integer", "When it last signed in (Unix time).", nullable=True),
        Field("player", "integer", "The game player it is linked to.", nullable=True),
        Field("player_name", "string", "That player's name.", nullable=True),
        Field("password", "boolean", "True when it has a password of its own; false for one made at a first sign-in through a sign-in service."),
        Field("sign_in", "[AccountSignIn]", "The sign-in services it signs in with.")]),
    "AccountSignIn": Shape("A sign-in service an account signs in with.", [
        Field("provider", "string", "The service's id."),
        Field("name", "string", "Its name."),
        Field("as", "string", "Who the account is there.")]),
    "SignInLinked": Shape("An account linked to a sign-in service, or on its way.", [
        Field("account", "Account", "The account."),
        Field("person", "string", "A directory: the person it is linked to.", nullable=True),
        Field("url", "string", "A service with its own page: the address its person opens once and signs in at, which links the account.", nullable=True),
        Field("expires", "integer", "Until when that address works (Unix time).", nullable=True)]),
    # The Sign-in page: the sign-in services.
    "SignInPreset": Shape("A service to choose from.", [
        Field("preset", "string", "Its name for the routes.", enum=SIGN_IN_PRESETS),
        Field("name", "string", "What it is called."),
        Field("kind", "string", "oidc: people sign in on its own page (OpenID Connect). ldap: a directory, whose ID and password work in the "
              "sign-in forms.", enum=["oidc", "ldap"]),
        Field("asks", "[string]", "The settings that say where it is."),
        Field("return_url", "string", "The address to register there before it is added here; null for a directory.", nullable=True),
        Field("key", "string", "The end of that address, for the same one when it is added.", nullable=True),
        Field("register", "string", "Where in its own screens that address goes.", nullable=True),
        Field("fits", "boolean", "False when it does not take that address as it is."),
        Field("fit_says", "string", "What it takes, then.", nullable=True)]),
    "SignInPresetList": Shape("The services to choose from.", [Field("items", "[SignInPreset]", "In the page's order.")]),
    "SignInProvider": Shape("A sign-in service. Never one of its secrets.", [
        Field("id", "string", "Its id."),
        Field("name", "string", "Its name on the sign-in pages."),
        Field("preset", "string", "Which service it is.", enum=SIGN_IN_PRESETS),
        Field("kind", "string", "How it signs people in.", enum=["oidc", "ldap"]),
        Field("state", "string", "unfinished (added, never turned on), off, secret (the key that opens its secret is not on this server, or it was saved for another address: the secret is entered again), cannot (a "
              "part of this server it needs is not installed), address (the server's address is another than the one registered there), down (its "
              "last sign-in or test could not be done), on.", enum=["unfinished", "off", "secret", "cannot", "address", "down", "on"]),
        Field("says", "string", "The same in words."),
        Field("on", "boolean", "True while it signs people in."),
        Field("doors", "[string]", "Where it signs people in: admin, site, launcher."),
        Field("settings", "object", "What it is set to, by the names POST /sign-in/providers takes."),
        Field("secrets", "{string}", "Each of its secrets: set, none, or unreadable (the key that opens it is not on this server, or it was saved for another address)."),
        Field("return_url", "string", "Its return address at this server's address now; null for a directory.", nullable=True),
        Field("registered_url", "string", "The one registered there, as far as this server knows: its own when the service was turned on, the one a test found there, or the one someone last came back to; null before that.", nullable=True),
        Field("linked", "integer", "How many accounts sign in with it."),
        Field("ok_at", "integer", "When someone last signed in with it (Unix time).", nullable=True),
        Field("fail_at", "integer", "Since when it cannot be asked (Unix time); null once it answers again.", nullable=True),
        Field("fail_why", "string", "Why, as a short word.", nullable=True),
        Field("fail_says", "string", "Why, in words.", nullable=True),
        Field("signins", "[SignInEvent]", "Its last five sign-ins, newest first.")]),
    "SignInEvent": Shape("A sign-in through a service.", [
        Field("at", "integer", "When (Unix time)."),
        Field("door", "string", "Where: admin, site, launcher; link (an account being linked) or test (a trial)."),
        Field("who", "string", "Who, as the service calls them; empty where it did not get that far."),
        Field("account", "string", "Their account here; empty for none."),
        Field("outcome", "string", "What came of it.", enum=["ok", "wrong", "off", "not_allowed", "down", "refused"]),
        Field("why", "string", "Why it did not go through, as a short word.", nullable=True),
        Field("says", "string", "The same in words.", nullable=True)]),
    "SignInProviderList": Shape("The sign-in services.", [Field("items", "[SignInProvider]", "In the order people see them and directories are asked.")]),
    "SignInProviderAnswer": Shape("A sign-in service.", [Field("provider", "SignInProvider", "The service.")]),
    "SignInChanged": Shape("A sign-in service changed.", [
        Field("provider", "SignInProvider", "The service."),
        Field("unlinked", "integer", "How many accounts are linked to it no more: all of them with links drop; with keep and another attr_id, the "
              "ones whose person the directory does not find by it. They stay.")]),
    "SignInRemoved": Shape("A sign-in service removed.", [
        Field("deleted", "string", "Its name."),
        Field("unlinked", "integer", "How many accounts were linked to it. They stay.")]),
    "SignInTest": Shape("A test of a sign-in service.", [
        Field("ok", "boolean", "True when every step passed."),
        Field("steps", "[SignInStep]", "Each step in its order."),
        Field("person", "SignInPerson", "The person looked up (login).", nullable=True),
        Field("linked", "integer", "For a change that may make it another service: how many accounts it would have to say links for, else 0.")]),
    "SignInStep": Shape("A step of a test.", [
        Field("step", "string", "Which."),
        Field("label", "string", "The same in words."),
        Field("state", "string", "ok, bad (it stopped there), ask (only a sign-in tells), skip (not asked for, or not reached).", enum=["ok", "bad", "ask", "skip"]),
        Field("why", "string", "Why it stopped, as a short word.", nullable=True),
        Field("says", "string", "What was found, or why it stopped."),
        Field("fix", "string", "What makes it pass; empty where its words say so already.")]),
    "SignInPerson": Shape("A person of a directory.", [
        Field("login", "string", "Their ID there."),
        Field("name", "string", "Their name."),
        Field("email", "string", "Their e-mail address."),
        Field("groups", "[string]", "Their groups.")]),
    "SignInTrial": Shape("A trial sign-in to make.", [
        Field("url", "string", "The address to open in a browser, once: it goes on to the service."),
        Field("expires", "integer", "Until when it works (Unix time)."),
        Field("trial", "string", "Its id, for GET /sign-in/trials/{trial}.")]),
    "SignInTrialResult": Shape("What came of a trial sign-in.", [
        Field("done", "boolean", "False until the browser is back."),
        Field("result", "SignInTried", "What came of it, this once.", nullable=True)]),
    "SignInTried": Shape("Who signed in on trial, and what they are here. Nobody is signed in, and no account is made.", [
        Field("ok", "boolean", "True when the service and this server understood each other."),
        Field("why", "string", "Why not, as a short word.", nullable=True),
        Field("says", "string", "Why not, in words.", nullable=True),
        Field("who", "string", "Who it is there."),
        Field("email", "string", "Their e-mail address there."),
        Field("groups", "[string]", "Their groups there."),
        Field("account", "string", "The account they have here, or would get."),
        Field("new", "boolean", "True when it would be made at their first sign-in."),
        Field("rights", "string", "What the settings make of them: admin, player, or refuse.", nullable=True)]),
    "AccountList": Shape("The accounts.", [
        Field("items", "[Account]", "Every account, by ID."),
        Field("owner", "string", "The owner's ID (ADMIN_USER in .env), which is no account of the list."),
        Field("players", "[AccountPlayer]", "The game's players an account can be linked to.")]),
    "AccountPlayer": Shape("A game player to link an account to, as the Accounts page's lists show them.", [
        Field("id", "integer", "Their number."), Field("name", "string", "Their name, with the number when two share it."),
        Field("device", "string", "The kind of device they last signed in from: pc (the PC client) or android.", nullable=True),
        Field("last_play", "integer", "When they last played (Unix time).", nullable=True)]),
    "PlayerChoice": Shape("A game player to link to.", [Field("id", "integer", "Their number."), Field("name", "string", "Their name, with the number when two share it.")]),
    "AccountAnswer": Shape("An account.", [Field("account", "Account", "The account.")]),
    "AccountPassword": Shape("An account with its password, shown this once.", [
        Field("account", "Account", "The account."),
        Field("password", "string", "Its password: made by the server, or the one sent."),
        Field("message", "string", "The message to send its player: where to sign in and get the app, the ID and the password.")]),
    "Token": Shape("An API token. Never the token itself.", [
        Field("id", "string", "Its id (the 12 hex digits after odq_ in the token)."),
        Field("name", "string", "What it is for."),
        Field("scope", "string", "What it may do: read, write, or metrics (the figures alone, as an outside monitor reads "
              "them at /opendmtq/metrics).", enum=["read", "write", "metrics"]),
        Field("admin", "string", "The admin it belongs to."),
        Field("owner", "boolean", "True for a token of the owner's account (.env)."),
        Field("created_at", "integer", "When it was made (Unix time)."),
        Field("used_at", "integer", "When it was last used (Unix time, to the minute).", nullable=True),
        Field("works", "boolean", "True while its admin can use the admin pages.")]),
    "TokenList": Shape("The tokens.", [Field("items", "[Token]", "Every token, newest first.")]),
    "TokenMade": Shape("A new token.", [
        Field("token", "Token", "The token."),
        Field("secret", "string", "The token to send (odq_...): shown this once, never kept.")]),
    # The Recordings page.
    "Recording": Shape("A recording of a broadcast.", [
        Field("key", "string", "<player>/<id>, as POST /recordings/delete takes it."),
        Field("player", "integer", "The player's number."),
        Field("id", "integer", "Its id: the moment it began (Unix time)."),
        Field("name", "string", "The player's name."),
        Field("started", "integer", "When it began (Unix time)."),
        Field("ended", "integer", "When its last segment came (Unix time); null while it is being made.", nullable=True),
        Field("duration_ms", "integer", "How long it is (milliseconds)."),
        Field("size", "integer", "Its size (bytes)."),
        Field("songs", "[RecordedSong]", "The songs played in it, in order."),
        Field("open", "boolean", "True while it is being made: it cannot be watched, downloaded or deleted yet."),
        Field("hidden", "boolean", "True when players do not see it.")]),
    "RecordedSong": Shape("A song in a recording.", [
        Field("title", "string", "The song's title."),
        Field("chart", "string", "The chart, as the game names it."),
        Field("at", "integer", "When it began (Unix time).", nullable=True)]),
    "RecordingList": Shape("The recordings.", [Field("items", "[Recording]", "Every recording, newest first.")]),
    "RecordingFiles": Shape("A recording and its files.", [
        Field("recording", "Recording", "The recording."),
        Field("files", "[RecordingFile]", "Its playlist and segments, in the playlist's order (none while it is being made).")]),
    "RecordingFile": Shape("A file of a recording.", [Field("name", "string", "Its name (GET .../files/{part})."), Field("size", "integer", "Its size (bytes).")]),
    "RecordingsDone": Shape("What an action on recordings did.", [
        Field("done", "integer", "Recordings it was done to."),
        Field("kept", "integer", "Recordings still being made, which a delete keeps.")]),
    "RecordingAnswer": Shape("A recording.", [Field("recording", "Recording", "The recording.")]),
    "Limits": Shape("The limits the recordings are kept to, and the disk.", [
        Field("cap_gb", "number", "Their total size at most (GB)."),
        Field("days", "integer", "Their age at most (days)."),
        Field("used", "integer", "What they take now (bytes)."),
        Field("cap", "integer", "The total size at most (bytes)."),
        Field("free", "integer", "Free on the disk (bytes)."),
        Field("hours_left", "integer", "About how many hours of broadcast still fit (an hour takes about 1 GB)."),
        Field("deleted", "integer", "Recordings the new limits deleted.", optional=True)]),
    # The Backups page.
    "Backup": Shape("A backup archive.", [
        Field("name", "string", "Its file name."),
        Field("size", "integer", "Its size (bytes)."),
        Field("made", "integer", "When it was made (Unix time)."),
        Field("kind", "string", "How it came to be: the daily backup, uploaded, another server's data (kept before a move "
              "replaced it with this server's), before a change that cannot be undone, before an update, or by hand.",
              enum=["daily", "uploaded", "other_server", "before", "deploy", "hand"]),
        Field("key", "boolean", "Whether it holds a signing key, which POST /backups/{backup}/key puts in place alone.")]),
    "BackupList": Shape("The backups.", [Field("items", "[Backup]", "Every backup, newest first.")]),
    "BackupAnswer": Shape("A backup.", [Field("backup", "Backup", "The backup.")]),
    "KeyRestored": Shape("A backup's signing key put in place of the server's.", [
        Field("key", "string", "The backup whose key it now is."),
        Field("kept", "string", "The folder the key before it went to, beside it in the apps' folder (keystore-before-<time>); "
              "null when there was none.", nullable=True),
        Field("build", "string", "The job of the app's build with it (GET /jobs/{job}); null when a build cannot start "
              "now (no client to build from, one running already): the next build signs with it.", nullable=True)]),
    "DailyBackup": Shape("The daily backup.", [
        Field("on", "boolean", "True while it is on."),
        Field("kept", "[string]", "The daily backups kept, newest first (the latest seven)."),
        Field("next", "integer", "When the next one comes, at the first look after it if the game's data changed (Unix time); null when it is due.", nullable=True),
        Field("failure", "string", "Why the last look could not make one.", nullable=True)]),
    # The Logs page.
    "RequestLog": Shape("The Requests tab.", [
        Field("items", "[Request]", "The newest requests the filters leave, newest first."),
        Field("matched", "integer", "Requests the filters leave."),
        Field("kept", "integer", "Requests read from the log."),
        Field("covered_from", "integer", "Since when the log counts, when only its newest part could be read (Unix time).", nullable=True),
        Field("hours", "[HourCount]", "The last 24 hours of what the filters leave, an hour each, oldest first."),
        Field("top_paths", "[NameCount]", "What was asked for most in those hours."),
        Field("top_devices", "[NameCount]", "By which devices."),
        Field("top_addresses", "[NameCount]", "From which addresses.")]),
    "Request": Shape("A request in the log.", [
        Field("at", "integer", "When (Unix time)."),
        Field("address", "string", "The visitor's address."),
        Field("method", "string", "Its method."),
        Field("path", "string", "What was asked for."),
        Field("status", "integer", "The answer's status."),
        Field("size", "integer", "The answer's size (bytes)."),
        Field("referrer", "string", "The page it came from."),
        Field("agent", "string", "The visitor's user agent."),
        Field("kind", "string", "What it was for.", enum=["game", "files", "app", "site", "live", "admin", "other"]),
        Field("device", "string", "The device, in a word or two."),
        Field("line", "string", "The log's own line.")]),
    "HourCount": Shape("An hour of requests.", [
        Field("at", "integer", "Its start (Unix time)."), Field("fine", "integer", "Requests that went well."),
        Field("failed", "integer", "Requests the server or the game failed (scripts asking for files that are not there do not count).")]),
    "NameCount": Shape("Something and how often.", [Field("name", "string", "What."), Field("requests", "integer", "How often.")]),
    "PlayLog": Shape("The Plays tab.", [
        Field("items", "[LoggedPlay]", "This page of the plays the filter leaves, newest first."),
        Field("total", "integer", "Plays the filter leaves."),
        Field("page", "integer", "This page."),
        Field("pages", "integer", "Pages of 50."),
        Field("players", "[PlayerChoice]", "Those with plays, for the player filter."),
        Field("summary", "PlaysSummary", "What all the plays the filter leaves add up to; null when there are none.", nullable=True)]),
    "LoggedPlay": Shape("A play in the log.", [
        Field("player", "integer", "The player's number."),
        Field("name", "string", "The player's name."),
        Field("song", "string", "The song's title (empty for a chart the server does not list)."),
        Field("chart", "string", "The chart, as the game names it."),
        Field("score", "integer", "The score."),
        Field("grade", "string", "The grade."),
        Field("accuracy", "number", "The accuracy (percent)."),
        Field("new_record", "boolean", "True when it beat the player's best."),
        Field("keys", "boolean", KEYS_PLAY),
        Field("at", "integer", "When (Unix time).")]),
    "PlaysSummary": Shape("What a list of plays adds up to.", [
        Field("plays", "integer", "Plays."),
        Field("records", "integer", "New records among them."),
        Field("accuracy", "number", "Their average accuracy (percent)."),
        Field("players", "integer", "Players."),
        Field("grades", "[GradePlays]", "Plays by grade, S first."),
        Field("days", "[DayCount]", "Plays on each day that has any, oldest first.")]),
    "ChangeList": Shape("The log of changes.", [Field("items", "[Change]", "The latest changes, newest first.")]),
    "Change": Shape("A change made on the admin pages or through the API.", [
        Field("at", "integer", "When (Unix time)."),
        Field("what", "string", "The page and its action, as the log keeps it (accounts_page:create)."),
        Field("words", "string", "The same in words."),
        Field("target", "string", "On whom or what."),
        Field("who", "string", "Who: an admin's ID, with the token's name in brackets for the API.")]),
    # The setup.
    "SetupState": Shape("The setup's four steps.", [
        Field("steps", "SetupSteps", "Each step, true when done."),
        Field("next", "string", "The first step left.", nullable=True, enum=["files", "address", "players", "app"]),
        Field("host_install", "boolean", "True on the server PC's own install: the setup imports from its folders and changes the address."),
        Field("kubernetes", "boolean", "True in Kubernetes."),
        Field("files", "SetupFiles", "The game's files."),
        Field("address", "SetupAddress", "The address."),
        Field("accounts", "integer", "Accounts made."),
        Field("app", "SetupApp", "The app.")]),
    "SetupSteps": Shape("Each step of the setup.", [
        Field("files", "boolean", "The client and all the client data are in."), Field("address", "boolean", "The address is set."),
        Field("players", "boolean", "There is an account."), Field("app", "boolean", "The app on offer is for this address and its last build did not fail.")]),
    "SetupFiles": Shape("The setup's files step.", [
        Field("client", "string", "The client the app is built from (its file name).", nullable=True),
        Field("client_says", "string", "What that client is, in words.", nullable=True),
        Field("unusable", "[string]", "APKs in data/apk/base that are no client to build from."),
        Field("client_data", "boolean", "True when the client data is in."),
        Field("missing", "[string]", "The client data's files the import did not bring."),
        Field("songs", "integer", "Songs on the server."),
        Field("places", "[string]", "Where the setup's folder picker goes in one step: the home folder, Downloads, the Desktop, "
              "Documents and OneDrive's folders, then the drives (a host install only; empty otherwise).")]),
    "SetupAddress": Shape("The setup's address step.", [
        Field("address", "string", "The address phones use."),
        Field("port", "integer", "Its port."),
        Field("choices", "[string]", "This PC's private addresses, the one towards the internet first (a host install only).")]),
    "SetupApp": Shape("The setup's app step.", [
        Field("on_offer", "Build", "The build the site offers.", nullable=True),
        Field("build_error", "string", "Why the last build for this address failed.", nullable=True),
        Field("building", "boolean", "True while a build runs (one of these pages', or the server's own at its start)."),
        Field("client", "boolean", "True when there is a client to build from."),
        Field("runtime", "boolean", "True when the arm32 runtime is there, for phones without 32-bit support."),
        Field("runtime_error", "string", "Why the last try to bring the runtime did not work.", nullable=True),
        Field("qr", "boolean", "True when the download page's QR code is there.")]),
    "FoundList": Shape("The game's files found on the server PC.", [Field("items", "[Found]", "The folders, the most complete first.")]),
    "Found": Shape("A folder with some of the game's files.", [
        Field("path", "string", "The folder."),
        Field("apps", "[string]", "Clients in it (an APK, or a bundle with one)."),
        Field("archives", "[string]", "Archives in it named like the game's, or beside an APK (one in parts by its first part)."),
        Field("iphone", "[string]", "The iPhone app, which is of no use here."),
        Field("folder", "string", "A folder of the client data, with the song data or alone, in it or under it.", nullable=True),
        Field("folder_kind", "string", "What that folder holds.", nullable=True, enum=["whole", "game", "songs"]),
        Field("songs_folder", "string", "A folder of the song data alone.", nullable=True),
        Field("parts", "{integer}", "Each archive in parts, with how many parts there are.")]),
    "Folder": Shape("A folder of the server PC, as the setup's folder picker shows it.", [
        Field("path", "string", "The folder."),
        Field("parent", "string", "The folder above it (null at the top of a drive).", nullable=True),
        Field("folders", "[FolderEntry]", "The folders in it (400 at most)."),
        Field("files", "[FileEntry]", "The game's kinds of file in it (400 at most)."),
        Field("more", "boolean", "True when there were more than 400."),
        Field("folder", "string", "The game's files in it or under it.", nullable=True),
        Field("folder_kind", "string", "What they are.", nullable=True, enum=["whole", "game", "songs"]),
        Field("songs_folder", "string", "The song data alone in it or under it.", nullable=True),
        Field("picked", "string", "The file the path named, when it named a file.", nullable=True),
        Field("places", "[string]", "Where the picker goes in one step, as the setup page shows them: the home folder, Downloads, "
              "the Desktop, Documents and OneDrive's folders, then the drives.")]),
    "FolderEntry": Shape("A folder in a folder.", [Field("name", "string", "Its name."), Field("path", "string", "Its path.")]),
    "FileEntry": Shape("A file in a folder.", [
        Field("name", "string", "Its name."), Field("size", "integer", "Its size (bytes)."), Field("path", "string", "Its path."),
        Field("parts", "integer", "For an archive in parts: how many parts there are (0 otherwise).")]),
    "What": Shape("What a file or folder is to the import.", [
        Field("path", "string", "The path."), Field("ok", "boolean", "True when the import can take it."),
        Field("text", "string", "What it is, in words.")]),
    "Restarting": Shape("A new address, the server starting again for it.", [
        Field("address", "string", "The new address."),
        Field("restarting", "boolean", "True: every program starts again within seconds, and the app is built for the address."),
        Field("instance", "string", "This run of the admin service: GET /status gives another once the new one answers."),
        Field("sign_in_addresses", "[SignInAddress]", "The sign-in services that know this server by another address, each with the redirect address to register there; none for a server without them.")]),
    # The players' site, as server/portal shows it.
    "SiteSong": Shape("A song of the players' site.", [
        Field("id", "integer", "Its id (song.php?id=)."),
        Field("name", "string", "Its key in the song data."),
        Field("title", "string", "Its title."),
        Field("artist", "string", "Its artist."),
        Field("genre", "string", "Its genre."),
        Field("jacket", "string", "Its picture's path on the server's address."),
        Field("hidden", "boolean", "True when it is hidden (the site lists only those that are not)."),
        Field("records", "integer", "Records on its charts (players with a record on each).", optional=True)]),
    "SiteSongList": Shape("The site's song list.", [Field("items", "[SiteSong]", "Every song players can see, by title.")]),
    "SiteSongPage": Shape("A song's page on the site.", [
        Field("song", "SiteSong", "The song."),
        Field("credits", "Credits", "Who made it."),
        Field("charts", "[SiteChart]", "Its charts, in the game's order.")]),
    "Credits": Shape("Who made a song.", [
        Field("composed_by", "string", "Composer."), Field("singer", "string", "Singer."), Field("feat_by", "string", "Featuring."),
        Field("arranged_by", "string", "Arranger."), Field("visualized_by", "string", "Its video (BGA).")]),
    "SiteChart": Shape("A chart of a song.", [
        Field("chart", "integer", "Its id (GET /site/charts/{chart}/ranking)."),
        Field("line", "integer", "Its mode: 2, 3 or 4 LINE."),
        Field("difficulty", "string", "Its difficulty.", enum=["Easy", "Normal", "Hard", "Expert"]),
        Field("level", "integer", "Its level."),
        Field("chart_name", "string", "Its name, as the game writes it (2LINE Hard 5)."),
        Field("records", "integer", "Records on it.")]),
    "Board": Shape("A chart's leaderboard.", [
        Field("chart", "integer", "The chart."), Field("song", "integer", "Its song."), Field("title", "string", "Its song's title."),
        Field("chart_name", "string", "Its name."), Field("items", "[BoardPlace]", "The best 100, best first.")]),
    "BoardPlace": Shape("A place on a leaderboard.", [
        Field("place", "integer", "The place."), Field("player", "integer", "The player's number."), Field("name", "string", "The player's name."),
        Field("score", "integer", "The score."), Field("grade", "string", "The grade."), Field("all_combo", "boolean", "An all combo (AC)."),
        Field("perfect_play", "boolean", "A perfect play (PP)."), Field("accuracy", "number", "The accuracy (percent)."),
        Field("keys", "boolean", KEYS_BEST)]),
    "Rankings": Shape("The site's rankings, by a tab.", [
        Field("sort", "string", "The tab.", enum=["total", "s_count", "perfect", "charts"]),
        Field("items", "[Ranked]", "The players with some of what is ranked, in its order.")]),
    "Ranked": Shape("A player of the rankings.", [
        Field("place", "integer", "Their place in this order."),
        Field("rank", "integer", "Their rank by total, among those who played.", nullable=True),
        Field("id", "integer", "Their number."), Field("name", "string", "Their name."),
        Field("charts", "integer", "Charts played (with a record)."), Field("total", "integer", "Best scores summed."),
        Field("s_count", "integer", "S grades."), Field("all_combos", "integer", "All combos."), Field("perfect_plays", "integer", "Perfect plays."),
        Field("accuracy", "number", "Their average accuracy (percent, to the tenth, the half rounded up as the site does)."),
        Field("keys_charts", "integer", "Of their records, those a keyboard play set: the site marks their total with a keyboard when there are any.")]),
    "MonthRankings": Shape("This month's rankings, as the game ranks them.", [
        Field("items", "[MonthPlayer]", "This month's players, best first: the sum of each one's best score per chart this month."),
        Field("starts_anew", "integer", "When the next month begins: the first of the month at midnight UTC (Unix time)."),
        Field("past_months", "[PastMonth]", "The months before, newest first, with their first three (six months back at most).")]),
    "MonthPlayer": Shape("A player of a month.", [
        Field("place", "integer", "Their place.", optional=True), Field("id", "integer", "Their number."), Field("name", "string", "Their name."),
        Field("score", "integer", "Their month's score."), Field("charts", "integer", "Charts they played that month."),
        Field("keys_charts", "integer", "Of those charts, those whose best that month a keyboard play set: the site marks their score with a "
              "keyboard when there are any.")]),
    "PastMonth": Shape("A month before.", [
        Field("month", "string", "The month (YYYY-MM, UTC)."), Field("start", "integer", "Its start (Unix time)."),
        Field("end", "integer", "Its end (Unix time)."), Field("top", "[MonthPlayer]", "Its first three.")]),
    "SitePlayer": Shape("A player's page on the site.", [
        Field("id", "integer", "Their number."), Field("name", "string", "Their name."),
        Field("rank", "integer", "Their rank by total, among those who played.", nullable=True),
        Field("charts", "integer", "Charts with a record."), Field("total", "integer", "Best scores summed."),
        Field("s_count", "integer", "S grades."), Field("all_combos", "integer", "All combos."), Field("perfect_plays", "integer", "Perfect plays."),
        Field("accuracy", "number", "Their average accuracy (percent, to the tenth, the half rounded up as the site does); null with no plays.",
              nullable=True),
        Field("grades", "{integer}", "Their best records by grade, only the grades they have."),
        Field("records", "integer", "Their best records (GET /site/players/{player}/records lists them)."),
        Field("keys_charts", "integer", "Of those records, those a keyboard play set."),
        Field("recent", "[SitePlay]", "Their last 15 plays."),
        Field("activity", "Activity12", "The last 12 weeks, day by day."),
        Field("levels", "[Level]", "Their records by the chart's level."),
        Field("broadcasts", "[PastBroadcast]", "Their newest 4 recordings.")]),
    "Activity12": Shape("The last weeks, as a player's page draws them.", [
        Field("since", "string", "The first day, a Monday (YYYY-MM-DD)."),
        Field("days", "{integer}", "Plays on each day that has any (YYYY-MM-DD).")]),
    "Level": Shape("A player's records at a level.", [
        Field("level", "integer", "The level."), Field("charts", "integer", "The server's charts of that level, of the songs players see (none hidden)."),
        Field("records", "integer", "Their records on them."), Field("grades", "{integer}", "Those records by grade.")]),
    "SitePlay": Shape("A play on the site.", [
        Field("chart", "integer", "The chart."), Field("song", "integer", "Its song.", nullable=True),
        Field("title", "string", "Its song's title.", nullable=True), Field("chart_name", "string", "Its name.", nullable=True),
        Field("score", "integer", "The score."), Field("grade", "string", "The grade."), Field("accuracy", "number", "The accuracy (percent)."),
        Field("new_record", "boolean", "True when it beat the player's best."), Field("keys", "boolean", KEYS_PLAY),
        Field("at", "integer", "When (Unix time)."),
        Field("player", "integer", "The player's number.", optional=True), Field("name", "string", "The player's name.", optional=True),
        Field("best_before", "integer", "The player's best on that chart before it.", nullable=True, optional=True)]),
    "SitePlays": Shape("Plays.", [Field("items", "[SitePlay]", "Newest first.")]),
    "SiteRecords": Shape("A player's best records.", [Field("items", "[SiteRecord]", "Best score first.")]),
    "SiteRecord": Shape("A best record.", [
        Field("chart", "integer", "The chart."), Field("song", "integer", "Its song.", nullable=True),
        Field("title", "string", "Its song's title.", nullable=True), Field("chart_name", "string", "Its name.", nullable=True),
        Field("score", "integer", "The score."), Field("grade", "string", "The grade."), Field("all_combo", "boolean", "An all combo (AC)."),
        Field("perfect_play", "boolean", "A perfect play (PP)."), Field("accuracy", "number", "The accuracy (percent)."),
        Field("keys", "boolean", KEYS_BEST),
        Field("set_at", "integer", "When it was set (null for a record older than the play log).", nullable=True)]),
    "BroadcastSettings": Shape("The server's broadcasts as a whole (the Broadcasts page).", [
        Field("on", "boolean", "True while broadcasts are on: only then do phones and PCs send video and does the site show broadcasts."),
        Field("new_players", "boolean", "True when a new player's switch starts on, from their first play (also while broadcasts are off: "
              "it is kept for then)."),
        Field("quality", "string", "The stream's quality the phones and the PC client are asked for.", enum=["light", "standard", "smooth", "sharp"]),
        Field("qualities", "[BroadcastQuality]", "Every quality, with what it costs."),
        Field("switched_on", "integer", "Players whose own switch is on."),
        Field("on_air", "integer", "Players on air now (none while broadcasts are off).")]),
    "BroadcastQuality": Shape("A quality of the stream.", [
        Field("key", "string", "Its name: light, standard, smooth or sharp."),
        Field("height", "integer", "The picture's height in pixels."), Field("fps", "integer", "Frames a second."),
        Field("bitrate", "integer", "The picture's bitrate (bit/s)."), Field("segment", "integer", "A segment's length (seconds)."),
        Field("hour_bytes", "integer", "What an hour of broadcast takes on the disk, about (bytes)."),
        Field("viewer_bits", "integer", "Each viewer's connection, about (bit/s), picture and sound.")]),
    "SiteLink": Shape("A one-time link that signs a browser in to the players' site.", [
        Field("url", "string", "Its address on the site, after the server's address: it works once, for a minute."),
        Field("account", "string", "The site account it signs in to: the token's admin's own."),
        Field("expires", "integer", "When it stops working (Unix time).")]),
    "SiteLive": Shape("The site's broadcasts.", [
        Field("on", "boolean", "True while broadcasts are on for the server; while off, the site shows none of them."),
        Field("live", "[LiveNow]", "Who is on air now."),
        Field("past", "[PastBroadcast]", "The recordings players may watch, newest first (300 at most)."),
        Field("past_rev", "string", "The sign of `past`, as the site's live page has it (`live.php?list=1`): the first 16 hex digits "
              "of the SHA-256 of its keys in order, joined by commas. It changes when a recording ends, is hidden, shown again or "
              "deleted: a client that keeps the list asks for it again only then.")]),
    "LiveNow": Shape("A player on air.", [
        Field("player", "integer", "Their number (live.php?p=)."), Field("name", "string", "Their name."),
        Field("song", "string", "The song they play, while in one.", nullable=True), Field("chart", "string", "Its chart.", nullable=True),
        Field("seconds", "integer", "How long the broadcast has run.")]),
    "PastBroadcast": Shape("A recording players may watch.", [
        Field("key", "string", "<player>-<id>, as live.php?r= takes it."), Field("player", "integer", "The player's number."),
        Field("name", "string", "The player's name."), Field("started", "integer", "When it began (Unix time)."),
        Field("seconds", "integer", "How long it is."), Field("songs", "[PastSong]", "Its songs, in order.")]),
    "PastSong": Shape("A song in a recording, as the site lists it.", [
        Field("title", "string", "The song's title."), Field("chart", "string", "Its chart."),
        Field("at", "integer", "Seconds into the recording where it begins (-1 when an older recording did not note it)."),
        Field("jacket", "string", "Its picture's path on the server's address.", nullable=True)]),
    "SiteHome": Shape("The site's home page.", [
        Field("app", "HomeApp", "The app on offer.", nullable=True),
        Field("top", "[TopPlayer]", "The best players, eight at most."),
        Field("records", "[SitePlay]", "The newest records."),
        Field("live", "[LiveNow]", "Who is on air now."),
        Field("past", "[PastBroadcast]", "The newest 4 recordings.")]),
    "HomeApp": Shape("The app the site offers.", [
        Field("file", "string", "Its file name."), Field("host", "string", "The address it is built for."),
        Field("built_at", "string", "When it was built."), Field("size", "integer", "Its size (bytes).", nullable=True),
        Field("for_this_address", "boolean", "True when it is for this server's address: only then can players use it.")]),
    "TopPlayer": Shape("A best player.", [Field("id", "integer", "Their number."), Field("name", "string", "Their name."),
                                          Field("total", "integer", "Best scores summed."),
                                          Field("keys_charts", "integer", "Of their records, those a keyboard play set.")]),
}

# Each part of the API, in the order the reference has them.
TAGS = [
    ("Status", "The status page: the game server, the numbers, the machine."),
    ("Jobs", "Work that runs in the background: app builds, imports, restores."),
    ("App", "The App page: the app on offer, its builds, the way players get it."),
    ("Songs", "The Songs page."),
    ("Maintenance", "The Notices page's maintenance card: the in-game notice."),
    # The Notices page's notice on the site (notice.py).
    ("Notice", "The Notices page's notice on the site: one line at the top of every page of the players' site."),
    # The Notices page's Discord and Slack (webhooks.py).
    ("Webhooks", "The Notices page's Discord and Slack card: the chats the server sends messages to."),
    ("Server", "The Server page: the server's state, stopping and restarting it, the repair, its data, and uninstalling it."),
    ("Settings", "The Server page's Settings card: every server setting, its value and where it comes from; the Monitoring "
                 "tile's settings, which these pages keep."),
    ("Database", "The Settings card's Database tile: which database the server keeps its data in, a test, a change of how it "
                 "is reached, a move to another, the migrations, a dump."),
    ("Cache", "The Settings card's Cache tile: none, or a Redis-protocol store (Valkey, Redis) the server's parts share."),
    ("HTTPS", "The Settings card's HTTPS tile: the certificate the server answers HTTPS with."),
    ("Players", "The Players page."),
    ("Locks", "What is locked until a condition holds: songs, charts and items, for everybody or for one player, and what a play of a chart costs."),
    ("Quests", "The quests of the game's QUEST screen: three places, each with a line of quests."),
    ("Mails", "The mails of the game's MESSAGE, with a gift or without."),
    ("Accounts", "The Accounts page: the site's accounts."),
    ("Sign-in", "The Sign-in page: the sign-in services people sign in with beside the accounts' own passwords."),
    ("Tokens", "The Accounts page: the API's tokens."),
    ("Broadcasts", "The Broadcasts page's top: broadcasts on or off for the server, and their settings."),
    ("Recordings", "The Broadcasts page's recordings."),
    ("Backups", "The Backups page."),
    ("Logs", "The Logs page: requests, plays, changes."),
    ("Setup", "The setup's four steps."),
    ("Site", "What the players' site shows."),
]

ROUTES = [
    # The Status page (status.py), and the document itself.
    Route("GET", "/openapi.json", None, "openapi", "Status", "This API's OpenAPI 3.1 document. No token: it holds no data.",
          answer="object"),
    Route("GET", "/status", "read", "status", "Status", "What the status page says: the game server, the numbers, the backups, the app, the disk, what needs a look.",
          answer="StatusFacts"),
    Route("GET", "/status/health", "read", "status_health", "Status", "The game server's health, asked now.",
          "200 while it answers that all is well, 503 otherwise: a monitor can go by the status alone.", answer="Health",
          errors=[(503, "server_down", "The game server does not answer."), (503, "server_unwell", "It answers that something is wrong (the message says what).")]),
    Route("GET", "/status/machine", "read", "status_machine", "Status", "The machine's processors, memory, disk and load, now and over the last day.",
          answer="Machine"),
    Route("GET", "/status/activity", "read", "status_activity", "Status", "What the status page's charts draw: plays by day and by hour, who plays most, the most played songs, records by grade.",
          answer="Activity"),
    Route("DELETE", "/status/database-lost", "write", "status_lost_taken", "Status",
          "Takes a database found gone at the server's last start as it is: the status page's line of it goes, and the server "
          "goes on with the new database it made then.",
          "The status page offers it where no backup of this server's brings the data back; a restore that does takes the "
          "line away by itself.", answer="Deleted",
          errors=[(404, "not_lost", "No database was found gone at the server's last start.")]),
    # The jobs the pages run in the background (jobs.py): what a 202 answer points at.
    Route("GET", "/jobs", "read", "jobs_list", "Jobs", "The jobs this service keeps: its last twenty, and every one running.",
          "Jobs live in the admin service's memory: a restart of it forgets them.", answer="JobList"),
    Route("GET", "/jobs/{job}", "read", "job_get", "Jobs", "One job: whether it runs, is done or failed, its output, why it failed.",
          answer="JobAnswer", errors=[(404, "job_not_found", "No such job: the server keeps every running job and the newest twenty that "
                                                         "ended.")]),
    # The App page (apps.py): the build on offer, every build, the invite link.
    Route("GET", "/app", "read", "app_get", "App", "The app players get: its build, whether it is right for this server, a build running now.",
          answer="AppOnOffer"),
    Route("GET", "/app/windows", "read", "app_windows", "App", "The installer for Windows as the site hands it to computers, set up "
          "for this server (its address on the installer's end).",
          # A broken download goes on where it stopped, by the same rules as the site's /windows (lib.php, send_download()).
          "Whole, or the part a broken download asks for to go on, as the site hands it out: it says `Accept-Ranges: bytes` and "
          "a strong `ETag`, which covers the server's details on the installer's end as well as the installer. "
          "`Range: bytes=first-last` (or `first-`, or `-count` for the last bytes) asks for one part, answered 206 with its "
          "`Content-Range`; with `If-Range`, only while the ETag is the same (else the whole, 200). `If-Match` with another "
          "ETag is 412. Several parts in one Range get the whole.",
          download="application/vnd.microsoft.portable-executable", ranges=True,
          errors=[(404, "not_found", "This server keeps no installer for Windows."),
                  (412, "precondition_failed", "`If-Match` names another file than this server hands out now (another installer, "
                                               "or other details on its end): download it again from the start."),
                  (416, "range_not_satisfiable", "The part asked for begins past the end; `Content-Range: bytes */length` says the "
                                                 "length.")]),
    # What the site hands the launchers that play here (client_updates.py, apps.pc_updates).
    Route("GET", "/app/windows/updates", "read", "app_windows_updates", "App", "The PC client's updates the site hands out "
          "to the launchers that play on this server, and what the builder refused.",
          "Those of the installer's version, at `/updates/<file>` on the server's one port, with no sign-in: a launcher asks "
          "there before GitHub's releases and takes nothing the OpenDMTQ project did not sign.", answer="PcClientUpdates"),
    Route("POST", "/app/play-here", "write", "app_play_here", "App", "Installs the PC client on the server PC and opens it, as the "
          "App page's Play on this PC does.",
          "From the server PC itself only, on the Windows bundle: the installer this server keeps, set up for this server with "
          "the token's admin's ID on its end, runs with `--silent` for the Windows user the server runs as, and the launcher "
          "opens with this server and that ID filled in to sign in (never a password). With the PC client installed already, "
          "its launcher opens the same way. The job's log says what it did.",
          answer="JobAnswer", status=202,
          errors=[(403, "not_this_pc", "The call does not come from the server PC itself (loopback, or one of its own addresses)."),
                  (404, "not_windows", "The server runs on Linux or macOS, or in Docker: the message says how to play from a "
                                       "Windows PC."),
                  (404, "no_installer", "The PC client is not installed here and this server keeps no installer for Windows."),
                  (409, "busy", "Play on this PC runs already.")]),
    Route("GET", "/app/icon", "read", "app_icon", "App", "The launcher icon of the app on offer, as the builder kept it.",
          download="image/png", errors=[(404, "not_found", "No icon is kept.")]),
    Route("GET", "/builds", "read", "builds_list", "App", "Every build of the app, newest first.", answer="BuildList"),
    Route("POST", "/builds", "write", "builds_start", "App", "Starts a build of the app, as the App page's buttons do.",
          "Without host, for this server's address: the build the site then offers. With another address, a build kept for download "
          "that the site does not offer (for a test on another network).",
          body=[Field("host", "string", "The address to build for, as typed or pasted from a browser (host or host:port). Empty or left out: this server's.", optional=True)],
          answer="JobAnswer", status=202,
          errors=[(400, "bad_host", "Not an address."), (409, "build_running", "A build runs already."),
                  (409, "busy", "An import runs, or the server's own build at its start (the message says which)."),
                  (409, "no_client", "No client to build from in data/apk/base.")]),
    Route("GET", "/builds/{file}", "read", "build_get", "App", "One build.", answer="BuildAnswer",
          errors=[(404, "build_not_found", "No such build.")]),
    Route("GET", "/builds/{file}/download", "read", "build_download", "App", "One build's APK.",
          download="application/vnd.android.package-archive", errors=[(404, "not_found", "No such build.")]),
    Route("DELETE", "/builds/{file}", "write", "build_delete", "App", "Deletes a build.", answer="Deleted",
          errors=[(404, "build_not_found", "No such build."), (409, "on_offer", "It is the one the site offers.")]),
    Route("POST", "/builds/prune", "write", "builds_prune", "App", "Deletes every build but the one the site offers.", answer="Pruned",
          errors=[(409, "build_running", "A build runs."), (409, "offer_unknown", "It cannot be told which build is on offer.")]),
    Route("GET", "/invite", "read", "invite_get", "App", "The download page by the address all phones use, as the message to a new player has it.",
          answer="Invite"),
    Route("GET", "/invite/qr", "read", "invite_qr", "App", "The download page's QR code.", download="image/svg+xml",
          errors=[(404, "not_found", "No QR code yet: the builder makes it with the app.")]),
    # The Songs page (song_pages.py).
    Route("GET", "/songs", "read", "songs_list", "Songs", "Every song, hidden ones too, with where it came from and its plays.",
          answer="SongList"),
    Route("POST", "/songs", "write", "songs_add", "Songs", "Adds a song package (a .zip, 300 MB at most).",
          "Its files are checked before the song is added, as on the Songs page ([songs.md](songs.md)).",
          upload=("package", "The song package (.zip)."), answer="SongAnswer", status=201,
          errors=[(400, "no_package", "No .zip in the package field."), (413, "too_large", "Over 300 MB."),
                  (422, "package_refused", "A file of it fails its checks (the message says which, and why)."),
                  (500, "song_action_failed", "It could not be added for another reason (the message says why).")]),
    Route("GET", "/songs/{song}", "read", "song_get", "Songs", "One song.", answer="SongAnswer",
          errors=[(404, "song_not_found", "No such song.")]),
    Route("POST", "/songs/{song}/hide", "write", "song_hide", "Songs", "Hides a song from the game's song list and the site.",
          "Phones get the new list at their next start.", answer="SongHidden",
          errors=[(404, "song_not_found", "No such song."), (500, "song_action_failed", "The song list could not be made with it (nothing changed).")]),
    Route("POST", "/songs/{song}/show", "write", "song_show", "Songs", "Shows a hidden song again.",
          "A song that is not there is no error: its old flag is taken away.", answer="SongHidden",
          errors=[(500, "song_action_failed", "The song list could not be made with it (nothing changed).")]),
    Route("DELETE", "/songs/{song}", "write", "song_remove", "Songs", "Removes an added song. The game's own songs can only be hidden.",
          answer="Deleted",
          errors=[(404, "song_not_found", "No such song."), (409, "not_added", "One of the game's own songs."),
                  (500, "song_action_failed", "The song list could not be made without it.")]),
    # The Notices page's maintenance card: the notice (song_pages.set_notice).
    Route("GET", "/maintenance", "read", "maintenance_get", "Maintenance", "The in-game maintenance notice: on or off, and what it says.",
          answer="Notice"),
    Route("PUT", "/maintenance", "write", "maintenance_set", "Maintenance", "Turns the notice on, or changes what it says while it is on.",
          "Players then see it when the game starts, and cannot play; the site shows it too. A player already in the game is told "
          "between songs, and told again with each new message.",
          body=[Field("message", "string", "What it says, 200 characters at most (a line break is one). Empty or left out: the usual words.",
                      optional=True)], answer="Notice",
          errors=[(400, "message_too_long", "The message is longer than 200 characters.")]),
    Route("DELETE", "/maintenance", "write", "maintenance_clear", "Maintenance", "Turns the notice off.",
          "Players in the game who were told of it are told between songs that it is over.", answer="Notice"),
    # The Notices page's notice on the site (notice.py).
    Route("GET", "/notice", "read", "notice_get", "Notice", "The notice on the site: what it says, whether it is up, when it ends.",
          answer="SiteNotice"),
    Route("PUT", "/notice", "write", "notice_set", "Notice", "Puts the notice up, or gives it new words or a new end.",
          "Everyone signed in sees it at the top of every page of the site at once. A visitor who closed it sees it again on "
          "their next visit, and when its words change. Its whitespace, line breaks too, becomes single spaces.",
          body=[Field("text", "string", "What it says: one line of up to 200 characters."),
                Field("until", "integer", "When it ends by itself (Unix time). Null or left out: no end.", nullable=True, optional=True)],
          answer="SiteNotice",
          errors=[(400, "notice_empty", "No words, or only spaces."),
                  (400, "notice_too_long", "Longer than 200 characters."),
                  (400, "notice_not_text", "Characters that cannot be shown (control or formatting characters)."),
                  (400, "notice_end_past", "The end has come already."),
                  (400, "notice_end_far", "The end is more than ten years away.")]),
    Route("DELETE", "/notice", "write", "notice_clear", "Notice", "Takes the notice down.",
          "No notice to take down is no error: the answer says there is none.", answer="SiteNotice"),
    # The Notices page's Discord and Slack (webhooks.py).
    Route("GET", "/webhooks", "read", "webhooks_list", "Webhooks", "Every chat the server sends messages to, with how its last message went.",
          answer="WebhookList"),
    Route("POST", "/webhooks", "write", "webhooks_add", "Webhooks", "Adds a webhook, as the card's Add does.",
          "Its chat hears of what it takes from the next look on (every few seconds), nothing of what happened before.",
          body=[Field("url", "string", "The webhook's address, http or https (Discord's or Slack's, or any chat that takes Slack's).",
                      max_length=1000),
                Field("language", "string", "The language of its messages. Left out: English.", optional=True, enum=["en", "ko"]),
                Field("events", "[string]", "What it hears of (Webhook's events). Left out: all of them.", optional=True)],
          answer="WebhookAnswer", status=201,
          errors=[(400, "bad_url", "No address of a webhook: another scheme, a name or password in it, spaces, too long, Discord's "
                   "ending for GitHub's events, or the server itself or its network link's own address (loopback, link-local)."),
                  (400, "bad_events", "No events, or one this server does not know."),
                  (409, "webhook_taken", "A webhook with that address is here already.")]),
    Route("PUT", "/webhooks/{webhook}", "write", "webhook_set", "Webhooks", "Changes what a webhook hears of and its language, as the card's Save does.",
          body=[Field("language", "string", "The language of its messages.", optional=True, enum=["en", "ko"]),
                Field("events", "[string]", "What it hears of.", optional=True)],
          answer="WebhookAnswer",
          errors=[(404, "webhook_not_found", "No such webhook."), (400, "bad_events", "No events, or one this server does not know.")]),
    Route("DELETE", "/webhooks/{webhook}", "write", "webhook_delete", "Webhooks", "Deletes a webhook, and its messages waiting.",
          answer="Deleted", errors=[(404, "webhook_not_found", "No such webhook.")]),
    Route("POST", "/webhooks/{webhook}/test", "write", "webhook_test", "Webhooks", "Sends a test message now, as the card's Send a test does.",
          "It waits for the chat's answer (five seconds at most) and says how it went; the webhook's last result is this one's.",
          answer="WebhookTest", errors=[(404, "webhook_not_found", "No such webhook.")]),
    # The Server page (lifecycle.py): the state, stop and restart (setup.stop_server, lifecycle.restart_server), the repair,
    # the data, the uninstall.
    Route("GET", "/server", "read", "server_get", "Server", "The server as the Server page shows it: how it is installed, its address, "
          "what this API can do with it there, and its data part by part.", answer="ServerState"),
    Route("POST", "/server/stop", "write", "server_stop", "Server", "Stops the server, as the Server page's Stop the server does.",
          "A host install and the Windows bundle only. Every part stops, these pages and the API too: the answer comes first.",
          answer="Stopping", status=202,
          errors=[(404, "host_only", "Not a host install: stop it with ./opendmtq down or Kubernetes."),
                  (500, "stop_failed", "The stop could not be asked for (the message says why).")]),
    Route("POST", "/server/restart", "write", "server_restart", "Server", "Restarts the server, as the Server page's Restart does.",
          "A host install and the Windows bundle only. Every part stops and starts again with the settings in .env as they are "
          "now, the API too: the answer comes first, and `GET /status` answers again within seconds.",
          answer="ServerRestarting", status=202,
          errors=[(404, "host_only", "Not a host install: ./opendmtq restart, or Kubernetes' rollout restart."),
                  (500, "restart_failed", "The restart could not be asked for (the message says why).")]),
    Route("POST", "/server/port", "write", "server_port", "Server", "Moves the server to another port, as the Server page's Move to this port does.",
          "A host install and the Windows bundle only. LISTEN_PORT and the port in PUBLIC_HOST in .env: the server answers there from its "
          "next start (POST /server/restart makes it now), when the app is built again for the new address and the site's download page "
          "tells players to install it over the old one. An internet address that names a router's own port stays, with the app: "
          "LISTEN_PORT moves alone, and the answer names the router's forward to the new port. The port it serves takes back a move "
          "waiting for the next start.",
          body=[Field("port", "integer", "The new port, 1 to 65535.")], answer="PortMoved",
          errors=[(400, "bad_port", "Not a port from 1 to 65535."),
                  (409, "same_port", "The server is on that port already."),
                  (409, "port_taken", "Another program holds that port on this computer."),
                  (409, "port_not_allowed", "This computer keeps that port from the user the server runs as (below 1024)."),
                  (409, "by_command", "Docker Compose or Kubernetes: the command line moves the server (the message names the command).")]),
    Route("POST", "/server/moved-80/close", "write", "server_moved_80_close", "Server", "Closes the notice of the move off port 80, as its Done on the Server page does.",
          "The Server page and the Status page show it, with the router's forward to set for an internet address, until it is closed or a "
          "month after the move.", answer="Closed",
          errors=[(404, "no_move", "No open notice of a move off port 80."),
                  (500, "close_failed", "It could not be noted (the message says why).")]),
    Route("POST", "/server/name", "write", "server_name", "Server", "Changes the server's name in the app's title, as the Server page's Change the name does.",
          "A host install and the Windows bundle only. SERVER_NAME in .env: the server takes it at its next start (POST /server/restart makes "
          "it now), when the app is built again with it. Phones keep working with the app they have, which calls the same address. With "
          "Docker Compose `./opendmtq name <name>` changes it, on Kubernetes the chart's serverName (the refusal names the command).",
          body=[Field("name", "string", "The new name: at most 80 characters, without quotes, $, #, \\ or `. Empty: the address names the app.", max_length=80)],
          answer="Renamed",
          errors=[(400, "bad_name", "Longer than 80 characters, with a character that cannot be printed, or with a quote, $, #, \\ or `."),
                  (409, "same_name", "The server has that name from its next start already."),
                  (409, "by_command", "Docker Compose or Kubernetes: the command line changes it (the message names the command)."),
                  (500, "name_failed", ".env could not be written: nothing changed.")]),
    Route("POST", "/server/password", "write", "server_password", "Server", "Changes the owner's password, as the Server page's Change the password does.",
          "A host install and the Windows bundle, with a token of the owner's own: ADMIN_PASSWORD in .env, taken at once by the "
          "admin pages and this API (the owner's tokens keep working), the owner's sign-in for the players' site written again "
          "with it, and every sign-in of the owner's made with the old one ended. With Docker Compose `./opendmtq password` "
          "changes it, on Kubernetes the Secret (the refusal names the commands).",
          body=[Field("password", "string", "The new password: 10 to 64 characters, without spaces, quotes, $, #, \\ or `.", max_length=64)],
          answer="PasswordChanged",
          errors=[(400, "missing_password", "No password."),
                  (400, "bad_password", "Not 10 to 64 characters, or with a space, a quote, $, #, \\ or `."),
                  (403, "owner_only", "The token is not the owner's: only the owner changes the owner's password."),
                  (409, "by_command", "Docker Compose or Kubernetes: the command line changes it (the message names the commands)."),
                  (500, "password_failed", ".env or the players' site's copy of the password could not be written: nothing changed (the message says which).")]),
    Route("POST", "/server/repair", "write", "server_repair", "Server", "Checks and repairs the server, as the Server page's Check and repair does.",
          "Its folders, the database's integrity, the owner's sign-in for the players' site, the song list, the site's look kept here, "
          "the phone app (built again when it is missing or for another address) and the program's own files against the install's "
          "list of them. The job's log says what each step found and did.",
          answer="JobAnswer", status=202,
          errors=[(409, "busy", "An import or an app build runs (the message says which).")]),
    Route("GET", "/server/data", "read", "server_data_get", "Server", "The server's data, part by part, with how much each holds.",
          answer="DataParts"),
    Route("POST", "/server/data/delete", "write", "server_data_delete", "Server", "Deletes parts of the server's data, as the Server page's Delete does.",
          "A backup comes first unless `backup` is false, and stays whatever else goes. With the part database, the players, their "
          "records, quests and mails and the site's accounts go, and the server stays as its owner set it up: locks, quests, prices, "
          "the game's and the broadcasts' settings, mails for new players, planned mails, webhooks, the API's tokens and the sign-in services. A "
          "recording still being made stays. The job's log says what went.",
          body=[Field("parts", "[string]", "The parts to delete: any of database, recordings, songs, apps, backups, logs, game."),
                Field("backup", "boolean", "Make a backup first (default true).", optional=True),
                Field("confirm", "string", "The word that confirms it: delete.")],
          answer="JobAnswer", status=202,
          errors=[(400, "no_parts", "No part, or none this server has (the message says which ones there are)."),
                  (400, "not_confirmed", "confirm is not the word."),
                  (409, "busy", "An import or an app build runs (the message says which).")]),
    Route("POST", "/server/uninstall", "write", "server_uninstall", "Server", "Uninstalls the server, as the Server page's Uninstall does.",
          "A host install and the Windows bundle only. The server stops, then its program removes itself: the folder (all but data/ "
          "and .env with keep_data), and what it set up on the computer. The answer comes first; nothing answers afterwards.",
          body=[Field("keep_data", "boolean", "Keep the data folder and .env (default false).", optional=True),
                Field("confirm", "string", "The word that confirms it: uninstall.")],
          answer="Uninstalling", status=202,
          errors=[(400, "not_confirmed", "confirm is not the word."),
                  (404, "host_only", "Not a host install: ./opendmtq uninstall, or helm uninstall."),
                  (500, "uninstall_failed", "The uninstall could not be asked for (the message says why).")]),
    # The Server page's Settings card (admin/settings.py and the tiles' modules): ./opendmtq settings, db, cache and https
    # are the command line's twins.
    Route("GET", "/settings", "read", "settings_get", "Settings", "Every server setting, its value and where it comes from.",
          "As ./opendmtq settings lists them: the registry's settings (server/schema/settings.json) with the value each has now "
          "(a secret's as set or not, an address without its password) and its source: the process's environment, .env, the "
          "Helm chart's values, these pages (the behaviour settings they keep in the database), or nothing.",
          answer="SettingList"),
    Route("PUT", "/settings/{name}", "write", "settings_put", "Settings", "Keeps a behaviour setting, as Save in the Monitoring tile's Set the figures does.",
          "METRICS (on, off), METRICS_FROM (local, lan, token), LOG_FORMAT (text, json) and LOG_LEVEL (info, debug, warning), "
          "kept in the database for every part (./opendmtq settings set NAME VALUE). The figures' settings count at the next "
          "request; the logs' at once in the admin service. A setting the environment, .env or the chart sets counts over "
          "these pages and is not changed here.",
          body=[Field("value", "string", "Its new value, one of its choices.", max_length=32)], answer="SettingChanged",
          errors=[(400, "bad_value", "A value the setting does not take."),
                  (404, "no_setting", "No setting has that name."),
                  (409, "connection", "A connection setting: its own route changes it (the message names it)."),
                  (409, "setting_fixed", "The environment, .env or the Helm chart sets it, which counts over these pages."),
                  (500, "not_kept", "The database could not keep it.")],
          parts={"name": ("string", "A setting's key, as GET /settings lists it.")}),
    Route("DELETE", "/settings/{name}", "write", "settings_delete", "Settings", "A behaviour setting back to its default.",
          "./opendmtq settings unset NAME.", answer="SettingChanged",
          errors=[(404, "no_setting", "No setting has that name."),
                  (409, "connection", "A connection setting: its own route changes it (the message names it)."),
                  (409, "setting_fixed", "The environment, .env or the Helm chart sets it, which counts over these pages."),
                  (500, "not_kept", "The database could not keep it.")],
          parts={"name": ("string", "A setting's key, as GET /settings lists it.")}),
    Route("GET", "/server/database", "read", "server_database_get", "Database", "The server's database, as the Database tile shows it.",
          "./opendmtq db: which kind and version, where it is, how it is reached (never a password), its state and why it "
          "cannot be reached, its size, plays and players.", answer="Database"),
    Route("PUT", "/server/database", "write", "server_database_put", "Database", "Reaches the same database another way, as the "
          "Database tile's Change the database does with How this database is reached.",
          "A host install and the Windows bundle only (./opendmtq db set elsewhere). Its password, its encryption, the "
          "authority's certificate, a client certificate and its key (paths on the server PC, \"\" to take one away), the "
          "key's password, the time limits, the game server's connections: tested first, written to .env (a password into a "
          "file of data/secrets that .env names), and the server restarts with them. The fields left out stay as they are.",
          body=[Field("password", "string", "The account's new password.", optional=True, max_length=512),
                Field("tls", "string", "Its encryption.", optional=True, enum=["prefer", "off", "on", "verify"]),
                Field("ca", "string", "The authority's certificate, a path on the server PC; \"\" for the system's.",
                      optional=True, max_length=1024),
                Field("cert", "string", "A client certificate, a path on the server PC; \"\" for none.", optional=True,
                      max_length=1024),
                Field("key", "string", "Its key, a path on the server PC; \"\" for none.", optional=True, max_length=1024),
                Field("key_password", "string", "The key's password, for an encrypted key.", optional=True, max_length=512),
                Field("connect_timeout", "integer", "Seconds to connect.", optional=True),
                Field("lock_timeout", "integer", "Seconds to wait for another write.", optional=True),
                Field("statement_timeout", "integer", "Seconds for a query (0: none).", optional=True),
                Field("persistent", "boolean", "True: each of the game server's processes keeps one connection.", optional=True)],
          answer="SettingApplied", status=202,
          errors=[(400, "bad_pem", "A file that is not a certificate or a key, an ended certificate, a key that is not the "
                                   "certificate's (the message says which)."),
                  (409, "by_command", "Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command."),
                  (409, "sqlite", "The server keeps its data in SQLite: nothing of this is a file's."),
                  (409, "db_unreachable", "With these settings the database cannot be used (nothing changed; the message says why)."),
                  (409, "another", "These settings reach another database: POST /server/database/move moves the data there.")]),
    Route("POST", "/server/database/test", "write", "server_database_test", "Database", "Tests the server's database, or another, "
          "as Test the connection in the Database tile's details does, and the check in Change the database's steps.",
          "Without url, the server's own: whether it answers, and how fast. With url (DATABASE_URL's forms: sqlite:, mysql://, "
          "mariadb://, postgres://), whether that database answers and could take this server's data: its version, the "
          "account's rights (making, changing and dropping a table there), whether it takes writes and what it holds "
          "(./opendmtq db test [URL]).",
          body=[Field("url", "string", "Another database's address.", optional=True, max_length=2048),
                Field("password", "string", "Its account's password.", optional=True, max_length=512),
                Field("tls", "string", "Its encryption, where the address names none.", optional=True,
                      enum=["prefer", "off", "on", "verify"]),
                Field("ca", "string", "The authority's certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("cert", "string", "A client certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("key", "string", "Its key, a path on the server PC.", optional=True, max_length=1024),
                Field("key_password", "string", "The key's password.", optional=True, max_length=512)],
          answer="DatabaseTest",
          errors=[(400, "bad_address", "An address that names nothing a server can open (the message says what)."),
                  (400, "bad_pem", "A file that is not a certificate or a key, or a key that is not the certificate's.")]),
    Route("POST", "/server/database/move", "write", "server_database_move", "Database", "Moves the server's data to another "
          "database, as the Database tile's Change the database does with Move to another database.",
          "A host install and the Windows bundle only (./opendmtq db move URL elsewhere). A job: the new database tested, this "
          "server's data checked (values the new one would refuse stop it before anything is written), the maintenance notice "
          "on where players could start a song, the new database prepared by the migrations, another server's data there kept "
          "in a backup of the Backups page when replace asks to replace it, every table copied and both held to the same dump "
          "(rows that changed meanwhile copied again, the last time with the old database taking no write until the restart), "
          "DATABASE_URL in .env, and the server restarts on it; its start ends the maintenance notice. With use_data, a server "
          "with nothing of its own yet (no player, play, account or webhook) takes another server's data there as it is: "
          "nothing copied, the database prepared and the server started on it. The data in the old one stays as it was; "
          "whatever stops the move leaves the server on it.",
          body=[Field("url", "string", "The new database's address (DATABASE_URL's forms; sqlite: alone for this install's "
                                       "own file).", max_length=2048),
                Field("password", "string", "Its account's password.", optional=True, max_length=512),
                Field("tls", "string", "Its encryption, where the address names none.", optional=True,
                      enum=["prefer", "off", "on", "verify"]),
                Field("ca", "string", "The authority's certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("cert", "string", "A client certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("key", "string", "Its key, a path on the server PC.", optional=True, max_length=1024),
                Field("key_password", "string", "The key's password.", optional=True, max_length=512),
                Field("replace", "boolean", "Replace another OpenDMTQ server's data there, a backup of it made first "
                                            "(default false).", optional=True),
                Field("use_data", "boolean", "Use another OpenDMTQ server's data there as it is: a server with nothing of its "
                                             "own only (default false).", optional=True)],
          answer="JobAnswer", status=202,
          errors=[(400, "bad_address", "An address that names nothing a server can open."),
                  (400, "bad_pem", "A file that is not a certificate or a key, or a key that is not the certificate's."),
                  (409, "by_command", "Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command."),
                  (409, "db_source", "The server's own database cannot be copied now (the message says why)."),
                  (409, "same_database", "The server keeps its data there already."),
                  (409, "db_unreachable", "The new database could not be reached: no answer, or its encryption or certificates refused (the message says why)."),
                  (409, "db_login", "The user or the password is not right."),
                  (409, "db_privileges", "The account may not make tables there."),
                  (409, "db_version", "An older server than this release works with."),
                  (409, "db_newer", "A newer release prepared it."),
                  (409, "db_read_only", "It takes no writes (a replica)."),
                  (409, "db_other_data", "It holds tables that are not OpenDMTQ's."),
                  (409, "db_not_empty", "It holds another OpenDMTQ server's data: replace makes the move replace it, after a "
                                        "backup of it; on a server with nothing of its own, use_data uses it as it is."),
                  (409, "db_not_used", "use_data on a server with data of its own (only replace goes there)."),
                  (409, "db_in_use", "Another OpenDMTQ server is running on it (its worker renewed its lease there a moment "
                                     "ago): nothing there changes."),
                  (409, "move_running", "A move, a restore or a backup works with the server's data now.")]),
    Route("POST", "/server/database/migrate", "write", "server_database_migrate", "Database", "Runs the migrations on the "
          "server's database.", "A job: setup-db.php --migrate-only, as every part's start runs it (./opendmtq db migrate).",
          answer="JobAnswer", status=202,
          errors=[(409, "no_php", "PHP's command line, which prepares a database, is not on this PC.")]),
    Route("GET", "/server/database/dump", "write", "server_database_dump", "Database", "The server's database as a canonical dump.",
          "Every table of the schema in its key's order, one JSON line a row (./opendmtq db dump FILE): two databases hold the "
          "same data when their dumps are the same bytes. The server's secrets are in it by their SHA-256 alone (its keys, "
          "sessions and one-time links as each table's digest; password and token hashes, the game's sign-in keys and "
          "webhooks' addresses value by value): a write token's alone.",
          download="application/x-ndjson",
          errors=[(409, "db_not_ready", "The database is not at this release's schema, or cannot be reached (the message says which).")]),
    Route("GET", "/server/cache", "read", "server_cache_get", "Cache", "The server's cache, as the Cache tile shows it.",
          "./opendmtq cache: none, or the store's kind and version, where it is (never a password), its state, memory, keys "
          "and the looks found in it over the last hour.", answer="Cache"),
    Route("POST", "/server/cache/test", "write", "server_cache_test", "Cache", "Tests the server's cache, or another, as Test "
          "the connection in the Cache tile's details does, and the check in Turn on a cache's or Change the cache's steps.",
          "Without url, the server's own. With url (CACHE_URL's forms: redis://, rediss://), that store: it answers, and takes "
          "and lets go a key under this server's prefix (./opendmtq cache test [URL]).",
          body=[Field("url", "string", "Another store's address.", optional=True, max_length=2048),
                Field("password", "string", "Its password.", optional=True, max_length=512),
                Field("ca", "string", "The authority's certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("cert", "string", "A client certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("key", "string", "Its key, a path on the server PC.", optional=True, max_length=1024),
                Field("key_password", "string", "The key's password.", optional=True, max_length=512)],
          answer="CacheTest",
          errors=[(400, "bad_address", "An address that names no store."),
                  (400, "bad_pem", "A file that is not a certificate or a key, or a key that is not the certificate's.")]),
    Route("PUT", "/server/cache", "write", "server_cache_put", "Cache", "Uses a cache, as the Cache tile's Turn on a cache (or Change the cache) does.",
          "A host install and the Windows bundle only (./opendmtq cache use URL elsewhere). Tested first, then in .env (its "
          "passwords in files of data/secrets that .env names), and the server restarts with it.",
          body=[Field("url", "string", "The store's address (CACHE_URL's forms).", max_length=2048),
                Field("password", "string", "Its password.", optional=True, max_length=512),
                Field("ca", "string", "The authority's certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("cert", "string", "A client certificate, a path on the server PC.", optional=True, max_length=1024),
                Field("key", "string", "Its key, a path on the server PC.", optional=True, max_length=1024),
                Field("key_password", "string", "The key's password.", optional=True, max_length=512)],
          answer="SettingApplied", status=202,
          errors=[(400, "bad_address", "An address that names no store."),
                  (400, "bad_pem", "A file that is not a certificate or a key, or a key that is not the certificate's."),
                  (409, "by_command", "Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command."),
                  (409, "cache_unreachable", "The store did not answer (nothing changed; the message says why).")]),
    Route("DELETE", "/server/cache", "write", "server_cache_delete", "Cache", "Stops using the cache, as the Cache tile's Stop "
          "using the cache does.", "CACHE_URL and its passwords out of .env, and the server restarts; every replica works out its own again "
          "(./opendmtq cache off).", answer="SettingApplied", status=202,
          errors=[(409, "by_command", "Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command.")]),
    Route("POST", "/server/cache/empty", "write", "server_cache_empty", "Cache", "Empties the cache, as Empty the cache in the "
          "Cache tile's details does.", "Every key under this server's prefix goes; nothing is lost: what it held is worked out again as it is asked "
          "for (./opendmtq cache empty).", answer="CacheEmptied",
          errors=[(409, "cache_unreachable", "No cache, or it did not answer (the message says why).")]),
    Route("GET", "/server/https", "read", "server_https_get", "HTTPS", "The certificate the server answers HTTPS with.",
          "As the edge says it uses it: the server's own authority, a certificate of the owner's that its check passed, or "
          "plain HTTP; with the commands that change it (./opendmtq https).", answer="Https"),
    Route("POST", "/server/https/check", "write", "server_https_check", "HTTPS", "Checks a certificate of the owner's as the "
          "server's HTTPS takes one, as the check in the HTTPS tile's Change the certificate does.",
          "Its chain (the certificate first), its key (not encrypted) and the owner's authority (none for a public one), paths "
          "on the server PC, held to what the edge takes (server/edge/check.php): the key the certificate's, the chain whole "
          "and ending at that authority or one the system trusts, the names covering the server's address, the dates good. "
          "Nothing is kept or put in use (./opendmtq https check; ./opendmtq https use puts one in use).",
          body=[Field("cert", "string", "The certificate chain, a path on the server PC.", max_length=1024),
                Field("key", "string", "Its key, a path on the server PC.", max_length=1024),
                Field("ca", "string", "The owner's authority, a path on the server PC.", optional=True, max_length=1024)],
          answer="HttpsCheck",
          errors=[(400, "bad_pem", "No certificate or no key named, or a file larger than a certificate's can be."),
                  (409, "no_https", "A host install or the Windows bundle: it answers on plain HTTP alone, with no HTTPS "
                   "door for a certificate.")]),
    # The Players page (players.py). The writes take ?seen= as the page's forms send it.
    Route("GET", "/players", "read", "players_list", "Players", "Every player, with how they have been playing and their broadcast.",
          answer="PlayerList"),
    Route("GET", "/players/download", "read", "players_download", "Players", "Every player as a spreadsheet (CSV, UTF-8).",
          download="text/csv"),
    Route("GET", "/players/{player}", "read", "player_get", "Players", "One player.", answer="PlayerAnswer",
          errors=[(404, "player_not_found", "No such player.")]),
    Route("POST", "/players/{player}/rename", "write", "player_rename", "Players", "Renames a player, on every phone of theirs.",
          query=[SEEN], body=[Field("name", "string", "The new name. The Players page cuts a longer one; here it is refused. "
                                     "Empty: Player <n> again.", max_length=20)], answer="PlayerAnswer",
          errors=[(400, "bad_field", "A name over 20 characters."), (404, "player_not_found", "No such player."),
                  (409, "stale", "The number belongs to someone else now."), (409, "same_name", "That is the name already.")]),
    Route("POST", "/players/{player}/reset", "write", "player_reset", "Players", "Resets a player's records: their scores, plays and achievements.",
          "A backup is made first; without it nothing changes.", query=[SEEN], answer="PlayerReset",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now."),
                  (500, "backup_failed", "The backup could not be made (the message says why).")]),
    Route("DELETE", "/players/{player}", "write", "player_delete", "Players", "Deletes a player, with their records, broadcast, recordings and "
          "game sign-ins; their number is never handed out again.",
          "A backup is made first; without it nothing changes.", query=[SEEN], answer="PlayerDeleted",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now."),
                  (500, "backup_failed", "The backup could not be made (the message says why).")]),
    Route("POST", "/players/{player}/live", "write", "player_live_on", "Players", "Turns a player's broadcast on.",
          "The phone gets a new upload key and a notice between songs that says so; while broadcasts are off for the server, the notice says "
          "the broadcast starts once they are on ([live.md](live.md)).", query=[SEEN], answer="PlayerAnswer",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    Route("DELETE", "/players/{player}/live", "write", "player_live_off", "Players", "Turns a player's broadcast off.",
          "The phone's next upload is refused, the live window goes at once and the recording is closed and kept. The player gets a "
          "notice between songs that says so, also while broadcasts are off for the server ([live.md](live.md)).", query=[SEEN],
          answer="PlayerAnswer",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    # A player's own page: their game state (game.py). The writes take ?seen= as the page's forms send it.
    Route("GET", "/players/{player}/game", "read", "player_game_get", "Players", "A player's game state: currencies, level, items, ban, purchases.",
          answer="PlayerGameAnswer", errors=[(404, "player_not_found", "No such player.")]),
    Route("POST", "/players/{player}/game/currency", "write", "player_game_currency", "Players",
          "Sets a player's MAX POINT or Q POINT, or adds to it or takes from it.",
          "Within what the game's top bar shows: 0 to 99,999,999 after the change. The game shows it at its next look at the "
          "player's state: after a song, a purchase, or its next start.", query=[SEEN],
          body=[Field("currency", "string", "Which: max (MAX POINT) or q (Q POINT).", enum=["max", "q"]),
                Field("how", "string", "set it to amount, add amount, or take amount.", enum=["set", "add", "take"]),
                Field("amount", "integer", "0 to 99,999,999 (not 0 to add or take).")], answer="PlayerGameAnswer",
          errors=[(400, "bad_amount", "An amount outside 0 to 99,999,999, or 0 to add or take."),
                  (400, "too_much", "The change would go past 99,999,999."), (400, "too_little", "They hold less than amount."),
                  (404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    Route("POST", "/players/{player}/game/unlimited", "write", "player_game_unlimited_on", "Players", "Makes a player's currency unlimited.",
          "The game is told they have 99,999,999 of each; a purchase or a chart that costs MAX POINT takes nothing, and the "
          "purchase is kept as usual. Their own balance stays as it is underneath.", query=[SEEN], answer="PlayerGameAnswer",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    Route("DELETE", "/players/{player}/game/unlimited", "write", "player_game_unlimited_off", "Players",
          "Turns a player's own unlimited currency off: the game shows their own balance again.",
          "While the server's is on (GET /game), their currency stays unlimited.", query=[SEEN], answer="PlayerGameAnswer",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    Route("POST", "/players/{player}/game/level", "write", "player_game_level", "Players", "Sets a player's level or their experience.",
          "A level sets the experience to that level's start, as the game's own table has it; an experience sets the level it "
          "falls in. One of the two.", query=[SEEN],
          body=[Field("level", "integer", "1 to 99.", optional=True), Field("exp", "integer", "0 to 130,408.", optional=True)],
          answer="PlayerGameAnswer",
          errors=[(400, "level_or_exp", "Both or neither of level and exp."), (400, "bad_level", "A level outside 1 to 99."),
                  (400, "bad_exp", "An experience outside 0 to 130,408."), (404, "player_not_found", "No such player."),
                  (409, "stale", "The number belongs to someone else now.")]),
    Route("POST", "/players/{player}/game/items/{item}", "write", "player_game_give", "Players", "Gives a player an item they equip.",
          "A character, an add-on, a note or a skin (the items of GET /players/{player}/game). The game lists it as theirs in "
          "MY PAGE and the shop from its next look.", query=[SEEN], answer="PlayerGameAnswer",
          errors=[(404, "item_not_found", "No such item to give."), (404, "player_not_found", "No such player."),
                  (409, "stale", "The number belongs to someone else now.")]),
    Route("DELETE", "/players/{player}/game/items/{item}", "write", "player_game_take", "Players", "Takes an item from a player.",
          "Equipped, it is unequipped too: the game shows its own default in its place.", query=[SEEN], answer="PlayerGameAnswer",
          errors=[(404, "item_not_found", "No such item to take."), (404, "player_not_found", "No such player."),
                  (409, "stale", "The number belongs to someone else now.")]),
    Route("POST", "/players/{player}/ban", "write", "player_ban", "Players", "Bans a player, with a reason and an end.",
          "The game refuses their sign-in and every request of theirs with its own Network connection error, and OpenDMTQ's notice over "
          "the game shows the reason (and the end): within seconds of the ban, in a song too, and at each request refused after (the PC "
          "client keeps it up while the ban lasts); the site and the PC client refuse their accounts, and their broadcast ends. A ban "
          "there already is replaced. The end: days from now, or until (Unix time); neither, until it is lifted.", query=[SEEN],
          body=[Field("reason", "string", "Why, as the game shows it to the player.", max_length=200),
                Field("days", "integer", "Days from now, 1 to 3,650; 0 (as when left out without until): until it is lifted.", optional=True),
                Field("until", "integer", "When it ends (Unix time, to come, within 3,650 days).", optional=True)], answer="PlayerGameAnswer",
          errors=[(400, "no_reason", "No reason."), (400, "bad_days", "days outside 0 to 3,650."), (400, "bad_until", "until has passed, or is more than 3,650 days away."),
                  (404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    Route("DELETE", "/players/{player}/ban", "write", "player_unban", "Players", "Lifts a player's ban.", query=[SEEN],
          answer="PlayerGameAnswer",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    Route("POST", "/players/{player}/game/reset", "write", "player_game_reset", "Players",
          "Resets a player's game state to what a new player starts with: currencies, level, items, purchases, quests, mails and what they opened.",
          "Their scores, achievements, name and ban stay. A backup is made first; without it nothing changes.", query=[SEEN],
          answer="PlayerGameReset",
          errors=[(404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now."),
                  (500, "backup_failed", "The backup could not be made (the message says why).")]),
    Route("GET", "/bans", "read", "bans_list", "Players", "Every banned player, with the reason and the end.", answer="BanList"),
    Route("GET", "/game", "read", "game_get", "Players", "The server's game settings: unlimited currency for every player, what a new player starts with.",
          answer="GameSettings"),
    Route("PUT", "/game", "write", "game_set", "Players", "Changes the server's game settings.",
          "What is left out stays as it is. New start values reach new players alone: every player there is now keeps what they have.",
          body=[Field("unlimited", "boolean", "Unlimited currency for every player.", optional=True),
                Field("start_mpoint", "integer", "0 to 99,999,999.", optional=True),
                Field("start_qpoint", "integer", "0 to 99,999,999.", optional=True),
                Field("start_level", "integer", "1 to 99.", optional=True)], answer="GameSettings",
          errors=[(400, "bad_body", "None of the four was sent."), (400, "bad_start_mpoint", "A start value outside its range."),
                  (400, "bad_start_qpoint", "A start value outside its range."), (400, "bad_start_level", "A start level outside 1 to 99.")]),
    # What is locked (locks.py): the same lock for many things at once.
    Route("GET", "/game/locks", "read", "locks_list", "Locks", "What is locked, with what the game says of it and for how many players it is open.", answer="LockList"),
    Route("PUT", "/game/locks", "write", "locks_save", "Locks", "Locks songs, charts or items, or changes what opens them.",
          "The same for every target; a lock there already is replaced. A game has it at its next start and after each song. "
          "A play of a locked chart is not kept.",
          body=[Field("targets", "[LockTarget]", "What to lock, 1 to 5,000 of them."), *LOCK_BODY], answer="Changed", errors=[*LOCK_BAD, MEANWHILE]),
    Route("POST", "/game/locks/preview", "read", "locks_preview", "Locks", "What a lock would say and for how many players it would be open, with nothing kept.",
          body=[Field("targets", "[LockTarget]", "What it would lock."), *LOCK_BODY], answer="LockPreview", errors=LOCK_BAD),
    Route("POST", "/game/locks/remove", "write", "locks_remove", "Locks", "Takes locks off.",
          body=[Field("targets", "[LockTarget]", "What to unlock. Either this or all.", optional=True), Field("all", "boolean", "True: everything.", optional=True),
                Field("if_version", "string", "all: the version of the whole list. When given, nothing is unlocked if it is another one by now.", optional=True)], answer="Changed",
          errors=[(400, "bad_target", "Neither targets nor all, both, or a target that is none."), MEANWHILE]),
    Route("GET", "/game/choices", "read", "game_choices", "Locks", "What can be locked, asked for and given, with its names: songs and their charts, items, achievements; and how many players' apps show the words.",
          "The quests are in `GET /game/quests`.", answer="GameChoices"),
    Route("GET", "/game/prices", "read", "prices_list", "Locks", "What a play of each chart costs, where it costs something.", answer="ChartPriceList"),
    Route("PUT", "/game/prices", "write", "prices_set", "Locks", "Sets what a play of charts costs in MAX POINT, or leaves it to the client's own table again.",
          "A game that is on has the new price after its next play, and pays what it shows until then.",
          body=[Field("charts", "[integer]", "The charts, 1 to 5,000 of them."),
                Field("price", "integer", "0 (nothing) to 99,999,999 MAX POINT; null: what the client's own table has.", nullable=True)], answer="Changed",
          errors=[(400, "bad_target", "No chart, or more than 5,000."), (404, "target_not_found", "No such chart."), (400, "bad_amount", "A price outside 0 to 99,999,999.")]),
    Route("GET", "/players/{player}/locks", "read", "player_locks_get", "Locks", "The locks as they stand for one player: open or locked, why, and how far they are.",
          answer="PlayerLockList", errors=[(404, "player_not_found", "No such player.")]),
    Route("PUT", "/players/{player}/locks", "write", "player_locks_set", "Locks", "Unlocks or locks songs, charts or items for one player by hand, or leaves them to their locks again.",
          "By hand goes before every lock. closed needs no lock on it: it is then locked for them alone.", query=[SEEN],
          body=[Field("targets", "[Target]", "What to settle, 1 to 5,000 of them."), Field("state", "string", "rule: as the lock on it has it.", enum=["open", "closed", "rule"])], answer="PlayerLockList",
          errors=[(400, "bad_target", "No target, more than 5,000, or one that is no song, chart or item."), (404, "target_not_found", "The server has no such song, chart or item."),
                  (404, "player_not_found", "No such player."), (409, "stale", "The number belongs to someone else now.")]),
    # The quests (quests.py).
    Route("GET", "/game/quests", "read", "quests_list", "Quests", "The three places with their quests, the one that is on and how many players did it, and the ready-made lines.", answer="QuestList"),
    Route("POST", "/game/quests", "write", "quests_add", "Quests", "Makes a quest, at the end of its place's line.",
          body=[Field("place", "string", "Where the QUEST screen has it. game when left out.", enum=["weekly", "game", "level"], optional=True),
                Field("goals", "[QuestGoal]", "What is to be done: 1 to 5 goals, all of them."), Field("gifts", "[Gift]", "What it gives, 3 at most.", optional=True),
                Field("words", "QuestWords", "Its name and text; what is not written is made of its goals.", optional=True),
                Field("who", "string", "Whose it is. all when left out.", enum=WHO, optional=True), Field("players", "[integer]", "some: the players' numbers, 500 at most.", optional=True),
                Field("level", "integer", "level: the level it is the licence of (1 when left out).", nullable=True, optional=True),
                Field("from", "value", f"There from then ({MOMENT}).", nullable=True, optional=True), Field("until", "value", "There until then, likewise.", nullable=True, optional=True),
                Field("on", "boolean", "False: made but off.", optional=True)], answer="QuestAnswer", status=201,
          errors=[*QUEST_BAD, (400, "line_full", "The place has 200 quests.")]),
    Route("PUT", "/game/quests/{quest}", "write", "quests_change", "Quests", "Changes a quest, or turns it on or off.",
          "What is left out stays. What players did of it stays too. A quest of a ready-made line whose words, goals, gifts, level or place change is one's own from then on.",
          body=[Field("place", "string", "Another place: it goes to the end of that line.", enum=["weekly", "game", "level"], optional=True),
                Field("goals", "[QuestGoal]", "1 to 5 goals.", optional=True), Field("gifts", "[Gift]", "What it gives, 3 at most.", optional=True),
                Field("words", "QuestWords", "Its name and text; {} for those made of its goals.", optional=True),
                Field("who", "string", "Whose it is.", enum=WHO, optional=True), Field("players", "[integer]", "some: the players' numbers.", optional=True),
                Field("level", "integer", "level: the level it is the licence of.", nullable=True, optional=True),
                Field("from", "value", "There from then; null: from the start.", nullable=True, optional=True), Field("until", "value", "There until then; null: it stays.", nullable=True, optional=True),
                Field("on", "boolean", "On or off.", optional=True), IF_VERSION], answer="QuestAnswer",
          errors=[(404, "quest_not_found", "No such quest."), (400, "bad_body", "Nothing was sent."), *QUEST_BAD, (400, "line_full", "The other place has 200 quests."), MEANWHILE]),
    Route("DELETE", "/game/quests/{quest}", "write", "quests_delete", "Quests", "Deletes a quest, with how far players were with it.",
          "Who has done it keeps what it gave and what a lock opened for it. For the others such a lock says that it can no longer be opened that way (its quest_gone is true). No later quest gets its number. Its opens, in the list, says what that is.",
          query=[IF_VERSION], answer="Changed", errors=[(404, "quest_not_found", "No such quest."), MEANWHILE]),
    Route("GET", "/game/quests/{quest}/done", "read", "quests_done", "Quests", "Who did a quest.", answer="QuestDoneList", errors=[(404, "quest_not_found", "No such quest.")]),
    Route("PUT", "/game/quests/places/{place}", "write", "quests_place", "Quests", "Turns a place on or off, or changes when its next quest comes.",
          "What is left out stays. Off: none of its quests is on, what players did stays. On: the quests it had on, or its first ready-made line where it has none yet. With another rule the line begins anew.",
          body=[Field("on", "boolean", "The whole place on or off.", optional=True), Field("each", "string", "Each day, each week, or as the one before is done.", enum=["day", "week", "done"], optional=True),
                Field("day", "integer", "week: 1 (Monday) to 7 (Sunday).", optional=True), Field("hour", "integer", "day, week: 0 to 23.", optional=True), IF_VERSION], answer="QuestRule",
          errors=[(404, "place_not_found", "No such place."), MEANWHILE, (400, "bad_body", "None of the four was sent."), (400, "bad_day", "A day outside 1 to 7."), (400, "bad_hour", "An hour outside 0 to 23."),
                  (409, "set_not_for_here", "Its ready-made line has no quest for this server's players.")]),
    Route("PUT", "/game/quests/places/{place}/order", "write", "quests_order", "Quests", "Puts a place's quests in another order.",
          body=[Field("quests", "[integer]", "The ids of all of the place's quests, in their new order.")], answer="QuestList",
          errors=[(404, "place_not_found", "No such place."), (409, "stale", "Not each of the quests the place has now, once; the message has their numbers.")]),
    Route("PUT", "/game/quests/sets/{set}", "write", "quests_set", "Quests", "Turns a ready-made line of quests on or off.",
          "On: its quests go into its place, whose other ready-made lines go off, and the next one comes as the line has it; one's own quests there, the day and the hour stay. Off: what players did stays. On again: as it was when it was turned off.",
          body=[Field("on", "boolean", "On or off.")], answer="QuestList",
          errors=[(404, "set_not_found", "No such line."), (409, "set_not_for_here", "The line has no quest for this server's players (why, in the list).")]),
    Route("GET", "/players/{player}/quests", "read", "player_quests_get", "Quests", "The quests a player has now, with how far they are, and those they did.", answer="PlayerQuests", errors=[(404, "player_not_found", "No such player.")]),
    # The mails (mails.py).
    Route("GET", "/game/mails", "read", "mails_list", "Mails", "Every mail, with to how many players it is and how many opened it, and the ready-made ones.", answer="MailList"),
    Route("POST", "/game/mails", "write", "mails_send", "Mails", "Writes a mail.",
          "The game lists it at its next look (as it starts, after a song, and as MESSAGE is opened). One with a time to come can be changed until then; one that is out is taken back, and another written.",
          body=[Field("line", "Words", "Its line in the game's list, 40 letters at most."), Field("text", "Words", "What is in it: 600 letters and 12 lines at most.", optional=True),
                Field("gift", "Gift", "What it gives.", nullable=True, optional=True),
                Field("picture", "string", "A picture for the players' site, whose mailbox shows it in the mail: a PNG, JPEG, WebP or GIF file (its first frame) as base64, 8 MB and 32 million pixels at "
                      "most. Kept as WebP, 1280 pixels at its longer side.", nullable=True, optional=True),
                Field("who", "string", "Whose it is. all when left out.", enum=WHO, optional=True),
                Field("players", "[integer]", "some: the players' numbers, 500 at most.", optional=True),
                Field("days", "integer", "How many days it waits, 1 to 365; 7 when left out; null: it stays.", nullable=True, optional=True),
                Field("from", "value", f"There from then ({MOMENT}); now when left out.", nullable=True, optional=True),
                Field("notice", "boolean", "True: a line over the game tells of it.", optional=True)], answer="MailAnswer", status=201,
          errors=[*MAIL_BAD, (400, "too_many_mails", "100 mails wait.")]),
    Route("PUT", "/game/mails/{mail}", "write", "mails_change", "Mails", "Changes a mail whose time is still to come.",
          "What is left out stays. As its time comes everybody gets it as it was, or everybody as it is now.",
          body=[Field("line", "Words", "Its line in the game's list, 40 letters at most.", optional=True), Field("text", "Words", "What is in it: 600 letters and 12 lines at most.", optional=True),
                Field("gift", "Gift", "What it gives; null: nothing.", nullable=True, optional=True),
                Field("picture", "string", "Another picture, as a new mail takes it; null: none.", nullable=True, optional=True),
                Field("who", "string", "Whose it is.", enum=WHO, optional=True), Field("players", "[integer]", "some: the players' numbers, 500 at most.", optional=True),
                Field("days", "integer", "How many days it waits, 1 to 365; null: it stays.", nullable=True, optional=True),
                Field("from", "value", f"There from then ({MOMENT}); null: now.", nullable=True, optional=True),
                Field("notice", "boolean", "Whether a line over the game tells of it.", optional=True), IF_VERSION], answer="MailAnswer",
          errors=[(404, "mail_not_found", "No such mail."), (400, "bad_body", "Nothing was sent."), *MAIL_BAD, (409, "mail_sent", "Its time has come."),
                  (409, "mail_taken_back", "It was taken back."), MEANWHILE]),
    Route("DELETE", "/game/mails/{mail}", "write", "mails_delete", "Mails", "Takes a mail back from those who have not opened it; one that was taken back, from the list for good.",
          "One whose time is still to come is not sent. Both stay in the list, with who opened them, until this is asked again: then the mail is gone, its picture too. What it gave stays theirs.",
          query=[IF_VERSION], answer="MailTaken", errors=[(404, "mail_not_found", "No such mail."), MEANWHILE]),
    Route("GET", "/game/mails/{mail}/picture", "read", "mails_picture", "Mails", "The picture of a mail, as the players' site shows it.", download="image/webp",
          errors=[(404, "mail_not_found", "No such mail."), (404, "no_picture", "It has none.")]),
    Route("GET", "/game/mails/{mail}/opened", "read", "mails_opened", "Mails", "Who opened a mail.", answer="MailOpenedList", errors=[(404, "mail_not_found", "No such mail.")]),
    Route("PUT", "/game/mails/sets/{set}", "write", "mails_set", "Mails", "Turns a ready-made mail on or off.", "On it stays until it is off: each new player gets it.", body=[Field("on", "boolean", "On or off.")],
          answer="MailList", errors=[(404, "set_not_found", "No such mail."), (400, "too_many_mails", "100 mails wait.")]),
    Route("GET", "/players/{player}/mails", "read", "player_mails_get", "Mails", "A player's mails, those waiting and those opened.", answer="PlayerMailList", errors=[(404, "player_not_found", "No such player.")]),
    # The Accounts page's accounts (accounts.py).
    Route("GET", "/accounts", "read", "accounts_list", "Accounts", "Every account of the site, and the players an account can be linked to.",
          answer="AccountList"),
    Route("POST", "/accounts", "write", "accounts_create", "Accounts", "Makes an account.",
          "Its password is made when none is sent, and comes back this once, with the message to send.",
          body=[Field("name", "string", "Its ID: 3 to 20 Latin letters, digits, dots, dashes or underscores."),
                Field("password", "string", "Its password, 6 to 64 characters, 10 at least with admin rights. Left out or empty: "
                      "one is made.", optional=True),
                Field("note", "string", "Whom it is for. The Accounts page cuts a longer one; here it is refused.", optional=True,
                      max_length=40),
                Field("admin", "boolean", "True to open the admin pages to it too.", optional=True),
                Field("player", "integer", "The game player it is.", nullable=True, optional=True)],
          answer="AccountPassword", status=201,
          errors=[(400, "bad_id", "Not an ID."), (400, "bad_password", "Not 6 to 64 characters, or under 10 with admin rights."), (400, "bad_player", "No such player."),
                  (400, "bad_field", "A note over 40 characters."),
                  (409, "id_taken", "The ID is taken (by an account in any letter case, by the owner's, or by somebody of a directory that signs people in).")]),
    Route("GET", "/accounts/{account}", "read", "account_get", "Accounts", "One account.", answer="AccountAnswer",
          errors=[(404, "account_not_found", "No such account.")]),
    Route("POST", "/accounts/{account}/password", "write", "account_password", "Accounts", "Makes a new password for an account.",
          "The old one stops working and its sign-ins end; the new one comes back this once. A token's own account keeps its tokens.",
          answer="AccountPassword", errors=[(404, "account_not_found", "No such account.")]),
    Route("POST", "/accounts/{account}/disable", "write", "account_disable", "Accounts", "Disables an account: it cannot sign in until enabled again.",
          "Its sign-ins end, and an admin's tokens stop working.", answer="AccountAnswer",
          errors=[(404, "account_not_found", "No such account."), (409, "already_so", "It is disabled already."),
                  (409, "own_account", "The token's own account: for another admin, or the owner.")]),
    Route("POST", "/accounts/{account}/enable", "write", "account_enable", "Accounts", "Enables an account again.", answer="AccountAnswer",
          errors=[(404, "account_not_found", "No such account."), (409, "already_so", "It is enabled already."),
                  (409, "own_account", "The token's own account.")]),
    Route("POST", "/accounts/{account}/make-admin", "write", "account_make_admin", "Accounts", "Gives an account admin rights: it opens the admin pages too.",
          answer="AccountAnswer",
          errors=[(404, "account_not_found", "No such account."), (409, "already_so", "It has them already."),
                  (409, "own_account", "The token's own account.")]),
    Route("POST", "/accounts/{account}/make-player", "write", "account_make_player", "Accounts", "Takes an account's admin rights away: it opens the site only.",
          "Its sessions on the admin pages end, and its tokens stop working.", answer="AccountAnswer",
          errors=[(404, "account_not_found", "No such account."), (409, "already_so", "It has none."),
                  (409, "own_account", "The token's own account.")]),
    Route("POST", "/accounts/{account}/link", "write", "account_link", "Accounts", "Links an account to the game player it is, or unlinks it.",
          "The site then shows that player's name for it and marks their places.",
          body=[Field("player", "integer", "The player's number; null to unlink.", nullable=True)], answer="AccountAnswer",
          errors=[(404, "account_not_found", "No such account."), (400, "bad_player", "No such player."),
                  (409, "already_so", "It is linked so already.")]),
    Route("DELETE", "/accounts/{account}", "write", "account_delete", "Accounts", "Deletes an account, and its tokens.", answer="Deleted",
          errors=[(404, "account_not_found", "No such account."), (409, "own_account", "The token's own account.")]),
    Route("POST", "/accounts/{account}/sign-in", "write", "account_signin_link", "Accounts", "Links an account to its person at a sign-in service.",
          "A directory's person is looked up by their ID there and linked at once. At a service with its own page only the person can say who "
          "they are: the answer has an address for them, which works once, for a week.",
          body=[Field("provider", "string", "The service's id."), Field("login", "string", "A directory: the person's ID there.", optional=True)],
          answer="SignInLinked",
          errors=[(404, "account_not_found", "No such account."), SIGN_IN_GONE, (409, "nobody", "Nobody with that ID there."),
                  (409, "person_linked", "That person signs in to another account already."),
                  (409, "account_linked", "The account has its person there already.")]),
    Route("DELETE", "/accounts/{account}/sign-in/{provider}", "write", "account_signin_unlink", "Accounts", "Takes an account's link to a sign-in service away.",
          "The account stays, and so does its password where it has one.", answer="AccountAnswer",
          errors=[(404, "account_not_found", "No such account."), SIGN_IN_GONE, (409, "already_so", "It is not linked there.")]),
    # The Sign-in page (signin_page.py), its functions in signin_work.py, the routes in signin_api.py.
    Route("GET", "/sign-in/presets", "read", "signin_presets", "Sign-in", "The services to choose from, with what each is asked and the address to register there.",
          answer="SignInPresetList"),
    Route("GET", "/sign-in/providers", "read", "signin_providers", "Sign-in", "Every sign-in service, with its state and its last sign-ins.",
          answer="SignInProviderList"),
    Route("POST", "/sign-in/providers", "write", "signin_provider_add", "Sign-in", "Adds a sign-in service, and turns it on.",
          "The server's own accounts sign in as before, beside it. `POST /sign-in/test` checks the same settings first.",
          body=[Field("preset", "string", "Which service it is.", enum=SIGN_IN_PRESETS),
                Field("on", "boolean", "False to leave it off: a trial sign-in can be made before anyone sees it. Left out: on.", optional=True),
                SIGN_IN_KEY,
                *SIGN_IN_SETTINGS],
          answer="SignInProviderAnswer", status=201, errors=SIGN_IN_BAD),
    Route("PUT", "/sign-in/order", "write", "signin_order", "Sign-in", "The order people see the services in and directories are asked in.",
          body=[Field("providers", "[string]", "The services' ids in their new order; those left out come after them.")], answer="SignInProviderList"),
    Route("POST", "/sign-in/test", "write", "signin_test", "Sign-in", "Checks a sign-in service that is not added, as the page's steps do.",
          "Asks the service itself, ten seconds at most, and keeps nothing.",
          body=[Field("preset", "string", "Which service it is.", enum=SIGN_IN_PRESETS), SIGN_IN_KEY, *SIGN_IN_SETTINGS, SIGN_IN_LOGIN],
          answer="SignInTest", errors=SIGN_IN_BAD),
    Route("GET", "/sign-in/trials/{trial}", "write", "signin_trial", "Sign-in", "What came of a trial sign-in, once.", answer="SignInTrialResult"),
    Route("GET", "/sign-in/providers/{provider}", "read", "signin_provider", "Sign-in", "One sign-in service.", answer="SignInProviderAnswer",
          errors=[SIGN_IN_GONE]),
    Route("PUT", "/sign-in/providers/{provider}", "write", "signin_provider_change", "Sign-in", "Changes a sign-in service; what is left out stays as it is.",
          "A secret is kept for the address it was saved for: with another address it is sent again (400 bad_fields, `secret_again`).",
          body=[*SIGN_IN_SETTINGS,
                Field("links", "string", "Where the change may make it another service while accounts are linked to its people: keep (the same service at a "
                      "new address, the accounts stay linked) or drop (another service, the links go and the accounts stay).", optional=True,
                      enum=["keep", "drop"])],
          answer="SignInChanged",
          errors=[*SIGN_IN_BAD, SIGN_IN_GONE, (409, "links_asked", "It may be another service now, and links says nothing of the accounts (linked: how many).")]),
    Route("DELETE", "/sign-in/providers/{provider}", "write", "signin_provider_remove", "Sign-in", "Removes a sign-in service. The accounts stay, without their links to it.",
          answer="SignInRemoved", errors=[SIGN_IN_GONE]),
    Route("POST", "/sign-in/providers/{provider}/enable", "write", "signin_provider_enable", "Sign-in", "Turns a sign-in service on.", answer="SignInProviderAnswer",
          errors=[SIGN_IN_GONE, (409, "already_so", "It is on already.")]),
    Route("POST", "/sign-in/providers/{provider}/disable", "write", "signin_provider_disable", "Sign-in", "Turns a sign-in service off.",
          "Nobody signs in with it and its button is gone; its settings, its links and the sign-ins made with it stay.", answer="SignInProviderAnswer",
          errors=[SIGN_IN_GONE, (409, "already_so", "It is off already.")]),
    Route("POST", "/sign-in/providers/{provider}/test", "write", "signin_provider_test", "Sign-in", "Tests a sign-in service as it is, or with changes that are not kept.",
          "Without a body it is the tile's Test, and what comes of it is the service's state.", body=[*SIGN_IN_SETTINGS, SIGN_IN_LOGIN], answer="SignInTest",
          errors=[*SIGN_IN_BAD, SIGN_IN_GONE]),
    Route("POST", "/sign-in/providers/{provider}/try", "write", "signin_provider_try", "Sign-in", "Makes an address for a trial sign-in, which signs nobody in here.",
          "Opened in a browser within ten minutes, it goes to the service and back, and says who it is there and what they are here.",
          answer="SignInTrial", errors=[SIGN_IN_GONE, (409, "no_trial", "A directory has no page of its own to sign in on.")]),
    # The Accounts page's tokens (tokens.py).
    Route("GET", "/tokens", "read", "tokens_list", "Tokens", "Every API token, with whose it is and whether it works. Never the tokens themselves.",
          answer="TokenList"),
    Route("POST", "/tokens", "write", "tokens_create", "Tokens", "Makes a token for the same admin as the token that asks.",
          "The token comes back this once; only its hash is kept.",
          body=[Field("name", "string", "What it is for, 1 to 40 characters."),
                Field("scope", "string", "What it may do: read only answers GET, and not a backup's download or a look at the "
                      "server PC's folders; metrics reads the figures alone (/opendmtq/metrics, where only a token reads "
                      "them).", enum=["read", "write", "metrics"])],
          answer="TokenMade", status=201,
          errors=[(400, "bad_name", "No name, or one over 40 characters.")]),
    Route("DELETE", "/tokens/{token}", "write", "token_revoke", "Tokens", "Revokes a token for good. It may be the token that asks.",
          answer="Deleted", errors=[(404, "token_not_found", "No such token.")]),
    # The Broadcasts page's top: the server's switch, what new players start with, the quality (recordings.py).
    Route("GET", "/broadcasts", "read", "broadcasts_get", "Broadcasts", "The server's broadcasts: on or off, what new players start with, the "
          "quality, and who is switched on and on air.", answer="BroadcastSettings"),
    Route("PUT", "/broadcasts", "write", "broadcasts_set", "Broadcasts", "Turns broadcasts on or off for the server, sets what new players "
          "start with and the quality.",
          "What is left out stays as it is. Off: phones and PCs send nothing and the site shows nothing of broadcasts; each player's switch "
          "is kept, each player switched on is told once in the game that their broadcast ended, every live window goes at once and running "
          "recordings are closed. On: each player switched on is told in the game, between songs. Players switched off hear of neither: "
          "nothing changes for them. New players turned to start on: "
          "every player already there counts as chosen for, so only those who come after start on. Phones and the PC client follow "
          "a new quality within 15 seconds.",
          body=[Field("on", "boolean", "Broadcasts on or off for the server.", optional=True),
                Field("new_players", "boolean", "Whether a new player's switch starts on.", optional=True),
                Field("quality", "string", "light, standard, smooth or sharp.", optional=True, enum=["light", "standard", "smooth", "sharp"])],
          answer="BroadcastSettings", errors=[(400, "bad_body", "None of the three was sent."), (400, "bad_field", "A quality there is not.")]),
    # The Broadcasts page's recordings (recordings.py).
    Route("GET", "/recordings", "read", "recordings_list", "Recordings", "Every recording of a broadcast, newest first.", answer="RecordingList"),
    Route("GET", "/recordings/limits", "read", "recordings_limits", "Recordings", "The limits the recordings are kept to, and how much of the disk they take.",
          answer="Limits"),
    Route("PUT", "/recordings/limits", "write", "recordings_set_limits", "Recordings", "Sets the limits: a total size and an age.",
          "Lower limits delete recordings at once and for good. Without confirm they are refused with what they would delete.",
          body=[Field("cap_gb", "number", "Their total size at most, in GB (0.001 to 1000000)."),
                Field("days", "integer", "Their age at most, in days (1 to 36500)."),
                Field("confirm", "boolean", "True to save limits that delete recordings.", optional=True)],
          answer="Limits",
          errors=[(400, "bad_limits", "Not numbers in those ranges."), (409, "would_delete", "They would delete recordings (the message says how many), and confirm was not true.")]),
    Route("POST", "/recordings/delete", "write", "recordings_delete", "Recordings", "Deletes recordings: those named, or all of one player's.",
          "A recording still being made is kept.",
          body=[Field("items", "[string]", "The recordings, as <player>/<id> (their key).", optional=True),
                Field("player", "integer", "A player whose every recording goes.", optional=True)],
          answer="RecordingsDone",
          errors=[(400, "bad_body", "Neither items nor player, or both."), (404, "recording_not_found", "None of them is there."),
                  (409, "recording_open", "They are all still being made.")]),
    Route("GET", "/recordings/{player}/{recording}", "read", "recording_get", "Recordings", "One recording and its files.",
          answer="RecordingFiles", errors=[(404, "recording_not_found", "No such recording.")]),
    Route("GET", "/recordings/{player}/{recording}/download", "read", "recording_download", "Recordings", "A recording as one MPEG-TS file.",
          download="video/mp2t", errors=[(404, "not_found", "No such recording, or one still being made.")]),
    Route("GET", "/recordings/{player}/{recording}/files/{part}", "read", "recording_file", "Recordings", "A recording's playlist or one of its segments, for a player such as hls.js.",
          download=["application/vnd.apple.mpegurl", "video/mp2t"], errors=[(404, "not_found", "No such file.")]),
    Route("POST", "/recordings/{player}/{recording}/hide", "write", "recording_hide", "Recordings", "Hides a recording from players.",
          answer="RecordingAnswer", errors=[(404, "recording_not_found", "No such recording.")]),
    Route("POST", "/recordings/{player}/{recording}/show", "write", "recording_show", "Recordings", "Shows a hidden recording to players again.",
          answer="RecordingAnswer", errors=[(404, "recording_not_found", "No such recording.")]),
    Route("DELETE", "/recordings/{player}/{recording}", "write", "recording_delete", "Recordings", "Deletes a recording.", answer="Deleted",
          errors=[(404, "recording_not_found", "No such recording."), (409, "recording_open", "It is still being made.")]),
    # The Backups page (backups.py).
    Route("GET", "/backups", "read", "backups_list", "Backups", "Every backup, newest first.", answer="BackupList"),
    Route("POST", "/backups", "write", "backups_create", "Backups", "Makes a backup now: the database, the signing key and the added songs.",
          answer="BackupAnswer", status=201,
          errors=[(409, "busy", "A restore runs."), (500, "backup_failed", "It could not be made (the message says why: a full disk, a busy database).")]),
    Route("POST", "/backups/upload", "write", "backups_upload", "Backups", "Brings in a backup archive (.tar.gz, 1 GB at most) from elsewhere.",
          "It joins the list; POST /backups/{backup}/restore puts it in place.", upload=("file", "The backup archive (.tar.gz)."),
          answer="BackupAnswer", status=201,
          errors=[(400, "no_file", "No .tar.gz in the file field."), (413, "too_large", "Over 1 GB."),
                  (422, "not_backup", "Not a backup: no database in it."),
                  (422, "backup_changed", "Its bytes changed, or it was cut short, after it was made (its gzip check fails)."),
                  (500, "upload_failed", "It could not be kept (a full disk).")]),
    Route("GET", "/backups/auto", "read", "backups_auto_get", "Backups", "The daily backup: on or off, those kept, when the next comes.",
          answer="DailyBackup"),
    Route("PUT", "/backups/auto", "write", "backups_auto_set", "Backups", "Turns the daily backup on or off.",
          body=[Field("on", "boolean", "True for on.")], answer="DailyBackup"),
    Route("GET", "/backups/{backup}/download", "write", "backup_download", "Backups", "A backup archive.",
          "A write token's: it holds the accounts' password hashes and the app's signing key, more than a token that only "
          "watches may take away. Keep it where only you can read it.", download="application/gzip",
          errors=[(404, "backup_not_found", "No such backup.")]),
    Route("POST", "/backups/{backup}/restore", "write", "backup_restore", "Backups", "Restores a backup while the server runs.",
          "The current state is backed up first. Who is broadcasting, the site's accounts, the API's tokens, the game's "
          "sign-ins and the webhooks stay as they are now: they are put into the restored database before it takes the current "
          "one's place, and nothing of the restored data goes to a chat. A server with no account yet, but for those of people who "
          "only signed in through a sign-in service, takes the backup's accounts; one with nothing of its own yet (no account, player or play: a new PC, or the new database of a "
          "move by a backup and its restore) takes the backup's API tokens (beside any made on it since), game sign-ins and "
          "broadcast switches and settings too, and its webhooks where it has none. The job's log says how many accounts and which sign-in services of "
          "the backup did not come, and which services need their secret entered again.",
          answer="JobAnswer", status=202,
          errors=[(404, "backup_not_found", "No such backup."), (409, "busy", "Another restore runs.")]),
    Route("POST", "/backups/{backup}/key", "write", "backup_key", "Backups", "Puts the backup's signing key in place of the server's, and nothing else of it.",
          "The Backups page's Restore the signing key, under a backup's More (and Docker Compose's ./opendmtq restore "
          "<backup> --key-only): the database, the added songs and the settings stay as they are. The way back for a "
          "server whose key went missing, as phones update only with the key their app was signed with. The key before "
          "it goes to a folder of its own beside it, and the app is built again with the restored key.",
          answer="KeyRestored",
          errors=[(404, "backup_not_found", "No such backup."), (409, "busy", "A restore, a backup, a repair or a deletion of the server's data runs."),
                  (409, "same_key", "The backup's key is the server's already: nothing changed."),
                  (422, "no_key", "The backup holds no signing key: nothing changed."),
                  (422, "backup_changed", "Its bytes changed, or it was cut short, after it was made (its gzip check fails)."),
                  (422, "not_backup", "Not a backup archive that can be read.")]),
    Route("DELETE", "/backups/{backup}", "write", "backup_delete", "Backups", "Deletes a backup.", answer="Deleted",
          errors=[(404, "backup_not_found", "No such backup.")]),
    # The Logs page's three tabs (logs.py).
    Route("GET", "/logs/requests", "read", "logs_requests", "Logs", "The server's requests, filtered as on the Requests tab, with the last 24 hours added up.",
          query=[Field("q", "string", "Words the request's line holds.", optional=True),
                 Field("status", "string", "Its result: a class, or err for every failure.", optional=True, enum=["err", "2xx", "3xx", "4xx", "5xx"]),
                 Field("kind", "string", "What it was for.", optional=True, enum=["game", "files", "app", "site", "live", "admin", "other"]),
                 Field("limit", "integer", "How many to list, 1 to 400 (400).", optional=True)],
          answer="RequestLog", errors=[(400, "bad_query", "A filter that is not one of its values.")]),
    Route("GET", "/logs/requests/download", "read", "logs_requests_download", "Logs", "All of the request log that is kept, as one file, oldest first.",
          download="text/plain"),
    Route("GET", "/logs/plays", "read", "logs_plays", "Logs", "Every play, filtered as on the Plays tab, a page of 50 at a time, with what they add up to.",
          query=[Field("q", "string", "Words the player's name, the song or the chart holds.", optional=True),
                 Field("player", "integer", "One player's plays. A player with none gives none (the Plays tab shows every play "
                       "then, as its list of players has no such name).", optional=True),
                 Field("from", "string", "From this day (YYYY-MM-DD), on this server's clock.", optional=True),
                 Field("to", "string", "To this day, the whole of it.", optional=True),
                 Field("page", "integer", "The page (1). Past the last, the last.", optional=True)],
          answer="PlayLog", errors=[(400, "bad_query", "A day that is not YYYY-MM-DD, or a player or page that is not a number.")]),
    Route("GET", "/logs/plays/download", "read", "logs_plays_download", "Logs", "Every play the filter leaves, all its pages in one spreadsheet (CSV, UTF-8).",
          query=[Field("q", "string", "As for /logs/plays.", optional=True), Field("player", "integer", "As for /logs/plays.", optional=True),
                 Field("from", "string", "As for /logs/plays.", optional=True), Field("to", "string", "As for /logs/plays.", optional=True)],
          download="text/csv", errors=[(400, "bad_query", "As for /logs/plays.")]),
    Route("GET", "/logs/changes", "read", "logs_changes", "Logs", "What was changed on the admin pages and through the API, sign-ins too.",
          answer="ChangeList"),
    # The setup (setup.py): its four steps, and what it finds on the server PC.
    Route("GET", "/setup", "read", "setup_get", "Setup", "The setup's four steps: what each has and whether it is done.", answer="SetupState"),
    Route("GET", "/setup/found", "read", "setup_found", "Setup", "The game's files found on the server PC: in the home folder, Downloads, the Desktop, Documents and OneDrive's folders.",
          "A host install only. Each of those places is looked in, and each folder in it.", answer="FoundList",
          errors=[(404, "host_only", "Not a host install.")]),
    # The two looks at the server PC's folders take a write token: they show any folder the server can read, more than a
    # token that only watches the pages may see.
    Route("GET", "/setup/folder", "write", "setup_folder", "Setup", "A folder of the server PC, as the setup's folder picker shows it.",
          "A host install only, and a write token's: any folder the server can read. A file's path gives its folder, with the "
          "file picked. With it the places the picker goes to in one step, as the setup page shows them.",
          query=[Field("path", "string", "The folder, as typed or pasted: quotes around it go, and ~ is the home folder. $NAME and "
                       "%NAME% stay as they are written. A path on another computer is refused, and on Windows any path but a "
                       "drive letter's. Left out: Downloads.", optional=True)],
          answer="Folder",
          errors=[(404, "host_only", "Not a host install."), (400, "network_path", "A path on another computer (a network share), or on Windows not a drive letter's."),
                  (404, "cannot_open", "The folder is not there, or cannot be read: nearest names the folder the page opens instead.")]),
    Route("GET", "/setup/what", "write", "setup_what", "Setup", "What one file or folder of the server PC is to the import.",
          "A host install only, and a write token's, as for /setup/folder. An archive's look can take 7-Zip a second.",
          query=[Field("path", "string", "The file or folder, as for /setup/folder.")], answer="What",
          errors=[(404, "host_only", "Not a host install."), (400, "network_path", "A path on another computer (a network share), or on Windows not a drive letter's.")]),
    Route("POST", "/setup/import", "write", "setup_import", "Setup", "Imports the game's files from a folder or file on the server PC: the app, the client data, the song data.",
          "A host install only. Then the song list is made. Song data alone is imported as the songs whatever songs says.",
          body=[Field("path", "string", "The folder or file."),
                Field("songs", "boolean", "True (the default) to import the song data too.", optional=True)],
          answer="JobAnswer", status=202,
          errors=[(404, "host_only", "Not a host install: use ./opendmtq import."), (400, "no_path", "No path."),
                  (400, "network_path", "A path on another computer (a network share), or on Windows not a drive letter's."),
                  (404, "path_not_found", "Nothing at the path."), (400, "cannot_read", "It cannot be read."),
                  (400, "too_wide", "A whole drive or the home folder."), (409, "busy", "An import or a build runs.")]),
    Route("PUT", "/setup/address", "write", "setup_address", "Setup", "Changes the address phones use to another private address of the server PC, and starts the server again for it.",
          "A host install only. The port stays as it is. The app is built for the new address at the start.",
          body=[Field("address", "string", "A private IPv4 address: one of the choices GET /setup gives, or any other private "
                      "address, as the setup page takes one typed. Loopback and link-local addresses are refused; the address "
                      "is not checked against the ones this PC has.")],
          answer="Restarting", status=202,
          errors=[(404, "host_only", "Not a host install: use ./opendmtq host."), (400, "bad_address", "Not a private address phones can reach."),
                  (409, "same_address", "The server uses it already."), (409, "busy", "An import or a build runs.")]),
    Route("POST", "/setup/player", "write", "setup_player", "Setup", "Makes an account for a player, as the setup's players step does: its password is made.",
          body=[Field("name", "string", "Its ID: 3 to 20 Latin letters, digits, dots, dashes or underscores.")],
          answer="AccountPassword", status=201,
          errors=[(400, "bad_id", "Not an ID."), (409, "id_taken", "The ID is taken, as at POST /accounts.")]),
    Route("POST", "/setup/build", "write", "setup_build", "Setup", "Builds the app for this server's address, as the setup's last step does.",
          answer="JobAnswer", status=202,
          errors=[(409, "no_client", "No client to build from."), (409, "build_running", "A build runs already."),
                  (409, "busy", "An import runs.")]),
    # What the players' site shows (site.py, the queries of server/portal).
    Route("GET", "/site/home", "read", "site_home", "Site", "The home page: the app, the best players, the newest records, the broadcasts.",
          answer="SiteHome"),
    Route("GET", "/site/songs", "read", "site_songs", "Site", "The song list players see, by title, with the records on each.",
          answer="SiteSongList"),
    Route("GET", "/site/songs/{song}", "read", "site_song", "Site", "A song's page: the song, who made it, its charts.",
          answer="SiteSongPage", errors=[(404, "song_not_found", "No such song.")]),
    Route("GET", "/site/charts/{chart}/ranking", "read", "site_chart_ranking", "Site", "A chart's leaderboard: the best 100.",
          answer="Board", errors=[(404, "chart_not_found", "No such chart.")]),
    Route("GET", "/site/rankings", "read", "site_rankings", "Site", "The rankings, by a tab of the rankings page.",
          query=[Field("sort", "string", "The tab: total best score (the default), S grades, perfect plays, charts played.", optional=True,
                       enum=["total", "s_count", "perfect", "charts"])],
          answer="Rankings", errors=[(400, "bad_query", "Not one of the tabs.")]),
    Route("GET", "/site/rankings/month", "read", "site_rankings_month", "Site", "This month's rankings, as the game ranks them, and the months before.",
          answer="MonthRankings"),
    Route("GET", "/site/players/{player}", "read", "site_player", "Site", "A player's page: figures, rank, grades, the last 12 weeks, levels, recent plays, broadcasts.",
          answer="SitePlayer", errors=[(404, "player_not_found", "No such player.")]),
    Route("GET", "/site/players/{player}/records", "read", "site_player_records", "Site", "A player's best records, all of them.",
          answer="SiteRecords", errors=[(404, "player_not_found", "No such player.")]),
    Route("GET", "/site/plays/recent", "read", "site_plays_recent", "Site", "The newest plays, or the newest records as the home page lists them.",
          query=[Field("records", "boolean", "true: new records only, each with the best before it.", optional=True),
                 Field("player", "integer", "One player's only.", optional=True),
                 Field("limit", "integer", "How many, 1 to 100 (20).", optional=True)],
          answer="SitePlays", errors=[(400, "bad_query", "A limit or a player that is not a number.")]),
    Route("POST", "/site/link", "write", "site_link", "Site", "A one-time link that signs a browser in to the players' site as the "
          "token's admin, as the PC client's My page on the site does for its own sign-in.",
          "The link is a path on the site (`/opendmtq/login.php?once=...`): opened in a browser on the server's address within a "
          "minute, it signs that browser in to the token's admin's account (the owner's ID for the owner's token) and opens "
          "`next`. It works once.",
          body=[Field("next", "string", "The site's page to open once signed in, a path on the site (default `/opendmtq/`).",
                      optional=True, max_length=200)],
          answer="SiteLink", errors=[(400, "bad_field", "next is not a path on the site."),
                                     (503, "links_unavailable", "The link could not be kept beside the database.")]),
    Route("GET", "/site/live", "read", "site_live", "Site", "Who is on air now, and the recordings players may watch.", answer="SiteLive"),
    Route("GET", "/site/live/{player}/files/{part}", "read", "site_live_file", "Site", "A broadcast's live playlist or one of its segments, as the live page plays them.",
          "Only while the player's broadcast is switched on. The playlist names its segments relatively, so a player such as "
          "hls.js asks for them here too; after 30 seconds without video it ends.", download=["application/vnd.apple.mpegurl", "video/mp2t"],
          errors=[(404, "not_found", "The broadcast is off, or no such file.")],
          parts={"part": ("string", "The live playlist (index.m3u8) or one of the segments it names (<n>.ts), while the broadcast "
                                    "runs.")}),
]

# The refusals every route can give, besides its own: (status, code, when). The routes that take a write token also refuse
# a read one.
COMMON_ERRORS = [
    (401, "no_token", "No Authorization: Bearer header."),
    (401, "bad_token", "A token that is not one of this server's (revoked, mistyped)."),
    (401, "token_stopped", "The token's admin cannot use the admin pages now (disabled, or without admin rights)."),
    (429, "throttled", "A wrong token, after too many wrong tokens or passwords from this address lately (Retry-After says when "
                       "to try again). A token that works is never held back."),
    (503, "admin_off", "The admin pages have no password (ADMIN_PASSWORD), so the API is off too."),
    (503, "database_unavailable", "The database cannot be read."),
]
WRITE_ERRORS = [(403, "read_only", "A read token, on a route that takes a write token."),
                (503, "database_moving", "A change asked for between a move's last copy and the restart on the new database: "
                                         "nothing is written until the server has started again on it.")]

# What an error may say besides its code and message, in ErrorBody: these of a refusal's own details only.
ERROR_FIELDS = ("nearest", "fields", "choices", "linked")

# The largest whole number the database keeps (SQLite's 64-bit integers): the most a number in a path may be.
INT_MAX = 2 ** 63 - 1
BODY_ERRORS = [(400, "bad_json", "A body that is not a JSON object, or has half of a character in it (\\ud800 alone)."), (400, "bad_field", "A field missing, of the wrong type, or not one of its values.")]
QUERY_ERRORS = [(400, "bad_query", "A parameter of the wrong type, or not one of its values.")]


def by_name():
    """The routes by their handler's name."""
    return {route.name: route for route in ROUTES}


def errors_of(route):
    """Every refusal a route can give, its own first."""
    if route.scope is None:
        return []
    out = list(route.errors)
    if route.body:
        out += BODY_ERRORS
    if route.query and not any(code == "bad_query" for _, code, _ in out):
        out += QUERY_ERRORS
    out += COMMON_ERRORS
    if route.scope == "write":
        out += WRITE_ERRORS
    return out


# ------------------------------------------------------------------------------ the OpenAPI document

BASIC = {"string", "integer", "number", "boolean", "object"}


def schema(type_name):
    """A field's type as JSON Schema: a basic type, a value (an integer or a string), a shape (by reference), [type] a list, {type} an
    object of values."""
    if type_name.startswith("[") and type_name.endswith("]"):
        return {"type": "array", "items": schema(type_name[1:-1])}
    if type_name.startswith("{") and type_name.endswith("}"):
        return {"type": "object", "additionalProperties": schema(type_name[1:-1])}
    if type_name in BASIC:
        return {"type": type_name}
    if type_name == "value":
        return {"type": ["integer", "string"]}
    return {"$ref": f"#/components/schemas/{type_name}"}


def field_schema(field):
    """A field as JSON Schema, with what it is, its values and whether it may be null."""
    out = schema(field.type)
    if field.enum:
        out = dict(out, enum=list(field.enum) + ([None] if field.nullable else []))
    if field.nullable:
        # JSON Schema 2020-12 (OpenAPI 3.1): a type that may also be null, or a reference beside null.
        out = {"type": [*(out["type"] if isinstance(out["type"], list) else [out["type"]]), "null"], **{k: v for k, v in out.items() if k != "type"}} if "type" in out \
            else {"anyOf": [out, {"type": "null"}]}
    # A string the API refuses past a length, as the reference says.
    if field.max_length is not None:
        out = dict(out, maxLength=field.max_length)
    return dict(out, description=field.doc)


def path_schema(type_name):
    """A part of a path as JSON Schema: a number is a whole number from 0 to INT_MAX (any other matches no route)."""
    if type_name == "integer":
        return {"type": "integer", "minimum": 0, "maximum": INT_MAX}
    return {"type": type_name}


def object_schema(fields, doc="", open_=False):
    """An object with these fields: the ones not optional are required."""
    out = {"type": "object", "properties": {f.name: field_schema(f) for f in fields},
           "required": [f.name for f in fields if not f.optional], "additionalProperties": open_}
    if doc:
        out["description"] = doc
    if not out["required"]:
        del out["required"]
    return out


def openapi(version="1"):
    """The OpenAPI 3.1 document of this API, from the route table."""
    paths = {}
    for route in ROUTES:
        op = {"operationId": route.name, "summary": route.summary, "tags": [route.tag]}
        if route.doc:
            op["description"] = route.doc
        params = [{"name": name, "in": "path", "required": True, "schema": path_schema(route.param(name)[0]),
                   "description": route.param(name)[1]} for name in route.params()]
        params += [{"name": f.name, "in": "query", "required": not f.optional, "schema": dict(schema(f.type), **({"enum": f.enum} if f.enum else {})),
                    "description": f.doc} for f in route.query]
        if params:
            op["parameters"] = params
        if route.body:
            op["requestBody"] = {"required": any(not f.optional for f in route.body),
                                 "content": {"application/json": {"schema": object_schema(route.body)}}}
        elif route.upload:
            field, doc = route.upload
            op["requestBody"] = {"required": True, "content": {"multipart/form-data": {"schema": {
                "type": "object", "properties": {field: {"type": "string", "format": "binary", "description": doc}}, "required": [field]}}}}
        responses = {}
        if route.download:
            # Each type the route gives (a playlist's route gives its segments too).
            responses[str(route.status)] = {"description": route.summary,
                                            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in route.download}}
            # The part a Range asks for, in the same types, where the route gives one.
            if route.ranges:
                responses["206"] = {"description": "The part a Range header asks for, which Content-Range places in the whole.",
                                    "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in route.download}}
        else:
            responses[str(route.status)] = {"description": route.summary, "content": {"application/json": {"schema": schema(route.answer)}}}
        for status, codes in grouped(errors_of(route)).items():
            responses[str(status)] = {"description": "; ".join(f"{code}: {when}" for code, when in codes),
                                      "content": {"application/json": {"schema": schema("Error")}}}
        op["responses"] = responses
        if route.scope is None:
            op["security"] = []
        else:
            op["x-scope"] = route.scope
        paths.setdefault(route.path, {})[route.method.lower()] = op
    return {
        "openapi": "3.1.0",
        "info": {"title": "OpenDMTQ API", "version": version,
                 "description": "Everything the admin pages show and do, and what the players' site shows, as JSON. A token from "
                                "the admin pages' Accounts page, as Authorization: Bearer <token>. docs/api.md says the rest."},
        "servers": [{"url": BASE}],
        "tags": [{"name": name, "description": doc} for name, doc in TAGS],
        "paths": paths,
        "components": {
            "securitySchemes": {"token": {"type": "http", "scheme": "bearer", "description": "A token made on the Accounts page: odq_<id>_<secret>."}},
            "schemas": {name: object_schema(shape.fields, shape.doc, shape.open) for name, shape in SHAPES.items()},
        },
        "security": [{"token": []}],
    }


def grouped(errors):
    """Refusals by their status, in order: {status: [(code, when)]}."""
    out = {}
    for status, code, when in sorted(errors, key=lambda e: e[0]):
        out.setdefault(status, []).append((code, when))
    return out


# ------------------------------------------------------------------------------ the reference in docs/api.md

def anchor(text):
    """A heading's anchor as GitHub makes it: lower case, its words joined by dashes, nothing else."""
    return re.sub(r"[^a-z0-9 _-]", "", text.lower()).replace(" ", "-")


def prose(text):
    """Words of the table for the reference: < and > written as entities outside code spans, where GitHub would take
    <player> for a tag of HTML and show nothing of it."""
    # Even pieces are prose, odd ones the insides of `code`, which shows its signs as they are.
    pieces = text.split("`")
    return "`".join(p.replace("<", "&lt;").replace(">", "&gt;") if i % 2 == 0 else p for i, p in enumerate(pieces))


# How the reference's tables align each column: short values in the middle, words to the left.
TEXT, SHORT = ":---", ":---:"


def type_words(type_name):
    """A field's type in the reference, a shape's name linked to its place."""
    if type_name.startswith("[") and type_name.endswith("]"):
        return f"list of {type_words(type_name[1:-1])}"
    if type_name.startswith("{") and type_name.endswith("}"):
        return f"object of {type_words(type_name[1:-1])}"
    if type_name in BASIC:
        return type_name
    if type_name == "value":
        return "integer or string"
    return f"[{type_name}](#{anchor(type_name)})"


def field_line(field):
    """One field in the reference."""
    marks = [type_words(field.type)]
    if field.nullable:
        marks.append("or null")
    if field.optional:
        marks.append("optional")
    if field.max_length is not None:
        marks.append(f"{field.max_length} characters at most")
    values = f" One of {', '.join(f'`{v}`' for v in field.enum)}." if field.enum else ""
    return f"- `{field.name}` ({', '.join(marks)}): {prose(field.doc)}{values}"


def query_line(field):
    """One parameter of a route's query in the reference."""
    values = f" One of {', '.join(f'`{v}`' for v in field.enum)}." if field.enum else ""
    return f"- `{field.name}` (query, {type_words(field.type)}{', optional' if field.optional else ''}): {prose(field.doc)}{values}"


def reference():
    """The reference part of docs/api.md: each section's routes in a table, then each route, then the shapes."""
    out = [REFERENCE_START, "", "## Reference", "",
           "Every route, by the page it belongs to. Paths are under `/opendmtq/api/v1`. Every route needs a token except "
           "`GET /openapi.json`; the scope column says which. Besides its own refusals, every route can answer `401`, `429` "
           "and `503` as [Errors](#errors) says, and a route of the write scope `403` to a read token.", ""]
    for tag, doc in TAGS:
        routes = [r for r in ROUTES if r.tag == tag]
        # The route is the row's name, the scope a short value, what it does words.
        out += [f"### {tag}", "", prose(doc), "", "| Route | Scope | What it does |", f"|{TEXT}|{SHORT}|{TEXT}|"]
        out += [f"| [`{r.method} {r.path}`](#{anchor(r.method + ' ' + r.path)}) | {r.scope or 'none'} | {prose(r.summary)} |" for r in routes]
        out.append("")
        for r in routes:
            out += [f"#### `{r.method} {r.path}`", "", prose(r.summary + (" " + r.doc if r.doc else "")), ""]
            lines = []
            for name in r.params():
                kind, words = r.param(name)
                lines.append(f"- `{name}` (path, {kind}): {prose(words)}")
            lines += [query_line(f) for f in r.query]
            if lines:
                out += ["Parameters:", ""] + lines + [""]
            if r.body:
                out += ["Body (JSON):", ""] + [field_line(f) for f in r.body] + [""]
            if r.upload:
                out += [f"Upload (multipart/form-data): `{r.upload[0]}`, {prose(r.upload[1][0].lower() + r.upload[1][1:])}", ""]
            if r.download:
                # Every type the file may come in: a playlist's route gives its segments too. And the part a Range asks for,
                # where the route gives one.
                out.append(f"Answer: `{r.status}` with the file itself ({' or '.join(f'`{t}`' for t in r.download)})"
                           + (", or `206` with the part a Range header asks for." if r.ranges else "."))
            elif r.answer == "object":
                out.append(f"Answer: `{r.status}` with the OpenAPI document.")
            else:
                out.append(f"Answer: `{r.status}` with {type_words(r.answer)}.")
            out.append("")
            if r.errors:
                out += ["Refusals:", ""] + [f"- `{status} {code}`: {prose(when)}" for status, code, when in r.errors] + [""]
    out += ["### Shapes", "", "The objects the routes answer with, and the parts of some bodies. A field marked optional comes only with some answers, and may be left out of a body.", ""]
    for name, shape in SHAPES.items():
        out += [f"#### {name}", "", prose(shape.doc) + (" Other fields may come with it." if shape.open else ""), ""]
        out += [field_line(f) for f in shape.fields] + [""]
    out.append(REFERENCE_END)
    return "\n".join(out) + "\n"


def write_reference(path):
    """Puts reference() between the marks in the document at path, the rest of it as it is."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    start, end = text.index(REFERENCE_START), text.index(REFERENCE_END) + len(REFERENCE_END) + 1
    with open(path, "w", encoding="utf-8") as f:
        f.write(text[:start] + reference() + text[end:])


if __name__ == "__main__":
    # python3 tools/opendmtq_tools/admin/api_routes.py docs/api.md: the reference written again; with no file, the
    # OpenAPI document on stdout.
    if len(sys.argv) > 1:
        write_reference(sys.argv[1])
    else:
        print(json.dumps(openapi(), indent=1))

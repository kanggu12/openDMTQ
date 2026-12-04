# The API

For the server's owner and the programs that run a server: everything the admin pages show and do, and what the players'
site shows, as JSON over HTTP. For a script that makes a backup every night, a bot that posts new records, a monitor
that asks whether the game server is well, or a program of your own that runs the server. Whatever a person can do on
the admin pages, the API can do the same way: each route calls the same code as the page's form.

## Where it is

Beside the admin pages, at `/opendmtq/api/v1/` on the server's one port (8791 on a new install), and only where they
are:

| Install | Address |
|:---|:---|
| Docker Compose, on the server PC | The admin pages' address `./opendmtq setup` gives at its end, with `/opendmtq/api/v1/` in place of `/opendmtq/admin/`; `http://localhost:<port>/opendmtq/api/v1/` stays on plain HTTP |
| Docker Compose, from the local network | `https://<server>:<port>/opendmtq/api/v1/` (`https://<server>:8791/opendmtq/api/v1/` on a new install). A request over plain HTTP is refused while HTTPS works (`403 use_https`, with that address) |
| Docker Compose, exposed to the internet | Only on the server PC, unless `./opendmtq expose --admin-public`: then over HTTPS from anywhere. Under Docker Desktop and rootless Docker, which pass every visit to the server from one address, only with `--admin-public` |
| Host install and Windows | The admin pages' address `./opendmtq status` shows, and on Windows the server's window, with `/opendmtq/api/v1/` in place of `/opendmtq/admin/`: from anywhere for a local network address, and for an internet one on the server PC only, `http://localhost:<port>/opendmtq/api/v1/` |
| Kubernetes | Through the router when `admin.onPublicPort` allows it, else `kubectl port-forward` to port 8000 of the api pod ([kubernetes.md](kubernetes.md)) |

The same settings open it or keep it closed as for the admin pages ([admin.md](admin.md), [internet.md](internet.md)):
`ADMIN_ON_PUBLIC_PORT`, `./opendmtq expose --admin-public`, `admin.onPublicPort`. Where the admin pages are not open,
the API is not either: the address answers `404`, or `403` with the reason. A request that comes through a proxy on the
server PC, with any of the headers a proxy adds to say whom it passes on (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`,
`X-Forwarded-Host`, `X-Forwarded-Proto`, `Via`), is not the server PC's own. Without a password for the admin pages
(`ADMIN_PASSWORD`) the API is off as well.

Where the server has HTTPS (Docker Compose, and Kubernetes' router with a certificate), send every request to the HTTPS
address from the start. Over plain HTTP the token travels in clear, and where HTTPS works the server answers such a
request `403 use_https` and passes nothing on. A host install and the Windows bundle have no HTTPS: off the server PC
their API answers on a local network address alone. With Docker Compose the HTTPS door uses the server's own
certificate: give curl the server's authority, which the plain door offers at `http://<server>:<port>/ca.crt`
(`curl --cacert ca.crt https://...`, [internet.md](internet.md#https)). In Kubernetes, `router.tls.secretName` names a
Secret of type `kubernetes.io/tls` that holds a certificate of your own ([kubernetes.md](kubernetes.md)).

## Tokens

Every request carries a token, except `GET /opendmtq/api/v1/openapi.json`:

```http
Authorization: Bearer odq_3f9a1c2b7d4e_...
```

Make one on the admin pages' **Accounts** page, under **API tokens**: a name (what it is for) and a scope. The token
shows once, on the page after: copy it then. The server keeps only a hash of it, so a lost token cannot be shown again;
make another. A write token can make tokens too (`POST /tokens`), for the same admin.

| Scope | May |
|:---:|:---|
| `read` | Every `GET` route but three: a backup's download, and the setup's looks at the server PC's folders (`GET /setup/folder`, `GET /setup/what`) |
| `write` | Everything the pages do too, and those three: a backup holds the accounts' password hashes and the app's signing key, and the setup's looks show any folder the server can read |

A token belongs to the admin who made it. It works while that admin can open the admin pages: the owner's (`ADMIN_USER`
in `.env`) while the pages have a password, an account's while it is enabled and has admin rights. When the account is
disabled or loses its rights, its tokens stop; they work again once it has them back. Deleting the account deletes its
tokens. A new password for the account leaves its tokens as they are. A token revoked on the Accounts page, or with
`DELETE /tokens/{token}`, ends for good.

A restore, on the Backups page, through `POST /backups/{backup}/restore` and with `./opendmtq restore`, leaves the
tokens as they are now: a token revoked since the backup stays revoked, and one made since keeps working. It leaves the
accounts as they are now too, so each token goes on following its account. A server nobody was ever on (a new PC, or the
new database of a move by a backup and its restore) takes the backup's tokens instead, beside any made on it, so the
owner's tokens go on working after such a move. Those revoked on that server stay revoked there too. A server whose
players, scores and accounts were deleted is no new one: its tokens stay as they are. One with no account yet (people
who only signed in through a service have none of their own there) takes the backup's accounts. The owner's tokens
follow the password in `.env`. Where the live database was damaged and was set aside, the backup's tokens and accounts
are the ones that stay, also a token revoked since. The job's log says what of the backup's accounts and sign-in
services did not come, and which services need their secret entered again.

The token is looked at first, and a token that works is never held back. A wrong one counts as a failed sign-in of the
admin pages: after five in ten minutes from one address, wrong tokens from there are answered `429` (with
`Retry-After`), and the sign-in page makes that address wait too. Requests through the server also count together, the
server PC's own among them: after thirty in ten minutes, every wrong token through the server is answered `429`
([admin.md](admin.md)), and no header a request brings exempts it. Through Kubernetes' port-forward to the admin
service's own port, only each address's own count applies.

What a token changes goes into the log of changes (Logs, Changes, or `GET /logs/changes`), under the admin's ID with the
token's name: `sena (nightly backup)`. A refused token goes there as a failed sign-in does, by `API` with the address it
came from: once per address in ten minutes, however many come. The token itself is never written anywhere.

## Requests and answers

- JSON in and out. A body is a JSON object, sent with `Content-Type: application/json`; a field the route does not take
  is refused.
- A list comes as `{"items": [...]}`, with what else the page shows beside it.
- Times are Unix times (seconds since 1970, UTC). The few others say so: `built_at` is the time a build's manifest
  writes (`YYYY-MM-DDTHH:MM:SS`), `day`, `since` and `month` are dates (`YYYY-MM-DD`, `YYYY-MM`), the `at` of a song in
  a past broadcast is seconds into its recording, and `duration_ms` is in milliseconds.
- Sizes are bytes, but the recordings' limit `cap_gb`, in GB. Accuracies are percentages.
- Text that a page cuts to its field's length is refused here (`400 bad_field`): a player's name past 20 characters,
  an account's note past 40. Each field's limit is in the reference.
- Words are in English, whatever language the pages are set to.
- No cookies and no form tokens. Answers are never cached on the way (`Cache-Control: no-store`).
- A player's number is the game's player id, as the site's `player.php?id=` takes it. A number in a path is a whole
  number from 0 to 9223372036854775807, the most the database keeps; a larger one names nothing (`404`).

## Errors

A request that cannot be done answers with its status and:

```json
{"error": {"code": "build_running", "message": "A build is already running."}}
```

`code` is a short word to test for; `message` says the same for a person. Each route lists its own in the reference.
Three errors say more beside them: `404 cannot_open` of `GET /setup/folder` names in `nearest` the folder the setup's
picker opens instead, `400 bad_fields` of a sign-in service in `fields` each setting that cannot be kept and why, and
`409 links_asked` in `linked` how many accounts are linked to it.

| Status | When | Codes include |
|:---:|:---|:---|
| `400` | The request is not right | `bad_json`, `bad_field`, `bad_query`, `bad_request` (a body that cannot be read at all), and each route's own (`bad_id`, `bad_host`, `network_path`...) |
| `401` | No token, or one that does not work | `no_token`, `bad_token`, `token_stopped` |
| `403` | A read token on a route of the write scope, or plain HTTP where HTTPS is needed | `read_only`, `use_https`, `no_https` |
| `404` | Nothing there | `not_found`, and the thing's own (`player_not_found`...) |
| `405` | Another method of the address | `method_not_allowed` (the `Allow` header lists those it takes) |
| `409` | It cannot be done as things are now | `stale`, `already_so`, `build_running`, `busy`, `own_account`, `would_delete`... |
| `412` | A download's `If-Match` names another file than the one there now | `precondition_failed` |
| `413` | An upload over its limit | `too_large` |
| `416` | The part of a download that `Range` asks for begins past its end | `range_not_satisfiable` |
| `422` | A file that fails its checks | `package_refused`, `not_backup`, `backup_changed` |
| `429` | A wrong token, after too many wrong tokens or passwords from here | `throttled` |
| `500` | It could not be done here (the message says why) | `backup_failed`, `upload_failed`, `stop_failed`, `song_action_failed`, `internal_error` |
| `503` | The admin pages are off, or the database or the game server cannot be reached | `admin_off`, `database_unavailable`, `server_down`, `server_unwell` |

`409 already_so` is what the pages do nothing for: enabling an account that is enabled, linking an account to the player
it is linked to. `409 stale` comes from a player's number that names someone else than you saw (a number is never
handed out again, but a transfer code moves a phone onto a player and a restore brings back the backup's players): send
the player's `seen` value as `?seen=` with a change, and it happens only while the number still belongs to the player
you saw.

## Jobs

What takes longer than a request answers `202` with the job: an app build (`POST /builds`, `POST /setup/build`), an
import (`POST /setup/import`), a restore (`POST /backups/{backup}/restore`), a repair (`POST /server/repair`), a
deletion of the server's data (`POST /server/data/delete`) and Play on this PC (`POST /app/play-here`). Ask
`GET /jobs/{job}` until its state is `done` or `failed`. Its `log` holds the last 200 lines of its output, and `why` says why it failed when that can be said
in words. A backup made, or a change to the songs, on the admin pages is a job there too (`backup`, `songs`), which
`GET /jobs` lists; through the API the same is done when it answers.

```json
{"job": {"id": "6b0c3e1a9f24", "kind": "build", "state": "running", "started": 1794200000, "log": ["patching ..."], "why": null, "host": "192.168.1.10"}}
```

Jobs live in the admin service's memory: it keeps its last twenty, and a restart of it forgets them.

Four routes answer `202` with no job, as what they start ends the admin service itself. `PUT /setup/address` starts
every program again for the new address, and `POST /server/restart` starts them again as they are: each answer's
`instance` is this run's, and `GET /status` gives another once the new one answers. `POST /server/stop` stops the
server, the API with it, and `POST /server/uninstall` removes it from the computer once it has stopped.

## Uploads and downloads

Uploads go as `multipart/form-data`, checked as on the pages:

| Route | Field | File |
|:---|:---:|:---|
| `POST /songs` | `package` | A song package, `.zip`, 300 MB at most ([songs.md](songs.md)) |
| `POST /backups/upload` | `file` | A backup archive, `.tar.gz`, 1 GB at most |

Downloads are the file itself, with its own type: an app build (`.apk`), the installer for Windows (`.exe`), a backup
(`.tar.gz`, with a write token), a recording (MPEG-TS), its playlist and segments, the request log, the players and the
plays as spreadsheets (CSV, UTF-8), the app's icon and QR code.

The installer for Windows (`GET /app/windows`) goes on where a broken download stopped, as the site's `/windows` does.
It says `Accept-Ranges: bytes` and a strong `ETag`, which covers the server's details on the installer's end as well as
the installer: the same installer for another address or name is another file. One part asked with `Range` answers `206`
with its `Content-Range`, kept to the same file by `If-Range` (the whole otherwise, `200`) or by `If-Match` (`412`
otherwise); a part that begins past the end is `416`, with `Content-Range: bytes */length`.

## Examples

`API` is the address [Where it is](#where-it-is) gives: on the server PC the server's one port as localhost, from
another computer the one for that computer.

```sh
API=http://<server>:<port>/opendmtq/api/v1    # the address Where it is gives
TOKEN=odq_...    # made on the Accounts page
```

What the status page says, and whether the game server is well (`curl -f` fails when it is not):

```sh
curl -s -H "Authorization: Bearer $TOKEN" "$API/status"
curl -sf -H "Authorization: Bearer $TOKEN" "$API/status/health" > /dev/null && echo well
```

Build the app for this server's address, and wait for it:

```sh
job=$(curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{}' "$API/builds" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["job"]["id"])')
while state=$(curl -s -H "Authorization: Bearer $TOKEN" "$API/jobs/$job" | python3 -c 'import json, sys; print(json.load(sys.stdin)["job"]["state"])') \
  && [ "$state" = running ]; do sleep 2; done
echo "$state"
```

Add a song package:

```sh
curl -s -H "Authorization: Bearer $TOKEN" -F package=@mysong.zip "$API/songs"
```

Make a backup and keep a copy of it here (a write token):

```sh
name=$(curl -s -X POST -H "Authorization: Bearer $TOKEN" "$API/backups" | python3 -c 'import json, sys; print(json.load(sys.stdin)["backup"]["name"])')
curl -s -H "Authorization: Bearer $TOKEN" -o "$name" "$API/backups/$name/download"
```

A song's charts, then one chart's leaderboard. A chart's number is the `chart` of one of the song's `charts`:

```sh
song=$(curl -s -H "Authorization: Bearer $TOKEN" "$API/site/songs" | python3 -c 'import json, sys; print(json.load(sys.stdin)["items"][0]["id"])')
chart=$(curl -s -H "Authorization: Bearer $TOKEN" "$API/site/songs/$song" | python3 -c 'import json, sys; print(json.load(sys.stdin)["charts"][0]["chart"])')
curl -s -H "Authorization: Bearer $TOKEN" "$API/site/charts/$chart/ranking"
```

A player's game state, as their page on the admin pages shows it: 5,000 MAX POINT, level 20, then a ban for a week with
the reason the game shows them, and the ban lifted again:

```sh
curl -s -H "Authorization: Bearer $TOKEN" "$API/players/3/game"
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"currency": "max", "how": "set", "amount": 5000}' "$API/players/3/game/currency"
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"level": 20}' "$API/players/3/game/level"
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"reason": "Scores sent from a program", "days": 7}' "$API/players/3/ban"
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" "$API/players/3/ban"
```

Unlimited currency for every player, and what a new player starts with:

```sh
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"unlimited": true, "start_mpoint": 0, "start_qpoint": 0, "start_level": 1}' "$API/game"
```

Turn the maintenance notice on with a message, then off:

```sh
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"message": "Back at 21:00."}' "$API/maintenance"
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" "$API/maintenance"
```

Put a notice at the top of the site's pages until an hour from now, then take it down:

```sh
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"text\": \"Open late tonight.\", \"until\": $(( $(date +%s) + 3600 ))}" "$API/notice"
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" "$API/notice"
```

Send a Discord channel's messages from this server in Korean, check that the chat takes them, and see how its last one
went (the address comes back masked; the whole one stays on the server):

```sh
hook=$(curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"url": "https://discord.com/api/webhooks/<id>/<secret>", "language": "ko"}' "$API/webhooks" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["webhook"]["id"])')
curl -s -X POST -H "Authorization: Bearer $TOKEN" "$API/webhooks/$hook/test"
curl -s -H "Authorization: Bearer $TOKEN" "$API/webhooks"
```

Let people sign in with their Keycloak accounts: the address to register there, then what `keycloak.json` says tested,
and added. The file keeps the secret out of the process list and the shell's history (`{"preset": "keycloak", "address":
"https://id.example.com", "realm": "main", "client_id": "opendmtq", "client_secret": "..."}`):

```sh
curl -s -H "Authorization: Bearer $TOKEN" "$API/sign-in/presets" \
  | python3 -c 'import json, sys; print([p["return_url"] for p in json.load(sys.stdin)["items"] if p["preset"] == "keycloak"][0])'
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d @keycloak.json "$API/sign-in/test"
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d @keycloak.json "$API/sign-in/providers"
```

Check and repair the server, then move it to another port and start it again there (a host install or the Windows
bundle; with Docker Compose `./opendmtq port` and `./opendmtq restart` do it). The app is built again for the new
address, and the site's download page tells players to install it over the old one:

```sh
curl -s -X POST -H "Authorization: Bearer $TOKEN" "$API/server/repair"
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"port": 8800}' "$API/server/port"
curl -s -X POST -H "Authorization: Bearer $TOKEN" "$API/server/restart"
```

On Windows, in PowerShell on the server PC of the Windows bundle or a host install there: the status, then a backup kept
here.

```powershell
$Api = "http://<server>:<port>/opendmtq/api/v1"    # the address Where it is gives
$Auth = @{ Authorization = "Bearer odq_..." }    # made on the Accounts page
Invoke-RestMethod -Headers $Auth "$Api/status"
$backup = (Invoke-RestMethod -Method Post -Headers $Auth "$Api/backups").backup
Invoke-WebRequest -Headers $Auth -OutFile $backup.name "$Api/backups/$($backup.name)/download"
```

## The OpenAPI document

`GET /opendmtq/api/v1/openapi.json` answers without a token: it holds no data. It is OpenAPI 3.1, made from the same
route table as the API itself (`tools/opendmtq_tools/admin/api_routes.py`), with every route's parameters, body and
answers, for tools that read it (Swagger UI, code generators).

## Where it runs

The API is part of the admin service (`tools/opendmtq_tools/admin/api.py`), on the same port and behind the same rules
as the pages. Its routes come from the route table, which also makes the OpenAPI document and the reference below:
after a change to the table, write the reference again with
`python3 tools/opendmtq_tools/admin/api_routes.py docs/api.md`. The repository's checks fail while this page and the
table differ.

## The site's own JSON

The token API is the admin's. A player's own page on the site, **MY PAGE** (`/opendmtq/me.php`), has a twin of its own
for a script that holds the site's sign-in cookie (`opendmtq_dl`, which the sign-in page and the PC client's
`client.php?signin` give): everything the page shows, and each change it makes, as JSON. No token, and nothing of any
other account: it answers for the account the cookie signs in as.

| Method | Address | What it answers or does |
|:---|:---|:---|
| GET | `/opendmtq/me.php?json` | `account` (`id`, `owner`, `admin`, `note`, `made`, `last_in`, `this_in`, `player` with its `id`, `name` and `page`, `password` (`false` for an account that has none on this server), `sign_in` (the sign-in services it signs in with, each with its `name` and the ID `as` which it knows the player), `language`); for an account linked to its game player also `player` (`id`, `name`, `charts`, `total`), `game` (`level`, `exp`, `mpoint` for MAX POINT, `q` for Q POINT, `items` with the levels of `fp`, `gr` and `ab`, `owned`, `equipped` with the item numbers of `character`, `addon`, `note` and `skin`, 0 for none, and `equipped_names` with their names as the game shows them in the page's language, `""` for none or where the client's tables give no name), `achievements` (`held`, each with `id`, `words`, `points` and `at`; `count` and `points` of all), `ranks` (`all`, `total`, `month`, `score`) and `broadcasts` (`switch`, `on_air`, `recordings`, `seconds`, `newest`; `null` while broadcasts are off for the server). `null` in their place for an account with no game player |
| GET | `/opendmtq/me.php?json&tab=plays&page=N` | `plays`: a page of the player's plays, newest first, 50 to a page: `page`, `pages`, `total` and `items`, each with `chart`, `song`, `title`, `chart_name`, `score`, `grade`, `accuracy`, `keys`, `record` and `at` |
| GET | `/opendmtq/me.php?json&tab=records&page=N` | `records`: a page of the player's best records, best score first, with `all_combo`, `perfect` and `set_at` in place of `record` and `at` |
| GET | `/opendmtq/me.php?json&tab=quests` | `quests`: `now`, the player's quest in each place the server uses (`place`: `weekly`, `game` or `level`; `id`, `name`, `text`, `level`, `goals` each with `line`, `have` and `need`, `gifts` each with `type`, `value` and `words`, `done`, `until` when its time is over, `next` when the place's next one comes after a done one, `from_level` for one that waits for that level, all three `null` where there is none), and `finished`: `total` and the newest twelve `items` (`id`, `name`, `gifts`, `at`) |
| GET | `/opendmtq/me.php?json&tab=mail&page=N` | `mail`: a page of the player's mails, opened, waiting and missed, newest first, 12 to a page: `page`, `pages`, `total`, `unopened` and `items`, each with `id`, `line`, `text`, `gift` (`type`, `value`, `words`, or `null`), `picture` (`src`, `width`, `height`, or `null`; its address answers the same cookie alone), `at`, `until`, `missed` (`true` for one whose time was over before it was opened: it is in the list for 90 days more and cannot be opened), `opened` (when, `null` for one that was not) and `how` (`game` or `site`) |
| GET | `/opendmtq/me.php?json&tab=locks` | `locks`: every song, chart and item closed to the player now, each with `kind`, `id`, `name`, `words` (what opens it), `until` (when it opens to everybody, or `null`) and `conditions`, each with `words`, `have`, `need` (`null` where nothing is counted), `met` and `can_pay` |
| POST | `/opendmtq/me.php?json&do=mail` | Field `id`: that mail opened, its gift given once. Answers `{"done": "mail", "mail": {...}, "unopened": N}` |
| POST | `/opendmtq/me.php?json&do=password` | Fields `current`, `password` and `password2`: the password changed. Every other sign-in of the account ends (the PC client's too), this cookie is made again and stays |
| POST | `/opendmtq/me.php?json&do=id` | Fields `id` and `current`: the ID changed. The game player, and with it the plays, records and broadcasts, stay; the account's API tokens follow it. Every other sign-in ends, this cookie is made again |
| POST | `/opendmtq/me.php?json&do=signout` | Every other sign-in of the account ends; this cookie is made again and stays |

The words are in the page's language (the cookie `opendmtq_lang`, `ko` or `en`), the times Unix times. A change of the account
answers `{"done": "<what>", "account": {...}}` with the account as it is now. Its fields come as a form
(`application/x-www-form-urlencoded`) or as a JSON object (`Content-Type: application/json`). A refusal answers
`{"error": {"code", "message", "field"}}`, where `field` names the field it is about (empty for none):

| Status | Code | When |
|:---|:---|:---|
| 400 | `missing_field`, `bad_password`, `password_mismatch`, `bad_id`, `bad_json` | A field empty, a password not 6 to 64 characters (10 to 64 for an account with admin rights), the two new ones not the same, an ID not 3 to 20 Latin letters, digits and `. _ -`, a body that is no JSON object |
| 401 | `wrong_password` | Not the account's current password. It counts toward the sign-in's limit, and takes a second |
| 403 | `signin`, `cross_site` | No cookie that signs in; a change sent from another site's page |
| 404 | `unknown`, `mail_not_found` | A change it does not know: `do` is `password`, `id`, `signout` or `mail`; a mail that is not the player's, was opened already, was taken back or is over |
| 409 | `id_taken`, `same_id`, `owner_account`, `no_password` | Another account's ID in any letter case, or the owner's (said only after the right password, and counted toward the sign-in's limit as a wrong one); the ID it has; the server's own account, whose password is changed on the admin pages' Server page; an account that has no password on this server: the one it signs in with is its sign-in service's |
| 429 | `throttled` | Too many wrong passwords from this address lately, as at the sign-in (`Retry-After: 600`) |
| 503 | `not_saved` | The server could not write its database just then |

```sh
# Sign in once, keeping the cookie; then MY PAGE's facts, and a new password.
curl -s -c jar -d user=sena -d password=old-password "$SITE/opendmtq/login.php" -o /dev/null
curl -s -b jar "$SITE/opendmtq/me.php?json"
curl -s -b jar -c jar -d current=old-password -d password=new-password -d password2=new-password "$SITE/opendmtq/me.php?json&do=password"
```

<!-- reference: made from tools/opendmtq_tools/admin/api_routes.py -->

## Reference

Every route, by the page it belongs to. Paths are under `/opendmtq/api/v1`. Every route needs a token except `GET /openapi.json`; the scope column says which. Besides its own refusals, every route can answer `401`, `429` and `503` as [Errors](#errors) says, and a route of the write scope `403` to a read token.

### Status

The status page: the game server, the numbers, the machine.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /openapi.json`](#get-openapijson) | none | This API's OpenAPI 3.1 document. No token: it holds no data. |
| [`GET /status`](#get-status) | read | What the status page says: the game server, the numbers, the backups, the app, the disk, what needs a look. |
| [`GET /status/health`](#get-statushealth) | read | The game server's health, asked now. |
| [`GET /status/machine`](#get-statusmachine) | read | The machine's processors, memory, disk and load, now and over the last day. |
| [`GET /status/activity`](#get-statusactivity) | read | What the status page's charts draw: plays by day and by hour, who plays most, the most played songs, records by grade. |
| [`DELETE /status/database-lost`](#delete-statusdatabase-lost) | write | Takes a database found gone at the server's last start as it is: the status page's line of it goes, and the server goes on with the new database it made then. |

#### `GET /openapi.json`

This API's OpenAPI 3.1 document. No token: it holds no data.

Answer: `200` with the OpenAPI document.

#### `GET /status`

What the status page says: the game server, the numbers, the backups, the app, the disk, what needs a look.

Answer: `200` with [StatusFacts](#statusfacts).

#### `GET /status/health`

The game server's health, asked now. 200 while it answers that all is well, 503 otherwise: a monitor can go by the status alone.

Answer: `200` with [Health](#health).

Refusals:

- `503 server_down`: The game server does not answer.
- `503 server_unwell`: It answers that something is wrong (the message says what).

#### `GET /status/machine`

The machine's processors, memory, disk and load, now and over the last day.

Answer: `200` with [Machine](#machine).

#### `GET /status/activity`

What the status page's charts draw: plays by day and by hour, who plays most, the most played songs, records by grade.

Answer: `200` with [Activity](#activity).

#### `DELETE /status/database-lost`

Takes a database found gone at the server's last start as it is: the status page's line of it goes, and the server goes on with the new database it made then. The status page offers it where no backup of this server's brings the data back; a restore that does takes the line away by itself.

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 not_lost`: No database was found gone at the server's last start.

### Jobs

Work that runs in the background: app builds, imports, restores.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /jobs`](#get-jobs) | read | The jobs this service keeps: its last twenty, and every one running. |
| [`GET /jobs/{job}`](#get-jobsjob) | read | One job: whether it runs, is done or failed, its output, why it failed. |

#### `GET /jobs`

The jobs this service keeps: its last twenty, and every one running. Jobs live in the admin service's memory: a restart of it forgets them.

Answer: `200` with [JobList](#joblist).

#### `GET /jobs/{job}`

One job: whether it runs, is done or failed, its output, why it failed.

Parameters:

- `job` (path, string): A job's id, as the answer that started it gives it.

Answer: `200` with [JobAnswer](#jobanswer).

Refusals:

- `404 job_not_found`: No such job: the server keeps every running job and the newest twenty that ended.

### App

The App page: the app on offer, its builds, the way players get it.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /app`](#get-app) | read | The app players get: its build, whether it is right for this server, a build running now. |
| [`GET /app/windows`](#get-appwindows) | read | The installer for Windows as the site hands it to computers, set up for this server (its address on the installer's end). |
| [`GET /app/windows/updates`](#get-appwindowsupdates) | read | The PC client's updates the site hands out to the launchers that play on this server, and what the builder refused. |
| [`POST /app/play-here`](#post-appplay-here) | write | Installs the PC client on the server PC and opens it, as the App page's Play on this PC does. |
| [`GET /app/icon`](#get-appicon) | read | The launcher icon of the app on offer, as the builder kept it. |
| [`GET /builds`](#get-builds) | read | Every build of the app, newest first. |
| [`POST /builds`](#post-builds) | write | Starts a build of the app, as the App page's buttons do. |
| [`GET /builds/{file}`](#get-buildsfile) | read | One build. |
| [`GET /builds/{file}/download`](#get-buildsfiledownload) | read | One build's APK. |
| [`DELETE /builds/{file}`](#delete-buildsfile) | write | Deletes a build. |
| [`POST /builds/prune`](#post-buildsprune) | write | Deletes every build but the one the site offers. |
| [`GET /invite`](#get-invite) | read | The download page by the address all phones use, as the message to a new player has it. |
| [`GET /invite/qr`](#get-inviteqr) | read | The download page's QR code. |

#### `GET /app`

The app players get: its build, whether it is right for this server, a build running now.

Answer: `200` with [AppOnOffer](#apponoffer).

#### `GET /app/windows`

The installer for Windows as the site hands it to computers, set up for this server (its address on the installer's end). Whole, or the part a broken download asks for to go on, as the site hands it out: it says `Accept-Ranges: bytes` and a strong `ETag`, which covers the server's details on the installer's end as well as the installer. `Range: bytes=first-last` (or `first-`, or `-count` for the last bytes) asks for one part, answered 206 with its `Content-Range`; with `If-Range`, only while the ETag is the same (else the whole, 200). `If-Match` with another ETag is 412. Several parts in one Range get the whole.

Answer: `200` with the file itself (`application/vnd.microsoft.portable-executable`), or `206` with the part a Range header asks for.

Refusals:

- `404 not_found`: This server keeps no installer for Windows.
- `412 precondition_failed`: `If-Match` names another file than this server hands out now (another installer, or other details on its end): download it again from the start.
- `416 range_not_satisfiable`: The part asked for begins past the end; `Content-Range: bytes */length` says the length.

#### `GET /app/windows/updates`

The PC client's updates the site hands out to the launchers that play on this server, and what the builder refused. Those of the installer's version, at `/updates/<file>` on the server's one port, with no sign-in: a launcher asks there before GitHub's releases and takes nothing the OpenDMTQ project did not sign.

Answer: `200` with [PcClientUpdates](#pcclientupdates).

#### `POST /app/play-here`

Installs the PC client on the server PC and opens it, as the App page's Play on this PC does. From the server PC itself only, on the Windows bundle: the installer this server keeps, set up for this server with the token's admin's ID on its end, runs with `--silent` for the Windows user the server runs as, and the launcher opens with this server and that ID filled in to sign in (never a password). With the PC client installed already, its launcher opens the same way. The job's log says what it did.

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `403 not_this_pc`: The call does not come from the server PC itself (loopback, or one of its own addresses).
- `404 not_windows`: The server runs on Linux or macOS, or in Docker: the message says how to play from a Windows PC.
- `404 no_installer`: The PC client is not installed here and this server keeps no installer for Windows.
- `409 busy`: Play on this PC runs already.

#### `GET /app/icon`

The launcher icon of the app on offer, as the builder kept it.

Answer: `200` with the file itself (`image/png`).

Refusals:

- `404 not_found`: No icon is kept.

#### `GET /builds`

Every build of the app, newest first.

Answer: `200` with [BuildList](#buildlist).

#### `POST /builds`

Starts a build of the app, as the App page's buttons do. Without host, for this server's address: the build the site then offers. With another address, a build kept for download that the site does not offer (for a test on another network).

Body (JSON):

- `host` (string, optional): The address to build for, as typed or pasted from a browser (host or host:port). Empty or left out: this server's.

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `400 bad_host`: Not an address.
- `409 build_running`: A build runs already.
- `409 busy`: An import runs, or the server's own build at its start (the message says which).
- `409 no_client`: No client to build from in data/apk/base.

#### `GET /builds/{file}`

One build.

Parameters:

- `file` (path, string): A build's file name, as the list of builds gives it (opendmtq-phone-app-&lt;date&gt;-android-&lt;address&gt;.apk).

Answer: `200` with [BuildAnswer](#buildanswer).

Refusals:

- `404 build_not_found`: No such build.

#### `GET /builds/{file}/download`

One build's APK.

Parameters:

- `file` (path, string): A build's file name, as the list of builds gives it (opendmtq-phone-app-&lt;date&gt;-android-&lt;address&gt;.apk).

Answer: `200` with the file itself (`application/vnd.android.package-archive`).

Refusals:

- `404 not_found`: No such build.

#### `DELETE /builds/{file}`

Deletes a build.

Parameters:

- `file` (path, string): A build's file name, as the list of builds gives it (opendmtq-phone-app-&lt;date&gt;-android-&lt;address&gt;.apk).

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 build_not_found`: No such build.
- `409 on_offer`: It is the one the site offers.

#### `POST /builds/prune`

Deletes every build but the one the site offers.

Answer: `200` with [Pruned](#pruned).

Refusals:

- `409 build_running`: A build runs.
- `409 offer_unknown`: It cannot be told which build is on offer.

#### `GET /invite`

The download page by the address all phones use, as the message to a new player has it.

Answer: `200` with [Invite](#invite).

#### `GET /invite/qr`

The download page's QR code.

Answer: `200` with the file itself (`image/svg+xml`).

Refusals:

- `404 not_found`: No QR code yet: the builder makes it with the app.

### Songs

The Songs page.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /songs`](#get-songs) | read | Every song, hidden ones too, with where it came from and its plays. |
| [`POST /songs`](#post-songs) | write | Adds a song package (a .zip, 300 MB at most). |
| [`GET /songs/{song}`](#get-songssong) | read | One song. |
| [`POST /songs/{song}/hide`](#post-songssonghide) | write | Hides a song from the game's song list and the site. |
| [`POST /songs/{song}/show`](#post-songssongshow) | write | Shows a hidden song again. |
| [`DELETE /songs/{song}`](#delete-songssong) | write | Removes an added song. The game's own songs can only be hidden. |

#### `GET /songs`

Every song, hidden ones too, with where it came from and its plays.

Answer: `200` with [SongList](#songlist).

#### `POST /songs`

Adds a song package (a .zip, 300 MB at most). Its files are checked before the song is added, as on the Songs page ([songs.md](songs.md)).

Upload (multipart/form-data): `package`, the song package (.zip).

Answer: `201` with [SongAnswer](#songanswer).

Refusals:

- `400 no_package`: No .zip in the package field.
- `413 too_large`: Over 300 MB.
- `422 package_refused`: A file of it fails its checks (the message says which, and why).
- `500 song_action_failed`: It could not be added for another reason (the message says why).

#### `GET /songs/{song}`

One song.

Parameters:

- `song` (path, integer): A song's id.

Answer: `200` with [SongAnswer](#songanswer).

Refusals:

- `404 song_not_found`: No such song.

#### `POST /songs/{song}/hide`

Hides a song from the game's song list and the site. Phones get the new list at their next start.

Parameters:

- `song` (path, integer): A song's id.

Answer: `200` with [SongHidden](#songhidden).

Refusals:

- `404 song_not_found`: No such song.
- `500 song_action_failed`: The song list could not be made with it (nothing changed).

#### `POST /songs/{song}/show`

Shows a hidden song again. A song that is not there is no error: its old flag is taken away.

Parameters:

- `song` (path, integer): A song's id.

Answer: `200` with [SongHidden](#songhidden).

Refusals:

- `500 song_action_failed`: The song list could not be made with it (nothing changed).

#### `DELETE /songs/{song}`

Removes an added song. The game's own songs can only be hidden.

Parameters:

- `song` (path, integer): A song's id.

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 song_not_found`: No such song.
- `409 not_added`: One of the game's own songs.
- `500 song_action_failed`: The song list could not be made without it.

### Maintenance

The Notices page's maintenance card: the in-game notice.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /maintenance`](#get-maintenance) | read | The in-game maintenance notice: on or off, and what it says. |
| [`PUT /maintenance`](#put-maintenance) | write | Turns the notice on, or changes what it says while it is on. |
| [`DELETE /maintenance`](#delete-maintenance) | write | Turns the notice off. |

#### `GET /maintenance`

The in-game maintenance notice: on or off, and what it says.

Answer: `200` with [Notice](#notice).

#### `PUT /maintenance`

Turns the notice on, or changes what it says while it is on. Players then see it when the game starts, and cannot play; the site shows it too. A player already in the game is told between songs, and told again with each new message.

Body (JSON):

- `message` (string, optional): What it says, 200 characters at most (a line break is one). Empty or left out: the usual words.

Answer: `200` with [Notice](#notice).

Refusals:

- `400 message_too_long`: The message is longer than 200 characters.

#### `DELETE /maintenance`

Turns the notice off. Players in the game who were told of it are told between songs that it is over.

Answer: `200` with [Notice](#notice).

### Notice

The Notices page's notice on the site: one line at the top of every page of the players' site.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /notice`](#get-notice) | read | The notice on the site: what it says, whether it is up, when it ends. |
| [`PUT /notice`](#put-notice) | write | Puts the notice up, or gives it new words or a new end. |
| [`DELETE /notice`](#delete-notice) | write | Takes the notice down. |

#### `GET /notice`

The notice on the site: what it says, whether it is up, when it ends.

Answer: `200` with [SiteNotice](#sitenotice).

#### `PUT /notice`

Puts the notice up, or gives it new words or a new end. Everyone signed in sees it at the top of every page of the site at once. A visitor who closed it sees it again on their next visit, and when its words change. Its whitespace, line breaks too, becomes single spaces.

Body (JSON):

- `text` (string): What it says: one line of up to 200 characters.
- `until` (integer, or null, optional): When it ends by itself (Unix time). Null or left out: no end.

Answer: `200` with [SiteNotice](#sitenotice).

Refusals:

- `400 notice_empty`: No words, or only spaces.
- `400 notice_too_long`: Longer than 200 characters.
- `400 notice_not_text`: Characters that cannot be shown (control or formatting characters).
- `400 notice_end_past`: The end has come already.
- `400 notice_end_far`: The end is more than ten years away.

#### `DELETE /notice`

Takes the notice down. No notice to take down is no error: the answer says there is none.

Answer: `200` with [SiteNotice](#sitenotice).

### Webhooks

The Notices page's Discord and Slack card: the chats the server sends messages to.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /webhooks`](#get-webhooks) | read | Every chat the server sends messages to, with how its last message went. |
| [`POST /webhooks`](#post-webhooks) | write | Adds a webhook, as the card's Add does. |
| [`PUT /webhooks/{webhook}`](#put-webhookswebhook) | write | Changes what a webhook hears of and its language, as the card's Save does. |
| [`DELETE /webhooks/{webhook}`](#delete-webhookswebhook) | write | Deletes a webhook, and its messages waiting. |
| [`POST /webhooks/{webhook}/test`](#post-webhookswebhooktest) | write | Sends a test message now, as the card's Send a test does. |

#### `GET /webhooks`

Every chat the server sends messages to, with how its last message went.

Answer: `200` with [WebhookList](#webhooklist).

#### `POST /webhooks`

Adds a webhook, as the card's Add does. Its chat hears of what it takes from the next look on (every few seconds), nothing of what happened before.

Body (JSON):

- `url` (string, 1000 characters at most): The webhook's address, http or https (Discord's or Slack's, or any chat that takes Slack's).
- `language` (string, optional): The language of its messages. Left out: English. One of `en`, `ko`.
- `events` (list of string, optional): What it hears of (Webhook's events). Left out: all of them.

Answer: `201` with [WebhookAnswer](#webhookanswer).

Refusals:

- `400 bad_url`: No address of a webhook: another scheme, a name or password in it, spaces, too long, Discord's ending for GitHub's events, or the server itself or its network link's own address (loopback, link-local).
- `400 bad_events`: No events, or one this server does not know.
- `409 webhook_taken`: A webhook with that address is here already.

#### `PUT /webhooks/{webhook}`

Changes what a webhook hears of and its language, as the card's Save does.

Parameters:

- `webhook` (path, integer): A webhook's id, as the list of webhooks gives it.

Body (JSON):

- `language` (string, optional): The language of its messages. One of `en`, `ko`.
- `events` (list of string, optional): What it hears of.

Answer: `200` with [WebhookAnswer](#webhookanswer).

Refusals:

- `404 webhook_not_found`: No such webhook.
- `400 bad_events`: No events, or one this server does not know.

#### `DELETE /webhooks/{webhook}`

Deletes a webhook, and its messages waiting.

Parameters:

- `webhook` (path, integer): A webhook's id, as the list of webhooks gives it.

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 webhook_not_found`: No such webhook.

#### `POST /webhooks/{webhook}/test`

Sends a test message now, as the card's Send a test does. It waits for the chat's answer (five seconds at most) and says how it went; the webhook's last result is this one's.

Parameters:

- `webhook` (path, integer): A webhook's id, as the list of webhooks gives it.

Answer: `200` with [WebhookTest](#webhooktest).

Refusals:

- `404 webhook_not_found`: No such webhook.

### Server

The Server page: the server's state, stopping and restarting it, the repair, its data, and uninstalling it.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /server`](#get-server) | read | The server as the Server page shows it: how it is installed, its address, what this API can do with it there, and its data part by part. |
| [`POST /server/stop`](#post-serverstop) | write | Stops the server, as the Server page's Stop the server does. |
| [`POST /server/restart`](#post-serverrestart) | write | Restarts the server, as the Server page's Restart does. |
| [`POST /server/port`](#post-serverport) | write | Moves the server to another port, as the Server page's Move to this port does. |
| [`POST /server/moved-80/close`](#post-servermoved-80close) | write | Closes the notice of the move off port 80, as its Done on the Server page does. |
| [`POST /server/name`](#post-servername) | write | Changes the server's name in the app's title, as the Server page's Change the name does. |
| [`POST /server/password`](#post-serverpassword) | write | Changes the owner's password, as the Server page's Change the password does. |
| [`POST /server/repair`](#post-serverrepair) | write | Checks and repairs the server, as the Server page's Check and repair does. |
| [`GET /server/data`](#get-serverdata) | read | The server's data, part by part, with how much each holds. |
| [`POST /server/data/delete`](#post-serverdatadelete) | write | Deletes parts of the server's data, as the Server page's Delete does. |
| [`POST /server/uninstall`](#post-serveruninstall) | write | Uninstalls the server, as the Server page's Uninstall does. |

#### `GET /server`

The server as the Server page shows it: how it is installed, its address, what this API can do with it there, and its data part by part.

Answer: `200` with [ServerState](#serverstate).

#### `POST /server/stop`

Stops the server, as the Server page's Stop the server does. A host install and the Windows bundle only. Every part stops, these pages and the API too: the answer comes first.

Answer: `202` with [Stopping](#stopping).

Refusals:

- `404 host_only`: Not a host install: stop it with ./opendmtq down or Kubernetes.
- `500 stop_failed`: The stop could not be asked for (the message says why).

#### `POST /server/restart`

Restarts the server, as the Server page's Restart does. A host install and the Windows bundle only. Every part stops and starts again with the settings in .env as they are now, the API too: the answer comes first, and `GET /status` answers again within seconds.

Answer: `202` with [ServerRestarting](#serverrestarting).

Refusals:

- `404 host_only`: Not a host install: ./opendmtq restart, or Kubernetes' rollout restart.
- `500 restart_failed`: The restart could not be asked for (the message says why).

#### `POST /server/port`

Moves the server to another port, as the Server page's Move to this port does. A host install and the Windows bundle only. LISTEN_PORT and the port in PUBLIC_HOST in .env: the server answers there from its next start (POST /server/restart makes it now), when the app is built again for the new address and the site's download page tells players to install it over the old one. An internet address that names a router's own port stays, with the app: LISTEN_PORT moves alone, and the answer names the router's forward to the new port. The port it serves takes back a move waiting for the next start.

Body (JSON):

- `port` (integer): The new port, 1 to 65535.

Answer: `200` with [PortMoved](#portmoved).

Refusals:

- `400 bad_port`: Not a port from 1 to 65535.
- `409 same_port`: The server is on that port already.
- `409 port_taken`: Another program holds that port on this computer.
- `409 port_not_allowed`: This computer keeps that port from the user the server runs as (below 1024).
- `409 by_command`: Docker Compose or Kubernetes: the command line moves the server (the message names the command).

#### `POST /server/moved-80/close`

Closes the notice of the move off port 80, as its Done on the Server page does. The Server page and the Status page show it, with the router's forward to set for an internet address, until it is closed or a month after the move.

Answer: `200` with [Closed](#closed).

Refusals:

- `404 no_move`: No open notice of a move off port 80.
- `500 close_failed`: It could not be noted (the message says why).

#### `POST /server/name`

Changes the server's name in the app's title, as the Server page's Change the name does. A host install and the Windows bundle only. SERVER_NAME in .env: the server takes it at its next start (POST /server/restart makes it now), when the app is built again with it. Phones keep working with the app they have, which calls the same address. With Docker Compose `./opendmtq name <name>` changes it, on Kubernetes the chart's serverName (the refusal names the command).

Body (JSON):

- `name` (string, 80 characters at most): The new name: at most 80 characters, without quotes, $, #, \ or `. Empty: the address names the app.

Answer: `200` with [Renamed](#renamed).

Refusals:

- `400 bad_name`: Longer than 80 characters, with a character that cannot be printed, or with a quote, $, #, \ or `.
- `409 same_name`: The server has that name from its next start already.
- `409 by_command`: Docker Compose or Kubernetes: the command line changes it (the message names the command).
- `500 name_failed`: .env could not be written: nothing changed.

#### `POST /server/password`

Changes the owner's password, as the Server page's Change the password does. A host install and the Windows bundle, with a token of the owner's own: ADMIN_PASSWORD in .env, taken at once by the admin pages and this API (the owner's tokens keep working), the owner's sign-in for the players' site written again with it, and every sign-in of the owner's made with the old one ended. With Docker Compose `./opendmtq password` changes it, on Kubernetes the Secret (the refusal names the commands).

Body (JSON):

- `password` (string, 64 characters at most): The new password: 10 to 64 characters, without spaces, quotes, $, #, \ or `.

Answer: `200` with [PasswordChanged](#passwordchanged).

Refusals:

- `400 missing_password`: No password.
- `400 bad_password`: Not 10 to 64 characters, or with a space, a quote, $, #, \ or `.
- `403 owner_only`: The token is not the owner's: only the owner changes the owner's password.
- `409 by_command`: Docker Compose or Kubernetes: the command line changes it (the message names the commands).
- `500 password_failed`: .env or the players' site's copy of the password could not be written: nothing changed (the message says which).

#### `POST /server/repair`

Checks and repairs the server, as the Server page's Check and repair does. Its folders, the database's integrity, the owner's sign-in for the players' site, the song list, the site's look kept here, the phone app (built again when it is missing or for another address) and the program's own files against the install's list of them. The job's log says what each step found and did.

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `409 busy`: An import or an app build runs (the message says which).

#### `GET /server/data`

The server's data, part by part, with how much each holds.

Answer: `200` with [DataParts](#dataparts).

#### `POST /server/data/delete`

Deletes parts of the server's data, as the Server page's Delete does. A backup comes first unless `backup` is false, and stays whatever else goes. With the part database, the players, their records, quests and mails and the site's accounts go, and the server stays as its owner set it up: locks, quests, prices, the game's and the broadcasts' settings, mails for new players, planned mails, webhooks, the API's tokens and the sign-in services. A recording still being made stays. The job's log says what went.

Body (JSON):

- `parts` (list of string): The parts to delete: any of database, recordings, songs, apps, backups, logs, game.
- `backup` (boolean, optional): Make a backup first (default true).
- `confirm` (string): The word that confirms it: delete.

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `400 no_parts`: No part, or none this server has (the message says which ones there are).
- `400 not_confirmed`: confirm is not the word.
- `409 busy`: An import or an app build runs (the message says which).

#### `POST /server/uninstall`

Uninstalls the server, as the Server page's Uninstall does. A host install and the Windows bundle only. The server stops, then its program removes itself: the folder (all but data/ and .env with keep_data), and what it set up on the computer. The answer comes first; nothing answers afterwards.

Body (JSON):

- `keep_data` (boolean, optional): Keep the data folder and .env (default false).
- `confirm` (string): The word that confirms it: uninstall.

Answer: `202` with [Uninstalling](#uninstalling).

Refusals:

- `400 not_confirmed`: confirm is not the word.
- `404 host_only`: Not a host install: ./opendmtq uninstall, or helm uninstall.
- `500 uninstall_failed`: The uninstall could not be asked for (the message says why).

### Settings

The Server page's Settings card: every server setting, its value and where it comes from; the Monitoring tile's settings, which these pages keep.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /settings`](#get-settings) | read | Every server setting, its value and where it comes from. |
| [`PUT /settings/{name}`](#put-settingsname) | write | Keeps a behaviour setting, as Save in the Monitoring tile's Set the figures does. |
| [`DELETE /settings/{name}`](#delete-settingsname) | write | A behaviour setting back to its default. |

#### `GET /settings`

Every server setting, its value and where it comes from. As ./opendmtq settings lists them: the registry's settings (server/schema/settings.json) with the value each has now (a secret's as set or not, an address without its password) and its source: the process's environment, .env, the Helm chart's values, these pages (the behaviour settings they keep in the database), or nothing.

Answer: `200` with [SettingList](#settinglist).

#### `PUT /settings/{name}`

Keeps a behaviour setting, as Save in the Monitoring tile's Set the figures does. METRICS (on, off), METRICS_FROM (local, lan, token), LOG_FORMAT (text, json) and LOG_LEVEL (info, debug, warning), kept in the database for every part (./opendmtq settings set NAME VALUE). The figures' settings count at the next request; the logs' at once in the admin service. A setting the environment, .env or the chart sets counts over these pages and is not changed here.

Parameters:

- `name` (path, string): A setting's key, as GET /settings lists it.

Body (JSON):

- `value` (string, 32 characters at most): Its new value, one of its choices.

Answer: `200` with [SettingChanged](#settingchanged).

Refusals:

- `400 bad_value`: A value the setting does not take.
- `404 no_setting`: No setting has that name.
- `409 connection`: A connection setting: its own route changes it (the message names it).
- `409 setting_fixed`: The environment, .env or the Helm chart sets it, which counts over these pages.
- `500 not_kept`: The database could not keep it.

#### `DELETE /settings/{name}`

A behaviour setting back to its default. ./opendmtq settings unset NAME.

Parameters:

- `name` (path, string): A setting's key, as GET /settings lists it.

Answer: `200` with [SettingChanged](#settingchanged).

Refusals:

- `404 no_setting`: No setting has that name.
- `409 connection`: A connection setting: its own route changes it (the message names it).
- `409 setting_fixed`: The environment, .env or the Helm chart sets it, which counts over these pages.
- `500 not_kept`: The database could not keep it.

### Database

The Settings card's Database tile: which database the server keeps its data in, a test, a change of how it is reached, a move to another, the migrations, a dump.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /server/database`](#get-serverdatabase) | read | The server's database, as the Database tile shows it. |
| [`PUT /server/database`](#put-serverdatabase) | write | Reaches the same database another way, as the Database tile's Change the database does with How this database is reached. |
| [`POST /server/database/test`](#post-serverdatabasetest) | write | Tests the server's database, or another, as Test the connection in the Database tile's details does, and the check in Change the database's steps. |
| [`POST /server/database/move`](#post-serverdatabasemove) | write | Moves the server's data to another database, as the Database tile's Change the database does with Move to another database. |
| [`POST /server/database/migrate`](#post-serverdatabasemigrate) | write | Runs the migrations on the server's database. |
| [`GET /server/database/dump`](#get-serverdatabasedump) | write | The server's database as a canonical dump. |

#### `GET /server/database`

The server's database, as the Database tile shows it. ./opendmtq db: which kind and version, where it is, how it is reached (never a password), its state and why it cannot be reached, its size, plays and players.

Answer: `200` with [Database](#database).

#### `PUT /server/database`

Reaches the same database another way, as the Database tile's Change the database does with How this database is reached. A host install and the Windows bundle only (./opendmtq db set elsewhere). Its password, its encryption, the authority's certificate, a client certificate and its key (paths on the server PC, "" to take one away), the key's password, the time limits, the game server's connections: tested first, written to .env (a password into a file of data/secrets that .env names), and the server restarts with them. The fields left out stay as they are.

Body (JSON):

- `password` (string, optional, 512 characters at most): The account's new password.
- `tls` (string, optional): Its encryption. One of `prefer`, `off`, `on`, `verify`.
- `ca` (string, optional, 1024 characters at most): The authority's certificate, a path on the server PC; "" for the system's.
- `cert` (string, optional, 1024 characters at most): A client certificate, a path on the server PC; "" for none.
- `key` (string, optional, 1024 characters at most): Its key, a path on the server PC; "" for none.
- `key_password` (string, optional, 512 characters at most): The key's password, for an encrypted key.
- `connect_timeout` (integer, optional): Seconds to connect.
- `lock_timeout` (integer, optional): Seconds to wait for another write.
- `statement_timeout` (integer, optional): Seconds for a query (0: none).
- `persistent` (boolean, optional): True: each of the game server's processes keeps one connection.

Answer: `202` with [SettingApplied](#settingapplied).

Refusals:

- `400 bad_pem`: A file that is not a certificate or a key, an ended certificate, a key that is not the certificate's (the message says which).
- `409 by_command`: Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command.
- `409 sqlite`: The server keeps its data in SQLite: nothing of this is a file's.
- `409 db_unreachable`: With these settings the database cannot be used (nothing changed; the message says why).
- `409 another`: These settings reach another database: POST /server/database/move moves the data there.

#### `POST /server/database/test`

Tests the server's database, or another, as Test the connection in the Database tile's details does, and the check in Change the database's steps. Without url, the server's own: whether it answers, and how fast. With url (DATABASE_URL's forms: sqlite:, mysql://, mariadb://, postgres://), whether that database answers and could take this server's data: its version, the account's rights (making, changing and dropping a table there), whether it takes writes and what it holds (./opendmtq db test [URL]).

Body (JSON):

- `url` (string, optional, 2048 characters at most): Another database's address.
- `password` (string, optional, 512 characters at most): Its account's password.
- `tls` (string, optional): Its encryption, where the address names none. One of `prefer`, `off`, `on`, `verify`.
- `ca` (string, optional, 1024 characters at most): The authority's certificate, a path on the server PC.
- `cert` (string, optional, 1024 characters at most): A client certificate, a path on the server PC.
- `key` (string, optional, 1024 characters at most): Its key, a path on the server PC.
- `key_password` (string, optional, 512 characters at most): The key's password.

Answer: `200` with [DatabaseTest](#databasetest).

Refusals:

- `400 bad_address`: An address that names nothing a server can open (the message says what).
- `400 bad_pem`: A file that is not a certificate or a key, or a key that is not the certificate's.

#### `POST /server/database/move`

Moves the server's data to another database, as the Database tile's Change the database does with Move to another database. A host install and the Windows bundle only (./opendmtq db move URL elsewhere). A job: the new database tested, this server's data checked (values the new one would refuse stop it before anything is written), the maintenance notice on where players could start a song, the new database prepared by the migrations, another server's data there kept in a backup of the Backups page when replace asks to replace it, every table copied and both held to the same dump (rows that changed meanwhile copied again, the last time with the old database taking no write until the restart), DATABASE_URL in .env, and the server restarts on it; its start ends the maintenance notice. With use_data, a server with nothing of its own yet (no player, play, account or webhook) takes another server's data there as it is: nothing copied, the database prepared and the server started on it. The data in the old one stays as it was; whatever stops the move leaves the server on it.

Body (JSON):

- `url` (string, 2048 characters at most): The new database's address (DATABASE_URL's forms; sqlite: alone for this install's own file).
- `password` (string, optional, 512 characters at most): Its account's password.
- `tls` (string, optional): Its encryption, where the address names none. One of `prefer`, `off`, `on`, `verify`.
- `ca` (string, optional, 1024 characters at most): The authority's certificate, a path on the server PC.
- `cert` (string, optional, 1024 characters at most): A client certificate, a path on the server PC.
- `key` (string, optional, 1024 characters at most): Its key, a path on the server PC.
- `key_password` (string, optional, 512 characters at most): The key's password.
- `replace` (boolean, optional): Replace another OpenDMTQ server's data there, a backup of it made first (default false).
- `use_data` (boolean, optional): Use another OpenDMTQ server's data there as it is: a server with nothing of its own only (default false).

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `400 bad_address`: An address that names nothing a server can open.
- `400 bad_pem`: A file that is not a certificate or a key, or a key that is not the certificate's.
- `409 by_command`: Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command.
- `409 db_source`: The server's own database cannot be copied now (the message says why).
- `409 same_database`: The server keeps its data there already.
- `409 db_unreachable`: The new database could not be reached: no answer, or its encryption or certificates refused (the message says why).
- `409 db_login`: The user or the password is not right.
- `409 db_privileges`: The account may not make tables there.
- `409 db_version`: An older server than this release works with.
- `409 db_newer`: A newer release prepared it.
- `409 db_read_only`: It takes no writes (a replica).
- `409 db_other_data`: It holds tables that are not OpenDMTQ's.
- `409 db_not_empty`: It holds another OpenDMTQ server's data: replace makes the move replace it, after a backup of it; on a server with nothing of its own, use_data uses it as it is.
- `409 db_not_used`: use_data on a server with data of its own (only replace goes there).
- `409 db_in_use`: Another OpenDMTQ server is running on it (its worker renewed its lease there a moment ago): nothing there changes.
- `409 move_running`: A move, a restore or a backup works with the server's data now.

#### `POST /server/database/migrate`

Runs the migrations on the server's database. A job: setup-db.php --migrate-only, as every part's start runs it (./opendmtq db migrate).

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `409 no_php`: PHP's command line, which prepares a database, is not on this PC.

#### `GET /server/database/dump`

The server's database as a canonical dump. Every table of the schema in its key's order, one JSON line a row (./opendmtq db dump FILE): two databases hold the same data when their dumps are the same bytes. The server's secrets are in it by their SHA-256 alone (its keys, sessions and one-time links as each table's digest; password and token hashes, the game's sign-in keys and webhooks' addresses value by value): a write token's alone.

Answer: `200` with the file itself (`application/x-ndjson`).

Refusals:

- `409 db_not_ready`: The database is not at this release's schema, or cannot be reached (the message says which).

### Cache

The Settings card's Cache tile: none, or a Redis-protocol store (Valkey, Redis) the server's parts share.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /server/cache`](#get-servercache) | read | The server's cache, as the Cache tile shows it. |
| [`POST /server/cache/test`](#post-servercachetest) | write | Tests the server's cache, or another, as Test the connection in the Cache tile's details does, and the check in Turn on a cache's or Change the cache's steps. |
| [`PUT /server/cache`](#put-servercache) | write | Uses a cache, as the Cache tile's Turn on a cache (or Change the cache) does. |
| [`DELETE /server/cache`](#delete-servercache) | write | Stops using the cache, as the Cache tile's Stop using the cache does. |
| [`POST /server/cache/empty`](#post-servercacheempty) | write | Empties the cache, as Empty the cache in the Cache tile's details does. |

#### `GET /server/cache`

The server's cache, as the Cache tile shows it. ./opendmtq cache: none, or the store's kind and version, where it is (never a password), its state, memory, keys and the looks found in it over the last hour.

Answer: `200` with [Cache](#cache).

#### `POST /server/cache/test`

Tests the server's cache, or another, as Test the connection in the Cache tile's details does, and the check in Turn on a cache's or Change the cache's steps. Without url, the server's own. With url (CACHE_URL's forms: redis://, rediss://), that store: it answers, and takes and lets go a key under this server's prefix (./opendmtq cache test [URL]).

Body (JSON):

- `url` (string, optional, 2048 characters at most): Another store's address.
- `password` (string, optional, 512 characters at most): Its password.
- `ca` (string, optional, 1024 characters at most): The authority's certificate, a path on the server PC.
- `cert` (string, optional, 1024 characters at most): A client certificate, a path on the server PC.
- `key` (string, optional, 1024 characters at most): Its key, a path on the server PC.
- `key_password` (string, optional, 512 characters at most): The key's password.

Answer: `200` with [CacheTest](#cachetest).

Refusals:

- `400 bad_address`: An address that names no store.
- `400 bad_pem`: A file that is not a certificate or a key, or a key that is not the certificate's.

#### `PUT /server/cache`

Uses a cache, as the Cache tile's Turn on a cache (or Change the cache) does. A host install and the Windows bundle only (./opendmtq cache use URL elsewhere). Tested first, then in .env (its passwords in files of data/secrets that .env names), and the server restarts with it.

Body (JSON):

- `url` (string, 2048 characters at most): The store's address (CACHE_URL's forms).
- `password` (string, optional, 512 characters at most): Its password.
- `ca` (string, optional, 1024 characters at most): The authority's certificate, a path on the server PC.
- `cert` (string, optional, 1024 characters at most): A client certificate, a path on the server PC.
- `key` (string, optional, 1024 characters at most): Its key, a path on the server PC.
- `key_password` (string, optional, 512 characters at most): The key's password.

Answer: `202` with [SettingApplied](#settingapplied).

Refusals:

- `400 bad_address`: An address that names no store.
- `400 bad_pem`: A file that is not a certificate or a key, or a key that is not the certificate's.
- `409 by_command`: Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command.
- `409 cache_unreachable`: The store did not answer (nothing changed; the message says why).

#### `DELETE /server/cache`

Stops using the cache, as the Cache tile's Stop using the cache does. CACHE_URL and its passwords out of .env, and the server restarts; every replica works out its own again (./opendmtq cache off).

Answer: `202` with [SettingApplied](#settingapplied).

Refusals:

- `409 by_command`: Docker Compose, Kubernetes, or a setting the environment fixes: the message names the command.

#### `POST /server/cache/empty`

Empties the cache, as Empty the cache in the Cache tile's details does. Every key under this server's prefix goes; nothing is lost: what it held is worked out again as it is asked for (./opendmtq cache empty).

Answer: `200` with [CacheEmptied](#cacheemptied).

Refusals:

- `409 cache_unreachable`: No cache, or it did not answer (the message says why).

### HTTPS

The Settings card's HTTPS tile: the certificate the server answers HTTPS with.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /server/https`](#get-serverhttps) | read | The certificate the server answers HTTPS with. |
| [`POST /server/https/check`](#post-serverhttpscheck) | write | Checks a certificate of the owner's as the server's HTTPS takes one, as the check in the HTTPS tile's Change the certificate does. |

#### `GET /server/https`

The certificate the server answers HTTPS with. As the edge says it uses it: the server's own authority, a certificate of the owner's that its check passed, or plain HTTP; with the commands that change it (./opendmtq https).

Answer: `200` with [Https](#https).

#### `POST /server/https/check`

Checks a certificate of the owner's as the server's HTTPS takes one, as the check in the HTTPS tile's Change the certificate does. Its chain (the certificate first), its key (not encrypted) and the owner's authority (none for a public one), paths on the server PC, held to what the edge takes (server/edge/check.php): the key the certificate's, the chain whole and ending at that authority or one the system trusts, the names covering the server's address, the dates good. Nothing is kept or put in use (./opendmtq https check; ./opendmtq https use puts one in use).

Body (JSON):

- `cert` (string, 1024 characters at most): The certificate chain, a path on the server PC.
- `key` (string, 1024 characters at most): Its key, a path on the server PC.
- `ca` (string, optional, 1024 characters at most): The owner's authority, a path on the server PC.

Answer: `200` with [HttpsCheck](#httpscheck).

Refusals:

- `400 bad_pem`: No certificate or no key named, or a file larger than a certificate's can be.
- `409 no_https`: A host install or the Windows bundle: it answers on plain HTTP alone, with no HTTPS door for a certificate.

### Players

The Players page.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /players`](#get-players) | read | Every player, with how they have been playing and their broadcast. |
| [`GET /players/download`](#get-playersdownload) | read | Every player as a spreadsheet (CSV, UTF-8). |
| [`GET /players/{player}`](#get-playersplayer) | read | One player. |
| [`POST /players/{player}/rename`](#post-playersplayerrename) | write | Renames a player, on every phone of theirs. |
| [`POST /players/{player}/reset`](#post-playersplayerreset) | write | Resets a player's records: their scores, plays and achievements. |
| [`DELETE /players/{player}`](#delete-playersplayer) | write | Deletes a player, with their records, broadcast, recordings and game sign-ins; their number is never handed out again. |
| [`POST /players/{player}/live`](#post-playersplayerlive) | write | Turns a player's broadcast on. |
| [`DELETE /players/{player}/live`](#delete-playersplayerlive) | write | Turns a player's broadcast off. |
| [`GET /players/{player}/game`](#get-playersplayergame) | read | A player's game state: currencies, level, items, ban, purchases. |
| [`POST /players/{player}/game/currency`](#post-playersplayergamecurrency) | write | Sets a player's MAX POINT or Q POINT, or adds to it or takes from it. |
| [`POST /players/{player}/game/unlimited`](#post-playersplayergameunlimited) | write | Makes a player's currency unlimited. |
| [`DELETE /players/{player}/game/unlimited`](#delete-playersplayergameunlimited) | write | Turns a player's own unlimited currency off: the game shows their own balance again. |
| [`POST /players/{player}/game/level`](#post-playersplayergamelevel) | write | Sets a player's level or their experience. |
| [`POST /players/{player}/game/items/{item}`](#post-playersplayergameitemsitem) | write | Gives a player an item they equip. |
| [`DELETE /players/{player}/game/items/{item}`](#delete-playersplayergameitemsitem) | write | Takes an item from a player. |
| [`POST /players/{player}/ban`](#post-playersplayerban) | write | Bans a player, with a reason and an end. |
| [`DELETE /players/{player}/ban`](#delete-playersplayerban) | write | Lifts a player's ban. |
| [`POST /players/{player}/game/reset`](#post-playersplayergamereset) | write | Resets a player's game state to what a new player starts with: currencies, level, items, purchases, quests, mails and what they opened. |
| [`GET /bans`](#get-bans) | read | Every banned player, with the reason and the end. |
| [`GET /game`](#get-game) | read | The server's game settings: unlimited currency for every player, what a new player starts with. |
| [`PUT /game`](#put-game) | write | Changes the server's game settings. |

#### `GET /players`

Every player, with how they have been playing and their broadcast.

Answer: `200` with [PlayerList](#playerlist).

#### `GET /players/download`

Every player as a spreadsheet (CSV, UTF-8).

Answer: `200` with the file itself (`text/csv`).

#### `GET /players/{player}`

One player.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).

Answer: `200` with [PlayerAnswer](#playeranswer).

Refusals:

- `404 player_not_found`: No such player.

#### `POST /players/{player}/rename`

Renames a player, on every phone of theirs.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Body (JSON):

- `name` (string, 20 characters at most): The new name. The Players page cuts a longer one; here it is refused. Empty: Player &lt;n&gt; again.

Answer: `200` with [PlayerAnswer](#playeranswer).

Refusals:

- `400 bad_field`: A name over 20 characters.
- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.
- `409 same_name`: That is the name already.

#### `POST /players/{player}/reset`

Resets a player's records: their scores, plays and achievements. A backup is made first; without it nothing changes.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerReset](#playerreset).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.
- `500 backup_failed`: The backup could not be made (the message says why).

#### `DELETE /players/{player}`

Deletes a player, with their records, broadcast, recordings and game sign-ins; their number is never handed out again. A backup is made first; without it nothing changes.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerDeleted](#playerdeleted).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.
- `500 backup_failed`: The backup could not be made (the message says why).

#### `POST /players/{player}/live`

Turns a player's broadcast on. The phone gets a new upload key and a notice between songs that says so; while broadcasts are off for the server, the notice says the broadcast starts once they are on ([live.md](live.md)).

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerAnswer](#playeranswer).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `DELETE /players/{player}/live`

Turns a player's broadcast off. The phone's next upload is refused, the live window goes at once and the recording is closed and kept. The player gets a notice between songs that says so, also while broadcasts are off for the server ([live.md](live.md)).

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerAnswer](#playeranswer).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `GET /players/{player}/game`

A player's game state: currencies, level, items, ban, purchases.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `404 player_not_found`: No such player.

#### `POST /players/{player}/game/currency`

Sets a player's MAX POINT or Q POINT, or adds to it or takes from it. Within what the game's top bar shows: 0 to 99,999,999 after the change. The game shows it at its next look at the player's state: after a song, a purchase, or its next start.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Body (JSON):

- `currency` (string): Which: max (MAX POINT) or q (Q POINT). One of `max`, `q`.
- `how` (string): set it to amount, add amount, or take amount. One of `set`, `add`, `take`.
- `amount` (integer): 0 to 99,999,999 (not 0 to add or take).

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `400 bad_amount`: An amount outside 0 to 99,999,999, or 0 to add or take.
- `400 too_much`: The change would go past 99,999,999.
- `400 too_little`: They hold less than amount.
- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `POST /players/{player}/game/unlimited`

Makes a player's currency unlimited. The game is told they have 99,999,999 of each; a purchase or a chart that costs MAX POINT takes nothing, and the purchase is kept as usual. Their own balance stays as it is underneath.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `DELETE /players/{player}/game/unlimited`

Turns a player's own unlimited currency off: the game shows their own balance again. While the server's is on (GET /game), their currency stays unlimited.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `POST /players/{player}/game/level`

Sets a player's level or their experience. A level sets the experience to that level's start, as the game's own table has it; an experience sets the level it falls in. One of the two.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Body (JSON):

- `level` (integer, optional): 1 to 99.
- `exp` (integer, optional): 0 to 130,408.

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `400 level_or_exp`: Both or neither of level and exp.
- `400 bad_level`: A level outside 1 to 99.
- `400 bad_exp`: An experience outside 0 to 130,408.
- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `POST /players/{player}/game/items/{item}`

Gives a player an item they equip. A character, an add-on, a note or a skin (the items of GET /players/{player}/game). The game lists it as theirs in MY PAGE and the shop from its next look.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `item` (path, integer): An item's id, as a player's game state lists it (items).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `404 item_not_found`: No such item to give.
- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `DELETE /players/{player}/game/items/{item}`

Takes an item from a player. Equipped, it is unequipped too: the game shows its own default in its place.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `item` (path, integer): An item's id, as a player's game state lists it (items).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `404 item_not_found`: No such item to take.
- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `POST /players/{player}/ban`

Bans a player, with a reason and an end. The game refuses their sign-in and every request of theirs with its own Network connection error, and OpenDMTQ's notice over the game shows the reason (and the end): within seconds of the ban, in a song too, and at each request refused after (the PC client keeps it up while the ban lasts); the site and the PC client refuse their accounts, and their broadcast ends. A ban there already is replaced. The end: days from now, or until (Unix time); neither, until it is lifted.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Body (JSON):

- `reason` (string, 200 characters at most): Why, as the game shows it to the player.
- `days` (integer, optional): Days from now, 1 to 3,650; 0 (as when left out without until): until it is lifted.
- `until` (integer, optional): When it ends (Unix time, to come, within 3,650 days).

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `400 no_reason`: No reason.
- `400 bad_days`: days outside 0 to 3,650.
- `400 bad_until`: until has passed, or is more than 3,650 days away.
- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `DELETE /players/{player}/ban`

Lifts a player's ban.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerGameAnswer](#playergameanswer).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

#### `POST /players/{player}/game/reset`

Resets a player's game state to what a new player starts with: currencies, level, items, purchases, quests, mails and what they opened. Their scores, achievements, name and ban stay. A backup is made first; without it nothing changes.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Answer: `200` with [PlayerGameReset](#playergamereset).

Refusals:

- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.
- `500 backup_failed`: The backup could not be made (the message says why).

#### `GET /bans`

Every banned player, with the reason and the end.

Answer: `200` with [BanList](#banlist).

#### `GET /game`

The server's game settings: unlimited currency for every player, what a new player starts with.

Answer: `200` with [GameSettings](#gamesettings).

#### `PUT /game`

Changes the server's game settings. What is left out stays as it is. New start values reach new players alone: every player there is now keeps what they have.

Body (JSON):

- `unlimited` (boolean, optional): Unlimited currency for every player.
- `start_mpoint` (integer, optional): 0 to 99,999,999.
- `start_qpoint` (integer, optional): 0 to 99,999,999.
- `start_level` (integer, optional): 1 to 99.

Answer: `200` with [GameSettings](#gamesettings).

Refusals:

- `400 bad_body`: None of the four was sent.
- `400 bad_start_mpoint`: A start value outside its range.
- `400 bad_start_qpoint`: A start value outside its range.
- `400 bad_start_level`: A start level outside 1 to 99.

### Locks

What is locked until a condition holds: songs, charts and items, for everybody or for one player, and what a play of a chart costs.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /game/locks`](#get-gamelocks) | read | What is locked, with what the game says of it and for how many players it is open. |
| [`PUT /game/locks`](#put-gamelocks) | write | Locks songs, charts or items, or changes what opens them. |
| [`POST /game/locks/preview`](#post-gamelockspreview) | read | What a lock would say and for how many players it would be open, with nothing kept. |
| [`POST /game/locks/remove`](#post-gamelocksremove) | write | Takes locks off. |
| [`GET /game/choices`](#get-gamechoices) | read | What can be locked, asked for and given, with its names: songs and their charts, items, achievements; and how many players' apps show the words. |
| [`GET /game/prices`](#get-gameprices) | read | What a play of each chart costs, where it costs something. |
| [`PUT /game/prices`](#put-gameprices) | write | Sets what a play of charts costs in MAX POINT, or leaves it to the client's own table again. |
| [`GET /players/{player}/locks`](#get-playersplayerlocks) | read | The locks as they stand for one player: open or locked, why, and how far they are. |
| [`PUT /players/{player}/locks`](#put-playersplayerlocks) | write | Unlocks or locks songs, charts or items for one player by hand, or leaves them to their locks again. |

#### `GET /game/locks`

What is locked, with what the game says of it and for how many players it is open.

Answer: `200` with [LockList](#locklist).

#### `PUT /game/locks`

Locks songs, charts or items, or changes what opens them. The same for every target; a lock there already is replaced. A game has it at its next start and after each song. A play of a locked chart is not kept.

Body (JSON):

- `targets` (list of [LockTarget](#locktarget)): What to lock, 1 to 5,000 of them.
- `rules` (list of [LockRule](#lockrule)): What opens it, 1 to 5 of them. What is given is open whatever the rules say: with any, nobody and given are left out beside another rule; with all, they are refused there.
- `mode` (string, optional): Whether any one of the rules opens it or all of them together. any when left out. One of `any`, `all`.
- `keep_played` (boolean, optional): Whether it stays open for those who have a record on it. True when left out.
- `from` (integer or string, or null, optional): The lock begins then (Unix time, or a day and an hour of the server's time zone (2026-12-24 18:00)); null or left out: now.
- `until` (integer or string, or null, optional): The lock ends then, likewise; null or left out: it stays.

Answer: `200` with [Changed](#changed).

Refusals:

- `400 bad_target`: No target, more than 5,000, or one that is no song, chart or item.
- `404 target_not_found`: The server has no such song, chart or item.
- `400 bad_rules`: No rule, or no list of them.
- `400 bad_many`: More than 5 rules.
- `400 bad_type`: No such rule.
- `400 bad_not_for`: A price (max, q) on a chart or an item: the game asks it for a song alone.
- `400 bad_level`: A value outside the rule's range; the code is bad_ and the rule's type (bad_max, bad_plays, bad_score, bad_stars and so on).
- `400 bad_no_chart`: The server has fewer songs of that kind than the rule asks for.
- `400 bad_alone`: nobody or given beside another rule, with all.
- `400 bad_two_prices`: Two prices (max, q) with all: the game asks for one.
- `400 bad_quest_gone`: No such quest; bad_song_gone and bad_achievement_gone likewise.
- `400 bad_own_condition`: A play that nothing but what is locked could be, as a song locked until it is cleared itself; or a lock with which something could never be opened any more, as two songs that ask for each other: its words name up to three such things and how many more there are.
- `400 bad_time`: A time that is none.
- `400 bad_until`: until is not after from, is already past, or is before the day of a date rule.
- `400 bad_date`: The day of a date rule is not after from.
- `409 changed_meanwhile`: It is not the version of if_version any more: changed or deleted since.

#### `POST /game/locks/preview`

What a lock would say and for how many players it would be open, with nothing kept.

Body (JSON):

- `targets` (list of [LockTarget](#locktarget)): What it would lock.
- `rules` (list of [LockRule](#lockrule)): What opens it, 1 to 5 of them. What is given is open whatever the rules say: with any, nobody and given are left out beside another rule; with all, they are refused there.
- `mode` (string, optional): Whether any one of the rules opens it or all of them together. any when left out. One of `any`, `all`.
- `keep_played` (boolean, optional): Whether it stays open for those who have a record on it. True when left out.
- `from` (integer or string, or null, optional): The lock begins then (Unix time, or a day and an hour of the server's time zone (2026-12-24 18:00)); null or left out: now.
- `until` (integer or string, or null, optional): The lock ends then, likewise; null or left out: it stays.

Answer: `200` with [LockPreview](#lockpreview).

Refusals:

- `400 bad_target`: No target, more than 5,000, or one that is no song, chart or item.
- `404 target_not_found`: The server has no such song, chart or item.
- `400 bad_rules`: No rule, or no list of them.
- `400 bad_many`: More than 5 rules.
- `400 bad_type`: No such rule.
- `400 bad_not_for`: A price (max, q) on a chart or an item: the game asks it for a song alone.
- `400 bad_level`: A value outside the rule's range; the code is bad_ and the rule's type (bad_max, bad_plays, bad_score, bad_stars and so on).
- `400 bad_no_chart`: The server has fewer songs of that kind than the rule asks for.
- `400 bad_alone`: nobody or given beside another rule, with all.
- `400 bad_two_prices`: Two prices (max, q) with all: the game asks for one.
- `400 bad_quest_gone`: No such quest; bad_song_gone and bad_achievement_gone likewise.
- `400 bad_own_condition`: A play that nothing but what is locked could be, as a song locked until it is cleared itself; or a lock with which something could never be opened any more, as two songs that ask for each other: its words name up to three such things and how many more there are.
- `400 bad_time`: A time that is none.
- `400 bad_until`: until is not after from, is already past, or is before the day of a date rule.
- `400 bad_date`: The day of a date rule is not after from.

#### `POST /game/locks/remove`

Takes locks off.

Body (JSON):

- `targets` (list of [LockTarget](#locktarget), optional): What to unlock. Either this or all.
- `all` (boolean, optional): True: everything.
- `if_version` (string, optional): all: the version of the whole list. When given, nothing is unlocked if it is another one by now.

Answer: `200` with [Changed](#changed).

Refusals:

- `400 bad_target`: Neither targets nor all, both, or a target that is none.
- `409 changed_meanwhile`: It is not the version of if_version any more: changed or deleted since.

#### `GET /game/choices`

What can be locked, asked for and given, with its names: songs and their charts, items, achievements; and how many players' apps show the words. The quests are in `GET /game/quests`.

Answer: `200` with [GameChoices](#gamechoices).

#### `GET /game/prices`

What a play of each chart costs, where it costs something.

Answer: `200` with [ChartPriceList](#chartpricelist).

#### `PUT /game/prices`

Sets what a play of charts costs in MAX POINT, or leaves it to the client's own table again. A game that is on has the new price after its next play, and pays what it shows until then.

Body (JSON):

- `charts` (list of integer): The charts, 1 to 5,000 of them.
- `price` (integer, or null): 0 (nothing) to 99,999,999 MAX POINT; null: what the client's own table has.

Answer: `200` with [Changed](#changed).

Refusals:

- `400 bad_target`: No chart, or more than 5,000.
- `404 target_not_found`: No such chart.
- `400 bad_amount`: A price outside 0 to 99,999,999.

#### `GET /players/{player}/locks`

The locks as they stand for one player: open or locked, why, and how far they are.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).

Answer: `200` with [PlayerLockList](#playerlocklist).

Refusals:

- `404 player_not_found`: No such player.

#### `PUT /players/{player}/locks`

Unlocks or locks songs, charts or items for one player by hand, or leaves them to their locks again. By hand goes before every lock. closed needs no lock on it: it is then locked for them alone.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `seen` (query, string, optional): The player's seen value from the list. When given, the change happens only while the number still belongs to the same player (409 stale otherwise). A number is never handed out again, but a restore brings back the backup's players.

Body (JSON):

- `targets` (list of [Target](#target)): What to settle, 1 to 5,000 of them.
- `state` (string): rule: as the lock on it has it. One of `open`, `closed`, `rule`.

Answer: `200` with [PlayerLockList](#playerlocklist).

Refusals:

- `400 bad_target`: No target, more than 5,000, or one that is no song, chart or item.
- `404 target_not_found`: The server has no such song, chart or item.
- `404 player_not_found`: No such player.
- `409 stale`: The number belongs to someone else now.

### Quests

The quests of the game's QUEST screen: three places, each with a line of quests.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /game/quests`](#get-gamequests) | read | The three places with their quests, the one that is on and how many players did it, and the ready-made lines. |
| [`POST /game/quests`](#post-gamequests) | write | Makes a quest, at the end of its place's line. |
| [`PUT /game/quests/{quest}`](#put-gamequestsquest) | write | Changes a quest, or turns it on or off. |
| [`DELETE /game/quests/{quest}`](#delete-gamequestsquest) | write | Deletes a quest, with how far players were with it. |
| [`GET /game/quests/{quest}/done`](#get-gamequestsquestdone) | read | Who did a quest. |
| [`PUT /game/quests/places/{place}`](#put-gamequestsplacesplace) | write | Turns a place on or off, or changes when its next quest comes. |
| [`PUT /game/quests/places/{place}/order`](#put-gamequestsplacesplaceorder) | write | Puts a place's quests in another order. |
| [`PUT /game/quests/sets/{set}`](#put-gamequestssetsset) | write | Turns a ready-made line of quests on or off. |
| [`GET /players/{player}/quests`](#get-playersplayerquests) | read | The quests a player has now, with how far they are, and those they did. |

#### `GET /game/quests`

The three places with their quests, the one that is on and how many players did it, and the ready-made lines.

Answer: `200` with [QuestList](#questlist).

#### `POST /game/quests`

Makes a quest, at the end of its place's line.

Body (JSON):

- `place` (string, optional): Where the QUEST screen has it. game when left out. One of `weekly`, `game`, `level`.
- `goals` (list of [QuestGoal](#questgoal)): What is to be done: 1 to 5 goals, all of them.
- `gifts` (list of [Gift](#gift), optional): What it gives, 3 at most.
- `words` ([QuestWords](#questwords), optional): Its name and text; what is not written is made of its goals.
- `who` (string, optional): Whose it is. all when left out. One of `all`, `new`, `some`.
- `players` (list of integer, optional): some: the players' numbers, 500 at most.
- `level` (integer, or null, optional): level: the level it is the licence of (1 when left out).
- `from` (integer or string, or null, optional): There from then (Unix time, or a day and an hour of the server's time zone (2026-12-24 18:00)).
- `until` (integer or string, or null, optional): There until then, likewise.
- `on` (boolean, optional): False: made but off.

Answer: `201` with [QuestAnswer](#questanswer).

Refusals:

- `400 bad_goals`: No goal, or more than 5.
- `400 bad_what`: No such result of a play; a value outside its range is bad_ and what was asked (bad_score, bad_count).
- `400 bad_no_chart`: The server has fewer songs of that kind than the goal asks for.
- `400 bad_own_way`: A goal on a song that only this quest opens, which nobody could do.
- `400 bad_gifts`: More than 3 gifts.
- `400 bad_gift`: No such gift; bad_gift_max, bad_gift_q, bad_gift_exp: an amount outside its range.
- `400 bad_gift_gone`: The server has no such song, chart or item.
- `400 bad_gift_twice`: The same gift twice.
- `400 bad_name`: A name past 40 letters or of two lines.
- `400 bad_text`: A text past 300 letters.
- `400 bad_players`: some without players, or more than 500.
- `404 player_not_found`: No such player.
- `400 bad_level`: A level outside 1 to 99, or one for a quest of another place than level.
- `400 bad_time`: A time that is none.
- `400 bad_until`: until is not after from, or a new one is already past.
- `400 line_full`: The place has 200 quests.

#### `PUT /game/quests/{quest}`

Changes a quest, or turns it on or off. What is left out stays. What players did of it stays too. A quest of a ready-made line whose words, goals, gifts, level or place change is one's own from then on.

Parameters:

- `quest` (path, integer): A quest's id, as the list of quests gives it.

Body (JSON):

- `place` (string, optional): Another place: it goes to the end of that line. One of `weekly`, `game`, `level`.
- `goals` (list of [QuestGoal](#questgoal), optional): 1 to 5 goals.
- `gifts` (list of [Gift](#gift), optional): What it gives, 3 at most.
- `words` ([QuestWords](#questwords), optional): Its name and text; {} for those made of its goals.
- `who` (string, optional): Whose it is. One of `all`, `new`, `some`.
- `players` (list of integer, optional): some: the players' numbers.
- `level` (integer, or null, optional): level: the level it is the licence of.
- `from` (integer or string, or null, optional): There from then; null: from the start.
- `until` (integer or string, or null, optional): There until then; null: it stays.
- `on` (boolean, optional): On or off.
- `if_version` (string, optional): The version it had in the list. When given, nothing is changed if it is another one by now (409 changed_meanwhile).

Answer: `200` with [QuestAnswer](#questanswer).

Refusals:

- `404 quest_not_found`: No such quest.
- `400 bad_body`: Nothing was sent.
- `400 bad_goals`: No goal, or more than 5.
- `400 bad_what`: No such result of a play; a value outside its range is bad_ and what was asked (bad_score, bad_count).
- `400 bad_no_chart`: The server has fewer songs of that kind than the goal asks for.
- `400 bad_own_way`: A goal on a song that only this quest opens, which nobody could do.
- `400 bad_gifts`: More than 3 gifts.
- `400 bad_gift`: No such gift; bad_gift_max, bad_gift_q, bad_gift_exp: an amount outside its range.
- `400 bad_gift_gone`: The server has no such song, chart or item.
- `400 bad_gift_twice`: The same gift twice.
- `400 bad_name`: A name past 40 letters or of two lines.
- `400 bad_text`: A text past 300 letters.
- `400 bad_players`: some without players, or more than 500.
- `404 player_not_found`: No such player.
- `400 bad_level`: A level outside 1 to 99, or one for a quest of another place than level.
- `400 bad_time`: A time that is none.
- `400 bad_until`: until is not after from, or a new one is already past.
- `400 line_full`: The other place has 200 quests.
- `409 changed_meanwhile`: It is not the version of if_version any more: changed or deleted since.

#### `DELETE /game/quests/{quest}`

Deletes a quest, with how far players were with it. Who has done it keeps what it gave and what a lock opened for it. For the others such a lock says that it can no longer be opened that way (its quest_gone is true). No later quest gets its number. Its opens, in the list, says what that is.

Parameters:

- `quest` (path, integer): A quest's id, as the list of quests gives it.
- `if_version` (query, string, optional): The version it had in the list. When given, nothing is changed if it is another one by now (409 changed_meanwhile).

Answer: `200` with [Changed](#changed).

Refusals:

- `404 quest_not_found`: No such quest.
- `409 changed_meanwhile`: It is not the version of if_version any more: changed or deleted since.

#### `GET /game/quests/{quest}/done`

Who did a quest.

Parameters:

- `quest` (path, integer): A quest's id, as the list of quests gives it.

Answer: `200` with [QuestDoneList](#questdonelist).

Refusals:

- `404 quest_not_found`: No such quest.

#### `PUT /game/quests/places/{place}`

Turns a place on or off, or changes when its next quest comes. What is left out stays. Off: none of its quests is on, what players did stays. On: the quests it had on, or its first ready-made line where it has none yet. With another rule the line begins anew.

Parameters:

- `place` (path, string): One of the QUEST screen's places: weekly, game or level.

Body (JSON):

- `on` (boolean, optional): The whole place on or off.
- `each` (string, optional): Each day, each week, or as the one before is done. One of `day`, `week`, `done`.
- `day` (integer, optional): week: 1 (Monday) to 7 (Sunday).
- `hour` (integer, optional): day, week: 0 to 23.
- `if_version` (string, optional): The version it had in the list. When given, nothing is changed if it is another one by now (409 changed_meanwhile).

Answer: `200` with [QuestRule](#questrule).

Refusals:

- `404 place_not_found`: No such place.
- `409 changed_meanwhile`: It is not the version of if_version any more: changed or deleted since.
- `400 bad_body`: None of the four was sent.
- `400 bad_day`: A day outside 1 to 7.
- `400 bad_hour`: An hour outside 0 to 23.
- `409 set_not_for_here`: Its ready-made line has no quest for this server's players.

#### `PUT /game/quests/places/{place}/order`

Puts a place's quests in another order.

Parameters:

- `place` (path, string): One of the QUEST screen's places: weekly, game or level.

Body (JSON):

- `quests` (list of integer): The ids of all of the place's quests, in their new order.

Answer: `200` with [QuestList](#questlist).

Refusals:

- `404 place_not_found`: No such place.
- `409 stale`: Not each of the quests the place has now, once; the message has their numbers.

#### `PUT /game/quests/sets/{set}`

Turns a ready-made line of quests on or off. On: its quests go into its place, whose other ready-made lines go off, and the next one comes as the line has it; one's own quests there, the day and the hour stay. Off: what players did stays. On again: as it was when it was turned off.

Parameters:

- `set` (path, string): A ready-made one's key, as the list gives it (sets).

Body (JSON):

- `on` (boolean): On or off.

Answer: `200` with [QuestList](#questlist).

Refusals:

- `404 set_not_found`: No such line.
- `409 set_not_for_here`: The line has no quest for this server's players (why, in the list).

#### `GET /players/{player}/quests`

The quests a player has now, with how far they are, and those they did.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).

Answer: `200` with [PlayerQuests](#playerquests).

Refusals:

- `404 player_not_found`: No such player.

### Mails

The mails of the game's MESSAGE, with a gift or without.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /game/mails`](#get-gamemails) | read | Every mail, with to how many players it is and how many opened it, and the ready-made ones. |
| [`POST /game/mails`](#post-gamemails) | write | Writes a mail. |
| [`PUT /game/mails/{mail}`](#put-gamemailsmail) | write | Changes a mail whose time is still to come. |
| [`DELETE /game/mails/{mail}`](#delete-gamemailsmail) | write | Takes a mail back from those who have not opened it; one that was taken back, from the list for good. |
| [`GET /game/mails/{mail}/picture`](#get-gamemailsmailpicture) | read | The picture of a mail, as the players' site shows it. |
| [`GET /game/mails/{mail}/opened`](#get-gamemailsmailopened) | read | Who opened a mail. |
| [`PUT /game/mails/sets/{set}`](#put-gamemailssetsset) | write | Turns a ready-made mail on or off. |
| [`GET /players/{player}/mails`](#get-playersplayermails) | read | A player's mails, those waiting and those opened. |

#### `GET /game/mails`

Every mail, with to how many players it is and how many opened it, and the ready-made ones.

Answer: `200` with [MailList](#maillist).

#### `POST /game/mails`

Writes a mail. The game lists it at its next look (as it starts, after a song, and as MESSAGE is opened). One with a time to come can be changed until then; one that is out is taken back, and another written.

Body (JSON):

- `line` ([Words](#words)): Its line in the game's list, 40 letters at most.
- `text` ([Words](#words), optional): What is in it: 600 letters and 12 lines at most.
- `gift` ([Gift](#gift), or null, optional): What it gives.
- `picture` (string, or null, optional): A picture for the players' site, whose mailbox shows it in the mail: a PNG, JPEG, WebP or GIF file (its first frame) as base64, 8 MB and 32 million pixels at most. Kept as WebP, 1280 pixels at its longer side.
- `who` (string, optional): Whose it is. all when left out. One of `all`, `new`, `some`.
- `players` (list of integer, optional): some: the players' numbers, 500 at most.
- `days` (integer, or null, optional): How many days it waits, 1 to 365; 7 when left out; null: it stays.
- `from` (integer or string, or null, optional): There from then (Unix time, or a day and an hour of the server's time zone (2026-12-24 18:00)); now when left out.
- `notice` (boolean, optional): True: a line over the game tells of it.

Answer: `201` with [MailAnswer](#mailanswer).

Refusals:

- `400 bad_line`: No line, or one past 40 letters.
- `400 bad_text`: A text past 600 letters or 12 lines.
- `400 bad_days`: days outside 1 to 365.
- `400 bad_picture`: No picture that can be read, or one past 8 MB or 32 million pixels.
- `400 bad_gift`: No such gift; bad_gift_max, bad_gift_q, bad_gift_exp: an amount outside its range.
- `400 bad_gift_gone`: The server has no such song, chart or item.
- `400 bad_players`: some without players, or more than 500.
- `404 player_not_found`: No such player.
- `400 bad_time`: A time that is none.
- `400 bad_from`: from is already past, by a minute or more.
- `400 too_many_mails`: 100 mails wait.

#### `PUT /game/mails/{mail}`

Changes a mail whose time is still to come. What is left out stays. As its time comes everybody gets it as it was, or everybody as it is now.

Parameters:

- `mail` (path, integer): A mail's id, as the list of mails gives it.

Body (JSON):

- `line` ([Words](#words), optional): Its line in the game's list, 40 letters at most.
- `text` ([Words](#words), optional): What is in it: 600 letters and 12 lines at most.
- `gift` ([Gift](#gift), or null, optional): What it gives; null: nothing.
- `picture` (string, or null, optional): Another picture, as a new mail takes it; null: none.
- `who` (string, optional): Whose it is. One of `all`, `new`, `some`.
- `players` (list of integer, optional): some: the players' numbers, 500 at most.
- `days` (integer, or null, optional): How many days it waits, 1 to 365; null: it stays.
- `from` (integer or string, or null, optional): There from then (Unix time, or a day and an hour of the server's time zone (2026-12-24 18:00)); null: now.
- `notice` (boolean, optional): Whether a line over the game tells of it.
- `if_version` (string, optional): The version it had in the list. When given, nothing is changed if it is another one by now (409 changed_meanwhile).

Answer: `200` with [MailAnswer](#mailanswer).

Refusals:

- `404 mail_not_found`: No such mail.
- `400 bad_body`: Nothing was sent.
- `400 bad_line`: No line, or one past 40 letters.
- `400 bad_text`: A text past 600 letters or 12 lines.
- `400 bad_days`: days outside 1 to 365.
- `400 bad_picture`: No picture that can be read, or one past 8 MB or 32 million pixels.
- `400 bad_gift`: No such gift; bad_gift_max, bad_gift_q, bad_gift_exp: an amount outside its range.
- `400 bad_gift_gone`: The server has no such song, chart or item.
- `400 bad_players`: some without players, or more than 500.
- `404 player_not_found`: No such player.
- `400 bad_time`: A time that is none.
- `400 bad_from`: from is already past, by a minute or more.
- `409 mail_sent`: Its time has come.
- `409 mail_taken_back`: It was taken back.
- `409 changed_meanwhile`: It is not the version of if_version any more: changed or deleted since.

#### `DELETE /game/mails/{mail}`

Takes a mail back from those who have not opened it; one that was taken back, from the list for good. One whose time is still to come is not sent. Both stay in the list, with who opened them, until this is asked again: then the mail is gone, its picture too. What it gave stays theirs.

Parameters:

- `mail` (path, integer): A mail's id, as the list of mails gives it.
- `if_version` (query, string, optional): The version it had in the list. When given, nothing is changed if it is another one by now (409 changed_meanwhile).

Answer: `200` with [MailTaken](#mailtaken).

Refusals:

- `404 mail_not_found`: No such mail.
- `409 changed_meanwhile`: It is not the version of if_version any more: changed or deleted since.

#### `GET /game/mails/{mail}/picture`

The picture of a mail, as the players' site shows it.

Parameters:

- `mail` (path, integer): A mail's id, as the list of mails gives it.

Answer: `200` with the file itself (`image/webp`).

Refusals:

- `404 mail_not_found`: No such mail.
- `404 no_picture`: It has none.

#### `GET /game/mails/{mail}/opened`

Who opened a mail.

Parameters:

- `mail` (path, integer): A mail's id, as the list of mails gives it.

Answer: `200` with [MailOpenedList](#mailopenedlist).

Refusals:

- `404 mail_not_found`: No such mail.

#### `PUT /game/mails/sets/{set}`

Turns a ready-made mail on or off. On it stays until it is off: each new player gets it.

Parameters:

- `set` (path, string): A ready-made one's key, as the list gives it (sets).

Body (JSON):

- `on` (boolean): On or off.

Answer: `200` with [MailList](#maillist).

Refusals:

- `404 set_not_found`: No such mail.
- `400 too_many_mails`: 100 mails wait.

#### `GET /players/{player}/mails`

A player's mails, those waiting and those opened.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).

Answer: `200` with [PlayerMailList](#playermaillist).

Refusals:

- `404 player_not_found`: No such player.

### Accounts

The Accounts page: the site's accounts.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /accounts`](#get-accounts) | read | Every account of the site, and the players an account can be linked to. |
| [`POST /accounts`](#post-accounts) | write | Makes an account. |
| [`GET /accounts/{account}`](#get-accountsaccount) | read | One account. |
| [`POST /accounts/{account}/password`](#post-accountsaccountpassword) | write | Makes a new password for an account. |
| [`POST /accounts/{account}/disable`](#post-accountsaccountdisable) | write | Disables an account: it cannot sign in until enabled again. |
| [`POST /accounts/{account}/enable`](#post-accountsaccountenable) | write | Enables an account again. |
| [`POST /accounts/{account}/make-admin`](#post-accountsaccountmake-admin) | write | Gives an account admin rights: it opens the admin pages too. |
| [`POST /accounts/{account}/make-player`](#post-accountsaccountmake-player) | write | Takes an account's admin rights away: it opens the site only. |
| [`POST /accounts/{account}/link`](#post-accountsaccountlink) | write | Links an account to the game player it is, or unlinks it. |
| [`DELETE /accounts/{account}`](#delete-accountsaccount) | write | Deletes an account, and its tokens. |
| [`POST /accounts/{account}/sign-in`](#post-accountsaccountsign-in) | write | Links an account to its person at a sign-in service. |
| [`DELETE /accounts/{account}/sign-in/{provider}`](#delete-accountsaccountsign-inprovider) | write | Takes an account's link to a sign-in service away. |

#### `GET /accounts`

Every account of the site, and the players an account can be linked to.

Answer: `200` with [AccountList](#accountlist).

#### `POST /accounts`

Makes an account. Its password is made when none is sent, and comes back this once, with the message to send.

Body (JSON):

- `name` (string): Its ID: 3 to 20 Latin letters, digits, dots, dashes or underscores.
- `password` (string, optional): Its password, 6 to 64 characters, 10 at least with admin rights. Left out or empty: one is made.
- `note` (string, optional, 40 characters at most): Whom it is for. The Accounts page cuts a longer one; here it is refused.
- `admin` (boolean, optional): True to open the admin pages to it too.
- `player` (integer, or null, optional): The game player it is.

Answer: `201` with [AccountPassword](#accountpassword).

Refusals:

- `400 bad_id`: Not an ID.
- `400 bad_password`: Not 6 to 64 characters, or under 10 with admin rights.
- `400 bad_player`: No such player.
- `400 bad_field`: A note over 40 characters.
- `409 id_taken`: The ID is taken (by an account in any letter case, by the owner's, or by somebody of a directory that signs people in).

#### `GET /accounts/{account}`

One account.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Answer: `200` with [AccountAnswer](#accountanswer).

Refusals:

- `404 account_not_found`: No such account.

#### `POST /accounts/{account}/password`

Makes a new password for an account. The old one stops working and its sign-ins end; the new one comes back this once. A token's own account keeps its tokens.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Answer: `200` with [AccountPassword](#accountpassword).

Refusals:

- `404 account_not_found`: No such account.

#### `POST /accounts/{account}/disable`

Disables an account: it cannot sign in until enabled again. Its sign-ins end, and an admin's tokens stop working.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Answer: `200` with [AccountAnswer](#accountanswer).

Refusals:

- `404 account_not_found`: No such account.
- `409 already_so`: It is disabled already.
- `409 own_account`: The token's own account: for another admin, or the owner.

#### `POST /accounts/{account}/enable`

Enables an account again.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Answer: `200` with [AccountAnswer](#accountanswer).

Refusals:

- `404 account_not_found`: No such account.
- `409 already_so`: It is enabled already.
- `409 own_account`: The token's own account.

#### `POST /accounts/{account}/make-admin`

Gives an account admin rights: it opens the admin pages too.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Answer: `200` with [AccountAnswer](#accountanswer).

Refusals:

- `404 account_not_found`: No such account.
- `409 already_so`: It has them already.
- `409 own_account`: The token's own account.

#### `POST /accounts/{account}/make-player`

Takes an account's admin rights away: it opens the site only. Its sessions on the admin pages end, and its tokens stop working.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Answer: `200` with [AccountAnswer](#accountanswer).

Refusals:

- `404 account_not_found`: No such account.
- `409 already_so`: It has none.
- `409 own_account`: The token's own account.

#### `POST /accounts/{account}/link`

Links an account to the game player it is, or unlinks it. The site then shows that player's name for it and marks their places.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Body (JSON):

- `player` (integer, or null): The player's number; null to unlink.

Answer: `200` with [AccountAnswer](#accountanswer).

Refusals:

- `404 account_not_found`: No such account.
- `400 bad_player`: No such player.
- `409 already_so`: It is linked so already.

#### `DELETE /accounts/{account}`

Deletes an account, and its tokens.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 account_not_found`: No such account.
- `409 own_account`: The token's own account.

#### `POST /accounts/{account}/sign-in`

Links an account to its person at a sign-in service. A directory's person is looked up by their ID there and linked at once. At a service with its own page only the person can say who they are: the answer has an address for them, which works once, for a week.

Parameters:

- `account` (path, string): An account's ID, in any letter case.

Body (JSON):

- `provider` (string): The service's id.
- `login` (string, optional): A directory: the person's ID there.

Answer: `200` with [SignInLinked](#signinlinked).

Refusals:

- `404 account_not_found`: No such account.
- `404 provider_not_found`: No such sign-in service.
- `409 nobody`: Nobody with that ID there.
- `409 person_linked`: That person signs in to another account already.
- `409 account_linked`: The account has its person there already.

#### `DELETE /accounts/{account}/sign-in/{provider}`

Takes an account's link to a sign-in service away. The account stays, and so does its password where it has one.

Parameters:

- `account` (path, string): An account's ID, in any letter case.
- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Answer: `200` with [AccountAnswer](#accountanswer).

Refusals:

- `404 account_not_found`: No such account.
- `404 provider_not_found`: No such sign-in service.
- `409 already_so`: It is not linked there.

### Sign-in

The Sign-in page: the sign-in services people sign in with beside the accounts' own passwords.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /sign-in/presets`](#get-sign-inpresets) | read | The services to choose from, with what each is asked and the address to register there. |
| [`GET /sign-in/providers`](#get-sign-inproviders) | read | Every sign-in service, with its state and its last sign-ins. |
| [`POST /sign-in/providers`](#post-sign-inproviders) | write | Adds a sign-in service, and turns it on. |
| [`PUT /sign-in/order`](#put-sign-inorder) | write | The order people see the services in and directories are asked in. |
| [`POST /sign-in/test`](#post-sign-intest) | write | Checks a sign-in service that is not added, as the page's steps do. |
| [`GET /sign-in/trials/{trial}`](#get-sign-intrialstrial) | write | What came of a trial sign-in, once. |
| [`GET /sign-in/providers/{provider}`](#get-sign-inprovidersprovider) | read | One sign-in service. |
| [`PUT /sign-in/providers/{provider}`](#put-sign-inprovidersprovider) | write | Changes a sign-in service; what is left out stays as it is. |
| [`DELETE /sign-in/providers/{provider}`](#delete-sign-inprovidersprovider) | write | Removes a sign-in service. The accounts stay, without their links to it. |
| [`POST /sign-in/providers/{provider}/enable`](#post-sign-inprovidersproviderenable) | write | Turns a sign-in service on. |
| [`POST /sign-in/providers/{provider}/disable`](#post-sign-inprovidersproviderdisable) | write | Turns a sign-in service off. |
| [`POST /sign-in/providers/{provider}/test`](#post-sign-inprovidersprovidertest) | write | Tests a sign-in service as it is, or with changes that are not kept. |
| [`POST /sign-in/providers/{provider}/try`](#post-sign-inprovidersprovidertry) | write | Makes an address for a trial sign-in, which signs nobody in here. |

#### `GET /sign-in/presets`

The services to choose from, with what each is asked and the address to register there.

Answer: `200` with [SignInPresetList](#signinpresetlist).

#### `GET /sign-in/providers`

Every sign-in service, with its state and its last sign-ins.

Answer: `200` with [SignInProviderList](#signinproviderlist).

#### `POST /sign-in/providers`

Adds a sign-in service, and turns it on. The server's own accounts sign in as before, beside it. `POST /sign-in/test` checks the same settings first.

Body (JSON):

- `preset` (string): Which service it is. One of `keycloak`, `entra`, `google`, `authentik`, `adfs`, `okta`, `oidc`, `ad`, `openldap`, `freeipa`, `389ds`, `ldap`.
- `on` (boolean, optional): False to leave it off: a trial sign-in can be made before anyone sees it. Left out: on.
- `key` (string, optional): With a page of its own: the end of its return address, /opendmtq/sso/callback/&lt;key&gt;: lower-case letters, digits and hyphens. Left out: the one GET /sign-in/presets gives. It never changes.
- `name` (string, optional): Its name on the sign-in pages, 40 characters at most. Left out when it is added: the preset's own.
- `doors` (list of string, optional): Where it signs people in: admin (the admin pages), site (the players' site), launcher (the PC client). Left out when it is added: site and launcher.
- `address` (string, optional): Where it is (keycloak, authentik, adfs, okta, and a directory's host, host:port or whole address, several with spaces between them: the next is asked where one does not answer).
- `realm` (string, optional): keycloak: the realm.
- `tenant` (string, optional): entra: the directory (tenant) ID, or one of its domains.
- `application` (string, optional): authentik: the application's slug.
- `issuer` (string, optional): oidc: the issuer, letter for letter as the service has it. Any other with its own page takes it in place of its answers.
- `client_id` (string, optional): With a page of its own: the client's ID there.
- `client_secret` (string, optional): And its secret.
- `scopes` (string, optional): What its sign-in asks for, with spaces between them.
- `claim_login` (string, optional): The claim a new account's ID is made of.
- `claim_groups` (string, optional): The claim that lists a person's groups; a dot goes into an object (realm_access.roles).
- `sign_out_there` (boolean, optional): True to sign out there too, with the sign-out here.
- `bind_dn` (string, optional): A directory: the service account it is read with.
- `bind_password` (string, optional): And its password.
- `base` (string, optional): Where its people are. Left out: the directory's own place.
- `filter` (string, optional): How a person is found by the ID they type, {login} in its place.
- `group_lookup` (string, optional): How their groups are found: chain (Active Directory's own rule), memberof (the person's own list), search (the groups that name the person), auto (the person's list where there is one, else search).
- `groups_base` (string, optional): Where its groups are. Left out: where its people are.
- `groups_filter` (string, optional): How the groups that name a person are found, {dn} and {login} in their places.
- `attr_id` (string, optional): The attribute that never changes of a person.
- `attr_login` (string, optional): The attribute with a person's ID.
- `attr_name` (string, optional): The attribute with a person's name.
- `attr_mail` (string, optional): The attribute with a person's e-mail address.
- `tries` (integer, optional): The wrong passwords of one person in 30 minutes, 1 to 20, after which a directory is not asked for them; 4 unless set, 2 for 389ds. Where the directory's own count can be read, it is not asked for one that could lock them there either.
- `ca` (string, optional): The authority's certificate that signed its own, where it is no public one: its text (PEM), or, on a host install and the Windows zip, its file's path on the server PC. "" for none.
- `client_cert` (string, optional): This server's own certificate, where the service asks who connects: its text, or its path as with ca.
- `client_key` (string, optional): That certificate's key: its text, or its path as with ca. The text is kept encrypted, as every secret is.
- `client_key_password` (string, optional): The key's password.
- `who` (string, optional): Who may sign in: all (everyone with an account there), groups, domain (google: one Google Workspace domain), or linked (only accounts linked to them on the Accounts page). Left out when it is added: all, and linked for google, where anyone has an account. One of `all`, `groups`, `domain`, `linked`.
- `groups` (list of string, optional): With groups: whose people. The whole of what the service calls a group: its name, its path (/staff/players) or its place in a directory. A directory's group is kept by its place: a name that several have is refused with the places.
- `domain` (string, optional): With domain: which one.
- `admin_groups` (list of string, optional): The groups that get admin rights, named as groups are. Empty: the Accounts page says who has them.

Answer: `201` with [SignInProviderAnswer](#signinprovideranswer).

Refusals:

- `400 bad_fields`: Settings that cannot be kept as they are (fields names each and why).

#### `PUT /sign-in/order`

The order people see the services in and directories are asked in.

Body (JSON):

- `providers` (list of string): The services' ids in their new order; those left out come after them.

Answer: `200` with [SignInProviderList](#signinproviderlist).

#### `POST /sign-in/test`

Checks a sign-in service that is not added, as the page's steps do. Asks the service itself, ten seconds at most, and keeps nothing.

Body (JSON):

- `preset` (string): Which service it is. One of `keycloak`, `entra`, `google`, `authentik`, `adfs`, `okta`, `oidc`, `ad`, `openldap`, `freeipa`, `389ds`, `ldap`.
- `key` (string, optional): With a page of its own: the end of its return address, /opendmtq/sso/callback/&lt;key&gt;: lower-case letters, digits and hyphens. Left out: the one GET /sign-in/presets gives. It never changes.
- `name` (string, optional): Its name on the sign-in pages, 40 characters at most. Left out when it is added: the preset's own.
- `doors` (list of string, optional): Where it signs people in: admin (the admin pages), site (the players' site), launcher (the PC client). Left out when it is added: site and launcher.
- `address` (string, optional): Where it is (keycloak, authentik, adfs, okta, and a directory's host, host:port or whole address, several with spaces between them: the next is asked where one does not answer).
- `realm` (string, optional): keycloak: the realm.
- `tenant` (string, optional): entra: the directory (tenant) ID, or one of its domains.
- `application` (string, optional): authentik: the application's slug.
- `issuer` (string, optional): oidc: the issuer, letter for letter as the service has it. Any other with its own page takes it in place of its answers.
- `client_id` (string, optional): With a page of its own: the client's ID there.
- `client_secret` (string, optional): And its secret.
- `scopes` (string, optional): What its sign-in asks for, with spaces between them.
- `claim_login` (string, optional): The claim a new account's ID is made of.
- `claim_groups` (string, optional): The claim that lists a person's groups; a dot goes into an object (realm_access.roles).
- `sign_out_there` (boolean, optional): True to sign out there too, with the sign-out here.
- `bind_dn` (string, optional): A directory: the service account it is read with.
- `bind_password` (string, optional): And its password.
- `base` (string, optional): Where its people are. Left out: the directory's own place.
- `filter` (string, optional): How a person is found by the ID they type, {login} in its place.
- `group_lookup` (string, optional): How their groups are found: chain (Active Directory's own rule), memberof (the person's own list), search (the groups that name the person), auto (the person's list where there is one, else search).
- `groups_base` (string, optional): Where its groups are. Left out: where its people are.
- `groups_filter` (string, optional): How the groups that name a person are found, {dn} and {login} in their places.
- `attr_id` (string, optional): The attribute that never changes of a person.
- `attr_login` (string, optional): The attribute with a person's ID.
- `attr_name` (string, optional): The attribute with a person's name.
- `attr_mail` (string, optional): The attribute with a person's e-mail address.
- `tries` (integer, optional): The wrong passwords of one person in 30 minutes, 1 to 20, after which a directory is not asked for them; 4 unless set, 2 for 389ds. Where the directory's own count can be read, it is not asked for one that could lock them there either.
- `ca` (string, optional): The authority's certificate that signed its own, where it is no public one: its text (PEM), or, on a host install and the Windows zip, its file's path on the server PC. "" for none.
- `client_cert` (string, optional): This server's own certificate, where the service asks who connects: its text, or its path as with ca.
- `client_key` (string, optional): That certificate's key: its text, or its path as with ca. The text is kept encrypted, as every secret is.
- `client_key_password` (string, optional): The key's password.
- `who` (string, optional): Who may sign in: all (everyone with an account there), groups, domain (google: one Google Workspace domain), or linked (only accounts linked to them on the Accounts page). Left out when it is added: all, and linked for google, where anyone has an account. One of `all`, `groups`, `domain`, `linked`.
- `groups` (list of string, optional): With groups: whose people. The whole of what the service calls a group: its name, its path (/staff/players) or its place in a directory. A directory's group is kept by its place: a name that several have is refused with the places.
- `domain` (string, optional): With domain: which one.
- `admin_groups` (list of string, optional): The groups that get admin rights, named as groups are. Empty: the Accounts page says who has them.
- `login` (string, optional): A directory: one person's ID there to look up, with no password.

Answer: `200` with [SignInTest](#signintest).

Refusals:

- `400 bad_fields`: Settings that cannot be kept as they are (fields names each and why).

#### `GET /sign-in/trials/{trial}`

What came of a trial sign-in, once.

Parameters:

- `trial` (path, string): A trial sign-in's id, as the answer that made it gives it.

Answer: `200` with [SignInTrialResult](#signintrialresult).

#### `GET /sign-in/providers/{provider}`

One sign-in service.

Parameters:

- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Answer: `200` with [SignInProviderAnswer](#signinprovideranswer).

Refusals:

- `404 provider_not_found`: No such sign-in service.

#### `PUT /sign-in/providers/{provider}`

Changes a sign-in service; what is left out stays as it is. A secret is kept for the address it was saved for: with another address it is sent again (400 bad_fields, `secret_again`).

Parameters:

- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Body (JSON):

- `name` (string, optional): Its name on the sign-in pages, 40 characters at most. Left out when it is added: the preset's own.
- `doors` (list of string, optional): Where it signs people in: admin (the admin pages), site (the players' site), launcher (the PC client). Left out when it is added: site and launcher.
- `address` (string, optional): Where it is (keycloak, authentik, adfs, okta, and a directory's host, host:port or whole address, several with spaces between them: the next is asked where one does not answer).
- `realm` (string, optional): keycloak: the realm.
- `tenant` (string, optional): entra: the directory (tenant) ID, or one of its domains.
- `application` (string, optional): authentik: the application's slug.
- `issuer` (string, optional): oidc: the issuer, letter for letter as the service has it. Any other with its own page takes it in place of its answers.
- `client_id` (string, optional): With a page of its own: the client's ID there.
- `client_secret` (string, optional): And its secret.
- `scopes` (string, optional): What its sign-in asks for, with spaces between them.
- `claim_login` (string, optional): The claim a new account's ID is made of.
- `claim_groups` (string, optional): The claim that lists a person's groups; a dot goes into an object (realm_access.roles).
- `sign_out_there` (boolean, optional): True to sign out there too, with the sign-out here.
- `bind_dn` (string, optional): A directory: the service account it is read with.
- `bind_password` (string, optional): And its password.
- `base` (string, optional): Where its people are. Left out: the directory's own place.
- `filter` (string, optional): How a person is found by the ID they type, {login} in its place.
- `group_lookup` (string, optional): How their groups are found: chain (Active Directory's own rule), memberof (the person's own list), search (the groups that name the person), auto (the person's list where there is one, else search).
- `groups_base` (string, optional): Where its groups are. Left out: where its people are.
- `groups_filter` (string, optional): How the groups that name a person are found, {dn} and {login} in their places.
- `attr_id` (string, optional): The attribute that never changes of a person.
- `attr_login` (string, optional): The attribute with a person's ID.
- `attr_name` (string, optional): The attribute with a person's name.
- `attr_mail` (string, optional): The attribute with a person's e-mail address.
- `tries` (integer, optional): The wrong passwords of one person in 30 minutes, 1 to 20, after which a directory is not asked for them; 4 unless set, 2 for 389ds. Where the directory's own count can be read, it is not asked for one that could lock them there either.
- `ca` (string, optional): The authority's certificate that signed its own, where it is no public one: its text (PEM), or, on a host install and the Windows zip, its file's path on the server PC. "" for none.
- `client_cert` (string, optional): This server's own certificate, where the service asks who connects: its text, or its path as with ca.
- `client_key` (string, optional): That certificate's key: its text, or its path as with ca. The text is kept encrypted, as every secret is.
- `client_key_password` (string, optional): The key's password.
- `who` (string, optional): Who may sign in: all (everyone with an account there), groups, domain (google: one Google Workspace domain), or linked (only accounts linked to them on the Accounts page). Left out when it is added: all, and linked for google, where anyone has an account. One of `all`, `groups`, `domain`, `linked`.
- `groups` (list of string, optional): With groups: whose people. The whole of what the service calls a group: its name, its path (/staff/players) or its place in a directory. A directory's group is kept by its place: a name that several have is refused with the places.
- `domain` (string, optional): With domain: which one.
- `admin_groups` (list of string, optional): The groups that get admin rights, named as groups are. Empty: the Accounts page says who has them.
- `links` (string, optional): Where the change may make it another service while accounts are linked to its people: keep (the same service at a new address, the accounts stay linked) or drop (another service, the links go and the accounts stay). One of `keep`, `drop`.

Answer: `200` with [SignInChanged](#signinchanged).

Refusals:

- `400 bad_fields`: Settings that cannot be kept as they are (fields names each and why).
- `404 provider_not_found`: No such sign-in service.
- `409 links_asked`: It may be another service now, and links says nothing of the accounts (linked: how many).

#### `DELETE /sign-in/providers/{provider}`

Removes a sign-in service. The accounts stay, without their links to it.

Parameters:

- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Answer: `200` with [SignInRemoved](#signinremoved).

Refusals:

- `404 provider_not_found`: No such sign-in service.

#### `POST /sign-in/providers/{provider}/enable`

Turns a sign-in service on.

Parameters:

- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Answer: `200` with [SignInProviderAnswer](#signinprovideranswer).

Refusals:

- `404 provider_not_found`: No such sign-in service.
- `409 already_so`: It is on already.

#### `POST /sign-in/providers/{provider}/disable`

Turns a sign-in service off. Nobody signs in with it and its button is gone; its settings, its links and the sign-ins made with it stay.

Parameters:

- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Answer: `200` with [SignInProviderAnswer](#signinprovideranswer).

Refusals:

- `404 provider_not_found`: No such sign-in service.
- `409 already_so`: It is off already.

#### `POST /sign-in/providers/{provider}/test`

Tests a sign-in service as it is, or with changes that are not kept. Without a body it is the tile's Test, and what comes of it is the service's state.

Parameters:

- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Body (JSON):

- `name` (string, optional): Its name on the sign-in pages, 40 characters at most. Left out when it is added: the preset's own.
- `doors` (list of string, optional): Where it signs people in: admin (the admin pages), site (the players' site), launcher (the PC client). Left out when it is added: site and launcher.
- `address` (string, optional): Where it is (keycloak, authentik, adfs, okta, and a directory's host, host:port or whole address, several with spaces between them: the next is asked where one does not answer).
- `realm` (string, optional): keycloak: the realm.
- `tenant` (string, optional): entra: the directory (tenant) ID, or one of its domains.
- `application` (string, optional): authentik: the application's slug.
- `issuer` (string, optional): oidc: the issuer, letter for letter as the service has it. Any other with its own page takes it in place of its answers.
- `client_id` (string, optional): With a page of its own: the client's ID there.
- `client_secret` (string, optional): And its secret.
- `scopes` (string, optional): What its sign-in asks for, with spaces between them.
- `claim_login` (string, optional): The claim a new account's ID is made of.
- `claim_groups` (string, optional): The claim that lists a person's groups; a dot goes into an object (realm_access.roles).
- `sign_out_there` (boolean, optional): True to sign out there too, with the sign-out here.
- `bind_dn` (string, optional): A directory: the service account it is read with.
- `bind_password` (string, optional): And its password.
- `base` (string, optional): Where its people are. Left out: the directory's own place.
- `filter` (string, optional): How a person is found by the ID they type, {login} in its place.
- `group_lookup` (string, optional): How their groups are found: chain (Active Directory's own rule), memberof (the person's own list), search (the groups that name the person), auto (the person's list where there is one, else search).
- `groups_base` (string, optional): Where its groups are. Left out: where its people are.
- `groups_filter` (string, optional): How the groups that name a person are found, {dn} and {login} in their places.
- `attr_id` (string, optional): The attribute that never changes of a person.
- `attr_login` (string, optional): The attribute with a person's ID.
- `attr_name` (string, optional): The attribute with a person's name.
- `attr_mail` (string, optional): The attribute with a person's e-mail address.
- `tries` (integer, optional): The wrong passwords of one person in 30 minutes, 1 to 20, after which a directory is not asked for them; 4 unless set, 2 for 389ds. Where the directory's own count can be read, it is not asked for one that could lock them there either.
- `ca` (string, optional): The authority's certificate that signed its own, where it is no public one: its text (PEM), or, on a host install and the Windows zip, its file's path on the server PC. "" for none.
- `client_cert` (string, optional): This server's own certificate, where the service asks who connects: its text, or its path as with ca.
- `client_key` (string, optional): That certificate's key: its text, or its path as with ca. The text is kept encrypted, as every secret is.
- `client_key_password` (string, optional): The key's password.
- `who` (string, optional): Who may sign in: all (everyone with an account there), groups, domain (google: one Google Workspace domain), or linked (only accounts linked to them on the Accounts page). Left out when it is added: all, and linked for google, where anyone has an account. One of `all`, `groups`, `domain`, `linked`.
- `groups` (list of string, optional): With groups: whose people. The whole of what the service calls a group: its name, its path (/staff/players) or its place in a directory. A directory's group is kept by its place: a name that several have is refused with the places.
- `domain` (string, optional): With domain: which one.
- `admin_groups` (list of string, optional): The groups that get admin rights, named as groups are. Empty: the Accounts page says who has them.
- `login` (string, optional): A directory: one person's ID there to look up, with no password.

Answer: `200` with [SignInTest](#signintest).

Refusals:

- `400 bad_fields`: Settings that cannot be kept as they are (fields names each and why).
- `404 provider_not_found`: No such sign-in service.

#### `POST /sign-in/providers/{provider}/try`

Makes an address for a trial sign-in, which signs nobody in here. Opened in a browser within ten minutes, it goes to the service and back, and says who it is there and what they are here.

Parameters:

- `provider` (path, string): A sign-in service's id, as the list of them gives it.

Answer: `200` with [SignInTrial](#signintrial).

Refusals:

- `404 provider_not_found`: No such sign-in service.
- `409 no_trial`: A directory has no page of its own to sign in on.

### Tokens

The Accounts page: the API's tokens.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /tokens`](#get-tokens) | read | Every API token, with whose it is and whether it works. Never the tokens themselves. |
| [`POST /tokens`](#post-tokens) | write | Makes a token for the same admin as the token that asks. |
| [`DELETE /tokens/{token}`](#delete-tokenstoken) | write | Revokes a token for good. It may be the token that asks. |

#### `GET /tokens`

Every API token, with whose it is and whether it works. Never the tokens themselves.

Answer: `200` with [TokenList](#tokenlist).

#### `POST /tokens`

Makes a token for the same admin as the token that asks. The token comes back this once; only its hash is kept.

Body (JSON):

- `name` (string): What it is for, 1 to 40 characters.
- `scope` (string): What it may do: read only answers GET, and not a backup's download or a look at the server PC's folders; metrics reads the figures alone (/opendmtq/metrics, where only a token reads them). One of `read`, `write`, `metrics`.

Answer: `201` with [TokenMade](#tokenmade).

Refusals:

- `400 bad_name`: No name, or one over 40 characters.

#### `DELETE /tokens/{token}`

Revokes a token for good. It may be the token that asks.

Parameters:

- `token` (path, string): A token's id (the 12 hex digits after odq_ in the token).

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 token_not_found`: No such token.

### Broadcasts

The Broadcasts page's top: broadcasts on or off for the server, and their settings.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /broadcasts`](#get-broadcasts) | read | The server's broadcasts: on or off, what new players start with, the quality, and who is switched on and on air. |
| [`PUT /broadcasts`](#put-broadcasts) | write | Turns broadcasts on or off for the server, sets what new players start with and the quality. |

#### `GET /broadcasts`

The server's broadcasts: on or off, what new players start with, the quality, and who is switched on and on air.

Answer: `200` with [BroadcastSettings](#broadcastsettings).

#### `PUT /broadcasts`

Turns broadcasts on or off for the server, sets what new players start with and the quality. What is left out stays as it is. Off: phones and PCs send nothing and the site shows nothing of broadcasts; each player's switch is kept, each player switched on is told once in the game that their broadcast ended, every live window goes at once and running recordings are closed. On: each player switched on is told in the game, between songs. Players switched off hear of neither: nothing changes for them. New players turned to start on: every player already there counts as chosen for, so only those who come after start on. Phones and the PC client follow a new quality within 15 seconds.

Body (JSON):

- `on` (boolean, optional): Broadcasts on or off for the server.
- `new_players` (boolean, optional): Whether a new player's switch starts on.
- `quality` (string, optional): light, standard, smooth or sharp. One of `light`, `standard`, `smooth`, `sharp`.

Answer: `200` with [BroadcastSettings](#broadcastsettings).

Refusals:

- `400 bad_body`: None of the three was sent.
- `400 bad_field`: A quality there is not.

### Recordings

The Broadcasts page's recordings.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /recordings`](#get-recordings) | read | Every recording of a broadcast, newest first. |
| [`GET /recordings/limits`](#get-recordingslimits) | read | The limits the recordings are kept to, and how much of the disk they take. |
| [`PUT /recordings/limits`](#put-recordingslimits) | write | Sets the limits: a total size and an age. |
| [`POST /recordings/delete`](#post-recordingsdelete) | write | Deletes recordings: those named, or all of one player's. |
| [`GET /recordings/{player}/{recording}`](#get-recordingsplayerrecording) | read | One recording and its files. |
| [`GET /recordings/{player}/{recording}/download`](#get-recordingsplayerrecordingdownload) | read | A recording as one MPEG-TS file. |
| [`GET /recordings/{player}/{recording}/files/{part}`](#get-recordingsplayerrecordingfilespart) | read | A recording's playlist or one of its segments, for a player such as hls.js. |
| [`POST /recordings/{player}/{recording}/hide`](#post-recordingsplayerrecordinghide) | write | Hides a recording from players. |
| [`POST /recordings/{player}/{recording}/show`](#post-recordingsplayerrecordingshow) | write | Shows a hidden recording to players again. |
| [`DELETE /recordings/{player}/{recording}`](#delete-recordingsplayerrecording) | write | Deletes a recording. |

#### `GET /recordings`

Every recording of a broadcast, newest first.

Answer: `200` with [RecordingList](#recordinglist).

#### `GET /recordings/limits`

The limits the recordings are kept to, and how much of the disk they take.

Answer: `200` with [Limits](#limits).

#### `PUT /recordings/limits`

Sets the limits: a total size and an age. Lower limits delete recordings at once and for good. Without confirm they are refused with what they would delete.

Body (JSON):

- `cap_gb` (number): Their total size at most, in GB (0.001 to 1000000).
- `days` (integer): Their age at most, in days (1 to 36500).
- `confirm` (boolean, optional): True to save limits that delete recordings.

Answer: `200` with [Limits](#limits).

Refusals:

- `400 bad_limits`: Not numbers in those ranges.
- `409 would_delete`: They would delete recordings (the message says how many), and confirm was not true.

#### `POST /recordings/delete`

Deletes recordings: those named, or all of one player's. A recording still being made is kept.

Body (JSON):

- `items` (list of string, optional): The recordings, as &lt;player&gt;/&lt;id&gt; (their key).
- `player` (integer, optional): A player whose every recording goes.

Answer: `200` with [RecordingsDone](#recordingsdone).

Refusals:

- `400 bad_body`: Neither items nor player, or both.
- `404 recording_not_found`: None of them is there.
- `409 recording_open`: They are all still being made.

#### `GET /recordings/{player}/{recording}`

One recording and its files.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `recording` (path, integer): A recording's id: the moment it began, in seconds since 1970.

Answer: `200` with [RecordingFiles](#recordingfiles).

Refusals:

- `404 recording_not_found`: No such recording.

#### `GET /recordings/{player}/{recording}/download`

A recording as one MPEG-TS file.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `recording` (path, integer): A recording's id: the moment it began, in seconds since 1970.

Answer: `200` with the file itself (`video/mp2t`).

Refusals:

- `404 not_found`: No such recording, or one still being made.

#### `GET /recordings/{player}/{recording}/files/{part}`

A recording's playlist or one of its segments, for a player such as hls.js.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `recording` (path, integer): A recording's id: the moment it began, in seconds since 1970.
- `part` (path, string): A recording's playlist (index.m3u8) or one of its segments (&lt;n&gt;.ts).

Answer: `200` with the file itself (`application/vnd.apple.mpegurl` or `video/mp2t`).

Refusals:

- `404 not_found`: No such file.

#### `POST /recordings/{player}/{recording}/hide`

Hides a recording from players.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `recording` (path, integer): A recording's id: the moment it began, in seconds since 1970.

Answer: `200` with [RecordingAnswer](#recordinganswer).

Refusals:

- `404 recording_not_found`: No such recording.

#### `POST /recordings/{player}/{recording}/show`

Shows a hidden recording to players again.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `recording` (path, integer): A recording's id: the moment it began, in seconds since 1970.

Answer: `200` with [RecordingAnswer](#recordinganswer).

Refusals:

- `404 recording_not_found`: No such recording.

#### `DELETE /recordings/{player}/{recording}`

Deletes a recording.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `recording` (path, integer): A recording's id: the moment it began, in seconds since 1970.

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 recording_not_found`: No such recording.
- `409 recording_open`: It is still being made.

### Backups

The Backups page.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /backups`](#get-backups) | read | Every backup, newest first. |
| [`POST /backups`](#post-backups) | write | Makes a backup now: the database, the signing key and the added songs. |
| [`POST /backups/upload`](#post-backupsupload) | write | Brings in a backup archive (.tar.gz, 1 GB at most) from elsewhere. |
| [`GET /backups/auto`](#get-backupsauto) | read | The daily backup: on or off, those kept, when the next comes. |
| [`PUT /backups/auto`](#put-backupsauto) | write | Turns the daily backup on or off. |
| [`GET /backups/{backup}/download`](#get-backupsbackupdownload) | write | A backup archive. |
| [`POST /backups/{backup}/restore`](#post-backupsbackuprestore) | write | Restores a backup while the server runs. |
| [`POST /backups/{backup}/key`](#post-backupsbackupkey) | write | Puts the backup's signing key in place of the server's, and nothing else of it. |
| [`DELETE /backups/{backup}`](#delete-backupsbackup) | write | Deletes a backup. |

#### `GET /backups`

Every backup, newest first.

Answer: `200` with [BackupList](#backuplist).

#### `POST /backups`

Makes a backup now: the database, the signing key and the added songs.

Answer: `201` with [BackupAnswer](#backupanswer).

Refusals:

- `409 busy`: A restore runs.
- `500 backup_failed`: It could not be made (the message says why: a full disk, a busy database).

#### `POST /backups/upload`

Brings in a backup archive (.tar.gz, 1 GB at most) from elsewhere. It joins the list; POST /backups/{backup}/restore puts it in place.

Upload (multipart/form-data): `file`, the backup archive (.tar.gz).

Answer: `201` with [BackupAnswer](#backupanswer).

Refusals:

- `400 no_file`: No .tar.gz in the file field.
- `413 too_large`: Over 1 GB.
- `422 not_backup`: Not a backup: no database in it.
- `422 backup_changed`: Its bytes changed, or it was cut short, after it was made (its gzip check fails).
- `500 upload_failed`: It could not be kept (a full disk).

#### `GET /backups/auto`

The daily backup: on or off, those kept, when the next comes.

Answer: `200` with [DailyBackup](#dailybackup).

#### `PUT /backups/auto`

Turns the daily backup on or off.

Body (JSON):

- `on` (boolean): True for on.

Answer: `200` with [DailyBackup](#dailybackup).

#### `GET /backups/{backup}/download`

A backup archive. A write token's: it holds the accounts' password hashes and the app's signing key, more than a token that only watches may take away. Keep it where only you can read it.

Parameters:

- `backup` (path, string): A backup's file name, as the list of backups gives it.

Answer: `200` with the file itself (`application/gzip`).

Refusals:

- `404 backup_not_found`: No such backup.

#### `POST /backups/{backup}/restore`

Restores a backup while the server runs. The current state is backed up first. Who is broadcasting, the site's accounts, the API's tokens, the game's sign-ins and the webhooks stay as they are now: they are put into the restored database before it takes the current one's place, and nothing of the restored data goes to a chat. A server with no account yet, but for those of people who only signed in through a sign-in service, takes the backup's accounts; one with nothing of its own yet (no account, player or play: a new PC, or the new database of a move by a backup and its restore) takes the backup's API tokens (beside any made on it since), game sign-ins and broadcast switches and settings too, and its webhooks where it has none. The job's log says how many accounts and which sign-in services of the backup did not come, and which services need their secret entered again.

Parameters:

- `backup` (path, string): A backup's file name, as the list of backups gives it.

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `404 backup_not_found`: No such backup.
- `409 busy`: Another restore runs.

#### `POST /backups/{backup}/key`

Puts the backup's signing key in place of the server's, and nothing else of it. The Backups page's Restore the signing key, under a backup's More (and Docker Compose's ./opendmtq restore &lt;backup&gt; --key-only): the database, the added songs and the settings stay as they are. The way back for a server whose key went missing, as phones update only with the key their app was signed with. The key before it goes to a folder of its own beside it, and the app is built again with the restored key.

Parameters:

- `backup` (path, string): A backup's file name, as the list of backups gives it.

Answer: `200` with [KeyRestored](#keyrestored).

Refusals:

- `404 backup_not_found`: No such backup.
- `409 busy`: A restore, a backup, a repair or a deletion of the server's data runs.
- `409 same_key`: The backup's key is the server's already: nothing changed.
- `422 no_key`: The backup holds no signing key: nothing changed.
- `422 backup_changed`: Its bytes changed, or it was cut short, after it was made (its gzip check fails).
- `422 not_backup`: Not a backup archive that can be read.

#### `DELETE /backups/{backup}`

Deletes a backup.

Parameters:

- `backup` (path, string): A backup's file name, as the list of backups gives it.

Answer: `200` with [Deleted](#deleted).

Refusals:

- `404 backup_not_found`: No such backup.

### Logs

The Logs page: requests, plays, changes.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /logs/requests`](#get-logsrequests) | read | The server's requests, filtered as on the Requests tab, with the last 24 hours added up. |
| [`GET /logs/requests/download`](#get-logsrequestsdownload) | read | All of the request log that is kept, as one file, oldest first. |
| [`GET /logs/plays`](#get-logsplays) | read | Every play, filtered as on the Plays tab, a page of 50 at a time, with what they add up to. |
| [`GET /logs/plays/download`](#get-logsplaysdownload) | read | Every play the filter leaves, all its pages in one spreadsheet (CSV, UTF-8). |
| [`GET /logs/changes`](#get-logschanges) | read | What was changed on the admin pages and through the API, sign-ins too. |

#### `GET /logs/requests`

The server's requests, filtered as on the Requests tab, with the last 24 hours added up.

Parameters:

- `q` (query, string, optional): Words the request's line holds.
- `status` (query, string, optional): Its result: a class, or err for every failure. One of `err`, `2xx`, `3xx`, `4xx`, `5xx`.
- `kind` (query, string, optional): What it was for. One of `game`, `files`, `app`, `site`, `live`, `admin`, `other`.
- `limit` (query, integer, optional): How many to list, 1 to 400 (400).

Answer: `200` with [RequestLog](#requestlog).

Refusals:

- `400 bad_query`: A filter that is not one of its values.

#### `GET /logs/requests/download`

All of the request log that is kept, as one file, oldest first.

Answer: `200` with the file itself (`text/plain`).

#### `GET /logs/plays`

Every play, filtered as on the Plays tab, a page of 50 at a time, with what they add up to.

Parameters:

- `q` (query, string, optional): Words the player's name, the song or the chart holds.
- `player` (query, integer, optional): One player's plays. A player with none gives none (the Plays tab shows every play then, as its list of players has no such name).
- `from` (query, string, optional): From this day (YYYY-MM-DD), on this server's clock.
- `to` (query, string, optional): To this day, the whole of it.
- `page` (query, integer, optional): The page (1). Past the last, the last.

Answer: `200` with [PlayLog](#playlog).

Refusals:

- `400 bad_query`: A day that is not YYYY-MM-DD, or a player or page that is not a number.

#### `GET /logs/plays/download`

Every play the filter leaves, all its pages in one spreadsheet (CSV, UTF-8).

Parameters:

- `q` (query, string, optional): As for /logs/plays.
- `player` (query, integer, optional): As for /logs/plays.
- `from` (query, string, optional): As for /logs/plays.
- `to` (query, string, optional): As for /logs/plays.

Answer: `200` with the file itself (`text/csv`).

Refusals:

- `400 bad_query`: As for /logs/plays.

#### `GET /logs/changes`

What was changed on the admin pages and through the API, sign-ins too.

Answer: `200` with [ChangeList](#changelist).

### Setup

The setup's four steps.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /setup`](#get-setup) | read | The setup's four steps: what each has and whether it is done. |
| [`GET /setup/found`](#get-setupfound) | read | The game's files found on the server PC: in the home folder, Downloads, the Desktop, Documents and OneDrive's folders. |
| [`GET /setup/folder`](#get-setupfolder) | write | A folder of the server PC, as the setup's folder picker shows it. |
| [`GET /setup/what`](#get-setupwhat) | write | What one file or folder of the server PC is to the import. |
| [`POST /setup/import`](#post-setupimport) | write | Imports the game's files from a folder or file on the server PC: the app, the client data, the song data. |
| [`PUT /setup/address`](#put-setupaddress) | write | Changes the address phones use to another private address of the server PC, and starts the server again for it. |
| [`POST /setup/player`](#post-setupplayer) | write | Makes an account for a player, as the setup's players step does: its password is made. |
| [`POST /setup/build`](#post-setupbuild) | write | Builds the app for this server's address, as the setup's last step does. |

#### `GET /setup`

The setup's four steps: what each has and whether it is done.

Answer: `200` with [SetupState](#setupstate).

#### `GET /setup/found`

The game's files found on the server PC: in the home folder, Downloads, the Desktop, Documents and OneDrive's folders. A host install only. Each of those places is looked in, and each folder in it.

Answer: `200` with [FoundList](#foundlist).

Refusals:

- `404 host_only`: Not a host install.

#### `GET /setup/folder`

A folder of the server PC, as the setup's folder picker shows it. A host install only, and a write token's: any folder the server can read. A file's path gives its folder, with the file picked. With it the places the picker goes to in one step, as the setup page shows them.

Parameters:

- `path` (query, string, optional): The folder, as typed or pasted: quotes around it go, and ~ is the home folder. $NAME and %NAME% stay as they are written. A path on another computer is refused, and on Windows any path but a drive letter's. Left out: Downloads.

Answer: `200` with [Folder](#folder).

Refusals:

- `404 host_only`: Not a host install.
- `400 network_path`: A path on another computer (a network share), or on Windows not a drive letter's.
- `404 cannot_open`: The folder is not there, or cannot be read: nearest names the folder the page opens instead.

#### `GET /setup/what`

What one file or folder of the server PC is to the import. A host install only, and a write token's, as for /setup/folder. An archive's look can take 7-Zip a second.

Parameters:

- `path` (query, string): The file or folder, as for /setup/folder.

Answer: `200` with [What](#what).

Refusals:

- `404 host_only`: Not a host install.
- `400 network_path`: A path on another computer (a network share), or on Windows not a drive letter's.

#### `POST /setup/import`

Imports the game's files from a folder or file on the server PC: the app, the client data, the song data. A host install only. Then the song list is made. Song data alone is imported as the songs whatever songs says.

Body (JSON):

- `path` (string): The folder or file.
- `songs` (boolean, optional): True (the default) to import the song data too.

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `404 host_only`: Not a host install: use ./opendmtq import.
- `400 no_path`: No path.
- `400 network_path`: A path on another computer (a network share), or on Windows not a drive letter's.
- `404 path_not_found`: Nothing at the path.
- `400 cannot_read`: It cannot be read.
- `400 too_wide`: A whole drive or the home folder.
- `409 busy`: An import or a build runs.

#### `PUT /setup/address`

Changes the address phones use to another private address of the server PC, and starts the server again for it. A host install only. The port stays as it is. The app is built for the new address at the start.

Body (JSON):

- `address` (string): A private IPv4 address: one of the choices GET /setup gives, or any other private address, as the setup page takes one typed. Loopback and link-local addresses are refused; the address is not checked against the ones this PC has.

Answer: `202` with [Restarting](#restarting).

Refusals:

- `404 host_only`: Not a host install: use ./opendmtq host.
- `400 bad_address`: Not a private address phones can reach.
- `409 same_address`: The server uses it already.
- `409 busy`: An import or a build runs.

#### `POST /setup/player`

Makes an account for a player, as the setup's players step does: its password is made.

Body (JSON):

- `name` (string): Its ID: 3 to 20 Latin letters, digits, dots, dashes or underscores.

Answer: `201` with [AccountPassword](#accountpassword).

Refusals:

- `400 bad_id`: Not an ID.
- `409 id_taken`: The ID is taken, as at POST /accounts.

#### `POST /setup/build`

Builds the app for this server's address, as the setup's last step does.

Answer: `202` with [JobAnswer](#jobanswer).

Refusals:

- `409 no_client`: No client to build from.
- `409 build_running`: A build runs already.
- `409 busy`: An import runs.

### Site

What the players' site shows.

| Route | Scope | What it does |
|:---|:---:|:---|
| [`GET /site/home`](#get-sitehome) | read | The home page: the app, the best players, the newest records, the broadcasts. |
| [`GET /site/songs`](#get-sitesongs) | read | The song list players see, by title, with the records on each. |
| [`GET /site/songs/{song}`](#get-sitesongssong) | read | A song's page: the song, who made it, its charts. |
| [`GET /site/charts/{chart}/ranking`](#get-sitechartschartranking) | read | A chart's leaderboard: the best 100. |
| [`GET /site/rankings`](#get-siterankings) | read | The rankings, by a tab of the rankings page. |
| [`GET /site/rankings/month`](#get-siterankingsmonth) | read | This month's rankings, as the game ranks them, and the months before. |
| [`GET /site/players/{player}`](#get-siteplayersplayer) | read | A player's page: figures, rank, grades, the last 12 weeks, levels, recent plays, broadcasts. |
| [`GET /site/players/{player}/records`](#get-siteplayersplayerrecords) | read | A player's best records, all of them. |
| [`GET /site/plays/recent`](#get-siteplaysrecent) | read | The newest plays, or the newest records as the home page lists them. |
| [`POST /site/link`](#post-sitelink) | write | A one-time link that signs a browser in to the players' site as the token's admin, as the PC client's My page on the site does for its own sign-in. |
| [`GET /site/live`](#get-sitelive) | read | Who is on air now, and the recordings players may watch. |
| [`GET /site/live/{player}/files/{part}`](#get-siteliveplayerfilespart) | read | A broadcast's live playlist or one of its segments, as the live page plays them. |

#### `GET /site/home`

The home page: the app, the best players, the newest records, the broadcasts.

Answer: `200` with [SiteHome](#sitehome).

#### `GET /site/songs`

The song list players see, by title, with the records on each.

Answer: `200` with [SiteSongList](#sitesonglist).

#### `GET /site/songs/{song}`

A song's page: the song, who made it, its charts.

Parameters:

- `song` (path, integer): A song's id.

Answer: `200` with [SiteSongPage](#sitesongpage).

Refusals:

- `404 song_not_found`: No such song.

#### `GET /site/charts/{chart}/ranking`

A chart's leaderboard: the best 100.

Parameters:

- `chart` (path, integer): A chart's id (the song list's pattern id).

Answer: `200` with [Board](#board).

Refusals:

- `404 chart_not_found`: No such chart.

#### `GET /site/rankings`

The rankings, by a tab of the rankings page.

Parameters:

- `sort` (query, string, optional): The tab: total best score (the default), S grades, perfect plays, charts played. One of `total`, `s_count`, `perfect`, `charts`.

Answer: `200` with [Rankings](#rankings).

Refusals:

- `400 bad_query`: Not one of the tabs.

#### `GET /site/rankings/month`

This month's rankings, as the game ranks them, and the months before.

Answer: `200` with [MonthRankings](#monthrankings).

#### `GET /site/players/{player}`

A player's page: figures, rank, grades, the last 12 weeks, levels, recent plays, broadcasts.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).

Answer: `200` with [SitePlayer](#siteplayer).

Refusals:

- `404 player_not_found`: No such player.

#### `GET /site/players/{player}/records`

A player's best records, all of them.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).

Answer: `200` with [SiteRecords](#siterecords).

Refusals:

- `404 player_not_found`: No such player.

#### `GET /site/plays/recent`

The newest plays, or the newest records as the home page lists them.

Parameters:

- `records` (query, boolean, optional): true: new records only, each with the best before it.
- `player` (query, integer, optional): One player's only.
- `limit` (query, integer, optional): How many, 1 to 100 (20).

Answer: `200` with [SitePlays](#siteplays).

Refusals:

- `400 bad_query`: A limit or a player that is not a number.

#### `POST /site/link`

A one-time link that signs a browser in to the players' site as the token's admin, as the PC client's My page on the site does for its own sign-in. The link is a path on the site (`/opendmtq/login.php?once=...`): opened in a browser on the server's address within a minute, it signs that browser in to the token's admin's account (the owner's ID for the owner's token) and opens `next`. It works once.

Body (JSON):

- `next` (string, optional, 200 characters at most): The site's page to open once signed in, a path on the site (default `/opendmtq/`).

Answer: `200` with [SiteLink](#sitelink).

Refusals:

- `400 bad_field`: next is not a path on the site.
- `503 links_unavailable`: The link could not be kept beside the database.

#### `GET /site/live`

Who is on air now, and the recordings players may watch.

Answer: `200` with [SiteLive](#sitelive).

#### `GET /site/live/{player}/files/{part}`

A broadcast's live playlist or one of its segments, as the live page plays them. Only while the player's broadcast is switched on. The playlist names its segments relatively, so a player such as hls.js asks for them here too; after 30 seconds without video it ends.

Parameters:

- `player` (path, integer): A player's number (the game's player id, which the site's player.php?id= takes too).
- `part` (path, string): The live playlist (index.m3u8) or one of the segments it names (&lt;n&gt;.ts), while the broadcast runs.

Answer: `200` with the file itself (`application/vnd.apple.mpegurl` or `video/mp2t`).

Refusals:

- `404 not_found`: The broadcast is off, or no such file.

### Shapes

The objects the routes answer with, and the parts of some bodies. A field marked optional comes only with some answers, and may be left out of a body.

#### Error

What every refusal answers.

- `error` ([ErrorBody](#errorbody)): The refusal.

#### ErrorBody

A refusal.

- `code` (string): What went wrong, as a short word (snake_case). Each route lists its own.
- `message` (string): The same in an English sentence, for a person.
- `nearest` (string, optional): With 404 cannot_open from GET /setup/folder: the folder the setup's picker opens instead, the nearest one above that can be read.
- `fields` (object of string, optional): With 400 bad_fields: each setting of a sign-in service that cannot be kept, and why (missing, unknown, other_kind, taken, not_https, not_address, secret_again, group_unknown, group_twice...).
- `choices` (list of [GroupPlaces](#groupplaces), optional): With group_twice: the groups of that name in the directory, to send the place of one instead.
- `linked` (integer, optional): With 409 links_asked: how many accounts are linked to the service's people.

#### GroupPlaces

Groups of one name in a directory.

- `field` (string): The setting that names it. One of `groups`, `admin_groups`.
- `group` (string): The name, as it was sent.
- `places` (list of string): Where each of them is (cn=players,ou=groups,dc=example,dc=com).

#### Job

Work that runs in the background: an app build, an import, a restore, and on the admin pages a backup made, a change to the songs, a repair or a deletion of the server's data, and Play on this PC.

- `id` (string): Its id, for GET /jobs/{job}.
- `kind` (string): What it does. One of `build`, `import`, `restore`, `backup`, `songs`, `repair`, `delete-data`, `pc-client`, `db-move`, `db-migrate`.
- `state` (string): Where it is. One of `running`, `done`, `failed`.
- `started` (integer): When it started (Unix time).
- `log` (list of string): Its last 200 lines of output.
- `why` (string, or null): Why it failed, when that can be said in words.
- `host` (string, optional): A build's address.
- `path` (string, optional): An import's folder or file on the server PC.
- `backup` (string, optional): A restore's backup.
- `parts` (list of string, optional): A deletion's parts of the server's data.
- `target` (string, optional): A move's new database, as the Database tile shows it (never a password).
- `stage` (integer, optional): Where an import or a build is, by its own output: an import 0 (taking the game's Android app), 1 (copying the client data and the song data), 2 (making the song list); a build 0 (unpacking the game's Android app), 1 (setting it to the address), 2 (packing it again and signing it).
- `failed_at` (integer, optional): The stage a failure belongs to where it is not the one the job had come to: a build refused for its signing key before its first stage's work, 2.

#### JobAnswer

A job.

- `job` ([Job](#job)): The job.

#### JobList

The jobs this service keeps.

- `items` (list of [Job](#job)): The last twenty, and every one running, newest first.

#### StatusFacts

What the status page says.

- `version` (string, or null): The version of OpenDMTQ this server runs, when known.
- `address` (string): The address phones use (PUBLIC_HOST).
- `instance` (string): Which run of the admin service answers: it changes when the service starts again.
- `game_server` ([GameServer](#gameserver)): How the game server answered just now.
- `counts` ([Counts](#counts), or null): The numbers; null while the database cannot be read.
- `recent` (list of [DashPlay](#dashplay)): The newest plays.
- `backups` ([BackupFacts](#backupfacts)): The backups made here.
- `app` ([AppFacts](#appfacts)): The app on offer.
- `maintenance` (boolean): True while the maintenance notice is on.
- `recordings` (integer): How many recordings are kept, counted with the disk's figures: at most every minute, and again after one is deleted.
- `disk` ([Disk](#disk)): The data disk.
- `attention` (list of [Attention](#attention)): What needs a look, as the status page lists it.

#### GameServer

The game server's health, as the status page reads it.

- `answering` (boolean): True when it answered.
- `ok` (boolean): True when it answered that all is well.
- `problem` (string, or null): What it says is wrong, when it answered and is not well.
- `waiting_for_files` (boolean): True when only the client data is missing: a server being set up.
- `health` ([Health](#health), or null): Its own answer, as /opendmtq/health.php gives it.

#### Health

The game server's health check (/opendmtq/health.php). Other fields may come with it.

- `ok` (boolean): True when the server can serve the game.
- `host` (string): The address phones use.
- `songs` (integer): Songs on offer (hidden ones not counted).
- `game_data` (boolean): True when the client data is there.
- `patch` (string): The client data's version the game is told of.
- `database` (boolean): True when the database can be read.
- `players` (integer, or null): Players.
- `apk` (object, or null): The app on offer: file, host, built_at.
- `apk_matches_host` (boolean, or null): True when that app is for this address.
- `https` (boolean): True when browsers are sent to HTTPS.
- `role` (string): api, or assets for a replica that serves files only.
- `writable` (boolean, or null): True when the database can be written.

#### Counts

The status page's numbers.

- `players` (integer): Players.
- `records` (integer): Best records: one per player and chart.
- `plays_today` (integer): Plays in the last 24 hours.
- `plays_week` (integer): Plays in the last 7 days.
- `active_week` (integer): Players who played in the last 7 days.
- `live` (integer): Players on air now (none while broadcasts are off).
- `broadcasts` (boolean): True while broadcasts are on for the server (GET /broadcasts).

#### DashPlay

A play on the status page.

- `player` (integer): The player's number.
- `name` (string): The player's name.
- `song` (string): The song's title (empty for a chart the server does not list).
- `chart` (string): The chart, as the game names it (2LINE Hard 5).
- `score` (integer): The score.
- `grade` (string): The grade.
- `new_record` (boolean): True when it beat the player's best.
- `keys` (boolean): True when it was played with the keyboard of the PC client's player.
- `at` (integer): When (Unix time).

#### BackupFacts

The backups, as the status page counts them.

- `newest` (string, or null): The newest backup made here (uploaded ones do not count).
- `newest_at` (integer, or null): When it was made (Unix time).
- `daily` (boolean): True while the daily backup is on.
- `daily_failure` (string, or null): Why the last look could not make the daily backup.

#### AppFacts

The app on offer, as the status page has it.

- `on_offer` ([Build](#build), or null): The build the site offers.
- `build_error` (string, or null): Why the last build for this address failed; null without a client to build from (the builder's try at a new server's first start is the setup's next step, not a failure).
- `other_address` (boolean): True when the app on offer is for another address.
- `client` (boolean): True when there is a client to build from (the game's Android app, which the setup's first step imports).

#### Disk

The data disk.

- `total` (integer): Its size (bytes).
- `used` (integer): In use (bytes).
- `free` (integer): Free (bytes).
- `parts` ([DiskParts](#diskparts)): What takes it.

#### DiskParts

What takes the data disk (bytes), counted at most every minute: OpenDMTQ's parts, each folder as it is on this disk, a file linked twice once; then what is not OpenDMTQ's, and what is free.

- `recordings` (integer): Recordings.
- `backups` (integer): Backups.
- `builds` (integer): The apps for players and what the builder keeps to make them: the installer for Windows, the runtime for newer phones, the signing key (data/apk, but the game's client).
- `songs` (integer): Added songs.
- `database` (integer): The database.
- `game` (integer): The game's files brought in: the client data, the song data and the client (data/content, data/apk/base).
- `rest` (integer): The rest of what OpenDMTQ keeps: logs, settings, the site's copies of the jackets, broadcasts on their way.
- `other` (integer): Everything else on the disk.
- `free` (integer): Free.

#### Attention

A thing to look at.

- `level` (string): How much it matters. One of `warn`, `bad`.
- `text` (string): What it is, in words.
- `link` (string): The admin page that deals with it, or backup-now: POST /backups makes one, or lost-ok: DELETE /status/database-lost takes a lost database as it is.

#### Activity

What the status page's charts draw.

- `days` (list of [DayCount](#daycount)): Plays on each of the last 30 days, oldest first, on this server's clock.
- `hours` (list of list of integer): Plays by weekday (Monday first) and hour (0 to 23), over the last 4 weeks.
- `players` (list of [PlayerCount](#playercount)): Who played most over the last 30 days.
- `songs` (list of [SongCount](#songcount)): The most played songs over the last 30 days.
- `grades` (list of [GradeCount](#gradecount)): Best records by grade, S first.

#### DayCount

A day's plays.

- `day` (string): The day (YYYY-MM-DD).
- `plays` (integer): Plays.

#### PlayerCount

A player's plays.

- `player` (integer): The player's number.
- `name` (string): The player's name.
- `plays` (integer): Plays.

#### SongCount

A song's plays.

- `title` (string): The song's title.
- `plays` (integer): Plays, every chart of it together.

#### GradeCount

Records at a grade.

- `grade` (string): The grade.
- `records` (integer): Best records at it.

#### GradePlays

Plays at a grade.

- `grade` (string): The grade.
- `plays` (integer): Plays at it.

#### Machine

The machine the server runs on.

- `cores` (integer): Processors.
- `uptime` (integer, or null): Seconds since it started.
- `cpu` (number, or null): Processor use now (percent), null while measuring.
- `cpu_wait` (number, or null): The part of it waiting for the disk (percent).
- `memory` ([Amount](#amount), or null): Memory (bytes).
- `swap` ([Amount](#amount), or null): Swap (bytes).
- `disk` ([DiskSize](#disksize)): The data disk (bytes).
- `load` (list of number, or null): The load over 1, 5 and 15 minutes.
- `since` (integer): Since when the points are kept (Unix time).
- `points` (list of [MachinePoint](#machinepoint)): The last day, a point every five minutes.

#### Amount

An amount and how much of it is in use.

- `total` (integer): All of it.
- `used` (integer): In use.

#### DiskSize

A disk's size.

- `total` (integer): Its size.
- `used` (integer): In use.
- `free` (integer): Free.

#### MachinePoint

Five minutes of the machine.

- `at` (integer): When (Unix time).
- `cpu` (number): Average processor use (percent).
- `peak` (number): Highest processor use (percent).
- `wait` (number): Waiting for the disk (percent).
- `mem` (number, or null): Memory in use (percent).
- `game` (string, or null): How the game server answered; null while it waited for the game's files (a server being set up: nothing to keep yet). One of `ok`, `warn`, `bad`.

#### AppOnOffer

The app players get.

- `name` (string): The app's name on phones: TECHNIKA Q (&lt;server name&gt;).
- `address` (string): The address it should be built for: this server's.
- `on_offer` ([Build](#build), or null): The build the site offers.
- `state` (string, or null): What can be said of it: right for this server, a rebuild that failed, or for another address. One of `fits`, `rebuild_failed`, `other_address`.
- `says` (string, or null): The same in words.
- `build_error` (string, or null): Why the last build for this address failed.
- `icon` (boolean): True when its icon is kept (GET /app/icon).
- `windows` ([WindowsInstaller](#windowsinstaller), or null): The installer for Windows (the PC client) that the site offers computers (GET /app/windows); null on a server without it.
- `building` ([Job](#job), or null): A build running now.

#### WindowsInstaller

The installer for Windows (the PC client) as the builder keeps it, before the server's address goes on its end as it is handed out.

- `file` (string): Its file name as kept: OpenDMTQ-Setup.exe.
- `size` (integer): Its size as kept (bytes); handed out, it is longer by the server's address.
- `sha256` (string): Its SHA-256 as kept.
- `version` (string, or null): The OpenDMTQ version it is from; null for a copy put on the server by hand.
- `copied_at` (string): When the builder put it beside the app (YYYY-MM-DDTHH:MM:SS).

#### PcClientUpdates

The PC client's updates the site hands to the launchers that play on this server, at /updates/ on its one port, as the builder keeps them: those of the installer's version, checked against the OpenDMTQ project's signature.

- `version` (string, or null): The version they update to; null when the site hands out none (the launchers then look at GitHub's releases, up to this server's version).
- `files` (list of [UpdateFile](#updatefile)): Each file the site hands out: the update feed, the full package, the delta package, the release's checksums and their signature.
- `full` (string, or null): The full package's file name.
- `delta` (string, or null): The delta package's file name; null when there is none.
- `delta_from` (string, or null): The version the delta package starts from: a launcher of that version downloads it instead of the full package.
- `signed_by` (string, or null): The public key (hex) whose signature the checksums carry.
- `source` (string, or null): Where the builder took them from. One of `beside the code`, `data/apk`, `the release`.
- `kept_at` (string, or null): When the builder put them there (YYYY-MM-DDTHH:MM:SS).
- `refused` (list of string): What the builder refused of a release, the installer or these updates, each said in a sentence: a file the OpenDMTQ project did not sign, or any other refusal with the builder's own words after what it was of. A fetch that only failed is not among them: what was handed out stays.
- `installer_not_fetched` ([InstallerNotFetched](#installernotfetched), or null): The installer's fetch that failed within the day while the site hands out none, as the App page says it; null otherwise.

#### InstallerNotFetched

The installer for Windows that could not be fetched: the next app build after a day tries again by itself, and a build asked for now (POST /builds) tries at once.

- `at` (string): When the fetch failed (YYYY-MM-DDTHH:MM:SS).
- `next` (string): When an app build tries again by itself (YYYY-MM-DDTHH:MM:SS).
- `words` (string): The App page's sentence for it.

#### UpdateFile

One file of the PC client's updates.

- `file` (string): Its name, as the release has it and /updates/ hands it out.
- `size` (integer): Its size (bytes).
- `sha256` (string): Its SHA-256.

#### Build

A build of the app.

- `file` (string): Its file name.
- `address` (string): The address it is built for.
- `built_at` (string): When it was built, as its manifest says (YYYY-MM-DDTHH:MM:SS).
- `size` (integer): Its size (bytes).
- `sha256` (string): Its SHA-256, as its manifest says (empty for an older build).
- `runtime` (string, or null): The version of the arm32 runtime inside, for phones without 32-bit support.
- `label` (string, or null): The app's name on phones.
- `on_offer` (boolean): True for the one the site offers.
- `made_at` (integer): When the file was written (Unix time).

#### BuildList

The builds.

- `items` (list of [Build](#build)): Every build, newest first.

#### BuildAnswer

A build.

- `build` ([Build](#build)): The build.

#### Pruned

What a prune removed.

- `deleted` (integer): Builds deleted.
- `freed` (integer): Bytes freed.

#### Deleted

What was deleted.

- `deleted` (string): Its name or id.

#### Invite

Where players get the app.

- `url` (string): The download page by the address all phones use.
- `qr` (boolean): True when its QR code is there (GET /invite/qr).

#### Song

A song on the Songs page.

- `id` (integer): Its id.
- `name` (string): Its key in the song data.
- `title` (string): Its title.
- `artist` (string): Its artist.
- `charts` (integer): Its charts.
- `hidden` (boolean): True when it is hidden from the game's song list and the site.
- `source` (string): Where it came from: imported with the song data, or added as a song package. One of `imported`, `added`.
- `plays` (integer): Plays over the last 30 days, every chart together.
- `last_played` (integer, or null): When it was last played (Unix time).

#### SongList

The Songs page's list.

- `items` (list of [Song](#song)): Every song, imported ones first.
- `client_data` (boolean): True when the client data is there: without it the game cannot start.
- `tile_failures` (list of string): Why songs have no picture on their tile in the game's song list.

#### SongAnswer

A song.

- `song` ([Song](#song)): The song.

#### SongHidden

A song hidden or shown.

- `id` (integer): Its id.
- `title` (string): Its title (its id when it is not listed).
- `hidden` (boolean): True when it is hidden now.

#### Notice

The in-game maintenance notice.

- `on` (boolean): True while it is on: players see it and cannot start the game.
- `message` (string): What it says (empty: the usual words).
- `change` (integer): The number of its last change (turned on, a new message, ended), higher with each one; 0 before the first. The game's notice page is asked for under it, and players in the game are told of each change once.
- `changed_at` (integer, or null): When that change was made (Unix time); null before the first.

#### SiteNotice

The notice on the site: one line at the top of every page of the players' site, for everyone signed in.

- `text` (string): What it says; empty when there is none.
- `shown` (boolean): True while it is up: there is one, and its end has not come.
- `until` (integer, or null): When it ends by itself (Unix time); null for no end.
- `set_at` (integer, or null): When it was set (Unix time); null when there is none.
- `by` (string, or null): Who set it: the admin, or through the API the admin whose token it was.

#### Webhook

A chat the server sends messages to, through its webhook.

- `id` (integer): Its id.
- `address` (string): Its address masked: the host and the path, the secret at the path's end as dots and its last four characters. The whole address never leaves the server but for the chat.
- `kind` (string): The format its messages take, by its host: Discord's for Discord's hosts, Slack's for every other. One of `discord`, `slack`.
- `language` (string): The language of its messages. One of `en`, `ko`.
- `events` (list of string): What it hears of, in the card's order: live_on (a player starts broadcasting), live_off (their broadcast ends), chart_top (a new #1 on a song's chart, taken from another player), month_top (a new #1 of the month), quest_done (a player finishes a quest), song_opened (a locked song opens for a player), maint_on and maint_off (maintenance begins, ends).
- `made_by` (string): Who added it.
- `made_at` (integer): When it was added (Unix time).
- `last_sent` (integer, or null): When its last message went through (Unix time).
- `last_failure` ([WebhookFailure](#webhookfailure), or null): Its last failure, while nothing went through since.
- `waiting` (integer): Its messages waiting to be sent (tried again after a failure, or queued just now).
- `given_up` (integer): Its messages given up on, not sent within half an hour of what they tell.

#### WebhookFailure

A message a chat did not take.

- `at` (integer): When (Unix time).
- `code` (string): What happened: gone (404: no such webhook), refused (401, 403: its address is wrong or no longer valid), bad (another 4xx: the message refused), limited (429: the chat asked to wait), server (5xx), timeout, unreachable, redirect (the address leads elsewhere), local (its name leads to the server itself or its network link's own address). One of `gone`, `refused`, `bad`, `limited`, `server`, `timeout`, `unreachable`, `redirect`, `local`.
- `status` (integer, or null): The chat's HTTP status; null without an answer.
- `message` (string): The same in a sentence.

#### WebhookList

The webhooks.

- `items` (list of [Webhook](#webhook)): Every one, the first added first.

#### WebhookAnswer

A webhook.

- `webhook` ([Webhook](#webhook)): The webhook.

#### WebhookTest

A test message sent.

- `sent` (boolean): True when the chat took it.
- `status` (integer, or null): The chat's HTTP status; null without an answer.
- `code` (string, or null): When it did not go through, what happened, as a failure's code.
- `message` (string): How it went, in a sentence.

#### PasswordChanged

The owner's password changed.

- `changed` (boolean): True: the new password works from now on, for the admin pages and the players' site alike.
- `user` (string): The owner's ID (ADMIN_USER), which signs in with it.

#### Stopping

A stop asked for.

- `stopping` (boolean): True: the server stops within a few seconds, these pages and the API with it.

#### ServerState

The server as the Server page shows it.

- `install` (string): How it is installed. One of `windows`, `host`, `docker`, `kubernetes`.
- `address` (string): Its one address: the players' site, with the admin pages under /opendmtq/admin/ and this API under /opendmtq/api/.
- `version` (string, or null): Its version.
- `started` (integer, or null): When the admin service started, with the server (Unix time).
- `runs_itself` (boolean): True where this API can stop, restart and uninstall the server (a host install, the Windows bundle).
- `commands` (object of string): Where it cannot: the command for each action, on the server PC or the cluster. With Docker Compose stop, restart, repair, delete_data, uninstall, port and name; on Kubernetes stop, restart, delete_data, uninstall, port and name; on a host install, which does each through this API, none, or the install's own command for what this API cannot do when its pages were started without the install's run folder or .env.
- `port` (integer): Its one port, its own: the game, the players' site, the admin pages and this API, the port POST /server/port moves.
- `public_port` (integer): The port in its address, the one the phones' app calls: the same as port, or another that is forwarded to port (a router's).
- `name` (string): Its name in the app's title, TECHNIKA Q (name) on phones (SERVER_NAME): "" while it has none, its address naming the app then.
- `app_name` (string): The app's name on phones now: TECHNIKA Q and the name, or the address while there is none.
- `next_name` (string, or null): The name it takes at its next start (POST /server/name), when another than now: "" for none; null otherwise.
- `next_address` (string, or null): The address it moves to at its next start (http://host:port/), when it was moved (POST /server/port); null otherwise.
- `next_port` (integer, or null): Its own port from its next start, when another than now (POST /server/port), also where its address stays (a router's own port in it); null otherwise.
- `moved_from` (integer, or null): The port it left at its first start with this version: 80, for a server set up on it before 0.11.0 without its owner choosing it, which moved to the port its admin pages had; null for one that never moved.
- `move_off_80` ([MoveOff80](#moveoff80), or null): The notice of that move while it is open, as the Server page and the Status page show it: until POST /server/moved-80/close or a month after the move; null otherwise.
- `moved` ([Moved](#moved), or null): Its last move to another address, which the site's download page tells players of for a month: null otherwise.
- `removes` (list of string): What Uninstall removes on this install, as the Server page lists it: of folder, firewall, startup, service, link, containers, images, clone and release.
- `data` (list of [DataPart](#datapart)): The server's data, part by part.

#### MoveOff80

The notice of a move off port 80, open.

- `from` (integer): The port it left: 80.
- `to` (integer): The port it took.
- `address` (string): Its address since (http://host:port/).
- `address_stays` (boolean): True when the address stayed as it was: a router's own port in it, which goes on to the new port.
- `router` ([RouterForward](#routerforward), or null): For an address the internet reaches through a router, the forward to set there; null on a local network address.
- `words` (string): What the Server page says of it.

#### RouterForward

A forward the router makes to the server.

- `public` (integer): The port phones call on the router.
- `to` (integer): The server's own port it goes to.
- `was` (integer): The server's port it went to until then.

#### Closed

A notice closed.

- `closed` (boolean): True: it no longer shows on the Server page and the Status page.

#### Moved

A move of the server to another address.

- `from` (string): The address it served before (host:port).
- `to` (string): The address it serves now (host:port).
- `at` (integer): When its first start there noted it (Unix time).

#### DataPart

One part of the server's data.

- `part` (string): Which part. One of `database`, `recordings`, `songs`, `apps`, `backups`, `logs`, `game`.
- `bytes` (integer): How much it holds.
- `can_delete` (boolean): True when this API can delete it here (with Docker Compose the game files are the command line's).
- `command` (string): Where this API cannot delete it, the command that does on the server PC, with the part's name; "" where it can.

#### DataParts

The server's data.

- `items` (list of [DataPart](#datapart)): Every part, in the Server page's order.

#### Renamed

The server's name in the app's title, from its next start.

- `name` (string): The new name: "" for none, its address naming the app then.
- `app_name` (string): The app's name on phones from the next start, when the app is built again with it.
- `from_next_start` (boolean): True: the server takes it at its next start, and builds the app again with it then. False: the name was the one it runs with, and the change that waited for the next start is taken back.

#### PortMoved

A move to another port, from the server's next start.

- `port` (integer): The new port.
- `address` (string): The server's address from its next start: the players' site, with the admin pages and this API under it.
- `from_next_start` (boolean): True: the server answers there from its next start. False: the port was the one it serves, and the move that waited for the next start is taken back.
- `new_app` (boolean): True when its address moves with the port, and the app is built again for it at the next start (phones install it); false where the address stays (a router's own port in it) and phones keep the app they have.
- `router` ([RouterForward](#routerforward), or null): For an address the internet reaches through a router, the forward to set there from the next start; null on a local network address, and for a move taken back.
- `sign_in_addresses` (list of [SignInAddress](#signinaddress)): The sign-in services that know this server by another address, each with the redirect address to register there; none for a server without them.

#### SignInAddress

What another address of the server asks of a sign-in service.

- `name` (string): The service's name.
- `return_url` (string): The redirect address to register with the client there: people can sign in with it again then.
- `says` (string): Why the service takes no such address (one that is not https, or no name on the internet); empty where it does.

#### ServerRestarting

A restart asked for.

- `restarting` (boolean): True: every part stops and starts again within seconds, this API with it.
- `instance` (string): This run's: GET /status gives another once the new one answers.

#### Uninstalling

An uninstall asked for.

- `uninstalling` (boolean): True: the server stops, then its program removes itself.
- `keep_data` (boolean): True when the data folder and .env stay.

#### SettingList

Every server setting.

- `settings` (list of [Setting](#setting)): In the registry's order (server/schema/settings.json).

#### Setting

A server setting, its value and where it comes from.

- `key` (string): Its name, as .env and the environment write it.
- `kind` (string): connection: read at a part's start; behaviour: read as the server runs. One of `connection`, `behaviour`.
- `value` (string): Its value now; a secret's is "set" or "" (never itself); an address without its password.
- `source` (string): Where the value comes from: the process's environment (env), .env (env_file), the Helm chart's values (helm), these pages (db, behaviour settings only), or nothing (default). One of `env`, `env_file`, `helm`, `db`, `default`.
- `default` (string): Its value when nothing sets it.
- `choices` (list of string, or null): The values it takes, where it is one of a few.
- `change` (string): What a change needs: nothing, a reload of the parts that read it, or a restart. One of `nothing`, `reload`, `restart`.
- `parts` (list of string): The parts that read it.
- `may_change` (boolean): True where this API changes it: a behaviour setting nothing outside these pages sets (PUT /settings/{name}); a connection setting on a host install or the Windows bundle (its own route).

#### SettingChanged

A behaviour setting kept by these pages, or back to its default.

- `key` (string): Its name.
- `value` (string): Its value now.
- `source` (string): db: kept by these pages; default: nothing sets it now. One of `db`, `default`.

#### Database

The server's database, as the Database tile shows it. Never a password or a key's password: only where each comes from.

- `dialect` (string): Which kind. One of `sqlite`, `mysql`, `mariadb`, `pgsql`, ``.
- `shown` (string): Where it is, as the tile shows it: the SQLite file, or the address without its password (postgres://opendmtq@192.168.1.20:5432/opendmtq).
- `path` (string, or null): SQLite: its file; "" otherwise.
- `host` (string, or null): Its server's address.
- `port` (integer, or null): Its server's port.
- `name` (string, or null): The database's name on its server.
- `user` (string, or null): The account the server signs in with.
- `tls` (string, or null): Its encryption: prefer (when the server offers it, its certificate not checked), off, on (its certificate not checked), verify (checked against the authority or the system's, and its name). One of `prefer`, `off`, `on`, `verify`.
- `ca` (string, or null): The authority's certificate its certificate is checked against (a path), "" for the system's.
- `cert` (string, or null): The client certificate the server signs in with (a path), "" for none.
- `key` (string, or null): That certificate's key (a path), "" for none.
- `password_from` (string, or null): Where its password comes from: file (DATABASE_PASSWORD_FILE), env (DATABASE_PASSWORD), url (in the address), "" for none.
- `key_password_from` (string, or null): Where the key's password comes from: file, env, "" for none.
- `persistent` (boolean, or null): True when each of the game server's processes keeps one connection.
- `timeouts` (list of integer, or null): Its time limits in seconds: connecting, waiting for a lock, a query (0: none).
- `state` (string): ok; preparing (behind this release's schema: the migrations prepare it); newer (a newer release prepared it); read_only (it takes no writes: scores are not saved); down (it cannot be reached). One of `ok`, `preparing`, `newer`, `read_only`, `down`.
- `why` (string, or null): Why it cannot be reached (refused, name, timeout, login, login_cert, no_database, no_access, privileges, certificate, tls_needed, no_tls, no_schema, ca, client_cert, client_cert_refused, client_cert_needed, driver, old, other), else null.
- `why_words` (string, or null): The same, as the tile says it.
- `version` (string, or null): Its server's version.
- `schema` (integer, or null): The schema's version it is at.
- `code_schema` (integer, or null): The schema's version this release needs.
- `size` (integer, or null): Its size in bytes.
- `plays` (integer, or null): The plays it holds.
- `players` (integer, or null): The players it holds.
- `source` (string): Where DATABASE_URL comes from (as Setting's source). One of `env`, `env_file`, `helm`, `default`.
- `may_change` (boolean): True where this API changes it (PUT /server/database, POST /server/database/move): a host install and the Windows bundle, unless the environment sets it.

#### DatabaseTest

A database's test.

- `ok` (boolean): True when it answered (and, for another database, could take this server's data).
- `why` (string, or null): Why not (Database's why, and for another database also privileges, public, read_only, other_data, newer, old, in_use: another OpenDMTQ server is running on it), else null.
- `message` (string): What the Database tile says of it.
- `ms` (integer, or null): How long it took to answer.
- `dialect` (string, or null): Which kind it is.
- `version` (string, or null): Its server's version.
- `size` (integer, or null): Its size in bytes.
- `has_data` (boolean, or null): For another database: true when it holds another OpenDMTQ server's data (its players, plays, accounts or webhooks; a move replaces it only with replace, after a backup of it, or a server with nothing of its own uses it with use_data). False for an earlier copy of this server's own data, which a move replaces without asking.

#### SettingApplied

A change applied: the server restarts with it.

- `message` (string): What the Settings card says of it.
- `restarting` (boolean): True: every part stops and starts again within seconds, this API with it.

#### Cache

The server's cache, as the Cache tile shows it. Never a password.

- `kind` (string, or null): none, or redis (a Redis-protocol store: Valkey, Redis). One of `none`, `redis`.
- `shown` (string, or null): Where it is, without its password (rediss://opendmtq@192.168.1.30:6379/0).
- `host` (string, or null): Its address.
- `port` (integer, or null): Its port.
- `db` (integer, or null): Its database number.
- `user` (string, or null): Its ACL user, "" for none.
- `prefix` (string, or null): This server's key prefix.
- `tls` (string, or null): Its encryption: off, on (its certificate not checked), verify. One of `off`, `on`, `verify`.
- `ca` (string, or null): The authority's certificate (a path), "" for the system's.
- `cert` (string, or null): The client certificate (a path), "" for none.
- `key` (string, or null): Its key (a path), "" for none.
- `password_from` (string, or null): Where its password comes from: file, env, url, "" for none.
- `state` (string): none (no cache: every replica works out its own), ok, or down (the server works without it). One of `none`, `ok`, `down`.
- `why` (string, or null): Why it cannot be reached (refused, name, timeout, certificate, client_cert, client_cert_refused, tls, login, permission, busy, full, read_only, redis, other), else null.
- `why_words` (string, or null): The same, as the tile says it.
- `server` (string, or null): valkey or redis.
- `version` (string, or null): Its version.
- `memory` (integer, or null): The memory it uses (bytes).
- `max_memory` (integer, or null): The most it may use (bytes), 0 for no limit.
- `keys` (integer, or null): Its keys under this server's prefix.
- `hits_last_hour` ([CacheLooks](#cachelooks), or null): Its looks over the last hour, where the worker counts them in this service.
- `source` (string): Where CACHE_URL comes from (as Setting's source). One of `env`, `env_file`, `helm`, `default`.
- `may_change` (boolean): True where this API changes it (PUT and DELETE /server/cache).

#### CacheLooks

The cache's looks over the last hour.

- `rate` (number, or null): The share found in it, in percent.
- `looks` (integer): How many looks.

#### CacheTest

A cache's test.

- `ok` (boolean): True when it answered and took a key of this server's.
- `why` (string, or null): Why not (Cache's why), else null.
- `message` (string): What the Cache tile says of it.
- `ms` (number, or null): How long it took.
- `server` (string, or null): valkey or redis.
- `version` (string, or null): Its version.

#### CacheEmptied

The cache emptied.

- `message` (string): What the Cache tile says of it: the keys that went.

#### Https

The certificate the server answers HTTPS with, as the edge says it uses it.

- `state` (string): own (the server's own authority), owner (a certificate of the owner's, checked before use), plain (no certificate the edge can use: plain HTTP), none (before the first ./opendmtq up: no certificate yet), host (a host install or the Windows bundle: plain HTTP), helm (the chart's router.tls). One of `own`, `owner`, `plain`, `none`, `host`, `helm`.
- `certificate` ([Certificate](#certificate), or null): The certificate (the owner's) or the authority (the server's own) in use.
- `authority` (string, or null): What /ca.crt hands out: own, owner (the owner's authority), public (nothing: a public authority signed it). One of `own`, `owner`, `public`.
- `commands` (list of string): The commands that change it, on the server PC or the cluster.

#### Certificate

A certificate.

- `subject` (string): Its subject (CN=..., O=...).
- `issuer` (string, or null): Who signed it.
- `names` (list of string, or null): The names and addresses it covers, as a person reads them (play.example.org, 192.168.1.10; no DNS: or IP Address: before them).
- `fingerprint` (string): Its SHA-256 fingerprint (AB:CD:...).
- `begins` (integer, or null): When it begins (Unix time).
- `ends` (integer, or null): When it ends (Unix time).
- `authority` (string, optional): A checked certificate's: owner (it ends at the owner's authority) or public. One of `owner`, `public`.

#### HttpsCheck

A certificate of the owner's, checked as the server's HTTPS takes one.

- `ok` (boolean): True when the server's HTTPS can use it.
- `why` (string, or null): Why not: not_certificate, no_key, key_encrypted, key_mismatch, not_yet, expired, names, chain, no_openssl, no_php (this PC has no PHP command line or no server/edge/check.php), other; else null.
- `message` (string): What the HTTPS tile says of it.
- `certificate` ([Certificate](#certificate), or null): What it is, when it can be used.

#### Player

A player on the Players page.

- `id` (integer): Their number.
- `name` (string): Their name as the pages show it (Player &lt;n&gt; until one is set).
- `nickname` (string): Their name as they set it (empty until then).
- `charts` (integer): Charts they hold a record on.
- `total` (integer): Their best scores summed.
- `last_played` (integer, or null): When they last played (Unix time).
- `plays_30_days` (integer): Plays over the last 30 days.
- `days` (list of integer): Plays on each of the last 14 days, oldest first.
- `phones` (integer): Phones they have played on.
- `broadcast` (string): Their broadcast: off, switched on and waiting for video, on air, or switched on and held while broadcasts are off for the server. One of `off`, `waiting`, `on_air`, `held`.
- `switch` (boolean): Their own switch (POST or DELETE /players/{player}/live). A player is on air only while it and the server's (GET /broadcasts, on) are both on; while the server's is off, theirs is kept for then.
- `seen` (string): Who the number belongs to now: send it as ?seen= with a change.

#### PlayerList

The players.

- `items` (list of [Player](#player)): Every player, by number.

#### PlayerAnswer

A player.

- `player` ([Player](#player)): The player.

#### PlayerReset

A player's records reset.

- `player` ([Player](#player)): The player now.
- `backup` (string): The backup made first.

#### PlayerDeleted

A player deleted.

- `deleted` (integer): Their number.
- `backup` (string): The backup made first.

#### PlayerGame

A player's game state: the currencies and the level the game's top bar shows, their items, a ban.

- `player` (integer): Their number.
- `name` (string): Their name as the pages show it.
- `mpoint` (integer): Their MAX POINT, 0 to 99,999,999.
- `qpoint` (integer): Their Q POINT, 0 to 99,999,999.
- `shown_mpoint` (integer): The MAX POINT the game is told: 99,999,999 while their currency is unlimited, else mpoint.
- `shown_qpoint` (integer): The Q POINT the game is told, likewise.
- `unlimited` (boolean): True while their currency is unlimited: their own switch or the server's (GET /game).
- `own_unlimited` (boolean): Their own switch (POST or DELETE /players/{player}/game/unlimited).
- `level` (integer): Their level, 1 to 99, worked out of their experience by the game's own table.
- `exp` (integer): Their experience, 0 to 130,408 (level 99's start).
- `level_start` (integer): The experience their level starts at.
- `level_next` (integer, or null): The experience the next level starts at; null at the top.
- `kept` (boolean): False while the server keeps nothing of theirs yet: they have what a new player starts with.
- `items` (list of [GameItem](#gameitem)): The items a player equips, kind by kind, each with whether they have it.
- `ban` ([Ban](#ban), or null): Their ban while it lasts.
- `purchases` (list of [Purchase](#purchase)): What they bought in the game, newest first (20 at most).
- `seen` (string): Who the number belongs to now: send it as ?seen= with a change.

#### GameItem

An item a player equips.

- `id` (integer): Its id.
- `kind` (string): C a character, F an add-on, N a note, K a skin: the four places on the game's top bar. One of `C`, `F`, `N`, `K`.
- `name` (string): Its name, as the client's tables give it.
- `owned` (boolean): True when the player has it.
- `how` (string): How they have it: everyone (every player has it), bought, given; empty when they have not. One of `everyone`, `bought`, `given`, ``.

#### Ban

A ban.

- `reason` (string): The owner's reason, which the game shows the player.
- `since` (integer): When it began (Unix time).
- `until` (integer, or null): When it ends (Unix time); null until it is lifted.
- `by` (string): Who made it: the admin, or the admin and their token's name.

#### Purchase

A purchase in the game.

- `at` (integer): When (Unix time).
- `product` (integer): The shop's product.
- `item` (integer): The item it gave (a pack of MAX POINT its own id).
- `name` (string): The item's name.
- `currency` (string): What its price is in. One of `max`, `q`, `free`.
- `price` (integer): Its price.
- `paid` (integer): What was taken: 0 while the player's currency was unlimited.

#### PlayerGameAnswer

A player's game state.

- `game` ([PlayerGame](#playergame)): The player's game state now.

#### PlayerGameReset

A player's game state reset.

- `game` ([PlayerGame](#playergame)): The player's game state now.
- `backup` (string): The backup made first.

#### BannedPlayer

A banned player.

- `id` (integer): Their number.
- `name` (string): Their name.
- `reason` (string): The owner's reason.
- `since` (integer): When the ban began (Unix time).
- `until` (integer, or null): When it ends (Unix time); null until it is lifted.
- `by` (string): Who made it.
- `seen` (string): Who the number belongs to now: send it as ?seen= with a change.

#### BanList

The bans that last.

- `items` (list of [BannedPlayer](#bannedplayer)): Every banned player, the newest ban first.

#### GameSettings

The server's game settings.

- `unlimited` (boolean): True while every player's currency is unlimited, whatever their own switch says.
- `start_mpoint` (integer): The MAX POINT a new player starts with.
- `start_qpoint` (integer): The Q POINT a new player starts with.
- `start_level` (integer): The level a new player starts at.

#### Words

A text in both languages. In a body one of the two may be left out: the other is then shown in both.

- `ko` (string, optional): In Korean.
- `en` (string, optional): In English.

#### Target

Something that can be locked.

- `kind` (string): What it is. One of `song`, `chart`, `item`.
- `id` (integer): Its id: a song's, a chart's (the song list's pattern id), an item's.

#### LockTarget

Something to lock or to unlock.

- `kind` (string): What it is. One of `song`, `chart`, `item`.
- `id` (integer): Its id, as a Target has it.
- `if_version` (string, optional): The version of the lock it had in the list, "" for none. When given, nothing is changed if it is another one by now (409 changed_meanwhile).

#### Opened

Something a quest opens, by a lock that asks for it or as its gift.

- `kind` (string): What it is. One of `song`, `chart`, `item`.
- `id` (integer): Its id.
- `name` ([Words](#words)): Its name.
- `only` (boolean): True when nothing else opens it: without the quest nobody could.

#### LockRule

One thing that opens a lock.

- `type` (string): level: the player's level is value; max, q: value is paid, once, in MAX POINT or Q POINT (a song alone); quest: the quest value is done; record: a best play is what the fields below ask; achievement: the achievement value is held; plays: value plays (of song, when given); date: the time is value; given: the player has it given, by a quest, a mail or by hand; nobody: it stays locked. One of `level`, `max`, `q`, `quest`, `record`, `achievement`, `plays`, `date`, `given`, `nobody`.
- `value` (integer or string, optional): The number the type asks for; of a record the grade (E to S), the score or the accuracy in percent.
- `what` (string, optional): record: what the best play is. clear when left out. One of `clear`, `grade`, `all_combo`, `perfect`, `score`, `accuracy`.
- `song` (integer, optional): record, plays: on this song alone.
- `line` (integer, optional): record: on charts of this LINE: 3 (2 LINE), 4 (3 LINE), 5 (4 LINE).
- `signature` (integer, optional): record: on charts of this difficulty: 0 (EASY), 1 (NORMAL), 2 (HARD), 3 (EXPERT).
- `stars` (integer, optional): record: on charts of at least so many stars, 1 to 10.
- `count` (integer, optional): record: on so many different songs, 1 to 500 (1 when left out).

#### LockRules

What opens a lock, and when it holds.

- `mode` (string): Whether any one of the rules opens it or all of them together. One of `any`, `all`.
- `rules` (list of [LockRule](#lockrule)): The rules.
- `keep_played` (boolean): True when it stays open for those who have a record on it.
- `from` (integer, or null): When the lock begins (Unix time); null: it has.
- `until` (integer, or null): When it ends (Unix time); null: it stays.

#### Lock

A lock on a song, a chart or an item.

- `kind` (string): What is locked. One of `song`, `chart`, `item`.
- `id` (integer): Its id.
- `name` ([Words](#words), or null): Its name; null for one the server no longer has.
- `gone` (boolean): True for one the server no longer has.
- `quest_gone` (boolean): True when a quest its rules ask for was deleted: it stays open for those who had done it, and opens for nobody else by that rule.
- `song` (integer, or null): The song it is of; null for an item, and for a chart that is gone.
- `mode` (string): Whether any one of the rules opens it or all of them together. One of `any`, `all`.
- `rules` (list of [LockRule](#lockrule)): The rules.
- `keep_played` (boolean): True when it stays open for those who have a record on it.
- `from` (integer, or null): When the lock begins (Unix time); null: it has.
- `until` (integer, or null): When it ends (Unix time); null: it stays.
- `on` (boolean): True while it holds, by from and until.
- `short` ([Words](#words)): The word or two the game shows on a locked jacket.
- `line` ([Words](#words)): What opens it, in a few words for a list.
- `says` ([Words](#words)): What the game says of it as a player taps it.
- `open` (integer): For how many players it is open now.
- `closed_for_good` (boolean): True when nobody can open it any more: its rules ask for a quest that is off, over or deleted, or for a gift that no quest and no mail gives. False for one that is there to open for nobody.
- `version` (string): What tells it from what it was before a change, for if_version. Things locked together have the same.
- `changed` (integer): When it was last changed (Unix time).
- `by` (string): Who changed it: the admin, or the admin and their token's name.

#### LockList

What is locked.

- `items` (list of [Lock](#lock)): Every lock.
- `players` (integer): How many players the server has.
- `counts` (object of integer): How many songs, charts and items are locked (song, chart, item).
- `version` (string): The version of them all, for if_version where all of them are unlocked.

#### LockPreview

A lock as it would be, with nothing kept.

- `line` ([Words](#words)): What opens it, in a few words for a list.
- `says` ([Words](#words)): What the game would say of it.
- `short` ([Words](#words)): What a locked jacket would show.
- `open` (integer): For how many players all of the targets would be open now.
- `players` (integer): How many players the server has.
- `closed_for_good` (boolean): True when nobody could open it as it stands: it waits for a gift that no quest and no mail gives, or for a quest that is off or over.
- `lock` ([LockRules](#lockrules)): The lock as it would be kept.

#### Changed

How many things were changed.

- `changed` (integer): How many.

#### ChartPrice

What a play of a chart costs.

- `chart` (integer): The chart's id.
- `song` (integer): The song's id.
- `name` ([Words](#words)): The song's title, the LINE and the difficulty.
- `price` (integer): What a play costs; 0: nothing.
- `currency` (string): In what. One of `max`, `q`.
- `own` (boolean): True when it was set here; false for the price the client's own table has.

#### ChartPriceList

What plays cost.

- `items` (list of [ChartPrice](#chartprice)): Every chart with a price, or with one set to nothing here.

#### Choice

Something that can be picked.

- `id` (integer): Its id.
- `name` ([Words](#words)): Its name in the game.

#### ChoiceItem

An item that can be picked.

- `id` (integer): Its id.
- `name` ([Words](#words)): Its name in the game.
- `open` (boolean): True when it is open to everybody: without a lock, now and later.

#### ChoiceChart

A chart that can be picked.

- `id` (integer): Its id.
- `line` (integer): Its LINE as a rule has it: 3 (2 LINE), 4 (3 LINE), 5 (4 LINE).
- `signature` (integer): Its difficulty as a rule has it: 0 (EASY), 1 (NORMAL), 2 (HARD), 3 (EXPERT).
- `stars` (integer): Its stars.
- `open` (boolean): True when it is open to everybody: without a lock on it and on its song, now and later.

#### ChoiceSong

A song that can be picked.

- `id` (integer): Its id.
- `title` (string): Its title.
- `hidden` (boolean): True when it is hidden from the game's song list: it can be locked, not asked for or given.
- `open` (boolean): True when it is open to everybody: without a lock, now and later. A gift of it gives nothing then.
- `charts` (list of [ChoiceChart](#choicechart)): Its charts.

#### GameChoices

What can be locked, asked for and given.

- `songs` (list of [ChoiceSong](#choicesong)): The songs, by title.
- `items` (list of [ChoiceItem](#choiceitem)): The items a player equips.
- `achievements` (list of [Choice](#choice)): The achievements this server gives.
- `seen_players` (integer): How many players were in the game in the last 30 days.
- `new_app_players` (integer): How many of them with an app that shows locks' words, quests and mails.

#### RuleLeft

A rule that does not hold for a player yet.

- `says` ([Words](#words)): The rule, and how far they are.
- `have` (integer): How far they are.
- `need` (integer): What it asks for.

#### PlayerLock

A lock as it stands for one player.

- `kind` (string): What is locked. One of `song`, `chart`, `item`.
- `id` (integer): Its id.
- `name` ([Words](#words), or null): Its name; null for one the server no longer has.
- `state` (string): Whether it is open for them, or closed: locked. One of `open`, `closed`.
- `how` (string, or null): How it was settled: rule (its own rules hold), paid, quest, mail, hand (an admin), bought, given; null while its rules leave it locked.
- `hand` (boolean): True when an admin settled it for them.
- `locked` (boolean): True while there is a lock on it; false for something locked for them alone.
- `says` ([Words](#words), or null): What the game says to them; null when it is open.
- `left` (list of [RuleLeft](#ruleleft)): The rules that do not hold yet.

#### PlayerLockList

The locks as they stand for one player.

- `player` (integer): Their number.
- `name` (string): Their name as the pages show it.
- `items` (list of [PlayerLock](#playerlock)): Every lock, and what is locked for them alone.

#### QuestGoal

One goal of a quest.

- `what` (string, optional): What each play must be: play (to its end or not), clear, grade (value: E to S), all_combo, perfect, score, accuracy (percent), combo. clear when left out. One of `play`, `clear`, `grade`, `all_combo`, `perfect`, `score`, `accuracy`, `combo`.
- `value` (integer or string, optional): The grade, the score, the accuracy or the combo.
- `count` (integer, optional): How many plays, 1 to 1,000 (1 when left out).
- `different` (boolean, optional): True: each song counts once.
- `song` (integer, optional): On this song alone.
- `line` (integer, optional): On charts of this LINE: 3 (2 LINE), 4 (3 LINE), 5 (4 LINE).
- `signature` (integer, optional): On charts of this difficulty: 0 (EASY), 1 (NORMAL), 2 (HARD), 3 (EXPERT).
- `stars` (integer, optional): On charts of at least so many stars, 1 to 10.
- `says` ([Words](#words), optional): The goal as the game words it (an answer's; taken in a body and left aside).

#### Gift

What a quest or a mail gives.

- `type` (string): MAX POINT, Q POINT, EXP, a song, a chart or an item. One of `max`, `q`, `exp`, `song`, `chart`, `item`.
- `value` (integer): The amount, or the song's, chart's or item's id.
- `name` ([Words](#words), optional): The gift in words (an answer's; taken in a body and left aside).

#### QuestWords

A quest's own words, where its owner wrote any.

- `name` ([Words](#words), optional): Its name, 40 letters at most.
- `text` ([Words](#words), optional): Its text, 300 letters at most.

#### PlayerName

A player a quest or a mail names.

- `id` (integer): Their number.
- `name` (string): Their name as the pages show it.
- `gone` (boolean): True once the player was deleted.

#### Quest

A quest.

- `id` (integer): Its id.
- `place` (string): Where the QUEST screen has it. One of `weekly`, `game`, `level`.
- `pos` (integer): Where it stands in its place's line.
- `set` (string, or null): The ready-made line it is of; null for one's own.
- `on` (boolean): Whether it is on.
- `name` ([Words](#words)): Its name as the game shows it.
- `text` ([Words](#words)): Its text; empty for the goals alone.
- `words` ([QuestWords](#questwords)): What of these was written; the rest is made of its goals.
- `goals` (list of [QuestGoal](#questgoal)): Its goals: all of them are to be reached.
- `gifts` (list of [Gift](#gift)): What it gives.
- `who` (string): Whose it is: everybody's, of players who came after it was made, or of some by name. One of `all`, `new`, `some`.
- `players` (list of [PlayerName](#playername)): The players of some.
- `level` (integer, or null): level: the level it is the licence of.
- `from` (integer, or null): It is there from then (Unix time).
- `until` (integer, or null): It is there until then (Unix time).
- `shown` ([QuestShown](#questshown)): What fits the game's own detail of it, over its goals.
- `can` (boolean): False while this server's songs cannot finish it: it stands aside and the next one is shown.
- `done` (integer, or null): How many players have done it: in the round that is on, or once, where it is for good.
- `opens` (list of [Opened](#opened)): What it opens by the locks there are.
- `version` (string): What tells it from what it was before a change, for if_version.

#### QuestShown

What the game's detail of a quest shows over its goals; the rest is on the site.

- `dates` (boolean): The days of its round.
- `text` (boolean): Its text.

#### QuestRound

A round: the time one quest stays.

- `from` (integer): Its beginning (Unix time).
- `until` (integer): Its end (Unix time).

#### QuestPlace

A place of the QUEST screen and its line.

- `place` (string): Which. One of `weekly`, `game`, `level`.
- `name` ([Words](#words)): Its name.
- `each` (string): When the next quest comes: each day, each week, or as the one before is done. One of `day`, `week`, `done`.
- `day` (integer): week: from this day, 1 (Monday) to 7 (Sunday).
- `hour` (integer): day, week: from this hour.
- `round` ([QuestRound](#questround), or null): The round that is on; null with done.
- `now` (integer, or null): The id of the quest everybody has in it; null with none, and with done, where each player has their own.
- `quests` (list of [Quest](#quest)): Its quests, in their order.
- `opens` (list of [Opened](#opened)): What its quests open by the locks there are; only: nothing but quests of this place does.
- `version` (string): What tells its rule, and whether it is on, from what they were before a change, for if_version.

#### QuestSet

A ready-made line of quests.

- `key` (string): Its key.
- `place` (string): Where it goes. One of `weekly`, `game`, `level`.
- `name` ([Words](#words)): Its name.
- `each` (string): When its next quest comes. One of `day`, `week`, `done`.
- `n` (integer): How many quests it has here.
- `on` (boolean): Whether it is on.
- `first` ([Words](#words), or null): Its first quest's name; null with none.
- `why` (string, or null): Why it cannot be on: level (no licence is above the level new players start at); null when it can.
- `start_level` (integer): The level new players start at.

#### QuestList

The quests.

- `places` (list of [QuestPlace](#questplace)): The three places of the QUEST screen.
- `sets` (list of [QuestSet](#questset)): The ready-made lines.
- `players` (integer): How many players the server has.

#### QuestAnswer

A quest.

- `quest` ([Quest](#quest)): The quest.

#### QuestRule

When a place's next quest comes.

- `each` (string): Each day, each week, or as the one before is done. One of `day`, `week`, `done`.
- `day` (integer): week: from this day, 1 (Monday) to 7 (Sunday).
- `hour` (integer): day, week: from this hour.

#### QuestDone

A player who did a quest.

- `id` (integer): Their number.
- `name` (string): Their name.
- `round` (integer, or null): The round, as the day it began (20261201); null where it is for good.
- `at` (integer): When (Unix time).

#### QuestDoneList

Who did a quest.

- `items` (list of [QuestDone](#questdone)): The newest first, 500 at most.

#### PlayerQuestNow

A quest a player has now.

- `place` (string): Where. One of `weekly`, `game`, `level`.
- `quest` (integer): Its id.
- `name` ([Words](#words)): Its name.
- `round` (integer, or null): The round; null where it is for good.
- `counts` (list of [RuleLeft](#ruleleft)): Each goal, and how far they are.
- `done` (integer, or null): When they did it (Unix time).

#### PlayerQuestDone

A quest a player did.

- `quest` (integer): Its id.
- `name` ([Words](#words), or null): Its name; null for a deleted one.
- `round` (integer, or null): The round; null where it is for good.
- `at` (integer): When (Unix time).

#### PlayerQuests

A player's quests.

- `player` (integer): Their number.
- `name` (string): Their name as the pages show it.
- `now` (list of [PlayerQuestNow](#playerquestnow)): What each place has for them.
- `finished` (list of [PlayerQuestDone](#playerquestdone)): What they did, the newest first, 200 at most.

#### MailPicture

A mail's picture: its size and what tells it from another. GET /game/mails/{mail}/picture gives the picture.

- `width` (integer): In pixels.
- `height` (integer): In pixels.
- `digest` (string): The first 16 hex digits of the SHA-256 of its contents.

#### MailWords

A mail's own words, as they were written.

- `line` ([Words](#words), optional): Its line in the game's list.
- `text` ([Words](#words), optional): What is in it.

#### Mail

A mail of the game's MESSAGE.

- `id` (integer): Its id.
- `set` (string, or null): The ready-made mail it is; null for one's own.
- `state` (string): on: it can be opened; later: its time is still to come; over: its time has passed; taken_back: taken back from those who had not opened it; not_sent: taken back before its time came. One of `on`, `later`, `over`, `taken_back`, `not_sent`.
- `line` ([Words](#words)): Its line in the game's list.
- `text` ([Words](#words)): What is in it.
- `words` ([MailWords](#mailwords)): What of these was written: a text in one language alone is shown in both.
- `gift` ([Gift](#gift), or null): What it gives; null for none.
- `picture` ([MailPicture](#mailpicture), or null): The picture in it, which the players' site shows; null for none.
- `who` (string): Whose it is: everybody's, of players who came after it was written, or of some by name. One of `all`, `new`, `some`.
- `players` (list of [PlayerName](#playername)): The players of some.
- `to` (integer): To how many players it is now.
- `opened` (integer): How many opened it.
- `notice` (boolean): Whether a line over the game tells of it.
- `from` (integer): It is there from then (Unix time).
- `until` (integer, or null): It is there until then (Unix time); null: it stays.
- `made` (integer): When it was written (Unix time).
- `by` (string): Who wrote it.
- `taken_back` (integer, or null): When it was taken back (Unix time).
- `version` (string): What tells it from what it was before a change, for if_version.

#### MailSet

A ready-made mail.

- `key` (string): Its key.
- `line` ([Words](#words)): Its line in the game's list.
- `text` ([Words](#words)): What is in it ({server}: the server's name).
- `gift` ([Gift](#gift)): What it gives.
- `who` (string): Whose it is. One of `all`, `new`, `some`.
- `on` (boolean): Whether it is on.

#### MailList

The mails.

- `items` (list of [Mail](#mail)): The newest first.
- `sets` (list of [MailSet](#mailset)): The ready-made ones.

#### MailAnswer

A mail.

- `mail` ([Mail](#mail)): The mail.

#### MailTaken

A mail taken back, or gone from the list.

- `mail` ([Mail](#mail), or null): The mail as it is in the list now; null when it is gone from it.

#### MailOpened

A player who opened a mail.

- `id` (integer): Their number.
- `name` (string): Their name.
- `at` (integer): When (Unix time).
- `how` (string): In the game or on the players' site. One of `game`, `site`.

#### MailOpenedList

Who opened a mail.

- `items` (list of [MailOpened](#mailopened)): The newest first, 500 at most.

#### PlayerMail

A player's mail.

- `id` (integer): Its id.
- `line` ([Words](#words)): Its line in the game's list.
- `text` ([Words](#words)): What is in it.
- `gift` ([Gift](#gift), or null): What it gives; null for none.
- `picture` ([MailPicture](#mailpicture), or null): The picture in it, which the players' site shows; null for none.
- `from` (integer): It is there from then (Unix time).
- `until` (integer, or null): It is there until then (Unix time); null: it stays.
- `opened` (integer, or null): When they opened it (Unix time); null while it waits.
- `how` (string, or null): In the game or on the players' site.

#### PlayerMailList

A player's mails.

- `player` (integer): Their number.
- `name` (string): Their name as the pages show it.
- `items` (list of [PlayerMail](#playermail)): Those waiting and those opened, the newest first.

#### Account

An account of the site.

- `name` (string): Its ID.
- `note` (string): Whom it is for (admins only see this).
- `admin` (boolean): True when it also opens the admin pages.
- `admin_until` (integer, or null): When the admin rights that a sign-in service gave end, or ended, unless the person signs in through it again (Unix time). Null for rights given here, which have no end, and for an account without any.
- `admin_service` (string, or null): The name of that service.
- `enabled` (boolean): True when it can sign in.
- `created_at` (integer): When it was made (Unix time).
- `signed_in_at` (integer, or null): When it last signed in (Unix time).
- `player` (integer, or null): The game player it is linked to.
- `player_name` (string, or null): That player's name.
- `password` (boolean): True when it has a password of its own; false for one made at a first sign-in through a sign-in service.
- `sign_in` (list of [AccountSignIn](#accountsignin)): The sign-in services it signs in with.

#### AccountSignIn

A sign-in service an account signs in with.

- `provider` (string): The service's id.
- `name` (string): Its name.
- `as` (string): Who the account is there.

#### SignInLinked

An account linked to a sign-in service, or on its way.

- `account` ([Account](#account)): The account.
- `person` (string, or null): A directory: the person it is linked to.
- `url` (string, or null): A service with its own page: the address its person opens once and signs in at, which links the account.
- `expires` (integer, or null): Until when that address works (Unix time).

#### SignInPreset

A service to choose from.

- `preset` (string): Its name for the routes. One of `keycloak`, `entra`, `google`, `authentik`, `adfs`, `okta`, `oidc`, `ad`, `openldap`, `freeipa`, `389ds`, `ldap`.
- `name` (string): What it is called.
- `kind` (string): oidc: people sign in on its own page (OpenID Connect). ldap: a directory, whose ID and password work in the sign-in forms. One of `oidc`, `ldap`.
- `asks` (list of string): The settings that say where it is.
- `return_url` (string, or null): The address to register there before it is added here; null for a directory.
- `key` (string, or null): The end of that address, for the same one when it is added.
- `register` (string, or null): Where in its own screens that address goes.
- `fits` (boolean): False when it does not take that address as it is.
- `fit_says` (string, or null): What it takes, then.

#### SignInPresetList

The services to choose from.

- `items` (list of [SignInPreset](#signinpreset)): In the page's order.

#### SignInProvider

A sign-in service. Never one of its secrets.

- `id` (string): Its id.
- `name` (string): Its name on the sign-in pages.
- `preset` (string): Which service it is. One of `keycloak`, `entra`, `google`, `authentik`, `adfs`, `okta`, `oidc`, `ad`, `openldap`, `freeipa`, `389ds`, `ldap`.
- `kind` (string): How it signs people in. One of `oidc`, `ldap`.
- `state` (string): unfinished (added, never turned on), off, secret (the key that opens its secret is not on this server, or it was saved for another address: the secret is entered again), cannot (a part of this server it needs is not installed), address (the server's address is another than the one registered there), down (its last sign-in or test could not be done), on. One of `unfinished`, `off`, `secret`, `cannot`, `address`, `down`, `on`.
- `says` (string): The same in words.
- `on` (boolean): True while it signs people in.
- `doors` (list of string): Where it signs people in: admin, site, launcher.
- `settings` (object): What it is set to, by the names POST /sign-in/providers takes.
- `secrets` (object of string): Each of its secrets: set, none, or unreadable (the key that opens it is not on this server, or it was saved for another address).
- `return_url` (string, or null): Its return address at this server's address now; null for a directory.
- `registered_url` (string, or null): The one registered there, as far as this server knows: its own when the service was turned on, the one a test found there, or the one someone last came back to; null before that.
- `linked` (integer): How many accounts sign in with it.
- `ok_at` (integer, or null): When someone last signed in with it (Unix time).
- `fail_at` (integer, or null): Since when it cannot be asked (Unix time); null once it answers again.
- `fail_why` (string, or null): Why, as a short word.
- `fail_says` (string, or null): Why, in words.
- `signins` (list of [SignInEvent](#signinevent)): Its last five sign-ins, newest first.

#### SignInEvent

A sign-in through a service.

- `at` (integer): When (Unix time).
- `door` (string): Where: admin, site, launcher; link (an account being linked) or test (a trial).
- `who` (string): Who, as the service calls them; empty where it did not get that far.
- `account` (string): Their account here; empty for none.
- `outcome` (string): What came of it. One of `ok`, `wrong`, `off`, `not_allowed`, `down`, `refused`.
- `why` (string, or null): Why it did not go through, as a short word.
- `says` (string, or null): The same in words.

#### SignInProviderList

The sign-in services.

- `items` (list of [SignInProvider](#signinprovider)): In the order people see them and directories are asked.

#### SignInProviderAnswer

A sign-in service.

- `provider` ([SignInProvider](#signinprovider)): The service.

#### SignInChanged

A sign-in service changed.

- `provider` ([SignInProvider](#signinprovider)): The service.
- `unlinked` (integer): How many accounts are linked to it no more: all of them with links drop; with keep and another attr_id, the ones whose person the directory does not find by it. They stay.

#### SignInRemoved

A sign-in service removed.

- `deleted` (string): Its name.
- `unlinked` (integer): How many accounts were linked to it. They stay.

#### SignInTest

A test of a sign-in service.

- `ok` (boolean): True when every step passed.
- `steps` (list of [SignInStep](#signinstep)): Each step in its order.
- `person` ([SignInPerson](#signinperson), or null): The person looked up (login).
- `linked` (integer): For a change that may make it another service: how many accounts it would have to say links for, else 0.

#### SignInStep

A step of a test.

- `step` (string): Which.
- `label` (string): The same in words.
- `state` (string): ok, bad (it stopped there), ask (only a sign-in tells), skip (not asked for, or not reached). One of `ok`, `bad`, `ask`, `skip`.
- `why` (string, or null): Why it stopped, as a short word.
- `says` (string): What was found, or why it stopped.
- `fix` (string): What makes it pass; empty where its words say so already.

#### SignInPerson

A person of a directory.

- `login` (string): Their ID there.
- `name` (string): Their name.
- `email` (string): Their e-mail address.
- `groups` (list of string): Their groups.

#### SignInTrial

A trial sign-in to make.

- `url` (string): The address to open in a browser, once: it goes on to the service.
- `expires` (integer): Until when it works (Unix time).
- `trial` (string): Its id, for GET /sign-in/trials/{trial}.

#### SignInTrialResult

What came of a trial sign-in.

- `done` (boolean): False until the browser is back.
- `result` ([SignInTried](#signintried), or null): What came of it, this once.

#### SignInTried

Who signed in on trial, and what they are here. Nobody is signed in, and no account is made.

- `ok` (boolean): True when the service and this server understood each other.
- `why` (string, or null): Why not, as a short word.
- `says` (string, or null): Why not, in words.
- `who` (string): Who it is there.
- `email` (string): Their e-mail address there.
- `groups` (list of string): Their groups there.
- `account` (string): The account they have here, or would get.
- `new` (boolean): True when it would be made at their first sign-in.
- `rights` (string, or null): What the settings make of them: admin, player, or refuse.

#### AccountList

The accounts.

- `items` (list of [Account](#account)): Every account, by ID.
- `owner` (string): The owner's ID (ADMIN_USER in .env), which is no account of the list.
- `players` (list of [AccountPlayer](#accountplayer)): The game's players an account can be linked to.

#### AccountPlayer

A game player to link an account to, as the Accounts page's lists show them.

- `id` (integer): Their number.
- `name` (string): Their name, with the number when two share it.
- `device` (string, or null): The kind of device they last signed in from: pc (the PC client) or android.
- `last_play` (integer, or null): When they last played (Unix time).

#### PlayerChoice

A game player to link to.

- `id` (integer): Their number.
- `name` (string): Their name, with the number when two share it.

#### AccountAnswer

An account.

- `account` ([Account](#account)): The account.

#### AccountPassword

An account with its password, shown this once.

- `account` ([Account](#account)): The account.
- `password` (string): Its password: made by the server, or the one sent.
- `message` (string): The message to send its player: where to sign in and get the app, the ID and the password.

#### Token

An API token. Never the token itself.

- `id` (string): Its id (the 12 hex digits after odq_ in the token).
- `name` (string): What it is for.
- `scope` (string): What it may do: read, write, or metrics (the figures alone, as an outside monitor reads them at /opendmtq/metrics). One of `read`, `write`, `metrics`.
- `admin` (string): The admin it belongs to.
- `owner` (boolean): True for a token of the owner's account (.env).
- `created_at` (integer): When it was made (Unix time).
- `used_at` (integer, or null): When it was last used (Unix time, to the minute).
- `works` (boolean): True while its admin can use the admin pages.

#### TokenList

The tokens.

- `items` (list of [Token](#token)): Every token, newest first.

#### TokenMade

A new token.

- `token` ([Token](#token)): The token.
- `secret` (string): The token to send (odq_...): shown this once, never kept.

#### Recording

A recording of a broadcast.

- `key` (string): &lt;player&gt;/&lt;id&gt;, as POST /recordings/delete takes it.
- `player` (integer): The player's number.
- `id` (integer): Its id: the moment it began (Unix time).
- `name` (string): The player's name.
- `started` (integer): When it began (Unix time).
- `ended` (integer, or null): When its last segment came (Unix time); null while it is being made.
- `duration_ms` (integer): How long it is (milliseconds).
- `size` (integer): Its size (bytes).
- `songs` (list of [RecordedSong](#recordedsong)): The songs played in it, in order.
- `open` (boolean): True while it is being made: it cannot be watched, downloaded or deleted yet.
- `hidden` (boolean): True when players do not see it.

#### RecordedSong

A song in a recording.

- `title` (string): The song's title.
- `chart` (string): The chart, as the game names it.
- `at` (integer, or null): When it began (Unix time).

#### RecordingList

The recordings.

- `items` (list of [Recording](#recording)): Every recording, newest first.

#### RecordingFiles

A recording and its files.

- `recording` ([Recording](#recording)): The recording.
- `files` (list of [RecordingFile](#recordingfile)): Its playlist and segments, in the playlist's order (none while it is being made).

#### RecordingFile

A file of a recording.

- `name` (string): Its name (GET .../files/{part}).
- `size` (integer): Its size (bytes).

#### RecordingsDone

What an action on recordings did.

- `done` (integer): Recordings it was done to.
- `kept` (integer): Recordings still being made, which a delete keeps.

#### RecordingAnswer

A recording.

- `recording` ([Recording](#recording)): The recording.

#### Limits

The limits the recordings are kept to, and the disk.

- `cap_gb` (number): Their total size at most (GB).
- `days` (integer): Their age at most (days).
- `used` (integer): What they take now (bytes).
- `cap` (integer): The total size at most (bytes).
- `free` (integer): Free on the disk (bytes).
- `hours_left` (integer): About how many hours of broadcast still fit (an hour takes about 1 GB).
- `deleted` (integer, optional): Recordings the new limits deleted.

#### Backup

A backup archive.

- `name` (string): Its file name.
- `size` (integer): Its size (bytes).
- `made` (integer): When it was made (Unix time).
- `kind` (string): How it came to be: the daily backup, uploaded, another server's data (kept before a move replaced it with this server's), before a change that cannot be undone, before an update, or by hand. One of `daily`, `uploaded`, `other_server`, `before`, `deploy`, `hand`.
- `key` (boolean): Whether it holds a signing key, which POST /backups/{backup}/key puts in place alone.

#### BackupList

The backups.

- `items` (list of [Backup](#backup)): Every backup, newest first.

#### BackupAnswer

A backup.

- `backup` ([Backup](#backup)): The backup.

#### KeyRestored

A backup's signing key put in place of the server's.

- `key` (string): The backup whose key it now is.
- `kept` (string, or null): The folder the key before it went to, beside it in the apps' folder (keystore-before-&lt;time&gt;); null when there was none.
- `build` (string, or null): The job of the app's build with it (GET /jobs/{job}); null when a build cannot start now (no client to build from, one running already): the next build signs with it.

#### DailyBackup

The daily backup.

- `on` (boolean): True while it is on.
- `kept` (list of string): The daily backups kept, newest first (the latest seven).
- `next` (integer, or null): When the next one comes, at the first look after it if the game's data changed (Unix time); null when it is due.
- `failure` (string, or null): Why the last look could not make one.

#### RequestLog

The Requests tab.

- `items` (list of [Request](#request)): The newest requests the filters leave, newest first.
- `matched` (integer): Requests the filters leave.
- `kept` (integer): Requests read from the log.
- `covered_from` (integer, or null): Since when the log counts, when only its newest part could be read (Unix time).
- `hours` (list of [HourCount](#hourcount)): The last 24 hours of what the filters leave, an hour each, oldest first.
- `top_paths` (list of [NameCount](#namecount)): What was asked for most in those hours.
- `top_devices` (list of [NameCount](#namecount)): By which devices.
- `top_addresses` (list of [NameCount](#namecount)): From which addresses.

#### Request

A request in the log.

- `at` (integer): When (Unix time).
- `address` (string): The visitor's address.
- `method` (string): Its method.
- `path` (string): What was asked for.
- `status` (integer): The answer's status.
- `size` (integer): The answer's size (bytes).
- `referrer` (string): The page it came from.
- `agent` (string): The visitor's user agent.
- `kind` (string): What it was for. One of `game`, `files`, `app`, `site`, `live`, `admin`, `other`.
- `device` (string): The device, in a word or two.
- `line` (string): The log's own line.

#### HourCount

An hour of requests.

- `at` (integer): Its start (Unix time).
- `fine` (integer): Requests that went well.
- `failed` (integer): Requests the server or the game failed (scripts asking for files that are not there do not count).

#### NameCount

Something and how often.

- `name` (string): What.
- `requests` (integer): How often.

#### PlayLog

The Plays tab.

- `items` (list of [LoggedPlay](#loggedplay)): This page of the plays the filter leaves, newest first.
- `total` (integer): Plays the filter leaves.
- `page` (integer): This page.
- `pages` (integer): Pages of 50.
- `players` (list of [PlayerChoice](#playerchoice)): Those with plays, for the player filter.
- `summary` ([PlaysSummary](#playssummary), or null): What all the plays the filter leaves add up to; null when there are none.

#### LoggedPlay

A play in the log.

- `player` (integer): The player's number.
- `name` (string): The player's name.
- `song` (string): The song's title (empty for a chart the server does not list).
- `chart` (string): The chart, as the game names it.
- `score` (integer): The score.
- `grade` (string): The grade.
- `accuracy` (number): The accuracy (percent).
- `new_record` (boolean): True when it beat the player's best.
- `keys` (boolean): True when it was played with the keyboard of the PC client's player.
- `at` (integer): When (Unix time).

#### PlaysSummary

What a list of plays adds up to.

- `plays` (integer): Plays.
- `records` (integer): New records among them.
- `accuracy` (number): Their average accuracy (percent).
- `players` (integer): Players.
- `grades` (list of [GradePlays](#gradeplays)): Plays by grade, S first.
- `days` (list of [DayCount](#daycount)): Plays on each day that has any, oldest first.

#### ChangeList

The log of changes.

- `items` (list of [Change](#change)): The latest changes, newest first.

#### Change

A change made on the admin pages or through the API.

- `at` (integer): When (Unix time).
- `what` (string): The page and its action, as the log keeps it (accounts_page:create).
- `words` (string): The same in words.
- `target` (string): On whom or what.
- `who` (string): Who: an admin's ID, with the token's name in brackets for the API.

#### SetupState

The setup's four steps.

- `steps` ([SetupSteps](#setupsteps)): Each step, true when done.
- `next` (string, or null): The first step left. One of `files`, `address`, `players`, `app`.
- `host_install` (boolean): True on the server PC's own install: the setup imports from its folders and changes the address.
- `kubernetes` (boolean): True in Kubernetes.
- `files` ([SetupFiles](#setupfiles)): The game's files.
- `address` ([SetupAddress](#setupaddress)): The address.
- `accounts` (integer): Accounts made.
- `app` ([SetupApp](#setupapp)): The app.

#### SetupSteps

Each step of the setup.

- `files` (boolean): The client and all the client data are in.
- `address` (boolean): The address is set.
- `players` (boolean): There is an account.
- `app` (boolean): The app on offer is for this address and its last build did not fail.

#### SetupFiles

The setup's files step.

- `client` (string, or null): The client the app is built from (its file name).
- `client_says` (string, or null): What that client is, in words.
- `unusable` (list of string): APKs in data/apk/base that are no client to build from.
- `client_data` (boolean): True when the client data is in.
- `missing` (list of string): The client data's files the import did not bring.
- `songs` (integer): Songs on the server.
- `places` (list of string): Where the setup's folder picker goes in one step: the home folder, Downloads, the Desktop, Documents and OneDrive's folders, then the drives (a host install only; empty otherwise).

#### SetupAddress

The setup's address step.

- `address` (string): The address phones use.
- `port` (integer): Its port.
- `choices` (list of string): This PC's private addresses, the one towards the internet first (a host install only).

#### SetupApp

The setup's app step.

- `on_offer` ([Build](#build), or null): The build the site offers.
- `build_error` (string, or null): Why the last build for this address failed.
- `building` (boolean): True while a build runs (one of these pages', or the server's own at its start).
- `client` (boolean): True when there is a client to build from.
- `runtime` (boolean): True when the arm32 runtime is there, for phones without 32-bit support.
- `runtime_error` (string, or null): Why the last try to bring the runtime did not work.
- `qr` (boolean): True when the download page's QR code is there.

#### FoundList

The game's files found on the server PC.

- `items` (list of [Found](#found)): The folders, the most complete first.

#### Found

A folder with some of the game's files.

- `path` (string): The folder.
- `apps` (list of string): Clients in it (an APK, or a bundle with one).
- `archives` (list of string): Archives in it named like the game's, or beside an APK (one in parts by its first part).
- `iphone` (list of string): The iPhone app, which is of no use here.
- `folder` (string, or null): A folder of the client data, with the song data or alone, in it or under it.
- `folder_kind` (string, or null): What that folder holds. One of `whole`, `game`, `songs`.
- `songs_folder` (string, or null): A folder of the song data alone.
- `parts` (object of integer): Each archive in parts, with how many parts there are.

#### Folder

A folder of the server PC, as the setup's folder picker shows it.

- `path` (string): The folder.
- `parent` (string, or null): The folder above it (null at the top of a drive).
- `folders` (list of [FolderEntry](#folderentry)): The folders in it (400 at most).
- `files` (list of [FileEntry](#fileentry)): The game's kinds of file in it (400 at most).
- `more` (boolean): True when there were more than 400.
- `folder` (string, or null): The game's files in it or under it.
- `folder_kind` (string, or null): What they are. One of `whole`, `game`, `songs`.
- `songs_folder` (string, or null): The song data alone in it or under it.
- `picked` (string, or null): The file the path named, when it named a file.
- `places` (list of string): Where the picker goes in one step, as the setup page shows them: the home folder, Downloads, the Desktop, Documents and OneDrive's folders, then the drives.

#### FolderEntry

A folder in a folder.

- `name` (string): Its name.
- `path` (string): Its path.

#### FileEntry

A file in a folder.

- `name` (string): Its name.
- `size` (integer): Its size (bytes).
- `path` (string): Its path.
- `parts` (integer): For an archive in parts: how many parts there are (0 otherwise).

#### What

What a file or folder is to the import.

- `path` (string): The path.
- `ok` (boolean): True when the import can take it.
- `text` (string): What it is, in words.

#### Restarting

A new address, the server starting again for it.

- `address` (string): The new address.
- `restarting` (boolean): True: every program starts again within seconds, and the app is built for the address.
- `instance` (string): This run of the admin service: GET /status gives another once the new one answers.
- `sign_in_addresses` (list of [SignInAddress](#signinaddress)): The sign-in services that know this server by another address, each with the redirect address to register there; none for a server without them.

#### SiteSong

A song of the players' site.

- `id` (integer): Its id (song.php?id=).
- `name` (string): Its key in the song data.
- `title` (string): Its title.
- `artist` (string): Its artist.
- `genre` (string): Its genre.
- `jacket` (string): Its picture's path on the server's address.
- `hidden` (boolean): True when it is hidden (the site lists only those that are not).
- `records` (integer, optional): Records on its charts (players with a record on each).

#### SiteSongList

The site's song list.

- `items` (list of [SiteSong](#sitesong)): Every song players can see, by title.

#### SiteSongPage

A song's page on the site.

- `song` ([SiteSong](#sitesong)): The song.
- `credits` ([Credits](#credits)): Who made it.
- `charts` (list of [SiteChart](#sitechart)): Its charts, in the game's order.

#### Credits

Who made a song.

- `composed_by` (string): Composer.
- `singer` (string): Singer.
- `feat_by` (string): Featuring.
- `arranged_by` (string): Arranger.
- `visualized_by` (string): Its video (BGA).

#### SiteChart

A chart of a song.

- `chart` (integer): Its id (GET /site/charts/{chart}/ranking).
- `line` (integer): Its mode: 2, 3 or 4 LINE.
- `difficulty` (string): Its difficulty. One of `Easy`, `Normal`, `Hard`, `Expert`.
- `level` (integer): Its level.
- `chart_name` (string): Its name, as the game writes it (2LINE Hard 5).
- `records` (integer): Records on it.

#### Board

A chart's leaderboard.

- `chart` (integer): The chart.
- `song` (integer): Its song.
- `title` (string): Its song's title.
- `chart_name` (string): Its name.
- `items` (list of [BoardPlace](#boardplace)): The best 100, best first.

#### BoardPlace

A place on a leaderboard.

- `place` (integer): The place.
- `player` (integer): The player's number.
- `name` (string): The player's name.
- `score` (integer): The score.
- `grade` (string): The grade.
- `all_combo` (boolean): An all combo (AC).
- `perfect_play` (boolean): A perfect play (PP).
- `accuracy` (number): The accuracy (percent).
- `keys` (boolean): True when the play that set it was played with the keyboard of the PC client's player.

#### Rankings

The site's rankings, by a tab.

- `sort` (string): The tab. One of `total`, `s_count`, `perfect`, `charts`.
- `items` (list of [Ranked](#ranked)): The players with some of what is ranked, in its order.

#### Ranked

A player of the rankings.

- `place` (integer): Their place in this order.
- `rank` (integer, or null): Their rank by total, among those who played.
- `id` (integer): Their number.
- `name` (string): Their name.
- `charts` (integer): Charts played (with a record).
- `total` (integer): Best scores summed.
- `s_count` (integer): S grades.
- `all_combos` (integer): All combos.
- `perfect_plays` (integer): Perfect plays.
- `accuracy` (number): Their average accuracy (percent, to the tenth, the half rounded up as the site does).
- `keys_charts` (integer): Of their records, those a keyboard play set: the site marks their total with a keyboard when there are any.

#### MonthRankings

This month's rankings, as the game ranks them.

- `items` (list of [MonthPlayer](#monthplayer)): This month's players, best first: the sum of each one's best score per chart this month.
- `starts_anew` (integer): When the next month begins: the first of the month at midnight UTC (Unix time).
- `past_months` (list of [PastMonth](#pastmonth)): The months before, newest first, with their first three (six months back at most).

#### MonthPlayer

A player of a month.

- `place` (integer, optional): Their place.
- `id` (integer): Their number.
- `name` (string): Their name.
- `score` (integer): Their month's score.
- `charts` (integer): Charts they played that month.
- `keys_charts` (integer): Of those charts, those whose best that month a keyboard play set: the site marks their score with a keyboard when there are any.

#### PastMonth

A month before.

- `month` (string): The month (YYYY-MM, UTC).
- `start` (integer): Its start (Unix time).
- `end` (integer): Its end (Unix time).
- `top` (list of [MonthPlayer](#monthplayer)): Its first three.

#### SitePlayer

A player's page on the site.

- `id` (integer): Their number.
- `name` (string): Their name.
- `rank` (integer, or null): Their rank by total, among those who played.
- `charts` (integer): Charts with a record.
- `total` (integer): Best scores summed.
- `s_count` (integer): S grades.
- `all_combos` (integer): All combos.
- `perfect_plays` (integer): Perfect plays.
- `accuracy` (number, or null): Their average accuracy (percent, to the tenth, the half rounded up as the site does); null with no plays.
- `grades` (object of integer): Their best records by grade, only the grades they have.
- `records` (integer): Their best records (GET /site/players/{player}/records lists them).
- `keys_charts` (integer): Of those records, those a keyboard play set.
- `recent` (list of [SitePlay](#siteplay)): Their last 15 plays.
- `activity` ([Activity12](#activity12)): The last 12 weeks, day by day.
- `levels` (list of [Level](#level)): Their records by the chart's level.
- `broadcasts` (list of [PastBroadcast](#pastbroadcast)): Their newest 4 recordings.

#### Activity12

The last weeks, as a player's page draws them.

- `since` (string): The first day, a Monday (YYYY-MM-DD).
- `days` (object of integer): Plays on each day that has any (YYYY-MM-DD).

#### Level

A player's records at a level.

- `level` (integer): The level.
- `charts` (integer): The server's charts of that level, of the songs players see (none hidden).
- `records` (integer): Their records on them.
- `grades` (object of integer): Those records by grade.

#### SitePlay

A play on the site.

- `chart` (integer): The chart.
- `song` (integer, or null): Its song.
- `title` (string, or null): Its song's title.
- `chart_name` (string, or null): Its name.
- `score` (integer): The score.
- `grade` (string): The grade.
- `accuracy` (number): The accuracy (percent).
- `new_record` (boolean): True when it beat the player's best.
- `keys` (boolean): True when it was played with the keyboard of the PC client's player.
- `at` (integer): When (Unix time).
- `player` (integer, optional): The player's number.
- `name` (string, optional): The player's name.
- `best_before` (integer, or null, optional): The player's best on that chart before it.

#### SitePlays

Plays.

- `items` (list of [SitePlay](#siteplay)): Newest first.

#### SiteRecords

A player's best records.

- `items` (list of [SiteRecord](#siterecord)): Best score first.

#### SiteRecord

A best record.

- `chart` (integer): The chart.
- `song` (integer, or null): Its song.
- `title` (string, or null): Its song's title.
- `chart_name` (string, or null): Its name.
- `score` (integer): The score.
- `grade` (string): The grade.
- `all_combo` (boolean): An all combo (AC).
- `perfect_play` (boolean): A perfect play (PP).
- `accuracy` (number): The accuracy (percent).
- `keys` (boolean): True when the play that set it was played with the keyboard of the PC client's player.
- `set_at` (integer, or null): When it was set (null for a record older than the play log).

#### BroadcastSettings

The server's broadcasts as a whole (the Broadcasts page).

- `on` (boolean): True while broadcasts are on: only then do phones and PCs send video and does the site show broadcasts.
- `new_players` (boolean): True when a new player's switch starts on, from their first play (also while broadcasts are off: it is kept for then).
- `quality` (string): The stream's quality the phones and the PC client are asked for. One of `light`, `standard`, `smooth`, `sharp`.
- `qualities` (list of [BroadcastQuality](#broadcastquality)): Every quality, with what it costs.
- `switched_on` (integer): Players whose own switch is on.
- `on_air` (integer): Players on air now (none while broadcasts are off).

#### BroadcastQuality

A quality of the stream.

- `key` (string): Its name: light, standard, smooth or sharp.
- `height` (integer): The picture's height in pixels.
- `fps` (integer): Frames a second.
- `bitrate` (integer): The picture's bitrate (bit/s).
- `segment` (integer): A segment's length (seconds).
- `hour_bytes` (integer): What an hour of broadcast takes on the disk, about (bytes).
- `viewer_bits` (integer): Each viewer's connection, about (bit/s), picture and sound.

#### SiteLink

A one-time link that signs a browser in to the players' site.

- `url` (string): Its address on the site, after the server's address: it works once, for a minute.
- `account` (string): The site account it signs in to: the token's admin's own.
- `expires` (integer): When it stops working (Unix time).

#### SiteLive

The site's broadcasts.

- `on` (boolean): True while broadcasts are on for the server; while off, the site shows none of them.
- `live` (list of [LiveNow](#livenow)): Who is on air now.
- `past` (list of [PastBroadcast](#pastbroadcast)): The recordings players may watch, newest first (300 at most).
- `past_rev` (string): The sign of `past`, as the site's live page has it (`live.php?list=1`): the first 16 hex digits of the SHA-256 of its keys in order, joined by commas. It changes when a recording ends, is hidden, shown again or deleted: a client that keeps the list asks for it again only then.

#### LiveNow

A player on air.

- `player` (integer): Their number (live.php?p=).
- `name` (string): Their name.
- `song` (string, or null): The song they play, while in one.
- `chart` (string, or null): Its chart.
- `seconds` (integer): How long the broadcast has run.

#### PastBroadcast

A recording players may watch.

- `key` (string): &lt;player&gt;-&lt;id&gt;, as live.php?r= takes it.
- `player` (integer): The player's number.
- `name` (string): The player's name.
- `started` (integer): When it began (Unix time).
- `seconds` (integer): How long it is.
- `songs` (list of [PastSong](#pastsong)): Its songs, in order.

#### PastSong

A song in a recording, as the site lists it.

- `title` (string): The song's title.
- `chart` (string): Its chart.
- `at` (integer): Seconds into the recording where it begins (-1 when an older recording did not note it).
- `jacket` (string, or null): Its picture's path on the server's address.

#### SiteHome

The site's home page.

- `app` ([HomeApp](#homeapp), or null): The app on offer.
- `top` (list of [TopPlayer](#topplayer)): The best players, eight at most.
- `records` (list of [SitePlay](#siteplay)): The newest records.
- `live` (list of [LiveNow](#livenow)): Who is on air now.
- `past` (list of [PastBroadcast](#pastbroadcast)): The newest 4 recordings.

#### HomeApp

The app the site offers.

- `file` (string): Its file name.
- `host` (string): The address it is built for.
- `built_at` (string): When it was built.
- `size` (integer, or null): Its size (bytes).
- `for_this_address` (boolean): True when it is for this server's address: only then can players use it.

#### TopPlayer

A best player.

- `id` (integer): Their number.
- `name` (string): Their name.
- `total` (integer): Best scores summed.
- `keys_charts` (integer): Of their records, those a keyboard play set.

<!-- reference: end -->

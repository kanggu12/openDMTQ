# Architecture

How the parts of OpenDMTQ fit together, for anyone who wants to change them. The guides for playing and for running a
server are in [README.md](README.md).

<p align="center">
  <img src="images/diagram-architecture.svg" alt="How OpenDMTQ fits together: phones, PCs and browsers reach the server's one port, 8791 on a new install, where site.conf sends each path to the game server, the game's files, live broadcasts, the players' site or the admin pages and their API, which keep their data in data/ and the database, a SQLite file there or a MySQL, MariaDB or PostgreSQL server of the owner's. The setup imports the owner's game files, and the app builder patches the owner's APK for this server at every start, with the PC client's installer and updates beside it" width="100%">
</p>

## The parts

Each part, where its code starts, and what checks it: CI on every push and pull request, `qa.sh` on a machine with the
game's files, or a run by hand ([testing](testing.md)).

| Part | What it does | Code, and where to start | Checked by |
| :--- | :--- | :--- | :--- |
| Edge | The server's one port with Docker Compose (`LISTEN_PORT`, 8791 on a new install): plain HTTP for the game and the PC client, HTTPS for browsers | `server/edge` (`nginx.conf`) | its two configurations (CI) |
| Game server | Every request of the game and of its platform SDK, and each player's game state (currencies, level, items, bans) | `server/game`: `index.php`, then `src/rpc.php` (`odq_methods`); the game state in `src/player.php` | `tests/game/protocol.sh` (CI); `tests/live/run.sh` and `tests/load/run.sh` on the real files (`qa.sh`) |
| Server's start | The server image's start: its part (`ROLE`), the database, the settings, the admin pages' place on the one port, then Apache ([the services](#the-services)) | `server/entrypoint.sh`, top to bottom | the images' start without game files (CI), `tests/access/run.sh`, `tests/site/roles.sh` (CI) |
| Routing | Which path goes to which part, for every kind of install | `server/apache/site.conf` | the contract and the pages (CI) |
| Players' site | Rankings, songs, players, the app's download, live broadcasts, MY PAGE, the owner's notice, and what the PC client asks of the site (`client.php`, `updates.php`) | `server/portal`: `lib.php`, then the page (MY PAGE: `me.php`, `me_lib.php`; the owner's locks, quests and mails on it: `goals_lib.php`) | `tests/ui/run.sh`, every page at five widths in both languages (CI) |
| Live broadcasts | The uploads of phones and PCs, the live window, recordings | `server/game/live`, `server/portal/live.php` | `tests/live/run.sh` (`qa.sh`), the transport stream writer (CI) |
| Admin pages and API | The setup, app builds and Play on this PC, songs, players and their game state, accounts, the sign-in services, recordings, backups, the Notices page (the site's notice, maintenance, Discord and Slack), the Server page (restart, stop, repair, the data, uninstall, the owner's password) ([api.md](api.md)) | `tools/opendmtq_tools/admin`, a module per page (`status.py`, `apps.py` with `this_pc.py`, `song_pages.py`, `players.py` with `game.py` for a player's own page, `accounts.py` with `tokens.py`, `signin_page.py`, `recordings.py`, `backups.py`, `logs.py`, `setup.py`, `lifecycle.py` for the Server page with `settings.py`, `database_card.py`, `cache_card.py` and `https_card.py` for its Settings card; the Notices page's frame `notices.py` and its cards `notice.py`, `song_pages.py`, `webhooks.py`, whose loop sends the chats' messages); what they share in `core.py` (settings, language, database) and `auth.py` (sign-in); the API in `api.py`, its routes in `api_routes.py`. Start at the page's module, then `core.py` | `tools/tests` (`test_admin.py`, `test_api.py`, `test_setup.py`, and a file for each newer page: `test_lifecycle.py`, `test_game.py`, `test_notice.py`, `test_webhooks.py`, `test_this_pc.py`), the pages, `tests/access/run.sh`, `tests/upgrade/run.sh` (CI); `tests/lifecycle/compose.sh` (by hand) |
| App builder | Patches the owner's APK for this server's address, and puts the PC client's installer and its updates beside the app | `tools/opendmtq_tools/builder.py`, `patch_apk.py`; `windows_client.py` and `client_updates.py` for the PC client's files (the tools are plain Python, the one you change is where to start) | `tools/tests` (CI); `test_real_client.py` on the real clients (`qa.sh`); `tests/game/tour.sh` on an emulator (by hand) |
| Import | Takes the game's data files from the owner's folder or archive | `tools/opendmtq_tools/importer.py` | `tools/tests/test_importer.py` (CI), `tests/host/run.sh` |
| Song list | The song list and the client's tables, from what was imported and added | `tools/opendmtq_tools/songs.py` | `tools/tests/test_songs.py`, `test_song_files.py` (CI) |
| arm32 runtime | Runs the 32-bit game on phones without 32-bit support | `arm32/` ([its guide](../arm32/README.md)); handed out by `tools/opendmtq_tools/runtime.py` | built in CI; `arm32/test.sh` on a device (by hand) |
| PC client | The installer, the launcher and their updates, for Windows PCs | `client/` ([its guide](../client/README.md)): start at `client/opendmtq_client/main.py`; the window in `app.py` and its pages in `pages.py`, the server's calls in `server.py`, the updates in `updates.py`, the sign-in in the browser in `browser_signin.py`, the connection test in `connection.py`, the report in `report.py` | `client/tests` and its screens (CI), the installer on Windows (CI), `client/tests/windows/e2e.sh` and `setup_e2e.sh`, `tests/release/update.sh` and `update_signed.sh` under Wine (by hand) |
| Player for Windows | Runs the server's app on Windows: the arm32 runtime on a layer for Windows, a Java VM of its own, ANGLE, WASAPI, Media Foundation, the game's sound mixed as on a phone, the overlay with its sound panel | `arm32/desktop`, `arm32/jvm`, `arm32/src/win`; the installer handed out by `tools/opendmtq_tools/windows_client.py` | `arm32/test_windows.sh` under Wine and `arm32/test_windows.ps1` on Windows, `arm32/tests/host` (CI) |
| Command line | Setup, import, start and stop, the port, the owner's password, repair, the data, uninstall, deploy, checks, backups, the database, the cache, the settings, the figures, HTTPS and the sign-in services | `./opendmtq` with `cli/`: start at `cli/opendmtq_cli/app.py` (`main`), the database's, the cache's and the settings' commands in `db.py`, HTTPS's in `https.py`, the sign-in services' in `signin.py`; `cli/install.sh` puts it on the PATH and, with `--service`, starts the server at boot; `cli/firewall.ps1` lets phones reach a server in WSL | `cli/tests` (CI); `tests/upgrade/compose.sh` and `tests/lifecycle/compose.sh` (by hand) |
| Host install | The same server without containers, and the Windows bundle | `host/`: `get.sh` and `install.sh` for Linux and macOS, `windows/` for the Windows bundle, and the program itself, a package in layers (`paths`, `settings`, `apache`, `server`, `commands`, `setup`): start at `opendmtq_host/server.py` (`Server`) | `tests/host/run.sh`, `tests/windows/wine.sh`, `tests/windows/run.ps1` (CI); `tests/host/update.sh`, `tests/windows/update.sh`, `tests/windows/play_here.sh` (by hand) |
| Helm chart | The same images on Kubernetes, with a router in front, and with a database server the server's parts apart ([kubernetes.md](kubernetes.md)) | `deploy/helm` (`values.yaml`) | `tests/chart/run.py` (every kind of values against Kubernetes' schemas), `tests/chart/pods.py` (the pods on Docker with MariaDB) (CI), `tests/ha/failover.sh` (by hand) |
| Database | One SQLite file by default, or MySQL, MariaDB or PostgreSQL, shared by the game server, the site and the admin pages through one data layer in each language, with its migrations, moves and backups between them ([below](#the-database), [the database](database.md)) | `server/schema/schema.json`; PHP `server/game/src/data/` (`db.php`, `sql.php`, `migrate.php`), Python `tools/opendmtq_tools/data/` (`db.py`, `sql.py`, `move.py`); `server/game/bin/setup-db.php` | `tests/data/run.sh` on SQLite and on each database server, `tools/tests/test_data_*.py`, `tests/site/run.sh` (CI's db job); `tests/upgrade/run.sh` (CI) |
| Cache | An optional Valkey or Redis store the server's copies share ([below](#the-cache), [the cache](cache.md)) | `server/game/src/data/cache.php` with its client `resp.php`; `tools/opendmtq_tools/data/cache.py` | `tests/cache/run.sh` against Valkey and Redis (CI) |
| Monitoring | The figures at `/opendmtq/metrics`, each part's health and readiness ([below](#monitoring), [monitoring](monitoring.md)) | `server/schema/metrics.json`; `server/game/src/data/metrics.php`, `server/portal/metrics.php` and `ready.php`; `tools/opendmtq_tools/metrics.py`; the dashboard `deploy/grafana/make.py` | `tests/metrics/run.sh`, `tests/site/roles.sh`, `tools/tests/test_metrics.py` (CI) |
| Sign-in services | Signing in through OpenID Connect or a directory, at the players' site, the admin pages and the PC client ([how it is kept safe](#security-model)) | `tools/opendmtq_tools/signin/` (its `__init__.py` says what each file is; `handoff.py` puts a sign-in together), the addresses a browser goes through in `tools/opendmtq_tools/admin/sso.py` | `tools/tests/test_signin*.py`, `tools/tests/test_sso.py`, `tests/signin/run.sh` and `tests/signin/life.sh` with Keycloak, OpenLDAP and Samba (CI); `tests/signin/life_host.sh` (by hand) |
| Worker | What the server does by itself, once for the whole server: the webhooks' messages, the daily backup, the database's clean-up | `tools/opendmtq_tools/worker.py` | `tools/tests/test_worker.py` (CI) |
| Releases | The release's files under their names, their checksums and the project's signature over them ([below](#releases-and-their-signature)) | `.github/release.sh` (a release made, checked and published), `.github/release_assets.py` (`layout`, `check`), `.github/release_notes.py`, `.github/doc_versions.py` (the guides' download lines), `.github/workflows/release.yml`; the signature in `tools/opendmtq_tools/signing.py` | `cli/tests/test_release.py` (CI); `tests/release/update.sh` and `update_signed.sh` under Wine (by hand) |
| The tests | The tests beyond unit tests: the contract, the pages, who reaches the admin pages, an upgrade, the live server, the host install, the Windows bundle, the updates of each kind of install and of the PC client | `tests/` ([testing.md](testing.md)) | [what runs where](testing.md#what-runs-where) |

How each part runs, with Docker Compose and without containers:

| Part | With Docker Compose | Without containers |
| :--- | :--- | :--- |
| Edge | `edge` (nginx), on the one port | none: Apache holds the port, plain HTTP only |
| Server: the game server, the platform's login, the players' site, live broadcasts, the files the game downloads | `server` (Apache with PHP) | Apache with PHP's module, started by `host/opendmtq_host` |
| Admin pages and their API | `admin` (Flask on gunicorn) at `admin:8000`, which the server passes `/opendmtq/admin` and `/opendmtq/api` to; no port of its own on the computer | Flask on waitress, on a loopback port the host program picks at each start, which Apache passes them to |
| Worker | inside `admin` (`WORKER=inside`) | inside the admin pages' program |
| A database server | none (SQLite's file in `data/state`), or one of the owner's, or `mariadb` or `postgres` under their profiles (`./opendmtq db use`) | none, or one of the owner's |
| A cache | none, or one of the owner's, or `valkey` under its profile (`./opendmtq cache use valkey`) | none, or one of the owner's |
| App builder | `builder`, at every start | run at every start |
| Import | `importer`, one-shot | plain Python |
| Song list | `tools`, before every start | before every start |
| arm32 runtime | ready-made from a release into `data/apk/arm32`, added to the app by the app builder | the same |
| PC client's installer and its updates | in a release's tools image, which the Helm chart runs too; images built from the source have none, and the app builder fetches the release of the server's own version (else the latest) into `data/apk` | the Windows bundle has the installer and fetches the updates of its version; a host install takes both from its kit or fetches them the same way |
| Command line | `./opendmtq` | `./opendmtq`, passed on to `host/opendmtq_host`; `OpenDMTQ.exe` on Windows |

<p align="center">
  <img src="images/fig-parts-docker.svg" alt="The parts with Docker Compose. Phones and the PC client (plain HTTP) and browsers (HTTPS) reach the edge, nginx on the server's one port, which ends HTTPS and passes each connection to one of Apache's two doors; site.conf sends it to the game server or the players' site, and /opendmtq/admin and /opendmtq/api go on to the admin service, which has no port of its own: the owner opens the admin pages on the same port. The game server, the site and the admin pages work on data/; the builder puts the app, the PC client's installer and its updates in data/apk/out at every start" width="100%">
</p>

## One address for four hosts

The game was written for four hosts, each with a role of its own. The patched app sends all of them to one address,
where their paths do not collide:

- **The game's requests and files:** `/DMQ/rpc`, `/DMQ/Songs`, `/DMQ/Patterns`, `/patch`, `/viewImg`, `/static`,
  `/score`.
- **The platform's login and reports:** `/api/...`.
- **The platform SDK:** `/accounts`, `/apps`, `/members`, `/product`.
- **The maintenance notice:** `/inspection`.

OpenDMTQ adds `/` (sends a visitor to the site), `/opendmtq/` (the site and `health.php`), `/opendmtq/health`,
`/opendmtq/ready` and `/opendmtq/metrics` (each part's health, readiness and figures, [monitoring](monitoring.md)),
`/thumbs` (small jackets for
the site), `/apk` (the newest app), `/windows` (the PC client's installer, set up for this server; both go on from where
a broken download stopped), `/updates/` (the PC client's updates this server hands out), `/ca.crt` (the server's own
certificate authority), `/live/` (the live view's uploads from phones and PCs), `/opendmtq/admin/` (passed to the admin
pages; the old `/admin/` leads there), `/opendmtq/api/` (their API, passed on with them) and `/opendmtq/sso/` (a browser's
way to a sign-in service and back, the admin service's too). All of it is on the server's one port.

The PC client talks to the site through `/opendmtq/client.php`: `?about` says whether the address is an OpenDMTQ server
(its version, name and address, whether its app is built, and the sign-in services that serve the PC client; no
sign-in), `?signin` signs in with a site ID and password as the sign-in page does (the same throttle, and the site's
cookie back; a banned player's accounts are refused with the reason, an account switched off is told so once its
password is right, a try that counts as no failure, and an ID of a directory's goes to it), `?sso` signs in
with the code a browser's sign-in on a service's own page ended with, and `?app` describes the app on offer to a
signed-in player, which the client then downloads from `/apk`. With that sign-in, `?link` gives a one-time link that
signs a browser in to the same account once, within a minute, and opens MY PAGE (`/opendmtq/login.php?once=...`, kept in
the database's `OneTimeLink` by the SHA-256 of its token, which is written nowhere, and taken by deleting its row, so
that it signs in once on any copy of the site; the admin API makes the same for its token's admin, `POST /site/link`),
and `?records` the account's player's latest plays and best records, each with its place on its chart. At the launcher's
first PLAY, `?claim` links an account that has no player to the PC's game player, named by the id the PC's game signs in
by, when that player has no account either (never the owner's account or a banned player; one statement checks both and
links, and the link goes in the change log). Its updates are under [The PC client](#the-pc-client).

## How a request is answered

A game request on its way to the database and back:

<p align="center">
  <img src="images/fig-request-flow.svg" alt="A game request on its way: a signed batch of calls to /DMQ/rpc from a phone or a PC passes the edge (with Docker Compose) and Apache's site.conf to index.php and src/rpc.php, which checks its size and that a chart's start, a save or a shop call is signed by its player, and runs each call's handler against the database (SQLite, or MySQL, MariaDB or PostgreSQL); the results go back in order as JSON, gzip-compressed when asked, and a method it does not know answers SVC.05008" width="100%">
</p>

`server/apache/site.conf` is the whole site. Each of the server's doors includes it (`server/apache/opendmtq.conf`), and
a host install includes it in the Apache configuration it writes. Its folders come from environment variables
(`OPENDMTQ_APP`, `OPENDMTQ_CONTENT`, `OPENDMTQ_CUSTOM` and the others), so one file serves every kind of install.

The admin pages and their API are passed on beside it, on the same doors: the image's start (`server/entrypoint.sh`)
writes the proxy to `ADMIN_URL` (the compose service `admin:8000`, the Helm chart's sidecar on the pod's loopback, or
with a database server the admin pages' own Service, which the site's pods pass them to),
and a host install's program writes it to the admin service's loopback port (`host/opendmtq_host/apache.py`), each with
the rule of who may use them ([Security model](#security-model)).

<p align="center">
  <img src="images/fig-request-routing.svg" alt="How a request is answered. A file of the game (/DMQ/Songs, /DMQ/Patterns, /viewImg, /patch, /static) is served from the admin pages' overlay in data/custom/web, else from the imported content, else gets Apache's short 404. Other paths: the game's RPC, SDK and window go to server/game/index.php, /inspection/status.json to the overlay's notice while one is on, /live/ to server/game/live; OpenDMTQ's own: /opendmtq/admin and /opendmtq/api to the admin pages and their API, /opendmtq/, /apk, /windows, /updates/, /thumbs and /ca.crt to server/portal and its files, / to a redirect to /opendmtq/, anything else to the site's 404 page" width="100%">
</p>

A request for one of the game's files (`/DMQ/Songs`, `/DMQ/Patterns`, `/viewImg`, `/patch`, `/static`) is looked up in
this order:

1. `data/custom/web`, the admin pages' overlay: added songs, the client's rebuilt tables, the maintenance notice
   (`/inspection` too).
2. `data/content/web`, what the owner imported, served as it is.
3. Otherwise a 404, Apache's short one: the game reads only the status.

Every other path of the game, its SDK and its window goes to the game server's one door, `server/game/index.php`. The
live broadcasts' three endpoints (`/live/state`, `/live/upload`, `/live/end`) have doors of their own in `site.conf`, with
their own size limits. `/opendmtq/` is the site (`server/portal`), and `/updates/<file>` goes to its `updates.php`.
Apache denies notes, backups and databases wherever one is left in a served folder (`*.txt`, `*.bak`, `*.db3`, `*.log`,
`*.md`), but for the site's `robots.txt` and a release's checksums among the PC client's updates.

Text answers go out gzip-compressed to a client that asks for it: the game's JSON and HTML, and the site's pages,
stylesheets and scripts. Phones ask for it, and so does the player for Windows, whose song list comes in 17 KB instead
of 145 KB. The game's files (songs, charts, pictures) go as they are, and keep in clients' caches.

## The game server

OpenDMTQ's own code, written from the requests client 1.3.4 makes and the replies it reads. Client 1.3.5 asks for one
more, its FREE PASS, and goes on without it (`rpc.php`). It needs PHP 8.1 or newer with SQLite (its own module and
PDO's), mbstring, and PDO's MySQL or PostgreSQL driver for a database server.

| File | What it answers |
|---|---|
| `server/game/index.php` | The door: sends each path to the part below |
| `src/rpc.php` | `POST /DMQ/rpc`: the list of calls in, a list of results out; `odq_methods()` names every method and its handler; a banned player's calls refused |
| `src/game.php` | The `game.*` methods: assets, song and chart addresses, saving a play |
| `src/ranking.php` | The in-game rankings, this month's, and the monthly board the site's months read too |
| `src/achievement.php` | MY PAGE's achievements and the dates they were earned |
| `src/player.php` | A player's game state: the two currencies, the experience the level comes from, the items, unlimited currency, a ban, and the server's game settings |
| `src/shop.php` | The `shop.*` methods: what the shop still sells, paid for with MAX POINT or Q and kept |
| `src/user.php` | The `user.*` methods, the news, the mail and `service.getInfo` |
| `src/platform.php` | The platform SDK: its login (one account per phone), push registration, price list, reports |
| `src/account.php` | What an account gets: its number, never handed out again, and its random transfer code |
| `src/live.php` | Who is in a song, for the live view (watches the game's own calls) |
| `src/content.php` | The song list and the facts of the client's tables (`data/custom/songList.json`, `catalog.json`) |
| `src/config.php`, `src/db.php`, `src/util.php` | Folders and addresses from the environment, the database handle, number rules and where a month's rankings begin (the site's months too) |
| `pages/score.php`, `pages/help.php` | The game's window (the player's page of the site) and the customer centre page |
| `live/*.php` | The live view's endpoints ([live.md](live.md)) |
| `bin/setup-db.php` | Prepares the database before the server starts (below) |

A call is `{"id", "method", "params"}` and its result `{"result", "error", "id"}`, in the same order. To add a method,
write its handler and name it in `odq_methods()`; the name is matched in lower case. `tests/game/protocol.py` checks
the replies the client depends on.

What the replies rely on, as the client behaves:

- **Errors.** `SVC.05008` the client treats as handled: no popup, the screen goes on. Any other code opens its "retry?"
  popup, whose other button quits the game; `SVC.05099` is sent when the database could not take a save, and the retry
  sends the result again. `SVC.001` means "update required" and makes the client quit: never sent. A method the server
  does not have gets `SVC.05008`.
- **Lists.** The client reads a missing list as null and stops, and turns some lists into arrays of entries: an empty
  news list closes the game, so `board.getNoticeList` always has one plain entry.
- **Text.** Every reply is UTF-8. A player's name that is not (another program can have written one into an older
  server's database) goes out with U+FFFD in place of each bad byte rather than emptying the reply, and the next start
  stores it as UTF-8.
- **The signature and the sign-in** (`src/signin.php`). The game signs every request: an `Fp` header with MD5 of the key
  its login reply gave and the body (before its login, of the body alone). Each sign-in has a key of its own: the
  platform login notes the access token it hands out (`SignIn`, its SHA-256), the game's login (`user.loginV2`) takes
  only such a token, for the account it names, and gives a random key, the same at a second login with that token (the
  game logs in twice at its start; two logins at the same moment get the one key the sign-in keeps); another token, or
  one whose account is gone, is refused with `SVC.05401`, a code the client does not know (its own popup, whose CLOSE
  ends the game; the next start signs in anew). A batch with a chart's start (`game.getPreviewPlayInfo`, which takes the
  chart's price), a save, a shop call, the items equipped (`game.setSlotItem`), the name (`user.setNickname`) or one of
  the transfer code's two calls (`user.getConnectUuid`, `user.setConnectUuid`) that names a player is taken only signed
  with the key of a sign-in of that player (`403` otherwise); such a call that names nobody runs as any call. The game
  also sends the key and an API token in headers named with an underscore (`SECRET_KEY`, `API_TOKEN`), which nothing
  reads: a proxy drops such headers. An account keeps its newest eight sign-ins (a phone signs in at every start), and a
  restore keeps the sign-ins of now (on a server with nothing of its own yet, the backup's). With the data disk full the
  platform login still answers an existing account, its token not noted, so that the game's own login refuses it with
  the game's own popup (no answer left the game waiting on its first screen); a new phone's account cannot be kept then,
  and gets `503`.
- **Accounts** (`src/account.php`). Each phone's account gets a number, its player id and the platform's account id at
  first: one past the highest ever handed out (`MemberNumber`), so a deleted player's number never comes back to another
  phone; the Players page's Delete takes the player's sign-ins too. Its transfer code (the game's OPTION shows it) is ten
  random hex digits; typed on another phone (OPTION, the transfer code's input), it moves that phone's account onto the
  player, with the player's name, and the game restarts as them. Codes made from a player's number, as servers before
  0.11.3 made every code, are replaced at a start, and the transfer code's calls never show or take one.
- **Size.** A request holds at most 64 calls (the game's largest batch, right after its login, has 14) and a body of at
  most 2 MB, as the Helm chart's router lets through: a larger one is refused whole (`413`) before any call runs.
- **Saving a play.** The score, the accuracy and the grade are worked out from the counts of each judgement, as the
  official server did. The best row (`Play`) and the log row (`PlayLog`) go in one transaction; a save the database did
  not take answers `SVC.05099`. Scores are kept within what the client reads (32-bit) and accuracies within 100 %. A
  result no play gives (a count of notes below 0, above 10,000 or not a whole number, no notes at all, a player id
  without an account, a chart no song of the server has) answers `SVC.05008` and is not stored. A hidden song's charts
  are the server's: a play finished while the owner hid its song is kept. A save earns once, for the play its sign-in
  started last: `getPreviewPlayInfo` gives each play a random `game_token`, which the save sends back as its last
  parameter; a save of no play started, or of one paid for already (the same save again), is kept and earns nothing.
- **The keyboard's mark.** The PC client's player adds the header `X-OpenDMTQ-Keys: 1` to a save when a lane key was
  pressed during that song, and nothing otherwise; a phone never sends it. Such a play is marked: `keys` is 1 on its
  `PlayLog` row, and on the player's `Play` row when the play sets the best score there. A new best by touch sets it back
  to 0, and a worse play or a tie leaves it as the play that set the best left it. Only the value 1 marks a play. On
  `Play` the mark is the best score's: it says how the play that set the score was made. The rest of that row follows its
  own rules, whichever way their plays were made: the grade and the accuracy follow the best accuracy, and the AC and PP
  marks stay once any play earned them. The game's replies and its rankings are the same with or without the header: the
  site and the admin pages show the mark, and the rankings are one for touch and keys.
- **A player's game state** (`src/player.php`, the admin pages' `game.py`). The two currencies the top bar shows (MAX
  POINT, `mpoint`; Q POINT, `amt_total` as text) and the experience the level comes from, kept in `PlayerState`, and the
  items a player has beyond or short of what everyone has, in `PlayerItem` (the ones equipped stay in `Member`'s slots).
  The level is worked out of the experience with the client's own table, so that the top bar's gauge (the share of the
  way from the level's start to the next one's) is always right. A player the server has kept nothing of has what a new
  player starts with (`GameSetting`: 999,999 of each and level 99 until the owner sets others). A play started and saved
  adds 150 MAX POINT and 10 experience, once, with the percentage a worn partner adds to one of them, rounded up
  (`OPENDMTQ_ITEM_EFFECTS`); `getPreviewPlayInfo` takes a chart's price as its play starts (MAX POINT, or Q for a chart
  priced in it): what that game was told last (`game.getPatternUsePointData`), as START carries no price, once for a START asked
  again when its answer was lost (a song begun over asks for the balance on its own first), and with less than that nothing, and no play that earns. It names the partner, the add-on and the note skin the player wears with what each does, since the
  game takes off for the song whatever that reply leaves out; the shop takes a product's price from the client's own
  tables (`catalog.json`'s `products`), keeps the item and notes the purchase in `PlayerPurchase`: a MAX POINT price
  through `shop.buyFreeProduct` (the client's call for its free currency), a Q price through `shop.buyProductByQPoint`,
  the currency the product's whichever call it comes by. The client asks for the balance and the items in the same
  request and shows them. Unlimited currency (the player's own switch or the server's) tells the game 99,999,999 of each
  and takes nothing, the purchase kept as usual; a pack of MAX POINT then gives nothing either, so the player's own
  balance stays as it was. `game.setSlotItem` equips only the player's own items, and leaves the slot of any other id
  empty (null in its reply). Every song from 1 to the highest id is owned, and every item of the client's tables but the
  note items and the partners a coupon gave (`NOT_OWNED` in `tools/opendmtq_tools/songs.py`; the shop sells the notes)
  and three items that do nothing (`NO_EFFECT`);
  no quests but the owner's, no coupons (every code is invalid, in the client's own popup), no terms popup.
- **A ban** (`PlayerBan`, with a reason and an end). The client shows only words of its own for a refused sign-in: a
  platform login refused leaves it waiting with nothing on the screen, and RPC codes it knows are silent. So the game's
  login (`user.loginV2`) and every call of the player's are answered with a code it does not know (`SVC.05403`), which
  opens its own "Network connection error." with RETRY and CLOSE (CLOSE ends the game), and each refused login leaves a
  notice for `/live/state` (`toast_kind` `ban`), which the PC client's overlay and the phones show over the game with the
  owner's reason and the end. The site's sign-in and `client.php` refuse the accounts linked to the player, and
  `/live/state` and `/live/upload` keep the player off the air.

The in-game rankings are this month's: each player's best score per chart since the first of the month at midnight UTC
(09:00 in Korea), from the log of every play. The game's ranking screens count down to that moment, so the boards start
anew then. TOTAL sums every chart, the 2/3/4 LINE tabs the charts of that line, a song's ranking the song's charts on
that line (all difficulties). A player's own best (MAX SCORE, NEW RECORD) and the web rankings keep every month, but
for the site's This month tab and the months before it, which are the game's own board of each month
(`odq_month_board()`, with the site's read-only database handle). Ties go to the older account, and the server's own
check account is never ranked. A month's board (TOTAL and the LINE tabs) and the site's totals are worked out once and
kept in the server's run folder, or in the cache store when there is one, with the number of `BoardStamp`, which
SQLite's triggers raise at every change of `PlayLog`, `Play` and `Member`, whoever makes it (on a database server the
data layer raises it, [the database](#the-database)); while the number stays, a look at a ranking reads what was kept (on a million plays,
1 ms against 100), and the first look after a change works it out again. A month that is over is kept for longer: for as
long as it has as many plays and the server the same players, so that a play of this month adds up none of the months
before it. The site's keyboard counts beside a total and a month's score are kept the same way. The count beside a total comes from the index of the bests a keyboard play set
alone (`Play_keys`). The count beside a month's score starts with one look at the index of the keyboard's plays
(`PlayLog_keys`), and a month nobody played with the keyboard ends there; otherwise it reads that month's plays of the
players the page shows (the board's, or the first three of a month before) once, through the board's own index
(`PlayLog_board`). MySQL and MariaDB have no index of some rows alone: there the board's index holds the keyboard's mark
too, and answers both. A restore on the admin pages, which the server runs through, moves the number past every one the live
database had used, so that nothing kept before it is taken for the restored data's. What saves and rankings need of the
song list (each chart's line and difficulty, the charts of a line and of a song) is kept the same way, as a PHP file named
after the list's file and made from that very file, so that only the song list's own request decodes its 200 KB.

The achievements on MY PAGE come from what the server knows (each player's level and MAX POINT as the game is told them,
the best scores, the play log), and each keeps the date it was earned on: the save that earns one stores it in
`AchievementDate`, and its reply names it. A stored achievement stays listed whatever the records give later (the play
log keeps a year). Only a player's reset or deletion on the admin pages removes their rows. A lock that asks for one counts
the plays a record's condition counts, those a START began (`Play`'s `counted` and `clears`): one that took other saves to
earn is on MY PAGE and opens nothing (`counted` 0).

### A phone's first start

The order a real phone's first start takes, from the server's request log. The app's own data comes first, then the
logins and the start batch.

<p align="center">
  <img src="images/fig-first-start.svg" alt="A phone's first start: the app asks for the server's information and the patch manifest, downloads the client's files it lacks, logs in on the platform and in the game, gets the start batch, and registers for push; a song's files come when a player first picks it" width="100%">
</p>

### A play is saved

<p align="center">
  <img src="images/fig-play-saved.svg" alt="A play is saved: at the start the phone or the PC asks for the items' effects and the chart, and a chart with a price takes it (nothing while the player's currency is unlimited); at the end it sends the result with a signature; a wrong signature gets a 403 and nothing is kept; otherwise the game server works out the score and grade and keeps the best, the play, the 150 MAX POINT and 10 EXP it earned and its achievements in one transaction, or answers SVC.05099 and the client offers to retry" width="100%">
</p>

### Locks, quests and mails

A song, a chart or an item can be closed until a condition holds, the QUEST screen has a line of quests in each of its three
places, and MESSAGE has mails. All of it is the owner's; a server whose owner made none of it answers as one without.

| What | Where its rows are | What the game server makes of them |
|---|---|---|
| A lock | `PlayLock`: rules of which one or all have to hold, a time it counts from and to, and whether whoever played it keeps it | Judged for the player who asks, at each question (`src/locks.php`). Closed, a song is not among the player's songs, a chart has a price nobody has, and an item is not among theirs, not worn and not for sale; a play on it is not kept, unless it was on as it was closed |
| What is settled for one player | `PlayerOpen`: opened by a payment, a quest, a mail or the owner's hand, or closed by hand | Comes before the lock's rules, and stays when the lock changes. The hand goes before the rest and leaves it as it is: taken back, what was paid for or given counts again |
| A quest | `Quest` in its place's order; `PlayerQuest` has how far a player is, a row a quest and round | A place has one quest at a time (`src/quests.php`): the day's or the week's, whose turn goes round, or one after the other. A saved play counts in its own transaction, which gives what a finished quest gives |
| A mail | `Mail`, to everybody, to new players or by name; `PlayerMail` has who opened it | Listed to its own player's game alone, and opened once, with its gift, in the game or on the site (`src/mails.php`); one that ended unopened stays on the site for 90 days, to a player who was there before its end (`mails_missed()` in `portal/goals_lib.php`) |

The rules and every sentence about them, in both languages, are in one file (`server/schema/goals.json`), read by the game server
(`src/conditions.php`, `src/quest_rules.php`) and by the admin pages (`conditions.py` and `quest_rules.py` in `tools/opendmtq_tools`).
Both work out the same from what they are handed alone, and are tested with the same cases (`tests/game/conditions.json`,
`tests/game/quests.json`).

What can never be opened by playing is worked out by both too (`odq_closed_for_good()`, `closed_for_good()`): what is open to a
player who begins anew lets in what asks for it, a thing at a time, until nothing more comes in. A quest whose goals need what is
left stands aside in its line, and the admin pages keep no lock that would leave more. The tests compare both with a made-up player
who does everything that is open, on made-up servers (`tools/tests/made_servers.py`).

The client has no words of its own for any of this, and its screens for it were the official server's: its patch makes it read them
from the server (`tools/opendmtq_tools/goal_edits.py`). They come as settings with a number for a name, beside the game's own ones:
for each lock what its jacket, its popup and its price say to this player, and which buttons the menu has. Such an app asks with
`?app=1`; one of before gets no quests and no mails, as it would show them without their words, has the locks all the same, and its
player hears at each sign-in that there is a new app. The edits are one: a client they do not fit has none of them and no mark. What
a play opened, a new app and a mail whose owner wants it told are notices over the game ([Live](live.md)).

The client ends at a reply it does not expect: a quest of more than five goals, an error or an empty list for the quests. So a quest
the client could not show, or no song of the server could finish, stands aside in its line, and the three places are always answered.

## The content

OpenDMTQ ships none of the game's files. `./opendmtq import` takes them from the owner's
folder or archive, a copy of the game host's folder with its `patch/phone_new` in it (under any folder name, with or
without a song list: [the forms](game-files.md#the-client-data-and-the-song-data)), in two parts that can each come on
their own, from the same files or from two places (the patch folder alone, the `DMQ` folder alone). Each replaces only
what it has:

| Part | What | Into `data/content` |
|---|---|---|
| Client data | The client's patch folder (its tables, the image bundles of its screens, its fonts, every song's preview and tile), the news images, the pictures of HOW TO PLAY | `web/patch`, `web/static`, `web/viewImg` |
| Song data (`--songs`) | Music, videos, charts, jackets, the song list | `web/DMQ`, `web/viewImg/eye`, `songs.json` |

<p align="center">
  <img src="images/fig-content-flow.svg" alt="The content. The import takes your APK into data/apk/base, and the client data and, with --songs, the song data from your files into data/content, read only. A song package added on the admin pages goes to data/custom with the hidden flags. songs.py rebuilds the song list and the client's tables into data/custom before every start; phones download what changed, from data/custom first, otherwise from data/content" width="100%">
</p>

Only those files are taken: never programs, databases or notes (`TAKE` in `importer.py`). An archive is opened with
7-Zip; files on the same disk are hard-linked instead of copied. A new import is built next to `data/content` and moved
in entry by entry, so a running server keeps a valid folder.

Before every start `songs.py` rebuilds `data/custom` from the content and the admin pages' changes:

- `songList.json`, the list the game server offers: the imported songs, the added ones, the hidden flags;
- `catalog.json`, facts of the client's tables some replies need (charts that cost MAX POINT, the items everyone owns,
  the unlock product);
- the overlay `web/`: the client's tables with the rows of the songs the server has, the song list's tiles of added
  songs, and the patch manifest with their sizes and checksums. Phones download what changed at their next start.

With the client data and no songs, the tables lose every song's row and the game starts with an empty song list. The
chart table keeps its rows: the client refuses an empty one. Without the client data the game cannot start at all (it
fetches the images of its screens from the server), so the server reports itself unhealthy until it is imported.

## The app patch

`tools/opendmtq_tools/patch_apk.py`, run by the builder.

<p align="center">
  <img src="images/fig-app-build.svg" alt="How the app is built: the owner's APK is read for which client it is, pointed at this server, changed where the bytes match, given the shim and the arm32 runtime, named for this server and signed with its key, then offered at /apk to phones and to the PC client's launcher as opendmtq-phone-app-&lt;date&gt;-android-&lt;address&gt;.apk" width="100%">
</p>

- **The client's names** (`client_marks.py`): the original client's addresses and package, the SDK's and the screens'
  edits, the runtime's tweaks, the bundle of its data that added songs' tiles are made from (`songs.py`), the original
  server's pictures the game server offers and the names the runtime and the player look up in the game's code are one
  table there, compressed and encoded, read by what each is for. The game server's are written from it into
  `server/game/src/client_names.php` (`--php`), the runtime's and the player's into `arm32/src/client_names.h`
  (`python3 -m opendmtq_tools.client_marks --cpp`), and a repository test checks that each agrees with the table. The
  rest of the code, its log, its comments and its tests say what each is for.
- **Which client** (`inspect`): from its contents, never its name. The original has the official game RPC literal. A
  copy changed for another server has the same literal with another host; every literal and SDK string on that host
  is pointed at this server (`address_edits`, `redirect_smali`), and an SDK edit it already has counts as made. An app
  this patcher built has its hook class and is refused, as is anything without the game's RPC.
- **IL2CPP metadata** (`assets/bin/Data/Managed/Metadata/global-metadata.dat`, version 23). Four string literals are
  rewritten: the game RPC URL (the live one and a second of the same form), the platform API base and the platform web
  base. Literal data has no terminators; a table of (length, offset) entries delimits it. A replacement that fits is
  written over the old bytes and its length shrunk. A longer one is appended to the literal data, and every later
  section's header offset is shifted by the padded growth. Tests cover both, and that neighbouring literals and later
  sections stay byte-identical.
- **The platform SDK** (smali): the SDK's API hosts, its log endpoints and customer-centre links, and the scheme
  selection, which is forced to HTTP. The game keeps to plain HTTP although the server's port also answers HTTPS: that
  HTTPS is for browsers, with a certificate from the server's own authority, which the app would not trust. The
  manifest and the network security config allow cleartext HTTP (`patch_target`: the target is raised from Android 8.1
  to 9, so that Android 14 and later no longer show a notice at its start, and it asks for the Apache HTTP classes its
  SDK uses). Login goes straight to the guest login instead of trying Google Play Games first, in the SDK's own sign-in:
  that sign-in cannot succeed for a re-signed app.
- **SDK screens with no use here** (smali): after OPTION > Google Play log out, the SDK no longer opens Google's Play
  Games screens. It no longer asks Google Play for the local prices of the paid items at every start. The clipboard is
  left alone: at every sign-in the game read it for a token an older edition of the game left there, then emptied it.
  It asks for no address to send push messages to, and goes on as on a phone without Google's services.
- **Nobody but this server** (manifest, smali and game code): the game's makers had put in three things that count its
  players or show them advertisements, and a second reporter of errors beside the engine's. Android started parts of them
  before the game's first line, and the game told them of every start, sign-in and song. Their entries in the manifest go
  (`patch_entries`, the classes in `client_marks.QUIET_ENTRIES`), and the game's own calls to them return at once
  (`IL2CPP_EDITS`), so nothing of them starts. None of those calls has an answer the game waits for, but one: the page
  that shows an advertisement, which nothing on this server's screens opens, plays the video that is in the game, as it
  did when the network had none. When the game ends by an error it sends no report to anybody.
- **Game code** (`lib/armeabi-v7a/libil2cpp.so`, `IL2CPP_EDITS`, with the bytes of clients 1.3.5 and 1.3.4): the main
  menu goes past the event notice popup. The question before the first start's data download answers itself. The shop
  opens on its MAX tab, as its Q tab is gone. A menu left alone keeps its frame rate instead of stepping down to 18 fps.
  The game draws at the panel's own resolution. After songs are downloaded from the music list, the list stays at the
  page it was on: 1.3.4 built it again at that page, then turned it to its first page; 1.3.5 keeps the page in its own
  code, which its part only checks. The partners for a longer life gauge and a faster refill do what they say: the
  song's start looked the add-on up and gave the gauge 0 for both. The Anti Gameover sold at GAME OVER is put on: the
  game asked for a state the purchase window never closes in. A song's pause button does nothing until the song runs:
  the loading screen of 1.3.4 lets taps through to it, and RESTART or SELECT MUSIC on the pause page behind it ended the
  game. The "retry?" popup closes the waiting spinner that a song's page and its START lay over the whole screen, so
  that its buttons take the taps. In a client of another version an edit whose bytes differ is left out whole, with the
  screen edits that go with it (`ASSET_NEEDS`: the shop keeps its Q tab while it opens on it).
- **Project settings** (`assets/bin/Data/globalgamemanagers`, `SETTING_EDITS`): a 32-bit screen in place of a 16-bit
  one, and textures at full size in place of half, each found in its object (PlayerSettings, QualitySettings) wherever
  the file has it.
- **Screens** (Unity asset files under `assets/bin/Data`, `ASSET_EDITS`, by `unity_assets.py`): what leads nowhere on
  this server is taken off the screen by clearing its object's active flag, and what stays closes up by moving it.
  Neither changes a byte's position. Gone: More Games on every screen; Play for Free, Music Shop, Package and Quest in
  the lobby; the social links and Message in the menu; the account rows and Contact Us in the options; the shop's Q
  tab, which is real money through Google Play. The server does its share in its replies: no coupons in
  `service.getInfo` (`src/user.php`), and a price list of one product that is not on sale (`src/platform.php`).
- **Words** (`patch_words`): two of the tips the loading screens show said that MAX Point comes from quests too, and
  this server has none; they carry the words of the game's own tip on where MAX Point comes from, in every language.
  Found by their words in the game's tables of words, not by their keys; the rows stay, so that a tip the game picks by
  its number still has words. The sentence that says an item is put on gets the English its table never had.
- **arm32 runtime:** when the server has a runtime bundle (`data/apk/arm32`: a release's, which the builder gets by itself
  through `runtime.py`, and again from the server's own release after an update, or one `arm32/bundle.sh` made here, which
  stays: it has a file `made-here`),
  `pack_arm64.py` keeps `lib/armeabi-v7a` and adds `lib/arm64-v8a` with the runtime, a proxy under each 32-bit
  library's name, the 32-bit libraries and the guest system, plus a tweaks file that sets the game's frame cap to the
  runtime's frame rate. The manifest gets `multiArch` and `use32bitAbi`, so phones that run 32-bit apps (Android 7 and
  later) keep running the game natively. See [arm32/README.md](../arm32/README.md).
- **The shim** (`arm32/shim`): phones that run the game's own 32-bit libraries get `lib/armeabi-v7a/libopendmtq.so`
  and a small Java class, `com.opendmtq.Hook`, for the live view and the frame rate.
- **The app's package** (`axml.py`): the game's own package name with `.s<first ten hex digits of the signing key's
  hash>` after it, so that apps of different servers and the original game can sit side by side on a device. It follows
  the signing key: a change of address keeps it, and a key restored from a backup brings it back.
- **The app's name** (`axml.py`): `TECHNIKA Q (<server name>)`. The name is the whole address, port included, unless
  `SERVER_NAME` (`./opendmtq name`, the admin pages' Server page) says otherwise.
- **Signing:** v1+v2+v3 with a key made at the first build in `data/apk/keystore/` and reused, so later builds install
  over earlier ones. Once an app has been signed, a missing key stops the build instead of being replaced by a new one
  (phones could not install that over theirs).

Every metadata, smali and screen edit must match an exact count: a different client build stops the patcher instead
of producing a half-patched app. The code edits are applied only where the bytes match. The builder skips the work
when the newest build already matches the address, the base APK, the patcher version, the signing key and the runtime
bundle (and its file is the size its manifest records). A new build takes the place of the old file whole, together
with its manifest and `latest.json`, which are written beside them first: a stop that comes then (docker stop, Ctrl-C)
waits until all three are in place. Only one build runs at a time. Each run leaves its outcome in
`data/apk/out/build.json`, which the site, the admin pages and `./opendmtq doctor` read.

## The PC client

<p align="center">
  <img src="images/fig-pc-client.svg" alt="The PC client's parts: the installer, from the server's site set up for it or from a release, which run again opens, repairs, updates or uninstalls the PC client; the launcher, with its menu down the left, which signs in through client.php, keeps the server's app from /apk, sets the picture and the sound up, tests the connection, saves a report, shows My records and opens MY PAGE by a one-time link, and takes its own updates from the server's /updates/ before GitHub, only those the project signed; and the player: the server's app on the arm32 runtime, its picture on ANGLE over Direct3D 11 with the upscalers and anti-aliasing at the display's highest rate, its sound on WASAPI with a low buffer, mixed at 44,100 Hz as on a phone, its video, its glass overlay with the bar and the sound panel, and its broadcasts, which reach the server as a phone's do" width="100%">
</p>

The installer (`client/packaging/windows`, Velopack) puts the launcher and the player for Windows in the user's folder.
Run again, it offers to open, repair, update or uninstall the PC client, and Windows' Apps opens the same uninstall
(`setup_window.py`, `removal.py`). The launcher (`client/opendmtq_client`) is the person's side: it talks to the site
through `client.php` and `/apk` (above), keeps each server's app, and writes the player's settings into a file it starts
the player with. Each of its answers, and each update package it fetches, comes whole within its own time however a
server trickles it in (`server.within`: every read waits only for what is left of that time, the TLS handshake and the
headers too). Its pages run down a menu column on the left; each setting changes its own row only. The player
(`arm32/desktop`) is the game's side: the server's app on the arm32 runtime, its picture, sound, video, overlay and
broadcasts; its requests reach the server as a phone's do. What each does for a player is in [the PC
client](windows-player.md); how each works is below.

A setting changed on a page changes its own row and the rows that follow from it, in place, and an answer (a server
connected, a sign-in, a download that ended) changes its own card: the page is never drawn again whole. A drop-down
opens the launcher's own list under its box (over it near the screen's foot), its chosen row marked, a long list
scrolling by the wheel, the keys or a finger.

The two share two files beside the launcher's settings. `player-settings.txt` is the player's settings: the launcher
writes it at every change, and the player reads it at its start. The player's panels write their keys back into it (only
the keys they changed, in their places, as a new file renamed over the old), and the launcher takes them back when the
game ends, when its window comes to the front and as a command begins, before it shows or changes anything. A command
that keeps the launcher's settings reads them again first and takes over what another one changed meanwhile, wherever it
changed nothing itself: what `--set` changes during a game stays when `--play` ends with it. `last-game-sound.txt` is what
the player measured of the game's sound (shared or exclusive, the device's period, the time to the device's output, any
gaps), written every five seconds and at the end: the Sound page's Last game's sound card and `--status` read it.

Each of these files is written beside itself and renamed into place. What a full disk does not take leaves the file as it
was: a command says so and ends with 2, the window says so on its status line (from the guide in a dialog) and goes on,
and PLAY starts the game with the app and the settings there are. What a panel of the game's could not write it writes with
its next change, or as it closes.

Four of the launcher's parts reach past its own pages:

- **The connection test** (`connection.py`; the Online page's Test connection, and `OpenDMTQ-cmd.exe --test-server`)
  follows the way to the server a step at a time: the address, the name's lookup, the port, the answer as an OpenDMTQ
  server (`client.php?about`) and its certificate over HTTPS, the version, the sign-in, the game server's health, the
  broadcast state, the downloads by their heads, and the round trip. When nothing answers on the port, or another
  program does, it looks for a server on 8791 and the ports after it (over HTTPS with the old address's own authority),
  where a server moved off its old port answers ([the server's port](install.md#the-servers-port)).
- **The report** (`report.py`; Help's Save a report, and `--report FILE`) puts the launcher's and the end of the
  player's logs, the settings, the displays, the sound devices, Windows, the graphics cards and the last connection
  test in one zip, with the Windows user's name, every site ID, every server's address and name (by their forms and
  where the launcher writes them, whether the settings know them or not), its sign-in services' names, sign-ins, tokens, this PC's player id and
  the name a sound device is named after replaced by a word, and says what it left out.
- **The sign-in in the browser** (`browser_signin.py`, the page it ends on in `done_page.py`, the names it shares with
  the server in `sso.py`; a sign-in service's button, and `--sign-in-with`) listens on a free port of `127.0.0.1` alone,
  opens the server's `/opendmtq/sso/start` in the PC's browser with the S256 challenge of a verifier it keeps to itself,
  and takes its answer there: a code that works once, for that verifier alone, with the challenge as its mark (`state`).
  Any other program on the PC can ask the same port: what has no such mark is refused, a code the server has no sign-in
  for leaves the wait open, and a connection that says nothing is let go after three seconds, or for the next one while
  32 are open. The code and the verifier go to `client.php?sso`, which answers as `client.php?signin` does. Neither is
  logged or kept, no token of the service's ever comes to the PC, and nothing listens once the sign-in ended, was
  cancelled or ran out.
- **My records and My page on the site** (`server.py`): the PLAY page's card asks `client.php?records` with the
  launcher's sign-in, and its button opens MY PAGE in the browser through a one-time link (`client.php?link`).

### Updates

A launcher installed by its installer updates itself, and its player with it (`client/opendmtq_client/updates.py`). It
asks the server it plays on first, at `/updates/`, then the project's releases on GitHub, and goes no further than the
version its server hands out (or, from a server older than 0.11.0 that hands out none, than the server's own version):
launchers stay matched to their server, on a network with no way out too. It takes an update only from a release whose
checksums carry the project's signature ([below](#releases-and-their-signature)), fetches it into a folder of its own,
and checks it there before anything goes into the program's folder: the delta package when the version installed is the
one the release's delta starts from (the installed `Update.exe` puts the new package together from it), else the whole
package. A package is checked by its bytes against the checksums, or, put together from a delta package, by the files
it holds against the feed's `FilesSHA256`. Velopack then puts it in once the launcher has ended.

The server keeps the PC client's update of the version it hands out, the same files as the project's release, at
`/updates/` on its one port. With no server the launcher takes GitHub's latest release, a server that does not answer
sends it nowhere else, and **Check for updates** says where an update comes from.

An update goes in only when the release's checksums carry the OpenDMTQ project's signature, by the key built into the
launcher (`8ead95551a5d5d216dca12de20138465d4cfbcec48ec2b2611c9e49fc47b77d7`,
[a release's files](install.md#a-releases-files)):

- `releases.win.json`, the update feed, names the version and its packages. It must be the file the signed checksums
  sum, or the launcher says the update is not signed by the OpenDMTQ project and installs nothing.
- `opendmtq.client-<version>-delta.nupkg`, what changed since the release before, is what a launcher of that release
  downloads: checked against the signed checksums, then the launcher's own updater puts the new version together from
  it, and the launcher checks that what it made holds the files the release signed.
- `opendmtq.client-<version>-full.nupkg`, the whole update, is what every other launcher downloads, and one whose delta
  did not give the files signed (it says *The whole update is downloading* on the command line). It must be the file the
  signed checksums sum.
- `opendmtq-<version>-sha256sums.txt` and its signature `opendmtq-<version>-sha256sums.txt.sig` come right after the
  feed, before any package: without them no package of the release is downloaded.

Everything is downloaded into a folder of the launcher's own in Windows' temporary folder and checked there, before
anything goes into the program's folder: a package that is not the one the release signed is refused, said in words,
and the program stays as it was. The launcher's log says each step.

A launcher of 0.10.0 or older checks no signature: it takes the update its address gives, the project's releases on
GitHub, over HTTPS, checking only the hash the update feed gives. So it updates to 0.11.0 from GitHub as before, and
trusts GitHub's answer for what it puts in; from 0.11.0 on, every update a launcher takes is one the project signed,
whoever hands it out.

The server hands out the updates of the version of the installer it hands out (`tools/opendmtq_tools/client_updates.py`,
`server/portal/updates.php`): its own release's, from beside its code in a release's tools image, from
`data/apk/pc-client-updates` (a host install's kit, or put there by hand), else fetched from that release. The app
builder checks them against the signed checksums and keeps them in `data/apk/out/updates`, described in
`data/apk/out/updates.json`; the site hands out only those files, without a sign-in.

### The player for Windows

The player runs the game's own 32-bit Android code, as the app does on phones that cannot run 32-bit apps: the
[arm32 runtime](../arm32/README.md) translates the game's ARM code (Dynarmic), and a small layer gives it Linux's system
calls on Windows. In place of Android's Java side, the player has its own stand-in for the classes the game calls. The
game draws with OpenGL ES, which ANGLE runs on Direct3D 11; on a computer with two GPUs (most gaming laptops) the
player asks NVIDIA's and AMD's drivers for the fast one, and its log names the GPU that draws the game at its first
frame. Its sound goes out through WASAPI, and its videos are decoded by Media Foundation. Its requests to the server go
out as a phone's do, asking for the server's answers compressed, which makes its lists of songs and scores many times
smaller on the way.

The launcher is Python with Tk, made into a Windows program with PyInstaller; Velopack installs it and updates it. The
launcher writes the player's settings into a file and starts the player with it (`--app` names the folder of the
server's app, `--settings` the file); the player writes the sound panel's changes back into the same file.

The launcher hands the language over in the settings file it writes before each start (`language=`).

**What a frame takes,** measured on a Ryzen 9 9950X with an RTX 4090 that stayed at its idle clock (225 to 590 MHz),
at 240 frames a second from 1920x1080 to 3840x2160: 0.2 to 1.0 ms of the graphics card (the most at 3840x2160 with
CMAA 2) and 1.5 to 3.4 ms of the game's main thread.

### The picture

The Screen page's settings, as the player carries them out (in short for players: [the
picture](windows-player.md#the-picture)):

- **Full screen or a window.** Full screen is a borderless window over the whole display, at the display's own pixels
  whatever its scaling. A window opens at three quarters of the display's height at 16:9, or at the size chosen. The
  game fills the window while its shape is between 4:3 and 21:9; a window of another shape, such as a display turned
  upright, has black around the game. Moved to a display with other scaling, the game draws at the new size. A window
  resized, or switched to full screen and back, has the game lay its screens out again for the new shape, as a start
  at that size does (the game takes its surface's size only as it starts; the player tells it the new one).
- **VSync on** (the default): each frame goes out on a refresh of the display the window is on, 60 Hz, 144 Hz, 240 Hz or
  another. A PC that is really behind, more than a quarter of its frames a refresh late through three checks of 2
  seconds in a row, takes every second refresh (120 frames a second on a 240 Hz display), then every third. It tries the
  faster rate again 5 seconds later, goes straight back when the try falls short, and waits twice as long before the
  next try, a minute at most. Some late frames, as the page before a song shows while the song loads (up to a tenth of
  them), and a pause of a tenth of a second or more, keep the display's rate.
- **A panel with a dynamic refresh rate.** Windows 11 runs a laptop's or tablet's panel set to its dynamic refresh rate
  ("Dynamic" in its advanced display settings: 60 Hz, or 120, 160, 165, 180 Hz and so on) at 60 Hz for every program
  that does not ask for more. The player asks Windows for the panel's boost while its window is shown, sees the panel's
  real refreshes (DXGI's v-blank virtualization off), and follows the rate they come at, measured every two seconds
  while they come steadily, so the game runs at the panel's full rate rather than 60. A display whose rate Windows gives
  exactly keeps it however late a busy computer wakes for its refreshes.
- **The frame limit:** the display's rate (the default), a number, or none. The page offers every rate up to the
  highest any connected display runs at: each display's highest rate among its modes at its current size, never only
  the rate it is in now, which Windows says is 60 for a dynamic panel while the desktop is still. The line under the
  display's rows names the rate the main display runs a game at, and the others'. The launcher's log says each
  display's rate now, its highest and whether its rate is dynamic, at each start. With VSync on, a limit that is a whole
  fraction of the display's rate, or within 10 % above one, keeps every frame the same length (60 or 120 on a 240 Hz
  display); another limit is held by the clock, with each frame still on a refresh (144 on a 240 Hz display).
- **VSync off:** frames go out as soon as they are drawn, evenly at the limit, which may be above the display's rate, or
  as fast as the PC draws without one. A little less delay, and the picture may tear.
- **The FPS counter**, off by default, is a small card of the overlay's glass, as the notice is: the frames a second as
  a figure in the launcher's wide face, FPS after them, and the mean frame time under them with ms after it, over the
  last second, twice a second. The two numbers stand right-aligned in one column and their units in the next, so that
  only digits change as they do. The figure is lime while the frames keep the display's rate (a frame for every refresh,
  give or take two in a hundred: from 235 at 240 Hz, from 59 at 60 Hz) and white below it or where the display's rate is
  not known; it turns lime once the frames have kept that rate for three seconds, and white again once they have fallen
  short of it for three seconds or at once when they drop clearly below it (by more than one in twenty), so that a rate
  at the edge keeps one colour. The rest is grey. In a song it stands in its corner, 8 pixels in at 720 lines, clear of
  the song's own controls: at the bottom right by default, over the play field's corner. **Position** moves it to
  another corner, kept while the counter is off: at the top left and the bottom left it stands 8 pixels right of the
  pause button and the column under it, at the top right under the row of the Q and MAX the song's pause screen shows
  there. In the menus it waits and shows in each song: every place near a corner of the menu screens holds something of
  the game's own on one screen or another (the player's name and level, the music list's tabs and grid button, a song's
  title and score, SELECT MUSIC, DOWNLOAD), and under the game's header at the right, the one place the music list, the
  downloads, a song's page and the result leave free, ALBUM's FAVORITE tab ends and the shop's panel begins just under
  it, measured on each of them at 16:9 and 4:3. With keyboard play off too: the hook on the game's input goes in all the
  same, with the same checks of the game's code, only to follow a song's start and end (it takes no key). Only where the
  game's code is not where the player expects it can the player not tell a song from the menus, and the counter stands
  at the right under the game's header throughout. The game stretches its screens to the window's shape (at 21:9 its
  buttons are wider than tall, at 4:3 narrower), and the counter keeps to its buttons' narrower side: in a window
  narrower than 16:9 it is a little smaller, so that it covers no more of them there than at 16:9. Its units and frame
  time are never set smaller than 10 pixels, so that in the smallest windows (a 960x540 window, or 640x360 at 150 %) its
  card is a little larger than its share. A top left set by a launcher before 0.9.3, which wrote it whether chosen or
  not, reads as the default; another corner set then stays. It counts the frames the player shows: a steady 60 reads 60,
  and only a whole second without a frame reads 0. It shows from the game's first frame and hides while the game holds
  still. Drawn apart from the game's picture, it costs the game nothing, and the broadcast does not show it.
- **The render scale** draws the game at a share of the window's pixels (100 % down to 50 %), stretched to fill it:
  lighter for the graphics card, and softer. The share keeps the window's shape exactly where its size has fine enough
  steps (1920x1080 is 120 steps of 16x9): 67 % of 1920x1080 is 1280x720, so the game lays itself out as it does at full
  size, its parts where they belong.
- **The upscaler**, below 100 %: how the smaller picture reaches the window's size. **AMD FSR 1** (FidelityFX Super
  Resolution 1, the default) enlarges it with its edge-adaptive filter (EASU) and sharpens the result (RCAS, at AMD's
  sample's 0.25 stops). **NVIDIA NIS** (Image Scaling) enlarges in one pass with its edge-adaptive filter, with no
  sharpening added: the SDK's default of 50 % drew rims around the game's text and lines. Both are spatial: they need
  only the finished picture. **Bilinear** is the plain stretch of the window's surface. At 100 % no upscaler is used,
  and the row is not shown. Measured against 100 % on the game's words in a 1280x720 window: bilinear keeps 0.93 of
  their sharpness at 85 %, 0.90 at 75 %, 0.81 at 50 %; FSR 1 and NIS keep them as sharp (1.02 to 1.07), NIS a little
  nearer to 100 % at 85 and 75 %, FSR 1 as near at 67 % and nearer at 50 %, where a slow graphics card needs it most.
  Each costs under 0.1 ms of an RTX 4090 a frame. A launcher before 0.11 kept Bilinear without being asked: it reads
  as FSR 1 unless Bilinear was chosen.
- **Anti-aliasing** smooths the jagged edges of the game's shapes. **CMAA 2** (Intel's Conservative Morphological
  Anti-Aliasing 2) smooths them over the finished picture and keeps text and thin lines sharp; it runs on compute
  shaders (OpenGL ES 3.1), and where the graphics card has none the player uses SMAA instead and says so in its log.
  **SMAA** (SMAA 1x, Ultra preset) smooths them with three light passes over the finished picture. The game's pictures
  are filtered images, soft at their own edges already, so either changes little: measured on the same frames of its
  music list, the frame as the game drew it against the frame shown, CMAA 2 changes a fifth to a third of the strong
  edges (1 to 5 % of the pixels), its words within 2 % of their sharpness, and SMAA 9 % of the pixels, three tenths of
  the edges, its words 5 % softer; the difference shows on the diagonal edges of the game's frames, arrows and cards. On
  an RTX 4090 at 1280x720 CMAA 2 takes 0.1 ms of the graphics card a frame in the menus (0.3 to 1.5 ms over a song's
  video), SMAA under 0.1 ms. Off is the default: the game's picture as it drew it, at no cost. With an upscaler,
  anti-aliasing comes first, at the size the game draws at. MSAA, which 0.9 offered, is gone: it left the game's picture
  as it was, and a setting of `msaa2`, `msaa4` or `msaa8` reads as CMAA 2. Temporal methods (DLSS, FSR 2 and 3, TAA,
  DLAA) need what a closed game does not hand over (its motion vectors and depth), and frame generation adds delay: none
  of them is offered. Tried on the running game all the same, with the picture shifted by parts of a pixel from frame to
  frame: the frames before, added as they are, leave the line and the numbers trailing over the song, and held to the
  colours around each point they leave no trail and soften the notes' rings and the song's video instead. The steps that
  are left at an edge are in the game's own pictures, stretched, which no anti-aliasing takes away, and neither does
  drawing at twice the window's size and bringing it down (the tilted cards of the music list apart): **HD textures** do.
- **HD textures** make the game's pictures larger where they are stretched. The game's pictures were drawn for 720 lines,
  and reach the window of a 4K display stretched 2 times (menus, gear), 3 to 4 times (jackets), 5 times (notes) and 8
  times (a song's video), at 1440 lines two thirds and at 1080 half of that. Their compression for phones, in blocks of
  four by four, shows as stairs at every slope. How it is done, in a window of 800 lines or more (a smaller one shows
  the pictures as they are):
  - **Pictures** (`src/sharper.cpp`, `sharper_win32.cpp`, `picture_enlarger.cpp`): as the game uploads one, a copy goes
    to a thread of the lowest priority, which puts it through a small neural network for drawn pictures (Real-ESRGAN's
    `animevideov3`) in Direct3D 11 compute shaders, on a device of its own that Windows puts behind the game's. The work
    goes to the graphics card in pieces of one to two milliseconds, the newest picture first, and stops while a song is
    played. See-through pictures go through over black and over white, which gives their edges back without a rim, and
    each colour's level is put back after: only the edges are the network's. What comes out is twice as wide and high,
    with smaller levels, in BC7 (one line a block through its colours and alphas, or one for each where a note's rim
    needs two), and is kept in the game's data folder (`pictures`, 1.5 GB at the most, the least lately used first to
    go) under a name made from the picture's own bytes: a server's own jackets and an update's new pictures are made
    when they are first seen, and nothing has to be downloaded. The game's thread then uploads it one level at a swap,
    with a rest after each of nine times what it took, and binds it wherever the game binds its own. A level goes whole:
    ANGLE fetches a level back from the graphics card before it writes a further part into it, so that the same picture in
    parts takes ten times the thread's time. It starts at its level of the game's own size (`GL_TEXTURE_MIN_LOD`) and
    comes to its finest within a quarter of a second: in a list that scrolls by, nothing jumps. A picture the game writes
    in parts or draws into (a font's letters) stays its own. The network's weights in the repository are the authors' own
    as 16-bit floats, made from the file they publish by `arm32/tools/pack_weights.py`.
  - **A song's video** (`film.cpp`), 512x256 at 30 frames a second, goes through three smaller networks (Anime4K's
    Restore VL, then its Upscale x2 VL and M) in OpenGL ES, on the game's own thread, frame by frame: its thirty passes
    are shared out over the swaps of the next 16 milliseconds, and its brightness comes out at 2048x1024: three fifths
    of it theirs, the rest the video's own, stretched. They were taught drawn lines, which stay crisp at that share;
    whole, they put a second edge into what a video shows blurred or moving fast. The programs are made once on a PC by
    a thread with a display of its own, and kept beside the pictures. Before the first video each pass is timed on the
    graphics card; where a frame of the video would take more than 5 ms of it, the video stays as it is. A card that gets
    busy in a song has the rest of that video play as it is, and the next one is tried again. The change from one video
    frame to the next which the motion does not explain, measured over nine videos, is 1.03 to 1.2 times the video's own
    while its detail is 1.1 to 1.3 times it: what is redrawn does not flicker by itself.
  - **The room for them** (`card_room.h`) is measured, never guessed from a card's name. Once a second the player asks
    DXGI what Windows gives the game of the graphics card's memory and what it takes, which Windows makes smaller when
    another program wants memory, and how much of the PC's own is free. A larger picture comes only where it fits with
    an eighth of that to spare (192 MB to 1 GB), for the game's next scene. When the game is over its share at two looks
    in a row, or the PC has hardly any memory left, all of them go at once, and they come back after ten seconds of room
    for them and as much again, not in a song and three times at the most. One that the card refuses though it fits by
    these numbers leaves the game's own in its place and is tried again in the same way, three times at the most.
    Where Windows gives no number (0, or no answer), the card's size stands in: three quarters of its own memory, or half
    of what a processor's graphics may take, less 500 MB for the game and what the larger pictures have.
    Windows' software renderer, in the place of a graphics card, gets none. A folder that cannot be written to, a full
    disk (under 1 GB free) or a folder deleted while the game runs leave the pictures of that game in its memory alone,
    and the next game makes them again; a file cut short, of another way of making them or of another player that writes
    it at the same moment is made anew. The player writes what came of it beside the settings file
    (`last-game-picture.txt`), for the launcher's Screen page and `--status`.
  - **Off and on** while the game runs: the launcher and the picture panel write `hd_textures` into the settings file,
    and the player follows it within a quarter of a second: the larger pictures go from the graphics card and the
    video's networks with them, or they come back from the folder.
  - **What they cost**, measured in a song in turns with and without them (RTX 4090, a 240 Hz display, the PC busy with
    other work): without VSync, at a limit of 240, in 4K 225 to 240 frames a second in four runs with them (235 on
    average) and 227 to 240 in four without (235), at 1080p 240 in all four, 99 of a hundred frames within 4.6 to 4.8 ms
    with them; with VSync, 56 of 48,000 frames a refresh late with them and 65 without; no period of the sound late in
    any. A frame of a video takes 0.5 to 1.2 ms of the game's own thread and 0.2 to 0.6 ms of the graphics card (2.2 ms
    with VSync, where the card clocks itself down), over about four frames of the game. A picture takes 0.14 s of the
    card, once on a PC: 31 of them for the menus, about ten for a song. Putting them in the place of the game's takes 20
    to 55 ms of the game's own thread for a song, shared out over its loading screen. In a song they hold 260 MB of
    graphics memory and 130 to 290 MB of main memory, and the folder has 207 MB after the menus and one song. A
    broadcast and a replay have them too, at the same cost: a recording of the same song is 86 MB with them and 84
    without at 1080p60, 26 and 26 at 720p30, the encoder takes 1.1 and 1.2 ms for a picture, 0.6 and 0.5, and no more
    pictures are left out.
- **Brightness, contrast, saturation and gamma** (`picture_colour.h`) are one pass over the finished frame, after the
  upscaler and the anti-aliasing, and no pass at all while the four are at 0. Brightness and saturation work on light
  (the encoded values to the power of 2.2), contrast and gamma on the encoded values, all but the saturation on the
  strongest of a point's three channels with the other two in its share, so that a hue stays; each is a curve from 0 to
  0 and from 1 to 1, so that black stays black and no bright note runs into the white. Half a level of a fixed pattern's
  noise keeps the result's steps from showing as bands; the game's frame has 8 bits a channel, so that levels pulled
  apart in a dark gradient are softened by it and not filled. It comes after the broadcast's and the replay's picture,
  which keep the game's own colours (the four are for the display they are set on), and what the player draws over the
  game is in a window of its own above it. The launcher's still is the same arithmetic over a drawn scene
  (`client/opendmtq_client/picture.py`), and the player looks at the settings file four times a second: a running game
  follows the sliders, the launcher's and the ones of its own panel. On a display in HDR, Windows shows the game as it
  shows any other program of the standard range, and the four stay within it; a display of a wide gamut without colour
  management shows every colour stronger, which a saturation below 0 takes back.

Measured on a 240 Hz display (4K, RTX 4090): 240 frames a second with VSync, none late in 480, in full screen at 100 %
and at 50 %; a limit of 120, 120.0 frames a second, none late; VSync off, 240.6 frames a second, 95 % of the frames
within 4.5 ms of their time; no limit, 733 to 965. How the passes draw:

With an upscaler or anti-aliasing, the game draws into a framebuffer of the player's own, of the size it draws at, which
stands in for the window's own framebuffer in every call the game makes that names or reads it (binding, reading,
invalidating and the questions about it), and the window's surface keeps the window's size. At each swap the player's
passes draw that frame to the window, the game's GL state saved before and put back after. The broadcast takes the
picture after them: what players see. The log says once what is in use (`the game draws at 640x360, upscaled by AMD FSR
1 to 1280x720`, `anti-aliasing: SMAA`), and what the passes took on the render thread over the first 600 frames. With
the player's stats on (`ARM32_STATS=1`), every 5 seconds a `stats: picture` line gives each pass's mean time a frame on
the render thread and on the graphics card (by `EXT_disjoint_timer_query`, which ANGLE has; with its timestamps the
game's own time on the graphics card too), the swap's whole cost, and how often the game made its context current.
`PLAYER_OFFSCREEN=1` has the frames drawn offscreen with no pass at all (a plain copy), to measure the redirection by
itself.

### The sound

On the PC the game's sound goes the way a phone's does. The game's OpenAL Soft would mix at 22,050 Hz on the only
device it can open there (Android's AudioTrack, as Windows has no OpenSL ES), so the player gives the game's context the
44,100 Hz a phone mixes at (`soundmix.cpp`, `openal_rate.h`). It keeps the music apart from the effects without
changing any of the game's code, by calls of the game's own taken over by name: in the menus by OpenAL's sources (a
streaming one is music, one of a whole buffer an effect), in a song by the game's score player (its background tracks
are music, the tracks the player plays are effects), each at its share. The player's mixer then takes the master volume
and the equaliser's three bands, and hands the sound to WASAPI with the low buffer by default (`mixer.cpp`,
`output_wasapi.cpp`, `sound_mix.h`).

The launcher's **Sound** page and the game's [sound panel](windows-player.md#the-sound-panel) set the same settings: a
change in either is the other's next time it looks.

- **Master**, the volume of the game, 0 to 100. Windows' own volume still applies.
- **Music** and **Effects**, each a share of the master, 0 to 100: the music is a song's background, the game's menu
  music and a song's preview; the effects are the sounds of the notes the player plays, and the menus' and the
  judgement's sounds. In a song the player tells them apart by its tracks: each of a song's tracks plays either in the
  background or under the player's notes, and its volume takes the music's or the effects' share. Outside songs the
  game's streamed sounds are its music and the rest its effects.
- **The equaliser** on the game's whole sound: Flat (no filter), Bass (+6 dB at the low end), Vocal (+4 dB in the
  middle, -2 at the low end, +1 at the top), Treble (+6 dB at the top), or Custom, its three bands as chosen: a low
  shelf at 120 Hz, a peak at 1 kHz an octave and a half wide and a high shelf at 6 kHz, each -12 to +12 dB. A raised
  band takes the same off the whole first, so the sound never clips where it was full; it costs about a microsecond of
  the mixer's 5 ms periods.

  A volume and an equaliser that move go to their new place over 5 to 20 ms, frame by frame, so nothing clicks where a
  control is moved or a panel sets one.
- **The device:** Windows' default output, which the game follows when Windows changes it mid-game, or one chosen. A game that
  starts on a PC without a device (a headset that is not on yet) is heard as soon as there is one.
- **Shared or Exclusive.** Shared plays alongside other programs' sound. Exclusive (WASAPI's exclusive mode) takes the
  device for the game alone and has the least delay, with buffers of the device's own period (3 ms on a device that
  has it); other programs are silent meanwhile, and the sound is shared when Windows does not allow it.
- **The buffer:** low, the default (Windows' low-latency mode at the shortest period the device has; a device without
  one gets the shortest shared buffer Windows gives it, 22 ms on the device measured, as normal's), normal (20 ms) or
  safe (50 ms). Measured through whole songs on Windows with a 192 kHz device while the PC was busy with other work,
  the time from the game's sound to the device's output, by the device's own clock:

  | Mode | Low | Normal | Safe |
  | :--- | :--- | :--- | :--- |
  | Shared | 29 to 36 ms (a 7 ms period) | 37 to 43 ms (10 ms) | 73 to 78 ms (10 ms, 50 ms buffered) |
  | Exclusive | 10 ms (a 3 ms period) | 31 ms (10 ms) | 61 ms (20 ms) |

  Two whole songs each, with no gap in any of them, neither the device running dry nor the game's sound falling
  behind. Alone with the low buffer the device has 6 ms in hand at the most. On a PC with little else to do it had no gap in four
  stretches of 58 seconds, with never more than 5 ms between two of its buffers. On one under heavy load (a song loading beside
  other programs' work) the device's driver took nothing for 36 and 40 ms in two of five stretches of 35 seconds, and 16 and 10 ms
  of that were silence, where every other buffer had none. Before that a sound waits for the game's OpenAL and the player's
  mixer, 5 to 10 ms: the next part says how, and what the game's judging has of it.
- **Last game's sound**, under the output's choices: how the last game's sound went as the player measured it, how it
  had the device (shared, shared at Windows' shortest period, or exclusive), the device's period, the time from the
  game's sound to the device's output, and the gaps (the device running dry, or the game's own sound falling behind),
  with a lime light when there were none and a yellow ring when there were. The player writes it beside the settings
  file (`last-game-sound.txt`) every five seconds and when the game ends; `--status` prints the same line. The device running
  dry is counted where the device came for a period of its sound and did not find it (`Supply` in `mixer.h`): the player knows
  when it takes its periods, from its own events, and what it has in hand.

A sound the game starts comes out of the device 38 to 48 ms later shared with the normal buffer and 38 to 47 ms with the low one,
from one start of the device to the next, measured from the game's own call to the device's own clock, and a song's sounds keep
within 3 ms of that (a standard deviation). Up to 0.13.0 it was 74 to 80 and 61 to 63 ms, and 6 ms. With the device alone it
is 20 ms with the low buffer, 33 to 35 with the normal and 57 to 59 with the safe one (41 to 42, 68 to 71 and 112 up to 0.13.0). What is
between the game and the device is this much:

- **The game's OpenAL** mixes 5 ms at a time, with one such block waiting. On a phone and before, it is 20 ms and one
  waiting: a sound then waited 20 to 40 ms in the library alone, each its own, and two notes of one moment came up to
  20 ms apart.
- **The mixer waits for a block that is late**, as a buffer of one block has nothing to spare: the game's thread has half of
  what the device still holds (20 ms at the most), runs where Windows runs audio, and on a computer that keeps up is there
  within microseconds. A game that stops writing is waited for once. That wait ends when it is to (`Bell` in `mixer.h`): a
  condition variable's ends with Windows' timer, up to 16 ms later, in which a device with 7 ms in hand ran dry and a hole
  in one sound became one in all of them. In the busiest run measured (three other programs on the same
  card, the picture at 20 frames a second) no frame of the sound was missing in three and a half minutes.
- **Room first, then the mix**: the mixer waits until the device has room for its period and mixes it then, so a sound
  started meanwhile is in it. A device held alone with buffers of three milliseconds has no time for that after its event:
  there the next buffer is mixed as soon as the last is in, as before.
- **Its periods are the device's**: whole buffers with the device alone, the short ones of Windows' low-latency mode, else the
  largest whole part of the audio engine's period that is 5 ms or less (3.3 ms on a device at 44.1 kHz, whose engine takes 441
  frames at a time: with 220 the delay went up and down by 5 ms every two seconds). They change with the device when Windows'
  output does in a song: a low-latency buffer holds hardly more than two of its own periods, and room for a longer one is
  there only when it is nearly empty.

The game judges a hit by its song's clock less 100 ms, which it allows for a phone's delay whatever the person set, and less
what they set as calibration. The sound comes sooner than that was set for, so the player moves the moment a hit counts best
by what the song's music gained, once for each song (`hit_moment.h`): 20 ms with the low buffer, 45 with the normal and 30 with the
safe one, and with the device alone 25, 35 and 50. Up to 0.13.0 the music came out 54 to 64, 84 to 91 and 94 to 109 ms behind the
song's clock, another place at each start of a song, as the library's 20 ms blocks fell; it is 39 to 48, 34 to 48 and 68 to 75 now.
With the device alone it was 41 to 48, 67 to 69 and 108 to 111, and is 19 to 20, 34 and 59. A hit counts against the music a person
hears as it did, give or take what one start differed from the next, with a calibration of their own or without, and what they
set in the game's options stays what it is there. Without a sound device the moment is the game's own.

A moment in which a computer is too busy for its sound does more than break it off: Windows' audio engine then goes on with
two or three of its periods more in hand, and every sound comes 13 to 30 ms later from there on, until the output is opened
anew (seen on Windows while other programs filled the graphics card, with every version of the player). The player knows
its delay from the device's own clock (`Delay` in `mixer.h`). When it has grown by 8 ms and more for a second, the output is
opened again in the game's next quarter of a second without sound, unheard: between two screens, before a song. Never while
a song's music plays, whose rest would go on ahead of its notes; there the music is taken ahead by what the output is later
(below), so that it is heard with its notes again within seconds.

A song's music is one sound of a hundred seconds and more, which the sound card plays by its own clock, while the notes
and the judging go by the computer's. The two are apart by some tens of millionths, and a moment in which the computer is
too busy for the sound leaves the music behind by that moment for the rest of the song. The game itself looks at this only
when the two are 100 ms apart, and then puts the music elsewhere at once, which is heard. The player compares the music's
place with the song's time once a frame and has the mixer play the game's sound a hair faster or slower until they agree
(`music_follow.h`): three parts in a thousand at the most, 5 cents, and towards that by 3 cents a second, which no ear
follows. A device Windows mixes at 44.1 kHz, the game's own rate, gets the game's samples as they are, until the first such
change of speed; from there on the same filter makes them, flat to 20 kHz and without a step. On Windows, over a song of two minutes, the music stayed within 0.3 ms of the song's clock from the
first seconds on; 30 ms lost at once are made up in some 20 seconds. The game's own look at 100 ms works on the PC too,
for what is further off than that.

The game mixes its sound at 44.1 kHz, as on every phone. On a phone the game's OpenAL opens its OpenSL ES device, which
mixes at that rate. A PC has no OpenSL ES, and the game's other device would mix at 22.05 kHz, cutting everything above
11 kHz: the player asks it for 44.1 kHz instead. Measured on a song under Wine: from 11 to 17 kHz within 2 dB of the
song's own sample against its 1 to 4 kHz, where 0.10.0's was about 35 dB down.

The game's songs are made as loud as they go, and the notes' sounds come on top: the sum goes over full scale hundreds of
times in a song (394 to 1,830 samples a minute and a half in the songs measured, 5 dB over at the most). The game's own
OpenAL cuts that off at 16 bits, a buzz 16 dB under the sound. On the PC it hands the player its sum whole, as 32-bit
floats, and the mixer turns it down around each peak, with no delay of its own (`Limiter` in `sound_mix.h`): the same peak
leaves 57 dB between the sound and its distortion, and sound that stays within full scale passes bit for bit.

The game's sounds of another rate than its OpenAL's 44.1 kHz are the menus' music and the notes' sounds of some older songs,
at 22.05 and 32 kHz. The music goes through OpenAL's cubic filter in place of its linear one. The notes' sounds the player
brings to 44.1 kHz through its own filter once, when the game loads them (`at_rate` in `mixer.h`): an
8 kHz tone in a sound of 22.05 kHz comes out alone, 85 dB over all else, where OpenAL at each play had it 17 dB over a fold
of itself with its cubic filter, and 8 dB with the linear one a phone's has.

### The overlay

- **Its size**: every piece is drawn at the game's own scale, as the game's words and buttons are (its area's height
  over 720 lines: 1.5 at 1080 lines, 3 at 4K), whatever Windows' scale is, so a small window gets small pieces and a
  display at 150 % has them cover no more of the game than at 100 %. They are never drawn below half their 720-line
  size at Windows' scale, so the bar's buttons stay large enough to hit; the smallest game area, 480x270 at Windows'
  scale, leaves them room. The game stretches its screens to its area's shape, across by its width over 1280 and down
  by its height over 720: the bar keeps the height's scale, as tall as the game's top row it covers; the handle and the
  FPS counter, which are never pressed and sit on the game's own corners, keep the narrower of the two, the handle in a
  window of any size and shape, the counter never below the others' floor. The pointer keeps Windows' own size.
- **Nothing of it is in the game's way**: the notice, the FPS counter and the handle let every click through to the
  game, and no piece takes the keyboard from the game's window (each is a window that never takes the focus; a click on
  the bar, a panel or the question gives the keyboard back to the game).
- **The glass**: the bar, its panels, the question, the broadcast notice and the FPS counter are frosted glass over
  the game, as Windows' own acrylic is made: the game's picture behind each, blurred and a little more saturated, under
  a charcoal tint, with a faint light at its top, a light edge and a soft shadow; in the game's own shapes, with its
  small corners, its bevel (a line of light along the top, of shade along the foot) and its green line along the bar's
  and the notice's foot. Their words keep 4.5:1 against the light behind them: where the game is light under the words,
  the tint deepens there. With none of them up, the glass costs the game nothing. The words are set in Pretendard
  (titles and buttons bold; the notice's second line, the FPS counter's units and frame time and the panels'
  values and bands' frequencies semibold, the small grey ones never under 10 pixels) and the FPS counter's figure in the
  launcher's wide face, both of which the player carries in its
  `fonts` folder. The wordmark is a picture for each of the overlay's scales from 1 to 4, drawn by the launcher's own
  code (`arm32/desktop/assets/make_wordmark.py`) and carried in the player's `images` folder: at those scales it is
  drawn pixel for pixel, between them the next larger is drawn down, and below 1 the first one is.

The bar, its handle, its panels, the question before quitting, the notice, the FPS counter and the pointer are
drawn by the player over the game's window, each a window of its own whose picture a thread of the overlay's makes on
the CPU; the UI thread, which stamps the game's keys and clicks, only hands the finished pictures to Windows. For their
glass, the render thread reads the rectangles of the frame behind them as it goes to the window (after the passes), at
half and then a quarter of their size (each pixel the mean of 4 by 4 of the frame's), into a pixel buffer that a later
frame copies out once the graphics card is done, so nothing waits for it. It reads at most 20 times a second while a
piece is up, and once while the game holds still; a piece waits a moment for its first read, and where none comes it is
its plain tint, nearly solid. With the stats on, a `stats: glass` line every 5 seconds says what that took the render
thread a frame, and a `stats: overlay` line what the pictures took their thread and the UI thread.

A PC has no phone's buttons around the game, so a bar of frosted glass comes down across the top of the game:

- **How it comes:** when the pointer rests a moment at the game's very top edge, or on the handle with its button up;
  when a finger or a pen taps the handle, or holds still on it or at the top edge for half a second; or when a press of
  a finger, a pen or the mouse is drawn down from there. A press drawn down pulls the bar out with its foot at the press
  and, let go, the bar settles down when it is out at least half way or was flicked down, and goes back up otherwise.
  The press that brings the bar never reaches the game; a tap at the top edge beside the handle, a click of the mouse
  there or on the handle however long it is held, and a press that moves across or up are the game's after all, from
  where and when they came down.
- **In a song** none of this happens unless the game has had no click, touch or held note for a second and a half:
  every tap at the top of a song plays the song at once, and a pointer on its way to the window's title bar brings
  nothing.
- **By itself** it comes down for 3 seconds when the game's picture first shows (not during its black start) and after
  each switch between a window and full screen, so that a player sees where it is.
- **How it moves:** it slides down out of the game's top edge, its foot first, and back up into it, in about a fifth of
  a second each way and in step with the display's refreshes, never over the window's title bar; with Windows' animation
  effects switched off it comes and goes at once. It stays while the pointer is on it and goes up soon after the pointer
  leaves, so it never sits on the game's own controls at the top while they are used; a pointer that comes back while it
  goes up turns it back from where it is. In a song, the broadcast notice and an FPS counter at the top left move down
  with the bar's foot and back up with it; under the header of the game's menus, where they stand there, the bar never
  reaches them. It is tall enough to cover the game's own X at the top right of its song and music screens whole.
- **What is on it:** on its left the OpenDMTQ wordmark as the launcher's menu column draws it; on its right five buttons
  in the launcher's own shape and depth (two corners cut, raised, sunk while held): **Picture** (a display and the
  word), **Sound** (a speaker and the word), **minimise** and **full screen** (or back to a window) as secondary
  buttons, quiet metal with a lighter plate under the pointer, and the **X** that quits as the main button, in the
  launcher's lime from the start so that it is seen at once. A finger works every button as the mouse does. A button
  acts only when let go where it was pressed, as the bar stood when it was pressed: one pressed while the bar is still
  sliding down acts too. Minimise holds the game still, and the taskbar brings it back with the bar up.

**The handle** is the game's green line along its top edge at the centre, with a small tab of glass hanging from it in
the lean of the game's own tabs and a chevron pointing down in the tab: the bar comes down from here. With the pointer
on it the line and the chevron turn lime and the tab grows deeper. The pointer resting on it brings the bar down: on its
line, on its tab, or beside the tab within the room the header leaves there (12 pixels either side of the centre in a
1280x720 game, down to the deeper tab's foot); the handle goes down with the bar's foot and fades, and comes back up
with it. The handle and the place the pointer rests on are as large as the game's own header leaves room for at its top
centre (the handle 26 by 19 pixels in a 1280x720 game; both in proportion to that header in a game of any other size or
shape), so neither covers any of the game's words or buttons on any screen. It shows once the game's picture is up, and
goes while the bar is down, while the question or a notice in a song is up (in the menus a notice stands under the
game's header, well below it) and while the game holds still.

The bar's **Sound** button opens a card of glass under the bar at the game's right side: **Master**, **Music** and
**Effects** as sliders of 0 to 100 %, then the **Equaliser**'s presets (Flat, Bass, Vocal, Treble, Custom) and its three
bands, **Low** (120 Hz), **Mid** (1 kHz) and **High** (6 kHz), as sliders of -12 to +12 dB. A slider follows the mouse
or a finger from wherever its row is pressed, and every change is heard at once; moving a band makes the equaliser
Custom from the preset's bands. What it changes is written to the PC's settings when the slider is let go, only the
keys changed, so the launcher's **Sound** page shows it, and the next game keeps it. The bar stays down while the panel
is open; the Sound button again, a press on the game, minimising or the question close it. A broadcast notice shown
meanwhile stands beside it, and an FPS counter it would cover hides until it closes. The panel keeps within the game at
every window size and scale. [The sound](#the-sound) says what each control changes.

**Picture** opens the other card, one at a time in the same place and of the same parts: **HD textures** off or on, and
the picture's four colour sliders with their middle marked, which holds a slider that is moved over it, and **Reset**
while one of them is away from 0. A slider's change is in the game's next frame and written to the settings when it is
let go, only the keys changed. While the card is open the player looks at the settings file four times a second, so that
it shows what the launcher sets beside it, and where HD textures are on and held back it says so in a line, where the
card has room for one.

**F10** gives the bar the keys, which the game has none of its own for: it brings the bar down where a finger could (in a
song only while nothing is played), or goes into the panel that is open. Left, Right and Tab go along the bar, Enter or
Down opens a panel, Up, Down and Tab go through its rows, Left and Right move a slider by one, Page Up and Page Down by
ten, Home and End to its ends, Enter and Space press a button, Esc closes the panel and then gives the keys back, and F10
gives them back at once. What has the keys wears the launcher's cyan ring. Every other key stays the game's, and the
lane keys that are held let go as the bar takes the keys; the pointer on the bar, a press on the game or another window
take them from it.

- **Quitting**: the X asks first, in a glass card over the game dimmed and blurred behind it: **Keep playing** as the
  launcher's main button, or **Quit the game** as its secondary, red under the pointer; so a click by mistake does not
  end a song. Its buttons too act only when let go where they were pressed; Left, Right and Tab move the choice (marked
  with the launcher's cyan keyboard ring), Enter takes it and Esc keeps playing. Asked mid-song (a song's first frame to
  its end, its own pause screen too), a line under the question says that quitting mid-song loses the song's record; in
  the menus, a song's loading screen among them, it asks without that line (where the game's code is not where the
  player expects it, the player cannot tell a song from the menus, and it asks without it; with keyboard play off it
  can). The card keeps within three quarters of the game's width and nine tenths of its height. The taskbar's Close
  window asks the same; on a minimised game it first brings the window back and lets the game draw itself again, so that
  the question stands over the game. The game holds still while it asks, as a phone's game does when its owner leaves it
  and as it does minimised: a song stops where it was, with the game's own pause screen after.
- **The window**: the game has a title bar to move it by and a frame to size it by, dark as the launcher's menu column
  (on Windows 11 in its very colours; Windows 10 dark where it can), and no buttons of its own: it is minimised, put in
  full screen and quit from the bar. A double click on the title bar does nothing.
- **The pointer** over the game is a dart in the logo's look: a chrome left face and a lime right face with a dark rim.
  While the button is down it is all lime and a little smaller. It is sized for Windows' scale, as Windows' own is.
- **A touch screen** is the player's first input, as a phone's screen is the game's. Windows' own touch feedback stays
  off the game (no circles under the fingers, no square for a press and hold, no right click for it), and in full screen
  a finger that comes in from the screen's edge stays the game's instead of opening Windows' panels. Each touch reaches
  the game as Windows takes it in.

**The broadcast notice**, and the others that come the same way: in the menus it stands under the game's header, where
it lies on none of the header's buttons and words, as the game's own windows stand clear of it; in a song at the top,
centred over the play field, clear of the pause button and of the Q and MAX of the song's pause screen.

### Keyboard play's presses

The game takes a touch screen's fingers once a frame, in its own input update, and judges the presses against its notes
in the same frame. [Keyboard play](windows-player.md#keyboard-play) takes that update's place in the game's table of
methods: the game's own update runs first, as always, then each lane key that is down gives the game one press, at the
place the game will judge the lane's next note (a repeat point at its group's first note, a drag along its curve), or
where the judgment line crosses the lane when no note is near. Three more of the game's methods say when a play starts
and when its song pauses or stops. The player first finds these methods and the fields it reads by their names, then
looks for the version of the game that has every one of the methods at its own place (`kClients` in
`arm32/desktop/keyboard_play.h`: 1.3.5 and 1.3.4, whose eight methods are the same code at other places). When none has
them all, keyboard play stays off and the log says which method is elsewhere, with the version that is nearest. With
keyboard play off (`keyboard=off`) the player puts the same hook in, with the same checks, only to follow when a play
starts and when its song stops or ends: the overlay knows a song from the menus by it (the FPS counter waits in the
menus, the notice and the question before quitting know a song). It then takes no key, reads no note and makes no press,
and the bar keeps the rule it has where nothing is known (a press at the top edge is the bar's only with the game
quiet), so that every press goes where it goes with no hook. With the stats on, a `stats: keyboard play` line every 5
seconds gives what the presses took a frame beside the game's own input update: on Windows 2 to 6 microseconds a frame
on average and 10 to 19 at the 99th percentile, the game's own update 2 to 3; under Wine 3 to 8 and 22 to 36.
`PLAYER_TRACE_KEYS=1` logs each press and the note it aims at, and at a song's end how the game judged its notes by
type.

## Start-up

`server/entrypoint.sh` (the image) and `host/opendmtq_host` (a host install) do the same before Apache starts:

- `server/game/bin/setup-db.php` prepares the database, wherever `DATABASE_URL` says it is, under a lock the whole
  database shares (on SQLite a lock on `dmtq.db3.lock` beside the file, on MySQL and MariaDB `GET_LOCK`, on PostgreSQL a
  session advisory lock), so that parts starting together prepare it once: the second waits, then finds nothing to do,
  and a start killed while it holds the lock frees it at once (`src/data/migrate.php`).
  - On SQLite it first does what it did before 0.12.0 (`src/data/sqlite_upgrade.php`): a new file gets the game's two
    tables (`Member`, `Play`); every start adds what later versions need (`PlayLog`, `AchievementDate`, `LiveSwitch`,
    `LiveSetting`, `SiteUser`, `ApiToken`, the players' game state in `PlayerState`, `PlayerItem`, `PlayerUnlock`,
    `PlayerPurchase`, `PlayerBan` and `GameSetting`, the indexes, the keyboard's column `keys` on `Play` and `PlayLog`
    with 0 in every older row: where it or the game state cannot be added the server does not start, as every save would
    fail), merges a player's duplicate score rows on one chart (the best of each), caps scores a forged result left out
    of range, stores players' names that are no UTF-8 as UTF-8 (read as CP949 where they are that, else with U+FFFD in
    place of each bad byte), and picks the journal mode the disk allows.
  - On every database it then applies the versions of `server/schema/schema.json` the database lacks, each recorded in
    `OdqSchema`: version 1 (0.12.0) makes every table the schema has that is missing, on a database server all of them,
    and on SQLite takes in the files earlier releases kept beside the database ([Data](#data)); version 2 (0.13.0) adds
    the sign-in services' tables and the key their secrets are encrypted with; version 3 (0.14.0) adds the locks', the
    quests' and the mails' tables and counts each player's plays on each chart from the plays kept so far. A database a
    newer release prepared is left as it is, and the part does not start.
  - On SQLite it then runs the clean-ups: plays and purchases older than a year, and the sign-ins, links, tries,
    leases and jobs that ran out (`src/data/maintenance.php`; on every database the worker runs them once a day).
  - Last, it notes the address this start serves (`ServerState`'s `address`): a start at another address than the last
    notes the move (`address_moved`), and the site's download page tells players for a month to install the app built
    for the new one.
- The live broadcasts' window (`data/state/live`) starts empty, and every stream the database says is on air ends; the
  recordings stay. Only where the live view runs (`ROLE` all or live).
- On SQLite a small process keeps one database handle open while the server runs, so that closing a request's handle
  does not fold the write-ahead log back in each time. A database server has no such file.
- An asset part (`ROLE=assets`) touches no database at all.

The image's start script also writes Apache's door settings for this install: whether the edge's doors are there, the
admin pages and their API on the one port (passed to `ADMIN_URL` from anywhere on a local network address, sent to
HTTPS where it works, and on an exposed server from the server PC only, [below](#security-model)), and the time zone
PHP's dates follow.

The admin pages, at their own start, prepare the database as the server's start does (`setup-db.php --migrate-only`,
whichever part comes first), write the owner's sign-in for the players' site into it (`ServerKey`'s `owner`, the ID and
password of `.env`), and keep their own sign-ins there (`AdminSession`, the cookie's key in `ServerKey`), so that a
restart signs nobody out and every copy of them takes the same sign-ins. The keys the parts need (the site's cookie, the
admin pages', the internal key that signs one part's look at another's figures) are made with the database by its
migrations, and every part reads those; a part that finds one missing makes it once, and every other part reads that one.
No part adds a key to the data while it runs, so a canonical dump taken at any time after the start is the same.

Before any of this, the command line's `up` and a host install's start move a server set up on port 80 before 0.11.0
off it, as `port` moves a server, and note the move in `port-moved.json`, from which the start, `status` and the Server
page each say it once ([the server's port](install.md#the-servers-port) says where it goes and what changes with it).

## The services

The server is parts that share nothing but the database, their volumes and HTTP, so that each can run, restart and,
with a database server, run as several copies on its own. One PC runs them together, as it always did: one Apache with
every part of the server image (`ROLE=all`, the default; `api`, the Helm chart's name before, is the same), and the
admin service with the worker inside it. The Helm chart with a database server runs each apart
([Kubernetes](kubernetes.md#with-a-database-server)).

| Part | Answers | Runs as | Copies |
| :--- | :--- | :--- | :--- |
| router | The one port, HTTPS, and which part each path goes to | nginx: Compose's `edge`, the chart's `router` | 2 or more on Kubernetes |
| game | `/DMQ/rpc`, `/api/`, `/accounts/`, `/apps/`, `/members`, `/product/`, `/inspection/status.json`, `/score` | the server image, `ROLE=game` | any |
| site | `/`, `/opendmtq/` but the admin pages, their API and the live media, `/apk`, `/windows`, `/updates/`, `/thumbs`, `/ca.crt` | `ROLE=site` | any |
| live | `/live/state`, `/live/upload`, `/live/end`, `/opendmtq/live-media.php/` | `ROLE=live` | 1: its window is its own files |
| assets | `/DMQ/Songs`, `/DMQ/Patterns`, `/viewImg`, `/patch`, `/static` | `ROLE=assets`, which asks no database | any |
| admin | `/opendmtq/admin`, `/opendmtq/api`, `/opendmtq/sso/` | the tools image | any |
| worker | The webhooks' messages, the daily backup, the clean-ups, the cache's figures for the admin pages | the tools image: inside the admin service (`WORKER=inside`), or `python3 -m opendmtq_tools.worker` on port 8001 | 1, working only while it holds the `worker` lease |
| builder | The app, the PC client's installer and its updates | the tools image, at every start or as the chart's Job | one build at a time, by the `build` lease |
| migrate | The database's versions | the server image's `setup-db.php --migrate-only`, as the chart's Job before an install or upgrade | |

The image's start writes `roles.conf` (`Define OPENDMTQ_ROLE_GAME` and the others), and `site.conf` keeps each part's
paths inside its `<IfDefine>`: a path of another part answers 404 there, a bare visit included, as the router never
sends one. Every server part answers `/opendmtq/health`, `/opendmtq/ready` and `/opendmtq/metrics`
([monitoring](monitoring.md)).

Everything two processes shared in files beside the database before 0.12.0 is a table now, so that any copy answers any
request, and a pod that is replaced loses nothing: the admin pages' sign-ins (`AdminSession`), the limits on wrong
passwords at every door (`SignInTry`), the jobs (`Job`, so that any copy answers `/jobs/<id>`) and what a form's next
page shows once (`ShownOnce`), the one-time links (`OneTimeLink`), the keys (`ServerKey`), the notice, the address
records and the pages' own settings (`ServerState`), the record of changes (`AuditLog`), who is on air (`LiveSwitch`'s
`stream_at` and `stream_ended`, which the live view writes) and the recordings' limits (`LiveSetting`). One holder at a
time is a `Lease` row taken by one conditional update and renewed while held: `worker`, `build`, `songs`, `restore`,
`admin-job`, and one for each running job. A job's work runs in the copy that started it; a copy that stops leaves its
job's lease to run out, and the next look says the job stopped with it. The volumes that stay files: `content` (read
only), `custom` (the added songs and the overlay, written by the admin pages under the `songs` lease), `apk` (written by
the builder), `backups`, and the live view's recordings.

## The database

One SQLite file, `data/state/dmtq.db3`, by default, or the MySQL, MariaDB or PostgreSQL server `DATABASE_URL` names
([the database](database.md)), shared by the game server, the site and the admin pages.

- **One schema**, `server/schema/schema.json`, which both languages read: the tables in abstract types, their keys and
  indexes, and their versions (the migrations, [Start-up](#start-up)). It is rendered for SQLite exactly as
  `setup-db.php` made the tables before 0.12.0, the game's own type names kept; for MySQL and MariaDB with `BIGINT`,
  `MEDIUMTEXT`, `VARCHAR` keys and binary collations without padding, so that text compares byte for byte as SQLite
  compares it; for PostgreSQL with the code's names quoted in their case, `citext` for the case-free names and indexes
  that sort NULLs as SQLite does.
- **One data layer in each language**, every statement through it: `OdqDb` in PHP (`server/game/src/data/db.php`, on
  PDO) and `Database` in Python (`tools/opendmtq_tools/data/db.py`, on sqlite3, PyMySQL or pg8000), each giving rows
  back in SQLite's types. The code writes SQLite's SQL. On SQLite the layer runs it as written; on the other databases a
  rewriter (`sql.php` and `sql.py`, the same rules) turns the few forms that have no portable spelling into each one's
  (the names MySQL reserves, `max(a, b)`, `IS NOT`, `CAST(x AS INTEGER)`, `INSERT OR IGNORE`, the upserts,
  `COLLATE NOCASE`, the place of NULLs in an order), and the rest is written portably by hand.
  `server/schema/corpus.json` holds every statement of the code with its text for each database: a test renders each in
  both languages and compares, and `.github/sqlscan.py --write` makes the file again after a change.
- **Write transactions by what they keep apart** (`write(guard, work)`): a player, an account, the logins' numbering of
  accounts, the game's and the broadcasts' settings, the webhooks, a restore (which every other writer waits for), the
  migrations. SQLite keeps `BEGIN IMMEDIATE` on the whole file, as before; MySQL and MariaDB lock a row of `OdqLock` for
  the transaction, PostgreSQL an advisory lock; each statement reads what was committed before it. A deadlock, a lock
  wait or a serialization failure runs the work again, up to five times.
- **The rankings' change number** (`BoardStamp`, the number the kept boards were worked out at): on SQLite one row its
  triggers raise at every change of `Play`, `PlayLog` or `Member`; on the database servers 16 rows, of which the layer
  raises one at random once in each transaction that changed those tables, the number being their sum: MySQL and
  MariaDB with their binary log refuse triggers to an account without `SUPER`, and one row would hold each save back
  for the commit of the save before it.

The tables and their columns, in SQLite's types, as `server/schema/schema.json` makes them:

```mermaid
erDiagram
  Member ||--o{ Play : "best per chart, by guid"
  Member ||--o{ PlayLog : "every saved play, by guid"
  Member ||--o{ AchievementDate : "earned, by guid"
  Member ||--o| LiveSwitch : "broadcast switch"
  SiteUser }o--o| Member : "linked player"
  SiteUser |o--o{ ApiToken : "an admin's tokens"
  Member ||--o| PlayerState : "currencies and experience"
  Member ||--o{ PlayerItem : "items given, taken, bought"
  Member ||--o{ PlayerUnlock : "products a level unlock opened"
  Member ||--o{ PlayerPurchase : "purchases"
  Member ||--o| PlayerBan : "a ban"
  PlayLock ||--o{ PlayerOpen : "settled for one player"
  Member ||--o{ PlayerOpen : "songs, charts and items"
  Quest ||--o{ PlayerQuest : "progress, by round"
  Member ||--o{ PlayerQuest : "quests"
  Mail ||--o{ PlayerMail : "opened"
  Mail ||--o| MailPicture : "its picture"
  Member ||--o{ PlayerMail : "mails"
  Member ||--o{ SignIn : "the game's sign-ins, by puid"
  Webhook ||--o{ WebhookMessage : "its queued messages"
  Member {
    INTEGER id "no key: the game's own table"
    NVARCHAR nickname
    VARCHAR guid "the player id"
    VARCHAR puid "the platform's id"
    TEXT udid "the phone's device id"
    TEXT code "the transfer code"
    INTEGER slot_item1
    INTEGER slot_item2
    INTEGER slot_item3
    INTEGER slot_item4
    INTEGER joined_at "empty: before version 3"
  }
  Play {
    INTEGER pattern_id UK "the chart, unique with user_id"
    INTEGER user_id UK "the guid"
    INTEGER score
    CHAR grade
    CHAR isAllCombo
    CHAR isPerfectPlay
    INTEGER judgement "accuracy in tenths of a percent"
    INTEGER keys "1: the play that set the score used the keyboard"
    INTEGER plays "how often the player has played the chart, by plays a START began"
    INTEGER clears "how often they cleared it, by those plays"
    TEXT counted "JSON, the best of those plays where it is another, null: the row's"
  }
  PlayLog {
    INTEGER id PK
    INTEGER user_id
    INTEGER pattern_id
    INTEGER score
    TEXT grade
    INTEGER judgement
    INTEGER is_record
    INTEGER played_at
    INTEGER keys "1: played with the keyboard"
  }
  AchievementDate {
    INTEGER user_id PK
    INTEGER achievement_id PK
    INTEGER earned_at
    INTEGER counted "1: it opens locks, 0: only saves no START began earned it"
  }
  LiveSwitch {
    INTEGER guid PK
    INTEGER live
    TEXT token
    TEXT toast
    INTEGER changed_at
    INTEGER playing
    INTEGER pattern_id
    INTEGER play_at
    INTEGER toast_id "the waiting notice's number"
    INTEGER maint_seen "the last maintenance change told in the game"
    INTEGER mail_at "up to when the player was told of mails"
  }
  SiteUser {
    TEXT name PK
    TEXT pass "PBKDF2-SHA256"
    TEXT note
    INTEGER admin
    INTEGER created_at
    INTEGER signed_in_at
    INTEGER off
    INTEGER guid
    INTEGER signed_out_at "sign-ins made before it no longer count"
    TEXT admin_by "the sign-in service that gave the admin rights"
    INTEGER admin_until "when those end"
  }
  ApiToken {
    TEXT id PK "the token's first part"
    TEXT name
    TEXT scope "read or write"
    TEXT hash "SHA-256 of the token"
    TEXT admin "whose: an account, or the owner"
    INTEGER owner
    INTEGER admin_since "when that account was made"
    INTEGER created_at
    INTEGER used_at
  }
  PlayerState {
    INTEGER guid PK
    INTEGER mpoint "MAX POINT"
    INTEGER qpoint "Q POINT"
    INTEGER exp "the level comes from it"
    INTEGER unlimited "the player's own switch"
    INTEGER changed_at
  }
  PlayerItem {
    INTEGER guid PK
    INTEGER item_id PK
    INTEGER owned "1 has it, 0 taken"
    TEXT how "bought, given, taken"
    INTEGER at
  }
  PlayerPurchase {
    INTEGER id PK
    INTEGER guid
    INTEGER product_id
    INTEGER item_id
    TEXT currency "max, q or free"
    INTEGER price
    INTEGER paid "0 while unlimited"
    INTEGER at
  }
  PlayerBan {
    INTEGER guid PK
    TEXT reason "the game shows it"
    INTEGER since
    INTEGER until "null: until lifted"
    TEXT by
  }
  PlayerUnlock {
    INTEGER guid PK
    INTEGER product_id PK
    INTEGER at
  }
  PlayLock {
    TEXT kind PK "song, chart or item"
    INTEGER target PK "its number"
    TEXT mode "any or all of the rules"
    TEXT rules "JSON, the kinds of goals.json"
    INTEGER keep_played "1: who has a record there keeps it"
    INTEGER from_at "null: at once"
    INTEGER until_at "null: until taken off"
    INTEGER changed_at
    TEXT changed_by
  }
  ChartPrice {
    INTEGER pattern_id PK
    INTEGER point "MAX POINT a play costs, 0: nothing, null: the client's own"
    INTEGER changed_at "higher at each change"
    TEXT changed_by
    TEXT former "JSON, the prices before"
  }
  PlayerOpen {
    INTEGER guid PK
    TEXT kind PK
    INTEGER target PK
    TEXT state "open or told, empty for the hand alone"
    TEXT how "paid, quest, mail or rule"
    TEXT hand "open or closed by an admin, or empty"
    INTEGER at
  }
  Quest {
    INTEGER id PK
    TEXT place "weekly, game or level"
    INTEGER pos "in its place's line"
    TEXT set_key "the ready-made set it came with"
    INTEGER is_on
    TEXT words "JSON, both languages"
    TEXT goals "JSON"
    TEXT gifts "JSON"
    TEXT who "all, new or some"
    INTEGER since_guid "new: players numbered after it"
    TEXT players "some: their numbers, JSON"
    INTEGER level "of the level place"
    INTEGER from_at
    INTEGER until_at
    INTEGER made_at
    INTEGER changed_at
  }
  PlayerQuest {
    INTEGER guid PK
    INTEGER quest_id PK
    INTEGER round PK "0: once for good"
    TEXT counts "JSON, each goal's"
    INTEGER done_at
    INTEGER changed_at
  }
  Mail {
    INTEGER id PK
    TEXT set_key "the ready-made mail it is"
    TEXT words "JSON, both languages"
    TEXT gift "JSON"
    TEXT who "all, new or some"
    INTEGER since_guid
    TEXT players
    INTEGER notice "1: told over the game"
    INTEGER show_at
    INTEGER until_at
    INTEGER made_at
    TEXT made_by
    INTEGER withdrawn_at
  }
  MailPicture {
    INTEGER mail_id PK
    TEXT type
    INTEGER width
    INTEGER height
    TEXT digest
    TEXT data "base64"
  }
  PlayerMail {
    INTEGER guid PK
    INTEGER mail_id PK
    INTEGER opened_at
    TEXT how "game or site"
  }
  GameSetting {
    TEXT name PK "unlimited, start_mpoint, start_qpoint, start_level, each quest place's rule and turn"
    TEXT value
  }
  MemberNumber {
    INTEGER last "the highest player number handed out"
  }
  SignIn {
    TEXT access PK "SHA-256 of the access token the platform login handed out"
    TEXT puid "the account"
    INTEGER at "when the platform login made it"
    TEXT key "the key the game's login gave, which its game signs with"
    INTEGER guid "the player"
    TEXT play_token "the play its game started last, until a save pays for it"
    INTEGER play_pattern
    INTEGER play_at
    INTEGER prices_at "the newest change of ChartPrice its game was told of, 1 for none yet, 0 never told"
  }
  Webhook {
    INTEGER id PK
    TEXT url "the chat's address, a secret"
    TEXT kind "discord or slack"
    TEXT lang
    TEXT events
    INTEGER ok_at
    INTEGER fail_at
    INTEGER gave_up
  }
  WebhookMessage {
    INTEGER id PK
    INTEGER hook
    TEXT key "one event, once per webhook"
    TEXT event
    REAL next_at
    INTEGER tries
    TEXT claim "the process sending it"
    TEXT state "waiting, sending, sent, failed, dropped"
  }
  WebhookState {
    TEXT name PK
    TEXT value "what the loop knew at its last look that found something"
  }
  WebhookTop {
    INTEGER pattern_id PK
    INTEGER user_id "each chart's #1, as last seen"
    INTEGER score
  }
```

| Table | Holds |
|---|---|
| `Member` | One row per account and phone: the player's ids, the phone's device id, the name, the equipped items, and since when (`joined_at`: the first sign-in, or the last reset of the player's game state) |
| `Play` | Each player's best on each chart (one row, `Play_one` keeps it so), with the keyboard's mark of the play that set its score, how often the player has played the chart, and the best that counts for a lock where a save no START began set the row's |
| `PlayLog` | Every saved play, a year of them: the monthly rankings, the site's recent plays and new records; whether each was played with the keyboard |
| `AchievementDate` | When each player earned each achievement, and whether it opens locks |
| `BoardStamp` | The rankings' change number: what the kept boards were worked out at (one row on SQLite, 16 on a database server) |
| `LiveSwitch` | The live view's switch per player, the upload token, who is in a song, the notice waiting for the game and its number |
| `LiveSetting` | The owner's settings for broadcasts as a whole: whether there are any, what new players start with, the quality |
| `SiteUser` | The site's accounts, made on the admin pages; when an account last signed out everywhere else |
| `ApiToken` | The API's tokens, made on the admin pages: a hash of each, and the admin it belongs to |
| `PlayerState`, `PlayerItem`, `PlayerUnlock`, `PlayerPurchase`, `PlayerBan` | Each player's game state beyond their scores: the currencies, the experience, their own unlimited switch, the items given, taken and bought, what a level unlock opened, a year of purchases, a ban |
| `PlayLock`, `ChartPrice`, `PlayerOpen` | What is closed until a condition holds (a song, a chart, an item) with its rules, what a play of a chart costs where the owner set it, and what is settled for one player beside the rules: opened by a payment, a quest, a mail or by hand, or closed by hand ([Locks, quests and mails](#locks-quests-and-mails)) |
| `Quest`, `PlayerQuest` | The quests of the game's QUEST screen, in each place's order, and how far each player is with each, a row a round |
| `Mail`, `MailPicture`, `PlayerMail` | The mails of the game's MESSAGE, the picture the players' site shows in one, and who opened which, with the gift given in the same moment |
| `GameSetting` | The server's game settings: unlimited currency for everyone, what a new player starts with, and for each place of the QUEST screen how its line turns and where it stands |
| `SignIn` | The game's sign-ins, each account's newest eight: the SHA-256 of the access token the platform login handed out, the key the game's login gave for it, the player, and the play that game started last |
| `MemberNumber` | The highest player number handed out, one row: a new account takes the one after it, never a deleted player's |
| `Webhook`, `WebhookMessage`, `WebhookState`, `WebhookTop` | The Notices page's Discord and Slack webhooks, the queue of their messages, and what the sending loop knew at its last look that found something new (each chart's #1 among it): a look that finds nothing writes nothing |
| `PlayerDevice` | The kind of device each account last signed in from (Android or the PC client), for the Accounts page's list of players, and whether its app shows the words of locks, quests and mails |
| `OdqSchema` | The schema's versions applied to this database, one row each |
| `ServerState` | One named value a row: the site's notice, the address this start serves and the last move, the maintenance's last change, the pages' own settings (the daily backup, the figures and the logs), the database's own id |
| `ServerKey` | The server's own secrets: the site's and the admin pages' cookie keys and the internal key, and the key the sign-in services' secrets are encrypted with, made with the database by its migrations; the owner's site account and its last sign-out everywhere else |
| `AdminSession` | The admin pages' sign-ins: the SHA-256 of the session's id, whose, and until when |
| `SignInTry` | Refused sign-ins at each door (the site, the admin pages, the API), kept ten minutes, for the limits on wrong passwords |
| `OneTimeLink` | One-time sign-in links: the SHA-256 of the token, the account, where it leads, until when; taken by deleting the row |
| `ShownOnce` | What a form's next page shows once (a new account's password, a new API token), by the SHA-256 of its token |
| `IdentityProvider` | The sign-in services, in the order they are shown and asked: OpenID Connect services and directories (LDAP), each with its settings, the secrets it signs in with encrypted (AES-256-GCM, by `ServerKey`'s `secrets`), the pages it serves and who may sign in |
| `IdentityLink` | Whose account is whose at a sign-in service: the service's own name for the person, and the account here |
| `SignInFlow` | The sign-ins at a sign-in service under way, ten minutes each: the SHA-256 of what comes back with the browser, the nonce, the proof key and where the sign-in goes after |
| `SignInEvent` | The sign-ins through each service, for its page: when, at which door, who, and how it ended; 30 days of them |
| `AuditLog` | The record of changes (the Logs page's Changes), its newest 5,000 rows |
| `Job` | The admin pages' jobs, so that any copy answers for any: their state, times, log and outcome; every running one and the newest twenty that ended |
| `Lease` | One holder at a time for each name, until a time its holder keeps renewing |
| `OdqLock` | MySQL and MariaDB only: a row per guard that a write transaction locks |

`Member` and `Play` keep the names and types of the tables earlier DMTQ servers used, so their databases open
unchanged; `Play`'s one column more, `keys`, comes last, with 0 for every row that was there. On SQLite the
database runs in write-ahead mode where the disk allows it, tried first on a scratch file in the same folder:
a disk that cannot do it (a Windows drive under WSL, some network disks) stays in the older mode, which is slower.
`dmtq.db3-wal` and `dmtq.db3-shm` belong to it: `./opendmtq backup` and the admin pages copy the database with SQLite's
own backup, which takes in what they hold, where a copy of `dmtq.db3` alone, made while the server runs, can lack it.

A backup's database is always a SQLite file at the schema's version, from any database: on a database server one read in
one consistent view, every table a backup holds copied in its key's order (`tools/opendmtq_tools/data/move.py`). A
restore brings the backup's file to the release's tables by the SQLite path every old database takes (`setup-db.php
--snapshot`), then swaps it in on SQLite, or loads it into the database server in one transaction under the `restore`
guard; either way today's tokens, accounts, webhooks, sign-in services, sign-ins, broadcast switches and settings and
the tables a backup leaves out (the keys, the sessions) stay. A database with nothing of its own yet (no account,
player or play) keeps the backup's accounts, services and sign-ins instead, with any service made on it beside them. One
where no player's number was ever handed out (a new PC, the new database of a move by backup and restore) keeps the backup's
tokens, switches and settings too, and its webhooks where it has none. A token that was revoked leaves its id in `ServerState`
(`token_ended:<id>`), so that no backup brings it back. A service's secret that came from a server with another key cannot be read: it is asked for again. A move is a
snapshot of every table, a load into the new database, and the two databases' canonical dumps compared byte for byte
(`move.dump`: every table in its key's order, each row as JSON of its schema's types).

Whether the SQLite file is there, whole and the server's to read is one look (`tools/opendmtq_tools/data/sqlite_file.py state()`),
which a start, a backup, the repair, a restore and the deletion of the data all go by. It reads the whole file (`PRAGMA quick_check`).
A damaged file is never made a backup of, and is put beside the one that takes its place, never deleted.

A SQLite file whose tables are an older version's is kept as a backup before this release's first start changes it. Docker
Compose's `up` and `db migrate` and the host program ask for both at once before they prepare the database
(`opendmtq_tools.repair before-start`: the damage and the backup that puts the data back, or the backup just made). On Kubernetes
the api pod's last init container makes it (`server_data.py before-update`). One that cannot be made stops no start.
A host install's `restore` runs the Backups page's own restore outside the admin pages (`tools/opendmtq_tools/restore.py`),
so that it works while they do not.

## The cache

None unless `CACHE_URL` names a Valkey or Redis store ([the cache](cache.md)). PHP has a client of its own
(`server/game/src/data/resp.php`, persistent sockets of each Apache process, TLS, both time limits always set; no
extension the Windows zip lacks), and Python uses redis-py with no retries (`tools/opendmtq_tools/data/cache.py`). Every
key is `<prefix><the database's id>:<key>`. The store keeps what `odq_kept()` keeps in the run folder without it (the
month's boards and the site's totals and figures, each with the rankings' change number it was worked out at, made by
one copy while the others wait under a short `lock:` key), and who is on air or in a song for 15 seconds; the database
stays the only copy of everything else. What was worked out while a read of the database failed is kept in neither place:
the next request asks again. The run folder holds the hundred boards asked for last. A failure of the store is a miss: it
is counted, said in the log at most once a minute, and a marker in the run folder (`cache-away.<store>`) leaves the store
alone for 10 seconds, so that an address that stopped answering costs each process one connect's wait every 10 seconds.

## Monitoring

`/opendmtq/metrics` on every server part ([monitoring](monitoring.md)): each PHP request appends one line of what it
counted (its route and status, its time, the game's calls, sign-ins, saves, purchases, refusals, the data layer's
statements, transactions, retries and errors, the cache's looks) to a file of its process in the run folder, under a
lock; Apache's own log of every request goes to `metrics.php --log` through a pipe, for the files Apache serves itself
and every answer's bytes. A read of the figures folds the files into one base (`server/game/src/data/metrics.php`), so
the counts are exact across Apache's processes and through a graceful restart. The Python parts keep theirs in memory
(`tools/opendmtq_tools/metrics.py`); on one PC the site's answer fetches the admin service's figures, signed with the
server's internal key, and adds them. `server/schema/metrics.json` names every figure once, with its type, help line and
labels, for both languages and the Grafana dashboard (`deploy/grafana/make.py`).

## Security model

- Containers run as the invoking user's uid (33, www-data, when that is root), with no capabilities,
  `no-new-privileges` and a read-only root filesystem. The content is mounted read-only. Apache and PHP do not announce
  their versions.
- The stack publishes one port: `LISTEN_PORT`, 8791 on a new install or the first free port after it, on every interface
  (`BIND_ADDRESS` narrows it), held by the edge. It carries plain HTTP and HTTPS; HTTPS ends in the edge, whose
  certificate is signed by an authority the server makes for itself, limited to the server's own names
  ([internet.md](internet.md#https)). Only the edge holds the certificate's key, and no running container holds the
  authority's.
- The import opens the owner's archives with 7-Zip in a container of its own, which sees the folder it imports from,
  `data/content` and `data/apk/base`; the keys, the backups, the database and what phones download are hidden from it,
  and it has no network (compose service `importer`).
- The admin pages and their API have no port of their own: the server passes `/opendmtq/admin` and `/opendmtq/api` to
  the admin service on its one port. On a local network address they are open to the network. On an exposed server
  (`ADMIN_ON_PUBLIC_PORT=no`, which `./opendmtq expose` writes unless `--admin-public`) only the server PC's own visits
  are passed on: with Docker those that reach the server from the stack network's gateway, which Docker Engine uses for
  a visit to localhost (`ADMIN_LOCAL=gateway`, which the command line sets; under Docker Desktop and rootless Docker,
  which pass every visit that way, none, so that there an exposed server's admin pages are off without
  `--admin-public`), and on a host install loopback, which is all it allows for an internet address. Either way only a
  visit that carries none of the headers a proxy adds to say whom it passes on (`X-Forwarded-For`, `Forwarded`,
  `X-Real-IP`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `Via`) counts as the server PC's: a reverse proxy on the server
  PC passes on visits from elsewhere. No header a visit brings exempts it from the sign-in throttle, and the server drops
  any `X-Server-PC` a visitor sends. Once HTTPS is set up a plain-HTTP visit from elsewhere is sent to HTTPS; one to
  localhost stays on plain HTTP.
- What the server can and cannot tell apart there. With Docker Engine the stack network's gateway is where every visit
  that reaches the server's published port from the server PC itself comes from: a browser on it that opens
  `localhost`, a container of the same machine on any Docker network that opens the PC's own address or its network's
  gateway (Docker passes those on from the gateway too), and a TCP tunnel or stream proxy running on the PC (frpc, an
  nginx `stream` block), which adds no header and passes the internet's visits on from there. Each of them counts as the
  server PC's own visit, for the admin pages of an exposed server and for Play on this PC; a container that opens the
  server's own container directly comes from its own address, and a browser on the PC that opens its LAN address from
  that address, neither from the gateway. What keeps the admin pages to the server PC then is what runs on it: a visit
  from elsewhere reaches them only when a program on the PC passes it on, and the sign-in (the owner's ID and password or
  an account's, throttled per address and overall) stands before every page and every API call either way. A host
  install takes loopback alone for the server PC, where only a program on the PC itself comes from, a tunnel among them.
- Their API (`/opendmtq/api`) is passed on where they are, with a token on each request. Once HTTPS is set up, a
  plain-HTTP request to it is refused (`403 use_https`) and passed on nowhere: its token has gone out in clear already.
  The database keeps a SHA-256 of each token, compared in constant time; a token that works is never throttled, and
  wrong ones count with the sign-in throttle; a token works while its admin can open the pages ([api.md](api.md)).
- Sign-ins through a sign-in service (OpenID Connect, or a directory over LDAP) are the admin service's work for every
  door. The addresses a browser goes through (`/opendmtq/sso/start`, `callback/` with the end of a
  service's own return address, `open` and `out`) are passed to it from
  anywhere, also where the admin pages are kept to the server PC, as players use them; nothing else under
  `/opendmtq/sso/` is. A sign-in begins with a random state, kept as a hash together with a random mark in the browser's
  cookie, so that the address of someone else's finished sign-in signs nobody in, and comes back at that service's own
  address, so that no service gets a code that is another's; with a nonce and an S256 challenge; and
  ends within ten minutes, once. The service's ID token is taken only with a signature of the service's published keys
  (never `none`, never one made with a shared secret), for this server's client, from that issuer, within 90 seconds of the
  clock. No token of the service is kept. The services' secrets are kept encrypted in the database (AES-256-GCM, the key in
  `ServerKey`), and no page, API answer, log or backup shows one. The request logs leave the callback out, whose address
  has the service's one-time code.
- What a door gets of it: the admin pages a session, for an account with admin rights; the site a one-time sign-in that a
  page of this server posts to it; the PC client, which listens on its own PC, a code that only its own verifier turns
  into a sign-in (PKCE), within a minute. An ID and a password typed at a door go to a directory only where no account here
  has them: the owner's ID never, an account with a password here not unless it is linked to a directory. The site asks the
  admin service for that with a signature of the server's internal key over the question, at an address no proxy passes on.
  A service that does not answer keeps nobody else waiting: three visitors at most wait for one, everyone after them is told
  at once for ten seconds, and the owner's and the accounts' own passwords are checked before any service is asked.
- Sign-ins. The admin pages keep theirs in the database (`AdminSession`, by the SHA-256 of the session's id; the cookie
  signed with a key in `ServerKey`), so a restart signs nobody out, every copy of the admin pages takes the same
  sign-ins, and a sign-out ends one everywhere at once. The limits on wrong passwords count in the database too
  (`SignInTry`), at each door and from each address, so that two copies of the site or the admin pages give no more
  tries than one. A new owner's password, on the Server page or the command line, ends the owner's other sign-ins; MY
  PAGE's new password, new ID and Sign out everywhere else end the account's other sign-ins on the site and the admin
  pages (`SiteUser.signed_out_at`). A one-time sign-in link works once, within a minute, and the server keeps only the
  SHA-256 of its token. A banned player's accounts are refused at the site's and the PC client's sign-in, and a one-time
  link of one signs nobody in; an account switched off is told so at the site's and the PC client's sign-in, once its
  password is right.
- A webhook's address is a secret, as whoever has it can post to the chat: it stays in the database and leaves it only
  for the chat, and the pages, the API and the log of changes show it masked. One that leads to the server itself or its
  network link's own addresses (loopback, link-local such as a cloud's metadata address, the unspecified one, this
  machine's own on any of its networks, the game server's) is refused when it is added, and not sent to when its name leads there later: the name is looked up once for each message, and the
  message goes to the address that look found, so that a second answer cannot lead it elsewhere (through a proxy the
  system names, the proxy connects by the name).
- What comes from the project's releases is checked against the release's checksums, which carry the project's Ed25519
  signature ([below](#releases-and-their-signature)): the runtime for newer phones, the PC client's installer and its
  updates on the server before it uses or hands out any, and each update in the PC client before anything goes into the
  program's folder. A file that does not check out is refused, in words on the admin pages or the launcher, and what was
  there stays.
- The game's own protocol carries one thing per device, its device id, which the platform login trusts: whoever has a
  phone's device id signs in as its player, and anyone who reaches the port can make accounts. What follows a sign-in is
  that game's own ([the signature and the sign-in](#the-game-server)): the game's login takes only an access token the
  platform login handed out, its key is the sign-in's own, a chart's start, a save or a purchase is taken only signed with
  the key of a sign-in of the player it names, and a save earns once for the play its sign-in started. What the server
  cannot tell apart: a player's own game from a program that has their device id or reads their game's requests (the game
  speaks plain HTTP, and the login's reply carries the key), and a play their game made from a result made up and sent
  with their key; what anyone may read (rankings, a player's assets, a song list) stays open. `./opendmtq expose` puts the
  server on the internet ([internet.md](internet.md)).
- The figures (`/opendmtq/metrics`) answer the server PC and the local network's private addresses by default
  (`METRICS_FROM=lan`), only the server PC with `local`, and only an API token that reads figures with `token`; a token
  works from anywhere, a request a proxy passed on counts as neither the PC nor the network, and no label holds a
  player's name, id or address, an account's name, a device id or a token ([monitoring](monitoring.md)).
- The database's and the cache's passwords come from a file, a variable or the address, in that order, and the pages,
  the logs and the commands show an address without its password; a client certificate's key keeps its password apart,
  never in the address. A connection's encryption is one of four modes, `verify` checking the server's certificate
  against the owner's authority or the system's and its name ([the
  database](database.md#encryption-authorities-and-client-certificates)).
- The signing key's password is random per install and kept next to the key in `data/` (never tracked). keytool reads
  it from its environment, and the signer from a Java argument file only the server's user can read: neither has it on
  its command line, which every user of the machine can see.

## Releases and their signature

A release is laid out, checked and signed by `.github/release_assets.py` on the machine that holds the project's
signing key (`OPENDMTQ_SIGNING_KEY` names its file; it never enters the repository or GitHub), and made, checked and
published there by `.github/release.sh`, with `release.yml`'s steps ([CONTRIBUTING.md](../CONTRIBUTING.md#releases)). Its files carry what each is, the version, the
system and the architecture in lower case, and `opendmtq-<version>-sha256sums.txt` lists the SHA-256 of every other
file, the PC client's update feed and its packages among them. `opendmtq-<version>-sha256sums.txt.sig` is the project's
signature over that file's bytes: 64 bytes of Ed25519 as RFC 8032 defines it (`signing.py`, plain Python, the same
file in `tools/opendmtq_tools` and `client/opendmtq_client`, with the public key built in). Whoever hands a release's file
on, a server over plain HTTP, a mirror or a disk carried to a closed network, can change the file and the checksums
beside it, but not the signature.

The update feed (`releases.win.json`) gives the full package's `FilesSHA256` too, the SHA-256 of each file it holds by
name: a package Velopack puts together from a delta package holds the same files zipped again, so it is checked by its
files. The delta package (`opendmtq.client-<version>-delta.nupkg`) is made from the previous release's full package,
which the PC client's build is given (`OPENDMTQ_PREVIOUS_RELEASE`). A PC client of 0.10.0 or older checks no
signature: it updates from GitHub over HTTPS as it always did, and every update after that is checked.

The README's quick start and the install guide download a release's files from that release's own address
(`releases/download/v<version>/`, under the names above) and take the one-line install's script at its tag, so that a
line copied from them fetches what it says. `.github/doc_versions.py` reads every such line in the README,
CONTRIBUTING.md and the guides against the chart's version, and the files each names against the release's names and
the tree; the release commit runs it with `--write`, and the repository checks and the release's gates refuse a tree
whose lines name another release. The README's badges are files in `docs/images/badges/`, which `.github/badges.sh`
takes from shields.io once a release, so that the README loads nothing from there; the release badge names the chart's
version, under the same checks.

## Without containers

A host install (`host/install.sh`, then `./opendmtq setup`) and the Windows bundle run the same code with the same
`.env` and `data/`:

<p align="center">
  <img src="images/fig-host-parts.svg" alt="Without containers: ./opendmtq after host/install.sh, or OpenDMTQ.exe on Windows, passes the command to host/opendmtq_host, which prepares the start (the admin service's port, the database, the song list, the live window, the download key, Apache's configuration), starts Apache with PHP's module on the server's one port, 8791 by default, which passes /opendmtq/admin and /opendmtq/api on to the admin pages on waitress on a loopback port chosen at each start, with the worker inside them, the PHP keeper with SQLite and, once, the app builder with the PC client's installer and updates; it starts again one that stops, and restarts, stops or removes the server when the Server page asks; on Windows a job object ends them all with the window" width="100%">
</p>

- `host/install.sh` leaves a marker, `.host/installed`; from then on the repository's `./opendmtq` passes every command
  to `host/opendmtq_host`. Its commands are `setup`, `run`, `start`, `stop`, `restart`, `status`, `import`, `apk`,
  `runtime`, `password`, `name`, `port`, `host`, `backup`, `backups`, `restore`, `check`, `repair`, `delete-data`,
  `uninstall`, `service`, `db`, `cache`, `settings`, `metrics`, `signin`, `game` and `https` (which says the install answers on
  plain HTTP alone); the others (`up`, `down`, `deploy`, `expose`, `firewall` and the rest) are for Docker Compose only. On
  Windows the same commands are `OpenDMTQ.exe <command>` in a terminal, and a double click on `OpenDMTQ.exe` runs
  `setup`, then the server.
- `host/opendmtq_host` writes Apache's configuration at every start (`.host/run/httpd.conf`): the modules, the
  logs, one door on `LISTEN_PORT` with `server/apache/site.conf`, and the admin pages behind it. The folder variables
  point into `data/`.
- Apache runs with the system's PHP module (Homebrew's on macOS, the bundle's on Windows); the admin pages run on
  waitress on a loopback port of its own, which this program picks at every start (18791 or the next free one, never
  the server's own) and keeps in `.host/run/admin.port`, and which nobody opens (an `ADMIN_PORT` an earlier version wrote
  to `.env` is taken out at the start); the database keeper (on SQLite alone), the song list and the app builder are the
  same as in the image, and the worker runs inside the admin pages' program. The database's, the cache's, the figures'
  and the logs' settings in `.env` reach every program in its environment. If a program stops by itself, it is started
  again.
- There is no edge, so no HTTPS: the admin pages and their API are on the server's one port from anywhere for a local
  network address, and for an internet one from the server PC only, at `http://localhost:<port>/opendmtq/admin/`.
- The Server page's Restart, Stop and Uninstall leave `restart.request`, `stop.request` or `uninstall.request` in
  `.host/run`, which the host program's watch loop acts on (the uninstall once every program has stopped, keeping
  `data/` and `.env` when asked: `host/opendmtq_host/remove.py`). Its repair checks the program's own files against the
  install's list of them, `app/MANIFEST.sha256` in the Windows bundle (written when the bundle is made) and
  `.host/manifest.sha256` in a host install (written by `host/get.sh`), and puts back each it can from the install's
  release (`tools/opendmtq_tools/manifest.py`, `repair.py`). With Docker Compose and Kubernetes the page names the
  commands that do these instead.
- The setup pages (`tools/opendmtq_tools/admin/setup.py`) know they run on the server PC from `OPENDMTQ_HOST_INSTALL`,
  which the host program sets. They then look in the owner's folders, run the import as a job, and change the
  address: they write `PUBLIC_HOST` to `.env` and leave `.host/run/restart.request`, and the host program's watch loop
  starts every program again with the new settings (a build for the old address is stopped first; the builder then
  builds for the new one). The browser comes in by a one-time key: the host program writes `.host/run/signin.token`
  and opens `/opendmtq/admin/setup/start?key=...`, and the pages take it once, from loopback, within an hour.
- The logs are in `data/state/logs`: `access.log` (requests), `server.log` (Apache and PHP), `programs.log` (the
  other programs) and `host.log` (the host program's own, when it runs in the background), each kept to 3 files of
  10 MB.
- `host/install.sh` puts a Python environment and the pinned tools (apktool, uber-apk-signer, 7-Zip) in `.host/`,
  checked against the hashes of the copies that were tested.

## Data

| Path | Contents | Backed up |
| :--- | :--- | :--- |
| `data/content/` | What was imported: the client data and the song data, read only | No (import again) |
| `data/state/dmtq.db3` (and its `-wal`, `-shm`), or the database server `DATABASE_URL` names | Accounts and scores; the players' game state (currencies, levels, items, purchases, bans); the players' broadcast switches and the server's broadcast settings and recordings' limits (the admin Broadcasts page); the Notices page's webhooks and their queue, the site's notice and the maintenance's last change; the record of changes; and what the parts share ([the services](#the-services)): the keys, the admin pages' sign-ins, the limits on wrong passwords, the one-time links, the jobs, the leases | Yes, but the keys, the sign-ins, the tries, the links, the jobs and the leases (a restore keeps today's accounts, API tokens, webhooks, broadcast switches and settings; a server with nothing of its own yet, a new PC, takes the backup's accounts and webhooks) |
| `data/state/dmtq.db3.before-move-<time>` | A SQLite file that was there when a move brought the data back to SQLite ([the database](database.md#moving-the-data)) | No |
| `data/state/live/` | The live view's window: the last segments of each broadcast. Cleared at start | No |
| `data/state/live-rec/` | Recordings of broadcasts, up to the limits on the admin Broadcasts page | No |
| `data/state/logs/` | The request log the admin Logs page reads (three files of 10 MB), and a host install's other logs | No |
| `data/state/admin-cache/` | The admin pages' copies of the site's stylesheet, fonts and icon | No (fetched again) |
| `data/state/` beside the database | A move off port 80 (`port-moved.json`). Before 0.12.0 also the site's notice (`notice.json`), the owner's sign-in for the site (`owner.pass`, `owner-signed-out`), the admin pages' sign-ins and settings (`admin-sessions.json`, `admin-session.key`, `admin-settings.json`), the site's cookie key (`download.key`), one-time sign-in links (`signin-links/`), the address records (`address.json`, `address-moved.json`) and the record of changes (`changes.log`): the first start of 0.12.0 copies them into the database and reads them no more, and they stay for a return to 0.11 | No |
| `data/secrets/` | The passwords Docker Compose's own database and cache take (`db-password`, `cache-password`), a database password typed at the terminal or on the admin pages (`database-password`), and the authorities, client certificates and keys the database's and the cache's addresses name; readable by their owner only | No |
| `data/mariadb/`, `data/postgres/` | The files of Docker Compose's own database, when `./opendmtq db use` started one | No (a backup holds its data) |
| `data/apk/base/` | The owner's APK | No (import again) |
| `data/apk/out/` | Patched apps (`opendmtq-phone-app-<date>-android-<address>.apk`) with a manifest each, `latest.json` (the one the site offers), `build.json` (the builder's last run), the QR code, the PC client's installer (`OpenDMTQ-Setup.exe`, described in `windows.json`, handed out as `opendmtq-pc-client-<version>-windows-x64-setup-<address>.exe`), and its updates (`updates/`, described in `updates.json`) | No (rebuilt) |
| `data/apk/OpenDMTQ-Setup.exe` | The PC client's installer, where a server without one beside its code keeps it, with `OpenDMTQ-Setup.exe.version`: fetched from the release of the server's version (else the latest), again after an update and once a week, or put there by hand | No (the app builder fetches it again) |
| `data/apk/pc-client-updates/` | The PC client's updates of a release with its signed checksums, put there by a host install's kit or by hand for a server without internet | No |
| `data/apk/keystore/` | The signing key and its password | Yes |
| `data/apk/arm32/` | The arm32 runtime bundle | No (the app builder brings it back) |
| `data/custom/` | Added songs (`songs/`, `ids.json`) and hidden flags (`hidden.json`); the song list, `catalog.json`, the overlay and the site's jackets made from them | The songs and flags; the rest is rebuilt |
| `data/https/` | The server's certificate authority and certificate, with their keys (Docker Compose) | No (`./opendmtq up` makes a new authority) |
| `.env` | Address, the one port, passwords, the database's and the cache's addresses | By `./opendmtq backup`, for reference: a restore does not put it back |
| `data/backups/` | Backup archives (`opendmtq-server-backup-<time>-<why>.tar.gz`; backups named before still count), the newest of each kind kept ([how many](install.md#backups-and-a-new-computer)), readable by their owner only | |

hls.js, the live and recording pages' video player, is in `server/portal/hls/` (version 1.5.17 as published, Apache
License 2.0), served by the site (`server/portal`), and by the admin pages from a copy they keep. Video therefore works on a server
without internet. Beside it is `order-1.js`, the project's own: the PC client up to 0.13.0 sent pictures made from later ones without
the times they are decoded at, and hls.js then hands the browser a wrong order. It puts those times into each piece as it is fetched,
so old recordings play rightly too.

`server/portal/picture.js` makes the player's picture better on the viewer's graphics card, by WebGL 2. `live.js` loads it
with the first video, if the viewer has not turned it off: first as a worker, which asks for a graphics context and ends
(a browser's first one stops its drawing for a tenth of a second, on a busy computer for a whole one), then into the page.
That is done while the first seconds of the stream are fetched, and the video starts after it, a second later at most.
Each picture of the video (`requestVideoFrameCallback`) goes through a few passes onto a canvas that lies over the video:

1. Steps between the encoder's blocks and in dark gradients are evened, and the rest of the picture is left.
2. The ringing beside strong edges is calmed, lines are made even along themselves, and the colours, sent once for every
   four pixels, are drawn to the brightness's edges.
3. Shown at more than 1.2 times its size, the picture is mended and doubled by two small networks (Anime4K's). Only
   their brightness is taken, within what lies around each pixel, so that no edge gets a halo and no colour changes.
4. It is brought to the screen's own pixels (FSR 1's EASU, or a Catmull-Rom filter for a smaller size), sharpened by what
   the enlarging has cost, and spread over the screen's eight bits.

The first level does all of it, the second has a smaller network, the third none, which is where phones and tablets start.
A level shows only once the device has done a picture of it in time: under 45% of the time a picture has, at most 10 ms,
by the graphics card's own clock where the browser gives one, else by whether the card keeps up, and a quarter of that
time, at most 5 ms, of the page's. A level that takes longer for a second gives way to the next, and the last to the video
itself, until the page is opened again or the viewer chooses anew. Pictures that a viewer loses are counted too: where
more than 4% of the stream's were not drawn for eight seconds (or more than 16% for four), the video is shown alone for
four, and if it loses fewer by itself it stays alone. The video plays on under the canvas all the while; with the canvas
hidden the viewer has what the browser shows by itself, as in picture in picture, in a hidden tab, or when the browser
takes the graphics card away.

The site's pages name its stylesheet, scripts and icon with their versions (`style.css?v=<the file's time>`), and its
fonts and hls.js have theirs in their names: browsers keep all of them for a year without asking again, and an
upgrade's pages come with the new files' addresses. Asked for without a version, as the admin pages ask for the
stylesheet, they are checked at every page.

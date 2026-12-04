# Troubleshooting

For players and the server's owner: what a player can check on a phone or a PC comes first, then
[what the owner checks on the server](#for-server-owners).

## For players

What a phone or a PC can check. The rest is the server's: [tell its owner](play.md#when-something-does-not-work).

### The server's site does not open

The phone or the PC has to be on the server's network, the same Wi-Fi or the same router, unless the server is
reachable from the internet. Guest Wi-Fi networks usually keep devices apart. Open the address exactly as the server's
owner gave it, in Chrome or Samsung Internet. When it still does not open, the server's side is the owner's:
[the phone cannot open the server page](#the-phone-cannot-open-the-server-page).

### The sign-in is refused

The ID and the password are the ones the server's owner made for you, or the ones you set on [MY PAGE](play.md#my-page),
and the owner can give an account a new password. Where the page has buttons of other services, or says that a
directory's ID and password work too, the account is the one you have there, and its password is changed there; a
sentence on the sign-in page says why such a sign-in did not go through, and the owner sees the reason in full. After
too many wrong passwords the site says **Too many failed sign-ins**, and for how many minutes. The PC client signs in
with the same account, under the same limit. A player the owner has banned is refused with the owner's reason, and the
ban's end when it has one (**This account cannot sign in until ...**); the game then stops at its own **Network
connection error.**, with OpenDMTQ's notice **You cannot play on this server** and the same reason over it.

### The app does not download or install

- **The download page has no app:** with **The app is being built**, the page looks again by itself. **The app could
  not be built** and **There is no app for this server yet** are the server's: tell its owner
  ([the app build fails](#the-app-build-fails)).
- **"App not installed":** the download was cut off, or the storage is full (the app takes a few hundred MB). Free some
  space and download it again.
- **Inside a messenger app** (KakaoTalk, LINE and others) a download may fail: **Open in browser** on the page opens it
  in Chrome or Samsung Internet.
- **Play Protect** may warn about an app it does not know: choose **Install anyway**.
- **A newer phone** without 32-bit support (Pixel 7 and later, Galaxy S24 and later, and the others) installs the app
  only when the app carries OpenDMTQ's runtime. When the download page says the app runs only on devices that can run
  32-bit apps, tell the server's owner ([the app does not install](#the-app-does-not-install)).

### The game cannot connect, stops at its start or shows no songs

These are the server's: tell its owner. When the server's address or port changes, the server builds a new app for
it, and the download page says so for a month: install the new download over the app you have
([the app installs but cannot connect](#the-app-installs-but-cannot-connect)). A game that stops at its start, or shows
an empty song list, waits for files on the server
([the game stops at its start](#the-game-stops-at-its-start-or-the-song-list-is-empty)). While the server is under
maintenance the site says **Under maintenance**, and the game cannot start until it ends.

### The browser warns about the connection

On a server reached over the internet the site is on HTTPS, with a certificate from an authority the server makes for
itself, so a browser warns on the first visit ("Your connection is not private"). The visit can go on from there
(Advanced, then Proceed), or the phone can trust the server: [HTTPS](internet.md#https).

### The game downloads data when it starts

On its first start after a fresh install (not an update) the game explains why it needs storage, Android asks, and it
then fetches its data from the server with a progress bar, about 44 MB with every song's preview, without asking again.
The data stays in `Android/data/<the app>/files`: later starts and updates over the app ask the server one question and
fetch nothing. It fetches again when songs were imported, added or removed on the server, and after the app was
uninstalled, which also takes the data with it.

### A PC does not play

The PC client says why on its bottom line and on its **Help** page, with the player's log. [The PC client's
troubleshooting](windows-player.md#when-something-goes-wrong) covers a game that does not start, a refused sign-in,
Windows blocking the installer, black videos and broken sound. A PC reaches the server the same way a phone does, so
[the server's site does not open](#the-servers-site-does-not-open) applies to it too. The PC client's
[connection test](windows-player.md#testing-the-connection) (**Online**, **Test connection**, or
`OpenDMTQ-cmd.exe --test-server`) says which step of the way to the server does not get through: the address, the
name, the port, the server, the sign-in, the game server or the downloads. A server that moved to port 8791 or the
ports after it is found there, one press away. **Help**, **Save a report** gives whoever helps the logs
and the PC's details in one zip, with the names, the addresses and the sign-ins left out.

## For server owners

With Docker Compose, start with `./opendmtq doctor`: it checks what the server needs and prints the fix for each
problem. A host install has no `doctor`: there `./opendmtq status` and `./opendmtq check` show what is running and
whether the game can reach the server.

**On Windows (the bundle),** the commands in this guide are `OpenDMTQ.exe <command>`, typed in a terminal in the
OpenDMTQ folder. To open one: in File Explorer, open the OpenDMTQ folder, type `cmd` in the address bar and press
Enter. Then type, for example, `OpenDMTQ.exe status`.

When the game does not start or shows no songs, this chart leads to the right section:

<p align="center">
  <img src="images/fig-troubleshooting.svg" alt="When the game does not start or shows no songs: on a PC, see A PC does not play, where the connection test (ONLINE, Test connection) names the step that fails and Help, Save a report gathers the logs; on a phone, if the app does not install, see The app does not install; if the phone cannot open the server's page, see that section; without client data, The game stops at its start; if it does not get past its start, The app installs but cannot connect; with no songs, The song list is empty; otherwise the server works" width="100%">
</p>

### The phone cannot open the server page

- Phone and server PC must be on the same network: the same Wi-Fi, or the PC wired to the same router. Guest Wi-Fi
  networks usually keep devices apart.
- **Windows marks a new Wi-Fi network as Public**, and then phones cannot connect. Set it to Private: Settings,
  Network & internet, the Wi-Fi network, Private.
- The Windows bundle: Windows Defender Firewall keeps phones out until Apache is allowed. If its question was answered
  No, allow it in Windows Security, Firewall and network protection, Allow an app through firewall, on private
  networks.
- Windows with WSL and Docker: `./opendmtq firewall`, then `./opendmtq doctor` then shows the rule.
- WSL in NAT mode (WSL then has a private address of its own, behind the PC) gives the server a `172.x` address that
  phones cannot reach. Set `networkingMode=mirrored` under `[wsl2]` in `%UserProfile%\.wslconfig`, run
  `wsl --shutdown`, then `./opendmtq setup`. With Docker Desktop, which publishes ports on Windows itself, you can
  instead pass the PC's LAN address, its address on your home network (`ipconfig` shows it):
  `./opendmtq setup --host 192.168.x.y`.
- `./opendmtq setup` warns when the firewall step fails (Windows PowerShell not reachable, the administrator prompt
  declined) and goes on; run `./opendmtq firewall` afterwards, or `cli/firewall.ps1 -Port <port>` (with `-Internet` when
  exposed) in an administrator PowerShell.
- Linux: Docker-published ports bypass ufw, so a ufw rule neither opens nor closes the server's port. If the machine is
  reachable from outside your home network, set `BIND_ADDRESS` in `.env` to its LAN address. A server exposed to the
  internet then has its admin pages on the public port over HTTPS alone (`./opendmtq expose <name> --admin-public`),
  as `up` and `status` say: a visit from the PC to its LAN address counts as one from elsewhere. A host install's
  Apache is not Docker's: there the system's firewall applies as usual.
- The port already used by something else. The start says so before anything runs, with the program or the container that has
  the port where the system tells it: "port 8791 is taken on this computer by nginx (process 812)". Stop that one, or move the
  server to another port with `./opendmtq port <port>` (`OpenDMTQ.exe port <port>`, or the admin pages' **Server** page): the
  app is built again for it. A new install takes 8791, or the first free port after it when 8791 is taken; the players' site, the
  admin pages and the API are all on that one port.
- A server set up on port 80 before 0.11.0 is on 8791 after the update: [the server's port](install.md#the-servers-port)
  says what that changes for phones and for a router.
- `./opendmtq doctor` fails when the port in the address and `LISTEN_PORT` differ: phones would call one port while
  the server listens on the other. `./opendmtq host` sets both.

### The game stops at its start, or the song list is empty

- **No client data.** The game cannot start without the client's tables and the images of its screens, which it
  downloads from the server. The server reports itself unhealthy until they are imported (`./opendmtq doctor` says so,
  and so does `/opendmtq/health.php`). They are the client data, the `patch/phone_new` folder
  ([what you need](install.md#what-you-need)). On Windows and on a host install, import them on the admin pages:
  **Songs**, **Choose the folder**. With Docker Compose: `./opendmtq import <folder with your game files>`.
- **No songs.** With the client data and no songs, the game starts with an empty song list. Import them the same way
  with **Import the songs too** ticked, from the client data and the song data together, or the `DMQ` folder alone
  (with Docker Compose, `./opendmtq import --songs <folder>`), or add songs one by one on the admin pages
  ([songs.md](songs.md)). The app does not need to be rebuilt: an installed app gets the songs at its next start.

### The app installs but cannot connect

- **The PC's address changed**, after a router restart for example: the server keeps using the old one. Give it the new
  address with `./opendmtq host <new address>` (on Windows `OpenDMTQ.exe host <new address>`, then close and start
  `OpenDMTQ.exe` again), and install the new app on the phones over the old one. A router that keeps an address for the
  PC (a DHCP reservation in its settings) gives it the same one after a restart. `./opendmtq doctor` and
  `./opendmtq setup` notice a changed address, and `import` and `restore` say so without changing it.
- **The server moved to another port** (`port`, or [the update off port 80](install.md#the-servers-port)): phones
  install the app built for the new port, over the old one, from the site's download page at the new address.
- `./opendmtq check` (`OpenDMTQ.exe check`) walks the same path the app takes. If it passes and the phone still
  fails, the problem is between the phone and the server (see above).

### The app does not install

Android says "App not installed" for several reasons. Check them in this order.

- **The device cannot run 32-bit apps.** The game has only 32-bit ARM code, and newer phones cannot run it: Pixel 7
  and later, Galaxy S24 and later, Galaxy Tab S10 and later, Galaxy Z Fold6 and Flip6 and later, and other models with
  a Snapdragon 8 Gen 3, Exynos 2400, Dimensity 9300 or newer chip. The download completes and the install fails,
  unless the server added the arm32 runtime to the app.
  - The server adds it by itself when it builds the app: the setup says **The app runs on newer phones too**. With
    Docker Compose, `./opendmtq doctor` also names the runtime next to the APK.
  - When it could not, the setup says why, and with Docker Compose `./opendmtq doctor` too. `./opendmtq runtime`
    (`OpenDMTQ.exe runtime` on Windows) tries again and builds the app again. A server without internet takes it from a
    file: [Without internet](closed-network.md).
  - Without the runtime, phones that cannot run 32-bit apps cannot install the app, and live broadcasts need it too.
- **Out of storage, or a download that was cut off:** free some space and download again. Another app does not get in
  the way: each signing key gives an app a package of its own, so this server's earlier app, other servers' apps and
  the original game can stay installed next to it.
- **The link was opened inside a messenger** (KakaoTalk and similar): its browser may not hand the download to
  Android. Open the page in Chrome or Samsung Internet; in KakaoTalk the page shows a button for that.
- Play Protect may warn about an app it does not know; choose to install anyway.

To see which phone a player used, find their requests on the Logs page of the admin pages: browsers inside apps
(KakaoTalk, for example) send the model name, such as `SM-G991N`.

### Setup cannot find the game files

With Docker, `setup` looks in the current folder, Downloads and the Desktop (under WSL, every Windows user's too), one
folder down in each. It takes archives and apps whose names contain `dmtq`, `djmax` or `technika`, unpacked folders of
the client data and the song data, and any app next to those. Otherwise pass the folder, which is then searched as a
whole (an extracted copy of the client data and the song data included): `./opendmtq setup --from /path/to/folder`.

The setup in the browser (the Windows bundle and a host install) looks in your home folder, Downloads, the Desktop and
Documents (OneDrive's too), one folder down in each. When it finds nothing, open the folder in the picker under the
list: the PC's drives and home folders are there, and **Import from this folder** takes everything of the game's in it.
An archive can be imported as it is, or unpacked first; one in parts needs every part in one folder.

Each file the setup lists says what it is, and `./opendmtq import --check <folder>` does the same on the command line.
The client data and the song data are found by what is in them: a folder with the game's `patch/phone_new` in it, under
any name, with or without a song list, or the songs' `DMQ` folder alone. The Android app may be the original or a copy
changed for another server; the iPhone app is not used, nor is an app OpenDMTQ built. [The game's files](game-files.md)
has every form the import takes.

### The setup's link does not sign in

The link the server opens works once, from the server PC, within an hour. Sign in with the user `admin` and the admin
password instead: the window shows it (on Linux and macOS, `setup` prints it), and it is `ADMIN_PASSWORD` in `.env`. The
status page then leads to the setup. From another computer, open `http://<server>:8791/opendmtq/admin/setup` (the
server's own port, when it was moved) and sign in the same way.

### Docker Compose is too old

`./opendmtq up`, and every other command that runs Docker Compose, stops before it changes anything when Compose is
older than 2.20, which cannot read the server's `compose.yaml`: "Docker Compose 2.19.1 cannot read this server's
compose.yaml: it needs Docker Compose 2.20 or newer", or "Docker Compose is not here" when Docker has none.
`./opendmtq doctor` lists the version it finds, and `docker compose version` says it too. Docker's own guide installs
a newer one: [Install Docker Compose](https://docs.docker.com/compose/install/).

### Slow or failing under WSL

Clone the repository inside WSL (for example `~/openDMTQ`), not on the Windows drive (`/mnt/c`): SQLite is slow there,
and the owner of a file cannot be set. `setup` and `doctor` warn about it.

### The app build fails

`./opendmtq up` stops with the reason, and `./opendmtq doctor`, `./opendmtq status` and the Status page of the admin
pages show it until a build succeeds. `./opendmtq logs builder` has the whole output; on a host install and on Windows
it is in `data/state/logs/programs.log`. Players then read "The app could not be built." when there is no app for the
address at all. When a rebuild fails (a new patcher, base APK, runtime bundle or signing key),
phones keep getting the earlier app. A base APK that does not match the expected client stops the build with the edit
that failed. If `data/apk/base` holds several different clients, see [several clients](game-files.md#several-clients).
To choose one, set `BASE_APK=<file name>` in `.env`, or with Docker Compose run `./opendmtq apk --base <file name>`,
which writes it there.

### The browser warns about the certificate, or HTTPS fails

With Docker Compose the server's port also answers HTTPS, for browsers (the game keeps to plain HTTP). Its certificate
comes from an authority the server makes for itself, so browsers warn on the first visit; a phone that installs
`http://<address>/ca.crt` does not ([internet.md](internet.md#https)). Every change of address makes a new authority,
so phones that installed the old one install the new one.

The edge proxy (`opendmtq-edge`, or `<name>-edge` with `COMPOSE_PROJECT_NAME` in `.env`) holds the port for both.
`./opendmtq doctor` checks it and its HTTPS; `./opendmtq logs edge` shows why it stopped or went to plain HTTP only.
With a certificate it cannot use (after a renewal that was cut off, say), the edge keeps the port open with plain HTTP,
so the game goes on working, and the next `./opendmtq up` makes a new certificate.

A host install and the Windows bundle have no HTTPS.

### A host install or the Windows bundle does not start

- `./opendmtq setup` names what is missing (Apache, PHP's module, Java, 7-Zip, the pinned tools): run `host/install.sh`
  again. On Windows, unpack the whole zip again. The commands other than `setup`, `start`, `stop`, `restart`, `status`,
  `run`, `import`, `apk`, `runtime`, `host`, `port`, `password`, `name`, `backup`, `backups`, `restore`, `check`, `repair`,
  `delete-data`, `uninstall`, `service`, `db`, `cache`, `settings`, `metrics`, `signin`, `game` and `https` (`expose`, `firewall`,
  `deploy`, `doctor` and the rest) are for Docker Compose only. `https` there says the install answers on plain HTTP alone.
- The logs are in `data/state/logs` (on Windows in the OpenDMTQ folder): `host.log` (the host program's own, in the
  background), `server.log` (Apache and PHP), `programs.log` (the database setup, the admin pages, the app builder).
- "the server already runs": a server of this folder is running; `./opendmtq stop` stops it. On Windows, it runs in
  another OpenDMTQ window: close that one.
- The system's own Apache service: `host/install.sh` turns it off when it installed Apache itself (OpenDMTQ runs its
  own), and leaves one that was there before alone, on its own port.
- "port 8791 is taken on this computer by": another program has the server's port. Close that program, or move the server to
  the free port the line names: `./opendmtq port <port>`.
- "apache keeps stopping": `server.log` says why (an antivirus that blocks Apache, for one).
- "the database is damaged": the line names the command that puts the newest backup back ([restoring](#restoring)).
- "no answer from the server, still waiting": the first start can take a few minutes while an antivirus checks the new
  programs. Leave the window open: the setup opens in the browser once the server answers.

### The database does not answer, or a move stops

On a database server ([the database](database.md)), `./opendmtq db` says the database's state and `./opendmtq db test`
asks it again (`OpenDMTQ.exe db` on Windows); the admin pages' Server page and the start say the same words. A move
that stops changes nothing: the server keeps its data where it was.

| The words | What they mean |
| :--- | :--- |
| nothing answers at `<address>` | No database server listens at that address and port |
| the name `<host>` is not found | The name does not lead anywhere from where the server runs (with Docker Compose, from its containers) |
| no answer from `<address>` within 5 seconds | Something between drops the connection, or the address is one the server PC cannot reach |
| the user or the password is not right | The password is the first line of `DATABASE_PASSWORD_FILE`'s file, else `DATABASE_PASSWORD`, else the address's; on MySQL and MariaDB the account's host lets the server PC in (`'opendmtq'@'%'`) |
| there is no database named `<name>` | The database is made before the server's first start on it ([the server's account](database.md#the-servers-account)) |
| the account may not make tables there | The account lacks a right of [the list](database.md#the-servers-account) |
| the account may not make tables in the public schema of a database it does not own | PostgreSQL 15 and later: the account is to own the database |
| its certificate is not one this server trusts | `tls=verify` checks the server's certificate against `ca=` (or the system's authorities) and its name against the address; `tls=on` encrypts without checking |
| it takes encrypted connections only | The address has `tls=off` |
| it offers no encrypted connection | The address has `tls=on` or `verify`, and the server has no TLS |
| the client certificate or its key cannot be used | The key is not the certificate's, or its password (`DATABASE_KEY_PASSWORD_FILE`, `DATABASE_KEY_PASSWORD`) is not right |
| the server refused the client certificate | It has ended, or another authority signed it |
| the server asks for a client certificate | The account signs in by a certificate: `cert=` and `key=` |
| the oldest version this server works with is ... | MySQL 8.4, MariaDB 10.11, PostgreSQL 14 |
| it holds tables that are not OpenDMTQ's | A move goes into an empty database, or one with this server's tables alone |
| it was prepared by a newer OpenDMTQ | That release, or a newer one, opens it |
| it takes no writes (a replica) | The address is a replica's: scores would not be saved |
| the program this PC needs to reach that kind of database is not installed | A host install installed before 0.12.0 gets the drivers by `host/install.sh` again; the Windows zip and the images have them |
| Being prepared for this version | The database is behind this release's tables until a start or `./opendmtq db migrate` prepares it |

While the database does not answer, the parts' readiness says `database`
([monitoring](monitoring.md#health-and-readiness)), and a save the database does not take opens the game's own question
to try again, which sends the same result: the score is kept once the database answers.

### The cache does not answer

The server works without it: every part goes on from the database ([the
cache](cache.md#when-the-store-does-not-answer)). `./opendmtq cache` says its state and why, `./opendmtq cache test`
asks it again, in the database's words where they are the same (nothing answers, the name, the time limit, the password,
the certificates), and else: the user may not do what the cache needs (its ACL: [the commands it
needs](cache.md#cache_url)), it is loading its data, it is full (`maxmemory`), or the encrypted connection could not be
made.

### A sign-in service signs nobody in

Its tile on the **Sign-in** page says what is wrong, with the button that puts it right, and **Details** has why each of
the last sign-ins did not go through ([what it says, and what it is](sign-in.md#when-something-does-not-work)).
`./opendmtq signin` says the same on the server PC, and `./opendmtq signin test` goes through it step by step. The
server's own accounts sign in all the while.

### Restoring

`./opendmtq restore <file>` (a name from `./opendmtq backups`, or the path of an archive copied to this machine)
checks the archive and that its database can be read and is a game database, saves the current state, puts the database
and added songs back, and starts a running server again with them. With Docker Compose, on a host install and on Windows
(`OpenDMTQ.exe restore <file>`) it works while the server is stopped or does not start; a damaged database is kept beside
the one that takes its place. The signing key stays this server's, unless it has none or `--with-key` is given (use that on
a new machine so phones keep their app); the app is then rebuilt with it, so phones install it over theirs. The `.env` in a
backup is for reference and is not restored. The admin pages' **Backups** page restores the same while the server runs, and
puts a backup's own key in place under its **More**: **Restore the signing key**.

A start that finds the SQLite database damaged (overwritten, cut short, another file or a folder in its place) says the command
that puts the newest backup back: `./opendmtq restore <file>` (on Windows `OpenDMTQ.exe restore <file>`), then `./opendmtq up`
(`./opendmtq start` on a host install, `OpenDMTQ.exe` on Windows). `status`, `doctor` and `repair` say the same. The server runs
until then only where the damage leaves its tables readable. The backup named is the newest one that holds a whole database. Without one,
`./opendmtq delete-data database --no-backup` puts a new, empty database in its place. The damaged file stays beside the new
one as `data/state/dmtq.db3.damaged-<time>`. The accounts, API tokens and webhooks are the backup's then, as the damaged file
cannot say today's: a token revoked since that backup works again until it is revoked on the **Accounts** page.

The server's accounts and sign-in services stay as they are now, and the restore says how many accounts and which services
of the backup did not come. To have the backup's instead, delete the accounts first (**Players, scores and accounts** on
the Server page, or `./opendmtq delete-data database`) and restore it again. A server with no account of its own takes
the backup's.

If `./opendmtq doctor` (or a failed app build) says the signing key is missing, put the key alone back from a backup:
**Restore the signing key** under the backup's **More** on the Backups page (a backup that holds a key offers it), or
`./opendmtq restore <file> --key-only`. The database, the added songs and the settings stay as they are, the key in place
before is kept beside it in `data/apk/keystore-before-<time>`, and the app is built again with the restored key. Builds stop
until then: an app signed with a new key is a different app to a phone. It would install next to the old one instead of
updating it, and the old one would stop getting updates.

If `./opendmtq repair` or the Server page's **Check and repair** says the database is missing (the file gone while the
server's backups, its app or its signing key are beside it), restore the backup it names: `./opendmtq restore <file>`
(with Docker Compose then `./opendmtq up`), or the Backups page. The repair does not start the server on a new, empty
database in its place.

A start that finds the file gone or empty goes on with a new, empty database and says so: in `./opendmtq up` or
`./opendmtq start`, in the server's window on Windows, in `status`, and on the Status page, until the data is back.
The Status page's **Restore from a backup** leads to the backup that holds it. Where no backup of this server's is
there, **Go on with the new database** takes the loss as it is, and the setup leads on as on a new server.

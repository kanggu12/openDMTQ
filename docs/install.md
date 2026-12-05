# Installing

For the server's owner: each way to run OpenDMTQ's server, step by step, then everyday use, updates, backups and the
settings. The server answers the game, the players' site, the admin pages and their API on one port, 8791 unless
another program has it, and keeps everything of yours in its `data` folder: the database is a SQLite file there, or a
MySQL, MariaDB or PostgreSQL server if you want one ([the database](database.md)). Each way runs the same server:

| Way | Runs on | Needs |
| :--- | :--- | :--- |
| [Windows](#windows) | 64-bit Windows 10 or 11 | Nothing else: the release's zip brings what the server runs |
| [Linux or macOS](#linux-or-macos) | Debian 12, Ubuntu 22.04 or 24.04, or newer, or macOS with [Homebrew](https://brew.sh) | Nothing else: it installs Apache, PHP, Java and Python from apt (asking for `sudo`) or Homebrew |
| [Docker](#docker) | Linux, or Windows with WSL 2 | Docker 23 or newer with Compose 2.20 or newer, Python 3.9 or newer, and git |
| [Kubernetes](#kubernetes) | A cluster | Helm, a volume with the game's files, and S3-compatible storage or a database server |

Phones join over the same Wi-Fi, or over the internet once the server is [reachable from outside](internet.md). What
the computer needs: [what it runs on](#what-it-runs-on).

## What you need

- **The game's Android app** (`.apk`, any file name). Version 1.3.5 or 1.3.4, original or changed for another server,
  gets every fix; other versions play the same, with a few screens as the game had them. It may be in an archive, an
  `.xapk` or an `.apks`. Phones play on Android; [iPhones cannot](game-files.md#iphones).
- **The client data**: the `patch/phone_new` folder, the data the game downloads at its first start, in a folder or an
  archive (`.zip`, `.7z`, `.rar`, also in parts).
- **The song data**, if you want the songs: the `DMQ` folder with their music and charts, and `viewImg` for the
  jackets. It can come with the client data or later on its own.

The setup finds them by itself: on Windows and a host install in your home folder, Downloads, the Desktop and Documents
(OneDrive's too), one folder down in each; with Docker in the current folder, Downloads and the Desktop (under WSL,
every Windows user's too), one folder down in each. It takes an archive with `dmtq`, `djmax` or `technika` in its name,
an app beside the game's other files or named like them, and a folder by what is in it. Files elsewhere: give their
folder in the setup (paste its path, or click your way to it), or `./opendmtq setup --from <folder>`. The setup says
what each file is before it imports anything. [The game's files](game-files.md) has every form it accepts.

<p align="center">
  <img src="images/setup.jpg" alt="The setup in the browser: the game's Android app, the client data and the song data found in Downloads, each labeled with what it is, with a button to import them" width="100%">
</p>

## Windows

On 64-bit Windows 10 or 11, paste into **Windows PowerShell**:

```powershell
cd ~
curl.exe -fLO https://github.com/kanggu12/openDMTQ/releases/download/v0.14.1/opendmtq-server-0.14.1-windows-x64.zip
tar.exe -xf opendmtq-server-0.14.1-windows-x64.zip
start .\OpenDMTQ\OpenDMTQ.exe
```

1. The server unpacks to `C:\Users\<you>\OpenDMTQ` and starts in a window of its own, and the setup opens in your
   browser.
2. The setup finds your files, or takes the folder you give it, and says what each one is before it imports anything.
   It then asks for the address phones use and an account for each player, builds the app, and gives you the message
   to send each player.
3. When **Windows Firewall** asks about Apache, allow it on private networks. If your Wi-Fi is a public network, set it
   to **Private** in Settings, or phones cannot connect.

The server's window says where everything is: the players' site, the admin pages at the same address with
`/opendmtq/admin/`, and the owner's ID and password, which sign in to both. The password is kept as `ADMIN_PASSWORD` in
the folder's `.env`, which Notepad opens.

- **The server runs while its window is open.** To stop it, close the window, or press **Stop the server** on the admin
  pages' **Server** page. To start it again, `start ~\OpenDMTQ\OpenDMTQ.exe`, or double-click it. The same page repairs
  the install, deletes its data, and uninstalls it.
- **To update**, close its window and run the four lines of the newer release, as the
  [quick start](../README.md#quick-start) has them. Its files replace the program's; your `data` folder and `.env`
  stay.

<details>
<summary>Without PowerShell, and checking the download</summary>

Download `opendmtq-server-<version>-windows-x64.zip` from
[Releases](https://github.com/kanggu12/openDMTQ/releases/latest) and unpack it to a folder of your own where it can
write, for example `C:\OpenDMTQ`. Start `OpenDMTQ.exe`. If Windows says it protected your PC, click **More info**, then
**Run anyway**: OpenDMTQ.exe is not signed by a publisher Windows knows. (A file `curl.exe` downloads is not marked as
from the internet, so the lines above do not meet that question.)

Each release has `opendmtq-<version>-sha256sums.txt`, the SHA-256 of every file in it, signed by the OpenDMTQ project
([a release's files](#a-releases-files)). In PowerShell, compare
`Get-FileHash opendmtq-server-<version>-windows-x64.zip` with its line; on Linux, run
`sha256sum -c --ignore-missing opendmtq-<version>-sha256sums.txt` in the folder you downloaded to.
</details>

## Linux or macOS

On Debian 12 or Ubuntu 22.04 or newer, or a Mac with [Homebrew](https://brew.sh), as the user who will run the server
(not root); on another Linux or an older release, use [Docker](#docker). A computer with root alone (a new server, say)
gets that user first, as root: `adduser <name>`, `apt-get install sudo` where there is none, then
`usermod -aG sudo <name>`, and you sign in as them.

```sh
curl -fsSL https://raw.githubusercontent.com/kanggu12/openDMTQ/v0.14.1/host/get.sh | sh
```

1. It downloads the latest release of OpenDMTQ into `~/openDMTQ` (`OPENDMTQ_DIR=<folder>` before `sh` chooses
   another).
2. It installs Apache, PHP, Java and Python from the system's packages, apt's (asking for your password, `sudo`) or
   Homebrew's, with PHP's and Python's drivers for MySQL, MariaDB and PostgreSQL and the cache's client (on Debian 12
   and Ubuntu 22.04 the newer pg8000 PostgreSQL 14 and later need, and on Ubuntu 22.04 a newer redis-py, from PyPI into
   `.host/venv`) and the libraries [sign-in services](sign-in.md) need, and puts the `opendmtq` command on your PATH. A
   Debian installed without sudo gets it first, as root: `apt-get install sudo`, then `usermod -aG sudo <you>`, and you
   sign in again.
3. It starts the server and opens the same setup as on Windows in the browser; on a computer without a screen it prints
   the setup's address instead, which another computer's browser opens. The setup looks for the game's files in the
   server's own folders only: on a computer without a screen they go onto it first (into its Downloads, for example), or
   `./opendmtq setup --from <folder>` imports them from wherever they are on it.

Running the line again updates OpenDMTQ to the latest release, and says from which to which; `.env` and `data` stay. Everyday commands, in its
folder:

```sh
cd ~/openDMTQ
./opendmtq status     # the address and how the server is
./opendmtq stop
./opendmtq start
./opendmtq service    # start with the computer
```

## Docker

On Linux, or on Windows with WSL 2, with Docker 23 or newer and Compose 2.20 or newer, Python 3.9 or newer, and git:

```sh
git clone --branch v0.14.1 --depth 1 https://github.com/kanggu12/openDMTQ.git && cd openDMTQ
./opendmtq setup
```

The setup runs in the terminal: the address phones use, the game's files (found as [above](#what-you-need)), the server
and its app, and under WSL the Windows firewall rule for the server's port (Windows asks for an administrator once). It
checks it all and ends with the server's addresses, the owner's ID and password, and a QR code for phones. Files of
another name or in another place:

```sh
./opendmtq setup --from ~/games/dmtq
```

Sign in to the admin pages at the address the setup ends with (`./opendmtq status` shows it again), the server's own
address with `/opendmtq/admin/`, as `admin` with the password the setup ends with (kept as `ADMIN_PASSWORD` in `.env`);
the same ID and password sign in to the players' site. Make an account for each player on the admin pages' **Accounts**
page.

The data is in a SQLite file in `data/state`. `./opendmtq db use mariadb` (or `postgres`) moves it to a database of its
own on this PC, in a container beside the server, and `./opendmtq db move <url>` to a database server of yours
([the database](database.md)); `./opendmtq cache use valkey` adds a cache the same way ([the cache](cache.md)).

The clone is of one release. To update, take the newer release's tag (this guide names its own) and start again;
`.env` and `data` stay, and the images of the release before go once the server runs. The app is built again with the
release's runtime for newer phones, and the site hands out the release's PC client:

```sh
git fetch origin tag v0.14.1 && git checkout -q v0.14.1
./opendmtq up
```

## Kubernetes

The Helm chart needs a volume with the game files, and S3-compatible storage for the database or a database server of
yours, first: [install on a cluster](kubernetes.md#install-on-a-cluster) has the commands.

## <a id="on-each-android-phone"></a><a id="on-a-windows-pc"></a>The players

Each player needs an account: make them in the setup, or later on the admin pages' **Accounts** page, where each one
comes with the message to send its player. With it, a player signs in on the server's site and installs the app on an
Android phone or tablet, or the PC client on a Windows PC: [playing on a server](play.md).

## Everyday use

| To | Windows | Linux or macOS | Docker |
|---|---|---|---|
| Start | `OpenDMTQ.exe` | `./opendmtq start` | `./opendmtq up` |
| Stop | close the window | `./opendmtq stop` | `./opendmtq down` |
| See the address | the window shows it | `./opendmtq status` | `./opendmtq status` |
| Update | close the window, then run the newer release's [four lines](#windows) | run the `curl` line again | the newer release's [tag](#docker), then `./opendmtq up` |
| Start with the computer | a shortcut in `shell:startup` | `./opendmtq service` (systemd on Linux, launchd on macOS) | `RESTART=unless-stopped` in `.env`, or `cli/install.sh --service` |
| Import songs | admin pages, **Songs**, or a folder dropped on `OpenDMTQ.exe` (the game's files in it too) | admin pages, **Songs** | `./opendmtq import --songs <folder>` |
| Name the app (`TECHNIKA Q (<name>)`) | admin pages, **Server**, **Change the name** (or `OpenDMTQ.exe name <name>`) | `./opendmtq name <name>`, or the same page | `./opendmtq name <name>` |
| Repair it | admin pages, **Server**, **Check and repair** | `./opendmtq repair`, or the same page | `./opendmtq repair` |
| Put a backup back | admin pages, **Backups** (or `OpenDMTQ.exe restore <name>`) | `./opendmtq restore <name>`, or the same page | `./opendmtq restore <name>`, or the same page |
| Delete its data | admin pages, **Server**, the parts ticked | `./opendmtq delete-data <part>...`, or the same page | `./opendmtq delete-data <part>...` |
| Remove it | admin pages, **Server**, **Uninstall** (or `OpenDMTQ.exe uninstall`) | `./opendmtq uninstall`, or the same page | `./opendmtq uninstall` |
| Move it to another port | admin pages, **Server**, **Move to this port** (or `OpenDMTQ.exe port <port>`) | `./opendmtq port <port>`, or the same page | `./opendmtq port <port>` |
| Change the owner's password | admin pages, **Server**, **The owner's password** (or `OpenDMTQ.exe password`) | `./opendmtq password`, or the same page | `./opendmtq password` |
| Let people sign in with accounts they have ([sign-in services](sign-in.md)) | admin pages, **Sign-in** (or `OpenDMTQ.exe signin add <service>`) | `./opendmtq signin add <service>`, or the same page | `./opendmtq signin add <service>`, or the same page |
| Move the data to another database ([the database](database.md)) | admin pages, **Server**, the Settings card (or `OpenDMTQ.exe db move <url>`) | `./opendmtq db move <url>`, or the same page | `./opendmtq db move <url>`, or `./opendmtq db use mariadb` for one on this PC |
| Use a cache ([the cache](cache.md)) | admin pages, **Server**, the Settings card (or `OpenDMTQ.exe cache use <url>`) | `./opendmtq cache use <url>`, or the same page | `./opendmtq cache use <url>`, or `./opendmtq cache use valkey` |
| See the server's figures ([monitoring](monitoring.md)) | `OpenDMTQ.exe metrics` | `./opendmtq metrics` | `./opendmtq metrics` |
| Answer HTTPS with a certificate of your own ([internet.md](internet.md#a-certificate-of-the-owners)) | (plain HTTP only) | (plain HTTP only) | `./opendmtq https use <chain> <key>` |

Everything else is on the admin pages: the app, songs, players, accounts, broadcasts, backups and notices.

`uninstall` stops the server and removes what it set up, then its folder; `--keep-data` leaves `data` and `.env` in it.
On Windows that is the folder, the firewall rules Windows made for its programs (Windows asks for permission once) and
its shortcuts; on Linux and macOS its start with the computer and the `opendmtq` command on the PATH (the system
packages `host/install.sh` brought stay, as other programs may use them); with Docker its containers and their network
and every image built or downloaded for it. `delete-data` without parts lists them with their size: `database` (players, scores,
accounts), `recordings`, `songs` (added ones), `apps`, `backups`, `logs`, `game` (the imported game files); a backup
comes first. `database` starts a season over: what the owner set up stays (locks, quests, prices, settings, mails for new
players, webhooks, API tokens, sign-in services).

Installed again over what `--keep-data` left, the server goes on with that data and those settings. On Windows and on
Linux or macOS, the install's own lines do it, as the first time. With Docker, the release goes into the folder that
was kept (`git clone` takes only an empty one):

```sh
cd openDMTQ
git init -q && git remote add origin https://github.com/kanggu12/openDMTQ.git
git fetch origin tag v0.14.1 --depth 1 && git checkout -q v0.14.1
./opendmtq setup
```

An update keeps `data` and `.env`. Phones get a newer app on the site when the update brings one. The PC clients that
play on the server take the update to its version from the server itself: each launcher offers it on its status line
and its **Launcher** page ([the PC client](windows-player.md#updates)).

## The server's port

Everything is on the server's one port: the game, the players' site, the admin pages (`/opendmtq/admin/`) and the API
(`/opendmtq/api/v1/`). A new install takes 8791, or the first free port after it when another program has 8791.

To move a server to another port, use `port <port>` (`OpenDMTQ.exe port <port>` on Windows) or the Server page's **Move
to this port**: it sets `LISTEN_PORT` and the port in `PUBLIC_HOST`, and from the server's next start it answers there.
The app is built again for the new address then, and the site's download page tells players, for a month, to install it
over the old one (each phone keeps its account; a Windows PC runs the installer from the page again). A port another
program holds is refused, and so is a port below 1024 that the computer keeps from the server's user. Exposed to the
internet, the router forwards the new port in place of the old one, as the move says. An address that names a port the
router forwards to the server's own (`PUBLIC_HOST=myhome.example.com:8443` beside `LISTEN_PORT=8791`) stays, with the app
phones have: `LISTEN_PORT` moves alone, and the router's forward of 8443 goes to the new port. The server's own port
again, while a move waits for the next start, takes that move back.

A server set up before 0.11.0 on port 80 moves off it at its first start after the update, as `port` moves a server: to
the port its admin pages had, 8791 unless you set another (or the first free one after it). The app is built again for
the new address, so every phone installs it again from the site's download page, and a PC client set up for the old port
finds the new one with its [connection test](windows-player.md#testing-the-connection); the start and `status` say it
once, the Server page and the Status page until **Done** on the Server page or for a month, and on WSL the Windows
firewall rule moves with it. Exposed to the internet, the router then
forwards the new port to it in place of 80, as the start says; a public port the router forwards from another one
(`PUBLIC_HOST=myhome.example.com:8443` beside `LISTEN_PORT=80`) is the router's and stays, with the app and its address,
and the router's forward of it goes to the new port. Its admin pages answer on the one port after the update, nothing
answers on their old port, and `.env` no longer names it. A server on another port keeps it, and so does one on port 80
by `port 80`.

## Backups and a new computer

The server makes a backup a day while something changed, and one before each reset, deletion, restore and update, in
`data/backups`. Of each kind the newest stay, seven daily ones and 30 of any other; one that was uploaded or is another
server's stays until it is deleted. A backup holds the database (accounts, scores, players, settings), from whichever
database the server uses, the app's signing key and the added songs; recordings and live video stay out of it. The admin
pages' **Backups** page makes one at any time, downloads, uploads and restores them ([the admin
pages](admin.md#the-admin-pages)). The command line does the same on the server PC, also while the server does not start:
`./opendmtq backup`, `./opendmtq backups` and `./opendmtq restore <name>` (`OpenDMTQ.exe restore <name>` on Windows;
[restoring](troubleshooting.md#restoring)). With Docker Compose `./opendmtq down` also backs up as it stops.

To move a server to another computer, stop it, copy its `data` folder and `.env` into a new install of the same kind,
and start it there; a server on a database server of yours reaches the same database from there, as `.env` names it.
The signing key comes along in `data/apk/keystore`, so phones update their app over the old one.
Give the new computer's address with `./opendmtq host <address>` (`OpenDMTQ.exe host <address>` on Windows) when it
differs, and phones install the app it builds.

### Going back to the release before

A release that changes the database's tables keeps the SQLite file as it was before its first start, as a backup named after
the release it comes from: `opendmtq-server-backup-<time>-update-from-<version>.tar.gz`, **Before an update** on the Backups
page. That release does not start on the newer tables, and goes on from this backup. What was played since the update is not in
it, and stays in a folder of its own, `data/newer-<time>` (with Docker in the backups that `down` and `restore` make). `<version>`
below is the release to go back to. Each step follows only where the one before it worked, and all of it can be run again.

- **Docker:** in the clone's folder

  ```sh
  ./opendmtq down &&
    git fetch origin tag v<version> && git checkout -q v<version> &&
    ./opendmtq restore <the backup> &&
    ./opendmtq up
  ```

- **Windows:** close the window and put the newer tables' files aside in **Windows PowerShell**. Then unpack that release's zip over
  the folder and start it. It starts with an empty database, and its **Backups** page restores the backup.

  ```powershell
  cd ~\OpenDMTQ -ErrorAction Stop; $aside = "data\newer-$(Get-Date -Format yyyyMMdd-HHmmss)"; New-Item -ItemType Directory $aside -ErrorAction Stop; Move-Item data\state\dmtq.db3* $aside -ErrorAction Stop
  ```

- **Linux or macOS:** the same, in the server's folder. That release's files come first, so that the server stops once they are here:

  ```sh
  aside=$PWD/data/newer-$(date +%Y%m%d-%H%M%S) && mkdir "$aside" &&
    curl -fsSL -o "$aside/get.sh" https://raw.githubusercontent.com/kanggu12/openDMTQ/v<version>/host/get.sh &&
    curl -fsSL -o "$aside/code.tar.gz" https://github.com/kanggu12/openDMTQ/archive/refs/tags/v<version>.tar.gz &&
    ./opendmtq stop && mv data/state/dmtq.db3* "$aside" &&
    OPENDMTQ_DIR=$PWD OPENDMTQ_TARBALL_TAG=v<version> OPENDMTQ_TARBALL=file://$aside/code.tar.gz sh "$aside/get.sh"
  ```

- **A database server:** a release only adds to its tables, and makes no backup by itself there. The one to go back to is the
  day's, or one you make before the update. The release before takes an empty database (`DATABASE_URL` in `.env`), makes its
  tables there at its start, and the backup is restored into it.
- **Kubernetes:** [there](kubernetes.md#going-back-to-the-release-before).

## Settings

The setup writes `.env` beside `opendmtq`. These are the lines it may hold, each with what sets it; a line set by hand
counts from the server's next start.

| Line | What it is | Set by |
|---|---|---|
| `PUBLIC_HOST` | The address the app uses: a LAN IPv4 address with its port (`192.168.1.10:8791`), or `host:port` when exposed | the setup, `./opendmtq host`, `./opendmtq expose` |
| `SERVER_NAME` | The name after the game's title on phones, `TECHNIKA Q (<name>)`; empty: the whole address | `./opendmtq name`, the admin pages' Server page |
| `LISTEN_PORT` | The server's one port, for the game, the players' site, the admin pages and the API (8791 on a new install): the port in a LAN `PUBLIC_HOST`, or the forwarded one | the setup, `./opendmtq host`, `./opendmtq expose`, `./opendmtq port` |
| `LAN_PORT` | While exposed: the port the server had on the local network, which `./opendmtq expose --off` gives back | `./opendmtq expose` |
| `PORT_80` | `chosen`: port 80 by your own choice (`./opendmtq port 80`), which every start keeps; a server only set up on port 80 before 0.11.0 moves off it | `./opendmtq port 80` |
| `BASE_APK` | The client to patch when `data/apk/base` holds several (a file name there) | `./opendmtq apk --base` |
| `ADMIN_PASSWORD` | The owner's password on the admin pages and the players' site | the setup, `./opendmtq password`, the admin pages' Server page |
| `ADMIN_USER` | The owner's ID (`admin` when unset): 1 to 40 letters (A-Z, a-z), digits, `.`, `_` or `-`, which the players' site takes too | by hand |
| `ADMIN_ON_PUBLIC_PORT` | `yes`: admin pages at `/opendmtq/admin/` from anywhere; `no`: from the server PC only, on the same port | `./opendmtq expose` (unless `--admin-public`) |
| `LIVE_DEFAULT` | `on`: a new player's broadcast starts on until the Broadcasts page says otherwise ([broadcasts](live.md)); `off` when unset | by hand |
| `RESTART` | `unless-stopped`: the server starts again with Docker | by hand |
| `BIND_ADDRESS` | The interface the server's port is published on (all when unset) | by hand |
| `COMPOSE_PROJECT_NAME` | What this server's containers are called; a second copy of the repository gets its own by itself | `./opendmtq`, for a second copy |
| `OPENDMTQ_SERVER_IMAGE`, `OPENDMTQ_TOOLS_IMAGE` | A release's images to run instead of building them here ([without internet](closed-network.md)) | by hand |
| `DATABASE_URL` | Where the data is: unset for the SQLite file in `data/state`, else a MySQL, MariaDB or PostgreSQL server's address ([the database](database.md#database_url)) | `./opendmtq db move`, `db set`, `db use`, `setup --database`, the admin pages' Server page |
| `DATABASE_PASSWORD_FILE`, `DATABASE_PASSWORD` | The database account's password: the first line of that file, or the password itself | the same |
| `DATABASE_KEY_PASSWORD_FILE`, `DATABASE_KEY_PASSWORD` | The password of a client certificate's key, when it is encrypted | the same |
| `DATABASE_PERSISTENT` | `yes`: each of Apache's processes keeps its connection to a database server open | by hand |
| `CACHE_URL`, `CACHE_PASSWORD_FILE`, `CACHE_PASSWORD`, `CACHE_KEY_PASSWORD_FILE`, `CACHE_KEY_PASSWORD` | A Valkey or Redis store the server shares, and its passwords ([the cache](cache.md#cache_url)); none when unset | `./opendmtq cache use`, `cache off`, the admin pages' Server page |
| `METRICS`, `METRICS_FROM` | The figures `off`, and who may read them (`local`, `lan`, `token`) ([monitoring](monitoring.md)): a line here counts over what the admin pages and `./opendmtq settings set` keep in the database (`on` and `lan` by default) | by hand |
| `LOG_FORMAT`, `LOG_LEVEL` | The logs' form (`text`, `json`) and detail (`info`, `debug`, `warning`), the same way | by hand |
| `COMPOSE_PROFILES` | Docker Compose's own database or cache on this PC (`mariadb`, `postgres`, `valkey`) | `./opendmtq db use`, `cache use valkey` |

## A release's files

Each release on [Releases](https://github.com/kanggu12/openDMTQ/releases) has these, `<version>` standing for its number
(its tag's, without the `v`):

- `opendmtq-pc-client-<version>-windows-x64-setup.exe`: the PC client's installer, for players. A server hands out the
  same file set up for itself.
- `opendmtq-server-<version>-windows-x64.zip`: the whole server for Windows, for server owners on Windows.
- `opendmtq-server-<version>-helm-chart.tgz`: the Helm chart, for server owners on Kubernetes.
- `opendmtq-phone-runtime-<version>-android-arm64-armv7.zip`: what the phone app needs on phones that run only 64-bit
  apps. The server's app builder fetches it and adds it to the app.
- `releases.win.json`: the PC client's update feed, which names the version and its packages with their sizes and
  hashes. Installed PC clients read it, from their server or from here.
- `opendmtq.client-<version>-full.nupkg`: the PC client's update, whole. PC clients of any earlier version take it.
- `opendmtq.client-<version>-delta.nupkg`: what changed since the release before. A PC client of that release downloads
  it instead of the whole update, and its own updater puts the new version together from it.
- `opendmtq-<version>-sha256sums.txt`: the SHA-256 of every other file here.
- `opendmtq-<version>-sha256sums.txt.sig`: the OpenDMTQ project's signature over the checksums. Servers and PC clients
  check it before they use a file of the release: what does not match the signed checksums is not used.

The release's two images, `ghcr.io/kanggu12/opendmtq-server:<version>` and `ghcr.io/kanggu12/opendmtq-tools:<version>`,
and the Helm chart as `oci://ghcr.io/kanggu12/charts/opendmtq`, are on GitHub's container registry: the chart runs the
images, and Docker Compose runs them in place of its own builds with `OPENDMTQ_SERVER_IMAGE` and `OPENDMTQ_TOOLS_IMAGE`
([without internet](closed-network.md)).

The signature is Ed25519, by the project's key, whose public half is built into the server and the PC client:
`8ead95551a5d5d216dca12de20138465d4cfbcec48ec2b2611c9e49fc47b77d7`. To check a release by hand with OpenSSL 3, save the
key as `opendmtq-release.pem`:

```
-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAjq2VVRpdXSFtyhLeIBOEZdTPvOxI7CsmEcnkn8R7d9c=
-----END PUBLIC KEY-----
```

and in the folder you downloaded to:

```sh
openssl pkeyutl -verify -pubin -inkey opendmtq-release.pem -rawin -in opendmtq-0.14.1-sha256sums.txt -sigfile opendmtq-0.14.1-sha256sums.txt.sig
sha256sum -c --ignore-missing opendmtq-0.14.1-sha256sums.txt
```

The first says `Signature Verified Successfully`, the second `OK` for each file you have.

## What it runs on

The server runs on 64-bit Windows 10 or 11, Debian 12, Ubuntu 22.04 or 24.04, macOS, or Docker, with 2 GB of memory and 1 GB of
disk without the songs, 7 GB with every song.

At rest the server takes about 170 MB of memory, and up to 1.6 GB for half a minute while it builds the app; on two
cores it answers hundreds of game requests a second ([measured](testing.md#measurements)). The client data takes about
120 MB and the song data 4.5 GB; each app build about 110 MB, the last ten kept. Broadcast recordings take up to 20 GB
more. What the players' phones and PCs need: [which devices](play.md#which-devices).

Tested on Windows Server 2022 and Wine, Debian 12, Ubuntu 22.04 and 24.04, Docker on Linux and a three-node Kubernetes cluster,
with a Galaxy S26 Ultra (Android 17, no 32-bit support) and the Android 11 emulator.

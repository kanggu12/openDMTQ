# Questions and answers

What players and the server's owner ask first, then the project.

## <a id="playing"></a>For players

**What do I have to do to play?**
Open the address the server's owner gives you, sign in with the account they made for you, tap **Download app (.apk)**
and install it. Nothing else on the phone changes: no DNS, no proxy, no certificate. [Playing on a server](play.md) has
each step.

**Which phones work?**
Android 5.0 or newer, phones and tablets. Newer ones without 32-bit support (Pixel 7 and later, Galaxy S24 and later)
work too: the server adds what they need to the app. iPhones do not ([why](game-files.md#iphones)).

**Can I play on a computer?**
On a PC with 64-bit Windows 10 or 11 on an x64 processor (Intel or AMD), or on Linux under Wine: the site's Download
page has the PC client, an installer set up for the server. It installs for your Windows account without administrator
rights; sign in there with your site ID, and it downloads the game and keeps it up to date. A touch screen, the mouse or
the keyboard plays. The PC is a player of its own, apart from your phone, and the game's account transfer carries a
player from one to the other ([the PC client](windows-player.md)).

**Where do I see my own records, or change my password?**
On MY PAGE, from your name at the top of the site: what the game keeps of you, every play and best record, and your
account, where you change your password and ID ([my page](play.md#my-page)). The PC client's **Play** page opens it
signed in, and lists your latest plays and best records.

**Is the app safe to install?**
The app comes from the server, not from a store, so Android asks to allow installs from the browser and Play Protect may
warn about an app it does not know. It is the game's own app, with the server's address in it and the runtime for newer
phones.

## <a id="running-a-server"></a>For server owners

**What do I need?**
A computer (Windows, Linux or macOS) and your own copy of the game's Android app and its client data, and its song data
for the songs. Please use only files you have the right to use. OpenDMTQ does not come with any, and does not say where
to get them.
[The game's files](game-files.md) says what each has to be.

**Which way should I run the server?**
The one for the computer it runs on: on a Windows PC, the server for Windows; on Debian, Ubuntu or a Mac, the one-line
install; on a Linux server or under WSL, Docker; on a cluster, the Helm chart. All four run the same server
([installing](install.md) has them side by side). Playing from outside your home needs HTTPS for the site's sign-in,
which Docker and Kubernetes bring and the other two do not ([playing from outside your home](internet.md)).

**My copy of the app was changed for another server. Does it work?** Yes. The build points every address of the other
server at yours. A version other than 1.3.5 or 1.3.4 plays the same, with a few of the game's own screens left as they
were.

**Will my files work?**
For each file it finds, the setup says what it is and whether it can be used, before importing anything. On the command
line, `./opendmtq import --check <folder>` says the same.

**Do I need to know how to program, or use a command line?**
No. On Windows you paste four lines into PowerShell, and the rest happens in the browser. On Linux or macOS one command
starts the same setup.

**Does the computer have to stay on?**
Only while people play. The server runs while its window is open on Windows, and you can have it start with the computer
([everyday use](install.md#everyday-use)).

**Does it need a database server?**
No: the data is in a SQLite file in `data/`, with nothing to set up. A MySQL, MariaDB or PostgreSQL server of yours
works too, and the data moves there and back with one command or from the admin pages
([the database](database.md)); a Valkey or Redis cache and figures for Prometheus are there beside it
([the cache](cache.md), [monitoring](monitoring.md)).

**How big a computer does it need?**
2 GB of memory: at rest the server takes about 170 MB, and building the app up to 1.6 GB for half a minute. Two
processor cores serve hundreds of requests a second ([measured](../README.md#fast-on-little-hardware)). Disk: about
1 GB, plus the songs. [What it runs on](install.md#what-it-runs-on) has the details, and
[which devices](play.md#which-devices) the players'.

**What do other players have to do?**
Each needs an account: make them in the setup or on the **Accounts** page, which gives the message to send. The rest is
theirs: [playing on a server](play.md).

**Can they sign in with an account they have already?**
With Keycloak, Microsoft Entra ID, Google, Authentik, AD FS, Okta or another OpenID Connect service, and with the
directory of an office or a school (Active Directory, OpenLDAP, FreeIPA and others), once you add it on the admin pages'
**Sign-in** page ([sign-in services](sign-in.md)).

**Which port does it use?**
One, for everything: the game, the players' site, the admin pages and the API, 8791 unless another program has it.
`port <port>`, or the admin pages' **Server** page, moves it; phones then install the app built for the new port
([the server's port](install.md#the-servers-port)).

**Can players outside my home play?**
Yes, with a host name and one forwarded port: [Playing from outside your home](internet.md).

**Does it need the internet?**
Only to get its programs onto the server. The server for Windows (`opendmtq-server-<version>-windows-x64.zip`) already
has them all. After that the setup, the app's build, the server and the game stay on your network.
[Without internet](closed-network.md) says what to carry in for each way of running it, and why the macOS install
cannot run without it.

**How do I make backups?**
The server makes one a day by itself and keeps the last seven. The **Backups** page makes one at any time, downloads
them and restores them ([backups and a new computer](install.md#backups-and-a-new-computer)).

**What happens to the data if I update OpenDMTQ?**
Everything of yours is in the `data` folder and the `.env` file, and an update leaves those alone. On Windows, close the
server's window and run the newer release's four lines, as the [quick start](../README.md#quick-start) has them; on
Linux or macOS, the same command again ([installing](install.md)). With Docker, the newer release's
[tag](install.md#docker), then `./opendmtq up`. The runtime for newer phones, the PC client's installer and the app come
with it, and the PC clients that play on the server then update to its version from the server itself.

**The game shows no songs.** The song list is empty until the songs are imported. On Windows and a host install: on the
admin pages, **Songs**, **Choose the folder**, then the client data and the song data together, or the `DMQ` folder
alone, with **Import the songs too** ticked. With Docker, as its Songs page says: `./opendmtq import --songs <folder>`
on the server PC.

### Privacy

**What leaves my computer?**
Accounts, scores, recordings and backups stay on the server's computer, in `data/` (the accounts and scores in the
database server you chose, when you chose one), and phones talk to the server alone.
The server asks the internet for what it hands out, from this repository's release of its own version (else the
latest), each checked against the release's signed checksums: the runtime for newer phones, when it builds the app
without one or after an update, and the PC client's installer and updates, when none came with it, after an update and
once a week for a newer one (a release's images carry them, and the Windows bundle the runtime and the installer). The
PC client asks its server for a newer launcher, and the same releases when its server hands out none, at each start,
every six hours while it is open and when **Check for updates** is pressed, and nothing else on its own. Messages go to
Discord or Slack only through webhooks the owner adds on the admin pages' **Notices** page. `./opendmtq doctor` on a
server reachable from the internet asks check-host.net to open its page from outside, which tells that site the server's
address.
What the game's makers had put in to count its players and to advertise does not start in the app the server builds.
Android looks up a few of Google's addresses by itself, with the game or without it, and the game plays the same
[without internet](closed-network.md).

## The project

**Is this official?**
No. OpenDMTQ is an unofficial, non-commercial project, not affiliated with or endorsed by NEOWIZ. See
[License and notice](notice.md).

**Does it cost anything?**
No. It is MIT licensed, and everything runs on your own computer.

**Something does not work.**
[Troubleshooting](troubleshooting.md) answers most of it, for [players](troubleshooting.md#for-players) and for
[the server's owner](troubleshooting.md#for-server-owners). If not, please [open an
issue](https://github.com/kanggu12/openDMTQ/issues/new/choose), without any of the game's files.

**Can I help?**
Yes: [CONTRIBUTING.md](../CONTRIBUTING.md). You do not need the game's files to work on the code.

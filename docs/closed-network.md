# Without internet

For the server's owner whose server and phones are on a network with no way out: a lab, an office LAN, a router with
nothing behind it. OpenDMTQ needs the internet only to get its programs onto the server. After that nothing it does asks
for the internet: the setup, the app's build, the server and the game all stay on your network.

| Way of running | On a closed network | What you carry in |
|---|---|---|
| Windows bundle | Works as it is | The zip and your game files |
| Docker Compose | Works | A release's images and source, and your game files. Docker has to be on the computer already |
| Kubernetes | Works | A release's images in your registry, the chart, and your game files |
| Linux host install (Debian, Ubuntu) | Works | The system's packages, three programs (apktool, uber-apk-signer, 7-Zip), the source, the runtime for newer phones, the PC client's installer and updates, the release's signed checksums, and your game files |
| macOS host install | **Not possible**: Homebrew has no way to install from files carried in | Use Docker Compose instead |

Below, `1.2.3` stands for the release you want. Everything is fetched on a computer with internet, carried over on a disk,
and put in place on the closed one. [An update](#updates) is the same trip with the new release.

## Windows

Nothing to prepare. Unpack the zip, double-click `OpenDMTQ.exe`, and go through the setup in the browser, as the
[quick start](../README.md#quick-start) says. The runtime for newer phones is in the zip. For the PC clients to update
through the server, carry in [their updates](#the-pc-clients-updates) too.

## Docker Compose

On the computer with internet:

```sh
V=1.2.3
docker pull --platform linux/amd64 ghcr.io/kanggu12/opendmtq-server:$V
docker pull --platform linux/amd64 ghcr.io/kanggu12/opendmtq-tools:$V
docker pull --platform linux/amd64 nginxinc/nginx-unprivileged:1.27.5-alpine
docker save ghcr.io/kanggu12/opendmtq-server:$V ghcr.io/kanggu12/opendmtq-tools:$V \
  nginxinc/nginx-unprivileged:1.27.5-alpine | gzip > opendmtq-images.tar.gz
curl -fsSL -o opendmtq-source.tar.gz https://github.com/kanggu12/openDMTQ/archive/refs/tags/v$V.tar.gz
```

That is for a server with an x86-64 processor. For an ARM one, pull the server image and nginx-unprivileged with
`--platform linux/arm64`. The tools image exists for x86-64 only and runs emulated there: Docker Desktop does that by
itself, and Docker Engine on Linux needs `tonistiigi/binfmt` carried in too, and
`docker run --privileged --rm tonistiigi/binfmt --install amd64` once. An ARM server has not been tried on a closed
network.

For Docker Compose's own database or cache on the same PC
([the database](database.md#a-database-on-this-pc-with-docker-compose)), pull and save its image with the others:
`mariadb:12.3.3`, `postgres:19.0` or `valkey/valkey:8.1.12`.

On the closed computer, which needs [Docker](https://docs.docker.com/get-docker/) 23 or newer with the Compose plugin
2.20 or newer, and Python 3.9 or newer:

```sh
docker load -i opendmtq-images.tar.gz
tar -xzf opendmtq-source.tar.gz
cd openDMTQ-1.2.3
printf 'OPENDMTQ_SERVER_IMAGE=ghcr.io/kanggu12/opendmtq-server:1.2.3\nOPENDMTQ_TOOLS_IMAGE=ghcr.io/kanggu12/opendmtq-tools:1.2.3\n' > .env
./opendmtq setup --from <folder with your game files> --songs
```

Those two lines in `.env` tell `./opendmtq` to run these images instead of building its own, which would need the internet.
With internet, `./opendmtq up` fetches an image named there that is not on the computer.
The tools image holds the runtime for newer phones.

## Kubernetes

Five images go into your registry. The last is only for the chart's own object store: leave it out when the cluster has
S3-compatible storage of its own, and leave out the last two with a database server, where the chart runs no Litestream.
The tools image exists for x86-64 only, so the builder job, the admin pages and the worker need such a node.

```sh
V=1.2.3
for image in ghcr.io/kanggu12/opendmtq-server:$V ghcr.io/kanggu12/opendmtq-tools:$V \
    nginxinc/nginx-unprivileged:1.27.5-alpine litestream/litestream:0.3.13 chrislusf/seaweedfs:3.97; do
  docker pull --platform linux/amd64 "$image"
  docker tag "$image" "registry.example.internal/${image##*/}"
  docker push "registry.example.internal/${image##*/}"
done
helm pull oci://ghcr.io/kanggu12/charts/opendmtq --version $V
```

A values file, `closed-network.yaml` here, says where they are now:

```yaml
image:
  server: {repository: registry.example.internal/opendmtq-server}
  tools: {repository: registry.example.internal/opendmtq-tools}
  router: {repository: registry.example.internal/nginx-unprivileged}
  litestream: {repository: registry.example.internal/litestream}
objectStore:
  image: {repository: registry.example.internal/seaweedfs}
```

Then install as [Kubernetes](kubernetes.md#install-on-a-cluster) says, from the file `helm pull` left and with these values:
`helm install opendmtq opendmtq-1.2.3.tgz -n opendmtq -f closed-network.yaml ...`. The volume holds `content/` and `apk/base/`
as usual. The builder job takes the runtime for newer phones from its image. A registry that asks for a password needs a pull
secret on the namespace's default service account:
`kubectl -n opendmtq patch serviceaccount default -p '{"imagePullSecrets": [{"name": "<secret>"}]}'`.

Without a registry, the images can go straight onto every node instead, and the file of values is not needed: `docker save -o
opendmtq-images.tar <the five images>` on the computer with internet, `ctr -n k8s.io images import opendmtq-images.tar` on each
node.

## A Linux host install

Everything goes into one folder, `kit`. First the system's packages, fetched on a clean copy of the same system and version as
the server. In a container, for Ubuntu 24.04 (for an ARM server, add `--platform linux/arm64` after `docker run`):

```sh
mkdir -p kit/debs
docker run --rm -v "$PWD/kit/debs:/debs" ubuntu:24.04 sh -c 'apt-get update && \
  apt-get install -y --download-only --no-install-recommends -o Dir::Cache::archives=/debs \
    apache2 libapache2-mod-php php-cli php-sqlite3 php-mbstring php-mysql php-pgsql default-jre-headless python3 \
    python3-venv python3-flask python3-waitress python3-lz4 python3-pil python3-qrcode python3-pymysql python3-pg8000 \
    python3-dateutil python3-redis python3-jwt python3-cryptography python3-ldap3 ca-certificates curl xz-utils && \
  rm -rf /debs/partial /debs/lock && chmod -R a+rX /debs'
```

On Debian 12 and Ubuntu 22.04, whose own pg8000 cannot sign in to PostgreSQL 14 and later (and on Ubuntu 22.04, whose
redis-py the cache cannot use), the install also takes the pure-Python files of `host/requirements-db.txt` and
`host/requirements-cache.txt` from `kit/wheels`:
`pip download --no-deps --require-hashes -r host/requirements-db.txt -r host/requirements-cache.txt -d kit/wheels`.

If the closed network has a mirror of your distribution's packages, the system finds them itself: leave out `debs`. Use
a mirror too if the server refuses these packages because they depend on versions other than the ones it has.

And these, into `kit` under these names:

| File | From |
|---|---|
| `apktool.jar` | `https://github.com/iBotPeaches/Apktool/releases/download/v2.12.1/apktool_2.12.1.jar` |
| `uber-apk-signer.jar` | `https://github.com/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar` |
| `7zip.tar.xz` | `https://www.7-zip.org/a/7z2501-linux-x64.tar.xz` (`7z2501-linux-arm64.tar.xz` on an ARM server) |
| `opendmtq-phone-runtime-1.2.3-android-arm64-armv7.zip` | `https://github.com/kanggu12/openDMTQ/releases/download/v1.2.3/opendmtq-phone-runtime-1.2.3-android-arm64-armv7.zip` |
| `opendmtq-pc-client-1.2.3-windows-x64-setup.exe` | `https://github.com/kanggu12/openDMTQ/releases/download/v1.2.3/opendmtq-pc-client-1.2.3-windows-x64-setup.exe` |
| `releases.win.json`, `opendmtq.client-1.2.3-full.nupkg`, `opendmtq.client-1.2.3-delta.nupkg` | The same release's files of these names: the PC clients' updates |
| `opendmtq-1.2.3-sha256sums.txt`, `opendmtq-1.2.3-sha256sums.txt.sig` | The same release's checksums and their signature |
| `opendmtq-source.tar.gz` | `https://github.com/kanggu12/openDMTQ/archive/refs/tags/v1.2.3.tar.gz` |

On the closed computer, as the user who will run the server, beside the `kit` folder:

```sh
tar -xzf kit/opendmtq-source.tar.gz
cd openDMTQ-1.2.3
host/install.sh --from ../kit
./opendmtq setup
```

`host/install.sh` checks each of the three programs against the hash of the copy that was tested, and the app builder
checks the runtime, the installer and the PC clients' updates against the release's signed checksums. The one command of
the quick start needs the internet, so it is not for here.

## The PC clients' updates

A PC client takes its updates from the server it plays on ([the PC client](windows-player.md#updates)), so on a closed
network it updates when the server has them: the update of the version of the installer the server hands out. The server
takes them, the first it has:

- **Docker Compose and Kubernetes:** a release's tools image brings them.
- **A Linux host install:** the kit above, whose files `host/install.sh` puts in place.
- **The Windows bundle:** the zip cannot bring them, as the release's checksums name the zip's own hash. Put the release's
  `releases.win.json`, `opendmtq.client-1.2.3-full.nupkg`, `opendmtq.client-1.2.3-delta.nupkg`,
  `opendmtq-1.2.3-sha256sums.txt` and `opendmtq-1.2.3-sha256sums.txt.sig` in `data\apk\pc-client-updates` and build the
  app again, or restart the server.

The server checks them against the release's checksums and the OpenDMTQ project's signature over them (the key
`8ead95551a5d5d216dca12de20138465d4cfbcec48ec2b2611c9e49fc47b77d7`, [a release's files](install.md#a-releases-files)) before
it hands any out, at `/updates/` on its one port. Files that do not match are refused, and the admin pages' **App** page
says so. Without them, the PC clients update with the installer from the site's **Download** page.

## macOS

The host install takes Apache, PHP, Java and Python from Homebrew and the Python libraries from PyPI, and neither installs from
files carried in. This cannot be done on a closed network: run Docker Compose on the Mac instead.

## Updates

Your settings and data are in the folder of the first install, so the new source goes over it. Fetch the new release as above,
and carry it in. Below, `<first install>` is that folder: `openDMTQ-` and the version you first installed.

- **Windows:** close the server's window, and unpack the new zip where you unpacked the first.
- **Docker Compose:** load the new images and unpack the source over the first install's folder. Then, in that folder's `.env`,
  put the new version in the two image lines, and start it:

  ```sh
  docker load -i opendmtq-images.tar.gz
  tar -xzf opendmtq-source.tar.gz --strip-components=1 -C <first install>
  cd <first install>
  ./opendmtq up
  ```

- **Kubernetes:** the new images, then `helm upgrade` from the new chart's file.
- **A Linux host install:** with the new `kit` beside the first install's folder:

  ```sh
  <first install>/opendmtq stop
  tar -xzf kit/opendmtq-source.tar.gz --strip-components=1 -C <first install>
  cd <first install>
  host/install.sh --from ../kit
  ./opendmtq start
  ```

## The phones

Phones reach the server by its address, so they only have to be on its network. Three things are different without internet:

- **Android may say the Wi-Fi has no internet.** Choose to stay connected. If the game then cannot reach the server,
  turn mobile data off: with it on, Android may keep sending everything there.
- **Give the server a fixed address.** The app has it built in, and a closed network often has nothing that keeps it the
  same. Set it on the computer or in the router's settings before the setup. A computer on several networks has to be
  told which one the phones are on: on Windows and on a host install in the setup's address step, with Docker Compose
  with `./opendmtq setup --host <address>`.
- **Play Protect may say it cannot check the app.** Install anyway, as with an app from anywhere but a store.

## What does not work

| What | Why | Instead |
| :--- | :--- | :--- |
| The one command, `git clone` and `git fetch`, `./opendmtq` building its own images | They fetch from the internet | The steps above, with each new release |
| `./opendmtq runtime --build` | It fetches Android's tools | The release's `opendmtq-phone-runtime-1.2.3-android-arm64-armv7.zip` in `data/apk`, or a release's tools image |
| The PC client's installer on a host install without the kit's copy | The builder fetches it from the release of the server's version (else the latest), and after a fetch that failed it waits a day to try again | The release's `opendmtq-pc-client-1.2.3-windows-x64-setup.exe` in `data/apk` ([the PC client's installer](admin.md#the-pc-clients-installer)), which the builder keeps as `OpenDMTQ-Setup.exe` with the version from its name. It stays there: once it is a week old, or the server was updated past it, the builder looks for a newer one, at most once a day, and keeps it when there is none to be had |
| Playing from outside, `./opendmtq expose` | There is no outside | |

If the runtime for newer phones did not make it, the app is still built and runs on phones that run 32-bit apps. The setup says
why, and with Docker Compose `./opendmtq doctor` too. Put the release's `opendmtq-phone-runtime-1.2.3-android-arm64-armv7.zip`
in `data/apk`, and build the app again: the server takes the file from there.

## How this was tried

`tests/closed/run.sh` goes through the steps above on a network with no way out, for Docker Compose, a host install and
Kubernetes, and `CLOSED=1 tests/windows/wine.sh` for the Windows bundle under Wine. Each first checks that the internet really
is out of reach. `tests/closed/game.sh` tries the game the same way, on an emulator that can reach the server and nothing else:
install, first start, a song downloaded and played to its result, the shop. What Android says on a real phone about a Wi-Fi
without internet differs from phone to phone, and has not been gone through on each.

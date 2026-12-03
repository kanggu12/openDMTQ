#!/usr/bin/env bash
# Installs what OpenDMTQ needs to run without containers; ./opendmtq then runs the server that way.
#
#   host/install.sh              Debian or Ubuntu (apt), or macOS (Homebrew)
#   host/install.sh --from DIR   Debian or Ubuntu with no internet: all of it from a folder carried in (docs/closed-network.md)
#   host/install.sh --uninstall  removes .host/ and the link on the PATH (data/ and the system packages stay)
#
# System packages: Apache with PHP's module, the PHP command line with SQLite, MySQL's and PostgreSQL's drivers and
# mbstring, Java, and Python with the admin pages' libraries and the database drivers (PyMySQL, pg8000) and the cache's
# (redis). Into .host/ (beside data/, never committed): a Python environment that sees them (on Debian 12, whose pg8000
# cannot sign in to PostgreSQL 14 and later, with the newer pg8000 of host/requirements-db.txt), the pinned Android
# tools (apktool, uber-apk-signer) and the official 7-Zip, each checked against the hash of the copy that was tested.
# Safe to run again: it only does what is missing.
set -euo pipefail

# The clone this script is in, and this install's own folder in it.
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
LOCAL=$REPO/.host
# Where apt keeps the lists of packages it fetched from the system's sources (none at all: no source ever answered).
APT_LISTS=${APT_LISTS:-/var/lib/apt/lists}
# sudo for the system's own folders and packages, unless this already runs as root.
SUDO=""
if [[ $(id -u) -ne 0 ]]; then
  SUDO=sudo
fi

# The command line's colours (cli/opendmtq_cli/look.py COLOURS: ok #8cf23d, bad #ff5f72), so that the install's lines and
# the program's after them on one screen are one green: 24-bit where the terminal says it has it (COLORTERM), else the
# nearest of the 256 colours; none on a stream that is no terminal (a log), with NO_COLOR set or TERM dumb. Decided once,
# here, for each stream as it is: inside $(...) a stream is a pipe.
shows_colour() { [[ -t $1 && -z ${NO_COLOR+x} && ${TERM:-} != dumb ]]; }
OK_ON="" BAD_ON="" BOLD_ON="" OUT_OFF="" ERR_OFF=""
if [[ ${COLORTERM:-} == truecolor || ${COLORTERM:-} == 24bit ]]; then
  ok_code=$'\033[38;2;140;242;61m' bad_code=$'\033[38;2;255;95;114m'
else
  ok_code=$'\033[38;5;119m' bad_code=$'\033[38;5;203m'
fi
if shows_colour 1; then
  OK_ON=$ok_code BOLD_ON=$'\033[1m' OUT_OFF=$'\033[0m'
fi
if shows_colour 2; then
  BAD_ON=$bad_code ERR_OFF=$'\033[0m'
fi

ok()   { printf '  %sok%s    %s\n' "$OK_ON" "$OUT_OFF" "$*"; }
step() { printf '\n%s%s%s\n' "$BOLD_ON" "$*" "$OUT_OFF"; }
note() { printf '  note  %s\n' "$*"; }
fail() { printf '  %serror%s %s\n' "$BAD_ON" "$ERR_OFF" "$*" >&2; exit 1; }

# The pinned downloads: name, address, SHA-256. The same apktool and signer as the tools image (tools/Dockerfile).
APKTOOL_URL=https://github.com/iBotPeaches/Apktool/releases/download/v2.12.1/apktool_2.12.1.jar
APKTOOL_SHA=66cf4524a4a45a7f56567d08b2c9b6ec237bcdd78cee69fd4a59c8a0243aeafa
SIGNER_URL=https://github.com/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar
SIGNER_SHA=e1299fd6fcf4da527dd53735b56127e8ea922a321128123b9c32d619bba1d835
# This repository's own copies of the two, by the same SHA-256 (the release named build-inputs, which the Windows bundle's
# build falls back to as well, host/windows/build.sh): the next address when a maker's does not give the file.
MIRROR=https://github.com/kanggu12/openDMTQ/releases/download/build-inputs
# Official 7-Zip 25.01: the distributions' 7-Zip and p7zip leave out RAR, which the game's archives use.
SEVENZIP_LINUX_X64_URL=https://www.7-zip.org/a/7z2501-linux-x64.tar.xz
SEVENZIP_LINUX_X64_SHA=4ca3b7c6f2f67866b92622818b58233dc70367be2f36b498eb0bdeaaa44b53f4
SEVENZIP_LINUX_ARM64_URL=https://www.7-zip.org/a/7z2501-linux-arm64.tar.xz
SEVENZIP_LINUX_ARM64_SHA=39c5140f02ce4436599303c59a149f654cb1bbc47cdc105a942120d747ae040d
SEVENZIP_MAC_URL=https://www.7-zip.org/a/7z2501-mac.tar.xz
SEVENZIP_MAC_SHA=26aa75bc262bb10bf0805617b95569c3035c2c590a99f7db55c7e9607b2685e0
# 7-Zip's own releases on GitHub hold the same three files under the same names, by the same SHA-256: each one's next
# address.
SEVENZIP_GITHUB=https://github.com/ip7z/7zip/releases/download/25.01

# Debian's and Ubuntu's packages: what the system asks for, from its own sources or from the folder carried in.
# The database's drivers beside SQLite's: PHP's PDO for MySQL and MariaDB (php-mysql) and for PostgreSQL (php-pgsql), and
# Python's (python3-pymysql, python3-pg8000, with python3-dateutil, which the newer pg8000 of host/requirements-db.txt
# needs and Debian 12's own does not bring); and the cache's client for the Python parts (python3-redis). A server that
# keeps SQLite runs none of them.
# For signing in through a provider of the owner's: PyJWT (OpenID Connect), ldap3 (a directory) and cryptography (the
# tokens' signatures, the providers' secrets). Each release's own is new enough, Ubuntu 22.04's oldest of all.
APT_PACKAGES=(
  apache2 libapache2-mod-php php-cli php-sqlite3 php-mbstring php-mysql php-pgsql
  default-jre-headless
  python3 python3-venv python3-flask python3-waitress python3-lz4 python3-pil python3-qrcode
  python3-pymysql python3-pg8000 python3-dateutil python3-redis
  python3-jwt python3-cryptography python3-ldap3
  ca-certificates curl xz-utils
)
# The oldest pg8000 the data layer signs in to PostgreSQL with (SCRAM, which PostgreSQL 14 and later ask for): Debian
# 12's own is 1.10.6, Ubuntu 22.04's 1.23.0, and neither release has scramp.
PG8000_OLDEST=1.30
# The oldest redis-py the cache's client runs on (its retry rules): Ubuntu 22.04's own is 3.5.3.
REDIS_OLDEST=4.3
# The oldest PHP and Python the server runs on (host/opendmtq_host/programs.py): a system whose own packages are older
# (Debian 11 and Ubuntu 20.04 have PHP 7.4) is told so before apt installs anything, with the systems that have them.
PHP_OLDEST=8.1
PYTHON_OLDEST=3.9
# The folder carried in (--from), on a network with no way out: empty when things are downloaded.
KIT=""

# A file put in its place only when whole and when its hash is the expected one: from the folder carried in, where it has
# the name it has here, or downloaded from the first of its addresses that gives that file.
#   fetch <SHA-256> <where it goes> <address>...
fetch() {
  local sha=$1 dest=$2 url said status answer host
  shift 2
  # There already, as tested (a file that is not is fetched again, without a word about the one it replaces).
  if [[ -f $dest ]] && echo "$sha  $dest" | sha_check >/dev/null 2>&1; then
    return 0
  fi
  mkdir -p "$(dirname "$dest")"
  if [[ -n $KIT ]]; then
    cp "$KIT/$(basename "$dest")" "$dest.part" || fail "$(basename "$dest") is not in $KIT (docs/closed-network.md)"
    echo "$sha  $dest.part" | sha_check >/dev/null 2>&1 \
      || { rm -f "$dest.part"; fail "$KIT/$(basename "$dest") is not the tested file (its SHA-256 differs)"; }
    mv "$dest.part" "$dest"
    return 0
  fi
  while [[ $# -gt 0 ]]; do
    url=$1
    shift
    # A stalled download (under 100 KB/s for a minute) is cut and tried again rather than waited on for ever. curl's
    # exit status and the server's answer, for the note below.
    status=0
    answer=$(curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 30 --speed-limit 100000 --speed-time 60 \
      -w '%{http_code}' -o "$dest.part" "$url" 2>/dev/null) || status=$?
    if [[ $status -eq 0 ]]; then
      if echo "$sha  $dest.part" | sha_check >/dev/null 2>&1; then
        mv "$dest.part" "$dest"
        return 0
      fi
      # A page of the maker's own, or a newer file under the old name: never taken.
      said="gave another file (its SHA-256 is not the tested one's)"
    else
      said=$(download_words "$status" "$answer")
    fi
    rm -f "$dest.part"
    # Said in words, by the address's host, and the next address tried: one that is down, or that no longer has the
    # file, stops nothing while another has the same file.
    host=${url#*://}
    note "$(basename "$dest"): ${host%%/*} $said${1:+; trying the next address}"
  done
  fail "could not download $(basename "$dest") as tested, from any of its addresses (above)"
}

# What an address that did not give a file did, in words, from curl's exit status ($1) and the server's answer ($2).
download_words() {
  case $1 in
    22) printf 'answered %s\n' "$2" ;;
    6) printf 'was not found (no such name)\n' ;;
    7) printf 'took no connection\n' ;;
    28) printf 'was too slow\n' ;;
    35 | 51 | 58 | 59 | 60 | 77 | 80 | 83 | 90 | 91) printf 'could not be reached securely\n' ;;
    *) printf 'stopped the download (curl %s)\n' "$1" ;;
  esac
}

# sha256sum on Linux, shasum on macOS; reads "hash  file" lines.
sha_check() {
  if command -v sha256sum >/dev/null; then
    sha256sum -c --quiet -
  else
    shasum -a 256 -c --quiet -
  fi
}

# apt-get for the system's packages (through sudo, asking nothing), how far it is said as it goes (apt_progress, from
# apt's own report of it on its output, APT::Status-Fd), everything else it and dpkg say into .host/apt.log. On a failure
# the last of that, and the install stops. apt's words in English whatever the system's language (the install's own are,
# and its failures are read by them), the figures in its report always with a point.
apt_get() {
  local log=$LOCAL/apt.log what=packages
  [[ $1 == update ]] && what=lists
  # shellcheck disable=SC2094  # apt and apt_progress only add to the log, neither reads it.
  if ! $SUDO env DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANGUAGE= apt-get -qq -o APT::Status-Fd=1 "$@" 2>>"$log" \
      | apt_progress "$log" "$what"; then
    # Packages not found where the update reached none of the system's sources, which apt only warns of (it goes on with
    # the lists it had: on a new system none at all): that is the reason, said by the sources and what kept each away,
    # rather than the packages it then could not find. Where some source answered (it keeps lists), apt's own lines
    # below name the packages it did not find.
    local unreached=""
    if [[ $what == packages ]] && ! compgen -G "$APT_LISTS/*_Packages*" >/dev/null \
        && grep -qE "^E: (Unable to locate package|Package '.*' has no installation candidate)" "$log"; then
      unreached=$(grep -E '^W: Failed to fetch ' "$log" | sed -E 's#^W: Failed to fetch [a-z]+://([^/ ]+)[^ ]* +#\1: #' \
        | awk -F': ' '!seen[$1]++' | head -n 3 | cut -c1-150 || true)
    fi
    if [[ -n $unreached ]]; then
      printf '%s\n' "$unreached" | sed 's/^/        /' >&2
      fail "apt could not reach this system's package sources (the lines above), so it found none of the packages; all it said is in $log"
    fi
    # apt's own words for what went wrong, as it wrote them.
    tail -n 6 "$log" | sed 's/^/        /' >&2
    if [[ $what == lists ]]; then
      fail "apt could not update the list of packages (the lines above; all it said is in $log)"
    fi
    fail "apt could not install the system's packages (the lines above; all it said is in $log)"
  fi
}

# apt's report of how far it is, one line of it at a time on the input ("dlstatus:<file>:<percent>:Retrieving file <n> of
# <all>" while it downloads, "pmstatus:<package>:<percent>:<what>" while it unpacks and sets up), said in the install's
# own words with the percent in the state's column: on a terminal one line drawn again in place, cleared at the end (the
# step's ok takes its place); elsewhere (a log) a line as each stage starts and at each quarter of it. Every other line
# (dpkg's, apt's) goes into the log $1. $2: what apt downloads, the lists of packages (update) or the packages.
apt_progress() {
  local log=$1 what=$2 line pct words="" all="" drawn="" stage="" quarter=0 live=""
  [[ -t 1 ]] && live=yes
  while IFS= read -r line; do
    case $line in
      dlstatus:*)
        # How many files in all, from its words (in English; in another language "the" stands for the number).
        [[ $line =~ \ of\ ([0-9]+)$ ]] && all=${BASH_REMATCH[1]}
        if [[ $what == lists ]]; then
          words="Updating the list of packages"
        else
          words="Downloading ${all:-the} packages"
        fi
        ;;
      pmstatus:*)
        # As many as it downloaded (from the folder carried in, none: "the").
        words="Installing ${all:-the} packages"
        ;;
      *)
        printf '%s\n' "$line" >>"$log"
        continue
        ;;
    esac
    # The percent: the line's first field that is a figure with a point (a package's name never is one).
    [[ $line =~ :([0-9]+)[.,][0-9]+: ]] || continue
    pct=${BASH_REMATCH[1]}
    if [[ -n $live ]]; then
      # Drawn again only when what it shows changes.
      if [[ "$pct $words" != "$drawn" ]]; then
        printf '\r\033[K  %-6s%s' "$pct %" "$words"
        drawn="$pct $words"
      fi
    elif [[ $words != "$stage" ]] || (( pct / 25 > quarter )); then
      # A log: the stage as it starts, then each quarter it reaches.
      [[ $words != "$stage" ]] && quarter=0
      stage=$words
      (( pct / 25 > quarter )) && quarter=$((pct / 25))
      printf '  %-6s%s\n' "$pct %" "$words"
    fi
  done
  # The terminal's line cleared, for the step's next line in its place.
  [[ -z $drawn ]] || printf '\r\033[K'
}

# Where the command goes: /usr/local/bin when this user or sudo (without asking again) may write there, else
# ~/.local/bin.
link_dir() {
  if [[ -w /usr/local/bin ]]; then
    echo /usr/local/bin
  elif [[ -n $SUDO ]] && sudo -n true 2>/dev/null; then
    echo /usr/local/bin
  else
    echo "$HOME/.local/bin"
  fi
}

# A file of the kit: the newest one named by the pattern $1 (a release's name, with the version in it), else the one
# named $2 (the program's own name, as an older kit has it); nothing without a kit or such a file.
kit_file() {
  [[ -n $KIT ]] || return 0
  local found
  # Newest by the version's numbers (0.11.0 after 0.9.0): sort -V on the names, which differ only in the version.
  # compgen fails when nothing matches, which is no failure here (pipefail and set -e would end the install).
  found=$(cd "$KIT" && { compgen -G "$1" || true; } | sort -V | tail -n 1)
  if [[ -n $found ]]; then
    printf '%s\n' "$KIT/$found"
  elif [[ -f $KIT/$2 ]]; then
    printf '%s\n' "$KIT/$2"
  fi
}

uninstall() {
  step "Removing the host install"
  # The link on the PATH, when it is this clone's.
  for dir in /usr/local/bin "$HOME/.local/bin"; do
    if [[ -L $dir/opendmtq ]] && [[ $(readlink "$dir/opendmtq") == "$REPO/opendmtq" ]]; then
      if [[ -w $dir ]]; then rm -f "$dir/opendmtq"; else $SUDO rm -f "$dir/opendmtq"; fi
      ok "removed $dir/opendmtq"
    fi
  done
  # The Python environment, the pinned tools and the marker: ./opendmtq is the Docker command line again.
  rm -rf "$LOCAL"
  ok "removed $LOCAL (data/ is left as it is)"
}

# candidate <package>: the version apt would install from the system's sources, as its numbers alone ("2:8.1+92ubuntu1"
# is 8.1, "3.10.6-1~22.04.1" 3.10.6); nothing when apt knows none.
candidate() {
  LC_ALL=C.UTF-8 LANGUAGE='' apt-cache policy "$1" 2>/dev/null | sed -n 's/^ *Candidate: *//p' | head -n 1 | sed -e 's/^[0-9]*://' -e 's/[+~-].*//' \
    -e 's/^(none)$//'
}

# older <version> <oldest>: true when the version comes before the oldest (sort -V's order).
older() {
  [[ $1 != "$2" ]] && [[ $(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n 1) == "$1" ]]
}

# The system's PHP and Python, as apt would install them, held to the oldest the server runs on: an older system stops
# here, before apt installs anything, in words that name what it has and what it takes. One whose apt knows neither
# goes on (apt's own words come at the install).
system_new_enough() {
  local php python
  php=$(candidate php-cli)
  python=$(candidate python3)
  if { [[ -n $php ]] && older "$php" "$PHP_OLDEST"; } || { [[ -n $python ]] && older "$python" "$PYTHON_OLDEST"; }; then
    fail "this system's packages are PHP ${php:-?} and Python ${python:-?}; OpenDMTQ runs on PHP $PHP_OLDEST and Python $PYTHON_OLDEST or newer, as Debian 12 and Ubuntu 22.04 and their newer releases have them. Nothing was installed; on this system, Docker Compose runs it (README)"
  fi
}

# Debian and Ubuntu: everything from the distribution, the Python libraries included (as in the tools image).
install_apt() {
  step "System packages (apt)"
  # A user's run asks sudo for the system's packages: a system without it (Debian's minimal install) is told how to have
  # it, before anything is done.
  if [[ -n $SUDO ]] && ! command -v sudo >/dev/null; then
    fail "this system has no sudo, which installs the system's packages for $(id -un). As root: apt-get install sudo, then usermod -aG sudo $(id -un); sign in again as $(id -un) and run this again"
  fi
  # Apache comes with a service of its own that takes port 80: noted now, so that a service this script brings is
  # turned off again (OpenDMTQ runs its own Apache), and one that was there before is left alone.
  local had_apache=no
  if dpkg -s apache2 >/dev/null 2>&1; then
    had_apache=yes
  fi
  # What apt and dpkg say besides how far they are, for when it goes wrong: this run's alone.
  mkdir -p "$LOCAL"
  : > "$LOCAL/apt.log"
  if [[ -n $KIT && -d $KIT/debs ]]; then
    compgen -G "$KIT/debs/*.deb" >/dev/null || fail "$KIT/debs has no packages in it (docs/closed-network.md)"
    # Carried in: apt puts them in the order they need, which dpkg by itself does not.
    apt_get install -y --no-install-recommends "$KIT"/debs/*.deb
  else
    # From the system's sources: on a closed network without packages carried in, its own mirror.
    apt_get update
    system_new_enough
    apt_get install -y --no-install-recommends "${APT_PACKAGES[@]}"
  fi
  ok "Apache, PHP, Java, Python's libraries and the database drivers"
  if [[ $had_apache == no ]] && command -v systemctl >/dev/null && systemctl is-enabled apache2 >/dev/null 2>&1; then
    $SUDO systemctl disable --now apache2 >/dev/null 2>&1 || true
    ok "the system's own Apache service is off (OpenDMTQ starts its own)"
  fi
  # A Python environment that sees the distribution's libraries.
  python3 -m venv --system-site-packages "$LOCAL/venv"
  # Where the distribution's pg8000 is older than the data layer's oldest (Debian 12, Ubuntu 22.04): the pinned one,
  # with the two libraries it needs, into the environment, where it comes before the system's.
  if ! has_python_library pg8000 "$PG8000_OLDEST"; then
    pinned requirements-db.txt "the database drivers"
    ok "pg8000 for PostgreSQL's sign-in (host/requirements-db.txt)"
  fi
  # The same for the cache's client where the distribution's redis-py is older than its oldest (Ubuntu 22.04).
  if ! has_python_library redis "$REDIS_OLDEST"; then
    pinned requirements-cache.txt "the cache's client"
    ok "redis-py for the cache (host/requirements-cache.txt)"
  fi
}

# has_python_library <module> <oldest>: true when the environment's Python has the module at that version or newer.
has_python_library() {
  "$LOCAL/venv/bin/python" - "$1" "$2" <<'PY'
import importlib, sys
try:
    module = importlib.import_module(sys.argv[1])
except ImportError:
    sys.exit(1)
have = tuple(int(p) for p in str(getattr(module, "__version__", "0")).split(".")[:2] if p.isdigit())
sys.exit(0 if have >= tuple(int(p) for p in sys.argv[2].split(".")) else 1)
PY
}

# pinned <list> <what it holds>: the files host/<list> names, each by its hash, into the environment: from PyPI, or from
# the folder carried in with --from (its wheels).
pinned() {
  if [[ -n $KIT ]]; then
    [[ -d $KIT/wheels ]] || fail "$KIT/wheels is not there: this system needs $2 of host/$1 (docs/closed-network.md)"
    "$LOCAL/venv/bin/pip" install -q --no-index --find-links "$KIT/wheels" --no-deps --require-hashes \
      -r "$REPO/host/$1" || fail "$2 in $KIT/wheels are not the tested ones (host/$1)"
  else
    "$LOCAL/venv/bin/pip" install -q --no-deps --require-hashes -r "$REPO/host/$1" \
      || fail "could not install $2 of host/$1"
  fi
}

# macOS: Homebrew's Apache, PHP, Java and Python; the Python libraries into the environment from PyPI.
install_brew() {
  step "System packages (Homebrew)"
  command -v brew >/dev/null || fail "Homebrew is needed: see https://brew.sh"
  # Homebrew reports nothing of how far it is: what it does, and how long it takes, said before it.
  printf '  %s\n' "Homebrew installs Apache, PHP, Java and Python. This takes a few minutes."
  brew install --quiet httpd php openjdk python@3.12 >/dev/null
  ok "Apache, PHP, Java and Python"
  # Homebrew's Apache is a service only when asked (brew services); nothing to turn off.
  "$(brew --prefix)/opt/python@3.12/bin/python3.12" -m venv "$LOCAL/venv"
  "$LOCAL/venv/bin/pip" install -q "Flask>=3.0" "waitress>=3.0" "lz4>=4.3" "Pillow>=10.2" "qrcode>=7.4" \
    "PyMySQL>=1.0" "pg8000>=1.30" "redis>=4.3" "PyJWT>=2.10.1" "cryptography>=43" "ldap3>=2.9"
  ok "Flask, waitress, lz4, Pillow, qrcode, the database's and the cache's drivers, and the sign-in providers' libraries"
}

main() {
  # The server runs as the user who installs it: as root, Apache would have to be told whom to become, and every file
  # would end up root's. sudo is asked for where it is needed.
  if [[ $(id -u) -eq 0 && ${1:-} != --uninstall ]]; then
    fail "please run this as the user who will run the server, not as root. A computer with root alone gets that user first, as root: adduser <name>, then apt-get install sudo where there is none, and usermod -aG sudo <name>; sign in as <name> and run this again"
  fi
  if [[ ${1:-} == --uninstall ]]; then
    uninstall
    return
  fi
  if [[ ${1:-} == --from ]]; then
    [[ -d ${2:-} ]] || fail "--from needs the folder carried in (docs/closed-network.md)"
    KIT=$(cd "$2" && pwd)
  fi
  case "$(uname -s)" in
    Linux)
      command -v apt-get >/dev/null || fail "this script knows Debian and Ubuntu (apt); elsewhere, use Docker (README)"
      install_apt
      ;;
    Darwin)
      # Homebrew and PyPI do not install from a folder.
      [[ -z $KIT ]] || fail "on a Mac this cannot be done without the internet: use Docker Compose (docs/closed-network.md)"
      install_brew
      ;;
    *)
      fail "unsupported system $(uname -s); on Windows, use the Windows bundle (README)"
      ;;
  esac

  step "The tools OpenDMTQ pins"
  # The tools package and the command line's modules, found by the environment's Python in isolated mode (-I) too.
  site=$("$LOCAL/venv/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
  printf '%s\n' "$REPO/tools" "$REPO/cli" > "$site/opendmtq.pth"
  ok "Python environment in .host/venv"
  # Each from its maker, else from this repository's copy of the tested file.
  fetch "$APKTOOL_SHA" "$LOCAL/jars/apktool.jar" "$APKTOOL_URL" "$MIRROR/apktool.jar"
  fetch "$SIGNER_SHA" "$LOCAL/jars/uber-apk-signer.jar" "$SIGNER_URL" "$MIRROR/uber-apk-signer.jar"
  ok "apktool 2.12.1 and uber-apk-signer 1.3.0"
  # The 7-Zip for this system and processor.
  local url sha
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) url=$SEVENZIP_LINUX_X64_URL; sha=$SEVENZIP_LINUX_X64_SHA ;;
    Linux-aarch64|Linux-arm64) url=$SEVENZIP_LINUX_ARM64_URL; sha=$SEVENZIP_LINUX_ARM64_SHA ;;
    Darwin-*) url=$SEVENZIP_MAC_URL; sha=$SEVENZIP_MAC_SHA ;;
    *) fail "no official 7-Zip build for $(uname -s) $(uname -m)" ;;
  esac
  # From 7-Zip's site, else from its releases on GitHub (the same file, by its name).
  fetch "$sha" "$LOCAL/downloads/7zip.tar.xz" "$url" "$SEVENZIP_GITHUB/${url##*/}"
  mkdir -p "$LOCAL/bin" "$LOCAL/share/7-zip"
  tar -xJf "$LOCAL/downloads/7zip.tar.xz" -C "$LOCAL/bin" 7zz
  # Its license stays beside it.
  tar -xJf "$LOCAL/downloads/7zip.tar.xz" -C "$LOCAL/share/7-zip" License.txt readme.txt
  ok "7-Zip 25.01"
  # The runtime for newer phones, where the app builder takes it from: as a release names it, or under the program's own
  # name (an older kit); the builder takes either (tools/opendmtq_tools/runtime.py).
  local runtime_zip setup_exe
  runtime_zip=$(kit_file 'opendmtq-phone-runtime-*-android-arm64-armv7.zip' opendmtq-arm32-runtime.zip)
  if [[ -n $runtime_zip ]]; then
    mkdir -p "$REPO/data/apk"
    cp "$runtime_zip" "$REPO/data/apk/"
    ok "the runtime for newer phones, for the next app"
  elif [[ -n $KIT ]]; then
    note "opendmtq-phone-runtime-*-android-arm64-armv7.zip is not in $KIT: without it the app runs only on phones that run 32-bit apps"
  fi
  # The installer for Windows (the PC client), which the site hands to players set up for this server
  # (tools/opendmtq_tools/windows_client.py, which takes a release's name with the version in it, or the program's own
  # name with its .version beside it).
  setup_exe=$(kit_file 'opendmtq-pc-client-*-windows-x64-setup.exe' OpenDMTQ-Setup.exe)
  if [[ -n $setup_exe ]]; then
    mkdir -p "$REPO/data/apk"
    cp "$setup_exe" "$REPO/data/apk/"
    if [[ -f $setup_exe.version ]]; then
      cp "$setup_exe.version" "$REPO/data/apk/"
    fi
    ok "the installer for Windows, for the site"
  fi
  # The release's checksums and their signature, beside the two above: the app builder checks each against them
  # (tools/opendmtq_tools/signing.py); and with them the PC client's update feed and packages, which the site hands to
  # the launchers that play on this server (tools/opendmtq_tools/client_updates.py).
  local sums version name
  sums=$(kit_file 'opendmtq-*-sha256sums.txt' '')
  if [[ -n $sums && -f $sums.sig ]]; then
    mkdir -p "$REPO/data/apk/pc-client-updates"
    cp "$sums" "$sums.sig" "$REPO/data/apk/"
    cp "$sums" "$sums.sig" "$REPO/data/apk/pc-client-updates/"
    version=$(basename "$sums" | sed 's/^opendmtq-\(.*\)-sha256sums\.txt$/\1/')
    for name in releases.win.json "opendmtq.client-$version-full.nupkg" "opendmtq.client-$version-delta.nupkg"; do
      [[ ! -f $KIT/$name ]] || cp "$KIT/$name" "$REPO/data/apk/pc-client-updates/"
    done
    ok "the release's signed checksums, and the PC client's updates for the site"
  fi

  step "The opendmtq command"
  # From now on ./opendmtq in this clone runs the server without containers (the marker tells it so).
  date -u +%Y-%m-%dT%H:%M:%SZ > "$LOCAL/installed"
  ok "./opendmtq runs this install (host/opendmtq_host)"
  # On the PATH too, as the Docker install puts it (cli/install.sh).
  local dir
  dir=$(link_dir)
  mkdir -p "$dir" 2>/dev/null || $SUDO mkdir -p "$dir"
  if [[ -w $dir ]]; then
    ln -sfn "$REPO/opendmtq" "$dir/opendmtq"
  else
    $SUDO ln -sfn "$REPO/opendmtq" "$dir/opendmtq"
  fi
  ok "$dir/opendmtq"
  case ":$PATH:" in
    *":$dir:"*) ;;
    *) note "$dir is not on your PATH; add it, or run $REPO/opendmtq" ;;
  esac
  # What comes next, unless the one command that ran this goes on to it by itself (host/get.sh).
  if [[ -z ${OPENDMTQ_SETUP_FOLLOWS:-} ]]; then
    printf '\nNext: ./opendmtq setup (it finds the game files in Downloads or on the Desktop, or pass --from <folder>).\n'
  fi
}

# Run when executed; a test sources the file for its functions alone (cli/tests/test_repo.py).
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi

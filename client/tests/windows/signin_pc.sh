#!/bin/bash
# The PC of signin.sh, inside its container: Wine, the built PC client in /p, the stand-in site's address in /out/site.url.
set -u
fails=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; fails=$((fails + 1)); }
check() { local what=$1; shift; if "$@"; then pass "$what"; else fail "$what"; fi; }
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp >/dev/null 2>&1 &
export DISPLAY=:99
for _ in $(seq 50); do [ -e /tmp/.X11-unix/X99 ] && break; sleep 0.1; done
wineboot -i >/dev/null 2>&1; wineserver -w
# An address a program asks Windows to open goes to the script.
wine reg add 'HKCU\Software\Wine\WineBrowser' /v Browsers /d /t/signin_browser.sh /f >/dev/null 2>&1
SITE=$(cat /out/site.url)
LOCAL=$(winepath -u 'C:\users\root\AppData\Local' 2>/dev/null)
DATA=$LOCAL/OpenDMTQ/client
# The command line's program, its lines as they come (a filter that held them back would hide what it says while it waits).
cmd() { timeout 120 wine Z:\\p\\OpenDMTQ-cmd.exe "$@" < /dev/null 2>&1 | sed -u 's/\r$//'; return "${PIPESTATUS[0]}"; }
# The addresses that listen here, in the kernel's hex ("0100007F:1F90"), the site's own left out; IPv6's as they are.
SITE_PORT=$(printf '%04X' "${SITE##*:}")
listening() { awk '$4 == "0A" { print $2 }' /proc/net/tcp /proc/net/tcp6 | grep -v ":$SITE_PORT\$" | sort; }
wait_for() { local i; for i in $(seq $(($1 * 10))); do eval "$2" && return 0; sleep 0.1; done; return 1; }
nothing_listens() { wait_for 5 '[ "$(listening)" = "$BEFORE" ]'; }
hold() { rm -f /out/opened.txt /out/page.html; touch /out/hold; }
BEFORE=$(listening)

# ---- 1. from the command line
out=$(cmd --server "$SITE"); check "connected" grep -q "^Connected\|Stand-in" <<< "$out"
out=$(cmd --status); check "--status lists the service with its ID" grep -q 'sign-in services *:* *Club ID (club)' <<< "$out"
hold
cmd --sign-in-with > /out/signin.txt & job=$!
check "Windows' own call opened the browser with the address" wait_for 60 'grep -q "^$SITE/opendmtq/sso/start?provider=club&door=launcher&port=" /out/opened.txt 2>/dev/null'
# ---- 2. what listens while it waits
check "the address is printed too" wait_for 5 'grep -qF "$(cat /out/opened.txt)" /out/signin.txt'
port=$(sed -n 's/.*[?&]port=\([0-9]*\).*/\1/p' /out/opened.txt)
more=$(comm -13 <(echo "$BEFORE") <(listening))
[ "$more" = "0100007F:$(printf '%04X' "$port")" ] && pass "one port more listens, on 127.0.0.1 alone" || fail "listening while it waits: $more (port $port)"
rm -f /out/hold
wait "$job"; code=$?
[ "$code" = 0 ] && pass "signed in, exit 0" || { fail "exit $code"; cat /out/signin.txt; }
check "said with the account" grep -q '^Signed in as sena\.' /out/signin.txt
check "the browser's page says it" wait_for 5 'grep -q "<title>Signed in" /out/page.html 2>/dev/null'
check "nothing listens after it" nothing_listens
out=$(cmd --status); check "--status has the account" grep -q 'signed in *:* *sena$' <<< "$out"
cmd --sign-out >/dev/null
out=$(cmd --status); check "signed out" grep -q 'signed in *:* *no$' <<< "$out"

# ---- 3. the ends without a sign-in
echo rules_refuse > /out/answer; sleep 0.3
out=$(cmd --sign-in-with club); code=$?
[ "$code" = 2 ] && pass "refused, exit 2" || fail "refused: exit $code"
check "in the window's words" grep -q 'This server does not let this Club ID account sign in\.' <<< "$out"
check "nothing listens after a refusal" nothing_listens
rm -f /out/answer
# Ctrl+C typed in its terminal.
hold
mkfifo /tmp/keys
script -qefc 'wine Z:\\p\\OpenDMTQ-cmd.exe --sign-in-with' /out/ctrlc.txt < /tmp/keys > /dev/null 2>&1 & job=$!
exec 7> /tmp/keys
wait_for 60 '[ -s /out/opened.txt ]'; sleep 0.5
printf '\003' >&7
wait_for 10 '! kill -0 $job 2>/dev/null' || fail "Ctrl+C did not end it"
exec 7>&-
wait "$job"; code=$?
[ "$code" = 1 ] && pass "Ctrl+C, exit 1" || fail "Ctrl+C: exit $code"
check "Ctrl+C is said" grep -aq 'Cancelled\.' /out/ctrlc.txt
check "nothing listens after Ctrl+C" nothing_listens
# Killed, as a crash would end it.
hold
wine Z:\\p\\OpenDMTQ-cmd.exe --sign-in-with > /out/killed.txt 2>&1 < /dev/null &
wait_for 60 '[ -s /out/opened.txt ]'; sleep 0.5
[ "$(listening)" != "$BEFORE" ] || fail "nothing listened before the kill"
wine taskkill /f /im OpenDMTQ-cmd.exe > /dev/null 2>&1
check "nothing listens after the program was killed" nothing_listens
rm -f /out/hold

# ---- 4. the window
cmd --skip-guide >/dev/null
window() { xdotool search --onlyvisible --name '^OpenDMTQ$' 2>/dev/null | head -n 1; }
snap() { import -window root "/out/$1.png"; }
# A click at a place of the launcher's window, in its own pixels.
at() { eval "$(xdotool getwindowgeometry --shell "$(window)")"; xdotool mousemove $((X + $1)) $((Y + $2)) sleep 0.2 click 1 sleep 0.2 mousemove $((X + WIDTH - 40)) $((Y + HEIGHT - 20)); }
start_window() {
  wine Z:\\p\\OpenDMTQ.exe > /out/window.txt 2>&1 < /dev/null &
  wait_for 60 '[ -n "$(window)" ]' || { snap no-window; fail "no window"; return 1; }
  sleep 4
}
signed_in() { grep -q '"cookie": *"[^"]' "$DATA/settings.json"; }
ONLINE="66 300"; SERVICE="${SERVICE_AT:-480 456}"
hold
if start_window; then
  at $ONLINE; sleep 1.5; snap window-1-form
  at $SERVICE
  check "the window's button opened the browser" wait_for 15 '[ -s /out/opened.txt ]'
  sleep 1; snap window-2-waiting
  more=$(comm -13 <(echo "$BEFORE") <(listening))
  case $more in 0100007F:????) pass "the window listens on 127.0.0.1 alone" ;; *) fail "the window listens on: $more" ;; esac
  rm -f /out/hold
  check "the window signed in" wait_for 15 signed_in
  sleep 1.5; snap window-3-signed-in
  check "the window listens no more" nothing_listens
  # Out again, and closed while the browser has a sign-in.
  xdotool windowfocus --sync "$(window)" key alt+F4; wait_for 15 '[ -z "$(window)" ]' || fail "the window did not close"
  wineserver -w
  cmd --sign-out >/dev/null
  hold
  if start_window; then
    at $ONLINE; sleep 1.5; at $SERVICE
    wait_for 15 '[ -s /out/opened.txt ]' || fail "the second sign-in opened no browser"
    sleep 0.5; [ "$(listening)" != "$BEFORE" ] || fail "nothing listened before the window was closed"
    xdotool windowfocus --sync "$(window)" key alt+F4
    check "the window closed while the browser had a sign-in" wait_for 15 '[ -z "$(window)" ]'
    check "nothing listens after the window closed" nothing_listens
    signed_in && fail "a sign-in was kept after the window closed"
  fi
fi
rm -f /out/hold

# ---- 5. what is written down
cp "$DATA/settings.json" /out/ 2>/dev/null; cp "$DATA"/logs/launcher.log* /out/ 2>/dev/null
[ -s /out/launcher.log ] || fail "no launcher's log"
! grep -nE 'sso/start|[?&](code|challenge)=|verifier' /out/launcher.log /out/settings.json \
  && pass "no address or code of a sign-in in the log or the settings"
chmod -R a+rwX /out
echo "$fails failed"
[ "$fails" = 0 ]

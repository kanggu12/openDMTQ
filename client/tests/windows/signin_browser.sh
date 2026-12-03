#!/bin/bash
# The PC's browser in signin.sh: Wine gives it the address a program asked Windows to open. It notes it, waits while
# /out/hold is there (a player who is still on the service's page), and follows it to the page it ends on.
printf '%s\n' "$1" >> /out/opened.txt
while [ -e /out/hold ]; do sleep 0.1; done
curl -sSL -o /out/page.tmp "$1" 2>> /out/browser.log
mv /out/page.tmp /out/page.html

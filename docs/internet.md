# Playing from outside your home

For the server's owner: by default the server is reachable on your local network only. To play anywhere, give it a host
name that points at your public IP and forward one TCP port to it.

This guide is for Docker Compose, which brings the HTTPS the site's sign-in needs on the internet. A host install and
the Windows bundle have no HTTPS: their `host` command takes a host name too (`./opendmtq host myhome.example.com`
on a host install), and their sign-ins then go over the internet in plain HTTP.

## What you need

- **A host name.** Most routers offer free dynamic DNS (ASUS: `*.asuscomm.com`, ipTIME: `*.iptime.org`, others:
  DuckDNS, No-IP). It follows your public IP when it changes; a bare public IP would break the app the first time it
  changes.
- **A port forward.** On the router, forward TCP 8791, the server's port, to its LAN address. With chained routers (an ISP
  modem-router in front of your own, for example), every router in the chain needs the rule, each pointing at the next
  one's WAN address (the address the router in front gave it).
- **NAT loopback (hairpinning).** Phones at home also use the public name, so the router must send those connections
  back inside. Most routers do; if yours does not, phones at home cannot connect while phones outside can.

## Exposing the server

How a phone on mobile data reaches the server PC:

<p align="center">
  <img src="images/fig-internet.svg" alt="Playing from outside: a phone on mobile data and a browser look up the DDNS name, which follows your public IP, and connect to your router, which forwards TCP 8791 to the server PC. There the edge, the one public port, reads each connection's first bytes: plain HTTP goes to the plain door (the game, /apk, /ca.crt), TLS is ended and goes to the HTTPS door (the site and the download). The admin pages answer the server PC itself on the same port (localhost), and visits from elsewhere only after expose --admin-public, over HTTPS" width="100%">
</p>

```sh
./opendmtq expose myhome.example.com            # on the port the server has; --port for another
```

This sets `PUBLIC_HOST=myhome.example.com:8791` with the server's own port, takes the admin pages off the public port
(`--admin-public` keeps them there), rebuilds the app for that address, and (under WSL) opens the Windows firewall for
the port from anywhere. Phones install the new app over the old one. `./opendmtq port` shows the server's port.

With Docker Compose, `./opendmtq host` takes LAN addresses only, the addresses of your home network (a host install's
`host` also takes a name). To change the name or the port, run `expose` again. If the server PC's LAN address
changes, the app stays the same: point the router's port forward at the new address.

## Checking

`./opendmtq doctor` asks [check-host.net](https://check-host.net) to fetch `http://<name>:<port>/opendmtq/health.php`
from several countries and reports how many succeeded. A test from inside your network does not prove the forward works.

## What is exposed

| Path | Access |
|---|---|
| Game endpoints (`/DMQ`, `/api`, `/accounts`, ...) | Open to anyone, because the app has no way to sign in to the site. The game's own protocol trusts the phone's device id at its platform login, so anyone who reaches the port can create accounts, and whoever has a phone's device id signs in as its player. After that a sign-in is its game's own: the game's login takes only the token the platform login handed out, and a chart's start, a save or a purchase is taken only signed with the key that sign-in got. The game speaks plain HTTP, so whoever reads a player's requests on the way can sign as that player too. The site's sign-in does not change that. |
| The site (`/opendmtq/`: home, broadcasts, download, rankings, songs, players) and the app download (`/apk`) | Sign-in page first, whatever page is asked for, then that page: an account's ID and password, made on the admin pages' Accounts page (nobody makes their own). Repeated wrong passwords are slowed down. After 30 wrong passwords in ten minutes for accounts with admin rights, from all addresses together, those accounts wait, as on the admin pages. A sign-in or sign-out form on another site does nothing. Open without it: the sign-in page, its language switch, the licenses and the health check. The game's own score viewer (`/djmaxQ`, `/score`), which the game opens in its window, is behind the same sign-in. |
| Admin pages (`/opendmtq/admin/`) | With `expose --admin-public` (or `ADMIN_ON_PUBLIC_PORT=yes`): `https://<address>/opendmtq/admin/` from anywhere, over HTTPS only (a plain-HTTP visit is sent there), and the site's footer links to it. Without it they are not on the public port. On the server PC itself, the address `./opendmtq status` shows works (localhost, on the same port), never through a proxy: a visit with a header that a proxy adds to say whom it passes on (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `Via`) is one from elsewhere, whatever address it comes from. Docker Desktop and rootless Docker hand the server every visit from one address of their own, so there the admin pages are off without `--admin-public`. A forwarder on the server PC that sends none of those headers (a TCP tunnel to localhost) cannot be told apart from the server PC, nor, with Docker Engine, a container of the same machine that opens the server's port ([the security model](architecture.md#security-model)). |
| The API (`/opendmtq/api/v1/`) | Where the admin pages are, over HTTPS only, with a token from the Accounts page on every request. A request over plain HTTP is refused (`403 use_https`, with the HTTPS address), and nothing of it is passed on ([api.md](api.md)). |
| The way to a sign-in service and back (`/opendmtq/sso/`) | Open, also where the admin pages are kept to the server PC: players sign in to the site and the PC client through it. It does nothing without a service set on the admin pages' Sign-in page. The admin pages' own sign-in through a service begins and ends where those pages open: begun on the server PC's `localhost`, it goes back there. |
| `/opendmtq/health.php` | Open (no personal data). |
| `/ca.crt` | The server's own certificate authority (see HTTPS below). |

## HTTPS

A browser that asks for one of the site's pages over plain HTTP at a public address is sent to HTTPS, at the address it
asked for. A player who only gets a link then sees the certificate warning (below), unless the phone trusts the server's
authority. What stays on plain HTTP is what cannot go there: the game itself, `/apk` and `/ca.crt` (how a phone comes to
trust HTTPS at all), the health check, a browser inside an app such as KakaoTalk (it may offer no way past the warning),
and visits on a local network address, where HTTPS would only put the certificate warning in front of a new player (the
admin pages still go to HTTPS there). `/apk` answers on plain HTTP, but a browser that has not signed in goes through
the sign-in page, which is on HTTPS. While the edge proxy (below) runs without a certificate, nothing is redirected.
`doctor` checks the HTTPS door on the server PC.

The same port also answers HTTPS: `https://myhome.example.com:8791/` opens the site and the download encrypted (the
admin pages too, with `--admin-public`), while the game keeps talking plain HTTP on that port (on the local network
too, at `https://<address>:8791/`). The edge proxy, a small program in front of the server that holds the public
port (`server/edge/nginx.conf`), looks at the first bytes of each connection: a TLS handshake is decrypted there and
passed on to the server's HTTPS door, everything else goes to its plain door, each with the visitor's address. Only the
edge holds the certificate's key, never the server and its PHP code. Nothing else needs to be forwarded on the router.

The certificate comes from an authority the server makes for itself (`data/https`, made and renewed by `./opendmtq up`):
public authorities such as Let's Encrypt vouch for a server that answers on port 80 or 443, or for a name whose DNS its
owner proves (a certificate of the owner's, below). Browsers therefore warn
on the first visit ("Your connection is not private"); the visit can continue from there (Advanced, then Proceed). To
make a phone trust the server without the warning:

1. Open `http://myhome.example.com:8791/ca.crt` on the phone; it downloads `ca.crt`.
2. Settings, Security and privacy, More security settings, Install from device storage (or Encryption and credentials,
   Install a certificate), then CA certificate; pick `ca.crt`. The wording differs a little between phones.
3. Check it is the server's: under Trusted credentials (or View security certificates), User, open it and compare its
   SHA-256 fingerprint with the one `./opendmtq doctor` prints on the server PC. The download is plain HTTP, so on a
   network you do not trust, someone could hand you another certificate in its place; remove any that does not match.

The authority is limited to the server's own names (its host name, names under it, and localhost), may not sign e-mail
or URI names and only vouches for web servers. Browsers that honour these limits trust it for this server and nothing
else, even if its key ever leaked. Every change of address makes a new authority (`expose` with another name,
`expose --off`, `./opendmtq host` on the local network), which phones that installed the old one install again. `up`
renews the server certificate before it runs out (it lasts 825 days) and restarts the edge to use it; `doctor` warns 30
days ahead.

### A certificate of the owner's

The edge can answer HTTPS with a certificate of the owner's instead: one from an organisation's own authority, or one
from a public authority got by a DNS challenge, which needs no port 80 or 443.

```sh
./opendmtq https use chain.pem key.pem --ca ca.pem    # an authority of the owner's; a public one's chain without --ca
./opendmtq https                                      # the certificate in use and what /ca.crt hands out
./opendmtq https own                                  # the server's own certificate again
```

`chain.pem` is the certificate, then the authorities between it and the root, in one PEM file; `key.pem` its key,
without a password (the edge starts with nobody to type one). The server's own check (`server/edge/check.php`) runs on
them first: the key is the certificate's, the chain is whole and ends at that authority (or at one the system trusts),
the names cover the server's address (`PUBLIC_HOST` without its port) and every date is good. Otherwise it says why
and nothing changes. The files go to `data/https/serve/owner`, the edge starts again with them, and `/ca.crt` then
hands out the owner's authority, or nothing for a public one, which phones trust already. `./opendmtq https check
chain.pem key.pem` runs the same check and keeps nothing; `./opendmtq https` says the certificate's subject, issuer,
names, SHA-256 fingerprint and end. Every `up` checks it again before the edge starts, and the edge answers with the
server's own when it has ended, no longer covers the address or changed since its check. Renewing it is the owner's:
`doctor` says its end 30 days ahead, and `https use` takes the new one. A host install and the Windows bundle answer
on plain HTTP alone, and their `https` says so.

On the admin pages the Server page's **HTTPS** tile says which certificate answers, when it ends with the days left,
and its issuer or what `/ca.crt` hands out. Its **Change the certificate** goes in four steps
([the server's settings](admin.md#the-servers-settings)): **Now**, the certificate in use as a card (its subject and
issuer, its names, a bar of the time it has left between its dates, its SHA-256 fingerprint, what `/ca.crt` hands
out); **Files**, the chain, its key and the owner's authority, each dropped in or given by a path on the server PC;
**Check**, the server's own check of them, item by item; **Use**, the `./opendmtq https use` line with those files and
the `./opendmtq https own` line, each with **Copy**, to run on the server PC: putting a certificate in use starts the
edge again, which the command line does.

The containers run unprivileged with a read-only root filesystem, and only the edge holds the certificate's key. The
game's protocol stays open as described above.

## Going back

```sh
./opendmtq expose --off
```

Returns to the local address on the port the server had there before `expose`, puts the admin pages back on the main
port, limits the Windows firewall rule to the local network (under WSL) and rebuilds the app. A server exposed before
0.12.0 goes to 8791, and so does one whose port another program has meanwhile (to the first free port after 8791 when
that is taken too). Remove the port forward from the router(s). The address is detected as `setup` detects it; give it
with `--host` when that fails, as it does with Docker Desktop while WSL runs in NAT mode: `./opendmtq expose --off
--host 192.168.x.y` with the PC's Windows LAN address (`ipconfig` shows it). Nothing changes until an address is found.

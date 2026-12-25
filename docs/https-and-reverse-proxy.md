# HTTPS & reverse proxy

By default Shelf serves HTTPS from the first start, with a self-signed
certificate it generates into `data/certs/`. HTTPS is the default because a
secure origin is mandatory for anything using `getUserMedia` — the barcode
scanner and Photo Intake's desktop webcam viewfinder — and for the offline
Store Mode (service workers). The one exception is Photo Intake's **Take
photo** button on a phone, which opens the native camera app via an HTML
capture input rather than `getUserMedia`, and so works even over plain
`http://`.

Behind a reverse proxy that already terminates TLS, set `SHELF_TLS=off` and
Shelf serves plain HTTP to the proxy instead (option 2 below).

## The certificate warning

On first visit every browser warns that the certificate is not trusted.
Clicking through is safe on your own LAN. The warning reappears per device
and, on some browsers, per session. Three ways to be rid of it:

### 1. Trust the certificate on each device

Download `data/certs/cert.pem` from the server and install it:

- **Android** — Settings → Security → Encryption & credentials → Install a
  certificate → **CA certificate**.
- **iOS / iPadOS** — open the `.pem` (AirDrop or a file share), install the
  profile in Settings, then enable full trust under Settings → General →
  About → Certificate Trust Settings.
- **Desktop** — import into the OS or browser trust store as a trusted root.

Make sure `CERT_SAN` included the IP/hostname you actually type; a
certificate trusted for `shelf` still warns for `192.168.1.100`. To fix it,
change `CERT_SAN` and restart Shelf, then re-install the new cert on your
devices.

**Renewal.** Shelf checks its certificate at every HTTPS start. It replaces
its own certificate when it is within 30 days of expiry (certificates last
730 days) or no longer matches `CERT_SAN`, and the start-up log says so.
Each replacement is a new certificate, so devices that trust `cert.pem`
must install the new one. A container that runs for months without a restart
renews at its next start.

Shelf never replaces a certificate it did not generate. It records the
fingerprint of each certificate it makes in `data/certs/cert.sha256`; a
certificate you put there yourself, or replaced by hand, is left alone, with a
warning in the log when it nears expiry. A certificate made by a Shelf from
before automatic renewal is adopted on its first start if it still matches `CERT_SAN`; if
you had already changed `CERT_SAN` before upgrading, delete `data/certs/` once
and restart.

Dashboards and scripts that read Shelf's API (Homepage, Home Assistant,
`curl`) meet the same certificate; see
[Homelab integration → Self-signed certificates](homelab-integration.md#self-signed-certificates).

### 2. Reverse proxy with a real certificate

Put Caddy, Traefik, nginx or Nginx Proxy Manager in front of Shelf and let it
terminate TLS with Let's Encrypt (or `tailscale cert` for a `ts.net` name).
Set `SHELF_TLS=off` so Shelf serves plain HTTP to the proxy, and point the
proxy at `http://`.

Caddy example (Caddy sends `X-Forwarded-Proto` itself):

```
shelf.example.com {
    reverse_proxy http://127.0.0.1:18888
}
```

nginx example:

```nginx
location / {
    proxy_pass http://127.0.0.1:18888;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
}
```

Then set `SHELF_TRUST_PROXY` to **the proxy's address as Shelf sees it**.
With `SHELF_TLS=off` this is required whenever the proxy is not on the same
host. Shelf marks the login cookie `Secure` and sends HSTS only when the
browser reached it over HTTPS, and it learns that from the proxy's
`X-Forwarded-Proto` — which it believes only from a listed proxy. An
unlisted proxy still works, but the cookie loses `Secure`. The same setting
lets login rate limiting and the auth log see the real client IP instead of
the proxy's:

- `127.0.0.1` for a proxy on the same host. The bundled compose file uses host
  networking, so this is the usual value.
- The Docker bridge gateway when Shelf runs under `docker run -p`, commonly
  `172.17.0.1`.
- The proxy's LAN address when it runs on another machine.

With the bundled compose file and a proxy on the same host, set `127.0.0.1`
and stop here. Shelf already trusts `127.0.0.1` when the variable is unset, so
the log shows your clients' real addresses, not the proxy's. Set it anyway if
the proxy will sign users in: [proxy sign-in](#sign-in-by-your-proxy-authelia-authentik)
needs the address written out.

For any other setup, find the address first. Leave the variable unset, fail
one login through the proxy, and read the `from <ip>` at the end of that line
in the log viewer. If that address is the same whatever device you log in
from, it is the proxy's: set it. If it changes from device to device, Shelf
already trusts the proxy — the address is a client's, and setting it would put
every client in one rate-limit bucket.

A chain of two proxies lists both, comma-separated
(`SHELF_TRUST_PROXY=10.0.0.5,127.0.0.1`). Shelf walks `X-Forwarded-For` from
the right and skips every listed proxy, so the first address it does not
trust is the client, whatever the client itself sent.

Behind Cloudflare, list Cloudflare's published IP ranges. `CF-Connecting-IP`
is not read. A list that holds a network turns proxy sign-in off, so Cloudflare
in front and proxy sign-in do not mix.

Avoid `*`. It trusts every peer, and Shelf then takes the **left-most**
`X-Forwarded-For` entry, which the client wrote. That is the spoof this
setting exists to stop.

**Do not set it without a proxy.** An address that is not your proxy lets
anything at that address choose the client IP Shelf logs and rate-limits.

The legacy value `1` still works for a same-host proxy. The container ignores
it with a startup warning that asks for the address, and Shelf then trusts
`127.0.0.1`, as if the variable were unset. Proxy sign-in does not accept it.

Shelf applies `SHELF_TRUST_PROXY` itself, inside the app, so the same setting
works outside Docker. There, start uvicorn with `--no-proxy-headers`, as the
container does. Without the flag, uvicorn rewrites the client address before
Shelf sees the request. Forwarding still works, but with proxy sign-in on the
flag is **required**: see
[Sign-in by your proxy](#sign-in-by-your-proxy-authelia-authentik).

**Opening Shelf from another site keeps the session.** The login cookie is
deliberately `SameSite=Strict`. A cross-site link from a dashboard (Homepage,
Homarr), a chat message or another host on your LAN still lands on the page
you clicked, logged in: Shelf has the browser re-request it once from its own
origin, with the cookie. Do not rewrite the cookie's `SameSite` at the proxy.

**Fallback: proxy to the built-in HTTPS listener.** Leave `SHELF_TLS` on and
point the proxy at `https://127.0.0.1:18888`, telling it to skip verification
of the self-signed upstream — Caddy's `transport http { tls_insecure_skip_verify }`
inside the `reverse_proxy` block, nginx's `proxy_ssl_verify off`. This is how
proxies were set up before `SHELF_TLS` existed, and those setups keep working
unchanged.

**Serving under a sub-path.** To reach Shelf at a path such as
`https://home.example/shelf/` instead of a host name of its own, set
`SHELF_BASE_PATH` and have the proxy strip the prefix. It works together with
`SHELF_TRUST_PROXY`. See
[Serving under a sub-path](configuration.md#serving-under-a-sub-path) for the
nginx and Home Assistant ingress setups.

### 3. VPN home

**Let the proxy pass large uploads.** Shelf refuses an oversized request body
itself, with `413 Request body too large`, at the ceiling each route enforces
(the largest are a database restore and an archive import, 500 MB). A proxy
with a smaller body limit refuses those uploads first, before Shelf sees them:
raise nginx's `client_max_body_size` (Nginx Proxy Manager: the advanced
config), Caddy's `request_body` `max_size`, or Traefik's buffering limit to at
least 500 MB for Shelf's host.

With WireGuard, Tailscale or similar you still see the self-signed warning,
but Store Mode's offline cache only needs the connection when syncing, so the
warning is a one-time nuisance rather than a daily one.

## Plain HTTP without a proxy

`SHELF_TLS=off` with nothing in front serves plain `http://` on your LAN. It
works, but browsers withhold a secure context from any plain-HTTP origin
other than `localhost`, so these stop working:

- The camera barcode scanner.
- Photo Intake's desktop webcam viewfinder.
- Store Mode offline — the page works online, but it cannot be installed
  for offline use.

Typed and USB-scanner entry, Photo Intake's **Take photo** button on a phone,
and online Store Mode all keep working. Over plain HTTP the login cookie is
sent without `Secure` and there is no HSTS, since both describe a connection
that is not encrypted.

Cross-site request protection is weaker too. Browsers send their fetch-metadata
headers only over HTTPS, so on plain HTTP Shelf falls back to checking the
`Origin` header. That still stops a form post from another site or port. It
cannot stop a GET, so a page on another port or subdomain of the same host,
opened in a signed-in browser, could still start one of Shelf's background
jobs, such as a valuation run. Use HTTPS (either option above) if you run other
web apps on the same host.

## Exposing Shelf to the internet

Shelf is hardened as if it were public (strict CSP, CSRF, bcrypt, rate
limits, non-root container), but it is designed for a home network. If you
expose it, use option 2 with a real certificate, keep it updated, and
consider an authenticating proxy or VPN in front. An authenticating proxy
can also sign people in to Shelf: see
[Sign-in by your proxy](#sign-in-by-your-proxy-authelia-authentik). Public share links
(Settings → Data → Sharing) are the intended way to show your wishlist to
people outside the house.

## Sign-in by your proxy (Authelia, Authentik)

An authenticating proxy such as Authelia or Authentik can sign people in to
Shelf. The proxy checks who the person is, then names them in a request
header. Shelf reads that header and signs them in as the Shelf account with
that username. It is off by default.

> **Read this first. Your proxy must remove any `Remote-User` header the
> browser sent, on every request, and set its own.** Shelf believes the
> header whenever the request comes from the proxy's address. A proxy that
> passes the browser's copy through lets anyone sign in as anyone. If you use
> another header name, the same applies to that name.

> **Check that only the proxy arrives from the proxy's address.** Every
> address in `SHELF_TRUST_PROXY` can name any user. Some setups give other
> clients that address too:
>
> - With `127.0.0.1`, every program on the Shelf host counts as the proxy.
> - Under `docker run -p`, the Docker bridge gateway (commonly `172.17.0.1`)
>   is also where a program on the host arrives from when it opens Shelf's
>   published port.
> - Rootless Docker or Podman, and Docker Desktop, can forward a published
>   port so that every client arrives from one address. Then every client is
>   the proxy. Do not turn proxy sign-in on with that address.
>
> **Test it.** From another device, open Shelf's own port directly, not
> through the proxy (`https://<shelf-host>:18888/login`). You must see the
> normal sign-in form. If the page says **Sign-in is handled by your proxy**,
> direct clients arrive from the proxy's address. Turn proxy sign-in off until
> they do not.

### Set it up

1. Put the proxy in front of Shelf as in
   [option 2](#2-reverse-proxy-with-a-real-certificate).
2. Create the accounts first (see [Accounts](#accounts) below). Shelf never
   creates an account from the header.
3. Set the variables in `.env` and restart Shelf:

   ```bash
   SHELF_TRUST_PROXY=127.0.0.1        # the proxy's own address, written out
   SHELF_TRUSTED_PROXY_AUTH=1
   # SHELF_PROXY_AUTH_HEADER=Remote-User   # the default; Authelia's header
   # SHELF_PROXY_AUTH_ADMINS=1             # let server admins sign in by header
   ```

4. Read the start-up log. It says `Proxy sign-in is on: header remote-user
   from 127.0.0.1; …`, or `Proxy sign-in is OFF:` and the reason.

`SHELF_TRUST_PROXY` must hold single addresses: not unset, not `*` and not a
network. A `/32` or `/128` counts as a single address. Every address in the
list can name any user, so a network would hand that power to every host in
it, and Shelf keeps proxy sign-in off. A proxy in a container whose address
changes needs a fixed address first.

**Outside Docker, `--no-proxy-headers` is required.** Start uvicorn with the
flag, as the container does. Without it, uvicorn rewrites the client address
from `X-Forwarded-For` before Shelf sees the request, for peers uvicorn trusts
(`127.0.0.1` by default). A program on the Shelf host could then name the
proxy's address in that header, and Shelf would treat it as the proxy.

Authentik sends the username in `X-authentik-username`: set
`SHELF_PROXY_AUTH_HEADER=X-authentik-username`, and make the proxy strip that
header too. Shelf refuses a header name that is a credential, forwarding or
request-control header (`Authorization`, `Cookie`, `Host`, `Forwarded`,
`Origin`, `X-CSRF-Token`, any `X-Forwarded-*` or `Sec-*`). Proxy sign-in then
stays off, with an error in the start-up log.

### Caddy with Authelia

Abridged from Authelia's Caddy guide. The `route` block keeps the order as
written: strip the browser's header, ask Authelia, then pass the request on.

```
shelf.example.com {
    route {
        request_header -Remote-User
        forward_auth authelia:9091 {
            uri /api/authz/forward-auth
            copy_headers Remote-User
        }
        reverse_proxy http://127.0.0.1:18888
    }
}
```

### nginx with Authelia

Abridged from Authelia's nginx guide. `proxy_set_header Remote-User` replaces
whatever the browser sent. When Authelia returns no user, nginx sends no
`Remote-User` at all.

```nginx
location / {
    auth_request /internal/authelia/authz;
    auth_request_set $user $upstream_http_remote_user;
    auth_request_set $redirection_url $upstream_http_location;
    error_page 401 =302 $redirection_url;

    proxy_pass http://127.0.0.1:18888;
    proxy_set_header Remote-User $user;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
}

location = /internal/authelia/authz {
    internal;
    proxy_pass http://authelia:9091/api/authz/auth-request;
    proxy_set_header X-Original-Method $request_method;
    proxy_set_header X-Original-URL $scheme://$http_host$request_uri;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header Content-Length "";
    proxy_set_header Connection "";
    proxy_pass_request_body off;
}
```

### Accounts

The header must name an **existing** Shelf account. Shelf matches it to the
username, ignoring case. A header-linked account is an ordinary account: its
libraries and roles come from its memberships, the same as after a password
sign-in. The header grants nothing by itself.

- **A server admin creates each account** in Settings → **Users** → **Add
  User**, with the username the proxy sends. The password is used only for
  direct sign-in.
- **The first account:** run the setup wizard directly on Shelf's port, or
  before you turn proxy sign-in on.
- **Invite links:** through the proxy, an invite never creates an account.
  A server admin creates the account first. The person then signs in at the
  proxy and opens the invite, which offers **Accept**.
- **Server admins** are not signed in by header unless
  `SHELF_PROXY_AUTH_ADMINS=1`. Without it, a server admin signs in directly
  (below).

### What Shelf does through the proxy

- **A valid header signs the person in.** The header must appear exactly once
  and hold 1 to 64 characters, with no comma and no control character. Shelf
  trims surrounding spaces. Anything else counts as no header.
- **Shelf sets no session cookie.** It reads the header on every request, so
  signing out at the proxy takes effect at once. Any Shelf session cookie the
  browser still holds is ignored through the proxy, except under `/api/v1/`.
- **No header means not signed in.** The login page then says **Sign-in is
  handled by your proxy** and shows no form. Password sign-in through the proxy
  is refused, `/login?local=1` included.
- **An unknown username** gets a 403 page, **No Shelf account**. **A server
  admin without the opt-in** gets a 403 page, **Sign in directly**.
- **Signing out of Shelf** clears Shelf's cookies, removes Store Mode's offline
  list from the device and shows **Signed out of Shelf**. Unsent scans that
  the browser saved stay.
  It does not end the proxy's session, so the next page you open signs you in
  again. Sign out of the proxy to end it.
- **`/api/v1/` never reads the header.** Dashboards and scripts keep using
  [API tokens](homelab-integration.md#api-tokens).
- **Refusals are logged**, at most once a minute per proxy address and reason:
  `Proxy sign-in refused (unknown_user) for 'name' via <proxy> from <client>`.
  The reasons are `unknown_user`, `admin_not_allowed`, `duplicated` and
  `malformed`.

### Signing in directly

Shelf's own port, reached directly and not through the proxy, works as it
always has. `/login` shows the form and a password signs you in. This is the
way in for a server admin without `SHELF_PROXY_AUTH_ADMINS`, and the way in if
the proxy is down. It also bypasses the proxy's own sign-in checks, such as
two-factor. Let only the machines you trust reach that port.

## Store Mode specifics

Store Mode registers a service worker, which browsers only allow on
`localhost` or an HTTPS origin whose certificate they trust — never a plain
`http://` LAN address. So for the offline bookstore workflow on a phone you
need option 1 or 2 above. Once installed
("Add to Home Screen" from the store page) Store keeps working offline until
you sign out. Open Store online now and then to sync: the app's other pages do
not.

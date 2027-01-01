# Security Policy

## Reporting a Vulnerability

Please report vulnerabilities privately via
[GitHub private vulnerability reporting](https://github.com/dgahagan/shelf/security/advisories/new)
— do **not** open a public issue for security problems.

You can expect an acknowledgement within a few days. This is a personal
project, so there's no formal SLA, but security reports get priority over
everything else.

## Supported Versions

Only the latest release (and `main`) receive security fixes.

## Security Posture

Shelf is designed to run on a private home network, but it's hardened as if
it weren't:

- Strict Content-Security-Policy — scripts only from Shelf itself: no inline
  scripts, no `eval`, no CDNs (all assets vendored). Inline styles are allowed
- CSRF protection on all mutating requests
- bcrypt password hashing; JWT sessions in HTTP-only cookies, marked `Secure`
  whenever the browser reached Shelf over HTTPS (directly, or through a proxy
  listed in `SHELF_TRUST_PROXY`)
- Login takes the same time whether or not the username exists, so a failed
  attempt does not reveal which accounts are real
- Role-based access control, per library (owner / member / viewer), checked
  against the membership on every request; a separate server-admin flag for
  instance duties, which grants no access to any library's items
- Optional sign-in by a reverse proxy (Authelia, Authentik), off by default:
  the identity header is trusted only from single addresses listed in
  `SHELF_TRUST_PROXY`, must name an existing account, is never read on
  `/api/v1/`, and signs in a server admin only with `SHELF_PROXY_AUTH_ADMINS`.
  The proxy must strip any copy of the header the browser sent
- Invite links are single-use bearer credentials: they expire within 7 days,
  are stored as a SHA-256 hash and shown once, give one answer for every kind
  of invalid link, and are kept out of the access log, as public share-link
  tokens are
- API tokens are read-only: accepted only on `GET` under `/api/v1/`, never
  above the viewer role, limited to the library they were made in, stored as
  a SHA-256 hash and shown once
- Third-party API credentials encrypted at rest and write-only in the UI
- **No key material is stored in the database.** Both keys — the one that
  encrypts stored credentials and the one that signs login sessions — live as
  0600 files in the data directory, or in the environment. A database backup
  therefore contains ciphertext, password hashes and API-token and invite
  hashes, and nothing that opens either
- Outbound request URLs are not logged, so container logs can be shared when
  reporting a bug. An ntfy or Discord webhook carries its secret in the URL
  path, where blanking query values cannot reach it, so Shelf does not log the
  URL at all: the HTTP client's per-request line is silenced, and a failed
  notification names only the target's scheme and host. Any URL that does reach
  a log has its userinfo stripped and its credential-named query values blanked
- A key that is sent in an HTTP header is refused before a request is made if it
  has a line break, or another character that no header can hold. Before 0.190.0 the error of such a request
  could write an Audiobookshelf token into the log, which the **Logs** page shows
  and a database backup contains. A token that was logged should be replaced
- The optional daily update check is off by default. While it is on, Shelf sends
  one request a day to GitHub. A server admin who presses **Check now** sends one
  request, whether the daily check is on or off. Each request names Shelf, but
  carries no installed version, no token and nothing about the library
- Optional passphrase-encrypted (AES) backup downloads
- HTTPS by default (self-signed certs generated on first run)
- Container runs as a non-root user

If you're exposing Shelf beyond your LAN, put it behind a reverse proxy with
a real certificate, set `SHELF_TLS=off` so Shelf serves plain HTTP to it, and
set `SHELF_TRUST_PROXY` to the proxy's address.

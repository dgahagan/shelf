# Installation

Shelf ships as a single Docker image, [`dangahagan/shelf`](https://hub.docker.com/r/dangahagan/shelf).
It needs nothing else — no database server, no reverse proxy, no API keys.

## Requirements

- Docker 20+ (or Podman) with Compose
- An `amd64` (x86-64) or `arm64` machine, such as a Raspberry Pi 4 or 5 on a
  64-bit OS. Each release tag carries both, and Docker pulls the one that
  matches your machine
- ~200 MB disk for the image, plus space for your covers (a few KB each)
- A browser on the same network — phone, tablet or desktop. Camera scanning
  needs HTTPS, which Shelf provides out of the box. Behind a TLS-terminating
  proxy you can turn it off with `SHELF_TLS=off` — see
  [HTTPS & reverse proxy](https-and-reverse-proxy.md)

## Docker Compose (recommended)

Create a directory, add a `docker-compose.yml`:

```yaml
services:
  shelf:
    image: dangahagan/shelf:latest
    container_name: shelf
    ports:
      - "18888:18888"
    environment:
      - CERT_SAN=${CERT_SAN:-DNS:shelf,DNS:localhost}
    volumes:
      - ./data:/data:z
    restart: unless-stopped
```

Optionally add a `.env` beside it so other devices can reach Shelf without a
hostname mismatch on the certificate:

```bash
# your server's LAN address and any names you'll use in the browser
CERT_SAN=IP:192.168.1.100,DNS:shelf,DNS:localhost
```

Then:

```bash
docker compose up -d
```

Open **https://localhost:18888** (or `https://<server-ip>:18888`). Your browser
will warn about the self-signed certificate — that is expected on first run;
see [HTTPS & reverse proxy](https-and-reverse-proxy.md) for how to make the
warning go away. The setup wizard asks you to create the first account (the
server admin, and the owner of your first library), name the library if you
like, and pick a feature profile, and you're in.

> The `:z` on the volume is an SELinux relabel flag. It is harmless on systems
> without SELinux and required on Fedora/RHEL-family hosts.

The image reports its health to Docker, so `docker ps` shows `healthy` once
Shelf answers. Nothing needs configuring: the check follows `SHELF_TLS` and
`SHELF_PORT` by itself. To change its timing or switch it off, add a
`healthcheck:` block to the service. `healthcheck: { disable: true }` turns it
off. See [Troubleshooting](troubleshooting.md#docker-ps-says-unhealthy) for
what `unhealthy` means.

## `docker run`

```bash
mkdir -p shelf-data
docker run -d \
  --name shelf \
  -p 18888:18888 \
  -v ./shelf-data:/data:z \
  dangahagan/shelf:latest
```

## Image tags

| Tag | Meaning |
|---|---|
| `latest` | Latest stable release |
| `x.y.z` | A specific release, e.g. `0.13.0` |
| `x.y` | Latest patch of a minor line, e.g. `0.13` |

Pin to `x.y.z` if you want upgrades to be deliberate; see
[Upgrading & backups](upgrading-and-backups.md).

## Checking that the image is ours

The image is built and published from this repository by GitHub Actions. Every
release from 0.78.0 on carries a signed build provenance attestation, which you
can check with the GitHub CLI:

```bash
gh attestation verify oci://index.docker.io/dangahagan/shelf:X.Y.Z --repo dgahagan/shelf
```

## The data directory

Everything Shelf persists lives in the one volume mounted at `/data`:

```
data/
  shelf.db        — SQLite database: your whole catalog, users, settings
  covers/         — cached cover images
  certs/          — self-signed TLS certificate, generated on first start
  encryption.key  — key for API credentials stored in the DB
                    (unless SHELF_ENCRYPTION_KEY is set)
  signing.key     — signs login sessions (unless SECRET_KEY is set)
  shelf_before_restore_*.db
                  — libraries saved before a restore
```

Back it up by copying the directory, or use Settings → Data → Backup &
Restore. Keep both key files out of anything you share. Without
`encryption.key`, stored API credentials are unreadable ciphertext, which is
the point; without `signing.key`, nobody can mint a session token for your
instance. The database holds neither — that is why a database backup is safe
in a way a copy of this directory is not.

## Changing the port

The app listens on `18888` inside the container. Change the host side of the
port mapping (`- "8443:18888"`) rather than the container side. If you must
change the container port (e.g. host networking), set `SHELF_PORT`.

## Running from source

See [Development](development.md). The short version:

```bash
git clone https://github.com/dgahagan/shelf.git && cd shelf
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:app --reload --no-proxy-headers
```

The install is hash-checked against the lock in `requirements.txt` and needs
Python 3.12 or later.

`--no-proxy-headers` matches the container. Shelf applies `SHELF_TRUST_PROXY`
itself, so uvicorn's own forwarded-header rewrite is not needed. With proxy
sign-in on, the flag is **required**; see
[Sign-in by your proxy](https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik).

Running without Docker means no auto-generated certificate — `uvicorn` will
serve plain HTTP on `127.0.0.1:8000`, which is fine for `localhost`
(browsers treat it as a secure context) but camera scanning from a phone
needs HTTPS — from a TLS-terminating proxy in front, or by passing uvicorn
`--ssl-keyfile`/`--ssl-certfile` yourself.

## Next

- [Getting started](user-guide/getting-started.md) — the setup wizard and
  your first scan
- [Configuration](configuration.md) — every environment variable and setting

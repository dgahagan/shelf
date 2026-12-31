# FAQ

**Does Shelf need an internet connection?**
For metadata and covers, yes — lookups go to Open Library and friends. The
catalog itself, Browse, Stats, lending and Store Mode's scan verdicts all work
offline. Nothing phones home, unless a server admin turns on the optional daily
update check, which is off by default, or presses **Check now**.

**Is my data sent anywhere?**
Only the ISBN/UPC being looked up goes to metadata providers — plus the title,
where that is all Shelf has: a title search, or a Photo Intake row typed DVD or
Video Game, whose title goes to TMDb or IGDB when you confirm it. For a German
book with no series, the title and author go to the Deutsche Nationalbibliothek,
which had just named them. Photo Intake
also sends the photo to whichever vision provider you configured — choose
Ollama for fully local. Share links are served by *your* server.
The optional daily update check, off by default, asks GitHub once a day for the
latest versions of Shelf and their notes. A server admin can also press **Check now**, which asks
once, even while the daily check is off. Both times GitHub sees this server's
address, the time, and that the request comes from Shelf. It does not see which
version you run, or anything about your library.

**Do I need any API keys?**
No. Books, covers, DVD titles (via UPC Item DB) and everything else core work
keyless. Keys unlock extras: Hardcover (sync, series checks), IGDB (games),
TMDb (discs), ISBNdb (valuation), a vision provider (Photo Intake). The
keyless tiers are metered per day, though — a heavy cataloguing session can
exhaust one, after which scans come back empty until it resets. A key raises
or removes that limit. Google Books is the one source that accepts a key
without needing one: it works keyless, and a key of your own only buys you a
quota that nobody else is sharing.

The scan card tells you which of these happened rather than making you guess:
no key configured, a key the provider rejected, a provider that is
rate-limiting you right now, a provider that answered with a server error, a
format Shelf has no metadata source for, or a genuine miss. See
[Troubleshooting](troubleshooting.md#a-scan-comes-back-empty-and-the-log-says-a-provider-asked-for-a-long-wait).

**Why HTTPS with a self-signed certificate?**
Phone cameras and offline mode both require a secure origin, so Shelf
serves HTTPS by default; without a domain, self-signed is the only way to do
that out of the box. Behind a reverse proxy that terminates TLS you can set
`SHELF_TLS=off` and let the proxy supply HTTPS instead. (The one exception is Photo Intake's **Take photo** button on a
phone, which opens the native camera app rather than using `getUserMedia`
and works over plain `http://`; everything else needs the secure origin,
from either Shelf's built-in certificate or your HTTPS proxy.)
With the built-in certificate you can trust it on your devices or front it
with a real one —
see [HTTPS & reverse proxy](https-and-reverse-proxy.md).

**Can I use a USB barcode scanner?**
Yes — any scanner that acts as a keyboard and sends Enter. No setup.

**Which browsers does Shelf need?**
Since 0.68.0: Safari 16.4, Chrome 111, Firefox 128 or newer (Edge and other
Chromium browsers follow Chrome). An older browser still loads the pages, but
some colours and styles are missing.

**Does camera scanning work on iPhone?**
Yes, since 0.10.0 (iOS Safari uses a ZXing decoder). It needs HTTPS and a
camera permission.

**What barcodes are supported?**
EAN-13 (ISBN-13 and UPC-like), EAN-8, UPC-A, UPC-E. ISBN-10s can be typed.

**What about books with no barcode?**
Add it by hand: the Scan page's **Add by hand** panel needs nothing but a
title, and covers every media type. Title search (Open Library) and Photo
Intake of the cover face-up are the other two routes — the model recognizes
the cover, and reads the printed ISBN if the back cover is showing.

**Can several people use it?**
Yes. Invite people into your library as an owner, member or viewer, and one
server can hold several separate libraries, each private to its members. See
[Libraries & members](user-guide/libraries-and-sharing.md). Reading status,
dates, history and the [reading journal](user-guide/journal.md) are each person's own, and each reader can connect their
own Hardcover and Audiobookshelf accounts.

**Can I hide an item from some of the people in my library?**
Yes, from its viewers. Mark the item **Owners and members only** on its edit
page, or for many items at once from the Browse bulk bar. The library's
viewers, public share links and API tokens then do not see it. There is no
"only me" setting yet: every owner and member of the library still sees the
item. See [Users & roles → Private items](user-guide/users-and-roles.md#private-items).

**Can I import from Goodreads / StoryGraph / LibraryThing / Libib / Audible?**
Yes — all five: upload the export as-is and the format is detected. The
LibraryThing and Libib importers are labelled beta. Audible comes in through
an export from audible-cli or Libation; Shelf never signs in to Audible. See
[Import & export](user-guide/import-and-export.md#reading-trackers-and-catalogue-apps).
Anything else: CSV with at least a `title` column.

**How do I move Shelf to another machine?**
Copy the `data/` directory — or export a portable archive and import it on
the new instance. See [Upgrading & backups](upgrading-and-backups.md).

**How do I back up?**
Copy `data/`, or Settings → Data → Backup & Restore (optionally
passphrase-encrypted). Portable archive for a credential-free copy with
covers.

**Where are the covers stored?**
`data/covers/`. They're downloaded once and served locally.

**Why did a book get the wrong cover / edition?**
Metadata sources key on ISBN but sometimes collapse editions. On the item
page use **Find cover** to pick another — it works even when the item
already has a cover, not just a blank one — or **Edit** to fix the record.

**I removed a cover by mistake — can I get it back?**
Not the exact file, but the item goes straight back into **Review covers
needing attention** (Settings → Data → Maintenance), where you can search or
upload a replacement without hunting for the item first. Removing a cover also
clears any previous **Not available** verdict, so it is the way to un-dismiss
something. For a book added in the last 48 hours a container restart will also
re-queue it for automatic lookup, which may refetch one on its own.

**I marked something "Not available" by mistake.**
There is no undo button yet. Two routes back: give the item a cover and then
remove it (removal clears the verdict), or run **Retry missing covers**, which
deliberately ignores the flag for exactly this reason.

**Is the valuation a resale value?**
No — ISBNdb list price, i.e. replacement cost. Right for insurance, not for
selling.

**Can I change the currency?**
Yes, Settings → Library → Collection. Formatting only; no conversion.

**Is there an API?**
Yes. With an API token, `/api/v1` lists and reads items
(the wishlist is `?owned=0`), open loans, series and upcoming releases, and
`GET /api/v1/stats` feeds dashboards such as Homepage and Home Assistant. A
token made with **Allow changes** can also scan items in, move them, lend them and
take them back. The API publishes its own OpenAPI schema. See [API](API.md) and
[Homelab integration](homelab-integration.md). Every other route serves the
UI, needs the session cookie, and may change in any release.

**Kobo / Kindle / OPDS / reading ebooks in the browser?**
Out of scope. Shelf catalogs physical media (and links to your
Audiobookshelf for digital); ebook servers do the rest better.

**What's the license?**
AGPL-3.0. Free to use, self-host and modify; if you run a modified version as
a network service you must publish your changes under the same license.

**Something else?**
[Troubleshooting](troubleshooting.md), then
[open an issue](https://github.com/dgahagan/shelf/issues).

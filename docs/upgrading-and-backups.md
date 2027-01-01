# Upgrading & backups

## Upgrading

```bash
docker compose pull
docker compose up -d
```

Or with `docker run`: pull, stop and remove the old container, run the new
one with the same `-v` volume. Your data lives in the volume and is untouched.

Schema migrations run automatically on start and are idempotent — a
migration that already applied is skipped, and an upgrade interrupted
mid-way heals itself on the next start (since 0.8.1).

Downgrading is **not** supported, so take a backup before upgrading if you
might want to roll back. Shelf refuses to start on a database that a newer
release has migrated, and changes nothing in it. The container log says:

```
This database was made by a newer version of Shelf (database version X; this version supports up to Y). Shelf did not change it. Run the newer version of Shelf again, or restore a backup made before the upgrade.
```

There are two ways out:

- Run the newer version of Shelf again.
- Restore a backup made before the upgrade. See [Rolling back](#rolling-back).

This check is new in 0.128.3. An older image does not have it: it can still open a
newer database and write to it.

An upgrade never turns off a feature you were using. Every optional feature
in Settings → **Features** keeps its setting across an upgrade. A feature new
in a release usually starts on; the exceptions are named in its release's
section below and in
[Configuration → Features](configuration.md#features) — for example, API
tokens and Trip list start off on every upgrade.

Watch the first start after an upgrade:

```bash
docker compose logs -f shelf
```

Release notes for every version are in the
[changelog](../CHANGELOG.md) and on the
[releases page](https://github.com/dgahagan/shelf/releases). After an upgrade, a
server admin can read what changed since the version before it in Shelf itself:
**What changed**, at the top of Settings. See
[Settings → Version](user-guide/settings.md#version).

**To be told about a new version**, a server admin can turn on the optional update
check on that page. It is off by default. Once a day Shelf then asks GitHub for
the newest version, and a card on Home says when there is one. To look once
without the daily check, press **Check now** on that page. See
[Settings → Updates](user-guide/settings.md#updates). The image can appear some
minutes after the release. If you pull in that time, you get the old image and
the card stays: pull again a little later.

### After upgrading to 0.191.0

**The portable archive now carries what you borrowed.** An archive from an older Shelf
does not, so make a new one before you move to another server. There, the reminders of
these loans go to the server-wide notification URL, because an archive does not say who
recorded a loan.

**An API answer has a new field**, `borrowed`, on every item. A program that refuses
fields it does not know must learn it. See [API](API.md#the-item-fields).

There is no migration.

### After upgrading to 0.188.0

**Shelf can note what you borrowed**, on the edit form of an item. Nothing is marked
after the upgrade: Shelf cannot tell which items you had only borrowed. See
[Lending → What you borrowed](user-guide/lending.md#what-you-borrowed).

**New messages.** If a notification URL is saved, Shelf now also sends a reminder
three days before a due date, for the loans you made too. Each due date is announced
once, so the first message can name several loans at once. Set **Remind before the due
date (days)** to 0 under Settings → Library → **Lending** to turn it off. The notice
bell shows these loans as well.

**No loan message is sent before 08:00** in the server's time zone. Before, one could
arrive soon after midnight. A program that reads the message: a digest with nothing but
overdue loans you made has the same text as before, any other one has headings.

**Migrations run on first start.** They add an empty table, `borrowings`, and an empty
column to the loans. No item and no loan changes.

### After upgrading to 0.184.0

**A magazine or journal can list its articles**, and the search in Browse finds an
issue by them. No issue has any after the upgrade, so nothing changes until you add
some. See [Periodicals → Contents of an issue](user-guide/periodicals.md#contents-of-an-issue).

**One migration runs on first start.** It adds an empty table, `item_contents`. No
item changes. An archive with contents imports into an older Shelf without them.

### After upgrading to 0.181.0

**An API token can be allowed to make changes.** Every token you have stays
read-only. To let an app scan, lend and return, make a new token on the Account
page and tick **Allow changes**. See
[Homelab integration → API tokens](homelab-integration.md#api-tokens).

**One migration runs on first start.** It adds one column,
`api_tokens.can_write`, which is off for every token you have.

### After upgrading to 0.175.0

**A wish gets the default location of its series when you buy it**, if it has no
location. Before, it got none. Books you own already do not move. See
[Series → Default location](user-guide/series.md#default-location-for-a-series).

**Store Mode adds no more *Not a book barcode* rows.** A disc that a phone still has
waiting from an older version leaves the queue at the next sync, and the page names
its barcode. Rows that are on your wishlist already stay there.

### After upgrading to 0.173.0

**Notifications are in the language of the person who gets them.** They were
always in English. A message to somebody's own URL is now in the language they
picked on the Account page; the server-wide URL uses `SHELF_DEFAULT_LANGUAGE`,
or English when that is not set. With neither set, nothing changes. A new text
that is not translated yet arrives in English.

**If a program reads your webhook,** the body is still `{title, message}`, but
the text in it can now be in another language. A program that looks for English
words, such as "overdue", can miss a message. See
[Lending → The language of a message](user-guide/lending.md#the-language-of-a-message)
for how to keep English.

Two English texts changed as well: a loan that is one day out reads "1 day out",
and the test message reads "Notifications from Shelf are working!".

**There is a new media type, Jigsaw Puzzle.** Nothing you have changes type. If you
filed puzzles as board games with a tag, you can change them all at once. See
[Items → Jigsaw puzzles](user-guide/items.md#jigsaw-puzzles).

**Two exports have a new field.** The CSV file has a `piece_count` column after
`page_count`, so a script that reads columns by position needs a look. An archive
with puzzles imports into an older Shelf without the puzzles.

**One migration runs on first start.** It adds an empty column,
`items.piece_count`. No item changes.

### After upgrading to 0.171.0

**A series can have a default location.** Set it on the series' own page. A book
that joins the series and has no location gets it. No series has one after the
upgrade, so nothing changes until you set it, and no book moves when you do. See
[Series → Default location](user-guide/series.md#default-location-for-a-series).

**One migration runs on first start.** It adds an empty column,
`series_meta.default_location_id`. No item changes.

### After upgrading to 0.170.0

**A series can have tags.** Set them on the series' own page. A book that joins
the series gets them, and one button adds them to the books already in it. No
series has tags after the upgrade, so nothing changes until you set some. See
[Series → Tags for a whole series](user-guide/series.md#tags-for-a-whole-series).

**Three migrations run on first start.** They add two empty tables and an index:
`series_tags`, and `item_tags_removed`, which remembers the tags you take off an
item from now on. No item changes.

### After upgrading to 0.160.0

**If your device is set to light, Shelf is light after this update.** To keep
the dark look, choose **Dark** under Account → **Theme**. Everybody starts on
**Automatic**, which follows the device, and chooses for their own account. See
[Users & roles → The Account page](user-guide/users-and-roles.md#the-account-page).

An installed app that opens on Store can show the old dark colours the first
time, because it still has the old files. The next time it is right.

No migration runs for this.

### After upgrading to 0.159.0

**Trip list starts off.** It is a new optional page that suggests books for a trip
and keeps the packing list. Nothing of it shows until a server admin turns it on
under Settings → **Features**. A new install with the Everything profile has it on.
See [Trip list](user-guide/trip-list.md).

**An install that showed the Everything profile now shows Custom**, because one
feature is off. Nothing else changed. Turn on **Trip list**, or apply
**Everything** again, and it shows Everything.

**Two migrations run on first start.** One adds an empty table, `trip_items`, for
the packing list. The other sets the new switch to off. No item changes.

**The packing list is in a database backup, not in a portable archive.**

### After upgrading to 0.158.0

**There is a bell in the header.** It lists what needs your attention, such as
borrow requests and overdue loans, and a dot says that something is new. The
first time, the dot may be lit for things you already know about: open the bell
once and it goes. To make room, **Go to page** is an icon on screens narrower than
1280 pixels. See
[Home → The notice bell](user-guide/home.md#the-notice-bell).

**People can show their library what they have finished.** Each person has a
switch on their Account page, one for each library. Nobody shares anything until
they turn it on. See
[Libraries & members → Share what you have finished](user-guide/libraries-and-sharing.md#share-what-you-have-finished).

**If you used Shelf before version 0.103.0, check your statuses before you turn it
on.** That upgrade gave every member a copy of the library's statuses, so an item
can be Read for you that you never marked yourself. Your name shows on every item
whose status is Read, Watched or Played for you, also on items you finished before
you turned the switch on. To check, open **Browse** and choose **Finished** in the
status filter. With a media type chosen, the word there is **Read**, **Watched** or
**Played**.

**One migration runs.** Migration 146 adds one column to the memberships, which
says whether the person shares, and it is off for everyone. There is nothing to
do. Take a backup first, as before any upgrade that migrates the database.

### After upgrading to 0.149.3

**Shelf now stores a publication year, never a full date.** Audiobookshelf can
send a full date, such as `2016-12-13`, and Shelf used to store it whole. Those
items showed an empty year in **Edit**, saving the form cleared the year, and
sorting by year put them in the wrong place. **Edit** now shows the year, and
sorting is right.

**One migration runs, and it drops the month and day for good.** Migration 145
turns every stored publication date into its year, in every library and in
Trash. Shelf cannot bring the month and day back. Audiobookshelf still has them
for the items that are still there. No other detail of an item changes, and
there is nothing to do. The next Audiobookshelf sync does not count these items
as **Updated** because of it. Take a backup first, as before any upgrade that
migrates the database.

**An older backup or archive is converted too.** Restore a database backup or
import a portable archive from before this version, and each full date in it
becomes its year. See [Integrations → Audiobookshelf](user-guide/integrations.md#audiobookshelf).

### After upgrading to 0.149.0

**You can record one finish for several people.** If you look after a reader, a
book's page has **Record a finish**: tick yourself and the reader, and each of
you gets the read. Books read together do not count toward your own reading
goal unless you choose that on Stats. See
[Items → Status](user-guide/items.md#whats-on-the-page) and
[Stats → Books read together](user-guide/stats-and-valuation.md#books-read-together).

**Three migrations run.** Migrations 142 and 143 add two columns to the reads:
one links a read to the form that recorded it, the other marks a read shared by
several people. Migration 144 adds an index on the first. Every read you already
have is an ordinary one, so no count changes, and there is nothing to do. Take a
backup first, as before any upgrade that migrates the database.

### After upgrading to 0.147.0

**A child can have a reading history without a login.** An owner or member
adds a **reader** from account menu → **Readers**, and records for it by
reading as it. See [Users & roles → Readers](user-guide/users-and-roles.md#readers).

**Three migrations run.** Migration 139 adds a column to the accounts that
marks a reader, and every existing account reads as an ordinary one.
Migration 140 adds an empty table, `reader_guardians`, and migration 141 an
index on it. No account, membership or read changes, and there is nothing to
do. Take a backup first, as before any upgrade that migrates the database.

**A database backup carries every reader and its guardians.** A portable
archive carries neither. A reader's reading history travels in an archive
exported while reading as it. See
[Portable archive](#3-portable-archive).

### After upgrading to 0.146.0

**You can record that a physical copy left.** On the item page, say that a copy
was donated, sold, given as a gift, replaced or lost, with a date and a note.
Shelf stops counting the copy and keeps its history. See
[Items → When a copy leaves](user-guide/items.md#when-a-copy-leaves).

**Three migrations run.** Migrations 136, 137 and 138 add three empty columns to
the copies: the date a copy left, the reason and the note. No existing copy
changes, and there is nothing to do. Take a backup first, as before any upgrade
that migrates the database.

**A database backup and a portable archive both carry this history.** If you
import a new archive into an older Shelf, that Shelf ignores it: copies that had
left come back as ordinary copies.

### After upgrading to 0.140.0

**Each reader can import the books they finished in Audiobookshelf.** Connect
your own Audiobookshelf account on your Account page, check what Shelf found,
and import what you choose. Nothing is imported unless you ask. See
[Integrations → Import your finished books](user-guide/integrations.md#import-your-finished-books).

**Two migrations run.** Migration 130 adds an empty column to the reads, which
links an imported read to its finish in Audiobookshelf. Migration 131 adds an
index on it. No read, date or status changes, and there is nothing to do. Take
a backup first, as before any upgrade that migrates the database.

**A database backup carries that link and each reader's saved key.** A portable
archive carries neither. It does carry the imported reads with their dates, so
after a restore from one, a new check recognises them by their finish date.

### After upgrading to 0.139.0

**Shelf Fill has sessions.** Start one to keep what you file, put a scan
aside to decide later, and come back to it on any device. Without one, Shelf
Fill works as before. See
[Shelf Fill → Sessions](user-guide/shelf-fill.md#sessions).

**Two migrations run.** Migration 128 adds an empty table, `fill_sessions`,
and migration 129 another, `fill_entries`. No item, copy or shelf position
changes, and there is nothing to do. Take a backup first, as before any
upgrade that migrates the database.

**A database backup carries every Shelf Fill session.** A portable archive
carries none.

### After upgrading to 0.133.0

**You can save a Browse search under a name** and open it again from the
**Saved searches** button in Browse. Each person has their own, in each
library. See
[Browse & search → Saved searches](user-guide/browse-and-search.md#saved-searches).

**A Browse filter that matches nothing now stays in view.** If a bookmark
names a location, tag, type or language that is gone, you see an empty list
with that filter on its chip. Before, the next change to another filter could
drop it and show the whole library.

**One migration runs.** Migration 127 adds an empty table, `saved_searches`.
No item, status or read changes, and there is nothing to do. Take a backup
first, as before any upgrade that migrates the database.

**A database backup carries everyone's saved searches.** A portable archive
carries none.

### After upgrading to 0.132.0

**You can choose the page the installed app opens on.** It still opens Store
unless you pick another page on your Account page. An app that is already
installed may need time, or a reinstall, before it follows your choice. See
[Installing it as an app](user-guide/wishlist-and-store-mode.md#installing-it-as-an-app).

Two things change even if you choose nothing, once the app has picked up the
change:

- If you are signed out when you open the app, you go to Store after you sign
  in, not to Home.
- If Store Mode is turned off, the app opens Home, not a page that says the
  feature is off.

**Nothing is migrated.**

### After upgrading to 0.127.0

**A book's language comes from a longer list.** The language on the item
edit page, on manual add and in Browse's **Set language** is now picked from
a list of 61 languages, with Traditional and Simplified Chinese as separate
choices. The preferred search language in Settings keeps its own list of 16.
See [Browse & search → Filters](user-guide/browse-and-search.md#filters).

**Nothing is migrated.** No stored language is rewritten:

- A book already marked Chinese (`zh`) stays plain "Chinese". To record its
  script, pick **Chinese (Traditional)** or **Chinese (Simplified)** on its
  edit page, or select several books in Browse and use **Set language**.
- A book stored with a three-letter code that the old list did not cover,
  such as `gle` or `oci`, is now shown by name ("Irish", "Occitan") on its
  item page, in the list view and in the Language filter. Its edit page
  still shows the raw code as the selected choice, beside the named one;
  choosing the named language and saving rewrites it to the two-letter code
  (`ga`, `oc`).

### After upgrading to 0.126.0

**Your ratings now go to Hardcover.** If you connected your own Hardcover
account, Shelf now sends your rating with the status every time it pushes a
book: a status button, the stars, Quick Rate, a saved **Edit**, **Push to
Hardcover** and **Export to Hardcover**. Each of these but the export also
puts the finish date of a book you have read onto its read on Hardcover.
Earlier versions sent only the status, and only from the status buttons,
**Push to Hardcover** and the export. A book you have not rated in Shelf
sends no rating, so it keeps the one you gave it on Hardcover; a book rated
in both places takes Shelf's rating at its next push. Hardcover's own privacy setting decides who sees a rating there. See
[Integrations → Hardcover](user-guide/integrations.md#hardcover).

**Your Hardcover reads come in.** The next sync, or **Import library**,
brings each linked book's reads from Hardcover into its history with their
dates, filling in only what Shelf lacks. A read Hardcover dates only to a
month or a year keeps just that. See
[Reading status vs. Hardcover](user-guide/items.md#reading-status-vs-hardcover).

**Two migrations run.** Migration 125 adds an empty column,
`user_reads.hardcover_read_id`, and migration 126 indexes it. No item,
status, rating or read is rewritten, and there is nothing to do.

### After upgrading to 0.124.0

**You can keep an ordered Up Next list.** Add items from their own pages and
put them in the order you want. The list is yours alone. See
[Home → Your Up Next list](user-guide/home.md#your-up-next-list).

**Home's old Up next strip has a new name.** It is now **Want to read, watch
or play**. It still shows the items you marked want to read, newest first, but
leaves out any that **Up next** is showing.
**Up next** now means your own list, and it stays hidden until you add
something to it.

**Two migrations run.** Migration 123 adds an empty table, `user_up_next`, and
migration 124 indexes it. No item, status or read changes, and there is nothing
to do.

**A database backup carries everyone's Up Next lists.** A portable archive
carries none.

### After upgrading to 0.123.0

**Your finished counts in Stats and the wrap-ups may go up.** They now count
every finished read that has an end date. Earlier versions counted each item
once, and only while its status was Read. Three things that were missing now count:

- the earlier reads of an item you finished more than once, each in the year
  it ended;
- the finished reads of an item you are reading again;
- the finished read of an item you later set to Want to read or Did not
  finish, or whose status you cleared.

If a number looks too high, look for a read you did not mean to record and
delete it in the item's history. See
[Stats → What counts as finished](user-guide/stats-and-valuation.md#what-counts-as-finished).

**You can set a yearly reading goal on Stats.** Nobody has one until they set
it. See [Stats → Reading goal](user-guide/stats-and-valuation.md#reading-goal).
A database backup carries everyone's goals. A portable archive carries none.

**No migration runs, and no stored data changes.**

### After upgrading to 0.120.0

**The reading journal is new.** A migration adds its table,
`reading_entries`, empty. No item, status or read changes on its own.

- **It starts the way Statistics stands.** Reading journal is a Standard
  feature. On an upgrade where Statistics is off, it starts off too, so an
  install set to the Minimal profile gains no new tab. Everywhere else it
  starts on. See [Configuration → Features](configuration.md#features).
- **A read with journal entries is no longer deleted by a sync or a merge.**
  Setting a reading or paused item to Want to read, or clearing its status —
  by hand, with bulk edit or by a Hardcover sync — used to delete the read in
  progress. It still does when the read has no entries. A read that has
  entries is closed as did not finish instead and stays in the history, with
  no stop date. A merge and an archive import do the same.
- **Deleting a read says how many entries go with it.** See
  [Items → Status](user-guide/items.md#whats-on-the-page).
- **The portable archive carries entries.** Each read in an archive carries
  the exporter's entries on it. An older Shelf ignores them and imports the
  reads without entries. See [Portable archive](#3-portable-archive).

See [Reading journal](user-guide/journal.md) for what the journal does.

### After upgrading to 0.119.0

**Every time you read an item is now a read of its own.** A migration runs
on the first start and moves the reading log into reads. You need to do
nothing.

- **Logged history becomes reads.** Each reading-log entry becomes a
  finished read with its dates, kept by the person who logged it. Items in
  Trash keep theirs. An entry that names no person is not carried.
- **A status with no read behind it gets one.** A reading or paused item
  gets a read in progress from its start date. A did-not-finish item gets a
  did-not-finish read with no stop date. A read item with no logged entry
  gets a finished read with its start and finish dates, or with no dates
  when none were known.
- **The status wins.** On a read item, the latest read takes the status's
  start and finish dates. A reading or paused item that still carried a
  finish date — an earlier Shelf kept it when you started reading again —
  loses it, because a read in progress has no end.
- **Three date stamps change.** Pressing **Read** on a book already read
  changes no date. A Quick Rate rescan of a finished item changes no date.
  **Read again** starts a new read with today as its start, where an
  earlier Shelf kept the old start date.
- **The portable archive carries reads.** An archive from before this
  upgrade still imports: each reading-log entry in it becomes a finished
  read. An older Shelf ignores the reads in a new archive and imports its
  items with no read history. See [Portable archive](#3-portable-archive).

The old reading log is gone after the migration, so rolling back needs the
backup you took before upgrading. See
[Items → Status](user-guide/items.md#whats-on-the-page) for the history and
its controls.

### After upgrading to 0.117.0

**Hardcover links now belong to one Hardcover account.** No migration runs,
and you need to do nothing.

- **Your links are kept.** The first time you push, import or export, or
  change the status of a linked book, Shelf records which Hardcover account
  your token belongs to.
- **You can switch accounts.** Save another account's token on your Account
  page. Your next Hardcover action drops the links to the old account's
  library, and your next push or export links each book again from the new
  account's library. See
  [Users & roles → The Account page](user-guide/users-and-roles.md#the-account-page).
- **A portable archive no longer carries Hardcover links.** An export leaves
  them out. An import ignores them, also from an archive made before this
  upgrade, and keeps the links you already have. Your next push or export
  links the books again. See [Portable archive](#3-portable-archive).

### After upgrading to 0.116.0

**Paused and did-not-finish are reading states of their own.** No migration
runs, and no item you have changes on its own. Two things can move:

- **Books linked to Hardcover.** Earlier versions stored Hardcover's
  **Paused** as reading and its **Did Not Finish** as read. The sync now maps
  both exactly, and it overwrites a local status that differs. So on the
  first Hardcover sync after the upgrade, each linked book that is Paused or
  Did Not Finish on Hardcover changes here from reading or read to paused or
  did not finish. It leaves Home's **In progress** strip, and a
  did-not-finish book leaves the finished counts in Stats and the wrap-ups.
  Its dates are kept.
- **Imports.** A StoryGraph `did-not-finish` row and a Libib `Abandoned` row
  now import as did not finish, with no finish date. Earlier versions imported
  them with no status. A file you imported before is not re-read.

See [Items → Status](user-guide/items.md#whats-on-the-page) for what the two
states do.

### After upgrading to 0.115.0

**Owners can let viewers see the wishlist as gift ideas.** Three migrations
run. Migration 112 adds a **Can see gift ideas** column to each library
member. It starts off for everyone. Migration 113 adds a table for gift
claims, and migration 114 indexes it. There is nothing to do.

Nothing changes until an owner ticks the box for a viewer on the **Sharing**
page. Roles, sign-ins, invites and share links work as before. The new
**Gift ideas** feature starts on, in the Standard profile. See
[Wishlist & Store Mode → Gift ideas](user-guide/wishlist-and-store-mode.md#gift-ideas).

- **The portable archive does not carry gift claims.** This is by design. An
  archive is the owner's, and an owner never sees claims. After a move,
  gifters claim again on the new server.
- **A database backup does carry them.** The Settings backup and a copy of
  `data/` hold the claims table. A server admin who opens that file could
  read who claimed what. Shelf itself never shows a claim to an owner or
  member.

### After upgrading to 0.113.1

**Some series cards may merge or split.** No migration runs, and no stored
name changes. Series names now match one way everywhere: the case of A–Z and
spaces at either end are ignored, nothing else. A series name that was saved
with a stray space at either end now joins the card of the same name. Two
names that differ only in an accented letter's case, such as `Élan` and
`élan`, now show as two cards; rename one onto the other to merge them. See
[Series](user-guide/series.md).

### After upgrading to 0.111.0

**Each series has its own page, which shows the last completeness check.**
One migration runs. Migration 111 adds a column that stores the book list a
series completeness check found. There is nothing to do. A series checked
before the upgrade shows its counts but no list until you press **Check
completeness** on its page. See [Series → A series' own page](user-guide/series.md#a-series-own-page).

### After upgrading to 0.108.0

**Share links can expire, and each one records who made it.** Migrations
109–110 add two empty columns to share links. Existing links never expire
and show no maker. There is nothing to do. See
[Sharing](user-guide/sharing.md#properties).

### After upgrading to 0.107.0

**Each library's portable archive is kept apart from every other.** No
migration runs, and there is nothing to do. See
[Portable archive](#3-portable-archive).

- **Two library owners can export and import at the same time.** Each export
  and each upload is written to its own temp file, so neither sees the other's
  archive.
- **A preview belongs to the person and the library that made it.** Switch to
  another library before you press Import, and Shelf says the preview expired:
  upload the archive again. Each person has one preview at a time in each
  library. A preview made before the upgrade also reads as expired.
- **The preview names the library an archive was exported from**, when the
  archive says. The name is a label only. An import always goes into your
  active library.
- **The archive format is still version 3.** A Shelf that reads version 3
  imports a new archive and ignores the library name.
- **Old temp files go by themselves.** A `shelf_archive_tmp.zip` or
  `shelf_import_tmp.zip` left in `data/` is deleted by a later archive
  export or import once it is six hours old.

### After upgrading to 0.106.0

**Eight migrations run.** One adds an empty table for proxy sign-in, two
add the empty rating columns described under **New: ratings** below, and five
are for the borrow requests described under **New: borrow requests** below.

Shelf now applies
`SHELF_TRUST_PROXY` itself, inside the app, and the container runs uvicorn
with `--no-proxy-headers`. Forwarded headers are trusted from the same
addresses as before.

- **Under Docker there is nothing to do.**
- **The legacy `SHELF_TRUST_PROXY=1`** is now ignored with a startup warning,
  and Shelf trusts `127.0.0.1` as if the variable were unset. Forwarding
  behaves as before. Set the address to use proxy sign-in.
- **A hand-run uvicorn** that sets `FORWARDED_ALLOW_IPS` keeps working. Move
  the list to `SHELF_TRUST_PROXY` and add `--no-proxy-headers`. The flag is
  required to use proxy sign-in.
- **New, off by default: sign-in by your proxy** (Authelia, Authentik). See
  [Sign-in by your proxy](https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik).
- **One table is added on first start.** `user_identities` holds links
  between an external sign-in provider and a Shelf account. It starts empty,
  and nothing in this release writes to it, so there is nothing to do.

**New: private items.** An owner or member can mark an item **Owners and
members only**, so the library's viewers, share links and API tokens do not
see it. See [Users & roles → Private items](user-guide/users-and-roles.md#private-items).

- **Nothing changes on upgrade.** No migration runs for it. Every item stays
  visible to everyone in its library until someone marks it private.
- **The portable archive carries it, and CSV export does not.** A library
  moved with an archive keeps its private items private. A library moved with
  a CSV arrives with every item visible, so mark the private items again on
  the new server. A database backup keeps the setting.

**New: ratings.** Each person can give an item their own half-star rating.
See [Items](user-guide/items.md#whats-on-the-page).

- **Two migrations run**, each adding one nullable `rating` column: one to
  `user_item_state`, where each person's rating lives, and one to `items`,
  which stays empty. Nothing is backfilled, so every item starts unrated for
  everyone.
- **The portable archive now carries your ratings**, as part of the one
  person's reading state it already carried. An archive from an earlier
  Shelf has no ratings and imports without them. A database backup carries
  everyone's.
- **Imports can now bring ratings in.** Goodreads, StoryGraph and
  LibraryThing files, and the Hardcover pull, fill in a rating only where you
  have none. To pick up the ratings from a file you imported before, import
  it again in **Update** mode, which also refreshes the other fields that
  file carries. See
  [Import & export → Ratings](user-guide/import-and-export.md#ratings).

**New: borrow requests.** A viewer of a library can ask to borrow one of its
items, and an owner or member approves or declines. Approving records the
loan. Each person's **Borrowing** page lists their own requests and the loans
to them, in every library they belong to. See
[Lending → Borrow requests](user-guide/lending.md#borrow-requests).

- **Five migrations run.** One adds the `borrow_requests` table, three add
  its indexes, and one adds an empty `user_id` column to `borrowers`, which
  links a borrower to a Shelf account. The table starts empty and the column
  starts NULL, so no existing borrower is linked to anyone. There is nothing
  to do.
- **It is part of Lending.** There is no new feature switch. With Lending off
  in Settings → **Features**, nothing of it shows.
- **The portable archive carries neither the requests nor the links.** An
  imported borrower is a plain name; see
  [Portable archive](#3-portable-archive). A database backup carries both.

**The archive format is now version 3.** A portable archive now carries the
location tree, the custom game platforms its games use, and which items are
private. No migration runs for it. See
[Portable archive](#3-portable-archive).

- **Upgrade the receiving server first.** An older Shelf refuses a version 3
  archive with its "upgrade Shelf" message.
- **A version 1 or 2 archive still imports.** Its locations arrive as a flat
  list: each full path, such as `Office / Shelf 2`, becomes one top-level
  location, because Shelf does not split an old name into a tree. Every item
  arrives visible to everyone in the library. To move the tree and the
  private items, upgrade the source server and export a new archive.
- **Only a server admin's import adds a game platform.** When an archive's
  games use a platform the receiving server does not have, a server admin's
  import adds it. For an owner who is not a server admin, those games are
  skipped, and the preview names their platforms. A server admin can add the
  platforms under Settings → Library → **Game Platforms**, and the owner can
  then import again. A version 1 or 2 archive names no platforms, so its
  games on a platform the server does not have are skipped for everyone, as
  before.

**Each library's notifications now go to its own people.** No migration
runs. See [Lending → Reminders](user-guide/lending.md#reminders).

- **Price-drop and release-radar digests go to each owner's and member's own
  notification URL** for that library, the one they set on the Account page.
  Viewers get none. A server with more than one library names the library in
  each digest's title.
- **The server-wide URL now has a condition.** It gets a library's price-drop
  and release digests, and its overdue loans that no lender's own URL takes,
  only while a server admin is an owner or member of that library. This
  applies to every library, including the only one on a single-library
  server.
- **A library with no such server admin stops sending to the server-wide
  URL.** On a server with several libraries, that is a library none of whose
  owners or members is a server admin. On any server, it is also a library
  whose server admins were all made viewers of it. Its owners and members
  should save their own URL on the Account page to get its digests and the
  reminders for the loans they make. Its loans with no lender, such as loans
  made before per-person reminders or brought in by a portable archive, then
  show only on the Lending page, unless a server admin joins the library as
  an owner or member.
- **A single-library server with only the server-wide URL is unchanged**,
  while a server admin owns or is a member of the library — the usual case
  after an upgrade. It gets the same messages with the same titles.

### After upgrading to 0.105.0

**No migration runs.** One number can go up. The Cover Review queue and the
Settings **"N items without a cover"** figure now count an item whose cover
path is empty or only spaces, as Home's **Missing covers** tile already did.
Shelf changes no stored path and fetches no artwork for those items by itself.

### After upgrading to 0.104.0

**Each Audiobookshelf library now syncs into one Shelf library.** Take a
backup before you upgrade, as always. See
[Integrations → Audiobookshelf](user-guide/integrations.md#audiobookshelf).

- **A server with one Shelf library sees no change.**
- **A server with several Shelf libraries stops copying Audiobookshelf items
  into all of them.** Since 0.102.0 the scheduled sync filed every included
  Audiobookshelf library into every Shelf library, and **Sync Now** into the
  Shelf library you were looking at. From this release each
  Audiobookshelf library goes to the first Shelf library created on the
  server, until a server admin picks another with its **Sync into** choice on
  the Audiobookshelf Sync card.
- **Copies made before the upgrade stay where they are.** Nothing is moved or
  removed on start. **Move Excluded or Remapped Items to Trash** on the
  Audiobookshelf Sync card moves the extra copies to each Shelf library's
  Trash, from which they can be restored.
- **A sync that cannot reach Audiobookshelf is retried at the next poll.**
  Before, an unreachable server still counted as a completed scheduled sync
  and waited a full interval.

### After upgrading to 0.103.0

**Reading status is now each person's own.** Take a backup before you
upgrade, as always. See
[Libraries & members → What is yours](user-guide/libraries-and-sharing.md#what-is-yours-and-what-is-the-librarys).

- **Every member starts with the library's statuses.** On the first start,
  each status, start and finish date and reading-history entry is copied to
  every member of the item's library, whatever their role, so everyone sees
  the statuses they saw before. From then on, a change one person makes is
  theirs alone.
- **Hardcover sync carries on for the first server admin.** The token on the
  Hardcover card is now the *metadata* token. It still syncs reading status,
  but only for the lowest-id server admin, until they save their own token on
  the Account page. Every other reader who wants Hardcover sync connects their
  own account on their Account page. The sync schedule is unchanged and
  applies to everyone. `HARDCOVER_TOKEN` behaves the same way.
- **Overdue reminders go to the lender.** A loan made from now on records who
  lent it. A lender who saves their own notification URL on the Account page
  gets that loan's reminders. Every loan made before the upgrade has no lender
  and stays with the server-wide URL, as does every loan whose lender has no
  URL of their own. Price-drop and release-radar digests are unchanged.
- **The account dialog is now the Account page** (account menu →
  **Account**): profile, language, password, API tokens, and the new
  Hardcover and Notifications sections.
- **A portable archive now carries one person's reading state** — that of the
  person who exports it — and no lenders. A database backup carries
  everyone's. See [Portable archive](#3-portable-archive).
- **The way back is the backup.** Downgrading is not supported. Statuses and
  history changed after the upgrade are not visible to an older image, so to
  go back, restore the database backup taken before the upgrade and run it
  under the older image.

### After upgrading to 0.102.0

**One server can now hold several libraries, and people join one by invite
link.** See [Libraries & members](user-guide/libraries-and-sharing.md). Take a
backup before you upgrade, as always.

- **Roles move into the library.** Every admin becomes a **server admin** and
  an **owner** of your existing library; every editor becomes a **member**;
  every viewer stays a **viewer**. Nothing you can do changes, and nothing
  visible changes until someone creates a second library or uses an invite.
- **Settings shows each person only their own cards.** A server admin sees the
  server-wide cards, an owner the library's own. On an upgraded install every
  former admin is both, so Settings looks the same.
- **Library roles are now set on the library's Sharing page**, in the account
  menu, not in Settings → Users. Settings → Users keeps accounts, passwords
  and the new **Server admin** tick box, and gains a **Libraries** card.
  A script that called `POST /api/users/{id}/role` must change: that route no
  longer exists. (Only `/api/v1` is a contract; see [API](API.md).)
- **Existing API tokens keep reading the library they read before.** Each one
  is bound to its owner's first library. A token made from now on reads the
  library its owner was looking at when they made it.
- **Store Mode keeps its offline data per library.** Open the store page
  once while online after the upgrade, before you rely on it offline: the
  device fetches the library's data again under its new key. Scans that were
  queued before the upgrade are kept, and sync into the library you are
  looking at.
- **What moves with which backup.** A database backup carries every library,
  every membership and every unused invite (as a hash). A
  [portable archive](#3-portable-archive) carries none of them: it holds one
  library's catalog, and imports into the library of whoever imports it. After
  moving to a new server with an archive, invite people again.

### After upgrading to 0.101.0

**This upgrade is not reversible in place. Take a backup first.** It makes
every ISBN, UPC and name unique within a household rather than across the
whole server, which rebuilds several tables on the first start. Nothing
changes in what you see. An older image cannot run on the upgraded database,
so the way back is the database backup taken before the upgrade, restored and
run under the older image — not a downgrade, and not an archive export.

### After upgrading to 0.100.0

**This upgrade is not reversible in place. Take a backup first.** It adds a household to
every row of your library and puts every user in it, all in household 1.
Nothing changes in what you see. An older image cannot read the upgraded
schema, so the way back is the database backup taken before the upgrade, not
a downgrade and not an archive export. A portable archive carries no
household: it imports into the library of whoever imports it.

### After upgrading to 0.98.0

**FastAPI's `/docs`, `/redoc` and `/openapi.json` are gone.** A tool that
fetched `/openapi.json` should fetch `/api/v1/openapi.json` with an API token
instead. That document lists only the versioned API; see [API](API.md).
A dashboard that lost its covers in 0.97.0 can show them again: with a token,
read each item's `cover_url` from `/api/v1/items`.

### After upgrading to 0.97.0

**Cover images now need a signed-in session.** Inside Shelf nothing
changes. Anything outside Shelf that loaded `/covers/<id>.jpg` directly —
a dashboard, another app, a bookmark — now gets a redirect to the sign-in
page instead of the image. Share links are unaffected: their pages load
covers through the link, and only for the items the link shows.

### After upgrading to 0.93.0

**One migration runs.** It adds a column that keeps the series number as you
typed it (`44a`, `3.10`). Existing series numbers display as before, and no
action is needed. Archives now carry the typed number; an archive written by
an older version still imports.

### After upgrading to 0.90.0

**The interface now follows each browser's language.** A user who has not
picked a language, and whose browser asks for German, Italian or Simplified
Chinese, sees that language from the first page. Text that is not yet
translated stays in English. Everyone else sees no change, except a new
**Language** field in the Account dialog (now the Account page).

There are two ways back. Per user, pick **English** in Account → Language.
Per server, set `SHELF_I18N=off` in `.env`. No migration runs, and no other
action is needed.

### After upgrading to 0.76.0

**Two migrations run.** They add an `asin` column to `items`, for Audible's
product id, and an index on it. Both leave every row as it was, so they are
quick even on a large library, and they need no action from you.

**The first Audiobookshelf sync afterwards may count items as Updated.**
Every Audiobookshelf item whose own record has an ASIN gains it on that sync,
which is a change; later syncs count those items as Unchanged again. If
Audiobookshelf has no ASINs — they come from its Audible metadata provider —
nothing changes and the count stays Unchanged. See
[Integrations](user-guide/integrations.md#audiobookshelf).

**The portable archive now carries each audiobook's ASIN.** An archive from
an older Shelf has none, and still imports — those items arrive without one.

### After upgrading to 0.75.0

**Buy links starts the way Valuation stands.** If Valuation is off — as it is
under the Standard and Minimal profiles — the upgrade turns the new
[Buy links](user-guide/wishlist-and-store-mode.md#buy-links) feature off too.
Otherwise it is on, but it shows nothing until you enter an affiliate tag
under Settings → Library → **Buy links**. Change it under Settings →
**Features**.

### After upgrading to 0.74.0

**One table is added on first start.** `api_tokens` holds the
[API tokens](homelab-integration.md) dashboards use to read Shelf. There is
nothing to do.

**API tokens start off.** An upgraded install keeps the new API tokens feature
off until an admin turns it on under Settings → **Features**. A new install
with the Everything profile has it on.

**Tokens are in a database backup, not in a portable archive.** A database
backup holds each token's hash, never the token itself. A portable archive
leaves tokens out, so a new install restored from an archive starts with none:
make new tokens and update every dashboard that used the old ones.

### After upgrading to 0.73.0

**Two tables are added on first start.** `release_watches` and
`upcoming_releases` hold the series you watch for new volumes and the
announcements found for them. There is nothing to do.

**Release radar starts the way Hardcover stands.** If Hardcover is turned off
under Settings → **Features**, the upgrade turns the new Release radar feature
off too, so the install does not start spending its Hardcover token. Otherwise
it is on, but nothing is checked until you watch a series. See
[Series → Watching for new volumes](user-guide/series.md#watching-for-new-volumes).

**Watches are in a database backup, not in a portable archive.** Copying
`data/` or downloading a Settings backup keeps them. A portable archive leaves
them out, so a new install restored from an archive starts with no watches;
**Watch all complete series** on the Series page puts them back in one click.

### After upgrading to 0.71.0

**Two tables and a column are added on first start.** `audit_sessions` and
`audit_entries` hold [audits](user-guide/audits.md); each copy gains a
*missing since* mark, empty until an audit sets it. There is nothing to do.

**Inventory's missing-items button is replaced by audits.** The button that
listed what you had not scanned is gone: press **Start audit** in the strip
above the camera, scan, then **Finish audit** for the report. Scanning in
Inventory mode without an audit still confirms and moves items as before.

**Audits and missing marks are in a database backup, not in a portable
archive.** Copying `data/` or downloading a Settings backup keeps them. A
portable archive leaves them out, so a copy restored from an archive is not
marked missing until the next audit says so.

### After upgrading to 0.70.0

**Collector tools starts the way Valuation stands.** If Valuation is off — as
it is under the Standard and Minimal profiles — the upgrade turns the new
Collector tools feature off too. Otherwise it is on, and the
[Labels page](user-guide/labels.md) appears in the account menu. Change it
under Settings → **Features**.

**Existing copy barcodes are kept.** A copy that already has a barcode you
typed keeps it, and a scan of it now acts on that copy. No copy gets a code
until you assign one.

### After upgrading to 0.62.0

**A `price_history` table is created on first start.** It holds the list
prices the new [price alerts](user-guide/wishlist-and-store-mode.md#price-alerts)
record for wishlisted books. It starts empty and fills only while Price alerts
is on and an ISBNdb key is saved.

**Price alerts starts the way Valuation stands.** If Valuation is off — as
it is under the Standard and Minimal profiles — the upgrade turns Price alerts
off too. Otherwise (the Everything profile, or an install that never chose a
profile) it is on, and if an ISBNdb key is saved the first check runs a few
minutes after the upgrade, looking up to 100 wishlisted books a night — each
one an ISBNdb request against your plan. Change it under Settings →
**Features**, or lower **Books checked per night** under Settings →
Integrations → Collection Valuation → **Price alerts**.

**Price history is in a database backup, not in a portable archive.** Copying
`data/` or downloading a Settings backup keeps it. A portable archive leaves
it out, so importing an archive into a new install starts every book's price
history from zero — and, as with loans and reading history, an archive
exported before a change and imported after it does not bring history back.

### After upgrading to 0.59.0

**Stats' Books Read per Year chart may show lower bars.** It now counts only
books, audiobooks, ebooks, comics and manga. A film, game, album or magazine
you marked finished used to count there too. It still counts in the
**Finished in <year>** card, as *watched*, *played* or *read*.

**Hardcover sync skips anything that is not a book.** An item you once linked
to Hardcover as a book and later changed to a DVD, game, music or magazine
keeps its link, but its status is no longer sent to Hardcover or overwritten
from it.

**No migrations run, and no stored data changes.**

### After upgrading to 0.56.0

**The first start builds an author index.** Shelf reads every item's authors
field and records each author separately, so the item page can link each name
and Browse can filter by one author. It takes a moment on the first start and
logs one line — `Built author index: N items, M authors`. **No item data
changes**: the authors field is only read, never rewritten, and a name that
was split wrongly is fixed by editing the field (see
[Items](user-guide/items.md#whats-on-the-page)).

The index is not part of a CSV export or a portable archive. It is rebuilt
from the authors field wherever the items land — after an import, a database
restore, or a later release that changes how the field is read.

**No migrations run.** Two tables are added alongside the existing ones.

### After upgrading to 0.51.0

**`SHELF_TRUST_PROXY` is now the proxy's address.** Set it to the address
your reverse proxy reaches Shelf from (`127.0.0.1` on the same host, the
Docker bridge gateway under `docker run -p`, or the proxy's LAN address), or a
comma-separated list for a chain. The old value `1` keeps working for a
same-host proxy: it now means `127.0.0.1`, and Shelf prints a startup warning
asking for the address. For a proxy on another machine, `1` makes every client
share the proxy's rate-limit bucket until you set the address. See
[HTTPS and reverse proxies](https-and-reverse-proxy.md#2-reverse-proxy-with-a-real-certificate).

**`CF-Connecting-IP` is no longer read.** Behind Cloudflare, list
Cloudflare's published IP ranges in `SHELF_TRUST_PROXY` instead.

**A restore now signs out every session that existed before it.** That
includes a session a restored backup would otherwise have accepted, such as
one from before a password change the backup does not contain. Everyone logs
in again after a restore.

**No migrations run.**

### After upgrading to 0.49.0

**Exports now include Trash.** The CSV export gains a `deleted` column, and
the portable archive carries the items and copies in Trash with the dates they
were deleted. Importing either puts them back in Trash; an import never moves
a live item to Trash. A viewer's CSV export still leaves Trash out. See
[Import & export](user-guide/import-and-export.md#what-an-import-does-with-trash).

**The archive format is now version 2.** An older Shelf refuses a version 2
archive with its "upgrade Shelf" message, so upgrade the receiving install
first. Version 1 archives, taken before this upgrade, still import — every
item in them arrives live.

**The archive is still not an undo.** Importing an archive restores an item
you have since moved to Trash, but it adds none of the archive's reads
or loans to an item that is already there — history that was lost stays lost.
Trash itself is the way to undo a delete, and a database backup is the way to
undo anything else.

**No migrations run.**

### After upgrading to 0.46.0

**Delete now moves things to Trash.** Deleting an item — from its page, from
Browse's bulk delete, or by the Audiobookshelf excluded-library cleanup — and
removing a copy no longer delete anything. The item or copy goes to
[Trash](user-guide/items.md#trash) (account menu → Library) with everything
attached to it, and **Restore** brings it back. Only an admin's **Delete
permanently** or **Empty expired** removes a row for good. Merging records
still removes the merged record, as before.

**Nothing you deleted before this upgrade comes back.** Those deletes were
permanent when you made them; Trash starts empty.

**The retention window defaults to 180 days** (Settings → Library → Trash).
Past it, admins see a banner offering to empty the expired rows; nothing is
deleted automatically.

**No migrations run.** The columns Trash uses shipped earlier, empty.

**Exports leave Trash out.** The CSV export and the portable archive contain
only what is not in Trash; the database backup carries everything. (0.49.0
adds Trash to both — see above.)

### After upgrading to 0.43.0

**Kids books become books with a tag.** `kids_book` was a media type that had
no behaviour of its own — everything it did, `book` already did. On the first
boot after this upgrade, every kids book in your library becomes a **book
carrying the `Kids` tag**. Nothing is lost: the tag is filterable on Browse
exactly as the old type was, and the `Kids` tag is global, so you can put it
on anything.

**A kids book that shares an ISBN or barcode with a book you already have is
merged into it.** That happens because the two rows become the same book once
the type is translated, and they cannot both exist. The existing book's own
details are kept — its title, notes, value and reading status. What moves
across is everything you would miss: tags, physical copies, scan and reading
history, loans (including both, if the two were on loan at once), and wishlist
membership. If the kids book was one you owned, the surviving book is marked
owned too. A physical copy brings its own shelf location with it, so the
surviving book can show a location it did not have before — that is the copy's
location, not a change to the book's own details.

**This is one-way, and the way back is a backup *and* the previous image.**
There is no migration that turns books back into kids books, and restoring a
backup through this version will simply convert it again — Settings → Restore
re-runs the upgrade on whatever it restores. To get back to how things were
you need both the backup you took before upgrading and the Shelf version you
were on. **The portable archive is not a way back**: an archive that names
`kids_book` imports as a book with the `Kids` tag, exactly like the upgrade.

**One migration runs.** It adds a nullable `media_type` column to `tags`,
which is an advisory scope for a later release; every existing tag comes out
global, and nothing is scoped by this upgrade.

**The CSV export has a new last column, `tags`.** Import reads it and is
additive — it adds tags and never removes one — so a file from an older Shelf
with no `tags` column imports exactly as it did before.

### After upgrading to 0.42.4

**Two migrations run.** They add a `deleted_at` column to `items` and to
`item_copies` and leave it empty on every row. No row is rewritten, so they are
quick even on a large library, and they need no action from you.

**Nothing changes on screen.** Every item, copy, count, filter badge, export
and share link shows exactly what it showed before, and deleting something
still deletes it permanently. What changed is underneath: every read of an item
now goes through a filtered view rather than the table. That is groundwork — a
later release uses it for a Trash you can restore from.

**Backups are unaffected.** The view exists only for the life of a database
connection, so it is never written into a backup file. A backup taken from
Settings still contains no views and restores exactly as before.

### After upgrading to 0.42.0

**No migrations run.** Your items keep the state they had: everything you
marked as not owned is still on your wishlist. An item becomes *neither owned
nor wishlisted* only when you make it so — see
[Cleaning up a wishlist after a Goodreads import](user-guide/import-and-export.md#cleaning-up-a-wishlist-after-a-goodreads-import).

**Valuation totals can drop.** The valuation now counts only what you own. If
any wishlist items had values, the collection total, the Stats page's **Est.
Value** and the insurance report are lower by that amount. Earlier points on
the value-over-time chart stay as they were recorded. See
[Stats and valuation](user-guide/stats-and-valuation.md).

### After upgrading to 0.41.1

**Four migrations run.** They add two tables (`lists` and `list_items`), seed
one list named *Wishlist*, and put every item you had marked as not owned onto
it. They write one row per wishlist item, so they are quick even on a large
library, and they need no action from you.

**Nothing changes on screen.** Every wishlist badge, filter, count and share
link shows exactly what it showed before. What changed is underneath: being on
the wishlist is now its own fact rather than a side effect of *not owned*.
That is groundwork — a later release uses it to let an item be neither owned
nor wishlisted, for books you have read but do not own.

Portable archives and CSV exports carry it. Each item in an archive gains a
`wishlisted` key, and the CSV export gains a `wishlisted` column at the end.
An archive or CSV written *before* this release imports normally: without the
key, Shelf derives wishlist membership from the item's owned flag, exactly as
that file already meant.

### After upgrading to 0.39.0

**One migration runs.** It adds a single column (`items.cover_review_dismissed`)
and writes no rows, so it is instant on any size of library and needs no action
from you. Nothing existing changes meaning: every item starts undismissed.

One number will look different, deliberately. The Settings **"N items without a
cover"** figure and Home's **Missing covers** tile both now exclude items you
have marked **Not available** in the new review queue. Before the queue existed
there was nothing to exclude, so this only diverges once you start using it —
and the two agree with each other, which is the point.

Portable archives carry the flag: a library exported after this release and
restored later keeps its "not available" verdicts. An archive written *before*
this release restores normally, with every item undismissed.

### After upgrading to 0.38.0

No migration runs and no data changes. What changes is what Shelf *shows* you,
and two of those will look different on a collection that has ever merged two
owned records:

- **An item with more than one physical copy now lists all of them** on its
  page, in place of the single **Location** line. An item with one copy is
  unchanged.
- **A shelf audit expects an item wherever any of its copies is.** A room
  holding a non-primary copy used to report clean; it will now list that copy
  as missing until you scan it. That is the correct answer — the copy really is
  in that room — but the first audit you run after upgrading can show items you
  are not used to seeing.

Scanning an item at a shelf where none of its copies live no longer relocates a
copy onto that shelf: it reports where the copies actually are and changes
nothing. Single-copy items still relocate on a scan, exactly as before. See
[Scanning](user-guide/scanning.md#auditing-a-shelf-with-more-than-one-copy).

### After upgrading to 0.36.0

Six migrations run, and one of them **writes rows**. Every item that is marked
owned **and** already has a location gets one primary physical-copy record
created for it, holding that location. Items with no location get nothing — the
backfill deliberately does not treat *owned* on its own as proof that something
is a physical object, because on a collection with many unplaced rows that
would manufacture a copy for each of them. At 0.36.0 nothing in the interface
looked different — an item's own **Location** field kept working as before and
now moved that item's primary copy with it. Copies became visible in 0.38.0;
see the note below, and [Physical copies](item-copies.md).

Your existing locations become top-level nodes of the new location tree, with
their names unchanged. You can now nest them — see
[Locations](user-guide/locations.md) — and once you do, a location that still
has children cannot be deleted until its children are moved or deleted.

Nothing to set, and nothing to do. As with any upgrade, take a backup of
`data/shelf.db` first; a database that has run these migrations will not load
in an older image.

### After upgrading to 0.31.0

Photo Intake now looks up rows you type DVD or Video Game, on TMDb and IGDB.
The lookup runs **at the moment you confirm**, so rows you confirmed before
this release are not revisited — they keep the bare title they were filed with,
for the same reason the 0.17.1 note below gives. Delete and re-import the ones
you want filled in.

Nothing to set: it uses the TMDb and IGDB credentials you may already have for
barcode scanning. Without them those rows are filed under their title exactly
as before.

### After upgrading to 0.30.0

The JWT signing key moves out of the database. On the first start it is written
to `data/signing.key` (0600) and the `settings` row is deleted — the *value* is
preserved, so nobody is signed out and stored credentials stay readable. There
is nothing to do and nothing to set.

If the data directory is not writable, Shelf keeps using the key exactly as
before and logs a warning naming the reason. Nothing breaks; the move simply
has not happened yet, and it will on the first start after the directory
becomes writable.

Restoring a backup taken before 0.30 brings the old row back. The next start
removes it again, which is why restore already asks you to restart.

### After upgrading to 0.18.0

Browse's list view no longer hides columns on its own at narrow widths. Author
used to disappear below 768px, Type and Location below 1024px, and Status below
640px; now the columns you have chosen are the columns you get at every width,
and the table scrolls sideways inside its own frame if they do not fit. So the
list view on a phone will look busier than it did before the upgrade — that is
the change, not a fault.

The fix is the new **Columns** button in the list-view toolbar: untick what you
do not want on that device. The choice is stored per browser, so trimming the
columns on your phone leaves the desktop alone.

### After upgrading to 0.17.1

DVDs and video games you scanned before this release were filed with a bare
title and no synopsis, year or cover. **They are not rewritten in place** —
rewriting a record you may since have edited by hand would be the wrong
default. To fill one in, delete it, have an owner **Delete permanently** from
Trash, and re-scan it: a re-scan of an item still in Trash restores it as it
was. New scans pick up the metadata on their own.

This release also fixes a credential that was being written to the container
log (your Twitch client secret on every IGDB token refresh, your TMDb key on
every **Test key** click). If you have sent container logs off the host or
attached them to a bug report, rotate both credentials.

### After upgrading to 0.17.0

The first time you open **Store Mode** after this upgrade, it re-downloads its
offline files once. That is expected: the offline cache is now versioned from
the files it holds, so a new release replaces it automatically instead of
waiting for someone to bump a version by hand. It settles immediately after,
and nothing you have scanned or queued is affected.

## What to back up

Everything is in the `data/` directory:

| Path | Contains | Needed to restore? |
|---|---|---|
| `shelf.db` (+ `-wal`, `-shm`) | Every library's catalog, users and their library memberships, readers and their guardians, settings, loans, gift claims, every person's reading status, reads, journal entries, reading goals, Up Next lists and saved searches, every library's packing list, encrypted credentials (each person's own Hardcover token, Audiobookshelf key and notification URL included) | Yes |
| `covers/` | Cover images | Optional — covers re-fetch, but "Retry missing covers" on a big library takes a while |
| `certs/` | Self-signed TLS cert | Optional — regenerated if missing (re-trust on devices) |
| `encryption.key` | Decrypts stored API credentials | Only if you want to keep them; otherwise re-enter keys in Settings |
| `signing.key` | Signs login sessions | Optional — without it every user signs in again; nothing else is lost |
| `shelf_before_restore_<date>_<time>.db` | A library saved before a restore, whether or not the restore finished. See [Undo a restore](#undo-a-restore) | No |

## Three kinds of backup

### 1. Copy the directory

Stop the container (or at least make sure no import is running), then copy
`data/`. SQLite in WAL mode is safe to copy hot for *most* purposes, but
stopping first guarantees a consistent snapshot.

Note what this method captures: copying `data/` takes both key files along with
the ciphertext they protect, so the copy is a full-trust artifact — treat it the
way you would treat the running instance. The Settings backup below is the one
to hand to anyone else, because the database holds no key material.

### 2. Database backup from Settings

Settings → Data → **Backup & Restore** downloads `shelf.db`. Tick the
passphrase option and the download is AES-encrypted — safe to store off-site.
Restore from the same card, then **restart the container** to finish.
Everyone signs in again, with the accounts and passwords in the backup.

Note the backup contains password hashes and encrypted
credentials, but **no covers**. It holds every library's gift claims too,
which Shelf shows to no owner or member, and every person's journal
entries, which Shelf shows to no one else; keep the file private. It also carries which features are turned on
or off in Settings → **Features**, because those switches are settings: a
restore brings them back as they were when the backup was taken. The switch of the
optional [update check](user-guide/settings.md#updates) travels in the same way.

Before it replaces anything, Shelf checks the backup for damage, updates it to
the version you are running, and saves a copy of your current library. If any
of that fails, the restore stops, the card says why, and your library stays as
it is. [Troubleshooting](troubleshooting.md#a-backup-is-refused-when-you-restore-it)
says what to do about each message.

Shelf also refuses a backup whose database is newer than it supports. The card
says:

```
This backup was made by a newer version of Shelf (database version X; this version supports up to Y). Update Shelf, then restore it.
```

Your current data stays as it is, and everyone stays signed in. Update Shelf,
then restore the backup again. This check is also new in 0.128.3.

**A restore turns [finished sharing](user-guide/libraries-and-sharing.md#share-what-you-have-finished)
off for everyone**, in every library. The backup may be older than the day a
person turned it off, and a restore must not show their name again. Whoever wants
it ticks the box again on the Account page. Copying a database file into the data
folder by hand does not do this: sharing is then as it was in that file.

**Scan your location labels after you restore an older backup.** A restore
brings back the number each location had in that backup. Locations made since
then are gone, and a new location can get one of their numbers. A printed label
for a lost location can then open another place. See
[Locations → What a label does when things change](user-guide/locations.md#what-a-label-does-when-things-change).

#### Undo a restore

The library a restore replaced is saved in the data folder, beside `shelf.db`,
as `shelf_before_restore_<date>_<time>.db`. The card shows the exact name. The
time is the container's, which is usually UTC.

To go back, copy that file to your computer, upload it on the same **Backup &
Restore** card, and restart the container. Your user on the server may need
`sudo` to read the file. If the replaced library was damaged, its copy is
damaged too, and the card refuses it.

Shelf keeps the newest three copies and deletes older ones after each
successful restore. An undo is a restore too, so it also saves a copy. To keep
one for longer, copy it somewhere else.

A restore that does not finish keeps its copy too. When a later attempt also
fails after it saves a new copy, Shelf deletes an earlier copy if the new one
holds everything in it. New lines on the **Logs** page do not count as a change.
If anything else changed, or Shelf cannot tell, both copies stay. So there can
be more than three copies until a restore succeeds.

Each copy is as large as `shelf.db` and holds the same private data, password
hashes included. Delete the copies when you no longer need them.

#### If you cannot sign in after a restore

The restored library may have accounts or passwords you do not know. Put the
saved copy back by hand, on the server. These steps are for Docker Compose,
run in the folder with your `docker-compose.yml`. If you use `docker run`, the
commands are `docker stop shelf` and `docker start shelf`, and the data folder
is the one you gave to `-v`.

1. Stop Shelf and go to the data folder:

   ```bash
   docker compose stop shelf
   cd data
   ls shelf_before_restore_*
   ```

2. Move the current database out of the way. The `*` matters: it also takes
   `shelf.db-wal` and `shelf.db-shm`, if they are there. Left behind, they can
   damage the database you put back.

   ```bash
   mkdir replaced && mv shelf.db* replaced/
   ```

3. Copy the saved file into place, with the name you saw in step 1:

   ```bash
   cp shelf_before_restore_20261223_081500.db shelf.db
   ```

4. Start Shelf:

   ```bash
   cd ..
   docker compose start shelf
   ```

If a command says "Permission denied", put `sudo` in front of it. For step 2
that means both parts: `sudo mkdir replaced && sudo mv shelf.db* replaced/`.
You do not need to change the file's owner: Shelf corrects it at the start.

Sign in with the password you had before the restore. Keep the `replaced`
folder until everything looks right, then delete it. If it does not work, stop
Shelf, move `shelf.db*` into a second new folder, then move the files in
`replaced` back and start Shelf.

### 3. Portable archive

Settings → Data → **Portable archive** exports the library you are looking at
as a zip with items, tags,
locations, series, your reads and journal entries, checkouts, physical copies (those that have left included) **and cover
images** — and no
credentials, users, library members, readers, invites, external sign-in links or
instance-specific data. That includes the
Settings → **Features** switches: an archive carries no settings, so
importing one never turns a feature on or off, and it imports loans and other
data even for a feature that is off on the receiving server. It is the safe way to move to
a new server or hand your library to someone else, and it imports with a
preview step that shows what's new, what's already there and how duplicates
were matched. See [Import & export](user-guide/import-and-export.md).
**An archive names the library it was exported from**, and the preview shows
that name. It is a label only: an import always goes into the library you are
looking at. **A preview belongs to the person and the library that made it.**
Each person has one preview at a time in each library, and a preview made in
another library reads as expired. Every export and every upload has its own
temp file, so two owners can export and import at the same time without
seeing each other's archive.
**An archive carries the location tree**, with each location's own name, its
parent and its order, so nested locations arrive nested. **It does not carry
the numbers of the locations.** A printed
[location label](user-guide/locations.md#print-a-label-for-a-location) opens a
location by its number, and every location an import creates gets a new one. A
label you printed before the move can open another place or none, so print the
labels again. To keep them working, move `data/` or a database backup instead,
and keep the address of Shelf the same. **It carries the
custom game platforms its games use**, and no other platforms. Importing adds
a platform the receiving server lacks only when a server admin runs the
import; for anyone else the games on that platform are skipped, and the
preview names the platform. **It carries which items are
[private](user-guide/users-and-roles.md#private-items)**, and an import keeps
them private. An import in **Update** mode can make an item you already
have private, and no import ever makes a private item visible. An archive
from an earlier Shelf has none of these three: its locations arrive as a flat
list and its items arrive visible to everyone.
**An archive carries one person's reading state:** the status, dates, rating,
reads and journal entries of the person who exports it, and nobody else's. Importing gives
that state to the person who imports it. An item the import creates gets the
archive's reads; an item already there keeps its own. An archive from before
re-reads carries a reading log, which imports as finished reads, and a Shelf
from before re-reads ignores an archive's reads and imports no history.
**Each read carries its [journal entries](user-guide/journal.md)**, the
exporter's only, whatever the Reading journal switch says, and an item the
import creates gets them with its reads. An entry the import refuses — a
text over the length limit, or one with neither progress nor text — is
reported as one error; its read and the other entries still import. A Shelf
from before the journal ignores the entries and imports the reads without
them.
**Readers follow the same rule.** The archive never carries a
[reader](user-guide/users-and-roles.md#readers), its guardians or the
`reader_guardians` table: like every account, a reader is server data. Its
history travels in an archive exported while reading as it, which carries
the reader's reading state and none of the exporter's. An import made while
reading as a reader gives the archive's reading state to that reader, and
the preview names them. A preview made for one person is refused if it is
imported as another, with nothing written: preview it again. To move a
reader to a new server, create it there and import its archive while
reading as it, or move a database backup, which carries readers and their
guardians.
**It does not carry Hardcover links.**
A link to a book in your Hardcover library belongs to one Hardcover account,
and an archive cannot say which account. An import never adds one and never
changes one you already have. After a move, your next **Push to Hardcover**
or **Export to Hardcover** finds each book in your Hardcover library and
links it again, so no book is added twice. Loans arrive with no lender, so their
overdue reminders go to the server-wide URL, and only while a server admin
owns or is a member of the receiving library. A database backup is the way to
move every member's reading state.
The author index is not in the archive either: it is rebuilt from each item's
authors field on the receiving server. Neither are **Not duplicates**
decisions from the Duplicates page: they travel with a database backup, not
with a portable archive, so after a move a dismissed group shows again until
you dismiss it once more. External sign-in links travel the same way: a
database backup carries them and a portable archive does not, so after a move
each person's link to a sign-in provider is made again on the new server.
**Borrow requests and borrower links** travel the same way. The archive
carries each borrower by name only, never the `borrowers.user_id` link to a
Shelf account, and it carries no `borrow_requests`. An imported borrower name
matches only a borrower linked to no account; when the name is held only by a
linked one, the import creates `Name (2)`. After a move, the requests are gone
and every borrower is a plain name.
Wishlist price history is left out
too, and is not rebuilt — the receiving server starts recording prices afresh.
**Some detail is not in the archive.** A database backup carries all of it:

- **Music release detail** — the exact MusicBrainz release, its media and its
  track list. The music item itself is carried, as a catalogue record without
  that detail.
- **Periodical detail** — the publication an issue belongs to, and the
  issue's own details. The issue item itself is carried, with its contents.
- **Related-media links** (`item_links`) — the links that tie an item to its
  other formats, related items and adaptations. Link them again on the new
  server.
- **Who shares what they have finished** — an archive carries no accounts and no
  memberships. After a move, everyone starts with sharing off.
- **Reading goals** — set this year's again on Stats after a move.
- **Up Next lists** (`user_up_next`) — add the items again from their pages
  after a move.
- **The packing list** (`trip_items`) — it is for one trip. Choose the books
  again on the [Trip list](user-guide/trip-list.md) page.
- **The record of tags you removed from an item** (`item_tags_removed`) — it keeps
  a sync from bringing such a tag back. After a move the record starts empty. The
  tags of a series are in the archive.
- **Saved searches** (`saved_searches`) — they name this server's locations
  and authors by number, and those numbers can mean something else on another
  server. Save them again after a move.
- **Shelf audits** and the missing marks they set.
- **Shelf Fill sessions** (`fill_sessions`, `fill_entries`) — what each
  session filed and the scans it put aside. The items and their shelf
  positions are carried; the sessions are not.
- **Gift claims** (`wishlist_claims`) — by design, not as a gap. The archive
  is the owner's, and the owner never sees who claimed what. A database
  backup does hold them, so a server admin with the backup file could read
  them. See [Wishlist & Store Mode → Gift ideas](user-guide/wishlist-and-store-mode.md#gift-ideas).

A sensible routine: an automated copy of `data/` (e.g. nightly via your
backup tool), plus a portable archive before any big change.

## Rolling back

1. Stop the container.
2. Restore `data/` from the backup taken before the upgrade.
3. Start the previous image tag (`image: dangahagan/shelf:0.12.0`).
4. If you have added locations since that backup, scan your printed location labels again.

Do not skip step 2. If the upgrade migrated the database, an older image from
0.128.3 or later refuses to start on it. An image from before 0.128.3 does not
check, and can write to a database it does not understand.

If you only have a Settings backup, start the old image with an empty
`data/`, finish the setup wizard, then restore the database from Settings.
That backup must also be from before the upgrade.

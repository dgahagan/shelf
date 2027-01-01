# Integrations

Shelf works fully with no accounts anywhere. Each integration below adds
something specific. A server admin connects them under Settings →
Integrations, where each card has an inline setup guide. Three things are each
person's own instead, on their
[Account page](users-and-roles.md#the-account-page): their Hardcover account,
their Audiobookshelf key and their notification URL. Every key, in both
places, is stored encrypted and shown write-only.

## Hardcover

[hardcover.app](https://hardcover.app) — free, community-run Goodreads
alternative with an excellent data model.

**Adds:** bidirectional reading-status sync — every Hardcover status,
Paused and Did Not Finish included, maps to a Shelf state of its own, both
ways (see [Reading status vs. Hardcover](items.md#reading-status-vs-hardcover))
— with your ratings and finish dates going both ways and your Hardcover
reads coming in with their dates; richer metadata and synopses on lookup,
series completeness checks and one-click "add missing volumes to
wishlist", import of your Hardcover library, export of your Shelf books to
Hardcover, the **Discover** tab (recommendations), and the **release radar**
— watch a series and get a daily digest when a new volume is announced (see
[Series](series.md#watching-for-new-volumes)).

**Two kinds of token.** Hardcover has one token for the server and one for
each reader:

- **The metadata token**, on the Hardcover card in Settings → Integrations
  (server admin). It serves book lookups, series checks, the
  [lookup of missing series](series.md#books-you-added-before-connecting-hardcover),
  synopses, Discover and the release radar, for every library.
- **Your own token**, on your
  [Account page](users-and-roles.md#the-account-page) → **Hardcover**. Your
  reading-status sync, **Push to Hardcover**, **Import library** and
  **Export to Hardcover** run on it, and they move only your own statuses,
  ratings and reads. Each reader connects their own; any role can, and the
  scheduled sync runs for a viewer too.

**Coming in, Shelf only fills gaps. Going out, Shelf sends its own value.**
The scheduled sync and **Import library** bring your Hardcover star rating
across, but only onto a book you have not rated in Shelf: a rating you set in
Shelf is never overwritten, even with Import library's **Overwrite existing
items with Hardcover data** box ticked. Your Hardcover reads come in the same
way (see below). Going the other way, Shelf sends its own rating and finish
date to Hardcover, so a rating set in both places ends up as Shelf's at the
next push.

**What a push sends, and when.** A book already linked to your Hardcover
account is pushed at once when you:

- press a status button,
- rate it or clear its rating with the stars,
- scan it in the Scan page's **Quick Rate** mode, which marks it finished, or
- save **Edit** with a changed status, start date, finish date or rating.

**Push to Hardcover** on the item page sends the same, and links the book
first when it is not linked yet. If Hardcover takes the status and rating but
refuses the finish date, the button says so in red; press it again to retry.
It also refuses an item that is no longer a book, audiobook, ebook, comic or
manga, for example on a page left open while the item's type was changed.

Each push sends the book's current status and your rating. A book with no
rating in Shelf sends none, so it keeps the rating you gave it on
Hardcover. A clear goes out only when you clear the rating yourself, with the
stars' **×** or by choosing **Not rated** in **Edit**. When the book is Read with a
finish date, the push also puts that date, and your start date, onto the
matching read on Hardcover: the read Shelf already linked, or else
Hardcover's latest read for the book, or else a new one. Only a full-day
date is sent; a month- or year-precise date that came from Hardcover is not
sent back. No finish date is sent for a
[book read together](items.md#reading-status-vs-hardcover) either, only its
status and rating. **Export to Hardcover** sends status and rating for every
book, audiobook, ebook, comic and manga that has an ISBN, and for no other
type. It sends no finish dates: up to two more requests per finished book would
run a large library past Hardcover's daily limit.

**Reads come in with their dates.** Each sync and **Import library** brings
in the reads Hardcover holds for a linked book, and links each one to a read
in Shelf. A read Shelf already has — one with the same finish date, a
finished read with no date, or the read in progress — is linked, not copied.
A missing start or finish date is filled in, but a date you have is never
replaced, so a date you corrected in Shelf stays corrected. A read Shelf
lacks is added: a finished one as a finished read, the current one as the
read in progress while the book is Reading or Paused, and any other
unfinished one as a did-not-finish read with no stop date. Where
Hardcover knows only the month or the year a read ended, Shelf stores just
that, and it counts in that month or year in Stats. A finish date in the
future is left out: the read comes in without it. See
[Reading status vs. Hardcover](items.md#reading-status-vs-hardcover).

**Not synced:** a deleted book or read, on either side; your
[journal](journal.md); a read you add, edit or delete in a book's history
(the next push sends only the book's current finish date); a finish recorded
with **Record a finish**, at the time you record it; changes made with
Browse's bulk edit; and finish dates on **Export to Hardcover**.

The metadata token also acts as **one** person's own account: the lowest-id
server admin's, until they save a token of their own. That keeps an existing
install syncing after an upgrade. It never acts for anyone else — every other
reader has no Hardcover sync until they connect their account, and the
import and export blocks tell them so.

**Setup:** Hardcover → Settings → API → copy the token. A server admin pastes
the metadata token into the Hardcover card and chooses the sync schedule
(off, daily or weekly — one schedule for everyone). Each reader pastes their
own token on their Account page, presses **Test**, then **Save**. The
scheduled sync then visits every reader with a token, in every library they
belong to. If it fails for one reader, for example because Hardcover refuses the
token, Shelf tries again after about five minutes and then waits longer each
time, up to an hour. The other readers do not wait, and a new token is tried
within five minutes. **Import library** and **Export to Hardcover** are on the
Account page for owners and members, and on the Hardcover card in Settings for
owners. Both run on your own account, into the library you are looking at:
run the import once if you have history there. While the Hardcover feature is
off, nothing is pushed to Hardcover: no status, rating or finish date.

If you connect another Hardcover account while **Import library** runs, and
Shelf starts to use it (a push, an export, a second import or a sync), the
running import stops and says so. The books it already imported stay. Start
the import again.

An ISBN that arrives from Hardcover — or from an Open Library title search —
and fails its check digit is dropped rather than stored, with a line in the
server log naming it. The item is still added; it just arrives without an
ISBN, and you can type the right one into **Edit**.

If you chose no edition of a book on Hardcover, **Import library** takes the
first edition with an ISBN-13. If there is none, it takes the first one with a
valid ISBN-10 and stores the ISBN-13 for it. An ISBN-10 that fails its check
digit is passed over there, without a line in the log.

**Import library** looks for each book among your items by its Hardcover link,
then by ISBN, in any form it was stored in, then by title and the first author's
surname. The title is read
without a leading *The*, *A* or *An* and without its subtitle, and accents in it
do not matter: *Les Misérables* matches *Les Miserables*. If several of your
items fit, the one with exactly the same title comes first, then one with the
same accents. A title with no letter or digit, such as *???*, is never matched
by title, and neither is a book with no author.

By ISBN and by title, only a book, audiobook, ebook, comic or manga is taken for
the book. If several hold the same ISBN, a book comes first. A film, a CD or a
magazine with that ISBN or title stays as it is, and the book is added beside it.
An item that is linked to the Hardcover book is found whatever its type. **Add to
Wishlist** on Discover, the **Wishlist** buttons of a series and those of the coming
releases look by link and by ISBN in the same way.

If items with one title have authors with the same surname, the first name
decides: a *Dune* by B. Martin goes to that item and not to the one by A. Martin.
An initial fits a full name, so *A. Martin* and *Andrew Martin* are the same
author. If no first name fits, only an item that is not linked to Hardcover is
matched. A linked one belongs to the other author, and the book is added as a new
item. An item that is not linked comes before one that is.

Numbers after the title keep the volumes of a series apart, whether they are in
the title or in the item's subtitle field: *Saga: Volume 2* never matches *Saga:
Volume 1*, and *Saga: Vol. 1* does. A title that goes on with a volume number in
digits or roman numerals does not match the title alone either, so *Saga: Volume
2* is added beside *Saga*. Another number that only one of the two has, such as
a year or an edition (*Dune: 50th Anniversary Edition*), does not stop a match
with *Dune*, unless your items show that the title belongs to several books or the
item is linked to Hardcover already. When the titles have the same number and the
subtitle fields name two volumes, the books stay apart: *Saga: Part 1* with
*Volume 1* is not the one with *Volume 2*.

A number written as a word counts too when it stands beside a word such as
*Volume*, *Book* or *Part*, up to twelve: *Book One* and *Book Two* stay apart,
and *Book One* matches *Book 1*. This works in English, German, French, Italian,
Dutch, Polish and Russian, and for 第一巻, 上 and 下 in Japanese and Chinese. If
only one of the two titles has a number and it is such a word, the match is kept
as for a year: *The Eye of the World: Book One of The Wheel of Time* still
matches *The Eye of the World*.

The words of a subtitle keep two books apart as well: *The Lord of the Rings: The
Two Towers* never matches *The Lord of the Rings: The Fellowship of the Ring*. An
edition or a kind of book at the end, such as *A Novel* or *Deluxe Edition*, does
not count. If only one of the two has a subtitle, or one subtitle is part of the
other, the book matches an item that is not linked to Hardcover yet, unless your
items show that the title belongs to several books. A subtitle worded differently,
for example in a translation, adds a second item. So can a book that Hardcover
lists twice, once with its subtitle and once without, if both are in your
Hardcover library. To have only one item, remove one of the two on Hardcover and
[merge its item](items.md#duplicates-and-merging) into the other one in Shelf.

In a Chinese, Japanese or Korean title a colon starts a subtitle with or without a
space after it: *三体：第1巻* is the first volume of *三体*.

An import before these rules may have put two volumes or two books of a series into
one item. The next **Import library** that brings them adds each missing one as an
item of its own, or the import after it does, so import again if one is still
missing. The new item gets that book's reads from Hardcover. If several people in
the library use Hardcover, each of them runs the import for their own reads. The old
item keeps everything it was given, so check its details, rating and reading dates.

## Audiobookshelf

[audiobookshelf.org](https://www.audiobookshelf.org) — self-hosted
audiobook/podcast server.

**Adds:** sync of selected ABS libraries into Shelf as audiobook / eBook
items, each with its ASIN, cross-linking with physical copies (the item page shows both and
deep-links into ABS), periodic re-sync. Each reader can also
[import the books they finished there](#import-your-finished-books).

**Two kinds of key.** The server's token, set up here by a server admin, syncs
the catalogue and nothing personal. A reader's own key, on their Account page,
reads that reader's finished books and nothing else. Neither stands in for the
other.

**Setup of the sync:** in ABS, Settings → Users → your user → API Token. Enter
the ABS URL and token, **Test**, then choose which Audiobookshelf libraries to
include. Set an interval for automatic sync or run it by hand. Items removed
from ABS can be cleaned up from the same card.

**A new address needs the token again.** Shelf sends the saved token only to
the saved address. Leave the token field blank while the Audiobookshelf URL
stays the same. To test or save a different URL, enter the token too, or tick
**Remove saved token** and save the URL without one. Otherwise Shelf contacts
nothing and saves nothing. When Shelf refuses to save the card, the message is
directly above **Save**, and the card keeps what you typed, the token included.
Correct it and press **Save** again. After a save, **Sync Now** follows the
new state even if Settings did not load again: it is on when there is an address
and a token, and off when either is missing. A token that comes only from the `ABS_TOKEN`
environment variable does not block saving a new URL, and Shelf sends that
token to the new URL at the next sync. While the `ABS_URL` environment variable
is set, saving the card with that address and a blank token field keeps the URL
you saved before; your other changes on the card are saved. All of this is
about the server's token. A reader's own key is never replaced by `ABS_TOKEN`,
and after a change of address each reader enters their key again.

**Each Audiobookshelf library syncs into one Shelf
[library](libraries-and-sharing.md).** On a server with one Shelf library the
card looks as it always has, and everything goes there. On a server with
several, each checked Audiobookshelf library has a **Sync into** choice beside
it; pick the Shelf library it should fill and **Save Selection**. An Audiobookshelf
library you have not chosen for — including one added in ABS later — goes to
the first Shelf library created on the server. Its items are not copied into
the other Shelf libraries. **Sync Now** and the schedule do the same thing
whichever Shelf library you are looking at: every included Audiobookshelf
library goes to its own chosen Shelf library.

Changing an Audiobookshelf library's choice affects the next sync only. The
copies an earlier sync made in the old Shelf library stay there until you
move them, with the button below. Saving keeps the choice of an
Audiobookshelf library the list no longer shows, so its copies stay where
they are.

**Move Excluded or Remapped Items to Trash** saves the selection, then moves
to [Trash](items.md#trash) every Shelf item that came from an unchecked
Audiobookshelf library, and, on a server with several Shelf libraries, every
copy of an Audiobookshelf library held in a Shelf library other than the one
it now syncs into. It acts in every Shelf library on the server, and each
item goes to its own Shelf library's Trash. Audiobookshelf itself is not
touched, and nothing is lost: restore any of them from Trash. **A sync does
not bring them back on its own.** Re-checking the Audiobookshelf library and
syncing again skips every item that is in Trash, and the summary counts them
under **In Trash** — restore the ones you want first, then sync. To undo a
Cleanup, open Trash in each affected Shelf library, tick the rows you want
back and press **Restore selected**. Trash also holds items deleted by hand,
so use **Select all** only when every row shown should come back.

**If Shelf reaches ABS at a different address than your browser does, fill in
the Browser URL.** Shelf commonly talks to Audiobookshelf over a Docker network
or a LAN hostname — `http://audiobookshelf:80` — while you open it through a
reverse proxy at `https://audiobooks.example.com`. The **Listen on
Audiobookshelf** and **Read on Audiobookshelf** links, and the **Open in Audiobookshelf** link in an edition row, on an item page are built
from the URL you configured, so with only the internal address set they point
somewhere your browser cannot follow. The optional **Browser URL** field is used
for those links and nothing else — sync, library discovery and cleanup keep
using the Audiobookshelf URL above it. Leave it blank and the links behave
exactly as before.

**Repeat syncs are cheap and safe to run.** An item whose metadata has not
changed since the last sync is left alone, and the summary on the card counts
it under **Unchanged**, beside Added, Updated and Skipped. An audiobook or
eBook whose ISBN you had already catalogued by hand in the same format is
adopted and linked rather than added a second time, also when your item holds
the ISBN-10 or an ISBN with hyphens; a duplicate of the same
ISBN inside ABS is skipped with a reason. So is an item that changed format in
ABS, from audiobook to eBook for example, when another item already has its
ISBN or its barcode in the new format.

**A sync keeps the details ABS does not have.** A value ABS sends always wins:
correct a title or a narrator in ABS and the next sync brings it to Shelf, over
whatever Shelf had. A field ABS leaves empty is left as it is in Shelf, so a
description, publisher, year or ISBN you typed yourself stays. It also means
that clearing a field in ABS does not clear it in Shelf; clear it in both.

**Shelf keeps only the year of a publication date.** When ABS sends a full date,
such as `2016-12-13`, Shelf stores 2016. Text with no year Shelf can read, such
as `c. 2023`, counts as an empty field: the year in Shelf stays, and a new item
gets none.

**A sync downloads a cover only for an item that has none.** A cover you chose
is never replaced, and a cover you change in ABS does not arrive on its own. To
take the one from ABS, open the item in Shelf, press **Find cover** and then
**Remove cover**, and sync.

**If an Audiobookshelf library cannot be read, the others still sync.** The
server log names the library that failed and gives the reason (**Logs**, in the
account menu). The summary on the card shows **Errors** with a count, and a
line under it points to the log. An item that Shelf refused, such as one with
a value it cannot store, is counted there too and listed under the card's
details. Shelf tries a library that could not be read again at the next sync.
If no library can be read, the sync says it failed and changes nothing.

**A scheduled sync that fails tries again by itself.** It does not wait for
the next day or week. The first retry comes after about five minutes. If that
fails too, Shelf waits longer each time, up to an hour between tries. After you
save another address or token, it tries again within five minutes.
**Sync Now** does not wait.

**The sync records each item's ASIN** (Audible's product id) in its own
field, shown in the item page's Integration IDs panel and searchable in
Browse. The ASIN is never stored as an ISBN — an ASIN isn't one, and storing
it there broke the edit form and the duplicate checks — so an ABS item that
has only an ASIN syncs **without** an ISBN. A row that got an ASIN in its
ISBN field from an earlier sync is cleared on the next sync and counted
under **Updated**. An ASIN that is not ten letters or digits, or an ISBN that
fails its check digit, counts as no value, and gets a line in the server log
naming the item. One that is blank counts as missing and gets no line. An ASIN you set yourself, or one an Audible import stamped,
stays when ABS sends none.

**Series are stored as a name and a position.** ABS reports an item's series
as one string, "Discworld #3", and several series comma-joined. The sync keeps
the first series, stores "Discworld" as the series name and 3 as its position,
so the volumes group as one series. A series name with no number is kept as it
is, and a position you set by hand stays when ABS sends none.

**A synced book gets the [tags of the series](series.md#tags-for-a-whole-series) it
joins**, from Audiobookshelf, Komga, Kavita and a Hardcover import alike. A later sync of
the same series adds nothing, and a tag you removed from the book does not come back.
Books from Audiobookshelf, Komga and Kavita do not get the
[default location](series.md#default-location-for-a-series) of a series, because they
are files. A book from a Hardcover import can get it.

**The first sync after upgrading may count items as Updated.** Every ABS
item whose record has an ASIN gains it on that sync, which is a change. Later
syncs go back to counting them as **Unchanged**. ABS fills the ASIN from its
Audible metadata provider; a library matched another way has none, and the
sync changes nothing.

**Libation → Audiobookshelf → Shelf.** If you download your Audible library
with [Libation](https://github.com/rmcrackan/Libation) into a folder
Audiobookshelf serves, sync Audiobookshelf first, then import Libation's
[library export](import-and-export.md#audible). The import matches the
synced audiobooks by ASIN, or by title and author where the sync has not
recorded one yet, instead of adding each title a second time.

### Import your finished books

If you finish a book in Audiobookshelf, Shelf can add that to your reading
history. You connect your own Audiobookshelf account, look at what Shelf found,
and choose what to import. Any role can do it, viewers included. Nothing runs
on a schedule.

**Before you start.** A server admin must have set up the Audiobookshelf sync,
and the books must have come into Shelf through it. The import finds a book by
its link to Audiobookshelf. It does not match by title and adds no new items.
Podcasts are left out.

**Get an API key.** This needs Audiobookshelf 2.26 or newer. Only an
Audiobookshelf admin can make a key, so ask them if
that is not you. In ABS they open Settings → Users → **API Keys** and choose
your account in the **User** field. The key then reads your account, not
theirs. If it has an expiry date, you need a new key after that date. Do not
use the token that the Audiobookshelf web app uses for itself: it stops
working after an hour.

**Connect and import:**

1. Open your [Account page](users-and-roles.md#the-account-page) and find
   **Audiobookshelf**. The section shows once the server has an Audiobookshelf
   address.
2. Paste the key and press **Test**. It answers **Connected as** and a
   username. Check that it is yours, then press **Save**.
3. Press **Check for finished books**. Shelf lists what it found. Nothing is
   changed yet.
4. Untick what you do not want, and press **Import**.

When the import ends, Shelf says what it did. The list shows at most 500 books,
the newest first. If there are more, import these and check again. Books you may
already have come last: they are listed only when the others leave room.

**What each line means:**

| The line says | Ticked | Import does |
|---|---|---|
| **Adds a finished read.** | yes | adds a finished read to your history |
| **Finishes your current read** | yes | closes the read you have in progress as finished. It is not added a second time, and its start date and journal entries stay |
| **You may already have this one.** | no | adds another read. Your history has a finished read with no end date, or with only the month or year the book was finished in, or a read you did not finish that ended within a day. Tick it only if it was a different read |

Under the list, Shelf counts the books it left out:

- **Already imported** — this finish is in your history from an earlier import.
- **Already in your history** — you have a finished read that ended on that
  day, or one day before or after. So a second listen finished within a
  day of the first is left out. Add it by hand on the item page.
- **Not in Shelf** — no item you can see is linked to that Audiobookshelf book.
- **With no usable date** — Audiobookshelf gave no finish date that Shelf can
  use.

If you belong to several libraries, Shelf looks in all of them, and each line
names its library. A book that is in two of them goes to one only. A
[private item](users-and-roles.md#private-items) is found only in the library
you are looking at, and only if you are an owner or member there.

**Your status follows your latest read.** When the imported finish is the
latest, the book becomes **Read** with its dates, even if it was on Want to
read. The line shows the change before you import. When you have started the
book again since, it stays Reading and the finish goes into the history.

**The dates are only as good as the ones in Audiobookshelf:**

- **It keeps only the latest finish of each book.** If you listened twice
  before you imported, Shelf can add only the second. Starting a book again
  there removes its finish until you finish it again, so import before you
  start over. A read already in Shelf stays. If you finish the book again
  later, check again, and Shelf offers that as a new read.
- **Mark as finished gives the day you pressed it**, not the day you finished
  the book, and no start date.
- **A start date may be missing.** Shelf leaves it out when it belongs to an
  earlier listen or is not before the finish.

You can correct the dates or delete the read in the
[item's history](items.md#whats-on-the-page). If you delete an imported read,
the next check offers that book again.

**Nothing is sent out.** The import only reads from Audiobookshelf, and it does
not tell Hardcover. If you sync with Hardcover and the book has another status
there, the next sync may set Shelf's status back to that one. The finished
read stays in your history. To keep the status, change it on Hardcover too.

**Your key goes only to the address it was saved for.** If a server admin
changes the Audiobookshelf address, Shelf stops using your key and asks you to
enter it again. If your key or the address changes while an import runs, the
import stops. The books it already imported stay.

A scan that comes back thin tells you **on the card** which of five things
happened: no credential configured, a credential the provider rejected, a
provider that is rate-limiting you right now, a format Shelf has no metadata
source for, or a provider with no match. IGDB makes the same distinctions as
TMDb — a rejected Twitch credential says so rather than reading as a miss.
See [Troubleshooting](../troubleshooting.md#a-scan-added-only-a-title).

## Kavita

The ebooks of a [Kavita](https://www.kavitareader.com) server appear in Shelf by
themselves, are linked to your paper copies, and open in Kavita from their page.
Connect it under Settings → Integrations → **Kavita**; the steps and the limits
are on the [Kavita page](../kavita.md).

## IGDB (video games)

[IGDB](https://www.igdb.com) via Twitch developer credentials — free.

**Adds:** video-game metadata, cover art, platform and series on UPC scan;
title search for retro cartridges; and the title lookup a Photo Intake row
typed Video Game runs when you confirm it.

**Setup:** [dev.twitch.tv/console](https://dev.twitch.tv/console) → Register
Your Application (category "Application Integration", any redirect URL) →
copy Client ID and generate a Client Secret → paste both.

## TMDb (DVDs / Blu-rays)

[themoviedb.org](https://www.themoviedb.org) — free API key.

**Adds:** film metadata and posters from UPC scans, movie title search, and
the title lookup a Photo Intake row typed DVD runs when you confirm it. The
same key also serves TV series and season metadata: a season box's scan, the
TV series offered on a disc's choice card, and the **TV series** group and
**Seasons** list in title search. Nothing extra to set up.

**Setup:** TMDb account → Settings → API → request access → paste **either**
credential the API page shows: the 32-character **API Key (v3 auth)** or the
long **API Read Access Token (v4 auth)**. Shelf detects which one you pasted
and authenticates accordingly. Use **Test key** to confirm before saving — it
now probes TMDb exactly the way a real lookup does.

## ISBNdb (valuation)

[isbndb.com](https://isbndb.com) — paid.

**Adds:** list-price valuation per item and in bulk, the insurance report's
numbers, value-over-time stats, and nightly wishlist
[price alerts](wishlist-and-store-mode.md#price-alerts). See
[Stats & valuation](stats-and-valuation.md).

## Google Books (optional API key)

[Google Books](https://books.google.com) — free, and used with no key at all
by default. The key is optional in a way the credentials above are not:
nothing stops working without it.

**Adds:** nothing new. It authenticates the Google Books requests Shelf
already makes, which raises the request quota and makes those requests
answer reliably.

**Why you might want one.** Anonymous Google Books requests are rate-limited
per source IP address, and that budget is shared with everyone else calling
from the same address — your ISP's NAT pool, a VPN exit, a cloud host. Shelf
paces its own outbound calls, but it cannot see the neighbours it is sharing
the quota with, so an anonymous request can come back rate-limited on a
perfectly idle Shelf. A key gives you a quota of your own.

You will notice this only where Google Books is actually reached, which is
less often than it sounds. It is the **last** book source tried on an ISBN
scan — behind the national bibliographies (the Deutsche Nationalbibliothek for
978-3 ISBNs, the Servizio Bibliotecario Nazionale for Italian 978-88 and
979-12 ones, and the Biblioteca Nacional de España for Spain-issued 978-84
and 979-13 ISBNs), Open Library, and Hardcover — so it answers for the books the
others missed. It also backs
synopsis lookups and book cover search. If Open Library is answering your
scans, a key will change nothing you can see; if you regularly scan books
that come back thin, or you run bulk operations like the synopsis backfill or
a large Photo Intake, it is worth having.

**Setup:** the key comes from Google Cloud, not from a Google Books account.

1. Open the [Google Cloud console](https://console.cloud.google.com) and
   select a project, or create one — a personal project is fine and the Books
   API has no billing requirement.
2. Enable the **Books API** for that project
   ([direct link](https://console.cloud.google.com/apis/library/books.googleapis.com)).
3. Go to **APIs & Services → Credentials → Create credentials → API key** and
   copy the key it shows you.
4. Optional but recommended: **Edit API key → API restrictions → Restrict
   key → Books API**, so a leaked key can do nothing else.
5. Paste it into the Google Books card under Settings → Integrations and
   press **Test Key** before saving. A key with a stray character or a
   missing API restriction reports *"Google Books rejected the API key"*
   rather than failing quietly later.

Application restrictions (HTTP referrer, IP address) are a poor fit here —
Shelf calls the API from the server, not the browser, so a referrer
restriction will reject every request. Leave the key unrestricted by
application, or restrict by the IP address your server calls out from.

**How the key is handled.** It is stored encrypted, shown write-only (the
field renders blank once saved; leave it blank to keep the stored value), and
sent only in the `X-Goog-Api-Key` request header — never in a request URL,
which keeps it out of URLs that might be logged. Remove it at any time with
**Remove saved key**; Shelf falls straight back to anonymous requests.

## LibraryThing (English cover fallback)

[LibraryThing](https://www.librarything.com/developer) — a free API token,
non-commercial use only unless LibraryThing grants permission.

**Adds:** an English cover for a book whose own ISBN has no cover anywhere
Shelf looks. LibraryThing's thingISBN service lists the other ISBNs of the
same work; Shelf tries the English ones against Open Library and Google Books
and keeps the first verified cover. The catalogued ISBN, title, authors and
language are untouched, and the item page says the cover came from another
edition. It runs in **Retry Missing Covers** and adds up to five tiles to
**Find cover**; it never replaces a cover you already have. See
[Settings](settings.md#librarything-english-cover-fallback) for the limits.

## Vision providers (Photo Intake)

Anthropic, any OpenAI-compatible endpoint, or Ollama. See
[Photo Intake](photo-intake.md#setup).

## Notifications (ntfy / webhook)

Not an integration card, but the same idea: an ntfy topic or JSON webhook URL
that Shelf POSTs a digest or a message to. There are two kinds:

- **Your own URL**, on your
  [Account page](users-and-roles.md#the-account-page) → **Notifications**
  (owners and members). It gets the overdue reminders for the loans you
  made, the price-drop and release-radar digests and the new borrow requests
  of every library you own or are a member of, and the answer to each borrow
  request you made.
- **The server-wide URL**, under Settings → Library → Lending (server admin).
  It gets a library's price-drop and release-radar digests, its new borrow
  requests, and its overdue loans that no lender's own URL takes — but only
  for a library a server admin owns or is a member of.

Two of these are single messages, sent as they happen rather than in a daily
digest. **A new borrow request** goes to the library's owners' and members'
own URLs and, under the rule above, the server-wide URL. **The answer to a
request** (approved, with its due date, or declined, with the reply) goes to
the requester's own URL only, and **never to the server-wide URL**: it is
about one person, and the shared destination may be read by someone outside
the library. See [Lending → Request notifications](lending.md#request-notifications).

Each message is in the language of the person who gets it, and the server-wide
URL's are in the server's language. A webhook's body is always
`{title, message}`; only the text in it is translated. See
[Lending → The language of a message](lending.md#the-language-of-a-message).

Each library's digest is sent once to each URL, so two people who saved the
same URL get one message. On a server with more than one library, the title
names the library. Each overdue loan is in one digest at most; a loan with
no lender's URL in a library no server admin belongs to is in none. See
[Lending](lending.md#reminders),
[Price alerts](wishlist-and-store-mode.md#price-alerts) and
[Series](series.md#watching-for-new-volumes).

## Always-on sources (no key)

Open Library, Google Books (anonymous by default), Amazon cover images, UPC Item DB,
the Deutsche Nationalbibliothek for German ISBNs, the Bibliothèque nationale
de France for French ones, the Servizio Bibliotecario Nazionale for Italian
ones, the Biblioteka Narodowa for Polish ones, and the Biblioteca Nacional de
España (BNE) for Spain-issued 978-84 and 979-13 ISBNs.

BNE lookup uses its public SRU catalogue endpoint
([service information](https://www.bne.es/es/perfiles/bibliotecarios/suministro-registros/descarga-sru));
it is free and needs no credentials. BNE catalogue metadata is offered under
[CC0](https://www.bne.es/es/aviso-legal). These ISBN groups indicate publications
registered for Spain, not all books written in Spanish or all Spanish-language
editions worldwide. Shelf uses BNE for bibliographic metadata only; do not
expect covers, descriptions or series. Existing Hardcover enrichment and cover
lookup remain unchanged, and Hardcover matching remains ISBN-based. Shelf's
conservative one-second outbound pacing is its own policy, not a BNE-published
rate limit.

Apart from credentials you explicitly configure, lookups send only the ISBN
or UPC — never your account, collection or personal data. For a German book
with no series, Shelf asks the Deutsche Nationalbibliothek a second time, by the
title and author it gave (see [Series](series.md#where-a-scanned-books-series-comes-from)).
Requests to every provider are paced using
published limits or conservative Shelf defaults. UPC Item DB's free tier is
the tightest of them at six lookups a minute, so Shelf leaves ten seconds
between consecutive barcode lookups: scanning a stack of discs or games is
deliberately unhurried. One scan on its own never waits, and ISBNs are not
paced this way.

Some of these meter you per day rather than per second — UPC Item DB's free
tier allows 100 lookups a day, and keyless Google Books has a per-day project
quota. Once one is spent it rejects every request until it resets. Shelf does
not wait a daily limit out; it gives up at once, says on the scan card that a
source is rate-limiting you, and names the provider in the log — the card
names no provider, because a book lookup consults up to four and any subset
can be starved at once. See
[Troubleshooting](../troubleshooting.md#a-scan-comes-back-empty-and-the-log-says-a-provider-asked-for-a-long-wait).

## Supplying keys by environment instead

Every key except the vision providers can come from an environment variable
(`HARDCOVER_TOKEN`, `GOOGLE_BOOKS_API_KEY`, `ABS_URL`/`ABS_TOKEN`, `ISBNDB_API_KEY`, `TMDB_API_KEY`,
`IGDB_CLIENT_ID`/`IGDB_CLIENT_SECRET`, `LIBRARYTHING_TOKEN`), which overrides whatever is stored. The
secret field stays blank in Settings — Shelf never echoes a secret back — but
**Test key** still works against it, so you can confirm the key without pasting
a second copy in. For Audiobookshelf, that works only with the address in use.
`HARDCOVER_TOKEN` is the metadata token, so it also acts as
the lowest-id server admin's own account until they save one; it never
replaces a token a reader saved on their Account page. See
[Configuration](../configuration.md#credential-overrides).

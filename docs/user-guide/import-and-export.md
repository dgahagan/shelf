# Import & export

All under Settings → Data. Four mechanisms, each for a different job. The
imports and the portable archive are for the library's owners and act on the
library you are looking at; the database backup is for server admins and
covers every library on the server.

| | Best for | Covers included? | Credentials/users? |
|---|---|---|---|
| **CSV** | Spreadsheets, other apps, quick bulk entry | No (re-fetched) | No |
| **Reading tracker & catalogue app import** (Goodreads, StoryGraph, LibraryThing, Libib, Audible via audible-cli or Libation) | Migrating a reading history, another catalogue or an Audible library | No (re-fetched) | No |
| **Portable archive** | Moving Shelf to a new server, giving someone your library | **Yes** | No |
| **Database backup** | Disaster recovery of *this* instance | No | Yes (hashed/encrypted) |

**All three exports carry [Trash](items.md#trash).** The database backup,
the CSV export and the portable archive each include the items you have
deleted, marked as deleted. Importing an archive puts them back in Trash, and
so does a CSV, except where a deleted row matches an item you have.
**An import never moves a live item to Trash** — see
[What an import does with Trash](#what-an-import-does-with-trash).

## CSV export

**Import / Export → Export CSV** writes one row per item:

`title, authors, isbn, media_type, platform, disc_format, digitization,
digitization_note, publisher, publish_year, page_count, piece_count, language,
series_name, series_position, location, source, estimated_value, manual_value, owned,
wishlisted, deleted, tags`

It has no column for the [contents of a magazine](periodicals.md#contents-of-an-issue);
the portable archive carries those.

`location` is the location's full path, such as `Office / Shelf 2`.
`language` is the stored code, such as `ja` or `zh-Hant`.
`disc_format` is a film's [disc format](items.md#disc-formats): `dvd`, `bluray`,
`uhd`, or several joined by commas, such as `bluray,uhd`. It is empty when none
is recorded.
`piece_count` is the number of [pieces of a jigsaw puzzle](items.md#jigsaw-puzzles).
Its brand is in `publisher`.
`digitization` is a disc's or tape's [digitization state](items.md#digitization):
`done`, `verified` (Digitized and checked) or `skipped`. It is empty for an item
that is not digitized. `digitization_note` is its note.

`owned` and `wishlisted` are each `1` or `0`, so the file records all three
states: owned (`1`, `0`), on your wishlist (`0`, `1`) and neither (`0`, `0`).
Re-importing the file into an empty library brings all three back.

`tags` holds the item's tags, separated by `; `.

**Some text cells start with an extra `'`.** A spreadsheet can run a cell that
starts with `=`, `+`, `-`, `@`, a tab or a carriage return as a formula. Shelf
puts a `'` in front of such a cell, so the title `=Equals` is written as
`'=Equals`. A plain number, such as `-1`, is not changed. Importing the file
into Shelf removes the `'` again. If another program reads the file, it may
show the `'`.

The CSV carries no reading state: no status, dates or rating. Use the
[portable archive](#portable-archive) to move those.

`deleted` is `1` for an item in [Trash](items.md#trash) and `0` for
everything else. **The export includes the items in Trash**, marked only by
that column — so if you feed the file to a spreadsheet or another tracker,
filter on `deleted = 0` first. A viewer's export leaves them out (every
`deleted` cell is `0`), because a viewer cannot see Trash anywhere else
either. A CSV carries no copies, so a copy you removed on its own, or one that
[has left](items.md#when-a-copy-leaves), is not in the file at all.

**The export does not record which items are
[private](users-and-roles.md#private-items).** An owner's or member's export
includes the private items, with no column to mark them, so re-importing the
file brings them back visible to everyone. A viewer's export leaves them out,
because a viewer cannot see them anywhere else either.

## CSV import

Upload a CSV — or a tab- or semicolon-separated file (`.tsv`, `.txt`);
Shelf tells them apart from the header row. Headers are matched case-insensitively (spaces →
underscores), so Shelf's own export round-trips, and any file with at least a
`title` column imports. The file must be UTF-8: a file in another encoding is
refused whole, with a message saying how to re-save it, rather than imported
with garbled titles. A file that cannot be read as CSV is refused whole too,
and imports nothing. The usual cause is a quotation mark that is never closed.
Rows that already exist are skipped, or refreshed — see
**Duplicate mode** below — and either way reported.

A row is matched against your library by `isbn` + `media_type` when it has an
ISBN, and by title + author + media type when it doesn't — so games, DVDs and
ISBN-less books are recognised as duplicates too, and re-importing your own
export adds nothing. Matching a title or author ignores the case of the letters
A–Z only: `Dune` and `dune` match, but `Été` and `été` do not. A row without an
ISBN is only ever matched against other items that also lack one: it will not be
folded into an edition you own that *does* have an ISBN, because those are
different copies. A row from an Audible export matches on its ASIN first — see [Audible](#audible).

**Items that share a title, author and type are told apart by their details.**
One row and one item with the same three are a match, whatever else they say, so
a corrected year still lands. When there are more, Shelf looks at the whole file
first and compares each row with each item: year, publisher, page count,
narrator, length and subtitle. The pair that agrees best goes first. When two
agree equally well, ownership, location, language, series, series number and
value decide. Two different platforms, disc formats, barcodes or ASINs are never
the same item then. A row that fits none of them, when every one of them has its
own row, is a new item. A row that could be one of several is left out and named:
see [Rows not imported](#rows-not-imported).

**A row whose ISBN is not valid** is also matched by title, author and media
type. It can match an item with no ISBN, or an item that holds the same invalid
text, as some items saved by older versions of Shelf do. The one with the same
text is preferred. If you renamed the item after the export, the row no longer
matches it and is added as a new item. Within one file, two live rows with the
same title, author and type are two books when their invalid ISBNs differ, or
when only one row has one. Each gets an item of its own. See
[An ISBN that is not valid](#an-isbn-that-is-not-valid).

**ISBN form doesn't matter.** `0441172717`, `9780441172719` and
`978-0-441-17271-9` are the same book, so a file carrying any of them matches
the copy you already own — whichever form Shelf stored it under.

**Everything the export writes, the import reads** — except `source`, which
records where an item came from and is always set to the import itself. A
library rebuilt from its own export gets its platforms, disc formats,
digitization states and notes, languages, series numbers, locations and values
back, and two releases with the same title come back as two items.

**The export's extra `'` is removed.** In Shelf's own format, a cell that
starts with `'` and then `=`, `+`, `-`, `@`, a tab or a carriage return loses
one `'`. This applies to a file you write by hand too: to keep a title that
really starts with `'=`, type `''=`. Files from the reading trackers and
catalogue apps below are read as they are.

- **`series_position`** — the series number as you want it shown, such as
  `3`, `3.5`, `3.10`, `44a` or `3.6-8`. It must start with a number, and it
  is kept as typed: `3.10` stays `3.10`. The export writes it the same way,
  so it round-trips. Headers named `series_number`, `Series #` or
  `series_index` (Calibre's name) are read as this column too.
- **`manual_value`** and **`estimated_value`** — a price. A currency symbol
  and a three-letter code are allowed (`$12.50`, `12.50 USD`); anything else
  in the cell is not.
- **`language`** — a code from the book-language list on the item edit
  page, with its script where it has one (`ja`, `zh-Hant`), or an English
  name from that list (`Japanese`, `Catalan`, `Chinese (Traditional)`), in
  any case. A regional code or a three-letter library code is shortened to
  two letters: `ja-JP` and `jpn` both become `ja`, and `zh-TW` becomes plain
  `zh`. A value Shelf does not recognise is stored in lower case, as typed.
- **`platform`** — one of your game platforms.
- **`disc_format`** — `dvd`, `bluray` or `uhd`. `Blu-ray`, `Blu ray`, `BD`,
  `4K`, `Ultra HD`, `4K UHD` and `4K Ultra HD` work too, in any case. `4K
  Blu-ray` means the 4K disc alone. For a combo pack, separate the formats with
  a comma, a semicolon, `+` or `/`, as in `Blu-ray + DVD`.

  **Two releases of one film can look the same in a CSV**, because the file has
  no barcode column. When two items share a title, director and type, an
  **Update** leaves both their disc formats alone. Shelf's own CSV brings both
  releases back into an empty library. In a CSV from anywhere else, a second row
  with the same title, director and type, and no ISBN, is the same film listed
  twice, and is [left out](#rows-not-imported).
- **`piece_count`** — a whole number from 1 to 100,000. The forms a
  spreadsheet writes, `1,000` and `1000.0`, are read too. When two items share a
  title, creator and type, an **Update** leaves the piece count of both alone, as
  it does the disc format.
- **`digitization`** — `done`, `verified` or `skipped`, in any case. For an
  item that is not digitized, leave the cell empty.
- **`digitization_note`** — free text, up to 500 characters.

  In **Update** mode, each of these two columns applies on its own: a row with
  a state and an empty note changes the state and keeps the note you have. When
  two items share a title, artist or director, and type, an **Update** leaves
  the state and the note of both alone, as it does the disc format.
- **`location`** — matched against your locations' full paths. Matching
  ignores the case of the letters A–Z only: `Office` and `office` are the
  same location, but `Straße` and `Strasse` are two. A name that matches nothing **creates a new top-level location**,
  and the summary lists it under **Created locations**. A cell containing
  ` / ` that matches nothing is a row error: Shelf does not build a nested
  location from a CSV, so create it under Settings → Locations first.
  A location on an item you do not own is saved on the item, but adds no
  [copy](items.md#an-item-with-no-copy-recorded).

A cell in one of these columns that Shelf cannot read — `vol. 3` as a series
number, `£5 (2 for 1)` as a value, a negative value, an unknown platform —
is a **row error**. That row is not imported, and nothing it named is
created; the rest of the file still imports. `disc_format`, `piece_count`,
`digitization` and `digitization_note` are the exceptions: the row imports without the value (see
**Not imported** below).

**An empty cell leaves a field alone.** For these columns an empty cell and a
missing column mean the same thing, so a CSV cannot clear a location, a
language, a series number, a disc format or a value. Use the item edit page for
that. Nor can it clear a digitization state or note: do that on the item page. A
file written before these columns existed imports exactly as it did.

**Tags.** Import is **additive**: a `tags` cell adds tags, and never removes
one the item already has. A file with no `tags` column and a row with an
empty `tags` cell are the same thing — both leave existing tags alone, so
there is no way for a CSV row to clear an item's tags. A row that puts a book in a
series also gives it the [tags of that series](series.md#tags-for-a-whole-series).
If the row names no location, the book can also get the
[default location](series.md#default-location-for-a-series) of that series.
The file has no place for the tags or the default location of a series themselves; the portable archive
carries those.

**A row whose `media_type` is `kids_book`** — an export from Shelf 0.42.x or
earlier — imports as a `book` **and gains the `Kids` tag**, matching what the
upgrade did to rows already in your library. It also matches an existing
`book` with the same ISBN rather than adding a second row.

**Owned and wishlist columns.** A row's `owned` and `wishlisted` values
(`1`/`0`, `true`/`false` or `yes`/`no`) are applied as given, in this order:

1. An owned row is never put on the wishlist — `owned=1, wishlisted=1`
   imports as owned, without an error.
2. Otherwise the row's own `wishlisted` value decides.
3. With no `wishlisted` value, the **Import "to read" books as wishlist**
   option decides (see Options).

A file with no `owned` column is treated as an export from an earlier Shelf,
where `wishlisted=1` meant *not owned*: those rows arrive on the wishlist and
not owned, and every other new row arrives owned.

**Duplicate mode** — what happens to a row that matches something you own:

- **Skip** (the default) — the row is counted as skipped and nothing changes.
- **Update** — the matched item's metadata is refreshed from the row. So you can
  export your library, correct it in a spreadsheet and import it again. A new
  **title** needs a row with an ISBN: a row without one is matched by its title, so
  there only the case of the letters A–Z can change. Owned
  and wishlist state change only where the file has a value for them: a
  file without an `owned` or `wishlisted` column leaves that part of every
  matched item as it was. A non-empty `location` **moves the item's primary
  copy** there; any other copies stay where they are. If the item has no copy,
  it gets one there only when you own it. The row's own `owned` value is applied
  first. When that value turns an item you did not own into one you own, and one of
  its copies is at that location already, that copy becomes the primary one and no
  copy moves. `estimated_value` is
  **never** overwritten on an existing item — the valuation report owns it —
  so it is restored only on items the import creates.

Those are the only two. Any other value is refused outright: the whole file is
rejected with an error, before it is read, and nothing is written.

In either mode, a row marked deleted that matches an item changes nothing — see
**The `deleted` column** below.

**A row that matches an item in Trash restores it** — it comes back as it
was, is counted as restored in the summary, and then Skip or Update applies to
it like any other match. Re-importing a file never adds a second copy of
something you deleted. The one exception is a row whose own `deleted` cell is
`1`: that item is left in Trash — see
[What an import does with Trash](#what-an-import-does-with-trash).

**The `deleted` column.** A row with `deleted` set to `1` (`true` and `yes`
work too) that matches nothing is added straight to Trash, and counted as
"To Trash" in the summary. One that matches any item, live or in Trash, is
skipped in both modes, even when its `location` does not exist. A blank cell,
`0`, any value Shelf does not know, or a file with no `deleted` column at all
means the row is live — so every CSV written before Shelf had this column
imports exactly as it did, with every row live.

**Deleted rows are read last**, after every live row, wherever they stand in
the file. Row numbers are still the file's own, so the error list may give them
out of order.

Options:

- **Fetch covers after import** — look each ISBN up in the background and
  fill in covers, publishers, descriptions. Only book-ish
  media types are enriched: discs and games are left alone, because a
  title-only lookup for one can match a novel of the same name.
- **Import "to read" books as wishlist** — a row with a to-read status that
  is not owned goes on the wishlist. With the option off, it arrives neither
  owned nor wishlisted. It never changes whether a row is owned.

Errors are reported per row (missing title, over-long fields, a media type
Shelf doesn't know, a series number, value or location Shelf cannot read); the
rest of the file still imports. An ISBN-10 in the file stores both forms.

**A row that fails leaves nothing behind.** Each row imports whole or not
at all. When a row fails, Shelf undoes everything that row did: it adds no
item, restores nothing from Trash, adds no tag and creates no location. The
summary counts the row once, as an error, and the rest of the file still
imports. A corrected copy of the row later in the same file imports as
usual.

**Not imported.** Under the counts, the summary lists every column that held
data in at least one row and that Shelf did not import — a review,
a price column Shelf has no place for. A column that was blank in every row
is not listed. Re-importing Shelf's own export lists only `source`.

In Shelf's own format, a full date in the year column (`2013-07-08`) gives its
year.

A page count, piece count or year that Shelf cannot read, such as `unknown` or
`c. 2023`, is listed here too, marked *not a number Shelf can read*. It is
not a row error: the row still imports without that value, and in
**Update** mode the item keeps the value it already has. A blank cell or
`0` means the file has no value, and is not listed. LibraryThing and Libib
files are read differently — see their sections below.

A `disc_format` cell that Shelf cannot read in full, such as `VHS` or
`dvd, vhs`, works the same way. It is listed as *not a disc format Shelf
knows*, the row imports without it, and in **Update** mode the item keeps the
format it has.

So does a `digitization` cell with any other word, listed as *not a
digitization state Shelf knows*, and a `digitization_note` that is too long,
listed as *longer than 500 characters*. Shelf does not shorten the note. If only
one of the two cells is refused, the other still imports.

**When a year is kept.** A row that is matched because its details agree updates
the whole item, its year included. In one case Shelf is less sure: your library
has one item with the title, and another is in Trash. An **Update** from a CSV
then never replaces a year the item already has. An item with no year is still
given the row's.

### Rows not imported

An import leaves a row out when it cannot tell which item the row means, or when
the row says nothing new. A row that is left out changes nothing, in Skip and in Update, and is listed with its title and the
reason. A CSV import lists them under **Rows not imported**, with the row number,
and counts them as skipped. An archive lists them under **Items not imported**,
in the preview and again in the report. Each list shows the first 20, and the
number beside the heading is the total.

| Reason | What it means | What you can do |
|---|---|---|
| the same item as another row | The file lists it twice: one ISBN, barcode or ASIN in two rows, one title twice in a file that Shelf did not write, or two archive records of one book: the same ISBN, or an ISBN and a barcode that are on one item | Nothing, or give the rows different ISBNs if they are two books |
| it could be one of several items with this title | More than one item has the title, and the row's details do not say which it is, or fit none of them | Add a detail to the row, such as the year or publisher of the right item, or make the change by hand |
| marked deleted, and you have an item with this title | The row was in Trash when the file was made, and the item with that title is live here | Nothing: an import never moves a live item to Trash |

Shelf's own CSV, an archive and an Audible file list every item once, so there a
repeated title is a second item. Other files, such as a Goodreads export, can list
one book twice, so there it is one book.

### An ISBN that is not valid

An ISBN whose check digit doesn't add up does not stop its row. The row imports
without the ISBN, and the summary lists it under **Imported without an ISBN,
because the one in the file is not valid:** with the number of such rows. Each
line gives the row number, the title and the text from the file. The first 20
rows are listed. To add the right ISBN, open the item and use **Edit**.

A row is not listed when nothing was lost: it was skipped, or the item it
matched already holds the same text. A CSV import never changes the ISBN of an
item you already have.

In a file from a reading tracker or catalogue app, text that does not have the
length of an ISBN, such as StoryGraph's own book ids, is ignored and not listed.

## Reading trackers and catalogue apps

Export from Goodreads (My Books → Import and export), StoryGraph (Manage
account → Export), LibraryThing, Libib or your Audible library (see
[Audible](#audible) below), and upload the file **as-is** to
the same import card. The format is auto-detected from the headers, and the
summary names the format it detected.

**Goodreads and StoryGraph.** Shelf maps:

- shelves / statuses → want-to-read, reading, read (+ dates), and
  StoryGraph's `did-not-finish` → did not finish (its Last Date Read is not
  kept as a finish date). Goodreads maps only its
  read, currently-reading and to-read shelves. Any other status imports with
  no status — including a StoryGraph `paused`, which no sample export has
  confirmed yet. A finish date that does not exist or is in the future is
  left out, and the rest of the row still imports. The summary then says how many
  rows that were, and names the first 20 with the reason. This holds for LibraryThing and Libib too
- owned copies (Goodreads) / "Owned?" (StoryGraph) → owned or not owned
- to-read + not owned → wishlist, with the option above on
- everything else not owned — a book you read or are reading but don't own
  → neither: it keeps its status and dates, stays out of the Owned and
  Wishlist filters, and isn't valued

- ISBN / title / author → lookup and covers
- your star rating — see [Ratings](#ratings) below

The statuses, dates and ratings an import brings in are **yours** — the
person who runs it. Each member's reading state is their own, so another
member's status or rating on the same book is left alone. An import run while
you [read as a reader](users-and-roles.md#reading-as) gives them to that
reader instead.

**An imported status goes into the item's history too.** A read status
becomes a finished read, with the file's start and finish dates, or with no
dates when the file has none. A reading or paused status becomes a read in
progress, and a did-not-finish status a did-not-finish read. Want to read
makes no read. Importing the same file again adds no second read. See
[Items → Status](items.md#whats-on-the-page) for the history.

**LibraryThing** — the tab-separated export or the spreadsheet (CSV) export:

- title, authors (primary, then secondary and other authors — LibraryThing's
  `Last, First` form is turned round to `First Last`), ISBN, year,
  page count, series and position (`Discworld (3)`), and media (books,
  e-books, audiobooks, DVD/Blu-ray, CD, vinyl)
- the year is the first four-digit year in the cell, and the page count is
  the cell's digits, so `c. 2023` reads as 2023 and `412 pages` as 412.
  Full-width digits (`４１２`) read the same way. A cell with no digits is
  left empty and is not listed under **Not imported**.
- collections decide state:

  | LibraryThing collection | In Shelf |
  |---|---|
  | Your library, or no built-in collection | owned |
  | Wishlist | not owned, on the wishlist |
  | Read but unowned | not owned, read |
  | Currently reading | owned, reading |
  | To read | owned, want to read |

  A date read with no status collection means read, also when the date is in
  the future and is left out. **Every other
  collection becomes a tag**, alongside the row's own tags.
- **Date acquired, From where, Purchase price and Condition** land on the
  new item's physical copy — only when the import **creates** the item, and
  only for an owned one. A price or date Shelf cannot read is left off the
  copy, and the rest of the row still imports. An item you already have keeps
  its copies untouched: it may have several, and a row cannot say which one it
  means, so these columns are listed under **Not imported** instead.
- the copy count and LibraryThing barcodes are not imported.
- your rating — see [Ratings](#ratings) below.

**Libib:**

- books, films (as DVD), music (as CD) and video games. **An item type Shelf
  does not recognise is a row error** naming the type, never filed as a book.
- books match on ISBN; films, music and games match on their UPC or EAN, so
  re-importing the file skips or updates them rather than adding them twice.
  A 12-digit UPC in the file matches a disc you scanned as a 13-digit EAN.
- creators → authors, group → series, plus publisher, year, pages (books
  only), status (Completed → read, In progress → reading, Abandoned → did
  not finish, with no finish date; Not begun imports with no status) and tags.
  The year and pages are read the same way as LibraryThing's.
- every row is owned — Libib catalogues what you have.
- a game's platform is not imported; it is listed under **Not imported**.

**LibraryThing and Libib are labelled beta** on the import card. Both were
built from each app's documented export format, not from real exports. If a
row imports wrongly, the card links to
[open an issue](https://github.com/dgahagan/shelf/issues/new/choose) —
include your file's header row.

In **Update** mode a reading-tracker or catalogue-app file — Goodreads,
StoryGraph, LibraryThing, Libib or Audible — always sets owned and wishlist
state on the items it matches. It never changes a title: these apps often add the
series or the edition to it.

### Ratings

Goodreads, StoryGraph and LibraryThing exports carry your star rating out of
five, and Shelf imports it as your own half-star rating:

| Format | Column | Scale |
|---|---|---|
| Goodreads | `My Rating` | whole stars, 0–5 |
| StoryGraph | `Star Rating` | 0–5, in quarter stars |
| LibraryThing | `Rating` | 0–5, in half stars |

- `0` or an empty cell means unrated, and imports no rating.
- A whole or half star comes across exactly. Anything else is rounded to
  the nearest half star, and a quarter rounds up: a StoryGraph 4.25 becomes
  4½ and 4.75 becomes 5.
- A value above 5, or one that is not a plain number (`4 stars`), is
  dropped. Only the rating is dropped; the rest of the row imports.
- **A rating only fills in.** A new book takes the file's rating. On a book
  you already have, **Skip** leaves it alone, rating included, and
  **Update** uses the file's rating only where you have not rated the book
  yourself. A rating you gave in Shelf is never overwritten by one of these
  imports. The [portable archive](#portable-archive) is the exception: it
  is Shelf's own record of you, and replaces it.

A rating column in a Libib or Audible file, or in a plain CSV, is not
imported, and the summary lists it under **Not imported**.
Ratings from [Hardcover](integrations.md#hardcover) come in through its pull,
with the same fill-only rule. Hardcover is the one source a rating also goes
out to: Shelf sends your rating to a linked book on your Hardcover account.

### Audible

Shelf never signs in to Audible. Export your
library with one of two free tools, then upload the file:

- **audible-cli**: `audible library export` writes a tab-separated file;
  add `--format csv` for a comma-separated one. Both work.
- **Libation**: export your library to **CSV**. Libation writes the list
  separator of the computer it runs on, so a file from a German or Italian
  computer is separated by semicolons. That works too.

What is imported:

- every row becomes an **audiobook**, with title, subtitle, authors,
  narrators, length, description, the year it was published, the **first**
  series and its position, and the title's **ASIN** (Audible's product id).
  A series position that is not a plain number, such as `1-3`, is left
  empty rather than guessed.
- finished titles are marked read. An audible-cli title you are partway
  through is marked reading.
- audible-cli's cover link is fetched as the cover when **Fetch covers** is
  ticked. Libation exports no cover link, so with **Fetch covers** ticked its
  rows (and any audible-cli row without a link) get their cover from the
  Audible catalogue by ASIN instead, through
  [Audnexus](https://github.com/laxamentumtech/audnexus). This runs in the
  background at about one lookup per second, so a thousand books take
  roughly 20–30 minutes. A title your
  [Audible marketplace](../configuration.md#library) does not sell stays
  without a cover rather than taking a print edition's cover.
- Libation titles marked **Audible Plus** or **absent from last scan** are
  listening history, not something you own: they import as not owned and
  never go on the wishlist.
- **Podcasts are refused row by row.** A Libation row that is not a book is
  a row error naming its content type; the rest of the file imports.

Not imported, and listed under **Not imported**: language, purchase and
added dates, ratings, categories and genres, and Libation's own tags and
cover ids.

**Re-importing matches on the ASIN**, so the same file twice adds nothing
the second time. An audiobook you already have with no ASIN — one synced
from [Audiobookshelf](integrations.md#audiobookshelf), say — matches on
title and author instead, and **gains the ASIN** even in Skip mode; the
summary says how many were matched that way. If you have several editions of one
title, each row goes to the one whose year, narrator and length agree, and a row
that could be more than one is [left out and named](#rows-not-imported). A print book never matches an
audiobook. After the import, the print edition's page shows **Also
available as: Audiobook** for each title that matches one.

In **Update** mode an Audible file fills narrator, length, description,
subtitle and ASIN only where the item has none, and never overwrites what is
there.

### Cleaning up a wishlist after a Goodreads import

Earlier versions of Shelf put every book a Goodreads or StoryGraph export
listed as not owned on the wishlist, including the ones you had already read.
To take the read ones off in one go:

1. **Browse → Owned: Wishlist**.
2. **Status: Finished**.
3. **Select**, then **Select All**. On a phone or in a narrow window, press
   **Actions**.
4. **Wishlist… → Remove from wishlist → Apply**.

**Select All** picks the items loaded on the page, so on a long list repeat
steps 3–4 until the filter is empty. The books stay in your catalogue with
their reading history, now neither owned nor wishlisted. Nothing does this
automatically: a book you read and then want to buy belongs on the wishlist,
so the choice is yours.

Reviews are **not** imported, and the summary lists them under **Not
imported**. Ratings are — see [Ratings](#ratings).

## Portable archive

**Portable archive → Export** produces a zip of your items, tags, locations,
series, your reads and [journal entries](journal.md), loans, what you borrowed, **your physical copies**, including those that have left, the
[contents of magazines](periodicals.md#contents-of-an-issue), **which items are
on your wishlist**, **which items are private** and **the cover images**. No users, passwords, API
credentials, [API tokens](../homelab-integration.md), settings or certificates — so it's safe to hand to someone else
or keep in a shared drive.

**The reading state in an archive is one person's: yours.** Reading status,
start and finish dates, rating, reads and journal entries are each member's own, and
the archive carries only those of the person who exports it. Importing it
gives that state to the person who imports it. While you
[read as a reader](users-and-roles.md#reading-as), that person is the reader:
an export carries the reader's reading and none of yours, and an import gives
the archive's to the reader. The import preview then says *You are reading as
someone else: the reads in this archive will be added to the reading history
of* the reader, and a preview made for one person cannot be imported as
another: Shelf says *This plan was previewed for a different person. Preview
it again.* An archive never carries a reader itself. On an item you already have,
the archive's status, dates and rating **replace** yours wherever the archive
has a value, as every other field does; where it has none, yours stays. That
differs from the reading-tracker imports above, which only fill in a missing
rating: the archive is Shelf's own record of you, not another app's. A rating
outside ½ to 5 stars means the file was damaged, so that item is refused and
named in the import's errors. Your Hardcover links are not in the archive: a
link belongs to one Hardcover account, and the archive cannot say which. An
import keeps the links you already have, and your next push or export to
Hardcover links the other books again. Loans travel without their lender,
so after an import their overdue reminders go to the server-wide
notification URL, and only while a server admin owns or is a member of the
library you imported into. Moving everyone's reading state at once takes a
[database backup](../upgrading-and-backups.md#2-database-backup-from-settings),
which carries every member's.

**Your reads travel with the items the import creates.** The archive
carries every read of yours, each with its dates and whether you finished
it, stopped, or are still reading — Trash's items included. An item the
import creates gets exactly the archive's reads. Where they disagree with
the item's status, the status wins: the latest read is made to match the
status and its dates. An item you already have, or one the import restores
from Trash, keeps its own reads and gets none of the archive's; a status
the archive changes on it is recorded like any other status change. An
archive from a Shelf without re-reads carries a reading log instead, and
each entry in it imports as a finished read. A finish date in the future is
left out, of an item and of a read, and the import's errors name the item by its title. A Shelf from before re-reads
ignores the reads in a newer archive: its items and statuses import, with
no read history. A read marked **Together** keeps its mark. An archive from an
older Shelf has no such marks, and an older Shelf ignores them. Your choice to
[count books read together](stats-and-valuation.md#books-read-together) is not
in the archive. In the preview, **reads** is a part you can uncheck, and
the import's report counts the reads it left out.

**An item that cannot be imported is named before you import.** The preview counts
these items and says why each one is refused, for the first 20, and then how many more
there are. The rest of the archive is imported without them, and the report names them again.
If a field holds something Shelf cannot read, such as a list instead of a page count, the
reason names the field. A page count or a series number that is not a number does not
cost the item: it is left out, and the report says so.

**Your journal entries travel inside your reads.** Each read in the archive
carries your [journal entries](journal.md) on it — yours only, never another
member's — whether the Reading journal feature is on or off. An item the
import creates gets them with its reads; an item you already have keeps its
own reads and entries. Unchecking **reads** leaves the entries out with them.
An entry the import refuses (a text over the length limit, or one with
neither progress nor text) is one error in the report; its read and your
other entries still import. A Shelf from before the journal ignores the
entries and imports the reads without them.

**Borrowers travel as plain names.** The archive carries each borrower's name
and nothing that links a borrower to a Shelf account, and it carries no
[borrow requests](lending.md#borrow-requests). An imported borrower name
matches a borrower you already have only when that borrower is linked to no
account. When the only borrower with that name is linked to an account (one
marked **Shelf account**), the import creates a new, unlinked borrower with a
number, such as `Sam (2)`, and the archive's loans go to it. So an imported
loan never appears on anyone's [Borrowing page](lending.md#the-borrowing-page).
The preview counts such a borrower as new.

**What you borrowed travels too.** Each
[loan from somebody else](lending.md#what-you-borrowed), open or returned, comes with its
item if the import creates that item. An item you already have keeps its own loans. The
archive does not say who recorded a loan, so its reminders go to the server-wide URL. In
the preview, **loans** counts what was lent and what was borrowed together. A Shelf before
0.191.0 leaves the borrowed ones out of its archive, and ignores them in one it imports.

**Private items stay private.** The archive records which items are
[private](users-and-roles.md#private-items), and a new item it brings in keeps
that setting. In **Update** mode, an item you already have becomes private
when the archive marks it private, and **an import never makes a private item
visible**: an archive that shows it to everyone leaves your setting alone. An archive from
an earlier Shelf does not record the setting, so its items arrive visible to
everyone.

**Disc formats go to the right release.** On an item you already have, the
archive's [disc format](items.md#disc-formats) replaces yours when both have
the same ISBN or barcode. When the two were matched by title and director, it
is used only if your item has no format and you have no other item with that
title and director, in Trash or out of it: a DVD and a Blu-ray of one film
share both. If the two have different barcodes, they are different releases.
Whenever your film keeps its format over a different one in the archive, it
does not take the archive's barcode either. Its other details still update.
An archive with no format for a film leaves yours alone.

**A digitization state and its note travel together.** On an item you already
have, the archive's [digitization](items.md#digitization) state and note replace
yours when both items have the same ISBN or barcode. The two are replaced as a
pair: if the archive has a state and no note, your note is cleared. When the two
items were matched by title and artist or director, the pair is used only if
your item has neither a state nor a note, you have no other item with that title
and artist or director, in Trash or out of it, and the barcodes and disc formats
do not show two different releases. When your item does not take the pair, it
does not take the archive's barcode either. Its other details still update. An
archive with neither a state nor a note for an item leaves yours alone.

**Player limits stay in order.** If the archive's player limits would leave an
item you already have with a minimum above its maximum, the item keeps its own
limits. Its other details still update.

**Locations arrive as a tree.** The archive carries each location's own name,
its parent and its order, so `Living Room / Bookcase / Shelf 1` arrives as
three nested [locations](locations.md). A location you already have, matched
on its full path, is used as it is. An archive from an earlier Shelf has no
tree: each full path becomes one top-level location.

**Print your location labels again after a move.** A
[location label](locations.md#print-a-label-for-a-location) opens a location by
its number, and the archive does not carry the numbers. Every location the
import creates gets a new one, so a label you printed before can open another
place or none. The archive does not carry the **Public address** either.

**Game platforms.** The archive carries the custom game platforms its games
use. When a game's platform is one the receiving server does not have, a
server admin's import adds it. For an owner who is not a server admin, those
games are skipped and the preview names their platforms; a server admin can
add them under Settings → Library → **Game Platforms**, and you can then
import again. For a server admin, the preview names the platforms the import
will add. A platform the server already has keeps its own name.

**Not in the archive:** a music item's release detail (the MusicBrainz
release and its track list), a periodical issue's publication and issue
details, and the links between [related media](../related-media.md). The
items themselves are carried. See
[Upgrading & backups](../upgrading-and-backups.md#3-portable-archive) for the
full list.

**The archive includes [Trash](items.md#trash)** — the items you deleted and
the copies you removed on their own, each with the date it was deleted.
Imported into a new install, they arrive in Trash with those same dates, so
nothing gets extra time before Trash empties it. A copy the archive says was
removed is never made an item's main copy.

Five things to know about how copies come back:

- **An archive taken before 0.38.0 carries no copies.** Each item you own that
  has a location imports with one copy, at that location. An item you do not own
  keeps its location and gets no copy.
- **An item you already have keeps its own copies.** The archive updates the
  record's fields but does not touch your copies — reconciling two sets of
  copies would be guesswork, and it would duplicate them on every repeat
  import.
- **A copy barcode already in use is imported without the barcode**, and the
  import's errors list names both items so you can sort it out. Copy barcodes
  are unique across the whole server, not only your library: when another
  library holds the barcode, the error says so without naming its item.
- **A copy that [has left](items.md#when-a-copy-leaves) arrives as one that has
  left**, with its date, reason and note, on an item the import creates. The
  note may name a person, so think of it before you give the archive to someone
  else. A Shelf from before departures imports the copy as one you still have.
- **A departure the import cannot read refuses its whole item**, which the
  import's errors name. Only a damaged or hand-edited file has one, such as an unknown
  reason, a date that does not exist, a note over 500 characters, or a copy that
  is both in Trash and gone.

And three about tags:

- **Each tag carries an optional media-type scope.** An archive written by an
  older Shelf has no scope on its tags, and still imports — those tags arrive
  global, which is what they were. A scope your library does not recognise is
  imported as global rather than losing the tag. A tag you already have keeps
  its own scope; the archive never overwrites it.
- **The [tags of a series](series.md#tags-for-a-whole-series) are carried.** They
  are taken when the series has none in your library, and no book is tagged by
  them: each item brings its own tags. An older Shelf ignores them.
- **The [default location of a series](series.md#default-location-for-a-series) is
  carried** in the same way: it is taken when the series has none in your library,
  and no item moves by it.
- **An item whose `media_type` is `kids_book`** — from Shelf 0.42.x or earlier
  — imports as a `book` carrying the `Kids` tag. If the same archive also holds
  the real `book` for that ISBN or barcode, the two become one item once the
  retired type is translated, so the kids-book record is refused and named in
  the import's errors; the `book` imports normally.

**Import** is a two-step: upload, then a **preview** shows how many items are
new (and how many of those go straight into Trash), how many you already
have, how each duplicate was matched (exactly on ISBN or UPC, or
heuristically on title + author), **how many items in your Trash it will
restore**, and which game platforms it will add or cannot add. You can
uncheck parts of the archive — leave out loans, say — before **Apply**
writes anything. Restores are covered by the same checkbox as new items.

A restored item keeps its own details, copies, reads and loans; the
archive adds its tags, and its cover only if the item has none. The archive
is **not an undo**: it never brings back history that was deleted along with
an item.
Covers come from the zip, so a 2,000-item import doesn't make 2,000
requests to Open Library.

When the archive names the library it was exported from, the preview shows
it as **Exported from** and the name. The name is only a label. An import
always goes into the library you are looking at.

A preview belongs to you and to the library you made it in. If you switch
to another library before you apply it, Shelf says the preview expired:
upload the archive again. You have one preview at a time in each library,
and a new upload replaces it. Another person's preview, or your own in
another library, is not touched, so two owners can preview and import at
the same time.

An archive in a newer format than your Shelf reads is refused with a clear
message — upgrade first. Not every release of Shelf changes the format. An
archive that names its library is still format 3, so a Shelf that reads
format 3 imports it and ignores the name. An archive from an older Shelf
still imports: one written
before archives carried Trash imports with every item live, and one written
before archives carried the location tree and private items imports with
flat locations and every item visible.

An item whose ISBN isn't valid — an archive exported before Shelf stopped
storing Audiobookshelf ASINs as ISBNs will carry some — is matched by its
barcode, if it has one, and then by title, author and media type. By title it
can match an item with no ISBN, or one that holds the same invalid text, which
is preferred. So an archive of your own library does not add such an item twice.
Items that share a title are told apart by their details, as in a CSV, and one
that could be several of yours is [left out and named](#rows-not-imported), in
the preview and in the report. If the item it matched has changed since the
preview, so that it would now match another, it is left alone.
A new or updated item is imported **without** the invalid ISBN and listed in the
import's report. It is not listed when the item it matched already holds the
same text. An invalid ASIN is also left out and listed. The archive
carries each audiobook's ASIN; an archive from an older Shelf has none, and
imports without it. A row with a media type Shelf doesn't know, or a platform
the server does not have and the import cannot add (see **Game platforms**
above), is refused and named in the same report; the rest of the archive
still applies.
An item is checked in full before any of it is written, so a refused item is
skipped whole — it never leaves a half-written record, copy or location behind
while the report says it failed. The preview names most refusals before you
apply. An item that passes every check and still cannot be written — a value
only a hand-edited file can hold — is rolled back whole when its write fails,
and named in the import's errors: no item, copy, tag, location, platform or
cover is left behind for it, and the rest of the archive still applies. A
read or loan that cannot be written is skipped the same way, on its own. The valuation history is imported whole or not at all.

## What an import does with Trash

The CSV import and the archive import follow the same rules but for the last
row:

| The file says the item is… | Your library has… | Result |
|---|---|---|
| live | no match | added |
| deleted | no match | added **to Trash** |
| live | a match in Trash | **restored** from Trash |
| deleted | a match in Trash | left in Trash, unchanged |
| live | a live match | Skip or Update as usual |
| deleted | a live match | CSV: skipped in both modes. Archive: Skip or Update as usual, unless another item with the title is there too (see below). Either way **never moved to Trash** |

The last row matters most. Importing last month's file in Update mode will
not delete everything you have restored since: an import can bring an item
out of Trash, but it never puts a live one in.

A deleted item is matched by title, author and media type only to an item in
your Trash, unless it is the only one with that title in the file and you have
only one. So it never changes a live item that shares its title. If the
deleted item matches a live one by ISBN or barcode, Skip or Update works as usual.

**A live item and a deleted one with the same title both come back** from an
archive and from Shelf's own CSV: one live, one in Trash. In a CSV that Shelf did
not write, the deleted row is left out and named, because there a repeated title
is one book. When the two also have the same ISBN and type, they are one book in
an archive too: the live record is used, whichever comes first, and the deleted
one is listed as skipped.

## Database backup & restore

See [Upgrading & backups](../upgrading-and-backups.md#three-kinds-of-backup).

## Hardcover

Importing *from* Hardcover and exporting *to* it live on the Hardcover card
under Integrations, and both run on **your own** Hardcover account, connected
on your [Account page](users-and-roles.md#the-account-page); see
[Integrations](integrations.md#hardcover).

**Import library** asks which Hardcover statuses to bring in; tick at least
one. With none ticked, the import button is disabled and the card reads
*Choose at least one status to import.* The import brings your Hardcover
rating across only onto a book you have not rated in Shelf. It also brings
in each book's reads with their dates, into the book's history, on the same
fill-only rule: a read you already have is linked rather than copied, and a
date you already gave is never replaced. **Overwrite existing items with Hardcover data** changes neither
rule — it overwrites the book's details and status, never your rating or
your reads' dates.

**Export to Hardcover** sends each book's status and your rating. It covers
books, audiobooks, ebooks, comics and manga that have an ISBN. An item of
another type is left out, even when it holds a book's ISBN or is still linked
to a Hardcover book. A book you have not rated in Shelf sends no rating, so it
keeps the one you gave it on Hardcover. The export does not send finish dates;
a status change, a rating or **Push to Hardcover** on a single book does. See
[Integrations → Hardcover](integrations.md#hardcover).

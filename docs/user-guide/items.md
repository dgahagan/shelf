# Items

Every book, disc and game is an **item**. The item page (`/item/<id>`) is
its home.

![An item page with cover, details, location, value, synopsis and tags](../../screenshots/detail.png)

## What's on the page

- **Cover**, with **Find cover** (search by ISBN and title, or type your own query,
  and pick a candidate — your current cover is shown first, marked
  *Current*, for comparison), **Upload** your own image, paste a link
  under **Use image from URL**, or **Remove cover**. These work on an item that already has a cover, not just a
  cover-less one; **Retry cover** (re-running the automatic chain) only
  shows up when a cover is missing, since it would have nothing to do
  otherwise.

  **Find cover searches a different source depending on what the item is:**

  | Media type | What it searches | Tiles are labelled |
  |---|---|---|
  | Audiobooks with an ASIN | the Audible edition's own cover first, by ASIN, then everything books search | `Audible · ASIN match` for the Audible tile; the rest as for books |
  | Books, ebooks, audiobooks, comics | Google Books and Open Library — the exact ISBN edition first, followed by the other editions of the same work Open Library knows; title matches only when neither source has that edition | by source and match (`Open Library · ISBN match`, `Google Books · Check edition`); another edition's tile reads `Open Library · Check edition` with a second line giving its year, publisher and (when known) language, e.g. `1965 · Chilton Book Company` |
  | DVDs and Blu-rays | the film's poster set on TMDb — films only, so a TV season or series gets the posters of a film found by its title, or none; use **Upload** or **Use image from URL** for those | by language (`TMDb · EN`) — the same film's posters differ mostly by language |
  | Video games | IGDB cover art **and** key artwork, as separate tiles | by game and kind (`IGDB · Portal · cover`) |
  | Jigsaw puzzles | nothing: no service Shelf asks has their pictures, so there is no **Find cover** button. Use **Upload** or **Use image from URL** | — |
  | Music | the Cover Art Archive's images for the exact MusicBrainz release saved on the item, never a search by title. See [Music → Artwork](music.md#artwork) | by what the image shows (Front, Back, Disc) |

  For **books and comics**, the default search uses the item's stored ISBN
  and author. A query you type searches on that text alone, without the
  stored ISBN or author, so a wrong author on the record cannot hide the
  cover. Keep a typed query to the title: Open Library matches typed text
  against titles only, so adding the author's name there can empty the
  Open Library half of the result. The other media
  types search on the title (or your typed query) alone; a game's stored
  platform narrows the search when it is set, and a DVD's year is used to
  pick the right film when several share a title.

  **DVD and video game search need credentials.** TMDb needs an API key and
  IGDB needs a Twitch Client ID *and* Client Secret — see
  [Configuration](../configuration.md). Without them the picker says which
  credential is missing rather than reporting "No covers found for this
  title.", which would be untrue: the artwork exists, Shelf just cannot ask
  for it.

  The same is true once the credential is *there* but the provider will not
  answer. A key the provider rejects, a provider that is rate-limiting us, a
  provider that answered with a server error, and
  a provider Shelf could not reach each say so by name — so **"No covers found
  for this title." now means only that the provider answered and had nothing.**
- **Metadata** — title, authors, publisher, year, pages, ISBN, language,
  series and position, platform (games), [disc format](#disc-formats) (films),
  synopsis. **Fetch synopsis** pulls
  a description from Open Library, Google Books or Hardcover if one wasn't
  captured on add. It never replaces one you typed, even if you save yours while
  the search is running. If the title, subtitle, author, ISBN or type changes during
  the search, a text it finds is not saved, and Shelf says so: press the button again.
  **No synopsis found** means that every source Shelf asked gave an answer, and none
  had a fitting text. When a source did not answer and no text was found, Shelf says
  *Not every source answered, so there may still be a synopsis. Try again later.*
  When the press itself failed, for example because your browser lost the connection
  to Shelf, the line below the button says that instead.

  When it searches by title, the author must match and the title must name your
  book, in any script. The subtitle counts as part of the title, on your item and in
  the answer, also where it has a field of its own. A translation counts when the
  provider lists your title or your ISBN. When only a book with another title was
  found, nothing is stored. The same goes for a title without a subtitle when two
  books of that name were found, because either could be yours. If your item has an
  author and the answer came from Hardcover or Google Books, the page names it as the
  closest answer. If that is your book after all, adding the book's ISBN on the edit
  page often helps, or type the synopsis there. An item without an author is matched
  by its title alone, so fill in the author first.

  A **Look it up** line shows your server's
  [custom links](settings.md#custom-links), if a server admin added any.

  **Series #** keeps what you type: `44a`, `3.10` and `3.6-8` stay exactly
  as written. It must start with a number, which Shelf uses to find gaps
  and to match Hardcover's volumes (`44a` counts as 44, `3.10` as 3.1).
  Clear the field to remove it.

  For an omnibus, list its volumes: `8, 15, 19`, `1-3` or `1-3, 5`. Every
  volume then counts as yours in the [series](series.md#an-omnibus). Put a
  space after each comma, because `3,5` can also mean 3.5. (`8,15,19`, with
  three numbers or more, works too.) You can also use `;`, `&` or `+`. A range
  runs between two whole numbers and holds 100 volumes at most. Any other text,
  such as `3.6-8`, counts as its first number only. The field takes 32
  characters, and a book belongs to one series.

  On the item page, the series name opens
  [that series' own page](series.md#a-series-own-page).

  **Fill details from Audible** appears on an audiobook that has an ASIN, for
  members and owners. It asks the Audible catalogue for that ASIN and fills
  only the fields that are empty — subtitle, authors, narrator, publisher,
  year, length, synopsis, series and position. It never overwrites a value
  you or a sync already set, never touches the title or ISBN, and says in
  place what it filled, or why it could not (not in the catalogue for your
  marketplace, rate-limited, or unreachable).

  **Each author is a link** to Browse filtered to that person's items (see
  [the Author filter](browse-and-search.md#filters)). Shelf reads the authors
  field as a comma-separated list: `Martin Fowler, Kent Beck` is two authors,
  and `William E. Shotts, Jr.` stays one. A contributor written with a
  role after a dash — `Cixin Liu, Ken Liu - translator` — shows the role
  beside the name (*Ken Liu · translator*). Shelf knows the usual credit
  words (translator, editor, narrator, illustrator, foreword, introduction,
  adaptation and similar); any other word after a dash stays part of the
  name. Names written differently
  but meaning the same person, such as `J.R.R. Tolkien` and
  `J. R. R. Tolkien` or `Stanisław Lem` and `Stanislaw Lem`, link to the same
  author; `J. Smith` and `John Smith` are kept apart, since nothing says they
  are one person.

  The field itself is never rewritten — the links are worked out from it. So
  if a name is split wrongly, fix the text with **Edit**. The common case is a
  name stored surname-first: `Williams, Robin` reads as two authors, "Williams"
  and "Robin", and editing it to `Robin Williams` makes it one. An `&` or an
  `and` inside a name is never split, so a duo such as `Simon & Garfunkel`
  stays one artist.
- **Status** — with start and finish dates, in words that fit the item.
  There are five states: want to, in progress, paused, did not finish, and
  finished. Books, audiobooks, ebooks, comics and manga are read (Want to
  read / Reading / Paused / Did not finish / Read), DVDs and Blu-rays are
  watched (Want to watch / Watching / Paused / Stopped watching / Watched),
  video games and board games are played (Want to play / Playing /
  Paused / Dropped / Played), and jigsaw puzzles are done (Want to Do / In
  progress / Paused / Did not finish / Completed).

  The item page shows Want to, the in-progress word and the finished word as
  the main buttons. **Paused** and **Did not finish** (Stopped watching,
  Dropped) appear as a smaller second row only while the item is in
  progress, paused or stopped. Press the in-progress word (Reading,
  Watching, Playing) to resume a paused item. Pausing or stopping does not
  set or clear the start or finish date shown under the buttons. A paused or
  stopped read never counts as finished in [Stats](stats-and-valuation.md),
  the wrap-ups or your reading goal. An earlier read you did finish still
  counts. Your own wrap-up shows the reads you stopped as [a separate
  number](stats-and-valuation.md#a-closer-look). Neither state appears on
  Home's **In progress** or **Want to read, watch or play** strips. A paused
  or stopped item can still be in your [Up Next
  list](home.md#your-up-next-list), and then Home's **Up next** strip shows
  it.
  From any other state, set paused or did not finish with **Edit**, or for
  many items at once with Browse's
  [bulk edit](browse-and-search.md#bulk-editing).

  The buttons stamp today's date where it fits. Pressing the in-progress
  word on an item with no read in progress starts a new read today. Pressing
  the finished word stamps today as the finish date; if you had not started
  a read, today is the start date too. Pressing the button that is already
  lit changes nothing, so pressing **Read** on a book you have read keeps
  its dates.

  **Every time you read an item is a read of its own.** On a finished item
  the in-progress button reads **Read again** (Watch again, Play again).
  Press it to start a new read with today as its start date. The earlier
  read stays in the history, with its own dates. While the item is in
  progress, paused, finished or stopped, the status and the dates under the
  buttons describe your latest read. The one exception is a read you finish
  with an end date earlier than another read's: the status keeps the dates
  you gave, and editing them later changes that read, never the newer one.

  **The history** appears under the status as soon as the item has one read.
  Its heading counts your finished reads and names the years you finished
  them — *Read 2 times · 2019, 2024* — or says **History** while none is
  finished yet. Open it to see every read, newest first: each one is marked
  with the finished word, the in-progress word or the did-not-finish word,
  with its start and end dates.

  - **Edit a read's dates** in its row and press **Save**. A read in
    progress has a start date only. Dates are `YYYY-MM-DD`, and a start
    date after the end date is refused, with the reason under the row (the
    item's **Edit** form refuses the same, for the book's own dates). So is an
    end date in the future; tomorrow is allowed, because the server can be in
    another time zone. A
    date that came from Hardcover as a month or a year (`2019-05`, `2019`)
    shows as typed text and is kept when you save; to change it, give a
    full day.
  - **Delete a read** with **Delete**; Shelf asks first. A read with
    [journal entries](journal.md) loses them too, and the question says how
    many — *Delete this read and its 3 journal entries?* No sync, merge
    or import deletes a read that has entries.
  - **Add a past read** with the form at the foot of the history: an end
    date is required, and the start date is optional. An added read is
    always a finished one. On an item with no reads yet, the form sits
    under its own **Add a past read** heading.
    A film, a game or a puzzle has its own words here, such as
    **Add a past play**.
  - **Reads you import from Audiobookshelf** appear here like any other, and
    you can correct or delete them the same way. A read you delete is offered
    again the next time you check. See
    [Import your finished books](integrations.md#import-your-finished-books).

  When an edit or a delete changes which read is the latest, the status and
  its dates follow the new latest read: deleting a re-read brings back the
  earlier read's dates, and deleting the only read clears the status. A read
  in progress that survives a delete keeps the item Paused if it was paused.
  An item set to Want to read, or with no status, keeps its status: its
  reads stay as history and are not turned back into a status.

  **Record a finish**, below the history, records one finish for several
  people at once, such as a bedtime story you read to a child. It is on books,
  audiobooks, ebooks, comics and manga, and only for someone who looks after a
  [reader](users-and-roles.md#readers) in this library.

  1. Open **Record a finish** and tick who finished it: you, and any reader you
     look after. You start ticked, and so does the reader if there is only one
     or you are reading as them.
  2. Choose **Read together** or **Each on their own**. Books read together do
     not count toward your own reading goal unless you want them to, but they
     do count for a reader. See
     [Books read together](stats-and-valuation.md#books-read-together).
  3. Check **Finished on**. It starts as today and cannot be later than tomorrow.
  4. Press **Record**.

  A message names who was recorded. The history opens to show the new read if
  the person whose page you are on, you or the reader you read as, was one of
  them.

  Each person gets a finished read in their own history. If they were in the
  middle of the book, that read is finished, and keeps its start date and
  journal entries. If they started it after the day you gave, that read stays
  open and the finish is added as an earlier one. The book becomes **Read**
  for each person whose latest read this is.

  - **Together** marks the read in each person's history when you chose
    **Read together** and ticked at least two people. With one person ticked,
    it is an ordinary read.
  - **To record the same book again**, even on the same day, open the panel and
    record it again. Each time adds another read.
  - **If you forgot someone**, record it again with only them ticked. Theirs is
    an ordinary read, without the **Together** mark, so if it is yours it
    counts toward your goal.
  - **To correct a date or delete a read**, use the history. It changes that
    one person's read only. For a reader's, [read as](users-and-roles.md#reading-as)
    them first.
  - **To change Together to on their own**, delete the reads and record them
    again.

  **A finished read counts until you delete it.** Setting Want to read or Did
  not finish afterwards, or clearing the status, leaves the finished read in
  the history and in the [Stats](stats-and-valuation.md#what-counts-as-finished)
  counts. If you marked the item finished by mistake, delete that read. A read
  marked **Together** counts only if you
  [count books read together](stats-and-valuation.md#books-read-together).

  **Setting Want to read, or clearing the status, ends a read in progress.**
  A read in progress with no journal entries is deleted. One that has
  entries is closed as did not finish instead, with no stop date, and stays
  in the history with its entries. This holds however the status changes:
  the buttons, **Edit**, bulk edit or a Hardcover sync.

  **Did not finish records the day you stopped** on that read, in the
  history. It is not a finish date, so the date under the buttons does not
  change. The history lists a did-not-finish read but does not count it in
  *Read N times*. Setting did not finish with **Edit** or bulk edit records
  no stop date; add one by editing that read.

  The status, its dates and the reading history under it are **yours**:
  each member of the library sees and sets their own. The one exception is the
  **Finished by** line below, for people who chose to share. Viewers can set theirs
  too: their status, their reads, their rating, their
  [journal](journal.md) and their [Up Next list](home.md#your-up-next-list)
  are the only things on this page they can change.
  To record for a [reader](users-and-roles.md#readers) — a child with no
  login of their own — a guardian [reads as](users-and-roles.md#reading-as)
  them from the account menu. To record only that they finished a book,
  **Record a finish** does it without switching. While the banner at the top names the reader,
  the status, reads, rating, journal and Up Next list on this page are the
  reader's, and your own are untouched.

  **Finished by** names the people in the library whose status for this item is
  Read, Watched or Played and who chose to show that. It stands directly under the
  status. Owners and members see the
  line; viewers do not. A missing name says nothing. See
  [Share what you have finished](libraries-and-sharing.md#share-what-you-have-finished).
  Music and magazines don't carry one; the section appears on them only while
  a status or a rating is still set, so it can be cleared.
- **Your rating** — five stars under the status, in half-stars, on every item
  that shows a status. Tap or click
  the left half of a star for a half, the right half for a whole star; with a
  keyboard, Tab to a half-star and press Enter. The **×** beside the rating
  clears it. Like the status, a rating is **yours alone**: each member rates
  for themselves, viewers included, and nobody else in the library sees your
  rating — not another member, not a [share link](sharing.md), not an API
  token but your own. On a book linked to your own
  [Hardcover](integrations.md#hardcover) account, the rating is sent there
  too, and Hardcover's privacy setting decides who sees it there. Rating a
  book does not mark it read, and marking it read
  does not change its rating. The rating also shows in Browse's
  [Rating column](browse-and-search.md), and Stats charts your ratings.
- **Add to Up Next** — a button under the status puts the item at the end of
  [your Up Next list](home.md#your-up-next-list), the things you mean to read,
  watch or play next, in the order you choose. It is on books, audiobooks,
  ebooks, comics, manga, DVDs, video games, board games and jigsaw puzzles, owned or not, and
  not while the item is in progress. Adding an item does not change its
  status, so a book you have read can wait there for a re-read. Once it is in
  the list, the button reads **Remove from Up Next**, and **Added to Up Next**
  beside it opens the list. [Its series' page](series.md#your-next-volume) has the
  same button when the item is the volume named there. The list holds 20 items. When it is full, Shelf
  says so and adds nothing until you remove one.

  **Starting, finishing or stopping an item takes it off your list.** That is
  any change of your status to the in-progress word, the finished word or did
  not finish. It holds however the status changes: the buttons, **Edit**, bulk
  edit, a scan, an import, a Hardcover sync, or a change to the item's
  history. Pausing the item, setting Want to read or clearing the status
  leaves it in the list. So does saving the status it already has: you can
  correct the dates of a book you have read, and its re-read stays in the list.

  Like the status, the list is yours alone. Viewers have one too.
- **Journal** — with the [Reading journal](journal.md) feature on, your dated
  progress, notes and quotes sit under the status, grouped by read, newest
  read first. The read you would add to now is open; the others are
  collapsed, each with its outcome, its dates and how many entries it has.
  Only reads that have entries are listed. **Add an entry** under the list
  takes a date (today unless you change it), progress with its unit, and a
  note or a quote with an optional reference. Each entry has **Edit** and
  **Delete**. An item with no read shows no form: start it first, with the
  in-progress button. Changing the status refreshes the list without
  clearing a note you are typing. Like the status, the journal is yours
  alone. See [Reading journal](journal.md).
- **Digitization** — on a DVD, CD, vinyl record or cassette you own, whether
  you have copied it to a server, with an optional note. Members and owners set
  it here, not on the **Edit** form. Unlike the status, it is shared by the
  whole library. See [Digitization](#digitization).
- **Location**. Locations can be nested, and an item shows the full path —
  see [Locations](locations.md). Every location shown here is a link to
  Browse filtered to that location.
- **I own this item** and **On my wishlist** — two separate checkboxes. An
  item is owned, on your wishlist, or neither; it can't be both, so the
  wishlist box is greyed out while *I own this item* is ticked, and ticking
  it clears the wishlist box. Untick both for a book you read but don't own
  (you gave it back long ago, say): it stays in your catalogue with its
  status and dates, and it is left out of the Owned and Wishlist
  filters, Store Mode and the valuation. For a book you gave away, sold or
  lost, record that its copy left instead: Shelf keeps when and why, and can
  untick *I own this item* for you. See [When a copy leaves](#when-a-copy-leaves).
- **Borrowed** — for an item that is somebody else's, with **Borrowed from** and
  **Due back**. It unticks *I own this item*; it may stay on your wishlist. See
  [Lending → What you borrowed](lending.md#what-you-borrowed). The box is there
  while Lending is on.
- **Copies** — the physical objects you own, as opposed to the catalogue entry
  describing them. An item with more than one copy shows a **Copies** list
  instead of the single Location line: one row per copy with its location, its
  position on that shelf, and whatever condition, acquisition and provenance
  detail that copy carries. One copy still shows the single line, followed by
  the same detail — or "No location" and its detail, for a copy that has
  a condition or price but no shelf yet (a LibraryThing import can make one).

  **Add copy** records a second (or third) of the same title — two copies of a
  novel on different shelves, a reading copy and a signed one. Pick a location
  or leave it blank; the copy is added without disturbing the copy you already
  had.

  **Edit** on a row opens that copy in place, where you can set its location,
  condition, acquired date, source, price, provenance, its own copy barcode
  and **Notes** for that particular copy (an inscription or damage, for example).
  Notes can contain several lines, and clearing the box clears that copy's note.
  They are separate from the shared item's notes and stay unsaved when you use
  **Assign code**; **Save** applies them and **Cancel** leaves the stored note alone.
  Condition is free text with a list of suggestions (New, Fine, Good,
  Fair, Poor, Ex-library) — type anything else if you grade your own way.
  Moving a copy to a different shelf clears the position it had on the old one.
  A copy barcode belongs to one copy across your whole collection: reusing one
  is refused, and the message names the item already holding it. With
  Collector tools on, **Assign code** beside the barcode field gives a copy the
  next generated code (`SHF-000001`), each copy's code is shown in the list,
  and **Print labels for this item** prints them — see
  [Copy labels](labels.md).

  **This copy has left…** in the same panel is for a copy you gave away, sold,
  replaced or lost for good. Shelf keeps its history and lists it under
  **No longer here**. See [When a copy leaves](#when-a-copy-leaves).

  **Remove copy** is for a copy that was recorded by mistake. It is in the same
  panel, behind a confirmation. It moves the
  copy to [Trash](#trash), where it waits with its condition, acquisition
  details and provenance intact until someone restores it. Removing the copy
  marked primary hands that status to the lowest-numbered copy left, and the
  item's location follows it. Removing the last copy leaves the item in your
  catalogue with no location. A restored copy comes back as a secondary copy
  unless the item has no primary left.

  An item on your wishlist can still have copies, for example after you unticked
  **I own this item**. When you get it again on the shelf of one of them, that
  copy becomes the primary one and the others stay where they are.

  A copy an [audit](audits.md) marked missing shows **missing since** the date
  on its row. **Found** beside it clears the mark; so does scanning that
  copy's label in Inventory, Move or Shelf Fill — see
  [The missing mark](audits.md#the-missing-mark).

  Adding, editing and removing copies, recording that one left, and **Found**
  need a member or owner account. Viewers see the copies, the mark and the
  **No longer here** list without its notes, and nothing else.
- **Tags** — add or remove chips inline, here or in the **Tags** section of
  the edit page, where they save as you add or remove them (the edit form's
  **Save** does not touch them). The suggestion list follows the item's type:
  your global tags plus those scoped to that type. Tags are how categories
  that are not formats are recorded: a kids' book is a **book tagged
  `Kids`**, not a media type of its own. The `Kids` tag is global, so it can
  sit on anything; an owner can scope a tag to one media type, rename it or
  delete it in [Settings](settings.md#tags).
  Tags can also be set as items arrive: **Default tags** on Scan, Shelf Fill
  and Photo Intake tags everything a session adds (see
  [Default tags](scanning.md#default-tags)). A series can have tags too, and a
  book gets them when it joins the series (see
  [Tags for a whole series](series.md#tags-for-a-whole-series)).
- **Related Media** — the other items this one belongs with: another format of
  the same work, an adaptation of it, or something simply related. The panel
  shows the whole connected group, so an item reached only through a third item
  still appears, marked apart from a direct link. Members and owners search the
  catalogue here to add a relationship; viewers see the group and nothing else.
  Links are made by hand, with two exceptions. An Audiobookshelf sync and an
  Audible import link an item to the same work in another format, by ISBN, or
  else by title and author, in any script. An album's other pressings are linked
  to each other. See [Related Media](../related-media.md).
- **Your editions** — appears when the item has another format linked to it.
  It lists every edition reachable over **Format** links, this one marked, with
  whether you own it, where it sits and who has it on loan. Items linked as
  **Adaptation** are listed apart under **Adaptations**.
- **Loan state** — who has it and since when, with check-in right there.
- **Value** — ISBNdb list price if valued, or a manual value you enter.
- **Links** — jump to the item in Audiobookshelf, Komga, Kavita, RomM or Hardcover when linked.
- **Add another like this** — opens the Scan page's Add by hand panel with this
  item's author, publisher, year, media type, platform, series and location
  filled in. It creates a separate record, not another physical copy of this
  one.

## Editing

**Edit**, under the title, opens the full form: the item's details, its status and rating, notes,
a manual value, and the cover upload. It is organised into six sections — **General**,
**Artwork**, **Series**, **Identifiers**, **Location** and **Media
Details** — with a row of links at the top to jump straight to one.

Sections that do not apply to the item's media type are hidden: a video game
does not show Series or ISBN, an audiobook shows narrator and duration, a DVD
shows its disc format, and
changing the **Media type** dropdown updates what is shown straight away.
Anything the item *already* has a value for stays visible even when its
media type would normally hide it, so an existing value is never put out of
reach. If you change the media type, Shelf clears a type-specific field that no longer
applies when it looked empty on the form and you left it blank, because a search filled
it in since. A value the form showed you is kept, and you can still edit it. Changing
the ISBN does *not* re-fetch metadata automatically — use **Retry cover** / **Fetch synopsis** afterwards. If the
record was wrong from the start, delete it, have an owner **Delete
permanently** from Trash, and rescan: rescanning an item that is still in
Trash restores it with its old details rather than adding a fresh record.

**Your rating** has a field beside the status: *Not rated*, or ½ to 5 in
half-stars. Choosing *Not rated* clears it. The form saves the rating only if
you changed it there, so a form left open while you rate the item from its
stars, in another tab, does not undo that rating when you save it. The same goes
for a field that was empty when you opened the form: if Shelf has filled it in
since, for example with **Fetch Missing Series**, and you left it empty, saving
usually keeps what Shelf found. A series name and its number belong together: if you
enter another series and leave the number empty, no number is saved. If you enter one
player limit and Shelf has since filled in a conflicting limit in the other empty
field, Shelf keeps yours and clears the other. A minimum number of players above the
maximum is refused: the form stays as you filled it in until you correct one of them. If
you typed such a pair and then chose a type without players, the two are left out.

The **Identifiers** section has a **Scan ISBN** button. It opens the same
camera scanner the Scan tab uses, with the same per-device decoder, and is the
quick way to correct a wrong ISBN with the book in your hand. It accepts a
13-digit 978 or 979 barcode only, and says so rather than filing a DVD's UPC
as an ISBN. A read **fills the field and selects it — it does not save**, so
you can see what it got before you commit. If the camera cannot start, the
toast says which problem it is: permission denied, or a page not served over
HTTPS.

**An ISBN you change is checked when you save.** One whose check digit
doesn't add up is refused, and **nothing on the form is saved**. The reason
appears directly above **Save**. Everything you typed stays, and so does a cover
file you chose. Correct the ISBN or empty the field, and save again.
Entering an ISBN-10 stores both forms (the ISBN-13 and the ISBN-10 it
implies); a 979 ISBN has no ISBN-10 and stores none. Emptying the field
clears the ISBN. The form is refused in the same way for a media type, location, game
platform, disc format, status, rating or visibility Shelf doesn't recognise, and for a
non-number in a number field.

**An ISBN you leave alone is left as it is**, even when it would not pass
that check — older Audiobookshelf syncs stored an ASIN in the ISBN field when
a title had no ISBN, and such an item used to refuse every save until the
field was fixed. It no longer does: edit the title, the location or anything
else and the save goes through, with a note under the field telling you the
stored value is not a valid ISBN. For the Audiobookshelf case you usually
don't have to correct anything: from 0.28.0 the next sync clears an ASIN out
of the ISBN field for you (see [Integrations](integrations.md)).

**Who can see this item**, in the **Location** section, makes an item
private. **Everyone in this library** is the default. **Owners and members
only** hides the item from the library's viewers, from share links and from
API tokens. Owners and members still see it, with a **Private** badge beside
its title. Choose **Everyone in this library** again to undo it. If someone
makes the item private while your form is open, saving your form without
touching the control keeps it private. A form that showed **Owners and members
only** always saves the item as private, even if someone made it visible
while the form was open. To mark many items at once, use
[**Visibility** in Browse's bulk bar](browse-and-search.md#bulk-editing). See
[Users & roles → Private items](users-and-roles.md#private-items) for what a
viewer sees and what stays visible.

**Retry cover** appears once the item has an ISBN or, for an audiobook, an
ASIN — the button then reads **Retry ASIN** and asks the Audible catalogue
first. **Push to Hardcover**
appears only for book-family items, only for members and owners who have
connected their own Hardcover account, and only when the item has an ISBN or
an existing Hardcover link, so adding an ISBN in Edit helps only for
book-family rows.

## Covers

The automatic chain tries, in order: Open Library → Hardcover → DNB (German
ISBNs) → Amazon → Google Books → IGDB (games). A miss is retried in the
background, and Settings → Data → Maintenance → **Retry missing covers** sweeps
cover-less items — but **only book-shaped ones** (books, comics, manga). It
deliberately never touches a DVD, a game, a CD or a record: the automatic
chain's fallback is a book-catalogue title search, and turning it loose on a
disc once wrote a novel's cover and ISBN onto it.

An automatic search only fills in what is missing. A cover, ISBN or title you
save while it runs is kept.

For a book with an ISBN, **Find cover** checks that exact edition in Google
Books and Open Library first. When Open Library knows the edition, the picker
also shows the other editions of the same work, each marked **Check edition**
with its year, publisher and language, so you can choose the printing you
remember — even when the exact edition has no cover of its own. If neither
source knows the edition, the picker shows title matches marked **Check
edition** instead. Typing a different search query looks for alternate
editions directly, without the stored ISBN or author. A missing
result, a spent provider quota and a connection failure are reported separately.

### The review queue

That leaves everything the sweep cannot reach, which is exactly the media the
automatic chain is worst at. **Settings → Data → Maintenance → Review covers
needing attention** opens a queue that walks **every** cover-less item — discs,
games and music included — one at a time, with the full cover picker inline so
you can search, pick, upload or paste an image URL without leaving it. A pasted
link must be a public HTTPS image (JPEG, PNG, GIF or WebP, under 10 MB); one
Shelf cannot use keeps you on the same item with a message. Each pick advances to the
next item. A card does not search when it opens, because every Skip would
then cost a provider request: type in its search box to see candidates. For
an audiobook with an ASIN, the Audible cover comes first.

Three things make it different from Retry missing covers:

- **It shows you everything**, not just books, because a person is choosing
  rather than an algorithm guessing.
- **It remembers.** Some items genuinely have no findable cover — a
  self-published paperback, a burned CD. **Not available** takes one out of the
  queue for good, so the list converges on zero instead of showing you the same
  handful forever. That verdict survives a restart, and a library
  export/restore carries it with the item.
- **It is a decision, not a sweep.** Retry missing covers is unattended and
  fast; the queue is for the ones that need a look.

The two compose: run Retry missing covers first to clear the easy book rows,
then walk what is left.

**Removing a cover puts the item back in the queue** and clears any previous
"not available" verdict — so a cover you decide was wrong becomes reviewable
again. Note that Retry missing covers still sweeps a dismissed item, which is
deliberate: it is currently the only way an accidental **Not available** comes
back on its own.

Covers you keep are stored locally in `data/covers/`; nothing hot-links to
the source. While the picker is open, though, the candidate tiles *are*
remote thumbnails fetched live from the source you're searching — only the
one you select gets downloaded and saved locally. Upload accepts JPEG /
PNG / GIF / WebP.

**Use image from URL** takes a public HTTPS link to an image in those same
four formats, under 10 MB. Shelf fetches it once and saves its own copy
alongside every other cover — the page never hot-links to the address you
gave. Links over plain HTTP, links carrying a username and password, and
links that resolve to a private or internal address are refused, so this
cannot be used to make Shelf fetch something from inside your network. If
the fetch fails for any of those reasons the existing cover is left alone
and the notice reads *"Could not use that cover URL — use a public HTTPS
JPEG, PNG, GIF or WebP under 10 MB"*.

## Reading status vs. Hardcover

The sync uses **your own Hardcover account**, connected on your
[Account page](users-and-roles.md#the-account-page), and it moves only your
status: another member's status on the same book is theirs, synced with their
account or not at all. With your account connected, status changes sync both
ways on the schedule a server admin sets — Shelf is the source of truth for
*owning*, Hardcover for *reading*, and the sync reconciles the reading side.
A status you change in Shelf is also pushed to your Hardcover account at once
when the item is already linked to it, with your rating and, on a book you
have read, its finish date. Every Shelf state has a Hardcover
status of its own, so the sync maps them exactly, both ways: want to read ↔
Want to Read, reading ↔ Currently Reading, paused ↔ Paused, did not finish ↔
Did Not Finish, and read ↔ Read. Hardcover is for books, so only books,
audiobooks, ebooks, comics and manga sync. A disc's, game's, album's or
magazine's status stays in Shelf: it is never sent to Hardcover and never
overwritten from it, even when the item was once a book linked to Hardcover.
A status set at scan time, from the Scan page's
[default reading status](scanning.md#default-reading-status), syncs like any
other. A sync that moves an item you are reading back to Want to read keeps a
read that has [journal entries](journal.md), closed as did not finish. The
journal itself is not synced. While you
[read as a reader](users-and-roles.md#reading-as), nothing is sent to your
Hardcover account: the reader's status is theirs, and your account is yours.
**Push to Hardcover** is not offered then.

**Reads and their dates.** When Hardcover holds reads for a book, the sync
and **Import library** bring them into the book's history with their dates,
and the dates under the buttons follow the latest of them. A read
you already have is linked to its Hardcover read rather than copied, and a
date you already gave is never replaced. An unfinished Hardcover read that
is not the current one arrives as did not finish, with no stop date. When
Hardcover has no reads for a book, a status the sync changes goes into your
history like one you set by hand, but with no date: it brings in a status,
not the days you read.

**A month or a year instead of a day.** Hardcover sometimes knows only the
month or the year a read ended. Shelf keeps just that — `2019-05` or
`2019` — and shows it as such in the history and in **Edit**, and the read
counts in that month or year in [Stats](stats-and-valuation.md). Saving
the read's other date keeps it as it is. To change it, type a full day,
`YYYY-MM-DD`: the history refuses anything else. Shelf does not send a
month- or year-precise date back to Hardcover.

**Ratings and finish dates go both ways.** Coming in, the sync fills in your
Hardcover rating only on a book you have not rated in Shelf. Going out, a
push sends Shelf's rating and puts your finish date on the matching
Hardcover read, so where the two disagree, Shelf's value wins at the next
push. A read you add, edit or delete in the history is not pushed by
itself. See [Integrations](integrations.md#hardcover) for what each push
sends and when.

**A book read together sends no finish date.** Recording it with **Record a
finish** sends nothing to Hardcover, whichever choice you make. A later push
sends the book's status and rating, but no finish date while your latest read
is marked **Together**. If Hardcover has another status for the book, the next
sync may put that one back. The finished read stays in the history.

**Books you finish in Audiobookshelf come in another way.** You import them
yourself from your Account page, and the import sends nothing to Hardcover. If
Hardcover has another status for the book, the next sync may put that one back.
The finished read stays in the history. See
[Import your finished books](integrations.md#import-your-finished-books).

## Duplicates and merging

Scanning an owned ISBN again opens the existing item rather than creating a
twin, also when that item holds the ISBN-10 or an ISBN with hyphens. Duplicates
still happen — a book that an earlier version added once with its ISBN-10 and once
with its ISBN-13, a disc whose barcode an early version filed as an ISBN, or a
manual add before a scan — and the **Duplicates** page (account menu →
Library) finds them. It is for owners, and part of
[Collector tools](../configuration.md#features).

The page has two lists, and a third one if you have a magazine issue twice:

- **Same ISBN or barcode** — records of one media type whose ISBN or barcode
  is the same number once both are written as 13 digits. These are certain.
- **Same title and author** — records with **no** ISBN or barcode at all whose
  titles match once case, punctuation, accents and a leading *The*, *A* or *An*
  are ignored, and whose first author is the same. This works for titles in
  every script. These are only probable, so check before merging. Two editions
  with different ISBNs are never offered: owning both is not a duplicate.
- **Same magazine issue** — issues of one publication whose number, date or
  barcode agrees, with nothing that contradicts it. These are probable too. See
  [An issue you have twice](periodicals.md#an-issue-you-have-twice).

A group never mixes media types — a paperback and its ebook are formats of one
work, which [Related Media](../related-media.md) links. Music is left out; its
identity lives on the release.

In each group, pick the record to **keep** (the oldest is picked for you) and
press **Merge**. What the kept record already says stands, and the others fill
its gaps, oldest first:

- **Details it lacks are copied** — subtitle, authors, publisher, year, pages,
  description, language, original title, narrator, running time, players and
  age, platform, disc format, ISBN, barcode, ASIN, BoardGameGeek ID, and the
  value you typed. A player limit that would put the minimum above the
  maximum is left out.
- **The cover is copied** when the kept record has none.
- **Different notes are joined.** The kept record's notes come first and the
  other's follow after a blank line. Notes the kept record already has are not
  added again.
- **A series is copied with its number.** When both records name the same
  series and the kept one has no number, only the number is filled in.
- **A [digitization](#digitization) state and its note are copied together**,
  and only when the kept record has neither. The links to Audiobookshelf and
  to Hardcover each follow the same rule.
- **The kept record is owned if any of them was.** It then leaves your
  wishlist.
- **[What you borrowed](lending.md#what-you-borrowed) moves along.** Two records
  that are both borrowed at the moment cannot be merged, nor can a borrowed one that
  has its own copy with one you own. Press **Returned** first.
- **Its location is its primary copy's.** The kept record's own primary copy
  stays primary; if it has none, the merged-away record's takes over.

The page marks what a merge will take before you press: *will be copied* beside
a value or cover, and *will be added to the notes* beside notes that will be
joined. Ownership, location and privacy carry no mark. A group of more than 50 records
shows no marks, and says so; it merges by the same rules.

An ISBN or barcode that another item in your catalogue also holds is left out,
even if the page marked it, and the rest of the merge goes ahead.

**Every copy on record** comes across too ([how many there will be](#how-many-copies-a-merge-leaves)), with tags, loans, lists, reading
history, audit history, the [contents of a magazine](periodicals.md#contents-of-an-issue) and the links to RomM, Komga
and Kavita, so a later sync does not bring the merged-away record back or write its details over the kept one. What
stays behind is that record's title,
the date it was added, its fetched value estimate and price history, and any
detail the kept record has its own answer for.

Each member's reading status, dates and rating are merged on their own, one
field at a time: where
the kept record has a value for someone, theirs is kept; where that field is
empty, the merged-away record's value fills it. So a kept record that has
only your rating still takes your status and dates from the other. Only
where both records hold a value for the same field does one give way: the
kept record's wins. **Every member's reads are kept**: the kept record's
history gains the merged-away record's reads. A member who has a read in
progress on both records keeps the kept record's, since only one read can
be in progress. [Journal entries](journal.md) stay on their reads; where
both records have a read in progress, the merged-away one's entries move to
the kept one first, so none is lost. Each member's latest read is
then made to match their merged status and dates. A read in progress that
this would delete but that has journal entries is closed as did not finish
and kept instead. An item in a member's
[Up Next list](home.md#your-up-next-list) stays there as the kept record; if
both records were in it, the earlier place is kept. It leaves the list of a
member whose merged status is in progress. On the library's
[packing list](trip-list.md) the kept record is listed if either record was, and
packed if either was.
If any merged-away record is
[private](users-and-roles.md#private-items), the kept record becomes private
too, so a merge never shows viewers what was hidden from them. Shelf asks first,
because **a merged-away record cannot be restored** — Trash does not undo a
merge.

**Not duplicates** hides a group. It comes back only if a new record joins it
(two magazine issues stay apart even then), and **Restore** under **Dismissed**
at the foot of the page brings back one
dismissed pair. A *Not duplicates* decision travels with a database backup, not
with a portable archive. **Link instead** opens the first record, where Related
Media can tie the others to it instead of merging them.

A group of more than 200 records can be merged but not dismissed. The page
says so in place of the **Not duplicates** button.

A merge that would copy an invalid ISBN is refused, and so is one that would
copy an ISBN or barcode held by an item in [Trash](#trash). Every record is left
in place. The message names the record it stopped on, by title and id, so a merge
of several records tells you which one to fix.

### How many copies a merge leaves

A merge keeps every copy that is on record. A record you own but never gave a
location often has [no copy on record](#an-item-with-no-copy-recorded), so Shelf
cannot tell whether you have a second one or entered the same one twice. It then
shows a box in the group, **I own both of these** (**I own all of these** in a
larger group), which starts empty:

- **Leave it empty** if you entered the same one twice. No copy is added.
- **Tick it** if you have more than one. Each record you own that has no copy
  gets one, so the merged record has at least one copy for each of them. A new
  copy has the record's location, or none. Set it with **Edit** on that copy. A
  new copy without a location is the primary one only if there was no other.

There is no box when each record you own has a copy or a location (one with only a
location gets a copy there), or when you own only one of them. A record you do not own, an eBook, and an item that came from
Audiobookshelf, Komga, Kavita, RomM or an Audible import never get a copy.

Merging two records that were filed in **different** places keeps both physical
copies, in both places — the kept record then shows a Copies list naming each
room, and each room's inventory audit expects it. That is the point of merging
duplicate records rather than deleting one: you had two books, and you still do.
A copy that [has left](#when-a-copy-leaves) moves to the kept record too, with
its date, reason and note.

## When a copy leaves

When you give a book away, sell it, replace it or lose it for good, record that
the copy left. Shelf stops counting that copy but remembers what happened to it.

| What happened | Use | What Shelf does |
|---|---|---|
| The copy is gone for good | **This copy has left…** in the copy's **Edit** panel | Keeps the copy's details, with the date and reason, under **No longer here** |
| You cannot find it, but it may turn up | **Mark missing** in an [audit report](audits.md#the-missing-mark) | Still counts the copy, and shows *missing since* the date beside it |
| The copy was recorded by mistake | **Remove copy** in the copy's **Edit** panel | Moves the copy to [Trash](#trash), where an owner can delete it for good |

### Record that a copy left

Members and owners can do this.

1. On the item page, press **Edit** beside the copy, then **This copy has
   left…**. Changes you typed in the Edit panel and did not save are lost.
2. Choose **Why it left**: Donated, Sold, Given as a gift, Replaced or Lost.
3. Check **Date it left**. It starts as today and cannot be in the future.
4. Add a note if you want one, up to 500 characters, such as who has the book
   now. Only members and owners see it.
5. Press **Record**.

The copy moves to the **No longer here** list with its number, the reason and
the date. It no longer shows in Browse under its location, in audits, on
Arrange pages or on label sheets, and it stops being marked missing. If it was
the primary copy, the lowest-numbered remaining copy takes over, and the item's
location follows it. The reading history does not change.

### When the last copy leaves

If you own the item and this is its last copy, the form also asks **Do you
still own this item?** You must choose one:

- **We no longer own this** unticks **I own this item**. The item is not put on
  your wishlist. It stays in your catalogue with its reading history.
- **We still have it another way, such as a digital copy** leaves the item
  owned, with no physical copy.

Either way the item has no location afterwards.

### If the item is on loan

A loan is of the item, not of one copy, so Shelf cannot tell which copy is out.
If the last copy is leaving, check the item in first. If another copy stays,
you can record the departure, and the loan does not change.

### An item with no copy recorded

An item you do not own can have a location, such as the shelf you plan to put it
on. Shelf saves the location but records no copy, because there is no object
yet. When you mark the item as owned, Shelf adds one copy at that location. You
can also record a copy yourself with **+ Add copy**.

You can also own an item that has no copy recorded, often because it never had a
location. **This item has left…** under **+ Add copy** opens the same form and
asks whether you still own it. The button is not shown for an ebook, for an
item linked to Audiobookshelf, or once a copy of the item has left.

### Correct it or undo it

Each copy under **No longer here** has two buttons for members and owners:

- **Edit** changes the reason, the date and the note.
- **Put back** returns the copy with its details, copy barcode and location.
  Its position on the shelf is not kept, and the date, reason and note of the
  departure are cleared. If the item was not marked as owned, it is again, and
  it comes off your wishlist.

If you buy the same title again, use **+ Add copy** for the new one, and leave
the old copy under **No longer here**. To move a copy that left to Trash, put it
back first, then use **Remove copy**. Deleting the whole item for good also
deletes the record of the copies that left it.

## Deleting

**Delete** under the title on the item page, or Browse's bulk delete (member or owner), moves
the item to **Trash**. Nothing attached to it is removed: its copies, tags,
related-media links, loans, reading history and scan history stay with it and
come back with it. While it is in Trash it is gone from Browse, Home, Stats,
Store Mode, the valuation report and every count. For a book you gave away or
sold, [record that the copy left](#when-a-copy-leaves) instead: the item and its
history stay in your catalogue.

### Trash

**Trash** is in the account menu, under **Library** (members and owners). It
lists deleted items, and copies removed on their own grouped under their
item — the item's name links to its page when the item itself is still in
your catalogue. An item that was on loan when it was deleted is marked
**Loaned**, because the loan is still open and still counts against its
borrower. One you [borrowed](lending.md#what-you-borrowed) is marked **Borrowed**, or
**Bring back** once the due date has passed, with the lender and the date. It still has
to go back, and Shelf sends no reminder for it while it is in Trash.

- **Restore** (member or owner) puts an item or copy back exactly as it was.
  Restoring a copy whose item is also in Trash is refused — restore the item,
  and its copies come back with it.
- **Restore selected** (member or owner) brings back many items at once. Tick
  the rows you want, or press **Select all**, then **Restore selected**. Rows
  already restored or permanently deleted elsewhere are skipped, and the notice
  says how many. Use **Show expired only** first to make **Select all** pick
  only expired rows. Up to 1,000 items go in one press. Copies are restored one
  at a time, or with their item.
- **Delete permanently** (owner) removes one item or copy for good, with
  everything attached to it. It cannot be undone.
- **Empty expired** (owner) permanently deletes everything that has been in
  Trash longer than the retention window (180 days by default — Settings →
  Library → Trash). **Show expired only** filters the page to those rows.

Nothing is deleted on a timer. Once rows pass the window, the library's owners see a banner
across the top of every page saying how many; **Dismiss** hides it until more
rows expire. See [Settings](settings.md).

Scanning something that is in Trash, or adding it again by its ISBN or barcode,
restores it rather than making a duplicate. An item you owned comes back as it
was. One you did not own, such as a wishlist item, becomes owned and goes on the
location you chose, unless you add it in **Wishlist** mode. A film,
video game, board game or jigsaw puzzle added by title alone is not looked for in Trash, so it
becomes a new item. The existing-item scan modes do not restore: they report the
item as *In Trash* and offer **Restore** — see [Scanning](scanning.md).

Trash is carried by every export. The database backup (Settings → Data)
carries everything; the CSV export marks items in Trash with its `deleted`
column; and the portable archive carries items and copies in Trash with the
dates they were deleted. Importing an archive puts them back in Trash, and so
does a CSV, except where a deleted row matches an item you have. Neither
moves a live item there — see
[Import & export](import-and-export.md#what-an-import-does-with-trash).

## Video games

Games carry a **platform** (from your list under Settings → Library → Game
Platforms), publisher, series and IGDB cover. The same title on two
platforms is two items.

A game reaches IGDB two ways: a UPC scan, or a [Photo Intake](photo-intake.md)
row you typed Video Game, looked up by title when you confirm. The intake path
matches on title alone, so it takes an exact match only and marks the row
**declined** rather than guess — platform is not part of that match, so a
multi-platform title may need the platform set by hand afterwards.

## Jigsaw puzzles

A puzzle has a **brand** (such as Ravensburger), a number of **pieces**, a year,
a barcode, a cover you upload, and everything else an item has: notes, tags, a
location, copies, lending, the wishlist and a value. The artist goes in the
creator field.

No service Shelf asks knows jigsaw puzzles, so you fill the details in yourself:
with [Add by hand](scanning.md#add-by-hand), or by
[scanning the barcode](scanning.md#jigsaw-puzzles), which often finds the name.

**Pieces** is a whole number from 1 to 100,000, or empty. Browse has a
[Pieces filter](browse-and-search.md#filters) once a puzzle in your library has one.

**Is a piece missing?** There is no field for it. Add the tag `Missing pieces`,
so you can find those puzzles in Browse, and write in the notes which ones are
missing.

**Did you file your puzzles as board games with a tag such as `Puzzle`?** Shelf
does not change them by itself. In Browse, filter by the type Board Game and that
tag, press **Select**, then **Select All**, and use
[**Change type**](browse-and-search.md#bulk-editing) to make them Jigsaw Puzzle.
Look through the list first: a board game that Shelf looked up on BoardGameGeek
can have the tag `Puzzle` too. The items keep their notes, tags, copies and
barcodes. Add the pieces on each one's edit page.

## DVDs / Blu-rays

Looked up through TMDb — title, year, poster — either by UPC scan, by title
search on the Scan page, or from a [Photo Intake](photo-intake.md) row you
typed DVD, matched by title when you confirm. The intake path takes an exact
title match only and marks the row **declined** rather than file a
confidently wrong film.

DVDs, Blu-rays and 4K discs are all one media type, **DVD / Blu-ray**. Which
disc you have is the item's [disc format](#disc-formats).

A TV season or a whole TV series on disc is a DVD too; there is no separate
type. A scan of a box whose title names a season files that season, and
title search lists TV series beside films, with a **Seasons** button on each
series (see [Scanning](scanning.md#title-search-no-barcode)). A season is
titled *Series — Season 1*, a whole series *Name (TV series)*, and the
series' creators are stored where a film's director goes. Photo Intake looks
up films only.

### Disc formats

A DVD / Blu-ray item can record which discs are in the box: **DVD**,
**Blu-ray**, **4K UHD**, or a set of them. A combo pack has one value that names
every disc, such as **4K UHD + Blu-ray**. The item page shows it as **Disc
format**. To set, change or clear it, open **Edit** and use **Disc format**
under **Media Details**.

**Unspecified is normal.** It means nobody has recorded a format. Films you
added before Shelf had this field are Unspecified, and Shelf does not guess a
format for them or ask you for one.

**A scan records the format only when the barcode's title names it**, as in
`Ghost in the Shell [Blu-ray]`. The result card then shows it, for example
*Format: Blu-ray*. If Shelf asks which film it is, the one you pick gets the
format too. Some things to know:

- It happens only when the scan adds the film. Scanning a film you already
  have, on your wishlist or in Trash included, does not change its format.
- The **DVD / Blu-ray** choice on the Scan page does not count, because it
  covers every disc. Title search, **Add by hand** and Photo Intake record no
  format either. Set it with **Edit** afterwards.
- A title that says only *4K* records nothing, since *4K* can mean the
  restoration and not the disc. *4K UHD*, *4K Ultra HD* and *4K Blu-ray* do
  count, as the 4K disc. *4K + Blu-ray* counts as both discs, and so it does
  with `/`, `&` or a comma between them, in either order.
- A combo pack whose title does not name every disc is recorded with the ones
  it names. Correct it with **Edit**.

**One release is one item.** A combo pack counts once in your totals, however
many discs it holds. If you own the DVD and the Blu-ray as separate releases,
keep them as two items.

If you change an item's type to something else, Shelf keeps the format but
stops showing and counting it. Change the type back and it returns.

#### Set the format from a tag you already use

If you have tagged films `Blu-ray` or `4K`, the tags stay as they are. An owner
can set the format for all of them in Browse:

1. Filter by the tag, and set **Type** to **DVD / Blu-ray**.
2. Scroll down until every match has loaded. **Select All** takes only the
   items that are loaded.
3. Press **Select**, then **Select All**, and check the number selected. On a
   phone or in a narrow window, press **Actions**.
4. In the bar, choose a **Disc format** and press **Apply**.

**Apply** replaces the whole value, so do combo packs separately. It changes
DVD / Blu-ray items only, and the message afterwards says how many. To find
films by format, use Browse's [Disc format filter](browse-and-search.md#filters).

## Digitization

If you copy your discs and tapes to a server, Shelf can record which ones are
done and list what is left. This is an optional feature, named **Digitization**
under Settings → **Features** (see
[Configuration → Features](../configuration.md#features)).

The **Digitization** section is on the page of every DVD / Blu-ray, CD, vinyl
record and cassette you own. Books, games, digital music and items you do not
own have no such section.

An item is in one of four states:

| State | Meaning |
|---|---|
| **Not digitized** | Not copied yet. Every item starts here |
| **Digitized** | Copied |
| **Digitized and checked** | Copied, and you have checked the copy |
| **Skipped** | You have decided not to copy it |

- **Mark as digitized** sets **Digitized** in one press. It leaves the note as
  it is.
- **More choices** opens a form with all four states and a note. Once a state
  or a note is recorded, it is named **Change**. While the form is open, the
  **Mark as digitized** button is hidden.
- **The note** is optional and holds up to 500 characters. You can keep one in
  any state, **Not digitized** included. To remove it, empty the field and press
  **Save**. A note that is too long is refused, and your text stays in the field.

**A box set is one item, so Digitized means every disc in it.** Shelf does not
track single discs. If one is missing, leave the set as **Not digitized** and
write "disc 2 missing" in the note.

**Two copies of one release are one item, with one state.** Two releases of a
film, such as the DVD and the Blu-ray, are two items, each with its own state.

Members and owners can set the state, here or for
[many items at once in Browse](browse-and-search.md#bulk-editing). Viewers see
the state and the note once there is one, and cannot change them.

To see what is left to copy, use Browse's
[Digitization filter](browse-and-search.md#which-stack-is-next).

**It is a record you keep by hand.** Shelf does not connect to your media
server or check that a copy exists. No scan or sync changes the state. Setting
it does not mark a film watched, and changes no rating, copy or tag.

If you sell the item or change its type to one without this section, Shelf
keeps the state and the note but stops showing and counting them. They return
if you change the item back.

### Set the state from a tag you already use

If you have tagged items `ripped`, for example, the tag stays as it is. A
member or owner can set the state for all of them in Browse:

1. Filter by the tag.
2. Scroll down until every match has loaded. **Select All** takes only the
   items that are loaded.
3. Press **Select**, then **Select All**, and check the number selected. On a
   phone or in a narrow window, press **Actions**.
4. In the bar, choose **Digitized** under **Digitization (every disc)** and
   press **Apply**.

Items that cannot have a state are left alone, and the message afterwards says
how many.

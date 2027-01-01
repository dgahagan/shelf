# Series

The **Series** page (under **Explore** in the nav) groups your library by series name, sorted by size, with
each volume's position and a cover strip. Each series also has
[its own page](#a-series-own-page), which lists the books you own, have on
your wishlist, or are missing. It is the fastest way to answer
"which Discworld am I missing?" Once you have started a series, it also says
[which volume is next for you](#your-next-volume).

![The Series page: each series with its volumes and your next one](../../screenshots/series.png)

Series names match when they differ only in the case of the letters A–Z or
in spaces at either end. So `Dune Saga` and ` dune saga ` are one series.
Names that differ in the case of an accented or non-English letter, such as
`Élan` and `élan`, are two series. To merge them, rename one onto the other
(see [Fixing series data](#fixing-series-data)).

Series can be turned off in Settings → **Features**. While it is off, an item
page still shows its series name and position as plain text, but the name is
no longer a link and the "you own N of …" read-out goes. Home's **Series**
shortcut goes too.

## What it shows

- **Series name**, count, and the covers you own in position order. The
  order is natural, as you would shelve them: 3.9 before 3.10, 44 before
  44a before 44b, and 1.5 between 1 and 2.
- **Gaps** — positions with no item are flagged when the numbering has holes
  (you have #1, #2 and #4). Only whole numbers count: `44a` fills 44, and
  `2.5` or `3.10` fill no whole position. [An omnibus](#an-omnibus) fills each
  volume it lists.
- **Complete** — mark a series finished so it stops nagging about gaps; the
  badge shows on the card.
- **Next for you** or **You are on** — the volume to read next, or the one you are
  reading, once you have started the series. See
  [Your next volume](#your-next-volume).
- **Synopsis** — write one inline, or **Fetch from Hardcover**. The fetch
  is offered for a book series only.
- **Unassigned** — a block at the bottom for items with no series at all
  (with the true count; these are not a series, just the remainder).
- **Search** — type in the search box and press **Search** to list only the
  series whose name contains what you typed, in any case. **Complete** and
  **Incomplete** then narrow the results further. The **Unassigned** block
  is hidden while a search is active. **Clear** shows every series again.

## An omnibus

One book can hold several volumes. List them in **Series #** on the book's edit
page: `8, 15, 19` for three volumes, or `1-3` for a range
([what you can type](items.md)). Lists you typed before Shelf could read them
count too.

- Every volume in the list counts as yours: in the gaps, in **you own N of …**
  on the item page, and in Hardcover's list. If the omnibus is on your wishlist,
  each volume reads **On wishlist**.
- The omnibus is still one item with one status. When you finish it, you have
  finished all its volumes.
- It stands at its first number, in the order and for
  [your next volume](#your-next-volume). After you finish `8, 15, 19`, the next
  volume is #9. When you get to #15 later, it is passed over.
- An omnibus you have not read is suggested for each volume in it.
- The badge on the **Series** list changes at the next **Refresh**, as for any
  other change.

## Where a scanned book's series comes from

A scanned book gets its series and volume from Hardcover, when Hardcover is
connected and knows them. For a German book, the Deutsche Nationalbibliothek is
asked next, and it needs no key. A printed book often names only the publisher's
paperback line there, such as "rororo 24305". That is not a series, so Shelf
leaves it out and looks at the e-book of the same book instead.

- When the editions name different volumes, Shelf sets no series.
- Shelf drops the words German publishers put around a name: "Ein Fall für Tommy
  Bergmann" becomes "Tommy Bergmann", as on Hardcover. The two sources can still
  name one series differently. See [Fixing series data](#fixing-series-data).
- Books you scanned before stay as they are, because
  [Fetch Missing Series](#books-you-added-before-connecting-hardcover) asks
  Hardcover only.

## Your next volume

Once you have finished, paused or are reading a volume, the card and the series'
own page say where you are:

- **You are on: #2** — the volume you are reading. If you are reading several,
  it is the furthest one. If you are reading none, it is a volume you paused,
  until you finish a later one or the same one in another format.
- **Next for you: #3** — the first volume after the furthest one you have
  reached. A volume you skipped earlier on is not suggested. One you marked
  **Did not finish** is passed over. For a film that status is called
  **Stopped watching**, and for a game **Dropped**.
- **#3 is missing** — the next number is not in your library, so the volume
  shown comes after a hole.

When the volume shown is not on your shelf, **(Wishlist)** or **(Not owned)**
follows its title. When you have the same number twice, a copy you own is named
before one on your wishlist.

On the series' own page, **Add to Up Next** puts the volume shown in
[your Up Next list](home.md#your-up-next-list). The button is not there while
the volume is in progress.

Books, films, video games, board games and jigsaw puzzles are counted separately, so a film never
follows a novel. Audiobooks, ebooks, comics and manga count as books. The line
has room for one volume: Shelf looks at your books first, then films, video games,
board games and jigsaw puzzles. Music and magazines have no reading status, so they are never
suggested.

This follows your own reading status, so each member sees their own next volume.
A private volume you cannot see reads as missing. Volumes without a number are
left out. When you have read everything up to the last volume in your library,
nothing is shown.

When you press **+ Wishlist** and the new volume may change the line, the line goes
away. The right volume shows the next time the page loads. The line with the numbers of
owned and possibly missing volumes goes away after every such add, for the same reason.

## With Hardcover connected

Hardcover knows how many books a series has. **Check completeness** compares your
shelf against Hardcover's list.
Hardcover is a book database, so the check is offered only for a book
series. That is a series with at least one book, audiobook, ebook, comic or
manga in it. A series of games alone has no **Check completeness** button. A
franchise with both games and novels keeps the button, and Hardcover's list
then covers its books. Only the books are compared with that list, so a game
never fills a novel's place. On the Series page, the volumes you don't own
then appear under the card, each with a **+ Wishlist** button. On a
[series' own page](#a-series-own-page) they show without a click, from the
list the last check stored. This is the feature that turns a wishlist into a
completion list. Shelf reads the first 1,000 entries of a series. When a series
fills that limit, the result says that it may have more, and the series gets no
**Complete** badge by itself, also when you own all of those entries.

You may hold such a volume already, for example under another series name or on your
wishlist under another title. Then **+ Wishlist** adds nothing. It says **Already in your
library** and shows a link to your item in its place. For a volume whose Hardcover book
you own or want under another series name, the link is there from the start.

A volume counts as yours when it matches Hardcover's book ID or its title,
or, failing both, the **series position** you gave it, so a translated
edition or a volume added by ISBN scan is still found. Each of your books
fills one position at most, and [an omnibus](#an-omnibus) one for each volume it
lists.
When [buy links](wishlist-and-store-mode.md#buy-links) are set up, each
missing volume also carries Bookshop.org and Amazon search links that use
your own affiliate tags.

### Books you added before connecting Hardcover

A scan asks Hardcover for the series once, at that moment. Books you added
earlier, or imported, keep an empty series. The library's owner can fill them
in: Settings → **Data** → **Maintenance** → **Fetch Missing Series**. It looks
up each book that has an ISBN and no series. A series or number you entered
stays as it is, and a book Hardcover doesn't know, or lists in no series, is
left alone.

- **It is slow.** 1,000 books take about half an hour. Keep the page open until
  the lookup ends. What it found is saved as it goes.
- **Stop** ends it early. The next lookup goes on after the last book that got
  an answer, then takes the earlier ones. After a restart of the server it
  begins at the first book again.
- It also ends by itself when Hardcover refuses the token, asks Shelf to slow
  down, or does not answer five times in a row. Start it again later.
- The details list says **skipped** for a book you changed while the lookup ran,
  such as one you gave a series yourself. Your change stays.
- Each library runs one lookup at a time. If you switched libraries in another
  tab, reload Settings first.
- A book you took out of a series can get it back, because Shelf cannot tell it
  from a book that never had one. It then gets the [tags of the
  series](#tags-for-a-whole-series) again, but not one you had removed from it.
- If such a book still has its old number, the number stays, also beside the
  new series name. You can correct it on the item page.

## A series' own page

Each series has its own page. To open it, click the series name on an item
page, or the series name on a card on the Series page. **All series** takes
you back. The page has the same covers and actions as the series' card. It also
has the **Add to Up Next** button for [your next volume](#your-next-volume), which
the card does not have.

After a completeness check, the page lists every book in Hardcover's list
for the series. Each book has a label: **Owned**, **On wishlist** or
**Missing**. A missing book has a **+ Wishlist** button. When
[buy links](wishlist-and-store-mode.md#buy-links) are set up, it also has
its store links.

The list is the one stored by the last **Check completeness** or **Refresh**.
The page shows it without asking Hardcover again. Shelf works out the labels
each time the page loads, against your library as it is then. So when you
scan a missing book, it reads **Owned** the next time you open the page, with
no new check. The page's **N missing** badge counts the same list, so the
two always agree. On the **Series** list, a card's badge keeps the count from
the last check until you press **Refresh**.

- A row names the people who wrote the book. Hardcover also lists translators,
  narrators and editors; Shelf leaves them out, unless nobody else is named.
- Omnibus editions and box sets are left out.
- **Refresh** asks Hardcover again and stores the new list. The button reads
  **Check completeness** while no list is stored.
- The button shows only for a book series, as on the card. A series of games
  alone has no button, but a list stored by an earlier check still shows.
- A series checked before the upgrade that added this page shows its counts
  but no list. Press **Check completeness** once to fill it in.
- Without Hardcover connected, a stored list still shows, but there is no
  button.
- The labels follow what you can see. A private item you cannot see reads
  **Missing** for you.
- A viewer can press **Refresh** too. The answer shows on their screen, but
  Shelf stores nothing. The next load shows the library's stored list again.

When you rename the series on its page, you land on the page for the new
name. When you remove all its books, you land on the Series list.

## Tags for a whole series

You can give a series [tags](items.md) of its own, on
[the series' own page](#a-series-own-page), under **Tags for this series**.
Members and owners can change them; a viewer sees them as links.

- **A book that joins the series gets these tags**, however it joins: by a scan,
  an import, a sync, the edit page or **Set series** in Browse. Films and games in
  the series get them too, and so does a book on your wishlist.
- From then on they are ordinary tags of the book. If you take one off the book, the
  series keeps it. If you take one off the series, the books keep it.
- **Books that are already in the series do not change by themselves.** Press
  **Add to N books** to give them the tags. The number counts the books that lack
  at least one. Shelf asks first, and there is no undo. The button means every
  book, so it also adds a tag that you took off one of them earlier.
- To take a tag off many books again, search for the series in Browse, select
  the books and remove the tag in the bar at the bottom.

A few cases to know:

- Saving a book again in the same series, or changing only its number, gives it
  nothing. Neither does restoring it from Trash.
- **A sync does not bring back a tag you removed from a book**, also when it puts
  the book in the series again. If you put the book in the series yourself, it
  gets all the tags. Shelf remembers only what you remove after the upgrade that
  added this.
- **Renaming the series** keeps its tags. When you merge it into a series that
  has tags, the books that move get those, and the tags of the old series go.
  Shelf says so before you press **Merge into**.
  When the other series has none, it takes over the tags, and no book changes
  until you press the button.
- **Remove all books**, or moving the last book to another series, drops the tags
  of the series. The books keep theirs.
- **Audiobookshelf, Komga:** keep the same series name there and in Shelf. After a
  rename in Shelf only, the next sync can put the books back under the old name,
  and that series has no tags. Kavita does this only when the series gets a new name there.
- Importing a [portable archive](import-and-export.md#portable-archive) and merging
  duplicates give no book the tags of its series: the records bring their own.
- While Series is turned off in Settings → **Features**, a book that joins gets
  nothing.

## Default location for a series

If all volumes of a series stand in one place, you can set that place once. On
[the series' own page](#a-series-own-page), choose it under **Default location**
and press **Save**. Members and owners can do this. The list is there once your
library has a [location](locations.md).

- **A book that joins the series gets this location, if it has none.** "Joins"
  means the same as for [tags](#tags-for-a-whole-series). A location you chose for
  the scan, or in the form, stays.
- **No book moves.** Setting, changing or clearing the default changes only what
  happens to the next book. To move the books already there, search for the series
  in Browse, select them and set the location in the bar at the bottom.
- If you clear the location of a book in the same save that puts it in the series,
  it stays without one.
- **A book on your wishlist gets it when you buy it**, that is, when Shelf marks it
  as owned. Until then it gets none. A location you choose then, or saved with the
  wish, stays.
- **E-books, digital music and items that came from Audiobookshelf, Komga, Kavita or RomM
  get none.** They are files, and a location would give them a physical copy.
- **Renaming the series** keeps its default location. When you merge it into a
  series that has one, that one stays, and the books that move and have no location
  get it. When the other series has none, it takes over the default, and no book
  moves.
- Deleting the location, **Remove all books** and moving the last book to another
  series clear the default.
- The [portable archive](import-and-export.md#portable-archive) carries it.

## Watching for new volumes

With Hardcover connected and **Release radar** on (Settings → Features), Shelf
can tell you when a new book in a series is announced.

- **Watch for new volumes** — a button on each book series card (members
  and owners). A book series has at least one book, audiobook, ebook, comic
  or manga in it. It reads **Watching** once the series is watched; press it
  again to stop. Viewers see a **Watching** badge instead.
- A series of games alone has no **Watch for new volumes** button. If such a
  series was watched before, its button still reads **Watching**, and
  pressing it stops the watch.
- **Watch all complete series** — a button in the Series page header that
  watches every series whose last **Check completeness** found nothing
  missing. A series that has never been checked is not included, so run the
  check first. A series with no books in it is skipped. A series whose
  stored list is damaged is skipped too, until it is checked again. Nothing
  is watched automatically.
- **Not found on Hardcover** — shown under a watched series' name when
  Hardcover has no series by that name. Rename the series to Hardcover's
  spelling to fix it.
- **Upcoming releases** — a link in the header to a page listing every
  announced volume in the series you watch, by date, with undated ones last
  (*announced — date TBA*). Members and owners can **+ Wishlist** a volume, **Dismiss**
  it, or **Stop watching** its series. A volume you own or have on the
  wishlist is not listed. The page shows 500 volumes at a time, with
  **Previous** and **Next** links below the list for the rest.
- **The daily digest** — once a day Shelf asks Hardcover about your watched
  series and sends one notification listing newly announced volumes and any
  coming out within the week. It goes to each owner and member of the
  library who has their own notification URL (Account → **Notifications**),
  and to the server-wide URL on Settings → Library → Lending only when a
  server admin owns or is a member of the library. Viewers get none. On a
  server with more than one library, the title names the library. It is written
  in [its reader's language](lending.md#the-language-of-a-message). With no
  URL that applies, the page still fills in. Owners and members also see
  new volumes in [the notice bell](home.md#the-notice-bell) for 14 days, with
  or without a URL. The number of
  series checked per day is set in Settings → Integrations → Hardcover →
  **Release radar**; with more watches than that, they are checked in turn
  over several days. When Shelf refuses to save that number, the reason is
  directly above **Save**, and what you typed stays.

Announcements come from Hardcover. If none is found for a series, that does
not mean nothing is coming — Hardcover may not list the next volume yet.

## Fixing series data

Metadata sources disagree about names ("The Expanse" vs "Expanse") and
leave you with two cards for one series. On the card, or on the series' own
page, open the **⋮** menu:

- **Rename series** — renaming onto an existing name **merges** the two.
  The box reads **Merge into** when the name you type matches an existing
  series by the rule at the top of this page. What happens to the tags is under
  [Tags for a whole series](#tags-for-a-whole-series).
- **Remove all books** (disband) — clears the series from every item in it
  (items stay). **Fetch Missing Series** can
  [fill these books again](#books-you-added-before-connecting-hardcover).
- Per-item position and name are edited on the item page or in bulk from
  Browse (**Set series**).

## Tips

- Series are free text — there is no master list, so spelling is the key.
  The rename autocomplete helps you land on the existing name.
- Comics and manga work fine; numbering is the volume.
- A series with one item is still a series — useful as a placeholder once
  you've added the first volume and wishlisted the rest.

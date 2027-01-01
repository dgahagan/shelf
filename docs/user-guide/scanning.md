# Scanning

The **Scan** tab is where items enter Shelf and where most day-to-day actions
happen. One barcode field, one mode selector, and a strip of recent scans —
plus title search and **Add by hand** for the things a barcode cannot reach.

![Scan in Lookup mode: three scanned books, each with its location](../../screenshots/scan-lookup.png)

## Input methods

**Phone or tablet camera.** Tap the camera button. Shelf picks the decoder
for the device — ZXing on iOS Safari and on desktops and laptops (a mouse or
touchpad as the main pointer, so a webcam), html5-qrcode on Android and other
touch devices — and
reads EAN-13, EAN-8, UPC-A, UPC-E and Code 128 copy labels
([Copy labels](labels.md)). Requires HTTPS (the default, or a TLS reverse proxy in front) and a
one-time camera permission. Hold steady about 10–15 cm away. When a barcode is read,
the camera shows the result over the viewfinder.

**USB or Bluetooth barcode scanner.** Any scanner that types the barcode and
sends Enter (the default for nearly all of them) works: open the page and scan
away. No camera involved, no configuration. You can scan straight after you press
any button, such as a mode, **Start audit** or a star, and after you change a
list such as **Location** or **Borrower** with the mouse. There is no need to
click first. After **Start audit**, wait until the page shows the audit: a scan made
before that is not part of it.

Click into the barcode field before you scan in these cases:

- You are in the title search. The code would be typed there.
- A list still has the focus, because you chose with the keyboard or left the
  choice as it was.
- The code starts with a small `s` or `b`, as a copy barcode of your own might.
  Outside a field those two keys open Scan and Browse.

In **Default tags** or a field of a card or form, an ISBN, EAN, UPC or Shelf's own
copy label is taken as a new scan, and the field keeps its text. Shelf knows such a code by
its check digit or form. Any other code, such as an eight-digit one or a copy barcode
of your own, stays in the field as text. The barcode field of **Add by hand** keeps what you
scan there.

You do not have to wait for a result before the next scan: see
[Scanning faster than Shelf answers](#scanning-faster-than-shelf-answers).

**Keyboard.** Type an ISBN-10, ISBN-13 or UPC. Send it with Enter or with the
**Scan** button beside the field. On a phone, the button is the way to send a
typed code. On a narrow screen it wraps below the field.

On a phone, the barcode field on Scan and [Shelf Fill](shelf-fill.md) opens the
number pad. The **Full keyboard** button beside it switches to letters, for an
ISBN-10 ending in X or a copy label, and **Number pad** switches back. The
choice is remembered on that device for both pages. A hardware barcode scanner
is unaffected.

## Scanning faster than Shelf answers

With a hardware scanner or typed codes, you can scan the next item while Shelf
is still looking up the last one. Shelf sends the scans one at a time, in the
order you made them. A line under the barcode field says how many are waiting,
such as *2 scans waiting*.

Each scan keeps the settings it was made with: the mode, location, media type,
borrower, tags and the rest. If you change one while scans are waiting, only
later scans use the change. Scanning the same barcode twice counts as two scans.

The camera works differently: it reads one barcode, shows the result, and waits
for you to go on. [Shelf Fill](shelf-fill.md) works the same way as this page.

### Scans that were not sent

Sometimes a scan gets no result card: the connection drops, Shelf reports an
error, or your sign-in has expired. Its code then goes into a list under the
barcode field, headed by a count such as *1 scan not sent*. Scans behind it
still go out, unless you are signed out or the page is open for another person
or library: then they join the list too. A scan that did get a card is never listed, even if the card says
**Not found** or shows an error.

- **Send again** sends every code in the list, in order, after any scans still
  waiting. Each one uses the settings it was scanned with, not the ones on the
  page now.
- **Discard** empties the list. Nothing is sent.

If your sign-in has expired, the message is **You are signed out. Sign in and
try again.** and a **Sign in** link appears above the list. Sign in, open the
page again and choose **Send again**. If the browser cannot store the list, the
link opens a new tab instead: sign in there, then come back to the first tab and
choose **Send again**.

**Add** on a title search result and **Add by hand** also keep the page when your
sign-in has expired, whether or not the browser can store the list. They show the
same message, nothing is added, and what you typed stays. An item added this way
does not go into the list, so if no scan is in it, you see only the message and no
link. Sign in in another tab, come back and add the item again. The **Sign in**
link that comes with a listed scan usually opens in the same tab, and then the text
you typed is lost.

A title search or a change of shelf does take you to the sign-in page. Only if the
browser cannot store the list, and a scan in it is still unsent, do they show the
message instead, and the page and the list stay.

Sign in as the same person, in the same library. If you were
[reading as someone](users-and-roles.md#reading-as), switch to them again too: a
new sign-in starts as yourself.

A page belongs to the person and the library it was opened for. If someone else
signs in on another tab, or you switch library there, this page files nothing
more: no scan, no camera scan, no pick from a card and no added title. Shelf says
**This page is open for another person or library. Nothing was saved.** The page
stays, and a typed scan goes into the list with the ones behind it. You can then:

- sign in as that person in that library again, come back and choose **Send
  again**; or
- reload the page and scan the codes again, to file them as you are now. The list
  is then kept in this tab for the other person. If the browser cannot store the
  list, reloading loses it, and the page says so.

A camera scan is not put in the list. When you are signed out, its result says so
and has the same **Sign in** link. Scan that code again after you sign in. The same
goes for a camera scan refused because the page is open for another person or
library. When no scan on the page is unsent, that message also says **Reload the
page to go on as you are now.** Do that, then scan the code again.

If the connection dropped, Shelf may have acted on the scan even though you saw
no answer. Send again is then the same as scanning the item a second time. In
**Add** mode, for example, an item that was added the first time shows as a
duplicate and is not added twice.

The list survives a reload, and signing in again, in the same browser tab. Scans
that were still waiting join it. Shelf never sends the list by itself after a
reload; you choose **Send again** or **Discard**. Scan and Shelf Fill each keep
their own list, and you see it only in the library, and as the person, it was
made for. If the page reloads because **Reading as** was changed in another tab, a
message says that the list is kept. It is gone when you close the tab. If the browser blocks or runs out
of storage, a reload can lose it too.

## Check before adding

Shelf adds what a barcode names at once. If you would rather see it first, tick
**Check before adding** below the barcode field. It is there in **Add** and
**Wishlist** mode, it is off until you tick it, and this device remembers it.

A scan then shows a card with what Shelf found: the cover, title, author,
publisher, year, type and code, and the location, tags and status it would get.
(In **Wishlist** mode it names no location, as the page has no location field there.)
If Shelf filed it as another type than you picked, the card says so. If TMDb, IGDB,
MusicBrainz or BoardGameGeek did not answer, the card names it, so you can cancel and
scan again later. A CD, record or cassette has a picture when MusicBrainz says that
there is a front cover. If there is none, or it does not load, the card shows a **?**.
**Nothing is added until you press Add.** Shelf does not look the item up a second time, so you
get what the card shows. The card does not list what a book gets because it joins a
series: the [tags of the series](series.md#tags-for-a-whole-series) and its
[default location](series.md#default-location-for-a-series).

- **Add** adds it, or puts it on your wishlist if you scanned in **Wishlist** mode.
- **Cancel** removes the card. Nothing was added, and the scan is not in **Recent
  scans**.

You can go on scanning while cards wait. Each card keeps the mode, location, tags
and status its scan was made with, even if you change them. A line below the
switch says how many are waiting, such as *2 scans waiting for Add*. A scanner's
Enter never presses **Add**. Scanning a barcode again does not answer its card
either: it brings a second one.

A waiting card is good for two hours. After that, **Add** asks you to scan the
item again. **Reloading or leaving the page drops the cards that wait.** Changing
the mode does not.

These scans show the card:

- a new item of any type: a book, film, game, record or board game. For an
  [older book](#legacy-price-point-book-barcodes) it comes once you have typed the
  five digits;
- something on your wishlist, scanned in **Add** mode. **Add** marks it as owned;
- something in Trash. **Add** brings it back as it was.

These do not, because there is nothing to check or the card asks already:

- something you own: you see the existing item, as always;
- a card with a choice, such as several films, records or board games, or *Is this
  the book in your hand?*. What you pick is added at once;
- a new magazine issue, which has a form of its own to confirm;
- a barcode that was not found;
- **Add** on a [title search](#title-search-no-barcode) result, and **Add by hand**;
- every other mode, and [Shelf Fill](shelf-fill.md).

**With the camera**, the result over the picture has **Add** and **Cancel** too.
**Cancel** starts the camera again. **Scan Next** also does, and leaves the card
waiting in the list below.

## Sounds

A scan plays a short sound when Shelf has answered, so you can scan along a
shelf without looking at the screen:

- **One short note:** done.
- **Two notes:** look at the screen. It may be a duplicate, a choice for you
  to make, a card that waits for [Add](#check-before-adding), an item that is in Trash, or a copy that has left.
- **Three falling notes:** it failed. Shelf found nothing for the code, refused
  it, or did not answer. A code that got no answer is listed under the barcode
  field (see [Scans that were not sent](#scans-that-were-not-sent)).

They play for the camera, a hardware scanner and typed codes alike. The
**Sounds** box beside the camera button turns them off on this device. It
covers Scan and [Shelf Fill](shelf-fill.md) together. Turning it on plays a
sample.

A phone on silent may stay silent. A browser allows sound only after you tap or
press a key on the page, so the first scan after opening it can be silent if
you have touched nothing yet.

## Scan modes

The mode is sticky — set it once and scan a pile. With Lending turned off in
Settings → **Features**, Scan offers no **Lend** or **Return** mode, and a
device last left in one of them opens in **Add**.

| Mode | What happens on each scan |
|---|---|
| **Add** | Look up metadata, download the cover, add the item as owned. To see it before it is added, tick [Check before adding](#check-before-adding). Scanning a barcode you already own shows the existing item instead of duplicating it — whatever the media-type dropdown says. If a barcode belongs to something you own and to a wish, **Auto** answers with the one you own (see [Media types](#media-types)). Scanning something on your wishlist marks it owned, takes it off the wishlist (*Now owned*) and puts it on the location you chose; with none chosen, it keeps the location saved with the wish, or gets the [default location of its series](series.md#default-location-for-a-series). Adding it from a [title search](#title-search-no-barcode) does the same. Scanning something you deleted brings it back from Trash (*Restored from Trash*) rather than adding a second record. It comes back as it was, except that an item you did not own becomes owned and goes on the location you chose. A dropdown pick the barcode contradicts is corrected rather than obeyed (see [Media types](#media-types)) |
| **Wishlist** | Same lookup, but the item is added to your wishlist, not as owned. A [title search](#title-search-no-barcode) result you add goes on the wishlist too. An item already in your library is left as it is |
| **Lend** | Pick a borrower first; each scan checks that item out to them. Optional due date |
| **Return** | Each scan checks the item back in, whoever had it |
| **Move** | Pick a location first; each scan relocates the item there. A copy's own label moves that exact copy. An item's ISBN or UPC moves only its primary copy, and the card says when other copies stayed where they are. A wishlisted item is moved but stays on the wishlist. To work along a shelf putting things away in order, use [Shelf Fill](shelf-fill.md) instead — it keeps the shelf selected and numbers each scan's position |
| **Inventory** | Pick a location and scan what is physically there: each scan confirms the item, or moves it here. **Start audit** first to get a report — scans then count from any device, survive a reload, and **Finish audit** lists what was found, moved, seen elsewhere, on loan, missing and unexpected. See [Audits](audits.md). Counts *copies*, not records — see [Auditing a shelf with more than one copy](#auditing-a-shelf-with-more-than-one-copy) |
| **Lookup** | Read-only: tells you whether the item is in your library (and where, and whether it's lent out). Changes nothing |
| **Quick Rate** | Marks the item finished with today's date — Watched for a disc, Played for a game, Read otherwise — then shows your star rating on the result card, so you can rate it with the item in hand. If you had not started it, today is its start date too. Scanning an item you have already finished changes no date, so a rescan to rate it keeps the day you finished. Leaving the stars alone keeps any rating you already gave it |

The Scan tab is for members and owners; viewers don't see it.

### Scanning an item that is in Trash

**Lend, Return, Move, Inventory, Lookup and Quick Rate never act on an item in
[Trash](items.md#trash).** The card says *In Trash since* the date it was
deleted, with an amber **in Trash** badge, and nothing else happens: no loan,
no move, no rating, no inventory mark (an open audit lists the scan under
*Unexpected*). A **Restore** button on the card brings
the item back, and the card turns into *Restored from Trash*; scan it again to
lend, move or rate it. Both scans appear in Recent scans.

**Add** and **Wishlist** show the same card when no source knows the barcode and
something in Trash has it. An e-book or audiobook in Trash does not count when you
scan a printed book. An item that was not marked owned comes back that way;
if you have it now, scan it again after **Restore**. For a picked Board Game or
Jigsaw Puzzle, an item of that same type gets the add-by-hand form instead, which
brings it back and marks it owned.

### When a print and a digital edition share an ISBN

An ebook or audiobook can carry the same ISBN as the printed book. Lend,
Return, Move, Inventory, Lookup and Quick Rate then use the printed one. If
only the digital edition is catalogued, they use that. Shelf Fill follows a
different rule, because it puts an object on a shelf. See
[Shelf Fill](shelf-fill.md#what-each-scan-does).

### Auditing a shelf with more than one copy

A book can exist as two physical objects — you bought a second, or you merged
two duplicate records that were filed in different rooms. Shelf tracks those
separately, and both Inventory and the [audit report](audits.md) count them:

- **The audit expects an item on a shelf if any of its copies is there**, not
  only the one Shelf considers primary. A copy in the Loft is expected in the
  Loft even though the record also has a copy in the Office.
- **Two copies of one book on the same shelf are one line with a count**
  ("(2 copies)"). An ISBN cannot tell two identical books apart, so neither
  can the audit — scanning either one by its ISBN marks the book accounted for
  on that shelf.
- **A scanned [copy label](#scanning-a-copy-label) confirms that copy only.**
  Scan copy 2's label and copy 2 is *Found*; copy 1 on the same shelf stays
  *Missing* until its own label (or the book's ISBN) is scanned.
- **Scanning a multi-copy book at a shelf where none of its copies live
  reports rather than moves.** You get "Copies at Office and Loft; none here."
  and nothing is changed. The barcode says *which book*, never *which copy*, so
  guessing would silently move a copy out of the room it is actually in.

A book with only one copy still relocates on a scan, as it always has — there
is only one object the scan can mean. **Lookup** mode names every room a copy
is in, for the same reason.

### Scanning a copy label

A [copy label](labels.md) (`SHF-000012`, or any barcode you gave a copy by
hand) names one copy, so the modes that care about *where a copy is* act on
that copy:

- **Inventory** confirms the copy if it is at the audited location — *Copy 2
  confirmed at Loft* — and otherwise moves **that copy** there — *Copy 2 was at
  Office, updated to Loft* — however many copies the item has. The label
  settles the question the ISBN cannot.
- **Move** moves that copy only — *Copy 3: Loft → Office*. Moving the copy
  marked primary moves the item's location with it; moving any other copy
  leaves the rest where they are.
- **Lookup** names the copy and its place — *Copy 2 · Loft*.

An Inventory or Move scan of a label also clears that copy's
[missing mark](audits.md#the-missing-mark), if it had one — the copy is in your
hand.

**Lend**, **Return** and **Quick Rate** act on the item, as with its ISBN: a
loan is of the book, not of one physical copy. **Add** and **Wishlist** report
the item you already own, without any metadata lookup. A label whose copy is in
Trash shows *Copy N is in Trash* with a link to the Trash page, where the copy
is restored.

**The label of a copy that has left** only tells you so, in every mode and in
[Shelf Fill](shelf-fill.md). The card says what happened and when, such as *Copy
#2 was donated on 2026-12-20*, with an amber **no longer here** badge. Nothing
else happens: no loan, no move, no rating. An Inventory scan in an open audit is
listed under *Unexpected*. If the copy is back in your hands, open the item from
the card and press **Put back** — see [When a copy leaves](items.md#when-a-copy-leaves).

A copy barcode is matched exactly as typed, before Shelf treats a scan as an
ISBN or UPC. The match is case-sensitive: a scanner sends `SHF-000001` as
printed, but `shf-000001` typed in lower case finds nothing. One case is not covered: a *hand-typed* copy barcode that looks
like a 12- or 17-digit legacy book barcode is read as one first. Generated
codes never have that shape.

## Default tags

To file a whole pile under one heading — a stack of cookbooks, a box of
signed copies — type it once in **Default tags** before you start. The field
sits below the barcode field in **Add** and **Wishlist** modes, and every item
those modes file from then on gets the tag.

- **Several tags:** separate them with `;` — `Cookbook; Signed`.
- **New names are fine.** A tag that does not exist yet is created, as a
  global tag, on the first successful add. There is no trip to Settings.
- **It is sticky per device**, like the mode and location: it is still there
  after a reload, until you clear it. A phone and a laptop keep their own.
  Renaming or deleting a tag in [Settings](settings.md#tags) does not change
  what a saved field holds — the next add creates the old name again, so
  retype the field after a rename.
- **Suggestions follow the media type.** The field suggests your own tags
  that suit the selected type, plus a few starter ideas for it (Cookbook,
  Signed, First edition… for books). A type's starters stop showing once you
  have a tag of your own scoped to that type. With **Auto**, everything is
  suggested.
- **Only an item filed now is tagged:** a new item, a wishlist add, or an
  item a scan brings back from Trash. A duplicate is never tagged — Shelf
  would be editing an item you did not just file. Nor is a wishlist item that
  an add marks as owned.
- It carries through everywhere an Add can finish: the [legacy-barcode
  follow-up](#legacy-price-point-book-barcodes), the choice of music
  [pressings](#media-types), [title search](#title-search-no-barcode), and the
  [Add by hand](#add-by-hand) form — including the one a failed scan offers.

Tags are applied on the item page or its edit page, or in bulk from
[Browse](browse-and-search.md#bulk-editing), and an owner renames, scopes and
deletes them in [Settings](settings.md#tags).

## Default reading status

Started a stack, or cataloguing a shelf you have already read? Pick it once in
**Default status**, just below Default tags, and every item **Add** or
**Wishlist** files from then on takes that status — no second edit per item.

- **Choices:** None, or any of the five statuses. **The words follow the
  media type**, as on the item page: Want to Read / Reading / Paused / Did
  not finish / Read for books, Want to Watch / Watching / Paused / Stopped
  watching / Watched for discs, Want to Play / Playing / Paused / Dropped /
  Played for games. Under **Auto** it shows neutral words (Want to / In
  progress / Paused / Did not finish / Finished) until the scan says what
  the item is.
- **Disabled where it would do nothing:** in every mode other than Add and
  Wishlist, and for a type with no reading status (music, magazines…). Under
  Auto a scan that turns out to be one of those files with no status.
- **It is sticky per device**, like the mode, location and default tags.
- **Only an item filed now takes it:** a new item, a wishlist add, or an
  item a scan brings back from Trash *that has no status of its own*. A
  restored item that already had one keeps it. A duplicate never changes,
  nor does a wishlist item that an add marks as owned.
- **No dates are recorded.** Setting Read here does not stamp a finish date.
  The item's history gets a read with no dates; set them on the item page
  if you want them.
- It carries through the same places default tags do: the [legacy-barcode
  follow-up](#legacy-price-point-book-barcodes), [title search](#title-search-no-barcode),
  and the [Add by hand](#add-by-hand) form.

## Title search (no barcode)

Below the barcode field, **Title search** covers the things barcodes miss —
pre-ISBN books, retro game cartridges, discs with a scuffed UPC:

- **Books** — Open Library search; pick an edition from the results and add
  it directly. The preferred language set in Settings → Library → Collection
  ranks matching editions first. Year, publisher, cover and ISBN on a card are
  those of one edition. **Add** looks the book up by that ISBN. Open Library sometimes
  has two records for one ISBN, and then the year or the cover can differ from the
  card. If the book is older than this edition, the card also says
  when it was **First published**; that year is not stored.
- **Movies and TV** — TMDb title search (needs a TMDb key). Results come in
  two groups, **Films** and **TV series**. A film you add gets its director
  and runtime too. A series row has a **Seasons** button instead of **Add**:
  it opens that series' seasons, each with its own **Add**, and a last row
  that adds the whole series. A season files as a DVD with the season's year,
  synopsis and poster; a whole series files as *Name (TV series)*. If TMDb
  lists no seasons for a series, the panel shows only the whole-series row;
  it says so only when TMDb has no such series.
- **Video games** — IGDB title search (needs IGDB credentials); filter by
  platform for "Super Mario Bros." ambiguity. The same goes for scanning:
  choose the platform **before** you scan, and Shelf searches only that
  platform's games.

There is no title search for **jigsaw puzzles**: use [Add by hand](#add-by-hand).

An empty result box tells you *why* it is empty, in the same words the scan
card uses: a rejected key, a provider that is rate-limiting us, a provider that
answered with a server error, or a provider Shelf could not reach at all.
A movie search that TMDb refused, or whose answer Shelf could not read, shows
the server-error notice too. The two groups are separate searches, so a
failure in one shows its notice in that group and leaves the other's results
in place. "No books found for …" now means only what it
says — the provider answered and genuinely had nothing.

An item added from the results takes the [default tags](#default-tags) and
the [default reading status](#default-reading-status) set on the card. It goes
on the location, and a video game gets the platform, that is chosen when you
press **Add**. You can change them after the results appear.

As soon as you press **Add**, you can scan the next item without clicking first. If
you had half typed a code in the barcode field, the scan replaces it. While the
camera is open, and after a camera scan, Shelf does not put the cursor in the barcode
field, so that a phone's keyboard stays closed. A hardware scanner works then too.

**In Wishlist mode, a result you add goes on your wishlist**, not in as owned.
An item you already have is left as it is. What counts is the mode the page is
in when you press **Add**.

**If the item is on your wishlist, adding it in Add mode marks it owned** and
puts it on the chosen location, as a scan does.

How Shelf recognises an item you already have depends on the type:

- **A book** by its ISBN, so another edition is a separate item.
- **A film, a series or a video game** by its title, and a game by its platform
  too. If both have a year and the years differ, it may be another title. Shelf
  then changes nothing, adds nothing, and the card reads *On your wishlist*. If
  it is the one you wanted, open the item's edit form and tick **I own this
  item**.
- **A board game** by its BoardGameGeek entry, and only when the item you have
  has no barcode saved.

Adding a book that is in [Trash](items.md#trash) from the results brings it
back. In Wishlist mode it returns to the wishlist, unless you owned it. A film,
series, video game or board game in Trash is not brought back: adding it by
title makes a new item. Restore it from Trash instead, if you want the old one.

## Add by hand

Nothing needs a barcode. **Add by hand** is a panel on the Scan page, below
title search, and a title is the only field it requires. Everything else is
optional and editable afterwards from the item page.

Open it with the **Add by hand** button, or go straight to `/scan?add=manual`.
It is available in **Add** and **Wishlist** modes; arriving by the link from
anywhere else switches you to Add mode so the panel is there when you land.

- **Media type** is yours to choose — every type Shelf supports, including
  the music formats and magazines. There is no "Auto" here: that means
  "detect it from the barcode", and there is no barcode to detect from.
- With the type **Magazine** the panel asks for the publication, volume, number and
  date instead, while Periodicals is on. See
  [Add an issue by hand](periodicals.md#add-an-issue-by-hand).
- **ISBN or barcode** is optional. Type one and Shelf files it correctly on
  its own — an ISBN goes in the ISBN column, a UPC in the UPC column.
- **Wishlist mode** works here too: switch the Scan page to Wishlist and what
  you add by hand goes on the wishlist rather than the shelf.
- The **creator field** renames itself to match the type — Author(s) for
  books, Developer for games, Director for discs, Artist for music and
  jigsaw puzzles.
- The **platform** picker appears only for video games, and **Pieces** only for
  jigsaw puzzles. A puzzle's publisher is called **Brand**.
- The card's [default tags](#default-tags) and [default reading
  status](#default-reading-status) apply here too.

As soon as you add the item, you can scan the next one without clicking first. This
also works while the camera is open and after a camera scan; Shelf then leaves the
barcode field alone, so that a phone's keyboard stays closed. The panel keeps what you
typed. To add another item by hand, click into **Title** first.

Five ways in, all landing on the same panel:

1. The **Add by hand** button on the Scan page itself.
2. **Add by hand** in Home's quick actions.
3. The button on an empty **title search** — it carries what you typed
   through as the title. A provider *failure* deliberately does not offer it:
   a rejected key is not a missing book, and hand-typing what a working key
   would have fetched is the wrong repair.
4. The button on the card you get when the scan box cannot read what you
   typed — which is what happens when you type a **title** into it.
5. **Add another like this** on any item's page, which prefills the author,
   publisher, year, type, platform, series and location from that item.

A scan that finds a valid barcode no provider knows still opens the same
form in place on its result card, as it always has.

What you type is checked before it's stored: an ISBN whose check digit
doesn't add up, a location that no longer exists, or a game platform that
isn't in your list each answer with an error card and nothing is added. A
message says the same, because the card can be out of sight below the panel. An
ISBN-10 is fine — Shelf stores it alongside the ISBN-13 it implies.

A typed or scanned ISBN in **Add** mode is check-digit validated *before*
any lookup, so a mistyped digit costs nothing and says "Invalid ISBN"
straight away. The lookup modes (lend, return, move, inventory, lookup,
quick-rate) are not that strict on purpose: an old record whose stored ISBN
isn't valid is still found when you scan it.

From an existing item's page, **Add another like this** opens the Add by
hand panel with that item's author, publisher, year, media type, platform,
series and location already filled — handy for a second edition or the next
book in a series. It creates a **separate record**; it does not register
another physical copy of the same item.

**Copy from an existing item**, at the top of the Add by hand panel, fills the
same fields from any item you pick. A field you change while it loads keeps
what you put there, and the form says so. Type and platform go together: if you
changed either, neither is copied.

The Scan tab is not the only place a camera scan happens. An item's **edit**
form has a **Scan ISBN** button in its Identifiers section, for fixing one
wrong ISBN without starting a scan session — see
[Items](items.md#editing). It fills the field and leaves the saving to you.

## What happens after a scan

Each scan lands in **Recent scans** with its cover, title and what was done
("Added", "Lent to Sam", "Moved to Office"). Click through to the item page
to fix anything. Cover art that wasn't immediately available is fetched in
the background and appears on its own; a **Retry cover** button on the item
page re-runs the chain on demand.

Lookups are paced per provider to stay inside each one's published rate
limit and retried on transient failures, so a 200-book scanning session
doesn't get you throttled.

## Media types

**The barcode decides when it can; the dropdown is a hint, not an order.**

A 978/979 prefix is an ISBN, and that is certain — so a book scanned while the
dropdown still says "DVD" is filed as a book anyway, and the card tells you it
overrode you. The reverse mostly holds too: a non-ISBN barcode is almost
certainly not a book, so a disc scanned under "Book" is not filed as one. There
are two exceptions: the legacy price-point barcode below, and a barcode that
no product database knows.

A 977 prefix is a periodical (GS1's ISSN prefix), and that is just as certain.
In Add and Wishlist mode it opens the periodical confirmation card, whatever the
dropdown says — see [Periodicals](periodicals.md#scan-a-magazine).

Two of your items can share a barcode when their types differ, such as a CD you
own and a DVD on your wishlist. On **Auto**, a scan answers with the one you own
and leaves the wish alone. To mark the wish as bought, choose its type in the
dropdown and scan again. The modes that act on an existing item, such as
**Lend**, **Move** and **Lookup**, always take the one you own.

### Jigsaw puzzles

Set the media type to **Jigsaw Puzzle** before you scan puzzles. **Auto** never
picks it, because nothing in a barcode says "puzzle".

Shelf asks UPC Item DB, the product list it asks for discs and games, what the
barcode is called:

- **It has a name:** the puzzle is added under that name, with the brand if the
  list has one. If the name says how many pieces there are, such as *1000 Piece*,
  Shelf fills that in too. Shop names can be long, so you may want to tidy the title.
- **It has no name:** the card shows the add-by-hand form with the barcode already
  filled in.

With [Check before adding](#check-before-adding) on, you see the name and the brand
first. A barcode that starts with 978 or 979 is an ISBN, also on a puzzle box, so
Shelf looks for a book. Use [Add by hand](#add-by-hand) for such a puzzle: there the
type you choose counts.

### Legacy price-point book barcodes

Before Bookland EAN, many US paperbacks carried an ordinary UPC-A plus a
five-digit supplement. The UPC identifies a publisher and a price band shared by
many titles; only the supplement says *which* book. Treating that UPC as a normal
product barcode would file the wrong book.

Shelf knows these barcodes for 37 publisher numbers. Among them are Scholastic,
Tor, Berkley, Baen, Bantam, Dell, Ballantine, Avon, Signet, Ace, Jove, Warner,
Pocket, DAW, Harlequin and St. Martin's. The list is not complete.

Leave the media type on **Auto**, or choose **Book** or another book type. If you
choose a type that is not a book, such as **DVD / Blu-ray** or **CD**, Shelf
treats the barcode as a normal product. Scholastic's barcode is the exception: it
is always read as a book.

When Shelf recognizes one of these, it works out the small set of ISBNs the
supplement could mean and looks each one up:

- **One match, and the publisher number is confirmed by a real book** — the book is
  filed, exactly as an ISBN scan would. This is so for Scholastic, Tor (`0-812`),
  Berkley (`0-425`) and Baen (`0-671`).
- **One match for any other publisher number** — Shelf shows the book and asks **Is
  this the book in your hand?** Nothing is filed until you press **Add**. In the
  modes for items you already have, such as **Lend**, the button says **Yes, this
  book**. Your answer is remembered, so the next copy of that barcode files itself.
- **Two or more matches** — Shelf stops and shows them so you can pick the book in
  your hand. It will not guess. Your choice is remembered, so the next copy of that
  barcode files itself.
- **One match, but another possible book could not be looked up** — Shelf asks here
  too, because the one it could not check may be yours. This is common without a Google
  Books key: Google often refuses lookups that have none.
- **No match, and a provider was unreachable** — Shelf says it could not verify the scan
  rather than reporting "not found", because an unanswered lookup is not the
  same as a book that does not exist.

Shelf needs both parts of one of these barcodes. Scanning it **with** the
five-digit supplement follows the lookup path above. Scanning the bare UPC-A
**without** the supplement stops the scan instead of filing anything: the card
tells you it is an older book barcode and asks for the five digits printed
beside it. You **type** those digits — you do not have to rescan, which is what
makes this work on a scanner that drops the supplement in the first place. Fewer
than five digits, or six or seven characters, are refused on the spot.

As soon as you send the digits, the barcode field is ready again, so you can scan
the next book without waiting for the answer. If you scan the next book while the
card is still asking, that works too: eight characters or more in the five-digit
field are a new scan. Shelf says **Taken as a new scan. The older book is still
waiting for its five digits.**, and the card stays open. A
[copy label](#scanning-a-copy-label) shorter than eight characters does not work
there: scan it in the barcode field. Five digits always answer the older book.

Your answer is remembered under the **full** 17-digit code, so scanning the bare
12 digits again asks for the digits again. That is deliberate: the bare code
alone does not say which book it is — on the order of 100,000 titles share it —
so remembering an answer under it would put that answer on the next book from the
same publisher that you scanned.

If an older version of Shelf filed one of these books as a DVD, that wrong entry
stays until you delete it. **Lend**, **Move**, **Lookup** and the other modes for
existing items still find it by its barcode.

All of this works the same way in [Shelf Fill](shelf-fill.md): the card appears
without leaving the page, and the book you resolve takes its position on the
shelf you are filling. The one difference is the escape hatch. On this page the
card offers **Add it by hand**; Shelf Fill has no by-hand panel, so there it
offers what its other cards offer — scan the printed ISBN instead.

A barcode whose publisher number Shelf does **not** know is still looked up as an
ordinary product, and can be filed as something else, such as a DVD. If a scan will not resolve, scanning the printed
ISBN on the copyright page always works.

For a UPC there is no certain prefix, so Shelf reads the product record it
already fetched — the platform, format, medium or audio wording in the retail
title (`Nintendo Switch`, `PC CD`, `[DVD]`, `4K UHD`, `CD-ROM`, `Audio CD`)
first, then the product category, which may name a game (`Video Game Software`) or a
music CD (`Music CDs`) and nothing else. A category is never enough on its own
to call something a disc, and a category naming a *console* is never enough to
call something a game — that is the shelf the product sits on, not what the
product is.

The four title arms are checked in order, and the order matters. A game whose
own subtitle carries a format word (`Alice Madness Returns (PC DVD)`) is a
game, not a disc. A disc bundle whose own title carries `CD` or `CD-ROM`
(`Purple Rain [DVD/CD Combo]`, `Terminator 2 [DVD] (includes bonus CD-ROM)`)
is a disc, not an album and not a game. Each arm runs after the one that
could be wrong about it.

**Auto** is the default for a new install: it means "read the barcode and
decide", and it is the one to leave it on. If you have used Shelf before,
your saved choice is left alone — nothing is silently reinterpreted — and the
barcode rule above corrects a stale one anyway.

When nothing in the barcode or the product record disagrees with you, your
choice stands. That still matters for CDs: a music CD is detected on Auto when
the retail title carries an audio tag (`… - CD`, `Audio CD`) or the category
names music CDs, but when the record names **neither**, the dropdown is what
says it — and the choice stands.

Books further divide into book, audiobook, eBook, comic / graphic
novel and Manga — the barcode cannot tell those apart, so they stay yours to
pick. Change the type on the item page or in bulk from Browse.

**When no product database knows the barcode** and it is not an ISBN, as with a
shop's own label on a book, the type you picked stands. What you save from the **Not found** card, with
its form or with **Save anyway**, is a **Book** if you scanned it as Book and a
**Comic / Graphic Novel** if you scanned it as that. The same holds when the
product lookup was rate-limited or failed. **Auto** has no pick to keep, so the
item is saved as a DVD. If you know the type, pick it before you scan.

Whatever it decides, the card says so: *"Title names the Nintendo Switch
platform — filed as Video Game."* or *"ISBN barcodes are books — overriding
the 'DVD / Blu-ray' hint to Book."* If it could not tell, it says that too
rather than claiming a detection it did not make.

A UPC scan brings back a synopsis, a year and cover art when TMDb (discs) or
IGDB (games) is configured. A disc also gets its director and runtime. A music
barcode is looked up on MusicBrainz,
which needs no key (more on that below). Barcode databases store retail shelf
titles rather than film or game titles — `Goodfellas [DVD]  Feature Thriller Drama …` — so
Shelf strips format tags, platform suffixes and edition wording. It also
ignores seller wording such as `Sealed`, `Brand New`, `Still Sealed`,
`Factory Sealed` and anything in `**starred**` emphasis. For a disc it reads
only the title's first part, so the genre words some listings add after it
(`Feature Thriller Drama …`) are not taken for the film's title, and a
listing that writes `Momma s` for *Momma's* still matches.

When a disc's barcode title names DVD, Blu-ray or 4K UHD, the film you add gets
that [disc format](items.md#disc-formats), and the card shows it as *Format:
Blu-ray*.

For a disc, if that still finds nothing it retries with progressively shorter
versions of the title. It stops short of searching a single short word,
because a one-word search comes back with a *different* film rather than
nothing. It stops shortening at the first search that finds any films. After
that it may make one or two more searches, described below.

Some listings put the publisher before the film, as in `Mill Creek - Fight
Club`. The search for the part before the dash, *Mill Creek*, can find films,
but none of them is the disc. In that case Shelf also searches for the part
after the dash, *Fight Club*. It adds those films to the list on the choice
card below. It never files one of them on its own: you pick. For that reason
the part after the dash is searched even when it is one short word.

**A disc is filed with TMDb's details only when the film's title is the
barcode's whole title.** "Close" is not enough: *Aliens* is not *Alien*. A
shorter search does not change this. If only the shortened `The Matrix` finds
anything, it still does not match a *The Matrix Reloaded* barcode. A barcode
title with no subtitle also matches a film with one, so `Star Wars` matches
*Star Wars: A New Hope*. When several films share the title, a year in
brackets on the barcode title, such as `(2004)`, picks between them.

TMDb returns its results in pages. Before Shelf files a film, it checks
TMDb's next page when there is one. If that page holds a second film with the
same title, Shelf asks you which one it is. If TMDb does not answer for that
page (a rate limit, an error, an answer Shelf cannot read or no connection),
Shelf asks too, rather than guess.

**A TV box is looked up as TV.** When the barcode's title ends in a season
marker — `Season 1`, `Season Two`, `Complete Second Season`, `Series 3` —
or in `The Complete Series`, Shelf also searches TMDb's TV series for the
title before the marker. It files the season (or, for *The Complete
Series*, the whole series) only when exactly one series has that title and
TMDb's TV results fit on one page. A film the film search found is never
filed for a marked title: a season box's title often matches a compilation
film, so those films are offered on the card instead. A marker must end the
title, so *Season of the Witch* is a film.

A disc whose title names no season is still filed as a film when one film
matches, and no TV search is made. When no film matches, or Shelf has to ask
which one, it also searches TMDb's TV series for the title and adds them to
the card. It never files a series on its own for such a title, even one
whose name matches exactly: a film and a series often share a name.

When Shelf cannot tell which title it is, it files nothing yet. This happens
when several films share the title, when TMDb found only films whose titles
do not match, when the next-page check above finds a second film or TMDb
does not answer it, when the films come from the part after a dash, and when
a season box does not settle on one series and one season. The card asks
*Which title is barcode …?* and lists the candidates, each with an **Add**
button. For a season box the TV rows come first — the one matching series'
seasons and then the whole series, or every series TMDb found when it is not
clear which — then any films; otherwise the matching films come first, then any
series. Each row says whether it is a **Film**, a **TV series** or a
**Season**. A long title wraps onto more lines, and you can hover over it to
see it whole. Choose the one in your hand. If none is right, the last button,
**File as "…" without details**, files the disc under its barcode title. The
item you add keeps the barcode, the location and any tags you set before the
scan. The list works the same way in Wishlist mode and in
[Shelf Fill](shelf-fill.md), where the title you choose also gets its place
on the shelf.

Director and runtime come from a separate TMDb request, made after the film is
chosen. If that request fails,
the film is still filed with the title, synopsis, year and cover from the
search. A TV season or series files as a DVD, the same type as a film. It is
titled *Series — Season 1* (or the season's own name when that already
starts with the series name), or *Name (TV series)* for the whole series,
so it never collides with a film of the same name. A season's year, synopsis
and poster are the season's own, falling back to the series' when TMDb has
none. Its runtime is the sum of its episodes', and only when TMDb gives a
runtime for every episode; otherwise it is left blank rather than
undercounted. The series' creators take the director's place. A whole
series gets no runtime.

A game is matched more strictly, and it is never shortened. Shelf searches
IGDB for the barcode's title as it stands, and again with the brand, platform
and "game" words removed. It looks at up to ten results for each search and
takes one only when the whole title matches the barcode's. A close but
different game — *Grand Theft Auto V* for a *Vice City* barcode — is not
taken. If you chose a platform before scanning, Shelf looks only among that
platform's games, so it never files another platform's game of the same name. When no result
matches, Shelf adds the game under its barcode title with a "no IGDB match for
this barcode" notice. Fix it with the game title search below the barcode
field, or edit the item.

**Music barcodes are looked up on MusicBrainz.** This covers CD, vinyl,
cassette and digital music. On MusicBrainz a barcode names an exact release,
so Shelf searches by the barcode itself, not by the retail title. When Shelf
asks depends on the dropdown:

- **Vinyl, Cassette, CD or Digital Music** — MusicBrainz is asked first,
  before the barcode database.
- **Auto** — MusicBrainz is asked once the product record shows the barcode is
  music (the audio wording above). It is also asked when the barcode database
  has no record of the barcode at all. In that case Shelf takes the answer only
  if the release is a music format.

Shelf asks MusicBrainz at most once per scan.

When one release has the barcode, Shelf files that exact release. It is the
same item [Explore → Music](music.md) adds: title, artist, label, year, track
lists and the cover from Cover Art Archive.

When several pressings share the barcode, Shelf files nothing yet. The card
lists each pressing with its country, date, format, label and catalogue
number. Choose **Add** on the one in your hand. Shelf never picks one for you,
because each pressing is a different release. The item you add keeps the
barcode, the location and any tags you set before the scan. The list works the
same way in Wishlist mode and in [Shelf Fill](shelf-fill.md).

This does not need the Music feature turned on. With Music off, the scan still
files the release, and turning Music on later shows its release detail.

When MusicBrainz has no match, cannot be reached, or is busy, the item is
still filed under its barcode title, and the card says which of these
happened. If the barcode database has no title either, or cannot be reached,
nothing is filed. When MusicBrainz failed, you get the **Not found** card, and
it names MusicBrainz and says what went wrong: it was rate-limiting us, Shelf
could not reach it, or it returned an error. That miss may not be genuine, so
try the scan again later, or add the item by hand from the same card. When
MusicBrainz answered and had no match, the card is the plain **Not found**
card. One case differs. When the barcode database cannot be reached and
MusicBrainz was not asked or answered with no match, you get the
connectivity card, which names neither provider. On **Auto**, MusicBrainz is
not asked before the barcode database, so an unreachable barcode database
always gives the connectivity card.

A release that someone in another library on this server has already
catalogued is filed with its title, artist and cover, but without the release
detail.

For one class of scan Shelf does not search at all. When the retail title names
console hardware — a console, controller or headset **together with** a
platform name *or* a known peripheral brand (Logitech, SteelSeries, Corsair,
Sony, …), as in `PlayStation 5 Console`, `Nintendo Switch Pro Controller` or
`Logitech G Pro X Gaming Headset` — Shelf files the item under that title and
asks no provider anything. The shortened title would be `PlayStation`, and a film database
answers that with a confident match for an unrelated film, so the choice is
between a thin record and a wrong one. Shelf declines the search rather than
the honesty. Both halves have to match: `Console Wars` and `Air Traffic
Controller` are films, and they still get the full ladder.

A format or disc word on the same listing does not change the answer.
`PlayStation 5 Wireless Headset DVD`, `… CD` and `… CD-ROM` are all still the
headset — filed under its own title, with nobody asked. Retail listings
carry that wording for reasons of their own, and it says nothing about what the
object is, so the hardware reading comes **before** the format, medium and
audio wording is read rather than after it.

The recognition needs both halves: a hardware word, and either a platform
name or a brand from a short list of peripheral makers. A brand on its own is
not enough — `Astro Boy` and `Turtle Beach` are films — and neither is a
hardware word on its own. The brand half is there because a peripheral usually
names its maker rather than its platform, and a long brand name on its own can
be a search that matches someone else's film, so the brand is read instead.

The remaining gap is a hardware listing whose brand is **not** on that list. It
is filed as a disc under its own title, with the notice that nothing in the
barcode said what it was, and it is still searched — no worse than before.
Correct the type on the item page if that is wrong.

When no provider matches, the item is still added under its own title — use
**Retry cover** or **Find cover** on the item page, or edit the title and type
directly in the item editor, to fill it in.

**And the card says why it was thin**, because the eight reasons need eight
different responses:

- **no lookup was attempted** — nothing to fix. The title named console
  hardware, so Shelf declined to guess rather than filing someone else's film.
  Correct the type or the title on the item page if it read the title wrong.
- **no key configured** — add one in Settings → Integrations.
- **the key was rejected** — fix it. The provider answered, and said no.
- **a provider is rate-limiting us** — the item is filed. Add its details on
  its edit page; the card links to it.
- **could not reach the provider** — the item is filed. Shelf could not reach
  the provider at all, and the card names it. Add the details on the item's
  edit page; the card links to it.
- **a provider returned an error** — the item is filed. The provider was
  reached but answered with a server error. For TMDb this also covers a
  refused search and an answer Shelf could not read. Add the details on the
  item's edit page; the card links to it. The card names the provider when it knows which
  one failed.
- **Shelf has no metadata source for this format yet** — nothing to fix. The
  format has no provider for a barcode lookup, so the item is filed under its
  barcode title and no film database is asked. Music is not one of these
  formats: a music barcode goes to MusicBrainz, as described above. This one is
  decided by the *format*; the hardware case above is decided by the *title*.
- **the provider had no match** — nothing to fix either. It was asked, and it
  genuinely does not have this edition.

For the rate-limit, unreachable and server-error cases, do not re-scan. The
barcode is already in your library, so a second scan answers **Already in
collection** and asks no provider.

The title-only card never names *which* provider is rate-limiting, because a
book lookup consults up to four and any subset of them can be starved at once.
Naming one would be a guess. See
[Troubleshooting](../troubleshooting.md#a-scan-added-only-a-title).

A **Not found** card can carry the rate-limit line too. That one matters: it
means the barcode may well be catalogued, and typing the book in by hand is
probably wasted effort. Nothing was filed, so a later scan asks the providers
again. Try again later first. A music scan's **Not found** card names
MusicBrainz when MusicBrainz was the one that failed (see
[Media types](#media-types)).

When a provider answered with a server error, the **Not found** card keeps its
add-by-hand form and says the miss may not be genuine. Its badge reads **try
again**, and the camera overlay shows that same text.

Some things no database knows: a school workbook, a flip book, a local print.
Instead of typing it in now, tap **Save anyway** on the **Not found** card. Shelf
files the barcode itself as the title, at the location chosen on the scan page
(or the shelf you are filling, in Shelf Fill),
tagged **Unresolved** (in the library's language), and keeps the Amazon
preview cover when the card showed one. An ISBN is saved as a book, or as
the book type you picked, such as **Comic / Graphic Novel**. Any other
barcode no database knows gets the type you picked, or DVD if the scan was on
**Auto** (see [Media types](#media-types)). Filter Browse by that tag later to
complete them.

### Owning two

Scanning something you already have reports **duplicate** and changes nothing,
so a second pass over a shelf never doubles the library. When you really own
two, tap **+ Another copy** on the duplicate card: Shelf adds a physical copy at
the location chosen on the scan page, and the card turns into **copy added**
with the copy's number and place. An item filed without a location first gets
a copy for the one already there, so it ends up with two. An item whose only
copy [has left](items.md#when-a-copy-leaves) gets just the new one.

Only an item you own offers **+ Another copy**. A duplicate that is on your
wishlist reads *On your wishlist*, and one not marked owned reads *In your
collection, not marked owned*; neither card adds a copy. To own it, scan it
again in Add mode (for a wishlist item), or open the item's edit form and
tick **I own this item**. Then add copies.

Do not scan a wishlist item in Add mode if you only borrowed it: it would count as
bought. Open it and tick **Borrowed** instead. If you did scan it, the card *Now owned*
has a link, **Borrowed, not bought?**, to its edit form. An item you already noted as
[borrowed](lending.md#what-you-borrowed) stays borrowed when you scan it
in Add mode, also if it is on your wishlist. The card names the lender. If you bought
it, open the edit form and tick **I own this item**.

### Also in another library

When you belong to more than one [library](libraries-and-sharing.md), the
scan card also tells you when another of your libraries owns the same
barcode: *Also in Grandma's Books*, with every such library named. It is
there to stop a second purchase of a book the family already has.

- **Where it shows:** **Add** and **Wishlist** scans, whether the item was
  just added or is a duplicate here. Also the *Not in your collection* answer
  from Lookup, Lend, Return, Move and Quick Rate, and a board game picked from
  the choice card a barcode scan offers.
- **What counts:** owned items only. Another library's wishlist entry, an
  item in its Trash and an item marked
  [private](users-and-roles.md#private-items) never show, whatever your role
  in that library.
- **What it never reads:** a [copy label](#scanning-a-copy-label) or a
  periodical issue. Those belong to one library.
- **Not in Inventory or Shelf Fill.** [Store Mode](wishlist-and-store-mode.md)
  has its own offline version: a *Not in library* scan of something another of
  your libraries owns says *Also in* too. See
  [More than one library](wishlist-and-store-mode.md#more-than-one-library).

The line names the library and nothing more. It changes nothing in either
library and adds nothing to Recent scans. If Shelf cannot read the other
library, the card shows without the line.

## Tips

- A barcode that looks up wrong? Open the item, hit **Edit**, fix it, and use
  **Find cover** to pick a better image.
- Scanning in the store with no signal? Use [Store Mode](wishlist-and-store-mode.md).

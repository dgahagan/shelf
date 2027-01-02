# Browse & search

**Browse** is your catalog. It remembers your view, filters and sort between
visits.

![Browse: covers of books, games, films, music and puzzles side by side](../../screenshots/browse.png)

A long list loads in batches as you scroll. Open an item and go back, or reload
the page, and you return to the same place in the list.

Owners and members see an **Add** button in the bottom corner. It opens the
[Add page](scanning.md), ready to add an item. It is hidden while you select
items.

## Views

- **Grid** — cover tiles, best on phones and for "what do I have?" In
  this view the toolbar shows a **Cover size** slider, which makes the tiles
  smaller or larger, from 50% to 200%. Your browser remembers the size for your account
  only, so someone else signed in on the same browser keeps their own. Printing
  ignores it.
- [Creator captions](creator-captions.md) link the first indexed creator separately from the item; the initial page also provides native item/creator links without JavaScript.
- **List** — a table with a **Columns** picker (see below).

An item marked [private](users-and-roles.md#private-items) shows a
**Private** badge on its grid card and its list row. Only owners and members
see it. A viewer's Browse leaves private items out, along with their counts.

### Choosing columns (List view)

List view's toolbar has a **Columns** button. It opens a checklist of columns
plus a **Reset to defaults** button.

With a single type picked in the **Type** filter, the **Author** column's
header uses that type's word — **Artist** for music, **Developer** for video
games, **Director** for DVDs — and reads **Author** otherwise. The checklist
itself always calls it **Author**.

The selection checkbox, cover thumbnail, and **Title** are always shown and
aren't offered in the picker — Title is the row's link to the item, so a row
without it would go nowhere.

| Column | Default |
|---|---|
| Author | On |
| Type | On |
| Location | On |
| Status | On |
| Rating | Off |
| Value | Off |
| Series | Off |
| Publisher | Off |
| Year | Off |
| Pages | Off |
| Language | Off |
| Added | Off |
| Platform | Off |
| ISBN/UPC | Off |

**Language** shows the language by name ("Japanese", "Chinese
(Traditional)"), not its stored code. A code Shelf has no name for is shown as
stored.

**Rating** shows your own rating as stars (★ 3½), or a dash where you have
not rated the item. Another member sees their own ratings in it, not yours.

**Value** shows your [manual value](stats-and-valuation.md) where you've set
one, otherwise the ISBNdb estimate, in your display currency.

Your choice is **remembered per browser, not per account** — a phone and a
desktop often want different columns, so a new browser or device starts back
at the defaults above. Turn on more columns than fit and the table scrolls
sideways within itself rather than widening the page. **Reset to defaults**
puts it back to Author, Type, Location, Status.

Your selection applies at **every screen width**. Earlier releases hid some
columns automatically on narrow screens — Author, Type, Location and Status
each vanished below a width of their own — which is why the list looks busier
on a phone than it used to. A column that hid itself could not also be one you
switched on, so the picker replaces that behaviour rather than working around
it. On a phone, untick what you do not need there; because the choice is
per-browser, it will not follow you back to the desktop.

## Filters

Search, **Type** and the sort order are always on the page; on a phone, only
Search is. Press **Filters**, or the `f` key, for the rest. Browse remembers in this
browser whether you left the panel open.

A filter that is on always shows as a chip above the results, also while the
panel is closed: press its **×** to remove it. The number on **Filters** says how
many are on. All filters combine:

| Filter | Values |
|---|---|
| **Search** | Words from the title, subtitle, original title, author, series or narrator, in any order; an article in the [contents of an issue](periodicals.md#contents-of-an-issue); or an ISBN, ASIN or barcode. See [Search tips](#search-tips) |
| **Type** | Book, audiobook, eBook, DVD / Blu-ray, CD, comic, Manga, video game, board game, jigsaw puzzle and the other [media types](scanning.md#media-types) |
| **Select multiple types** | An alternative to Type: show any of the selected canonical types, combined with all other filters |
| **Location** | Any location, or "no location" |
| **Include sublocations** | A checkbox beside Location. Ticked, the chosen location also matches everything below it: Garage then finds a book in Garage / Rack / Bin 014. Off by default. It appears once a location has another inside it, and it changes nothing with no location chosen or with "no location" |
| **Status** | Follows the Type filter: Want to read / Reading / Paused / Did not finish / Read for books, Want to watch / Watching / Paused / Stopped watching / Watched for DVDs, Want to play / Playing / Paused / Dropped / Played for video and board games, Want to Do / In progress / Paused / Did not finish / Completed for jigsaw puzzles. With no type chosen it shows Want to / In progress / Paused / Did not finish / Finished, and each choice spans every type — one Did not finish choice finds stopped films and dropped games too. The first choice, **Unread**, finds what you have not started: see [What have I not read yet?](#what-have-i-not-read-yet) |
| **Rating** | Your own rating: 5★, 4★ or more, 3★ or more, 2★ or more, 1★ or more, or Unrated. "4★ or more" includes 4½ |
| **Owned** | All / Owned / Wishlist / Not owned or wishlisted |
| **Lent out** | Items currently checked out |
| **Borrowed** | Items you [borrowed from somebody else](lending.md#what-you-borrowed) and did not return yet. It appears while [Lending](lending.md) is on and something is borrowed |
| **Tag** | Any custom tag |
| **Author** | One author, set by clicking their name on an [item page](items.md#whats-on-the-page) |
| **Language** | Edition language (captured on lookup). Only languages your library contains are listed, by name, once each. A book stored with an older three-letter code, such as `gle` for Irish, is listed and found under its language. Chinese (Traditional), Chinese (Simplified) and plain Chinese are separate choices: plain Chinese means no script was recorded |
| **Pieces** | Jigsaw puzzles by size: under 500, 500–999, 1,000–1,999, or 2,000 or more pieces. It appears once a puzzle in your library has a number of [pieces](items.md#jigsaw-puzzles) |
| **Disc format** | DVD, Blu-ray, 4K UHD or Unspecified. It appears once a film in your library has a [disc format](items.md#disc-formats). A combo pack is listed under each of its formats, so the numbers can add up to more than the result total, which counts it once. **Unspecified** finds the films with no format recorded, and never a book or a game |
| **Digitization** | Not digitized, Digitized, Digitized and checked, or Skipped. It finds only the DVDs, CDs, vinyl and cassettes you own. It appears while the [Digitization](items.md#digitization) feature is on and your library owns at least one of them. See [Which stack is next?](#which-stack-is-next) |
| **Source** | How the item arrived — a sync (RomM, Komga, Kavita, Audiobookshelf), a metadata provider, a CSV import, Photo Intake, or Manual. Only sources your library actually contains are listed |

The **Author** filter has no dropdown — a library can hold hundreds of names.
You set it from an item page: each author there is a link, and clicking one
opens Browse showing everything by that person. Its chip names the author, and
takes the same word the Type filter gives the author column (**Artist** for
music, and so on). It combines with every other filter, so "this author's
books on the living-room shelf" is two clicks. It matches one person, where
**Search** matches text: searching `Ken Liu` still finds every item whose
author text contains those words.

Expand **Select multiple types** to use the native multiple-selection list
(Ctrl/Cmd-click or the platform's keyboard selection controls). No selection
means all types. Choosing this list clears the single **Type** choice and
vice versa. Its **Types** chip removes the selection; Clear all and the `x`
shortcut reset it too. It survives sorting, grid/list switching, pagination,
reloads and the existing session filter restore. With exactly one type, creator
and status labels follow that type; mixed selections use the generic labels.
Without JavaScript, the initial page has a native **Apply filters** form that
keeps the other active filters and sort.

The URL uses one strict `media_types_filter=book,dvd` CSV. Unknown types,
duplicate or empty entries, whitespace and URLs combining both type modes are
rejected with 422 rather than silently showing a broader collection. Omit the
parameter for all types; older single-type URLs keep working.

Counts next to each value update as you narrow down, and they tell you what
you would get if you picked that value — counted against your other active
filters, but not against the filter the count sits under. That last part is
why "All Types" can show a bigger number than the grid below it: with a type
filter applied, "All Types" is telling you how many items you would see if you
cleared it. The same is true of every filter's "All" entry. The **Rating**
filter shows no counts.

With **Include sublocations** ticked, the count beside each location takes in
everything below it. One item then counts for the shelf, the bookcase and the
room, so the numbers add up to more than the total.

Browse lists items, not copies. When the number of copies at the chosen
location is different, a line above the results gives both, such as **12 items,
14 copies here**. An item that has a location but no recorded copy counts as an
item and not as a copy.

### Which stack is next?

To see which discs and tapes you still have to copy to your server, set
**Digitization** to **Not digitized**. The count beside each **Location** then
says how many are left there. Choose one to list them. Tick **Include
sublocations** to take in everything below it, such as all the shelves in one
room.

Each disc or tape is in one state only, so with no other filter the four counts
add up to the number of discs and tapes you own. A release with copies in two
places is listed under both, and counts once in each.

### Keeping a filtered view

Filters persist across tabs and page reloads, and the URL carries them, so a
filtered view is bookmarkable — and a bookmarked filtered view shows the same
counts it will show after you touch a filter. To keep a view under a name in
Shelf itself, [save the search](#saved-searches).

The filters Browse remembers belong to one library. After you switch to
another library, opening Browse from the menu starts without them.

If a bookmark stops naming anything real — a location you have since deleted,
or a link that arrived truncated or hand-edited — Browse shows no items rather
than an error, and leaves the filter listed so you can clear it. A deleted
location shows as **Location no longer exists**, and a deleted author as
**Author no longer exists**. Any other filter, such as a tag, a type or a
language, still shows the value it was given. The filter stays on while you
change the others, until you clear it. The exception is a hand-edited
**Rating**, **Owned**, **Lent out** or **Borrowed** value that Shelf does not know: it is
ignored.

## What have I not read yet?

Choose **Unread** in the **Status** filter. It finds the items that have no
status and those you marked Want to read. The word follows the Type filter:
**Unwatched** for DVDs, **Unplayed** for video and board games, and **Not
started** for jigsaw puzzles, for several types and with no type chosen.

- Its number includes the Want to read items. They have their own number too, so
  one book can be counted under both choices.
- Music and magazines are never listed here, also if you gave one a status.
- It goes by **your** status, like the other choices. A book somebody else in the
  library has read is still unread for you.
- It goes by the status alone. If you finished a book before and set it back to
  Want to read, it is listed.

It works together with the other filters. For your next book, set Type to Book,
Owned to Owned and Location to the living room, choose **Unread**, and press
[Surprise me](#surprise-me). Save the filters as a [saved
search](#saved-searches) to use them again.

## Surprise me

Click **Surprise me**, in the row beside the Collection count, to open one item
picked at random from everything the current search and filters match. That is
the whole result, not only the cards loaded on screen, so a long list can turn
up something from far down it. Click it again for another pick.

Press Back to return to the same results, with the same filters and sort order.
Opening an item this way changes nothing about it.

The pick comes only from the library you are in, even with
[Search all my libraries](#searching-all-your-libraries) ticked. It never opens
an item you could not find in Browse yourself, such as a private item when your
role is viewer. When nothing matches the filters, a message says so and the
page stays where it is.

## Saved searches

Save a set of filters under a name, such as "Bedtime books" or "CDs with no
location", and open it again later. Any role can, viewers included.

Click **Saved searches** in the Browse toolbar. The panel lists your saved
searches by name.

- **Save:** set the filters and the sort order you want, type a name under
  **Save the current filters as**, and click **Save**. Choose at least one
  filter, or a sort order other than **Most Recent**.
- **Open:** click its name. It replaces the filters and the sort order you
  have now.
- **Rename:** click **Rename** beside it, type the new name, and click
  **Rename** again.
- **Delete:** click **Delete**. Shelf asks first. Deleting a saved search
  changes no item.

A saved search keeps the search text, every filter and the sort order. It does
not keep the page you had reached, the items you had selected, the grid or
list view, or [Search all my libraries](#searching-all-your-libraries).

**It runs again each time you open it.** Shelf saves the filters, not the
results, so an item you add later appears if it matches. Status and rating
filters use your own status and ratings.

**It is yours alone, and it belongs to one library.** Nobody else in the
library sees it. In another library you have a separate list. If you switch
library in another tab, Shelf asks you to reload the page before it changes
anything.

You can have 50 saved searches in each library. A name can be up to 60
characters, and you can use it once in each library; capital letters make no
difference. A saved search's filters cannot be changed in place: delete it,
then save the new filters under the same name.

**A saved search can stop matching.** If you delete the location it uses, or
rename or delete its tag, it opens with no items. Its chip says why: it reads
**Location no longer exists**, or shows the old tag name. Clear that chip,
choose the right value, and replace the saved search as above.

Without JavaScript, your saved searches are listed as links on the Browse
page. Saving, renaming and deleting need JavaScript.

## Searching all your libraries

If you belong to more than one [library](libraries-and-sharing.md), a
**Search all my libraries** checkbox sits below the filters. It is off by
default. A person in one library does not see it.

Tick it and type in **Search**. Below your own results, a section headed
**In your other libraries** lists what the search text matches in each other
library you belong to. Each library is a group with the library's name. A
group shows up to five items, then "and N more in" that library when there
are more. A search with no match in any other library says so.

- **Only the search text crosses libraries.** Type, Location, Status, Tag and
  every other filter narrow the library you are looking at, not the others.
  The other libraries' groups match the search text alone.
- **A row from another library shows its title, author and type only.** It
  has no link, cover, location or loan state. To open the item, click
  **Switch** beside the library's name. Shelf opens that library, and you find
  the item there.
- **Only owned items show.** Another library's wishlist and its Trash do not.
  An item marked [private](users-and-roles.md#private-items) never shows,
  whatever your role in its library. To find a private item, switch to its
  library.
- **The section is on the first page only**, and only while there is search
  text.
- **The choice is kept in the address bar**, like the filters, so a reload, a
  bookmark or a trip to Series and back keeps it on.

Browse without JavaScript has no cross-library search, and neither has the
API: a [token](../API.md) reads one library.

## Sorting

Pick the order from the sort list:

- **Most Recent** and **Oldest First** — by the date an item was added. Most
  Recent is the quickest way to check a scanning session.
- **Best Match** — while you search, the closest titles first. Shelf changes to
  it by itself when you start a search in the usual order, and back when you
  clear the search. An order you chose stays, also **Most Recent** when you
  pick it during a search. A search you saved before **Best Match** existed
  keeps **Most Recent**. To change that, open it, pick **Best Match**, and
  replace it as under [Saved searches](#saved-searches).
- **Title A–Z** and **Title Z–A**
- **Author** — A to Z. Like the column header, it takes the picked type's word:
  with **Type** set to a music format it reads **Artist**, and so on.
- **Year (Newest)** and **Year (Oldest)** — by publish year. Items with no year
  come last.
- **Your Rating** — your highest-rated items first and the ones you have not
  rated last, by title within each rating.
- **Series** — by series name, then by volume in the order the
  [Series](series.md) page uses, so 3.9 comes before 3.10. Items without a
  number come last in their series, and items without a series come at the end.

## Tags

![Browse filtered by one tag: books, films and a game together](../../screenshots/browse-tag-filter.png)

Tags are free-form labels you invent: `signed`, `first-edition`, `book-club`,
`to-sell`. Add them as chips on the item page or its edit page, to many items
at once from the [bulk bar](#bulk-editing), or set
[default tags](scanning.md#default-tags) while scanning so each new item
arrives tagged; filter by them here. An owner renames, scopes and deletes
them in [Settings](settings.md#tags). Tags are yours alone — they aren't
synced anywhere.

**Tags column.** In list view, the column picker offers an optional **Tags**
column, off by default. It shows each item's tags as chips; tapping one
filters Browse by that tag.

## Bulk editing

Press **Select**, then tap or click the items you want, or press **Select All** to
take every item loaded on the page.

After an edit the page reloads with the same items still selected, so you can
make another change to them. Only the borrowed fields differ: if they left items
alone, just those stay selected. Press **Done** to stop selecting, or **Deselect
All** to start a new selection. Nothing is selected after the reload if, in the
meantime, somebody else has signed in or you have switched library in another
tab.

The count also says how many selected items are not in the list, as in **3
selected, 3 not in the list**: a filter or search hides them, or they are not
loaded yet. An action, **Delete Selected** included, still applies to them. This
happens, for example, when you change the type of items while filtering by
their old type.

- **In a wide window** a bar with the actions appears once something is selected.
- **On a phone or in a narrow window** a short row at the bottom shows how many
  items are selected. Press **Actions** to open the actions above it, and press it
  again to close them. They take at most half the screen, so scroll inside to reach
  them all. The Escape key closes the actions first; press it again to leave
  selecting.

The actions are:

- **Move** to a location
- **Change type**
- **Set status** — Want to / In progress / Paused / Did not finish / Finished, or clear it
- **Add to / remove from wishlist**
- **Set series** (or clear it)
- **Set language** (or clear it) — pick from the book-language list, the
  same one the item edit page uses. It is longer than the preferred search
  language list in Settings and has both Chinese scripts
- **Set disc format** (or clear it) — changes only the DVD / Blu-ray items in
  the selection, and the message says how many. It replaces the whole value, so
  set combo packs separately. See [Disc formats](items.md#disc-formats)
- **Add tag** / **Remove tag** — type a tag name or pick one, then choose the
  button. Removing a tag from the last item that carries it deletes the tag.
- **Visibility** — **Everyone in this library** or **Owners and members
  only**, then **Apply**. See
  [Users & roles → Private items](users-and-roles.md#private-items).
- **Digitization (every disc)** — **Not digitized**, **Digitized**, **Digitized
  and checked** or **Skipped**, then **Apply**. It changes only the DVDs, CDs,
  vinyl and cassettes you own, and the message says how many items it changed
  and how many it left alone. It sets the state and never touches a note. The
  bar has it while the feature is on. See
  [Digitization](items.md#digitization)
- **Borrowed from** and **Due back** — note what you borrowed, or move the date of
  loans you have, then **Apply**. Items you own are left alone unless you tick
  **I do not own them**. The message names what was left alone and why, and only
  those items stay selected. The bar has it while Lending is on. See
  [Lending → What you borrowed](lending.md#what-you-borrowed)
- **Delete Selected** — moves the items to Trash, and selecting ends when all of
  them have moved. If some cannot be moved,
  Shelf says how many it moved and why it stopped, and keeps the rest
  selected so you can press it again. A very large selection can reach the
  request limit; the message then says how many seconds to wait

**Select** is for members and owners, and the bar shows only what your role may do. Move,
Change type, Set status, the wishlist action, Set series, Set language and Set
disc format are for the library's **owners** only, and only an owner sees them. Add tag, Remove tag, Visibility, Digitization and the borrowed fields are for
**members and owners**. Delete Selected moves items to Trash and needs a
**member** or owner too. Bulk actions are immediate — filter carefully first.
Only Delete is undoable (restore from Trash); a tag you added by mistake is
removed the same way it was added, a Visibility change by applying the
other choice, and a Digitization change by applying the state the items had
before. **I do not own them** is undone
[one item at a time](lending.md#what-you-borrowed). A bulk action whose target no longer exists — a location
deleted from another tab while the bar was open, say — is refused with a
message and changes nothing.

## Selecting across pages

Browse loads 60 items at a time as you scroll. **Select All** adds the items
loaded so far to your selection. To work on a whole set, narrow the filters,
scroll to the end of the list, then press **Select All**.

Your selection stays when you change a filter, the search or the sort order, so
you can collect items from several searches. The count says how many of them are
[not in the list](#bulk-editing).

## Search tips

- **Type the words you remember, in any order.** Every one must be in the title,
  subtitle, original title, author, series or narrator, at the start of a word:
  `pigeon willems` finds *Don't Let the Pigeon Stay Up Late!* by Mo Willems, and
  `tolk` finds Tolkien. In a script without spaces, such as Chinese or Japanese,
  a word can be anywhere.
- **Capitals, accents and punctuation do not matter**, and `and` finds "&":
  `maple and willow` finds *Maple & Willow Together*, `lillys` finds *Lilly's*
  and `jose` finds *José*.
- **Small words are optional**, such as "the", "of" and "and". They are those of
  the language you use Shelf in. Chinese has none.
- **An article finds its issue.** The search also reads the titles and authors in
  the [contents of an issue](periodicals.md#contents-of-an-issue), not the pages,
  and names up to three articles that fit under the result. The words must be in
  one article, but some may be in the issue itself: `christian studies behr` finds
  the article by Behr in the *Journal of Early Christian Studies*. In **Best
  Match**, items that hold all the words themselves come first. A search of your
  other libraries does not read articles.
- **When nothing has every word**, Browse lists up to 12 **Close matches** with at
  least half of them, the best first: `maple and willow aprt` still leads to
  *Maple & Willow Apart*. Your other filters still apply. Close matches are not
  counted as results and cannot be selected, and the API does not return them.
- The text exactly as you typed it still matches too, also in the middle of a
  word or a number.
- Type an ISBN, or the barcode of a game or disc, to jump straight to that item.
- Series filter lives on the [Series](series.md) page rather than here. Browse
  can [sort by series](#sorting).

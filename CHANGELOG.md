# Changelog

All notable changes to Shelf are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **Custom links under a search in Browse.** A link whose address uses `{query}`, such as
  `https://library.example.org/search?q={query}`, shows below the results and opens the other site with the text you typed.
  Add it in **Settings → Library → Custom links**. Proposed in [#334](https://github.com/dgahagan/shelf/issues/334).

### Changed

- **Item page: Edit, Add another like this and Delete stand under the title**, above the details. Before, they came after
  the synopsis, the reading history and the loans, so you had to scroll down to them. Proposed in
  [#369](https://github.com/dgahagan/shelf/issues/369).

## [0.195.0] - 2027-01-01

### Changed

- **Browse shows its covers sooner.** Search, Type and the sort order share one line with a **Filters** button, and the
  other filters fold behind it on every screen, as they already did on a phone. A filter that is on still shows as a chip
  above the results, with its ×, while the panel is closed. Browse remembers in this browser whether you left the panel
  open, and `f` opens and closes it on a computer too. Proposed in [#369](https://github.com/dgahagan/shelf/issues/369).
  Contributed by [@GpsM2](https://github.com/GpsM2) in [#370](https://github.com/dgahagan/shelf/pull/370).
- **Photo Intake** and the search for missing covers also find books whose author Open Library writes in two scripts at once,
  such as *Dragon Ball Z, Vol. 1* by 鳥山 明 [Akira Toriyama]. The edition has to be in your search language. In a German
  search, *One Piece, Band 1: Das Abenteuer beginnt* is found too.
- **Importing an archive:** if more than 20 items cannot be imported, the preview and the report now say how many more there
  are after the 20 they name.

### Fixed

- **Manga and comics:** a row for one volume no longer gets the ISBN of a thick edition that holds several. *Bleach 1* got the
  book with volumes 1 to 3, and *Rurouni Kenshin, Vol. 3* the one with volumes 7 to 9. Now **Photo Intake** and the search for
  missing covers take the single volume, or nothing if Open Library does not have it. This works if the title says what the book
  is, such as *3-in-1*, *VIZBIG*, *Omnibus* or *Deluxe*, and for manga often also if only the number of pages shows
  it. If you have the thick edition, write that in the title, such as *Berserk Deluxe 1*.
- A title with two different numbers for one series, such as *Naruto, Vol. 1 (Naruto, #2)*, gets no ISBN any more.
- **Fetch synopsis** follows the same rules. It no longer takes the text of *Saga, Vol. 1* for *Saga, Book 1*.
- **Fractions in titles:** *Ranma ½* and *Ranma 1/2* now count as the same title, for example in Photo Intake, on the
  **Duplicates** page and in the syncs. Until now Shelf read the ½ as the number 12.
- **Borrowed books:** if you pressed **Returned** on the page of a book, went back to its edit form with the browser and saved,
  Shelf recorded a new loan and put the book back on its old shelf. Now the form shows the book as returned. What you typed in
  other fields stays. If the edit form was open in another tab, your other changes are saved, and Shelf tells you that the loan
  has ended. You can still tick **Borrowed** again when you borrow the book once more.
- **Importing an archive:** the reasons why an item cannot be imported are now in plain words, and every line names the title of
  the item.
- **Importing an archive:** the preview now counts every item that the import will refuse. Until now it missed items with a list
  or a far too large number in a field such as the year, the notes or the page count.
- **Importing an archive:** a text in a number field, such as `x` as the value or the number of players, was imported, and then
  Browse failed for the whole library. Now such an item is refused. A page count or a series number that is not a number is
  left out instead, because older versions could store one, and the report says so. An empty text is no value.
- **Browse, the item page, Statistics and the valuation report** open again if the library already holds such a value.
- **Importing an archive:** a title with a broken character made the preview fail for the whole file. Now only that item is
  refused, and the others are imported.
- **Scan page:** if the database was busy for a long time while Shelf wrote the scan history, the answer took 10 seconds. Now it
  takes about 5.

Books that already have a wrong ISBN keep it. You can correct it on the edit page of the book.

## [0.194.0] - 2027-01-01

### Changed

- **Importing an archive:** the preview now says why an item cannot be imported, before you import. It names the first 20.
  Until now it showed only how many there are, and the reasons came after the import.

### Fixed

- **Browse, small covers:** the marks on a cover no longer cover each other or the select box. This happened mostly in German
  and French, with words such as *Wunschliste* or *Liste de souhaits*. If a word is too long for a small cover, its end is cut
  off. Point at it with the mouse to see all of it. Screen readers still read the whole word.
- **Borrowed books:** if you gave a book back in the edit form, pressed Back in the browser and saved again, the book was put
  back on its old shelf. Now it stays off the shelf. A location you choose yourself is kept.
- **Scan page:** if Shelf saved an item but could not write the line in the scan history, the page said that the scan had
  failed. Now it shows the item as saved, and the server log has a warning.

## [0.193.0] - 2027-01-01

### Fixed

- **Photo Intake** now finds more books whose title is written in another usual way:
  - with a note about the series in brackets, as Goodreads does: *Harry Potter and the Chamber of Secrets (Harry Potter, #2)*
    or *The Hunger Games (The Hunger Games, #1)*;
  - with the name of the series in front: *The Lord of the Rings: The Fellowship of the Ring*;
  - a volume: `Vol. 1` also finds `Volume 1` or just `1`. `Book 1` is not the same as `Vol. 1`, because in comics it is
    often a thicker book.
- **Photo Intake** also finds books whose author Open Library shows in another script, such as *Naruto, Vol. 1* by Masashi
  Kishimoto (岸本斉史).
- For these titles Shelf takes no book if it is not sure. The row needs an author, and the edition has to be in your search
  language. If Open Library adds words that your title does not have, such as the name of the volume, *light novel* or
  *Compendium*, the book is not taken. So some volumes are still not found. It helps to type the title as it is on the
  cover. The title you confirmed stays as it is.
- The search for missing covers finds these books too. It now prefers an edition in your search language, as **Photo
  Intake** does.
- **Fetch synopsis** asks Open Library again without the note in brackets or the name of the volume.

A book that was found before is looked up as before. For one that was not, Shelf may send one more request to Open Library.

## [0.192.0] - 2027-01-01

### Fixed

- **Title search for books:** the ISBN, publisher, year and cover on a card now belong to the same edition. Before, a card
  could show the publisher of one edition and the year of another beside the ISBN. **Add** looks the book up by that ISBN.
  Open Library sometimes has two records for one ISBN, so the year or the cover of the added book can still differ from the
  card.
- **Title search for books:** the title on a card now takes two lines if it needs them. On a phone it was cut off after about
  15 letters.
- **Photo Intake:** a book found by its title now gets its ISBN, publisher, year and language from one edition. If Open
  Library does not know one of them, the field stays empty. The number of pages is filled only if the book has a single
  edition, because Open Library gives an average otherwise.
- **Photo Intake** also takes the ISBN of an edition whose title only adds a series or an edition in brackets, such as
  *Children of Dune (Dune Chronicles, Book 3)*, or a subtitle if the author fits. Another volume, a boxed set or a study
  guide is still refused.
- **Photo Intake** and the search for missing covers take nothing if Open Library has several books with your title by the
  same author and your title does not say which one you have. An example is *Dune* by Brian Herbert, which can be *House
  Harkonnen* or *House Corrino*. Add the subtitle to find the right one.
- **Missing covers:** for a book that has an ISBN, a cover found by its title is now the one of the edition found. For a book
  without an ISBN, Shelf first takes the cover that Open Library shows for the book, because the cover of a single edition is
  sometimes only a scanned title page. If your search language is not English, or the book has your title only in
  translation, it first takes the cover of the edition, so that you do not get a cover in another language.
- Shelf now asks Open Library for editions that have an ISBN, and for one in your search language. Before, it often got a very
  old edition and then took the ISBN of any other, sometimes in another language.
- **Hardcover:** a book that Shelf looks up there by its ISBN, or imports from your Hardcover library, gets the year of its
  edition. Before, it got the year in which the book first came out. That year is still used if the edition has no date.

Books that are in your library already are not changed, with one exception: a Hardcover import that is set to overwrite also
puts the new year on books you have.

### Changed

- A title search card says when the book was **First published**, if that was before this edition. If the edition has another
  title, such as a translation, the card shows that title and names the original below it.

## [0.191.0] - 2027-01-01

What you borrowed from a friend or a public library now shows up in the rest of Shelf too.

### Added

- **A Borrowed filter in Browse**, with the number of items. It shows everything you still have to bring back, and it
  works with the other filters and in saved searches. It appears once something is borrowed.
- **Note a whole stack at once.** Select the items in Browse and fill in **Borrowed from**, **Due back** or both.
  - A date alone moves the date of the loans you have, for example after a renewal.
  - An item you own is never changed without a word. Tick **I do not own them** if you scanned the library's books in and
    they now count as yours. Shelf says how many items that changed. A book you lent to somebody stays yours.
  - Shelf says which items it left alone and why, and keeps those selected. The message stays until you close it, and
    the name and the date stay filled in.
- **Borrowed, not bought?** If you scan a book from your wishlist, Shelf takes it for bought. The card now has a link to
  the edit form, where you can say that you only borrowed it.
- **Trash says that a book must still go back**, from whom it is and when it is due. Shelf does not remind you of it while it
  is in Trash.
- **The portable archive carries what you borrowed**, returned loans too. An import adds them to new items only.
- **API:** every item has a field `borrowed` with the lender, the day it came, the due date and whether it is overdue, and
  the list takes the filter `borrowed=1`.

[What you borrowed](docs/user-guide/lending.md#what-you-borrowed) has the details.

## [0.190.0] - 2027-01-01

### Added

- **Check before adding** now shows the cover of a CD, record or cassette. It appears when MusicBrainz says that there is a
  front cover. Without one, the card shows a **?** as before. The card does not wait for the picture.

### Changed

- A magazine's card that asks **Is it one of these issues?** shows the answers as a list of round buttons instead of a
  list that opens. You can change the answer until you press **Add confirmed issue**.

### Fixed

- You can scan the next barcode while a magazine's card is open, wherever the cursor is on that card. The scan is no
  longer lost or added to what stands in a field, and the scanner's Enter no longer adds the issue. Enter in a field of
  that card does not add it either: press **Add confirmed issue**.
- On the Scan and Shelf Fill pages, a barcode scanned while the cursor is in a title, a tag or another field of a card or
  form is now a new scan. Before, it became part of that text. An eight-digit barcode or a copy barcode of your own still
  becomes part of the text, because Shelf cannot tell it from something typed.
- A volume, issue number, date or cover date that is a barcode or an ISBN is refused, and so is a date with an impossible
  year. To correct an issue that got one, open the magazine and edit it. A real number of 10 or 12 digits can look like a
  barcode by chance: put a hyphen in it.
- **Is it one of these issues?** lists the issues newest first, and No. 2 no longer comes after No. 11.
- **Check before adding**: a picture that cannot be loaded leaves a **?** in its place. In the camera view, **Add** and
  **Cancel** no longer move down when the picture appears.
- **A key with a line break in it could end up in the log.** This needed an Audiobookshelf token with a line break inside
  it, or one at its end when the token came from the environment variable `ABS_TOKEN`. Each failed sync then wrote the
  whole token, readable, into the server's log and into **Logs** in the account menu. A backup holds those entries too.
  The same happened with part of the password in an address of an HTTP proxy, if the address was not written correctly,
  and **Test** for IGDB could show a client ID with a line break on the page.
  - Shelf no longer sends such a key. It says that the key has a line break, or a character that cannot be sent, and the
    key is in no log and no message. LibraryThing is the one exception: its token is part of an address, where such a
    character is sent in coded form. That does no harm, and the token is in no log either.
  - **If your Audiobookshelf sync ever failed for this reason**, open **Logs** and filter for `Illegal header value`, and
    look for the same words in the log of the container. If your token is there, make a new one in Audiobookshelf, delete
    the old one there, and enter the new one in Shelf. Do the same with a proxy password after `Invalid port`. Shelf does
    not remove old entries at the update. It deletes entries after 30 days, but not those in older backups.
  - Settings refuses such a key when you save it, names the field and keeps what you typed. Before, it was stored, and
    only the next test or sync failed.
  - Settings and your **Account** page also refuse a key with a space inside it. If you paste a key that was copied across
    two lines, the browser makes a space of the line break, and you see only dots. A Hardcover token may still begin with
    `Bearer `, and a key with a space that is saved already stays in use.
  - In **Photo Intake**, such a key of a provider that you did not choose does not stop the save. Shelf leaves it out and
    says so.
- White space or a line break around a key or an address from an environment variable no longer matters. Before, the
  service refused the key, or the sync failed.
- A Hardcover token that Hardcover refuses is no longer tried every five minutes without end. The scheduled sync of the
  reading status now waits longer after each failure, up to an hour, for each person alone. A new token is tried within
  five minutes.
- A loan reminder that cannot be delivered is no longer sent again every five minutes. Shelf waits longer after each
  failure, up to an hour, for each address alone. A new address, or another format, is tried within five minutes.
- After failed syncs with Audiobookshelf or Kavita, a corrected address or key is tried within five minutes. Before,
  the scheduled sync could wait up to an hour more.
- **Remove saved credentials** on the IGDB card now removes the client secret too. Before, only the client ID went, and
  the secret stayed in the database, encrypted. If you removed them in an older version, tick the box once more.

## [0.189.0] - 2027-01-01

### Added

- **Merge a magazine issue you entered twice.** The Duplicates page now has a third list, **Same magazine issue**, for
  example for an issue that you scanned and later typed by hand. It shows the publication, volume, number, date and
  barcode of both, and marks what the merge will copy.
  - Two issues are offered only if the number, the date or the barcode agrees and nothing contradicts it. The same title,
    volume or year alone is never enough. Press **Not duplicates** for a pair that is two issues after all.
  - If you answer **No, it is another issue** at a scan, the new issue is not offered with the ones it was asked about.
  - It also finds an issue that stands under two titles of one magazine, such as "Kosmos" and "Kosmos (London)". The
    merged issue goes to the publication with the ISSN.
  - [An issue you have twice](docs/user-guide/periodicals.md#an-issue-you-have-twice) has the details.

### Fixed

- The Duplicates page opens quickly in a library with thousands of items. Before, it took seconds, and every other page
  waited meanwhile.
- **Returned** asks first when the item has several copies, because all of them lose their location. Before, one press
  emptied them all, also for a book of yours that you had ticked as borrowed by mistake. Unticking **Borrowed** in the
  edit form asks too.
- A borrowed copy in Trash, or one that was marked as left, no longer turns into one of yours. Shelf now refuses to merge
  its record with yours until you press **Returned**.
- A copy that you restore after **Returned** no longer comes back with its old location.
- An edit form that was open while somebody else recorded and ended a loan no longer makes the book yours again, and no
  longer puts it back on its old shelf.
- Contents of an issue: an article that was saved although no answer came is no longer stored a second time when you
  correct it in the form and add it again. If you empty the whole form first, Shelf takes what you type next for a new
  article, and both are in the list.
- Contents of an issue, **Put these numbers back into the titles**: after **Swap title and author** the number no longer
  lands in front of the author. Articles whose pages you changed yourself get no number back, and Shelf now says which.
- Contents of an issue: if you empty the form after **Show it in the form**, the articles that wait are offered again.
  Before, they had no button until you typed another article.
- A barcode scanned while the list "Is it one of these issues?" is open no longer jumps to another line. But the scanner's
  Enter still takes the line that is marked. If you moved the mark with the arrow keys or the mouse, check the answer
  before you confirm. The scan itself is lost: close the list first, or scan again. Typing a letter no longer jumps to a
  line in this list; use the arrow keys or the mouse.
- Upcoming: after **+ Wishlist** with the mouse, the next title no longer gets a focus frame.
- Browse, smallest covers: **Wishlist** no longer touches the select box, and **New** no longer covers **Private**.
- A pasted list of articles is read better: pages such as `／１４５－１７２頁` no longer become the author, Japanese lines
  with only wide spaces between title, author and pages are taken apart, and `145～172頁` is read as a range of pages.
- A pasted table may have the start page and the end page in two columns. Shelf joins them if the first row names them so,
  or, without such a row, if the numbers of at least three articles fit together as pages.

## [0.188.0] - 2027-01-01

### Added

- **Note what you borrowed from a friend or a public library.** Tick **Borrowed** on the edit form, with the lender and
  a due date if you like. Browse marks the item, and **Borrowing** in the account menu lists everything to bring back.
  Press **Returned** when it is gone: the reading history stays, and the location is cleared. Asked for by
  [@GpsM2](https://github.com/GpsM2) in [#368](https://github.com/dgahagan/shelf/issues/368).
  - A borrowed item does not count as yours: not in the valuation, the owned numbers, Store Mode or a shared collection.
  - Scanning it, or giving it a place with Shelf Fill, does not make it yours. If you buy it, tick **I own this item**,
    and the loan ends.
  - The portable archive does not carry these loans yet. A database backup does.
- **A reminder before the due date**, for what you borrowed and for what you lent: three days before, once for each due
  date. You can change the number of days, or turn it off with 0, under Settings → Library → **Lending**. A borrowed item
  that is overdue is in the daily message until you return it. The notice bell shows both.
- **Change date** on a loan sets a new due date, also for items you lent.

### Changed

- Messages about loans are no longer sent before 08:00, server time.
  [Lending](docs/user-guide/lending.md#what-you-borrowed) has the details.

### Fixed

- Shelf keeps answering when you move many freshly added books to Trash at once. Before, it could stand still for some seconds while it dropped their waiting covers.

## [0.187.0] - 2026-12-31

### Added

- **Find what you have not read yet.** The **Status** filter in Browse has a new first choice, **Unread**. It finds the items
  without a status and the ones you marked Want to read. The word follows the type: **Unwatched** for DVDs, **Unplayed** for
  video and board games, and **Not started** for jigsaw puzzles and when no single type is chosen. It works with the other
  filters, saved searches and **Surprise me**. Asked for by [@GpsM2](https://github.com/GpsM2) in
  [#367](https://github.com/dgahagan/shelf/issues/367).
  - Its number includes the Want to read items, so one book can be counted under both choices.
  - Music and magazines are left out, also if you gave one a status.
  - In the API it is `reading_status=unread`.

## [0.186.0] - 2026-12-31

Small faults from earlier test drives, mostly in Photo Intake, series, wishes and magazines.

### Changed

- When Google Books knows only books with another ISBN than the scanned one, Shelf no longer uses them. It takes a Google Books entry without an ISBN if there is one, and otherwise says that nothing was found.
- Photo Intake: when the photo shows an edition that is in Trash and you have the book in another edition, nothing is restored. The row says "already in library; this edition is in Trash", with a link to Trash.
- A magazine's card that asks **Is it one of these issues?** names the number and date of each issue first, then **in Trash** or **On your wishlist**, the location and the title. On a phone the part that differs is no longer cut off.
- When the card needs that answer after you press **Add confirmed issue**, the question has the keyboard focus. A barcode scanned at that moment still goes to the barcode field and does not change the answer. After a scan with the camera the focus stays where it is.

### Fixed

- **Retry ISBN** on the item page now says whether it found a cover, and why not. The page reloads only when there is a new cover.
- An ISBN lookup on Google Books uses the book that names the scanned ISBN, not just the first one in the answer.
- Photo Intake: a misread ISBN no longer brings a different book back from Trash. When no catalogue knows the ISBN, the row stays in the list and names the title in Trash.
- The CSV import finds a book whose ISBN is stored in an older form, for example with hyphens, and no longer adds it a second time.
- The Komga sync, the link from an audiobook to its book, and "Also in" on the card after a scan find a book whose ISBN is stored in an older form.
- Photo Intake: after a second **Add**, the Done list still shows what the first one added.
- Photo Intake: the rows look locked while an Add is running.
- On the Series pages, **+ Wishlist** no longer leaves the old line with "possibly missing" on the card. The line goes away until the page loads again.
- A slow **Check completeness** or **Refresh** no longer shows a book as missing when you put it on the wishlist in the meantime.
- After **+ Wishlist** on a series and after **Fetch synopsis**, the keyboard focus stays in its place. After **+ Wishlist** on the Upcoming page it goes to the next book. A synopsis that was found on the item page is now also announced.
- Trip list: the line about books that were not added no longer names a book that can be packed again when you load the page, and it cuts each title after two lines.
- A tag you typed on the page of an item or a series and did not save yet is no longer lost when **Reading as** is changed in another tab. The page stays and says why.
- Photo Intake settings: a wrong image size in the hidden fields of a provider you did not choose no longer stops you from saving. The size saved for that provider stays.
- One odd entry in the answer from Google Books no longer ends the whole magazine search.
- A wish with two copies that you buy at the shelf of the second one no longer moves the first copy there. The copy on that shelf becomes the primary one, and the first copy stays where it is. The same goes for a CSV row that says you own it now.
- Photo Intake: a book with another name in brackets, such as *Dune (House Atreides)*, no longer buys your wish *Dune*. The row comes back and you decide. A common edition or format in brackets, such as *(Paperback)* or *(Large Print)*, still counts as the wish.
- An issue in Trash with the same number, volume or cover date as the scanned one, and nothing that contradicts it, is offered in that question. Before, Shelf added a second issue without a word. It is restored only if you choose it, or if it is surely the same issue, as before.
- The card no longer offers issues that it then refuses, when the ISSN belongs to a publication with another title. The guide now says what to do: first change the publication of the issue you added by hand, on its own page.
- If the issue you chose no longer fits what you typed, and there is no other to choose, the card says so and how to go on. Before, it said "Choose again" without a list.
- The browser tab shows Shelf's icon. Before, no page named one, so the browser asked the server for `/favicon.ico`, which with `SHELF_BASE_PATH` is an address outside Shelf.
- In Firefox, the frame around the selected line in the bell's list is no longer cut off.

## [0.185.0] - 2026-12-31

### Added

- **The ebooks of a Kavita server appear in Shelf.** Enter the address and an auth key under Settings → Integrations →
  **Kavita**, choose the libraries, and press **Sync Now**. After that Shelf syncs once a day by itself; you can choose weekly
  or off. Each ebook gets its details and its cover from Kavita, and an **Open in Kavita** button. A new one is linked to the paper
  book or the audiobook you have. An eBook you already have with the same ISBN, or the same title and author, is not added
  twice; it gets only the details it lacks. Asked for by [@Beccabee76](https://github.com/Beccabee76) in [#335](https://github.com/dgahagan/shelf/issues/335).
  - What you change in Shelf stays until Kavita has a new value for it. A book that leaves Kavita stays in Shelf without the
    button.
  - It needs Kavita 0.8.9 or newer. It takes only libraries of the type Book or Light Novel, so no comics or manga, and no
    reading progress. Nothing is changed in Kavita.
  - The card says when the last sync ran, and why if it failed.
  - The feature **Kavita** starts off if you have Komga turned off. [Kavita](docs/kavita.md) has the steps and the limits.

### Fixed

- After you merged an item that came from Komga or RomM into another one, its link was gone, and the next sync added the
  item again. The link now moves to the item you keep, and that item keeps its own details.

## [0.184.0] - 2026-12-31

### Added

- **The contents of a magazine or journal issue.** The page of a magazine can list its articles, each with a title, an
  author and pages. Press **Add contents** to type them one by one, or paste a whole list and correct it before it is
  added. You can change, move and delete them later. Asked for by [@morcousw](https://github.com/morcousw) in
  [#312](https://github.com/dgahagan/shelf/issues/312).
- **The search in Browse finds an issue by the title or author of an article in it**, and names the article under the
  result. The search in your other libraries and the API do not look at articles.
- The portable archive carries the contents, and merging two items keeps the articles of both.
  [Periodicals](docs/user-guide/periodicals.md#contents-of-an-issue) has the details.

## [0.183.0] - 2026-12-31

### Added

- **Add an issue of a magazine or a journal by hand**, without a barcode: from the Periodicals page, from the page of a
  publication, or in **Add by hand** on Scan with the type Magazine. Enter the publication and a volume, a number or a
  date, which can be a month, a year or a season such as Spring 2024. The publication stays filled in for the next issue.
  Asked for by [@morcousw](https://github.com/morcousw) in [#312](https://github.com/dgahagan/shelf/issues/312).
- **Publication and issue** on the page of a magazine changes its publication, volume, number and dates, also for one you
  scanned. A corrected title changes the publication for all its issues. A magazine you added as a plain item gets its
  publication there.
- If you later scan the barcode of an issue you added by hand, Shelf saves it with that issue, or asks if it cannot tell.
  It also asks about an issue you scanned before, if at least one of the scans had no add-on, nothing contradicts,
  and the volume, the number or the cover date is the same.
  [Periodicals](docs/user-guide/periodicals.md#add-an-issue-by-hand) has the details.

### Changed

- The title of a new issue names its volume too: *Vol. 2 No. 1*. Titles you already have stay until you change the issue.
- Without a full barcode, Shelf takes two issues for the same one only if volume and number, number and year, or the full
  date agree and nothing else contradicts it, or if you enter the very same thing twice, such as only *No. 37*.
- A scan no longer renames a publication. The card proposes the title you have for its ISSN, and refuses another one.
- Arranging a shelf by issue, and the page of a publication, sort issues with and without a full date together. The year
  can come from the cover date.

## [0.182.0] - 2026-12-31

Shelf now tells you more about its own updates: what you would get before you update, and that it was updated after.

### Added

- **The notes of every version you would get.** When the update check or **Check now** finds a newer version, the page
  *What changed* shows the notes of each version since yours, not only the newest. Shelf reads the latest 100 versions; if
  yours is older, the page says that there may be more. It is still one request to GitHub, and it does not say which
  version you run. Asked for by [@GpsM2](https://github.com/GpsM2) in [#327](https://github.com/dgahagan/shelf/issues/327).
- **The bell says when Shelf was updated**, for server admins. The line leads to what changed, and goes once you have
  opened that page. Asked for by [@GpsM2](https://github.com/GpsM2) in
  [#327](https://github.com/dgahagan/shelf/issues/327).

### Changed

- A second press on **Check now** while GitHub has not answered yet says so.
- When a check fails, the page says when Shelf found the newer version that it still shows.
- While the page shows a newer version, it says that **Save** with the box not ticked makes Shelf forget it.

## [0.181.1] - 2026-12-31

### Fixed

- **iPad: a link to Shelf on another website opened a download instead of Shelf.** Reported by
  [@iotfun6](https://github.com/iotfun6), with the cause and a fix, in
  [#366](https://github.com/dgahagan/shelf/issues/366).

## [0.181.0] - 2026-12-31

An app can now change your library, if you let it: it can scan, lend and return with an API token that you made for that.
Every token you already have stays read-only.

### Added

- **API tokens can be allowed to make changes.** Tick **Allow changes** when you make a token on the Account page. An app
  can then use `POST /api/v1/scan` to add, wish for, look up, move, lend and return by barcode, and lend or return an item
  by its id. It can also read your borrowers and locations. Such a token cannot delete items or change settings, and it
  can make changes only while you may edit the library. It never sees or changes a private item: a scan of one says only
  that it is already in the library. If another item has the same barcode, the scan uses that one. [API](docs/API.md#writing-scan-lend-return) has the details. Asked for in
  [#352](https://github.com/dgahagan/shelf/issues/352). Contributed by [@joshmans](https://github.com/joshmans) in
  [#357](https://github.com/dgahagan/shelf/pull/357) and [#358](https://github.com/dgahagan/shelf/pull/358).
- The token lists, on the Account page and in Settings → Users, mark the tokens that can make changes.

### Changed

- In `/api/v1`, every error in JSON now has `ok`, `error` and `message`: also for an address that does not exist, a wrong
  method, a body that cannot be read, an id that is not a whole number and a call from another site. The status codes are
  the same.
- The OpenAPI schema of `/api/v1` lists the errors that each address can answer.
- On the Account page, **Create** is now below the name of a new token. After it, the keyboard focus is on **Copy**.

### Fixed

- **Add** and **Wishlist** say that a book is in Trash, and offer **Restore**, when no source knows its ISBN. Before, the
  Scan page said only that it was not found.

## [0.180.0] - 2026-12-31

Small faults from earlier test drives. Most of them are places where Shelf left something out, or stopped, without saying
why.

### Changed

- **If your role was lowered while a page was open, Shelf now says so** when it refuses something you do there. Before,
  it opened Home without a word, showed a white page with *Forbidden*, or said only *Scan failed* or *Save failed*. A tag
  typed on an item page and the synopsis of a series stay in their fields. The buttons for several items on Browse say
  only that Shelf did not allow it.
- A page that reloads because **Reading as** was changed in another tab says why. If a scan was not sent, or had no
  answer yet, it says that the list is kept.
- The item edit form no longer reloads then, once you have changed something in it. Switch back and save.
- The message after a scan also says which location a bought wish got, and what to do with a wish that is in Trash.
- Store Mode says when a book was just added to your wishlist, on the card and to a screen reader.
- Store Mode says **In Trash** for a disc in Trash after a reload and offline too. With a connection, it checks at each
  scan whether the disc was restored.
- When GameUPC cannot be reached, the scan card and the message name it, and the card offers the form to add the game by
  hand. The message also names another source that failed, if the card does.
- An import from Goodreads, StoryGraph, LibraryThing or Libib says how many finish dates it left out, because the date is
  in the future or is not a full date. It names the first 20 rows with their titles.
- On a series, **Fetch synopsis**, **Save synopsis** and **Check completeness** say how long to wait after too many
  requests.
- Empty rating stars are outlines, and easy to see in both themes.

### Fixed

- Browse, changes to several items at once: when Shelf refuses one or has an error, the message gives the reason and not
  a program error.
- Some buttons, for example in Settings and on a series, said only that the connection or the action failed. They now
  say when you are signed out, or when your role or account no longer allows it.
- A finish date in the future from Hardcover or a Shelf archive is left out, as in the other imports. The archive import
  names the item by its title.
- A LibraryThing book whose read date is in the future comes in as Read, without the date.
- A series with more than 1,000 entries at Hardcover no longer gets the **Complete** badge by itself.
- Dark theme: calendar icons, date pickers, open lists and tick boxes are dark too.

## [0.179.0] - 2026-12-31

The test with the Orca screen reader was repeated on 0.178.0, and this release does what was left. It also corrects a
fault in the CSV import.

### Changed

- **Lending an item and taking it back now say so:** "Lent to Sam", "Returned from Sam". Saves on a music page say
  "Saved".
- Enter in an empty tag field does nothing. It showed an error before.

### Fixed

- **CSV import: "Update duplicates" now takes over a changed title too.** It updated the author, publisher and year, but
  left the title as it was without saying so. This applies to Shelf's own CSV and to other plain CSV files, for rows with
  an ISBN. Files from Goodreads and the other apps still never change a title. Reported by
  [@originalnunch](https://github.com/originalnunch) in [#364](https://github.com/dgahagan/shelf/issues/364).
- **Scan: two barcodes could run together.** When a scan is refused because no borrower or location is chosen, the next
  scan now replaces it in the field.
- With a screen reader:
  - Every field and list box has a name, for example the borrower in Scan's Lend mode, and the location and language in
    "Add by hand".
  - Remove, Delete, Restore, Revoke and Clear buttons in Settings, under My Account, in Trash and in the bulk edit bar
    say what they act on.
  - A new library's invite link and a new API token are announced when they are ready to copy.
  - Store Mode no longer reads a new book out twice when the server answers quickly.
  - "Tags for this series" is a heading, so you can jump to it.
  - A reading status button is read out once after a change. Before, you heard "not pressed" and then "pressed".
  - "Tick all boxes" on a music release says that the boxes are ticked.
  - Deleting a user or revoking a token says so, and the focus stays in that part of the page.
- My Account: Enter in the token name field creates the token.

## [0.178.0] - 2026-12-31

Shelf was tested by keyboard with a real screen reader, Orca. This release fixes what that test found, and some of it
helps everybody. It also carries a contribution by Lars Vilhuber.

### Changed

- **A save now says so.** Saving an item, a location or a setting shows a short message on the next page. The same goes
  for tags, borrowers, platforms, share links and features in Settings, for moving an item to Trash, and for deleting it
  permanently. A borrower or platform that is already in the list is no longer ignored in silence.
- **Tags can be typed one after the other, also on a slow connection.** Adding or removing a tag on an item or a series
  is confirmed, and the keyboard stays in the field. A tag that could not be saved comes back into the field.
- After you choose a reading status, restore something from Trash, remove a filter or close a menu with Escape, all with
  the keyboard, it goes on from the same place.
- The shortcut help and the six help boxes in Settings are real dialogs: Escape closes them, and you return to where you
  were.
- **Matching a music release is quicker.** **Tick all boxes** on the review form ticks every field at once, and **Save**
  now fetches a missing cover too. Contributed by [@larsvilhuber](https://github.com/larsvilhuber) in
  [#363](https://github.com/dgahagan/shelf/pull/363).

### Fixed

- The Delete button on an item page showed `{"ok": true}` for a moment.
- An item could be saved with an empty title, and a borrower added with an empty name.
- With a screen reader:
  - A refused sign-in, setup or invitation says the reason at once.
  - Every filter on Browse, the search field and the bulk edit fields have a name. After a search or a filter, Browse
    says how many items it found, and so does the title search in Store Mode.
  - The button that removes a filter says which filter, and "Remove tag" says which tag.
  - The scan modes, Grid and List, the reading status and the sections of Settings say which one is chosen. If Scan opens
    in another mode than Add, it says so.
  - A card on Browse says its title once, and its reading status. Select mode says how many items are selected.
  - The charts on Stats and in the wrap-up can be read as text.
  - The sections of an item page are headings, so you can jump between them.
  - "Lend this item" says what to do when there are no borrowers yet, and the choice of the due date has a name.
  - Store Mode no longer reads the ISBN of an unknown book twice.

## [0.177.0] - 2026-12-30

See what a used disc, game or book really sold for, and say how many you own when you merge duplicates.

### Added

- **Store Mode can link to eBay's sold items.** After a scan there is a link by barcode and, when Shelf knows the title,
  one by title. The title search has one too. Your phone opens eBay itself, so the links work in a shop where it cannot
  reach Shelf. They are off until a server admin picks an eBay site under **Settings → Library → Used price links**.
  Shelf shows no prices itself, eBay may ask you to sign in, and the links earn nothing.
- **Custom links can use `{barcode}`.** A link that uses only `{barcode}` also shows in Store Mode.
- **When you merge duplicates and Shelf cannot tell how many you own, the page asks.** Tick **I own both of these**, and
  the merged record gets a copy for each record you own. Leave it empty if you entered the same one twice.

### Fixed

- The Duplicates page promised two copies after every merge, also when the records had no copy on record. The text now
  says what really happens.

## [0.176.0] - 2026-12-30

Small points from the test drives of the last five releases.

### Added

- **Deleting a location tells you when it is the default location of a series.**
- **When you scan a wish that you bought, the card names the location** it got from its series.
- The completeness check says when a series is so long that Shelf reads only its first 1,000 entries.

### Changed

- **A finish date can no longer be in the future.** In a file import, such a date is left out and the rest of the row
  is imported.

### Fixed

- **With Auto, DVD or Video Game picked, the unknown barcode of an item in Trash offers Restore** instead of "Not found".
- **When GameUPC answers with an error, the scan card says so.** Before, it told you to check your connection.
- **If your role changes while Trash is open, the page stays** and says why the button did not work.
- **Store Mode keeps the list of older scans that were not saved** until you dismiss it or scan something new. It also
  says when the item is in Trash.
- A game platform that Shelf already has, such as Nintendo Switch, can no longer be added a second time.

## [0.175.0] - 2026-12-30

Long series are complete, and a book you bought goes to the shelf of its series.

### Changed

- **A book on your wishlist gets the default location of its series when you buy it,** if it has no location yet.
  E-books, digital music and synced items still get none.
- **Error messages stay on the screen for 8 seconds instead of 3,** so there is time to read them. Other messages stay
  3 seconds. The same error again renews the one on the screen.

### Fixed

- **Check completeness and the release radar see all volumes of a long series.** Before, translations filled up
  Hardcover's answer, and Discworld stopped at volume 10. Press **Refresh** on the page of a series
  to update it.
- **Store Mode:** a disc or game that an older version left waiting on your phone no longer goes on your wishlist as "Not
  a book barcode". The page shows its barcode and says that it is not in your library. Such entries that are already on
  your wishlist stay until you delete them.

## [0.174.0] - 2026-12-30

Ten small faults that turned up while testing the last releases.

### Changed

- **Puzzles, games and films have their own words for an earlier finish**, such as "Add a past play". A shared
  wishlist says "items" when it holds more than books.

### Fixed

- **When UPC Item DB closes the connection, a scan says that the lookup failed.** Before, it said "Not found", as if
  the barcode were unknown.
- **A board game in Trash is found when you scan it as a puzzle, and a puzzle when you scan it as a board game**, if
  no source knows the barcode. The card offers Restore.
- **CSV import reads a piece count the way a spreadsheet writes it**, such as `1,000` or `1000.0`.
- **Restoring one item or copy from Trash now shows a message.**
- **If your role was changed while a series page was open, saving its tags or location keeps the page and says why.**
  Before, it led to Home without a message.
- **On a phone, a very long word in a title or a location no longer makes an item's pages or Stats scroll sideways.**
- **Saving your display name while offline or signed out says that it failed.** Before, nothing happened and the Save
  button stayed off.
- **Store Mode: Sync now tells you to sign in when you are signed out.** Your scans stay in the list.
- **Screen readers** can read "Display name updated" to the end, and with "Check before adding" on they also say that a
  source did not answer.

## [0.173.0] - 2026-12-30

Jigsaw puzzles get a place of their own in your library, and notifications speak the language of the person who
gets them. Thank you [@Warlord71](https://github.com/Warlord71) for suggesting the puzzles.

### Added

- **Jigsaw puzzles are a media type of their own.** A puzzle has a brand, a number of pieces, a year, a barcode and a
  picture you upload, plus what every item has: tags, locations, copies, lending, the wishlist and a value. Its status
  reads Want to Do, In progress or Completed. Fill it in by hand, or set the type to Jigsaw Puzzle and scan: when the
  product list knows the barcode, Shelf fills in the name, the brand and often the pieces. Browse can filter by number
  of pieces, and the CSV file, the archive and the API carry it. If you filed puzzles as board games, you can change
  them all at once. See
  [Jigsaw puzzles](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#jigsaw-puzzles)
  ([#339](https://github.com/dgahagan/shelf/issues/339)).

### Changed

- **Notifications sent to ntfy or a webhook are in the language of the person who gets them,** instead of always in
  English. It is the language you picked on the Account page; somebody on Automatic gets the server's language. The
  server-wide address uses `SHELF_DEFAULT_LANGUAGE`. A webhook's body is still `{title, message}`, but a program that
  looks for English words in it can miss a message. See the
  [upgrade notes](https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md#after-upgrading-to-01730).

### Fixed

- **On the edit page, a board game has fields for its status, rating and barcode, and a record or cassette for its
  barcode.** Before, they appeared only when the item already had one.
- **Shelf Fill keeps the shelf when it does not know a barcode.** The add-by-hand form now has the shelf you are
  filling as its location. Without a session, the item was saved with no location.
- An overdue reminder says "1 day out", not "1 days out", and the test notification no longer speaks only of loan
  reminders.

## [0.172.0] - 2026-12-30

If you use Shelf with a screen reader, it now tells you what everyone else could only see. Some small faults are
fixed as well, among them buttons on Browse that could never work for a member or a viewer.

### Added

- **Screen readers now speak Shelf's messages:** every short notice, refusals and results on a page, scan results,
  scans that were not sent, and Store Mode's answer, also while a dialog is open. Errors interrupt, everything else
  waits its turn. This was checked with automated browser tests and not with a real screen reader. If something is
  silent, or said twice, please [open an issue](https://github.com/dgahagan/shelf/issues).

### Fixed

- **A link to one field in Settings shows that field on a slow device too.** The page could move after the jump and
  leave the field off screen.
- **With Check before adding on, the card says when a film, game, music or board game source did not answer.** In
  Wishlist mode it no longer names a location.
- **A member no longer sees bulk actions on Browse that only an owner may use** (Move, Change type, Set status, the
  wishlist action and Set series), and a viewer no longer sees **Select**. They always failed.
- **Store Mode for a viewer:** an unknown book is only checked. Before, it was queued and never sent, with the wrong
  advice to sign in.
- **Store Mode:** an unknown barcode of eight digits no longer goes on the wishlist as "Unreadable barcode", and the
  title search shows season 2 before season 10.
- On Browse in a wide window, the round **?** button no longer covers part of the bulk bar.
- **On Browse, the grid/list switch, Clear all and the × on the search chip now say when they fail.**
- **The "Already in your library" link on a series book stays after a reload.**
- **The archive import preview counts a record it would refuse as an error,** not as a new item or an update.
- A failed add on Discover says why, **Fetch synopsis** says how long to wait after too many requests, and the same
  failure twice on Upcoming shows one message.
- **Retry missing covers** no longer puts a book's cover on an item that was changed to another type while it runs.
- An odd cover link or page count from Google Books or NeoDB no longer ends a cover or magazine search.
- Several small texts that were always in English, or wrong for one item, are fixed.

## [0.171.0] - 2026-12-30

Standing in a shop with a second-hand film in your hand, you can now scan it and see whether you already have it.
A series can also have a default location, and eight small faults are fixed. Thank you
[@originalnunch](https://github.com/originalnunch) for the idea of the default location.

### Added

- **Store Mode knows your discs, games and music.** Scan one in the shop and it says **Owned**, **On wishlist** or
  **Not in library**, also without a signal. Open **Store** once while online after you upgrade, so that the device
  gets the new list. See
  [Discs, games and music](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/wishlist-and-store-mode.md#discs-games-and-music).
- **Search your titles in Store Mode,** also without a signal. It shows what each item is, so you find the DVD you
  have when the Blu-ray in your hand has another barcode.
- **A default location for a series.** Choose it on the series' own page. A book that joins the series and has no
  location gets it. No book moves when you set or change it. A book on your wishlist gets none, and neither do
  e-books, digital music and items from Audiobookshelf, Komga or RomM. The portable archive carries it. See
  [Default location for a series](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/series.md#default-location-for-a-series)
  ([#342](https://github.com/dgahagan/shelf/issues/342)).

### Changed

- **An unknown disc or game scanned in Store Mode is only checked, not saved.** Before, each one left an entry "Not a
  book barcode" on your wishlist, even for a disc you own. An unknown book still goes on your wishlist.

### Fixed

- **On Browse, messages no longer cover the fields of the open bulk bar.** They now show above it.
- **After Clear all, the next search on Browse is sorted by best match again,** also after a reload or Back. Pasting
  into the search box starts the search too.
- **If your role is taken away while you edit an item, Save keeps what you typed** and says why it was refused.
- **Before you merge a series into one that has its own tags,** Shelf now says that the tags of the old series are
  dropped.
- A very long word in a title or a location name no longer makes the Scan page scroll sideways on a phone.
- A book whose old volume number was stored as text no longer shows a "#" with nothing after it.
- Searching Music for a barcode without digits now says so and keeps what you typed.
- When Shelf refuses a sync, an export or another request, the message no longer promises a reason after a reload,
  and no longer speaks of saving when nothing was being saved.

## [0.170.0] - 2026-12-30

You can now tag a whole series, and new books get the tags by themselves. Thank you
[@originalnunch](https://github.com/originalnunch) for the idea.

### Added

- **Tags for a whole series.** Set them on the series' own page. A book that joins the series later gets them at
  that moment, whether you scan it, edit it or a sync adds it. One button adds them to the books you already have
  in the series, after it shows you how many. After that they are ordinary tags: you can remove one from a single
  book, and a sync does not bring it back. Removing a tag from the series changes no book. The portable archive
  keeps the tags of a series. See
  [Tags for a whole series](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/series.md#tags-for-a-whole-series)
  ([#342](https://github.com/dgahagan/shelf/issues/342)).

### Fixed

- **Check before adding: after Cancel, the camera no longer asks about the same item again at once.** It asks
  again when the item was out of view for three seconds.
- **On a phone, a long tag no longer makes the Settings page or an item's page scroll sideways.**

## [0.169.0] - 2026-12-30

Two wishes from readers. You can now look at what a scan found before Shelf adds it, and one book can count
as several volumes of its series. Thank you [@duh0dan](https://github.com/duh0dan) and
[@originalnunch](https://github.com/originalnunch) for the ideas.

### Added

- **Check before adding.** A new switch on the **Scan** page. When it is on, a scan shows what Shelf found, with
  **Add** and **Cancel**, and saves nothing until you press **Add**. You can scan a whole pile first and answer
  the cards afterwards. It also asks before it marks something on your wishlist as bought, or brings an item
  back from Trash. It works in the camera view too. The switch is off by default, and each device remembers its
  own choice. A page reload removes the cards that still wait. Shelf Fill does not have it. See
  [Check before adding](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#check-before-adding)
  ([#340](https://github.com/dgahagan/shelf/issues/340)).
- **An omnibus counts as every volume in it.** List the volumes in **Series #** on the edit page, for example
  `8, 15, 19` or `1-3`. The gaps, your next volume, and the comparison with Hardcover's list then count all of
  them. It is still one book with one status. Lists you typed before count too. See
  [An omnibus](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/series.md#an-omnibus)
  ([#354](https://github.com/dgahagan/shelf/issues/354)).

### Changed

- **"You own N of 1–12" on an item's page counts volumes, not items.** Two editions of volume 2 now count once,
  and a novella such as 2.5 is not counted ([#354](https://github.com/dgahagan/shelf/issues/354)).
- **API:** `owned_positions` of a series lists every volume of an omnibus, so it can be longer than
  `owned_count` ([#354](https://github.com/dgahagan/shelf/issues/354)).

## [0.168.0] - 2026-12-30

This release is about getting the right book. Older US paperbacks have a barcode that names only the
publisher and the price, so Shelf added another book, or even a DVD. And the list of a series from
Hardcover could show a translation in place of the original. Thank you
[@duh0dan](https://github.com/duh0dan) and [@originalnunch](https://github.com/originalnunch) for the
reports and the examples.

### Added

- **Shelf reads the barcodes of many more old paperbacks.** It knew Scholastic's; now it knows 36 more
  publisher numbers, among them Tor, Berkley, Baen, Bantam, Ballantine and Signet. The five small digits
  beside the barcode say which book it is. Scan both, or type the digits when Shelf asks for them; until
  then it adds nothing. Shelf shows the book first and waits for **Add** when it is not sure: when no real
  book has confirmed that publisher number yet, or when Google refused to look up another possible book, which
  is common without a Google Books key. If you picked a type that is not a book, such as DVD, nothing changes. See
  [Older book barcodes](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#legacy-price-point-book-barcodes)
  ([#340](https://github.com/dgahagan/shelf/issues/340)).

### Changed

- **Translators, narrators and editors from Hardcover are no longer saved as authors.** This covers a scan,
  the import, the series list and its **+ Wishlist** button. If nobody else is named, they stay. Items you
  already have do not change; you can correct them on the edit page
  ([#355](https://github.com/dgahagan/shelf/issues/355)).

### Fixed

- **The Hardcover list of a series shows the original again.** Hardcover marks some single books as
  collections by mistake. Shelf left those out and showed a translation in their place. Press **Refresh**
  on the page of the series to get the corrected list
  ([#355](https://github.com/dgahagan/shelf/issues/355)).

## [0.167.0] - 2026-12-29

MusicBrainz can take up to half a minute to answer, and until now the Music pages gave no sign that
your press had arrived. The idea and the work are by [@larsvilhuber](https://github.com/larsvilhuber).

### Changed

- **Music shows that a search is under way.** The button you press is disabled and the bar at the top
  moves until the answer is there. This covers the MusicBrainz search, **Add release**, **Review**,
  **Refresh metadata** and **Use this pressing**. If you stop a search with Escape, the button works
  again at once.
  Contributed by [@larsvilhuber](https://github.com/larsvilhuber) in
  [#361](https://github.com/dgahagan/shelf/pull/361).

### Fixed

- **A search that finds nothing says so.** The Music page stayed empty, so "nothing found" looked
  like "nothing happened".
  Contributed by [@larsvilhuber](https://github.com/larsvilhuber) in
  [#361](https://github.com/dgahagan/shelf/pull/361).

## [0.166.0] - 2026-12-29

This release lets you page through more of your library in place: the last 24 additions on Home, and
a music collection of any size. Both are by [@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Changed

- **Recently added on Home goes back 24 items.** Swipe along the row, or use **Previous** and
  **Next**. Without JavaScript you still get the first eight and **See more**. See
  [Home](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/home.md).
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#350](https://github.com/dgahagan/shelf/pull/350).

### Fixed

- **Your music shows every release.** It used to stop at 250. Use **Next** and **Previous** to
  reach the rest in artist and title order. The count shows where you are in your collection, and
  turning a page doesn't search MusicBrainz again. See
  [Music](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/music.md).
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#348](https://github.com/dgahagan/shelf/pull/348).
- **The × of the "Search" label above the Browse list clears the list too.** On a computer it only
  emptied the search box; the old results stayed.

## [0.165.1] - 2026-12-29

A translation release.

### Changed

- **Simplified Chinese is complete again.** Every text added since 0.120.0 is translated, about a
  thousand of them. Contributed by [@litong5969](https://github.com/litong5969) in
  [#356](https://github.com/dgahagan/shelf/pull/356).

## [0.165.0] - 2026-12-29

This release is about finding things. Until now, a search only found the exact text you typed, so
"willow and maple" did not find *Maple & Willow Together*. Both the idea and the work are by
[@danjurgens](https://github.com/danjurgens).

### Added

- **Browse shows the best match first.** A search in the usual order is now sorted by
  how well each item fits, and **Best Match** is a new sort order. A sort you chose stays. In the
  API it is `sort=best`; `newest` is still the default there. See
  [Search tips](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/browse-and-search.md#search-tips).
  Contributed by [@danjurgens](https://github.com/danjurgens) in
  [#353](https://github.com/dgahagan/shelf/pull/353).

### Changed

- **Browse finds the words you type in any order.** "willow and maple" now finds *Maple & Willow
  Together*: every main word must be there, and capitals, accents, punctuation and small words such
  as "and" no longer matter. The subtitle and the series name are searched too. What a search found
  before, it still finds. `q` in the API finds more in the same way.
  Contributed by [@danjurgens](https://github.com/danjurgens) in
  [#353](https://github.com/dgahagan/shelf/pull/353).

## [0.164.3] - 2026-12-29

This release is about small things that went wrong without a good explanation.

### Changed

- **A refused edit keeps what you typed.** When Shelf refuses a change on the edit page, for example
  an ISBN with a wrong check digit, the reason now stands directly above **Save**. Everything you
  typed stays, and so does a cover file you chose. See
  [Items](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md).
- **Fetch synopsis tells you when it is worth trying again.** *No synopsis found* now means that every
  source answered. When one did not answer, Shelf says so.
- **Use result keeps the other results.** When a magazine result cannot be used, the reason appears
  under it, and you can pick another one without a new search. See
  [Periodicals](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/periodicals.md).

### Fixed

- **A volume number from Google Books is saved only when it is a number.** A text such as "1-3" was
  saved as it came and broke pages that show the series.
- **A broken character in a book's title or synopsis no longer stops the scan.** It is left out, and the rest
  is saved.
- **The covers line in the log of a Hardcover import is no longer red.** It is not an error.

## [0.164.2] - 2026-12-29

This release is about the long tasks that show their progress, such as a sync, an import or a search
for missing covers. When Shelf refused to start one, the page only said *Connection lost*.

### Fixed

- **A task that cannot start says why.** The message now tells you that you are signed out, that you
  are no longer allowed to do this, that you are in no library any more, or that there were too many
  requests and how many seconds to wait. If you are signed out, you can sign in in another tab and try again;
  what you typed on the page stays. See
  [Troubleshooting](https://github.com/dgahagan/shelf/blob/main/docs/troubleshooting.md).
- **The Hardcover series lookup keeps its count.** When the connection is cut in the middle, the message
  now says how many series had been found.

## [0.164.1] - 2026-12-29

A round of small corrections.

### Changed

- **Upcoming releases shows every volume.** The page showed the first 500 and left out the rest. It now has
  **Previous** and **Next**. In the API, `total` at `/api/v1/upcoming` counts all rows; the list
  itself still ends at 500. See
  [Series](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/series.md).

### Fixed

- **A search for a missing synopsis or cover says "skipped" when it could not save what it found**,
  because you had changed the item in the meantime. It used to say that nothing was found.
- **Player numbers stay in order.** Update from BoardGameGeek, a merge and an archive import could
  leave a game with "5 to 4 players". A number that would do that is now left out.
- **The Hardcover export card says that only books go out.** It said *items with an ISBN*, but films,
  music and games have never been sent.
- **An oversized cover from Komga or RomM is no longer loaded whole** before it is refused.

## [0.164.0] - 2026-12-29

This release makes it easier to edit a whole series at once: you can sort Browse by series, and
the books you selected stay selected after an edit. Both were asked for by
[@originalnunch](https://github.com/originalnunch).

### Added

- **Browse sorts by series.** The new sort order **Series** lists items by series name and then by
  volume, in the same order as the Series page, so 3.9 comes before 3.10. Items without a number
  come last in their series, and items without a series come at the end. The API and saved searches
  know it as `sort=series`. See
  [Sorting](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/browse-and-search.md#sorting).

### Changed

- **Your selection stays after a bulk edit.** After you change the type, add a tag, set who can see
  the items or mark them as digitized, the same items are still selected, so you can make the next
  change at once. Press **Done** when you are finished. Nothing stays selected if somebody else
  signed in or the library was switched in the meantime. See
  [Bulk editing](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/browse-and-search.md#bulk-editing).
- **The bar says when a selected item is out of sight.** It reads *3 selected, 3 not in the list*
  when a filter or a search hides selected items, or when they are further down and not loaded yet.
  Actions still apply to them.

### Fixed

- **A book with an odd volume number no longer breaks its pages.** An old entry that holds text in
  place of a number is now treated as having no number.

## [0.163.1] - 2026-12-29

This release tidies up what you see when you scan a magazine, and the words in **Recent scans**.

### Fixed

- **Magazine titles arrive without stray boxes.** Some titles from the ISSN register, such as
  *The New Yorker*, held two invisible marks that showed as boxes and were saved with the title.
  They are now removed. A title you saved earlier keeps them until you edit it; the name of the
  publication is corrected when you add its next issue.
- **A failed magazine search says why.** When Google Books limited the requests, rejected the key
  or could not be reached, the search said that no titles matched and advised a shorter title. Now
  it says what went wrong. **Use result** does the same. See
  [Periodicals](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/periodicals.md).
- **Recent scans uses plain words.** Several scans were listed with an internal name, such as
  `periodical_confirm` or `already_checked_out`. They now read *to confirm*, *already lent*, *in
  Trash* and so on, the same words as on the scan card, and *read*, *watched* or *finished* by the
  type of the item.

## [0.163.0] - 2026-12-28

This release lets you go from a book in Shelf to the same book somewhere else, such as your
public library's catalog, without copying the title. The links were proposed and built by
[@danjurgens](https://github.com/danjurgens).

### Added

- **Custom links on the item page.** A server admin can add up to five links that look an item
  up somewhere else, such as a public library's catalog, a local bookstore or another app on
  the same server. The address can use the item's title, author and ISBN, and a link is hidden
  when the item lacks a value it needs. Shelf only builds the link and never contacts the site.
  Nothing shows until you add one under Settings → Library → **Custom links**. See
  [Custom links](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/settings.md#custom-links).
  Contributed by [@danjurgens](https://github.com/danjurgens) in
  [#344](https://github.com/dgahagan/shelf/pull/344).

## [0.162.3] - 2026-12-28

This release is about photos of a shelf that holds a book from your wishlist. A misread
ISBN could mark the wrong wish as owned when the wish has the name of its series.

### Fixed

- **Photo Intake no longer buys a wish that is named like its series.** With *Dune* on your
  wishlist, a photo of *Dune: House Atreides* whose ISBN was misread as that of *Dune* marked
  *Dune* as owned, and *House Atreides* was not added. Now such a row comes back for you to
  check when the authors differ or the wish is named like its series. *Outliers: The Story of
  Success* still counts as your wish *Outliers*. When the photo shows no author and the wish has
  no series, Shelf cannot tell and still believes the ISBN. See
  [Photo Intake](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/photo-intake.md).

## [0.162.2] - 2026-12-28

This release is about pages left open in a browser that several people or libraries share.
A change on such a page could be saved for whoever had signed in since, or in the library
that was chosen since. A form could also lose what you had typed. Now nothing is saved for
the wrong person or in the wrong library, and your text stays.

### Fixed

- **A page left open no longer saves for the wrong person or in the wrong library.** All
  tabs of a browser share one sign-in and one library. If someone else signed in in another
  tab, or you switched library there, a change on a page that was still open was saved for
  that person or in that library. Now nothing is saved, the page stays, and a message says
  why. Reload the page to go on as you are now. Until now only Scan and Shelf Fill did this.
  A page that was open during the update does it after you reload it. See
  [A page left open in another tab](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/users-and-roles.md#a-page-left-open-in-another-tab).
- **A sync, export or sweep no longer starts from such a page.** **Export to Hardcover** and
  **Import Library from Hardcover** used the account of whoever had signed in since, and a
  cover or synopsis search ran in the other library. Now nothing is started, and the message
  shows where you pressed.
- **A form keeps what you typed when Shelf cannot save it for you.** When you were signed
  out, the item edit form and most forms in Settings opened the sign-in page and your text
  was gone. After someone else signed in, they opened a bare page that said "CSRF validation
  failed". Now the page and the text stay, and a message says what to do.
- **You can save after signing in again.** If your sign-in had expired and you signed in
  again in another tab, those forms failed on the page you had left open, also with "CSRF
  validation failed". Now they save.
- **A refused press no longer reloads the page.** If you started or stopped reading as
  someone in one window, the next press on a page in another window was refused, but the
  reload took what you had typed with it. Now the page and the text stay. A tab still
  reloads when you come back to it after such a switch.

### Changed

- **One more German text**, for the photo list in Photo Intake. Translated by Total-Confusion in
  [#345](https://github.com/dgahagan/shelf/pull/345).

## [0.162.1] - 2026-12-27

This release is about scans that were lost. Since 0.148.0, Firefox did not send any code
that you typed or scanned with a hardware scanner; please update if you use Firefox. In
every browser, the scanner's next code went nowhere after you pressed most buttons on
**Scan** and **Shelf Fill**, and after **Add by hand** it could even add a second, wrong
item.

### Fixed

- **Scanning works in Firefox again.** Since 0.148.0, a code that you typed or
  scanned with a hardware scanner on **Scan** or **Shelf Fill** was not sent in
  Firefox. The page said "Scan failed" and listed the code, and only **Send again**
  sent it. Now it goes out at once, as in other browsers.
- **A scan made after any button is no longer lost.** With a hardware scanner you had to
  click into the barcode field again after you changed the mode, started or left an audit,
  gave a star or used a magazine search result. Otherwise the code went nowhere, without a
  message. Now you just scan, on Scan and on Shelf Fill. The same goes for a list such as
  **Location** or **Borrower**, or the shelf on Shelf Fill, when you choose with the mouse.
  After a choice made with the keyboard, or in a text field, click into the barcode field
  first. See
  [Input methods](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#input-methods).
- **A scan after Add by hand no longer adds the item twice when you had used the camera.**
  If you had pressed Enter in the title, the next code from a hardware scanner was typed
  behind it, and a second item was added. Now it is a scan of its own. A phone's keyboard
  still stays closed.
- **A half-typed code no longer spoils the next scan after an Add.** If you left part of a
  code in the barcode field and then added an item by title or by hand, the next scan was
  joined to it and sent as one wrong code. Now the scan replaces it. **Look up again** in a
  Shelf Fill session does the same.
- **An Add keeps the page when your sign-in has expired.** **Add** on a title search result
  and **Add by hand** used to open the sign-in page, and what you had typed was lost. Now
  the page and the text stay, and a message says that you are signed out. Sign in in
  another tab, then add the item again.
- **Add by hand says why it added nothing.** A missing title, a wrong ISBN or year, or a
  shelf that no longer exists gave only a card, which could be out of sight below the
  panel. Now a message says the same. **Save anyway** on Shelf Fill does so too when the
  session is finished or was deleted.

## [0.162.0] - 2026-12-27

Adding a stack of magazines meant going back to the scan page after every one. Now you stay
where you are and scan the next. German books also get their series without Hardcover. Thank
you to @GpsM2 and @sudo-rpaisley, who wrote much of this release.

### Added

- **German books get their series from the Deutsche Nationalbibliothek.** When you scan a
  book with a German ISBN, and Hardcover is not connected or names no series for it, Shelf
  now takes the series and the volume from there, if the library names them. That includes
  manga volumes. The publisher's paperback line, such as "rororo 24305", is never taken for
  a series. Words that German publishers put around a name are dropped, so "Ein Fall für
  Tommy Bergmann" is "Tommy Bergmann", as on Hardcover. When both know the series,
  Hardcover's name is used, and the volume from the library stays if Hardcover has none.
  Books you scanned before stay as they are. See
  [Where a scanned book's series comes from](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/series.md#where-a-scanned-books-series-comes-from).
  Contributed by [@GpsM2](https://github.com/GpsM2) in
  [#332](https://github.com/dgahagan/shelf/pull/332)

### Changed

- **Confirming a magazine keeps you on the page.** **Add confirmed issue** used to open the
  publication's page, or the issue's own page if you already had it. Then you had to go back
  to scan the next magazine, and on Shelf Fill you left the shelf you were filling. Now the
  answer takes the place of the card you confirmed. It says whether the issue was added, was
  already there, is now owned, or came back from Trash, and it links to the issue and to all
  issues of the publication. See
  [After you confirm](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/periodicals.md#after-you-confirm).
- The Browse cover size control, several MusicBrainz and Discogs search messages
  and the prompt to move a copy to Trash now appear in Italian and Simplified Chinese.
- Italian and Simplified Chinese now cover the Creator sort option, No status in
  Audiobookshelf previews and three more Discogs messages. Italian also gains labels
  for finding a copy, full creator credits, Start again and Close.
  Both contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#337](https://github.com/dgahagan/shelf/pull/337)

### Fixed

- **A magazine that cannot be added keeps what you typed.** A wrong ISSN, a missing title or
  a deleted location used to replace the whole page with a line of plain text. Now the card
  stays, says why, and keeps every field for another try.
- **Two cards for the same magazine barcode no longer mix.** Scan one barcode twice, and a
  magazine search on the lower card showed its results on the other one.
- **A book added from the Hardcover search keeps the name of its series.** The search
  read the name from the wrong place in Hardcover's answer. So the results showed none,
  and a book you added from them got the volume number alone. For a book you added
  before, that has an ISBN, **Fetch Missing Series** (Settings → Data → Maintenance)
  fills in the name.
  Contributed by [@GpsM2](https://github.com/GpsM2) in
  [#333](https://github.com/dgahagan/shelf/pull/333)

## [0.161.5] - 2026-12-26

When Photo Intake misread an ISBN, a photo of one book could mark another book on your
wishlist as owned, and the book you photographed was not added.

### Fixed

- **A photo no longer buys a wish for another book.** One wrong digit can give the ISBN of
  another volume. A photo of "Saga: Volume One" with the ISBN of your wish "Saga: Volume Two"
  took volume two off your wishlist. Now the title in the photo must fit the wish. If it does
  not, the wish stays as it is, and the photographed book stays in the list under **Not added
  yet**, without that ISBN and with a link to the wish. Correct the row, or press **Add** again
  to add the book without an ISBN.

  Sometimes Shelf asks although it is the right book, because the two titles are written
  differently: "Hobbit" and "The Hobbit", for example. A wish that is named like its whole
  series can still be bought by another book of that series: "Dune" by "Dune: House Atreides".

### Changed

- **The rows of a photo are locked while they are being added.** What you typed during an add
  was not used.

## [0.161.4] - 2026-12-26

After an Audible import, the page of a book could say that you also have the audiobook when
you have the audiobook of another volume.

### Fixed

- **An Audible import in Skip mode no longer links an audiobook to another volume.** Skip
  does not store the subtitle of an audiobook you already have, and the check for the print
  edition did not know it either. So "Saga", which your Audible file calls "Volume 2", could
  be linked to the print "Saga: Volume 1". Now the import uses the subtitle in the file for
  this check. Skip still changes nothing on the audiobook except its ASIN.

  If the subtitles in the file and in your library are worded differently, a correct link can
  be left out now, as **Update** already did. You can add it on the item page. A link that an
  earlier import made stays until you remove it there.

## [0.161.3] - 2026-12-26

**Export to Hardcover** sent every item that has an ISBN, whatever its type. A film, a CD or
a magazine that held a book's ISBN changed the status and rating of that book on your
Hardcover shelf.

### Changed

- **Only books are exported to Hardcover.** That means books, audiobooks, ebooks, comics
  and manga that have an ISBN. The totals on the export card count only these. Films,
  music, games and magazines stay out, also when one is still linked to a Hardcover book.
  A change of status or rating already left them out.

  Shelf cannot undo what an earlier export sent. If you exported before, look on Hardcover
  at the books that share an ISBN or a link with a film, CD, game or magazine in your
  library: their status or rating may be that of the other item.

### Fixed

- **A page left open no longer sends a film to Hardcover.** If a book became a film while
  its page was open, **Push** still sent it. Now Shelf answers "Only books can be sent to
  Hardcover". A change of status or rating that is still on its way at that moment is
  dropped.

## [0.161.2] - 2026-12-26

A restore first saves a copy of your current library, as large as the library itself. A
restore that did not finish left that copy behind, so trying again on a disk that was
nearly full made the disk fuller each time.

### Changed

- **Trying a failed restore again no longer adds a copy each time.** When a restore does
  not finish, Shelf looks at the copies that earlier attempts left. It deletes one only if
  the new copy holds everything in it. New lines on the **Logs** page do not count as a
  change. If anything else changed in between, or Shelf cannot tell, both copies stay. The
  log names each copy it deleted and the one that holds the same. After a restore that
  succeeds, the newest three copies stay, as before.

## [0.161.1] - 2026-12-26

Four small faults around an ISBN are gone: a film that was taken for a Hardcover book,
two archive imports that did not do what their preview said, and a synopsis that was
saved but reported as not found.

### Changed

- **A film no longer stands in for a Hardcover book.** **Import library** and
  **Add to Wishlist** took any item with the book's ISBN for the book, and the import also
  any item with its title and author. So a film, a CD or a magazine could get the book's
  Hardcover link, and the book was never added. Now only a book, audiobook, ebook, comic or manga
  counts, and a book comes first. An item that is linked to the Hardcover book already is
  still found, whatever its type.

### Fixed

- **An archive updates a book whose ISBN has a space beside it.** If an item in Trash
  held the same ISBN without the space, the preview promised an update and the import
  refused it. Now the book is updated and its ISBN stays as it was stored.
- **The archive preview counts a book once when its barcode finds it.** With **Update**,
  a record that matched an item by barcode also gave it an ISBN. The preview then listed
  a second record of that ISBN as a new book, and the import skipped it. Now both say that
  it is a repeat. A deleted record of that ISBN no longer gets in the way of the update.
- **A synopsis you type during a search counts, also when the search finds nothing.**
  **Fetch synopsis** said "No synopsis found" although yours was saved, and **Fetch Missing
  Synopses** counted the item as failed.

## [0.161.0] - 2026-12-25

Until now, the only way to ask for a newer Shelf was to switch on a check that runs every
day. Now you can ask once.

### Changed

- **Check now works while the daily update check is off.** A server admin can look for a
  newer Shelf once, and the daily check stays off. The answer shows on the version page
  only: Home and the bell stay quiet. As with the daily check, GitHub sees your server's
  address and the time, and nothing about your library. See
  [Settings → Updates](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/settings.md#updates).

## [0.160.3] - 2026-12-25

The last known faults on the scan page are gone, and more pages say why a press failed.

### Fixed

- **Scan on after adding an item another way.** After **Add** on a title search result,
  **Add by hand** or **Look up again**, the next barcode you scan is taken as a scan.
  Before, it was lost, or it was typed behind the title and filed a second item.
- **Scan no longer changes to the sign-in page by itself.** If your sign-in ended just
  after you scanned a new book, the page left while it looked for the cover, and the next
  code was lost. Now it stays, and that code is listed with a **Sign in** link.
- **Magazine search works with no shelf chosen.** **Search** and **Use result** on a
  magazine's card did nothing without one.
- **The sign-in link comes into view.** If you scan the next book into the five-digit
  field of a card and Shelf refuses the scan, the page scrolls to the list of unsent scans.
- **A refused form names the reason better.** The page says that it was open for another
  person or library. Before, it said "someone else" even if only the library had changed.
- **A board game cannot need more players than it takes.** The edit form saved "5 to 4
  players". Now it refuses a minimum above the maximum and keeps what you typed. If Shelf filled in one of the two
  while the form was open, your number is kept and the other one is cleared. When you
  change the media type, details of the old type that were filled in meanwhile, and that
  the form never showed you, go too.
- **You see why a synopsis did not come.** An error, a lost connection and a deleted item
  all read "No synopsis found". The buttons on a series and on **Upcoming** also give the
  reason now, where they only said "Failed". A book you own that comes back from Trash
  with **+ Wishlist** is shown as owned.
- **The trip list names the books it did not add.** If a ticked book was lent out or
  deleted meanwhile, **Add to packing list** says so above the list.
- **A Browse filter or the cover picker that fails says so.** They did nothing visible
  when Shelf had an error or the connection was lost. If the same press fails several
  times, you see one message and not a pile of them.
- **The item page no longer jumps while it loads.** The part with the related media comes
  with the page, so the buttons below it stay where they are.
- **"Overdue" and "Failed" labels are easier to read in the dark theme,** and the buttons
  of the archive preview stay on the screen of a narrow phone.

## [0.160.2] - 2026-12-25

A synopsis or a printed ISBN from another book is refused, and many small faults on the
pages are gone.

### Changed

- **Fetch synopsis names the closest answer it did not use,** so you can see why nothing
  was stored.

### Fixed

- **A press that fails says so.** Some buttons did nothing visible when Shelf refused
  the request or had an error. Now a message tells you.
- **Messages are easier to read, and you can see where you are.** The short messages at
  the edge of the screen have better contrast in both themes, and long ones fit a phone.
  Fields that showed nothing when you moved to them now have a clear frame.
- **A series says when you have the book already.** If you hold a missing volume under
  another series name, **+ Wishlist** says "Already in your library" and links to it.
  The menu on a series card no longer runs off a phone.
- **The bell lists every price drop.** The line below the first five opens the rest.
- **"Finished by" stands directly under the status** on an item's page. The text beside
  its switch in Account is split into short paragraphs, and links to your finished items
  so that you can check them first.
- **Saving Navigation no longer hides new tabs.** A Settings page left open during an
  upgrade could hide a tab it did not show.
- **The trip list explains what it leaves out.** A search names ticked books that cannot
  be packed any more, and has a **Show all suggestions** button. When every book on the
  list is in Trash, the page says so. Enter on a tick box no longer leaves the page.
- **The details of a second run can be opened.** If you started a sync, an import or a
  lookup again with its details open, **Show details** could disappear until you
  reloaded the page.
- **Turning off Lending always warns you.** Overdue reminders stop in every library, but
  Settings asked only when the active library had open loans.
- **Discogs results fit a phone.** Long titles were cut off beside the button.
- **You can add a user with Enter.** The new account form also works with password
  managers.
- **The keyboard focus stays in an audit report** after **Mark missing**, **Mark all
  missing** and **It was this one**.
- **Fetch synopsis stores only the text of your book.** With an author, any book by that
  author could answer, so *Dune* could get the text of *Dune Messiah*. Now the title must
  name your book too, or one of the answer's ISBNs must be yours. The exact title wins
  over a similar one. A subtitle that a catalog sends apart from the title is now read
  too, so another book of the same series is refused there as well.

  Some right books are refused as well: translations that no provider lists under your
  title, and a title without a subtitle when the answers hold two books of that name, as
  *Sapiens: A Brief History of Humankind* and *Sapiens: A Graphic History*. Adding the
  book's ISBN helps. **Fetch Missing Synopses** may count more items as not found. A
  synopsis that is already stored is never checked again, so clear a wrong one on the
  edit page and fetch it again.
- **Photo Intake sees a wrong volume in the subtitle.** A misread ISBN of *Saga*, "Volume
  Two" is no longer used for a row called *Saga: Volume One*, also when only Hardcover
  names the volume. The Done panel now also says that a lookup was declined when the
  search after it finds nothing.

## [0.160.1] - 2026-12-25

Scans no longer go astray, and books that share a series name stay separate books.

### Fixed

- **Books of one series stay apart when the series name is the title.** *The Lord of the
  Rings: The Fellowship of the Ring* and *The Lord of the Rings: The Two Towers* were one
  book for **Import library**, so importing all three books updated one item three times.
  Shelf now compares the words of the subtitle too. An edition or a kind of book at the
  end, such as "A Novel" or "Deluxe Edition", does not count.

  If an earlier import put several books into one item, import again: each missing book
  becomes an item of its own, and the import counts it as added. If one is still missing
  after that, the next import adds it. Nothing is deleted or split. The old item keeps its
  title, its details and the ratings and reading dates it was given, so check those.

  An extra item can appear. If Hardcover lists one book twice, once with its subtitle and
  once without, and both are in your Hardcover library, the second one now gets its own
  item instead of taking over the first. The same happens when the two subtitles are
  worded differently, for example in a translation. To have only one, remove one of the
  two from your Hardcover library and merge its item into the other one in Shelf.
- **Format links tell those books apart as well.** An Audiobookshelf sync or Audible import
  linked each book of such a series to the audiobook of every other one. Links that are
  already there stay. A wrong one that you remove now stays away, unless the two items
  share an ISBN. A book and its audiobook whose subtitles are worded differently are no
  longer linked by themselves, so link those by hand.
- **Photo Intake and Fetch synopsis keep more books of one series apart.** With a long
  series name and short subtitles, two books seen in two parts of a photo could become one
  row, and a misread ISBN could bring in the wrong volume. **Fetch synopsis** could store
  the text of the next book of the series. A subtitle that a catalog sends apart from the
  title is not always read yet. A synopsis that is already stored stays.
- **A colon without a space starts a subtitle in Chinese, Japanese and Korean titles.**
  "三体：第1巻" now matches "三体: 第一巻" in **Import library** and in the format links.
- **Scan the next book right after you answer a card.** After you typed the five
  digits of an older book, or picked a book from a card on Scan or Shelf Fill, a scan
  made straight away could go nowhere. The barcode field now gets the focus as soon as
  you answer. If the answer fails, the next scan still goes out whole. After failed
  digits, their field has the focus again with the digits selected.
- **A barcode scanned into the five-digit field is no longer cut off.** It counts as a
  new scan, and the older book goes on waiting for its five digits. A scanner that
  starts in the instant such a card appears no longer has its code cut in two.
- **Scans are never filed for the wrong person or library.** If someone else signed
  in, or the library was switched, in another tab, an open Scan or Shelf Fill page went
  on filing scans there. Shelf now refuses them, keeps the page, lists the typed scans
  that were not sent and says what to do. This also covers the camera, picks from a
  card, added titles and magazines.
- **An open edit form no longer empties what Shelf fetched meanwhile.** If you opened
  the full edit form before **Fetch Missing Series** or another lookup filled an empty
  field, saving the form cleared it again. Shelf now keeps the fetched value unless you
  typed one yourself. A fetched number stays only with the series it came with.
- **The Sign in link comes into view.** When a title search or another action further
  down the page was refused because you were signed out, the link beside your unsent
  scans could be off the screen. The page now scrolls to it.

## [0.160.0] - 2026-12-25

Shelf now has a light theme, written by [@GpsM2](https://github.com/GpsM2), and the last
English messages can be translated.

### Added

- **A light theme.** Shelf follows your device's light or dark setting. **If your device
  is set to light, Shelf looks different after this update.** To choose for yourself,
  pick **Light** or **Dark** under Account → **Theme**. Some small text, placeholders and
  badges are easier to read in the dark theme too. Asked for in
  [#319](https://github.com/dgahagan/shelf/issues/319). Contributed by
  [@GpsM2](https://github.com/GpsM2) in [#321](https://github.com/dgahagan/shelf/pull/321).

### Fixed

- **More of Shelf speaks your language.** Messages after an action, the results of the
  provider key tests, import refusals and the archive report can now be translated, and
  are in German. Technical details about a damaged archive stay in English. Counts of
  one read correctly: "Moved 1 item to Trash", not "1 items".
- **The Hardcover import list shows every line.** The lines for covers replaced the lines
  for books.
- **"Update from BGG" says when it cannot find the game.** Nothing happened before if
  somebody had moved the game to Trash or changed it in the meantime.

## [0.159.0] - 2026-12-25

Both new features here were written by [@GpsM2](https://github.com/GpsM2): a trip
list, and a way to fetch the series of the books you already have.

### Added

- **Choose books for a trip and pack them.** A new optional page, **Trip list**,
  suggests books you own, have at home and have not read: first the next volume of
  each series you have started, then what you marked Want to Read, then the rest. Tick
  the ones to take, and they become one packing list for the library, with each book's
  location and a box for "packed". It is off after an upgrade: turn it on in Settings
  → Features or with **Help me choose**. See
  [Trip list](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/trip-list.md).
  Asked for in [#317](https://github.com/dgahagan/shelf/issues/317). Contributed by
  [@GpsM2](https://github.com/GpsM2) in
  [#324](https://github.com/dgahagan/shelf/pull/324).
- **Fetch the series of books you already have.** Shelf asked Hardcover for a series
  only at the moment of a scan, so books added before you saved a token never got one.
  **Fetch Missing Series** (Settings → Data → Maintenance, for the library's owner) looks
  up name and number by ISBN. It never changes a series you entered. It is slow, about
  half an hour for 1,000 books. You can stop it, and it goes on from there next time. See
  [Books you added before connecting Hardcover](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/series.md#books-you-added-before-connecting-hardcover).
  Asked for in [#325](https://github.com/dgahagan/shelf/issues/325). Contributed by
  [@GpsM2](https://github.com/GpsM2) in
  [#326](https://github.com/dgahagan/shelf/pull/326).

### Fixed

- **Volumes whose numbers are words stay apart.** "Mistborn: Book One" and "Mistborn:
  Book Two" could be taken for one book by **Import library**, by the format links of an
  Audiobookshelf sync or Audible import, by **Fetch synopsis** for an item with no author,
  and by Photo Intake, which could also mix up "Ready Player One" and "Ready Player Two".
  Shelf now reads number words up to twelve beside a word such as Volume, Book or Part, in
  English, German, French, Italian, Dutch, Polish and Russian, and 第一巻, 上 and 下 in
  Japanese and Chinese. "Volume One" also matches "Volume 1". Links and items that are
  already there stay. A photo of "The Final Empire (Mistborn, Book One)" with a printed
  ISBN may add a second item if you hold "The Final Empire" without an ISBN, as it
  already does for "Book 1".
- **Two volumes of one part stay apart when only the subtitle field names the volume.**
  "Saga: Part 1" with the subtitle "Volume 2" was taken for the one with "Volume 1" by
  **Import library** and by the format links, and was never added. A few books whose
  subtitle fields name different numbers may be added once more.

## [0.158.0] - 2026-12-25

### Added

- **A bell in the header gathers what needs your attention.** It lists borrow requests,
  overdue loans, price drops on your wishlist, new volumes in the series you watch, a
  newer version of Shelf, items kept too long in Trash and items with no cover. Each
  line leads to its page. A dot says that something is new since you last opened the
  bell. Everybody has their own dot, for each library, and sees only the notices of
  their role. Before, you learned of a price drop only from the daily digest. See
  [Home](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/home.md#the-notice-bell).
  Asked for in [#327](https://github.com/dgahagan/shelf/issues/327), with thanks to
  [@GpsM2](https://github.com/GpsM2) for the idea.
- **Share what you have finished, if you want to.** A new switch on your Account page
  lets the owners and members of a library see "Finished by Alex, Sam" on an item. It is
  off until you turn it on, and separate for each library. It covers items you finished
  in the past, and people who join the library later see them too. Your ratings, dates,
  journal and unfinished items stay private, and viewers, share links and API tokens
  never see a name. Restoring a backup turns it off for everyone. See
  [Share what you have finished](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/libraries-and-sharing.md#share-what-you-have-finished).
  Asked for in [#318](https://github.com/dgahagan/shelf/issues/318). Contributed by
  [@GpsM2](https://github.com/GpsM2) in
  [#322](https://github.com/dgahagan/shelf/pull/322).

### Changed

- **Go to page is an icon on screens narrower than 1280 pixels.** This makes room for
  the bell. In German, the words no longer wrap onto a second line in the header.

### Fixed

- **The report of a shelf audit can be read on a phone.** Long shelf names pushed the
  titles out of the rows and made the page wider than the screen. Titles and details
  now wrap in full, and the "It was this one" buttons stand below the text.
- **Time, level and module stand beside the first line of a long log message.** On a
  wide screen they stood halfway down it.
- **Labels, Borrow requests, Cover review and the page of a music release fit a narrow
  phone.** At 320 px they were wider than the screen and scrolled sideways.
- **The fields for a new account have labels.** In Settings → Users the hints inside
  the fields were cut off on a phone, and were gone as soon as you typed.
- **A late answer no longer takes the keyboard focus from you.** When Shelf answered
  after you had gone on to another field, the focus jumped to the new control. On Scan
  and Shelf Fill the digits of the next code then went into the wrong field.
- **A refused save on five more Settings cards says why on the card.** Lending, Trash,
  Buy links, Price alerts and Release radar answered with a page of raw text, and what
  you had typed was gone. The reason now stands above **Save**, and your entries stay.
- **Sync Now is right after a save even if Settings does not load again.** When the page
  load after saving the Audiobookshelf card was stopped, the button stayed off with a
  new token, or on with a removed one, until you reloaded.
- **A refused music form keeps you on the page and says why.** A refused MusicBrainz
  match or Discogs choice shows its reason above the release, and a refused add shows it
  on the Music page. Before, one bare sentence replaced the page. A reload no longer
  sends the form again, after a refused **Refresh metadata** either. After a refused
  add, **Back** returns to your search and runs it again. The Discogs messages can now
  be translated; until they are, they show in English.
- **A Discogs choice is not saved to an item that changed meanwhile.** If the item was
  moved to Trash, or its release changed, while Shelf asked Discogs, the pressing was
  still replaced. If the release was gone, an error page appeared.
- **Import library keeps the volumes of a series apart when the number is in the
  subtitle.** "Saga: Volume 2" used to update "Saga: Volume 1", or a plain "Saga",
  and was never added. If an earlier import put two volumes into one item, the next
  import that brings both adds the missing one, or the one after it does. The old
  item keeps what it was given, so check its details, rating and reading dates. Each
  member who uses Hardcover runs the import for their own reads. A few books with a
  number after the title, such as "Rework: 10 Years Later", no longer match the title
  alone and may be added once more.
- **An Audiobookshelf sync or an Audible import no longer links an audiobook to
  another volume of the same series when the number is in the subtitle.** Links
  that are already there stay. If you remove a wrong one, it now stays removed, unless
  the two items share an ISBN.
- **A book stored under its ISBN-10, or with hyphens or spaces, is found by its
  ISBN-13.** A scan, an add, Photo Intake, Store Mode and the imports from Hardcover,
  Audiobookshelf and a Shelf archive used to add it a second time, and **Lookup** said
  you did not have it. An ISBN-10 with a wrong check digit no longer finds another book.
- **A deleted record in a Shelf archive no longer gives a book its old details.** This
  happened when the archive also held a live record of the same ISBN after the deleted
  one. Now the live record is used, whichever comes first.
- **When something you own and a wish share a barcode, a scan with Auto answers with the
  one you own.** Before, it could mark the wish as bought. To buy the wish, pick its
  type before you scan. **Lend**, **Return** and **Move** also take the one you own.
- **A synopsis you type while Shelf fetches one is kept.** A fetched synopsis is no longer
  stored on an item whose title, author, ISBN or type changed during the search, or that
  was moved to Trash.
- **Import library tells two books with one title apart by the author's first name.** A
  "Dune" by B. Martin used to update the one by A. Martin. The import also no longer
  writes to an item that you renamed or moved to Trash while it runs, and it finds a
  book that you add meanwhile. If Hardcover spells the first name of a linked book's
  author in another way, the book may be added once more.
- **A CSV or Audible import counts a repeated audiobook once when one of its rows
  fails.** With three rows for one new ASIN and a fault in the second, a later row with
  only the title was left out as unclear.
- **An odd answer from Hardcover no longer breaks its search or Fetch synopsis.** One bad
  field used to fail the whole page. Now only that field is left out, and **Fetch
  synopsis** goes on to the next source.
- **Unsent scans are no longer lost when your sign-in expires and you search or change
  the shelf.** This happened on Scan and Shelf Fill in a browser that cannot store them.
  The page now stays, says that you are signed out, and links to the sign-in page in a
  new tab.

## [0.157.0] - 2026-12-25

### Added

- **Your next volume in each series.** Once you have started a series, its card
  and its own page say which volume is next for you, or which one you are on. When
  the next number is not in your library, Shelf says so. The series' own page also
  has the **Add to Up Next** button. It follows your own reading status, so each
  member sees their own. See
  [Your next volume](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/series.md#your-next-volume).
  Asked for in [#316](https://github.com/dgahagan/shelf/issues/316). Contributed by
  [@GpsM2](https://github.com/GpsM2) in
  [#320](https://github.com/dgahagan/shelf/pull/320).

### Fixed

- **What you save while Shelf looks for a cover is kept.** An automatic search, a sync or
  a Hardcover import could replace a cover, or an ISBN, that you saved while it was still
  running. It could also add the ISBN and cover of the old title after you corrected the
  title, or a cover to an item you had just moved to Trash or marked as having none. Now
  it only fills in what is still missing. A Hardcover import set to overwrite still
  replaces covers.
- **Update from BGG keeps what you type while it loads.** A publisher, title or cover saved
  during the update was replaced by BoardGameGeek's. A game with no BGG id that you rename
  during the update is left alone; before, it got the details of the old title.

## [0.156.0] - 2026-12-24

### Changed

- **The pages of the German interface are translated.** Before, about half of the text
  was still English: Settings, Shelf Fill, borrow requests, the reading journal and the
  archive, among others. The audit report is in German too. Some text is still English
  in every language: a few messages after an action, such as "Added: …", the results of
  the provider key tests, and a few single words. Contributed by
  [@GpsM2](https://github.com/GpsM2) in
  [#323](https://github.com/dgahagan/shelf/pull/323).

### Fixed

- **Settings and Account fit a narrow phone in German.** In Settings, Integrations and
  Users were wider than the screen, and three key fields had room for only a few
  characters. On Account, a key field shrank while you tested the key. A long library
  name in the Users list now wraps instead of making the page wider, in every language.
- **The help dialogs in Settings → Integrations scroll on a short screen.** A long one,
  such as the TMDb help in German, ran past the top and bottom of a small phone, with
  its title and its close button out of reach.

## [0.155.3] - 2026-12-24

### Fixed

- **Adding a book brings back an old copy in Trash that was stored under its
  ISBN-10.** Before, Shelf did not see that it was the same book and made a second
  one. An archive import now does the same, and its preview says so.
- **Adding a music release files a new item when its old one is now another type.**
  After a CD was changed to a book, adding the same release or scanning its barcode
  as a CD marked the book as bought and filed no CD.
- **A refused Refresh metadata stays on the release's page.** The reason now shows
  above the release. Before, the page was replaced by one bare sentence with no way
  back.
- **A title search in Wishlist mode tells you that you have the book, even when the
  chosen location is gone.** It answered "location not found", although a book you
  already hold needs no location.
- **The message for a book that came back from Trash names the title Shelf kept.** It
  named the title you typed or the search result's, while the card showed the stored
  one.
- **A failed row in a CSV import no longer lets a later row change the wrong item.**
  When two rows shared a barcode and the first one failed, a third row with only the
  title could overwrite an item it did not match. It is now set aside.
- **Shelf waits its turn on a redirected request too.** Open Library answers an ISBN
  lookup with a redirect, and the second request went out at once. Every request to a
  service with a rate limit now keeps to it.
- **One odd field no longer loses the whole book.** When Open Library, Google
  Books or Hardcover sent an empty or malformed publisher, date, author or cover, Shelf
  could answer that the book was not found. Now it adds the book without that field. In
  a title search or a Hardcover library, one odd entry no longer hides the others.
- **One series with an odd answer no longer stops the daily release check.** The other
  series are still checked, and the odd one is asked again at the next check. The
  **Last run** line in Settings counts it as "failed (no usable answer from Hardcover)".
  A book with an odd mark for a box set or a translation is no longer left out.
- **An odd duration no longer stops the Audiobookshelf sync.** A duration that is not a
  number above zero is now ignored; before, a negative one was saved, and a list or
  text ended the sync. An ISBN or ASIN of only spaces is no longer logged as invalid at
  every sync.
- **An Audiobookshelf sync is safe beside other changes.** Shelf now checks for a
  duplicate and saves each item in one step, so an item that somebody adds at the same
  moment is found. Progress and warnings no longer hold up other saves.
- **A page left open says so when you lose access to the library.** If you are
  removed from your only library, or your proxy sign-in is refused, while a page is
  open, a rating, a scan or a saved shelf order did nothing you could see. The page
  now says "You no longer have access here. Shelf refused this request. Reload the
  page to see why."
- **By keyboard, you can go on after you change a copy.** On the item page, opening,
  saving, adding, removing or putting back a copy put the focus back at the top of
  the page. It now goes to the control you need next, most often that copy's
  **Edit**. If you move somewhere else while Shelf saves, the focus stays there.
- **A refused save of the Audiobookshelf card keeps what you typed.** A bad address,
  or a new address without its token, loaded Settings again and dropped every other
  edit, a typed token included. Now the message shows above **Save** and the card
  stays as it is.
- **"Copied fields from" no longer names the wrong item.** When you picked a second
  item under **Copy from an existing item**, the line went on naming the first one
  until the answer came, and for good if it failed. It now goes at the new pick. A
  very long title no longer makes the page wider.
- **The round ? button is no longer shown on a touch screen.** It lay over part of
  **Save** on a phone, and it lists keyboard shortcuts. **Keyboard Shortcuts** in the
  account menu opens the same list.
- **Arrange has a second Save order below the list.** On a long shelf you had to go
  back to the top to save. Both buttons do the same, and the message shows beside
  both. The messages now say what to do: when Shelf does not reply, when you are
  signed out, and when a copy came or went since you opened the page. In the first two
  cases your order stays on the page, and pressing **Save order** again saves it.
- **Log messages are readable in a narrow window.** On a phone or a tablet the message
  had a thin column and one error could fill several screens. Now the time, level and
  module stand on one line and the message below them at full width. A long module name
  no longer makes the page wider than the window.
- **More text can be translated.** The audit report, the name of a whole-library audit,
  the title of a share link without a label, the **Watch for new volumes** button and
  the title a scanned magazine still needs were in English in every language. New
  phrases show in English until somebody translates them.

## [0.155.2] - 2026-12-24

### Fixed

- **On a phone, quick taps on neighbouring cards now select both.** In Browse, the
  first tap after **Select** opened the bulk bar over the lower half of the screen, and
  a quick second tap landed on the bar instead of the card. Now a short row with the
  number selected is there from the start, and nothing opens or moves when you pick a
  card. Press **Actions** in that row to open the bulk actions, and again to close them.
  It works the same in any narrow window; a wide window keeps the bar it had.
- **The tip for Select no longer makes the page wider on a phone.** It shows once, the
  first time you use **Select** in Browse. It ran past the edge of the screen, so the
  whole page moved when it went away.
- **Escape in the keyboard help closes only the help.** On Browse the same press also
  left Select mode and dropped the selection, or closed **Saved searches**.
- **The Hardcover import no longer takes one book for another with the same
  surname.** Titles such as "???" and "!!!", or two Hindi titles that differ only in
  a vowel sign, counted as one title, so one book could be merged into the other. A
  title with or without its accents is now the same title, and an item with exactly
  the book's title comes first, then one with the same accents.
- **A Hardcover import no longer fails on an author with no name.** An author such as
  ", Foo" made the book count as an error. The book is now added.
- **An Audiobookshelf sync and an Audible import link formats by title in every
  script.** Two different titles in Hindi and similar scripts are no longer linked,
  and an accent no longer hides a link, so new links can appear on the next sync. If
  you remove a wrong link by hand, it now stays removed when the titles differ and
  the items share no ISBN.
- **Fetch synopsis works for an item with no author in every script.** Before, a title
  in Russian, Chinese or Arabic found nothing, or took the description of another book
  with the same number. Another volume's description is now refused as well,
  when both titles carry a volume number or one of the marks 上, 中 and 下.
- **Photo Intake no longer takes the details of another book by the same author.**
  A title search could answer another volume or a longer title, and its ISBN,
  publisher and year were saved on your book. The title must now match too. If it
  does not, the row is added under its own title and marked as declined. With no
  author on the row, nothing after the first answer with another title is used,
  because it could be a book about your book. The search for missing covers, which
  also adds missing ISBNs to imported books, has the same check.
- **A printed ISBN that names another book stays off the book.** When Photo Intake
  found that an ISBN in the photo was misread, the search for a cover could still put
  it back. That no longer happens, not even after an archive import that updates the
  book. Type the right ISBN on the item page.
- **Photo Intake recognises a book you have by any of its authors.** A photo that
  showed one of two authors, an initial or no author added a second copy, and left the
  book on your wishlist. The row is now skipped, and a book on your wishlist is marked
  as owned. With no author, that needs a title that only one book in your library has.
  To add another book with the same title, fill in its author.
- **Photo Intake says what happened to every row.** The notice after an add now also
  counts skipped rows. When the server sends an error page instead of an answer, the
  message says so in plain words, and that some books may have been added already.

## [0.155.1] - 2026-12-24

### Fixed

- **A copy whose location belongs to another library no longer causes an error.**
  Older versions could save such a copy. Removing a copy, recording it as gone,
  putting it back, restoring it from Trash or looking the item up in Scan could then
  fail. Shelf now treats that location as **No location**.
- **A person removed from a library can no longer change their reading there.** A
  status, read, finish, rating or journal entry sent at the moment they were removed
  could still be saved. It is now refused with "Not found".
- **A Hardcover edition with only an ISBN-10 keeps its number.** **Import library**
  now stores such a book with its ISBN-13, and matches it to an item that already has
  that ISBN. Before, unless you had chosen that edition on Hardcover, the book arrived
  without an ISBN.
- **After a restore, the Restore button stays off until you load the page again.** A
  second press answered "Restore failed" and took away the name of the copy Shelf had
  saved of your library. The message for a restore that did not finish now says where
  the details are: in the container's log.
- **A refused save of the Photo Intake (Vision) card keeps what you typed.** An image
  size out of range, or a new address without its key, loaded Settings again and
  dropped every other edit, a typed key included. Now the message shows above
  **Save** and the card stays as it is.
- **"Copy from an existing item" keeps what you change while it loads.** A slow answer
  overwrote a field you had typed in or emptied since you picked the item. Now such a
  field stays, and a line says so. Type and platform are copied together or not at
  all, so a game with no platform no longer keeps the platform of the pick before it.
- **The keyboard focus is where you left it after the page reloads.** Ticking **Count
  books read together** on Stats, or a copy leaving or coming back that changes
  whether you own the item, put the focus back at the top of the page. Now it is on
  the box, or on that copy's **Edit**.

## [0.155.0] - 2026-12-24

### Added

- **Shelf can tell you when a newer version exists.** The check is optional and off
  until a server admin turns it on: on the version page, in the setup wizard or in
  **Help me choose**. Once a day Shelf then asks GitHub for the newest version, and
  **Check now** asks at once. A newer version shows on the version page with its
  notes, and as a card on Home for server admins, who can dismiss it. GitHub sees
  this server's address and the time, and nothing about your library or the version
  you run. While it is off, it sends nothing. See
  [Updates](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/settings.md#updates).
  Asked for in [#327](https://github.com/dgahagan/shelf/issues/327), with thanks to
  [@GpsM2](https://github.com/GpsM2) for the idea.

## [0.154.2] - 2026-12-24

### Fixed

- **Auto-refresh on the Logs page keeps going.** It reloaded the page once and
  then switched itself off, and a half-typed search became the filter. Now the list
  updates every 10 seconds, and your place on the page and your typing stay. See
  [The log viewer](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/users-and-roles.md#the-log-viewer).
- **A slow title search no longer shows its results after you move on.** Books could
  appear under "Video Game" when you changed the media type or the mode, or added an
  earlier result, before the search had answered. The same title entered again after
  such a change is now searched.
- **"Copy from an existing item" shows the results for what you typed last.** An older
  answer could replace a newer one, or open the list again after you had picked an
  item.
- **Every Copy button now works over plain HTTP.** The buttons for invite links and
  share links did nothing there, or when the browser refused the clipboard. If the
  browser allows no copy at all, the link is shown for you to copy.
- **More of Shelf follows your language.** Media types, the questions before a
  delete, the BoardGameGeek settings, chart messages, the wrap-up and several
  messages were always in English. New texts stay in English until someone translates
  them on [Weblate](https://hosted.weblate.org/engage/shelf-library/).
- **The valuation report no longer adds items with no location to a location that
  you named "No location".**

## [0.154.1] - 2026-12-24

### Fixed

- **A copy can no longer be filed at another library's location.** Adding or
  editing a copy with such a location was accepted, and the copy then showed no
  location. It is now refused, with the same message as for a location that does
  not exist.
- **A number that is far too long is now refused instead of causing a server
  error.** One of them could be saved: a very long **Overdue after** number in
  Settings broke Browse for everybody until it was changed. The highest value is
  now 36,500 days. An item's value must be a number, zero or more; before, a
  negative or infinite value was saved and counted in the insurance report.
  Requests and backups that hold broken data are refused with a message too. See
  [Seeing what's out](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/lending.md#seeing-whats-out).
- **"Today" is now the day in your server's time zone everywhere.** If you set
  `TZ`, a loan could turn overdue some hours early or late, and an item added
  near the end of a month could count in the wrong month on Stats and in a
  wrap-up. See
  [Environment variables](https://github.com/dgahagan/shelf/blob/main/docs/configuration.md#environment-variables).
- **The only server admin can get back in with one command.** The guide told you
  to stop Shelf and edit the database by hand. It now gives the reset command,
  which also asks for at least 8 characters, as every form does. See
  [Locked out](https://github.com/dgahagan/shelf/blob/main/docs/troubleshooting.md#locked-out).

## [0.154.0] - 2026-12-24

### Added

- **Shelf shows its version, and what changed in it.** A server admin sees the
  version at the top of Settings. **What changed** beside it opens the release
  notes, and after an update every version since the last one is marked **New**.
  The notes come with Shelf, so the page makes no network call. See
  [Version](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/settings.md#version).
  Asked for in [#327](https://github.com/dgahagan/shelf/issues/327).
- **A portable archive names the version of Shelf that wrote it.** Older versions
  of Shelf still import it.

## [0.153.0] - 2026-12-24

### Fixed

- **An import no longer writes one item over another with the same title.** Two
  items can share a title, author and type, such as two editions of an audiobook
  or a DVD and a Blu-ray. An Update from Shelf's own archive or CSV, or from an
  Audible file, could give one of them the other's year, publisher, ASIN or
  ownership. Each row now goes to the item whose details agree with it.
- **Shelf's own CSV brings back every item.** Before, a second item with the same
  title was dropped without a word when you imported into an empty library.
- **An import names every row it leaves out, and says why.** A row can repeat
  another one, or could be one of several items with its title. The archive
  preview lists them before anything is written. See
  [Rows not imported](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/import-and-export.md#rows-not-imported).
- **A title or ISBN stored with a tab or another odd space at its end is
  recognised**, so an import no longer adds that item a second time.

One thing to know: if you merged two items with the same title, or deleted one
for good, importing a file made before that now adds the missing one back.

## [0.152.2] - 2026-12-24

### Changed

- **Volumes with different numbers stay separate rows in Photo Intake.** When a
  photo was split into tiles, *Volume 1* and *Volume 2* of a series could become
  one row. A volume can now be listed twice when one tile hides its number, so
  delete the extra row. See
  [Photo Intake](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/photo-intake.md#using-it).

### Fixed

- **Books with titles in Russian, Greek, Chinese and other non-Latin scripts are
  no longer lost from a photo split into tiles.** Different books without an
  author could become one row.
- **Photo Intake keeps the printed ISBN of a book with a non-Latin title** when
  the catalogue has the title in the same script. A correct ISBN was thrown away,
  and the full lookup with it. A different book whose title has the same number is
  no longer taken for yours.
- **The Duplicates page finds books with non-Latin titles** under **Same title
  and author**. See
  [Duplicates and merging](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#duplicates-and-merging).

## [0.152.1] - 2026-12-24

### Fixed

- **The camera now goes off when you close it before it is ready.** If you
  pressed **Cancel** or **Stop** while the browser was still asking for
  permission or starting the camera, the camera came on afterwards with no
  picture and no way to turn it off. This affected Photo Intake, Scan, Shelf
  Fill, the edit page and Store Mode.
- **A camera you have closed no longer scans.** On the Scan page, a camera
  closed before it was ready could still read a barcode and add the item.
- **The edit page's camera shows its picture on Android.** **Scan ISBN** and
  **Scan UPC / EAN** often opened with an empty viewfinder that read nothing.
- **Scan Next says so when the camera cannot open again.** On iPhones and on
  desktops, Scan and Shelf Fill showed an empty viewfinder instead.

## [0.152.0] - 2026-12-24

### Changed

- **A scan made after your sign-in expired now says that you are signed out.** It
  said only "Scan failed". A **Sign in** link stays beside the unsent scans and on
  the camera's result. Before Send again sends anything, Shelf checks that the
  same person is signed in. See
  [Scans that were not sent](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#scans-that-were-not-sent).
- **Send again and Discard stay in place above a long list of unsent scans.** The
  list scrolls instead of pushing them down the page.

## [0.151.1] - 2026-12-24

### Fixed

- **A title search in Wishlist mode now adds to the wishlist.** Before, it filed
  the item as owned, and took an item already on your wishlist off it. An item
  you already have is now left as it is. See
  [Title search](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#title-search-no-barcode).

## [0.151.0] - 2026-12-24

Every way of adding an item now checks what you already hold: your library,
your wishlist and your Trash.

### Changed

- **More ways of adding an item now count as buying it.** Scanning something on
  your wishlist already marked it owned. Adding it from a title search, on the
  Music page, as a magazine issue or from a shelf photo now does the same,
  instead of leaving it on the wishlist. A film or game with a different year is
  left alone. So is a photo match on the title only, or on a book whose printed
  ISBN is that of another edition. See
  [Wishlist](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/wishlist-and-store-mode.md#wishlist).
- **Photo Intake no longer brings a book back from Trash on its title alone.**
  It needs a printed ISBN, or an author and a lookup that finds the same title.
  Otherwise the row is skipped, and the reason says the book is in Trash. See
  [Photo Intake](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/photo-intake.md#using-it).
- **The Music item page shows whether you own the item.**

### Fixed

- **The location you choose is used when a wishlist item becomes owned.** Shelf
  ignored it and kept the one saved with the wish, or none. This also applies
  to an item you did not own that an add brings back from Trash. See
  [Scan modes](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#scan-modes).
- **Changing the location or platform after a title search now works.** The
  results kept the choice from when they appeared. They now use the one chosen
  when you press **Add**. See
  [Title search](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#title-search-no-barcode).
- **A release that MusicBrainz has merged no longer causes a server error.** If
  you already have the release that replaced it, adding the old one opens your
  item. Refreshing an item onto a release that another item holds is refused,
  and nothing changes. See
  [Music](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/music.md#refresh-metadata).
- **Confirming a magazine issue no longer opens a different one** that has the
  same number or date but another barcode. The new issue is now added. See
  [Barcode identity](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/periodicals.md#barcode-identity).
- **Adding a book from Hardcover finds the one you have when the ISBN is written
  another way**, as an ISBN-10 or with hyphens. Before, that could cause a
  server error. The Hardcover import compares ISBNs the same way.

## [0.150.1] - 2026-12-23

Fixes for [Photo Intake](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/photo-intake.md),
which reads the books on a shelf from a photo.

### Fixed

- **Photo Intake keeps the second photo when the first one's books are added.**
  Choosing or reading another photo while an add was still running could lose
  the new photo's rows when the add finished. Those buttons are now disabled
  until it ends, and a photo that arrives anyway keeps its own rows. See
  [Photo Intake](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/photo-intake.md#using-it).
- **An odd answer from a vision model no longer causes a server error.** Photo
  Intake now shows the books it can use, or a message that says what was wrong.
  One bad entry no longer costs you the others, and a title that is a number,
  such as *1984*, is kept. See
  [Troubleshooting](https://github.com/dgahagan/shelf/blob/main/docs/troubleshooting.md#photo-intake-finds-nothing--garbage).
- **An image size that cannot work is refused.** Settings saved sizes such as
  0 or 2. With 0, Photo Intake could not size a photo or offer high-res tiling,
  and with 2 it planned millions of tiles. The size must now be from 256 to
  100000, or blank for the default. A size already stored below that range is
  read as the default, and one above it as 100000. See
  [Photo Intake](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/photo-intake.md#setup).

## [0.150.0] - 2026-12-23

You can now put a shelf in order without dragging. The **Arrange** page also no
longer says an order is saved when it is not the one you see.

### Added

- **Move up and Move down on the Arrange page.** Every copy has both buttons.
  They work by keyboard and by touch, and each press moves the copy one place.
  The page says the new place, so a screen reader can read it out. As with
  dragging, nothing is kept until you press **Save order**. See
  [Arrange a physical shelf](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/locations.md#arrange-a-physical-shelf).

### Fixed

- **"Saved" now means the order you see.** If you moved a copy while a save was
  running, Shelf said the order was saved, although your last move was not. It
  now says that an earlier order was saved and asks you to save again.
- **An automatic sort no longer discards a copy you move while it runs.** The
  sorted list appears without reloading the page.
- **The # number beside each copy is right as soon as the order is saved.**
  Before, it kept the old number until you reloaded the page.
- **A long title or barcode no longer makes the Arrange page wider than the
  screen.** It wraps onto the next line.

## [0.149.3] - 2026-12-23

Audiobookshelf can send a full publication date, such as `2016-12-13`, and Shelf
stored it whole in a field meant for a year. Those items showed an empty year in
**Edit**, lost it when you saved the form, and sorted in the wrong place.

### Changed

- **Shelf now keeps only the year of a publication date.** On the first start
  after the upgrade, every stored date becomes its year, in every library and in
  Trash, so an item page that showed `2016-12-13` now shows `2016`. **The month
  and day are dropped for good.** Audiobookshelf still has them for the items
  that are still there. Restoring an older backup or importing an older archive
  does the same. See
  [Upgrading](https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md#after-upgrading-to-01493).

### Fixed

- **Editing an item synced from Audiobookshelf no longer clears its year.** The
  form shows the year, and saving keeps it.
- **Sorting by year puts those items in the right place**, in Browse and when a
  shelf is arranged by release.
- **A CSV update no longer gives one item another item's year** when both have
  the same title, author and type. An item with no year is still filled in.
  Importing an Audible file can still mix the two years up.
- **The details of an Audiobookshelf sync are readable on a phone.** Long lines,
  such as the reason an item was skipped, now wrap and are no longer cut off.

There is nothing to do when you upgrade. Take a backup first, as always, because
this conversion cannot be undone.

## [0.149.2] - 2026-12-23

A book on your wishlist can have a location, such as the shelf you plan to put
it on. Shelf treated that as proof that you had the book, and recorded a copy of
it when you saved the item or imported it from a CSV. Importing Shelf's own
exports also went wrong for items saved long ago with an invalid ISBN: the CSV
import refused them, and the archive import added them a second time.

### Changed

- **A location on an item you do not own no longer creates a copy.** Shelf keeps
  the location, and adds the copy there when you mark the item as owned. This
  applies to saving, scanning, bulk changes and imports. Copies that an earlier
  version added are not removed, because Shelf cannot tell them from the ones
  you recorded. You can remove them on the item's page. See
  [Items](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#an-item-with-no-copy-recorded).
- **A CSV row with an invalid ISBN is now imported without it**, not refused. The
  summary lists the row, the title and the ISBN from the file, so you can add the
  right one. See
  [Import and export](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/import-and-export.md#an-isbn-that-is-not-valid).

### Fixed

- **Importing your own archive no longer adds a second copy of an item whose
  ISBN is invalid.** Shelf now recognises the item by its title, author and type.
- **Two different books with the same title and author stay two items** in a CSV
  import when their invalid ISBNs differ, or when only one of them has one.
- **An item in Trash no longer overwrites the one you kept** when you update from
  an archive and the two match by title, author and type.
- **A deleted CSV row that names a location you no longer have is skipped** when
  it matches an item, not reported as an error.
- **One barcode conflict no longer stops a whole Audiobookshelf sync.** If a
  book changes format there and another item already holds its barcode in that
  format, the sync skips that book, says which item is in the way, and carries
  on.

There is nothing to do when you upgrade. If you correct an invalid ISBN by hand,
take a new export afterwards: an older one no longer matches that item and
would add it again.

## [0.149.1] - 2026-12-23

Restoring a backup used to replace your library first and find the problems
afterwards. A damaged file was accepted, and there was no way back. Now Shelf
checks the backup before it touches anything, and keeps the library it replaced.

### Added

- **You can undo a restore.** Shelf saves the library it replaces in the data
  folder, as `shelf_before_restore_<date>_<time>.db`, and keeps the newest
  three. To go back, upload that file on the same **Backup & Restore** card.
  The docs also say how to put it back by hand if you
  [cannot sign in after a restore](https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md#if-you-cannot-sign-in-after-a-restore).

### Fixed

- **A damaged backup no longer replaces your library.** Neither does one that
  cannot be updated to the version you run. Shelf refuses it, says why, and
  leaves your library as it is.
  [Troubleshooting](https://github.com/dgahagan/shelf/blob/main/docs/troubleshooting.md#a-backup-is-refused-when-you-restore-it)
  says what to do about each message.
- **A restore can no longer hang Shelf** when something else keeps the database
  locked. It gives up after 10 seconds and changes nothing.
- **A disk that is too full for a restore gets a clear message**, not just
  "Restore failed".
- **The restored currency shows at once**, not only after a restart.

Each saved library is as large as `shelf.db` and holds the same private data.
A restore needs free space of about three times the size of `shelf.db`. There
is nothing to do when you upgrade.

## [0.149.0] - 2026-12-23

A bedtime story is one book finished by two people. Until now, recording it for
a child meant switching to **Reading as**, adding the read, switching back and
adding it again for yourself, and your own part then filled your yearly goal.
Now you record it once for everyone who heard it.

### Added

- **Record a finish for several people at once.** If you look after a
  [reader](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/users-and-roles.md#readers),
  a book's page has **Record a finish**. Tick yourself and your readers, choose
  **Read together** or **Each on their own**, check the date and press
  **Record**. Each person gets the read in their own history, and a read they
  had open is finished with its start date and journal kept. Record the same
  book again tomorrow and it is a second read. See
  [Items](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#whats-on-the-page).
- **Books read together are marked Together** in the history, and do not count
  toward your own goal, Stats or wrap-ups unless you want them to. For a reader
  they do count. A **Count books read together** box on the reading goal card
  changes either, and a reader who gets an account of their own keeps their
  numbers. See
  [Books read together](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/stats-and-valuation.md#books-read-together).
- **The archive keeps the Together mark.** An older archive imports as before.

### Changed

- **A book read together sends no finish date to Hardcover.** Its status and
  rating still go. If Hardcover has another status for the book, the next sync
  may put that one back; the finished read stays in Shelf.

Upgrading runs three small database migrations (142 to 144). Every read you
already have is an ordinary one, so no count changes.

## [0.148.2] - 2026-12-22

If you use Audiobookshelf, a sync could undo your own work. A description,
year, publisher or ISBN you typed for an audiobook was wiped by the next sync
whenever Audiobookshelf had nothing for that field, and the cover you had
chosen was replaced with its own. Scheduled syncs did this with nobody
watching. Now a sync only writes what Audiobookshelf actually has.

### Fixed

- **An Audiobookshelf sync keeps the details it has no value for.** A field
  that is empty in Audiobookshelf is left as it is in Shelf. A value it does
  have still wins, so a correction made there arrives as before. Values that
  earlier syncs wiped are not brought back. See
  [Audiobookshelf](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/integrations.md#audiobookshelf).
- **An Audiobookshelf sync no longer replaces a cover you chose.** It downloads
  a cover only for an item that has none.

### Changed

- **Clearing a field in Audiobookshelf no longer clears it in Shelf**, because
  a sync cannot tell "cleared" from "never filled in". Clear it in both.
- **A cover you change in Audiobookshelf no longer arrives by itself.** To take
  it, open the item, press **Find cover** and then **Remove cover**, and sync.
- **An item that changes format in Audiobookshelf** onto the ISBN of another
  item you have in that format is skipped, with the reason in the sync's
  details.

Upgrading changes no data.

## [0.148.1] - 2026-12-22

Merging two records of one book could lose what you had written down about it,
and a CSV export that included Trash could come back with the wrong copy of an
item. A merge cannot be undone, so this release makes sure it keeps everything
the records know.

### Fixed

- **A merge keeps the shelf.** When the record you kept had no location and the
  other one did, the location was lost: the item showed none, and the next save
  cleared the copy's shelf too. The kept record now takes the location of its
  primary copy.
- **A merge with a copy you own makes the kept record owned**, and takes it off
  your wishlist. Before, a wishlist entry merged with the book you then bought
  stayed a wish.
- **A merge no longer drops details without a word.** Notes, the value you
  typed, barcode, language, original title, platform, running time, player
  counts, the series number and the Audiobookshelf and Hardcover links are now
  copied when the kept record has none, and so is the cover. When both records
  have different notes, both are kept, one after the other. See
  [Duplicates and merging](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#duplicates-and-merging).
- **The Duplicates page marks exactly what a merge will take**, for whichever
  record you choose to keep. In a group of more than 50 records it says that it
  does not.
- **Editing an item with no location leaves its copy's shelf alone.** If an
  earlier merge left an item without its location, open **Edit**, pick the
  location and save. That puts both right.
- **Importing a CSV no longer lets an item in Trash replace its live twin.**
  When two items shared a title and author and had no ISBN, the one listed
  first won, even if it was the deleted one. Rows marked deleted are now read
  last, and never change an item you have, in either mode. See
  [What an import does with Trash](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/import-and-export.md#what-an-import-does-with-trash).
- **An item's notes show their line breaks**, and a very long word no longer
  makes the page scroll sideways.

Upgrading changes no data.

## [0.148.0] - 2026-12-22

A scan could vanish without a word. With a USB or Bluetooth scanner, a code
sent while Shelf was still looking up the last one was ignored, or cut short. A
scan that failed because the connection dropped was simply gone. And Store Mode
lost a scan when the browser had no room to save it. Now you can scan at your
own pace, and a scan that gets no answer stays on the screen until you deal
with it.

### Added

- **Scans that were not sent are listed, with Send again and Discard.** When the
  connection drops, Shelf reports an error or your sign-in has expired, the code
  goes into a list under the barcode field on Scan and Shelf Fill. **Send again**
  sends each one with the settings it was scanned with. The list survives a
  reload, and signing in again, in the same browser tab. Shelf never sends it on
  its own after a reload. See
  [Scans that were not sent](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#scans-that-were-not-sent).
- **Store Mode says when it could not save a scan.** If the browser is out of
  storage or allows none, the scan is kept while the page stays open, and a line
  asks you to leave it open until the scans have synced.

### Changed

- **You no longer have to wait for one scan before the next.** On Scan and Shelf
  Fill, typed and hardware-scanner codes wait in line and go out one at a time,
  in order, and a line says how many are waiting. Each keeps the mode, location,
  borrower and tags that were set when you scanned it. The camera still reads
  one barcode at a time.
- **The barcode field empties as soon as you send a code**, not when the result
  arrives, and the result no longer moves the cursor. If you have clicked into
  another field, you stay there.
- **Store Mode gives up the "Also in" note to save a scan.** When storage is
  full, the other libraries' codes are dropped to make room for a queued scan.

### Fixed

- **A second scan made during the first is no longer lost or cut short.**
- **Store Mode works in a browser that blocks storage.** It loads your library
  while you are online and looks scans up. Before, the first unknown code
  stopped the scan halfway.

Upgrading changes no data.

## [0.147.0] - 2026-12-22

A child who reads could not have a reading history in Shelf without being
given a login of their own, and with it a password to keep and a way into the
library. Now an adult can add a **reader**, a child with a name and no
sign-in, and record their reading for them.

### Added

- **Readers: a reading history with no login.** An owner or member adds a
  reader from account menu → **Readers** (also on the Sharing page), with a
  nickname of 1 to 40 characters. The adult who adds it becomes its
  **guardian**; more guardians can be added, and a reader always keeps at
  least one. A reader cannot sign in by any route: the sign-in page, a
  password reset, an API token or a trusted proxy header. See
  [Users & roles → Readers](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/users-and-roles.md#readers).
- **Reading as.** A guardian picks a reader under **Reading as** in the
  account menu, and from then on every read, rating, journal entry, Up Next
  change and reading goal is the reader's. Home, Stats, the wrap-up, the
  Journal and Up Next show the reader's. A banner on every page names who you
  are reading as, with **Back to me**. Everything else stays yours: your role,
  loans, share links, gift claims, saved searches and the whole Account page.
- **Only a guardian sees a reader's reading.** An owner who is not a guardian
  sees the reader's name and guardians and nothing more. They can make
  themselves a guardian, in the open: their name joins the list the other
  guardians see.
- **Give a reader their own sign-in.** When a child is ready, a guardian
  promotes the reader to an ordinary account with a username (2 to 64
  characters) and a password. Every read and journal entry comes with it. It
  starts as a viewer.
- **A reader whose last guardian leaves is kept**, with its history, and an
  owner can adopt it or delete it. Shelf never deletes a reader on its own.

### Changed

- **Hardcover stays yours while you read as a reader.** Nothing is sent to your
  Hardcover account, and the Hardcover push, import and export are hidden and
  refused. Importing a portable archive is refused too; switch back to
  yourself to do it.
- **A portable archive exported while reading as a reader holds the reader's
  history**, and none of yours. A preview made for one person cannot be
  imported as another.
- **A page left open for someone else saves nothing.** If you switch who you
  read as in one tab, a page still drawn for the other person in another tab
  writes nothing when you save from it. Most pages reload to show the right
  person; a few say why.
- **Settings → Users lists readers** as *Reader (no sign-in)*. Deleting one
  there deletes its reading history.

Upgrading runs three migrations that add one column and one empty table; no
existing account changes. See
[Upgrading](https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md#after-upgrading-to-01470).
Reading together, where one session records a read for several people at once,
is planned and is not in this release.

## [0.146.1] - 2026-12-21

Nothing you can see changes. This release halves the time the automated checks
take before a release can go out, from about 54 minutes to about 27.

### Changed

- **The browser tests run in three parts at once.** Each part runs its share of
  the files in order on its own test server, and all three must pass before a
  release is tagged. `make test-e2e E2E_SHARD=2/3` runs one part locally.
- **The whole browser suite also runs in one piece every night.** That is the
  only run that finds a test broken by data another part's tests left behind.
  If it fails, it opens an issue on GitHub, and the next passing night closes
  it. It does not hold up a release, so a fault like that can be found after
  one. Both times so far, such a fault was in the tests, not in Shelf.

## [0.146.0] - 2026-12-21

When a book was given away, Shelf had no good place to say so. Removing the copy
called it a mistake, and unticking *I own this item* forgot when it went and
why. Now you can record that a copy left, and Shelf keeps its history.

### Added

- **Record that a copy left.** On the item page, press **Edit** beside a copy,
  then **This copy has left…**. Say whether it was donated, sold, given as a
  gift, replaced or lost, and when, with a note if you want one. The copy moves
  to a **No longer here** list. It is no longer counted in Browse, audits, Shelf
  Fill, Arrange or on label sheets, and your reading history does not change.
  An owned item with no copy recorded has its own **This item has left…**
  button. See
  [When a copy leaves](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#when-a-copy-leaves).
- **When the last copy goes, Shelf asks whether you still own the item.** You
  may have it another way, such as a digital copy, so Shelf does not guess.
- **Correct it or undo it.** **Edit** changes the reason, date or note. **Put
  back** returns the copy with its details, barcode and location, and marks the
  item as owned again if it was not.
- **Scanning the label of a copy that left says what happened to it**, such as
  *Copy #2 was donated on 2026-12-20*, in every scan mode, and changes nothing.
  In an audit it is listed under **Unexpected**.
- **The portable archive carries this history**, and merging two items keeps it.

### Changed

- **Edit is shown for every copy.** A single copy with no location and no
  details had no **Edit** button. It now shows *No location* with **Edit**
  beside it, for members and owners.
- **+ Another copy** on the scan card adds one copy, not two, when the item's
  only copy has left.

### Notes

- **Only members and owners see the note**, because it may name a person.
  Viewers see the reason and the date. The note is in a portable archive, so
  think of it before you give one to someone else.
- **An item on loan keeps its last copy** until the loan is checked in. A loan
  is of the item, so with another copy left Shelf does not guess which is out.
- **Remove copy** is still there, for a copy recorded by mistake.
- **An older Shelf ignores this history.** If you import a new archive into one,
  copies that had left come back as ordinary copies.
- Three small database migrations run at first start. No existing copy changes.

## [0.145.1] - 2026-12-21

Nothing you can see changes. This release strengthens the automated tests that
protect two things after an upgrade: that a page loads the new version of its
files, and that Store still works with no connection.

### Changed

- **The upgrade tests catch more.** They now fail if one page loads the same
  file twice, an old copy and then a new one. They also start Store's camera
  with the server switched off, on a computer and on a touch device, where
  before they only checked that the scanner files had loaded. Both already
  worked; the tests now prove it for every release.

## [0.145.0] - 2026-12-21

Typing a barcode on a phone opened the full keyboard, so every digit of an
ISBN took a hunt along the top row. Now the barcode field on Scan and Shelf
Fill opens the number pad, with a button to switch to letters when a code needs
them. The idea comes from
[@fathermahoney](https://github.com/fathermahoney)'s fork.

### Added

- **The number pad for typed barcodes.** On a phone, the barcode field on Scan
  and Shelf Fill opens the number pad. **Full keyboard**, beside the field,
  switches to letters for an ISBN-10 ending in X or a copy label, and
  **Number pad** switches back. Shelf remembers the choice on that device for
  both pages. See
  [Input methods](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/scanning.md#input-methods).
  Idea from [@fathermahoney](https://github.com/fathermahoney)
  (Tanglesprings/library-of-tanglesprings).

### Notes

- **A barcode scanner works as before.** The setting only chooses the
  on-screen keyboard.
- **The button appears only on narrow screens.** A computer, or a phone held
  sideways, has no button to show.

## [0.144.0] - 2026-12-20

Browse shows a long list 60 items at a time, so a book on page six was only
found by someone who scrolled to it. Now **Surprise me** opens one item picked
at random from everything the current search and filters match, and Back
returns to the same list.

### Added

- **Surprise me on Browse.** A button beside the Collection count opens one
  item at random from the whole filtered result, not only the cards loaded on
  screen. Set a filter first, such as unread books on one shelf, to narrow the
  pick. Back returns to the same results, with the same filters and sort order.
  See
  [Surprise me](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/browse-and-search.md#surprise-me).

### Notes

- **Opening an item this way changes nothing about it.** No status, rating or
  history is recorded.
- **The pick stays in the library you are in**, even with **Search all my
  libraries** ticked, and never opens an item you could not find in Browse
  yourself.
- **The same item can come up twice in a row.** Each pick is independent.

## [0.143.0] - 2026-12-20

A new Shelf asks you to pick Minimal, Standard or Everything before you know
what the features are. A family with films, music and an Audiobookshelf server
fits none of the three, and had to read 22 switches to find the right ones. Now
**Help me choose** asks what you own and what you want to do, and suggests the
rest. This release also carries Dutch translations from cosmicVoid0.

### Added

- **Help me choose.** Three questions on one page: what you own, what you want
  to do, and how much you want to see. Shelf then suggests which features to
  turn on, with a short reason for each, and marks what would change. You can
  change any box, and nothing is saved until you press **Save these features**.
  A server admin finds it on Home while the library is empty, and at any time
  under **Settings → Features**. See
  [Help me choose](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/getting-started.md#help-me-choose).
- **What a feature costs to set up.** The guide says whether each feature works
  now, needs a free key, needs your own server, or may cost money. It also
  lists optional keys that suit what you own, such as TMDb for DVDs.
- **A first thing to do.** After you save, the guide offers one next step: scan
  an item, import a file, or connect a service.
- **More of Shelf in Dutch.** Contributed by cosmicVoid0 through Weblate in
  [#313](https://github.com/dgahagan/shelf/pull/313).

### Changed

- **A feature that needs setup now says what it needs.** Its row under
  **Settings → Features** names the key or server, and a **Set it up** button
  opens the right field. Before, every row said "configure it under
  Integrations", which was wrong for Buy links.
- **A link can open one Settings card.** For example,
  `/settings?tab=integrations#tmdb_api_key` opens the TMDb key.

### Notes

- **The three profiles are unchanged**, and a new install still starts on
  Standard unless you choose another.
- **The guide does not store your answers.** It saves only the switches. The
  answers are in the page address, so your browser history and the server's
  logs can keep them.
- **Switches apply to every library on the server.** Turning a feature off
  removes no data and no saved key.

## [0.142.0] - 2026-12-19

If you are copying your discs and tapes to a server, Shelf could not tell you
which ones were left. People used a "ripped" tag, which says what is done but
not what is still on the shelf. Now each disc or tape can record whether you
have digitized it, and Browse lists what is left, by location.

### Added

- **Record what you have digitized.** The item page of an owned DVD, CD, vinyl
  record or cassette has a **Digitization** section. One button marks it as
  digitized. **More choices** also has *Digitized and checked* and *Skipped*,
  and a note of up to 500 characters, such as "disc 2 missing". Digitized means
  every disc in the item. See
  [Digitization](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#digitization).
- **List what is left.** Browse can filter by digitization. Choose **Not
  digitized** with a location to see which stack to copy next.
- **Set it on many items at once.** Browse's bulk bar has a **Digitization**
  control for members and owners. It changes only the discs and tapes you own in
  the selection, says how many it left alone, and never touches a note. If you
  have been using a "ripped" tag, filter by it first; your tags stay as they are.
- **It travels with your library.** The CSV export has two new columns,
  `digitization` and `digitization_note`, after `disc_format`, and the import
  reads them. The portable archive carries both. A file without them clears
  nothing.
- **Digitization in the API.** `/api/v1/items` takes a `digitization` filter,
  and an item's detail has `digitization` and `digitization_note`.

### Notes

- **You keep the record by hand.** Shelf does not connect to your media server
  or look at your files, and marking a disc does not mark it watched or listened
  to.
- **Selling an item or changing its type hides the record and keeps it.** It
  comes back if you change the item back.
- **An archive does not overwrite your record on a title match.** In **Update**
  mode, only a matching barcode or ISBN lets it replace one. A CSV has no
  barcode column, so there a row with the same title does replace it.

### Upgrading

- **Three migrations run.** Two add an empty column to the items. The third
  turns the new feature off where Valuation is off, so a library set up as
  Standard or Minimal looks the same as before. Turn it on under **Settings →
  Features**. Take a backup first, as always.

## [0.141.0] - 2026-12-19

Shelf keeps DVDs and Blu-rays as one type, so it could not tell you which disc
you have. People used tags for it. Now a film can record its disc format, a scan
fills it in when the barcode's title names it, and Browse can filter by it.

### Added

- **Record which disc a film is on.** A DVD / Blu-ray item can now say DVD,
  Blu-ray, 4K UHD, or a set of them for a combo pack. Set it with **Edit**, under
  **Media Details**. The films you already have stay Unspecified until you
  choose. See
  [Disc formats](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/items.md#disc-formats).
- **A scan fills it in when the barcode's title names it.** The card shows what
  was recorded, such as *Format: Blu-ray*. Shelf does not guess, and scanning a
  film you already have changes nothing.
- **Filter Browse by disc format.** A combo pack is found under each of its
  formats and counted once in the total. **Unspecified** finds the films with
  none recorded. The filter appears once a film has a format.
- **Set the format on many films at once.** Owners get a **Disc format** control
  in Browse's bulk bar. It changes only the films in the selection. If you have
  been using a `Blu-ray` or `4K` tag, filter by it first; your tags stay as they
  are.
- **The format travels with your library.** The CSV export has a new
  `disc_format` column, after `platform`, and the import reads it. The portable
  archive carries it too. A file without it clears nothing.
- **Disc formats in the API.** `/api/v1/items` takes a `disc_format` filter, and
  an item's detail has a `disc_formats` list.

### Fixed

- **A bulk change in Browse says what it did.** The *Updated N items* message
  was wiped when the page reloaded. Now it shows after the reload.
- **The bulk bar no longer covers the list on a small phone.** It takes at most
  half the screen, and you scroll inside it to reach the rest.

### Notes

- **Two releases of one film stay apart when you import an archive.** In
  **Update** mode, a DVD matched to a Blu-ray by title alone keeps its own
  format and its own barcode. Before, the archive's barcode replaced it.
- **A CSV cannot tell two releases of one film apart**, because it has no
  barcode column. To move both, use the portable archive.

### Upgrading

- **One migration runs.** It adds one empty column to the items and changes no
  data. Take a backup first, as always.

## [0.140.0] - 2026-12-19

If you listen in Audiobookshelf, Shelf never knew when you finished a book. The
library sync brings in the books themselves, but your reading status and history
had to be kept up by hand. Now each reader can connect their own Audiobookshelf
account and bring their finished books into their own history. This is the first
part of [#193](https://github.com/dgahagan/shelf/issues/193), asked for by
[@akouwenberg](https://github.com/akouwenberg).

### Added

- **Import the books you finished in Audiobookshelf.** Save your own
  Audiobookshelf API key on your **Account** page, and press **Check for
  finished books**. Shelf lists what an import would do, and you choose what to
  import. A new finish becomes a finished read with its dates. A book you are
  reading in Shelf is closed as finished, and keeps its start date and journal.
  Any role can do it, and each reader sees only their own account's books. An
  Audiobookshelf admin has to make the key, and it needs Audiobookshelf 2.26 or
  newer. See
  [Import your finished books](https://github.com/dgahagan/shelf/blob/main/docs/user-guide/integrations.md#import-your-finished-books).
- **Reads you already have are not added twice.** A finish within a day of a
  finished read in your history is left out. One that may be the same read, for
  example because yours has no end date, is listed but not ticked. If you
  finish a book again later, check again, and Shelf offers the new finish.

### Notes

- **Nothing runs by itself.** There is no schedule, and Shelf changes nothing in
  Audiobookshelf or on Hardcover. If Hardcover has another status for the book,
  its next sync may put that one back; the finished read stays in your history.
- **Audiobookshelf keeps only the latest finish of each book.** An earlier
  listen that you did not import cannot be brought in. Podcasts are left out,
  and so is a book that the library sync has not linked.
- **Your key goes only to the server address you saved it for.** If an admin
  changes the Audiobookshelf address, Shelf asks for your key again.

### Upgrading

- **Two migrations run.** They add one empty column to the reads, with an index,
  and change no data. Take a backup first, as always.

## [0.139.1] - 2026-12-19

Six fixes. Two of them stop Shelf from saving the wrong thing: two people who
answered the same Shelf Fill question at once could both file an item, and a
first copy added with no location left the item listed at its old shelf. The
others keep a slow search, an expired session or a browser without storage from
getting in your way.

### Fixed

- **One Shelf Fill decision files one item.** When two people answered the same
  scan to decide at nearly the same moment, or one scan was sent twice, both
  answers could be filed. Now only the first is. The second answer's card says
  *Already decided*. A repeated scan shows what the first one filed, and says
  *Already recorded in this session* when that has no position on the shelf.
- **The first copy decides where an item is.** Adding a first copy with no
  location to an item that had one left the item listed at its old shelf. Now
  the item has no location either.
- **An expired session sends you to the sign-in page.** A search, a filter or
  a form could paste the sign-in page into the middle of the page you were on.
  A scan still says *Scan failed* and keeps your results and any open card.
- **The newest Browse choice wins.** Changing a filter again while the list was
  still loading could lose the second choice. Now it replaces the first one.
- **Scan and Shelf Fill work when the browser's storage is switched off or
  full.** The pages could fail to start, or not finish switching mode. Now they
  work, but the browser does not remember the choices it cannot store.
- **A barcode no database knows keeps the type you picked.** A book with a
  shop's own barcode, scanned as Book, was saved as a DVD from the **Not found**
  card. Now it is saved as a book. On **Auto** it is still saved as a DVD.
  Reported by [@michaelccc](https://github.com/michaelccc) in
  [#299](https://github.com/dgahagan/shelf/issues/299).

## [0.139.0] - 2026-12-18

Filling a bookcase with Shelf Fill took one sitting. Close the tab, switch
phones or hand the scanner to someone else, and the list of what you had filed
was gone. A barcode Shelf Fill could not settle had to be decided on the spot
or written down by hand. Now a Shelf Fill run can be a **session**. It keeps
what was filed, holds the scans you put aside, and can be picked up on any
device.

### Added

- **Shelf Fill sessions.** Start one from the Shelf Fill page, give it a name,
  and every item you file is recorded in it: added or moved, on which shelf, by
  whom. The session is in the page's address, so any editor can open it on
  another device and carry on where the last scan left off. A session's
  counts and its list of what was filed update after every scan.
- **Decide later.** A card that asks you to choose (a barcode that was not
  found, several pressings of an album, several films or board games) has a
  **Decide later** button. The scan goes into the session's list of scans to
  decide, on the shelf you scanned it at. **Look up again** files it later
  in its place: straight after the item you scanned before it. If that item
  has since moved or gone, the new one goes to the end of the shelf, and the
  card says so.
- **Finish, reopen, rename and delete.** Finishing asks first when scans are
  still to decide. A finished session takes no scans until you reopen it.
  Deleting a session removes only its record and its undecided scans: every
  item and every shelf position stays as it is.

### Changed

- **Save anyway and the board-game pick on a Shelf Fill card are recorded in
  the session.** They still land with no shelf position; the session warns how
  many items have none, with a link to Arrange.
- **A repeated scan request is filed once.** A scan sent again after a lost
  answer (a dropped connection, a double tap) is recognised and filed only
  once. A deliberate second scan of the same barcode is still a second scan.

Sessions are kept in the database, so a database backup holds them. The
portable library archive does not.

## [0.138.0] - 2026-12-17

If you own a novel as a paperback, an ebook and an audiobook, its page said
only "Also available as: Audiobook". It did not say where the paperback stands,
whether you own the ebook or only want it, or how to open either. Now the page
lists every edition you have linked, and a film adaptation is kept apart.

### Added

- **Your editions, on the item page.** One row for each format: whether you own
  it or wish for it, its publisher and year, where its copies are and who has
  it on loan. The item you are on is in the list, marked. It follows **Format**
  links all the way, so a paperback linked to an ebook that is linked to an
  audiobook shows all three. Albums show label and catalogue number for each
  pressing, and more than eight rows fold behind **Show all**.
- **Open in Audiobookshelf, Komga or RomM, from each row.** You no longer have
  to open the audiobook's own page first.
- **Adaptations have their own list.** A film never takes a book's place among
  its editions. Nothing is grouped or merged: each item keeps its own record,
  reading history and copies.

### Changed

- **"Also available as" and "Also in Audiobookshelf" are gone** from the item
  page. The new rows say the same and more.
- **Two quick clicks on Link or Unlink send one change, not two.** The second
  one could leave the page showing an old list.

### Fixed

- **Open in Komga and Open in RomM are back on the item page.** They had been
  missing since 0.44.0 for everyone who is signed in.
- **Unlink works after a merge.** Merging two items could store a link in a way
  that **Unlink** did not find, or store it twice, so it stayed for good.
- **An address without a host, such as `https://:8080`, is refused** in the
  Komga and RomM settings. It gave links that opened nothing.
- **Long publisher, location and linked titles wrap** on the item page instead
  of pushing it wider than a phone's screen.

## [0.137.0] - 2026-12-17

A box in the attic said nothing about what was in it until you opened Shelf and
looked for the right name. Now every location has its own page, and you can
print a QR label that opens it. Shelf also speaks French, thanks to
[@larsvilhuber](https://github.com/larsvilhuber).

### Added

- **A page for every location.** It shows where the location sits, how many
  items and copies are on it and below it, and the places inside it. From there
  you can browse, arrange, fill or audit that location without finding it in a
  list again. Click a location's name in Settings, on its Arrange page or on
  **Find this copy**.
- **QR labels for locations.** Print one for a box or shelf, or one for every
  place below a room, on the same two label stocks as copy labels. Scan it with
  a phone's camera and the page of that location opens. You can rename or move
  the box afterwards and the label still works. A label gives no access:
  whoever scans it signs in as usual.
- **Public address, a new setting under Settings → Library.** It is the address
  the printed codes open, and no location label prints until a server admin
  saves it. Shelf does not guess it from your browser, because a label printed
  from `localhost` would open on no other device.
- **Signing in brings you back to the location you opened.** Before, a
  signed-out scan of a label would have ended on Home.
- **The interface in French ("Français").** A browser set to French gets it by
  itself; **Account → Language** changes it. About three fifths of the text is
  translated so far, and the rest shows in English. You can help fill it in on
  [Weblate](https://hosted.weblate.org/engage/shelf-library/). Contributed by
  [@larsvilhuber](https://github.com/larsvilhuber) in
  [#306](https://github.com/dgahagan/shelf/pull/306).

### Changed

- **The Audit and Shelf Fill links on a location's page choose that location in
  place of the one you used last.** An audit of one location that is already
  open in your browser keeps its own.
- **A label sheet address with a number of more than 18 digits is refused**
  instead of being passed on to the database.

## [0.136.0] - 2026-12-17

Choosing a room in Browse showed only the items filed on the room itself. The
books on its shelves and in its boxes were left out, so you had to open each
place in turn. One checkbox now includes them.

### Added

- **Include sublocations, a checkbox beside Browse's Location filter.** Ticked,
  Garage also finds what is in Garage / Rack / Bin 14. It follows the location
  tree, not the names, so Garage never matches Garage 2. It is off by default,
  so your bookmarks and saved searches show what they did before. It appears
  once one location is inside another, and saved searches keep it.
- **Browse shows how many copies are at a location** when that differs from the
  number of items, such as **12 items, 14 copies here**.
- **The read-only API accepts `include_sublocations=1`** with a
  `location_filter`.

### Fixed

- **A slow search could undo a newer filter choice in Browse.** If you changed
  two filters quickly, the first reply put the second filter back. The newest
  search now wins.
- **Clear all did nothing while a Type search was still loading.**
- **All Locations showed the count of the chosen location.** It now shows how
  many items you get after you clear it.

## [0.135.0] - 2026-12-17

The camera beeped when it read a barcode, before Shelf had an answer. A saved
book and a refused one sounded the same, and typed scans made no sound. You had
to look at the screen after every item. Now each result has its own sound.

### Added

- **Scan and Shelf Fill play a sound for each result.** One short note means
  done. Two notes mean look at the screen. Three falling notes mean the scan
  failed. They play for the camera, a hardware scanner and typed codes. A
  **Sounds** box beside the camera button turns them off on that device.
  Idea from [@Geraven](https://github.com/Geraven)
- **The music match review speaks German, Italian and Simplified Chinese.**
  Its texts were still English in those languages. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#304](https://github.com/dgahagan/shelf/pull/304)

### Changed

- **The camera no longer beeps when it reads a barcode.** That beep came
  before Shelf had an answer. The result sound now plays after it.

### Fixed

- **A scan after your session ended put the sign-in page in the results
  list.** It now says **Scan failed**.
- **A typed scan that failed on the server said nothing.** It now says
  **Scan failed**.
- **An item that Shelf Fill filed without a position showed green on the
  camera.** It now shows amber.
- **Docker Compose ignored two keys set in `.env`.** `.env.example` offers
  `GOOGLE_BOOKS_API_KEY` and `LIBRARYTHING_TOKEN`, but `docker-compose.yml` did
  not pass them on. It does now. A key in `.env` wins over the one saved in
  **Settings**, so check yours if you set it there earlier. Contributed by
  [@ytbjpnu-spec](https://github.com/ytbjpnu-spec) in
  [#305](https://github.com/dgahagan/shelf/pull/305)

## [0.134.0] - 2026-12-16

Browse did not cope well with a long list. One scroll to the bottom loaded
everything you own, and Back from an item often left you somewhere else. Both
are fixed. So are three quieter faults, one of which could send a saved API key
to the wrong server.

### Changed

- **Related Media search** shows items with the same title and a shared
  creator first. You still choose which items to link and how they relate.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#303](https://github.com/dgahagan/shelf/pull/303).
- **Changing the address of an OpenAI-compatible server in Photo Intake needs
  its key again.** Enter the key, or tick **Remove saved key**. Until you do,
  Shelf saves nothing on that form and tells you why.

### Fixed

- **Browse loaded the whole list after one scroll to the bottom** and left you
  at its end. It now loads one batch at a time, and Back or a reload returns
  you to your place, in the middle of the list too.
- **A new OpenAI-compatible address could receive the saved key for the old
  one.** A key now stays with the server it was saved for.
- **Someone removed from a library during a request could still change their
  saved searches or reading goal there.** The membership is checked again
  before the write.
- **Adding a book from title search accepted an ISBN-10 with a wrong check
  digit.** It is now refused.

## [0.133.0] - 2026-12-16

If you look at the same part of your library often, you had to set the same
Browse filters every time, or keep a browser bookmark on each device. Now you
can save a set of filters under a name and open it again with one click.

**This release updates the database.** Take a backup before you upgrade. It adds
one empty table and changes nothing you have.

### Added

- **Save a Browse search under a name.** Set the filters and the sort order you
  want, click **Saved searches** in Browse, type a name and save. Open it later
  from the same place, on any device you sign in on. You can rename or delete
  it. Anyone can save searches, viewers included.
- **A saved search runs again each time you open it.** Shelf keeps the filters,
  not the results, so a book you add tomorrow shows up if it matches.
- **Your saved searches are your own.** Nobody else in the library sees them,
  and each library you belong to has its own list, up to 50 searches. They are
  in a database backup but not in a portable archive, because they refer to
  locations and authors by this server's own numbers.
- To change the filters of a saved search, delete it and save it again. It cannot
  be edited in place, and there is no shared list.

### Changed

- **A Browse filter that matches nothing stays on until you clear it.** A
  bookmark or saved search can name a type, location, tag or language that no
  longer matches anything. Browse shows an empty list and keeps the filter in
  view, with **Location no longer exists** or **Author no longer exists** where
  that is the reason.
- **Browse's remembered filters belong to one library.** After you switch to
  another library, Browse opens without the filters from the first one.

### Fixed

- **Changing one filter could switch off another and show the whole library.**
  It happened when the other filter was a type, location, tag, language or
  "lent out" choice with nothing left to match.
- **The hint on the Select button no longer blocks the button under it.**

## [0.132.0] - 2026-12-16

The installed app always opened Store Mode. If you use it at home to look
things up, add books or change a status, every launch started on the wrong page.
Now you choose where it opens. Requested by
[@notAnElephant](https://github.com/notAnElephant) in
[#297](https://github.com/dgahagan/shelf/issues/297).

### Added

- **Choose the page the installed app opens on.** Your Account page has a new
  setting, **Installed app opens on**: Store, Home, Browse or Scan. It belongs to
  your account, so two people who share a tablet each get their own page. Store
  stays the default, so nothing moves unless you change it. If your page is not
  open to you in the library you are looking at, the app opens Store, and your
  choice is kept.
- **With no connection the app still opens Store,** whatever you chose, because
  Store is the only page that works offline. It is also the only page that
  refreshes the offline list and sends queued scans. If you choose another page,
  open Store now and then while online.

**If the app is already installed,** it opens Store until the browser picks up
the change. Chrome on a computer should do that by itself within about a day,
after you close the app. On a phone, if it still opens Store after that, open
Store online once so queued scans are sent, then remove the app from the Home
Screen and add it again.

### Changed

- **Opening the installed app while signed out** now takes you to your chosen
  page after you sign in. It used to end on Home. With no choice made, that page
  is Store.
- **With Store Mode turned off,** the installed app opens Home. It used to open
  a page that said the feature was off.

## [0.131.3] - 2026-12-16

Six small leaks, closed. None of them let a stranger in, but each left
something where it did not belong: your titles on a phone after you signed out,
a copy of the database on the server's disk, or a saved token sent to a server
it was not saved for.

### Changed

- **Signing out clears the library from the device.** Store Mode's offline list
  used to stay on the phone or computer after you signed out, and the browser's
  Back button could still show your last library page. Both are gone now. Scans
  you have not sent yet stay in the queue, and so do your display choices. After
  you sign in again, open the store page once while online to fill the list. A
  session that simply runs out keeps the list, so it still works in a shop with
  no signal.
- **A new server address needs its token again.** Audiobookshelf, Komga and RomM
  used to accept a new address with the token field left blank, and then sent
  the saved token there. Shelf now sends a saved token only to the address it
  was saved with. To change the address, enter the token too, or remove the
  saved one. Nothing changes while the address stays the same.
- **Exported CSV cells cannot run as formulas.** A title such as `=Equals` is
  now written as `'=Equals`, because a spreadsheet could run the first form.
  Importing the file into Shelf takes the `'` off again. Plain numbers are left
  alone.
- **RomM covers come only from your RomM address.** The scheme and port must
  match now, not only the host name, because the token goes with the request. If
  RomM is behind a proxy and hands out `http://` links while Shelf has an
  `https://` address, its games get no covers until the links match.

### Fixed

- **A database backup no longer leaves a copy on the server.** Each download
  left a full copy in the data folder. It is now deleted when the download ends,
  also when you cancel it, and leftovers from older versions are removed. Two
  backups at once no longer collide.
- **Signing out, or changing your password, now always takes effect.** With a
  session more than three and a half days old, signing out could leave you
  signed in, and changing your password could sign you out of the device you
  were using.
- **Covers are checked at every step of a redirect,** not only at the last one,
  and an odd record key from Open Library is ignored instead of being used in an
  address.
- **A connection error for a vision server shows only its address.** A user name
  or password written into that address is no longer shown.
- **A badly formed Komga or RomM address gets a clear message** instead of
  "Request failed", and long messages on those cards no longer cover the next
  control on a narrow phone.

## [0.131.2] - 2026-12-15

Two places where Shelf told you the wrong thing. Deleting a selection in Browse
always claimed success, and Home's **Update** dialog could show one book's
error while you were writing about another.

### Fixed

- **Delete Selected on Browse says what really happened.** It reported every
  item as moved to Trash even when your session had ended, Shelf refused the
  request or the connection dropped. It now counts only the items that moved,
  says why it stopped, and keeps the rest selected so you can try again.
  Wait for one bulk action to finish before you start another: a second press
  is ignored until the first has its answer.
- **A late answer no longer disturbs another draft on Home.** If you closed the
  **Update** dialog before Shelf answered and opened it again, the old answer
  could show its error in another book's draft. If you reopened the same book,
  it could close the dialog and lose what you had typed.

## [0.131.1] - 2026-12-15

If you catalogue printed books after connecting Audiobookshelf, some scans went
to the wrong record. Shelf Fill could put your ebook on the shelf and never add
the printed book you were holding. This release makes a scan mean the object in
your hand.

### Fixed

- **Shelf Fill no longer shelves an ebook in place of the printed book.** A
  printed book and its ebook can share one ISBN. If Audiobookshelf had already
  synced the ebook or audiobook, a scan could give that record a location and a
  copy, and add no book. Shelf Fill now places the printed edition, and adds it
  if only the digital one is catalogued. Choose **eBook** or **Audiobook** to
  place that record instead. Lend, Return, Move, Inventory, Lookup and Quick
  Rate also use the printed edition when both exist. Records that an earlier
  scan shelved are not changed.
- **An ISBN-10 that ends in X is added as a book.** It was filed as a DVD. An
  ISBN-10 with a wrong check digit is now refused when you add it.

## [0.131.0] - 2026-12-15

**Find cover** was little use on a music item. It searched book catalogues for
the album's title, so it offered unrelated book covers, even when Shelf already
knew the exact pressing. Now it shows the artwork for that pressing. This
release is the work of @sudo-rpaisley.

### Added

- **Choose artwork for a music release.** On a music item, **Find cover** shows
  the front, back, disc and other images that the Cover Art Archive holds for
  the exact MusicBrainz release saved on the item. Pick one to replace the
  cover. An item still has one cover: the other images are not stored. A box
  set can have dozens of images, and they load about one a second, so a pick
  made while they load can take several seconds. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#301](https://github.com/dgahagan/shelf/pull/301).

### Changed

- **Find cover no longer searches book catalogues for music.** If the item has
  no saved release, the release has no artwork, or the archive cannot be
  reached, Shelf says which. It does not search by title instead, because a
  title cannot tell two pressings apart. You can still paste an image URL or
  upload a file, and you can match the item to its release first. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#301](https://github.com/dgahagan/shelf/pull/301).

## [0.130.0] - 2026-12-15

Two features from @sudo-rpaisley. A music item you entered by hand could not be
tied to its exact MusicBrainz release without adding the album a second time.
Now you can match the item you already have, and choose which of its fields
MusicBrainz may replace. Browse's grid also gets a cover-size slider, so you can
see more of your shelf at once, or less in more detail.

### Added

- **Match a music item to a MusicBrainz release.** Editors can search
  MusicBrainz from an existing music item, review one pressing with its track
  list, then choose which catalogue fields to replace: title, artist, label and
  year. Nothing changes until Save. The item keeps its copies, locations, notes,
  lists, artwork and Discogs choice. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#300](https://github.com/dgahagan/shelf/pull/300).
- **Browse grid cover size.** A 50–200% slider changes grid density, with 100%
  keeping the current layout. The browser remembers each account and URL mount
  separately; if storage is unavailable, the slider still works on that page.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#261](https://github.com/dgahagan/shelf/pull/261).

### Changed

- **Refresh no longer changes a music item's own fields.** **Refresh metadata**
  now replaces only the MusicBrainz release details and track list. It used to
  overwrite the item's title, artist, label and year as well, which would undo
  any field you chose to keep when matching. To take MusicBrainz's value for one
  of those fields, edit the item.

### Fixed

- **A release with an incomplete track list says so.** Matching a release where
  MusicBrainz is missing a disc's tracks now explains that, instead of reporting
  invalid release details.
- **A music search with a quote in the title works.** A title such as
  `"Heroes"` used to find nothing.
- **Long translated language names fit the bulk selector.** Browse leaves room
  for the selected language and dropdown arrow on narrow screens. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#261](https://github.com/dgahagan/shelf/pull/261).

## [0.129.0] - 2026-12-15

Shelf itself takes no money, and its README asks anyone who wants to give
something back to donate to the Internet Archive. Buy links could only carry
your own Bookshop.org and Amazon affiliate tags, so a purchase made through
Shelf could not support the Archive. This release adds an Open Library buy
link. It carries no tag, and when you buy from Open Library's page, any
commission goes to the Internet Archive.

### Added

- **An Open Library buy link.** Tick **Open Library (supports the Internet
  Archive)** under Settings → Library → Buy links. Wishlisted books and the
  missing volumes of a series then show an Open Library link first, before
  Bookshop.org and Amazon. It opens an Open Library search for the book: by ISBN
  when the book has one, otherwise by title and authors. You buy from the book
  page's **Buy** section. The option is off by default, and you can use it with
  no affiliate tag at all.
- **The link is a search, not the edition page.** Open Library does not hold
  every edition, and its page for an ISBN it lacks is a "not found" page. A
  search tells you plainly when there is no match.

### Changed

- **The line under buy links says which kind they are.** The sentence about
  affiliate links that carry your own tags now shows only beside a Bookshop.org
  or Amazon link. An Open Library link has its own sentence: "Open Library
  links support the Internet Archive." The Settings card explains that Shelf
  still earns nothing, and that the Internet Archive, not Shelf, may earn a
  commission.

## [0.128.6] - 2026-12-14

If you had ever opened **Store**, the first page you opened after an upgrade
could look wrong. Your browser kept the previous version's stylesheet and two
scripts for Store's offline mode, and gave them to the new page as well, so a
page could use a layout or a scanner script from the old version. Loading the
page again fixed it. This release fixes it for the first load too.

### Fixed

- **The first page after an upgrade uses the new version's files.** Pages other
  than Store now load the stylesheet and the shared scripts from an address that
  the offline cache does not keep, so they always come from Shelf itself. Store
  still works offline. Store's own first load after an upgrade can still use the
  previous version's files once, because its offline copy must stay complete.

## [0.128.5] - 2026-12-14

If you connected a different Hardcover account while an import or a sync was
still running, Shelf could save the old account's reading status and ratings as
yours. This release stops that, and fixes five smaller faults in Browse, the
Home page, Cover Review and first-time setup.

### Changed

- **A Hardcover import stops when the account changes.** If Shelf starts to use
  a different Hardcover account during an import, the import ends with a message
  that asks you to start it again. Books already imported are kept. A scheduled
  sync stops in the same way, and runs again a few minutes later with the new
  account.

### Fixed

- **The language filter finds every book it counts.** A book whose language code
  had a stray tab, line break or prefix was counted in the **Language** menu, but
  did not show when you picked that language.
- **Browse's count matches the books on the page.** If a book was added or
  changed while the page loaded, the number and the list could disagree.
- **Keyboard focus stays in the Update dialog on Home.** When an update was
  refused, focus was lost. It now goes to the progress field if you typed
  nothing, or to **Save** if you did.
- **Cover Review says how long to wait.** When you go too fast, the notice now
  says to wait up to a minute. Before, it said a few seconds, which was too
  short.
- **First-time setup keeps what you typed.** If setup refuses the form, your
  username and display name stay. You type only the passwords again.

## [0.128.4] - 2026-12-14

Searching Browse for `C++`, `C#` or anything with an `&` found the right books
at first, and then scrolling stopped early or brought in books that did not
match. This release fixes that and six smaller faults in notices, the
Audiobookshelf card and keyboard use.

### Changed

- **The Audiobookshelf card shows errors.** When a sync could not read a library,
  or refused an item, the card now shows **Errors** with a count, and a line
  that says where to look. Before, it looked the same as a clean sync.
- **A notice shortens a title over 80 characters.** A very long title made the
  notice after a scan taller than a phone screen, so you could not read what
  happened. The scan card still shows the whole title.

### Fixed

- **Browse keeps your search as you scroll.** A search or a filter that holds
  `+`, `#`, `&` or `%` now stays the same on every page of results.
- **A repeated failure is shown again.** If a save failed, and failed again
  while the first notice was still up, the notice could stay dimmed behind a
  dialog and then go. It now moves to the front and stays for its full 3
  seconds.
- **Keyboard focus returns to the button when a request fails.** You can press
  Enter again at once, without tabbing back to it. On **Scan** and **Shelf
  Fill**, focus still goes to the barcode field.
- **The keyboard shortcut tip is not lost.** If you left Browse before the tip
  showed, it never came back. It now waits for your next visit.
- **A wrap-up address with a stray line break no longer gives an error page.**
  It shows the current month, as other invalid addresses do.

## [0.128.3] - 2026-12-14

Going back to an older Shelf after an upgrade was never supported, but nothing
stopped you. The older version opened the newer database and wrote to it. From
this release, Shelf refuses a database that a newer version has upgraded, and
tells you what to do.

### Changed

- **Shelf does not start on a database from a newer version.** It changes
  nothing in the database. The last lines of the container log name both
  database versions and the two ways out: run the newer version again, or
  restore a backup made before the upgrade. Earlier versions do not have this
  check, so an image older than 0.128.3 can still open a newer database.
- **Restore refuses a backup from a newer version.** Your current library stays
  as it is and you stay signed in. Update Shelf, then restore the backup.
- **A warning about an invalid `SHELF_SESSION_DAYS` is now only in the container
  log.** It no longer shows on the **Logs** page.

### Fixed

- **A backup with a damaged version table is refused before the restore
  starts.** It used to replace your library first and fail after that.

There is no setting to open a newer database anyway. See
[Rolling back](docs/upgrading-and-backups.md#rolling-back).

## [0.128.2] - 2026-12-13

A notice that came up while a dialog was open was dimmed behind it. If a save
in Home's **Update progress** got no reply, the warning was easy to miss, and
saving again could add the same entry twice. Notices now show on top.

### Changed

- **A notice no longer blocks what is under it.** It is only text, so clicks and
  taps go through it. On Browse, notices also sit above the **Add** button and
  do not cover it.
- **Browse no longer says "Press ? for keyboard shortcuts" on a phone.** The tip
  shows once on a device with a mouse or trackpad.

### Fixed

- **A notice shows at full brightness over an open dialog.** This covers **Update
  progress**, **Go to page**, the keyboard shortcuts and the help panels in
  Settings. What you typed stays in the form.
- **A long title with no spaces wraps in a notice.** On a phone it ran off the
  left edge.

If you have opened **Store** in a browser, notices in that browser can show at
the top left, and block clicks there, for the first page or two after this
upgrade. Load the page again to clear it.

## [0.128.1] - 2026-12-13

A scheduled Audiobookshelf sync that could not read any library could still
count as done. Shelf then waited a full day or week before it looked again.
Now such a sync counts as failed, and Shelf tries again by itself.

### Changed

- **A scheduled Audiobookshelf sync that keeps failing waits longer between
  tries.** The first retry comes after about five minutes. After that, Shelf
  waits 15 minutes, then 30, then an hour. It used to try every five minutes for
  as long as the server was down. **Sync Now** never waits, and restarting
  Shelf clears the wait.

### Fixed

- **An Audiobookshelf sync that could read no library is reported as failed.**
  **Sync Now** showed "0 added" in green. It now shows an error, and a
  scheduled sync tries again instead of waiting for the next day or week.
- **One bad Audiobookshelf library no longer stops the others.** A dropped
  connection or an unreadable answer from one library ended the whole sync.
  The other libraries now sync, and the log names the library that failed and
  why. The summary on the card does not mention it.
- **Shelf finishes its background jobs before it stops.** They were told to
  stop but not waited for, so a restart could cut one off part-way. A job that
  had failed earlier is now named in the log.

## [0.128.0] - 2026-12-13

Adding a book from Browse meant finding the Add page in the menu first. Browse
now has an **Add** button. This release also clears up a set of small faults:
a wrap-up menu full of empty months, one language listed twice, and two ways
that a CSV import could go wrong.

### Added

- **An Add button on Browse.** It floats in the corner of the page and opens
  Add Items. People who can only view the library do not see it, and it goes
  away while you select items ([#212](https://github.com/dgahagan/shelf/issues/212)).
  Contributed by [@notAnElephant](https://github.com/notAnElephant) in
  [#298](https://github.com/dgahagan/shelf/pull/298).

### Changed

- **The wrap-up's Period menu lists only months and years that hold
  something.** It used to list every month back to the first one. One mistyped
  date, such as the year 0999, made that thousands of entries. The current month
  and year are always there.
- **A language appears once in the Browse filter.** A book stored with an older
  three-letter code, such as `gle` for Irish, was a second entry beside Irish.
  Both are now one entry that finds every such book. Edit shows the name
  as well, and saving does not change the stored code. The `language` filter
  of the API finds the other spellings of a language too. If a browser tab
  remembers a filter on an old code, it forgets that filter once.
- **A full date in the year column of Shelf's own CSV gives its year.** A cell
  such as `2013-07-08` was reported as not a number. In Update mode, an item
  that already has a full date in that year keeps it.

### Fixed

- **A CSV that cannot be read now says so.** A quotation mark that is never
  closed could make the whole import fail with no reason. Shelf now tells you
  the usual cause, and imports nothing from that file.

## [0.127.4] - 2026-12-13

A chart of books could show fractions on its axis: 2.50 and 7.50 books. And on
a chart of twelve months, only the tallest and the last month showed their
number, so on a phone you could not read the others.

### Changed

- **Every column shows its number on a short chart.** On Stats and in the
  wrap-up of a year, a chart with up to twelve columns now has a number above
  each one that is not zero. A longer chart, such as many years of reading,
  still labels only the tallest and the last, so the numbers do not collide.

### Fixed

- **Charts that count things use whole numbers on the axis.** When the highest
  value was 9 or 10, the axis read 0, 2.50, 5, 7.50, 10. It now reads 0, 5, 10.
  This covers books read per year and per month, your ratings, collection
  growth and the wrap-up's month chart. The value-over-time chart counts money
  and keeps its fractions.

## [0.127.3] - 2026-12-12

In Simplified Chinese, a phrase with a count that had no translation yet showed
the English singular for every number: "412 page", "3 entry". Now it shows
correct English until a translator fills it in.

### Fixed

- **An untranslated phrase with a count reads as correct English.** Shelf used
  the English singular for every number when a language has only one plural
  form, as Simplified Chinese does. It now uses the English singular for one and
  the plural for any other number. German and Italian already read correctly
  and are unchanged. Once a translator adds the phrase, the translation shows.

## [0.127.2] - 2026-12-12

When the connection dropped after Shelf had saved a change, the page stayed as
it was and said nothing. You could not tell whether the change was saved, so you
pressed again. For most buttons that is harmless. On **Up Next**, a second
**Move up** or **Move down** moved the book two places.

### Changed

- **A Move up or Move down from an out-of-date list does nothing.** Each press
  now also sends the place the book had when the list was drawn. If the book
  has moved since then (in another tab, or by a press whose reply never
  arrived), Shelf changes nothing and shows the list as it is now. Press again
  from the fresh list to move it. **To top** works as before.

### Fixed

- **Shelf now says so when a change gets no reply.** If the connection drops
  while you save, move or delete something, an error message asks you to
  reload and check whether the change was saved. A burst of lost requests shows
  one message. A lost search, or a list that is refreshing itself, shows
  nothing, because nothing was changed. Shelf does not retry the change for
  you.

## [0.127.1] - 2026-12-12

A CSV import could fail on one row and still change your library. The row was
reported as an error, but a book it had already taken out of Trash stayed
restored, and a location it had already made stayed behind. A corrected copy
of that row later in the same file was then skipped as a duplicate. Update
mode also erased a stored page count or year when the file held text such as
`unknown` or `c. 2023`. This release makes each row all or nothing, and keeps
the values you already have.

### Changed

- **A row that fails leaves nothing behind.** It restores nothing from Trash,
  adds no tag or copy, and creates no location. The summary counts it once, as
  an error, and the rest of the file still imports. A corrected copy of the
  row later in the same file now imports.
- **A page count or year Shelf cannot read is listed, not erased.** Text such
  as `unknown` or `c. 2023` in a generic or Goodreads file is shown under
  **Not imported** as *not a number Shelf can read*. The row still imports, and
  Update keeps the value already stored. A blank cell or `0` means no opinion
  and is not listed. LibraryThing and Libib files still read `c. 2023` as 2023,
  and now also read full-width digits.

### Fixed

- **Locations whose names differ by more than A–Z case stay apart.** A file
  naming both `Straße` and `Strasse` could put the second book on the first
  shelf. Matching still ignores the case of the letters A–Z, so `Office` and
  `office` are one location.

A year stored as a full date (some audiobooks hold one) is kept, but
re-importing Shelf's own export lists it under **Not imported** for now.

## [0.127.0] - 2026-12-11

A book's Language could only be one of 16 languages. That was the same short
list Settings uses for its search language. A library of Catalan, Irish or
Occitan books had to use tags instead. A Chinese book could not say whether
it was printed in Traditional or Simplified characters, and the Browse filter
could not tell them apart. Thanks to [@wesnic1998](https://github.com/wesnic1998)
([#291](https://github.com/dgahagan/shelf/issues/291)) and
[@undecV](https://github.com/undecV)
([#169](https://github.com/dgahagan/shelf/issues/169)) for asking.

### Added

- **61 languages for a book**, on its edit page, on manual add and in
  Browse's **Set language**. The new ones include Catalan, Irish, Occitan,
  Basque, Galician, Welsh, Finnish, Greek, Arabic, Hebrew, Hindi, Turkish,
  Ukrainian and Vietnamese.
- **Chinese (Traditional) and Chinese (Simplified)** are two separate choices.
  Plain **Chinese** stays, for a book whose script is not recorded. The Browse
  filter lists all three separately.
- **Language names in your own language.** The list is sorted by name in the
  language Shelf is shown in. The German, Italian and Chinese names come from
  the Unicode locale data, and a translator's own choice always wins.

### Changed

- **The item page and the list view show a book's language by name**, in your
  language, where they showed English or a raw code before.
- **A CSV import keeps a book's script.** `zh-Hant`, `zh-hant` or
  `Chinese (Traditional)` import as Traditional Chinese, so an export and
  re-import loses nothing. An English name from the list imports too.
- **Irish and Occitan records from national libraries** are stored as `ga`
  and `oc`, like every other language.

The search language in Settings keeps its own list of 16, so title searches
work as before. Nothing in your library is rewritten. A book already marked
Chinese stays plain Chinese until you choose its script.

## [0.126.0] - 2026-12-11

Hardcover sync used to go one way for most of what you record. A status went
out, but your rating never did, and the dates you read a book stayed in Shelf.
Coming the other way, only the status and rating came in, so a reading history
kept on Hardcover never reached Shelf. Now ratings and finish dates go out,
and Hardcover's reads come in.

### Added

- **Your rating goes to Hardcover.** A status button, the stars, Quick Rate, a
  saved **Edit**, **Push to Hardcover** and **Export to Hardcover** all send it.
  A book you have not rated in Shelf sends no rating, so it keeps the one you
  gave it on Hardcover. Clearing a rating in Shelf sends the clear.
- **Your finish date goes to Hardcover.** When you finish a book, Shelf puts
  the date on its read on Hardcover: the read it is already linked to,
  otherwise Hardcover's latest read, otherwise a new one. Only a full day is
  sent. The export sends ratings and statuses but no dates, because it would
  cost one request per book against Hardcover's daily limit.
- **Hardcover's reads come into your history.** The sync and **Import
  library** bring each linked book's reads in with their dates. A read
  Hardcover dates only to a month or a year keeps just that, and it counts in
  that month or year in your stats.

### Changed

- **When Shelf and Hardcover disagree, coming in fills gaps and going out
  sends Shelf's value.** A date or rating you set in Shelf is never
  overwritten by a sync. A book rated in both places takes Shelf's rating at
  its next push.
- **Import library needs at least one status ticked.** With every box
  cleared, the button is off and the card says so. Before, an empty selection
  imported your whole library.
- **The Edit form refuses a finish date before the start date**, as the read
  editor already did.

### Fixed

- **Push to Hardcover says when Hardcover refused the finish date** instead
  of reporting success. Push again to retry.
- **Changing the stars while a push is still going sends the newer rating
  last.**
- **Import writes no reading history to an item that is no longer a book.**

Switching to another Hardcover account forgets the links to the old
account's reads, and keeps your reads in Shelf.

## [0.125.0] - 2026-12-11

Shelf's wrap-ups are older than ratings, re-reads, stopped reads, the journal
and the reading goal. If you used all of them this year, your wrap-up showed
none of them. It now takes a closer look at your own reading, and it keeps that
part out of the image you share.

### Added

- **A closer look, in your wrap-up of a month or a year.** It shows how many
  finishes were of something you had finished before, how many reads you
  stopped, your top rated, your longest and shortest book, and your journal:
  the number of entries and your two newest quotes. A whole year also shows
  your reading goal and a chart of books per month. Each line is there only
  when it has something to say, so a period with none of these looks as it did.
- **Only you see it, and it is never in the image.** The image is made to be
  sent to other people, so your ratings, stopped reads and quotes stay on the
  page. The image itself has not changed.

### Changed

- **The wrap-up's Period menu goes back further.** It now also reaches the year
  of your oldest stopped read and, with the Reading journal on, of your oldest
  journal entry.

### Fixed

- **An imported date that names no year no longer hides older years** from the
  Period menu.
- **Long titles under the wrap-up's covers stop at two lines**, as they were
  meant to.

A stopped read counts on the day you stopped. One with no stop date is not
counted until you add the date in the item's history.

## [0.124.0] - 2026-12-11

Want to read is a pile. It says what interests you, but not which book you
mean to pick up next. Home's **Up next** strip did not help: it showed
whatever you had added to the library last. You can now keep a short list of
your own, in the order you choose, and that list is what **Up next** means.

### Added

- **An Up Next list, in your own order.** Open an item and press **Add to Up
  Next**. It goes to the end of your list. The list opens from **Arrange** on
  Home, or from the item's own page. There, **Move up**, **Move down**, **To
  top** and **Remove** work by mouse, touch and keyboard. It takes anything
  that has a status: books, audiobooks, ebooks, comics, manga, films and
  games. The list holds 20 items, so that it stays a short one.
- **The list looks after itself.** When you start, finish or stop an item, it
  leaves your list, however the status changed: on its page, in a bulk edit,
  by an import or by a Hardcover sync. Pausing it or marking it Want to read
  leaves it in. Adding an item never changes its status, so you can queue a
  book you have already read for a re-read.
- **It is yours alone.** Nobody else in the library sees your list, and
  viewers can keep one too. If you belong to more than one library, you have
  one list in each.

### Changed

- **Home's old Up next strip is now called Want to read, watch or play.** It
  still shows the items you marked, newest first, and leaves out the ones that
  **Up next** is showing. **Up next** stays hidden until you add something to
  your list.

### Fixed

- **A very long title no longer runs off the side of its item page** on a
  narrow screen.

## [0.123.0] - 2026-12-11

You can now set a goal for how many books you want to finish this year, and
watch the count on Stats and Home. Building it showed a problem in the counts
themselves. Stats looked only at an item's current status, so pressing **Read
again** took a book you had already finished this year off the total, and a
re-read never counted as a second finish. Stats, the wrap-ups and the goal now
all count finished reads.

### Added

- **A yearly reading goal.** Type a number on the new **Reading goal** card on
  Stats and press **Set goal**. The card shows your progress, such as *14 of 30
  books in 2026*, with a bar, and says *Goal reached* when you get there.
  Change or clear it at any time. Books, audiobooks, ebooks, comics and manga
  count; films, games, albums and magazines do not. The goal is yours alone,
  and viewers can set one too. Each library has its own, because Stats counts
  one library at a time. A new year starts with no goal.
- **Your goal on Home.** Once you set a goal, Home shows a slim row with the
  same progress, linked to Stats. With no goal, or with Statistics turned off,
  the row is not there.

### Changed

- **Finished counts may go up.** **Finished in**, **Books read per year**,
  **Books read per month** and the wrap-ups now count every finished read that
  has an end date. A book finished twice counts twice. **Read again** no longer
  lowers the count. A book you finished and later set to Want to read or Did
  not finish still counts, because the finished read is still in its history.
  If a number looks too high, open the item's history and delete the read that
  did not happen. Nothing stored has changed.
- **A wrap-up shows each cover once, however often you finished it.** So there
  can be fewer covers than finishes. The top author needs two different items:
  one book read twice is not enough.

### Fixed

- **A wrap-up no longer opens on an empty month because of an incomplete
  date.** A finish dated with only a year, or with a month that does not exist,
  could hide your newest real month. The finish still counts in its year.
- **The numbers on a Stats page or a wrap-up always agree.** A book finished
  while the page was loading could show in one number and not in another.

## [0.122.1] - 2026-12-11

Scanning something you already have showed the same card whether you owned it
or only had it on your wishlist. It offered **+ Another copy** either way, and
that button added a copy of a book you did not own. This release makes that
card say what you actually have. It also fixes two smaller scan and Cover
Review problems, and one kind of empty cover.

### Changed

- **Scanning a duplicate shows what you have.** An item you own shows
  *Already in collection* and **+ Another copy**, as before. An item on your
  wishlist shows *On your wishlist* and no copy button. An item in your
  collection that is not marked owned shows *In your collection, not marked
  owned*. The copy button no longer appears for an item you do not own, and
  Shelf refuses the copy if it is sent anyway: mark the item owned first. This
  holds for every way of adding: barcode scan, manual add and the
  game, book and DVD search.

### Fixed

- **"Save anyway" on Shelf Fill files the item on the shelf you are filling.**
  When a scan was not found, **Save anyway** dropped the shelf, so the item
  landed with no location. On the Scan page it now also keeps the default tags
  and reading status you chose.
- **Cover Review moves on when someone else fixed the cover.** If choosing,
  uploading or fetching a cover failed while another person had already given
  that item a cover, the queue stayed on the finished item. It now moves to
  the next one, and still shows the error. If nobody else changed it, the
  same item stays with your search kept, as before. An item deleted meanwhile
  now says *Item not found* instead of jumping to an item you already skipped.
- **An empty cover is stored as no cover.** A cover path saved as blank text
  counted as a cover, so the item showed a broken image and never reached
  Cover Review. A blank is now saved as no cover. Items saved blank before this
  release are not changed.

## [0.122.0] - 2026-12-10

Shelf limits how fast one device can send requests, so a runaway script cannot
swamp it. Three things about those limits got in the way of normal use. A fast
scanning session, or a fast pass through Cover Review, could use up the
allowance and get turned away. Most screens showed nothing at all when that
happened, so a click simply did nothing. And the few messages that did show
were plain English text, however the app was set to speak. This release fixes
all three. The limits themselves are unchanged.

### Changed

- **Scanning, Shelf Fill and Cover Review's Skip no longer use up your request
  allowance.** The audit summary that refreshes after every scan, the Shelf
  Fill summary that refreshes after every placement, and Cover Review's
  **Skip** each have an allowance of their own. A scan every second or two now
  stays well within the limit, and skipping through a long cover queue no
  longer blocks the next cover you choose. Each still has a limit; nothing
  became unlimited.
- **A throttled click now tells you, in your language, how long to wait.**
  Anywhere in the app, a request turned away for going too fast shows
  *Too many requests — try again in N s*, translated into the language you
  chose in your settings. Before, most buttons simply did nothing.
- **A file that is too big says what the limit is.** The message now reads
  *That is larger than the 10 MB limit* (or the limit for that upload), in
  your language, instead of an English "Request body too large".
- **Too many sign-in attempts give you the sign-in page back.** After ten
  tries in a minute, the sign-in, first-run setup and invite pages show
  *Too many attempts — try again in N s* on the form, instead of a bare text
  page. Correct details do not sign you in until the wait is over.
- **Cover Review's "slow down" notice stays up until the wait is over.** It
  used to disappear after the next successful click, even while covers still
  could not be saved.

### Fixed

- **Every "too many requests" answer now says when to retry.** It carries a
  standard `Retry-After` header in seconds, which scripts and API clients
  using `/api/v1` can wait on.

## [0.121.0] - 2026-12-10

A new library comes with one owner invite link, and Shelf shows it once. If
that link was lost, or expired before anyone used it, the library could never
be reached: only an owner can invite people, and it had none. Nothing could
remove it either. A server admin can now issue a new owner link for a library
with no owner, and delete a library that nobody has joined. Thanks to
[@wesnic1998](https://github.com/wesnic1998) for reporting it in
[#292](https://github.com/dgahagan/shelf/issues/292).

### Added

- **New owner link.** In Settings → Users → Libraries, a library with no
  owner has a **New owner link** button. Shelf shows the new link once, the
  same way as at creation, and the old link stops working at that moment. The
  button goes once someone accepts the link. Member and viewer invites are
  left alone.
- **Delete an empty library.** A library with no members and no items has a
  **Delete** button. Items in the library's Trash count, so empty its Trash
  first. Shelf asks you to confirm, and a delete cannot be undone: the
  library's locations, tags, borrowers, share links and unused invites go
  with it.

### Changed

- **The first library can never be deleted.** Shelf keeps it as the default
  home for new data, and it is where Audiobookshelf syncs a library you have
  not pointed elsewhere.
- **An Audiobookshelf library aimed at a deleted library stops syncing, and
  shows its target picker again** in Settings → Integrations, even when only
  one library is left, so you can point it somewhere else. An unsaved choice
  in that picker now survives adding or deleting a library on the same
  Settings page.
- **The owner link panel names its library** (*Owner invite link for
  Cabin…*), so a link made by **New owner link** is not mistaken for another.

## [0.120.1] - 2026-12-10

A maintenance release with no change to how Shelf works for you. Shelf's own
browser test suite failed now and then on a test that had nothing wrong with
it. This release finds the cause and fixes it, and it makes the suite report
the next such failure clearly instead of guessing.

### Fixed

- **The browser tests no longer reach out to cover sites.** A manual add with
  a barcode looked up its cover on Open Library and Amazon even in the test
  setup, which switches cover look-ups off everywhere else. That call was slow
  late in a long run, and the test timed out. Manual add now respects the
  switch, as CSV import and photo intake already did. With the switch off, as
  in every normal install, manual add fetches covers as before.
- **A network change on the test machine no longer fails the run.** When the
  test browser loses one of a page's own files because the host's network
  changed, the page is loaded once more and the run says so. A page that has
  already sent data is never loaded again. A failed test now lists each page's
  requests and the responses they got.

## [0.120.0] - 2026-12-10

Shelf kept when you read a book, but not what reading it was like: how far you
had got, what you thought along the way, the line you wanted to keep. The
reading journal holds dated entries on each read: your progress, a note or a
quote. They show on the item page, on a new **Journal** page across
everything you are reading, and behind an **Update** button on Home. Your
entries are yours alone. This release also carries a Chinese (Simplified)
translation update from [@litong5969](https://github.com/litong5969).

### Added

- **A journal on every read.** The item page has a **Journal** section under
  the status. An entry is a date, optional progress and optional text. The
  date is today unless you backdate it. Progress is in pages when the item has
  a page count, minutes when it has a duration, or percent. The text is a note
  or a quote, and a quote can carry where it came from. Entries are grouped by
  read, newest first, and you can edit or delete each one.
- **Progress shows as a fraction and a percent**: *p. 120 of 340 · 35%*.
  Progress never changes your status. Entering the last page does not mark
  the book read; press **Read** for that.
- **The Journal page** (`/journal`) lists your entries across every item,
  newest first, 30 to a page, with **All**, **Notes** and **Quotes**
  filters. It is in the Explore menu.
- **Home's In progress strip shows your latest progress** under each card,
  and an **Update** button opens a short form to add an entry without
  leaving Home.
- **The portable archive carries your entries** inside their reads. An
  older Shelf ignores them when it imports, and an archive from an older
  Shelf imports here with none.
- **Chinese (Simplified): the reading-history strings from 0.119.0 are
  translated.** Contributed by [@litong5969](https://github.com/litong5969)
  in [#294](https://github.com/dgahagan/shelf/pull/294).

### Changed

- **A read that has journal entries is never deleted for you.** Setting an
  item back to Want to read or clearing its status used to delete a read in
  progress. Now, when that read has entries, Shelf closes it as did not
  finish and keeps them. This holds for the buttons, Edit, bulk edit, a
  Hardcover sync, merging two records and an archive import. A read with no
  entries behaves as before.
- **Deleting a read names its entries.** The confirmation asks *Delete this
  read and its 2 journal entries?* If entries were added in another tab since
  the page loaded, Shelf deletes nothing and asks again with the new count.
- **Merging two records moves the duplicate's entries** onto the kept
  record's read.
- **The first start after upgrading adds the journal's table, empty.** Reading
  journal is a Standard feature. On an install where Statistics is off, it
  starts off too, so a Minimal install gains no new tab. See
  [Upgrading](docs/upgrading-and-backups.md).

Entries are private. Another member of your library, a share link and API v1
never show them. An admin can see them only in a database backup. Turning the
feature off hides the journal everywhere and keeps every entry; turning it on
again brings them back.

## [0.119.0] - 2026-12-09

Shelf kept one reading status per item. When you finished a book a second
time, the new dates replaced the first read's, and the history Shelf did
keep was a log you could not see or change. Each time you read an item is
now a read of its own. The item page lists every read with its dates, and
you can add, correct and delete them. This release also carries two
live-scope fixes from [@sudo-rpaisley](https://github.com/sudo-rpaisley)
and a Chinese (Simplified) translation update from
[@litong5969](https://github.com/litong5969).

### Added

- **Every read is kept.** On a finished item, the in-progress button reads
  **Read again** (Watch again, Play again). It starts a new read with today
  as its start, and the earlier read keeps its own dates.
- **The item page shows your reading history.** Under the status, a heading
  counts your finished reads and the years you finished them (*Read 2
  times · 2019, 2024*). Open it to see every read, newest first, including
  reads you did not finish. Each member of a library sees only their own
  reads.
- **You can correct the history.** Edit a read's start and end dates,
  delete a read, or add a past read with **Add a past read**. A past read
  needs an end date, and it is always a finished one. The form is there
  even on an item with no reads yet.
- **Did not finish records the day you stopped** on that read, in the
  history. It is not a finish date, so the dates under the status do not
  change, and the history does not count it as a finished read.
- **The portable archive carries reads.** An export includes every read. An
  archive made by an earlier Shelf still imports, and its reading-log
  entries become finished reads.

### Changed

- **The first start after upgrading moves your reading log into reads.**
  Each logged entry becomes a finished read, kept by the person who logged
  it. An item with a status but no logged entry gets one read from its
  status and dates. Entries that name no person are not carried. See
  [Upgrading](docs/upgrading-and-backups.md).
- **The status you set wins over the history.** If you finish a read with
  an end date earlier than another read's, the status keeps the dates you
  gave, and later edits to those dates change that read, not the newer one.
  When you edit or delete a read in the history, the status follows the
  latest read: deleting a re-read brings back the earlier read's dates, and
  deleting the only read clears the status.
- **Pressing a lit status button changes nothing.** Pressing **Read** on a
  book you have read keeps its dates, and so does a Quick Rate rescan of a
  finished item. An earlier Shelf restamped them.
- **Merging two records keeps both records' reads** for every member, on
  the record that is kept.

### Fixed

- **Related media stays within the items you can see.** A trashed item, an
  item in another library or a private item hidden from you can no longer
  connect two items through the related group. The links are kept, so
  restoring a trashed item restores its connections. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#289](https://github.com/dgahagan/shelf/pull/289)
- **Choosing a cover checks the item first.** A missing, trashed or
  out-of-library item is refused before any cover is downloaded or
  replaced. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#289](https://github.com/dgahagan/shelf/pull/289)
- **Chinese (Simplified) covers the strings added since 0.99.0.**
  Contributed by [@litong5969](https://github.com/litong5969) in
  [#293](https://github.com/dgahagan/shelf/pull/293)

## [0.118.0] - 2026-12-08

Shelf looked up every DVD and Blu-ray as a film. A box set of one TV
season either matched a film with the same name or matched nothing, and
title search could not find a TV series at all. This release adds TMDb's
TV series and seasons to scanning and title search. It also stops Shelf
from filing details from a TMDb answer that describes a different title.

### Added

- **A box whose barcode title names a season is filed as that TV
  season.** Shelf reads a marker at the end of the title (`Season 1`,
  `Season Two`, `Complete Second Season`, `Series 3`) and looks up the
  series on TMDb. It files *Series — Season N* with the season's year,
  synopsis, poster, the series' creators and, when TMDb lists every
  episode's runtime, the season's running time. A box titled *The Complete
  Series* files the whole series as *Name (TV series)*. Requested by
  [@g4g4](https://github.com/g4g4) in
  [#276](https://github.com/dgahagan/shelf/issues/276).
- **Title search lists TV series beside films.** On the Scan page the
  DVD/Blu-ray results come in two groups, **Films** and **TV series**. Each
  series has a **Seasons** button that lists its seasons, each with its own
  **Add**, and a last row that adds the whole series.
- **The "Which title is it?" card offers TV series and seasons.** When
  Shelf cannot settle a disc on one title, the card now lists the matching
  seasons and series as well as films. Each row says whether it is a
  **Film**, a **TV series** or a **Season**. Shelf Fill offers the same
  choices.

### Changed

- **A film is never filed for a box whose title names a season.** A
  season's title often matches a compilation film, so those films are
  offered on the card instead. A marker must end the title, so *Season of
  the Witch* is still a film.
- **A disc whose title names no season still files as a film when one film
  matches.** Shelf searches TV series for such a title only when no film
  matches or it has to ask which one. It then adds the series to the card,
  but never files one by itself: a film and a series often share a name.

### Fixed

- **Shelf no longer files details from a TMDb answer about a different
  title.** Before, an answer with no usable fields counted as found, so an
  item could get an empty or wrong record. Shelf now checks that the film,
  series or season TMDb returned is the one it asked for. If it is not,
  Shelf ignores that answer, as it does when TMDb does not answer: a film
  keeps what the search found, without its director and running time.
  ([#279](https://github.com/dgahagan/shelf/issues/279))

## [0.117.0] - 2026-12-07

Shelf pushes your reading status to Hardcover, but it did not know which
Hardcover account its links belonged to. If you saved a token for a
different account, Shelf kept pushing to the old account's entries. A
failed read of your Hardcover library also looked like an empty one, so a
sync could report success when nothing was read. This release ties your
links to one Hardcover account and tells a failure from an empty library.

### Added

- **You can switch Hardcover accounts.** Save another account's token on your
  Account page. The first push, import, export or status change under the new
  account drops the links to the old account's library, in every library you
  belong to. The next push or export finds each book in the new account's
  library and links it again, so no book is added twice.

### Changed

- **A push or export links a book already in your Hardcover library instead
  of adding it again.** Before, a book with no stored link was always added,
  so a book you had added on Hardcover yourself could appear twice.
- **A portable archive no longer carries Hardcover links.** A link belongs to
  one Hardcover account, and the person importing the archive may use
  another. An import never adds a link or changes one you have, including
  from an older archive. Your next push or export links each book again.
- **A Hardcover update counts as done only when Hardcover confirms the same
  entry.** If a link points at an entry your account does not own, the push
  now reports "Failed to update book on Hardcover" instead of success.
  Shelf does not repair such a link by itself: switching to another account
  and back clears it.

### Fixed

- **A failed read of your Hardcover library is reported as a failure.** The
  import ends with an error instead of "done", and the scheduled sync does
  not record a successful sync time. A library that is really empty still
  imports as done.
- **A Hardcover import or export stops when your account is deleted while
  it runs.** The page goes to the sign-in screen instead of reporting
  success.
- **Two quick status changes reach Hardcover in the right order.** The last
  status you set is the one Hardcover keeps.
- **The Account page shows a Test or Save result only for the value you
  sent.** If you edit the Hardcover token or the notification URL while a
  Test or Save is still running, the late reply no longer shows its result
  beside the new value or clears what you typed.

## [0.116.1] - 2026-12-07

A bug-fix release. Six defects found in review are fixed. A few could show
the wrong count or the wrong list after two actions overlapped. One kept a
synopsis saved under a series name with stray spaces from being found. One
could return a server error instead of "not found". None of them lost data.

### Fixed

- **A very large id in an address answers "not found".** Removing a member,
  revoking an invite, or opening any page or API address with an id too big
  for the database used to fail with a server error. It now answers 404,
  like any other id that names nothing. An API address answers with the same
  `not_found` error the API documents.
- **Shelf Fill shows the newest count for the shelf.** When two scans
  overlapped, such as a slow camera scan and a typed one, the older reply
  could arrive last and put an out-of-date item count back on the panel. An
  older reply is now dropped. When it came from a scan, the panel fetches the
  shelf's count again, so the scan that finished last is still counted.
- **Gift ideas: Release from the "No longer on the wishlist" list puts the
  item back in the right place.** If the owner had put the item back on the
  wishlist, the released row now moves to the live list with a working
  **Claim** button. Before, it could stay in the wrong section until you
  reloaded the page.
- **The keyboard shortcut help keeps focus inside it.** Tab and Shift+Tab
  stay in the dialog while it is open. Closing it returns focus to whatever
  opened it.
- **A series synopsis saved under a name with stray spaces is kept.** Older
  versions could save series details under a name such as " Dune Saga ". A
  later edit to "Dune Saga" then wrote a second copy beside it, and either one
  could be shown. The next change you make to that series now merges the two
  into one. Values on the clean name win, and the other copy fills only what
  is empty.
- **Checking a series against Hardcover counts only books.** The check
  re-confirms that the series still holds a book before it writes its result,
  so a series of games alone no longer gets a book count.
- **A column named with an SQL keyword can no longer break the database.**
  This could not happen with Shelf's own columns. It is a safeguard for
  future changes.

## [0.116.0] - 2026-12-07

Shelf had three reading states: want to read, reading and read. A book you
set aside, or gave up on, had nowhere honest to go. Left on "reading", it sat
on Home's In progress strip for good. Marked "read", it counted as finished in
your stats and wrap-ups. Hardcover's own Paused and Did Not Finish were bent
the same way, into reading and read. This release adds both states, and keeps
both out of your finished counts.

### Added

- **Paused and Did not finish.** On an item's page, two smaller buttons,
  **Paused** and **Did not finish**, appear while the item is in progress.
  **Reading** resumes a paused book. Films say **Stopped watching** and games
  say **Dropped**. Neither state sets or clears a date, and neither counts as
  a finished read. They do not appear in "Read N times", the finished figures
  in Stats, the wrap-ups, or Home's In progress strip.
- **Set them anywhere a status is set.** The edit form, Browse's bulk
  **Set status**, the Browse **Status** filter (with counts) and the Scan
  page's default status all offer the two new states. Card and list markers
  show them: a grey dot for paused, a hollow ring for did not finish.
- **Imports carry them.** A StoryGraph `did-not-finish` row and a Libib
  `Abandoned` row now import as did not finish. Before, they had no status.
  They get no finish date: the date in the file is when you stopped.
  StoryGraph's `paused` still imports with no status, because no sample
  export has confirmed the value.

### Changed

- **Hardcover's Paused and Did Not Finish now sync exactly, both ways.**
  Before, Shelf stored Paused as reading and Did Not Finish as read. After you
  upgrade, the first Hardcover sync moves each linked book that is Paused or
  Did Not Finish there to the matching state here. Such a book leaves Home's
  In progress strip, and a did-not-finish book leaves the finished counts. A
  status you set in Shelf now reaches Hardcover as Paused or Did Not Finish.
- **The API's `reading_status` has two more values**, `paused` and `dnf`.
  Code that assumed three values should handle five.
- **The wrap-up year picker no longer offers a year with no finished reads**,
  where only an unfinished item carried a date in that year.

## [0.115.2] - 2026-12-07

A maintenance release with no change to the app or its Docker image. Two
development tools Shelf's contributors install had published security
advisories: `uv`, which builds the dependency locks, had a critical advisory
about how it trusts HTTPS certificates. Both are now updated.

### Changed

- **For contributors: the development tools are updated to fixed versions.**
  `uv` is now 0.13.13 and `filelock` is 4.3.3, with a few other test-only
  packages. Run `make setup` again to pick them up. The packages inside the
  Docker image are unchanged.

## [0.115.1] - 2026-12-07

On a computer, the `/` keyboard shortcut for "Focus search" did nothing on
Browse: it picked the copy of the search box meant for phones, which is hidden
on a wide screen. It now picks the search box you can see.

### Fixed

- **The `/` shortcut focuses the search box on desktop Browse.** It
  picked a hidden copy of the box, so pressing it seemed to do nothing. While
  the shortcut help is open, `/` now does nothing.

## [0.115.0] - 2026-12-07

A shared library has one wishlist, and before this release everyone saw the
same thing: what the household wants. Nobody could say "I'm buying that one"
without telling the person it was for. Gift mode lets an owner name the
viewers who shop for the household, such as grandparents or friends. Those
viewers can claim a wishlist item as a present they will buy. The other
gifters see the claim, and the household never does. This completes
multi-user households
([#48](https://github.com/dgahagan/shelf/issues/48)).

### Added

- **Gift ideas: viewers can claim wishlist items as presents.** On the
  **Sharing** page, an owner ticks **Can see gift ideas** for a viewer. That
  viewer gets a **Gift ideas** tab listing the library's wishlist. **Claim**
  marks an item as yours to buy, and **Release** gives it back. Other
  gifters see *Claimed by* and the claimer's name. If two gifters claim the
  same item at once, the second is told someone else got there first.
- **The household never sees a claim.** Owners, members and viewers without
  the box see no claim anywhere: not on Browse, the item page, the logs,
  exports, Store Mode or a public share link. For them **Gift ideas** is a
  page that does not exist.
- **Claims follow the item.** When the household buys a claimed item, or
  removes it from the wishlist, the claimer sees it under **No longer on the
  wishlist** and can release it. When two duplicate items are merged, the
  claim moves to the kept item.
- **Gift ideas is a feature you can turn off.** It is in the Standard
  profile and on by default, but it does nothing until an owner ticks a box.

### Changed

- **A role change clears the gift box.** Only viewers can be gifters.
  Making a gifter a member or owner clears the box, and making them a
  viewer again does not tick it back. Their claims are kept.
- **The portable archive does not carry gift claims.** The owner exports
  the archive, and an owner must never see claims. A raw database backup
  from Settings does contain them, so keep it private.

### Fixed

- **A user deleted while signed in now gets the sign-in page, not an
  error.** If an admin deleted a user while that user was saving something
  (a share link, an invite, a loan, a borrow request, an API token, account
  settings, a reading status, a CSV or archive import, or a gift claim), the
  save failed with a server error. It now answers as an expired session and
  writes nothing.

## [0.114.0] - 2026-12-06

If you belong to more than one library, the Scan page already said *Also
in* and named another of your libraries that owned the book. Store Mode, the
offline checker you take into a shop, only knew your active library, so with
no signal it could not warn you that the family already had a book. Store
Mode now carries the other libraries' owned ISBNs with it, so the note works
there too, online or offline.

### Added

- **Store Mode names your other libraries on a miss, offline too.** If you
  belong to more than one library, a **Not in library** scan of a book
  another of your libraries owns now says *Also in* and names it, online or
  offline. The scan is still queued for your wishlist: the note tells you,
  it does not decide for you. The cache holds only those libraries' ISBNs
  and names, never a title, and leaves out their private and trashed items
  and their wishlists. A library you leave drops out of the note at the next
  refresh.
- **Your own library's cache always comes first.** If the device runs out
  of storage, Store Mode drops the other libraries' ISBNs and keeps your own
  library's cache, so its verdicts keep working; the note is what you lose.

### Fixed

- **A malformed ISBN-13 no longer breaks Store Mode's download.** A stored
  ISBN-13 starting `978` with a letter in it made the Store Mode dataset
  fail to load. It is now kept as typed, with no ISBN-10 form.
- **A flaky Store Mode test now waits on the sync instead of a clock.** This
  changes nothing in the app
  ([#264](https://github.com/dgahagan/shelf/issues/264)).

## [0.113.1] - 2026-12-06

This release fixes follow-ups from 0.113.0's scan, film and series work, and
one Browse bug. A TMDb reply Shelf could not read was reported as "not
found". Shelf Fill's camera scan left a second, stale shelf summary. Series
names were matched differently by the cards and by the actions on them, so a
name with stray spaces could not be renamed or removed. A copy filed on a
second shelf was missing from that shelf in Browse; that fix was contributed
by @eliaswendt.

### Changed

- **Series names match one way everywhere, so some cards merge or split.** A
  series name saved with spaces at either end got a card that Check
  completeness, Watch, Complete, Rename and Remove all books could not
  reach; it now joins the card of the same name. Names that differ only in
  an accented letter's case, such as `Élan` and `élan`, shared one card that
  no action could use; they are now two cards, and renaming one onto the
  other merges them. The rule everywhere is: the case of A–Z and outer
  spaces are ignored, nothing else. Release radar checks a watch on a padded
  name, and the rename box's **Merge into** label follows the same rule
  ([#272](https://github.com/dgahagan/shelf/issues/272)).

### Fixed

- **A TMDb answer Shelf cannot read no longer reads as "not found".** TMDb
  sometimes sends a reply Shelf cannot read, or refuses the search. A disc
  scan, a Catalog DVD search and **Find cover** now say TMDb returned an
  error, so you know the miss may not be genuine. When TMDb's second page of
  results cannot be read, the scan now offers the films on the choice card
  instead of filing the first-page film
  ([#265](https://github.com/dgahagan/shelf/issues/265)).
- **The test suite now catches errors on a film scan's first page load.** The
  end-to-end film-scan tests record console errors and server errors from the
  moment the page opens, including sign-in. This changes nothing in the app
  ([#266](https://github.com/dgahagan/shelf/issues/266)).
- **A board-game scan names BGG when BGG is the one that failed.** When
  GameUPC found only the game's name and the BoardGameGeek search then
  failed, the Not found card blamed GameUPC. For example, a rejected BGG key
  read "GameUPC rejected the configured key". The card now names BGG
  ([#267](https://github.com/dgahagan/shelf/issues/267)).
- **Shelf Fill's camera scan keeps one, correct shelf summary.** A scan from
  the camera used to add a second, stale shelf summary to the results. After
  a quick change of shelf, it could also show another shelf's counts. The
  camera scan now updates the summary the same way a typed scan does
  ([#268](https://github.com/dgahagan/shelf/issues/268)).
- **A music scan with MusicBrainz and UPC Item DB both unreachable keeps the
  manual form.** This applies to a scan with CD, Vinyl, Cassette or Digital
  Music picked. It used to show only a bare connectivity error. It now shows
  MusicBrainz's Not found card, which says what went wrong and lets you add
  the item by hand
  ([#269](https://github.com/dgahagan/shelf/issues/269)).
- **Fetch synopsis is offered for a book series only.** Hardcover is a book
  database. A series of games alone could get the description of an
  unrelated book series. The series card now shows the button only for a
  series with at least one book in it. A fetch for a series removed while
  Hardcover answered no longer stores a synopsis for it
  ([#270](https://github.com/dgahagan/shelf/issues/270)).
- **A game no longer counts as a novel in a completeness check.** In a
  franchise with both games and novels, a game at a novel's position could
  mark that novel as owned and hide it from Missing. The check and the
  series' own page now compare only the books with Hardcover's list.
  Release radar likewise no longer treats a game you own as the novel of
  the same title
  ([#271](https://github.com/dgahagan/shelf/issues/271)).
- **A damaged stored Hardcover list reads as never checked.** A series whose
  stored list Shelf could not read still showed counts and a ✓ Complete
  mark on its card, and Watch all complete series added it. The item page
  also showed "N in series (Hardcover)" from it. These now treat the series
  as never checked, so check it again to fill the list in
  ([#273](https://github.com/dgahagan/shelf/issues/273)).
- **Browse finds an item under every shelf a copy of it sits on.** A second
  copy filed at another location was missing from that location's filter and
  count, and the list view named only the first copy's place. The Location
  filter, its counts and the Location column now read every copy; "No location"
  lists only items with no place at all. Contributed by
  [@eliaswendt](https://github.com/eliaswendt) in
  [#275](https://github.com/dgahagan/shelf/pull/275).

## [0.113.0] - 2026-12-06

This release finishes off rough edges left by the last few features, and adds
one chart. Scanning a film sold under a budget label's name now finds the film.
A scan that could only file a title now tells you where to add the details.
Shelf Fill no longer shows another shelf's counts after a slow pick. Hardcover
is asked only about book series. Stats gains a books-read-per-month chart,
based on work by @UltraViolet33.

### Added

- **Stats shows books read per month.** A new chart sits after Books Read per
  Year and covers the last 12 months, ending with this month. A month with
  nothing finished shows as zero. Above the chart, the card gives how many
  books you finished in those 12 months and the average per month. The figures
  use the last 12 months rather than your whole history, so one book finished
  years ago does not drag the average down. Only your own reading counts.
  Based on work by [@UltraViolet33](https://github.com/UltraViolet33)
  ([#180](https://github.com/dgahagan/shelf/issues/180)).

### Changed

- **A disc listed as "Publisher - Title" now offers the film itself.** Some
  budget labels list a disc as, for example, "Mill Creek - Fight Club". The
  scan used to search only "Mill Creek" and never showed *Fight Club*. It now
  also searches the part after the dash and adds those films to the choice
  card. It still files nothing until you pick
  ([#259](https://github.com/dgahagan/shelf/issues/259)).
- **A scanned film is checked against TMDb's next page before it is filed.**
  When TMDb has more than one page of results, Shelf reads page 2 first. If
  page 2 has a second film with the same title, or TMDb does not answer for
  it, the scan asks instead of filing
  ([#256](https://github.com/dgahagan/shelf/issues/256)).
- **A title-only scan card now points to the item's edit page.** When a
  provider was rate-limited, unreachable or failing, the scan files the item
  under its retail title. The card used to say "Re-scan later", but a re-scan
  only answers "Already in collection". It now links to the edit page, where
  you can add the details
  ([#253](https://github.com/dgahagan/shelf/issues/253)).
- **A CD whose barcode has no title, scanned while MusicBrainz is failing,
  now says so.** The Not found card names MusicBrainz and whether it was
  rate-limiting, unreachable or returning errors. So you know the miss may
  not be genuine, and you can try again later
  ([#253](https://github.com/dgahagan/shelf/issues/253)).
- **Check completeness and Watch are offered only for book series.** A
  series counts as a book series when it has at least one book, audiobook,
  ebook, comic or manga. A franchise of games alone used to be checked against
  Hardcover, a book database. It now shows neither button, and Watch all
  complete series skips it. A series that is already watched keeps its toggle,
  so you can still stop the watch
  ([#263](https://github.com/dgahagan/shelf/issues/263)).

### Fixed

- **Long film titles on the scan's choice card wrap instead of being cut
  off**, and hovering shows the whole title, so two films with a shared long
  prefix no longer look the same
  ([#258](https://github.com/dgahagan/shelf/issues/258)).
- **A MusicBrainz release with repeated or missing disc or track numbers
  now saves.** It used to fail with a server error. Shelf keeps each usable
  number and gives a missing or repeated one the next free number
  ([#254](https://github.com/dgahagan/shelf/issues/254)).
- **Shelf Fill says when it filed an item but could not finish shelving it in
  order.** It used to show an error card, although the item had been filed.
  The card now says "placement incomplete" and gives the reason. Scan the item
  again on the right shelf to finish placing it
  ([#255](https://github.com/dgahagan/shelf/issues/255)).
- **A slow Shelf Fill pick no longer shows another shelf's summary.** If you
  changed shelves while a disc pick was still saving, the panel could show the
  old shelf's counts. Clearing the shelf picker now empties the panel instead
  of leaving the old summary
  ([#255](https://github.com/dgahagan/shelf/issues/255)).
- **A completeness check that finishes after you remove a series no longer
  brings its counts back.** If you used Remove all books while a check was
  still waiting on Hardcover, the late answer used to be saved anyway. A new
  series with the same name then showed the old counts
  ([#262](https://github.com/dgahagan/shelf/issues/262)).
- **A damaged stored Hardcover list no longer breaks the series page.** The
  page now shows the series as not yet checked, and the next check replaces
  the list ([#262](https://github.com/dgahagan/shelf/issues/262)).

## [0.112.0] - 2026-12-06

Home showed what you own and what you added last, but not what you are in the
middle of. To find the book you are reading, or to choose the next one, you had
to open Browse and set a status filter. Now Home shows both
([#143](https://github.com/dgahagan/shelf/issues/143), requested by @victor-marino).

### Added

- **Home has an In progress strip and an Up next strip.** In progress lists up
  to eight items you are reading, watching or playing, the most recently
  started first. Up next lists up to eight items you marked as want to read,
  watch or play, the most recently added first. Each card shows that type's own
  word, so a DVD in progress reads "Watching". **See all** opens Browse filtered
  to that status.
- **The strips are yours alone.** They show your own status, not other people's
  in your household. A strip with nothing in it does not appear, so Home looks
  the same as before until you mark something.

## [0.111.0] - 2026-12-06

A series could only be seen as one card among all the others on the Series
page. Nothing linked to a single series, and with dozens of series the list
was hard to search. A completeness check also forgot its answer: the missing
books showed only until you left the page. Now every series has its own page,
which keeps the last check's book list, and the Series list has a search box
([#241](https://github.com/dgahagan/shelf/issues/241)). This release also
carries a fix from @sudo-rpaisley.

### Added

- **A page for each series.** Click the series name on a book's page, or a
  card title on **Series**, to open it. The page shows the series' books and
  every action the card has: check completeness, watch, synopsis, mark
  complete, rename and remove. See
  [Series](docs/user-guide/series.md#a-series-own-page).
- **The series page lists every Hardcover volume with a label.** After a
  **Check completeness**, the page lists each book Hardcover knows in the
  series as **Owned**, **On wishlist** or **Missing**. Missing books have
  **+ Wishlist** and store links. The list is stored, so it is there the next
  time you open the page, with no new lookup. The labels are worked out each
  time the page loads, so a book you scan since then reads **Owned** at once.
- **Search the Series list.** A search box filters series by name, in any
  case. The **Complete** and **Incomplete** buttons filter within the
  results. It works without JavaScript.

### Changed

- **The book page's series name is now a link** to that series' page, not
  to the whole Series list.
- **Renaming or removing a series on its own page** takes you to the
  renamed series' page, or back to the Series list. On the Series list
  itself, both still reload the list.
- **Bulk edit trims the series name.** Spaces typed before or after it are
  no longer stored. A series name saved with them before this release still
  opens its page.
- **Series checked before this release** show their counts but no book list
  until you press **Check completeness** again. One migration runs on start
  to make room for the list. Nothing else needs doing.

### Fixed

- **Edit-page upload previews release replaced images.** Picking or dropping a
  replacement no longer retains the previous browser object URL until the page
  closes. Clearing the file selection restores the ordinary cover preview, and
  removing the editor releases its final temporary URL. Upload-on-save and the
  immediate **Use URL** action are unchanged. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#260](https://github.com/dgahagan/shelf/pull/260).

## [0.110.0] - 2026-12-05

A scanned DVD or Blu-ray was often filed with the wrong film, or with only
the seller's listing title and no cover. Shelf searched TMDb with shorter and
shorter versions of the listing title and filed whatever came back first, so
*Appleseed* could become any of several films of that name. Now a scanned
film is filed with TMDb's details only when its title really is the disc's
title, and you choose when it could be more than one film
([#252](https://github.com/dgahagan/shelf/issues/252)).

### Added

- **Choose the film when a barcode could be more than one.** When several
  films share the disc's title, or TMDb finds none whose title matches it
  exactly, the scan shows a list of films and files nothing until you pick
  one. The pick keeps the barcode, the location, your default tags and
  status. The last button, **File as "…" without details**, files the disc
  under its listing title when none of the films is right. It works in
  Wishlist mode and in Shelf Fill, where the pick is shelved at the next
  position like any other scan. See
  [Scanning](docs/user-guide/scanning.md#media-types).
- **Films get their director and runtime.** A film filed from a scan, a
  pick or the TMDb title search now records its director (shown as the
  creator) and its running time. If TMDb cannot give the details at that
  moment, the film is still filed from the search result.

### Changed

- **A film is filed automatically only on a whole-title match.** "Close" is
  not enough: *Aliens* is not *Alien*, and a shortened search such as
  `The Matrix` never files *The Matrix* for a *The Matrix Reloaded* disc.
  A bracketed year on the listing, such as `(2004)`, picks between films of
  the same name. Some discs that used to be filed at once now ask; the right
  film is one tap away, and nothing wrong is filed.
- **Seller wording is ignored when searching.** `Sealed`, `Brand New`,
  `Still Sealed`, `Factory Sealed` and `**starred**` emphasis no longer
  reach the search. For a disc, only the listing's title is used, not the
  genre words some listings add after it, so a title-only filing stores
  `Goodfellas` rather than `Goodfellas Feature Thriller Drama …`.
- **A film picked from a scan is matched to your shelf by its barcode, not
  its title.** Picking the same disc again answers "Already in collection",
  while a different film of the same name, such as a remake on its own
  disc, is filed beside it.

## [0.109.0] - 2026-12-05

A scanned CD was filed under the seller's listing title, such as
"ALICE IN CHAINS - Sap - CD - Ep - \*\*BRAND NEW/STILL SEALED\*\*", with no
artist and no cover. Shelf never asked a music database about a barcode. Now
a music scan looks the barcode up on MusicBrainz, the open music
encyclopedia, and files the exact release ([#251](https://github.com/dgahagan/shelf/issues/251)).

### Added

- **Music barcodes are looked up on MusicBrainz.** Scan a CD, vinyl record
  or cassette with that type picked, and MusicBrainz is asked first. On
  **Auto**, it is asked when the barcode turns out to be music. It is also
  asked when UPC Item DB has no record of the barcode, and then only a music
  release is accepted. A match is filed with its title, artist, label,
  year, track list and cover art, exactly as **Explore → Music** adds it.
  Scanning does not need the Music feature turned on. See
  [Scanning](docs/user-guide/scanning.md#media-types).
- **Pick your pressing when one barcode covers several.** Labels reuse a
  barcode across countries and reissues, so MusicBrainz often knows more
  than one release under it. Shelf then shows a list with country, year,
  format, label and catalogue number, and files nothing until you pick one.
  It never guesses: filing the wrong pressing is hard to notice and hard to
  undo. The pick keeps the barcode, the location and your default tags. It
  works in Wishlist mode and in Shelf Fill, where the pick is shelved at the
  next position like any other scan.

### Changed

- **A music scan MusicBrainz does not know still files the item.** It is
  filed under the cleaned retail title, as before, and the card now says
  why: no match, MusicBrainz busy, or offline.
- **A release another library on this server already holds is filed
  without its release details.** Its title and barcode still land, so
  nothing is lost and nothing is shown about the other library.

### Fixed

- **Music releases get their cover art.** Cover Art Archive now redirects
  to the Internet Archive and names its images over plain http. Shelf
  followed neither, so no release added from **Explore → Music** got a
  cover. Covers now arrive. Shelf downloads the archive's 1200-pixel
  version rather than the original scan, which can be tens of megabytes.
  A release whose archive item answers very slowly is still filed without
  a cover. Use **Find cover** on it later.
- **Default tags reach items picked from a camera scan's choice list.** A
  board game or release picked from the list after a camera scan dropped
  the session's default tags. A typed scan was never affected.

## [0.108.0] - 2026-12-04

A share link lived until someone remembered to revoke it. A wishlist link
handed out for one birthday kept working until revoked, and the Sharing card
could not say who in a household had made which link. Share links can now
expire, and each one says who made it.

### Added

- **Choose when a share link expires.** The Sharing card in Settings → Data
  has a new **Expires** choice when you create a link: **Never** (the
  default), 7 days, 30 days, 90 days or 1 year. Once it passes, the link
  answers exactly like a revoked one, so whoever has the URL sees "Not
  found", and its covers stop loading too. An expiry cannot be changed: to
  give a link longer life, make a new one. See
  [Sharing](docs/user-guide/sharing.md#properties).
- **Each link says who made it and when it expires.** Every row in the
  Sharing card shows the maker's name and, for an expiring link, its
  expiry date and time in UTC. A link whose maker's account is deleted
  keeps working and shows no name.

### Changed

- **Expired links stay listed until you revoke them.** An expired link is
  marked **Expired** in the Sharing card and keeps its **Revoke** button, so
  the card stays a record of what you handed out. Nothing deletes an expired
  link on a timer.
- **Turning Sharing off counts only live links.** The warning that names how
  many links stop working no longer counts links that have already expired.
- **Existing links are unchanged.** Links made before this release never
  expire and show no maker. Two new columns are added on upgrade; there is
  nothing to do.

## [0.107.0] - 2026-12-04

A portable archive could reach the wrong library. Shelf wrote every archive
export and every archive upload to one fixed temp file shared by the whole
server. When two library owners exported or imported at the same moment, one
could download the other's library or import it into their own. An upload
waiting for its preview to be confirmed was likewise held in one slot, and
anyone able to import could apply it. This release keeps every library's
archive apart.

### Added

- **The import preview names the library an archive came from.** Previewing
  an archive now shows **Exported from** and the library's name, when the
  archive records one. The name is a label only: an import always goes into
  the library you are in. An archive from an earlier Shelf shows no name.
  See [Import and export](docs/user-guide/import-and-export.md).

### Changed

- **A preview belongs to the person and the library that made it.** If you
  switch to another library before you press Import, or someone else tries to
  apply your preview, Shelf says **Preview expired — upload the archive
  again** and writes nothing. Each person has one preview at a time in each
  library, so two owners can preview and import at once without touching each
  other's. A preview made before the upgrade also reads as expired.
- **The archive format is still version 3.** Archives now record their
  library's name, and a Shelf that reads version 3 imports them and ignores
  the name.

### Fixed

- **Two owners exporting or importing at the same time each get their own
  library.** Every export and every upload now has its own temp file,
  readable only by Shelf, and the file is deleted when the request ends,
  even when the download is cut short. A leftover file from before the
  upgrade is removed by a later archive export or import once it is six
  hours old. Exports are no longer kept by a browser or proxy cache.

## [0.106.0] - 2026-12-04

Libraries can now reach each other. A viewer can ask another library to
borrow a book, someone in several libraries can search them all at once, and
every member can rate what they read, privately. Before you upgrade, read the
first entry under **Changed**: **notifications are now routed per library.**
Until now every library's price-drop and new-release digests went to the one
server-wide notification URL, so whoever read it saw every library's wishlists
and series. Each owner and member now gets their own libraries' digests at the
URL on their Account page, and the server-wide URL carries only the libraries a
server admin belongs to. If a library has no server admin among its people,
its owners should set their own URL.

Also new: hiding an item from a library's viewers, sign-in through a reverse
proxy such as Authelia or Authentik, **Restore selected** in Trash, and an
archive format that keeps your location tree, game platforms and private items.
Plus one fix from [@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Added

- **Restore selected in Trash.** Tick trashed items, or press **Select all**,
  then **Restore selected** to bring them all back in one go. Rows already
  restored or deleted elsewhere are skipped, and the notice says how many.
  **Show expired only** first makes Select all pick only expired rows. Undoing
  an Audiobookshelf Cleanup no longer takes one click per item.
- **Sign in through your reverse proxy (Authelia, Authentik).** Set
  `SHELF_TRUSTED_PROXY_AUTH=1` and Shelf signs people in from the header your
  proxy sends (`Remote-User` by default, `SHELF_PROXY_AUTH_HEADER` to change
  it). The header is trusted only from the proxy's own address in
  `SHELF_TRUST_PROXY`, which must then list single addresses. It must name an
  existing account: no account is created from it. Server admins need
  `SHELF_PROXY_AUTH_ADMINS=1`, and can always sign in by opening Shelf's port
  directly. Your proxy must strip any copy of the header a client sends. See
  [HTTPS and reverse proxies](docs/https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik).
  Requested in [#89](https://github.com/dgahagan/shelf/issues/89) by
  [@clayrosenthal](https://github.com/clayrosenthal).
- **Hide an item from a library's viewers.** On an item's edit page, set
  **Who can see this item** to *Owners and members only*, or select several
  items in Browse and use the bulk bar's **Visibility** action. A viewer then
  cannot find the item anywhere: not in Browse, search, series, stats,
  locations, covers, the API or a share link. Owners and members still see
  it, marked **Private**. Every existing item stays visible to everyone. See
  [Items](docs/user-guide/items.md). Part of
  [#48](https://github.com/dgahagan/shelf/issues/48), requested by
  [@el-skrat](https://github.com/el-skrat).
- **Rate what you read, in half stars.** Press a star on an item's page, in
  the edit form or on a Quick Rate scan result; press the × to clear it. Each
  member of a library rates for themselves, and nobody else sees your rating,
  a share link included. Browse can filter by **Rating** (*4 stars and up* …
  *Unrated*) and sort by it, the list view has a Rating column, Stats shows
  **Your Ratings**, and the API returns your rating on each item. Goodreads,
  StoryGraph and LibraryThing imports and the Hardcover pull fill a rating you
  have not set and never overwrite one you have. Rating an item does not mark
  it read. See [Items](docs/user-guide/items.md). The first part of the
  roadmap's Reading life group.
- **Search all your libraries at once.** If you belong to more than one
  library, Browse has a **Search all my libraries** box under the search bar.
  Tick it, and a search also lists matches from each of your other libraries
  below the results: title, author and type, up to five per library, with a
  **Switch** button to go there. A scan in Add, Wishlist, Lookup, Lend,
  Return, Move or Quick Rate also says **Also in …** when another of your
  libraries owns that barcode. Only owned items cross. Wishlist entries,
  trashed items and private items never do, and nothing about your other
  libraries is shown to a share link or an API token. See
  [Browse and search](docs/user-guide/browse-and-search.md) and
  [Scanning](docs/user-guide/scanning.md). The first part of the roadmap's
  Households 3 group.
- **Ask to borrow from another library.** A viewer of a library can press
  **Request to borrow** on an owned item's page, with an optional note. The
  library's owners and members see a count in the account menu, and decide on
  the **Borrow requests** page: **Approve** lends the item at once, **Decline**
  takes an optional reply. Your **Borrowing** page, in the account menu, shows
  your requests and what you have on loan in every library you belong to, and
  lets you cancel a pending request. Notifications reach the library's own
  people for a new request, and only the requester's own notification URL for a
  decision. Private items, wishlist rows and items already on loan cannot be
  requested. Hiding or trashing an item declines its pending requests. See
  [Lending](docs/user-guide/lending.md#borrow-requests).

### Changed

- **Each library's notifications now go to that library's own people.**
  Since libraries arrived, every library's price-drop and new-release digests
  went to the one server-wide notification URL, so whoever reads that URL saw
  other libraries' wishlists and series. Now each owner and member who sets a
  notification URL on their Account page gets their own libraries' digests
  there, one per library, with the library's name in the title once a server
  has more than one. Viewers get none. The server-wide URL on Settings →
  Library → Lending now carries a library's digests, and the overdue reminders
  of loans that have no lender with their own URL, **only when a server admin
  owns or is a member of that library**. A library no server admin belongs to
  sends nothing there; its owners and members should set their own URL. A
  lender with their own URL still gets their loans there. ntfy titles with
  non-ASCII characters (a library named `Café`) are now sent correctly. See
  [Integrations](docs/user-guide/integrations.md#notifications-ntfy--webhook) and
  [Upgrading](docs/upgrading-and-backups.md).
- **Shelf now applies `SHELF_TRUST_PROXY` itself.** The container runs uvicorn
  with `--no-proxy-headers`, and the app does the same forwarded-header walk
  as before. Nothing changes under Docker. If you run uvicorn by hand, add
  `--no-proxy-headers` to use proxy sign-in. A `SHELF_TRUST_PROXY` value that
  is not an address list (including the legacy `1`) is now ignored with a
  warning. Forwarded headers are still honoured from `127.0.0.1`, but proxy
  sign-in needs the address written out.
- **Groundwork for OIDC sign-in.** Upgrading adds one empty table that will
  link an account at your identity provider to a Shelf account. Nothing uses
  it yet, so there is nothing to do. The portable archive does not carry these
  links. Tracked in [#89](https://github.com/dgahagan/shelf/issues/89).
- **Archives now carry your location tree, custom game platforms and
  private items.** A portable archive keeps each location's parent, name and
  order, so `Office` › `Shelf 2` arrives as a shelf inside the office rather
  than as two unrelated places. It lists the game platforms your games use;
  a server admin's import adds any that are missing, and for anyone else those
  games are skipped and the preview names the platform to add first. Private
  items stay private, and an import never makes a private item visible again.
  The archive format is now version 3, so upgrade the server you import into
  first: an older Shelf refuses the new archive rather than flattening it. An
  archive from an older Shelf still imports as before. See
  [Upgrading and backups](docs/upgrading-and-backups.md).

### Fixed

- **A label sheet's later pages say why Start at label no longer applies.**
  On page 2 onward of a print run, a hint under **Start at label** says the
  position only affects the first sheet and this page starts on a fresh one.
  The field stays enabled, so changing the stock or pressing **Previous** keeps
  the first sheet's layout. The hint does not print.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#250](https://github.com/dgahagan/shelf/pull/250).
- **An archive with unreadable cover images no longer imports slowly.** Each
  rejected cover used to stall the import for about five seconds. The import
  still skips the cover and counts it.
- **An archive import no longer leaves half an item behind.** Each item in a
  portable archive now imports whole or not at all: if one cannot be written,
  nothing of it stays (no stray location, tag, platform or cover), the import
  report names it, and the rest of the archive still imports. An item whose
  archive id is text now keeps its privacy, Trash state and tags, where before
  it could arrive visible and untagged. A DVD, game or other item matched by
  its UPC is now recognised as already in your library instead of failing. A
  damaged or hand-edited archive now gets a plain message instead of a server
  error. See [Import and export](docs/user-guide/import-and-export.md).

## [0.105.0] - 2026-12-01

Four small corrections, all from
[@sudo-rpaisley](https://github.com/sudo-rpaisley). A printed label sheet could
not change its label stock or starting position without editing the address
bar. Three screens also told you something slightly untrue: Cover Review missed
items whose cover path was blank, a bulk update reported how many items you
sent rather than how many it changed, and Upcoming offered Series controls with
Series switched off.

### Added

- **Change stock and starting label on the printable sheet.** The label sheet
  now has a **Label sheet** choice and a **Start at label** field above the
  sheets, with an **Update sheet** button. The sheet keeps your selection (an
  item, a location or a code range) and, on a later page, its place in the run.
  **Start at label** still applies only to the first page. The form works
  without JavaScript. A layout chosen on the sheet wins over the one Shelf
  remembers in this browser. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#247](https://github.com/dgahagan/shelf/pull/247), closing
  [#242](https://github.com/dgahagan/shelf/issues/242).

### Changed

- **Cover Review and Settings now count items with a blank cover path.** An
  item whose cover path is empty or only spaces now appears in the Cover Review
  queue and in the missing-cover count on Settings, so both match Home. After
  the upgrade either number can be higher than before. Shelf does not rewrite
  those paths and does not fetch artwork for them by itself; **Retry Missing
  Covers** on Settings still covers only items with no cover path at all.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#246](https://github.com/dgahagan/shelf/pull/246), closing
  [#244](https://github.com/dgahagan/shelf/issues/244).

### Fixed

- **A bulk update reports how many items it actually processed.** The receipt
  counted the IDs it was sent, so a repeated ID or one from another library
  inflated it. It now counts each item in the active library once. An item
  whose value was already the same still counts, and so does an item in Trash,
  as before. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley)
  in [#248](https://github.com/dgahagan/shelf/pull/248), closing
  [#245](https://github.com/dgahagan/shelf/issues/245).
- **Upcoming hides Series controls when Series is off.** The back link to
  Series and each row's **Stop watching** button no longer show when the Series
  feature is disabled. **Wishlist** and **Dismiss** stay. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#249](https://github.com/dgahagan/shelf/pull/249), closing
  [#243](https://github.com/dgahagan/shelf/issues/243).

## [0.104.0] - 2026-12-01

Since 0.102.0 a server can hold several libraries, but Audiobookshelf sync did
not know that. The scheduled sync copied every Audiobookshelf library into
every Shelf library, and **Sync Now** filed into whichever library you happened
to be looking at. This release gives each Audiobookshelf library one
destination. A server with one Shelf library sees no change.

### Added

- **Choose which Shelf library each Audiobookshelf library fills.** With more
  than one Shelf library on the server, each included row on the
  Audiobookshelf Sync card gets a **Sync into** choice. A library with no
  choice, including one added in Audiobookshelf later, goes to the first Shelf
  library created on the server. Only a server admin sees the card.

### Changed

- **Audiobookshelf sync files each library into its own Shelf library**, the
  same way from the schedule, from **Sync Now**, and whichever library you are
  looking at. The scheduled sync runs once, not once per Shelf library, so each
  cover is fetched once.
- **Cross-format links never join two Shelf libraries.** An audiobook links to
  its print copy only when both are in the same library.
- **"Move Excluded Items to Trash" is now "Move Excluded or Remapped Items to
  Trash"** and works in every Shelf library. It also moves the copies a library
  left behind when you pointed it somewhere else, including the extra copies
  0.102.0 and 0.103.0 made. Each item goes to its own library's Trash and can
  be restored from there.
- **Changing a library's destination starts it fresh there.** The next sync
  creates new items in the new Shelf library. Reading status, format links and
  covers stay on the old items until Cleanup moves them to Trash; nothing is
  carried across, because items never move between libraries.
- **Saving the library selection keeps the choices it cannot show.** A library
  Audiobookshelf no longer lists keeps its stored destination.
- **A scheduled sync that cannot reach Audiobookshelf is retried at the next
  poll**, rather than counted as done and left for a full interval.


## [0.103.0] - 2026-12-01

Last release let several people share a library, but they still shared one
reading status per book: when one person marked something read, it was read
for everyone. This release makes reading your own. Each member keeps their own
status, dates and reading history, connects their own Hardcover account, and
gets loan reminders at their own notification address. Browse can also filter
by several media types at once, from
[@sudo-rpaisley](https://github.com/sudo-rpaisley).

**This upgrade cannot be undone in place. Take a backup before you upgrade.**
Every current member of a library gets a copy of each item's existing reading
status and history, so nobody's screen changes. People who join later start
with a blank slate.

### Added

- **Your own reading status.** Want to read, reading and read, with their
  dates and the reading history, are now yours alone: another member marking a
  book read changes nothing for you. Browse's status filter, the status counts,
  Stats and the yearly wrap-up all show your own.
- **An Account page** (account menu → Account) for your name, language,
  password, API tokens, your Hardcover account and your notifications. It
  replaces the old Account dialog.
- **Your own Hardcover account.** Connect it on the Account page: reading-status
  sync, push, import and export use it. The server's Hardcover token stays for
  book details, Discover and release radar. Until the first server admin saves
  their own, the server's token keeps syncing their reading as before.
- **Your own notification address** (owners and members). Loan reminders go to
  whoever lent the item, at the address they set; loans with no lender, or whose
  lender has no address, still go to the server-wide one. Private addresses
  (a home ntfy server) are allowed.
- **Filter Browse by several media types at once**, also as `media_types_filter`
  in the API (a strict comma-separated list; the existing single-type filter is
  unchanged). Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#240](https://github.com/dgahagan/shelf/pull/240).

### Changed

- **API: `reading_status` and its dates are the token owner's own.** The fields
  and their names are unchanged; a token now reads the status of the account
  that made it, as the web pages do for whoever is signed in.
- **The portable archive carries the exporter's own reading state and history**,
  and an import gives them to whoever imports it. A database backup still holds
  everyone's.
- **Notification and integration URLs are checked when you save them**
  (http or https, with a valid host and port), so one bad address can no longer
  stop the other reminders from going out.

## [0.102.0] - 2026-12-01

Until now a Shelf server held one library, and everyone with an account saw
all of it. This release makes room for more than one: a server admin can
create a second library, its owner invites people with a link, and anyone in
two libraries switches between them from the account menu. Each library is
private to its members, with its own owners, members and viewers. On a
server with one library nothing you see changes, apart from the library's
name and your role in the account menu.

**This upgrade cannot be undone in place. Take a backup before you upgrade.**
Admins become server admins and owners of the first library; editors become
its members; viewers stay viewers.

### Added

- **More than one library on a server.** A server admin creates a library
  from Settings → Users → Libraries and gets a one-time owner invite link to
  hand to the person who will run it. The server admin is not added to it:
  being a server admin manages the server, not anyone's books.
- **Invite links.** An owner creates an invite from the new **Sharing** page,
  choosing the role (owner, member or viewer), an optional label and how long
  it lasts (1 to 7 days). Each link works once. Someone without an account
  signs up through it; someone already signed in just accepts. A used,
  expired or revoked link shows the same "no longer valid" page. Shelf sends
  no email: you pass the link on yourself, and it is shown only when you
  create it.
- **The Sharing page** (owners): your library's members and their roles, with
  role changes and removal, the outstanding invites with revoke, and the
  library's name. A library always keeps at least one owner.
- **The Libraries page and the switcher.** Every library you belong to, with
  your role, **Switch** and **Leave**. With more than one, the account menu
  lists the others. Each browser remembers its own choice.
- **A page for an account with no library** (after leaving or being removed),
  instead of a bare error, with a way to sign out.

### Changed

- **Roles belong to a library, and "admin" is split in two.** Owner, member
  and viewer are per library and can differ from library to library. Running
  the server (settings, accounts, integrations, backups, logs) is the
  separate **server admin** flag, set on Settings → Users. Settings shows
  each card to whoever its controls are for: an owner who is not a server
  admin sees their library's locations, tags, borrowers, share links and
  imports, and none of the server's keys.
- **Changing someone's role is on the Sharing page.** The old
  `POST /api/users/{id}/role` is gone; Settings → Users creates accounts into
  a chosen library and toggles server admin.
- **API tokens read one library**: the one active when the token was made.
  Existing tokens keep the library they read today. A token stops working if
  its owner leaves that library.
- **Store Mode keeps its offline data per library and per user**, and a scan
  queued in one library waits until you switch back to it instead of landing
  in another. Open Store Mode once while online after upgrading.
- **Invite and share-link tokens no longer appear in the access log.**

Nothing yet lets you hide individual items or locations from other members;
that and searching across libraries come in a later release.

## [0.101.0] - 2026-11-30

Last release put every book, copy, location, tag, loan and series into a
library, but it left their identifiers shared across the whole server: two
libraries could not both own the same ISBN, barcode, tag name or location
name, and Shelf refused the second one with a message. This release finishes
the first phase of households. Each library now has its own ISBNs, barcodes
and names, so two libraries on one server can each own the same book under
the same tag. With one library, which is every server today, nothing you see
changes.

**This upgrade cannot be undone in place. Take a backup before you upgrade.**
The first start rebuilds several tables (about a second for a library of a few
hundred items). An older Shelf cannot run on the upgraded database; the way
back is that backup, restored under the older version.

### Changed

- **ISBNs, barcodes and names are unique within a library, not across the
  server.** An item's ISBN and UPC, and the names of locations, tags,
  borrowers, series, release watches and periodicals, are now each library's
  own. Within one library a duplicate is still a duplicate and gets the same
  answer as before: a rescan shows the existing item, and a location name you
  already use is refused.
- **The "already used by another library on this server" refusals are gone**
  for everything above, including an archive import that names a location,
  tag, borrower or series another library uses: it now imports into your own.
  Two identifiers stay unique across the whole server, so they keep that
  refusal: a copy's own barcode label, and a MusicBrainz release.
- **Periodicals belong to a library.** Each magazine you track is your
  library's own, with its own ISSN, rather than one shared row every library
  saw once it owned an issue. On upgrade each magazine joins the library that
  owns its issues.

Nothing shows or sets which items are visible to whom yet. The upgrade adds
the place to record it, and every item starts as visible to its own library
only, exactly as today.

## [0.100.0] - 2026-11-30

Shelf has always assumed one library per server, and the step toward
households, several libraries on one server, each private to the people in
it, had to start underneath everything else. This release is that foundation.
Every book, copy, location, tag, loan, series and share link now belongs to a
library, and Shelf only ever reads and writes the one you are signed in to. It
looks exactly as it did: your collection becomes the server's first library,
and every account is a member of it. Inviting people and adding a second
library come in a later release. A periodical scan can also now find a
magazine's title through Crossref, from
[@sudo-rpaisley](https://github.com/sudo-rpaisley).

**This upgrade cannot be undone in place. Take a backup before you upgrade.**
An older Shelf cannot read the upgraded database; the way back is that backup.

### Added

- **Crossref fallback for periodical scans.** When the ISSN Portal has no
  record for a magazine's ISSN, Shelf asks Crossref for the publication's title
  and publisher. It fills only those two fields and leaves the issue details to
  the confirmation step; it never guesses which issue you scanned, and a
  provider error or rate limit is still shown rather than hidden. Crossref does
  not cover every magazine. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#239](https://github.com/dgahagan/shelf/pull/239), closing
  [#221](https://github.com/dgahagan/shelf/issues/221).

### Changed

- **Your collection now belongs to a library.** The upgrade adds a library to
  every row of your collection and makes every account a member of it, with
  admins as its owners. Nothing you see changes. A signed-in account with no
  library, which nothing in Shelf can create today, is refused rather than
  shown an empty collection.
- **Covers are served from your library only.** A cover image loads only for a
  signed-in member of the library that owns the item. Cover URLs, the 304
  revalidation and the Trash thumbnails all work as before.
- **A book, barcode or name another library on the server already uses is
  refused with a plain message**, before anything is saved, and the message
  names nothing about the other library. ISBNs, barcodes, and location, tag,
  borrower and series names are still unique across the whole server for now;
  a later release makes them unique per library. With one library, as today,
  you will never see this message.
## [0.99.0] - 2026-11-30

Finding things in Shelf took more steps than it should. A card on Browse named
its author but could not take you to the author's other books. A copy's place
on the shelf was only visible from the Arrange page of its location. Getting to
a page meant opening the menu and scanning it. This release adds a direct route
for each, plus a filter for RomM games by platform and a complete Simplified
Chinese translation. Four of the five changes are from
[@sudo-rpaisley](https://github.com/sudo-rpaisley), and the translation is from
[@litong5969](https://github.com/litong5969).

### Added

- **Creator links on Browse cards.** Each card in grid view shows its first
  creator as a link under the cover, which opens Browse filtered to that
  author. The cover and title still open the item. An ellipsis means there are
  more credits; the full credit is in the tooltip and on the item page. A
  credit Shelf has not indexed stays plain text, and so does every caption
  while bulk selection is on, so a tap cannot lose your selection. Contributed
  by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#238](https://github.com/dgahagan/shelf/pull/238), closing
  [#225](https://github.com/dgahagan/shelf/issues/225).
- **Find this copy.** Each copy on an item page has a **Find this copy — #n**
  link. It opens a page with that copy's recorded location and the locations
  above it, its barcode and position, and up to three copies on either side of
  it in Arrange order. It shows what is recorded, not proof that the copy is
  there. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#235](https://github.com/dgahagan/shelf/pull/235), closing
  [#215](https://github.com/dgahagan/shelf/issues/215).
- **Filter Browse by RomM platform.** With RomM on, Browse has a **RomM
  platform** filter. It matches the platform id each game was saved under in
  RomM, and counts a game with several ROM files once. The same filter is
  `romm_platform` on `/api/v1/items`. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#236](https://github.com/dgahagan/shelf/pull/236), closing
  [#216](https://github.com/dgahagan/shelf/issues/216).
- **Go to page.** A **Go to page** button, and Ctrl+K (⌘K on a Mac), open a
  small launcher. Type to narrow the pages in your menu, then choose one. It
  lists only pages your account can already open, and it does not search the
  catalogue. Ctrl/⌘K works only when you are not typing in a field. Contributed
  by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#237](https://github.com/dgahagan/shelf/pull/237), closing
  [#218](https://github.com/dgahagan/shelf/issues/218).
- **Shelf is fully translated into Simplified Chinese.** The 1,329 strings
  still in English are translated, among them Home, Stats, Series, Upcoming,
  Discover, Music, Periodicals, Duplicates, Logs, labels, audits, Trash, the
  valuation report, board games and every Settings tab. Contributed by
  [@litong5969](https://github.com/litong5969) in
  [#234](https://github.com/dgahagan/shelf/pull/234).

### Changed

- **Browse without JavaScript lists items with links.** If JavaScript is off,
  Browse now shows a plain list of the first 60 items, each with a link to its
  item page and creator. It says when there are more. Search and filters still
  need JavaScript. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#238](https://github.com/dgahagan/shelf/pull/238).

## [0.98.0] - 2026-11-29

A script or dashboard could read Shelf's counts through `/api/v1/stats`, and
nothing else. To list your books, see what is lent out or find the gaps in a
series, it had to scrape web pages that change from release to release. This
release adds a documented, read-only JSON API for the collection itself, with a
schema you can load into an API client. It answers the request
[@sudo-rpaisley](https://github.com/sudo-rpaisley) made in
[#224](https://github.com/dgahagan/shelf/issues/224).

### Added

- **List and filter your items over the API.** `GET /api/v1/items` takes every
  filter the Browse page has, as query parameters with the same names, plus
  `sort`, `page` and `per_page` (up to 200). It answers with `total` and
  `has_more`. A filter added to Browse later reaches the API with no other
  change. The wishlist is `GET /api/v1/items?owned=0`, not a separate route.
- **Read one item, its copies and its cover.** `GET /api/v1/items/{id}` adds the
  description, page count, narrator, platform and player counts, and each
  physical copy with its location. Each item carries a `cover_url` that the same
  token can open, so a script can show covers. Cover images stay behind a
  signed-in session everywhere else.
- **Open loans, series and upcoming releases.** `GET /api/v1/loans` lists open
  loans with an overdue flag that matches the overdue count in
  `/api/v1/stats`. `GET /api/v1/series` lists each series with its missing
  positions. `GET /api/v1/upcoming` lists what the Upcoming page shows. Each
  route answers only while its feature (Lending, Series, Release radar) is on.
- **A schema for the API.** `GET /api/v1/openapi.json` is an OpenAPI document
  for `/api/v1` alone. Load it into Postman, Bruno or Swagger Editor with your
  token. The new [API](https://github.com/dgahagan/shelf/blob/main/docs/API.md)
  page covers authentication, every parameter, errors and how to import the
  schema.
- **A promise about change.** Within v1 the API only grows: new routes, fields
  and optional parameters. Removing or renaming a field would be a new version,
  and a test now stops a removal from shipping by accident.

### Changed

- **An unknown query parameter is an error.** `/api/v1/items` answers `422`,
  naming the parameter, when a name is unknown, given twice or out of range.
  A script written for a later Shelf, with a filter this one lacks, gets an
  error rather than a list wider than it asked for. This follows #224's
  proposal. A filter value that matches nothing still gives an empty list.
- **FastAPI's `/docs`, `/redoc` and `/openapi.json` pages are gone.** They
  listed every internal route, which is no contract, and the two viewer pages
  never rendered under Shelf's content security policy. `/api/v1/openapi.json`
  replaces them. Shelf has no in-app API browser, by decision.
- **Items that tie in Browse order keep one order from page to page.** Items
  added in the same second now break the tie by item number, so loading more
  never repeats or skips one.

The API reads only. It accepts `GET` and `HEAD`, and a token always acts as a
viewer. Adding, editing, scanning and lending stay in the web interface.

## [0.97.0] - 2026-11-29

Shelf served every cover image to anyone who could reach it, signed in or not.
Cover files are named by item number, so a stranger on your network could walk
`/covers/1.jpg`, `/covers/2.jpg` and so on and see every item you own, including
items in Trash and items no share link shows. They could also probe the
previews of barcodes you scanned but never saved. Cover images now need a
signed-in session, and a share link serves covers only for the items it shows.
This release also brings two additions from
[@sudo-rpaisley](https://github.com/sudo-rpaisley) and Spanish ISBN lookup from
[@KoxAlen](https://github.com/KoxAlen).

### Security

- **Cover images need a signed-in session.** Any role can see them, as before.
  Without a session, a cover request redirects to the sign-in page, and no image
  is sent.
- **A share link serves covers only for its own items.** A shared page now
  loads each cover through the link itself. A link cannot fetch the cover of an
  item outside its list, an item in Trash, or a scan preview. A revoked link, an
  unknown link and an out-of-scope cover all get the same "not found" answer, so
  the answer does not tell anyone which items exist. Cover requests do not count
  against the share page's rate limit, so a long shared page still loads every
  cover.
- **Cover downloads are capped while they download.** Before, Shelf read a
  whole download into memory and then checked its size. Now a cover from a
  metadata source or Audiobookshelf stops at the size limit. Every saved cover
  is checked to be an image and is written in one step, so an interrupted save
  never leaves half a file.

### Changed

- **A direct link to a cover no longer works outside Shelf.** A dashboard,
  another app or a bookmark that loaded `/covers/<id>.jpg` now gets the
  sign-in page instead of the image. Inside Shelf nothing changes. See
  [Upgrading](https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md).
- **Browsers and proxies may no longer keep a shared copy of a cover.** Covers
  are sent as private. Your own browser still caches them and checks for
  changes, so pages load as fast as before.

### Added

- **The README says how to support Shelf.** Shelf takes no donations. If you
  want to give something, the new section and the repository's Sponsor button
  point at the [Internet Archive](https://archive.org/donate), which runs Open
  Library — where most of Shelf's book data and cover images come from. Prompted
  by [@morcousw](https://github.com/morcousw) in
  [#206](https://github.com/dgahagan/shelf/issues/206).
- **Keyboard Shortcuts in the account menu.** Opens the existing help, closes
  the dropdown and returns focus to the menu button on dismissal. The floating
  **?** button and **?** key remain available. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#232](https://github.com/dgahagan/shelf/pull/232).
- **Edit notes on an individual physical copy.** The existing copy panel now
  offers multiline Notes, separate from the shared item notes. Assign code keeps
  unsaved notes in the panel; Save, Cancel and explicit clearing work as expected.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#233](https://github.com/dgahagan/shelf/pull/233).
- **Metadata lookup for Spain-issued ISBNs.** Shelf checks the Biblioteca
  Nacional de España (BNE) first for 978-84 and 979-13 ISBNs. It needs no API
  key. If BNE has no matching edition or does not answer, the usual sources are
  tried. BNE supplies title, subtitle, authors, publisher, year, pages and
  language; it has no covers or synopses. BNE also appears in the Browse
  **Source** filter. Contributed by [@KoxAlen](https://github.com/KoxAlen) in
  [#231](https://github.com/dgahagan/shelf/pull/231), closing
  [#188](https://github.com/dgahagan/shelf/issues/188).

## [0.96.0] - 2026-11-29

Shelf now checks where a request came from, not only what it carries. A
browser treats another app on the same host, on another port or another
subdomain, as the *same site*, so it sent Shelf's session cookie with that app's
requests, and Shelf's anti-forgery token could be read or planted from there.
A compromised neighbour could act as you. Shelf also accepted a request body of
any size, so one anonymous sign-in attempt could exhaust its memory. This
release closes both gaps. It also brings two contributions: the last of the
Italian translation from [@vjandrea](https://github.com/vjandrea), and scanning
improvements from [@samuel-hartenstein](https://github.com/samuel-hartenstein).

### Security

- **Requests started by another site, subdomain or port are refused.** Shelf
  reads the browser's own report of where a request came from (the
  `Sec-Fetch-Site` header, or `Origin` on browsers without it). Any change, any
  call under `/api/`, and signing in, setting up or signing out is refused
  with `403 Cross-site request refused` unless Shelf's own pages started it.
  That includes the background jobs that run from a link, such as a valuation
  run or a sync. Scripts and dashboards that call `/api/v1/` with an API token
  are not affected: they send no browser headers.
- **Oversized requests are refused before Shelf reads them.** Each upload has
  the limit it already advertised (500 MB for a database restore or archive
  import, 300 MB for one Photo Intake, 50 MB for a CSV, 10 MB for a cover), and
  everything else is capped at a few megabytes. A larger request gets
  `413 Request body too large`, and an upload in the app shows that as an
  error message. If Shelf sits behind a reverse proxy, the proxy's own body
  limit must allow 500 MB, or restores fail at the proxy first.
- **Signing in has its own rate limit:** 10 attempts a minute per network
  (per address on IPv4, per /64 on IPv6). Browsing no longer uses up your
  sign-in attempts, and an IPv6 client can no longer get a fresh limit by
  changing address within its network.
- **A failed sign-in can no longer grow the database.** The submitted username
  is logged truncated and escaped, and the log keeps at most its newest 50,000
  entries.

### Changed

- **Over plain HTTP without a proxy, protection is partial.** Browsers send
  the headers above only over HTTPS. Plain HTTP falls back to the `Origin`
  check, which still stops a form posted from another site, but cannot stop a
  link that starts a background job. Use HTTPS if other web apps share the
  host. [HTTPS and reverse proxies](https://github.com/dgahagan/shelf/blob/main/docs/https-and-reverse-proxy.md) says how.
- **The sign-in log line quotes the username**, so it reads
  `username='alice'`. A tool that parses Shelf's log for failed sign-ins needs
  the quotes in its pattern.

### Added

- **Save anyway** on the scan page's *Not found* card. It files the barcode as
  an item titled with the code and tagged **Unresolved**, at the scan page's
  location, so a book no source knows is not lost. Find these later with the
  tag filter on Browse. Contributed by
  [@samuel-hartenstein](https://github.com/samuel-hartenstein) in
  [#229](https://github.com/dgahagan/shelf/pull/229).
- **+ Another copy** on the scan page's *already in your library* card. It adds
  a physical copy at the scan page's location. Scanning a duplicate on its own
  still changes nothing, so a second pass over a shelf never doubles the
  library. Contributed by
  [@samuel-hartenstein](https://github.com/samuel-hartenstein) in
  [#229](https://github.com/dgahagan/shelf/pull/229).
- **Search finds games and discs by their barcode** (UPC), as it already found
  books by ISBN. Contributed by
  [@samuel-hartenstein](https://github.com/samuel-hartenstein) in
  [#229](https://github.com/dgahagan/shelf/pull/229).
- **The whole interface is in Italian.** The remaining messages are translated:
  user administration, archive, tags, labels, periodicals, cover review, Store
  Mode, the recent-scan statuses, buy links, Audible import and board games.
  German and Chinese show the newest strings in English until they are
  translated. Contributed by [@vjandrea](https://github.com/vjandrea) in
  [#230](https://github.com/dgahagan/shelf/pull/230), completing the
  translation series in
  [#161](https://github.com/dgahagan/shelf/issues/161).

### Fixed

- **Store Mode no longer calls a game's barcode "Unreadable".** A valid
  barcode that is not an ISBN, such as a game or a puzzle, is now labelled
  "Not a book barcode (ISBN)". A misread ISBN is still "Unreadable barcode".
  Contributed by
  [@samuel-hartenstein](https://github.com/samuel-hartenstein) in
  [#229](https://github.com/dgahagan/shelf/pull/229).

## [0.95.0] - 2026-11-28

A share link now reaches your whole library. It used to stop at the first 500
items, with nothing on the page saying the rest existed, and its header counted
only the items it showed. Reported by
[@morcousw](https://github.com/morcousw) in
[#209](https://github.com/dgahagan/shelf/issues/209).

### Changed

- **Long share links are split into pages of 500.** **Previous** and **Next**
  links above and below the covers reach every item, from the same link you
  already sent. A list of 500 or fewer looks exactly as before. The limit stays
  a page size rather than becoming a setting: a share link is the one page
  anyone can open without signing in, and keeping each page bounded keeps every
  one of those requests small.
- **The share page counts the whole list**, not just the covers on the current
  page, and shows "Page 2 of 3" while you move through it.
- **A page number past the end shows the last page**, so a link to a later page
  keeps working as the list shrinks.

## [0.94.0] - 2026-11-28

The cover review queue can now take a cover from a link. The queue walks every
item that has no cover, and until now it offered only a provider search and an
upload, so a book the search could not find meant saving the image to your
device first and uploading it. Paste the image's address instead, and the queue
moves on to the next item. Requested by
[@morcousw](https://github.com/morcousw) in
[#210](https://github.com/dgahagan/shelf/issues/210).

### Added

- **Use image from URL in the cover review queue.** Paste a link to a public
  HTTPS image (JPEG, PNG, GIF or WebP, under 10 MB) and Shelf saves its own
  copy as the item's cover, then shows the next item — the same as a pick or
  an upload. A link Shelf cannot use keeps you on the same item with a
  message, so a typo is not skipped past. It uses the same safety checks as
  the URL field on the item page: no `http://` links, no addresses inside
  your own network, and every redirect is checked again.

### Changed

- **On a phone, the cover URL field wraps below its button** instead of
  shrinking to a few characters, so you can see what you pasted.

## [0.93.0] - 2026-11-28

A series number is now kept exactly as you type it. Shelf used to store it as a
plain number, so `3.10` — the tenth book of sub-series 3 — was saved as `3.1`
without a word, and numbers like `44a`, `3.5b` or `3.6-8` could not be stored at
all. Now they display as typed, sort where a reader would shelve them, and
survive CSV export and re-import. Reported by
[@morcousw](https://github.com/morcousw) in
[#206](https://github.com/dgahagan/shelf/issues/206).

### Added

- **Series numbers with letters and ranges.** The **Series #** field accepts
  `44a`, `44b`, `3.5c` and `3.6-8`, and shows them exactly as typed on the item
  page, the Series page, Browse, location arrange and public share pages. A
  series number must still start with a number: Shelf uses that number to find
  gaps and to match Hardcover's volumes, so `44a` counts as 44.
  Text with no leading number (`Prequel`) is refused, and nothing is saved.
- **CSV import reads more series-number headers.** Besides `series_position`,
  a column named `series_number`, `Series #` or `series_index` (Calibre's name)
  is read as the series number. A bare `#` column is not, because it is as
  likely an inventory number. The Import panel now lists every column it reads.

### Changed

- **`3.10` stays `3.10`.** It used to be saved as `3.1`. Existing series numbers
  are unchanged and display as before; nothing is rewritten on upgrade.
- **Series members sort in natural order** on the Series page and in location
  auto-order: 3.9 before 3.10, 44 before 44a before 44b, and 1.5 still between
  1 and 2. One consequence: a decimal like `2.25` now sorts after `2.5`.
- **Shelf's CSV export writes the series number as typed**, so `3.10` and `44a`
  come back unchanged when the file is imported again. The archive carries it
  too; an archive made by an older version still imports.
- **The Series # field on the edit page is a text field.** On a phone it opens
  the full keyboard, so letters and hyphens can be typed.

### Upgrading

One database migration runs on first start. It adds a column and changes no
existing data.

## [0.92.0] - 2026-11-28

Shelf catalogues board games. Scan a game's barcode or search BoardGameGeek by
title, and the game is filed with its players, play time, minimum age,
designers and box art, with its BGG categories as tags and two new Browse
filters. In a German, Italian or Chinese library a game takes the title on its
local box, and the original name stays searchable. All three parts are from
[@samuel-hartenstein](https://github.com/samuel-hartenstein), who also
translated the new screens into German. The release also connects the Weblate
project prepared in 0.91.0, so the interface can now be translated in the
browser.

### Added

- **Board games, as a media type.** Scan a board game's barcode and
  [GameUPC](https://gameupc.com) matches it to its
  [BoardGameGeek](https://boardgamegeek.com) entry; a clear match is filed with
  BGG's details, otherwise a card lists the candidates. Games without a barcode
  are found by title search. The item page shows players, play time, minimum
  age and a link back to BGG; the cover picker offers each printing's box art;
  **Update from BGG** fills empty fields and a missing cover without overwriting
  anything you set. Needs a free BGG API token (Settings → Integrations, or
  `BGG_API_TOKEN`). A GameUPC key is optional: with one, **Auto** mode
  recognises board-game barcodes on its own; without one, Auto makes no extra
  request and a scan with **Board Game** selected still works.
  Contributed by [@samuel-hartenstein](https://github.com/samuel-hartenstein) in [#203](https://github.com/dgahagan/shelf/pull/203), closing
  [#167](https://github.com/dgahagan/shelf/issues/167).
- **Board game categories as tags, and Players and Play time filters.** A game's
  BGG categories, and the mechanics people choose games by (Cooperative, Solo,
  Deck Building, …), are filed as ordinary tags in the library's language, once:
  **Update from BGG** never re-adds a tag you removed. Browse gains **Players**
  ("3 players" matches every game whose range includes 3) and **Play time**
  filters, shown once the library holds a board game.
  Contributed by [@samuel-hartenstein](https://github.com/samuel-hartenstein) in [#205](https://github.com/dgahagan/shelf/pull/205).
- **Board game titles in the library's language.** A game is filed under the
  title its local printings carry — Ticket to Ride becomes "Zug um Zug" in a
  German library — and BGG's own name is kept as the item's **Original title**,
  which Browse search matches and the edit form can change. Starter tag
  suggestions are offered in the library's language too.
  Contributed by [@samuel-hartenstein](https://github.com/samuel-hartenstein) in [#227](https://github.com/dgahagan/shelf/pull/227).
- **Translate Shelf on Weblate.** Shelf's interface can now be translated in
  the browser at [Hosted Weblate](https://hosted.weblate.org/engage/shelf-library/),
  with no git needed. The README carries a translation-status badge and a
  *Help translate* link.

### Changed

- **CI compiles the UI catalogs before running tests.** Since 0.91.0 a pull
  request carries no `.mo` files, so its tests read `main`'s stale catalogs and
  a test of a newly translated string failed. Contributors need do nothing.

### Upgrading

Migrations 58–63 add the board game columns (`bgg_id`, `min_players`,
`max_players`, `min_age`, `original_title`) and an index. They run on start and
change no existing row. Take a backup first, as for any release with migrations.

## [0.91.0] - 2026-11-28

Translating Shelf has meant opening a pull request that edits a gettext `.po`
file and also carries the recompiled binary `.mo`. That shuts out anyone who
knows German and not git, and it made any two translation pull requests
conflict with each other. This release prepares the repository for community
translation through [Weblate](https://weblate.org/): a translator edits in the
browser, and Weblate proposes the change as an ordinary pull request. The
Weblate project itself is connected after this release; until then, nothing
changes for someone running Shelf. The release also brings the Settings
Integrations tab and the Komga, RomM and Discogs cards into Italian, from
[@vjandrea](https://github.com/vjandrea).

### Added

- **Italian Settings: providers, Photo Intake, Komga, RomM and Discogs.** The
  rest of the Settings Integrations tab, with its setup guides and connection
  messages, plus the Komga, RomM and Discogs cards, are translated into
  Italian. Other apps' menu paths and field names stay as those apps show
  them, so you can still find them there. German and Chinese show these cards
  in English until they are translated. Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#228](https://github.com/dgahagan/shelf/pull/228).

### Changed

- **For translators and contributors: commit the `.po`, never the `.mo`.** The
  compiled catalogs are now generated output, like the stylesheet: a pull
  request that changes one is refused, with the command to back it out, and
  CI recompiles them on `main` after the merge. `make i18n` still compiles
  them locally so you can see your work.
- **Translation files keep what their translator wrote.** Updating the
  catalogs no longer rewrites a file's header or re-dates it, so an edit made
  in Weblate survives the next update byte for byte. Each `.po` file loses
  its trailing blank line once.

## [0.90.0] - 2026-11-28

Shelf's interface has spoken German, Italian and Simplified Chinese for a
while, but only on a server whose admin had found `SHELF_I18N=on`. Everyone
else got English, whatever their browser asked for. The translated interface
is now on by default: Shelf follows each browser's language, and each user can
pick their own. The translations are community work: Italian and the
translation machinery from [@vjandrea](https://github.com/vjandrea)
([#161](https://github.com/dgahagan/shelf/issues/161)), Simplified Chinese from
[@litong5969](https://github.com/litong5969), and German from
[@samuel-hartenstein](https://github.com/samuel-hartenstein).

### Changed

- **The interface follows your browser's language.** A user who has not
  picked a language, and whose browser asks for German, Italian or Simplified
  Chinese, sees that language from the first page after the upgrade. Text not
  yet translated shows in English. Italian is nearly complete; German and
  Chinese still show some English, mostly in Settings. Everyone else sees no
  change.
- **The Account dialog always has a Language field.** Pick a language there to
  override the browser, or **English** to stay in English whatever the browser
  says. Automatic follows the browser.
- **`SHELF_I18N` is now an opt-out.** It is on unless set to `off` (or `0`,
  `false`, `no`), which keeps Shelf in English for everyone and hides the
  Language field. An existing `SHELF_I18N=on` still works. The setting stays,
  so a server can choose English for the whole household.
  `SHELF_DEFAULT_LANGUAGE` no longer needs it.

### Fixed

- **Shared lists declare the language they are written in.** A public share
  page followed the visitor's browser language but still told the browser it
  was English, which misleads screen readers and browser translation. Store
  Mode wrote Simplified Chinese as `zh_Hans`, which browsers do not recognise;
  it is now `zh-Hans`.

## [0.89.0] - 2026-11-28

Scanning an item's ISBN or UPC in Move or Shelf Fill moves only its primary
copy. Other copies stay where they are, which is what you want when two copies
live on two shelves. But the card did not say so: for a three-copy book it read
"Living Room → Office", and two of the three were still in the living room.
Both cards now say when that happens.

### Changed

- **Move and Shelf Fill say when other copies stayed behind.** When you scan an
  item's ISBN or UPC and the item has more than one copy, the result card adds
  "Primary copy only — 2 other copies stayed where they are. Scan a copy's own
  label to move it." What gets moved is unchanged. An item with one copy shows
  the same card as before, and so does a scan of a copy's own label, which
  already moves that exact copy.
- **The Shelf Fill help page compares itself to Move correctly.** The old table
  said Move, given a copy's own barcode, moves the primary copy; it moves that
  exact copy. New rows cover an item barcode with several copies, and wishlisted
  items. Move stays a way to relocate one thing. Shelf Fill stays the way to
  fill a shelf in order.

### Fixed

- **Shelf Fill now shelves a wishlisted item it finds while adding.** In rare
  cases, a barcode Shelf Fill did not recognise turned out, during the add, to
  belong to an item on your wishlist. Shelf marked it owned but did not put it
  on the shelf, so it got no location and no position. It is now shelved and
  numbered like any other scan, and its card says it moved from your wishlist.

## [0.88.0] - 2026-11-27

Shelf assumed it owned the root of its host name. Behind a proxy that serves
several apps on one host — `https://home.example/shelf/` — or behind Home
Assistant's ingress, every link, form, script and redirect pointed at `/…` and
left the sub-path, so the app did not work there at all. Shelf can now be
served under a sub-path.

### Added

- **`SHELF_BASE_PATH` serves Shelf under a URL sub-path,** such as `/shelf`.
  Shelf puts the prefix on every link, form, script request, cover, redirect
  and live-progress stream it sends, and Store Mode's offline copy works under
  it too. The proxy in front must **strip** the prefix before forwarding;
  Shelf does not accept the unstripped form. The value may contain letters,
  digits and `. _ ~ - /` only — anything else stops the container at startup
  with a message naming the setting. See *Serving under a sub-path* in the
  configuration docs, which includes an nginx example. Requested in
  [#165](https://github.com/dgahagan/shelf/issues/165) by
  [@FrnchFrgg](https://github.com/FrnchFrgg).
- **The session cookie is scoped to the sub-path,** so other apps on the same
  host never receive it. Signing out under a sub-path also clears a session
  left at the root by the same Shelf before the setting was turned on. A
  cookie of the same name that another app on the host sets at the root does
  not interfere with Shelf's own.

### Changed

- **Nothing changes when the setting is unset.** Pages carry one new empty
  `<meta name="shelf-base">` tag and one small script; every URL is as before.

Home Assistant ingress: the setting is necessary but may not be enough on its
own. Shelf forbids being shown inside a frame (`frame-ancestors 'none'`), and
Home Assistant shows ingress add-ons in a frame of its own page. Opening the
ingress URL in its own tab works. This release deliberately does not relax that
protection; whether ingress needs it is an open question on #165.

## [0.87.0] - 2026-11-27

The navigation bar had grown one tab at a time to ten, and at the narrow end
of a desktop window it no longer fitted. In German and Italian, or with a long
display name, the row pushed your account menu off the right edge of the
screen at widths from 1024 to about 1220 pixels. The bar now groups its tabs
by what they are for, so it fits with room to spare in every language Shelf
ships.

### Changed

- **The navigation bar groups its tabs into two menus.** **Explore** holds
  Series, Music, Periodicals and Stats — the views onto what you own — and
  **Tools** holds Photo Intake and Shelf Fill. Browse, Scan, Store and
  Discover stay as tabs, so the collection and scanning are still one click
  away. Click a menu's name to open it; Escape, a click elsewhere, or moving
  keyboard focus out of it closes it. The menu's name is highlighted while
  you are on one of its pages. A menu's name is only a menu, not a page of
  its own.
- **A menu with only one page available shows that page as a plain tab.**
  With the Standard profile and no photo provider, for example, Tools holds
  only Shelf Fill, so the bar shows **Shelf Fill** as a tab rather than a
  menu with one item. A menu with nothing available does not appear, and
  tabs you hide under Settings → Library leave their menu the same way.
- **On a phone, the ☰ menu lists the same groups under headings,** with a
  divider before and after each group, so the pages that follow a group do not
  read as part of it.
- **The account menu also closes when keyboard focus moves out of it.**

### Fixed

- **The navigation bar no longer pushes the account menu off the screen** at
  widths from 1024 to about 1220 pixels in German and Italian, or with a long
  display name.
- **A long display name now truncates** in the account menu instead of
  widening it without limit.

## [0.86.1] - 2026-11-27

Nothing changes for people who run Shelf. This release is for contributors.
The development tools installed a test-coverage plugin and never used it, so
there was no easy way to see which code no test reaches. There is now one
command that shows it.

### Added

- **`make test-cov` reports test coverage.** It runs the unit tests the same
  way `make test` does, then lists each file in `app/` with the lines that no
  test runs. It only reports: no check fails on a coverage number, and it is
  not part of any gate. See the development guide.

## [0.86.0] - 2026-11-27

Polish books now get their details from Poland's national library. Before,
a 978-83 ISBN went straight to the general sources, which often know little
about Polish editions. The Italian interface also covers the Audiobookshelf
and Hardcover settings now. Both are community contributions, from
[@sudo-rpaisley](https://github.com/sudo-rpaisley) and
[@vjandrea](https://github.com/vjandrea). Separately, the build that makes the
published Docker image is now pinned to exact versions of the tools it uses.

### Added

- **Polish ISBNs (978-83) are looked up in the Biblioteka Narodowa first.**
  Title, subtitle, authors, publisher, year, pages and language come from the
  National Library of Poland's public catalogue, which needs no key. Only a
  record whose ISBN matches exactly is used, because the catalogue's search
  also returns cancelled and related ISBNs. When it has no match or does not
  answer, the scan carries on to Open Library, Hardcover and Google Books as
  before. It supplies no cover art. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#211](https://github.com/dgahagan/shelf/pull/211).
- **The Settings Audiobookshelf and Hardcover cards are translated into
  Italian,** with the messages their sync, import and export actions show.
  Menu paths in the other apps stay as those apps show them, so you can still
  find them there. Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#207](https://github.com/dgahagan/shelf/pull/207).

### Changed

- **The image build uses fixed versions of its tools.** Every GitHub Action
  that builds, tests and publishes Shelf is pinned to an exact commit instead
  of a version tag, which its publisher can move. All build jobs use the same
  Python as the Docker image. Nothing changes for an existing install.
- **Two new `make` targets for contributors.** `make check-workflows` fails
  when an action is not pinned or a job sets its own Python or Node version.
  It runs offline, as part of `make checks-fast`. `make check-actions` asks
  GitHub whether each pinned commit is still what its version tag points at.

## [0.85.0] - 2026-11-25

Shelf's built-in HTTPS certificate is valid for two years, and nothing ever
replaced it. When it ran out, browsers and phones refused to connect, and
the only fix was to find and delete `data/certs/` by hand. Changing
`CERT_SAN` had the same problem: the new name or address was ignored until
you deleted the old certificate. Shelf now renews its own certificate on
start when it is close to expiry or no longer matches `CERT_SAN`.

### Changed

- **Shelf renews its own certificate.** On start, a certificate that Shelf
  generated is replaced when it expires within 30 days or when `CERT_SAN`
  no longer lists the same names and addresses. The log says which, and
  reminds you that devices which trust the old certificate must install the
  new one. Order, upper or lower case and repeated entries in `CERT_SAN` do
  not count as a change.
- **Changing `CERT_SAN` now takes effect on restart.** You no longer need to
  delete `data/certs/` first.
- **Your own certificate is never replaced.** Shelf records which
  certificate it made in a small `cert.sha256` file beside it. A certificate
  from anywhere else, for example one you placed in `data/certs/` yourself,
  is left alone. When such a certificate expires within 30 days, the log
  prints a warning instead of renewing it.
- **An existing certificate is adopted, not replaced.** On the first start
  after upgrading, a certificate generated by an earlier Shelf is adopted
  as Shelf's own if it still matches `CERT_SAN`. It keeps working, and
  devices that already trust it keep trusting it. If you changed `CERT_SAN`
  after that certificate was made, Shelf cannot tell it from one you made
  yourself. It then leaves the certificate alone and prints a `NOTE:` line;
  delete `data/certs/` once and restart to let Shelf manage it from then on.
- **A failed renewal does not break the start.** If renewal fails, the
  existing certificate and key stay exactly as they were, and Shelf keeps
  serving them while they are still valid. It refuses to start only when
  the old certificate has already expired.

## [0.84.1] - 2026-11-25

Every time the container started, it gave every file under `/data` to the
Shelf user again, even when nothing needed fixing. That changed each file's
change time, so backup tools that look for changed files, such as restic,
read all of your covers again after every restart or upgrade. On storage
where the container cannot change ownership, such as NFS with `root_squash`,
it also stopped the container from starting, even though the files were
already owned correctly. It now changes only the files whose owner is wrong.

### Changed

- **Starting the container leaves correctly owned files alone.** A data
  directory that already belongs to UID 1000 is not touched at all, so
  restarts and upgrades no longer make backups re-read every cover. Files
  with the wrong owner or group, for example after a backup was restored as
  root, are still fixed on the next start. Symbolic links are fixed as links,
  and anything they point to outside the data directory is never changed.
- **A clear message when ownership cannot be fixed.** If the container cannot
  give a wrong-owned file to the Shelf user, it stops and says so, naming
  `/data`, UID 1000 and the troubleshooting entry. Before, it stopped with
  only `chown`'s own error.

## [0.84.0] - 2026-11-25

Shelf's translated interface now speaks German, and a server can choose the
language that new users see. The series completeness check also stops
reporting owned volumes as missing when they were catalogued under a different
title, and a desktop webcam now reads barcodes it used to miss. The four
headline changes are community contributions, from
[@samuel-hartenstein](https://github.com/samuel-hartenstein),
[@draarivpatel-ui](https://github.com/draarivpatel-ui) and
[@vjandrea](https://github.com/vjandrea). Testing them on a real collection
led to the smaller fixes beside them.

### Added

- **German.** Everything Shelf translates is now available in German, except
  the four Settings tabs this release translates into Italian. Those show
  English in German for now. Pick Deutsch in the Account dialog, or let a
  browser set to German choose it. The translated interface still needs
  `SHELF_I18N=on`. Contributed by
  [@samuel-hartenstein](https://github.com/samuel-hartenstein) in
  [#204](https://github.com/dgahagan/shelf/pull/204).
- **`SHELF_DEFAULT_LANGUAGE` sets the language for users who have not picked
  one** and whose browser asks for none that Shelf has (`de`, `it` or
  `zh_Hans`). A user's own choice still wins, then the browser's language.
  Unset, nothing changes, and Shelf falls back to English. An unknown value is
  ignored. Contributed by
  [@samuel-hartenstein](https://github.com/samuel-hartenstein) in
  [#204](https://github.com/dgahagan/shelf/pull/204).
- **The Settings Features, Tags, Users and Data tabs are translated into
  Italian,** including the messages that their actions and the CSV import
  show. CSV column names and values stay in English, so a file exported in
  one language imports in any other. Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#201](https://github.com/dgahagan/shelf/pull/201).

### Changed

- **Desktop and laptop webcams scan with the same engine as iPhones.** On a
  computer whose main pointer is a mouse or touchpad, the camera scanner now
  uses ZXing. ZXing asks for a 1080p picture and reads the whole frame. The
  previous engine opened most webcams at 640×480 and read only a small box,
  so it rarely read an EAN-13 through a fixed-focus lens. Android phones and
  tablets keep the engine they had. The scan frame on a desktop is now the
  full width of the video, as it is on iOS. Contributed by
  [@samuel-hartenstein](https://github.com/samuel-hartenstein) in
  [#202](https://github.com/dgahagan/shelf/pull/202).
- **The series completeness check finds a volume by its position.** Before,
  a volume had to match Hardcover's book ID or its exact title. A volume
  added by ISBN scan, by CSV, or as a translated edition matched neither, so
  it was reported missing although you own it. Now, when neither matches,
  Shelf uses the series position you gave the volume. A volume already matched
  to one book cannot fill a second position, whatever order Hardcover lists
  the books in. An owned volume at a position, such as an omnibus shelved at
  #1, counts for that position even beside an unowned single edition. Titles
  also match across curly and straight apostrophes, so `Ender’s Game` is
  Hardcover's `Ender's Game`. Series you have checked before can show fewer
  missing volumes afterwards. Contributed by
  [@draarivpatel-ui](https://github.com/draarivpatel-ui) in
  [#200](https://github.com/dgahagan/shelf/pull/200), fixing
  [#166](https://github.com/dgahagan/shelf/issues/166).
- **A series check says how many volumes are on your wishlist.** Before, it
  said "you have them all!" when nothing was missing, even when most of the
  volumes were only wishlisted. Now it reads "you have them all!" only when
  you own every volume. Otherwise it reads "none missing;" and gives the
  number on your wishlist.
- **The Settings Features tab's buttons and confirm questions are
  translated:** Apply, Current, Turn off and Turn on, in Italian and German.

### Fixed

- **`SHELF_I18N` and `SHELF_DEFAULT_LANGUAGE` set in `.env` now reach the
  container** when you use the bundled `docker-compose.yml`. Before, the
  compose file passed neither variable through, so the translated interface
  stayed off.

## [0.83.0] - 2026-11-25

The Docker image had no health check, though Shelf has had a `/health`
endpoint for exactly that purpose. `docker ps` showed only `Up`, so a container
whose server had hung, or whose database would not open, looked the same as a
working one to Compose, Portainer and uptime monitors. The image now checks
itself.

### Added

- **The Docker image reports its health.** Every 30 seconds it asks `/health`,
  which opens the database. Three failures in a row mark the container
  `unhealthy` in `docker ps`, and Compose `depends_on: condition:
  service_healthy` can now wait for it. The check follows `SHELF_TLS` and
  `SHELF_PORT` on its own, so nothing needs configuring. It talks to Shelf
  directly inside the container, so an `HTTP_PROXY` set for outbound lookups
  does not affect it. A Compose `healthcheck:` block changes or disables it. Docker does not restart a
  container for being unhealthy. Nothing changes for an existing install
  beyond the new status.

### Changed

- **Passing health checks leave no line in the container log.** A check every
  30 seconds would otherwise add almost 3,000 lines a day. A failing check
  still logs its `GET /health` 503, and so does every other request.

## [0.82.3] - 2026-11-24

The Docker image was built on `python:3.12-slim` by tag, and a tag is a
pointer its publisher can move. Two builds of the same Shelf release could
therefore sit on different operating-system and Python layers, and nothing
recorded which one shipped. Every other input to the published image was
already pinned. This release pins the base too, so a Shelf version names
exactly one image.

### Changed

- **The Docker image builds from a base image pinned by digest.** The
  `python:3.12-slim` tag stays in the Dockerfile as a label; the digest is
  what Docker uses. It covers every platform the image is published for. The
  pin does not stop security updates: each release checks it against the
  tag's current image and moves it forward first, so a release still ships
  the newest base. Nothing changes for an existing install.
- **Two new `make` targets for contributors building the image themselves.**
  `make pin-base` moves the pin to the tag's current image, and
  `make check-base-image` fails when the pin is out of date. The check needs
  Docker Hub, so it runs before a release, not on pull requests. The
  pull-request checklist names the checks a contributor should run.

## [0.82.2] - 2026-11-24

Scanning a video game often filed the wrong game. Shelf sent IGDB the
barcode's whole product title, or a shortened piece of it, and took IGDB's
first answer. A *Grand Theft Auto: Vice City* barcode could become *Grand
Theft Auto V*, and *Call of Duty: Black Ops III* could become plain *Call of
Duty*. On a test set of 40 real game barcodes, 17 were filed as the wrong
game. Shelf now takes an IGDB record only when its whole title matches the
barcode's, and files the game under its barcode title otherwise. On the same
40 barcodes, run live, none was filed wrong. This release also carries more
of the interface in Italian from [@vjandrea](https://github.com/vjandrea).

### Added

- **Duplicates, Logs, Share, the feature-off pages and the Settings Library
  tab are translated into Italian.** Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#199](https://github.com/dgahagan/shelf/pull/199).

### Changed

- **A game scan files an IGDB record only when its title matches the
  barcode's.** Shelf searches IGDB for the barcode's title, and again with
  the brand, platform and "game" words removed, and looks at up to ten
  results for each search. Small differences in punctuation, "&" for "and",
  and Roman numerals ("Black Ops 3" and "Black Ops III") still match. A close
  but different game does not. Reported by
  [@LocalBoomer](https://github.com/LocalBoomer) in
  [#191](https://github.com/dgahagan/shelf/issues/191).
- **When no IGDB title matches, the game is added with its barcode title
  only,** and the card says "no IGDB match for this barcode". This is
  deliberate: a game with no metadata is easy to spot and fix with the game
  search, and a wrong game is not. Some barcodes whose product title carries
  extra words ("Mario Kart 8 Deluxe racing video game") are now added this
  way where Shelf used to guess.
- **Choosing a platform before you scan a game limits the IGDB search to
  that platform.** Shelf no longer falls back to every platform, so a Wii
  scan cannot pick up the DS game of the same name. With no platform chosen,
  Shelf searches every platform, as before.
- **A game scan no longer shortens the barcode's title** to find a match.
  Film scans still do.

## [0.82.1] - 2026-11-23

When a metadata provider failed with a server error, Shelf said the book was
"not found". A scan during a Google Books outage looked exactly like a book no
catalogue knew, so people added it by hand or gave up on a book that would have
been found a minute later. Shelf now says which provider failed and that the
miss may not be genuine. This release also carries two Audiobookshelf sync
fixes from [@litong5969](https://github.com/litong5969) and more of the
interface in Italian from [@vjandrea](https://github.com/vjandrea).

### Added

- **Home, Stats, Wrap-up, Valuation, Labels, Trash and Audits are translated
  into Italian,** including the messages their actions show. Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#198](https://github.com/dgahagan/shelf/pull/198).

### Changed

- **A provider server error is no longer reported as "not found".** When a
  provider answers with a 5xx error, the scan card names it, for example
  "Google Books returned an error — this may not be a genuine miss", and its
  badge reads **try again**. The manual-add form and the preview cover stay on
  the card, so you can still add the item by hand. Title search, the game and
  film searches, and the cover picker show the same notice. Reported by
  [@smellychunks](https://github.com/smellychunks) in
  [#190](https://github.com/dgahagan/shelf/issues/190).
- **Recent scans records a provider outage as `error`, not `not_found`.**
  Add by ISBN does the same.
- **The connectivity card now means only that Shelf could not reach the
  provider.** A provider that answered with an error gets the card above
  instead.
- **The server log says why an ISBN lookup found nothing.** One line names
  each source, its answer and its HTTP status. It is a WARNING when a source
  failed and an INFO line when every source was a genuine miss.
- **Audiobookshelf series group as one.** The sync stored the ABS display
  string, "Name #6", as the series name, so every volume became a series of
  its own. The name and the number are now stored separately (the first
  series when ABS lists several). Items synced before are repaired by the
  next sync. A series position you set by hand is kept when the ABS series
  carries no number. Contributed by [@litong5969](https://github.com/litong5969)
  in [#196](https://github.com/dgahagan/shelf/pull/196).

### Fixed

- **Audiobookshelf no longer links unrelated books with non-Latin titles.**
  The title match behind auto-linking (also used by the Audible import's
  print-copy links) kept only a-z and 0-9. Chinese, Japanese, Korean,
  Cyrillic and Greek titles all became empty, or only their digits, and were
  linked to each other wherever the author check allowed. Titles now keep
  letters of every script, and a title with no letters never title-matches.
  Links the old match already made are not removed; unlink them by hand.
  Contributed by [@litong5969](https://github.com/litong5969) in
  [#197](https://github.com/dgahagan/shelf/pull/197).
- **A server error from MusicBrainz, Audnexus, LibraryThing or IGDB is
  reported the same way as any other provider's,** instead of each client's
  own wording or a silent miss. LibraryThing's old "LibraryThing unavailable"
  message is gone.

## [0.82.0] - 2026-11-23

On a phone, a barcode typed into Scan could not be sent. The field had no
button of its own, and the keyboard's action key read "Next" and moved on to
another field. Only a physical Enter key worked. Scan and Shelf Fill now have
a visible **Scan** button beside the barcode field. This release also carries
two community translations: Series, Upcoming, Discover, Music and Periodicals
in Italian, from [@vjandrea](https://github.com/vjandrea), and six more areas
in Simplified Chinese, from [@litong5969](https://github.com/litong5969).

### Added

- **A Scan button beside the barcode field, on Scan and Shelf Fill.** Type a
  code and tap it to send it. On a phone this is the way to send a typed code.
  Enter, a USB or Bluetooth scanner, and the camera work as before. In a
  narrow column the button wraps below the field. Reported by
  [@MartinZwolle](https://github.com/MartinZwolle) in
  [#194](https://github.com/dgahagan/shelf/issues/194).
- **Series, Upcoming, Discover, Music and Periodicals are translated into
  Italian,** including the messages the Series and Hardcover actions show.
  Contributed by [@vjandrea](https://github.com/vjandrea) in
  [#192](https://github.com/dgahagan/shelf/pull/192).
- **The item page, item edit, Scan, Photo Intake, Shelf Fill and Store Mode
  are translated into Simplified Chinese.** Contributed by
  [@litong5969](https://github.com/litong5969) in
  [#189](https://github.com/dgahagan/shelf/pull/189).

### Changed

- **Phone keyboards are asked for a "Go" key on both barcode fields.** On
  Gboard the action key becomes a Go arrow that sends the code. Other
  keyboards may ignore the request; the button works either way.
- **On desktop, the Scan barcode field is narrower** to make room for the
  button. A full 13-digit ISBN scrolls by one digit while you type it.

### Fixed

- **Shelf Fill clears its barcode field after each scan.** A typed code used
  to stay in the field after it was filed, so the next code had to be typed
  over it. The field is now emptied and keeps focus, as on Scan. A scan
  refused because no shelf is chosen keeps the code for the retry.

## [0.81.1] - 2026-11-15

This release changes nothing in the app. It fixes a contributor check. Since
0.81.0, every dependency is pinned with the hashes of its files. The check that
the locks are current compared only versions, not those hashes. A missing or
mistyped hash could pass it and then break the arm64 image build when a
release was tagged. The check now compares the hashes too, and `make lock` repairs them.

### Changed

- **For contributors:** `make check-lock` now checks the `--hash=` lines in
  the dependency locks as well as the versions, and `make lock` repairs a bad
  hash. A pull request can now fail `check-lock` when PyPI adds a file to a
  version that is already pinned, even if the pull request changed no
  dependency. Run `make lock` and commit the result.

## [0.81.0] - 2026-11-14

Shelf's image was published for x86-64 only, so a Raspberry Pi or another
ARM64 machine had to build it from source. It is now published for both, a
community contribution from [@Chrisser73](https://github.com/Chrisser73). This
release also locks every dependency, so the packages inside an image no
longer depend on the day it was built.

### Added

- **The Docker image is now published for `linux/arm64` as well as
  `linux/amd64`.** A Raspberry Pi or another ARM64 device can pull
  `dangahagan/shelf` directly instead of building the image locally. The same
  tag serves both; Docker picks the right one. Contributed by
  [@Chrisser73](https://github.com/Chrisser73) in
  [#186](https://github.com/dgahagan/shelf/pull/186).

### Changed

- **Every dependency is now installed from a hash-checked lock.** The image
  build installs all packages, direct and indirect, at pinned versions whose
  hashes must match, so two builds of the same tag get the same packages, and
  `make check-deps` audits exactly that set. A from-source install is
  hash-checked too and needs Python 3.12 or later. Contributors change
  dependencies in `requirements.in` / `requirements-dev.in` and run
  `make lock`.

## [0.80.0] - 2026-11-13

An audiobook bought on Audible has an ASIN but usually no ISBN, and Shelf could
only look up covers and details by ISBN. Audiobooks from a Libation or
audible-cli import therefore often arrived without a cover, and Retry answered
"No ISBN". Shelf now asks the Audible catalogue, through the public Audnexus
service, for an audiobook's cover and details by its ASIN. This release also
translates Photo Intake, Shelf Fill and Store Mode into Italian, a community
contribution from [@vjandrea](https://github.com/vjandrea).

### Added

- **Audiobooks with an ASIN get their cover from the Audible catalogue.** When
  a Libation or audible-cli import has "Fetch covers" ticked, the cover queue
  looks up each new audiobook by its ASIN. The startup retry and Retry Missing
  Covers in Settings do the same. A cover found by its ASIN is the edition you
  bought, so Shelf tries it before the ISBN sources. An audiobook without an
  ASIN, and any item that is not an audiobook, is looked up exactly as before.
- **Retry ASIN on an audiobook with no ISBN.** The item page offers "Retry
  ASIN" where it used to offer nothing, and Find cover shows the Audible
  cover first, labelled "Audible · ASIN match". The Cover Review queue shows
  the same tile when you search.
- **Fill details from Audible.** A button on an audiobook page that has an ASIN
  fills its empty fields from the catalogue: subtitle, authors, narrator,
  publisher, year, duration, synopsis and series. It never overwrites a value
  you have set, and it never sets the ISBN. Audible's ISBN identifies a
  different edition, and storing it would make a scan of that edition look
  like this audiobook. To replace a value, use Edit.
- **Audible marketplace setting** (Settings → Library). Audible sells some
  titles in only one marketplace. If your audiobooks come from the UK or
  German store, choose that marketplace, or those titles are reported as "not
  in the Audible catalogue". The default is the United States.
- **Photo Intake, Shelf Fill and Store Mode are translated into Italian.** This
  covers the photo, tiling and result states of Photo Intake, the Shelf Fill
  result and summary cards, and Store Mode. Titles
  you queued in Store Mode are your own data and stay as written. Contributed
  by [@vjandrea](https://github.com/vjandrea) in
  [#185](https://github.com/dgahagan/shelf/pull/185).

### Changed

- **The Cover Review card no longer says "No covers found" before you search.**
  The queue does not search when a card opens, because each Skip would then
  cost a provider request. The card now asks you to type in the search box.

Not included, on purpose: adding an audiobook by typing its ASIN, and
searching the Audible catalogue by title. Audnexus looks books up by ASIN only.
To add one, add it by title, set its ASIN in Edit, then use Fill details from
Audible.

## [0.79.1] - 2026-11-13

Three things were out of step. Linking an audiobook or ebook to its print copy
in Related Media left the item's "Also available as" links stale until you
reloaded the page. A brief Open Library outage could turn a scan into an error
page instead of trying the next source. And a reading-app import could store a
date that does not exist. This release fixes all three. The Related Media fix
is a community contribution from
[@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Fixed

- **"Also available as" updates immediately when you link or unlink another
  format in Related Media.** Adding the first format or removing the last no
  longer needs a page reload, and the links keep your Series or Stats back
  destination. Only formats appear there: a link marked Related or Adaptation
  stays in the Related Media panel, as before. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#184](https://github.com/dgahagan/shelf/pull/184).
- **A scan or title search no longer fails with an error page when Open
  Library drops the connection mid-reply or redirects in a loop.** The lookup
  falls through to the next source instead.
- **Importing a reading-app CSV no longer stores an impossible date.** A date
  such as `2023/13/45` is left blank instead of being saved as a finished or
  acquired date.

## [0.79.0] - 2026-11-12

In a translated interface, Scan was still in English: the mode tabs, the
form, and every card a scan returns. Scan is the page you use most when
adding to a collection, so an Italian interface stopped being Italian at the
point you used it most. This release translates Scan into Italian. It is a
community contribution from [@vjandrea](https://github.com/vjandrea), the
fourth area of the translated interface.

### Added

- **The Scan page is translated into Italian.** This covers the eight modes
  and their descriptions, the camera, and the location, borrower, platform,
  tag and status controls. It also covers title search, Add by hand, the
  periodical card, and every result card and message a scan returns (add,
  lend, return, move, inventory, lookup and quick rate). The labels follow the
  mode and the media type, as they do in English: Move asks for the
  destination location, and a video game asks for its UPC. The loan wording
  is "In prestito presso", here and in Browse's loan tooltip. That form reads
  correctly before any borrower name. Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#183](https://github.com/dgahagan/shelf/pull/183).

## [0.78.3] - 2026-11-12

The keyboard-shortcuts help was broken in a translated interface: in Italian
or Chinese the `?` button, the close button and the backdrop all did nothing.
Separately, Shelf's single-key shortcuts also fired while Ctrl, Cmd or Alt was
held, so Ctrl+F opened Browse's filters instead of the browser's find bar.
This release fixes both, and tidies how the help looks on screen.

### Fixed

- **The keyboard-shortcuts `?` button now works in Italian and Chinese.**
  Before, in a translated interface the button did nothing, and the help's
  close button and its backdrop did nothing either — the list could only be
  opened with the `?` key and closed with Escape. All three now work in every
  language.
- **Keyboard shortcuts no longer fire while Ctrl, Cmd or Alt is held.**
  Ctrl/Cmd+F (find in page), Ctrl+S, Ctrl+B and similar browser shortcuts
  reach the browser again instead of toggling Browse's filters or jumping to
  Scan or Browse. The plain keys work exactly as before.
- **The keyboard-shortcuts help now opens in the middle of the screen.**
  Before, it opened in the top-left corner on a desktop, and on a phone its
  right edge ran off the screen. It is now centred, and it fits a phone
  screen with a margin on both sides.

## [0.78.2] - 2026-11-11

Shelf upgrades its database at startup, and it skips a few upgrade steps on
purpose when a later step will create the table they touch. The check for
those deliberate skips was too loose: an upgrade step with a mistyped table
name could be marked as done without ever running. This release makes that
check exact. No upgrade that has shipped is affected, and nothing in your
collection changes.

### Fixed

- **A database upgrade step with a mistyped table name now stops startup
  with an error.** Before, a step naming `tag` instead of `tags` was quietly
  recorded as applied, and the column it should have added was missing for
  good. It now fails loudly, so the mistake is caught before a release
  instead of after. Every upgrade step that has shipped behaves exactly as it
  did.

## [0.78.1] - 2026-11-11

The insurance valuation report overstated a collection that held anything you
had valued at 0: it filled each of those in with the collection's average
price. This release counts them at $0.00. It also refuses search and log
requests that ask for an unlimited or absurd page, which could return the
whole catalogue in one response or fail with a server error.

### Added

- **You can check that a Shelf image was built from this repository.** Every
  Docker image from 0.78.0 on is published with a signed build provenance
  attestation. The README and the Docker Hub page now say so and give the
  command that verifies it:
  `gh attestation verify oci://index.docker.io/dangahagan/shelf:X.Y.Z --repo dgahagan/shelf`.

### Fixed

- **The valuation report no longer adds a price to an item you valued at 0.**
  An item whose value you set to 0 was counted as unpriced, so the report
  added the collection's average price for it and the total came out too
  high. It now counts as priced at $0.00 and shows that figure in its row.

- **Browse search no longer answers a request for an unlimited page.**
  A hand-built `/api/search` request could ask for every item at once with
  `per_page=-1` or a huge page size. The page size must now be between 1 and
  200, and anything outside that gets a 422. An absurdly large page number on
  Browse search or the Logs page now gets a 422 too, instead of a server
  error.

## [0.78.0] - 2026-11-10

Items that were never filed under a location could not be picked out in
Browse, so there was no way to find them and move them in bulk. The Location
filter now offers **No location**. This release also fixes two ways to add or
scan an item that went wrong: adding a video game with no platform could add a
second copy, and typing certain titles in the scan box failed with a server
error. It carries two community contributions: the Browse filter from
[@larsvilhuber](https://github.com/larsvilhuber), and the item edit page
translated into Italian from [@vjandrea](https://github.com/vjandrea).

### Added

- **Browse can filter to items with no location.** The Location filter now
  lists **No location**, with a count, whenever some item has none. Pick it to
  find the items that were never filed, then move them with the bulk **Move**.
  The user guide already described this option; it was missing. A bookmarked
  `?location_filter=none` works too. Contributed by
  [@larsvilhuber](https://github.com/larsvilhuber) in
  [#182](https://github.com/dgahagan/shelf/pull/182).
- **The item edit page and manual add are translated into Italian**: the edit
  sections and their fields, the validation messages, the camera scanners, the
  manual add form, the book, game, DVD and Hardcover search results, and the
  messages those adds return. Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#181](https://github.com/dgahagan/shelf/pull/181).
- **The Docker image carries a signed build provenance attestation**, so you
  can check that an image was built from this repository by its own release
  workflow:
  `gh attestation verify oci://index.docker.io/dangahagan/shelf:0.78.0 --repo dgahagan/shelf`.

### Changed

- **Adding the same video game twice with no platform now reports it as
  already in your collection**, instead of adding a second copy. A game with no
  platform and the same game on a named platform are still two separate items,
  in either order. Copies already added twice this way stay as they are;
  nothing merges them for you.

### Fixed

- **Typing a title that looks like an ISBN-10 with an `X` in the middle**, such
  as `X209912345`, in the scan box no longer fails with a server error. It is
  treated as a title search.

## [0.77.0] - 2026-11-10

Store Mode could tell you to put a book back that you meant to buy. After a
sync, a book that was only on your wishlist could show as Owned, and a book
scanned by its 10-digit ISBN stayed in the sync queue for good, sent again on
every sync. Store Mode now trusts what Shelf says about each book, and the
verdict card changes to that answer as soon as an online scan syncs. This
release also carries four community contributions. Two are from
[@litong5969](https://github.com/litong5969): Chinese ISBNs looked up in NeoDB,
and Browse translated into Simplified Chinese. Two are from
[@vjandrea](https://github.com/vjandrea): the item page translated into
Italian, and support for regional and script variants of a language.

### Added

- **Chinese ISBNs are looked up in NeoDB first.** An ISBN in a Chinese-language
  group (978-7 mainland China; 978-957, 978-986 and 978-626 Taiwan; 978-962 and
  978-988 Hong Kong) is now checked against [NeoDB](https://neodb.social)'s public
  catalogue before Open Library, Hardcover and Google Books, which mostly knew
  these books only by an English or pinyin title. It needs no API key. Title,
  subtitle, authors, publisher, year, page count, description and a cover are
  filled in, in the book's own script. Series are not, because NeoDB's series
  field is the publisher's collection. A book NeoDB does not hold falls through
  to the other sources as before.
  Contributed by [@litong5969](https://github.com/litong5969) in
  [#179](https://github.com/dgahagan/shelf/pull/179).
- **The item page is translated into Italian**: details, copies, tags,
  reading status, related media and cover search, plus the messages those
  panels return. Contributed by [@vjandrea](https://github.com/vjandrea) in
  [#176](https://github.com/dgahagan/shelf/pull/176).
- **Browse is translated into Simplified Chinese**, as is the Audible import
  label. Contributed by [@litong5969](https://github.com/litong5969) in
  [#178](https://github.com/dgahagan/shelf/pull/178).

### Changed

- **A translation can now ship as a regional or script variant**, such as
  `zh_Hans` or `pt_BR`, and the browser's language is matched to it: `zh-CN`
  finds Simplified Chinese, and `zh-TW` or `zh-HK` will find Traditional
  Chinese once it ships. Simplified Chinese moved from `zh` to `zh_Hans`; a
  saved choice of `zh` still resolves to it. Contributed by
  [@vjandrea](https://github.com/vjandrea) in
  [#177](https://github.com/dgahagan/shelf/pull/177).

### Fixed

- **Store Mode no longer shows a wishlisted book as Owned after a sync.** The
  sync now reports each book's real ownership, and the verdict card updates
  to Shelf's answer as soon as an online scan syncs.
- **An ISBN-10 scanned in Store Mode leaves the queue once it syncs.** It used
  to stay queued and be sent again on every sync.
- **A Store Mode queue longer than 50 scans syncs in one go**, in batches,
  instead of needing a tap per 50.
- **Two syncs adding the same book at once no longer fail.** The one that
  loses answers with the book the other added.

## [0.76.0] - 2026-11-09

An Audible library lived outside Shelf. The only way in was through
Audiobookshelf, and only for titles you had downloaded, so a purchase you had
not downloaded was missing and an audiobook bought alongside a paperback never
met it. Shelf now imports an Audible library export directly, keeps each
audiobook's ASIN (Audible's product id), and links each audiobook to the print
copy you already own. This release also carries three community contributions:
French ISBNs looked up in the Bibliothèque nationale de France, by
[@larsvilhuber](https://github.com/larsvilhuber); Browse translated into
Italian, by [@vjandrea](https://github.com/vjandrea); and the page shell in
Simplified Chinese, by [@litong5969](https://github.com/litong5969).

### Added

- **Import your Audible library.** Under Settings → Data → Import, upload an
  export from [audible-cli](https://github.com/mkb79/audible-cli)
  (`audible library export`, tab- or comma-separated) or
  [Libation](https://github.com/rmcrackan/Libation) (CSV, including the
  semicolon-separated files a German or Italian computer writes). Shelf detects
  which tool wrote the file. Each title becomes an audiobook with its narrators,
  length, description, publication year, first series and its position, and
  ASIN. Finished titles are marked read, and an audible-cli title you are partway
  through is marked reading. Shelf never signs in to Audible.
- **Re-importing adds nothing twice.** A title whose ASIN you already have is
  skipped. An audiobook you already have with no ASIN, such as one synced from
  Audiobookshelf, is matched on title and author instead and **gains the ASIN**,
  even in Skip mode. The summary says how many were matched that way.
- **The print copy shows the audiobook.** After an import, a print book with the
  same title and first author shows **Also available as: Audiobook**.
- **Listening history is not ownership.** Libation titles marked Audible Plus or
  absent from last scan import as not owned and never go on the wishlist.
  Podcast episodes are refused row by row, with a line naming each one.
- **Covers from audible-cli.** Its cover link is fetched as the cover when Fetch
  covers is ticked. Libation exports no cover link, so its rows get no cover
  from the import.
- **The ASIN where you look for it.** It shows under an audiobook's Integration
  IDs, Browse search finds it, and you can set, change or clear it on an
  audiobook's edit form. A malformed one is refused with the rule it broke, and
  nothing is saved. Merging two items keeps it, and the portable archive
  carries it.
- **"Audible import" in Browse's Source filter**, so you can see everything an
  import created.
- **French ISBNs are looked up in the BnF first.** An ISBN that starts 978-2 or
  979-10 is now checked against the Bibliothèque nationale de France catalogue
  before Open Library, Hardcover and Google Books. It needs no API key, so a
  French book still resolves when Google Books is rate-limiting a shared
  connection. Title, subtitle, author, publisher, year, page count and language
  are filled in. Series are not, because BnF records do not separate a real
  series from a publisher's collection. Quebec and Belgian books in the same
  group that BnF does not hold fall through to the other sources as before.
  Contributed by [@larsvilhuber](https://github.com/larsvilhuber) in
  [#173](https://github.com/dgahagan/shelf/pull/173).
- **Browse speaks Italian too.** The translated interface now covers Browse:
  its filters and their counts, sorting, the bulk action bar, the grid and list
  views and the filter chips. It is still behind `SHELF_I18N=on`.
  Contributed by [@vjandrea](https://github.com/vjandrea) in
  [#175](https://github.com/dgahagan/shelf/pull/175).
- **Shelf speaks Simplified Chinese, starting with the page shell.** The
  navigation, sign-in, first-run setup and the Account dialog are translated,
  and 简体中文 appears under Account → Profile → Language. The rest of the interface
  stays in English for now, and the translation is behind `SHELF_I18N=on` like
  Italian. Contributed by [@litong5969](https://github.com/litong5969) in
  [#171](https://github.com/dgahagan/shelf/pull/171).

### Changed

- **Audiobookshelf sync records the ASIN, and no longer treats it as an ISBN.**
  An Audiobookshelf item whose record carries an ASIN gains it in Shelf, so the
  first sync after upgrading may count those items as **Updated**. Later syncs
  count them as Unchanged again. If Audiobookshelf has no ASINs, which depends on
  its metadata provider, nothing changes. An item that has only an ASIN now
  syncs without an ISBN, instead of logging the ASIN as an invalid ISBN. An ASIN
  you set yourself, or one an import stamped, is kept when Audiobookshelf has
  none.
- **The Related media panel says what Shelf links by itself.** It used to say
  Shelf never links formats by title, but Shelf did, and an Audible import now
  does too. It now says that an audiobook or ebook is linked to its print copy
  when the title and first author match.
- **An item's footer names its source the way Browse does.** "via
  audible_import" now reads "via Audible import", and "via openlibrary" reads
  "via Open Library".

**Deliberately not in this release:** no "open on Audible" link, because an
ASIN does not say which Audible marketplace it belongs to, and a link to the
wrong one is a dead page. Shelf's own CSV export does not carry the ASIN, just
as it does not carry the narrator or length; the portable archive is the
lossless copy.

## [0.75.0] - 2026-11-02

A wishlist said what you wanted but not where to get it. Finding a copy meant
leaving Shelf, searching a store by hand and retyping the ISBN. Wishlisted books
and the missing volumes of a series can now carry Bookshop.org and Amazon links,
built from the book's own ISBN and tagged with **your** affiliate ids, never
Shelf's. This release also carries the first step of a translated interface,
contributed by [@vjandrea](https://github.com/vjandrea): the page shell in
Italian.

### Added

- **Buy links on wishlisted books.** A wishlisted book, audiobook, ebook, comic
  or manga shows **Buy: Bookshop.org · Amazon** under its title. A 978 ISBN
  links straight to the edition on both stores. A 979 ISBN, which Amazon's
  product pages cannot take, links to the Bookshop.org edition and to an Amazon
  search. A book with no ISBN gets a title-and-author search on both. Every
  link opens in a new tab and is marked as sponsored.
- **Buy links on a series card's missing volumes.** After **Check
  completeness**, each volume Hardcover lists and you do not hold carries the
  same two links, so a gap in a series is one tap from a copy.
- **A Buy links card under Settings → Library.** Enter a Bookshop.org affiliate
  id and an Amazon Associates tag, and choose each store's site: Bookshop.org US
  or UK, and ten Amazon marketplaces. Each store is independent. Leave a field
  blank and that store's links disappear. A malformed id or tag is refused with
  the rule it broke, and nothing is saved.
- **A disclosure line beside every set of links** says they are affiliate
  links carrying your own tags. It adds that Bookshop.org supports independent
  bookstores when a Bookshop.org link is shown.
- **The Settings card says who gets paid.** The links pay you, through your own
  affiliate accounts, and Shelf earns nothing. A Bookshop.org search link (a
  book with no ISBN) pays nobody.
- **Shelf starts to speak Italian, starting with the page shell.** The
  navigation, sign-in, first-run setup and the Account dialog are translated.
  Each user picks a language under Account → Profile → Language. The default,
  Automatic, follows the browser, so an Italian browser gets Italian with no
  setup. The feature pages are still in English and follow in later releases,
  so for now the translation is off unless `SHELF_I18N=on` is set in `.env`.
  Contributed by [@vjandrea](https://github.com/vjandrea) in
  [#164](https://github.com/dgahagan/shelf/pull/164).

### Changed

- **Buy links are a feature you can switch off.** They appear under Settings →
  Features. On upgrade they start **off** where Valuation is off, so an install
  set up with the Standard or Minimal profile does not gain a new feature
  overnight, and stay on elsewhere. Nothing shows anyway until you enter a tag.
- **A series card's missing rows wrap on a phone.** On a narrow screen the store
  links and **+ Wishlist** move to a second line, so the volume's title stays
  readable.

Buy links deliberately stop at books. Games and discs wait for a store whose
links fit a UPC. Links are not shown on the public share page, on
**Upcoming**, in Store Mode or on owned items. Shelf records no clicks and
makes no call to either store: your browser does, when you follow a link.

## [0.74.1] - 2026-10-30

The Duplicates page showed a group of any size, but **Not duplicates** worked
only up to 50 records. A larger group still offered the button. Pressing it
only ever produced "Too many records in one group", and nothing on the page
explained why.

### Fixed

- **Not duplicates now works on a group of up to 200 records**, up from 50
  ([#163](https://github.com/dgahagan/shelf/issues/163)).

### Changed

- **A group larger than 200 records says it cannot be dismissed**, in place of
  a button that could only fail. Merge and **Link instead** still work on it.
  The limit is deliberate. Shelf keeps one row for every pair in a dismissed
  group and reads all of them each time the Duplicates page opens. A group that
  large is almost always an import that gave many records the same title, and
  merging is the way to clear it.

## [0.74.0] - 2026-10-29

Shelf had no way for a dashboard to read it. Home Assistant, Homepage or
a script on your network could only see your collection by signing in as a
person, with a password and that person's full rights. This release adds
**read-only API tokens** and one JSON document, `GET /api/v1/stats`, with
tested recipes for Homepage and Home Assistant.

### Added

- **API tokens, from the account menu.** Under **Profile and password** →
  **API tokens**, any user can create a named token, copy it, see when each
  one was last used, and revoke it. The token is shown once, when you create
  it, and Shelf keeps only its hash. If the browser blocks the clipboard
  (common on a self-signed certificate), Copy selects the token so you can
  copy it by hand. Each user can have up to 25.
- **Read-only, and never above viewer.** A token works only for `GET`
  requests under `/api/v1/`. It always acts with the **viewer** role, even
  when an admin made it, so it can never download a backup or change a
  setting. Anywhere else in Shelf it is ignored, as if no credential was
  sent.
- **`GET /api/v1/stats`.** One document with item counts (total, owned,
  wishlist, per media type), open and overdue loans, collection value and
  currency, and the count and date of upcoming releases. A section whose
  feature is turned off is `null`, never missing, so a dashboard template does
  not break when you turn Lending or Valuation off. The field names are a
  contract: later releases may add fields but will not rename or remove
  these.
- **Admins see every token.** Settings → **Users** lists every user's tokens
  and can revoke any of them, so a leaked token can be stopped without its
  owner.
- **Homelab integration guide.** A new docs page has a Homepage `customapi`
  widget and a Home Assistant `rest` sensor set, including an overdue-loan
  automation. Each was checked against a running Homepage and Home Assistant
  with a self-signed Shelf. When a token is revoked, both dashboards show it as
  unavailable rather than keeping an old number.

### Changed

- **API tokens are a new feature in Settings → Features, and an upgrade
  leaves it off.** An admin turns it on. A new install with the Everything
  profile has it on. While it is off, `/api/v1/` answers `403` and the token
  screens are hidden. Tokens you already made are kept, and they work again
  when it is turned back on.
- **A token has its own rate limit.** Each token gets its own 60 requests a
  minute, so a dashboard that polls too often slows only itself, not the
  browser behind the same proxy. A request with a wrong token counts against
  the sender's IP address.

Some things it deliberately does not do: a token cannot write anything, and
there is no scan-by-API yet. Tokens have no expiry date, because a dashboard
that dies silently on a forgotten date is worse than a token you revoke. A
token cannot be renamed; revoke it and make a new one. A database backup
keeps your tokens (as hashes), but a portable archive does not, so an install
restored from an archive starts with no tokens.

## [0.73.0] - 2026-10-25

Shelf could tell you which volumes of a series you were missing, but not that a
new one had been announced. Unless you kept checking Hardcover yourself, you
found out about a new book in a series you collect after it was already out.
This release adds a **release radar**: watch a series, and Shelf checks
Hardcover once a day and tells you when a new volume is announced and again in
its release week.

### Added

- **Watch a series for new volumes.** Each card on the Series page has a
  **Watch for new volumes** button for editors, and the page header has **Watch
  all complete series**, which watches every series whose last completeness
  check found nothing missing. A watched series that Hardcover cannot find says
  **Not found on Hardcover** on its card, so the watch does not fail silently.
  Nothing is watched automatically.
- **Upcoming releases.** A new page, linked from the Series page header, lists
  the announced volumes in the series you watch. It shows the soonest first and
  undated announcements last, as "announced — date TBA". From each row, editors
  can **+ Wishlist** the book, **Dismiss** the announcement, or **Stop
  watching** the series. A volume you already own or have wishlisted is not
  shown. When nothing is found, the page says so, and says that this is not the
  same as nothing coming: Hardcover may not list a volume yet.
- **A daily release digest.** When a notification URL is set (Settings →
  Library → Lending, the same one loan reminders use), Shelf sends one message a
  day at most. The message lists newly announced volumes and the ones coming
  out that week. Each volume is announced once. A date that slips updates the
  page without announcing it again, and a send that fails is retried the next
  day. With no URL, the page still fills.
- **Release radar settings.** A block on Settings → Integrations, beside
  Hardcover, shows when the radar last ran and how many watched series it
  checks per day (50 by default). Shelf checks the ones it looked at longest
  ago first, so a long watch list is covered over several days.

### Changed

- **Release radar is a new feature in Settings → Features, and it needs
  Hardcover.** It starts on, except where Hardcover is turned off: there the
  upgrade turns it off too, so no install starts spending its Hardcover token
  unasked. Nothing is checked until you watch a series. Turning either one off hides every release-radar
  control and page.

Some things it deliberately does not do: it watches series, not authors; it
covers books only, not games or discs; it never adds anything to your wishlist
by itself; and watches are shared by the whole library, not kept per user. A
portable archive does not carry your watches (a database backup does), and
**Watch all complete series** puts them back in one click.

## [0.72.0] - 2026-10-21

Shelf has been able to merge two records of the same book since early on, but
nothing in the app offered it, and nothing found the records that needed it. An
import, a sync and a scan could each file the same book once, and the only
advice was to delete one — which loses that record's copy. This release adds a
**Duplicates** page that finds the records filed twice and merges them without
losing a copy.

### Added

- **Duplicates.** A new page in the account menu (Library; admins, part of
  Collector tools) lists records filed twice: **Same ISBN or barcode** — an
  ISBN-10 beside its ISBN-13, or a disc whose barcode an early version filed as
  an ISBN — and, for records with no identifier at all, **Same title and
  author**, which are only probable. Pick the record to keep, see which values
  the merge will copy onto it, and **Merge**: every physical copy, tag, loan,
  list and audit entry comes across, so two records of one book become one
  record with two copies. **Not duplicates** hides a group until a new record
  joins it, and **Restore** under Dismissed brings one back. The mis-filed UPC
  rows 0.7.1 left "for you to merge" now have a page to do it from.
  Some things it deliberately does not do: Trash cannot undo a merge, and the
  page says so before the button. It never pairs records of different media
  types — a paperback and its ebook are Related Media, not duplicates. It
  leaves periodicals and music alone, and it does not pair a record that has an
  ISBN with another by title, since two editions of one book are not a
  duplicate.

### Fixed

- **A merge keeps the merged-away record's audit history.** Merging a record
  that a shelf audit had scanned used to blank those entries, so the audit
  report lost its *Found* and *Moved here* rows for it. They now move onto the
  kept record.
- **A merge that is refused partway leaves every record as it was.** Merging
  three or more records at once could stop on a later one (an invalid ISBN to
  copy, say) after the earlier ones had already been merged away, while the
  response said the merge had failed. A refusal now undoes the whole merge.

## [0.71.0] - 2026-10-21

Inventory mode could confirm a book was on a shelf, but it kept what you had
scanned only in the open browser tab: a reload lost it, a second phone could not
help, typed and USB-scanner entries never counted, and the result was a single
"show missing" list with nowhere to record what you then did about it. This
release makes a shelf check a real **audit**: recorded on the server, shared
between devices, and finished with a report you can act on — including marking a
copy as missing until it turns up again.

### Added

- **Shelf audits.** Scan → Inventory gains an audit strip: **Start audit** for
  the selected location or the whole library, scan, and **Finish audit**. Every
  scan is recorded on the server, so an audit survives a reload and two devices
  can scan into the same one (**Join**). The report — Audits, in the account
  menu, part of Collector tools — lists what was **Found**, **Moved here**,
  **Seen here, filed elsewhere**, **Out on loan**, **Missing** and
  **Unexpected**, counted by copy: a scanned copy label confirms that copy, an
  ISBN confirms the book on that shelf. From the report you can move the copy
  you actually saw (*It was this one — move it here*), mark missing copies,
  add an unknown barcode, keep notes, and (admins) delete the audit. Past
  audits stay listed, read against the collection as it stands now.
  A whole-library audit files each scan at the selected location, and the
  strip says **Scanning at** that location so you can see it as you move from
  room to room. The report is a page to read or print: there is no export, and
  audits are not part of the portable archive.
- **Missing copies.** *Mark missing* puts a *missing since* date on a copy,
  shown on the item page with a **Found** button that clears it.
  Missing is a mark on a copy, not on an item, and Browse has no filter for
  it — the audit report and the item page are where you find them.

### Changed

- **Inventory scans in an open audit are recorded server-side,** whether they
  come from the camera, a typed entry or a USB scanner — typed and scanner
  entry used never to count. A location audit refuses scans made at another
  location. Without an audit, Inventory confirms and moves items as before.
- **A scan that names one copy clears its missing mark:** Inventory and Move
  scans of a copy label, an Inventory scan of a single-copy book's ISBN, and a
  Shelf Fill placement.

### Removed

- **Show Missing Items** in Inventory mode, and `POST /api/inventory/missing`
  behind it — replaced by the audit report.

## [0.70.0] - 2026-10-20

Shelf could track more than one copy of an item, but a scan could not tell
the copies apart. An ISBN or UPC names the item, so Inventory and Move acted on
the item as a whole, and an item with no ISBN or UPC had nothing to scan
unless you typed a barcode for it by hand. This release gives each physical copy a barcode of its own, prints those
barcodes on standard label sheets, and makes a scan of a label act on that
exact copy.

### Added

- **Copy labels.** Give each physical copy its own barcode and print it. The new
  Labels page (account menu → Library) assigns the next code — `SHF-000001`,
  `SHF-000002`, … — to every copy without a barcode, to copies of items with no
  ISBN or UPC, or to the copies at one location, and prints Code 128 labels on
  Avery 5160 (US Letter) or L7160 (A4) sheets, with a start position for
  part-used sheets and 300 labels a page. The prefix is a setting
  (Settings → Library → Copy labels). Hand-typed copy barcodes are left as they
  are.
- **Assign code** in a copy's edit panel, each copy's code in the item page's
  copies list, and **Print labels for this item**.
- **Scanning a copy label acts on that copy.** Inventory confirms or relocates
  that copy, Move moves only it, Lookup names it, and Add or Wishlist report the
  item you already own without a lookup. Lend, Return and Quick Rate act on the
  item.
- iPhone and iPad camera scanning reads Code 128, so printed labels scan there
  too.
- **Collector tools**, a new optional feature in Settings → Features (on with
  the Everything profile). On an upgrade it starts off where Valuation is off.

### Changed

- Inventory and Move on a copy barcode now act on that copy instead of the
  item: Inventory relocates the copy even when the item has several, where an
  ISBN scan reports "none here" and writes nothing.
- **A typed copy barcode that is too long to scan at label size prints as
  text**, with the note "Code too long to print as a barcode". Bars that narrow
  do not decode, so Shelf does not draw them. Generated codes always fit; a
  typed code gets bars up to 25 characters on Avery 5160 and 24 on L7160.
- **Labels match exactly.** A scanner sends `SHF-000001` as printed. Typing
  `shf-000001` in lower case finds nothing.

## [0.69.0] - 2026-10-19

For a book Open Library knew, **Find cover** showed one Open Library tile: the
exact ISBN edition's own scan, and nothing else. The other editions of the same
work were never offered, and a book whose own edition had no scan fell straight
to a title search that collapsed each work to one cover. Typing your own query
did not help when the record's author was wrong, because the stored author was
combined with whatever you typed. This release opens the picker up to a work's
other editions, lets a typed query stand on its own, and — with a LibraryThing
token — finds an English cover for a foreign-language book Open Library has no
record of. That last part is contributed by
[@notAnElephant](https://github.com/notAnElephant).

### Added

- **Find cover offers the other editions of the same work.** When Open Library
  knows the exact ISBN edition, its tile still leads, and up to 24 of the
  work's other editions that have a cover follow it. Each is marked
  `Open Library · Check edition` with a second line giving its year, publisher
  and, when Open Library knows it, language — `1965 · Chilton Book Company`,
  `2020 · Pocket · fre` — so you can pick the printing you remember. An exact
  edition with no scan of its own offers its siblings instead of falling to a
  title search. The gallery does not filter by language, does not page past
  the first batch, and offers no siblings on a plain title match, where the
  work would be a guess.
- **An English cover for a book Open Library does not know**
  ([#151](https://github.com/dgahagan/shelf/issues/151)). Save a LibraryThing
  API token under Settings → Integrations (or set `LIBRARYTHING_TOKEN`), and a
  book whose own ISBN has no cover gets one from a verified English edition of
  the same work, found through LibraryThing's related ISBNs and fetched from
  Open Library or Google Books. The catalogued ISBN, title, authors and
  language are untouched; the item page says the cover came from another
  edition. It runs in **Retry Missing Covers** and adds up to five tiles to
  the picker, never replaces a cover you already have, and checks at most 20
  editions within a 20-second budget. LibraryThing permits non-commercial API
  use only unless they grant permission. Contributed by
  [@notAnElephant](https://github.com/notAnElephant) in
  [#154](https://github.com/dgahagan/shelf/pull/154).

### Changed

- **A typed cover query searches on that text alone.** Previously the stored
  author was combined with whatever you typed, so a wrong author on the record
  defeated every query. A typed query now drops both the stored ISBN and the
  stored author. Keep it to the title: Open Library matches typed text against
  titles only, so adding the author's name can empty that half of the result.

### Fixed

- **No broken first tile for a book whose Open Library edition has no scan.**
  Open Library marks a missing scan with a placeholder cover id, which the
  picker turned into a tile that never loaded, ahead of the real results.

## [0.68.0] - 2026-10-16

Shelf's stylesheet was built with Tailwind CSS 3, which pinned a build-time
dependency with a known vulnerability. The only fix was to move to Tailwind CSS 4. Pages
look the same as before, with the few exceptions listed below. The most
important one is the browser floor: Shelf now needs Safari 16.4, Chrome 111,
Firefox 128 or newer. The move also fixes a video game edit form that showed
two audiobook-only fields.

### Changed

- **The stylesheet is built with Tailwind CSS 4** (`@tailwindcss/cli`), for
  [#160](https://github.com/dgahagan/shelf/issues/160). Pages look the same,
  with three exceptions. Hover styles no longer apply on touch screens. Focus
  outlines now stay visible in Windows high-contrast mode. The browser floor
  is now Safari 16.4, Chrome 111 or Firefox 128; an older browser loses some
  colours.

### Fixed

- **A video game's edit form no longer shows the narrator and duration
  fields.** They belong to audiobooks only. Tailwind 3 let a layout class
  override the attribute that hid them.

### Security

- **A vulnerable `postcss-selector-parser` has left the build toolchain**
  (Dependabot alert #3, medium, GHSA-rj75-hqrm-r3gf). It was a build-time
  dependency only and never shipped in the image. Tailwind 3 pinned the
  affected line, so the fix was the move to Tailwind 4. Closes
  [#160](https://github.com/dgahagan/shelf/issues/160).

## [0.67.0] - 2026-10-15

Portuguese books were often missing from the lookup. Open Library and Google
Books both lack many Portuguese titles, so a scan of a 978-989 or 978-972 ISBN
often found nothing. Now those ISBNs are looked up in Portugal's national
library catalogue first. This release also fixes two bugs. The Scan page could
hide a book you had just added. Browse's edit bar could cover the last item in
the list.

### Added

- **Portuguese ISBNs are looked up in the national library catalogue.** ISBNs
  that start 978-989 or 978-972 are looked up first in PORBASE, the Biblioteca
  Nacional de Portugal's catalogue. It needs no API key. If PORBASE has no
  record, the usual sources answer as before. Series are not read from
  PORBASE, on purpose: its records mix real series with labels such as "Fora
  de colecção" ("outside any collection"). Contributed by
  [@JoaoPCAzevedo](https://github.com/JoaoPCAzevedo) in
  [#158](https://github.com/dgahagan/shelf/pull/158), for
  [#157](https://github.com/dgahagan/shelf/issues/157).
- **Portuguese covers fall back to PORBASE.** When no other source has a cover
  for a 978-989 or 978-972 ISBN, Shelf uses the scan of the cover that PORBASE
  links from the book's record. It is tried last, so it never replaces a cover
  from another source. Contributed by
  [@JoaoPCAzevedo](https://github.com/JoaoPCAzevedo) in
  [#158](https://github.com/dgahagan/shelf/pull/158).

### Fixed

- **A book you add on the Scan page stays in the results.** If the Recent scans
  list was slow to load, it could arrive after your scan and replace the whole
  list, so the book you had just added disappeared until you refreshed the
  page. An older list now never replaces a newer one. Contributed by
  [@notAnElephant](https://github.com/notAnElephant) in
  [#156](https://github.com/dgahagan/shelf/pull/156).
- **Browse's select-mode edit bar no longer covers the last item in the list.**
  The bar now takes its own space at the end of the page, so you can scroll the
  last row clear of it at any window width. The Series and Tag groups in the bar
  now wrap on a narrow phone instead of running off the right edge. On a window
  wider than 1280 px the bar is as wide as the page content, not the whole
  window. Reported by [@benjysmith](https://github.com/benjysmith) in
  [#159](https://github.com/dgahagan/shelf/issues/159).
- **A build-time dependency is updated** (`source-map-js` 1.2.2) to fix a
  security issue in that package. It is used only to build the stylesheet and is
  not part of the running app.

## [0.66.0] - 2026-10-15

Shelf could catalogue a magazine issue, but no barcode scan ever reached that
flow. A magazine's 977 barcode in Add or Wishlist was sent to the product
lookup, and the 15- and 18-digit forms with an add-on were refused as an
invalid ISBN. That included the Italian manga volumes in
[#155](https://github.com/dgahagan/shelf/issues/155), which are registered as
periodicals. Now a 977 scan opens the magazine confirm card.

### Added

- **Scanning a magazine barcode opens the confirm card.** In Add and Wishlist,
  a 977 barcode goes straight to the periodical confirm card. This works for
  13, 15 or 18 digits, whatever the Media Type dropdown says. The card shows the
  publication's ISSN and the barcode's add-on. You confirm the publication and
  the issue number before anything is saved. The full code is kept, add-on and
  all, and nothing is truncated.
- **Rescanning an issue you own says so.** Rescan an issue you already have,
  using its full code with the add-on, and you get the "Already in collection"
  card with a link to it. In Shelf Fill, the same scan files the issue on the
  shelf.
- **`SHELF_ISSN_PORTAL_URL`** points the ISSN lookup at another endpoint. It
  exists for the test suite, so leave it unset in production.

### Changed

- **A pending magazine card is shown in blue, not as an error.** The toast, the
  Recent scans row and both camera overlays (Scan and Shelf Fill) treat
  "Confirm the issue below" as information.
- **Shelf Fill's camera overlay now colours its result.** It used to show every
  scan in green, even a failed one. It now uses the same colours as Scan:
  green when the item was shelved, amber for a warning, blue for information,
  red for an error. On Scan, the camera overlay shows "elsewhere" in blue;
  before, it showed it in red.

Not changed, on purpose: lend, return, move, inventory, lookup and quick-rate
scans do not recognise a 977 barcode. A 977 issue is still filed as a
magazine; filing it as manga or comics is not in this release. A 977 barcode
whose check digit is wrong still goes to the product lookup, as before.

## [0.65.0] - 2026-10-11

A Shelf CSV export was not a full backup of its own data. The export wrote each
item's location, platform and values, but the import ignored those columns, so
a library rebuilt from its own file lost them without saying so. Language and
series position were not in the file at all. Now every column the export writes,
the import reads. This release also carries Hungarian ISBN lookups from
[@notAnElephant](https://github.com/notAnElephant).

### Added

- **A CSV export now imports back with everything in it.** The import reads
  `platform`, `location`, `manual_value`, `estimated_value`, and two columns the
  export now writes: `series_position` (after `series_name`) and `language`. A
  file exported from one Shelf and imported into an empty one keeps each item's
  shelf, language, series number and values. **Not imported** now lists only
  `source`. Every imported item is marked as a CSV import.
- **Locations named in a CSV are created for you, and the import says which.** A
  location that matches an existing one by name (any capitalisation) is reused.
  A new name becomes a new top-level location, and the result lists it under
  **Created locations**. A name written as a path (`Attic / Box 4`) that does not
  already exist is a row error. Shelf will not guess which part is the parent.
- **Update mode can move items and set languages.** Importing with **Update
  duplicates** moves an item's main copy to the file's location, and sets its
  language, series position, value and platform. Other copies stay where they are.
- **Set or clear the language of many items at once.** Browse's selection bar
  has a **Language** control with Apply and Clear, beside Series. Admins only,
  like the other bulk actions.
- **Hungarian ISBNs are looked up in the national library catalogue.** ISBNs that
  start 978-615 or 978-963 are looked up first in OSZK NEKTÁR, the National Széchényi
  Library's catalogue. The result is accepted only when the record carries the
  same ISBN. If NEKTÁR has no record, the usual sources answer as before. The
  Docker image is about 50 MB larger, because NEKTÁR is reached through the YAZ
  Z39.50 client. Contributed by [@notAnElephant](https://github.com/notAnElephant)
  in [#150](https://github.com/dgahagan/shelf/pull/150).

### Changed

- **A bad value in one of these columns now fails that row, with a reason.** A
  `series_position` that is not a number, or a value that is not a price, stops
  the row: `Row 4: series_position "vol. 3" is not a number`. The row is not
  written, and no location is created for it. The import used to ignore these
  columns, so a file that imported cleanly before can now report row errors.
- **An empty cell changes nothing.** An empty `location`, `language`, value or
  `series_position` cell is "no opinion", also in update mode. A CSV cannot
  clear a field. Use the item page, or the new bulk **Clear**, for language.
- **`estimated_value` is read only for new items.** On update, Shelf keeps the
  valuation it fetched and does not overwrite it with an older figure from a
  spreadsheet. An imported valuation shows no "as of" date, because the file does
  not say when it was fetched.
- **Language accepts names and codes.** `Japanese`, `ja`, `ja-JP` and `JPN` all
  store as Japanese. A value Shelf does not recognise is stored as written, in
  lower case.

## [0.64.0] - 2026-10-09

Marking a book you had just started meant scanning it and then opening its page
to set the status. On a stack of books, that is one extra edit per book. The
Scan page now has a **Default status** beside Default tags, and every new item
takes it. This release also carries a batch of cover-picker work from
[@notAnElephant](https://github.com/notAnElephant), who reported the scan
problem too: **Find cover** now looks for the book's own edition first.

### Added

- **A default reading status on the Scan page.** Choose None, Want to Read,
  Reading or Read once, and every item you add by barcode, title search or
  Add by hand takes it. It works in Add and Wishlist modes. Other modes hide
  it. The words follow the media type, as on the item page (Want to Watch for
  DVDs, Want to Play for games). The choice is remembered on each device, like
  the other scan defaults. Media without a reading status, such as CDs and
  records, never take it. It sets the status only. No start or finish date is
  recorded, because a scan-time default has no real date: a shelf read years
  ago would otherwise be marked finished today. You can add dates on the item
  page. A scan that finds an item you already own leaves its status alone. An
  item restored from Trash takes the default only if it had no status before
  you trashed it. Requested by
  [@notAnElephant](https://github.com/notAnElephant) in
  [#148](https://github.com/dgahagan/shelf/issues/148).

### Changed

- **Find cover looks for the book's exact edition first.** For a book with an
  ISBN, the cover picker asks Google Books and Open Library for that edition
  before anything else, and accepts a result only when its ISBN matches. If
  neither source has it, the picker shows title matches marked **Check
  edition**, so you can pick the right printing. Typing your own search looks
  for other editions directly. A spent provider quota, a rejected API key and a
  connection failure now show as what they are, instead of "No covers found".
  The automatic cover search that runs when you add an item is unchanged.
  Contributed by [@notAnElephant](https://github.com/notAnElephant) in
  [#146](https://github.com/dgahagan/shelf/pull/146).

## [0.63.0] - 2026-10-08

Opening Shelf from a link on another site showed the login page, even when you
had logged in that morning, and reloading the page did not help. This hit
anyone who opens Shelf from a homelab dashboard, a chat message, or another
machine on the LAN. Your session was still there; the browser was not sending
it. Now the page opens as it should. This release also lets you choose how long
a login lasts.

### Fixed

- **A link from another site no longer shows the login page.** Opening Shelf
  from a homelab dashboard, a chat link or another host on your LAN showed the
  login page even with a live session, and reloading did not help. The
  session cookie is `SameSite=Strict`, so the browser withheld it on that
  first request. Shelf now asks the browser to repeat the request once from
  Shelf's own address, which sends the cookie, and the page opens. The cookie
  itself stays `SameSite=Strict`, and links into Shelf's API still need a
  login, so no other site can start a sync or an export. Reported by
  [@notAnElephant](https://github.com/notAnElephant) in
  [#149](https://github.com/dgahagan/shelf/issues/149).

### Added

- **`SHELF_SESSION_DAYS` sets how long a login lasts.** Whole days from 1 to
  365; the default stays 7. A session in use is renewed once it is past half
  its length, so someone who opens Shelf every few days is never logged out.
  An invalid value logs a warning and uses 7. Sessions that already exist keep
  their old expiry until their next renewal. There is deliberately no "remember
  me" box on the login form: a session already lasts across visits, and this
  setting covers how long.

## [0.62.1] - 2026-10-08

A save on the edit page that Shelf refused could still replace the item's
cover. If you picked a new cover and the save was then refused, for example for
an ISBN with a wrong check digit, the new image was written anyway, over the
old one, while the page said "Nothing was saved". The old cover was gone. Now a
refused save changes nothing, the cover included.

### Fixed

- **A refused edit no longer touches the cover.** Shelf now writes the uploaded
  cover only after every other part of the save has passed. A refused save
  leaves the existing cover exactly as it was, and on an item without a cover
  it leaves no stray image file behind. This covers every refusal on the edit
  page: an invalid ISBN or UPC, a barcode already used by another item or by
  one in Trash, and an item that was moved to Trash while its edit page was
  open. A save that succeeds is unchanged.

### Changed

- **Turning a feature on or off no longer reloads Settings.** Feature toggles
  and profile changes now save in the background. The Features panel and the
  navigation update in place, and the page keeps its scroll position, so you
  can change several features in a row. Contributed by
  [@notAnElephant](https://github.com/notAnElephant) in
  [#147](https://github.com/dgahagan/shelf/pull/147).

A cover that an earlier refused save already replaced cannot be recovered by
this release. Shelf kept no copy of the old file.

## [0.62.0] - 2026-10-01

The wishlist was a shopping list nobody watched: to know whether a book you
wanted had got cheaper, you looked its price up by hand, again and again. Shelf
now checks the wishlist's prices every night and sends one message when any of
them drop.

### Added

- **Wishlist price alerts.** Once a day Shelf looks up the **publisher's list
  price** of wishlisted books through ISBNdb, the same source as Valuation. When
  a price has fallen by at least your threshold since it was last seen, the
  book goes into one nightly digest — `Dune — $12.99 → $8.49 (−35%)` — sent to
  the notification URL under Settings → Library → **Lending**, in the same ntfy
  or webhook format as loan reminders. With no URL set, prices are still
  recorded. It needs an ISBNdb API key, and is the new **Price alerts** row in
  Settings → Features, part of the Everything profile.
- **It tracks list price, not street price.** That makes it good for spotting
  reprints and publisher price cuts, and no use for used or second-hand deals,
  which ISBNdb does not track; the settings say so. Only books with an ISBN are
  watched — games, discs and music have no list-price source.
- **Two settings, under Settings → Integrations → Collection Valuation →
  Price alerts:** the drop threshold (default 15%) and how many books are
  checked per night (default 100). A wishlist larger than that is covered
  over several nights, the books checked longest ago first, and a book you have
  just wishlisted is checked first of all.
- **The last check, and what went wrong with it.** The same block shows when
  the last check ran and how many books it checked — and, when ISBNdb did not
  answer, how many lookups failed and why: *1 checked, 1 failed (ISBNdb refused
  the API key)*. A refused key stops that night's check at the first book
  rather than spending the rest of the night on refusals, and a book whose
  lookup failed is checked again first next time.
- **The list price on a wishlisted book's page.** A line under the title shows
  the latest list price and, if it has changed, the previous one: *List price
  $8.49 · was $12.99 on 2026-09-02*. If a later check found no price for the
  book, the price is dated so it does not read as current: *List price $8.49 as
  of 2026-09-20*.

There is deliberately no "check now" button: every lookup is an ISBNdb request
against your plan, so checks run on the nightly schedule only. Removing a book
from the wishlist is how you stop watching it.

### Changed

- **Price history is kept in the database, not in a portable archive.** A
  database backup keeps it; importing a portable archive into a new install
  starts every book's price history from zero.
- **A failed ISBNdb lookup no longer blanks a Valuation price for a year.**
  Valuation caches ISBNdb's answers for a year. Before, a lookup refused for a
  bad key, rate-limited or timed out was cached as "no price", and that book
  showed no price in the valuation report until the entry expired. Only a real
  answer is cached now.
- **Upgrading starts Price alerts the way Valuation stands.** If Valuation is
  off — as under the Standard and Minimal profiles — Price alerts starts off
  too. Otherwise it starts on, so an install with an ISBNdb key saved begins
  checking up to 100 wishlisted books a night a few minutes after the upgrade.
  See [Upgrading](docs/upgrading-and-backups.md) to change either.

## [0.61.1] - 2026-09-30

Two editions of a magazine that share a title — the US and UK *Wired*, say —
were merged into one publication. Confirming an issue of the second edition
rewrote the first edition's ISSN and filed the issue under it, and the next
issue of the first edition swapped the ISSN back. Each edition now stays its
own publication.

### Fixed

- **Same-titled editions stay separate publications.** A publication is
  identified by its ISSN. A title match is now used only when a publication has
  no ISSN yet, so an ISSN already stored is never replaced by a different one,
  and each issue lands under the publication its ISSN names. Both editions
  appear on the Periodicals page with their own ISSN beside the title.
- **Re-confirming an issue you already own no longer rewrites its
  publication's ISSN.** When the confirmation card carried a different ISSN
  from the one stored, Shelf opened the existing issue but first overwrote the
  publication's ISSN with the card's. It now checks for the existing issue
  first and opens it without writing anything.

### Changed

- **Re-confirming an issue you already own leaves its publication untouched.**
  Previously the publication's title, publisher and language were updated from
  the card on the way to opening the existing issue. They now change only when
  a new issue is added.

Publications that were already merged are not split automatically. An issue's
barcode cannot tell a merge apart from an ISSN you corrected on purpose, so
Shelf does not guess.

## [0.61.0] - 2026-09-30

Shelf knew what you finished and added each month, but the only way to show
anyone was a screenshot of the Stats charts. Now Stats makes a wrap-up: one
image of a month or a year, with its covers and headline numbers, ready to
download or share.

### Added

- **Wrap-ups — a shareable image of a month or a year.** Open **Wrap-up** at
  the top of the Stats page. The image shows the period, how many items were
  finished in it (split into read · watched · played), how many were added,
  and a grid of their covers. **Download image** saves it as a PNG; where your
  device can share files (most phones), **Share** sends it straight to another
  app.
- **The Period menu picks any month or whole year** since your library began.
  The page opens on the most recent month in which anything was finished or
  added, so a quiet current month does not greet you with an empty page.
- **When nothing was finished, the grid shows what was added.** The grid holds
  at most 24 covers, newest first, and says so ("Latest 24 of 60"); the
  numbers above it always count the whole period.
- **In January, Stats links to last year's wrap-up** — "2025 in Books" in
  January 2026.
- **A top author, when one stands out.** It appears only when an author
  accounts for more than one item in the period — with every author at one,
  naming the alphabetically first would be arbitrary.
- **Square covers get square tiles.** When most covers in the grid are square
  (audiobooks, music), the tiles are square too; otherwise they are book-shaped.
  An item without a cover gets a tile with its title.

Wrap-ups are drawn in your browser and never stored or published — Shelf has
no link to one, and nothing leaves your device unless you share the image.
They count the whole household's library; a per-person wrap-up waits for
per-person reading status. They live and die with Stats: turning Stats off
turns wrap-ups off.

### Security

- **PyJWT is updated to 2.15.0** for advisory GHSA-42vr-xj54-vc7v. The advisory
  concerns reading a token before checking its signature; Shelf checks the
  signature first, so no install was exposed. The update clears the
  dependency audit.

## [0.60.0] - 2026-09-30

Leaving LibraryThing or Libib for Shelf meant reshaping the export by hand
into Shelf's own CSV columns first. LibraryThing's classic export is not
even comma-separated, and a re-imported Libib film failed as a duplicate
instead of being skipped. Now both exports import as they come, and every
import tells you which of your file's columns it did not bring across.

### Added

- **LibraryThing exports import as-is**, from the tab-separated export or the
  spreadsheet (CSV) export — pick the file and Shelf recognises it. Titles,
  authors, ISBN, year, pages, series with position (`Dune (3)`), media
  (books, e-books, audiobooks, DVD/Blu-ray, CD, vinyl) and tags are mapped.
  LibraryThing's `Last, First` author names become `First Last`. Built-in
  collections decide state: *Wishlist* is not owned and on your wishlist,
  *Read but unowned* is read and not owned, *Currently reading* and *To read*
  set the status, and anything else is owned. Your own collections become
  tags.
- **LibraryThing's acquisition details land on the new item's copy.**
  *Acquired*, *From where*, *Purchase price* and *Condition* become the
  copy's acquired date, source, price and condition. A price or date Shelf
  cannot read is left out, and the row still imports. This happens only for
  items the import creates: an item already in Shelf may have several
  copies, and a flat row cannot say which one it means, so those details are
  reported instead of guessed.
- **Libib exports import as-is.** Books, movies (as DVD/Blu-ray), music (as
  CD) and video games are mapped, with Libib's *group* as the series and
  *Completed* / *In progress* as the status. Every Libib item is owned, since
  Libib catalogues what you have. An item type Shelf does not know is a row
  error naming it — it is never filed as a book. A game's *creators* cell
  holds its platform, not an author, so it is reported rather than imported.
- **Re-importing discs and games no longer duplicates them.** An import row
  with a UPC or EAN and no ISBN is now matched against the items you already
  have by that code, so a Libib film is skipped (or updated) even when its
  title differs from yours.
- **Every import says what it did not bring across.** A muted "Not imported"
  line under the result names each column that held data but has nowhere to
  go in Shelf — ratings, reviews, notes, prices on existing items — for
  every format, including Goodreads, StoryGraph and Shelf's own CSV.
- **LibraryThing and Libib are marked *Beta*** on the import result. They
  are built from each app's documented export format; if a row imports
  wrongly, the result links to a new GitHub issue — include your file's
  header row.

### Changed

- **The import picker accepts `.tsv` and `.txt` files** as well as `.csv`.
- **A file that is not UTF-8 is refused whole**, with a message saying how to
  re-export it (in a spreadsheet app: *Save As → CSV UTF-8*). Before, such a
  file failed with a server error. Shelf does not guess an encoding, because
  a wrong guess imports garbled titles without telling you.
- **An item with one copy shows that copy's details on its page.** Condition,
  acquired date, source and price used to appear only once an item had two or
  more copies. They now follow the single location line, or "No location"
  when the copy has no shelf yet, with the copy's Edit button beside them.

## [0.59.0] - 2026-09-29

A film or a video game could already be marked finished by Quick Rate, but
every word Shelf then used was a book word. The scan said "Marked as read",
Browse offered "Read", and Stats counted the film as a book read this year.
The item page of a DVD or a game had no status control at all. Now discs are
watched and games are played, everywhere Shelf shows a status, and both have
the same status control a book has.

### Added

- **DVDs, Blu-rays and video games have a Status section on their item page.**
  A disc offers *Want to Watch / Watching / Watched* and a game *Want to Play /
  Playing / Played*, with the same start and finish dates and the same history
  a book has ("Played 2 times"). The edit form's Status field uses the same
  words. Music and magazines still show a status only while one is set, so it
  can be cleared.

### Changed

- **Quick Rate says what it did in the item's own word.** Scanning a disc says
  "Marked as watched", a game "Marked as played", and a book "Marked as read".
  The list heading now reads "Marked as finished", because one session can mix
  them. What is stored is the same for every type.
- **Browse's Status filter follows the Type filter.** With Type set to DVD it
  offers Watch words, with Video Game Play words, and with a book type Read
  words. With no type chosen it offers *Want to / In progress / Finished*, and
  one **Finished** choice finds finished books, films and games together. The
  bulk-edit status menu uses those neutral words too.
- **Stats counts this year's finishes by kind.** The "Read in 2026" card is now
  "Finished in 2026" and reads, for example, *16 read · 2 watched · 1 played*,
  leaving out any kind with none. The **Books Read per Year** chart now counts
  only books, audiobooks, ebooks, comics and manga. Before, it counted every
  finished item, including films, games, music and magazines, so its bars may
  be lower after you upgrade.
- **Hardcover sync only touches books.** An item that was retyped from a book to
  a disc, a game, music or a magazine keeps its Hardcover link but is no longer
  pushed to Hardcover or overwritten by it. A film's Watched status stays in
  Shelf. The book family (book, audiobook, ebook, comic, manga) syncs as
  before.

### Security

- **PyJWT is updated to 2.14.0** for advisory GHSA-w6j9-cwv2-h6wq. Shelf signs
  its session tokens with its own key and never reads the kind of key set the
  advisory concerns, so no install was exposed. The update clears the
  dependency audit.

## [0.58.0] - 2026-09-29

0.55.0 let you turn off the parts of Shelf you do not use, but a new install
still started with everything on. Someone who only wanted to catalogue books
had to find Settings → Features and switch off a dozen things one at a time.
Now the setup wizard asks how much of Shelf to start with, and Settings can
move an install to a different starting set in one step.

### Added

- **The setup wizard asks how much of Shelf to start with.** Choose Minimal
  (scan, catalogue and browse), Standard (adds Lending, Series, Statistics,
  Store Mode, Music, Periodicals and Shelf Fill) or Everything. Standard is
  preselected. An upgraded install is unaffected and keeps everything on.
- **Settings → Features has a Profiles row.** It applies Minimal, Standard or
  Everything in one step and shows which one the install matches, or
  **Custom** when it matches none. Each profile lists what applying it would
  turn on and turn off from the current settings. It asks first when the
  change would turn off Sharing or Lending while they are in use.
  It does not ask before turning off an integration you have set up, such as
  Hardcover or Audiobookshelf sync: its settings are kept, and its **Turns
  off** line names it before you apply.

## [0.57.0] - 2026-09-28

0.55.0 let you turn off the parts of Shelf you do not use, but only their tabs
and pages went away. Their buttons, badges and links stayed on every other
page. An install with Lending off still showed a loan panel on every item and
offered Lend and Return in Scan. Pressing one of those changed nothing, but a
small Shelf still looked like a big one. Now a feature that is off is gone
from the pages you do use too.

### Changed

- **A feature that is off now also disappears from the pages that stay on.**
  The item page, Home, Browse, Trash, Scan and Stats drop its buttons, badges,
  links and read-outs. With Lending off, for example, there is no loan panel,
  no Loaned badge, no Lent-out tile or filter, and no Lend or Return scan
  mode. A scanner last left in Lend opens in Add. Home's summary tiles
  rearrange to fill their rows. This retires 0.55.0's known limitation, "Some
  controls on other pages still show for a feature that is off."
- **Fields you typed onto an item stay, even when their feature is off.** With
  Series off, an item still shows its series name and number as plain text,
  just not as a link or with the "you own N of …" read-out. With Valuation
  off, a manual value still shows, while an estimated value does not.
- **A feature's Settings card says when it is turned off,** links to
  Features, and keeps only its setup controls. The sync, import, export,
  valuate and share-link buttons go until the feature is back on, while the
  connection fields and **Test** stay, so you can still set a feature up
  before turning it on. The Borrowers card keeps its list of names but
  cannot add or remove one while Lending is off.
- **A page never offers a way to turn a feature back on.** That is done in
  Settings → Features, or from the page a turned-off feature shows in its
  place. An old bookmark to Browse's lent-out filter still works; only the
  filter's menu is gone.

## [0.56.0] - 2026-09-28

An item's authors used to be one piece of text. Clicking it searched for that
whole text, so on a book with a co-author, a translator or an introduction, the
link found little besides the book you were already on. Each author is now a
person of their own: every name on an item page is its own link, and Browse
can show everything by one author. This is the second half of
[#117](https://github.com/dgahagan/shelf/issues/117), requested by
[@danielgratzl](https://github.com/danielgratzl).

### Added

- **Each author on an item page is its own link.** `Martin Fowler, Kent Beck`
  is two links. A credit written with a role after a dash, such as
  `Ken Liu - translator`, shows the role beside the name (*Ken Liu ·
  translator*). Shelf knows the usual credit words (translator, editor,
  narrator, illustrator, foreword, introduction, adaptation and similar). Any
  other word after a dash stays part of the name.
- **Browse filters to one author.** Click an author on an item page and Browse
  shows everything by that person, with an **Author** chip that names them.
  The chip says **Artist** or the matching word once a Type filter is set. The
  filter combines with every other filter, and a Browse link you keep goes on
  working after the item is edited.
- **Spellings of the same name link to the same author.** `J.R.R. Tolkien` and
  `J. R. R. Tolkien`, or `Stanisław Lem` and `Stanislaw Lem`, are one author.
  `J. Smith` and `John Smith` stay two, because nothing says they are one
  person.

### Changed

- **The author link on an item page no longer runs a text search.** It used to
  search Browse for the whole authors text; it now filters to one author.
  Searching still matches text, so typing `Ken Liu` into Search finds every
  item whose authors contain those words, as before.
- **The first start after the upgrade builds an author index.** It logs one
  line, `Built author index: N items, M authors`. Your authors fields are only
  read, never rewritten, and nothing changes in a CSV export or a portable
  archive: the index is rebuilt from the authors field wherever the items land.

### Known limitations

- **A name stored surname-first reads as two authors.** `Williams, Robin`
  cannot be told apart from two co-authors, so it gives "Williams" and
  "Robin". Edit the field to `Robin Williams` and it becomes one.
- **`&` and `and` inside a name never split it**, so a duo such as
  `Simon & Garfunkel` stays one credit.
- **There is no list of all authors and no author page.** An author is reached
  from an item page, and renaming or merging authors is not offered; edit the
  authors field instead.

## [0.55.0] - 2026-09-27

Shelf has grown lending, valuation, store mode, sharing, series tracking and a
row of integrations, and every install carried all of them in its navigation
whether it used them or not. You can now turn off the parts you do not use.
Nothing is deleted when you do, and turning a feature back on shows everything
again.

### Added

- **Settings → Features turns optional parts of Shelf on or off.** Lending,
  Series, Statistics, Store Mode, Sharing, Valuation, Music, Periodicals,
  Shelf Fill, Photo Intake, Hardcover, Audiobookshelf sync, Komga and RomM
  each have a switch. A feature that is off hides its tab, refuses its pages
  and actions (an admin can turn it back on from the page that says so),
  pauses its background job and keeps all its data. Everything is on after an
  upgrade. Turning off Sharing or Lending first says how many share links stop
  working or how many loans are open. An integration's own settings card stays
  usable while it is off, so it can be set up and tested first. The switches
  are settings, so they travel in a database backup and not in a portable
  archive.
- **A share link for a feature that is off looks like a link that does not
  exist.** Someone you sent a link to cannot tell that sharing was turned off.
  Turning Sharing back on makes the same links work again.

### Known limitations

- **Some controls on other pages still show for a feature that is off, until
  the next release.** The item page's loan panel, the Hardcover push button,
  the series gap check, Home's Series and Statistics shortcuts and a Browse
  card's RomM action still render. Using one changes nothing: it shows a
  message that the feature is turned off, or, for the loan panel's
  **Check In**, opens a page that says so.
- **Scanning, search and Hardcover as a source of book details are not
  switches.** They are the core of Shelf, and Tags stay on too, because they
  carry each item's category.

## [0.54.0] - 2026-09-27

Shelf can now serve plain HTTP to a reverse proxy that already terminates
TLS, instead of making the proxy talk to a second, self-signed HTTPS listener
whose certificate nobody checks. Requested in
[#124](https://github.com/dgahagan/shelf/issues/124) by
[@danielgratzl](https://github.com/danielgratzl).

### Added

- **`SHELF_TLS=off` serves plain HTTP.** The default stays `on`, so existing
  installs and bare `docker run` still get HTTPS from the first start. With
  `off`, no certificate is generated and any existing one is left in place, so
  switching back loses nothing. Any value other than `on` or `off` stops the
  container at startup with an error. Plain HTTP without a proxy in front has
  a cost the browser sets, not Shelf: on any address other than the machine
  itself, the camera scanner, the desktop webcam and offline Store Mode stop
  working. Typed and USB-scanner entry, Photo Intake's **Take photo** on a
  phone, and Store Mode while online all still work. See
  [HTTPS & reverse proxy](docs/https-and-reverse-proxy.md).

### Changed

- **The login cookie's `Secure` flag and HSTS follow how the browser reached
  Shelf.** Over HTTPS, directly or through a proxy listed in
  `SHELF_TRUST_PROXY`, both are on as before. Over plain HTTP the cookie is
  sent without `Secure`, so logging in works, and HSTS is not sent.
- **The camera's "requires HTTPS" message asks the browser.** It no longer
  misreads `127.0.0.1` as insecure, and it no longer tells you to accept a
  certificate that a proxy setup does not have.

### Removed

- **`SHELF_DEV_INSECURE_COOKIES`.** A plain-HTTP origin now gets a working
  cookie by rule, so the variable does nothing. An install that still sets it
  over HTTPS now gets `Secure` cookies.

## [0.53.0] - 2026-09-26

Some actions take a few seconds, such as a title or ISBN lookup, a cover
search or adding a copy. Until now nothing near the button showed that the
click had registered. The only sign was a thin bar at the very top of the
screen, which on a phone is far from your thumb. Pressing again sent the
request twice. Requested in [#118](https://github.com/dgahagan/shelf/issues/118)
by [@danielgratzl](https://github.com/danielgratzl).

### Added

- **A button shows a spinner and cannot be pressed again while its request
  runs.** This applies to every button and form on the page that talks to the
  server: scans, lookups, cover search, reading status, tags, copies, trash
  and the rest. The button comes back as soon as the request ends, whether it
  succeeded, failed or lost the network. Screen readers hear it as busy.
- **Search-as-you-type boxes show a small spinner while they search.** The box
  is never locked, so you can keep typing.

### Changed

- **A second scan typed while the first is still being looked up is ignored.**
  Before, it was sent after the first one finished, but by then the scan field
  had been cleared, so it went out blank and added nothing. Now nothing is
  sent. Wait for the first result before scanning the next item.

Buttons that already showed their own progress, such as the Settings
maintenance tasks and the connection tests, keep working as before.

### Fixed

- **The loading bar no longer sticks part-way** after Shelf refuses a scan
  before sending it, for example "Select a borrower first" in Lend mode.
- **"Use URL" on the edit page is locked while the cover downloads.** It was
  meant to be already, but only the address box was.

## [0.52.0] - 2026-09-26

Record sleeves, CD cases and cassette j-cards are square. Shelf showed every
cover in a tall book-shaped box, which cut the sides off album artwork in
Browse, on Home, on share pages and in every thumbnail. The Music page for a
release showed no artwork at all. Music covers now show square and whole
everywhere. A record's creator is called its **Artist** where Shelf used to
say "Author". Requested in [#119](https://github.com/dgahagan/shelf/issues/119)
by [@danielgratzl](https://github.com/danielgratzl).

### Added

- **The Music page for a release shows its artwork.** The cover sits beside
  the title on a wide screen and above it on a phone. A release with no cover
  shows none, as before. Changing the cover is still done from the edit page.

### Changed

- **Music covers show square and uncropped wherever Shelf shows a cover.**
  That is Browse (grid and list), Home, public share pages, the cover review
  queue, the cover picker, scan cards, Stats, Trash, location arrange and the
  inventory audit. Books, games and films keep their tall box. The stored
  image is not changed, only the box it is shown in. In a Browse grid of all
  types, a record sits beside taller books, so a row can be uneven. Pick a
  music format in the **Type** filter and the grid is uniform.
- **The creator field says "Artist" for music.** This applies on the edit
  page and in Photo Intake, where a row's placeholder follows the type you
  pick. Book rows in Photo Intake now read "Author(s)", matching the edit
  page.
- **Browse's Author column and Author sort follow the Type filter.** With one
  type picked they read **Artist** for music, **Developer** for video games
  and **Director** for DVDs. With no type picked they still read **Author**.

Books and music deliberately keep one shared Browse page rather than
separate top-level sections. Location, tags, status and lending work the
same for both, and the **Type** filter already gives a music-only view.

### Fixed

- **Cover thumbnails in Browse's list view are full width again.** They had
  been squeezed to a thin sliver, half their intended width.

## [0.51.1] - 2026-09-25

When you edit a location in Settings, its **Parent** list used to offer the
location's own contents. So *Office* could be put "inside Office / Bookcase A",
a move Shelf always refuses. Picking one only brought you back to an error
banner. The list now leaves those out. The two location forms on that card
also now describe the same choice in the same words.

### Fixed

- **A location's Parent list no longer offers places inside that location.**
  Editing *Office* no longer lists *Office / Bookcase A* or anything under it,
  so every choice in the list is one Shelf will accept. Shelf still refuses an
  impossible move if one reaches it some other way. For example, another tab
  may have been left open while someone rearranged the tree. The existing
  message then explains why. Reported in
  [#103](https://github.com/dgahagan/shelf/issues/103).

### Changed

- **Both location forms now list each option as "Inside" plus its full path.** Before,
  the edit form listed bare paths and the add form said "Inside …". The edit
  form's field is now labelled **Parent**, so the word "Inside" appears only
  in the options. Reported in
  [#104](https://github.com/dgahagan/shelf/issues/104).
- **The Settings location list is now in tree order.** Each location appears
  directly under its parent, siblings in name order. Before, the list was
  sorted by the full path text, which kept a parent and its children together
  in most cases but not all.

## [0.51.0] - 2026-09-25

The security review that led to 0.50.1 found three more problems in how
Shelf signs people in. Each needs a particular setup to exploit, so they
ship as a normal release. Behind a reverse proxy set up the way the docs
said, a client could choose the IP address Shelf logged and rate-limited.
A burst of login attempts could freeze the whole app while passwords were
checked. And after a restore, a session the restore should have ended could
still work. If you run Shelf behind a proxy, read
**Changed** before you upgrade.

### Changed

- **`SHELF_TRUST_PROXY` is now your proxy's address, not an on/off switch.**
  Set it to the address the proxy reaches Shelf from: `127.0.0.1` on the same
  host, the Docker bridge gateway under `docker run -p`, or the proxy's LAN
  address. For a chain of proxies, give a comma-separated list. Shelf then
  reads `X-Forwarded-For` from the right and skips every proxy you listed, so
  the client can no longer write its own address into the log or pick its own
  rate-limit bucket. The old value `1` still works for a proxy on the same
  host: it now means `127.0.0.1`, and Shelf prints a startup warning that asks
  for the address. For a proxy on another machine, `1` puts every client in
  the proxy's rate-limit bucket until you set the address.
- **`CF-Connecting-IP` is no longer read.** Any proxy can pass that header
  through from the client, and Shelf cannot tell whether Cloudflare is the
  only way in. Behind Cloudflare, list Cloudflare's published IP ranges in
  `SHELF_TRUST_PROXY` instead.
- **A restore now signs out every session that existed before it.** That
  includes a session that a restored backup would otherwise accept again, for
  example one from before a password change the backup does not contain, or
  one belonging to a user deleted since the backup. Everyone signs in again
  after a restore.

### Fixed

- **Login attempts no longer freeze the rest of the app.** Password checks
  now run beside the web server instead of inside it. Before this change, 30
  simultaneous login attempts could hold every other page, stream and
  background task for about six seconds. Adding a user and changing or
  resetting a password work the same way.
- **Your role and display name now come from your account, not from your
  sign-in cookie.** A role change takes effect on the next page load. A
  cookie that names a different account from the one now stored under its
  id is refused, which can happen when a restore reuses an id.

## [0.50.1] - 2026-09-24

A code and security review found one serious problem and a few smaller ones,
and this release fixes them. The serious one: a book title containing HTML
could run script in the browser of whoever opened the inventory audit's
missing-items list. When that was an admin, the script could act with the
admin's permissions. Every earlier version is affected, so upgrade. See
[GHSA-xh62-f2p3-qm7g](https://github.com/dgahagan/shelf/security/advisories/GHSA-xh62-f2p3-qm7g),
published with this release.

### Security

- **The inventory audit's Show Missing Items list now escapes titles, authors
  and location names.** A title containing HTML could run script in the browser
  of whoever opened the list — including an admin. Titles do not only come from
  people: metadata providers, imports and photo intake supply them too, so a
  bad upstream record could carry the script without any user typing it.
- **Photo intake's Analyze step now caps how much a single tiled submission
  can add up to.** A batch of tiles with no combined-size limit could exhaust
  memory and run up vision-API cost. A batch over 300 MB is refused; a real
  photo's tiles come to a small fraction of that.

### Fixed

- **A page that fails to load one of its scripts now says so on more
  pages.** The account menu, the edit page's barcode cameras and ownership
  boxes, and Shelf Fill used to go dead in silence when their script did not
  load. They now show the same "reload it" notice as the rest of the app.
- **A double submit adding the same ISBN — a double tap, or two devices
  scanning it at once — no longer shows an error page.** It now shows the
  same "Already in collection" card a second scan shows normally.

## [0.50.0] - 2026-09-23

Since 0.48.0 you can tag items as you add them — but a tag could not be put on
the items you already owned without opening them one at a time, and a tag
with a typo in its name could not be fixed. Now you can tag a whole selection from Browse, rename,
scope and delete tags in Settings, and see tags in the Browse list.

### Added

- **Add tag and Remove tag in the Browse bulk bar.** Select items, type a tag
  or pick one from the suggestions, and choose **Add tag** or **Remove tag**.
  Editors and admins see these buttons; a viewer does not. Removing a tag from
  the last item that carries it deletes the tag. The result stays on screen
  after the page reloads, and says so when nothing changed.
- **A tag manager in Settings → Library → Tags** (admin only). It lists every
  tag with the number of items that carry it, not counting items in Trash.
  - **Rename** a tag, and every item keeps it under the new name. Renaming
    onto a name another tag already has is refused, because merging two tags
    is not supported yet. Changing only the case is fine.
  - **Scope** a tag to one media type, or set it back to all types. A scope
    only narrows where the tag is suggested. It never removes the tag from an
    item of another type, and the manager shows how many of a tag's items fall
    outside its scope — *3 outside Book* — so a mismatch is visible.
  - **Delete** a tag from every item that carries it, items in Trash
    included, after a confirmation. This cannot be undone.
  - There is no **Add** button: a tag is created by putting it on an item.
- **Tags on the item edit page.** A **Tags** section adds and removes chips
  the same way the item page does. They save at once; the form's **Save**
  does not touch them.
- **An optional Tags column in Browse.** Turn it on in the column picker in
  list view. Each tag shows as a chip, and tapping one filters Browse by that
  tag.

### Changed

- **Tag suggestions on an item follow its type.** The item page and the edit
  page suggest your global tags plus the tags scoped to that item's media type,
  not every tag you have.
- **Renaming or deleting a tag does not update saved Default tags.** A Default
  tags field on Scan, Shelf Fill or Photo Intake that still holds the old name
  creates that tag again on the next item it files. Clear or retype those
  fields after a rename.
- The remove (×) button on a tag chip is larger and easier to tap.

## [0.49.0] - 2026-09-23

Since 0.46.0, deleting an item moves it to Trash — but the CSV export and the
portable archive left Trash out. Moving Shelf to a new server with an archive
silently dropped everything you had deleted but might still want back. Now both
exports carry Trash, and importing them puts those items back in Trash.

### Added

- **The portable archive carries Trash.** Items you deleted and copies you
  removed on their own are included, each with the date it was deleted.
  Imported into another install, they arrive in Trash with those same dates, so
  nothing gets extra time before Trash empties it. A copy the archive says was
  removed is never made an item's main copy.
- **The CSV export has a `deleted` column.** It is `1` for an item in Trash and
  `0` for everything else, and editor and admin exports include the items in
  Trash. If you feed the file to a spreadsheet or another tracker, filter on
  `deleted = 0` first. A viewer's export still leaves Trash out, because a
  viewer cannot see Trash anywhere else either.
- **Importing either file follows one rule for Trash.** A deleted row that
  matches nothing is added straight to Trash. A live row that matches an item
  in Trash restores it. A deleted row that matches an item in Trash leaves it
  there. **An import never moves a live item to Trash**, so re-importing last
  month's file in Update mode does not undo the restores you made since.
- **The import screens show Trash.** The archive preview says how many items in
  your Trash it will restore, and how many new items go straight to Trash. The
  results of both imports count "Restored" and "To Trash".

### Changed

- **The archive format is now version 2.** An older Shelf refuses a version 2
  archive with its "upgrade Shelf" message, so upgrade the receiving install
  first. Version 1 archives still import, with every item live, and a CSV with
  no `deleted` column imports exactly as before.
- **An archive item with no ISBN now restores its match from Trash.** Before,
  an archive row matched only by title and author made a second, live copy of
  an item you had deleted. It is now restored, the same as a row matched on
  ISBN or barcode, and the archive import counts restores separately from new
  items. The restored item keeps its own details, copies, reading log and
  loans; the archive adds its tags, and its cover only if the item has none.
  The archive is still not an undo: it never brings back history that was
  deleted along with an item.

### Fixed

- An oversized archive upload is now refused after reading just past the size
  limit, instead of being read into memory whole first.

## [0.48.0] - 2026-09-22

Tagging a pile of new items used to mean opening every item after it was added
and tagging it there. Now you set **Default tags** once before a scanning
session, and every item you add is tagged as it arrives.

This release also carries two community contributions, both from
[@sudo-rpaisley](https://github.com/sudo-rpaisley): exact Discogs pressings for
Music items, and saved covers for magazine issues found by search.

### Added

- **Default tags on Scan, Shelf Fill and Photo Intake.** Type one or more tags
  (`;` between several) in the new **Default tags** field, and every item those
  pages add from then on carries them. This covers barcode scans, title search,
  **Add by hand**, the Shelf Fill card and every row a Photo Intake confirm
  adds.
  - A tag name you have not used before is created on the first successful add.
  - The field remembers its value on this device until you clear it. A phone
    and a laptop keep their own.
  - Suggestions match the selected media type, with a few starter ideas
    (Cookbook, Signed, First edition… for books) until you have tags of your own
    for that type.
  - An item brought back from Trash by the add is tagged too. A duplicate is not
    tagged, and neither is a wishlist item that a scan marks as owned: Shelf
    would be editing an item you did not just file.
  - The item and its tags are saved together. If the tag write fails, nothing is
    added, so a retry files the item already tagged.
- **Discogs exact pressing on Music items.** With a Discogs token configured, an
  editor can search Discogs from a Music item by title, artist, barcode or
  catalogue number, pick the exact pressing, load its details fresh, and change
  or clear the choice. Shelf keeps only the Discogs release ID; MusicBrainz
  stays the release's identity, and viewers see the saved pressing and its
  Discogs link without spending the token. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#142](https://github.com/dgahagan/shelf/pull/142).

### Changed

- **Assisted magazine issues now keep their cover.** In 0.47.0 a Google Books
  result's cover showed only in the result list. Now choosing a Google Books
  match for a magazine issue saves that cover to the new issue. If the image
  cannot be downloaded, Shelf leaves the issue without a cover rather than
  guessing a book cover by title. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#144](https://github.com/dgahagan/shelf/pull/144).

### Fixed

- A plain form inside a section the page loads after it opens now carries its
  CSRF token. Before, such a form was refused with a 403.

## [0.47.0] - 2026-09-22

A magazine's 977 barcode does not always lead to a usable publication. The ISSN
it encodes is sometimes wrong, and sometimes the ISSN source knows nothing about
it. Until now you then had to type the magazine's title and ISSN by hand. Now
you can search for the magazine instead.

This release carries one community contribution, from
[@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Added

- **Search for a magazine when its barcode lookup falls short.** The periodical
  confirmation card now has a **Wrong or missing publication? Search magazines**
  section. Search Google Books by magazine title, then choose **Use result** to
  fill the card's publication title, ISSN and issue date. Check them and choose
  **Add confirmed issue** as before. A plain **Search exact barcode on the web**
  link sits beside it.
  - Choosing a result never adds an issue by itself. It only fills the card.
  - The scanned barcode and its 2- or 5-digit add-on stay the issue's identity.
    A result can correct the publication, but it cannot change which issue you
    scanned.
  - An ISSN is accepted only if its check digit is valid.
  - If the issue is already in your library, or in Trash, confirming opens it
    (restoring it from Trash first). No second copy is added.
  - Covers from search results appear in the result list only. They are not
    saved with the issue.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#136](https://github.com/dgahagan/shelf/pull/136).

## [0.46.0] - 2026-09-21

Until now, deleting something in Shelf deleted it for good. A wrong click on
**Delete** took the item and everything attached to it: its copies, tags, loans,
reading history and related-media links. Nothing could bring any of it back
except a database backup. Removing a copy was just as final.

Shelf now has a **Trash**. Deleting an item or removing a copy moves it there
with everything attached. **Restore** puts it back exactly as it was. Only an
admin can delete something permanently, and nothing is ever deleted on a timer.
The three releases before this one made that safe, one piece at a time. This is
the one you can see.

This release also carries three community contributions: a Dutch
national-bibliography lookup from
[@MartinZwolle](https://github.com/MartinZwolle), and the first two pieces of
Discogs support from [@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Added

- **A Trash page.** Open it from the account menu, under **Library**. Editors
  and admins can see it. It lists deleted items. It also lists copies removed on
  their own, grouped under their item. An item that was on loan when it was
  deleted is marked **Loaned**, because the loan is still open and still counts
  against its borrower.
  - **Restore** (editor or admin) puts an item or a copy back as it was. You
    cannot restore a copy whose item is also in Trash. Restore the item instead,
    and its copies come back with it.
  - **Delete permanently** (admin) removes one item or copy for good, with
    everything attached to it. It cannot be undone.
  - **Empty expired** (admin) permanently deletes everything that has been in
    Trash longer than the retention window. **Show expired only** shows just
    those rows.
- **A retention window and a reminder, not a timer.** Settings → Library →
  **Trash** sets how many days a deleted row waits before it counts as
  *expired*. The default is 180 days, and **0** turns the reminder off. When rows
  pass the window, every admin sees a banner at the top of each page with a link
  to them. **Dismiss** hides it on every device until more rows expire. Nothing
  is deleted until an admin says so.
- **Scanning something in Trash tells you so.** In Lend, Return, Move,
  Inventory, Lookup and Quick Rate, a scanned item that is in Trash is not lent,
  moved, rated or marked. The card says *In Trash since* the date it was
  deleted, with a **Restore** button. Scan again after restoring to carry on.
  In Add mode, scanning it restores it (*Restored from Trash*) and does not add
  a second record.
- **Dutch books are looked up in the Dutch National Bibliography.** An ISBN in
  the 978-90 or 978-94 group is now looked up in the KB's Nederlandse
  Bibliografie Totaal first, before Open Library. This works the same way the
  DNB lookup does for German ISBNs and the SBN lookup does for Italian ones.
  Older records often carry only an ISBN-10, so the lookup asks for both forms.
  An ISBN the KB does not hold falls through to Open Library as before.
  Contributed by [@MartinZwolle](https://github.com/MartinZwolle) in
  [#139](https://github.com/dgahagan/shelf/pull/139)
- **A place to save a Discogs token.** Settings → Integrations has a new
  **Discogs** section. It stores a personal access token encrypted, like every
  other credential, and never shows it back to you. Nothing uses the token yet.
  The Discogs lookup it enables will come in a later release, and MusicBrainz
  stays the source of a music release's identity. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#141](https://github.com/dgahagan/shelf/pull/141)

### Changed

- **Delete now moves things to Trash.** This covers **Delete** on an item page,
  **Delete Selected** in Browse, **Remove copy** on the item page, and the
  Audiobookshelf **Move Excluded Items to Trash** cleanup (it was **Remove
  Excluded Items from Shelf**). None of these deletes anything now. While an
  item is in Trash it is gone from Browse, Home, Stats, Store Mode, the valuation
  report and every count, the same as before.
- **A sync does not bring back what you moved to Trash.** Audiobookshelf, Komga,
  RomM and Hardcover skip an item that is in Trash and count it under **In
  Trash** in their summary. If you exclude a library, clean up, and then include
  it again, restore the items you want from Trash first, then sync.
- **Editors delete to Trash; only admins delete for good.** Editors keep the
  **Delete** button they had, and they can restore. Permanent deletion is
  admin-only. Viewers cannot delete, so they do not see Trash.

Deliberately left out, and worth knowing:

- **Nothing you deleted before this upgrade comes back.** Those deletes were
  permanent when you made them, so Trash starts empty.
- **Merging two items still removes the merged record.** The merge can copy the
  identifier of the record it removes onto the one you keep. A trashed record
  would still hold that identifier and block the merge. Undoing a merge is not
  something Trash does.
- **Trash is not in the CSV export or the portable archive yet.** Both contain
  only what is not in Trash. The database backup (Settings → Data) carries
  everything, Trash included. A later release adds Trash to both exports.
- **There is no undo button at the moment you delete.** Trash is the undo.

### Internal

- **Discogs provider foundation.** A service module that searches Discogs for
  an exact release and looks it up by ID. Nothing calls it yet. Requests to
  `api.discogs.com` are paced at 1 per second. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#137](https://github.com/dgahagan/shelf/pull/137)

## [0.45.1] - 2026-09-21

A Trash you can restore from has a problem that the Trash page does not show.
A trashed item still owns its ISBN or UPC, because the database's uniqueness
rules can still see the row. So when you scan that book again, or a sync finds
it again, Shelf has to choose: bring the old row back, leave it alone, or refuse.
Before this release nothing made that choice. The write went straight into the
uniqueness rule and failed, or went past it and made a second copy of the book.
Shelf has about twenty separate duplicate checks, and all of them would have
needed the same fix.

This release makes that choice in one place for each kind of write, before
anything can be trashed. Nothing you can see changes. No part of Shelf puts an
item in Trash yet, so every rule below exists and is tested, but you cannot
reach it. The Trash itself follows in a later release.

### Internal

Not user-visible, but it is what the release is made of:

- **Re-adding a trashed item brings it back.** Scanning it, adding it from a
  catalogue search, Photo Intake, Store Mode, a manual add, a music, periodical
  or Hardcover add, a CSV import and an archive import all restore the trashed
  row and do not make a second one. The restored row keeps everything stored on
  it: its cover, notes, copies and, for a CD, its release details. The only
  change is to ownership, and only toward owned: re-adding a wishlisted book as
  owned makes it owned. The scan and add screens say **restored**, not
  **added**. A periodical re-add opens the restored issue and shows no message.
- **A sync never brings back what you deleted.** Audiobookshelf, Komga, RomM and
  Hardcover skip a trashed item and count it as **In Trash** in their summary.
  They do not count it as an error, and they do not add it again. You deleted
  it on purpose, and a background job should not undo that.
- **An edit that would clash with a trashed item is refused.** For example,
  changing an ISBN to one that a trashed item holds is refused. The message
  names the trashed item and tells you the two ways out. A bulk edit checks
  every selected item first, so a mixed selection is refused as a whole and
  nothing is half-changed.
- **Where two live rows could match, the live one wins.** A title match in a
  CSV import is one example. A trashed row is restored only when no live row
  matches. Otherwise, if you deleted one of two equal rows and imported again,
  the deleted one would come back.
- **Merging two items keeps the trashed copies of the item that goes away.**
  They move to the item you keep, so you can still restore them. Before, they
  were deleted with the merged item.
- **Trashing a copy also removes its primary flag.** 0.42.5 listed this as a
  known rough edge. Trashing an item's only primary copy and then adding another
  copy no longer hits the one-primary-per-item rule. A restored copy comes back
  as a secondary copy, or as the primary when the item has none.
- **Tag counts and the lent-out badges ignore trashed items**, the same as the
  rest of Browse already does.

Deliberately unchanged, and worth knowing:

- **Nothing is hidden from you, and nothing is recoverable yet.** Deleting an
  item in 0.45.1 still deletes it permanently, exactly as before.
- **A catalogue re-add of a video game or a DVD does not restore.** These
  searches match on title, not on an identifier, so they cannot be sure which
  row you mean. They add a new row. Whether they should restore is a decision
  for the Trash release, made before you can reach it.

## [0.45.0] - 2026-09-20

A synced library and a hand-typed one look identical once they are in Shelf, and
most of the time that is exactly right — an item is an item. But it leaves some
questions with nowhere to go. Which of these games came from RomM? Did that CSV
import actually land? What did Photo Intake add last night? Browse could not
answer any of them, because nothing in it knew where a row had come from.

Browse now has a **Source** filter, sitting in the filter bar beside the others
and cross-filtered like the others, listing only the sources your library
actually contains. RomM games get a little extra: a **RomM ↗** badge on the card
that opens the game where it lives, without going through the item page first.

The Source filter, the RomM badge, the Settings sidebar and the Komga series fix
are all [@sudo-rpaisley](https://github.com/sudo-rpaisley)'s work.

### Added

- **A Source filter in Browse.** Narrow the catalog by how an item arrived — a
  RomM, Komga or Audiobookshelf sync, a metadata provider, a CSV import, Photo
  Intake, or by hand. The dropdown lists only the sources your library contains,
  with cross-filtered counts like every other filter, and the choice is carried
  in the URL and the filter chips. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#131](https://github.com/dgahagan/shelf/pull/131).
- **Open in RomM from a Browse card.** A RomM-backed game shows a small
  **RomM ↗** badge that opens it in RomM, using the Browser URL when one is
  configured. Nothing is looked up until it is clicked. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#131](https://github.com/dgahagan/shelf/pull/131).

### Changed

- **Settings sections move to a sidebar.** The four launcher cards become a rail
  beside the content on a wide screen and a compact row above it on a narrow
  one. Sections, forms and stored values are unchanged. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#129](https://github.com/dgahagan/shelf/pull/129).

- **Generated build output is restamped by CI, not by hand.** Since 0.44.0 a
  pull request leaves `static/css/app.css`, the `SW_VERSION` value in
  `static/sw.js` and README's test-count badges out of its diff — but somebody
  then had to remember to regenerate them on `main` after merging. A push to
  `main` now does it itself, in one bot commit touching only the generated paths
  that actually changed, and the test, CSS and E2E jobs run against that commit
  rather than the one that arrived. Nothing about what a release contains
  changes; this closes the window in which `main` could carry a stylesheet that
  did not match its own templates.

### Fixed

- **A Komga series no longer splits into one series per volume.** When Komga
  appends the volume to the series title, `One Piece (21)` is filed under
  **One Piece**; a four-digit year such as `Batman (2016)` is kept, because it
  names a distinct run. The next Komga sync repairs rows already split.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#133](https://github.com/dgahagan/shelf/pull/133).

## [0.44.0] - 2026-09-20

A novel, its audiobook and the film made from it are three different things, and
Shelf has always insisted on that — three records, three covers, three scan
histories. It was right to. But it left you with no way to say they belong
together, so the connection lived only in your head, and the item page gave no
hint that the other two were even in the collection.

Related Media is that connection, made explicit and made by hand. Link an item
to another as a **Format**, a **Related** item or an **Adaptation**, and every
item in the group shows the whole group — including the ones it reaches only
through a third item. Shelf does not guess: nothing is linked because two titles
look alike.

Much of this release is [@sudo-rpaisley](https://github.com/sudo-rpaisley)'s
work — both the Related Media item page and the account menu refresh below.

### Added

- **Related Media on the item page.** A panel below an item's tags shows every
  item connected to it, with direct links distinguished from the ones reached
  through the wider group. Editors and administrators can search the catalogue
  and add a **Format** (another edition or format of substantially the same
  work), **Related** (a deliberately broad "these belong together") or
  **Adaptation** (a work carried into another medium) relationship; viewers see
  the group read-only. Removing a direct link can split a group, and leaves the
  other links intact. The search will not offer an item already in the group, so
  you cannot add a redundant edge just to make a transitive member direct.
  Relationships are manual only — Shelf infers nothing from similar titles.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#130](https://github.com/dgahagan/shelf/pull/130)

### Changed

- **A pull request no longer carries generated build output.** `static/css/app.css`,
  the `SW_VERSION` value in `static/sw.js` and README's two test-count badges are
  regenerated on `main` after merging, so contributors leave them out. Run `make css`
  and `make badges` to see your work — just not in the commit. This removes a class of
  merge conflict nobody wrote: both files are single lines, so any two pull requests
  that touched a template used to collide on them regardless of what each one actually
  changed. A new `generated-output` check refuses a pull request that includes them and
  says how to back each one out; the staleness checks report instead of failing there,
  and still fail on `main` and locally. E2E now rebuilds the stylesheet first, so a pull
  request is tested against the CSS its own templates ask for.

- **The account menu says who you are and groups what it holds.** The trigger
  shows your name and role, the panel opens with both, and its entries fall into
  three groups — Account (profile and password), Administration (Settings and
  Logs, for admins only) and Sign out. The menu and its items now carry proper
  menu roles and labels for a screen reader. Nothing about sign-in or who can
  reach what has changed. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#128](https://github.com/dgahagan/shelf/pull/128)

## [0.43.0] - 2026-09-19

Shelf has always had a separate media type for children's books. It never earned
its keep: a kids book was filed, scanned, searched, edited and counted exactly
like any other book, so the only thing the type really did was split your books
into two piles and make you remember which pile a title was in. Worse, it was a
one-way door — a book filed as a kids book could not be found by a filter for
books, so a shelf of 200 books that quietly held 40 kids books reported 160.

This release retires the type. On first boot every kids book becomes an ordinary
book carrying a `Kids` tag, which is what the distinction always was: a label,
not a kind. Nothing is lost — the books are all in one pile now, and the tag
still tells you which ones are for the children. Two related pieces land with
it, because a tag can only do that job if it survives a backup: tags now travel
through the CSV export and the portable archive.

**Read the upgrade note before you upgrade.** The conversion is one-way, and
merging is part of it — a kids book that shares an ISBN or barcode with a book
you already own is folded into that book rather than left beside it as a
duplicate.

### Changed

- **Kids books are now books carrying a `Kids` tag.** `kids_book` was a media
  type with no behaviour of its own — every place it appeared, it sat beside
  `book` doing the same thing. On first boot every kids book is rewritten to a
  `book` with the `Kids` tag, and one that shares an ISBN or barcode with a
  book you already have is merged into it, keeping that book's own details and
  moving across the tags, copies, history, loans, wishlist membership and
  ownership. This is one-way: the way back is a backup taken before the
  upgrade **and** the image you were running, since restoring through this
  version converts the restored database again.
- `kids_book` is still accepted on **input** — from a CSV, a portable archive,
  or a device whose cached form still offers it — and is stored as `book`.
  From a CSV or an archive it also adds the `Kids` tag, because a file that
  says `kids_book` is making a statement about the book.

### Added

- **A `tags` column in the CSV export and import.** Tags are `; `-separated.
  Import is additive: it adds tags and never removes one, so a file from an
  older Shelf with no `tags` column imports exactly as before.
- **Tags in the portable archive carry an optional media-type scope**, and
  archives written before this release still import — their tags arrive
  global, which is what they were. An existing tag keeps its own scope.
- A nullable `media_type` scope on tags. It is advisory: nothing refuses or
  strips an association because of it, and nothing sets it yet.

### Fixed

- **Merging two items no longer silently drops the merged-away row's wishlist
  membership.** Every child table of an item cascades on delete, and list
  membership was not being moved across first, so the want disappeared with no
  error and no way to recover it. This affected every merge, not only the ones
  this release performs.

## [0.42.5] - 2026-09-18

0.42.4 gave every read of an *item* a single filtered view to go through, so
that a Trash you can restore from could be built without any of Shelf's 172
item reads forgetting to skip the deleted ones. It left the physical copies of
those items — the second paperback, the one at the cabin, the one you lent out —
out of that arrangement, on the stated grounds that copies are read in few
places and all of them flow through one function.

That was not true, and it had not been true when it was written. Copies are read
in 31 places, and only 10 of them go through that function. The other 21 are
hand-written queries spread across seven files: your shelf totals, the arrange
page, the inventory sheet, the cover review queue, merging two items, ordering a
shelf, and the archive export. Worse, 0.42.4's build check could not see any of
them — the pattern it matched stopped at the word `items` and never noticed
`item_copies`, so the rule it enforces had a hole exactly the width of this
release. Had the Trash landed next, it would have started marking copies deleted
with twenty readers still counting them: a shelf reporting more copies than it
holds, an inventory audit asking you to find a copy you had thrown away.

This release closes that, the same way and with the same discipline. Nothing you
can see changes, and nothing is deleted yet. The whole of the proof is that the
existing suite passes untouched — 3480 unit tests and 255 end-to-end, plus a new
set that hand-marks a copy deleted and checks each surface, because nothing in
Shelf can produce that state yet. The Trash itself still follows in a later
release.

### Internal

Not user-visible, but it is what the release is made of:

- **Every read of a physical copy goes through one view, `copies_live`**,
  created fresh on each database connection beside `items_live`. It hides a copy
  two ways: the copy's own deleted mark, **and** its item's. That join is the
  design decision — it means trashing an item will not have to write to its
  copies at all, and the readers that never look at the item — per-location
  shelf totals, shelf ordering, shelf position — stop counting a trashed item's
  copies without needing a line of their own.
- **Three reads deliberately stay on the real table**, and they are one class,
  not three exceptions: each exists to predict a clash with a uniqueness rule,
  and a deleted row still holds its slot. So a new copy is numbered from what
  the constraint can see. Add a third copy after deleting the second and it
  becomes copy 3 — the number of a deleted copy is never handed out again.
- **The build check, `make check-deleted`, now covers both tables and matches
  `JOIN` as well as `FROM`**, which is the hole that let this one through. It
  counts how many reads each exemption is allowed to cover, so a new read cannot
  quietly hide inside an existing one.
- **The view is temporary, by connection**, so it never lands in a backup file.
  A backup taken with deleted rows present was checked against the real file: no
  views in it, and every row still there with its mark intact. A restore can
  neither drop a row nor resurrect one.

Deliberately unchanged, and worth knowing:

- **Nothing is hidden from you, and nothing is recoverable yet.** No code marks
  a copy or an item deleted. Removing a copy in 0.42.5 still removes it,
  permanently, exactly as before.
- **One rough edge is known and is the next release's to fix.** If a copy is
  marked deleted while it is still flagged as the item's primary, adding
  another copy to that item is refused cleanly — a plain error, nothing
  half-written. Nothing in Shelf can reach that state today; the Trash release
  demotes the flag in the same step that marks the copy, which is where the fix
  belongs.

## [0.42.4] - 2026-09-18

Deleting something in Shelf is permanent and immediate. There is no undo, and
nothing to look in when you remove the wrong item — the row is gone, and with a
copy, so are its condition, acquisition date, price and provenance. The answer
is a Trash you can restore from, and the hard part of that is not the Trash
page. It is that Shelf reads an item in 172 places, across scanning, Browse,
Series, Stats, sync, export and the share links, and every one of them would
have to remember to skip the deleted ones. A single place that forgot would
show you an item that is not there any more.

This release does that half on its own, while nothing is actually being
deleted. Every one of those reads now goes through a single filtered view, and
a build check refuses any new read that bypasses it. Nothing you can see
changes. The point is that if a read had been missed, the miss shows up in the
test suite now rather than in your library later. The Trash itself follows in a
later release.

### Changed

- **Two migrations run on first launch after upgrading.** They add a
  `deleted_at` column to your items and to your copies, and leave it empty
  everywhere. They need no action from you and are quick on a large library —
  no row is rewritten. Nothing writes to the column and nothing filters on it,
  so every item, copy, count, filter badge, export and share link shows exactly
  what it showed before.

### Internal

Not user-visible, but it is what the release is made of:

- **Every read of an item goes through one view, `items_live`**, created fresh
  on each database connection and filtering out anything marked deleted — 172
  read references across 41 files. Nine reads deliberately stay on the real
  table, each annotated with the reason it must still find a deleted row:
  scanning the barcode of something you already own, and the CSV importer's
  duplicate check, are both places the Trash will want to offer you a restore
  instead of a duplicate.
- **A build check, `make check-deleted`, fails on any new direct read**, so the
  rule holds for code nobody has written yet. It counts how many reads each
  exemption is allowed to cover, which stops a new read from quietly hiding
  inside an existing one.
- **The view is temporary, by connection**, so it never lands in a backup file.
  A backup downloaded from Settings still contains no views and still restores
  into Shelf unchanged — checked against the real file, not just in tests.

Deliberately unchanged, and worth knowing:

- **Nothing is hidden from you.** The column exists; no code sets it. Deleting
  an item in 0.42.4 still deletes it, permanently, exactly as before. If you
  are waiting for undo, it is not here yet.
- **Opening `data/shelf.db` yourself still works the way it always did.** The
  view lives only inside Shelf's own connections, so a query you run against
  the file with `sqlite3` sees the plain `items` table. Queries copied out of
  Shelf's own source may name `items_live`, which will not exist there.

## [0.42.3] - 2026-09-17

Some older children's paperbacks were being catalogued as DVDs. Scholastic-era
books from before the modern book barcode carry a shared price-point UPC with a
separate five-digit block printed beside it, and it is that block — not the UPC
— that says which title you are holding. Plenty of scanners read only the UPC
and drop the five digits, and Shelf then sent the bare code down the ordinary
retail path, where the product record for that shared code looks like a disc.
A picture book went into your library as a DVD. Shelf now recognises the bare
code, stops the scan, and asks you to type the five digits. Found in the
[#88](https://github.com/dgahagan/shelf/pull/88) test drive by
[@martialartistslife](https://github.com/martialartistslife) and filed as
[#90](https://github.com/dgahagan/shelf/issues/90).

### Fixed

- **A legacy book UPC scanned without its five-digit supplement is no longer
  filed as a DVD.** Instead of guessing, the scan stops on an amber *"Older book
  barcode: five more digits needed"* card that explains what it is looking at
  and asks for the digits printed to the right of the barcode. Nothing is saved
  and no lookup is spent while it waits. You **type** the five digits rather
  than rescanning — the whole point is that your scanner cannot read them.
  Found in the [#88](https://github.com/dgahagan/shelf/pull/88) test drive by
  [@martialartistslife](https://github.com/martialartistslife), filed as
  [#90](https://github.com/dgahagan/shelf/issues/90)

- **Shelf Fill catches the same barcode, and keeps your place.** Scanning one
  of these codes while filling a shelf shows the same card without leaving the
  page, and the book you resolve is filed into the shelf and position you were
  working on — not dropped into the catalogue unplaced.

- **An empty five-digit box is refused instead of quietly re-posting.**
  Pressing *Look it up* with nothing typed used to send the form and return the
  identical card with nothing to say about why.

Deliberately unchanged, and worth knowing:

- **Your answer is remembered under the full 17-digit barcode, never the bare
  12 digits.** Scan the bare code again and Shelf asks again. It has to: the
  price-point UPC is shared across roughly 100,000 titles, so an answer stored
  against it would be handed to the next Scholastic book you scanned.
- **A barcode whose publisher prefix is not one Shelf has confirmed still falls
  through to the ordinary UPC path**, exactly as before. This change narrows a
  known family of book barcodes; it does not reinterpret retail UPCs in general.
- **The card's *Add it by hand* button appears on the Scan page and not in Shelf
  Fill**, where that panel does not exist. Shelf Fill offers the same fallback
  every card there offers — scan the printed ISBN on the copyright page.
- **An incomplete scan is not written to your scan history.** It is a question
  Shelf asked, not something that happened to your library.

## [0.42.2] - 2026-09-17

Some items could not be edited at all. If the ISBN stored on an item was one
Shelf now refuses — most often an ASIN that an older Audiobookshelf sync had
put in the ISBN field — then every save bounced, whatever you had actually
changed. Fixing a typo in the title, moving the item to another shelf, marking
it read: all refused, with a banner about the ISBN you never touched. The only
way through was to correct or clear an identifier you may have had no way of
knowing the right value for. This release leaves a stored identifier alone
unless you change it yourself. Diagnosed by
[@sudo-rpaisley](https://github.com/sudo-rpaisley) in
[#79](https://github.com/dgahagan/shelf/pull/79), filed as
[#87](https://github.com/dgahagan/shelf/issues/87).

### Fixed

- **An ISBN or UPC / EAN that fails validation no longer blocks other edits to
  the item.** A stored identifier you do not change is left as it is and marked
  on the form; only a value you actually change is validated. This fixes a case
  where an item with a legacy ISBN (an ASIN stored by an earlier Audiobookshelf
  sync) had to be corrected or cleared before the form would save, even when
  editing an unrelated field like the title or reading status. Diagnosed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#79](https://github.com/dgahagan/shelf/pull/79)

- **A stored identifier that fails its check digit is now marked on the edit
  form.** A muted note under the ISBN or UPC / EAN field tells you the stored
  value is not valid, that it is kept as-is unless you change it, and that
  correcting or clearing it is checked as usual. Nothing is rewritten for you:
  no check digit can be inferred, and guessing would be worse than saying
  nothing.

Deliberately unchanged: a value you *do* type is validated exactly as strictly
as before, and a valid ISBN you leave alone still flows through the normal
path — so the stored ISBN-10 it implies keeps being corrected on save, which is
why the rule is "unchanged *and* invalid" rather than simply "unchanged".
Nothing in your library is altered by upgrading; an invalid identifier stays
where it is until you edit it.

## [0.42.1] - 2026-09-17

Scanning the barcode of a book with several authors kept only the first one.
A book by Martin Fowler and Kent Beck was saved as "Martin Fowler", and Kent
Beck was dropped without a word. Searching for the same book by title kept
both, so the result depended on how you added it — and the barcode is how
most books get in. This release keeps every author a lookup reports. It is the
first half of multi-author support, reported by
[@danielgratzl](https://github.com/danielgratzl) in
[#117](https://github.com/dgahagan/shelf/issues/117).

### Fixed

- **A barcode scan keeps every author Open Library lists, up to five, in the
  order Open Library gives them.** The first name is still the primary author:
  sorting by author, the Stats page's **Top Authors** chart and the other
  places that read "the author" all use it, exactly as before.

### Changed

- **Every metadata lookup now builds the author list the same way.** Open
  Library, Hardcover and Google Books drop blank names and exact repeats, keep
  the source's order, and save nothing (rather than an empty value) when no
  author is known. Deliberately, two spellings of one name — "Stanisław Lem"
  and "Stanislaw Lem" — are both kept: Shelf cannot tell a second spelling
  from a second person, and guessing wrong would silently drop a co-author.
- **Scanning a book with several authors can take up to about a second and a
  half longer.** Open Library needs one request per author, and Shelf spaces
  its requests to stay within that service's limits. A one-author book takes
  no longer than before. The five-author cap keeps this bounded.
- **A malformed author field from a lookup service is now treated as no
  match** instead of being saved as a garbled author.

Items already in your library are not changed. A book you scanned before this
release keeps the single author it was saved with; edit the item to add the
others, or delete and rescan it. Filtering to a single author and author pages
are the second half of #117 and are not in this release.

## [0.42.0] - 2026-09-16

Until now every item in Shelf was either something you own or something on
your wishlist. A book you read from the library, or borrowed and gave back,
had to be one or the other — and a Goodreads import put every book you had
read but did not own onto your wishlist. This release adds the third state:
an item can be **neither owned nor wishlisted**, and stays in your catalogue
with its reading status and dates. It finishes the work 0.41.1 started.
Requested by [@Easily9992](https://github.com/Easily9992) in
[#125](https://github.com/dgahagan/shelf/issues/125).

### Added

- **Separate "I own this item" and "On my wishlist" checkboxes on the edit
  page.** Untick both for a book you read but don't own. The wishlist box is
  greyed out while *I own this item* is ticked: an owned item is never on the
  wishlist, and Shelf refuses a save that tries it.
- **A fourth Owned filter in Browse: *Not owned or wishlisted*.** The four
  counts (All, Owned, Wishlist, Not owned or wishlisted) now always add up.
- **Add to or remove from the wishlist in bulk.** Browse's bulk bar has a new
  **Wishlist** control. Removing an item from the wishlist does not delete it
  or its reading history. A selection that mixes owned and wishlisted items
  is refused as a whole when you try to wishlist it, and nothing is changed.
- **Scanning a wishlisted item in Add mode marks it owned.** The scan card
  says *Now owned — was on your wishlist*, and the item leaves the wishlist
  instead of being added a second time. This works for ISBNs and for DVDs and
  games scanned by UPC. Scanning it in Wishlist mode changes nothing.
- **A way to clean up a wishlist a Goodreads import filled.** The Import and
  Export guide has a new section, *Cleaning up a wishlist after a Goodreads
  import*: filter Browse to Wishlist + Read, select all, and remove them from
  the wishlist. Deliberately, Shelf does not do this for you — a book you read
  and now want to buy belongs on the wishlist, so the choice is yours.

### Changed

- **Goodreads and StoryGraph imports no longer put books you don't own on
  the wishlist.** A book you read or are reading but don't own now imports as
  neither, keeping its status and dates. Only a *to-read* book you don't own
  goes on the wishlist, and only with **Import "to read" books as wishlist**
  on — with it off, that book also arrives as neither. Books you already
  imported are not changed; see the clean-up section above.
- **CSV import reads the `wishlisted` column.** An owned row is never put on
  the wishlist (`owned=1, wishlisted=1` imports as owned, without an error);
  otherwise the row's own `wishlisted` value decides. A file with no `owned`
  column is read as an export from an earlier Shelf, where `wishlisted=1`
  meant not owned. In **Update** mode, a file with no `owned` or `wishlisted`
  column leaves that part of every matched item as it was. Export → import
  now round-trips all three states.
- **The valuation counts only what you own.** **Valuate all**, the
  collection total, the Stats page's **Est. Value** and the insurance report
  now leave out wishlist items and items you track without owning. **If your
  wishlist items had values, your totals and reports will be lower after the
  upgrade by that amount.** The value-over-time chart keeps its earlier
  points as they were recorded. **Valuate** on a single item still works
  whether you own it or not.
- **The Stats page's Owned tile counts owned items directly**, so an item
  that is neither is not counted as owned.
- **Store Mode caches only what you own and what you want.** An item you
  track but neither own nor want reads **Not in library**, and scanning it
  queues it like any unknown barcode: on the next sync Shelf adds that
  existing item to your wishlist instead of creating a new one.
- **Series → Check completeness counts a neither volume as missing.** Its
  **Add to wishlist** button puts that existing item on the wishlist rather
  than adding a second copy. A series card reads, for example,
  *1 owned · 1 wishlisted* instead of counting every unowned volume as
  wishlisted.

## [0.41.1] - 2026-09-16

Shelf has always treated "I don't own this" and "this is on my wishlist" as the
same fact — one flag doing two jobs. That works until you want to record a book
you read at a library and returned, or one you borrowed and gave back: you own
no copy, but you don't want one either, and Shelf had nowhere to put that. This
release separates the two facts. Nothing changes on screen today; it is the
groundwork a later release builds the third state on.

### Changed

- **Your wishlist is now its own list rather than a side effect of not owning
  something.** Four migrations add two tables, seed a list named *Wishlist*,
  and put every item you had marked as not owned onto it. **Nothing changes on
  screen** — every badge, filter, count, share link and Store Mode verdict
  shows exactly what it showed before, and no action is needed from you.
  What changed is underneath: wanting a copy and lacking one are now recorded
  separately, which is what lets a later release add the third state for a book
  you have read but do not own.
- **Marking something owned takes it off your wishlist**, everywhere that can
  mark it — the item page, bulk edit, a Shelf Fill scan that places it, an
  import. You do not wish for what you have. This was already true in effect;
  it is now a rule the app enforces in one place rather than a habit each
  screen kept on its own.
- **Portable archives and CSV exports carry wishlist membership.** Each item in
  an archive gains a `wishlisted` key, and the CSV export gains a `wishlisted`
  column at the end — `1` for an item on your wishlist, `0` otherwise. An
  archive or CSV written *before* this release imports unchanged: with no key
  present, Shelf derives membership from the item's owned flag, which is
  exactly what that file already meant. Deliberately, the new CSV column is
  read on import but does not yet override the owned flag — that arrives with
  the release that makes the two genuinely independent.

## [0.41.0] - 2026-09-11

Shelf has understood physical copies for several releases — Shelf Fill can scan
one copy onto a shelf without moving the other, Arrange keeps duplicates
distinct, and a copy has always had room for its condition, what you paid and
where it came from. What it never had was a way for you to *make* one. The only
thing that produced a second copy was merging two items, which is a side effect
rather than a way to say "I own two of these", and the condition, acquisition
and provenance fields had no way to be filled in at all. This release gives
copies a place on the item page: add one, fill it in, and remove it when it
goes.

### Added

- **Add, edit and remove physical copies from the item page.** **Add copy**
  records a second or third of the same title — two copies of a novel on
  different shelves, a reading copy and a signed one. Each row gets an **Edit**
  panel holding its location, condition, acquired date, source, price,
  provenance and its own copy barcode. Condition is free text with suggestions
  (New, Fine, Good, Fair, Poor, Ex-library), so grade your own way if you
  prefer. An item with one copy still shows the single Location line; a second
  copy turns it into a numbered list.
- **A copy barcode you set here is what Shelf Fill scans.** Give one copy its
  own barcode and scanning it shelves that exact copy instead of the primary
  one. Until now nothing could write that field, so the feature had no way to
  be used.
- **Editing a copy's location clears the shelf position it had on the old
  shelf.** A position means nothing on a different shelf, so it is not carried
  across. Arrange the new shelf to place it.

### Changed

- **Every location on an item page is now a link** into Browse, filtered to
  that location. The filter matches that node and nothing nested inside it —
  clicking a shelf shows what is on that shelf, and clicking a room shows only
  what is filed on the room itself, not what sits on its shelves.
- **Removing the copy marked primary promotes the next one**, and the item's
  location follows it. Removal is permanent and is behind a confirmation that
  names what is lost: that copy's condition, acquisition details and provenance
  are deleted and cannot be restored. Removing the last copy leaves the item in
  your catalogue with no location, which is a legitimate state and not an
  error.
- **Adding, editing and removing copies needs an editor or admin account.**
  Viewers see the copies list and none of the controls.

## [0.40.1] - 2026-09-11

Nothing in this release changes what Shelf does. It exists because the checks
that have to pass before a release can ship had come to depend on a free
third-party lookup quota, and that quota ran out twice — once mid-development
and once at the 0.40.0 release itself, which then waited seven hours for the
allowance to reset before it could go out. The tests now answer that question
locally, so a release is held up by Shelf's own code and nothing else.

### Fixed

- **Releases no longer wait on a third-party daily allowance.** One browser test
  needed a live barcode lookup to succeed in order to check what Shelf says when
  a product is found but no metadata source covers its format. The free tier
  allows 100 lookups a day, a full test run spends several, and once the day's
  allowance was gone the test failed for a reason that had nothing to do with
  the code. That test now uses a recorded copy of the provider's response, and
  no test that runs before a release calls out to the internet at all.

### Added

- **A separate check that the recorded copy is still faithful.** A recording can
  drift from what a provider actually serves and nobody would notice. One test,
  run by hand at each release rather than on every change, asks the live service
  the same question and compares. It spends a single lookup, and if the day's
  allowance is already gone it reports that it could not check rather than
  failing the release.

### Changed

- **Scanning is unaffected.** The lookup endpoint is now read from configuration
  instead of being fixed in the code, so the tests can point it at a local
  stand-in. Left alone it resolves to exactly the same address as before, at the
  same request pacing. The new `SHELF_UPC_LOOKUP_URL` setting is for the test
  suite; leave it unset.

## [0.40.0] - 2026-09-10

Shelf could always store an item no database has heard of — a self-published
book, a home-made compilation, a zine — but there was no way to *reach* the form
that does it. Manual entry lived inside the barcode scanner's not-found card, so
you first needed a valid barcode that failed to resolve before Shelf would offer
to let you type. Typing a title into the scan box, which is what people actually
did, returned an error and nothing else. This release gives manual entry its own
way in, from five places.

### Added

- **Add by hand** — a standalone manual entry panel on the Scan page, needing
  nothing but a title. Every media type including the music formats and
  magazines, an optional ISBN or UPC that is filed into the right column on
  its own, and wishlist mode. Five ways in: the Scan page itself, Home's quick
  actions, an empty title search (carrying what you typed through as the
  title), the error card you get when the scan box cannot read what you typed
  — which is what happens when you type a title into it — and **Add another
  like this** on any item's page, which prefills the author, publisher, year,
  media type, platform, series and location from that item. The creator field
  renames itself per media type: Author(s) for books, Developer for games,
  Director for discs, Artist for music. Closes
  [#120](https://github.com/dgahagan/shelf/issues/120).

  Two things it deliberately does not do. A hand-typed record or magazine is
  stored as a plain item, with no pressing or issue record behind it — no track
  list, no catalogue number, and it does not appear in the Music page's release
  browser. You catalogued what you own; you did not identify a particular
  pressing, and the form does not pretend otherwise. And an item added with no
  ISBN or UPC is not checked for duplicates: there is nothing reliable to match
  on, and matching on title alone would refuse the second copy of a book you
  own twice.

### Fixed

- Two documentation pages described an **Add a copy** control on the item page
  that has never existed. The page now has a real control for prefilling a new
  item from an existing one, named **Add another like this** so it does not
  collide with physical copies, and the docs describe what actually ships.

## [0.39.0] - 2026-09-09

Shelf has always fetched cover art automatically, and **Retry missing covers**
has always swept up what the first pass missed. Both only ever worked on books.
That is deliberate — the automatic chain falls back to a book-catalogue title
search, and turning it loose on a disc once wrote a novel's cover and ISBN onto
a DVD — but it left every cover-less disc, game and record with no route at all
except finding each item by hand. Worse, an item with no findable cover stayed
on the missing-covers count forever, so the number never reached zero and
stopped meaning anything. This release adds a queue that walks those items one
at a time and lets you record that a cover genuinely does not exist.

### Added

- **Cover review queue.** Settings → Data → Maintenance → **Review covers
  needing attention** walks every cover-less item one at a time, with the cover
  picker inline: search, pick or upload, and each choice advances to the next
  item without leaving the queue. Unlike **Retry missing covers** — which
  sweeps only book-shaped rows, on purpose, because the automatic chain once
  wrote a novel's cover and ISBN onto a DVD — the queue shows **everything**,
  discs, games and music included, because a person is deciding rather than an
  algorithm guessing. **Not available** marks an item as genuinely coverless
  and is remembered, so the list converges on zero instead of showing the same
  handful forever; removing a cover puts an item back and clears that verdict.
  The verdict survives a restart and rides along in a portable archive.

### Changed

- The Settings **"N items without a cover"** figure and Home's **Missing
  covers** tile now both exclude items marked **Not available**. They agree
  with each other and with the queue's own count.
- Removing a cover now clears any previous "not available" verdict, which is
  what makes removal the way back from an accidental dismissal.
- The startup cover requeue no longer hands a dismissed item back to the
  automatic chain on every boot. **Retry missing covers** deliberately still
  ignores the flag — with no un-dismiss control yet, it is the one route by
  which an accidental dismissal returns on its own.

## [0.38.0] - 2026-09-08

Merging two owned records that were filed in different rooms has always kept
both physical copies. Only the first room was ever visible. The item page named
one location, the shelf audit called the second copy's room clean, the portable
archive exported a single copy — and Scan's Inventory mode did something worse:
scanning the second copy where it actually sat *moved the first one there*,
quietly undoing the arrangement the merge had preserved. Every part of Shelf
that answers "where is this item?" now counts copies
([#116](https://github.com/dgahagan/shelf/issues/116)).

### Added

- **The item page lists every physical copy**, each with its location and its
  position on that shelf. An item with a single copy is unchanged — it shows
  the one `Location:` line it always did, including for older items that
  pre-date copies entirely.
- **The portable archive carries physical copies.** Export writes every copy
  with its location, shelf position and acquisition details, and import
  restores them exactly. Archives written before this release still import the
  way they always have. Each item is now checked before any part of it is
  written, so a damaged entry is reported by name and skipped whole instead of
  leaving a half-written item, copy and location behind. The rest of the
  archive imports as it always did.

### Changed

- **Scan's Inventory mode reports instead of moving when it cannot tell which
  copy you scanned.** Auditing a shelf and scanning an item that has copies
  elsewhere but none here now answers "Copies at Office and Loft; none here."
  instead of relocating a copy onto the shelf in front of you. **A single-copy
  item still relocates, exactly as before** — that is the common case and it is
  untouched. Only multi-copy items behave differently, and for them the old
  behaviour was destroying the record of where things are.
- **The shelf audit expects an item wherever any of its copies is**, primary or
  not, and shows a count when two copies share one shelf. A room holding a
  non-primary copy used to report clean while that copy sat there unaccounted
  for, so audit results for merged items will look different — and correct —
  the first time you run one after upgrading.

### Fixed

- **Scan's Lookup mode names every room a copy is in**, rather than only one.
- **Re-importing an archive no longer moves an item you already have.**
  Importing over a matching existing item used to overwrite that item's
  location from the archive; it now leaves the item's own copies alone. This
  bug pre-dates copies and affected plain re-imports too.
- **A location change can no longer leave a stale shelf position behind on a
  moved copy.** Every write to a physical copy now goes through a single
  funnel, the same way writes to catalogue items already did.

**Copies are still only created by merging two records, or by importing an
archive that contains them.** There is deliberately no "add a copy" button yet:
until Shelf can tell you where each copy came from, a hand-made copy would be a
row with no history, and the merge case is the one that was actively losing
data.

## [0.37.2] - 2026-09-08

Shelf Fill has always numbered the items you scan onto a shelf, and never told
you. The position was written to the database and shown only if you later opened
that location's Arrange page, so the one thing separating Shelf Fill from the
Scan tab's Move mode was invisible while you used it. It is on screen now.

### Fixed

- **Shelf Fill shows the position each scan takes.** Every filed item's card now
  carries its place on the shelf — `#1`, `#2`, `#3` — assigned in the order you
  scan. Positions belong to the shelf, so filling shelf 1 of one bookcase and
  then shelf 2 of another numbers each from 1.
- **The shelf you picked now says what is already on it.** Choosing a location
  reports how many items are there and which position the next scan will take,
  with a link straight to that shelf's Arrange page. Items that arrived without
  a position — put there before ordering existed, or moved there by the Scan
  tab — are counted separately, because they sort last on Arrange and saying
  otherwise would misdescribe the shelf.
- **The page explains the workflow.** The description said only that items are
  placed; it now says that scans take consecutive positions, that a different
  shelf starts its own numbering, and that any shelf can be reordered later.

## [0.37.1] - 2026-09-08

Four pages that 0.37.0 added could not be reached from anywhere in Shelf. Home,
Music, Periodicals and Shelf Fill all worked if you typed the address, and
nothing in the navigation linked to any of them — so the release notes described
a Home overview that nobody opening Shelf would ever see. This release makes
them reachable. No data is affected and there is no migration.

### Fixed

- **Shelf opens on Home.** Logging in, finishing setup, and clicking **Shelf**
  in the menu bar all go to the Home overview now; before, all three went
  straight to Browse and Home had no link anywhere. If you prefer landing on
  Browse, it is the first tab.
- **Music, Periodicals and Shelf Fill are in the navigation.** Each was a
  working page with nothing linking to it. Shelf Fill appears for editors and
  administrators, matching who is allowed to use it. As with every other tab,
  you can hide the ones you do not want under **Settings → Library**.
- **Home's Collection Mix and Lent out tiles now actually filter.** Clicking a
  media type under Collection Mix — Book, eBook, Audiobook, Kids Book, any of
  them — took you to Browse showing your *whole* collection rather than that
  type, and the Lent out tile did the same. Both passed a filter name Browse
  does not use, so it was dropped without any error. Every other link into
  Browse in the app was checked and was already correct.

### Changed

- **Logs moved into the account menu**, beside Settings. Both are
  administrator-only, Settings already lived there, and the tab row had grown
  long enough that the two of them together were pushing it wide.

## [0.37.0] - 2026-09-08

Thirteen pull requests from [@sudo-rpaisley](https://github.com/sudo-rpaisley),
merged together — far and away the largest release Shelf has had. Shelf has
until now catalogued things you read and things you play. This batch adds the
two families it could not describe — music, where the unit is a specific
pressing rather than a title, and periodicals, where the unit is an issue of
something ongoing — plus two integrations for the digital libraries people
already run beside Shelf, and the screens for putting physical copies in a
particular order on a particular shelf.

It also closes a data-loss bug in item merging that could take your loan
history, tags and physical copies with the row you merged away. If you have ever
merged two items, read the **Fixed** entry below — the damage is not
retroactively repairable, but it cannot happen again.

### Added

- **Music is a first-class part of the catalogue.** A new **Music** page
  searches MusicBrainz by title, artist, barcode or catalogue number, and
  catalogues the *release* rather than the title — so two pressings of the same
  album keep their own country, date, label, catalogue number, packaging and
  medium. Track lists and multi-disc releases are stored with their real side
  and track numbering, so a vinyl A1/B1 stays A1/B1. Formats are **Vinyl**,
  **Cassette**, **CD** and **Digital Music**, reusing Shelf's existing CD type
  rather than inventing a second one. When MusicBrainz reports a medium Shelf
  does not recognise, the add screen asks you to choose rather than guessing.
  Releases sharing a MusicBrainz release group are linked automatically, so the
  vinyl and the CD of one album find each other. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#109](https://github.com/dgahagan/shelf/pull/109)
- **Magazines are catalogued as a publication and its issues.** A **Periodicals**
  page separates the thing you subscribe to from the individual issue on the
  shelf, so a run of one magazine is one publication with many issues rather
  than many unrelated rows. Scanning a 977 barcode resolves the publication from
  its ISSN; the issue number and date stay yours to confirm, because the
  supplement digits on a periodical barcode are not reliable enough to trust
  unattended. The family is named separately from the magazine format, leaving
  room for journals and newspapers later. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#106](https://github.com/dgahagan/shelf/pull/106)
- **RomM integration for digital games.** Connect a self-hosted RomM server in
  Settings → Integrations and Shelf can discover and synchronise your digital
  game library, keeping RomM's own record identity so a re-sync updates rather
  than duplicates. A RomM game is deliberately *not* matched onto an existing
  physical game by title and platform — that would silently turn a cartridge
  into a service-backed item — so it gets its own record, and you can link the
  two yourself. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#100](https://github.com/dgahagan/shelf/pull/100)
- **Komga integration for digital comics and manga.** Connect a self-hosted
  Komga server and Shelf can discover its libraries and synchronise books and
  series, matching on ISBN where one exists. A library's Comic/Manga kind is
  kept separate from Shelf's own media type, so changing one does not silently
  reclassify a manually catalogued item — Shelf asks you to make that change
  explicitly. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#101](https://github.com/dgahagan/shelf/pull/101)
- **Manga is a media type of its own.** Previously manga had to be filed as a
  comic. It now sits in the book family with its own type, so it carries an
  ISBN, belongs to a series, and appears separately in Browse filters and
  statistics. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#105](https://github.com/dgahagan/shelf/pull/105)
- **Shelf Fill: put a lot of things on one shelf, quickly.** Choose a room,
  bookcase or shelf and it stays selected while you scan item after item onto
  it. Items already in the catalogue move without a fresh metadata lookup;
  barcodes Shelf does not recognise fall through to the normal Add pipeline.
  Copy-specific barcodes are supported, so two copies of the same book can be
  placed independently. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#113](https://github.com/dgahagan/shelf/pull/113)
- **Arrange the copies on a shelf into their real order.** Any location gets an
  **Arrange** page where editors and administrators can drag physical copies
  into the order they actually sit in, or order them automatically by Title,
  Creator, Series, Release or Issue. Ordering belongs to the copy rather than
  the catalogue item, so duplicate copies stay distinct and can sit beside one
  another. Issue and release ordering use Periodicals and Music metadata when
  those are present. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#115](https://github.com/dgahagan/shelf/pull/115)
- **Related media groups.** Different forms of the same work — a novel, its
  audiobook, its film adaptation — can be connected explicitly, as `format`,
  `related` or `adaptation`. A group is the connected set of links rather than a
  separate record, so linking A to B and B to C presents all three together, and
  unlinking splits the group naturally. This release is the model foundation;
  matching is manual by design, because a cross-media relationship guessed from
  a title alone is usually wrong. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#114](https://github.com/dgahagan/shelf/pull/114)
- **Scan or edit a retail UPC/EAN on the item edit page.** The Identifiers
  section now takes retail barcodes as well as ISBNs, with the same camera
  scanner used elsewhere. Scanning fills the field only — it does not save or
  trigger a metadata lookup. UPC-A is canonicalised to EAN-13 for storage,
  checksums are validated, and 978/979 Bookland codes are refused because they
  belong in the ISBN field. Shelf's per-media-type duplicate protection applies,
  so the same barcode may repeat across media types but not within one. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#112](https://github.com/dgahagan/shelf/pull/112)
- **Shelf opens on a Home overview.** Home answers "what is happening in my
  library?" — catalogue, owned and wishlist totals, what is currently lent out,
  missing covers, a media-type breakdown and recent additions — while Browse
  stays the place for searching, filtering and bulk editing. Editors and
  administrators also get a **Scan item** shortcut. Nothing new is stored; the
  page is built from existing state each time it is opened. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#108](https://github.com/dgahagan/shelf/pull/108)
- **Settings is organised into four sections.** Library, Integrations, Data and
  Users, with the section you were last in remembered in the browser. Navigation
  and presentation only — every settings form, endpoint and stored value behaves
  as before. Settings remains administrator-only; account and password controls
  stay under **Account**. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in [#107](https://github.com/dgahagan/shelf/pull/107)
- **Manual cover URLs are now available directly in Edit → Artwork.** Paste a
  public HTTPS image URL and choose **Use URL** to apply it immediately through
  Shelf's existing SSRF-safe manual-cover downloader. The action stays on the
  edit page, so unsaved metadata is not discarded; normal file uploads and
  other item edits still wait for **Save Changes**. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#111](https://github.com/dgahagan/shelf/pull/111)

### Fixed

- **Merging two items no longer throws away everything attached to the merged
  row.** The merge moved the scan and reading history across and then deleted
  the row, which silently took its loan history, its tags, its links to other
  formats and — since 0.36.0 — its physical copies, including what you paid,
  where it came from and its condition. All of them now move to the row you
  keep. Where both rows carry the same tag or the same link you get one, not a
  duplicate; copies are renumbered onto the end of the kept row's own; and a
  link between the two rows is dropped rather than becoming a link from the
  item to itself. Merging an item into itself is refused instead of deleting
  it, repeating an id in one request no longer merges it twice, an id that
  matches no row is no longer counted as a success, and two items that are both
  out on loan are refused with a message naming them — check one in first.
  Original finding by [@sudo-rpaisley](https://github.com/sudo-rpaisley), via
  [#79](https://github.com/dgahagan/shelf/pull/79).
  ([#86](https://github.com/dgahagan/shelf/issues/86))

## [0.36.0] - 2026-09-07

Shelf's locations were one flat list. *Office*, *Bookcase 1* and *Shelf 3* sat
side by side as unrelated names, with no way to say that the shelf is in the
bookcase and the bookcase is in the office. The only way to be precise was to
type the whole path into a single name and then keep every one of them
consistent by hand. Separately, a catalogue entry *was* the object: one row,
one location, so if you owned two copies of a book there was nowhere to say
that the second one is the paperback in the spare room. This release pulls
those apart — a location can now sit inside another location, and Shelf has
somewhere to record an individual physical copy. It also puts the barcode
scanner on the item edit page, where you are already standing when you notice
an ISBN is wrong.

Every user-visible change here is the work of
[@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Added

- **Locations can sit inside other locations.** Settings → Library → Locations
  now has an **Inside** picker on both the create form and every existing row,
  so you can build *Living Room / Bookcase / Shelf 1* instead of inventing one
  long name for it. Nesting is as deep as you need and no level is compulsory —
  there is no fixed room/bookcase/shelf shape to fill in. The same label can
  appear under different parents, so *Shelf 1* in the living room is a
  different place from *Shelf 1* in the bedroom. Renaming or moving a location
  rewrites the full path of everything beneath it in one step, so items keep
  pointing at the same place. Shelf refuses to put a location inside itself or
  inside one of its own descendants, and refuses to delete a location that
  still has children — move or delete the children first. Everywhere a
  location is *displayed* — the item page, Browse, CSV export, the archive —
  it shows the unambiguous full path. Your existing locations are unchanged
  and become top-level entries. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#99](https://github.com/dgahagan/shelf/pull/99)
  ([#98](https://github.com/dgahagan/shelf/issues/98))
- **Shelf now distinguishes a catalogue entry from the physical copies of
  it.** A new record holds what belongs to the object rather than to the
  edition: condition, when and where you acquired it, what you paid,
  provenance, a copy note, your own accession barcode, and its location. One
  item can carry several. **This release is the storage layer only** — there
  is no per-copy screen yet, and nothing in the interface looks different. It
  is listed here because it changes what is in your database on upgrade, not
  because there is a new button to press. The item's own **Location** field
  keeps working exactly as it always has and now drives that item's primary
  copy: set it and the primary copy moves with it, clear it and the primary
  copy stays but loses its location. Additional copies are never moved by that
  field. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#99](https://github.com/dgahagan/shelf/pull/99)
  ([#97](https://github.com/dgahagan/shelf/issues/97))
- **Scan an ISBN straight into the item edit form.** The **Identifiers**
  section of an item's edit page has a **Scan ISBN** button that opens the
  camera, the same scanner the Scan page uses, with the same fallback engine
  when a browser cannot drive the first one. It accepts a 13-digit 978 or 979
  barcode and says so plainly when you point it at something else — a DVD's
  UPC will not be silently filed as an ISBN. A successful scan **fills the
  field and selects it; it does not save.** You still press Save, and you can
  still see and correct what it read. If the camera is unavailable Shelf says
  which problem it is: permission denied, or a page not served over HTTPS.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#94](https://github.com/dgahagan/shelf/pull/94)
  ([#92](https://github.com/dgahagan/shelf/issues/92))

**On upgrade**, Shelf runs six migrations, and one of them writes rows: every
item that is marked owned **and** already has a location gets one primary
physical copy created for it. Items with no location get nothing. That
restraint is deliberate — keying the backfill on *owned* alone, as the
original suggestion had it, would have manufactured a phantom physical copy
for every wishlist-shaped or unplaced row in the collection. On one test
database of 1,092 items that would have been 1,012 copies that do not exist.
Your existing flat locations are turned into top-level nodes of the new tree
and are otherwise untouched. As always, back up `data/shelf.db` before
upgrading.

## [0.35.0] - 2026-09-06

When a page's script fails to arrive — a flaky network, a stale cache, a proxy
that drops one file — the page still renders, but nothing on it works. Buttons
do nothing, filters do nothing, and Shelf said nothing at all: the only
evidence was dozens of errors in a browser console nobody has open. This
release makes that failure announce itself. It also adds a way to set a cover
from a link you already have, and reorganises the item edit form, which had
grown into one long undifferentiated column.

Two of the three changes here are the work of
[@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Added

- **Shelf now tells you when a page didn't load fully.** If a page's script
  fails to execute, a red notice appears — *"This page did not load fully —
  reload it."* — instead of the page looking normal while quietly doing
  nothing. The browser console gets one message naming the exact file that
  went missing and what it failed to register, in place of the dozens of
  separate errors the same fault used to produce. A reload almost always
  fixes it, since the failure happens per page load. Shelf deliberately does
  **not** retry the script for you: a silent retry would hide the very signal
  worth seeing, and the reload you would do anyway is more reliable.
- **Set a cover from an image URL.** *Find cover* now has a **Use image from
  URL** field beside the upload control, for when you already have a link to
  the right image. Shelf downloads it and keeps its own local copy — the page
  never hot-links to someone else's server. Public HTTPS links only, to a
  JPEG, PNG, GIF or WebP under 10 MB; links to private or internal addresses
  are refused. This is a real fix for the covers the automatic sources cannot
  find at all, such as a 979-12 ISBN or a DVD with no TMDb match. Contributed
  by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#93](https://github.com/dgahagan/shelf/pull/93)

### Changed

- **The item edit form is now organised into sections.** Editing an item used
  to mean scrolling one long column of every field Shelf has, whether or not
  it applied. The form is now six labelled sections — General, Artwork,
  Series, Identifiers, Location, Media Details — with a row of links at the
  top to jump between them, and the heading shows the item's title and media
  type rather than just "Edit Item". Sections that do not apply to the media
  type are hidden: a video game no longer shows Series and ISBN fields, an
  audiobook shows narrator and duration. **Nothing is hidden out of reach** —
  if an item already has a value in a field its media type would normally
  hide, that section stays visible so you can still see and edit it. No field
  was removed or renamed, and saving works exactly as before. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#96](https://github.com/dgahagan/shelf/pull/96)

## [0.34.0] - 2026-09-05

Shelf and your browser do not always reach Audiobookshelf at the same address.
Shelf commonly talks to it over a Docker network or a LAN hostname, while you
open Audiobookshelf through a reverse proxy on a public name. The **Listen on
Audiobookshelf** and **Read on Audiobookshelf** links on an item page were
built from the address Shelf uses for its own API calls, so in those setups
they pointed somewhere your browser could not follow. There is now a second,
optional URL for the links alone.

This release is the work of [@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Added

- **An optional browser URL for Audiobookshelf links.** Shelf often reaches
  Audiobookshelf over a Docker network or a LAN hostname while your browser
  reaches the same server through a reverse proxy. The **Listen on
  Audiobookshelf** and **Read on Audiobookshelf** links on an item page were
  built from that internal address, so they opened somewhere the browser could
  not follow. Settings → Integrations → Audiobookshelf Sync now has a **Browser
  URL** field, used for those links and nothing else — sync, library discovery
  and cleanup keep using the Audiobookshelf URL above it. Leave it blank and
  nothing changes. It can also be supplied as `ABS_PUBLIC_URL`. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#80](https://github.com/dgahagan/shelf/pull/80)

## [0.33.1] - 2026-09-05

Adding the same item twice at the same moment could file it twice. Every place
Shelf adds something after first checking whether you already own it — Photo
Intake's confirm, *Add* on a video-game or DVD search result, *Add to shelf* on
a Hardcover result — did the check and the write as two separate steps, with a
gap in between. Two confirmations of the same photo, a double-clicked *Add*, or
a retried request could both pass the check and both insert. Titles were the
exposed case: an ISBN or a barcode already had a database constraint behind it
that caught the second write, but a title had nothing.

### Fixed

- **A duplicate is now reported instead of filed.** Photo Intake's confirm,
  *Add* on a video-game or DVD search result, and *Add to shelf* on a Hardcover
  result each take the database's write lock before they check, so the second
  request sees the first one's row and reports "already in library" rather than
  adding a second copy. Nothing changes about a single, ordinary add.
  ([#83](https://github.com/dgahagan/shelf/issues/83))

Photo Intake still checks once, quickly, *before* it looks a book up online —
that check only skips the lookup for something you plainly own, and it no
longer decides anything on its own. Deliberately not done: no uniqueness rule
was added on title. Two editions of one book — a hardcover and a paperback,
different ISBNs — are legitimately separate rows, and a rule against them would
break scanning, manual entry, CSV import and archive import for anyone who owns
both.

## [0.33.0] - 2026-09-05

Importing a CSV was quietly lying to you in two directions. If a row carried an
ISBN-10 — or a hyphenated one — for a book already on your shelves, Shelf did
not recognise it as the same book: the import stopped on a raw database error
instead of reporting a skip, and in update mode the refresh you asked for never
ran. Worse, if the import mode was anything other than the two Shelf knows, it
did not refuse the file — it fell through and *updated*, overwriting metadata on
every matched row. Both are fixed. This release also publishes a roadmap, so the
answer to "is this planned?" is a page rather than a guess. Carrying two fixes
first reported by [@sudo-rpaisley](https://github.com/sudo-rpaisley).

### Added

- **A public roadmap.** [`docs/roadmap.md`](docs/roadmap.md) groups what Shelf
  is likely to grow next into eight themes, with no dates and no ordering — it
  is direction, not a schedule. It also lists the last five releases, and says
  where to suggest something. Feature requests that fit get folded into a group
  rather than sitting unanswered.

### Fixed

- **CSV import now matches an ISBN in either form.** The duplicate check
  compared the raw value from the file, so an ISBN-10 row — or a hyphenated
  one — never matched the ISBN-13 twin already in your library. It failed with
  a raw `UNIQUE constraint failed` error instead of reporting a skip, and in
  update mode the refresh never ran. Matching is now on the canonical ISBN-13,
  and it also finds older rows that still hold an ISBN-10. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#70](https://github.com/dgahagan/shelf/pull/70)
- **CSV import refuses an unrecognised mode instead of updating.** Any value
  other than `skip` or `update` fell through into the update branch, so a
  typo'd mode overwrote metadata on every matched row. It is now rejected
  whole, before the file is read, and nothing is written. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#70](https://github.com/dgahagan/shelf/pull/70)

## [0.32.0] - 2026-09-04

Some books never had an ISBN barcode. Before Bookland EAN, Scholastic and others
printed an ordinary retail UPC plus a five-digit supplement — and the UPC alone
names a publisher and a price band, not a title, so scanning one filed whatever
product happened to share that code. This release teaches Shelf to read those
barcodes properly: it works out which ISBNs the supplement could mean, checks
each one, and asks you which book is in your hand when more than one is real
rather than guessing. A release carrying contributions from
[@martialartistslife](https://github.com/martialartistslife) and
[@mattbasta](https://github.com/mattbasta).

### Added

- **Legacy Scholastic price-point book barcodes can be scanned.** Before
  Bookland EAN, some Scholastic books carried a shared UPC-A identifying a
  publisher and price band, with the title carried in a five-digit supplement
  — so the UPC alone cannot name a book. Shelf now generates only the
  checksum-valid ISBN candidates that barcode implies and verifies each one
  through the normal metadata cascade. A single verified match files itself; two
  verified matches stop and ask which book is in your hand, and that choice is
  remembered for the next scan. A provider being unreachable is never treated
  as "no such book". Contributed by
  [@martialartistslife](https://github.com/martialartistslife) in
  [#88](https://github.com/dgahagan/shelf/pull/88)

### Changed

- **Adding a book by ISBN makes one fewer Open Library request.** The work
  record backs both the author chain and the description, and each resolver
  was fetching it separately — the same document twice, a round trip and a
  rate limiter gate apart. Open Library edition and work requests routinely
  take a second or more each, so scanning now settles noticeably sooner. The
  result is unchanged, including a failed work or author request still
  returning the edition it already had. Contributed by
  [@mattbasta](https://github.com/mattbasta) in
  [#85](https://github.com/dgahagan/shelf/pull/85)

### Fixed

- **UPC-A check digits are validated with the standard weighting** (odd
  positions x3, even positions x1). The weights were reversed, which rejected
  valid retail barcodes such as `036000291452` and `078073003501`. Nothing in
  the app called this validator before now, so no scan was affected — but the
  legacy book barcode support above is its first consumer, and it needs the
  answer to be right. Contributed by
  [@martialartistslife](https://github.com/martialartistslife) in
  [#82](https://github.com/dgahagan/shelf/pull/82)

## [0.31.0] - 2026-09-03

Photo Intake could read a DVD or a game off a shelf photo, but it could not look
one up. Setting a row's type to DVD or Video Game did exactly one thing — it kept
the row out of the book catalogue — so the item landed carrying its title and
nothing else: no year, no description, no cover. This release gives those two
types the lookup the book rows have always had, and it makes the Done panel say
which of the two ways a row can come back empty actually happened.

The lookup runs at the moment you confirm, so rows you confirmed before this
release keep the fields they were filed with — nothing is rewritten in place.
Delete and re-scan the ones you want filled in.

### Added

- **Photo Intake looks up discs and games.** Setting a row to DVD or Video Game
  used to do one thing: keep it out of the book catalogue. The row was filed
  under its title with no year, no description and no cover, and the limitation
  was stated outright in v0.15.0. It is now lifted for those two types — the row
  is looked up on TMDb or IGDB when you confirm, and a hit fills in the year,
  description, series and cover art. CDs are unchanged; there is still no music
  metadata provider.
- **A declined lookup says so.** The Done panel could previously only say a row
  found no metadata, which conflated *we asked and refused the answer* with
  *there was nobody to ask*. Those are now separate, and a declined row points
  you at the item page to fix it.

### Changed

- **The disc and game title match is exact, on purpose.** A spine has to match
  the catalogue once case, punctuation and accents are set aside — `MAD MAX FURY
  ROAD` matches *Mad Max: Fury Road* — but a near miss is refused rather than
  guessed at, so a wrong film is never filed against your row. Measured against
  31 retail titles, the looser guard the book path uses would have accepted
  *Dune* for *Dune: Part Two*. Titles where the spine drops a franchise name
  (*No Way Home*) are declined and marked rather than matched.

## [0.30.0] - 2026-09-03

Shelf kept the key that signs your login sessions in the database, in plain
text, in a row anyone could read. Every database backup carried it, so a backup
file was not just a copy of your collection — it was enough to mint a valid
session token for any account, including the admin. Changing your password did
not help. This release takes that key out of the database, and then takes the
other secrets out of the logs, because the logs are written to the database too
and ride along in the same backup.

There is nothing to do and nothing to set. On the first start after upgrading,
the existing key is **moved** to a file — the value is preserved, so nobody is
signed out and every stored credential stays readable. See
[GHSA-8rv4-m3cc-j9v3](https://github.com/dgahagan/shelf/security/advisories/GHSA-8rv4-m3cc-j9v3),
published with this release.

### Security

- **The JWT signing key is no longer stored in the database.** It is now a
  `0600` file in the data directory (`data/signing.key`), resolved the same way
  the credential-encryption key already was: `SECRET_KEY` if set, else the key
  file, else generated. An existing key is moved there on the first start after
  upgrading rather than regenerated, so nobody is signed out and stored
  credentials stay readable. If the data directory cannot be written, Shelf
  keeps using the key exactly as before and logs a warning naming the reason —
  the hardening is skipped, never the login. The database now holds no key
  material at all, so a database backup is ciphertext and password hashes with
  nothing in it that opens either.

- **A credential that will not decrypt now says so instead of being sent as if
  it were the credential.** A stored API key that does not open under the
  current encryption key logs one warning naming the setting, and reads as
  unset. It previously returned the raw ciphertext, which went to the provider
  as though it were your key — so a replaced or lost `encryption.key` looked
  exactly like a revoked API key, with nothing in the log to search for. If you
  see this, re-enter the affected credential in Settings.

- **A failed notification no longer logs the webhook URL.** Only the target's
  scheme and host are logged, because an ntfy topic URL and a Discord webhook
  both carry their secret in the URL *path* — and those log lines are written
  to the database and ride along in every backup.

- **Outbound request URLs are no longer written to the container log at all.**
  The HTTP client logged the whole URL of every request it completed, which put
  an authenticated ntfy topic — username, password and topic path — into the log
  on every *successful* notification, undoing the redaction on the line above
  it. Any URL that still reaches a log now has its userinfo stripped as well as
  its credential-named query values blanked. Container logs are shareable again.

- **`make check-secrets` now scans Markdown files.** Documentation was excluded
  from the scan, and it is a more likely place for a pasted key to land than
  source is.

### Changed

- **`docker logs` no longer carries a line per outbound request.** This is the
  cost of the leak fix above and it is deliberate: the per-request trace and the
  credential were the same line, and no filter can know which segment of a
  provider's URL path is the secret. Retries are still logged at debug level.

**Deliberately not in this release:** neither key is rotated, and there is no
command to rotate one — the relocation preserves the existing value on purpose,
because regenerating it would sign everyone out and orphan every stored
credential. Restoring a backup taken before 0.30 puts the old row back; the
next start removes it again, so a restore needs no special handling.

## [0.29.0] - 2026-09-02

Scanning an Italian book gave you the least of what is known about it. Open
Library's coverage of Italian publishing is thin, so a 978-88 barcode often
came back with a bare title and no publisher, no year and no author — or with
no match at all — even though the book is fully catalogued in Italy's own
national library network. This release sends those ISBNs there first, the same
way German ISBNs have gone to the Deutsche Nationalbibliothek since 0.11.

Nothing changes for books already in your collection. There is no migration and
no setting to turn on; the new source runs the next time you scan an Italian
ISBN.

### Added

- **SBN as a national metadata source for Italian ISBNs.** An ISBN in the
  978-88 or 979-12 registration group is now looked up in the Servizio
  Bibliotecario Nazionale, the Italian national library network run by ICCU,
  before the general cascade. Title and subtitle are split out of SBN's single
  ISBD title string, the author is stored in display order, and publisher, year
  and language come from the record. No key is needed and there is nothing to
  configure. The scan card and the item page both read `via sbn`, so you can
  see where a row came from. If SBN has no record, the scan falls through to
  Open Library and Google Books exactly as before. Requested in
  [#55](https://github.com/dgahagan/shelf/issues/55) by
  [@alibiss](https://github.com/alibiss), who also identified the endpoint and
  supplied a sample payload.
- **Only a record carrying the exact ISBN you scanned is used.** SBN often
  returns several related records for one query — other editions, other
  printings. Shelf takes only a record whose own ISBN matches the one you
  scanned, preferring one that names an author; anything else falls through to
  Open Library rather than filing a different edition's publisher and year.
- **A book SBN records in two languages is left without a language, not
  guessed.** A bilingual edition — a Greek text with an Italian translation,
  say — carries two language codes, and Shelf files neither rather than
  choosing one for you. You can set it yourself on the item page.

### Fixed

- A copyright glyph on an imprint is no longer kept as part of the publisher
  name: `Roma : 66thand2nd, ©2019` stored the publisher as `66thand2nd, ©`.
  Copyright-marked imprints are routine in Italian records, so this surfaced
  with the SBN source above.

### Known limitations

- **SBN writes an elided Italian article with a space after it**, and Shelf
  stores the title exactly as catalogued — so a book prints *L'enigma del
  faraone* on its cover but files as `L' enigma del faraone`, and searching
  Browse for `L'enigma` finds nothing. Searching for any later word
  (`enigma del faraone`) finds it. This is SBN's cataloguing convention rather
  than a parsing error, and normalising it is a change to the shared
  bibliographic normaliser that will come with its own release.
- **Classical authors arrive in SBN's Latin authority form** — `Homerus` for
  Omero, `Thucydides` for Tucidide. This is the same trade the Deutsche
  Nationalbibliothek source makes: the authority heading is the only field that
  reliably holds the author rather than a translator or an illustrator.
- **979-12 books still get no cover from the Amazon fallback**, which is
  restricted to 978- ISBNs. Open Library covers them where it has them.

## [0.28.0] - 2026-09-02

Until this release, every way of getting an item into Shelf checked its values
differently, or not at all. An ISBN whose check digit doesn't add up was
refused by the scanner but accepted by the edit form, by CSV import, by the
store queue and by a sync — so a collection filled up with ISBNs that no
lookup would ever match and no duplicate check would ever catch, and the only
sign was a book that wouldn't find its own cover. This release puts a single
value stage in front of every write. The same ISBN is now refused the same way
everywhere, with the same message, and the item edit form gets its first error
banner (#54).

The canonical ISBN rule at the centre of it is taken verbatim from
[@sudo-rpaisley](https://github.com/sudo-rpaisley)'s work in
[#79](https://github.com/dgahagan/shelf/pull/79).

Nothing rewrites your existing data. There is no migration: a row that already
holds an invalid ISBN keeps it, and Browse, search and the lookup scan modes
still find it. You will meet the new rule the next time you edit that row.

### Added

- **The item edit form tells you what was wrong.** A refused save shows a
  banner at the top of the form naming the problem — an ISBN whose check digit
  doesn't add up, a media type, location, game platform or reading status
  Shelf doesn't recognise, or a non-number in a number field — and **nothing
  else on the form is saved**. Until now the edit form had no error surface at
  all.
- **A Store Mode scan that can't be read is kept, not dropped.** A barcode
  queued offline whose check digit fails is saved as a wishlist row titled
  `Unreadable barcode — <code>` with no ISBN, logged like any other scan, and
  the flush reports how many couldn't be read. Store Mode's whole promise is
  that a queued scan is never lost, and a misread digit is exactly the case
  where you are standing in a shop with no other record of it. Rescanning the
  same bad barcode matches the row it already made instead of queueing a
  second one.

### Changed

- **Every path that writes an item now checks its values, once.** The ISBN
  check digit, the media type, the location, the game platform, the reading
  status and the owned flag are validated in the write layer itself, on add,
  edit, bulk edit, merge, CSV import, the store queue and the scan card's
  move / inventory modes — so an ISBN whose digit doesn't add up is refused
  everywhere with the same message, entering an ISBN-10 stores the ISBN-13
  and ISBN-10 pair, and changing an ISBN in Edit rewrites its ISBN-10 instead
  of leaving the old one behind (#54). A typed ISBN in Add mode is checked
  *before* the lookup, so a mistyped digit costs no network call; the lookup
  modes stay lenient on purpose, so an old row with a bad ISBN is still found
  when you scan it. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#79](https://github.com/dgahagan/shelf/pull/79).
- **Audiobookshelf ASINs are no longer stored as ISBNs.** An ABS item with
  only an ASIN syncs without an ISBN, and a row that carried an ASIN in its
  ISBN field from an earlier sync is cleared on the next sync (counted under
  Updated) — you do not have to hunt those rows down by hand any more. A
  provider ISBN that fails its check digit — from ABS, Hardcover, or a title
  search — is dropped with a line in the log rather than refusing the whole
  item.
- **Portable archive import keeps a row whose ISBN is invalid.** The row is
  imported without the ISBN and named in the import report; a row with an
  unknown media type or platform is refused and named the same way. The rest
  of the archive still applies.
- **CSV import lists the rows it rejected, not just how many.** The panel
  reported `Errors: 37` and stopped there, which told you nothing you could
  act on. It now lists the offending rows under the summary — `Row N:` and
  the reason — up to twenty of them, and always reports the true total. This
  matters more now that the value stage refuses rows a long Goodreads or
  StoryGraph export used to import silently.
- **A refused merge names the record it rejected.** Merging several records
  stops on the first one whose values fail, and it used to report only the bad
  value, leaving you to work out which item carried it. The message now gives
  that record's title and id.

### Fixed

- **Deleting a location no longer breaks a form that was already open.** Manual
  add, bulk edit and the scan card used to answer with a server error when the
  location you picked had been deleted in the meantime. They now refuse the
  save with a message that says so.

## [0.27.2] - 2026-09-01

A fix release for German books. Every 978-3 ISBN is looked up at the Deutsche
Nationalbibliothek (DNB) first, and two habits of its records left marks on
the item: invisible control characters around a title's leading article and a
name's particle, and the same author listed twice on a translation. Both are
fixed. Underneath, the DNB parser now runs on a shared bibliographic
normaliser so the next national provider reuses it — every DNB field parses
to the same value as before.

### Changed

- **The DNB parser runs on a shared bibliographic normaliser.** Author-name
  inversion, imprint and year parsing, and the MARC → ISO 639-1 language
  mapping now live in one module that any national ISBN provider can call,
  instead of being copied per provider. Nothing a user sees changes: the
  four DNB fixture records parse to identical values, and the metadata
  order (DNB → Open Library → Hardcover → Google Books) is untouched.

### Fixed

- **German titles and author names no longer carry invisible control
  characters.** DNB wraps a title's article and a name's particle in MARC
  non-sorting markers (U+0098 / U+009C), so "Der Kontrabaß" and "Johann
  Wolfgang von Goethe" arrived with control characters that rendered as
  boxes on the scan card and the item page and made a search for the full
  title return nothing. New DNB lookups now store clean text. Rows stored
  before this release are not rewritten — no migration touches your data —
  so a title that shows boxes today is fixed by retyping it in Edit.
- **A translated book no longer lists its author twice.** When a DNB record
  carries a name/title added entry for the original work — a translation's
  700 `$t` — the same person was appended again ("Milan Kundera, Milan
  Kundera"). Those entries are skipped, and the remaining names are
  de-duplicated with the same author matching the rest of the app uses, so
  a genuine second author still survives.

## [0.27.1] - 2026-09-01

A tidy-up of the item page. Since 0.26.0 every scanned album lands on a page
that was built for books, so a CD offered a **Retry ISBN** button, a **Push to
Hardcover** button and a **Reading Status** row it could do nothing with — and
a video game page had always done the same. Those controls now show only where
they can act.

### Changed

- **The item page shows only the controls its item can use.** A CD, DVD or
  video game page used to offer **Retry ISBN**, **Push to Hardcover** and a
  **Reading Status** row, all inert: the first two need an ISBN and Hardcover
  is a books service, and an album is not read. Retry ISBN now appears only
  when the item has an ISBN; Push to Hardcover only on a book-family item
  with an ISBN (or one already linked to Hardcover); and Reading Status only
  on books, kids' books, audiobooks, ebooks and comics — or while a status is
  still set on anything else, so a stale one can be cleared. Adding an ISBN
  in Edit brings the first two back.

## [0.27.0] - 2026-09-01

A community audit release. [@sudo-rpaisley](https://github.com/sudo-rpaisley)
opened 23 pull requests in a single day (2026-08-31), then two more, against one
coherent theme:
**a write that cannot be honoured should say so, not quietly do something
else.** Endpoints that coerced a bad value into a plausible default — an unknown
share scope into `wishlist`, an unknown import mode into `skip`, an invalid role
into `viewer`, an unsupported sync interval into `off` — now reject it and leave
what was there alone. Twenty-one of those pull requests ship here; the remaining
four are still under review and will follow. Alongside them, a hardware
recognition gap left open in 0.26.1 is closed: a brand-named accessory that
names no platform is filed as hardware and asks no provider.

### Fixed

- **Share-link mutations reject what they cannot honour.** An unknown share scope
  was silently converted to `wishlist`, so a malformed or forged request could
  succeed while creating a different kind of link than it asked for; revoking a
  link that does not exist redirected as though it had worked. Both are now
  rejected, the second with a 404. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#58](https://github.com/dgahagan/shelf/pull/58).
- **Valuation credential tests validate their request body.** Malformed ISBNdb
  and TMDb test payloads and non-string keys are refused, so a bad supplied value
  can no longer fall through and silently test the *saved* credentials instead.
  Blank and missing keys still fall back to the configured ones, as before.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#63](https://github.com/dgahagan/shelf/pull/63).
- **Archive import rejects an unknown mode instead of coercing it to `skip`.**
  The same check now covers legacy import, preview planning and staged apply, and
  an invalid apply mode is refused before any staged work is touched. Contributed
  by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#65](https://github.com/dgahagan/shelf/pull/65).
- **Removing a tag is truthful about what it removed.** Removing a tag from an
  item that no longer exists, or a tag that was never attached to it, returned
  success; orphan tags were then garbage-collected on the strength of a removal
  that never happened. Both cases now return 404, unrelated associations survive
  a stale or forged request, and the cleanup runs only after a real removal.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#68](https://github.com/dgahagan/shelf/pull/68).
- **A failed scan request is reported as a failure.** Recent-scan HTML, Inventory
  Missing and camera scans all consumed the response body without checking the
  status first, so an HTTP error page could render as if it were content. All
  three now check the status and surface a concise error. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#69](https://github.com/dgahagan/shelf/pull/69).
- **The valuation report's Print button works again.** Its action was an inline
  `onclick="window.print()"`, which Shelf's own `script-src 'self'` policy blocks
  — the report rendered correctly and its main output control was inert. The
  handler moved to a vendored script. Unit coverage proved the report's HTML and
  totals all along; only a browser-level click could expose this. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#78](https://github.com/dgahagan/shelf/pull/78).
- **Creating a user rejects an unknown role.** The create-user endpoint treated
  any unrecognised role as `viewer`, so a malformed or forged request could
  succeed while creating an account with permissions other than the ones asked
  for. It now refuses, matching the role-*update* endpoint, which had rejected
  the same input all along. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#57](https://github.com/dgahagan/shelf/pull/57).
- **Lending settings reject an unknown notification format.** An unrecognised
  `notify_format` was coerced to `ntfy`, and the rest of the lending settings in
  the same request were saved along with it — so one malformed field could change
  settings the sender never named. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#56](https://github.com/dgahagan/shelf/pull/56).
- **Settings integration tests validate their request body.** Non-object
  notification-test payloads and non-string URL, format and Google Books key
  values are refused before any outbound request is made. The masked-field
  fallback to configured credentials is unchanged. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#64](https://github.com/dgahagan/shelf/pull/64).
- **Login no longer leaks whether a username exists through timing.** An unknown
  username generated a fresh bcrypt hash per request to pad the response; that
  work is now constant and does not hash per attempt. First-admin setup is also
  serialised, re-checking the zero-user invariant inside the write transaction,
  and a duplicate-user integrity error is handled without swallowing unrelated
  database failures. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#71](https://github.com/dgahagan/shelf/pull/71).
- **A brand-named accessory is hardware, whatever platform it omits.** `Logitech
  G Pro X Gaming Headset` or `Sony PULSE 3D Wireless Headset` used to be searched
  on The Movie Database, and a `CD-ROM`- or `[DVD]`-tagged one reached IGDB or
  claimed a format detection it had no grounds for. The shortest search for a
  long brand name — `Logitech` on its own — is exactly the one-word query that
  comes back with someone else's film. Recognition now needs a hardware word
  together with a platform name *or* a known peripheral brand; the film titles
  that share a hardware word (`Console Wars`, `Air Traffic Controller`) are
  unaffected, and a listing whose brand is not known is filed as before.
- **Adding a game or film from a provider search rejects bad form values.** An
  unknown game platform was silently cleared before the IGDB request went out; a
  blank film title or a malformed publish year was quietly dropped. All three are
  now refused before any provider request is made or anything is stored.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#59](https://github.com/dgahagan/shelf/pull/59).
- **Manual add rejects a malformed publish year and an unknown game platform.** A
  non-numeric year used to become a server error at insert time, and an
  unrecognised platform was stored as no platform at all. Both are refused and
  no item is created. Valid manual adds are unchanged. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#60](https://github.com/dgahagan/shelf/pull/60).
- **An unknown Hardcover sync interval no longer switches the schedule off.**
  Anything other than `off`, `daily` or `weekly` was saved as `off`, so a
  malformed or stale request could silently disable a working schedule. It is
  now refused and the stored schedule is kept. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#61](https://github.com/dgahagan/shelf/pull/61).
- **Audiobookshelf settings reject what they cannot honour.** A malformed
  connection-test URL or token is refused before the saved-credential fallback
  runs, a malformed excluded-library selection is refused instead of being
  coerced, and an unsupported sync interval no longer silently disables the
  sync. Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#62](https://github.com/dgahagan/shelf/pull/62).
- **Location administration says when it did not do what you asked.** A blank or
  duplicate location name is refused with a message in Settings, renaming a
  location that no longer exists reports that rather than a database error, and
  deleting one that does not exist reports failure instead of success. Only
  fixed, known messages are rendered. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#67](https://github.com/dgahagan/shelf/pull/67).
- **Check-in is truthful, and a loan closes once.** Checking in a loan that does
  not exist returns 404 and one already returned returns 409, the close is
  conditional so two concurrent check-ins cannot both succeed, and a due date
  beyond the supported range is refused rather than raising a server error.
  Contributed by [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#72](https://github.com/dgahagan/shelf/pull/72).
- **Audiobookshelf sync survives collisions and timeouts, and stops rewriting
  what has not changed.** An ISBN you had already catalogued by hand in the same
  format is adopted rather than attempted as a duplicate insert; a duplicate
  same-format ISBN inside Audiobookshelf is skipped with a reason instead of
  aborting the run; one library timing out no longer stops the healthy ones;
  unchanged items are not rewritten and their covers are not downloaded again;
  and every skipped item says why. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#73](https://github.com/dgahagan/shelf/pull/73).
- **Browse's bulk "move to location" Apply works again, and the shortcut help
  closes on Escape.** The Apply button's expression never evaluated under
  Alpine's CSP build, and the keyboard-shortcut help modal's inline handlers were
  inert under Shelf's own policy. Both moved to vendored scripts, and a browser
  test now asserts the journey raises no CSP violation. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#75](https://github.com/dgahagan/shelf/pull/75).
- **Photo Intake refuses a location that no longer exists.** A stale location id
  used to surface as a foreign-key failure only after the metadata lookups had
  already been made; it is now rejected before any settings read, provider
  request or insert, with a stable message. Leaving the location unset behaves
  as before. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#76](https://github.com/dgahagan/shelf/pull/76).

### Changed

- **The Viewer role's UI now matches what its endpoints allow.** Item-detail
  lending, check-in and Push-to-Hardcover, the Editor-only Series mutations, and
  Discover's wishlist controls and Settings link were all rendered for Viewer
  accounts whose requests the backend would refuse. They are hidden now; loan
  context, read-only Series, Discover search and Viewer-permitted reading status
  are all preserved. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#77](https://github.com/dgahagan/shelf/pull/77).
- **A pull-request build no longer fails on a stale test-count badge.** Every PR
  that adds a test made the README badge stale, and a PR that restamped it
  collided with every other restamping PR on the same line, so a batch of
  otherwise-disjoint pull requests became mutually unmergeable. The check now
  reports and passes on pull-request builds; on `main` and locally it still
  fails, so the badge cannot drift anywhere it can actually be fixed.

### Added

- **A browser-level product journey for the Stats dashboard**, covering the
  headline KPIs, all four charts, the media-type and location breakdowns,
  drill-down back to a real item, and a clean console. Test-only. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#74](https://github.com/dgahagan/shelf/pull/74).
- **The Audiobookshelf sync summary in Settings shows an Unchanged count**, so a
  repeat sync that touched nothing reads as such rather than as a run that
  updated everything. Contributed by
  [@sudo-rpaisley](https://github.com/sudo-rpaisley) in
  [#73](https://github.com/dgahagan/shelf/pull/73).


## [0.26.1] - 2026-09-01

A scanned console accessory was decided by whatever disc word its retail title
happened to carry. `PlayStation 5 Wireless Headset DVD` was filed as a film and
searched on TMDb; `… CD` was filed as a CD; and `… CD-ROM` was filed as a
**video game and looked up on IGDB** — a real provider request for a headset.
The hardware check was there and had been since 0.25.1, but it guarded only the
arm it was written beside, so every arm added below it inherited a hole rather
than the guard.

### Fixed

- **A console accessory is still hardware, whatever disc word is on the box.**
  The hardware check now runs before any format, medium or audio wording is
  read, so `PlayStation 5 Wireless Headset DVD`, `… CD` and `… CD-ROM` are each
  filed under the title as read with no lookup attempted, exactly as
  `PlayStation 5 Console` has been since 0.25.1. The `CD-ROM` case was the one
  that mattered: it reached IGDB and could store another game's title, year and
  cover on an accessory.
- **The check is now the first thing tier 2 does**, so an arm added below it
  cannot re-open the gap. `Console Wars [DVD]`, `Air Traffic Controller
  Blu-ray` and `The Controller 2019 DVD` are films and are still detected and
  searched normally — the recognition needs a hardware word *and* a platform
  name, and that has not changed.

### Changed

- **A `DVD`-tagged hardware title now reports itself as hardware.** It used to
  say *"Title carries a 'DVD' format tag"* and file the item as a disc
  detection; it now says it names console hardware. This is deliberate: a
  format tag on a hardware listing is a shelf-listing artifact, not evidence
  that the object is media, so the disc reading was never earned. What Shelf
  stores is unchanged — the item is still filed as DVD / Blu-ray, since Shelf
  has no type for hardware — but the card no longer claims a detection it did
  not make.

A hardware listing that names **no** platform, such as `Sony PULSE 3D Wireless
Headset`, is still not recognised and is still searched. That remains accepted
rather than overlooked: widening the check to catch it would catch the three
film titles above with it, and the shortened title here stops at three words,
which is not the kind of query that returns a confident wrong film. One
sub-case takes a different route: the same unrecognised listing tagged `CD-ROM`
is read as software, filed as a video game and looked up on IGDB rather than
climbing the film ladder — so the three-word argument above does not cover it.
If a wrong match on such a title is ever reported, by either route, that is the
trigger to look again.

## [0.26.0] - 2026-08-30

A music CD scanned on **Auto** was filed as a DVD and then searched against a
film database. Nothing in Shelf could see a CD at all: the retail title's audio
wording was not read, the product category was not read, and the dropdown was
the only thing that could ever say "this is a CD". So an album fell to the
honest-but-wrong fallback, climbed the film ladder, and came back with a
stranger's synopsis, year and cover — or, at best, with a card that admitted it
had guessed.

### Added

- **A scanned music CD is detected as a CD.** On Auto, Shelf now reads an audio
  tag out of the retail title (`Fleetwood Mac - Rumours - CD`, `Miles Davis Kind
  of Blue Audio CD`) or a `Music CDs` product category, and files the item as a
  CD with no film-database request at all. The card says which one decided it.
  The two together cover every real CD barcode in the sample; neither alone
  does. There is still no music metadata provider wired up, so a CD is filed
  under its own title and the card says so — which is the honest answer, and a
  quiet one.

### Changed

- **PC CD-ROM games are recognised as games**, with or without a `PC` in the
  title (`Myst PC CD-ROM`, `Command & Conquer (CD-ROM)`), and are looked up on
  IGDB instead of climbing the film ladder. They used to be filed as discs with
  no signal, and the ladder for `Command & Conquer Red Alert (PC CD-ROM)`
  descended as far as the single word `Command`.
- A retail title that carries both a format tag and `CD` or `CD-ROM` — `Purple
  Rain [DVD/CD Combo]`, `Terminator 2 [DVD] (includes bonus CD-ROM)` — is still
  a disc. Format wording is read before both the medium and the audio wording,
  so a concert Blu-ray is not filed as an album and a film with a bonus disc is
  not filed as a game.

## [0.25.1] - 2026-08-29

Scanning a PlayStation 5 barcode produced a card that argued with itself: an
honest *"UPC barcode carried no usable title or category signal"* notice
directly above the confident, wrong title **"PlayStation: Makers & Gamers -
Street Fighter"** — and the wrong title is what got stored. Detection had
recognised the barcode's retail title as console hardware and then discarded
that judgment, so the film-title search ladder descended to the one-word query
`PlayStation`, which a film database answers with a confident match for an
unrelated work.

Shelf now declines that search rather than the honesty. A missing title you can
fill in by hand; a wrong one looks correct and stays.

### Fixed

- **A scanned console is no longer filed as somebody else's film**
  ([#43](https://github.com/dgahagan/shelf/issues/43)). A scan whose title names
  console hardware — a hardware word (console, controller, headset) *together
  with* a platform name — is now filed under its own title with no lookup
  attempted at all, and the card says so: *"Added with title only — the title
  names console hardware, so no film or game lookup was attempted."*
  `Nintendo Switch Pro Controller` and `Xbox Series X Console 1TB` were the same
  defect on barcodes nobody had reported, and are fixed by the same change.
- **Genuine discs still enrich exactly as before.** Both halves of the test have
  to match, so `Console Wars`, `Air Traffic Controller` and `The Controller` are
  films and are still searched normally. Titles whose useful search rung is the
  second or third — `Blade Runner 2049 4-Disc Ultimate Collector Edition`,
  `Parasite Criterion Collection` — still climb the full ladder and still
  enrich.
- **The hardware notice is said once, not twice.** On a scan left on **Auto**
  the card rendered the new notice and the older "filed as DVD / Blu-ray"
  explanation back to back — two amber paragraphs for one idea. The correction
  instruction now lives inside the notice itself, which also gives the
  explicit-format path an instruction it never had.

Deliberately not done: recognition needs a platform name, so a `Sony PULSE 3D
Wireless Headset` is not read as hardware and is still searched. Its ladder is
only two rungs and stops short of the bare word `Sony`, so the exposure there is
a miss rather than a wrong match. And nothing already in your collection
changes — this alters what future scans do, not what is already filed.

## [0.25.0] - 2026-08-29

0.24.0 taught the *scan* card to say why a barcode found nothing — a rejected
key, a spent quota, a provider that could not be reached. The other four ways
into the same providers were left behind. Search by Title for a book, a film or
a game, or press **Find cover** on an item, and every one of those failures
still rendered as "No books found for …" or "No covers found for this title."
So the searches you fall back to when a barcode does not work were exactly the
ones that could not tell you the search had failed rather than come up empty.

All four surfaces now read from the same vocabulary the scan card does, and
they gained a state the scan card did not have: `offline`, for a provider Shelf
could not reach at all. **An empty result box now means only one thing — the
provider answered and genuinely had nothing.**

### Added

- **The three title searches say why a search came back empty.** Books
  (Open Library), movies (TMDb) and video games (IGDB) each now show the
  reason above the result box: *"TMDb rejected the configured key — this may
  not be a genuine miss. Check it in Settings → Integrations."*, *"IGDB is
  rate-limiting us right now — this may not be a genuine miss. Try again
  later."*, or *"Could not reach TMDb — check connectivity and try again."*
  The Settings link goes straight to the card holding that credential.
  Open Library needs no key, so a book search never claims a rejected one —
  it can report a spent quota and an unreachable provider, and nothing else.
  ([#49](https://github.com/dgahagan/shelf/issues/49))
- **The Find cover picker does the same, for films and games.** A rejected
  TMDb key, a rate-limited IGDB, and a provider that could not be reached each
  say so by name instead of falling back to "No covers found for this title."
- **A new "could not reach the provider" state.** Previously a dead socket had
  no words of its own anywhere, and came out as a miss. It now ranks just below
  a spent quota, on the reasoning that a refusal the provider actually sent is
  a stronger statement than one it never answered.

### Changed

- **A key IGDB rejects on the game *search* request is now told apart.** 0.24.0
  distinguished a credential refused at the Twitch *token* exchange but left
  this one deliberately unclosed, reading as "no IGDB match for this barcode".
  It now reads as a rejection, on both the title search and the cover picker.
  A malformed search query is still a genuine miss: IGDB answers one with
  HTTP 400, and sending you to Settings over a Shelf bug would be wrong.
- **A rejected IGDB search throws away the cached Twitch token.** A token
  Twitch had stopped honouring was re-presented until it expired on its own, so
  fixing the app in the Twitch console had no effect until Shelf was restarted.
  The next search re-exchanges it. A rate-limited or malformed search does not
  evict anything — only a rejection does.
- **An unconfigured provider still outranks all of this.** With no TMDb key at
  all, the cover picker says *"DVD cover search needs a TMDb API key"* and adds
  no reason underneath: nothing was asked, so there is no outcome to report.
- **The book branch of the cover picker is unchanged.** It fans out over
  Google Books and Open Library, which each absorb their own failures, so it
  has no single outcome to report and does not pretend to one.

### Fixed

- **A network failure during an Open Library title search no longer returns
  HTTP 500.** Neither a dead socket nor a response body that will not parse
  escapes the client any more; both render the appropriate notice on an
  ordinary page.

## [0.24.0] - 2026-08-29

When a barcode scan came back with nothing, Shelf said "Not found" — and meant
several different things by it. Sometimes the book really was unknown to every
source. Sometimes an API key had been rejected. Sometimes a provider was
rate-limiting the request, or the network was down. All four looked identical
on screen, so the one case you could actually fix — a bad key — was the one you
had no way to notice.

The cause was structural: each metadata source returned a bare value and
reported *why* somewhere else, so whichever part of Shelf asked the question
had to reassemble the answer by hand, and each one did it slightly differently.
Every source now returns what happened together with what it found, and the
scan card reads that single answer. Book scans get the honest reasons that UPC
scans already had, and the two paths can no longer drift apart.

### Added

- **A book scan says when a key was rejected.** Scan an ISBN with an invalid
  Hardcover token or Google Books key and the card now reads *"Hardcover
  rejected the configured key — this may not be a genuine miss. Check it in
  Settings → Integrations, or add it below."*, naming the source that actually
  refused. Previously this was indistinguishable from a book no source had
  heard of. An invalid Google Books key is answered by Google with HTTP 400 —
  the same status as a malformed query — which is exactly why it used to be
  filed as "no such book".

### Changed

- **A failed network connection during a book lookup now says so.** Only Open
  Library could previously surface a connection failure; Hardcover, Google
  Books and the DNB catalog each turned a dead socket into "not found". All
  four now reach the *"Network error during lookup — check connectivity"*
  card, and the scan is recorded in the log as an error rather than a miss.
  If your Shelf has been reporting books as unknown while offline, this is why.
- **A rate-limited game scan says so.** Exhausting the Twitch/IGDB request
  budget at the point where Shelf renews its access token used to render as
  "no IGDB match for this barcode". It now shows the same rate-limit notice
  every other source uses. One IGDB case is deliberately unchanged: a
  credential rejected by the game *search* request, rather than by the token
  request, still reads as "no match". Closing that is
  [#49](https://github.com/dgahagan/shelf/issues/49) and needs its own pass
  over the title-search result pages, which this release does not touch.
- **"Not found" no longer says it twice.** A card whose message is already
  "Not found — add manually below" used to add "no `<source>` match for this
  barcode" underneath it. The notice line is now reserved for the cases that
  tell you something new — a missing key, a rejected key, a spent quota.
- **A scan the barcode does not resolve still adds nothing.** The reasons above
  change what the card *says*, never what it files: a rejected key or a spent
  quota is still a miss, and Shelf will not invent an item from one.

### Fixed

- **Hardcover's ISBN-10 fallback now actually runs.** When a 13-digit lookup
  found nothing, Shelf retried against Hardcover's ISBN-10 field but sent the
  unchanged 13-digit value, so the retry could never match. It had never worked;
  a broken retry and a genuine miss returned the same empty answer, which is
  what kept it hidden. Contributed by
  [@martialartistslife](https://github.com/martialartistslife) in
  [#53](https://github.com/dgahagan/shelf/pull/53).
- **An unreadable reply from a metadata source no longer fails the scan.** A
  200 response whose body was not the JSON or XML expected — a captive portal
  or a proxy error page, typically — could raise out of the Open Library and
  DNB clients. Both now treat it as a miss and fall through to the next source.

## [0.23.0] - 2026-08-28

Google Books is one of the sources Shelf falls back to when a scan needs more
than Open Library can give it, and until now Shelf always called it
anonymously. Anonymous Google Books requests are metered per source IP
address, and that budget is shared with every other caller behind the same
address — your ISP's NAT pool, a VPN exit, a cloud host. So those lookups can
come back rate-limited on a completely idle Shelf, with nothing you could do
about it. A probe from the development machine while testing this release hit
exactly that: HTTP 429 with no key, on a query a credentialed request answered
immediately. You can now give Shelf a Google Books API key of your own.

Contributed by [@martialartistslife](https://github.com/martialartistslife) in
[#52](https://github.com/dgahagan/shelf/pull/52).

### Added

- **Google Books accepts an optional API key.** Settings → Integrations has a
  Google Books card: paste a key, press **Test Key** to confirm Google accepts
  it before you save, and every Google Books request Shelf makes — ISBN
  lookups, synopsis lookups and book cover search — is then made with your own
  quota. The key can also be supplied as `GOOGLE_BOOKS_API_KEY` in the
  environment, which overrides a stored one like every other credential.
- **The card explains where the key comes from.** A **How to get a key?**
  panel walks through it, because the key is issued by Google Cloud rather
  than by a Google Books account and the path is not obvious. It also names
  the one setting that will silently break it: an HTTP referrer restriction
  rejects every request, since Shelf calls the API from the server and not
  from your browser.
- **A Google Books section in the integrations guide**, covering the same
  ground at length plus the part worth knowing before you bother — Google
  Books is the *last* book source tried on an ISBN scan, so a key changes
  nothing visible while Open Library is answering, and earns its keep on thin
  scans and on bulk work like the synopsis backfill or a large Photo Intake.

### Changed

- **Nothing stops working without a key, and that is deliberate.** Keyless
  Google Books remains fully enabled; the key is optional in a way Hardcover,
  IGDB, TMDb and ISBNdb are not. Leave the card empty and Shelf behaves
  exactly as it did before.
- **The key is write-only and never reaches a URL.** It is encrypted at rest
  with the same key-outside-the-database scheme as every other credential, the
  field renders blank once saved (leave it blank to keep the stored value),
  and it is sent only in the `X-Goog-Api-Key` request header — so it cannot
  end up in the outbound request URLs Shelf logs, and needs no redaction to
  stay out of them.
- **A rejected Google Books key says so.** Google answers an invalid key with
  HTTP 400 rather than 401 or 403, so **Test Key** used to report a bare
  `Google Books returned HTTP 400` for the one failure the button exists to
  diagnose. It now reads **Google Books rejected the API key**.

## [0.22.3] - 2026-08-28

Scan a barcode that no metadata source recognises and Shelf raised a pop-up
with nothing written in it — an amber pill, correctly coloured, saying
nothing at all, while the card underneath it named the barcode and said "not
found". Two quieter versions of the same fault were in there too, both in
Lookup mode, where the pop-up said less than the card beside it. All three
are fixed, and every one of the fifteen scan outcomes is now held to saying
what its card says.

### Fixed

- **A barcode nothing recognises now names itself in the pop-up.** Scanning
  an ISBN or UPC that no provider resolves raised a blank pill; it now reads
  **`Not found: <barcode>`**, the same thing the card underneath already said.
  ([#50](https://github.com/dgahagan/shelf/issues/50))
- **A Lookup scan of a barcode you do not own names the barcode.** The pop-up
  read **`Not found`** and nothing else, so two unowned scans in a row were
  indistinguishable; it now names which barcode it was.
- **A Lookup scan of an item you do own names where it is.** The pop-up gave
  the title alone; it now ends with **`— Location: <place>`**, which is the
  answer Lookup mode exists to give.
- **No pop-up in Shelf can be empty, whatever raises it.** A message that
  arrives blank now reads **`Done`** instead of showing an empty pill.

## [0.22.2] - 2026-08-28

Shelf talks to other people's servers, and those servers push back — with a
rate limit, or with a header saying "wait this long". Two of the ways Shelf
handled that were wrong. It trusted a wait it should have discarded, which
turned a scan into a server error; and it asked the barcode provider for
lookups ten times faster than that provider allows, which got the lookups
refused and told you your barcode was the problem. Neither is something you
could have done anything about.

### Fixed

- **A malformed `Retry-After` header from a metadata provider no longer
  crashes the lookup.** If a provider answered a rate-limit response with a
  `Retry-After` of `nan`, Shelf tried to wait that long and raised instead —
  surfacing as a server error on the Google Books and catalogue-search paths.
  Such a header is now ignored and Shelf falls back to its own backoff, the
  same as it already did for the date form. No provider Shelf talks to is
  known to send one; this closes the path before one does.

### Changed

- **Scans of several barcodes in a row are paced slower, and stop being
  rejected by the barcode provider.** UPC Item DB's free tier permits six
  lookups a minute; Shelf was pacing itself at up to sixty, so working
  through a stack of discs or games ran into the provider's own limit and
  the cards came back saying you were rate-limited. Shelf now leaves ten
  seconds between barcode lookups, which is the rate the tier actually
  allows. A single scan is unaffected — the wait only applies to the second
  and later scans in quick succession, and only to barcode (UPC) lookups,
  not to ISBNs.

## [0.22.1] - 2026-08-27

Type a barcode into the scan box and Shelf told you about it twice. One pop-up
message came from the server and one from the browser, for the same scan — and
they did not always agree. The browser's version knew when an outcome was a
problem and coloured it as a warning; the server's called everything a success,
including "already lent" and "not currently checked out". Scanning with the
camera, meanwhile, only ever showed one. A scan now reports itself once, from
one place, in every mode.

### Fixed

- **A typed scan raises one pop-up message, not two.** Seven scan outcomes
  were double-reporting: adding or wishlisting a book by ISBN, a film by UPC
  and a game by UPC, plus lending, returning, moving and marking read. Each
  now surfaces exactly once. The camera path is unchanged — it always showed
  one, and still does. ([#45](https://github.com/dgahagan/shelf/issues/45))

### Changed

- **The surviving message is the browser's, so its wording changes slightly.**
  It is now built from the result card you can see, rather than composed
  separately on the server, which is what makes the two impossible to
  disagree. A lend reads **`Lent: <title> — Lent to <borrower>`** where it
  used to read **`Lent: <title> → <borrower>`**, and titles are no longer cut
  off at 40 or 50 characters.
- **A move now names where the item came from, not just where it went.** The
  message reads **`Moved: <title> — Living Room → Office`**; the retired
  version named the destination only.
- **An outcome that is not a success is coloured as a warning.** "Already lent"
  and "not currently checked out" used to arrive as a green success message
  alongside the correct amber one. Only the amber one is left.

## [0.22.0] - 2026-08-27

A scan that came back thin had one way of saying so: *no match*. But there are
several different reasons a lookup gets you nothing, and they need completely
different responses from you. A rejected API key needs fixing. A provider
that is rate-limiting you needs waiting out. A format Shelf has no metadata
source for needs neither — there is nothing to fix and nothing to configure.
"No match" sent you looking for a problem in the wrong place every time it
was not the truth. The card now names which dead end it actually hit.

### Added

- **A rejected IGDB key says so, instead of claiming the game does not
  exist.** A stale or rotated Twitch secret fails the token exchange, and
  every game scan afterwards read "no IGDB match for this barcode" — advice
  to give up, when the correct advice was to fix the key. The card now says
  **"IGDB rejected the configured key."** and the server log carries a WARNING
  naming the HTTP status at the default log level, where before the refusal
  was only visible at DEBUG. When a game now reads "no IGDB match", it means
  it. ([#42](https://github.com/dgahagan/shelf/issues/42))
- **A rate-limited lookup says "rate-limiting", not "not found".** A provider
  that has answered HTTP 429 has not told you the barcode is unknown — it has
  told you to come back later. Both cards carry the distinction now: a thin
  record says "a metadata provider is rate-limiting us right now. Re-scan
  later to fill it in.", and a **Not found** card says "A metadata source is
  rate-limiting us right now — this may not be a genuine miss." That second
  one is the one that saves work: it means the record may well exist, and
  typing the book in by hand is probably wasted effort.
- **An unreachable provider is told apart from an unknown barcode.** A UPC
  scan that could not reach the lookup service at all — no DNS, no route, a
  timeout — now shows **"Metadata lookup failed — check connectivity"** and is
  written to the scan log as `error` rather than `not_found`. Previously a
  disconnected container reported every barcode as genuinely missing, which is
  the same screen you get for a real miss and sends you hunting for the
  wrong thing.

### Changed

- **A CD is no longer searched on a film database.** Scanning a music CD filed
  it correctly as a CD and then asked you to sign up for a TMDb API key,
  because everything that was not a game went down the film branch. A CD now
  says **"Added with title only — Shelf has no metadata source for this format
  yet."** and, more to the point, no film request is made at all. This goes
  further than suppressing the wrong sentence: any future media type with no
  provider behind it gets the honest answer by default rather than a film
  search. CDs still get no metadata — that waits on a music provider — but
  they no longer send you to fix something that was never broken.
  ([#44](https://github.com/dgahagan/shelf/issues/44))
- **A Google Books failure mid-lookup now reads as "not found" rather than a
  network error.** When Google Books was the source that fell over, the whole
  ISBN lookup used to abandon itself and show the connectivity card even
  though other sources were still reachable. It is now treated the way the
  other fallback sources already were, so the cascade finishes. A box that is
  genuinely offline still gets the connectivity card, from the first source.

**The card deliberately does not name which provider is rate-limiting you.** A
book lookup consults up to four sources and any subset of them can be starved
at once, so naming one would be a guess. The server log names the exact host;
the card says only that it happened. For the same reason the **Find cover**
picker is unchanged — a rejected key there still reports "No covers found",
and giving that surface the same honesty is its own piece of work.

## [0.21.1] - 2026-08-27

Scanning a barcode could sit there for a minute and then tell you nothing was
found. Metadata providers on free or trial tiers meter you per day, and once
that day's allowance is spent they answer every request with "rate limited,
come back in an hour" — sometimes in several hours. Shelf treated that the
same way it treats a momentary blip: it waited, asked again, waited, asked
again. The provider had already said the answer would not change. This
release takes it at its word.

### Changed

- **A provider that asks you to wait longer than 30 seconds is no longer
  retried.** A server naming a wait of an hour is reporting a spent quota,
  not a hiccup, so Shelf returns the failure immediately instead of sleeping
  the maximum and asking again on every attempt. In practice a UPC scan that
  hung for about a minute now finishes in a fraction of a second, and the
  worst case — every retry stage burning the full cap — drops from roughly
  four minutes to the same fraction. Short waits are unaffected: a provider
  asking for 20 seconds still gets exactly 20 seconds, and a rate-limit
  response with no stated wait still falls back to the usual escalating
  backoff. ([#47](https://github.com/dgahagan/shelf/issues/47))
- **The log now names the provider that ran out.** At the default log level,
  Settings → Logs shows a line like `outbound: api.upcitemdb.com returned
  HTTP 429 asking for a 4275s wait, beyond the 30s ceiling — not retrying`.
  Until now an exhausted quota and a genuinely unknown barcode were
  indistinguishable from the outside.

  This release deliberately stops short of changing what you see on screen:
  the scan card and the title-search results still report a plain miss when
  a provider is out of quota. Making those say *why* touches the wording on
  several surfaces and is its own piece of work — the log line is the way to
  tell the two apart today, and
  [troubleshooting](docs/troubleshooting.md) now explains how.

### Fixed

- **A camera scan of an item with no cover no longer requests a missing
  image.** The overlay's cover slot was hidden for a cover-less result but
  still asked the browser for it, so every such scan left a stray failed
  request behind. Nothing on screen changes; the noise in the browser's
  network log does. ([#46](https://github.com/dgahagan/shelf/issues/46))

## [0.21.0] - 2026-08-26

The media-type dropdown on the scan tab was an oracle: whatever it said is
what the item became. Scan a novel with it still set to "DVD" from last week
and you filed a novel as a DVD — and because the setting is sticky, the people
most affected were the ones who had used Shelf longest. The barcode knew
better the whole time.

### Changed

- **The barcode outranks the dropdown when it is certain.** A 978/979 prefix
  is an ISBN, so a book scanned under any non-book setting is filed as a book
  and the card says it overrode you. A non-ISBN barcode is certainly not a
  book, so a disc scanned under "Book" is no longer filed as one. Because this
  keys off the barcode rather than a new default, it reaches existing users
  without them changing a setting — a saved choice is never silently
  reinterpreted.
- **A UPC's media type is detected from the product record**, not from the
  dropdown: platform and format wording in the raw retail title
  (`Nintendo Switch`, `[DVD]`, `4K UHD`) first, then the product category, and
  only ever for games. A category alone never decides "disc", and a category
  naming a console never decides "game" — that is the shelf the product sits
  on, not what the product is, and it is what stops a PlayStation 5 being
  catalogued as a video game. Where nothing contradicts your pick, your pick
  stands; CDs in particular have no detection at all, so the dropdown remains
  the only thing that can say "CD".
- **A game scanned in Wishlist mode is filed as wishlisted.** It was filed as
  owned — the game path never read the scan mode.
- **A re-scan of something you already own is recognised from the barcode
  alone**, before any provider call. It costs no network round-trip, and a
  rate-limited or offline lookup can no longer report an item already on your
  shelf as "Not found".

### Added

- **The scan card says why a record came back thin.** Three distinct notices,
  because the response differs: no provider key configured, a key the provider
  rejected, or a provider with no match for that barcode. Previously all three
  looked identical to a successful scan. (On IGDB a rejected credential is
  indistinguishable from a genuine miss, so it reads as "no match" — Settings
  → Integrations → **Test key** is how to tell.)
- **Auto in the media-type picker**, and the default for a new install. The
  platform field stays available under Auto, since a game can still be
  detected under it.

### Fixed

- **The scan result card is read by its own data attributes.** The camera
  overlay and the typed-entry toast each re-derived the outcome by
  substring-matching CSS class names out of the returned HTML, so any element
  styled with a warning colour inside a successful card could flip the whole
  card to a failure, and any muted paragraph above the authors line became the
  author. Both now read one shared reader.
- **An unrecognised media type is rejected at the route boundary.** Nothing
  validated the value before — the column has no constraint and the save layer
  checks field names, not values — so a malformed or tampered form could store
  anything.
- **A disc is no longer stamped "via tmdb" when TMDb never answered.** The
  film branch hard-coded the source on both the stored row and the result
  card, so an item filed from the UPC title alone still claimed TMDb as its
  provenance — and with the new notice beside it, the card argued with itself:
  *"DVD / Blu-ray via tmdb"* two lines above *"Add a TMDb API key"*. It now
  says `upc`, the way the game branch always has. Rows already stored with the
  wrong source are left alone; nothing rewrites your data.

## [0.20.0] - 2026-08-26

**Find cover** searched for a book no matter what the item was. On a DVD it
asked Google Books and Open Library for a film poster, and on a video game it
asked them for box art — so the picker that 0.19.0 made reachable everywhere
was useful on roughly one media type. It now asks the source that actually
holds the artwork: TMDb for discs, IGDB for games.

### Added

- **DVDs and Blu-rays search TMDb's poster set for the film.** A film usually
  has one poster in many languages rather than many different posters, so each
  tile is labelled by language — `TMDb · EN`, `TMDb · FR`. The item's year
  picks the right film when several share a title: *Dune* (1984) and *Dune*
  (2021) return completely different posters.
- **Video games search IGDB, and get both kinds of art.** Cover art and key
  artwork come back as separate tiles, each labelled with the game it belongs
  to and which kind it is — `IGDB · Portal · cover`, `IGDB · Portal · art` —
  so a search spanning a series is not ambiguous. The item's stored platform
  narrows the search when it is set.
- **The picker says which credential is missing.** A DVD with no TMDb key
  reads *"DVD cover search needs a TMDb API key — add one in Settings →
  Integrations."* instead of "No covers found for this title." — the artwork
  exists; Shelf just could not ask for it. A configured provider that
  genuinely found nothing still says "No covers found."

### Changed

- **Which source Find cover asks depends on the item's media type.** Books,
  ebooks, audiobooks, kids' books and comics are unchanged — still Google
  Books and Open Library, still combining the item's stored author with your
  query. DVDs and games no longer do; they search on the title (or what you
  type) alone. An item whose media type Shelf does not recognise takes the
  book path rather than failing.
- **The automatic cover chain is untouched.** The cascade that runs when an
  item is added (Open Library → Hardcover → DNB → Amazon → Google Books →
  IGDB) and the background retry queue behave exactly as before. Only the
  human-driven picker dispatches on media type.

### Notes

- IGDB key artwork is landscape (16:9) where cover art is portrait. The item
  page letterboxes it, but the Browse grid crops it to a portrait card, which
  can leave a wide artwork looking like a vertical slice. Pick cover art if
  you want the Browse thumbnail to read well.
- A game whose recorded platform genuinely never had that title returns no
  results, because the platform filter is doing its job. Typing a different
  query does not lift it — the platform comes from the item. Clear or correct
  the platform on the item if the search should be wider.

## [0.19.0] - 2026-08-26

The cover picker's gallery already existed, but it was almost entirely
unreachable: the "Find cover" controls only rendered inside the "no cover"
branch of the item page, so the moment any cover landed — including a wrong
one — the only way to change it was tracking down a JPEG yourself and using
the upload field on the edit page. Fixing an obviously wrong cover, the
common case, was harder than fixing a missing one.

### Added

- **The cover picker is reachable on every item**, not just cover-less ones.
  **Find cover** now opens the same candidate gallery whether or not the
  item already has a cover.
- **A query box in the picker.** Search any term instead of being stuck with
  the item's stored title. The item's stored author still narrows the search
  either way, so an item whose author is wrong may return nothing whatever
  you type — upload an image in that case.
- **The current cover renders as the first tile, marked *Current***, so you
  compare candidates against what's on the item rather than against memory.
- **Upload** now sits beside the gallery on the item page (previously only
  on the edit page and on manual add). Accepts JPEG / PNG / GIF / WebP,
  100 bytes to 10 MB; anything else is refused and the existing cover is
  untouched.
- **Remove cover.** Clears the cover; the image file is left on disk.
  Removing the cover of a book added in the last 48 hours can be undone by
  the automatic background retry after a container restart — an accepted,
  narrow-window limitation; a durable "removed on purpose" flag is deferred.

### Changed

- The picker button is now labelled **Find cover** (was "Search by Title").
- **Cover controls are editor+.** A viewer no longer sees them at all
  (previously they rendered for viewers on cover-less items and 403'd on
  click).
- **Retry cover** ("Retry ISBN") now appears only when a cover is missing —
  it re-runs the automatic download chain, which has nothing to do once a
  cover already exists.

### Fixed

- **A failed cover pick no longer destroys the gallery.** The grid
  re-renders with the failing tile marked, instead of replacing every
  candidate with one line of error text.

## [0.18.0] - 2026-08-25

Browse's list view showed five columns — Title, Author, Type, Location, Status —
and there was no way to change them. Everything else Shelf knows about an item,
its series, publisher, year, page count, language, ISBN, the value it is carrying,
was a click away on the detail page, one item at a time. So the list was fine for
finding a book and useless for the questions a table is actually good at: which of
these have no publisher, what did I add last month, which of these are in German.

The list view now has a **Columns** picker: thirteen columns to show or hide in
whatever combination you want, remembered for next time.

### Added

- **A column picker in Browse's list view.** The toolbar's new **Columns** button
  opens a checklist of thirteen columns — Author, Type, Location, Status, Value,
  Series, Publisher, Year, Pages, Language, Added, Platform and ISBN/UPC. The
  first four are on to start with, which is what the list showed before; the
  other nine are new and start off. **Value** is the one the original request
  asked for: your manual value where you have set one, otherwise the ISBNdb
  estimate, in your display currency.
- **Your choice is remembered, per browser.** Turn on Series and Year, close the
  tab, come back next week and they are still on. It is stored in the browser
  rather than against your account, so a phone and a desktop keep their own
  column sets — usually what you want, since they have very different amounts of
  room. A new browser, a new device, or a cleared cache starts back at the
  defaults.
- **Reset to defaults**, at the bottom of the picker, puts the list back to
  Author, Type, Location and Status in one click.

The selection checkbox, the cover thumbnail and **Title** are always shown and
are deliberately not offered in the picker. Title is the row's link to the item,
so a row without it would be a row you cannot click.

Turning on more columns than fit does not widen the page — the table scrolls
sideways inside its own frame and the rest of the page stays put. Columns with
nothing to show read as empty rather than broken: an item with no publisher gets
an em-dash, the same as everywhere else in Shelf.

### Changed

- **Columns no longer disappear on their own at narrow widths.** Author used to
  vanish below 768px, Type and Location below 1024px, and Status below 640px,
  whatever you wanted. Now your selection is what you get at every width, so a
  phone shows all four default columns and the table scrolls sideways to fit
  them. This is the deliberate trade for a picker that works: a column that
  hid itself at a breakpoint could not also be one you switched on, and being
  able to tick Author on a phone and have nothing happen is worse than a table
  you drag. If you prefer the narrower phone view, untick the columns you do not
  want on that device — the choice is per-browser, so it will not follow you back
  to the desktop.

## [0.17.7] - 2026-08-25

**Sync Now** on the Audiobookshelf card was greyed out on every page load, for
every setup — including one where the URL and token had been saved for months
and the scheduled sync was running perfectly. The button said *"Enter URL and
token to sync"* at someone who had already done exactly that. The only way to
revive it was to retype the token, which made it look like the saved credential
was the problem when it never was.

The button was asking the wrong question. It checked what was *typed into the
form*, and the token box is deliberately always empty — Shelf never writes a
saved credential back into the page. A manual sync reads the credentials the
server has stored, so that is what the button now checks.

### Fixed

- **Sync Now works for a saved Audiobookshelf configuration.** The button is
  live whenever the server has a URL and a token to sync with, whether they were
  saved in Settings or supplied through `ABS_URL` / `ABS_TOKEN` in the
  environment. Scheduled sync was never affected — this was only ever the manual
  button.
- **The button says which of the two things is missing.** Three states instead
  of one: *"Sync Now"* when it will work, *"Save your settings to sync"* when
  credentials are typed but not yet saved, and *"Enter URL and token to sync"*
  when there is nothing to sync with. The middle one is new — the old label
  could not describe it, and it is the state you are in the moment before you
  press Save.

Note that Sync Now deliberately stays disabled for credentials you have typed
but not saved, even though **Test** beside it lights up for them. That is not an
inconsistency: Test sends what is in the boxes, so it can check a credential
before you commit to it, while a sync reads what the server has stored and would
fail on values it has never seen.

## [0.17.6] - 2026-08-25

An integration credential does not have to be typed into Settings — it can come
from an environment variable instead, which is how you would wire Shelf to
Docker secrets or a secrets manager. But the Settings page decided whether an
integration was configured by asking whether it had *saved* the credential
itself, and an environment variable leaves nothing to save. So the **Test**
button sat greyed out in front of an integration that was working perfectly,
and the only way to check a key was to paste a second copy into the form.

The page now asks a different question — *is a credential available?* — which an
environment variable answers just as well as a stored one.

### Fixed

- **Test buttons work for credentials supplied by environment variable.** All
  five — Audiobookshelf, Hardcover, ISBNdb, TMDb and IGDB — are live when the
  credential is in the environment, and they check it where it actually lives
  rather than reporting it missing. IGDB still waits for both halves of its
  pair: one of the two is not a credential.
- **Valuate Collection and both Hardcover transfers use it too.** Collection
  valuation, Import from Hardcover and Export to Hardcover read the same
  environment credential the rest of Shelf already read. Previously they either
  refused to start or started and immediately announced that the key was
  missing.
- **The documentation describes what the page actually does.** Configuration
  used to promise that an env-supplied credential "shows as *set by
  environment*" in the interface. It never has, in any version. That claim is
  replaced by what is true: the field stays blank because Shelf never echoes a
  secret back, the environment value takes priority over anything stored, Test
  key works against it, and removing it means changing your environment —
  Settings cannot reach it.

Deliberately still absent: a credential that comes only from the environment
shows **no** "Remove saved key" checkbox and **no** "Saved — leave blank to
keep" label. Both would be lying. There is no stored row to remove, and no
checkbox can reach into your environment, so Shelf stays quiet about where a
working credential came from rather than offering a control that cannot work.

## [0.17.5] - 2026-08-25

A filtered Browse view is meant to be bookmarkable — that is the point of
putting the filters in the address bar. But if the address ever arrived
damaged, from a link a chat app had truncated or a hand-edited URL with a typo
in it, Shelf answered with a server error page instead of a library. A
bookmark that rots into an error is worse than one that rots into an empty
shelf, because the error gives you nothing to correct.

Now a filter value that cannot name anything simply matches nothing, which is
already what a bookmark pointing at a location you have since deleted does.

### Added

- **The README shows how many tests each suite carries.** Two badges beside the
  CI one — unit and end-to-end, counted separately, because the two suites
  cannot run in a single invocation and a combined number would hide that. The
  counts are generated from what pytest collects, not typed in, and a lint in
  the standard check set fails if they drift, so the badge cannot quietly go out
  of date the way a hand-written one does.

### Fixed

- **A damaged Browse link no longer shows an error page.** A filter value that
  cannot name a location — from a truncated link, a typo, or an edited address
  bar — used to fail the whole page with a server error, on both Browse and the
  search behind it. It now does what a link to a location you have since
  deleted already did: shows no items, with the filter still listed so you can
  clear it. Deliberately *no* items rather than all of them: the filter chip
  stays on screen, and a chip that says the view is narrowed while the grid
  shows the whole collection would be lying to you.

## [0.17.4] - 2026-08-25

Three screens were laid out against a width nobody had declared. A file picker,
a badge and a dropdown are each as wide as the font renders them, and Shelf's
layout had been budgeting those as if they were fixed sizes — so a row that fit
on the machine it was measured on ran off the edge of the screen on a machine
with a slightly wider system font. On a 320px phone the Settings page scrolled
sideways; on a tablet the photo-intake review row squeezed the book title down
to something too narrow to read.

The fix is to declare the widths that were being guessed, and to give the rows
somewhere to wrap when they still do not fit. Nothing about what Shelf does
changes — but if you use Settings on a small phone, or review a shelf photo on
a tablet, the page you get is the one that was intended.

### Fixed

- **Settings no longer scrolls sideways on a narrow phone.** The Data tab's
  three file pickers and the Library tab's location, borrower and platform rows
  had no declared width, so they were as wide as the system font made them —
  fine on some machines, 25px past the edge of a 320px screen on others. The
  file pickers now take the full width of their row, and the location, borrower
  and platform rows wrap their Remove button onto a second line rather than
  pushing it off the screen.

### Changed

- **The photo-intake review row now becomes a single line at 1024px instead of
  768px.** Between those widths it keeps the stacked three-line layout. The
  single-line version was fitting only because of how wide one particular
  system font happened to be; on other machines the title box was squeezed to
  92px, which is too narrow to read a book title in. Below 1024px the title now
  gets the full width of the row. On a desktop-width window nothing moves.

## [0.17.3] - 2026-08-25

Nothing in this release changes what Shelf does. It moves the test suite onto
pytest 9, which the previous set of pinned versions could not accept, and clears
out a warning filter that no longer had anything to suppress. It is written down
here because the version exists, not because you will notice it.

Runtime dependencies are untouched, and the published image never installs
development dependencies — so there is nothing in this upgrade for a running
instance to gain beyond staying current.

### Internal

- **The test stack moves to pytest 9.** pytest goes from 8.3.5 to 9.0.3 and
  pytest-asyncio from 0.25.3 to 1.4.0. The two had to move together:
  pytest-asyncio 0.25.3 declares `pytest<9`, so raising pytest on its own left
  the development requirements unsolvable and continuous integration failed
  before a single test ran.
- **A dead warning filter is gone.** `pytest.ini` carried a suppression for a
  deprecation warning that only the old pytest-asyncio emitted. Under 1.4.0 it
  emits none, and a filter that matches nothing cannot do anything except hide
  a future warning that matters.

Both suites pass unchanged on the new stack — 1,521 unit and integration tests
and 123 browser tests — on Python 3.12 and Python 3.14.

## [0.17.2] - 2026-08-24

Open a filtered Browse link — `/browse?owned=0`, a bookmark, a "DVDs on Shelf A"
URL you shared with someone — and the numbers beside each filter option were the
whole library's, not the filtered view's. Touch any filter and they all jumped to
different values you had not asked for, and a media type that no longer had
matches vanished from the list entirely. Nothing was wrong with the items you saw;
the counts above them were simply answering a different question.

They now answer the same question on the first paint that they have always
answered afterwards: how many items you would get if you picked that option.

### Fixed

- **Browse filter counts no longer change the moment you touch a filter.** The
  Collection page counted every option against your whole library when it first
  loaded, then switched to counting against your current filters as soon as you
  used one. On a filtered URL those are different numbers, so the dropdowns
  rewrote themselves on the first interaction — locations losing their counts,
  types disappearing, the total more than doubling. Both renders now come from
  one shared calculation, so they cannot disagree.
- **A filtered Collection page could contradict itself.** Because the total was
  filtered while the per-option counts were not, `All Types (88)` could sit
  directly above `Book (90)` in the same dropdown — an "All" claiming fewer items
  than one of its own entries.
- **A very long search term in a `/browse?q=` URL is now capped** at 200
  characters, the same cap `/api/search` has always applied, so a pathological
  link cannot drag the page down.

### Changed

- **Counts next to each filter option describe what selecting it would give
  you**, which means an option can legitimately show more items than the grid
  below it: with a type filter active, `All Types` counts what you would see
  *without* that filter. This was already how the page behaved after any
  interaction; it is now also how it looks when it first loads.

## [0.17.1] - 2026-08-24

If you scanned a DVD or a video game, Shelf filed the barcode's title and
nothing else — no synopsis, no year, no cover — and it did that even when you
had entered valid TMDb and IGDB credentials. It looked like one bug. It was
four, stacked on the same path, and each one on its own was enough to produce
the same empty-looking result.

The setup instructions told you to copy TMDb's "API Key (v3 auth)", which is the
only credential Shelf never accepted; when TMDb rejected it, the code could not
tell "wrong key" from "no such film", so it filed the bare title and said
nothing. The barcode databases return retail shelf titles, not film titles —
`Goodfellas [DVD]  Feature Thriller Drama  Action  Suspense …` — and that whole
string was sent to TMDb as a search query, matching nothing. Any poster that
did come back was blocked before it could download. And the **Test key** button
confirmed all of this was fine.

This release repairs all four, and closes a credential that was being written
to your container log.

### Fixed

- **DVD and video-game scans file a synopsis, year and cover again.** Barcode
  titles are now cleaned of format tags, platform suffixes and edition noise
  before they reach TMDb or IGDB, and if the cleaned title finds nothing Shelf
  tries progressively shorter versions of it until a provider answers — which is
  what recovers a title buried under a retail category list. TMDb posters
  download. Either kind of TMDb credential authenticates.

  It will stop short rather than guess: Shelf will not shorten a title down to a
  single short word, because a one-word search does not come back empty, it
  comes back with a *different* film. When nothing matches, the item is still
  added with its title so the scan is never lost — you can then use **Retry
  ISBN** or **Search by Title** on the item.

  **Items you already scanned are not rewritten.** Anything filed as a bare
  title stays as it is; delete and re-scan it to pick up the metadata.
  ([#36](https://github.com/dgahagan/shelf/issues/36))

- **Changing your IGDB credentials takes effect immediately.** The cached Twitch
  token was not tied to the credentials it was issued for, so after you pasted a
  new Client ID or Secret in Settings, Shelf kept using the old token — and kept
  failing — for up to an hour.

### Changed

- **TMDb accepts either credential type, and the setup docs now say so.** Paste
  the 32-character **API Key (v3 auth)** or the long **API Read Access Token
  (v4 auth)**; Shelf detects which one you gave it. Previously only the v4 token
  worked, while the documentation asked for the v3 key.

- **Settings → TMDb → Test key now fails for a key that cannot work.** It used
  to authenticate differently from every real lookup, so it could report success
  for a credential that returned nothing on an actual scan. It now makes exactly
  the request a scan makes. If it starts failing for you after this upgrade, the
  key was never working — that is the bug being reported, not a new one.

### Security

- **Credentials are no longer written to the container log.** Your Twitch client
  secret was logged in full on every IGDB token refresh, and your TMDb key on
  every **Test key** click, because both travelled as URL query parameters and
  every outbound request URL is logged. The Twitch credentials now travel in the
  request body, and a filter blanks the value of any credential-named query
  parameter before the line is written — a second layer, because TMDb's v3
  authentication requires its key in the query string and cannot avoid it.

  Exploiting this needed access to your logs, so the exposure is limited to
  wherever those logs went. If you have shipped container logs anywhere off the
  host, or shared them when reporting a bug, **rotate your Twitch client secret
  and your TMDb key.**

## [0.17.0] - 2026-08-24

Some bugs are one mistake. Others are the same mistake, again, because the thing
you had to remember was written down in four places and you only changed three.
Shelf had three of those: the Browse filter set, the shape of an item as it gets
saved, and the version stamp on the offline cache. Between them they account for
most of the bugs reported since 0.7 — a filter that quietly stops narrowing, a
new field that saves from one screen but not another, a stylesheet the browser
refuses to let go of.

This release makes each of those a single place, with a check that fails if a
second copy appears. Most of it is invisible. The visible part is seven layout
fixes, a filter you could not clear, and a CSV import that was quietly
duplicating part of your library every time you used it.

### Fixed

- **The Settings page fits on a phone.** At a 390px-wide screen it was rendering
  519px wide on General and 640px on Data, so every tab scrolled sideways. Seven
  layout defects are fixed in total — the reported one plus six nobody had
  reported yet, across Settings, Browse, the item editor, Store Mode and the tag
  editor. Browser tests now measure every page at five widths (320, 390, 430,
  640 and 768) and fail on anything that overflows or squeezes a text column
  below 80 pixels, so this class of bug cannot ship again unnoticed.
  ([#35](https://github.com/dgahagan/shelf/issues/35))

- **Importing a CSV no longer duplicates items that have no ISBN.** The
  duplicate check only ran for rows *with* an ISBN, so every video game, DVD and
  ISBN-less book was re-added on every import — exporting your library and
  importing it straight back added a second copy of every one of them. Rows
  without an ISBN are now matched on title, author and media type, ignoring case
  and surrounding spaces.

  It deliberately only matches other rows that also lack an ISBN: a CSV row with
  no ISBN will **not** be treated as a duplicate of an edition you own that does
  have one, because those are genuinely different copies and silently merging
  them would lose one.

- **Filtering Browse by language alone now offers a way to clear it.** The
  "clear filters" control checked eight of the nine filters, and language was
  the one it missed — so a language-only filter left you with no way out but
  editing the URL.

- **Clearing filters no longer resets your grid/list choice.** Switching back
  to your preferred view after every clear was not a preference change you asked
  for.

### Changed

- **Browsers pick up a new stylesheet without being told twice.** Store Mode
  caches the app shell for offline use, keyed by a version stamp that a human
  had to remember to bump. Forgetting meant returning browsers kept serving an
  old stylesheet indefinitely — a hard refresh would not shift it. The stamp is
  now derived from the cached files themselves, so changing any of them changes
  it automatically.

  **On first launch after upgrading, Store Mode will re-download its offline
  files once.** That is the fix working; it settles immediately after.

- **The insurance valuation report and CSV export are unchanged**, and no
  database migration ships with this release. Existing data is untouched.

### Added

- **A responsive-layout check, a service-worker version check, and test-suite
  checks** now run on every change, alongside the existing security, CSRF and
  Alpine checks. Continuous integration runs the full browser suite too, which
  it previously skipped.

### Internal

Not user-visible, but it is what the release is mostly made of:

- The Browse filter set is declared once and drives the search query, every
  dropdown's cross-filter counts, the page templates and the browser code from
  that one declaration. The initial page load still carries its own copy —
  tracked in [#37](https://github.com/dgahagan/shelf/issues/37).
- Every path that creates an item — scanning, manual entry, CSV import, photo
  intake, Hardcover and Audiobookshelf sync, the offline queue, archive
  restore — now goes through one function that reads the item's shape from the
  database rather than carrying its own copy of it.
- The largest source file was split from 2,481 lines into four by feature area,
  and the Settings page from one 1,517-line template into one per tab.

## [0.16.3] - 2026-08-24

Nothing on screen was broken, which is most of why this was worth fixing. Every
load of the Settings page left an uncaught error behind in the browser's
console — invisible unless you went looking for it, and there on every single
load. A console that always has an error in it is a console nobody reads, so
the next error, the one that actually means something, arrives already
camouflaged. 0.16.2 cleared three of these off Photo Intake. This release
clears the last one Shelf was producing, and adds two guards so the next one
cannot sit there unnoticed for weeks.

### Fixed

- **The Settings page no longer throws on load.** Its archive-import summary
  carried the same guard shape that made `/intake` throw before 0.16.2's fix:
  Alpine's CSP build evaluates both sides of `&&` before applying it, so a
  guard meant to check whether an import result existed dereferenced it
  regardless, and threw when it didn't. This was the last such guard the new
  lint can see. The class is now closed twice over — a lint rejects the unsafe
  form before it can be committed, and the automated browser tests now fail
  when a page leaves an uncaught error behind.

  Nothing about what the page *shows* changes: the import report still lists
  what was imported, updated and skipped, and still counts and names any errors
  the archive produced. The error was thrown while rendering a summary that
  rendered correctly anyway.

## [0.16.2] - 2026-08-23

Photo Intake's review list is where you check what the vision model thought it
saw before any of it reaches your library — and the title, the one thing you
most need to read, was the narrowest control in the row. It was narrowest of
all on the rows carrying the **recognized** badge: the badge that means *this
one was identified from the cover, not read, so double-check it*. On a phone a
34-character title showed nine characters. Underneath, the row's mobile layout
had never been declared at all, so which controls shared a line depended on
whether the optional badge happened to be there, and any change that helped one
row shape quietly hurt the other. This release declares that layout and gives
the title the room it needed.

### Fixed

- **Photo Intake review rows give the title room to be read.** Below 768px the
  row is now three declared lines — checkbox, title and badge; author and ISBN;
  the media type — identical for both row shapes, and from 768px up it stays
  the single line it always was. A plain row's title goes from 87px to 287px on
  a phone and from 161px to 225px on the desktop row; a `recognized` row's goes
  from 88px to 152px on desktop and holds its 214px on a phone, where it can no
  longer collapse because a neighbouring width changed. Tablet-portrait and
  narrow desktop windows gain the most: at 680px a `recognized` title went from
  19 readable characters to 34 — the whole title.

- **`/intake` no longer throws on every page load.** Three template guards
  dereferenced the import result before it existed. Alpine's CSP build
  evaluates both sides of `&&` before applying the operator, so the guard
  itself threw — three console errors per load, any one of which could have
  masked a real one.

### Changed

- **Long author names now truncate on desktop, where they did not before.**
  The author field narrows from 192px to 128px at 768px and up — the cost of
  the space the title gained. The field is still fully editable and scrollable,
  and the author is not what the `recognized` badge asks you to verify. Below
  768px the field is flexible and lands near 150px, wider than the fixed width
  it would otherwise have had.

## [0.16.1] - 2026-08-23

Photo Intake uploaded your photo at full resolution, and a modern phone camera
makes that a problem. A 50-megapixel still is around 8 MB and 8160 pixels down
its long edge, while the model resizes every image on arrival and never looks
at more than a fraction of those pixels — so each send pushed roughly eleven
times more data up the link than the model would ever see. Worse, Anthropic
refuses any image over 8000 pixels on a side, which is exactly what a recent
flagship phone produces, and all Shelf could tell you was "try again". This
release shrinks the photo in your browser before it is sent, and makes a
provider's refusal say what it actually objected to.

### Fixed

- **A 50-megapixel phone photo sends and reads.** Photos over the model's
  limit were rejected outright; the same photo now uploads at a fraction of the
  size and comes back with the books in it. A real 6144 × 8160 Pixel still went
  from a 7.6 MB upload that Anthropic refused to a 0.66 MB upload that read all
  eleven spines.

- **Choosing a different photo while one is being analyzed no longer mixes them
  up.** Previously the first photo's results could land under the second
  photo's preview. The photo-choosing buttons now grey out for the duration of
  an analysis, and a replacement arriving by any other route discards the
  older analysis rather than displaying it.

- **Send as-is and Send high-res pressed together send one photo, not two.**
  Tapping both in quick succession used to start two analyses and bill for
  both.

### Changed

- **Send as-is uploads a resized copy, at exactly the size the model ingests.**
  Nothing larger goes up once Shelf knows what the provider will accept. This
  also applies to a plain **Read Photo** when the photo is over the model's
  ingest size but not by enough to trigger the tiling offer — a band where the
  old behaviour uploaded the full file for no benefit. **Send high-res
  (tiled) is unchanged**: tiles are still cropped at full resolution, which is
  the entire point of that option. If the plan step fails for any reason, the
  original file is sent exactly as before, so a hiccup there is never fatal.

- **The "what the AI will see" preview is now drawn the same way the upload
  is.** Same resizing pass, same dimensions — so the image you judge for
  legibility before paying for tiles is the image that gets sent, rather than a
  rougher approximation of it. The resize now steps down in halves rather than
  in one jump, which is gentler on small text like spine lettering. The
  provider may still adjust the image slightly on its own ingest.

- **For Ollama and OpenAI-compatible providers, the Image size setting now sets
  the upload size too.** It previously only decided when the high-res tiling
  offer appeared. If you run a model that reads larger images natively, raise
  it — at the 1024 default a 50-megapixel photo uploads at about 0.2 MB, at
  3000 it uploads at about 1.1 MB. Anthropic and OpenAI have fixed ingest sizes
  of their own, so nothing changes there.

- **A provider that rejects a photo now says why.** Instead of "Anthropic API
  error (HTTP 400) — try again", the error line carries the provider's own
  explanation — for example that the image exceeds 8000 pixels on a side.
  Transient failures (rate limits, timeouts, server errors) keep the old "try
  again" wording, because retrying is genuinely the right response to those.
  The same applies to OpenAI-compatible endpoints. Ollama is unchanged: its
  error responses are not shaped like the cloud APIs' and its common failure
  already had a tailored message.

- **Each analysis logs what it uploaded** — one line per request naming every
  part's filename, type and size, visible on the Logs page. Useful for
  confirming a photo really was resized before it went out, or for sizing a
  tiled send.

There is still no way to cancel an analysis once it has started, and no rotate
or crop step before sending — a stale analysis is discarded rather than
aborted, and tiling is the crop.

## [0.16.0] - 2026-08-22

Photo Intake only ever offered a plain file picker. On a desktop that meant a
webcam was unreachable — photograph the shelf on your phone, transfer the
file, browse for it. On a phone it was worse in the other direction: the
picker forced the camera open and hid the photo library, so a shelf photo you
had already taken could not be chosen, and a fresh shot gave no hint whether
the spines were legible until after the analysis had been paid for. This
release gives intake an explicit capture step on both.

### Added

- **Take photo and Choose photo** replace the single picker on the Photo
  Intake page. On a phone, **Take photo** opens the native camera app and
  hands back a full-resolution still — deliberately not an in-page
  viewfinder, because a live video frame is typically 1080p while the camera's
  own still is 12 MP or more, and spine legibility (and whether the high-res
  tiling offer appears at all) depends on those pixels. **Choose photo** opens
  the phone's photo library or a file on disk, which the old picker hid on
  most phones.

- **A webcam viewfinder on desktop.** Where there is no camera app to hand off
  to, **Take photo** opens an in-page viewfinder with **Capture** and
  **Cancel**, so a laptop pointed at a shelf is now a usable path. It needs the
  HTTPS certificate trusted (as the barcode scanner already does); on a desktop
  with no camera the button says "No camera found. Use Choose photo instead."
  and leaves you on the picker rather than dead-ending.

- **A low-resolution advisory.** When a photo is small rather than oversized —
  a webcam frame, or a library photo a messaging app re-compressed — the plan
  step says "This photo may be too small to read" and offers **Take another
  photo** / **Choose another photo**. It is advisory, not a gate: Read Photo
  stays enabled and the analysis runs if you say so. A native phone photo
  essentially never trips it. The advisory and the high-res tiling offer are
  mutually exclusive by construction — one says the photo is too big to send
  as-is, the other that it is too small to read well; you never see both.

### Changed

- **On phones, the picker no longer forces the camera.** The old single input
  carried a hint most mobile browsers read as "camera only, no library"; that
  hint is gone, so **Choose photo** now reaches the photo roll. Taking a shot
  is one tap further — it has its own button.

Nothing is stored server-side by either path: captured and chosen photos are
analyzed in memory, exactly as uploads were before. Gathering several frames of
a long shelf into one analysis is not part of this release.

## [0.15.0] - 2026-08-22

Photo Intake could only read spines. That left out the books least likely to
have a usable barcode in the first place — kids' picture books too thin to
print a spine, vintage manuals, anything you would naturally lay flat — and it
threw away the ISBN printed on a back cover even when the photo showed it
plainly. This release makes a face-up photo a first-class input: covers are
recognized as well as read, a printed ISBN gets the same lookup a barcode scan
does, and each candidate row carries its own media type so a DVD in the pile
stops being filed as a book.

### Added

- **Face-up covers are read.** Photograph books on a shelf, in a stack, or laid
  flat with the front cover showing. The model reads the spines it can read and
  identifies the covers it can't, so a barcode-less picture book gets a row
  where a spine photo would have given you nothing. Recognition leans on a
  printed title or byline to anchor itself, so a cover carrying no text at all
  is the hardest case and may produce no row rather than a recognized one.

- **A `recognized` marker on rows the model identified rather than read.** A
  title lifted off cover art is usually right and occasionally confidently
  wrong. The badge sits on the row itself — no hovering, no guessing which rows
  deserve a second look before you confirm.

- **Printed ISBNs reach the catalogue.** If a back cover with its barcode
  happens to be the side in frame, the ISBN beside it is read, checksum-checked
  and pre-filled into an editable field on the row. Confirming that row runs the
  same lookup a barcode scan does, so it arrives with exact-edition publisher,
  year, page count and cover art instead of a title-and-author guess.

  A misread ISBN is dropped to blank rather than guessed at, and a valid ISBN
  naming a visibly different book is rejected rather than trusted — a wrong
  edition costs you nothing, a wrong book costs you a catalogue entry.

- **A media type per candidate row.** Set a row to DVD / Blu-ray, video game or
  any other type before confirming. The duplicate check is scoped to that type,
  so the ebook of *The Hobbit* no longer blocks the hardback, and non-book rows
  skip the book-cover lookup entirely. Discs and games are classified, not
  looked up: setting a row to DVD keeps it out of the book catalogue, but there
  is no TMDb or IGDB lookup from an intake row yet.

- **The Done panel says which rows found nothing.** A row that imported on title
  alone now reads `— no metadata found, added title only`, so a thin result is
  visible at import time rather than discovered weeks later on the item page.

### Changed

- **The Photo Intake button now reads "Read Photo"**, not "Read Spines" — the
  page no longer does only spines.

- **Cover enrichment skips non-book rows**, in photo intake *and* in CSV import.
  An authorless DVD or video game sent through the cover pipeline could match
  the first Open Library hit for its title and acquire a novel's ISBN and cover
  art. Both paths now filter to book-ish media types before queueing. If you
  have imported discs or games by CSV with cover enrichment on, check them.

- **Cost estimates rose slightly.** The unified spine-and-cover prompt is longer
  and each returned row now carries an ISBN and a source, so the preview
  estimates more tokens per book than it used to. The estimate changed; the
  price per token did not.

### Fixed

- **A correctly-read ISBN is no longer discarded when the back cover prints an
  alternative title.** `The Hobbit or There and Back Again` on the cover against
  `The Hobbit` in the catalogue was treated as a disagreement and the ISBN
  thrown away — whether it survived came down to whether the cover printed a
  colon. The `or …` / `, or …` form is now recognized as the same book.

## [0.14.0] - 2026-08-22

The `items` table carries 36 columns. The detail page rendered 20 of them and
the edit form exposed 20 — but not the same 20, and ten were visible in
neither. The gaps were not cosmetic: the page never told you when a book
entered your catalogue, whether you actually owned it, how old its valuation
was, or that you had read it three times. This release surfaces the item
record's own facts, as distinct from the book's.

### Added

- **A record footer on the item page** — `Added 2026-03-14 · Updated
  2026-08-02 · via audiobookshelf` — in a muted line below the action buttons.
  `Source` moves here out of the metadata grid, where it never belonged: the
  grid answers "what is this book", the footer answers "what is this row".

- **A Wishlist badge** beside the title when an item is not owned. Browse has
  badged wishlist items for a while; the detail page did not, so the one page
  that shows a book in full was the one page that would not tell you whether
  you own it.

- **An as-of date on estimated values** — `$24.00 (as of 2026-03-01)` — so a
  price fetched eight months ago no longer looks like today's. Manual values
  deliberately keep their `(manual)` marker with no date: nothing records when
  you typed one, and showing a date there would assert something false.

- **Reading history.** A book you have finished more than once now shows a
  collapsed `Read 3 times` section listing every logged read with its start
  and finish dates. It renders from both places the reading-status control is
  drawn, so marking a book read updates the count in place rather than
  swapping in a section whose history vanished.

- **Series progress on the item page**, from two clearly separated sources:
  `· you own 3 of 1–4, missing #2` from your own shelves, and `· 7 in series
  (Hardcover)` when a Hardcover series record exists. They are never blended
  into one number — a local gap count and a published series length answer
  different questions, and merging them produces a figure that is true of
  neither. The series name now links to the Series page.

- **A Series # field on the edit form.** `series_position` has been writable
  through the API all along but had no input on the form — you could store a
  position and then never correct it. Fractional positions (a `#2.5` novella)
  are accepted and now render as `#2.5` rather than being truncated to `#2` on
  the item page and in Hardcover search results.

- **An admin-only Integration IDs block**, collapsed at the bottom of the item
  page: the internal id, ISBN-10, UPC, and the Audiobookshelf and Hardcover
  identifiers. Read-only and admin-only — these are sync-owned, and
  hand-editing them desynchronises an item silently. Editors and viewers do
  not see the block at all.

### Changed

- **Series that differ only in capitalisation are now one series on the Series
  page.** `Dune Saga` and `dune saga` previously produced two cards, even
  though renaming, disbanding, completeness checks and the Hardcover record
  all already treated them as the same series. The Series page was the odd one
  out; it now groups case-insensitively like everything else, displaying the
  most common spelling.

### Fixed

- **The edit form no longer erases a stored value of `0`.** Any numeric field
  holding zero rendered as an empty input, and saving the form — even after
  changing something unrelated — wrote the blank back as NULL.

## [0.13.0] - 2026-08-22

A book with no series assigned was unreachable. The Series page filtered those
items out of existence, and Browse has no series filter of any kind — so the
only way to find them was to already know their titles. They now surface as an
Unassigned block at the bottom of the Series page, reported by
[@LegendaryB](https://github.com/LegendaryB)
([#31](https://github.com/dgahagan/shelf/issues/31)).

### Added

- **Books with no series now appear on the Series page**, in an "Unassigned"
  block after your real series. The heading carries the true total — "1014
  books with no series" — and the strip below it shows a sample of twelve
  covers, with "· showing 12" in the count line when there are more. Click any
  cover to open the item and set a series on its edit page.

  It is deliberately not a series. It has no rename, disband, mark-complete,
  synopsis or Hardcover-check controls, it is excluded from the `Series (N)`
  heading count, it never appears in the rename autocomplete, and it sorts
  last rather than by size — an unassigned pile is usually the biggest group
  in a library, and it should not become the headline of a page about series.

  The Complete and Incomplete filter chips hide it. A pile of unsorted books
  makes no claim about completeness either way, and filing it under
  "Incomplete" would be exactly the kind of claim the three-state model exists
  to avoid.

  Scope is books — `book`, `kids_book`, `audiobook`, `ebook` and `comic`. CDs,
  DVDs and video games essentially never carry a series, so including them
  would bury the books you were looking for.

  If your library has no series at all, the block still renders alongside the
  "No series yet" message — that is exactly when knowing how many unsorted
  books you have is most useful.

## [0.12.0] - 2026-08-21

Scanning a stack of books used to get slower and flakier the longer you went:
every scan downloaded its cover while you waited, and nothing paced or retried
the requests going out. Covers now download in the background, and every
outbound lookup is throttled per host and retried on transient failures
([#27](https://github.com/dgahagan/shelf/issues/27)).

### Changed

- **Scanning no longer waits for the cover.** The result card appears as soon
  as the metadata lookup finishes, with a placeholder that fills itself in a
  second or two later. Covers are fetched by a background worker instead of
  inside the scan request, so a slow or unresponsive cover host no longer
  holds up the scan — which is what made bulk scanning degrade.

  If the worker is busy — a big import draining, say — the placeholder settles
  after a couple of seconds rather than polling forever. The cover still
  arrives; it shows up on the next page load. CSV import and photo-intake
  enrichment go through the same queue, and a restart re-queues anything added
  in the last 48 hours that is still missing a cover.

- **Outbound lookups are paced and retried.** Every metadata and cover request
  now goes through a shared per-host rate limiter and, where appropriate, a
  bounded retry with backoff that honours `Retry-After`. Hosts are paced
  independently, so a slow Hardcover response no longer delays an Open Library
  lookup.

  The pacing follows each service's published guidance. Notably, Open Library
  limits ISBN-keyed cover requests to 100 per IP per 5 minutes and returns a
  403 beyond that — which previously read as "no cover found" and left large
  imports silently blank. Shelf now paces that host accordingly and identifies
  itself with a contact URL, as Open Library asks.

  Timeouts are retried only off the request path. A scan still fails after a
  single timeout rather than retrying two more times, so the worst case for a
  scan is what it always was.

- **Settings shows what the cover queue is doing.** A line under Retry Missing
  Covers reports how many lookups are queued, how many gave up since startup,
  and how many items have no cover — visible when there is something to
  report, so a batch that quietly failed is no longer invisible.

### Fixed

- **Retry Missing Covers no longer attaches book covers to DVDs, games and
  CDs.** The bulk retry swept every item without a cover, including non-books,
  and handed them to a book-catalogue title search. Because that search accepts
  the first match when an item has no author listed, a DVD called "Dune" could
  end up with the novel's cover — and the novel's ISBN written onto it. The
  sweep is now restricted to books; covers for discs and games are re-fetched
  from the item page, which uses the sources that can actually answer for them.

- **A single slow lookup no longer aborts a bulk cover retry.** One Open
  Library timeout returned a server error and discarded the covers already
  fetched in that run. Each item is now handled independently, so the run
  finishes and reports what it managed.

## [0.11.1] - 2026-08-20

Removing a borrower who had ever returned a book failed with a 500, reported
by [@LegendaryB](https://github.com/LegendaryB)
([#29](https://github.com/dgahagan/shelf/issues/29)). Fixing it surfaced a
second, quieter problem in the same corner of Settings: none of the
delete confirmations were running at all.

### Fixed

- **Removing a borrower with past loans no longer returns a 500**
  ([#29](https://github.com/dgahagan/shelf/issues/29), reported by
  [@LegendaryB](https://github.com/LegendaryB)). Lend a book, take it back,
  then try to remove the borrower — the delete failed with a server error,
  and it kept failing. A borrower became permanently undeletable the moment
  their first loan completed.

  Loan rows reference the borrower and the database enforces that reference,
  so deleting a borrower who still had history attached was rejected
  outright. The original guard only checked for loans that were still *out*,
  which is why a borrower with nothing on loan still could not be removed.
  Removing a borrower now removes their completed loan history with them —
  the same "clean up the references and delete" behaviour that removing a
  location or a platform has always had. Their loans disappear from the
  affected items' history; other borrowers' loans on those same items are
  untouched.

  Note that this is not reversible in place. A backup taken before the
  deletion restores it; a portable archive export does not, because merge
  import will not re-attach loan history to books you still have. The
  confirmation dialog now tells you how many past loan records are about to
  go, which brings us to the second half of this release.

- **Delete confirmations on the Settings page actually appear now.** Every
  "are you sure?" on that page — borrowers, locations, and game platforms —
  had been silently dead. The confirmation was wired up as an inline
  handler, and Shelf's content-security policy refuses to run those, so all
  three destructive deletes fired immediately on click with nothing asked.
  There was no error and no visible symptom; the dialog simply never
  happened. All three now use a policy-clean handler and genuinely ask
  first, and there is browser-level test coverage pinning that they do.

- **A borrower who still has a book out gets a real answer.** Attempting
  that removal used to dump a line of raw JSON into the browser, which you
  had to navigate back from. It now returns you to Settings with a plain
  explanation that the item needs checking in first.

## [0.11.0] - 2026-08-20

The metadata half of internationalization. Shelf now knows what language an
edition is in, lets a bilingual household browse by it, and gives German
ISBNs a first-class metadata source: the Deutsche Nationalbibliothek.

### Added

- **DNB metadata source for German ISBNs.** Scans and adds of `978-3` ISBNs
  consult the Deutsche Nationalbibliothek's SRU catalog (free, no key, CC0
  metadata) *before* the usual Open Library → Hardcover → Google Books
  cascade — the national bibliography is authoritative for its own
  registration group. A DNB miss falls through to the existing cascade
  unchanged, and non-German ISBNs behave exactly as before. The routing is a
  registry (`ISBN prefix → provider`), so future national sources are one
  client file and one line each.
- **Edition language, everywhere it needs to be.** Items have a `language`
  field (ISO 639-1), captured automatically from DNB, Open Library, Google
  Books, and photo intake; editable on the add and edit forms (unmappable
  codes are preserved, never silently discarded); shown on the item page.
  Existing libraries are backfilled once from unambiguous ISBN registration
  groups (`978-0/1` → English, `978-3` → German, …) — items outside the
  unambiguous set stay unset.
- **Browse language filter.** Appears only when your library actually
  contains language data, offers only the languages it contains, and
  composes with every other filter — counts included.
- **Search-language setting.** Settings → Display → *Metadata search
  language* steers title search, CSV-import ISBN recovery, and the
  photo-intake edition preference toward your language's editions, so a
  German user's spine photos stop resolving to English editions. Defaults
  to English — nothing changes unless you change it.
- **DNB cover art.** German ISBNs try the DNB/MVB cover service after the
  existing sources, filling covers Open Library and Amazon often miss.
- **Library archives carry language** through export → import round trips;
  archives from older versions import cleanly.
- **Scan feedback on manual entry.** Typing an ISBN and hitting Enter now
  pops a toast with the outcome (added / duplicate / invalid) — previously
  the result card landed below the fold and the submit looked like a
  silent no-op.
- **Photo intake shows it is working.** A visible spinner panel during
  spine analysis ("large shelves can take a minute") and while adding the
  confirmed books — the old button-label swap was easy to miss on mobile.

### Fixed

- **Browse filter dropdowns went dead after the first change.** The
  cross-filter count refresh replaces the dropdowns via an out-of-band
  swap, but the swapped-in elements were never re-wired — so the second
  and every later dropdown change silently did nothing until a page
  reload. Present in every release since the counts shipped; caught by
  this release's new end-to-end coverage.

Books whose author name carries an accent, a middle initial, or a stroked
letter get their cover art again. If your library has items stuck without a
cover, run Settings → Data → Maintenance → **Retry Missing Covers** after
upgrading — it will now find many of them, and it now also looks at items it
used to skip entirely.

### Fixed

- **Author matching no longer rejects the same person written a different
  way.** Every metadata lookup checks the result's author before trusting
  it — that guard is what stops a study guide or graded-reader adaptation
  being mistaken for the real book. But the check was a plain substring
  test, so it only accepted names spelled character-for-character alike,
  and quietly rejected the same author written any other way:

  | Your item says | The source says | Result |
  |---|---|---|
  | `Stanislaw Lem` | `Stanisław Lem` | no cover |
  | `Richard P. Feynman` | `Richard Phillips Feynman` | no cover |
  | `James Duane` | `James J. Duane` | no cover |

  Matching now folds accents and stroked letters (`ł`, `ø`, `đ`, `ħ` — which
  Unicode normalisation alone leaves untouched), and accepts an initial in
  place of the name it abbreviates. Surnames must still agree exactly and
  distinct given names are still rejected, so `Frank Herbert` continues not
  to match `Brian Herbert` and the study-guide guard is unchanged.

  **Photo intake was hit hardest**, because the vision model transcribes
  whatever is printed on the spine — which is exactly where ASCII-ised
  accents and abbreviated middle names come from. On the shelf photo used
  for this project's own demo, 3 of 11 books lost their covers to this.

  The check lived in three separately-maintained copies (item cover
  enrichment, photo intake, synopsis lookup), all with the same flaw; they
  are now one shared helper, so the next improvement lands on all three.

- **"Retry Missing Covers" can now actually recover the items it is for.**
  The button skipped every item that had no ISBN — `WHERE isbn IS NOT NULL`
  — and for the rest tried only the ISBN cover chain, never the title and
  author search. So the two groups most likely to be missing art (items
  added without an ISBN, and editions whose ISBN has no cover anywhere)
  were precisely the ones it could never fix.

  Retry now considers every item without a cover and runs the same full
  resolution the import path uses, including the title/author fallback and
  storing any ISBN it recovers along the way. Combined with the author fix
  above, a single run should clear a good deal of long-standing backlog.

## [0.10.0] - 2026-08-20

Camera scanning now works on iOS Safari — on the scan page **and** in Store
Mode — reported by [@dgahagan](https://github.com/dgahagan)
([#12](https://github.com/dgahagan/shelf/issues/12)) and largely built by
[@fabian1512](https://github.com/fabian1512)
([#23](https://github.com/dgahagan/shelf/pull/23)).

**Store Mode re-downloads its offline files on first visit after upgrading.**
The service worker cache version moved to v4 to pick up the new scanner
files; this is automatic, but the first load needs a connection.

### Fixed

- **Barcode scanning on iOS Safari** ([#12](https://github.com/dgahagan/shelf/issues/12)).
  Shelf's scanner used html5-qrcode everywhere, which has long-standing
  camera-stream, autofocus and detection-rate problems on iOS Safari —
  scanning was unreliable to the point of being unusable on iPhones and
  iPads. Shelf now detects iOS and drives the camera with
  [ZXing](https://github.com/zxing-js/browser) there instead, keeping
  html5-qrcode byte-for-byte unchanged on every platform where it already
  works. USB and Bluetooth scanners were never affected.

  **Store Mode gets the fix too, not just the scan page.** Store Mode is the
  take-your-phone-to-the-bookshop surface — the place an iOS camera is most
  likely to be the only scanner available — and the original contribution
  covered only the scan page. Both pages now share one scanner engine, so
  the next engine fix cannot land on one page and miss the other, which is
  exactly how Store Mode was left behind by this bug in the first place.

  The ZXing path restricts decoding to the 1D retail formats (EAN-13, EAN-8,
  UPC-A, UPC-E), requests a 1080p-ideal stream and enables ZXing's
  try-harder mode — those settings are what buy the detection rate on iOS.
  UPC-E is new to the format list, which matters for video-game and DVD
  barcodes.

  Engine selection is a device check, not a preference: there is no setting
  to override it, because html5-qrcode on iOS does not fail — it starts
  successfully and simply detects poorly, so there is nothing to detect at
  runtime.

### Added

- **Vendored JavaScript is now verified against its pinned hashes.** Shelf
  ships all third-party JS locally rather than from a CDN, with SHA-384
  hashes recorded in `static/vendor/HASHES` — but nothing checked them.
  A test now recomputes every vendored file's hash and fails if a blob or a
  hash line was altered, in either direction, so a modified dependency
  cannot pass unnoticed.

### Changed

- **Both camera pages share a single scanner engine module.** The camera
  lifecycle — engine selection, start, stop, pause, resume — moved into one
  framework-free module used by the scan page and Store Mode alike. No
  user-visible behaviour changed on any platform that already worked.

## [0.9.0] - 2026-08-20

Collection values render in the currency you choose, requested by
[@LegendaryB](https://github.com/LegendaryB)
([#26](https://github.com/dgahagan/shelf/issues/26)).

**This is display formatting, not conversion.** Shelf never converts amounts
between currencies — see the note under the setting below for why, and what
that means if you use ISBNdb valuation.

### Added

- **A display currency setting, and every value surface honours it**
  ([#26](https://github.com/dgahagan/shelf/issues/26)). Settings → Collection
  gains a currency picker covering 20 currencies. The stats tile, item detail,
  the item-edit field label and its ISBNdb hint, the valuation report (summary
  tiles, group subtotals, per-item cells and the grand total), the stats
  valuation chart's tick labels and tooltips, and the live valuation run log
  all switch to the currency you pick.

  Symbol placement, spacing and precision follow the currency rather than
  being bolted onto a dollar format: prefix currencies render tight
  (`€1,234.56`), suffix currencies take a space (`1,234.56 kr`), and
  zero-decimal currencies round (`¥1,235`). Thousands separators are now
  applied everywhere — previously only the stats tile grouped them, so the
  same number could render two ways on two pages.

  **Amounts are never converted.** The setting relabels what a number *is*,
  it does not restate it in another currency. Exchange-rate conversion was
  considered and rejected: it needs a live rate feed in an app that is meant
  to work offline, and it would make two insurance reports generated a week
  apart disagree on the total with nothing in the collection changed — which
  is exactly what an insurance document must not do. Manual values you type
  need no conversion at all; they are already in your currency.

  One consequence is called out in the UI rather than hidden. ISBNdb returns
  **USD list prices**, so with a non-USD currency selected, batch valuation
  stores USD amounts that then display with your symbol. A caveat now appears
  beside the *Valuate Collection* button and in the valuation report footer
  whenever the currency is not USD, so the numbers are never silently
  mislabelled — most visibly in the report, whose whole purpose is insurance
  documentation.

  Existing installs are unaffected: USD is the default, and its output is
  byte-for-byte what it was before.

### Changed

- **The build's test and asset tooling got substantially cheaper to run.**
  `make test` is now quiet and parallel (~105s → ~17s), with
  `make test-verbose` for the old per-test roll-call and `make test-fast` for
  a re-run of just the last failures. `make checks-fast` splits the instant
  offline lints out from the network-bound dependency audit, while
  `make checks` keeps its full release meaning. `make css` resolves Tailwind
  from a pinned `package.json` instead of refetching on every invocation, and
  emits identical output. Building from source now also runs `npm install` as
  part of `make setup`.

  This also repaired `make verify`'s minimum-test-count guard, which had never
  actually worked — its comparison silently evaluated as false regardless of
  how many tests were present, so it would not have caught a deleted suite.

## [0.8.1] - 2026-08-20

A permanent upgrade crash-loop, reported and fixed by
[@exactmike](https://github.com/exactmike)
([#24](https://github.com/dgahagan/shelf/issues/24)) — plus two smaller
issues found while verifying 0.8.0.

**If your container is stuck crash-looping on `duplicate column name`, this
release fixes it with no manual intervention.** Upgrade and start it; the
database repairs itself on boot.

### Fixed

- **Upgrading no longer leaves the container permanently crash-looping**
  ([#24](https://github.com/dgahagan/shelf/issues/24),
  [PR #25](https://github.com/dgahagan/shelf/pull/25) by
  [@exactmike](https://github.com/exactmike)). A migration's `ALTER TABLE`
  could land on disk while the `schema_version` row recording it did not. On
  the next boot the migration replayed against a column that already existed,
  crashed with `duplicate column name: manual_value` *before* reaching the
  write that would have recorded it, and did the same thing on every restart
  after that. Confirmed on 0.5.0 through 0.8.0, on databases old enough to
  still have migrations pending.

  The mechanism is narrower than it first appears, and it explains the
  fingerprint. Python's `sqlite3` opens an implicit transaction before *DML*
  only, never before DDL — so an `ALTER` issued with no transaction open runs
  in autocommit and lands by itself, while every later `ALTER` in the same run
  joins the pending transaction and rolls back cleanly. Only the *first*
  pending migration was ever exposed, which is why this looked like a
  one-column problem.

  A wedged database now heals itself on the next start: the already-applied
  migration is recorded rather than replayed, and every migration behind it
  applies normally.

- **Migrations are now atomic, so this class of wedge cannot recur.** Each
  migration's schema change and the row recording it commit in one
  transaction — killed mid-upgrade, both roll back together. The fix above
  repairs databases already broken; this stops new ones from breaking, for any
  future migration shape rather than only the `ADD COLUMN` case that was
  reported.

  Two related hardening changes came with it. A migration against a table that
  doesn't exist yet is tolerated only when the table is one the schema
  bootstrap genuinely creates later — a typo'd table name now fails loudly at
  boot instead of being silently recorded as applied. And two migration runs
  that overlap (a restore landing while the app is starting) no longer collide
  on a duplicate version row.

- **Static assets no longer serve stale after an upgrade**
  ([#21](https://github.com/dgahagan/shelf/issues/21)). `/static` and
  `/covers` sent `ETag` and `Last-Modified` but no `Cache-Control`, so
  browsers fell back to heuristic freshness and could keep executing an old
  `components.js` for weeks. In 0.8.0 that surfaced as the mobile nav menu
  rendering permanently expanded with an unresponsive hamburger button —
  `Undefined variable: navMenu` in the console — because the cached script
  predated the component. Both mounts now send `Cache-Control: no-cache`,
  which forces revalidation and costs only cheap 304s. Covers needed it too:
  they are overwritten in place at a stable path.

  A tripwire test now pins the service worker's precache list to a digest of
  the files it names, so changing a precached asset without bumping
  `SW_VERSION` fails the suite rather than shipping a stale cache.

- **The offline service worker no longer serves a stale stylesheet after an
  upgrade.** `app.css` is precached and served cache-first, and its cache name
  is keyed to `SW_VERSION` — which stayed `v2` across releases whose `app.css`
  differed. Anyone who had opened the offline store page kept getting the
  older stylesheet indefinitely: cache-first means the request never reaches
  the network, so neither the `Cache-Control` fix above nor a hard refresh
  could dislodge it.

  The visible result was the nav bar rendering as a hamburger menu **at every
  window width**, because the cached stylesheet predated the responsive
  breakpoint rules the current markup depends on. Bumping to `v3` renames the
  cache, so the service worker's activate step purges the old one and
  re-fetches every precached file. No action needed on upgrade.

### Changed

- **Settings → Navigation now says when a tab is hidden because its
  integration isn't set up** ([#22](https://github.com/dgahagan/shelf/issues/22)).
  A tab auto-hidden for a missing Hardcover token or vision provider still
  showed as checked, which reads as a broken setting. Those rows now carry
  *"Hidden until … is set"* and a **Configure** link straight to the relevant
  integration.

  The checkbox deliberately keeps its original meaning — "not manually
  hidden" — and stays enabled, so a preference set now survives configuring
  the integration later.

## [0.8.0] - 2026-08-19

Navigation, from [@LegendaryB](https://github.com/LegendaryB)'s
[#17](https://github.com/dgahagan/shelf/issues/17) — plus two navigation bugs
found alongside it, and a database-restore fix found while hardening the
test suite.

### Added

- **Tabs for integrations you haven't set up now hide themselves**
  ([#17](https://github.com/dgahagan/shelf/issues/17)). **Intake** disappears
  until a vision provider is configured, and **Discover** until a Hardcover
  token is saved. A tab that cannot do anything is a dead end, not a
  preference, so this needs no setting and is on for every install. Configure
  the integration and its tab returns on the next page load — no restart.

- **Choose which tabs show, in Settings → Navigation.** A checkbox per tab,
  instance-wide. **Browse** and **Settings** are deliberately not hideable —
  the page that controls visibility has to stay reachable.

  Hiding is presentation only. A hidden tab's URL still works, so bookmarks
  and shared links keep working, and roles still decide what a viewer or
  editor may reach — visibility settings never grant access, and never
  override the role rules.

  Tab *reordering*, also asked for in #17, is deliberately not here: an
  order-picker costs more than the preference is worth on a nine-item bar.
  Worth revisiting if a second person asks.

### Fixed

- **The nav bar no longer overflows the screen on phones and small windows.**
  With every tab visible the bar ran off the right edge at any width below
  about 920px, taking the whole page's horizontal scroll with it. Below
  1024px the tabs now collapse into a menu button, which closes on Escape or
  a click outside. Measured across 360–1920px: no horizontal overflow at any
  width.

- **Restoring a database backup actually restores it.** Restore replaced
  `shelf.db` with a plain file copy while the database's `-wal`/`-shm`
  sidecar files were still live, so SQLite replayed the stale write-ahead log
  over the newly restored file. The usual result was the *pre-restore* data
  coming straight back while the page reported success; the unlucky result
  was `database disk image is malformed`. Restore now copies through SQLite's
  own backup API, which takes the right locks and leaves the log consistent
  with the file it belongs to.

  The existing test could not have caught this: it looked for a marker row
  that was present in the live database whether or not the restore had done
  anything.

- **"Back to collection" goes back where you actually came from.** Opening an
  item from **Series** or from **Stats** and clicking back silently returned
  you to Browse. The link now names the page you arrived from, and keeps it
  across a hop between linked formats or a trip through the edit form.
  Following an item from Browse, a search, or a bookmark still goes to
  Browse.

## [0.7.1] - 2026-08-19

A barcode-filing fix, from [#20](https://github.com/dgahagan/shelf/issues/20).

### Fixed

- **Manually adding a barcode nothing resolves, then scanning it again, no
  longer returns a 500** ([#20](https://github.com/dgahagan/shelf/issues/20)).
  Scanning an unresolvable barcode offers a manual-add form. Scanning that
  same barcode afterwards offered the form *again* instead of reporting the
  item you had just added — and submitting it a second time returned an HTTP
  500 error page. Only discs and video games were affected; books were
  always safe.

  Underneath, a manual add stored the scanned code in the ISBN column, even
  when it was a UPC — the conversion that normalises an ISBN will happily
  zero-pad a 12-digit UPC into something ISBN-shaped. The UPC scan path
  looks for discs by their UPC, so it could never find the row it had just
  written. A UPC now goes where it belongs, which also means a later scan of
  a disc you genuinely own finally matches it instead of offering to add a
  duplicate.

  Two related repairs come with it. The same disc scanned as a 12-digit
  UPC-A and as a 13-digit EAN-13 used to produce two separate rows; both
  forms now resolve to one. And existing libraries are repaired on upgrade —
  mis-filed barcodes are moved to the right column automatically. Where a
  mis-filed row *and* a correctly-filed one already exist for the same disc,
  both are left in place for you to merge rather than one being discarded.

## [0.7.0] - 2026-08-19

Archive import stops being a leap of faith. Found while running 0.6.0's
importer against a real 665-item library.

### Added

- **Import preview — see exactly what an archive import will do before it
  does it.** Settings → Data → Portable archive is now two steps: **Preview
  import** reads the zip and reports what a merge would change without
  writing anything, and only then does an **Import N items** button appear.
  The preview names the numbers that matter — how many items are new, how
  many are already in your library, how many would be updated, plus the
  covers, series, reading-log entries and loans that ride along — and tells
  you **how** each duplicate was matched: exactly, on ISBN, or heuristically,
  on title and author.

  That last distinction is the reason this exists. Most real libraries are
  mostly ISBN-less — in the 665-item library this was built against, 74% of
  duplicate matches came from the fuzzy title/author path — so the majority
  of an import's decisions were guesses the user never saw before they were
  acted on, irreversibly. Now they're shown first.

  You can also switch parts of the import off: new items, updates to matched
  items, covers, reading log, loans, valuation history. Each is a single
  checkbox — there are deliberately no per-item checkboxes, which would mean
  665 decisions to restore one backup. Anything you leave out is reported
  back afterwards ("Reading log: 11 rows not imported"), so a deselection
  never looks like data that silently vanished.

  The plan you approve is the plan that runs. If the library changes between
  the preview and the confirm, the affected items are left alone rather than
  imported under a stale verdict, and counted as drifted in the report.

### Changed

- **Archive import no longer replaces existing cover art.** Previously,
  importing in *Update duplicates* mode overwrote the cover file of every
  matched item — so re-importing an old archive, or merging someone else's,
  silently destroyed hand-picked covers with no way to get them back. On the
  665-item library that was 630 cover files rewritten by a single import.

  An archive cover now installs only onto an item that has **no** cover.
  Replacing existing ones is an explicit opt-in — a "Replace existing covers"
  checkbox that appears only in update mode, and only when there is something
  to replace. This applies to the scriptable one-shot endpoint too:
  `POST /api/import/archive` keeps its request and response shape and gains
  an optional `replace_covers=true` form field, off by default. If you were
  relying on the old overwrite behavior, pass it.

## [0.6.0] - 2026-08-18

A portability release, from [@LegendaryB](https://github.com/LegendaryB)'s
[#16](https://github.com/dgahagan/shelf/issues/16).

### Added

- **Portable archive — export and import your whole library, covers included**
  ([#16](https://github.com/dgahagan/shelf/issues/16)). Settings → Data has a
  new **Portable archive** card. Export writes one zip — `library.json` plus
  every cover file you have — covering items, locations, tags, series (with
  synopses and completeness), reading log, borrowers, checkouts and valuation
  history. Import merges that zip back into any Shelf instance and installs
  the covers straight from the file, so a moved library never refetches a
  single image from Open Library or Amazon.

  This closes a real gap rather than adding a convenience. Shelf had two ways
  to get data out and neither did the job: CSV export is twelve columns and
  drops tags, notes, reading history and covers; a database backup is
  complete but is the *whole instance* — password hashes and encrypted API
  credentials included — and, because covers live on disk rather than in the
  `.db`, restoring one silently leaves you with a library of blank spines.
  The archive is the middle piece: your library, none of your credentials,
  and the cover art that until now no mechanism preserved at all.

  Import **merges**, it doesn't replace — a wholesale replace is what backup
  restore is for. Duplicates are matched on ISBN + media type (title + author
  for items with no ISBN) and you choose whether to skip them or let the
  archive refresh their metadata. Locations, tags, borrowers and series are
  matched by name regardless of case and never overwritten, so importing a
  friend's archive can't clobber a synopsis you wrote. Reading history and
  loans come across only for items the import actually creates, so
  re-importing the same file twice doesn't double your history.

  The archive is deliberately admin-only in both directions — it carries
  notes, borrower names and your full reading history, which CSV export does
  not. Uploaded archives are treated as hostile input regardless of who
  uploads them: entry paths are checked against an exact expected layout
  (no traversal, no absolute paths, no symlinks, no nested directories),
  sizes are enforced on the bytes actually decompressed rather than on the
  headers a zip bomb controls, and every cover is re-validated as an image
  before it lands on disk.

## [0.5.0] - 2026-08-18

Three feature requests from [@LegendaryB](https://github.com/LegendaryB)'s
second round of feedback:
[#15](https://github.com/dgahagan/shelf/issues/15),
[#18](https://github.com/dgahagan/shelf/issues/18) and
[#19](https://github.com/dgahagan/shelf/issues/19).

### Added

- **Set your own value on an item**
  ([#18](https://github.com/dgahagan/shelf/issues/18)). The item edit form has
  a **Value** field that overrides the ISBNdb estimate everywhere a value is
  shown — the Stats total, the item page, and the insurance valuation report,
  where overridden rows are marked *manual* so a reader can tell owner-declared
  figures from list prices. This matters most if you don't have an ISBNdb key:
  estimates were the only source of value in the app, so the value tile and the
  valuation report were simply empty for you. It also serves collectors whose
  signed or rare editions are worth nothing like list price. The manual value
  is stored separately from the estimate rather than replacing it, so a batch
  valuation run still refreshes the estimate underneath, and clearing your
  override falls straight back to it. CSV export carries both columns.
- **Copy fields from an existing book when adding manually**
  ([#19](https://github.com/dgahagan/shelf/issues/19)). Manual entry is where
  you land whenever metadata lookup misses — obscure, foreign, and small-press
  books — and entering a series one volume at a time meant retyping the same
  author, publisher and shelf every time. The manual-add form now has a
  **Copy from…** picker: start typing a title you already own, pick it, and the
  author, publisher, year, platform, series and location are filled in for you
  to edit before saving. The title is deliberately never copied. The form also
  gained series and location fields, so "same series, same shelf" is a single
  pick.
- **Mark a series complete, and see which ones are**
  ([#15](https://github.com/dgahagan/shelf/issues/15)). Series cards now carry
  a completeness badge, and the `⋮` menu has *Mark complete* / *Unmark
  complete*. Three signals, cheapest truth first: your manual override always
  wins, because Hardcover's series data is often sparse or wrong once novellas
  and omnibuses are involved; otherwise a stored Hardcover check result shows
  ✓ Complete or "N missing" with the date it was checked; otherwise the
  existing local gap detection stands. A series is never called complete on
  position numbers alone — owning #1–#4 of a seven-book series has no local
  gaps to find. **Check completeness** results are now saved rather than
  discarded on reload, and All / Complete / Incomplete chips filter the page.

### Changed

- **Hardcover check results are stored on the series**, so a check survives a
  reload. Marking, checking and renaming stay independent of each other: a
  rename or merge carries the completeness flag and the stored check across
  with the synopsis (on a merge the destination's own values win), and clearing
  a synopsis no longer discards them — the series record is dropped only once
  nothing is left on it.
- **`cryptography` bumped 48.0.1 → 50.0.0**, clearing three advisories
  (PYSEC-2026-3552/3553/3554) that were keeping the dependency audit red.

### Fixed

- **Upgrades no longer stall and print tracebacks while applying migrations.**
  Shelf logs each applied migration, and log records are also written to the
  database — but that write opened a second connection while the migration's
  own transaction was still open, so every migration waited out SQLite's
  five-second busy timeout and then failed with a stack trace. One migration
  made this a five-second pause; this release has five, which would have meant
  around half a minute of what looked like a failed upgrade. Migrations now log
  once their transaction has committed, so an upgrade is immediate — and the
  migration history actually reaches the Logs page instead of being dropped.

## [0.4.1] - 2026-08-18

Bugfix release for two [@LegendaryB](https://github.com/LegendaryB) reports:
[#13](https://github.com/dgahagan/shelf/issues/13) and
[#14](https://github.com/dgahagan/shelf/issues/14).

### Fixed

- **Sort preference is applied, not just displayed, in a new tab**
  ([#13](https://github.com/dgahagan/shelf/issues/13)). Browse keeps your
  filters in `sessionStorage` (per-tab) and your sort in `localStorage`
  (persistent), so opening Shelf in a fresh tab hit a fallback path that set
  the sort dropdown's value but fired its request with `htmx.trigger` — which
  is unreliable during init, because htmx wires its listeners on
  `DOMContentLoaded` and can miss a synthetic event dispatched by Alpine's
  deferred setup. The dropdown read "Title A–Z" while the rows stayed in the
  server's default newest-first order. That fallback now takes the same
  `htmx.ajax` route the filter restore already used, and carries the current
  view so a restored sort can't turn a list back into grid cards.
- **List view button no longer clipped** in the Browse view toggle
  ([#14](https://github.com/dgahagan/shelf/issues/14)). The toggle needs
  `overflow-hidden` for its rounded corners, but as a flex item it was also
  shrinking below its content width, so the right-hand button was cut off at
  every desktop width. It no longer shrinks.

## [0.4.0] - 2026-08-17

### Added

- **Rename, merge, and disband series from the Series page** — each series card
  now has a `⋮` menu. *Rename series…* moves every book in the series to a new
  name; typing the name of a series you already have merges the two, which is
  the quick fix for duplicate series records (three "Dune", three "Hyperion
  Cantos") that metadata lookup can leave behind. A merge deliberately **keeps
  each book's existing position** rather than renumbering — two books can
  legitimately land on #1, and the existing gap detection surfaces the result
  on the merged card. The series synopsis follows the rename; on a merge the
  destination's synopsis is kept if it has one, otherwise the other series'
  synopsis moves across. *Remove all books…* disbands a series behind an inline
  confirm: the books stay in your library, they just stop belonging to that
  series, and the now-unused synopsis is cleaned up.

## [0.3.0] - 2026-08-16

First release driven by community bug reports — thanks to
[@LegendaryB](https://github.com/LegendaryB) for issues
[#5](https://github.com/dgahagan/shelf/issues/5)–[#9](https://github.com/dgahagan/shelf/issues/9)
and [@emre155](https://github.com/emre155) for
[#10](https://github.com/dgahagan/shelf/pull/10).

### Added

- **Bulk-edit series** — set or clear the series on many items at once from the
  Browse bulk action bar, with autocomplete over series you already own
  ([#5](https://github.com/dgahagan/shelf/issues/5)).
- **Series synopses** — each series on the Series page can carry its own
  description, edited inline. With Hardcover configured, "Fetch synopsis"
  pulls it automatically. Metadata is stored per series and cleaned up when a
  series stops being referenced
  ([#6](https://github.com/dgahagan/shelf/issues/6)).
  Note that Hardcover populates series descriptions sparsely — most series
  there have none, in which case Shelf says so and opens the editor so you can
  write your own. Where several Hardcover records share a series name, all of
  them are checked for a description, not just the first.

### Fixed

- **Infinite scroll never loaded a second page** — in *either* view. Both
  layouts render inside an Alpine `<template x-if>`, whose content Alpine
  clones into the DOM at runtime; htmx doesn't watch for that, so the
  load-more sentinel was never wired up and scrolling past the first 60 items
  did nothing. Browse now hands newly rendered content to htmx explicitly
  ([#7](https://github.com/dgahagan/shelf/issues/7)).
- **List view turned into cover cards while scrolling** — pagination didn't
  carry the current view mode, so page 2 came back as grid cards and appended
  them into the table ([#7](https://github.com/dgahagan/shelf/issues/7)).
- **Filters were shown but not applied after leaving and returning to Browse**
  — filter state now survives a trip to another page and is re-applied on
  return, not just repainted into the controls
  ([#8](https://github.com/dgahagan/shelf/issues/8)).
- **The tag filter was silently dropped** by every filter change after the
  first search ([#8](https://github.com/dgahagan/shelf/issues/8)).
- **Search was wiped by any other filter change on narrow screens** — the
  mobile and desktop search boxes share a name, so changing another filter
  submitted both and the empty one won
  ([#8](https://github.com/dgahagan/shelf/issues/8)).
- **Middle-click and ctrl/cmd-click now open items in a new tab**, in both
  grid and list view; item titles are real links again. Based on
  [#10](https://github.com/dgahagan/shelf/pull/10) by
  [@emre155](https://github.com/emre155), reimplemented for the Alpine CSP
  build, which cannot evaluate the `window.open` call the original patch used
  ([#9](https://github.com/dgahagan/shelf/issues/9)).

## [0.2.0] - 2026-08-12

### Added

- **Photo Intake — OpenAI-compatible backend** — a third vision provider that
  targets any OpenAI Chat Completions endpoint (OpenAI, OpenRouter, or a local
  server such as vLLM / LM Studio / LocalAI) via a configurable base URL, API
  key, and model. Reuses the existing tiling and dedup pipeline.
- **Photo Intake — location picker** — pick the destination location right at
  the upload step; the last-used location is remembered for next time.

### Fixed

- **Add User was silently broken** — the Alpine CSP build cannot evaluate the
  nested-path assignment `x-model="newUser.username"` needs, so the form
  submitted empty fields no matter what was typed. Found, diagnosed, and fixed
  by @exactmike ([#2](https://github.com/dgahagan/shelf/issues/2),
  [#3](https://github.com/dgahagan/shelf/pull/3)).
- **The same silent-write bug in three more places** — Audiobookshelf library
  selection checkboxes, Hardcover import status filters, and title/author
  edits in the Photo Intake review step all silently discarded input for the
  same reason. All rebound CSP-safely.
- **User-management errors are now visible** — CSRF/auth rejections returned
  non-JSON bodies that crashed the response handling, so Add User, role
  changes, password resets, and deletes failed with no feedback at all; they
  now show the actual error ([#3](https://github.com/dgahagan/shelf/pull/3)).
- The e2e test server no longer deadlocks when uvicorn's log output fills the
  OS pipe buffer ([#3](https://github.com/dgahagan/shelf/pull/3)).

### Changed

- The Alpine CSP lint now rejects any `x-model` bound to a nested or bracketed
  path, so this bug class can't reappear.
- Docker publish hardening: the built image is secret-scanned before push, and
  a build-context `.dockerignore` keeps local data out of the context.

## [0.1.0] - 2026-07-05

First public release.

### Added

- **Scanning** — camera barcode scanning (ISBN/UPC), USB/Bluetooth scanner
  support, and 8 scan modes: Add, Wishlist, Lend, Return, Move, Inventory,
  Lookup, Quick Rate
- **Photo Intake** — bulk-add books from a photo of your shelves via a vision
  model (Anthropic API or local Ollama), with high-res tiling, ingest-cap
  preview, and per-option cost estimates
- **Metadata pipeline** — cascading lookup across Open Library, Hardcover, and
  Google Books; cover art from Open Library, Hardcover, Amazon, Google Books,
  IGDB, or manual upload
- **Title search** — Open Library (books), TMDb (movies), IGDB (video games)
- **Video games** — UPC scanning and IGDB title search with a customizable
  platform list (Atari 2600 through PS5)
- **Collection management** — locations, custom tags, reading tracking,
  wishlist, series tracking with gap detection, stats dashboard, synopsis
  backfill
- **Lending** — Lend/Return scan modes, borrower tracking, overdue badges,
  optional daily digest (ntfy or webhook)
- **Store Mode** — offline PWA: instant owned/wishlist verdicts in-store with
  zero signal; unknown scans queue on-device and sync to your wishlist later
- **Import/export** — CSV both ways; Goodreads and StoryGraph exports imported
  as-is with auto-detection
- **Integrations** — Hardcover (bidirectional reading sync), Audiobookshelf
  (library sync + physical/digital linking), ISBNdb (valuation), TMDb, IGDB
- **Valuation report** — location-grouped, print-ready insurance report
- **Sharing** — revocable public read-only wishlist/collection links
- **Multi-user** — admin / editor / viewer roles
- **Security** — strict CSP (no `unsafe-inline`/`unsafe-eval`, no CDNs), CSRF
  protection, encrypted credential storage, optional passphrase-encrypted
  backups, HTTPS out of the box, non-root container

[0.195.0]: https://github.com/dgahagan/shelf/releases/tag/v0.195.0
[0.194.0]: https://github.com/dgahagan/shelf/releases/tag/v0.194.0
[0.193.0]: https://github.com/dgahagan/shelf/releases/tag/v0.193.0
[0.192.0]: https://github.com/dgahagan/shelf/releases/tag/v0.192.0
[0.191.0]: https://github.com/dgahagan/shelf/releases/tag/v0.191.0
[0.190.0]: https://github.com/dgahagan/shelf/releases/tag/v0.190.0
[0.189.0]: https://github.com/dgahagan/shelf/releases/tag/v0.189.0
[0.188.0]: https://github.com/dgahagan/shelf/releases/tag/v0.188.0
[0.187.0]: https://github.com/dgahagan/shelf/releases/tag/v0.187.0
[0.186.0]: https://github.com/dgahagan/shelf/releases/tag/v0.186.0
[0.185.0]: https://github.com/dgahagan/shelf/releases/tag/v0.185.0
[0.184.0]: https://github.com/dgahagan/shelf/releases/tag/v0.184.0
[0.183.0]: https://github.com/dgahagan/shelf/releases/tag/v0.183.0
[0.182.0]: https://github.com/dgahagan/shelf/releases/tag/v0.182.0
[0.181.1]: https://github.com/dgahagan/shelf/releases/tag/v0.181.1
[0.181.0]: https://github.com/dgahagan/shelf/releases/tag/v0.181.0
[0.180.0]: https://github.com/dgahagan/shelf/releases/tag/v0.180.0
[0.179.0]: https://github.com/dgahagan/shelf/releases/tag/v0.179.0
[0.178.0]: https://github.com/dgahagan/shelf/releases/tag/v0.178.0
[0.177.0]: https://github.com/dgahagan/shelf/releases/tag/v0.177.0
[0.176.0]: https://github.com/dgahagan/shelf/releases/tag/v0.176.0
[0.175.0]: https://github.com/dgahagan/shelf/releases/tag/v0.175.0
[0.174.0]: https://github.com/dgahagan/shelf/releases/tag/v0.174.0
[0.173.0]: https://github.com/dgahagan/shelf/releases/tag/v0.173.0
[0.172.0]: https://github.com/dgahagan/shelf/releases/tag/v0.172.0
[0.171.0]: https://github.com/dgahagan/shelf/releases/tag/v0.171.0
[0.170.0]: https://github.com/dgahagan/shelf/releases/tag/v0.170.0
[0.169.0]: https://github.com/dgahagan/shelf/releases/tag/v0.169.0
[0.168.0]: https://github.com/dgahagan/shelf/releases/tag/v0.168.0
[0.167.0]: https://github.com/dgahagan/shelf/releases/tag/v0.167.0
[0.166.0]: https://github.com/dgahagan/shelf/releases/tag/v0.166.0
[0.165.1]: https://github.com/dgahagan/shelf/releases/tag/v0.165.1
[0.165.0]: https://github.com/dgahagan/shelf/releases/tag/v0.165.0
[0.164.3]: https://github.com/dgahagan/shelf/releases/tag/v0.164.3
[0.164.2]: https://github.com/dgahagan/shelf/releases/tag/v0.164.2
[0.164.1]: https://github.com/dgahagan/shelf/releases/tag/v0.164.1
[0.164.0]: https://github.com/dgahagan/shelf/releases/tag/v0.164.0
[0.163.1]: https://github.com/dgahagan/shelf/releases/tag/v0.163.1
[0.163.0]: https://github.com/dgahagan/shelf/releases/tag/v0.163.0
[0.162.3]: https://github.com/dgahagan/shelf/releases/tag/v0.162.3
[0.162.2]: https://github.com/dgahagan/shelf/releases/tag/v0.162.2
[0.162.1]: https://github.com/dgahagan/shelf/releases/tag/v0.162.1
[0.162.0]: https://github.com/dgahagan/shelf/releases/tag/v0.162.0
[0.161.5]: https://github.com/dgahagan/shelf/releases/tag/v0.161.5
[0.161.4]: https://github.com/dgahagan/shelf/releases/tag/v0.161.4
[0.161.3]: https://github.com/dgahagan/shelf/releases/tag/v0.161.3
[0.161.2]: https://github.com/dgahagan/shelf/releases/tag/v0.161.2
[0.161.1]: https://github.com/dgahagan/shelf/releases/tag/v0.161.1
[0.161.0]: https://github.com/dgahagan/shelf/releases/tag/v0.161.0
[0.160.3]: https://github.com/dgahagan/shelf/releases/tag/v0.160.3
[0.160.2]: https://github.com/dgahagan/shelf/releases/tag/v0.160.2
[0.160.1]: https://github.com/dgahagan/shelf/releases/tag/v0.160.1
[0.160.0]: https://github.com/dgahagan/shelf/releases/tag/v0.160.0
[0.159.0]: https://github.com/dgahagan/shelf/releases/tag/v0.159.0
[0.158.0]: https://github.com/dgahagan/shelf/releases/tag/v0.158.0
[0.157.0]: https://github.com/dgahagan/shelf/releases/tag/v0.157.0
[0.156.0]: https://github.com/dgahagan/shelf/releases/tag/v0.156.0
[0.155.3]: https://github.com/dgahagan/shelf/releases/tag/v0.155.3
[0.155.2]: https://github.com/dgahagan/shelf/releases/tag/v0.155.2
[0.155.1]: https://github.com/dgahagan/shelf/releases/tag/v0.155.1
[0.155.0]: https://github.com/dgahagan/shelf/releases/tag/v0.155.0
[0.154.2]: https://github.com/dgahagan/shelf/releases/tag/v0.154.2
[0.154.1]: https://github.com/dgahagan/shelf/releases/tag/v0.154.1
[0.154.0]: https://github.com/dgahagan/shelf/releases/tag/v0.154.0
[0.153.0]: https://github.com/dgahagan/shelf/releases/tag/v0.153.0
[0.152.2]: https://github.com/dgahagan/shelf/releases/tag/v0.152.2
[0.152.1]: https://github.com/dgahagan/shelf/releases/tag/v0.152.1
[0.152.0]: https://github.com/dgahagan/shelf/releases/tag/v0.152.0
[0.151.1]: https://github.com/dgahagan/shelf/releases/tag/v0.151.1
[0.151.0]: https://github.com/dgahagan/shelf/releases/tag/v0.151.0
[0.150.1]: https://github.com/dgahagan/shelf/releases/tag/v0.150.1
[0.150.0]: https://github.com/dgahagan/shelf/releases/tag/v0.150.0
[0.149.3]: https://github.com/dgahagan/shelf/releases/tag/v0.149.3
[0.149.2]: https://github.com/dgahagan/shelf/releases/tag/v0.149.2
[0.149.1]: https://github.com/dgahagan/shelf/releases/tag/v0.149.1
[0.149.0]: https://github.com/dgahagan/shelf/releases/tag/v0.149.0
[0.148.2]: https://github.com/dgahagan/shelf/releases/tag/v0.148.2
[0.148.1]: https://github.com/dgahagan/shelf/releases/tag/v0.148.1
[0.148.0]: https://github.com/dgahagan/shelf/releases/tag/v0.148.0
[0.147.0]: https://github.com/dgahagan/shelf/releases/tag/v0.147.0
[0.146.1]: https://github.com/dgahagan/shelf/releases/tag/v0.146.1
[0.146.0]: https://github.com/dgahagan/shelf/releases/tag/v0.146.0
[0.145.1]: https://github.com/dgahagan/shelf/releases/tag/v0.145.1
[0.145.0]: https://github.com/dgahagan/shelf/releases/tag/v0.145.0
[0.144.0]: https://github.com/dgahagan/shelf/releases/tag/v0.144.0
[0.143.0]: https://github.com/dgahagan/shelf/releases/tag/v0.143.0
[0.142.0]: https://github.com/dgahagan/shelf/releases/tag/v0.142.0
[0.141.0]: https://github.com/dgahagan/shelf/releases/tag/v0.141.0
[0.140.0]: https://github.com/dgahagan/shelf/releases/tag/v0.140.0
[0.139.1]: https://github.com/dgahagan/shelf/releases/tag/v0.139.1
[0.139.0]: https://github.com/dgahagan/shelf/releases/tag/v0.139.0
[0.138.0]: https://github.com/dgahagan/shelf/releases/tag/v0.138.0
[0.137.0]: https://github.com/dgahagan/shelf/releases/tag/v0.137.0
[0.136.0]: https://github.com/dgahagan/shelf/releases/tag/v0.136.0
[0.135.0]: https://github.com/dgahagan/shelf/releases/tag/v0.135.0
[0.134.0]: https://github.com/dgahagan/shelf/releases/tag/v0.134.0
[0.133.0]: https://github.com/dgahagan/shelf/releases/tag/v0.133.0
[0.132.0]: https://github.com/dgahagan/shelf/releases/tag/v0.132.0
[0.131.3]: https://github.com/dgahagan/shelf/releases/tag/v0.131.3
[0.131.2]: https://github.com/dgahagan/shelf/releases/tag/v0.131.2
[0.131.1]: https://github.com/dgahagan/shelf/releases/tag/v0.131.1
[0.131.0]: https://github.com/dgahagan/shelf/releases/tag/v0.131.0
[0.130.0]: https://github.com/dgahagan/shelf/releases/tag/v0.130.0
[0.129.0]: https://github.com/dgahagan/shelf/releases/tag/v0.129.0
[0.128.6]: https://github.com/dgahagan/shelf/releases/tag/v0.128.6
[0.128.5]: https://github.com/dgahagan/shelf/releases/tag/v0.128.5
[0.128.4]: https://github.com/dgahagan/shelf/releases/tag/v0.128.4
[0.128.3]: https://github.com/dgahagan/shelf/releases/tag/v0.128.3
[0.128.2]: https://github.com/dgahagan/shelf/releases/tag/v0.128.2
[0.128.1]: https://github.com/dgahagan/shelf/releases/tag/v0.128.1
[0.128.0]: https://github.com/dgahagan/shelf/releases/tag/v0.128.0
[0.127.4]: https://github.com/dgahagan/shelf/releases/tag/v0.127.4
[0.127.3]: https://github.com/dgahagan/shelf/releases/tag/v0.127.3
[0.127.2]: https://github.com/dgahagan/shelf/releases/tag/v0.127.2
[0.127.1]: https://github.com/dgahagan/shelf/releases/tag/v0.127.1
[0.127.0]: https://github.com/dgahagan/shelf/releases/tag/v0.127.0
[0.126.0]: https://github.com/dgahagan/shelf/releases/tag/v0.126.0
[0.125.0]: https://github.com/dgahagan/shelf/releases/tag/v0.125.0
[0.124.0]: https://github.com/dgahagan/shelf/releases/tag/v0.124.0
[0.123.0]: https://github.com/dgahagan/shelf/releases/tag/v0.123.0
[0.122.1]: https://github.com/dgahagan/shelf/releases/tag/v0.122.1
[0.122.0]: https://github.com/dgahagan/shelf/releases/tag/v0.122.0
[0.121.0]: https://github.com/dgahagan/shelf/releases/tag/v0.121.0
[0.120.1]: https://github.com/dgahagan/shelf/releases/tag/v0.120.1
[0.120.0]: https://github.com/dgahagan/shelf/releases/tag/v0.120.0
[0.119.0]: https://github.com/dgahagan/shelf/releases/tag/v0.119.0
[0.118.0]: https://github.com/dgahagan/shelf/releases/tag/v0.118.0
[0.117.0]: https://github.com/dgahagan/shelf/releases/tag/v0.117.0
[0.116.1]: https://github.com/dgahagan/shelf/releases/tag/v0.116.1
[0.116.0]: https://github.com/dgahagan/shelf/releases/tag/v0.116.0
[0.115.2]: https://github.com/dgahagan/shelf/releases/tag/v0.115.2
[0.115.1]: https://github.com/dgahagan/shelf/releases/tag/v0.115.1
[0.115.0]: https://github.com/dgahagan/shelf/releases/tag/v0.115.0
[0.114.0]: https://github.com/dgahagan/shelf/releases/tag/v0.114.0
[0.113.1]: https://github.com/dgahagan/shelf/releases/tag/v0.113.1
[0.113.0]: https://github.com/dgahagan/shelf/releases/tag/v0.113.0
[0.112.0]: https://github.com/dgahagan/shelf/releases/tag/v0.112.0
[0.111.0]: https://github.com/dgahagan/shelf/releases/tag/v0.111.0
[0.110.0]: https://github.com/dgahagan/shelf/releases/tag/v0.110.0
[0.109.0]: https://github.com/dgahagan/shelf/releases/tag/v0.109.0
[0.108.0]: https://github.com/dgahagan/shelf/releases/tag/v0.108.0
[0.107.0]: https://github.com/dgahagan/shelf/releases/tag/v0.107.0
[0.106.0]: https://github.com/dgahagan/shelf/releases/tag/v0.106.0
[0.105.0]: https://github.com/dgahagan/shelf/releases/tag/v0.105.0
[0.104.0]: https://github.com/dgahagan/shelf/releases/tag/v0.104.0
[0.103.0]: https://github.com/dgahagan/shelf/releases/tag/v0.103.0
[0.102.0]: https://github.com/dgahagan/shelf/releases/tag/v0.102.0
[0.101.0]: https://github.com/dgahagan/shelf/releases/tag/v0.101.0
[0.100.0]: https://github.com/dgahagan/shelf/releases/tag/v0.100.0
[0.99.0]: https://github.com/dgahagan/shelf/releases/tag/v0.99.0
[0.98.0]: https://github.com/dgahagan/shelf/releases/tag/v0.98.0
[0.97.0]: https://github.com/dgahagan/shelf/releases/tag/v0.97.0
[0.96.0]: https://github.com/dgahagan/shelf/releases/tag/v0.96.0
[0.95.0]: https://github.com/dgahagan/shelf/releases/tag/v0.95.0
[0.94.0]: https://github.com/dgahagan/shelf/releases/tag/v0.94.0
[0.93.0]: https://github.com/dgahagan/shelf/releases/tag/v0.93.0
[0.92.0]: https://github.com/dgahagan/shelf/releases/tag/v0.92.0
[0.91.0]: https://github.com/dgahagan/shelf/releases/tag/v0.91.0
[0.90.0]: https://github.com/dgahagan/shelf/releases/tag/v0.90.0
[0.89.0]: https://github.com/dgahagan/shelf/releases/tag/v0.89.0
[0.88.0]: https://github.com/dgahagan/shelf/releases/tag/v0.88.0
[0.87.0]: https://github.com/dgahagan/shelf/releases/tag/v0.87.0
[0.86.1]: https://github.com/dgahagan/shelf/releases/tag/v0.86.1
[0.86.0]: https://github.com/dgahagan/shelf/releases/tag/v0.86.0
[0.85.0]: https://github.com/dgahagan/shelf/releases/tag/v0.85.0
[0.84.1]: https://github.com/dgahagan/shelf/releases/tag/v0.84.1
[0.84.0]: https://github.com/dgahagan/shelf/releases/tag/v0.84.0
[0.83.0]: https://github.com/dgahagan/shelf/releases/tag/v0.83.0
[0.82.3]: https://github.com/dgahagan/shelf/releases/tag/v0.82.3
[0.82.2]: https://github.com/dgahagan/shelf/releases/tag/v0.82.2
[0.82.1]: https://github.com/dgahagan/shelf/releases/tag/v0.82.1
[0.82.0]: https://github.com/dgahagan/shelf/releases/tag/v0.82.0
[0.81.1]: https://github.com/dgahagan/shelf/releases/tag/v0.81.1
[0.81.0]: https://github.com/dgahagan/shelf/releases/tag/v0.81.0
[0.80.0]: https://github.com/dgahagan/shelf/releases/tag/v0.80.0
[0.79.1]: https://github.com/dgahagan/shelf/releases/tag/v0.79.1
[0.79.0]: https://github.com/dgahagan/shelf/releases/tag/v0.79.0
[0.78.3]: https://github.com/dgahagan/shelf/releases/tag/v0.78.3
[0.78.2]: https://github.com/dgahagan/shelf/releases/tag/v0.78.2
[0.78.1]: https://github.com/dgahagan/shelf/releases/tag/v0.78.1
[0.78.0]: https://github.com/dgahagan/shelf/releases/tag/v0.78.0
[0.77.0]: https://github.com/dgahagan/shelf/releases/tag/v0.77.0
[0.76.0]: https://github.com/dgahagan/shelf/releases/tag/v0.76.0
[0.75.0]: https://github.com/dgahagan/shelf/releases/tag/v0.75.0
[0.74.1]: https://github.com/dgahagan/shelf/releases/tag/v0.74.1
[0.74.0]: https://github.com/dgahagan/shelf/releases/tag/v0.74.0
[0.73.0]: https://github.com/dgahagan/shelf/releases/tag/v0.73.0
[0.72.0]: https://github.com/dgahagan/shelf/releases/tag/v0.72.0
[0.71.0]: https://github.com/dgahagan/shelf/releases/tag/v0.71.0
[0.70.0]: https://github.com/dgahagan/shelf/releases/tag/v0.70.0
[0.69.0]: https://github.com/dgahagan/shelf/releases/tag/v0.69.0
[0.68.0]: https://github.com/dgahagan/shelf/releases/tag/v0.68.0
[0.67.0]: https://github.com/dgahagan/shelf/releases/tag/v0.67.0
[0.66.0]: https://github.com/dgahagan/shelf/releases/tag/v0.66.0
[0.65.0]: https://github.com/dgahagan/shelf/releases/tag/v0.65.0
[0.64.0]: https://github.com/dgahagan/shelf/releases/tag/v0.64.0
[0.63.0]: https://github.com/dgahagan/shelf/releases/tag/v0.63.0
[0.62.1]: https://github.com/dgahagan/shelf/releases/tag/v0.62.1
[0.62.0]: https://github.com/dgahagan/shelf/releases/tag/v0.62.0
[0.61.1]: https://github.com/dgahagan/shelf/releases/tag/v0.61.1
[0.61.0]: https://github.com/dgahagan/shelf/releases/tag/v0.61.0
[0.60.0]: https://github.com/dgahagan/shelf/releases/tag/v0.60.0
[0.59.0]: https://github.com/dgahagan/shelf/releases/tag/v0.59.0
[0.58.0]: https://github.com/dgahagan/shelf/releases/tag/v0.58.0
[0.57.0]: https://github.com/dgahagan/shelf/releases/tag/v0.57.0
[0.56.0]: https://github.com/dgahagan/shelf/releases/tag/v0.56.0
[0.55.0]: https://github.com/dgahagan/shelf/releases/tag/v0.55.0
[0.54.0]: https://github.com/dgahagan/shelf/releases/tag/v0.54.0
[0.53.0]: https://github.com/dgahagan/shelf/releases/tag/v0.53.0
[0.52.0]: https://github.com/dgahagan/shelf/releases/tag/v0.52.0
[0.51.1]: https://github.com/dgahagan/shelf/releases/tag/v0.51.1
[0.51.0]: https://github.com/dgahagan/shelf/releases/tag/v0.51.0
[0.50.1]: https://github.com/dgahagan/shelf/releases/tag/v0.50.1
[0.50.0]: https://github.com/dgahagan/shelf/releases/tag/v0.50.0
[0.49.0]: https://github.com/dgahagan/shelf/releases/tag/v0.49.0
[0.48.0]: https://github.com/dgahagan/shelf/releases/tag/v0.48.0
[0.47.0]: https://github.com/dgahagan/shelf/releases/tag/v0.47.0
[0.46.0]: https://github.com/dgahagan/shelf/releases/tag/v0.46.0
[0.45.1]: https://github.com/dgahagan/shelf/releases/tag/v0.45.1
[0.45.0]: https://github.com/dgahagan/shelf/releases/tag/v0.45.0
[0.44.0]: https://github.com/dgahagan/shelf/releases/tag/v0.44.0
[0.43.0]: https://github.com/dgahagan/shelf/releases/tag/v0.43.0
[0.42.5]: https://github.com/dgahagan/shelf/releases/tag/v0.42.5
[0.42.4]: https://github.com/dgahagan/shelf/releases/tag/v0.42.4
[0.42.3]: https://github.com/dgahagan/shelf/releases/tag/v0.42.3
[0.42.2]: https://github.com/dgahagan/shelf/releases/tag/v0.42.2
[0.42.1]: https://github.com/dgahagan/shelf/releases/tag/v0.42.1
[0.42.0]: https://github.com/dgahagan/shelf/releases/tag/v0.42.0
[0.41.1]: https://github.com/dgahagan/shelf/releases/tag/v0.41.1
[0.41.0]: https://github.com/dgahagan/shelf/releases/tag/v0.41.0
[0.40.1]: https://github.com/dgahagan/shelf/releases/tag/v0.40.1
[0.40.0]: https://github.com/dgahagan/shelf/releases/tag/v0.40.0
[0.39.0]: https://github.com/dgahagan/shelf/releases/tag/v0.39.0
[0.38.0]: https://github.com/dgahagan/shelf/releases/tag/v0.38.0
[0.37.2]: https://github.com/dgahagan/shelf/releases/tag/v0.37.2
[0.37.1]: https://github.com/dgahagan/shelf/releases/tag/v0.37.1
[0.37.0]: https://github.com/dgahagan/shelf/releases/tag/v0.37.0
[0.36.0]: https://github.com/dgahagan/shelf/releases/tag/v0.36.0
[0.35.0]: https://github.com/dgahagan/shelf/releases/tag/v0.35.0
[0.34.0]: https://github.com/dgahagan/shelf/releases/tag/v0.34.0
[0.33.1]: https://github.com/dgahagan/shelf/releases/tag/v0.33.1
[0.33.0]: https://github.com/dgahagan/shelf/releases/tag/v0.33.0
[0.32.0]: https://github.com/dgahagan/shelf/releases/tag/v0.32.0
[0.31.0]: https://github.com/dgahagan/shelf/releases/tag/v0.31.0
[0.30.0]: https://github.com/dgahagan/shelf/releases/tag/v0.30.0
[0.29.0]: https://github.com/dgahagan/shelf/releases/tag/v0.29.0
[0.28.0]: https://github.com/dgahagan/shelf/releases/tag/v0.28.0
[0.27.2]: https://github.com/dgahagan/shelf/releases/tag/v0.27.2
[0.27.1]: https://github.com/dgahagan/shelf/releases/tag/v0.27.1
[0.27.0]: https://github.com/dgahagan/shelf/releases/tag/v0.27.0
[0.26.1]: https://github.com/dgahagan/shelf/releases/tag/v0.26.1
[0.26.0]: https://github.com/dgahagan/shelf/releases/tag/v0.26.0
[0.25.1]: https://github.com/dgahagan/shelf/releases/tag/v0.25.1
[0.25.0]: https://github.com/dgahagan/shelf/releases/tag/v0.25.0
[0.24.0]: https://github.com/dgahagan/shelf/releases/tag/v0.24.0
[0.23.0]: https://github.com/dgahagan/shelf/releases/tag/v0.23.0
[0.22.3]: https://github.com/dgahagan/shelf/releases/tag/v0.22.3
[0.22.2]: https://github.com/dgahagan/shelf/releases/tag/v0.22.2
[0.22.1]: https://github.com/dgahagan/shelf/releases/tag/v0.22.1
[0.22.0]: https://github.com/dgahagan/shelf/releases/tag/v0.22.0
[0.21.1]: https://github.com/dgahagan/shelf/releases/tag/v0.21.1
[0.21.0]: https://github.com/dgahagan/shelf/releases/tag/v0.21.0
[0.20.0]: https://github.com/dgahagan/shelf/releases/tag/v0.20.0
[0.19.0]: https://github.com/dgahagan/shelf/releases/tag/v0.19.0
[0.18.0]: https://github.com/dgahagan/shelf/releases/tag/v0.18.0
[0.17.7]: https://github.com/dgahagan/shelf/releases/tag/v0.17.7
[0.17.6]: https://github.com/dgahagan/shelf/releases/tag/v0.17.6
[0.17.5]: https://github.com/dgahagan/shelf/releases/tag/v0.17.5
[0.17.4]: https://github.com/dgahagan/shelf/releases/tag/v0.17.4
[0.17.3]: https://github.com/dgahagan/shelf/releases/tag/v0.17.3
[0.17.2]: https://github.com/dgahagan/shelf/releases/tag/v0.17.2
[0.17.1]: https://github.com/dgahagan/shelf/releases/tag/v0.17.1
[0.17.0]: https://github.com/dgahagan/shelf/releases/tag/v0.17.0
[0.16.3]: https://github.com/dgahagan/shelf/releases/tag/v0.16.3
[0.16.2]: https://github.com/dgahagan/shelf/releases/tag/v0.16.2
[0.16.1]: https://github.com/dgahagan/shelf/releases/tag/v0.16.1
[0.16.0]: https://github.com/dgahagan/shelf/releases/tag/v0.16.0
[0.15.0]: https://github.com/dgahagan/shelf/releases/tag/v0.15.0
[0.14.0]: https://github.com/dgahagan/shelf/releases/tag/v0.14.0
[0.13.0]: https://github.com/dgahagan/shelf/releases/tag/v0.13.0
[0.12.0]: https://github.com/dgahagan/shelf/releases/tag/v0.12.0
[0.11.1]: https://github.com/dgahagan/shelf/releases/tag/v0.11.1
[0.11.0]: https://github.com/dgahagan/shelf/releases/tag/v0.11.0
[0.10.1]: https://github.com/dgahagan/shelf/releases/tag/v0.10.1
[0.10.0]: https://github.com/dgahagan/shelf/releases/tag/v0.10.0
[0.9.0]: https://github.com/dgahagan/shelf/releases/tag/v0.9.0
[0.8.1]: https://github.com/dgahagan/shelf/releases/tag/v0.8.1
[0.8.0]: https://github.com/dgahagan/shelf/releases/tag/v0.8.0
[0.7.1]: https://github.com/dgahagan/shelf/releases/tag/v0.7.1
[0.7.0]: https://github.com/dgahagan/shelf/releases/tag/v0.7.0
[0.6.0]: https://github.com/dgahagan/shelf/releases/tag/v0.6.0
[0.5.0]: https://github.com/dgahagan/shelf/releases/tag/v0.5.0
[0.4.1]: https://github.com/dgahagan/shelf/releases/tag/v0.4.1
[0.4.0]: https://github.com/dgahagan/shelf/releases/tag/v0.4.0
[0.3.0]: https://github.com/dgahagan/shelf/releases/tag/v0.3.0
[0.2.0]: https://github.com/dgahagan/shelf/releases/tag/v0.2.0
[0.1.0]: https://github.com/dgahagan/shelf/releases/tag/v0.1.0

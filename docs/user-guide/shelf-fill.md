# Shelf Fill

Shelf Fill is a rapid filing workflow for physical media. Open **Shelf Fill** (under **Tools** in the nav, or a tab of its own when it is the only tool available), choose the precise room/bookcase/shelf once, then scan items while you place them there.

Start a [session](#sessions) to keep a record of what you filed, put a hard scan aside to decide later, and stop and come back to it — on this device or another.

You can also start from the [page of a location](locations.md#the-page-of-a-location). Its **Shelf Fill** button opens this page with that location chosen, in place of the one you used last. The device remembers it like any other choice.

## The workflow

Pick the shelf, then scan. Each scan takes **the next position on that shelf** — the first item is 1, the next 2, and so on, in the order you scan them. The position belongs to the shelf, so when you finish one and pick another, the new shelf starts again at 1:

```
Study / Bookcase 1 / Shelf 1     Study / Bookcase 2 / Shelf 2
  #1  Dune                        #1  The Hobbit
  #2  Dune Messiah                #2  The Silmarillion
  #3  Children of Dune
```

In a session, a scan you put aside and decide later is the exception: it goes back into its place in that order, not to the end (see [Where a decided scan goes on the shelf](#where-a-decided-scan-goes-on-the-shelf)).

A scan that failed and that you [send again](scanning.md#scans-that-were-not-sent) is filed when it is sent again, so it takes the next position at that moment, after anything you scanned in between. Put it in its place on the shelf's **Arrange** page.

A scan plays a [sound](scanning.md#sounds) for its result. An item filed without its position plays the two notes, so you look at the card. That includes one filed through **Save anyway** or a board-game pick: both file the item onto the shelf with no position.

The card for each scanned item shows its position, and the panel under the location picker says how many items are already on the shelf and which position the next scan will take. Both update as you go.

Nothing is locked in: any shelf can be reordered later on its **Arrange** page, by dragging, with the **Move up** and **Move down** buttons, or by sorting on title, creator, series, release or issue. There is a link to it beside the shelf summary.

## What each scan does

- An edition already in your catalogue is moved immediately, with no metadata lookup.
- One ISBN can name more than one record, such as a printed book and its ebook. A scan places the printed edition. If only the ebook or audiobook is catalogued, Shelf looks up the printed edition and adds it. It does not change the digital record. To place the digital record instead, choose **eBook** or **Audiobook** as the media type. On **Auto**, an audiobook is still placed when it is not linked to Audiobookshelf or already has a copy.
- A copy's own barcode moves that exact copy, not the primary one. This is how two copies of the same book end up on different shelves. You set that barcode on the item page — open a copy's **Edit** panel and fill in **Copy barcode** (see [Items](items.md)). A copy with no barcode of its own is still reached by the item's ISBN or UPC. That moves only the primary copy, and the card says how many other copies stayed where they are.
- A wishlisted item becomes owned when it is physically shelved.
- Unknown item barcodes, and ISBNs whose printed edition is not catalogued, reuse Shelf's normal Add scanner and metadata providers, then land on the shelf.
- Filing an item and giving it its position are two separate steps. Rarely, the second one fails: for example, the shelf was deleted in another tab while you scanned. A **placement incomplete** badge explains why a filed item has no position. Choose a shelf and scan the item again to finish placing it. For a [book with a shop barcode](#a-book-with-a-shop-barcode), check the filing message below first.
- A scan that cannot be resolved without you stops here rather than guessing, and stays on this page. A [legacy price-point book barcode](scanning.md#legacy-price-point-book-barcodes) read without its five-digit supplement asks for those digits; once you answer, the book is filed onto the shelf and takes its position like any other scan. A disc whose title could be more than one film, TV series or season lists the candidates the same way the Scan tab does (see [Scanning](scanning.md)); the one you pick is filed onto the shelf and takes its position. Shelf Fill has no add-by-hand panel, so where the Scan tab offers one these cards offer the printed ISBN instead.
- Hierarchical locations are stored directly on the first-class physical-copy record; the catalogue item's location remains the compatibility projection for its primary copy.
- A typed code is sent with Enter or the **Scan** button beside the barcode field. On a phone, use the button. The field clears as soon as you send a code, so you can scan the next item without waiting for the result. With a hardware scanner you do not have to click into the field after you press a button or choose a shelf with the mouse (see [Input methods](scanning.md#input-methods) for the exceptions). Scans go out one at a time, in order, each onto the shelf that was chosen when you scanned it. A code that got no answer is listed under the field, with **Send again** and **Discard** (see [Scans that were not sent](scanning.md#scans-that-were-not-sent)).
- The selected location, media type and game platform stay on the device between scans. Opening a [session](#sessions) replaces them, and the default tags, with the session's own.
- **Default tags** on the Shelf Fill card tag every item a scan *adds* — an unknown barcode Shelf catalogues, or one it brings back from Trash. An item that was already in your library, or a wishlisted one that becomes owned, is moved but not tagged. It works as the Scan tab's field does (see [Default tags](scanning.md#default-tags)): `;` between several, new names created on first use, suggestions for the selected media type. It is kept on the device separately from the Scan tab's, so each can hold its own list.

### A book with a shop barcode

Choose **Book** before scanning. If UPC Item DB has no match, press [**Find by title or ISBN**](scanning.md#a-book-with-a-shop-barcode) on the **Not found** card. For a rate limit (429, **not found**) or server error (503, **try again**), press **I understand the barcode lookup failed. Enable book search** first, then **Find by title or ISBN**. Other server errors still allow manual entry and **Save anyway**, without book search. If Shelf cannot reach the barcode service, the card offers neither search nor filing.

Check the edition, then press **Review changes** and **Confirm and save**. The same [exception for a digital edition](scanning.md#a-book-with-a-shop-barcode) applies as in Add. If the notes change before you confirm, check the library, then scan and review again. A shop barcode in use or a reservation on either number always stops the add. With or without a session, the new book keeps the scan's tags and shelf. Shelf saves its position separately.

Check the message even if there is no **placement incomplete** badge:

- **Filed, but Shelf Fill could not finish shelving it in order** means placement failed. The book is in the library.
- **Filed. Check the library for the shelf position.** means the position may already be saved. Check **Arrange** before scanning again.

If the two hours from the scan are up at **Review changes**, copy any text shown before you close the dialog, leave the page or switch apps or tabs. A session saves no draft.

In a session, **Cancel** returns you to the original card. For a new scan you can choose **Decide later**. For a book already put aside, **Look up again** repeats the scan, not your edits. You cannot put the same entry aside twice. Confirming resolves it.

If the confirmation gets no reply, check the library. In a session, reload it before checking **Filed this session**. **Send again** retries a scan, not a confirmation. Scanning afresh can move a book you have already filed. If it still needs a position, use **Arrange**.

## Sessions

A session is a named run of scans onto shelves. It keeps what you filed and the scans you put aside, so you can stop and pick it up later. Shelf Fill works as before without one; under **Filed this session** you then see only the cards from this visit to the page, and they are gone when you reload it.

### Starting and resuming

Below the scan form, **Start a session** asks for a name and a shelf. The name starts as the shelf and today's date. Press **Start session** and the page reloads with the session open: its name, **Finish**, and a **⋯** menu for renaming and deleting it sit above the shelf picker.

The open session is in the page's address (`/shelf-fill?session=…`), so a reload, Back or a bookmark brings you back to it. A session belongs to the library, not to one device or person: anyone who can use Shelf Fill in this library can open it from the **Sessions** list on any device, and scan into it alongside you.

A session resumes as its last scan left it. Each scan stores its shelf, media type, game platform and default tags on the session, and opening the session puts them back, in place of what this device last used. If that shelf has been deleted since, the session says so and nothing is filed until you choose another.

While no session is open on the page, the **Sessions** list under the start form shows the open sessions first, then the rest, newest first. Each row has its name, shelf, whether it is open or finished, how many scans are left to decide, and who started it. Rename, finish, reopen or delete a session from there.

### What a session records

Every scan that files an item while the session is open is recorded, together with the shelf it went to and who scanned it. That includes an item picked from a film, music or board-game list, one filed through **Save anyway**, and one filed without its position. A barcode new to your catalogue, or a wishlisted item that becomes owned, counts as **added**; an item already in your library counts as **moved**.

If a scan gets no answer (the connection drops, or Shelf says **Scan failed** or that you are signed out) and you choose **Send again**, or scan the same code again for the same shelf, Shelf recognises it and does not file it twice. After you reload the page, Shelf no longer recognises it: sending it again counts as a new scan, and is recorded in the session that is open then, if there is one.

If someone else signed in, or the library was switched, in another tab, the page files nothing and says **This page is open for another person or library. Nothing was saved.** See [Scans that were not sent](scanning.md#scans-that-were-not-sent).

With a session open, **Filed this session** comes from the server, so everyone in the session sees the same thing:

- the counts: added, moved, and to decide;
- a warning such as **3 have no position on the shelf**. It is worked out from the items as they are now, so it goes away once someone gives them positions on the shelf's Arrange page;
- the scans left to decide, then what was filed, newest first, 50 at a time;
- links to **Arrange this shelf** and to **Items with no location** in Browse.

An item filed in the session that has since gone to Trash shows as **Item not available**.

### Decide later

Some cards stop and ask you rather than guess: which older book a legacy barcode means, its five-digit supplement, which film, TV series or season a disc is, which pressing of an album, which board game, or a barcode that was not found. While a session is open, each of these cards also offers **Decide later**. It puts the scan aside: nothing is filed, and the card becomes one line, **Put aside**. The session keeps the barcode with the card's own shelf, media type, platform and tags, even if you have chosen another shelf since that card appeared.

The scans to decide are listed first under **Filed this session**, each with two buttons:

- **Look up again** sends the barcode through again, with its own shelf, type, platform and tags. The card comes back, and what you pick or confirm is filed and counts as added or moved. This card does not offer **Decide later** again: the barcode is already put aside. As soon as you press the button, you can scan the next item without clicking first. While the camera is open, and after a camera scan, Shelf does not put the cursor in the barcode field, so that a phone's keyboard stays closed; a hardware scanner works then too. If the card asks for an older book's five digits and the barcode field is still empty, the card's own field takes over.
- **Remove** drops the barcode, for a misread one. Only a scan still to decide can be removed.

If two people decide the same scan, the second gets **Already decided** and nothing is filed twice.

### Where a decided scan goes on the shelf

A scan you decide later is placed where it would have gone. It goes straight after the item that was filed just before it in the session, on the same shelf, by the person who put it aside, and the items behind it each move up one. Two scans put aside in a row come back in the right order, whichever you decide first.

Only that one item counts. If it has left the shelf, gone to Trash, or has no position, the decided scan goes to the end of the shelf instead, and the card says **Placed at the end of the shelf**. It also goes to the end when nothing was filed before it.

**Save anyway** and a board-game pick are the exception: as on any Shelf Fill scan, they file the item onto the shelf without a position, and it counts in the no-position warning.

### Finishing, reopening and deleting

**Finish** ends the session. On the session's own bar, if scans are left to decide, it says how many and asks first. The page reloads with the session marked finished, and scans are no longer recorded into it. A scan sent to it afterwards, from another tab or device still showing it, is refused: the card says **This session is finished, so nothing was filed.**, with **Reopen** and **Go on without a session**. What was filed stays filed.

A finished session can be reopened from the **Sessions** list, and scans then record into it again. Reopen it to decide the scans it still holds.

**Delete** asks first; on the session's own bar it also names how many scans to decide go with the session. It deletes only the session's record and those scans. Every item filed during it stays where it is, with its position. A scan sent to a deleted session is refused too: the card says **This session no longer exists, so nothing was filed.**, with **Go on without a session**.

## Shelf Fill or the Scan tab?

Both can put an item in a location, and the difference is what you are doing:

| | **Scan → Move** | **Shelf Fill** |
|---|---|---|
| Best for | relocating a few items | working along a shelf, filling it |
| Target location | chosen per scan | chosen once, stays selected |
| Position on the shelf | none assigned | next position, in scan order |
| A barcode you have never catalogued | reports it is not in your library | adds it, then shelves it |
| An ISBN shared by a printed book and an ebook | acts on the printed book; on the ebook if that is all you have | places the printed book; adds it first if only the ebook is catalogued |
| A specific copy's own barcode | moves that exact copy | moves that exact copy |
| An item's ISBN or UPC, with several copies | moves only the primary copy; the card says how many stayed behind | moves only the primary copy; the card says how many stayed behind |
| A wishlisted item | moved, stays on the wishlist | becomes owned |

If you are standing at a bookcase putting books away, Shelf Fill is the one. If you are picking a single book off a table and want it filed, either works.

## Items that arrive without a position

An item put on a shelf before ordering existed, moved there from the Scan tab, filed through **Save anyway** or a board-game pick, or left behind by a **placement incomplete** card has no position. In a session, **Filed this session** warns how many of its items have none. Those sort after the ordered ones on the Arrange page, and the shelf summary counts them separately so a partly-ordered shelf is not described as fully ordered. Give them positions on the Arrange page: move them by dragging or with the **Move up** and **Move down** buttons and then save, or use one of its automatic sorts.

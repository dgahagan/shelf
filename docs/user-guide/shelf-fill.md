# Shelf Fill

Shelf Fill is a rapid filing workflow for physical media. Open **Shelf Fill** (under **Tools** in the nav, or a tab of its own when it is the only tool available), choose the precise room/bookcase/shelf once, then scan items while you place them there.

You can also start from the [page of a location](locations.md#the-page-of-a-location). Its **Shelf Fill** button opens this page with that location chosen, in place of the one you used last. The device remembers it like any other choice.

## The workflow

Pick the shelf, then scan. Each scan takes **the next position on that shelf** — the first item is 1, the next 2, and so on, in the order you scan them. The position belongs to the shelf, so when you finish one and pick another, the new shelf starts again at 1:

```
Study / Bookcase 1 / Shelf 1     Study / Bookcase 2 / Shelf 2
  #1  Dune                        #1  The Hobbit
  #2  Dune Messiah                #2  The Silmarillion
  #3  Children of Dune
```

A scan plays a [sound](scanning.md#sounds) for its result. An item filed without its position plays the two notes, so you look at the card. That includes one filed through **Save anyway** or a board-game pick.

The card for each scanned item shows its position, and the panel under the location picker says how many items are already on the shelf and which position the next scan will take. Both update as you go.

Nothing is locked in: any shelf can be reordered later on its **Arrange** page, by dragging or by sorting on title, creator, series, release or issue. There is a link to it beside the shelf summary.

## What each scan does

- An edition already in your catalogue is moved immediately, with no metadata lookup.
- One ISBN can name more than one record, such as a printed book and its ebook. A scan places the printed edition. If only the ebook or audiobook is catalogued, Shelf looks up the printed edition and adds it. It does not change the digital record. To place the digital record instead, choose **eBook** or **Audiobook** as the media type. On **Auto**, an audiobook is still placed when it is not linked to Audiobookshelf or already has a copy.
- A copy's own barcode moves that exact copy, not the primary one. This is how two copies of the same book end up on different shelves. You set that barcode on the item page — open a copy's **Edit** panel and fill in **Copy barcode** (see [Items](items.md)). A copy with no barcode of its own is still reached by the item's ISBN or UPC. That moves only the primary copy, and the card says how many other copies stayed where they are.
- A wishlisted item becomes owned when it is physically shelved.
- Unknown item barcodes, and ISBNs whose printed edition is not catalogued, reuse Shelf's normal Add scanner and metadata providers, then land on the shelf.
- Filing an item and giving it its position are two separate steps. Rarely, the second one fails: for example, the shelf was deleted in another tab while you scanned. The card then says **Filed, but Shelf Fill could not finish shelving it in order**, with a **placement incomplete** badge and the reason. The item is filed, but it has no position in the shelf's order. Choose a shelf and scan the item again to finish placing it.
- A scan that cannot be resolved without you stops here rather than guessing, and stays on this page. A [legacy price-point book barcode](scanning.md#legacy-price-point-book-barcodes) read without its five-digit supplement asks for those digits; once you answer, the book is filed onto the shelf and takes its position like any other scan. A disc whose title could be more than one film, TV series or season lists the candidates the same way the Scan tab does (see [Scanning](scanning.md)); the one you pick is filed onto the shelf and takes its position. Shelf Fill has no add-by-hand panel, so where the Scan tab offers one these cards offer the printed ISBN instead.
- Hierarchical locations are stored directly on the first-class physical-copy record; the catalogue item's location remains the compatibility projection for its primary copy.
- A typed code is sent with Enter or the **Scan** button beside the barcode field. On a phone, use the button. The field clears after each scan, ready for the next.
- The selected location, media type and game platform stay on the device between scans.
- **Default tags** on the Shelf Fill card tag every item a scan *adds* — an unknown barcode Shelf catalogues, or one it brings back from Trash. An item that was already in your library, or a wishlisted one that becomes owned, is moved but not tagged. It works as the Scan tab's field does (see [Default tags](scanning.md#default-tags)): `;` between several, new names created on first use, suggestions for the selected media type. It is kept on the device separately from the Scan tab's, so each can hold its own session.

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

An item put on a shelf before ordering existed, moved there from the Scan tab, or left behind by a **placement incomplete** card has no position. Those sort after the ordered ones on the Arrange page, and the shelf summary counts them separately so a partly-ordered shelf is not described as fully ordered. Give them positions by dragging them on Arrange, or by using one of its automatic sorts.

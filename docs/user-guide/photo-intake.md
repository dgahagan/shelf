# Photo Intake

Photograph books — on a shelf, in a stack, or laid face-up. A vision model
reads the spines it can read and **recognizes** the covers it can't; you
review the list and import. Rows the model recognized rather than read are
marked so you can give them a second look. Confirmed rows are then looked up:
books by the printed ISBN when one was in frame, otherwise by title and
author; rows you typed **DVD** or **Video Game** on TMDb or IGDB by title. The
Done panel tells you which rows found no metadata and, separately, which ones
were declined because the lookup only found another title.

![Photo Intake: eleven books read from a photo of a stack, ready to approve](../../screenshots/photo-intake.png)

## Setup

Settings → Integrations → **Photo Intake (Vision)**. Choose a provider:

| Provider | Accuracy | Cost | Privacy |
|---|---|---|---|
| **Anthropic API** | Best | Pay per photo, typically a few cents | Photo sent to Anthropic |
| **OpenAI-compatible** | Depends on model | Depends on host — OpenAI / OpenRouter bill per use; vLLM, LM Studio, LocalAI are free and local | Depends on where the endpoint runs |
| **Ollama** | Depends on model (`qwen2.5vl`, `gemma3`, `llama3.2-vision` …) | Free | Fully local |

For Anthropic enter an API key and pick a model. For OpenAI-compatible enter
the base URL, an optional key, and a vision-capable model name. For Ollama
enter the server URL and model. Both OpenAI-compatible and Ollama have an
**Image size** field — the long edge, in pixels, that the model actually
sees — which sets the size Shelf uploads when you send a photo as-is, and
drives the tiling decision below. It takes a whole number from 256 to 100000,
or blank for the default: 2048 for OpenAI-compatible, 1024 for Ollama. The
defaults match common models. If either provider's size is outside that range,
Shelf saves nothing on the card and says which one to correct.

If you change the OpenAI-compatible base URL after saving a key, enter the key
again or tick **Remove saved key**. Without one Shelf saves nothing and says so.
A blank base URL means OpenAI's own address.

When Shelf refuses the card, the message is directly above **Save**, and
everything you typed stays in the card. Correct the value and press **Save**
again.

**Photo Intake** appears in the nav, under **Tools**, once a provider is saved.

## Using it

1. Open **Photo Intake**. **Take photo** opens the camera — on a phone that's
   the native camera app, handing back a full-resolution still; on a desktop
   with a webcam it's an in-page viewfinder with **Capture** and **Cancel**
   (this path needs the HTTPS certificate trusted — see
   [HTTPS & reverse proxy](../https-and-reverse-proxy.md)). Where no camera
   is available the button doesn't appear, or on a desktop with no camera
   attached, clicking it says "No camera found. Use Choose photo instead."
   **Choose photo** opens the phone's photo library or a file on disk. Both
   paths feed the same pipeline below.
2. If the photo is much larger than the model will ingest, Shelf shows a
   **"what the model will see"** preview and offers to split it into
   overlapping tiles, with a cost estimate for each choice. More tiles = more
   legible spines = more tokens. Pick one, or choose **Send as-is**. Send
   as-is — and a plain **Read Photo**, when the photo is over the model's
   ingest size but not by enough to trigger the tiling offer — sends a copy
   resized to that same preview size: the preview canvas is drawn from the
   identical resample, and the upload is that image JPEG-encoded (the model
   may still resize it slightly further on ingest). Once the plan is known,
   nothing larger than the model's ingest size is uploaded, so the upload is
   smaller and faster too.
3. Wait for analysis. Detected books appear as an editable list. Each row
   carries a title, an author, an **ISBN** (pre-filled when the model read
   one off a back cover, and editable), and a **media type** picker — it
   defaults to Book, so set Comic, DVD or the rest per row before you
   confirm. A **recognized** badge marks rows the model identified from the
   cover art rather than read; check those. Fix typos, delete false
   positives, add anything the model missed.

   When the photo was split into tiles, a book seen in two of them is listed
   once, whatever script its title is in. Volumes with different numbers are
   listed separately, also when the number is a word (*Book One*, *Book Two*),
   and so are books of one series with different subtitles after a colon.
   If one tile hides the number of a volume, or a short subtitle is misread, that
   book can be listed twice, so delete the extra row.
4. **Confirm.** A row with a valid ISBN goes through the full ISBN lookup —
   the same cascade as scanning a barcode, so publisher, language, series
   and description come with it. If that ISBN turns out to name another book,
   or another volume in the title or the subtitle, it was misread: Shelf does not
   use it and searches by title instead. It never adds an ISBN to that book later,
   so type the right one on the item page. This check needs the lookup. An ISBN
   that is already in your library or on your wishlist is matched before it. If it
   belongs to a wish that seems to be another book, Shelf does not use it,
   looks nothing up, and leaves the row in the list for you to check (see
   *A row that comes back*, below). A row without an ISBN goes to
   the title + author search (see *Which answer counts*, below). A row typed
   **DVD** or **Video Game** goes to TMDb or IGDB instead, and is matched on
   title alone — exactly, never approximately (see [Limitations](#limitations)).
   Covers are fetched in the background whichever path ran, and the Done panel
   flags rows added with no metadata match separately from rows a lookup
   declined. **Add books to** above the list
   picks the location every row lands in (or none). If that location was
   deleted while the page was open, Confirm refuses before any lookup runs
   and says so — nothing is half-imported. **Default tags**, beside it, tags
   every row the confirm adds — including one brought back from Trash — with
   the same tags (`;` between several; new names are created). Rows skipped as
   already in your library are not tagged, and neither is a wishlist item the
   photo marks as owned. The field remembers its value on
   the device, like the location, and suggests every tag you have, since each
   row carries its own media type.

   **Which answer counts.** The search often finds another volume, or another
   book by the same author. So an answer is used only when one of its authors
   matches the row's first author and its title is the row's title, compared
   with the titles of the work and of the edition found. Case, punctuation,
   accents and a first "The" do not matter, and "1984" is *Nineteen
   Eighty-Four*. When the work is right but the edition found has another
   title, such as another volume, the row gets the details and no ISBN. When
   every answer by that author has another title, the lookup is **marked as
   declined** in the Done panel, and the book is added under the title on the
   row. A row without an author is stricter: the search stops at the first
   answer with another title, because a later one could be a book about your
   book. Fill in the author to let it look further.

   While the books are being added you cannot change the rows, or choose, take or
   read another photo. **Cancel** still closes the camera. If a file picker that was
   already open hands over a new photo, that photo keeps its own preview and
   rows, and the result of the first add appears as a short notice. After every
   add that notice says how many rows were added and how many were skipped, and
   it names the rows that need a check. When rows are left and you press **Add**
   again, the Done panel keeps what the earlier adds did. It starts anew when you
   read a photo.

   If the add ends with **the server did not answer as expected**, some books
   may already be in your library. Look there before you press **Add** again.
   Books that were added are then skipped.

   **A book on your wishlist becomes owned** when the photo shows it and
   **Owned** is ticked. It comes off the wishlist and goes on the location in
   **Add books to**; with none chosen, it keeps the one saved with the wish.
   The Done panel lists it as skipped, with the reason *was on your wishlist,
   now marked owned*, because no new item was added. Shelf does this when the
   printed ISBN matches and the title fits, or when the title and one author match. If an item names
   two authors, either one is enough, and so is an initial ("N. Gaiman"). When
   the row or the item has no author, the title alone is enough only if it is
   the one item of that type with that title. With two or more, the row is
   skipped as *already in library* and nothing is marked as owned. Films and
   games need the same author text on both sides.

   **A row that comes back** has the ISBN of a book on your wishlist, but another
   title: the photo shows *Saga: Volume One*, and the ISBN is that of your wish
   *Saga: Volume Two*. One of the two was misread, so Shelf adds nothing and leaves
   the wish alone. The row stays in the list under **Not added yet**, still
   ticked and without its ISBN, with the reason and a link to the wish. Correct the
   row if it is wrong, then press **Add** again to add the book without an ISBN. If the photo
   did show the book you wished for, untick the row, open the wish, press **Edit** and
   tick **I own this item**. If your library already has a book with the row's own title and
   author, that book answers instead and the row does not come back.

   A row also comes back when its title is longer than that of the wish, such as
   *Dune: House Atreides* for your wish *Dune*, and one of these is true: the authors
   differ, or the wish is named like its series. With the longer name in brackets, as in
   *Dune (House Atreides)*, the row always comes back. A common edition or
   format ("Deluxe Edition", "Paperback", "Large Print"), "A Novel"
   or the place in the series does not make a title longer. *Outliers: The Story of
   Success* by the same author still counts as your wish *Outliers*.

   **A book you already own is found the same way** and skipped, so a photo with
   one of its two authors does not add it again. A book with the same title by
   another author is added.

   **Another edition does not count.** If the photo gives a printed ISBN and
   the wishlist item has a different one, the row is skipped as *already in
   library* and the item stays on the wishlist. To count the book you have as
   that wish, open the item, tick **I own this item** and correct its ISBN. A
   wishlist item also stays when the printed ISBN belongs to an item you
   already own.

   The same care applies to Trash. A row with neither a printed ISBN nor an
   author never brings an item back from Trash, and neither does a lookup that
   finds a book with another title. If the ISBN it finds belongs to a book in
   Trash, the row is skipped and the reason says so. When no catalogue knows the
   printed ISBN, Shelf compares the title in the photo with the one in Trash. If they
   seem to be two books, the row comes back under **Not added yet** without its ISBN,
   with the title in Trash and a link to Trash. If it is the same book after all,
   untick the row and restore the item there.

   When you have the book in one edition and the photo shows another one that is in
   Trash, nothing is restored. The row is skipped as *already in library; this
   edition is in Trash*, with a link to Trash.

Nothing is imported until you confirm, and the photo itself is never stored.

## Getting good results

- **Light and angle.** Straight-on, even light, spines filling the frame.
  Glare and a 30° angle are the two biggest accuracy killers.
- **Resolution matters more than megapixels suggest.** Models downscale;
  a 12 MP phone photo of a 1.5 m shelf leaves each spine a few pixels wide
  after downscaling. That is exactly when the tiling offer appears — accept
  it. For Ollama and OpenAI-compatible providers, the **Image size**
  setting now sets the size Shelf uploads as-is as well as when tiling is
  offered — raise it for a model that reads larger images natively.
- **Low-resolution advisory.** When a photo is small rather than oversized —
  a desktop webcam frame, or a library photo a messaging app re-compressed —
  Shelf shows "This photo may be too small to read" with **Take another
  photo** / **Choose another photo** buttons. It's advisory, not a gate:
  Read Photo stays enabled and analysis still runs either way. A native
  phone photo is the best input and essentially never trips this.
- **One shelf per photo** beats one bookcase per photo.
- **Face-up works, front cover showing.** Lay thin or barcode-less books —
  kids' picture books, vintage manuals — cover up. The model recognizes
  cover art as well as reading it, so these get a row where a spine photo
  would give you nothing. If the back cover with the barcode happens to be
  the side in frame, the printed ISBN gives you exact-edition metadata — but
  never turn a book barcode-side up on purpose; the cover is what the model
  is best at.
- Local models are hit-and-miss on thin spines; a cloud model is worth the
  cents for a big backlog, then switch back.

## What it costs

The preview step estimates tokens and dollars from the tile count and
expected book density before anything is sent. Output tokens scale with the
number of books detected, not with tiles, so a dense shelf costs more than a
sparse one at the same resolution. Ollama is free regardless.

## Limitations

- A **recognized** row is the model's identification, not a reading. It is
  usually right and occasionally confidently wrong — that badge is there so
  you check before confirming.
- An ISBN the model misreads is checksum-validated and dropped to blank
  rather than guessed at, so a bad row costs you the enrichment, not a wrong
  book. The model is never asked to recall an ISBN from memory.
- A misread ISBN can still be a valid one. The lookup, or the title of the wish that
  has it, usually shows that it belongs to another book. If a book you already
  **own** has it, the row is skipped as *already in library*, whatever its title.
- A row can come back for a check although the wish is the right book, when the
  two titles are written differently: *Saga Volume 2* for *Saga: Volume Two*,
  *Hobbit* for *The Hobbit*, or one title with two different subtitles. The same
  happens when the photo shows a subtitle, the wish has none, and the wish is named
  like its series.
- When the photo's title is the longer one, but the row has no author and the wish has
  no series, Shelf cannot tell two books apart. It believes the ISBN and marks the wish
  as owned.
- A cover carrying **no text at all** is the hardest case, and often produces
  no row rather than a recognized one. Recognition leans on a printed title or
  byline to anchor itself; wholly textless art may be skipped.
- Local models recognize noticeably fewer covers than cloud ones, and
  mis-recognize more.
- To add a second book with a title you already hold, fill in its author, or
  its printed ISBN. A row with neither is skipped as *already in library*.
- Publisher, year, language and ISBN come from one edition. When Open Library does
  not know one of them for that edition, the field stays empty. The number of pages
  is filled only when the book has a single edition. An ISBN read from your photo
  is kept, and then publisher and year come only from a record with that ISBN.
- A book whose title the catalogue has only in another language, or only in Latin
  letters, is declined. It is added under its own title, without an ISBN. A note in
  brackets does not matter: *Children of Dune* is found as *Children of Dune (Dune
  Chronicles, Book 3)*, and the other way round. When the row has an author, these
  are found too: `Vol. 1` for `Volume 1` (but not for `Book 1`), and a title behind
  the name of its series (*The Lord of the Rings: The Fellowship of the Ring*). If the
  catalogue adds something that your title does not have, such as the name of the
  volume or *light novel*, the volume is declined. Type the title as it is on the
  cover. A row for one volume never gets a book that says it holds several, such as a
  3-in-1 or a VIZBIG edition. If you have that one, write it in the title. If the book
  itself has the title of your row, and only the edition adds a subtitle, the row needs
  an author. Else it gets no ISBN, publisher or year.
- Some authors have several books with one title that differ only in the subtitle,
  such as *Dune: House Harkonnen* and *Dune: House Corrino* by Brian Herbert. A row
  that says only *Dune* is then declined. Add the subtitle to the row.
- Discs and games are looked up, but only on an **exact** title match. Setting
  a row to DVD or Video Game sends it to TMDb or IGDB when you confirm, and a
  hit fills in the year, description and cover. The spine title has to match
  the catalogue exactly once case, punctuation and accents are set aside —
  `MAD MAX FURY ROAD` matches *Mad Max: Fury Road*, but `NO WAY HOME` does not
  match *Spider-Man: No Way Home*, because the spine left the franchise name
  off. A row the lookup declined is **marked as declined** in the Done panel
  and filed under its own title, so you can fix it on the item page. This is
  deliberate: a near-match would file a confidently wrong film, and you would
  have no per-row card to catch it in a bulk confirm.
- Music rows are still title-only: Photo Intake does not ask MusicBrainz.
  Scanning the barcode does — see [Scanning](scanning.md#media-types).
- Handwriting, foreign scripts and heavily stylised spines are where models
  still fail; expect to fix a few rows.

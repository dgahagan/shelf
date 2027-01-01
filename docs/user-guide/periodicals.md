# Periodicals

Shelf models a periodical as two related things:

- the **publication** — the continuing magazine or serial title;
- the **issue** — one concrete issue in your collection.

This lets *Private Eye*, for example, have a publication page containing many individual issue items without pretending the whole run is one Shelf item.

## Scan a magazine

On **Scan**, in **Add** or **Wishlist** mode, scan a valid 977 serial barcode. You do not need to change the Media Type dropdown first: a 977 barcode opens the periodical confirmation card whatever the dropdown says.

Scanners that read the 2- or 5-digit add-on as part of the code (15 or 18 digits) work too, and Shelf keeps the full code.

The other scan modes (lend, return, move, inventory, lookup, quick rate) do not yet recognise a magazine by its barcode.

Shelf decodes the ISSN from the 977 carrier and asks the ISSN Portal for the publication title and publisher. After a genuine miss it can try Crossref's journal metadata, accepting only an exact, checksum-valid ISSN. This is publication metadata, not proof of a particular issue or print edition; many magazines are not indexed by Crossref. A 2- or 5-digit barcode add-on is preserved separately.

If Shelf has a publication with this ISSN already, the card proposes the title it has in Shelf, not the one from the register. A scan never renames a publication; see [Change an issue later](#change-an-issue-later). A title that does not belong to the ISSN is refused.

The add-on is **not automatically treated as an issue number**. Publishers use serial variants and supplements differently, so Shelf asks you to confirm whichever issue information is actually printed on the copy:

- volume;
- issue number;
- issue date;
- cover-date label, such as `September 2026` or `Summer Special`.

If the ISSN metadata source is unavailable, the barcode identity is still retained and you can enter the publication title manually on the same card.

Provider errors and rate limits are not treated as misses that justify another lookup. Neither lookup writes an item, fetches artwork, follows result links, or fills the concrete issue fields; **Add confirmed issue** is still required.

If the publication title is missing or wrong, expand **Wrong or missing publication? Search magazines** and search Google Books by magazine title. Choosing a result only refills the confirmation card; Shelf does not add the issue until you review the concrete issue details and submit **Add confirmed issue**. When you do, the chosen result's cover is saved to the new issue. If that image cannot be downloaded, the issue is added without a cover; Shelf does not fall back to a book cover found by title.

When Google Books is rate-limiting requests, rejects the key or cannot be reached, the search says which, and you can search again.

When **Use result** fails, the reason appears under that result. The other results stay, so you can use another one without a new search.

### After you confirm

The page stays where it is, and the confirmation card is replaced by the answer. It says whether the issue was added, was already there, is now owned, or came back from Trash. It links to the issue, and to all issues of the publication. A cover you chose appears on the card a moment later.

If Shelf cannot add the issue, the card says why and keeps everything you typed. Correct it and press **Add confirmed issue** again. If the chosen location was deleted meanwhile, the next try adds the issue without one.

On **Shelf Fill**, a confirmed issue gets the shelf you are filling but no position on it. To place it, scan it again with its barcode's add-on.

## Add an issue by hand

Many academic journals and older magazines have no 977 barcode. Add their issues by hand:

- **Explore → Periodicals → Add an issue by hand**;
- the same button on the page of a publication, which fills in that publication;
- **Scan → Add by hand**, with the media type **Magazine**.

Choose a publication you have, or type a new title. Then give at least one of these:

- a volume;
- an issue number;
- an issue date, when you know the full day;
- a cover date, for anything less: `May 2024`, `2024` or `Spring 2024`.

The ISSN, the publisher, the title of a themed issue and the location are optional. **Look up title** asks the same ISSN sources as a scan for the title and publisher, only when you press it. An ISSN with a wrong check digit is refused, and so is one that belongs to a publication with another title. If two of your publications have the same title, enter the ISSN of the one you mean.

You can type `Vol. 2` or `No. 1`; Shelf keeps the figure. A volume `III` counts as the same as `3`; a single `C`, `D` or `M` is a letter.

After you add an issue, the publication, the location and the choice between collection and wishlist stay, and the other fields are emptied for the next one. When you change the publication to another title, the ISSN and publisher that the form had filled in go, or change to the ISSN of the publication you choose. On **Periodicals → Add an issue by hand** you can type on at once; on Scan the barcode field is ready for the next scan instead.

If Shelf already has the issue, it says so with a link. **+ Another copy** adds a second copy of an issue you own. A wish becomes owned, and an issue in Trash comes back, as with a scan. See [When two issues are the same](#when-two-issues-are-the-same).

The title of a themed issue is saved as the item's subtitle, so search finds it.

### Change an issue later

On the item page of a magazine, press **Publication and issue** to change its publication, volume, number, dates or theme. This works for scanned issues too; the barcode stays. A magazine you added as a plain item gets its publication here.

A corrected title changes the publication for all its issues, those in Trash too, as long as the ISSN stays or there is none. A title or ISSN that you leave alone is not saved, so a form that was open for a while does not undo what somebody else corrected. If you have a publication with the new title already, only this issue moves there. With the ISSN of another publication, type its title too.

Shelf changes the item's title and year with the issue only if you have not written your own. A publication that has no issue left after such a change is removed.

### Scan its barcode later

If an issue you added by hand has a barcode after all, scan it. When you confirm the same volume and number, the same number and year, or the same date, Shelf saves the barcode with your issue and adds no second one. When it cannot tell, the card asks **Is it one of these issues?** and lists them. After you choose one, or **No, it is another issue**, a scan with the add-on finds the issue at once.

Shelf looks among the issues of the same publication, by ISSN or title. If you typed a very different title, change it first with **Publication and issue** on the issue's page: type the title that the card shows. The issue moves to that publication if you have it already.

## Contents of an issue

The page of a magazine or journal can list its articles, each with a title, an author and pages. Only the title is required, and pages can be anything printed there: `145-172`, `S12` or `xi`. Every magazine can have contents, also one without a publication. With **Periodicals** switched off, the contents stay on the page and Browse still searches them.

Owners and members press **Add contents**, or **Edit contents** when there are some:

- **Add an article** puts one article at the end. After **Enter** the form is empty again at once, and you can go on typing. If an article could not be saved, a line below the form names it and says why, and the ones you typed after it wait behind it. Press **Show it in the form** and add it again: the others follow in the order you typed them. If no answer came, the article may be saved already: Shelf then does not store it twice, also if you correct it in the form first. To give up the one in the form, empty the form, and the line offers the next one. What you type into the emptied form is a new article, so if the old one was saved, both are in the list. Shelf asks before you leave the page while articles are not saved yet.
- **Paste a list of articles** takes a whole table of contents, one article on each line, such as `1. The Theology of St. Cyril of Alexandria - John Behr (pp. 145-172)`. Press **Read the list** and Shelf shows what it understood. Nothing is stored yet: correct the fields, take the check mark off a line you do not want, and press **Add these articles**. An article that is there already starts without its check mark. If the author comes first on your lines, choose **Author - Title**, or press **Swap title and author on every line** below. Rows copied from a spreadsheet work too, and a first row with the names of the columns is left out. The start page and the end page may stand in the last two columns: Shelf joins them if the first row calls them **Start page** and **End page**, or, without such a row, if there are at least three articles and the numbers fit together as pages. In a Japanese list, wide spaces can part title, author and pages, if the line ends with the pages. Shelf takes numbers at the front of the lines for pages if there are at least three such lines, the numbers go up, and they do not simply count 1, 2, 3; in ten lines, one may have no number. The preview says so, and **Put these numbers back into the titles** undoes it, except for the articles whose pages you changed: it names them. A line it cannot read for sure, such as `John Behr, The Theology .... 145`, keeps the author in the title.
- **↑** and **↓** move an article by one place. For a longer way, press **Edit** and change its **Number in the list**.
- **Edit** and **Delete** change or remove one article, and **Delete all** removes them all. Deleted articles do not go to Trash.
- **Done** closes the contents. It asks first if you typed or pasted something and did not add it.

If somebody else changed the same article since you opened it, Shelf stores nothing, shows you their text beside yours and lets you decide.

An issue can have up to 500 articles. An article is part of its issue and no item of its own, so it has no status, rating or cover.

**Search.** Browse finds an issue by the title and author of its articles, and names the articles that fit under the result. See [Search tips](browse-and-search.md#search-tips).

**Where the contents go.** They stay with the issue in Trash and come back with it, and nobody sees those of a private issue who may not see the issue. When you merge two items, the kept one gets the other's articles after its own, without those that are the same word for word. The [portable archive](import-and-export.md#portable-archive) carries them. The CSV file and share pages do not.

## Barcode identity

The 13-digit 977 carrier can be shared by many issues. Shelf therefore does not store it in the ordinary UPC field, which must be unique within your library.

Instead, each periodical issue keeps its own:

- 977 carrier;
- optional 2/5-digit supplement;
- confirmed issue metadata.

### When two issues are the same

A full carrier+supplement is the strongest duplicate identity. Without that, two issues of one publication are the same when one of these agrees and nothing else contradicts it:

- volume and issue number;
- issue number and year, which can come from the cover date;
- the full issue date.

A cover date, a volume or a number alone is not enough. Only when you enter the very same thing twice, such as `Spring 2024` and again `Spring 2024`, does Shelf say that it has the issue already. Even then a wish stays a wish, and the issue you add to your collection by hand is a second one. A cover date without a year, such as `Summer Special`, never tells that two issues are the same, and at a scan no cover date alone does.

At a scan the card asks **Is it one of these issues?** when it finds none for sure, but an issue of the publication could be the one:

- an issue you added by hand, without a barcode, if nothing contradicts it;
- an issue that was scanned before, if at least one of the two scans came without the add-on, nothing contradicts it, and the volume, the number or the cover date is the same;
- an issue in Trash, by the same rule as a scanned one, even if you added it by hand.

The list shows the number and date first, then **in Trash** or **On your wishlist** where that is so, the location and the title. Choose the issue, and it gets the barcode, add-on, volume, number and dates it lacks. In **Add** mode a wish becomes owned. An issue in Trash is restored. **No, it is another issue** adds a new one. You can change the answer until you press **Add confirmed issue**. With the keyboard, choose with the arrow keys or Space. You can also leave the question open and scan the next barcode: that scan gets its own card and changes no answer. That works wherever the cursor is on the card: a field you were in keeps its text. **Enter** in a field does not add the issue, because a scanner sends one too.

A volume, number, date or cover date that is or ends in a barcode or an ISBN is refused.

Shelf does not ask when you add an issue by hand; in doubt it adds a second one. If you have one twice, [merge the two](#an-issue-you-have-twice).

Two issues with a different year, volume or number are always separate. Two issues that both have a full carrier+supplement, and differ in it, are always separate, even with the same number or date.

When scanning an issue already in Shelf, a full carrier+supplement resolves directly. A carrier-only scan identifies the publication but **never claims to identify one concrete stored issue**, even if there happens to be only one today. That keeps a camera scan which omitted the add-on from turning the next issue into a false duplicate.

### An issue you have twice

The [Duplicates page](items.md#duplicates-and-merging) (account menu → Library) lists issues that are probably one under **Same magazine issue**. The list appears only if there are any. Owners can merge them there. Two issues of one publication are offered when nothing contradicts it and one of these agrees:

- the full carrier+supplement;
- the issue number, even if only one of the two has a year;
- the full issue date;
- a cover date that names more than a year, such as `May 2024`, if you entered the later one of the two by hand. A scan asks **Is it one of these issues?**, so a second `May 2024` from a scan is another issue: a weekly has several in a month.

Two issues with different years, volumes, numbers, full dates or full barcodes are never offered, and neither are two that have only the title, the volume or the year in common, such as `Vol. 12` twice or `2024` twice. Two with different themes are offered only if the full barcode, or both volume and number, are the same. An issue `No. 5` without a year can fit No. 5 of two years. It is then shown with one of them; press **Not duplicates**, load the page again, and it is shown with the other.

When you answer **No, it is another issue** at a scan, the new issue is not offered with the ones it was asked about. Where the number or the full date would match, the pair stands under **Dismissed** on the Duplicates page, and **Restore** there takes the answer back. Answers you gave before version 0.189.0 are not known, so two issues with the same number or date can be offered although you said that they differ.

Publications count as one if their titles are the same without a leading *The*, *A* or *An* and without a place in brackets at the end, such as `Kosmos` and `Kosmos (London)`, unless both have an ISSN. The merged issue then goes to the publication with the ISSN, and the other one is removed if it has no issue left.

The kept issue takes the volume, number, dates and barcode it lacks, and the other issue's articles. If the same magazine was recorded with two places, the merged record has two copies, one at each place; if you have only one, delete the other copy on its page. Its title and year follow unless you wrote your own. A magazine that you added as a plain item, without a publication, is not listed: give it one first with **Publication and issue** on its page.

## An issue you already have

In **Add** mode, an issue on your wishlist becomes owned and comes off the wishlist. It goes on the location you chose; with none chosen, it keeps the one saved with the wish. This happens as soon as you scan a barcode with its add-on, and the card says *Now owned — was on your wishlist*. If the scan could not tell which issue it is, it happens when you press **Add confirmed issue**, and the card says so.

An issue you already own is left as it is. An issue in Trash is restored when you press **Add confirmed issue** and it is surely the same one; if it only could be, the card asks first. In **Add** mode, one you did not own also becomes owned, on the location you chose.

## Browse a publication

Open **Explore → Periodicals** from the navigation bar to see continuing publications. Each publication page lists its concrete issues, newest first. Issues sort by their full date if all issues of that year have one, otherwise by year, volume and number. If some issues of a year have a number but no volume, and the numbers run on through the year, the number alone decides. Issue numbers and barcode supplements are kept separately.

## Physical copies

A periodical issue is a catalogue item. Physical ownership, duplicate copies, condition, provenance and shelf location can use Shelf's physical-copy model independently, so the periodical catalogue does not need to duplicate those concepts.

# Kavita integration

Shelf can add the ebooks of a [Kavita](https://www.kavitareader.com) server to your catalogue and open each one in Kavita. New ebooks then appear in Shelf by themselves, once a day. Shelf only reads from Kavita and changes nothing there.

**You need Kavita 0.8.9 or newer.** It is tested with Kavita 0.9.2.

## Set it up

1. **In Kavita, make a user for Shelf** that may only see your ebook libraries. Shelf sees what this user sees.
2. Sign in to Kavita as that user, open **User Settings → Manage Auth Keys** and copy the auth key. A key can have an end date; the sync stops when it is over.
3. In Shelf, open **Settings → Integrations → Kavita** and fill in:
   - **Kavita URL**: the address at which Shelf itself reaches Kavita, such as a Docker or LAN address. If Kavita has a base URL, add it, as in `http://kavita:5000/kavita`.
   - **Browser URL**: optional, for the links. Use it when your browser needs another address, such as that of a reverse proxy.
   - **Auth key**: stored encrypted. Leave the field blank to keep the saved key.
4. Press **Test Connection**, then **Save**.
5. Open **Manage Libraries**, choose the libraries, and press **Save Library Selection**.
6. Press **Sync Now**.

Only a server admin sees this card. The switch **Kavita** under Settings → Features turns the sync and the links off; the settings and the items stay.

**A new Kavita URL needs the auth key again.** Shelf sends the saved key only to the saved address. It also does not follow a redirect with the key: enter the address that Kavita really has, with `https://` if Kavita sends you there.

## Which libraries

Shelf takes the libraries with the type **Book** or **Light Novel**. Comics, manga and images are left out, and the card says how many libraries that are.

Every library in the list is ticked until you untick it, and so is a library that you add to Kavita later. Unticking a library stops its sync; its books stay in Shelf.

If your server has several Shelf libraries, **Sync into** chooses the one that Kavita fills. There is one choice for the whole Kavita server. If you change it later, the items in the earlier library stay there, without the link to Kavita.

## Automatic sync

**Auto-sync** is on **Daily** from the start. You can choose **Weekly** or **Off**. The first automatic sync comes a day after you save the key, so there is time to choose the libraries.

The card shows when the last sync ran. If it failed, the card says why, also for an automatic sync: a key whose end date is over, for example.

If Kavita does not answer, Shelf tries again after a few minutes, then after 15, 30 and 60 minutes. Nothing changes in Shelf until a sync can read Kavita.

A sync that you start by hand stops when you close the page. What it has done stays, and the next sync does the rest. The card then says that the last sync was cut off.

## What you get

Every book in Kavita becomes an **eBook** in Shelf, with the title, authors, ISBN, series and number, publisher, year, language, description and cover that Kavita has. It has no location, because it is a file.

- **An eBook that you already have** is used, not added again: the one with the same ISBN, or the only one with the same title and author. It gets the link and only the details it lacks. An eBook on your wishlist stays there: take it off yourself.
- **The paper book or the audiobook** stays an item of its own. A new eBook is linked to it when the ISBN is the same, or the title and author. A paper book that you add after its eBook is not linked by the sync: link the two under **Related Media** on the item page ([how](related-media.md#using-related-media)).
- **An EPUB and a PDF of one book** are one item if they have the same title and author. The link opens the EPUB.

**Open in Kavita** stands on the page of the eBook, and in its row on the pages of its other editions. It goes to the page of the book in Kavita, where you sign in with your own Kavita account.

## Later changes

**What you change in Shelf stays**, until Kavita has a new value for the same detail. Then the new value from Kavita wins. If a detail goes away in Kavita, Shelf keeps it. The cover is different: if you remove it, the next sync brings Kavita's cover back. A cover that you choose yourself stays. In two cases a sync only fills what is empty: an eBook that was in Shelf before, and a book for which Kavita has several files.

**If you correct a title or a series in Kavita, rename a file or move it, the item stays the same**, with your notes and lists. Shelf finds it by the path or the content of the file. When both change at once, it looks for the ISBN, or the title and author.

**A book that is no longer in Kavita stays in Shelf.** Only its link goes away, and the result of the sync counts it as *not found in Kavita any more*. A sync never moves anything to Trash. When the book comes back, so does the link.

If a library that had books shows none at all, or is no longer in Kavita's list, Shelf leaves everything as it is, also the links, and names the library in the result. The reason is often that the Kavita user may no longer see it. For an automatic sync, the name is in Shelf's log. If you deleted the library in Kavita, this message comes at every sync and changes nothing. It ends when you delete the items of that library in Shelf.

**An item in Trash stays there.** After you delete it for good, or empty Trash, the next sync adds the book again. To keep a book out of Shelf, leave its item in Trash, or untick its library.

## Limits

- An EPUB that has no title inside is not shown by Kavita, so it does not come to Shelf. A series without a number is no series for Kavita, so it is none in Shelf.
- When Kavita puts two files into one book, they are one item in Shelf.
- The page count comes only from a PDF. Kavita does not know it for an EPUB.
- Reading progress is not synced.
- The [portable archive](user-guide/import-and-export.md#portable-archive) holds the items without their link to Kavita. After an import, the next sync finds them by ISBN, or by title and author. It adds a book that has neither an ISBN nor an author a second time; [merge the two](user-guide/items.md#duplicates-and-merging) then. A database backup keeps everything.

## If it does not work

| Message | What to do |
|---|---|
| *Shelf could not reach Kavita* | Check the address from the machine or container that Shelf runs on. `localhost` in a container is the container itself |
| *Kavita did not accept the auth key* | Copy the key again, look at its end date, and check that Kavita is 0.8.9 or newer |
| *The answer did not come from Kavita* | The address leads to another page. Add the base URL of Kavita, or remove a path such as `/login` |
| *The Kavita URL leads to another address* | Enter that other address, for example with `https://` |
| *Kavita shows no books in …* | Give the Kavita user the right to see that library. Its books stay in Shelf unchanged |

# Wishlist & Store Mode

## Wishlist

The wishlist is a list of items you want. Owning and wishing are separate
things, so an item is in one of three states: **owned**, **on your
wishlist**, or **neither** — tracked in your catalogue (say, a book you read
from the library) without being owned or wanted. An owned item is never on
the wishlist. One you [borrowed](lending.md#what-you-borrowed) can be.

Put an item on the wishlist by:

- **Wishlist** scan mode — in a bookstore, scan what you want, or add it from a
  [title search](scanning.md#title-search-no-barcode).
- **Series → Check completeness → + Wishlist** for missing volumes, on the
  Series page or on a series' own page. A volume you already track but
  neither own nor want counts as missing here, and the button adds that item
  to the wishlist rather than a second copy of it.
- Ticking **On my wishlist** on an item's edit page.
- **Browse → select items → Wishlist: Add to wishlist**.
- Importing from Goodreads / StoryGraph with "Import 'to read' books as
  wishlist" on, importing a LibraryThing export (its Wishlist collection), or
  re-importing Shelf's own CSV export.

Take one off with the same controls: untick **On my wishlist**, or **Browse →
select → Wishlist: Remove from wishlist**. Removing an item from the wishlist
does not delete it or its reading history.

Browse → **Owned: Wishlist** shows the list, and **Owned: Not owned or
wishlisted** shows the neither items.

**Buying one later?** Add it as you would add anything else, and Shelf marks
the existing record owned and takes it off the wishlist instead of
duplicating it. Any of these will do:

- scan it in **Add** mode, or type it in with **Add by hand** and its ISBN or
  barcode;
- add it from a [title search](scanning.md#title-search-no-barcode) in **Add**
  mode;
- add the release on the [Music](music.md#add-a-release) page;
- scan or confirm the [magazine issue](periodicals.md#scan-a-magazine);
- photograph the shelf it is on with [Photo Intake](photo-intake.md#using-it).
  If the photo gives a printed ISBN, it must not be that of another edition, and
  the title in the photo must fit the wish.

A result card says *Now owned — was on your wishlist*. The item goes on the
location you chose for the add. If you chose none, it goes on the location
saved with the wish, if there is one, and else to the
[default location of its series](series.md#default-location-for-a-series), and the card then names that location. Scanning it in **Wishlist** mode, or
adding it from a title search in that mode, changes nothing.

Share it as a gift list with a public link — see [Sharing](sharing.md). Or
let chosen viewers of your library see it as [gift ideas](#gift-ideas) and
claim presents. A wishlisted book can also carry [buy links](#buy-links), and
its list price can be watched for [price alerts](#price-alerts).

## Gift ideas

Gift ideas let family and friends see your wishlist and claim presents, so
two people do not buy the same thing. You never see who claimed what.

**No one in the owning library ever sees a claim.** Not an owner, not a
member, and not a viewer whose box is not ticked. No page, export, share link
or API shows a claim to them. The item stays on your wishlist, unchanged.

### Who can see gift ideas

A gifter is a **viewer** of your library whose owner ticked **Can see gift
ideas** for them. An owner does this on the **Sharing** page. See
[Libraries & members → Members](libraries-and-sharing.md#members). Owners and
members cannot be gifters: they would see the claims on their own wishlist.

To make someone a gifter, invite them as a viewer, then tick their box.

### What a gifter sees

A gifter gets a **Gift ideas** tab in the nav (or opens `/gifts`). The page
lists every item on the library's wishlist that a viewer can see. A private
item is not listed. Each row shows the title and author, and one of three
states:

- **Unclaimed**, with a **Claim** button.
- **Claimed by you**, with a **Release** button.
- **Claimed by** and another gifter's name. There is no button. Only the
  person who claimed an item can release it.

Click **Claim** to say you will buy it. Other gifters then see your name on
it. Click **Release** if you change your mind.

If two people click **Claim** at the same time, one wins. The other sees
*Someone else claimed this first.*

Anyone else who opens `/gifts` gets the same *not found* page as for an
address that does not exist. This includes owners, members and viewers
without the box ticked. The page does not tell them whether gift ideas exist.

### When an item leaves the wishlist

Your claim stays when the item leaves the wishlist. That happens when the
owner buys it, takes it off the wishlist, marks it private, or deletes it.
Such a claim moves to a group called **No longer on the wishlist** at the
bottom of the page, with a **Release** button.

If the item is now private or in Trash, the row has no title. It reads *An
item you claimed is no longer on the wishlist.* You can still release it.

If the library merges two duplicate items, a claim on the removed copy moves
to the kept one. If both had a claim, only the kept item's claim stays.

### One library at a time

The page shows the gift ideas of the library you are looking at. If you are a
gifter in more than one library, switch library to see another library's
ideas. See
[Libraries & members → Switching between libraries](libraries-and-sharing.md#switching-between-libraries).

### Turning it off

Gift ideas need the **Gift ideas** feature, which is on by default (Settings →
**Features**). It does nothing until an owner ticks a viewer's box. When a
server admin turns it off, the page and the boxes go away, and every claim is
kept for when it is turned on again.

## Price alerts

Shelf can watch the wishlist for price cuts. It checks the **publisher's list
price** through [ISBNdb](https://isbndb.com) — the same source as
[Valuation](stats-and-valuation.md#valuation-isbndb). That makes it good for
spotting reprints and publisher price cuts, and no use for used-market or
second-hand deals, which ISBNdb does not track.

It needs two things: an ISBNdb API key (Settings → Integrations →
**Collection Valuation**) and the **Price alerts** feature, which is on in
the Everything profile (Settings → **Features**). Until a key is saved, the
Features row says it needs an ISBNdb key.

Once a day Shelf looks up wishlisted books that have an ISBN, starting with
the ones it has never checked and then the ones it checked longest ago. It
checks at most **Books checked per night** of them (default 100), so a
larger wishlist is covered over several nights, and a book you have just
wishlisted is checked first. Lookups are paced to ISBNdb's rate limit.
Games, discs and music are not watched — there is no list-price source for
them.

When a book's price has fallen by at least the **drop threshold** (default
15%) since its last recorded price, it goes into a digest — one message per
night for all of a library's drops, like `Dune — $12.99 → $8.49 (−35%)`.
The digest goes to each owner and member of the library who has set their
own notification URL (Account menu → **Account** → **Notifications**). It
goes to the server-wide URL under Settings → Library → **Lending** only when
a server admin owns or is a member of the library. Viewers get no digest. It
uses the same ntfy or webhook format as [loan reminders](lending.md#reminders),
and is written in [its reader's language](lending.md#the-language-of-a-message).
On a server with more than one library, the title names the library, like
`Shelf · Riverside: 2 wishlist price drops`. Two people who saved the same URL
get one message. With no URL that applies, prices are still recorded, and
nothing is sent.

Owners and members also see each drop in [the notice bell](home.md#the-notice-bell)
for 14 days, with or without a URL. It goes sooner if the price rises again or
the book leaves the wishlist.

On a wishlisted book's page, a line under the title shows the latest price
and, if it has changed, the previous one: *List price $8.49 · was $12.99 on
2026-09-02*. If a later check found no price for the book, the latest price
is dated so it does not read as current: *List price $8.49 as of 2026-09-20*.

Both settings and the last check are in the **Price alerts** block on the
Collection Valuation card. The last check reads like *2026-10-01 02:40 UTC —
100 checked*; if ISBNdb did not answer some lookups it adds how many and why,
such as *1 checked, 1 failed (ISBNdb refused the API key)* — a refused key
stops that night's check at the first book. A book whose lookup failed is
checked again first next time — see
[Settings → Price alerts](settings.md#price-alerts). Price history is kept in
the database and is **not** included in a portable archive export — see
[Upgrading and backups](../upgrading-and-backups.md).

## Buy links

Shelf can show **Bookshop.org** and **Amazon** links that carry *your own*
affiliate tags, and an **Open Library** link that carries no tag at all. Shelf
earns nothing from any of them: the Bookshop.org and Amazon links pay you,
through your own affiliate accounts.

They appear in two places, and nowhere else:

- a **wishlisted book's page**, under the title;
- the **missing volumes** of a series, after **Check completeness** on the
  [Series](series.md#with-hardcover-connected) page, and on
  [the series' own page](series.md#a-series-own-page).

Owned items, Browse, share links and Store Mode never show them. Wishlisted
items that are not books — games, discs, music — get none.

**Open Library** comes first when it is on. It opens an Open Library search
for the book: by ISBN when the book has one, otherwise by title and authors.
Open Library does not hold every edition, so an ISBN search can come back
empty; search by title on the same page then. You buy from the book page's
**Buy** section, so any commission
goes to the Internet Archive, which runs Open Library, and not to you or to
Shelf. It is off until you tick it.

Bookshop.org comes next. It supports independent bookstores. A book with an
ISBN gets a link straight to its product page. A book without one gets a store
search on its title instead. A Bookshop.org search carries no affiliate id, so
it **pays nobody**. Missing series volumes have no ISBN in Shelf, so their
links are always searches.

Each set of links has a short line under it: one sentence for affiliate links
that carry your tags, and one for Open Library links.

To turn them on, enter a tag or tick **Open Library** in Settings → Library →
**Buy links** (see [Settings → Buy links](settings.md#buy-links)). Nothing
shows until you do, and a store whose tag is blank shows no link. The **Buy links** row in
Settings → Features turns the feature off entirely.

## Store Mode (offline)

<img src="../../screenshots/phone-store.png" width="300" alt="Store Mode on a phone: a scanned book is shown as Owned">

Standing in a shop with no signal and a stack of second-hand books, films or
games, you want one answer per barcode: *do I already have this?* Store Mode
gives it instantly, offline.

### How it works

Open **Store** in the nav (or `/store`) while online. Shelf caches the titles,
ISBNs and barcodes of the library you are looking at — owned and wishlist, every
type of item — on the device. From then on each scan answers from that cache,
until you [sign out](#signing-out):

| Verdict | Meaning |
|---|---|
| **Owned** | You have it. The card shows the title and, unless it is a book, what it is: *Blu-ray*, *CD*, *Video Game · PlayStation 5* |
| **On wishlist** | You wanted it — buy it |
| **Not in library** | New to you. A book is queued on the device; a [disc, a game or music](#discs-games-and-music) is not. If another of your libraries owns it, the card says so — see [More than one library](#more-than-one-library) |

The cache holds what you own and what you want. An item you track but
neither own nor want reads **Not in library** too, and scanning such a book
queues it like any unknown: on the next sync Shelf adds that existing item to
your wishlist instead of creating a new one.

When the device is online, the scan of an unknown book syncs at once. Shelf looks it up,
**adds it to your wishlist** (with metadata and cover), and the card changes
to Shelf's answer: **On wishlist** with the book's title and *Just added to your
wishlist*, or **Owned** if the
book was already on your shelf and the device's cache had not caught up yet.

Scans made offline wait in the queue and sync the next time you open the
page online, or when you tap **Sync now**. A long queue syncs in batches of
50, one after another, with no further taps. The queue is saved in the browser,
so you can close the tab and the scans are still there next time.

The exception is a browser that is out of storage or does not allow any. The
queue then shows *This browser could not save these scans. Keep this page open
until they sync.* The scans are safe while the page stays open. If you close or
reload it, sign out or switch library first, they are lost. Get back online and
let them sync, or tap **Sync now**. The line goes away once they have synced, or
once the browser can save them. In such a browser Store Mode still answers from
the list it fetched when you opened the page, but it may not have that list
the next time you open it offline.

A book's barcode the scanner misreads is kept too. If a queued code fails its
check digit it can't be looked up, so instead of dropping it Shelf saves a
wishlist row titled **Unreadable barcode — <code>** with no ISBN, and the sync
line says how many couldn't be read. Open that row later and type the right ISBN
into **Edit**.

### Discs, games and music

Scan a DVD, a Blu-ray, a CD, a record or a game, and Store Mode answers from the
same cache, with no signal.

- **An unknown one is only checked, not saved.** The card says *Not saved*, and
  nothing is queued or added to your wishlist.
- **A disc still waiting from an older version** of Shelf, which did queue it, is
  not added either. At the next sync it leaves the queue, and the page names its
  barcode: *Older scans that were not saved*. If the item is in Trash, the page says
  that. The line stays until you press **Dismiss** or scan something new. A row called *Not a book barcode (ISBN)*
  that an older version already made stays on your wishlist until you delete it.
- **A disc in Trash** that you do not have a second time gets *In Trash*. A viewer
  sees *Not in library* for it. With a connection, Shelf checks each time whether it
  was restored.
- **Not in library means this barcode.** The same film has another barcode as a
  DVD, as a Blu-ray and in another country. So a miss does not say that you do
  not have the film: [search your titles](#search-your-titles) for it.
- **A box set is one item with one barcode.** Shelf does not know which films
  are in the box, unless you added them as items of their own.
- *This barcode was not read correctly* means that a digit is wrong. Scan it
  again. Nothing is saved.
- **A magazine's barcode** is the same on every issue, so it gets no verdict.
  Search for its title.
- **A barcode of eight digits**, on small goods, gets no verdict either.
- An old American paperback can have a shop barcode in place of an ISBN, and
  other books can share it. Look at the title on the card.

If you scan an unknown disc while online and the cache is more than five minutes
old, Store Mode fetches it again and corrects the card. So an item that somebody
at home has just added is found too.

If you are a **viewer** of the library, unknown books are only checked too: only a
member or an owner can add to the wishlist.

### Search your titles

Type a title or an author in **Search your titles**. The search works with no
signal and shows what each item is and whether you own it: *Heat*, *DVD ·
Owned*. Use it for another edition of a film, and for a film you put on your
wishlist from a title search, because that one has no barcode.

Every word you type must start a word of the title or the author. Capitals,
accents and punctuation do not matter. The list shows ten items at most, first
the item with exactly that title, then the ones you own. The search covers the
library you are looking at, not your other libraries, and it does not know items
that you neither own nor want.

### Used prices

Store Mode can link to eBay's list of **sold** items, so that you can see what a
used one really sold for. The links are off until a server admin picks an eBay site
under [Settings → Library → Used price links](settings.md#used-price-links). They
then stand under every result, for books too:

- **eBay sold, by barcode** searches for the barcode you scanned. Many sellers leave
  the barcode out, so this list can be empty for a disc that sells every day.
- **eBay sold, by title** is beside it when Shelf knows the title. It is also under
  the title search, for the words you typed there, such as `heat blu-ray`. A title
  alone finds every edition, so add the format to the words when it matters.

Read the prices with care. The list has items in every condition, new ones
included, and postage may be extra. Shelf shows no price and does not say what is
a good one.

The links need a connection, but not to your Shelf: your phone opens eBay itself.
Without one, the page says *These links need a connection.* Nothing is sent until
you open a link. eBay then gets the barcode or the words, and it may ask you to
sign in. The links earn nothing for anyone here.

A server admin can add other shops as a
[custom link](settings.md#custom-links) that uses `{barcode}` and nothing else.
After you change either setting, open the store page once online.

### Installing it as an app

On the store page use the browser's **Add to Home Screen**. Shelf then launches
full-screen like a native app.

The app opens Store. To open Home, Browse or Scan instead, change **Installed
app opens on** on your [Account page](users-and-roles.md#the-account-page). If
you are signed out, the app asks you to sign in first and then opens that page.

Store is the only page that works with no connection, so without one the app
always opens Store, whatever you chose. For that, you must have opened Store
online on this device. After you [sign out](#signing-out) and in again, open it
online once more.

**If you installed the app before this setting existed**, it opens Store until
the browser picks up the change:

- **Chrome on a computer** does this by itself within about a day, after you
  close the app.
- **On a phone**, if the app still opens Store after that, remove it from the
  Home Screen and add it again. First open Store online so that any queued
  scans are sent, because removing the app can delete what it stored on the
  phone. Open Store online once in the new app too.

### The one requirement

Offline support uses a service worker, which browsers only run on an origin
they trust. `localhost` always qualifies; your server over LAN HTTPS does not
until you either trust Shelf's self-signed certificate on the phone or put a
real certificate in front of it. Both are covered in
[HTTPS & reverse proxy](../https-and-reverse-proxy.md). Until then Store
Mode still works — just not with the signal off.

### Keeping the cache fresh

The cache refreshes each time you open Store Mode online. Scanned a box of
books at home this morning? Open the store page once before you leave.

**After you upgrade from a version whose Store Mode knew only books**, do that
once too. Until then the card of a disc says *This device has no list of your
discs, games and music yet*, and books work as before.

A large library fits: 35,000 items take about 2.5 million characters, and most
browsers allow about 5 million. If the list does not fit, the page still answers
from it while it stays open, but offline it may have only an older list, or none.

Only Store fills the list and sends queued scans. If your installed app opens
on another page, open Store now and then while online.

### Signing out

**Sign out** removes the offline list from the device, so the next person to
use it cannot read your titles. Scans you have not sent yet stay in the queue,
unless the page says the browser [could not save them](#how-it-works).
After you sign in again, open the store page once while online. That fills the
list, and Store Mode works offline again.

A session that ends by itself keeps the list, so Store Mode still answers in
the shop.

### More than one library

The cache and the queue belong to a library. Store Mode answers for the
library you are looking at, and a scan is queued for the library it was made
in.

- **Switching library replaces the cache.** The device keeps one library's
  data at a time, for one user. After you switch, open the store page online
  once so it can fetch the new library's data before you go offline.
- **A queued scan waits for its library.** If you queue scans in one library
  and then switch to another, those scans do not sync into the library you
  are looking at now. The sync line says *These scans were made in another
  library. Switch to it to sync them.* Switch back, open the store page, and
  they sync. Scans from the library you are looking at still sync as normal.
- **Your other libraries are noted on a miss.** If you belong to other
  libraries, the cache also holds which of them own a book, a disc or a game — by
  library name only, with no titles. Offline, a **Not in library** scan of
  something another of your libraries owns adds *Also in Grandma's Books*, naming
  every such library. A book is still queued for your wishlist here, because
  owning it there does not put it on this shelf. Other libraries' private items never
  count. This part of the cache refreshes with the rest of it. If the device
  runs out of storage, Shelf drops the note to make room for your own library's
  cache or for a queued scan.
- Two people who share one phone each get their own cache: signing in as
  someone else does not show them your titles, and
  [signing out](#signing-out) removes them from the phone.

# Users & roles

Shelf is multi-user from the first install. Each person has their own login.
What they can do depends on two things: their **role in each library** they
belong to, and whether their account is a **server admin**. A child can have
a reading history without a login of their own, as a [reader](#readers) that
an adult records for.

A server can hold one library or several. Creating libraries, inviting
people, switching and leaving are on their own page:
[Libraries & members](libraries-and-sharing.md).

## Library roles

Each role belongs to one library, and Shelf uses your role in the library you
are looking at. Someone can own one library and only view another.

| Role | Can |
|---|---|
| **Owner** | Everything a member can, plus: the library's members, invites and name (account menu → **Sharing**); locations, borrowers and tags (rename, scope, delete) in Settings; the owner-only Browse bulk actions (Move, Change type, Set status, wishlist, Set series, Set language); **find and merge duplicate records**; CSV import and the portable archive; public share links; the maintenance sweeps (retry covers, backfill synopses, fetch missing series, re-run values); **delete permanently and empty expired Trash**; delete an audit; add a guardian to any [reader](#readers), and adopt or delete a reader that has none |
| **Member** | Add / edit items, delete them to Trash and restore them from Trash, all scan modes, covers, lend and return, approve or decline [borrow requests](lending.md#borrow-requests), apply tags (one item or a Browse selection), [mark items private](#private-items) (one item or a Browse selection), record which discs and tapes are [digitized](items.md#digitization) (one item or a Browse selection), add [readers](#readers) and record for the ones they guard |
| **Viewer** | Browse, search, Series, Stats, Store Mode, set their own status (read, watched, played), reads, rating and [journal](journal.md) on an item, set their own [reading goal](stats-and-valuation.md#reading-goal), keep their own [Up Next list](home.md#your-up-next-list) and [saved searches](browse-and-search.md#saved-searches), [ask to borrow](lending.md#borrow-requests) an item, export CSV (without the items in Trash). A viewer never sees an item marked [private](#private-items) |

Before libraries existed, Shelf had one global role per account. An upgrade
maps each account's old role onto the first library:

| Old role | Role in the first library |
|---|---|
| Admin | **Owner**, and the account is also a **server admin** |
| Editor | **Member** |
| Viewer | **Viewer** |

Cover controls — **Find cover**, **Upload**, **Remove cover**, **Retry
cover** — are for members and owners; a viewer doesn't see them on the item
page at all. The same goes for **Lend** / **Check in** and **Push to
Hardcover** on the item page, the Series page's rename, merge and disband
actions, and Discover's add-to-wishlist buttons: viewers get the read-only
view of each, with the loan context and the Series list still shown. In
place of **Lend**, a viewer sees **Request to borrow** on an item the library
owns and has not lent out, while Lending is on.

**Trash** (account menu → Library) is for members and owners. Both can
restore; only an owner sees **Delete permanently**, **Empty expired** and the
banner that says when Trash holds rows past the retention window. Viewers
cannot delete, so they have no Trash.

An owner can also let a viewer see the library's wishlist as **gift ideas**
and claim presents, without the owner ever seeing the claims. See
[Libraries & members → Gift ideas](libraries-and-sharing.md#gift-ideas).

Once a library has an owner, it always keeps at least one. Shelf refuses to
demote, remove or delete its last one. A new library has no owner until
someone accepts its owner invite.

## Private items

An owner or member can hide an item from the library's viewers. On the item's
edit page, set **Who can see this item** to **Owners and members only**. To
mark many items at once, select them in Browse and use **Visibility** in the
bulk bar. Set it back to **Everyone in this library** to show the item again.

A private item is hidden from:

- the library's viewers;
- [public share links](sharing.md);
- [API tokens](#the-account-page), whoever made the token. An owner's token
  does not see it either;
- searches and scans made from another library, whoever makes them. An owner
  of both libraries sees it only after switching to its library. See
  [Libraries & members → What your other libraries show](libraries-and-sharing.md#what-your-other-libraries-show).

Owners and members see a private item everywhere they see other items in its
library. The item page and the Browse card and row show a **Private** badge.

For a viewer, the item does not exist. It is missing from Browse, search,
Series, Stats, Store Mode, CSV export and the API, and every count a viewer
sees leaves it out. Its item page sends the viewer to Browse, the same as a
deleted item does, and its cover does not load.

Every item starts as visible to everyone in its library. Scanning, adding,
every import other than the portable archive, and the Audiobookshelf, Komga,
Kavita and RomM syncs never make an item private. An owner or member does, by hand,
and an owner's portable archive import does when the archive marks the item
private.
**The portable archive records which items are private**, so a library moved
to a new server with one keeps them private, and an import never makes a
private item visible. CSV export does not record it: a library moved with a
CSV arrives with every item visible. See
[Import & export → Portable archive](import-and-export.md#portable-archive).

What marking an item private does **not** hide:

- **Names that belong to the library.** A tag name, a location name, a
  watched series and its Upcoming releases, or a periodical's publication
  title can still show to a viewer when only private items use it. The item itself
  stays hidden.
- **Stored library totals.** The value history on Stats is a library total
  that Shelf stores, and it includes private items. A series' Hardcover counts
  on the Series page are stored for the library too: a viewer sees the numbers
  an owner's or member's **Check completeness** wrote. A viewer can still
  check a series, but their check does not change the stored counts or the
  stored book list. On a series' own page the labels on that list follow
  what you can see, so a private item you cannot see reads **Missing**.
- **Copies already on a device.** Store Mode keeps an offline copy of the
  catalog. A device that fetched it while the item was visible keeps the item
  until its next refresh. A Store Mode result already on screen keeps the
  title until the page reloads.
- **Notifications.** The reminder and alert loops read the whole library, so
  a loan reminder, price alert or release alert can name a private item.
  Shelf chooses personal URLs only from the library's owners and members: a
  price or release digest goes to each of their own URLs, and a loan reminder
  to the lender's own URL only while the lender is an owner or member of that
  library. The shared server-wide URL gets a library's notifications only
  when a server admin is an owner or member of that library. Server admins
  manage that URL, and who can read the ntfy topic or webhook behind it is up
  to that destination — on a server with several server admins, one who is
  not in the library may still read it.
- **The badge's reach.** Only the item page and Browse show the **Private**
  badge. Home, Series, Stats, Duplicates and Trash show a private item to
  owners and members with no badge.

## Readers

A **reader** is someone in a library who has a reading history but no
sign-in: a child who is read to, or who reads alone but has no account. A
reader has only a nickname, 1 to 40 characters. The adults who look after a
reader are its **guardians**. They record the reader's reading for them, and
they are the only people who see it.

**Where readers live.** Account menu → **Readers** opens the library's
Readers page, for owners and members. An owner also finds the same
**Readers** card on the [Sharing page](libraries-and-sharing.md#readers),
under Members. The card lists each reader of the library you are looking at
with the names of its guardians. A viewer has no Readers page.

**Creating a reader.** Any owner or member can add a reader: type its name
and click **Add reader**. You become its first guardian. A reader belongs to
the one library it was made in, as a viewer there, and to no other.

**Guardians.**

- A guardian can rename the reader, add and remove guardians, promote the
  reader to an account, and delete it.
- **Add a guardian** from the reader's row, picking from the library's
  owners and members who are not already its guardians. A viewer cannot be a
  guardian. An existing guardian can add one, and so can an owner of the
  library.
- **Remove a guardian** from the same row. Any guardian can remove another,
  or themselves. **Remove** shows only while the reader has more than one
  guardian: a reader always keeps at least one.
- Creating, renaming, promoting, deleting or adopting a reader, and removing
  yourself as a guardian, reload the page, so the account menu and the
  banner show the change. Adding or removing someone else updates the card
  where it is. A mistake you can fix, such as an empty name or a taken
  username, shows on the card under what you typed.
- **An owner who is not a guardian sees the reader's name and its
  guardians, and nothing of its reading.** An owner can make themselves a
  guardian, and then sees everything a guardian sees. It happens in the
  open: their name joins the reader's list of guardians, where the other
  guardians see it.
- **A guardian who leaves the library**, is removed from it, or whose account
  is deleted, stops being a guardian at once. A reader whose last guardian
  goes this way is kept, with all its history, and its row says **No
  guardian**. An owner can then **Adopt** it, which makes the owner its
  guardian, or **Delete** it. Shelf never deletes a reader on its own.
- A guardian whose role is lowered to viewer is still a guardian and can
  still read as the reader, but cannot manage it until an owner raises the
  role again.

### Recording a finish for a reader

When you read a book to a child, you do not need to switch to them. On the
book's page, open **Record a finish**, tick yourself and the reader, and press
**Record**. Each of you gets the read in your own history. See
[Items → Status](items.md#whats-on-the-page). For anything else, such as a
rating or a journal entry, read as the reader.

### Reading as

A guardian records everything else for a reader by **reading as** them. Open the account
menu: under **Reading as** it lists the readers you guard in the library you
are looking at. Pick one, and Shelf opens Home as that reader. From then on, Shelf shows and records that reader's
reading in place of yours: mark a book read, rate it, add a read or a journal
entry, change the Up Next list or the reading goal, and it is the reader's.
**Record a finish** is the exception: it offers the same people as before, and
records for whoever is ticked.
Home, Stats, the wrap-up, the Journal page and Up Next show the reader's.
The [next volume](series.md#your-next-volume) on each series card and page follows the
reader's progress. Adding it to Up Next puts it on the reader's list.

While you read as someone, a banner at the top of every page in Shelf's
normal layout says *Reading as* and their name, with **Back to me**. Click
it, or **Back to me** in the account menu, to be yourself again. Store Mode,
which has a layout of its own, shows no banner.
The account menu shows the **Reading as** group only to someone who guards a
reader in the library they are looking at.

**Everything else stays yours.** Your role decides what you can do, not the
reader's: an owner reading as a child can still do everything an owner can,
and still sees the library's [private items](#private-items). Loans you make,
share links and invites you create, borrow requests you ask for or decide,
Shelf Fill sessions, your saved searches and your gift claims are all yours.
So is the whole [Account page](#the-account-page): your profile, password,
tokens, Hardcover account, Audiobookshelf key, notification URL and app start
page. **Check for finished books** on the Account page imports into your own
history even while the banner names a reader.

- **Hardcover is yours, so it is left out.** While you read as a reader,
  nothing is sent to your Hardcover account: a status change syncs nothing,
  and **Push to Hardcover** on the item page and the **Import Library from
  Hardcover** and **Export to Hardcover** panels (Account page and Settings)
  are hidden. Shelf refuses them if you try anyway, saying *Switch back to
  yourself to do this.*
- **The portable archive follows the reader.** An owner who exports a
  [portable archive](import-and-export.md#portable-archive) while reading as a
  reader gets the reader's reads and journal entries in it, and none of
  their own. An import made while reading as a reader gives the archive's
  reads to that reader, and its preview names them. A preview made for one
  person cannot be imported as another: Shelf says *This plan was previewed
  for a different person. Preview it again.*

**How long it lasts.** Reading as lasts until you click **Back to me**, sign
out, sign in again or switch library, and usually until you close the
browser. It applies to every tab of that browser. A tab drawn for the other
person reloads when you come back to it, so it shows the right one, and says why.
Two pages stay as they are, say so, and let you save after you switch back: the item edit
form once you have changed something in it, and the page of an item or a series while there
is text in its tag field. Other text you had typed and not saved is lost, so save it before
you switch in another tab.

If you change something on a page drawn for the other person anyway, Shelf saves
nothing and says so. See [A page left open in another tab](#a-page-left-open-in-another-tab).
The same happens to a page left open for a reader when you stop being their
guardian. Downloading a portable archive from such a Settings page opens a page
that says nothing was done, with a link back into Shelf.

### Promoting a reader

When a reader is ready for an account of their own, a guardian promotes it:
open **Give *name* their own sign-in** on the reader's row, choose a username
(2 to 64 characters) and a password (at least 8), and click **Promote**. The reader becomes an ordinary account, with every read,
journal entry, rating, goal and Up Next list it had. Books read together keep
counting toward its goal and Stats, unless that was turned off. It stays a viewer in its
library, and an owner can change that role as for anyone. It has no guardians
any more, and nobody can read as it: the person signs in for themselves.
Give them the username and password you chose. They can change the password
on their [Account page](#the-account-page).

### Deleting a reader

A guardian can delete a reader, and so can an owner when the reader has no
guardian. Deleting a reader deletes its whole reading history: its status
and dates, ratings, reads, journal entries, reading goals and Up Next list.
It cannot be undone. A server admin can also delete a reader from Settings →
**Users**.

A library that holds a reader cannot be deleted, even though its Members
list names no one: delete the reader first. See
[Libraries & members → Creating a library](libraries-and-sharing.md#creating-a-library).

### What a reader cannot do

A reader has no credentials, so:

- it cannot sign in, with a password, through your proxy, or with an API
  token. Shelf answers any attempt as it answers an unknown username;
- it cannot hold an API token, and has no Hardcover account,
  Audiobookshelf key or notification URL;
- a server admin cannot reset its password or make it a server admin;
  promoting it is the only way to give it a sign-in;
- it cannot move to another library. Delete it and create it again there,
  or promote it and invite the new account;
- it is never listed among a library's members, and an owner cannot change
  its role or remove it as a member;
- it does not travel in a portable archive. Only its history does, in an
  export made while reading as it. See
  [Upgrading & backups → Portable archive](../upgrading-and-backups.md#3-portable-archive).

## Server admins

**Server admin** is a flag on an account, not a library role. It covers the
duties that belong to the whole server:

- Settings that are not about one library's catalog: collection display,
  navigation, game platforms, lending, buy links, copy labels, the
  public address and Trash retention;
- every integration's server credentials (Audiobookshelf, the Hardcover
  metadata token, Komga, Kavita, RomM, the metadata providers, vision), the
  Audiobookshelf, Komga, Kavita and RomM syncs, and the Hardcover sync schedule. Each
  person's own Hardcover account, Audiobookshelf key and notification URL are
  theirs, on the
  [Account page](#the-account-page);
- **Features**, the feature switches;
- the version page and the optional [update check](settings.md#updates), with its
  card on Home;
- **Backup & Restore**;
- accounts and libraries (Settings → **Users**), and every user's API tokens;
- **Logs**.

Being a server admin gives no access to a library's items. A server admin sees
a library's catalog only if they belong to it, with the role they have there.

The account created in the setup wizard is a server admin and the owner of
the first library. There must always be at least one server admin.

## Managing users

Settings → **Users** (server admin) lists every account, with the libraries
each one belongs to and the role in each. A [reader](#readers) is listed too,
with **Reader (no sign-in)** in place of a username. Its row has no
**Server admin** box and no **Reset PW**, only **Delete**, which deletes the
reader and its reading history. From here a server admin can:

- **Add User** — username, optional display name, initial password, and the
  library and role (Owner, Member or Viewer) the new account starts in. The
  library defaults to the one you are looking at.
- tick or untick **Server admin**. The change signs that person out of every
  device. Shelf refuses to remove the flag from the last server admin. If you
  untick your own, your other devices are signed out but this one stays signed
  in, and the page reloads without the server-admin cards.
- **Reset PW** — set a new password for someone.
- **Delete** a user. This removes them from every library they are in. Shelf
  refuses when they are the last owner of a library, or the last server admin,
  and you cannot delete your own account. Deleting a user doesn't touch any
  catalog: an item stays in its library whoever added it. It does delete
  that user's API tokens, their reading status, dates, ratings, history, journal entries, Up Next lists and saved searches, and their
  saved Hardcover token, Audiobookshelf key and notification URL, the borrow requests they
  made, and their [gift claims](wishlist-and-store-mode.md#gift-ideas). Loans they made stay, with no lender recorded. A loan to them stays
  too, under the borrower's name, with no account linked. If the person is
  using Shelf at that moment, their next click takes them to the sign-in
  page, as when a session expires. A save they had already sent is refused
  the same way, with nothing half-saved.

**Sign-in by your proxy.** When an authenticating proxy (Authelia,
Authentik) signs people in, it names each person in a header, and Shelf signs
them in as the account with that username, ignoring case. That account is an
ordinary account: its libraries and roles come from its memberships, as after
a password sign-in. Shelf never creates an account from the header, so create
it here first, with the username the proxy sends. A server admin is signed in
by the header only when the server sets `SHELF_PROXY_AUTH_ADMINS`; otherwise
a server admin signs in directly on Shelf's own port. Through the proxy, an
invite link never creates an account: create the account here, then the person
opens the invite and accepts it. See
[Sign-in by your proxy](../https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik).

A person's **role in a library** is not changed here. The library's owner
changes it on that library's **Sharing** page. To give an existing account
access to another library, an owner of that library sends them an invite. See
[Libraries & members](libraries-and-sharing.md).

The **Libraries** card on the same tab lists every library with its member and
owner counts, and creates new ones. The **API tokens** card lists every user's
tokens, the library each one reads and which ones can make changes, and a server admin can revoke any of
them — the way to stop a leaked token without its owner.

Every user changes their **own** display name, password, language, theme and app start
page on the [Account page](#the-account-page), from the account menu in the nav. The
menu's trigger shows your name and the library you are looking at, and the panel opens with your name and your role in that library,
so it is always clear which account and which library you are in. Its entries
are **Account** (the Account page), **Libraries**,
[**Borrowing**](lending.md#the-borrowing-page) (your own borrow requests and
loans, while Lending is on), [**Readers**](#readers) (owners and members),
**Sharing** (owners only), **Keyboard
Shortcuts**, a **Library** group (Trash, Labels, Audits and Borrow requests
for members and owners, Duplicates for owners), **Administration**
(**Settings** for owners and server admins, **Logs** for server admins) and
**Sign out**. When you belong to more than one library, the menu also lists
the others under **Switch library**. When you guard a reader in the library
you are looking at, it lists them under **Reading as** (see
[Reading as](#reading-as)).

**Settings** shows each person only the cards they can use. An owner who is
not a server admin sees the library's own cards; a server admin sees the
server-wide ones. See [Configuration → The Settings page](../configuration.md#the-settings-page).

## The Account page

Account menu → **Account** opens your own page, for every role. What you set here
is yours, not a library's. One switch, **Share what you have finished**, is set
for each library you belong to.

- **Profile** — display name, language and theme. Your role in the library you are
  looking at is shown, but an owner changes it on the Sharing page.
  **Language** is used for the pages you see and for the notifications sent to
  your own URL. On **Automatic**, pages follow your browser, and notifications
  are in [the server's language](lending.md#the-language-of-a-message).
  **Theme** is **Automatic**, **Light** or **Dark**. Automatic is the default
  and follows your device's own setting; a pick of Light or Dark is saved with
  your account and goes with you to every device. Pages you see before you sign
  in, and [share links](sharing.md), always follow the device. While you
  [read as a reader](#readers), the theme stays yours. Another tab that is open
  changes when you load it again. With no network,
  [Store Mode](wishlist-and-store-mode.md) has the theme you had when you last
  opened it online; on Automatic it follows the device there too.
  **Installed app opens on** sets the page Shelf opens on when you launch it as
  an [installed app](wishlist-and-store-mode.md#installing-it-as-an-app):
  **Store** (the default), **Home**, **Browse** or **Scan**. Scan needs an
  owner or member, and Store needs the Store Mode feature on. The choice
  follows your account, not the device. If your chosen page is not open to you
  in the library you are looking at, the app opens Store instead, or Home when
  Store Mode is off. Your choice is kept.
- **Password** — change your own.
- **Share what you have finished** — one box for each of your libraries, off until
  you tick it. It shows your name to that library's owners and members on the
  items you have finished. See
  [Libraries & members → Share what you have finished](libraries-and-sharing.md#share-what-you-have-finished).
- **API tokens** — with the API tokens feature on. See below.
- **Hardcover** — your own Hardcover API token, with **Test**, **Save** and
  **Remove**. Reading-status sync, **Push to Hardcover**, and Hardcover import
  and export run on this account. A token with a space or a line break in it is refused, apart from the
  space after `Bearer` at its beginning.
  While the Hardcover feature is off, the section says so and has no **Test**;
  you can still save a token for later. You can switch to another Hardcover
  account by saving its token. The first time you push, import or export, or
  change the status of a linked book, under the new account, Shelf drops your
  links to the old account's library and to its reads, in every library you
  belong to. On your
  next push or export, Shelf finds each book in the new account's library and
  links it again, so no book is added twice. See
  [Integrations → Hardcover](integrations.md#hardcover).
- **Hardcover import and export** — for owners and members, with the
  Hardcover feature on. **Import from Hardcover** and **Export to Hardcover**
  work on the library you are looking at, with your own token. Owners also
  find them on the Hardcover card in Settings.
- **Audiobookshelf** — your own Audiobookshelf API key, with **Test**, **Save**
  and **Remove**, for every role. The section shows once a server admin has set
  up the Audiobookshelf address. **Check for finished books** lists the books
  you finished there, and you choose which to add to your reading history. If
  the server's address changes, the section asks for your key again. While the
  Audiobookshelf sync feature is off, the section says so and has no **Test**
  and no check; you can still save a key for later. See
  [Integrations → Import your finished books](integrations.md#import-your-finished-books).
- **Notifications** — your own ntfy topic or webhook URL, with **Test**,
  **Save** and **Remove**. Overdue reminders for the loans you make go here,
  and so do the price-drop and new-release digests and the new borrow
  requests of every library you own or are a member of. The answer to a
  borrow request you made comes here too, and never to the server-wide URL.
  Only an owner or member of some library sees this section: a viewer cannot
  lend. A person who is a viewer everywhere sees the answer to a request on
  their Borrowing page instead. Messages are in the language you picked under
  **Profile**. While Lending is off, the section says no reminders are sent. See [Lending → Reminders](lending.md#reminders).

The Hardcover token, the Audiobookshelf key and the notification URL are
stored encrypted and are never shown again after you save them.

With the API tokens feature on, the Account page also has an **API tokens**
section, for every role. A token lets a dashboard, a script or an app read
`/api/v1/`. It works for the library you were looking at when you made it, and
it is shown once, when you create it. A token never sees an item marked
[private](#private-items), even when an owner or member made it.

A token is read-only, as a **viewer**, unless you tick **Allow changes** when
you make it. Only owners and members have that box. An app with such a token
can scan items into the library, move them, lend them and take them back. It cannot
delete items or change settings. The list of tokens says **can make changes**
beside the name of such a token. If you lose the member or owner role in the library, the token
stops making changes and can still read, and the list no longer says so.

A password or role change does not end a token; revoke it from
the same section. A token stops working if you leave its library. See
[Homelab integration](../homelab-integration.md).

## Sessions

Login sets an HTTP-only cookie (marked `Secure` whenever you reached Shelf over
HTTPS) with a 7-day JWT that refreshes while
you're active, so a device you use regularly stays logged in.
Login attempts are rate-limited per IP.

**Sign out**, in the account menu, ends the session on this device only. It
also removes the [Store Mode](wishlist-and-store-mode.md#signing-out) offline
list from the device. Scans you have not sent yet stay, unless Store Mode says
the browser could not save them. After you sign out,
the browser's Back button does not show your library's pages.

To end every session, change your password. Your other devices are signed out,
and the one you use to change it stays signed in. Restoring a database backup
signs every device out.

A sign-in by your proxy sets no session cookie. Shelf reads the proxy's
header on every request instead, so signing out of the proxy signs you out of
Shelf at once. **Sign out** in Shelf clears its cookies and the offline list,
but does not end the proxy's session: the next page you open signs you in again.

A role change takes effect on your next click, with no sign-out. So does
being removed from a library.

## A page left open in another tab

All tabs of a browser share one sign-in and one library. If someone else signs in
in another tab, or you switch library or [read as someone else](#reading-as) there,
a page that was already open still belongs to the person and the library it was
opened for.

Shelf refuses every change you make on such a page, so nothing is saved under the
wrong name or in the wrong library. The page stays, with what you typed, and says
*This page is open for another person or library. Nothing was saved. Reload the
page to go on as you are now.* A sync, the Hardcover import and export, and a sweep
such as **Retry Missing Covers** say *Nothing was started.* instead. A star or a
list you changed can still show your new choice, but it was not saved.

You can go on in two ways:

- **As you are now.** Copy any text you want to keep, reload the page and make the
  change again.
- **As before.** In another tab, sign in as the person the page was opened for, and
  switch back to the same library. If you were reading as someone, switch to them
  again too. Then come back and save. You do not need to reload the page.

**If you are signed out**, the item edit form, the tags of an item and most forms in
Settings keep the page and your text as well, and say *You are signed out. Sign in and try again.*
Sign in in another tab as the same person, then come back and save. Some other
controls take you to the sign-in page instead, and text you typed on that page is
lost.

**If your role was lowered** while the page was open, Shelf changes nothing and says so:

- The item edit form, the tags of an item or a series, and the synopsis of a series
  keep the page and your text.
- A camera scan says it on the camera's own card.
- The buttons for several items on Browse say *Shelf did not allow it.* Your
  selection stays.
- Most other buttons, and a typed scan, take you to Home, which says *Your role in this
  library no longer allows this. Nothing was changed.* or, for a server admin's setting,
  *Your account no longer allows this.*

A few things work differently:

- **Switch library**, **Reading as**, **Back to me** and **Sign out** work from such
  a page too.
- Searching and opening pages are not refused, and neither are most downloads. They
  show what the person who is signed in now can see.
- Scan and Shelf Fill also keep a list of the codes that were not sent. While
  a code is in it, the message leaves out the advice to reload. See
  [Scans that were not sent](scanning.md#scans-that-were-not-sent).
- If the person or the library changes at the very moment you save, some forms open
  a page that says nothing was done, with a link back into Shelf. What you typed is
  then lost. The item edit form keeps the page and your text then too.
- Store Mode has [its own rule for several libraries](wishlist-and-store-mode.md#more-than-one-library).

## The log viewer

![The log viewer, with filters for level and module](../../screenshots/logs.png)

**Logs** — in the account menu under your name, beside Settings (server
admin) — tails Shelf's application log in the browser:
auth events (logins, failures, role changes, people joining a library), sync
runs, metadata and cover lookups, errors. Handy for "why didn't that cover
load" without touching `docker compose logs`. Tick **Auto-refresh** to update the
list every 10 seconds without losing your place or what you are typing; it is off
again after **Filter** or a page change.

## What's per-user today

Your login, display name, password, language, theme, app start page and API tokens,
your Hardcover account, Audiobookshelf key and notification URL, and which
libraries you belong to.

Inside a library, your **reading status, start and finish dates, rating and
reading history** are your own, and so is your
[reading goal](stats-and-valuation.md#reading-goal). When you mark a book read or rate it, the
other members still see their own status and rating for it. Browse's status
and rating filters, its status counts, Stats, wrap-ups and the API all show
yours, and Browse's bulk **Set status** sets yours only.

Your [journal entries](journal.md), your
[Up Next list](home.md#your-up-next-list) and your
[saved searches](browse-and-search.md#saved-searches) are yours alone too,
whatever your role. Nobody else in
the library sees them, and neither does a share link or an API token, your own
included. A server admin can reach them only in a database backup, as with
every personal row.

A [reader](#readers) has all of the reading state above as its own: status,
dates, rating, history, goal, journal and Up Next list. Its guardians see and
change it by [reading as](#reading-as) the reader, and nobody else sees it,
an owner who is not a guardian included. Everything outside reading stays the
guardian's own while they read as a reader: their login and Account page,
their Hardcover account, Audiobookshelf key and notification URL, their saved
searches and gift claims, and the loans, invites, share links and Shelf Fill
sessions they make.

Everything else in a library is shared by its members: the items, their
copies, tags, the wishlist, locations, loans and series. The one exception is
an item marked [private](#private-items): its library's viewers do not see
it. A [gift claim](wishlist-and-store-mode.md#gift-ideas) is the other way
round: only the library's gifters see it, and its owners and members never
do.

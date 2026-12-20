# Users & roles

Shelf is multi-user from the first install. Each person has their own login.
What they can do depends on two things: their **role in each library** they
belong to, and whether their account is a **server admin**.

A server can hold one library or several. Creating libraries, inviting
people, switching and leaving are on their own page:
[Libraries & members](libraries-and-sharing.md).

## Library roles

Each role belongs to one library, and Shelf uses your role in the library you
are looking at. Someone can own one library and only view another.

| Role | Can |
|---|---|
| **Owner** | Everything a member can, plus: the library's members, invites and name (account menu → **Sharing**); locations, borrowers and tags (rename, scope, delete) in Settings; the owner-only Browse bulk actions (Move, Change type, Set status, wishlist, Set series, Set language); **find and merge duplicate records**; CSV import and the portable archive; public share links; the maintenance sweeps (retry covers, backfill synopses, re-run values); **delete permanently and empty expired Trash**; delete an audit |
| **Member** | Add / edit items, delete them to Trash and restore them from Trash, all scan modes, covers, lend and return, approve or decline [borrow requests](lending.md#borrow-requests), apply tags (one item or a Browse selection), [mark items private](#private-items) (one item or a Browse selection), record which discs and tapes are [digitized](items.md#digitization) (one item or a Browse selection) |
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
every import other than the portable archive, and the Audiobookshelf, Komga
and RomM syncs never make an item private. An owner or member does, by hand,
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

## Server admins

**Server admin** is a flag on an account, not a library role. It covers the
duties that belong to the whole server:

- Settings that are not about one library's catalog: collection display,
  navigation, game platforms, lending, buy links, copy labels, the
  public address and Trash retention;
- every integration's server credentials (Audiobookshelf, the Hardcover
  metadata token, Komga, RomM, the metadata providers, vision), the
  Audiobookshelf, Komga and RomM syncs, and the Hardcover sync schedule. Each
  person's own Hardcover account, Audiobookshelf key and notification URL are
  theirs, on the
  [Account page](#the-account-page);
- **Features**, the feature switches;
- **Backup & Restore**;
- accounts and libraries (Settings → **Users**), and every user's API tokens;
- **Logs**.

Being a server admin gives no access to a library's items. A server admin sees
a library's catalog only if they belong to it, with the role they have there.

The account created in the setup wizard is a server admin and the owner of
the first library. There must always be at least one server admin.

## Managing users

Settings → **Users** (server admin) lists every account, with the libraries
each one belongs to and the role in each. From here a server admin can:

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
tokens and the library each one reads, and a server admin can revoke any of
them — the way to stop a leaked token without its owner.

Every user changes their **own** display name, password, language and app start
page on the [Account page](#the-account-page), from the account menu in the nav. The
menu's trigger shows your name and the library you are looking at, and the panel opens with your name and your role in that library,
so it is always clear which account and which library you are in. Its entries
are **Account** (the Account page), **Libraries**,
[**Borrowing**](lending.md#the-borrowing-page) (your own borrow requests and
loans, while Lending is on), **Sharing** (owners only), **Keyboard
Shortcuts**, a **Library** group (Trash, Labels, Audits and Borrow requests
for members and owners, Duplicates for owners), **Administration**
(**Settings** for owners and server admins, **Logs** for server admins) and
**Sign out**. When you belong to more than one library, the menu also lists
the others under **Switch library**.

**Settings** shows each person only the cards they can use. An owner who is
not a server admin sees the library's own cards; a server admin sees the
server-wide ones. See [Configuration → The Settings page](../configuration.md#the-settings-page).

## The Account page

Account menu → **Account** opens your own page, for every role. Nothing on it
belongs to a library.

- **Profile** — display name and language. Your role in the library you are
  looking at is shown, but an owner changes it on the Sharing page.
  **Installed app opens on** sets the page Shelf opens on when you launch it as
  an [installed app](wishlist-and-store-mode.md#installing-it-as-an-app):
  **Store** (the default), **Home**, **Browse** or **Scan**. Scan needs an
  owner or member, and Store needs the Store Mode feature on. The choice
  follows your account, not the device. If your chosen page is not open to you
  in the library you are looking at, the app opens Store instead, or Home when
  Store Mode is off. Your choice is kept.
- **Password** — change your own.
- **API tokens** — with the API tokens feature on. See below.
- **Hardcover** — your own Hardcover API token, with **Test**, **Save** and
  **Remove**. Reading-status sync, **Push to Hardcover**, and Hardcover import
  and export run on this account. A token with a line break in it is refused.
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
  their Borrowing page instead. While Lending is off, the section says no reminders are sent. See [Lending → Reminders](lending.md#reminders).

The Hardcover token, the Audiobookshelf key and the notification URL are
stored encrypted and are never shown again after you save them.

With the API tokens feature on, the Account page also has an **API tokens**
section, for every role. A token lets a dashboard or script read `/api/v1/`. It
is read-only, it never acts above **viewer** whatever your role, it reads only
the library you were looking at when you made it, and it is shown once, when
you create it. A token never sees an item marked
[private](#private-items), even when an owner or member made it. A password
or role change does not end a token; revoke it from
the same section. A token stops working if you leave its library. See
[Homelab integration](../homelab-integration.md).

## Sessions

Login sets an HTTP-only cookie (marked `Secure` whenever you reached Shelf over
HTTPS) with a 7-day JWT that refreshes while
you're active, so a device you use regularly stays logged in.
Login attempts are rate-limited per IP.

**Sign out**, in the account menu, ends the session on this device only. It
also removes the [Store Mode](wishlist-and-store-mode.md#signing-out) offline
list from the device. Scans you have not sent yet stay. After you sign out,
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

## The log viewer

**Logs** — in the account menu under your name, beside Settings (server
admin) — tails Shelf's application log in the browser:
auth events (logins, failures, role changes, people joining a library), sync
runs, metadata and cover lookups, errors. Handy for "why didn't that cover
load" without touching `docker compose logs`.

## What's per-user today

Your login, display name, password, language, app start page and API tokens,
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

Everything else in a library is shared by its members: the items, their
copies, tags, the wishlist, locations, loans and series. The one exception is
an item marked [private](#private-items): its library's viewers do not see
it. A [gift claim](wishlist-and-store-mode.md#gift-ideas) is the other way
round: only the library's gifters see it, and its owners and members never
do.

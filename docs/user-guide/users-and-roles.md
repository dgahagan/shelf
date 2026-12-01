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
| **Member** | Add / edit items, delete them to Trash and restore them from Trash, all scan modes, covers, lend and return, apply tags (one item or a Browse selection) |
| **Viewer** | Browse, search, Series, Stats, Store Mode, set their own status on an item (read, watched, played), export CSV (without the items in Trash) |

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
view of each, with the loan context and the Series list still shown.

**Trash** (account menu → Library) is for members and owners. Both can
restore; only an owner sees **Delete permanently**, **Empty expired** and the
banner that says when Trash holds rows past the retention window. Viewers
cannot delete, so they have no Trash.

Every library always has at least one owner. Shelf refuses to demote, remove
or delete its last one.

## Server admins

**Server admin** is a flag on an account, not a library role. It covers the
duties that belong to the whole server:

- Settings that are not about one library's catalog: collection display,
  navigation, game platforms, lending, buy links, copy labels and Trash
  retention;
- every integration's server credentials (Audiobookshelf, the Hardcover
  metadata token, Komga, RomM, the metadata providers, vision), the
  Audiobookshelf, Komga and RomM syncs, and the Hardcover sync schedule. Each
  person's own Hardcover account and notification URL are theirs, on the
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
  that user's API tokens, their reading status, dates and history, and their
  saved Hardcover token and notification URL. Loans they made stay, with no
  lender recorded.

A person's **role in a library** is not changed here. The library's owner
changes it on that library's **Sharing** page. To give an existing account
access to another library, an owner of that library sends them an invite. See
[Libraries & members](libraries-and-sharing.md).

The **Libraries** card on the same tab lists every library with its member and
owner counts, and creates new ones. The **API tokens** card lists every user's
tokens and the library each one reads, and a server admin can revoke any of
them — the way to stop a leaked token without its owner.

Every user changes their **own** display name, password and language on the
[Account page](#the-account-page), from the account menu in the nav. The
menu's trigger shows your name and the library you are looking at, and the panel opens with your name and your role in that library,
so it is always clear which account and which library you are in. Its entries
are **Account** (the Account page), **Libraries**, **Sharing** (owners
only), **Keyboard Shortcuts**, a **Library** group (Trash, Labels and Audits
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
- **Password** — change your own.
- **API tokens** — with the API tokens feature on. See below.
- **Hardcover** — your own Hardcover API token, with **Test**, **Save** and
  **Remove**. Reading-status sync, **Push to Hardcover**, and Hardcover import
  and export run on this account. A token with a line break in it is refused.
  While the Hardcover feature is off, the section says so and has no **Test**;
  you can still save a token for later. See
  [Integrations → Hardcover](integrations.md#hardcover).
- **Hardcover import and export** — for owners and members, with the
  Hardcover feature on. **Import from Hardcover** and **Export to Hardcover**
  work on the library you are looking at, with your own token. Owners also
  find them on the Hardcover card in Settings.
- **Notifications** — your own ntfy topic or webhook URL, with **Test**,
  **Save** and **Remove**. Overdue reminders for the loans you make go here.
  Only an owner or member of some library sees this section: a viewer cannot
  lend. While Lending is off, the section says no reminders are sent. See [Lending → Reminders](lending.md#reminders).

The Hardcover token and the notification URL are stored encrypted and are
never shown again after you save them.

With the API tokens feature on, the Account page also has an **API tokens**
section, for every role. A token lets a dashboard or script read `/api/v1/`. It
is read-only, it never acts above **viewer** whatever your role, it reads only
the library you were looking at when you made it, and it is shown once, when
you create it. A password or role change does not end a token; revoke it from
the same section. A token stops working if you leave its library. See
[Homelab integration](../homelab-integration.md).

## Sessions

Login sets an HTTP-only cookie (marked `Secure` whenever you reached Shelf over
HTTPS) with a 7-day JWT that refreshes while
you're active, so a device you use regularly stays logged in. **Log out**
from the account menu; to force every device out, change your password.
Restoring a database backup also signs every device out.
Login attempts are rate-limited per IP.

A role change takes effect on your next click, with no sign-out. So does
being removed from a library.

## The log viewer

**Logs** — in the account menu under your name, beside Settings (server
admin) — tails Shelf's application log in the browser:
auth events (logins, failures, role changes, people joining a library), sync
runs, metadata and cover lookups, errors. Handy for "why didn't that cover
load" without touching `docker compose logs`.

## What's per-user today

Your login, display name, password, language and API tokens, your Hardcover
account and notification URL, and which libraries you belong to.

Inside a library, your **reading status, start and finish dates, and reading
history** are your own. When you mark a book read, the other members still
see their own status for it. Browse's status filter and counts, Stats,
wrap-ups and the API all show yours, and Browse's bulk **Set status** sets
yours only.

Everything else in a library is shared by its members: the items, their
copies, tags, the wishlist, locations, loans and series.

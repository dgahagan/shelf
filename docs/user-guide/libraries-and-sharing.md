# Libraries & members

One Shelf server can hold several **libraries**. Each library is a complete,
separate catalog: its own items, copies, locations, tags, borrowers, loans,
series, share links and Trash. A person sees only the libraries they are a
member of, and in each one they have a role.

A server with one library works the way Shelf always has. Nothing on this page
changes until someone creates a second library or invites a person.

> **Two things are called "Sharing".** The **Sharing** page in the account
> menu, described here, decides *who is in* a library. The **Sharing** card
> under Settings → Data makes *public read-only links* that need no login. See
> [Sharing (public links)](sharing.md) for those.

## The three roles

A role belongs to one library. The same person can be an owner of one library
and a viewer of another.

| Role | Can |
|---|---|
| **Owner** | Everything a member can do, plus manage the library's members, invites and name, and the library's own cards in Settings. See [Users & roles](users-and-roles.md) for the full list |
| **Member** | Add and edit items, scan, lend, approve or decline borrow requests, delete to Trash and restore, mark items private, and add [readers](#readers) |
| **Viewer** | Look, but not change the catalog: Browse, search, Series, Stats, Store Mode's verdicts, export CSV, set their own status (read, watched, played) and rating on an item, set their own [reading goal](stats-and-valuation.md#reading-goal), keep their own [Up Next list](home.md#your-up-next-list) and [saved searches](browse-and-search.md#saved-searches), and [ask to borrow](lending.md#borrow-requests) an item. An owner can also let a viewer see [gift ideas](#gift-ideas). A viewer does not see items marked private |

A viewer's request to borrow goes to the library's owners and members, who
approve or decline it. They see the viewer's display name and note, and
nothing else about them. See [Lending → Borrow requests](lending.md#borrow-requests).

An owner or member can mark an item **Owners and members only**. The
library's viewers, its [public share links](sharing.md) and every API token
then do not see it, and it never shows in a search or a scan made from
[another library](#what-your-other-libraries-show). If you trust someone with your private items, make them a
member. See [Users & roles → Private items](users-and-roles.md#private-items).

Once a library has an owner, it always has at least one. Shelf refuses a
change that would leave it with none. A new library has no owner until
someone accepts its owner invite (see [Creating a library](#creating-a-library)).

**Server admin** is not a library role. It is a separate flag on an account,
for the duties that belong to the whole server: accounts, integrations,
backups, logs and server-wide settings. It gives no access to any library's
items. See [Users & roles → Server admins](users-and-roles.md#server-admins).

## Creating a library

Only a server admin can create a library. In Settings → **Users** →
**Libraries**, type a name and click **Create library**.

Shelf answers with an **owner invite link**. Copy it now: it is shown once.
Send it to the person who will run the new library. Creating a library does
not make you a member of it. To run it yourself, open the link while you are
signed in and click **Accept**.

A lost or expired owner link is not the end. While the library has no owner,
its row on the **Libraries** card has a **New owner link** button. Click it
and Shelf shows a new owner link, once, the same way. The old link stops
working at that moment: it shows the same page as a revoked one. Once
someone accepts an owner link, the button goes. From then on the library's
owners invite people from its **Sharing** page.

A server admin can also **Delete** a library that has no members and no
items. Items in the library's Trash count, so empty its Trash first. The
button shows only on a row with no members. A [reader](#readers) counts as a
member here, though the card's member count and the Members list leave it
out: while the library holds a reader, Shelf refuses with *… has members*.
Delete the reader first, from the library's Readers card or from Settings →
**Users**. Shelf asks you to confirm, and
deleting cannot be undone: the library's locations, tags, borrowers, share
links and other records go with it, and so do its unused invites. The first
library can never be deleted. Shelf keeps it as the default home for new data.

If an Audiobookshelf library was set to sync into a library you delete, it
stops syncing. Its row in Settings → **Integrations** → Audiobookshelf Sync
then shows its target picker again, so you can point it at another library
and save.

The first library is made by the setup wizard, which asks for its name
(**Library** if you leave the field blank). An owner can rename a library on
its **Sharing** page.

## Inviting people

An owner opens the account menu (your name, top right) → **Sharing**. The page
has four parts: the library's name, its **Members**, its
[**Readers**](#readers), and its **Invite links**.

To invite someone:

1. Under **Invite links**, pick the role they will get: Owner, Member or
   Viewer.
2. Optionally type a **Label** (up to 100 characters), such as the person's
   name, so you can tell your invites apart.
3. Set **Expires in (days)**: 1 to 7. The default is 7.
4. Click **Create invite**, then **Copy link**, and send the link to the
   person by any channel you like. Shelf sends no email.

The link is shown **once**, when you create it. Shelf keeps only a hash of
it, so no screen can show it again. If you lose it, revoke the invite and
create a new one.

Each link works **once**. The list shows every invite nobody has used yet,
with its role, its label and when it expires. An invite that has expired
stays in the list, marked expired, until you **Revoke** it. A library can
hold at most 25 unused invites, expired ones included.

### Opening an invite link

What the person sees depends on whether they are signed in:

- **Not signed in:** a form to create an account. When they submit it, they
  have an account and are a member of the library. If they already have an
  account, they sign in first and then open the link again.
- **Signed in:** the library's name, the role they are invited as, and an
  **Accept** button.
- **Already a member:** a note that says so. The link is not used up.

When your server signs people in through a reverse proxy (see
[Sign-in by your proxy](../https-and-reverse-proxy.md#sign-in-by-your-proxy-authelia-authentik)),
a link opened through the proxy never shows the form. An admin creates the
account first. Then the person signs in at the proxy and opens the link to
accept.

After they join, Shelf opens the library they just joined.

A link that was used, has expired or was revoked shows one page: *This invite
link is no longer valid.* The page does not say which of those it was.

Treat an invite link like a password while it is unused: whoever opens it
first gets the role. Shelf keeps the link out of its logs.

## Members

The **Members** list on the Sharing page shows everyone who signs in to the
library, with their role. [Readers](#readers) are not members and are listed
on their own card. An owner can:

- **Change a role** with the role picker on the person's row. If you make
  yourself a member or a viewer, the Sharing page closes for you, because it
  is for owners.
- **Remove** a person from the library. Their account stays, and so do the
  items they added: an item stays in its library whoever added it. If you
  remove yourself, Shelf takes you to the Libraries page.

Shelf refuses to demote or remove the library's last owner. Make someone else
an owner first.

### Gift ideas

A viewer's row also has a **Can see gift ideas** box. Tick it to let that
viewer see the library's wishlist as gift ideas and claim items. You never see
their claims. See [Wishlist & Store Mode → Gift ideas](wishlist-and-store-mode.md#gift-ideas).

- The box is on **viewer** rows only. An owner or member would see the claims
  on their own wishlist, so they cannot have it.
- **Untick** the box to take the page away from that viewer. Their claims are
  kept, and other gifters still see them. Tick the box again and the viewer
  sees their claims as before.
- **Changing the role** away from viewer clears the box. Changing it back to
  viewer does not tick it again.
- The box shows only while the **Gift ideas** feature is on (Settings →
  **Features**). It is on by default.

### Readers

A **reader** has a reading history in this library but no sign-in, such as a
child you read to. Its **guardians**, owners or members of the library,
record its reading by *reading as* it, or with **Record a finish** on a
book's page, and they are the only people who see that reading. See [Users & roles → Readers](users-and-roles.md#readers) for
the whole of it.

The **Readers** card lists each reader of the library with the names of its
guardians. It is on the Sharing page for owners, and on its own page,
account menu → **Readers**, for owners and members, so a member can look
after a reader without the Sharing page. A viewer sees neither.

- **Add reader** — any owner or member, with a nickname of 1 to 40
  characters. You become its first guardian.
- **Rename**, **add a guardian**, **remove a guardian**, **Promote** to an
  account, and **Delete** — a reader's guardians. An owner can also add a
  guardian, themselves included.
- A reader whose last guardian left the library shows **No guardian**, with
  **Adopt** and **Delete** for an owner.

An owner who is not a guardian sees the reader's name and guardians, and none
of its reading. Removing a member from the library also ends their
guardianship of its readers.

## Switching between libraries

The account menu shows the library you are looking at, under your name. When
you belong to more than one, the menu lists the others under **Switch
library**. Pick one and Shelf opens it.

Everything you do applies to the library you are looking at: scans add items
to it, Browse lists its items, Stats counts it. Shelf remembers the choice in
this browser. A different browser or device opens the oldest library you
belong to until you switch there too. Switching library also ends
[reading as](users-and-roles.md#reading-as) a reader: a reader belongs to one
library.

The switch applies to every tab of the browser. A page left open in another tab
still belongs to the library it was opened for. Shelf saves no change you make
there, and the page says so and keeps what you typed. Reload it to go on in the
library you switched to, or switch back and save. See
[A page left open in another tab](users-and-roles.md#a-page-left-open-in-another-tab).

Five things look into your other libraries without switching. Three only
read. **Borrowing** also lets you cancel a request of your own, and importing
your finished books from Audiobookshelf adds to your own reading history.
See [What your other libraries show](#what-your-other-libraries-show).

## What your other libraries show

When you belong to more than one library, Shelf shows a little of the others
from the one you are looking at:

- **Browse search.** Tick **Search all my libraries**, and a search also
  lists matching items from each of your other libraries. See
  [Browse & search](browse-and-search.md#searching-all-your-libraries).
- **Scanning.** A scan card says *Also in* and names another of your
  libraries that owns the same barcode. See
  [Scanning](scanning.md#also-in-another-library).
- **Store Mode.** Its offline cache holds which of your other libraries own
  a book with an ISBN, by library name only — no titles, no private items.
  A *Not in library* scan of such a book says *Also in* and names them. See
  [Wishlist & Store Mode](wishlist-and-store-mode.md#more-than-one-library).
- **Borrowing.** Account menu → **Borrowing** lists your own borrow requests
  and the loans to you in every library you belong to, the one you are
  looking at included. See [Lending → The Borrowing page](lending.md#the-borrowing-page).
- **Your finished Audiobookshelf books.** **Check for finished books** on your
  Account page looks for them in every library you belong to. Each line shows
  the title, the library's name and your own dates. Importing one changes only
  your own history and status for that item. See
  [Integrations → Import your finished books](integrations.md#import-your-finished-books).

In search and scans, Shelf shows only the **title, author and type** of an
item another library **owns**, and the library's name. No cover, location,
loan, tag, note, rating or link crosses over, and nothing is changed there.
Store Mode carries less: only the ISBNs another library owns and that
library's name, never a title.
The Borrowing page shows the title and authors of an item you asked for or
have on loan, with the dates, the status and the library's reply. It never
shows a cover, location, link or another person's name. Cancelling your own
pending request is the one change it makes in another library. To see more,
switch to that library.

**A private item never crosses**, whatever your role in its library. An owner
of both libraries does not see it from the other one either, and the
Borrowing page leaves it out even in a library you own. To import a finish for
a private item, switch to its library first.

So when you share a library with someone, and they also belong to a library of
their own, they can see these few facts about your library's items from
theirs: in their search, in their scans, in their Store Mode cache, on
their Borrowing page for their own requests and loans, and in the list of
books they finished in Audiobookshelf. They see nothing
that they could not already see by switching to your library. A person outside your library
sees nothing of it, and neither does a server admin who is not a member. A
[public share link](sharing.md) and an API token read one library only.

## The Libraries page

Account menu → **Libraries** lists every library you belong to, with your role
in each. From here you can **Switch** to one, or **Leave** one.

Leaving removes you from that library. You can join it again only with a new
invite. The last owner of a library cannot leave it. Leaving also ends your
guardianship of the library's [readers](#readers); a joined-again member is
not their guardian until someone adds them.

## No library

A person whose last membership was removed can still sign in, but every page
says *You are not in any library yet. Ask an owner for an invite.* They can
sign out, and they can open an invite link. This applies to a server admin
too: a server admin who is in no library sees this page until an owner invites
them back.

A page that was already open when the membership ended stays on the screen. When
you next rate, scan or save something there, it says *You no longer have access
here. Shelf refused this request. Reload the page to see why.* After a reload you
see the message above.

## What stays server-wide

Some things are shared by every library on the server, and only a server admin
changes them: the settings in Settings → Library that are not about one
library's catalog (display, navigation, game platforms, lending, buy links,
copy labels, the public address and Trash retention), every integration's server credentials, the
feature switches in Settings → **Features**, backups, and accounts.

The server-wide notification URL on the Lending card is one of these, but it
does not hear from every library. It gets a library's overdue reminders,
price and release digests and new borrow requests only when a server admin
owns or is a member of that library. It never gets the answer to a borrow
request: that goes only to the requester's own URL. Each owner and member
gets their libraries' digests at their own URL instead. See [Lending → Reminders](lending.md#reminders).

The Audiobookshelf connection is server-wide too. A server admin chooses, on
the Audiobookshelf Sync card, which Shelf library each Audiobookshelf library
fills; one not yet chosen fills the first Shelf library created on the server.
Its items arrive in that one Shelf library only and are not shared with the
others. Each reader's own Audiobookshelf key is separate and theirs alone. See
[Integrations → Audiobookshelf](integrations.md#audiobookshelf).

## What is yours, and what is the library's

Your **reading status, start and finish dates, rating, reading history,
[journal entries](journal.md), [reading goal](stats-and-valuation.md#reading-goal),
[Up Next list](home.md#your-up-next-list) and
[saved searches](browse-and-search.md#saved-searches)** are your own. Marking a book read or rating it
changes it for you only; each other member keeps their own status and rating
for the same book, and nobody else ever sees your journal, your
Up Next list or your saved searches. Nobody sees what you have finished either,
unless you [choose to share it](#share-what-you-have-finished). You have one Up Next list and one set of
saved searches in each library you belong to. Your Hardcover account, your
Audiobookshelf key and your notification URL are yours too, set on your
[Account page](users-and-roles.md#the-account-page).

A [reader](#readers) has the same reading state as its own, and only its
guardians see it, by reading as the reader. While they do, everything that is
not reading stays theirs. See
[Users & roles → Reading as](users-and-roles.md#reading-as).

### Share what you have finished

You can choose to let a library see which of its items you have finished. On your
[Account page](users-and-roles.md#the-account-page), tick the library under
**Share what you have finished**. The item page then says "Finished by" with
your name, next to anyone else who chose to share. As an owner or member
you see your own name there too.

- It is off until you turn it on, for each library on its own. Nobody can turn
  it on for you, server admins included.
- **Your name follows your status.** It shows on every item in that library
  whose status is **Read**, **Watched** or **Played** for you. Change the status
  to anything else and your name is gone from that item, also while you read a
  book again. Finish it again and your name is back.
- **It covers the past.** Your name also appears on items you finished before you
  ticked the box, and on finishes that an import or a scheduled Hardcover sync
  brings in.
- **If you used Shelf before version 0.103.0, check your statuses first.** That
  upgrade gave every member a copy of the library's statuses, so an item can be
  Read for you that you never marked yourself.
- Only that library's owners and members see the names, and people who join it
  later see them too. Viewers can share, but do not see names. Share links and
  API tokens never show them.
- Your rating, dates, journal and Up Next list stay private, and so does an
  item you are still reading or gave up on. But somebody who looks at an item
  often can guess when you finished it. Only not sharing prevents that.
- Untick the box and your name is gone from every item in that library. A page
  that is already open keeps it until it is loaded again.
- Leaving a library turns it off there. If you join again, it starts off.
- Restoring a database backup turns it off for everyone, in every library.
  Whoever wants it ticks the box again.
- A [reader](#readers) without a sign-in has no such switch, so a child's name
  never appears.

A missing name says nothing: that person may not have finished the item, or may
not share it.

**Tags, the wishlist** and the rest of the catalog belong to the library:
every member sees the same ones. A
[private item](users-and-roles.md#private-items) is the one exception: owners
and members see it, and viewers do not. A
[gift claim](wishlist-and-store-mode.md#gift-ideas) on a wishlist item is the
other way round: only the library's gifters see it, never its owners or
members. See
[Users & roles → What's per-user today](users-and-roles.md#whats-per-user-today).

# Lending

Shelf tracks who has what, nags you when it's late, and keeps the history. It
also notes [what you borrowed](#what-you-borrowed) from somebody else.
A viewer of your library can also ask to borrow an item, and you approve or
decline the request.

![Scan in Lend mode: two books lent to one borrower](../../screenshots/scan-lend.png)

Lending can be turned off in Settings → **Features**. While it is off, your
loans, borrowers and borrow requests are kept and overdue reminders pause. The
item page's Lending panel and its **Request to borrow** control, the
**Loaned**, **Overdue** and **Borrowed** badges, the **Borrowed** box on the edit
form, Home's **Lent out** tile, Browse's **Lent
Out** and **Borrowed** filters, its bulk **Borrowed from** and **Due back**, and the **Borrow requests** and **Borrowing** pages disappear,
and Scan offers no **Lend** or **Return** mode. The **Borrowers** card in
Settings still lists names, but cannot add or remove them. Turning it back on
picks up where you left off.

## Borrowers

Settings → Library → **Borrowers** (owners): add the people you lend to, by
name. A borrower with an item still out cannot be removed: check the item in
first. Removing a borrower also deletes their past loan records, and Shelf
asks before it does.

A borrower can stand for a person with a Shelf account. Such a borrower is
made only one way: when you approve a borrow request, Shelf uses the
requester's linked borrower, or creates one named after their display name.
The Borrowers card marks it **Shelf account**. **An existing borrower is never
linked to an account by its name.** If you already lend to a "Sam" by hand,
approving the request of the account *Sam* creates a second borrower,
`Sam (2)`, and the old Sam's loans stay where they are. Every loan to a linked
borrower, however you recorded it, shows on that person's
[Borrowing page](#the-borrowing-page). If the account is deleted, the
borrower and its loans stay, as a plain name.

## Lend and return

On **Scan**, switch to **Lend**, pick the borrower, optionally set a due date,
and scan each item. Switch to **Return** and scan to check back in. No
scanner handy? The item page has **Lend** / **Check in** buttons too, and
**Change date** sets a new due date while the item is out, or none.

## What you borrowed

For a book from a friend or a public library. It is in your catalogue, but it is
not yours.

**Note it.** Add the item as usual, open its edit form and tick **Borrowed**. That
unticks **I own this item**: an item cannot be both. **Borrowed from** takes a
name, and suggests the ones you used before. **Due back** takes a date. Both may
stay empty. The loan starts on the day you save it.

**Several at once.** Select the items in [Browse](browse-and-search.md#bulk-editing),
fill in **Borrowed from**, **Due back** or both, and press **Apply**:

- **A name** starts a loan for each item that is not borrowed yet. Items you own are
  left alone. After a visit to the library you probably scanned the books in, so they
  count as yours: tick **I do not own them** as well, and that is corrected too. The
  message says how many items no longer count as yours. An item that you lent to
  somebody stays yours and is left alone.
- **A date alone** moves the date of the loans that are open, for example after a
  renewal. It starts no loan.
- An item that is borrowed from somebody else keeps its lender and its date.
- An empty field changes nothing. To remove a date, use **Change date**.

The message says what was left alone and why, and stays until you close it. Those
items stay selected, and the name and the date stay filled in for the next **Apply**.

**To undo I do not own them**, open the edit form of each item and tick **I own this
item**. The loan then ends and stays in the list **Borrowed before**. Copies and
locations are as they were, unless you pressed **Returned** in the meantime. There is no bulk action for it.

**If it is on your wishlist**, do not scan it. Open it from the wishlist and tick
**Borrowed**, and it stays on the list. An Add scan means that you bought it, so it
would leave the wishlist. If you scanned it already, press **Borrowed, not bought?** on
the scan card. It opens the edit form: tick **Borrowed**, and **On my wishlist** if you
still want the book.

**See it.** Browse marks the item **Borrowed**, and **Bring back** once the due date
has passed. The **Borrowed** filter shows only these items. Its page says from whom it is, since when, and when it is due.
Account menu → **Borrowing** lists everything this library borrowed, the first due
date on top. Every member of the library can see that list, viewers too, but not
the lines of [private items](users-and-roles.md#private-items). Only owners and
members can change it.

**Change the date.** Press **Change date** on the item's page or on the Borrowing
page, for example after a renewal. An empty date means no due date.

**Bring it back.** Press **Returned**, or untick **Borrowed** in the edit form. The
item stays in your catalogue with its reading history. It loses its location,
because it is no longer on your shelf, so an [audit](audits.md) does not look for
it there. If it has several copies, all of them lose their location, and Shelf asks
first. A copy that went to Trash or left during the loan loses it too. The page keeps
the old loan under **Borrowed before**. If you ticked the box by mistake, press **It was never borrowed** instead: the loan is deleted and
the location stays.

**Be reminded.** Shelf can send a message before the due date, and every day after
it. See [Reminders](#reminders). The [notice bell](home.md#the-notice-bell) shows it
too.

**If you buy it**, tick **I own this item**. The loan ends today, and the location
stays. A CSV import that marks the item as owned does the same.

**Nothing makes it yours by itself.** While it is borrowed, an Add scan and Shelf
Fill leave it borrowed, also when it is on your wishlist, and the result names the
lender. Shelf Fill still gives it its place on the shelf. It is not in the
valuation, not in the owned numbers of the statistics, not on a share page of your
collection, and Store Mode does not call it yours.

Two records that are both borrowed cannot be merged: return one first. Merging a
borrowed record with one you own keeps the loan open, because the copy still has to
go back. Shelf refuses that in two cases, because later it could not tell the borrowed
copy from yours:

- The borrowed record has a copy of its own, also one that went to Trash or left during
  the loan.
- The borrowed record has only a location, and yours has neither a copy nor a location.

Press **Returned** first. The merged item then
still lists the returned copy, without a location; you can remove it there.

**In Trash**, the item leaves the Borrowing page, the reminders and the notice bell. The
[Trash](items.md#trash) page marks it and says from whom it is, because it still has to go
back. Restore it, and the loan is back with its reminders.

The [portable archive](import-and-export.md) carries these loans, but not who recorded
them. After an import their reminders go to the server-wide URL. The CSV export does not
carry them. A database backup carries everything.

## Borrow requests

### Asking to borrow

A **viewer** of a library can ask to borrow one of its items. Owners and
members lend directly, so they get **Lend** instead. On the item page, the
Lending panel has a **Note (optional)** field and a **Request to borrow**
button. The note can be up to 500 characters. After you send it, the panel
says *Your request was sent.*, and then *You asked to borrow this on
\<date\>.* with a link to your requests. Asking again while the request is
pending changes nothing.

You can ask only for an item that the library **owns** and that is **not on
loan**. A wishlist item, or one that is lent out, has no button; if it was
lent out while your page was open, Shelf says *This item is not available to
borrow right now.* An item marked
[private](users-and-roles.md#private-items) is not shown to a viewer, so it
cannot be asked for.

You ask from inside the library: switch to it first. The results that
[Search all my libraries](libraries-and-sharing.md#what-your-other-libraries-show)
shows from your other libraries have no request button, because no link to
an item crosses between libraries.

The library's owners and members see your **display name** (your username if
you have none) and your note. The library's other viewers do not see your
request.

### The Borrow requests page

Account menu → **Library** → **Borrow requests** (owners and members) lists
the requests waiting in the library you are looking at, newest first: the
item, who asked, when, and their note. The menu entry shows a count of them,
and the item page shows *1 pending request* with a link here.

- **Approve** records the loan at once: lent by you, to the requester's
  linked borrower, due in 2 weeks, 1 week or 1 month, or with no due date
  (pick it beside the button; the default is 2 weeks). From then on it is an
  ordinary loan: the **Loaned** badge, **Check in**, overdue reminders to you
  as the lender, and the API's loan list all see it.
- **Decline** clears the request. You can add a reply of up to 500
  characters; the requester sees it on their Borrowing page.

Shelf checks again when you approve. It refuses, and leaves the request
pending, when the item is already on loan (approve when it comes back), is in
Trash (restore it first), has been made private (make it visible first), is
no longer owned, or when the requester has left the library (decline the
request to clear it). It also refuses your own request: if you asked as a
viewer and are now a member, another owner or member approves it.

Approving one request leaves the other requests for the same item pending.
They cannot be approved until the item is returned.

**What the count means.** It counts pending requests that you can act on. A
request for an item that is already lent out stays in the list.

**Hiding an item declines its requests.** When an item is made
[private](users-and-roles.md#private-items) (from its edit page, the Browse
**Visibility** action, an archive import, or a merge whose kept record
becomes private) or is moved to Trash, Shelf declines every pending request
for it at once, with no reply. The requester gets the usual decision message,
which names no item: `an item — declined`, or `<N> requests declined` when
one change declined several of their requests in that library. Restoring the item from Trash, or
making it visible again, does not reopen these requests. The person can ask
again.

Under the pending list, **Recently decided** shows the last 10 requests that
were approved, declined or cancelled, with any reply.

### The Borrowing page

Account menu → **Borrowing** starts with what the library you are looking at
[borrowed from somebody else](#what-you-borrowed). Below that is your own side. It
lists, for every library you belong to, the one you are looking at included:

- **Your requests** — every pending one, then your 20 most recent decided
  ones in that library, each with its status: *Pending*, *Approved, on loan* with the due date,
  *Returned*, *Declined* with the library's reply, or *Cancelled*. An
  approved request whose loan record was deleted reads *Approved*.
  **Cancel request** withdraws a pending one, in any of your libraries,
  without switching.
- **On loan to you** — the open loans to a borrower linked to your account,
  with the date lent, the due date and an **Overdue** mark.

These two lists show the item's title and authors, the library's name, the dates,
the status and the reply, and nothing else: no cover, location, link, or
other person's name. A private item does not appear, even in a library you
own. The one exception is a request declined because its item was hidden: it
stays, marked *Declined*, with *An item no longer shown* in place of the
title. When you leave a library, its rows leave this page; the loan stays in
that library's records.

The menu shows **Borrowing** when you belong to more than one library, or are
a viewer of the library you are looking at. An owner or member of only one
library sees it once they have a request or a linked borrower there, or while the
library has something borrowed.

### Request notifications

Shelf sends a message when someone asks, and when a request is decided. Both
use the same ntfy or webhook URLs and formats as the
[reminders below](#reminders):

- **A new request** goes to each owner and member of the library who has
  their own URL, and to the server-wide URL only when a server admin owns or
  is a member of the library. The title is `Shelf: borrow request`
  (`Shelf · <library>: borrow request` on a server with more than one
  library), and the message reads `<item> — requested by <name>`. The note
  is not in the message. Asking again while a request is pending sends
  nothing.
- **A decision** goes to the requester's own URL, and only there: never to
  the server-wide URL. The message reads `<item> — approved, due <date>`,
  `<item> — approved, no due date`, `<item> — declined`, or
  `<item> — declined: <reply>`. A request declined because its item was
  hidden reads `an item — declined`, and several declined by one change
  send one message, `<N> requests declined`. Only an owner or member of some library can
  save a URL, so a person who is a viewer everywhere sees the answer on the
  Borrowing page instead.

A cancelled request sends nothing. A message that cannot be sent never
undoes the request or the approval. These texts are the English ones; each
message is written in [its reader's language](#the-language-of-a-message).

## Seeing what's out

- Browse → **Lent out** filter.
- The item page shows borrower and date.
- Overdue items carry a red badge. "Overdue" means past the due date, or —
  for loans with no due date — older than the **Overdue after** threshold
  in Settings → Library → Lending (default 28 days; 0 disables; at most
  36,500). A loan due today is not overdue yet. "Today" is the day in the
  server's time zone, which is UTC unless you set
  [`TZ`](../configuration.md#environment-variables).
- **Borrow requests** shows what people have asked for, and **Borrowing**
  shows each person what is on loan to them.

## Reminders

Shelf can send a message about these loans:

- **Due soon**, what you lent and what you [borrowed](#what-you-borrowed): from
  three days before the due date. **Remind before the due date (days)** in
  Settings → Library → Lending changes the number, for the whole server; 0 turns it
  off, 60 is the most. Each due date is announced **once**. After **Change date**
  the new date is announced again. A loan made today is announced tomorrow at the
  earliest.
- **Overdue**, what you lent and what you borrowed: every day until it is back. A
  borrowed item without a due date is never overdue.

All of them come in one message a day. It puts what you lent and what you borrowed,
due soon and overdue, under separate headings. If it only has overdue items that you
lent, it is a plain list. No loan message is sent before 08:00 in the server's
time zone, which is UTC unless you set
[`TZ`](../configuration.md#environment-variables).

Reminders go to **the person who recorded the loan** (who lent the item, or ticked
**Borrowed**), when they have their
own notification URL. Otherwise they go to the server-wide URL, but only for
a library that a server admin owns or is a member of:

- **Your own URL** — Account menu → **Account** → **Notifications**. Any
  owner or member can set one; a viewer cannot lend, so the section is not
  shown to them. The loans you make, from the item page, Scan's **Lend**
  mode or by approving a borrow request, are recorded as yours, and their
  reminders come to you.
- **The server-wide URL** — Settings → Library → **Lending** → Notification
  URL (server admin). It gets every loan, due soon or overdue, lent or borrowed,
  that no person's URL takes:
  loans recorded by somebody who has no URL of their own, who is no longer
  an owner or member of that library, or whose account was
  deleted, and **loans made before the upgrade that added per-person
  reminders**, which have nobody recorded. Loans brought in by a portable
  archive have none either. It gets them only when **a server admin owns or
  is a member of that loan's library**. A server admin who is a viewer of the
  library, or not in it, does not count.

A loan with neither route is in no digest. It still shows its **Overdue**
badge, appears under Browse → **Lent out**, and is counted in
[the notice bell](home.md#the-notice-bell) of every owner and member. To get its reminders, the
person who lent it can set their own URL, or a server admin can join the
library as an owner or member. A loan with no lender recorded has only the
server-wide route.

Reminders go to the lender, not the borrower. A person who borrowed through a
request sees an overdue loan marked on their Borrowing page.

Each overdue loan is in one digest at most. Both URLs take the same two
formats:

- **ntfy** — a topic URL like `https://ntfy.sh/my-shelf` (self-hosted ntfy
  works too). You'll get a push notification on your phone.
- **Webhook (JSON)** — POSTs `{title, message}` to any URL: Home Assistant,
  Discord/Slack via a relay, n8n. The two field names never change. Their
  values are text for a person, in the [language of its reader](#the-language-of-a-message).

**Send test** (**Test** on the Account page) fires one immediately. Once
set, a daily digest lists the loans for that URL; each URL gets at
most one a day, and only when there is something to say. Both URLs are stored
encrypted (an ntfy topic is effectively a secret) and are never shown again
after you save them.

When Shelf refuses to save the **Lending** card, the reason is directly above
**Save**, nothing is saved, and what you typed stays, the URL included.

When they are on, each library's wishlist
[price-drop digest](wishlist-and-store-mode.md#price-alerts) and
[release-radar digest](series.md#watching-for-new-volumes) use the same URLs.
Every owner and member of the library with their own URL gets it, and the
server-wide URL gets it under the same server-admin rule as loans. Viewers
get none of them.

A URL must start with `http://` or `https://` and name a host; private and
home-network addresses are fine. A URL with a space, a line break or a port
that is not a number is refused when you save it. If one person's URL stops
working, the other reminders are still sent. Shelf tries the failing one again
after about five minutes and then waits longer each time, up to an hour. A new
URL is tried within five minutes.

### The language of a message

Every message Shelf sends to a URL is written in the language of the person who
gets it: reminders, borrow requests and their answers, price drops, new releases
and the test message.

- **Your own URL** — the language you picked on the
  [Account page](users-and-roles.md#the-account-page). If yours is on
  **Automatic**, it is the server's language, because Shelf has no browser to
  ask when it sends a message.
- **The server-wide URL** — the server's language.
- **One URL that several people saved** — a digest or a new borrow request goes
  there once. It is in their language when they all have the same one, else in
  the server's. The server-wide URL follows this rule too when people saved it as
  their own, except for its overdue reminders, which are always in the server's
  language. A message meant for one person, about the loans they made or the
  request they asked for, stays in that person's language.

The server's language is
[`SHELF_DEFAULT_LANGUAGE`](../configuration.md#environment-variables), or English
when that is not set. Only the words change: titles, names and replies stay as
they were typed, and amounts and dates look the same in every language. A text
that is not translated yet arrives in English.

If a program reads your webhook, do not match on words in `title` or `message`.
To keep them in English, use the server-wide URL with no `SHELF_DEFAULT_LANGUAGE`
set, or pick English on the Account page of the person whose URL it is.

## History

Each item keeps its loan history (who, when out, when back), on the item
page. A loan made by approving a request is in it like any other. The Borrow
requests page keeps the last 10 decided requests. Each person's Borrowing
page shows every pending request of theirs and their 20 most recent decided
ones in each library; older decisions are not shown.

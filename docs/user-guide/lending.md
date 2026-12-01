# Lending

Shelf tracks who has what, nags you when it's late, and keeps the history.

Lending can be turned off in Settings → **Features**. While it is off, your
loans and borrowers are kept and overdue reminders pause. The item page's
Lending panel, the **Loaned** and **Overdue** badges, Home's **Lent out** tile
and Browse's **Lent Out** filter disappear, and Scan offers no **Lend** or
**Return** mode. The **Borrowers** card in Settings still lists names, but
cannot add or remove them. Turning it back on picks up where you left off.

## Borrowers

Settings → Library → **Borrowers**: add the people you lend to (name, optional
contact). Deleting a borrower keeps their loan history attached to the items.

## Lend and return

On **Scan**, switch to **Lend**, pick the borrower, optionally set a due date,
and scan each item. Switch to **Return** and scan to check back in. No
scanner handy? The item page has **Lend** / **Check in** buttons too.

## Seeing what's out

- Browse → **Lent out** filter.
- The item page shows borrower and date.
- Overdue items carry a red badge. "Overdue" means past the due date, or —
  for loans with no due date — older than the **Overdue after** threshold
  in Settings → Library → Lending (default 28 days; 0 disables).

## Reminders

Overdue reminders go to **the person who lent the item**, when they have their
own notification URL, and to the server-wide URL otherwise:

- **Your own URL** — Account menu → **Account** → **Notifications**. Any
  owner or member can set one; a viewer cannot lend, so the section is not
  shown to them. The loans you make, from the item page or Scan's **Lend**
  mode, are recorded as yours, and their reminders come to you.
- **The server-wide URL** — Settings → Library → **Lending** → Notification
  URL (server admin). It gets every overdue loan that no lender's URL takes:
  loans whose lender has no URL of their own, loans whose lender is no longer
  an owner or member of that library, loans whose lender's account was
  deleted, and **loans made before the upgrade that added per-person
  reminders**, which have no lender recorded. Loans brought in by a portable
  archive have none either.

Each overdue loan is in exactly one digest, never both. Both URLs take the
same two formats:

- **ntfy** — a topic URL like `https://ntfy.sh/my-shelf` (self-hosted ntfy
  works too). You'll get a push notification on your phone.
- **Webhook (JSON)** — POSTs `{title, message}` to any URL: Home Assistant,
  Discord/Slack via a relay, n8n.

**Send test** (**Test** on the Account page) fires one immediately. Once
set, a daily digest lists the overdue loans for that URL; each URL gets at
most one a day, and only when something is overdue. Both URLs are stored
encrypted (an ntfy topic is effectively a secret) and are never shown again
after you save them. The server-wide URL also carries the wishlist
[price-drop digest](wishlist-and-store-mode.md#price-alerts) and the
[release-radar digest](series.md#watching-for-new-volumes) when those are on;
your own URL gets only your loan reminders.

A URL must start with `http://` or `https://` and name a host; private and
home-network addresses are fine. A URL with a space, a line break or a port
that is not a number is refused when you save it. If one person's URL stops
working, the other reminders are still sent.

## History

Each item keeps its loan history (who, when out, when back). Borrower
history is visible from the Borrowers card.

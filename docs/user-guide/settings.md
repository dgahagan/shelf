# Settings

Open the menu under your username and choose **Settings**. Settings is for a library's **owners** and for **server admins**; members and viewers do not see it. Your profile, password, language, API tokens, and your own Hardcover account, Audiobookshelf key and notification URL are on the **Account** page in the same menu — see [Users & roles → The Account page](users-and-roles.md#the-account-page).

Each person sees only the cards they can use (see [Users & roles](users-and-roles.md)):

- An **owner** sees the cards that belong to the library they are looking at: locations, borrowers and tags; maintenance, import / export, public share links and the portable archive; and, while those features are on, Hardcover import / export and the valuation run controls.
- A **server admin** sees the cards that belong to the whole server: display, navigation, game platforms, lending, buy links, used price links, custom links, copy labels, the public address, Trash retention, every integration's credentials, backups, **Users** and **Features**.

Most server admins are also an owner of the library they are looking at, and then they see both sets. A section with no card for you is not shown.

For server admins, the top of the page also names the running version of Shelf, with a link to [what changed](#version) and to the optional [check for a newer version](#updates).

The Settings page is organised into five sections, listed in a sidebar on a wide screen and as a row of buttons above the content on a narrow one:

- **Library** — collection display, lending, locations, **tags**, game platforms, navigation preferences, **buy links**, **used price links**, **custom links**, **Trash** retention, the **copy label** prefix and the **public address**.
- **Integrations** — Audiobookshelf, Hardcover (with its release radar), metadata providers, valuation, price alerts and vision services.
- **Data** — CSV and portable-archive import/export, public share links, backups and maintenance tools.
- **Users** — accounts, libraries, server admins, and every user's API tokens (server admins only).
- **Features** — turn optional parts of Shelf, such as Lending, Sharing, Hardcover, Digitization or Collector tools, on or off, one at a time or all at once with a Minimal, Standard or Everything profile (server admins only). **Help me choose** asks three questions and suggests which ones to turn on; nothing changes until you save. Collector tools gates the copy-label, **Audits** and **Duplicates** pages (Duplicates is for owners); the Scan page's audit strip works without it. See [Configuration → Features](../configuration.md#features).

The selected section is remembered in the browser, so returning to Settings opens the area you were working in. A link that names a section, such as **Set it up** in the feature guide, opens that section instead. The redesign changes navigation and presentation only: existing settings forms, endpoints and stored values keep their current behaviour.

## Version

The line under the Settings heading names the version of Shelf you are running.
Only server admins see it. **What changed** beside it opens the release notes,
newest first. The newest version is open; select an older one to open it.

After an update, the page also says which version you updated from, and every
version since then is marked **New**. It lists all of those, and never fewer
than the five newest, up to 50. Each version links to its page on GitHub, and
**All versions on GitHub** leads to the rest.

- **Built from source** — this copy is not a published release image. You built
  the image yourself, or you run Shelf from a checkout. It may hold changes newer
  than the version it names.
- **Version unknown** — Shelf could not read the changelog that ships with it.
  Everything else works as usual, and a warning is in **Logs**.

The notes come with Shelf, in English.

### Updates

Shelf can look for a newer version once a day. This daily check is **off** until
a server admin turns it on: tick **Check for a newer Shelf once a day** on this
page and press **Save**. The [setup wizard](getting-started.md#1-the-setup-wizard) and
[Help me choose](getting-started.md#help-me-choose) have the same box.

While the daily check is off, Shelf does not ask by itself. **Check now** asks
once, whether the daily check is on or off. It does not turn the daily check on.

Each time, Shelf asks GitHub for the latest versions and their notes. GitHub sees this server's
address and the time, and nothing about your library. The request does not say
which version you run. This is the same for the daily check and for **Check now**.

Whether the daily check is on or off, this page has:

- **Check now**, which asks at once. It works once a minute;
- **when Shelf last asked**, once it has, and how it went. If GitHub could not be
  reached, or gave no answer that Shelf can use, the line says so;
- **the newer version**, if Shelf found one, with a link to it on GitHub and a link
  to the upgrade steps. Below it are the notes of every version since yours, newest
  first. Press a version to open its notes. Shelf reads the latest 100 versions. If
  yours is older than those, the page says that there may be more, and links to all
  changes on GitHub.

Only while the daily check is on:

- Shelf asks again a day after it last asked;
- a newer version puts a card at the top of [Home](home.md), for server admins
  only. **What is new** opens this page. **Dismiss** hides the card for you until
  a still newer version comes out. Other server admins keep theirs, and this page
  goes on showing the version;
- a newer version is also a line in [the bell](home.md#the-notice-bell), for
  server admins only.

So a version that **Check now** finds while the daily check is off shows on this
page only. If you turn the daily check on later, Home and the bell show it at
once. After you update Shelf, the version goes away everywhere by itself.

Pressing **Save** with the box not ticked clears the last answer, and the page says
so beforehand while it shows a newer version. The page then still says when Shelf last asked, but no longer what it found.

After an update, [the bell](home.md#the-notice-bell) tells server admins that
**Shelf was updated**, whether the daily check is on or off. The line leads to this
page, where the versions since the last one are marked **New**. It goes once you have
opened the page. A new installation and a return to an older version have no such line.

Shelf never updates itself. See
[Upgrading & backups](../upgrading-and-backups.md).

The switch belongs to the whole server and travels with a database backup. If you
restore a backup made while the daily check was on, the daily check is on again.

## Trash retention

Settings → Library → **Trash** (server admins) sets **Prompt to empty Trash after** — how many
days a deleted item or copy stays in [Trash](items.md#trash) before it counts
as *expired*. The default is **180**; **0** means nothing ever expires and the
prompt never appears.

Nothing is deleted on a timer. When rows pass the window, every owner of the
library sees a banner across the top of each page — *N items in Trash have been there longer
than your retention window* — linking to the expired rows, where **Empty
expired** deletes them permanently. **Dismiss** hides the banner on every
device until more rows expire. Changing the setting takes effect at once.

When Shelf refuses to save the card, the reason is directly above **Save**, and
what you typed stays.

## Copy labels

Settings → Library → **Copy labels** sets the prefix generated copy codes use:
one to eight letters or digits, stored in capitals, `SHF` by default. Codes read
`PREFIX-000001`. Changing the prefix does not renumber existing labels. The
card shows only while Collector tools is on. See [Copy labels](labels.md).

## Public address

Settings → Library → **Public address** (server admins) is the address other
devices use to open Shelf, such as `https://shelf.example:8443`. The QR codes on
[location labels](locations.md#print-a-label-for-a-location) open it, and no
location label prints until it is saved.

Enter `http` or `https`, the host and an optional port, at most 100 characters.
A path, a user name or a password is refused, and the saved address stays as it
was. If Shelf runs under a sub-path, Shelf adds the sub-path itself. While
nothing is saved, the field offers the address your browser is using. Save it
only if other devices can use it too.

A blank address turns location labels off. Changing the address does not change
labels already printed. The card does not need Collector tools.

## Buy links

Settings → Library → **Buy links** holds your own affiliate tags for the
[buy links](wishlist-and-store-mode.md#buy-links) on wishlisted books and
missing series volumes:

- **Bookshop.org affiliate id** — digits only, up to 12.
- **Bookshop.org site** — `bookshop.org` (default) or `uk.bookshop.org`.
- **Amazon Associates tag** — letters, digits and hyphens, up to 40.
- **Amazon marketplace** — `www.amazon.com` (default), `.co.uk`, `.ca`, `.de`,
  `.fr`, `.es`, `.it`, `.com.au`, `.co.jp` or `.in`.
- **Open Library (supports the Internet Archive)** — a checkbox, off by
  default. It adds an untagged link to an Open Library search for the book.

A blank tag turns that store off. A value that breaks a rule is refused with
the rule named directly above **Save**, and nothing on the card is saved, the
checkbox included. What you typed stays, so you can correct it and press
**Save** again. The tags are not secrets:
they appear in every link, so the card shows them as saved. The feature itself
is the **Buy links** row in Features.

## Used price links

Settings → Library → **Used price links** (server admins) puts links to eBay's
sold items in [Store Mode](wishlist-and-store-mode.md#used-prices). Pick the
**eBay site**: `ebay.com`, `.co.uk`, `.de`, `.ca`, `.com.au`, `.fr`, `.it` or `.es`.
The site decides the currency and which sales you see. **Off** is the default.

Shelf only builds the links. It never contacts eBay and keeps no price, and the
links earn nothing.

## Custom links

Settings → Library → **Custom links** (server admins) adds your own links to
every item page, on a **Look it up** line under the title. Use it for your
public library's catalog, a local bookstore or another app you host. There is
room for five, each with a name and an address.

To find the address, search the other site for a book, copy the address of the
results page, and put `{title}` where the title is. For example:
`https://library.example.org/search?q={title}`.

| Write | Shelf fills in |
|---|---|
| `{title}` | The title, without the subtitle |
| `{author}` | One author: the first, or the first who is not listed with a role such as illustrator |
| `{isbn}` | The ISBN-13, without hyphens |
| `{barcode}` | The barcode, or the ISBN-13 when the item has no barcode |
| `{query}` | The text you searched for in Browse, as you typed it. See [Links under a search](#links-under-a-search) |

- An address starts with `http://` or `https://`, or is a path such as
  `/search?q={title}` on the host Shelf is opened at. Shelf does not add its
  sub-path to a path.
- The host must be fixed: `{title}` and the others can only come after it. A
  user name or password in the address is refused.
- A link is hidden on an item that has no value for something it uses, such as
  `{isbn}` on a film.
- A link that uses `{barcode}` and none of the others is also shown in
  [Store Mode](wishlist-and-store-mode.md#used-prices), if it starts with `http://`
  or `https://`. Use it for a shop that buys and sells used discs, such as
  `https://uk.webuy.com/search?stext={barcode}`.
- Everyone who can open an item sees its links, viewers included. They open in
  a new tab. Shelf only builds the link and never contacts the site.

### Links under a search

A link that uses `{query}` is not on the item page. It shows under the results of a
[Browse search](browse-and-search.md#search-tips), on a **Look up** line, so you can
look for a book you do not have without typing it again. For example:
`https://library.example.org/search?q={query}`. It cannot use `{title}` or any of
the others, because a search is not one item. For both places, add two links.

To remove a link, clear its name and address and press **Save**. If a link breaks
a rule, the reason shows above **Save** and nothing on the card is saved. What
you typed stays, so you can correct it.

## Price alerts

Settings → Integrations → **Collection Valuation** → **Price alerts** holds
the two settings for [wishlist price alerts](wishlist-and-store-mode.md#price-alerts),
plus when the last nightly check ran, how many books it checked, and how many
lookups ISBNdb did not answer and why (a refused key, a rate limit):

- **Alert when the price drops by (%)** — the drop threshold, 1–100, default
  **15**.
- **Books checked per night** — how many wishlisted books one nightly check
  looks up, 1–500, default **100**. Each lookup is one ISBNdb request.

When Shelf refuses to save them, the reason is directly above **Save**, nothing
is saved, and what you typed stays.

The block reminds you that it tracks the publisher's list price, not
used-market prices. It says where alerts go: to each owner and member of a
library who has their own notification URL on the Account page, and to the
server-wide URL under Library → **Lending** only for a library a server admin
owns or belongs to. If no server-wide URL is set, it says so and links there. The feature itself is the **Price
alerts** row in Features; it needs an ISBNdb key before it does anything.

## Tags

Settings → Library → **Tags** lists every tag with the number of items that
carry it (items in Trash are not counted). Owners only. A tag is created by
applying it to an item — on the item page, the edit page, the Browse bulk bar
or through [Default tags](scanning.md#default-tags) — or to
[a series](series.md#tags-for-a-whole-series), so there is no **Add** here. A tag
that only a series has is listed with 0 items.

- **Rename** — open **Edit**, change the name, **Save tag**. Every item keeps
  the tag under its new name. Renaming onto a name another tag already has
  (in any case) is refused: merging two tags is not supported yet. Changing
  only the case, `signed` → `Signed`, is fine.
- **Scope** — the same **Edit** form sets a media type, or **All types**. A
  scope only narrows the suggestions a tag appears in (the item pages, the
  Default tags field); it never removes the tag from an item of another
  type, and nothing stops you adding it to one. A scoped tag shows how many
  of its items fall outside the scope — *3 outside Book* — so a mismatch is
  visible rather than silent.
- **Delete** — removes the tag from every item carrying it, including items
  in Trash, and from every series, after a confirmation. It cannot be undone.

Saved **Default tags** are not updated. Renaming or deleting a tag leaves the
old name in any Default tags field on Scan, Shelf Fill or Photo Intake that
still holds it, on this device and on others — and the next item filed there
creates the old tag again. Clear or retype those fields after a rename.

### LibraryThing English cover fallback

Add your LibraryThing API token in Settings > Integrations, or set
`LIBRARYTHING_TOKEN` in your deployment environment. Environment values take
precedence. Saved tokens are encrypted, masked, and never returned to the browser.
Never commit a token; `.env.example` contains only an empty placeholder.

When existing direct cover downloads and title/author recovery fail, Shelf asks
LibraryThing for related ISBNs and tries verified English editions, regardless of
the original language.
It retains your original ISBN and metadata and labels the cover as coming from
another edition. Title/author recovery keeps its existing language behavior.
English candidates also appear in the manual cover picker.
Use Retry Missing Covers to process older missing covers; existing covers are
never automatically replaced.

The integration checks up to 20 editions within a 20-second budget, returns up
to five picker candidates, and caches mappings for 24 hours (until restart or
credential change). Unknown edition languages are skipped. LibraryThing calls
are limited to one per second. Each installation supplies its own token.
LibraryThing permits non-commercial API use only unless you obtain permission:
https://www.librarything.com/developer/terms

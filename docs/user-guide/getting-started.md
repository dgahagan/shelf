# Getting started

This walks you from a fresh install to a cataloged shelf. Install first:
[Installation](../installation.md).

Once signed in, [Go to page](page-launcher.md) offers a local filter over the
navigation already available to you, without searching the catalogue.

## 1. The setup wizard

The first visit to `https://<server>:18888` redirects to `/setup`. Create the
first account — it is a **server admin** and the **owner** of your first
library. Pick a username, display name and password, and optionally a name
for the library (it is called **Library** if you leave the field blank; you
can rename it later). Shelf has no default credentials and no
account-recovery email; if you lose the password, another server admin
resets it under Settings → Users (or see
[Troubleshooting](../troubleshooting.md#locked-out)).

The same page asks how much of Shelf to start with — a feature profile. The
form lists what each choice turns on:

- **Minimal** — scan, catalogue and browse, with nothing optional.
- **Standard** (preselected) — adds Lending, Series, Statistics, Reading
  journal, Store Mode, Gift ideas, Music, Periodicals and Shelf Fill.
- **Everything** — all of Standard, plus Sharing, Valuation, Price alerts,
  Buy links, Photo Intake, Release radar,
  [Trip list](trip-list.md), [Digitization](items.md#digitization), Collector tools, API tokens, and the
  Hardcover, Audiobookshelf, Komga, Kavita and RomM integrations.

Not sure? Keep **Standard**. This is only a starting point, and Shelf can help
you choose once you are signed in.

The last box, **Check for a newer Shelf once a day**, is not ticked. Tick it if
Shelf may ask GitHub once a day whether a newer version exists. GitHub sees this
server's address and the time, and nothing about your library. You can change it
later: see [Settings → Updates](settings.md#updates).

### Help me choose

**Help me choose** asks three questions and suggests which features to turn
on. Only a server admin can open it. Find it in two places:

- on **Home**, while your library is still empty,
- under Settings → **Features**, at any time.

The questions are:

1. **What do you own?** Tick the kinds of things you have, such as books, CDs
   or board games.
2. **What do you want to do?** Tick what sounds useful, such as lending things
   to friends or checking what you own while you shop.
3. **How much do you want to see?** Choose only what you picked, the everyday
   extras too, or everything that fits what you own.

Press **Show me** to see what Shelf suggests. Each feature has a box, and the
reason for the suggestion is below it. You also see whether the feature works
now, is free to set up, needs your own server, or may cost money. **Now on**
and **Now off** mark the boxes that would change something. You can tick or
clear any box.

Under the features, **Updates** has the box for the
[update check](settings.md#updates). It shows whether the check is on now. Your
answers never tick it.

Nothing is saved until you press **Save these features**. Your choice then
applies to every library on the server. Turning a feature off deletes nothing.

The next page suggests what to do first, such as scanning an item, importing a
file or connecting a service. You can open the guide again whenever you like.

You can also skip the guide. Settings → **Features** turns any one feature on
or off, or applies a different profile in one step. See
[Configuration → Features](../configuration.md#features).

## 2. The screens

The nav bar adapts to what you've configured — tabs for integrations you
haven't set up stay hidden (Settings → Library → Navigation controls this) —
and to the features you have on. A tab below whose feature is off does not
appear until you turn it on under Settings → Features.

The desktop bar keeps **Browse**, **Scan**, **Store** and **Discover** as tabs
and gathers the rest into two menus: **Explore** (Series, Music, Periodicals,
Stats) and **Tools** (Photo Intake, Shelf Fill, Trip list). Click a menu's name to open
it; Escape, a click elsewhere, or tabbing out of it closes it. A menu with only one page available
— Tools without a vision provider, for instance — shows that page as a plain
tab instead, and a menu with none does not appear. On a phone the bar folds
into the ☰ menu, where the same groups appear as headings over their pages.
Shelf opens on **Home** — a read-only overview of your collection. Click
**Shelf** in the menu bar to come back to it from anywhere.

![Home: totals, the collection mix and links to useful places](../../screenshots/home.png)

With everything on, these are the screens:

| Tab | What it is |
|---|---|
| **Home** | Totals, what is lent out, missing covers, media-type mix, recent additions, your In progress, Up next and want-to-read items. Not a tab — the **Shelf** link in the menu bar. [Home](home.md) |
| **Scan** | The workhorse: camera or hardware scanner, eight modes, title search, and Add by hand for anything no lookup can find. [Scanning](scanning.md) |
| **Browse** | Your catalog — grid or list, filters, search, bulk edit. [Browse & search](browse-and-search.md) |
| **Shelf Fill** (under Tools) | Keep one shelf selected and scan items onto it (members and owners). [Shelf Fill](shelf-fill.md) |
| **Trip list** (under Tools) | Suggests books for a trip and keeps the packing list (members and owners). [Trip list](trip-list.md) |
| **Series** (under Explore) | Library grouped by series with gap detection. [Series](series.md) |
| **Music** (under Explore) | Your releases, and MusicBrainz search to add more. [Music](music.md) |
| **Periodicals** (under Explore) | Magazine publications and their issues. [Periodicals](periodicals.md) |
| **Stats** (under Explore) | Your yearly reading goal, and charts: read per year and per month, growth, top authors, value over time. [Stats & valuation](stats-and-valuation.md) |
| **Photo Intake** (under Tools) | Bulk-add from a shelf photo (appears once a vision provider is configured). [Photo Intake](photo-intake.md) |
| **Store** | Offline bookstore mode. [Wishlist & Store Mode](wishlist-and-store-mode.md) |
| **Discover** | Hardcover-powered recommendations (appears with a Hardcover token) |
| **Settings** | Library owners and server admins, in the account menu under your name. [Configuration](../configuration.md) |
| **Logs** | Server admins only, in the account menu beside Settings. [Users & roles](users-and-roles.md#the-log-viewer) |

A server admin can hide tabs nobody wants under **Settings → Library → Navigation**.

Open **Account menu → Keyboard Shortcuts**, press **?** on any page, or use the
**?** button at the bottom left for the same shortcut list; **Escape** closes it.
The **?** button is not shown on a touch screen; use the account menu there.
When opened from the account menu, closing the list returns focus to the menu button.

Shelf follows your browser's language: French, German, Italian or
Simplified Chinese, else English. **Account → Language** overrides that for your user, and
**English** is always there to pick. Text that is not translated yet shows in
English.

## 3. Add your first book

![The Scan page in Add mode: eight modes, and Auto picks the media type](../../screenshots/scan.png)

On a phone: open **Scan**, leave the mode on **Add**, tap the camera button,
point it at the barcode. On a desktop with a USB scanner: open
**Scan** and scan, with no click first. Or type the ISBN and send it with Enter
or the **Scan** button beside the field. On a phone, use the button.

Shelf looks the ISBN up (Open Library, then Hardcover and Google Books as
fallbacks; German ISBNs go to the Deutsche Nationalbibliothek first, Italian
ones to the Servizio Bibliotecario Nazionale, Dutch ones to the Koninklijke
Bibliotheek, Hungarian ones to OSZK NEKTÁR, Portuguese ones to PORBASE,
Polish ones to the Biblioteka Narodowa, French ones to the Bibliothèque
nationale de France, Spain-issued 978-84 and 979-13 ISBNs to the Biblioteca
Nacional de España, and Chinese ones from mainland China, Taiwan and Hong
Kong to NeoDB),
downloads a cover, and the item appears in the **Recent scans** strip with a
link to its page. Series and descriptions are fetched too when a source has
them.

Scanning is fast enough to keep pace with pulling books off a shelf; you do
not need to wait for one lookup to finish before scanning the next.

## 4. Tell Shelf where things live

Settings → Library → **Locations**: add your rooms or shelves ("Office",
"Kids' room", "Box 3 in the garage"). Then on Scan, switch to **Move** mode,
pick a location, and scan everything on that shelf. Locations drive
[audits](audits.md) — Scan → Inventory, **Start audit**, scan a shelf, and the
report says what is missing — and the valuation report's grouping.

## 5. Optional next steps

- **Photo Intake** — set a vision provider under Settings → Integrations and
  add whole shelves from one photo. On a Minimal or Standard install, turn
  Photo Intake on under Settings → Features too. [Photo Intake](photo-intake.md)
- **Integrations** — Hardcover for reading sync and series checks, IGDB for
  games, TMDb for discs. All free. Hardcover, Audiobookshelf, Komga, Kavita and RomM
  are also features: on a Minimal or Standard install, turn them on under
  Settings → Features. [Integrations](integrations.md)
- **Household accounts** — invite people into your library as members or
  viewers from the account menu → **Sharing**, or add accounts under
  Settings → Users. One server can also hold several separate libraries.
  [Libraries & members](libraries-and-sharing.md),
  [Users & roles](users-and-roles.md)
- **Migrate from Goodreads, StoryGraph, LibraryThing, Libib or Audible** (via audible-cli or Libation) — upload your export under
  Settings → Data → Import / Export. [Import & export](import-and-export.md)
- **Make the certificate warning go away** on your phone.
  [HTTPS & reverse proxy](../https-and-reverse-proxy.md)

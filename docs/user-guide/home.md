# Home

Shelf opens on **Home**, a collection overview. It is deliberately separate from **Browse**: Home answers “what is happening in my library?”, while Browse remains the place for searching, filtering, sorting and bulk editing.

![Home: totals, the collection mix and links to useful places](../../screenshots/home.png)

Home shows:

- a card that says **a newer version of Shelf** is available, for a server admin while the optional [update check](settings.md#updates) is on. **What is new** opens its notes, **How to update** the upgrade steps, and **Dismiss** hides the card for you until a still newer version comes out. It is away while you are [reading as](users-and-roles.md#reading-as) someone;
- a **Help me choose** card, for a server admin while the library is empty, that opens [the feature guide](getting-started.md#help-me-choose);
- catalogue, owned and wishlist totals;
- items currently lent out;
- missing-cover count — items you have marked **Not available** in the
  [cover review queue](items.md#the-review-queue) are excluded, so this
  agrees with the same figure on Settings;
- the media types currently present in the collection;
- a media-type breakdown;
- **Recently added**: swipe or use **Previous** and **Next** to browse up to 24 items; without JavaScript, you can open the first eight or choose **See more**;
- your **reading goal** for this year: how many books you have finished, how many you aim for, and a bar. The row appears only when you have set a goal and the Statistics feature is on. It opens Stats, where you [set, change or clear the goal](stats-and-valuation.md#reading-goal);
- an **In progress** strip: up to eight items you are currently reading, watching or playing, newest start date first. **See all** opens Browse filtered to that status. With the [Reading journal](journal.md) feature on, each card shows your latest progress on that read — *p. 120 of 340 · 35%*, *312 min of 600 · 52%*, or *No progress yet* — and an **Update** button under it. **Update** opens a small dialog for a progress value, its unit and an optional note; **Save** adds a journal entry dated today and updates the card's progress line. A value the dialog refuses keeps it open with the reason and what you typed. Backdating and quotes are on the item page;
- an **Up next** strip: the first eight items of [your Up Next list](#your-up-next-list), in your order. **Arrange** opens the whole list;
- a **Want to read, watch or play** strip: up to eight items you marked want to read (or want to watch or play), most recently added first. An item the **Up next** strip is showing is left out, so you do not see it twice. **See all** opens Browse filtered to that status;
- direct links to Browse, Series and Statistics.

These three strips cover every media type that has a status. Each one appears only when it has an item to show. A card in **In progress** or **Want to read, watch or play** shows that type's own status word, so a DVD in progress reads "Watching". A card in **Up next** shows the media type instead, because an item there can have any status except in progress, or none. The strips show your own status and your own list, not your household's.

Members and owners also get **Scan item** and **Add by hand** shortcuts. Viewers see the same overview without them. They still have **Update** and **Arrange**: the journal and the Up Next list are personal, so a viewer keeps their own.

Home stores nothing of its own. The page is built from the catalogue, loans, covers, your status, your reading goal, your journal and your Up Next list each time it is opened, and for server admins, while the daily update check is on, from the newest version Shelf found. Opening Home never asks GitHub.

## The notice bell

The bell at the top of every page gathers what may need your attention in the library you are looking at. A **dot** on it means that something is new since you last opened it. Open the bell to see the list; each line leads to its page.

| Notice | Who sees it | Can light the dot |
|---|---|---|
| [Borrow requests](lending.md#borrow-requests) waiting for an answer | owners and members | yes |
| [Overdue loans](lending.md#reminders) | owners and members | yes |
| Loans [due back to you soon](lending.md#reminders) | owners and members | yes |
| [What you borrowed](lending.md#what-you-borrowed), due soon or overdue | owners and members | yes |
| [Price drops](wishlist-and-store-mode.md#price-alerts) on your wishlist, from the last 14 days | owners and members | yes |
| [New volumes](series.md#watching-for-new-volumes) announced in the last 14 days, in the series you watch | owners and members | yes |
| [Shelf was updated](settings.md#updates), until you open the page that says what changed | server admins | yes |
| [A newer version of Shelf](settings.md#updates), while the update check is on | server admins | yes |
| Items that have been in Trash longer than the retention window | owners | no |
| Items with [no cover](items.md#the-review-queue) | owners and members | no |

- Opening the bell marks everything in it as seen, for you and in this library only. Other people keep their own dot, and so do your other libraries. The two notices about Shelf itself are the exception: once seen, they are seen in all your libraries.
- What is new carries the word **New** the first time you open the bell. A notice stays in the list, without the word, until its cause is gone: the request is answered, the loan is back, the price has risen again or the book has left the wishlist, you have opened the page that says what changed in Shelf, or the 14 days are over.
- Up to five price drops are named. The line below them, such as "and 2 more price drops", opens the rest in the same list. Each one leads to its book.
- The dot changes when a page loads. A page you leave open does not update by itself.
- A feature that is switched off in Settings has no notice. A page that is only hidden from the navigation bar still has one.
- Trash and missing covers never light the dot. Trash has its own banner, and covers are a long job.
- The first time you see the bell, the dot may be lit for things you already know about. Open it once and it goes.

A viewer has no bell, unless they are a server admin. It is also away while you are [reading as](users-and-roles.md#reading-as) someone. Opening the bell changes nothing else: the digests, the Trash banner, the number in the account menu and the version card on Home stay as they are. A version you dismissed on Home stays in the list, without a dot.

## Your Up Next list

Your **Up Next** list is what you mean to read, watch or play next, in the order you choose. Want to read is the whole pile; Up Next is the short list you take from it. The two are separate. Adding an item to Up Next does not change its status, and marking an item want to read does not add it to Up Next.

Add an item from its own page with [**Add to Up Next**](items.md#whats-on-the-page). When it is the volume named on [its series' page](series.md#your-next-volume), you can add it there too. It goes to the end of the list. The list holds 20 items.

There are two ways to open the list:

- **Arrange**, beside the **Up next** heading on Home. The strip is hidden while the list is empty;
- **Added to Up Next**, on a queued item's page or on its series page when that item is the volume shown.

Each item in the list has four buttons:

- **Move up** and **Move down** move it one place. If the item has moved since the list was drawn (in another tab, say), the press changes nothing and shows the list as it is now; press again to move it;
- **To top** makes it first;
- **Remove** takes it off the list. Nothing else about the item changes, and you can add it again.

Items also leave the list on their own. When you start, finish or stop one, it is no longer next, so Shelf takes it off. Pausing it or marking it want to read does not. See [Items → Add to Up Next](items.md#whats-on-the-page).

An item that goes to Trash is hidden from the list. It comes back to its place when it is restored.

The list is yours alone. No other member sees it, owners included, and you do not see theirs. The one exception is a [reader](users-and-roles.md#readers), a child with no login: their guardians see and arrange the reader's list while [reading as](users-and-roles.md#reading-as) them, and Home then shows the reader's list, not yours. If you belong to more than one library, you have one list in each, and Shelf shows the one for the library you are looking at.

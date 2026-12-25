# Home

Shelf opens on **Home**, a collection overview. It is deliberately separate from **Browse**: Home answers “what is happening in my library?”, while Browse remains the place for searching, filtering, sorting and bulk editing.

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
- recent additions;
- your **reading goal** for this year: how many books you have finished, how many you aim for, and a bar. The row appears only when you have set a goal and the Statistics feature is on. It opens Stats, where you [set, change or clear the goal](stats-and-valuation.md#reading-goal);
- an **In progress** strip: up to eight items you are currently reading, watching or playing, newest start date first. **See all** opens Browse filtered to that status. With the [Reading journal](journal.md) feature on, each card shows your latest progress on that read — *p. 120 of 340 · 35%*, *312 min of 600 · 52%*, or *No progress yet* — and an **Update** button under it. **Update** opens a small dialog for a progress value, its unit and an optional note; **Save** adds a journal entry dated today and updates the card's progress line. A value the dialog refuses keeps it open with the reason and what you typed. Backdating and quotes are on the item page;
- an **Up next** strip: the first eight items of [your Up Next list](#your-up-next-list), in your order. **Arrange** opens the whole list;
- a **Want to read, watch or play** strip: up to eight items you marked want to read (or want to watch or play), most recently added first. An item the **Up next** strip is showing is left out, so you do not see it twice. **See all** opens Browse filtered to that status;
- direct links to Browse, Series and Statistics.

These three strips cover every media type that has a status. Each one appears only when it has an item to show. A card in **In progress** or **Want to read, watch or play** shows that type's own status word, so a DVD in progress reads "Watching". A card in **Up next** shows the media type instead, because an item there can have any status except in progress, or none. The strips show your own status and your own list, not your household's.

Members and owners also get **Scan item** and **Add by hand** shortcuts. Viewers see the same overview without them. They still have **Update** and **Arrange**: the journal and the Up Next list are personal, so a viewer keeps their own.

Home stores nothing of its own. The page is built from the catalogue, loans, covers, your status, your reading goal, your journal and your Up Next list each time it is opened, and for server admins from the newest version the update check found. Opening Home never asks GitHub.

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

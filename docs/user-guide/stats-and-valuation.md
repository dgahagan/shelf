# Stats & valuation

![Statistics: totals, a reading goal, and books read per year and month](../../screenshots/stats.png)

## Stats

The **Stats** page (under **Explore** in the nav) renders server-side SVG charts (no JavaScript, print-
friendly). Its **Wrap-up** link opens a summary of a month or a year, with an
image you can share (see [Wrap-ups](#wrap-ups)). While you
[read as a reader](users-and-roles.md#reading-as), every "your" below is the
reader's: Stats and the wrap-up count their reading, not yours. The page shows:

- **Finished in <year>** — how many times you finished something this year,
  split into read · watched · played · completed (puzzles); a part with nothing in it is left out
- **Reading goal** — how many books you want to finish this year, and how far
  you are (see [Reading goal](#reading-goal))
- **Books read per year** — how many books you finished in each year. Only
  books, audiobooks, ebooks, comics and manga count here; a finished film,
  game, album or magazine does not. Only your own reading counts
- **Books read per month** — how many books you finished in each of the last
  12 months, ending with this month. A month with nothing finished shows as
  zero. Above the chart, a line gives how many books you finished in those 12 months and
  the average per month. The same media types count as in the year chart.
  Only your own reading counts: another member sees theirs. With nothing
  finished in the 12 months, the card says "No books finished in the last 12
  months"
- **Your ratings** — how many items you have rated at each half-star, from
  ½ to 5, across every media type. Only your own ratings count: another
  member sees theirs
- **Collection growth** — items added over time
- **Top authors**
- **Collection value over time** — the total from valuation runs, once you've done one
- **By media type** and **by location** breakdowns
- **Recently added** (last 30 days)

### What counts as finished

**A finished read counts on the day it ended.** The one exception is
[a book read together](#books-read-together). The reads are the ones in
the history on the [item page](items.md#whats-on-the-page). Imports from
Goodreads / StoryGraph / Hardcover / Audiobookshelf bring their dates with them, so the charts
fill in retroactively.
A Hardcover read that knows only the month it ended counts in that month and
year; one that knows only the year counts in that year's totals and in no
month.

- **Re-reads count.** A book you finish twice in one year counts as two. A
  book you read again later counts in both years.
- **Starting a book again takes nothing away.** **Read again** leaves your
  earlier finish in the count.
- **An unfinished read never counts.** That means a read in progress, a paused
  one, or one you marked did not finish.
- **A finished read with no end date never counts.** Give it an end date in
  the item's history and it does.
- **An item in Trash does not count** until you restore it.

**To correct a number that is too high, delete the mistaken read.** If you
marked a book Read by mistake, changing its status afterwards does not remove
the finished read. Open the history on the item page and press **Delete** on
that read.

### Books read together

A read marked **Together** was recorded for several people with
[**Record a finish**](items.md#whats-on-the-page), such as a bedtime story.
Whether it counts depends on whose Stats these are:

- **For you, it does not count** at first, so reading to a child does not fill
  your own goal.
- **For a [reader](users-and-roles.md#readers), it counts** at first. It still
  does after the reader gets an account of their own.

To change this, tick or untick **Count books read together** on the **Reading
goal** card. The box appears once you have a read marked **Together** in the
library you are looking at. The page reloads with the new numbers, past reads
included.

The choice applies everywhere finishes are counted: the goal, every number and
chart of finishes on Stats, Home and the wrap-ups. The read itself stays in the
item's history either way.

It is one choice per person, for all your libraries. To set it for a reader,
[read as](users-and-roles.md#reading-as) them first.

### Reading goal

Set how many books you want to finish this year. Type a whole number from 1 to
9999 on the **Reading goal** card and press **Set goal**. The card then shows
your progress, such as *14 of 30 books in 2026*, with a bar.

- **Change it** by typing a new number and pressing **Save**.
- **Remove it** with **Clear**.
- **When you reach it**, the bar is full and the card says *Goal reached*. The
  count keeps rising past the goal.

The goal counts the same books as **Books read per year**, so the two always
show the same number for this year. Re-reads count. [Books read
together](#books-read-together) count in both or in neither. Films, games, albums and
magazines do not.

**The goal is yours alone.** Each member sets their own, viewers included, and
no other member sees it. A [reader](users-and-roles.md#readers) has a goal of
their own too, which their guardians set and see while
[reading as](users-and-roles.md#reading-as) them.

**Each library has its own goal**, because Stats counts only the library you
are looking at.

**Each year starts with no goal.** You can set one for the current year only.

Once you set a goal, [Home](home.md) shows it too, and so does
[your wrap-up](#a-closer-look) of that year. The goal is part of Stats:
when Stats is turned off in Settings → **Features**, the goal is hidden, and it
comes back when you turn Stats on again.

### Wrap-ups

A wrap-up sums up one month or one year: what you finished, and what was added
to the library. The page has an image you can share, and
[a closer look](#a-closer-look) at your own reading that stays on the page.

Open it from the **Wrap-up** link at the top of the Stats page. It starts on
the most recent month in which you finished something or something was added.
The **Period** menu picks another month, or a whole year.

An item counts in the month it was added, by the clock of the server's time
zone. That is UTC unless you set
[`TZ`](../configuration.md#environment-variables). **Collection growth** on
Stats uses the same clock.

The menu lists only the months and years that hold something: an item added,
or a read you finished or stopped. With the [Reading journal](journal.md)
feature on, a journal entry counts too. The menu also always lists the current
month and year, and the period you are viewing. It lists nothing after today.
The page never opens by itself on a month that has only a stopped read or a
journal entry. Pick that month in the menu.

When nothing was finished or added in the period, the page says so and there is
no image.

The image shows:

- the period, and how many times you finished something in it, split into
  read · watched · played · completed (puzzles). Re-reads count, as they do
  [everywhere on Stats](#what-counts-as-finished)
- how many items were added to the library
- the top author of the period, when at least two different items are by that
  author. One book read twice does not make its author the top one
- a grid of covers — the items you finished in the period, or, when you
  finished nothing, the items added. Each item shows once, however often you
  finished it, so there can be fewer covers than finishes. The grid holds at
  most 24 covers, newest first;
  the numbers above it always count the whole period. An item without a cover
  gets a tile with its title. When most covers are square (audiobooks,
  music), the tiles are square too.

**Download image** saves it as a PNG. Where your device can share files (most
phones), a **Share** button sends it straight to another app. The image is
always dark, whatever your [theme](users-and-roles.md#the-account-page), so it
looks the same to everybody you send it to.

In January, Stats also links to last year's wrap-up — in January 2026, **2025 in
Books**.

The image is drawn in your browser from the page. Shelf does not store it and
does not publish it anywhere — you decide where it goes. The finishes in a
wrap-up are your own, so another member's wrap-up shows theirs. The additions
are the library's. Wrap-ups are part of Stats: when Stats is turned off in
Settings → **Features**, wrap-ups are off too.

#### A closer look

Under the image, **A closer look** lists a few facts about your own reading in
the period. Each fact shows only when it has something to say. With no fact to
show, the section is not there.

- **Reading goal** — for a whole year only, when you set
  [a goal](#reading-goal) for that year in this library. It gives the books you
  finished and the goal, and says *Goal reached* when you got there.
- **Finished again** — how many of the period's finishes were of something you
  had finished before. It counts finishes, as the number above does, and films
  and games count too.
- **Did not finish** — how many reads you stopped in the period. A stopped read
  counts on the day you stopped, so one with no stop date is not counted. You
  can add the date in [the item's history](items.md#whats-on-the-page).
- **Top rated** — up to three items you finished in the period and rate four
  stars or more, best first. It uses your rating of today, not the one you gave
  at the time.
- **Longest and shortest book** — by number of pages, when you finished at
  least two books of different lengths. Only books and ebooks with a page count
  are compared. Comics, manga and audiobooks are left out.
- **Books per month** — for a whole year only, a chart of the books you
  finished in each month. It counts the same books as **Books read per year**.
  A finish dated with only a year counts for the year but belongs to no month,
  so it is not in the chart. When there are such books, a line under the chart
  says how many. If none of your finishes has a month, there is no chart.
- **Journal** — how many [journal entries](journal.md) you dated in the period,
  with a link to your Journal, and your two newest quotes. A long quote is cut
  short here, and the title under it opens the item. This fact needs the
  Reading journal feature.

The section can also show in a period in which nothing was finished or added.
A month in which you only stopped a read, or only wrote in your journal, still
has that to say.

**Only you see it.** Other members see a closer look at their own reading, never
at yours, and a [share link](sharing.md) does not show it. A
[reader](users-and-roles.md#readers)'s wrap-up is seen only by their
guardians, while [reading as](users-and-roles.md#reading-as) them.

**It is never in the image.** Your goal, ratings, stopped reads and quotes stay
on the page, so you can share the image without sharing them.

## Valuation (ISBNdb)

Valuation can be turned off in Settings → **Features**. While it is off,
estimated values leave the item page, the Stats page loses its **Est. Value**
tile and value chart, and Settings loses the valuate button and the report
link. A value you typed yourself (a manual value) still shows.

Settings → Integrations → **Collection Valuation** takes an
[ISBNdb](https://isbndb.com) API key (paid; the basic tier suffices). A server
admin enters the key, once for the whole server; each library's owners run the
valuation for their own library. The
same key powers [price alerts](wishlist-and-store-mode.md#price-alerts) for
the wishlist. Then:

- **Valuate all** (owners) walks every owned item in the library with an ISBN and records the list price.
  It respects ISBNdb's pacing, so a large library takes a few minutes; a
  live progress stream shows where it is.
- Per item, the page gets a **Valuate** button and shows the price and when
  it was fetched.
- **Manual value** on any item overrides the estimate — for signed copies,
  items without ISBNs, games and discs.

The valuation counts **what you own**: the sweep only prices owned items,
and the collection total, the Stats page's **Est. Value** and the insurance
report leave out wishlist items and items you track without owning. If your
wishlist items had values, totals and reports taken after upgrading are
lower than earlier ones by that amount; the value-over-time chart keeps the
earlier points as they were recorded. **Valuate** on a single item still
works whether you own it or not.

What you get is **list price**, not used-market price. It is the right number
for insurance replacement cost and the wrong number for "what could I sell
this for".

## The insurance report

![The valuation report: a summary, then the items of each location with their values](../../screenshots/valuation-report.png)

**Stats → Valuation report** (or `/valuation/report`) is a print-ready page
grouping every owned item by location with per-location subtotals and a grand
total — what exists, where it is, what it would cost to replace. Items
without a value are listed too (a documentation report needs them),
flagged **Missing Value**. The **Print** button on the page opens the browser's
print dialog; save it as a PDF and file it with your policy.

## Display currency

Settings → Library → **Collection** → Currency. Twenty currencies; changes
every value surface (item page, Browse, Stats, report). This is formatting
only — Shelf never converts. ISBNdb returns USD list prices; if you set EUR,
the same digits show with a € sign. Use **manual value** for items you've
priced in your own currency.

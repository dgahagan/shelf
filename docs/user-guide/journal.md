# Reading journal

The reading journal keeps dated updates on what you are reading: how far you
got, a note, a quote. You find it in four places: a **Journal** section on the
item page, the **Journal** page (`/journal`) for every item at once, an
**Update** button under each card in Home's **In progress** strip, and a
**Journal** line in your own [wrap-up](#in-your-wrap-up).

The journal is a feature that a server admin can turn off — see
[Turning it off](#turning-it-off).

## What an entry is

An entry is one update. It has:

- **a date** — today unless you change it. You can backdate an entry to the
  day you actually read. A date later than tomorrow is refused.
- **progress**, optional — a whole number with its unit;
- **text**, optional — a note or a quote.

An entry needs progress, text or both. *p. 120* alone is an entry, and so is
*p. 120, and it has finally got going.*

**The units follow the item.** Pages are offered when the item has a page
count, minutes when it has a duration (an audiobook), and percent always. A
percent is at most 100. When the item has a page count or a duration, Shelf
shows the percent beside the value — *p. 120 of 340 · 35%*,
*312 min of 600 · 52%* — and works it out again if the page count changes.
An entry you edit keeps its unit, even when the item no longer offers it.

**Notes and quotes.** Text is a note unless you choose **Quote**. A quote
needs its text, and **Where (quotes)** holds your own reference for it: a
page, a chapter, a timestamp. A note keeps no reference. The text keeps its
line breaks.

**Text is at most 5,000 characters**, and a quote's reference at most 200.
The boxes stop there. Shelf refuses a longer text rather than cutting it, so
your words are never shortened without you knowing.

**Progress never changes the status.** Entering the last page does not mark
the book read; press **Read** for that. Your status, dates and reads stay
exactly as you set them.

## Entries belong to a read

Every time you read an item is a [read of its own](items.md#whats-on-the-page),
and each entry belongs to one read. A new entry goes on your read in
progress. With none in progress, it goes on the read your status describes —
after you finish a book, a last thought lands on that read — or on your
latest read.

**An item you have not started shows no form.** Press the in-progress
button (Reading, Watching, Playing) to start a read, and the form appears.

On the item page the **Journal** section sits under the status. It groups
your entries by read, newest read first. The read a new entry would go on is
open; each other read is collapsed, with its outcome, its dates and how many
entries it has. A read with no entries is not listed. Each entry has
**Edit** and **Delete**; Shelf asks before it deletes one, and a deleted
entry cannot be brought back. Changing the status refreshes the list
without clearing a note you are typing in the form.

What happens to entries when a read changes:

- **Deleting a read deletes its entries.** The confirmation says how many.
- **Setting Want to read, or clearing the status,** deletes a read in
  progress only when it has no entries. A read with entries is closed as did
  not finish instead, and kept in the history with them. This holds for a
  Hardcover sync and bulk edit too.
- **A merge keeps every entry.** Each read moves to the kept record with its
  entries. Where both records have a read in progress, the merged-away one's
  entries move onto the kept one. See
  [Duplicates and merging](items.md#duplicates-and-merging).

## The Journal page

**Journal** is in the nav's **Explore** group, and in
[Go to page](page-launcher.md). It lists your entries across every item,
newest date first, 30 to a page, each with the item's cover, title, date,
progress and text. The title opens the item.

**All** lists every entry, progress-only ones included. **Notes** and
**Quotes** list only entries of that kind that have text. **Previous** and
**Next** keep the filter you chose. An item in Trash, or one you cannot see,
does not list its entries.

## From Home

Under each card in the **In progress** strip, Home shows your latest
progress on that read, or *No progress yet*. **Update** opens a dialog with
a progress value, its unit and an optional note. **Save** adds an entry dated
today and updates the card. If Shelf refuses the value, the dialog stays
open with the reason and what you typed. Backdating and quotes are on the
item page. See [Home](home.md).

## In your wrap-up

Your [wrap-up](stats-and-valuation.md#a-closer-look) of a month or a year shows
how many entries you dated in that period, progress-only ones included, and your
two newest quotes from it. A long quote is cut short there; its title opens the
item, where you can read all of it. The count opens the Journal page. Notes are
counted but not shown. As on the Journal page, entries on an item in Trash, or on
one you cannot see, are left out.

Only you see this. The wrap-up's image, the part made for sharing, never carries
a quote or the number of entries.

## Privacy

Your journal is yours alone. Nobody else in the library sees it — not
another member, not an owner, not a [share link](sharing.md), and not the
[API](../API.md), even with your own token. Your wrap-up shows it to you only,
and never puts it in the image you can share. Viewers keep a journal too.

A [reader](users-and-roles.md#readers), a child with no login of their own,
keeps a journal as well. Its guardians write and read it by
[reading as](users-and-roles.md#reading-as) the reader: the item page, the
Journal page, Home's **Update** and the wrap-up then show the reader's
entries, not yours. Nobody else sees a reader's journal, an owner who is not
its guardian included. A
server admin can reach entries only in a
[database backup](../upgrading-and-backups.md#2-database-backup-from-settings),
as with every personal row.

The [portable archive](import-and-export.md#portable-archive) carries the
journal of the person who exports it, inside their reads, and gives it to
the person who imports it. An export or import made while reading as a
reader carries or receives the reader's journal. A Shelf from before the
journal ignores it.

## Turning it off

**Reading journal** is in Settings → **Features**, in the Standard profile.
On an upgrade it starts off where Statistics is off — see
[Configuration → Features](../configuration.md#features). Turned off, the
Journal tab and page, the item page's **Journal** section, Home's progress
line and **Update** button, and your wrap-up's **Journal** line all go. Your
entries are kept, and the archive
still carries them. Turn it on again and everything is back.

# Trip list

Going away, and wondering which books to take? **Trip list** (nav → **Tools**)
suggests some and keeps the packing list. It is for the library's owners and
members. A viewer does not see it.

It is an optional feature. After an upgrade it is off: a server admin turns it on
in [Settings → Features](../configuration.md#features), or with
[Help me choose](getting-started.md#help-me-choose).

## Choose the books

Press **Plan a trip**. Shelf lists books, comics and manga that **you** have not
read and that can go in the bag, in three parts:

1. **Next in series you have started**: the volume after the one you are on, by
   the same rule as on the [Series page](series.md#your-next-volume). When a
   number before it is not in your library, the row says so, for example **#3 is
   missing**. When your next volume is not at home, or is only an eBook or on the
   wishlist, the series is left out here.
2. **Want to Read**: what you marked with that status.
3. **Other unread books**, newest first.

Each part shows up to 50 books.

**A book can go in the bag** when the library owns it, it is not lent out and it
is at home. At home means that at least one copy is not marked missing, or that no
copy was ever recorded. A book whose last copy you gave away or sold is not
suggested, even when you still own it as an eBook. eBooks and audiobooks are never
suggested.

**Search finds books you have read, too.** Use it for a book you are in the middle
of, one to read again, or one for somebody else. It looks in titles, authors and
series, in every book that can go in the bag, and every word you type must fit.
Add the volume number to find one volume of a long series, for example **Saga 51**.

Tick the ones to take and press **Add to packing list**. **A search keeps your
ticks:** the books you ticked before stand first, under **Ticked before you
searched**, and **Add to packing list** adds them too. So you can search several
times and add once, up to 150 books. **Show all suggestions**, below the search field,
brings all suggestions back and keeps your ticks too. The browser's **Back**
button does not keep ticks made since the page before.

A ticked book that cannot go in the bag any more, for example because somebody lent it
out, is left out. **Search** and **Show all suggestions** name such books, also those
that somebody else put on the list first, and count ticked books that are no longer in
the library. **Add to packing list** adds the others. The lines above the list then say
which books were not added, until you press **Refresh**. When you load the page again,
they leave out a book that can go in the bag by then. A very long title is cut after two lines.

## Pack

There is one packing list per library, and every owner and member sees the same
one, [private items](users-and-roles.md#private-items) included. So two people can
pack from it. The books are sorted by location, each with its series and number, and the top of the page says how
many are packed.

Press the box of a book when it is in the bag. **The box shows what Shelf saved.**
On a slow connection the row is dimmed until the answer is there. If no answer
comes, the box stays as it was and Shelf says so: press it again, which does no
harm.

- **Refresh** shows what somebody else packed in the meantime.
- **Add more books** goes back to the suggestions.
- **Remove** takes one book off. Until you load the page again you can press **Put
  back**. The book then returns as not packed. The same row shows when somebody else took the book off first.

**A book that you cannot pack any more stays on the list** and says why: **Lent
to** with the name, **Missing** when every copy is marked missing, or **No longer
here** when it was given away, is not owned any more, or its type was changed to
eBook or audiobook. A book in Trash is hidden,
and is back on the list, with its box, when you restore it. When every book on the
list is in Trash, the page says how many there are. **Clear list** takes them off for
good.

The suggestions use only your own reading status, or the child's while you
[read as](users-and-roles.md#reading-as) a child. The list does not show who added a book or
why it was suggested.

Back home, press **Clear list**. It empties the list for everyone in the library
and changes nothing else about the books. Shelf keeps no history of past trips. If
you switched to another library in a second tab, Shelf asks you to reload the page
first, so that you never clear the wrong list.

## With Lending or Series switched off

With **Lending** off, Shelf ignores loans here: a book with an old open loan is
suggested, and the list does not say **Lent to**. With **Series** off, the first
part is left out, and its books are in the other two.

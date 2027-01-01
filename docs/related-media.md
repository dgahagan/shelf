# Related Media

Related Media connects catalogue items that belong together without pretending they are the same record.

Shelf reuses its existing `item_links` graph. A related-media group is the full connected component: if A is linked to B and B is linked to C, all three are shown together from any member. No second grouping table is maintained.

## Relationship types

- **Format** — another format or edition of substantially the same work, such as a printed novel and its audiobook.
- **Related** — a deliberately broad relationship for items that belong together but are neither alternate formats nor adaptations.
- **Adaptation** — a work adapted into another medium, such as a novel and a film or game.

Relationships are manual-first. Shelf adds only **Format** links by itself, and only in these cases:

- An [Audiobookshelf](user-guide/integrations.md#audiobookshelf) sync and an [Audible import](user-guide/import-and-export.md#audible) link an item to the same work in another format. A shared ISBN decides first. Without one, the title must be the same and the authors must fit. If one of the two items has no author, the title alone decides.
- A [Kavita](kavita.md) sync does the same, only for an eBook that it adds in this sync. So a link that you removed does not come back from Kavita.
- An album's other pressings are linked to each other when they belong to one MusicBrainz release group.

For the title check, titles are compared in any script, without a leading *The*, *A* or *An* and without the subtitle, and accents on Latin and Greek letters do not matter. A title with no letter or digit matches nothing.

Numbers after the title must agree too, in the title or in the item's subtitle field, so *Saga: Volume 1* is not linked to *Saga: Volume 2*. A title that goes on with a volume number in digits or roman numerals is not linked to the title alone (*Saga*). Another number that only one of the two has, such as a year or an edition, does not stop a link, unless your items show that the title belongs to several books. When the titles have the same number and the subtitle fields name two volumes, the items are not linked: *Saga: Part 1* with *Volume 1* is not the one with *Volume 2*.

A number written as a word counts too when it stands beside a word such as *Volume*, *Book* or *Part*, up to twelve: *Book One* and *Book Two* stay apart, and *Book One* matches *Book 1*. This works in English, German, French, Italian, Dutch, Polish and Russian, and for 第一巻, 上 and 下 in Japanese and Chinese. If only one of the two titles has a number and it is such a word, it is treated like a year.

The words of a subtitle keep two books apart as well: *The Lord of the Rings: The Two Towers* is not linked to *The Lord of the Rings: The Fellowship of the Ring*. An edition or a kind of book at the end, such as *A Novel* or *Unabridged*, does not count. If only one of the two has a subtitle, or one subtitle is part of the other, the items are linked, unless your items show that the title belongs to several books. A subtitle worded differently, for example in a translation, is not linked, so link such a pair yourself. In a Chinese, Japanese or Korean title a colon starts a subtitle with or without a space after it.

If you remove a wrong link, it stays removed when the titles, or these numbers or subtitles, differ in that check and the items share no ISBN. Otherwise the next sync or import adds it again. A sync or import never removes a link, so a wrong one that is already there stays until you remove it. The [item page guide](user-guide/items.md) shows where links appear.

## Using Related Media

Open an item. The Related Media panel appears below its tags. Members and owners can search the existing Shelf catalogue, select a relationship type, and link another item. Viewers see the resulting group read-only.

Direct relationships can be removed from the item page. Removing one edge can split a larger group; other independent links are left intact.

The item page also has a **Your editions** list. It holds every item reachable over **Format** links, however many steps away, with the item you are on marked **This item**. Each row shows the format, whether you own it, where it sits, who has it on loan, and a link to open it in its own server (Audiobookshelf, Komga, Kavita or RomM). A **Related** or **Adaptation** link is never followed, so it adds nothing to this list.

Items linked directly as **Adaptation** have their own **Adaptations** heading below it.

Both lists update as soon as you link or unlink an item — no reload needed.

A trashed item connects nothing, and neither does a private item you may not see. Items on the far side of it drop out of the list.

Search lists items with the same title and a shared creator first. It is only an order: you still choose what to link and how it relates.

Search excludes every item already in the current connected group, preventing redundant edges from being added just to make a transitive member direct.

Related Media follows Shelf's normal live-catalogue boundary. Soft-deleted items do not appear in panels, searches or relationship-management targets.

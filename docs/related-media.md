# Related Media

Related Media connects catalogue items that belong together without pretending they are the same record.

Shelf reuses its existing `item_links` graph. A related-media group is the full connected component: if A is linked to B and B is linked to C, all three are shown together from any member. No second grouping table is maintained.

## Relationship types

- **Format** — another format or edition of substantially the same work, such as a printed novel and its audiobook.
- **Related** — a deliberately broad relationship for items that belong together but are neither alternate formats nor adaptations.
- **Adaptation** — a work adapted into another medium, such as a novel and a film or game.

Relationships are manual-first. Shelf does not infer cross-media links from similar titles alone.

## Using Related Media

Open an item. The Related Media panel appears below its tags. Members and owners can search the existing Shelf catalogue, select a relationship type, and link another item. Viewers see the resulting group read-only.

Direct relationships can be removed from the item page. Removing one edge can split a larger group; other independent links are left intact.

The item page also has a **Your editions** list. It holds every item reachable over **Format** links, however many steps away, with the item you are on marked **This item**. Each row shows the format, whether you own it, where it sits, who has it on loan, and a link to open it in its own server (Audiobookshelf, Komga or RomM). A **Related** or **Adaptation** link is never followed, so it adds nothing to this list.

Items linked directly as **Adaptation** have their own **Adaptations** heading below it.

Both lists update as soon as you link or unlink an item — no reload needed.

A trashed item connects nothing, and neither does a private item you may not see. Items on the far side of it drop out of the list.

Search lists items with the same title and a shared creator first. It is only an order: you still choose what to link and how it relates.

Search excludes every item already in the current connected group, preventing redundant edges from being added just to make a transitive member direct.

Related Media follows Shelf's normal live-catalogue boundary. Soft-deleted items do not appear in panels, searches or relationship-management targets.

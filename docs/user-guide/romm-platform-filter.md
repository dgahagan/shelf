# Filtering saved RomM platforms

Browse offers **RomM platform** when RomM is enabled and live saved attachments
exist (or the URL selects a platform). Each label includes the provider ID,
because different IDs can share a name or Shelf platform slug.

It combines with normal search, Source and other filters. Counts and cards are
catalogue items, not ROM files: multiple attachments never duplicate an item.
A stale ID remains a selected zero-result filter until you clear it. Turning
the feature off hides the control but does not silently widen a bookmarked
selection.

This reads saved attachments only. It neither contacts RomM nor proves that a
file is currently available remotely. Source filtering and **Open in RomM** are
unchanged. API clients can pass the same scalar `romm_platform` filter to
`GET /api/v1/items`.

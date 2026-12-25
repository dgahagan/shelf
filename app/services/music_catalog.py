"""Persistence helpers for Shelf's music-specific relational model.

The generic ``items`` row remains Shelf's catalogue object. These helpers
store exact MusicBrainz release metadata beneath it and automatically link
other catalogued formats that belong to the same MusicBrainz Release Group.

Physical-copy condition, acquisition and provenance are intentionally not
stored here; those belong to the copy model proposed separately in #97.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.config import MUSIC_MEDIA_TYPES


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


_MAX_POSITION = 2**31  # above this a position is treated as malformed and renumbered


def _assign_positions(given) -> list[int]:
    """One unique 1-based position per entry, keeping the given ones when free.

    A usable position is a positive int (or digit string) not already taken. A
    missing, malformed or repeated one takes the next free position: the
    highest used so far + 1.
    """
    used: set[int] = set()
    out: list[int] = []
    for value in given:
        position = None
        if isinstance(value, bool):
            pass
        elif isinstance(value, int):
            position = value
        elif isinstance(value, str) and value.strip().isdecimal():
            text = value.strip()
            # A longer run is past the cap anyway, and int() refuses a very long one.
            position = int(text) if len(text) <= 10 else None
        if position is None or not 1 <= position <= _MAX_POSITION or position in used:
            position = (max(used) if used else 0) + 1
        used.add(position)
        out.append(position)
    return out


def media_for_review(media: list[dict]) -> list[dict]:
    """Show the positions save_release assigns, in get_release display order."""
    positions = _assign_positions(m.get("position") for m in media)
    return sorted((dict(m, position=p) for m, p in zip(media, positions)), key=lambda m: m["position"])


def save_release(db, item_id: int, release: dict) -> None:
    """Upsert release metadata and replace its provider-owned media/track tree.

    A missing or repeated medium or track position takes the next free one
    (#254), so malformed provider data saves rather than raising.

    A release belongs to a music item. An item of this household that was
    changed to another type, in Trash or not, gives up the id saved here, which
    is unique. It keeps the rest of its release. Runs in the caller's
    transaction, so the two writes commit together (G118).
    """
    release_id = release.get("musicbrainz_release_id")
    if release_id:
        types = sorted(MUSIC_MEDIA_TYPES)
        db.execute(
            "UPDATE music_releases SET musicbrainz_release_id = NULL "
            "WHERE musicbrainz_release_id = ? AND item_id != ? AND item_id IN ("
            "SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope) "
            f"AND media_type NOT IN ({','.join('?' for _ in types)}))",
            (release_id, item_id, *types),
        )
    db.execute(
        """
        INSERT INTO music_releases (
            item_id, artist_credit, musicbrainz_release_id,
            musicbrainz_release_group_id, release_type, release_status,
            release_date, first_release_date, country, label, catalog_number,
            packaging, media_count, format_summary, metadata_source,
            metadata_updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(item_id) DO UPDATE SET
            artist_credit = excluded.artist_credit,
            musicbrainz_release_id = excluded.musicbrainz_release_id,
            musicbrainz_release_group_id = excluded.musicbrainz_release_group_id,
            release_type = excluded.release_type,
            release_status = excluded.release_status,
            release_date = excluded.release_date,
            first_release_date = excluded.first_release_date,
            country = excluded.country,
            label = excluded.label,
            catalog_number = excluded.catalog_number,
            packaging = excluded.packaging,
            media_count = excluded.media_count,
            format_summary = excluded.format_summary,
            metadata_source = excluded.metadata_source,
            metadata_updated_at = excluded.metadata_updated_at
        """,
        (
            item_id,
            release.get("artist_credit"),
            release.get("musicbrainz_release_id"),
            release.get("musicbrainz_release_group_id"),
            release.get("release_type"),
            release.get("release_status"),
            release.get("release_date"),
            release.get("first_release_date"),
            release.get("country"),
            release.get("label"),
            release.get("catalog_number"),
            release.get("packaging"),
            release.get("media_count"),
            release.get("format_summary"),
            release.get("source") or "musicbrainz",
            _now(),
        ),
    )

    # MusicBrainz owns this hierarchy. Replacing it is safer than diffing a
    # provider tracklist whose tracks may have been inserted or reordered.
    db.execute("DELETE FROM music_media WHERE item_id = ?", (item_id,))
    media = release.get("media") or []
    medium_positions = _assign_positions([m.get("position") for m in media])
    for medium, medium_position in zip(media, medium_positions):
        cursor = db.execute(
            """
            INSERT INTO music_media (item_id, position, format, title, track_count)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                item_id,
                medium_position,
                medium.get("format"),
                medium.get("title"),
                medium.get("track_count"),
            ),
        )
        medium_id = cursor.lastrowid
        tracks = medium.get("tracks") or []
        track_positions = _assign_positions([t.get("position") for t in tracks])
        for track, track_position in zip(tracks, track_positions):
            db.execute(
                """
                INSERT INTO music_tracks (
                    medium_id, position, number, title, artist_credit,
                    duration_ms, musicbrainz_recording_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    medium_id,
                    track_position,
                    track.get("number"),
                    track.get("title") or "Untitled",
                    track.get("artist_credit"),
                    track.get("duration_ms"),
                    track.get("musicbrainz_recording_id"),
                ),
            )

    _link_release_group_siblings(db, item_id, release.get("musicbrainz_release_group_id"))


def _link_release_group_siblings(db, item_id: int, release_group_id: str | None) -> None:
    """Use Shelf's existing format links for releases of the same work.

    Between music items only: an item changed to another type keeps its group,
    but it is no longer a format of the work.
    """
    if not release_group_id:
        return
    siblings = db.execute(
        "SELECT r.item_id, i.media_type FROM music_releases r JOIN items i ON i.id = r.item_id "
        "WHERE r.musicbrainz_release_group_id = ? AND r.item_id != ? "
        # A sibling in another household is not this one's to link (T14).
        "AND i.household_id = (SELECT household_id FROM temp._scope)",
        (release_group_id, item_id),
    ).fetchall()
    for row in siblings:
        if row["media_type"] not in MUSIC_MEDIA_TYPES:
            continue
        a, b = sorted((item_id, row["item_id"]))
        db.execute(
            "INSERT OR IGNORE INTO item_links (item_a_id, item_b_id, link_type) "
            "VALUES (?, ?, 'format')",
            (a, b),
        )


def get_release(db, item_id: int) -> dict | None:
    """Hydrate one music release including media, tracks and identifiers."""
    row = db.execute(
        "SELECT * FROM music_releases WHERE item_id = ?", (item_id,)
    ).fetchone()
    if not row:
        return None
    release = dict(row)
    release["media"] = get_media(db, item_id)
    release["identifiers"] = get_identifiers(db, item_id)
    return release


def get_media(db, item_id: int) -> list[dict]:
    """Media and tracks belong to an item even without a release row."""
    media_rows = db.execute(
        "SELECT * FROM music_media WHERE item_id = ? ORDER BY position, id",
        (item_id,),
    ).fetchall()
    media = []
    for medium_row in media_rows:
        medium = dict(medium_row)
        medium["tracks"] = [
            dict(track)
            for track in db.execute(
                "SELECT * FROM music_tracks WHERE medium_id = ? ORDER BY position, id",
                (medium_row["id"],),
            ).fetchall()
        ]
        media.append(medium)
    return media


def get_identifiers(db, item_id: int) -> list[dict]:
    """Identifiers belong to the item, even before a release is attached."""
    return [
        dict(identifier)
        for identifier in db.execute(
            "SELECT * FROM music_identifiers WHERE item_id = ? "
            "ORDER BY identifier_type COLLATE NOCASE, value COLLATE NOCASE",
            (item_id,),
        ).fetchall()
    ]


def add_identifier(
    db, item_id: int, identifier_type: str, value: str, description: str | None = None
) -> None:
    identifier_type = (identifier_type or "").strip()
    value = (value or "").strip()
    if not identifier_type or not value:
        raise ValueError("identifier type and value are required")
    db.execute(
        "INSERT OR IGNORE INTO music_identifiers "
        "(item_id, identifier_type, value, description) VALUES (?, ?, ?, ?)",
        (item_id, identifier_type, value, (description or "").strip() or None),
    )


def remove_identifier(db, item_id: int, identifier_id: int) -> bool:
    cursor = db.execute(
        "DELETE FROM music_identifiers WHERE id = ? AND item_id = ?",
        (identifier_id, item_id),
    )
    return cursor.rowcount > 0

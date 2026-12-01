"""A pre-Households-1b database: the state before migrations 79-89 ran.

Every unit test starts from a database `init_db()` already booted, so each
rebuilt table already has its per-household key and `_rebuild_key` is a
no-op. A test of the rebuild needs the old shape: `SCHEMA`, every string
entry up to `LAST`, and the bootstrap tables as they stood then (G98).
`tests/test_membership_migration.py` builds its v89 database the same way,
with the `household_invites` CREATE stripped from the bootstrap tables.
"""

import sqlite3

from app.database import MIGRATIONS, SCHEMA
from tests.conftest import bootstrap_sql_before, replay_entry

LAST = 78


def build_v78(path) -> sqlite3.Connection:
    """A raw connection to a fresh v78 database at `path`, committed, empty."""
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > LAST:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(bootstrap_sql_before(LAST))
    conn.commit()
    return conn

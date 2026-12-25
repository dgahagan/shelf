import pytest

from app.database import get_db
from app.services import copy_locator, item_copies, item_write, locations
from tests.conftest import _insert_foreign_location


def _seed(db):
    root = locations.create_location(db, 'Room')
    shelf = locations.create_location(db, 'Shelf', parent_id=root)
    child = locations.create_location(db, 'Child', parent_id=shelf)
    item = item_write.insert_item(db, title='Target <safe>', owned=0)
    copies = []
    for number in range(1, 10):
        copies.append(item_copies.insert_copy(db, {
            'item_id': item, 'copy_number': number, 'location_id': shelf,
            'position_order': number, 'is_primary': number == 1,
            'copy_barcode': f'LOCATE-{number}',
            'missing_since': '2026-01-02' if number == 5 else None,
        }))
    nested = item_copies.insert_copy(db, {'item_id': item, 'copy_number': 10, 'location_id': child})
    db.commit()
    return item, copies, root, shelf, child, nested


def test_exact_copy_hierarchy_window_and_no_writes(db):
    item, copies, root, shelf, child, nested = _seed(db)
    before = db.total_changes
    db.execute('BEGIN')
    context = copy_locator.context(db, item, copies[4])
    assert context['copy']['id'] == copies[4]
    assert context['copy']['copy_number'] == 5
    assert context['copy']['copy_barcode'] == 'LOCATE-5'
    assert context['copy']['missing_since'] == '2026-01-02'
    assert [n['id'] for n in context['ancestors']] == [root, shelf]
    assert context['hierarchy_complete'] is True
    assert [r['copy_id'] for r in context['window']] == copies[1:8]
    assert nested not in [r['copy_id'] for r in context['window']]
    assert db.total_changes == before


@pytest.mark.parametrize('which,expected', [(0, 4), (4, 7), (8, 4)])
def test_window_edges_are_bounded(db, which, expected):
    item, copies, *_ = _seed(db)
    db.execute('BEGIN')
    assert len(copy_locator.context(db, item, copies[which])['window']) == expected


def test_null_tied_missing_and_trashed_neighbors_stay_honest(db):
    item, copies, *_ = _seed(db)
    db.execute('UPDATE item_copies SET position_order = NULL WHERE id = ?', (copies[4],))
    db.execute('UPDATE item_copies SET position_order = 2 WHERE id = ?', (copies[2],))
    item_copies.trash_copy(db, copies[3])
    db.commit()
    db.execute('BEGIN')
    context = copy_locator.context(db, item, copies[1])
    assert [r['copy_id'] for r in context['window']] == [copies[n] for n in [0, 1, 2, 5, 6]]
    assert context['window'][1]['position_count'] == 2
    context = copy_locator.context(db, item, copies[4])
    assert context['window'][-1]['position_order'] is None
    assert context['window'][-1]['missing_since'] == '2026-01-02'


@pytest.mark.parametrize('damage', ['unlocated', 'cycle', 'deep', 'missing'])
def test_incomplete_location_never_guesses_or_repairs(db, damage):
    item, copies, root, shelf, *_ = _seed(db)
    if damage == 'unlocated':
        db.execute('UPDATE item_copies SET location_id = NULL WHERE id = ?', (copies[4],))
    elif damage == 'cycle':
        db.execute('UPDATE locations SET parent_id = ? WHERE id = ?', (shelf, root))
    elif damage == 'deep':
        previous = root
        for n in range(35):
            previous = locations.create_location(db, f'Deep {n}', parent_id=previous)
        db.execute('UPDATE item_copies SET location_id = ? WHERE id = ?', (previous, copies[4]))
    else:
        # Deliberately seed a corrupt legacy parent, then restore FK enforcement.
        db.commit()
        db.execute('PRAGMA foreign_keys = OFF')
        db.execute('UPDATE locations SET parent_id = 999999 WHERE id = ?', (root,))
        db.commit()
        db.execute('PRAGMA foreign_keys = ON')
    db.commit()
    before = db.total_changes
    db.execute('BEGIN')
    context = copy_locator.context(db, item, copies[4])
    assert context['copy']['id'] == copies[4]
    assert len(context['ancestors']) <= copy_locator.MAX_ANCESTORS
    assert context['hierarchy_complete'] == (damage == 'unlocated')
    if damage == 'unlocated':
        assert context['location'] is None and context['window'] == []
    assert db.total_changes == before


def test_one_snapshot_even_when_copy_moves_during_read(db):
    item, copies, root, shelf, child, _ = _seed(db)
    db.execute('BEGIN')

    class MoveAfterRead:
        in_transaction = True
        moved = False

        def execute(self, sql, params):
            cursor = db.execute(sql, params)
            if not self.moved:
                self.moved = True
                with get_db() as writer:
                    writer.execute('BEGIN IMMEDIATE')
                    item_copies.update_copy(writer, copies[4], {'location_id': child})
                    writer.execute('UPDATE locations SET label = ? WHERE id = ?', ('New label', shelf))
            return cursor

    context = copy_locator.context(MoveAfterRead(), item, copies[4])
    assert context['copy']['location_id'] == shelf
    assert context['location']['label'] == 'Shelf'
    assert context['window'][3]['copy_id'] == copies[4]
    db.rollback()
    assert db.execute('SELECT location_id FROM copies_live WHERE id = ?', (copies[4],)).fetchone()[0] == child


@pytest.mark.parametrize('role', ['viewer_client', 'editor_client', 'admin_client'])
def test_native_page_roles_escaping_and_exact_links(db, request, role):
    client = request.getfixturevalue(role)
    item, copies, root, shelf, child, _ = _seed(db)
    response = client.get(f'/item/{item}/copies/{copies[4]}/locate?location_id={child}&return_to=https://example.invalid')
    assert response.status_code == 200
    assert 'Target &lt;safe&gt;' in response.text
    assert 'LOCATE-5' in response.text and 'missing since 2026-01-02' in response.text
    assert f'/browse?location_filter={shelf}' in response.text
    assert f'/locations/{shelf}/arrange' in response.text
    assert f'/item/{item}#copy-{copies[4]}' in response.text
    assert 'example.invalid' not in response.text
    assert f'data-testid="locate-copy-{copies[4]}"' in client.get(f'/item/{item}').text


def test_no_position_without_a_location(db, viewer_client):
    """A position means nothing off its shelf, and a copy saved before 0.154.1
    can name another library's location."""
    item, copies, *_ = _seed(db)
    db.execute('UPDATE item_copies SET location_id = ? WHERE id = ?',
               (_insert_foreign_location(db), copies[4]))
    db.commit()
    text = viewer_client.get(f'/item/{item}/copies/{copies[4]}/locate').text
    assert 'No recorded location' in text and 'Theirs' not in text
    assert 'Recorded position:</dt> <dd class="inline">Not recorded</dd>' in text
    text = viewer_client.get(f'/item/{item}/copies/{copies[5]}/locate').text
    assert 'Recorded position:</dt> <dd class="inline">6</dd>' in text


@pytest.mark.parametrize('reason', ['wrong-item', 'trashed-item', 'trashed-copy', 'missing'])
def test_pair_refusals_are_generic(db, viewer_client, reason):
    item, copies, *_ = _seed(db)
    target_item, target_copy = item, copies[4]
    if reason == 'wrong-item':
        target_item = item_write.insert_item(db, title='Other')
    elif reason == 'trashed-item':
        item_write.trash_item(db, item)
    elif reason == 'trashed-copy':
        item_copies.trash_copy(db, target_copy)
    else:
        target_copy = 999999
    db.commit()
    response = viewer_client.get(f'/item/{target_item}/copies/{target_copy}/locate')
    assert response.status_code == 404
    assert response.text == 'Copy not found'


def test_snapshot_required_and_subpath_navigation(db, viewer_client, with_base_path):
    item, copies, *_ = _seed(db)
    with pytest.raises(ValueError, match='read transaction'):
        copy_locator.context(db, item, copies[4])
    response = viewer_client.get(f'/item/{item}/copies/{copies[4]}/locate')
    assert response.status_code == 200
    assert f'href="{with_base_path}/item/{item}#copy-{copies[4]}"' in response.text

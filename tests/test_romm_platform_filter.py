import re
from urllib.parse import parse_qs

import pytest

from app import browse_filters
from app.services import browse_counts, browse_query, item_write
from tests.test_features_gate import off


@pytest.fixture
def platforms(db):
    ids = []
    for title, source in [('Same title', 'romm'), ('Same title', 'romm'), ('Local game', 'manual')]:
        ids.append(item_write.insert_item(db, title=title, media_type='video_game', source=source))
    for rom, item, platform in [('a', ids[0], '11'), ('b', ids[0], '11'), ('c', ids[1], '22')]:
        db.execute('INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, ?)', (rom, item, platform))
    db.commit()
    return ids


def _ids(html):
    return [int(x) for x in re.findall(r'<a\b[^>]*\bdata-item-id="(\d+)"', html)]


def test_distinct_items_cross_counts_and_local_labels(db, platforms):
    values = browse_query.read_values({'romm_platform': '11', 'source_filter': 'romm'})
    before = db.total_changes
    result = browse_query.page(db, values, page=1, per_page=50)
    assert [r['id'] for r in result.rows] == [platforms[0]]
    assert result.total == 1
    counts = browse_counts.filter_counts(db, values, result.total)
    assert counts['romm_platform_counts'] == {'11': 1, '22': 1}
    assert counts['romm_platform_labels'] == {'11': 'RomM · 11', '22': 'RomM · 22'}
    assert counts['source_counts'] == {'romm': 1}
    assert db.total_changes == before


@pytest.mark.parametrize('path', ['/browse', '/api/search'])
@pytest.mark.parametrize('platform,which', [('11', 0), ('22', 1), ('stale', None), ("x' OR 1=1 --", None)])
def test_initial_fragment_and_zero_result_selection(db, viewer_client, platforms, path, platform, which):
    response = viewer_client.get(path, params={'romm_platform': platform})
    assert response.status_code == 200
    assert _ids(response.text) == ([] if which is None else [platforms[which]])
    assert response.text.count('id="romm-platform-filter"') == 1
    assert 'name="romm_platform"' in response.text
    if which is None:
        assert '(0)</option>' in response.text


def test_v1_scalar_filter_and_openapi_are_derived(db, viewer_client, platforms):
    response = viewer_client.get('/api/v1/items?romm_platform=11')
    assert response.status_code == 200
    assert response.json()['total'] == 1
    assert [r['id'] for r in response.json()['items']] == [platforms[0]]
    schema = viewer_client.get('/api/v1/openapi.json').json()
    assert any(p['name'] == 'romm_platform' for p in schema['paths']['/api/v1/items']['get']['parameters'])
    assert viewer_client.get('/api/v1/items?romm_platform=11&romm_platform=22').status_code == 422


def test_trash_feature_off_and_empty_catalogue(db, viewer_client, platforms):
    item_write.trash_item(db, platforms[0])
    db.commit()
    response = viewer_client.get('/browse?romm_platform=11')
    assert _ids(response.text) == []
    off('romm')
    response = viewer_client.get('/browse?romm_platform=11')
    assert _ids(response.text) == []
    assert 'id="romm-platform-filter"' not in response.text
    assert 'name="romm_platform" value="11"' in response.text
    assert 'romm-card-action' not in response.text


def test_opaque_ids_are_round_tripped_and_escaped(db, viewer_client):
    key = 'opaque & <id> / +'
    item = item_write.insert_item(db, title='Opaque attachment', media_type='video_game')
    db.execute('INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, ?)', ('opaque', item, key))
    db.commit()
    qs = browse_filters.querystring({'romm_platform': key})
    assert parse_qs(qs)['romm_platform'] == [key]
    response = viewer_client.get('/browse?' + qs)
    assert _ids(response.text) == [item]
    assert 'opaque &amp; &lt;id&gt;' in response.text


def test_subpath_filter_link_contract(db, viewer_client, platforms, with_base_path):
    response = viewer_client.get('/browse?romm_platform=11')
    assert _ids(response.text) == [platforms[0]]
    assert f'hx-get="{with_base_path}/api/search"' in response.text


def test_feature_off_selection_can_still_be_cleared(viewer_client, platforms):
    """The chip's x blanks the hidden input and fires change; with RomM off the
    input must still carry the request, or the filter can only be cleared by
    "Clear all" (diff review of #236)."""
    off("romm")
    html = viewer_client.get("/browse?romm_platform=11").text
    hidden = re.search(r'<input type="hidden" name="romm_platform"[^>]*>', html)
    assert hidden, "feature-off selection should render as a hidden input"
    assert 'hx-trigger="change"' in hidden.group(0)
    assert "/api/search" in hidden.group(0)

from html.parser import HTMLParser

import pytest

from app.services import author_index, card_credits, item_write


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.anchors = []
        self.open_anchor = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            assert not self.open_anchor, 'nested item/creator anchor'
            self.open_anchor = True
            self.anchors.append(dict(attrs))

    def handle_endtag(self, tag):
        if tag == 'a':
            self.open_anchor = False


def test_batch_uses_one_read_and_original_spelling(db):
    item_write.insert_item(db, title='First spelling', authors='Stanislaw Lem')
    item_id = item_write.insert_item(db, title='Later spelling', authors='Stanisław Lem, Ken Liu - translator')
    rows = db.execute('SELECT id, authors FROM items_live').fetchall()
    statements = []
    before = db.total_changes
    db.set_trace_callback(statements.append)
    try:
        credits = card_credits.for_items(db, rows)
    finally:
        db.set_trace_callback(None)
    assert len(statements) == 1
    assert db.total_changes == before
    assert credits[item_id]['name'] == 'Stanisław Lem'
    assert credits[item_id]['more'] is True
    assert credits[item_id]['id'] == author_index.authors_for(db, item_id)[0][0]
    assert card_credits.for_items(db, []) == {}


@pytest.mark.parametrize('state', ['unindexed', 'stale', 'trashed'])
def test_no_guessed_or_trashed_identity(db, state):
    item_id = item_write.insert_item(db, title='Unlinked', authors='Original Person')
    row = dict(db.execute('SELECT id, authors FROM items_live WHERE id = ?', (item_id,)).fetchone())
    if state == 'unindexed':
        db.execute('DELETE FROM item_authors WHERE item_id = ?', (item_id,))
    elif state == 'stale':
        row['authors'] = 'Someone Else'
    else:
        item_write.trash_item(db, item_id)
    assert card_credits.for_items(db, [row]) == {}


@pytest.mark.parametrize('path', ['/browse', '/api/search', '/api/search?page=2&per_page=1'])
def test_initial_and_fragment_links_are_separate_escaped_targets(db, viewer_client, path):
    raw = 'A <script>alert(1)</script> & B, Reader - narrator'
    for title in ['One', 'Two']:
        item_write.insert_item(db, title=title, authors=raw)
    db.commit()
    response = viewer_client.get(path)
    assert response.status_code == 200
    html = response.text
    links = Links(html).anchors
    creators = [link for link in links if 'data-creator-link' in link]
    assert creators
    assert all(link['href'].startswith('/browse?author_filter=') for link in creators)
    assert '<script>alert(1)</script>' not in html
    assert 'A &lt;script&gt;alert(1)&lt;/script&gt; &amp; B' in html
    assert 'Full credit:' in html and 'Reader - narrator' in html
    assert 'data-item-id=' in html


def test_unmatched_credit_is_plain_and_list_is_unchanged(db, viewer_client):
    item_id = item_write.insert_item(db, title='Plain credit', authors='Unindexed Credit')
    db.execute('DELETE FROM item_authors WHERE item_id = ?', (item_id,))
    db.commit()
    assert 'data-creator-link' not in viewer_client.get('/browse').text
    assert 'Unindexed Credit' in viewer_client.get('/browse').text
    assert 'data-creator-link' not in viewer_client.get('/api/search?view=list').text


def test_subpath_is_preserved(db, viewer_client, with_base_path):
    item_write.insert_item(db, title='Mounted', authors='Mounted Creator')
    db.commit()
    links = Links(viewer_client.get('/browse').text).anchors
    assert any(link.get('href', '').startswith(with_base_path + '/browse?author_filter=') for link in links)

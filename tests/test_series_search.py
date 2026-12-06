"""GET /series?q= — the searchable series list (plain GET form, no JS)."""
import re

from tests.conftest import _insert_item


def _seed(db):
    _insert_item(db, title="H1", isbn="9789000080101", series_name="Harbor Saga", series_position=1)
    _insert_item(db, title="H2", isbn="9789000080118", series_name="Harlan Tales", series_position=1)
    _insert_item(db, title="Z1", isbn="9789000080125", series_name="Zenith Cycle", series_position=1)
    _insert_item(db, title="Loose", isbn="9789000080132", media_type="book")
    db.commit()


def _cards(body):
    return body.count('data-testid="series-card"')


def _datalist(body):
    return re.search(r'<datalist id="series-names">(.*?)</datalist>', body, re.S).group(1)


def test_q_lists_only_matching_cards(viewer_client, db):
    _seed(db)
    body = viewer_client.get("/series?q=har").text
    assert _cards(body) == 2
    assert "Zenith Cycle" not in body.split('<datalist')[0]
    assert "2 series match" in body


def test_no_unassigned_card_when_q_is_set(viewer_client, db):
    _seed(db)
    assert 'data-testid="unassigned-card"' in viewer_client.get("/series").text
    assert 'data-testid="unassigned-card"' not in viewer_client.get("/series?q=har").text


def test_a_search_with_no_match_shows_the_search_empty_state(viewer_client, db):
    _seed(db)
    body = viewer_client.get("/series?q=nomatchxyz").text
    assert 'data-testid="series-search-empty"' in body
    assert "No series yet" not in body
    assert 'data-testid="series-search-clear"' in body
    assert "0 series match" in body


def test_an_empty_q_behaves_like_no_q(viewer_client, db):
    _seed(db)
    plain = viewer_client.get("/series").text
    for url in ("/series?q=", "/series?q=%20%20"):
        body = viewer_client.get(url).text
        assert _cards(body) == _cards(plain) == 3
        assert 'data-testid="unassigned-card"' in body
        assert 'data-testid="series-search-clear"' not in body


def test_the_search_box_shows_for_a_library_with_series_not_for_an_empty_one(viewer_client, db):
    assert 'data-testid="series-search"' not in viewer_client.get("/series").text
    _seed(db)
    assert 'data-testid="series-search"' in viewer_client.get("/series").text


def test_the_datalist_holds_every_name_even_when_q_narrows_the_list(editor_client, db):
    _seed(db)
    body = editor_client.get("/series?q=harb").text
    assert _cards(body) == 1
    datalist = _datalist(body)
    assert '<option value="Zenith Cycle">' in datalist
    assert '<option value="Harlan Tales">' in datalist


def test_the_match_line_escapes_and_breaks_user_text(viewer_client, db):
    _seed(db)
    body = viewer_client.get("/series?q=%3Cb%3Ex").text
    assert "<b>x" not in body
    assert "&lt;b&gt;x" in body
    assert re.search(r'class="[^"]*wrap-anywhere[^"]*"[^>]*data-testid="series-search-count"', body)


def test_the_match_line_is_singular_for_one(viewer_client, db):
    _seed(db)
    assert "1 series matches" in viewer_client.get("/series?q=zenith").text

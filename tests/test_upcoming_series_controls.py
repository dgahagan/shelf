"""Series-off hides only controls which cannot work, not release radar itself."""

import pytest

from tests.test_features_gate import assert_json_403, off
from tests.test_upcoming_page import _release, _watch


@pytest.mark.parametrize("role", ["viewer", "editor", "admin"])
@pytest.mark.parametrize("populated", [False, True])
@pytest.mark.parametrize("series_on", [False, True])
def test_series_controls_follow_the_flag_without_mutating_rows(request, db, role, populated, series_on):
    client = request.getfixturevalue(role + "_client")
    if populated:
        watch = _watch(db, "A & B")
        _release(db, watch, 81234, "Next volume", pos=2.5)
    db.commit()
    if not series_on:
        off("series")
    before = [tuple(r) for r in db.execute("SELECT * FROM release_watches ORDER BY id")]
    releases_before = [tuple(r) for r in db.execute("SELECT * FROM upcoming_releases ORDER BY id")]
    response = client.get("/upcoming")
    assert response.status_code == 200
    assert 'href="/series"' in response.text if series_on else 'href="/series"' not in response.text
    editable = role != "viewer" and populated
    assert response.text.count('data-testid="upcoming-row-wishlist"') == int(editable)
    assert response.text.count('data-testid="upcoming-row-dismiss"') == int(editable)
    assert response.text.count('data-testid="upcoming-row-stop"') == int(editable and series_on)
    if populated:
        assert "A &amp; B #2.5" in response.text
    assert [tuple(r) for r in db.execute("SELECT * FROM release_watches ORDER BY id")] == before
    assert [tuple(r) for r in db.execute("SELECT * FROM upcoming_releases ORDER BY id")] == releases_before


def test_series_off_preserves_dismiss_and_existing_endpoint_refusals(editor_client, db):
    watch = _watch(db, "Dune")
    release = _release(db, watch, 81235, "Next Dune")
    db.commit()
    off("series")
    assert_json_403(editor_client.post("/api/series/Dune/watch", data={"watch": "0"}), "series", "Series")
    response = editor_client.post(f"/api/upcoming/{release}/dismiss", headers={"HX-Request": "true"})
    assert response.status_code == 200
    assert db.execute("SELECT dismissed FROM upcoming_releases WHERE id = ?", (release,)).fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM release_watches").fetchone()[0] == 1


@pytest.mark.parametrize("series_on", [False, True])
def test_feature_controls_keep_the_url_prefix(editor_client, db, with_base_path, series_on):
    watch = _watch(db, "Prefix & Series")
    release = _release(db, watch, 81236, "Prefixed announcement")
    db.commit()
    if not series_on:
        off("series")
    response = editor_client.get("/upcoming")
    assert f'hx-post="{with_base_path}/api/upcoming/{release}/dismiss"' in response.text
    if series_on:
        assert f'href="{with_base_path}/series"' in response.text
        assert f'hx-post="{with_base_path}/api/series/Prefix%20%26%20Series/watch"' in response.text
    else:
        assert f'href="{with_base_path}/series"' not in response.text
        assert "upcoming-row-stop" not in response.text

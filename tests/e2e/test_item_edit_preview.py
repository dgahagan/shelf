"""Real upload previews and Alpine destruction; no artwork/save API rewrite."""

from pathlib import Path

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import insert_item


pytestmark = pytest.mark.e2e
IMAGE = Path(__file__).resolve().parents[2] / "static/icons/icon-192.png"


@pytest.mark.parametrize("clear", [False, True])
def test_native_upload_preview_replacement_clear_and_teardown(live_server, authed_page, clear):
    page = authed_page
    item = insert_item(live_server["data_dir"], title=f"Temporary preview {clear}", isbn=f"97870100000{int(clear):02d}")
    page.add_init_script("""(() => {
        window.__previewRevocations = [];
        const revoke = URL.revokeObjectURL.bind(URL);
        URL.revokeObjectURL = function(url) { window.__previewRevocations.push(url); revoke(url); };
    })()""")
    page.goto(f"{live_server['url']}/item/{item}/edit")
    root = page.locator('[x-data="coverDrop"]')
    picker = root.locator('input[type="file"]')
    preview = root.locator('img[alt="Cover preview"]')
    picker.set_input_files(IMAGE)
    expect(preview).to_be_visible()
    first = preview.get_attribute("src")
    assert first.startswith("blob:") and preview.evaluate("img => img.decode().then(() => img.naturalWidth)") == 192
    picker.set_input_files({"name": "replacement.png", "mimeType": "image/png", "buffer": IMAGE.read_bytes()})
    expect(preview).not_to_have_attribute("src", first)
    second = preview.get_attribute("src")
    assert second.startswith("blob:") and second != first
    assert page.evaluate("window.__previewRevocations") == [first]
    assert preview.evaluate("img => img.decode().then(() => img.naturalWidth)") == 192
    if clear:
        picker.set_input_files([])
        expect(preview).to_be_hidden()
        assert page.evaluate("window.__previewRevocations") == [first, second]
    page.evaluate("document.querySelector('[x-data=\"coverDrop\"]').remove()")
    revoked = page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => resolve(window.__previewRevocations)))")
    assert revoked == [first, second]
    # None of those client-side resource changes saved a cover or metadata.
    with page.expect_response(lambda response: f"/api/items/{item}" in response.url):
        page.locator('form[action$="/api/items/%d?reading_as=self"] button[type="submit"]' % item).click()
    page.wait_for_url(f"{live_server['url']}/item/{item}")

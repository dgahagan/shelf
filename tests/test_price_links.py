"""Price links: the eBay site, and which links reach Store Mode."""
import pytest

from app.database import get_db, set_setting
from app.services import custom_links, price_links
from app.services.custom_links import CustomLink

URL = "/api/settings/price-links"
SOLD = "https://www.ebay.co.uk/sch/i.html?LH_Sold=1&LH_Complete=1&_nkw="


def _sent(client):
    return client.get("/api/store/data").json()["price_links"]


def _store(key, value):
    with get_db() as db:
        set_setting(db, key, value)


def test_off_until_an_admin_picks_a_site_and_off_again(admin_client):
    page = admin_client.get("/settings").text
    options = page[page.index('id="price_links_ebay_host"'):]
    options = options[:options.index("</select>")]
    assert "selected" not in options and options.index('value=""') < options.index('value="ebay.com"')
    assert options.index('value="ebay.com"') < options.index('value="ebay.co.uk"')
    assert _sent(admin_client) == []

    admin_client.post(URL, data={"price_links_ebay_host": "ebay.co.uk"})
    assert '<option value="ebay.co.uk" selected>' in admin_client.get("/settings").text
    assert _sent(admin_client) == [
        {"name": "eBay sold, by barcode", "url": SOLD + "{barcode}"},
        {"name": "eBay sold, by title", "url": SOLD + "{title}"}]

    admin_client.post(URL, data={"price_links_ebay_host": ""})
    assert _sent(admin_client) == []


@pytest.mark.parametrize("stored", ["ebay.example", "evil.example/ebay.com", "EBAY.COM", "1"])
def test_a_stored_site_that_is_not_on_the_list_is_off(admin_client, stored):
    _store(price_links.SETTING, stored)
    assert _sent(admin_client) == []


def test_only_a_server_admin_may_choose(editor_client):
    resp = editor_client.post(URL, data={"price_links_ebay_host": "ebay.com"}, follow_redirects=False)
    assert resp.status_code == 403
    assert _sent(editor_client) == []


def test_a_viewer_gets_the_links(viewer_client):
    _store(price_links.SETTING, "ebay.co.uk")
    assert len(_sent(viewer_client)) == 2


def test_a_custom_link_goes_along_only_with_the_barcode_alone(admin_client):
    """The phone knows no author, and a path would lead to Shelf itself."""
    _store(custom_links.SETTING, custom_links.dump([
        CustomLink("CeX", "https://shop.example/?q={barcode}"),
        CustomLink("Title", "https://shop.example/?q={title}"),
        CustomLink("Both", "https://shop.example/{barcode}/{title}"),
        CustomLink("Path", "/s?q={barcode}"),
        CustomLink("Fixed", "https://shop.example/"),
    ]))
    assert _sent(admin_client) == [{"name": "CeX", "url": "https://shop.example/?q={barcode}"}]

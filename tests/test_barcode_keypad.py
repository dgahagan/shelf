"""The typed-barcode fields open the number pad and carry a keyboard toggle."""
import re

import pytest


def _tag(html, element_id):
    return re.search(r'<[a-z]+\b[^>]*\bid="%s"[^>]*>' % re.escape(element_id), html).group(0)


@pytest.mark.parametrize("path,field_id", [
    ("/scan", "isbn-input"),
    ("/shelf-fill", "shelf-fill-barcode"),
])
def test_barcode_field_opens_numeric_with_a_toggle(admin_client, path, field_id):
    html = admin_client.get(path).text
    field = _tag(html, field_id)
    assert 'inputmode="numeric"' in field
    assert "data-keypad-field" in field
    toggles = re.findall(r'<button\b[^>]*data-keypad-toggle[^>]*>', html)
    assert len(toggles) == 1
    assert 'type="button"' in toggles[0]
    assert f'aria-controls="{field_id}"' in toggles[0]
    assert 'aria-pressed="false"' in toggles[0]

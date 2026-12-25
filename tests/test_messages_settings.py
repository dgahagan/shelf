"""The Settings texts a service builds, in the reader's language."""
import json
import re

import pytest

from app import crypto, features
from app.routers import settings as settings_routes
from app.services import price_alerts, release_radar
from tests.conftest import _insert_borrower, _insert_item, in_language
from tests.test_settings_features import _confirm, _loan, _share

STAMP = "1790000000"  # 2026-09-21 14:13 UTC


# ── "Last run" ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("language, never", [("de", "nie"), ("fr", "Jamais"), ("it", "Mai"),
                                             ("zh_Hans", "从未"), ("", "Never")])
def test_a_job_that_never_ran(admin_client, language, never):
    admin_client.post("/api/account/language", data={"language": language})
    page = admin_client.get("/settings").text
    for card in ("price-alert-last-run", "release-radar-last-run"):
        line = re.search(rf'data-testid="{card}">([^<]+)<', page).group(1)
        assert re.search(rf"[:：]\s*{never}$", line), line


@pytest.mark.parametrize("summary, german_text, english", [
    ({"looked_up": 12, "failed": 0}, "12 geprüft", "12 checked"),
    ({"looked_up": 1, "failed": 1, "status": 401}, "1 geprüft, 1 fehlgeschlagen (ISBNdb hat den API-Schlüssel abgelehnt)",
     "1 checked, 1 failed (ISBNdb refused the API key)"),
    ({"looked_up": 2, "failed": 2, "status": 429}, "2 geprüft, 2 fehlgeschlagen (Anfragelimit von ISBNdb erreicht)",
     "2 checked, 2 failed (ISBNdb rate limit)"),
    ({"looked_up": 2, "failed": 2, "status": None}, "2 geprüft, 2 fehlgeschlagen (keine Antwort von ISBNdb)",
     "2 checked, 2 failed (no response from ISBNdb)"),
    ({"looked_up": 2, "failed": 2, "status": 500}, "2 geprüft, 2 fehlgeschlagen (ISBNdb antwortete mit HTTP 500)",
     "2 checked, 2 failed (ISBNdb answered HTTP 500)"),
])
def test_the_last_price_check(summary, german_text, english):
    for locale, text, dash in (("de", german_text, "–"), ("en", english, "—")):
        with in_language(locale):
            assert price_alerts.describe_last_run(STAMP, json.dumps(summary)) == f"2026-09-21 14:13 UTC {dash} {text}"


@pytest.mark.parametrize("outcome, german_why, english_why", [
    ("rejected", "Hardcover hat das Token abgelehnt", "Hardcover refused the token"),
    ("rate_limited", "Anfragelimit von Hardcover erreicht", "Hardcover rate limit"),
    ("no_credential", "kein Hardcover-Token", "no Hardcover token"),
])
def test_the_last_release_check(outcome, german_why, english_why):
    summary = json.dumps({"checked": 9, "not_found": 2, "failed": 1, "outcome": outcome})
    with in_language("de"):
        assert release_radar.describe_last_run(STAMP, summary) == (
            "2026-09-21 14:13 UTC – 9 geprüft, 2 auf Hardcover nicht gefunden, "
            f"1 fehlgeschlagen (keine brauchbare Antwort von Hardcover), abgebrochen: {german_why}")
    with in_language("en"):
        assert release_radar.describe_last_run(STAMP, summary) == (
            "2026-09-21 14:13 UTC — 9 checked, 2 not found on Hardcover, "
            f"1 failed (no usable answer from Hardcover), stopped: {english_why}")


# ── What turning a feature off does ───────────────────────────────────────────

@pytest.mark.parametrize("count, german_text, english", [
    (1, "1 aktiver Freigabelink funktioniert dann nicht mehr für die Personen, denen du ihn geschickt hast.",
     "1 active share link stops working for the people you sent them to."),
    (2, "2 aktive Freigabelinks funktionieren dann nicht mehr für die Personen, denen du sie geschickt hast.",
     "2 active share links stop working for the people you sent them to."),
])
def test_the_share_link_warning(german, db, count, german_text, english):
    for i in range(count):
        _share(db, f"token-{i}")
    db.commit()
    assert german_text in _confirm(german.get("/settings").text, "share")
    with in_language("en"):
        assert features._probe_share_links() == (count, english)


@pytest.mark.parametrize("loans, people, german_text, english", [
    (1, 1, "1 offene Ausleihe an 1 Person bleibt erfasst, aber die Erinnerungen an überfällige Rückgaben pausieren.",
     "1 open loan to 1 borrower stays recorded, but overdue reminders pause."),
    (2, 1, "2 offene Ausleihen an 1 Person bleiben erfasst, aber die Erinnerungen an überfällige Rückgaben pausieren.",
     "2 open loans to 1 borrower stay recorded, but overdue reminders pause."),
    (2, 2, "2 offene Ausleihen an 2 Personen bleiben erfasst, aber die Erinnerungen an überfällige Rückgaben pausieren.",
     "2 open loans to 2 borrowers stay recorded, but overdue reminders pause."),
])
def test_the_lending_warning(german, db, loans, people, german_text, english):
    borrowers = [_insert_borrower(db, name) for name in ("Ann", "Bob")[:people]]
    for i in range(loans):
        _loan(db, _insert_item(db, title=f"Book {i}", isbn=None), borrowers[i % people])
    db.commit()
    assert german_text in _confirm(german.get("/settings").text, "lending")
    with in_language("en"):
        assert features._probe_open_loans() == (loans, english)


# ── Three refusals ────────────────────────────────────────────────────────────

def test_a_borrower_with_a_loan_and_a_location_that_is_gone(german):
    assert "Diese Person hat noch etwas ausgeliehen – nimm es zurück" in (
        german.get("/settings?borrower_error=active").text)
    resp = german.post("/api/intake/confirm", json={"location_id": 999, "books": [{"title": "Dune"}]})
    assert resp.json()["message"] == "Der gewählte Ort existiert nicht mehr – wähle einen anderen Ort"


def test_every_backup_refusal_is_known_to_the_catalog(german):
    """`crypto` stays free of translation, so the route lists its texts to have them extracted."""
    sealed = crypto.encrypt_backup(b"data", "right")
    texts = []
    for data in (b"plain", sealed):
        with pytest.raises(ValueError) as refused:
            crypto.decrypt_backup(data, "wrong")
        texts.append(str(refused.value))
    assert set(texts) == set(settings_routes.BACKUP_REFUSALS)
    resp = german.post("/api/settings/restore", files={"file": ("a.db.enc", sealed)}, data={"passphrase": "wrong"})
    assert resp.json() == {"ok": False, "message": "Falsche Passphrase oder beschädigte Sicherungsdatei"}

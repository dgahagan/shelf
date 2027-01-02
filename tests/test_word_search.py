"""Browse search by words and its "best" sort (#347, and the series half of #341)."""

import re

import pytest
from starlette.datastructures import QueryParams

from app.i18n import current_locale
from app.services import browse_query, word_search

BOOKS = {
    "together": ("Maple & Willow Together", {"authors": "Lori Nichols"}),
    "apart": ("Maple & Willow Apart", {"authors": "Lori Nichols"}),
    "tea": ("Fancy Nancy: Tea for Two", {"authors": "Jane O'Connor"}),
    "party": ("Fancy Nancy: Puppy Party", {"authors": "Jane O'Connor"}),
    "lilly": ("Lilly's Purple Plastic Purse", {"authors": "Kevin Henkes"}),
    "moon": ("Max and the Tag-Along Moon", {"authors": "Floyd Cooper"}),
    "jose": ("José Feeds the World", {}),
    "sad": ("When I Feel Sad: The Way Out", {}),
    "feel": ("The Way I Feel", {"authors": "Janan Cain"}),
    "max": ("Max und Moritz", {"authors": "Wilhelm Busch"}),
    "ete": ("L’Été", {"authors": "Albert Camus"}),
    "fools": ("Stworzenie świata", {"authors": "Łukasz Żółw"}),
    "titan_zh": ("进击的巨人", {"authors": "谏山创"}),
    "titan_ja": ("進撃の巨人", {"authors": "諫山創", "original_title": "Attack on Titan"}),
    "gakkou": ("ガラスの仮面", {"authors": "美内すずえ"}),
    "cpp": ("C++ in Depth", {}),
    "csharp": ("Learning C#", {}),
    "cats": ("Cats of the World #3", {}),
    "saga": ("Sunlight on the Snow Leopard", {"series_name": "Magic Tree House"}),
    "hobbit": ("The Hobbit", {"authors": "J. R. R. Tolkien", "narrator": "Rob Inglis", "asin": "B0099RKRTI"}),
    "rings": ("The Two Towers", {"authors": "J.R.R. Tolkien", "upc": "046442345678"}),
    "malcolm": ("Malcolm X.", {"authors": "J. K. Author"}),
    "thai": ("ที่นี่มีแมว", {}),
    "thai_other": ("ทานมา", {}),
    "hindi": ("हिन्दी की किताब", {}),
    "hindi_other": ("हम नदी पर", {}),
    "andersen": ("The Snow Queen", {"authors": "Hans Christian Andersen"}),
    "uno": ("Uno Deluxe", {}),
    "deluxe": ("Scrabble Deluxe", {}),
}


@pytest.fixture()
def books(db):
    ids = {}
    for n, (key, (title, extra)) in enumerate(BOOKS.items()):
        row = {"title": title, "isbn": f"97800000{n:05d}", "created_at": f"2026-01-{n + 1:02d} 00:00:00", **extra}
        ids[key] = db.execute(
            f"INSERT INTO items ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values())).lastrowid
    db.commit()
    return ids


@pytest.fixture()
def locale():
    tokens = []
    yield lambda lang: tokens.append(current_locale.set(lang))
    for token in reversed(tokens):
        current_locale.reset(token)


def _find(ids, q, sort=""):
    from app.database import get_db

    with get_db() as conn:
        values = browse_query.read_browse_values(QueryParams({"q": q, **({"sort": sort} if sort else {})}))
        result = browse_query.page(conn, values, page=1, per_page=50)
    names = {v: k for k, v in ids.items()}
    assert result.total == len(result.rows)
    return [names[r["id"]] for r in result.rows]


@pytest.mark.parametrize("q", ["maple and willow", "maple & willow", "WILLOW maple", "nichols willow", "map wil"])
def test_every_main_word_in_any_order(books, q):
    assert set(_find(books, q)) == {"together", "apart"}


@pytest.mark.parametrize("q, key", [
    ("fancy nancy tea", "tea"), ("tea oconnor", "tea"), ("tea o'connor", "tea"), ("lillys purple", "lilly"),
    ("lilly’s purple", "lilly"), ("tag along moon", "moon"), ("jose world", "jose"), ("snow leopard magic tree", "saga"),
    ("ete camus", "ete"), ("l'ete camus", "ete"), ("lukasz zolw", "fools"), ("978000000 tea", None), ("maple tea", None)])
def test_accents_punctuation_and_fields(books, q, key):
    assert _find(books, q) == ([key] if key else [])


@pytest.mark.parametrize("q, keys", [
    ("c++", {"cpp"}), ("depth c++", {"cpp"}), ("c# learning", {"csharp"}), ("C#", {"csharp"}), ("cats 3", {"cats"}), ("cats #3", {"cats"})])
def test_a_sign_that_belongs_to_the_word_counts(books, q, keys):
    assert set(_find(books, q)) == keys


@pytest.mark.parametrize("q", ["jrr tolkien", "J.R.R. Tolkien", "J. R. R. Tolkien", "tolkien j.r.", "j r r tolkien", "J R R Tolkien"])
def test_initials_are_one_word_however_they_are_spaced(books, q):
    assert set(_find(books, q)) == {"hobbit", "rings"}


def test_initials_are_not_joined_across_two_fields(books):
    assert _find(books, "jk author malcolm") == ["malcolm"]


@pytest.mark.parametrize("q, key", [("ที่นี่", "thai"), ("แมว ที่นี่", "thai"), ("हिन्दी", "hindi"), ("किताब हिन्दी", "hindi"), ("नदी", "hindi_other")])
def test_a_vowel_sign_stays_in_its_word(books, q, key):
    assert _find(books, q) == [key]


@pytest.mark.parametrize("text, folded", [
    ("မြန်မာ", " မြန်မာ "), ("ភាសាខ្មែរ", " ភាសាខ្មែរ "), ("क्\u200dष", " क्ष "), ("קָטָן", " קטן "), ("\u2764\ufe0f Love", " love ")])
def test_only_marks_that_belong_to_the_word_are_kept(text, folded):
    assert word_search.fold(text) == folded


def test_an_ampersand_alone_is_only_the_plain_text(books):
    assert set(_find(books, "&")) == {"together", "apart"}
    assert "andersen" in _find(books, "and")


@pytest.mark.parametrize("q", ["\uff06", "\ufe60"])
def test_a_wide_ampersand_alone_finds_no_word(books, q):
    assert "andersen" not in _find(books, q)


@pytest.mark.parametrize("text, folded", [
    ("J K Rowling", " jk rowling "), ("C S Lewis", " cs lewis "), ("Vitamin C", " vitamin c "), ("Malcolm X", " malcolm x "),
    ("Plan B C++", " plan b c++ "), ("i w lesie", " i w lesie "), ("Lilly's X", " lillys x "), ("я в", " я в ")])
def test_only_initials_are_joined_without_dots(text, folded):
    assert word_search.fold(text) == folded


def test_a_series_name_finds_its_books(books):
    assert _find(books, "magic tree house") == ["saga"]


@pytest.mark.parametrize("q, key", [
    ("巨人", {"titan_zh", "titan_ja"}), ("进击", {"titan_zh"}), ("击的巨", {"titan_zh"}), ("巨人 进击", {"titan_zh"}),
    ("巨人 諫山", {"titan_ja"}), ("撃の", {"titan_ja"}), ("ガラス", {"gakkou"}), ("仮面 ガラス", {"gakkou"}), ("titan 巨人", {"titan_ja"}),
    ("ラスの", {"gakkou"}), ("カラス", set())])
def test_scripts_without_spaces(books, q, key):
    assert set(_find(books, q)) == key


def test_nothing_the_plain_text_finds_is_lost(books, db):
    """Every piece of every title, author, narrator, UPC and ASIN, and of the ISBN, as the search before this one matched it."""
    columns = ("authors", "original_title", "narrator", "upc", "asin")
    texts = [t for title, extra in BOOKS.values() for t in (title, *map(extra.get, columns)) if t]
    pieces = {t[a:b] for t in texts for a in range(len(t)) for b in (a + 1, a + 2, a + 5, len(t)) if b <= len(t)}
    pieces |= {"0000", "00003", "%", "_", "-", "&", "'", " ", "%a"}
    for piece in sorted(pieces):
        like = f"%{piece}%"
        before = {r[0] for r in db.execute(
            "SELECT id FROM items WHERE isbn LIKE ? OR title LIKE ? OR " + " OR ".join(f"{c} LIKE ?" for c in columns),
            [like] * (len(columns) + 2))}
        assert before <= {books[k] for k in _find(books, piece)}, piece


def test_small_words_follow_the_language(books, locale):
    assert _find(books, "max and moritz") == ["max"]  # "and" is small in English
    assert _find(books, "max & moritz") == ["max"]
    assert _find(books, "max und moritz") == ["max"]
    assert _find(books, "maple und willow") == []     # "und" is not
    locale("de")
    assert set(_find(books, "maple und willow")) == {"together", "apart"}
    assert set(_find(books, "maple and willow")) == {"together", "apart"}  # the title's "&" is an "and"
    assert _find(books, "max & moritz") == ["max"]
    assert _find(books, "max and moritz") == []


def test_a_word_with_another_meaning_is_not_small(books, locale):
    locale("it")
    assert _find(books, "uno deluxe") == ["uno"]
    locale("fr")
    assert word_search.main_words("le vent est") == ["vent", "est"]


def test_a_language_without_a_list_needs_every_word(books, locale):
    locale("zh_Hans")
    assert "zh_Hans" not in word_search.SMALL_WORDS
    assert _find(books, "max and moritz") == []
    assert set(_find(books, "maple & willow")) == {"together", "apart"}


def test_the_lists_are_folded_and_belong_to_a_translation():
    from app.i18n import LOCALE_DIR

    shipped = {"en"} | {p.name for p in LOCALE_DIR.iterdir() if p.is_dir()}
    assert set(word_search.SMALL_WORDS) <= shipped
    for words in word_search.SMALL_WORDS.values():
        assert word_search.fold(words).split() == words.split()


def test_only_small_words_are_all_needed(books):
    assert word_search.main_words("to the") == ["to", "the"]


@pytest.mark.parametrize("q", ["!!!", "%", "-", "&", "& &", " ", ""])
def test_a_search_without_a_word_is_only_the_plain_text(q):
    assert word_search.condition(q) is None
    assert word_search.order(q) is None


# --- the order --------------------------------------------------------------------

def test_best_match_first(books):
    assert _find(books, "the way i feel") == ["feel", "sad"]
    assert _find(books, "fancy nancy", "best") == ["party", "tea"]  # they tie, so by title
    assert _find(books, "fancy nancy t")[0] == "tea"
    assert _find(books, "fancy nancy party") == ["party"]


def test_newest_keeps_its_meaning(books):
    assert _find(books, "the way i feel", "newest") == ["feel", "sad"]
    assert _find(books, "maple willow", "newest") == ["apart", "together"]
    assert _find(books, "maple willow", "oldest") == ["together", "apart"]
    assert _find(books, "maple willow", "title_desc") == ["together", "apart"]


def test_best_without_a_search_is_newest(books):
    assert _find(books, "", "best") == _find(books, "", "newest") == list(reversed(BOOKS))
    assert _find(books, " ", "best") == _find(books, " ", "newest")


def test_only_browse_ranks_when_no_sort_is_named():
    for query, sort in (("q=moon", "best"), ("q=moon&sort=", "best"), ("q=moon&sort=newest", "newest"),
                        ("q=moon&sort=oldest", "oldest"), ("", "newest"), ("q=%20", "newest")):
        assert browse_query.read_browse_values(QueryParams(query))["sort"] == sort, query
    assert browse_query.read_values(QueryParams("q=moon"))["sort"] == "newest"


@pytest.mark.parametrize("route", ["/browse", "/api/search"])
@pytest.mark.parametrize("sort, key", [("", "best"), ("newest", "newest"), ("title_asc", "title_asc")])
def test_a_later_page_keeps_the_sort(viewer_client, books, route, sort, key, monkeypatch):
    from app.routers import pages

    monkeypatch.setattr(pages, "DEFAULT_PAGE_SIZE", 1)
    query = {"q": "maple willow", "per_page": 1, **({"sort": sort} if sort else {})}
    html = viewer_client.get(route, params=query if route != "/browse" else {k: v for k, v in query.items() if k != "per_page"}).text
    url = re.search(r'hx-get="(/api/search\?[^"]*page=2[^"]*)"', html).group(1).replace("&amp;", "&")
    assert browse_query.read_browse_values(QueryParams(url.split("?")[1]))["sort"] == key


@pytest.mark.parametrize("query, sent", [("", []), ("q=moon", []), ("sort=newest", ["newest"]), ("q=moon&sort=title_asc", ["title_asc"])])
def test_the_form_without_javascript_sends_the_sort_the_address_names(viewer_client, query, sent):
    form = re.search(r"<noscript>.*?</form>", viewer_client.get(f"/browse?{query}").text, re.S).group(0)
    assert re.findall(r'name="sort" value="([^"]*)"', form) == sent


def test_the_api_ranks_only_when_asked(client, viewer_user, db, books):
    from tests.test_api_v1_items import _bearer

    headers = _bearer(db, viewer_user)
    client.cookies.clear()

    def titles(**params):
        return [i["title"] for i in client.get("/api/v1/items", params=params, headers=headers).json()["items"]]

    assert titles(q="maple willow") == titles(q="maple willow", sort="newest") == [BOOKS["apart"][0], BOOKS["together"][0]]
    assert titles(q="willow together maple", sort="best") == [BOOKS["together"][0]]


def _close(text):
    """The ids under Close matches, in order; None when the section is absent."""
    if 'data-testid="close-matches"' not in text:
        return None
    section = re.search(r'data-testid="close-matches".*?</section>', text, re.S).group(0)
    return [int(i) for i in re.findall(r'/item/(\d+)"', section)]


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
@pytest.mark.parametrize("q, found", [
    ("maple and willow aprt", ["apart", "together"]),
    ("fancy nancy zebra party", ["party", "tea"]),
    ("willow zebra", ["apart", "together"]),        # one of two is half
    ("willow zebra giraffe", None),                 # one of three is not
    ("willow and", None),                           # found, so nothing is close
    ("zebra", None), ("&", None), ("", None),
])
def test_close_matches_when_nothing_has_every_word(viewer_client, books, path, q, found):
    close = _close(viewer_client.get(path, params={"q": q}).text)
    assert close == (None if found is None else [books[k] for k in found])


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_close_matches_keep_the_other_filters_and_stay_out_of_the_results(viewer_client, db, books, path):
    db.execute("UPDATE items SET media_type = 'comic' WHERE id = ?", (books["tea"],))
    db.execute("UPDATE items SET deleted_at = '2026-02-01' WHERE id = ?", (books["apart"],))
    db.commit()
    both = {"q": "fancy nancy zebra party", "media_type_filter": "comic"}
    page = viewer_client.get(path, params=both).text
    assert _close(page) == [books["tea"]]
    assert 'data-testid="empty-state"' in page and "data-item-id" not in page
    assert _close(viewer_client.get(path, params={"q": "maple and willow aprt"}).text) == [books["together"]]


def test_close_matches_stop_at_their_limit(viewer_client, db, monkeypatch):
    for n in range(4):
        db.execute("INSERT INTO items (title, isbn) VALUES (?, ?)", (f"Nearprobe {n}", f"97811100{n:05d}"))
    db.commit()
    monkeypatch.setattr(browse_query, "MAX_CLOSE_MATCHES", 3)
    assert len(_close(viewer_client.get("/browse", params={"q": "nearprobe zebra"}).text)) == 3


def test_the_api_has_no_close_matches(client, viewer_user, db, books):
    from tests.test_api_v1_items import _bearer

    headers = _bearer(db, viewer_user)
    client.cookies.clear()
    answer = client.get("/api/v1/items", params={"q": "maple and willow aprt"}, headers=headers).json()
    assert answer["total"] == 0 and answer["items"] == [] and "close_matches" not in answer

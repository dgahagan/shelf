"""Tests for app.services.national — prefix-provider registry and the shared
MARC <-> ISO 639-1 language mapper. Pure logic, no app/db needed (see G14)."""

from app.services import bn, bne, bnf, dnb, kb, neodb, oszk, porbase, sbn
from app.services.national import (
    PREFIX_PROVIDERS,
    BOOK_LANGS,
    SEARCH_LANGS,
    book_lang_name,
    book_lang_options,
    iso_to_marc,
    provider_for,
    to_iso639_1,
)


# --- provider_for ---


class TestProviderFor:
    def test_french_groups_return_bnf(self):
        assert provider_for("9782253164074") is bnf  # 978-2
        assert provider_for("9791021000000") is bnf  # 979-10

    def test_french_group_does_not_swallow_neighbours(self):
        assert provider_for("9791221200454") is sbn  # 979-12 Italy
        assert provider_for("9791100000000") is None  # 979-11 Korea

    def test_chinese_groups_return_neodb(self):
        assert provider_for("9787544295390") is neodb  # 978-7 mainland China
        assert provider_for("9789577081193") is neodb  # 978-957 Taiwan
        assert provider_for("9789860000000") is neodb  # 978-986 Taiwan
        assert provider_for("9786267747858") is neodb  # 978-626 Taiwan
        assert provider_for("9789620000000") is neodb  # 978-962 Hong Kong
        assert provider_for("9789880000000") is neodb  # 978-988 Hong Kong

    def test_chinese_groups_do_not_swallow_neighbours(self):
        assert provider_for("9789896168285") is porbase  # 978-989 Portugal, beside 978-988
        assert provider_for("9789630000000") is oszk  # 978-963 Hungary, beside 978-962
        assert provider_for("9789580000000") is None  # 978-958 Colombia, beside 978-957
        assert provider_for("9786270000000") is None  # 978-627 Pakistan, beside 978-626
        assert provider_for("9789870000000") is None  # 978-987 Argentina, beside 978-986

    def test_german_group_returns_dnb(self):
        assert provider_for("9783161484100") is dnb

    def test_hungarian_groups_return_oszk(self):
        assert provider_for("9786155420818") is oszk
        assert provider_for("9789630000000") is oszk

    def test_polish_group_returns_bn(self):
        assert provider_for("9788375780635") is bn
        assert provider_for("9788386075652") is bn

    def test_polish_group_does_not_swallow_neighbours(self):
        assert provider_for("9788200000000") is None
        assert provider_for("9788408175940") is bne

    def test_italian_group_978_88_returns_sbn(self):
        assert provider_for("9788842092995") is sbn

    def test_italian_group_979_12_returns_sbn(self):
        assert provider_for("9791221200454") is sbn

    def test_dutch_group_978_90_returns_kb(self):
        assert provider_for("9789026101632") is kb

    def test_dutch_group_978_94_returns_kb(self):
        assert provider_for("9789400000000") is kb

    def test_portuguese_groups_return_porbase(self):
        assert provider_for("9789896168285") is porbase
        assert provider_for("9789722026673") is porbase

    def test_portuguese_group_does_not_swallow_neighbours(self):
        assert provider_for("9788535914849") is None  # 978-85 Brazil
        assert provider_for("9789730000000") is None  # 978-973 Romania

    def test_spain_groups_return_bne(self):
        assert provider_for("9788496689091") is bne  # 978-84
        assert provider_for("9791370090036") is bne  # 979-13

    def test_spain_groups_do_not_swallow_neighbours(self):
        assert provider_for("9788375780635") is bn  # 978-83 Poland
        assert provider_for("9788535914849") is None  # 978-85 Brazil
        assert provider_for("9791221200454") is sbn  # 979-12 Italy

    def test_brazilian_group_is_not_routed_to_sbn(self):
        # 978-85 (Brazil) — same 4-vs-5-digit trap as the Spain case above.
        assert provider_for("9788500000000") is None

    def test_czech_slovak_group_is_not_routed_to_sbn(self):
        # 978-80 (Czech/Slovak) — same 4-vs-5-digit trap as the Spain case above.
        assert provider_for("9788000000000") is None

    def test_english_group_returns_none(self):
        assert provider_for("9780134685991") is None

    def test_empty_returns_none(self):
        assert provider_for("") is None

    def test_none_like_returns_none(self):
        assert provider_for(None) is None  # type: ignore[arg-type]

    def test_longest_prefix_wins(self):
        # Register a narrower 5-digit sub-key alongside the existing 4-digit
        # "9783" key and confirm the longer, more specific key wins.
        sentinel = object()
        PREFIX_PROVIDERS["97831"] = sentinel  # type: ignore[assignment]
        try:
            assert provider_for("9783161484100") is sentinel
            # A prefix that only matches the shorter key still resolves.
            assert provider_for("9783400000009") is dnb
        finally:
            del PREFIX_PROVIDERS["97831"]


# --- to_iso639_1 ---


class TestToIso639_1:
    def test_marc_ger_deu(self):
        assert to_iso639_1("ger") == "de"
        assert to_iso639_1("deu") == "de"

    def test_marc_eng(self):
        assert to_iso639_1("eng") == "en"

    def test_marc_fre_fra(self):
        assert to_iso639_1("fre") == "fr"
        assert to_iso639_1("fra") == "fr"

    def test_marc_spa(self):
        assert to_iso639_1("spa") == "es"

    def test_marc_ita(self):
        assert to_iso639_1("ita") == "it"

    def test_marc_dut_nld(self):
        assert to_iso639_1("dut") == "nl"
        assert to_iso639_1("nld") == "nl"

    def test_marc_por(self):
        assert to_iso639_1("por") == "pt"

    def test_marc_swe(self):
        assert to_iso639_1("swe") == "sv"

    def test_marc_dan(self):
        assert to_iso639_1("dan") == "da"

    def test_marc_jpn(self):
        assert to_iso639_1("jpn") == "ja"

    def test_marc_rus(self):
        assert to_iso639_1("rus") == "ru"

    def test_marc_chi_zho(self):
        assert to_iso639_1("chi") == "zh"
        assert to_iso639_1("zho") == "zh"

    def test_marc_kor(self):
        assert to_iso639_1("kor") == "ko"

    def test_marc_pol(self):
        assert to_iso639_1("pol") == "pl"

    def test_marc_cze_ces(self):
        assert to_iso639_1("cze") == "cs"
        assert to_iso639_1("ces") == "cs"

    def test_marc_nor(self):
        assert to_iso639_1("nor") == "no"

    def test_marc_hun(self):
        assert to_iso639_1("hun") == "hu"

    def test_openlibrary_languages_prefix_strip(self):
        assert to_iso639_1("/languages/ger") == "de"
        assert to_iso639_1("/languages/eng") == "en"

    def test_bcp47_subtag(self):
        assert to_iso639_1("de-DE") == "de"
        assert to_iso639_1("en-US") == "en"

    def test_plain_two_letter_passthrough(self):
        assert to_iso639_1("de") == "de"

    def test_unknown_code_passthrough_lowercased(self):
        assert to_iso639_1("xyz") == "xyz"
        assert to_iso639_1("XYZ") == "xyz"

    def test_none_returns_none(self):
        assert to_iso639_1(None) is None

    def test_empty_returns_none(self):
        assert to_iso639_1("") is None


# --- iso_to_marc ---


class TestIsoToMarc:
    def test_all_search_langs_never_keyerror(self):
        for code in SEARCH_LANGS:
            # Must not raise; result may be None for codes with no MARC form
            # such as "no" if unmapped, but must not blow up.
            iso_to_marc(code)

    def test_de_maps_to_ger_first(self):
        assert iso_to_marc("de") == "ger"

    def test_fr_maps_to_fre_first(self):
        assert iso_to_marc("fr") == "fre"

    def test_nl_maps_to_dut_first(self):
        assert iso_to_marc("nl") == "dut"

    def test_zh_maps_to_chi_first(self):
        assert iso_to_marc("zh") == "chi"

    def test_cs_maps_to_cze_first(self):
        assert iso_to_marc("cs") == "cze"

    def test_unknown_returns_none(self):
        assert iso_to_marc("xx") is None

    def test_none_returns_none(self):
        assert iso_to_marc(None) is None

    def test_all_16_search_langs_have_marc_forms(self):
        # Every SEARCH_LANGS code corresponds to a MARC code used in the
        # forward mapping table, so the reverse lookup should resolve for
        # all 16 (no dead entries in the dropdown).
        for code in SEARCH_LANGS:
            assert iso_to_marc(code) is not None, f"{code} has no MARC form"


# --- SEARCH_LANGS ---


class TestSearchLangs:
    def test_expected_codes_and_count(self):
        expected = [
            "en", "de", "fr", "es", "it", "nl", "pt", "sv",
            "da", "no", "pl", "cs", "ja", "ru", "zh", "ko",
        ]
        assert list(SEARCH_LANGS.keys()) == expected

    def test_display_names(self):
        assert SEARCH_LANGS["en"] == "English"
        assert SEARCH_LANGS["de"] == "German"
        assert SEARCH_LANGS["fr"] == "French"
        assert SEARCH_LANGS["ja"] == "Japanese"
        assert SEARCH_LANGS["zh"] == "Chinese"

    def test_every_code_is_valid_iso639_1_form(self):
        for code in SEARCH_LANGS:
            assert len(code) == 2
            assert code == code.lower()


# --- BOOK_LANGS ---


class TestBookLangs:
    def test_membership_pinned_as_a_set(self):
        assert len(BOOK_LANGS) == 61
        expected = set(SEARCH_LANGS) | {
            "zh-Hant", "zh-Hans", "ca", "eu", "gl", "hu", "ga", "oc", "ar",
            "bg", "hr", "et", "fi", "el", "he", "hi", "is", "id", "la", "lv",
            "lt", "fa", "ro", "sr", "sk", "sl", "tr", "uk", "vi", "cy", "gd",
            "eo", "th", "ms", "bn", "ta", "sw", "af", "mt", "sq", "mk", "bs",
            "be", "lb", "ur",
        }
        assert set(BOOK_LANGS) == expected

    def test_search_langs_keep_their_names(self):
        for code, name in SEARCH_LANGS.items():
            assert BOOK_LANGS[code] == name

    def test_covers_every_marc_value(self):
        from app.services.national import MARC_TO_ISO639_1

        assert set(MARC_TO_ISO639_1.values()) <= set(BOOK_LANGS)

    def test_every_code_but_the_scripts_has_a_marc_form(self):
        for code in BOOK_LANGS:
            if code in ("zh-Hant", "zh-Hans"):
                continue
            assert iso_to_marc(code) is not None, code

    def test_the_16_marc_forms_are_unchanged(self):
        got = [iso_to_marc(c) for c in SEARCH_LANGS]
        assert got == (
            "eng ger fre spa ita dut por swe dan nor pol cze jpn rus chi kor"
        ).split()

    def test_new_marc_codes_map(self):
        assert to_iso639_1("gle") == "ga"
        assert to_iso639_1("oci") == "oc"
        assert to_iso639_1("/languages/wel") == "cy"
        assert to_iso639_1("zh-Hant") == "zh"

    def test_book_lang_name(self):
        assert book_lang_name("zh-hant") == "Chinese (Traditional)"
        assert book_lang_name("gle") == "Irish"
        assert book_lang_name("ENG") == "English"
        assert book_lang_name("ca") == "Catalan"
        assert book_lang_name("pt-BR") == "pt-BR"
        assert book_lang_name("klingon") == "klingon"
        assert book_lang_name("") == ""

    def test_options_sorted_by_translated_name(self):
        from app import i18n

        opts = book_lang_options()
        assert len(opts) == 61
        assert opts == sorted(opts, key=lambda p: (p[1].casefold(), p[0]))
        codes = [c for c, _ in opts]
        assert codes.index("cs") < codes.index("en")
        token = i18n.current_locale.set("de")
        try:
            de_codes = [c for c, _ in book_lang_options()]
        finally:
            i18n.current_locale.reset(token)
        assert de_codes.index("en") < de_codes.index("cs")

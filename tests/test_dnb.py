"""Tests for app.services.dnb — DNB SRU MARC21-xml metadata client."""

import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
import pytest
import respx

from app.services import dnb

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestDnbLookup:
    @respx.mock
    @pytest.mark.asyncio
    async def test_single_hit_returns_full_metadata(self):
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text=_fixture("dnb_sru_9783608963762.xml"))
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9783608963762", client)

        assert result.outcome == "found"
        meta = result.payload
        assert meta["title"] == "Kurze Antworten auf große Fragen"
        # 100 $a "Hawking, Stephen W." inverted to display order. The two
        # 700 entries are translators ($4 trl / $e Übersetzer) and must be
        # excluded — only author-relator added entries join the list.
        assert meta["authors"] == "Stephen W. Hawking"
        assert meta["publisher"] == "Klett-Cotta"
        assert meta["publish_year"] == 2018
        assert meta["page_count"] == 252
        assert meta["language"] == "de"  # MARC "ger" mapped to ISO 639-1
        assert meta["isbn10"] == "3608963766"
        assert "description" not in meta

    @respx.mock
    @pytest.mark.asyncio
    async def test_second_fixture_hit(self):
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text=_fixture("dnb_sru_9783423148566.xml"))
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9783423148566", client)

        assert result.outcome == "found"
        meta = result.payload
        assert meta["title"] == "Matou"
        assert meta["subtitle"] == "Roman"
        assert meta["authors"] == "Michael Köhlmeier"
        assert meta["publisher"] == "dtv"
        assert meta["publish_year"] == 2023
        assert meta["page_count"] == 954
        assert meta["language"] == "de"  # MARC "ger" mapped to ISO 639-1
        assert meta["isbn10"] == "342314856X"

    @respx.mock
    @pytest.mark.asyncio
    async def test_multi_record_takes_first_with_title(self):
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text=_fixture("dnb_sru_multi_9783596294312.xml"))
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9783596294312", client)

        assert result.outcome == "found"
        meta = result.payload
        assert meta["title"] == "Buddenbrooks"
        assert meta["authors"] == "Thomas Mann"
        # First record in the fixture is the 2025 Fischer Taschenbuch reissue.
        assert meta["publish_year"] == 2025
        assert meta["publisher"] == "Fischer Taschenbuch"
        assert meta["page_count"] == 843

    @respx.mock
    @pytest.mark.asyncio
    async def test_nonsort_markers_stripped_and_related_work_entry_not_an_author(self):
        # Live record (test-drive Observations 1 and 2): 245 $a carries DNB's
        # U+0098/U+009C non-sorting markers around "Das", and a 700 with $t
        # (the Czech original) names the 100 author again with no relator.
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text=_fixture("dnb_sru_9783518368770.xml"))
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9783518368770", client)

        assert result.outcome == "found"
        meta = result.payload
        assert meta["title"] == "Das Leben ist anderswo"
        assert not any(0x80 <= ord(ch) <= 0x9F for ch in meta["title"])
        assert meta["authors"] == "Milan Kundera"
        assert meta["subtitle"] == "Roman"
        assert meta["publisher"] == "Suhrkamp"
        assert meta["publish_year"] == 1989  # "[1989]"
        assert meta["page_count"] == 367

    def test_parse_record_dedupes_same_author_across_100_and_700(self):
        # No $t and no relator: the benefit-of-the-doubt branch still applies,
        # but the same person (here under a different spelling) is one author.
        xml = """<record xmlns="http://www.loc.gov/MARC21/slim">
          <datafield tag="245"><subfield code="a">Solaris</subfield></datafield>
          <datafield tag="100"><subfield code="a">Lem, Stanisław</subfield></datafield>
          <datafield tag="700"><subfield code="a">Lem, Stanislaw</subfield></datafield>
          <datafield tag="700"><subfield code="a">Rottensteiner, Franz</subfield></datafield>
        </record>"""
        import xml.etree.ElementTree as ET
        meta = dnb._parse_record(ET.fromstring(xml))
        assert meta["authors"] == "Stanisław Lem, Franz Rottensteiner"

    @respx.mock
    @pytest.mark.asyncio
    async def test_no_hit_is_no_match(self):
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text=_fixture("dnb_sru_nohit.xml"))
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9780000000156", client)
        assert result.outcome == "no_match"

    @respx.mock
    @pytest.mark.asyncio
    async def test_malformed_xml_is_no_match_without_raising(self):
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text="<not><valid&xml")
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9783608963762", client)
        assert result.outcome == "no_match"

    @respx.mock
    @pytest.mark.asyncio
    async def test_http_error_is_transport_failed_without_raising(self):
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(500)
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9783608963762", client)
        assert result.outcome == "transport_failed"
        assert result.status == 500

    @respx.mock
    @pytest.mark.asyncio
    async def test_connection_error_is_transport_failed(self):
        respx.get("https://services.dnb.de/sru/dnb").mock(
            side_effect=httpx.ConnectError("boom")
        )
        async with httpx.AsyncClient() as client:
            result = await dnb.lookup("9783608963762", client)
        assert result.outcome == "transport_failed"

    @respx.mock
    @pytest.mark.asyncio
    async def test_rate_limiter_invoked(self, monkeypatch):
        calls = []

        async def fake_rate_limit():
            calls.append(1)

        monkeypatch.setattr(dnb, "_rate_limit", fake_rate_limit)
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text=_fixture("dnb_sru_nohit.xml"))
        )
        async with httpx.AsyncClient() as client:
            await dnb.lookup("9780000000156", client)

        assert calls == [1]


def _record(*fields) -> ET.Element:
    """A MARC record from (tag, {subfield code: text}) pairs."""
    record = ET.Element(f"{{{dnb.MARC_NS}}}record")
    for tag, subfields in fields:
        field = ET.SubElement(record, f"{{{dnb.MARC_NS}}}datafield", tag=tag)
        for code, text in subfields.items():
            ET.SubElement(field, f"{{{dnb.MARC_NS}}}subfield", code=code).text = text
    return record


class TestDnbSeries:
    META = {"title": "Der Köder", "authors": "P. J. Tracy", "publisher": "Rowohlt-Taschenbuch-Verl."}

    @staticmethod
    def _ebook(volume="2", *, title="Der Köder", author="Tracy, P. J.", publisher="Rowohlt E-Book",
               series="Monkeewrench"):
        return _record(
            ("100", {"a": author}), ("245", {"a": title}), ("264", {"b": publisher}),
            ("490", {"a": series, "v": volume}),
        )

    @pytest.mark.parametrize("fields, series", [
        # The volume is part of the title, as in every manga
        ([("245", {"a": "Black butler", "n": "26"})], ("Black butler", 26)),
        ([("245", {"a": "Codex Alera", "n": "[Bd. 02].", "p": "Im Schatten des Fürsten"})], ("Codex Alera", 2)),
        ([("245", {"a": "Chocolate vampire", "n": "6,5."})], ("Chocolate vampire", 6.5)),
        # An author's series, before a volume number of the title
        ([("245", {"a": "Cibola brennt"}), ("800", {"t": "\x98The\x9c expanse", "v": "4. Roman"})], ("The expanse", 4)),
        ([("245", {"a": "Asterix Mundart", "n": "71"}), ("800", {"t": "Asterix snackt platt", "v": "6"})],
         ("Asterix snackt platt", 6)),
        ([("245", {"a": "Der Fall Rose"}), ("800", {"t": "Die Rochus-Rose-Romane", "v": "Band 1"})],
         ("Die Rochus-Rose-Romane", 1)),
        # Not a volume: a paperback line's running number, a year, no number
        ([("245", {"a": "Der Köder"}), ("490", {"a": "Rororo", "v": "24305"}), ("830", {"a": "Piper", "v": "145"})], None),
        ([("245", {"a": "Deutsche Literatur", "n": "1984"})], None),
        ([("245", {"a": "Pendragon", "n": "[...]"})], None),
        # Not a series: a name that fits any author
        ([("245", {"a": "Ausgewählte Werke", "n": "Bd. 2."})], None),
        ([("245", {"a": "Beton"}), ("800", {"t": "Werke", "v": "Bd. 5"})], None),
    ])
    def test_series_of_the_record_itself(self, fields, series):
        meta = dnb._parse_record(_record(*fields))
        assert (meta.get("series_name"), meta.get("series_position")) == (series or (None, None))

    @pytest.mark.parametrize("worded, name", [
        ("Ein Fall für Tommy Bergmann", "Tommy Bergmann"),
        ("Julia Durant ermittelt", "Julia Durant"),
        ("Materna & Konarek ermitteln", "Materna & Konarek"),
        ("Die Marshall-Grade-Reihe", "Marshall Grade"),
        ("Myron-Bolitar-Reihe", "Myron Bolitar"),
        ("Die My Dear Sherlock-Reihe", "My Dear Sherlock"),
        ('Die "Flavia de Luce"-Reihe', "Flavia de Luce"),
        ("Karl Sortland ermittelt-Reihe", "Karl Sortland"),
        # Its own hyphen: only a name without spaces got them from "-Reihe"
        ("Seasons by the Sea - Die St. Ives-Reihe", "Seasons by the Sea - Die St. Ives"),
        # A series of its own, beside "Die Schule der magischen Tiere"
        ("Die Schule der magischen Tiere ermittelt", "Die Schule der magischen Tiere ermittelt"),
        # Part of the name
        ("Ein Fall für die Bullenbrüder", "Ein Fall für die Bullenbrüder"),
        ("Die Trisolaris-Trilogie", "Die Trisolaris-Trilogie"),
        ("Die Serie für Science-Fiction-Fans", "Die Serie für Science-Fiction-Fans"),
    ])
    def test_a_series_goes_by_its_bare_name(self, worded, name):
        series = dnb._series(self._ebook(series=worded), "490", "a", "v")
        assert series == {"series_name": name, "series_position": 2}

    @respx.mock
    @pytest.mark.asyncio
    async def test_ebook_names_the_series_a_paperback_does_not(self):
        """Recorded answers: the paperback is "Rororo 24305", its e-book "Monkeewrench 2"."""
        route = respx.get("https://services.dnb.de/sru/dnb").mock(side_effect=[
            httpx.Response(200, text=_fixture("dnb_sru_9783499243059.xml")),
            httpx.Response(200, text=_fixture("dnb_sru_ebook_9783499243059.xml")),
        ])
        async with httpx.AsyncClient() as client:
            meta = (await dnb.lookup("9783499243059", client)).payload
            assert "series_name" not in meta
            series = await dnb.ebook_series(meta, client)

        assert series == {"series_name": "Monkeewrench", "series_position": 2}
        query = route.calls.last.request.url.params["query"]
        assert query == 'tit="Der Köder" and atr="Tracy" and mat=online'

    async def _ask(self, *ebooks, meta=META):
        answer = ET.Element("records")
        answer.extend(ebooks)
        respx.get("https://services.dnb.de/sru/dnb").mock(
            return_value=httpx.Response(200, text=ET.tostring(answer, encoding="unicode"))
        )
        async with httpx.AsyncClient() as client:
            return await dnb.ebook_series(meta, client)

    @respx.mock
    @pytest.mark.asyncio
    async def test_two_ebooks_with_one_volume_agree(self):
        found = await self._ask(self._ebook(), self._ebook("Band 2: Der Köder", publisher="Rowohlt Repertoire"))
        assert found == {"series_name": "Monkeewrench", "series_position": 2}

    @respx.mock
    @pytest.mark.asyncio
    @pytest.mark.parametrize("ebooks", [
        [{"title": "Der Köder. Teil 1"}],
        [{"author": "Martin, P. D."}],
        [{"publisher": "Epubli Verlag"}],  # "Verlag" is no house
        [{"series": "Einzelbände"}],
        [{"volume": "24305"}],
        [{"volume": "2"}, {"volume": "3"}],
        [],
    ])
    async def test_no_series_when_in_doubt(self, ebooks):
        meta = {**self.META, "publisher": "Rowohlt Verlag"}
        assert await self._ask(*(self._ebook(**e) for e in ebooks), meta=meta) == {}

    @respx.mock
    @pytest.mark.asyncio
    @pytest.mark.parametrize("answer", [
        httpx.Response(429), httpx.Response(200, text="<not xml"), httpx.ConnectError("boom"),
    ], ids=["429", "not xml", "no network"])
    async def test_a_failure_costs_the_series_only(self, answer):
        respx.get("https://services.dnb.de/sru/dnb").mock(side_effect=[answer])
        async with httpx.AsyncClient() as client:
            assert await dnb.ebook_series(self.META, client) == {}

    @respx.mock
    @pytest.mark.asyncio
    async def test_the_title_brings_no_wildcard_and_no_quote_into_the_query(self):
        await self._ask(meta={**self.META, "title": 'Wer bin ich - und wenn "ja", wie viele?'})
        query = respx.calls.last.request.url.params["query"]
        assert query == 'tit="Wer bin ich - und wenn  ja , wie viele " and atr="Tracy" and mat=online'

    @respx.mock
    @pytest.mark.asyncio
    async def test_a_book_without_an_author_costs_no_request(self):
        async with httpx.AsyncClient() as client:
            assert await dnb.ebook_series({"title": "Duden"}, client) == {}
        assert not respx.calls

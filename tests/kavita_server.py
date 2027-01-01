"""A Kavita server in memory, with the real answers of Kavita 0.9.2 kept in
tests/fixtures/kavita (own test books, invented names; `first` is one state of
that server, `after` the state after renames, moves and removals)."""

import copy
import json
from pathlib import Path

import httpx

FIXTURES = Path(__file__).parent / "fixtures" / "kavita"
KEY = "kavita-test-key"
URL = "http://kavita.example:5000"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 4000


def answer(name: str) -> httpx.Response:
    kept = json.loads((FIXTURES / f"{name}.json").read_text())
    body = kept["body"]
    content = body.encode() if isinstance(body, str) else b"" if body is None else json.dumps(body).encode()
    return httpx.Response(kept["status"], headers=kept["headers"], content=content)


def body(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text())["body"]


class KavitaServer:
    def __init__(self, state: str = "first") -> None:
        self.requests: list[httpx.Request] = []
        self.fail: dict[str, object] = {}  # path or "path?query" -> response, or an exception to raise
        self.page_size = 200
        self.cover = httpx.Response(200, content=PNG)
        self.show(state)

    def show(self, state: str) -> None:
        self.libraries = body(f"{state}/libraries")
        self.series = {}
        for path in sorted((FIXTURES / state).glob("series-page-*.json")):
            self.series.update({row["id"]: row for row in body(f"{state}/{path.stem}")})
        self.volumes = {int(path.stem.split("-")[1]): body(f"{state}/{path.stem}")
                        for path in (FIXTURES / state).glob("volumes-*.json")}

    def add(self, series_id: int, chapter_id: int, title: str, *, library_id: int = 1, series: str | None = None,
            number: float = -100000, authors=("Ann Birch",), isbn: str = "", path: str | None = None,
            file_hash: str | None = None, files: int = 1, file_format: int = 3) -> dict:
        """One more book, in the shape of a real one. Returns its chapter."""
        self.series[series_id] = {**next(iter(self.series.values()), {}), "id": series_id,
                                  "libraryId": library_id, "name": series or title}
        volume = copy.deepcopy(body("first/volumes-1")[0])
        volume["minNumber"] = volume["maxNumber"] = number
        chapter = volume["chapters"][0]
        name = path or f"/books/{chapter_id}.epub"
        chapter.update(
            id=chapter_id, titleName=title, isbn=isbn, format=file_format, summary=None, language=None,
            writers=[{"id": n, "name": one} for n, one in enumerate(authors)],
            files=[{"filePath": name if not n else f"{name}.{n}",
                    "koreaderHash": file_hash or f"hash-{chapter_id}-{n}"} for n in range(files)])
        self.volumes.setdefault(series_id, []).append(volume)
        return chapter

    def only(self, *library_ids: int) -> None:
        self.libraries = [row for row in self.libraries if row["id"] in library_ids]

    def clear(self) -> None:
        self.series, self.volumes = {}, {}

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        for key in (path, f"{path}?{request.url.query.decode()}"):
            if key in self.fail:
                planned = self.fail[key]
                if isinstance(planned, Exception):
                    raise planned
                return planned
        if request.headers.get("x-api-key") != KEY:
            return answer("error-wrong-key")
        if path == "/api/Library/libraries":
            return httpx.Response(200, json=self.libraries)
        if path == "/api/Series/all-v2":
            library_id = int(json.loads(request.content)["statements"][0]["value"])
            rows = [row for row in self.series.values() if row["libraryId"] == library_id]
            start = (int(request.url.params["PageNumber"]) - 1) * self.page_size
            return httpx.Response(200, json=rows[start:start + self.page_size], headers={
                "Pagination": json.dumps({"totalItems": len(rows)})})
        if path == "/api/Series/volumes":
            return httpx.Response(200, json=self.volumes.get(int(request.url.params["seriesId"]), []))
        if path == "/api/Image/chapter-cover":
            return self.cover
        return answer("wrong-path-html")

    def install(self, monkeypatch) -> None:
        from app.services import kavita_sync

        real = httpx.AsyncClient

        def client(**kwargs):
            kwargs["transport"] = httpx.MockTransport(self.handle)
            return real(**kwargs)

        monkeypatch.setattr(kavita_sync.httpx, "AsyncClient", client)

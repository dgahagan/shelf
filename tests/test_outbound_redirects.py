"""Every followed redirect waits its turn at its own host (`outbound.follow`).

httpx's own redirect handling sends the next hop at once, past the limiter. So
`fetch` and `fetch_capped` send unfollowed and walk the chain themselves.
"""

import httpx
import pytest

from app.services import openlibrary, outbound

A = "https://a.test/start"
B = "https://b.test/end"


class Body(httpx.AsyncByteStream):
    """A streamed body that records how much was pulled, and its close."""

    def __init__(self, size: int):
        self.size = size
        self.pulled = 0
        self.closed = False

    async def __aiter__(self):
        for _ in range(self.size):
            self.pulled += 1
            yield b"x"

    async def aclose(self):
        self.closed = True


@pytest.fixture
def events(monkeypatch):
    """The acquires and the requests, in the order they happened."""
    seen: list[tuple[str, str]] = []

    async def acquire(host):
        seen.append(("acquire", host))

    async def no_sleep(_):
        return None

    monkeypatch.setattr(outbound, "acquire", acquire)
    monkeypatch.setattr(outbound, "_sleep", no_sleep)
    return seen


def _client(events, handler, **kwargs):
    def record(request):
        events.append(("request", request.url.host))
        return handler(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(record), **kwargs)


def _two_hops(request):
    if request.url.host == "a.test":
        return httpx.Response(302, headers={"Location": B})
    return httpx.Response(200, content=b"end")


async def _fetch(client, url=A, **kwargs):
    resp = await outbound.fetch(client, "GET", url, **kwargs)
    return resp, resp.content


async def _capped(client, url=A, **kwargs):
    return await outbound.fetch_capped(client, url, max_bytes=100, **kwargs)


both = pytest.mark.parametrize("get", [_fetch, _capped])

TWO_PACED_HOPS = [
    ("acquire", "a.test"), ("request", "a.test"),
    ("acquire", "b.test"), ("request", "b.test"),
]


@both
async def test_each_hop_waits_its_turn_at_its_own_host(events, get):
    async with _client(events, _two_hops) as c:
        resp, body = await get(c, follow_redirects=True)
    assert events == TWO_PACED_HOPS
    assert (resp.status_code, body, str(resp.url)) == (200, b"end", B)


@both
@pytest.mark.parametrize("options", [{}, {"follow_redirects": False}])
async def test_a_redirect_nobody_asked_to_follow_is_returned(events, get, options):
    async with _client(events, _two_hops) as c:
        resp, _ = await get(c, **options)
    assert resp.status_code == 302
    assert events == TWO_PACED_HOPS[:2]


@both
async def test_a_loop_ends_at_the_clients_own_limit(events, get):
    def loop(request):
        return httpx.Response(302, headers={"Location": A})

    async with _client(events, loop, max_redirects=3) as c:
        with pytest.raises(httpx.TooManyRedirects):
            await get(c, follow_redirects=True)
    # The first request, then exactly the three redirects httpx would follow,
    # each of them paced, and the whole chain is not retried.
    assert events == [("acquire", "a.test"), ("request", "a.test")] * 4


@both
async def test_a_dead_second_hop_costs_one_attempt_of_the_whole_chain(events, get):
    def handler(request):
        if request.url.host == "b.test" and events.count(("request", "b.test")) == 1:
            raise httpx.ConnectError("down")
        return _two_hops(request)

    async with _client(events, handler) as c:
        resp, body = await get(c, follow_redirects=True, retries=1)
    assert (resp.status_code, body) == (200, b"end")
    assert events == TWO_PACED_HOPS * 2


@both
async def test_a_second_hop_that_stays_dead_raises_after_the_last_attempt(events, get):
    def handler(request):
        if request.url.host == "b.test":
            raise httpx.ConnectError("down")
        return _two_hops(request)

    async with _client(events, handler) as c:
        with pytest.raises(httpx.ConnectError):
            await get(c, follow_redirects=True, retries=1)
    assert events == TWO_PACED_HOPS * 2


@both
async def test_the_credential_stays_and_the_timeout_goes_with_the_hop(events, get):
    """The client's own `auth` too: `send` would otherwise add it to each hop."""
    seen = {}

    def handler(request):
        seen[request.url.host] = request
        return _two_hops(request)

    async with _client(events, handler, auth=("user", "client-secret")) as c:
        await get(c, follow_redirects=True, timeout=7, headers={"X-Kept": "yes"})
    assert "authorization" in seen["a.test"].headers
    assert "authorization" not in seen["b.test"].headers
    assert seen["b.test"].headers["x-kept"] == "yes"
    assert seen["b.test"].extensions["timeout"]["read"] == 7


async def test_a_credential_header_is_not_sent_to_another_host(events):
    seen = {}

    def handler(request):
        seen[request.url.host] = request
        return _two_hops(request)

    async with _client(events, handler) as c:
        await _fetch(c, follow_redirects=True, headers={"Authorization": "Bearer secret"})
    assert seen["a.test"].headers["authorization"] == "Bearer secret"
    assert "authorization" not in seen["b.test"].headers


async def test_the_cap_reads_the_last_body_only(events):
    """A large body on a middle hop does not count, and is never read."""
    middle, last = Body(1000), Body(50)

    def handler(request):
        if request.url.host == "a.test":
            return httpx.Response(302, headers={"Location": B}, stream=middle)
        return httpx.Response(200, stream=last)

    async with _client(events, handler) as c:
        resp, body = await _capped(c, follow_redirects=True)
    assert body == b"x" * 50
    assert middle.pulled == 0
    assert middle.closed and last.closed


async def test_a_last_body_over_the_cap_is_none_and_closed(events):
    middle, last = Body(1), Body(1000)

    def handler(request):
        if request.url.host == "a.test":
            return httpx.Response(302, headers={"Location": B}, stream=middle)
        return httpx.Response(200, stream=last)

    async with _client(events, handler) as c:
        resp, body = await _capped(c, follow_redirects=True)
    assert (resp.status_code, body) == (200, None)
    assert last.pulled <= 101
    assert middle.closed and last.closed


async def test_every_hop_is_closed_when_the_chain_raises(events):
    bodies = []

    def loop(request):
        bodies.append(Body(1))
        return httpx.Response(302, headers={"Location": A}, stream=bodies[-1])

    async with _client(events, loop, max_redirects=2) as c:
        with pytest.raises(httpx.TooManyRedirects):
            await _capped(c, follow_redirects=True)
    assert len(bodies) == 3
    assert all(b.closed for b in bodies)


# --- Open Library calls `client.get` itself, then `follow` ------------------

OL = "openlibrary.org"


@pytest.mark.parametrize("call, path", [
    (lambda c: openlibrary.lookup("9780441172719", c), "/isbn/9780441172719.json"),
    (lambda c: openlibrary._fetch_work("/works/OL1W", c), "/works/OL1W.json"),
    (lambda c: openlibrary._fetch_author_name("/authors/OL1A", c), "/authors/OL1A.json"),
])
async def test_open_library_waits_for_the_redirected_request_too(events, call, path):
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == path:
            return httpx.Response(302, headers={"Location": "/moved.json"})
        return httpx.Response(200, json={"title": "Dune", "name": "Frank Herbert"})

    async with _client(events, handler) as c:
        answer = await call(c)
    assert answer is not None
    assert paths == [path, "/moved.json"]
    assert events == [("acquire", OL), ("request", OL)] * 2


async def test_an_open_library_redirect_loop_is_a_transport_failure(events):
    def loop(request):
        return httpx.Response(302, headers={"Location": str(request.url)})

    async with _client(events, loop) as c:
        result = await openlibrary.lookup("9780441172719", c)
    assert result.outcome == "transport_failed"

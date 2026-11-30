"""outbound.fetch_capped: pacing + retry shared with fetch, body bounded while streaming."""

import math

import httpx
import pytest

CHUNK = 64 * 1024


class Body(httpx.AsyncByteStream):
    """Async-generator body that counts chunks pulled and records the stream close."""

    def __init__(self, total: int):
        self.total = total
        self.pulled = 0
        self.closed = False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        sent = 0
        while sent < self.total:
            n = min(CHUNK, self.total - sent)
            self.pulled += 1
            sent += n
            yield b"x" * n

    async def aclose(self):
        self.closed = True


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def outbound(monkeypatch):
    from app.services import outbound as mod

    async def _nosleep(_):
        return None

    monkeypatch.setattr(mod, "_sleep", _nosleep)
    return mod


async def test_under_cap_returns_bytes(outbound):
    body = Body(3 * CHUNK)
    async with _client(lambda r: httpx.Response(200, stream=body)) as c:
        resp, data = await outbound.fetch_capped(
            c, "https://x.test/a", max_bytes=10 * CHUNK
        )
    assert resp.status_code == 200
    assert data == b"x" * (3 * CHUNK)
    assert body.closed


async def test_content_length_over_cap_not_read(outbound):
    body = Body(10 * CHUNK)
    headers = {"content-length": str(10 * CHUNK)}
    async with _client(
        lambda r: httpx.Response(200, headers=headers, stream=body)
    ) as c:
        resp, data = await outbound.fetch_capped(c, "https://x.test/a", max_bytes=CHUNK)
    assert data is None
    assert body.pulled == 0


async def test_streaming_past_cap_aborts_early(outbound):
    cap = 4 * CHUNK
    body = Body(10 * 1024 * 1024)
    async with _client(lambda r: httpx.Response(200, stream=body)) as c:
        resp, data = await outbound.fetch_capped(c, "https://x.test/a", max_bytes=cap)
    assert data is None
    assert body.pulled <= math.ceil(cap / CHUNK) + 1
    assert body.closed


async def test_404_returns_empty_without_reading(outbound):
    body = Body(CHUNK)
    async with _client(lambda r: httpx.Response(404, stream=body)) as c:
        resp, data = await outbound.fetch_capped(
            c, "https://x.test/a", max_bytes=10 * CHUNK
        )
    assert resp.status_code == 404
    assert data == b""
    assert body.pulled == 0
    assert body.closed


async def test_503_then_200_retried_once(outbound):
    calls = []
    bodies = [Body(10), Body(10)]

    def handler(r):
        calls.append(1)
        n = len(calls)
        return httpx.Response(503 if n == 1 else 200, stream=bodies[n - 1])

    async with _client(handler) as c:
        resp, data = await outbound.fetch_capped(c, "https://x.test/a", max_bytes=CHUNK)
    assert len(calls) == 2
    assert resp.status_code == 200
    assert data == b"x" * 10
    assert all(b.closed for b in bodies[1:])


async def test_retries_zero_connect_error_raises_at_once(outbound):
    calls = []

    def handler(r):
        calls.append(1)
        raise httpx.ConnectError("boom")

    async with _client(handler) as c:
        with pytest.raises(httpx.ConnectError):
            await outbound.fetch_capped(
                c, "https://x.test/a", max_bytes=CHUNK, retries=0
            )
    assert len(calls) == 1


async def test_closed_in_every_case(outbound):
    cases = [
        (200, 10, {}),
        (200, 10 * CHUNK, {"content-length": str(10 * CHUNK)}),
        (200, 10 * CHUNK, {}),
        (500, 10, {}),
    ]
    for status, size, headers in cases:
        body = Body(size)
        async with _client(
            lambda r: httpx.Response(status, headers=headers, stream=body)
        ) as c:
            await outbound.fetch_capped(
                c, "https://x.test/a", max_bytes=2 * CHUNK, retries=0
            )
        assert body.closed, (status, size, headers)

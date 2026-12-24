"""The JSON object a request body holds, for a route that reads it by hand."""

from fastapi import Request


async def json_object(request: Request) -> dict | None:
    """The body as a dict, or None when it is anything else.

    `RecursionError` is caught beside `ValueError`: a body nested too deep for
    Python's parser raises it, and it is no kind of `ValueError`. Broken JSON,
    bad UTF-8 and a number with too many digits all are.
    """
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return None
    return body if isinstance(body, dict) else None

"""What the page that opens next says: "Saved" after a save that leaves the page.

A toast shown before the page leaves goes with it, and a screen reader never hears it.
So the answer carries the message in a cookie, and `app.js` on the next page takes the
cookie away and shows it as a toast. A cookie works for both kinds of answer, the
redirect of a plain form and `HX-Redirect`. It is read once, so a reload and Back say
nothing. A page that never comes leaves nothing behind: the cookie is gone in seconds.
"""
from urllib.parse import quote

from fastapi import Request
from starlette.responses import Response

from app import config

COOKIE = "shelf_next_page_says"
_SECONDS = 20


def say(request: Request, response: Response, message: str, *, refused: bool = False) -> Response:
    """Let the page that opens after `response` show `message`, already translated.
    `refused` shows it as an error, for a form that has no other place for it.
    Only for an answer that a new page always follows. A script that sends the same
    request stays where it is, so it gets no cookie: only a form that the browser sends
    asks for text/html, and htmx names itself. (`Sec-Fetch-Mode` is missing over HTTP.)"""
    if request.headers.get("HX-Request") != "true" and "text/html" not in request.headers.get("accept", ""):
        return response
    response.set_cookie(
        key=COOKIE,
        value=quote(message, safe="") + ("&error" if refused else ""),
        httponly=False,  # app.js reads it and deletes it
        secure=request.url.scheme == "https",
        samesite="strict",
        max_age=_SECONDS,
        path=config.BASE_PATH or "/",
    )
    return response


def forget(request: Request, response: Response) -> None:
    """Take a message away that no page has shown yet. At sign-in, sign-out and a switch
    of library or reader: it may name something the next person may not see. Only when the
    request carries one, so that these answers keep their exact cookies otherwise."""
    if COOKIE in request.cookies:
        response.delete_cookie(key=COOKIE, path=config.BASE_PATH or "/", samesite="strict")

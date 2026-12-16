"""Where the installed app opens: the registry and the resolver.

The stored value is a name, never an address. Which names a person may use
comes from `nav.NAV_TABS` (role) and the feature registry, so there is no
second list of roles or flags here. A tab an admin only hid still counts as
open, because its route keeps serving.
"""

from app import nav
from app.i18n import N_

PATH = "/start"
SETTING_KEY = "start_page"

# Registry order is the order of the choices and of the fallback.
_NAMES = ("store", "home", "browse", "scan")
_TABS = {t["key"]: t for t in nav.NAV_TABS}
# Labels stay in N_(); the template translates them (G154).
_HOME = {"label": N_("Home"), "path": "/"}


def _entry(name: str) -> dict:
    return _HOME if name == "home" else _TABS[name]


def is_open(name: str, user: dict | None) -> bool:
    if name not in _NAMES:
        return False
    return name == "home" or nav.tab_open(name, user)


def choices(user: dict | None) -> list[dict]:
    """The names this user may pick, as {"name", "label", "path"}."""
    return [
        {"name": n, "label": _entry(n)["label"], "path": _entry(n)["path"]}
        for n in _NAMES
        if is_open(n, user)
    ]


def path_of(name: str) -> str:
    return _entry(name)["path"]


def resolve(user: dict | None, stored: str) -> str:
    """The stored name when open; else store when open; else home."""
    if is_open(stored, user):
        return stored
    if is_open("store", user):
        return "store"
    return "home"

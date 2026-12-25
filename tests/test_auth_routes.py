"""Tests for app.routers.auth_routes — login, setup wizard, user management."""

from html.parser import HTMLParser

import pytest


# --- Setup wizard ---


class TestSetupWizard:
    def test_setup_page_shown_when_no_users(self, client):
        resp = client.get("/setup", follow_redirects=False)
        assert resp.status_code == 200

    def test_setup_creates_admin(self, client):
        resp = client.post("/setup", data={
            "username": "admin",
            "display_name": "Admin",
            "password": "password123",
            "password_confirm": "password123",
        }, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/"
        # Cookie should be set
        assert "access_token" in resp.cookies

    def _setup(self, client, **extra):
        return client.post("/setup", data={
            "username": "admin", "display_name": "Admin", "password": "password123",
            "password_confirm": "password123", **extra,
        }, follow_redirects=False)

    @staticmethod
    def _library_row():
        from app.database import get_db
        with get_db() as db:
            name = db.execute("SELECT name FROM households WHERE id = 1").fetchone()[0]
            owner = db.execute("SELECT m.role, u.is_server_admin FROM household_members m "
                               "JOIN users u ON u.id = m.user_id WHERE m.household_id = 1").fetchone()
        return name, tuple(owner)

    def test_setup_names_the_first_library(self, client):
        assert self._setup(client, library_name="  Home ").status_code == 303
        assert self._library_row() == ("Home", ("owner", 1))

    @pytest.mark.parametrize("extra", [{}, {"library_name": ""}, {"library_name": "   "}])
    def test_setup_without_a_name_keeps_library(self, client, extra):
        assert self._setup(client, **extra).status_code == 303
        assert self._library_row() == ("Library", ("owner", 1))

    def test_setup_rejects_a_long_library_name(self, client):
        resp = self._setup(client, library_name="x" * 101)
        assert resp.status_code == 200
        from app.auth import get_user_count
        assert get_user_count() == 0

    def test_setup_form_round_trips_the_rendered_fields(self, client):
        """G36: the name field is scraped from the rendered form, then posted."""
        import re
        html = client.get("/setup").text
        names = re.findall(r'<input type="text" id="[^"]+" name="([^"]+)"', html)
        assert "library_name" in names
        data = {n: "Round Trip" if n == "library_name" else n + "x" for n in names}
        data.update(password="password123", password_confirm="password123")
        assert self._setup_raw(client, data).status_code == 303
        assert self._library_row()[0] == "Round Trip"

    @staticmethod
    def _setup_raw(client, data):
        return client.post("/setup", data=data, follow_redirects=False)

    def test_setup_blocked_when_users_exist(self, client, admin_user):
        resp = client.post("/setup", data={
            "username": "hacker",
            "display_name": "H",
            "password": "password123",
            "password_confirm": "password123",
        }, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

    def test_setup_rejects_short_password(self, client):
        resp = client.post("/setup", data={
            "username": "admin",
            "display_name": "Admin",
            "password": "short",
            "password_confirm": "short",
        })
        assert resp.status_code == 200
        assert b"at least 8 characters" in resp.content

    def test_setup_rejects_mismatched_passwords(self, client):
        resp = client.post("/setup", data={
            "username": "admin",
            "display_name": "Admin",
            "password": "password123",
            "password_confirm": "password456",
        })
        assert resp.status_code == 200
        assert b"do not match" in resp.content

    def test_setup_rejects_short_username(self, client):
        resp = client.post("/setup", data={
            "username": "a",
            "display_name": "",
            "password": "password123",
            "password_confirm": "password123",
        })
        assert resp.status_code == 200
        assert b"at least 2 characters" in resp.content


class TestSetupProfile:
    """The setup form's profile radio: written with the admin, in one transaction."""

    _ACCOUNT = {
        "username": "admin",
        "display_name": "Admin",
        "password": "password123",
        "password_confirm": "password123",
    }
    _STANDARD = {"lending", "series", "stats", "journal", "store", "gifts", "music", "periodicals", "shelf_fill"}

    @staticmethod
    def _rows():
        from app.database import get_db
        with get_db() as conn:
            return dict(conn.execute(
                "SELECT key, value FROM settings WHERE key LIKE 'feature.%'"
            ).fetchall())

    def _expected(self, profile):
        from app.features import FEATURES
        on = {"minimal": set(), "standard": self._STANDARD,
              "everything": set(FEATURES)}[profile]
        return {f"feature.{k}": "1" if k in on else "0" for k in FEATURES}

    @staticmethod
    def _radios(html):
        """(value, checked) for each profile radio, in document order."""
        import re
        tags = re.findall(r'<input\b[^>]*\bname="profile"[^>]*>', html)
        return [(re.search(r'\bvalue="([^"]*)"', t).group(1),
                 re.search(r'\schecked\b', t) is not None) for t in tags]

    @pytest.mark.parametrize("profile", ["minimal", "standard", "everything"])
    def test_each_profile_writes_every_feature_row(self, client, profile):
        from app.auth import get_user_count
        resp = client.post("/setup", data={**self._ACCOUNT, "profile": profile},
                           follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/"
        assert get_user_count() == 1
        assert self._rows() == self._expected(profile)

    def test_absent_profile_means_standard(self, client):
        resp = client.post("/setup", data=self._ACCOUNT, follow_redirects=False)
        assert resp.status_code == 303
        assert self._rows() == self._expected("standard")

    def test_unknown_profile_writes_nothing(self, client):
        from app.auth import get_user_count
        resp = client.post("/setup", data={**self._ACCOUNT, "profile": "nope"})
        assert resp.status_code == 200
        assert b"Choose how much of Shelf to start with" in resp.content
        assert get_user_count() == 0
        assert self._rows() == {}

    def test_rendered_default_round_trips(self, client):
        """G36: post back the radio the form rendered checked."""
        html = client.get("/setup").text
        radios = self._radios(html)
        assert [v for v, _ in radios] == ["minimal", "standard", "everything"]
        checked = [v for v, c in radios if c]
        assert checked == ["standard"]
        resp = client.post("/setup", data={**self._ACCOUNT, "profile": checked[0]},
                           follow_redirects=False)
        assert resp.status_code == 303
        assert self._rows() == self._expected("standard")

    def test_setup_page_points_to_the_guide_and_keeps_standard(self, client):
        html = client.get("/setup").text
        assert 'data-testid="setup-guide-hint"' in html
        assert "Keep Standard" in html and "Help me choose" in html
        assert [v for v, c in self._radios(html) if c] == ["standard"]

    def test_guide_is_not_a_profile(self, client):
        from app.auth import get_user_count
        resp = client.post("/setup", data={**self._ACCOUNT, "profile": "guide"})
        assert resp.status_code == 200
        assert b"Choose how much of Shelf to start with" in resp.content
        assert get_user_count() == 0
        assert self._rows() == {}

    def test_password_mismatch_keeps_the_chosen_profile(self, client):
        resp = client.post("/setup", data={
            **self._ACCOUNT, "password_confirm": "password456", "profile": "minimal",
        })
        assert resp.status_code == 200
        assert b"do not match" in resp.content
        assert [v for v, c in self._radios(resp.text) if c] == ["minimal"]

    def test_failed_profile_write_leaves_no_admin(self, client, monkeypatch):
        """G118: the admin row and the profile commit together or not at all."""
        from app import features
        from app.auth import get_user_count

        def boom(db, name):
            raise RuntimeError("profile write failed")

        monkeypatch.setattr(features, "apply_profile", boom)
        with pytest.raises(RuntimeError):
            client.post("/setup", data={**self._ACCOUNT, "profile": "standard"})
        assert get_user_count() == 0
        assert self._rows() == {}


class SetupForm(HTMLParser):
    """The fields a browser would post from the rendered setup page."""

    def __init__(self, html):
        super().__init__()
        self.fields = {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag != "input" or (a.get("type") in ("radio", "checkbox") and "checked" not in a):
            return
        self.fields[a["name"]] = a.get("value") or ""


class TestSetupKeepsTheNames:
    """Every refusal gives the username and display name back, never a password."""

    NAME = 'Al "Q" <b>'
    DISPLAY = 'D & "E"'
    PASSWORD = "zqfirst-8841"
    OTHER = "zqsecond-5520"

    # (what makes the request fail, the refusal it must reach)
    ERRORS = {
        "short password": ({"password": "zqfst", "password_confirm": OTHER}, "Password must be at least 8 characters"),
        "mismatch": ({"password_confirm": OTHER}, "Passwords do not match"),
        "short username": ({"username": '"'}, "Username must be at least 2 characters"),
        "unknown profile": ({"profile": "nope"}, "Choose how much of Shelf to start with"),
        "long library name": ({"library_name": "x" * 101}, "A library name is 1 to 100 characters."),
    }

    @pytest.fixture(autouse=True)
    def _english(self, monkeypatch):
        monkeypatch.setenv("SHELF_I18N", "off")  # G166

    def _refused(self, client, case, **extra):
        """Post the failing form; return (what was sent, the refusal page)."""
        from app.auth import get_user_count
        broken, error = self.ERRORS[case]
        sent = {"username": self.NAME, "display_name": self.DISPLAY, "password": self.PASSWORD,
                "password_confirm": self.PASSWORD, **broken, **extra}
        resp = client.post("/setup", data=sent, follow_redirects=False)
        assert resp.status_code == 200
        # The page also holds hints that share words with the errors, so read
        # the error box alone.
        box = resp.text.split("border-shelf-error/30", 1)[1]
        assert box.split(">", 1)[1].split("</div>", 1)[0].strip() == error
        assert get_user_count() == 0
        return sent, resp.text

    @pytest.mark.parametrize("case", ERRORS)
    def test_both_names_come_back_escaped_and_no_password(self, client, case):
        sent, html = self._refused(client, case)
        assert sent["password"] not in html
        assert sent["password_confirm"] not in html
        assert "<b>" not in html
        fields = SetupForm(html).fields
        assert fields["username"] == sent["username"]
        assert fields["display_name"] == self.DISPLAY
        assert fields["password"] == fields["password_confirm"] == ""

    @pytest.mark.parametrize("case", ERRORS)
    def test_a_blank_display_name_comes_back_blank(self, client, case):
        sent, html = self._refused(client, case, display_name="")
        fields = SetupForm(html).fields
        assert fields["username"] == sent["username"]
        assert fields["display_name"] == ""

    def test_the_refused_form_posts_back_with_new_passwords(self, client):
        """G36: post what the form rendered, plus the two passwords."""
        from app.database import get_db
        _, html = self._refused(client, "mismatch")
        resp = client.post("/setup", data={
            **SetupForm(html).fields, "password": self.PASSWORD, "password_confirm": self.PASSWORD,
        }, follow_redirects=False)
        assert resp.status_code == 303
        with get_db() as db:
            users = [tuple(r) for r in db.execute("SELECT username, display_name FROM users")]
        assert users == [(self.NAME, self.DISPLAY)]


class TestSetupUpdateCheck:
    """The box for the update check: off unless ticked, in the account's transaction."""

    _ACCOUNT = TestSetupProfile._ACCOUNT

    @staticmethod
    def _rows():
        from app.database import get_db
        with get_db() as db:
            return [tuple(r) for r in db.execute("SELECT key, value FROM settings WHERE key LIKE 'update_check%'")]

    @staticmethod
    def _create(client, **data):
        return client.post("/setup", data=data, follow_redirects=False)

    @pytest.mark.parametrize("profile", ["minimal", "standard", "everything"])
    def test_the_form_as_rendered_leaves_it_off(self, client, profile):
        fields = SetupForm(client.get("/setup").text).fields
        assert "updates" not in fields
        assert self._create(client, **{**fields, **self._ACCOUNT, "profile": profile}).status_code == 303
        assert self._rows() == []

    @pytest.mark.parametrize("value", ["", "0", "on", "true"])
    def test_only_the_boxs_own_value_turns_it_on(self, client, value):
        assert self._create(client, **self._ACCOUNT, updates=value).status_code == 303
        assert self._rows() == []

    def test_the_tick_turns_it_on(self, client):
        assert 'name="updates" value="1"' in client.get("/setup").text
        assert self._create(client, **self._ACCOUNT, updates="1").status_code == 303
        assert self._rows() == [("update_check", "1")]

    @pytest.mark.parametrize("ticked", [True, False])
    @pytest.mark.parametrize("case", TestSetupKeepsTheNames.ERRORS)
    def test_a_refused_form_keeps_the_tick(self, client, case, ticked):
        broken, _ = TestSetupKeepsTheNames.ERRORS[case]
        box = {"updates": "1"} if ticked else {}
        resp = self._create(client, **{**self._ACCOUNT, **broken, **box})
        assert resp.status_code == 200 and self._rows() == []
        assert SetupForm(resp.text).fields.get("updates") == ("1" if ticked else None)

    def test_the_tick_survives_a_refusal_through_to_the_row(self, client):
        """G36: post what the refused form rendered, plus the two passwords."""
        resp = self._create(client, **{**self._ACCOUNT, "password_confirm": "password456", "updates": "1"})
        again = {**SetupForm(resp.text).fields, "password": "password123", "password_confirm": "password123"}
        assert self._create(client, **again).status_code == 303
        assert self._rows() == [("update_check", "1")]

    @pytest.mark.parametrize("broken", ["features.apply_profile", "services.update_check.set_enabled"])
    def test_a_failed_write_leaves_neither_account_nor_row(self, client, monkeypatch, broken):
        """G118: the account and the switch commit together or not at all."""
        from app.auth import get_user_count

        def boom(*args):
            raise RuntimeError("write failed")

        monkeypatch.setattr(f"app.{broken}", boom)
        with pytest.raises(RuntimeError):
            self._create(client, **self._ACCOUNT, updates="1")
        assert get_user_count() == 0 and self._rows() == []

    def test_a_configured_server_is_not_changed(self, client, admin_user):
        resp = self._create(client, **self._ACCOUNT, updates="1")
        assert resp.status_code == 303 and resp.headers["location"] == "/login"
        assert self._rows() == []


# --- Login ---


class TestLogin:
    def test_login_page_shown(self, client, admin_user):
        resp = client.get("/login", follow_redirects=False)
        assert resp.status_code == 200

    def test_login_valid_credentials(self, client, admin_user):
        resp = client.post("/login", data={
            "username": "admin",
            "password": "password123",
        }, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/"
        assert "access_token" in resp.cookies

    def test_login_invalid_password(self, client, admin_user):
        resp = client.post("/login", data={
            "username": "admin",
            "password": "wrongpassword",
        })
        assert resp.status_code == 401
        assert b"Invalid" in resp.content

    def test_login_nonexistent_user(self, client, admin_user):
        resp = client.post("/login", data={
            "username": "nobody",
            "password": "password123",
        })
        assert resp.status_code == 401

    def test_logout_clears_cookie(self, admin_client):
        resp = admin_client.post("/logout", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login?signed_out=1"


# --- User management ---


class TestUserManagement:
    def test_create_user(self, admin_client):
        resp = admin_client.post("/api/users", data={
            "username": "newuser",
            "display_name": "New User",
            "password": "password123",
            "role": "member",
        })
        assert resp.json()["ok"] is True
        from app.database import get_db
        with get_db() as db:
            row = db.execute("SELECT role, is_server_admin FROM users WHERE username = 'newuser'").fetchone()
        assert (row["role"], row["is_server_admin"]) == ("editor", 0)

    def test_create_duplicate_user(self, admin_client, admin_user):
        resp = admin_client.post("/api/users", data={
            "username": "admin",
            "display_name": "Dup",
            "password": "password123",
            "role": "viewer",
        })
        assert resp.json()["ok"] is False
        assert "already exists" in resp.json()["message"]

    def test_create_user_short_password(self, admin_client):
        resp = admin_client.post("/api/users", data={
            "username": "newuser",
            "password": "short",
            "role": "viewer",
        })
        assert resp.json()["ok"] is False

    def test_grant_server_admin(self, admin_client, editor_user):
        resp = admin_client.post(f"/api/users/{editor_user['id']}/server-admin", data={"server_admin": "1"})
        assert resp.json()["ok"] is True
        from app.database import get_db
        with get_db() as db:
            row = db.execute("SELECT is_server_admin FROM users WHERE id = ?", (editor_user["id"],)).fetchone()
        assert row["is_server_admin"] == 1

    def test_cannot_demote_last_admin(self, admin_client, admin_user):
        resp = admin_client.post(f"/api/users/{admin_user['id']}/server-admin", data={"server_admin": "0"})
        assert resp.json()["ok"] is False
        assert "last admin" in resp.json()["message"]

    def test_delete_user(self, admin_client, editor_user):
        resp = admin_client.delete(f"/api/users/{editor_user['id']}")
        assert resp.json()["ok"] is True

    def test_cannot_delete_self(self, admin_client, admin_user):
        resp = admin_client.delete(f"/api/users/{admin_user['id']}")
        assert resp.json()["ok"] is False
        assert "own account" in resp.json()["message"]

    def test_can_delete_admin_when_two_exist(self, admin_client, admin_user, editor_user):
        # Promote editor to admin so we have 2 admins
        from app.database import get_db
        with get_db() as db:
            db.execute("UPDATE users SET role = 'admin', is_server_admin = 1 WHERE id = ?", (editor_user["id"],))
            # Households 2a: the gate reads the membership role.
            db.execute("UPDATE household_members SET role = 'owner' WHERE user_id = ?", (editor_user["id"],))
        # Switch to editor's session (now an admin)
        from app.auth import create_token
        token = create_token(editor_user["id"], editor_user["username"], "admin", editor_user["display_name"])
        admin_client.cookies.set("access_token", token)
        # Now we can delete the original admin
        resp = admin_client.delete(f"/api/users/{admin_user['id']}")
        assert resp.json()["ok"] is True

    def test_reset_password(self, admin_client, editor_user):
        resp = admin_client.post(f"/api/users/{editor_user['id']}/password", data={
            "password": "newpassword123",
        })
        assert resp.json()["ok"] is True

    def test_change_own_password(self, admin_client, admin_user):
        resp = admin_client.post("/api/account/password", data={
            "current_password": "password123",
            "new_password": "newpassword123",
        })
        assert resp.json()["ok"] is True

    def test_change_own_password_wrong_current(self, admin_client, admin_user):
        resp = admin_client.post("/api/account/password", data={
            "current_password": "wrongpassword",
            "new_password": "newpassword123",
        })
        assert resp.json()["ok"] is False


class TestServerAdminToggleChangeOnly:
    """`set_server_admin` reports a change; only a change ends sessions."""

    @staticmethod
    def _tv(user_id):
        from app.database import get_db
        with get_db() as db:
            return db.execute(
                "SELECT token_version FROM users WHERE id = ?", (user_id,)).fetchone()[0]

    def test_noop_keeps_sessions(self, admin_client, server_admin_viewer):
        before = self._tv(server_admin_viewer["id"])
        resp = admin_client.post(f"/api/users/{server_admin_viewer['id']}/server-admin",
                                 data={"server_admin": "1"})
        assert resp.json() == {"ok": True, "message": "No change"}
        assert self._tv(server_admin_viewer["id"]) == before

    def test_real_change_still_ends_sessions(self, admin_client, server_admin_viewer):
        before = self._tv(server_admin_viewer["id"])
        resp = admin_client.post(f"/api/users/{server_admin_viewer['id']}/server-admin",
                                 data={"server_admin": "0"})
        assert resp.json()["ok"] is True
        assert "reload" not in resp.json()
        assert self._tv(server_admin_viewer["id"]) == before + 1

    def test_self_demotion_reissues_this_session_and_asks_for_reload(
            self, admin_client, admin_user, server_admin_viewer):
        before = self._tv(admin_user["id"])
        resp = admin_client.post(f"/api/users/{admin_user['id']}/server-admin",
                                 data={"server_admin": "0"})
        body = resp.json()
        assert body["ok"] is True and body["reload"] is True
        # Other sessions end; this one carries the new version and still works.
        assert self._tv(admin_user["id"]) == before + 1
        assert "access_token" in resp.cookies
        admin_client.cookies.set("access_token", resp.cookies["access_token"])
        page = admin_client.get("/settings", follow_redirects=False)
        assert page.status_code == 200  # still the library's owner
        users = admin_client.get("/api/users", follow_redirects=False)
        assert users.status_code in (303, 403)  # no longer a server admin


def test_set_server_admin_returns_whether_it_changed(owner_only):
    from app.database import get_db
    from app.services import membership
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert membership.set_server_admin(db, owner_only["id"], False) is False
        assert membership.set_server_admin(db, owner_only["id"], True) is True
        assert membership.set_server_admin(db, owner_only["id"], True) is False

"""Shared test setup ("fixtures") for pytest.

A fixture is a function pytest runs before a test that asks for it by name.
For example, `def test_x(client):` gets a fresh test browser each time.
Every test gets its own empty database, so tests never touch your real
job_tracker.db and can't affect each other.
"""
import re

import pytest

from jobkeeper import create_app


@pytest.fixture
def app(tmp_path):
    # tmp_path is a temporary folder pytest creates and deletes for us
    return create_app({
        "TESTING": True,
        "DATABASE": str(tmp_path / "test.db"),
        "SECRET_KEY": "test-secret",
        "UPLOAD_FOLDER": str(tmp_path / "avatars"),
    })


@pytest.fixture
def client(app):
    """A fake browser that can visit pages and keeps cookies between requests."""
    return app.test_client()


def csrf_from(response):
    """Find the CSRF token in a page's HTML (hidden input or <meta> tag)."""
    match = re.search(r'name="csrf[-_]token" (?:value|content)="([^"]+)"', response.get_data(as_text=True))
    assert match, "page should contain a CSRF token"
    return match.group(1)


class User:
    """Helper that signs up / logs in and makes API calls with the CSRF token."""

    def __init__(self, client):
        self.client = client
        self.token = None

    def signup(self, name="Test User", email="test@example.com", password="password123"):
        token = csrf_from(self.client.get("/signup"))
        response = self.client.post("/signup", data={
            "name": name, "email": email, "password": password, "csrf_token": token,
        })
        self.refresh_token()
        return response

    def login(self, email="test@example.com", password="password123"):
        token = csrf_from(self.client.get("/login"))
        response = self.client.post("/login", data={"email": email, "password": password, "csrf_token": token})
        self.refresh_token()
        return response

    def refresh_token(self):
        # Logging in starts a new session, so grab the new token from the dashboard
        page = self.client.get("/")
        self.token = csrf_from(page) if page.status_code == 200 else None

    def api(self, method, url, json=None):
        return self.client.open(url, method=method, json=json, headers={"X-CSRFToken": self.token or ""})


@pytest.fixture
def user(client):
    """A signed-up, logged-in user."""
    helper = User(client)
    helper.signup()
    return helper

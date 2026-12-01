"""Tests for signing up, logging in, logging out, and CSRF protection."""
from conftest import User, csrf_from


def test_pages_require_login(client):
    # Not logged in: pages send you to /login, the API answers 401
    assert client.get("/").headers["Location"].endswith("/login")
    assert client.get("/api/applications").status_code == 401


def test_signup_logs_you_in(client):
    helper = User(client)
    response = helper.signup(name="Karahn Pennick")
    assert response.status_code == 302                      # redirect to the dashboard
    page = client.get("/")
    assert page.status_code == 200
    assert "Karahn Pennick" in page.get_data(as_text=True)  # name shows in the sidebar


def test_signup_rejects_short_password(client):
    response = User(client).signup(password="short")
    assert "at least 8 characters" in response.get_data(as_text=True)


def test_signup_rejects_duplicate_email(client, user):
    user.client.post("/logout", data={"csrf_token": user.token})
    response = User(client).signup()
    assert "already exists" in response.get_data(as_text=True)


def test_login_with_wrong_password_fails(client, user):
    client.post("/logout", data={"csrf_token": user.token})
    response = User(client).login(password="wrong-password")
    assert "incorrect" in response.get_data(as_text=True)
    assert client.get("/").status_code == 302               # still logged out


def test_logout(client, user):
    client.post("/logout", data={"csrf_token": user.token})
    assert client.get("/").status_code == 302


def test_form_without_csrf_token_is_rejected(client):
    response = client.post("/signup", data={"name": "A B", "email": "a@b.co", "password": "password123"})
    assert response.status_code == 400


def test_api_without_csrf_token_is_rejected(user):
    response = user.client.post("/api/applications", json={"company": "Acme", "role": "Dev"})
    assert response.status_code == 400
    assert "session expired" in response.get_json()["error"]


def test_every_page_has_a_csrf_token(user):
    for url in ["/", "/jobs", "/resume", "/account"]:
        page = user.client.get(url)
        assert page.status_code == 200, url
        assert csrf_from(page) == user.token

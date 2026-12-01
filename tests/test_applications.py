"""Tests for adding, listing, editing and deleting applications."""
from conftest import User

GOOD = {"company": "Lowe's", "role": "Software Engineer Intern", "status": "Applied", "date": "2026-11-20"}


def test_add_and_list(user):
    response = user.api("POST", "/api/applications", GOOD)
    assert response.status_code == 201
    listed = user.api("GET", "/api/applications").get_json()
    assert len(listed) == 1
    assert listed[0]["company"] == "Lowe's"
    assert listed[0]["status"] == "Applied"


def test_company_and_role_are_required(user):
    response = user.api("POST", "/api/applications", {"company": "", "role": "Dev"})
    assert response.status_code == 400


def test_invalid_status_is_rejected(user):
    response = user.api("POST", "/api/applications", {**GOOD, "status": "Hired!!"})
    assert response.status_code == 400


def test_invalid_date_is_rejected(user):
    response = user.api("POST", "/api/applications", {**GOOD, "date": "next tuesday"})
    assert response.status_code == 400


def test_job_link_must_be_http(user):
    # A javascript: link would run code when clicked, so it must be refused
    response = user.api("POST", "/api/applications", {**GOOD, "job_url": "javascript:alert(1)"})
    assert response.status_code == 400
    ok = user.api("POST", "/api/applications", {**GOOD, "job_url": "https://jobs.lowes.com/123"})
    assert ok.status_code == 201


def test_bad_color_is_replaced(user):
    user.api("POST", "/api/applications", {**GOOD, "color": "red;background:url(x)"})
    assert user.api("GET", "/api/applications").get_json()[0]["color"].startswith("#")


def test_edit_application(user):
    app_id = user.api("POST", "/api/applications", GOOD).get_json()["id"]
    response = user.api("PUT", f"/api/applications/{app_id}",
                        {**GOOD, "status": "Interview", "notes": "Phone screen Friday"})
    assert response.status_code == 200
    saved = user.api("GET", "/api/applications").get_json()[0]
    assert saved["status"] == "Interview"
    assert saved["notes"] == "Phone screen Friday"


def test_edit_missing_application_is_404(user):
    assert user.api("PUT", "/api/applications/999", GOOD).status_code == 404


def test_delete_application(user):
    app_id = user.api("POST", "/api/applications", GOOD).get_json()["id"]
    assert user.api("DELETE", f"/api/applications/{app_id}").status_code == 204
    assert user.api("GET", "/api/applications").get_json() == []
    assert user.api("DELETE", f"/api/applications/{app_id}").status_code == 404


def test_users_cannot_touch_each_others_applications(app):
    # Two separate browsers = two separate people
    alice = User(app.test_client())
    alice.signup(name="Alice A", email="alice@example.com")
    app_id = alice.api("POST", "/api/applications", GOOD).get_json()["id"]

    bob = User(app.test_client())
    bob.signup(name="Bob B", email="bob@example.com")
    assert bob.api("GET", "/api/applications").get_json() == []          # can't see it
    assert bob.api("PUT", f"/api/applications/{app_id}", GOOD).status_code == 404   # can't edit it
    assert bob.api("DELETE", f"/api/applications/{app_id}").status_code == 404      # can't delete it
    assert len(alice.api("GET", "/api/applications").get_json()) == 1    # still there for Alice

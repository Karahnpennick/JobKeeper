"""Tests for interview dates, status history, undo delete, CSV export and pages."""
import csv
import io

GOOD = {"company": "Lowe's", "role": "Software Engineer Intern", "status": "Applied"}


def add(user, **changes):
    return user.api("POST", "/api/applications", {**GOOD, **changes}).get_json()["id"]


# ---- Interview date ----

def test_interview_date_is_saved(user):
    add(user, status="Interview", interview_at="2026-12-03T14:00")
    assert user.api("GET", "/api/applications").get_json()[0]["interview_at"] == "2026-12-03T14:00"


def test_bad_interview_date_is_rejected(user):
    response = user.api("POST", "/api/applications", {**GOOD, "interview_at": "tomorrow-ish"})
    assert response.status_code == 400


# ---- Status history ----

def test_history_records_each_status_change(user):
    app_id = add(user, status="Saved")
    user.api("PUT", f"/api/applications/{app_id}", {**GOOD, "status": "Applied"})
    user.api("PUT", f"/api/applications/{app_id}", {**GOOD, "status": "Applied", "notes": "no status change"})
    user.api("PUT", f"/api/applications/{app_id}", {**GOOD, "status": "Interview"})
    history = user.api("GET", f"/api/applications/{app_id}/history").get_json()
    # Editing notes without changing status doesn't add a line
    assert [step["status"] for step in history] == ["Saved", "Applied", "Interview"]


def test_history_is_private(app, user):
    from conftest import User
    app_id = add(user)
    other = User(app.test_client())
    other.signup(name="Other Person", email="other@example.com")
    assert other.api("GET", f"/api/applications/{app_id}/history").status_code == 404


def test_old_applications_get_a_starting_history_entry(app, user):
    # Simulate an application created before history existed
    from jobkeeper.db import get_db, init_db
    app_id = add(user)
    with app.app_context():
        with get_db() as db:
            db.execute("DELETE FROM status_history")
        init_db()                                   # runs on every startup
    history = user.api("GET", f"/api/applications/{app_id}/history").get_json()
    assert [step["status"] for step in history] == ["Applied"]


# ---- Delete + Undo ----

def test_delete_then_undo(user):
    app_id = add(user)
    assert user.api("DELETE", f"/api/applications/{app_id}").status_code == 204
    assert user.api("GET", "/api/applications").get_json() == []            # hidden right away
    assert user.api("POST", f"/api/applications/{app_id}/restore").status_code == 200
    assert len(user.api("GET", "/api/applications").get_json()) == 1         # back again


def test_cannot_edit_or_restore_wrongly(user):
    app_id = add(user)
    assert user.api("POST", f"/api/applications/{app_id}/restore").status_code == 404   # not deleted
    user.api("DELETE", f"/api/applications/{app_id}")
    assert user.api("PUT", f"/api/applications/{app_id}", GOOD).status_code == 404     # deleted: can't edit


def test_old_deletes_are_removed_for_good(app, user):
    from jobkeeper.db import get_db
    old_id = add(user, company="Old Co")
    user.api("DELETE", f"/api/applications/{old_id}")
    with app.app_context():
        with get_db() as db:   # pretend it was deleted two days ago
            db.execute("UPDATE applications SET deleted_at = datetime('now', '-2 days') WHERE id = ?", (old_id,))
    user.api("DELETE", f"/api/applications/{add(user)}")     # any delete triggers the clean-up
    assert user.api("POST", f"/api/applications/{old_id}/restore").status_code == 404
    with app.app_context():
        with get_db() as db:
            assert db.execute("SELECT COUNT(*) FROM applications WHERE id = ?", (old_id,)).fetchone()[0] == 0


# ---- CSV export ----

def test_export_csv(user):
    add(user, notes="Recruiter: Sam")
    add(user, company="=HYPERLINK(\"http://evil\")")      # a formula someone typed in
    user.api("DELETE", f"/api/applications/{add(user, company='Deleted Co')}")
    response = user.client.get("/api/applications/export.csv")
    assert response.status_code == 200
    assert "attachment" in response.headers["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
    assert rows[0][:3] == ["Company", "Job title", "Status"]
    companies = [row[0] for row in rows[1:]]
    assert "Lowe's" in companies
    assert "Deleted Co" not in companies                  # deleted ones aren't exported
    assert companies[1].startswith("'=")                  # formula made harmless


# ---- Pages ----

def test_interviews_page_and_nav(user):
    page = user.client.get("/interviews")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'id="nav-interviews"' in html and 'aria-current="page"' in html
    assert ">Tracker<" in html and ">Overview<" not in html     # merged nav links


def test_back_buttons_removed(user):
    for url in ["/jobs", "/account"]:
        assert "Back to tracker" not in user.client.get(url).get_data(as_text=True)

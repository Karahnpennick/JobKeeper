"""Applications: the dashboard page plus the API to list, add, edit and delete.

API summary (all require login, and the data-changing ones a CSRF token):
    GET    /api/applications        -> list your applications
    POST   /api/applications        -> add one
    PUT    /api/applications/<id>   -> edit one
    DELETE /api/applications/<id>   -> delete one
Every query includes "user_id = ?" so people can only see or change their
own applications, even if they guess another application's id.
"""
import re
from datetime import date
from urllib.parse import urlparse

from flask import Blueprint, jsonify, render_template, request, session

from .db import get_db
from .security import login_required

bp = Blueprint("applications", __name__)

STATUSES = {"Saved", "Applied", "Interview", "Offer", "Rejected"}
DEFAULT_COLOR = "#0089a8"
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

# Columns the API sends back to the browser
FIELDS = "id, company, role, status, location, date, salary, color, notes, job_url, created_at"


def clean_application(data):
    """Check and tidy the data sent by the browser.

    Returns (values, None) when it's valid, or (None, "error message").
    Both "add" and "edit" use this, so the rules live in one place.
    Never trust what the browser sends: a user can send anything with
    their browser's dev tools, not just what our form allows.
    """
    if not isinstance(data, dict):
        return None, "Application data is required."

    def text(key, limit):
        # str() handles numbers/None, strip() trims spaces, [:limit] caps length
        return str(data.get(key) or "").strip()[:limit]

    values = {
        "company": text("company", 120),
        "role": text("role", 160),
        "status": text("status", 20) or "Applied",
        "location": text("location", 120),
        "date": text("date", 10),
        "salary": text("salary", 60),
        "color": text("color", 7),
        "notes": text("notes", 2000),
        "job_url": text("job_url", 500),
    }
    if not values["company"] or not values["role"]:
        return None, "Company and job title are required."
    if values["status"] not in STATUSES:
        return None, "Choose a valid status."
    if values["date"]:
        try:
            date.fromisoformat(values["date"])  # must look like 2026-11-30
        except ValueError:
            return None, "Date applied must be a valid date."
    if values["job_url"]:
        parsed = urlparse(values["job_url"])
        # Only real web links. This blocks "javascript:..." links, which
        # would run code when clicked.
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None, "Job link must start with http:// or https://"
    if not HEX_COLOR.match(values["color"]):
        # The color goes into a style="" attribute on the page, so only
        # allow a plain hex color like #3ee6ff.
        values["color"] = DEFAULT_COLOR
    return values, None


@bp.route("/")
@login_required
def home():
    return render_template("index.html", active_page="overview")


@bp.route("/api/applications")
@login_required
def list_applications():
    with get_db() as db:
        rows = db.execute(
            f"SELECT {FIELDS} FROM applications WHERE user_id = ? ORDER BY created_at DESC, id DESC",
            (session["user_id"],),
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@bp.route("/api/applications", methods=["POST"])
@login_required
def create_application():
    values, error = clean_application(request.get_json(silent=True))
    if error:
        return jsonify(error=error), 400
    with get_db() as db:
        cursor = db.execute(
            """INSERT INTO applications
               (user_id, company, role, status, location, date, salary, color, notes, job_url)
               VALUES (:user_id, :company, :role, :status, :location, :date, :salary, :color, :notes, :job_url)""",
            {"user_id": session["user_id"], **values},  # :name placeholders read from this dict
        )
    return jsonify(id=cursor.lastrowid), 201


@bp.route("/api/applications/<int:application_id>", methods=["PUT"])
@login_required
def update_application(application_id):
    values, error = clean_application(request.get_json(silent=True))
    if error:
        return jsonify(error=error), 400
    with get_db() as db:
        cursor = db.execute(
            """UPDATE applications SET
               company = :company, role = :role, status = :status, location = :location,
               date = :date, salary = :salary, color = :color, notes = :notes, job_url = :job_url
               WHERE id = :id AND user_id = :user_id""",
            {"id": application_id, "user_id": session["user_id"], **values},
        )
    # rowcount = how many rows changed. 0 means it doesn't exist or isn't yours.
    if cursor.rowcount == 0:
        return jsonify(error="Application not found."), 404
    return jsonify(updated=True)


@bp.route("/api/applications/<int:application_id>", methods=["DELETE"])
@login_required
def delete_application(application_id):
    with get_db() as db:
        cursor = db.execute(
            "DELETE FROM applications WHERE id = ? AND user_id = ?",
            (application_id, session["user_id"]),
        )
    if cursor.rowcount == 0:
        return jsonify(error="Application not found."), 404
    return "", 204

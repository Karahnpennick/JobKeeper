"""Applications: the Tracker and Interviews pages, plus the applications API.

API summary (all require login, and the data-changing ones a CSRF token):
    GET    /api/applications                 -> list your applications
    POST   /api/applications                 -> add one
    PUT    /api/applications/<id>            -> edit one
    DELETE /api/applications/<id>            -> delete one (can be undone)
    POST   /api/applications/<id>/restore    -> undo a delete
    GET    /api/applications/<id>/history    -> status changes over time
    GET    /api/applications/export.csv      -> download everything as a spreadsheet
Every query includes "user_id = ?" so people can only see or change their
own applications, even if they guess another application's id.
"""
import csv
import io
import re
from datetime import date, datetime
from urllib.parse import urlparse

from flask import Blueprint, Response, jsonify, render_template, request, session

from .db import get_db
from .security import login_required

bp = Blueprint("applications", __name__)

STATUSES = {"Saved", "Applied", "Interview", "Offer", "Rejected"}
DEFAULT_COLOR = "#0089a8"
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

# Columns the API sends back to the browser
FIELDS = "id, company, role, status, location, date, salary, color, notes, job_url, interview_at, created_at"

# Deleted applications are kept this long so Undo can restore them,
# then removed for good the next time anything is deleted.
KEEP_DELETED_FOR = "-1 day"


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
        "interview_at": text("interview_at", 16),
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
    if values["interview_at"]:
        try:
            # The browser's date+time picker sends "2026-12-03T14:00"
            datetime.strptime(values["interview_at"], "%Y-%m-%dT%H:%M")
        except ValueError:
            return None, "Interview time must be a valid date and time."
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


def find_application(db, application_id, deleted=False):
    """Get one of the logged-in user's applications, or None.

    deleted=False looks at normal applications; deleted=True looks only at
    ones in the "recently deleted" state (used by Undo).
    """
    condition = "deleted_at IS NOT NULL" if deleted else "deleted_at IS NULL"
    return db.execute(
        f"SELECT * FROM applications WHERE id = ? AND user_id = ? AND {condition}",
        (application_id, session["user_id"]),
    ).fetchone()


def record_status(db, application_id, status):
    """Add a line to the history timeline."""
    db.execute("INSERT INTO status_history (application_id, status) VALUES (?, ?)", (application_id, status))


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


@bp.route("/")
@login_required
def home():
    return render_template("index.html", active_page="tracker")


@bp.route("/interviews")
@login_required
def interviews():
    return render_template("interviews.html", active_page="interviews")


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


@bp.route("/api/applications")
@login_required
def list_applications():
    with get_db() as db:
        rows = db.execute(
            f"""SELECT {FIELDS} FROM applications
                WHERE user_id = ? AND deleted_at IS NULL
                ORDER BY created_at DESC, id DESC""",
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
               (user_id, company, role, status, location, date, salary, color, notes, job_url, interview_at)
               VALUES (:user_id, :company, :role, :status, :location, :date, :salary, :color, :notes, :job_url, :interview_at)""",
            {"user_id": session["user_id"], **values},  # :name placeholders read from this dict
        )
        record_status(db, cursor.lastrowid, values["status"])   # first entry in its history
    return jsonify(id=cursor.lastrowid), 201


@bp.route("/api/applications/<int:application_id>", methods=["PUT"])
@login_required
def update_application(application_id):
    values, error = clean_application(request.get_json(silent=True))
    if error:
        return jsonify(error=error), 400
    with get_db() as db:
        current = find_application(db, application_id)
        if current is None:     # doesn't exist, isn't yours, or was deleted
            return jsonify(error="Application not found."), 404
        db.execute(
            """UPDATE applications SET
               company = :company, role = :role, status = :status, location = :location,
               date = :date, salary = :salary, color = :color, notes = :notes,
               job_url = :job_url, interview_at = :interview_at
               WHERE id = :id AND user_id = :user_id""",
            {"id": application_id, "user_id": session["user_id"], **values},
        )
        # Only add to the history when the status actually changed
        if values["status"] != current["status"]:
            record_status(db, application_id, values["status"])
    return jsonify(updated=True)


@bp.route("/api/applications/<int:application_id>", methods=["DELETE"])
@login_required
def delete_application(application_id):
    with get_db() as db:
        # "Soft delete": mark it deleted instead of removing it, so Undo works
        cursor = db.execute(
            """UPDATE applications SET deleted_at = CURRENT_TIMESTAMP
               WHERE id = ? AND user_id = ? AND deleted_at IS NULL""",
            (application_id, session["user_id"]),
        )
        if cursor.rowcount == 0:
            return jsonify(error="Application not found."), 404
        # Clean up: anything deleted more than a day ago is removed for good
        old = "SELECT id FROM applications WHERE user_id = ? AND deleted_at < datetime('now', ?)"
        db.execute(f"DELETE FROM status_history WHERE application_id IN ({old})", (session["user_id"], KEEP_DELETED_FOR))
        db.execute("DELETE FROM applications WHERE user_id = ? AND deleted_at < datetime('now', ?)",
                   (session["user_id"], KEEP_DELETED_FOR))
    return "", 204


@bp.route("/api/applications/<int:application_id>/restore", methods=["POST"])
@login_required
def restore_application(application_id):
    """Undo a delete."""
    with get_db() as db:
        if find_application(db, application_id, deleted=True) is None:
            return jsonify(error="That application can't be restored anymore."), 404
        db.execute("UPDATE applications SET deleted_at = NULL WHERE id = ? AND user_id = ?",
                   (application_id, session["user_id"]))
    return jsonify(restored=True)


@bp.route("/api/applications/<int:application_id>/history")
@login_required
def application_history(application_id):
    with get_db() as db:
        if find_application(db, application_id) is None:
            return jsonify(error="Application not found."), 404
        rows = db.execute(
            "SELECT status, changed_at FROM status_history WHERE application_id = ? ORDER BY changed_at, id",
            (application_id,),
        ).fetchall()
    return jsonify([dict(row) for row in rows])


def safe_cell(value):
    """Stop "CSV injection".

    Spreadsheet apps treat a cell starting with = + - or @ as a formula,
    and a formula can do harmful things when the file is opened. Adding
    a ' in front makes Excel/Sheets show it as plain text instead.
    """
    text = str(value or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


@bp.route("/api/applications/export.csv")
@login_required
def export_applications():
    with get_db() as db:
        rows = db.execute(
            """SELECT company, role, status, location, date, interview_at, salary, job_url, notes, created_at
               FROM applications WHERE user_id = ? AND deleted_at IS NULL ORDER BY created_at, id""",
            (session["user_id"],),
        ).fetchall()
    # Write the CSV into a string in memory, then send it as a file download
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Company", "Job title", "Status", "Location", "Date applied",
                     "Interview", "Salary", "Job link", "Notes", "Added (UTC)"])
    for row in rows:
        writer.writerow([safe_cell(value) for value in row])
    filename = f"job-applications-{date.today().isoformat()}.csv"
    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        # "attachment" tells the browser to download it instead of showing it
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

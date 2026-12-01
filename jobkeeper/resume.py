"""Resume builder: the /resume page and the API that saves it.

The resume is stored as one JSON text blob per user in the resumes table.
"""
import json

from flask import Blueprint, jsonify, render_template, request, session

from .db import get_db
from .security import login_required

bp = Blueprint("resume", __name__)


@bp.route("/resume")
@login_required
def resume():
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
        saved = db.execute("SELECT resume_json FROM resumes WHERE user_id = ?", (session["user_id"],)).fetchone()
    resume_data = json.loads(saved["resume_json"]) if saved else {
        "summary": user["headline"] or "",
        "skills": "",
        "experience": [],
        "education": [],
    }
    resume_data.setdefault("headline", user["headline"] or "")
    resume_data.setdefault("location", user["location"] or "")
    personal_data = {
        "name": user["name"],
        "email": user["email"],
        "phone": user["phone"] or "",
        "location": user["location"] or "",
        "headline": user["headline"] or "",
    }
    return render_template(
        "resume.html",
        active_page="resume",
        user=user,
        personal_data=personal_data,
        resume_data=resume_data,
        resume_saved=saved is not None,
    )



@bp.route("/api/resume", methods=["PUT"])
@login_required
def save_resume():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Resume data is required."), 400

    def clean_entries(key, fields):
        entries = data.get(key, [])
        if not isinstance(entries, list):
            raise ValueError(f"{key.title()} must be a list.")
        if len(entries) > 10 or any(not isinstance(entry, dict) for entry in entries):
            raise ValueError(f"{key.title()} can contain up to 10 valid entries.")
        return [
            {field: str(entry.get(field) or "").strip()[:limit] for field, limit in fields.items()}
            for entry in entries[:10]
        ]

    try:
        resume_data = {
            "headline": str(data.get("headline") or "").strip()[:200],
            "location": str(data.get("location") or "").strip()[:120],
            "summary": str(data.get("summary") or "").strip()[:3000],
            "skills": str(data.get("skills") or "").strip()[:2000],
            "experience": clean_entries(
                "experience",
                {"title": 160, "company": 160, "location": 120, "start": 40, "end": 40, "description": 1600},
            ),
            "education": clean_entries(
                "education",
                {"degree": 160, "school": 160, "location": 120, "start": 40, "end": 40, "details": 1000},
            ),
        }
    except ValueError as error:
        return jsonify(error=str(error)), 400

    with get_db() as db:
        db.execute(
            """INSERT INTO resumes (user_id, resume_json, updated_at)
               VALUES (?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(user_id) DO UPDATE SET
               resume_json = excluded.resume_json, updated_at = CURRENT_TIMESTAMP""",
            (session["user_id"], json.dumps(resume_data)),
        )
    return jsonify(saved=True)


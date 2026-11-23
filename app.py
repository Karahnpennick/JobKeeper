import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches
from html.parser import HTMLParser
from functools import wraps
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import Request as URLRequest, urlopen

from flask import Flask, current_app, jsonify, redirect, render_template, request, session, url_for
from urllib.parse import urlencode, urlparse
from werkzeug.utils import secure_filename

app = Flask(__name__)


def load_secret_key():
    configured_key = os.environ.get("SECRET_KEY")
    if configured_key:
        return configured_key

    os.makedirs(app.instance_path, exist_ok=True)
    key_path = os.path.join(app.instance_path, "secret_key")
    try:
        with open(key_path, "x", encoding="utf-8") as key_file:
            key_file.write(secrets.token_hex(32))
    except FileExistsError:
        pass

    with open(key_path, "r", encoding="utf-8") as key_file:
        secret_key = key_file.read().strip()
    if not secret_key:
        raise RuntimeError(f"The Flask secret key file is empty: {key_path}")
    return secret_key


app.secret_key = load_secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = os.path.join(app.root_path, "static", "avatars")
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

DATABASE = os.path.join(app.root_path, "job_tracker.db")
JOB_FEED_URL = "https://jobicy.com/api/jobs?count=100&geo=usa"
JOB_FEED_CACHE = {"jobs": [], "last_update": "", "expires_at": 0.0}
JOB_FEED_LOCK = Lock()
USAJOBS_CACHE = {}
USAJOBS_LOCK = Lock()


class PlainTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def get_job_feed():
    if JOB_FEED_CACHE["expires_at"] > time.monotonic():
        return JOB_FEED_CACHE["jobs"]

    with JOB_FEED_LOCK:
        if JOB_FEED_CACHE["expires_at"] > time.monotonic():
            return JOB_FEED_CACHE["jobs"]
        req = URLRequest(JOB_FEED_URL, headers={"Accept": "application/json", "User-Agent": "JobTracker/1.0"})
        try:
            with urlopen(req, timeout=15) as response:
                payload = json.load(response)
        except HTTPError as error:
            current_app.logger.warning("Jobicy feed returned HTTP %s", error.code)
            raise RuntimeError("The job listings service is temporarily unavailable.") from error
        except (URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
            current_app.logger.warning("Could not retrieve Jobicy listings: %s", error)
            raise RuntimeError("The job listings service is temporarily unavailable.") from error

        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list):
            current_app.logger.error("Jobicy returned an unexpected jobs response.")
            raise RuntimeError("The job listings service returned an invalid response.")

        JOB_FEED_CACHE["jobs"] = jobs
        JOB_FEED_CACHE["last_update"] = str(payload.get("lastUpdate") or "")
        JOB_FEED_CACHE["expires_at"] = time.monotonic() + 3600
        return jobs


def plain_text(value, limit=400):
    parser = PlainTextParser()
    parser.feed(str(value or ""))
    return " ".join(" ".join(parser.parts).split())[:limit]


def close_word(word, candidates):
    if len(word) < 4:
        return None
    cutoff = max(0.7, 1 - 1.5 / len(word))
    matches = get_close_matches(word, candidates, n=1, cutoff=cutoff)
    return matches[0] if matches else None


def serialize_job(job):
    url = str(job.get("url") or "")
    if urlparse(url).hostname != "jobicy.com" or urlparse(url).scheme != "https":
        return None

    job_types = job.get("jobType") or []
    if isinstance(job_types, str):
        job_types = [job_types]
    salary_min = job.get("salaryMin")
    salary_max = job.get("salaryMax")
    salary = ""
    if salary_min or salary_max:
        try:
            low = int(salary_min) if salary_min else None
            high = int(salary_max) if salary_max else None
        except (TypeError, ValueError):
            low = high = None
        if low is not None or high is not None:
            currency = str(job.get("salaryCurrency") or "USD")
            if low is not None and high is not None:
                salary = f"{currency} {low:,}–{high:,}"
            else:
                salary = f"{currency} {low if low is not None else high:,}"
            if job.get("salaryPeriod"):
                salary += f" / {plain_text(job['salaryPeriod'], 30)}"
    try:
        salary_minimum = int(salary_min) if salary_min is not None else None
    except (TypeError, ValueError):
        salary_minimum = None
    salary_period = plain_text(job.get("salaryPeriod"), 30).casefold()
    annual_multiplier = {
        "yearly": 1,
        "annual": 1,
        "monthly": 12,
        "weekly": 52,
        "hourly": 2080,
        "daily": 260,
    }.get(salary_period)
    annual_salary_minimum = (
        salary_minimum * annual_multiplier
        if salary_minimum is not None and job.get("salaryCurrency") == "USD" and annual_multiplier
        else None
    )
    industries = job.get("jobIndustry") or []
    if isinstance(industries, str):
        industries = [industries]
    return {
        "id": job.get("id"),
        "title": plain_text(job.get("jobTitle"), 180),
        "company": plain_text(job.get("companyName"), 120),
        "location": plain_text(job.get("jobGeo") or "United States", 100),
        "types": [plain_text(item, 40) for item in job_types if item],
        "industries": [plain_text(item, 60) for item in industries if item],
        "published": plain_text(job.get("pubDate"), 40),
        "salary": salary,
        "salary_min_annual": annual_salary_minimum,
        "excerpt": plain_text(job.get("jobExcerpt"), 400),
        "workplace": "Remote",
        "source": "Jobicy",
        "url": url,
    }


def fetch_usajobs(keyword, location, posted_within):
    api_key = os.environ.get("USAJOBS_API_KEY", "").strip()
    user_agent = os.environ.get("USAJOBS_USER_AGENT", "").strip()
    if not api_key or not user_agent:
        return [], "Add USAJOBS_API_KEY and USAJOBS_USER_AGENT to enable federal listings."

    params = {
        "ResultsPerPage": "100",
        "Page": "1",
        "Fields": "Full",
        "WhoMayApply": "public",
        "SortField": "opendate",
        "SortDirection": "desc",
    }
    if keyword:
        params["Keyword"] = keyword
    if location:
        params["LocationName"] = location
    if posted_within != "all":
        params["DatePosted"] = "1" if posted_within == "24h" else posted_within[:-1]
    cache_key = tuple(sorted(params.items()))
    cached = USAJOBS_CACHE.get(cache_key)
    if cached and cached["expires_at"] > time.monotonic():
        return cached["jobs"], None

    with USAJOBS_LOCK:
        cached = USAJOBS_CACHE.get(cache_key)
        if cached and cached["expires_at"] > time.monotonic():
            return cached["jobs"], None
        url = f"https://data.usajobs.gov/api/search?{urlencode(params)}"
        req = URLRequest(
            url,
            headers={
                "Host": "data.usajobs.gov",
                "User-Agent": user_agent,
                "Authorization-Key": api_key,
                "Accept": "application/json",
            },
        )
        try:
            with urlopen(req, timeout=15) as response:
                payload = json.load(response)
        except HTTPError as error:
            current_app.logger.warning("USAJOBS API returned HTTP %s", error.code)
            if error.code == 401 or error.code == 403:
                return [], "USAJOBS rejected its API credentials. Check the key and registered email."
            return [], f"USAJOBS is temporarily unavailable (HTTP {error.code})."
        except (URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
            current_app.logger.warning("Could not retrieve USAJOBS listings: %s", error)
            return [], "USAJOBS is temporarily unavailable. Please try again."

        result = payload.get("SearchResult") if isinstance(payload, dict) else None
        items = result.get("SearchResultItems") if isinstance(result, dict) else None
        if not isinstance(items, list):
            current_app.logger.error("USAJOBS returned an unexpected search response.")
            return [], "USAJOBS returned an invalid response."

        jobs = []
        for item in items:
            descriptor = item.get("MatchedObjectDescriptor", {}) if isinstance(item, dict) else {}
            job = serialize_usajob(descriptor)
            if job:
                jobs.append(job)
        USAJOBS_CACHE[cache_key] = {
            "jobs": jobs,
            "expires_at": time.monotonic() + 1800,
        }
        return jobs, None


def serialize_usajob(descriptor):
    if not isinstance(descriptor, dict):
        return None
    url = str(descriptor.get("PositionURI") or "")
    hostname = urlparse(url).hostname
    if urlparse(url).scheme != "https" or hostname not in {"usajobs.gov", "www.usajobs.gov"}:
        return None

    categories = descriptor.get("JobCategory") or []
    schedules = descriptor.get("PositionSchedule") or []
    offerings = descriptor.get("PositionOfferingType") or []
    remuneration = descriptor.get("PositionRemuneration") or []
    if isinstance(categories, dict):
        categories = [categories]
    if isinstance(schedules, dict):
        schedules = [schedules]
    if isinstance(offerings, dict):
        offerings = [offerings]
    if isinstance(remuneration, dict):
        remuneration = [remuneration]
    details = (descriptor.get("UserArea") or {}).get("Details") or {}
    types = [
        plain_text(item.get("Name"), 50)
        for item in schedules + offerings
        if isinstance(item, dict) and item.get("Name")
    ]
    industries = [
        plain_text(item.get("Name"), 80)
        for item in categories
        if isinstance(item, dict) and item.get("Name")
    ]
    pay = remuneration[0] if remuneration and isinstance(remuneration[0], dict) else {}
    salary_min = pay.get("MinimumRange") or details.get("SalaryMinimum")
    salary_max = pay.get("MaximumRange") or details.get("SalaryMaximum")
    period_value = pay.get("RateIntervalCode") or {}
    salary_period = period_value.get("Name", "") if isinstance(period_value, dict) else str(period_value)
    salary = ""
    try:
        low = int(float(salary_min)) if salary_min else None
        high = int(float(salary_max)) if salary_max else None
    except (TypeError, ValueError):
        low = high = None
    if low is not None or high is not None:
        if low is not None and high is not None:
            salary = f"USD {low:,}–{high:,}"
        else:
            salary = f"USD {low if low is not None else high:,}"
        if salary_period:
            salary += f" / {plain_text(salary_period, 30)}"

    annual_multiplier = 1 if any(value in salary_period.casefold() for value in ("year", "annual")) else None
    if any(value in salary_period.casefold() for value in ("hour",)):
        annual_multiplier = 2080
    elif "month" in salary_period.casefold():
        annual_multiplier = 12
    elif "week" in salary_period.casefold():
        annual_multiplier = 52
    salary_min_annual = low * annual_multiplier if low is not None and annual_multiplier else None
    position_locations = descriptor.get("PositionLocation") or []
    if isinstance(position_locations, dict):
        position_locations = [position_locations]
    location = plain_text(
        descriptor.get("PositionLocationDisplay")
        or ", ".join(
            item.get("LocationName", "")
            for item in position_locations
            if isinstance(item, dict)
        ),
        180,
    )
    return {
        "id": f"usajobs-{descriptor.get('PositionID', url)}",
        "title": plain_text(descriptor.get("PositionTitle"), 180),
        "company": plain_text(descriptor.get("OrganizationName") or descriptor.get("DepartmentName"), 120),
        "location": location or "United States",
        "types": types,
        "industries": industries,
        "published": plain_text(descriptor.get("PublicationStartDate"), 40),
        "salary": salary,
        "salary_min_annual": salary_min_annual,
        "excerpt": plain_text(descriptor.get("PositionSummary") or details.get("JobSummary"), 400),
        "workplace": "Remote" if details.get("RemoteIndicator") else "Federal location",
        "source": "USAJOBS",
        "url": url,
    }


def get_db():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                location TEXT,
                date TEXT,
                salary TEXT,
                color TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS resumes (
                user_id INTEGER PRIMARY KEY,
                resume_json TEXT NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(users)").fetchall()}
        for name, column_type in (
            ("phone", "TEXT"),
            ("location", "TEXT"),
            ("headline", "TEXT"),
            ("website", "TEXT"),
            ("linkedin", "TEXT"),
            ("profile_picture", "TEXT"),
        ):
            if name not in columns:
                db.execute(f"ALTER TABLE users ADD COLUMN {name} {column_type}")


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000).hex()
    return f"{salt}${digest}"


def verify_password(password, stored_hash):
    try:
        salt, digest = stored_hash.split("$", 1)
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000).hex()
    return secrets.compare_digest(candidate, digest)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify(error="Please log in"), 401
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


@app.route("/")
@login_required
def home():
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    return render_template("index.html", user=user)


@app.route("/jobs")
@login_required
def jobs():
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    return render_template("jobs.html", user=user)


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if "user_id" in session:
        return redirect(url_for("home"))
    error = None
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(name) < 2:
            error = "Please enter your name."
        elif "@" not in email:
            error = "Please enter a valid email address."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        else:
            with get_db() as db:
                existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                if existing:
                    error = "An account with that email already exists."
                else:
                    cursor = db.execute(
                        "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                        (name, email, password_hash(password)),
                    )
                    session.clear()
                    session["user_id"] = cursor.lastrowid
                    session["user_name"] = name
                    return redirect(url_for("home"))
    return render_template("auth.html", mode="signup", error=error)


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("home"))
    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with get_db() as db:
            user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not verify_password(password, user["password_hash"]):
            error = "Email or password is incorrect."
        else:
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            return redirect(url_for("home"))
    return render_template("auth.html", mode="login", error=error)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/account", methods=["GET", "POST"])
@login_required
def account():
    message = None
    error = None
    with get_db() as db:
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            location = request.form.get("location", "").strip()
            headline = request.form.get("headline", "").strip()
            website = request.form.get("website", "").strip()
            linkedin = request.form.get("linkedin", "").strip()
            new_password = request.form.get("new_password", "")
            if len(name) < 2:
                error = "Please enter your full name."
            elif "@" not in email:
                error = "Please enter a valid email address."
            else:
                existing = db.execute("SELECT id FROM users WHERE email = ? AND id != ?", (email, session["user_id"])).fetchone()
                if existing:
                    error = "That email address is already in use."
                else:
                    profile_picture = None
                    upload = request.files.get("profile_picture")
                    if upload and upload.filename:
                        extension = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
                        if extension not in {"png", "jpg", "jpeg", "webp"}:
                            error = "Profile pictures must be PNG, JPG, JPEG, or WEBP."
                        else:
                            filename = f"user-{session['user_id']}-{secrets.token_hex(6)}.{extension}"
                            filename = secure_filename(filename)
                            upload.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
                            profile_picture = filename
                    if not error:
                        fields = (
                            "name = ?, email = ?, phone = ?, location = ?, headline = ?, website = ?, linkedin = ?"
                        )
                        values = [name, email, phone, location, headline, website, linkedin]
                        if profile_picture:
                            fields += ", profile_picture = ?"
                            values.append(profile_picture)
                        if new_password:
                            if len(new_password) < 8:
                                error = "New password must be at least 8 characters."
                            else:
                                fields += ", password_hash = ?"
                                values.append(password_hash(new_password))
                        if not error:
                            values.append(session["user_id"])
                            db.execute(f"UPDATE users SET {fields} WHERE id = ?", values)
                            session["user_name"] = name
                            message = "Your account has been updated."
        user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    return render_template("account.html", user=user, message=message, error=error)


@app.route("/resume")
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
        user=user,
        personal_data=personal_data,
        resume_data=resume_data,
        resume_saved=saved is not None,
    )


@app.route("/api/applications")
@login_required
def list_applications():
    with get_db() as db:
        rows = db.execute(
            "SELECT id, company, role, status, location, date, salary, color FROM applications WHERE user_id = ? ORDER BY created_at DESC",
            (session["user_id"],),
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@app.route("/api/resume", methods=["PUT"])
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


@app.route("/api/job-search")
@login_required
def search_jobs():
    keyword_query = request.args.get("q", "").strip()[:100]
    keyword = keyword_query.casefold()
    location_query = request.args.get("location", "").strip()[:100]
    opportunity_type = request.args.get("type", "all")
    employment_type = request.args.get("employment_type", "all").strip().casefold()
    industry = request.args.get("industry", "all").strip().casefold()
    posted_within = request.args.get("posted_within", "all")
    try:
        minimum_salary = int(request.args.get("minimum_salary", "0") or "0")
    except ValueError:
        return jsonify(error="Minimum salary must be a whole number."), 400
    if opportunity_type not in {"all", "jobs", "internships"}:
        return jsonify(error="Choose jobs, internships, or all opportunities."), 400
    if posted_within not in {"all", "24h", "3d", "7d"}:
        return jsonify(error="Choose a valid date-posted range."), 400
    if minimum_salary < 0 or minimum_salary > 10000000:
        return jsonify(error="Minimum salary must be between 0 and 10,000,000."), 400
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        return jsonify(error="Page must be a positive number."), 400

    jobicy_notice = None
    try:
        feed = get_job_feed()
    except RuntimeError as error:
        feed = []
        jobicy_notice = str(error)
    federal_jobs, federal_notice = fetch_usajobs(keyword_query, location_query, posted_within)
    source_notices = [notice for notice in (jobicy_notice, federal_notice) if notice]

    matches = []
    searchable_jobs = []
    vocabulary = set()
    available_employment_types = set()
    available_industries = set()
    job_sources = [(item, serialize_job(item), item) for item in feed if isinstance(item, dict)]
    job_sources.extend((job, job, {}) for job in federal_jobs)
    for item, job, source_data in job_sources:
        if not isinstance(item, dict):
            continue
        if not job or not job["title"] or not job["company"]:
            continue
        type_text = " ".join(job["types"]).casefold()
        available_employment_types.update(job["types"])
        available_industries.update(job["industries"])
        if employment_type != "all" and employment_type not in type_text:
            continue
        if industry != "all" and industry not in (value.casefold() for value in job["industries"]):
            continue
        is_internship = "intern" in (job["title"] + " " + type_text).casefold()
        if opportunity_type == "internships" and not is_internship:
            continue
        if opportunity_type == "jobs" and is_internship:
            continue
        if minimum_salary and (job["salary_min_annual"] is None or job["salary_min_annual"] < minimum_salary):
            continue
        if posted_within != "all":
            try:
                published = datetime.fromisoformat(str(job["published"]).replace("Z", "+00:00"))
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            age = datetime.now(timezone.utc) - published
            maximum_age = {"24h": timedelta(days=1), "3d": timedelta(days=3), "7d": timedelta(days=7)}[posted_within]
            if age > maximum_age:
                continue
        industries = job["industries"]
        tags = source_data.get("jobTag") or source_data.get("jobTags") or []
        if isinstance(tags, str):
            tags = [tags]
        description = plain_text(source_data.get("jobDescription") or job["excerpt"], 100000)
        searchable = " ".join(
            (
                job["title"],
                job["company"],
                job["location"],
                type_text,
                job["excerpt"],
                description,
                " ".join(str(value) for value in industries),
                " ".join(str(value) for value in tags),
            )
        ).casefold()
        words = set(re.findall(r"[a-z0-9+#]{3,}", searchable))
        vocabulary.update(words)
        searchable_jobs.append((job, searchable, words))

    query_tokens = re.findall(r"[a-z0-9+#]+", keyword)
    corrected_tokens = []
    for token in query_tokens:
        if any(token in word for word in vocabulary):
            corrected_tokens.append(token)
        else:
            corrected_tokens.append(close_word(token, vocabulary) or token)
    suggested_query = " ".join(corrected_tokens)

    for job, searchable, words in searchable_jobs:
        if keyword and not all(
            token in searchable or close_word(token, words)
            for token in query_tokens
        ):
            continue
        matches.append(job)

    page_size = 20
    start = (page - 1) * page_size
    return jsonify(
        jobs=matches[start:start + page_size],
        total=len(matches),
        page=page,
        has_more=start + page_size < len(matches),
        feed_size=len(job_sources),
        last_update=JOB_FEED_CACHE["last_update"],
        federal_notice=" ".join(source_notices),
        federal_count=len(federal_jobs),
        employment_types=sorted(available_employment_types),
        industries=sorted(available_industries),
        suggested_query=suggested_query if suggested_query != " ".join(query_tokens) else "",
    )


@app.route("/api/applications", methods=["POST"])
@login_required
def create_application():
    data = request.get_json(silent=True) or {}
    company = str(data.get("company", "")).strip()
    role = str(data.get("role", "")).strip()
    status = str(data.get("status", "Applied")).strip()
    if not company or not role:
        return jsonify(error="Company and job title are required"), 400
    if status not in {"Saved", "Applied", "Interview", "Offer", "Rejected"}:
        status = "Applied"
    with get_db() as db:
        cursor = db.execute(
            """INSERT INTO applications
               (user_id, company, role, status, location, date, salary, color)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session["user_id"],
                company,
                role,
                status,
                str(data.get("location", "")).strip(),
                str(data.get("date", "")).strip(),
                str(data.get("salary", "")).strip(),
                str(data.get("color", "#5167a8")).strip(),
            ),
        )
    return jsonify(id=cursor.lastrowid), 201


@app.route("/api/applications/<int:application_id>", methods=["DELETE"])
@login_required
def delete_application(application_id):
    with get_db() as db:
        db.execute(
            "DELETE FROM applications WHERE id = ? AND user_id = ?",
            (application_id, session["user_id"]),
        )
    return "", 204


init_db()

if __name__ == "__main__":
    app.run(debug=True)
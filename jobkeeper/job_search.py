"""Find Jobs: the /jobs page and the search API.

Listings come from two free sources:
- Jobicy (remote jobs), cached for 1 hour
- USAJOBS (federal jobs), needs USAJOBS_API_KEY and USAJOBS_USER_AGENT
  environment variables, cached for 30 minutes per search
The fetching/cleaning code lives in feeds.py; this file filters and ranks.
"""
import re
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, render_template, request, session

from .db import get_db
from .feeds import JOB_FEED_CACHE, close_word, fetch_usajobs, get_job_feed, plain_text, serialize_job
from .security import login_required

bp = Blueprint("job_search", __name__)


@bp.route("/jobs")
@login_required
def jobs():
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    return render_template("jobs.html", user=user, active_page="jobs")



@bp.route("/api/job-search")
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


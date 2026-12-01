"""Fetching and cleaning job listings from Jobicy and USAJOBS.

Each listing is turned into the same simple dictionary shape
(title, company, location, salary, url, ...) so the rest of the app
doesn't care which source it came from. Every text value goes through
plain_text() to strip HTML, and only https links to the real job sites
are kept, so nothing harmful from an outside feed reaches the page.
"""
import json
import os
import time
from difflib import get_close_matches
from html.parser import HTMLParser
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request as URLRequest, urlopen

from flask import current_app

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


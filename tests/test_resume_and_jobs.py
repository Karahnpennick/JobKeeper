"""Tests for the resume API and the job search API.

The job search normally calls Jobicy and USAJOBS over the internet. Tests
must not depend on outside websites, so monkeypatch swaps those functions
for fake ones that return a known listing.
"""
from jobkeeper import job_search

FAKE_JOBICY = [{
    "id": 1,
    "url": "https://jobicy.com/jobs/1",
    "jobTitle": "Junior Python Developer",
    "companyName": "Acme",
    "jobGeo": "USA",
    "jobType": ["Full-Time"],
    "jobIndustry": ["Software"],
    "jobExcerpt": "Build Flask apps",
    "pubDate": "2026-11-29T10:00:00Z",
}]


def use_fake_feeds(monkeypatch):
    monkeypatch.setattr(job_search, "get_job_feed", lambda: FAKE_JOBICY)
    monkeypatch.setattr(job_search, "fetch_usajobs", lambda *args: ([], None))


def test_save_and_load_resume(user):
    data = {"summary": "Army veteran learning software", "skills": "Python, Flask",
            "experience": [{"title": "Infantryman", "company": "US Army"}], "education": []}
    assert user.api("PUT", "/api/resume", data).status_code == 200
    page = user.client.get("/resume").get_data(as_text=True)
    assert "Army veteran learning software" in page


def test_resume_rejects_bad_data(user):
    assert user.api("PUT", "/api/resume", {"experience": "not a list"}).status_code == 400


def test_job_search_finds_matching_job(user, monkeypatch):
    use_fake_feeds(monkeypatch)
    result = user.api("GET", "/api/job-search?q=python").get_json()
    assert result["total"] == 1
    assert result["jobs"][0]["company"] == "Acme"


def test_job_search_suggests_spelling_fix(user, monkeypatch):
    use_fake_feeds(monkeypatch)
    result = user.api("GET", "/api/job-search?q=pyhton").get_json()
    assert result["suggested_query"] == "python"


def test_job_search_validates_filters(user):
    assert user.api("GET", "/api/job-search?type=pirate").status_code == 400
    assert user.api("GET", "/api/job-search?minimum_salary=lots").status_code == 400

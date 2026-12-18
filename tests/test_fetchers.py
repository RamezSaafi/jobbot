"""Fetchers that once lost part of a posting. The answers are made up; nothing is downloaded."""

from types import SimpleNamespace

import fetchers
import rules


def test_lever_requirements_are_read(monkeypatch, make_job):
    posting = {
        "text": "Backend Engineer",
        "hostedUrl": "https://example.com/1",
        "categories": {"location": "Berlin"},
        "descriptionPlain": "You build our API with Python, Django, PostgreSQL and Docker.",
        "lists": [{"text": "Requirements", "content": "&lt;li&gt;5+ years of experience&lt;/li&gt;<li>Python</li>"}],
        "additionalPlain": "We cannot offer visa sponsorship.",
    }
    monkeypatch.setattr(fetchers, "http_json", lambda *a, **k: [posting])
    (job,) = fetchers.fetch_lever("acme")
    assert "Requirements: 5+ years of experience Python" in job["description"]
    assert rules.seniority_check(job["title"], job["description"])[0] == "too_senior"
    assert rules.visa_signal(job["description"]) == "blocked"


def feed(*positions):
    rows = "".join(
        f"<position><id>{i}</id><name>Developer</name><office>Berlin</office><yearsOfExperience>{years}</yearsOfExperience>"
        f"<jobDescriptions><jobDescription><value>{text}</value></jobDescription></jobDescriptions></position>"
        for i, text, years in positions
    )
    return SimpleNamespace(content=f"<workzag-jobs>{rows}</workzag-jobs>".encode())


def test_personio_uses_the_language_that_has_a_text(monkeypatch):
    def get(url, **kwargs):
        if url.endswith("?language=en"):
            return feed((1, "You build web apps.", "2-5"), (2, "", "lt-1"))
        return feed((1, "", "2-5"), (2, "Du baust Web-Apps.", "lt-1"))

    monkeypatch.setattr(fetchers.requests, "get", get)
    jobs = {j["url"].split("/")[-1]: j["description"] for j in fetchers.fetch_personio("acme")}
    assert jobs["1"].startswith("You build web apps.") and "2 to 5 years of experience" in jobs["1"]
    assert jobs["2"] == "Du baust Web-Apps."

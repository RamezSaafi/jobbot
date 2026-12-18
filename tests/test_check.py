"""The daily check that waiting postings are still open. The sites' answers are made up; nothing is downloaded."""

from types import SimpleNamespace

import pytest

import postings


def answer(status=200, text="", url="https://example.com", data=None):
    return SimpleNamespace(status_code=status, text=text, url=url, json=lambda: data)


def status_of(db, key):
    return db.execute("SELECT status FROM jobs WHERE id=?", (key,)).fetchone()["status"]


@pytest.mark.parametrize("source", ["smartrecruiters:acme", "workablesearch", "workday:acme", "jooble", "reed", "lever:acme", "eures"])
def test_every_board_is_asked(db, add_job, monkeypatch, source):
    """These boards were once counted as 'verified' without being asked, so closed jobs stayed in the queue for weeks."""
    add_job(id="old", source=source, url="https://example.com/jobs/old", status="prepared")
    add_job(id="live", source=source, url="https://example.com/jobs/live", status="prepared")
    monkeypatch.setattr(postings, "posting_state", lambda url: "closed" if url.endswith("old") else "open")
    postings.cmd_check()
    assert status_of(db, "old") == "closed"
    assert status_of(db, "live") == "prepared"


def test_unreadable_page_is_kept_and_named(db, add_job, monkeypatch, capsys):
    add_job(id="wall", source="jooble", company="Walled", status="prepared")
    monkeypatch.setattr(postings, "posting_state", lambda url: "unknown")
    postings.cmd_check()
    assert status_of(db, "wall") == "prepared"
    out = capsys.readouterr().out
    assert "1 could not be checked" in out and "Walled" in out


def test_linkedin_is_never_asked(db, add_job, monkeypatch):
    add_job(id="li", source="linkedin", url="https://www.linkedin.com/jobs/view/1234567", status="prepared")
    monkeypatch.setattr(postings, "posting_state", lambda url: pytest.fail("LinkedIn was asked"))
    postings.cmd_check()
    assert status_of(db, "li") == "prepared"


@pytest.mark.parametrize("code, expected", [(200, "open"), (410, "closed"), (404, "closed"), (429, "unknown")])
def test_workable_page(monkeypatch, code, expected):
    """An open Workable page holds almost no text, so only its answer code counts."""
    monkeypatch.setattr(postings.requests, "get", lambda url, **k: answer(code, "Developer | Acme | Jobs by Workable"))
    assert postings.posting_state("https://jobs.workable.com/view/abc/developer-at-acme") == expected


def test_greenhouse_still_uses_the_board_list(db, add_job, monkeypatch):
    add_job(id="gone", source="greenhouse:acme", url="https://boards.greenhouse.io/acme/jobs/111", status="prepared")
    add_job(id="here", source="greenhouse:acme", url="https://boards.greenhouse.io/acme/jobs/222", status="prepared")
    monkeypatch.setattr(postings.requests, "get", lambda url, **k: answer(url=url, data={"jobs": [{"id": 222}]}))
    postings.cmd_check()
    assert status_of(db, "gone") == "closed"
    assert status_of(db, "here") == "prepared"

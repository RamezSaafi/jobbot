"""Shared test setup. Runs before any jobbot module is imported, so the tests can never touch real data:
a temporary data folder, the fictional example files, no keys, no network and no model."""

import os
import socket
import sys
import tempfile
from pathlib import Path

import pytest

os.environ["JOBBOT_DATA"] = tempfile.mkdtemp(prefix="jobbot-tests-")
os.environ["JOBBOT_EXAMPLE"] = "1"
for name in ("FT_CLIENT_ID", "FT_CLIENT_SECRET", "JOOBLE_KEY", "REED_KEY", "GMAIL_APP_PASSWORD", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
    os.environ.pop(name, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise RuntimeError("tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def make_job():
    """Build a posting as the rules see it. Only give what matters for the test."""

    def make(**fields):
        job = dict(
            id="job1",
            source="greenhouse:acme",
            title="Junior Full-Stack Developer",
            company="Acme",
            location="Berlin, Germany",
            url="https://example.com/job1",
            description="You will build web apps with React, TypeScript, Python, Django, PostgreSQL and Docker.",
            contact_email=None,
            status="new",
            score=None,
            reasons=None,
            folder=None,
            sent_at=None,
            visa_signal=None,
            prepared_at=None,
            track=None,
            applied_at=None,
        )
        job.update(fields)
        return job

    return make


@pytest.fixture
def db():
    """The (temporary) database, emptied for each test."""
    import store

    store.db.execute("DELETE FROM jobs")
    store.db.commit()
    return store.db


@pytest.fixture
def add_job(db, make_job):
    def add(**fields):
        job = make_job(**fields)
        db.execute(f"INSERT INTO jobs({', '.join(job)}) VALUES ({', '.join('?' * len(job))})", list(job.values()))
        db.commit()
        return job["id"]

    return add

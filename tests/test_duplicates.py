"""Duplicate detection. same_posting compares two texts:
very close (97% or more) -> same, very different (under 55%) -> not the same, in between -> ask the local model (mocked here)."""

import difflib

import pytest

import duplicates as dup

TEXT = (
    "Our partner is looking for a junior web developer. You will build web pages with React and TypeScript, write a REST API in Django, fix bugs together with the support team, "
    "and take part in the weekly planning. We offer flexible hours, a training budget and a friendly team of eight people."
)
# The same opening, rewritten: close, but not a copy
REWRITTEN = (
    "Our partner is looking for a junior web developer. You will create user interfaces with React and TypeScript, maintain a REST API in Django, help the support team with bugs, "
    "and join the weekly planning. We offer remote days, a yearly training budget and a small team of eight people."
)
OTHER = "Night shift nurse for a hospital in the city centre. Care for patients, keep records, work weekends. Diploma in nursing needed."


class FakeModel:
    """Stands in for llm_json: gives a fixed answer and counts the calls."""

    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def __call__(self, system, user):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def model(monkeypatch):
    def use(reply):
        fake = FakeModel(reply)
        monkeypatch.setattr(dup, "llm_json", fake)
        return fake

    return use


def ratio(a, b):
    return difflib.SequenceMatcher(None, dup._posting_body(a), dup._posting_body(b), autojunk=False).ratio()


def test_same_text_in_two_places_needs_no_model(make_job, model):
    fake = model({"same": False})
    a = make_job(location="Berlin", description=TEXT + " The job is in Berlin.")
    b = make_job(location="Paris", description=TEXT + " The job is in Paris.")
    assert dup.same_posting(a, b) is True
    assert fake.calls == 0


def test_different_text_needs_no_model(make_job, model):
    fake = model({"same": True})
    a, b = make_job(description=TEXT), make_job(description=OTHER)
    assert ratio(a, b) < 0.55
    assert dup.same_posting(a, b) is False
    assert fake.calls == 0


def test_empty_text_is_never_a_duplicate(make_job, model):
    fake = model({"same": True})
    assert dup.same_posting(make_job(description=""), make_job(description="")) is False
    assert fake.calls == 0


@pytest.mark.parametrize("reply, expected", [({"same": True}, True), ({"same": False}, False), ({}, False), (RuntimeError("model is down"), False)])
def test_in_between_texts_are_decided_by_the_model(make_job, model, reply, expected):
    """If the model fails, both jobs are kept: a job is never hidden on a guess."""
    fake = model(reply)
    a, b = make_job(description=TEXT), make_job(description=REWRITTEN)
    assert 0.55 <= ratio(a, b) < 0.97  # really an in-between pair
    assert dup.same_posting(a, b) is expected
    assert fake.calls == 1


def status(db, job_id):
    return tuple(db.execute("SELECT status, COALESCE(reasons, '') FROM jobs WHERE id=?", (job_id,)).fetchone())


def test_same_employer_and_title_keeps_the_best(db, add_job, model):
    fake = model({"same": False})
    add_job(id="low", status="prepared", score=70)
    add_job(id="high", status="prepared", score=85)
    add_job(id="else", status="prepared", score=60, title="Junior Java Developer")
    groups, removed = dup.dedupe_repeats()
    assert (groups, len(removed)) == (1, 1)
    assert status(db, "high")[0] == "prepared"
    assert status(db, "low")[0] == "rejected"
    assert "repeat of high" in status(db, "low")[1]
    assert status(db, "else")[0] == "prepared"
    assert fake.calls == 0  # one employer, one title: the texts are not compared


def test_focus_country_beats_a_slightly_better_score(db, add_job, model):
    model({})
    add_job(id="sweden", status="prepared", score=80, location="Stockholm, Sweden")
    add_job(id="germany", status="prepared", score=78, location="Berlin, Germany")
    dup.dedupe_repeats()
    assert status(db, "germany")[0] == "prepared"
    assert status(db, "sweden")[0] == "rejected"


def test_a_job_you_applied_to_is_the_original(db, add_job, model):
    model({})
    add_job(id="done", status="applied", score=66)
    add_job(id="again", status="prepared", score=95)
    dup.dedupe_repeats()
    assert status(db, "done")[0] == "applied"
    assert "repeat of done" in status(db, "again")[1]


def test_unnamed_employers_are_never_grouped(db, add_job, model):
    model({"same": True})
    add_job(id="a", status="prepared", score=80, company="unknown")
    add_job(id="b", status="prepared", score=80, company="unknown")
    assert dup.dedupe_repeats() == (0, [])


@pytest.mark.parametrize("same, left", [(True, 1), (False, 2)])
def test_job_board_listings_are_compared_by_text(db, add_job, model, same, left):
    """A board lists many employers under its own name, so equal titles are not enough: the in-between texts go to the model."""
    fake = model({"same": same})
    add_job(id="a", status="prepared", score=80, company="Jobgether", description=TEXT)
    add_job(id="b", status="prepared", score=75, company="Jobgether", description=REWRITTEN)
    dup.dedupe_repeats()
    assert fake.calls == 1
    assert db.execute("SELECT count(*) FROM jobs WHERE status='prepared'").fetchone()[0] == left


def test_dry_run_changes_nothing(db, add_job, model):
    model({})
    add_job(id="a", status="prepared", score=80)
    add_job(id="b", status="prepared", score=75)
    groups, removed = dup.dedupe_repeats(apply=False)
    assert (groups, len(removed)) == (1, 1)
    assert status(db, "b")[0] == "prepared"

"""Scoring guards: the model proposes a score, hard rules can only lower it (or add the small focus-country bonus).
evaluate(job, answer) takes a ready model answer, so no model is needed here."""

import pytest

import places
import rules
import settings


def answer(**fields):
    return {"role_family": "web_fullstack", "seniority_ok": True, "visa_blocked": False, "score": 90, "reasons": "Good stack match.", **fields}


ELSEWHERE = dict(location="Stockholm, Sweden")  # not a focus country: no bonus in the way


def test_good_job_keeps_its_score(make_job):
    score, reasons, family = rules.evaluate(make_job(**ELSEWHERE), answer())
    assert score == 90
    assert family == "web_fullstack"
    assert reasons.startswith("[CV match")


def test_focus_country_bonus(make_job):
    assert rules.evaluate(make_job(), answer(score=70))[0] == 75
    assert rules.evaluate(make_job(visa_signal="offered"), answer(score=70))[0] == 80
    assert rules.evaluate(make_job(), answer(score=99))[0] == 100  # never above 100
    assert rules.evaluate(make_job(), answer(score=0))[0] == 0  # a zero stays a zero


def test_visa_block_gives_zero(make_job):
    assert rules.evaluate(make_job(visa_signal="blocked"), answer())[0] == 0


def test_model_cannot_invent_a_visa_block(make_job):
    """The model may claim 'visa blocked' for a posting that never mentions work authorization. Then the claim is ignored."""
    assert rules.evaluate(make_job(**ELSEWHERE), answer(visa_blocked=True))[0] == 90
    text = make_job()["description"] + " Applicants need an EU work permit."
    assert rules.evaluate(make_job(**ELSEWHERE, description=text), answer(visa_blocked=True))[0] == 0


@pytest.mark.parametrize("family, cap", sorted(rules.OFF_TARGET.items()))
def test_off_target_roles_are_capped(make_job, family, cap):
    assert rules.evaluate(make_job(**ELSEWHERE), answer(role_family=family, score=100))[0] == cap


def test_caps_stay_below_the_review_bar():
    assert all(cap < settings.CFG["search"]["min_score"] for cap in rules.OFF_TARGET.values())


@pytest.mark.parametrize(
    "extra, cap",
    [(" You have 5 years of experience.", 35), (" You have 2 years of experience.", 60), (" Extensive experience and a proven track record.", 50)],
)
def test_seniority_caps(make_job, extra, cap):
    job = make_job(**ELSEWHERE, title="Full-Stack Developer")
    job["description"] += extra
    assert rules.evaluate(job, answer(score=100))[0] == cap


def test_model_says_too_senior(make_job):
    assert rules.evaluate(make_job(**ELSEWHERE), answer(seniority_ok=False))[0] == 40


def test_low_cv_match_is_capped(make_job):
    job = make_job(
        **ELSEWHERE,
        title="Software Developer",
        description="You write Rust and Kotlin. Rust is our main language, Kotlin the second. We also use Git."
    )
    assert rules.evaluate(job, answer(score=95))[0] == 50


def test_junior_posting_that_names_one_known_technology(make_job):
    """Junior postings name few technologies. One that is yours is enough, one that is not yours is not."""
    text = "You join a friendly team that looks after you, and you learn to build software in {}. {} is all we use."
    assert rules.precheck(make_job(title="Junior Developer", description=text.format("Python", "Python"))) is None
    assert "low CV match" in rules.precheck(make_job(title="Junior Developer", description=text.format("Rust", "Rust")))


@pytest.mark.parametrize("text", ["", " Visa sponsorship available (recognised sponsor of the Dutch IND)."])
def test_no_description_cannot_score_high(make_job, text):
    job = make_job(description=text)
    assert rules.evaluate(job, answer(score=95))[0] == 50
    assert "no description" in rules.precheck(job)


def test_model_is_not_asked_about_the_location():
    assert "location_ok" not in rules.SCORE_SYS


def test_pass_bar_is_lower_when_a_visa_is_offered(make_job):
    bar = settings.CFG["search"]["min_score"]
    assert rules.pass_bar(make_job(), bar)
    assert not rules.pass_bar(make_job(), bar - 1)
    assert rules.pass_bar(make_job(visa_signal="offered"), bar - 10)
    assert not rules.pass_bar(make_job(visa_signal="offered"), bar - 11)


@pytest.mark.parametrize(
    "fields, reason",
    [
        (dict(visa_signal="blocked"), "work authorization"),
        (dict(description="We are looking for a Software Intern to build web apps with React."), "internship"),
        (dict(description="You hold an MSc or PhD in Biology and use Python, Django and React."), "science degree"),
        (dict(title="Senior Developer"), "too senior"),
    ],
)
def test_precheck_rejects_without_the_model(make_job, fields, reason):
    assert reason in rules.precheck(make_job(**fields))


def test_precheck_lets_a_good_job_through(make_job):
    assert rules.precheck(make_job()) is None


@pytest.mark.parametrize(
    "place, ok",
    [("Berlin, Germany", True), ("Dakar, Senegal", True), ("Remote", False), ("Nairobi, Kenya", False), ("Zürich", True), ("Wrocław", True)],
)
def test_location(place, ok):
    assert places.location_ok(place) is ok

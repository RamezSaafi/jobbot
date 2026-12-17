"""Safety rules: nothing is sent with the example files, and nothing is invented in CVs and letters."""

import re

import pytest

import cvcompose
import documents
import mailer
import settings


def test_tests_use_the_example_files_and_a_temporary_folder():
    assert settings.USING_EXAMPLE
    assert "jobbot-tests-" in str(settings.DB_PATH)


def test_example_profile_has_no_password_and_cannot_send(monkeypatch):
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "not-a-real-password")
    assert mailer.gmail_password() is None
    with pytest.raises(RuntimeError):
        mailer.smtp_send(None, "not-a-real-password")


def test_form_filling_never_touches_consent_or_sensitive_questions():
    never = re.compile(settings.ANSWERS["never_fill"], re.I)
    for question in ("I agree to the terms", "Privacy consent", "Ethnicity", "Do you have a disability?", "Veteran status", "Password"):
        assert never.search(question)


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_cv_text_only_uses_sentences_from_the_profile(make_job, lang):
    job = make_job()
    content, _ = documents.cv_for_posting(job, lang)
    picked = [cvcompose.EVIDENCE[k] for k in content["_comp"]["evidence"]]
    assert picked[0]["project"] != picked[1]["project"]
    summary = content["summary"].lower()
    assert all(e["summary"][lang].lower() in summary for e in picked)


def test_letter_states_the_visa_need_abroad_but_not_at_home():
    evidence = list(cvcompose.EVIDENCE)[:2]
    assert "work-permit sponsorship" in cvcompose.letter_paragraphs(evidence, [], "en", "Berlin, Germany", "plain")[1]
    assert "do not need a work permit" in cvcompose.letter_paragraphs(evidence, [], "en", "Dakar, Senegal", "local")[1]


def test_french_profile_matches_the_english_one():
    for job in settings.PROFILE["experience"]:
        translated = settings.PROFILE_FR["experience"][job["id"]]["bullets"]
        assert set(translated) == {b["id"] for b in job["bullets"]}

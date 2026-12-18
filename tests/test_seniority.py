"""seniority_check reads how much experience a posting really asks for."""

import pytest

import rules


@pytest.mark.parametrize(
    "title, text, expected",
    [
        # the title decides first
        ("Senior Python Developer", "", "too_senior"),
        ("Software Engineer III", "", "too_senior"),
        ("Mid-level Developer", "", "too_senior"),
        # years: the LOWER bound counts
        ("Web Developer", "You have 5+ years of professional experience.", "too_senior"),
        ("Web Developer", "You bring 3-5 years of experience with React.", "too_senior"),
        ("Web Developer", "At least three years of experience in web development.", "too_senior"),
        ("Web Developer", "You have 2+ years of experience.", "stretch"),
        ("Web Developer", "1-4 years of experience with Python.", "ok"),
        ("Web Developer", "Up to three years of experience.", "ok"),
        ("Développeur web", "Vous avez au moins 5 ans d'expérience.", "too_senior"),
        # numbers that are not an experience requirement
        ("Web Developer", "For over 20 years our company has built software.", "unstated"),
        ("Web Developer", "We plan to double the team within 3 years.", "unstated"),
        ("Web Developer", "We are a technology group with 35 years of experience in software.", "unstated"),  # the age of the company
        ("Web Developer", "At least 15 years of experience in software.", "too_senior"),
        ("Web Developer", "Professional experience: 15+ years of experience.", "too_senior"),
        ("Web Developer", "0.5 to 3 years of experience with Python.", "ok"),  # not "5 to 3"
        ("Web Developer", "You should not have more than three years of experience.", "ok"),
        # no number
        ("Junior Web Developer", "You like building things.", "ok"),
        ("Web Developer", "You like building things.", "unstated"),
        ("Web Developer", "Several years of experience with React.", "too_senior"),
        ("Web Developer", "Extensive experience with React, and a proven track record.", "senior_wording"),
        ("Junior Web Developer", "Extensive experience with React, and a proven track record.", "ok"),
    ],
)
def test_verdict(title, text, expected):
    assert rules.seniority_check(title, text)[0] == expected


def test_highest_requirement_wins():
    verdict, evidence = rules.seniority_check("Web Developer", "1 year of experience with Docker. You also need 4 years of experience with Python.")
    assert verdict == "too_senior"
    assert "4 years" in evidence

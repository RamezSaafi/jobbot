"""Title and language filters: the cheap checks that run before anything else."""

import pytest

import rules


@pytest.mark.parametrize(
    "title",
    [
        "Senior Backend Developer",
        "Software Engineering Intern",
        "Sales Engineer",
        "Lead Developer",
        "Solutions Architect",
        "Head of Engineering",
        "Data Engineers",
    ],
)
def test_excluded_titles(title):
    assert rules.title_excluded(title)


@pytest.mark.parametrize("title", ["Internal Tools Developer", "Salesforce Developer", "Software Architecture Developer", "Junior Web Developer"])
def test_only_whole_words_are_excluded(title):
    # 'intern' must not match 'Internal', 'sales' not 'Salesforce', 'architect' not 'Architecture'
    assert not rules.title_excluded(title)


def test_title_wanted_needs_a_wanted_word_and_no_agency():
    assert rules.title_wanted("Junior Python Developer", "Acme")
    assert not rules.title_wanted("Office Coordinator", "Acme")
    assert not rules.title_wanted("Junior Python Developer", "Best Staffing Ltd")


def test_passes_filters(make_job):
    assert rules.passes_filters(make_job())
    assert not rules.passes_filters(make_job(title="Senior Developer"))
    assert not rules.passes_filters(make_job(description="You build web apps. Fluent German is required."))
    assert rules.passes_filters(make_job(description="You build web apps. German is a plus."))


@pytest.mark.parametrize("title", ["Java Developer with German", "Java Engineer – German Speaking", "Web Developer (Dutch)"])
def test_language_asked_for_in_the_title(make_job, title):
    assert not rules.passes_filters(make_job(title=title))
    assert "language" in rules.precheck(make_job(title=title))


def test_title_with_a_language_you_speak(make_job):
    assert rules.passes_filters(make_job(title="Java Developer (French speaker)"))
    assert rules.passes_filters(make_job(title="Developer, German or English speaking"))


def test_posting_in_another_language(make_job):
    german = "Wir suchen einen Entwickler und bieten dir eine Stelle mit viel Freiheit. " * 8
    assert not rules.passes_filters(make_job(description=german))
    assert rules.passes_filters(make_job(description=german + " Unternehmenssprache ist Englisch."))


def test_graduate_filter(make_job):
    assert rules.passes_graduate_filters(make_job(title="Graduate Software Engineer"))
    assert not rules.passes_graduate_filters(make_job(title="Software Engineer"))  # no graduate or junior word
    assert not rules.passes_graduate_filters(make_job(title="Graduate Sales Engineer"))


@pytest.mark.parametrize(
    "text, expected",
    [
        ("We offer visa sponsorship and a relocation package.", "offered"),
        ("No experience needed. Visa sponsorship available.", "offered"),  # 'no' belongs to the sentence before
        ("No visa sponsorship is available.", "blocked"),
        ("Unfortunately, we cannot offer any visa sponsorship.", "blocked"),
        ("We do not currently offer U.S. visa sponsorship.", "blocked"),  # the dots in U.S. do not end the sentence
        ("Visa sponsorship is not available.", "blocked"),
        ("Visa sponsorship and relocation support are not available for this position.", "blocked"),
        ("Sponsorship not available now or in the future.", "blocked"),
        ("Visa sponsorship: no", "blocked"),
        ("Sponsorship for U.S. employment isn’t offered.", "blocked"),
        ("Applicants who need visa sponsorship will not be considered.", "blocked"),
        ("Visa sponsorship is available, but relocation is not offered.", "offered"),
        ("Visa sponsorship: no problem.", "offered"),
        ("Visa sponsorship details were not provided.", "offered"),
        ("Visa sponsorship is not guaranteed.", "offered"),
        ("We are unable to sponsor visas.", "blocked"),
        ("You must have the right to work in the UK.", "blocked"),
        ("Work from abroad for 90 days. For non-EU citizens, it's 21 days.", None),  # a benefit, not a rule
        ("Only EU citizens can apply.", "blocked"),
        ("We cannot consider non-EU applicants.", "blocked"),
        ("We build software for bakeries.", None),
    ],
)
def test_visa_signal(text, expected):
    assert rules.visa_signal(text) == expected


def test_find_email_only_returns_application_addresses():
    assert rules.find_email("Send your CV to jobs@acme.test today") == "jobs@acme.test"
    assert rules.find_email("Questions about data? Write to privacy@acme.test, then apply online") is None
    assert rules.find_email("Our office: hello@acme.test") is None

# jobbot

A job application assistant that runs on your own computer. It collects job postings, filters and scores them with a local language model, prepares a tailored CV and cover letter for the good ones, fills in application forms, and keeps track of replies.

**You stay in control: you read everything, you press Submit, and no email is sent without your approval.**

![Dashboard overview, with fictional data](docs/overview.png)

*Every name, company and email in the screenshots and example files is invented.*

## What it does

| Step | What happens |
|---|---|
| **Fetch** | Reads public job APIs and feeds: company career boards (Greenhouse, Lever, Ashby, Workable...), public employment services (EURES, Germany, France, Sweden, Finland) and job sites |
| **Score** | Simple rules throw out clear misfits first (seniority, language, visa, location). A local model scores the rest. Fixed limits then correct the model |
| **Prepare** | Builds a one-page PDF CV and a letter, in English or French. It picks the facts from your profile that fit the posting |
| **Apply** | Opens the form in your browser, fills in the standard answers, and stops. You check, tick the consent boxes and submit |
| **Follow** | Reads replies (read-only), says what each one asks of you, and lists who has not answered after two weeks |

| Queue | Generated CV |
|---|---|
| ![Jobs ready to apply](docs/queue.png) | ![CV of a fictional person](docs/cv.png) |

## Try it in two minutes

No account, API key or language model is needed. Python 3.12 is.

```
pip install -r requirements.txt
python demo.py
```

This fills a separate `data-demo/` folder with made-up jobs and opens the dashboard at http://127.0.0.1:8766. The real rules run on the made-up postings; only the model's scores are written by hand. PDFs are built if LaTeX is installed.

With Docker (LaTeX included):

```
docker build -t jobbot .
docker run --rm -p 127.0.0.1:8766:8766 jobbot python demo.py --no-browser --host 0.0.0.0
```

## How it works

```mermaid
flowchart LR
    A[Job APIs and feeds] --> B[Title and language filters]
    B --> DB[(SQLite)]
    DB --> C[Rules: seniority, visa, location]
    C --> D[Local model gives a score]
    D --> E[Fixed limits correct the score]
    E --> F[CV and letter as PDF]
    F --> G{You review}
    G -->|form| H[Fields filled in, you press Submit]
    G -->|email| I[Sent only after you say yes]
    J[Gmail, read-only] --> K[What each reply asks of you] --> DB
```

| File | Job |
|---|---|
| `jobbot.py` | The command line: one command per step, `run` does them in order |
| `settings.py` | Loads your config and profile, or the examples if you have none |
| `store.py` | The SQLite database |
| `fetchers.py` | One function per job source |
| `rules.py`, `places.py` | Filters, seniority, visa, location, and the limits on the model's score |
| `cvmatch.py` | How many of your skills a posting asks for |
| `scoring.py`, `llm.py` | Scoring with the local model (Ollama) |
| `duplicates.py` | Finds the same job posted twice |
| `cvcompose.py`, `documents.py`, `letterpdf.py` | Tailored CV and letter, built with LaTeX |
| `postings.py` | Removes jobs that are no longer open |
| `applyflow.py`, `prefill.py`, `drafts.py` | Fills in forms, and drafts answers to open questions for you to edit |
| `mailer.py`, `followup.py`, `spontaneous.py` | Emails, each one approved by you |
| `mailcheck.py`, `mailreader.py`, `mailactions.py` | Reads replies and turns them into a to-do list |
| `webapp.py`, `web/` | The dashboard: Python standard library and plain JavaScript |
| `discover*.py` | Finds more company career boards |

### Design choices

- **Rules before the model, and after it.** A posting that asks for five years of experience never reaches the model. A good score cannot lift a job over a fixed limit, for example on seniority.
- **The CV does not invent.** For a job posting, the CV is assembled from sentences you wrote in `profile.yaml`, and the model writes only the opening of the letter. Where the model writes more (answers to form questions, emails to companies without a posting), a second pass compares the text with your profile and flags what it cannot confirm.
- **Duplicates.** Two texts that are nearly identical are the same job, very different ones are not, and only the cases in between go to the model. If the model fails, both jobs are kept.
- **Local.** The model, the database and the dashboard run on your machine. The dashboard listens only on 127.0.0.1 and needs a token that changes at every start.

## Setup for real use

You need Python 3.12, [Ollama](https://ollama.com) with the model, and a LaTeX compiler (`tectonic` or `pdflatex`). Form filling and the daily schedule are made for Windows.

```
ollama pull qwen3:14b
pip install -r requirements.txt
```

1. Copy each example file and put in your own details: `config.example.yaml` to `config.yaml`, `profile.example.yaml` to `profile.yaml`, `answers.example.yaml` to `answers.yaml`. If you want French CVs, also `profile_fr.example.yaml` to `profile_fr.yaml`. Git ignores your versions.
2. Optional: `python jobbot.py gmail` connects Gmail with an App Password. Until you have your own files, the tool refuses to send anything.
3. Run it:

```
python jobbot.py run       # mail, fetch, check, score, prepare
python webapp.py           # the dashboard, http://127.0.0.1:8765
python jobbot.py apply     # the same apply step, in the terminal
```

Some sources need a free key in an environment variable and are skipped without one: `FT_CLIENT_ID` and `FT_CLIENT_SECRET` (France Travail), `JOOBLE_KEY`, `REED_KEY`, `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`.

`install_schedule.ps1` runs the search every day at 08:00 and 20:00 with the Windows Task Scheduler.

Everything the tool writes goes to `data/`, which Git ignores.

## Tests

```
pip install -r requirements-dev.txt
pytest
```

The tests cover title filters, seniority, visa wording, score limits, duplicate detection and the "nothing is sent" safeguards. The model is mocked, the network is blocked, and only the example files are used. GitHub Actions runs them on Linux and Windows.

## Limits

- The rules are word lists and patterns tuned for junior software jobs in Europe. Other fields need other lists.
- Only the Lever and Personio fetchers have automated tests. The others, form filling and mail reading do not: they depend on websites that change.
- Respect the terms of the sites you use, and keep volumes low.

## License

[MIT](LICENSE). This repository is a cleaned copy of a tool in daily use, with fictional data.

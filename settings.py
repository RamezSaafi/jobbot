"""Paths and personal settings, loaded once and shared by every module.

Personal files (never committed)      Fictional example used when yours is missing
  config.yaml    what to search         config.example.yaml
  profile.yaml   the CV facts           profile.example.yaml
  profile_fr.yaml  the same in French   profile_fr.example.yaml
  answers.yaml   answers for forms      answers.example.yaml

Everything jobbot writes (database, CVs, letters, logs) goes to ONE folder: data/, or the folder named in the JOBBOT_DATA environment variable.
JOBBOT_EXAMPLE=1 forces the example files (used by the tests and the demo).
"""

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("JOBBOT_DATA") or ROOT / "data").resolve()
DB_PATH = DATA / "jobs.db"
OUT = DATA / "out"
LOGS = DATA / "logs"
for folder in (DATA, OUT, LOGS):
    folder.mkdir(parents=True, exist_ok=True)

FORCE_EXAMPLE = os.environ.get("JOBBOT_EXAMPLE") == "1"


def personal_file(name):
    """Your own <name>.yaml when it exists, else the fictional example."""
    own = ROOT / f"{name}.yaml"
    return own if own.exists() and not FORCE_EXAMPLE else ROOT / f"{name}.example.yaml"


def load(name):
    return yaml.safe_load(personal_file(name).read_text(encoding="utf-8"))


# True while any main file is still the example: then no key or password is read, so nothing can be sent in the name of a fictional person.
USING_EXAMPLE = any(".example." in personal_file(n).name for n in ("config", "profile", "answers"))

CFG = load("config")
PROFILE = load("profile")
ANSWERS = load("answers")
# The French profile is optional, and the example one only makes sense next to the example profile.
_fr = personal_file("profile_fr")
PROFILE_FR = load("profile_fr") if (".example." in _fr.name) == (".example." in personal_file("profile").name) else None
CV_NAME = CFG.get("cv_basename") or PROFILE["name"].replace(" ", "_") + "_CV"  # every CV file is called <CV_NAME>.pdf
LETTER_NAME = CFG.get("cover_letter_basename") or PROFILE["name"].replace(" ", "_") + "_Cover_Letter"
HOME = PROFILE["home"]  # where the candidate lives: decides when relocation and a work permit matter
if PROFILE_FR:
    PROFILE["location_fr"] = PROFILE_FR["location"]

if os.environ.get("OLLAMA_URL"):  # e.g. http://host.docker.internal:11434 from inside a container
    CFG["llm"]["host"] = os.environ["OLLAMA_URL"]

KEY_NAMES = ("FT_CLIENT_ID", "FT_CLIENT_SECRET", "JOOBLE_KEY", "REED_KEY", "GMAIL_APP_PASSWORD", "ADZUNA_APP_ID", "ADZUNA_APP_KEY")


def load_user_env():
    """Windows: keys set with `setx` only reach NEW logins, so a scheduled task could miss them. Read them from the user settings (values are never printed)."""
    if USING_EXAMPLE:
        return
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            for name in KEY_NAMES:
                if not os.environ.get(name):
                    try:
                        os.environ[name] = winreg.QueryValueEx(key, name)[0]
                    except OSError:
                        pass
    except Exception:  # not Windows
        pass


load_user_env()

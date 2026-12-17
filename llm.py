"""The local model (Ollama). llm_json returns a parsed JSON answer, llm_text plain text."""

import json
import os
import shutil
import subprocess
import sys

import requests

from settings import CFG


def llm_json(system, user):
    c = CFG["llm"]
    r = requests.post(
        f"{c['host']}/api/chat",
        timeout=600,
        json={
            "model": c["model"],
            "stream": False,
            "format": "json",
            "think": False,
            "options": {"temperature": c["temperature"], "num_ctx": 12288},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        },
    )
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])


def llm_text(system, user):
    c = CFG["llm"]
    r = requests.post(
        f"{c['host']}/api/chat",
        timeout=600,
        json={
            "model": c["model"],
            "stream": False,
            "think": False,
            "options": {"temperature": 0.5, "num_ctx": 12288},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        },
    )
    r.raise_for_status()
    return r.json()["message"]["content"].strip()


def ensure_ollama():
    """Make sure the local model server is up (it normally autostarts at login; start it if not)."""
    import time

    exe = shutil.which("ollama") or os.path.join(
        os.environ.get("LOCALAPPDATA", ""), r"Programs\Ollama\ollama.exe"
    )  # a scheduled task may not have it on PATH
    for attempt in range(8):
        try:
            requests.get(f"{CFG['llm']['host']}/api/tags", timeout=5).raise_for_status()
            return
        except Exception:
            if attempt == 0:
                print("[run] Ollama not reachable, starting it...")
                try:
                    subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception as e:
                    print(f"[run] could not start {exe}: {e}")
            time.sleep(15)  # after waking from sleep the server can take a minute
    sys.exit("Ollama is not running and could not be started.")

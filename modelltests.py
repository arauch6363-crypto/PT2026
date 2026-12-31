"""Ergebnisse von Modelltests festhalten: erst als Datei in Drive (BASE/auswertung/modelltests), dann als Kommentar im
GitHub-Issue. Scheitert das Posten, wird der fertige Text zum Einfügen gedruckt und der Lauf endet normal.

    import modelltests
    modelltests.festhalten(BASE, "vorgriff_2026-12-20", text, issue=369, token=userdata.get("GH_Token"))

Das Repo ist öffentlich: Der Text darf keinen Drive-Pfad und nichts Persönliches enthalten. Das Token erscheint weder in
Ausgabe noch in Datei oder Fehlermeldung."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pandas as pd
import requests

REPO = "arauch6363-crypto/PT2026"
KOMMENTAR_URL = "https://api.github.com/repos/{repo}/issues/{issue}/comments"
WARTEN_S = 30


def ordner(base: Path) -> Path:
    """Ablage der Modelltests, getrennt von den Dateien des Live-Betriebs."""
    return Path(base) / "auswertung" / "modelltests"


def text_schreiben(pfad: Path, text: str) -> None:
    """Erst daneben schreiben, dann ersetzen: Ein Abbruch mitten im Schreiben lässt die alte Datei heil."""
    pfad.parent.mkdir(parents=True, exist_ok=True)
    neu = pfad.with_name(pfad.name + ".neu")
    neu.write_text(text, encoding="utf-8")
    neu.replace(pfad)


def code_stand() -> str:
    """Kurzer Commit des Codes, mit Hinweis auf nicht eingecheckte Änderungen."""
    def git(*a):
        return subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), *a], capture_output=True, text=True,
                              check=True).stdout.strip()
    try:
        return git("rev-parse", "--short=10", "HEAD") + (
            " (mit nicht eingecheckten Änderungen)" if git("status", "--porcelain", "--untracked-files=no") else "")
    except (OSError, subprocess.CalledProcessError):
        return "unbekannt"


def _posten(issue: int | None, token: str, text: str) -> str | None:
    """Kommentar ins Issue; Rückgabe: Grund, wenn es nicht geklappt hat. Von Ausnahmen wird nur die Art genannt, weil
    ihr Text die Kopfzeile mit dem Token enthalten kann."""
    if issue is None:
        return "kein Issue angegeben"
    if not token:
        return "kein Token angegeben"
    try:
        r = requests.post(KOMMENTAR_URL.format(repo=REPO, issue=int(issue)), json={"body": text}, timeout=WARTEN_S,
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    except (requests.RequestException, ValueError) as e:
        return f"GitHub nicht erreichbar ({type(e).__name__})"
    if r.status_code == 201:
        return None
    hinweis = {401: "Token ungültig oder abgelaufen", 403: "dem Token fehlt „Issues: Read and write“",
               404: "Issue nicht gefunden oder Token ohne Zugriff auf das Repo"}.get(r.status_code)
    return f"GitHub antwortet mit {r.status_code}" + (f": {hinweis}" if hinweis else "")


def festhalten(base: Path, name: str, text: str, *, issue: int | None, token: str | None, log=print) -> bool:
    """Text als <name>_<Zeitpunkt>.md ablegen und ins Issue posten. Rückgabe: True, wenn der Kommentar im Issue steht."""
    token = (token or "").strip()
    if token:
        text = text.replace(token, "***")
    datei = f"{name}_{pd.Timestamp.now():%Y%m%d-%H%M%S}.md"
    try:
        text_schreiben(ordner(base) / datei, text)
        log(f"Ergebnis abgelegt: auswertung/modelltests/{datei}")
    except OSError as e:
        log(f"Ergebnis nicht in Drive abgelegt ({type(e).__name__})")
    grund = _posten(issue, token, text)
    if grund is None:
        log(f"Ergebnis als Kommentar in Issue #{issue} gepostet.")
        return True
    log(f"Nicht gepostet – {grund}. Text zum Einfügen:\n\n{text}\n")
    return False

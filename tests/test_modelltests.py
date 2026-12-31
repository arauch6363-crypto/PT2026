"""modelltests.festhalten: Datei in Drive, dann Kommentar im Issue – mit nachgebautem GitHub."""
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import modelltests as mt  # noqa: E402

TOKEN = "github_pat_GEHEIM123"


class Antwort:
    def __init__(self, status):
        self.status_code, self.text = status, f"Fehler mit {TOKEN}"


@pytest.fixture
def github(monkeypatch):
    g = {"anfragen": [], "antwort": 201}

    def post(url, json, headers, timeout):
        g["anfragen"].append((url, json, headers))
        if isinstance(g["antwort"], Exception):
            raise g["antwort"]
        return Antwort(g["antwort"])
    monkeypatch.setattr(mt.requests, "post", post)
    return g


def festhalten(base, text="Ergebnis", issue=369, token=TOKEN):
    zeilen = []
    ok = mt.festhalten(base, "vorgriff", text, issue=issue, token=token, log=zeilen.append)
    dateien = [f.read_text(encoding="utf-8") for f in mt.ordner(base).glob("*")]
    return ok, "\n".join(zeilen), dateien


def test_datei_und_kommentar_im_richtigen_issue(tmp_path, github):
    ok, log, dateien = festhalten(tmp_path)
    (url, inhalt, kopf), = github["anfragen"]
    assert ok and url == "https://api.github.com/repos/arauch6363-crypto/PT2026/issues/369/comments"
    assert inhalt == {"body": "Ergebnis"} and kopf["Authorization"] == f"Bearer {TOKEN}"
    assert dateien == ["Ergebnis"] and "Issue #369" in log


@pytest.mark.parametrize("antwort, grund", [
    (403, "Issues: Read and write"), (401, "ungültig"), (404, "nicht gefunden"), (500, "500"),
    (requests.ConnectionError(f"Bearer {TOKEN}"), "nicht erreichbar"),
    (requests.exceptions.InvalidHeader(f"Bearer {TOKEN}"), "nicht erreichbar")])
def test_fehler_beim_posten(tmp_path, github, antwort, grund):
    github["antwort"] = antwort
    ok, log, dateien = festhalten(tmp_path)
    assert not ok and grund in log and "Ergebnis" in log and dateien == ["Ergebnis"] and TOKEN not in log


@pytest.mark.parametrize("k, grund", [({"token": None}, "kein Token"), ({"token": " \n"}, "kein Token"),
                                      ({"issue": None}, "kein Issue")])
def test_ohne_token_oder_issue(tmp_path, github, k, grund):
    ok, log, dateien = festhalten(tmp_path, **k)
    assert not ok and not github["anfragen"] and grund in log and "Ergebnis" in log and dateien == ["Ergebnis"]


def test_token_nirgends_sichtbar(tmp_path, github):
    for antwort in (201, 403):
        github["antwort"] = antwort
        _, log, dateien = festhalten(tmp_path, text=f"Text mit {TOKEN}", token=TOKEN + "\n")
        assert TOKEN not in log + "".join(dateien) + str([a[1] for a in github["anfragen"]])
    assert github["anfragen"][0][2]["Authorization"] == f"Bearer {TOKEN}"


def test_ablage_scheitert_kommentar_geht_trotzdem_raus(tmp_path, github, monkeypatch):
    def voll(*a):
        raise OSError(f"kein Platz in {tmp_path}")
    monkeypatch.setattr(mt, "text_schreiben", voll)
    ok, log, _ = festhalten(tmp_path)
    assert ok and len(github["anfragen"]) == 1 and "nicht in Drive" in log and str(tmp_path) not in log


def test_abbruch_beim_schreiben_laesst_die_alte_datei_heil(tmp_path, monkeypatch):
    f = tmp_path / "stand.json"
    mt.text_schreiben(f, "alt")

    def halb(self, text, **k):
        self.write_bytes(text.encode()[:2])
        raise OSError
    monkeypatch.setattr(Path, "write_text", halb)
    with pytest.raises(OSError):
        mt.text_schreiben(f, "neuer Text")
    assert f.read_bytes() == b"alt"

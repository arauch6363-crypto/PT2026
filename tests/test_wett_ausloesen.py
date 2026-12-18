"""Wett-Agent von der VM aus starten (wett_ausloesen.py): welche Durchgang-Dateien, Merker, Warten."""
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import wett_ausloesen as wa

TAG = date(2026, 12, 18)


def _ordner(tmp_path, *dg):
    rc = tmp_path / "racecards"
    rc.mkdir()
    (rc / "racecard_20261218_daten.json.gz").write_bytes(b"")
    for name in dg:
        (rc / name).write_text("{}", encoding="utf-8")
    return tmp_path


def _run(ausgaben):
    """Ersatz für subprocess.run: gibt je Aufruf die nächste Ausgabe zurück und merkt sich die Aufrufe."""
    aufrufe = []

    def run(cmd, **kw):
        aufrufe.append(cmd)
        return SimpleNamespace(stdout=ausgaben.pop(0), stderr="", returncode=0)
    run.aufrufe = aufrufe
    return run


def test_jede_datei_einmal_mit_karte_und_eigener_datei(tmp_path):
    base = _ordner(tmp_path, "durchgang_20261218_1517.json", "durchgang_20261218_1535.json",
                   "durchgang_20261217_2000.json")
    run = _run(['{"gestartet": true, "session_id": "s1", "tipps": 2}',
                '{\n "gestartet": false,\n "grund": "keine Tipps"\n}'])
    r = wa.ausloesen_alle(base, TAG, log=lambda *a: None, _run=run)
    assert [x["datei"] for x in r] == ["durchgang_20261218_1517.json", "durchgang_20261218_1535.json"]
    assert all(x["erledigt"] for x in r)
    assert run.aufrufe[0][-2].endswith("racecard_20261218_daten.json.gz")
    assert run.aufrufe[0][-1].endswith("durchgang_20261218_1517.json")
    assert wa.ausloesen_alle(base, TAG, log=lambda *a: None, _run=_run([])) == []     # beide erledigt


def test_fehler_wird_hoechstens_max_versuche_wiederholt(tmp_path):
    base = _ordner(tmp_path, "durchgang_20261218_1535.json")
    fehler = ('{"gestartet": false, "fehler": "Doppelprüfung nicht möglich: HTTP Error 403: Forbidden", '
              '"status": 403, "antwort": "network policy"}')
    meldungen = []
    for _ in range(wa.MAX_VERSUCHE):
        r = wa.ausloesen_alle(base, TAG, log=meldungen.append, _run=_run([fehler]))
        assert r and not r[0]["erledigt"]
    assert wa.ausloesen_alle(base, TAG, log=meldungen.append, _run=_run([])) == []
    assert any("network policy" in m for m in meldungen)
    m = json.loads((base / "racecards" / ".wett_ausgeloest_20261218.json").read_text(encoding="utf-8"))
    assert m["versuche"]["durchgang_20261218_1535.json"] == wa.MAX_VERSUCHE


def test_ohne_karte_kein_aufruf(tmp_path):
    rc = tmp_path / "racecards"
    rc.mkdir()
    (rc / "durchgang_20261218_1535.json").write_text("{}", encoding="utf-8")
    meldungen = []
    assert wa.ausloesen_alle(tmp_path, TAG, log=meldungen.append, _run=_run([])) == []
    assert "keine Kartendaten" in meldungen[0]


def test_ausgabe_lesen():
    assert wa.ausgabe_lesen('{"gestartet": true}') == {"gestartet": True}
    assert wa.ausgabe_lesen('Warnung\n{"gestartet": false, "fehler": "x"}\n') == {"gestartet": False, "fehler": "x"}
    assert wa.ausgabe_lesen("Traceback …") is None


def test_warten_bis_neue_datei_kommt(tmp_path):
    base = _ordner(tmp_path, "durchgang_20261218_1517.json")
    wa._merker_schreiben(wa._merker_pfad(base, TAG), {"erledigt": {"durchgang_20261218_1517.json": "x"},
                                                      "versuche": {}})
    seit = datetime(2026, 12, 18, 15, 30, tzinfo=wa.PARIS)
    uhr = {"t": seit}

    def schlafen(s):                                     # nach dem zweiten Blick legt der Durchgang seine Datei ab
        uhr["t"] += timedelta(seconds=s)
        if uhr["t"] >= seit + timedelta(minutes=1):
            (base / "racecards" / "durchgang_20261218_1535.json").write_text("{}", encoding="utf-8")

    run = _run(['{"gestartet": true, "session_id": "s2", "tipps": 1}'])
    assert wa.warten_und_ausloesen(base, TAG, seit, log=lambda *a: None, jetzt=lambda: uhr["t"],
                                   schlafen=schlafen, _run=run)
    assert [c[-1].rsplit("/", 1)[-1] for c in run.aufrufe] == ["durchgang_20261218_1535.json"]


def test_warten_endet_ohne_neue_datei(tmp_path):
    base = _ordner(tmp_path)
    seit = datetime(2026, 12, 18, 15, 30, tzinfo=wa.PARIS)
    uhr = {"t": seit}
    meldungen = []

    def schlafen(s):
        uhr["t"] += timedelta(seconds=s)

    assert not wa.warten_und_ausloesen(base, TAG, seit, log=meldungen.append, jetzt=lambda: uhr["t"],
                                       schlafen=schlafen, _run=_run([]))
    assert "keine neue Durchgang-Datei" in meldungen[-1]

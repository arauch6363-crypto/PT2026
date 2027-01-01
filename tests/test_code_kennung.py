"""Kennung der Merkmal-Berechnung und der Zwischenspeicher für Testläufe, der daran hängt (#368)."""
import json
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_kennung  # noqa: E402
import modelltests  # noqa: E402
import power_modell as pm  # noqa: E402
import vorgriff  # noqa: E402
import vorhersage_fall as vf  # noqa: E402

BIS = "2025-10-04"
STAND = code_kennung.kennung(vorgriff.MERKMAL_CODE)


@pytest.fixture
def code(tmp_path):
    """Kopie des Codes zum Ändern; Rückgabe: Kennung nach der Änderung."""
    for f in [*REPO.glob("*.py"), *REPO.glob("*.csv"), *REPO.glob("*.json"), *REPO.glob("*.html")]:
        shutil.copy(f, tmp_path / f.name)

    def aendern(datei, alt, neu):
        f = tmp_path / datei
        text = f.read_text(encoding="utf-8")
        assert text.count(alt) >= 1, f"{alt!r} steht nicht mehr in {datei}: Test anpassen"
        f.write_text(text.replace(alt, neu, 1), encoding="utf-8")
        return code_kennung.kennung(vorgriff.MERKMAL_CODE, tmp_path)
    return aendern


@pytest.mark.parametrize("datei, alt, neu", [
    ("power_modell.py", "LGB_RUNDEN = 3000", "LGB_RUNDEN = 2000"),                      # Training
    ("power_modell.py", "    seeds = ENSEMBLE_SEEDS if", "    seeds = 1 if"),
    ("power_modell.py", "def feld_relativ(", "def neue_gruppe():\n    pass\n\n\ndef feld_relativ("),
    ("vorgriff.py", "SCHWELLE = 0.002", "SCHWELLE = 0.003"),                             # Vergleich
    ("vorgriff.py", '"## Vorgriff in TR und ARR: ', '"## Ergebnis: '),                   # Ausgabe
    ("neuerungen.py", "Z_UNKLAR = -1.6", "Z_UNKLAR = -1.5"),
    ("historie_merkmale.py", "GRUPPEN: dict[str, Gruppe] = {", "GRUPPEN = {'neu': Gruppe(len), "),    # nach dem Speicher ergänzt
    ("kalman.py", "DECKEL = (5.0, ", "DECKEL = (4.0, "),
    ("koennen.py", "HALBWERTSZEIT = 365", "HALBWERTSZEIT = 300"),
    ("racecard.py", "def merkzettel_laden(", "def neu():\n    pass\n\n\ndef merkzettel_laden("),   # Karte
    ("merkzettel.json", "{", "{ ")])
def test_aenderung_ausserhalb_der_merkmale_zaehlt_nicht(code, datei, alt, neu):
    assert code(datei, alt, neu) == STAND


@pytest.mark.parametrize("datei, alt, neu", [
    ("power_modell.py", "FORM_HWZ = 90", "FORM_HWZ = 91"),
    ("power_modell.py", "MERKMAL_VERSION = 24", "MERKMAL_VERSION = 25"),
    ("power_modell.py", "def _going_w(a, b) -> float:", "def _going_w(a, b, c=1) -> float:"),
    ("timeform_ratings.py", "GA_SHRINK = ", "GA_SHRINK = 1 + "),                          # TR und Going Allowance
    ("rtr_arr.py", "BACKFILL_TOL = ", "BACKFILL_TOL = 1 + "),                              # ARR
    ("standardzeiten.py", "SHRINK_K = ", "SHRINK_K = 1 + "),                               # Standardzeiten
    ("einlauf.py", "def markt_lambda(", "def markt_lambda(  "),
    ("hypothesen_backtest.py", "def duell_merkmale(", "def duell_merkmale(  "),
    ("racecard.py", "DUELL_TAGE = ", "DUELL_TAGE = 1 + "),
    ("vorgriff.py", "def historie(", "def historie(  "),
    ("bahn_layout.csv", ",", ", ")])
def test_aenderung_an_den_merkmalen_zaehlt(code, datei, alt, neu):
    assert code(datei, alt, neu) != STAND


def test_unbekannte_wurzel():
    with pytest.raises(ValueError, match="gibtesnicht"):
        code_kennung.kennung(["power_modell.gibtesnicht"])


def test_lokale_variable_ist_keine_abhaengigkeit(tmp_path):
    (tmp_path / "a.py").write_text("import b as x\nK = 1\n@K\ndef f():\n    run = 2\n    def g():\n        return x.h(run)\n"
                                   "    return g\ndef run():\n    pass\n")
    (tmp_path / "b.py").write_text("L = []\nL.append(1)\ndef h(n):\n    return C\nclass C:\n    m = L\ndef fremd():\n    pass\n")
    assert set(code_kennung.abhaengig(["a.f"], tmp_path)) == {"a.f", "a.*", "a.K", "a.x", "b.*", "b.h", "b.C", "b.L"}


def test_alle_wirklich_gelaufenen_funktionen_sind_erfasst(tmp_path):
    """Gegenprobe zur Suche im Quelltext: mitschreiben, was beim Rechnen von Historie und Merkmalen läuft."""
    roh = vorgriff.rohdaten(vf.base_anlegen(tmp_path), pd.Timestamp(BIS))
    gelaufen = set()
    mon, nr = sys.monitoring, 4

    def start(c, _):
        p = Path(c.co_filename)
        if p.parent == REPO:
            gelaufen.add(f"{p.stem}.{c.co_qualname.split('.')[0]}")
        return mon.DISABLE                                  # jede Funktion nur einmal: kostet kaum Zeit
    mon.use_tool_id(nr, "test")
    try:
        mon.register_callback(nr, mon.events.PY_START, start)
        mon.set_events(nr, mon.events.PY_START)
        pm.merkmale(vorgriff.historie(roh), log=lambda *a, **k: None)
    finally:
        mon.set_events(nr, 0)
        mon.free_tool_id(nr)
    gelaufen = {g for g in gelaufen if "<" not in g}
    assert {"power_modell.merkmale", "timeform_ratings.berechnen", "hypothesen_backtest.duell_merkmale"} <= gelaufen
    assert gelaufen <= set(code_kennung.abhaengig(vorgriff.MERKMAL_CODE))


# ---- Zwischenspeicher -----------------------------------------------------------------------------------------------
@pytest.fixture
def laden(tmp_path, monkeypatch):
    """merkmale_laden mit nachgebautem Bau; Rückgabe: (neu gebaut?, Ausgabe)."""
    gebaut = []

    def holen(base, hist, out, X, neu, log):
        gebaut.append(neu)
        out.mkdir(parents=True, exist_ok=True)
        return None, None, None
    monkeypatch.setattr(pm, "_merkmale_holen", holen)

    def rechnen(daten="d", stand=None):
        if stand is not None:
            modelltests.text_schreiben(rechnen.datei, json.dumps(stand) if isinstance(stand, dict) else stand)
        zeilen = []
        vorgriff.merkmale_laden(tmp_path, None, BIS, daten, zeilen.append)
        return gebaut[-1], "\n".join(zeilen)
    rechnen.datei = modelltests.ordner(tmp_path) / f"merkmale_{BIS}" / "stand.json"
    return rechnen


def test_speicher_haengt_an_rohdaten_und_merkmal_code(laden, monkeypatch):
    neu, log = laden()
    assert neu and "noch kein fertiger da" in log
    assert laden() == (False, "")
    monkeypatch.setattr(vorgriff, "_code_kennung", lambda: "Training geändert")
    assert laden() == (False, "")
    neu, log = laden(daten="anders")
    assert neu and "Rohdaten geändert" in log and "Berechnung" not in log
    assert laden(daten="anders") == (False, "")
    monkeypatch.setattr(code_kennung, "kennung", lambda *a: "anders")
    neu, log = laden(daten="anders")
    assert neu and "Berechnung der Merkmale geändert" in log and "Rohdaten" not in log


def test_speicher_aus_369_wird_uebernommen(laden, monkeypatch):
    alt = next(iter(vorgriff.MERKMALE_VOR_368))
    monkeypatch.setattr(code_kennung, "kennung", lambda *a: vorgriff.MERKMALE_VOR_368[alt])
    assert laden(stand={"code": alt, "daten": "d"}) == (False, "")
    assert json.loads(laden.datei.read_text()) == {"merkmale": vorgriff.MERKMALE_VOR_368[alt], "daten": "d"}
    neu, log = laden(stand={"code": alt, "daten": "andere"})
    assert neu and "Rohdaten geändert" in log
    neu, log = laden(stand={"code": "unbekannt", "daten": "d"})
    assert neu and "Berechnung der Merkmale geändert" in log
    monkeypatch.setattr(code_kennung, "kennung", lambda *a: "inzwischen geändert")
    assert laden(stand={"code": alt, "daten": "d"})[0]


@pytest.mark.parametrize("stand", ["halb", "[]", "{}"])
def test_unlesbarer_stand_baut_neu(laden, stand):
    neu, log = laden(stand=stand)
    assert neu and "nicht lesbar" in log


def test_abgebrochener_bau_gilt_nicht(laden, monkeypatch):
    laden()
    with monkeypatch.context() as mp, pytest.raises(KeyboardInterrupt):
        mp.setattr(pm, "_merkmale_holen", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
        laden(daten="neu")
    assert laden()[0]

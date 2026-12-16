import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import monatstraining as mt
import pmu

UHR = {}

class FakePM:
    """Ersatz für power_modell: schreibt neue Modelldateien, merkt sich die Aufrufe, kann in einem Schritt scheitern."""
    MODELL_ORDNER = "modelle"

    def __init__(self, base: Path, scheitern: str | None = None):
        self.ordner, self.scheitern, self.aufrufe = Path(base) / "modelle", scheitern, []

    def trainieren(self, base, **kw):
        self.aufrufe.append(("power", kw))
        (self.ordner / "power_modell.txt").write_text("neu")
        (self.ordner / "power_modell.json").write_text(json.dumps({"art": "vorn", "starter": 1000, "zweit": {"x": 1}}))
        (self.ordner / "power_cat.cbm").write_text("neu")             # gab es vorher nicht
        if self.scheitern == "power":
            raise MemoryError("voll")

    def trainieren_wert(self, base, **kw):
        self.aufrufe.append(("wert", kw))
        if self.scheitern == "wert":
            raise RuntimeError("kaputt")
        (self.ordner / "power_wert.json").write_text(json.dumps({"ziel": "kombi", "fair_kappa": 0.5}))


class FakeEinlauf:
    def __init__(self, pm):
        self.pm = pm

    def aus_historie(self, base, hist, **kw):
        self.pm.aufrufe.append(("einlauf", hist))
        (self.pm.ordner / "einlauf_lambda.json").write_text("{}")


@pytest.fixture
def base(tmp_path, monkeypatch):
    o = tmp_path / "modelle"
    o.mkdir()
    (o / "power_modell.txt").write_text("alt")
    (o / "power_modell.json").write_text(json.dumps({"art": "regression", "segmente": None, "tracking": None,
                                                     "bericht": {"segmente": {"spalte": "racetype"}}}))
    (o / "power_wert.json").write_text(json.dumps({"ziel": "kombi", "tracking": {"datei": "x"},
                                                   "segmente": {"spalte": "age_group", "modelle": {}}}))
    (o / "einlauf_lambda.json").write_text("alt")
    (o / "merkmale.parquet").write_text("gross")
    UHR["t"] = datetime(2027, 1, 1, 0, 30, tzinfo=pmu.PARIS)
    monkeypatch.setattr(mt, "jetzt", lambda: UHR["t"])
    return tmp_path


def _lauf(base, scheitern=None, **kw):
    pm = FakePM(base, scheitern)
    rc = mt.trainieren(base, _pm=pm, _einlauf=FakeEinlauf(pm), _laden=lambda b: "HIST", log=lambda *a: None, **kw)
    return rc, pm


def test_einstellungen_aus_den_meta_dateien(base):
    e = mt.einstellungen(base / "modelle")
    assert e == {"power": {"segmente": "racetype", "tracking": False},
                 "wert": {"segmente": "age_group", "tracking": True, "ziel_art": "kombi"}}


def test_erfolg_reihenfolge_einstellungen_stand_und_sicherung(base):
    rc, pm = _lauf(base)
    assert rc == 0
    assert [a[0] for a in pm.aufrufe] == ["power", "wert", "einlauf"]
    assert pm.aufrufe[0][1]["neu"] is True and pm.aufrufe[0][1]["hist"] == "HIST"
    assert pm.aufrufe[0][1]["segmente"] == "racetype" and pm.aufrufe[1][1]["ziel_art"] == "kombi"
    assert pm.aufrufe[2][1] == "HIST"
    s = mt.stand_lesen(base / "modelle")
    assert s["ok"] and s["monat"] == "2027-01"
    sich = base / "modelle" / "archiv" / s["sicherung"]
    assert (sich / "power_modell.txt").read_text() == "alt" and not (sich / "merkmale.parquet").exists()
    assert "κ 0.50" in mt.kurz(base / "modelle")


def test_nicht_faellig_wenn_schon_gelaufen(base):
    _lauf(base)
    rc, pm = _lauf(base)
    assert rc == 0 and pm.aufrufe == []
    rc, pm = _lauf(base, erzwingen=True)
    assert rc == 0 and len(pm.aufrufe) == 3


def test_fehler_spielt_alten_stand_zurueck(base):
    rc, _ = _lauf(base, scheitern="wert")
    o = base / "modelle"
    assert rc == 1
    assert (o / "power_modell.txt").read_text() == "alt" and not (o / "power_cat.cbm").exists()
    assert (o / "einlauf_lambda.json").read_text() == "alt"
    s = mt.stand_lesen(o)
    assert not s["ok"] and s["fehler"].startswith("Value-Modell: RuntimeError")
    assert mt.faellig(o, "2027-01")                                    # nächster Versuch läuft wieder


def test_hart_abgebrochener_lauf_wird_aufgeraeumt(base):
    o = base / "modelle"
    sich = mt.sichern(o, "2027-01-01_0030")
    (o / "power_modell.txt").write_text("halb")
    (o / "power_cat.cbm").write_text("halb")
    (o / mt.STAND_DATEI).write_text(json.dumps({"monat": "2027-01", "ok": False, "sicherung": sich.name}))
    assert mt.aufraeumen(o, log=lambda *a: None)
    assert (o / "power_modell.txt").read_text() == "alt" and not (o / "power_cat.cbm").exists()
    assert "abgebrochen" in mt.stand_lesen(o)["fehler"]
    assert not mt.aufraeumen(o, log=lambda *a: None)                    # nur einmal


def test_nur_die_letzten_sicherungen_bleiben(base):
    for i in range(5):
        UHR["t"] += timedelta(days=31)
        _lauf(base, erzwingen=True)
    assert len(list((base / "modelle" / "archiv").iterdir())) == mt.ARCHIV_BEHALTEN

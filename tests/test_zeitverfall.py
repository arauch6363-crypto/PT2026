"""Zeitverfall der Trainingszeilen (#371): Gewichte beim Lernen, Wahl der Halbwertszeit vor dem Testlauf."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import modelltests  # noqa: E402
import neuerungen  # noqa: E402
import power_modell as pm  # noqa: E402
import vorgriff  # noqa: E402
from test_modelltests import TOKEN, github  # noqa: E402,F401
from test_neuerungen import tafel  # noqa: E402
from test_power_neu import X, hist  # noqa: E402,F401
from test_vorgriff import BIS, KLEIN, STILL, abdruck, anlegen, schnell  # noqa: E402,F401

HWZ = 20


# ---- Gewichte ---------------------------------------------------------------------------------------------------------
def test_gewicht_nach_der_formel():
    tage = pd.Series(pd.to_datetime(["2026-01-01", "2026-01-11", "2026-01-21", "2026-01-21"]))
    assert pm.zeitgewicht(tage, 10).tolist() == [.25, .5, 1, 1]
    assert pm.zeitgewicht(tage, None) is None


@pytest.mark.parametrize("falsch", [{"halbwertszeit": 0}, {"halbwertszeit": -5}, {"halbwertszeit": 365, "segmente": "racetype"}])
def test_halbwertszeit_pruefung(falsch):
    with pytest.raises(ValueError, match="halbwertszeit"):
        pm.trainieren(**falsch, log=STILL)


@pytest.fixture
def lernlaeufe(monkeypatch):
    """Mitschrift jedes LightGBM-Laufs: Parameter und Datensätze."""
    import lightgbm as lgb
    echt, aufrufe = lgb.train, []

    def train(params, d, **k):
        aufrufe.append((params, d, k.get("valid_sets") or []))
        return echt(params, d, **k)
    monkeypatch.setattr(lgb, "train", train)
    return aufrufe


def lernen(hist, X, ordner=None, **k):                                                     # noqa: F811
    return pm.trainieren(hist=hist, X=X, out=ordner, runden=15, art="regression", catboost=False, seeds=1, aufwaermen=5,
                         sieg_varianten=[("top3", 31)], speichern=ordner is not None,
                         log=STILL, **{"params": {"deterministic": True, "force_col_wise": True}, **k})


class _Daten:
    def __init__(self, stufe):
        self.get_label = lambda: stufe


def test_beide_ziele_und_schluss_training_gewichtet(hist, X, tmp_path, monkeypatch, lernlaeufe):       # noqa: F811
    monkeypatch.setattr(pm, "MISCH3_LR", -1e9)
    b = lernen(hist, X, tmp_path / "mit", halbwertszeit=HWZ)
    assert len(lernlaeufe) == 4                                # Regression und „top3“, je Lern-Abschnitt und Schluss
    zeilen = hist.loc[X.index].assign(y=pm.ziel(hist)).dropna(subset=["y"])
    von, bis = b["aufteilung"]["lernen"].split(" – ")
    zeilen = zeilen[zeilen["date"] >= von].sort_values(["date", "race_id"], kind="stable")
    for (params, d, valid), ende in zip(lernlaeufe, [bis, bis, None, None]):
        z = zeilen if ende is None else zeilen[zeilen["date"] <= ende]
        soll = .5 ** ((z["date"].max() - z["date"]).dt.days.to_numpy() / HWZ)
        assert d.num_data() == len(z) and soll.min() < .5 and soll.max() == 1
        assert all(v.get_weight() is None for v in valid)      # Validierung ungewichtet
        if callable(params["objective"]):
            pred, stufe = np.random.default_rng(0).normal(size=len(z)), pm.einlauf_stufe(z["y"], z["race_id"].to_numpy())
            roh, mit = pm.einlauf_ziel(z["race_id"])(pred, _Daten(stufe)), params["objective"](pred, _Daten(stufe))
            assert all(np.allclose(m, r * soll, rtol=1e-12) for m, r in zip(mit, roh)) and np.any(roh[0] != 0)
        else:
            assert np.allclose(d.get_weight(), soll, rtol=1e-6)
    assert [callable(p["objective"]) for p, *_ in lernlaeufe] == [False, True, False, True]
    assert json.loads((tmp_path / "mit" / pm.META_DATEI).read_text(encoding="utf-8"))["halbwertszeit"] == HWZ


def test_wirkt_auf_beide_modelle_und_ohne_bleibt_gleich(hist, X, tmp_path, monkeypatch, lernlaeufe):   # noqa: F811
    monkeypatch.setattr(pm, "MISCH3_LR", -1e9)
    for name, k in {"alt": {}, "ohne": {"halbwertszeit": None}, "mit": {"halbwertszeit": HWZ}}.items():
        lernen(hist, X, tmp_path / name, **k)
    for datei in (pm.MODELL_DATEI, pm.ZWEIT_DATEI):
        alt, ohne, mit = ((tmp_path / n / datei).read_text() for n in ("alt", "ohne", "mit"))
        assert alt == ohne != mit
    assert all(d.get_weight() is None for _, d, _ in lernlaeufe[:8])
    assert json.loads((tmp_path / "ohne" / pm.META_DATEI).read_text(encoding="utf-8"))["halbwertszeit"] is None


@pytest.mark.parametrize("mischung", [True, False])
def test_testwerte_erst_auf_abruf(hist, X, monkeypatch, mischung):                                     # noqa: F811
    monkeypatch.setattr(pm, "MISCH3_LR", -1e9 if mischung else 1e9)
    sofort, spaeter = {}, {}
    a = lernen(hist, X, behalten=sofort, halbwertszeit=HWZ)
    b = lernen(hist, X, behalten=spaeter, halbwertszeit=HWZ, test_spaeter=True)
    assert set(b) == {"aufteilung", "test_ab", "validierung"} and set(spaeter["siegchance"]) == {"valid"}
    assert all(a[k] == b[k] for k in b) and bool(sofort["mix"]) == mischung
    pd.testing.assert_frame_equal(spaeter["siegchance"]["valid"], sofort["siegchance"]["valid"], check_exact=True)
    pd.testing.assert_frame_equal(spaeter["test_rechnen"](), sofort["siegchance"]["test"], check_exact=True)


def test_testwerte_auf_abruf_nur_ohne_speichern(hist, X, tmp_path):                                    # noqa: F811
    with pytest.raises(ValueError, match="test_spaeter"):
        lernen(hist, X, tmp_path, behalten={}, test_spaeter=True)


# ---- Wahl: nachgebaute Modelle ------------------------------------------------------------------------------------------
@pytest.fixture
def nachbau(monkeypatch, tmp_path, github):                                                            # noqa: F811
    """Modelle nachgebaut: Siegchance des Siegers auf der Validierung je Halbwertszeit vorgeben, Ablauf mitschreiben."""
    n = {"valid": {None: .5, 365: .55, 730: .6}, "ablauf": [], "aufrufe": [], "log": []}
    monkeypatch.setattr(vorgriff, "rohdaten", lambda base, ende: {})
    monkeypatch.setattr(vorgriff, "historie", lambda roh: pd.DataFrame({"a": [1]}))
    monkeypatch.setattr(vorgriff, "daten_kennung", lambda roh: "d")
    monkeypatch.setattr(vorgriff, "merkmale_laden", lambda *a: None)

    def trainieren(*, behalten, log, hist, X, test_spaeter=False, **k):                                # noqa: F811
        h = k.get("halbwertszeit")
        assert test_spaeter                                    # sonst stünden Testwerte vor der Wahl fest
        n["aufrufe"].append(k)

        def testen():
            n["ablauf"].append(f"test {h}")
            return tafel(np.random.default_rng(0).uniform(.4, .7, 200) + (.01 if h else 0))
        behalten.update({"siegchance": {"valid": tafel(np.full(50, n["valid"][h]))}, "mix": {"power": .3, "sieg": .7},
                         "spalten": ["a"], "test_rechnen": testen})
        return {"aufteilung": {"lernen": "L", "validieren": "V", "testen": "T"}}
    monkeypatch.setattr(pm, "trainieren", trainieren)
    echt = modelltests.festhalten

    def festhalten(base, name, text, **k):
        n["ablauf"].append(name)
        return echt(base, name, text, **k)
    monkeypatch.setattr(modelltests, "festhalten", festhalten)
    n["testen"] = lambda **k: pm.neuerungen_testen(tmp_path, neuerung="Zeitverfall", bis=BIS, **{
        "issue": 371, "token": TOKEN, "log": lambda *a: n["log"].append(" ".join(map(str, a))), **k})
    return n


def test_wahl_steht_vor_dem_testlauf(nachbau, github):                                                 # noqa: F811
    erg = nachbau["testen"]()
    assert nachbau["ablauf"] == [f"neuerung_Zeitverfall_wahl_{BIS}", "test None", "test 730", f"neuerung_Zeitverfall_{BIS}"]
    wahl, ergebnis = (a[1]["body"] for a in github["anfragen"])
    assert erg["wahl"]["halbwertszeit"] == 730 and erg["wahl"]["kommentar"] == wahl and erg["kommentar"] == ergebnis
    for teil in ("Halbwertszeit 730 Tage", "| ohne | 0,69315 |  |", "| 365 Tage | 0,59784 |  |", "| 730 Tage | 0,51083 | gewählt |",
                 f"(`bis`): {BIS}", "seeds = 5"):
        assert teil in wahl, teil
    assert erg["urteil"] in ergebnis and "halbwertszeit = 730" in ergebnis and f"(`bis`): {BIS}" in ergebnis
    assert "Zusatznutzen" in ergebnis and erg["abschnitt"] == "test" and erg["vergleich"]["rennen"] == 200


def test_drei_laeufe_unterscheiden_sich_nur_in_der_halbwertszeit(nachbau):
    nachbau["testen"]()
    a = nachbau["aufrufe"]
    assert [x.pop("halbwertszeit", None) for x in a] == [None, 365, 730] and a[0] == a[1] == a[2] and a[0]["seeds"] == 5


@pytest.mark.parametrize("valid", [{None: .7, 365: .5, 730: .6}, {None: .6, 365: .6, 730: .6}])
def test_ohne_gewinnt_auch_bei_gleichstand(nachbau, github, valid):                                    # noqa: F811
    nachbau["valid"] = valid
    erg = nachbau["testen"]()
    assert nachbau["ablauf"] == [f"neuerung_Zeitverfall_wahl_{BIS}"] and len(github["anfragen"]) == 1      # kein Testlauf
    assert erg["wahl"]["halbwertszeit"] is None and erg["vergleich"] is None and erg["urteil"] is None
    assert "Der Testlauf entfällt" in erg["kommentar"] and "erledigt" in erg["kommentar"] and "Code wird entfernt" in erg["kommentar"]


def test_posten_scheitert_lauf_geht_weiter(nachbau, github):                                           # noqa: F811
    github["antwort"] = 403
    erg = nachbau["testen"]()
    log = "\n".join(nachbau["log"])
    assert erg["wahl"]["kommentar"] in log and erg["kommentar"] in log and erg["urteil"] and not erg["wahl"]["gepostet"]


@pytest.mark.parametrize("valid", [{None: .5, 365: .6, 730: .5}, {None: .7, 365: .6, 730: .5}])
def test_probelauf_ohne_testwerte(nachbau, valid):
    nachbau["valid"] = valid
    erg = nachbau["testen"](seeds=1)
    assert not any(a.startswith("test") for a in nachbau["ablauf"]) and erg["abschnitt"] == "validierung"
    assert erg["probelauf"] and erg["urteil"] is None and "Auch die Wahl zählt nicht" in erg["wahl"]["kommentar"]
    assert "erledigt" not in erg["kommentar"] and all(a.startswith("probelauf_") for a in nachbau["ablauf"])


def test_halbwertszeit_nicht_von_hand(nachbau):
    with pytest.raises(ValueError, match="gewählt"):
        nachbau["testen"](einstellungen={"halbwertszeit": 100})


# ---- Mit Training -------------------------------------------------------------------------------------------------------
def test_wahl_haengt_nur_von_der_validierung_ab(tmp_path, monkeypatch, github):                        # noqa: F811
    """Vertauschte Ergebnisse im Test-Abschnitt ändern das Ergebnis des Testlaufs, aber nicht die Wahl."""
    base = anlegen(tmp_path)
    vorher = abdruck(base)
    monkeypatch.setitem(neuerungen.NEUERUNGEN, "Zeitverfall", neuerungen.Neuerung(halbwertszeiten=(5, 20)))
    monkeypatch.setattr(vorgriff, "BEZUG", {**vorgriff.BEZUG, **KLEIN})
    echt, gewaehlt = neuerungen.halbwertszeit_waehlen, []

    def waehlen(valid):                                        # echte Wahl merken, dann 20 Tage, damit der Testlauf stattfindet
        wahl, logloss = echt(valid)
        gewaehlt.append(wahl)
        return 20, logloss
    monkeypatch.setattr(neuerungen, "halbwertszeit_waehlen", waehlen)
    testen = lambda: pm.neuerungen_testen(base, neuerung="Zeitverfall", bis=BIS, seeds=2, issue=371, token=TOKEN, log=STILL)
    a = testen()
    ab = a["kommentar"].split("- Testen: ")[1][:10]
    historie = vorgriff.historie

    def anders(roh):
        h = historie(roh)
        t = h["date"] >= ab
        for c in ("won", "placed", "finish_pos", "rel_place", "odds_final"):
            h.loc[t, c] = h[t].groupby("race_id")[c].transform(lambda s: s.to_numpy()[::-1])
        return h
    monkeypatch.setattr(vorgriff, "historie", anders)
    b = testen()
    assert a["wahl"]["logloss_valid"] == b["wahl"]["logloss_valid"] and len(set(a["wahl"]["logloss_valid"].values())) == 3
    assert gewaehlt[0] == gewaehlt[1]
    assert a["vergleich"] != b["vergleich"] and a["vergleich"]["rennen"] > 20 and a["urteil"]
    assert set(a["vergleich"]["teile"]) == {"regression", "sieg"} and len(github["anfragen"]) == 4
    assert abdruck(base) == vorher                             # Live-Betrieb unberührt

"""Vorhersage-Test für den Live-Betrieb: Ein gespeichertes Modell liefert nach jeder Code-Änderung dieselben Vorhersagen.

Schlägt er fehl, ändert die Code-Änderung die Karte. Dann die Änderung berichtigen, NICHT die Vergleichsdaten neu
erzeugen (vergleichsdaten_vorhersage/HINWEIS.md)."""
import copy
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import power_modell as pm  # noqa: E402
import racecard as rc  # noqa: E402
import rtr_arr  # noqa: E402
import timeform_ratings  # noqa: E402
import vorhersage_fall as vf  # noqa: E402


def lightgbm_noetig():
    """Ohne LightGBM baut die Karte still ohne Modell – der Test muss dann fehlschlagen, nicht übersprungen werden."""
    try:
        import lightgbm  # noqa: F401
    except ImportError:
        pytest.fail("LightGBM fehlt – ohne LightGBM ist nicht geprüft, ob die Vorhersagen der Karte gleich bleiben. "
                    "Bitte installieren: pip install lightgbm", pytrace=False)


@pytest.fixture
def base(tmp_path):
    lightgbm_noetig()
    return vf.base_anlegen(tmp_path)


@pytest.fixture
def modell(base):
    return pm.laden(base)


def test_vorhersagen_unveraendert(base, monkeypatch):
    unterschiede = vf.abweichungen(vf.erwartet(), vf.karte_rechnen(base, monkeypatch))
    assert not unterschiede, (f"{len(unterschiede)} Abweichungen – die Karte zeigt mit demselben Modell andere Werte:\n"
                              + "\n".join(unterschiede[:15]))


def test_fehler_der_vorhersage_wird_gemeldet(base, monkeypatch):
    def kaputt(*a, **k):
        raise ValueError("Merkmale kaputt")
    monkeypatch.setattr(pm, "merkmale", kaputt)            # die Karte selbst liefe ohne Modell weiter
    with pytest.raises(ValueError, match="Merkmale kaputt"):
        vf.karte_rechnen(base, monkeypatch)


def test_aenderung_an_tr_faellt_auf(base, monkeypatch):
    echt = timeform_ratings.berechnen
    monkeypatch.setattr(timeform_ratings, "berechnen", lambda *a, **k: echt(*a, **k).assign(tr=lambda h: h["tr"] + 0.5))
    assert vf.abweichungen(vf.erwartet(), vf.karte_rechnen(base, monkeypatch))


def test_aenderung_an_arr_faellt_auf(base, monkeypatch):
    echt = rtr_arr.arr
    monkeypatch.setattr(rtr_arr, "arr", lambda *a, **k: echt(*a, **k) + 0.2)
    assert vf.abweichungen(vf.erwartet(), vf.karte_rechnen(base, monkeypatch))


def test_vergleich_toleranz_und_fehlende_werte():
    soll = vf.erwartet()
    k = next(iter(soll))

    def mit(feld, wert):
        ist = copy.deepcopy(soll)
        ist[k][feld] = wert
        return vf.abweichungen(soll, ist)
    assert not vf.abweichungen(soll, copy.deepcopy(soll))
    for feld in vf.ZAHLEN:
        assert not mit(feld, soll[k][feld] + 5e-10)
        assert len(mit(feld, soll[k][feld] + 2e-9)) == 1
        assert len(mit(feld, None)) == len(mit(feld, float("nan"))) == 1
    for feld in vf.TREIBER:
        (name, wert), *rest = soll[k][feld]
        assert not mit(feld, [[name, wert + 5e-10], *rest])
        assert len(mit(feld, [[name, wert + 2e-9], *rest])) == 1
        assert len(mit(feld, [["anderer Name", wert], *rest])) == 1
        assert len(mit(feld, rest)) == 1
    assert len(vf.abweichungen(soll, {a: b for a, b in soll.items() if a != k})) == 1
    leer = {**soll, k: {**soll[k], "value_faktor": None}}
    assert not vf.abweichungen(leer, copy.deepcopy(leer)) and len(vf.abweichungen(leer, soll)) == 1


def test_modell_wie_live(modell):
    meta, zweit = modell["meta"], modell["zweit"]
    assert meta["art"] == "regression" and zweit["variante"].startswith("top3 ")
    assert meta["power_mix"]["power"] > 0 and meta["power_mix"]["sieg"] > 0
    assert len(modell["booster"].laeufe) > 1 and len(zweit["booster"].laeufe) > 1
    assert modell["wert"]["meta"]["fair_kappa"] > 0       # Value geht in die Siegchance ein
    assert meta["cat"] is None and "cat" not in modell
    for name, b, spalten in (("Regression", modell["booster"], meta["spalten"]),
                             ("top3", zweit["booster"], meta["spalten"]),
                             ("Value", modell["wert"]["booster"], modell["wert"]["meta"]["spalten"])):
        genutzt = {c for c, n in zip(spalten, b.feature_importance("split")) if n > 0}
        for rating in ("tr", "arr"):                      # aus dem letzten Lauf und relativ zum heutigen Feld
            assert {f"f1_{rating}", f"{rating}_dz"} <= genutzt, f"{rating} fehlt in den Bäumen ({name})"


def test_rennen_decken_die_faelle_ab():
    roh = {n: pd.read_parquet(vf.ORDNER / "rohtabellen" / f"{n}.parquet")
           for n in ("pmu_races", "pmu_runners", "tracking_runners")}
    heute = pd.read_parquet(vf.ORDNER / "heute" / "runners.parquet")
    frueher = roh["pmu_runners"]
    assert {rtr_arr.boden_gruppe(g) for g in roh["pmu_races"]["going"]} == set(rtr_arr.BODEN_GRUPPEN)
    debuet = ~heute["horse"].isin(frueher["horse"])
    assert debuet.sum() >= 4 and heute.loc[~debuet, "rating"].isna().any() and heute["rating"].notna().any()
    assert frueher["rating"].isna().any()
    mit = heute["horse"].isin(roh["tracking_runners"]["horse"])
    assert mit.any() and (~mit & ~debuet).any()
    gelaufen = heute[heute["status"] == "PARTANT"]
    assert set(vf.erwartet()) == {f"{r}|{n}" for r, n in zip(gelaufen["race_id"], gelaufen["saddle_no"])}


def test_kein_merkmal_fehlt_nur_auf_der_karte(base, monkeypatch):
    """Ein Merkmal, das im Training gefüllt ist, darf nicht bei allen heutigen Startern leer sein (#373)."""
    import regel_backtest
    h = regel_backtest.laden(base)
    training = pm.merkmale(h, ziel_maske=h["date"] >= h["date"].max() - pd.Timedelta(days=30))
    echt, karte = pm.merkmale, []

    def merken(*a, **k):
        karte.append(echt(*a, **k))
        return karte[-1]
    monkeypatch.setattr(pm, "merkmale", merken)
    vf.karte_rechnen(base, monkeypatch)
    leer = [c for c in training if training[c].notna().any() and karte[0][c].isna().all()]
    assert not leer, f"auf der Karte bei allen Startern leer: {leer}"


def test_heutige_zeilen_wie_die_historie():
    rennen = pd.DataFrame([{"race_id": "A", "hippodrome": "CHANTILLY", "distance_m": 1600, "going": "Bon"},
                           {"race_id": "B", "hippodrome": "UNBEKANNTE BAHN", "distance_m": 1600, "going": "Bon"}])
    starter = pd.DataFrame([{"race_id": r, "saddle_no": n, "weight_kg": 57.0,
                             "status": "NON_PARTANT" if n == 8 else "PARTANT"} for r in "AB" for n in range(1, 9)])
    z = rc.heute_zeilen(rennen, starter, pd.Timestamp(vf.TAG))
    a, b = z[z["race_id"] == "A"], z[z["race_id"] == "B"]
    spalten = ["bahn_layout", "bahn_gerade", "bahn_richtung"]
    soll = rc.bahn_layout_spalten(rennen.copy()).loc[0, spalten]
    assert soll.notna().all() and (a[spalten] == soll).all().all()
    assert b[spalten].isna().all().all()                  # fehlt in bahn_layout.csv: leer, kein Fehler
    assert len(z) == 14 and set(z["feld_klasse"]) == {"klein"}     # 7 Starter: der Nichtstarter zählt nicht mit


def test_historie_hat_tr_und_arr(base):
    import regel_backtest
    h = regel_backtest.laden(base)
    assert h.loc[h["tracking"].eq(True), "tr"].notna().mean() > 0.9 and h.loc[h["tracking"].eq(False), "tr"].isna().all()
    assert h.loc[~h["extern"], "arr"].notna().mean() > 0.5 and h["rtr"].notna().any()
    assert rc.historie_beginn(h) < pd.Timestamp(vf.TAG)


def test_ohne_lightgbm_faellt_der_test_durch(monkeypatch):
    monkeypatch.setitem(sys.modules, "lightgbm", None)    # import lightgbm wirft jetzt ImportError
    with pytest.raises(pytest.fail.Exception, match="pip install lightgbm"):
        lightgbm_noetig()

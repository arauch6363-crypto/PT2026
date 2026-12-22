"""power_modell ab Merkmals-Version 24: Karriere, Halbwertszeiten, Markt-Rating, Ensemble, Varianten des Sieg-Modells."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import power_modell as pm  # noqa: E402
import selftest  # noqa: E402

STILL = lambda *a, **k: None  # noqa: E731


@pytest.fixture(scope="module")
def hist():
    h = selftest._power_synth(tage=60)
    rng = np.random.default_rng(1)
    h["starts"] = h.groupby("horse_id").cumcount() + rng.integers(0, 4, len(h))
    h["wins"] = np.minimum(h["starts"], rng.integers(0, 4, len(h)))
    h["places"] = np.minimum(h["starts"] - h["wins"], rng.integers(0, 6, len(h)))
    h["earnings_eur"] = np.where(h["starts"] > 3, 1000.0 * h["starts"], np.nan)
    return h


@pytest.fixture(scope="module")
def X(hist):
    return pm.merkmale(hist, duelle=False, abst=False, log=STILL)


def test_karriere_aus_pmu_zahlen(hist):
    z = pm.zusatz_merkmale(hist, log=STILL)
    i = hist.index[(hist["starts"] >= 5) & (hist["date"] > hist["date"].min())][0]
    s, w, p = hist.loc[i, ["starts", "wins", "places"]].astype(float)
    vor = ((hist["horse_id"] == hist.at[i, "horse_id"]) & (hist["date"] < hist.at[i, "date"])).sum()
    assert z.at[i, "karr_starts"] == pytest.approx(np.log1p(s))
    assert z.at[i, "karr_siegquote"] == pytest.approx((w + 0.5) / (s + 5))
    assert z.at[i, "karr_platzquote"] == pytest.approx((p + 5 * 0.48) / (s + 5))
    assert z.at[i, "karr_epr"] == pytest.approx(np.log1p(1000.0))
    assert z.at[i, "karr_unbekannt"] == pytest.approx(max(0, 1 - vor / s))
    debuet = z[hist["starts"].reindex(z.index) == 0]
    assert len(debuet) and (debuet["karr_starts"] == 0).all() and debuet["karr_epr"].isna().all()
    ohne = pm.zusatz_merkmale(hist.drop(columns=["starts", "wins", "places", "earnings_eur"]), log=STILL)
    assert ohne[[c for c in ohne if c.startswith("karr_")]].isna().all().all()       # alte Rohdaten: leer, kein Fehler


def test_halbwertszeiten_nachgerechnet(hist, X):
    pos = pm.ziel(hist)
    n = 0
    for i in X.index[::37]:
        vor = hist[(hist["horse_id"] == hist.at[i, "horse_id"]) & (hist["date"] < hist.at[i, "date"])]
        vor = vor.sort_values("date").iloc[::-1]
        if vor["date"].duplicated().any() or vor.empty:
            continue
        for hwz, hoechstens in pm.FORM_HWZ_WEITERE.items():
            v = vor.iloc[:hoechstens]
            w = 0.5 ** ((hist.at[i, "date"] - v["date"]).dt.days / hwz)
            assert X.at[i, f"formz{hwz}_pos"] == pytest.approx(((w * pos[v.index]).sum() + 0.5) / (w.sum() + 1))
            a = v["arr"].notna()
            if a.any():
                erw = (w[a] * v["arr"][a]).sum() / w[a].sum() - hist.at[i, "weight_kg"] + pm.rc.GEWICHT_REF
                assert X.at[i, f"formz{hwz}_arr"] == pytest.approx(erw)
        n += 1
    assert n >= 15
    # gleiche Rechnung wie die bisherige Form mit 90 Tagen
    alt = pm.FORM_HWZ_WEITERE
    pm.FORM_HWZ_WEITERE = {**alt, pm.FORM_HWZ: pm.FORM_ZEIT_N}
    try:
        z = pm.zusatz_merkmale(hist, log=STILL)
    finally:
        pm.FORM_HWZ_WEITERE = alt
    for c in ("pos", "arr", "ue", "n"):
        pd.testing.assert_series_equal(z[f"formz90_{c}"], X[f"formz_{c}"], check_names=False)


def test_zusatz_ohne_blick_in_die_zukunft(hist):
    letzter = hist["date"] == hist["date"].max()
    anders = hist.copy()
    anders.loc[letzter, "rel_place"] = 1 - anders.loc[letzter, "rel_place"]
    anders.loc[letzter, "odds_final"] = anders.loc[letzter, "odds_final"].to_numpy()[::-1]
    anders.loc[letzter, "arr"] = 99.0
    a, b = pm.zusatz_merkmale(hist, log=STILL), pm.zusatz_merkmale(anders, log=STILL)
    pd.testing.assert_frame_equal(a, b)
    # Karte: heutige Zeilen ergeben dasselbe wie dieselben Zeilen in der Historie
    heute = letzter.copy()
    c = pm.zusatz_merkmale(anders, heute, heute, log=STILL)
    pd.testing.assert_frame_equal(c, a.loc[c.index])


def test_markt_rating_feldstaerke():
    # Tag 0: Rennen 1 mit A, B (A Favorit); Tag 1: A gegen Neuling C und B gegen Neuling D, je gleich gewettet
    tag = np.array([0, 0, 1, 1, 1, 1, 2, 2, 2, 2])
    rid = np.array(["1", "1", "2", "2", "3", "3", "4", "4", "4", "4"])
    hid = np.array(["A", "B", "A", "C", "B", "D", "A", "B", "C", "D"])
    p = np.array([0.8, 0.2, 0.5, 0.5, 0.5, 0.5, 0.25, 0.25, 0.25, 0.25])
    r, w = pm._markt_rating(tag, rid, hid, p, np.zeros(10, bool))
    assert np.isnan(r[:2]).all() and np.isnan(r[[3, 5]]).all() and (w[:2] == 0).all()     # ohne Vorlauf leer
    assert r[2] == pytest.approx(-r[4]) and r[2] > 0
    a, b, c, d = r[6:]
    assert a > b and c > d            # C lief gegen das bessere Pferd gleich stark wie D gegen das schwächere
    f = 0.5 ** (1 / pm.MARKT_RATING_HWZ)
    wert = np.log(0.8) - (np.log(0.8) + np.log(0.2)) / 2
    assert r[2] == pytest.approx(wert * f / (f + pm.MARKT_RATING_K))
    luecke = p.copy()
    luecke[0] = np.nan                # eine Quote fehlt: das Rennen zählt nicht
    assert np.isnan(pm._markt_rating(tag, rid, hid, luecke, np.zeros(10, bool))[0][2])


class _Daten:
    def __init__(self, label):
        self.label = label

    def get_label(self):
        return self.label


def test_einlauf_ziel_gradient():
    r = np.array(["a"] * 5 + ["b"] * 4 + ["c"] * 3)
    y = np.array([0.5, 1, 0, 0.75, 0.25, 1, 1, 1 / 3, 0, 0, 0, 0])      # b: totes Rennen, c: ohne Ergebnis
    stufe = pm.einlauf_stufe(y, r)
    assert stufe.tolist() == [3, 1, 0, 2, 0] + [0] * 7
    f = np.random.default_rng(0).normal(size=12)

    def verlust(f):
        v, g, uebrig = 0.0, f[:5], np.ones(5, bool)
        for k, w in enumerate(pm.EINLAUF_GEWICHTE, 1):
            j = int(np.flatnonzero(stufe[:5] == k)[0])
            v -= w * (g[j] - np.log(np.exp(g[uebrig]).sum()))
            uebrig[j] = False
        return v
    numerisch = [(verlust(f + 1e-6 * e) - verlust(f - 1e-6 * e)) / 2e-6 for e in np.eye(12)]
    grad, hess = pm.einlauf_ziel(r)(f, _Daten(stufe))
    assert np.allclose(grad, numerisch, atol=1e-6) and (hess > 0).all() and (grad[5:] == 0).all()
    # nur Platz 1 gewichtet = Lern-Ziel „sieg“
    alt = pm.EINLAUF_GEWICHTE
    pm.EINLAUF_GEWICHTE = (1.0,)
    try:
        g1 = pm.einlauf_ziel(r)(f, _Daten(stufe))[0]
    finally:
        pm.EINLAUF_GEWICHTE = alt
    assert np.allclose(g1, pm.sieg_ziel(r)(f, _Daten((stufe == 1).astype(float)))[0])


def test_ensemble_und_varianten(hist, X, tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "MISCH3_LR", -1e9)             # Mischung sicher übernehmen
    ordner = tmp_path / pm.MODELL_ORDNER
    b = pm.trainieren(hist=hist, X=X, out=ordner, runden=30, art="regression", catboost=False, seeds=3, aufwaermen=5,
                      log=STILL)
    v = b["sieg_varianten"]
    assert [z["variante"] for z in v["tafel"]] == [f"{z} {n} Blätter" for z, n in pm.SIEG_VARIANTEN]
    bester = min(v["tafel"], key=lambda z: z["mischung_valid"])
    assert v["gewaehlt"] == bester["variante"] == b["modell (sieg)"]["variante"]
    assert b["ensemble"]["seeds"] == 3 and np.isfinite(b["ensemble"]["gepaart_test"]["differenz"])
    json.dumps({k: w for k, w in b.items() if k != "je_rennen"})
    dateien = {d.name for d in ordner.glob("*.txt")}
    assert dateien == {f"power_{m}{k}.txt" for m in ("modell", "sieg") for k in ("", "_lauf1", "_lauf2")}

    mod = pm.laden(tmp_path)
    ens = mod["booster"]
    assert len(ens.laeufe) == len(mod["zweit"]["booster"].laeufe) == 3
    Xk, _ = pm._kategorien(pm.feld_relativ(X, hist.loc[X.index, "race_id"], hist.loc[X.index, "date"])
                           .reindex(columns=mod["meta"]["spalten"]), mod["meta"]["stufen"])
    einzeln = np.array([m.predict(Xk) for m, _ in ens.laeufe])
    assert np.allclose(ens.predict(Xk), einzeln.mean(axis=0)) and np.ptp(einzeln, axis=0).max() > 0
    assert np.allclose(ens.predict(Xk, pred_contrib=True).sum(axis=1), ens.predict(Xk))      # Treiber passen dazu

    heute = hist[hist["race_id"] == hist["race_id"].iloc[-1]].drop(
        columns=["finish_pos", "rel_place", "won", "placed", "prize_won", "arr", "tr", "odds_final"])
    karte = pm.vorhersage(hist, heute.assign(race_id="20260601R1C1", date=pd.Timestamp("2026-06-01")), mod, log=STILL)
    assert sum(x["sieg"] for x in karte.values()) == pytest.approx(1, abs=0.01)
    assert all(x["treiber_einheit"] == "power" for x in karte.values())

    # kleineres Ensemble danach: überzählige Läufe des alten sind weg, das Modell lädt ohne sie
    pm.trainieren(hist=hist, X=X, out=ordner, runden=10, art="regression", catboost=False, seeds=1, aufwaermen=5,
                  sieg_varianten=[("sieg", 63)], log=STILL)
    assert {d.name for d in ordner.glob("*.txt")} == {"power_modell.txt", "power_sieg.txt"}
    assert len(pm.laden(tmp_path)["booster"].laeufe) == 1


def test_modell_vor_dem_ensemble_laedt(hist, X, tmp_path):
    ordner = tmp_path / pm.MODELL_ORDNER
    pm.trainieren(hist=hist, X=X, out=ordner, runden=10, art="regression", catboost=False, zweitmodell=False, seeds=1,
                  aufwaermen=5, log=STILL)
    meta = json.loads((ordner / pm.META_DATEI).read_text())
    meta.pop("laeufe")                                    # so sah die Meta-Datei vorher aus
    (ordner / pm.META_DATEI).write_text(json.dumps(meta))
    assert len(pm.laden(tmp_path)["booster"].laeufe) == 1


def test_varianten_pruefung():
    for falsch in ([], [("rang", 31)]):
        with pytest.raises(ValueError):
            pm.trainieren(sieg_varianten=falsch, log=STILL)
    with pytest.raises(ValueError):
        pm.trainieren(seeds=0, log=STILL)


def test_zwischenspeicher_version_23_wird_nachgeruestet(hist, X, tmp_path, monkeypatch):
    neue = [c for c in X if any(c.startswith(p) for g in pm.NEUE_MERKMALE.values() for p in g)]
    assert len(neue) == 5 + 2 * 4 + 2 + 2
    alt = X.drop(columns=neue)
    alt.to_parquet(tmp_path / pm.MERKMAL_DATEI)
    hist.loc[X.index, ["race_id", "horse_id"]].astype(str).reset_index(drop=True).to_parquet(
        tmp_path / pm.SCHLUESSEL_DATEI)
    version = (tmp_path / pm.MERKMAL_DATEI).with_suffix(".json")
    version.write_text(json.dumps({"version": 23}))
    monkeypatch.setattr(pm, "merkmale", lambda *a, **k: pytest.fail("darf nicht neu bauen"))
    verschoben = hist.copy()
    verschoben.index = verschoben.index + 1000            # neue externe Läufe verschieben die Zeilennummern
    _, X2, _ = pm._merkmale_holen(None, verschoben, tmp_path, None, False, STILL)
    X2.index = X2.index - 1000
    pd.testing.assert_frame_equal(X2[X.columns], X, check_index_type=False)
    assert json.loads(version.read_text())["version"] == pm.MERKMAL_VERSION
    _, X3, _ = pm._merkmale_holen(None, verschoben, tmp_path, None, False, STILL)    # zweites Mal: aus der Datei
    assert list(X3.columns) == list(X2.columns)


def test_neuerungen_testen(hist, X):
    t = pm.neuerungen_testen(hist=hist, X=X, seeds=1, runden=8, aufwaermen=5, log=STILL)
    assert t["merkmale"].tolist() == ["ohne neue Merkmale", *(f"+ {g}" for g in pm.NEUE_MERKMALE), "+ alle"]
    assert t["differenz"].iloc[0] == 0 and (t["rennen"] > 0).all()


def test_merkmals_speicher_bleibt_heil(hist, X, tmp_path, monkeypatch):
    pfad = tmp_path / pm.MERKMAL_DATEI
    pm._parquet_schreiben(X, pfad)
    assert len(pd.read_parquet(pfad)) == len(X) and [d.name for d in tmp_path.iterdir()] == [pfad.name]
    vorher = pfad.read_bytes()

    def halb(self, ziel, **k):                            # Schreiben bricht mittendrin ab
        Path(ziel).write_bytes(vorher[:1000])
    monkeypatch.setattr(pd.DataFrame, "to_parquet", halb)
    with pytest.raises((OSError, ValueError)):
        pm._parquet_schreiben(X, pfad)
    assert pfad.read_bytes() == vorher
    # unlesbare Datei: verständliche Meldung statt stillem Neubau
    pfad.write_bytes(vorher[:1000])
    pfad.with_suffix(".json").write_text(json.dumps({"version": pm.MERKMAL_VERSION}))
    with pytest.raises(RuntimeError, match="neu=True"):
        pm._merkmale_holen(None, hist, tmp_path, None, False, STILL)

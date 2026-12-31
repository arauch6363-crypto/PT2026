"""Gegner-Merkmale (#370): wie stark die Gegner im heutigen Feld sind – erfundene Rennen, ohne Netz."""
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
RATINGS = ("markt_rating", "formz30_arr", "rtr")
ALLE = [f"geg_{s}_{m}" for s in RATINGS for m in ("chance", "bester", "dritter")] + ["geg_nah", "geg_streuung", "geg_ohne_rating"]
BETA = {"markt_rating": 1.5, "formz30_arr": 0.1, "rtr": 0.2}
ERGEBNIS = ["finish_pos", "rel_place", "won", "placed", "prize_won", "odds_final", "lengths_behind", "tr", "arr", "rtr"]


def gegner(*rennen, spalte="markt_rating", beta=BETA):
    """Gegner-Merkmale erfundener Rennen, je Rennen eine Liste der Ratings; die anderen Ratings fehlen."""
    r = pd.Series(np.repeat([f"r{i}" for i in range(len(rennen))], [len(x) for x in rennen]))
    X = pd.DataFrame({c: np.nan for c in RATINGS}, index=r.index).assign(**{spalte: np.concatenate(rennen).astype(float)})
    aus = pm.feld_relativ(X, r, gegner=beta)
    return aus[[c for c in aus if c.startswith("geg_")]]


# ---- Rechnung ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("spalte", RATINGS)
def test_drei_merkmale_je_rating(spalte):
    s = np.array([2.0, 0.5, 0.0, -1.0])
    g, b = gegner(s, spalte=spalte), BETA[spalte]
    assert list(g) == ALLE
    andere = [np.delete(s, i) for i in range(4)]
    assert g[f"geg_{spalte}_chance"].tolist() == pytest.approx([b * x - np.log(np.exp(b * a).sum()) for x, a in zip(s, andere)])
    assert g[f"geg_{spalte}_bester"].tolist() == pytest.approx([1.5, -1.5, -2, -3])      # nur der Beste hat Vorsprung
    assert g[f"geg_{spalte}_dritter"].tolist() == pytest.approx([3, 1.5, 1, -1])
    assert g[[c for c in ALLE[:9] if spalte not in c]].isna().all().all()


def test_ein_ueberragender_gegner_sieht_anders_aus_als_fuenf_ordentliche():
    g = gegner([3, 0, 0, 0, 0, 0], [.5, .5, .5, .5, .5, .5])
    assert g["geg_markt_rating_bester"].iloc[0] == 3 and g["geg_markt_rating_bester"].iloc[6] == 0


def test_nahe_gegner_streuung_und_anteil_ohne_rating():
    s = [0.0, 0.5, 1.0, 3.0]
    g = gegner(s)
    sd = np.std(s)
    assert g["geg_streuung"].tolist() == pytest.approx([sd] * 4)
    assert g["geg_nah"].tolist() == [sum(abs(a - b) < sd / 2 for b in s) - 1 for a in s] == [1, 2, 1, 0]
    assert (g["geg_ohne_rating"] == 0).all()


def test_ohne_rating_zaehlt_mit_dem_mittel():
    s, voll = [2.0, 1.0, 0.0, np.nan], [2.0, 1.0, 0.0, 1.0]
    g, v = gegner(s), gegner(voll)
    eigene = ALLE[:3] + ["geg_nah"]
    assert g.loc[3, eigene].isna().all() and g.loc[:2, ALLE[:3]].equals(v.loc[:2, ALLE[:3]])
    assert g["geg_streuung"].tolist() == pytest.approx([np.std(s[:3])] * 4)              # aus den bekannten Ratings
    assert g["geg_ohne_rating"].tolist() == pytest.approx([1 / 3] * 3 + [0])
    assert g.loc[1, "geg_nah"] == 1                                                      # der Gegner ohne Rating


def test_weniger_als_die_haelfte_mit_rating():
    nan = np.nan
    g = gegner([1.0, nan, nan], [1.0, 0.0, nan, nan], [nan, nan])
    leer = g.loc[[0, 1, 2, 7, 8]]
    assert leer.drop(columns="geg_ohne_rating").isna().all().all()
    assert g["geg_ohne_rating"].tolist() == pytest.approx([1, .5, .5, 2 / 3, 2 / 3, 1 / 3, 1 / 3, 1, 1])
    assert g.loc[[3, 4], ALLE[:3] + ["geg_nah", "geg_streuung"]].notna().all().all()     # genau die Hälfte genügt


def test_sehr_kleine_felder():
    g = gegner([1.0], [1.0, 0.0], [1.0, 0.0, -1.0])
    assert g.loc[0, ALLE[:3]].isna().all() and g.loc[0, ["geg_nah", "geg_ohne_rating"]].tolist() == [0, 0]
    assert g["geg_markt_rating_dritter"].isna().all()                                    # weniger als drei Gegner
    assert g.loc[1:2, "geg_markt_rating_chance"].tolist() == pytest.approx([1.5, -1.5])


def test_gleiche_ratings_rauschen_nicht():
    """Alle gleich: Streuung 0, keiner liegt „näher als die halbe Streuung“, gleich wie die Zeilen stehen."""
    for n in (3, 7, 10):
        assert (gegner([0.1] * n)["geg_nah"] == 0).all()


def test_zeilenfolge_und_grosse_abstaende():
    s = np.array([400.0, 0.0, -3.0, 1.0, 7.5])
    a, b = gegner(s), gegner(s[::-1])
    np.testing.assert_allclose(a, b.iloc[::-1], rtol=1e-12)
    assert np.isfinite(a[ALLE[:3]]).all().all()


def test_ohne_beta_fehlt_nur_die_chance():
    g = gegner([1.0, 0.0, 2.0], beta={**BETA, "markt_rating": None})
    assert g["geg_markt_rating_chance"].isna().all() and g["geg_markt_rating_bester"].notna().all()


def test_ohne_schalter_keine_neuen_spalten():
    X = pd.DataFrame({c: [1.0, 2.0] for c in RATINGS})
    assert not any(c.startswith("geg_") for c in pm.feld_relativ(X, pd.Series(["a", "a"])))


def test_beta_wird_wiedergefunden():
    """Sieger nach Softmax(beta · s) gezogen, je Rating auf seiner eigenen Skala."""
    rng = np.random.default_rng(0)
    n, k = 4000, 8
    for wahr, streuung in ((1.5, .6), (0.12, 7.0)):
        s = 50 + rng.normal(0, streuung, (n, k))
        sieger = (wahr * s + rng.gumbel(size=(n, k))).argmax(1)
        X = pd.DataFrame({c: s.ravel() for c in RATINGS})
        b = pm.gegner_beta(X, np.repeat(np.arange(n), k), (np.arange(k) == sieger[:, None]).ravel())
        assert list(b) == list(RATINGS) and list(b.values()) == pytest.approx([wahr] * 3, rel=.06)
    leer = pm.gegner_beta(X.assign(rtr=np.nan, formz30_arr=1.0), np.repeat(np.arange(n), k), np.zeros(n * k))
    assert leer == dict.fromkeys(RATINGS)


# ---- Trainieren, laden, vorhersagen -----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def hist():
    """Letzter Tag: ein volles Feld mit zwei Debütanten, ein Feld mit fast nur Debütanten, ein Feld mit zwei Startern."""
    h = selftest._power_synth(tage=50)
    tag = h["date"] == h["date"].max()
    a, b, c = (h.index[tag & (h["race_id"] == r)] for r in sorted(h.loc[tag, "race_id"].unique()))
    neu = [*a[:2], *b[:6]]
    h.loc[neu, "horse_id"] = [f"Neu{i}|S" for i in range(len(neu))]
    h = h.drop(index=c[2:]).copy()
    h.loc[c[:2], ["n_runners", "finish_pos", "rel_place", "won"]] = [[2, 1, 1.0, 1], [2, 2, 0.0, 0]]
    h[["n_runners", "finish_pos", "won"]] = h[["n_runners", "finish_pos", "won"]].astype(int)
    return h


@pytest.fixture(scope="module")
def lauf(hist, tmp_path_factory):
    """Mit den Gegner-Merkmalen trainiertes Modell und die Merkmale, mit denen es gelernt hat."""
    base = tmp_path_factory.mktemp("gegner")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pm, "MISCH3_LR", -1e9)                     # Mischung sicher übernehmen
        gelernt = trainieren(hist, base, mp, gegner=True)
    return {"base": base, "gelernt": gelernt, "modell": pm.laden(base)}


def trainieren(hist, base, mp, **k):
    X = pm.merkmale(hist, duelle=False, abst=False, log=STILL)
    echt, aus = pm.feld_relativ, []
    mp.setattr(pm, "feld_relativ", lambda *a, **kw: aus.append(echt(*a, **kw)) or aus[-1])
    pm.trainieren(hist=hist, X=X, out=base / pm.MODELL_ORDNER, runden=25, art="regression", catboost=False, seeds=2,
                  aufwaermen=5, sieg_varianten=[("top3", 7)], params={"min_data_in_leaf": 10}, log=STILL, **k)
    mp.setattr(pm, "feld_relativ", echt)
    return aus[0]


def karte(hist, modell, monkeypatch):
    """Letzter Tag der Historie als Karte vorhergesagt; Rückgabe: Vorhersage und die Merkmale der Karte."""
    tag = hist["date"] == hist["date"].max()
    echt, aus = pm.feld_relativ, []
    monkeypatch.setattr(pm, "feld_relativ", lambda *a, **k: aus.append(echt(*a, **k)) or aus[-1])
    v = pm.vorhersage(hist[~tag], hist[tag].drop(columns=ERGEBNIS), modell, log=STILL)
    monkeypatch.setattr(pm, "feld_relativ", echt)
    return v, aus[0].set_index(hist.index[tag])


def test_karte_rechnet_wie_das_training(hist, lauf, monkeypatch):
    v, heute = karte(hist, lauf["modell"], monkeypatch)
    training = lauf["gelernt"].loc[heute.index, ALLE]
    pd.testing.assert_frame_equal(heute[ALLE], training, rtol=1e-9, atol=1e-9)
    voll, wenige, klein = (g for _, g in training.groupby(hist.loc[heute.index, "race_id"]))
    assert voll["geg_markt_rating_chance"].isna().tolist() == [True] * 2 + [False] * 6
    assert wenige[ALLE[:-1]].drop(columns=[c for c in ALLE if "rtr" in c]).isna().all().all()
    assert len(klein) == 2 and klein["geg_markt_rating_bester"].notna().all() and klein["geg_markt_rating_dritter"].isna().all()
    assert len(v) == len(heute) and all(np.isfinite(z["sieg"]) for z in v.values())


def test_modell_uebersteht_speichern_und_laden(hist, lauf):
    modell = lauf["modell"]
    assert set(ALLE) <= set(modell["meta"]["spalten"]) and modell["zweit"]["variante"] == "top3 7 Blätter"
    beta = modell["meta"]["gegner"]["beta"]
    tage = pd.to_datetime(hist["date"])
    lern = pm.aufteilung(tage, pm.rc.historie_beginn(hist), aufwaermen=5)["lern"]
    X = pm.merkmale(hist, duelle=False, abst=False, log=STILL)[lern]
    assert beta == pm.gegner_beta(X, hist.loc[lern, "race_id"], hist.loc[lern, "won"])
    assert all(np.isfinite(b) for b in beta.values()) and beta["rtr"] > 0
    # das gespeicherte Modell hat mit genau diesem beta gelernt
    pd.testing.assert_frame_equal(pm.feld_relativ(X, hist.loc[lern, "race_id"], gegner=beta)[ALLE], lauf["gelernt"].loc[lern, ALLE])


def test_beta_kennt_nur_den_lern_abschnitt(hist, lauf, tmp_path, monkeypatch):
    anders = hist.copy()
    spaet = anders["date"] >= pd.Timestamp("2025-04-10")       # Validierung, Test und Karte: die Letzten gewinnen
    anders.loc[spaet, "won"] = (anders["finish_pos"] == anders["n_runners"])[spaet].astype(int)
    trainieren(anders, tmp_path, monkeypatch, gegner=True)
    assert pm.laden(tmp_path)["meta"]["gegner"] == lauf["modell"]["meta"]["gegner"]


def test_karte_nutzt_das_gespeicherte_beta(hist, lauf, monkeypatch):
    m = {**lauf["modell"], "meta": json.loads(json.dumps(lauf["modell"]["meta"]))}
    m["meta"]["gegner"]["beta"]["rtr"] *= 2
    (_, a), (_, b) = karte(hist, lauf["modell"], monkeypatch), karte(hist, m, monkeypatch)
    anders = [c for c in ALLE if not a[c].equals(b[c])]
    assert anders == ["geg_rtr_chance"]


def test_vorgabe_ist_abgeschaltet(hist, tmp_path, monkeypatch):
    """Ohne Schalter und bei Modellen ohne die Angabe rechnet die Karte wie bisher."""
    gelernt = trainieren(hist, tmp_path, monkeypatch)
    modell = pm.laden(tmp_path)
    assert not any(c.startswith("geg_") for c in [*gelernt, *modell["meta"]["spalten"]])
    v, heute = karte(hist, modell, monkeypatch)
    del modell["meta"]["gegner"]                              # Meta-Datei von vor #370
    v_alt, heute_alt = karte(hist, modell, monkeypatch)
    assert v == v_alt and list(heute) == list(heute_alt) and not any(c.startswith("geg_") for c in heute)


def test_treiber_zeigen_eine_gruppe():
    assert {pm._gruppe(c) for c in ALLE} == {"Gegner im Feld"}

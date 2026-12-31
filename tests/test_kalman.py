"""Kalman-Rating (#382): Stärke und Unsicherheit je Pferd aus den Längen – erfundene Rennen, ohne Netz."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import historie_merkmale as hm  # noqa: E402
import kalman  # noqa: E402
import neuerungen  # noqa: E402
import power_modell as pm  # noqa: E402
import selftest  # noqa: E402

STILL = lambda *a, **k: None  # noqa: E731
ALLE = ["kal_mu", "kal_sd", "kal_ue", "kal_ue3", "kal_netto"]
RELATIV = ["kal_mu_rk", "kal_mu_dz", "kal_netto_rk", "kal_netto_dz"]
E = {"zuwachs_je_tag": 0.002, "start_varianz": 0.5, "mess_varianz": 0.8, "gamma": 0.1, "deckel": 9.0}
ERGEBNIS = ["finish_pos", "rel_place", "won", "placed", "prize_won", "odds_final", "lengths_behind", "tr", "arr", "rtr",
            "ausgeritten"]


def historie(*rennen):
    """Je Rennen (Tag, {Pferd: Längen zum Sieger}, weitere Spalten); None = nicht im Ziel, „?“ = Platz ohne Längen."""
    z = []
    for k, (tag, feld, *mehr) in enumerate(rennen):
        im_ziel = [p for p, l in feld.items() if l is not None]
        for no, (p, l) in enumerate(feld.items()):
            z.append({"race_id": f"r{k}", "date": pd.Timestamp("2025-01-01") + pd.Timedelta(days=tag), "horse_id": p,
                      "saddle_no": no + 1, "weight_kg": 55.0, "prize_eur": 12000, "conditions_age": "TROIS_ANS_ET_PLUS",
                      "age": 4, "finish_pos": np.nan if l is None else im_ziel.index(p) + 1,
                      "lengths_behind": np.nan if l in (None, "?") else float(l), "ausgeritten": False, "extern": False,
                      **{c: w[no] if isinstance(w, list) else w for c, w in (mehr[0] if mehr else {}).items()}})
    return pd.DataFrame(z)


def rechnen(h, e=E, heute=None):
    return kalman.rechnen(h, pd.Series(True, index=h.index), pd.Series(False, index=h.index) if heute is None else heute, e)


def zeile(h, aus, rennen, pferd):
    return aus.loc[h.index[(h["race_id"] == rennen) & (h["horse_id"] == pferd)][0]]


# ---- Rechnung ---------------------------------------------------------------------------------------------------------
def exakt(laeufe, e, start, pferd, tag):
    """Mittel und Varianz der Stärke am Tag `tag`, gerechnet als eine gemeinsame Normalverteilung aller Stärken und
    Messwerte mit flachem Effekt je Rennen. laeufe: (Tag, Pferd, Rennen, Messwert); start: Startwert je Pferd."""
    erster = {}
    for t, p, _, _ in laeufe:
        erster.setdefault(p, t)

    def kov(p, s, q, t):
        return e["start_varianz"] + e["zuwachs_je_tag"] * (min(s, t) - erster[p]) if p == q else 0.0
    y = np.array([l[3] - start[l[1]] for l in laeufe])
    V = np.array([[kov(a[1], a[0], b[1], b[0]) for b in laeufe] for a in laeufe]) + e["mess_varianz"] * np.eye(len(y))
    X = np.array([[l[2] == r for r in sorted({l[2] for l in laeufe})] for l in laeufe], dtype=float)
    k = np.array([kov(pferd, tag, l[1], l[0]) for l in laeufe])
    Vi = np.linalg.inv(V)
    W = Vi - Vi @ X @ np.linalg.inv(X.T @ Vi @ X) @ X.T @ Vi
    return start[pferd] + k @ W @ y, kov(pferd, tag, pferd, tag) - k @ W @ k


def test_filter_trifft_die_exakte_loesung():
    """Drei Rennen, in denen A jedes Mal gegen neue Gegner läuft: Hier muss der Filter genau rechnen."""
    kg = {"weight_kg": [54.0, 57.0, 60.0]}
    h = historie((0, {"A": 0, "B": 1, "C": 4}, kg), (10, {"D": 0, "A": 2.25, "E": 6}, kg), (30, {"F": 0, "G": 1, "A": 9}, kg),
                 (45, {"A": 0, "B": 1}))
    aus = rechnen(h)
    start = {p: zeile(h, aus, r, p)["kal_mu"] for r, ps in (("r0", "ABC"), ("r1", "DE"), ("r2", "FG")) for p in ps}
    laeufe = [(t, p, r, -np.sqrt(l) + E["gamma"] * (k - 57)) for t, r, feld in (
        (0, "r0", [("A", 0, 54), ("B", 1, 57), ("C", 4, 60)]), (10, "r1", [("D", 0, 54), ("A", 2.25, 57), ("E", 6, 60)]),
        (30, "r2", [("F", 0, 54), ("G", 1, 57), ("A", 9, 60)])) for p, l, k in feld]
    for rennen, tag in (("r1", 10), ("r2", 30), ("r3", 45)):
        mu, var = exakt([l for l in laeufe if l[0] < tag], E, start, "A", tag)
        z = zeile(h, aus, rennen, "A")
        assert (z["kal_mu"], z["kal_sd"] ** 2) == (pytest.approx(mu, abs=1e-9), pytest.approx(var, abs=1e-9))


def test_erstes_rennen_von_hand():
    """Alle neu und gleich unsicher: gemeinsamer Effekt = Mittel, jeder rückt um K = P / (P + R) seiner Abweichung."""
    e = {**E, "gamma": 0.0, "zuwachs_je_tag": 0.0}
    h = historie((0, {"A": 0, "B": 1, "C": 4}), (7, {"A": 0, "B": 0, "C": 0}))
    aus = rechnen(h, e)
    k = .5 / 1.3
    assert aus["kal_mu"].tolist() == pytest.approx([0, 0, 0, k, 0, -k])                # Messwerte 0, −1, −2
    assert aus["kal_sd"].iloc[3:].tolist() == pytest.approx([np.sqrt(.5 * (1 - k) + k * k * 1.3 / 3)] * 3)
    assert aus["kal_ue"].iloc[:3].isna().all() and aus["kal_ue"].iloc[3:].tolist() == pytest.approx(
        [1 / np.sqrt(1.3), 0, -1 / np.sqrt(1.3)])


def test_pause_macht_unsicherer_hoechstens_wie_neu():
    h = historie((0, {"A": 0, "B": 1, "C": 4}), (10, {"A": 0, "X": 1}), (12, {"B": 0, "Y": 1}), (900, {"C": 0, "Z": 1}))
    aus = rechnen(h)
    a, b, c = (zeile(h, aus, r, p)["kal_sd"] for r, p in (("r1", "A"), ("r2", "B"), ("r3", "C")))
    assert a < b < c == pytest.approx(np.sqrt(E["start_varianz"]))
    assert b ** 2 - a ** 2 == pytest.approx(2 * E["zuwachs_je_tag"])


def test_je_unsicherer_desto_staerker_zaehlt_der_lauf():
    alt = [(t, {"A": 0, f"X{t}": 0, f"Y{t}": 0}) for t in range(0, 100, 10)]
    h = historie(*alt, (100, {"N": 0, "A": 4, "B": 4}), (110, {"A": 0, "B": 0}))
    aus = rechnen(h, {**E, "gamma": 0.0})
    schritt = lambda p: zeile(h, aus, "r11", p)["kal_mu"] - zeile(h, aus, "r10", p)["kal_mu"]
    assert schritt("B") < schritt("A") < 0                                             # B ist neu, A hat zehn Läufe


def test_deckel_und_nicht_im_ziel():
    """Über dem Deckel, ausgeritten und nicht im Ziel zählen gleich: alle mit dem Deckel."""
    felder = [{"A": 0, "B": 1, "C": x} for x in (9, 25, None)]
    werte = [rechnen(historie((0, f), (9, {"C": 0, "D": 1})))["kal_mu"].iloc[3] for f in felder]
    ausg = historie((0, felder[0]), (9, {"C": 0, "D": 1}))
    ausg.loc[2, ["lengths_behind", "ausgeritten"]] = [8.0, True]
    assert werte + [rechnen(ausg)["kal_mu"].iloc[3]] == pytest.approx([werte[0]] * 4)


def test_nur_rennen_mit_einlauf_und_laengen_zaehlen():
    ohne = historie((0, {"A": "?", "B": "?", "C": None}), (5, {"A": 0, "B": "?", "C": None}), (9, {"A": 0, "B": 1, "C": 2}))
    aus = rechnen(ohne)
    assert (aus["kal_mu"] == 0).all() and aus["kal_ue"].isna().all()
    assert aus["kal_sd"].tolist() == pytest.approx([np.sqrt(E["start_varianz"])] * len(aus))
    extern = historie((0, {"A": 0, "B": 1, "C": 4}, {"extern": True}), (9, {"A": 0, "B": 1, "C": 2}))   # Feld unvollständig
    assert (rechnen(extern)["kal_mu"] == 0).all()
    luecke = historie((0, {"A": 0, "B": 1, "C": "?"}), (9, {"A": 0, "B": 1, "C": 2}))                  # C zählt nicht, A und B schon
    aus = rechnen(luecke).iloc[3:]
    assert aus["kal_mu"].iloc[0] > 0 > aus["kal_mu"].iloc[1] and np.isnan(aus["kal_ue"].iloc[2])


def test_neues_pferd_startet_mit_dem_mittel_seiner_klasse():
    teuer, billig = {"prize_eur": 60000}, {"prize_eur": 8000}
    alt = {"conditions_age": "DEUX_ANS"}
    h = historie((0, {"A": 0, "B": 1, "C": 9}, billig), (5, {"A": 0, "B": 0, "D": 0}, teuer),
                 (9, {"N1": 0, "A": 1}, teuer), (9, {"N2": 0, "C": 1}, billig), (9, {"N3": 0, "C": 1}, {**billig, **alt}))
    aus = rechnen(h)
    r0 = rechnen(historie((0, {"A": 0, "B": 1, "C": 9}, billig), (1, {"A": 0, "B": 0, "C": 0})))
    billig_mittel = r0["kal_mu"].iloc[3:].mean()
    teuer_nach = rechnen(historie((0, {"A": 0, "B": 1, "C": 9}, billig), (5, {"A": 0, "B": 0, "D": 0}, teuer),
                                  (6, {"A": 0, "B": 0, "D": 0})))["kal_mu"].iloc[6:].mean()
    assert zeile(h, aus, "r2", "N1")["kal_mu"] == pytest.approx(teuer_nach)
    assert zeile(h, aus, "r3", "N2")["kal_mu"] == pytest.approx(billig_mittel)
    alle = (3 * teuer_nach + 3 * billig_mittel) / 6                                    # Klasse ohne Vorgänger: alle Starter
    assert zeile(h, aus, "r4", "N3")["kal_mu"] == pytest.approx(alle)
    assert {zeile(h, aus, r, p)["kal_sd"] for r, p in (("r2", "N1"), ("r3", "N2"), ("r4", "N3"))} == {np.sqrt(E["start_varianz"])}


def test_netto_ueberraschung_und_mittel_der_letzten_drei():
    h = historie(*[(10 * k, {"A": l, "B": 0, f"X{k}": 2}) for k, l in enumerate((1, 4, 0, 9))],
                 (50, {"A": 0, "B": 0, "N": 0}, {"weight_kg": [60.0, 57.0, np.nan]}))
    # im letzten Rennen fehlt ein Gewicht: Es zählt wie das Feldmittel
    aus = rechnen(h)
    a = aus[h["horse_id"] == "A"]
    ue = a["kal_ue"].tolist()
    assert np.isnan(ue[0]) and np.isfinite(ue[1:]).all()
    assert a["kal_ue3"].iloc[1:].tolist() == pytest.approx([ue[1], np.mean(ue[1:3]), np.mean(ue[1:4]), np.mean(ue[2:5])])
    letzte = aus.iloc[-3:]
    assert (letzte["kal_mu"] - letzte["kal_netto"]).tolist() == pytest.approx([.15, -.15, 0])


def test_zeilenfolge_egal():
    h = historie((0, {"A": 0, "B": 1, "C": 4}), (3, {"A": 0, "C": 1}), (3, {"B": 0, "D": 1}), (8, {"A": 0, "B": 1, "C": 2, "D": 3}))
    pd.testing.assert_frame_equal(rechnen(h), rechnen(h.sample(frac=1, random_state=1)).loc[h.index])


def test_nullable_spalten_rechnen_gleich():
    h = historie((0, {"A": 0, "B": 1, "C": None}), (3, {"A": 0, "C": 1}, {"extern": True}), (8, {"A": 0, "B": 1, "C": 2}))
    n = h.astype({"lengths_behind": "Int64", "finish_pos": "Int64", "extern": "boolean", "ausgeritten": "boolean"})
    n["extern"] = n["extern"].where(n["extern"])               # unbekannt statt False
    pd.testing.assert_frame_equal(rechnen(h), rechnen(n))


# ---- Einstellungen ----------------------------------------------------------------------------------------------------
def gezogen(gamma, deckel=1e9, tage=400, pferde=150, seed=0):
    """Rennen aus dem Modell des Filters: Startwert N(0, 0,5), Zuwachs 0,0015 je Tag, Messrauschen 0,8."""
    rng = np.random.default_rng(seed)
    s, z = rng.normal(0, np.sqrt(.5), pferde), []
    for t in range(tage):
        s = s + rng.normal(0, np.sqrt(.0004), pferde)
        for c in range(2):
            ids, kg = rng.choice(pferde, 10, replace=False), rng.integers(52, 61, 10).astype(float)
            y = s[ids] - gamma * kg + rng.normal(0, np.sqrt(.8), 10)
            l = np.minimum((y.max() - y) ** 2, deckel)
            pos = (-y).argsort().argsort() + 1
            z.append(pd.DataFrame({"race_id": f"{t:04d}R{c}", "date": pd.Timestamp("2025-01-01") + pd.Timedelta(days=t),
                                   "horse_id": [f"P{i}" for i in ids], "saddle_no": range(1, 11), "weight_kg": kg,
                                   "prize_eur": 12000, "conditions_age": "TROIS_ANS_ET_PLUS", "age": 4, "finish_pos": pos,
                                   "n_runners": 10, "rel_place": (10 - pos) / 9, "lengths_behind": l, "ausgeritten": False}))
    return pd.concat(z, ignore_index=True)


@pytest.mark.parametrize("gamma", [0.0, 0.1])
def test_einstellungen_werden_wiedergefunden(gamma):
    h = gezogen(gamma)
    e = kalman.schaetzen(h, h["date"] >= "2025-04-01")
    assert e["gamma"] == gamma and e["deckel"] == max(kalman.DECKEL)                   # gezogen ohne Deckel
    assert e["mess_varianz"] == pytest.approx(.8, rel=.15) and .25 <= e["start_varianz"] <= 1
    assert json.loads(json.dumps(e)) == e and set(e) == set(E)


def test_gamma_null_steht_zur_wahl():
    assert 0 in kalman.GAMMA


def test_ohne_gewertete_rennen_klare_meldung():
    h = historie((0, {"A": "?", "B": "?"}))
    with pytest.raises(ValueError, match="Lern-Abschnitt"):
        kalman.schaetzen(h, pd.Series(True, index=h.index))


# ---- Trainieren, laden, vorhersagen -----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def hist():
    """Letzter Tag: ein Feld mit zwei Debütanten, eines fast nur mit Debütanten; dazu Läufe ohne Längen und Ausgerittene."""
    h = selftest._power_synth(tage=50)
    tag = h["date"] == h["date"].max()
    a, b = (h.index[tag & (h["race_id"] == r)] for r in sorted(h.loc[tag, "race_id"].unique())[:2])
    neu = [*a[:2], *b[:6]]
    h.loc[neu, "horse_id"] = [f"Neu{i}|S" for i in range(len(neu))]
    rng = np.random.default_rng(1)
    h.loc[(h["finish_pos"] > 5) & (rng.random(len(h)) < .2), ["finish_pos", "lengths_behind", "rel_place"]] = np.nan
    h.loc[h["race_id"].isin(rng.choice(h["race_id"].unique()[:-3], 8, replace=False)), "lengths_behind"] = np.nan
    return h


@pytest.fixture(scope="module")
def X(hist):
    return pm.merkmale(hist, duelle=False, abst=False, log=STILL)


def trainieren(hist, X, base, **k):
    """Rückgabe: Bericht und die Merkmale, mit denen gelernt wurde."""
    with pytest.MonkeyPatch.context() as mp:
        aus = mitschreiben(mp)
        bericht = pm.trainieren(hist=hist, X=X, out=base / pm.MODELL_ORDNER, runden=25, art="regression", catboost=False, seeds=2,
                                aufwaermen=5, sieg_varianten=[("top3", 7)], params={"min_data_in_leaf": 10}, log=STILL, **k)
    return bericht, aus[0]


def mitschreiben(mp):
    echt, aus = pm.feld_relativ, []
    mp.setattr(pm, "feld_relativ", lambda *a, **k: aus.append(echt(*a, **k)) or aus[-1])
    return aus


@pytest.fixture(scope="module")
def lauf(hist, X, tmp_path_factory):
    base = tmp_path_factory.mktemp("kalman")
    bericht, gelernt = trainieren(hist, X, base, historie=["Kalman"])
    return {"base": base, "bericht": bericht, "gelernt": gelernt, "modell": pm.laden(base)}


def karte(hist, modell):
    """Letzter Tag als Karte vorhergesagt; Rückgabe: Vorhersage und die Merkmale der Karte."""
    tag = hist["date"] == hist["date"].max()
    with pytest.MonkeyPatch.context() as mp:
        aus = mitschreiben(mp)
        v = pm.vorhersage(hist[~tag], hist[tag].drop(columns=ERGEBNIS), modell, log=STILL)
    return v, aus[0].set_index(hist.index[tag])


def test_karte_rechnet_wie_das_training(hist, lauf):
    v, heute = karte(hist, lauf["modell"])
    training = lauf["gelernt"].loc[heute.index]
    pd.testing.assert_frame_equal(heute[ALLE + RELATIV], training[ALLE + RELATIV], rtol=1e-9, atol=1e-9)
    neu = hist.loc[heute.index, "horse_id"].str.startswith("Neu")
    start = np.sqrt(lauf["bericht"]["historie"]["Kalman"]["einstellungen"]["start_varianz"])
    assert neu.sum() == 8 and heute.loc[neu, "kal_sd"].tolist() == pytest.approx([start] * 8)
    assert heute.loc[neu, "kal_ue"].isna().all() and heute.loc[~neu, ["kal_ue", "kal_ue3"]].notna().all().all()
    assert heute["kal_mu_dz"].abs().max() > 0 and len(v) == len(heute) and all(np.isfinite(z["sieg"]) for z in v.values())


def test_kein_vorgriff(hist, X, lauf):
    """Geänderte Ergebnisse am Renntag oder später ändern kein Merkmal dieses Tages."""
    e = lauf["bericht"]["historie"]
    tag = hist["date"].drop_duplicates().iloc[30]
    anders, spaet = hist.copy(), hist["date"] >= tag
    rng = np.random.default_rng(2)
    for c in ("finish_pos", "lengths_behind", "rel_place", "ausgeritten"):
        anders.loc[spaet, c] = rng.permutation(anders.loc[spaet, c].to_numpy())
    a, b = (hm.ergaenzen(X, h, e)[ALLE] for h in (hist, anders))
    bis = hist["date"] <= tag
    pd.testing.assert_frame_equal(a[bis], b[bis], rtol=0, atol=0)
    assert not a[~bis].equals(b[~bis])


def test_einstellungen_kommen_nur_vom_lern_abschnitt(hist, X, lauf, tmp_path):
    ab = pd.Timestamp(lauf["bericht"]["aufteilung"]["validieren"][:10])
    anders, spaet = hist.copy(), hist["date"] >= ab
    anders.loc[spaet, "lengths_behind"] = anders.loc[spaet, "lengths_behind"].to_numpy()[::-1]
    assert trainieren(anders, X, tmp_path, historie=["Kalman"])[0]["historie"] == lauf["bericht"]["historie"]


def test_modell_uebersteht_speichern_und_laden(hist, lauf, monkeypatch):
    meta = lauf["modell"]["meta"]
    assert set(ALLE + RELATIV) <= set(meta["spalten"]) and meta["historie"] == lauf["bericht"]["historie"]
    assert set(meta["historie"]["Kalman"]["einstellungen"]) == set(E)
    monkeypatch.setattr(kalman, "schaetzen", lambda *a: pytest.fail("auf der Karte nicht schätzen"))
    m = {**lauf["modell"], "meta": json.loads(json.dumps(meta))}
    m["meta"]["historie"]["Kalman"]["einstellungen"]["start_varianz"] *= 4              # es gilt die Meta-Datei
    neu, alt = (karte(hist, x)[1] for x in (m, lauf["modell"]))
    debuet = hist.loc[alt.index, "horse_id"].str.startswith("Neu")
    assert (neu.loc[debuet, "kal_sd"] / alt.loc[debuet, "kal_sd"]).tolist() == pytest.approx([2] * 8)


def test_vorgabe_ist_abgeschaltet(hist, X, tmp_path, monkeypatch):
    monkeypatch.setitem(hm.GRUPPEN, "Kalman", hm.Gruppe(lambda *a: pytest.fail("nicht rechnen"), lambda *a: pytest.fail("nicht schätzen")))
    bericht, gelernt = trainieren(hist, X, tmp_path)
    assert hm.VORGABE == () and bericht["historie"] == {} and not any(c.startswith("kal_") for c in gelernt)
    assert not any(c.startswith("kal_") for c in karte(hist, pm.laden(tmp_path))[1])


def test_angemeldet_und_eine_gruppe_in_den_treibern():
    assert neuerungen.NEUERUNGEN["Kalman"] == neuerungen.Neuerung(historie=("Kalman",))
    assert {pm._gruppe(c) for c in ALLE + RELATIV} == {"Kalman-Rating (Stärke und Unsicherheit)"}

"""Können von Jockey und Trainer bei gleichem Pferd (#383, gem_…) – erfundene Rennen, ohne Netz."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import historie_merkmale as hm  # noqa: E402
import kalman  # noqa: E402
import koennen  # noqa: E402
import neuerungen  # noqa: E402
import power_modell as pm  # noqa: E402
import selftest  # noqa: E402

STILL = lambda *a, **k: None  # noqa: E731
NAME = "Jockey und Trainer"
ALLE = ["gem_jockey", "gem_jockey_w", "gem_trainer", "gem_wechsel", "gem_form"]
RATING = {"zuwachs_je_tag": 0.0005, "start_varianz": 1.0, "mess_varianz": 0.8, "gamma": 0.0, "deckel": 20.0}
E = {**RATING, "schrumpfung_jockey": 5.0, "schrumpfung_trainer": 8.0}
ERGEBNIS = ["finish_pos", "rel_place", "won", "placed", "prize_won", "odds_final", "lengths_behind", "tr", "arr", "rtr",
            "ausgeritten"]


def historie(*rennen):
    """Je Rennen (Datum, [(Pferd, Längen zum Sieger, Jockey, Trainer)], weitere Spalten); Längen None = ohne Ergebnis."""
    return pd.DataFrame([
        {"race_id": f"r{k}", "date": pd.Timestamp(tag), "horse_id": p, "saddle_no": no + 1, "weight_kg": 55.0, "prize_eur": 12000,
         "conditions_age": "TROIS_ANS_ET_PLUS", "age": 4, "finish_pos": np.nan if l is None else no + 1,
         "lengths_behind": np.nan if l is None else float(l), "ausgeritten": False, "extern": False, "jockey_key": j,
         "trainer_key": t, **(mehr[0] if mehr else {})}
        for k, (tag, feld, *mehr) in enumerate(rennen) for no, (p, l, j, t) in enumerate(feld)])


def rechnen(h, e=E, heute=None):
    nie = pd.Series(False, index=h.index)
    return koennen.rechnen(h, pd.Series(True, index=h.index), nie if heute is None else heute, e)


def gezogen(staerken, zuteilen, jockeys, trainer=None, tage=240, seed=0, rausch=.8):
    """Zwei Rennen je Tag mit je zehn Pferden: Leistung = Pferd + Jockey + Trainer + Zufall. zuteilen(rng, Pferde nach Stärke
    aufsteigend, Jockeys) gibt je Pferd den Jockey."""
    rng, z = np.random.default_rng(seed), []
    namen, trainer = list(jockeys), trainer or {"T0": 0.0}
    stall = rng.choice(list(trainer), len(staerken))
    for t in range(tage):
        for c in range(2):
            ids = np.sort(rng.choice(len(staerken), 10, replace=False))
            wer = zuteilen(rng, ids, namen)
            y = (staerken[ids] + [jockeys[j] for j in wer] + [trainer[s] for s in stall[ids]] + rng.normal(0, np.sqrt(rausch), 10))
            pos = (-y).argsort().argsort() + 1
            z.append(pd.DataFrame({"race_id": f"{t:04d}R{c}", "date": pd.Timestamp("2025-01-01") + pd.Timedelta(days=t),
                                   "horse_id": [f"P{i}" for i in ids], "saddle_no": range(1, 11), "weight_kg": 55.0,
                                   "prize_eur": 12000, "conditions_age": "TROIS_ANS_ET_PLUS", "age": 4, "finish_pos": pos,
                                   "n_runners": 10, "rel_place": (10 - pos) / 9, "lengths_behind": (y.max() - y) ** 2,
                                   "ausgeritten": False, "jockey_key": wer, "trainer_key": stall[ids]}))
    return pd.concat(z, ignore_index=True)


def zufall(rng, ids, namen):
    return list(rng.choice(namen, len(ids), replace=False))


# ---- Rechnung ---------------------------------------------------------------------------------------------------------
def test_gute_pferde_machen_keinen_guten_jockey():
    """„Mittel“ sitzt meist auf dem besten Pferd des Feldes und kann nichts Besonderes, „Gut“ meist auf dem schlechtesten."""
    def zuteilen(rng, ids, namen):
        wer = zufall(rng, ids, [n for n in namen if n not in ("Gut", "Mittel")])
        for name, platz in (("Gut", 0), ("Mittel", 9)):
            frei = [k for k in range(10) if wer[k] not in ("Gut", "Mittel")]
            wer[platz if rng.random() < .8 and platz in frei else int(rng.choice(frei))] = name
        return wer
    h = gezogen(np.sort(np.random.default_rng(1).normal(0, 1, 120)), zuteilen,
                {"Gut": .7, "Mittel": 0.0, **{f"J{k}": 0.0 for k in range(14)}})
    platz = h.groupby("jockey_key")["rel_place"].mean()
    assert platz["Mittel"] > platz["Gut"] + .2                           # nach Ergebnissen sähe Mittel viel besser aus
    letzter = h["date"] == h["date"].max()
    aus = rechnen(h)[letzter].groupby(h["jockey_key"])["gem_jockey"].first()
    andere = aus.drop(["Gut", "Mittel"])
    assert aus["Gut"] > .25 and aus["Gut"] > andere.max() + .1
    assert aus["Mittel"] < .15 and abs(aus["Mittel"] - andere.mean()) < .15


def exakt(h, beginn, e):
    """Beiträge zum Monatsbeginn als gewöhnliche kleinste Quadrate mit einer Spalte je Rennen, Jockey und Trainer."""
    d = kalman.vorbereiten(h, pd.Series(False, index=h.index))
    rest = pd.Series(kalman.filtern(d, **RATING).rest[:, 0], index=d.index[d.lauf])
    alter = (pd.Timestamp(beginn) - h.loc[rest.index, "date"]).dt.days
    rest = rest[(alter > 0) & (alter <= 730)]
    w = .5 ** (alter[rest.index] / 365)
    Z = pd.concat([pd.get_dummies(h.loc[rest.index, c], dtype=float) for c in ("jockey_key", "trainer_key", "race_id")], axis=1)
    nj, nt = (h.loc[rest.index, c].nunique() for c in ("jockey_key", "trainer_key"))
    strafe = np.r_[[e["schrumpfung_jockey"]] * nj, [e["schrumpfung_trainer"]] * nt, [0.0] * (Z.shape[1] - nj - nt)]
    x = np.linalg.lstsq(np.vstack([Z.to_numpy() * np.sqrt(w.to_numpy())[:, None], np.diag(np.sqrt(strafe))]),
                        np.r_[rest * np.sqrt(w), np.zeros(len(strafe))], rcond=None)[0]
    return dict(zip(Z.columns, x)), rest, w.groupby(h["jockey_key"]).sum()


@pytest.fixture(scope="module")
def klein():
    """Gut zweieinhalb Jahre, jeden 20. Tag: Fenster und Gewichte greifen. Einzelne Jockeys und Trainer fehlen."""
    h = gezogen(np.random.default_rng(3).normal(0, 1, 40), zufall, {f"J{k}": (k - 6) / 10 for k in range(13)},
                {f"T{k}": k / 5 for k in range(4)}, tage=48)
    h["date"] = pd.Timestamp("2023-01-05") + (h["date"] - h["date"].min()) * 20
    rng = np.random.default_rng(4)
    for c in ("jockey_key", "trainer_key"):
        h[c] = h[c].astype(object).where(rng.random(len(h)) > .05, None)
    return h


def test_beitraege_wie_kleinste_quadrate(klein):
    aus = rechnen(klein)
    tag = klein["date"].max()
    x, rest, w = exakt(klein, tag.replace(day=1), E)
    assert (klein["date"] < tag - pd.Timedelta(days=760)).any()                 # ein Teil liegt vor dem Fenster
    z = klein[klein["date"] == tag]
    assert aus.loc[z.index, "gem_jockey"].tolist() == pytest.approx([x.get(j, 0.0) for j in z["jockey_key"]], abs=1e-9)
    assert aus.loc[z.index, "gem_trainer"].tolist() == pytest.approx([x.get(t, 0.0) for t in z["trainer_key"]], abs=1e-9)
    assert aus.loc[z.index, "gem_jockey_w"].tolist() == pytest.approx([w.get(j, 0.0) for j in z["jockey_key"]])
    for i, p in z["horse_id"].items():
        vor = klein[(klein["horse_id"] == p) & (klein["date"] < tag)]
        letzte = [rest[k] - x.get(vor.loc[k, "jockey_key"], 0.0) for k in vor.index[-3:]]
        assert aus.loc[i, "gem_form"] == pytest.approx(np.mean(letzte), abs=1e-9)
        assert aus.loc[i, "gem_wechsel"] == pytest.approx(
            x.get(z.loc[i, "jockey_key"], 0.0) - x[vor["jockey_key"].dropna().iloc[-1]], abs=1e-9)


def test_beitraege_gelten_ab_monatsbeginn_form_ab_dem_naechsten_tag():
    feld = [("A", 0, "J1", "T1"), ("B", 1, "J2", "T2"), ("C", 4, "J3", "T3")]
    aus = rechnen(historie(("2025-03-10", feld), ("2025-03-20", feld), ("2025-04-01", feld)))
    erst, selber_monat, danach = (aus.iloc[k:k + 3] for k in (0, 3, 6))
    for m in (erst, selber_monat):
        assert (m[["gem_jockey", "gem_jockey_w", "gem_trainer"]] == 0).all().all()
    assert erst[["gem_form", "gem_wechsel"]].isna().all().all()
    assert selber_monat["gem_form"].iloc[0] > 0 > selber_monat["gem_form"].iloc[2]
    assert danach["gem_jockey"].iloc[0] > 0 > danach["gem_jockey"].iloc[2] and (danach["gem_trainer"].iloc[0] > 0)
    assert danach["gem_jockey_w"].tolist() == pytest.approx([.5 ** (22 / 365) + .5 ** (12 / 365)] * 3)
    assert (danach["gem_wechsel"] == 0).all()                                   # derselbe Jockey


def test_unbekannte_haben_beitrag_und_gewicht_null():
    feld = [("A", 0, "J1", "T1"), ("B", 1, "J2", "T2"), ("C", 4, "J3", "T3")]
    h = historie(("2025-03-10", feld), ("2025-04-02", [("A", 0, "Neu", "Neu"), ("B", 1, None, None), ("N", 2, "J1", "T1")]))
    aus = rechnen(h)
    alt, neu = aus.iloc[5], aus.iloc[3:5]
    assert (neu[["gem_jockey", "gem_jockey_w", "gem_trainer"]] == 0).all().all()
    assert neu["gem_wechsel"].iloc[0] == pytest.approx(-alt["gem_jockey"]) and alt["gem_jockey"] > 0
    assert np.isnan(alt["gem_wechsel"]) and np.isnan(alt["gem_form"])            # Debütant mit bekanntem Jockey
    pd.testing.assert_frame_equal(rechnen(h.fillna({"jockey_key": "", "trainer_key": ""}).astype(
        {"jockey_key": "string", "trainer_key": "string"})), aus)                # leerer Name = unbekannt
    ohne = rechnen(h.drop(columns=["jockey_key", "trainer_key"]))
    assert (ohne[["gem_jockey", "gem_jockey_w", "gem_trainer"]] == 0).all().all() and ohne["gem_form"].iloc[3] > 0


def test_voriger_jockey_ist_der_letzte_bekannte():
    """Externe Läufe nennen keinen Jockey und werden übersprungen; ein Lauf ohne Längen zählt für den Jockey trotzdem."""
    feld = [("A", 0, "J1", "T1"), ("B", 1, "J2", "T2"), ("C", 4, "J3", "T3")]
    aus = rechnen(historie(("2025-03-10", feld), ("2025-03-15", [("A", None, "J3", "T1")]),
                           ("2025-03-20", [("A", 3, None, None)], {"extern": True}), ("2025-04-02", feld)))
    j1, j3 = aus["gem_jockey"].iloc[5], aus["gem_jockey"].iloc[7]
    assert aus["gem_wechsel"].iloc[5] == pytest.approx(j1 - j3) and j1 > j3
    assert aus["gem_jockey_w"].iloc[7] == pytest.approx(.5 ** (22 / 365))          # der Ritt ohne Längen wiegt nicht mit


def test_zeilenfolge_egal_und_ohne_gewertete_laeufe(klein):
    pd.testing.assert_frame_equal(rechnen(klein), rechnen(klein.sample(frac=1, random_state=1)).loc[klein.index],
                                  rtol=1e-9, atol=1e-9)
    leer = rechnen(historie(("2025-03-10", [("A", None, "J1", "T1")]), ("2025-04-10", [("A", None, "J2", "T1")])))
    assert (leer[["gem_jockey", "gem_jockey_w", "gem_trainer"]] == 0).all().all() and leer["gem_form"].isna().all()
    assert leer["gem_wechsel"].iloc[1] == 0


# ---- Einstellungen ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("effekt", [0.0, .6])
def test_schrumpfung_folgt_den_daten(effekt, monkeypatch):
    """Ohne Unterschiede gewinnt starke Schrumpfung, mit großen Unterschieden schwache – getrennt für Jockey und Trainer."""
    monkeypatch.setattr(kalman, "schaetzen", lambda *a: RATING)
    rng = np.random.default_rng(5)
    h = gezogen(rng.normal(0, 1, 120), zufall, {f"J{k}": effekt * rng.normal() for k in range(20)},
                {f"T{k}": 0.0 for k in range(20)})
    e = koennen.schaetzen(h, h["date"] >= "2025-03-01")
    assert set(e) == set(E) and json.loads(json.dumps(e)) == e and {k: e[k] for k in RATING} == RATING
    assert e["schrumpfung_trainer"] >= 300
    assert e["schrumpfung_jockey"] <= 30 if effekt else e["schrumpfung_jockey"] >= 300


def test_schrumpfung_sagt_den_folgemonat_am_besten_voraus(klein, monkeypatch):
    """Nachgerechnet über rechnen(): Die gewählte Schrumpfung hat den kleinsten Fehler auf den Läufen des Lern-Abschnitts."""
    monkeypatch.setattr(kalman, "schaetzen", lambda *a: RATING)
    monkeypatch.setattr(koennen, "SCHRUMPFUNG", (300.0, 30.0, 3.0))
    lern = (klein["date"] >= "2024-01-15") & (klein["date"] < "2025-03-01")
    d = kalman.vorbereiten(klein, pd.Series(False, index=klein.index))
    rest = pd.Series(kalman.filtern(d, **RATING).rest[:, 0], index=d.index[d.lauf])

    def fehler(j, t):
        m = rechnen(klein, {**RATING, "schrumpfung_jockey": j, "schrumpfung_trainer": t})
        u = (rest - m["gem_jockey"] - m["gem_trainer"])[lern]
        return ((u - u.groupby(klein["race_id"]).transform("mean")) ** 2).sum()
    alle = {(j, t): fehler(j, t) for j in koennen.SCHRUMPFUNG for t in koennen.SCHRUMPFUNG}
    e = koennen.schaetzen(klein, lern)
    assert (e["schrumpfung_jockey"], e["schrumpfung_trainer"]) == min(alle, key=alle.get)


# ---- Trainieren, laden, vorhersagen -----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def hist():
    """Letzter Tag: ein Feld mit zwei Debütanten, einer davon mit neuem Jockey und neuem Trainer, eines fast nur mit
    Debütanten; dazu Läufe ohne Längen und externe Läufe."""
    h = selftest._power_synth(tage=60)
    tag = h["date"] == h["date"].max()
    a, b = (h.index[tag & (h["race_id"] == r)] for r in sorted(h.loc[tag, "race_id"].unique())[:2])
    neu = [*a[:2], *b[:6]]
    h.loc[neu, "horse_id"] = [f"Neu{i}|S" for i in range(len(neu))]
    h.loc[a[0], ["jockey_key", "trainer_key"]] = "NEULING"
    rng = np.random.default_rng(1)
    # Jockeys frei zugeteilt statt nach Startnummer; rund ein Viertel bleibt unbekannt
    h["jockey_key"] = h["jockey_key"].where(h["jockey_key"].isna() | (h["jockey_key"] == "NEULING"),
                                            [f"J{k}" for k in rng.integers(0, 15, len(h))])
    h.loc[(h["finish_pos"] > 5) & (rng.random(len(h)) < .2), ["finish_pos", "lengths_behind", "rel_place"]] = np.nan
    weg = rng.choice(h["race_id"].unique()[:-3], 12, replace=False)
    h.loc[h["race_id"].isin(weg[:6]), "lengths_behind"] = np.nan
    h["extern"] = h["race_id"].isin(weg[6:])
    h.loc[h["extern"], "jockey_key"] = None
    return h


@pytest.fixture(scope="module")
def X(hist):
    return pm.merkmale(hist, duelle=False, abst=False, log=STILL)


def mitschreiben(mp):
    echt, aus = pm.feld_relativ, []
    mp.setattr(pm, "feld_relativ", lambda *a, **k: aus.append(echt(*a, **k)) or aus[-1])
    return aus


def trainieren(hist, X, base, **k):
    """Rückgabe: Bericht und die Merkmale, mit denen gelernt wurde."""
    with pytest.MonkeyPatch.context() as mp:
        aus = mitschreiben(mp)
        bericht = pm.trainieren(hist=hist, X=X, out=base / pm.MODELL_ORDNER, runden=25, art="regression", catboost=False, seeds=2,
                                aufwaermen=5, sieg_varianten=[("top3", 7)], params={"min_data_in_leaf": 10}, log=STILL, **k)
    return bericht, aus[0]


@pytest.fixture(scope="module")
def lauf(hist, X, tmp_path_factory):
    base = tmp_path_factory.mktemp("koennen")
    bericht, gelernt = trainieren(hist, X, base, historie=[NAME])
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
    pd.testing.assert_frame_equal(heute[ALLE], lauf["gelernt"].loc[heute.index, ALLE], rtol=1e-9, atol=1e-9)
    z = hist.loc[heute.index]
    neu, neuling = z["horse_id"].str.startswith("Neu"), z["jockey_key"] == "NEULING"
    assert neu.sum() == 8 and heute.loc[neu, ["gem_wechsel", "gem_form"]].isna().all().all()
    assert neuling.sum() == 1 and (heute.loc[neuling, ["gem_jockey", "gem_jockey_w", "gem_trainer"]] == 0).all().all()
    assert heute.loc[~neu, ["gem_wechsel", "gem_form"]].notna().all().all()
    for c in ALLE:
        assert heute[c].abs().max() > 0
    assert len(v) == len(heute) and all(np.isfinite(s["sieg"]) for s in v.values())


@pytest.mark.parametrize("tag", ["2025-04-01", "2025-04-16"])                        # Monatsbeginn und mitten im Monat
def test_kein_vorgriff(hist, X, lauf, tag):
    """Geänderte Ergebnisse am Renntag oder später ändern kein Merkmal dieses Tages."""
    e = lauf["bericht"]["historie"]
    anders, spaet = hist.copy(), hist["date"] >= tag
    rng = np.random.default_rng(2)
    for c in ("finish_pos", "lengths_behind", "rel_place", "ausgeritten"):
        anders.loc[spaet, c] = rng.permutation(anders.loc[spaet, c].to_numpy())
    a, b = (hm.ergaenzen(X, h, e)[ALLE] for h in (hist, anders))
    bis = (hist["date"] <= tag)[a.index]
    pd.testing.assert_frame_equal(a[bis], b[bis], rtol=0, atol=0)
    assert not a[~bis].equals(b[~bis])


def test_einstellungen_kommen_nur_vom_lern_abschnitt(hist, X, lauf, tmp_path):
    ab = pd.Timestamp(lauf["bericht"]["aufteilung"]["validieren"][:10])
    anders, spaet = hist.copy(), hist["date"] >= ab
    for c in ("lengths_behind", "jockey_key"):
        anders.loc[spaet, c] = anders.loc[spaet, c].to_numpy()[::-1]
    assert trainieren(anders, X, tmp_path, historie=[NAME])[0]["historie"] == lauf["bericht"]["historie"]


def test_modell_uebersteht_speichern_und_laden(hist, lauf, monkeypatch):
    meta = lauf["modell"]["meta"]
    assert set(ALLE) <= set(meta["spalten"]) and meta["historie"] == lauf["bericht"]["historie"]
    assert set(meta["historie"][NAME]["einstellungen"]) == set(E)
    for modul in (kalman, koennen):
        monkeypatch.setattr(modul, "schaetzen", lambda *a: pytest.fail("auf der Karte nicht schätzen"))
    m = {**lauf["modell"], "meta": json.loads(json.dumps(meta))}
    m["meta"]["historie"][NAME]["einstellungen"]["schrumpfung_jockey"] = 1e12           # es gilt die Meta-Datei
    assert karte(hist, m)[1]["gem_jockey"].abs().max() < 1e-6


def test_vorgabe_ist_abgeschaltet(hist, X, tmp_path, monkeypatch):
    monkeypatch.setitem(hm.GRUPPEN, NAME, hm.Gruppe(lambda *a: pytest.fail("nicht rechnen"), lambda *a: pytest.fail("nicht schätzen")))
    bericht, gelernt = trainieren(hist, X, tmp_path)
    assert hm.VORGABE == () and bericht["historie"] == {} and not any(c.startswith("gem_") for c in gelernt)
    assert not any(c.startswith("gem_") for c in karte(hist, pm.laden(tmp_path))[1])


def test_angemeldet_und_eine_gruppe_in_den_treibern():
    assert neuerungen.NEUERUNGEN[NAME] == neuerungen.Neuerung(historie=(NAME,))
    assert {pm._gruppe(c) for c in ALLE} == {"Jockey und Trainer (bei gleichem Pferd)"}

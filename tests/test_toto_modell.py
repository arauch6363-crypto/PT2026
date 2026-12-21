import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import toto
import toto_modell as tm
import toto_schatten as ts

START = date(2026, 12, 4)                                  # Freitag


def _rennen_tag(rng, tag: date, n_rennen: int = 5):
    """Ein Tag mit Toto-Datei, Karte und PMU-Ergebnis. Spätes Geld: Die Quote des Siegers fällt 5→2 min stärker."""
    toto_z, karte, laeufer, rennen = [], {}, [], []
    for r in range(1, n_rennen + 1):
        rid = f"{tag:%Y%m%d}R1C{r}"
        n = int(rng.integers(7, 12))
        staerke = rng.normal(0, 1, n)
        p = np.exp(staerke) / np.exp(staerke).sum()
        power = np.exp(staerke + rng.normal(0, 0.5, n))
        power /= power.sum()
        reihe, rest = [], list(range(n))                     # Plackett-Luce mit der wahren Siegchance
        while rest:
            w = p[rest] / p[rest].sum()
            k = rest[int(rng.choice(len(rest), p=w))]
            reihe.append(k)
            rest.remove(k)
        sieger = reihe[0]
        q60 = 0.85 / np.clip(power * 0.5 + p * 0.5, 0.01, None) * np.exp(rng.normal(0, 0.15, n))
        q5 = q60 * np.exp(rng.normal(0, 0.1, n))
        q2 = q5 * np.exp(rng.normal(0, 0.05, n))
        q2[sieger] = q5[sieger] * 0.85                       # Signal für Modell 1
        eq = q2 * np.exp(rng.normal(0.03, 0.1, n))
        eq[sieger] = q2[sieger] * 0.92
        for i in range(n):
            for m, q in ((60, q60[i]), (30, q60[i]), (15, q5[i]), (5, q5[i]), (2, q2[i])):
                toto_z.append({"race_id": rid, "saddle_no": i + 1, "statut": "PARTANT", "minuten_soll": m,
                               "toto_quote": round(float(max(q, 1.1)), 1), "tendenz": 0.0, "grosse_prise": "False"})
            laeufer.append({"race_id": rid, "saddle_no": i + 1, "horse": f"P{i + 1}",
                            "finish_pos": reihe.index(i) + 1, "odds_final": round(float(max(eq[i], 1.1)), 1),
                            "status": "PARTANT", "incident": None})
        rennen.append({"race_id": rid, "finish_order": " - ".join(str(k + 1) for k in reihe)})
        karte[rid] = {"race_id": rid, "reunion": 1, "race_no": r, "course": "PAU", "time": f"{12 + r}:00",
                      "runners": [{"no": i + 1, "power": {"sieg": round(float(power[i]), 4),
                                                          "sieg_blind": round(float(power[i]), 4), "wert": 1.0},
                                   "fk": {"sieg": round(float(q60[i] * 1.2), 1)}} for i in range(n)]}
    return toto_z, karte, laeufer, rennen


def ablage(tmp_path, tage: int, seed: int = 1, n_rennen: int = 5):
    rng = np.random.default_rng(seed)
    for d in range(tage):
        tag = START + timedelta(days=d)
        t, k, lf, rn = _rennen_tag(rng, tag, n_rennen)
        toto.datei(tmp_path, tag).parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(t).to_csv(toto.datei(tmp_path, tag), index=False)
        rc = tmp_path / "racecards"
        rc.mkdir(exist_ok=True)
        (rc / f"racecard_{tag:%Y%m%d}_daten.json").write_text(json.dumps({"races": k}), encoding="utf-8")
        for name, z in (("pmu_runners", lf), ("pmu_races", rn)):
            p = tmp_path / "parquet" / name
            p.mkdir(parents=True, exist_ok=True)
            pd.DataFrame(z).to_parquet(p / f"{tag:%Y%m%d}.parquet")
    return tmp_path


# ---------------------------------------------------------------- Daten und Stufen
def test_tag_daten_merkmale_mit_platz_endquote_und_sieg(tmp_path):
    ablage(tmp_path, 1)
    df = tm.tag_daten(tmp_path, START)
    assert df["race_id"].nunique() == 5
    assert (df.groupby("race_id")["sieg"].sum() == 1).all()
    assert df["endquote"].notna().all() and df["pos"].notna().all()
    assert {"p_power", "p_modell", "p_quelle", "bew_5_2", "fall_125", "toto_2"} <= set(df.columns)


def test_tag_daten_ohne_nichtstarter_und_ohne_unabgerechnete_rennen(tmp_path):
    ablage(tmp_path, 1)
    p = tmp_path / "parquet" / "pmu_runners" / f"{START:%Y%m%d}.parquet"
    lf = pd.read_parquet(p)
    rid1 = f"{START:%Y%m%d}R1C1"
    lf.loc[(lf["race_id"] == rid1) & (lf["saddle_no"] == 1), "status"] = "NON_PARTANT"
    lf.to_parquet(p)
    pr = tmp_path / "parquet" / "pmu_races" / f"{START:%Y%m%d}.parquet"
    rn = pd.read_parquet(pr)
    rn.loc[rn["race_id"] == f"{START:%Y%m%d}R1C2", "finish_order"] = None
    rn.to_parquet(pr)
    df = tm.tag_daten(tmp_path, START)
    assert 1 not in set(df.loc[df["race_id"] == rid1, "no"])
    assert f"{START:%Y%m%d}R1C2" not in set(df["race_id"])


def test_stufen_rang_logit_mit_totem_rennen():
    df = pd.DataFrame({"race_id": "R", "no": [1, 2, 3, 4, 5], "pos": [1, 1, 3, 4, None]})
    s = tm.stufen(df)
    st1 = s[s["_g"] == "R#1"]
    assert list(st1["_y"]) == [0.5, 0.5, 0, 0, 0]               # totes Rennen: Ereignis geteilt
    assert "R#2" not in set(s["_g"])                             # kein Zweiter → Stufe entfällt
    st3 = s[s["_g"] == "R#3"]
    assert list(st3["no"]) == [3, 4, 5] and list(st3["_y"]) == [1, 0, 0]
    assert list(st3["_w"].unique()) == [0.25]
    assert tm.stufen(df, (1.0, 0.0, 0.0))["_g"].unique().tolist() == ["R#1"]


def test_stufen_lambda_je_stufe():
    df = pd.DataFrame({"race_id": "R", "no": [1, 2, 3, 4, 5], "pos": [1, 2, 3, 4, 5]})
    s = tm.stufen(df)
    assert [s.loc[s["_g"] == f"R#{k}", "_lam"].iloc[0] for k in (1, 2, 3)] == list(tm.STUFEN_LAMBDA)
    assert tm.STUFEN_LAMBDA[0] == 1.0 and tm.STUFEN_LAMBDA[1] < 1.0       # Harville überschätzt Favoriten (Q65)
    s = tm.stufen(df, lam=[0.9, 0.7])                         # λ_1 immer 1, fehlende Stufen: letzter Wert
    assert [s.loc[s["_g"] == f"R#{k}", "_lam"].iloc[0] for k in (1, 2, 3)] == [1.0, 0.7, 0.7]


def test_rang_logit_mit_lambda_trifft_gewicht_der_siegchance():
    """Einlauf wie im Einlauf-Modell: Platz k ∝ p^λ_k mit λ_2 = λ_3 = 0,6. Mit λ trifft das Rang-Logit das wahre
    Gewicht der Siegchance; ohne λ (Harville) zieht es die Plätze 2 und 3 zu flach nach unten (Q65)."""
    rng = np.random.default_rng(5)
    lam, wahr, zeilen = (1.0, 0.6, 0.6), 0.7, []
    for r in range(2500):
        x = rng.normal(0, 1, 8)
        p = np.exp(wahr * x) / np.exp(wahr * x).sum()
        rest, pos = list(range(8)), np.full(8, np.nan)
        for k in range(3):
            w = p[rest] ** lam[k] / (p[rest] ** lam[k]).sum()
            j = rest[int(rng.choice(len(rest), p=w))]
            pos[j] = k + 1
            rest.remove(j)
        zeilen.append(pd.DataFrame({"race_id": f"R{r}", "no": range(8), "pos": pos, "x": x,
                                    "l_power": np.log(1 / 8)}))
    df = pd.concat(zeilen, ignore_index=True)
    gew = (1.0, 1.0, 1.0)
    s = tm.stufen(df, gew, lam)
    b, se = tm._stufen_clogit(s, s[["x"]].to_numpy(), 0.0)
    assert b[0] == pytest.approx(wahr, abs=3 * se[0])
    s1 = tm.stufen(df, gew, (1.0, 1.0, 1.0))
    b1, _ = tm._stufen_clogit(s1, s1[["x"]].to_numpy(), 0.0)
    assert b1[0] < wahr - 3 * se[0]                              # Harville: Gewicht zu klein, Siegchance zu flach


def test_clogit_findet_bekanntes_gewicht():
    rng = np.random.default_rng(3)
    off, F, y, g = [], [], [], []
    for r in range(3000):
        x = rng.normal(0, 1, 8)
        p0 = np.full(8, 1 / 8)
        p = p0 * np.exp(0.7 * x)
        p /= p.sum()
        k = rng.choice(8, p=p)
        off += list(np.log(p0)); F += list(x); y += [int(i == k) for i in range(8)]; g += [r] * 8
    b, se = tm._clogit(np.array(off), np.array(F)[:, None], np.array(y, float), np.array(g), np.ones(len(g)), 0.0)
    assert b[0] == pytest.approx(0.7, abs=3 * se[0])
    b_str, _ = tm._clogit(np.array(off), np.array(F)[:, None], np.array(y, float), np.array(g), np.ones(len(g)), 1e6)
    assert abs(b_str[0]) < 0.01                                  # starke Strafe: zurück zum Platzhalter


# ---------------------------------------------------------------- Training und Versionen
def test_faellig_erstes_training_nach_7_tagen_dann_montags(tmp_path):
    assert tm.faellig(tmp_path, START)[0] is False               # keine Daten
    ablage(tmp_path, 3)
    ok, grund = tm.faellig(tmp_path, START + timedelta(days=6))
    assert not ok and "11.12.2026" in grund
    assert tm.faellig(tmp_path, START + timedelta(days=7)) == (True, "erstes Training")


def test_trainieren_schreibt_version_und_montagsregel(tmp_path):
    ablage(tmp_path, 8)
    heute = START + timedelta(days=8)                           # Samstag, 12.12.
    erg = tm.trainieren(tmp_path, heute, log=lambda *_: None)
    assert erg["version"] == 1 and erg["tage"] == 8
    assert tm.versionen(tmp_path) == [1]
    m1, m2 = tm.laden(tmp_path)
    assert m1["version"] == m2["version"] == 1
    assert m1["strafe_art"] == "fest" and m1["strafe"] == tm.M1_STRAFE and m2["strafe"] == tm.M2_STRAFE
    assert set(m1["koeffizienten"]) == set(tm.M1_MERKMALE) and set(m2["koeffizienten"]) == set(tm.M2_MERKMALE)
    assert {"markt", "power", "markt_se", "power_se"} == set(m1["anker"])          # ab v4: Anker Markt + Power
    assert "modell_alt" in m1["pruefung"]["modell_1"]["log_loss"] and "gegen_alt" in m1["pruefung"]["modell_1"]
    assert m1["stufen_gewichte"] == [1.0, 0.5, 0.25]
    assert m1["stufen_lambda"] == list(tm.STUFEN_LAMBDA)          # ohne Einlauf-Datei: Vorgabe (Q65)
    assert "lambda_gegen_harville" in m1["pruefung"]["modell_1"]
    assert "harville" in m1["pruefung"]["modell_1"]["log_loss"]
    assert m1["ereignisse"] > m1["rennen"]                       # Plätze 2 und 3 zählen mit (Q59)
    assert 0.5 < m2["sieger_abschlag"] < 1.5
    assert m1["pruefung"]["modell_1"]["rennen"] > 0              # rollierend ab der zweiten Woche
    assert "log_loss" in m1["pruefung"]["modell_1"] and "fehler_sieger" in m1["pruefung"]["modell_2"]
    assert set(m1["geraden"]) == set(tm.GERADEN)
    assert "log_endquote_zu_toto_2" in m1["diagnose"]
    assert tm.faellig(tmp_path, heute) == (False, "heute schon trainiert (v1)")
    assert tm.faellig(tmp_path, heute + timedelta(days=1))[0] is False      # Sonntag
    assert tm.faellig(tmp_path, heute + timedelta(days=2)) == (True, "Montag")
    assert "Toto-Training v1 fertig" in tm.kurz(erg)


def test_trainieren_lernt_spaetes_geld(tmp_path):
    ablage(tmp_path, 14, n_rennen=8)
    tm.trainieren(tmp_path, START + timedelta(days=14), log=lambda *_: None)
    m1, _ = tm.laden(tmp_path)
    assert m1["koeffizienten"]["bew_5_2_rel"] < 0                # fallende Quote 5→2 min: öfter Sieger


def test_trainieren_mit_kreuzvalidierung_ab_6_wochen(tmp_path, monkeypatch):
    monkeypatch.setattr(tm, "CV_AB_TAGE", 10)
    monkeypatch.setattr(tm, "CV_FAKTOREN", (0.5, 2.0))
    ablage(tmp_path, 12, n_rennen=3)
    erg = tm.trainieren(tmp_path, START + timedelta(days=12), log=lambda *_: None)
    m1, m2 = tm.laden(tmp_path)
    assert erg["strafe_art"] == "kreuzvalidierung"
    assert m1["strafe"] in (25.0, 100.0) and m2["strafe"] in (250.0, 1000.0)
    assert set(m1["kreuzvalidierung"]["gitter"]) == {"0.5", "2.0"}


def test_zeitlimit_bricht_ab_und_schreibt_nichts(tmp_path):
    ablage(tmp_path, 8)
    t0 = datetime(2026, 12, 14, 9, 0)
    uhr = iter([t0 + timedelta(minutes=k) for k in range(0, 100, 20)])
    with pytest.raises(tm.Zeitlimit):
        tm.trainieren(tmp_path, START + timedelta(days=8), frist=t0 + timedelta(minutes=10), uhr=lambda: next(uhr),
                      log=lambda *_: None)
    assert tm.versionen(tmp_path) == []


def test_ohne_daten_fehler(tmp_path):
    with pytest.raises(ValueError):
        tm.trainieren(tmp_path, START, log=lambda *_: None)


def test_neue_version_zaehlt_hoch(tmp_path):
    ablage(tmp_path, 8)
    tm.trainieren(tmp_path, START + timedelta(days=8), log=lambda *_: None)
    tm.trainieren(tmp_path, START + timedelta(days=10), log=lambda *_: None)
    assert tm.versionen(tmp_path) == [1, 2]
    assert tm.laden(tmp_path)[0]["version"] == 2
    assert tm.laden(tmp_path, 1)[0]["trainiert_am"] == str(START + timedelta(days=8))


# ---------------------------------------------------------------- Vorhersage und Schattenmodus
def _mk(tmp_path, tag):
    verlauf = pd.read_csv(toto.datei(tmp_path, tag))
    daten = json.loads((tmp_path / "racecards" / f"racecard_{tag:%Y%m%d}_daten.json").read_text())
    rid = f"{tag:%Y%m%d}R1C1"
    return ts.merkmale(verlauf, daten["races"][rid])


def test_vorhersage_summen_je_rennen(tmp_path):
    ablage(tmp_path, 9)
    tm.trainieren(tmp_path, START + timedelta(days=8), log=lambda *_: None)
    m1, m2 = tm.laden(tmp_path)
    mk = _mk(tmp_path, START + timedelta(days=8))
    p = tm.markt_siegchance(m1, mk)
    assert p.sum() == pytest.approx(1.0)
    eq = tm.endquote_prognose(m2, mk)
    assert (1 / eq).sum() == pytest.approx((1 / mk["toto_2"]).sum())     # je Rennen normiert (Q47)


def test_bewerten_mit_modell_schreibt_version_abschlag_und_relative_kennzeichen(tmp_path):
    ablage(tmp_path, 9)
    tm.trainieren(tmp_path, START + timedelta(days=8), log=lambda *_: None)
    modell = tm.laden(tmp_path)
    b = ts.bewerten(_mk(tmp_path, START + timedelta(days=8)), modell)
    assert (b["modell_version"] == "v1").all()
    assert (b["sieger_abschlag"] == modell[1]["sieger_abschlag"]).all()
    assert b["toto_value"].to_numpy() == pytest.approx(
        (b["markt_siegchance"] * b["endquote_prognose"] * b["sieger_abschlag"] - 1).to_numpy())
    assert {"fall_125_rel", "fall_160_rel", "fall_125", "p_modell"} <= set(b.columns)


def test_rennen_schatten_nimmt_juengste_version(tmp_path):
    ablage(tmp_path, 9)
    tag = START + timedelta(days=8)
    tm.trainieren(tmp_path, tag, log=lambda *_: None)
    daten = json.loads((tmp_path / "racecards" / f"racecard_{tag:%Y%m%d}_daten.json").read_text())
    n = ts.rennen_schatten(tmp_path, tag, f"{tag:%Y%m%d}R1C1", daten)
    s = pd.read_csv(ts.datei(tmp_path, tag))
    assert n == len(s) > 0 and (s["modell_version"] == "v1").all()
    assert s["markt_siegchance"].sum() == pytest.approx(1.0, abs=1e-3)


def test_kaputte_modelldatei_platzhalter(tmp_path):
    d = tm.ordner(tmp_path)
    d.mkdir(parents=True)
    (d / "m1_v1.json").write_text("{kaputt")
    (d / "m2_v1.json").write_text("{}")
    with pytest.warns(UserWarning):
        assert tm.laden_oder_platzhalter(tmp_path) is None


def test_merkmale_p_modell_je_rennen_normiert():
    v = pd.DataFrame([{"race_id": "R", "saddle_no": n, "statut": "PARTANT", "minuten_soll": 2, "toto_quote": q}
                      for n, q in ((1, 2.0), (2, 3.0))])
    r = {"race_id": "R", "runners": [{"no": 1, "power": {"sieg": 0.6, "sieg_blind": 0.5}},
                                     {"no": 2, "power": {"sieg": 0.2, "sieg_blind": 0.5}}]}
    m = ts.merkmale(v, r)
    assert list(m["p_modell"]) == pytest.approx([0.75, 0.25])
    g = tm.grund(m)
    assert list(g["l_schicht"]) == pytest.approx([math.log(0.75 / 0.5), math.log(0.25 / 0.5)])


# ---------------------------------------------------------------- Prüfung: wirkt ein Merkmal geradlinig?
def _s1_mit_schwelle(rng, n_rennen=400, n=8):
    """Modell-1-Vorhersagen ohne bew_5_2_rel; in Wahrheit gewinnt nur die stärkste Bewegung deutlich öfter."""
    zeilen = []
    for r in range(n_rennen):
        x = rng.normal(0, 1, n)
        wahr = np.exp(np.where(x > 0.85, 1.2, 0.0))
        wahr /= wahr.sum()
        s = int(rng.choice(n, p=wahr))
        for i in range(n):
            z = {c: 0.0 for c in tm.M1_MERKMALE}
            z.update(bew_5_2_rel=x[i], race_id=f"R{r}", sieg=int(i == s), p=1 / n, l_toto=math.log(n))
            zeilen.append(z)
    return pd.DataFrame(zeilen)


def test_geradlinig_findet_schwelle_in_oberster_stufe():
    s1 = _s1_mit_schwelle(np.random.default_rng(3))
    g = tm.geradlinig(s1, pd.DataFrame())
    tab = g["modell_1"]["bew_5_2_rel"]["alle"]
    assert len(tab) == tm.GERADLINIG_STUFEN
    assert tab[-1]["ae"] > 1.5 and tab[-1]["z"] >= tm.GERADLINIG_Z
    assert all(z["ae"] < 1.1 for z in tab[:3])
    assert any("bew_5_2_rel [alle] 5:" in a for a in g["auffaellig"])
    assert sum(z["sieger"] for z in tab) == 400                   # jede Zeile genau einer Stufe zugeordnet


def test_geradlinig_ohne_muster_nichts_auffaellig():
    rng = np.random.default_rng(4)
    s1 = _s1_mit_schwelle(rng)
    s1["bew_5_2_rel"] = rng.normal(0, 1, len(s1))                  # Merkmal ohne Zusammenhang mit dem Sieg
    assert not [a for a in tm.geradlinig(s1, pd.DataFrame())["auffaellig"] if "bew_5_2_rel" in a]


def test_geradlinig_modell_2_und_kennzeichen_als_eigene_stufen():
    rng = np.random.default_rng(5)
    n = 3000
    p2 = pd.DataFrame({c: rng.normal(0, 1, n) for c in tm.M2_MERKMALE})
    p2["grosse_prise"] = (rng.random(n) < 0.3).astype(float)
    p2["l_toto"] = np.log(rng.uniform(1.5, 30, n))
    p2["prog"] = np.exp(p2["l_toto"])
    p2["eq"] = p2["prog"] * np.exp(rng.normal(0, 0.1, n) - 0.3 * p2["grosse_prise"])   # große Prise: Quote fällt
    p2["sieg"] = 0
    g = tm.geradlinig(pd.DataFrame(), p2)
    tab = g["modell_2"]["grosse_prise"]["alle"]
    assert [z["stufe"] for z in tab] == ["0", "1"]
    assert tab[1]["faktor"] < 0.8 and tab[1]["z"] <= -tm.GERADLINIG_Z
    assert any(a.startswith("M2 grosse_prise [alle] 1:") for a in g["auffaellig"])
    assert "M2 grosse_prise [alle]" in tm.geradlinig_text(g, "grosse_prise")


def test_trainieren_legt_geradlinig_ab(tmp_path):
    ablage(tmp_path, 14)
    erg = tm.trainieren(tmp_path, START + timedelta(days=14), log=lambda *_: None)
    m1, m2 = tm.laden(tmp_path)
    assert "bew_5_2_rel" in erg["geradlinig"]["modell_1"]
    assert "modell_1" in m1["geradlinig"] and "modell_2" not in m1["geradlinig"]
    assert "modell_2" in m2["geradlinig"] and "modell_1" not in m2["geradlinig"]
    assert all(a.startswith("M2 ") for a in m2["geradlinig"]["auffaellig"])
    assert "Auffällig:" in tm.geradlinig_text(erg["geradlinig"])


def test_geradlinig_kleine_stufen_nicht_auffaellig():
    rng = np.random.default_rng(6)
    p2 = pd.DataFrame({c: rng.normal(0, 1, 400) for c in tm.M2_MERKMALE})
    p2["grosse_prise"] = 0.0
    p2.loc[:2, "grosse_prise"] = 1.0                                # nur 3 Starter in Stufe „1“ …
    p2["l_toto"] = np.log(rng.uniform(5, 30, 400))
    p2["prog"] = np.exp(p2["l_toto"])
    p2["eq"] = p2["prog"] * np.exp(rng.normal(0, 0.05, 400))
    p2.loc[:2, "eq"] = p2.loc[:2, "prog"] * np.array([1.9, 2.0, 2.1])   # … mit riesigem Ausschlag
    p2["sieg"] = 0
    g = tm.geradlinig(pd.DataFrame(), p2)
    stufe1 = g["modell_2"]["grosse_prise"]["alle"][1]
    assert stufe1["starter"] == 3 and stufe1["z"] >= tm.GERADLINIG_Z    # in der Tabelle sichtbar …
    assert not any(a.startswith("M2 grosse_prise") for a in g["auffaellig"])   # … aber nicht auffällig


def test_anteile_summe_eins_und_trainingsbericht(tmp_path):
    a = tm.anteile({"gleich": 2.5, "power": 2.1, "karte": 2.05, "modell": 2.0})
    assert a["gesamt"] == 0.5 and a["power"] == 0.8 and a["value_faktor_schichten"] == 0.1
    assert a["power"] + a["value_faktor_schichten"] + a["markt_verlauf"] == pytest.approx(1.0)
    assert tm.anteile({"gleich": 2.0, "power": 2.1, "karte": 2.1, "modell": 2.0}) is None   # kein Gewinn
    assert tm.anteile({"modell": 2.0}) is None                                             # alte Version
    ablage(tmp_path, 14)
    erg = tm.trainieren(tmp_path, START + timedelta(days=14), log=lambda *_: None)
    p1 = erg["pruefung"]["modell_1"]
    assert {"gleich", "karte"} <= set(p1["log_loss"]) and p1["log_loss"]["gleich"] > p1["log_loss"]["power"]
    assert p1["anteile"]["power"] > 0
    assert "markt_power" in p1["log_loss"] and p1["anteile_markt_zuerst_rennen"] > 0          # Gegenrechnung (Q67)
    am = p1["anteile_markt_zuerst"]
    assert am["markt"] + am["power_ueber_markt"] + am["modell_1_darueber"] == pytest.approx(1.0, abs=0.002)
    assert {"differenz", "z"} <= set(p1["power_ueber_markt"]) and {"differenz", "z"} <= set(p1["gegen_markt_power"])
    m1, _ = tm.laden(tmp_path)
    assert {"markt", "power", "markt_se", "power_se", "rennen", "log_loss"} <= set(m1["diagnose"]["markt_power"])


def test_anteile_markt_zuerst():
    a = tm.anteile_markt_zuerst({"gleich": 2.5, "markt_2": 2.1, "markt_power": 2.05, "modell": 2.0})
    assert a == {"gesamt": 0.5, "markt": 0.8, "power_ueber_markt": 0.1, "modell_1_darueber": 0.1}
    assert tm.anteile_markt_zuerst({"gleich": 2.5, "markt_2": 2.1, "markt_power": float("nan"), "modell": 2.0}) is None
    assert tm.anteile_markt_zuerst({"gleich": 2.5, "markt_2": 2.1, "modell": 2.0}) is None   # ältere Version


def test_markt_power_findet_die_gewichte():
    """Sieger aus Softmax(0,6 · log Markt + 0,5 · log Power): das Vergleichsmodell findet beide Gewichte; Rennen mit
    fehlender Toto-Quote fallen heraus."""
    rng = np.random.default_rng(11)
    zeilen = []
    for r in range(1500):
        n = int(rng.integers(6, 14))
        a, b = rng.normal(0, 1, n), rng.normal(0, 1, n)
        lm = a - np.log(np.exp(a).sum())                       # log Markt-Siegchance
        pp = np.exp(0.7 * a + b)
        lp = np.log(pp / pp.sum())                             # log Power-Siegchance, mit dem Markt verknüpft
        eta = 0.6 * lm + 0.5 * lp
        sieger = int(rng.choice(n, p=np.exp(eta) / np.exp(eta).sum()))
        q = 1 / np.exp(lm)
        for i in range(n):
            zeilen.append({"race_id": f"R{r}", "sieg": int(i == sieger), "l_power": lp[i],
                           f"toto_{tm.LETZTE}": q[i] if not (r == 0 and i == 0) else np.nan})
    w = tm.markt_power_anpassen(pd.DataFrame(zeilen))
    assert w["rennen"] == 1499
    assert abs(w["markt"] - 0.6) < 3 * w["markt_se"] and abs(w["power"] - 0.5) < 3 * w["power_se"]
    assert w["markt_se"] < 0.15 and w["power_se"] < 0.15
    assert tm.markt_power_anpassen(pd.DataFrame(zeilen[:5])) is None                       # weniger als 2 Rennen


# ------------------------------------------------------------ Modell 2: nichtlineare Glieder (ab v4)
def test_kurve_werte():
    df = pd.DataFrame({"l_toto": [tm.L_TOTO_MITTE, tm.L_TOTO_MITTE + 1, np.nan], "bew_5_2_rel": [-0.2, 0.3, np.nan],
                       "marktanteil": [0.1, 0.0, np.nan], "fav_rang": [3, 10, np.nan]})
    k = tm.kurve(df)
    assert list(k["l_toto_q"][:2]) == pytest.approx([0.0, 1.0])
    assert list(k["bew_5_2_neg"][:2]) == pytest.approx([-0.2, 0.0])          # nur fallende Quote
    assert k["l_marktanteil"][0] == pytest.approx(math.log(0.1)) and np.isnan(k["l_marktanteil"][1])
    assert list(k["fav_rang_hinten"][:2]) == pytest.approx([0.0, 10 - tm.FAV_RANG_KNICK])
    assert k[tm.M2_KURVE].iloc[2].isna().all()                              # fehlt: bleibt fehlend (= Mittelwert)
    assert tm.M2_MERKMALE == tm.M2_LINEAR + tm.M2_KURVE


def _m2_daten(rng, rennen: int, kruemmung: float = 0.15) -> pd.DataFrame:
    """Starter, deren Endquote bei großen Außenseitern und Favoriten (Krümmung in log Toto 2 min) steigt."""
    zeilen = []
    for r in range(rennen):
        n = 12
        q2 = np.exp(rng.uniform(0.4, 4.5, n))
        eq = q2 * np.exp(kruemmung * (np.log(q2) - tm.L_TOTO_MITTE) ** 2 + rng.normal(0, 0.05, n))
        eq *= (1 / eq).sum() / (1 / q2).sum()                 # Buch wie 2 min vorher (die Prognose wird so normiert)
        sieger = int(rng.integers(n))
        for i in range(n):
            zeilen.append({"race_id": f"R{r}", "toto_2": q2[i], "endquote": eq[i], "sieg": int(i == sieger),
                           "p_power": 1 / n, "fk_toto_2": np.nan, "bew_60_30": 0.0, "bew_30_15": 0.0,
                           "bew_15_5": 0.0, "bew_5_2": 0.0, "marktanteil": (1 / q2[i]) / (1 / q2).sum(),
                           "fav_rang": int((q2 < q2[i]).sum()) + 1, "n": n, "start_min": 900.0, "grosse_prise": 0.0,
                           "fehlt_60": 0.0, "fehlt_30": 0.0, "fehlt_15": 0.0, "fehlt_5": 0.0})
    return tm.grund(pd.DataFrame(zeilen))


def test_m2_mit_kurve_trifft_gekruemmte_endquote_besser():
    rng = np.random.default_rng(11)
    lern, test = _m2_daten(rng, 120), _m2_daten(rng, 60)
    g = tm.geraden(lern)
    fehler = {}
    for name, merkmale in (("kurve", None), ("linear", tm.M2_LINEAR)):
        m2 = tm.m2_anpassen(lern, g, tm.M2_STRAFE, merkmale)
        fehler[name] = float(np.abs(np.log(test["endquote"] / tm._m2_vorhersage(m2, test))).mean())
    m2 = tm.m2_anpassen(lern, g)
    assert m2["merkmale"] == tm.M2_MERKMALE and m2["koeffizienten"]["l_toto_q"] > 0
    assert fehler["kurve"] < 0.8 * fehler["linear"], fehler


def test_trainieren_vergleicht_mit_geradlinigem_modell_2(tmp_path):
    ablage(tmp_path, 14)
    erg = tm.trainieren(tmp_path, START + timedelta(days=14), log=lambda *_: None)
    p2 = erg["pruefung"]["modell_2"]
    assert "linear" in p2["fehler_alle"] and "linear" in p2["fehler_sieger"]
    assert p2["gegen_linear_alle"]["n"] == p2["starter"] and "gegen_linear_sieger" in p2
    assert "M2 − geradlinig" in tm.kurz(erg)
    _, m2 = tm.laden(tmp_path)
    assert set(tm.M2_KURVE) <= set(m2["koeffizienten"])


def test_alte_version_ohne_kurve_rechnet_weiter(tmp_path):
    """Modelldateien bis v3 kennen nur M2_LINEAR; die Prognose nimmt die Merkmale aus der Datei."""
    rng = np.random.default_rng(12)
    d = _m2_daten(rng, 30)
    alt = tm.m2_anpassen(d, tm.geraden(d), tm.M2_STRAFE, tm.M2_LINEAR)
    assert alt["merkmale"] == tm.M2_LINEAR
    p = tm._m2_vorhersage(alt, d)
    assert np.isfinite(p).all() and len(p) == len(d)


# ------------------------------------------------------------ Prüfung je Testwoche
def test_pruefung_je_woche(tmp_path):
    ablage(tmp_path, 21)
    erg = tm.trainieren(tmp_path, START + timedelta(days=21), log=lambda *_: None)
    W = erg["pruefung"]["je_woche"]
    assert [z["woche"][:10] for z in W] == ["2026-12-07", "2026-12-14", "2026-12-21"]   # ab der zweiten Woche
    assert [z["m1"]["lern_tage"] for z in W] == [3, 10, 17]                             # nur die Tage davor
    assert W[0]["m1"]["lern_rennen"] < W[1]["m1"]["lern_rennen"] < W[2]["m1"]["lern_rennen"]
    assert sum(z["m1"]["rennen"] for z in W) == erg["pruefung"]["modell_1"]["rennen"]
    assert sum(z["m2"]["starter"] for z in W) == erg["pruefung"]["modell_2"]["starter"]
    assert set(W[0]["m1"]["log_loss"]) == set(tm.WOCHE_LL) and "differenz" in W[0]["m1"]["gegen_power"]
    assert {"modell", "linear", "platzhalter"} <= set(W[0]["m2"]["fehler_alle"])
    assert "differenz" in W[0]["m1"]["gegen_markt_power"] and W[0]["m1"]["log_loss"]["modell_alt"] > 0
    txt = tm.je_woche_text(W)
    assert "2026-12-14/2026-12-20" in txt and "10 T" in txt and "Modell 2" in txt and "M1 alt" in txt
    # ohne zu schreiben dasselbe, auch sofort aus den Daten (Befehl „wochen“)
    jetzt = tm.wochen_jetzt(tmp_path, START + timedelta(days=21), log=lambda *_: None)
    assert [z["m1"]["lern_rennen"] for z in jetzt] == [z["m1"]["lern_rennen"] for z in W]
    assert tm.versionen(tmp_path) == [1]


def test_dashboard_zeigt_wochen():
    t = (Path(tm.__file__).with_name("value_dashboard_template.html")).read_text(encoding="utf-8")
    assert "function totoWochen(v)" in t and "totoWochen(vs[vs.length - 1])" in t
    assert "l.modell_alt" in t and "z.m1.gegen_markt_power" in t and "a.m1_anker" in t


# ------------------------------------------------------------ Modell 1 mit Anker „Markt + Power“ (ab v4)
def _grund(tmp_path, tage=14, n_rennen=8):
    ablage(tmp_path, tage, n_rennen=n_rennen)
    return tm.grund(tm.daten(tmp_path, START + timedelta(days=tage), log=lambda *_: None))


def test_m1_ohne_merkmale_ist_markt_power(tmp_path):
    """Mit riesiger Strafe auf den Merkmalen und nur dem Sieger ist Modell 1 genau das Vergleichsmodell
    „Markt + Power“: dieselben Gewichte, dieselbe Siegchance."""
    df = _grund(tmp_path)
    m1 = tm.m1_anpassen(df, tm.geraden(df), 1e9, gewichte=(1.0, 0.0, 0.0))
    mp = tm.markt_power_anpassen(df)
    assert m1["merkmale"] == tm.M1_MERKMALE and m1["rennen"] == mp["rennen"]
    assert abs(m1["anker"]["markt"] - mp["markt"]) < 2e-3 and abs(m1["anker"]["power"] - mp["power"]) < 2e-3
    assert max(abs(v) for v in m1["koeffizienten"].values()) < 1e-4
    d = tm._markt_power_rennen(df)
    assert np.allclose(tm._m1_vorhersage(m1, d), tm._markt_power_vorhersage(mp, d), atol=1e-3)


def test_m1_anker_ohne_strafe_merkmale_mit(tmp_path):
    """Die Strafe zieht nur die Merkmale zu 0, nicht den Anker: der bleibt bei den freien Gewichten von
    „Markt + Power“ (bis auf die Plätze 2–3, die Modell 1 mitlernt)."""
    df = _grund(tmp_path)
    g = tm.geraden(df)
    lose, fest = tm.m1_anpassen(df, g, 1.0), tm.m1_anpassen(df, g, 1e5)
    mp = tm.markt_power_anpassen(df)
    assert fest["anker"]["markt"] > 1 and abs(fest["anker"]["markt"] - mp["markt"]) < 3 * mp["markt_se"]
    assert (sum(abs(v) for v in fest["koeffizienten"].values())
            < 0.01 * sum(abs(v) for v in lose["koeffizienten"].values()))


def test_alte_version_m1_ohne_anker_rechnet_weiter(tmp_path):
    """Modelldateien bis v3 haben keinen Anker: Ausgangswert log Power, Merkmale M1_ALT."""
    df = _grund(tmp_path)
    alt = tm.m1_anpassen(df, tm.geraden(df), anker=False)
    assert "anker" not in alt and alt["merkmale"] == tm.M1_ALT
    d = tm._m1_rennen(df)
    p = pd.Series(tm._m1_vorhersage(alt, d))
    assert np.isfinite(p).all() and np.allclose(p.groupby(d["race_id"].to_numpy()).sum(), 1)


def test_befehl_trainieren_sofort(tmp_path):
    """python3 toto_modell.py trainieren <BASE> [Tag]: neue Version auch außerhalb von Montag, mit Prüfung je Woche."""
    import subprocess
    import sys
    ablage(tmp_path, 14, n_rennen=8)
    tag = START + timedelta(days=17)                             # Montag 21.12.
    tm.trainieren(tmp_path, tag, log=lambda *_: None)            # v1 heute schon trainiert …
    assert tm.faellig(tmp_path, tag) == (False, "heute schon trainiert (v1)")
    out = subprocess.run([sys.executable, "toto_modell.py", "trainieren", str(tmp_path), str(tag)],
                         cwd=Path(tm.__file__).parent, capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stderr
    assert "Toto-Training v2 fertig" in out.stdout and "M1 − M1 alt" in out.stdout and "Testwoche" in out.stdout
    assert tm.versionen(tmp_path) == [1, 2]                     # … der Befehl trainiert trotzdem neu
    assert tm.faellig(tmp_path, tag + timedelta(days=7)) == (True, "Montag")


# ------------------------------------------------------------ Befehl „strafen“: Modell 1 je Stärke der Strafe
def test_strafen_je_woche_und_gesamt(tmp_path):
    ablage(tmp_path, 21, n_rennen=8)
    ll = tm.strafen_jetzt(tmp_path, START + timedelta(days=21), log=lambda *_: None)
    assert {"x1", "x4", "x16", "x64", "anker", "markt_power", "power", "woche", "lern_rennen"} <= set(ll.columns)
    assert sorted(set(ll["woche"]))[0][:10] == "2026-12-07" and ll["woche"].nunique() == 3
    assert ll[["x1", "x64", "anker", "power"]].notna().all().all()
    # mehr Strafe → näher am Anker
    d = lambda c: (ll[c] - ll["anker"]).abs().mean()
    assert d("x64") < d("x1")
    txt = tm.strafen_text(ll)
    assert "nur Anker" in txt and "gesamt" in txt and "gegen nur Anker" in txt and "kleinster Log-Loss" in txt
    assert tm.versionen(tmp_path) == []                         # schreibt nichts
    assert "keine Prüfwoche" in tm.strafen_text(pd.DataFrame())


def test_befehl_strafen(tmp_path):
    import subprocess
    import sys
    ablage(tmp_path, 14, n_rennen=6)
    out = subprocess.run([sys.executable, "toto_modell.py", "strafen", str(tmp_path), str(START + timedelta(days=14))],
                         cwd=Path(tm.__file__).parent, capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stderr
    assert "Modell 1 je Strafe" in out.stdout and "×64" in out.stdout and "nur Anker" in out.stdout

"""Tests für value_bets.

Datentests brauchen die Karten vom 18.–20.10.2026 (racecard_*_daten.json oder
racecard_*.html) in VALUE_BETS_DATA und die pmu_races-Parquets in
VALUE_BETS_RESULTS (Vorgabe: derselbe Ordner); ohne sie werden sie übersprungen.
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import value_bets as vb  # noqa: E402

DATEN = os.environ.get("VALUE_BETS_DATA")
ERGEBNIS = os.environ.get("VALUE_BETS_RESULTS") or DATEN
TAGE = ("20261018", "20261019", "20261020")


# ------------------------------------------------------------ synthetisch

def _runner(no, sieg, fk=None, platz=None, gold=None, wert=None, cote=None, nr=False, blind=None, toto=None, **power):
    return {"no": no, "horse": f"H{no}", "nr": nr,
            "power": None if sieg is None else {"sieg": sieg, "gold": gold, "wert": wert, "sieg_blind": blind, **power},
            "fk": None if fk is None else {"sieg": fk, "platz": platz, "toto": toto},
            "prono": {"sel": {"cote_dec": cote}}}


def _tag(tmp, datum, rennen, einlauf):
    j = tmp / f"racecard_{datum}_daten.json"
    j.write_text(json.dumps({"date": datum, "festkurse_stand": "12:00", "races": {
        r["race_id"]: r for r in rennen}}))
    pq = tmp / f"{datum}.parquet"
    pd.DataFrame({"race_id": list(einlauf), "date": datum,
                  "finish_order": list(einlauf.values()),
                  "runners_declared": 8}).to_parquet(pq)
    return j, pq


def _rennen(rid, runners):
    return {"race_id": rid, "reunion": 1, "race_no": int(rid[-1]), "course": "X", "runners": runners}


def test_round_half_up():
    assert vb.round_half_up(10.5) == 11
    assert vb.round_half_up(11.5) == 12
    assert vb.round_half_up(2.675, 2) == 2.68
    assert vb.round_half_up(-0.5) == -1


def test_abgeleitete_werte(tmp_path):
    r = _rennen("20260101R1C1", [
        _runner(1, 0.5, fk=3.0, platz=1.5, gold=True, cote=4),
        _runner(2, 0.25, fk=6.0, platz=2.0, gold=None, wert=1.3, cote=12),
        _runner(3, 0.25, fk=2.0, platz=1.2),
        _runner(4, 0.2, fk=50.0, nr=True),     # Nichtstarter
        _runner(5, None, fk=9.0),              # ohne Power
    ])
    j, pq = _tag(tmp_path, "20260101", [r], {"20260101R1C1": "2 - 1 - 3"})
    pool = vb.load_day(j, pq).set_index("no")
    assert set(pool.index) == {1, 2}           # Nr 3: Wert −0,5 → nicht im Pool
    assert pool.loc[1, "p"] == pytest.approx(0.5)
    assert pool.loc[1, "wert"] == pytest.approx(0.5)
    assert pool.loc[2, "wert"] == pytest.approx(0.5)
    assert pool.loc[1, "is_top"] == 1 and pool.loc[2, "is_top"] == 1   # Gleichstand
    assert pool.loc[1, "rank_fq"] == 1 and pool.loc[2, "rank_fq"] == 2
    assert pool.loc[2, "rank_pct"] == pytest.approx(0.5)
    assert pool.loc[1, "rel"] == pytest.approx(1.5)
    assert pool.loc[1, "paid_places"] == 2
    assert pool.loc[1, "fair_platz"] == pytest.approx(1 / pool.loc[1, "p_platz"])
    assert pool.loc[2, "won"] and pool.loc[1, "placed"] and not pool.loc[1, "won"]


def test_filter_und_kelly(tmp_path):
    r = _rennen("20260101R1C1", [_runner(i, s, fk=f, platz=p) for i, s, f, p in [
        (1, 0.30, 5.0, 2.0), (2, 0.20, 4.0, 1.8), (3, 0.10, 12.0, 3.5), (4, 0.10, 8.0, 2.5),
        (5, 0.10, 9.0, 3.0), (6, 0.10, 10.0, 3.0), (7, 0.05, 30.0, 6.0), (8, 0.05, 25.0, 5.0)]])
    j, pq = _tag(tmp_path, "20260101", [r], {"20260101R1C1": "1 - 3 - 2 - 4"})
    pool = vb.load_day(j, pq)
    res = vb.simulate(pool, vb.FilterConfig(), vb.StakingConfig("kelly4"))
    # Nr 1: Wert 0,5, fair 3,33 → Wette; Nr 3: Wert 0,2 < 0,5; Nr 7: Wert 0,5, fair 20 ≥ 10
    assert list(res.bets_df["no"]) == [1]
    b = res.bets_df.iloc[0]
    f = (0.3 * 5 - 1) / 4
    assert b["stake_win"] == vb.round_half_up(1000 * 0.25 * f)
    assert b["profit_win"] == pytest.approx(b["stake_win"] * 4 - 0.05 * b["stake_win"])
    assert b["profit_place"] == pytest.approx(b["stake_win"] * 1 - 0.05 * b["stake_win"])
    assert res.kpi_dict["bank"] == pytest.approx(1000 + b["profit"])
    keine = vb.simulate(pool, vb.FilterConfig(minw=1.5))
    assert keine.kpi_dict["bets"] == 0 and keine.kpi_dict["roi"] is None
    assert keine.kpi_dict["hinweis"] == vb.HINWEIS_LEER
    # Modus none: auch Nr 7 (fair 20); top nein: ohne Nr 1/7 (beide Top mit Wert 0,5)
    assert set(vb.simulate(pool, vb.FilterConfig(mode="none")).bets_df["no"]) == {1, 7}
    assert vb.simulate(pool, vb.FilterConfig(mode="none", top="nein")).kpi_dict["bets"] == 0


def test_html_karte_und_ergebnisordner(tmp_path):
    r = _rennen("20260103R1C1", [_runner(1, 0.6, fk=3.0, platz=1.4), _runner(2, 0.4, fk=2.0)])
    daten = {"date": "2026-01-03", "races": {r["race_id"]: r}}
    js = json.dumps(daten).replace("</", "<\\/")
    (tmp_path / "racecard_20260103.html").write_text(
        f"<script>const DATA = {js};\nconst X = 1;</script>", encoding="utf-8")
    erg = tmp_path / "parquet" / "pmu_races"
    erg.mkdir(parents=True)
    pd.DataFrame({"race_id": ["20260103R1C1"], "finish_order": ["1 - 2"]}).to_parquet(erg / "20260103.parquet")
    anders = tmp_path / "parquet" / "pmu_runners"
    anders.mkdir()
    pd.DataFrame({"x": [1]}).to_parquet(anders / "20260103.parquet")     # ohne Einlauf → ignoriert
    pool = vb.load_folder(tmp_path, ab=None)
    assert pool["settled"].all() and pool.loc[pool["no"] == 1, "won"].all()
    assert list(pool["date"].unique()) == ["20260103"]


def test_ab_datum(tmp_path):
    rn = lambda rid: _rennen(rid, [_runner(1, 0.6, fk=3.0, platz=1.4), _runner(2, 0.4, fk=2.0)])
    for d in ("20261017", "20261018"):
        _tag(tmp_path, d, [rn(f"{d}R1C1")], {f"{d}R1C1": "1 - 2"})
    assert list(vb.load_folder(tmp_path)["date"].unique()) == ["20261018"]
    assert len(vb.load_folder(tmp_path, ab=None)["date"].unique()) == 2


def test_bank_tagesbeginn_und_offener_tag(tmp_path):
    rn = lambda rid: _rennen(rid, [_runner(1, 0.6, fk=3.0, platz=1.4), _runner(2, 0.4, fk=2.0, platz=1.2)])
    _tag(tmp_path, "20260101", [rn("20260101R1C1"), rn("20260101R1C2")],
         {"20260101R1C1": "1 - 2", "20260101R1C2": "2 - 1"})
    (tmp_path / "racecard_20260102_daten.json").write_text(json.dumps(
        {"date": "20260102", "races": {"20260102R1C1": rn("20260102R1C1")}}))
    with pytest.warns(UserWarning, match="20260102"):
        pool = vb.load_folder(tmp_path, ab=None)
    res = vb.simulate(pool, vb.FilterConfig(mode="none"), vb.StakingConfig("level1p"))
    assert list(res.days_df["date"]) == ["20260101"]      # offener Tag nicht simuliert
    assert (res.bets_df["stake_win"] == 10).all()         # beide aus Bank 1000
    assert res.bets_df["bank_start"].nunique() == 1


# ------------------------------------------------------------ echte Daten

def _ordner_ok():
    if not DATEN:
        return False
    p, e = Path(DATEN), Path(ERGEBNIS)
    import karte
    da = set(karte.tage(p, rekursiv=True))                 # .json.gz, .json oder HTML-Karte
    return all(t in da and list(e.rglob(f"*{t}*.parquet")) for t in TAGE)


daten = pytest.mark.skipif(not _ordner_ok(), reason="VALUE_BETS_DATA mit 18.–20.10.2026 fehlt")


@pytest.fixture(scope="module")
def pool():
    return vb.load_folder(DATEN, ERGEBNIS)


@daten
@pytest.mark.parametrize("variante,bank,wetten", [
    ("kelly4", 2404.00, 18), ("kelly8", 1658.10, None), ("kelly2", 4115.40, None),
    ("kelly1", 8545.60, None), ("level10", 1262.00, None), ("level1p", 1282.80, None)])
def test_einsatzvarianten(pool, variante, bank, wetten):
    k = vb.simulate(pool, vb.FilterConfig(), vb.StakingConfig(variante)).kpi_dict
    assert k["bank"] == pytest.approx(bank, abs=0.005)
    if wetten is not None:
        assert k["bets"] == wetten


@daten
@pytest.mark.parametrize("f,bank,wetten", [
    (vb.FilterConfig(mode="none"), 2017.70, 31),
    (vb.FilterConfig(top="ja"), 2597.90, 11),
    (vb.FilterConfig(top="nein"), 877.70, 7)])
def test_filter(pool, f, bank, wetten):
    k = vb.simulate(pool, f, vb.StakingConfig("kelly4")).kpi_dict
    assert k["bank"] == pytest.approx(bank, abs=0.005)
    assert k["bets"] == wetten


@daten
def test_tag1_allein(pool):
    res = vb.simulate(pool[pool["date"] == "20261018"], vb.FilterConfig(), vb.StakingConfig("kelly4"))
    b = res.bets_df
    assert len(b) == 1
    assert b.iloc[0]["horse"].lower() == "hello avenue" and b.iloc[0]["race"] == "R1C5"
    assert b.iloc[0]["stake_win"] == 11 and b.iloc[0]["stake_place"] == 11
    assert b.iloc[0]["profit"] == pytest.approx(12.10, abs=0.005)
    assert res.kpi_dict["bank"] == pytest.approx(1012.10, abs=0.005)


# ------------------------------------------------------------ HTML-Dashboard

def _zufallspool(tmp_path, tage=4, seed=7):
    import random
    rnd = random.Random(seed)
    for t in range(tage):
        d = f"202509{10 + t:02d}"
        rennen, einlauf = [], {}
        for c in range(1, 7):
            n = rnd.randint(5, 14)
            sieg = [rnd.random() ** 2 + 0.01 for _ in range(n)]
            runners = [_runner(i + 1, round(s, 3), fk=rnd.choice([None] + [x / 2 for x in range(3, 80)]),
                               platz=rnd.choice([None, 1.1, 1.6, 2.4, 3.5, 6.0]),
                               gold=rnd.choice([True, False, None]), wert=round(rnd.uniform(0.6, 1.6), 2),
                               cote=rnd.choice([None, 4.0, 9.0, 15.0]),
                               toto=rnd.choice([None, round(rnd.uniform(1.5, 60), 1), round(rnd.uniform(1.5, 60), 1)]),
                               blind=round(s * rnd.uniform(0.5, 1.8), 3),
                               sieg_schatten=round(s * rnd.uniform(0.6, 1.6), 4) if t % 2 else None)
                       for i, s in enumerate(sieg)]
            rid = f"{d}R1C{c}"
            rennen.append({**_rennen(rid, runners),               # Rennart/Altersklasse fest, ohne Zufall (Folge bleibt)
                           "type": [None, "Handicap", "Conditions", "Claimer", "Handicap", "Group 3"][c - 1],
                           "age": ["DEUX_ANS", "TROIS_ANS", "TROIS_ANS_ET_PLUS", None, "QUATRE_ANS_ET_PLUS",
                                   "TROIS_ANS"][(c + t) % 6]})
            reihe = list(range(1, n + 1))
            rnd.shuffle(reihe)
            if t < tage - 1 or c < 6:          # letzter Tag: ein Rennen ohne Einlauf
                einlauf[rid] = " - ".join(map(str, reihe[:5]))
        _tag(tmp_path, d, rennen, einlauf)
        stz = [(r_["race_id"], x["no"]) for r_ in rennen for x in r_["runners"]]
        (tmp_path / "pmu_runners").mkdir(exist_ok=True)
        pd.DataFrame({"race_id": [a_ for a_, _ in stz], "saddle_no": [b_ for _, b_ in stz],
                      "odds_final": [rnd.choice([None, 1.8, 3.5, 6.0, 12.0, 25.0]) for _ in stz],
                      "status": [rnd.choice(["PARTANT"] * 9 + ["NON_PARTANT"]) for _ in stz]}).to_parquet(
            tmp_path / "pmu_runners" / f"{d}.parquet")
    with pytest.warns(UserWarning):
        return vb.load_folder(tmp_path, ab=None)


def _node_sim(pool, faelle):
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node fehlt")
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    daten = json.dumps(vb.dashboard_daten(pool))
    js = (sim + f"\nconst pool = zeilen({daten});\nconst faelle = {json.dumps(faelle)};\n"
          "console.log(JSON.stringify(faelle.map(([f, v, w]) => simulieren(pool, f, v, 1000, w || 'ew'))));")
    out = subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_html_simulation_gleich_python(tmp_path):
    pool = _zufallspool(tmp_path)
    faelle = []
    for v in vb.VARIANTEN:
        faelle.append((vb.FilterConfig(), v))
    for mode, x in (("none", 0), ("rank", 0.5), ("rel", 1.2), ("max", 25)):
        for top in vb.TOP_WAHL:
            faelle.append((vb.FilterConfig(minw=0.3, mode=mode, mode_value=x, top=top), "kelly2"))
    faelle += [(vb.FilterConfig(), "kelly4", "sieg"), (vb.FilterConfig(minw=0.2, mode="none"), "level10", "sieg")]
    faelle += [(vb.FilterConfig(chance="schatten"), "kelly4", "sieg"),
               (vb.FilterConfig(chance="karte_schatten_tage", minw=0.2, mode="none"), "level10", "ew"),
               (vb.FilterConfig(chance="schatten", minw=0.2, mode="none", min_kelly=0.05, je_veranstaltung=7,
                                eins_je_rennen=True), "kelly8", "sieg")]
    faelle += [(vb.FilterConfig(minw=0.2, mode="none", min_kelly=0.05, je_veranstaltung=6, eins_je_rennen=True), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", min_kelly=0.02), "level10", "ew"),
               (vb.FilterConfig(minw=0.2, mode="none", je_veranstaltung=4, eins_je_rennen=True), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.2, mode="none", min_kelly=0.05, max_rang=2), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", max_rang=1, je_veranstaltung=3), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", je_veranstaltung=3), "level10", "sieg"),
               (vb.FilterConfig(minw=0.3, mode="max", mode_value=15, eins_je_rennen=True), "kelly4", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", top_kelly_rennen=True), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.2, mode="none", top_wert_rennen=True, je_veranstaltung=3), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", top_kelly_rennen=True, top_wert_rennen=True), "kelly4", "sieg"),
               (vb.FilterConfig(minw=0.2, mode="none", min_faktor=1.15), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", min_faktor=1.0, je_veranstaltung=4), "level10", "ew"),
               (vb.FilterConfig(minw=0.1, mode="none", fk_min=4, fk_max=15), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", fk_rang_min=0.2, fk_rang_max=0.6), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", fk_max=10, fk_rang_max=0.5, eins_je_rennen=True), "kelly4", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", mr_rang_min=0.1, mr_rang_max=0.6), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", mr_rang_max=0.3, fk_rang_min=0.2), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", fkt_klassen=(False, True, True, True, False)), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", fkt_klassen=(True, False, False, False, True)), "kelly8", "sieg")]
    faelle += [(vb.FilterConfig(minw=0.0, mode="none", max_rang=3, min_faktor=1.05, grenzrang_kelly=True), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.1, mode="none", max_rang=2, grenzrang_kelly=True, je_veranstaltung=3), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", max_rang=3, grenzrang_kelly=True, eins_je_rennen=True,
                                je_rennen_nach="mrang"), "kelly4", "sieg")]
    faelle += [(vb.FilterConfig(minw=0.0, mode="none", n_min=8), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", n_min=6, n_max=10), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", n_max=9, eins_je_rennen=True), "kelly4", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", rennarten=("Handicap",)), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", rennarten=("Conditions", "Group 3")), "level10", "ew"),
               (vb.FilterConfig(minw=0.0, mode="none", rennarten=()), "level10", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", altersklassen=("3yo", "3yo+")), "kelly8", "sieg"),
               (vb.FilterConfig(minw=0.0, mode="none", altersklassen=("2yo",), rennarten=("Handicap", "Claimer"),
                                n_min=7), "level10", "ew")]
    for nach in ("kelly", "wert", "vf", "mrang"):          # „höchstens 1 je Rennen“ nach jedem Maß
        faelle += [(vb.FilterConfig(minw=0.0, mode="none", eins_je_rennen=True, je_rennen_nach=nach), "kelly8", "sieg"),
                   (vb.FilterConfig(minw=0.1, mode="none", max_rang=3, je_veranstaltung=3, eins_je_rennen=True,
                                    je_rennen_nach=nach), "level10", "ew")]
    faelle = [(x[0], x[1], x[2] if len(x) > 2 else "ew") for x in faelle]
    js = _node_sim(pool, [[vars(f), v, w] for f, v, w in faelle])
    for (f, v, w), j in zip(faelle, js):
        py = vb.simulate(pool, f, vb.StakingConfig(v, wettart=w))
        assert j["kpi"]["bets"] == py.kpi_dict["bets"], (f, v)
        assert j["kpi"]["bank"] == py.kpi_dict["bank"], (f, v)
        assert [d["bank"] for d in j["days"]] == list(py.days_df["bank"]), (f, v)
        if py.kpi_dict["bets"]:
            assert [b["profit"] for b in j["bets"]] == list(py.bets_df["profit"])
            assert [b["horse"] for b in j["bets"]] == list(py.bets_df["horse"])
            for k in ("roi", "tax", "wins", "places", "exp_wins_fk", "edge_win", "edge_place", "exp_places_model",
                      "kurs_n", "kurs_gefallen", "clv", "clv_rel", "kurs_besser", "kurs_rel_se", "kurs_z",
                      "pool_clv_rel", "mt_n", "mt_b1", "mt_b2", "mt_se", "mt_t", "mt_n_presse", "mt_b2_presse",
                      "mt_t_presse", "toto_fehlt"):
                assert j["kpi"][k] == pytest.approx(py.kpi_dict[k]), k
    assert any(j["kpi"]["bets"] > 10 for j in js)
    # Kursvorteil im Verlauf: JS gleich Python
    for (f, v, w), j in zip(faelle, js):
        py = vb.simulate(pool, f, vb.StakingConfig(v, wettart=w))
        pc = vb.mit_wert(vb.chance_waehlen(pool, f.chance))
        kv = vb.kurs_verlauf(py.bets_df, pc[pc["date"].isin(py.days_df["date"])])
        assert len(j["kurs"]) == len(kv)
        for spalte in ("lauf", "lauf_lo", "lauf_hi", "pool_lauf"):
            erw = [None if pd.isna(x) else x for x in kv[spalte]]
            ist = [r[spalte] for r in j["kurs"]]
            assert [x is None for x in ist] == [x is None for x in erw], spalte
            assert [x for x in ist if x is not None] == pytest.approx([x for x in erw if x is not None]), spalte
    assert any(len(j["kurs"]) > 5 for j in js)
    # Modell → Toto im Verlauf: JS gleich Python
    for (f, v, w), j in zip(faelle, js):
        py = vb.simulate(pool, f, vb.StakingConfig(v, wettart=w)).modell_toto
        assert [x["date"] for x in j["mt"]] == [x["date"] for x in py]
        for a_, b_ in zip(j["mt"], py):
            for k_ in ("b2", "t", "t_presse", "n", "n_tag"):
                assert (a_[k_] is None) == (b_[k_] is None) and (a_[k_] is None or a_[k_] == pytest.approx(b_[k_])), k_
    assert any(j["kpi"]["mt_t"] is not None for j in js) and any(len(j["mt"]) >= 2 for j in js)


def test_rhu_js_gleich_python():
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    werte = [0.5, 1.5, 2.5, -0.5, -2.5, 2.675, 1.005, 12.345, 10.125, -7.005, 1e-7, 123456.785, 0.045]
    js = sim + f"\nconsole.log(JSON.stringify({werte}.flatMap(x => [rhu(x), rhu(x, 2)])));"
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
    erw = [y for x in werte for y in (vb.round_half_up(x), vb.round_half_up(x, 2))]
    assert out == pytest.approx(erw, abs=0)


def test_dashboard_datei(tmp_path):
    pool = _zufallspool(tmp_path)
    p = vb.dashboard(pool, tmp_path / "racecards" / vb.DASHBOARD_DATEI)
    html = p.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>") and "/*__DATA__*/null" not in html
    vb.dashboard(pool.iloc[:5], p)                       # überschreibt
    assert len(p.read_text(encoding="utf-8")) < len(html)


def test_harville_wie_racecard():
    rc = pytest.importorskip("racecard")
    import numpy as np
    for p, k in (([0.5, 0.2, 0.1, 0.1, 0.05, 0.05], 2), ([0.3, 0.2, 0.1, 0.1, 0.1, 0.1, 0.05, 0.05], 3)):
        assert np.allclose(vb.harville_platz(p, k), rc.harville_platz(p, k))
        assert vb.harville_platz(p, k).sum() == pytest.approx(k)


def test_edge_formel(tmp_path):
    pool = _zufallspool(tmp_path)
    res = vb.simulate(pool, vb.FilterConfig(mode="none"))
    b, k = res.bets_df, res.kpi_dict
    mp = b[b["stake_place"] > 0]
    assert k["edge_win"] == pytest.approx((1 / b["fair"]).sum() / (1 / b["fk_sieg"]).sum())
    assert k["edge_place"] == pytest.approx((1 / mp["fair_platz"]).sum() / (1 / mp["fk_platz"]).sum())


def test_kursbewegung(tmp_path):
    r = _rennen("20250910R1C1", [_runner(1, 0.5, fk=3.0, platz=1.5), _runner(2, 0.3, fk=5.0, platz=2.0),
                                 _runner(3, 0.2, fk=6.0, platz=2.5)])
    j, pq = _tag(tmp_path, "20250910", [r], {"20250910R1C1": "1 - 2 - 3"})
    st = tmp_path / "pmu_runners"
    st.mkdir()
    pd.DataFrame({"race_id": ["20250910R1C1"] * 3, "saddle_no": [1, 2, 3],
                  "odds_final": [2.0, 5.0, 9.0]}).to_parquet(st / "20250910.parquet")
    pool = vb.load_folder(tmp_path, ab=None, starter_ordner=st).set_index("no")
    lv = np.log([3.0 / 2.0, 5.0 / 5.0, 6.0 / 9.0])
    assert pool.loc[1, "toto_end"] == 2.0 and pool.loc[1, "fk_toto"] == pytest.approx(1.5)
    assert pool.loc[1, "kurs_rel"] == pytest.approx(lv[0] - lv.mean())
    res = vb.simulate(pool.reset_index(), vb.FilterConfig(mode="none", minw=0.0))
    k = res.kpi_dict
    assert k["kurs_n"] == k["bets"] and 0 <= k["kurs_gefallen"] <= 1
    b = res.bets_df
    assert k["clv_rel"] == pytest.approx(np.exp(b["kurs_rel"].mean()) - 1)
    ohne = vb.load_folder(tmp_path, ab=None, starter_ordner=tmp_path / "fehlt")
    assert ohne["toto_end"].isna().all() and vb.simulate(ohne).kpi_dict["kurs_n"] == 0


def test_kurs_verlauf_hand():
    bets = pd.DataFrame({"date": ["20250101", "20250101", "20250102"], "race_id": ["A", "B", "C"], "no": [1, 1, 2],
                         "race": ["R1C1", "R1C2", "R1C1"], "horse": ["X", "Y", "Z"], "fk_sieg": [5.0, 8.0, 4.0],
                         "toto_end": [4.0, 9.0, 3.0], "fk_toto": [1.25, 8 / 9, 4 / 3], "kurs_rel": [0.2, -0.1, 0.3]})
    pool = pd.DataFrame({"date": ["20250101", "20250101", "20250101", "20250102", "20250102"],
                         "race_id": ["A", "A", "B", "C", "C"], "no": [1, 2, 1, 1, 2], "settled": True,
                         "fk_toto": 1.0, "kurs_rel": [0.2, 0.0, -0.1, 0.1, 0.3]})
    kv = vb.kurs_verlauf(bets, pool)
    assert list(kv["lauf"]) == pytest.approx([np.exp(0.2) - 1, np.exp(0.05) - 1, np.exp(0.4 / 3) - 1])
    se2 = np.std([0.2, -0.1], ddof=1) / np.sqrt(2)
    assert np.isnan(kv["lauf_lo"][0]) and kv["lauf_hi"][1] == pytest.approx(np.exp(0.05 + se2) - 1)
    # Pool bis einschließlich der Wette: (A,1) → 0.2; (B,1) → Ø(0.2, 0, −0.1); (C,2) → Ø aller fünf
    assert list(kv["pool_lauf"]) == pytest.approx([np.exp(0.2) - 1, np.exp(0.1 / 3) - 1, np.exp(0.5 / 5) - 1])
    k = vb.kurs_kpis(bets, pool)
    rel = np.array([0.2, -0.1, 0.3])
    assert k["pool_clv_rel"] == pytest.approx(np.exp(0.1) - 1)
    assert k["kurs_rel_se"] == pytest.approx(np.std(rel, ddof=1) / np.sqrt(3))
    assert k["kurs_z"] == pytest.approx(rel.mean() / k["kurs_rel_se"])


def test_modell_toto_gegen_numpy():
    rng = np.random.default_rng(3)
    n = 60
    fk = np.exp(rng.uniform(1, 3.5, n)); p = np.exp(rng.uniform(-3, -1, n)); cote = fk * np.exp(rng.normal(0, .3, n))
    toto = np.exp(0.3 + 0.8 * np.log(fk) - 0.5 * np.log(p) + rng.normal(0, .4 * (1 + np.log(fk) / 3), n))
    rows = pd.DataFrame({"date": "20250101", "toto_end": toto, "fk_sieg": fk, "p_model": p * 2, "p_blind": p,
                         "cote_dec": cote})
    k = vb.modell_toto(rows)
    X = np.column_stack([np.ones(n), np.log(fk), np.log(p)]); y = np.log(toto)
    xi = np.linalg.inv(X.T @ X); b = xi @ X.T @ y; e = y - X @ b
    v = xi @ (X.T * e ** 2) @ X @ xi * n / (n - 3)
    assert k["mt_b1"] == pytest.approx(b[1]) and k["mt_b2"] == pytest.approx(b[2])     # Power allein, nicht p_model
    assert k["mt_t"] == pytest.approx(b[2] / np.sqrt(v[2, 2]))
    X4 = np.column_stack([X, np.log(cote)]); xi4 = np.linalg.inv(X4.T @ X4); b4 = xi4 @ X4.T @ y; e4 = y - X4 @ b4
    v4 = xi4 @ (X4.T * e4 ** 2) @ X4 @ xi4 * n / (n - 4)
    assert k["mt_b2_presse"] == pytest.approx(b4[2]) and k["mt_t_presse"] == pytest.approx(b4[2] / np.sqrt(v4[2, 2]))
    assert vb.modell_toto(rows.iloc[:19])["mt_t"] is None                       # n < 20
    sing = rows.assign(p_blind=rows["fk_sieg"] ** 2)                             # log p = 2·log fk: singulär
    assert vb.modell_toto(sing)["mt_t"] is None


def test_modell_toto_verlauf_und_hinweis():
    rng = np.random.default_rng(4)
    tage = ["20250101"] * 15 + ["20250102"] * 10 + ["20250103"] * 12
    n = len(tage)
    fk = np.exp(rng.uniform(1, 3, n)); p = np.exp(rng.uniform(-3, -1, n))
    sel = pd.DataFrame({"date": tage, "fk_sieg": fk, "p_blind": p, "p_model": p, "cote_dec": None,
                        "toto_end": np.exp(np.log(fk) - .4 * np.log(p) + rng.normal(0, .3, n))})
    sel.loc[3, "toto_end"] = None
    vl = vb.modell_toto_verlauf(sel)
    assert [x["date"] for x in vl] == ["20250102", "20250103"]               # 1. Tag: 14 < 20 Picks
    assert vl[0]["n"] == 24 and vl[0]["n_tag"] == 10 and vl[1]["n"] == 36
    assert vl[1]["t"] == pytest.approx(vb.modell_toto(sel)["mt_t"]) and vl[1]["t_presse"] is None
    k = vb._mt_kpis(sel)
    assert k["toto_fehlt"] == 1


def test_nur_sieg(tmp_path):
    r = _rennen("20250910R1C1", [_runner(1, 0.5, fk=3.0, platz=1.5), _runner(2, 0.3, fk=2.0, platz=1.2),
                                 _runner(3, 0.2, fk=6.0, platz=2.5)])
    j, pq = _tag(tmp_path, "20250910", [r], {"20250910R1C1": "2 - 1 - 3"})
    pool = vb.load_day(j, pq)
    ew = vb.simulate(pool, vb.FilterConfig(mode="none"), vb.StakingConfig("level10")).bets_df.iloc[0]
    s = vb.simulate(pool, vb.FilterConfig(mode="none"), vb.StakingConfig("level10", wettart="sieg"))
    b = s.bets_df.iloc[0]
    assert ew["stake_place"] == 10 and ew["profit_place"] == pytest.approx(10 * 0.5 - 0.5)
    assert b["stake_win"] == 10 and b["stake_place"] == 0 and b["profit_place"] == 0 and b["fk_platz"] == 1.5
    assert b["tax"] == pytest.approx(0.5) and s.kpi_dict["profit"] == pytest.approx(-10.5)
    assert s.kpi_dict["places"] == 0 and s.kpi_dict["edge_place"] is None
    with pytest.raises(ValueError):
        vb.StakingConfig(wettart="platz")


def test_morgenquote_raus_und_aenderungen(tmp_path):
    # Karte mit Morgenquote (sieg_quelle „morgen“): faire Quote aus sieg_blind (Power-Mischung ohne Morgenquote)
    r = _rennen("20250910R1C1", [_runner(1, 0.5, fk=3.0, platz=1.5, blind=0.2, sieg_quelle="morgen"),
                                 _runner(2, 0.3, fk=3.0, platz=2.0, blind=0.6, sieg_quelle="morgen"),
                                 _runner(3, 0.2, fk=6.0, platz=2.5, blind=0.2, sieg_quelle="morgen")])
    j, pq = _tag(tmp_path, "20250910", [r], {"20250910R1C1": "2 - 1 - 3"})
    pool = vb.load_day(j, pq).set_index("no")
    assert pool.loc[2, "p"] == pytest.approx(0.6) and pool.loc[2, "wert"] == pytest.approx(3 * 0.6 - 1)
    assert 1 not in pool.index and pool["ohne_morgenquote"].all()               # Nr 1: Wert 3·0,2−1 < 0
    assert pool["verfahren"].iloc[0].startswith("Power (Karte mit Morgenquote")
    assert list(vb.simulate(pool.reset_index(), vb.FilterConfig(mode="none", minw=0.4)).bets_df["no"]) == [2]
    # spätere Karten: Power-Mischung (Treiber in Power-Punkten), dann mit Value, dann neu trainiert
    for d, pw in (("20250911", {"treiber_einheit": "power"}), ("20250912", {"treiber_einheit": "power", "value_pct": 3.0}),
                  ("20250913", {"treiber_einheit": "power", "value_pct": 3.0})):
        rid = f"{d}R1C1"
        _tag(tmp_path, d, [_rennen(rid, [_runner(1, 0.6, fk=3.0, platz=1.5, blind=0.5, sieg_quelle="power", **pw),
                                         _runner(2, 0.4, fk=3.0, platz=2.0, blind=0.5, sieg_quelle="power", **pw)])],
             {rid: "1 - 2"})
    daten = json.loads((tmp_path / "racecard_20250913_daten.json").read_text())
    daten["modelle"] = {"faire_quote": {"quellen": ["Power", "Power-sieg"], "power_trainiert": "2025-09-12 20:00",
                                        "value_kappa": 0.4}}
    (tmp_path / "racecard_20250913_daten.json").write_text(json.dumps(daten))
    tag12 = json.loads((tmp_path / "racecard_20250912_daten.json").read_text())
    tag12["modelle"] = {"faire_quote": {"quellen": ["Power", "Power-sieg"], "power_trainiert": "2025-09-01 10:00"}}
    (tmp_path / "racecard_20250912_daten.json").write_text(json.dumps(tag12))
    alle = vb.load_folder(tmp_path, ab=None)
    ae = vb.aenderungen(alle)
    assert [a["date"] for a in ae] == ["20250910", "20250911", "20250912", "20250913"]
    assert ae[1]["text"].endswith("→ Power × Power-sieg") and ae[2]["text"].endswith("Power × Power-sieg × Value")
    assert ae[3]["text"] == "Power neu trainiert (2025-09-12 20:00)"
    assert vb.dashboard_daten(alle)["aenderungen"] == ae
    assert "gold" not in vb.dashboard_daten(alle)["spalten"]
    with pytest.raises(ValueError):
        vb.FilterConfig(chance="power")                                  # alter Umschalter (ohne Value) gibt es nicht mehr


def test_beste_je_veranstaltung_und_tipps(tmp_path):
    # R1: zwei Rennen, R2: ein Rennen; Kelly-Anteil = Wert ÷ (FK − 1)
    r11 = _rennen("20250920R1C1", [_runner(1, 0.5, fk=3.0), _runner(2, 0.3, fk=5.0), _runner(3, 0.2, fk=4.0)])
    r12 = _rennen("20250920R1C2", [_runner(1, 0.6, fk=2.5), _runner(2, 0.4, fk=3.0)])
    r21 = {**_rennen("20250920R2C1", [_runner(1, 0.7, fk=2.0), _runner(2, 0.3, fk=4.0)]), "reunion": 2}
    j, pq = _tag(tmp_path, "20250920", [r11, r12, r21], {"20250920R1C1": "1 - 2", "20250920R1C2": "2 - 1",
                                                           "20250920R2C1": "1 - 2"})
    pool = vb.load_day(j, pq)
    k = dict(zip(zip(pool["race"], pool["no"]), vb.kelly_anteil(pool)))
    assert k[("R1C1", 1)] == pytest.approx(0.5 / 2) and k[("R1C1", 2)] == pytest.approx(0.5 / 4)
    zwei = vb.beste_je_veranstaltung(pool, 2)
    assert sorted(zip(zwei["race"], zwei["no"])) == [("R1C1", 1), ("R1C2", 1), ("R2C1", 1), ("R2C1", 2)]
    eins = vb.beste_je_veranstaltung(pool, 2, eins_je_rennen=True)
    assert sorted(zip(eins["race"], eins["no"])) == [("R1C1", 1), ("R1C2", 1), ("R2C1", 1)]
    assert len(vb.beste_je_veranstaltung(pool, 0)) == len(pool)
    # Schwelle: Kelly-Anteil ≥ 0,3 lässt nur R1C2 Nr 1 (0,5 ÷ 1,5) und R2C1 Nr 1 (0,4 ÷ 1) übrig
    sk = vb.simulate(pool, vb.FilterConfig(mode="none", minw=0.0, min_kelly=0.3))
    assert sorted(zip(sk.bets_df["race"], sk.bets_df["no"])) == [("R1C2", 1), ("R2C1", 1)]
    sim = vb.simulate(pool, vb.FilterConfig(mode="none", minw=0.0, je_veranstaltung=1))
    assert sorted(zip(sim.bets_df["race"], sim.bets_df["no"])) == [("R1C2", 1), ("R2C1", 1)]   # Kelly 0,33 > 0,25
    # Karte: Tipps mit Rang und Kelly-Anteil; Wert unter der Schwelle fällt weg
    daten = json.loads(j.read_text())
    n = vb.tipps_setzen(daten, n=4, min_wert=0.2)
    tipps = {(rid, x["no"]): x["power"]["tipp"] for rid, r in daten["races"].items() for x in r["runners"]
             if (x.get("power") or {}).get("tipp")}
    assert n == 3 and set(tipps) == {("20250920R1C1", 1), ("20250920R1C2", 1), ("20250920R2C1", 1)}
    t = tipps[("20250920R1C1", 1)]
    assert t["rang"] == 2 and t["von"] == 2 and t["kelly"] == pytest.approx(0.25) and t["fk"] == 3.0
    assert tipps[("20250920R1C2", 1)]["rang"] == 1                     # Kelly 0,5 ÷ 1,5 > 0,5 ÷ 2
    assert daten["tipp_regel"]["je_veranstaltung"] == 4
    # erneut mit höherer Schwelle: alte Tipps werden entfernt
    assert vb.tipps_setzen(daten, n=4, min_wert=0.45) == 2
    assert not daten["races"]["20250920R2C1"]["runners"][0]["power"].get("tipp")  # Wert 0,4 < 0,45
    # Vorgabe (Karte): alle Kandidaten mit Rang, die Karte zeigt die ersten N; n = 1: nur der erste je Veranstaltung
    assert vb.tipps_setzen(daten) == 3 and daten["tipp_regel"]["je_veranstaltung"] == vb.TIPP_N
    assert vb.tipps_setzen(daten, n=1) == 2


def test_wochenblick_js(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    pool = _zufallspool(tmp_path)
    # Toto-Endquoten ergänzen (der Zufallspool hat keine): je Pick ein Kurs um den Festkurs
    rnd = np.random.default_rng(3)
    pool = pool.copy()
    pool["toto_end"] = np.where(pool["fk_sieg"].notna(), pool["fk_sieg"] * rnd.uniform(0.6, 1.3, len(pool)), np.nan)
    pool["fk_toto"] = pool["fk_sieg"] / pool["toto_end"]
    f = vb.FilterConfig(minw=0.2, mode="none")
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    daten = json.dumps(vb.dashboard_daten(pool))
    js = (sim + f"\nconst pool = zeilen({daten});\nconst r = simulieren(pool, {json.dumps(vars(f))}, 'level10', 1000, 'sieg');\n"
          "console.log(JSON.stringify([r.woche, isoWoche('20261026'), isoWoche('20210103'), isoWoche('20241230')]));")
    w, kw1, kw2, kw3 = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
    assert kw1["key"] == "2026-W44" and kw1["von"] == "20261026" and kw1["bis"] == "20261101"
    assert kw2["key"] == "2020-W53" and kw3["key"] == "2025-W01"                 # Jahreswechsel nach ISO 8601
    assert w["schwelle"] == pytest.approx(1.05 / 0.82)
    sel = vb.auswahl(vb.mit_wert(pool), f)
    sel = sel[sel["settled"].astype(bool)].copy()
    sel["kw"] = pd.to_datetime(sel["date"]).dt.isocalendar().week
    assert [x["kw"] for x in w["wochen"]] == sorted(sel["kw"].unique())
    for x in w["wochen"]:
        s = sel[sel["kw"] == x["kw"]]
        s = s[(s["fk_toto"] > 0) & (s["toto_end"] > 0)]
        g = float(np.exp(np.log(s["fk_toto"]).mean()))
        p = 0.82 / s["toto_end"]
        assert x["n"] == len(s) and x["fk_toto"] == pytest.approx(g) and x["edge_toto"] == pytest.approx(g * 0.82 - 1.05)
        assert x["sieger"] == int(s["won"].sum()) and x["erw_toto"] == pytest.approx(p.sum())
        assert x["z_toto"] == pytest.approx((s["won"].sum() - p.sum()) / np.sqrt((p * (1 - p)).sum()))
    alle = sel[(sel["fk_toto"] > 0) & (sel["toto_end"] > 0)]
    assert w["wochen"][-1]["kum"]["n"] == len(alle)
    assert w["wochen"][-1]["kum"]["fk_toto"] == pytest.approx(float(np.exp(np.log(alle["fk_toto"]).mean())))


def test_schattenversion(tmp_path):
    # Tag 1 mit Schattenversion (Nr 2 dort stärker), Tag 2 ohne
    r1 = _rennen("20250930R1C1", [_runner(1, 0.5, fk=3.0, platz=1.5, sieg_schatten=0.4),
                                  _runner(2, 0.3, fk=3.0, platz=2.0, sieg_schatten=0.5),
                                  _runner(3, 0.2, fk=6.0, platz=2.5, sieg_schatten=0.1)])
    r2 = _rennen("20251001R1C1", [_runner(1, 0.6, fk=2.0, platz=1.2), _runner(2, 0.4, fk=4.0, platz=1.8)])
    _tag(tmp_path, "20250930", [r1], {"20250930R1C1": "2 - 1 - 3"})
    _tag(tmp_path, "20251001", [r2], {"20251001R1C1": "1 - 2"})
    pool = vb.load_folder(tmp_path, ab=None)
    t1 = pool[pool["date"] == "20250930"].set_index("no")
    assert t1.loc[2, "p_sh"] == pytest.approx(0.5) and t1.loc[2, "wert_sh"] == pytest.approx(0.5)
    assert t1.loc[2, "wert"] == pytest.approx(3 * 0.3 - 1)                # unter der Karte < 0, im Pool wegen Schatten
    assert pool.loc[pool["date"] == "20251001", "p_sh"].isna().all()
    k = vb.chance_waehlen(pool, "karte_schatten_tage")
    s = vb.chance_waehlen(pool, "schatten")
    assert set(k["date"]) == set(s["date"]) == {"20250930"} and len(vb.chance_waehlen(pool, "karte")) == len(pool)
    assert s.set_index("no").loc[2, "wert"] == pytest.approx(0.5)
    f = dict(mode="none", minw=0.3)
    assert list(vb.simulate(pool, vb.FilterConfig(**f)).bets_df["no"]) == [1, 2]          # Karte: Tag 2 Nr 2 (Wert 0,6)
    assert list(vb.simulate(pool, vb.FilterConfig(chance="schatten", **f)).bets_df["no"]) == [2]
    assert list(vb.simulate(pool, vb.FilterConfig(chance="karte_schatten_tage", **f)).bets_df["no"]) == [1]


def test_kombiblick_js(tmp_path):
    import shutil
    import subprocess
    import sys
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    sys.path.insert(0, str(Path(__file__).parent))
    import kombi
    import kombi_fall
    kombi_fall.bauen(tmp_path, tage=8)
    v = kombi.vorwaertstest(tmp_path, n_sim=2000, log=lambda *a: None)
    daten = vb.dashboard_daten(pd.DataFrame(), v)
    assert daten["kombi"]["spalten"] == kombi.VORWAERTS_SPALTEN and len(daten["kombi"]["zeilen"]) == len(v)
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    js = (sim + f"\nconst rows = zeilen({json.dumps(daten['kombi'])});\n"
          "console.log(JSON.stringify(['couple_place', '2sur4'].flatMap(a => ['modell', 'schatten'].map(q => kombiBlick(rows, a, q, 0.2)))));")
    (tmp_path / "kombi.js").write_text(js, encoding="utf-8")
    ergebnisse = json.loads(subprocess.run(["node", str(tmp_path / "kombi.js")], capture_output=True, text=True,
                                           check=True).stdout)
    for (art, quelle), k in zip([(a, q) for a in ("couple_place", "2sur4") for q in ("modell", "schatten")], ergebnisse):
        s = v[v["settled"] & (v["art"] == art) & (v["quelle"] == quelle) & (v["ew"] >= 0.2 - 1e-9)]
        g = k["gesamt"]
        assert g["tickets"] == len(s) and g["treffer"] == int(s["treffer"].sum())
        assert g["erw_modell"] == pytest.approx(s["p_modell"].sum()) and g["erw_publikum"] == pytest.approx(s["p_publikum"].sum())
        if len(s):
            assert g["roi"] == pytest.approx(s["div"].sum() / len(s) - 1)
            assert g["abschlag"] == pytest.approx(s["treffer"].sum() / s["p_modell"].sum() - 1)
            assert sum(w["tickets"] for w in k["wochen"]) == len(s)


def test_kombi_chancen_summen():
    import kombi
    import einlauf
    rng = np.random.default_rng(1)
    p = rng.dirichlet(np.ones(9))
    E = einlauf.einlaeufe(p, 4, None, 5000, rng)
    ch = kombi.kombi_chancen(E, np.arange(1, 10), np.ones(9, bool))
    soll = {"dreier": 1, "zwilling": 1, "drilling": 1, "platzzwilling": 3, "2sur4": 6}
    for art, s in soll.items():
        assert sum(ch[art].values()) == pytest.approx(s, abs=1e-3), art
    assert all(k == kombi.kombi_schluessel(k.split("-"), False) for k in ch["drilling"])


def _kombi_pool(tmp_path):
    import kombi
    import kombi_fall
    kombi_fall.bauen(tmp_path, tage=4, rennen=6)
    f = kombi.daten_laden(tmp_path, ab=None)["feld"]
    fk = pd.to_numeric(f["fk_karte"])
    return f.assign(wert=f["p"] * fk - 1, fair=1 / f["p"], wert_sh=f["p_sh"] * fk - 1, fair_sh=1 / f["p_sh"], fk_sieg=fk,
                    settled=True, race="R1C" + f["race_id"].str[-1], course="X")


def test_kombi_dashboard_js(tmp_path):
    import shutil
    import subprocess
    import sys
    import itertools
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    sys.path.insert(0, str(Path(__file__).parent))
    import kombi
    pool = _kombi_pool(tmp_path)
    kw = kombi.dashboard_daten(tmp_path, pool, ab=None, n_sim=2000, log=lambda *a: None)
    assert kw["rennen"] and all(set(r["div"]) == set(kombi.DASH_ARTEN) for r in kw["rennen"].values())
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    pj = {"spalten": list(pool.columns), "zeilen": json.loads(pool.to_json(orient="values"))}
    regeln = ("voll", "gold", "st_vf", "st_f1", "st_fw")
    filter_ = [{"art": a, "chance": "karte", "regel": rg, "steuer": True, "neg": ng, "mr_min": 0, "mr_max": 1, "mr_bis": 0}
               for a in kombi.DASH_ARTEN for rg in regeln for ng in (False, True)]
    filter_ += [{"art": a, "chance": "karte", "regel": rg, "steuer": True, "neg": True, "mr_min": lo, "mr_max": hi, "mr_bis": mb}
                for a in ("zwilling", "dreier") for rg in ("voll", "st_vf", "st_f1")
                for lo, hi, mb in ((0, 1, 2), (0.1, 0.6, 0), (0, 0.5, 3))]
    filter_ += [{"art": a, "chance": "karte", "regel": "voll", "steuer": True, "neg": True, "mr_min": 0, "mr_max": 1,
                 "mr_bis": 0, "fkt": kl} for a in ("zwilling", "drilling")
                for kl in ([False, True, True, True, False], [True, True, False, True, True])]
    assert any(R["c"]["karte"]["neg"] for R in kw["rennen"].values() if "karte" in R["c"])   # Rahmen mit Value < 0
    assert any(R["c"]["karte"].get("f1") not in R["c"]["karte"]["no"] for R in kw["rennen"].values()
               if "karte" in R["c"])                    # Steller faire Quote Nr. 1 auch ohne Rahmen in den Chancen
    js = (sim + f"\nconst pool = zeilen({json.dumps(pj)}), KW = {json.dumps(kw)};\n"
          f"console.log(JSON.stringify({json.dumps(filter_)}.map(f => kombiSim(pool, KW, f).kpi)));")
    (tmp_path / "kb.js").write_text(js, encoding="utf-8")
    erg = json.loads(subprocess.run(["node", str(tmp_path / "kb.js")], capture_output=True, text=True, check=True).stdout)
    for f, k in zip(filter_, erg):                         # Nachrechnung in Python
        n, ordnung = kombi.DASH_ARTEN[f["art"]][1], kombi.DASH_ARTEN[f["art"]][2]
        tickets = treffer = 0
        aus = 0.0
        for rid, g in pool.groupby("race_id"):
            R = kw["rennen"].get(rid)
            if not R or f["art"] not in R["div"] or "karte" not in R["c"]:
                continue
            C = R["c"]["karte"]
            schwelle = kombi.VF_GOLD if f["regel"] == "gold" else kombi.VF_SILBER
            q = g[g["no"].isin(C["no"]) & (pd.to_numeric(g["vf"]) >= schwelle - 1e-9)
                  & (f["neg"] | ~g["no"].isin(C["neg"]))]
            if f["mr_min"] > 0 or f["mr_max"] < 1:
                mk = q["no"].map(lambda n: C["mrk"][str(n)])
                q = q[(mk >= f["mr_min"] - 1e-9) & (mk <= f["mr_max"] + 1e-9)]
            if "fkt" in f and not all(f["fkt"]):
                kl = q["no"].map(lambda n: vb.fkt_klasse(C["fz"][str(n)]))
                q = q[kl.map(lambda k: k is not None and not pd.isna(k) and f["fkt"][int(k)])]
            if f["mr_bis"]:
                q = q.assign(_mr=q["no"].map(lambda n: C["mr"][str(n)])).sort_values(["_mr", "no"]).head(f["mr_bis"])
            q = q.sort_values(["vf", "no"], ascending=[False, True])
            stl = {"st_vf": int(q["no"].iloc[0]) if len(q) else None, "st_f1": C.get("f1"),
                   "st_fw": C.get("fw")}.get(f["regel"])
            if f["regel"].startswith("st_") and stl is None:
                continue
            menge = set(int(x) for x in q["no"]) | ({int(stl)} if stl is not None else set())
            if len(menge) < n:
                continue
            nos = sorted(menge)
            ks = [kombi.kombi_schluessel(c, ordnung) for c in
                  (itertools.permutations(nos, n) if ordnung else itertools.combinations(nos, n))
                  if stl is None or stl in c]
            div = dict(R["div"][f["art"]])
            tickets += len(ks)
            treffer += sum(k_ in div for k_ in ks)
            aus += sum(div.get(k_, 0) for k_ in ks)
        assert k["tickets"] == tickets and k["treffer"] == treffer, f
        assert k["auszahlung"] == pytest.approx(aus, abs=0.01)
        assert k["gewinn"] == pytest.approx(aus - 1.05 * tickets, abs=0.02)
    assert any(k["tickets"] for k in erg)
    t_ = {(f["art"], f["regel"], f["neg"]): k["tickets"] for f, k in zip(filter_, erg)
          if not f["mr_bis"] and f["mr_min"] == 0 and f["mr_max"] == 1 and "fkt" not in f}
    f_ = [k["tickets"] for f, k in zip(filter_, erg) if "fkt" in f]
    assert f_[0] <= t_[("zwilling", "voll", True)] and 0 < f_[1] < t_[("zwilling", "voll", True)]   # FK↔Toto-Klassen
    assert t_[("zwilling", "gold", False)] < t_[("zwilling", "voll", False)]   # nur Gold: weniger Kombinationen
    assert t_[("zwilling", "st_vf", False)] < t_[("zwilling", "voll", False)]  # Steller: weniger Kombinationen
    assert t_[("zwilling", "voll", True)] > t_[("zwilling", "voll", False)]    # mit Value < 0: mehr Kombinationen
    m_ = {(f["art"], f["regel"], f["mr_min"], f["mr_max"], f["mr_bis"]): k["tickets"] for f, k in zip(filter_, erg) if f["neg"] and "fkt" not in f}
    assert m_[("zwilling", "voll", 0, 1, 2)] < m_[("zwilling", "voll", 0, 1, 0)]   # höchstens 2 Rahmen-Pferde
    assert m_[("dreier", "voll", 0, 1, 2)] == 0                                    # Dreier braucht 3 Pferde
    R0 = next(R["c"]["karte"] for R in kw["rennen"].values() if "karte" in R["c"] and R["c"]["karte"]["no"])
    assert set(R0["mr"]) == set(R0["mrk"]) == {str(n) for n in R0["no"]}


def test_kombi_liste_js(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    (tmp_path / "kl.js").write_text(sim + "\nconsole.log(JSON.stringify([kombiListe([1,4,7],3,true).length,"
                                    "kombiListe([1,4,7,9],3,false),kombiListe([2,5,8],2,false)]));", encoding="utf-8")
    a, b, c = json.loads(subprocess.run(["node", str(tmp_path / "kl.js")], capture_output=True, text=True, check=True).stdout)
    assert a == 6 and b == ["1-4-7", "1-4-9", "1-7-9", "4-7-9"] and c == ["2-5", "2-8", "5-8"]


def test_nichtstarter_ohne_einsatz(tmp_path):
    pool = _zufallspool(tmp_path)
    assert pool["nr"].any() and not pool["nr"].all()            # Status NON_PARTANT aus pmu_runners gelesen
    f = vb.FilterConfig(minw=0.2, mode="none", min_kelly=0.05, je_veranstaltung=7, eins_je_rennen=True)
    st = vb.StakingConfig("kelly8", wettart="sieg")
    p0 = pool.assign(nr=False)
    b0 = vb.simulate(p0, f, st).bets_df
    weg = list(zip(b0["race_id"], b0["no"]))[:2]               # zwei Picks nachträglich Nichtstarter
    p1 = p0.assign(nr=[(r, n) in weg for r, n in zip(p0["race_id"], p0["no"])])
    b1 = vb.simulate(p1, f, st).bets_df
    # kein Einsatz auf die Nichtstarter, kein anderes Pferd rückt nach, die übrigen Picks bleiben dieselben
    assert len(b1) == len(b0) - 2 and not set(zip(b1["race_id"], b1["no"])) & set(weg)
    assert set(zip(b1["race_id"], b1["no"])) == set(zip(b0["race_id"], b0["no"])) - set(weg)


def test_nicht_vollblut_rennen(tmp_path):
    """Araber-, Anglo-Araber- und AQPS-Rennen (Bedingungstext pmu_races) werden erkannt, Vollblutrennen nicht."""
    texte = {
        "A": ("Pour chevaux de 4 ans et au-dessus inscrits à la naissance au Stud-Book arabe de leur pays d'origine "
              "affilié à la WAHO.", "INCONNU", "FRENCH ARABIAN BREEDERS' CHALLENGE"),
        "B": ("Pour pouliches de 3 ans inscrites au Stud-Book arabe.", "QUALIFICATION_ACCAF", "PRIX HAYYAN"),
        "C": ("Pour chevaux nés et élevés en France, inscrits au Stud-Book Anglo-Arabe, comptant au moins 37, 5 % de "
              "sang arabe.", "COURSE_A_CONDITIONS", "PRIX DE LA GIRONDE"),
        "D": ("Pour poulains de 4 ans n'étant pas de race pur-sang, nés et élevés en France.", "COURSE_A_CONDITIONS",
              "PRIX YVES PRIOUZEAU"),
        "E": ("Pour chevaux de 4 ans et au-dessus. La référence applicable sera +26.", "HANDICAP", "HANDICAP DE LA MAINE"),
        "F": ("Pour poulains entiers et hongres de 2 ans n'ayant jamais gagné.", "COURSE_A_CONDITIONS", "PRIX NONOALCO"),
    }
    df = pd.DataFrame([{"race_id": k, "c_conditions": c, "categorie": kat, "race_name": n, "finish_order": None}
                       for k, (c, kat, n) in texte.items()])
    pfad = tmp_path / "20261101.parquet"
    df.to_parquet(pfad)
    assert vb._nicht_vollblut(pfad) == {"A", "B", "C", "D"}
    assert vb._nicht_vollblut(None) == set()


def test_kombi_dashboard_ohne_runners_zeile(tmp_path):
    """Pferde der Karte ohne pmu_runners-Zeile (z. B. heutiger Tag) und Status-Spalte: kein Abbruch, NR wird erkannt."""
    import kombi
    import kombi_fall
    kombi_fall.bauen(tmp_path, tage=3, rennen=4)
    for i, p in enumerate(sorted((tmp_path / "parquet" / "pmu_runners").glob("*.parquet"))):
        ru = pd.read_parquet(p)
        ru["status"] = "PARTANT"
        if i == 0:
            ru = ru.iloc[2:]                                  # zwei Starter fehlen ganz
        if i == 1:
            ru.loc[ru.index[0], "status"] = "NON_PARTANT"
        ru.to_parquet(p)
    f = kombi.daten_laden(tmp_path, ab=None)["feld"]
    assert f["nr"].dtype == bool and f["nr"].sum() == 1
    fk = pd.to_numeric(f["fk_karte"])
    pool = f.assign(wert=f["p"] * fk - 1, wert_sh=f["p_sh"] * fk - 1)
    kw = kombi.dashboard_daten(tmp_path, pool, ab=None, n_sim=500, log=lambda *a: None)
    assert kw["rennen"]


def test_weglassen_und_platz_lambda():
    """pm.weglassen trifft Namen und Präfixe samt _rk/_dz; Platzerwartung mit Markt-λ wie einlauf.platz_chance."""
    import einlauf
    import power_modell as pm
    import racecard as rc
    X = pd.DataFrame({c: [1.0] for c in ["formz_pos_vb", "formz_pos_vb_rk", "formz_pos", "arr", "arr_dz"]})
    assert list(pm.weglassen(X, ["formz_pos_vb", "arr"], log=lambda *a: None).columns) == ["formz_pos"]
    assert pm.weglassen(X, None) is X
    q = [2.5, 4.0, 6.0, 9.0, 12.0, 20.0, 25.0, 40.0]
    h = pd.DataFrame({"race_id": "R", "odds_final": q, "n_runners": len(q)})
    lam = [1.0, 0.83, 0.70, 0.7, 0.7]
    p = (1 / np.array(q)) / (1 / np.array(q)).sum()
    assert np.allclose(rc.platz_erwartung(h, lam).to_numpy(), einlauf.platz_chance(p, 3, lam))
    assert np.allclose(rc.platz_erwartung(h).to_numpy(), einlauf.platz_chance(p, 3, einlauf.VORGABE))


def test_markt_je_segment():
    """Faire Chance mit Zusatzinfo nur im Segment B: dort fair_koef > 0 und kleinerer Abstand zum Markt."""
    import power_modell as pm
    rng = np.random.default_rng(4)
    zeilen = []
    for r in range(1200):
        seg = "A" if r % 2 else "B"
        q = rng.dirichlet(np.ones(8) * 2)
        x = rng.normal(0, 1, 8)
        u = np.log(q) + (0.8 * x if seg == "B" else 0)
        w = rng.choice(8, p=np.exp(u) / np.exp(u).sum())
        fair = np.exp(np.log(q) + (0.8 * x if seg == "B" else 0.3 * rng.normal(0, 1, 8)))
        fair /= fair.sum()
        zeilen += [{"r": f"R{r}", "p": fair[i], "q": 1 / q[i], "w": int(i == w), "s": seg} for i in range(8)]
    d = pd.DataFrame(zeilen)
    t = pm.markt_je_segment(d["p"], d["q"], d["w"], d["r"], d["s"]).set_index("segment")
    assert t.loc["B", "fair_z"] > 4 and t.loc["B", "abstand"] < 0 < t.loc["A", "abstand"]
    assert t.loc["A", "rennen"] == 600


def test_toto_ergebnis_js(tmp_path):
    """Zum Toto statt FK: Sieg-Bein mit Toto-Endquote und ohne 5 % Steuer, Einsätze unverändert; ohne Toto bleibt FK."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    bets = [{"won": True, "stake_win": 10, "stake_place": 0, "fk_sieg": 5.0, "toto_end": 4.0, "profit_win": 39.5, "profit_place": 0},
            {"won": False, "stake_win": 10, "stake_place": 0, "fk_sieg": 8.0, "toto_end": 9.0, "profit_win": -10.5, "profit_place": 0},
            {"won": True, "stake_win": 5, "stake_place": 0, "fk_sieg": 3.0, "toto_end": None, "profit_win": 9.75, "profit_place": 0}]
    for i, b_ in enumerate(bets):
        b_.update(date="2026110" + str(1 + i // 2), profit=b_["profit_win"])
    tage = [{"date": "20261101", "bank": 1029.0, "profit": 29.0}, {"date": "20261102", "bank": 1038.75, "profit": 9.75}]
    (tmp_path / "t.js").write_text(sim + f"\nconst b = {json.dumps(bets)}, d = {json.dumps(tage)};\n"
                                   "console.log(JSON.stringify([totoErgebnis(b), totoVerlauf(b, d, 1000)]));", encoding="utf-8")
    r, (b2, d2) = json.loads(subprocess.run(["node", str(tmp_path / "t.js")], capture_output=True, text=True, check=True).stdout)
    # Steuer 0,5 + 0,5 € zurück (Wette 3 ohne Toto: FK mit Steuer), Sieg 1 zum Toto 4,0 statt FK 5,0: −10 €
    assert r["diff"] == pytest.approx(-9.0) and r["profit"] == pytest.approx(29.75) and r["ohne"] == 1
    assert r["roi"] == pytest.approx(29.75 / 25)
    assert [x["bank"] for x in d2] == [1020.0, 1029.75] and b2[1]["bank_start"] == 1000 and b2[2]["bank_start"] == 1020.0


def test_festkurse_uebernehmen(tmp_path):
    """Zweiter Kartenlauf: Festkurse je Rennen und Startnummer aus der gespeicherten Karte übernehmen."""
    import racecard as rc
    alt = {"festkurse_stand": "10:12", "festkurse_bahnen": {"DEAUVILLE": "10:12"},
           "races": {"R1": {"runners": [{"no": 1, "fk": {"sieg": 4.5, "toto": 5.0}}, {"no": 2, "fk": {"sieg": 9.0}}]},
                     "R2": {"runners": [{"no": 1, "fk": {"toto": 3.1}}]}}}
    p = tmp_path / "racecard_20261107_daten.json"
    p.write_text(json.dumps(alt), encoding="utf-8")
    neu = {"races": {"R1": {"runners": [{"no": 1}, {"no": 2}, {"no": 3}]}, "R2": {"runners": [{"no": 1}]},
                     "R3": {"runners": [{"no": 1}]}}}
    mit = rc.festkurse_uebernehmen(neu, p)
    r1 = {x["no"]: x.get("fk") for x in neu["races"]["R1"]["runners"]}
    assert mit == {"R1"} and r1 == {1: {"sieg": 4.5, "toto": 5.0}, 2: {"sieg": 9.0}, 3: None}
    assert neu["races"]["R2"]["runners"][0]["fk"] == {"toto": 3.1} and neu["festkurse_stand"] == "10:12"
    assert rc.festkurse_uebernehmen({"races": {}}, tmp_path / "fehlt.json") == set()


def test_umrechnung_roh():
    """Siegchance aus Rohwerten: die Streuung im Rennen bleibt erhalten (klarer Favorit > Bester im engen Feld)."""
    import numpy as np
    import power_modell as pm
    rennen = np.array(["a"] * 4 + ["b"] * 4)
    pred = np.array([0.9, 0.5, 0.4, 0.2, 0.55, 0.5, 0.48, 0.47])       # a: einer ragt heraus, b: eng
    roh = pm._skala_im_rennen(pred, rennen, "roh")
    z = pm._skala_im_rennen(pred, rennen, "z")
    assert abs(roh[:4].sum()) < 1e-12 and abs(roh[0] - 0.4) < 1e-12
    assert abs(z[:4].std() - 1) < 1e-9 and abs(z[4:].std() - 1) < 1e-9
    p_roh = pm._softmax_im_rennen(5 * roh, rennen)
    p_z = pm._softmax_im_rennen(1.0 * z, rennen)
    assert p_roh[0] > 0.6 and p_roh[4] < 0.35                      # roh: Favorit in a klar vor Favorit in b
    assert abs(p_z[0] - p_z[4]) < 0.12                             # z: beide Favoriten fast gleich
    assert pm.UMRECHNUNG == "roh"
    w = np.array([1, 0, 0, 0, 0, 1, 0, 0.0])
    assert abs(pm.sieg_logloss_np(pred, rennen, w) - pm.markt_test(pred, rennen, w, np.full(8, 4.0))["logloss_power"]) < 1e-3


def test_uebersetzen_zeitgrenze_und_fehlerfolge(tmp_path, monkeypatch):
    """Übersetzung hängt nicht: Zeitgrenze bricht ab (Bisheriges bleibt im Cache), ein dauernd scheiternder Dienst
    wird nach FEHLER_MAX Fehlern in Folge übersprungen."""
    import uebersetzen as ue
    texte = [f"Texte {i}." for i in range(30)]
    aufrufe = []

    def langsam(teil):
        aufrufe.append(len(teil))
        return [t + " (de)" for t in teil]
    erg = ue.uebersetze(texte, tmp_path, uebersetzer=langsam, zeit_max_s=0)
    assert all(v is None for v in erg.values()) and not aufrufe          # Grenze 0: keine Anfrage
    erg = ue.uebersetze(texte, tmp_path, uebersetzer=langsam, zeit_max_s=60)
    assert all(v for v in erg.values())

    zaehler = {"kaputt": 0, "gut": 0}

    def kaputt(t):
        zaehler["kaputt"] += 1
        raise ConnectionError("weg")

    def gut(t):
        zaehler["gut"] += 1
        return t + " (de)"
    monkeypatch.setattr(ue, "_dienste", lambda: [("Kaputt", kaputt), ("Gut", gut)])
    fn = ue._standard_uebersetzer()
    out = fn([f"Satz {i}." for i in range(20)])
    assert all(out) and zaehler["kaputt"] == ue.FEHLER_MAX and zaehler["gut"] == 20


def test_dead_heat_halber_festkurs_sieg(tmp_path):
    """Dead Heat um den Sieg: beide Pferde auf Platz 1 zählen als Sieger (der Einlauf nennt nur eins), der Festkurs
    Sieg zählt halb, Platz voll; Python und Dashboard rechnen gleich."""
    d = "20260105"
    rid = f"{d}R1C1"
    runners = [_runner(i, {3: 0.3, 5: 0.3, 2: 0.25}.get(i, 0.03), fk=6.0, platz=2.0, wert=1.4) for i in range(1, 9)]
    j, pq = _tag(tmp_path, d, [_rennen(rid, runners)], {rid: "3 - 2 - 7 - 1"})   # PMU: nur das erste DH-Pferd
    (tmp_path / "pmu_runners").mkdir()
    pd.DataFrame({"race_id": rid, "saddle_no": list(range(1, 9)), "odds_final": 6.0, "status": "PARTANT",
                  "finish_pos": [4, 2, 1, 6, 1, 7, 3, 8]}).to_parquet(tmp_path / "pmu_runners" / f"{d}.parquet")
    pool = vb.load_folder(tmp_path, ab=None)
    s = pool.set_index("no")
    assert bool(s.loc[3, "won"]) and bool(s.loc[5, "won"]) and s.loc[5, "pos"] == 1
    assert s.loc[3, "sieger_n"] == 2 and s.loc[2, "sieger_n"] == 2 and bool(s.loc[5, "placed"]) and not s.loc[2, "won"]
    # 10 € je Bein, FK Sieg 6,0 → bei Dead Heat 3,0: Gewinn 10 · (3 − 1) − 0,50 Steuer = 19,50; Platz 2,0 voll: 9,50
    assert vb._bein(10, 6.0, True, 2) == (19.5, 0.5) and vb._bein(10, 6.0, True) == (49.5, 0.5)
    res = vb.simulate(pool, vb.FilterConfig(minw=0, mode="none"), vb.StakingConfig("level10", wettart="ew"))
    b = res.bets_df.set_index("no")
    assert b.loc[3, "profit_win"] == 19.5 and b.loc[5, "profit_win"] == 19.5 and b.loc[5, "profit_place"] == 9.5
    assert b.loc[2, "profit_win"] == -10.5
    js = _node_sim(pool, [[vars(vb.FilterConfig(minw=0, mode="none")), "level10", "ew"]])[0]
    assert sorted(x["profit_win"] for x in js["bets"]) == sorted(res.bets_df["profit_win"])
    assert js["kpi"]["bank"] == pytest.approx(res.kpi_dict["bank"])


def test_ohne_blinde_claude_json(tmp_path):
    """Seit 11/2026 nur noch die Marktdatei: schreiben(blind=False) legt keine _claude.json an, die Marktdatei trägt
    die Rennart; tipp_auswertung liest sie ohne blinde Datei."""
    import claude_export as ce
    import racecard as rc
    import tipp_auswertung as ta_
    assert rc.CLAUDE_BLIND is False
    daten = {"date": "2026-11-15", "races": {"20261115R1C1": {"race_id": "20261115R1C1", "type": "Handicap",
             "runners": [{"no": 1, "horse": "A", "prono": {"sel": {"rank": 1, "cote_dec": 3.0}}}]}}}
    (tmp_path / "racecards").mkdir()
    p = ce.schreiben(daten, tmp_path / "racecards" / "racecard_20261115_claude.json", blind=False)
    assert p.name == "racecard_20261115_markt.json" and p.exists()
    assert not (tmp_path / "racecards" / "racecard_20261115_claude.json").exists()
    prog = ta_._prognose(tmp_path, "20261115")
    assert list(prog["typ"]) == ["Handicap"] and list(prog["prog_rang"]) == [1]


def test_hoechster_kelly_und_wert_je_rennen():
    pool = pd.DataFrame({"race_id": ["A", "A", "A", "B", "B"], "no": [1, 2, 3, 1, 2], "nr": [False, False, True, False, False],
                         "wert": [0.30, 0.20, 0.90, 0.10, 0.10], "fk_sieg": [11.0, 3.0, 2.0, 5.0, 5.0]})
    k = vb._bester_im_rennen(pool, vb.kelly_anteil(pool))          # Kelly: A1 0,03, A2 0,10, B gleich (beide)
    assert list(k) == [False, True, False, True, True]
    w = vb._bester_im_rennen(pool, pool["wert"].astype(float))      # Wert: A1 (Nichtstarter A3 zählt nicht)
    assert list(w) == [True, False, False, True, True]


def test_festkurs_rang():
    assert vb.festkurs_rang([3.0, None, 8.0, 3.0, 20.0]) == [0.1667, None, 0.6667, 0.1667, 1.0]
    assert vb.festkurs_rang([5.0, None]) == [None, None]


def test_modell_rang_nach_siegchance_wie_karte():
    rn = {"race_id": "20261201R1C1", "reunion": 1, "race_no": 1, "course": "X", "runners": [
        _runner(1, 0.30, fk=4.0, p=120), _runner(2, 0.40, fk=3.0, p=110), _runner(3, 0.20, fk=6.0, p=120),
        _runner(4, 0.10, fk=12.0, p=100)]}
    z = {r["no"]: r for r in vb._pferde_rennen(rn, "20261201")}
    assert [z[i]["mrang"] for i in (1, 2, 3, 4)] == [2, 1, 3, 4]          # Rang nach Siegchance, nicht nach power.p
    assert all(z[i]["mrang"] == z[i]["rank_fq"] for i in (1, 2, 3, 4))     # = Rang der fairen Quote
    assert [z[i]["mrang_rk"] for i in (1, 2, 3, 4)] == [0.3333, 0.0, 0.6667, 1.0]   # (Rang − 1) ÷ (Starter − 1)
    pool = pd.DataFrame(list(z.values())).assign(nr=False)
    sel = vb.auswahl(pool.assign(wert=0.1), vb.FilterConfig(minw=0.0, mode="none", max_rang=2))
    assert sorted(sel["no"]) == [1, 2]
    sel = vb.auswahl(pool.assign(wert=0.1), vb.FilterConfig(minw=0.0, mode="none", mr_rang_min=0.5, mr_rang_max=1.0))
    assert sorted(sel["no"]) == [3, 4]


def test_fkt_klassen_python_gleich_js(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    zs = [None, -3.0, -2.0, -1.5, -1.0, -0.2, 0.0, 1.0, 1.5, 2.0, 2.0001, 4.0]
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    (tmp_path / "f.js").write_text(sim + f"\nconsole.log(JSON.stringify({json.dumps(zs)}.map(fktKlasse)));", encoding="utf-8")
    js = json.loads(subprocess.run(["node", str(tmp_path / "f.js")], capture_output=True, text=True, check=True).stdout)
    assert js == [vb.fkt_klasse(z) for z in zs] == [None, 0, 1, 1, 2, 2, 2, 2, 3, 3, 4, 4]
    assert vb.fkt_z(5.0, None) is None and vb.fkt_z(5.0, 5.0) == round(-vb.FKT_MITTEL / vb.FKT_SD, 4)


def test_eins_je_rennen_nach_mass():
    import pandas as pd
    # ein Rennen, drei Pferde: Kelly, Value, Value-Faktor und Modell-Rang zeigen jeweils auf ein anderes
    pool = pd.DataFrame({"date": "20261204", "race": "R1C1", "race_id": "20261204R1C1", "no": [1, 2, 3],
                         "wert": [0.20, 0.60, 0.10], "fk_sieg": [2.0, 11.0, 6.0],   # Kelly 0,20 · 0,06 · 0,02
                         "vf": [1.06, 1.10, 1.40], "mrang": [2, 3, 1], "rank_fq": [2, 3, 1]})
    beste = {n: list(vb.beste_je_veranstaltung(pool, 0, True, n)["no"]) for n in ("kelly", "wert", "vf", "mrang")}
    assert beste == {"kelly": [1], "wert": [2], "vf": [3], "mrang": [3]}
    # Gleichstand im Maß: der höhere Kelly-Anteil; fehlender Modell-Rang zählt wie der Rang der fairen Quote
    pool["vf"] = 1.2
    pool["mrang"] = [None, None, None]
    pool["rank_fq"] = [1, 1, 2]
    assert list(vb.beste_je_veranstaltung(pool, 0, True, "vf")["no"]) == [1]
    assert list(vb.beste_je_veranstaltung(pool, 0, True, "mrang")["no"]) == [1]


def test_grenzrang_kelly_wie_wett_agent():
    import pandas as pd
    # Rang 1–2 immer, Rang 3 nur mit dem höchsten Kelly-Anteil der gefilterten im Rennen (Wett-Agent: modell_tipps)
    def pool(fk7):
        return pd.DataFrame({"date": "20261204", "race": "R1C1", "race_id": "20261204R1C1", "no": [1, 4, 7, 9],
                             "wert": [0.2, 0.05, 0.3 * fk7 - 1, 0.2 * 40 - 1], "fk_sieg": [3.0, 3.0, fk7, 40.0],
                             "mrang": [1, 2, 3, 4], "rank_fq": [1, 2, 3, 4]})
    nos = lambda p: sorted(vb._grenzrang_kelly(p[p["mrang"] <= 3], 3)["no"])
    assert nos(pool(8.0)) == [1, 4, 7]           # Nr. 7: 1,4 ÷ 7 = 0,20 > Nr. 1 0,10
    assert nos(pool(4.0)) == [1, 4]              # Nr. 7: 0,2 ÷ 3 = 0,067 < 0,10
    f = vb.FilterConfig(minw=0.0, mode="none", max_rang=3, grenzrang_kelly=True)
    assert sorted(vb.auswahl(pool(8.0), f)["no"]) == [1, 4, 7]
    assert sorted(vb.auswahl(pool(8.0), vb.FilterConfig(minw=0.0, mode="none", max_rang=3))["no"]) == [1, 4, 7]
    assert sorted(vb.auswahl(pool(4.0), vb.FilterConfig(minw=0.0, mode="none", max_rang=3))["no"]) == [1, 4, 7]


def test_rennart_altersklasse_und_starterzahl(tmp_path):
    pool = _zufallspool(tmp_path)
    assert set(pool["rennart"].dropna()) == {"Handicap", "Conditions", "Claimer", "Group 3"}
    assert pool["rennart"].isna().any()                                # Rennen ohne Rennart
    assert set(pool["alter_kl"].dropna()) == {"2yo", "3yo", "3yo+", "4yo+"}
    ohne = vb.auswahl(pool, vb.FilterConfig(minw=0.0, mode="none"))
    ha = vb.auswahl(pool, vb.FilterConfig(minw=0.0, mode="none", rennarten=("Handicap",)))
    assert len(ha) and (ha["rennart"] == "Handicap").all() and len(ha) == (ohne["rennart"] == "Handicap").sum()
    assert vb.auswahl(pool, vb.FilterConfig(minw=0.0, mode="none", rennarten=())).empty
    ak = vb.auswahl(pool, vb.FilterConfig(minw=0.0, mode="none", altersklassen=("3yo+", "4yo+")))
    assert len(ak) == ohne["alter_kl"].isin(["3yo+", "4yo+"]).sum() > 0
    n = vb.auswahl(pool, vb.FilterConfig(minw=0.0, mode="none", n_min=7, n_max=10))
    assert len(n) == ohne["n"].between(7, 10).sum() > 0


def test_altersklasse_aus_karte_sonst_aus_den_altern():
    assert vb.altersklasse_von({"age": "TROIS_ANS_ET_PLUS", "runners": []}) == "3yo+"
    assert vb.altersklasse_von({"age": "DEUX_ANS"}) == "2yo"
    r = lambda *alter: {"age": None, "runners": [{"no": i, "age": a} for i, a in enumerate(alter)]}
    assert vb.altersklasse_von(r(3, 3, 3)) == "3yo"
    assert vb.altersklasse_von(r(3, 4, 6)) == "3yo+"
    assert vb.altersklasse_von(r(4, 7)) == "4yo+"
    assert vb.altersklasse_von(r()) is None
    assert vb.rennart_von({"type": "Handicap"}) == "Handicap" and vb.rennart_von({}) is None

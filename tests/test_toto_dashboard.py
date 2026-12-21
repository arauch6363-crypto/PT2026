"""Tests für den Toto-Teil des Value-Dashboards (toto_dashboard.py, totoStrategien im Template, Arbeitspaket 4)."""
import json
import random
import shutil
import subprocess
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

import toto_dashboard as td
import toto_modell as tm
import value_bets as vb
import wettregel
from test_toto_modell import START, ablage
from test_value_bets import _zufallspool


def _schatten(tmp_path, pool, version_je_tag, seed=3):
    """Schattendateien für die Tage des Pools: je Starter Toto-Value, Markt-Siegchance usw.; Version je Tag."""
    rnd = random.Random(seed)
    for d, ver in version_je_tag.items():
        p = pool[pool["date"] == d]
        if p.empty:
            continue
        zeilen = []
        for rid, g in p.groupby("race_id"):
            ms = np.array([rnd.random() + 0.05 for _ in range(len(g))])
            ms /= ms.sum()
            for (_, r), m in zip(g.iterrows(), ms):
                q2 = round(rnd.uniform(1.5, 40), 1)
                zeilen.append({"race_id": rid, "no": int(r["no"]), "p_power": round(rnd.random() + 0.01, 3),
                               "toto_2": q2, "markt_siegchance": m, "endquote_prognose": q2 * rnd.uniform(0.8, 1.2),
                               "sieger_abschlag": 0.97, "toto_value": round(rnd.uniform(-0.5, 0.6), 3),
                               "modell_version": ver})
        z = tmp_path / "toto" / "schatten"
        z.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(zeilen).to_csv(z / f"schatten_{d}.csv", index=False)


@pytest.fixture
def pool_sch(tmp_path):
    pool = _zufallspool(tmp_path)
    tage = sorted(pool["date"].unique())
    _schatten(tmp_path, pool, {tage[0]: "platzhalter", **{t: "v1" for t in tage[1:]}})
    sch = td.schatten_lesen(tmp_path)
    return pool, sch, td.spalten(pool, sch), tage


# ---------------------------------------------------------------- Python
def test_spalten_verknuepfen_ueber_race_id_und_nummer(pool_sch):
    pool, sch, p2, tage = pool_sch
    assert len(p2) == len(pool) and set(td.SPALTEN.values()) <= set(p2.columns)
    r = sch.iloc[5]
    z = p2[(p2["race_id"] == r["race_id"]) & (p2["no"] == r["no"])].iloc[0]
    assert z["t_tv"] == pytest.approx(r["toto_value"]) and z["t_ver"] == r["modell_version"]
    assert (p2.loc[p2["date"] == tage[0], "t_ver"].dropna() == "platzhalter").all()


def test_spalten_ohne_schatten_leer(tmp_path):
    pool = _zufallspool(tmp_path)
    p2 = td.spalten(pool, td.schatten_lesen(tmp_path))
    assert p2["t_tv"].isna().all() and len(p2) == len(pool)


def test_fit_nur_eingefrorene_versionen_und_kumuliert(pool_sch):
    _, _, p2, tage = pool_sch
    f = td.fit(p2)
    assert f["tage"] and tage[0] not in [t["date"] for t in f["tage"]]          # Platzhalter-Tag zählt nicht
    n = [t["m1"]["rennen"] for t in f["tage"]]
    assert n == sorted(n) and n[-1] > 0                                          # kumuliert
    letzt = f["tage"][-1]
    assert {"modell", "markt_2", "markt_end", "power", "gegen_markt_2"} <= set(letzt["m1"])
    assert letzt["m2"]["starter"] > letzt["m2"]["sieger"] > 0
    json.dumps(f)


def test_training_und_fristen(tmp_path):
    ablage(tmp_path, 8)
    tm.trainieren(tmp_path, START + timedelta(days=8), log=lambda *_: None)
    tr = td.training(tmp_path)
    assert [v["version"] for v in tr["versionen"]] == [1]
    assert {z["merkmal"] for z in tr["aktuell"]["m1"]} == set(tm.M1_MERKMALE)
    assert all(z["se"] is not None for z in tr["aktuell"]["m2"])
    assert {"markt", "power"} <= set(tr["aktuell"]["markt_power"])                   # Gewichte Markt : Power (Q67)
    assert {"markt", "power", "markt_se", "power_se"} == set(tr["aktuell"]["m1_anker"])   # Anker von Modell 1 (ab v4)
    fr = td.fristen(tr)
    assert fr["ab"] == wettregel.frist_ab() and fr["pruefung_bis"] == "2027-03-10"   # Regel A/B ab 16.12.: neue Auswahl, Frist neu
    assert fr["frueher_anzeiger"] == str(START + timedelta(days=8 + 28))
    json.dumps(td.bericht(tmp_path, pd.DataFrame(), None))


def test_ergaenzen_faengt_fehler(tmp_path, monkeypatch):
    pool = _zufallspool(tmp_path)
    monkeypatch.setattr(td, "bericht", lambda *a, **k: 1 / 0)
    meldung = []
    p2, bericht = td.ergaenzen(tmp_path, pool, log=meldung.append)
    assert bericht is None and p2 is pool and "ZeroDivisionError" in meldung[0]


def test_dashboard_daten_mit_toto(pool_sch, tmp_path):
    _, sch, p2, _ = pool_sch
    d = vb.dashboard_daten(p2, td.bericht(tmp_path, p2, sch))
    assert "t_tv" in d["spalten"] and d["toto"]["schwellen"] == wettregel.schwellen()
    assert vb.dashboard_daten(p2)["toto"] is None


# ---------------------------------------------------------------- Wettregel: Schwellen und Frist
def _regeldatei(tmp_path, eintraege):
    p = tmp_path / "wr.json"
    p.write_text(json.dumps({"eintraege": eintraege}), encoding="utf-8")
    return p


def test_frist_ab_nur_bei_auswahl_oder_schwellen(tmp_path):
    f = {"st": "kelly8", "mr": "3", "vf": "1.05"}
    s = {"toto_value_b": 0.0, "toto_kandidat": 0.1}
    p = _regeldatei(tmp_path, [{"ab": "2026-12-07", "filter": f, "schwellen": s},
                               {"ab": "2026-12-08", "filter": {**f, "st": "agent"}, "einsatz": {"kelly": 0.1}}])
    assert wettregel.frist_ab(p) == "2026-12-07"                                  # reine Einsatz-Änderung (Q50)
    p = _regeldatei(tmp_path, [{"ab": "2026-12-07", "filter": f, "schwellen": s},
                               {"ab": "2026-12-20", "filter": f, "schwellen": {**s, "toto_kandidat": 0.15}}])
    assert wettregel.frist_ab(p) == "2026-12-20"
    assert wettregel.schwellen("2026-12-10", p)["toto_kandidat"] == 0.1
    assert wettregel.schwellen(datei=p)["toto_kandidat"] == 0.15
    p = _regeldatei(tmp_path, [{"ab": "2026-12-07", "filter": f}, {"ab": "2026-12-09", "filter": {**f, "vf": "1.1"}}])
    assert wettregel.frist_ab(p) == "2026-12-09" and wettregel.schwellen(datei=p) == wettregel.SCHWELLEN_VORGABE


# ---------------------------------------------------------------- Seite: totoStrategien (node)
def _node(pool, aufrufe):
    node = shutil.which("node")
    if not node:
        pytest.skip("node fehlt")
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    js = (sim + f"\nconst pool = zeilen({json.dumps(vb.dashboard_daten(pool))});\n"
          f"const A = {json.dumps(aufrufe)};\n"
          "console.log(JSON.stringify(A.map(x => totoStrategien(pool, ...x))));")
    return json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout)


F = {"chance": "karte", "minw": 0, "mode": "none", "mode_value": 0, "top": "beides", "min_kelly": 0,
     "je_veranstaltung": 0, "eins_je_rennen": False, "max_rang": 0, "min_faktor": 0}
S = {"toto_value_b": 0.0, "toto_kandidat": 0.1}


def _gewinn(rs):
    return sum(r["toto_end"] / max(r["sieger_n"] or 1, 1) - 1 if r["won"] else -1 for r in rs)


def test_strategien_wie_von_hand(pool_sch):
    _, _, p2, tage = pool_sch
    T = _node(p2, [[F, S, "2000-01-01"]])[0]
    assert T["tage"] == tage[1:]                                                  # nur Tage mit eingefrorener Version
    rows = [r for r in vb.dashboard_daten(p2)["zeilen"]]
    sp = vb.dashboard_daten(p2)["spalten"]
    rows = [dict(zip(sp, r)) for r in rows]
    wertbar = [r for r in rows if r["settled"] and r["nr"] is not True and (r["toto_end"] or 0) > 1]
    C = [r for r in wertbar if r["date"] in T["tage"] and r["t_ver"] == "v1" and r["t_tv"] >= 0.1 - 1e-9]
    st = T["strategien"]
    assert st["C"]["gesamt"]["n"] == len(C) and st["C"]["gesamt"]["gewinn"] == pytest.approx(_gewinn(C))
    assert st["B"]["gesamt"]["n"] <= st["A"]["gesamt"]["n"]
    assert st["D"]["gesamt"]["n"] == st["B"]["gesamt"]["n"] + st["D_zusatz"]["gesamt"]["n"]
    assert st["D"]["gesamt"]["gewinn"] == pytest.approx(st["B"]["gesamt"]["gewinn"] + st["D_zusatz"]["gesamt"]["gewinn"])
    v = T["verlauf"][-1]
    assert v["A"] == pytest.approx(st["A"]["gesamt"]["gewinn"]) and v["D"] == pytest.approx(st["D"]["gesamt"]["gewinn"])
    assert T["a_alle"]["gesamt"]["n"] >= st["A"]["gesamt"]["n"]                   # A rückwirkend über alle Tage


def test_strategien_ab_teilt_ehrlich_und_rueckwirkend(pool_sch):
    _, _, p2, tage = pool_sch
    ab = f"{tage[2][:4]}-{tage[2][4:6]}-{tage[2][6:]}"
    T = _node(p2, [[F, S, ab]])[0]
    for k, x in T["strategien"].items():
        assert x["ehrlich"]["n"] + x["rueckwirkend"]["n"] == x["gesamt"]["n"], k


def test_strategien_eins_je_rennen_zusatz_nur_ohne_b(pool_sch):
    _, _, p2, _ = pool_sch
    T0, T1 = _node(p2, [[F, {"toto_value_b": -1, "toto_kandidat": 0.1}, "2000-01-01"],
                        [{**F, "eins_je_rennen": True}, {"toto_value_b": -1, "toto_kandidat": 0.1}, "2000-01-01"]])
    rennen = lambda ks: [k.split("#")[0] for k in ks]
    z0, z1 = rennen(T0["picks"]["D_zusatz"]), rennen(T1["picks"]["D_zusatz"])
    assert z1 and len(z0) <= len(T0["picks"]["C"])
    assert len(z1) == len(set(z1))                                               # mit Haken: höchstens einer je Rennen …
    assert not set(z1) & set(rennen(T1["picks"]["B"]))                           # … und nur in Rennen ohne B-Pick
    assert set(T1["picks"]["D_zusatz"]) <= set(T1["picks"]["C"])


def test_strategien_schwelle_b_hoch_leert_b(pool_sch):
    _, _, p2, _ = pool_sch
    T = _node(p2, [[F, {"toto_value_b": 9, "toto_kandidat": 9}, "2000-01-01"]])[0]
    assert T["strategien"]["B"]["gesamt"]["n"] == 0 and T["strategien"]["C"]["gesamt"]["n"] == 0
    assert T["strategien"]["A"]["gesamt"]["n"] > 0


def test_strategien_e_platz1_modell1_und_f_hoechster_kelly(pool_sch):
    _, _, p2, _ = pool_sch
    T = _node(p2, [[F, S, "2000-01-01"]])[0]
    sp = vb.dashboard_daten(p2)["spalten"]
    rows = [dict(zip(sp, r)) for r in vb.dashboard_daten(p2)["zeilen"]]
    m = [r for r in rows if r["nr"] is not True and r["date"] in T["tage"] and r["t_ver"] == "v1"]

    def bester(mass):
        best = {}
        for r in m:
            x = mass(r)
            if x is not None and (r["race_id"] not in best or x > best[r["race_id"]][1]):
                best[r["race_id"]] = (r, x)
        return [r for r, _ in best.values() if r["settled"] and (r["toto_end"] or 0) > 1]

    def kelly(r):
        q = r["t_eq"] * (r["t_ab"] if (r["t_ab"] or 0) > 0 else 1) - 1
        k = r["t_tv"] / q if q > 0 else None
        return k if k is not None and k > 0 else None

    E, Fk = bester(lambda r: r["t_ms"]), bester(kelly)
    st = T["strategien"]
    assert E and st["E"]["gesamt"]["n"] == len(E) and st["E"]["gesamt"]["gewinn"] == pytest.approx(_gewinn(E))
    assert st["F"]["gesamt"]["n"] == len(Fk) and st["F"]["gesamt"]["gewinn"] == pytest.approx(_gewinn(Fk))
    assert len({k.split("#")[0] for k in T["picks"]["E"]}) == len(T["picks"]["E"])   # höchstens einer je Rennen
    v = T["verlauf"]
    assert v[-1]["E"] == pytest.approx(st["E"]["gesamt"]["gewinn"]) and v[-1]["F"] == pytest.approx(st["F"]["gesamt"]["gewinn"])
    assert all(x["ver"] == 1 for x in v)                                         # Version je Schattentag (Trainingsmarken)


# ---------------------------------------------------------------- Einsatz der Toto-Strategien (€, Startbank 1.000 €)
def _rhu(x):
    from decimal import ROUND_HALF_UP, Decimal
    return float(Decimal(repr(abs(x))).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) * (1 if x >= 0 else -1)


def _sim_hand(rows, keys, art, regel):
    """Nachgerechnet: zeitliche Folge (Tag, Rennen, Nummer), Bank zu Beginn des Tages, unter 1 € keine Wette."""
    nach = {f"{r['race_id']}#{r['no']}": r for r in rows}
    rs = sorted((nach[k] for k in keys), key=lambda r: (r["date"], r["race_id"], r["no"]))
    bank, tag, bs, wetten = 1000.0, None, 1000.0, {}
    for r in rs:
        if r["date"] != tag:
            tag, bs = r["date"], bank
        if art == "level10":
            roh = 10
        elif art == "level1p":
            roh = 0.01 * bs
        else:
            if regel:
                k = (r["p"] * r["fk_sieg"] - 1) / (r["fk_sieg"] - 1) if r["p"] is not None and (r["fk_sieg"] or 0) > 1 else None
            else:
                q = r["t_eq"] * (r["t_ab"] if (r["t_ab"] or 0) > 0 else 1) - 1
                k = r["t_tv"] / q if q > 0 else None
            roh = bs * k / 8 if k is not None and k > 0 else 0
        st = _rhu(max(0.0, roh))
        if st < 1:
            continue
        g = st * ((r["toto_end"] / max(r["sieger_n"] or 1, 1) - 1) if r["won"] else -1)
        wetten[f"{r['race_id']}#{r['no']}"] = (st, g)
        bank += g
    return wetten


@pytest.mark.parametrize("art", ["kelly8", "level1p", "level10"])
def test_strategien_einsatz_in_euro_wie_von_hand(pool_sch, art):
    _, _, p2, _ = pool_sch
    T1, T = _node(p2, [[F, S, "2000-01-01"], [F, S, "2000-01-01", art]])
    sp = vb.dashboard_daten(p2)["spalten"]
    rows = [dict(zip(sp, r)) for r in vb.dashboard_daten(p2)["zeilen"]]
    assert T["art"] == art and T["start"] == 1000 and T1["art"] == "einheit"
    assert T["picks"] == T1["picks"]                                             # Auswahl unabhängig vom Einsatz
    for k in ("A", "B", "C", "E", "F"):
        w = _sim_hand(rows, T["picks"][k], art, k == "A")
        x = T["strategien"][k]["gesamt"]
        assert x["n"] == len(w), k
        assert x["einsatz"] == pytest.approx(sum(st for st, _ in w.values())), k
        assert x["gewinn"] == pytest.approx(sum(g for _, g in w.values())), k
        assert T["verlauf"][-1][k] == pytest.approx(x["gewinn"]), k
        assert {s: v["st"] for s, v in T["wetten"]["gesamt"][k].items()} == {s: st for s, (st, _) in w.items()}, k
    st = T["strategien"]
    assert st["D"]["gesamt"]["gewinn"] == pytest.approx(sum(v["g"] for v in T["wetten"]["gesamt"]["D"].values()))
    assert st["D_zusatz"]["gesamt"]["gewinn"] == pytest.approx(
        sum(v["g"] for s, v in T["wetten"]["gesamt"]["D"].items() if s in set(T["picks"]["D_zusatz"])))
    if art == "level10":                                                         # fest: das 10-Fache von 1 E
        for k in ("A", "B", "C", "D", "E", "F"):
            assert st[k]["gesamt"]["n"] == T1["strategien"][k]["gesamt"]["n"]
            assert st[k]["gesamt"]["gewinn"] == pytest.approx(10 * T1["strategien"][k]["gesamt"]["gewinn"])


def test_strategien_einsatz_bank_je_zeitraum_neu(pool_sch):
    _, _, p2, tage = pool_sch
    ab = f"{tage[2][:4]}-{tage[2][4:6]}-{tage[2][6:]}"
    T = _node(p2, [[F, S, ab, "level1p"]])[0]
    sp = vb.dashboard_daten(p2)["spalten"]
    rows = [dict(zip(sp, r)) for r in vb.dashboard_daten(p2)["zeilen"]]
    nach = {f"{r['race_id']}#{r['no']}": r for r in rows}
    ehrlich = [k for k in T["picks"]["C"] if nach[k]["date"] >= tage[2]]
    w = _sim_hand(rows, ehrlich, "level1p", False)                               # Bank ab 1.000 € am ersten ehrlichen Tag
    assert T["strategien"]["C"]["ehrlich"]["gewinn"] == pytest.approx(sum(g for _, g in w.values()))
    assert T["verlauf_je"]["ehrlich"][0]["date"] >= tage[2]

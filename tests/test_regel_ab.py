"""Regel A/B (ab 16.12.2026): Auswahl, Einsatz und Auswertung – Python (wettregel, value_bets), Dashboard (JS),
Karte (JS), Wett-Agent (ausloesen, bet_multi) rechnen gleich.

Die Kontrolle auf echten Daten (18.10.–15.12.2026) läuft nur mit REGEL_AB_DASHBOARD = Pfad zu einer
value_dashboard.html (aus Drive, racecards/), sonst wird sie übersprungen.
"""
import importlib.util
from dataclasses import replace
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import value_bets as vb  # noqa: E402
import wettregel as wr  # noqa: E402
from test_value_bets import _zufallspool  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bet_multi", ROOT / "agent_wettstar" / "wettstar-bettor" / "scripts" / "bet_multi.py")
bm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bm)


def _node(js: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node fehlt")
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "t.js").write_text(js, encoding="utf-8")
        return json.loads(subprocess.run([node, str(Path(d) / "t.js")], capture_output=True, text=True,
                                         check=True).stdout)


def _sim_js() -> str:
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    return t[t.index("// SIM-START"):t.index("// SIM-END")]


def _s(no, mrang, wert, vf=1.1, fk=5.0):
    return {"no": no, "mrang": mrang, "wert": wert, "vf": vf, "kelly": None if wert is None else wert / (fk - 1)}


# ------------------------------------------------------------------ Regel (wettregel.ab_rennen)

def test_rang1_mit_value_und_faktor():
    g = wr.ab_rennen([_s(1, 1, 0.2), _s(2, 2, 0.5), _s(3, 3, 0.9)], 8)
    assert list(g) == [1] and g[1]["klasse"] == "B" and g[1]["anteil"] == 0
    assert g[1]["grund"] == "Rang 1, Anteil 0,00 → B"


def test_rang1_mit_value_ohne_faktor_sperrt_rang2():
    # Rang 1 hat Value, aber Faktor < 1,00: keine Wette auf Rang 1, und Rang 2 auch nicht (Rang 1 hat ja Value)
    assert wr.ab_rennen([_s(1, 1, 0.2, vf=0.99), _s(2, 2, 0.5)], 8) == {}


def test_rang2_wenn_rang1_ohne_value_oder_fehlt():
    g = wr.ab_rennen([_s(1, 1, -0.1), _s(2, 2, 0.5)], 8)
    assert list(g) == [2] and g[2]["grund"].startswith("Rang 2, Rang 1 ohne Value")
    assert list(wr.ab_rennen([_s(2, 2, 0.5)], 8)) == [2]                    # Rang 1 fehlt: kein Value
    assert list(wr.ab_rennen([_s(1, 1, None), _s(2, 2, 0.5)], 8)) == [2]    # ohne Festkurs: kein Value
    assert list(wr.ab_rennen([_s(1, 1, 0.0), _s(2, 2, 0.5)], 8)) == [2]     # Value genau 0: kein Value
    assert wr.ab_rennen([_s(1, 1, -0.1), _s(2, 2, 0.5, vf=0.98)], 8) == {}  # Rang 2 ohne Faktor


def test_rang3_nie_und_gleichstand_alle():
    assert wr.ab_rennen([_s(1, 1, -0.1), _s(3, 3, 2.0)], 8) == {}
    # zwei Pferde auf Modell-Rang 1 (Gleichstand): beide gewettet (vom Nutzer am 16.12.2026 entschieden)
    g = wr.ab_rennen([_s(4, 1, 0.1), _s(7, 1, 0.6), _s(9, 3, 0.5)], 8)
    assert sorted(g) == [4, 7] and g[4]["grund"] == "Rang 1 (gleichauf), Anteil 0,00 → B"
    assert sorted(wr.ab_rennen([_s(4, 1, 0.1, vf=0.9), _s(7, 1, 0.6)], 8)) == [7]   # nur die passenden
    # zwei Pferde auf Rang 2, Rang 1 ohne Value: beide
    assert sorted(wr.ab_rennen([_s(1, 1, -0.2), _s(3, 2, 0.2), _s(5, 2, 0.4)], 8)) == [3, 5]


def test_value_anteil_und_klasse():
    rest = [_s(10 + i, 4 + i, 0.1) for i in range(3)] + [_s(20, 5, -0.2), _s(21, 3, 0.4)]   # Rang 3 zählt nicht
    g = wr.ab_rennen([_s(1, 1, 0.2)] + rest, 13)          # 3 ÷ (13 − 3) = 0,30 > 0,20 → A
    assert g[1]["klasse"] == "A" and abs(g[1]["anteil"] - 0.3) < 1e-12
    g = wr.ab_rennen([_s(1, 1, 0.2)] + rest[:2], 13)      # 2 ÷ 10 = 0,20 → B (Grenze gehört zu B)
    assert g[1]["klasse"] == "B" and g[1]["grund"] == "Rang 1, Anteil 0,20 → B"
    assert wr.ab_rennen([_s(1, 1, 0.2), _s(9, 4, 0.1)], 3)[1]["anteil"] == 1.0   # max(n − 3, 1)


def test_parameter_aus_wettregel_json():
    e = json.loads((ROOT / "wettregel.json").read_text(encoding="utf-8"))["eintraege"]
    ab = [x for x in e if x.get("regel_ab")]
    assert ab and ab[0]["ab"] == "2026-12-16"
    assert ab[0]["regel_ab"] == {"vf_min": 1.0, "anteil_max": 0.2, "kelly": 0.125, "bank_teil_a": 0.01,
                                 "bank_teil_b": 0.015, "deckel_b": 0.03, "mindest": 5.0}
    assert wr.regel("2026-12-23").ab == wr.RegelAB() and wr.regel().ab == wr.RegelAB(bank_teil_c=0.0075, deckel_c=0.015) and wr.regel_ab_seit() == "2026-12-16"
    assert wr.regel("2026-12-15").ab is None and wr.regel("2026-12-15").vf_min == 1.05   # alte Regel bleibt
    assert ab[0]["filter"]["ab"] is True and ab[0]["filter"]["st"] == "ab"
    assert wr.regel().kelly == 0.125 and wr.regel().nap_faktor == 2.0                 # Claude-Tipps unverändert


def test_modell_tipps_der_karte_nach_regel_ab():
    def l(no, sieg, fk, vf, nr=False):
        return {"no": no, "horse": f"H{no}", "nr": nr, "power": {"sieg": sieg, "wert": vf}, "fk": {"sieg": fk}}
    r = {"runners": [l(1, 0.30, 3.0, 1.2), l(2, 0.25, 6.0, 1.1), l(3, 0.15, 9.0, 1.3), l(4, 0.10, 12.0, 1.0),
                     l(5, 0.10, 8.0, 1.0), l(6, 0.50, 1.5, 1.4, nr=True)]}
    # Nr. 1: Value −0,1 → Rang 2 (Nr. 2, Value 0,5) wird gewettet; Nichtstarter Nr. 6 zählt nicht
    ts = wr.modell_tipps(r, wr.regel("2026-12-20"))           # A/B ohne Gold (ab 21.12. Gold dazu)
    assert [(t["no"], t["mrang"], t["klasse"]) for t in ts] == [(2, 2, "A")]
    assert abs(ts[0]["anteil"] - 1 / 2) < 1e-12                          # Rang ≥ 4 mit Value: Nr. 4 (Nr. 5 Rang 4 gleich)
    assert ts[0]["grund"] == "Rang 2, Rang 1 ohne Value, Anteil 0,50 → A"
    daten = {"date": "2026-12-16", "races": {"R1C1": r}}
    assert wr.markieren(daten) == 1
    assert daten["races"]["R1C1"]["runners"][1]["power"]["modell_tipp"]["klasse"] == "A"
    assert daten["wettregel"]["ab"]["deckel_b"] == 0.03


# ------------------------------------------------------------------ Einsatz

def test_einsatz_a_wie_bisher_und_b_gestaffelt():
    for p, fk, bank in itertools.product((None, 0.05, 0.162, 0.25, 0.4), (1.8, 5.0, 8.5, 21.0), (60, 174.21, 400, 1000)):
        assert wr.einsatz_ab(p, fk, bank, "A") == wr.einsatz(p, fk, bank) == wr.einsatz_ab(p, fk, bank, None)
    assert wr.einsatz_ab(None, 5.0, 1000, "B") == 15            # 1,5 % von 1.000 €
    assert wr.einsatz_ab(0.4, 5.0, 1000, "B") == 30             # ⅛ Kelly 31,25 € → Deckel 3 % = 30 €
    assert wr.einsatz_ab(0.3, 5.0, 1000, "B") == 16             # ⅛ Kelly 15,63 € > 15 € → 16 €
    assert wr.einsatz_ab(None, 5.0, 200, "B") == 5              # max(3 €, 5 €) = 5 €, Deckel 6 €
    assert wr.einsatz_ab(None, 5.0, 100, "B") == 3              # Deckel 3 % = 3 € liegt unter dem Mindesteinsatz


def test_einsatz_modell_c_ab_24_12_halbiert():
    r = wr.regel_ab("2026-12-24")
    e = lambda p, fk, bank, kl="C": wr.einsatz_ab(p, fk, bank, kl, r)
    assert (e(None, 5.0, 2000), e(None, 5.0, 2000, "B")) == (15, 30)   # Sockel 0,75 % statt 1,5 %
    assert (e(0.4, 5.0, 2000), e(0.4, 5.0, 2000, "B")) == (30, 60)     # ⅛ Kelly 62,50 € → Deckel 1,5 % statt 3 %
    assert e(0.28, 5.0, 2000) == 25                                    # ⅛ Kelly dazwischen
    assert e(None, 5.0, 200) == e(0.4, 5.0, 200) == e(None, 5.0, 60) == 5   # Mindesteinsatz geht vor Deckel
    alt = wr.regel_ab("2026-12-23")
    for p, fk, bank in itertools.product((None, 0.05, 0.25, 0.4), (1.8, 5.0, 21.0), (60, 400, 1000)):
        assert wr.einsatz_ab(p, fk, bank, "C", alt) == wr.einsatz_ab(p, fk, bank, "B", alt) == e(p, fk, bank, "B")   # B unverändert
        assert e(p, fk, bank, "C-Test") == e(p, fk, bank) and e(p, fk, bank, "Gold") == e(p, fk, bank, "B")
    zeilen = {x["key"]: x for x in wr.regeln()}                        # Einsatz-Änderung beginnt keinen neuen Vorwärtstest
    assert (zeilen["ab"]["seit"], zeilen["c"]["seit"], zeilen["aktiv"]["seit"]) == ("2026-12-16", "2026-12-23", "2026-12-23")
    assert "0,75 % der Bank, höchstens 1,5 % der Bank" in zeilen["c"]["info"] and "1,5 % der Bank und 5 €" in zeilen["b"]["info"]


def test_einsatz_bet_multi_gleich_wettregel():
    r = wr.regel_ab()
    assert (bm.BANK_TEIL_C, bm.DECKEL_C) == (r.bank_teil_c, r.deckel_c)
    assert (bm.KELLY_TEIL, bm.BANK_TEIL, bm.GRUND_MIN, bm.BANK_TEIL_B, bm.DECKEL_B) == \
        (r.kelly, r.bank_teil_a, r.mindest, r.bank_teil_b, r.deckel_b)
    for p, fk, bank, kl in itertools.product((None, 0.05, 0.162, 0.25, 0.4), (1.8, 5.0, 8.5, 21.0),
                                             (60, 174.21, 400, 1000, 2000), (None, "A", "B", "C")):
        assert bm.einsatz(5, p, fk, bank, kl) == wr.einsatz_ab(p, fk, bank, kl), (p, fk, bank, kl)
        assert bm.einsatz(10, p, fk, bank, kl) == wr.einsatz(p, fk, bank, nap=True)   # NAP: Klasse ohne Wirkung


def test_einsatz_dashboard_und_karte_gleich_python():
    faelle = [(p, fk, b, kl) for p in (None, 0.05, 0.162, 0.25, 0.4) for fk in (1.8, 5.0, 8.5, 21.0)
              for b in (60, 174.21, 400, 1000) for kl in (None, "A", "B")]
    faelle += [(p, fk, b, "C") for p, fk, _, kl in faelle if kl == "B" for b in (60, 174.21, 400, 1000, 2000)]
    out = _node(_sim_js() + f"\nconst F = {json.dumps(faelle)};\n"
                "console.log(JSON.stringify(F.map(([p, fk, b, k]) => einsatz(b, p, fk, 'ab', 1, false, k))));")
    assert out == [wr.einsatz_ab(p, fk, b, kl) for p, fk, b, kl in faelle]
    t = (ROOT / "racecard_template.html").read_text(encoding="utf-8")
    teil = t[t.index("let WR = "):t.index("function tippN(TR)")]
    wrj = {"einsatz": {"kelly": 0.125, "bank_teil": 0.01, "mindest": 5, "nap_faktor": 2}, "ab": vars(wr.regel_ab())}
    tk = [(p * fk - 1) / (fk - 1) for p, fk, _, _ in faelle if p]
    ks = [(k, b, kl) for k, (p, fk, b, kl) in zip(tk, [f for f in faelle if f[0]]) if k > 0 and kl in ("A", "B", "C")]
    out = _node(teil + f"\nWR = {json.dumps(wrj)};\nconst F = {json.dumps(ks)};\n"
                "console.log(JSON.stringify(F.map(([k, b, kl]) => tippEinsatz(b, {kelly: k, klasse: kl}))));")
    erw = []
    for k, b, kl in ks:
        a = wr.regel_ab()
        x = max(a.mindest, b * {"A": a.bank_teil_a, "B": a.bank_teil_b, "C": a.bank_teil_c}[kl], b * a.kelly * k)
        x = min(x, b * a.deckel_b) if kl == "B" else max(min(x, b * a.deckel_c), a.mindest) if kl == "C" else x
        erw.append(int(x + 0.5))
    assert out == erw


# ------------------------------------------------------------------ Dashboard-Rechnung (value_bets ↔ JS)

def _f(**kw):
    return vb.FilterConfig(minw=0.0, mode="none", **{"regeln": ("A", "B"), **kw})


def test_regel_spalten_im_pool():
    pool = pd.DataFrame({"date": "20261216", "race": "R1C1", "race_id": "R1", "no": [1, 2, 5, 6],
                         "n": 8, "wert": [-0.05, 0.4, 0.3, 0.2], "vf": [1.2, 1.0, 1.1, 1.1], "fk_sieg": [2.5, 6.0, 20.0, 30.0],
                         "mrang": [1, 2, 4, 6], "rank_fq": [1, 2, 4, 6]})
    p = vb.regel_spalten(pool).set_index("no")
    assert p.loc[2, "klasse"] == "A" and p["klasse"].notna().sum() == 1       # Anteil 2 ÷ 5 = 0,4
    assert abs(p.loc[1, "anteil"] - 0.4) < 1e-12
    assert list(vb.auswahl(pool, _f())["no"]) == [2]
    assert vb.auswahl(pool, _f(fk_max=5.0)).empty                             # übrige Filter schränken weiter ein


def _ab_faelle():
    return [(_f(), "ab", "sieg"), (_f(), "level1", "sieg"), (_f(), "agent", "sieg"), (_f(), "kelly8", "ew"),
            (_f(min_kelly=0.03), "ab", "sieg"), (_f(fk_min=3, fk_max=20), "ab", "ew"),
            (vb.FilterConfig(minw=0.0, mode="none"), "ab", "sieg"),           # ohne Regel: Einsatz wie A
            *[(_f(regeln=(k,)), "ab", "sieg") for k in vb.REGEL_TEILE],                          # jede Klasse für sich
            (_f(regeln=("A", "B", "C")), "ab", "sieg"), (_f(regeln=vb.REGEL_TEILE), "ab", "ew"),
            (_f(regeln=("A", "B", "C"), fk_max=20), "level1", "ew"),
            (_f(regeln=("C", "C-Test"), top_wert_rennen=True), "ab", "sieg")]    # „höchster je Rennen“ gegen alle Starter


def test_simulation_und_auswertung_python_gleich_js(tmp_path):
    pool = _zufallspool(tmp_path, tage=8)
    faelle = _ab_faelle()
    daten = json.dumps(vb.dashboard_daten(pool))
    regel = json.dumps({"regel_parameter": json.loads(daten)["regel_parameter"]})      # wie auf der Seite: Parameter aus DATA
    js = _node(f"const DATA = {regel};\n" + _sim_js() + f"\nconst pool = zeilen({daten});\nconst faelle = {json.dumps([[vars(f), v, w] for f, v, w in faelle])};\n"
               "console.log(JSON.stringify(faelle.map(([f, v, w]) => { const r = simulieren(pool, f, v, 1000, w);"
               " return {bets: r.bets.map(b => [b.race_id, b.no, b.klasse || null, b.stake_win, b.profit]),"
               " bank: r.kpi.bank, werte: regelAuswertung(r.bets, 1000)}; })));")
    gesehen = set()
    for (f, v, w), j in zip(faelle, js):
        py = vb.simulate(pool, f, vb.StakingConfig(v, wettart=w))
        b = py.bets_df
        assert j["bets"] == [[r, int(n), k, s, p] for r, n, k, s, p in
                             zip(b["race_id"], b["no"], b["klasse"], b["stake_win"], b["profit"])], (f, v)
        assert j["bank"] == py.kpi_dict["bank"]
        y = vb.regel_auswertung(b, 1000)
        assert set(j["werte"]) == set(y)
        for k, x in j["werte"].items():
            assert x == pytest.approx(y[k], abs=1e-9) if isinstance(y[k], float) else x == y[k], (f.regeln, v, k, x, y[k], y)
        if f.regeln:
            assert set(b["klasse"]) <= set(f.regeln)
            gesehen |= set(b["klasse"])
    assert gesehen == set(vb.REGEL_TEILE), "Zufallspool deckt alle Klassen ab"


def test_klassen_wie_der_wett_agent():
    """Jede Regel des Dashboards wählt dieselben Pferde wie wettregel.modell_tipps an den Tagen, an denen sie galt."""
    import random
    z = random.Random(11)
    rennen = []
    for i in range(800):
        g = [z.gammavariate(1.2, 1) + 0.02 for _ in range(z.randint(3, 16))]
        rennen.append({"race_id": f"20261223R1C{i}", "reunion": 1, "race_no": i, "runners": [
            _gl(n + 1, x / sum(g), None if z.random() < 0.05 else round(max(1.1, z.uniform(0.6, 1.5) * sum(g) / x), 1),
                None if z.random() < 0.05 else round(z.uniform(0.85, 1.25), 2)) for n, x in enumerate(g)]})
    pool = vb.mit_wert(pd.DataFrame([p for r in rennen for p in vb._pferde_rennen(r, "20261223")]))
    for tag, teile in (("2026-12-15", ("Alt", "Rang 1")), ("2026-12-16", ("A", "B")), ("2026-12-21", ("A", "B", "Gold")),
                       ("2026-12-23", ("A", "B", "C"))):
        r = wr.regel(tag)
        b = vb.auswahl(pool, _f(regeln=teile))
        assert set(b["klasse"]) == set(teile)
        soll = {(rn["race_id"], t["no"]): "C" if t.get("top_vf") else "Gold" if t.get("gold") else t.get("klasse")
                for rn in rennen for t in wr.modell_tipps(rn, r)}
        ist = {(a, int(n)): k for a, n, k in zip(b["race_id"], b["no"], b["klasse"])}
        assert set(ist) == set(soll), tag
        assert tag == "2026-12-15" or ist == soll, tag
    nur = [wr.beobachtet(rn, wr.regel("2026-12-23")) for rn in rennen]
    test = vb.auswahl(pool, _f(regeln=("C-Test",)))
    assert set(zip(test["race_id"], test["no"])) == {(rn["race_id"], n["no"]) for rn, n in zip(rennen, nur) if n}


def test_regeln_liste_status_und_laufzeit(tmp_path):
    L = {r["key"]: r for r in wr.regeln()}
    kurz = {k: (r["status"], r["seit"], r["bis"], r["teile"]) for k, r in L.items()}
    # Stand ab 23.12.2026; bei einem neuen Eintrag in wettregel.json hier nachziehen
    assert kurz == {
        "aktiv": ("aktiv", "2026-12-23", None, ["A", "B", "C"]), "ab": ("aktiv", "2026-12-16", None, ["A", "B"]),
        "a": ("aktiv", "2026-12-16", None, ["A"]), "b": ("aktiv", "2026-12-16", None, ["B"]),
        "c": ("aktiv", "2026-12-23", None, ["C"]), "c_test": ("test", "2026-12-23", None, ["C-Test"]),
        "gold": ("beendet", "2026-12-21", "2026-12-22", ["Gold"]), "rang1": ("beendet", "2026-12-14", "2026-12-15", ["Rang 1"]),
        "alt": ("beendet", "2026-12-07", "2026-12-15", ["Alt"])}
    assert next(iter(L)) == "aktiv" and all(r["info"] and set(r["teile"]) <= set(vb.REGEL_TEILE) for r in L.values())
    # eine Änderung in wettregel.json schlägt von selbst durch: C nur beobachtet, Gold wieder an
    d = json.loads((ROOT / "wettregel.json").read_text(encoding="utf-8"))
    neu = {**d["eintraege"][-1], "ab": "2027-01-10", "top_vf": {"vf_min": 1.1, "rang_rel_max": 0.5, "wetten": False},
           "gold": {"vf_min": 1.2, "rang_rel_max": 0.5}}
    (tmp_path / "w.json").write_text(json.dumps({"eintraege": d["eintraege"] + [neu]}), encoding="utf-8")
    L = {r["key"]: r for r in wr.regeln(tmp_path / "w.json")}
    assert L["aktiv"]["teile"] == ["A", "B", "Gold"] and L["aktiv"]["seit"] == L["gold"]["seit"] == "2027-01-10"
    assert L["c"]["status"] == "test" and L["ab"]["seit"] == "2026-12-16"
    assert wr.regel_parameter(tmp_path / "w.json")["gold"]["vf_min"] == 1.2


def test_regel_auswertung_kennzahlen():
    bets = pd.DataFrame({
        "date": ["20261216", "20261216", "20261217", "20261223", "20261223"], "race_id": ["a", "b", "c", "d", "e"],
        "no": 1, "klasse": ["B", "A", "B", "B", "A"], "won": [True, False, False, True, False],
        "placed": [True, True, False, True, False], "stake": [10.0, 10.0, 10.0, 10.0, 10.0],
        "profit": [39.5, -10.5, -10.5, 9.5, -10.5], "fk_sieg": [5.0, 3.0, 8.0, 2.0, 4.0],
        "toto_end": [6.0, None, 9.0, 2.5, None]})
    a, b, ob = (vb.regel_auswertung(bets[bets["klasse"].isin(k)], 100) for k in (("A", "B"), ("B",), ("A",)))
    assert (a["n"], a["siege"], b["n"], ob["n"]) == (5, 2, 3, 2)
    assert a["gewinn"] == 17.5 and a["roi"] == pytest.approx(17.5 / 50)
    assert a["roi_ohne_top3"] == pytest.approx(-21.0 / 20)                    # ohne 39,5 / 9,5 / −10,5 (erste)
    assert (a["wochen_plus"], a["wochen"]) == (1, 2)                          # KW 51: +8,0 · KW 52: −1,0
    assert a["rueckgang"] == 22.0 and a["rueckgang_anteil"] == pytest.approx(22.0 / 139.5)   # 139,5 → 117,5
    assert a["platzquote"] == 0.6 and a["trefferquote"] == 0.4
    assert a["fk_mittel"] == pytest.approx(4.4) and a["toto_mittel"] == pytest.approx(17.5 / 3)
    assert b["gewinn"] == 38.5 and ob["gewinn"] == -21.0
    leer = vb.regel_auswertung(bets.iloc[:0], 100)
    assert leer["n"] == 0 and leer["roi"] is None and set(leer) == set(a)


def test_dashboard_zeigt_regeln_statt_schalter():
    html = vb.TEMPLATE.read_text(encoding="utf-8")
    assert '<option value="ab">' in html and '<option value="level1">' in html
    assert 'id="regel_alle"' in html and 'id="regel_vor"' in html
    assert not any(f'id="{x}"' in html for x in ("ab", "mc", "alte_regel"))          # keine Regel-Schalter im Filterblatt
    d = vb.dashboard_daten(pd.DataFrame())
    assert d["regeln"] == wr.regeln() and d["regel_parameter"] == wr.regel_parameter()
    assert d["vorgabe"]["st"] == "ab" and "ab" not in d["vorgabe"]


# ------------------------------------------------------------------ Wett-Agent

def test_ausloesen_tipp_mit_klasse_grund_und_einsatz():
    au_spec = importlib.util.spec_from_file_location("ausloesen", ROOT / "agent_wettstar" / "ausloesen.py")
    au = importlib.util.module_from_spec(au_spec)
    au_spec.loader.exec_module(au)
    ts = [{"race_id": "R1", "nr": 2, "kennzeichen": "MODELL", "fk": 6.0, "p": 0.25, "klasse": "B", "anteil": 0.1,
           "grund": "Rang 2, Rang 1 ohne Value, Anteil 0,10 → B"},
          {"race_id": "R2", "nr": 3, "kennzeichen": "NAP", "fk": 4.0, "p": 0.3}]
    e = au.einsaetze(ts, 1000.0, "2026-12-16")
    assert e[0]["einsatz"] == wr.einsatz_ab(0.25, 6.0, 1000.0, "B") == 15 and "einsatz" not in e[1]


# ------------------------------------------------------------------ Kontrolle auf echten Daten

def _echter_pool():
    pfad = os.environ.get("REGEL_AB_DASHBOARD")
    if not pfad or not Path(pfad).exists():
        pytest.skip("REGEL_AB_DASHBOARD (value_dashboard.html) fehlt")
    t = Path(pfad).read_text(encoding="utf-8")
    i = t.index("const DATA = ") + len("const DATA = ")
    d, _ = json.JSONDecoder().raw_decode(t[i:])
    pool = pd.DataFrame(d["zeilen"], columns=d["spalten"])
    return pool[(pool["date"] >= "20261018") & (pool["date"] <= "20261215")], d


def test_kontrolle_rueckrechnung_18_10_bis_15_12():
    # 1 € Siegwette, 5 % Steuer, ohne Zinseszins, nur abgerechnete Rennen, Nichtstarter weg.
    # Sollwerte: A 411 / 115 / +254,3 € / +62 %, B 304 / 91 / +228,7 € / +75 % (Gleichstand im Modell-Rang: beide
    # Pferde, z. B. 20261021R2C4 zweimal Rang 2, 20261119R1C2 zweimal Rang 1)
    pool, d = _echter_pool()
    res = vb.simulate(pool, _f(), vb.StakingConfig("level1", wettart="sieg"))
    a, b = (vb.regel_auswertung(res.bets_df[res.bets_df["klasse"].isin(k)], 1000) for k in (("A", "B"), ("B",)))
    assert (a["n"], a["siege"], a["gewinn"], round(100 * a["roi"])) == (411, 115, 254.35, 62)
    assert (b["n"], b["siege"], b["gewinn"], round(100 * b["roi"])) == (304, 91, 228.7, 75)
    assert res.bets_df.groupby("race_id").size().max() == 2
    js = _node(_sim_js() + f"\nconst pool = zeilen({json.dumps(d)}).filter(r => r.date >= '20261018' && r.date <= '20261215');\n"
               f"const r = simulieren(pool, {json.dumps(vars(_f()))}, 'level1', 1000, 'sieg');\n"
               "console.log(JSON.stringify(['AB', 'B', 'A'].map(k => regelAuswertung(r.bets.filter(b => k.includes(b.klasse)), 1000))));")
    assert [(g["n"], g["siege"], g["gewinn"]) for g in js] == [(411, 115, 254.35), (304, 91, 228.7), (107, 24, 25.65)]


# ------------------------------------------------------------------ ab 21.12.2026: Gold-Pferd, keine Claude-Tipps

def _gl(no, sieg, fk, vf, nr=False):
    return {"no": no, "horse": f"H{no}", "nr": nr, "power": {"sieg": sieg, "wert": vf}, "fk": {"sieg": fk}}


def test_regel_ab_21_12_gold_und_ohne_claude():
    r = wr.regel("2026-12-21")
    assert r.claude_tipps is False and r.gold_vf == 1.1 and r.gold_rang_rel == 0.5 and r.ab is not None
    alt = wr.regel("2026-12-20")
    assert alt.claude_tipps is True and alt.gold_vf is None
    assert wr.frist_ab() <= "2026-12-16"                     # Dashboard-Auswahl unverändert: Frist läuft weiter


def test_gold_bester_modell_rang_mit_value_und_faktor():
    # Nr. 1 Rang 1: VF 1,2, aber Value −0,1 → nicht Gold; Nr. 2 Rang 2 (A, VF 1,05); Nr. 3 Rang 3 VF 1,3 Value 0,35 → Gold;
    # Nr. 4 Rang 4 VF 1,5 Value 0,2 → schlechterer Rang; Nr. 6 Rang 5 (5 Starter: Rang 3 relativ 0,5)
    rn = {"runners": [_gl(1, 0.30, 3.0, 1.2), _gl(2, 0.25, 6.0, 1.05), _gl(3, 0.15, 9.0, 1.3), _gl(4, 0.10, 12.0, 1.5),
                      _gl(5, 0.50, 1.5, 1.4, nr=True), _gl(6, 0.05, 30.0, 1.0)]}
    g = wr.gold_tipp(rn, 1.1, 0.5)
    assert (g["no"], g["mrang"], g["klasse"], g["gold"]) == (3, 3, "B", True) and g["grund"].startswith("Gold")
    ts = wr.modell_tipps(rn, wr.regel("2026-12-21"))
    assert [(t["no"], t["klasse"], bool(t.get("gold"))) for t in ts] == [(2, "A", False), (3, "B", True)]
    assert [t["no"] for t in wr.modell_tipps(rn, wr.regel("2026-12-20"))] == [2]


def test_gold_schon_ab_kein_zweiter_tipp_und_ohne_passendes_keins():
    rn = {"runners": [_gl(1, 0.30, 4.0, 1.15), _gl(2, 0.20, 6.0, 1.3), _gl(3, 0.10, 8.0, 0.9)]}
    ts = wr.modell_tipps(rn, wr.regel("2026-12-21"))
    assert [(t["no"], bool(t.get("gold"))) for t in ts] == [(1, False)]   # Nr. 1 ist A und zugleich Gold: nur einmal


def test_gold_nur_beste_haelfte_des_feldes():
    # 5 Starter: Rang 3 relativ 0,5 (zählt), Rang 4 relativ 0,75 (nicht)
    rn = {"runners": [_gl(1, 0.40, 2.0, 1.0), _gl(2, 0.25, 3.0, 1.0), _gl(3, 0.15, 9.0, 1.0), _gl(4, 0.12, 12.0, 1.3),
                      _gl(5, 0.08, 20.0, 1.2)]}
    assert wr.gold_tipp(rn, 1.1, 0.5) is None and wr.gold_tipp(rn, 1.1)["no"] == 4
    rn["runners"][2]["power"]["wert"] = 1.12
    g = wr.gold_tipp(rn, 1.1, 0.5)
    assert g["no"] == 3 and "3/5, relativ 0,50" in g["grund"]
    assert [t["no"] for t in wr.modell_tipps(rn, wr.regel("2026-12-21")) if t.get("gold")] == [3]
    assert wr.gold_tipp({"runners": [_gl(1, 0.30, 3.0, 1.2), _gl(2, 0.2, 4.0, 1.09)]}, 1.1) is None  # Value ≤ 0 / VF < 1,1


def test_gleichstand_gold_hoeherer_faktor():
    rn = {"runners": [_gl(1, 0.4, 2.0, 1.0), _gl(5, 0.2, 9.0, 1.2), _gl(3, 0.2, 9.0, 1.4)]}
    assert wr.gold_tipp(rn, 1.1)["no"] == 3


def test_ausloesen_ab_21_12_ohne_claude_mit_gold():
    au_spec = importlib.util.spec_from_file_location("ausloesen", ROOT / "agent_wettstar" / "ausloesen.py")
    au = importlib.util.module_from_spec(au_spec)
    au_spec.loader.exec_module(au)
    rid = "20261221R1C1"
    rn = {"race_id": rid, "reunion": 1, "race_no": 1, "time": "15:00", "course": "DEAUVILLE",
          "runners": [_gl(1, 0.30, 3.0, 1.2), _gl(2, 0.25, 6.0, 1.05), _gl(3, 0.15, 9.0, 1.3), _gl(4, 0.10, 12.0, 1.5),
                      _gl(5, 0.05, 30.0, 1.0)]}
    karte = {"date": "2026-12-21", "races": {rid: rn}}
    k = lambda no, u: {"no": no, "horse": f"H{no}", "urteil": u, "fk": 6.0, "mq": 6.0}
    dg = {"datum": "2026-12-21", "rennen": [{"race_id": rid, "status": "bearbeitet",
                                              "kandidaten": [k(2, "wette"), k(4, "klein")]}]}
    ts, _ = au.tipps(karte, dg, "13:00")
    assert [(t["nr"], t["kennzeichen"], t.get("klasse"), t.get("gold", False)) for t in ts] == [
        (2, "MODELL", "A", False), (3, "MODELL", "B", True)]            # keine NAP/BET, Nr. 2 trotz „wette“ als MODELL
    assert "anteil" not in ts[1] and ts[1]["grund"].startswith("Gold")
    e = au.einsaetze(ts, 1000.0, "2026-12-21")
    assert e[1]["einsatz"] == wr.einsatz_ab(ts[1]["p"], 9.0, 1000.0, "B")
    dg["datum"] = "2026-12-20"                                             # Tag davor: Claude-Tipps wie bisher
    assert {t["kennzeichen"] for t in au.tipps(karte, dg, "13:00")[0]} == {"NAP", "BET"}


# ------------------------------------------------------------------ ab 23.12.2026: höchster Value-Faktor

def _mit_c():
    """Regel mit Gold und gewettetem Modell C (am 22.12.2026 gebaut, seit 23.12.2026 so nicht mehr gültig)."""
    return replace(wr.regel("2026-12-22"), top_vf=1.1, top_vf_wetten=True)


def _feld_vf(rid="20261223R1C1"):
    # Nr. 2 = A (Rang 1 ohne Value), Nr. 3 = Gold, Nr. 4 (Rang 4) höchster VF mit Value; Nr. 5 höherer VF, aber Value < 0;
    # Nr. 6 höchster VF, aber Nichtstarter
    return {"race_id": rid, "reunion": 1, "race_no": 1, "time": "15:00", "course": "DEAUVILLE",
            "runners": [_gl(1, 0.30, 3.0, 1.2), _gl(2, 0.25, 6.0, 1.05), _gl(3, 0.15, 9.0, 1.3), _gl(4, 0.10, 12.0, 1.5),
                        _gl(5, 0.05, 15.0, 1.8), _gl(6, 0.05, 40.0, 2.0, nr=True)]}


def test_top_vf_hoechster_faktor_mit_value_zusaetzlich():
    r = _mit_c()
    assert r.top_vf == 1.1 and r.gold_vf == 1.1 and wr.regel("2026-12-22").top_vf is None
    assert wr.frist_ab() <= "2026-12-16"
    ts = wr.modell_tipps(_feld_vf(), r)
    assert [(t["no"], t["klasse"], bool(t.get("gold")), bool(t.get("top_vf"))) for t in ts] == [
        (2, "A", False, False), (3, "B", True, False), (4, "C", False, True)]
    assert ts[2]["grund"].startswith("Modell C: höchster Value-Faktor 1,50") and "4/5" in ts[2]["grund"]
    assert [t["no"] for t in wr.modell_tipps(_feld_vf(), wr.regel("2026-12-22"))] == [2, 3]


def test_top_vf_schon_tipp_oder_nicht_passend():
    r = _mit_c()
    rn = _feld_vf()
    rn["runners"][2]["power"]["wert"] = 1.6                     # Gold-Pferd hat selbst den höchsten VF: kein zweites Pferd
    assert [t["no"] for t in wr.modell_tipps(rn, r)] == [2, 3]
    rn = _feld_vf()
    rn["runners"][1]["power"]["wert"] = 1.7                     # ebenso das A-Pferd (zugleich Gold)
    assert [t["no"] for t in wr.modell_tipps(rn, r)] == [2]
    assert wr.top_vf_tipp({"runners": [_gl(1, 0.4, 3.0, 1.09), _gl(2, 0.2, 5.0, 1.3)]}) is None   # VF < 1,1 / Value = 0
    assert wr.top_vf_tipp({"runners": [_gl(1, 0.4, 3.0, 1.10)]})["no"] == 1                       # genau 1,10 zählt
    gleich = {"runners": [_gl(1, 0.1, 20.0, 1.4), _gl(2, 0.2, 9.0, 1.4)]}
    assert wr.top_vf_tipp(gleich)["no"] == 2                    # Gleichstand: höherer Kelly-Anteil (0,10 gegen 0,05) …
    gleich["runners"][0]["fk"]["sieg"] = 10.0
    gleich["runners"][0]["power"]["sieg"] = 0.19                # … auch gegen den besseren Modell-Rang
    gleich["runners"][1]["fk"]["sieg"] = 5.5
    assert wr.top_vf_tipp(gleich)["no"] == 1


def test_top_vf_wie_dashboard_eins_je_rennen_nach_value_faktor():
    """Dieselbe Auswahl wie die Dashboard-Einstellung: 1 je Rennen nach Value-Faktor, Value-Faktor ab 1,1, Rest offen."""
    import random
    z = random.Random(7)
    f = vb.FilterConfig(minw=0.0, mode="none", eins_je_rennen=True, je_rennen_nach="vf", min_faktor=1.1)
    rennen, gleichstand = [], 0
    for i in range(1500):
        g = [z.gammavariate(1.2, 1) + 0.02 for _ in range(z.randint(2, 16))]
        rs = [_gl(n + 1, x / sum(g), None if z.random() < 0.05 else round(max(1.1, z.uniform(0.6, 1.5) * sum(g) / x), 1),
                  None if z.random() < 0.05 else round(z.uniform(0.85, 1.25), 2)) for n, x in enumerate(g)]
        rennen.append({"race_id": f"20261223R1C{i}", "reunion": 1, "race_no": i, "runners": rs})
    pool = pd.DataFrame([p for r in rennen for p in vb._pferde_rennen(r, "20261223")])
    dash = {r.race_id: r.no for r in vb.auswahl(pool[pool["fk_sieg"].notna()], f).itertuples()}
    regel = {}
    for r in rennen:
        t = wr.top_vf_tipp(r)
        if t:
            regel[r["race_id"]] = t["no"]
            gleichstand += sum(s["vf"] == t["vf"] and (s["wert"] or 0) > 0 for s in wr._starter(r)) > 1
    assert regel == dash and len(regel) > 500 and gleichstand > 20


def test_top_vf_in_payload_karte_und_grenze(monkeypatch):
    c = _mit_c()
    monkeypatch.setattr(wr, "regel", lambda *a, **k: c)
    spec = importlib.util.spec_from_file_location("ausloesen", ROOT / "agent_wettstar" / "ausloesen.py")
    au = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(au)
    rn = _feld_vf()
    karte = {"date": "2026-12-23", "races": {rn["race_id"]: rn}}
    dg = {"datum": "2026-12-23", "rennen": [{"race_id": rn["race_id"], "status": "bearbeitet", "kandidaten": []}]}
    ts, _ = au.tipps(karte, dg, "13:00")
    assert [(t["nr"], t["klasse"], t.get("top_vf", False)) for t in ts] == [(2, "A", False), (3, "B", False), (4, "C", True)]
    assert ts[2]["kennzeichen"] == "MODELL" and ts[2]["mq"] == 12.0 and "anteil" not in ts[2]
    assert au.einsaetze(ts, 1000.0, "2026-12-23")[2]["einsatz"] == wr.einsatz_ab(0.10, 12.0, 1000.0, "B") == 15
    assert au.einsaetze(ts, 1000.0, "2026-12-24")[2]["einsatz"] == wr.einsatz_ab(0.10, 12.0, 1000.0, "C") == 8
    viele = [{**ts[2], "nr": 100 + i} for i in range(5)] + [{**ts[0], "nr": i} for i in range(1, 19)]   # 5 VF + 18 andere
    behalten, weg = au.in_grenzen(viele)
    assert len(behalten) == 20 and len(weg) == 3 and sum(not t.get("top_vf") for t in behalten) == 18
    assert [t["nr"] for t in behalten[:3]] == [100, 101, 1]     # Reihenfolge bleibt
    assert wr.markieren(karte) == 3 and karte["wettregel"]["top_vf"] == 1.1
    mt = {x["no"]: x["power"].get("modell_tipp") for x in rn["runners"]}
    assert mt[4]["top_vf"] is True and "gold" not in mt[4] and mt[3]["gold"] is True and mt[5] is None


def test_modell_c_kennzeichen_der_karte():
    """Karte: C für den zusätzlichen Tipp, +C hinter A/B/Gold, wenn das Pferd zugleich Modell C ist."""
    a, b, c = _feld_vf("a"), _feld_vf("b"), _feld_vf("c")
    b["runners"][2]["power"]["wert"] = 1.6                      # Gold-Pferd ist zugleich C
    c["runners"][1]["power"]["wert"] = 1.7                      # A-Pferd ist zugleich C
    karte = {"date": "2026-12-23", "races": {"a": a, "b": b, "c": c}}
    assert wr.markieren(karte, _mit_c()) == 3 + 2 + 1
    t = (ROOT / "racecard_template.html").read_text(encoding="utf-8")
    teil = t[t.index("let WR = "):t.index("function tippN(TR)")]
    out = _node(teil + f"\nconst D = {json.dumps(karte)};\nWR = D.wettregel;\n"
                "console.log(JSON.stringify(Object.values(D.races).map(r => modellTipps(r).map(t => [t.no, tippKlasse(t), tippEinsatz(1000, t)]))));")
    assert [[(no, k) for no, k, _ in r] for r in out] == [[(2, "A"), (3, "Gold"), (4, "C")], [(2, "A"), (3, "Gold+C")], [(2, "A+C")]]
    assert out[0][2][2] == wr.einsatz_ab(0.10, 12.0, 1000, "C", wr.regel_ab("2026-12-23")) == 15   # Karte vom 23.12.: noch wie B
    karte["wettregel"]["ab"] = vars(wr.regel_ab("2026-12-24"))
    out = _node("const fx = (x, n) => x.toFixed(n).replace('.', ',');\n" + teil + f"\nWR = {json.dumps(karte['wettregel'])};\nconst T = modellTipps({json.dumps(a)})[2];\n"
                "console.log(JSON.stringify([tippKlasse(T), tippEinsatz(1000, T), einsatzText()]));")
    assert out[:2] == ["C", 8] and "B und Gold min(max(⅛ Kelly, 1,5 %, 5 €), 3 % der Bank)" in out[2]
    assert out[2].endswith("C max(min(max(⅛ Kelly, 0,75 %), 1,5 % der Bank), 5 €)")
    assert "modell: tippKlasse(t)" in t and "{{ tw.modell }}" in t and "tippKlasse(T)" in t   # Tipp-Liste und Starter


def _ausloesen():
    spec = importlib.util.spec_from_file_location("ausloesen", ROOT / "agent_wettstar" / "ausloesen.py")
    au = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(au)
    return au


def test_ab_23_12_modell_c_bis_halbes_feld_statt_gold():
    """Gültige Regel: A/B wie bisher, kein Gold; Modell C nur in der besseren Hälfte des Feldes, sonst „nur Test“ ohne Ersatz."""
    au, r = _ausloesen(), wr.regel("2026-12-23")
    assert (r.gold_vf, r.top_vf, r.top_vf_wetten, r.top_vf_rang_rel, r.claude_tipps) == (None, 1.1, True, 0.5, False)
    assert replace(r, ab=wr.regel().ab) == wr.regel()           # ab 24.12.2026 nur anderer Einsatz für Modell C
    assert r.ab == wr.regel("2026-12-22").ab and wr.frist_ab() <= "2026-12-16"
    a, b, c = (_feld_vf(f"20261223R1C{i}") for i in (1, 2, 3))   # a: C-Pferd Nr. 4 auf Rang 4/5 (0,75) → nur Test, Nr. 3 rückt nicht nach
    b["runners"][2]["power"]["wert"] = 1.6                      # b: C-Pferd Nr. 3 auf Rang 3/5 (genau 0,5) → Wette
    c["runners"][1]["power"]["wert"] = 1.7                      # c: C-Pferd ist der A-Tipp
    b["race_no"], c["race_no"] = 2, 3
    karte = {"date": "2026-12-23", "races": {x["race_id"]: x for x in (a, b, c)}}
    dg = {"datum": "2026-12-23", "rennen": [{"race_id": x, "status": "bearbeitet", "kandidaten": []} for x in karte["races"]]}
    for _ in range(2):                                          # vor und nach dem Markieren der Karte gleich
        ts, _x = au.tipps(karte, dg, "13:00")
        assert [(t["race_id"][-4:], t["nr"], t["klasse"], bool(t.get("top_vf"))) for t in ts] == [
            ("R1C1", 2, "A", False), ("R1C2", 2, "A", False), ("R1C2", 3, "C", True), ("R1C3", 2, "A", False)]
        assert not any(t.get("gold") or t.get("beobachten") for t in ts) and ts[2]["grund"].startswith("Modell C") and "relativ 0,50" in ts[2]["grund"]
        assert wr.markieren(karte) == 4
    assert au.einsaetze(ts, 1000.0, "2026-12-23")[2]["einsatz"] == wr.einsatz_ab(0.15, 9.0, 1000.0, "B")
    assert (karte["wettregel"]["top_vf_wetten"], karte["wettregel"]["top_vf_rang_rel"], karte["wettregel"]["gold_vf"]) == (True, 0.5, None)
    mt = lambda rn: {x["no"]: x["power"]["modell_tipp"] for x in rn["runners"] if x["power"].get("modell_tipp")}
    assert set(mt(a)) == {2, 4} and mt(a)[4]["beobachten"] is True and "keine Wette" in mt(a)[4]["grund"]
    assert set(mt(b)) == {2, 3} and "beobachten" not in mt(b)[3] and set(mt(c)) == {2} and mt(c)[2]["auch_c"] is True


def test_modell_c_nur_beobachten():
    """top_vf.wetten false: Modell C nie im Payload, auf der Karte ohne Einsatz."""
    r, rn = replace(wr.regel("2026-12-22"), top_vf=1.1, top_vf_wetten=False), _feld_vf()
    assert [t["no"] for t in wr.modell_tipps(rn, r)] == [2, 3] and wr.beobachtet(rn, r)["no"] == 4
    assert wr.markieren({"date": "2026-12-23", "races": {"a": rn}}, r) == 2 and rn["runners"][3]["power"]["modell_tipp"]["beobachten"] is True
    t = (ROOT / "racecard_template.html").read_text(encoding="utf-8")
    assert "t.beobachten ? 'nur Test'" in t and "T.beobachten ? 'keine Wette'" in t and "filter(t => !t.beobachten)" in t

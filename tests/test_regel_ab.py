"""Regel A/B (ab 16.12.2026): Auswahl, Einsatz und Auswertung – Python (wettregel, value_bets), Dashboard (JS),
Karte (JS), Wett-Agent (ausloesen, bet_multi) rechnen gleich.

Die Kontrolle auf echten Daten (18.10.–15.12.2026) läuft nur mit REGEL_AB_DASHBOARD = Pfad zu einer
value_dashboard.html (aus Drive, racecards/), sonst wird sie übersprungen.
"""
import importlib.util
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
    assert wr.regel().ab == wr.RegelAB() and wr.regel_ab_seit() == "2026-12-16"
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


def test_einsatz_bet_multi_gleich_wettregel():
    r = wr.regel_ab()
    assert (bm.KELLY_TEIL, bm.BANK_TEIL, bm.GRUND_MIN, bm.BANK_TEIL_B, bm.DECKEL_B) == \
        (r.kelly, r.bank_teil_a, r.mindest, r.bank_teil_b, r.deckel_b)
    for p, fk, bank, kl in itertools.product((None, 0.05, 0.162, 0.25, 0.4), (1.8, 5.0, 8.5, 21.0),
                                             (60, 174.21, 400, 1000), (None, "A", "B")):
        assert bm.einsatz(5, p, fk, bank, kl) == wr.einsatz_ab(p, fk, bank, kl), (p, fk, bank, kl)
        assert bm.einsatz(10, p, fk, bank, kl) == wr.einsatz(p, fk, bank, nap=True)   # NAP: Klasse ohne Wirkung


def test_einsatz_dashboard_und_karte_gleich_python():
    faelle = [(p, fk, b, kl) for p in (None, 0.05, 0.162, 0.25, 0.4) for fk in (1.8, 5.0, 8.5, 21.0)
              for b in (60, 174.21, 400, 1000) for kl in (None, "A", "B")]
    out = _node(_sim_js() + f"\nconst F = {json.dumps(faelle)};\n"
                "console.log(JSON.stringify(F.map(([p, fk, b, k]) => einsatz(b, p, fk, 'ab', 1, false, k))));")
    assert out == [wr.einsatz_ab(p, fk, b, kl) for p, fk, b, kl in faelle]
    t = (ROOT / "racecard_template.html").read_text(encoding="utf-8")
    teil = t[t.index("let WR = "):t.index("function tippN(TR)")]
    wrj = {"einsatz": {"kelly": 0.125, "bank_teil": 0.01, "mindest": 5, "nap_faktor": 2}, "ab": vars(wr.regel_ab())}
    tk = [(p * fk - 1) / (fk - 1) for p, fk, _, _ in faelle if p]
    ks = [(k, b, kl) for k, (p, fk, b, kl) in zip(tk, [f for f in faelle if f[0]]) if k > 0 and kl]
    out = _node(teil + f"\nWR = {json.dumps(wrj)};\nconst F = {json.dumps(ks)};\n"
                "console.log(JSON.stringify(F.map(([k, b, kl]) => tippEinsatz(b, {kelly: k, klasse: kl}))));")
    erw = []
    for k, b, kl in ks:
        a = wr.regel_ab()
        x = max(a.mindest, b * (a.bank_teil_b if kl == "B" else a.bank_teil_a), b * a.kelly * k)
        erw.append(int((min(x, b * a.deckel_b) if kl == "B" else x) + 0.5))
    assert out == erw


# ------------------------------------------------------------------ Dashboard-Rechnung (value_bets ↔ JS)

def _f(**kw):
    return vb.FilterConfig(minw=0.0, mode="none", regel_ab=True, **kw)


def test_regel_ab_spalten_im_pool():
    pool = pd.DataFrame({"date": "20261216", "race": "R1C1", "race_id": "R1", "no": [1, 2, 5, 6],
                         "n": 8, "wert": [-0.05, 0.4, 0.3, 0.2], "vf": [1.2, 1.0, 1.1, 1.1], "fk_sieg": [2.5, 6.0, 20.0, 30.0],
                         "mrang": [1, 2, 4, 6], "rank_fq": [1, 2, 4, 6]})
    p = vb.regel_ab_spalten(pool).set_index("no")
    assert p.loc[2, "klasse"] == "A" and p["klasse"].notna().sum() == 1       # Anteil 2 ÷ 5 = 0,4
    assert abs(p.loc[1, "anteil"] - 0.4) < 1e-12
    assert list(vb.auswahl(pool, _f())["no"]) == [2]
    assert vb.auswahl(pool, _f(fk_max=5.0)).empty                             # übrige Filter schränken weiter ein


def _ab_faelle():
    return [(_f(), "ab", "sieg"), (_f(), "level1", "sieg"), (_f(), "agent", "sieg"), (_f(), "kelly8", "ew"),
            (_f(min_kelly=0.03), "ab", "sieg"), (_f(fk_min=3, fk_max=20), "ab", "ew"),
            (vb.FilterConfig(minw=0.0, mode="none"), "ab", "sieg"),          # ohne Regel: Einsatz wie A
            (_f(gold=True), "ab", "sieg"), (_f(gold=True), "kelly8", "ew"),  # A/B + Gold
            (vb.FilterConfig(minw=0.0, mode="none", gold=True), "ab", "sieg"),   # Gold allein
            (vb.FilterConfig(minw=0.0, mode="none", gold=True, fk_max=15), "agent", "sieg")]


def test_simulation_und_auswertung_python_gleich_js(tmp_path):
    pool = _zufallspool(tmp_path)
    faelle = _ab_faelle()
    daten = json.dumps(vb.dashboard_daten(pool))
    js = _node(_sim_js() + f"\nconst pool = zeilen({daten});\nconst faelle = {json.dumps([[vars(f), v, w] for f, v, w in faelle])};\n"
               "console.log(JSON.stringify(faelle.map(([f, v, w]) => { const r = simulieren(pool, f, v, 1000, w);"
               " const g = auswertungGruppen(!!f.regel_ab, !!f.gold);"
               " return {bets: r.bets.map(b => [b.race_id, b.no, b.klasse || null, b.stake_win, b.profit]),"
               " bank: r.kpi.bank, ab: abAuswertung(r.bets, 1000, null, null, g),"
               " vor: abAuswertung(r.bets, 1000, '20250912', null, g)}; })));")
    gesehen = set()
    for (f, v, w), j in zip(faelle, js):
        py = vb.simulate(pool, f, vb.StakingConfig(v, wettart=w))
        b = py.bets_df
        assert j["bets"] == [[r, int(n), k, s, p] for r, n, k, s, p in
                             zip(b["race_id"], b["no"], b["klasse"], b["stake_win"], b["profit"])], (f, v)
        assert j["bank"] == py.kpi_dict["bank"]
        gr = vb.auswertung_gruppen(f.regel_ab, f.gold)
        py_ab = vb.ab_auswertung(b, 1000, gruppen=gr) + vb.ab_auswertung(b, 1000, "20250912", gruppen=gr)
        assert len(j["ab"] + j["vor"]) == len(py_ab)
        for x, y in zip(j["ab"] + j["vor"], py_ab):
            assert set(x) == set(y), (f, v)
            for k in x:
                assert x[k] == pytest.approx(y[k], abs=1e-9) if isinstance(y[k], float) else x[k] == y[k], (f, v, k)
        if f.regel_ab or f.gold:
            gesehen |= set(b["klasse"])
    assert gesehen == {"A", "B", "G"}, "Zufallspool deckt alle Klassen ab"


def test_ab_auswertung_kennzahlen():
    bets = pd.DataFrame({
        "date": ["20261216", "20261216", "20261217", "20261223", "20261223"], "race_id": ["a", "b", "c", "d", "e"],
        "no": 1, "klasse": ["B", "A", "B", "B", "A"], "won": [True, False, False, True, False],
        "placed": [True, True, False, True, False], "stake": [10.0, 10.0, 10.0, 10.0, 10.0],
        "profit": [39.5, -10.5, -10.5, 9.5, -10.5], "fk_sieg": [5.0, 3.0, 8.0, 2.0, 4.0],
        "toto_end": [6.0, None, 9.0, 2.5, None]})
    a, b, ob = vb.ab_auswertung(bets, 100)
    assert (a["gruppe"], a["n"], a["siege"], b["n"], ob["n"]) == ("A gesamt", 5, 2, 3, 2)
    assert a["gewinn"] == 17.5 and a["roi"] == pytest.approx(17.5 / 50)
    assert a["roi_ohne_top3"] == pytest.approx(-21.0 / 20)                    # ohne 39,5 / 9,5 / −10,5 (erste)
    assert (a["wochen_plus"], a["wochen"]) == (1, 2)                          # KW 51: +8,0 · KW 52: −1,0
    assert a["rueckgang"] == 22.0 and a["rueckgang_anteil"] == pytest.approx(22.0 / 139.5)   # 139,5 → 117,5
    assert a["platzquote"] == 0.6 and a["trefferquote"] == 0.4
    assert a["fk_mittel"] == pytest.approx(4.4) and a["toto_mittel"] == pytest.approx(17.5 / 3)
    assert b["gewinn"] == 38.5 and ob["gewinn"] == -21.0
    leer = vb.ab_auswertung(bets, 100, von="20270101")
    assert [g["n"] for g in leer] == [0, 0, 0] and leer[0]["roi"] is None


def test_dashboard_bietet_regel_ab_an():
    html = vb.TEMPLATE.read_text(encoding="utf-8")
    assert '<option value="ab">' in html and '<option value="level1">' in html and 'id="ab"' in html
    assert 'id="alte_regel"' in html and 'id="ab_vor"' in html and 'id="ab_rueck"' in html
    d = vb.dashboard_daten(pd.DataFrame())
    assert d["vorgabe"]["ab"] is True and d["regel_ab"]["seit"] == "2026-12-16"
    assert "seit" in d["regel_ab"] and d["regel_ab"]["anteil_max"] == 0.2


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
    a, b, _ = vb.ab_auswertung(res.bets_df, 1000)
    assert (a["n"], a["siege"], a["gewinn"], round(100 * a["roi"])) == (411, 115, 254.35, 62)
    assert (b["n"], b["siege"], b["gewinn"], round(100 * b["roi"])) == (304, 91, 228.7, 75)
    assert res.bets_df.groupby("race_id").size().max() == 2
    js = _node(_sim_js() + f"\nconst pool = zeilen({json.dumps(d)}).filter(r => r.date >= '20261018' && r.date <= '20261215');\n"
               f"const r = simulieren(pool, {json.dumps(vars(_f()))}, 'level1', 1000, 'sieg');\n"
               "console.log(JSON.stringify(abAuswertung(r.bets, 1000)));")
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


# ------------------------------------------------------------------ Gold im Dashboard (value_bets ↔ wettregel ↔ JS)

def test_gold_spalten_wie_wettregel_gold_tipp():
    # dasselbe Rennen als Karte (wettregel.gold_tipp) und als Pool-Zeilen (value_bets.gold_spalten)
    st = [(1, 0.30, 3.0, 1.2), (2, 0.25, 6.0, 1.05), (3, 0.15, 9.0, 1.3), (4, 0.10, 12.0, 1.5), (6, 0.05, 30.0, 1.0),
          (7, 0.15, 8.0, 1.4)]
    rn = {"runners": [_gl(no, p, fk, vf) for no, p, fk, vf in st]}
    ps = [p for _, p, _, _ in st]
    pool = pd.DataFrame({"race_id": "R1", "no": [no for no, *_ in st], "n": len(st),
                         "wert": [fk * p - 1 for _, p, fk, _ in st], "vf": [vf for *_, vf in st],
                         "fk_sieg": [fk for _, _, fk, _ in st], "mrang": [1 + sum(q > p for q in ps) for p in ps],
                         "rank_fq": 0})
    g = vb.gold_spalten(pool).set_index("no")["gold"]
    erw = wr.gold_tipp(rn, 1.1, 0.5)["no"]                      # Rang 3 gleichauf: Nr. 3 (VF 1,3) und 7 (VF 1,4)
    assert erw == 7 and list(g[g].index) == [erw]


def test_gold_auswahl_klasse_und_einsatz_wie_b():
    pool = pd.DataFrame({"date": "20261221", "race": "R1C1", "race_id": "R1", "no": [1, 2, 3, 4, 5, 6],
                         "n": 6, "wert": [0.2, 0.3, 0.35, 0.1, -0.1, 0.5], "vf": [1.05, 1.0, 1.15, 1.2, 1.3, 1.5],
                         "fk_sieg": [4.0, 6.0, 9.0, 12.0, 15.0, 30.0], "mrang": [1, 2, 3, 4, 5, 6], "rank_fq": 0})
    # A/B: Nr. 1 (Rang 1). Gold: Nr. 3 (Rang 3, relativ 0,4); Nr. 4 relativ 0,6, Nr. 5 ohne Value, Nr. 6 relativ 1
    ab = vb.auswahl(pool, _f(gold=True)).set_index("no")["klasse"]
    assert ab.to_dict() == {1: "A", 3: "G"}                       # Anteil 2 ÷ 3 > 0,2 → A
    assert vb.auswahl(pool, vb.FilterConfig(minw=0.0, mode="none", gold=True)).set_index("no")["klasse"].to_dict() == {3: "G"}
    s = vb.StakingConfig("ab", wettart="sieg")
    assert vb.einsatz(1000.0, 0.15, 9.0, s, klasse="G") == vb.einsatz(1000.0, 0.15, 9.0, s, klasse="B") == 15
    pool.loc[pool["no"] == 1, "vf"] = 1.12                       # Nr. 1 ist A/B und zugleich Gold: nur einmal
    assert vb.auswahl(pool, _f(gold=True)).set_index("no")["klasse"].to_dict().keys() == {1}


def test_auswertung_gruppen_und_dashboard_gold():
    assert [g[0] for g in vb.auswertung_gruppen(True, True)] == ["A gesamt", "B", "A ohne B", "Gold", "A/B + Gold"]
    assert [g[0] for g in vb.auswertung_gruppen(False, True)] == ["Gold"]
    assert vb.auswertung_gruppen() == vb.AB_GRUPPEN
    out = _node(_sim_js() + "\nconsole.log(JSON.stringify([auswertungGruppen(true, true), auswertungGruppen(false, true),"
                " auswertungGruppen(true, false)]));")
    assert out == [[[n, list(k)] for n, k in vb.auswertung_gruppen(a, g)] for a, g in ((True, True), (False, True), (True, False))]
    d = vb.dashboard_daten(pd.DataFrame())
    assert d["gold"] == {"vf_min": 1.1, "rang_rel_max": 0.5, "seit": "2026-12-21"}
    assert d["vorgabe"].get("gd") is None                         # Vorgabe unverändert: Gold nur per Schalter
    html = vb.TEMPLATE.read_text(encoding="utf-8")
    assert 'id="gd"' in html and "gd: false" in html and 'id="ab_titel"' in html

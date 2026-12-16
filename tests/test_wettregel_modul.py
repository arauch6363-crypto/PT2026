"""wettregel.py: Modell-Regel und Einsatz an einer Stelle (Karte, Wett-Agent, Dashboard lesen sie)."""
import importlib.util
import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wettregel as wr  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "bet_multi", ROOT / "agent_wettstar" / "wettstar-bettor" / "scripts" / "bet_multi.py")
bm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bm)


def _rennen(*starter):
    """starter: (no, power.sieg, power.wert, fk)"""
    return {"race_id": "R1C1", "runners": [{"no": no, "horse": f"P{no}", "power": {"sieg": p, "wert": vf},
                                             "fk": {"sieg": fk}} for no, p, vf, fk in starter]}


ALT = wr.regel("2026-12-15")   # bisherige Modell-Regel; ab 16.12.2026 Regel A/B (tests/test_regel_ab.py)


def test_regel_aus_juengstem_eintrag():
    r = wr.regel()
    assert r.ab is not None and r.ab.anteil_max == 0.2                           # Regel A/B
    assert (r.kelly, r.bank_teil, r.mindest, r.nap_faktor) == (0.125, 0.01, 5.0, 2.0)   # NAP/BET unverändert
    assert (ALT.rang_max, ALT.rang_immer, ALT.vf_min, ALT.ab) == (3, 2, 1.05, None)


def test_regel_nach_datum():
    eintraege = json.loads((ROOT / "wettregel.json").read_text(encoding="utf-8"))["eintraege"]
    assert wr.eintrag(eintraege[0]["ab"])["ab"] == eintraege[0]["ab"]
    assert wr.eintrag("2099-01-01") == eintraege[-1]
    assert wr.eintrag("2000-01-01") == eintraege[0]          # vor dem ersten Eintrag: der erste
    assert wr.eintrag(eintraege[0]["ab"].replace("-", "")) == eintraege[0]   # auch JJJJMMTT


def test_modell_tipps_mit_kennzahlen():
    r = _rennen((1, 0.30, 1.10, 3.5), (2, 0.20, 1.06, 9.0), (3, 0.20, 1.20, 12.0), (4, 0.10, 2.0, 30.0))
    ts = wr.modell_tipps(r, ALT)
    assert [t["no"] for t in ts] == [1, 2, 3]                 # Nr. 4: Rang 4
    t1 = ts[0]
    assert t1["mrang"] == 1 and t1["vf"] == 1.10
    assert abs(t1["wert"] - (3.5 * 0.30 - 1)) < 1e-12
    assert abs(t1["kelly"] - (3.5 * 0.30 - 1) / 2.5) < 1e-12


def test_einsatz_gleich_bet_multi():
    for p, fk, bank, nap in itertools.product((None, 0.05, 0.162, 0.25, 0.4), (1.8, 5.0, 8.5, 21.0),
                                              (60, 174.21, 400, 1000), (False, True)):
        assert wr.einsatz(p, fk, bank, nap=nap) == bm.einsatz(10 if nap else 5, p, fk, bank), (p, fk, bank, nap)


def test_markieren_schreibt_flags_und_regel():
    daten = {"races": {"R1C1": _rennen((1, 0.30, 1.10, 3.5), (2, 0.05, 1.0, 9.0))}}
    n = wr.markieren(daten, ALT)
    assert n == 1
    x1, x2 = daten["races"]["R1C1"]["runners"]
    assert x1["power"]["modell_tipp"]["mrang"] == 1
    assert "modell_tipp" not in x2["power"]
    assert daten["wettregel"]["einsatz"] == {"kelly": 0.125, "bank_teil": 0.01, "mindest": 5.0, "nap_faktor": 2.0}
    x2["power"]["modell_tipp"] = {"alt": 1}                   # alte Markierung wird entfernt
    wr.markieren(daten, ALT)
    assert "modell_tipp" not in x2["power"]


def _node(js: str):
    import shutil
    import subprocess
    import pytest
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    import tempfile
    with tempfile.TemporaryDirectory() as d:          # als Datei: „node -e“ stößt an die Längengrenze eines Arguments
        (Path(d) / "t.js").write_text(js, encoding="utf-8")
        return json.loads(subprocess.run(["node", str(Path(d) / "t.js")], capture_output=True, text=True,
                                         check=True).stdout)


def test_dashboard_einsatz_agent_gleich_python():
    t = (ROOT / "value_dashboard_template.html").read_text(encoding="utf-8")
    sim = t[t.index("// SIM-START"):t.index("// SIM-END")]
    faelle = [(p, fk, bank, faktor) for p in (0.05, 0.162, 0.25, 0.4) for fk in (1.8, 5.0, 8.5, 21.0)
              for bank in (60, 174.21, 1000) for faktor in (1, 0.5)]
    f = json.dumps(faelle)
    js = (sim + "\nconst F = " + f + ";\nconsole.log(JSON.stringify("
          "F.map(([p, fk, b, e]) => claudeEinsatz(b, {p: p, claude_fk: fk, claude_einh: e}, 'agent'))"
          ".concat(F.map(([p, fk, b]) => einsatz(b, p, fk, 'agent')))));")
    out = _node(js)
    erw = [wr.einsatz(p, fk, b, nap=f >= 1) for p, fk, b, f in faelle] + [wr.einsatz(p, fk, b) for p, fk, b, _ in faelle]
    assert out == erw


def test_karte_zeigt_markierte_modell_tipps_mit_agent_einsatz():
    t = (ROOT / "racecard_template.html").read_text(encoding="utf-8")
    teil = t[t.index("let WR = "):t.index("function tippN(TR)")]
    daten = {"races": {"R1C1": _rennen((1, 0.30, 1.10, 3.5), (2, 0.20, 1.06, 9.0), (3, 0.05, 1.0, 30.0))}}
    daten["races"]["R1C1"]["runners"][1]["claude"] = {"urteil": "wette"}       # NAP: kein MODELL-Tipp dazu
    wr.markieren(daten, ALT)
    js = (teil + "\nconst D = " + json.dumps(daten) + ";\nWR = D.wettregel;\n"
          "const ts = modellTipps(D.races.R1C1);\n"
          "console.log(JSON.stringify(ts.map(t => [t.no, t.mrang, tippEinsatz(400, t), tippEinsatz(60, t)])));")
    out = _node(js)
    tipps = [m for m in wr.modell_tipps(daten["races"]["R1C1"], ALT) if m["no"] != 2]
    assert out == [[m["no"], m["mrang"], wr.einsatz(m["p"], m["fk"], 400), wr.einsatz(m["p"], m["fk"], 60)]
                   for m in tipps]

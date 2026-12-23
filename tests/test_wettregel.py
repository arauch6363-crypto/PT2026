"""wettregel.json: Aufbau und Übereinstimmung mit der Dashboard-Vorgabe (Umsetzungsplan Toto, Q35–Q37)."""
import json
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _eintraege() -> list[dict]:
    return json.loads((ROOT / "wettregel.json").read_text(encoding="utf-8"))["eintraege"]


def _vorgabe_dashboard() -> dict:
    html = (ROOT / "value_dashboard_template.html").read_text(encoding="utf-8")
    m = re.search(r"const VORGABE = \{\.\.\.(\{.*?\}),", html)
    assert m, "VORGABE nicht im Dashboard gefunden"
    js = re.sub(r"(\w+):", r'"\1":', m.group(1)).replace("'", '"')
    return json.loads(js)


def test_eintraege_aufbau():
    e = _eintraege()
    assert e, "mindestens ein Eintrag"
    tage = [date.fromisoformat(x["ab"]) for x in e]
    assert tage == sorted(tage) and len(set(tage)) == len(tage), "Einträge aufsteigend nach 'ab', ohne Doppel"
    for x in e:
        assert set(x) >= {"ab", "grund", "filter", "schwellen"}
        assert set(x["schwellen"]) == {"toto_value_b", "toto_kandidat"}
        assert all(isinstance(v, (int, float)) for v in x["schwellen"].values())


def test_erster_eintrag_wie_entschieden():
    x = _eintraege()[0]
    assert x["ab"] == "2026-12-07"
    assert x["schwellen"] == {"toto_value_b": 0.0, "toto_kandidat": 0.10}


def test_dashboard_bekommt_juengsten_eintrag_als_vorgabe():
    import sys
    sys.path.insert(0, str(ROOT))
    import pandas as pd
    import value_bets as vb
    d = vb.dashboard_daten(pd.DataFrame())
    assert d["vorgabe"] == {k: v for k, v in _eintraege()[-1]["filter"].items() if k != "ab"}   # Regel A/B: wettregel.regeln
    assert set(d["vorgabe"]) <= set(_vorgabe_dashboard()), "jedes Feld der Wettregel kennt das Dashboard"
    html = (ROOT / "value_dashboard_template.html").read_text(encoding="utf-8")
    assert f'<option value="{d["vorgabe"]["st"]}"' in html, "Einsatz-Variante der Wettregel im Dashboard wählbar"
    assert "...((DATA && DATA.vorgabe) || {})" in html

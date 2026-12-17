"""Tests der Lernschleifen-Metriken (lernschleife/metriken.py)."""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lernschleife import metriken  # noqa: E402


def _eintrag(rid="20261215R1C1", teil="pruef", live=None, ns=None):
    # 4 Starter; Nr. 1 Favorit, dessen Quote fällt; Nr. 3 gewinnt (Außenseiter)
    markt = {"1": {"fk": 2.0, "endquote": 1.6, "pos": 2, "ns": False},
             "2": {"fk": 4.0, "endquote": 5.0, "pos": 3, "ns": False},
             "3": {"fk": 8.0, "endquote": 8.0, "pos": 1, "ns": False},
             "4": {"fk": 10.0, "endquote": 12.0, "pos": 4, "ns": False},
             "5": {"fk": 6.0, "endquote": None, "pos": None, "ns": True}}
    if live is None:
        live = [{"no": 1, "urteil": "wette", "spanne": [1.8, 2.2]},
                {"no": 3, "urteil": "nein", "spanne": [10.0, 14.0]},
                {"no": 5, "urteil": "klein", "spanne": [5.0, 7.0]}]
    return {"race_id": rid, "teil": teil, "markt": markt, "live": live, "ns_kandidaten": ns or [], "sieger": [3]}


def test_starter_normiert_und_ohne_nichtstarter():
    st = metriken.starter(_eintrag())
    assert set(st) == {1, 2, 3, 4}
    assert math.isclose(sum(s["p_fk"] for s in st.values()), 1.0)
    assert math.isclose(sum(s["p_end"] for s in st.values()), 1.0)
    assert st[1]["b"] > 0 > st[4]["b"]
    assert st[3]["g"] == 1.0 and st[4]["g"] == 0.0 and math.isclose(st[1]["g"], 2 / 3)


def test_kleines_feld_zaehlt_nicht():
    e = _eintrag()
    for no in ("3", "4"):
        e["markt"][no]["ns"] = True
    assert metriken.starter(e) == {}


def test_kandidaten_ertrag_und_kante():
    z = {r["no"]: r for r in metriken.kandidaten(_eintrag())}
    assert set(z) == {1, 3}                      # Nichtstarter Nr. 5 fällt weg
    assert z[1]["u"] == 1.0 and z[1]["ertrag"] == -1.0
    assert z[3]["u"] == 0.0 and z[3]["ertrag"] == 0.0 and z[3]["gewonnen"]
    assert math.isclose(z[1]["e"], math.log(2.0 / 2.0))
    assert math.isclose(z[3]["e"], math.log(8.0 / 12.0))
    gewinn = metriken.kandidaten(_eintrag(live=[{"no": 3, "urteil": "klein", "spanne": [6, 8]}]))[0]
    assert math.isclose(gewinn["ertrag"], 0.5 * 7.0)


def test_paar_vorzeichen():
    e = _eintrag()
    champion = [{"no": 1, "urteil": "nein", "spanne": [2.4, 2.6]}, {"no": 4, "urteil": "wette", "spanne": [8, 9]}]
    herausf = [{"no": 1, "urteil": "wette", "spanne": [1.8, 2.0]}, {"no": 4, "urteil": "nein", "spanne": [12, 14]}]
    p = metriken.paar(e, herausf, champion)
    # Herausforderer setzt auf das Pferd, dessen Quote fällt, und lässt das mit steigender Quote weg
    assert p["dM1"] > 0 and p["dM1b"] > 0 and p["gedreht"] == 2
    assert metriken.paar(e, champion, champion)["dM1"] == 0
    assert metriken.paar(_eintrag(ns=[5]), herausf, champion) is None


def test_erwartung_und_z():
    tage = [{"tag": "20261215", "rennen": {"a": _eintrag()}}]
    erw = metriken.erwartung(tage)
    assert sum(k["n"] for k in erw.values()) == 4
    z = metriken.zeilen(tage)
    assert all(r["z"] is not None for r in z)


def test_champion_bericht_mit_bootstrap():
    tage = []
    for i in range(6):
        tag = f"202612{10 + i}"
        tage.append({"tag": tag, "rennen": {f"{tag}R1C{j}": _eintrag(f"{tag}R1C{j}") for j in range(1, 3)},
                     "uebersprungen": {}})
    b = metriken.champion(tage)
    assert b["tage"] == 6 and b["rennen"] == 12 and b["kandidaten"] == 24
    assert b["je_urteil"]["wette"]["n"] == 12 and b["je_urteil"]["wette"]["roi"] == -1.0
    assert b["trennung_b"]["wert"] > 0
    iv = b["trennung_b"]["intervall_90"]
    assert iv and iv[0] <= b["trennung_b"]["wert"] <= iv[1]
    assert "Trennung Tipp − nein" in metriken.text(b)
    assert metriken.champion(tage, "ideen")["kandidaten"] == 0

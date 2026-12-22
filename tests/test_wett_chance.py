"""Wett-Chance (Schattenversion): Mischung, Protokoll nur vor dem Start, Tipps wie die Wettregel, Auswertung."""
import copy
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import racecard  # noqa: E402
import wett_chance as wc  # noqa: E402
import wettregel as wr  # noqa: E402

P = [0.30, 0.25, 0.20, 0.15, 0.10]
FK = [3.8, 4.6, 3.2, 5.5, 9.0]                          # Rang 1 +14 %, Rang 2 +15 %, Rang 3 −36 %, …
VOR, NACH = datetime(2026, 12, 23, 12, 0), datetime(2026, 12, 23, 14, 0)


def rennen(rid="20261223R1C1", p=P, fk=FK, vf=1.2, zeit="13:50"):
    return {"race_id": rid, "time": zeit, "runners": [
        {"no": i + 1, "horse": f"P{i + 1}", "power": {"sieg": a, "wert": vf}, "fk": {"sieg": b}}
        for i, (a, b) in enumerate(zip(p, fk))]}


def karte(*rs):
    return {"date": "2026-12-23", "races": {r["race_id"]: r for r in rs}}


def test_festkurs_chance_ohne_marge():
    p = wc.festkurs_chance(FK)
    q = 1 / np.array(FK)
    assert p.sum() == pytest.approx(1) and list(np.argsort(p)) == list(np.argsort(q))
    assert p[4] / p[2] < q[4] / q[2]                      # mehr Marge beim Außenseiter
    for fk in ([3.0, None, 4.0], [3.0, 1.0, 4.0], [10.0] * 5, [2.0] * 5, [2.0]):   # unvollständig oder Summe unplausibel
        assert wc.festkurs_chance(fk) is None


def test_mischung_liegt_zwischen_modell_und_festkurs():
    w, m = wc.mischen(P, FK), wc.festkurs_chance(FK)
    assert w.sum() == pytest.approx(1)
    nur_modell = wc.mischen(P, FK, {"festkurs": 0.0, "modell": 1.0})
    nur_kurs = wc.mischen(P, FK, {"festkurs": 1.0, "modell": 0.0})
    assert np.allclose(nur_modell, P) and np.allclose(nur_kurs, m)
    assert P[0] > w[0] > m[0] and P[2] < w[2] < m[2]
    e = m ** 0.3 * np.array(P) ** 0.7
    assert np.allclose(w, e / e.sum())
    assert wc.mischen([0.5, None, 0.2, 0.2, 0.1], FK) is None


def test_zeilen_tipps_wie_wettregel_und_rang_bleibt():
    r = rennen()
    vorher = copy.deepcopy(r)
    d = pd.DataFrame(wc.rennen_zeilen(r, "2026-12-23"))
    assert r == vorher                                    # Karte unverändert
    regel = wr.regel("2026-12-23")
    echt = {t["no"]: t for t in wr.modell_tipps(r, regel)}
    assert set(d.loc[d["tipp_fair"].notna(), "no"]) == set(echt) == {1}
    assert list(d["mrang"]) == [1, 2, 3, 4, 5]
    assert np.allclose(d["value_fair"], np.array(P) * FK - 1, atol=1e-4)
    assert np.allclose(d["value_wett"], d["p_wett"] * d["fk"] - 1, atol=1e-3)
    t = d[d["no"] == 1].iloc[0]
    assert t["einsatz_fair"] == wr.einsatz_ab(P[0], FK[0], 1000, echt[1]["klasse"], regel.ab)
    assert 0 < t["value_wett"] < t["value_fair"] and t["einsatz_wett"] <= t["einsatz_fair"]
    # knapper Value fällt mit der Wett-Chance weg, der nächste Rang rückt nach (Value-Faktor < 1,1: nur Regel A/B)
    d = pd.DataFrame(wc.rennen_zeilen(rennen(fk=[3.4, 4.8, 3.2, 5.5, 9.0], vf=1.05), "2026-12-23")).set_index("no")
    assert d["tipp_fair"].notna().tolist() == [True, False, False, False, False]
    assert d["tipp_wett"].notna().tolist() == [False, True, False, False, False]


def test_wettregel_ohne_wett_unveraendert():
    r, regel = rennen(), wr.regel("2026-12-23")
    p = {i + 1: x for i, x in enumerate(P)}
    assert wr.modell_tipps(r, regel, p) == wr.modell_tipps(r, regel)
    assert wr.modell_tipps(r, regel, {}) == []
    with pytest.raises(ValueError):
        wr.modell_tipps(r, wr.regel("2026-12-08"), p)


def test_protokoll_nur_vor_dem_start(tmp_path):
    a, b = rennen(), rennen("20261223R1C2", zeit="14:25")
    ohne = rennen("20261223R1C3", fk=[3.8, None, 3.2, 5.5, 9.0], zeit="15:00")
    assert wc.protokollieren(karte(a, b, ohne), tmp_path, VOR) == 2
    d = pd.read_csv(wc.datei(tmp_path, "2026-12-23"))
    assert len(d) == 10 and set(d["version"]) == {wc.GEWICHTE["version"]}
    # nach dem Start von C1: neue Kurse ändern nur C2, C1 bleibt wie protokolliert
    for r in (a, b):
        r["runners"][0]["fk"]["sieg"] = 4.2
    assert wc.protokollieren(karte(a, b), tmp_path, NACH) == 1
    d = pd.read_csv(wc.datei(tmp_path, "2026-12-23")).set_index(["race_id", "no"])
    assert len(d) == 10 and d.loc[("20261223R1C1", 1), "fk"] == 3.8 and d.loc[("20261223R1C2", 1), "fk"] == 4.2
    assert wc.protokollieren(karte(a, b), tmp_path, datetime(2026, 12, 24, 9, 0)) == 0      # Karte von gestern
    assert wc.protokollieren(karte(ohne), tmp_path / "leer", VOR) == 0 and not (tmp_path / "leer").exists()


def test_racecard_schreibt_schatten_ohne_karte_zu_aendern(tmp_path, monkeypatch, capsys):
    k = karte(rennen())
    vorher = json.dumps(k)
    echt = wc.protokollieren
    monkeypatch.setattr(wc, "protokollieren", lambda d, b: echt(d, b, VOR))
    racecard.wett_chance_protokollieren(k, tmp_path)
    assert wc.datei(tmp_path, "2026-12-23").exists() and json.dumps(k) == vorher

    def kaputt(*a):
        raise RuntimeError("Drive weg")
    monkeypatch.setattr(wc, "protokollieren", kaputt)
    racecard.wett_chance_protokollieren(k, tmp_path)          # hält die Karte nicht auf
    assert "Drive weg" in capsys.readouterr().out


def _ergebnis(base, einlauf: dict, nr=()):
    for t in ("pmu_runners", "pmu_races"):
        (base / "parquet" / t).mkdir(parents=True, exist_ok=True)
    z = [{"race_id": r, "saddle_no": n, "horse": f"P{n}", "finish_pos": float(o.index(n) + 1) if n in o else None,
          "odds_final": q, "status": "NON_PARTANT" if (r, n) in nr else "PARTANT", "incident": None}
         for r, o in einlauf.items() for n, q in zip(range(1, 6), [3.5, 5.0, 3.0, 6.0, 12.0])]
    pd.DataFrame(z).to_parquet(base / "parquet" / "pmu_runners" / "20261223.parquet")
    pd.DataFrame([{"race_id": r, "finish_order": " - ".join(map(str, o))} for r, o in einlauf.items()]).to_parquet(
        base / "parquet" / "pmu_races" / "20261223.parquet")


def test_auswertung(tmp_path):
    texte = []
    assert wc.auswerten(tmp_path, texte.append) == {} and "Noch keine" in texte[0]
    c1, c2, c3 = "20261223R1C1", "20261223R1C2", "20261223R1C3"
    wc.protokollieren(karte(rennen(c1), rennen(c2), rennen(c3)), tmp_path, VOR)
    _ergebnis(tmp_path, {c1: [1, 2, 3, 4, 5], c2: [3, 1, 2, 4]}, nr={(c2, 5)})      # C3 noch ohne Ergebnis
    d = wc.laden(tmp_path)
    assert d.groupby("race_id").size().to_dict() == {c1: 5, c2: 4}                 # Nichtstarter raus
    assert d.groupby("race_id")["p_end"].sum().tolist() == pytest.approx([1, 1])
    e = wc.auswerten(tmp_path, texte.append)
    w = wc.mischen(P, FK)
    fair, wett = -np.log([0.30, 0.20 / 0.90]), -np.log([w[0], w[2] / w[:4].sum()])
    assert e["genauigkeit"]["rennen"] == 2
    assert e["genauigkeit"]["differenz"] == pytest.approx((wett - fair).mean(), abs=2e-4)
    t = e["tipps"].set_index("value aus")
    x = d[(d["no"] == 1)]["einsatz_fair"].iloc[0]
    assert t.loc["Modell-Siegchance", ["tipps", "siege", "einsatz"]].tolist() == [2, 1, 2 * x]
    assert t.loc["Modell-Siegchance", "gewinn"] == pytest.approx(x * (3.8 - 1) - x - 2 * x * 0.05)
    m = d[d["no"] == 1]
    assert t.loc["Modell-Siegchance", "endmarkt"] == pytest.approx((m["fk"] * m["p_end"] - 1).mean(), abs=1e-3)
    v = e["versprechen"].set_index("value aus")
    assert v.loc["Wett-Chance", "versprochen"] < v.loc["Modell-Siegchance", "versprochen"]

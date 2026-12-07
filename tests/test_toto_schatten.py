import json
import math

import pandas as pd
import pytest

import toto_schatten as ts

RID = "20261205R1C1"


def verlauf(quoten: dict[int, dict[int, float]], grosse_prise: dict[tuple[int, int], bool] | None = None) -> pd.DataFrame:
    """Zeilen wie in toto_JJJJMMTT.csv: quoten = {Startnummer: {Minuten: Toto-Quote}}."""
    gp = grosse_prise or {}
    z = [{"race_id": RID, "saddle_no": no, "statut": "PARTANT", "minuten_soll": m, "toto_quote": q,
          "tendenz": 0.0, "favorit": False, "grosse_prise": gp.get((no, m), False)}
         for no, qs in quoten.items() for m, q in qs.items()]
    return pd.DataFrame(z)


def rennen(*starter) -> dict:
    """Rennen der Karte; starter = (Nr, Power-Siegchance, Festkurs, Value-Faktor)."""
    return {"race_id": RID, "reunion": 1, "race_no": 1, "course": "PAU", "time": "13:50",
            "runners": [{"no": no, "power": {"sieg": p, "sieg_blind": p, "wert": vf}, "fk": {"sieg": fk}}
                        for no, p, fk, vf in starter]}


def test_merkmale_quotenverlauf_und_log_bewegungen():
    v = verlauf({1: {60: 8.0, 30: 6.0, 15: 5.0, 5: 4.0, 2: 3.8},
                 2: {60: 2.0, 30: 2.0, 15: 2.5, 5: 2.5, 2: 2.6}})
    m = ts.merkmale(v, rennen((1, 0.3, 5.0, 1.1), (2, 0.7, 2.2, 0.9))).set_index("no")
    assert list(m.index) == [1, 2]
    assert m.loc[1, "toto_5"] == 4.0
    assert m.loc[1, "bew_60_30"] == pytest.approx(math.log(6 / 8))
    assert m.loc[1, "bew_30_15"] == pytest.approx(math.log(5 / 6))
    assert m.loc[1, "bew_15_5"] == pytest.approx(math.log(4 / 5))
    assert m.loc[2, "bew_30_15"] == pytest.approx(math.log(2.5 / 2.0))
    assert m.loc[1, "toto_2"] == 3.8
    assert m.loc[1, "bew_5_2"] == pytest.approx(math.log(3.8 / 4.0))
    assert (m["race_id"] == RID).all()


def test_merkmale_fehlende_fruehe_abfrage_bewegung_null_mit_kennzeichen():
    # 60-min-Abfrage fehlt (Rennen erst spät bemerkt), 30 min fehlt bei Nr. 2 (PMU-Antwort leer)
    v = verlauf({1: {30: 6.0, 15: 5.0, 5: 4.0, 2: 3.6},
                 2: {15: 3.0, 5: 2.5, 2: 2.5},
                 3: {60: 9.0, 30: 9.0, 15: 8.0, 2: 7.0}})          # Nr. 3: 5 min fehlt
    m = ts.merkmale(v, rennen((1, 0.3, 5.0, 1.1), (2, 0.6, 2.2, 0.9), (3, 0.1, 9.0, 1.0))).set_index("no")
    assert m.loc[1, "bew_60_30"] == 0
    assert m.loc[1, "bew_30_15"] == pytest.approx(math.log(5 / 6))
    assert (m.loc[1, "fehlt_60"], m.loc[1, "fehlt_30"], m.loc[1, "fehlt_15"]) == (1, 0, 0)
    assert (m.loc[2, "bew_60_30"], m.loc[2, "bew_30_15"]) == (0, 0)
    assert m.loc[2, "bew_15_5"] == pytest.approx(math.log(2.5 / 3.0))
    assert (m.loc[2, "fehlt_60"], m.loc[2, "fehlt_30"], m.loc[2, "fehlt_15"]) == (1, 1, 0)
    assert (m.loc[3, "fehlt_5"], m.loc[3, "bew_15_5"], m.loc[3, "bew_5_2"]) == (1, 0, 0)
    assert m.loc[1, "fehlt_5"] == 0


def test_merkmale_quotenfall_kennzeichen_aus_festkurs_und_toto_2():
    # Festkurs ÷ Toto 2 min: Nr. 1 8/4 = 2,0; Nr. 2 6/4,5 ≈ 1,33; Nr. 3 genau 1,25 (nicht darüber); Nr. 4 ohne Festkurs
    v = verlauf({1: {5: 9.0, 2: 4.0}, 2: {5: 9.0, 2: 4.5}, 3: {5: 9.0, 2: 4.0}, 4: {5: 9.0, 2: 10.0}})
    m = ts.merkmale(v, rennen((1, 0.25, 8.0, 1.0), (2, 0.25, 6.0, 1.0), (3, 0.25, 5.0, 1.0),
                              (4, 0.25, None, None))).set_index("no")
    assert list(m["fall_125"]) == [1, 1, 0, 0]
    assert list(m["fall_160"]) == [1, 0, 0, 0]
    assert m.loc[1, "fk_toto_2"] == pytest.approx(math.log(2.0))
    assert m.loc[1, "fk_sieg"] == 8.0
    assert pd.isna(m.loc[4, "fk_toto_2"])


def test_merkmale_markt_und_karte_ohne_nichtstarter():
    v = verlauf({1: {5: 3.0, 2: 2.0}, 2: {5: 3.0, 2: 4.0}, 3: {5: 3.0, 2: 4.0}, 4: {5: 3.0, 2: 50.0}})
    v.loc[v["saddle_no"] == 4, "statut"] = "NON_PARTANT"           # bei PMU abgemeldet
    r = rennen((1, 0.2, 2.5, 1.2), (2, 0.2, 4.0, 1.0), (3, 0.4, 5.0, 0.8), (4, 0.2, 30.0, 1.0), (5, 0.1, 9.0, 1.0))
    r["runners"][4]["nr"] = True                                     # Nichtstarter laut Karte
    m = ts.merkmale(v, r).set_index("no")
    assert list(m.index) == [1, 2, 3]
    assert list(m["n"]) == [3, 3, 3]
    assert list(m["marktanteil"]) == pytest.approx([0.5, 0.25, 0.25])  # 1/Quote, je Rennen normiert
    assert list(m["fav_rang"]) == [1, 2, 2]
    assert list(m["p_power"]) == pytest.approx([0.25, 0.25, 0.5])       # Power-Siegchance unter den Startern
    assert list(m["vf"]) == [1.2, 1.0, 0.8]


def test_merkmale_grosse_prise_bis_2_min():
    v = verlauf({1: {30: 6.0, 15: 5.0, 5: 4.0, 2: 3.0}, 2: {30: 3.0, 15: 3.0, 5: 3.0, 2: 3.5}, 3: {5: 9.0, 2: 9.0}},
                grosse_prise={(1, 15): True, (2, 2): True})          # Nr. 2 erst bei 2 min: zählt auch
    v["grosse_prise"] = v["grosse_prise"].map({True: "True", False: "False"})   # so steht es in der CSV
    v.loc[(v["saddle_no"] == 1) & (v["minuten_soll"] == 2), "tendenz"] = -12.5
    m = ts.merkmale(v, rennen((1, 0.3, 5.0, 1.0), (2, 0.4, 3.0, 1.0), (3, 0.3, 9.0, 1.0))).set_index("no")
    assert list(m["grosse_prise"]) == [1, 1, 0]
    assert m.loc[1, "tendenz_2"] == -12.5


def test_merkmale_rennen_uhrzeit_und_bahn():
    m = ts.merkmale(verlauf({1: {2: 2.0}, 2: {2: 3.0}}), rennen((1, 0.5, 2.0, 1.0), (2, 0.5, 3.0, 1.0)))
    assert list(m["course"]) == ["PAU", "PAU"]
    assert list(m["start_min"]) == [13 * 60 + 50] * 2           # Startzeit der Karte in Minuten des Tages


# ---------------------------------------------------------------- Aufruf bei der 5-min-Abfrage (Erfassung.schritt)
from datetime import date, datetime, timedelta  # noqa: E402

import toto  # noqa: E402

TAG = date(2026, 12, 5)


def um(hhmm):
    return datetime.combine(TAG, datetime.min.time(), toto.PARIS) + timedelta(hours=int(hhmm[:2]),
                                                                            minutes=int(hhmm[3:]))


class FakePMU:
    """PMU mit festen Quoten je Abfrage-Minute; Startzeit bleibt 13:50."""
    def __init__(self, quoten: dict[int, dict[int, float]]):
        self.quoten, self.jetzt = quoten, None

    def startzeiten(self, tag):
        return {RID: "13:50"}

    def teilnehmer(self, tag, reunion, course):
        m = round((um("13:50") - self.jetzt).total_seconds() / 60)
        return {"participants": [{"numPmu": no, "nom": f"PFERD {no}", "statut": "PARTANT",
                                  "dernierRapportDirect": {"rapport": qs[m], "nombreIndicateurTendance": 0.0}}
                                 for no, qs in self.quoten.items()]}


def erfassung(tmp_path, quoten, karte):
    q = FakePMU(quoten)
    e = toto.Erfassung(tmp_path, TAG, quelle=q, log=lambda *_: None, karte=lambda: karte)
    e.rennen_setzen({RID: (1, 1, "13:50")})
    return e, q


def laufen(e, q, *zeiten):
    for t in zeiten:
        q.jetzt = um(t)
        e.schritt(um(t))


def test_schatten_nach_2_min_abfrage_mit_platzhaltern(tmp_path):
    karte = {"races": {RID: rennen((1, 0.6, 2.4, 1.1), (2, 0.4, 3.5, 0.9))}}
    e, q = erfassung(tmp_path, {1: {60: 3.0, 30: 2.6, 15: 2.2, 5: 2.0, 2: 1.9},
                                2: {60: 2.0, 30: 2.2, 15: 2.4, 5: 2.5, 2: 2.6}}, karte)
    laufen(e, q, "12:50", "13:20", "13:35", "13:45")
    assert not ts.datei(tmp_path, TAG).exists()                   # nach 5 min noch nichts
    laufen(e, q, "13:48")
    s = pd.read_csv(ts.datei(tmp_path, TAG)).set_index("no")
    assert list(s.index) == [1, 2]                                # eine Zeile je Starter
    assert (s["race_id"] == RID).all()
    assert list(s["markt_siegchance"]) == pytest.approx([0.6, 0.4])   # Platzhalter: Power-Siegchance
    assert list(s["endquote_prognose"]) == pytest.approx([1.9, 2.6])  # Platzhalter: Quote 2 min
    assert list(s["toto_value"]) == pytest.approx([0.14, 0.04])
    assert list(s["kandidat"]) == [1, 0]                              # Toto-Kandidat ab +10 %
    assert (s["modell_version"] == "platzhalter").all()
    assert s.loc[1, "bew_5_2"] == pytest.approx(math.log(1.9 / 2.0))  # Merkmale stehen mit in der Zeile


def test_schatten_ohne_2_min_abfrage_keine_zeile(tmp_path):
    karte = {"races": {RID: rennen((1, 0.6, 2.4, 1.1), (2, 0.4, 3.5, 0.9))}}
    e, q = erfassung(tmp_path, {1: {60: 3.0, 30: 2.6, 15: 2.2, 5: 2.0}, 2: {60: 2.0, 30: 2.2, 15: 2.4, 5: 2.5}}, karte)
    laufen(e, q, "12:50", "13:20", "13:35", "13:45", "13:51")    # 2-min-Fenster verpasst (Start vorbei)
    assert not (tmp_path / "toto" / "schatten" / "schatten_20261205.csv").exists()


def test_schatten_fehler_haelt_erfassung_nicht_auf(tmp_path):
    def kaputt():
        raise OSError("Karte nicht lesbar")
    log = []
    q = FakePMU({1: {5: 2.0, 2: 1.9}})
    e = toto.Erfassung(tmp_path, TAG, quelle=q, log=log.append, karte=kaputt)
    e.rennen_setzen({RID: (1, 1, "13:50")})
    laufen(e, q, "13:45", "13:48")
    df = pd.read_csv(tmp_path / "toto" / "toto_20261205.csv")
    assert list(df["minuten_soll"]) == [5, 2]                     # 2-min-Abfrage lief trotzdem
    assert any("Schattenmodus nicht gelaufen" in z for z in log)


def test_merkmale_alte_datei_grosse_prise_und_tendenz_aus_rapport_roh():
    # Toto-Datei vor PR #296 (04.12.2026): keine Spalte grosse_prise, Spalte tendenz leer; beides nur in rapport_roh
    roh = lambda gp, t: json.dumps({"typePari": "SIMPLE_GAGNANT", "grossePrise": gp, "nombreIndicateurTendance": t})
    v = pd.DataFrame([
        {"race_id": RID, "saddle_no": 1, "statut": "PARTANT", "minuten_soll": 5, "toto_quote": 4.0,
         "tendenz": None, "rapport_roh": roh(True, 1.0)},
        {"race_id": RID, "saddle_no": 1, "statut": "PARTANT", "minuten_soll": 2, "toto_quote": 3.8,
         "tendenz": None, "rapport_roh": roh(False, -2.5)},
        {"race_id": RID, "saddle_no": 2, "statut": "PARTANT", "minuten_soll": 2, "toto_quote": 2.0,
         "tendenz": None, "rapport_roh": roh(False, 3.1)},
    ])
    m = ts.merkmale(v, rennen((1, 0.3, 5.0, 1.0), (2, 0.7, 2.2, 1.0))).set_index("no")
    assert (m.loc[1, "grosse_prise"], m.loc[2, "grosse_prise"]) == (1, 0)
    assert m.loc[1, "tendenz_2"] == pytest.approx(-2.5)
    assert m.loc[2, "tendenz_2"] == pytest.approx(3.1)


def test_merkmale_spalte_geht_vor_rapport_roh():
    v = verlauf({1: {2: 3.8}, 2: {2: 2.0}}, grosse_prise={(1, 2): True})
    v["rapport_roh"] = json.dumps({"grossePrise": False, "nombreIndicateurTendance": 9.9})
    m = ts.merkmale(v, rennen((1, 0.3, 5.0, 1.0), (2, 0.7, 2.2, 1.0))).set_index("no")
    assert (m.loc[1, "grosse_prise"], m.loc[2, "grosse_prise"]) == (1, 0)
    assert m.loc[1, "tendenz_2"] == 0.0


def test_merkmale_power_rueckfall_je_starter():
    # Nr. 2: sieg_blind auf 0 gerundet -> nur dieser Starter nimmt sieg; Nr. 3: beides fehlt -> keine Power-Siegchance
    r = rennen((1, 0.6, 2.0, 1.0), (2, 0.3, 4.0, 1.0), (3, 0.1, 9.0, 1.0))
    r["runners"][0]["power"]["sieg"] = 0.5                          # Modell-Siegchance weicht ab, bleibt ungenutzt
    r["runners"][1]["power"]["sieg_blind"] = 0.0
    r["runners"][2]["power"] = {"wert": 1.0}
    m = ts.merkmale(verlauf({1: {2: 2.0}, 2: {2: 4.0}, 3: {2: 9.0}}), r).set_index("no")
    assert list(m["p_quelle"]) == ["blind", "sieg", "fehlt"]
    assert m.loc[1, "p_power"] == pytest.approx(0.6 / 0.9)          # sieg_blind von Nr. 1, nicht sieg
    assert m.loc[2, "p_power"] == pytest.approx(0.3 / 0.9)
    assert pd.isna(m.loc[3, "p_power"])
    b = ts.bewerten(m.reset_index())
    assert b.loc[b["no"] == 3, "kandidat"].item() == 0

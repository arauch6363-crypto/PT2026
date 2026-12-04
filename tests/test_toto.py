from datetime import date, datetime, timedelta

import toto

PARIS = toto.PARIS
TAG = date(2026, 12, 3)


def um(hhmm):
    return datetime.combine(TAG, datetime.min.time(), PARIS) + timedelta(hours=int(hhmm[:2]), minutes=int(hhmm[3:]))


def test_zeitplan_60_min_abfrage_faellig():
    p = toto.zeitplan({"R1C1": um("14:00")}, um("13:00"), set())
    assert p.faellig == [("R1C1", 60)]
    assert p.verpasst == []
    assert p.naechste == um("13:30")


def test_zeitplan_verpasste_abfrage_entfaellt():
    # Schleife bemerkt das Rennen erst 13:20: die 60-min-Abfrage wird nicht nachgeholt, 30 min kommt um 13:30
    p = toto.zeitplan({"R1C1": um("14:00")}, um("13:20"), set())
    assert p.faellig == []
    assert p.verpasst == [("R1C1", 60)]
    assert p.naechste == um("13:30")


def test_zeitplan_erledigte_und_mehrere_rennen():
    starts = {"R1C1": um("14:00"), "R1C2": um("14:30")}
    erledigt = {("R1C1", 60), ("R1C1", 30), ("R1C1", 15)}
    p = toto.zeitplan(starts, um("13:55"), erledigt)
    assert p.faellig == [("R1C1", 5)]
    assert p.verpasst == [("R1C2", 60)]               # 13:30 ist vorbei
    assert p.naechste == um("13:58")                 # 2-min-Abfrage von R1C1 vor 30 min von R1C2 (14:00)


def _teilnehmer(*quoten):
    return {"participants": [
        {"numPmu": i + 1, "nom": f"PFERD {i + 1}", "statut": "PARTANT",
         "dernierRapportDirect": {"typePari": "E_SIMPLE_GAGNANT", "rapport": q, "indicateurTendance": "-",
                                  "nombreIndicateurTendance": 0.4, "favoris": i == 0, "dateRapport": 1}}
        for i, q in enumerate(quoten)]}


class FakePMU:
    def __init__(self, antwort):
        self.antwort, self.aufrufe = antwort, []

    def teilnehmer(self, tag, reunion, course):
        self.aufrufe.append((reunion, course))
        return self.antwort


def test_abfrage_haengt_zeilen_an(tmp_path):
    import pandas as pd
    q = FakePMU(_teilnehmer(2.5, 7.0))
    for jetzt, m, antwort in ((um("13:00"), 60, _teilnehmer(2.5, 7.0)), (um("13:31"), 30, _teilnehmer(2.2, 8.5))):
        q.antwort = antwort
        assert toto.abfrage(tmp_path, TAG, "20261203R1C1", 1, 1, m, um("14:00"), jetzt, q) == 2
    df = pd.read_csv(tmp_path / "toto" / "toto_20261203.csv")
    assert q.aufrufe == [(1, 1), (1, 1)]
    assert list(df["race_id"]) == ["20261203R1C1"] * 4
    assert list(df["saddle_no"]) == [1, 2, 1, 2]
    assert list(df["minuten_soll"]) == [60, 60, 30, 30]
    assert list(df["minuten_vor_start"]) == [60.0, 60.0, 29.0, 29.0]
    assert list(df["toto_quote"]) == [2.5, 7.0, 2.2, 8.5]
    assert list(df["tendenz"]) == ["-"] * 4
    assert list(df["favorit"]) == [True, False, True, False]
    assert list(df["start"]) == ["14:00"] * 4
    assert '"nombreIndicateurTendance": 0.4' in df["rapport_roh"][0]


def test_abfrage_ohne_antwort_schreibt_nichts(tmp_path):
    assert toto.abfrage(tmp_path, TAG, "20261203R1C1", 1, 1, 60, um("14:00"), um("13:00"), FakePMU(None)) == 0
    assert not (tmp_path / "toto" / "toto_20261203.csv").exists()

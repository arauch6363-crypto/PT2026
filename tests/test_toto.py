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


def _teilnehmer(*quoten, stand="13:00"):
    """Wie die echte PMU-Antwort (participants, Dezember 2026): Tendenz nur als Zahl, dazu grossePrise und die
    Referenzquote."""
    ms = int(um(stand).timestamp() * 1000)
    return {"participants": [
        {"numPmu": i + 1, "nom": f"PFERD {i + 1}", "statut": "PARTANT",
         "dernierRapportDirect": {"typePari": "SIMPLE_GAGNANT", "rapport": q, "typeRapport": "DIRECT",
                                  "nombreIndicateurTendance": -51.04 if i == 0 else 3.0, "dateRapport": ms,
                                  "favoris": i == 0, "numPmu1": i + 1, "grossePrise": i == 0},
         "dernierRapportReference": {"typePari": "SIMPLE_GAGNANT", "rapport": q + 1, "typeRapport": "REFERENCE",
                                     "dateRapport": ms}}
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
    for jetzt, m, antwort in ((um("13:00"), 60, _teilnehmer(2.5, 7.0, stand="12:52")),
                              (um("13:31"), 30, _teilnehmer(2.2, 8.5, stand="13:30"))):
        q.antwort = antwort
        assert toto.abfrage(tmp_path, TAG, "20261203R1C1", 1, 1, m, um("14:00"), jetzt, q) == 2
    df = pd.read_csv(tmp_path / "toto" / "toto_20261203.csv")
    assert q.aufrufe == [(1, 1), (1, 1)]
    assert list(df["race_id"]) == ["20261203R1C1"] * 4
    assert list(df["saddle_no"]) == [1, 2, 1, 2]
    assert list(df["minuten_soll"]) == [60, 60, 30, 30]
    assert list(df["minuten_vor_start"]) == [60.0, 60.0, 29.0, 29.0]
    assert list(df["toto_quote"]) == [2.5, 7.0, 2.2, 8.5]
    assert list(df["tendenz"]) == [-51.04, 3.0, -51.04, 3.0]          # nombreIndicateurTendance
    assert list(df["grosse_prise"]) == [True, False, True, False]
    assert list(df["quote_stand"]) == ["2026-12-03T12:52:00+01:00"] * 2 + ["2026-12-03T13:30:00+01:00"] * 2
    assert list(df["referenz_quote"]) == [3.5, 8.0, 3.2, 9.5]
    assert '"typeRapport": "REFERENCE"' in df["referenz_roh"][0]
    assert list(df["favorit"]) == [True, False, True, False]
    assert list(df["start"]) == ["14:00"] * 4
    assert '"nombreIndicateurTendance": -51.04' in df["rapport_roh"][0]


def test_abfrage_ohne_antwort_schreibt_nichts(tmp_path):
    assert toto.abfrage(tmp_path, TAG, "20261203R1C1", 1, 1, 60, um("14:00"), um("13:00"), FakePMU(None)) == 0
    assert not (tmp_path / "toto" / "toto_20261203.csv").exists()


def test_abfrage_haengt_an_datei_mit_altem_kopf_an(tmp_path):
    import pandas as pd
    d = tmp_path / "toto" / "toto_20261203.csv"
    d.parent.mkdir(parents=True)
    alt = ["race_id", "saddle_no", "horse", "statut", "abfrage_zeit", "minuten_soll", "minuten_vor_start", "start",
           "toto_quote", "tendenz", "favorit", "rapport_roh"]
    d.write_text(",".join(alt) + "\n20261203R1C1,1,PFERD 1,PARTANT,2026-12-03T13:00:00+01:00,60,60.0,14:00,2.5,,True,\n",
                 encoding="utf-8")
    toto.abfrage(tmp_path, TAG, "20261203R1C1", 1, 1, 30, um("14:00"), um("13:30"), FakePMU(_teilnehmer(2.2, 8.5)))
    df = pd.read_csv(d)
    assert list(df.columns) == alt                                 # Kopf des Tages bleibt, Datei lesbar
    assert list(df["toto_quote"]) == [2.5, 2.2, 8.5]
    assert list(df["tendenz"].iloc[1:]) == [-51.04, 3.0]
    assert toto.erledigt_lesen(tmp_path, TAG) == {("20261203R1C1", 60), ("20261203R1C1", 30)}

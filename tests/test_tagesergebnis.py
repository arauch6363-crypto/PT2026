"""tagesergebnis.py: Ergebnis eines Renntags je Rennen aus den PMU-Parquets (pmu_runners, pmu_races, pmu_dividends)."""
import math
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tagesergebnis as te  # noqa: E402

LAEUFER = [
    {"race_id": "R1C1", "saddle_no": 3, "horse": "C", "finish_pos": 1, "odds_final": 4.2, "status": "PARTANT"},
    {"race_id": "R1C1", "saddle_no": 5, "horse": "E", "finish_pos": 1, "odds_final": 7.0, "status": "PARTANT"},
    {"race_id": "R1C1", "saddle_no": 1, "horse": "A", "finish_pos": 3, "odds_final": 1.0, "status": "PARTANT"},
    {"race_id": "R1C1", "saddle_no": 2, "horse": "B", "finish_pos": None, "odds_final": None, "status": "NON_PARTANT"},
    {"race_id": "R1C2", "saddle_no": 4, "horse": "D", "finish_pos": None, "odds_final": 3.0, "status": "PARTANT",
     "incident": "NON_PARTANT"},
    {"race_id": "R1C2", "saddle_no": 6, "horse": "F", "finish_pos": float("nan"), "odds_final": 2.5,
     "status": "PARTANT"},
]
RENNEN = [{"race_id": "R1C1", "finish_order": "3 - 1"}, {"race_id": "R1C2", "finish_order": None}]
DIVIDENDEN = [{"race_id": "R1C1", "bet_type": "SIMPLE_GAGNANT", "combination": "3", "dividend_eur_per_1eur": 2.1},
              {"race_id": "R1C1", "bet_type": "SIMPLE_GAGNANT", "combination": "5", "dividend_eur_per_1eur": 3.4},
              {"race_id": "R1C1", "bet_type": "SIMPLE_PLACE", "combination": "1", "dividend_eur_per_1eur": 1.2},
              {"race_id": "R1C1", "bet_type": "SIMPLE_GAGNANT", "combination": "3", "dividend_eur_per_1eur": 9.9,
               "audience": "INTERNATIONAL"}]                                     # anderer Pool: zählt nicht


def test_sieger_totes_rennen_nichtstarter_endquote():
    e = te.aus_zeilen(LAEUFER, RENNEN, DIVIDENDEN)
    r = e["R1C1"]
    assert r.sieger == [3, 5] and r.sieger_n == 2
    assert r.einlauf == [3, 1] and r.abgerechnet
    assert r.starter[2].nichtstarter and not r.starter[1].nichtstarter
    assert r.starter[3].endquote == 4.2 and r.starter[1].endquote is None       # Endquote nur > 1
    assert r.starter[3].pos == 1 and r.starter[2].pos is None
    assert r.dividende == {3: 2.1, 5: 3.4}
    r2 = e["R1C2"]
    assert r2.einlauf is None and not r2.abgerechnet and r2.sieger == []
    assert r2.starter[4].nichtstarter                                            # incident zählt auch
    assert r2.starter[6].pos is None


def test_platz_im_einlauf_und_totes_rennen():
    r = te.aus_zeilen(LAEUFER, RENNEN)["R1C1"]
    assert r.platz(3) == 1 and r.platz(1) == 2
    assert r.platz(5) == 1                     # totes Rennen: steht nicht im Einlauf, zählt aber als Sieger
    assert r.platz(9) is None


def test_bezahlte_plaetze():
    assert [te.bezahlte_plaetze(n) for n in (5, 7, 8, 16)] == [2, 2, 3, 3]


def _schreiben(p: Path, zeilen):
    pq.write_table(pa.Table.from_pylist(zeilen), p)


def test_lesen_aus_dateien_und_tag(tmp_path):
    for ordner, zeilen in (("pmu_runners", LAEUFER), ("pmu_races", RENNEN), ("pmu_dividends", DIVIDENDEN)):
        (tmp_path / "parquet" / ordner).mkdir(parents=True)
        _schreiben(tmp_path / "parquet" / ordner / "20261201.parquet", zeilen)
    e = te.lesen(tmp_path, "2026-12-01")
    assert e["R1C1"].sieger == [3, 5] and e["R1C1"].einlauf == [3, 1] and e["R1C1"].dividende[5] == 3.4
    nur = te.lesen_dateien(tmp_path / "parquet" / "pmu_runners" / "20261201.parquet")
    assert nur["R1C1"].einlauf is None and nur["R1C1"].sieger == [3, 5]
    assert te.lesen(tmp_path, "20261202") == {}


def test_alte_dateien_ohne_spalten(tmp_path):
    _schreiben(tmp_path / "r.parquet", [{"race_id": "X", "saddle_no": 1, "odds_final": 2.0}])
    e = te.lesen_dateien(tmp_path / "r.parquet")
    assert e["X"].sieger == [] and e["X"].starter[1].endquote == 2.0 and not e["X"].starter[1].nichtstarter
    assert not math.isnan(e["X"].starter[1].endquote)

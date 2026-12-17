"""Tests für lernschleife/pool.py: Aufteilung, Leck-Wächter und Ernte eines Tages."""
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lernschleife import pool  # noqa: E402

TAG = "20261215"


def _rennen(rid, status="PROGRAMMEE", result=None, form_datum="2026-11-30"):
    def r(no, fk):
        return {"no": no, "horse": f"H{no}", "fk": {"sieg": fk},
                "form_lines": [{"date": form_datum, "pos": 3}], "laeufe_daten": [form_datum]}
    return {"race_id": rid, "reunion": 1, "race_no": int(rid[-1]), "time": "15:00", "course": "PAU",
            "status": status, "result": result, "runners": [r(1, 2.0), r(2, 4.0), r(3, 8.0)]}


def _karte():
    return {"date": "2026-12-15", "generated": "2026-12-15 10:00", "races": {
        f"{TAG}R1C1": _rennen(f"{TAG}R1C1"),
        f"{TAG}R1C2": _rennen(f"{TAG}R1C2", status="ARRIVEE_DEFINITIVE", result="2 - 1 - 3"),
        f"{TAG}R1C3": _rennen(f"{TAG}R1C3", form_datum="2026-12-15"),
        f"{TAG}R1C4": _rennen(f"{TAG}R1C4"),          # ohne Durchgang
    }}


def _durchgang():
    def k(no, urteil):
        return {"no": no, "horse": f"H{no}", "urteil": urteil, "fk": 4.0, "spanne": [3.0, 3.5], "p_modell": 0.3,
                "value": 0.2, "pro": ["x"], "gegen": [], "fragen": [], "ausschlag": "Ermessen"}
    return {"datum": "2026-12-15", "stand": "2026-12-15T11:00+0100", "skill": "rennkarten-durchgang-neu",
            "rennen": [{"race_id": f"{TAG}R1C{c}", "status": "bearbeitet", "kandidaten": [k(2, "wette"), k(3, "nein")]}
                       for c in (1, 2, 3)]}


def _runners(pfad):
    zeilen = []
    for c in (1, 2, 3, 4):
        for no, pos, q in ((1, 2, 2.5), (2, 1, 3.0), (3, 3, 9.0)):
            zeilen.append({"race_id": f"{TAG}R1C{c}", "saddle_no": no, "horse": f"H{no}", "finish_pos": pos,
                           "odds_final": q, "status": "PARTANT", "incident": None})
    pq.write_table(pa.Table.from_pylist(zeilen), pfad)


def _ordner(tmp_path):
    d = tmp_path / "drive"
    d.mkdir()
    with gzip.open(d / f"racecard_{TAG}_daten.json.gz", "wt", encoding="utf-8") as f:
        json.dump(_karte(), f)
    (d / f"durchgang_{TAG}_1100.json").write_text(json.dumps(_durchgang()), encoding="utf-8")
    _runners(d / f"{TAG}.parquet")
    return d


def test_teil_ist_fest_und_verteilt():
    assert pool.teil("20261215R1C1") == pool.teil("20261215R1C1")
    n = Counter(pool.teil(f"2026{m:02d}{t:02d}R{r}C{c}") for m in (11, 12) for t in range(1, 29)
                for r in range(1, 4) for c in range(1, 9))
    gesamt = sum(n.values())
    assert set(n) == {"ideen", "pruef", "tresor"}
    assert 0.45 < n["ideen"] / gesamt < 0.55 and 0.30 < n["pruef"] / gesamt < 0.40 and 0.11 < n["tresor"] / gesamt < 0.19


def test_leck_waechter():
    assert pool.leck(_rennen("R1C1"), TAG) == []
    gruende = pool.leck(_rennen("R1C1", status="ARRIVEE_DEFINITIVE", result="2 - 1"), TAG)
    assert any("Status" in g for g in gruende) and any("Einlauf" in g for g in gruende)
    assert any("Formzeile" in g for g in pool.leck(_rennen("R1C1", form_datum="2026-12-15"), TAG))


def test_ernte_eines_tages(tmp_path):
    d, p = _ordner(tmp_path), tmp_path / "pool"
    erg = pool.ordner_ernten(d, p, log=lambda *a: None)
    assert erg[0]["status"] == "geerntet" and erg[0]["rennen"] == 1
    tag = pool.laden(p)[0]
    assert list(tag["rennen"]) == [f"{TAG}R1C1"]
    assert set(tag["uebersprungen"]) == {f"{TAG}R1C2", f"{TAG}R1C3"}
    e = tag["rennen"][f"{TAG}R1C1"]
    assert e["teil"] == pool.teil(f"{TAG}R1C1")
    assert [k["urteil"] for k in e["live"]] == ["wette", "nein"]
    assert e["markt"]["2"] == {"fk": 4.0, "endquote": 3.0, "pos": 1, "ns": False}
    assert e["sieger"] == [2]
    # Kartenausschnitt: nur das Rennen, ohne Urteile
    with gzip.open(pool.karte_pfad(p, f"{TAG}R1C1"), "rt", encoding="utf-8") as f:
        a = json.load(f)
    assert [r["race_id"] for r in a["races"]] == [f"{TAG}R1C1"] and "urteil" not in json.dumps(a)
    # zweiter Lauf: vorhanden, nicht neu geschrieben
    assert pool.ordner_ernten(d, p, log=lambda *a: None)[0]["status"] == "vorhanden"


def test_ohne_einlauf_wird_nichts_geschrieben(tmp_path):
    d, p = _ordner(tmp_path), tmp_path / "pool"
    (d / f"{TAG}.parquet").unlink()
    assert pool.ordner_ernten(d, p, log=lambda *a: None)[0]["status"] == "kein Einlauf"
    assert not pool.tag_pfad(p, TAG).exists()


def test_ernte_unter_base(tmp_path):
    base = tmp_path / "base"
    (base / "racecards").mkdir(parents=True)
    (base / "parquet" / "pmu_runners").mkdir(parents=True)
    d = _ordner(tmp_path)
    for f in d.iterdir():
        ziel = base / "parquet" / "pmu_runners" if f.suffix == ".parquet" else base / "racecards"
        (ziel / f.name).write_bytes(f.read_bytes())
    from datetime import date
    erg = pool.nachholen(base, date(2026, 12, 16), tage=2, log=lambda *a: None)
    assert [z["status"] for z in erg] == ["kein Durchgang", "geerntet"]
    assert pool.tag_pfad(base / pool.POOL, TAG).exists()

"""karte.py: Kartendaten finden und lesen an einer Stelle (Benennung, gz, Altformat HTML, kaputte Dateien)."""
import gzip
import json
import sys
import warnings
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import karte  # noqa: E402

D1 = {"date": "2026-12-01", "races": {"R1C1": {"race_id": "R1C1", "runners": []}}}


def _gz(p: Path, d: dict):
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump(d, f)


def test_laden_alle_formate(tmp_path):
    _gz(tmp_path / "racecard_20261201_daten.json.gz", D1)
    (tmp_path / "racecard_20261201_daten.json").write_text(json.dumps(D1), encoding="utf-8")
    (tmp_path / "racecard_20261201.html").write_text("<script>\nconst DATA = " + json.dumps(D1) + ";\n</script>",
                                                     encoding="utf-8")
    for name in ("racecard_20261201_daten.json.gz", "racecard_20261201_daten.json", "racecard_20261201.html"):
        assert karte.laden(tmp_path / name) == D1
    (tmp_path / "leer.html").write_text("<p>nichts</p>", encoding="utf-8")
    with pytest.raises(ValueError):
        karte.laden(tmp_path / "leer.html")


def test_rennen_dict_oder_liste():
    assert karte.rennen(D1) == [D1["races"]["R1C1"]]
    assert karte.rennen({"races": [{"race_id": "x"}]}) == [{"race_id": "x"}]
    assert karte.rennen({}) == []


def test_datum_aus_dateiname():
    assert karte.datum(Path("racecard_20261201_daten.json.gz")) == "20261201"
    assert karte.datum(Path("racecard_20261201.html")) == "20261201"
    assert karte.datum(Path("racecard_20261201_claude.json")) is None
    assert karte.datum(Path("value_dashboard.html")) is None


def test_quellen_beste_zuerst_und_zeitraum(tmp_path):
    (tmp_path / "racecard_20261201.html").write_text("x", encoding="utf-8")
    (tmp_path / "racecard_20261201_daten.json").write_text("{}", encoding="utf-8")
    _gz(tmp_path / "racecard_20261201_daten.json.gz", D1)
    sub = tmp_path / "alt"
    sub.mkdir()
    _gz(sub / "racecard_20261120_daten.json.gz", D1)
    (tmp_path / "racecard_20261201_claude.json").write_text("{}", encoding="utf-8")
    q = karte.quellen(tmp_path)
    assert list(q) == ["20261201"]
    assert [p.name for p in q["20261201"]] == ["racecard_20261201_daten.json.gz", "racecard_20261201_daten.json",
                                              "racecard_20261201.html"]
    assert karte.tage(tmp_path, rekursiv=True) == ["20261120", "20261201"]
    _gz(sub / "racecard_20261201_daten.json.gz", D1)                  # gleiche Art in zwei Ordnern: der
    q = karte.quellen(tmp_path, rekursiv=True)["20261201"]            # lexikografisch letzte Pfad zuerst
    assert q[:2] == [tmp_path / "racecard_20261201_daten.json.gz", sub / "racecard_20261201_daten.json.gz"]
    assert karte.tage(tmp_path, ab="2026-11-25", rekursiv=True) == ["20261201"]
    assert karte.tage(tmp_path, bis="20261130", rekursiv=True) == ["20261120"]


def test_lesen_ueberspringt_kaputte_gz(tmp_path):
    (tmp_path / "racecard_20261201_daten.json.gz").write_bytes(b"\x1f\x8bkaputt")
    (tmp_path / "racecard_20261201_daten.json").write_text(json.dumps(D1), encoding="utf-8")
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        assert karte.lesen(tmp_path, "20261201") == D1
    assert any("nicht lesbar" in str(x.message) for x in w)
    assert karte.vorhanden(tmp_path, "2026-12-01") and not karte.vorhanden(tmp_path, "20261202")
    (tmp_path / "racecard_20261203.html").write_text("x", encoding="utf-8")
    assert karte.vorhanden(tmp_path, "20261203") and not karte.vorhanden(tmp_path, "20261203", nur_daten=True)
    with pytest.raises(FileNotFoundError):
        karte.lesen(tmp_path, "20261202")


def test_lesen_nur_kaputt_gibt_letzten_fehler(tmp_path):
    (tmp_path / "racecard_20261201_daten.json.gz").write_bytes(b"\x1f\x8bkaputt")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pytest.raises((OSError, EOFError, ValueError)):
            karte.lesen(tmp_path, "20261201")

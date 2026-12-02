"""Kartendaten nur komprimiert, nur bei Änderung schreiben; ältere Karten-HTML aufräumen (racecard.py)."""
import json
from datetime import date

import racecard as rc


def test_daten_nur_gz_und_nur_bei_aenderung(tmp_path):
    sp = rc.daten_pfad(tmp_path / "racecard_20261201.html")
    d = {"date": "2026-12-01", "races": {"R1": {"runners": [{"no": 1}]}}}
    assert rc.daten_schreiben(sp, d) is True
    assert rc.daten_gz(sp).exists() and not sp.exists()                 # keine unkomprimierte Kopie mehr
    assert rc.daten_lesen(sp) == d and rc.daten_vorhanden(sp)
    t0 = rc.daten_gz(sp).stat().st_mtime_ns
    assert rc.daten_schreiben(sp, d) is False                            # unverändert: nicht neu geschrieben
    assert rc.daten_gz(sp).stat().st_mtime_ns == t0
    d["races"]["R1"]["runners"][0]["fk"] = {"sieg": 5.0}
    assert rc.daten_schreiben(sp, d) is True and rc.daten_lesen(sp)["races"]["R1"]["runners"][0]["fk"]["sieg"] == 5.0


def test_aeltere_unkomprimierte_daten_werden_gelesen(tmp_path):
    sp = tmp_path / "racecard_20261101_daten.json"
    sp.write_text(json.dumps({"date": "2026-11-01"}), encoding="utf-8")
    assert rc.daten_vorhanden(sp) and rc.daten_lesen(sp)["date"] == "2026-11-01"


def test_karten_aufraeumen(tmp_path):
    for tag in ("20261120", "20261125", "20261130"):
        (tmp_path / f"racecard_{tag}.html").write_text("x", encoding="utf-8")
        rc.daten_schreiben(rc.daten_pfad(tmp_path / f"racecard_{tag}.html"), {"date": tag})
    (tmp_path / "racecard_20261119.html").write_text("ohne Daten", encoding="utf-8")   # ohne Kartendaten: bleibt
    weg = rc.karten_aufraeumen(tmp_path, date(2026, 12, 1), tage=7)
    assert weg == ["racecard_20261120.html"]
    assert (tmp_path / "racecard_20261119.html").exists() and (tmp_path / "racecard_20261125.html").exists()
    assert rc.daten_vorhanden(rc.daten_pfad(tmp_path / "racecard_20261120.html"))   # Daten bleiben


def _beschaedigen(gz):
    b = bytearray(gz.read_bytes())
    b[-6] ^= 0xFF                                                        # CRC im gzip-Trailer verfälschen
    gz.write_bytes(bytes(b))


def test_beschaedigte_gz_wird_neu_geschrieben_ohne_tmp_rest(tmp_path):
    sp = rc.daten_pfad(tmp_path / "racecard_20261201.html")
    d = {"date": "2026-12-01", "races": {}}
    rc.daten_schreiben(sp, d)
    _beschaedigen(rc.daten_gz(sp))
    assert rc.daten_schreiben(sp, d) is True and rc.daten_lesen(sp) == d
    assert [p.name for p in tmp_path.iterdir()] == ["racecard_20261201_daten.json.gz"]


def test_dashboard_ueberspringt_beschaedigte_karte(tmp_path):
    import warnings
    import value_bets as vb
    for tag in ("20261130", "20261201"):
        rc.daten_schreiben(rc.daten_pfad(tmp_path / f"racecard_{tag}.html"), {"date": tag, "races": []})
    _beschaedigen(rc.daten_gz(rc.daten_pfad(tmp_path / "racecard_20261201.html")))
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        vb.load_folder(tmp_path, ab=None)                                # darf nicht abbrechen (BadGzipFile)
    texte = [str(x.message) for x in w]
    assert any("20261201: Karte racecard_20261201_daten.json.gz nicht lesbar" in t for t in texte)
    assert any("20261201: keine lesbare Karte" in t for t in texte)


def test_kombi_ueberspringt_beschaedigte_karte(tmp_path):
    import warnings
    import kombi as kb
    karten = tmp_path / "racecards"
    renner = [{"no": i, "horse": f"P{i}", "power": {"sieg": 0.25, "wert": 1.1}} for i in range(1, 5)]
    for tag in ("20261130", "20261201"):
        rc.daten_schreiben(rc.daten_pfad(karten / f"racecard_{tag}.html"),
                           {"date": tag, "races": {"R1": {"race_id": f"{tag}R1", "runners": renner}}})
    _beschaedigen(rc.daten_gz(rc.daten_pfad(karten / "racecard_20261201.html")))
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        d = kb.daten_laden(tmp_path, ab=None)                            # darf nicht abbrechen (BadGzipFile)
    assert set(d["feld"]["date"]) == {"20261130"}
    assert any("20261201: Karte racecard_20261201_daten.json.gz nicht lesbar" in str(x.message) for x in w)

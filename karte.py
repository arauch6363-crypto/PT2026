"""Kartenspeicher: gespeicherte Karten finden und lesen an einer Stelle.

Eine Karte liegt je Tag als ``racecard_JJJJMMTT_daten.json.gz`` (seit 12/2026 das einzige geschriebene Format,
racecard.daten_schreiben), bei älteren Tagen als ``…_daten.json`` oder nur als HTML-Karte ``racecard_JJJJMMTT.html``
mit der Zeile ``const DATA = …``. Dieses Modul verbirgt Benennung, Kompression, das Altformat, beschädigte Dateien
und die Form von ``races`` (dict nach race_id oder Liste). Geschrieben wird weiter von racecard.py.

    karte.tage(ordner)            → ["20261201", …]   Tage mit Karte (ab/bis wählbar)
    karte.lesen(ordner, tag)      → dict              beste lesbare Quelle des Tages
    karte.laden(pfad)             → dict              eine bestimmte Datei
    karte.rennen(daten)           → [rennen, …]

Nur Standardbibliothek (durchgang.py, der Wett-Agent und Skripte ohne pandas laden es).
"""
from __future__ import annotations

import gzip
import json
import re
import warnings
import zlib
from pathlib import Path

NAME = re.compile(r"racecard_(\d{8})(_daten\.json\.gz|_daten\.json|\.html)")
RANG = {"_daten.json.gz": 0, "_daten.json": 1, ".html": 2}      # bessere Quelle zuerst
LESEFEHLER = (OSError, EOFError, ValueError, zlib.error)       # z. B. beschädigte .gz (BadGzipFile, CRC)


def datum(pfad: str | Path) -> str | None:
    """Tag (JJJJMMTT) aus dem Namen einer Kartendatei, sonst None."""
    m = NAME.fullmatch(Path(pfad).name)
    return m.group(1) if m else None


def _tag(t) -> str:
    return str(t).replace("-", "")[:8]


def laden(pfad: str | Path) -> dict:
    """Kartendaten aus einer Datei: .json.gz, .json oder HTML-Karte (``const DATA = …``)."""
    pfad = Path(pfad)
    if pfad.name.endswith(".gz"):
        with gzip.open(pfad, "rt", encoding="utf-8") as f:
            return json.load(f)
    text = pfad.read_text(encoding="utf-8")
    if pfad.suffix.lower() != ".html":
        return json.loads(text)
    i = text.find("const DATA =")
    if i < 0:
        raise ValueError(f"{pfad.name}: keine Kartendaten (weder JSON noch 'const DATA =')")
    j = i + len("const DATA =")
    while text[j:j + 1].isspace():                         # raw_decode überspringt keine Leerzeichen
        j += 1
    daten, _ = json.JSONDecoder().raw_decode(text, j)
    return daten


def rennen(daten: dict) -> list[dict]:
    """Die Rennen der Karte als Liste (races ist ein dict nach race_id oder schon eine Liste)."""
    rs = daten.get("races") or []
    return list(rs.values()) if isinstance(rs, dict) else list(rs)


def quellen(ordner: str | Path, rekursiv: bool = False) -> dict[str, list[Path]]:
    """Je Tag alle Kartendateien im Ordner, beste zuerst (.json.gz, .json, .html); Tage aufsteigend."""
    out: dict[str, list[Path]] = {}
    ordner = Path(ordner)
    if not ordner.is_dir():
        return out
    for p in (ordner.rglob("racecard_*") if rekursiv else ordner.glob("racecard_*")):
        m = NAME.fullmatch(p.name)
        if m:
            out.setdefault(m.group(1), []).append(p)
    # gleiche Art in mehreren Unterordnern: der lexikografisch letzte Pfad zuerst (wie bisher im Dashboard)
    return {t: sorted(sorted(ps, key=str, reverse=True), key=lambda p: RANG[NAME.fullmatch(p.name).group(2)])
            for t, ps in sorted(out.items())}


def tage(ordner: str | Path, ab=None, bis=None, rekursiv: bool = False) -> list[str]:
    """Tage (JJJJMMTT, aufsteigend) mit Karte im Ordner; ab/bis als JJJJMMTT oder JJJJ-MM-TT."""
    return [t for t in quellen(ordner, rekursiv)
            if (ab is None or t >= _tag(ab)) and (bis is None or t <= _tag(bis))]


def vorhanden(ordner: str | Path, tag, nur_daten: bool = False) -> bool:
    """Gibt es eine Karte des Tages? nur_daten: nur Kartendaten (.json.gz/.json) zählen, keine HTML-Karte."""
    q = quellen(ordner).get(_tag(tag)) or []
    return any(not nur_daten or not p.name.endswith(".html") for p in q)


def lesen(ordner: str | Path, tag, rekursiv: bool = False) -> dict:
    """Karte eines Tages aus der besten lesbaren Quelle; beschädigte Dateien werden mit Warnung übersprungen.
    Keine Karte: FileNotFoundError; keine lesbare: der Fehler der letzten Quelle."""
    return lesen_aus(quellen(ordner, rekursiv).get(_tag(tag)) or [], _tag(tag))


def lesen_aus(dateien: list[Path], tag: str = "") -> dict:
    """Erste lesbare der Dateien (beste zuerst, wie quellen sie liefert)."""
    if not dateien:
        raise FileNotFoundError(f"keine Karte für {tag}")
    fehler: Exception | None = None
    for p in dateien:
        try:
            return laden(p)
        except LESEFEHLER as e:
            warnings.warn(f"{tag}: Karte {p.name} nicht lesbar ({type(e).__name__}: {e})", stacklevel=3)
            fehler = e
    raise fehler

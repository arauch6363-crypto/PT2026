"""Tagesergebnis: was in den Rennen eines Tages passiert ist, an einer Stelle.

Liest die PMU-Parquets eines Tages (``parquet/pmu_runners``, ``pmu_races``, ``pmu_dividends`` je ``JJJJMMTT.parquet``)
und liefert je Rennen:

- ``einlauf``: Startnummern in Zielreihenfolge aus ``pmu_races.finish_order`` (None = noch kein Einlauf; dann gilt
  das Rennen als nicht abgerechnet). Bei einem toten Rennen nennt der Einlauf je Platz nur das erste Pferd.
- ``sieger``: alle Startnummern mit ``pmu_runners.finish_pos`` = 1 (totes Rennen: mehrere).
- je Starter ``pos`` (finish_pos), ``endquote`` (Toto-Quote beim Start, ``odds_final``, nur > 1) und
  ``nichtstarter`` (status oder incident NON_PARTANT: nach dem Bau der Karte zurückgezogen, Wette erstattet).
- ``dividende``: Sieg-Dividende im Toto (SIMPLE_GAGNANT, nationaler Pool, ohne Rückzahlung; € je 1 €) je Sieger.

Dazu die Platz-Regel: bis 7 Starter werden zwei Plätze bezahlt, ab 8 drei (``bezahlte_plaetze``).

Braucht nur pyarrow (kein pandas), damit es auch die schlanken Skripte (ergebnis_analyse.py) laden können.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

PLATZ_GRENZE = 7          # bis so viele Starter: Platz = 1.–2., sonst 1.–3.


def bezahlte_plaetze(starter: int) -> int:
    return 2 if starter <= PLATZ_GRENZE else 3


@dataclass
class Starter:
    no: int
    horse: str | None = None
    pos: int | None = None
    endquote: float | None = None
    nichtstarter: bool = False


@dataclass
class Rennen:
    race_id: str
    starter: dict[int, Starter] = field(default_factory=dict)
    einlauf: list[int] | None = None
    sieger: list[int] = field(default_factory=list)
    dividende: dict[int, float] = field(default_factory=dict)

    @property
    def abgerechnet(self) -> bool:
        return self.einlauf is not None

    @property
    def sieger_n(self) -> int:
        """Zahl der Sieger (totes Rennen: > 1; der Festkurs Sieg wird dann durch sie geteilt)."""
        return max(1, len(self.sieger))

    @property
    def bezahlte_plaetze(self) -> int:
        """Bezahlte Plätze nach der Zahl der Starter mit Zielposition."""
        return bezahlte_plaetze(sum(1 for s in self.starter.values() if s.pos is not None))

    def platz(self, no: int) -> int | None:
        """Platz im Einlauf; ein Sieger im toten Rennen zählt als 1, auch wenn der Einlauf ihn nicht nennt."""
        if self.einlauf is None:
            return None
        if len(self.sieger) > 1 and no in self.sieger:
            return 1
        return self.einlauf.index(no) + 1 if no in self.einlauf else None


def _zahl(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def _einlauf(finish_order) -> list[int] | None:
    """'2 - 8 - 3 - 9' → [2, 8, 3, 9]; leer/fehlend → None."""
    if finish_order is None or (isinstance(finish_order, float) and math.isnan(finish_order)):
        return None
    nums = [int(t) for t in re.findall(r"\d+", str(finish_order))]
    return nums or None


def aus_zeilen(laeufer: list[dict], rennen: list[dict] = (), dividenden: list[dict] = ()) -> dict[str, Rennen]:
    """race_id → Rennen aus den Zeilen von pmu_runners, pmu_races und pmu_dividends (je als Liste von dicts)."""
    out: dict[str, Rennen] = {}
    for z in laeufer:
        no = _zahl(z.get("saddle_no"))
        if z.get("race_id") is None or no is None:
            continue
        r = out.setdefault(str(z["race_id"]), Rennen(str(z["race_id"])))
        pos = _zahl(z.get("finish_pos"))
        q = _zahl(z.get("odds_final"))
        status = f"{z.get('status') or ''} {z.get('incident') or ''}".upper()
        r.starter[int(no)] = Starter(int(no), z.get("horse"), int(pos) if pos is not None else None,
                                     q if q is not None and q > 1 else None, "NON_PARTANT" in status)
    for r in out.values():
        r.sieger = sorted(n for n, s in r.starter.items() if s.pos == 1)
    for z in rennen:
        if z.get("race_id") is not None:
            out.setdefault(str(z["race_id"]), Rennen(str(z["race_id"]))).einlauf = _einlauf(z.get("finish_order"))
    for z in dividenden:                                   # nur der nationale Pool, ohne Rückzahlungen
        no, d = _zahl(z.get("combination")), _zahl(z.get("dividend_eur_per_1eur"))
        if (z.get("bet_type") == "SIMPLE_GAGNANT" and no is not None and d is not None and z.get("refunded") is not True
                and str(z.get("audience") or "NATIONAL") == "NATIONAL" and str(z.get("race_id")) in out):
            out[str(z["race_id"])].dividende.setdefault(int(no), d)
    return out


def _zeilen(pfad, spalten: list[str]) -> list[dict]:
    if pfad is None or not Path(pfad).exists():
        return []
    import pyarrow.parquet as pq
    da = [c for c in spalten if c in pq.read_schema(str(pfad)).names]
    return pq.read_table(str(pfad), columns=da).to_pylist()


def lesen_dateien(laeufer=None, rennen=None, dividenden=None) -> dict[str, Rennen]:
    """Wie aus_zeilen, aus Parquet-Dateien (fehlende Dateien oder Spalten: leer)."""
    return aus_zeilen(
        _zeilen(laeufer, ["race_id", "saddle_no", "horse", "finish_pos", "odds_final", "status", "incident"]),
        _zeilen(rennen, ["race_id", "finish_order"]),
        _zeilen(dividenden, ["race_id", "bet_type", "combination", "dividend_eur_per_1eur", "audience", "refunded"]))


def lesen(base: str | Path, tag) -> dict[str, Rennen]:
    """Tagesergebnis aus ``<base>/parquet/{pmu_runners,pmu_races,pmu_dividends}/JJJJMMTT.parquet``."""
    t, p = str(tag).replace("-", "")[:8], Path(base) / "parquet"
    return lesen_dateien(p / "pmu_runners" / f"{t}.parquet", p / "pmu_races" / f"{t}.parquet",
                         p / "pmu_dividends" / f"{t}.parquet")

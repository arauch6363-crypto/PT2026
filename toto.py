"""Toto-Erfassung: Quotenverlauf der PMU-Siegquote vor dem Start (siehe docs/umsetzungsplan_toto_2026-12-02.md).

Abfragen ABFRAGEN Minuten vor dem Start; ein Fenster bleibt TOLERANZ_MIN offen, höchstens bis die nächste Abfrage
fällig wird. Wird ein Fenster verpasst, entfällt die Abfrage (nicht verspätet nachholen).
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import pmu

PARIS = pmu.PARIS
ABFRAGEN = (60, 30, 15, 5, 2)    # Minuten vor dem Start
TOLERANZ_MIN = 3                 # so lange nach dem Soll-Zeitpunkt gilt eine Abfrage noch als rechtzeitig
SPALTEN = ["race_id", "saddle_no", "horse", "statut", "abfrage_zeit", "minuten_soll", "minuten_vor_start", "start",
           "toto_quote", "tendenz", "favorit", "rapport_roh", "quote_stand", "grosse_prise", "referenz_quote",
           "referenz_roh"]
# tendenz: nombreIndicateurTendance (%-Änderung zum vorigen PMU-Stand); quote_stand: Zeit, zu der PMU die Quote
# berechnet hat (dateRapport) – früh am Tag nur jede halbe Stunde; grosse_prise: PMU-Kennzeichen großer Einsatz;
# referenz_quote: dernierRapportReference – trotz des Namens keine Morgenquote: PMU setzt sie meist rund 30 min
# (5–37 min) vor dem Start (Toto-Dateien 05./06.12.2026), sie entspricht also etwa der 30-min-Abfrage


@dataclass
class Plan:
    faellig: list[tuple[str, int]] = field(default_factory=list)
    verpasst: list[tuple[str, int]] = field(default_factory=list)
    naechste: datetime | None = None


def _fenster(start: datetime, m: int) -> tuple[datetime, datetime]:
    danach = [x for x in ABFRAGEN if x < m]
    naechste_m = max(danach) if danach else 0
    von = start - timedelta(minutes=m)
    return von, min(von + timedelta(minutes=TOLERANZ_MIN), start - timedelta(minutes=naechste_m))


def zeitplan(startzeiten: dict[str, datetime], jetzt: datetime, erledigt: set[tuple[str, int]]) -> Plan:
    """Welche Abfragen (race_id, Minuten) jetzt fällig sind, welche verpasst wurden und wann die nächste fällig wird.
    erledigt: schon gelaufene oder schon als verpasst vermerkte Abfragen."""
    plan = Plan()
    for rid, start in sorted(startzeiten.items()):
        for m in ABFRAGEN:
            if (rid, m) in erledigt:
                continue
            von, bis = _fenster(start, m)
            if jetzt < von:
                plan.naechste = von if plan.naechste is None else min(plan.naechste, von)
            elif jetzt < bis:
                plan.faellig.append((rid, m))
            else:
                plan.verpasst.append((rid, m))
    return plan


def datei(base, tag: date) -> Path:
    return Path(base) / "toto" / f"toto_{tag:%Y%m%d}.csv"


def _stand(ms, jetzt: datetime) -> str | None:
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp(ms / 1000, jetzt.tzinfo or PARIS).isoformat(timespec="seconds")


def abfrage(base, tag: date, race_id: str, reunion: int, course: int, minuten: int, start: datetime, jetzt: datetime,
            quelle) -> int:
    """Eine Abfrage der Siegquote (PMU participants) für ein Rennen; hängt je Starter eine Zeile an
    <BASE>/toto/toto_JJJJMMTT.csv (Datei wird danach geschlossen, damit rclone sie hochlädt). Rückgabe: Zeilen."""
    data = quelle.teilnehmer(tag, reunion, course)
    zeilen = []
    for p in (data or {}).get("participants", []) or []:
        r = p.get("dernierRapportDirect") or {}
        ref = p.get("dernierRapportReference") or {}
        zeilen.append({
            "race_id": race_id, "saddle_no": p.get("numPmu"), "horse": p.get("nom"), "statut": p.get("statut"),
            "abfrage_zeit": jetzt.isoformat(timespec="seconds"), "minuten_soll": minuten,
            "minuten_vor_start": round((start - jetzt).total_seconds() / 60, 1), "start": f"{start:%H:%M}",
            "toto_quote": r.get("rapport"), "tendenz": r.get("nombreIndicateurTendance"), "favorit": r.get("favoris"),
            "rapport_roh": json.dumps(r, ensure_ascii=False) if r else "",
            "quote_stand": _stand(r.get("dateRapport"), jetzt), "grosse_prise": r.get("grossePrise"),
            "referenz_quote": ref.get("rapport"), "referenz_roh": json.dumps(ref, ensure_ascii=False) if ref else "",
        })
    if not zeilen:
        return 0
    d = datei(base, tag)
    d.parent.mkdir(parents=True, exist_ok=True)
    neu = not d.exists()
    spalten = SPALTEN
    if not neu:                                          # Kopf des Tages behalten (Datei vor einer Code-Änderung)
        with open(d, encoding="utf-8", newline="") as f:
            spalten = next(csv.reader(f), None) or SPALTEN
    with open(d, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=spalten, extrasaction="ignore")
        if neu:
            w.writeheader()
        w.writerows(zeilen)
    return len(zeilen)


SCHATTEN_MIN = 2                 # nach dieser Abfrage läuft der Schattenmodus (Q15, geändert 06.12.2026)
NACHLAUF_MIN = 5                 # Erfassung bleibt bis so viele Minuten nach dem letzten Start (Startverschiebungen)


def erledigt_lesen(base, tag: date) -> set[tuple[str, int]]:
    """Schon gelaufene Abfragen (race_id, Minuten) aus der Tagesdatei – übersteht Pausen der VM."""
    d = datei(base, tag)
    if not d.exists():
        return set()
    with open(d, encoding="utf-8", newline="") as f:
        return {(z["race_id"], int(z["minuten_soll"])) for z in csv.DictReader(f)}


class PMUQuelle:
    """Echte PMU-API: Startzeiten aus dem Programm, Siegquoten aus participants."""
    def __init__(self, session=None):
        import requests
        self.session = session or requests.Session()

    def startzeiten(self, tag: date) -> dict[str, str]:
        meets = pmu.meetings(tag, self.session, nur_flach=True, nur_gelaufen=False) or []
        out = {}
        for m in meets:
            for c in m["courses"]:
                z = pmu.race_row(tag, m, c)
                if z["post_time"]:
                    out[z["race_id"]] = z["post_time"]
        return out

    def teilnehmer(self, tag: date, reunion: int, course: int):
        return pmu._json(self.session, pmu.PARTICIPANTS_URLS, runden=1, d=tag.strftime("%d%m%Y"), r=reunion,
                         c=course)


class Erfassung:
    """Toto-Abfragen eines Tages. rennen_setzen() übergibt die zu erfassenden Rennen der Karte, naechste() sagt, wann
    die nächste Abfrage fällig ist, schritt() führt die fälligen aus (Startzeiten vorher neu von PMU). Fehler werden
    protokolliert und halten nichts auf. karte: liefert die aktuellen Kartendaten; dann folgt auf jede 2-min-Abfrage der
    Schattenmodus (toto_schatten.rennen_schatten)."""
    def __init__(self, base, tag: date, quelle=None, log=print, karte=None):
        self.base, self.tag, self.log, self.karte = Path(base), tag, log, karte
        self.quelle = quelle if quelle is not None else PMUQuelle()
        self.rennen: dict[str, tuple[int, int, str]] = {}
        self.starts: dict[str, datetime] = {}
        try:
            self.erledigt = erledigt_lesen(base, tag)
        except Exception as e:
            log(f"Toto: Tagesdatei nicht lesbar ({type(e).__name__}: {e}) – beginne neu.")
            self.erledigt = set()

    def _um(self, hhmm: str, tz) -> datetime:
        return datetime.combine(self.tag, datetime.min.time(), tz) + timedelta(hours=int(hhmm[:2]),
                                                                              minutes=int(hhmm[3:5]))

    def rennen_setzen(self, rennen: dict[str, tuple[int, int, str]], tz=PARIS) -> None:
        """rennen: {race_id: (reunion, race_no, Startzeit HH:MM laut Karte)}; schon von PMU gelesene Zeiten bleiben."""
        self.rennen = dict(rennen)
        self.starts = {rid: self.starts.get(rid) or self._um(z, tz) for rid, (_, _, z) in self.rennen.items()}

    def naechste(self, jetzt: datetime) -> datetime | None:
        p = zeitplan(self.starts, jetzt, self.erledigt)
        return jetzt if p.faellig else p.naechste

    def ende(self) -> datetime | None:
        return max(self.starts.values()) + timedelta(minutes=NACHLAUF_MIN) if self.starts else None

    def schritt(self, jetzt: datetime) -> int:
        try:
            neu = self.quelle.startzeiten(self.tag) or {}
            for rid, z in neu.items():
                if rid in self.starts and z:
                    self.starts[rid] = self._um(z, jetzt.tzinfo or PARIS)
        except Exception as e:
            self.log(f"Toto: Startzeiten nicht gelesen ({type(e).__name__}: {e}) – nehme die bekannten.")
        p = zeitplan(self.starts, jetzt, self.erledigt)
        for rid, m in p.verpasst:
            if self.starts[rid] > jetzt:
                self.log(f"Toto: {rid} {m}-min-Abfrage verpasst – entfällt.")
            self.erledigt.add((rid, m))
        n = 0
        for rid, m in p.faellig:
            reunion, course, _ = self.rennen[rid]
            try:
                k = abfrage(self.base, self.tag, rid, reunion, course, m, self.starts[rid], jetzt, self.quelle)
                n += k
            except Exception as e:
                k = 0
                self.log(f"Toto: {rid} {m}-min-Abfrage nicht geholt ({type(e).__name__}: {e}).")
            self.erledigt.add((rid, m))
            if k and m == SCHATTEN_MIN and self.karte is not None:
                self._schatten(rid)
        return n

    def _schatten(self, rid: str) -> None:
        try:
            import toto_schatten
            toto_schatten.rennen_schatten(self.base, self.tag, rid, self.karte())
        except Exception as e:                           # Schattenmodus darf die Erfassung nie aufhalten
            self.log(f"Toto: {rid} Schattenmodus nicht gelaufen ({type(e).__name__}: {e}).")

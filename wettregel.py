"""Wettregel: Modell-Regel und Einsatz an einer Stelle.

Die gültige Wettregel steht mit Datum in ``wettregel.json`` (je Eintrag ``ab``, ``filter`` = Felder der
Dashboard-Vorgabe, ``einsatz``, ``schwellen``). Dieses Modul liest sie und entscheidet daraus

- die **Modell-Tipps** eines Rennens (``modell_tipps``): Modell-Rang ≤ rang_max (nach der Modell-Siegchance power.sieg,
  Gleichstand zählt), Value-Faktor power.wert ≥ vf_min, Value Festkurs × power.sieg − 1 ≥ 0 und Sieg-Festkurs;
  davon jedes mit Modell-Rang ≤ rang_immer, ein passendes mit höherem Rang nur mit dem höchsten Kelly-Anteil aller
  passenden (Gleichstand: kleinere Nummer). Zusätzlich (ab 14.12.2026, ``rang1_wert`` im Eintrag) jedes Pferd mit
  Modell-Rang 1 und Value > rang1_wert (0,0: Value über 0 %), auch ohne Value-Faktor ≥ vf_min; es zählt nicht beim
  Kelly-Vergleich für Rang 3 mit. Ist es schon nach der Regel oben ein Tipp, kommt keiner dazu. NAP/BET schließt
  der Aufrufer selbst aus.
- den **Einsatz** (``einsatz``): BET/MODELL max(Kelly-Teil × Kelly × Bank, Bank-Teil × Bank, Mindesteinsatz),
  NAP mit doppeltem Bank-Teil und Mindesteinsatz (Kelly-Teil nicht doppelt), auf volle Euro (halbe aufwärts).
  bet_multi.py im Wett-Agenten rechnet dieselbe Formel als eigene Kopie (läuft ohne Repo); ein Test hält beide gleich.

Wer es nutzt: der Wett-Agent (``agent_wettstar/ausloesen.py``), die Karte (``markieren`` schreibt je Starter
``power.modell_tipp`` und ``daten.wettregel`` in die Kartendaten, die HTML zeigt nur an) und das Value-Dashboard
(``value_bets`` setzt die Vorgabe aus ``dashboard_vorgabe``).

Nur Standardbibliothek.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATEI = Path(__file__).with_name("wettregel.json")
EINSATZ_VORGABE = {"kelly": 0.125, "bank_teil": 0.01, "mindest": 5.0, "nap_faktor": 2.0}


@dataclass(frozen=True)
class Regel:
    rang_max: int = 3          # Modell-Rang höchstens …
    rang_immer: int = 2        # … bis hier jedes passende, darüber nur das mit dem höchsten Kelly-Anteil
    vf_min: float = 1.05       # Value-Faktor mindestens
    kelly: float = 0.125       # Kelly-Teil des Einsatzes
    bank_teil: float = 0.01    # Bank-Teil des Einsatzes (NAP × nap_faktor)
    mindest: float = 5.0       # Mindesteinsatz (NAP × nap_faktor)
    nap_faktor: float = 2.0
    rang1_wert: float | None = None   # Modell-Rang 1 mit Value > … immer (ohne Value-Faktor-Bedingung); None = aus


def _eintraege(datei: Path = DATEI) -> list[dict]:
    p = Path(datei)
    return _eintraege_gelesen(str(p), p.stat().st_mtime_ns)


@lru_cache(maxsize=8)
def _eintraege_gelesen(pfad: str, _stand: int) -> list[dict]:   # je Dateistand einmal lesen (Simulation: je Wette)
    return json.loads(Path(pfad).read_text(encoding="utf-8"))["eintraege"]


def eintrag(datum: str | None = None, datei: Path = DATEI) -> dict:
    """Eintrag, der an ``datum`` (JJJJ-MM-TT) gilt: der jüngste mit ab ≤ datum; ohne Datum der jüngste.
    Vor dem ersten Eintrag gilt der erste."""
    es = _eintraege(datei)
    if datum is None:
        return es[-1]
    d = str(datum).replace("-", "")[:8]                    # JJJJ-MM-TT oder JJJJMMTT
    gueltig = [e for e in es if e["ab"].replace("-", "") <= d]
    return gueltig[-1] if gueltig else es[0]


def regel(datum: str | None = None, datei: Path = DATEI) -> Regel:
    e = eintrag(datum, datei)
    f, ez = e.get("filter") or {}, {**EINSATZ_VORGABE, **(e.get("einsatz") or {})}
    rang_max = int(float(f.get("mr") or 0)) or Regel.rang_max
    return Regel(rang_max=rang_max, rang_immer=rang_max - 1 if f.get("rk") else rang_max,
                 vf_min=float(f.get("vf") or 0), kelly=float(ez["kelly"]), bank_teil=float(ez["bank_teil"]),
                 mindest=float(ez["mindest"]), nap_faktor=float(ez["nap_faktor"]),
                 rang1_wert=None if e.get("rang1_wert") is None else float(e["rang1_wert"]))


def dashboard_vorgabe(datum: str | None = None, datei: Path = DATEI) -> dict:
    """Filter-Vorgabe des Value-Dashboards (dieselben Felder wie VORGABE im Template)."""
    return dict(eintrag(datum, datei).get("filter") or {})


SCHWELLEN_VORGABE = {"toto_value_b": 0.0, "toto_kandidat": 0.10}   # Toto-Schwellen (Q28, Q12), bis die Datei welche nennt


def schwellen(datum: str | None = None, datei: Path = DATEI) -> dict:
    """Toto-Schwellen, die an ``datum`` gelten: aus dem jüngsten Eintrag bis dahin, der welche nennt (sonst Vorgabe).
    toto_value_b: Strategie B (Regel-Picks mit Toto-Value ≥), toto_kandidat: Toto-Kandidat (C, Zusatz in D)."""
    d = None if datum is None else str(datum).replace("-", "")[:8]
    out = dict(SCHWELLEN_VORGABE)
    for e in _eintraege(datei):
        if d is not None and e["ab"].replace("-", "") > d:
            break
        out.update({k: float(v) for k, v in (e.get("schwellen") or {}).items()})
    return out


def frist_ab(datei: Path = DATEI) -> str:
    """Datum (JJJJ-MM-TT), ab dem ehrlich bewertet wird (Q33a, Q50): ``ab`` des jüngsten Eintrags, dessen Auswahl
    (``filter`` ohne ``st``) oder Schwellen sich vom vorigen unterscheiden; eine reine Einsatz-Änderung zählt nicht, ebenso
    ``rang1_wert`` (nur Wett-Agent und Karte, nicht die Dashboard-/Toto-Auswahl)."""
    ab, vorher, schw = None, None, dict(SCHWELLEN_VORGABE)
    for e in _eintraege(datei):
        schw = {**schw, **{k: float(v) for k, v in (e.get("schwellen") or {}).items()}}
        stand = ({k: v for k, v in (e.get("filter") or {}).items() if k != "st"}, schw)
        if stand != vorher:
            ab = e["ab"]
        vorher = stand
    return ab


def _zahl(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def modell_tipps(rennen: dict, r: Regel | None = None) -> list[dict]:
    """Modell-Tipps eines Rennens nach Nummer: [{no, horse, fk, p, mrang, vf, wert, kelly}]."""
    r = r or regel()
    st = [x for x in rennen.get("runners") or [] if not x.get("nr") and x.get("no") is not None]
    ps = [_zahl((x.get("power") or {}).get("sieg")) for x in st]
    passend, rang1 = [], []
    for x, p in zip(st, ps):
        fk, vf = _zahl((x.get("fk") or {}).get("sieg")), _zahl((x.get("power") or {}).get("wert"))
        if p is None or not (fk and fk > 1) or fk * p - 1 < -1e-9:
            continue
        mrang = 1 + sum(1 for q in ps if q is not None and q > p)
        t = {"no": int(x["no"]), "horse": x.get("horse"), "fk": fk, "p": p, "mrang": mrang,
             "vf": vf, "wert": fk * p - 1, "kelly": (fk * p - 1) / (fk - 1)}
        if vf is not None and mrang <= r.rang_max and vf >= r.vf_min - 1e-9:
            passend.append(t)
        elif r.rang1_wert is not None and mrang == 1 and t["wert"] > r.rang1_wert + 1e-9:
            rang1.append(t)
    out = []
    if passend:
        bester = min(passend, key=lambda t: (-t["kelly"], t["no"]))
        out = [t for t in passend if t["mrang"] <= r.rang_immer or t is bester]
    return sorted(out + rang1, key=lambda t: t["no"])


def einsatz(p: float | None, fk: float, bank: float, nap: bool = False, r: Regel | None = None) -> int:
    """Einsatz in vollen Euro (halbe aufwärts). Ohne p (oder ohne Festkurs > 1) entfällt der Kelly-Teil."""
    r = r or regel()
    faktor = r.nap_faktor if nap else 1.0
    teile = [faktor * r.mindest, faktor * bank * r.bank_teil]
    if p and fk and fk > 1:
        teile.append(bank * (float(p) * fk - 1) / (fk - 1) * r.kelly)
    return int(max(teile) + 0.5)


def markieren(daten: dict, r: Regel | None = None) -> int:
    """Schreibt je Starter mit Modell-Tipp power.modell_tipp = {mrang, fk, wert, vf, kelly} (alte Markierungen
    entfernt) und daten.wettregel = Regel und Einsatz-Formel für die Anzeige. Rückgabe: Zahl der Modell-Tipps."""
    r = r or regel(str(daten.get("date") or "") or None)
    rennen = daten.get("races") or {}
    n = 0
    for rn in (rennen.values() if isinstance(rennen, dict) else rennen):
        for x in rn.get("runners") or []:
            if isinstance(x.get("power"), dict):
                x["power"].pop("modell_tipp", None)
        je = {int(x["no"]): x for x in rn.get("runners") or [] if x.get("no") is not None}
        for t in modell_tipps(rn, r):
            je[t["no"]]["power"]["modell_tipp"] = {"mrang": t["mrang"], "fk": t["fk"], "wert": round(t["wert"], 4),
                                                   "vf": t["vf"], "kelly": t["kelly"]}
            n += 1
    daten["wettregel"] = {"rang_max": r.rang_max, "rang_immer": r.rang_immer, "vf_min": r.vf_min,
                          "einsatz": {"kelly": r.kelly, "bank_teil": r.bank_teil, "mindest": r.mindest,
                                      "nap_faktor": r.nap_faktor}}
    return n

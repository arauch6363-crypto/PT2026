"""Value-Wetten-Simulation und Dashboard (für Google Colab).

Eingaben je Renntag (gepaart über YYYYMMDD im Dateinamen):
  * ``racecard_YYYYMMDD_daten.json`` – Power-Modell (``power.sieg``), Festkurse
    (``fk.sieg``/``fk.platz``) und Presse-Kurs (``prono.sel.cote_dec``),
  * ``YYYYMMDD.parquet`` aus ``pmu_races`` – Einlauf (``finish_order``).

Die Simulationsfunktionen sind rein (keine UI). ``dashboard`` schreibt eine
eigenständige HTML-Seite (wie die Racecard), in der dieselbe Simulation im
Browser läuft; ``start()`` baut sie aus der Drive-Ablage.

Hinweise:
  * Die Kurse sind Festkurse zum Stand ``festkurse_stand`` – keine Endkurse.
  * Kleine Stichproben (unter etwa 30 Wetten) sagen wenig aus.
  * Sehr hoher Wert (über 3) deutet oft auf einen Kursfehler hin.
"""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
import warnings
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

import durchgang
import einlauf
import karte
import tagesergebnis
import wettregel

TOL = 1e-6              # Toleranz für Filtervergleiche
TOP_TOL = 1e-9          # Toleranz für „höchster Wert im Rennen“
START_BANK = 1000.0
STEUER = 0.05           # Steuer je Wett-Bein (Anteil am Einsatz)
HARVILLE_L2, HARVILLE_L3 = 0.8, 0.65   # wie racecard.py
# Tipps je Veranstaltung (Karte; im Dashboard als Filter): alle Starter mit Kelly-Anteil Wert ÷ (Festkurs − 1) ≥
# TIPP_MIN_KELLY, höchstens einer je Rennen und höchstens TIPP_N je Veranstaltung (die mit dem höchsten Kelly-Anteil),
# Wert ≥ TIPP_MIN_WERT; Einsatz TIPP_KELLY Kelly der Startbank des Tages (auf der Karte einzutragen). So hängt die Zahl
# der Tipps davon ab, wie viel Value eine Veranstaltung bietet; Schwelle und Höchstzahl sind auf der Karte wählbar.
TIPP_N, TIPP_MIN_WERT, TIPP_MIN_KELLY, TIPP_KELLY = 7, 0.2, 0.05, 1 / 8
START_DATUM = "20261018"   # ab hier liegen Karten mit Festkursen vor
BASE_DRIVE = "/content/drive/MyDrive/PT_tracking"
HINWEIS_LEER = "keine Wette bei diesem Filter"
HINWEISE = (
    "Kurse = Festkurse zum Stand festkurse_stand, keine Endkurse.",
    "Unter etwa 30 Wetten ist das Ergebnis kaum belastbar.",
    "Wert über 3 deutet oft auf einen Kursfehler hin.",
)

MODI = ("max", "rank", "rel", "none")
TOP_WAHL = ("beides", "ja", "nein")
KELLY = {"kelly8": 1 / 8, "kelly4": 1 / 4, "kelly2": 1 / 2, "kelly1": 1.0}
WETTARTEN = ("ew", "sieg")   # each-way (Sieg + Platz, gleicher Einsatz) oder nur Sieg
VARIANTEN = (*KELLY, "level1", "level10", "level50", "level1p", "agent", "ab")   # ab: je nach Regel (wettregel.einsatz_ab)   # agent: wie der Wett-Agent (wettregel.einsatz)   # level50: 50 € je volle Wette (Claude-Tipps)
# Schieberegler je Modus: (min, max, Schritt, Vorgabe)
MODUS_REGLER = {
    "max": (5.0, 100.0, 5.0, 10.0),
    "rank": (0.0, 1.0, 0.05, 0.5),
    "rel": (0.0, 4.0, 0.1, 1.0),
}

_DATUM = re.compile(r"(\d{8})")


# ---------------------------------------------------------------- Hilfen

def round_half_up(x: float, stellen: int = 0) -> float:
    """Kaufmännisch runden (0,5 immer weg von null), über Decimal ohne Float-Rest."""
    q = Decimal(1).scaleb(-stellen)
    return float(Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP))


def _zahl(x: Any) -> Optional[float]:
    """Endliche Zahl oder None."""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _datum_aus_name(pfad: Path) -> Optional[str]:
    m = _DATUM.search(pfad.name)
    return m.group(1) if m else None


# ---------------------------------------------------------------- Laden

def harville_platz(p, plaetze: int, l2: float = HARVILLE_L2, l3: float = HARVILLE_L3) -> np.ndarray:
    """Platzchance je Starter aus den Siegchancen (Harville mit Korrektur, wie racecard.harville_platz)."""
    p = np.asarray(p, float)
    p = p / p.sum()
    n = len(p)
    if plaetze >= n:
        return np.ones(n)
    q2 = p ** l2
    q2 = q2 / q2.sum()
    A = p[:, None] * q2[None, :] / np.clip(1 - q2[:, None], 1e-12, None)
    np.fill_diagonal(A, 0.0)
    P = p + A.sum(axis=0)
    if plaetze >= 3:
        q3 = p ** l3
        q3 = q3 / q3.sum()
        nenner = 1 - q3[:, None] - q3[None, :]
        B = np.where(nenner > 1e-12, A / np.where(nenner > 1e-12, nenner, 1.0), 0.0)
        np.fill_diagonal(B, 0.0)
        P = P + q3 * (B.sum() - B.sum(axis=1) - B.sum(axis=0))
    return np.clip(P, 0.0, 1.0)


def _pferde_rennen(rennen: dict, datum: str, lam=None) -> list[dict]:
    """Abgeleitete Werte für alle Starter eines Rennens (ohne Ergebnis); lam: Exponenten des Einlauf-Modells für die
    Platzchance (einlauf.laden(BASE)["modell"]; None = bisherige Vorgabe 0,8 / 0,65)."""
    starter = []
    for r in rennen.get("runners") or []:
        pw = r.get("power") or {}
        sieg = _zahl(pw.get("sieg"))
        if r.get("nr") or sieg is None or sieg <= 0:
            continue
        starter.append((r, pw, sieg))
    if not starter:
        return []
    n = len(starter)
    # Power allein bzw. Power-Mischung vor Value und Schichten (sieg_blind; ältere Karten nur sieg) – für
    # „Modell → Toto“ und als faire Quote der Rennen, deren Karte noch die Morgenquote eingemischt hat
    sb = [_zahl(pw.get("sieg_blind")) for _, pw, _ in starter]
    hat_sb = all(x is not None and x > 0 for x in sb)
    morgen = any(pw.get("sieg_quelle") in SIEG_MIT_MORGENQUOTE for _, pw, _ in starter) and hat_sb
    roh = np.array(sb if morgen else [s for _, _, s in starter], dtype=float)
    p = roh / roh.sum()
    p_blind = (np.array(sb) / sum(sb)) if hat_sb else p
    plaetze = tagesergebnis.bezahlte_plaetze(n)
    fks = []
    for r, _, _ in starter:
        f_ = _zahl((r.get("fk") or {}).get("sieg"))
        fks.append(f_ if f_ is not None and f_ > 1 else None)
    werte = _chance_werte(p, fks, n, plaetze, lam)
    fk_rk = festkurs_rang(fks)
    # Modell-Rang wie in der Karte und beim Wett-Agenten: 1 + Zahl der Starter mit höherer Siegchance (power.sieg)
    pz = [_zahl(pw.get("sieg")) for _, pw, _ in starter]
    mrang = [None if q is None else 1 + sum(1 for o in pz if o is not None and o > q) for q in pz]
    # Schattenversion (faire Quote mit Prognose-Schicht, power.sieg_schatten) – nur wenn alle Starter sie haben
    ss = [_zahl(pw.get("sieg_schatten")) for _, pw, _ in starter]
    schatten = (_chance_werte(np.array(ss) / sum(ss), fks, n, plaetze, lam) if all(x is not None and x > 0 for x in ss)
                else [dict.fromkeys(CHANCE_SPALTEN) for _ in starter])

    rennart, alter_kl = rennart_von(rennen), altersklasse_von(rennen)
    zeilen = []
    for (r, pw, _), pbl, fk_sieg, g_, sh_, rk_, mr_ in zip(starter, p_blind, fks, werte, schatten, fk_rk, mrang):
        fk = r.get("fk") or {}
        fk_platz = _zahl(fk.get("platz"))
        if fk_platz is not None and fk_platz <= 1:
            fk_platz = None
        cote = _zahl(((r.get("prono") or {}).get("sel") or {}).get("cote_dec"))
        zeilen.append({
            "date": datum,
            "race_id": rennen.get("race_id"),
            "race": f"R{rennen.get('reunion')}C{rennen.get('race_no')}",
            "course": rennen.get("course"),
            "no": int(r["no"]),
            "horse": r.get("horse"),
            "n": n,
            "rennart": rennart,                  # Rennart der Karte (Handicap, Conditions, Claimer, Group 1 …)
            "alter_kl": alter_kl,                # Altersklasse des Rennens: 2yo, 3yo, 3yo+, 4yo+
            **g_,
            **{f"{k}_sh": sh_[k] for k in CHANCE_SPALTEN},
            "fk_sieg": fk_sieg,
            "fk_platz": fk_platz,
            "cote_dec": cote,
            "vf": _zahl(pw.get("wert")),
            "fk_rk": rk_,
            "fkt_z": fkt_z(fk_sieg, _zahl(fk.get("toto"))),   # Festkurs ↔ Toto beim FK-Abruf (σ)
            "mrang_rk": _modell_rang_rel(mr_ if mr_ is not None else g_.get("rank_fq"), n),
            "mrang": mr_,                        # Modell-Rang nach Siegchance power.sieg (Karte, Wett-Agent); fehlt: Rang der fairen Quote                        # Festkurs-Rang relativ im Feld: 0 = Favorit … 1 = längster Kurs         # Value-Faktor der Karte (eigenes Modell, nicht in der fairen Quote)
            "ohne_morgenquote": bool(morgen),
            "p_fk": 1 / fk_sieg if fk_sieg is not None else None,
            "p_blind": float(pbl),
            "p_pq": 1 / fk_platz if fk_platz is not None else None,
            "paid_places": plaetze,
        })
    return zeilen


def rennart_von(rennen: dict) -> str | None:
    """Rennart der Karte (racecard.kategorie: Handicap, Conditions, Claimer, Group 1 …); fehlt sie: None."""
    t = rennen.get("type")
    return str(t).strip() or None if t is not None else None


def altersklasse_von(rennen: dict) -> str | None:
    """Altersklasse des Rennens (2yo, 3yo, 3yo+, 4yo+) wie power_modell.altersgruppe: aus der Altersklasse der Karte
    (conditions_age), sonst aus den Altern der Starter."""
    from power_modell import altersgruppe                 # erst hier: power_modell lädt racecard
    alter = [a for a in (_zahl(r.get("age")) for r in rennen.get("runners") or [] if not r.get("nr")) if a is not None]
    return altersgruppe(rennen.get("age"), min(alter) if alter else np.nan, max(alter) if alter else np.nan)


SIEG_MIT_MORGENQUOTE = ("morgen", "mischung")   # sieg_quelle älterer Karten (21.–23.10.2026): Morgenquote eingemischt
# von der Siegchance abhängige Spalten; mit „_sh“ dieselben aus der Schattenversion (faire Quote mit Prognose-Schicht)
CHANCE_SPALTEN = ["p", "fair", "rank_fq", "rank_pct", "rel", "wert", "p_model", "p_platz", "fair_platz", "is_top"]
# faire Quote im Dashboard: die der Karte, die der Karte nur an Tagen mit Schattenversion (fairer Vergleich) oder die
# Schattenversion
CHANCEN = ("karte", "karte_schatten_tage", "schatten")


# Abweichung Festkurs ↔ Toto-Stand beim Abruf der Festkurse (fk.toto der Karte): ln(FK ÷ Toto). Mittel und
# Standardabweichung aus den Karten 23.11.–02.12.2026 (1.377 Starter; je Tag Mittel −0,12 … +0,01, Std 0,26 … 0,45).
FKT_MITTEL, FKT_SD = -0.047, 0.377
FKT_KLASSEN = ("< −2σ", "−2σ … −1σ", "±1σ", "+1σ … +2σ", "> +2σ")


def fkt_z(fk, toto):
    """Abweichung Festkurs ↔ Toto in Standardabweichungen: (ln(FK ÷ Toto) − Mittel) ÷ Std; ohne beides: None."""
    if fk is None or toto is None or fk <= 1 or toto <= 1:
        return None
    return round((math.log(fk / toto) - FKT_MITTEL) / FKT_SD, 4)


def fkt_klasse(z) -> Optional[int]:
    """Klasse 0–4 zu z: < −2 · −2 bis < −1 · −1 bis +1 · > +1 bis +2 · > +2 (wie fktKlasse im Dashboard)."""
    if z is None or (isinstance(z, float) and math.isnan(z)):
        return None
    return 0 if z < -2 else 1 if z < -1 else 2 if z <= 1 else 3 if z <= 2 else 4


def _modell_rang_rel(rang, n: int):
    """Modell-Rang relativ im Feld: 0 = Modell-Favorit … 1 = letzter (Rang − 1) ÷ (Starter − 1); ohne Rang oder bei
    nur einem Starter: None."""
    if rang is None or n < 2:
        return None
    return round(min(1.0, max(0.0, (float(rang) - 1) / (n - 1))), 4)


def festkurs_rang(fks: list) -> list:
    """Festkurs-Rang je Starter relativ im Feld der Starter mit Festkurs: 0 = kürzester Kurs (Favorit) … 1 = längster;
    Gleichstand gemittelt; ohne Festkurs oder nur ein Kurs: None."""
    s = pd.Series([f if f is not None else np.nan for f in fks], dtype=float)
    n = int(s.notna().sum())
    if n < 2:
        return [None] * len(fks)
    rk = (s.rank(method="average") - 1) / (n - 1)
    return [None if np.isnan(v) else round(float(v), 4) for v in rk]


def _chance_werte(p: np.ndarray, fks: list, n: int, plaetze: int, lam=None) -> list[dict]:
    """Je Starter die Werte aus einer Siegchance p (je Rennen auf 1): faire Quote, Wettkampf-Rang nach fairer Quote
    (1, 2, 2, 4 …), rank_pct, rel, Wert gegen den Festkurs, Platzchance (Harville) und Top-Wert des Rennens
    (vor jedem Filter, alle Gleichstände)."""
    fair = 1.0 / p
    rang = [1 + int(np.sum(fair < f - TOP_TOL)) for f in fair]
    p_platz = einlauf.platz_chance(p, plaetze, lam)
    out = []
    for pi, fi, rg, pp, fk in zip(p, fair, rang, p_platz, fks):
        out.append({"p": float(pi), "fair": float(fi), "rank_fq": rg,
                    "rank_pct": (n - rg) / (n - 1) if n > 1 else 1.0, "rel": float(pi * n),
                    "wert": fk * pi - 1 if fk is not None else None, "p_model": float(pi),
                    "p_platz": float(pp), "fair_platz": 1 / float(pp) if pp > 0 else None})
    werte = [z["wert"] for z in out if z["wert"] is not None]
    top = max(werte) if werte else None
    for z in out:
        z["is_top"] = int(z["wert"] is not None and top is not None and abs(z["wert"] - top) <= TOP_TOL)
    return out


def mit_wert(pool: pd.DataFrame) -> pd.DataFrame:
    """Nur Starter mit Wert ≥ 0 (gegen den Festkurs)."""
    if pool.empty:
        return pool
    return pool[pd.to_numeric(pool["wert"], errors="coerce") >= -TOP_TOL]


def chance_waehlen(pool: pd.DataFrame, chance: str = "karte") -> pd.DataFrame:
    """Pool mit der gewählten fairen Quote: "karte" (unverändert), "karte_schatten_tage" (nur Tage, an denen die Karte
    eine Schattenversion hat – für den Vergleich über dieselben Tage) oder "schatten" (Werte der Schattenversion,
    Spalten „_sh“; nur diese Tage)."""
    if chance not in CHANCEN:
        raise ValueError(f"chance muss einer von {CHANCEN} sein")
    if chance == "karte" or pool.empty:
        return pool
    hat = pool["p_sh"].notna() if "p_sh" in pool else pd.Series(False, index=pool.index)
    tage = set(pool.loc[hat, "date"])
    p = pool[pool["date"].isin(tage)].copy()
    if chance == "schatten":
        p = p[p["p_sh"].notna()]
        for c in CHANCE_SPALTEN:
            p[c] = p[f"{c}_sh"]
    return p


def verfahren(daten: dict, zeilen: list[dict]) -> dict:
    """Womit die faire Quote eines Renntags im Dashboard gerechnet ist: Bezeichnung (z. B. „Power × Power-sieg ×
    Value“) und Trainingsstand von Power und Value (neuere Karten: modelle.faire_quote; ältere: aus den Starterdaten
    erschlossen). Karten mit Morgenquote zählen mit der Power-Mischung ohne Morgenquote (sieg_blind)."""
    fq = ((daten.get("modelle") or {}).get("faire_quote")) or {}
    rennen = daten.get("races") or {}
    rennen = rennen.values() if isinstance(rennen, dict) else rennen
    pws = [x["power"] for r in rennen for x in r.get("runners") or [] if not x.get("nr") and x.get("power")]
    morgen = any(z.get("ohne_morgenquote") for z in zeilen)
    if fq.get("quellen"):
        teile = list(fq["quellen"])
    else:
        teile = ["Power", "Power-sieg"] if any(pw.get("treiber_einheit") == "power" for pw in pws) else ["Power"]
    if not morgen:
        if fq.get("kommentar_schicht"):
            teile.append("Kommentar")
        if fq.get("prognose_schicht"):
            teile.append("Prognose")
        if any(pw.get("value_pct") is not None for pw in pws) or fq.get("value_kappa"):
            teile.append("Value")
    name = " × ".join(teile) + (" (Karte mit Morgenquote: ohne sie gerechnet)" if morgen else "")
    return {"verfahren": name, "power_trainiert": fq.get("power_trainiert"), "wert_trainiert": fq.get("wert_trainiert")}


def aenderungen(pool: pd.DataFrame) -> list[dict]:
    """Änderungen an der Berechnung der fairen Quote im Verlauf: erster Renntag und jeder Tag, an dem sich das
    Verfahren oder der Trainingsstand von Power/Value gegenüber dem Renntag davor ändert."""
    if pool.empty or "verfahren" not in pool:
        return []
    out, alt = [], None
    for d, g in pool.sort_values("date").groupby("date", sort=True):
        z = g.iloc[0]
        st = {k: (None if pd.isna(z.get(k)) else z.get(k)) for k in ("verfahren", "power_trainiert", "wert_trainiert")}
        if alt is None:
            out.append({"date": d, "text": f"Start: {st['verfahren']}"})
        else:
            t = []
            if st["verfahren"] != alt["verfahren"]:
                t.append(f"{alt['verfahren']} → {st['verfahren']}")
            for k, n_ in (("power_trainiert", "Power"), ("wert_trainiert", "Value")):
                if st[k] and alt[k] and st[k] != alt[k]:
                    t.append(f"{n_} neu trainiert ({st[k]})")
            if t:
                out.append({"date": d, "text": " · ".join(t)})
        alt = st
    return out


from vollblut import NICHT_VOLLBLUT, ist_nicht_vollblut  # noqa: E402,F401  (eine Quelle, s. vollblut.py)


def _nicht_vollblut(parquet_path: str | Path | None) -> set[str]:
    """race_id der Rennen nicht für Vollblüter laut pmu_races des Tages (c_conditions, categorie, race_name)."""
    if parquet_path is None or not Path(parquet_path).exists():
        return set()
    import pyarrow.parquet as pq
    sp = [c for c in ("race_id", "c_conditions", "categorie", "c_categorieParticularite", "race_name")
          if c in pq.read_schema(parquet_path).names]
    if "race_id" not in sp or len(sp) < 2:
        return set()
    r = pd.read_parquet(parquet_path, columns=sp)
    return {str(rid) for rid, *t in r[sp].itertuples(index=False) if ist_nicht_vollblut(*t)}


def load_day(json_path: str | Path, parquet_path: str | Path | None,
             starter_path: str | Path | None = None, einlauf_lambda=None) -> pd.DataFrame:
    """Pool eines Renntags: alle Starter mit Festkurs und Wert ≥ 0, samt Ergebnis.

    ``json_path`` darf auch die HTML-Karte ``racecard_YYYYMMDD.html`` sein – sie
    enthält dieselben Daten.

    Ohne Ergebnis-Parquet (oder ohne Einlauf für ein Rennen) bleiben ``pos``,
    ``won`` und ``placed`` leer und ``settled`` ist False – solche Wetten werden
    nicht simuliert (der Tag gilt als offen).

    ``starter_path``: pmu_runners-Parquet des Tages mit der Toto-Endquote. Daraus je Starter ``toto_end``,
    ``fk_toto`` (Festkurs ÷ Endquote; > 1 = Kurs bis zum Start gefallen) und ``kurs_rel`` (ln fk_toto minus
    Ø ln fk_toto aller Starter des Rennens – bereinigt den grundsätzlichen Abstand Festkurs ↔ Toto).
    """
    json_path = Path(json_path)
    daten = karte.laden(json_path)
    datum = str(daten.get("date") or _datum_aus_name(json_path) or "").replace("-", "")
    rennen = daten.get("races") or {}
    if isinstance(rennen, dict):
        rennen = list(rennen.values())

    zeilen: list[dict] = []
    for rn in rennen:
        zeilen.extend(_pferde_rennen(rn, datum, einlauf_lambda))
    pool = pd.DataFrame(zeilen)
    if pool.empty:
        return _leerer_pool()
    for k, v in verfahren(daten, zeilen).items():
        pool[k] = v
    pool["festkurse_stand"] = daten.get("festkurse_stand")
    erg = tagesergebnis.lesen_dateien(starter_path, parquet_path)   # Einlauf, Sieger, Nichtstarter, Endquote
    st = [erg[str(r)].starter.get(int(n)) if str(r) in erg else None for r, n in zip(pool["race_id"], pool["no"])]
    pool["toto_end"] = pd.to_numeric(pd.Series([x.endquote if x else None for x in st], index=pool.index,
                                               dtype=object), errors="coerce")
    pool["nr"] = [bool(x and x.nichtstarter) for x in st]
    lv = np.log(pool["fk_sieg"].astype(float) / pool["toto_end"])
    pool["fk_toto"] = np.exp(lv)
    pool["kurs_rel"] = lv - lv.groupby(pool["race_id"]).transform("mean")       # alle Starter des Rennens
    pool = claude_spalten(pool, durchgang.je_rennen(durchgang.dateien(json_path.parent, datum)))
    pool = live_spalten(pool, live_tipps(json_path.parent, datum))
    pool = pool[~pool["race_id"].astype(str).isin(_nicht_vollblut(parquet_path))]     # Araber/AQPS: nicht werten
    pool = pool[(pool["fk_sieg"].notna() & ((pool["wert"] >= -TOP_TOL)
                                            | (pd.to_numeric(pool["wert_sh"], errors="coerce") >= -TOP_TOL)))
                | pool["claude"].notna() | pool["live"].notna()].copy()   # Kandidaten und Live-Tipps bleiben, auch wenn der Kurs fiel

    # Dead Heat um den Sieg: alle Pferde auf Platz 1 zählen als Sieger (Rennen.platz), der Festkurs Sieg wird durch
    # ihre Zahl geteilt (sieger_n); Platz wird voll ausgezahlt
    ab = [erg.get(str(r)) for r in pool["race_id"]]
    pool["settled"] = [bool(e and e.abgerechnet) for e in ab]
    pool["pos"] = pd.array([e.platz(int(n)) if e else None for e, n in zip(ab, pool["no"])], dtype="Int64")
    pool["sieger_n"] = [e.sieger_n if e else 1 for e in ab]
    pool["won"] = pool["settled"] & (pool["pos"] == 1).fillna(False)
    pool["placed"] = pool["settled"] & (pool["pos"] <= pool["paid_places"]).fillna(False)
    return pool.reset_index(drop=True)


def _leerer_pool() -> pd.DataFrame:
    return pd.DataFrame(columns=[
        "date", "race_id", "race", "course", "no", "horse", "n", "rennart", "alter_kl", "p", "fair", "rank_fq",
        "rank_pct", "rel", "fk_sieg", "fk_platz", "cote_dec", "vf", "fk_rk", "mrang", "mrang_rk", "fkt_z", "wert", "ohne_morgenquote", "p_fk",
        "p_model", "p_blind", "p_pq", "p_platz", "fair_platz", "paid_places", "is_top", "festkurse_stand",
        "verfahren", "power_trainiert", "wert_trainiert", "toto_end", "fk_toto", "kurs_rel", "nr", "settled", "pos", "won",
        "placed", "sieger_n", *CLAUDE_SPALTEN, *LIVE_SPALTEN, *[f"{c}_sh" for c in CHANCE_SPALTEN]])


# ---------------------------------------------------------------- Claude-Tipps (Durchgänge)

CLAUDE_SPALTEN = ["claude", "claude_einh", "claude_fk", "claude_mq", "claude_v1"]
CLAUDE_TIPPS = ("wette", "klein")                  # NAP (1 Einheit) und BET (½ Einheit); „nein“ = abgelehnter Kandidat
V1_EINH = 0.5          # Vergleich 1 ohne eigenes NAP/BET: wie ein BET (½ Einheit)


LIVE_SPALTEN = ["live", "live_fk", "live_st"]
LIVE_ARTEN = ("A", "B", "C", "Gold", "Alt", "NAP", "BET")   # Art eines Live-Tipps (live_art)


def live_art(t: dict) -> str:
    """Art eines Tipps aus dem Payload des Wett-Agenten: NAP, BET, Gold, C (Modell C), A, B; MODELL ohne Klasse
    (bis 15.12.2026): Alt."""
    if t.get("kennzeichen") in ("NAP", "BET"):
        return t["kennzeichen"]
    return "Gold" if t.get("gold") else "C" if t.get("top_vf") else t["klasse"] if t.get("klasse") in ("A", "B", "C") else "Alt"


def live_tipps(ordner: str | Path, datum: str) -> dict[tuple[str, int], dict]:
    """Tipps, die an datum (JJJJMMTT) an den Wett-Agenten gingen (wett_tipps_JJJJMMTT_HHMM.json, wett_ausloesen.tipps_ablegen):
    {(race_id, Nummer): {art, fk (Festkurs beim Senden), st}}. st = Einsatz nach der Formel des Agenten, die an dem Tag galt, aus
    fester Bank START_BANK (die echten Einsätze hängen vom Guthaben ab). Jeder Tipp einmal, der erste zählt."""
    out: dict[tuple[str, int], dict] = {}
    for pfad in sorted(Path(ordner).glob(f"wett_tipps_{datum}_*.json")):
        try:
            tipps = json.loads(pfad.read_text(encoding="utf-8"))["tipps"]
        except (OSError, ValueError, KeyError) as e:
            warnings.warn(f"{pfad.name} nicht lesbar ({type(e).__name__}: {e})", stacklevel=2)
            continue
        for t in tipps:
            fk, p = _zahl(t.get("fk")), _zahl(t.get("p"))
            if not fk or fk <= 1:
                continue
            st = (wettregel.einsatz_ab(p, fk, START_BANK, t["klasse"], wettregel.regel_ab(datum)) if t.get("klasse")
                  else wettregel.einsatz(p, fk, START_BANK, nap=t.get("kennzeichen") == "NAP", r=wettregel.regel(datum)))
            out.setdefault((str(t["race_id"]), int(t["nr"])), {"art": live_art(t), "fk": fk, "st": float(st)})
    return out


def live_spalten(pool: pd.DataFrame, tipps: dict[tuple[str, int], dict]) -> pd.DataFrame:
    """Live-Tipps (live_tipps) als Spalten live (Art), live_fk, live_st; alle anderen Starter leer."""
    ts = [tipps.get((str(r), int(n))) for r, n in zip(pool["race_id"], pool["no"])]
    fehlt = len(tipps) - sum(t is not None for t in ts)
    if fehlt:
        warnings.warn(f"{pool['date'].iloc[0]}: {fehlt} Live-Tipps nicht in der Karte gefunden", stacklevel=2)
    pool = pool.copy()
    pool["live"] = pd.Series([t["art"] if t else None for t in ts], index=pool.index, dtype=object)
    for k in ("fk", "st"):
        pool[f"live_{k}"] = pd.to_numeric(pd.Series([t[k] if t else None for t in ts], index=pool.index, dtype=object))
    return pool


def live_wetten(pool: pd.DataFrame) -> pd.DataFrame:
    """Abgerechnete Live-Tipps als Wetten für regel_auswertung (Nichtstarter erstattet, zählen nicht): fk_sieg = Festkurs beim
    Senden, stake = live_st, profit zum Festkurs mit 5 % Steuer, profit_toto zur Endquote ohne Steuer (ohne Endquote wie
    profit). Wie liveWetten im Dashboard."""
    zeilen = []
    if not pool.empty and "live" in pool:
        for _, r in pool[pool["live"].notna() & pool["settled"].astype(bool)].sort_values(["date", "race_id", "no"]).iterrows():
            if bool(r.get("nr")):
                continue
            toto = None if pd.isna(r["toto_end"]) else float(r["toto_end"])
            a, b = _claude_gewinn(float(r["live_st"]), float(r["live_fk"]), bool(r["won"]), toto, _teiler(r))
            zeilen.append({"date": r["date"], "race_id": r["race_id"], "no": int(r["no"]), "live": r["live"],
                           "fk_sieg": float(r["live_fk"]), "won": bool(r["won"]), "placed": bool(r["placed"]),
                           "toto_end": toto, "stake": float(r["live_st"]), "profit": a, "profit_toto": b})
    return pd.DataFrame(zeilen, columns=["date", "race_id", "no", "live", "fk_sieg", "won", "placed", "toto_end", "stake",
                                         "profit", "profit_toto"])


def _name(x) -> str:
    return " ".join(unicodedata.normalize("NFKD", str(x or "")).encode("ascii", "ignore").decode().upper().split())


def vergleich_erster(r: dict) -> Optional[int]:
    """Nummer des Kandidaten, den Claude im Rennvergleich vorne sieht: der erste Name in „A > B > C – Maßstäbe …“,
    sonst (kein Vergleich, Name nicht zuzuordnen) der erste Kandidat der Liste. Ohne Kandidaten: None."""
    ks = r.get("kandidaten") or []
    if not ks:
        return None
    kopf = re.split(r"\s[–—-]\s|\s*[;:(]", str(r.get("vergleich") or ""), maxsplit=1)[0]
    erster = _name(kopf.split(">")[0])
    for k in ks:
        if erster and _name(k.get("horse")) == erster:
            return int(k["no"])
    for k in ks:                                                # Name mit Zusatz (z. B. Land „GB“)
        n = _name(k.get("horse"))
        if erster and n and (erster.startswith(n + " ") or n.startswith(erster + " ")):
            return int(k["no"])
    return int(ks[0]["no"])
CLAUDE_STAKING = ("level50", "kelly8", "kelly4", "kelly2", "kelly1")   # Einsatz-Varianten der Claude-Tipps (BET = Hälfte)


def claude_spalten(pool: pd.DataFrame, rennen: dict[str, dict]) -> pd.DataFrame:
    """Urteile der Durchgänge (durchgang.je_rennen) als Spalten: claude (wette/klein/nein), claude_einh (Einheiten),
    claude_fk (Festkurs beim Durchgang), claude_mq (Mindestquote). Starter ohne Urteil: leer."""
    je = {(str(rid), int(k["no"])): k for rid, r in rennen.items() for k in r.get("kandidaten") or []}
    ks = [je.get((str(r), int(n))) for r, n in zip(pool["race_id"], pool["no"])]
    pool = pool.copy()
    pool["claude"] = [k["urteil"] if k else None for k in ks]
    pool["claude_einh"] = pd.to_numeric(pd.Series([k["einheiten"] if k else None for k in ks], index=pool.index, dtype=object))
    pool["claude_fk"] = pd.to_numeric(pd.Series([k.get("fk") if k else None for k in ks], index=pool.index, dtype=object))
    pool["claude_mq"] = pd.to_numeric(pd.Series([k.get("mq") if k else None for k in ks], index=pool.index, dtype=object))
    v1 = {(str(rid), vergleich_erster(r)) for rid, r in rennen.items()}
    pool["claude_v1"] = [(str(r), int(n)) in v1 for r, n in zip(pool["race_id"], pool["no"])]
    return pool


def _v1_extra(pool: pd.DataFrame) -> pd.Series:
    """Vergleich 1, den Claude nicht selbst als NAP/BET gewettet hat (Zusatzwette der Strategie „Claude + Vergleich
    1“, unabhängig von NAP/BET anderer Pferde im Rennen)."""
    if pool.empty or "claude_v1" not in pool:
        return pd.Series(False, index=pool.index)
    return pool["claude_v1"].fillna(False).astype(bool) & ~pool["claude"].isin(CLAUDE_TIPPS)


def _claude_gewinn(einsatz: float, fk: float, won: bool, toto: Optional[float],
                   teiler: float = 1.0) -> tuple[float, float]:
    """(Gewinn zum Festkurs nach 5 % Steuer – bei Dead Heat Festkurs ÷ teiler –, Gewinn zum Toto ohne Steuer; ohne
    Toto-Endquote: Festkurs)."""
    g_fk, _ = _bein(einsatz, fk, won, teiler)
    if toto is None or not toto > 1:
        return g_fk, g_fk
    return g_fk, round_half_up(einsatz * (toto - 1) if won else -einsatz, 2)


def claude_einsatz(bank: float, r, variant: str, faktor: Optional[float] = None) -> float:
    """Einsatz eines Claude-Tipps in Euro: volle Wette nach der Variante (level50 = 50 €, Kelly mit der Modell-Chance
    der Karte und dem Festkurs beim Durchgang), mal Einheiten (NAP 1, BET ½; faktor überschreibt)."""
    if faktor is not None:
        e = faktor
    else:
        e = float(r["claude_einh"]) if r["claude_einh"] > 0 else V1_EINH   # „nein“ (0 Einheiten) nur als Vergleich 1
    return einsatz(bank, float(r["p"]), float(r["claude_fk"]), StakingConfig(variant, wettart="sieg"), faktor=e,
                   nap=e >= 1)


def claude_auswertung(pool: pd.DataFrame, variant: str = "level50", wettart: str = "sieg",
                      bank: float = START_BANK) -> list[dict]:
    """Claude-Tipps getrennt nach NAP und BET, dazu die abgelehnten Kandidaten (Urteil „nein“, gerechnet als volle
    Wette) und „Vergleich 1“ (im Rennvergleich vorn, selbst kein NAP/BET, ½ Einheit). Einsatz je Wette wie claude_einsatz aus der festen Bank `bank` (ohne Zinseszins, damit die Gruppen
    vergleichbar sind); wettart "ew": dazu ein Platzbein mit gleichem Einsatz zum Platz-Festkurs der Karte. Nur
    abgerechnete Rennen, Nichtstarter erstattet. Je Gruppe: n, Siege, Einsatz (€), Gewinn und ROI zum Festkurs
    (5 % Steuer) und „Toto“ (Siegbein zur Toto-Endquote ohne Steuer, Platzbein wie beim Festkurs)."""
    gruppen = [("NAP", "wette", None), ("BET", "klein", None), ("Abgelehnt", "nein", 1.0),
               ("Vergleich 1", "v1", V1_EINH)]
    out = []
    for name, urteil, fest in gruppen:
        n = siege = 0
        einsatz = g_fk = g_toto = 0.0
        if not pool.empty and "claude" in pool:
            wahl = _v1_extra(pool) if urteil == "v1" else pool["claude"] == urteil
            rs = pool[wahl & pool["settled"].astype(bool)]
            for _, r in rs.sort_values(["date", "race_id", "no"]).iterrows():
                if bool(r.get("nr")) or pd.isna(r["claude_fk"]):
                    continue
                e = claude_einsatz(bank, r, variant, fest)
                if e <= 0:
                    continue
                toto = None if pd.isna(r["toto_end"]) else float(r["toto_end"])
                a, b = _claude_gewinn(e, float(r["claude_fk"]), bool(r["won"]), toto, _teiler(r))
                q_p = None if wettart != "ew" or pd.isna(r["fk_platz"]) else float(r["fk_platz"])
                g_p, _ = _bein(e, q_p, bool(r["placed"]))
                n += 1
                siege += int(bool(r["won"]))
                einsatz += e + (e if q_p is not None else 0.0)
                g_fk += a + g_p
                g_toto += b + g_p
        out.append({"gruppe": name, "n": n, "siege": siege, "einsatz": einsatz,
                    "gewinn_fk": round_half_up(g_fk, 2), "roi_fk": g_fk / einsatz if einsatz else None,
                    "gewinn_toto": round_half_up(g_toto, 2), "roi_toto": g_toto / einsatz if einsatz else None})
    return out


def _hat_endquote(pfad: Path) -> bool:
    """Ist das Parquet eine pmu_runners-Datei (Spalten race_id, saddle_no, odds_final)?"""
    try:
        import pyarrow.parquet as pq
        namen = set(pq.read_schema(pfad).names)
    except Exception:
        return False
    return {"race_id", "saddle_no", "odds_final"} <= namen


def _hat_einlauf(pfad: Path) -> bool:
    """Ist das Parquet eine pmu_races-Datei (Spalten race_id und finish_order)?"""
    try:
        import pyarrow.parquet as pq
        namen = set(pq.read_schema(pfad).names)
    except Exception:
        return False
    return {"race_id", "finish_order"} <= namen


def load_folder(ordner: str | Path, ergebnis_ordner: str | Path | None = None,
                cache: str | Path | None = None, ab: str | None = START_DATUM,
                bis: str | None = None, starter_ordner: str | Path | None = None,
                einlauf_lambda=None) -> pd.DataFrame:
    """Alle Renntage eines Ordners laden (rekursiv), gepaart über das Datum.

    ``ergebnis_ordner``: wo die pmu_races-Parquets liegen (Vorgabe: ``ordner``).
    ``starter_ordner``: pmu_runners-Parquets mit der Toto-Endquote (Vorgabe: Nachbarordner ``pmu_runners`` des
    Ergebnisordners, sonst der Ergebnisordner selbst).
    ``ab``/``bis``: Zeitraum als YYYYMMDD (Vorgabe: ab ``START_DATUM``, ``None`` = alle).
    ``einlauf_lambda``: Exponenten des Einlauf-Modells für die Platzchance aller Tage (einlauf.laden(BASE)["modell"]);
    None = bisherige Vorgabe.

    Karte: ``racecard_YYYYMMDD_daten.json.gz``, sonst ``…_daten.json``, sonst ``racecard_YYYYMMDD.html``;
    Ergebnis: ``*YYYYMMDD*.parquet`` (bei mehreren gewinnt eines in einem Ordner
    ``pmu_races``). Fehlt das Ergebnis eines Tages, gibt es eine Warnung und der
    Tag bleibt offen. Mit ``cache`` wird der Pool zusätzlich als Parquet gespeichert.
    """
    ordner = Path(ordner)
    im_zeitraum = set(karte.tage(ordner, ab, bis, rekursiv=True))
    ersatz = {d: q for d, q in karte.quellen(ordner, rekursiv=True).items() if d in im_zeitraum}   # beste zuerst
    jsons = {d: q[0] for d, q in ersatz.items()}
    heute = pd.Timestamp.now().strftime("%Y%m%d")
    parquets = {}
    erg_ordner = Path(ergebnis_ordner) if ergebnis_ordner is not None else ordner
    for p in sorted(erg_ordner.rglob("*.parquet"), key=lambda q: "pmu_races" not in q.parts):
        d = _datum_aus_name(p)
        if (d and d in jsons and d not in parquets and _hat_einlauf(p)
                and (cache is None or p.resolve() != Path(cache).resolve())):
            parquets[d] = p
    if starter_ordner is None:
        nachbar = erg_ordner.parent / "pmu_runners"
        starter_ordner = nachbar if nachbar.is_dir() else erg_ordner
    starter = {}
    for p in sorted(Path(starter_ordner).rglob("*.parquet"), key=lambda q: "pmu_runners" not in q.parts):
        d = _datum_aus_name(p)
        if d and d in jsons and d not in starter and _hat_endquote(p):
            starter[d] = p
    teile = []
    for d in sorted(jsons):
        if d not in parquets and d < heute:
            warnings.warn(f"{d}: kein Ergebnis-Parquet – Tag bleibt offen", stacklevel=2)
        tag = None
        for quelle in ersatz[d]:
            try:
                tag = load_day(quelle, parquets.get(d), starter.get(d), einlauf_lambda=einlauf_lambda)
                break
            except karte.LESEFEHLER as e:          # z. B. beschädigte .gz (BadGzipFile, CRC) – nicht alles kippen
                warnings.warn(f"{d}: Karte {quelle.name} nicht lesbar ({type(e).__name__}: {e})", stacklevel=2)
        if tag is None:
            warnings.warn(f"{d}: keine lesbare Karte – Tag ausgelassen", stacklevel=2)
            continue
        if d in parquets and d < heute and not tag.empty and not tag["settled"].all():
            offen = tag.loc[~tag["settled"], "race"].unique()
            warnings.warn(f"{d}: kein Einlauf für {', '.join(offen)}", stacklevel=2)
        teile.append(tag)
    pool = pd.concat(teile, ignore_index=True) if teile else _leerer_pool()
    if cache is not None:
        pool.to_parquet(cache, index=False)
    return pool


# ---------------------------------------------------------------- Simulation

@dataclass
class FilterConfig:
    """Auswahl der Wetten.

    minw: Mindest-Wert (0–1,5); mode: genau einer von "max" (faire Quote < X), "rank" (rank_pct ≥ X),
    "rel" (rel ≥ X) oder "none"; top: "beides", "ja" (nur Top-Wert) oder "nein";
    min_kelly: nur Starter mit Kelly-Anteil Wert ÷ (Festkurs − 1) ≥ min_kelly (0 = ohne Schwelle);
    max_rang: nur Starter, die das Modell im Rennen höchstens auf diesem Rang sieht (Modell-Rang nach power.p wie in
    der Karte und beim Wett-Agenten; fehlt er, Rang der fairen Quote; 0 = alle);
    top_kelly_rennen / top_wert_rennen: nur der Starter mit dem höchsten Kelly-Anteil bzw. Wert seines Rennens,
    verglichen mit allen Startern des Rennens (Gleichstand: alle);
    je_veranstaltung: danach nur die so vielen Starter je Veranstaltung (Tag + Reunion) mit dem höchsten
    Kelly-Anteil (0 = alle); eins_je_rennen: davor nur der beste je Rennen, gemessen nach je_rennen_nach
    ("kelly", "wert", "vf" oder "mrang"; Gleichstand: höherer Kelly-Anteil, dann Rennen und Nummer);
    chance: "karte" (faire Quote der Karte), "karte_schatten_tage" (dieselbe, nur Tage mit Schattenversion) oder
    "schatten" (Schattenversion: faire Quote mit Prognose-Schicht).
    Faire Quote = die der Karte (Power-Mischung; Karten mit Morgenquote: Power-Mischung ohne sie, sieg_blind).
    """
    minw: float = 0.5
    mode: str = "max"
    mode_value: float = 10.0
    top: str = "beides"
    je_veranstaltung: int = 0
    eins_je_rennen: bool = False
    je_rennen_nach: str = "kelly"   # Maß für eins_je_rennen: kelly, wert (Value), vf (Value-Faktor), mrang (Modell-Rang)
    grenzrang_kelly: bool = False   # mit max_rang: Rang = max_rang nur mit dem höchsten Kelly-Anteil der gefilterten im Rennen
    min_kelly: float = 0.0
    chance: str = "karte"
    max_rang: int = 0           # nur Starter mit Modell-Rang (power.p, sonst Rang der fairen Quote) ≤ max_rang; 0 = alle
    fk_min: float = 0.0         # nur Starter mit Sieg-Festkurs ≥ fk_min (0 = ohne Untergrenze)
    fk_max: float = 0.0         # … und ≤ fk_max (0 = ohne Obergrenze)
    fk_rang_min: float = 0.0    # nur Starter mit relativem Festkurs-Rang (0 = Favorit … 1 = längster Kurs) ≥ fk_rang_min
    fk_rang_max: float = 1.0    # … und ≤ fk_rang_max
    mr_rang_min: float = 0.0    # nur Starter mit relativem Modell-Rang (0 = Modell-Favorit … 1 = letzter) ≥ mr_rang_min
    mr_rang_max: float = 1.0    # … und ≤ mr_rang_max
    fkt_klassen: tuple = (True, True, True, True, True)   # Klassen der Abweichung FK ↔ Toto (FKT_KLASSEN); alle = aus
    min_faktor: float = 0.0     # nur Starter mit Value-Faktor der Karte ≥ min_faktor (0 = ohne; Karten ohne Faktor fallen raus)
    top_kelly_rennen: bool = False   # nur der Starter mit dem höchsten Kelly-Anteil seines Rennens (aller Starter)
    top_wert_rennen: bool = False    # nur der Starter mit dem höchsten Wert (Value) seines Rennens (aller Starter)
    n_min: int = 0              # nur Rennen mit mindestens so vielen Startern (0 = ohne Untergrenze)
    n_max: int = 0              # … und höchstens so vielen (0 = ohne Obergrenze)
    rennarten: tuple | None = None      # nur diese Rennarten (rennart); None = alle, Rennen ohne Rennart nur bei None
    altersklassen: tuple | None = None  # nur diese Altersklassen (2yo, 3yo, 3yo+, 4yo+); None = alle
    claude: bool = False        # Strategie Claude-Tipps: nur NAP/BET der Durchgänge, alle übrigen Filter ohne Wirkung
    claude_v1: bool = False     # mit claude: dazu je Rennen das Pferd vorn im Rennvergleich, wenn kein NAP/BET (½ Einheit)
    regeln: tuple = ()          # nur Tipps dieser Klassen (REGEL_TEILE, Spalte klasse; wettregel.regeln: teile je Regel);
                                # leer = ohne Regel. Die übrigen Filter schränken zusätzlich ein

    def __post_init__(self) -> None:
        if self.chance not in CHANCEN:
            raise ValueError(f"chance muss einer von {CHANCEN} sein")
        if self.mode not in MODI:
            raise ValueError(f"mode muss einer von {MODI} sein")
        if self.top not in TOP_WAHL:
            raise ValueError(f"top muss einer von {TOP_WAHL} sein")
        if set(self.regeln) - set(REGEL_TEILE):
            raise ValueError(f"regeln: nur {REGEL_TEILE}")


@dataclass
class StakingConfig:
    """Einsatz-Variante: kelly8/kelly4/kelly2/kelly1, level10 (10 €) oder level1p (1 %).
    wettart: "ew" = each-way (Sieg- und Platzbein mit gleichem Einsatz) oder "sieg" = nur Siegwette."""
    variant: str = "kelly4"
    start_bank: float = START_BANK
    wettart: str = "ew"

    def __post_init__(self) -> None:
        if self.variant not in VARIANTEN:
            raise ValueError(f"variant muss einer von {VARIANTEN} sein")
        if self.wettart not in WETTARTEN:
            raise ValueError(f"wettart muss einer von {WETTARTEN} sein")


@dataclass
class SimResult:
    """Ergebnis: Wetten, Tagesverlauf und Kennzahlen (gesamt, ``kpi['tage']`` je Tag)."""
    bets_df: pd.DataFrame
    days_df: pd.DataFrame
    kpi_dict: dict = field(default_factory=dict)
    modell_toto: list = field(default_factory=list)       # „Modell → Toto“ je Renntag (kumuliert)


def auswahl(pool: pd.DataFrame, f: FilterConfig) -> pd.DataFrame:
    """Gefilterte Zeilen des Pools (ohne Rücksicht auf Ergebnis)."""
    if pool.empty:
        return pool.copy()
    if f.claude:
        if "claude" not in pool:
            return pool.iloc[0:0].copy()
        m = pool["claude"].isin(CLAUDE_TIPPS)
        return pool[m | _v1_extra(pool)].copy() if f.claude_v1 else pool[m].copy()
    if f.regeln:
        pool = regel_spalten(pool, f.regeln)
    w = pool["wert"].astype(float)
    ok = (w > TOL) & (w >= f.minw - TOL)
    if f.regeln:
        ok &= pool["klasse"].notna()
    x = f.mode_value
    if f.mode == "max":
        ok &= pool["fair"] < x - TOL
    elif f.mode == "rank":
        ok &= pool["rank_pct"] >= x - TOL
    elif f.mode == "rel":
        ok &= pool["rel"] >= x - TOL
    if f.top == "ja":
        ok &= pool["is_top"] == 1
    elif f.top == "nein":
        ok &= pool["is_top"] == 0
    if f.min_kelly:
        ok &= kelly_anteil(pool) >= f.min_kelly - TOL
    if f.max_rang:
        rg = pd.to_numeric(pool["rank_fq"], errors="coerce")
        if "mrang" in pool:
            rg = pd.to_numeric(pool["mrang"], errors="coerce").fillna(rg)
        ok &= rg <= f.max_rang
    fk = pd.to_numeric(pool["fk_sieg"], errors="coerce")
    if f.fk_min:
        ok &= fk >= f.fk_min - TOL
    if f.fk_max:
        ok &= fk <= f.fk_max + TOL
    if f.fk_rang_min > 0 or f.fk_rang_max < 1:
        rk = pd.to_numeric(pool["fk_rk"], errors="coerce") if "fk_rk" in pool else pd.Series(np.nan, index=pool.index)
        ok &= (rk >= f.fk_rang_min - TOL) & (rk <= f.fk_rang_max + TOL)
    if f.mr_rang_min > 0 or f.mr_rang_max < 1:
        mk = pd.to_numeric(pool["mrang_rk"], errors="coerce") if "mrang_rk" in pool else pd.Series(np.nan, index=pool.index)
        ok &= (mk >= f.mr_rang_min - TOL) & (mk <= f.mr_rang_max + TOL)
    if not all(f.fkt_klassen):
        zz = pd.to_numeric(pool["fkt_z"], errors="coerce") if "fkt_z" in pool else pd.Series(np.nan, index=pool.index)
        kl = zz.map(fkt_klasse)
        ok &= kl.map(lambda k: k is not None and not pd.isna(k) and bool(f.fkt_klassen[int(k)]))
    if f.min_faktor:
        vf = pd.to_numeric(pool["vf"], errors="coerce") if "vf" in pool else pd.Series(np.nan, index=pool.index)
        ok &= vf >= f.min_faktor - TOL
    if f.n_min or f.n_max:                                         # Starter im Rennen von … bis
        n_ = pd.to_numeric(pool["n"], errors="coerce")
        if f.n_min:
            ok &= n_ >= f.n_min
        if f.n_max:
            ok &= n_ <= f.n_max
    for spalte, erlaubt in (("rennart", f.rennarten), ("alter_kl", f.altersklassen)):
        if erlaubt is not None:                                    # Mehrfachauswahl; fehlt der Wert: heraus
            ok &= (pool[spalte] if spalte in pool else pd.Series(None, index=pool.index)).isin(list(erlaubt))
    if f.top_kelly_rennen:
        ok &= _bester_im_rennen(pool, kelly_anteil(pool))
    if f.top_wert_rennen:
        ok &= _bester_im_rennen(pool, pool["wert"].astype(float))
    p = pool[ok]
    if f.grenzrang_kelly and f.max_rang:
        p = _grenzrang_kelly(p, f.max_rang)
    return beste_je_veranstaltung(p, f.je_veranstaltung, f.eins_je_rennen, f.je_rennen_nach)


REGEL_TEILE = ("A", "B", "Gold", "C", "C-Test", "Alt", "Rang 1")   # Klassen, in dieser Reihenfolge vergeben


def regel_spalten(pool: pd.DataFrame, regeln: tuple = ("A", "B")) -> pd.DataFrame:
    """Pool mit den Spalten klasse (erste der gewünschten Klassen, die auf das Pferd passt, sonst None) und anteil
    (Value-Anteil des Rennens, Regel A/B). Klassen (REGEL_TEILE): A/B (wettregel.ab_rennen), Gold (gold_waehlen), C bis Modell-Rang
    relativ c.rang_rel_max und C-Test darüber (top_vf_waehlen), Alt und Rang 1 (alt_rennen); Gold und C nur, was nicht schon
    A/B ist, wie beim Wett-Agenten. Parameter: wettregel.regel_parameter. Das Rennen sehen alle Zeilen des Pools (auch
    Nichtstarter laut Ergebnis: entschieden wird vor dem Rennen); Pferde ohne Zeile zählen als ohne Value. Starter = n der
    Karte. Wie regelZeilen im Dashboard."""
    p = pool.copy()
    p["klasse"], p["anteil"] = pd.Series(None, index=p.index, dtype=object), np.nan
    if p.empty:
        return p
    P = wettregel.regel_parameter()
    ab, alt = wettregel.RegelAB(**P["ab"]), P["alt"] and wettregel.Regel(**P["alt"])
    spalte = lambda s: (pd.to_numeric(p[s], errors="coerce") if s in p else pd.Series(np.nan, index=p.index)).to_numpy(dtype=float)
    rg, w, vf, fk, rel, ns = _modell_rang(p).to_numpy(), spalte("wert"), spalte("vf"), spalte("fk_sieg"), spalte("mrang_rk"), spalte("n")
    nos = p["no"].to_numpy()
    zahl = lambda x: None if x is None or np.isnan(x) else float(x)
    klasse, anteil = [None] * len(p), [np.nan] * len(p)
    for idx in p.groupby("race_id", sort=False).indices.values():
        st = [{"no": int(nos[i]), "mrang": None if np.isnan(rg[i]) else int(rg[i]), "rel": zahl(rel[i]), "wert": zahl(w[i]),
               "vf": zahl(vf[i]), "kelly": zahl(w[i] / (fk[i] - 1)) if fk[i] > 1 else None} for i in idx]
        n = int(ns[idx[0]])
        teile = {no: [g["klasse"]] for no, g in wettregel.ab_rennen(st, n, ab).items()}
        mit_value = [s for s in st if s["mrang"] is not None and s["kelly"] is not None and s["wert"] > wettregel.WTOL]
        g = P["gold"] and wettregel.gold_waehlen(mit_value, P["gold"]["vf_min"], P["gold"]["rang_rel_max"])
        c = P["c"] and wettregel.top_vf_waehlen(mit_value, P["c"]["vf_min"])
        zusatz = [(g, "Gold")] if g else []
        if c:
            zusatz.append((c, "C" if c["rel"] is not None and c["rel"] <= P["c"]["rang_rel_max"] + wettregel.WTOL else "C-Test"))
        for s, name in [(s, name) for s, name in zusatz if s["no"] not in teile]:
            teile.setdefault(s["no"], []).append(name)
        for no, name in (wettregel.alt_rennen(mit_value, alt) if alt else {}).items():
            teile.setdefault(no, []).append(name)
        a = sum(1 for s in st if (s["mrang"] or 0) >= 4 and s["wert"] is not None and s["wert"] > wettregel.WTOL) / max(n - 3, 1)
        for i in idx:
            anteil[i] = a
            klasse[i] = next((k for k in REGEL_TEILE if k in regeln and k in teile.get(int(nos[i]), ())), None)
    p["klasse"], p["anteil"] = pd.Series(klasse, index=p.index, dtype=object), anteil
    return p


def regel_auswertung(bets: pd.DataFrame, start_bank: float = START_BANK) -> dict:
    """Kennzahlen der Wetten einer Regel (Tabelle „Regeln“): n, siege, trefferquote, platzquote, gewinn, einsatz, roi,
    roi_ohne_top3 (ohne die 3 Wetten mit dem größten Gewinn), wochen_plus/wochen (ISO-Wochen mit Gewinn > 0 / mit
    Wetten), rueckgang (größter Rückgang der Bank start_bank + kumulierter Gewinn, € und Anteil am Höchststand),
    fk_mittel, toto_mittel (Ø Toto-Endquote, wo vorhanden). Wie regelAuswertung im Dashboard."""
    n = int(len(bets))
    if not n:
        return {"n": 0, **dict.fromkeys(("siege", "trefferquote", "platzquote", "gewinn", "einsatz", "roi", "roi_ohne_top3",
                                         "wochen_plus", "wochen", "rueckgang", "rueckgang_anteil", "fk_mittel", "toto_mittel"))}
    g = bets.sort_values(["date", "race_id", "no"], kind="stable")
    pr, sk = g["profit"].astype(float).to_numpy(), g["stake"].astype(float).to_numpy()
    rest = np.ones(n, dtype=bool)
    rest[np.argsort(-pr, kind="stable")[:3]] = False
    wk = pd.Series(pr).groupby([isoweek(d) for d in g["date"]]).sum()
    bank = start_bank + np.concatenate([[0.0], np.cumsum(pr)])
    hoch = np.maximum.accumulate(bank)
    i = int(np.argmax(hoch - bank >= (hoch - bank).max() - 1e-9))         # Gleichstand: der erste
    toto = pd.to_numeric(g["toto_end"], errors="coerce").dropna()
    return {"n": n, "siege": int(g["won"].sum()), "trefferquote": float(g["won"].sum()) / n,
            "platzquote": float(g["placed"].sum()) / n, "gewinn": round_half_up(float(pr.sum()), 2),
            "einsatz": float(sk.sum()), "roi": _quote(float(pr.sum()), float(sk.sum())),
            "roi_ohne_top3": _quote(float(pr[rest].sum()), float(sk[rest].sum())),
            "wochen_plus": int((wk > 1e-9).sum()), "wochen": int(len(wk)),
            "rueckgang": round_half_up(float(hoch[i] - bank[i]), 2),
            "rueckgang_anteil": float((hoch[i] - bank[i]) / hoch[i]) if hoch[i] > 0 else None,
            "fk_mittel": float(g["fk_sieg"].astype(float).mean()),
            "toto_mittel": float(toto.mean()) if len(toto) else None}


def isoweek(d: str) -> str:
    """ISO-Woche zu JJJJMMTT als „JJJJ-Www“ (wie isoWoche im Dashboard)."""
    j, w, _ = pd.Timestamp(str(d)).isocalendar()
    return f"{j}-W{w:02d}"


def _modell_rang(pool: pd.DataFrame) -> pd.Series:
    """Modell-Rang (mrang, sonst Rang der fairen Quote)."""
    rg = pd.to_numeric(pool["rank_fq"], errors="coerce")
    if "mrang" in pool:
        rg = pd.to_numeric(pool["mrang"], errors="coerce").fillna(rg)
    return rg


def _grenzrang_kelly(pool: pd.DataFrame, max_rang: int) -> pd.DataFrame:
    """Starter mit Modell-Rang = max_rang (bzw. darüber) nur, wenn sie unter den Zeilen ihres Rennens den höchsten
    Kelly-Anteil haben (Gleichstand: kleinere Nummer); bessere Ränge bleiben alle. Wie grenzrangKelly im Dashboard
    und die MODELL-Tipps des Wett-Agenten (Rang 1–2 immer, Rang 3 nur mit dem höchsten Kelly)."""
    if pool.empty:
        return pool
    k = kelly_anteil(pool).replace([np.inf, -np.inf], np.nan).fillna(-np.inf).to_numpy()
    nos, rids = pool["no"].to_numpy(), pool["race_id"].to_numpy()
    best: dict = {}
    for i, rid in enumerate(rids):
        b = best.get(rid)
        if b is None or k[i] > k[b] + 1e-12 or (abs(k[i] - k[b]) <= 1e-12 and nos[i] < nos[b]):
            best[rid] = i
    bester = np.zeros(len(pool), dtype=bool)
    bester[list(best.values())] = True
    return pool[(_modell_rang(pool) < max_rang).to_numpy() | bester]


def _bester_im_rennen(pool: pd.DataFrame, s: pd.Series) -> pd.Series:
    """True, wo s das Maximum seines Rennens ist (Nichtstarter zählen nicht mit; Gleichstand: alle)."""
    s = s.where(~pool["nr"].fillna(False).astype(bool)) if "nr" in pool else s
    return s >= s.groupby(pool["race_id"]).transform("max") - 1e-12


def kelly_anteil(pool: pd.DataFrame) -> pd.Series:
    """Kelly-Anteil der Siegwette: Wert ÷ (Festkurs − 1) = (p · FK − 1) ÷ (FK − 1)."""
    return pool["wert"].astype(float) / (pool["fk_sieg"].astype(float) - 1)


def _je_rennen_mass(pool: pd.DataFrame, nach: str) -> pd.Series:
    """Maß für „höchstens 1 je Rennen“, größer = besser (wie JE_RENNEN_NACH im Dashboard); fehlt der Wert: −∞."""
    zahl = lambda s: pd.to_numeric(s, errors="coerce").astype(float)
    if nach == "wert":
        m = zahl(pool["wert"])
    elif nach == "vf":
        m = zahl(pool["vf"]) if "vf" in pool else pd.Series(np.nan, index=pool.index)
    elif nach == "mrang":
        rg = zahl(pool["rank_fq"])
        if "mrang" in pool:
            rg = zahl(pool["mrang"]).fillna(rg)
        m = -rg
    else:
        m = kelly_anteil(pool)
    return m.replace([np.inf, -np.inf], np.nan).fillna(-np.inf)


def beste_je_veranstaltung(pool: pd.DataFrame, n: int, eins_je_rennen: bool = False,
                           je_rennen_nach: str = "kelly") -> pd.DataFrame:
    """Je Veranstaltung (Tag + Reunion) die n Starter mit dem höchsten Kelly-Anteil (Gleichstand: Rennen, Nummer);
    mit eins_je_rennen davor nur der beste je Rennen nach je_rennen_nach ("kelly", "wert", "vf", "mrang";
    Gleichstand: Reihenfolge nach Kelly-Anteil). n = 0 und ohne eins_je_rennen: unverändert."""
    if pool.empty or (not n and not eins_je_rennen):
        return pool.copy()
    p = pool.assign(_k=kelly_anteil(pool), _v=pool["date"].astype(str) + pool["race"].astype(str).str.extract(
        r"^(R\d+)", expand=False).fillna(""))
    p = p.sort_values(["_k", "race_id", "no"], ascending=[False, True, True], kind="stable")
    if eins_je_rennen:
        m = _je_rennen_mass(p, je_rennen_nach).to_numpy()
        best: dict = {}
        for i, rid in enumerate(p["race_id"].to_numpy()):
            b = best.get(rid)
            if b is None or m[i] > m[b] + 1e-12:
                best[rid] = i
        p = p.iloc[sorted(best.values())]
    if n:
        p = p.groupby("_v", sort=False).head(int(n))
    return p.drop(columns=["_k", "_v"])


def tipps_setzen(daten: dict, n: int | None = None, min_wert: float = TIPP_MIN_WERT) -> int:
    """Tipps der Karte: je Veranstaltung die Starter nach Kelly-Anteil geordnet (höchstens einer je Rennen,
    Wert ≥ min_wert, mit Festkurs Sieg) – gleiche Rechnung wie das Dashboard. Schreibt je Starter power.tipp =
    {rang, von, kelly, wert, fk} (alte Tipps werden entfernt) und daten.tipp_regel. n = None: alle Kandidaten mit Rang
    (die Karte zeigt die mit Kelly-Anteil ≥ Schwelle, höchstens N je Veranstaltung – beides im Kopf wählbar, Vorgabe
    TIPP_MIN_KELLY und TIPP_N); sonst nur die ersten n. Rückgabe: Zahl."""
    datum = str(daten.get("date") or "").replace("-", "")
    rennen = daten.get("races") or {}
    rennen = list(rennen.values()) if isinstance(rennen, dict) else list(rennen)
    zeilen = []
    for rn in rennen:
        for x in rn.get("runners") or []:
            (x.get("power") or {}).pop("tipp", None)
        zeilen.extend(_pferde_rennen(rn, datum, ((daten.get("params") or {}).get("einlauf") or {}).get("modell")))
    daten["tipp_regel"] = {"je_veranstaltung": n or TIPP_N, "min_kelly": TIPP_MIN_KELLY, "min_wert": min_wert, "kelly": TIPP_KELLY, "eins_je_rennen": True}
    pool = pd.DataFrame(zeilen)
    if pool.empty:
        return 0
    pool = pool[pool["fk_sieg"].notna() & (pool["wert"] >= min_wert - TOL)]
    beste = beste_je_veranstaltung(pool, n or 0, True)
    if beste.empty:
        return 0
    beste = beste.assign(reunion=beste["race"].str.extract(r"^(R\d+)", expand=False), kelly=kelly_anteil(beste))
    beste["rang"] = beste.groupby("reunion").cumcount() + 1
    beste["von"] = beste.groupby("reunion")["no"].transform("size")
    je = {(str(z.race_id), int(z.no)): z for z in beste.itertuples()}
    for rn in rennen:
        for x in rn.get("runners") or []:
            z = je.get((str(rn.get("race_id")), int(x["no"]))) if x.get("no") is not None else None
            if z is not None:
                x["power"]["tipp"] = {"rang": int(z.rang), "von": int(z.von), "kelly": round(float(z.kelly), 5),
                                      "wert": round(float(z.wert), 4), "fk": float(z.fk_sieg)}
    return len(beste)


def einsatz(bank_start: float, p: float, fk: float, s: StakingConfig, faktor: float = 1.0, nap: bool = False,
            klasse: str | None = None) -> float:
    """Einsatz je Bein in ganzen Euro (kaufmännisch gerundet); faktor: Anteil der vollen Wette (BET = 0,5), vor dem
    Runden angewendet. Variante "agent": Formel des Wett-Agenten aus wettregel.einsatz (nap statt faktor); "ab":
    wie der Wett-Agent je nach Regel (wettregel.einsatz_ab mit klasse; ohne Klasse wie A; Alt und Rang 1: wettregel.einsatz)."""
    if s.variant == "agent" or s.variant == "ab" and klasse in ("Alt", "Rang 1"):
        return float(wettregel.einsatz(None if pd.isna(p) else float(p), float(fk), bank_start, nap=nap))
    if s.variant == "ab":
        return float(wettregel.einsatz_ab(None if pd.isna(p) else float(p), float(fk), bank_start,
                                          None if klasse is None or pd.isna(klasse) else str(klasse)))
    if s.variant == "level1":
        roh = 1.0
    elif s.variant == "level10":
        roh = 10.0
    elif s.variant == "level50":
        roh = 50.0
    elif s.variant == "level1p":
        roh = 0.01 * bank_start
    else:
        f = max(0.0, (p * fk - 1) / (fk - 1))
        roh = bank_start * KELLY[s.variant] * f
    return max(0.0, round_half_up(roh * faktor))


def _bein(stake: float, quote: Optional[float], treffer: bool, teiler: float = 1.0) -> tuple[float, float]:
    """(Gewinn nach Steuer, Steuer) eines Beins. teiler: Dead Heat um den Sieg – der Festkurs Sieg zählt nur
    quote ÷ teiler (zwei Sieger: halber Kurs); Platz-Beine immer mit teiler 1."""
    if quote is None or stake <= 0:
        return 0.0, 0.0
    steuer = STEUER * stake
    brutto = stake * (quote / max(teiler, 1.0) - 1) if treffer else -stake
    return round_half_up(brutto - steuer, 2), steuer


def _teiler(r) -> float:
    """Zahl der Sieger im Rennen (Dead Heat) – 1 ohne Angabe."""
    v = r.get("sieger_n") if hasattr(r, "get") else None
    return float(v) if v is not None and not pd.isna(v) and v >= 1 else 1.0


def simulate(pool: pd.DataFrame, filters: FilterConfig = None,
             staking: StakingConfig = None) -> SimResult:
    """Wetten chronologisch durchspielen; Einsätze aus der Bank zu Tagesbeginn."""
    filters = filters or FilterConfig()
    staking = staking or StakingConfig()
    pool = chance_waehlen(pool, "karte") if filters.claude else mit_wert(chance_waehlen(pool, filters.chance))
    sel = auswahl(pool, filters)
    if filters.claude and not sel.empty:   # Claude-Tipps: Sieg zum Festkurs beim Durchgang; Platzbein zum FK der Karte
        sel = sel[sel["claude_fk"].notna()].assign(fk_sieg=lambda d: d["claude_fk"].astype(float),
                                                     p_fk=lambda d: 1 / d["claude_fk"].astype(float))
    sel = sel[sel["settled"].astype(bool)] if not sel.empty else sel
    sel = sel.sort_values(["date", "race_id", "no"]) if not sel.empty else sel

    bank = staking.start_bank
    wetten, tage = [], []
    tage_alle = sorted(pool.loc[pool["settled"].astype(bool), "date"].unique()) if not pool.empty else []
    for tag in tage_alle:
        bank_start = bank
        gw_s = gw_p = 0.0
        n_tag = 0
        for _, r in sel[sel["date"] == tag].iterrows():
            if isinstance(r.get("nr"), (bool, np.bool_)) and r.get("nr"):   # Nichtstarter: Wette erstattet
                continue
            st = (claude_einsatz(bank_start, r, staking.variant) if filters.claude      # BET = Hälfte der vollen Wette
                  else einsatz(bank_start, r["p"], r["fk_sieg"], staking, klasse=r.get("klasse")))
            if st <= 0:
                continue
            fk_platz = None if pd.isna(r["fk_platz"]) else float(r["fk_platz"])
            q_platz = fk_platz if staking.wettart == "ew" else None   # nur Sieg: kein Platzbein
            g_s, t_s = _bein(st, float(r["fk_sieg"]), bool(r["won"]), _teiler(r))
            g_p, t_p = _bein(st, q_platz, bool(r["placed"]))
            st_p = st if q_platz is not None else 0.0
            gw_s += g_s
            gw_p += g_p
            n_tag += 1
            wetten.append({
                "date": tag, "race": r["race"], "race_id": r["race_id"], "course": r["course"],
                "no": int(r["no"]), "horse": r["horse"], "n": int(r["n"]),
                "fk_sieg": float(r["fk_sieg"]), "fk_platz": fk_platz,
                "cote_dec": r["cote_dec"], "p": r["p"], "fair": r["fair"],
                "wert": r["wert"], "rank_fq": int(r["rank_fq"]), "rank_pct": r["rank_pct"],
                "rel": r["rel"], "is_top": int(r["is_top"]),
                "pos": None if pd.isna(r["pos"]) else int(r["pos"]),
                "won": bool(r["won"]), "placed": bool(r["placed"]), "sieger_n": _teiler(r),
                "stake_win": st, "stake_place": st_p, "stake": st + st_p,
                "tax": round_half_up(t_s + t_p, 2),
                "profit_win": g_s, "profit_place": g_p,
                "profit": round_half_up(g_s + g_p, 2),
                "p_fk": r["p_fk"], "p_model": r["p_model"],
                "p_platz": r["p_platz"], "fair_platz": r["fair_platz"],
                "toto_end": None if pd.isna(r["toto_end"]) else float(r["toto_end"]),
                "fk_toto": None if pd.isna(r["fk_toto"]) else float(r["fk_toto"]),
                "kurs_rel": None if pd.isna(r["kurs_rel"]) else float(r["kurs_rel"]),
                "p_pq": r["p_pq"] if q_platz is not None else None,
                "bank_start": bank_start,
                "klasse": r.get("klasse") if isinstance(r.get("klasse"), str) else None,
                "anteil": None if pd.isna(r.get("anteil", np.nan)) else float(r["anteil"]),
            })
        bank = round_half_up(bank_start + gw_s + gw_p, 2)
        tage.append({"date": tag, "bank_start": bank_start, "bets": n_tag,
                     "profit_win": round_half_up(gw_s, 2), "profit_place": round_half_up(gw_p, 2),
                     "profit": round_half_up(gw_s + gw_p, 2), "bank": bank})

    bets = pd.DataFrame(wetten)
    days = pd.DataFrame(tage, columns=["date", "bank_start", "bets", "profit_win",
                                       "profit_place", "profit", "bank"])
    p_sim = pool[pool["date"].isin(days["date"])] if not pool.empty else pool        # Pool der simulierten Tage
    kpi = kpis(bets, days, staking.start_bank, p_sim, sel)
    kpi["tage"] = {
        t: kpis(bets[bets["date"] == t] if not bets.empty else bets,
                days[days["date"] == t], float(days.loc[days["date"] == t, "bank_start"].iloc[0]),
                p_sim[p_sim["date"] == t], sel[sel["date"] == t] if not sel.empty else sel)
        for t in days["date"]
    }
    return SimResult(bets, days, kpi, modell_toto_verlauf(sel))


def _quote(a: float, b: float) -> Optional[float]:
    return a / b if b else None


def kpis(bets: pd.DataFrame, days: pd.DataFrame, start_bank: float, pool: pd.DataFrame | None = None,
         sel: pd.DataFrame | None = None) -> dict:
    """Kennzahlen; bei 0 Wetten sind die Verhältniswerte None plus Hinweis. sel: abgerechnete Auswahl des Filters
    (unabhängig vom Einsatz) für „Modell → Toto“ und den Hinweis auf fehlende Toto-Endquoten."""
    bank = float(days["bank"].iloc[-1]) if len(days) else start_bank
    k: dict[str, Any] = {"days": int(len(days)), "bets": int(len(bets)),
                         "start_bank": start_bank, "bank": bank}
    if bets.empty:
        k.update({x: None for x in (
            "profit", "profit_win", "profit_place", "roi", "roi_win", "roi_place", "stake",
            "stake_win", "stake_place", "tax", "wins", "places", "strike_rate", "place_rate",
            "exp_wins_fk", "exp_wins_model", "exp_places_pq", "exp_places_model",
            "edge_win", "edge_place")})
        k["hinweis"] = HINWEIS_LEER
        k.update(kurs_kpis(bets, pool))
        k.update(_mt_kpis(sel))
        return k
    pw, pp = float(bets["profit_win"].sum()), float(bets["profit_place"].sum())
    sw, sp = float(bets["stake_win"].sum()), float(bets["stake_place"].sum())
    mit_platz = bets["stake_place"] > 0
    wins, places = int(bets["won"].sum()), int((bets["placed"] & mit_platz).sum())
    e_fk, e_mod = float(bets["p_fk"].sum()), float(bets["p_model"].sum())
    e_pq = float(bets.loc[mit_platz, "p_pq"].astype(float).sum())
    e_pm = float(bets.loc[mit_platz, "p_platz"].astype(float).sum())
    k.update({
        "profit": round_half_up(pw + pp, 2), "profit_win": round_half_up(pw, 2),
        "profit_place": round_half_up(pp, 2),
        "roi": _quote(pw + pp, sw + sp), "roi_win": _quote(pw, sw), "roi_place": _quote(pp, sp),
        "stake": sw + sp, "stake_win": sw, "stake_place": sp,
        "tax": round_half_up(float(bets["tax"].sum()), 2),
        "wins": wins, "places": places,
        "strike_rate": wins / len(bets), "place_rate": _quote(places, int(mit_platz.sum())),
        "exp_wins_fk": e_fk, "exp_wins_model": e_mod, "exp_places_pq": e_pq, "exp_places_model": e_pm,
        # Edge = Σ 1/faire Quote ÷ Σ 1/Festkurs (Modell gegen Markt, vor dem Rennen)
        "edge_win": _quote(e_mod, e_fk), "edge_place": _quote(e_pm, e_pq),
        "hinweis": "Stichprobe klein (< 30 Wetten)" if len(bets) < 30 else None,
    })
    k.update(kurs_kpis(bets, pool))
    k.update(_mt_kpis(sel))
    fehlt = k["toto_fehlt"]
    if fehlt:
        k["hinweis"] = " · ".join(x for x in (k["hinweis"], f"Toto-Endquote fehlt für {fehlt} Picks") if x)
    return k


def _mt_kpis(sel: pd.DataFrame | None) -> dict:
    """„Modell → Toto“ über die Auswahl des Filters und Zahl der Picks ohne Toto-Endquote."""
    if sel is None or sel.empty:
        return {**modell_toto(None), "toto_fehlt": 0}
    fehlt = int((pd.to_numeric(sel["toto_end"], errors="coerce").isna()).sum()) if "toto_end" in sel else 0
    return {**modell_toto(sel), "toto_fehlt": fehlt}


_KURS_LEER = {"kurs_n": 0, "kurs_gefallen": None, "clv": None, "clv_rel": None, "kurs_besser": None,
              "kurs_rel_se": None, "kurs_z": None}


def _kurs_reihe(df: pd.DataFrame) -> pd.DataFrame:
    """Zeilen mit Kursvergleich, zeitlich sortiert (Tag, Rennen, Startnummer – wie die Wetten)."""
    if df is None or df.empty or "kurs_rel" not in df:
        return pd.DataFrame(columns=["date", "race_id", "no", "kurs_rel"])
    m = df["kurs_rel"].notna() & (df["fk_toto"].notna() if "fk_toto" in df else True)
    return df[m].sort_values(["date", "race_id", "no"], kind="stable")


def _se(x: np.ndarray) -> Optional[float]:
    """Standardfehler des Mittelwerts (Stichproben-Streuung, ab 2 Werten)."""
    return float(np.std(x, ddof=1) / np.sqrt(len(x))) if len(x) >= 2 else None


def kurs_kpis(bets: pd.DataFrame, pool: pd.DataFrame | None = None) -> dict:
    """Kursbewegung der Picks bis zum Start (Festkurs gegen Toto-Endquote).
    kurs_gefallen: Anteil mit Endquote unter dem Festkurs; clv: Ø (geometrisch) Festkurs ÷ Endquote − 1;
    clv_rel: dasselbe gegen den Schnitt aller Starter des Rennens (> 0: Picks fallen stärker als das Feld);
    kurs_besser: Anteil der Picks, die stärker fallen als der Rennschnitt; kurs_rel_se: Standardfehler von
    Ø kurs_rel; kurs_z = Ø kurs_rel ÷ kurs_rel_se; pool_clv_rel: clv_rel aller abgerechneten Starter des Pools
    (Wert ≥ 0) derselben Tage, unabhängig vom Filter – zeigt, was die Auswahl darüber hinaus bringt."""
    pr = _kurs_reihe(pool[pool["settled"].astype(bool)] if pool is not None and len(pool) else None)
    k = dict(_KURS_LEER, pool_clv_rel=float(np.exp(pr["kurs_rel"].astype(float).mean()) - 1) if len(pr) else None)
    b = _kurs_reihe(bets)
    if b.empty:
        return k
    lv = np.log(b["fk_toto"].astype(float).to_numpy())
    rel = b["kurs_rel"].astype(float).to_numpy()
    se = _se(rel)
    k.update({"kurs_n": int(len(rel)), "kurs_gefallen": float((lv > 0).mean()),
              "clv": float(np.exp(lv.mean()) - 1), "clv_rel": float(np.exp(rel.mean()) - 1),
              "kurs_besser": float((rel > 0).mean()), "kurs_rel_se": se,
              "kurs_z": float(rel.mean() / se) if se else None})
    return k


def kurs_verlauf(bets: pd.DataFrame, pool: pd.DataFrame | None = None) -> pd.DataFrame:
    """Kursvorteil im Verlauf: je Wette mit Kursvergleich (zeitlich) der laufende Wert exp(Ø kurs_rel) − 1,
    das Band exp(Ø ± 1 Standardfehler) − 1 und derselbe laufende Wert für den Pool (abgerechnete Starter
    mit Wert ≥ 0 bis einschließlich dieser Wette in derselben Reihenfolge)."""
    b = _kurs_reihe(bets)
    spalten = ["n", "date", "race", "horse", "fk_sieg", "toto_end", "kurs_rel", "lauf", "lauf_lo", "lauf_hi",
               "pool_lauf"]
    if b.empty:
        return pd.DataFrame(columns=spalten)
    rel = b["kurs_rel"].astype(float).to_numpy()
    n = np.arange(1, len(rel) + 1)
    mittel = np.cumsum(rel) / n
    se = np.array([_se(rel[:i]) if i >= 2 else np.nan for i in n], dtype=float)
    pr = _kurs_reihe(pool[pool["settled"].astype(bool)] if pool is not None and len(pool) else None)
    pool_lauf = np.full(len(rel), np.nan)
    if len(pr):
        import bisect
        schl = list(zip(pr["date"].astype(str), pr["race_id"].astype(str), pr["no"].astype(int)))
        cum = np.cumsum(pr["kurs_rel"].astype(float).to_numpy())
        for i, key in enumerate(zip(b["date"].astype(str), b["race_id"].astype(str), b["no"].astype(int))):
            j = bisect.bisect_right(schl, key)
            if j:
                pool_lauf[i] = np.exp(cum[j - 1] / j) - 1
    return pd.DataFrame({"n": n, "date": b["date"].to_numpy(), "race": b["race"].to_numpy(),
                         "horse": b["horse"].to_numpy(), "fk_sieg": b["fk_sieg"].to_numpy(),
                         "toto_end": b["toto_end"].to_numpy(), "kurs_rel": rel, "lauf": np.exp(mittel) - 1,
                         "lauf_lo": np.exp(mittel - se) - 1, "lauf_hi": np.exp(mittel + se) - 1,
                         "pool_lauf": pool_lauf})


MT_MIN_N = 20      # „Modell → Toto“ erst ab so vielen Picks


def _inv(a: list[list[float]]) -> Optional[list[list[float]]]:
    """Kleine Matrix invertieren (Gauß-Jordan mit Pivotsuche); None bei (fast) singulärer Matrix.
    Gleicher Rechenweg wie im Dashboard (JS), damit beide dieselben Zahlen liefern."""
    k = len(a)
    m = [list(map(float, z)) + [1.0 if i == j else 0.0 for j in range(k)] for i, z in enumerate(a)]
    skala = max((abs(v) for z in a for v in z), default=0.0) or 1.0
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12 * skala:
            return None
        m[c], m[p] = m[p], m[c]
        d = m[c][c]
        m[c] = [v / d for v in m[c]]
        for r in range(k):
            if r != c and m[r][c] != 0.0:
                f = m[r][c]
                m[r] = [v - f * w for v, w in zip(m[r], m[c])]
    return [z[k:] for z in m]


def _ols_hc1(y: list[float], xs: list[list[float]]) -> Optional[dict]:
    """OLS y = a + Σ b_j·x_j mit zentrierten Werten (Achsenabschnitt herausgerechnet) und robustem Standardfehler
    HC1. Rückgabe: b und se je Regressor, n; None bei zu wenigen Zeilen oder singulärer Matrix."""
    n, k = len(y), len(xs)
    if n < MT_MIN_N or n <= k + 1:
        return None
    my = sum(y) / n
    mx = [sum(x) / n for x in xs]
    yc = [v - my for v in y]
    xc = [[v - m for v in x] for x, m in zip(xs, mx)]
    xtx = [[sum(a * b for a, b in zip(xc[i], xc[j])) for j in range(k)] for i in range(k)]
    inv = _inv(xtx)
    if inv is None:
        return None
    xty = [sum(a * b for a, b in zip(xc[i], yc)) for i in range(k)]
    b = [sum(inv[i][j] * xty[j] for j in range(k)) for i in range(k)]
    e = [yc[t] - sum(b[i] * xc[i][t] for i in range(k)) for t in range(n)]
    mitte = [[sum(xc[i][t] * xc[j][t] * e[t] * e[t] for t in range(n)) for j in range(k)] for i in range(k)]
    f = n / (n - k - 1)
    v = [[f * sum(inv[i][a] * mitte[a][c] * inv[c][j] for a in range(k) for c in range(k)) for j in range(k)]
         for i in range(k)]
    se = [v[i][i] ** 0.5 if v[i][i] > 0 else None for i in range(k)]
    return {"n": n, "b": b, "se": se}


def _mt_zeilen(rows: pd.DataFrame) -> pd.DataFrame:
    """Picks für „Modell → Toto“: Toto-Endquote, Festkurs und Power-Chance (sieg_blind) vorhanden."""
    if rows is None or rows.empty or "toto_end" not in rows:
        return pd.DataFrame(columns=["toto_end", "fk_sieg", "p_blind", "cote_dec"])
    pb = rows["p_blind"] if "p_blind" in rows else rows["p_model"]
    m = (pd.to_numeric(rows["toto_end"], errors="coerce") > 0) & (pd.to_numeric(rows["fk_sieg"], errors="coerce") > 0) \
        & (pd.to_numeric(pb, errors="coerce") > 0)
    out = rows[m].copy()
    out["p_blind"] = pd.to_numeric(pb[m], errors="coerce")
    return out


def modell_toto(rows: pd.DataFrame) -> dict:
    """Erklärt das Modell die Toto-Endquote bei festgehaltenem Festkurs?
    log(toto_end) = a + b1·log(fk_sieg) + b2·log(p_power) (OLS, t nach HC1); zweite Variante zusätzlich mit
    log(cote_dec) (Presse). b2 < 0: Pferde, die Power bei gleichem Festkurs höher einschätzt, enden kürzer im Toto –
    bereinigt um den Auswahleffekt von „Kurs ±“ (hoher Festkurs wird bevorzugt). p_power = Power bzw.
    Power-Mischung vor Value und Schichten (sieg_blind)."""
    leer = {"mt_n": 0, "mt_b1": None, "mt_b2": None, "mt_se": None, "mt_t": None,
            "mt_n_presse": 0, "mt_b2_presse": None, "mt_t_presse": None}
    d = _mt_zeilen(rows)
    if len(d) < MT_MIN_N:
        return {**leer, "mt_n": int(len(d))}
    lg = lambda c: [float(np.log(v)) for v in d[c].astype(float)]
    r = _ols_hc1(lg("toto_end"), [lg("fk_sieg"), lg("p_blind")])
    out = dict(leer, mt_n=int(len(d)))
    if r:
        out.update({"mt_b1": r["b"][0], "mt_b2": r["b"][1], "mt_se": r["se"][1],
                    "mt_t": r["b"][1] / r["se"][1] if r["se"][1] else None})
    dp = d[pd.to_numeric(d["cote_dec"], errors="coerce") > 0] if "cote_dec" in d else d.iloc[:0]
    out["mt_n_presse"] = int(len(dp))
    if len(dp) >= MT_MIN_N:
        lp = lambda c: [float(np.log(v)) for v in dp[c].astype(float)]
        r2 = _ols_hc1(lp("toto_end"), [lp("fk_sieg"), lp("p_blind"), lp("cote_dec")])
        if r2:
            out.update({"mt_b2_presse": r2["b"][1], "mt_t_presse": r2["b"][1] / r2["se"][1] if r2["se"][1] else None})
    return out


def modell_toto_verlauf(sel: pd.DataFrame) -> list[dict]:
    """„Modell → Toto“ je Renntag, kumuliert über alle Picks bis einschließlich dieses Tages (wachsendes Fenster);
    Tage mit weniger als MT_MIN_N Picks insgesamt fallen weg."""
    d = _mt_zeilen(sel)
    out = []
    for tag in sorted(d["date"].unique()) if len(d) else []:
        bis = d[d["date"] <= tag]
        if len(bis) < MT_MIN_N:
            continue
        k = modell_toto(bis)
        out.append({"date": tag, "b2": k["mt_b2"], "t": k["mt_t"], "t_presse": k["mt_t_presse"],
                    "n": k["mt_n"], "n_tag": int((d["date"] == tag).sum())})
    return out


# ---------------------------------------------------------------- Dashboard (HTML)

TEMPLATE = Path(__file__).with_name("value_dashboard_template.html")
DASHBOARD_DATEI = "value_dashboard.html"
_HTML_SPALTEN = [
    "date", "race_id", "race", "course", "no", "horse", "n", "rennart", "alter_kl", "p", "fair", "rank_fq", "rank_pct",
    "rel", "fk_sieg", "fk_platz", "cote_dec", "vf", "fk_rk", "mrang", "mrang_rk", "fkt_z", "wert", "is_top", "p_fk", "p_model", "p_pq",
    "p_platz", "fair_platz", "toto_end", "fk_toto", "kurs_rel", "p_blind", "nr", "settled", "pos", "won", "placed",
    "sieger_n", *CLAUDE_SPALTEN, *LIVE_SPALTEN, *[f"{c}_sh" for c in CHANCE_SPALTEN],
    "t_tv", "t_ms", "t_eq", "t_ab", "t_ver", "t_q2", "t_pp"]       # Toto-Schattenmodus (toto_dashboard.SPALTEN)


def _json_wert(v: Any) -> Any:
    if v is None or v is pd.NA:
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if math.isnan(v) else float(v)
    return str(v)


def dashboard_daten(pool: pd.DataFrame, toto: dict | None = None) -> dict:
    """Pool kompakt (Spalten + Zeilen, volle Float-Genauigkeit) für die HTML-Seite. toto: Bericht aus
    toto_dashboard.bericht (Abschnitt Toto-Schattenmodus); ohne ihn bleibt der Abschnitt aus."""
    zeilen = [[_json_wert(v) for v in r] for r in pool.reindex(columns=_HTML_SPALTEN).itertuples(index=False)] \
        if not pool.empty else []
    regel = wettregel.regel()
    return {"spalten": _HTML_SPALTEN, "zeilen": zeilen, "aenderungen": aenderungen(pool),
            "vorgabe": wettregel.dashboard_vorgabe(),
            "regeln": wettregel.regeln(), "regel_parameter": wettregel.regel_parameter(),
            "einsatz": {"kelly": regel.kelly, "bank_teil": regel.bank_teil, "mindest": regel.mindest,
                        "nap_faktor": regel.nap_faktor},
            "erstellt": pd.Timestamp.now(tz="Europe/Paris").strftime("%d.%m.%Y %H:%M"), "toto": toto}


def dashboard_html(pool: pd.DataFrame, toto: dict | None = None) -> str:
    """Eigenständige HTML-Seite: Filter, Kennzahlen, Grafiken und Tabelle laufen im Browser
    (gleiche Regeln wie ``simulate``)."""
    js = json.dumps(dashboard_daten(pool, toto), ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    seite = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", js, 1)
    return f'<!doctype html>\n<html lang="de">\n{seite}\n</html>\n'


def dashboard(pool: pd.DataFrame, pfad: str | Path, toto: dict | None = None) -> Path:
    """Dashboard als HTML-Datei schreiben (überschreibt eine vorhandene)."""
    pfad = Path(pfad)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    pfad.write_text(dashboard_html(pool, toto), encoding="utf-8")
    return pfad


def start(base: str | Path = BASE_DRIVE, ab: str | None = START_DATUM) -> Path:
    """Dashboard aus der Drive-Ablage bauen: alle Renntage ab ``ab``.

    Karten aus ``<base>/racecards``, Ergebnisse aus ``<base>/parquet/pmu_races``;
    geschrieben wird ``<base>/racecards/value_dashboard.html`` (immer dieselbe Datei,
    bei neuen Daten überschrieben). Tage ohne Einlauf bleiben offen.
    """
    base = Path(base)
    lam = einlauf.laden(base)
    print(f"Platzchance: Einlauf-Modell λ = {', '.join(f'{v:g}' for v in lam['modell'][1:4])}"
          + (f" (geschätzt {lam['geschaetzt']})" if lam.get("geschaetzt") else " (Vorgabe – einlauf.aus_historie(BASE) schätzt sie)"))
    pool = load_folder(base / "racecards", base / "parquet" / "pmu_races", ab=ab,
                       starter_ordner=base / "parquet" / "pmu_runners", einlauf_lambda=lam["modell"])
    toto = None
    if os.getenv("PT2026_TOTO", "").strip() != "0":          # Toto-Schattenmodus (aus mit PT2026_TOTO=0)
        import toto_dashboard
        pool, toto = toto_dashboard.ergaenzen(base, pool)
    pfad = dashboard(pool, base / "racecards" / DASHBOARD_DATEI, toto)
    tage = pool.loc[pool["settled"].astype(bool), "date"].nunique() if not pool.empty else 0
    k = simulate(pool).kpi_dict
    print(f"Value-Dashboard: {tage} Renntage mit Ergebnis, Standard (¼ Kelly) "
          f"{k['bets']} Wetten, Bank {k['bank']:.2f} € → {pfad}")
    return pfad

"""Toto-Schattenmodus (Arbeitspaket 2 aus docs/umsetzungsplan_toto_2026-12-02.md; Modelle aus toto_modell.py).

merkmale() baut aus dem Quotenverlauf eines Rennens (Zeilen von toto_JJJJMMTT.csv) und dem Rennen der Karte die
Merkmale je Starter – eine reine Funktion, die auch das Training (Arbeitspaket 3) nutzt.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd

VERLAUF = (60, 30, 15, 5, 2)     # Abfragen, die in die Merkmale eingehen; die letzte ist der Entscheidungszeitpunkt
LETZTE = VERLAUF[-1]             # Schattenmodus nach dieser Abfrage, Bezugsquote der Merkmale (geändert 06.12.2026)
FALL = (1.25, 1.6)               # Quotenfall-Kennzeichen: Festkurs der Karte ÷ Toto 2 min darüber (Q32)


def _zahl(x) -> float | None:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(f) else f


def _roh_feld(v: pd.DataFrame, spalte: str, feld: str) -> pd.Series:
    """Spalte der Toto-Datei; wo sie fehlt oder leer ist, das Feld aus rapport_roh. Dateien vor PR #296 (z. B.
    04.12.2026) haben keine Spalte grosse_prise und eine leere Spalte tendenz, beides steht nur im Rohfeld (Q25)."""
    def aus_roh(s):
        try:
            return json.loads(s).get(feld) if isinstance(s, str) and s.strip() else None
        except ValueError:
            return None
    roh = v["rapport_roh"].map(aus_roh) if "rapport_roh" in v else pd.Series(None, index=v.index, dtype=object)
    if spalte not in v:
        return roh
    wert = v[spalte].astype(object)
    leer = wert.isna() | (wert.astype(str).str.strip() == "")
    return wert.where(~leer, roh)


def _power_siegchance(p: dict) -> tuple[float | None, str]:
    """Power-Siegchance eines Starters und ihre Quelle: sieg_blind (Power allein, Q49), sonst sieg (Modell-Siegchance,
    ältere Karten oder sieg_blind auf 0 gerundet), sonst keine. Je Starter, damit ein einzelner Außenseiter nicht das
    ganze Rennen auf sieg umstellt; p_quelle macht den Rückfall für das Training sichtbar."""
    for feld, quelle in (("sieg_blind", "blind"), ("sieg", "sieg")):
        x = _zahl(p.get(feld))
        if x is not None and x > 0:
            return x, quelle
    return None, "fehlt"


def merkmale(verlauf: pd.DataFrame, rennen: dict) -> pd.DataFrame:
    """Merkmale je Starter eines Rennens. verlauf: Toto-Zeilen (race_id, saddle_no, minuten_soll, toto_quote, …),
    rennen: Rennen der Karte (race_id, runners mit no, power, fk)."""
    v = verlauf[verlauf["race_id"].astype(str) == str(rennen["race_id"])]
    quote = {(int(n), int(m)): _zahl(q) for n, m, q in zip(v["saddle_no"], v["minuten_soll"], v["toto_quote"])}
    bis = v["minuten_soll"].astype(int) >= LETZTE
    gp = {int(n) for n, b, g in zip(v["saddle_no"], bis, _roh_feld(v, "grosse_prise", "grossePrise"))
          if b and str(g).strip().lower() in ("true", "1")}
    tendenz = {int(n): _zahl(t) for n, m, t in zip(v["saddle_no"], v["minuten_soll"],
                                                   _roh_feld(v, "tendenz", "nombreIndicateurTendance"))
               if int(m) == LETZTE}
    letzter = v.sort_values("minuten_soll", ascending=False).groupby("saddle_no")["statut"].last()
    abgemeldet = {int(n) for n, st in letzter.items() if str(st) != "PARTANT"}
    starter = [r for r in rennen.get("runners") or [] if not r.get("nr") and int(r["no"]) not in abgemeldet]
    pw = [r.get("power") or {} for r in starter]
    zeilen = []
    for r, p in zip(starter, pw):
        no = int(r["no"])
        pr, pq = _power_siegchance(p)
        pm = _zahl(p.get("sieg"))                       # Modell-Siegchance für log(sieg ÷ sieg_blind) (Q49, Q51)
        z = {"race_id": rennen["race_id"], "no": no, "p_power": pr, "p_quelle": pq,
             "p_modell": pm if pm is not None and pm > 0 else None, "vf": _zahl(p.get("wert"))}
        for m in VERLAUF:
            z[f"toto_{m}"] = quote.get((no, m))
        for m in VERLAUF[:-1]:                           # fehlt eine frühere Abfrage: Kennzeichen, Bewegung 0 (Q24)
            z[f"fehlt_{m}"] = int(z[f"toto_{m}"] is None)
        for a, b in zip(VERLAUF, VERLAUF[1:]):
            qa, qb = z[f"toto_{a}"], z[f"toto_{b}"]
            z[f"bew_{a}_{b}"] = float(np.log(qb / qa)) if qa and qb else 0.0
        z["grosse_prise"] = int(no in gp)               # PMU-Kennzeichen großer Einsatz bis 2 min (Q25)
        z[f"tendenz_{LETZTE}"] = tendenz.get(no)
        fk = _zahl((r.get("fk") or {}).get("sieg"))
        z["fk_sieg"] = fk if fk is not None and fk > 1 else None
        ql = z[f"toto_{LETZTE}"]
        z[f"fk_toto_{LETZTE}"] = float(np.log(z["fk_sieg"] / ql)) if z["fk_sieg"] and ql else None
        for s in FALL:
            z[f"fall_{round(s * 100)}"] = int(z[f"fk_toto_{LETZTE}"] is not None and z["fk_sieg"] / ql > s)
        zeilen.append(z)
    df = pd.DataFrame(zeilen)
    if df.empty:
        return df
    df["n"] = len(df)
    df["course"] = rennen.get("course")
    t = str(rennen.get("time") or "")
    df["start_min"] = int(t[:2]) * 60 + int(t[3:5]) if len(t) >= 5 and t[:2].isdigit() else None
    df["p_power"] = df["p_power"] / df["p_power"].sum()
    df["p_modell"] = df["p_modell"] / df["p_modell"].sum()
    anteil = 1 / df[f"toto_{LETZTE}"].astype(float)
    df["marktanteil"] = anteil / anteil.sum()
    df["fav_rang"] = df[f"toto_{LETZTE}"].rank(method="min").astype("Int64")
    return df


# ---------------------------------------------------------------- Schattenmodus: Bewertung und Ablage
KANDIDAT_AB = 0.10               # Toto-Kandidat ab Toto-Value +10 % (Q12), falls wettregel.json nicht lesbar ist
PLATZHALTER = "platzhalter"      # Modellversion, solange nicht trainiert (Q14)


def bewerten(mk: pd.DataFrame, modell: tuple[dict, dict] | None = None) -> pd.DataFrame:
    """Markt-Siegchance (Modell 1), Endquote-Prognose (Modell 2), Sieger-Abschlag, Toto-Value und Kandidat je Starter.
    modell: (m1, m2) aus toto_modell.laden; ohne die Platzhalter aus Q14: Markt-Siegchance = Power-Siegchance,
    Endquote-Prognose = Toto-Quote 2 min, Sieger-Abschlag 1. Mit Modell zusätzlich die Quotenfall-Kennzeichen relativ
    zum üblichen Abstand (fall_125_rel, fall_160_rel, Q46)."""
    df = mk.copy()
    if modell is None:
        df["markt_siegchance"] = df["p_power"]
        df["endquote_prognose"] = df[f"toto_{LETZTE}"]
        df["sieger_abschlag"] = 1.0
        df["modell_version"] = PLATZHALTER
    else:
        import toto_modell
        m1, m2 = modell
        df["markt_siegchance"] = toto_modell.markt_siegchance(m1, mk)
        df["endquote_prognose"] = toto_modell.endquote_prognose(m2, mk)
        df["sieger_abschlag"] = float(m2.get("sieger_abschlag", 1.0))
        rel = toto_modell.relativ(toto_modell.grund(mk), m1["geraden"])
        for s in FALL:
            df[f"fall_{round(s * 100)}_rel"] = rel[f"fall_{round(s * 100)}_rel"]
        df["modell_version"] = f"v{m1.get('version', '?')}"
    df["toto_value"] = df["markt_siegchance"] * df["endquote_prognose"] * df["sieger_abschlag"] - 1
    df["kandidat"] = (df["toto_value"] >= _kandidat_ab() - 1e-9).astype(int)
    return df


def _kandidat_ab() -> float:
    """Schwelle des Toto-Kandidaten aus der gültigen Einstellung (wettregel.json, Q33a); sonst KANDIDAT_AB."""
    try:
        import wettregel
        return float(wettregel.schwellen()["toto_kandidat"])
    except Exception:                                     # nie den Schattenmodus aufhalten
        return KANDIDAT_AB


def datei(base, tag) -> Path:
    return Path(base) / "toto" / "schatten" / f"schatten_{tag:%Y%m%d}.csv"


def _anhaengen(d: Path, df: pd.DataFrame) -> None:
    """Zeilen an die Tagesdatei anhängen (Kopf des Tages behalten); Datei danach geschlossen (rclone)."""
    d.parent.mkdir(parents=True, exist_ok=True)
    neu = not d.exists()
    spalten = list(df.columns)
    if not neu:
        with open(d, encoding="utf-8", newline="") as f:
            spalten = next(csv.reader(f), None) or spalten
    with open(d, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=spalten, extrasaction="ignore")
        if neu:
            w.writeheader()
        w.writerows(df.astype(object).where(df.notna(), None).to_dict("records"))


def rennen_schatten(base, tag, race_id: str, daten: dict) -> int:
    """Schattenzeilen eines Rennens nach seiner 2-min-Abfrage: Quotenverlauf aus toto_JJJJMMTT.csv, Rennen aus den
    Kartendaten (aktueller Stand mit Festkursen), Modelle in der jüngsten Version (sonst Platzhalter). Ohne 2-min-Quote
    keine Zeile (Q24). Rückgabe: Zeilen."""
    import toto
    rennen = dict((daten.get("races") or {}).get(race_id) or {})
    if not rennen:
        return 0
    rennen.setdefault("race_id", race_id)
    mk = merkmale(pd.read_csv(toto.datei(base, tag)), rennen)
    if mk.empty:
        return 0
    mk = mk[mk[f"toto_{LETZTE}"].notna()]
    if mk.empty:
        return 0
    import toto_modell
    _anhaengen(datei(base, tag), bewerten(mk, toto_modell.laden_oder_platzhalter(base)))
    return len(mk)


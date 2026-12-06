"""Toto-Schattenmodus (Arbeitspaket 2 aus docs/umsetzungsplan_toto_2026-12-02.md).

merkmale() baut aus dem Quotenverlauf eines Rennens (Zeilen von toto_JJJJMMTT.csv) und dem Rennen der Karte die
Merkmale je Starter – eine reine Funktion, die auch das Training (Arbeitspaket 3) nutzt.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd

VERLAUF = (60, 30, 15, 5)        # Abfragen, die in die Merkmale eingehen (2 min nur für die Auswertung)
FALL = (1.25, 1.6)               # Quotenfall-Kennzeichen: Festkurs der Karte ÷ Toto 5 min darüber (Q32)


def _zahl(x) -> float | None:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(f) else f


def merkmale(verlauf: pd.DataFrame, rennen: dict) -> pd.DataFrame:
    """Merkmale je Starter eines Rennens. verlauf: Toto-Zeilen (race_id, saddle_no, minuten_soll, toto_quote, …),
    rennen: Rennen der Karte (race_id, runners mit no, power, fk)."""
    v = verlauf[verlauf["race_id"].astype(str) == str(rennen["race_id"])]
    quote = {(int(n), int(m)): _zahl(q) for n, m, q in zip(v["saddle_no"], v["minuten_soll"], v["toto_quote"])}
    bis5 = v[v["minuten_soll"].astype(int) >= min(VERLAUF)]
    gp = {int(n) for n, g in zip(bis5["saddle_no"], bis5["grosse_prise"]) if str(g).strip().lower() in ("true", "1")}
    tendenz = {int(n): _zahl(t) for n, m, t in zip(v["saddle_no"], v["minuten_soll"], v["tendenz"])
               if int(m) == min(VERLAUF)}
    letzter = v.sort_values("minuten_soll", ascending=False).groupby("saddle_no")["statut"].last()
    abgemeldet = {int(n) for n, st in letzter.items() if str(st) != "PARTANT"}
    starter = [r for r in rennen.get("runners") or [] if not r.get("nr") and int(r["no"]) not in abgemeldet]
    pw = [r.get("power") or {} for r in starter]
    sb = [_zahl(p.get("sieg_blind")) for p in pw]          # Power allein (wie p_blind im Value-Dashboard)
    roh = sb if all(x is not None and x > 0 for x in sb) else [_zahl(p.get("sieg")) for p in pw]
    zeilen = []
    for r, p, pr in zip(starter, pw, roh):
        no = int(r["no"])
        z = {"race_id": rennen["race_id"], "no": no, "p_power": pr, "vf": _zahl(p.get("wert"))}
        for m in VERLAUF:
            z[f"toto_{m}"] = quote.get((no, m))
        for m in VERLAUF[:-1]:                           # fehlt eine frühe Abfrage: Kennzeichen, Bewegung 0 (Q24)
            z[f"fehlt_{m}"] = int(z[f"toto_{m}"] is None)
        for a, b in zip(VERLAUF, VERLAUF[1:]):
            qa, qb = z[f"toto_{a}"], z[f"toto_{b}"]
            z[f"bew_{a}_{b}"] = float(np.log(qb / qa)) if qa and qb else 0.0
        z["grosse_prise"] = int(no in gp)               # PMU-Kennzeichen großer Einsatz bis 5 min (Q25)
        z["tendenz_5"] = tendenz.get(no)
        fk = _zahl((r.get("fk") or {}).get("sieg"))
        z["fk_sieg"] = fk if fk is not None and fk > 1 else None
        q5 = z["toto_5"]
        z["fk_toto_5"] = float(np.log(z["fk_sieg"] / q5)) if z["fk_sieg"] and q5 else None
        for s in FALL:
            z[f"fall_{round(s * 100)}"] = int(z["fk_toto_5"] is not None and z["fk_sieg"] / q5 > s)
        zeilen.append(z)
    df = pd.DataFrame(zeilen)
    if df.empty:
        return df
    df["n"] = len(df)
    df["course"] = rennen.get("course")
    t = str(rennen.get("time") or "")
    df["start_min"] = int(t[:2]) * 60 + int(t[3:5]) if len(t) >= 5 and t[:2].isdigit() else None
    df["p_power"] = df["p_power"] / df["p_power"].sum()
    anteil = 1 / df["toto_5"].astype(float)
    df["marktanteil"] = anteil / anteil.sum()
    df["fav_rang"] = df["toto_5"].rank(method="min").astype("Int64")
    return df


# ---------------------------------------------------------------- Schattenmodus: Bewertung und Ablage
KANDIDAT_AB = 0.10               # Toto-Kandidat ab Toto-Value +10 % (Q12); ab Arbeitspaket 4 aus wettregel.json
PLATZHALTER = "platzhalter"      # Modellversion, solange nicht trainiert (Q14)


def bewerten(mk: pd.DataFrame) -> pd.DataFrame:
    """Markt-Siegchance (Modell 1), Endquote-Prognose (Modell 2), Toto-Value und Kandidat je Starter. Vorerst die
    Platzhalter aus Q14: Markt-Siegchance = Power-Siegchance, Endquote-Prognose = Toto-Quote 5 min."""
    df = mk.copy()
    df["markt_siegchance"] = df["p_power"]
    df["endquote_prognose"] = df["toto_5"]
    df["toto_value"] = df["markt_siegchance"] * df["endquote_prognose"] - 1
    df["kandidat"] = (df["toto_value"] >= KANDIDAT_AB - 1e-9).astype(int)
    df["modell_version"] = PLATZHALTER
    return df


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
    """Schattenzeilen eines Rennens nach seiner 5-min-Abfrage: Quotenverlauf aus toto_JJJJMMTT.csv, Rennen aus den
    Kartendaten (aktueller Stand mit Festkursen). Ohne 5-min-Quote keine Zeile (Q24). Rückgabe: Zeilen."""
    import toto
    rennen = dict((daten.get("races") or {}).get(race_id) or {})
    if not rennen:
        return 0
    rennen.setdefault("race_id", race_id)
    mk = merkmale(pd.read_csv(toto.datei(base, tag)), rennen)
    if mk.empty:
        return 0
    mk = mk[mk["toto_5"].notna()]
    if mk.empty:
        return 0
    _anhaengen(datei(base, tag), bewerten(mk))
    return len(mk)


def nachtragen(base, tag) -> int:
    """Endquote (pmu_runners.odds_final) und Sieg ja/nein (finish_pos = 1) in schatten_JJJJMMTT.csv ergänzen; Rennen
    ohne Ergebnis bleiben leer. Wiederholbar (überschreibt die beiden Spalten). Rückgabe: Zeilen mit Endquote."""
    import value_bets
    d = datei(base, tag)
    pr = Path(base) / "parquet" / "pmu_runners" / f"{tag:%Y%m%d}.parquet"
    if not d.exists() or not pr.exists():
        return 0
    s = pd.read_csv(d)
    endq, sieger = value_bets._endquoten(pr), value_bets._sieger(pr)
    schluessel = list(zip(s["race_id"].astype(str), s["no"].astype(int)))
    s["endquote"] = [endq.get(k) for k in schluessel]
    s["sieg"] = pd.array([int(n in sieger[r]) if r in sieger else None for r, n in schluessel], dtype="Int64")
    tmp = d.with_suffix(".tmp")
    s.to_csv(tmp, index=False)
    tmp.replace(d)
    return int(s["endquote"].notna().sum())

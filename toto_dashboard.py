"""Toto-Teil des Value-Dashboards (Arbeitspaket 4 aus docs/umsetzungsplan_toto_2026-12-02.md).

Python liefert, was nicht vom Filter des Dashboards abhängt; die Strategien A–F rechnet die Seite selbst, weil sie
der eingestellten Regel folgen (Q26, Q28, Q31, Q34).

    import toto_dashboard as td
    sch = td.schatten_lesen(base)                  → alle Schattenzeilen mit Datum (JJJJMMTT)
    pool = td.spalten(pool, sch)                   → Pool mit t_tv, t_ms, t_eq, t_ver … je Starter (race_id, no)
    td.bericht(base, pool, sch)                    → {training, fit, fristen, schwellen} für DATA.toto

Endquote und Sieger kommen aus dem Pool (pmu_runners, Q39); Nichtstarter und offene Rennen zählen nicht.
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

import toto_modell as tm
import toto_schatten as ts
import wettregel

LETZTE = ts.LETZTE
FRUEHER_ANZEIGER_TAGE = 28          # Q33b: vier Wochen nach dem ersten Training
PRUEFZEIT_TAGE = 84                 # Q33c: 12 Wochen nach der gültigen Einstellung
# Spalten der Schattendatei → Spalten im Dashboard-Pool
SPALTEN = {"toto_value": "t_tv", "markt_siegchance": "t_ms", "endquote_prognose": "t_eq",
           "sieger_abschlag": "t_ab", "modell_version": "t_ver", f"toto_{LETZTE}": "t_q2", "p_power": "t_pp"}


def schatten_lesen(base) -> pd.DataFrame:
    """Alle Tagesdateien <BASE>/toto/schatten/schatten_JJJJMMTT.csv mit Spalte date; je Starter die letzte Zeile."""
    d = Path(base) / "toto" / "schatten"
    teile = []
    for p in sorted(d.glob("schatten_*.csv")) if d.is_dir() else []:
        m = re.fullmatch(r"schatten_(\d{8})\.csv", p.name)
        if not m:
            continue
        try:
            df = pd.read_csv(p)
        except (ValueError, OSError):
            continue
        if df.empty or not {"race_id", "no"} <= set(df.columns):
            continue
        teile.append(df.assign(date=m.group(1)))
    if not teile:
        return pd.DataFrame(columns=["date", "race_id", "no", *SPALTEN])
    df = pd.concat(teile, ignore_index=True)
    df["race_id"] = df["race_id"].astype(str)
    df["no"] = pd.to_numeric(df["no"], errors="coerce").astype("Int64")
    return df.dropna(subset=["no"]).drop_duplicates(["race_id", "no"], keep="last").reset_index(drop=True)


def spalten(pool: pd.DataFrame, sch: pd.DataFrame) -> pd.DataFrame:
    """Pool um die Schattenwerte je Starter ergänzen (t_*; ohne Schattenzeile leer)."""
    pool = pool.copy()
    for c in SPALTEN.values():
        pool[c] = None
    if pool.empty or sch.empty:
        return pool
    s = sch[["race_id", "no", *[c for c in SPALTEN if c in sch]]].rename(columns=SPALTEN)
    key = pool["race_id"].astype(str) + "#" + pd.to_numeric(pool["no"], errors="coerce").astype("Int64").astype(str)
    s.index = s["race_id"].astype(str) + "#" + s["no"].astype(str)
    for c in SPALTEN.values():
        if c in s:
            pool[c] = key.map(s[c]).to_numpy()
    return pool


def _modelliert(ver) -> pd.Series:
    v = pd.Series(ver, dtype=object).astype(str)
    return v.str.fullmatch(r"v\d+")


# ---------------------------------------------------------------- Modell-Fit im Schattenmodus (Q16, Q33b, Q44)
def _fit_zeilen(pool: pd.DataFrame) -> pd.DataFrame:
    """Starter mit Schattenzeile einer trainierten Version in abgerechneten Rennen, je Rennen nur, wenn alle
    gewerteten Starter eine Schattenzeile haben und der Sieger darunter ist."""
    if pool.empty or "t_ver" not in pool:
        return pd.DataFrame()
    d = pool[pool["settled"].astype(bool) & (pool["nr"] != True)].copy()      # noqa: E712 (nr kann None sein)
    if d.empty:
        return d
    d["_m"] = _modelliert(d["t_ver"]).to_numpy()
    voll = d.groupby("race_id")["_m"].transform("all")
    d = d[voll]
    for c in ("t_ms", "t_eq", "t_ab", "t_q2", "t_pp", "toto_end"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["won"] = d["won"].astype(bool)
    hat_sieger = d.groupby("race_id")["won"].transform("any")
    return d[hat_sieger & d["t_q2"].gt(0)]


def _norm(x: pd.Series, g: pd.Series) -> pd.Series:
    return x / x.groupby(g).transform("sum")


def fit(pool: pd.DataFrame) -> dict:
    """Kumuliert je Tag: Modell 1 im Log-Loss des Siegers gegen Markt 2 min, Markt der Endquote und Power; Modell 2
    im mittleren absoluten log-Fehler gegen „Endquote = Quote 2 min“, auf allen Startern und auf den Siegern (dort
    mit Sieger-Abschlag). Gemessen nur auf eingefrorenen Versionen (die Platzhalter-Zeilen zählen nicht)."""
    d = _fit_zeilen(pool)
    if d.empty:
        return {"tage": []}
    g = d["race_id"]
    sieg = d["won"]
    p = pd.DataFrame({"modell": _norm(d["t_ms"], g), "markt_2": _norm(1 / d["t_q2"], g),
                      "markt_end": _norm(1 / d["toto_end"].where(d["toto_end"] > 0, d["t_q2"]), g),
                      "power": _norm(d["t_pp"].where(d["t_pp"] > 0), g)})
    ll = (-np.log(p[sieg].clip(1e-12, 1))).assign(race_id=g[sieg].to_numpy(), date=d.loc[sieg, "date"].to_numpy())
    ll = ll.groupby(["date", "race_id"], as_index=False).mean()
    eq = d["toto_end"]
    m2 = d[eq.gt(0) & d["t_eq"].gt(0)].copy()
    m2["f_modell"] = np.abs(np.log(m2["toto_end"] / m2["t_eq"]))
    m2["f_platz"] = np.abs(np.log(m2["toto_end"] / m2["t_q2"]))
    m2["f_sieger"] = np.abs(np.log(m2["toto_end"] / (m2["t_eq"] * m2["t_ab"].fillna(1.0))))
    tage = []
    for t in sorted(set(ll["date"]) | set(m2["date"])):
        a, b = ll[ll["date"] <= t], m2[m2["date"] <= t]
        bs = b[b["won"]]
        z = {"date": t, "m1": {"rennen": int(len(a))}, "m2": {"starter": int(len(b)), "sieger": int(len(bs))}}
        if len(a):
            z["m1"].update({k: round(float(a[k].mean()), 4) for k in ("modell", "markt_2", "markt_end", "power")})
            z["m1"]["gegen_markt_2"] = tm._paar(a["modell"], a["markt_2"])
            z["m1"]["gegen_power"] = tm._paar(a["modell"], a["power"])
        if len(b):
            z["m2"].update({"modell": round(float(b["f_modell"].mean()), 4),
                            "platzhalter": round(float(b["f_platz"].mean()), 4),
                            "gegen_platzhalter": tm._paar(b["f_modell"], b["f_platz"])})
        if len(bs):
            z["m2"].update({"modell_sieger": round(float(bs["f_sieger"].mean()), 4),
                            "platzhalter_sieger": round(float(bs["f_platz"].mean()), 4),
                            "gegen_platzhalter_sieger": tm._paar(bs["f_sieger"], bs["f_platz"])})
        tage.append(z)
    return {"tage": tage}


# ---------------------------------------------------------------- Training (Q18, Q21)
def _runden(d: dict | None, k: int = 4) -> dict:
    return {a: (round(float(b), k) if isinstance(b, (int, float)) and b is not None else b) for a, b in (d or {}).items()}


def training(base) -> dict:
    """Je Version die Eckdaten, für die jüngste dazu Gewichte mit Standardfehler, Gerade und auffällige Stufen."""
    vs = tm.versionen(base)
    out: dict = {"versionen": [], "aktuell": None}
    for v in vs:
        try:
            m1, m2 = tm.laden(base, v)
        except (OSError, ValueError):
            continue
        out["versionen"].append({
            "version": v, "trainiert_am": m1.get("trainiert_am"), "daten_von": m1.get("daten_von"),
            "daten_bis": m1.get("daten_bis"), "tage": m1.get("tage"), "rennen": m1.get("rennen"),
            "starter": m2.get("starter"), "strafe_art": m1.get("strafe_art"), "strafe_m1": m1.get("strafe"),
            "strafe_m2": m2.get("strafe"), "sieger_abschlag": m2.get("sieger_abschlag"),
            "pruefung": m1.get("pruefung")})
        akt = {"version": v, "kreuzvalidierung": m1.get("kreuzvalidierung"), "r2_m2": m2.get("r2"),
               "achsenabschnitt_m2": m2.get("achsenabschnitt"),
               "gerade_fk_toto": (m1.get("geraden") or {}).get(f"fk_toto_{LETZTE}"),
               "markt_power": (m1.get("diagnose") or {}).get("markt_power"),   # Gewichte Markt : Power (Q67)
               "m1_anker": m1.get("anker"),            # ab v4: Gewichte des Ankers „Markt + Power“ in Modell 1
               "auffaellig": [*((m1.get("geradlinig") or {}).get("auffaellig") or []),
                              *((m2.get("geradlinig") or {}).get("auffaellig") or [])]}
        for k, m in (("m1", m1), ("m2", m2)):
            ko, se = m.get("koeffizienten") or {}, m.get("standardfehler") or {}
            akt[k] = [{"merkmal": c, "gewicht": round(float(ko[c]), 4),
                       "se": round(float(se[c]), 4) if c in se else None} for c in ko]
        out["aktuell"] = akt
    return out


# ---------------------------------------------------------------- Fristen und Schwellen (Q33a–c, Q35, Q50)
def fristen(tr: dict, heute: date | None = None) -> dict:
    ab = wettregel.frist_ab()
    vs = tr.get("versionen") or []
    erstes = vs[0]["trainiert_am"] if vs else None
    d_ab = date.fromisoformat(ab)
    out = {"ab": ab, "pruefung_bis": str(d_ab + timedelta(days=PRUEFZEIT_TAGE)), "erstes_training": erstes,
           "frueher_anzeiger": (str(date.fromisoformat(erstes[:10]) + timedelta(days=FRUEHER_ANZEIGER_TAGE))
                                if erstes else None)}
    return out


def bericht(base, pool: pd.DataFrame, sch: pd.DataFrame | None = None) -> dict:
    """Alles für den Toto-Teil des Dashboards (DATA.toto)."""
    tr = training(base)
    return {"training": tr, "fit": fit(pool), "fristen": fristen(tr), "schwellen": wettregel.schwellen(),
            "schatten_tage": sorted(set(sch["date"])) if sch is not None and not sch.empty else []}


def ergaenzen(base, pool: pd.DataFrame, log=print) -> tuple[pd.DataFrame, dict | None]:
    """Für value_bets.start: Pool mit Schattenwerten und Bericht; jeder Fehler bleibt hier (das Dashboard steht)."""
    try:
        sch = schatten_lesen(base)
        pool2 = spalten(pool, sch)
        return pool2, bericht(base, pool2, sch)
    except Exception as e:                                   # nie das Dashboard aufhalten
        log(f"Toto-Teil des Dashboards fehlt: {type(e).__name__}: {e}")
        return pool, None

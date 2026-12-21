"""Toto-Modelle trainieren (Arbeitspaket 3 aus docs/umsetzungsplan_toto_2026-12-02.md).

Modell 1 (Markt-Siegchance): bedingtes Logit, trainiert als Rang-Logit über die Plätze 1–3 mit gedämpften
Stufengewichten (Q7, Q59); in Stufe k wird die Stärke mit λ_k des Einlauf-Modells (Markt) malgenommen, weil Harville
die Favoriten auf den hinteren Plätzen überschätzt (Q65). Ab v4 ist der Anker „Markt + Power“: Gewichte auf log
Markt-Siegchance 2 min und log Power-Siegchance ohne Strafe (M1_ANKER), die Zusatzmerkmale (M1_MERKMALE) mit L2-Strafe
darauf – ohne Zusatzmerkmale ist Modell 1 genau „Markt + Power“. Bis v3 war der Anker log Power allein (Gewicht 1)
und der Markt eines der bestraften Merkmale (M1_ALT); die Strafe zog das Modell damit zu „nur Power“ hin.
Modell 2 (Endquote-Prognose): Ridge auf log(Endquote ÷ Toto-Quote 2 min), Achsenabschnitt ohne Strafe, danach je
Rennen normiert (Q47); dazu der Sieger-Abschlag (Q42).

    import toto_modell
    toto_modell.faellig(base, tag)                 → (True/False, Grund)
    toto_modell.trainieren(base, tag)              → Zusammenfassung; schreibt <BASE>/toto/modelle/m{1,2}_vN.json
    toto_modell.laden(base)                        → (m1, m2) der jüngsten Version oder None
    toto_modell.markt_siegchance(m1, mk)           → Markt-Siegchance je Zeile (mk aus toto_schatten.merkmale)
    toto_modell.endquote_prognose(m2, mk)          → Endquote-Prognose je Zeile, je Rennen normiert
    toto_modell.geradlinig_text(m1["geradlinig"])  → je Merkmal und Stufe A/E bzw. Endquote ÷ Prognose (wirkt es geradlinig?)
    toto_modell.markt_power_anpassen(df)           → Vergleichsmodell „Markt + Power“: freie Gewichte auf log Markt 2 min
                                                     und log Power, nur Sieger (Q67; Prüfung und Diagnose, nicht für Wetten)

    python3 toto_modell.py wochen <BASE>           → Prüfung je Testwoche auf den Daten bis gestern (schreibt nichts)
    python3 toto_modell.py trainieren <BASE>       → sofort eine neue Version trainieren (auch außerhalb von Montag)
    python3 toto_modell.py strafen <BASE>          → Prüfung von Modell 1 je Stärke der Strafe (schreibt nichts)

Trainingsdaten: je Tag mit Toto-Datei die Merkmale aus toto_schatten.merkmale() (dieselbe Funktion wie im
Schattenmodus) mit dem Rennen aus der gespeicherten Karte (karte.py), Endquote, Plätze und Nichtstarter aus
tagesergebnis.lesen() (Q51). So stehen auch die Tage vor dem Schattenmodus und die genaueren Power-Werte (Q58) zur
Verfügung. Alle Merkmale werden standardisiert (Mittel und Streuung aus den Trainingsdaten, eingefroren, Q45);
Bewegungen und Quotenfall relativ zu einer Geraden auf log Toto-Quote 2 min (Q46, Q54).
"""
from __future__ import annotations

import json
import math
import re
import warnings
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

import einlauf
import toto_schatten as ts

LETZTE = ts.LETZTE
STUFEN_GEWICHTE = (1.0, 0.5, 0.25)   # Sieg, Zweiter, Dritter (Q59)
STUFEN_LAMBDA = tuple(einlauf.VORGABE[:3])   # λ_k je Stufe ohne geschätzte Einlauf-Datei (Q65); λ_1 = 1
M1_STRAFE = 50.0                     # feste L2-Strafe bis CV_AB_TAGE (Q45): etwa die Information einer Woche
M2_STRAFE = 500.0                    # … Modell 2: etwa die Starter einer Woche (Ridge, standardisiert)
CV_AB_TAGE = 42                      # ab so vielen Tagen Daten wählt die zeitliche Kreuzvalidierung die Strafe (Q20)
CV_FAKTOREN = (0.25, 0.5, 1.0, 2.0, 4.0)   # … aus diesen Vielfachen der festen Strafe
STRAFEN_FAKTOREN = (1.0, 4.0, 16.0, 64.0)   # Befehl „strafen“: Vielfache von M1_STRAFE, dazu „nur Anker“
NUR_ANKER = 1e9                      # Strafe, bei der die Zusatzmerkmale praktisch 0 sind (Modell 1 = Anker)
ABSCHLAG_BREMSE = 20                 # Sieger-Abschlag: so viele gedachte Sieger bei 1 (Q42)
ERSTES_NACH_TAGEN = 7                # erstes Training, sobald so viele Tage seit der ersten Toto-Datei vergangen sind
MONTAG = 0                           # danach jeden Montag (Q10/Q18)
FAVORIT_BIS = 4.0                    # Diagnose Q46: Favorit = Toto-Quote 2 min unter dieser Quote
GERADLINIG_STUFEN = 5                # Prüfung „wirkt ein Merkmal geradlinig?“: so viele gleich große Stufen je Merkmal
GERADLINIG_AB_TAGE = 42              # … erst ab so vielen Tagen Daten im Protokoll (vorher zu wenige Sieger je Stufe)
GERADLINIG_Z = 3.0                   # … auffällig ab |z| (streng, weil ~150 Stufen gleichzeitig geprüft werden)
GERADLINIG_MIN_STARTER = 20          # … und nur Stufen mit so vielen Startern (sonst z aus 2–3 Startern)
GERADLINIG_MIN_ERWARTET = 5.0        # … bei Modell 1 außerdem so vielen erwarteten Siegern

M1_ALT = ["l_power", "l_vf", "l_schicht", "l_fk", "l_toto", "bew_60_5_rel", "bew_5_2_rel",
          "fall_125_rel", "fall_160_rel", "grosse_prise"]           # bis v3: Anker log Power, alles andere bestraft
M1_ANKER = ["l_markt", "l_power"]    # ab v4: Anker „Markt + Power“, freie Gewichte ohne Strafe (nicht standardisiert)
M1_MERKMALE = ["l_vf", "l_schicht", "l_fk", "bew_60_5_rel", "bew_5_2_rel", "fall_125_rel", "fall_160_rel",
               "grosse_prise"]       # … darauf mit Strafe (l_toto und l_power stecken im Anker)
M1_PRUEFEN = ["l_power", "l_toto", *M1_MERKMALE]   # geradlinig(): auch Power und Quotenhöhe prüfen
ANKER_STRAFE = 1e-6                  # praktisch keine Strafe auf den Anker (nur numerische Stütze)
M2_LINEAR = ["bew_60_30_rel", "bew_30_15_rel", "bew_15_5_rel", "bew_5_2_rel", "marktanteil", "fav_rang", "n",
             "start_min", "fk_toto_2", "l_toto", "grosse_prise", "fall_125_rel", "fall_160_rel",
             "fehlt_60", "fehlt_30", "fehlt_15", "fehlt_5"]           # Modell 2 bis v3: alles geradlinig
# Nichtlineare Glieder ab v4 (geradlinig() in v2/v3: Außenseiter enden über, Favoritenrang 3–5 und Steamer der
# letzten Minuten unter der Prognose, |z| bis 5): Krümmung in der Quotenhöhe, eigene Steigung für Steamer, Marktanteil
# auf Log-Skala, Knick beim Favoritenrang
M2_KURVE = ["l_toto_q", "bew_5_2_neg", "l_marktanteil", "fav_rang_hinten"]
M2_MERKMALE = M2_LINEAR + M2_KURVE
L_TOTO_MITTE = 2.6                   # Mitte der Krümmung l_toto_q: log Toto-Quote ≈ 13,5 (Mittel der Trainingsdaten)
FAV_RANG_KNICK = 7                   # fav_rang_hinten = max(0, Favoritenrang − 7)
GERADEN = ["fk_toto_2", "bew_60_5", "bew_60_30", "bew_30_15", "bew_15_5", "bew_5_2"]   # je auf log Toto 2 min (Q46, Q54)


class Zeitlimit(Exception):
    """Das Training hat seine Frist überschritten; es wird nichts geschrieben, die alte Version bleibt aktiv."""


# ---------------------------------------------------------------- Ablage
def ordner(base) -> Path:
    return Path(base) / "toto" / "modelle"


def versionen(base) -> list[int]:
    """Versionen, für die beide Modelle abgelegt sind (aufsteigend)."""
    d = ordner(base)
    if not d.is_dir():
        return []
    n = lambda k: {int(m.group(1)) for p in d.glob(f"m{k}_v*.json") if (m := re.fullmatch(rf"m{k}_v(\d+)\.json", p.name))}
    return sorted(n(1) & n(2))


def laden(base, version: int | None = None) -> tuple[dict, dict] | None:
    """(m1, m2) der jüngsten (oder einer bestimmten) Version; None, solange nichts trainiert ist."""
    vs = versionen(base)
    if version is None:
        if not vs:
            return None
        version = vs[-1]
    d = ordner(base)
    return tuple(json.loads((d / f"m{k}_v{version}.json").read_text(encoding="utf-8")) for k in (1, 2))


def _schreiben(base, m1: dict, m2: dict) -> int:
    d = ordner(base)
    d.mkdir(parents=True, exist_ok=True)
    vs = {int(m.group(1)) for p in d.glob("m*_v*.json") if (m := re.fullmatch(r"m[12]_v(\d+)\.json", p.name))}
    v = max(vs, default=0) + 1
    for k, m in ((2, m2), (1, m1)):                       # m1 zuletzt: erst dann gilt die Version als vollständig
        m["version"] = v
        (d / f"m{k}_v{v}.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return v


# ---------------------------------------------------------------- Trainingsdaten
def toto_tage(base) -> list[date]:
    d = Path(base) / "toto"
    out = []
    for p in d.glob("toto_*.csv") if d.is_dir() else []:
        m = re.fullmatch(r"toto_(\d{8})\.csv", p.name)
        if m:
            out.append(datetime.strptime(m.group(1), "%Y%m%d").date())
    return sorted(out)


def _rennen_der_karte(daten: dict) -> dict[str, dict]:
    rs = daten.get("races") or {}
    if isinstance(rs, dict):
        return {str(k): {**v, "race_id": str(v.get("race_id") or k)} for k, v in rs.items()}
    return {str(r["race_id"]): r for r in rs if r.get("race_id") is not None}


def tag_daten(base, tag: date) -> pd.DataFrame:
    """Trainingszeilen eines Tages: je Starter mit Toto-Quote 2 min in einem abgerechneten Rennen die Merkmale
    (toto_schatten.merkmale), dazu pos, endquote, sieg und tag. Nichtstarter (laut Ergebnis) fallen weg."""
    import karte
    import tagesergebnis
    import toto
    verlauf = pd.read_csv(toto.datei(base, tag))
    rennen = _rennen_der_karte(karte.lesen(Path(base) / "racecards", f"{tag:%Y%m%d}"))
    erg = tagesergebnis.lesen(base, tag)
    teile = []
    for rid in sorted(set(verlauf["race_id"].astype(str))):
        e = erg.get(rid)
        if rid not in rennen or e is None or not e.abgerechnet:
            continue
        mk = ts.merkmale(verlauf, rennen[rid])
        if mk.empty:
            continue
        mk = mk[mk[f"toto_{LETZTE}"].notna()].copy()
        st = [e.starter.get(int(n)) for n in mk["no"]]
        mk["pos"] = [s.pos if s else None for s in st]
        mk["endquote"] = [s.endquote if s else None for s in st]
        mk = mk[[not (s and s.nichtstarter) for s in st]]
        if mk.empty:
            continue
        mk["pos"] = pd.to_numeric(mk["pos"], errors="coerce")
        mk["endquote"] = pd.to_numeric(mk["endquote"], errors="coerce")
        mk["sieg"] = (mk["pos"] == 1).astype(int)
        mk["tag"] = pd.Timestamp(tag)
        teile.append(mk)
    return pd.concat(teile, ignore_index=True) if teile else pd.DataFrame()


def daten(base, bis: date, log=print) -> pd.DataFrame:
    """Trainingszeilen aller Tage mit Toto-Datei vor bis (Tage ohne Karte oder Ergebnis werden übersprungen)."""
    teile, ohne = [], []
    for t in toto_tage(base):
        if t >= bis:
            continue
        try:
            df = tag_daten(base, t)
        except (FileNotFoundError, ValueError, OSError, KeyError) as e:
            ohne.append(f"{t:%d.%m.} ({type(e).__name__})")
            continue
        if df.empty:
            ohne.append(f"{t:%d.%m.} (kein abgerechnetes Rennen)")
        else:
            teile.append(df)
    if ohne:
        log(f"Toto-Training: Tage ohne Daten: {', '.join(ohne)}")
    return pd.concat(teile, ignore_index=True) if teile else pd.DataFrame()


# ---------------------------------------------------------------- Merkmale (Aufbereitung)
def _f(s) -> pd.Series:
    return pd.to_numeric(s, errors="coerce").astype(float)


def _log_pos(s) -> pd.Series:
    x = _f(s)
    return np.log(x.where(x > 0))


def grund(mk: pd.DataFrame) -> pd.DataFrame:
    """Abgeleitete Spalten, die keine Trainingsdaten brauchen (Log-Größen, Summenbewegung)."""
    df = mk.copy()
    df["l_toto"] = _log_pos(df[f"toto_{LETZTE}"])
    df["l_power"] = _log_pos(df["p_power"])
    df["l_vf"] = _log_pos(df["vf"]).fillna(0.0) if "vf" in df else 0.0              # fehlt: Value-Faktor 1 (Q48)
    blind = df["p_quelle"].astype(str).eq("blind") if "p_quelle" in df else pd.Series(True, index=df.index)
    if "p_modell" in df:                                                         # log(sieg ÷ sieg_blind) (Q49)
        df["l_schicht"] = (_log_pos(df["p_modell"]) - df["l_power"]).where(blind).fillna(0.0)
    else:
        df["l_schicht"] = 0.0
    fk = _log_pos(df["fk_sieg"]) if "fk_sieg" in df else pd.Series(np.nan, index=df.index)
    df["l_fk"] = fk.fillna(df["l_toto"])                                         # ohne Festkurs: wie Toto
    df["fk_toto_2"] = _f(df[f"fk_toto_{LETZTE}"])
    for c in ("bew_60_30", "bew_30_15", "bew_15_5", "bew_5_2"):
        df[c] = _f(df[c]).fillna(0.0)
    df["bew_60_5"] = df["bew_60_30"] + df["bew_30_15"] + df["bew_15_5"]          # frühe Bewegung (Q45)
    for c in ("grosse_prise", "fehlt_60", "fehlt_30", "fehlt_15", "fehlt_5", "marktanteil", "fav_rang", "n",
              "start_min"):
        df[c] = _f(df[c]) if c in df else np.nan
    return df


def geraden(df: pd.DataFrame) -> dict:
    """Je Größe eine Gerade y = a + c · log Toto-Quote 2 min über alle Starter (Q46, Q54)."""
    out = {}
    for y in GERADEN:
        d = df[["l_toto", y]].dropna()
        if len(d) >= 3 and d["l_toto"].std() > 0:
            c, a = np.polyfit(d["l_toto"], d[y], 1)
        else:
            a, c = (float(d[y].mean()) if len(d) else 0.0), 0.0
        out[y] = {"a": round(float(a), 6), "c": round(float(c), 6)}
    return out


def relativ(df: pd.DataFrame, g: dict) -> pd.DataFrame:
    """Bewegungen und Abstand Festkurs ↔ Toto als Abweichung von ihrer Geraden; Quotenfall-Kennzeichen relativ zum
    üblichen Abstand auf derselben Quotenhöhe (Q46). Fehlende Bewegungen zählen vorher 0 (Q24), fehlender Festkurs: 0."""
    df = df.copy()
    erw = lambda y: g[y]["a"] + g[y]["c"] * df["l_toto"]
    for y in ("bew_60_5", "bew_60_30", "bew_30_15", "bew_15_5", "bew_5_2"):
        df[f"{y}_rel"] = df[y] - erw(y)
    abst = df["fk_toto_2"] - erw("fk_toto_2")
    for s in ts.FALL:
        df[f"fall_{round(s * 100)}_rel"] = (abst > math.log(s)).astype(int)
    df["fk_toto_2"] = df["fk_toto_2"].fillna(erw("fk_toto_2"))     # Modell 2: ohne Festkurs der übliche Abstand
    kurve(df)
    return df


def kurve(df: pd.DataFrame) -> pd.DataFrame:
    """Nichtlineare Glieder von Modell 2 (M2_KURVE) in df schreiben; braucht l_toto, bew_5_2_rel, marktanteil, fav_rang.
    Fehlende Werte bleiben fehlend (zählen im Modell als Mittelwert)."""
    df["l_toto_q"] = (df["l_toto"] - L_TOTO_MITTE) ** 2
    df["bew_5_2_neg"] = df["bew_5_2_rel"].clip(upper=0.0)          # nur fallende Quote: eigene Steigung für Steamer
    df["l_marktanteil"] = _log_pos(df["marktanteil"])
    df["fav_rang_hinten"] = (_f(df["fav_rang"]) - FAV_RANG_KNICK).clip(lower=0.0)
    return df


def _skalierung(df: pd.DataFrame, namen: list[str]) -> tuple[dict, dict]:
    mittel, streuung = {}, {}
    for c in namen:
        x = df[c].astype(float)
        m = float(x.mean()) if x.notna().any() else 0.0
        s = float(x.std(ddof=0)) if x.notna().sum() > 1 else 0.0
        mittel[c], streuung[c] = round(m, 8), round(s if s > 1e-9 else 1.0, 8)
    return mittel, streuung


def _matrix(df: pd.DataFrame, namen: list[str], mittel: dict, streuung: dict) -> np.ndarray:
    """Standardisierte Merkmale; fehlende Werte zählen als Mittelwert (also 0)."""
    X = np.column_stack([((df[c].astype(float) - mittel[c]) / streuung[c]).fillna(0.0).to_numpy() for c in namen])
    return X.reshape(len(df), len(namen))


# ---------------------------------------------------------------- Modell 1: Rang-Logit mit Ausgangswert
def _softmax(eta, g) -> np.ndarray:
    G = pd.factorize(np.asarray(g))[0]
    eta = np.asarray(eta, dtype=float)
    eta = eta - pd.Series(eta).groupby(G).transform("max").to_numpy()
    e = np.exp(eta)
    return e / np.bincount(G, weights=e)[G]


def _clogit(off, F, y, g, gw, l2: float, iter_max: int = 60) -> tuple[np.ndarray, np.ndarray]:
    """Bedingtes Logit mit festem Ausgangswert off, Gruppengewichten gw (je Zeile, in der Gruppe gleich) und
    L2-Strafe um 0 (l2: eine Zahl oder je Spalte von F). y: Ereignis je Zeile, je Gruppe Summe 1 (totes Rennen:
    geteilt). Rückgabe: Gewichte, Standardfehler (aus der bestraften Hesse-Matrix)."""
    G = pd.factorize(np.asarray(g))[0]
    ng, k = G.max() + 1, F.shape[1]
    L = np.broadcast_to(np.asarray(l2, dtype=float), (k,))
    wg = np.zeros(ng)
    wg[G] = gw
    b = np.zeros(k)
    for _ in range(iter_max):
        p = _softmax(off + F @ b, G)
        EF = np.zeros((ng, k))
        np.add.at(EF, G, p[:, None] * F)
        grad = ((gw * y)[:, None] * F).sum(0) - (wg[:, None] * EF).sum(0) - L * b
        H = -(np.einsum("i,ij,ik->jk", gw * p, F, F) - (wg[:, None] * EF).T @ EF) - np.diag(L)
        schritt = np.linalg.solve(H, grad)
        b -= schritt
        if np.abs(schritt).max() < 1e-9:
            break
    se = np.sqrt(np.clip(np.diag(np.linalg.inv(-H)), 0, None))
    return b, se


def _m1_rennen(df: pd.DataFrame) -> pd.DataFrame:
    """Rennen, auf denen Modell 1 lernen kann: Sieger unter den Zeilen, Power-Siegchance bei allen Startern."""
    g = df["race_id"]
    ok = (df["sieg"].groupby(g).transform("sum") >= 1) & df["l_power"].notna().groupby(g).transform("all")
    return df[ok.astype(bool)]


def _lambda(lam) -> tuple[float, ...]:
    """λ_1 … λ_3 der Stufen (Q65): aus lam (Liste ab λ_1, z. B. einlauf.laden(base)["markt"]) oder die Vorgabe;
    λ_1 ist immer 1, damit die Stufe des Siegers auf der Skala der Siegchance bleibt."""
    lam = list(STUFEN_LAMBDA if lam is None else lam)
    lam = (lam + [lam[-1]] * 3)[:len(STUFEN_GEWICHTE)]
    return (1.0, *(float(x) for x in lam[1:]))


def stufen(df: pd.DataFrame, gewichte=STUFEN_GEWICHTE, lam=None) -> pd.DataFrame:
    """Rang-Logit: je Rennen Stufe k = 1, 2, 3 mit den Startern, die nicht vor Platz k ins Ziel kamen (ohne Platz:
    in jeder Stufe), Ereignis = Platz k (totes Rennen: geteilt), Gruppengewicht = Stufengewicht, `_lam` = λ_k (Q65)."""
    lam = _lambda(lam)
    teile = []
    pos = df["pos"].fillna(np.inf)
    for k, w in enumerate(gewichte, start=1):
        if w <= 0:
            continue
        d = df[pos >= k].copy()
        ev = (d["pos"] == k).astype(float)
        n_ev = ev.groupby(d["race_id"]).transform("sum")
        n = d.groupby("race_id")["race_id"].transform("size")
        d = d[(n_ev > 0) & (n >= 2)]
        d["_y"] = (ev / n_ev)[d.index]
        d["_g"] = d["race_id"].astype(str) + f"#{k}"
        d["_w"] = w
        d["_lam"] = lam[k - 1]
        teile.append(d)
    return pd.concat(teile) if teile else df.iloc[:0].assign(_y=[], _g=[], _w=[], _lam=[])


def _stufen_clogit(s: pd.DataFrame, F: np.ndarray, l2, power_fest: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Rang-Logit auf den Zeilen aus stufen(): Stärke in Stufe k = λ_k · (log p_power + F · b) (Q65); power_fest=False:
    ohne festen Ausgangswert, λ_k · F · b (der Anker steht dann als Spalten in F)."""
    la = s["_lam"].to_numpy(float)
    off = la * s["l_power"].to_numpy(float) if power_fest else np.zeros(len(s))
    return _clogit(off, la[:, None] * F, s["_y"].to_numpy(), s["_g"].to_numpy(), s["_w"].to_numpy(), l2)


def _mit_markt(d: pd.DataFrame) -> pd.DataFrame:
    """l_markt = log Markt-Siegchance 2 min (1 ÷ Toto-Quote, je Rennen über die Zeilen von d normiert)."""
    return d.assign(l_markt=np.log(_markt(d, f"toto_{LETZTE}")))


def m1_anpassen(df: pd.DataFrame, g: dict, l2: float = M1_STRAFE, gewichte=STUFEN_GEWICHTE, lam=None,
                anker: bool = True, merkmale: list[str] | None = None) -> dict:
    """Modell 1 auf grund()-Zeilen (mit pos, sieg); g: Geraden aus geraden(); lam: λ je Stufe (Liste ab λ_1, ohne:
    STUFEN_LAMBDA). anker=True (ab v4): Stärke in Stufe k = λ_k · (w_m · log Markt 2 min + w_p · log p_power +
    Merkmale · b), w_m und w_p ohne Strafe, b mit L2-Strafe l2; nur Rennen mit Toto-Quote 2 min bei allen Startern.
    anker=False (bis v3, Vergleich): λ_k · (log p_power + Merkmale · b) mit M1_ALT. b bleibt auf der Skala der
    Siegchance, die Vorhersage (Stufe 1) braucht λ nicht (Q65)."""
    lam = _lambda(lam)
    namen = list(merkmale if merkmale is not None else (M1_MERKMALE if anker else M1_ALT))
    d = _m1_rennen(relativ(df, g))
    if anker:
        d = _mit_markt(_markt_power_rennen(d))
    if d.empty:
        raise ValueError("Modell 1: kein Rennen mit Sieger und Power-Siegchance")
    mittel, streuung = _skalierung(d, namen)
    s = stufen(d, gewichte, lam)
    F = _matrix(s, namen, mittel, streuung)
    ank = None
    if anker:
        strafe = np.r_[np.full(len(M1_ANKER), ANKER_STRAFE), np.full(len(namen), float(l2))]
        b, se = _stufen_clogit(s, np.column_stack([s[M1_ANKER].to_numpy(float), F]), strafe, power_fest=False)
        ank = {"markt": round(float(b[0]), 6), "power": round(float(b[1]), 6),
               "markt_se": round(float(se[0]), 6), "power_se": round(float(se[1]), 6)}
        b, se = b[len(M1_ANKER):], se[len(M1_ANKER):]
    else:
        b, se = _stufen_clogit(s, F, l2)
    m1 = {"modell": 1, "merkmale": namen, "mittel": mittel, "streuung": streuung, "geraden": g,
          "koeffizienten": {c: round(float(v), 6) for c, v in zip(namen, b)},
          "standardfehler": {c: round(float(v), 6) for c, v in zip(namen, se)},
          "strafe": l2, "stufen_gewichte": list(gewichte), "stufen_lambda": list(lam), "rennen": int(d["race_id"].nunique()),
          "starter": int(len(d)), "ereignisse": int(s["_g"].nunique())}
    if ank:
        m1["anker"] = ank
    return m1


def _m1_vorhersage(m1: dict, d: pd.DataFrame) -> np.ndarray:
    """d: grund()-Zeilen; Markt-Siegchance je Rennen (Softmax über die Zeilen des Rennens)."""
    r = relativ(d, m1["geraden"])
    F = _matrix(r, m1["merkmale"], m1["mittel"], m1["streuung"])
    b = np.array([m1["koeffizienten"][c] for c in m1["merkmale"]])
    a = m1.get("anker")                                   # ab v4: Markt + Power; bis v3: Power mit Gewicht 1
    basis = (a["markt"] * _mit_markt(r)["l_markt"].to_numpy(float) + a["power"] * r["l_power"].to_numpy(float)
             if a else r["l_power"].to_numpy(float))
    return _softmax(basis + F @ b, r["race_id"].astype(str).to_numpy())


def _markt_power_rennen(df: pd.DataFrame) -> pd.DataFrame:
    """Rennen für „Markt + Power“: wie _m1_rennen, dazu Toto-Quote 2 min bei allen Startern."""
    d = _m1_rennen(df)
    ok = _f(d[f"toto_{LETZTE}"]).gt(0).groupby(d["race_id"]).transform("all")
    return d[ok.astype(bool)]


def _markt_power_matrix(d: pd.DataFrame) -> np.ndarray:
    """Spalten: log Markt-Siegchance 2 min (1 ÷ Toto, je Rennen normiert), log Power-Siegchance."""
    return np.column_stack([np.log(_markt(d, f"toto_{LETZTE}")), d["l_power"].to_numpy(float)])


def markt_power_anpassen(df: pd.DataFrame) -> dict | None:
    """Vergleichsmodell „Markt + Power“ (Q67): bedingtes Logit auf die Sieger mit freien Gewichten auf log Markt-
    Siegchance 2 min und log Power-Siegchance, ohne Ausgangswert und ohne Strafe. Zeigt, was Power über den Markt
    hinaus weiß und welches Verhältnis der Gewichte die Daten selbst wählen. Ab v4 ist „Markt + Power“ der Anker von
    Modell 1 (dort über die Plätze 1–3 geschätzt, hier nur über die Sieger).
    df: grund()-Zeilen mit sieg. None mit weniger als 2 Rennen."""
    d = _markt_power_rennen(df)
    if d["race_id"].nunique() < 2:
        return None
    g = d["race_id"].astype(str).to_numpy()
    s = d["sieg"].to_numpy(float)
    y = s / pd.Series(s).groupby(g).transform("sum").to_numpy()
    b, se = _clogit(np.zeros(len(d)), _markt_power_matrix(d), y, g, np.ones(len(d)), 1e-6)
    return {"markt": round(float(b[0]), 4), "power": round(float(b[1]), 4), "markt_se": round(float(se[0]), 4),
            "power_se": round(float(se[1]), 4), "rennen": int(d["race_id"].nunique())}


def _markt_power_vorhersage(w: dict, d: pd.DataFrame) -> np.ndarray:
    """Siegchance „Markt + Power“ je Zeile von d (grund()-Zeilen); ohne Toto-Quote 2 min im Rennen: NaN."""
    eta = _markt_power_matrix(d) @ np.array([w["markt"], w["power"]])
    return _softmax(eta, d["race_id"].astype(str).to_numpy())


def markt_siegchance(m1: dict, mk: pd.DataFrame) -> pd.Series:
    """Markt-Siegchance je Zeile von mk (toto_schatten.merkmale); Starter ohne Power-Siegchance: NaN."""
    d = grund(mk)
    ok = d["l_power"].notna() & d["l_toto"].notna()
    out = pd.Series(np.nan, index=mk.index)
    if ok.any():
        out[ok] = _m1_vorhersage(m1, d[ok])
    return out


# ---------------------------------------------------------------- Modell 2: Ridge auf die Spätbewegung
def _m2_ziel(d: pd.DataFrame) -> pd.Series:
    return np.log(_f(d["endquote"]) / _f(d[f"toto_{LETZTE}"]))


def m2_anpassen(df: pd.DataFrame, g: dict, l2: float = M2_STRAFE, merkmale: list[str] | None = None) -> dict:
    """Ridge mit standardisierten Merkmalen und unbestraftem Achsenabschnitt; danach Sieger-Abschlag auf den je
    Rennen normierten Prognosen (Q42, Q47). merkmale: Vorgabe M2_MERKMALE (M2_LINEAR = Vergleich ohne Kurven)."""
    namen = list(merkmale or M2_MERKMALE)
    d = relativ(df, g)
    d = d[_m2_ziel(d).notna() & d["l_toto"].notna()]
    if len(d) < 2:
        raise ValueError("Modell 2: keine Starter mit Endquote und Toto-Quote 2 min")
    mittel, streuung = _skalierung(d, namen)
    X, y = _matrix(d, namen, mittel, streuung), _m2_ziel(d).to_numpy()
    a0 = float(y.mean())
    Xc = X - X.mean(0)
    A = Xc.T @ Xc + l2 * np.eye(X.shape[1])
    b = np.linalg.solve(A, Xc.T @ (y - a0))
    a = a0 - float(X.mean(0) @ b)
    res = y - a - X @ b
    Ai = np.linalg.inv(A)
    dof = float(np.trace(Ai @ (Xc.T @ Xc))) + 1
    s2 = float(res @ res) / max(1.0, len(y) - dof)
    se = np.sqrt(np.clip(np.diag(s2 * Ai @ (Xc.T @ Xc) @ Ai), 0, None))
    m2 = {"modell": 2, "merkmale": namen, "mittel": mittel, "streuung": streuung, "geraden": g,
          "achsenabschnitt": round(a, 6), "koeffizienten": {c: round(float(v), 6) for c, v in zip(namen, b)},
          "standardfehler": {c: round(float(v), 6) for c, v in zip(namen, se)}, "strafe": l2,
          "rennen": int(d["race_id"].nunique()), "starter": int(len(d)),
          "r2": round(1 - float(res @ res) / max(1e-12, float(((y - a0) ** 2).sum())), 4), "sieger_abschlag": 1.0}
    prog = _m2_vorhersage(m2, d)
    s = d["sieg"].to_numpy() == 1
    q = d["endquote"].to_numpy(float)[s] / prog[s]
    m2["sieger_abschlag"] = round(float((q.sum() + ABSCHLAG_BREMSE) / (len(q) + ABSCHLAG_BREMSE)), 6)
    m2["sieger_n"] = int(s.sum())
    return m2


def _m2_vorhersage(m2: dict, d: pd.DataFrame) -> np.ndarray:
    """d: grund()-Zeilen; Endquote-Prognose je Zeile, je Rennen so skaliert, dass Σ 1 ÷ Prognose = Σ 1 ÷ Toto 2 min."""
    r = relativ(d, m2["geraden"])
    X = _matrix(r, m2["merkmale"], m2["mittel"], m2["streuung"])
    b = np.array([m2["koeffizienten"][c] for c in m2["merkmale"]])
    q2 = r[f"toto_{LETZTE}"].to_numpy(float)
    roh = q2 * np.exp(m2["achsenabschnitt"] + X @ b)
    g = r["race_id"].astype(str).to_numpy()
    fak = pd.Series(1 / roh).groupby(g).transform("sum").to_numpy() / pd.Series(1 / q2).groupby(g).transform("sum").to_numpy()
    return roh * fak


def endquote_prognose(m2: dict, mk: pd.DataFrame) -> pd.Series:
    """Endquote-Prognose je Zeile von mk (toto_schatten.merkmale); ohne Toto-Quote 2 min: NaN."""
    d = grund(mk)
    ok = d["l_toto"].notna()
    out = pd.Series(np.nan, index=mk.index)
    if ok.any():
        out[ok] = _m2_vorhersage(m2, d[ok])
    return out


# ---------------------------------------------------------------- Prüfung: rollierend je Woche
def _woche(df: pd.DataFrame) -> np.ndarray:
    return pd.to_datetime(df["tag"]).dt.to_period("W").astype(str).to_numpy()


def _ll_sieger(p, d: pd.DataFrame) -> pd.Series:
    """−log Siegchance des Siegers je Rennen (totes Rennen: Mittel über die Sieger)."""
    s = d["sieg"].to_numpy() == 1
    return pd.Series(-np.log(np.clip(np.asarray(p, float)[s], 1e-12, 1))).groupby(d["race_id"].to_numpy()[s]).mean()


def _markt(d: pd.DataFrame, spalte: str) -> np.ndarray:
    q = _f(d[spalte]).fillna(_f(d[f"toto_{LETZTE}"])).to_numpy()
    return _softmax(-np.log(q), d["race_id"].astype(str).to_numpy())


def _paar(a: pd.Series, b: pd.Series) -> dict:
    """Mittlere Differenz a − b mit Standardfehler und z (gepaart)."""
    x = (a - b).dropna()
    if len(x) < 2:
        return {"n": int(len(x))}
    se = float(x.std(ddof=1) / np.sqrt(len(x)))
    return {"n": int(len(x)), "differenz": round(float(x.mean()), 4), "se": round(se, 4),
            "z": round(float(x.mean()) / se, 2) if se > 0 else 0.0}


def _rollierend(df: pd.DataFrame, l1: float, l2: float, pruefen: Callable[[], None],
                starter: list | None = None, lam=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Jede Woche ab der zweiten mit Modellen aus allen Wochen davor vorhersagen. Rückgabe: je Rennen Log-Loss des
    Siegers (Modell 1, Sieg-Fassung, Power, Markt 2 min, Markt Endquote) und je Starter Prognose von Modell 2 (mit
    dessen Merkmalen, relativ wie im Modell). starter: Liste, an die je Woche die Starter-Vorhersagen von Modell 1 mit
    dessen Merkmalen angehängt werden (für geradlinig())."""
    w = _woche(df)
    r1, r2 = [], []
    for wo in sorted(set(w))[1:]:
        pruefen()
        vor, hier = df[w < wo], df[w == wo]
        g = geraden(vor)
        m1v, hm = _markt_power_rennen(vor), _markt_power_rennen(hier)   # alle Vergleiche auf denselben Rennen
        if m1v["race_id"].nunique() >= 2 and not hm.empty:
            p1 = _m1_vorhersage(m1_anpassen(vor, g, l1, lam=lam), hm)
            mp = markt_power_anpassen(vor)
            if starter is not None:
                r = relativ(hm, g)
                starter.append(r[M1_PRUEFEN].assign(woche=wo, sieg=r["sieg"].to_numpy(), p=p1))
            ll = pd.DataFrame({
                "modell": _ll_sieger(p1, hm),
                "modell_alt": _ll_sieger(_m1_vorhersage(m1_anpassen(vor, g, l1, lam=lam, anker=False), hm), hm),
                "nur_sieg": _ll_sieger(_m1_vorhersage(m1_anpassen(vor, g, l1, (1.0, 0.0, 0.0)), hm), hm),
                "harville": _ll_sieger(_m1_vorhersage(m1_anpassen(vor, g, l1, lam=(1.0, 1.0, 1.0)), hm), hm),
                "power": _ll_sieger(_softmax(hm["l_power"].to_numpy(), hm["race_id"].astype(str).to_numpy()), hm),
                "karte": _ll_sieger(_softmax((hm["l_power"] + hm["l_schicht"]).to_numpy(),
                                             hm["race_id"].astype(str).to_numpy()), hm),
                "gleich": _ll_sieger(_softmax(np.zeros(len(hm)), hm["race_id"].astype(str).to_numpy()), hm),
                "markt_2": _ll_sieger(_markt(hm, f"toto_{LETZTE}"), hm),
                "markt_power": (_ll_sieger(_markt_power_vorhersage(mp, hm), hm) if mp else np.nan),
                "markt_end": _ll_sieger(_markt(hm, "endquote"), hm)})
            ll["woche"] = wo
            ll["lern_rennen"] = int(m1v["race_id"].nunique())
            ll["lern_tage"] = int(vor["tag"].dt.date.nunique())
            r1.append(ll)
        h2 = hier[_m2_ziel(hier).notna() & hier["l_toto"].notna()]
        if not h2.empty and _m2_ziel(vor).notna().sum() >= 10:
            m2 = m2_anpassen(vor, g, l2)
            ml = m2_anpassen(vor, g, l2, M2_LINEAR)                  # Vergleich: dasselbe ohne nichtlineare Glieder
            r = relativ(h2, g)
            r2.append(pd.DataFrame({"woche": wo, "sieg": h2["sieg"].to_numpy(), "eq": h2["endquote"].to_numpy(float),
                                    "q2": h2[f"toto_{LETZTE}"].to_numpy(float), "prog": _m2_vorhersage(m2, h2),
                                    "abschlag": m2["sieger_abschlag"], "prog_linear": _m2_vorhersage(ml, h2),
                                    "abschlag_linear": ml["sieger_abschlag"], "l_toto": r["l_toto"].to_numpy(),
                                    "lern_starter": int(_m2_ziel(vor).notna().sum()),
                                    **{c: r[c].to_numpy(float) for c in M2_MERKMALE}}))
    return (pd.concat(r1) if r1 else pd.DataFrame()), (pd.concat(r2, ignore_index=True) if r2 else pd.DataFrame())


def anteile(log_loss: dict) -> dict | None:
    """Erklärungsanteile von Modell 1 auf den Prüfrennen: Gewinn an Log-Loss gegenüber „alle gleich“ (jedes Pferd
    1 ÷ Starter), aufgeteilt in Power-Siegchance, Schichten der Karte (Modell-Siegchance der Karte gegen Power:
    Kommentar, Prognose, Value mit κ; der Schlüssel heißt aus Verträglichkeit value_faktor_schichten) und das, was
    Modell 1 mit Markt und Verlauf dazugewinnt (darin auch l_vf). Summe 1; ein negativer Anteil heißt: dieser Schritt
    hat auf den Prüfrennen geschadet. Power steht zuerst und bekommt damit alles, was es mit dem Markt gemeinsam weiß;
    die Gegenrechnung mit dem Markt zuerst ist anteile_markt_zuerst() (Q67)."""
    try:
        g, pw, k, m = (float(log_loss[x]) for x in ("gleich", "power", "karte", "modell"))
    except (KeyError, TypeError, ValueError):
        return None
    ges = g - m
    if not ges > 1e-9:
        return None
    return {"gesamt": round(ges, 4), "power": round((g - pw) / ges, 3),
            "value_faktor_schichten": round((pw - k) / ges, 3), "markt_verlauf": round((k - m) / ges, 3)}


def anteile_markt_zuerst(log_loss: dict) -> dict | None:
    """Erklärungsanteile in der Gegenrichtung (Q67): Gewinn an Log-Loss gegenüber „alle gleich“, aufgeteilt in Markt
    2 min allein, was Power über den Markt hinaus dazugewinnt („Markt + Power“ gegen Markt 2 min) und was Modell 1
    darüber hinaus dazugewinnt (Verlauf, Quotenfall, Value-Faktor, Plätze 2–3; bis v3 auch die Strafe zu Power hin).
    Summe 1; negativ heißt: dieser Schritt hat auf den Prüfrennen geschadet."""
    try:
        g, mk, mp, m = (float(log_loss[x]) for x in ("gleich", "markt_2", "markt_power", "modell"))
    except (KeyError, TypeError, ValueError):
        return None
    ges = g - m
    if not ges > 1e-9 or any(math.isnan(x) for x in (g, mk, mp, m)):
        return None
    return {"gesamt": round(ges, 4), "markt": round((g - mk) / ges, 3), "power_ueber_markt": round((mk - mp) / ges, 3),
            "modell_1_darueber": round((mp - m) / ges, 3)}


def _pruefung(ll: pd.DataFrame, p2: pd.DataFrame) -> dict:
    out: dict = {"modell_1": {"rennen": 0}, "modell_2": {"starter": 0}, "je_woche": je_woche(ll, p2)}
    if not ll.empty:
        out["modell_1"] = {"rennen": int(len(ll)), "wochen": int(ll["woche"].nunique()),
                           "log_loss": {k: round(float(ll[k].mean()), 4)
                                        for k in ("modell", "modell_alt", "nur_sieg", "harville", "power", "karte",
                                                  "gleich", "markt_2", "markt_power", "markt_end") if k in ll},
                           "gegen_markt_2": _paar(ll["modell"], ll["markt_2"]),
                           "gegen_power": _paar(ll["modell"], ll["power"]),
                           "rang_gegen_sieg": _paar(ll["modell"], ll["nur_sieg"]),
                           "lambda_gegen_harville": _paar(ll["modell"], ll["harville"])}
        if "modell_alt" in ll:                                      # Umbau v4: Anker Markt + Power gegen Power
            out["modell_1"]["gegen_alt"] = _paar(ll["modell"], ll["modell_alt"])
        out["modell_1"]["anteile"] = anteile(out["modell_1"]["log_loss"])
        voll = ll.dropna(subset=["markt_2", "markt_power"])            # Gegenrechnung nur auf denselben Rennen (Q67)
        if len(voll):
            out["modell_1"]["power_ueber_markt"] = _paar(voll["markt_power"], voll["markt_2"])
            out["modell_1"]["gegen_markt_power"] = _paar(voll["modell"], voll["markt_power"])
            out["modell_1"]["anteile_markt_zuerst"] = anteile_markt_zuerst(
                {k: float(voll[k].mean()) for k in ("gleich", "markt_2", "markt_power", "modell")})
            out["modell_1"]["anteile_markt_zuerst_rennen"] = int(len(voll))
    if not p2.empty:
        fm = np.abs(np.log(p2["eq"] / p2["prog"]))
        fp = np.abs(np.log(p2["eq"] / p2["q2"]))
        s = p2["sieg"] == 1
        fs = np.abs(np.log(p2["eq"] / (p2["prog"] * p2["abschlag"])))[s]
        out["modell_2"] = {"starter": int(len(p2)), "sieger": int(s.sum()), "wochen": int(p2["woche"].nunique()),
                           "fehler_alle": {"modell": round(float(fm.mean()), 4), "platzhalter": round(float(fp.mean()), 4)},
                           "gegen_platzhalter_alle": _paar(fm, fp)}
        lin = "prog_linear" in p2                                   # Vergleich mit Modell 2 ohne nichtlineare Glieder
        if lin:
            fl = np.abs(np.log(p2["eq"] / p2["prog_linear"]))
            fls = np.abs(np.log(p2["eq"] / (p2["prog_linear"] * p2["abschlag_linear"])))[s]
            out["modell_2"]["fehler_alle"]["linear"] = round(float(fl.mean()), 4)
            out["modell_2"]["gegen_linear_alle"] = _paar(fm, fl)
        if s.sum():
            out["modell_2"]["fehler_sieger"] = {"modell": round(float(fs.mean()), 4),
                                                "platzhalter": round(float(fp[s].mean()), 4)}
            out["modell_2"]["gegen_platzhalter_sieger"] = _paar(fs, fp[s])
            if lin:
                out["modell_2"]["fehler_sieger"]["linear"] = round(float(fls.mean()), 4)
                out["modell_2"]["gegen_linear_sieger"] = _paar(fs, fls)
    return out


WOCHE_LL = ("modell", "modell_alt", "power", "markt_2", "markt_power", "markt_end")   # Log-Loss je Testwoche


def je_woche(ll: pd.DataFrame, p2: pd.DataFrame) -> list[dict]:
    """Die rollierende Prüfung je Testwoche: womit gelernt (Tage, Rennen bzw. Starter davor) und wie gut vorhergesagt
    (Modell 1: Log-Loss des Siegers gegen Power, Markt 2 min, Markt + Power, Endquote; Modell 2: mittlerer
    |log-Fehler| gegen Platzhalter und geradliniges Modell, alle Starter und Sieger)."""
    wochen = sorted((set(ll["woche"]) if not ll.empty else set()) | (set(p2["woche"]) if not p2.empty else set()))
    out = []
    for wo in wochen:
        z: dict = {"woche": str(wo)}
        w1 = ll[ll["woche"] == wo] if not ll.empty else ll
        if len(w1):
            z["m1"] = {"rennen": int(len(w1)), "lern_tage": int(w1["lern_tage"].iloc[0]),
                       "lern_rennen": int(w1["lern_rennen"].iloc[0]),
                       "log_loss": {k: (round(float(w1[k].mean()), 4) if k in w1 and w1[k].notna().any() else None)
                                    for k in WOCHE_LL},
                       "gegen_power": _paar(w1["modell"], w1["power"]),
                       "gegen_markt_power": _paar(w1["modell"], w1["markt_power"])}
        w2 = p2[p2["woche"] == wo] if not p2.empty else p2
        if len(w2):
            s = w2["sieg"] == 1
            fm = np.abs(np.log(w2["eq"] / w2["prog"]))
            fp = np.abs(np.log(w2["eq"] / w2["q2"]))
            m2 = {"starter": int(len(w2)), "sieger": int(s.sum()), "lern_starter": int(w2["lern_starter"].iloc[0]),
                  "fehler_alle": {"modell": round(float(fm.mean()), 4), "platzhalter": round(float(fp.mean()), 4)}}
            if "prog_linear" in w2:
                m2["fehler_alle"]["linear"] = round(float(np.abs(np.log(w2["eq"] / w2["prog_linear"])).mean()), 4)
            if s.any():
                fs = np.abs(np.log(w2["eq"] / (w2["prog"] * w2["abschlag"])))[s]
                m2["fehler_sieger"] = {"modell": round(float(fs.mean()), 4), "platzhalter": round(float(fp[s].mean()), 4)}
                if "prog_linear" in w2:
                    m2["fehler_sieger"]["linear"] = round(float(np.abs(np.log(
                        w2["eq"] / (w2["prog_linear"] * w2["abschlag_linear"])))[s].mean()), 4)
            z["m2"] = m2
        out.append(z)
    return out


def je_woche_text(wochen: list[dict]) -> str:
    """je_woche() lesbar für die Konsole."""
    f = lambda x: "–" if x is None else f"{x:.3f}"
    zeilen = ["Modell 1 (Log-Loss des Siegers, kleiner = besser)",
              f"{'Testwoche':<23} {'gelernt':>16} {'Rennen':>6} {'Modell 1':>8} {'M1 alt':>6} {'Power':>6} "
              f"{'Markt 2':>7} {'M+Power':>7} {'Endq.':>6}  {'M1 − Power':<17} M1 − M+Power"]
    for z in wochen:
        m = z.get("m1")
        if not m:
            continue
        l = m["log_loss"]
        dz = lambda g: f"{g['differenz']:+.3f} (z {g['z']:+.1f})" if g and "differenz" in g else "–"
        zeilen.append(f"{z['woche']:<23} {m['lern_tage']:>3} T · {m['lern_rennen']:>4} R {m['rennen']:>6} "
                      f"{f(l['modell']):>8} {f(l.get('modell_alt')):>6} {f(l['power']):>6} {f(l['markt_2']):>7} "
                      f"{f(l['markt_power']):>7} {f(l['markt_end']):>6}  {dz(m['gegen_power']):<17} "
                      f"{dz(m.get('gegen_markt_power'))}")
    zeilen += ["", "Modell 2 (mittlerer |log-Fehler| der Endquote: Modell / geradlinig / Platzhalter)",
               f"{'Testwoche':<23} {'gelernt':>9} {'Starter':>7} {'alle':>23} {'Sieger':>6} {'Sieger':>23}"]
    for z in wochen:
        m = z.get("m2")
        if not m:
            continue
        a, sg = m["fehler_alle"], m.get("fehler_sieger") or {}
        drei = lambda d: f"{f(d.get('modell'))} / {f(d.get('linear'))} / {f(d.get('platzhalter'))}"
        zeilen.append(f"{z['woche']:<23} {m['lern_starter']:>7} S {m['starter']:>7} {drei(a):>23} {m['sieger']:>6} "
                      f"{drei(sg) if sg else '–':>23}")
    return "\n".join(zeilen)


def wochen_jetzt(base, tag: date | None = None, log=print) -> list[dict]:
    """Die rollierende Prüfung je Testwoche auf allen Daten vor tag (Vorgabe: heute), ohne etwas zu schreiben;
    Strafen wie im Training (fest bis CV_AB_TAGE, sonst die der jüngsten Version)."""
    tag = tag or date.today()
    roh = daten(base, tag, log=log)
    if roh.empty:
        return []
    df = grund(roh)
    l1, l2 = M1_STRAFE, M2_STRAFE
    vs = versionen(base)
    if vs:
        m1, m2 = laden(base, vs[-1])
        l1, l2 = float(m1.get("strafe", l1)), float(m2.get("strafe", l2))
    ll, p2 = _rollierend(df, l1, l2, lambda: None, lam=einlauf.laden(base)["markt"])
    return je_woche(ll, p2)


def _kreuzvalidierung(df: pd.DataFrame, pruefen, lam=None) -> dict:
    """Zeitliche Kreuzvalidierung (Q20): je Vielfaches der festen Strafe rollierend vorhersagen, die Strafe mit dem
    kleinsten Fehler gewinnt (Modell 1: Log-Loss des Siegers, Modell 2: mittlerer quadratischer log-Fehler)."""
    erg = {}
    for f in CV_FAKTOREN:
        ll, p2 = _rollierend(df, M1_STRAFE * f, M2_STRAFE * f, pruefen, lam=lam)
        erg[f] = (float(ll["modell"].mean()) if not ll.empty else np.inf,
                  float((np.log(p2["eq"] / p2["prog"]) ** 2).mean()) if not p2.empty else np.inf)
    f1 = min(erg, key=lambda f: erg[f][0])
    f2 = min(erg, key=lambda f: erg[f][1])
    return {"m1": M1_STRAFE * f1, "m2": M2_STRAFE * f2,
            "gitter": {str(f): {"m1_log_loss": round(v[0], 4), "m2_mse": round(v[1], 5)} for f, v in erg.items()}}


def strafen(df: pd.DataFrame, faktoren=STRAFEN_FAKTOREN, lam=None, pruefen=lambda: None) -> pd.DataFrame:
    """Rollierende Prüfung von Modell 1 je Stärke der Strafe auf den Zusatzmerkmalen (Vielfache von M1_STRAFE und
    „nur Anker“ = Markt + Power über die Plätze 1–3), dazu „Markt + Power“ nur auf die Sieger und Power. Alle auf
    denselben Rennen (Toto-Quote 2 min bei allen Startern). Rückgabe je Prüfrennen der Log-Loss des Siegers je
    Spalte (x1, x4, …, anker, markt_power, power) mit woche und lern_rennen."""
    w = _woche(df)
    teile = []
    for wo in sorted(set(w))[1:]:
        pruefen()
        vor, hier = df[w < wo], df[w == wo]
        mv, hm = _markt_power_rennen(vor), _markt_power_rennen(hier)
        if mv["race_id"].nunique() < 2 or hm.empty:
            continue
        g = geraden(vor)
        gr = hm["race_id"].astype(str).to_numpy()
        ll = {f"x{f:g}": _ll_sieger(_m1_vorhersage(m1_anpassen(vor, g, M1_STRAFE * f, lam=lam), hm), hm)
              for f in faktoren}
        ll["anker"] = _ll_sieger(_m1_vorhersage(m1_anpassen(vor, g, NUR_ANKER, lam=lam), hm), hm)
        mp = markt_power_anpassen(vor)
        ll["markt_power"] = _ll_sieger(_markt_power_vorhersage(mp, hm), hm) if mp else np.nan
        ll["power"] = _ll_sieger(_softmax(hm["l_power"].to_numpy(), gr), hm)
        t = pd.DataFrame(ll)
        t["woche"], t["lern_rennen"] = wo, int(mv["race_id"].nunique())
        teile.append(t)
    return pd.concat(teile) if teile else pd.DataFrame()


def strafen_text(ll: pd.DataFrame, faktoren=STRAFEN_FAKTOREN) -> str:
    """Tabelle zu strafen(): je Testwoche und gesamt, dazu jede Spalte gegen „nur Anker“ (gepaart, mit z)."""
    if ll.empty:
        return "Modell 1 je Strafe: keine Prüfwoche (zu wenige Daten)."
    sp = [f"x{f:g}" for f in faktoren] + ["anker", "markt_power", "power"]
    kopf = [f"×{f:g}" for f in faktoren] + ["nur Anker", "M+Power", "Power"]
    f3 = lambda x: f"{x:.3f}" if pd.notna(x) else "–"
    zeilen = [f"Modell 1 je Strafe auf den Zusatzmerkmalen (×1 = {M1_STRAFE:g}; Log-Loss des Siegers, kleiner = besser)",
              f"{'Testwoche':<23} {'gelernt':>8} {'Rennen':>6} " + " ".join(f"{k:>9}" for k in kopf)]
    for wo, w1 in ll.groupby("woche", sort=True):
        zeilen.append(f"{wo:<23} {int(w1['lern_rennen'].iloc[0]):>6} R {len(w1):>6} "
                      + " ".join(f"{f3(w1[c].mean()):>9}" for c in sp))
    zeilen.append(f"{'gesamt':<23} {'':>8} {len(ll):>6} " + " ".join(f"{f3(ll[c].mean()):>9}" for c in sp))
    gg = []
    for c, k in zip(sp, kopf):
        if c == "anker":
            continue
        d = _paar(ll[c], ll["anker"])
        if "differenz" in d:
            gg.append(f"{k} {d['differenz']:+.3f} (z {d['z']:+.1f})")
    zeilen.append("gegen nur Anker: " + " · ".join(gg))
    m = {k: ll[c].mean() for c, k in zip(sp[:len(faktoren) + 1], kopf[:len(faktoren) + 1])}
    zeilen.append(f"kleinster Log-Loss in Modell 1: {min(m, key=m.get)} ({m[min(m, key=m.get)]:.3f})")
    return "\n".join(zeilen)


def strafen_jetzt(base, tag: date | None = None, faktoren=STRAFEN_FAKTOREN, log=print) -> pd.DataFrame:
    """strafen() auf allen Daten vor tag (Vorgabe: heute), ohne etwas zu schreiben."""
    roh = daten(base, tag or date.today(), log=log)
    if roh.empty:
        return pd.DataFrame()
    return strafen(grund(roh), faktoren, lam=einlauf.laden(base)["markt"])


# ---------------------------------------------------------------- Prüfung: wirkt ein Merkmal geradlinig?
def _stufen_von(x: pd.Series, k: int = GERADLINIG_STUFEN) -> pd.Series:
    """Stufe je Zeile: bei höchstens k verschiedenen Werten der Wert selbst, sonst k gleich große Stufen nach Rang;
    fehlende Werte als eigene Stufe „fehlt“. Bezeichnung „von … bis“ (Werte wie im Modell, vor dem Standardisieren)."""
    x = pd.to_numeric(x, errors="coerce").astype(float)
    out = pd.Series("fehlt", index=x.index, dtype=object)
    ok = x.notna()
    if not ok.any():
        return out
    werte = np.sort(x[ok].unique())
    if len(werte) <= k:
        out[ok] = x[ok].map(lambda v: f"{v:g}")
        return out
    nr = pd.qcut(x[ok].rank(method="first"), k, labels=False)
    grenzen = x[ok].groupby(nr).agg(["min", "max"])
    out[ok] = nr.map(lambda i: f"{i + 1}: {grenzen.loc[i, 'min']:.3g} … {grenzen.loc[i, 'max']:.3g}")
    return out


def _gruppen(d: pd.DataFrame) -> dict[str, pd.Series]:
    fav = np.exp(d["l_toto"]) < FAVORIT_BIS
    return {"alle": pd.Series(True, index=d.index), "favoriten": fav, "aussenseiter": ~fav & d["l_toto"].notna()}


def geradlinig(s1: pd.DataFrame, p2: pd.DataFrame, k: int = GERADLINIG_STUFEN) -> dict:
    """Ob die Merkmale geradlinig wirken, auf den rollierenden Vorhersagen (nicht auf den Lerndaten): je Merkmal k
    Stufen, je Stufe – getrennt für alle Starter, Favoriten (Toto 2 min < FAVORIT_BIS) und Außenseiter –
    Modell 1: Sieger tatsächlich ÷ laut Modell (A/E) mit z = (T − E) ÷ √Σp(1 − p);
    Modell 2: tatsächliche ÷ vorhergesagte Endquote im geometrischen Mittel (Faktor), z der Abweichung vom Mittel der
    Gruppe. Liegen die Stufen eines Merkmals nicht alle um 1, wirkt es nicht geradlinig (Schwelle, Kurve, Wechsel-
    wirkung mit der Quotenhöhe). „auffaellig“: Stufen mit |z| ≥ GERADLINIG_Z und mindestens GERADLINIG_MIN_STARTER
    Startern (Modell 1 zusätzlich GERADLINIG_MIN_ERWARTET erwarteten Siegern); kleinere Stufen stehen nur in der
    Tabelle."""
    out: dict = {"modell_1": {}, "modell_2": {}, "auffaellig": []}
    if not s1.empty:
        out["modell_1_sieger"] = int(s1["sieg"].sum())
        for c in [c for c in M1_PRUEFEN if c in s1]:
            st = _stufen_von(s1[c], k)
            tab = {}
            for gname, gmask in _gruppen(s1).items():
                d = s1[gmask]
                zeilen = []
                for stufe, x in d.groupby(st[gmask], sort=True):
                    t, e = float(x["sieg"].sum()), float(x["p"].sum())
                    v = float((x["p"] * (1 - x["p"])).sum())
                    z = (t - e) / math.sqrt(v) if v > 0 else 0.0
                    zeilen.append({"stufe": stufe, "starter": int(len(x)), "sieger": int(t), "erwartet": round(e, 2),
                                   "ae": round(t / e, 3) if e > 0 else None, "z": round(z, 2)})
                    if abs(z) >= GERADLINIG_Z and len(x) >= GERADLINIG_MIN_STARTER and e >= GERADLINIG_MIN_ERWARTET:
                        out["auffaellig"].append(f"M1 {c} [{gname}] {stufe}: A/E {t / e:.2f} (z {z:+.1f})")
                tab[gname] = zeilen
            out["modell_1"][c] = tab
    if not p2.empty:
        res = np.log(p2["eq"] / p2["prog"])
        out["modell_2_starter"] = int(res.notna().sum())
        for c in M2_MERKMALE:
            st = _stufen_von(p2[c], k)
            tab = {}
            for gname, gmask in _gruppen(p2).items():
                rg = res[gmask].dropna()
                mitte = float(rg.mean()) if len(rg) else 0.0
                zeilen = []
                for stufe, x in rg.groupby(st[gmask].loc[rg.index], sort=True):
                    se = float(x.std(ddof=1) / math.sqrt(len(x))) if len(x) > 1 else 0.0
                    z = (float(x.mean()) - mitte) / se if se > 0 else 0.0
                    zeilen.append({"stufe": stufe, "starter": int(len(x)), "faktor": round(math.exp(float(x.mean())), 3),
                                   "z": round(z, 2)})
                    if abs(z) >= GERADLINIG_Z and len(x) >= GERADLINIG_MIN_STARTER:
                        out["auffaellig"].append(f"M2 {c} [{gname}] {stufe}: Endquote ÷ Prognose "
                                                 f"{math.exp(float(x.mean())):.2f} (z {z:+.1f})")
                tab[gname] = zeilen
            out["modell_2"][c] = tab
    return out


def geradlinig_text(g: dict, merkmal: str | None = None, gruppe: str = "alle") -> str:
    """Die Tabellen aus geradlinig() lesbar (für die Konsole); merkmal: nur dieses, gruppe: alle/favoriten/aussenseiter."""
    zeilen = []
    for m, kopf in (("modell_1", "A/E"), ("modell_2", "Endquote ÷ Prognose")):
        for c, tab in g.get(m, {}).items():
            if merkmal and c != merkmal:
                continue
            zeilen.append(f"{'M1' if m == 'modell_1' else 'M2'} {c} [{gruppe}] – {kopf}")
            for z in tab.get(gruppe, []):
                wert = z["ae"] if m == "modell_1" else z["faktor"]
                mehr = f", Sieger {z['sieger']}/{z['erwartet']}" if m == "modell_1" else ""
                zeilen.append(f"   {z['stufe']:<28} {wert if wert is not None else '–':>6}  z {z['z']:+5.1f}"
                              f"  (n {z['starter']}{mehr})")
    zeilen.append("Auffällig: " + ("; ".join(g.get("auffaellig", [])) or "nichts"))
    return "\n".join(zeilen)


# ---------------------------------------------------------------- Diagnose des ersten Laufs
def diagnose(df: pd.DataFrame, g: dict) -> dict:
    """Wie groß die Hauptprobleme sind (Q42, Q44) und wie die Quotenfall-Kennzeichen wirken (Q46, Q54)."""
    out: dict = {"steigungen": {k: v["c"] for k, v in g.items()}}
    lq = _m2_ziel(df)
    s = df["sieg"] == 1
    out["log_endquote_zu_toto_2"] = {"alle": round(float(lq.mean()), 4), "sieger": round(float(lq[s].mean()), 4)}
    m = _m1_rennen(df)
    if not m.empty:
        g_ = m["race_id"].astype(str).to_numpy()
        out["log_loss_in_stichprobe"] = {"power": round(float(_ll_sieger(_softmax(m["l_power"].to_numpy(), g_), m).mean()), 4),
                                         "markt_2": round(float(_ll_sieger(_markt(m, f"toto_{LETZTE}"), m).mean()), 4),
                                         "markt_end": round(float(_ll_sieger(_markt(m, "endquote"), m).mean()), 4)}
        mp = markt_power_anpassen(df)                       # welches Verhältnis Markt : Power die Daten wählen (Q67)
        if mp:
            mr = _markt_power_rennen(m)
            out["markt_power"] = {**mp, "log_loss": round(float(_ll_sieger(_markt_power_vorhersage(mp, mr), mr).mean()), 4)}
    fav = _f(df[f"toto_{LETZTE}"]) < FAVORIT_BIS
    r = relativ(df, g)
    out["favoriten_fall_125"] = {"roh": round(float(_f(df.loc[fav, "fall_125"]).mean()), 3) if fav.any() else None,
                                 "relativ": round(float(r.loc[fav, "fall_125_rel"].mean()), 3) if fav.any() else None,
                                 "favoriten": int(fav.sum())}
    out["anteil_fall"] = {k: round(float(r[k].mean()), 3) for k in ("fall_125_rel", "fall_160_rel")}
    return out


# ---------------------------------------------------------------- Training
def faellig(base, tag: date) -> tuple[bool, str]:
    """Ob heute trainiert wird: das erste Mal, sobald ERSTES_NACH_TAGEN Tage seit der ersten Toto-Datei vergangen
    sind, danach jeden Montag; nie zweimal am selben Tag (Fortsetzung nach einer Pause der VM)."""
    tage = toto_tage(base)
    if not tage:
        return False, "noch keine Toto-Daten"
    vs = versionen(base)
    if vs:
        m1, _ = laden(base, vs[-1])
        if str(m1.get("trainiert_am", ""))[:10] == str(tag):
            return False, f"heute schon trainiert (v{vs[-1]})"
        if tag.weekday() != MONTAG:
            return False, "kein Montag"
        return True, "Montag"
    if (tag - tage[0]).days < ERSTES_NACH_TAGEN:
        return False, f"erstes Training ab {tage[0] + timedelta(days=ERSTES_NACH_TAGEN):%d.%m.%Y}"
    return True, "erstes Training"


def trainieren(base, tag: date, frist: datetime | None = None, uhr: Callable[[], datetime] | None = None,
               log=print) -> dict:
    """Beide Modelle auf allen Tagen vor tag trainieren und als neue Version ablegen. Feste Strafe bis CV_AB_TAGE Tage
    Daten, danach zeitliche Kreuzvalidierung; dazu die rollierende Prüfung gegen Platzhalter und Markt 2 min.
    frist: wird sie überschritten, bricht das Training ab (Zeitlimit) und schreibt nichts."""
    uhr = uhr or (lambda: datetime.now((frist.tzinfo if frist else None)))

    def pruefen():
        if frist is not None and uhr() > frist:
            raise Zeitlimit(f"Frist {frist:%H:%M} überschritten")

    roh = daten(base, tag, log=log)
    if roh.empty:
        raise ValueError("keine Trainingsdaten (Toto-Datei, Karte und Ergebnis)")
    df = grund(roh)
    lam = einlauf.laden(base)["markt"]                    # λ der Stufen von Modell 1 (Q65)
    pruefen()
    tage = sorted(df["tag"].dt.date.unique())
    spanne = (tage[-1] - tage[0]).days + 1
    if spanne >= CV_AB_TAGE:
        cv = _kreuzvalidierung(df, pruefen, lam)
        l1, l2, art = cv["m1"], cv["m2"], "kreuzvalidierung"
    else:
        cv, l1, l2, art = None, M1_STRAFE, M2_STRAFE, "fest"
    pruefen()
    s1: list = []
    ll, p2 = _rollierend(df, l1, l2, pruefen, starter=s1, lam=lam)
    pruefung = _pruefung(ll, p2)
    gerade = geradlinig(pd.concat(s1, ignore_index=True) if s1 else pd.DataFrame(), p2)
    if spanne >= GERADLINIG_AB_TAGE:
        log("Toto-Training, wirkt jedes Merkmal geradlinig? Auffällig: "
            + ("; ".join(gerade["auffaellig"]) or "nichts"))
    pruefen()
    g = geraden(df)
    m1, m2 = m1_anpassen(df, g, l1, lam=lam), m2_anpassen(df, g, l2)
    pruefen()
    kopf = {"trainiert_am": str(tag), "daten_von": str(tage[0]), "daten_bis": str(tage[-1]), "tage": len(tage),
            "strafe_art": art, "kreuzvalidierung": cv, "pruefung": pruefung}
    m1.update(kopf)
    m2.update(kopf)
    m1["rueckfall_sieg"] = int((df["p_quelle"].astype(str) == "sieg").sum())
    m1["ohne_power"] = int(df["l_power"].isna().sum())
    m1["diagnose"] = m2["diagnose"] = diagnose(df, g)
    for m, eigen, fremd in ((m1, "1", "2"), (m2, "2", "1")):
        m["geradlinig"] = {k: v for k, v in gerade.items() if fremd not in k}
        m["geradlinig"]["auffaellig"] = [a for a in gerade["auffaellig"] if a.startswith(f"M{eigen} ")]
    v = _schreiben(base, m1, m2)
    return {"version": v, "rennen": int(df["race_id"].nunique()), "starter": int(len(df)), "tage": len(tage),
            "strafe_art": art, "sieger_abschlag": m2["sieger_abschlag"], "pruefung": pruefung,
            "geradlinig": gerade}


def kurz(erg: dict) -> str:
    """Eine Zeile für Protokoll und Push."""
    p1 = erg["pruefung"]["modell_1"].get("gegen_markt_2", {})
    p2 = erg["pruefung"]["modell_2"].get("gegen_platzhalter_alle", {})
    zus = []
    if "differenz" in p1:
        zus.append(f"M1 − Markt 2 min {p1['differenz']:+.3f} (z {p1['z']:+.1f})")
    if "differenz" in p2:
        zus.append(f"M2 − Platzhalter {p2['differenz']:+.3f} (z {p2['z']:+.1f})")
    pa = erg["pruefung"]["modell_1"].get("gegen_alt", {})
    if "differenz" in pa:
        zus.append(f"M1 − M1 alt {pa['differenz']:+.3f} (z {pa['z']:+.1f})")
    pl = erg["pruefung"]["modell_2"].get("gegen_linear_alle", {})
    if "differenz" in pl:
        zus.append(f"M2 − geradlinig {pl['differenz']:+.3f} (z {pl['z']:+.1f})")
    return (f"Toto-Training v{erg['version']} fertig: {erg['rennen']} Rennen, {erg['starter']} Starter, "
            f"{erg['tage']} Tage, Strafe {erg['strafe_art']}, Sieger-Abschlag {erg['sieger_abschlag']:.3f}"
            + (" – " + ", ".join(zus) if zus else ""))


def laden_oder_platzhalter(base) -> tuple[dict, dict] | None:
    """Für den Schattenmodus: jüngste Version; ist sie nicht lesbar, die Platzhalter (mit Warnung)."""
    try:
        return laden(base)
    except Exception as e:                                # nie den Schattenmodus aufhalten
        warnings.warn(f"Toto-Modell nicht lesbar ({type(e).__name__}: {e}) – Platzhalter", stacklevel=2)
        return None


if __name__ == "__main__":                        # python3 toto_modell.py wochen|trainieren|strafen <BASE> [JJJJ-MM-TT]
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "wochen":
        print(je_woche_text(wochen_jetzt(sys.argv[2], date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else None)))
    elif len(sys.argv) >= 3 and sys.argv[1] == "trainieren":   # neue Version sofort, Daten bis gestern
        erg = trainieren(sys.argv[2], date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else date.today())
        print(kurz(erg))
        print(je_woche_text(erg["pruefung"]["je_woche"]))
    elif len(sys.argv) >= 3 and sys.argv[1] == "strafen":      # Modell 1 je Strafe, Daten bis gestern
        print(strafen_text(strafen_jetzt(sys.argv[2], date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else None)))
    else:
        print("Aufruf: python3 toto_modell.py wochen|trainieren|strafen <BASE> [JJJJ-MM-TT]")

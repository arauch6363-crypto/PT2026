"""Wett-Chance als Schattenversion: Value und Einsatz mit einer Mischung aus Modell-Siegchance und Festkurs.

Die faire Quote der Karte bleibt, wie sie ist (ohne Markt). Diese Rechnung läuft nur mit: Sie ändert weder Karte noch
Tipps noch Einsätze und steht nicht in den Kartendaten, sondern in einer eigenen Tagesdatei.

    Wett-Chance ∝ Festkurs-Chance^0,30 × Modell-Siegchance^0,70   (je Rennen auf 1)

Festkurs-Chance: 1 ÷ Festkurs hoch k, k je Rennen so, dass die Summe 1 ergibt (Marge heraus, bei Außenseitern mehr).
Die Gewichte sind vorab festgelegt und bleiben im Test unverändert; neue Gewichte bekommen eine neue Version in
GEWICHTE. Geschätzt auf 702 Rennen vom 18.10.–20.12.2026 (Prüftage des Trainings vom 22.12.2026): Festkurs 0,31 ± 0,10,
Modell 0,71 ± 0,09.

  protokollieren(daten, base)   nach jedem Holen der Festkurse (racecard) →
                                BASE/auswertung/wett_chance/wett_chance_JJJJMMTT.csv, nur Rennen vor dem Start
  auswerten(base)               Vergleich mit den Ergebnissen; auch: python3 wett_chance.py --base BASE
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import tagesergebnis
import wettregel

GEWICHTE = {"version": "v1", "festkurs": 0.30, "modell": 0.70}
SUMME_KURSE = (1.05, 1.6)        # Summe der 1 ÷ Festkurs eines vollständigen Rennens; außerhalb keine Wett-Chance
BANK = 1000.0                    # Bezugsbank der protokollierten Einsätze (€)
STEUER = 0.05                    # Steuer auf den Einsatz (wie value_bets.STEUER)
ORDNER = "auswertung/wett_chance"


def festkurs_chance(fks) -> np.ndarray | None:
    """Siegchancen aus den Festkursen eines Rennens ohne Marge: (1 ÷ Festkurs)^k mit Summe 1. None, wenn ein Kurs fehlt
    oder die Summe der 1 ÷ Festkurs außerhalb SUMME_KURSE liegt (z. B. Kurse vor einem Nichtstarter)."""
    f = np.array([np.nan if x is None else x for x in fks], float)
    if len(f) < 2 or not np.all(f > 1):                    # NaN > 1 ist falsch
        return None
    q = 1 / f
    if not SUMME_KURSE[0] <= q.sum() <= SUMME_KURSE[1]:
        return None
    u, o = 1.0, 20.0                                       # Summe fällt mit k: Halbierung
    while (q ** o).sum() > 1:
        o *= 2
    for _ in range(80):
        k = (u + o) / 2
        u, o = (k, o) if (q ** k).sum() > 1 else (u, k)
    p = q ** ((u + o) / 2)
    return p / p.sum()


def mischen(p_modell, fks, gewichte: dict = GEWICHTE) -> np.ndarray | None:
    """Wett-Chance je Starter eines Rennens (Summe 1); None ohne vollständige Festkurse oder Modell-Siegchancen."""
    p = np.array([np.nan if x is None else x for x in p_modell], float)
    pm = festkurs_chance(fks)
    if pm is None or len(p) != len(pm) or not np.all(p > 0):
        return None
    e = gewichte["festkurs"] * np.log(pm) + gewichte["modell"] * np.log(p)
    w = np.exp(e - e.max())
    return w / w.sum()


def rennen_zeilen(rennen: dict, datum: str, regel: wettregel.Regel | None = None) -> list[dict]:
    """Protokollzeilen eines Rennens der Karte: Chancen, Value, Kelly-Anteil und Modell-Tipps samt Einsatz, einmal mit
    der Modell-Siegchance (wie gewettet) und einmal mit der Wett-Chance. Der Modell-Rang bleibt der der Karte."""
    st = wettregel._starter(rennen)
    laeufer = [x for x in rennen.get("runners") or [] if not x.get("nr")]
    if len(st) != len(laeufer):                            # ein Starter ohne Siegchance: Feld nicht vollständig
        return []
    pw = mischen([s["p"] for s in st], [s["fk"] for s in st])
    if pw is None:
        return []
    regel = regel or wettregel.regel(datum)
    wett = {s["no"]: float(p) for s, p in zip(st, pw)}
    tipps = {"fair": {t["no"]: t for t in wettregel.modell_tipps(rennen, regel)},
             "wett": {t["no"]: t for t in wettregel.modell_tipps(rennen, regel, wett)}}
    pm = festkurs_chance([s["fk"] for s in st])
    out = []
    for s, m in zip(st, pm):
        z = {"date": datum, "race_id": rennen.get("race_id"), "no": s["no"], "horse": s["horse"], "n": len(st),
             "fk": s["fk"], "mrang": s["mrang"], "vf": s["vf"], "p_markt": round(float(m), 5)}
        for art, p in (("fair", s["p"]), ("wett", wett[s["no"]])):
            t = tipps[art].get(s["no"])
            z[f"p_{art}"] = round(p, 5)
            z[f"value_{art}"] = round(p * s["fk"] - 1, 4)
            z[f"tipp_{art}"] = None if t is None else t.get("klasse") or "M"
            z[f"einsatz_{art}"] = 0 if t is None else (
                wettregel.einsatz_ab(p, s["fk"], BANK, t.get("klasse"), regel.ab) if regel.ab is not None
                else wettregel.einsatz(p, s["fk"], BANK, r=regel))
        out.append(z)
    return out


def datei(base, datum) -> Path:
    return Path(base) / ORDNER / f"wett_chance_{str(datum).replace('-', '')[:8]}.csv"


def _gestartet(datum: str, zeit, jetzt: datetime) -> bool:
    """Ist das Rennen (Startzeit HH:MM, Pariser Zeit) schon gestartet? Ohne Startzeit zählt nur der Tag."""
    heute = f"{jetzt:%Y-%m-%d}"
    if datum != heute:
        return datum < heute
    t = str(zeit or "")
    return len(t) >= 5 and t[:2].isdigit() and t[:5].replace("h", ":") <= f"{jetzt:%H:%M}"


def protokollieren(daten: dict, base, jetzt: datetime | None = None) -> int:
    """Schattenzeilen aller Rennen der Karte mit vollständigen Festkursen in die Tagesdatei; ein Rennen, das schon
    darin steht, wird ersetzt. Gestartete Rennen bleiben unberührt, damit nachträglich nichts entsteht oder sich
    ändert. Rückgabe: Zahl der geschriebenen Rennen."""
    if jetzt is None:
        import pmu
        jetzt = datetime.now(pmu.PARIS)
    d = str(daten.get("date") or "").replace("-", "")
    datum = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
    rennen = daten.get("races") or {}
    rennen = list(rennen.values()) if isinstance(rennen, dict) else list(rennen)
    regel = wettregel.regel(datum)
    zeilen = [z for r in rennen if not _gestartet(datum, r.get("time"), jetzt) for z in rennen_zeilen(r, datum, regel)]
    if not zeilen:
        return 0
    neu = pd.DataFrame(zeilen).assign(version=GEWICHTE["version"], geschrieben=f"{jetzt:%Y-%m-%d %H:%M}")
    n, pfad = neu["race_id"].nunique(), datei(base, datum)
    if pfad.exists():
        alt = pd.read_csv(pfad, dtype={"race_id": str})
        alt = alt[~alt["race_id"].isin(neu["race_id"].astype(str))]
        neu = pd.concat([alt, neu], ignore_index=True) if len(alt) else neu
    pfad.parent.mkdir(parents=True, exist_ok=True)
    neu.sort_values(["race_id", "no"]).to_csv(pfad, index=False)
    return n


# ---------------------------------------------------------------- Auswertung
def laden(base, version: str | None = GEWICHTE["version"]) -> pd.DataFrame:
    """Alle Schattenzeilen mit Ergebnis (nur abgerechnete Rennen, ohne nachträgliche Nichtstarter): dazu won, teiler
    (Zahl der Sieger) und p_end (Chance laut Endquote, je Rennen auf 1; leer, wenn eine Endquote fehlt)."""
    teile = []
    for pfad in sorted((Path(base) / ORDNER).glob("wett_chance_*.csv")):
        d = pd.read_csv(pfad, dtype={"race_id": str})
        erg = tagesergebnis.lesen(base, pfad.stem[-8:])
        st = [(erg.get(r), int(n)) for r, n in zip(d["race_id"], d["no"])]
        d = d.assign(ok=[bool(e and e.abgerechnet and e.sieger and n in e.starter and not e.starter[n].nichtstarter)
                         for e, n in st],
                     won=[float(bool(e) and n in e.sieger) for e, n in st],
                     teiler=[e.sieger_n if e else 1 for e, _ in st],
                     endquote=[e.starter[n].endquote if e and n in e.starter else None for e, n in st])
        teile.append(d[d["ok"]])
    if not teile:
        return pd.DataFrame()
    d = pd.concat(teile, ignore_index=True)
    if version is not None:
        d = d[d["version"] == version].reset_index(drop=True)
    inv = 1 / pd.to_numeric(d["endquote"], errors="coerce")
    d["p_end"] = inv / inv.groupby(d["race_id"]).transform(lambda s: s.sum(skipna=False))
    return d


def _mittel(x: pd.Series, tage: pd.Series) -> tuple[float, float]:
    """Mittel und Standardfehler, Tage als Block (Wetten eines Tages hängen zusammen)."""
    mu = float(x.mean())
    r = (x - mu).groupby(tage).sum()
    k = len(r)
    return mu, float(np.sqrt((r ** 2).sum() * k / (k - 1)) / len(x)) if k > 1 else float("nan")


def genauigkeit(d: pd.DataFrame) -> dict:
    """Log-Loss je Rennen mit genau einem Sieger: Modell-Siegchance gegen Wett-Chance, gepaart (negativ = Wett-Chance
    besser)."""
    d = d[d.groupby("race_id")["won"].transform("sum") == 1]
    if d.empty:
        return {"rennen": 0}
    ll = {}
    for art in ("fair", "wett"):
        p = d[f"p_{art}"].clip(lower=1e-5)
        p = p / p.groupby(d["race_id"]).transform("sum")
        ll[art] = -np.log(p[d["won"] == 1])
    diff = ll["wett"] - ll["fair"]
    se = float(diff.std() / np.sqrt(len(diff))) if len(diff) > 1 else float("nan")
    return {"rennen": len(diff), "logloss_fair": round(float(ll["fair"].mean()), 4),
            "logloss_wett": round(float(ll["wett"].mean()), 4), "differenz": round(float(diff.mean()), 4),
            "z": round(float(diff.mean()) / se, 2) if se > 0 else None}


def _endmarkt(t: pd.DataFrame) -> tuple[float, float]:
    """Festkurs × Chance laut Endquote − 1 (Mittel, Standardfehler) der Starter mit Endquote."""
    m = t[t["p_end"].notna()]
    return _mittel(m["fk"] * m["p_end"] - 1, m["date"]) if len(m) else (float("nan"),) * 2


def versprechen(d: pd.DataFrame) -> pd.DataFrame:
    """Alle Starter mit Value > 0, je 1 € ohne Steuer: versprochene Rendite (Ø Value), Rendite gemessen am Endmarkt
    (Festkurs × Chance laut Endquote − 1, schwankt wenig) und tatsächliche Rendite, jeweils ± Standardfehler."""
    out = []
    for art, name in (("fair", "Modell-Siegchance"), ("wett", "Wett-Chance")):
        t = d[d[f"value_{art}"] > wettregel.WTOL]
        if t.empty:
            continue
        end = _endmarkt(t)
        echt = _mittel(t["won"] * t["fk"] / t["teiler"] - 1, t["date"])
        out.append({"value aus": name, "starter": len(t), "versprochen": round(float(t[f"value_{art}"].mean()), 3),
                    "endmarkt": round(end[0], 3), "endmarkt_se": round(end[1], 3),
                    "echt": round(echt[0], 3), "echt_se": round(echt[1], 3)})
    return pd.DataFrame(out)


def tipps(d: pd.DataFrame) -> pd.DataFrame:
    """Modell-Tipps der gültigen Wettregel mit beiden Chancen: Zahl, Siege, Einsatz (Bezugsbank BANK je Tag), Gewinn nach
    Steuer, Rendite und Rendite gemessen am Endmarkt (wie versprechen, je Tipp gleich gewichtet, ohne Steuer)."""
    out = []
    for art, name in (("fair", "Modell-Siegchance"), ("wett", "Wett-Chance")):
        t = d[d[f"tipp_{art}"].notna()]
        e = t[f"einsatz_{art}"].astype(float)
        end = _endmarkt(t)
        g = e * (t["won"] * t["fk"] / t["teiler"] - 1 - STEUER)
        out.append({"value aus": name, "tipps": len(t), "siege": int(t["won"].sum()), "einsatz": round(float(e.sum())),
                    "gewinn": round(float(g.sum()), 2), "rendite": round(float(g.sum() / e.sum()), 3) if e.sum() else None,
                    "endmarkt": round(end[0], 3), "endmarkt_se": round(end[1], 3)})
    return pd.DataFrame(out)


def auswerten(base, log=print) -> dict:
    """Vergleich Modell-Siegchance gegen Wett-Chance auf allen protokollierten Rennen mit Ergebnis."""
    d = laden(base)
    if d.empty:
        log("Noch keine Schattenrennen mit Ergebnis – sie entstehen mit jeder Karte, sobald Festkurse da sind.")
        return {}
    erg = {"rennen": int(d["race_id"].nunique()), "tage": int(d["date"].nunique()), "genauigkeit": genauigkeit(d),
           "versprechen": versprechen(d), "tipps": tipps(d)}
    log(f"Wett-Chance (Schatten {GEWICHTE['version']}): {erg['rennen']} Rennen an {erg['tage']} Tagen, "
        f"{d['date'].min()} bis {d['date'].max()}")
    log(f"\nGenauigkeit (Log-Loss, negativ = Wett-Chance besser):\n{erg['genauigkeit']}")
    log("\nHält der Value, was er verspricht? (alle Starter mit Value > 0, je 1 €, ohne Steuer)\n"
        + erg["versprechen"].to_string(index=False))
    log(f"\nModell-Tipps nach der Wettregel (Einsatz bei {BANK:g} € Bank, nach {STEUER:.0%} Steuer)\n"
        + erg["tipps"].to_string(index=False))
    return erg


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Wett-Chance (Schattenversion) auswerten")
    ap.add_argument("--base", required=True, type=Path)
    auswerten(ap.parse_args().base)

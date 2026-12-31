"""
Interaktive Race Card (Racing-Post-/Timeform-Stil) für die heutigen Rennen.

    python racecard.py --base <DRIVE-ORDNER> [--datum 2026-09-23] [--out racecard.html]

oder im Notebook:

    import racecard
    racecard.run(BASE)                       # schreibt <BASE>/racecards/racecard_<JJJJMMTT>.html

Ablauf:
    1. PMU-Programm des Tages holen: französische Flachrennen, auch die noch nicht gelaufenen
    2. Historie aus den Parquet-Tabellen laden (pmu_races / pmu_runners / tracking_*)
    3. je Starter: letzte Läufe (Formzeilen mit Tracking-Kennzahlen), A/E von Trainer,
       Jockey und Vater (90 / 365 Tage) und Vorlieben unter den heutigen Bedingungen
    4. alles als JSON in racecard_template.html einsetzen -> eine eigenständige HTML-Datei

Kennzahlen
    A/E            Siege / Summe(1 / Endquote)  – über 1: gewinnt öfter, als der Markt erwartet.
                   Übersicht: 365 Tage, Feuer/Eis, wenn die letzten 30 Tage deutlich besser/schlechter waren
    Position vor dem Finish
                   Platz im Feld am Messpunkt POS_VOR_FINISH_M vor dem Ziel, als Fünftel
                   des Feldes (1 = vorderstes Fünftel)
    ΔL600 A/ΔB200 A Tempo letzte 600 m / schnellstes 200-m-Segment der letzten 800 m gegen die Erwartung
                   (tempo_delta.py, km/h): verglichen innerhalb Tag × Kurs × Going (offizieller Bodenbegriff),
                   korrigiert um Kurs × Distanz und Pace-Ratio, dazu die Klassenkorrektur der Gruppe
                   (β · (Ø Klasse der Gruppe − Ø Klasse gesamt), β aus Altersklasse und Preisgeld). Übersicht:
                   nach Distanz und Going gewichteter, zum Nullpunkt geschrumpfter Ø der letzten
                   SCHNITT_LAEUFE Läufe mit Tracking.
    TR             Zeit-Rating nach Timeform-Art (timeform_ratings.py, lb, bezogen auf 55 kg) plus Upgrade aus
                   dem Finishing Speed. Übersicht: nach Distanz- und Going-Ähnlichkeit gewichteter Ø der letzten
                   SCHNITT_LAEUFE Läufe mit TR (ohne gedeckelte), auf das heutige Gewicht umgerechnet
    Finish-Index   bereinigt nach dem Modell in speedfig.py (Rennanteil gegen Par, plus Pferdeanteil)
    RTR / ARR      Ratings aus PT_Vorarbeiten (rtr_arr.py), in kg: RTR = Elo-artiges Rating nach dem Rennen,
                   ARR = Leistung im Rennen, gemessen an den Pferden im vorderen Drittel. Bereinigt nach
                   Gewicht: x_adj = x − heutiges Gewicht + GEWICHT_REF – in der Übersicht (ARR: nach Distanz
                   und Going gewichteter Ø der letzten SCHNITT_LAEUFE Läufe, RTR: aktuell) und in den
                   Formzeilen (ein früherer ARR von 36 bei heute 52 kg -> 39)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import time
import unicodedata
import zlib
import warnings
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import bahn_profil
import einlauf
import pmu
import rtr_arr
import speedfig
import standardzeiten
import tagesergebnis
import tempo_delta
import timeform_ratings
import uebersetzen

TEMPLATE = Path(__file__).with_name("racecard_template.html")

POS_VOR_FINISH_M = 400          # Messpunkt für "Position vor dem Finish"
LETZTE_LAEUFE = 7               # so viele Formzeilen je Pferd
AE_FENSTER = (30, 90, 365)      # Tage
TREND_DIFF = 0.25               # A/E Platz 30 Tage so viel über/unter 365 Tagen -> Feuer/Eis
TREND_MIN_STARTS = 5            # so viele Starts in 30 Tagen braucht der Trend
VORLIEBEN_JT_TAGE = 730         # Jockey-/Trainer-Vorlieben: letzte zwei Jahre
GEGNER_LAEUFE = LETZTE_LAEUFE   # für so viele der letzten Läufe werden die Gegner verfolgt (alle Gegner je Lauf)
# A/E Platz: Platz = 1.–2. bei bis zu PLATZ_GRENZE Startern, sonst 1.–3.; erwartet nach Harville mit Korrektur
PLATZ_GRENZE = tagesergebnis.PLATZ_GRENZE     # eine Quelle: tagesergebnis.bezahlte_plaetze
HARVILLE_L2, HARVILLE_L3 = 0.8, 0.65   # Stauchung p^λ für Platz 2 und 3 (Lo / Bacon-Shone)
POP_MIN_LAEUFE = 5              # Population für €/L+: nur Personen/Linien mit so vielen Läufen
POP_MIN_PFERDE = 3              # Population für max Val+: nur Linien mit so vielen 3-jährigen Nachkommen
KLASSE_TAGE = 365               # Klasse: Ø Gewinnsumme je Lauf der Teilnehmer in so vielen Tagen davor
# Nur Basis des Index €/L+ (Rennstärke): Ø log(1 + Preisgeld) je Lauf – eigenes, sobald der erste Start so viele
# Tage zurückliegt; davor das gewichtete Ø der Verbindungen aus Läufen ihrer Pferde im ersten Jahr (je KLASSE_TAGE
# davor, ab KLASSE_VERB_MIN Läufen).
# Angezeigte Beträge (€/L) bleiben das einfache Ø der Pferde mit Läufen in den KLASSE_TAGE.
KLASSE_ERFAHREN_TAGE = 365
KLASSE_VERBINDUNG = {"trainer": 0.5, "owner": 0.3, "breeder": 0.2}
KLASSE_VERB_MIN = 5
INDIREKT_TAGE = 180             # indirekte Duelle: Vergleichsrennen höchstens so alt (für beide Seiten)
INDIREKT_DIST_M = 200           # … Distanz höchstens so weit auseinander
INDIREKT_REL_MIN = 0.5          # … alle drei Pferde in der vorderen Hälfte: rel. Platzierung > 0,5
DUELL_TAGE = 180                # Heutige Gegner · frühere Duelle, eingeschränkt wie die indirekten: nur Rennen der
DUELL_DIST_M = 200              # letzten DUELL_TAGE, Distanz höchstens DUELL_DIST_M von heute, Boden innerhalb einer
DUELL_BODEN = True              # Stufe (DUELL_BODEN); anders als dort zählen alle Platzierungen
# Duell-Rangfolge: kleinste Quadrate über alle direkten und indirekten Duelle des heutigen Feldes
DUELL_RANG_DIREKT, DUELL_RANG_INDIREKT = 2.0, 1.0   # Gewicht je Beobachtung
DUELL_RANG_HALBWERT = 60        # Tage: so alt zählt ein Duell halb so viel
DUELL_RANG_MAX_L = 5.0          # Abstände auf ± so viele Längen begrenzt
BOX_SD = 0.289                  # Streuung der relativen Platzierung bei Zufall (Gleichverteilung 0…1)
BOX_Z = 2.0                     # Startbox auffällig: |Ø − 0,5| mindestens BOX_Z Standardfehler …
BOX_MIN_ABW = 0.05              # … und mindestens so weit von 0,5 entfernt
BOX_MIN_LAEUFE = 15             # Startbox-Abweichung: ab so vielen Läufen aus der Box auf der Konfiguration farbig
AE_Z = 2.0                      # Vorlieben auffällig: A/E mindestens AE_Z Standardfehler vom Rest der Person/Linie …
AE_MIN_ABW = 0.20               # … und mindestens ×1,2 bzw. ×0,8 davon entfernt
AE_MIN_REST = 20                # … bei mindestens so vielen Läufen im Rest (Maßstab)
# Preisgeld je Platz: PMU montantOffert1er … 5eme, sonst die übliche Aufteilung des Rennpreises (France Galop)
PREIS_SPALTEN = ["c_montantOffert1er", "c_montantOffert2eme", "c_montantOffert3eme", "c_montantOffert4eme",
                 "c_montantOffert5eme"]
PREIS_ANTEILE = [0.50, 0.19, 0.14, 0.09, 0.04]
SCHNITT_LAEUFE = 5              # Ø der bereinigten Kennzahlen über so viele Läufe mit Tracking
SCHNITT_PRIOR = 1.0             # Schrumpfung zum Nullpunkt: wirkt wie ein zusätzlicher Lauf mit Wert 0
SCHNITT_DIST_M = 400            # Gewicht eines Laufs = 1 / (1 + |Distanz − heute| / SCHNITT_DIST_M)
# TR-Kachel: gewichteter Ø der letzten SCHNITT_LAEUFE Läufe mit TR, Gewicht = Distanz × Going
GOING_STUFE = {"VERY FAST": 0, "FAST": 1, "SLOW": 2, "VERY SLOW": 3}     # Bodengruppen (rtr_arr.GOING_MAP)
SCHNITT_GOING_STUFEN = 1        # Going-Gewicht = 1 / (1 + |Gruppen Abstand| / SCHNITT_GOING_STUFEN)
GOING_PSF_GRAS = 0.25           # Going-Gewicht zwischen PSF und Gras
# Übersicht: Ø dieser Δ-Kennzahlen (tempo_delta, km/h) über die letzten SCHNITT_LAEUFE Läufe mit Tracking
DELTA_SPALTEN = {"dl600_a": "d_L600_A", "db200_a": "d_B200_A"}
GEWICHT_REF = 55                # x_adj = x − Gewicht (kg) + GEWICHT_REF
MIN_GRUPPE = 30                 # so viele Läufe braucht eine Gruppe, bevor ihr Effekt zählt

DIST_BINS = [0, 1300, 1700, 2100, 2600, 5000]
DIST_LABELS = ["sprint", "mile", "inter", "long", "stayer"]
DIST_LABEL = {"sprint": "bis 1300 m", "mile": "1301–1700 m", "inter": "1701–2100 m",
              "long": "2101–2600 m", "stayer": "über 2600 m"}

KATEGORIE = {
    "COURSE_A_CONDITIONS": "Conditions", "A_RECLAMER": "Claimer", "A_CONDITIONS": "Conditions",
    "HANDICAP": "Handicap", "HANDICAP_DIVISE": "Handicap", "HANDICAP_CATEGORIE": "Handicap",
    "HANDICAP_DE_CATEGORIE": "Handicap", "GROUPE_I": "Group 1", "GROUPE_II": "Group 2",
    "GROUPE_III": "Group 3", "LISTED": "Listed", "LISTE": "Listed", "COURSE_INTERNATIONALE": "International",
    "APPRENTIS_LADS_JOCKEYS": "Apprentice", "AMATEURS": "Amateur",
}

# Plausibilitätsgrenzen – Werte außerhalb sind Mess- oder Parserfehler
PLAUSIBEL = {"speed_last600_kmh": (40.0, 75.0), "speed_600_400_kmh": (40.0, 75.0),
             "speed_last400_kmh": (40.0, 75.0), "finish_index": (70.0, 130.0),
             "pos_gain_800_finish": (-20, 20), "pace_ratio": (60.0, 160.0), "pace_early_kmh": (40.0, 75.0),
             "dist_vs_winner_m": (-60.0, 100.0), "vmax_kmh": (45.0, 80.0)}

# Laufstil: mittlere frühe Position als Anteil des Feldes (0 = an der Spitze, 1 = Letzter)
STIL_LAEUFE = 5                 # so viele Läufe mit Tracking bestimmen den Laufstil
STIL = [(0.20, "F", "Führend"), (0.40, "V", "Vorne dabei"), (0.65, "M", "Mittelfeld"), (1.01, "H", "Hinten")]
TEMPOMACHER = 0.20              # bis zu dieser frühen Position zählt ein Pferd als Tempomacher
BIAS_VORNE, BIAS_HINTEN = 1 / 3, 2 / 3   # frühe Position: vorderes / hinteres Drittel
MIN_BIAS_RENNEN = 15            # so viele Rennen braucht eine Bahn/Distanz für den Bias
PACE_SCHWELLE = 1.0             # erwartete Pace-Ratio so weit über/unter der Norm -> schnell/langsam
PACE_FELD_REF = 10              # Feldgröße, auf die sich der Starter-Effekt bezieht

PACE_BINS = [0, 94, 97, 100, 103, 999]
PACE_LABELS = ["< 94", "94–97", "97–100", "100–103", "> 103"]


# --------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------
def norm_name(s: pd.Series) -> pd.Series:
    s = s.astype("string").str.upper().str.strip()
    s = s.str.replace(r"\s*\(S\)\s*$", "", regex=True)
    s = s.str.replace(r"\.\s+", ".", regex=True)
    return s.str.replace(r"\s+", " ", regex=True)


def to_float(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype("string").str.replace(",", ".", regex=False).str.strip(), errors="coerce")


def gewicht_getragen(runners: pd.DataFrame) -> pd.DataFrame:
    """weight_kg = getragenes Gewicht (PMU poidsConditionMonte: mit Erlaubnis des Reiters, fehlt, wenn es der Zuteilung
    entspricht), weight_assigned_kg = zugeteiltes Gewicht (handicapPoids). Ältere Tagesdateien haben in weight_kg das
    zugeteilte Gewicht (pmu.runner_row nahm früher handicapPoids zuerst) – mit den p_-Spalten aus pmu_basis wird das
    hier korrigiert; ohne sie bleibt weight_kg, wie es ist, und die Zuteilung unbekannt (NaN)."""
    r = runners.copy()

    def kg(c):
        x = pd.to_numeric(r[c], errors="coerce") if c in r else pd.Series(np.nan, index=r.index)
        return x.where(x <= 200, x / 10)                      # Hektogramm (585 = 58,5 kg)
    r["weight_kg"] = kg("p_poidsConditionMonte").fillna(kg("weight_kg"))
    r["weight_assigned_kg"] = kg("weight_assigned_kg").fillna(kg("p_handicapPoids"))
    return r


def _num(x, nd=2):
    """JSON-taugliche Zahl oder None."""
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return int(round(f)) if nd == 0 else round(f, nd)


def _txt(x):
    if x is None or (isinstance(x, float) and math.isnan(x)) or x is pd.NA:
        return None
    s = str(x).strip()
    return s or None


def kategorie(c) -> str | None:
    c = _txt(c)
    if not c:
        return None
    c = c.upper()
    return KATEGORIE.get(c) or c.replace("_", " ").title()


BODEN_ANNAHME = "FAST"          # fehlt die Bodenangabe (noch), gilt der Tag als FAST (Bon, Bon souple)
BODEN_UNBEKANNT = "UNBEKANNT"   # früherer Lauf ohne Bodenangabe (meist Ausland/PMH): zählt in keiner Bodengruppe


def going_klasse(going, going_value=None, annahme: bool = True) -> str:
    """Bodengruppe nach rtr_arr.GOING_MAP (VERY FAST, FAST, SLOW, VERY SLOW, PSF) aus dem offiziellen
    Bodenbegriff; fehlt er (oder ist unbekannt): BODEN_ANNAHME (heutiges Rennen) bzw. mit annahme=False
    BODEN_UNBEKANNT (frühere Läufe – sie zählen dann in keiner Bodenbilanz). BODEN_UNBEKANNT bleibt erhalten.
    Der Penetrometer-Wert (going_value) fließt nicht ein – alle Berechnungen nutzen nur die Gruppe."""
    if going == BODEN_UNBEKANNT:
        return BODEN_UNBEKANNT
    return rtr_arr.boden_gruppe(going) or (BODEN_ANNAHME if annahme else BODEN_UNBEKANNT)


BODEN_DATEI = Path(__file__).with_name("boden_manuell.json")   # im Repo, auf GitHub editierbar
BODEN_FRANCE_GALOP = True   # fehlt PMU-Boden: France-Galop-Seiten Hier/Aujourd'hui/Demain abfragen (boden_fg.tag)
PSF_MERKMALE = {"PSF", "FIBRE", "FIBREE", "POLYTRACK", "VISCORIDE"}   # ganze Wörter


def going_historie(races: pd.DataFrame) -> list[str]:
    """Bodengruppe früherer PMU-Rennen (going_klasse mit annahme=False). Fehlt der PMU-Boden bei einem PSF-Rennen
    (Bahnart/Parcours), gilt PSF – wie in der heutigen Karte (boden_manuell_anwenden); sonst wäre derselbe Rennentyp
    im Training UNBEKANNT und in der Karte PSF."""
    g_roh = races["going"] if "going" in races else pd.Series(None, index=races.index)
    bahn = races.reindex(columns=["track_type", "parcours"]).to_dict("records")
    return [going_klasse("PSF" if rtr_arr.boden_gruppe(g) is None and ist_psf(z) else g, annahme=False)
            for g, z in zip(g_roh, bahn)]


def ist_psf(r) -> bool:
    """PSF-Rennen nach PMU-Bahnart (typePiste) oder Parcours-Text."""
    t = " ".join(str(r.get(k) or "") for k in ("track_type", "parcours"))
    return bool(PSF_MERKMALE & set(rtr_arr._norm_boden(t).split()))


def boden_manuell_laden(datei: Path | None = None, tag: date | None = None) -> dict[str, str]:
    """Manuelle Bodenangaben {Bahn (pmu.norm): Bodenbegriff} aus boden_manuell.json. Nur gültige Gras-Begriffe
    nach rtr_arr.GOING_MAP; Tippfehler, PSF-Angaben und eine nicht passende 'datum'-Angabe werden gemeldet und
    übergangen. Fehlt die Datei oder ist sie kaputt: {} (dann gilt wie bisher die Annahme)."""
    f = Path(datei) if datei else BODEN_DATEI
    if not f.exists():
        return {}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"Boden manuell: {f.name} nicht lesbar ({e}) – nicht verwendet.")
        return {}
    datum = str(d.get("datum") or "").strip()
    if datum and tag is not None:
        try:
            gilt = pd.to_datetime(datum, dayfirst=not datum[:4].isdigit()).date()
        except (ValueError, TypeError):
            print(f"Boden manuell: Datum {datum!r} unverständlich – Angaben nicht verwendet.")
            return {}
        if gilt != tag:
            print(f"Boden manuell: Angaben gelten für {gilt}, Rennkarte ist für {tag} – nicht verwendet.")
            return {}
    out = {}
    for bahn, wert in (d.get("bahnen") or {}).items():
        w = str(wert or "").strip()
        if not w:
            continue
        g = rtr_arr._MAP_NORM.get(rtr_arr._norm_boden(w))      # streng: nur Begriffe aus GOING_MAP
        if g is None or g == "PSF":
            print(f"Boden manuell: {bahn}: {w!r} ist keine gültige Gras-Bodenangabe – übergangen.")
            continue
        out[pmu.norm(bahn)] = w
    return out


def _bahn_schluessel(name, eintraege: dict) -> str | None:
    """Schlüssel des Eintrags zur Bahn: gleicher Name (pmu.norm), sonst eindeutig über die Wörter ('TOULOUSE' passt
    zu 'TOULOUSE LA CEPIERE'); passt ein Eintrag auf mehrere Schreibweisen oder keiner: None."""
    n = pmu.norm(name or "")
    if n in eintraege:
        return n
    w = set(n.split())
    treffer = [k for k in eintraege if w and (set(k.split()) <= w or w <= set(k.split()))]
    return treffer[0] if len(treffer) == 1 else None


def _bahn_eintrag(name, manuell: dict[str, str]) -> str | None:
    """Eintrag zur Bahn (siehe _bahn_schluessel) oder None."""
    k = _bahn_schluessel(name, manuell)
    return manuell[k] if k is not None else None


def boden_manuell_anwenden(races: pd.DataFrame, manuell: dict[str, str],
                           france_galop: dict[str, dict] | None = None) -> pd.DataFrame:
    """Bodenangabe der heutigen Rennen ergänzen, nur wo PMU (noch) keine gültige liefert:
    PSF-Rennen -> 'PSF'; Gras-Rennen -> manueller Eintrag der Bahn, sonst France Galop (boden_fg.tag: Begriff und
    Penetrometer-Wert, der Wert nur, wo PMU keinen hat); sonst bleibt es bei der Annahme.
    Spalte going_quelle: PMU, PSF, manuell, France Galop oder Annahme."""
    r = races.copy()
    if "going" not in r:
        r["going"] = None
    if "going_value" not in r:
        r["going_value"] = np.nan
    r["going"] = r["going"].astype(object)
    r["going_value"] = pd.to_numeric(r["going_value"], errors="coerce")
    fg = {k: v for k, v in (france_galop or {}).items() if not v.get("psf") and v.get("terrain")}
    fg_begriff = {k: v["terrain"] for k, v in fg.items()}
    quelle, ohne = [], set()
    for i, z in r.iterrows():
        if rtr_arr.boden_gruppe(z.get("going")) is not None:
            quelle.append("PMU")
        elif ist_psf(z):
            r.at[i, "going"] = "PSF"
            quelle.append("PSF")
        elif _bahn_eintrag(z.get("hippodrome"), manuell):
            r.at[i, "going"] = _bahn_eintrag(z.get("hippodrome"), manuell)
            quelle.append("manuell")
        elif _bahn_eintrag(z.get("hippodrome"), fg_begriff):
            k_ = _bahn_schluessel(z.get("hippodrome"), fg)
            r.at[i, "going"] = fg[k_]["terrain"]
            if pd.isna(r.at[i, "going_value"]) and fg[k_].get("wert") is not None:
                r.at[i, "going_value"] = fg[k_]["wert"]
            quelle.append("France Galop")
        else:
            quelle.append("Annahme")
            ohne.add(str(z.get("hippodrome")))
    r["going_quelle"] = quelle
    n = pd.Series(quelle).value_counts()
    print("Boden heute: " + ", ".join(f"{k} {v}" for k, v in n.items())
          + (f" – ohne Eintrag in {BODEN_DATEI.name}: {', '.join(sorted(ohne))}" if ohne else ""))
    for (bahn, q), g in r.groupby(["hippodrome", "going_quelle"], sort=True):
        if q in ("manuell", "France Galop"):
            wert = g["going_value"].iloc[0] if q == "France Galop" and pd.notna(g["going_value"].iloc[0]) else None
            print(f"  {bahn}: {q} {g['going'].iloc[0]!r}" + (f" ({wert:g})" if wert is not None else "")
                  + f" ({len(g)} Rennen)")
    return r


MERKZETTEL_DATEI = Path(__file__).with_name("merkzettel.json")   # im Repo, auf GitHub editierbar
MERK_STARTS = 3          # gemerktes Pferd nur bei den nächsten 3 Starts nach dem Merk-Datum zeigen, danach vergessen
LAEUFE_DATEN = 5         # je Starter die Daten der letzten 5 Läufe (x["laeufe_daten"]) – zählt die Starts seit gemerkt


def pferd_norm(name) -> str:
    """Pferdename zum Vergleichen: ohne Akzente, groß, Sonderzeichen als Leerzeichen ('Zachari' = 'ZACHARI')."""
    s = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", s.upper())).strip()


def _merk_datum(wert, feld: str, pferd: str) -> date | None:
    w = str(wert or "").strip()
    if not w:
        return None
    try:
        return pd.to_datetime(w, dayfirst=not w[:4].isdigit()).date()
    except (ValueError, TypeError):
        print(f"Merkzettel: {pferd}: {feld} {w!r} unverständlich – ignoriert.")
        return None


def merkzettel_laden(datei: Path | None = None, tag: date | None = None) -> list[dict]:
    """Einträge aus merkzettel.json, die für die Karte von `tag` gelten: gemerkt vor `tag` (der Lauf, nach dem das
    Pferd gemerkt wurde, zählt nicht) und `bis` leer oder nicht überschritten. Je Eintrag pferd_n (pferd_norm),
    vater_n (leer = jeder Vater), notiz, gemerkt. Fehlt die Datei oder ist sie kaputt: []."""
    f = Path(datei) if datei else MERKZETTEL_DATEI
    if not f.exists():
        return []
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"Merkzettel: {f.name} nicht lesbar ({e}) – nicht verwendet.")
        return []
    out = []
    for e in d.get("pferde") or []:
        if not isinstance(e, dict) or not pferd_norm(e.get("pferd")):
            continue
        name = str(e["pferd"]).strip()
        gemerkt, bis = _merk_datum(e.get("gemerkt"), "gemerkt", name), _merk_datum(e.get("bis"), "bis", name)
        if tag is not None and ((gemerkt and gemerkt >= tag) or (bis and bis < tag)):
            continue
        out.append({"pferd": name, "pferd_n": pferd_norm(name), "vater_n": pferd_norm(e.get("vater")),
                    "notiz": str(e.get("notiz") or "").strip(),
                    "gemerkt": gemerkt.isoformat() if gemerkt else None})
    return out


def merk_start(x: dict, gemerkt: str | None) -> int | None:
    """Der wievielte Start nach dem Merk-Datum ist der heutige? Zählt die Läufe in x["laeufe_daten"] (Datenbank,
    ohne Nichtstarter) nach `gemerkt`, plus 1. None = unbekannt (kein Merk-Datum oder Karte ohne laeufe_daten)."""
    daten = x.get("laeufe_daten")
    if not gemerkt or daten is None:
        return None
    return sum(str(d) > gemerkt for d in daten) + 1


def merkzettel_anwenden(daten: dict, eintraege: list[dict]) -> list[dict]:
    """Starter der Karte mit Eintrag im Merkzettel markieren: x["merk"] = {notiz, gemerkt, start} (alte Markierungen
    werden vorher entfernt, so passt ein zweiter Lauf zum aktuellen Merkzettel). Nur bei den ersten MERK_STARTS
    Starts nach dem Merk-Datum (start = der wievielte), danach ist das Pferd vergessen. daten["merkzettel"] = Liste
    der Treffer (Rennen, Startnummer, Pferd, Notiz, start, nr = Nichtstarter), nach Startzeit. Rückgabe: diese Liste."""
    treffer, vergessen = [], []
    for rid, r in (daten.get("races") or {}).items():
        for x in r.get("runners") or []:
            x.pop("merk", None)
            n, v = pferd_norm(x.get("horse")), pferd_norm(x.get("sire"))
            e = next((e for e in eintraege if e["pferd_n"] == n and (not e["vater_n"] or e["vater_n"] == v)), None)
            if e is None:
                continue
            start = merk_start(x, e["gemerkt"])
            if start is not None and start > MERK_STARTS:
                vergessen.append(str(x.get("horse")))
                continue
            x["merk"] = {"notiz": e["notiz"], "gemerkt": e["gemerkt"], "start": start}
            treffer.append({"race_id": rid, "reunion": r.get("reunion"), "race_no": r.get("race_no"),
                            "time": r.get("time"), "course": r.get("course"), "no": x.get("no"),
                            "horse": x.get("horse"), "notiz": e["notiz"], "gemerkt": e["gemerkt"],
                            "start": start, "nr": bool(x.get("nr"))})
    if vergessen:
        print(f"Merkzettel: {', '.join(vergessen)} schon {MERK_STARTS} Starts nach dem Merken gelaufen – vergessen "
              f"(Eintrag kann aus {MERKZETTEL_DATEI.name} gelöscht werden).")
    treffer.sort(key=lambda t: (str(t["time"] or ""), t["reunion"] or 0, t["race_no"] or 0))
    daten["merkzettel"] = treffer
    if treffer:
        print("Merkzettel – heute am Start: " + "; ".join(
            f"{t['horse']} ({t['course']} R{t['reunion']}C{t['race_no']} {t['time']}, Nr. {t['no']}"
            + (f", Start {t['start']}/{MERK_STARTS} seit gemerkt" if t["start"] else "")
            + (", Nichtstarter" if t["nr"] else "") + ")" for t in treffer))
    elif eintraege:
        print(f"Merkzettel: {len(eintraege)} Pferd(e) vorgemerkt, heute keins am Start.")
    return treffer


def going_anzeige(k: str | None) -> str | None:
    """'VERY SLOW' -> 'Very slow'"""
    if not k:
        return None
    return "PSF" if k == "PSF" else k.capitalize()


def pace_klasse(p) -> str | None:
    p = _num(p)
    if p is None:
        return None
    for lo, hi, lab in zip(PACE_BINS[:-1], PACE_BINS[1:], PACE_LABELS):
        if lo <= p < hi:
            return lab
    return None


def dist_bucket(d) -> str | None:
    d = _num(d)
    if d is None:
        return None
    for lo, hi, lab in zip(DIST_BINS[:-1], DIST_BINS[1:], DIST_LABELS):
        if lo < d <= hi:
            return lab
    return None


def age_bucket(a) -> str | None:
    a = _num(a)
    return None if a is None else ("5+" if a >= 5 else str(int(a)))


def alter_gruppe(a) -> str | None:
    """Altersgruppe für die Trainer-Vorliebe: 2j, 3j, 4j+."""
    a = _num(a)
    return None if a is None or a < 2 else ("4j+" if a >= 4 else f"{int(a)}j")


def abstammung_keys(df: pd.DataFrame) -> pd.DataFrame:
    """sire_key, dam_sire_key und cross_key (Vater × Muttervater). Muttervater aus dam_sire (Programm)
    oder p_nomPereMere (pmu_basis)."""
    df = df.copy()
    ds = df["dam_sire"] if "dam_sire" in df else pd.Series(None, index=df.index, dtype=object)
    if "p_nomPereMere" in df:
        ds = ds.where(ds.notna() & (ds.astype("string").str.strip() != ""), df["p_nomPereMere"])
    df["dam_sire"] = ds
    for c in ["sire", "dam_sire"]:
        df[c + "_key"] = norm_name(df[c]) if c in df else pd.Series(pd.NA, index=df.index, dtype="string")
        df.loc[df[c + "_key"].fillna("").isin(["", "NAN", "NONE"]), c + "_key"] = pd.NA
    df["cross_key"] = (df["sire_key"] + " × " + df["dam_sire_key"]).astype("string")
    return df


def konfig_schluessel(r: pd.DataFrame) -> pd.Series:
    """Konfiguration wie bei den Standardzeiten: Bahn | Distanz | track_type | parcours_norm | Corde."""
    idx = r.index
    pn = r["parcours_norm"] if "parcours_norm" in r else pd.Series(None, index=idx, dtype=object)
    roh = r["parcours"] if "parcours" in r else pd.Series(None, index=idx, dtype=object)
    x = pd.DataFrame({
        "bahn": [pmu.norm(h or "") or h for h in r["hippodrome"]],
        "distance_m": pd.to_numeric(r["distance_m"], errors="coerce"),
        "piste": r["track_type"] if "track_type" in r else pd.Series(None, index=idx, dtype=object),
        "parcours_n": [p if isinstance(p, str) else standardzeiten.parcours_norm(q) for p, q in zip(pn, roh)],
        "corde": r["corde"] if "corde" in r else pd.Series(None, index=idx, dtype=object),
    }, index=idx)
    return standardzeiten.konfiguration(x)


def konfig_angleichen(heute: pd.Series, hist_konfig: pd.Series) -> pd.Series:
    """Fehlt heute die Bahnart (Piste '?'), den Schlüssel der häufigsten Konfiguration der Historie mit gleicher
    Bahn, Distanz, Parcours und Corde übernehmen – sonst passt er nur zu wenigen alten Rennen ohne Bahnart."""
    zahl = hist_konfig.dropna().value_counts()
    teile = {k: k.split("|") for k in zahl.index if isinstance(k, str) and k.count("|") == 4}

    def passend(k):
        if not isinstance(k, str) or k.count("|") != 4:
            return k
        b, dist, piste, parc, corde = k.split("|")
        if piste != "?":
            return k
        kand = [(zahl[h], h) for h, t in teile.items()
                if t[2] != "?" and (t[0], t[1], t[3], t[4]) == (b, dist, parc, corde)]
        return max(kand)[1] if kand else k
    return heute.map(passend)


def harville_platz(p, plaetze: int, l2: float = HARVILLE_L2, l3: float = HARVILLE_L3) -> np.ndarray:
    """Platzwahrscheinlichkeit je Starter aus Siegwahrscheinlichkeiten p (Harville mit Korrektur):
    P = p_i + Σ_j p_j·q2_i/(1−q2_j) [+ Σ_j Σ_k p_j·q2_k/(1−q2_j)·q3_i/(1−q3_j−q3_k)], q2 ∝ p^l2, q3 ∝ p^l3.
    p wird zuvor auf 1 normiert (Marge heraus); l2 = l3 = 1 ergibt das reine Harville-Modell."""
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


def bahn_layout_spalten(h: pd.DataFrame) -> pd.DataFrame:
    """bahn_layout (tight/normal/generous), bahn_gerade (short/normal/long), bahn_richtung (right/left) je Zeile aus
    bahn_layout.csv über den Bahnnamen; Bahnen, die dort fehlen, bleiben leer."""
    if "hippodrome" not in h:
        return h
    lay = [bahn_profil.layout(b) or {} for b in h["hippodrome"]]
    for spalte, k in (("bahn_layout", "layout"), ("bahn_gerade", "gerade"), ("bahn_richtung", "richtung")):
        h[spalte] = pd.Series([x.get(k) for x in lay], index=h.index, dtype=object)
    return h


FELD_KLASSEN = ((7, "klein"), (12, "normal"))   # Starter: bis 7 klein, 8–12 normal, ab 13 groß


def feld_klasse(n) -> str | None:
    """Feldgröße für die Jockey-Vorliebe: klein (≤ 7 Starter), normal (8–12), groß (13+)."""
    n = _num(n)
    return None if n is None else next((name for grenze, name in FELD_KLASSEN if n <= grenze), "groß")


def platz_erwartung(h: pd.DataFrame, lam=None) -> pd.Series:
    """Erwartete Platzwahrscheinlichkeit je Starter aus den Endquoten seines Rennens (Harville mit Korrektur).
    Marge herausgerechnet über die Starter mit Quote; ohne Quote (oder < 2 Quoten im Rennen) NaN.
    lam: geschätzte Markt-Exponenten des Einlauf-Modells (Liste ab λ_1, einlauf.laden(BASE)["markt"]) – die Vorgabe
    0,8 / 0,65 überschätzt die Platzchance von Außenseitern um etwa 6 %."""
    l2, l3 = (float(lam[1]), float(lam[2])) if lam is not None and len(lam) >= 3 else (HARVILLE_L2, HARVILLE_L3)
    out = pd.Series(np.nan, index=h.index)
    if h.empty:
        return out
    q = pd.to_numeric(h["odds_final"], errors="coerce")
    ok = q.notna() & (q > 1)
    d = pd.DataFrame({"race": h.loc[ok, "race_id"].astype(str), "p": 1 / q[ok], "n": h.loc[ok, "n_runners"],
                      "pos": np.flatnonzero(ok.to_numpy())}).sort_values("race", kind="stable")
    werte = np.full(len(h), np.nan)
    race, p, n, pos = (d[c].to_numpy() for c in ("race", "p", "n", "pos"))
    grenzen = np.flatnonzero(race[1:] != race[:-1]) + 1
    for a, b in zip(np.r_[0, grenzen], np.r_[grenzen, len(race)]):
        if b - a < 2:
            continue
        n_ = int(n[a]) if not np.isnan(n[a]) else b - a
        werte[pos[a:b]] = harville_platz(p[a:b], 2 if n_ <= PLATZ_GRENZE else 3, l2, l3)
    out[:] = werte
    return out


def preisgeld_je_platz(r: pd.DataFrame) -> pd.DataFrame:
    """pz1 … pz5 je Rennen: Preisgeld für Platz 1 … 5 (PMU montantOffert…, sonst Anteil am Rennpreis)."""
    r = r.copy()
    for i, (sp, anteil) in enumerate(zip(PREIS_SPALTEN, PREIS_ANTEILE), 1):
        offen = pd.to_numeric(r[sp], errors="coerce") if sp in r else pd.Series(np.nan, index=r.index)
        r[f"pz{i}"] = offen.fillna(r["prize_eur"] * anteil)
    return r


def gewinn_vorher(h: pd.DataFrame, tage: int = KLASSE_TAGE) -> pd.DataFrame:
    """Je Lauf: Läufe und gewonnenes Preisgeld des Pferdes in den `tage` Tagen davor (ohne den Lauf selbst)
    -> runs_prev, earn_prev, epr_prev (Gewinn je Lauf)."""
    h = h.copy()
    if h.empty:
        for c in ["runs_prev", "earn_prev", "epr_prev"]:
            h[c] = np.nan
        return h
    x = h[["horse_id", "date", "prize_won"]].copy()
    x["_i"] = np.arange(len(x))
    x = x.sort_values(["horse_id", "date"], kind="stable")
    roll = x.set_index("date").groupby("horse_id", sort=False)["prize_won"].rolling(f"{tage}D", closed="left")
    summe, anzahl = roll.sum().to_numpy(), roll.count().to_numpy()
    runs = np.empty(len(x)); earn = np.empty(len(x))
    runs[x["_i"].to_numpy()] = np.nan_to_num(anzahl)
    earn[x["_i"].to_numpy()] = np.nan_to_num(summe)
    h["runs_prev"], h["earn_prev"] = runs, earn
    h["epr_prev"] = (h["earn_prev"] / h["runs_prev"]).where(h["runs_prev"] > 0)
    return h


def mittel_vorher(h: pd.DataFrame, schluessel: str, spalte: str,
                  tage: int | None = KLASSE_TAGE) -> tuple[np.ndarray, np.ndarray]:
    """Je Lauf: Zahl der Läufe und Ø von `spalte` der Gruppe `schluessel` (Pferd, Trainer …) in den `tage` Tagen
    vor dem Renntag bzw. (tage=None) in allen früheren Läufen – der Renntag selbst zählt nie mit."""
    runs, mittel = np.full(len(h), np.nan), np.full(len(h), np.nan)
    if h.empty or schluessel not in h:
        return runs, mittel
    x = h[[schluessel, "date", spalte]].copy()
    x["_i"] = np.arange(len(x))
    x = x[x[schluessel].notna()].sort_values([schluessel, "date"], kind="stable")
    if x.empty:
        return runs, mittel
    if tage is None:
        alle, tag_ = x.groupby(schluessel, sort=False), x.groupby([schluessel, "date"], sort=False)
        summe = (alle[spalte].cumsum() - tag_[spalte].cumsum()).to_numpy()
        anzahl = (alle.cumcount() - tag_.cumcount()).to_numpy()
    else:
        roll = x.set_index("date").groupby(schluessel, sort=False)[spalte].rolling(f"{tage}D", closed="left")
        summe, anzahl = np.nan_to_num(roll.sum().to_numpy()), np.nan_to_num(roll.count().to_numpy())
    i = x["_i"].to_numpy()
    runs[i] = anzahl
    mittel[i] = np.where(anzahl > 0, summe / np.maximum(anzahl, 1), np.nan)
    return runs, mittel


def verbindung_wert(runs: dict, wert: dict) -> np.ndarray:
    """Gewichtetes Ø aus Trainer, Besitzer, Züchter (KLASSE_VERBINDUNG); wer weniger als KLASSE_VERB_MIN Läufe hat,
    fällt weg, die übrigen Gewichte werden hochgerechnet."""
    summe = gewicht = 0.0
    for rolle, g in KLASSE_VERBINDUNG.items():
        r_, w_ = np.asarray(runs[rolle], dtype=float), np.asarray(wert[rolle], dtype=float)
        ok = (r_ >= KLASSE_VERB_MIN) & ~np.isnan(w_)
        summe = summe + np.where(ok, g * np.where(ok, w_, 0.0), 0.0)
        gewicht = gewicht + np.where(ok, g, 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(gewicht > 0, summe / np.where(gewicht > 0, gewicht, 1.0), np.nan)


def ist_erfahren(datum, erster_start, beginn, alter) -> np.ndarray:
    """Erster Start mindestens KLASSE_ERFAHREN_TAGE vor dem Rennen. Reicht die Historie dafür nicht zurück
    (Rennen im ersten Jahr der Sammlung), zählt ersatzweise das Alter: ab 4 Jahren erfahren."""
    tage = KLASSE_ERFAHREN_TAGE
    datum, erster_start = pd.to_datetime(pd.Series(datum)), pd.to_datetime(pd.Series(erster_start))
    alter = pd.to_numeric(pd.Series(alter), errors="coerce").to_numpy()
    lang = ((datum - erster_start).dt.days >= tage).to_numpy()
    unbekannt = ((datum - pd.Timestamp(beginn)).dt.days < tage).to_numpy()
    return lang | (unbekannt & (alter >= 4))


def klassen_wert(h: pd.DataFrame) -> pd.DataFrame:
    """Je Lauf der Beitrag des Pferdes zur Basis des Index €/L+: Ø log(1 + Preisgeld) je Lauf (lp).
    Liegt der erste Start mindestens ein Jahr zurück, immer das eigene Ø (KLASSE_TAGE davor; ohne Lauf in dieser
    Zeit über alle früheren Läufe); davor das gewichtete Ø von Trainer 50 %, Besitzer 30 % und Züchter 20 % – nur
    aus Läufen ihrer Pferde im ersten Jahr, damit der Ersatz zu Neulingen passt -> lp, kl_jung, epr_kl, epr_eigen."""
    h = h.copy()
    if h.empty:
        h["lp"], h["kl_jung"], h["epr_kl"], h["epr_eigen"] = np.nan, False, np.nan, False
        return h
    h["lp"] = np.log1p(pd.to_numeric(h["prize_won"], errors="coerce").fillna(0).clip(lower=0))
    erfahren = ist_erfahren(h["date"], h.groupby("horse_id")["date"].transform("min"), h["date"].min(), h["age"])
    n_j, m_j = mittel_vorher(h, "horse_id", "lp")
    _, m_a = mittel_vorher(h, "horse_id", "lp", tage=None)
    eigen = np.where(n_j > 0, m_j, m_a)
    jung = ~erfahren
    neu = h[jung]
    runs, wert = {}, {}
    for rolle in KLASSE_VERBINDUNG:
        runs[rolle], wert[rolle] = np.full(len(h), np.nan), np.full(len(h), np.nan)
        runs[rolle][jung], wert[rolle][jung] = mittel_vorher(neu, rolle + "_key", "lp")
    h["kl_jung"] = jung
    h["epr_eigen"] = erfahren & ~np.isnan(eigen)
    h["epr_kl"] = np.where(h["epr_eigen"], eigen, verbindung_wert(runs, wert))
    return h


# --------------------------------------------------------------------------
# Historie vorbereiten
# --------------------------------------------------------------------------
def vorbereiten(races: pd.DataFrame, runners: pd.DataFrame, trk_races: pd.DataFrame | None = None,
                trk_runners: pd.DataFrame | None = None, trk_sections: pd.DataFrame | None = None,
                trk_leader: pd.DataFrame | None = None,
                standards: pd.DataFrame | None = None, extern: pd.DataFrame | None = None,
                extern_runners: pd.DataFrame | None = None, platz_lambda=None) -> pd.DataFrame:
    """Eine Zeile je Starter und Rennen, mit Renndaten und Tracking-Kennzahlen.
    platz_lambda: Exponenten des Einlauf-Modells für die Platzerwartung aus der Endquote (einlauf.laden(BASE)["markt"],
    Liste ab λ_1); ohne: HARVILLE_L2 / HARVILLE_L3.
    extern: frühere Läufe aus performances-detaillees (pmu.perf_zeilen, Tabelle pmu_laeufe_extern) – Flachrennen,
    die nicht in der Historie stehen (PMH-Provinzrennen, Ausland), kommen als Zeilen mit extern=True dazu
    (extern_zeilen); extern_runners: weitere Starter zur Zuordnung der Quelle (z. B. die heutigen).
    Die Tempi der Schlussphase und der Finish-Index werden aus tracking_sections neu gebildet
    (speedfig.rohwerte_aus_abschnitten); die geparsten Spalten dienen nur als Ersatz."""
    if races.empty or runners.empty:
        return pd.DataFrame()
    r = races.drop_duplicates("race_id", keep="last").copy()
    r["date"] = pd.to_datetime(r["race_id"].astype(str).str[:8], format="%Y%m%d", errors="coerce")
    r["distance_m"] = pd.to_numeric(r["distance_m"], errors="coerce")
    r["prize_eur"] = pd.to_numeric(r.get("prize_eur"), errors="coerce")
    r["going_value"] = to_float(r["going_value"]) if "going_value" in r else np.nan
    # Boden: nur die Bodengruppe des offiziellen Begriffs (rtr_arr.GOING_MAP), nicht der Penetrometer-Wert
    r["going_pmu"] = going_historie(r)
    r["going_class"] = r["going_pmu"]
    r["dist_bucket"] = r["distance_m"].map(dist_bucket)
    r["dist_group"] = r["distance_m"].map(rtr_arr.distance_group)     # Distanzgruppe für die Vorlieben
    r["racetype"] = r["categorie"].map(kategorie) if "categorie" in r else None
    r["course_key"] = norm_name(r["hippodrome"])
    r["konfig"] = konfig_schluessel(r)
    r = preisgeld_je_platz(r)

    runners = gewicht_getragen(runners)                    # getragenes Gewicht, auch für ARR/RTR (ratings_je_lauf)
    runners = pmu.add_lengths(runners)                     # Längen neu aus der Angabe von PMU, auch für alte Tage
    h = runners.drop_duplicates(["race_id", "saddle_no"], keep="last").copy()
    h["saddle_no"] = pd.to_numeric(h["saddle_no"], errors="coerce")
    for c in ["horse", "jockey", "trainer", "owner", "breeder"]:
        h[c + "_key"] = norm_name(h[c]) if c in h else pd.Series(pd.NA, index=h.index, dtype="string")
    h = abstammung_keys(h)
    h["horse_id"] = h["horse_key"].fillna("?") + "|" + h["sire_key"].fillna("?")
    for c in ["odds_final", "odds_morning", "weight_kg", "weight_assigned_kg", "finish_pos", "lengths_behind",
              "lengths_prev", "age"]:
        if c in h:
            h[c] = pd.to_numeric(h[c], errors="coerce")
        else:
            h[c] = np.nan
    h.loc[(h["odds_final"] < 1.01) | (h["odds_final"] > 1000), "odds_final"] = np.nan
    stat = h["status"].astype("string").str.upper().fillna("")
    inc = h["incident"].astype("string").str.upper().fillna("") if "incident" in h else ""
    h = h[(stat != "NON_PARTANT") & (inc != "NON_PARTANT")].copy()

    if "conditions_age" not in r:
        r["conditions_age"] = None
    pz = [f"pz{i}" for i in range(1, len(PREIS_ANTEILE) + 1)]
    h = h.merge(r[["race_id", "date", "hippodrome", "course_key", "distance_m", "going", "going_value",
                   "going_pmu", "going_class", "dist_bucket", "dist_group", "prize_eur", "racetype", "conditions_age", "konfig",
                   *pz]],
                on="race_id", how="inner")
    # Preisgeld, das das Pferd in diesem Rennen gewonnen hat (Platz 1 … 5)
    h["prize_won"] = 0.0
    for i, c in enumerate(pz, 1):
        platz = h["finish_pos"] == i
        h.loc[platz, "prize_won"] = h.loc[platz, c]
    h["prize_won"] = h["prize_won"].fillna(0.0)
    h = h.drop(columns=pz)
    # Rennen eines vergangenen Tages ganz ohne Platzierung: abgesagt/annulliert (z. B. La Teste 25.06.2026) – sonst
    # zählte jeder Starter als „nicht im Ziel“ (Pos 0) und hätte einen Phantom-Lauf in der Form
    mit_ergebnis = h["finish_pos"].notna().groupby(h["race_id"]).transform("any")
    h = h[mit_ergebnis | (h["date"] >= pd.Timestamp.now().normalize())].copy()
    h["n_runners"] = h.groupby("race_id")["saddle_no"].transform("count")

    h["won"] = (h["finish_pos"] == 1).astype(int)
    # Platz: bis PLATZ_GRENZE Starter 1.–2., ab 8 Startern 1.–3.
    h["is_place"] = (h["finish_pos"] <= np.where(h["n_runners"] <= PLATZ_GRENZE, 2, 3)).astype(int)
    h["placed"] = h["is_place"]
    h["age_bucket"] = h["age"].map(age_bucket)
    h["age_grp"] = h["age"].map(alter_gruppe)
    h["valeur"] = pd.to_numeric(h["rating"], errors="coerce") if "rating" in h else np.nan
    # Klasse des Rennens: Ø Valeur der Teilnehmer und Ø ihres Gewinns je Lauf in den KLASSE_TAGE davor;
    # cls_epr_kl nur als Basis des Index €/L+ (Ø log-Preisgeld je Lauf, Pferde im ersten Jahr über ihre Verbindungen)
    h = klassen_wert(gewinn_vorher(h))
    h["cls_val"] = h.groupby("race_id")["valeur"].transform("mean")
    h["cls_epr"] = h.groupby("race_id")["epr_prev"].transform("mean")
    h["cls_epr_kl"] = h.groupby("race_id")["epr_kl"].transform("mean").round(3)
    fav = h.groupby("race_id")["odds_final"].transform("min")
    h["odds_rank"] = h.groupby("race_id")["odds_final"].rank(method="min")   # Rang der Eventualquote
    h["favourite"] = (h["odds_final"] == fav) & h["odds_final"].notna()
    h["exp_place"] = platz_erwartung(h, platz_lambda)
    # relative Platzierung: 1 = Sieger, 0 = Letzter (für die Startbox-Abweichung)
    h["draw"] = pd.to_numeric(h["draw"], errors="coerce") if "draw" in h else np.nan
    h["rel_place"] = ((h["n_runners"] - h["finish_pos"]) / (h["n_runners"] - 1)).where(h["n_runners"] > 1).clip(0, 1)

    # Abstand des Siegers zum Zweiten (Formzeile "1/9 (1½l)")
    # (bei totem Rennen um Platz 2 gibt es zwei Zweite, einer davon „Ex-Aequo“ = 0 – der größere Abstand zählt)
    zweite = h[h["finish_pos"] == 2].groupby("race_id")["lengths_prev"].max()
    sieger = h["finish_pos"] == 1
    h.loc[sieger, "margin"] = h.loc[sieger, "race_id"].map(zweite)
    h.loc[~sieger, "margin"] = h.loc[~sieger, "lengths_behind"]

    # Tracking
    if trk_runners is not None and not trk_runners.empty:
        t = trk_runners.copy()
        t["saddle_no"] = pd.to_numeric(t["saddle_no"], errors="coerce")
        cols = [c for c in ["finish_index", "pos_gain_800_finish", "speed_last600_kmh",
                            "speed_last400_kmh", "dist_vs_winner_m", "distance_covered_m", "last600_s",
                            "official_time_s", "behind_winner_s", "vmax_kmh"] if c in t]
        for c in cols:
            t[c] = pd.to_numeric(t[c], errors="coerce")
        t = t.drop_duplicates(["race_id", "saddle_no"], keep="last")[["race_id", "saddle_no", *cols]]
        h = h.merge(t, on=["race_id", "saddle_no"], how="left")
        h["tracking"] = h["race_id"].isin(set(t["race_id"]))
    else:
        h["tracking"] = False
    for c in ["speed_last600_kmh", "speed_last400_kmh", "finish_index", "pos_gain_800_finish", "dist_vs_winner_m"]:
        if c not in h:
            h[c] = np.nan
    # Tempi der Schlussphase, Finish-Index, Wegfaktor und Gegenprobe neu aus den Abschnitten
    h = speedfig.rohwerte_aus_abschnitten(h, trk_sections)
    schritt = speedfig.schritt_aus_abschnitten(trk_sections)          # Schrittlänge Rennmitte / Finish
    if len(schritt):
        h = h.merge(schritt, on=["race_id", "saddle_no"], how="left")
    if trk_races is not None and not trk_races.empty and "pace_ratio" in trk_races:
        pc = [c for c in ["pace_ratio", "pace_early_kmh"] if c in trk_races]
        p = trk_races.drop_duplicates("race_id", keep="last")[["race_id", *pc]].copy()
        for c in pc:
            p[c] = pd.to_numeric(p[c], errors="coerce")
        h = h.merge(p, on="race_id", how="left")
    if "pace_early_kmh" not in h:
        h["pace_early_kmh"] = np.nan
    # Frühes Tempo für Daten, die vor der Spalte pace_early_kmh geparst wurden: aus tracking_leader
    fehlt = h["pace_early_kmh"].isna()
    if fehlt.any() and trk_leader is not None and not trk_leader.empty:
        distanz = r.drop_duplicates("race_id").set_index("race_id")["distance_m"]
        ersatz = speedfig.pace_frueh_aus_leader(trk_leader[trk_leader["race_id"].isin(h.loc[fehlt, "race_id"])], distanz)
        h.loc[fehlt, "pace_early_kmh"] = h.loc[fehlt, "race_id"].map(ersatz)
    if trk_sections is not None and not trk_sections.empty:
        h = h.merge(position_vor_finish(trk_sections), on=["race_id", "saddle_no"], how="left")
        h = h.merge(position_frueh(trk_sections), on=["race_id", "saddle_no"], how="left")
    for c in list(PLAUSIBEL) + ["pos_before", "pos_before_m", "early_pos", "stride_mid_m", "stride_last_m",
                                "stride_change_pct"]:
        if c not in h:
            h[c] = np.nan
    for c, (lo, hi) in PLAUSIBEL.items():
        h[c] = h[c].where(h[c].between(lo, hi))
    # Schrittlänge und Höchsttempo relativ zum damaligen Feld (Abstand zum Ø der Starter mit Wert)
    for c, rel in (("stride_mid_m", "stride_rel"), ("vmax_kmh", "vmax_rel")):
        h[rel] = h[c] - h.groupby("race_id")[c].transform("mean")
    h["pace_class"] = h["pace_ratio"].map(pace_klasse)
    h["early_pct"] = ((h["early_pos"] - 1) / (h["n_runners"] - 1).where(h["n_runners"] > 1)).clip(0, 1)
    ok = h["pos_before"].notna() & (h["n_runners"] > 0)
    h["fifth"] = np.where(ok, np.ceil(h["pos_before"] / h["n_runners"].clip(lower=1) * 5).clip(1, 5), np.nan)
    for k in (1, 2, 3):                                   # Fünftel der ersten drei im Ziel (für die Formzeile)
        top = h[h["finish_pos"] == k].drop_duplicates("race_id").set_index("race_id")["fifth"]
        h[f"fifth_p{k}"] = h["race_id"].map(top)

    # Weg: gelaufene Meter gegenüber dem Median aller Starter im Rennen (nicht gegenüber dem Sieger)
    h["weg_med"] = h["dist_vs_winner_m"] - h.groupby("race_id")["dist_vs_winner_m"].transform("median")
    h = speedfig.berechnen(h, trk_sections)
    # ΔL600 A / ΔB200 A: verglichen innerhalb Tag × Kurs × Going, Pace/Distanz und Klasse der Gruppe korrigiert
    h = tempo_delta.berechnen(h, trk_sections)
    # TR: Zeit-Rating nach Timeform-Art mit Upgrade aus dem Finishing Speed
    h = timeform_ratings.berechnen(h, trk_sections, trk_leader, standards)
    h = h.merge(ratings_je_lauf(races, runners), on=["race_id", "horse_id"], how="left")
    h["extern"] = False
    if extern is not None and len(extern):
        quellen = runners if extern_runners is None or not len(extern_runners) else \
            pd.concat([runners, extern_runners], ignore_index=True, sort=False)
        ex = extern_zeilen(extern, quellen, h)
        if len(ex):
            with warnings.catch_warnings():                 # leere Spalten der externen Zeilen sind gewollt
                warnings.simplefilter("ignore", FutureWarning)
                h = pd.concat([h, ex], ignore_index=True, sort=False)
    h["feld_klasse"] = h["n_runners"].map(feld_klasse)          # Feldgröße für die Jockey-Vorliebe
    h = bahn_layout_spalten(h)                                  # Layout, Zielgerade, Richtung (auch externe Läufe)
    return h.sort_values(["date", "race_id", "finish_pos"]).reset_index(drop=True)


# Auslandsbahnen (Teilnamen, ohne Akzente, groß) – externe Läufe dort gelten als Ausland, alle übrigen als PMH/
# Frankreich. Die Detail-Leistungen nennen kein Land; die Liste deckt die Bahnen ab, auf denen französische
# Galopper üblicherweise laufen.
AUSLAND_BAHNEN = (
    # Deutschland
    "DORTMUND", "KOLN", "COLOGNE", "BADEN", "IFFEZHEIM", "HOPPEGARTEN", "MUNCHEN", "MUENCHEN", "RIEM", "DUSSELDORF",
    "DUESSELDORF", "HAMBURG", "HANNOVER", "KREFELD", "MULHEIM", "MUELHEIM", "FRANKFURT", "LEIPZIG", "MAGDEBURG",
    "DRESDEN", "DOBERAN", "HALLE", "NEUSS", "SAARBRUCKEN", "BREMEN", "HASSLOCH",
    # Großbritannien, Irland
    "ASCOT", "NEWMARKET", "YORK", "GOODWOOD", "EPSOM", "DONCASTER", "SANDOWN", "KEMPTON", "LINGFIELD",
    "WOLVERHAMPTON", "CHELMSFORD", "NEWCASTLE", "SOUTHWELL", "HAYDOCK", "CHESTER", "NEWBURY", "WINDSOR", "SALISBURY",
    "LEICESTER", "NOTTINGHAM", "PONTEFRACT", "REDCAR", "RIPON", "THIRSK", "BEVERLEY", "CATTERICK", "BATH", "BRIGHTON",
    "CARLISLE", "HAMILTON", "MUSSELBURGH", "AYR", "LEOPARDSTOWN", "CURRAGH", "DUNDALK", "GALWAY", "NAAS", "NAVAN",
    "CORK", "FAIRYHOUSE", "PUNCHESTOWN", "GOWRAN", "TIPPERARY", "LIMERICK", "KILLARNEY", "LISTOWEL", "ROSCOMMON",
    "SLIGO", "BELLEWSTOWN", "DOWN ROYAL", "LAYTOWN", "BALLINROBE", "WEXFORD",
    # Spanien, Italien, Benelux, Schweiz, Skandinavien, Osteuropa
    "SAN SEBASTIAN", "LASARTE", "ZARZUELA", "MADRID", "DOS HERMANAS", "SEVILLA", "MIJAS", "PINEDA",
    "SAN SIRO", "MILANO", "ROMA", "CAPANNELLE", "PISA", "SAN ROSSORE", "NAPOLI", "AGNANO", "MERANO", "FIRENZE",
    "TORINO", "VARESE", "SIRACUSA", "MONS", "GHLIN", "WAREGEM", "KUURNE", "OSTENDE", "DUINDIGT",
    "ST MORITZ", "SAINT MORITZ", "FRAUENFELD", "AARAU", "DIELSDORF", "AVENCHES", "MAIENFELD", "ZURICH",
    "JAGERSRO", "BRO PARK", "GOTEBORG", "OVREVOLL", "KLAMPENBORG", "CHUCHLE", "PRAHA", "PRAGUE", "PARDUBICE",
    "BRATISLAVA", "SLUZEWIEC", "WARSZAWA", "WARSAW", "BUDAPEST", "KINCSEM", "EBREICHSDORF", "WIEN",
    # Übersee
    "MEYDAN", "DUBAI", "JEBEL ALI", "ABU DHABI", "DOHA", "AL RAYYAN", "RIYADH", "KING ABDULAZIZ", "SHA TIN",
    "HAPPY VALLEY", "TOKYO", "KYOTO", "NAKAYAMA", "HANSHIN", "SANTA ANITA", "KEENELAND", "BELMONT", "SARATOGA",
    "CHURCHILL", "DEL MAR", "GULFSTREAM", "WOODBINE", "FLEMINGTON", "RANDWICK", "CAULFIELD", "MOONEE VALLEY",
    "SINGAPORE", "KRANJI", "MAROC", "CASABLANCA", "RABAT", "MARRAKECH", "KHEMISSET", "EL JADIDA", "SETTAT",
    "TUNIS", "KSAR SAID", "VELIEFENDI", "ISTANBUL", "MARONAS", "PALERMO", "SAN ISIDRO", "GAVEA", "CIDADE JARDIM",
    # französische Namen, wie sie die PMU für Auslandsbahnen verwendet
    "HANOVRE", "VARSOVIE", "MILAN", "MUNICH", "FRANCFORT", "HAMBOURG", "BADE", "COLOGNE", "DUSSELDORF", "BREME",
    "SARREBRUCK", "LEIPZIG", "SAINT SEBASTIEN", "SEVILLE", "ROME", "NAPLES", "TURIN", "FLORENCE", "PISE", "MERAN",
    "SYRACUSE", "VIENNE", "PRAGUE", "BUDAPEST", "BRATISLAVA", "STOCKHOLM", "OSLO", "COPENHAGUE", "GOTEBORG",
    "LONDRES", "DUBLIN", "SAINT MORITZ", "ZURICH", "OSTENDE", "MONS", "WAREGEM", "RIYAD", "SINGAPOUR",
    "HONG KONG", "ABOU DHABI", "DOUBAI",
)
# Übersee (eigener, schwächerer Rennbetrieb): zählt im Modell wie Ausland, Karte „Übersee“
UEBERSEE_BAHNEN = ("MARTINIQUE", "CARRERE", "GUADELOUPE", "REUNION", "CHAMP FLEURI", "SAINT DENIS DE LA REUNION",
                   "GUYANE", "KOUROU", "NOUVELLE CALEDONIE", "NOUMEA", "TAHITI", "POLYNESIE", "MAYOTTE")


def _bahn_text(hippodrome) -> str:
    return " " + re.sub(r"[^A-Z0-9]+", " ", unicodedata.normalize("NFKD", str(hippodrome or "")).encode(
        "ascii", "ignore").decode().upper()) + " "


def extern_art(hippodrome) -> str:
    """Art eines externen Laufs nach der Bahn: 'Ausland', 'Übersee' (Martinique, Réunion …) oder 'PMH' (Frankreich)."""
    t = _bahn_text(hippodrome)
    if any(f" {b} " in t for b in UEBERSEE_BAHNEN):
        return "Übersee"
    return "Ausland" if any(f" {b} " in t for b in AUSLAND_BAHNEN) else "PMH"


_BAHN_FUELL = {"LA", "LE", "LES", "DE", "DU", "DES", "D", "L", "SUR", "EN", "ET", "AUX", "HIPPODROME"}


def bahn_kern(hippodrome) -> str:
    """Bahnname ohne Akzente, Satzzeichen und Füllwörter: 'La Teste-de-Buch' → 'TESTE BUCH'."""
    return " ".join(w for w in _bahn_text(hippodrome).split() if w not in _BAHN_FUELL)


def pmu_bahnen(h: pd.DataFrame) -> set:
    """Bahnkerne aller Läufe der eigenen PMU-Historie (ohne externe Zeilen)."""
    if not len(h) or "hippodrome" not in h:
        return set()
    b = h["hippodrome"][~h["extern"].eq(True)] if "extern" in h else h["hippodrome"]
    return {k for k in map(bahn_kern, b.dropna().unique()) if k}


def ist_pmu_bahn(hippodrome, bahnen: set) -> bool:
    """Liegt die Bahn im PMU-Programm? Gleicher Kern oder der eine als ganze Wörter im anderen enthalten
    ('DEAUVILLE LA TOUQUES' ↔ 'DEAUVILLE'); Teilnamen erst ab 4 Zeichen."""
    k = bahn_kern(hippodrome)
    if not k:
        return False
    if k in bahnen:
        return True
    for b in bahnen:
        kurz, lang = (k, b) if len(k) <= len(b) else (b, k)
        if len(kurz) >= 4 and f" {kurz} " in f" {lang} ":
            return True
    return False


def extern_arten(hippodrome: pd.Series, bahnen: set) -> pd.Series:
    """Art je externem Lauf: 'PMU' (Bahn aus dem PMU-Programm, nur nicht in unserer Historie – z. B. vor deren
    Beginn; Karte „nachgetragen“), sonst extern_art (PMH / Ausland / Übersee)."""
    cache: dict = {}

    def art(b):
        if b not in cache:
            a = extern_art(b)
            cache[b] = "PMU" if a == "PMH" and ist_pmu_bahn(b, bahnen) else a
        return cache[b]
    return hippodrome.map(art)


def extern_kennzeichen(h: pd.DataFrame) -> pd.Series:
    """True für echte externe Läufe (PMH, Ausland, Übersee); externe Läufe auf PMU-Bahnen zählen wie PMU-Läufe."""
    ext = h["extern"].eq(True) if "extern" in h else pd.Series(False, index=h.index)
    if not ext.any():
        return ext
    if "extern_art" in h:
        art = h["extern_art"].where(ext)
    else:
        art = pd.Series(None, index=h.index, dtype=object)
    fehlt = ext & art.isna()
    if fehlt.any():
        art.loc[fehlt] = extern_arten(h.loc[fehlt, "hippodrome"], pmu_bahnen(h))
    return ext & art.ne("PMU")


def ist_ausland(hippodrome) -> bool:
    """Bahn im Ausland oder in Übersee? (Teilnamen aus AUSLAND_BAHNEN / UEBERSEE_BAHNEN, ohne Akzente)"""
    return extern_art(hippodrome) != "PMH"


def historie_beginn(h: pd.DataFrame):
    """Erster Tag der eigenen (PMU-)Historie – externe Läufe reichen weiter zurück und zählen hier nicht."""
    if not len(h):
        return None
    d = h["date"][~h["extern"].eq(True)] if "extern" in h else h["date"]
    return d.min() if len(d) else h["date"].min()


EXTERN_PLAETZE = 5             # Detail-Leistungen nennen die Plätze 1–5; dahinter nur „im Ziel“ (NON_PLACE)
EXTERN_MAX_STARTER = 40       # mehr Starter gibt es im Flachrennen nicht – darüber Datenfehler
EXTERN_DISZIPLIN = {"PLAT"}     # externe Läufe nur aus Flachrennen (Hindernis: anderer Sport, eigene Form)


def extern_zeilen(ext: pd.DataFrame, quellen: pd.DataFrame, h: pd.DataFrame) -> pd.DataFrame:
    """Externe Läufe (pmu.perf_zeilen) als Historien-Zeilen: Pferd über die Quelle (race_id + Startnummer → Name|Vater
    wie horse_id), nur Flachrennen, ohne Läufe, die schon in der Historie stehen (gleiches Pferd, gleicher Tag), je
    Pferd und Tag einmal. Ergebnis, Starterzahl, Pos, Preisgeld (Anteil des Platzes), Kurs, Distanz, Boden; keine
    Quote, kein Tracking, keine Verbindungen (Jockey/Trainer/Vater bleiben leer, damit A/E und Abstammung nur aus
    vollständigen Läufen kommen). extern=True."""
    e = ext.copy()
    if "discipline" in e:
        e = e[e["discipline"].astype(str).str.upper().isin(EXTERN_DISZIPLIN)]
    q = quellen.drop_duplicates(["race_id", "saddle_no"], keep="last")[["race_id", "saddle_no", "horse", "sire"]].copy()
    q["horse_id"] = norm_name(q["horse"]).fillna("?") + "|" + norm_name(q["sire"]).fillna("?")
    q["saddle_no"] = pd.to_numeric(q["saddle_no"], errors="coerce")
    e["quelle_no"] = pd.to_numeric(e["quelle_no"], errors="coerce")
    e = e.merge(q[["race_id", "saddle_no", "horse_id"]].rename(columns={"race_id": "quelle_race_id",
                                                                         "saddle_no": "quelle_no"}),
                on=["quelle_race_id", "quelle_no"], how="inner")
    e["date"] = pd.to_datetime(e["date"], errors="coerce")
    e = e.dropna(subset=["date", "horse_id"])
    # nicht gelaufen (z. B. abgesagtes Meeting): weder eigener Platz noch ein Sieger bekannt – ein gelaufenes Rennen
    # nennt in den Detail-Leistungen immer den Sieger; ältere Rohdaten ohne Spalte „sieger“ bleiben unverändert
    if "sieger" in e:
        e = e[pd.to_numeric(e["finish_pos"], errors="coerce").notna() | e["sieger"].notna()]
    schon = set(zip(h["horse_id"], h["date"])) if len(h) else set()
    e = e[[(a, b) not in schon for a, b in zip(e["horse_id"], e["date"])]]
    e = e.drop_duplicates(["horse_id", "date"], keep="first")
    if not len(e):
        return pd.DataFrame()
    for c in ["prize_eur", "distance_m", "n_runners", "finish_pos", "weight_kg", "draw"]:
        e[c] = pd.to_numeric(e[c], errors="coerce")
    # Starterzahl unplausibel (0 = unbekannt, v. a. Ausland; Ausreißer wie 2200): leer – Pos dann unbekannt, nicht 0
    e["n_runners"] = e["n_runners"].where(e["n_runners"].between(2, EXTERN_MAX_STARTER))
    e["n_runners"] = e["n_runners"].where(e["finish_pos"].isna() | (e["finish_pos"] <= e["n_runners"]))
    z = pd.DataFrame({"race_id": e["date"].dt.strftime("%Y%m%d") + "X" + norm_name(e["hippodrome"]).fillna("?") + "|"
                                 + e["race_name"].astype(str).str[:40],
                      "date": e["date"], "horse_id": e["horse_id"], "horse": e["horse"],
                      "horse_key": e["horse_id"].str.split("|").str[0], "hippodrome": e["hippodrome"],
                      "course_key": norm_name(e["hippodrome"]), "distance_m": e["distance_m"], "going": e["going"],
                      "prize_eur": e["prize_eur"], "finish_pos": e["finish_pos"], "n_runners": e["n_runners"],
                      "weight_kg": e["weight_kg"], "jockey": e["jockey"], "draw": e["draw"], "blinkers": e["blinkers"],
                      "race_name": e["race_name"], "status": "PARTANT"}).reset_index(drop=True)
    for c in ["lengths_behind", "lengths_min", "margin_sieger", "zeit_sieger_s"]:     # ältere Rohdaten: fehlen
        z[c] = pd.to_numeric(e[c], errors="coerce").to_numpy() if c in e else np.nan
    z["sieger"] = e["sieger"].to_numpy() if "sieger" in e else None
    z["platzierte"] = e["platzierte"].to_numpy() if "platzierte" in e else None
    z["margin"] = np.where(z["finish_pos"] == 1, z["margin_sieger"], z["lengths_behind"])
    z["ausland"] = [ist_ausland(b) for b in z["hippodrome"]]
    z["extern_art"] = extern_arten(z["hippodrome"], pmu_bahnen(h)).to_numpy()
    z["going_pmu"] = [going_klasse(g, annahme=False) for g in z["going"]]
    z["going_class"] = z["going_pmu"]
    z["dist_bucket"] = z["distance_m"].map(dist_bucket)
    z["dist_group"] = z["distance_m"].map(rtr_arr.distance_group)
    z["won"] = (z["finish_pos"] == 1).astype(int)
    z["is_place"] = (z["finish_pos"] <= np.where(z["n_runners"] <= PLATZ_GRENZE, 2, 3)).astype(int)
    z["placed"] = z["is_place"]
    # im Ziel ab Platz 6 ohne Nummer (NON_PLACE): Pos aus der Mitte der Plätze 6 … Starterzahl geschätzt, nicht 0
    st_ = e["status_arrivee"] if "status_arrivee" in e else pd.Series("", index=e.index)
    ab6 = z["finish_pos"].isna() & st_.astype(str).str.upper().eq("NON_PLACE").to_numpy()
    z["pos_ab"] = np.where(ab6, EXTERN_PLAETZE + 1, np.nan)
    pos = z["finish_pos"].where(~ab6, ((EXTERN_PLAETZE + 1 + z["n_runners"]) / 2).clip(upper=z["n_runners"]))
    z["rel_place"] = ((z["n_runners"] - pos) / (z["n_runners"] - 1)).where(z["n_runners"] > 1).clip(0, 1)
    anteil = z["finish_pos"].map(lambda p: PREIS_ANTEILE[int(p) - 1] if pd.notna(p) and 1 <= p <= len(PREIS_ANTEILE)
                                 else 0.0)
    z["prize_won"] = (z["prize_eur"].fillna(0) * anteil).astype(float)
    # Alter und Geschlecht aus den vollständigen Läufen des Pferdes (Alter auf das Jahr des Laufs umgerechnet)
    if len(h) and "age" in h:
        ref = h.dropna(subset=["age"]).drop_duplicates("horse_id", keep="last").set_index("horse_id")
        a = z["horse_id"].map(ref["age"])
        j = z["horse_id"].map(ref["date"].dt.year)
        z["age"] = a - (j - z["date"].dt.year)
        if "sex" in ref:
            z["sex"] = z["horse_id"].map(ref["sex"])
    z["favourite"], z["tracking"], z["ausgeritten"], z["extern"] = False, False, False, True
    return z


def ratings_je_lauf(races: pd.DataFrame, runners: pd.DataFrame, **kw) -> pd.DataFrame:
    """RTR (rating after race) und ARR je gespeichertem Lauf, berechnet wie in PT_Vorarbeiten (rtr_arr.py).

    Bewertet werden alle Starter mit Platz, in zeitlicher Reihenfolge. Das Pferd wird über horse_id
    (Name|Vater) identifiziert, wie im Rest der Race Card. Längen zum Sieger = Summe der Abstände zum
    Vordermann (fehlende zählen 0, wie im Notebook). Rückgabe: race_id, horse_id, rtr, arr, rating_filled."""
    leer = pd.DataFrame(columns=["race_id", "horse_id", "rtr", "arr", "rating_filled"])
    if races.empty or runners.empty:
        return leer
    r = races.drop_duplicates("race_id", keep="last").copy()
    r["date"] = pd.to_datetime(r["race_id"].astype(str).str[:8], format="%Y%m%d", errors="coerce")
    r["distance_m"] = pd.to_numeric(r["distance_m"], errors="coerce")
    r["going_category"] = [going_klasse(g) for g in r.get("going", pd.Series(None, index=r.index))]
    r["distance_group"] = r["distance_m"].map(rtr_arr.distance_group)
    r["prize"] = pd.to_numeric(r.get("prize_eur"), errors="coerce")
    if "categorie" not in r:
        r["categorie"] = None

    h = runners.drop_duplicates(["race_id", "saddle_no"], keep="last").copy()
    for c in ["horse", "sire"]:
        h[c + "_key"] = norm_name(h[c]) if c in h else pd.Series(pd.NA, index=h.index, dtype="string")
    h["horse"] = (h["horse_key"].fillna("?") + "|" + h["sire_key"].fillna("?")).astype(object)
    for c in ["weight_kg", "rating", "finish_pos", "lengths_prev", "age"]:
        h[c] = pd.to_numeric(h[c], errors="coerce") if c in h else np.nan
    h = h.merge(r[["race_id", "date", "going_category", "distance_group", "prize", "categorie"]], on="race_id")
    h = h.drop_duplicates(["race_id", "horse"], keep="first").sort_values(["date", "race_id"], kind="stable")
    # Lauf-Nr. des Pferdes über alle Zeilen (wie im Notebook vor dem Filter auf Starter mit Platz)
    h["horse_run"] = h.groupby("horse").cumcount() + 1
    h = h[h["finish_pos"].notna()].sort_values(["race_id", "finish_pos"], kind="stable")
    if h.empty:
        return leer
    gap = h["lengths_prev"].where(h["finish_pos"] > 1, 0.0).fillna(0.0).clip(lower=0)
    # totes Rennen: alle auf demselben Platz gleich weit zurück (ein Pferd trägt den Abstand, die anderen 0)
    je_platz = gap.groupby([h["race_id"], h["finish_pos"]]).transform("max")
    erster = ~h.duplicated(["race_id", "finish_pos"])
    h["lengths_back"] = je_platz.where(erster, 0.0).groupby(h["race_id"]).cumsum()
    h["race_id"] = h["race_id"].astype(object)
    d = rtr_arr.berechnen(h[["race_id", "date", "horse", "finish_pos", "lengths_back", "weight_kg", "rating", "age",
                             "going_category", "distance_group", "prize", "categorie", "horse_run"]], **kw)
    return (d.rename(columns={"horse": "horse_id"})[["race_id", "horse_id", "rtr", "arr", "rating_filled"]]
             .astype({"race_id": runners["race_id"].dtype}, errors="ignore"))


def going_gewicht(lauf, heute) -> float:
    """Ähnlichkeit zweier Bodengruppen (VERY FAST … VERY SLOW, PSF) als Gewicht: 1 bei gleicher Gruppe, halbes
    Gewicht bei SCHNITT_GOING_STUFEN Gruppen Abstand; PSF gegen Gras GOING_PSF_GRAS; unbekannt -> 1 (neutral).
    Nimmt auch Bodenbegriffe ('Bon souple') und ordnet sie der Gruppe zu."""
    a, b = going_klasse(lauf), going_klasse(heute)
    if a is None or b is None or BODEN_UNBEKANNT in (a, b):
        return 1.0
    if (a == "PSF") != (b == "PSF"):
        return GOING_PSF_GRAS
    if a == "PSF":
        return 1.0
    sa, sb = GOING_STUFE.get(a), GOING_STUFE.get(b)
    if sa is None or sb is None:
        return 1.0
    return 1.0 / (1.0 + abs(sa - sb) / SCHNITT_GOING_STUFEN)


def lauf_gewichte(w: pd.DataFrame, dist_heute, going_heute) -> pd.Series:
    """Gewicht je früherem Lauf für die Kacheln (TR, ΔL600 A, ΔB200 A): Distanzähnlichkeit × Going-Ähnlichkeit.
    Distanz: 1 / (1 + |Distanz − heute| / SCHNITT_DIST_M); Going: going_gewicht (offizieller Bodenbegriff)."""
    d_heute = _num(dist_heute)
    g_dist = ((1 / (1 + (w["distance_m"] - d_heute).abs() / SCHNITT_DIST_M)).fillna(1.0) if d_heute is not None
              else pd.Series(1.0, index=w.index))
    g_going = (w["going_pmu"].map(lambda g: going_gewicht(g, going_heute)) if "going_pmu" in w
               else pd.Series(1.0, index=w.index))
    return (g_dist * g_going).astype(float)


def gewichteter_schnitt(laeufe: pd.DataFrame, spalte: str, dist_heute, going_heute) -> dict:
    """Kachel TR bzw. ARR: gewichteter Ø von `spalte` über die letzten SCHNITT_LAEUFE Läufe mit Wert
    (`laeufe` neueste zuerst), Gewicht = lauf_gewichte (Distanz × Going). Keine Schrumpfung – TR und ARR sind
    absolute Niveaus (TR um 100, ARR in kg), nicht Abweichungen um 0."""
    if spalte not in laeufe:
        return {"avg": None, "sd": None, "runs": 0, "gewichte": [], "best": None}
    w = laeufe.dropna(subset=[spalte]).head(SCHNITT_LAEUFE)
    if not len(w):
        return {"avg": None, "sd": None, "runs": 0, "gewichte": [], "best": None}
    gew = lauf_gewichte(w, dist_heute, going_heute)
    return {"avg": float((gew * w[spalte]).sum() / gew.sum()),
            "sd": float(w[spalte].std()) if len(w) >= 2 else None, "runs": int(len(w)),
            "gewichte": [round(float(x), 2) for x in gew], "best": float(w[spalte].max())}


def tr_schnitt(laeufe: pd.DataFrame, dist_heute, going_heute) -> dict:
    """TR-Kachel: gewichteter Ø der TR (lb, bei 55 kg); `laeufe` bereits ohne gedeckelte Läufe."""
    return gewichteter_schnitt(laeufe, "tr", dist_heute, going_heute)


def _tr_heute(tr, gewicht):
    """TR (lb, auf REF_WEIGHT_KG bezogen) auf das heutige Gewicht umgerechnet: TR − (Gewicht − 55 kg) in lb."""
    t, g = _num(tr, 2), _num(gewicht, 2)
    if t is None:
        return None
    if g is None:
        return round(t)
    return round(t - (g - timeform_ratings.REF_WEIGHT_KG) * timeform_ratings.LB_PER_KG)


def _adj(wert, gewicht):
    """Rating bereinigt nach Gewicht: wert − gewicht + GEWICHT_REF."""
    w, g = _num(wert, 2), _num(gewicht, 2)
    return None if w is None or g is None else round(w - g + GEWICHT_REF, 1)


def position_vor_finish(sections: pd.DataFrame, meter: int = POS_VOR_FINISH_M) -> pd.DataFrame:
    """Position je Starter am Messpunkt, der `meter` vor dem Ziel am nächsten liegt."""
    s = sections.copy()
    for c in ["saddle_no", "m_to_go", "position"]:
        s[c] = pd.to_numeric(s[c], errors="coerce")
    s = s[(s["m_to_go"] > 0) & s["position"].notna()]
    if s.empty:
        return pd.DataFrame(columns=["race_id", "saddle_no", "pos_before", "pos_before_m"])
    s["_abst"] = (s["m_to_go"] - meter).abs()
    s = s.sort_values(["race_id", "saddle_no", "_abst", "m_to_go"])
    s = s.drop_duplicates(["race_id", "saddle_no"])
    return s.rename(columns={"position": "pos_before", "m_to_go": "pos_before_m"})[
        ["race_id", "saddle_no", "pos_before", "pos_before_m"]]


def position_frueh(sections: pd.DataFrame) -> pd.DataFrame:
    """Frühe Position: Platz am ersten Messpunkt nach dem Start (Ende des ersten Abschnitts)."""
    s = sections.copy()
    for c in ["saddle_no", "m_to_go", "position"]:
        s[c] = pd.to_numeric(s[c], errors="coerce")
    s = s[(s["m_to_go"] > 0) & s["position"].notna()]
    if s.empty:
        return pd.DataFrame(columns=["race_id", "saddle_no", "early_pos"])
    s = s.sort_values(["race_id", "saddle_no", "m_to_go"], ascending=[True, True, False])
    s = s.drop_duplicates(["race_id", "saddle_no"])
    return s.rename(columns={"position": "early_pos"})[["race_id", "saddle_no", "early_pos"]]


def stil(early_pct) -> tuple[str, str] | tuple[None, None]:
    v = _num(early_pct, 3)
    if v is None:
        return None, None
    return next((k, lab) for bis, k, lab in STIL if v <= bis)


def pace_kalibrierung(h: pd.DataFrame) -> dict:
    """Wie hängt das Tempo eines Rennens von der Zahl der Tempomacher und der Feldgröße ab?

    Für jedes frühere Rennen mit Pace-Ratio wird gezählt, wie viele Starter VOR diesem Rennen
    (Mittel ihrer letzten STIL_LAEUFE frühen Positionen) als Tempomacher galten. Die Pace-Ratio
    hängt stark von der Distanz ab, deshalb wird ihre Abweichung von der Norm der Distanzgruppe
    per Regression erklärt:  Abweichung = a + b · Tempomacher + c · (Starter − PACE_FELD_REF)."""
    leer = {"norm": {}, "coef": None, "gesamt": None, "rennen": 0}
    if h.empty or "early_pct" not in h or h["early_pct"].notna().sum() < MIN_GRUPPE:
        return leer
    t = h[h["early_pct"].notna()].sort_values(["date", "race_id"])
    vorher = (t.groupby("horse_id")["early_pct"]
                .transform(lambda x: x.shift().rolling(STIL_LAEUFE, min_periods=1).mean()))
    h2 = h[["race_id", "saddle_no", "horse_id"]].merge(
        pd.DataFrame({"race_id": t["race_id"], "saddle_no": t["saddle_no"], "stil_vorher": vorher}),
        on=["race_id", "saddle_no"], how="left")
    per_rennen = (h2.assign(front=h2["stil_vorher"] <= TEMPOMACHER)
                    .groupby("race_id").agg(n_front=("front", "sum"), bekannt=("stil_vorher", "count")))
    r = (h.drop_duplicates("race_id")[["race_id", "pace_ratio", "dist_bucket", "n_runners"]]
          .merge(per_rennen, on="race_id", how="inner"))
    r = r[r["pace_ratio"].notna() & (r["bekannt"] >= 3) & r["n_runners"].notna()]
    if len(r) < MIN_GRUPPE:
        return leer
    norm = r.groupby("dist_bucket")["pace_ratio"].mean()
    y = (r["pace_ratio"] - r["dist_bucket"].map(norm)).to_numpy()
    X = np.column_stack([np.ones(len(r)), r["n_front"].clip(upper=5), r["n_runners"] - PACE_FELD_REF])
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    return {"norm": {k: round(float(v), 1) for k, v in norm.items()},
            "coef": {"a": round(float(coef[0]), 3), "front": round(float(coef[1]), 3),
                     "field": round(float(coef[2]), 3)},
            "gesamt": round(float(r["pace_ratio"].mean()), 1), "rennen": int(len(r))}


def _iv(g: pd.DataFrame, maske: pd.Series) -> float | None:
    """Impact Value: Anteil an den Siegern / Anteil an den Startern."""
    starter, sieger = maske.mean(), g["won"].sum()
    if not starter or not sieger:
        return None
    return float(g.loc[maske, "won"].sum() / sieger / starter)


def _bias(g: pd.DataFrame) -> dict | None:
    rennen = g["race_id"].nunique()
    if rennen < MIN_BIAS_RENNEN:
        return None
    vorne, hinten = _iv(g, g["early_pct"] <= BIAS_VORNE), _iv(g, g["early_pct"] >= BIAS_HINTEN)
    if vorne is None or hinten is None:
        return None
    return {"races": int(rennen), "iv_front": round(vorne, 2), "iv_back": round(hinten, 2),
            "bias": round(vorne - hinten, 2)}


def bahn_bias(h: pd.DataFrame) -> dict:
    """Waren an einer Bahn über eine Distanz Frontrenner oder abwartend gerittene Pferde
    erfolgreicher? bias = IV(vorderes Drittel früh) − IV(hinteres Drittel früh); positiv = vorne besser.
    Schlüssel: (Bahn, Distanz), ersatzweise (Bahn, Distanzgruppe); dazu der Schnitt aller Bahnen."""
    if h.empty or "early_pct" not in h:
        return {"exakt": {}, "gruppe": {}, "gesamt": None}
    t = h[h["early_pct"].notna()]
    return {"exakt": {k: b for k, g in t.groupby(["course_key", "distance_m"]) if (b := _bias(g))},
            "gruppe": {k: b for k, g in t.groupby(["course_key", "dist_bucket"]) if (b := _bias(g))},
            "gesamt": _bias(t)}


VERLAUF_MIN_STARTER = 8      # Rennverlauf erst ab so vielen Startern mit früher Position
VERLAUF_MIN_RENNEN = 15      # Norm je Bahn/Distanz ab so vielen Rennen, sonst Bahn/Distanzgruppe, sonst alle
VERLAUF_ANTEIL = 0.25        # je so viele Rennen (unten/oben) gelten als „vorne“ bzw. „hinten begünstigt“
VERLAUF_VORNE, VERLAUF_HINTEN = 0.25, 0.6   # frühe Position des Pferdes: vorne bis / hinten ab


def rennverlauf(h: pd.DataFrame, lern: pd.DataFrame) -> pd.DataFrame:
    """Wer hat im Rennen gewonnen – die vorne oder die hinten? Je Rennen: Ø frühe Position der ersten drei im Ziel
    minus Ø frühe Position des Feldes (negativ = vorne gewonnen), gegen die Norm der Bahn/Distanz (gelernt auf `lern`).
    Je Starter: mit dem Verlauf (Position passte zum Verlauf) oder gegen den Verlauf."""
    def je_rennen(d: pd.DataFrame) -> pd.DataFrame:
        t = d[d["early_pct"].notna() & d["finish_pos"].notna()]
        g = t.groupby("race_id")
        r = pd.DataFrame({"n": g.size(), "feld": g["early_pct"].mean(),
                          "top3": t[t["finish_pos"] <= 3].groupby("race_id")["early_pct"].mean()})
        r = r[r["n"] >= VERLAUF_MIN_STARTER].dropna()
        r["verlauf"] = r["top3"] - r["feld"]
        info = d.drop_duplicates("race_id").set_index("race_id")[["course_key", "distance_m", "dist_bucket"]]
        return r.join(info)
    alle, gelernt = je_rennen(h), je_rennen(lern)
    if alle.empty or gelernt.empty:
        for c in ["verlauf", "verlauf_rel", "verlauf_kl", "verlauf_pferd"]:
            h[c] = np.nan if c in ("verlauf", "verlauf_rel") else None
        return h
    def norm(keys):
        s = gelernt.groupby(keys)["verlauf"].agg(["mean", "size"])
        return s[s["size"] >= VERLAUF_MIN_RENNEN]["mean"]
    n1, n2, n0 = norm(["course_key", "distance_m"]), norm(["course_key", "dist_bucket"]), gelernt["verlauf"].mean()
    erw = [n1.get((c, d), n2.get((c, b), n0)) for c, d, b in zip(alle["course_key"], alle["distance_m"], alle["dist_bucket"])]
    alle["verlauf_rel"] = alle["verlauf"] - np.array(erw, dtype=float)
    lo, hi = gelernt["verlauf"].sub(gelernt["verlauf"].mean()).quantile([VERLAUF_ANTEIL, 1 - VERLAUF_ANTEIL])
    alle["verlauf_kl"] = np.select([alle["verlauf_rel"] <= lo, alle["verlauf_rel"] >= hi], ["vorne", "hinten"], "neutral")
    h = h.drop(columns=[c for c in ["verlauf", "verlauf_rel", "verlauf_kl"] if c in h]).merge(
        alle[["verlauf", "verlauf_rel", "verlauf_kl"]], left_on="race_id", right_index=True, how="left")
    vorne, hinten = h["early_pct"] <= VERLAUF_VORNE, h["early_pct"] >= VERLAUF_HINTEN
    kl = h["verlauf_kl"]
    h["verlauf_pferd"] = np.select(
        [(kl.eq("vorne") & hinten) | (kl.eq("hinten") & vorne), (kl.eq("vorne") & vorne) | (kl.eq("hinten") & hinten),
         kl.notna() & h["early_pct"].notna()], ["gegen", "mit", "neutral"], None)
    return h


def pace_szenario(stile: list[dict], dist_bucket: str | None, kal: dict) -> dict:
    """Erwartetes Tempo aus den Laufstilen der heutigen Starter."""
    bekannt = [x for x in stile if x["style"]]
    n_front = sum(1 for x in bekannt if x["early"] <= TEMPOMACHER)
    out = {"n_front": n_front, "known": len(bekannt), "runners": len(stile),
           "groups": {k: [x["no"] for x in bekannt if x["style"] == k] for _, k, _ in STIL},
           "unknown": [x["no"] for x in stile if not x["style"]],
           "expected": None, "norm": None, "diff": None, "label": None, "basis": None}
    norm = kal["norm"].get(dist_bucket, kal["gesamt"])
    c = kal["coef"]
    if norm is None or c is None or len(bekannt) < 3:
        return out
    teil_front = c["front"] * min(n_front, 5)
    teil_feld = c["field"] * (len(stile) - PACE_FELD_REF)
    diff = c["a"] + teil_front + teil_feld
    out.update(expected=round(norm + diff, 1), norm=norm, diff=round(diff, 2), basis=kal["rennen"],
               part_front=round(teil_front, 2), part_field=round(teil_feld, 2), coef=c,
               label="schnell" if diff >= PACE_SCHWELLE else "langsam" if diff <= -PACE_SCHWELLE else "normal")
    return out


# --------------------------------------------------------------------------
# Statistiken
# --------------------------------------------------------------------------
def _rec(g: pd.DataFrame) -> dict:
    """Bilanz einer Gruppe. A/E = A/E Platz: Plätze ÷ Σ erwartete Platzwahrscheinlichkeit (Harville mit Korrektur,
    ohne Marge), nur Läufe mit Quote. ae_win: klassisches A/E auf Sieg (Siege ÷ Σ 1/Quote) zum Vergleich."""
    runs = int(len(g))
    wins = int(g["won"].sum())
    mit = g["odds_final"].notna()
    exp_w = float((1 / g.loc[mit, "odds_final"]).sum())
    wins_mit = int(g.loc[mit, "won"].sum())
    if "exp_place" in g:
        mp = g["exp_place"].notna()
        exp = float(g.loc[mp, "exp_place"].sum())
        pl_mit = int(g.loc[mp, "placed"].sum())
        n_mit = int(mp.sum())
    else:
        exp, pl_mit, n_mit = 0.0, 0, 0
    epr = float(g["prize_won"].mean()) if runs and "prize_won" in g else None
    return {"runs": runs, "wins": wins, "places": int(g["placed"].sum()),
            "exp": _num(exp), "ae": _num(pl_mit / exp) if exp > 0 else None,
            "ae_win": _num(wins_mit / exp_w) if exp_w > 0 else None, "epr": _num(epr, 0),
            "pl_exp": pl_mit, "n_exp": n_mit}          # Plätze und Läufe, über die A/E gerechnet ist


def _leer() -> dict:
    return {"runs": 0, "wins": 0, "places": 0, "exp": None, "ae": None, "ae_win": None, "epr": None,
            "pl_exp": 0, "n_exp": 0}


def ae_abweichung(teil: dict, gesamt: dict | None) -> dict | None:
    """Weicht das A/E einer Teilgruppe (z. B. Trainer auf diesem Kurs) vom Rest derselben Person/Linie ab?
    Maßstab = A/E des Rests (gesamt minus Teil). Erwartete Plätze der Teilgruppe = Σ Erwartung × A/E Rest,
    Varianz ≈ E·(1 − E/n). Auffällig (sig), wenn A/E Teil ÷ A/E Rest mindestens AE_MIN_ABW von 1 entfernt
    ist und mindestens AE_Z Standardfehler, bei mindestens AE_MIN_REST Läufen im Rest. None ohne Grundlage."""
    if not gesamt or not teil or not teil.get("n_exp") or not teil.get("exp"):
        return None
    n_r = gesamt.get("n_exp", 0) - teil["n_exp"]
    e_r = (gesamt.get("exp") or 0) - teil["exp"]
    p_r = gesamt.get("pl_exp", 0) - teil["pl_exp"]
    if n_r <= 0 or e_r <= 0 or p_r <= 0:
        return None
    basis = p_r / e_r
    erw = teil["exp"] * basis
    var = erw * max(1 - erw / teil["n_exp"], 0.05)
    z = (teil["pl_exp"] - erw) / np.sqrt(var) if var > 0 else 0.0
    ratio = (teil["pl_exp"] / teil["exp"]) / basis
    return {"base": _num(basis), "ratio": _num(ratio), "z": _num(z, 1), "rest": int(n_r),
            "sig": bool(abs(ratio - 1) >= AE_MIN_ABW and abs(z) >= AE_Z and n_r >= AE_MIN_REST),
            "dir": 1 if ratio > 1 else -1}


def _perzentil(sortiert: np.ndarray, wert) -> int | None:
    """Anteil (0–100) der Werte, die kleiner oder gleich `wert` sind."""
    v = _num(wert)
    if v is None or not len(sortiert):
        return None
    return int(round(100 * np.searchsorted(sortiert, v, side="right") / len(sortiert)))


def gruppen(h: pd.DataFrame, keys: list[str]) -> dict:
    """{schlüssel: rec} für alle Kombinationen der Spalten `keys`."""
    if h.empty:
        return {}
    d = h.dropna(subset=keys)
    if "going_pmu" in keys:                              # Läufe ohne Bodenangabe zählen in keiner Bodengruppe
        d = d[d["going_pmu"] != BODEN_UNBEKANNT]
    out = {}
    for k, g in d.groupby(keys if len(keys) > 1 else keys[0], sort=False):
        out[k] = _rec(g)
    return out


# --------------------------------------------------------------------------
# Programm des Tages
# --------------------------------------------------------------------------
def programm(tag: date, session: requests.Session | None = None, *, nur_flach: bool = True,
             pause: float = 0.3) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Heutige französische Flachrennen (auch noch nicht gelaufene) samt Startern."""
    s = session or requests.Session()
    meets = pmu.meetings(tag, s, nur_flach=nur_flach, nur_gelaufen=False)
    if meets is None:
        raise RuntimeError(f"PMU-Programm nicht erreichbar ({pmu.LETZTER_FEHLER})")
    races, runners = pmu.starter(tag, s, meets, pause=pause)
    races = bahnart_nachladen(races, tag, s, pause=pause)
    return pd.DataFrame(races), pd.DataFrame(runners)


def _nicht_vollblut_rennen(r) -> bool:
    """Rennen für Araber/Anglo-Araber/AQPS laut Ausschreibung, Kategorie oder Name (wie im Dashboard)."""
    from vollblut import ist_nicht_vollblut
    g = r.get if hasattr(r, "get") else (lambda k: None)
    return bool(ist_nicht_vollblut(g("conditions"), g("c_conditions"), g("categorie"), g("race_name")))


def bahnart_nachladen(races: list[dict], tag: date, s: requests.Session, *, pause: float = 0.3) -> list[dict]:
    """Bahnart (typePiste) und fehlenden Parcours aus der Detailseite jedes Rennens ergänzen – das Tagesprogramm
    liefert sie nicht, pmu_basis (Historie) holt sie dort. Ohne sie passt der Konfigurationsschlüssel
    (Startbox, Standardzeiten) nicht zur Historie. Nicht erreichbar: Feld bleibt leer (Rückfall in baue_daten).
    Dazu die Ausschreibung (conditions): an ihr erkennt die Karte Rennen für Araber/AQPS (nicht_vollblut)."""
    import pmu_basis
    d = tag.strftime("%d%m%Y")
    for z in races:
        if z.get("track_type") and z.get("conditions"):
            continue
        try:
            det = pmu_basis._hole(s, pmu_basis.RACE_PFAD.format(d=d, r=z["reunion"], c=z["race_no"])) or {}
        except Exception:                                        # Netz/Antwort kaputt: Rückfall greift
            det = {}
        if isinstance(det, dict):
            z["track_type"] = det.get("typePiste") or z.get("track_type")
            z["conditions"] = det.get("conditions") or z.get("conditions")
            if not z.get("parcours") and det.get("parcours"):
                z["parcours"] = det["parcours"]
        time.sleep(pause)
    return races


# --------------------------------------------------------------------------
# Race Card bauen
# --------------------------------------------------------------------------
def _formzeile(z, gewicht_heute=None) -> dict:
    """Eine Formzeile. RTR/ARR bereinigt mit dem heutigen Gewicht (gewicht_heute), nicht mit dem damaligen."""
    return {
        "date": z["date"].strftime("%Y-%m-%d"), "race_id": z["race_id"],
        "extern": bool(z.get("extern") == True),                       # Lauf aus performances-detaillees
        "race_name": _txt(z.get("race_name")) if z.get("extern") == True else None,
        "course": _txt(z["hippodrome"]), "dist": _num(z["distance_m"], 0),
        "going": _txt(z["going"]), "going_value": _num(z["going_value"], 1),
        "prize": _num(z["prize_eur"], 0), "type": _txt(z["racetype"]),
        "cls_val": _num(z.get("cls_val"), 1), "cls_epr": _num(z.get("cls_epr"), 0),
        "cls_epr_kl": _num(z.get("cls_epr_kl"), 3), "won_eur": _num(z.get("prize_won"), 0),
        "pos": _num(z["finish_pos"], 0), "ran": _num(z["n_runners"], 0),
        "pos_ab": _num(z.get("pos_ab"), 0),                 # extern: im Ziel ab diesem Platz, genauer unbekannt
        "lb_min": _num(z.get("lengths_min"), 1),            # extern ab Platz 6: mindestens so viele Längen zurück
        "ausland": bool(z.get("ausland") == True),
        "extern_art": (_txt(z.get("extern_art")) or extern_art(z.get("hippodrome"))) if z.get("extern") == True else None,
        "sieger": _txt(z.get("sieger")) if z.get("extern") == True else None,
        "margin": _num(z.get("margin"), 2), "weight": _num(z["weight_kg"], 1),
        "jockey": _txt(z.get("jockey")), "odds": _num(z["odds_final"], 1),
        "odds_rank": _num(z.get("odds_rank"), 0),
        "valeur": _num(z.get("valeur"), 1), "blinkers": _txt(z.get("blinkers")), "draw": _num(z.get("draw"), 0),
        "comment": _txt(z.get("comment")),
        "incident": _txt(z.get("incident")), "fav": bool(z["favourite"]),
        "tracking": bool(z["tracking"]), "unreliable": bool(z.get("ausgeritten") is True),
        "early_pos": _num(z.get("early_pos"), 0),
        "pos_before": _num(z["pos_before"], 0), "pos_before_m": _num(z["pos_before_m"], 0),
        "fifth": _num(z["fifth"], 0), "pace_ratio": _num(z["pace_ratio"], 1),
        "top3_fifth": [_num(z.get(f"fifth_p{k}"), 0) for k in (1, 2, 3)],   # Fünftel des 1., 2., 3. im Ziel
        "finish_index": _num(z["finish_index"], 1), "fi_adj": _num(z.get("fi_adj"), 1),
        "weg_med": _num(z.get("weg_med"), 1), "pos_gain": _num(z["pos_gain_800_finish"], 0),
        "l600": _num(z["speed_last600_kmh"], 2), "b200": _num(z.get("best200_kmh"), 2),
        "b200_seg": _txt(z.get("best200_seg")),
        "tr": _num(z.get("tr"), 0), "tr_heute": _tr_heute(z.get("tr"), gewicht_heute) if pd.notna(z.get("tr")) else None,
        "tr_zeit": _num(z.get("tr_zeit"), 0), "tr_upg": _num(z.get("tr_upgrade"), 1),
        "tr_cap": bool(z.get("tr_gedeckelt") == 1),
        "tr_ga": _num(z.get("tr_ga"), 2), "fs": _num(z.get("fs_pct"), 1), "fs_opt": _num(z.get("fs_opt"), 1),
        "fs_race": _num(z.get("fs_race"), 1), "fs_par": _num(z.get("fs_par"), 1),
        "dl600_a": _num(z.get("d_L600_A"), 2), "dl600_k": _num(z.get("k_L600"), 2),
        "db200_a": _num(z.get("d_B200_A"), 2), "db200_k": _num(z.get("k_B200"), 2),
        "path_factor": _num(z.get("path_factor"), 3),
        "sec_mismatch": bool(z.get("last600_mismatch") is True),
        "rtr": _num(z.get("rtr"), 1), "rtr_adj": _adj(z.get("rtr"), gewicht_heute),
        "arr": _num(z.get("arr"), 1), "arr_adj": _adj(z.get("arr"), gewicht_heute),
        "rating_filled": bool(pd.isna(z.get("rating")) and pd.notna(z.get("rating_filled"))),
        # Rennverlauf: wer gewann (vorne/hinten/neutral, Wert gegen die Norm der Bahn) und lief das Pferd mit/gegen ihn
        "verlauf": _txt(z.get("verlauf_kl")), "verlauf_wert": _num(z.get("verlauf_rel"), 2),
        "verlauf_pferd": _txt(z.get("verlauf_pferd")),
        "verlauf_plus": bool(z.get("verlauf_pferd") == "gegen" and pd.notna(z.get("finish_pos"))
                             and (z["finish_pos"] <= 3 or (pd.notna(z.get("rel_place")) and z["rel_place"] >= 0.6))),
    }


KPI_TAGE = 365           # Vergleichs-Overlay ARR/TR: Läufe der letzten so vielen Tage
KPI_FENSTER = {"arr": 5, "tr": 10}   # schlechtere Läufe anderer Pferde nur bis so weit unter dem gewählten Wert (kg / lb)


PREF_ALLE_MAX = 30       # Vorlieben-Overlay: so viele Zeilen je Person (nach Läufen), die heutige kommt immer dazu


def layout_anzeige(k) -> str:
    """tight/normal/generous -> Bahn eng/normal/weit."""
    return "Bahn " + bahn_profil.LAYOUT_LAB.get(k, str(k))


def richtung_anzeige(k) -> str:
    """right/left -> Rechtskurs/Linkskurs."""
    return {"right": "Rechtskurs", "left": "Linkskurs"}.get(k, str(k))


def feld_anzeige(k) -> str:
    """klein/normal/groß -> Feld mit Starterzahl."""
    return {"klein": "Feld klein (≤ 7)", "normal": "Feld normal (8–12)", "groß": "Feld groß (13+)"}.get(k, str(k))


def _name_lab(k) -> str:
    return str(k).title()


# Vorlieben-Overlay: Tabelle -> (Quelle in pref, Stelle der Person im Schlüssel, Beschriftung der Kategorie)
PREF_ALLE = {
    "trainer_jockey": ("trainer_jockey", 0, _name_lab), "trainer_course": ("trainer_course", 0, _name_lab),
    "trainer_type": ("trainer_type", 0, str), "trainer_age": ("trainer_age", 0, str),
    "jockey_course": ("jockey_course", 0, _name_lab), "jockey_trainer": ("trainer_jockey", 1, _name_lab),
    "jockey_horse": ("jockey_horse", 0, lambda k: str(k).split("|")[0].title()),
    "jockey_layout": ("jockey_layout", 0, lambda k: layout_anzeige(k)),
    "jockey_richtung": ("jockey_richtung", 0, lambda k: richtung_anzeige(k)),
    "jockey_feld": ("jockey_feld", 0, lambda k: feld_anzeige(k)),
    "sire_dist": ("sire_dist", 0, lambda d: f"{d} m"), "sire_going": ("sire_going", 0, going_anzeige),
    "sire_age": ("sire_age", 0, str),
    "dam_sire_dist": ("dam_sire_dist", 0, lambda d: f"{d} m"), "dam_sire_going": ("dam_sire_going", 0, going_anzeige),
    "dam_sire_age": ("dam_sire_age", 0, str),
}


# Abstammungsprofil (Vater/Muttervater): Lage der Linie auf vier Skalen als Perzentil gegen alle Väter bzw. alle
# Muttervater der Historie – Distanz (Sprinter … Steher), Boden (Slow … Fast, nur Gras), Belag (Gras … PSF),
# Alter (2yo … 4yo+)
ABST_DIST_GRENZEN = (1400, 2400)     # Sprinter bis 1400 m, Mitteldistanz bis 2400 m, Steher darüber
ABST_DIST_KAT = ("Sprinter", "Mitteldistanz", "Steher")
ABST_BODEN_KAT = ("Slow", "Fast")    # nur Gras: Slow mit Very slow, Fast mit Very fast
ABST_BELAG_KAT = ("Gras", "PSF")
ABST_REIFE_KAT = ("2yo", "3yo", "4yo+")   # Alter der Nachkommen im Lauf; alle ab 4 Jahren gemeinsam
ABST_REIFE_MONAT = 6                  # Alters-Korrektur von Distanz/Boden/Belag: 3-Jährige bis Juni / ab Juli getrennt
ABST_K = 20                           # Schrumpfen (Läufe): Alters-Faktor zum Linienschnitt, Kategorie-Wert zum Linienwert
ABST_POP_MIN = 50                     # Linie zählt zur Vergleichs-Population ab so vielen Läufen in der Dimension
ABST_SKALEN = {                       # Dimension: (Kategorien links -> rechts, Spalte der Kategorie)
    "dist": (ABST_DIST_KAT, "dist"), "boden": (ABST_BODEN_KAT, "boden"), "belag": (ABST_BELAG_KAT, "belag"),
    "reife": (ABST_REIFE_KAT, "reife")}
ABST_PASST, ABST_PASST_NICHT = 25, 60  # Perzentil-Abstand zur heutigen Kategorie: passt / passt nicht
ABST_NEUTRAL = (30, 70)               # Linie dazwischen: ausgeglichen, Passung immer neutral


def abst_dist_kat(m) -> str | None:
    m = _num(m)
    if m is None:
        return None
    return ABST_DIST_KAT[0] if m <= ABST_DIST_GRENZEN[0] else ABST_DIST_KAT[1] if m <= ABST_DIST_GRENZEN[1] else ABST_DIST_KAT[2]


def abst_boden_kat(g) -> str | None:
    """Slow/Fast auf Gras; PSF hat keine Kategorie auf dieser Skala (siehe abst_belag_kat)."""
    t = str(g or "").upper()
    return None if "PSF" in t else "Fast" if "FAST" in t else "Slow" if "SLOW" in t else None


def abst_belag_kat(g) -> str | None:
    t = str(g or "").upper()
    return "PSF" if "PSF" in t else "Gras" if ("FAST" in t or "SLOW" in t) else None


def abst_reife_kat(alter, monat=None) -> str | None:
    """Altersgruppe 2yo / 3yo / 4yo+ (4-, 7- oder 10-Jährige gleich); der Monat spielt keine Rolle."""
    a = _num(alter)
    if a is None or a < 2:
        return None
    return ABST_REIFE_KAT[0] if a == 2 else ABST_REIFE_KAT[1] if a == 3 else ABST_REIFE_KAT[2]


ABST_BODEN_STUFE = {"VERY SLOW": 0, "SLOW": 1, "FAST": 2, "VERY FAST": 3}   # Gras, für die Lage des heutigen Rennens


def abst_reife_stufe(alter, monat=None) -> float | None:
    """Altersgruppe als Zahl für die Lage des heutigen Rennens: 2yo = 2, 3yo = 3, 4yo+ = 4 (Perzentil unter allen
    Läufen: 2-Jährige links, 4yo+ rechts)."""
    a = _num(alter)
    if a is None or a < 2:
        return None
    return float(min(a, 4))


def _lage_pz(sortiert: np.ndarray, wert) -> int | None:
    """Mittleres Perzentil eines Werts unter allen Läufen (Gleichstände zählen halb)."""
    if wert is None or not len(sortiert):
        return None
    return int(round(100 * (np.searchsorted(sortiert, wert, "left") + np.searchsorted(sortiert, wert, "right"))
                     / 2 / len(sortiert)))


def _abst_band(alter: pd.Series, monat: pd.Series) -> pd.Series:
    """Alters-/Jahreszeit-Band je Lauf: 2j, 3j bis Juni, 3j ab Juli, 4j+ – Grundlage der Korrektur."""
    a = pd.to_numeric(alter, errors="coerce")
    b = np.where(a == 2, "2j", np.where(a == 3, np.where(monat <= ABST_REIFE_MONAT, "3j-1", "3j-2"),
                                         np.where(a >= 4, "4j+", None)))
    return pd.Series(b, index=alter.index, dtype=object)


def abstammung_profil(h: pd.DataFrame, key: str) -> dict:
    """Je Linie (Vater bzw. Muttervater) und Dimension: Wert je Kategorie = Ø aus A/E+ (100 × Plätze ÷ erwartete
    Plätze), Pos+ (Platzanteil) und €/L+ (log(1 + Preisgeld) je Lauf), je 100 = Erwartung. Erwartung je Lauf: bei
    A/E die Platzchance laut Quote, bei Pos+ und €/L+ der Schnitt aller Läufe derselben Kategorie und desselben
    Alters-/Jahreszeit-Bands. Distanz, Boden und Belag sind zusätzlich um das Alters-Profil der Linie korrigiert
    (Erwartung × Stärke der Linie in ihrem Band 2j / 3j bis Juni / 3j ab Juli / 4j+, geschrumpft): 2- und 3-Jährige
    laufen strukturell kürzer, eine frühreife Linie sähe sonst wie ein Sprinter aus.
    Neigung je Dimension = Steigung des Werts von der linken zur rechten Kategorie (Kategorie-Werte zum Linienwert
    hin geschrumpft); Perzentil = Rang dieser Neigung unter allen Linien derselben Rolle mit mindestens
    ABST_POP_MIN Läufen in der Dimension (0 = ganz links, 100 = ganz rechts).
    Rückgabe {Linie: {"runs", dim: {"zeilen": [[Kat, Läufe, Siege, Plätze, Wert, A/E+, Pos+, €/L+]], "neigung",
    "perzentil"}}}."""
    if not len(h) or key not in h:
        return {}
    d = h.dropna(subset=[key]).copy()
    d["monat"] = d["date"].dt.month
    d["won"] = pd.to_numeric(d["won"], errors="coerce").fillna(0)
    d["placed"] = pd.to_numeric(d["placed"], errors="coerce").fillna(0)
    ex = pd.to_numeric(d["exp_place"], errors="coerce") if "exp_place" in d else pd.Series(np.nan, index=d.index)
    n_r = pd.to_numeric(d["n_runners"], errors="coerce") if "n_runners" in d else pd.Series(np.nan, index=d.index)
    rp = pd.to_numeric(d["rel_place"], errors="coerce").fillna(0).where(n_r > 1) if "rel_place" in d else n_r * np.nan
    lp = np.log1p(pd.to_numeric(d["prize_won"], errors="coerce").fillna(0).clip(lower=0)) if "prize_won" in d else n_r * np.nan
    # Kennzahlen: (Wert je Lauf, Erwartung je Lauf oder None = Schnitt der Population in Kategorie × Band)
    d["m_ae"], d["e_ae"] = d["placed"].where(ex.notna()), ex
    d["m_pos"], d["m_epr"] = rp, lp
    d["band"] = _abst_band(d["age"], d["monat"])
    d["dist"] = d["distance_m"].map(abst_dist_kat)
    g_ = d["going_pmu"] if "going_pmu" in d else pd.Series(None, index=d.index)
    gm = {g: (abst_boden_kat(g), abst_belag_kat(g)) for g in g_.dropna().unique()}
    d["boden"] = g_.map(lambda g: gm.get(g, (None, None))[0])
    d["belag"] = g_.map(lambda g: gm.get(g, (None, None))[1])
    d["reife"] = [abst_reife_kat(a, m) for a, m in zip(d["age"], d["monat"])]
    out: dict = {}
    # Lage des heutigen Rennens auf den Skalen: Perzentil unter allen Läufen (Distanz, Boden auf Gras in vier Stufen,
    # Alter × Monat); Belag nur zwei Kategorien
    out["_lage"] = {"dist": np.sort(pd.to_numeric(d["distance_m"], errors="coerce").dropna().to_numpy()),
                    "boden": np.sort(g_.map(lambda g: ABST_BODEN_STUFE.get(str(g).upper())).dropna().to_numpy(float)),
                    "reife": np.sort(np.array([v for v in (abst_reife_stufe(a, m) for a, m in zip(d["age"], d["monat"]))
                                               if v is not None], float))}
    for k_, n in d.groupby(key).size().items():
        out[k_] = {"runs": int(n)}
    for dim, (kats, spalte) in ABST_SKALEN.items():
        t = d.dropna(subset=[spalte]).copy()
        if not len(t):
            continue
        korr = dim != "reife"
        zelle = [spalte, "band"] if korr else [spalte]
        idx = {}
        for m in ("ae", "pos", "epr"):
            mm = t[f"m_{m}"]
            if m == "ae":
                e = t["e_ae"].where(mm.notna())
            else:                                      # Erwartung: Schnitt aller Läufe in Kategorie (× Band)
                e = mm.groupby([t[c] for c in zelle]).transform("mean").where(mm.notna())
            if korr:                                    # Alters-Profil der Linie: Stärke im Band ÷ Linienschnitt
                lin = pd.DataFrame({"k": t[key], "b": t["band"], "m": mm.fillna(0).where(mm.notna(), 0),
                                    "e": e.fillna(0), "n": mm.notna().astype(int)})
                ges = lin.groupby("k")[["m", "e"]].sum()
                I = (ges["m"] / ges["e"]).where(ges["e"] > 0)
                bd = lin.dropna(subset=["b"]).groupby(["k", "b"])[["m", "e", "n"]].sum()
                i_l = I.reindex(bd.index.get_level_values(0)).to_numpy()
                e_lauf = (bd["e"] / bd["n"].clip(lower=1)).to_numpy()
                with np.errstate(divide="ignore", invalid="ignore"):   # Linie ohne Platz / ohne Erwartung: Faktor 1
                    f = ((bd["m"].to_numpy() + ABST_K * i_l * e_lauf) / (bd["e"].to_numpy() + ABST_K * e_lauf)) / i_l
                fk = pd.Series(np.where(np.isfinite(f), f, 1.0), index=bd.index)
                e = e * fk.reindex(pd.MultiIndex.from_arrays([t[key], t["band"]])).fillna(1.0).to_numpy()
            agg = pd.DataFrame({"k": t[key], "c": t[spalte], "m": mm, "e": e}).dropna()
            s_ = agg.groupby(["k", "c"])[["m", "e"]].sum()
            idx[m] = (100 * s_["m"] / s_["e"]).where(s_["e"] > 0)
        bil = t.groupby([key, spalte]).agg(runs=("won", "size"), wins=("won", "sum"), places=("placed", "sum"))
        ix = pd.DataFrame(idx)
        ix.index = ix.index.set_names(bil.index.names)
        tab = bil.join(ix)
        tab["wert"] = tab[["ae", "pos", "epr"]].mean(axis=1)
        # Neigung je Linie: Kategorie-Werte zum Linienwert hin geschrumpft, Steigung links -> rechts
        pos_k = {k: i for i, k in enumerate(kats)}
        neig = {}
        for k_, g in tab.groupby(level=0):
            g = g.droplevel(0)
            g = g[g.index.isin(kats) & g["wert"].notna()]
            if len(g) < 2:
                continue
            n_, w_ = g["runs"].to_numpy(float), g["wert"].to_numpy(float)
            W = float((n_ * w_).sum() / n_.sum())
            ws = (n_ * w_ + ABST_K * W) / (n_ + ABST_K)
            x_ = np.array([pos_k[c] for c in g.index], float) / (len(kats) - 1)
            xm = (n_ * x_).sum() / n_.sum()
            nenner = (n_ * (x_ - xm) ** 2).sum()
            if nenner > 0:
                neig[k_] = (float((n_ * (x_ - xm) * (ws - W)).sum() / nenner), int(n_.sum()))
        pop = pd.Series({k_: v for k_, (v, n_) in neig.items() if n_ >= ABST_POP_MIN}, dtype=float)
        sortiert = np.sort(pop.to_numpy())
        for k_, g in tab.groupby(level=0):
            g = g.droplevel(0)
            nv = neig.get(k_)
            pz = (int(round(100 * (np.searchsorted(sortiert, nv[0], side="left")
                                   + np.searchsorted(sortiert, nv[0], side="right")) / 2 / len(sortiert)))
                  if nv and len(sortiert) else None)
            out[k_][dim] = {"zeilen": [[c, int(z["runs"]), int(z["wins"]), int(z["places"]),
                                        _num(z["wert"], 0), _num(z["ae"], 0), _num(z["pos"], 0), _num(z["epr"], 0)]
                                       for c in kats if c in g.index for z in [g.loc[c]]],
                            "neigung": _num(nv[0], 1) if nv else None, "perzentil": pz,
                            "vergleich": len(sortiert), "runs": int(g["runs"].sum()),
                            "sicher": bool(nv and nv[1] >= ABST_POP_MIN)}
    return out


def abst_pferd(profil: dict, linie, dist_m, going, alter, monat) -> dict | None:
    """Abstammungsprofil einer Linie für einen heutigen Starter: je Skala Perzentil, heutige Kategorie und Passung
    (Abstand des Perzentils zur Lage der heutigen Kategorie auf der Skala: links 0, Mitte 50, rechts 100)."""
    p = profil.get(linie) if _txt(linie) is not None else None
    if not p:
        return None
    heute = {"dist": abst_dist_kat(dist_m), "boden": abst_boden_kat(going), "belag": abst_belag_kat(going),
             "reife": abst_reife_kat(alter, monat)}
    L = profil.get("_lage") or {}
    stufe = {"dist": _num(dist_m), "boden": ABST_BODEN_STUFE.get(str(going or "").upper()),
             "reife": abst_reife_stufe(alter, monat)}
    out = {"runs": p["runs"]}
    for dim, (kats, _) in ABST_SKALEN.items():
        s_ = p.get(dim)
        if not s_:
            continue
        h_ = heute[dim]
        # Lage heute: Perzentil unter allen Läufen (stufenlos), Belag nach Kategorie (Gras 0, PSF 100)
        lage = (_lage_pz(L.get(dim, np.array([])), stufe.get(dim)) if dim != "belag" and h_ is not None
                else 100 * kats.index(h_) / (len(kats) - 1) if h_ in kats else None)
        pz = s_["perzentil"]
        passung = None
        if lage is not None and pz is not None and s_["sicher"]:
            ab = abs(pz - lage) if not ABST_NEUTRAL[0] < pz < ABST_NEUTRAL[1] else ABST_PASST + 1   # ausgeglichen: neutral
            passung = "passt" if ab <= ABST_PASST else "passt nicht" if ab >= ABST_PASST_NICHT else "neutral"
        out[dim] = {**s_, "heute": h_, "lage": lage, "passung": passung}
    return out


def _spalte(df: pd.DataFrame, c: str) -> pd.Series:
    return df[c] if c in df else pd.Series([None] * len(df), index=df.index, dtype=object)


ABST_PASS_ROLLE = {"sire": 2.0, "dam_sire": 1.0}   # Gewicht von Vater und Muttervater in der Gesamt-Passung
ABST_PASS_STUFEN = (15, 40)                         # Pfeile: ab ±15 ▲/▼, ab ±40 ▲▲/▼▼
ABST_PASS_LAUF = ("dist", "boden", "belag")         # frühere Läufe: ohne Reife (ändert sich kaum von Lauf zu Lauf)


def _abst_linien(profil: dict) -> pd.DataFrame:
    """Je Linie und Skala: Perzentil der Neigung, Läufe und ob die Linie zur Vergleichs-Population zählt."""
    if "_tab" not in profil:
        z = {}
        for k_, p in profil.items():
            if str(k_).startswith("_") or not isinstance(p, dict):
                continue
            z[k_] = {f"{d}_{w}": (p.get(d) or {}).get(w) for d in ABST_SKALEN for w in ("perzentil", "runs", "sicher")}
        profil["_tab"] = pd.DataFrame.from_dict(z, orient="index")
    return profil["_tab"]


def abst_passung_werte(profile: dict, zeilen: pd.DataFrame, skalen=tuple(ABST_SKALEN)) -> pd.DataFrame:
    """Abstammungs-Passung je Zeile (Lauf oder heutiger Start) aus den Profilen {"sire": …, "dam_sire": …}
    (abstammung_profil). Je Skala P = (Perzentil der Linie − 50) × (Lage des Rennens − 50) / 25, −100 … +100:
    > 0 = die Linie neigt in die Richtung, in der das Rennen liegt; nahe 0 = Linie ausgeglichen oder Rennen in der
    Mitte. Nur Linien, die zur Vergleichs-Population zählen. Je Linie Ø der Skalen, gewichtet nach Läufen
    (n / (n + ABST_POP_MIN)); gesamt: Vater und Muttervater im Verhältnis ABST_PASS_ROLLE.
    zeilen: sire_key, dam_sire_key, distance_m, going_pmu, age. Spalten: pass, pass_{rolle}, pass_{skala},
    p_{rolle}_{skala}."""
    n = len(zeilen)
    out = pd.DataFrame(index=zeilen.index)
    dist = pd.to_numeric(_spalte(zeilen, "distance_m"), errors="coerce").to_numpy(float)
    g_txt = [str(g).upper() if g is not None and not (isinstance(g, float) and np.isnan(g)) else "" for g in
             (zeilen["going_pmu"] if "going_pmu" in zeilen else [None] * n)]
    alter = pd.to_numeric(_spalte(zeilen, "age"), errors="coerce").to_numpy(float)
    belag = np.array([abst_belag_kat(g) for g in g_txt], dtype=object)
    boden = np.array([abst_boden_kat(g) for g in g_txt], dtype=object)

    def pz(sortiert, w):
        w = np.asarray(w, float)
        if not len(sortiert):
            return np.full(len(w), np.nan)
        v = np.round(100 * (np.searchsorted(sortiert, w, "left") + np.searchsorted(sortiert, w, "right")) / 2 / len(sortiert))
        return np.where(np.isfinite(w), v, np.nan)
    ges_z, ges_n = np.zeros(n), np.zeros(n)
    dim_z = {d: np.zeros(n) for d in skalen}
    dim_n = {d: np.zeros(n) for d in skalen}
    for rolle, gew in ABST_PASS_ROLLE.items():
        prof = (profile or {}).get(rolle) or {}
        L = prof.get("_lage") or {}
        lage = {"dist": pz(L.get("dist", np.array([])), dist),
                "boden": pz(L.get("boden", np.array([])), [ABST_BODEN_STUFE.get(g, np.nan) if b is not None else np.nan
                                                           for g, b in zip(g_txt, boden)]),
                "reife": pz(L.get("reife", np.array([])), np.where(alter >= 2, np.minimum(alter, 4), np.nan)),
                "belag": np.array([0.0 if b == "Gras" else 100.0 if b == "PSF" else np.nan for b in belag])}
        tab = _abst_linien(prof) if prof else pd.DataFrame()
        keys = _spalte(zeilen, rolle + "_key")
        t = tab.reindex(keys.to_numpy()) if len(tab) else pd.DataFrame(index=range(n))
        z_, w_ = np.zeros(n), np.zeros(n)
        for d in skalen:
            if f"{d}_perzentil" in t:
                p_ = pd.to_numeric(t[f"{d}_perzentil"], errors="coerce").to_numpy(float)
                r_ = pd.to_numeric(t[f"{d}_runs"], errors="coerce").fillna(0).to_numpy(float)
                ok = t[f"{d}_sicher"].eq(True).to_numpy() & np.isfinite(p_) & np.isfinite(lage[d])
            else:
                p_, r_, ok = np.full(n, np.nan), np.zeros(n), np.zeros(n, bool)
            P = np.where(ok, (p_ - 50) * (lage[d] - 50) / 25, np.nan)
            w = np.where(ok, r_ / (r_ + ABST_POP_MIN), 0.0)
            out[f"p_{rolle}_{d}"] = P
            z_ += np.nan_to_num(P) * w
            w_ += w
            dim_z[d] += gew * np.nan_to_num(P) * w
            dim_n[d] += gew * w
        with np.errstate(invalid="ignore", divide="ignore"):
            out[f"pass_{rolle}"] = np.where(w_ > 0, z_ / w_, np.nan)
        ges_z += gew * z_
        ges_n += gew * w_
    with np.errstate(invalid="ignore", divide="ignore"):
        out["pass"] = np.where(ges_n > 0, ges_z / ges_n, np.nan)
        for d in skalen:
            out[f"pass_{d}"] = np.where(dim_n[d] > 0, dim_z[d] / dim_n[d], np.nan)
    return out


def abst_passung_dict(z: pd.Series, mit_linien: bool = True) -> dict | None:
    """Eine Zeile aus abst_passung_werte als JSON für Karte und Claude (gerundet, ohne Lücken)."""
    r = lambda v: None if v is None or not np.isfinite(v) else int(round(v))
    if r(z.get("pass")) is None:
        return None
    out = {"gesamt": r(z["pass"]), **{d: r(z.get(f"pass_{d}")) for d in ABST_SKALEN if r(z.get(f"pass_{d}")) is not None}}
    if mit_linien:
        for rolle in ABST_PASS_ROLLE:
            if r(z.get(f"pass_{rolle}")) is not None:
                out[rolle] = {"wert": r(z[f"pass_{rolle}"]),
                              **{d: r(z.get(f"p_{rolle}_{d}")) for d in ABST_SKALEN if r(z.get(f"p_{rolle}_{d}")) is not None}}
    return out


# Musique (PMU): Läufe neueste zuerst, „(25)“ trennt die Jahre; Ziffer = Platz (0 = 10. oder schlechter), Großbuchstabe
# = nicht im Ziel (A arrêté, T tombé, D disqualifié …), Kleinbuchstabe = Disziplin (p Flach, h Hürden, s Steeple, c Cross)
MUSIQUE_TOKEN = re.compile(r"\((\d{2})\)|([0-9]|[A-Z])([a-z])")
MUSIQUE_HINDERNIS = {"h", "s", "c"}


def musique_laeufe(m) -> tuple[list[tuple[int | None, str]], int]:
    """Läufe aus der Musique: [(Platz oder None = nicht im Ziel, Disziplin)], neueste zuerst, und wie viele davon
    im laufenden Jahr (vor der ersten Jahresmarke) liegen."""
    laeufe, jahr, marke = [], 0, False
    for jm, z, disc in MUSIQUE_TOKEN.findall(str(m or "")):
        if jm:
            marke = True
            continue
        platz = (10 if z == "0" else int(z)) if z.isdigit() else None
        laeufe.append((platz, disc))
        jahr += not marke
    return laeufe, jahr


def fehlende_laeufe(m, laeufe_im_jahr: int) -> int:
    """Läufe des laufenden Jahres laut Musique, die in der Historie fehlen (Ausland, Hindernis, Rennen ohne
    PMU-Daten). Untergrenze: Die Musique zeigt höchstens zehn Läufe."""
    return max(0, musique_laeufe(m)[1] - int(laeufe_im_jahr or 0))


# CGD: Bilanz des Pferdes vor einem Lauf auf Kurs (mit Belag), Bodengruppe und Distanzgruppe
CGD_BUCHSTABEN = ("C", "G", "D")


def _cgd_schluessel(course, going, dgrp) -> tuple:
    g = None if going is None or (isinstance(going, float) and np.isnan(going)) or going == BODEN_UNBEKANNT \
        else str(going)
    c = None if course is None or (isinstance(course, float) and np.isnan(course)) else str(course)
    d = None if dgrp is None or (isinstance(dgrp, float) and np.isnan(dgrp)) else str(dgrp)
    kurs = f"{c}|{'PSF' if g is not None and 'PSF' in g.upper() else 'Gras'}" if c is not None and g is not None else None
    return kurs, g, d


def cgd_kennung(stand: list[dict], schluessel: tuple) -> tuple[str, int, int, int]:
    """Kennung aus dem Stand (je Dimension {Schlüssel: 2 gewonnen / 1 platziert / 0 gelaufen}):
    Großbuchstabe = gewonnen, klein = platziert, · = gelaufen ohne Platz, ◦ = erstmals, – = unbekannt.
    Rückgabe (Kennung, Anzahl gewonnen, Anzahl platziert (inkl. gewonnen), Anzahl erstmals)."""
    txt, s_, p_, n_ = "", 0, 0, 0
    for b, st, k in zip(CGD_BUCHSTABEN, stand, schluessel):
        if k is None:
            txt += "–"
            continue
        v = st.get(k)
        if v is None:
            txt, n_ = txt + "◦", n_ + 1
        else:
            txt += b if v == 2 else b.lower() if v == 1 else "·"
            s_, p_ = s_ + (v == 2), p_ + (v >= 1)
    return txt, s_, p_, n_


def cgd_stand(laeufe: pd.DataFrame) -> list[dict]:
    """Stand aus früheren Läufen (mit Ergebnis): je Dimension das beste Ergebnis je Kurs/Boden/Distanzgruppe."""
    stand = [{}, {}, {}]
    for _, z in laeufe.iterrows():
        _cgd_merken(stand, _cgd_schluessel(z.get("course_key"), z.get("going_pmu"), z.get("dist_group")),
                    z.get("won"), z.get("placed"))
    return stand


def _cgd_merken(stand, schluessel, won, placed):
    w, p = _num(won), _num(placed)
    if w is None and p is None:                        # ohne Ergebnis (heute): zählt nicht
        return
    v = 2 if w == 1 else 1 if p == 1 else 0
    for st, k in zip(stand, schluessel):
        if k is not None and st.get(k, -1) < v:
            st[k] = v


def cgd_berechnen(h: pd.DataFrame) -> pd.DataFrame:
    """CGD je Lauf, immer aus den Läufen des Pferdes VOR diesem Renntag (kein Blick in die Zukunft; Läufe ohne
    Ergebnis zählen nicht). Spalten: cgd, cgd_sieg, cgd_platz, cgd_neu – Index wie h."""
    n = len(h)
    code = np.full(n, None, dtype=object)
    zahl = np.full((n, 3), np.nan)
    if n:
        hid = h["horse_id"].astype(str).to_numpy()
        tag = pd.to_datetime(h["date"]).to_numpy()
        sl = [_cgd_schluessel(c, g, d) for c, g, d in zip(_spalte(h, "course_key"), _spalte(h, "going_pmu"),
                                                           _spalte(h, "dist_group"))]
        won, placed = _spalte(h, "won").to_numpy(), _spalte(h, "placed").to_numpy()
        order = np.lexsort((tag, hid))
        i = 0
        while i < n:
            j = i
            while j < n and hid[order[j]] == hid[order[i]]:
                j += 1
            stand = [{}, {}, {}]
            k = i
            while k < j:
                m = k
                while m < j and tag[order[m]] == tag[order[k]]:
                    m += 1
                for r in order[k:m]:
                    c_, s_, p_, n_ = cgd_kennung(stand, sl[r])
                    code[r], zahl[r] = c_, (s_, p_, n_)
                for r in order[k:m]:
                    _cgd_merken(stand, sl[r], won[r], placed[r])
                k = m
            i = j
    return pd.DataFrame({"cgd": code, "cgd_sieg": zahl[:, 0], "cgd_platz": zahl[:, 1], "cgd_neu": zahl[:, 2]},
                        index=h.index)


def kpi_laeufe(vorher: pd.DataFrame, heute, gewicht_heute=None, klasse=None) -> list[list]:
    """ARR/TR der Läufe in den letzten KPI_TAGE Tagen ohne ausgerittene, auf das heutige Gewicht bereinigt
    (für das Vergleichs-Overlay der Race Card), neueste zuerst:
    [Datum, Bahn, Distanz, Bodengruppe, ARR bereinigt, TR heute, TR gedeckelt (0/1), race_id, Val+, €/L+];
    klasse(z) liefert die Klasse des Rennens als [Val+, €/L+] (Index, 100 = Ø aller Rennen)."""
    if not len(vorher) or "date" not in vorher:
        return []
    v = vorher[(vorher["date"] < heute) & (vorher["date"] >= heute - timedelta(days=KPI_TAGE))]
    if "ausgeritten" in v:
        v = v[~v["ausgeritten"].fillna(False).astype(bool)]
    out = []
    for _, z in v.iterrows():
        arr = _adj(z.get("arr"), gewicht_heute)
        tr = _tr_heute(z.get("tr"), gewicht_heute) if pd.notna(z.get("tr")) else None
        if arr is None and tr is None:
            continue
        out.append([z["date"].strftime("%Y-%m-%d"), _txt(z.get("hippodrome")), _num(z.get("distance_m"), 0),
                    _txt(z.get("going_pmu")), arr, tr, int(z.get("tr_gedeckelt") == 1), z["race_id"],
                    *(klasse(z) if klasse else [None, None])])
    return out


def _ae_trend(kurz: dict, lang: dict) -> str | None:
    """'hot' / 'cold', wenn die letzten 30 Tage deutlich vom 365-Tage-Schnitt abweichen."""
    if kurz["runs"] < TREND_MIN_STARTS or kurz["ae"] is None or lang["ae"] is None:
        return None
    if kurz["ae"] >= lang["ae"] + TREND_DIFF:
        return "hot"
    if kurz["ae"] <= lang["ae"] - TREND_DIFF:
        return "cold"
    return None


def _scheuklappen(x) -> str | None:
    t = str(x or "").upper()
    if not t or t in ("NAN", "NONE") or t.startswith("SANS"):
        return None
    return "australische Scheuklappen" if "AUSTRAL" in t else "Scheuklappen"


def box_urteil(mean, n) -> dict | None:
    """Ø relative Platzierung einer Startbox: Abweichung von 0,5 und ob sie auffällig ist
    (|Abweichung| ≥ BOX_MIN_ABW und ≥ BOX_Z Standardfehler, SE = BOX_SD / √n)."""
    if mean is None or not n:
        return None
    dev = float(mean) - 0.5
    z = dev / (BOX_SD / np.sqrt(n))
    return {"mean": _num(mean, 3), "dev": _num(dev, 3), "n": int(n), "z": _num(z, 1),
            "sig": bool(abs(dev) >= BOX_MIN_ABW and abs(z) >= BOX_Z)}


def _wechsel(p, letzter) -> list[dict]:
    """Trainerwechsel, Ausrüstungswechsel und erstmals Wallach gegenüber dem letzten Lauf."""
    if letzter is None:
        return []
    out = []
    if _txt(letzter.get("trainer_key")) and _txt(p.get("trainer_key")) and letzter["trainer_key"] != p["trainer_key"]:
        out.append({"key": "TR", "text": f"Trainerwechsel (vorher {str(letzter.get('trainer') or '').title()})"})
    if _txt(letzter.get("owner_key")) and _txt(p.get("owner_key")) and letzter["owner_key"] != p["owner_key"]:
        out.append({"key": "OW", "text": f"Besitzerwechsel (vorher {str(letzter.get('owner') or '').title()})"})
    heute, vorher = _scheuklappen(p.get("blinkers")), _scheuklappen(letzter.get("blinkers"))
    if heute != vorher:
        if heute and not vorher:
            out.append({"key": "b1", "text": f"erstmals {heute}"})
        elif vorher and not heute:
            out.append({"key": "b0", "text": f"ohne {vorher} (zuletzt mit)"})
        else:
            out.append({"key": "b↔", "text": f"jetzt {heute} (zuletzt {vorher})"})
    sex_h, sex_v = str(p.get("sex") or "").upper()[:1], str(letzter.get("sex") or "").upper()[:1]
    if sex_h == "H" and sex_v == "M":
        out.append({"key": "g1", "text": "erstmals als Wallach"})
    return out


def _lb(z) -> float:
    """Längen hinter dem Sieger (Sieger 0)."""
    return z["lengths_behind"] if pd.notna(z["lengths_behind"]) else (0.0 if z["finish_pos"] == 1 else np.nan)


FORM_KRITERIEN = ("K", "D", "B")   # Reihenfolge der Kennzeichen
FORM_DIST_M = 100                  # D: Distanz höchstens so weit von heute entfernt


def gleich_heute(z, course, dist, gb) -> list[str]:
    """Kennzeichen, in denen ein früherer Lauf dem heutigen Rennen entspricht:
    K gleicher Kurs und gleicher Belag (PSF gegen Gras, PSF = Bodengruppe PSF),
    D Distanz ±FORM_DIST_M m, B gleiche Bodengruppe (GOING_MAP)."""
    out = []
    g = z.get("going_pmu")
    g = None if g == BODEN_UNBEKANNT else g
    if course is not None and z.get("course_key") == course and pd.notna(g) and gb is not None \
            and (g == "PSF") == (gb == "PSF"):
        out.append("K")
    d = _num(z.get("distance_m"))
    if dist is not None and d is not None and abs(d - dist) <= FORM_DIST_M:
        out.append("D")
    if gb is not None and pd.notna(g) and g == gb:
        out.append("B")
    return out


def formzeilen_auswahl(vorher: pd.DataFrame, course, dist, gb) -> list[tuple]:
    """Die letzten LETZTE_LAEUFE Läufe; fehlt darunter ein Lauf auf demselben Kurs (und Belag), über die
    heutige Distanz (±FORM_DIST_M m) oder auf derselben Bodengruppe, kommt der letzte ältere Lauf mit diesem
    Merkmal dazu (je Lauf nur einmal, höchstens drei, neueste zuerst). Liste von (Zeile, None oder Liste der Kennzeichen, für die er dazukam)."""
    if not len(vorher):
        return []
    kopf, rest = vorher.head(LETZTE_LAEUFE), vorher.iloc[LETZTE_LAEUFE:]
    out = [(z, None) for _, z in kopf.iterrows()]
    vorhanden = set().union(*(gleich_heute(z, course, dist, gb) for z, _ in out))
    extra: dict[int, list[str]] = {}                       # Position in rest -> Kennzeichen
    for k in FORM_KRITERIEN:
        if k in vorhanden:
            continue
        for i in range(len(rest)):
            if k in gleich_heute(rest.iloc[i], course, dist, gb):
                extra.setdefault(i, []).append(k)
                break
    out += [(rest.iloc[i], extra[i]) for i in sorted(extra)]  # vorher ist neueste zuerst sortiert
    return out


def _feld_nachladen(rid, h: pd.DataFrame, h_rennen: dict, h_pferde: dict) -> None:
    """Feld eines älteren Rennens samt späterer Starts seiner Gegner nachtragen (für zusätzliche Formzeilen)."""
    feld = h[h["race_id"] == rid]
    h_rennen[rid] = feld
    for hid in set(feld["horse_id"]) - set(h_pferde):
        h_pferde[hid] = h[h["horse_id"] == hid].sort_values("date")


def _gegner(z, h_rennen: dict, h_pferde: dict, heute: pd.Timestamp) -> list[dict]:
    """Alle Gegner aus einem früheren Rennen in der Reihenfolge des Einlaufs, mit ihrem nächsten Start
    (None, wenn sie seitdem nicht wieder gelaufen sind) und ob der besser oder schlechter als ihre Quote war."""
    feld = h_rennen.get(z["race_id"])
    if feld is None:
        return []
    eigen_lb = _lb(z)
    out = []
    for _, g in feld.sort_values(["finish_pos", "saddle_no"], na_position="last").iterrows():
        if g["horse_id"] == z["horse_id"]:
            continue
        lb = _lb(g)
        spaeter = h_pferde.get(g["horse_id"])
        if spaeter is not None:
            spaeter = spaeter[(spaeter["date"] > z["date"]) & (spaeter["date"] < heute)]
        nxt = None
        if spaeter is not None and len(spaeter):
            n = spaeter.iloc[0]
            urteil = None
            if pd.notna(n["finish_pos"]) and pd.notna(n["odds_rank"]):
                urteil = ("besser" if n["finish_pos"] < n["odds_rank"]
                          else "schlechter" if n["finish_pos"] > n["odds_rank"] else "wie erwartet")
            nxt = {"date": n["date"].strftime("%Y-%m-%d"), "course": _txt(n["hippodrome"]),
                   "dist": _num(n["distance_m"], 0), "pos": _num(n["finish_pos"], 0),
                   "ran": _num(n["n_runners"], 0), "odds_rank": _num(n["odds_rank"], 0),
                   "odds": _num(n["odds_final"], 1), "verdict": urteil,
                   "cls_epr_kl": _num(n.get("cls_epr_kl"), 3), "cls_val": _num(n.get("cls_val"), 1)}
        out.append({
            "horse": _txt(g["horse"]), "pos": _num(g["finish_pos"], 0), "odds": _num(g["odds_final"], 1),
            "weight": _num(g["weight_kg"], 1),
            "diff_l": _num(lb - eigen_lb, 2) if pd.notna(lb) and pd.notna(eigen_lb) else None,
            "next": nxt, "more": int(len(spaeter) - 1) if nxt else 0,
        })
    return out


GEGNER_ZEIGEN = 2               # je Formzeile gezeigt: so viele wieder gelaufene Gegner direkt davor und dahinter


def gegner_auswahl(liste: list[dict] | None, pos) -> list[dict] | None:
    """Für die Anzeige: die GEGNER_ZEIGEN Gegner direkt vor und hinter dem Pferd, die seitdem wieder gelaufen sind
    (die Bilanz rivals_stat zählt weiter über das ganze Feld)."""
    if liste is None:
        return None
    wieder = [g for g in liste if g.get("next")]
    if pos is None or (isinstance(pos, float) and np.isnan(pos)):
        return wieder[:2 * GEGNER_ZEIGEN]
    vor = [g for g in wieder if g.get("pos") is not None and g["pos"] < pos][-GEGNER_ZEIGEN:]
    nach = [g for g in wieder if g.get("pos") is None or g["pos"] >= pos][:GEGNER_ZEIGEN]
    return vor + nach


def _gegner_bilanz(liste: list[dict] | None) -> dict | None:
    """Wie liefen die Gegner im nächsten Start: besser / schlechter / wie erwartet gemessen am Quotenrang."""
    if liste is None:
        return None
    v = [g["next"]["verdict"] for g in liste if g["next"]]
    return {"better": v.count("besser"), "worse": v.count("schlechter"), "same": v.count("wie erwartet"),
            "ran": len(v), "n": len(liste)}


def _duelle(eigen: pd.DataFrame, rennen: dict, heute_gew: dict, hid) -> list[dict]:
    """Frühere Rennen, in denen das Pferd auf heutige Gegner traf: Platz und Gewicht beider damals,
    Abstand in Längen und wie sich der Gewichtsunterschied bis heute verschoben hat."""
    out = []
    w_ich = heute_gew.get(hid, {}).get("weight")
    for _, z in eigen.iterrows():
        feld = rennen.get(z["race_id"])
        if feld is None:
            continue
        for _, g in feld.iterrows():
            if g["horse_id"] == hid:
                continue
            lb_ich, lb_g = _lb(z), _lb(g)
            w_g = heute_gew.get(g["horse_id"], {})
            dann = z["weight_kg"] - g["weight_kg"] if pd.notna(z["weight_kg"]) and pd.notna(g["weight_kg"]) else np.nan
            jetzt = (w_ich - w_g["weight"]) if w_ich is not None and w_g.get("weight") is not None else np.nan
            out.append({
                "rival": _txt(g["horse"]), "rival_no": w_g.get("no"), "race_id": z["race_id"],
                "date": z["date"].strftime("%Y-%m-%d"), "course": _txt(z["hippodrome"]),
                "dist": _num(z["distance_m"], 0), "going": _txt(z["going"]), "type": _txt(z["racetype"]),
                "ran": _num(z["n_runners"], 0),
                "pos": _num(z["finish_pos"], 0), "rival_pos": _num(g["finish_pos"], 0),
                "weight": _num(z["weight_kg"], 1), "rival_weight": _num(g["weight_kg"], 1),
                "diff_l": _num(lb_g - lb_ich, 2) if pd.notna(lb_g) and pd.notna(lb_ich) else None,
                "w_then": _num(dann, 1), "w_today": _num(jetzt, 1),
                "shift": _num(jetzt - dann, 1) if pd.notna(jetzt) and pd.notna(dann) else None,
                # heute erwartet: Abstand damals − Verschiebung des Gewichtsunterschieds (1 kg = 1 Länge)
                "exp_l": (_num((lb_g - lb_ich) - ((jetzt - dann) if pd.notna(jetzt) and pd.notna(dann) else 0), 1)
                          if pd.notna(lb_g) and pd.notna(lb_ich) else None),
            })
    return out


def _karriere(v: pd.DataFrame, heute: pd.Timestamp) -> dict:
    """Läufe-Siege-Plätze und Gewinn je Lauf aus der Datenbank: gesamt und letzte KLASSE_TAGE."""
    def bilanz(g):
        n = int(len(g))
        earn = float(g["prize_won"].sum()) if n and "prize_won" in g else 0.0
        return {"runs": n, "wins": int(g["won"].sum()) if n else 0, "places": int(g["placed"].sum()) if n else 0,
                "earn": _num(earn, 0), "epr": _num(earn / n, 0) if n else None}
    if not len(v):
        return {"all": bilanz(v), "d365": bilanz(v)}
    return {"all": bilanz(v), "d365": bilanz(v[v["date"] >= heute - timedelta(days=KLASSE_TAGE)])}


def scheuklappen_gruppe(x) -> str | None:
    """'SANS_OEILLERES' -> 'ohne', 'OEILLERES_CLASSIQUE' -> 'klassisch', 'OEILLERES_AUSTRALIENNES' -> 'australisch'."""
    t = str(x or "").upper()
    if not t or t in ("NAN", "NONE"):
        return None
    return "ohne" if t.startswith("SANS") else ("australisch" if "AUSTRAL" in t else "klassisch")


def handicap_marke(v: pd.DataFrame, rating_heute=None) -> dict | None:
    """Letzte Siegmarke im Handicap (Valeur beim letzten Handicap-Sieg); ohne Sieg die letzte Platzmarke (1.–3.)."""
    if not len(v) or "valeur" not in v:
        return None
    hc = v[(v["racetype"] == "Handicap") & v["valeur"].notna()]
    for art, maske in (("sieg", hc["won"] == 1), ("platz", hc["placed"] == 1)):
        t = hc[maske]
        if len(t):
            z = t.iloc[0]                                   # v ist nach Datum absteigend sortiert
            r = _num(rating_heute, 1)
            return {"kind": art, "val": _num(z["valeur"], 1), "pos": _num(z["finish_pos"], 0),
                    "date": z["date"].strftime("%Y-%m-%d"), "course": _txt(z["hippodrome"]),
                    "diff": _num(r - z["valeur"], 1) if r is not None else None}
    return None


def _duell_bilanz(duelle: list[dict]) -> dict | None:
    """Je heutigem Gegner das letzte Duell: Abstand damals ± Verschiebung des Gewichtsunterschieds (1 kg = 1 Länge)
    -> heute erwarteter Abstand (+ = vor dem Gegner). Zusammenfassung: vorne / hinten erwartet."""
    if not duelle:
        return None
    letzte = {}
    for d in sorted(duelle, key=lambda d: d["date"], reverse=True):
        letzte.setdefault(d["rival"], d)
    je = []
    for r, d in letzte.items():
        erw = (d["diff_l"] - (d["shift"] or 0)) if d["diff_l"] is not None else None
        je.append({"rival": r, "rival_no": d["rival_no"], "date": d["date"], "diff_l": d["diff_l"],
                   "shift": d["shift"], "exp_l": _num(erw, 1),
                   "n": sum(1 for x in duelle if x["rival"] == r)})
    je.sort(key=lambda e: -(e["exp_l"] if e["exp_l"] is not None else -99))
    vorne = sum(1 for e in je if e["exp_l"] is not None and e["exp_l"] > 0)
    hinten = sum(1 for e in je if e["exp_l"] is not None and e["exp_l"] < 0)
    return {"rivals": je, "ahead": vorne, "behind": hinten, "n": len(je)}


def _boden_nah(a, b) -> bool:
    """Boden innerhalb einer Stufe (Very fast – Fast – Slow – Very slow); PSF nur mit PSF."""
    a, b = going_klasse(a), going_klasse(b)
    if BODEN_UNBEKANNT in (a, b):
        return False                                     # ohne Bodenangabe kein Beleg für ähnlichen Boden
    if "PSF" in (a, b):
        return a == b
    return abs(GOING_STUFE.get(a, 1) - GOING_STUFE.get(b, 1)) <= 1


def _kg_je_laenge(going, distanz) -> float:
    return rtr_arr._kpl(going_klasse(going), rtr_arr.distance_group(_num(distanz)), vorgabe_fast=True)


def indirekte_basis(h: pd.DataFrame, heute: pd.Timestamp) -> pd.DataFrame:
    """Läufe der letzten INDIREKT_TAGE in der vorderen Feldhälfte (rel. Platzierung > INDIREKT_REL_MIN) mit
    Längen hinter dem Sieger und Gewicht – die Grundlage der indirekten Duelle."""
    if not len(h):
        return pd.DataFrame()
    g = h[(h["date"] >= heute - timedelta(days=INDIREKT_TAGE)) & (h["rel_place"] > INDIREKT_REL_MIN)].copy()
    g["lb"] = g["lengths_behind"].where(g["finish_pos"] != 1, 0.0)
    g = g.dropna(subset=["lb", "weight_kg"])
    g["kpl"] = [_kg_je_laenge(a, b) for a, b in zip(g["going_pmu"], g["distance_m"])]
    return g[["race_id", "date", "horse_id", "horse", "lb", "weight_kg", "going_pmu", "distance_m", "kpl"]]


def _indirekte_duelle(basis: pd.DataFrame, heute_gew: dict, going_heute, distanz_heute, heute=None) -> dict:
    """Je heutigem Starter: Vergleich mit heutigen Gegnern über gemeinsame frühere Gegner.
    Leistung gegen den gemeinsamen Gegner in kg = Längen vor ihm × kg je Länge (Boden × Distanz) + Mehrgewicht;
    Pferd − Gegner über denselben gemeinsamen Gegner, nur Rennpaare mit ±INDIREKT_DIST_M und Boden innerhalb einer
    Stufe; heute erwartet = Ø dieser Differenzen − heutiges Mehrgewicht (kg), in Längen mit kg je Länge von heute."""
    if basis is None or not len(basis) or len(heute_gew) < 2:
        return {}
    ids = set(heute_gew)
    eigen = basis[basis["horse_id"].isin(ids)]
    if not len(eigen):
        return {}
    # Paare (heutiges Pferd, gemeinsamer Gegner) im selben Rennen
    p = eigen.merge(basis, on="race_id", suffixes=("", "_c"))
    p = p[(p["horse_id_c"] != p["horse_id"]) & ~p["horse_id_c"].isin(ids)]
    if not len(p):
        return {}
    # Leistung gegenüber dem gemeinsamen Gegner (kg, + = besser)
    p["perf"] = (p["lb_c"] - p["lb"]) * p["kpl"] + (p["weight_kg"] - p["weight_kg_c"])
    a = p[["horse_id", "horse_id_c", "race_id", "date", "perf", "going_pmu", "distance_m"]]
    v = a.merge(a, on="horse_id_c", suffixes=("", "_r"))
    v = v[(v["horse_id"] != v["horse_id_r"]) & (v["race_id"] != v["race_id_r"])]
    if not len(v):
        return {}
    boden = pd.Series([_boden_nah(x, y) for x, y in zip(v["going_pmu"], v["going_pmu_r"])], index=v.index)
    ok = ((v["distance_m"] - v["distance_m_r"]).abs() <= INDIREKT_DIST_M) & boden
    v = v[ok]
    if not len(v):
        return {}
    heute = pd.Timestamp(heute) if heute is not None else basis["date"].max()
    v = v.assign(diff=v["perf"] - v["perf_r"],               # Pferd besser als heutiger Gegner (kg)
                 tage=((heute - v["date"]).dt.days + (heute - v["date_r"]).dt.days) / 2)   # Alter beider Rennen
    kpl_heute = _kg_je_laenge(going_heute, distanz_heute)
    namen = basis.drop_duplicates("horse_id").set_index("horse_id")["horse"]
    out = {}
    for (hid, rid), g in v.groupby(["horse_id", "horse_id_r"]):
        w_i, w_r = heute_gew.get(hid, {}).get("weight"), heute_gew.get(rid, {}).get("weight")
        damals = float(g["diff"].mean())
        mehr = (w_i - w_r) if w_i is not None and w_r is not None else 0.0
        heute_kg = damals - mehr
        out.setdefault(hid, []).append({
            "rival": _txt(namen.get(rid)), "rival_no": heute_gew.get(rid, {}).get("no"),
            "n": int(len(g)), "common": sorted({_txt(namen.get(c)) for c in g["horse_id_c"]} - {None}),
            "then_kg": _num(damals, 1), "w_today": _num(mehr, 1),
            "exp_kg": _num(heute_kg, 1), "exp_l": _num(heute_kg / kpl_heute, 1) if kpl_heute else None,
            "days": _num(float(g["tage"].mean()), 0),
            # je Vergleich: eigenes Rennen, gemeinsamer Gegner, Differenz (kg), Datum und Rennen des heutigen Gegners
            # (für die Knöpfe in den Formzeilen der Karte)
            "via": [[z_["race_id"], _txt(namen.get(z_["horse_id_c"])), _num(z_["diff"], 1), z_["date_r"].strftime("%Y-%m-%d"),
                     z_["race_id_r"]] for _, z_ in g.iterrows()]})
    for hid, liste in out.items():
        liste.sort(key=lambda e: -(e["exp_kg"] or 0))
        out[hid] = {"rivals": liste, "n": len(liste),
                    "ahead": sum(1 for e in liste if (e["exp_kg"] or 0) > 0),
                    "behind": sum(1 for e in liste if (e["exp_kg"] or 0) < 0),
                    "kpl": _num(kpl_heute, 2)}
    return out


def duell_rangfolge(starters: list[dict], heute) -> list[list]:
    """Rangfolge aus den Duellen des heutigen Feldes (Massey, kleinste Quadrate): je Pferd ein Wert r, sodass
    r(A) − r(B) möglichst gut alle heute erwarteten Abstände A vor B trifft (exp_l in Längen, auf ±DUELL_RANG_MAX_L
    begrenzt). Gewicht je Beobachtung: direkt DUELL_RANG_DIREKT, indirekt DUELL_RANG_INDIREKT, mal
    0,5^(Alter / DUELL_RANG_HALBWERT). Jedes Paar nur einmal (die Duelle stehen bei beiden Pferden).
    Felder ohne Verbindung untereinander werden getrennt gerechnet (Gruppen). Setzt x["duel_rank"] und gibt die
    Rangfolge je Gruppe zurück (Startnummern, beste zuerst)."""
    heute = pd.Timestamp(heute)
    beob = []                                            # (i, j, Abstand i vor j, Gewicht, direkt?)
    for x in starters:
        i = x.get("no")
        if x.get("nr") or i is None:
            continue
        for d in x.get("duels") or []:
            j = d.get("rival_no")
            if j is None or j <= i or d.get("exp_l") is None:
                continue
            alter = (heute - pd.Timestamp(d["date"])).days
            beob.append((i, j, d["exp_l"], DUELL_RANG_DIREKT * 0.5 ** (alter / DUELL_RANG_HALBWERT), True))
        for d in ((x.get("indirect") or {}).get("rivals") or []):
            j = d.get("rival_no")
            if j is None or j <= i or d.get("exp_l") is None:
                continue
            alter = d.get("days") or 0
            beob.append((i, j, d["exp_l"], DUELL_RANG_INDIREKT * 0.5 ** (alter / DUELL_RANG_HALBWERT), False))
    for x in starters:
        x["duel_rank"] = None
    if not beob:
        return []
    eltern = {}                                          # Gruppen: verbundene Pferde (Union-Find)
    def wurzel(a):
        while eltern.setdefault(a, a) != a:
            a = eltern[a]
        return a
    for i, j, *_ in beob:
        eltern[wurzel(i)] = wurzel(j)
    gruppen = {}
    for k in list(eltern):
        gruppen.setdefault(wurzel(k), []).append(k)
    werte, info = {}, {}
    for mitglieder in gruppen.values():
        pos = {k: n for n, k in enumerate(sorted(mitglieder))}
        L, b = np.zeros((len(pos), len(pos))), np.zeros(len(pos))
        for i, j, m, w, _ in beob:
            if i not in pos:
                continue
            a_, c_ = pos[i], pos[j]
            m = float(np.clip(m, -DUELL_RANG_MAX_L, DUELL_RANG_MAX_L))
            L[a_, a_] += w; L[c_, c_] += w; L[a_, c_] -= w; L[c_, a_] -= w
            b[a_] += w * m; b[c_] -= w * m
        r = np.linalg.lstsq(L, b, rcond=None)[0]           # Lösung mit Summe 0 innerhalb der Gruppe
        for k, n in pos.items():
            werte[k] = float(r[n])
    for i, j, m, w, direkt in beob:
        for k in (i, j):
            e = info.setdefault(k, {"n_direct": 0, "n_indirect": 0, "weight": 0.0})
            e["n_direct" if direkt else "n_indirect"] += 1
            e["weight"] += w
    reihen = sorted((sorted(g, key=lambda k: -werte[k]) for g in gruppen.values()),
                    key=lambda g: (-len(g), -werte[g[0]]))
    for nr_, reihe in enumerate(reihen, 1):
        for rang, k in enumerate(reihe, 1):
            for x in starters:
                if x.get("no") == k and not x.get("nr"):
                    x["duel_rank"] = {"rank": rang, "of": len(reihe), "score_l": _num(werte[k], 1),
                                      "group": nr_, "groups": len(reihen), **info[k],
                                      "weight": _num(info[k]["weight"], 2)}
    return reihen


def _trainer_tabelle(v: pd.DataFrame, heute_wert) -> list[dict]:
    """Pferd nach Trainer mit dem Zeitraum, in dem das Pferd dort war (erster bis letzter Lauf), neuester zuerst."""
    if not len(v) or "trainer_key" not in v:
        return []
    zeilen = []
    for k, t in v.dropna(subset=["trainer_key"]).groupby("trainer_key"):
        zeilen.append({"label": str(t["trainer"].iloc[0] if "trainer" in t and pd.notna(t["trainer"].iloc[0]) else k).title(),
                       "key": k, "today": bool(k == heute_wert), **_rec(t),
                       "from": t["date"].min().strftime("%Y-%m-%d"), "to": t["date"].max().strftime("%Y-%m-%d")})
    return sorted(zeilen, key=lambda z: z["to"], reverse=True)


def _tabelle(g: pd.DataFrame, spalte: str, heute_wert, anzeige) -> list[dict]:
    """Bilanz je Ausprägung einer Spalte (z. B. alle Böden eines Pferdes), heutige markiert."""
    if g.empty or spalte not in g:
        return []
    zeilen = []
    if spalte == "going_pmu":
        g = g[g[spalte] != BODEN_UNBEKANNT]
    for k, t in g.dropna(subset=[spalte]).groupby(spalte):
        zeilen.append({"label": anzeige(k), "key": k, "today": bool(k == heute_wert), **_rec(t)})
    return sorted(zeilen, key=lambda x: (not x["today"], -x["runs"]))


def _rang(werte: list, wert) -> int | None:
    """Rang (1 = bester, höher ist besser) unter den übrigen Werten."""
    if wert is None:
        return None
    return 1 + sum(1 for w in werte if w is not None and w > wert)


def _prognose_rennen(pg: dict | None) -> tuple[dict | None, dict]:
    """PMU-Prognose eines Rennens für die Race Card: (Rennteil, {Startnummer: Starterteil}).
    Konsens der Tippgeber: Punkte je Liste = Listenlänge − Position + 1 (Borda), Rangfolge nach Punkten."""
    if not pg:
        return None, {}
    je = {}
    for z in pg.get("selection") or []:
        je.setdefault(z["no"], {})["sel"] = {"rank": z.get("rank"), "cote": z.get("cote"), "cote_dec": z.get("cote_dec")}
    tipps = pg.get("tips") or []
    punkte: dict[int, float] = {}
    for t in tipps:
        L = len(t["nos"])
        for pos, no in enumerate(t["nos"], 1):
            punkte[no] = punkte.get(no, 0) + (L - pos + 1)
            e = je.setdefault(no, {}).setdefault("tips", {"n": 0, "top3": 0, "pos": []})
            e["n"] += 1
            e["top3"] += pos <= 3
            e["pos"].append(pos)
    for no, e in je.items():
        if "tips" in e:
            e["tips"] = {"n": e["tips"]["n"], "of": len(tipps), "top3": e["tips"]["top3"],
                         "avg": _num(float(np.mean(e["tips"]["pos"])), 1)}
    for no, txt in (pg.get("cribles") or {}).items():
        je.setdefault(int(no), {})["crible"] = txt
    konsens = sorted(punkte, key=lambda n: -punkte[n])
    for no in konsens:                                    # Platz im Konsens, gleiche Punkte = gleicher Platz
        je.setdefault(no, {})["konsens"] = {"pos": 1 + sum(1 for m in punkte if punkte[m] > punkte[no]),
                                            "of": len(konsens), "pts": _num(punkte[no], 0)}
    rennen = {"text": pg.get("text"), "selection": pg.get("selection") or [],
              "tips": [{"source": t["source"], "nos": t["nos"]} for t in tipps],
              "consensus": konsens[:6], "cribles_ohne": pg.get("cribles_ohne") or []}
    return rennen, je


def heute_zeilen(rh: pd.DataFrame, ru: pd.DataFrame, heute: pd.Timestamp) -> pd.DataFrame:
    """Heutige Starter (ohne Nichtstarter) mit den Spalten der Historie, ohne Ergebnis – für das Power-Modell."""
    st = ru["status"].astype("string").str.upper().fillna("") if "status" in ru else pd.Series("", index=ru.index)
    z = gewicht_getragen(ru[st != "NON_PARTANT"])
    spalten = [c for c in ["race_id", "distance_m", "going", "going_value", "hippodrome", "categorie", "conditions_age",
                           "konfig", "prize_eur"] if c in rh]
    z = z.merge(rh[spalten], on="race_id", how="inner")
    z["date"] = heute
    for c in ["distance_m", "weight_kg", "age", "draw", "saddle_no"]:
        z[c] = pd.to_numeric(z[c], errors="coerce") if c in z else np.nan
    z["going_value"] = to_float(z["going_value"]) if "going_value" in z else np.nan
    z["valeur"] = pd.to_numeric(z["rating"], errors="coerce") if "rating" in z else np.nan
    z["going_pmu"] = [going_klasse(g) for g in z["going"]] if "going" in z else BODEN_ANNAHME
    z["dist_group"] = z["distance_m"].map(rtr_arr.distance_group)
    z["racetype"] = z["categorie"].map(kategorie) if "categorie" in z else None
    z["course_key"] = norm_name(z["hippodrome"]) if "hippodrome" in z else None
    z["n_runners"] = z.groupby("race_id")["saddle_no"].transform("count")
    z["feld_klasse"] = z["n_runners"].map(feld_klasse)          # wie in vorbereiten, sonst fehlen die Merkmale nur heute
    return bahn_layout_spalten(z)


def baue_daten(hist: pd.DataFrame, races_heute: pd.DataFrame, runners_heute: pd.DataFrame,
               tag: date, silks: dict | None = None, prognosen: dict | None = None, power: dict | None = None) -> dict:
    """prognosen: {(Reunion, Rennen): pmu.prognose(...)} – PMU-Prognosen (cote probable, Kommentar, Tipps).
    power: gespeichertes Power-Modell (power_modell.laden) – dann je Starter „power“ aus dem Modell."""
    heute = pd.Timestamp(tag)
    silks = silks or {}
    prognosen = prognosen or {}
    h = hist[hist["date"] < heute].copy() if not hist.empty else hist
    if len(h) and "early_pct" in h:                     # Rennverlauf je früherem Rennen (Norm aus der ganzen Historie)
        h = rennverlauf(h, h)
    if h.empty:
        h = pd.DataFrame(columns=["date", "horse_id", "trainer_key", "jockey_key", "sire_key", "dam_sire_key",
                                  "cross_key", "course_key", "going_pmu", "dist_bucket", "dist_group", "racetype", "age_grp",
                                  "won", "placed", "odds_final", "distance_m", "finish_pos", "race_id",
                                  "lengths_behind", "odds_rank", "prize_won", "epr_prev", "weight_kg", "owner_key",
                                  "breeder_key", "konfig", "draw", "rel_place", "valeur", "horse"])

    # A/E-Tabellen: Trainer und Jockey je Zeitfenster, Abstammung über die ganze Historie
    ae = {}
    # Matrix-Overlay (A/E · Siege/Starts): Ø Platzanteil (Starter − Platz) / (Starter − 1), nicht im Ziel = 0,
    # je Person und Fenster sowie für die Vorperiode (gleich langes Fenster davor)
    rp0 = (h["rel_place"].fillna(0).where(h["n_runners"] > 1) if len(h) and "rel_place" in h and "n_runners" in h
           else pd.Series(dtype=float, index=h.index))
    ae_pos, ae_vor, pos_pop = {}, {}, {}
    for tage in AE_FENSTER:
        jetzt = h["date"] >= heute - timedelta(days=tage)
        vor = (h["date"] >= heute - timedelta(days=2 * tage)) & ~jetzt
        pos_pop[tage] = (float(rp0[jetzt].mean()) if jetzt.any() else None, float(rp0[vor].mean()) if vor.any() else None)
        for rolle in ("trainer", "jockey", "owner", "breeder"):
            k_ = rolle + "_key"
            ae[(rolle, tage)] = gruppen(h[jetzt], [k_])
            ae_vor[(rolle, tage)] = gruppen(h[vor], [k_])
            ae_pos[(rolle, tage)] = (rp0[jetzt].groupby(h.loc[jetzt, k_]).mean() if k_ in h and jetzt.any() else pd.Series(dtype=float),
                                     rp0[vor].groupby(h.loc[vor, k_]).mean() if k_ in h and vor.any() else pd.Series(dtype=float))
    ae_abst = {rolle: gruppen(h, [rolle + "_key"]) for rolle in ("sire", "dam_sire", "cross")}
    # Abstammung: verschiedene Pferde je Linie und – nur 3-jährige Nachkommen – Ø ihrer höchsten Valeur als 3-Jährige
    # (max je Pferd im Alter von 3 Jahren, dann Ø über die Pferde)
    abst_extra = {}
    for rolle in ("sire", "dam_sire", "cross"):
        k_ = rolle + "_key"
        if len(h) and k_ in h:
            mit = h.dropna(subset=[k_])
            pferde = mit.groupby(k_)["horse_id"].nunique()
            je3 = mit[mit["age"] == 3].groupby([k_, "horse_id"])["valeur"].max().dropna()
            g3 = je3.groupby(level=0)
            pos_ = rp0.loc[mit.index].groupby(mit[k_]).mean()               # Ø Platzanteil der Nachkommen
            abst_extra[rolle] = pd.DataFrame({"horses": pferde, "horses3": g3.size(), "max_val3": g3.mean(), "pos": pos_})
        else:
            abst_extra[rolle] = pd.DataFrame(columns=["horses", "horses3", "max_val3", "pos"])
    pos_alle = float(rp0.mean()) if len(rp0) and rp0.notna().any() else None   # Basis Pos+ der Abstammung

    # Population: Ø €/Lauf über alle Personen bzw. Linien (je Gruppe und Zeitfenster, ab POP_MIN_LAEUFE Läufen)
    # und Ø max Val 3j über alle Linien (ab POP_MIN_PFERDE 3-jährigen Nachkommen) – Basis der Indizes €/L+ und Val+
    def pop_epr(gr: dict) -> float | None:
        w = [r["epr"] for r in gr.values() if r["runs"] >= POP_MIN_LAEUFE and r["epr"] is not None]
        return float(np.mean(w)) if w else None
    pop = {f"{rolle}_d{t}": pop_epr(ae[(rolle, t)]) for rolle in ("trainer", "jockey", "owner", "breeder")
           for t in AE_FENSTER}
    for rolle in ("sire", "dam_sire", "cross"):
        pop[f"{rolle}_all"] = pop_epr(ae_abst[rolle])
        e = abst_extra[rolle]
        w = e.loc[e["horses3"].fillna(0) >= POP_MIN_PFERDE, "max_val3"].dropna() if len(e) else pd.Series(dtype=float)
        pop[f"{rolle}_val3"] = float(w.mean()) if len(w) else None

    def index(wert, basis):
        """100 = Durchschnitt der Population, > 100 überdurchschnittlich."""
        return _num(100 * wert / basis, 0) if wert is not None and basis else None
    # Vergleichs-Overlay: Klasse je Lauf (Val+, €/L+)
    def kpi_klasse(z):
        return [index(_num(z.get("cls_val"), 1), val_rennen), index(_num(z.get("cls_epr_kl"), 3), epr_rennen)]
    # Startbox: Ø relative Platzierung je Konfiguration × Box
    box = (h.dropna(subset=["konfig", "draw", "rel_place"]).groupby(["konfig", "draw"])["rel_place"]
           .agg(["mean", "count"]) if len(h) and "konfig" in h else pd.DataFrame(columns=["mean", "count"]))
    # Vergleich für Gewinn je Lauf: Ø aller Läufe im selben Zeitfenster (Trainer/Jockey) bzw. der ganzen Historie
    pw = pd.to_numeric(h["prize_won"], errors="coerce") if "prize_won" in h else pd.Series(dtype=float)
    epr_ref = {f"d{t}": _num(pw[h["date"] >= heute - timedelta(days=t)].mean(), 0) for t in AE_FENSTER}
    epr_ref["all"] = _num(pw.mean(), 0)
    # Klasse: Verteilung über alle früheren Rennen (Ø Valeur, Ø Gewinn je Lauf der Teilnehmer)
    rennen_kl = h.drop_duplicates("race_id") if len(h) else h
    kl_vert = {c: np.sort(pd.to_numeric(rennen_kl[c], errors="coerce").dropna().to_numpy())
               if c in rennen_kl else np.array([]) for c in ("cls_val", "cls_epr_kl")}
    # Basis €/L+: Ø der Rennstärke cls_epr_kl über alle früheren Rennen
    epr_rennen = float(kl_vert["cls_epr_kl"].mean()) if len(kl_vert["cls_epr_kl"]) else None
    # Klasse heute: Ø log-Preisgeld der Verbindungen aus Läufen ihrer Pferde im ersten Jahr (KLASSE_TAGE davor)
    h_kl = h[h["date"] >= heute - timedelta(days=KLASSE_TAGE)]
    if "kl_jung" in h_kl and len(h_kl):
        h_kl = h_kl[h_kl["kl_jung"].astype(bool)]
    verb_epr = {rolle: h_kl.groupby(rolle + "_key")["lp"].agg(["count", "mean"])
                if rolle + "_key" in h_kl and "lp" in h_kl and len(h_kl)
                else pd.DataFrame(columns=["count", "mean"]) for rolle in KLASSE_VERBINDUNG}
    beginn = historie_beginn(h) if len(h) else heute
    val_rennen = float(kl_vert["cls_val"].mean()) if len(kl_vert["cls_val"]) else None
    pop["rennen_epr"], pop["rennen_val"] = epr_rennen, val_rennen

    ind_basis = indirekte_basis(h, heute)                     # Grundlage der indirekten Duelle
    kal = pace_kalibrierung(h)
    bias = bahn_bias(h)

    # Vorlieben: Jockey/Trainer die letzten zwei Jahre, Vater und Muttervater die gesamte Historie
    h_jt = h[h["date"] >= heute - timedelta(days=VORLIEBEN_JT_TAGE)]
    # Vater/Muttervater nach Distanz ohne 2-Jährige: die laufen fast nur kurze Strecken und würden die Distanz-Vorliebe
    # zur Kurzstrecke verzerren (Maßstab der Abweichung ebenfalls ohne 2-Jährige)
    h_ohne2 = h[h["age"] != 2] if "age" in h else h
    pref = {
        "trainer_jockey": gruppen(h_jt, ["trainer_key", "jockey_key"]),
        "trainer_course": gruppen(h_jt, ["trainer_key", "course_key"]),
        "trainer_type": gruppen(h_jt, ["trainer_key", "racetype"]),
        "trainer_age": gruppen(h_jt, ["trainer_key", "age_grp"]),
        "sire_age": gruppen(h, ["sire_key", "age_grp"]),
        "dam_sire_age": gruppen(h, ["dam_sire_key", "age_grp"]),
        "jockey_course": gruppen(h_jt, ["jockey_key", "course_key"]),
        "jockey_layout": gruppen(h_jt, ["jockey_key", "bahn_layout"]) if "bahn_layout" in h_jt else {},
        "jockey_richtung": gruppen(h_jt, ["jockey_key", "bahn_richtung"]) if "bahn_richtung" in h_jt else {},
        "jockey_feld": gruppen(h_jt, ["jockey_key", "feld_klasse"]) if "feld_klasse" in h_jt else {},
        "sire_dist": gruppen(h_ohne2, ["sire_key", "dist_group"]),
        "sire_going": gruppen(h, ["sire_key", "going_pmu"]),
        "dam_sire_dist": gruppen(h_ohne2, ["dam_sire_key", "dist_group"]),
        "dam_sire_going": gruppen(h, ["dam_sire_key", "going_pmu"]),
        # Gesamtbilanz je Person/Linie im selben Zeitraum: Maßstab für auffällige Vorlieben (ae_abweichung)
        "trainer": gruppen(h_jt, ["trainer_key"]),
        "jockey": gruppen(h_jt, ["jockey_key"]),
        "sire": gruppen(h, ["sire_key"]),
        "dam_sire": gruppen(h, ["dam_sire_key"]),
        "sire_ohne2": gruppen(h_ohne2, ["sire_key"]),
        "dam_sire_ohne2": gruppen(h_ohne2, ["dam_sire_key"]),
        "jockey_horse": gruppen(h, ["jockey_key", "horse_id"]),   # nur fürs Vorlieben-Overlay (ganze Historie)
    }
    # Vorlieben-Overlay: je Tabelle und Person alle Kategorien (z. B. alle Bahnen eines Trainers), nach Läufen
    pref_index: dict = {}
    pref_alle: dict = {}
    # Abstammungsprofil (Distanz/Boden alters- und jahreszeitkorrigiert, Reife) je Vater und Muttervater
    abst_prof = {rolle: abstammung_profil(h, rolle + "_key") for rolle in ("sire", "dam_sire")}

    def pref_ref(tab, person, kat):
        """[Tabelle, Person, heutige Kategorie (Beschriftung)] für die Karte; füllt pref_alle[tab][person]."""
        if _txt(person) is None:
            return None
        quelle, stelle, lab = PREF_ALLE[tab]
        if tab not in pref_index:
            idx: dict = {}
            for key_, rec_ in pref[quelle].items():
                p_, c_ = (key_[0], key_[1]) if stelle == 0 else (key_[1], key_[0])
                idx.setdefault(p_, []).append((c_, rec_))
            pref_index[tab] = idx
        tabelle = pref_alle.setdefault(tab, {})
        heute_lab = lab(kat) if _txt(kat) is not None else None
        if person not in tabelle:
            zeilen = sorted(pref_index[tab].get(person, []), key=lambda cr: -cr[1]["runs"])
            # [Beschriftung, Läufe, Siege, Plätze, A/E, erwartete Plätze]
            tabelle[person] = [[lab(c_), r_["runs"], r_["wins"], r_["places"], r_["ae"], r_["exp"]] for c_, r_ in zeilen]
        pref_heute.setdefault((tab, person), set()).add(heute_lab)
        return [tab, person, heute_lab]
    pref_heute: dict = {}                                         # (tab, person) -> heutige Kategorien (bleiben beim Kürzen)

    rh = races_heute.drop_duplicates("race_id").copy()
    ru = runners_heute.drop_duplicates(["race_id", "saddle_no"]).copy()
    for c in ["horse", "jockey", "trainer", "owner", "breeder"]:
        ru[c + "_key"] = norm_name(ru[c]) if c in ru else pd.Series(pd.NA, index=ru.index, dtype="string")
    rh["konfig"] = konfig_schluessel(rh) if len(rh) else None
    if len(rh) and "konfig" in h:                          # Bahnart fehlt heute: an die Historie angleichen
        rh["konfig"] = konfig_angleichen(rh["konfig"], h["konfig"])
    ru = abstammung_keys(ru)
    ru["horse_id"] = ru["horse_key"].fillna("?") + "|" + ru["sire_key"].fillna("?")
    power_je = {}
    if power is not None and len(h):                       # Power-Modell: Vorhersage für alle heutigen Starter
        import power_modell
        try:
            import prognose_basis
            hz_ = prognose_basis.anfuegen(heute_zeilen(rh, ru, heute), prognose_basis.zeilen(tag, prognosen))
            power_je = power_modell.vorhersage(h, hz_, power)
        except Exception as e:                             # Modell passt nicht (mehr): Karte ohne ML-Power
            print(f"Power-Modell: Vorhersage fehlgeschlagen ({e}) – Karte zeigt den bisherigen Power-Wert")
    ids = set(ru["horse_id"])
    hh = h[h["horse_id"].isin(ids)].sort_values("date", ascending=False)
    if len(hh):                                            # CGD vor jedem Lauf und Abstammungs-Passung der Läufe
        hh = hh.join(cgd_berechnen(hh))
        ap_ = abst_passung_werte(abst_prof, hh, ABST_PASS_LAUF)
        hh["abst_pass_lauf"] = [abst_passung_dict(z, mit_linien=False) for _, z in ap_.iterrows()]
    per_pferd = {k: g for k, g in hh.groupby("horse_id", sort=False)}

    # Gegner-Verfolgung: Felder der letzten Läufe und die späteren Starts dieser Gegner
    rennen_ids = set(hh.groupby("horse_id").head(GEGNER_LAEUFE)["race_id"]) if len(hh) else set()
    felder = h[h["race_id"].isin(rennen_ids)]
    h_rennen = {k: g for k, g in felder.groupby("race_id")}
    gegner_ids = set(felder["horse_id"])
    h_pferde = {k: g.sort_values("date") for k, g in h[h["horse_id"].isin(gegner_ids)].groupby("horse_id")}

    meetings: dict[int, dict] = {}
    races_out = {}
    for _, r in rh.sort_values(["reunion", "race_no"]).iterrows():
        gb = going_klasse(r.get("going"))                # Bodengruppe laut PMU-Begriff (fehlt er: FAST)
        gb_angenommen = rtr_arr.boden_gruppe(r.get("going")) is None
        db = dist_bucket(r.get("distance_m"))
        dg = rtr_arr.distance_group(_num(r.get("distance_m")))   # Distanzgruppe der Vorlieben
        rt = kategorie(r.get("categorie"))
        course = norm_name(pd.Series([r.get("hippodrome")])).iloc[0]
        dist = _num(r.get("distance_m"), 0)
        konfig_heute = r.get("konfig")
        starters = []
        feld_heute = ru[ru["race_id"] == r["race_id"]]
        nr_heute = (feld_heute["status"].astype("string").str.upper().fillna("").eq("NON_PARTANT")
                    if "status" in feld_heute else pd.Series(False, index=feld_heute.index))
        lay_heute = bahn_profil.layout(r.get("hippodrome")) or {}           # Layout, Richtung (bahn_layout.csv)
        lay_h, ric_h = lay_heute.get("layout"), lay_heute.get("richtung")
        feld_h = feld_klasse(int((~nr_heute).sum()))                        # Feldgröße heute (ohne Nichtstarter)
        # Heutige Gegner, die schon früher gegeneinander liefen: Rennen mit mindestens zwei heutigen Startern
        heute_gew = {z["horse_id"]: {"weight": _num(z.get("weight_kg"), 1), "no": _num(z.get("saddle_no"), 0)}
                     for _, z in feld_heute[~nr_heute].iterrows()}
        treffen = hh[hh["horse_id"].isin(set(heute_gew)) & (hh["date"] >= heute - timedelta(days=DUELL_TAGE))
                     ]
        if dist is not None and len(treffen):
            treffen = treffen[(treffen["distance_m"] - dist).abs() <= DUELL_DIST_M]
        if DUELL_BODEN and len(treffen):
            treffen = treffen[np.array([_boden_nah(b, gb) for b in treffen["going_pmu"]], dtype=bool)]
        duell_rennen = {k: g for k, g in treffen.groupby("race_id") if g["horse_id"].nunique() >= 2}
        indirekt = _indirekte_duelle(ind_basis, heute_gew, r.get("going"), r.get("distance_m"), heute)
        # Klasse des heutigen Rennens: Ø Valeur und Ø Gewinn je Lauf (KLASSE_TAGE) der Starter wie klassen_wert
        epr_heute, epr_eigen, epr_betrag = [], 0, []
        for _, z in feld_heute[~nr_heute].iterrows():
            v_ = per_pferd.get(z["horse_id"])
            eigen = None
            if v_ is not None and len(v_):
                j_ = v_[v_["date"] >= heute - timedelta(days=KLASSE_TAGE)]
                if len(j_):                                  # angezeigter Betrag: nur Läufe der KLASSE_TAGE
                    epr_betrag.append(float(j_["prize_won"].sum()) / len(j_))
                if ist_erfahren([heute], [v_["date"].min()], beginn, [z.get("age")])[0]:
                    b_ = j_ if len(j_) else v_                # ohne Lauf im Jahr: alle früheren Läufe
                    eigen = float(np.log1p(b_["prize_won"].fillna(0).clip(lower=0)).mean())
            if eigen is not None:
                epr_heute.append(eigen)
                epr_eigen += 1
                continue
            runs_, epr_ = {}, {}
            for rolle, tab in verb_epr.items():
                k_ = z.get(rolle + "_key")
                ok_ = pd.notna(k_) and k_ in tab.index
                runs_[rolle], epr_[rolle] = (tab.loc[k_, "count"], tab.loc[k_, "mean"]) if ok_ else (0, np.nan)
            w_ = float(verbindung_wert(runs_, epr_))
            if not np.isnan(w_):
                epr_heute.append(w_)
        val_heute = pd.to_numeric(feld_heute.loc[~nr_heute, "rating"], errors="coerce").dropna() \
            if "rating" in feld_heute else pd.Series(dtype=float)
        epr_k = float(np.mean(epr_heute)) if epr_heute else None
        klasse = {"val": _num(val_heute.mean(), 1) if len(val_heute) else None, "val_n": int(len(val_heute)),
                  "epr": _num(float(np.mean(epr_betrag)), 0) if epr_betrag else None, "epr_n": len(epr_betrag),
                  "epr_base": _num(epr_k, 3) if epr_k is not None else None, "epr_base_n": len(epr_heute),
                  "epr_own": epr_eigen, "n": len(heute_gew)}
        klasse["val_pct"] = _perzentil(kl_vert["cls_val"], klasse["val"])
        klasse["epr_pct"] = _perzentil(kl_vert["cls_epr_kl"], klasse["epr_base"])
        klasse["epr_idx"] = index(klasse["epr_base"], epr_rennen)
        klasse["val_idx"] = index(klasse["val"], val_rennen)
        prono_r, prono_je = _prognose_rennen(prognosen.get((int(r["reunion"]), int(r["race_no"]))))
        for _, p in feld_heute.sort_values("saddle_no").iterrows():
            hid, tk, jk, sk = p["horse_id"], p["trainer_key"], p["jockey_key"], p["sire_key"]
            dk, xk = p["dam_sire_key"], p["cross_key"]
            vorher = per_pferd.get(hid, pd.DataFrame())
            form = []
            for n, (z, extra) in enumerate(formzeilen_auswahl(vorher, course, dist, gb)):
                f = _formzeile(z, p.get("weight_kg"))
                f["same"] = gleich_heute(z, course, dist, gb)     # K/D/B: Kurs+Belag, Distanz ±100 m, Bodengruppe
                f["extra"] = extra                                 # zusätzlich gezeigt: letzter Lauf auf K/D/B
                f["cgd"] = _txt(z.get("cgd"))                      # C/G/D: Bilanz vor diesem Lauf (Kurs, Boden, Distanz)
                f["abst_pass"] = z.get("abst_pass_lauf") if isinstance(z.get("abst_pass_lauf"), dict) else None
                if extra and z["race_id"] not in h_rennen:         # ältere Läufe: Feld und Gegner nachladen
                    _feld_nachladen(z["race_id"], h, h_rennen, h_pferde)
                f["rivals"] = _gegner(z, h_rennen, h_pferde, heute) if n < GEGNER_LAEUFE or extra else None
                f["rivals_stat"] = _gegner_bilanz(f["rivals"])     # Bilanz über das ganze Feld
                f["rivals"] = gegner_auswahl(f["rivals"], f["pos"])  # gezeigt: je 2 wieder gelaufene davor/dahinter
                for g_ in f["rivals"] or []:                         # Klasse des nächsten Starts als Index
                    nx = g_["next"]
                    nx["epr_idx"], nx["val_idx"] = index(nx.pop("cls_epr_kl"), epr_rennen), index(nx.pop("cls_val"), val_rennen)
                bz = (box.loc[(z["konfig"], z["draw"])] if pd.notna(z.get("draw")) and pd.notna(z.get("konfig"))
                      and (z["konfig"], z["draw"]) in box.index else None)
                f["draw_stat"] = box_urteil(bz["mean"], bz["count"]) if bz is not None else None
                f["cls_val_pct"] = _perzentil(kl_vert["cls_val"], f["cls_val"])
                epr_kl_ = f.pop("cls_epr_kl")                        # nur Basis des Index, nicht angezeigt
                f["cls_epr_pct"] = _perzentil(kl_vert["cls_epr_kl"], epr_kl_)
                f["cls_epr_idx"] = index(epr_kl_, epr_rennen)         # Rennstärke: 100 = Ø aller Rennen
                f["cls_val_idx"] = index(f["cls_val"], val_rennen)    # Ø Valeur der Teilnehmer: 100 = Ø aller Rennen
                form.append(f)
            duelle = _duelle(vorher[vorher["race_id"].isin(set(duell_rennen))], duell_rennen, heute_gew, hid) \
                if len(vorher) and hid in heute_gew else []
            siege = vorher[vorher["won"] == 1] if len(vorher) else vorher
            c_sieg = bool(len(siege) and (siege["course_key"] == course).any())
            d_sieg = bool(len(siege) and dist is not None and ((siege["distance_m"] - dist).abs() <= 100).any())
            badges = (["CD"] if c_sieg and d_sieg and ((siege["course_key"] == course)
                                                         & ((siege["distance_m"] - dist).abs() <= 100)).any()
                      else [b for b, ok in (("C", c_sieg), ("D", d_sieg)) if ok])
            if len(vorher) and bool(vorher.iloc[0]["favourite"]) and vorher.iloc[0]["won"] != 1:
                badges.append("BF")
            fr = vorher["early_pct"].dropna().head(STIL_LAEUFE) if len(vorher) else pd.Series(dtype=float)
            rtr_s = vorher["rtr"].dropna() if len(vorher) and "rtr" in vorher else pd.Series(dtype=float)
            # ARR- und TR-Kachel ohne ausgerittene Läufe (weit geschlagen: ARR 0, zählt nicht in den Schnitt)
            ohne_ausg = (vorher[~vorher["ausgeritten"].fillna(False).astype(bool)]
                         if len(vorher) and "ausgeritten" in vorher else vorher)
            ark = gewichteter_schnitt(ohne_ausg, "arr", r.get("distance_m"), gb) if len(ohne_ausg) else \
                gewichteter_schnitt(pd.DataFrame(), "arr", None, None)
            w_heute = p.get("weight_kg")
            # TR-Kachel: ohne Läufe mit gedeckeltem Upgrade (falsch gelaufene Rennen, TR unsicher)
            tr_laeufe = (ohne_ausg[ohne_ausg["tr"].notna() & (ohne_ausg["tr_gedeckelt"].fillna(0) != 1
                                                              if "tr_gedeckelt" in ohne_ausg else True)]
                         if len(ohne_ausg) and "tr" in ohne_ausg else pd.DataFrame(columns=["tr", "distance_m"]))
            trk = tr_schnitt(tr_laeufe, r.get("distance_m"), gb)
            early = float(fr.mean()) if len(fr) else None
            st_k, st_l = stil(early)
            # Ø der bereinigten Kennzahlen aus den letzten Läufen mit Tracking (ohne ausgerittene)
            zuverl = vorher[vorher["tracking"] & ~vorher["ausgeritten"].fillna(False).astype(bool)] if len(vorher) else vorher

            def schnitt(spalte, streuung=False):
                """Gewichteter Ø der letzten Läufe, zum Nullpunkt geschrumpft:
                Gewicht nach Distanz- und Going-Ähnlichkeit zu heute (lauf_gewichte), SCHNITT_PRIOR wirkt wie
                ein Lauf mit 0. Ein Lauf bei +2,0 landet so unter drei Läufen bei +1,5."""
                if not len(zuverl) or spalte not in zuverl:
                    return None
                w = zuverl[[c for c in (spalte, "distance_m", "going_pmu") if c in zuverl]] \
                    .dropna(subset=[spalte]).head(SCHNITT_LAEUFE)
                if not len(w):
                    return None
                if streuung:
                    return _num(w[spalte].std(), 2) if len(w) >= 2 else None
                gew = lauf_gewichte(w, r.get("distance_m"), gb)
                return _num(float((gew * w[spalte]).sum() / (gew.sum() + SCHNITT_PRIOR)), 2)

            def q(tab, key, rolle=None, basis=None):
                """Vorliebe aus pref[tab]; mit rolle zusätzlich die Abweichung vom Rest dieser Person/Linie
                (key[0] ist ihr Schlüssel bzw. für den Jockey key[1] bei trainer_jockey); basis: andere Gesamtbilanz
                als Maßstab (Distanz von Vater/Muttervater: ohne 2-Jährige)."""
                rec_ = _leer() if any(_txt(k) is None for k in key) else pref[tab].get(key, _leer())
                if rolle is None:
                    return rec_
                ek = key[1] if (rolle == "jockey" and tab == "trainer_jockey") else key[0]
                return {**rec_, "dev": ae_abweichung(rec_, pref[basis or rolle].get(ek) if _txt(ek) else None)}

            ok_, bk_ = p.get("owner_key"), p.get("breeder_key")
            ae_p = {}
            for rolle, key in (("trainer", tk), ("jockey", jk), ("owner", ok_), ("breeder", bk_)):
                ae_p[rolle] = {}
                for t in AE_FENSTER:
                    rec_ = ae[(rolle, t)].get(key, _leer()) if _txt(key) else _leer()
                    ae_p[rolle][f"d{t}"] = {**rec_, "epr_idx": index(rec_["epr"], pop[f"{rolle}_d{t}"])}
                    # Matrix: Pos+ (100 = Ø aller Läufe im Fenster) und Vorperiode (A/E, Pos+, Läufe)
                    pj, pv = ae_pos[(rolle, t)]
                    vr = ae_vor[(rolle, t)].get(key) if _txt(key) else None
                    ae_p[rolle][f"d{t}"]["pos_idx"] = index(_num(pj.get(key)), pos_pop[t][0]) if _txt(key) else None
                    ae_p[rolle][f"d{t}"]["prev"] = ({"ae": vr["ae"], "runs": vr["runs"],
                                                    "pos_idx": index(_num(pv.get(key)), pos_pop[t][1])} if vr else None)
            for rolle in ae_p:
                ae_p[rolle]["trend"] = _ae_trend(ae_p[rolle]["d30"], ae_p[rolle]["d365"])
            ae_p["pedigree"] = {}
            for rolle, key in (("sire", sk), ("dam_sire", dk), ("cross", xk)):
                e_ = abst_extra[rolle].loc[key] if _txt(key) and key in abst_extra[rolle].index else None
                rec_ = ae_abst[rolle].get(key, _leer()) if _txt(key) else _leer()
                mv3 = _num(e_["max_val3"], 1) if e_ is not None else None
                ae_p["pedigree"][rolle] = {**rec_, "epr_idx": index(rec_["epr"], pop[f"{rolle}_all"]),
                                           "horses": int(e_["horses"]) if e_ is not None and pd.notna(e_["horses"]) else 0,
                                           "horses3": int(e_["horses3"]) if e_ is not None and pd.notna(e_["horses3"]) else 0,
                                           "max_val3": mv3, "max_val3_idx": index(mv3, pop[f"{rolle}_val3"]),
                                           "pos_idx": index(_num(e_["pos"]), pos_alle) if e_ is not None and pd.notna(e_["pos"]) else None}
            dr_ = _num(p.get("draw"), 0)
            bx = box.loc[(konfig_heute, dr_)] if dr_ is not None and (konfig_heute, dr_) in box.index else None
            box_p = ({**box_urteil(bx["mean"], bx["count"]), "ok": bool(bx["count"] >= BOX_MIN_LAEUFE)}
                     if bx is not None else None)
            jockey_pferd = (_rec(vorher[vorher["jockey_key"] == jk]) if len(vorher) and _txt(jk)
                            and (vorher["jockey_key"] == jk).any() else _leer())
            status = str(p.get("status") or "").upper()
            inc = str(p.get("incident") or "").upper()
            starts, earn = _num(p.get("starts"), 0), _num(p.get("earnings_eur"), 0)
            starters.append({
                "no": _num(p.get("saddle_no"), 0), "draw": _num(p.get("draw"), 0), "draw_stat": box_p,
                "horse": _txt(p.get("horse")), "age": _num(p.get("age"), 0), "sex": _txt(p.get("sex")),
                "silks": silks.get(_txt(p.get("silks_url"))),
                "weight": _num(p.get("weight_kg"), 1),
                "rating": _num(p.get("rating"), 1), "blinkers": _txt(p.get("blinkers")),
                "rating_adj": _adj(p.get("rating"), w_heute),      # Valeur − heutiges Gewicht + GEWICHT_REF
                "hcp_mark": handicap_marke(vorher, p.get("rating")),
                "jockey": _txt(p.get("jockey")), "trainer": _txt(p.get("trainer")), "owner": _txt(p.get("owner")), "breeder": _txt(p.get("breeder")),
                "sire": _txt(p.get("sire")), "dam": _txt(p.get("dam")), "dam_sire": _txt(p.get("dam_sire")),
                "form": _txt(p.get("form")),
                "fehlende_laeufe": fehlende_laeufe(p.get("form"), int((vorher["date"].dt.year == heute.year).sum())
                                                   if len(vorher) else 0),
                "career": _karriere(vorher, heute),
                "laeufe_daten": ([d.date().isoformat() for d in vorher["date"].head(LAEUFE_DATEN)]
                                 if len(vorher) else []),
                "starts": starts, "wins": _num(p.get("wins"), 0),
                "places": _num(p.get("places"), 0), "earnings": earn,
                "earn_per_start": _num(earn / starts, 0) if earn and starts else None,
                "nr": "NON_PARTANT" in (status, inc),
                "days": int((heute - vorher.iloc[0]["date"]).days) if len(vorher) else None,
                "badges": badges,
                "changes": _wechsel(p, vorher.iloc[0] if len(vorher) else None),
                "style": st_k, "style_label": st_l, "early": _num(early, 2), "early_runs": int(len(fr)),
                "rtr": {"raw": _num(rtr_s.iloc[0], 1) if len(rtr_s) else None,
                        "adj": _adj(rtr_s.iloc[0], w_heute) if len(rtr_s) else None,
                        "prev": _num(rtr_s.iloc[1], 1) if len(rtr_s) > 1 else None, "runs": int(len(rtr_s))},
                "arr": {"avg": _num(ark["avg"], 1), "adj": _adj(ark["avg"], w_heute),
                        "sd": _num(ark["sd"], 1), "runs": ark["runs"], "best": _num(ark["best"], 1),
                        "last": _num(vorher.iloc[0].get("arr"), 1) if len(vorher) else None},
                "tr": {"avg": _num(trk["avg"], 0), "heute": _tr_heute(trk["avg"], w_heute),
                       "sd": _num(trk["sd"], 1), "runs": trk["runs"],
                       "best": _num(tr_laeufe["tr"].head(SCHNITT_LAEUFE).max(), 0) if trk["runs"] else None,
                       "last": _num(vorher.iloc[0].get("tr"), 0) if len(vorher) else None},
                "summary": {**{k: schnitt(c) for k, c in DELTA_SPALTEN.items()},
                            **{k + "_sd": schnitt(c, True) for k, c in DELTA_SPALTEN.items()},
                            "runs": int(min(len(zuverl), SCHNITT_LAEUFE)) if len(zuverl) else 0},
                "ae": ae_p,
                "pref": {
                    "horse": {"going": _tabelle(vorher, "going_pmu", gb, going_anzeige),
                              "distance": _tabelle(vorher, "dist_group", dg, lambda d: f"{d} m"),
                              "course": [z for z in _tabelle(vorher, "course_key", course, lambda c: str(c).title())
                                         if z["today"]],                           # nur die heutige Bahn
                              "trainer": _trainer_tabelle(vorher, tk),
                              "layout": _tabelle(vorher, "bahn_layout", lay_h, layout_anzeige),
                              "richtung": _tabelle(vorher, "bahn_richtung", ric_h, richtung_anzeige),
                              "blinkers": _tabelle(vorher.assign(blink_grp=vorher["blinkers"].map(scheuklappen_gruppe))
                                                   if len(vorher) and "blinkers" in vorher else vorher, "blink_grp",
                                                   scheuklappen_gruppe(p.get("blinkers")), str)},
                    "trainer": {"jockey": q("trainer_jockey", (tk, jk), "trainer"),
                                "course": q("trainer_course", (tk, course), "trainer"),
                                "racetype": q("trainer_type", (tk, rt), "trainer"),
                                "age": q("trainer_age", (tk, alter_gruppe(p.get("age"))), "trainer"),
                                "age_label": alter_gruppe(p.get("age"))},
                    "jockey": {"course": q("jockey_course", (jk, course), "jockey"),
                               "trainer": q("trainer_jockey", (tk, jk), "jockey"),
                               "layout": q("jockey_layout", (jk, lay_h), "jockey"),
                               "richtung": q("jockey_richtung", (jk, ric_h), "jockey"),
                               "feld": q("jockey_feld", (jk, feld_h), "jockey"),
                               "layout_label": layout_anzeige(lay_h) if lay_h else None,
                               "richtung_label": richtung_anzeige(ric_h) if ric_h else None,
                               "feld_label": feld_anzeige(feld_h) if feld_h else None,
                               "horse": {**jockey_pferd, "dev": ae_abweichung(
                                   jockey_pferd, pref["jockey"].get(jk) if _txt(jk) else None)}},
                    "sire": {"distance": q("sire_dist", (sk, dg), "sire", "sire_ohne2"), "going": q("sire_going", (sk, gb), "sire"),
                             "age": q("sire_age", (sk, alter_gruppe(p.get("age"))), "sire")},
                    "dam_sire": {"distance": q("dam_sire_dist", (dk, dg), "dam_sire", "dam_sire_ohne2"),
                                 "going": q("dam_sire_going", (dk, gb), "dam_sire"),
                                 "age": q("dam_sire_age", (dk, alter_gruppe(p.get("age"))), "dam_sire")},
                },
                "abst": {rolle: abst_pferd(abst_prof[rolle], {"sire": sk, "dam_sire": dk}[rolle], dist,
                                           gb, p.get("age"), heute.month)
                         for rolle in ("sire", "dam_sire")},
                "abst_pass": abst_passung_dict(abst_passung_werte(abst_prof, pd.DataFrame(
                    [{"sire_key": sk, "dam_sire_key": dk, "distance_m": dist, "going_pmu": gb, "age": p.get("age")}])).iloc[0]),
                "cgd": cgd_kennung(cgd_stand(vorher), _cgd_schluessel(course, gb, dg))[0],
                "pref_ref": {                                      # Vorlieben-Overlay: Verweis in DATA.pref_alle
                    "trainer": {"jockey": pref_ref("trainer_jockey", tk, jk), "course": pref_ref("trainer_course", tk, course),
                                "racetype": pref_ref("trainer_type", tk, rt),
                                "age": pref_ref("trainer_age", tk, alter_gruppe(p.get("age")))},
                    "jockey": {"course": pref_ref("jockey_course", jk, course), "trainer": pref_ref("jockey_trainer", jk, tk),
                               "horse": pref_ref("jockey_horse", jk, hid), "layout": pref_ref("jockey_layout", jk, lay_h),
                               "richtung": pref_ref("jockey_richtung", jk, ric_h), "feld": pref_ref("jockey_feld", jk, feld_h)},
                    "sire": {"distance": pref_ref("sire_dist", sk, dg), "going": pref_ref("sire_going", sk, gb),
                             "age": pref_ref("sire_age", sk, alter_gruppe(p.get("age")))},
                    "dam_sire": {"distance": pref_ref("dam_sire_dist", dk, dg), "going": pref_ref("dam_sire_going", dk, gb),
                                 "age": pref_ref("dam_sire_age", dk, alter_gruppe(p.get("age")))},
                },
                "form_lines": form,
                "kpi": kpi_laeufe(vorher, heute, p.get("weight_kg"), kpi_klasse),   # ARR/TR 365 Tage fürs Vergleichs-Overlay
                "prono": prono_je.get(_num(p.get("saddle_no"), 0)),
                "power": power_je.get((str(r["race_id"]), int(p["saddle_no"]))) if pd.notna(p.get("saddle_no")) else None,
                "duels": duelle,
                "duels_sum": _duell_bilanz(duelle),
                "indirect": indirekt.get(hid),
            })
        partanten = [x for x in starters if not x["nr"]]
        duell_reihe = duell_rangfolge(starters, heute)          # Rangfolge aus direkten und indirekten Duellen
        for k in DELTA_SPALTEN:                                   # Rang im heutigen Feld
            werte = [x["summary"][k] for x in partanten]
            for x in starters:
                x["summary"][k + "_rank"] = _rang(werte, x["summary"][k]) if not x["nr"] else None
                x["summary"][k + "_n"] = sum(w is not None for w in werte)
        for k, feld in (("rtr", "adj"), ("arr", "adj"), ("tr", "heute")):      # Rang im heutigen Feld (bereinigt)
            werte = [x[k][feld] for x in partanten]
            for x in starters:
                x[k]["rank"] = _rang(werte, x[k][feld]) if not x["nr"] else None
                x[k]["n"] = sum(w is not None for w in werte)
        werte = [x["rating_adj"] for x in partanten]             # Rating (bereinigt): Rang im heutigen Feld
        for x in starters:
            x["rating_rank"] = _rang(werte, x["rating_adj"]) if not x["nr"] else None
            x["rating_n"] = sum(w is not None for w in werte)
        for fenster in ("all", "d365"):                        # Gewinn je Lauf: Rang und Verhältnis zum Feld
            werte = [x["career"][fenster]["epr"] for x in partanten]
            vorhanden = [w for w in werte if w is not None]
            median = float(np.median(vorhanden)) if vorhanden else None
            for x in starters:
                k_ = x["career"][fenster]
                k_["rank"] = _rang(werte, k_["epr"]) if not x["nr"] else None
                k_["n"] = len(vorhanden)
                k_["rel"] = _num(k_["epr"] / median, 2) if k_["epr"] is not None and median else None
        szenario = pace_szenario(partanten, db, kal)
        b = bias["exakt"].get((course, dist)) or bias["gruppe"].get((course, db))
        b_basis = "exakt" if bias["exakt"].get((course, dist)) else ("gruppe" if b else None)
        m = meetings.setdefault(int(r["reunion"]), {"reunion": int(r["reunion"]),
                                                     "course": _txt(r.get("hippodrome")), "races": []})
        m["races"].append(r["race_id"])
        races_out[r["race_id"]] = {
            "race_id": r["race_id"], "reunion": int(r["reunion"]), "race_no": int(r["race_no"]),
            "time": _txt(r.get("post_time")), "name": _txt(r.get("race_name")), "course": _txt(r.get("hippodrome")),
            "distance": dist, "going": _txt(r.get("going")), "going_value": _txt(r.get("going_value")),
            "going_pmu": gb, "going_label": going_anzeige(gb), "going_assumed": gb_angenommen,
            "going_source": _txt(r.get("going_quelle")), "dist_bucket": db, "dist_group": dg,
            "dist_label": DIST_LABEL.get(db), "prize": _num(r.get("prize_eur"), 0), "type": rt,
            "age": _txt(r.get("conditions_age")), "sex": _txt(r.get("conditions_sexe")),
            "corde": _txt(r.get("corde")), "konfig": _txt(konfig_heute), "declared": _num(r.get("runners_declared"), 0),
            "status": _txt(r.get("statut")), "result": _txt(r.get("finish_order")),
            "nicht_vollblut": _nicht_vollblut_rennen(r),
            "runners": starters,
            "class": klasse,
            "prono": prono_r,
            "pace": szenario,
            "bias": {**b, "basis": b_basis} if b else None,
            "duel_order": duell_reihe,
        }
    for (tab, person), heute_ in pref_heute.items():           # Vorlieben-Overlay: die meisten Läufe + heutige Kategorie
        z_ = pref_alle[tab][person]
        pref_alle[tab][person] = z_[:PREF_ALLE_MAX] + [z for z in z_[PREF_ALLE_MAX:] if z[0] in heute_]
    hist_von = historie_beginn(h) if len(h) else None
    return {
        "date": heute.strftime("%Y-%m-%d"),
        "generated": datetime.now(pmu.PARIS).strftime("%Y-%m-%d %H:%M"),
        "history": {"from": hist_von.strftime("%Y-%m-%d") if hist_von is not None else None,
                    "runs": int(len(h)), "tracked": int(h["tracking"].sum()) if "tracking" in h else 0},
        "params": {"pos_before_m": POS_VOR_FINISH_M, "ae_windows": list(AE_FENSTER), "form_runs": LETZTE_LAEUFE,
                   "kpi_days": KPI_TAGE, "kpi_window": KPI_FENSTER,
                   "style_runs": STIL_LAEUFE, "pacemaker": TEMPOMACHER, "field_ref": PACE_FELD_REF,
                   "trend_diff": TREND_DIFF, "trend_min": TREND_MIN_STARTS, "pref_jt_years": VORLIEBEN_JT_TAGE // 365,
                   "avg_runs": SCHNITT_LAEUFE, "rivals_runs": GEGNER_LAEUFE, "class_days": KLASSE_TAGE, "ind_days": INDIREKT_TAGE,
                   "ind_dist": INDIREKT_DIST_M,
                   "epr_ref": epr_ref, "class_races": int(len(kl_vert["cls_epr_kl"])),
                   "pop": {k: _num(v, 1) for k, v in pop.items()}, "pop_min_runs": POP_MIN_LAEUFE,
                   "pop_min_horses": POP_MIN_PFERDE,
                   "box_min": BOX_MIN_LAEUFE, "abst_pop_min": ABST_POP_MIN, "duel_days": DUELL_TAGE, "duel_dist": DUELL_DIST_M, "duel_halflife": DUELL_RANG_HALBWERT,
                   "duel_w": [DUELL_RANG_DIREKT, DUELL_RANG_INDIREKT], "duel_max_l": DUELL_RANG_MAX_L,
                   "best_seg_m": speedfig.BEST_SEG_BEREICH_M, "beaten_l": speedfig.AUSGERITTEN_L,
                   "avg_prior": SCHNITT_PRIOR, "avg_dist_m": SCHNITT_DIST_M, "weight_ref": GEWICHT_REF, "going_stufen": SCHNITT_GOING_STUFEN, "going_psf": GOING_PSF_GRAS, "tr_upg_max": timeform_ratings.UPGRADE_MAX_LB,
                   "tr_upg_knie": timeform_ratings.UPGRADE_KNIE,
                   "styles": [{"key": k, "label": lab, "max": bis} for bis, k, lab in STIL]},
        "bias_all": bias["gesamt"],
        "meetings": sorted(meetings.values(), key=lambda m: m["reunion"]),
        "races": races_out,
        "pref_alle": pref_alle,
        "modelle": _modell_info(power),                    # Verlässlichkeit Power/Value (Claude-JSON, Skill)
    }


def _modell_info(power) -> dict | None:
    if not power:
        return None
    import power_modell
    try:
        return power_modell.modell_info(power)
    except Exception as e:                                 # Bericht fehlt oder hat ein altes Format
        print(f"Modell-Info nicht verfügbar: {e}")
        return None


def kommentare_uebersetzen(daten: dict, base: Path | None = None, **kw) -> int:
    """Kommentare der Formzeilen (je Starter aus pmu_runners, französisch) ins Deutsche übersetzen, wo möglich:
    ergänzt comment_de. Rückgabe: Zahl der übersetzten Kommentare."""
    zeilen = [f for r in daten.get("races", {}).values() for x in r["runners"] for f in x["form_lines"]]
    # dazu die PMU-Prognosen: Rennkommentar und Kurzkommentare (cribles) je Starter
    rp = [r["prono"] for r in daten.get("races", {}).values() if r.get("prono")]
    sp = [x["prono"] for r in daten.get("races", {}).values() for x in r["runners"] if x.get("prono")]
    texte = ([f.get("comment") for f in zeilen] + [r.get("text") for r in rp] + [x.get("crible") for x in sp]
             + [c.get("text") for r in rp for c in r.get("cribles_ohne", [])])
    de = uebersetzen.uebersetze(texte, base, **kw)
    uebers = lambda t: de.get(t.strip()) if isinstance(t, str) and t.strip() else None
    for r in rp:
        r["text_de"] = uebers(r.get("text"))
        for c in r.get("cribles_ohne", []):
            c["text_de"] = uebers(c.get("text"))
    for x in sp:
        x["crible_de"] = uebers(x.get("crible"))
    n = 0
    for f in zeilen:
        f["comment_de"] = uebers(f.get("comment"))
        n += f["comment_de"] is not None
    return n


def trikots(urls, session: requests.Session | None = None) -> dict:
    """Trikot-Bilder (PMU 'urlCasaque') laden und als data:-URI einbetten, damit die Race Card
    ohne Internet funktioniert. Fehlende oder fehlerhafte Bilder werden übergangen."""
    import base64
    s = session or requests.Session()
    out = {}
    for u in sorted({u for u in urls if _txt(u)}):
        try:
            r = s.get(u, headers=pmu.HEADERS, timeout=15)
            typ = (r.headers.get("Content-Type") or "image/png").split(";")[0] if hasattr(r, "headers") else "image/png"
            if r.ok and typ.startswith("image/") and len(r.content) < 200_000:
                out[u] = f"data:{typ};base64," + base64.b64encode(r.content).decode()
        except requests.RequestException:
            continue
    return out


def html(daten: dict, template: Path = TEMPLATE, *, eigenstaendig: bool = True) -> str:
    """Template mit eingesetzten Daten. eigenstaendig=True ergänzt das Dokumentgerüst
    (<!doctype html> …), damit die Datei direkt im Browser geöffnet werden kann."""
    js = json.dumps(daten, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    seite = template.read_text(encoding="utf-8").replace("/*__DATA__*/null", js, 1)
    return f'<!doctype html>\n<html lang="de">\n{seite}\n</html>\n' if eigenstaendig else seite


UEBERSETZEN_AKTIV = False   # Kommentare übersetzen (DeepL -> Google -> MyMemory): vorerst aus (11/2026: DeepL-Kontingent
#                             erschöpft, Google sperrt, MyMemory zu langsam); einschalten mit run(..., uebersetzen_aktiv=True)


def run(base: Path, tag=None, out: Path | None = None, *, nur_flach: bool = True,
        uebersetzen_aktiv: bool = UEBERSETZEN_AKTIV, claude: bool = True, festkurse=True, festkurse_behalten: bool = False) -> Path:
    """Race Card für `tag` (Vorgabe: heute) bauen und als HTML speichern; mit claude=True zusätzlich die kompakte
    Claude-Version racecard_JJJJMMTT_claude.json daneben (claude_export).
    festkurse: True = Festkurse Sieg/Platz und Toto von Wettstar holen (wettstar, braucht Playwright), eine fertige
    Tabelle aus wettstar.festkurse(...) übernehmen oder False = ohne.
    festkurse_behalten=True: zweiter Lauf am selben Tag (z. B. nach korrigierter Bodenangabe) – die Festkurse/Toto der
    schon gespeicherten Karte (racecard_JJJJMMTT_daten.json) werden je Rennen und Startnummer übernommen, samt Stand;
    von Wettstar geholt werden nur Rennen, die dort noch keinen Festkurs hatten (mit festkurse=False: keine)."""
    import pipeline as tp
    base = Path(base)
    tag = pd.to_datetime(tag).date() if tag else pmu.heute()
    print(f"PMU-Programm {tag} holen …")
    races_heute, runners_heute = programm(tag, nur_flach=nur_flach)
    if races_heute.empty:
        raise RuntimeError(f"Keine französischen {'Flach' if nur_flach else 'Galopp'}rennen am {tag}.")
    import boden_fg                                       # fehlt PMU-Boden: manuell, sonst France Galop
    races_heute = boden_manuell_anwenden(races_heute, boden_manuell_laden(tag=tag),
                                         boden_fg.tag(tag) if BODEN_FRANCE_GALOP else None)
    print(f"{len(races_heute)} Rennen, {len(runners_heute)} Starter. PMU-Prognosen holen …")
    prognosen = pmu.prognosen(tag, requests.Session(), list(zip(races_heute["reunion"], races_heute["race_no"])))
    import prognose_basis
    n_pg = prognose_basis.speichern(base, tag, prognosen)       # Tabelle pmu_prognosen (Prognose-Schicht)
    print(f"Prognosen für {len(prognosen)} von {len(races_heute)} Rennen ({n_pg} Starter gespeichert). Historie laden …")
    std_rennen = standardzeiten.je_rennen(base)
    print(f"Standardzeiten je Konfiguration: {len(std_rennen):,} Rennen zugeordnet"
          + ("" if len(std_rennen) else " – keine Sammlung gefunden (standardzeiten.run), TR schätzt sie selbst"))
    ext = tp.lade("pmu_laeufe_extern", base)
    try:                                                   # frühere Läufe der heutigen Starter (PMH, Ausland)
        ext_heute = pd.DataFrame(pmu.externe_laeufe(tag, requests.Session(), list(zip(
            races_heute["race_id"], races_heute["reunion"], races_heute["race_no"]))))
    except Exception as e:
        print(f"Frühere Läufe (performances-detaillees) nicht geholt: {e}")
        ext_heute = pd.DataFrame()
    ext = pd.concat([ext, ext_heute], ignore_index=True, sort=False) if len(ext_heute) else ext
    hist = vorbereiten(tp.lade("pmu_races", base), tp.lade("pmu_runners", base),
                       tp.lade("tracking_races", base), tp.lade("tracking_runners", base),
                       tp.lade("tracking_sections", base), tp.lade("tracking_leader", base),
                       standards=std_rennen, extern=ext, extern_runners=runners_heute,
                       platz_lambda=einlauf.laden(base)["markt"])
    if "extern" in hist:
        print(f"Externe Läufe (PMH/Ausland, nicht im PMU-Programm) in der Historie: {int(hist['extern'].eq(True).sum()):,}")
    silks = trikots(runners_heute.get("silks_url", pd.Series(dtype=str)).dropna())
    print(f"{len(silks)} Trikots geladen.")
    if not hist.empty:
        if "last600_diff_s" in hist:
            gp = hist["last600_diff_s"].dropna()
            if len(gp):
                print(f"Gegenprobe letzte 600 m (berechnet − offiziell): {len(gp)} Läufe, "
                      f"Median {gp.median():+.2f} s, {int((gp.abs() > speedfig.LAST600_TOLERANZ_S).sum())} verworfen "
                      f"(> {speedfig.LAST600_TOLERANZ_S} s)")
        pf = hist["path_factor"].dropna() if "path_factor" in hist else pd.Series(dtype=float)
        if len(pf):
            print(f"Wegfaktor bekannt für {len(pf)} Läufe, Median {pf.median():.3f}")
        print(tempo_delta.bericht())
        print(timeform_ratings.bericht())
        v = timeform_ratings.validierung(hist)
        if len(v):
            print("Backtest – Vorhersage des nächsten Laufs (r mit dem Platzanteil; Top-3-Quote des Bestbewerteten):")
            print(v.to_string(index=False))
    import power_modell
    pmod = power_modell.laden(base)
    print("Power-Modell geladen." if pmod else "Kein Power-Modell (power_modell.trainieren) – Power aus sechs Kennzahlen.")
    daten = baue_daten(hist, races_heute, runners_heute, tag, silks, prognosen, power=pmod)
    daten.setdefault("params", {})["einlauf"] = einlauf.laden(base)
    out = Path(out) if out else base / "racecards" / f"racecard_{tag:%Y%m%d}.html"
    uebernommen = festkurse_uebernehmen(daten, daten_pfad(out)) if festkurse_behalten else set()
    if festkurse is not False:                            # Festkurse Sieg/Platz (Wettstar) je Starter: x["fk"]
        import wettstar
        offen = [k for k in daten.get("races", {}) if k not in uebernommen]
        if not offen:
            print("Festkurse: alle Rennen aus der gespeicherten Karte übernommen – nichts neu geholt.")
        elif wettstar.anhaengen(daten, None if festkurse is True else festkurse, tag=tag,
                                rennen=offen if uebernommen else None):
            wettstar.stand_merken(daten, datetime.now(pmu.PARIS).strftime("%H:%M"))
    merkzettel_anwenden(daten, merkzettel_laden(tag=tag))
    tipps_setzen(daten)
    wett_chance_protokollieren(daten, base)
    if pmod and pmod.get("wert"):                         # Vorwärts-Test: Value-Faktoren der Karte protokollieren
        try:
            print(f"Value-Protokoll: {power_modell.protokollieren(daten, base)}")
            vw = power_modell.value_auswertung(base, hist, log=lambda *a, **k: None)
            if len(vw) and daten.get("modelle") is not None:  # laufender Stand für die Claude-JSON
                daten["modelle"]["vorwaerts_test"] = vw.to_dict("records")
        except Exception as e:                            # Protokoll darf die Karte nie verhindern
            print(f"Value-Protokoll nicht geschrieben: {e}")
    mit_k = sum(1 for r in daten["races"].values() for x in r["runners"] for f in x["form_lines"] if f.get("comment"))
    if uebersetzen_aktiv and (mit_k or prognosen):       # Übersetzung: DeepL (DEEPL_API_KEY) -> Google -> MyMemory
        print(f"Kommentare in den Formzeilen: {mit_k}, davon auf Deutsch: {kommentare_uebersetzen(daten, base)}")
    out.parent.mkdir(parents=True, exist_ok=True)
    sp = daten_pfad(out)                                   # fertig berechnete Daten für festkurse_aktualisieren
    daten_schreiben(sp, daten)
    print(f"Kartendaten gespeichert (für festkurse_aktualisieren): {daten_gz(sp)}  "
          f"({daten_gz(sp).stat().st_size / 1e6:.1f} MB)")
    _ausgeben(daten, out, claude)
    weg = karten_aufraeumen(out.parent, tag)
    if weg:
        print(f"Ältere Karten-HTML gelöscht ({len(weg)}; Kartendaten bleiben): {', '.join(weg)}")
    return out


def tipps_setzen(daten: dict) -> None:
    """Tipps je Veranstaltung (value_bets.tipps_setzen: Top 4 nach Kelly-Anteil, höchstens einer je Rennen) und
    Modell-Tipps (wettregel.markieren) – nach jedem Holen der Festkurse neu, weil sie vom Festkurs abhängen."""
    try:
        import value_bets
        n = value_bets.tipps_setzen(daten)
        print(f"Tipps je Veranstaltung: {n}")
    except Exception as e:                                 # Tipps dürfen die Karte nie verhindern
        print(f"Tipps nicht gesetzt: {e}")
    try:                                                   # Modell-Tipps der Karte entscheidet wettregel.py
        import wettregel
        print(f"Modell-Tipps (Wettregel): {wettregel.markieren(daten)}")
    except Exception as e:
        print(f"Modell-Tipps nicht markiert: {e}")


def wett_chance_protokollieren(daten: dict, base: Path) -> None:
    """Schattenversion der Wett-Chance (wett_chance.py) ins eigene Protokoll; Karte und Tipps bleiben unverändert."""
    try:
        import wett_chance
        print(f"Wett-Chance (Schatten): {wett_chance.protokollieren(daten, base)} Rennen")
    except Exception as e:                                 # die Schattenversion darf die Karte nie verhindern
        print(f"Wett-Chance (Schatten) nicht geschrieben: {e}")


def festkurse_uebernehmen(daten: dict, pfad: Path) -> set:
    """Festkurse/Toto (x["fk"]) je Rennen und Startnummer aus gespeicherten Kartendaten in neue übernehmen, samt
    festkurse_stand und festkurse_bahnen. Rückgabe: race_ids, in denen ein Festkurs Sieg übernommen wurde."""
    pfad = Path(pfad)
    if not daten_vorhanden(pfad):
        print(f"Festkurse behalten: keine gespeicherte Karte {pfad.name} – Festkurse werden neu geholt.")
        return set()
    alt = daten_lesen(pfad)
    alt_r, mit = alt.get("races") or {}, set()
    n = 0
    for rid, r in (daten.get("races") or {}).items():
        fk = {x.get("no"): x.get("fk") for x in (alt_r.get(rid) or {}).get("runners") or [] if x.get("fk")}
        for x in r.get("runners") or []:
            if x.get("no") in fk:
                x["fk"] = fk[x["no"]]
                n += 1
                if (fk[x["no"]] or {}).get("sieg") is not None:
                    mit.add(rid)
    for k in ("festkurse_stand", "festkurse_bahnen"):
        if alt.get(k) is not None:
            daten[k] = alt[k]
    print(f"Festkurse behalten: {n} Starter in {len(mit)} Rennen aus {pfad.name} (Stand {alt.get('festkurse_stand', '?')})")
    return mit


def daten_schreiben(sp: Path, daten: dict) -> bool:
    """Kartendaten nur noch gzip-komprimiert (…_daten.json.gz, rund 1/3 der Größe; seit 12/2026 ohne die
    unkomprimierte …_daten.json, um Drive-Speicher zu sparen). Die Aufgabe „Racecard-Durchgang“ lädt über das
    Drive-Tool höchstens 10 MB. Geschrieben wird nur, wenn sich der Inhalt geändert hat (jede neue Fassung kostet in
    Drive zusätzlich eine gespeicherte Version). Rückgabe: geschrieben?"""
    import gzip
    text = json.dumps(daten, ensure_ascii=False, separators=(",", ":"))
    gz = daten_gz(sp)
    if gz.exists():
        try:
            with gzip.open(gz, "rt", encoding="utf-8") as f:
                if f.read() == text:
                    return False
        except (OSError, EOFError, zlib.error, ValueError):
            pass
    gz.parent.mkdir(parents=True, exist_ok=True)
    tmp = gz.with_name(gz.name + ".tmp")        # erst vollständig schreiben, dann ersetzen: nie eine halbe .gz
    try:
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
            f.write(text)
        with gzip.open(tmp, "rt", encoding="utf-8") as f:     # Prüfsumme sofort kontrollieren
            if f.read() != text:
                raise OSError(f"{tmp.name}: Kontrolllesen weicht ab")
        os.replace(tmp, gz)
    finally:
        tmp.unlink(missing_ok=True)
    return True


def daten_pfad(out: Path) -> Path:
    """Name der Kartendaten neben der HTML-Datei: racecard_JJJJMMTT_daten.json (gespeichert wird …_daten.json.gz,
    siehe daten_gz; lesen mit daten_lesen, das auch ältere unkomprimierte Dateien findet)."""
    return Path(out).with_name(Path(out).stem + "_daten.json")


def daten_gz(sp: Path) -> Path:
    """Komprimierte Kartendaten zu daten_pfad: …_daten.json.gz."""
    return Path(sp).with_name(Path(sp).name + ".gz") if not str(sp).endswith(".gz") else Path(sp)


def daten_vorhanden(sp: Path) -> bool:
    """Gibt es Kartendaten (…_daten.json.gz oder ältere …_daten.json)?"""
    return daten_gz(sp).exists() or Path(sp).exists()


def daten_lesen(sp: Path) -> dict:
    """Kartendaten lesen: …_daten.json.gz, sonst (ältere Tage) …_daten.json (Lesen: karte.laden)."""
    import karte
    gz = daten_gz(sp)
    return karte.laden(gz if gz.exists() else Path(sp))


KARTE_HTML_TAGE = 7    # Karten-HTML älterer Tage löschen (karten_aufraeumen); die Kartendaten (.gz) bleiben


def karten_aufraeumen(ordner: Path, heute, tage: int = KARTE_HTML_TAGE) -> list[str]:
    """Karten-HTML (racecard_JJJJMMTT.html) löschen, die älter als `tage` Tage sind und deren Kartendaten noch da
    sind (daraus lässt sich die Karte jederzeit neu erzeugen: durchgang.py markieren). Rückgabe: gelöschte Namen."""
    import re
    grenze = (pd.Timestamp(heute) - pd.Timedelta(days=tage)).strftime("%Y%m%d")
    weg = []
    for f in sorted(Path(ordner).glob("racecard_*.html")):
        m = re.fullmatch(r"racecard_(\d{8})\.html", f.name)
        if m and m.group(1) < grenze and daten_vorhanden(daten_pfad(f)):
            try:
                f.unlink()
                weg.append(f.name)
            except OSError:
                pass
    return weg


CLAUDE_BLIND = False   # racecard_JJJJMMTT_claude.json (blinde Datei für den alten Skill rennkarten-durchgang) schreiben;
#                        seit 11/2026 aus – der Durchgang liest die Kartendaten.
MARKT_DATEI = False    # racecard_JJJJMMTT_markt.json schreiben; seit 12/2026 aus – Prognose und Konsens stehen in den
#                        Kartendaten (tipp_auswertung und H5 lesen sie dort)


def _ausgeben(daten: dict, out: Path, claude: bool = True) -> None:
    """HTML und (mit claude=True) die beiden Claude-JSONs schreiben. Die HTML bekommt die Urteile der Durchgänge des
    Tages (durchgang_JJJJMMTT_*.json im selben Ordner); Kartendaten und Claude-JSONs bleiben ohne sie."""
    import durchgang
    seite = html(durchgang.mit_durchgaengen(daten, out.parent))
    if out.exists() and out.read_text(encoding="utf-8") == seite:   # unverändert: keine neue Drive-Version
        print(f"Race Card unverändert: {out}")
    else:
        out.write_text(seite, encoding="utf-8")
        print(f"Race Card gespeichert: {out}  ({daten['history']['runs']} historische Läufe, "
              f"davon {daten['history']['tracked']} mit Tracking)")
    if claude and (MARKT_DATEI or CLAUDE_BLIND):          # Marktdatei / blinde Datei nur noch auf Wunsch
        import claude_export
        cj = claude_export.schreiben(daten, out.with_name(out.stem + "_claude.json"), blind=CLAUDE_BLIND)
        if CLAUDE_BLIND:
            print(f"Claude-Version (blind): {cj}  ({cj.stat().st_size / 1e6:.1f} MB)")
        print(f"Claude-Version (Markt): {claude_export.markt_pfad(cj) if CLAUDE_BLIND else cj}")


def nichtstarter_nachtragen(daten: dict, runners_heute: pd.DataFrame) -> list[str]:
    """Starter, die laut aktuellem PMU-Programm inzwischen Nichtstarter sind, als nr markieren und die
    Modell-Siegchancen der übrigen im Rennen wieder auf 100 % bringen. Rückgabe: Liste „Bahn C3 Nr. 5 Name“."""
    if runners_heute is None or runners_heute.empty:
        return []
    st = runners_heute.get("status", pd.Series("", index=runners_heute.index)).astype("string").str.upper().fillna("")
    inc = runners_heute.get("incident", pd.Series("", index=runners_heute.index)).astype("string").str.upper().fillna("")
    nr = runners_heute[(st == "NON_PARTANT") | (inc == "NON_PARTANT")]
    weg = {(str(r), int(n)) for r, n in zip(nr["race_id"], nr["saddle_no"]) if pd.notna(n)}
    neu = []
    for rid, r in (daten.get("races") or {}).items():
        geaendert = False
        for x in r.get("runners") or []:
            if not x.get("nr") and (str(rid), int(x.get("no") or 0)) in weg:
                x["nr"] = True
                geaendert = True
                neu.append(f"{r.get('course')} C{r.get('race_no')} Nr. {x.get('no')} {x.get('horse')}")
        if geaendert:                                     # Siegchancen der verbleibenden Starter neu normieren
            bleiben = [x for x in r["runners"] if not x.get("nr") and (x.get("power") or {}).get("sieg") is not None]
            summe = sum(x["power"]["sieg"] for x in bleiben)
            for x in bleiben:
                x["power"]["sieg"] = round(x["power"]["sieg"] / summe, 3) if summe else x["power"]["sieg"]
            sch = [x for x in bleiben if x["power"].get("sieg_schatten") is not None]
            s_sch = sum(x["power"]["sieg_schatten"] for x in sch)
            for x in sch:                                  # Schattenversion (Prognose-Schicht) ebenso
                x["power"]["sieg_schatten"] = round(x["power"]["sieg_schatten"] / s_sch, 4) if s_sch else None
    return neu


def _kurse(daten: dict) -> str:
    """Alle Festkurse/Toto der Karte als Text (zum Vergleich vor/nach dem Holen)."""
    return json.dumps({rid: [(x.get("no"), x.get("fk")) for x in r.get("runners") or []]
                       for rid, r in (daten.get("races") or {}).items()}, sort_keys=True, default=str)


def festkurse_aktualisieren(base: Path, tag=None, out: Path | None = None, *, festkurse=True,
                            nur_fehlende: bool = True, nichtstarter: bool = True, claude: bool = True,
                            durchgang: bool = True) -> Path:
    """Schneller zweiter Lauf: die von run() gespeicherten Kartendaten (racecard_JJJJMMTT_daten.json) laden, nur die
    Festkurse/Toto von Wettstar holen (festkurse: True, fertige Tabelle aus wettstar.festkurse, Pfad zur CSV aus
    dem Wettstar-Notebook oder False). nur_fehlende=True (Vorgabe): Rennen, die schon Festkurse Sieg haben, bleiben
    wie sie sind; geholt und ergänzt werden alle übrigen – auch solche, die bisher nur den Toto zeigen (z. B. die
    spätere Veranstaltung oder spätere Rennen, die morgens noch keine Festkurse hatten). nur_fehlende=False: alle
    Kurse neu holen und überschreiben. Mit
    nichtstarter=True neue Nichtstarter aus dem PMU-Programm übernehmen, Value-Protokoll (Festkurs) nachziehen und
    HTML sowie die Claude-JSONs neu schreiben – ohne Historie, Kennzahlen und Modell neu zu rechnen.
    durchgang=True: danach die Aufgabe „Racecard-Durchgang“ (Claude-Tipps) für Rennen mit neuen Festkursen per
    API-Trigger starten (tagesablauf.durchgang_nach_festkursen; Schlüssel DURCHGANG_TOKEN, sonst nur Meldung)."""
    base = Path(base)
    tag = pd.to_datetime(tag).date() if tag else pmu.heute()
    out = Path(out) if out else base / "racecards" / f"racecard_{tag:%Y%m%d}.html"
    sp = daten_pfad(out)
    if not daten_vorhanden(sp):
        raise FileNotFoundError(f"Keine gespeicherten Kartendaten {daten_gz(sp)} – zuerst racecard.run(BASE) für {tag}.")
    daten = daten_lesen(sp)
    print(f"Kartendaten geladen: {sp} (erstellt {daten.get('generated', '?')})")
    if nichtstarter:
        try:
            _, ru = programm(tag)
            neu = nichtstarter_nachtragen(daten, ru)
            print(f"Nichtstarter neu: {len(neu)}" + (f" – {'; '.join(neu)}" if neu else ""))
        except Exception as e:
            print(f"Nichtstarter nicht geprüft ({e})")
    jetzt = datetime.now(pmu.PARIS).strftime("%H:%M")
    if festkurse is not False:
        import wettstar
        races = daten.get("races") or {}
        fertig = wettstar.rennen_mit_festkurs(daten) if nur_fehlende else set()
        offen = [k for k in races if k not in fertig]
        name = lambda k: f"{races[k].get('course')} C{races[k].get('race_no')}"
        if fertig:
            print(f"Festkurse schon da, bleiben: {', '.join(name(k) for k in races if k in fertig)}")
        if not offen:
            print("Alle Rennen haben schon Festkurse – nichts zu holen (neu holen: nur_fehlende=False).")
        else:
            print(f"Festkurse holen für: {', '.join(name(k) for k in offen)}")
            for k in offen:
                for x in races[k].get("runners") or []:
                    x.pop("fk", None)                      # alte Kurse (oder nur Toto) dieser Rennen weg, neu holen
            if not nur_fehlende:
                daten.pop("festkurse_bahnen", None)
            vorher = wettstar.rennen_mit_festkurs(daten)
            kurse_vorher = _kurse(daten)
            wettstar.anhaengen(daten, None if festkurse is True else festkurse, tag=tag,
                               rennen=offen if fertig else None)
            st = daten.setdefault("festkurse_bahnen", {})
            for k in wettstar.rennen_mit_festkurs(daten) - vorher:   # Bahnen mit neuen Kursen: Zeit dieses Laufs
                st.pop(races[k].get("course"), None)
            if _kurse(daten) != kurse_vorher:                # Stand nur bei neuen Kursen: sonst bliebe die Karte
                wettstar.stand_merken(daten, jetzt)          # gleich und muss nicht neu geschrieben werden
    merkzettel_anwenden(daten, merkzettel_laden(tag=tag))   # Merkzettel immer aktuell, auch nachträglich ergänzt
    tipps_setzen(daten)
    wett_chance_protokollieren(daten, base)
    if any((x.get("power") or {}).get("wert") is not None for r in daten["races"].values() for x in r["runners"]):
        try:
            import power_modell
            print(f"Value-Protokoll: {power_modell.protokollieren(daten, base)}")
        except Exception as e:
            print(f"Value-Protokoll nicht geschrieben: {e}")
    if daten_schreiben(sp, daten):
        print(f"Kartendaten gespeichert: {daten_gz(sp)}")
    else:
        print("Kartendaten unverändert – nicht neu geschrieben.")
    _ausgeben(daten, out, claude)
    if durchgang:                                        # Claude-Tipps für Rennen mit neuen Festkursen starten
        try:
            import tagesablauf
            neu = tagesablauf.durchgang_nach_festkursen(base, tag, daten)
            if neu:
                print(f"Durchgang gestartet für {len(neu)} Rennen.")
        except Exception as e:                           # darf die Karte nie verhindern
            print(f"Durchgang nicht ausgelöst: {type(e).__name__}: {e}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True, help="Ordner mit parquet/ (z. B. der Drive-Ordner)")
    ap.add_argument("--datum", default=None, help="JJJJ-MM-TT, Vorgabe: heute")
    ap.add_argument("--out", default=None)
    ap.add_argument("--alle-galopp", action="store_true", help="auch Hindernisrennen aufnehmen")
    a = ap.parse_args()
    run(Path(a.base), a.datum, a.out, nur_flach=not a.alle_galopp)

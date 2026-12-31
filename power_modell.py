"""Power-Modell: ein einmal trainiertes LightGBM-Modell sagt den Platzanteil jedes Starters voraus
(pos_perc = (Starter − Platz) / (Starter − 1), nicht im Ziel = 0). Die Race Card zeigt daraus „Power“ =
100 + 10 × z der Vorhersage im heutigen Feld (100 = Feldschnitt).

Merkmale entstehen für jedes Rennen nur aus Läufen VOR dem Renntag (merkmale). Dieselbe Funktion rechnet im Training
über die ganze Historie und in der Karte für die heutigen Starter – Training und Vorhersage passen so zusammen.
Bewusst nicht drin: heutige PMU-Prognose und heutige Quote (Power ist eine eigene, marktunabhängige Meinung).
Fehlende Werte bleiben NaN; LightGBM entscheidet je Baum selbst, wohin sie gehen.

Merkmale (Gruppen wie in der Karte):
  Rennen      Typ, Starter, Altersklasse, Distanz und Distanzgruppe, Bodengruppe, Tempo-Szenario (Anzahl Führende, Ø frühe
              Position des Feldes)
  Pferd       Alter, Geschlecht, €/Lauf 365 Tage, Gewicht, Rating (roh und bereinigt), Tage seit dem letzten Lauf, Läufe
              (gesamt und 365 Tage), letzter Lauf auf heutiger Boden- bzw. Distanzgruppe (Platzanteil, ARR heutiges Gewicht),
              RTR / ARR / TR / ΔL600 A / ΔB200 A wie die Kacheln, Duell-Rang (wie die Kachel), Startbox (Ø Platzanteil der
              Box auf der Konfiguration), Laufstil (Ø frühe Position der letzten 5 Läufe, auch relativ zum Feld)
  Vorlieben   schon gewonnen / platziert auf Kurs, Distanzgruppe, Bodengruppe; beste Distanz-/Bodengruppe des Pferdes
              (Platzanteil, €/Lauf, A/E Platz)
  Verbindung  Trainer, Jockey, Besitzer, Züchter: Score aus A/E Platz, Platzanteil und €/Lauf (365 Tage, je 100 = Schnitt)
  Abstammung  Vater, Muttervater: Score, €/Lauf+, Valeur der 3-Jährigen+, beste Distanz-/Bodengruppe (ohne 2-Jährige bei
              der Distanz)
  Form        letzte drei Läufe: Klasse (Ø Valeur, Rennstärke), Längen zurück, Platzanteil, gleicher Boden / gleiche
              Distanzgruppe wie heute, ARR und TR (heutiges Gewicht), Finish-Index, ±800, Weg m, Endquote (dazu Quotenrang
              und Marktchance), mit/gegen den Rennverlauf (+1 gegen, −1 mit, 0 neutral), Tage davor,
              Gegner-Score (wie liefen die Gegner danach gegen ihre Quote), direkter Vergleich mit heutigen Gegnern
  Karriere    Starts, Sieg- und Platzquote, €/Start über die ganze Laufbahn (PMU, Stand vor dem Rennen)
  Markt-Rating  Rating aus den Endquoten früherer Läufe, um die Stärke des damaligen Feldes bereinigt

Colab:
    import power_modell as pm
    pm.neuerungen_testen(BASE, neuerung="keine", bis="2026-12-20", issue=368, token=…)   # Neuerung gegen das Bezugsmodell
    erg = pm.trainieren(BASE)        # einmalig (~1 h): Merkmale, 1 Jahr Aufwärmen, Rest 60/20/20 lernen/validieren/testen
    erg = pm.trainieren(BASE, ab="2024-01-01")   # danach schnell: Merkmale aus BASE/modelle/merkmale.parquet,
                                                 # lernen/prüfen nur ab dem Datum (z. B. ab da, wo es Tracking gibt)
Die Race Card (racecard.run) lädt das Modell danach aus BASE/modelle/ und ersetzt den bisherigen Power-Wert.
"""
from __future__ import annotations

import bisect
import json
import re
import time
import warnings
from collections import Counter, deque
from pathlib import Path

import numpy as np
import pandas as pd

import bahn_orte
import bahn_profil
import kommentare as km
import prognose_basis as pb_prog
import racecard as rc
import rtr_arr
import timeform_ratings

MODELL_ORDNER = "modelle"
MODELL_DATEI = "power_modell.txt"
META_DATEI = "power_modell.json"
WERT_DATEI, WERT_META = "power_wert.txt", "power_wert.json"   # zweites Modell: A/E Platz gegen den Markt
MORGEN_ALT, MORGEN_META_ALT = "power_morgen.txt", "power_morgen.json"   # früheres Kombi-Modell (wird gelöscht)
WERT_PARAMS = dict(objective="binary", learning_rate=0.02, num_leaves=15, min_data_in_leaf=300, feature_fraction=0.7,
                   bagging_fraction=0.8, bagging_freq=1, lambda_l2=10.0, verbosity=-1)   # vorsichtig: kleines Signal
WERT_TOP = [0.20, 0.10, 0.05, 0.02]   # Rendite-Tabelle: oberste Anteile des Value-Faktors
WERT_GOLD = 0.10            # goldener Rahmen in der Karte: oberste 10 % des Faktors (Grenze aus der Validierung)
QUOTEN_STUFEN = [1, 3, 6, 10, 20, 1000]
GOLD_COTE_MAX = 10.0       # goldener Rahmen nur bis zu dieser Prognose-Cote: darüber verlor die Auswahl im Test klar
WARN_FAKTOR = 0.8           # Warnsignal (unterstes Fünftel), falls das Modell keine eigene Grenze gespeichert hat
QUOTE_BEREICH = (1.0, GOLD_COTE_MAX)  # Vorwärts-Test: Gold mit Prognose-Cote in diesem Bereich (im Test ≈ ausgeglichen)
PROTOKOLL = "auswertung/value_protokoll.csv"   # Vorwärts-Test: jede Karte schreibt ihre Value-Faktoren hierher
WERT_STUFEN = 5             # Prüfung: Starter nach vorhergesagtem Value-Faktor in so viele gleich große Gruppen
MERKMAL_DATEI = "merkmale.parquet"   # Zwischenspeicher der Merkmale (Bauen dauert ~30 min)
SCHLUESSEL_DATEI = "merkmale_schluessel.parquet"   # je Zeile des Zwischenspeichers: race_id, horse_id
MERKMAL_VERSION = 24                   # hochzählen, wenn merkmale() neue Spalten bekommt -> Zwischenspeicher wird neu gebaut
ZUSATZ_VERSION = 23         # Zwischenspeicher dieser Version fehlen nur die Spalten aus zusatz_merkmale(): werden nachgerüstet
# Merkmale, die zusätzlich relativ zum heutigen Feld eingehen: Rang im Feld (0..1) und Abstand zum Feldschnitt
RELATIV = ["rating_adj", "weight", "epr365", "rtr", "arr", "tr", "f1_pos", "f1_lb", "f1_pm", "f2_pos", "trainer_score",
           "jockey_score", "owner_score", "duel_score", "sire_score", "lgo_pos", "ldi_pos",
           "form5_pos", "form5_best", "form5_lb", "form5_arr", "runs", "age", "arr_best365", "trainer_30_score",
           "dam_score", "form5_ue", "formz_pos", "formz_arr", "formz_ue", "form_steig_pos", "form_steig_arr",
           "form_pos_hoeher", "abst_pass", "formz_pos_pmu", "formz_pos_vb", "hcp_spielraum", "going_pref",
           "gew_erlaubnis", "formz_pos_belag", "formz_arr_belag", "karr_starts", "karr_siegquote", "karr_platzquote",
           "formz30_pos", "formz30_arr", "formz365_pos", "formz365_arr", "markt_rating"]
# Segment-Modelle: lernen je Rennart nur die Korrektur zum gemeinsamen Modell (Ausgangswert = dessen Vorhersage)
SEGMENT_SPALTEN = ("racetype", "age_group", "belag")
SEGMENT_NAMEN = {"racetype": "Renntyp", "age_group": "Altersgruppe", "belag": "Belag"}
SEG_PARAMS = dict(learning_rate=0.02, num_leaves=15, min_data_in_leaf=200, feature_fraction=0.7, bagging_fraction=0.8,
                  bagging_freq=1, lambda_l2=10.0)
SEG_MIN_STARTER = 2000      # Segment-Modell erst ab so vielen Lern-Startern im Segment
SEG_MIN_GEWINN = 0.003      # Power: Segment-Modell nur, wenn die Rangkorrelation auf der Validierung so viel steigt
SEG_MIN_VERLUST = 0.0003    # Value: ... wenn der Verlust auf der Validierung relativ um so viel sinkt
RANG_STUFEN = 10            # Lern-Ziel für „rang“: Platzanteil in 11 Stufen (0 … 10)
RANG_GAIN = [round(2 ** (s / 2) - 1, 3) for s in range(RANG_STUFEN + 1)]   # Sieg zählt am meisten, ohne alles andere zu erdrücken
# Lern-Ziel für „vorn“: nur die Spitze zählt, hinten alles 0 (Rauschen der hinteren Plätze bleibt außen vor):
# Platzanteil ≥ 0,7 → 1, ≥ 0,8 → 2, ≥ 0,9 → 3, Sieg → 4
VORN_GRENZEN = (0.7, 0.8, 0.9)
VORN_GAIN = [0.0, 1.0, 3.0, 7.0, 15.0]
ARTEN = ("regression", "rang", "vorn", "sieg")
AUFWAERM_TAGE = 365         # erstes Jahr der Historie: nur Vorgeschichte für die Merkmale, nicht gelernt
ANTEILE = (0.6, 0.2, 0.2)   # übrige Renntage zeitlich: lernen / validieren (Abbruch, Modellwahl, Eichung) / testen (Bericht)
ROT_AB = 95                 # Power bis hier = rot (klar unter dem Feldschnitt)
FORM_N = 3                  # so viele letzte Läufe als eigene Merkmale
FORM_VERDICHTET = 5         # verdichtete Form (Ø, Bestwert, Streuung …) über so viele letzte Läufe
FORM_TREND_N = 6            # Formtrend: Steigung über so viele letzte Läufe (ab 3 Werten)
FORM_ZEIT_N = 10            # zeitgewichtete Form: höchstens so viele letzte Läufe …
FORM_HWZ = 90               # … mit Gewicht 0,5 ^ (Tage / FORM_HWZ)
FORM_HWZ_WEITERE = {30: 10, 365: 20}   # dazu dieselbe Form mit anderer Halbwertszeit (Tage: höchstens so viele letzte Läufe)
FORM_ZEIT_K = 1.0           # … und zum Ausgangswert hin geschrumpft wie mit so vielen Läufen von heute
LAYOUT_K = 3               # Layout-/Richtungs-Vorliebe des Pferdes zum eigenen Ø geschrumpft wie mit so vielen Läufen
JK_PFERD_K = 2             # Jockey × Pferd: Bilanz mit / ohne diesen Jockey zum Ø des Pferdes geschrumpft (wie 2 Läufe)
FORM_ZEIT_PRIOR = {"pos": 0.5, "ue": 0.0}   # Ausgangswerte (Pos: Feldmitte, über Erwartung: 0); ARR ungeschrumpft
KARR_K = 5                  # Sieg-/Platzquote der Karriere zum Schnitt geschrumpft wie mit so vielen Starts …
KARR_PRIOR = {"sieg": 0.10, "platz": 0.48}   # … Schnitt aller Starter (PMU „places“ = Preisgeldränge ohne Siege)
MARKT_RATING_HWZ = 180      # Markt-Rating: Gewicht früherer Läufe 0,5 ^ (Tage / …)
MARKT_RATING_K = 1.0        # … und zur 0 (Feldschnitt) geschrumpft wie mit so vielen Läufen von heute
FORM_TOP = 0.75             # „Spitzenlauf“: Pos ab hier
ABST_STAND_MIN = 2000       # Abstammungs-Passung: Monatsstand erst ab so vielen Läufen davor
FORM_KLASSE_TOL = 0.2       # Form in gleicher/höherer Klasse: Preisgeld (log) höchstens so viel unter heute
VERB_TAGE = 365             # Verbindungen: Fenster
KURZ_TAGE = 30              # Stallform / Jockeyform: kurzes Fenster
PAUSE_LANG = 180            # lange Pause (Verletzung, Winter, 2- zu 3-jährig)
PAUSE_MAX_STARTS = 10       # Starts nach Pause: höchstens so viele gezählt
PAUSE_TAGE = 60             # ab so vielen Tagen ohne Start gilt ein Lauf als „nach Pause“
VERB_K = 10                 # Verbindungs-Score zur 100 hin geschrumpft wie mit so vielen Läufen bei 100
ABST_K = 20                 # dasselbe für Vater/Muttervater
ABST_MIN = 30               # beste Gruppe von Vater/Muttervater erst ab so vielen Läufen in der Gruppe
VB_MIN = 300               # Verlauf-Korrektur der Form erst, wenn die Klasse (gegen/mit/neutral) so viele Läufe hat
WECHSEL_MAX_LAEUFE, WECHSEL_MAX_TAGE = 10, 730   # Trainer-/Besitzerwechsel: Läufe bzw. Tage seitdem, gedeckelt
BAHN_K = 30                # Vorne-Vorteil der Konfiguration zur 0 hin geschrumpft wie mit so vielen Läufen
ENDSPURT_MIN = 100          # Endspurt-Gewicht der Konfiguration erst ab so vielen Läufen mit ΔL600 A
BOX_K = 30                 # box_dev: Box-Schnitt zur Feldmitte hin geschrumpft wie mit so vielen Läufen
GOING_PREF_N, GOING_PREF_MIN = 3, 3   # Penetrometer-Vorliebe: Ø der besten so vielen Läufe, ab so vielen mit Wert
GOING_PREF_K = 3            # ... zur 0 hin geschrumpft wie mit so vielen Läufen mehr
GOING_PREF_ABST_MIN = 10   # ... für Vater/Muttervater ab so vielen Spitzenläufen (Pos ≥ FORM_TOP) der Nachkommen
VERLAUF_MIN_VORHER = 200   # Rennverlauf (zeitlich): Klassengrenzen erst ab so vielen früheren Rennen
PFERD_MIN = 2               # beste Gruppe des Pferdes erst ab so vielen Läufen in der Gruppe
KATEGORISCH = ["racetype", "going", "dist_group", "age_group", "sex", "f1_typ", "f2_typ", "f3_typ"]
# Altersklasse (conditions_age) -> Altersgruppe des Rennens; nicht aufgeführte Werte über die Alter im Feld
ALTERSGRUPPE = {"DEUX_ANS": "2yo", "TROIS_ANS": "3yo", "TROIS_ANS_ET_PLUS": "3yo+", "TROIS_QUATRE_CINQ_ANS": "3yo+",
                "QUATRE_ANS": "4yo+", "QUATRE_ANS_ET_PLUS": "4yo+", "QUATRE_CINQ_ANS": "4yo+", "CINQ_ANS_ET_PLUS": "4yo+"}
LGB_PARAMS = dict(objective="regression", learning_rate=0.03, num_leaves=63, min_data_in_leaf=50, bagging_fraction=0.8,
                  bagging_freq=1, feature_fraction=0.8, lambda_l2=1.0, verbosity=-1)
LGB_RUNDEN = 3000           # höchstens so viele Bäume; Abbruch, wenn sich die Prüfung 100 Runden nicht verbessert
ENSEMBLE_SEEDS = 5          # so viele LightGBM-Läufe mit verschiedenen Seeds je Lern-Ziel, Vorhersage = Mittel
# Sieg-Modell: diese Varianten (Lern-Ziel, Blätter je Baum) treten auf der Validierung gegeneinander an (Log-Loss der
# Power-Mischung); die erste ist der frühere Stand. „top3“ lernt auch aus Platz 2 und 3 (einlauf_ziel)
SIEG_VARIANTEN = [("sieg", 63), ("sieg", 31), ("sieg", 15), ("top3", 31), ("top3", 15)]
SIEG_VARIANTEN_SEEDS = 2    # ... je Variante so viele Läufe, damit nicht der Zufall eines Laufs entscheidet
EINLAUF_GEWICHTE = (1.0, 0.5, 0.25)   # „top3“: Gewicht der Entscheidung um Platz 1, 2, 3 (hinten mehr Rauschen)
# Merkmalsgruppen der Version 24 (Präfixe), zum Weglassen mit trainieren(…, ohne=…); im Bezugsmodell sind sie enthalten
NEUE_MERKMALE = {"Karriere": ["karr_"], "Halbwertszeiten 30/365": ["formz30_", "formz365_", "formz_trend"],
                 "Markt-Rating": ["markt_rating"]}
# Gegner-Merkmale (geg_, #370): wie stark die Gegner im Feld sind, je Rating; abgeschaltet, bis trainieren(gegner=True)
GEGNER_RATINGS = ("markt_rating", "formz30_arr", "rtr")
LB_PER_KG = timeform_ratings.LB_PER_KG
REF_KG = timeform_ratings.REF_WEIGHT_KG

# Gruppen für die Treiber im Tooltip der Karte (Präfix der Merkmale -> Anzeige)
GRUPPEN = [("f1_", "letzter Lauf"), ("f2_", "vorletzter Lauf"), ("f3_", "Lauf davor"), ("trainer_", "Trainer"),
           ("jockey_", "Jockey"), ("owner_", "Besitzer"), ("breeder_", "Züchter"), ("sire_", "Vater"),
           ("dam_sire_", "Muttervater"), ("arr", "ARR"), ("tr", "TR"), ("rtr", "RTR"), ("dl600", "ΔL600 A"),
           ("db200", "ΔB200 A"), ("duel", "Duell"), ("box", "Startbox"), ("early", "Laufstil"), ("pace", "Tempo-Szenario"),
           ("form5_", "Form letzte 5"), ("formz_", "Form zeitgewichtet"), ("formz30_", "Form zeitgewichtet"),
           ("formz365_", "Form zeitgewichtet"), ("formz_trend", "Formtrend"), ("karr_", "Karriere"),
           ("markt_rating", "Markt-Rating (frühere Endquoten)"), ("geg_", "Gegner im Feld"), ("form_steig", "Formtrend"),
           ("verlauf5", "Rennverlauf"), ("form5_pos_gegen", "Rennverlauf"), ("form5_pos_mit", "Rennverlauf"),
           ("formz_pos_vb", "Form zeitgewichtet (Verlauf bereinigt)"), ("formz_pos_belag", "Form auf heutigem Belag"),
           ("formz_arr_belag", "Form auf heutigem Belag"), ("formz_belag_n", "Form auf heutigem Belag"),
           ("anteil_belag5", "Form auf heutigem Belag"), ("tage_seit_belag", "Form auf heutigem Belag"),
           ("belag_diff", "Belag-Spezialist (PSF/Gras)"),
           ("laeufe_seit_trainer", "Trainerwechsel"), ("tage_seit_trainer", "Trainerwechsel"),
           ("trainer_sprung", "Trainerwechsel"), ("form_neuer_trainer", "Trainerwechsel"),
           ("chg_owner", "Besitzerwechsel"), ("laeufe_seit_besitzer", "Besitzerwechsel"),
           ("tage_seit_besitzer", "Besitzerwechsel"), ("besitzer_", "Besitzerwechsel"),
           ("form5_klasse", "Klasse der letzten Läufe"), ("form5_preis", "Klasse der letzten Läufe"),
           ("formz_klasse", "Klasse der letzten Läufe"), ("formz_preis", "Klasse der letzten Läufe"),
           ("chg_prize", "Klassenwechsel"), ("chg_class", "Klassenwechsel"), ("chg_weight", "Gewichtswechsel"),
           ("chg_dist", "Distanzwechsel"), ("chg_rating", "Rating seit letztem Lauf"), ("chg_jockey", "Jockeywechsel"),
           ("chg_trainer", "Trainerwechsel"),
           ("form_best3", "Formtrend"), ("form_pos_hoeher", "Form in gleicher/höherer Klasse"), ("season", "Jahreszeit"), ("feld_aelter", "Erfahrung im Feld"),
           ("feld_erfahrener", "Erfahrung im Feld"), ("chg_", "Wechsel zum letzten Lauf"),
           ("kennt_jockey", "Jockey kennt Pferd"), ("jockey_pferd", "Jockey kennt Pferd"),
           ("jockey_rueckkehr", "Jockey kennt Pferd"), ("jockey_kurs", "Jockey auf der Bahn"),
           ("trainer_alter", "Trainer mit dem Alter"), ("trainerwechsel5", "Trainerwechsel"),
           ("dam_", "Mutter (Geschwister)"), ("hcp_", "Handicap-Marke"), ("starts_nach_pause", "Starts nach Pause"),
           ("letzte_pause", "Starts nach Pause"),
           ("erst_wallach", "erstmals Wallach"), ("arr_best", "Bestform ARR"), ("blink", "Scheuklappen"),
           ("race_prize", "Preisgeld des Rennens"), ("gew_erlaubnis", "Gewichtserlaubnis"),
           ("hcp_spielraum", "Handicap-Spielraum"), ("arr_neue_best", "Bestform ARR"),
           ("stute_gegen", "Geschlecht im Feld"), ("feld_anteil_maennlich", "Geschlecht im Feld"),
           ("jockey_ritte_meeting", "Meeting"), ("trainer_starter_meeting", "Meeting"),
           ("trainer_reise", "Reise des Trainers"), ("stall_", "Stallgefährten"), ("box_stil", "Startbox × Laufstil"),
           ("going_pref", "Boden-Vorliebe (Penetrometer)"), ("going_pass", "Boden-Passung (Penetrometer)"),
           ("going_value", "Penetrometer heute"), ("sire_going_pass", "Vater: Boden-Passung"),
           ("dam_sire_going_pass", "Muttervater: Boden-Passung"), ("vmax_", "Höchsttempo"),
           ("bahn_", "Bahn-Eigenschaften"), ("bahn_layout", "Bahn-Layout"), ("bahn_gerade_stufe", "Bahn-Layout"),
           ("bahn_rechts", "Laufrichtung"), ("layout_", "Pferd: Bahn-Layout"), ("richtung_", "Pferd: Laufrichtung"),
           ("jockey_layout", "Jockey: Bahn-Layout"), ("jockey_richtung", "Jockey: Laufrichtung"),
           ("jockey_feld", "Jockey: Feldgröße"), ("stil_x_vorne", "Laufstil × Vorne-Vorteil der Bahn"),
           ("endspeed_x_", "Endspeed × Bahn"), ("box_x_groesse", "Startbox × Bahngröße"), ("trk_wert", "Tracking-Wert"), ("m_", "Morgenquote"), ("abst_", "Abstammungs-Passung"),
           ("cgd_", "Bilanz Kurs/Boden/Distanz (CGD)"), ("erst_", "erstmals Kurs/Boden/Distanz/Belag"), ("feld_val", "Klasse des Feldes"),
           ("lgo_", "letzter Lauf auf heutigem Boden"), ("ldi_", "letzter Lauf auf heutiger Distanz"),
           ("won_", "Sieg-Vorlieben"), ("placed_", "Platz-Vorlieben"), ("best_", "beste Gruppe Pferd"),
           ("rating", "Rating"), ("weight", "Gewicht"), ("epr365", "€/Lauf 365"), ("days", "Tage seit Lauf"),
           ("runs", "Läufe"), ("age_group", "Altersgruppe"), ("age", "Alter"), ("sex", "Geschlecht"), ("draw", "Startbox")]


# --------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------
def _spalte(h: pd.DataFrame, c: str, standard=np.nan) -> pd.Series:
    return h[c] if c in h else pd.Series(standard, index=h.index)


def _zahl(h: pd.DataFrame, c: str) -> np.ndarray:
    return pd.to_numeric(_spalte(h, c), errors="coerce").to_numpy(dtype=float, copy=True)


def _text(h: pd.DataFrame, c: str) -> np.ndarray:
    return _spalte(h, c, None).astype(object).where(_spalte(h, c, None).notna(), None).to_numpy()


def renntyp3(t) -> str | None:
    """Renntyp für das Modell in vier Gruppen: alles mit „Handicap“ -> Handicap (auch Handicap Categorie Divise,
    Handicap A Reclamer), Claimer -> Claimer, Gruppe 1–3 und Listed -> Blacktype, alles andere (Conditions,
    International, Accaf …) -> Conditions; innerhalb der Gruppen trennt das Preisgeld die Klasse."""
    if t is None or (isinstance(t, float) and np.isnan(t)):
        return None
    t = str(t).strip().lower()
    if not t or t == "inconnu":
        return None
    if "handicap" in t:
        return "Handicap"
    if "claim" in t or "reclam" in t:
        return "Claimer"
    if re.search(r"\b(group|groupe|listed|liste)\b", t):
        return "Blacktype"
    return "Conditions"


def altersgruppe(klasse, alter_min=np.nan, alter_max=np.nan) -> str | None:
    """Altersgruppe des Rennens (2yo, 3yo, 3yo+, 4yo+) aus der Altersklasse, sonst aus den Altern im Feld."""
    g = ALTERSGRUPPE.get(str(klasse).strip().upper()) if klasse is not None else None
    if g is not None or np.isnan(alter_min):
        return g
    if alter_min >= 4:
        return "4yo+"
    if alter_max <= alter_min:
        return {2: "2yo", 3: "3yo"}.get(int(alter_min))
    return "3yo+"


def _going_w(a, b) -> float:
    return rc.going_gewicht(a, b) if a is not None and b is not None else 1.0


SCORE_EXP_MIN = 0.05        # A/E-Teil eines Scores erst ab so viel erwarteten Plätzen (≈ ein Lauf mit kleiner Chance)


def _score(placed, exp, rp, lp, n, g_rp, g_lp) -> float:
    """Score aus A/E Platz, Platzanteil und €/Lauf (log), je 100 = Schnitt; Mittel der vorhandenen Teile."""
    teile = []
    if exp > SCORE_EXP_MIN:                  # rollende Fenster: Rundungsreste nahe 0 nicht als Erwartung werten
        teile.append(100 * placed / exp)
    if n and g_rp:
        teile.append(100 * (rp / n) / g_rp)
    if n and g_lp:
        teile.append(100 * (lp / n) / g_lp)
    return float(np.mean(teile)) if teile else np.nan


def _verlauf(h: pd.DataFrame) -> np.ndarray:
    """Rennverlauf je Starter als Zahl: +1 gegen den Verlauf gelaufen, −1 mit dem Verlauf, 0 neutral, sonst NaN.
    Zeitlich sauber (verlauf_zeitlich): Norm je Bahn/Distanz und Klassengrenzen nur aus Rennen vor dem jeweiligen
    Renntag – im Training und auf der Karte gleich. Fehlen die nötigen Spalten, bleibt alles NaN."""
    try:
        vp = verlauf_zeitlich(h)
    except (KeyError, ValueError):
        vp = np.full(len(h), None, dtype=object)
    return np.array([{"gegen": 1.0, "mit": -1.0, "neutral": 0.0}.get(v, np.nan) for v in vp], dtype=float)


def verlauf_zeitlich(h: pd.DataFrame) -> np.ndarray:
    """Wie racecard.rennverlauf, aber ohne Blick in die Zukunft: Je Rennen Ø frühe Position der ersten drei minus Ø des
    Feldes; die Norm (Bahn + Distanz, sonst Bahn + Distanzgruppe, sonst alle) und die Grenzen „vorne/hinten
    begünstigt“ (VERLAUF_ANTEIL) kommen nur aus Rennen vor dem Renntag. Rückgabe je Zeile von h: 'gegen' / 'mit' /
    'neutral' / None (in der Reihenfolge von h)."""
    d = h.reset_index(drop=True)
    if "dist_bucket" not in d:
        d = d.assign(dist_bucket=pd.to_numeric(d["distance_m"], errors="coerce").map(rc.dist_bucket))
    datum = pd.to_datetime(d["date"])
    t = d[d["early_pct"].notna() & d["finish_pos"].notna()]
    g = t.groupby("race_id")
    r = pd.DataFrame({"n": g.size(), "feld": g["early_pct"].mean(),
                      "top3": t[t["finish_pos"] <= 3].groupby("race_id")["early_pct"].mean()})
    r = r[r["n"] >= rc.VERLAUF_MIN_STARTER].dropna()
    out = np.full(len(d), None, dtype=object)
    if r.empty:
        return out
    r["verlauf"] = r["top3"] - r["feld"]
    info = d.assign(_d=datum).drop_duplicates("race_id").set_index("race_id")[["course_key", "distance_m", "dist_bucket", "_d"]]
    r = r.join(info).reset_index().sort_values("_d", kind="stable")

    def vorher(keys):                    # Summe und Zahl der Rennen derselben Gruppe an früheren Tagen
        a = r.groupby(keys + ["_d"], dropna=False)["verlauf"].agg(["sum", "count"])
        c = a.groupby(level=list(range(len(keys))), dropna=False).cumsum() - a if keys else a.cumsum() - a
        return r.join(c.rename(columns={"sum": "s", "count": "k"}), on=keys + ["_d"])[["s", "k"]].to_numpy(dtype=float)
    s1, s2 = vorher(["course_key", "distance_m"]), vorher(["course_key", "dist_bucket"])
    s0 = vorher([])
    m0 = np.divide(s0[:, 0], s0[:, 1], out=np.full(len(r), np.nan), where=s0[:, 1] > 0)
    norm = np.where(s1[:, 1] >= rc.VERLAUF_MIN_RENNEN, s1[:, 0] / np.maximum(s1[:, 1], 1),
                    np.where(s2[:, 1] >= rc.VERLAUF_MIN_RENNEN, s2[:, 0] / np.maximum(s2[:, 1], 1), m0))
    rel = r["verlauf"].to_numpy() - norm
    # Grenzen je Tag aus allen früheren Rennen: Quantile von (verlauf − Ø verlauf)
    v_all, d_all = r["verlauf"].to_numpy(), r["_d"].to_numpy()
    tage = np.unique(d_all)
    lo_t, hi_t = np.full(len(tage), np.nan), np.full(len(tage), np.nan)
    for k, tg in enumerate(tage):
        vor = v_all[d_all < tg]
        if len(vor) >= VERLAUF_MIN_VORHER:
            q = np.quantile(vor - vor.mean(), [rc.VERLAUF_ANTEIL, 1 - rc.VERLAUF_ANTEIL])
            lo_t[k], hi_t[k] = q
    k_ = np.searchsorted(tage, d_all)
    lo, hi = lo_t[k_], hi_t[k_]
    ok = np.isfinite(rel) & np.isfinite(lo)
    kl = np.where(~ok, None, np.where(rel <= lo, "vorne", np.where(rel >= hi, "hinten", "neutral")))
    kl_rennen = dict(zip(r["race_id"], kl))
    k_zeile = d["race_id"].map(kl_rennen).to_numpy(dtype=object)
    ep = pd.to_numeric(d["early_pct"], errors="coerce").to_numpy(dtype=float)
    vorne, hinten = ep <= rc.VERLAUF_VORNE, ep >= rc.VERLAUF_HINTEN
    for i in range(len(d)):
        kk = k_zeile[i]
        if kk is None or (isinstance(kk, float) and np.isnan(kk)) or np.isnan(ep[i]):
            continue
        if (kk == "vorne" and hinten[i]) or (kk == "hinten" and vorne[i]):
            out[i] = "gegen"
        elif (kk == "vorne" and vorne[i]) or (kk == "hinten" and hinten[i]):
            out[i] = "mit"
        else:
            out[i] = "neutral"
    return out


def _verlauf_korrektur(tag: np.ndarray, vlf: np.ndarray, rp0: np.ndarray, hm: np.ndarray):
    """Korrektur der Platzierung für die Verlaufs-bereinigte Form, laufend nur aus früheren Tagen: je Klasse
    (gegen / mit / neutral) Ø Pos+ aller Läufe minus Ø Pos+ der Klasse (gegen den Verlauf → Zuschlag).
    Rückgabe: sortierte Tage und je Tag (Stand inkl. dieses Tages) die Korrektur [gegen, mit, neutral]."""
    m = np.isfinite(vlf) & np.isfinite(rp0) & ~hm
    if not m.any():
        return np.array([]), np.zeros((0, 3))
    d = pd.DataFrame({"t": tag[m], "v": vlf[m], "y": rp0[m]})
    tage = np.sort(d["t"].unique())
    kum = {}
    for name, wert in (("gegen", 1.0), ("mit", -1.0), ("neutral", 0.0)):
        a = d[d["v"] == wert].groupby("t")["y"].agg(["sum", "count"]).reindex(tage, fill_value=0).cumsum()
        kum[name] = a.to_numpy(dtype=float)
    alle = d.groupby("t")["y"].agg(["sum", "count"]).reindex(tage, fill_value=0).cumsum().to_numpy(dtype=float)
    mittel = np.divide(alle[:, 0], alle[:, 1], out=np.full(len(tage), np.nan), where=alle[:, 1] > 0)
    korr = np.zeros((len(tage), 3))
    for k, name in enumerate(("gegen", "mit", "neutral")):
        s_, n_ = kum[name][:, 0], kum[name][:, 1]
        mk = np.divide(s_, n_, out=np.full(len(tage), np.nan), where=n_ > 0)
        korr[:, k] = np.where(n_ >= VB_MIN, mittel - mk, 0.0)
    return tage, np.nan_to_num(korr)


def ziel(h: pd.DataFrame) -> pd.Series:
    """Abhängige Variable: Platzanteil, nicht im Ziel = 0; ohne Ergebnis oder Feld < 2: NaN."""
    n = pd.to_numeric(_spalte(h, "n_runners"), errors="coerce")
    rp = pd.to_numeric(_spalte(h, "rel_place"), errors="coerce").fillna(0.0)
    return rp.where(n > 1)


# --------------------------------------------------------------------------
# Merkmale
# --------------------------------------------------------------------------
def _steigung(y: np.ndarray) -> float:
    """Steigung je Lauf (Kleinste Quadrate), y neueste zuerst; > 0 = Werte steigen zu den jüngsten Läufen hin.
    Erst ab 3 gültigen Werten."""
    x = -np.arange(len(y), dtype=float)
    m = np.isfinite(y)
    if m.sum() < 3:
        return np.nan
    x, y = x[m], y[m]
    xc = x - x.mean()
    return float((xc * (y - y.mean())).sum() / (xc * xc).sum())


def _abst_zeitpunkt(h: pd.DataFrame, hm: np.ndarray, zm: np.ndarray, f_pos: np.ndarray, F: dict, log=print) -> None:
    """Abstammungs-Passung ohne Blick in die Zukunft: je Monat der Zielzeilen ein Stand der Abstammungsprofile
    (racecard.abstammung_profil) aus allen Läufen VOR dem Monatsersten. Damit für heute (alle vier Skalen) und für die
    letzten FORM_N Läufe (ohne Reife, racecard.ABST_PASS_LAUF); Wechsel = heute ohne Reife − letzter Lauf."""
    t0 = time.time()
    monat = h["date"].dt.to_period("M").to_numpy()
    ziel_pos = np.flatnonzero(zm)
    datum = h["date"].to_numpy()
    staende = 0
    for m in sorted(set(monat[ziel_pos])):
        drin = (datum < np.datetime64(m.start_time)) & ~hm
        if drin.sum() < ABST_STAND_MIN:
            continue
        stand = h[drin]
        prof = {r_: rc.abstammung_profil(stand, r_ + "_key") for r_ in rc.ABST_PASS_ROLLE}
        staende += 1
        ii = ziel_pos[monat[ziel_pos] == m]
        w = rc.abst_passung_werte(prof, h.iloc[ii])
        F["abst_pass"][ii] = w["pass"].to_numpy()
        for r_ in rc.ABST_PASS_ROLLE:
            F[f"abst_pass_{r_}"][ii] = w[f"pass_{r_}"].to_numpy()
        for d in rc.ABST_SKALEN:
            F[f"abst_pass_{d}"][ii] = w[f"pass_{d}"].to_numpy()
        heute_lauf = rc.abst_passung_werte(prof, h.iloc[ii], rc.ABST_PASS_LAUF)["pass"].to_numpy()
        for k in range(1, FORM_N + 1):
            jj = f_pos[ii, k - 1]
            ok = jj >= 0
            if ok.any():
                F[f"f{k}_abst_pass"][ii[ok]] = rc.abst_passung_werte(prof, h.iloc[jj[ok]], rc.ABST_PASS_LAUF)["pass"].to_numpy()
        F["abst_pass_wechsel"][ii] = heute_lauf - F["f1_abst_pass"][ii]
    log(f"  Abstammungs-Passung: {staende} Monatsstände, {time.time() - t0:.0f} s")


def _ordnen(h: pd.DataFrame, ziel_maske: pd.Series | None, heute: pd.Series | None) -> tuple:
    """Historie nach Datum/Rennen/Nummer sortiert, dazu Arrays in dieser Reihenfolge: Zielzeilen und heutige Zeilen;
    außerdem extern und ziel_maske als Serien mit dem ursprünglichen Index."""
    h = h.copy()
    h["date"] = pd.to_datetime(h["date"])
    heute = (heute.reindex(h.index).fillna(False).astype(bool) if heute is not None
             else pd.Series(False, index=h.index))
    extern = _spalte(h, "extern", False).eq(True)            # externe Läufe (PMH/Ausland): nur Vorgeschichte
    ziel_maske = (ziel_maske.reindex(h.index).fillna(False).astype(bool) if ziel_maske is not None
                  else ~extern)
    h = h.sort_values(["date", "race_id", "saddle_no"], kind="stable")
    return h, ziel_maske.loc[h.index].to_numpy(), heute.loc[h.index].to_numpy(), extern, ziel_maske


def _markt_und_rang(odds: np.ndarray, rid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Endquote vergleichbar über Feldgrößen: Marktchance (1/Quote, im Rennen auf Summe 1 gebracht) und Quotenrang
    relativ (0 = Favorit … 1 = Außenseiter)."""
    inv = pd.Series(np.divide(1.0, odds, out=np.full(len(odds), np.nan), where=odds > 1))
    p_markt = (inv / inv.groupby(rid).transform("sum")).to_numpy(dtype=float)
    rang = inv.groupby(rid).rank(ascending=False, method="average")
    anz = inv.notna().groupby(rid).transform("sum")
    return p_markt, ((rang - 1) / (anz - 1)).where(anz > 1).to_numpy(dtype=float)


def _markt_rating(tag: np.ndarray, rid: np.ndarray, hid: np.ndarray, p_markt: np.ndarray,
                  hm: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Feldstärke-bereinigtes Rating aus früheren Endquoten, Stand vor dem Renntag. Ein Lauf zählt als
    ln(Marktchance) minus Rennmittel plus Ø Rating des damaligen Feldes – 10 % Chance gegen starke Gegner ist mehr wert
    als gegen schwache. Mittel der Läufe mit Zeitverfall (MARKT_RATING_HWZ), geschrumpft (MARKT_RATING_K).
    Nur Rennen mit Quote für alle Starter; heutige Zeilen gehen nie ein. Rückgabe: Rating (leer ohne Vorlauf) und
    Summe der Gewichte (wie viele „heutige“ Läufe dahinterstehen)."""
    n = len(tag)
    rating, gewicht = np.full(n, np.nan), np.zeros(n)
    stand: dict = {}                                       # Pferd -> (Mittel, Gewicht am Tag t, t)
    grenzen = np.r_[0, np.flatnonzero(np.diff(tag)) + 1, n] if n else np.array([0])
    for a, b in zip(grenzen[:-1], grenzen[1:]):            # Tag für Tag (tag ist sortiert)
        t = int(tag[a])
        for i in range(a, b):
            s = stand.get(hid[i])
            if s is not None:
                gewicht[i] = s[1] * 0.5 ** ((t - s[2]) / MARKT_RATING_HWZ)
                rating[i] = s[0] * gewicht[i] / (gewicht[i] + MARKT_RATING_K)
        rennen: dict = {}
        for i in range(a, b):
            if not hm[i]:
                rennen.setdefault(rid[i], []).append(i)
        for zeilen in rennen.values():
            ln_p = np.log(p_markt[zeilen])
            if len(zeilen) < 2 or not np.isfinite(ln_p).all():
                continue
            wert = ln_p - ln_p.mean() + np.nan_to_num(rating[zeilen]).mean()
            for i, w_ in zip(zeilen, wert):
                s = stand.get(hid[i])
                stand[hid[i]] = (((s[0] if s else 0.0) * gewicht[i] + w_) / (gewicht[i] + 1), gewicht[i] + 1, t)
    return rating, gewicht


def zusatz_merkmale(h: pd.DataFrame, ziel_maske: pd.Series | None = None, heute: pd.Series | None = None,
                    log=print) -> pd.DataFrame:
    """Merkmale ab Version 24, schnell (Minuten) und unabhängig von den übrigen, damit ein Zwischenspeicher der
    Version 23 ohne Neubau nachgerüstet werden kann. Aufruf und Rückgabe wie merkmale(); Teil von merkmale().
    karr_…: Karrierezahlen von PMU (Stand vor dem Rennen, auch Läufe vor Beginn der Historie und im Ausland);
    formz30_… / formz365_…: zeitgewichtete Form mit kurzer und langer Halbwertszeit; markt_rating: siehe _markt_rating."""
    t0 = time.time()
    h, zm, hm, _, ziel_maske = _ordnen(h, ziel_maske, heute)
    n = len(h)
    tag = (h["date"] - pd.Timestamp("2000-01-01")).dt.days.to_numpy()
    rid, hid = h["race_id"].astype(str).to_numpy(), h["horse_id"].astype(str).to_numpy()
    F: dict[str, np.ndarray] = {}
    # ---- Karriere -------------------------------------------------------------------------------------------------
    starts, siege, plaetze = _zahl(h, "starts"), _zahl(h, "wins"), _zahl(h, "places")
    F["karr_starts"] = np.log1p(starts)                    # log: 0 -> 5 Starts zählt mehr als 60 -> 65
    F["karr_siegquote"] = (siege + KARR_K * KARR_PRIOR["sieg"]) / (starts + KARR_K)
    F["karr_platzquote"] = (plaetze + KARR_K * KARR_PRIOR["platz"]) / (starts + KARR_K)
    mit_start = starts > 0
    # PMU-Zeile ohne Preisgeld heißt 0 € (pmu.runner_row speichert 0 als leer)
    F["karr_epr"] = np.log1p(np.divide(np.nan_to_num(_zahl(h, "earnings_eur")), starts, out=np.full(n, np.nan),
                                       where=mit_start))
    F["karr_unbekannt"] = np.full(n, np.nan)               # Anteil der Karrierestarts, die in der Historie fehlen
    # ---- Form mit kurzer und langer Halbwertszeit -----------------------------------------------------------------
    p_markt, o_rel = _markt_und_rang(_zahl(h, "odds_final"), rid)
    pos = ziel(h).to_numpy(dtype=float)
    werte = {"pos": pos, "arr": _zahl(h, "arr"), "ue": pos - (1.0 - o_rel)}
    gew = _zahl(h, "weight_kg")
    for hwz in FORM_HWZ_WEITERE:
        for c in (*werte, "n"):
            F[f"formz{hwz}_{c}"] = np.full(n, np.nan)
    ord_h = np.lexsort((tag, hid))
    for zeilen in np.split(ord_h, np.flatnonzero(hid[ord_h][1:] != hid[ord_h][:-1]) + 1) if n else []:
        gelaufen = zeilen[~hm[zeilen]]                     # älteste zuerst
        tage = tag[gelaufen]
        for i in zeilen[zm[zeilen]]:
            vor = gelaufen[:np.searchsorted(tage, tag[i], side="left")]
            if mit_start[i]:
                F["karr_unbekannt"][i] = max(0.0, 1.0 - len(vor) / starts[i])
            if not len(vor):
                continue
            for hwz, hoechstens in FORM_HWZ_WEITERE.items():
                v = vor[-hoechstens:]
                w = 0.5 ** ((tag[i] - tag[v]) / hwz)
                for c, y in werte.items():
                    m = np.isfinite(y[v])
                    if not m.any():
                        continue
                    k = FORM_ZEIT_K if c in FORM_ZEIT_PRIOR else 0.0
                    F[f"formz{hwz}_{c}"][i] = (((w[m] * y[v][m]).sum() + k * FORM_ZEIT_PRIOR.get(c, 0.0))
                                               / (w[m].sum() + k))
                F[f"formz{hwz}_n"][i] = w[np.isfinite(pos[v])].sum()
    for hwz in FORM_HWZ_WEITERE:                           # ARR auf das heutige Gewicht
        F[f"formz{hwz}_arr"] += rc.GEWICHT_REF - gew
    F["formz_trend_pos"] = F["formz30_pos"] - F["formz365_pos"]      # > 0: zuletzt besser als über das Jahr
    F["formz_trend_arr"] = F["formz30_arr"] - F["formz365_arr"]
    # ---- Markt-Rating ---------------------------------------------------------------------------------------------
    F["markt_rating"], F["markt_rating_n"] = _markt_rating(tag, rid, hid, p_markt, hm)
    out = pd.DataFrame(F, index=h.index)[zm]
    log(f"  Karriere, Halbwertszeiten, Markt-Rating: {time.time() - t0:.0f} s")
    return out.reindex(ziel_maske[ziel_maske].index)


def merkmale(h: pd.DataFrame, ziel_maske: pd.Series | None = None, heute: pd.Series | None = None,
             duelle: bool = True, abst: bool = True, log=print) -> pd.DataFrame:
    """Merkmale je Starter aus Läufen vor dem Renntag. h: vorbereitete Historie (racecard.vorbereiten), optional mit
    heutigen Zeilen ohne Ergebnis (heute=True – sie fließen nie in die Historie anderer ein). ziel_maske: nur für diese
    Zeilen ausgeben (Vorgabe: alle). Rückgabe mit dem Index von h."""
    t0 = time.time()
    h, zm, hm, extern, ziel_maske = _ordnen(h, ziel_maske, heute)
    idx = h.index.to_numpy()
    n = len(h)

    # Grundspalten als Arrays (Position = Reihenfolge nach Datum)
    tag = (h["date"] - pd.Timestamp("2000-01-01")).dt.days.to_numpy()
    rid = h["race_id"].astype(str).to_numpy()
    hid = h["horse_id"].astype(str).to_numpy()
    dist, gew = _zahl(h, "distance_m"), _zahl(h, "weight_kg")
    going, dgrp, course = _text(h, "going_pmu"), _text(h, "dist_group"), _text(h, "course_key")
    fpos = _zahl(h, "finish_pos")
    nrun = pd.to_numeric(_spalte(h, "n_runners"), errors="coerce")
    nrun = nrun.fillna(h.groupby("race_id")["race_id"].transform("count")).to_numpy(dtype=float)
    rp0 = np.where(hm, np.nan, ziel(h).to_numpy(dtype=float))
    prize = np.where(hm, np.nan, _zahl(h, "prize_won"))
    lp = np.log1p(np.clip(np.nan_to_num(prize, nan=0.0), 0, None))
    lp[hm] = np.nan
    placed = np.where(hm, np.nan, _zahl(h, "placed"))
    expp = np.where(hm, np.nan, _zahl(h, "exp_place"))
    won = np.where(hm, np.nan, _zahl(h, "won"))
    ausg = _spalte(h, "ausgeritten", False).eq(True).to_numpy()
    trk = _spalte(h, "tracking", False).eq(True).to_numpy()
    trcap = _zahl(h, "tr_gedeckelt")
    werte = {c: _zahl(h, c) for c in ["arr", "tr", "rtr", "d_L600_A", "d_B200_A", "early_pct", "cls_val", "cls_epr_kl",
                                       "lengths_behind", "fi_adj", "pos_gain_800_finish", "weg_med", "odds_final",
                                       "odds_rank", "valeur", "age", "draw", "stride_rel", "stride_change_pct",
                                       "vmax_rel", "going_value", "weight_assigned_kg"]}
    for c in ["arr", "tr", "rtr", "d_L600_A", "d_B200_A", "early_pct", "fi_adj", "pos_gain_800_finish", "weg_med",
              "lengths_behind", "stride_rel", "stride_change_pct", "vmax_rel"]:
        werte[c][hm] = np.nan                                     # heutige Zeilen haben keine Laufwerte
    lb = np.where(fpos == 1, 0.0, werte["lengths_behind"])
    bgrp = np.array([rtr_arr.boden_gruppe(g) for g in going], dtype=object)      # Bodengruppe (FAST, SLOW, PSF …)
    vlf = _verlauf(h)                                                             # +1 gegen / −1 mit / 0 neutral
    vlf[hm] = np.nan
    vb_tage, vb_korr = _verlauf_korrektur(tag, vlf, rp0, hm)                      # Pos-Korrektur je Klasse, laufend
    preis = np.log1p(np.clip(_zahl(h, "prize_eur"), 0, None))                      # Preisgeld des Rennens (vorab bekannt)
    feld_val = pd.Series(werte["valeur"]).groupby(rid).transform("mean").to_numpy(dtype=float)   # Ø Rating des Feldes
    blink = np.array([{"ohne": 0.0, "klassisch": 1.0, "australisch": 2.0}.get(rc.scheuklappen_gruppe(b), np.nan)
                      for b in _text(h, "blinkers")], dtype=float)
    jk, tk = _text(h, "jockey_key"), _text(h, "trainer_key")
    ok_ = _text(h, "owner_key")
    alt_trainer = np.full(n, None, dtype=object)          # voriger Trainer bzw. Besitzer (vor dem letzten Wechsel)
    alt_besitzer = np.full(n, None, dtype=object)
    ext_ = extern.loc[idx].to_numpy(dtype=float)             # externer Lauf (PMH/Ausland) je Zeile
    # Kennzeichen „extern“ für die Merkmale: nur PMH/Ausland/Übersee – externe Läufe auf PMU-Bahnen (v. a. vor Beginn
    # der Historie) zählen wie PMU-Läufe, sonst hätte das Kennzeichen vor und nach Oktober 2022 eine andere Bedeutung
    ekz_ = rc.extern_kennzeichen(h).loc[idx].to_numpy(dtype=float)
    ausl_ = np.array([rc.ist_ausland(b) if e_ else False
                      for b, e_ in zip(_text(h, "hippodrome"), ext_)], dtype=float)
    cgd = rc.cgd_berechnen(h)                                # Bilanz vor jedem Lauf auf Kurs / Boden / Distanz
    cgd_code = cgd["cgd"].to_numpy()
    cgd_z = cgd[["cgd_sieg", "cgd_platz", "cgd_neu"]].to_numpy(dtype=float)
    belag = np.array([rc.abst_belag_kat(g) for g in going], dtype=object)
    f_pos = np.full((n, FORM_N), -1, dtype=int)            # Zeile des k-ten letzten Laufs
    letzter_jk = np.full(n, None, dtype=object)                                    # Jockey des letzten Laufs (je Zeile)
    F: dict[str, np.ndarray] = {}

    def feld(name, wert=np.nan):
        F[name] = np.full(n, wert, dtype=float)
        return F[name]

    # ---- Rennen und Pferd (heute bekannt) ---------------------------------------------------------------------
    F["n_runners"], F["distance_m"], F["weight"] = nrun, dist, gew
    F["rating"] = werte["valeur"]
    F["rating_adj"] = werte["valeur"] - gew + rc.GEWICHT_REF
    F["gew_erlaubnis"] = werte["weight_assigned_kg"] - gew              # Erlaubnis des Reiters (zugeteilt − getragen)
    F["age"], F["draw"] = werte["age"], werte["draw"]
    # Box als Rang unter den tatsächlichen Startern (0 innen … 1 außen): Boxen werden nach Nichtstartern nicht neu
    # nummeriert, die rohe Box / Starter lag in ~3 % der Zeilen über 1
    box_rang0 = (pd.Series(werte["draw"]).groupby(rid).rank(method="first") - 1).to_numpy(dtype=float)
    box_n = pd.Series(werte["draw"]).notna().groupby(rid).transform("sum").to_numpy(dtype=float)
    F["draw_rel"] = np.where(box_n > 1, box_rang0 / np.maximum(box_n - 1, 1), np.nan)
    F["going_value"] = werte["going_value"]                            # Penetrometer heute (vor dem Rennen bekannt)
    # Bahn-Layout (bahn_layout.csv): eng 0 … weit 2, Zielgerade kurz 0 … lang 2, Rechtskurs 1 / Linkskurs 0
    lay_, ger_, ric_ = _text(h, "bahn_layout"), _text(h, "bahn_gerade"), _text(h, "bahn_richtung")
    F["bahn_layout"] = np.array([bahn_profil.LAYOUT_STUFE.get(x, np.nan) for x in lay_], dtype=float)
    F["bahn_gerade_stufe"] = np.array([bahn_profil.GERADE_STUFE.get(x, np.nan) for x in ger_], dtype=float)
    F["bahn_rechts"] = np.array([{"right": 1.0, "left": 0.0}.get(x, np.nan) for x in ric_], dtype=float)
    typ3 = np.array([renntyp3(t) for t in _text(h, "racetype")], dtype=object)
    a_min = pd.Series(werte["age"]).groupby(rid).transform("min").to_numpy(dtype=float)
    a_max = pd.Series(werte["age"]).groupby(rid).transform("max").to_numpy(dtype=float)
    kat = {"racetype": typ3, "going": going, "dist_group": dgrp,
           "age_group": np.array([altersgruppe(k, a, b) for k, a, b in zip(_text(h, "conditions_age"), a_min, a_max)],
                                 dtype=object),
           "sex": np.array([str(s)[:1].upper() if s is not None else None for s in _text(h, "sex")], dtype=object)}
    # Geschlecht im Feld: Anteil männlicher Gegner (Hengst M, Wallach H) und Stute (F) gegen männliche Gegner
    maennl = pd.Series(np.where(pd.isna(kat["sex"]), np.nan, np.isin(kat["sex"], ["M", "H"]).astype(float)))
    m_sum, m_n = maennl.groupby(rid).transform("sum").to_numpy(), maennl.groupby(rid).transform("count").to_numpy()
    eigen_m, eigen_n = np.nan_to_num(maennl.to_numpy()), maennl.notna().to_numpy().astype(float)
    F["feld_anteil_maennlich"] = np.divide(m_sum - eigen_m, m_n - eigen_n, out=np.full(n, np.nan),
                                           where=(m_n - eigen_n) > 0)
    F["stute_gegen_hengste"] = np.where(kat["sex"] == "F", (m_sum > 0).astype(float),
                                        np.where(pd.isna(kat["sex"]), np.nan, 0.0))

    # Meeting (heute bekannt): Ritte des Jockeys bzw. Starter des Trainers an diesem Tag auf dieser Bahn,
    # Stallgefährten im selben Rennen
    def anzahl(*keys):
        d_ = pd.DataFrame({f"k{k_}": pd.Series(v_, dtype=object) for k_, v_ in enumerate(keys)})
        voll = d_.notna().all(axis=1).to_numpy()
        a_ = d_.groupby(list(d_.columns), dropna=False)["k0"].transform("size").to_numpy(dtype=float)
        return np.where(voll, a_, np.nan)
    kurs_pmu = np.where(ext_ == 1, None, course)          # externe Läufe (PMH/Ausland) zählen nicht: heute unbekannt
    F["jockey_ritte_meeting"] = anzahl(tag, kurs_pmu, jk)
    F["trainer_starter_meeting"] = anzahl(tag, kurs_pmu, tk)
    F["stall_im_rennen"] = anzahl(rid, tk) - 1

    # ---- je Pferd: Kacheln, Form, Vorlieben ----------------------------------------------------------------------
    F["race_prize"], F["feld_val"], F["blink"] = preis, feld_val, blink
    for c in ["form5_pos", "form5_best", "form5_lb", "form5_arr", "form5_ue", "form5_std", "form5_top", "form5_klasse",
              "form5_preis", "formz_pos", "formz_arr", "formz_ue", "formz_n", "formz_klasse", "formz_preis",
              "form_steig_pos", "form_steig_arr", "form_steig_lb",
              "form_steig_ue", "form_best3_diff", "form_pos_hoeher", "chg_weight", "chg_dist", "chg_class",
              "chg_prize", "chg_jockey", "chg_trainer", "blink_first", "blink_change", "kennt_jockey", "trainerwechsel5",
              "jockey_pferd_ritte", "jockey_pferd_siege", "jockey_rueckkehr", "jockey_pferd_pos_rel",
              "jockey_pferd_ue_rel",
              "chg_rating", "hcp_sieg_diff", "hcp_platz_diff", "starts_nach_pause60", "starts_nach_pause180",
              "letzte_pause_tage", "arr_best365", "arr_best_dist",
              "arr_best_abst", "erst_wallach", "cgd_sieg", "cgd_platz", "cgd_neu", "erst_kurs", "erst_boden",
              "erst_dist", "erst_belag", "abst_pass", "abst_pass_sire", "abst_pass_dam_sire", "abst_pass_dist",
              "abst_pass_boden", "abst_pass_belag", "abst_pass_reife", "abst_pass_wechsel", "form5_extern",
              "f1_ausland", "formz_pos_pmu", "verlauf5_gegen", "verlauf5_mit", "form5_pos_gegen", "form5_pos_mit",
              "formz_pos_vb", "laeufe_seit_trainerwechsel", "tage_seit_trainerwechsel", "form_neuer_trainer",
              "form_neuer_trainer_n", "chg_owner", "laeufe_seit_besitzerwechsel", "tage_seit_besitzerwechsel",
              "besitzer_ohne_trainer", "hcp_spielraum", "arr_neue_best", "going_pref", "f1_vmax_rel", "f2_vmax_rel",
              "f3_vmax_rel", "vmax_best", "vmax_z", "vmax_dist", "going_pass", "layout_pos_rel", "layout_runs",
              "richtung_pos_rel", "richtung_runs", "formz_pos_belag", "formz_arr_belag", "formz_belag_n", "belag_diff",
              "anteil_belag5", "tage_seit_belag"]:
        feld(c)
    for c in ["runs", "runs365", "lgo_pos", "lgo_arr", "ldi_pos", "ldi_arr", "days", "rtr", "arr", "tr", "dl600", "db200", "early", "epr365",
              "won_course", "won_dist", "won_going", "placed_course", "placed_dist", "placed_going", "best_dist", "best_going"]:
        feld(c)
    for k in range(1, FORM_N + 1):
        for c in ["val", "epr", "lb", "pos", "same_going", "same_dist", "arr", "tr", "fi", "g800", "weg", "odds", "orank",
                  "pm", "verlauf", "tage", "gegner", "duell", "cgd_sieg", "cgd_platz", "cgd_neu", "abst_pass", "extern",
                  "stride_rel", "stride_change"]:
            feld(f"f{k}_{c}")
    # nächster Start jedes Laufs (für den Gegner-Score): Datum und Urteil gegen den Quotenrang
    ord_h = np.lexsort((tag, hid))
    naechst_tag, naechst_urteil = np.full(n, np.nan), np.full(n, np.nan)
    for a, b in zip(ord_h[:-1], ord_h[1:]):
        if hid[a] == hid[b] and not hm[b]:
            naechst_tag[a] = tag[b]
            if not np.isnan(fpos[b]) and not np.isnan(werte["odds_rank"][b]):
                naechst_urteil[a] = np.sign(werte["odds_rank"][b] - fpos[b])
    rennen_pos = pd.Series(np.arange(n)).groupby(rid).apply(lambda s: s.to_numpy()).to_dict()
    p_markt, o_rel = _markt_und_rang(werte["odds_final"], rid)
    feld_heute = {r: set(hid[p]) for r, p in rennen_pos.items()}
    ue = rp0 - (1.0 - o_rel)                     # Pos über Erwartung: erwartete Pos aus dem damaligen Quotenrang
    g_lp = float(np.nanmean(lp[~hm])) if (~hm).any() else np.nan

    def gew_schnitt(vor, spalte, i, gueltig, prior=0.0):
        """Kachel-Schnitt: letzte 5 gültige Läufe, Gewicht Distanz × Boden zu heute (racecard.lauf_gewichte)."""
        ws, vs = [], []
        for j in vor:
            if gueltig(j) and not np.isnan(spalte[j]):
                wd = 1.0 / (1.0 + abs(dist[j] - dist[i]) / rc.SCHNITT_DIST_M) if not (np.isnan(dist[j]) or np.isnan(dist[i])) else 1.0
                ws.append(wd * _going_w(going[j], going[i]))
                vs.append(spalte[j])
                if len(vs) == rc.SCHNITT_LAEUFE:
                    break
        if not vs:
            return np.nan
        ws, vs = np.array(ws), np.array(vs)
        return float((ws * vs).sum() / (ws.sum() + prior))

    def gruppen_best(vor, schluessel, heute_k):
        """1, wenn die heutige Gruppe die beste des Pferdes ist (Score aus A/E Platz, Platzanteil, €/Lauf), sonst 0."""
        if heute_k is None:
            return np.nan
        g: dict = {}
        for j in vor:
            k = schluessel[j]
            if k is None:
                continue
            s = g.setdefault(k, [0, 0.0, 0.0, 0.0, 0.0])
            s[0] += 1
            if np.isfinite(expp[j]):                       # A/E nur über Läufe mit Erwartung (nicht extern)
                s[1] += np.nan_to_num(placed[j])
                s[2] += expp[j]
            s[3] += np.nan_to_num(rp0[j])
            s[4] += np.nan_to_num(lp[j])
        sc = {k: _score(s[1], s[2], s[3], s[4], s[0], 0.5, g_lp) for k, s in g.items() if s[0] >= PFERD_MIN}
        sc = {k: v for k, v in sc.items() if not np.isnan(v)}
        if heute_k not in sc:
            return np.nan
        return float(sc[heute_k] >= max(sc.values()))

    f_typ = {k: np.full(n, None, dtype=object) for k in range(1, FORM_N + 1)}   # Renntyp der letzten Läufe
    pferde = {}
    for p in ord_h:
        pferde.setdefault(hid[p], []).append(p)
    mit_ziel = set(hid[zm])
    for pid, laeufe in pferde.items():
        if pid not in mit_ziel:
            continue
        for pos_i, i in enumerate(laeufe):
            if not zm[i]:
                continue
            vor = [j for j in reversed(laeufe[:pos_i]) if tag[j] < tag[i] and not hm[j]]   # neueste zuerst
            F["runs"][i] = len(vor)
            # CGD heute (Stand vor dem Renntag) und erstmals auf Kurs / Boden / Distanz / Belag
            F["cgd_sieg"][i], F["cgd_platz"][i], F["cgd_neu"][i] = cgd_z[i]
            if cgd_code[i] is not None:
                for name, zeichen in zip(("erst_kurs", "erst_boden", "erst_dist"), cgd_code[i]):
                    if zeichen != "–":
                        F[name][i] = float(zeichen == "◦")
            if belag[i] is not None:
                F["erst_belag"][i] = float(all(belag[j] != belag[i] for j in vor))
            if jk[i] is not None:                              # Jockey hat das Pferd schon geritten
                F["kennt_jockey"][i] = float(any(jk[j] == jk[i] for j in vor))
                mit = [j for j in vor if jk[j] == jk[i]]
                F["jockey_pferd_ritte"][i] = len(mit)
                F["jockey_pferd_siege"][i] = float(np.nansum(won[mit])) if mit else 0.0
                if vor and jk[vor[0]] is not None:         # Rückkehr: nicht zuletzt, aber früher schon geritten
                    F["jockey_rueckkehr"][i] = float(jk[vor[0]] != jk[i] and bool(mit))
                ohne = [j for j in vor if jk[j] != jk[i]]
                if mit and ohne:                           # mit diesem Jockey besser als mit anderen (geschrumpft)
                    for name, y in (("jockey_pferd_pos_rel", rp0), ("jockey_pferd_ue_rel", ue)):
                        a_, b_ = y[mit], y[ohne]
                        a_, b_ = a_[np.isfinite(a_)], b_[np.isfinite(b_)]
                        if len(a_) and len(b_):
                            m0 = float(np.mean(np.r_[a_, b_]))
                            F[name][i] = ((a_.sum() + JK_PFERD_K * m0) / (len(a_) + JK_PFERD_K)
                                          - (b_.sum() + JK_PFERD_K * m0) / (len(b_) + JK_PFERD_K))
            if not vor:
                continue
            # Starts nach Pause (≥ 60 bzw. ≥ 180 Tage ohne Start): 1 = heute erster Start nach der Pause, 2, 3 …
            # (höchstens PAUSE_MAX_STARTS); mit jeder neuen Pause beginnt die Zählung neu; 0 = keine solche Pause in der
            # bekannten Historie. letzte_pause_tage: Länge der ≥ 60-Tage-Pause, mit der die heutige Serie begann.
            luecken = np.diff(np.array([tag[i]] + [tag[j] for j in vor], dtype=float)) * -1   # neueste Lücke zuerst
            for name, grenze in (("starts_nach_pause60", PAUSE_TAGE), ("starts_nach_pause180", PAUSE_LANG)):
                k_ = np.flatnonzero(luecken >= grenze)
                F[name][i] = float(min(k_[0] + 1, PAUSE_MAX_STARTS)) if len(k_) else 0.0
                if grenze == PAUSE_TAGE and len(k_):
                    F["letzte_pause_tage"][i] = float(luecken[k_[0]])
            # Rating: Änderung seit dem letzten Lauf und Abstand zur letzten Sieg-/Platzmarke im Handicap
            val_i = werte["valeur"][i]
            if not np.isnan(val_i):
                F["chg_rating"][i] = val_i - werte["valeur"][vor[0]]
                for name, menge in (("sieg", won), ("platz", placed)):
                    j = next((j for j in vor if typ3[j] == "Handicap" and menge[j] == 1
                              and not np.isnan(werte["valeur"][j])), None)
                    if j is not None:
                        F[f"hcp_{name}_diff"][i] = val_i - werte["valeur"][j]
            # Bestform: bester ARR der letzten 365 Tage und auf heutiger Distanzgruppe (heutiges Gewicht)
            a365 = [werte["arr"][j] for j in vor if tag[i] - tag[j] <= 365 and not ausg[j] and not np.isnan(werte["arr"][j])]
            if a365:
                F["arr_best365"][i] = max(a365) - gew[i] + rc.GEWICHT_REF
                if not np.isnan(werte["arr"][vor[0]]):
                    F["arr_best_abst"][i] = werte["arr"][vor[0]] - max(a365)          # letzter Lauf unter Bestform: < 0
                # Handicap-Spielraum: Rating heute minus bester ARR (beide Valeur-Skala, roh); < 0 = lief schon besser
                F["hcp_spielraum"][i] = val_i - max(a365)
            # neue Bestleistung im letzten Lauf: ARR zuletzt minus bester ARR davor (> 0 = Spitze, Rückfallgefahr)
            if not ausg[vor[0]] and not np.isnan(werte["arr"][vor[0]]):
                a_vor = [werte["arr"][j] for j in vor[1:] if not ausg[j] and not np.isnan(werte["arr"][j])]
                if a_vor:
                    F["arr_neue_best"][i] = werte["arr"][vor[0]] - max(a_vor)
            # Boden-Vorliebe: Ø Penetrometer der besten Läufe minus Ø aller Läufe (> 0: läuft weicher am besten),
            # geschrumpft; Passung = Vorliebe × (heute − eigener Schnitt) (> 0: heute nach seinem Geschmack)
            pen = werte["going_value"]
            mit_pen = [j for j in vor if np.isfinite(pen[j]) and np.isfinite(rp0[j]) and not ausg[j]]
            if len(mit_pen) >= GOING_PREF_MIN:
                beste = sorted(mit_pen, key=lambda j: -rp0[j])[:GOING_PREF_N]   # stabil: bei Gleichstand jüngere zuerst
                m_alle = float(np.mean(pen[mit_pen]))
                vorliebe = (float(np.mean(pen[beste])) - m_alle) * len(mit_pen) / (len(mit_pen) + GOING_PREF_K)
                F["going_pref"][i] = vorliebe
                if np.isfinite(pen[i]):
                    F["going_pass"][i] = vorliebe * (pen[i] - m_alle)
            # Vorliebe für Bahn-Layout und Laufrichtung: Ø Pos+ auf Bahnen wie heute minus Ø aller Läufe, geschrumpft
            mit_rp = [j for j in vor if np.isfinite(rp0[j])]
            if mit_rp:
                m_rp = float(np.mean(rp0[mit_rp]))
                for name, arr in (("layout", lay_), ("richtung", ric_)):
                    if arr[i] is None:
                        continue
                    gl = [j for j in mit_rp if arr[j] == arr[i]]
                    F[f"{name}_runs"][i] = len(gl)
                    if gl:
                        F[f"{name}_pos_rel"][i] = (float(np.sum(rp0[gl])) + LAYOUT_K * m_rp) / (len(gl) + LAYOUT_K) - m_rp
            # Höchsttempo (Tracking): Bestwert 365 Tage, zeitgewichtetes Ø, Ø auf der heutigen Distanzgruppe
            vm = [j for j in vor if np.isfinite(werte["vmax_rel"][j]) and not ausg[j]]
            if vm:
                v365 = [werte["vmax_rel"][j] for j in vm if tag[i] - tag[j] <= 365]
                if v365:
                    F["vmax_best"][i] = max(v365)
                vz = vm[:FORM_ZEIT_N]
                wv = 0.5 ** ((tag[i] - tag[vz]) / FORM_HWZ)
                F["vmax_z"][i] = float(np.sum(wv * werte["vmax_rel"][vz]) / np.sum(wv))
                if dgrp[i] is not None:
                    vd = [werte["vmax_rel"][j] for j in vm if dgrp[j] == dgrp[i]]
                    if vd:
                        F["vmax_dist"][i] = float(np.mean(vd))
            if dgrp[i] is not None:
                ad = [werte["arr"][j] for j in vor if dgrp[j] == dgrp[i] and not ausg[j] and not np.isnan(werte["arr"][j])]
                if ad:
                    F["arr_best_dist"][i] = max(ad) - gew[i] + rc.GEWICHT_REF
            # erstmals als Wallach (Hengst beim letzten Lauf, heute Wallach)
            if kat["sex"][i] is not None and kat["sex"][vor[0]] is not None:
                F["erst_wallach"][i] = float(kat["sex"][i] == "H" and kat["sex"][vor[0]] == "M")
            # Trainerwechsel innerhalb der letzten 5 Starts (heute eingeschlossen)
            tz = [t_ for t_ in [tk[i]] + [tk[j] for j in vor[:4]] if t_ is not None]
            if len(tz) > 1:
                F["trainerwechsel5"][i] = float(len(set(tz)) > 1)
            # letzter Trainer-/Besitzerwechsel: Läufe und Tage seitdem, voriger Trainer/Besitzer (für den „Sprung“)
            for name, key, alt in (("trainer", tk, alt_trainer), ("besitzer", ok_, alt_besitzer)):
                if key[i] is None:
                    continue
                k_, j_alt = 0, None
                for j in vor:
                    if key[j] is None:
                        continue
                    if key[j] != key[i]:
                        j_alt = j
                        break
                    k_ += 1
                if j_alt is None:
                    continue
                F[f"laeufe_seit_{name}wechsel"][i] = float(min(k_, WECHSEL_MAX_LAEUFE))
                F[f"tage_seit_{name}wechsel"][i] = float(min(tag[i] - tag[j_alt], WECHSEL_MAX_TAGE))
                alt[i] = key[j_alt]
                if name == "trainer":                  # Form beim neuen Trainer (Läufe seit dem Wechsel)
                    beim = [j for j in vor[:vor.index(j_alt)] if tk[j] == tk[i] and np.isfinite(rp0[j])]
                    F["form_neuer_trainer_n"][i] = float(len(beim))
                    if beim:
                        F["form_neuer_trainer"][i] = float(np.mean(rp0[beim]))
            # Besitzer gegenüber dem letzten Lauf gewechselt; ohne Trainerwechsel (Verkauf im Stall)
            if ok_[i] is not None and ok_[vor[0]] is not None:
                F["chg_owner"][i] = float(ok_[i] != ok_[vor[0]])
                if tk[i] is not None and tk[vor[0]] is not None:
                    F["besitzer_ohne_trainer"][i] = float(ok_[i] != ok_[vor[0]] and tk[i] == tk[vor[0]])
            F["days"][i] = tag[i] - tag[vor[0]]
            F["runs365"][i] = sum(tag[i] - tag[j] <= 365 for j in vor)
            # verdichtete Form der letzten FORM_VERDICHTET Läufe (fehlende Werte zählen nicht)
            v5 = vor[:FORM_VERDICHTET]
            pos5, lb5 = rp0[v5], lb[v5]
            arr5 = werte["arr"][v5] - gew[i] + rc.GEWICHT_REF
            if np.isfinite(pos5).any():
                F["form5_pos"][i], F["form5_best"][i] = np.nanmean(pos5), np.nanmax(pos5)
                F["form5_top"][i] = float(np.mean(pos5[np.isfinite(pos5)] >= FORM_TOP))
                if np.isfinite(pos5).sum() >= 3:
                    F["form5_std"][i] = np.nanstd(pos5)                         # Konstanz: klein = beständig
            F["form5_extern"][i] = float(ekz_[v5].mean())             # Anteil externer Läufe (PMH/Ausland/Übersee)
            # Rennverlauf der letzten fünf: Anteil gegen / mit dem Verlauf und Ø Pos+ in diesen Läufen
            vl5 = vlf[v5]
            bek = np.isfinite(vl5)
            if bek.any():
                F["verlauf5_gegen"][i] = float((vl5[bek] == 1).mean())
                F["verlauf5_mit"][i] = float((vl5[bek] == -1).mean())
                for name, wert in (("form5_pos_gegen", 1.0), ("form5_pos_mit", -1.0)):
                    m5 = (vl5 == wert) & np.isfinite(pos5)
                    if m5.any():
                        F[name][i] = float(pos5[m5].mean())
            F["f1_ausland"][i] = ausl_[vor[0]]
            if np.isfinite(lb5).any():
                F["form5_lb"][i] = np.nanmean(lb5)
            if np.isfinite(arr5).any():
                F["form5_arr"][i] = np.nanmean(arr5)
            if np.isfinite(ue[v5]).any():                                        # Pos über der Erwartung des damaligen Markts
                F["form5_ue"][i] = np.nanmean(ue[v5])
            if np.isfinite(feld_val[v5]).any() and not np.isnan(feld_val[i]):    # > 0: zuletzt in stärkeren Feldern als heute
                F["form5_klasse"][i] = np.nanmean(feld_val[v5]) - feld_val[i]
            if np.isfinite(preis[v5]).any() and not np.isnan(preis[i]):
                F["form5_preis"][i] = np.nanmean(preis[v5]) - preis[i]
            # zeitgewichtete Form: jüngere Läufe zählen mehr (Halbwertszeit FORM_HWZ Tage)
            vz = np.array(vor[:FORM_ZEIT_N])
            wz = 0.5 ** ((tag[i] - tag[vz]) / FORM_HWZ)
            for name, y in (("pos", rp0[vz]), ("arr", werte["arr"][vz] - gew[i] + rc.GEWICHT_REF), ("ue", ue[vz])):
                m_ = np.isfinite(y)
                if m_.any():                                # wenige / alte Läufe: zum Ausgangswert hin geschrumpft
                    k_ = FORM_ZEIT_K if name in FORM_ZEIT_PRIOR else 0.0
                    F[f"formz_{name}"][i] = float(((wz[m_] * y[m_]).sum() + k_ * FORM_ZEIT_PRIOR.get(name, 0.0))
                                                  / (wz[m_].sum() + k_))
            m_ = np.isfinite(rp0[vz])
            F["formz_n"][i] = float(wz[m_].sum())             # wie viele „heutige“ Läufe stecken in der Form
            m_ = np.isfinite(rp0[vz]) & (ekz_[vz] == 0)        # dieselbe Form nur aus PMU-Läufen (ohne PMH/Ausland)
            if m_.any():
                F["formz_pos_pmu"][i] = float(((wz[m_] * rp0[vz][m_]).sum() + FORM_ZEIT_K * FORM_ZEIT_PRIOR["pos"])
                                              / (wz[m_].sum() + FORM_ZEIT_K))
            # dieselbe Form, um den Rennverlauf bereinigt: gegen den Verlauf Zuschlag, mit dem Verlauf Abzug (Stand der
            # Korrektur: Tage vor heute)
            m_ = np.isfinite(rp0[vz])
            if m_.any():
                k_ = np.searchsorted(vb_tage, tag[i], side="left") - 1
                kv = vb_korr[k_] if k_ >= 0 else np.zeros(3)
                vv = vlf[vz]
                zu = np.where(vv == 1, kv[0], np.where(vv == -1, kv[1], np.where(vv == 0, kv[2], 0.0)))
                yv = rp0[vz] + zu
                F["formz_pos_vb"][i] = float(((wz[m_] * yv[m_]).sum() + FORM_ZEIT_K * FORM_ZEIT_PRIOR["pos"])
                                             / (wz[m_].sum() + FORM_ZEIT_K))
            # Form auf dem heutigen Belag (PSF / Gras): im Herbst und Frühjahr wechselt der Belag, die Form stammt dann
            # meist vom anderen
            if belag[i] is not None:
                vbl = [j for j in vor if belag[j] == belag[i]]
                vbz = np.array(vbl[:FORM_ZEIT_N], dtype=int)
                if len(vbz):
                    wb = 0.5 ** ((tag[i] - tag[vbz]) / FORM_HWZ)
                    yb = rp0[vbz]
                    mb = np.isfinite(yb)
                    F["formz_belag_n"][i] = float(mb.sum())
                    if mb.any():
                        F["formz_pos_belag"][i] = float(((wb[mb] * yb[mb]).sum() + FORM_ZEIT_K * FORM_ZEIT_PRIOR["pos"])
                                                        / (wb[mb].sum() + FORM_ZEIT_K))
                    ya = werte["arr"][vbz] - gew[i] + rc.GEWICHT_REF
                    ma = np.isfinite(ya)
                    if ma.any():
                        F["formz_arr_belag"][i] = float((wb[ma] * ya[ma]).sum() / wb[ma].sum())
                    F["tage_seit_belag"][i] = float(tag[i] - tag[vbz[0]])
                else:
                    F["formz_belag_n"][i] = 0.0
                b5 = [j for j in vor[:FORM_VERDICHTET] if belag[j] is not None]
                if b5:
                    F["anteil_belag5"][i] = float(np.mean([belag[j] == belag[i] for j in b5]))
                # Belag-Spezialist: Ø Pos+ auf dem heutigen Belag minus auf dem anderen, je zum eigenen Ø geschrumpft
                mit_ = [j for j in vbl if np.isfinite(rp0[j])]
                ohne_ = [j for j in vor if belag[j] is not None and belag[j] != belag[i] and np.isfinite(rp0[j])]
                if mit_ and ohne_:
                    m0 = float(np.mean(rp0[mit_ + ohne_]))
                    F["belag_diff"][i] = ((float(np.sum(rp0[mit_])) + LAYOUT_K * m0) / (len(mit_) + LAYOUT_K)
                                          - (float(np.sum(rp0[ohne_])) + LAYOUT_K * m0) / (len(ohne_) + LAYOUT_K))
            for name, y, h_ in (("klasse", feld_val[vz], feld_val[i]), ("preis", preis[vz], preis[i])):
                m_ = np.isfinite(y)
                if m_.any() and not np.isnan(h_):           # > 0: zuletzt (zeitgewichtet) in stärkeren Rennen als heute
                    F[f"formz_{name}"][i] = float((wz[m_] * y[m_]).sum() / wz[m_].sum()) - h_
            # Formtrend: Steigung je Lauf über die letzten FORM_TREND_N (> 0: wird besser bzw. bei lb: mehr Längen zurück)
            vt_ = vor[:FORM_TREND_N]
            for name, y in (("pos", rp0[vt_]), ("arr", werte["arr"][vt_]), ("lb", lb[vt_]), ("ue", ue[vt_])):
                F[f"form_steig_{name}"][i] = _steigung(y)
            p3, p_alt = rp0[vor[:3]], rp0[vor[3:8]]
            if np.isfinite(p3).any() and np.isfinite(p_alt).any():              # > 0: jüngste Spitze über der früheren
                F["form_best3_diff"][i] = np.nanmax(p3) - np.nanmax(p_alt)
            if not np.isnan(preis[i]):                                           # Form in gleicher oder höherer Klasse
                hk = [rp0[j] for j in vor[:FORM_ZEIT_N] if preis[j] >= preis[i] - FORM_KLASSE_TOL and not np.isnan(rp0[j])]
                if hk:
                    F["form_pos_hoeher"][i] = float(np.mean(hk))
            # Wechsel gegenüber dem letzten Lauf
            j = vor[0]
            F["chg_weight"][i], F["chg_dist"][i] = gew[i] - gew[j], dist[i] - dist[j]
            F["chg_class"][i], F["chg_prize"][i] = feld_val[i] - feld_val[j], preis[i] - preis[j]
            if jk[i] is not None and jk[j] is not None:
                F["chg_jockey"][i] = float(jk[i] != jk[j])
                letzter_jk[i] = jk[j]
            if tk[i] is not None and tk[j] is not None:
                F["chg_trainer"][i] = float(tk[i] != tk[j])
            if not np.isnan(blink[i]):
                frueher = blink[vor][~np.isnan(blink[vor])]
                if len(frueher):
                    F["blink_first"][i] = float(blink[i] > 0 and (frueher == 0).all())
                if not np.isnan(blink[j]):
                    F["blink_change"][i] = float(blink[i] != blink[j])
            # letzter Lauf auf heutiger Bodengruppe / Distanzgruppe: Platzanteil und ARR (heutiges Gewicht)
            for name, gruppe in (("lgo", bgrp), ("ldi", dgrp)):
                if gruppe[i] is None:
                    continue
                j = next((j for j in vor if gruppe[j] == gruppe[i]), None)
                if j is not None:
                    F[f"{name}_pos"][i] = rp0[j]
                    F[f"{name}_arr"][i] = werte["arr"][j] - gew[i] + rc.GEWICHT_REF
            ok = lambda j: not ausg[j]
            a = gew_schnitt(vor, werte["arr"], i, ok)
            F["arr"][i] = a - gew[i] + rc.GEWICHT_REF
            t = gew_schnitt(vor, werte["tr"], i, lambda j: not ausg[j] and trcap[j] != 1)
            F["tr"][i] = t - (gew[i] - REF_KG) * LB_PER_KG if not np.isnan(gew[i]) else t
            zuv = lambda j: trk[j] and not ausg[j]
            F["dl600"][i] = gew_schnitt(vor, werte["d_L600_A"], i, zuv, rc.SCHNITT_PRIOR)
            F["db200"][i] = gew_schnitt(vor, werte["d_B200_A"], i, zuv, rc.SCHNITT_PRIOR)
            rtr_v = [werte["rtr"][j] for j in vor if not np.isnan(werte["rtr"][j])]
            if rtr_v:
                F["rtr"][i] = rtr_v[0] - gew[i] + rc.GEWICHT_REF
            fr = [werte["early_pct"][j] for j in vor if not np.isnan(werte["early_pct"][j])][:rc.STIL_LAEUFE]
            if fr:
                F["early"][i] = float(np.mean(fr))
            j365 = [prize[j] for j in vor if tag[i] - tag[j] <= 365]
            if j365:
                F["epr365"][i] = float(np.log1p(max(np.mean(j365), 0.0)))   # log(1 + €/Lauf): Ausreißer dämpfen
            sieg = [j for j in vor if won[j] == 1]
            platz = [j for j in vor if placed[j] == 1]
            for name, menge in (("won", sieg), ("placed", platz)):
                F[f"{name}_course"][i] = float(any(course[j] == course[i] for j in menge)) if course[i] is not None else np.nan
                F[f"{name}_dist"][i] = float(any(dgrp[j] == dgrp[i] for j in menge)) if dgrp[i] is not None else np.nan
                F[f"{name}_going"][i] = float(any(going[j] == going[i] for j in menge)) if going[i] is not None else np.nan
            F["best_dist"][i] = gruppen_best(vor, dgrp, dgrp[i])
            F["best_going"][i] = gruppen_best(vor, going, going[i])
            gegner_heute = feld_heute.get(rid[i], set()) - {hid[i]}
            for k, j in enumerate(vor[:FORM_N], 1):
                F[f"f{k}_val"][i], F[f"f{k}_epr"][i] = werte["cls_val"][j], werte["cls_epr_kl"][j]
                F[f"f{k}_lb"][i], F[f"f{k}_pos"][i] = lb[j], rp0[j]
                F[f"f{k}_same_going"][i] = float(going[j] == going[i]) if going[i] is not None and going[j] is not None else np.nan
                F[f"f{k}_same_dist"][i] = float(dgrp[j] == dgrp[i]) if dgrp[i] is not None and dgrp[j] is not None else np.nan
                F[f"f{k}_arr"][i] = werte["arr"][j] - gew[i] + rc.GEWICHT_REF
                F[f"f{k}_tr"][i] = werte["tr"][j] - (gew[i] - REF_KG) * LB_PER_KG if not np.isnan(gew[i]) else werte["tr"][j]
                F[f"f{k}_fi"][i], F[f"f{k}_g800"][i] = werte["fi_adj"][j], werte["pos_gain_800_finish"][j]
                F[f"f{k}_weg"][i], F[f"f{k}_odds"][i] = werte["weg_med"][j], werte["odds_final"][j]
                F[f"f{k}_orank"][i], F[f"f{k}_pm"][i] = o_rel[j], p_markt[j]
                F[f"f{k}_verlauf"][i] = vlf[j]
                F[f"f{k}_tage"][i] = tag[i] - tag[j]
                F[f"f{k}_cgd_sieg"][i], F[f"f{k}_cgd_platz"][i], F[f"f{k}_cgd_neu"][i] = cgd_z[j]
                F[f"f{k}_extern"][i] = ekz_[j]
                F[f"f{k}_stride_rel"][i], F[f"f{k}_stride_change"][i] = werte["stride_rel"][j], werte["stride_change_pct"][j]
                F[f"f{k}_vmax_rel"][i] = werte["vmax_rel"][j]
                f_pos[i, k - 1] = j
                f_typ[k][i] = typ3[j]
                feld_j = rennen_pos.get(rid[j], np.array([], dtype=int))
                andere = feld_j[hid[feld_j] != hid[j]]
                if len(andere):                                    # Gegner danach: nur Starts vor heute zählen
                    v = naechst_urteil[andere][naechst_tag[andere] < tag[i]]
                    v = v[~np.isnan(v)]
                    if len(v):
                        F[f"f{k}_gegner"][i] = float(v.mean())
                    hg = andere[np.isin(hid[andere], list(gegner_heute))] if gegner_heute else andere[:0]
                    if len(hg) and not np.isnan(rp0[j]):           # heutige Gegner in diesem Rennen: Anteil geschlagen
                        F[f"f{k}_duell"][i] = float(np.mean(rp0[hg] < rp0[j]))
    log(f"  Pferde-Merkmale: {time.time() - t0:.0f} s")
    if abst:
        _abst_zeitpunkt(h, hm, zm, f_pos, F, log)

    # ---- Tempo-Szenario je Rennen aus dem Laufstil der Starter --------------------------------------------------
    fr = pd.Series(F["early"])
    F["pace_front"] = fr.le(rc.TEMPOMACHER).groupby(rid).transform("sum").where(zm).to_numpy(dtype=float)
    F["pace_early_mean"] = fr.groupby(rid).transform("mean").to_numpy(dtype=float)
    F["early_rel"] = F["early"] - F["pace_early_mean"]

    # ---- Tag für Tag: Verbindungen, Abstammung, Startbox (Stand vor dem Renntag) --------------------------------
    t1 = time.time()
    rollen = {r_: _text(h, r_ + "_key") for r_ in ("trainer", "jockey", "owner", "breeder")}
    tr_, jo_ = rollen["trainer"], rollen["jockey"]

    def paar(a, b):
        return np.array([f"{x}|{y}" if x is not None and y is not None else None for x, y in zip(a, b)], dtype=object)
    # Erststart / Start nach Pause je Zeile (auch Historie): für die Trainer-Scores in diesen Lagen
    erst_l, pause_l = np.zeros(n, bool), np.zeros(n, bool)
    for laeufe in pferde.values():
        frueher = []
        for i in laeufe:
            k_ = bisect.bisect_left(frueher, tag[i])
            erst_l[i] = k_ == 0
            pause_l[i] = k_ > 0 and tag[i] - frueher[k_ - 1] >= PAUSE_TAGE
            if not hm[i]:
                bisect.insort(frueher, tag[i])
    rollen.update({
        "trainer_30": tr_, "jockey_30": jo_,                                        # Form im kurzen Fenster
        "trainer_typ": paar(tr_, typ3), "trainer_kurs": paar(tr_, course), "jockey_trainer": paar(jo_, tr_),
        "jockey_kurs": paar(jo_, course),                                           # Jockey auf dieser Bahn
        "jockey_layout": paar(jo_, lay_), "jockey_richtung": paar(jo_, ric_),      # Bahn-Layout, Laufrichtung
        "jockey_feld": paar(jo_, _text(h, "feld_klasse")),                          # Feldgröße klein/normal/groß
        "trainer_alter": paar(tr_, np.array([rc.alter_gruppe(a) for a in werte["age"]], dtype=object)),  # 2j/3j/4j+
        "trainer_debuet": np.where(erst_l, tr_, None), "trainer_pause": np.where(pause_l, tr_, None)})
    fenster = {"trainer_30": KURZ_TAGE, "jockey_30": KURZ_TAGE}
    mutter = _spalte(h, "dam", None)
    if "p_nomMere" in h:
        mutter = mutter.where(mutter.notna() & (mutter.astype("string").str.strip() != ""), h["p_nomMere"])
    mutter = rc.norm_name(mutter.astype(object).where(mutter.notna(), None))
    mutter = mutter.where(~mutter.fillna("").isin(["", "NAN", "NONE"]))
    linien = {l_: _text(h, l_ + "_key") for l_ in ("sire", "dam_sire")}
    linien["dam"] = mutter.astype(object).where(mutter.notna(), None).to_numpy()
    abst_pferd: dict = {}                                # (Mutter, Pferd) -> eigene Läufe (Geschwister ohne das Pferd selbst)
    konfig = _text(h, "konfig")
    for r_ in rollen:
        feld(f"{r_}_score"), feld(f"{r_}_runs")
    for l_ in linien:
        for c in ("score", "epr", "val3", "runs") + (("best_dist", "best_going") if l_ != "dam" else ()):
            feld(f"{l_}_{c}")
    feld("box_mean"), feld("box_runs"), feld("box_dev"), feld("chg_jockey_score")
    feld("trainer_sprung"), feld("besitzer_sprung"), feld("trainer_reise_km"), feld("box_stil_dev"), feld("box_stil_runs")
    for c in ("bahn_vorne", "bahn_vorne_runs", "bahn_endspurt", "bahn_endspurt_runs", "stil_x_vorne", "endspeed_x_endspurt"):
        feld(c)
    for l_ in ("sire", "dam_sire"):
        feld(f"{l_}_going_pref"), feld(f"{l_}_going_pass")
    # Box × Laufstil: Boxdrittel (innen/Mitte/außen) und Stil – im Stand der tatsächliche frühe Platz des Laufs, für
    # die Zielzeile der erwartete Stil (Ø frühe Position der letzten Läufe)
    def stil3(e):
        return np.where(np.isnan(e), -1, np.where(e <= rc.VERLAUF_VORNE, 0, np.where(e >= rc.VERLAUF_HINTEN, 2, 1)))
    q_box = np.nan_to_num(box_rang0 / np.maximum(box_n, 1), nan=-1.0)            # Rang unter den Startern: 0 … < 1
    drittel = np.where(q_box >= 0, np.minimum(np.floor(q_box * 3), 2), -1).astype(int)
    stil_lauf, stil_heute = stil3(werte["early_pct"]), stil3(F["early"])
    box_stil: dict = {}
    # Heimatbahn des Trainers: Bahn mit den meisten Startern in den VERB_TAGE davor; Lage je Bahn (bahn_orte)
    lage = {c_: bahn_orte.koordinaten(c_) for c_ in set(course) if c_ is not None}
    trainer_bahn: dict = {}                              # Trainer -> [deque (Tag, Bahn), Counter Bahn]
    pen = werte["going_value"]
    pen_top = {l_: {} for l_ in ("sire", "dam_sire")}    # Schlüssel -> [Summe Penetrometer, Anzahl] der Spitzenläufe
    pen_pop = [0.0, 0]                                   # dasselbe über alle Spitzenläufe
    pen_all = {l_: {} for l_ in ("sire", "dam_sire")}    # Schlüssel -> [Summe Penetrometer, Anzahl] aller Läufe
    verb = {r_: {} for r_ in rollen}                     # Schlüssel -> [deque, n, placed, exp, rp, lp]
    glob = [deque(), 0, 0.0, 0.0]                        # 365-Tage-Schnitt aller Läufe: n, rp, lp
    # Vorlieben je Kategorie (Feldgröße, Layout, Richtung): Pos+ und €/Lauf hängen systematisch an der Kategorie (kleine
    # Felder: mehr Preisgeld je Starter) – Maßstab ist der Schnitt derselben Kategorie, nicht aller Läufe
    kat_basis = {r_: k_ for r_, k_ in (("jockey_feld", _text(h, "feld_klasse")), ("jockey_layout", lay_),
                                       ("jockey_richtung", ric_)) if r_ in rollen}
    glob_kat = {r_: {} for r_ in kat_basis}               # Rolle -> Kategorie -> [deque, n, rp, lp]
    abst = {l_: {} for l_ in linien}                     # Schlüssel -> [n, placed, exp, rp, lp, n3, val3]
    abst_kat = {l_: {"dist": {}, "going": {}} for l_ in linien}   # Schlüssel -> Gruppe -> [n, placed, exp, rp, lp]
    pop_kat = {"dist": {}, "going": {}}                  # Gruppe -> [n, rp, lp] aller Läufe
    g_all = [0, 0.0, 0.0, 0, 0.0]                        # alle Läufe: n, rp, lp, n3, val3
    box: dict = {}
    bahn_vorne: dict = {}                                # Konfiguration -> [n, Σ Pos+] der Läufe von vorn (frühe Position)
    bahn_end: dict = {}                                  # Konfiguration -> [n, Σx, Σy, Σx², Σy², Σxy], x = ΔL600 A, y = Pos+
    alter = werte["age"]
    tage_pos = pd.Series(np.arange(n)).groupby(tag).apply(lambda s: s.to_numpy())

    def kat_score(s, pk):
        if not s[0] or not pk or not pk[0]:
            return np.nan
        return _score(s[1], s[2], s[3], s[4], s[0], pk[1] / pk[0], pk[2] / pk[0])

    for d_, pos in tage_pos.items():
        while glob[0] and glob[0][0][0] < d_ - VERB_TAGE:     # globales Fenster nachziehen
            _, rp_, lp_ = glob[0].popleft()
            glob[1] -= 1; glob[2] -= rp_; glob[3] -= lp_
        g_rp = glob[2] / glob[1] if glob[1] else np.nan
        g_lpw = glob[3] / glob[1] if glob[1] else np.nan
        for kats in glob_kat.values():
            for gk in kats.values():
                while gk[0] and gk[0][0][0] < d_ - VERB_TAGE:
                    _, rp_, lp_ = gk[0].popleft()
                    gk[1] -= 1; gk[2] -= rp_; gk[3] -= lp_

        def verb_score(r_, key, kat=None):
            """Verbindungs-Score (365 Tage, geschrumpft) und Läufe für einen Schlüssel, Stand vor dem Tag d_."""
            s = verb[r_].get(key)
            if s is None:
                return np.nan, np.nan
            q = s[0]
            while q and q[0][0] < d_ - fenster.get(r_, VERB_TAGE):
                _, pl_, ex_, rp_, lp_ = q.popleft()
                s[1] -= 1; s[2] -= pl_; s[3] -= ex_; s[4] -= rp_; s[5] -= lp_
            if not s[1]:
                return np.nan, np.nan
            b_rp, b_lp = g_rp, g_lpw
            if kat is not None:                              # Schnitt derselben Kategorie als Maßstab
                gk = glob_kat[r_].get(kat)
                if gk and gk[1]:
                    b_rp, b_lp = gk[2] / gk[1], gk[3] / gk[1]
            sc = _score(s[2], s[3], s[4], s[5], s[1], b_rp, b_lp)
            return ((s[1] * sc + VERB_K * 100) / (s[1] + VERB_K) if not np.isnan(sc) else np.nan), s[1]

        for i in pos[zm[pos]]:
            for r_, keys in rollen.items():
                F[f"{r_}_score"][i], F[f"{r_}_runs"][i] = verb_score(r_, keys[i], kat_basis[r_][i] if r_ in kat_basis else None)
            tb = trainer_bahn.get(tr_[i]) if tr_[i] is not None else None
            if tb is not None:
                while tb[0] and tb[0][0][0] < d_ - VERB_TAGE:
                    tb[1][tb[0].popleft()[1]] -= 1
                heim = max(tb[1].items(), key=lambda kv: kv[1], default=(None, 0))
                if heim[1] > 0 and course[i] is not None:
                    F["trainer_reise_km"][i] = bahn_orte.km(lage.get(heim[0]), lage.get(course[i]))
            # Boden-Vorliebe der Linie: Ø Penetrometer der Spitzenläufe der Nachkommen minus Ø aller ihrer Läufe,
            # geschrumpft (ABST_K); Passung = Vorliebe × (heute − Ø aller Läufe der Linie)
            for l_ in ("sire", "dam_sire"):
                st_, sa_ = pen_top[l_].get(linien[l_][i]), pen_all[l_].get(linien[l_][i])
                if st_ and sa_ and st_[1] >= GOING_PREF_ABST_MIN:
                    m_a = sa_[0] / sa_[1]
                    vl = (st_[0] / st_[1] - m_a) * st_[1] / (st_[1] + ABST_K)
                    F[f"{l_}_going_pref"][i] = vl
                    if np.isfinite(pen[i]):
                        F[f"{l_}_going_pass"][i] = vl * (pen[i] - m_a)
            if konfig[i] is not None and drittel[i] >= 0 and stil_heute[i] >= 0:
                n_b, s_b = box_stil.get((konfig[i], drittel[i], stil_heute[i]), (0, 0.0))
                F["box_stil_dev"][i] = (s_b + BOX_K * 0.5) / (n_b + BOX_K) - 0.5
                F["box_stil_runs"][i] = n_b
            if letzter_jk[i] is not None:                 # Jockey besser/schlechter als beim letzten Lauf (Score heute)
                F["chg_jockey_score"][i] = F["jockey_score"][i] - verb_score("jockey", letzter_jk[i])[0]
            if alt_trainer[i] is not None:                # neuer Stall besser/schlechter als der vorige (Stand heute)
                F["trainer_sprung"][i] = F["trainer_score"][i] - verb_score("trainer", alt_trainer[i])[0]
            if alt_besitzer[i] is not None:
                F["besitzer_sprung"][i] = F["owner_score"][i] - verb_score("owner", alt_besitzer[i])[0]
            ga_rp = g_all[1] / g_all[0] if g_all[0] else np.nan
            ga_lp = g_all[2] / g_all[0] if g_all[0] else np.nan
            for l_, keys in linien.items():
                s = abst[l_].get(keys[i])
                eigen = abst_pferd.get((keys[i], hid[i])) if l_ == "dam" else None
                if s is not None and eigen is not None:
                    s = [a_ - b_ for a_, b_ in zip(s, eigen)]
                if s is None or not s[0]:
                    continue
                sc = _score(s[1], s[2], s[3], s[4], s[0], ga_rp, ga_lp)
                F[f"{l_}_score"][i] = (s[0] * sc + ABST_K * 100) / (s[0] + ABST_K) if not np.isnan(sc) else np.nan
                F[f"{l_}_epr"][i] = 100 * (s[4] / s[0]) / ga_lp if ga_lp else np.nan
                F[f"{l_}_val3"][i] = 100 * (s[6] / s[5]) / (g_all[4] / g_all[3]) if s[5] and g_all[3] else np.nan
                F[f"{l_}_runs"][i] = s[0]
                if l_ == "dam":
                    continue
                for dim, heute_k in (("dist", dgrp[i]), ("going", going[i])):
                    kats = abst_kat[l_][dim].get(keys[i], {})
                    gesamt = sc
                    werte_k = {}
                    for kk, ks in kats.items():
                        if ks[0] >= ABST_MIN:
                            v = kat_score(ks, pop_kat[dim].get(kk))
                            if not np.isnan(v):
                                werte_k[kk] = (ks[0] * v + ABST_K * gesamt) / (ks[0] + ABST_K) if not np.isnan(gesamt) else v
                    if heute_k in werte_k:
                        F[f"{l_}_best_{dim}"][i] = float(werte_k[heute_k] >= max(werte_k.values()))
            bs = box.get((konfig[i], werte["draw"][i]))
            if bs and bs[0]:
                F["box_mean"][i], F["box_runs"][i] = bs[1] / bs[0], bs[0]
            if konfig[i] is not None and not np.isnan(werte["draw"][i]):  # geschrumpft: wenige Läufe ≈ 0 (Feldmitte)
                n_b, s_b = (bs[0], bs[1]) if bs else (0, 0.0)
                F["box_dev"][i] = (s_b + BOX_K * 0.5) / (n_b + BOX_K) - 0.5
            if konfig[i] is not None:
                # Vorne-Vorteil der Konfiguration: Ø Pos+ der Läufe von vorn minus 0,5 (geschrumpft); × Laufstil heute
                n_v, s_v = bahn_vorne.get(konfig[i], (0, 0.0))
                F["bahn_vorne"][i], F["bahn_vorne_runs"][i] = (s_v + BAHN_K * 0.5) / (n_v + BAHN_K) - 0.5, n_v
                if np.isfinite(F["early"][i]):
                    F["stil_x_vorne"][i] = F["bahn_vorne"][i] * (0.5 - F["early"][i])
                # Endspurt-Gewicht: Korrelation Schlusstempo (ΔL600 A) mit Pos+ in dieser Konfiguration; × Endspeed
                e_ = bahn_end.get(konfig[i])
                if e_ and e_[0] >= ENDSPURT_MIN:
                    vx, vy = e_[3] - e_[1] ** 2 / e_[0], e_[4] - e_[2] ** 2 / e_[0]
                    if vx > 0 and vy > 0:
                        F["bahn_endspurt"][i] = (e_[5] - e_[1] * e_[2] / e_[0]) / np.sqrt(vx * vy)
                        F["endspeed_x_endspurt"][i] = F["dl600"][i] * F["bahn_endspurt"][i]
                F["bahn_endspurt_runs"][i] = e_[0] if e_ else 0
        # Tag fertig: Ergebnisse in den Stand übernehmen (heutige Zeilen nie)
        for i in pos[~hm[pos] & (ext_[pos] == 0)]:          # externe Läufe zählen nicht für Verbindungen/Basis
            pl_, ex_, rp_, lp_ = (np.nan_to_num(placed[i]), np.nan_to_num(expp[i]), np.nan_to_num(rp0[i]),
                                  np.nan_to_num(lp[i]))
            if np.isnan(rp0[i]):
                continue
            glob[0].append((d_, rp_, lp_)); glob[1] += 1; glob[2] += rp_; glob[3] += lp_
            for r_, karr in kat_basis.items():
                if karr[i] is not None:
                    gk = glob_kat[r_].setdefault(karr[i], [deque(), 0, 0.0, 0.0])
                    gk[0].append((d_, rp_, lp_)); gk[1] += 1; gk[2] += rp_; gk[3] += lp_
            for r_, keys in rollen.items():
                if keys[i] is None:
                    continue
                s = verb[r_].setdefault(keys[i], [deque(), 0, 0.0, 0.0, 0.0, 0.0])
                s[0].append((d_, pl_, ex_, rp_, lp_)); s[1] += 1; s[2] += pl_; s[3] += ex_; s[4] += rp_; s[5] += lp_
            drei = alter[i] == 3 and not np.isnan(werte["valeur"][i])
            g_all[0] += 1; g_all[1] += rp_; g_all[2] += lp_
            if drei:
                g_all[3] += 1; g_all[4] += werte["valeur"][i]
            for dim, kk in (("dist", dgrp[i] if alter[i] != 2 else None), ("going", going[i])):
                if kk is not None:
                    pk = pop_kat[dim].setdefault(kk, [0, 0.0, 0.0])
                    pk[0] += 1; pk[1] += rp_; pk[2] += lp_
            for l_, keys in linien.items():
                if keys[i] is None:
                    continue
                s = abst[l_].setdefault(keys[i], [0, 0.0, 0.0, 0.0, 0.0, 0, 0.0])
                s[0] += 1; s[1] += pl_; s[2] += ex_; s[3] += rp_; s[4] += lp_
                if drei:
                    s[5] += 1; s[6] += werte["valeur"][i]
                if l_ == "dam":
                    e_ = abst_pferd.setdefault((keys[i], hid[i]), [0, 0.0, 0.0, 0.0, 0.0, 0, 0.0])
                    e_[0] += 1; e_[1] += pl_; e_[2] += ex_; e_[3] += rp_; e_[4] += lp_
                    if drei:
                        e_[5] += 1; e_[6] += werte["valeur"][i]
                    continue
                for dim, kk in (("dist", dgrp[i] if alter[i] != 2 else None), ("going", going[i])):
                    if kk is not None:
                        ks = abst_kat[l_][dim].setdefault(keys[i], {}).setdefault(kk, [0, 0.0, 0.0, 0.0, 0.0])
                        ks[0] += 1; ks[1] += pl_; ks[2] += ex_; ks[3] += rp_; ks[4] += lp_
            if konfig[i] is not None and not np.isnan(werte["draw"][i]):
                bs = box.setdefault((konfig[i], werte["draw"][i]), [0, 0.0])
                bs[0] += 1; bs[1] += rp_
            if konfig[i] is not None and stil_lauf[i] == 0:
                bv = bahn_vorne.setdefault(konfig[i], [0, 0.0])
                bv[0] += 1; bv[1] += rp_
            if konfig[i] is not None and np.isfinite(werte["d_L600_A"][i]):
                x_ = werte["d_L600_A"][i]
                be = bahn_end.setdefault(konfig[i], [0, 0.0, 0.0, 0.0, 0.0, 0.0])
                be[0] += 1; be[1] += x_; be[2] += rp_; be[3] += x_ * x_; be[4] += rp_ * rp_; be[5] += x_ * rp_
            if konfig[i] is not None and drittel[i] >= 0 and stil_lauf[i] >= 0:
                k_bs = (konfig[i], drittel[i], stil_lauf[i])
                n_b, s_b = box_stil.get(k_bs, (0, 0.0))
                box_stil[k_bs] = (n_b + 1, s_b + rp_)
            if tr_[i] is not None and course[i] is not None:
                tb = trainer_bahn.setdefault(tr_[i], [deque(), Counter()])
                tb[0].append((d_, course[i])); tb[1][course[i]] += 1
            if np.isfinite(pen[i]) and np.isfinite(rp0[i]):
                for l_ in ("sire", "dam_sire"):
                    if linien[l_][i] is not None:
                        sa_ = pen_all[l_].setdefault(linien[l_][i], [0.0, 0])
                        sa_[0] += pen[i]; sa_[1] += 1
            if np.isfinite(pen[i]) and rp0[i] >= FORM_TOP:
                pen_pop[0] += pen[i]; pen_pop[1] += 1
                for l_ in ("sire", "dam_sire"):
                    if linien[l_][i] is not None:
                        st_ = pen_top[l_].setdefault(linien[l_][i], [0.0, 0])
                        st_[0] += pen[i]; st_[1] += 1
    F["trainer_form"] = F["trainer_30_score"] - F["trainer_score"]            # Stall gerade besser/schlechter als im Jahr
    # Stallgefährten: 1, wenn das Pferd im Rennen den besten Jockey (Score) seines Stalls hat – Nummer 1 des Trainers
    js = pd.Series(F["jockey_score"])
    st_max = js.groupby([rid, pd.Series(tr_, dtype=object).fillna("?").to_numpy()]).transform("max").to_numpy()
    F["stall_erster"] = np.where((F["stall_im_rennen"] > 0) & np.isfinite(F["jockey_score"]),
                                 (F["jockey_score"] >= st_max - 1e-9).astype(float), np.nan)
    F["jockey_form"] = F["jockey_30_score"] - F["jockey_score"]
    log(f"  Verbindungen, Abstammung, Startbox: {time.time() - t1:.0f} s")

    # ---- Duell-Rang wie die Kachel (direkte und indirekte Duelle vor dem Renntag) ------------------------------
    for c in ("duel_score", "duel_rank_rel", "duel_weight"):
        feld(c)
    if duelle:
        import hypothesen_backtest as hb
        t2 = time.time()
        dm = hb.duell_merkmale(h, pd.Series(zm, index=h.index), log_alle=5000 if log else 0)
        dm = dm.reindex(h.index)
        F["duel_score"] = dm["duel_score"].to_numpy(dtype=float)
        F["duel_rank_rel"] = (dm["duel_rank"] / dm["duel_of"]).to_numpy(dtype=float)
        F["duel_weight"] = dm["duel_weight"].to_numpy(dtype=float)
        log(f"  Duelle: {time.time() - t2:.0f} s")

    F.pop("f1_tage", None)                               # identisch mit days
    # Bahn-Eigenschaften aus bahn_profil.PROFIL (geprüfte Recherche; leer, solange eine Bahn nicht eingetragen ist)
    pcs = _text(h, "parcours_norm")
    prof_cache: dict = {}
    for c in ("bahn_umfang", "bahn_zielgerade", "bahn_kurve_rechts", "bahn_wellig", "bahn_ziel_ansteigend",
              "bahn_gerade", "bahn_groesse", "endspeed_x_zielgerade", "box_x_groesse"):
        feld(c)
    for i in np.flatnonzero(zm):
        k_ = (course[i], pcs[i])
        if k_ not in prof_cache:
            prof_cache[k_] = bahn_profil.profil(course[i], pcs[i]) if course[i] is not None else None
        pr = prof_cache[k_]
        if not pr:
            continue
        ja = lambda v: np.nan if v is None else float(bool(v))
        F["bahn_umfang"][i] = pr.get("umfang_m") if pr.get("umfang_m") is not None else np.nan
        F["bahn_zielgerade"][i] = pr.get("zielgerade_m") if pr.get("zielgerade_m") is not None else np.nan
        F["bahn_kurve_rechts"][i] = np.nan if pr.get("kurve") is None else float(pr["kurve"] == "rechts")
        F["bahn_wellig"][i] = np.nan if pr.get("profil") is None else float(pr["profil"] == "wellig")
        F["bahn_ziel_ansteigend"][i], F["bahn_gerade"][i] = ja(pr.get("ziel_ansteigend")), ja(pr.get("gerade_bahn"))
        F["bahn_groesse"][i] = {"klein": 0.0, "mittel": 1.0, "groß": 2.0}.get(pr.get("groesse"), np.nan)
        F["endspeed_x_zielgerade"][i] = F["dl600"][i] * F["bahn_zielgerade"][i] / 100
        F["box_x_groesse"][i] = F["draw_rel"][i] * (2.0 - F["bahn_groesse"][i])    # außen auf kleiner Bahn: groß
    out = pd.DataFrame(F, index=idx)
    kat.update({f"f{k}_typ": v for k, v in f_typ.items()})
    for c, v in kat.items():
        out[c] = v
    out = pd.concat([out.loc[idx[zm]], zusatz_merkmale(h, ziel_maske, heute, log=log).loc[idx[zm]]], axis=1)
    log(f"Merkmale: {len(out):,} Starter × {out.shape[1]} Spalten in {time.time() - t0:.0f} s")
    return out.reindex(ziel_maske[ziel_maske].index)


def _kategorien(X: pd.DataFrame, stufen: dict | None = None) -> tuple[pd.DataFrame, dict]:
    """Kategorische Spalten als pandas-Kategorie mit festen Stufen (aus dem Training)."""
    X = X.copy()
    stufen = dict(stufen or {})
    for c in (list(stufen) if stufen else KATEGORISCH):     # gespeichertes Modell: seine eigenen Kategorien
        if c not in X:
            X[c] = None
        werte = X[c].astype(object).where(X[c].notna(), None)
        if c not in stufen:
            stufen[c] = sorted({str(v) for v in werte if v is not None})
        X[c] = pd.Categorical(werte.map(lambda v: str(v) if v is not None else None), categories=stufen[c])
    return X, stufen


def _rang_im_feld(X: pd.DataFrame, c: str, r: pd.Series) -> None:
    """Spalten c_rk (Rang im Feld 0 … 1) und c_dz (Abstand zum Feldschnitt) in X anlegen; r: race_id je Zeile."""
    v = pd.to_numeric(X[c], errors="coerce")
    g = v.groupby(r)
    rang, anz = g.rank(method="average"), g.transform("count")
    X[f"{c}_rk"] = ((rang - 1) / (anz - 1)).where(anz > 1)
    X[f"{c}_dz"] = v - g.transform("mean")


def _gegner_ratings(X: pd.DataFrame, c: str, r: np.ndarray) -> tuple[pd.Series, pd.Series]:
    """Rating c je Starter und dasselbe mit dem Mittel der bekannten Ratings im Feld, wo es fehlt. Hat weniger als die
    Hälfte der Starter das Rating, ist das zweite für das ganze Rennen leer. r: race_id je Zeile."""
    s = pd.to_numeric(X[c], errors="coerce").astype(float) if c in X else pd.Series(np.nan, index=X.index)
    g = s.groupby(r)
    return s, s.fillna(g.transform("mean")).where(2 * g.transform("count") >= g.transform("size"))


def gegner_beta(X: pd.DataFrame, rennen, won) -> dict[str, float | None]:
    """Je Rating s das beta mit Siegchance = Softmax(beta · s) je Rennen (Maximum-Likelihood, nur Rennen mit genau einem
    Sieger). X: ganze Rennen aus dem Lern-Abschnitt. None, wenn sich beta nicht schätzen lässt."""
    r = np.asarray(rennen).astype(str)
    won = pd.to_numeric(pd.Series(np.asarray(won)), errors="coerce").fillna(0).to_numpy(dtype=float)
    ein_sieger = pd.Series(won).groupby(r).transform("sum").to_numpy() == 1
    beta: dict[str, float | None] = {}
    for c in GEGNER_RATINGS:
        s = _gegner_ratings(X, c, r)[1].to_numpy()
        ok = ein_sieger & np.isfinite(s)
        z = _skala_im_rennen(s[ok], r[ok], "roh")
        sd = float(z.std()) if ok.any() else 0.0            # auf Streuung 1 gebracht, damit das Newton-Verfahren sicher läuft
        beta[c] = _a_schaetzen(z / sd, won[ok], r[ok]) / sd if sd > 1e-9 else None
    return beta


def gegner_merkmale(X: pd.DataFrame, rennen: pd.Series, beta: dict[str, float | None]) -> pd.DataFrame:
    """Zwölf Merkmale, wie stark die Gegner im Feld sind (#370). X: ganze Rennen; beta: gegner_beta vom Lern-Abschnitt.
    Je Rating s aus GEGNER_RATINGS:
      geg_<s>_chance   beta · s minus ln der Summe von exp(beta · s) über alle Gegner
      geg_<s>_bester   s minus höchstes s der Gegner (> 0 = Vorsprung des Besten)
      geg_<s>_dritter  s minus dritthöchstes s der Gegner; leer bei weniger als drei Gegnern
    Aus markt_rating: geg_nah (Gegner näher als die halbe Streuung), geg_streuung (Standardabweichung der bekannten Ratings
    im Feld), geg_ohne_rating (Anteil der Gegner ohne Rating, immer gefüllt).
    Gegner ohne Rating zählen mit dem Mittel der bekannten; eigene Werte eines Pferdes ohne Rating bleiben leer. Hat weniger
    als die Hälfte der Starter das Rating, ist bis auf geg_ohne_rating alles daraus leer."""
    r = np.asarray(rennen).astype(str)
    nr = pd.factorize(r)[0]
    zeilen = np.split(np.argsort(nr, kind="stable"), np.cumsum(np.bincount(nr))[:-1]) if len(nr) else []
    F: dict[str, np.ndarray] = {}
    for c in GEGNER_RATINGS:
        s, voll = _gegner_ratings(X, c, r)
        v, b = voll.to_numpy(), beta.get(c)
        chance, bester, dritter = (np.full(len(v), np.nan) for _ in range(3))
        for z in zeilen:
            n = len(z)
            if n < 2 or np.isnan(v[z[0]]):
                continue
            selbst = np.eye(n, dtype=bool)
            G = np.where(selbst, -np.inf, v[z])             # je Zeile ein Pferd, je Spalte ein Gegner
            bester[z] = v[z] - G.max(axis=1)
            if n > 3:
                dritter[z] = v[z] - np.sort(G, axis=1)[:, -3]
            if b is not None:
                E = np.where(selbst, -np.inf, b * v[z])
                hoch = E.max(axis=1)
                chance[z] = b * v[z] - hoch - np.log(np.exp(E - hoch[:, None]).sum(axis=1))
        da = s.notna().to_numpy()
        for name, w in (("chance", chance), ("bester", bester), ("dritter", dritter)):
            F[f"geg_{c}_{name}"] = np.where(da, w, np.nan)
    s, voll = _gegner_ratings(X, "markt_rating", r)
    v, da, g = voll.to_numpy(), s.notna().to_numpy(), s.groupby(r)
    streuung = g.transform("std", ddof=0).where(voll.notna()).to_numpy(dtype=float)
    nah = np.full(len(v), np.nan)
    for z in zeilen:                                         # 1e-9: Rundung in der letzten Stelle entscheidet nicht
        nah[z] = ((np.abs(v[z][:, None] - v[z]) < streuung[z] / 2 - 1e-9) & ~np.eye(len(z), dtype=bool)).sum(axis=1)
    F["geg_nah"] = np.where(da & np.isfinite(v), nah, np.nan)
    F["geg_streuung"] = streuung
    anz = g.transform("size").to_numpy()
    F["geg_ohne_rating"] = (anz - g.transform("count").to_numpy() - ~da) / np.maximum(anz - 1, 1)
    return pd.DataFrame(F, index=X.index)


def feld_relativ(X: pd.DataFrame, rennen: pd.Series, datum: pd.Series | None = None,
                 gegner: dict[str, float | None] | None = None) -> pd.DataFrame:
    """Je Merkmal aus RELATIV: Rang im Feld (0 = kleinster … 1 = größter Wert, Gleichstand gemittelt) und Abstand zum
    Feldschnitt. Fehlende Werte bleiben NaN und zählen beim Rang und Schnitt nicht mit. rennen: race_id je Zeile von X.
    Dazu Erfahrung im Feld – Anteil der Gegner, die älter sind (feld_aelter) bzw. mehr Starts haben (feld_erfahrener) –
    und mit datum die Jahreszeit (season_doy = Tag im Jahr; z. B. reifen Dreijährige im Lauf der Saison).
    gegner: beta je Rating (gegner_beta) – dann kommen die Gegner-Merkmale dazu (gegner_merkmale).
    Schnell (Sekunden) – läuft deshalb nach dem Zwischenspeicher, im Training wie in der Karte."""
    X = X.copy()
    r = pd.Series(rennen.to_numpy(), index=X.index).astype(str)
    for c in RELATIV:
        if c in X:
            _rang_im_feld(X, c, r)
    X = X.copy()                                          # viele einzeln angehängte Spalten wieder zusammenlegen
    for c, name in (("age", "feld_aelter"), ("runs", "feld_erfahrener")):
        if c not in X:
            continue
        v = pd.to_numeric(X[c], errors="coerce")
        g = v.groupby(r)
        anz = g.transform("count")
        mehr = anz - g.rank(method="max")                      # Gegner mit echt größerem Wert
        X[name] = (mehr / (anz - 1)).where(anz > 1)
    if datum is not None:
        X["season_doy"] = pd.to_datetime(pd.Series(np.asarray(datum), index=X.index)).dt.dayofyear.astype(float)
    if gegner is not None:
        X = pd.concat([X, gegner_merkmale(X, r, gegner)], axis=1)
    return X


# --------------------------------------------------------------------------
# Training
# --------------------------------------------------------------------------
def _bewerten(df: pd.DataFrame, spalte: str) -> dict:
    """Je Rennen: Rangkorrelation Vorhersage ~ Platzanteil, Sieger getroffen, Sieger unter den Top 3.
    Gleichstände zählen anteilig (3 Pferde gleich oben, einer davon Sieger = 1/3 Treffer) – sonst entschiede die
    Zeilenreihenfolge der Historie (nach Einlauf sortiert) und ein Rating mit vielen Gleichständen sähe zu gut aus.
    Rennen, in denen die Spalte überall gleich ist, zählen nicht zur Rangkorrelation."""
    rho, sieg, top3, n = [], 0.0, 0.0, 0
    for _, g in df.groupby("race_id"):
        g = g.dropna(subset=[spalte, "y"])
        if len(g) < 3:
            continue
        n += 1
        v, gewinner = g[spalte].to_numpy(float), g["y"].to_numpy(float) >= 0.999
        if np.ptp(v) > 0 and np.ptp(g["y"].to_numpy(float)) > 0:
            rho.append(g[spalte].rank().corr(g["y"].rank()))
        # Chance, dass der Sieger bei zufälliger Auflösung von Gleichständen unter den ersten k landet:
        # (k − Anzahl echt besser) / Anzahl gleich, begrenzt auf 0..1
        def chance(k: int) -> float:
            return max((min(1.0, max(0.0, (k - (v > w).sum()) / (v == w).sum())) for w in v[gewinner]), default=0.0)
        sieg += chance(1)
        top3 += chance(3)
    return {"rennen": n, "rang_korr": round(float(np.mean(rho)), 3) if rho else None,
            "sieger_getroffen": round(sieg / n, 3) if n else None, "sieger_in_top3": round(top3 / n, 3) if n else None}


# Merkmale aus Tracking-Daten (nur da, wo es ein Tracking-PDF gab) – für die Abdeckungs-Übersicht im Training
TRACKING_MERKMALE = ["dl600", "db200", "early", "f1_fi", "f1_g800", "f1_weg"]


def abdeckung(X: pd.DataFrame, tage: pd.Series) -> pd.DataFrame:
    """Anteil Starter mit Wert je Jahr – zeigt, ab wann Tracking (und ARR/TR) in der Historie überhaupt vorliegen."""
    spalten = [c for c in TRACKING_MERKMALE + ["arr", "tr", "rtr"] if c in X.columns]
    a = X[spalten].notna().groupby(pd.to_datetime(tage).dt.year.to_numpy()).mean().mul(100).round(0)
    a.insert(0, "starter", X.groupby(pd.to_datetime(tage).dt.year.to_numpy()).size())
    return a


def _z_im_rennen(pred, rennen) -> np.ndarray:
    """Vorhersage als z-Wert im eigenen Rennen (so wie Power daraus entsteht)."""
    s = pd.Series(np.asarray(pred, dtype=float))
    g = s.groupby(np.asarray(rennen))
    sd = g.transform("std", ddof=0)
    return ((s - g.transform("mean")) / sd.where(sd > 0)).fillna(0.0).to_numpy()


UMRECHNUNG = "roh"          # Vorhersage -> Siegchance: Softmax(a × Skala im Rennen). "roh" = Vorhersage minus Rennmittel
#                             (die Streuung im Rennen bleibt erhalten: ein klar überlegenes Pferd bekommt mehr Chance als
#                             der Beste eines ausgeglichenen Feldes); "z" = früherer Stand (jedes Rennen auf Streuung 1).
#                             Rollierende Prüfung 11/2026 (8.582 Rennen): Log-Loss der Mischung 2,0695 -> 2,0494 (z −10).


def _skala_im_rennen(pred, rennen, umrechnung: str | None = None) -> np.ndarray:
    """Vorhersage auf die Skala bringen, aus der die Siegchance entsteht: "roh" = minus Rennmittel, "z" = z-Wert."""
    if (umrechnung or UMRECHNUNG) == "z":
        return _z_im_rennen(pred, rennen)
    s_ = pd.Series(np.asarray(pred, dtype=float))
    return (s_ - s_.groupby(np.asarray(rennen)).transform("mean")).to_numpy()


def _softmax_im_rennen(eta, rennen) -> np.ndarray:
    g = pd.factorize(np.asarray(rennen))[0]
    eta = np.asarray(eta, dtype=float)
    eta = eta - pd.Series(eta).groupby(g).transform("max").to_numpy()
    e = np.exp(eta)
    return e / np.bincount(g, weights=e)[g]


def _a_schaetzen(z, won, rennen, iter_max: int = 50) -> float:
    """Siegchance = Softmax(a × z) je Rennen: a per Maximum-Likelihood (nur Rennen mit genau einem Sieger)."""
    d = pd.DataFrame({"z": z, "w": won, "r": rennen})
    d = d[d.groupby("r")["w"].transform("sum") == 1]
    if d.empty:
        return 1.0
    zz, w, g = d["z"].to_numpy(float), d["w"].to_numpy(float), pd.factorize(d["r"])[0]
    a = 1.0
    for _ in range(iter_max):
        p = _softmax_im_rennen(a * zz, g)
        m1 = np.bincount(g, weights=p * zz)
        grad = (w * zz).sum() - m1.sum()
        hess = -(np.bincount(g, weights=p * zz * zz) - m1 ** 2).sum()
        if hess >= 0:
            break
        schritt = grad / hess
        a -= schritt
        if abs(schritt) < 1e-8:
            break
    return float(a)


def markt_test(pred, rennen, won, odds, a: float | None = None, umrechnung: str | None = None) -> dict:
    """Siegchance aus Power (Softmax(a × Skala im Rennen), a geschätzt; Skala siehe UMRECHNUNG) gegen den Markt
    (1/Quote, je Rennen normiert): mittlerer Log-Loss des Siegers (kleiner = besser) und bedingtes Logit mit
    ln(Marktchance) und der Power-Skala. power_koef > 0 mit |z| ≥ 2: Power weiß etwas, das die Endquote noch nicht
    enthält (power_koef: bei "roh" der Exponent auf die Power-Siegchance neben dem Markt, bei "z" je Streuung im Rennen)."""
    import hypothesen_backtest as hb
    rennen = np.asarray(rennen).astype(str)
    z = _skala_im_rennen(pred, rennen, umrechnung)
    won = np.asarray(won, dtype=float)
    inv = pd.Series(np.where(np.asarray(odds, dtype=float) > 1, 1.0 / np.asarray(odds, dtype=float), np.nan))
    p_mkt = (inv / inv.groupby(rennen).transform("sum")).to_numpy()
    d = pd.DataFrame({"race_id": rennen, "won": won, "z": z, "p_mkt": p_mkt})
    d = d[d.groupby("race_id")["p_mkt"].transform(lambda s: s.notna().all())]       # nur Rennen mit allen Quoten
    d = d[d.groupby("race_id")["won"].transform("sum") == 1]
    if d.empty:
        return {}
    a = _a_schaetzen(d["z"], d["won"], d["race_id"]) if a is None else float(a)   # a vorgegeben: aus der Validierung
    p_mod = _softmax_im_rennen(a * d["z"].to_numpy(), d["race_id"])
    sieger = d["won"].to_numpy() == 1
    if (umrechnung or UMRECHNUNG) != "z":                # "roh": a × Skala = ln Siegchance (bis auf eine Konstante je
        d["z"] = a * d["z"]                              # Rennen) -> power_koef ist der Exponent auf die Power-Chance
    d["ln_p"] = np.log(d["p_mkt"])
    cl = hb.clogit(d, ["z"]).set_index("variable")
    return {"rennen": int(d["race_id"].nunique()), "a": round(a, 3),
            "logloss_power": round(float(-np.log(p_mod[sieger]).mean()), 4),
            "logloss_markt": round(float(-np.log(d["p_mkt"].to_numpy()[sieger]).mean()), 4),
            "markt_koef": float(cl.loc["ln p_mkt (Markt)", "koef"]),
            "power_koef": float(cl.loc["z", "koef"]) if "z" in cl.index else None,
            "power_z": float(cl.loc["z", "z"]) if "z" in cl.index else None}


def vorn_stufe(y) -> np.ndarray:
    """Ziel „vorn“ aus dem Platzanteil: 0 hinten, 1 ab 0,7, 2 ab 0,8, 3 ab 0,9, 4 Sieg (Platzanteil 1)."""
    y = np.asarray(y, dtype=float)
    s = sum((y >= g - 1e-9).astype(int) for g in VORN_GRENZEN)
    return np.where(y >= 1 - 1e-9, len(VORN_GRENZEN) + 1, s).astype(int)


def _clogit_np(F: np.ndarray, w: np.ndarray, g, iter_max: int = 100) -> np.ndarray:
    """Bedingtes Logit je Rennen: Siegchance ∝ exp(F·b), b per Maximum-Likelihood (Newton)."""
    G = pd.factorize(np.asarray(g))[0]
    b = np.full(F.shape[1], 0.5)
    for _ in range(iter_max):
        p = _softmax_im_rennen(F @ b, G)
        EF = np.zeros((G.max() + 1, F.shape[1]))
        np.add.at(EF, G, p[:, None] * F)
        grad = (w[:, None] * F).sum(0) - EF.sum(0)
        H = -(np.einsum("i,ij,ik->jk", p, F, F) - EF.T @ EF)
        try:
            schritt = np.linalg.solve(H, grad)
        except np.linalg.LinAlgError:
            break
        b -= schritt
        if np.abs(schritt).max() < 1e-9:
            break
    return b


def power_mix_staerke(p_reg, p_sieg, exp_reg: float, exp_sieg: float, p_cat=None, exp_cat: float = 0.0) -> np.ndarray:
    """Stärke der Power-Mischung ohne Markt: exp_reg · log p_Power + exp_sieg · log p_Power-sieg (+ exp_cat · log
    p_CatBoost) (Softmax je Rennen = Siegchance, z im Rennen = Power). Exponent 0: Quelle fehlt (p darf None sein)."""
    lg = lambda p_: np.log(np.clip(np.asarray(p_, dtype=float), 1e-6, 1))
    s = exp_reg * lg(p_reg)
    if exp_sieg:
        s = s + exp_sieg * lg(p_sieg)
    if exp_cat:
        s = s + exp_cat * lg(p_cat)
    return s


def _clogit_offset(off, F, w, g, l2: float, iter_max: int = 50) -> np.ndarray:
    """Bedingtes Logit mit festem Ausgangswert off (log der bisherigen Siegchance) und L2-Schrumpfung der Gewichte."""
    G = pd.factorize(np.asarray(g))[0]
    b = np.zeros(F.shape[1])
    for _ in range(iter_max):
        p = _softmax_im_rennen(off + F @ b, G)
        EF = np.zeros((G.max() + 1, F.shape[1]))
        np.add.at(EF, G, p[:, None] * F)
        grad = (w[:, None] * F).sum(0) - EF.sum(0) - l2 * b
        H = -(np.einsum("i,ij,ik->jk", p, F, F) - EF.T @ EF) - l2 * np.eye(F.shape[1])
        schritt = np.linalg.solve(H, grad)
        b -= schritt
        if np.abs(schritt).max() < 1e-9:
            break
    return b


def kommentar_anwenden(p, K: np.ndarray, rennen, b: dict, namen=None) -> np.ndarray:
    """Faire Siegchance mit Korrektur: p ∝ p · exp(Σ b_g · Merkmal_g) je Rennen (Kommentar-Merkmale km.MERKMALE aus
    den früheren Läufen, mit namen auch die Prognose-Merkmale); fehlende Merkmale und Gewichte zählen 0."""
    namen = list(km.MERKMALE) if namen is None else list(namen)
    F = np.nan_to_num(np.asarray(K, dtype=float)) @ np.array([b.get(g, 0.0) for g in namen])
    return _softmax_im_rennen(np.log(np.clip(np.asarray(p, dtype=float), 1e-9, 1)) + F, np.asarray(rennen))


def kommentar_schicht(p, K: np.ndarray, rennen, won, datum, namen=None, l2: float | None = None) -> dict:
    """Korrekturschicht auf die faire Siegchance p (Kommentar-Merkmale km.MERKMALE, mit namen auch die Prognose): Gewichte
    je Merkmal per bedingtem Logit mit p als festem Ausgangswert, geschrumpft (l2).
    Prüfung rollierend: Rennen nach Wochen; jede Woche wird mit Gewichten aus allen Wochen DAVOR vorhergesagt (wie auf
    der Karte), sobald davor mindestens SCHICHT_MIN_LERN Rennen liegen. Gepaarter Test (Log-Loss des Siegers mit gegen
    ohne Schicht) über alle so geprüften Rennen; übernommen bei z ≤ KOMMENTAR_Z, dann Gewichte aus allen Rennen."""
    namen = list(km.MERKMALE) if namen is None else list(namen)
    l2 = KOMMENTAR_L2 if l2 is None else l2
    d = pd.DataFrame({"r": np.asarray(rennen).astype(str), "w": np.nan_to_num(np.asarray(won, dtype=float)),
                      "p": np.asarray(p, dtype=float), "t": pd.to_datetime(np.asarray(datum))})
    K = np.asarray(K, dtype=float)
    info = pd.Series(~np.isnan(K).all(axis=1)).groupby(d["r"].to_numpy()).transform("any").to_numpy()
    d = d[info & (d.groupby("r")["w"].transform("sum") == 1).to_numpy()]
    K = K[d.index.to_numpy()]
    rennen_t = d.groupby("r")["t"].min().sort_values()
    n_r = len(rennen_t)
    out = {"rennen_mit_daten": int(n_r), "uebernommen": False}
    if n_r < KOMMENTAR_MIN_RENNEN:
        out["grund"] = f"zu wenige Rennen mit Daten (ab {KOMMENTAR_MIN_RENNEN})"
        return out
    off, F, w, r = np.log(np.clip(d["p"].to_numpy(), 1e-9, 1)), np.nan_to_num(K), d["w"].to_numpy(), d["r"].to_numpy()
    woche = pd.to_datetime(d["r"].map(rennen_t)).dt.to_period("W").to_numpy()
    diffs, wochen = [], 0
    for wo in sorted(set(woche)):
        vor, hier = woche < wo, woche == wo
        if pd.Series(r[vor]).nunique() < SCHICHT_MIN_LERN:
            continue
        b = _clogit_offset(off[vor], F[vor], w[vor], r[vor], l2)
        neu = _softmax_im_rennen(off[hier] + F[hier] @ b, r[hier])
        s_ = w[hier] == 1
        diffs.append(-np.log(neu[s_]) + off[hier][s_])
        wochen += 1
    diff = np.concatenate(diffs) if diffs else np.array([])
    if len(diff) < 2:
        out["grund"] = f"zu wenige Prüfrennen (Lernen erst ab {SCHICHT_MIN_LERN} Rennen davor)"
        return out
    se = float(diff.std(ddof=1) / np.sqrt(len(diff)))
    z = float(diff.mean() / se) if se > 0 else 0.0
    b_alle = _clogit_offset(off, F, w, r, l2)
    out.update({"rennen_pruefen": int(len(diff)), "wochen_geprueft": wochen,
                "gewichte_alle": {g: round(float(v), 3) for g, v in zip(namen, b_alle)},
                "pruef_differenz": round(float(diff.mean()), 4), "pruef_se": round(se, 4), "pruef_z": round(z, 2),
                "uebernommen": bool(z <= KOMMENTAR_Z and diff.mean() < 0)})
    if out["uebernommen"]:
        out["gewichte"] = {g: round(float(v), 4) for g, v in zip(namen, b_alle)}
    return out


def value_fair_mix(oos: pd.DataFrame, teile: dict) -> dict:
    """Value-Faktor in der fairen Quote: p ∝ p_fair · exp(κ · f) je Rennen (f = Abweichung des Value-Modells vom Markt,
    roh). κ per Maximum-Likelihood auf der Validierung, Likelihood-Quotienten-Test (χ² > MISCH3_LR), gepaarter Test auf
    den Testtagen. teile: {"valid"/"test": DataFrame race_id, horse_id, f, won}; nur Rennen, in denen jeder Starter
    der fairen Siegchance einen Value-Faktor hat."""
    out, daten = {}, {}
    for teil, t in teile.items():
        o = oos[oos["teil"] == teil]
        d = o.merge(t.astype({"race_id": str, "horse_id": str}), on=["race_id", "horse_id"], how="left")
        d = d[d.groupby("race_id")["f"].transform(lambda s_: s_.notna().all())
              & (d.groupby("race_id")["won"].transform("sum") == 1)]
        daten[teil] = d
    dv, dt = daten.get("valid"), daten.get("test")
    if dv is None or dv["race_id"].nunique() < 20:
        return {"uebernommen": False, "grund": "zu wenige Rennen"}
    off = np.log(np.clip(dv["p_fair"].to_numpy(), 1e-9, 1))
    kap = float(_clogit_offset(off, dv[["f"]].to_numpy(), dv["won"].to_numpy(float), dv["race_id"].to_numpy(), 0.0)[0])

    def ll(d, k):
        p_ = _softmax_im_rennen(np.log(np.clip(d["p_fair"].to_numpy(), 1e-9, 1)) + k * d["f"].to_numpy(),
                                d["race_id"].to_numpy())
        return -np.log(p_[d["won"].to_numpy() == 1])
    l0, l1 = ll(dv, 0.0), ll(dv, kap)
    lr = 2 * (l0.sum() - l1.sum())
    out = {"kappa": round(kap, 4), "rennen_valid": int(dv["race_id"].nunique()),
           "logloss_valid_ohne": round(float(l0.mean()), 4), "logloss_valid_mit": round(float(l1.mean()), 4),
           "lr_chi2": round(float(lr), 2), "uebernommen": bool(lr > MISCH3_LR and kap > 0)}
    if dt is not None and dt["race_id"].nunique() > 1:
        dd = ll(dt, kap) - ll(dt, 0.0)
        se = float(dd.std(ddof=1) / np.sqrt(len(dd)))
        out.update({"rennen_test": int(len(dd)), "logloss_test_ohne": round(float(ll(dt, 0.0).mean()), 4),
                    "logloss_test_mit": round(float(ll(dt, kap).mean()), 4),
                    "gepaart_test": {"differenz": round(float(dd.mean()), 4), "se": round(se, 4),
                                     "z": round(float(dd.mean() / se), 2) if se > 0 else None}})
    return out


def _ein_sieger(p1, p2, rennen, won) -> pd.DataFrame:
    d = pd.DataFrame({"r": np.asarray(rennen).astype(str), "w": np.nan_to_num(np.asarray(won, dtype=float)),
                      "p1": np.asarray(p1, dtype=float), "p2": np.asarray(p2, dtype=float)})
    return d[d.groupby("r")["w"].transform("sum") == 1]


def power_mix_logloss(p1, p2, rennen, won, exp_reg: float, exp_sieg: float) -> dict:
    """Log-Loss des Siegers: Power allein und Power-Mischung (Rennen mit genau einem Sieger)."""
    d = _ein_sieger(p1, p2, rennen, won)
    s = d["w"].to_numpy() == 1
    pm_ = _softmax_im_rennen(power_mix_staerke(d["p1"], d["p2"], exp_reg, exp_sieg), d["r"].to_numpy())
    return {"rennen": int(d["r"].nunique()), "logloss_power": round(float(-np.log(d["p1"].to_numpy()[s]).mean()), 4),
            "logloss_mix": round(float(-np.log(pm_[s]).mean()), 4)}


def power_mix_schaetzen(p1, p2, rennen, won) -> dict:
    """Exponenten der Power-Mischung (ohne Markt) per Maximum-Likelihood auf den Siegern (Validierung) und
    Likelihood-Quotienten-Test gegen Power allein (übernommen bei χ² > MISCH3_LR)."""
    d = _ein_sieger(p1, p2, rennen, won)
    if d["r"].nunique() < 20:
        return {}
    b = _clogit_np(np.log(np.clip(d[["p1", "p2"]].to_numpy(), 1e-6, 1)), d["w"].to_numpy(), d["r"].to_numpy())
    ll = power_mix_logloss(d["p1"], d["p2"], d["r"], d["w"], b[0], b[1])
    lr = 2 * ll["rennen"] * (ll["logloss_power"] - ll["logloss_mix"])
    return {"power": round(float(b[0]), 4), "sieg": round(float(b[1]), 4), **ll, "lr_chi2": round(float(lr), 2),
            "uebernommen": bool(lr > MISCH3_LR)}


def power_mix_cat_schaetzen(p1, p2, p3, rennen, won, basis: dict | None) -> dict:
    """CatBoost als weitere Quelle der Power-Mischung: Exponenten von [Power, Power-sieg (nur wenn die Mischung
    übernommen ist), CatBoost] per Maximum-Likelihood auf der Validierung, Likelihood-Quotienten-Test gegen die bisherige
    Mischung (bzw. Power allein), ein Freiheitsgrad mehr (übernommen bei χ² > MISCH3_LR und Exponent > 0)."""
    mit2 = bool(basis and basis.get("uebernommen"))
    d = pd.DataFrame({"r": np.asarray(rennen).astype(str), "w": np.nan_to_num(np.asarray(won, dtype=float)),
                      "p1": np.asarray(p1, dtype=float), "p2": np.asarray(p2 if mit2 else p1, dtype=float),
                      "p3": np.asarray(p3, dtype=float)})
    d = d[d.groupby("r")["w"].transform("sum") == 1]
    if d["r"].nunique() < 20:
        return {}
    spalten = ["p1", "p2", "p3"] if mit2 else ["p1", "p3"]
    r, s_ = d["r"].to_numpy(), d["w"].to_numpy() == 1
    b = _clogit_np(np.log(np.clip(d[spalten].to_numpy(), 1e-6, 1)), d["w"].to_numpy(), r)
    e = dict(zip(spalten, b))
    alt = (power_mix_staerke(d["p1"], d["p2"], basis["power"], basis["sieg"]) if mit2
           else np.log(np.clip(d["p1"].to_numpy(), 1e-6, 1)))
    neu = power_mix_staerke(d["p1"], d["p2"], e["p1"], e.get("p2", 0.0), d["p3"], e["p3"])
    l0 = float(-np.log(_softmax_im_rennen(alt, r)[s_]).mean())
    l1 = float(-np.log(_softmax_im_rennen(neu, r)[s_]).mean())
    lr = 2 * int(s_.sum()) * (l0 - l1)
    return {"power": round(float(e["p1"]), 4), "sieg": round(float(e.get("p2", 0.0)), 4), "cat": round(float(e["p3"]), 4),
            "rennen": int(d["r"].nunique()), "logloss_ohne_cat": round(l0, 4), "logloss_mit_cat": round(l1, 4),
            "lr_chi2": round(float(lr), 2), "uebernommen": bool(lr > MISCH3_LR and e["p3"] > 0)}


def _cat_matrix(Xk: pd.DataFrame) -> pd.DataFrame:
    """Merkmale für CatBoost: kategorische Spalten als Text (fehlend = „NA“), alles andere als Zahl."""
    Xc = Xk.copy()
    for c in Xc.columns:
        if _ist_text(Xc[c]):
            Xc[c] = pd.Series([str(v) if pd.notna(v) else "NA" for v in Xc[c]], index=Xc.index, dtype=object)
        else:
            Xc[c] = pd.to_numeric(Xc[c], errors="coerce").astype(float)
    return Xc


def _ist_text(s: pd.Series) -> bool:
    return (isinstance(s.dtype, pd.CategoricalDtype) or s.dtype == object or pd.api.types.is_string_dtype(s.dtype))


def _cat_spalten(Xc: pd.DataFrame) -> list[str]:
    return [c for c in Xc.columns if _ist_text(Xc[c])]


def tracking_spalten(spalten) -> tuple[list[str], list[str]]:
    """(Merkmale des Tracking-Teilmodells, davon die eigentlichen Tracking-Merkmale ohne Rahmen und Tempo des Feldes)."""
    trk = [c for c in spalten if _TRACKING_MUSTER.match(c)]
    kern = [c for c in trk if not c.startswith(("pace_", "box_stil"))]
    return trk + [c for c in TRACKING_KONTEXT if c in spalten], kern


def _tracking_matrix(X: pd.DataFrame, spalten: list[str], stufen: dict | None = None):
    """Merkmale des Teilmodells mit festen Kategorien; Rückgabe: Matrix, Kategorien, kategorische Spalten."""
    Xk, st = _kategorien(X[spalten], stufen)
    st = {k: v for k, v in st.items() if k in spalten}
    return Xk[spalten], st, [c for c in KATEGORISCH if c in spalten]


def tracking_wert(X: pd.DataFrame, y: pd.Series, datum: pd.Series, rennen: pd.Series, log=print) -> tuple:
    """Tracking-Wert je Starter (vorhergesagter Platzanteil aus den Tracking-Merkmalen) ohne Blick in die Zukunft: für
    jeden Zeitblock ein Teilmodell aus allen früheren Blöcken (ab TRACKING_MIN_LERN Startern mit Tracking). Starter ohne
    Tracking-Vorgeschichte und frühe Blöcke bleiben leer. Rückgabe: X mit trk_wert, trk_wert_rk, trk_wert_dz und das
    Teilmodell aus allen Zeilen ({booster, spalten, stufen}) – None, wenn es zu wenige Starter mit Tracking gibt."""
    import lightgbm as lgb
    t0 = time.time()
    X = X.copy()
    spalten, kern = tracking_spalten(X.columns)
    X["trk_wert"] = np.nan
    hat = X[kern].notna().any(axis=1).to_numpy() if kern else np.zeros(len(X), bool)
    ok = hat & pd.Series(y).reindex(X.index).notna().to_numpy()
    tage = pd.to_datetime(pd.Series(np.asarray(datum), index=X.index))
    block = tage.dt.to_period(TRACKING_BLOCK).to_numpy()
    yv = pd.Series(y).reindex(X.index).to_numpy(dtype=float)
    if ok.sum() < TRACKING_MIN_LERN:
        log(f"  Tracking-Wert: nur {int(ok.sum())} Starter mit Tracking – kein Teilmodell")
        return _trk_relativ(X, rennen), None
    modelle = 0
    for b in sorted(set(block[hat])):
        vor = ok & (block < b)
        if vor.sum() < TRACKING_MIN_LERN:
            continue
        Xl, st, kat = _tracking_matrix(X[vor], spalten)
        m = lgb.train(TRACKING_PARAMS, lgb.Dataset(Xl, yv[vor], categorical_feature=kat), num_boost_round=TRACKING_RUNDEN)
        hier = hat & (block == b)
        Xp, _, _ = _tracking_matrix(X[hier], spalten, st)
        X.loc[X.index[hier], "trk_wert"] = m.predict(Xp)
        modelle += 1
    Xl, st, kat = _tracking_matrix(X[ok], spalten)
    final = lgb.train(TRACKING_PARAMS, lgb.Dataset(Xl, yv[ok], categorical_feature=kat), num_boost_round=TRACKING_RUNDEN)
    anteil = X["trk_wert"].notna().groupby(tage.dt.year.to_numpy()).mean().mul(100).round(0)
    log(f"  Tracking-Wert: {modelle} Teilmodelle (je {TRACKING_BLOCK}-Block aus den früheren), {len(spalten)} Merkmale, "
        f"{int(ok.sum()):,} Starter mit Tracking, {time.time() - t0:.0f} s; mit Wert je Jahr (%): "
        + ", ".join(f"{j} {v:.0f}" for j, v in anteil.items()))
    return _trk_relativ(X, rennen), {"booster": final, "spalten": spalten, "stufen": st}


def _trk_relativ(X: pd.DataFrame, rennen) -> pd.DataFrame:
    if "trk_wert" not in X:
        X["trk_wert"] = np.nan
    _rang_im_feld(X, "trk_wert", pd.Series(np.asarray(rennen), index=X.index).astype(str))
    return X


def tracking_anwenden(X: pd.DataFrame, rennen, tm: dict) -> pd.DataFrame:
    """Tracking-Wert mit dem gespeicherten Teilmodell (Karte): nur für Starter mit Tracking-Vorgeschichte."""
    X = X.copy()
    spalten = tm["spalten"]
    Xp, _ = _kategorien(X.reindex(columns=spalten), tm["stufen"])
    _, kern = tracking_spalten(spalten)
    hat = X.reindex(columns=kern).notna().any(axis=1).to_numpy()
    X["trk_wert"] = np.where(hat, tm["booster"].predict(Xp[spalten]), np.nan)
    return _trk_relativ(X, rennen)


def _tracking_speichern(trk: dict | None, ordner: Path, haupt: str) -> dict | None:
    """Teilmodell neben dem Hauptmodell speichern (<Stamm>_tracking.txt); Rückgabe: Eintrag für dessen Meta-Datei."""
    datei = f"{Path(haupt).stem}_tracking.txt"
    if not trk:
        (ordner / datei).unlink(missing_ok=True)
        return None
    trk["booster"].save_model(str(ordner / datei))
    return {"datei": datei, "spalten": trk["spalten"], "stufen": trk["stufen"]}


def _tracking_laden(lgb, ordner: Path, meta: dict) -> dict | None:
    tm = meta.get("tracking")
    if not tm or not (ordner / tm["datei"]).exists():
        return None
    return {"booster": lgb.Booster(model_file=str(ordner / tm["datei"])), **tm}


ABBRUCH = ("standard", "sieg", "ndcg")
ZWEIT_DATEI = "power_sieg.txt"   # zweites Power-Modell (Lern-Ziel „sieg“) für die Dreier-Mischung
CAT_DATEI = "power_cat.cbm"      # CatBoost (Lern-Ziel Platzanteil wie Power) als weitere Quelle der Power-Mischung
CAT_PARAMS = dict(loss_function="RMSE", learning_rate=0.05, depth=6, l2_leaf_reg=3.0, od_type="Iter", od_wait=100,
                  random_seed=0, verbose=False, allow_writing_files=False)
OOS_DATEI = "power_oos.parquet"   # faire Siegchance auf Validierung/Test (außerhalb der Lerndaten) für trainieren_wert
KOMMENTAR_L2 = 5.0           # Korrekturschicht Kommentare: Schrumpfung der Gewichte (wenige Daten)
SCHICHT_MIN_LERN = 100       # ... rollierende Prüfung: eine Woche erst prüfen, wenn davor so viele Rennen liegen
KOMMENTAR_MIN_RENNEN = 150   # ... erst ab so vielen Rennen mit Daten (Kommentar-Vorlauf bzw. Prognose)
PROGNOSE_L2 = 2.0            # Prognose-Schicht: Schrumpfung (zwei Merkmale: Prognose-Chance, Anteil der Tipps)
PROGNOSE_NAMEN = ("pr_lp", "pr_tipp")
PROGNOSE_ERLAUBT = False     # PMU-Prognose nie in die faire Quote der Karte übernehmen (Entscheidung des Nutzers,
                             # 29.11.2026): die Schicht wird nur geprüft und berichtet, auch bei großem z
KOMMENTAR_Z = -1.645         # ... übernommen, wenn der gepaarte Test auf dem Prüfteil mindestens so klar ist
MISCH3_LR = 3.84                 # Dreier-Mischung nur bei χ²(1) > 3,84 auf der Validierung (p < 0,05)

# Tracking-Wert: eigenes Teilmodell nur aus den Tracking-Merkmalen (und dem Rahmen des Rennens), gelernt nur auf Startern
# mit Tracking-Vorgeschichte; seine Vorhersage geht als Merkmal trk_wert ins Hauptmodell. Ohne Blick in die Zukunft: je
# Zeitblock (TRACKING_BLOCK) ein Modell aus allen früheren Blöcken. Gespeichert wird das Modell aus allen Zeilen (Karte),
# je Hauptmodell eine eigene Datei (<Stamm>_tracking.txt), da Power und Value auf etwas anderen Zeilen lernen.
TRACKING_BLOCK = "Q"        # Zeitblöcke für die Vorhersage außerhalb der Lerndaten (Quartale)
TRACKING_MIN_LERN = 5000    # Teilmodell erst ab so vielen früheren Startern mit Tracking
TRACKING_RUNDEN = 300
TRACKING_PARAMS = dict(objective="regression", learning_rate=0.05, num_leaves=31, min_data_in_leaf=100,
                       feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=1.0, verbosity=-1)
TRACKING_KONTEXT = ["n_runners", "distance_m", "dist_group", "going", "racetype", "age_group"]
_TRACKING_MUSTER = re.compile(r"^(dl600|db200|early|early_rel|pace_front|pace_early_mean|tr|f[123]_(tr|fi|g800|weg|"
                              r"stride_rel|stride_change|vmax_rel)|vmax_best|vmax_z|vmax_dist|box_stil_dev|box_stil_runs)(_rk|_dz)?$")


def _gruppen_z(pred, G, cnt) -> np.ndarray:
    """Vorhersage als z-Wert im Rennen (G: Rennnummer 0 … k−1, cnt: Starter je Rennen) – schnell, ohne pandas."""
    mu = np.bincount(G, pred) / cnt
    sd = np.sqrt(np.bincount(G, (pred - mu[G]) ** 2) / cnt)
    return np.divide(pred - mu[G], sd[G], out=np.zeros(len(pred)), where=sd[G] > 0)


def sieg_logloss_np(pred, rennen, won, iter_max: int = 30, umrechnung: str | None = None) -> float:
    """Log-Loss des Siegers der Siegchance Softmax(a × Skala im Rennen) je Rennen, a per Maximum-Likelihood (wie
    markt_test, nur schneller) – über Rennen mit genau einem Sieger."""
    G = pd.factorize(np.asarray(rennen))[0]
    pred, won = np.asarray(pred, dtype=float), np.nan_to_num(np.asarray(won, dtype=float))
    cnt = np.bincount(G).astype(float)
    r_ok = np.bincount(G, won) == 1                    # Rennen mit genau einem Sieger
    ok = r_ok[G]
    z = _gruppen_z(pred, G, cnt) if (umrechnung or UMRECHNUNG) == "z" else pred - (np.bincount(G, pred) / cnt)[G]
    a = 1.0
    for _ in range(iter_max):
        eta = a * z
        mx = np.full(len(cnt), -np.inf)
        np.maximum.at(mx, G, eta)
        e = np.exp(eta - mx[G])
        p = e / np.bincount(G, e)[G]
        m1 = np.bincount(G, p * z)
        grad = (won * z)[ok].sum() - m1[r_ok].sum()
        hess = -(np.bincount(G, p * z * z) - m1 ** 2)[r_ok].sum()
        if hess >= 0:
            break
        schritt = grad / hess
        a -= schritt
        if abs(schritt) < 1e-6:
            break
    return float(-np.log(np.clip(p[ok & (won == 1)], 1e-12, 1)).mean())


def ndcg3_np(pred, rennen, y) -> float:
    """NDCG@3 je Rennen (Gewinn VORN_GAIN der Stufe aus dem Platzanteil: nur die Spitze zählt), Ø über die Rennen."""
    G = pd.factorize(np.asarray(rennen))[0]
    gain = np.asarray(VORN_GAIN)[vorn_stufe(y)]
    rab = 1 / np.log2(np.arange(2, 5))

    def dcg(score):
        o = np.lexsort((-np.asarray(score, dtype=float), G))
        g = G[o]
        start = np.r_[0, np.flatnonzero(np.diff(g)) + 1]
        rang = np.arange(len(o)) - np.repeat(start, np.diff(np.r_[start, len(o)]))
        top = rang < 3
        return np.bincount(g[top], gain[o][top] * rab[rang[top]], minlength=G.max() + 1)
    ideal = dcg(gain)
    return float(np.mean(dcg(pred)[ideal > 0] / ideal[ideal > 0]))


def _abbruch_feval(abbruch, rennen, won, y):
    """Eigene Prüf-Metrik für den Abbruch auf der Validierung (LightGBM feval)."""
    rennen, won, y = np.asarray(rennen), np.asarray(won, dtype=float), np.asarray(y, dtype=float)
    if abbruch == "sieg":
        return lambda pred, _d: ("sieg_logloss", sieg_logloss_np(pred, rennen, won), False)
    return lambda pred, _d: ("ndcg3_vorn", ndcg3_np(pred, rennen, y), True)


def _ll_je_rennen(p, rennen, won) -> dict:
    """−log Siegchance des Siegers je Rennen (nur Rennen mit genau einem Sieger): {race_id: Log-Loss}."""
    d = pd.DataFrame({"r": np.asarray(rennen).astype(str), "p": np.asarray(p, dtype=float),
                      "w": np.nan_to_num(np.asarray(won, dtype=float))})
    d = d[d.groupby("r")["w"].transform("sum") == 1]
    s = d[d["w"] == 1].set_index("r")["p"]
    return {k: round(float(-np.log(max(v, 1e-12))), 6) for k, v in s.items()}


def vergleich(a: dict, b: dict, namen=("A", "B"), log=print) -> pd.DataFrame:
    """Gepaarter Vergleich zweier Trainingsläufe (Berichte von pm.trainieren, auch mit speichern=False) auf denselben
    Testrennen: je Rennen Log-Loss A − B, Ø, Standardfehler und z (< 0 = A besser). Weil beide Läufe dieselben Rennen
    sehen, fällt die Schwierigkeit des Rennens heraus – Unterschiede um 0,002 werden sichtbar."""
    zeilen = []
    for teil in ("power",):
        ra, rb = (a.get("je_rennen") or {}).get(teil), (b.get("je_rennen") or {}).get(teil)
        if not ra or not rb:
            continue
        gem = sorted(set(ra) & set(rb))
        d = np.array([ra[k] - rb[k] for k in gem])
        se = float(d.std(ddof=1) / np.sqrt(len(d))) if len(d) > 1 else np.nan
        zeilen.append({"siegchance": teil, "rennen": len(d), f"logloss_{namen[0]}": round(float(np.mean([ra[k] for k in gem])), 4),
                       f"logloss_{namen[1]}": round(float(np.mean([rb[k] for k in gem])), 4),
                       "differenz": round(float(d.mean()), 4), "se": round(se, 4),
                       "z": round(float(d.mean() / se), 2) if se and se > 0 else None,
                       f"anteil_{namen[0]}_besser": round(float((d < 0).mean()), 3)})
    out = pd.DataFrame(zeilen)
    log(f"Gepaarter Vergleich {namen[0]} − {namen[1]} (Log-Loss je Testrennen; < 0 und z ≤ −2: {namen[0]} klar besser):")
    log(out.to_string(index=False) if len(out) else "  keine gemeinsamen Testrennen (Berichte ohne je_rennen?)")
    return out


def _lgb_daten(lgb, Xk, y, rennen, art, ref=None, init=None):
    """LightGBM-Datensatz; für „rang“/„vorn“ nach Rennen gruppiert (Zeilen eines Rennens hintereinander) mit
    Stufen-Ziel, für „sieg“ mit Ziel Sieg 0/1, für „top3“ mit Platz 1–3. init: Ausgangswert je Zeile (Segment-Modelle lernen nur die Korrektur)."""
    if art == "sieg":
        return lgb.Dataset(Xk, (y.to_numpy() >= 1 - 1e-9).astype(float), reference=ref, init_score=init,
                           categorical_feature=KATEGORISCH, free_raw_data=False)
    if art == "top3":
        return lgb.Dataset(Xk, einlauf_stufe(y, rennen), reference=ref, init_score=init,
                           categorical_feature=KATEGORISCH, free_raw_data=False)
    if art in ("rang", "vorn"):
        stufe = np.rint(y.to_numpy() * RANG_STUFEN).astype(int) if art == "rang" else vorn_stufe(y.to_numpy())
        return lgb.Dataset(Xk, stufe, reference=ref, init_score=init,
                           group=rennen.groupby(rennen, sort=False).size().to_numpy(),
                           categorical_feature=KATEGORISCH, free_raw_data=False)
    return lgb.Dataset(Xk, y, reference=ref, init_score=init, categorical_feature=KATEGORISCH, free_raw_data=False)


def _seg_text(X: pd.DataFrame, spalte: str) -> np.ndarray:
    if spalte == "belag" and "going" in X:                 # PSF (Kunststoff) gegen Gras, aus der Bodengruppe
        g = X["going"].astype(object)
        return np.where(g.isna(), None, np.where(g.astype(str).str.upper() == "PSF", "PSF", "Gras")).astype(object)
    return X[spalte].astype(object).where(X[spalte].notna(), None).to_numpy() if spalte in X else np.full(len(X), None)


def markt_je_segment(p_fair, odds, won, rennen, segment) -> pd.DataFrame:
    """Faire Siegchance gegen den Markt je Segment (Testtage): Log-Loss des Siegers (fair, Markt aus 1/Endquote je
    Rennen normiert), Abstand fair − Markt (kleiner = näher am Markt) und im bedingten Logit (ln p_Markt, ln p_fair)
    der Koeffizient der fairen Chance mit z – > 0 und z ≥ 2: das Modell weiß in diesem Segment etwas, das die
    Endquote nicht enthält."""
    import hypothesen_backtest as hb
    q = pd.to_numeric(pd.Series(np.asarray(odds, dtype=float)), errors="coerce")
    d = pd.DataFrame({"race_id": np.asarray(rennen).astype(str), "p": np.asarray(p_fair, dtype=float),
                      "won": np.nan_to_num(np.asarray(won, dtype=float)), "seg": np.asarray(segment, dtype=object)})
    inv = (1 / q).where(q > 1)
    d["pm"] = (inv / inv.groupby(d["race_id"]).transform("sum")).to_numpy()
    d["seg"] = d.groupby("race_id")["seg"].transform("first")
    voll = d.groupby("race_id")["pm"].transform(lambda x: x.notna().all()) & (d.groupby("race_id")["won"].transform("sum") == 1)
    d = d[voll & (d["p"] > 0)].copy()
    d["ln_p"], d["x"] = np.log(d["pm"]), np.log(d["p"])
    zeilen = []
    for s_, t in d.groupby("seg", sort=True):
        if s_ is None:
            continue
        sg = t[t["won"] == 1]
        z = {"segment": s_, "rennen": int(t["race_id"].nunique()),
             "logloss_fair": round(float(-np.log(sg["p"]).mean()), 4), "logloss_markt": round(float(-np.log(sg["pm"]).mean()), 4)}
        z["abstand"] = round(z["logloss_fair"] - z["logloss_markt"], 4)
        try:
            k = hb.clogit(t, ["x"]).set_index("variable")
            z["fair_koef"], z["fair_z"] = float(k.loc["x", "koef"]), float(k.loc["x", "z"])
        except Exception:
            z["fair_koef"] = z["fair_z"] = None
        zeilen.append(z)
    return pd.DataFrame(zeilen)


def _seg_datei(stamm: str, s_: str) -> str:
    return f"{stamm}_seg_{str(s_).lower().replace('+', 'plus').replace(' ', '_')}.txt"


def segment_tabelle(df: pd.DataFrame, segment: np.ndarray, spalten: list[str]) -> pd.DataFrame:
    """Prüfung je Segment (Rennart): Rennen, Rangkorrelation und Sieger getroffen für jede Spalte (Modell, Markt …)."""
    zeilen = []
    for s_ in sorted({v for v in segment if v is not None}):
        t = df[segment == s_]
        z = {"segment": s_, "rennen": int(t["race_id"].nunique())}
        for c in spalten:
            b = _bewerten(t, c)
            z[f"korr_{c}"], z[f"sieger_{c}"] = b["rang_korr"], b["sieger_getroffen"]
        zeilen.append(z)
    return pd.DataFrame(zeilen)


def sieg_ziel(rennen):
    """Eigenes Lern-Ziel „sieg“ (Benter): Siegchance = Softmax der Vorhersage je Rennen, Verlust = −log Siegchance des
    Siegers. Gradient p − Sieg, Hesse p(1 − p); Rennen ohne genau einen Sieger zählen nicht. rennen: race_id je Zeile in
    der Reihenfolge des Datensatzes."""
    G = pd.factorize(np.asarray(rennen))[0]

    def ziel_(pred, data):
        won = data.get_label()
        ok = (np.bincount(G, won) == 1)[G]
        mx = np.full(G.max() + 1, -np.inf)
        np.maximum.at(mx, G, pred)
        e = np.exp(pred - mx[G])
        p = e / np.bincount(G, e)[G]
        return np.where(ok, p - won, 0.0), np.where(ok, np.maximum(p * (1 - p), 1e-6), 1e-6)
    return ziel_


def einlauf_stufe(y, rennen) -> np.ndarray:
    """Label für „top3“: 1, 2, 3 für die ersten drei Plätze, sonst 0. Aus dem Platzanteil y (Rang im Rennen). Bei totem
    Rennen zählen die Plätze ab dem Gleichstand nicht mehr (kein eindeutiger Nächster)."""
    y = pd.Series(np.asarray(y, dtype=float))
    r = np.asarray(rennen)
    rang = y.where(y > 0).groupby(r).rank(ascending=False, method="min")
    # Sieger ist nur y = 1: fehlt sein Ergebnis, ist auch die Reihenfolge dahinter unbekannt
    gueltig = (y >= 1 - 1e-9).groupby(r).transform("sum") == 1
    stufe = np.zeros(len(y))
    for k in range(1, len(EINLAUF_GEWICHTE) + 1):
        ist_k = rang == k
        gueltig &= ist_k.groupby(r).transform("sum") == 1
        stufe[(gueltig & ist_k).to_numpy()] = k
    return stufe


def einlauf_ziel(rennen):
    """Eigenes Lern-Ziel „top3“ (Plackett-Luce): Der Einlauf ist eine Folge von Entscheidungen – wer gewinnt, wer
    gewinnt unter den übrigen (Platz 2), wer danach (Platz 3). Verlust = −Σ Gewicht × log Chance des Pferdes unter den
    noch übrigen, Gewichte EINLAUF_GEWICHTE. Label: einlauf_stufe. Mit nur dem ersten Gewicht = sieg_ziel."""
    G = pd.factorize(np.asarray(rennen))[0]
    n_r = G.max() + 1

    def ziel_(pred, data):
        stufe = data.get_label()
        grad, hess = np.zeros(len(pred)), np.full(len(pred), 1e-6)
        for k, gewicht in enumerate(EINLAUF_GEWICHTE, 1):
            uebrig = (stufe == 0) | (stufe >= k)
            uebrig &= (np.bincount(G, stufe == k, minlength=n_r) == 1)[G]
            if not uebrig.any():
                continue
            g, f = G[uebrig], pred[uebrig]
            mx = np.full(n_r, -np.inf)
            np.maximum.at(mx, g, f)
            e = np.exp(f - mx[g])
            p = e / np.bincount(g, e, minlength=n_r)[g]
            grad[uebrig] += gewicht * (p - (stufe[uebrig] == k))
            hess[uebrig] += gewicht * p * (1 - p)
        return grad, hess
    return ziel_


SOFTMAX_ZIELE = {"sieg": sieg_ziel, "top3": einlauf_ziel}   # eigene Ziele je Rennen, Abbruch nach Log-Loss der Siegchance


class Ensemble:
    """Mehrere LightGBM-Läufe desselben Modells mit verschiedenen Seeds, benutzbar wie ein Booster: Vorhersage und
    Merkmalsbeiträge sind das Mittel der Läufe. Einzelne Läufe schwanken durch die Zufallsauswahl von Zeilen und
    Spalten; das Mittel nicht. laeufe: [(Booster, Baumzahl oder None = alle)]."""

    def __init__(self, laeufe: list):
        self.laeufe = list(laeufe)

    def predict(self, X, **kw) -> np.ndarray:
        return np.mean([b.predict(X, num_iteration=n_, **kw) for b, n_ in self.laeufe], axis=0)

    def feature_importance(self, art: str = "gain") -> np.ndarray:
        return np.sum([b.feature_importance(art) for b, _ in self.laeufe], axis=0)

    @property
    def baeume(self) -> int:                              # typische Baumzahl für den Bericht
        return int(np.median([n_ or b.num_trees() for b, n_ in self.laeufe]))

    @staticmethod
    def seed_params(k: int) -> dict:
        """Zufall des k-ten Laufs; Lauf 0 = Vorgabe von LightGBM (wie vor dem Ensemble). Nicht „seed“: das gälte auch
        für den Datensatz, der dann je Lauf neu gebaut werden müsste."""
        return {"bagging_seed": 1000 + k, "feature_fraction_seed": 2000 + k} if k else {}

    def speichern(self, ordner: Path, datei: str) -> list[str]:
        """Lauf 0 als datei, weitere als <Stamm>_lauf1.txt …; ältere, jetzt überzählige Läufe werden gelöscht."""
        self.loeschen(ordner, datei)
        namen = [datei] + [f"{Path(datei).stem}_lauf{k}.txt" for k in range(1, len(self.laeufe))]
        for (b, n_), name in zip(self.laeufe, namen):
            b.save_model(str(ordner / name), num_iteration=n_)
        return namen

    @staticmethod
    def loeschen(ordner: Path, datei: str) -> None:
        for alt in [ordner / datei, *ordner.glob(f"{Path(datei).stem}_lauf*.txt")]:
            alt.unlink(missing_ok=True)

    @classmethod
    def laden(cls, lgb, ordner: Path, namen: list[str]) -> "Ensemble":
        da = [d_ for d_ in namen if (ordner / d_).exists()]
        if len(da) < len(namen):
            print(f"Power-Modell: {len(namen) - len(da)} von {len(namen)} Läufen fehlen in {ordner} – Mittel der übrigen")
        return cls([(lgb.Booster(model_file=str(ordner / d_)), None) for d_ in da])


def _lgb_params(art, params, rennen=None):
    if art in SOFTMAX_ZIELE:               # eigenes Ziel; Abbruch über den Log-Loss der Siegchance (feval)
        return {**LGB_PARAMS, "objective": SOFTMAX_ZIELE[art](rennen), "metric": "None", **(params or {})}
    if art in ("rang", "vorn"):
        return {**LGB_PARAMS, "objective": "lambdarank", "metric": "ndcg", "eval_at": [3],
                "label_gain": RANG_GAIN if art == "rang" else VORN_GAIN, **(params or {})}
    return {**LGB_PARAMS, **(params or {})}


def _parquet_schreiben(df: pd.DataFrame, pfad: Path) -> None:
    """Parquet erst daneben schreiben und zurücklesen, dann an die Stelle der alten Datei setzen: Ein abgebrochener oder
    unvollständiger Schreibvorgang (Google Drive) lässt die alte Datei heil."""
    neu = pfad.with_name(pfad.name + ".neu")
    df.to_parquet(neu)
    if len(pd.read_parquet(neu, columns=[df.columns[0]])) != len(df):
        raise OSError(f"{neu} unvollständig geschrieben – {pfad.name} bleibt unverändert")
    neu.replace(pfad)


def _merkmale_lesen(pfad: Path) -> pd.DataFrame:
    try:
        return pd.read_parquet(pfad)
    except (OSError, ValueError) as e:                   # pyarrow.ArrowInvalid ist ein ValueError
        raise RuntimeError(
            f"Merkmals-Speicher nicht lesbar ({pfad}, {pfad.stat().st_size / 1e6:.0f} MB). Google Drive liefert eine "
            "gerade geschriebene Datei manchmal erst verspätet: noch einmal versuchen. Bleibt es dabei, in Drive eine "
            "ältere Version der Datei wiederherstellen oder mit neu=True neu bauen (gut 1 h).") from e


def _merkmale_holen(base, hist, out, X, neu, log):
    """Historie laden (falls nötig) und Merkmale aus dem Zwischenspeicher BASE/modelle/merkmale.parquet holen –
    neu gebaut, wenn er fehlt, veraltet ist (MERKMAL_VERSION) oder nicht zur Historie passt. Rückgabe: hist, X, ordner."""
    if hist is None:
        import regel_backtest as rb
        log("Historie laden …")
        hist = rb.laden(Path(base))
    ordner = Path(out) if out else (Path(base) / MODELL_ORDNER if base is not None else None)
    zwischen = ordner / MERKMAL_DATEI if ordner is not None else None
    version = zwischen.with_suffix(".json") if zwischen is not None else None
    if X is None and zwischen is not None and zwischen.exists() and not neu:
        v = json.loads(version.read_text()).get("version") if version.exists() else None
        X = _merkmale_lesen(zwischen)
        sf = zwischen.with_name(SCHLUESSEL_DATEI)
        if v not in (MERKMAL_VERSION, ZUSATZ_VERSION):
            log(f"Zwischengespeicherte Merkmale sind von einer älteren Version ({v}) – baue neu.")
            X = None
        elif sf.exists():
            # Zeilen über (race_id, horse_id) zuordnen: neue externe Läufe verschieben die Zeilennummern der Historie
            alt = pd.read_parquet(sf)
            jetzt = pd.Series(hist.index, index=pd.MultiIndex.from_arrays([hist["race_id"].astype(str),
                                                                          hist["horse_id"].astype(str)]))
            jetzt = jetzt[~jetzt.index.duplicated()]
            neu_idx = jetzt.reindex(pd.MultiIndex.from_arrays([alt["race_id"].astype(str), alt["horse_id"].astype(str)]))
            if neu_idx.isna().any():
                log("Zwischengespeicherte Merkmale passen nicht zur Historie – baue neu.")
                X = None
            else:
                X.index = neu_idx.to_numpy().astype(int)
                log(f"Merkmale aus {zwischen} ({len(X):,} Starter; neu bauen mit neu=True)")
        elif not X.index.isin(hist.index).all():
            log("Zwischengespeicherte Merkmale passen nicht zur Historie – baue neu.")
            X = None
        else:
            log(f"Merkmale aus {zwischen} ({len(X):,} Starter; neu bauen mit neu=True)")
        if X is not None and v == ZUSATZ_VERSION:
            log(f"Merkmale der Version {v}: neue Spalten (Karriere, Halbwertszeiten, Markt-Rating) nachrüsten …")
            maske = pd.Series(hist.index.isin(X.index), index=hist.index)
            X = pd.concat([X, zusatz_merkmale(hist, maske, log=log).reindex(X.index)], axis=1)
            _parquet_schreiben(X, zwischen)
            version.write_text(json.dumps({"version": MERKMAL_VERSION}))
    if X is None:
        log("Merkmale bauen (einmalig, dauert) …")
        X = merkmale(hist, log=log)
        if zwischen is not None:
            zwischen.parent.mkdir(parents=True, exist_ok=True)
            _parquet_schreiben(X, zwischen)
            hist.loc[X.index, ["race_id", "horse_id"]].astype(str).reset_index(drop=True).to_parquet(
                zwischen.with_name(SCHLUESSEL_DATEI))
            version.write_text(json.dumps({"version": MERKMAL_VERSION}))
    return hist, X, ordner


def aufteilung(tage: pd.Series, beginn, ab: str | None = None, aufwaermen: int | None = None) -> dict:
    """Zeitliche Aufteilung: die ersten `aufwaermen` Tage ab Beginn der Historie (und alles vor `ab`) nur Vorgeschichte,
    die übrigen Renntage nach ANTEILE in lernen / validieren / testen. Rückgabe: Masken und Grenzdaten."""
    tage = pd.to_datetime(pd.Series(tage))
    start = pd.Timestamp(beginn) + pd.Timedelta(days=AUFWAERM_TAGE if aufwaermen is None else aufwaermen)
    if ab:
        start = max(start, pd.Timestamp(ab))
    drin = tage >= start
    tg = np.sort(tage[drin].unique())
    if len(tg) < 3:
        raise ValueError(f"Zu wenige Renntage nach dem Aufwärmen (ab {start:%Y-%m-%d}): {len(tg)}")
    g1 = tg[min(max(int(len(tg) * ANTEILE[0]), 1), len(tg) - 2)]
    g2 = tg[min(max(int(len(tg) * (ANTEILE[0] + ANTEILE[1])), 1), len(tg) - 1)]
    g2 = max(g2, tg[np.searchsorted(tg, g1) + 1])
    t = lambda x: f"{pd.Timestamp(x):%Y-%m-%d}"
    return {"drin": drin.to_numpy(), "lern": (drin & (tage < g1)).to_numpy(),
            "valid": ((tage >= g1) & (tage < g2)).to_numpy(), "test": (tage >= g2).to_numpy(),
            "grenzen": {"aufwaermen_bis": t(start), "lernen": f"{t(tg[0])} – {t(tg[np.searchsorted(tg, g1) - 1])}",
                        "validieren": f"{t(g1)} – {t(tg[np.searchsorted(tg, g2) - 1])}", "testen": f"{t(g2)} – {t(tg[-1])}"},
            "test_ab": t(g2)}


def weglassen(X: pd.DataFrame, ohne: list[str] | str | None, log=print) -> pd.DataFrame:
    """Weglass-Test: Spalten, deren Name einem Eintrag gleicht oder mit ihm beginnt (auch _rk/_dz), entfernen."""
    if not ohne:
        return X
    ohne = [ohne] if isinstance(ohne, str) else list(ohne)
    weg = [c for c in X.columns if any(c == o or c.startswith(o) for o in ohne)]
    unbekannt = [o for o in ohne if not any(c == o or c.startswith(o) for c in X.columns)]
    log(f"Weglass-Test: {len(weg)} Spalten ohne {', '.join(ohne)}" + (f" (nicht gefunden: {', '.join(unbekannt)})" if unbekannt else ""))
    return X.drop(columns=weg)


def trainieren(base: Path | None = None, *, hist: pd.DataFrame | None = None, out: Path | None = None,
               X: pd.DataFrame | None = None, params: dict | None = None, runden: int = LGB_RUNDEN,
               ab: str | None = None, neu: bool = False, art: str = "alle", aufwaermen: int | None = None,
               segmente: str | None = None, speichern: bool = True, ohne: list[str] | str | None = None,
               abbruch: str = "standard", tracking: bool = False, zweitmodell: bool = True, catboost: bool = True,
               seeds: int | None = None, sieg_varianten: list | None = None, behalten: dict | None = None,
               gegner: bool = False, log=print) -> dict:
    """Einmal trainieren: Merkmale über die ganze Historie; das erste Jahr (AUFWAERM_TAGE) dient nur als Vorgeschichte,
    die übrigen Renntage zeitlich 60/20/20 (ANTEILE): lernen, validieren (Abbruch, Wahl Regression/Rang, Siegchance-a),
    testen (nur Bericht, gegen den Marktfavoriten und das Rating). Danach auf allen Tagen nach dem Aufwärmen neu lernen
    und speichern.

    ab:  zusätzlich erst ab diesem Datum lernen/prüfen (z. B. "2024-01-01"). Die Merkmale nutzen trotzdem die ganze
         Historie davor (Form, Verbindungen, Abstammung).
    neu: Merkmale neu bauen, auch wenn BASE/modelle/merkmale.parquet schon da ist (nötig nach neuen Renntagen).
    art: "regression" (Platzanteil je Pferd schätzen), "rang" (LightGBM lambdarank: Reihenfolge im ganzen Feld lernen),
         "vorn" (lambdarank nur über die Spitze: Platzanteil ≥ 0,7/0,8/0,9 und Sieg, hinten alles gleich), "beide"
         (regression + rang) oder "alle" – geprüft werden die genannten, gespeichert wird das mit dem kleinsten
         Log-Loss der Siegchance auf der Validierung (Rangkorrelation nur zur Information).
    segmente: "racetype" oder "age_group" – je Segment ein Zusatzmodell, das nur die Korrektur zum gemeinsamen Modell
         lernt; behalten nur, wo es auf der Validierung die Rangkorrelation um SEG_MIN_GEWINN verbessert. Der Bericht
         zeigt je Segment gemeinsam gegen mit Segment-Modell (Validierung und Test).
    speichern=False: nur prüfen und berichten.
    ohne: Merkmale weglassen (Weglass-Test ohne Neubau) – Namen oder Präfixe, z. B. ["formz_pos_vb", "formz_pos_pmu"];
         trifft auch die abgeleiteten _rk/_dz. Mit speichern=False vergleichen, ob der Test-Log-Loss schlechter wird.
    abbruch: wonach das Lernen auf der Validierung abbricht (beste Baumzahl) – "standard" (Regression: quadratischer
         Fehler, Rang/Vorn: NDCG@3 von LightGBM), "sieg" (Log-Loss der Siegchance, dasselbe Maß wie die Modellwahl)
         oder "ndcg" (NDCG@3 mit den Gewinnen von „vorn“: nur die Spitze zählt, auch für die Regression).
    tracking: zusätzlich der Tracking-Wert (tracking_wert: Teilmodell nur aus den Tracking-Merkmalen, je Quartal aus den
         früheren gelernt) als Merkmal trk_wert. Vorgabe False: im Vergleich (Okt. 2026) kein messbarer Gewinn.
    zweitmodell: zusätzlich ein Power-Modell mit Lern-Ziel „sieg“ und die Power-Mischung Power × Power-sieg (= Power
         und faire Siegchance auf der Karte); übernommen nur, wenn sie die Validierung laut Likelihood-Quotienten-Test
         (χ² > MISCH3_LR) verbessert. Ohne Marktquote: die Morgenquote der Karte ist nicht die gespeicherte.
    catboost: zusätzlich CatBoost (Platzanteil, dieselben Merkmale und dieselbe Aufteilung) als weitere Quelle der
         Power-Mischung; übernommen nur nach Likelihood-Quotienten-Test gegen die Mischung ohne CatBoost. Ohne
         installiertes catboost (pip install catboost) läuft alles wie bisher.
    seeds: Ensemble (Vorgabe ENSEMBLE_SEEDS) – so viele LightGBM-Läufe mit verschiedenen Seeds für das gewählte Power-Modell und für das
         Sieg-Modell, Vorhersage = Mittel. Der Bericht („ensemble“) vergleicht es gepaart mit einem einzelnen Lauf.
         seeds=1: ein Lauf wie früher.
    sieg_varianten: Varianten des zweiten Modells als [(Lern-Ziel „sieg“ oder „top3“, Blätter)]; Vorgabe
         SIEG_VARIANTEN. Genommen wird die mit dem kleinsten Log-Loss der Power-Mischung auf der Validierung; der
         Bericht („sieg_varianten“) zeigt alle, auch im Test. [("sieg", 63)] = Stand vor Version 24, ohne Vergleich.
    behalten: Dict, das die nur auf dem Lern-Abschnitt gelernten Modelle aufnimmt (für vorgriff_messen; ohne CatBoost und
         Segment-Modelle), dazu unter „siegchance“ je Starter die Siegchance auf Validierung und Test (neuerungen_testen):
         p aus der Power-Mischung, p_power und p_sieg aus den beiden Modellen einzeln.
    gegner: zusätzlich die Gegner-Merkmale (gegner_merkmale, #370). beta wird nur auf dem Lern-Abschnitt geschätzt und in
         der Meta-Datei gespeichert; Schluss-Training und Karte benutzen es unverändert. Abgeschaltet, solange der
         Vergleichslauf nicht „übernehmen“ ergibt."""
    import lightgbm as lgb
    seeds = ENSEMBLE_SEEDS if seeds is None else int(seeds)
    if seeds < 1:
        raise ValueError("seeds: mindestens 1")
    sieg_varianten = list(SIEG_VARIANTEN if sieg_varianten is None else sieg_varianten)
    if not sieg_varianten or any(z_ not in SOFTMAX_ZIELE for z_, _ in sieg_varianten):
        raise ValueError(f"sieg_varianten: Liste von (Lern-Ziel, Blätter), Lern-Ziel eins von {tuple(SOFTMAX_ZIELE)}")
    if abbruch not in ABBRUCH:
        raise ValueError(f"abbruch: eins von {ABBRUCH}")
    if segmente is not None and segmente not in SEGMENT_SPALTEN:
        raise ValueError(f"segmente: eins von {SEGMENT_SPALTEN}")
    m_datei, m_meta = MODELL_DATEI, META_DATEI
    hist, X, ordner = _merkmale_holen(base, hist, out, X, neu, log)
    y = ziel(hist).reindex(X.index)
    ok = y.notna()
    X, y = X[ok], y[ok]
    beta = None
    if gegner:
        lern = aufteilung(hist.loc[X.index, "date"], rc.historie_beginn(hist), ab, aufwaermen)["lern"]
        beta = gegner_beta(X[lern], hist.loc[X.index[lern], "race_id"], hist.loc[X.index[lern], "won"])
        log("Gegner-Merkmale, beta vom Lern-Abschnitt: " + ", ".join(f"{k} {v}" for k, v in beta.items()))
    X = feld_relativ(X, hist.loc[X.index, "race_id"], hist.loc[X.index, "date"], gegner=beta)
    X = weglassen(X, ohne, log)
    trk = None
    if tracking:
        X, trk = tracking_wert(X, y, hist.loc[X.index, "date"], hist.loc[X.index, "race_id"], log=log)
    tage = pd.to_datetime(hist.loc[X.index, "date"])
    log("Abdeckung je Jahr (% der Starter mit Wert):")
    log(abdeckung(X, tage).to_string())
    auf = aufteilung(tage, rc.historie_beginn(hist), ab, aufwaermen)
    X, y, tage = X[auf["drin"]], y[auf["drin"]], tage[auf["drin"]]
    # nach Datum und Rennen sortieren: für „rang“ müssen die Zeilen eines Rennens zusammenstehen
    rennen = hist.loc[X.index, "race_id"].astype(str)
    reihe = pd.DataFrame({"t": tage, "r": rennen}).sort_values(["t", "r"], kind="stable").index
    X, y, tage, rennen = X.loc[reihe], y.loc[reihe], tage.loc[reihe], rennen.loc[reihe]
    auf = aufteilung(tage, rc.historie_beginn(hist), ab, aufwaermen)
    lern, valid, test = auf["lern"], auf["valid"], auf["test"]
    Xk, stufen = _kategorien(X)
    gr = auf["grenzen"]
    log(f"Aufwärmen bis {gr['aufwaermen_bis']} (nur Vorgeschichte) · lernen {gr['lernen']}: {int(lern.sum()):,} Starter · "
        f"validieren {gr['validieren']}: {int(valid.sum()):,} · testen {gr['testen']}: {int(test.sum()):,}")

    def tafel(maske):
        return pd.DataFrame({"race_id": rennen[maske].to_numpy(), "y": y[maske].to_numpy(),
                             "markt": -pd.to_numeric(hist.loc[X.index[maske], "odds_final"], errors="coerce").to_numpy(),
                             "rating": X.loc[maske, "rating_adj"].to_numpy()})
    pv, pt = tafel(valid), tafel(test)
    arten = list(ARTEN) if art == "alle" else ["regression", "rang"] if art == "beide" else [art]
    if any(a_ not in ARTEN for a_ in arten):
        raise ValueError(f"art: eins von {ARTEN}, 'beide' oder 'alle'")
    if segmente and "sieg" in arten:                     # Segment-Modelle brauchen ein Standard-Ziel
        if art == "sieg":
            raise ValueError("segmente: nicht mit art 'sieg'")
        arten = [a_ for a_ in arten if a_ != "sieg"]
    bericht: dict = {}
    validierung: dict = {}
    modelle = {}
    feval = None
    if abbruch != "standard":
        feval = _abbruch_feval(abbruch, rennen[valid], hist.loc[X.index[valid], "won"], y[valid])
        log(f"Abbruch nach {'Log-Loss der Siegchance' if abbruch == 'sieg' else 'NDCG@3 (Spitze)'} auf der Validierung")
    a_je_art = {}
    daten: dict = {}                                     # Lern-Ziel -> LightGBM-Datensätze (lernen, validieren)
    won_v, won_t = (hist.loc[X.index[m_], "won"].to_numpy() for m_ in (valid, test))
    odds_v, odds_t = (hist.loc[X.index[m_], "odds_final"].to_numpy() for m_ in (valid, test))

    def lerne(a_, laeufe: int = 1, art_: str | None = None, extra: dict | None = None):
        """Modell a_ auf so viele Läufe bringen (schon gelernte bleiben), Vorhersage = Mittel, dazu a und Bericht.
        art_: Lern-Ziel, falls es nicht a_ heißt; extra: abweichende Parameter."""
        if a_ not in modelle:
            art_ = art_ or a_
            p_ = _lgb_params(art_, {**(params or {}), **(extra or {})}, rennen[lern])
            modelle[a_] = {"art": art_, "extra": extra or {}, "ens": Ensemble([]), "p": p_, "v": [], "t": []}
        mo = modelle[a_]
        fe_ = feval
        if mo["art"] in SOFTMAX_ZIELE and fe_ is None:   # eigenes Ziel: Abbruch nach dem Log-Loss der Siegchance
            fe_ = _abbruch_feval("sieg", rennen[valid], won_v, y[valid])
        p_ = {**mo["p"], "metric": "None"} if fe_ is not None else mo["p"]
        if mo["art"] not in daten:
            d_ = _lgb_daten(lgb, Xk[lern], y[lern], rennen[lern], mo["art"])
            daten[mo["art"]] = d_, _lgb_daten(lgb, Xk[valid], y[valid], rennen[valid], mo["art"], ref=d_)
        d_lern, d_val = daten[mo["art"]]
        for k_ in range(len(mo["ens"].laeufe), laeufe):
            m_ = lgb.train({**p_, **Ensemble.seed_params(k_)}, d_lern, num_boost_round=runden, valid_sets=[d_val],
                           feval=fe_, callbacks=[lgb.early_stopping(100, first_metric_only=True, verbose=False)])
            best_ = int(m_.best_iteration or runden)
            mo["ens"].laeufe.append((m_, best_))
            mo["v"].append(m_.predict(Xk[valid], num_iteration=best_))
            mo["t"].append(m_.predict(Xk[test], num_iteration=best_))
        pv[a_], pt[a_] = np.mean(mo["v"], axis=0), np.mean(mo["t"], axis=0)
        mv_ = markt_test(pv[a_].to_numpy(), pv["race_id"].to_numpy(), won_v, odds_v)
        mt_ = markt_test(pt[a_].to_numpy(), pt["race_id"].to_numpy(), won_t, odds_t, a=mv_.get("a"))
        kurz = lambda q_: {"logloss": q_.get("logloss_power"), "power_z": round(q_["power_z"], 1)
                           if q_.get("power_z") is not None else None}
        validierung[f"modell ({a_})"] = {**_bewerten(pv, a_), **kurz(mv_), "baeume": mo["ens"].baeume}
        bericht[f"modell ({a_})"] = {**_bewerten(pt, a_), **kurz(mt_), "baeume": mo["ens"].baeume}
        a_je_art[a_] = mv_.get("a", 1.0)

    def chance(roh_v, roh_t):
        """Siegchancen aus Vorhersagen für Validierung und Test, a auf der Validierung geschätzt."""
        a_ = _a_schaetzen(_skala_im_rennen(roh_v, rv), won_v, rv)
        return tuple(_softmax_im_rennen(a_ * _skala_im_rennen(x_, r_), r_) for x_, r_ in ((roh_v, rv), (roh_t, rt_)))
    for a_ in arten:
        lerne(a_)
    bericht["markt (Endquote)"] = _bewerten(pt, "markt")
    bericht["rating (bereinigt)"] = _bewerten(pt, "rating")
    # Wahl auf der Validierung: kleinster Log-Loss der Siegchance (das, wofür Power am Ende gebraucht wird); die
    # Rangkorrelation über das ganze Feld belohnt auch die Reihenfolge hinten und benachteiligte „vorn“
    sieger = min(arten, key=lambda a_: validierung[f"modell ({a_})"].get("logloss") or np.inf)
    rv, rt_ = pv["race_id"].to_numpy(), pt["race_id"].to_numpy()
    if seeds > 1:
        log(f"Ensemble: {seeds} Läufe je Modell …")
        lerne(sieger, seeds)
    daten.clear()
    m, p = modelle[sieger]["ens"], modelle[sieger]["p"]
    # Segment-Modelle: Korrektur zum gemeinsamen Modell je Rennart, nur wo sie auf der Validierung hilft
    spalte_p = sieger
    seg_bericht, seg_behalten = {}, {}
    if segmente:
        sv = _seg_text(X, segmente)
        roh = m.predict(Xk, raw_score=True)
        korr = roh.copy()
        ps = {**_lgb_params(sieger, params), **SEG_PARAMS}      # Segment-Modelle: Abbruch wie standard
        bew = lambda maske, w: _bewerten(pd.DataFrame({"race_id": rennen[maske].to_numpy(), "y": y[maske].to_numpy(),
                                                       "x": w}), "x")["rang_korr"]
        for s_ in sorted({v for v in sv if v is not None}):
            ms = sv == s_
            l_, v_, t_ = lern & ms, valid & ms, test & ms
            if l_.sum() < SEG_MIN_STARTER or not v_.any() or not t_.any():
                seg_bericht[s_] = {"starter_lernen": int(l_.sum()), "behalten": False, "grund": "zu wenige Starter"}
                continue
            d_l = _lgb_daten(lgb, Xk[l_], y[l_], rennen[l_], sieger, init=roh[l_])
            d_v = _lgb_daten(lgb, Xk[v_], y[v_], rennen[v_], sieger, ref=d_l, init=roh[v_])
            sm = lgb.train(ps, d_l, num_boost_round=runden, valid_sets=[d_v],
                           callbacks=[lgb.early_stopping(100, first_metric_only=True, verbose=False)])
            b_ = int(sm.best_iteration or 0)
            delta = sm.predict(Xk[ms], num_iteration=b_, raw_score=True) if b_ else np.zeros(int(ms.sum()))
            neu_ = roh.copy()
            neu_[ms] += delta
            vb, vs, tb, ts = bew(v_, roh[v_]), bew(v_, neu_[v_]), bew(t_, roh[t_]), bew(t_, neu_[t_])
            halten = b_ > 0 and vb is not None and vs is not None and vs - vb >= SEG_MIN_GEWINN
            seg_bericht[s_] = {"starter_lernen": int(l_.sum()), "baeume": b_, "valid_gemeinsam": vb, "valid_segment": vs,
                               "test_gemeinsam": tb, "test_segment": ts, "behalten": bool(halten)}
            if halten:
                korr[ms] = neu_[ms]
                seg_behalten[s_] = b_
        if seg_behalten:
            pv["segment"], pt["segment"] = korr[valid], korr[test]
            spalte_p = "segment"
            validierung["modell (mit Segmenten)"] = _bewerten(pv, "segment")
            bericht["modell (mit Segmenten)"] = _bewerten(pt, "segment")
        bericht["segmente"] = {"spalte": segmente, "je_segment": seg_bericht}
    # Prüfung je Rennart (gemeinsames Modell bzw. mit Segment-Modellen gegen die Endquote)
    je_art = {}
    for sp in SEGMENT_SPALTEN:
        st = segment_tabelle(pt, _seg_text(X, sp)[test], [spalte_p, "markt"])
        je_art[sp] = st.to_dict("records")
    bericht["je_rennart"] = je_art
    # Siegchance aus Power: a auf der Validierung geschätzt, Test gegen den Markt mit diesem a
    mv = markt_test(pv[spalte_p].to_numpy(), pv["race_id"].to_numpy(), hist.loc[X.index[valid], "won"].to_numpy(),
                    hist.loc[X.index[valid], "odds_final"].to_numpy())
    validierung["markt_test"] = mv
    bericht["markt_test"] = markt_test(pt[spalte_p].to_numpy(), pt["race_id"].to_numpy(),
                                       hist.loc[X.index[test], "won"].to_numpy(),
                                       hist.loc[X.index[test], "odds_final"].to_numpy(), a=mv.get("a"))
    # Power-Mischung ohne Markt: Power (Regression) × Power-sieg – übernommen nur nach Likelihood-Quotienten-Test auf der
    # Validierung; dann ist sie Power auf der Karte, die Siegchance ohne Markt und die Grundlage der fairen Quote
    wv, w_test = won_v, won_t
    a_ = mv.get("a", 1.0)
    p1_v = _softmax_im_rennen(a_ * _skala_im_rennen(pv[spalte_p].to_numpy(), rv), rv)
    p1_t = _softmax_im_rennen(a_ * _skala_im_rennen(pt[spalte_p].to_numpy(), rt_), rt_)
    power_mix, zweit, p2_v, p2_t = {}, None, None, None
    if zweitmodell and spalte_p not in ("sieg", "segment"):
        log(f"Zweites Power-Modell für die Mischung: {len(sieg_varianten)} Variante(n) (Lern-Ziel, Blätter) …")
        # Varianten gegeneinander: Log-Loss der Mischung mit Power auf der Validierung; der Test wird nur berichtet
        tafel_v = []
        for z_, blaetter in sieg_varianten:
            name = f"{z_} {blaetter} Blätter"
            lerne(name, min(seeds, SIEG_VARIANTEN_SEEDS), z_, {"num_leaves": int(blaetter)})
            q_v, q_t = chance(pv[name].to_numpy(), pt[name].to_numpy())
            mix_ = power_mix_schaetzen(p1_v, q_v, rv, wv)
            test_ = power_mix_logloss(p1_t, q_t, rt_, w_test, mix_["power"], mix_["sieg"]) if mix_ else {}
            tafel_v.append({"variante": name, "baeume": modelle[name]["ens"].baeume,
                            "logloss_valid": validierung[f"modell ({name})"]["logloss"],
                            "mischung_valid": mix_.get("logloss_mix"),
                            "logloss_test": bericht[f"modell ({name})"]["logloss"],
                            "mischung_test": test_.get("logloss_mix")})
        wahl = min(tafel_v, key=lambda z: z["mischung_valid"] or z["logloss_valid"] or np.inf)["variante"]
        lerne(wahl, seeds)
        for z_, _ in sieg_varianten:
            daten.pop(z_, None)                          # Datensätze freigeben (Speicher)
        for b_ in (validierung, bericht):                # „sieg“ = Rolle in der Mischung, gleich welche Variante
            b_["modell (sieg)"] = {**b_[f"modell ({wahl})"], "variante": wahl}
            for z in tafel_v:
                b_.pop(f"modell ({z['variante']})")
        modelle["sieg"], a_je_art["sieg"] = modelle[wahl], a_je_art[wahl]
        pv["sieg"], pt["sieg"] = pv[wahl], pt[wahl]
        bericht["sieg_varianten"] = {"gewaehlt": wahl, "tafel": tafel_v}
        a2 = a_je_art["sieg"]
        p2_v = _softmax_im_rennen(a2 * _skala_im_rennen(pv["sieg"].to_numpy(), rv), rv)
        p2_t = _softmax_im_rennen(a2 * _skala_im_rennen(pt["sieg"].to_numpy(), rt_), rt_)
        power_mix = power_mix_schaetzen(p1_v, p2_v, rv, wv)
        if power_mix:
            validierung["power_mix (Power × Power-sieg, ohne Markt)"] = power_mix
            bericht["power_mix (Power × Power-sieg, ohne Markt)"] = {
                k: power_mix[k] for k in ("power", "sieg", "lr_chi2", "uebernommen")} | power_mix_logloss(
                p1_t, p2_t, rt_, w_test, power_mix["power"], power_mix["sieg"])
    mix_ok = bool(power_mix.get("uebernommen"))
    if mix_ok:
        zweit = modelle["sieg"]
        pb_v = _softmax_im_rennen(power_mix_staerke(p1_v, p2_v, power_mix["power"], power_mix["sieg"]), rv)
        pb_t = _softmax_im_rennen(power_mix_staerke(p1_t, p2_t, power_mix["power"], power_mix["sieg"]), rt_)
    else:
        pb_v, pb_t = p1_v, p1_t
    # CatBoost als weitere Quelle der Power-Mischung (anderes Verfahren auf denselben Merkmalen) – übernommen nur nach
    # Likelihood-Quotienten-Test gegen die Mischung ohne CatBoost (Validierung)
    cat_mix, cat_m, pb_ohne_cat = {}, None, None
    if catboost and spalte_p not in ("sieg", "segment"):
        try:
            from catboost import CatBoostRegressor, Pool
        except ImportError:
            CatBoostRegressor = None
            log("CatBoost nicht installiert (pip install catboost) – Power-Mischung ohne CatBoost")
        if CatBoostRegressor is not None:
            log("CatBoost (Platzanteil) für die Power-Mischung …")
            Xc = _cat_matrix(Xk)
            kc = _cat_spalten(Xc)
            cm = CatBoostRegressor(iterations=runden, **CAT_PARAMS)
            cm.fit(Pool(Xc[lern], y[lern].to_numpy(), cat_features=kc),
                   eval_set=Pool(Xc[valid], y[valid].to_numpy(), cat_features=kc), use_best_model=True)
            bi = cm.get_best_iteration()
            best3 = (runden if bi is None else int(bi)) + (0 if bi is None else 1)
            pv["cat"], pt["cat"] = cm.predict(Xc[valid]), cm.predict(Xc[test])
            mv3 = markt_test(pv["cat"].to_numpy(), rv, wv, hist.loc[X.index[valid], "odds_final"].to_numpy())
            mt3 = markt_test(pt["cat"].to_numpy(), rt_, w_test, hist.loc[X.index[test], "odds_final"].to_numpy(),
                             a=mv3.get("a"))
            a3 = mv3.get("a", 1.0)
            validierung["modell (catboost)"] = {**_bewerten(pv, "cat"), "logloss": mv3.get("logloss_power"), "baeume": best3}
            bericht["modell (catboost)"] = {**_bewerten(pt, "cat"), "logloss": mt3.get("logloss_power"), "baeume": best3}
            p3_v = _softmax_im_rennen(a3 * _skala_im_rennen(pv["cat"].to_numpy(), rv), rv)
            p3_t = _softmax_im_rennen(a3 * _skala_im_rennen(pt["cat"].to_numpy(), rt_), rt_)
            cat_mix = power_mix_cat_schaetzen(p1_v, p2_v, p3_v, rv, wv, power_mix)
            if cat_mix:
                titel = "power_mix mit CatBoost (ohne Markt)"
                validierung[titel] = cat_mix
                neu_t = _softmax_im_rennen(power_mix_staerke(p1_t, p2_t, cat_mix["power"], cat_mix["sieg"], p3_t,
                                                             cat_mix["cat"]), rt_)
                d3 = _ein_sieger(pb_t, neu_t, rt_, w_test)
                s3 = d3["w"].to_numpy() == 1
                bericht[titel] = {k: cat_mix[k] for k in ("power", "sieg", "cat", "lr_chi2", "uebernommen")} | {
                    "rennen": int(d3["r"].nunique()), "logloss_ohne_cat": round(float(-np.log(d3["p1"].to_numpy()[s3]).mean()), 4),
                    "logloss_mit_cat": round(float(-np.log(d3["p2"].to_numpy()[s3]).mean()), 4)}
                if cat_mix["uebernommen"]:
                    cat_m = (best3, a3)
                    pb_ohne_cat = pb_t
                    pb_v = _softmax_im_rennen(power_mix_staerke(p1_v, p2_v, cat_mix["power"], cat_mix["sieg"], p3_v,
                                                                cat_mix["cat"]), rv)
                    pb_t = neu_t
    mix_meta = ({"power": power_mix["power"], "sieg": power_mix["sieg"]} if mix_ok else None)
    if cat_m is not None:
        mix_meta = {k: cat_mix[k] for k in ("power", "sieg", "cat")}
        if not cat_mix["sieg"]:
            zweit = None
    # Faire Siegchance = Power-Mischung (bzw. Power allein) – ohne Marktquote: die Morgenquote der Karte (Stand am
    # Vormittag) ist nicht die gespeicherte (späterer Stand), Training und Karte ließen sich nicht gleich rechnen
    je_rennen = {"power": _ll_je_rennen(pb_t, rt_, w_test)}
    if mix_ok or cat_m is not None:
        je_rennen["power_reg"] = _ll_je_rennen(p1_t, rt_, w_test)
    if cat_m is not None:
        je_rennen["power_ohne_cat"] = _ll_je_rennen(pb_ohne_cat, rt_, w_test)
    if seeds > 1 and spalte_p != "segment":              # dieselbe Rechnung (ohne CatBoost) mit nur je einem Lauf
        e1_v, e1_t = chance(modelle[sieger]["v"][0], modelle[sieger]["t"][0])
        if mix_ok:
            e2_v, e2_t = chance(modelle["sieg"]["v"][0], modelle["sieg"]["t"][0])
            e_mix = power_mix_schaetzen(e1_v, e2_v, rv, wv)
            e1_t = _softmax_im_rennen(power_mix_staerke(e1_t, e2_t, e_mix["power"], e_mix["sieg"]), rt_)
        je_rennen["power_ein_lauf"] = _ll_je_rennen(e1_t, rt_, w_test)

    def gepaart(neu_, alt_):
        v_ = vergleich({"je_rennen": {"power": je_rennen[neu_]}}, {"je_rennen": {"power": je_rennen[alt_]}},
                       log=lambda *a: None)
        return {k: float(v_.iloc[0][k]) for k in ("differenz", "se", "z")} if len(v_) else None
    if seeds > 1 and spalte_p != "segment":
        bericht["ensemble"] = {"seeds": seeds, "gepaart_test": gepaart(
            "power_ohne_cat" if cat_m is not None else "power", "power_ein_lauf")}
    if mix_ok:
        bericht["power_mix (Power × Power-sieg, ohne Markt)"]["gepaart_test"] = gepaart(
            "power_ohne_cat" if cat_m is not None else "power", "power_reg")
    if cat_m is not None:
        bericht["power_mix mit CatBoost (ohne Markt)"]["gepaart_test"] = gepaart("power", "power_ohne_cat")
    d_v, d_f = _ein_sieger(pb_v, pb_v, rv, wv), _ein_sieger(pb_t, pb_t, rt_, w_test)
    # Korrekturschicht aus den PMU-Kommentaren zum letzten Lauf (Kommentare erst seit Ende August 2026 – nur Testtage)
    ix_t = X.index[test]
    K_t = km.vorlauf_merkmale(hist, hist.loc[ix_t]).to_numpy()[d_f.index.to_numpy()]
    kom = kommentar_schicht(d_f["p1"], K_t, d_f["r"], d_f["w"], tage[test].to_numpy()[d_f.index.to_numpy()])
    bericht["kommentar_schicht (faire Siegchance × Kommentar zum letzten Lauf)"] = kom
    # Prognose-Schicht: PMU-Prognose (cote probable, Presse-Tipps; erst seit etwa Juli 2026 abrufbar) auf die faire
    # Siegchance (bzw. die mit Kommentar-Korrektur, falls übernommen)
    p_k = (kommentar_anwenden(d_f["p1"], K_t, d_f["r"], kom["gewichte"]) if kom.get("uebernommen")
           else d_f["p1"].to_numpy())
    P_t = pb_prog.merkmale(hist.loc[ix_t]).to_numpy()[d_f.index.to_numpy()]
    prog = kommentar_schicht(p_k, P_t, d_f["r"], d_f["w"], tage[test].to_numpy()[d_f.index.to_numpy()],
                             namen=PROGNOSE_NAMEN, l2=PROGNOSE_L2)
    if prog.get("uebernommen") and not PROGNOSE_ERLAUBT:
        prog = {**prog, "uebernommen": False, "gesperrt": "PROGNOSE_ERLAUBT = False – nur berichtet, nicht übernommen"}
        log("Prognose-Schicht hätte die Prüfung bestanden, wird aber nicht übernommen (PROGNOSE_ERLAUBT = False).")
    bericht["prognose_schicht (faire Siegchance × PMU-Prognose)"] = prog
    # faire Siegchance auf Validierung und Test (außerhalb der Lerndaten) – für den Value in der fairen Quote
    teile = []
    for teil_, maske_, d_x in (("valid", valid, d_v), ("test", test, d_f)):
        ix_ = X.index[maske_][d_x.index.to_numpy()]
        teile.append(pd.DataFrame({"race_id": hist.loc[ix_, "race_id"].astype(str).to_numpy(),
                                   "horse_id": hist.loc[ix_, "horse_id"].astype(str).to_numpy(),
                                   "teil": teil_, "p_fair": d_x["p1"].to_numpy(dtype=float)}))
    oos = pd.concat(teile, ignore_index=True)
    bericht["je_rennen"] = je_rennen
    # faire Siegchance gegen den Markt je Segment (Renntyp, Altersgruppe, Belag PSF/Gras)
    bericht["markt_je_segment"] = {sp: markt_je_segment(pb_t, odds_t, w_test, rt_, _seg_text(X, sp)[test]).to_dict("records")
                                   for sp in SEGMENT_SPALTEN}
    # Rote Starter (Power ≤ 95): wie oft gewinnen / platzieren sie sich? (fürs Weglassen in der Claude-JSON)
    st_t = np.log(np.clip(pb_t, 1e-12, 1))                # z im Rennen wie die Stärke der Power-Mischung
    pw_test = 100 + 10 * _z_im_rennen(st_t, pt["race_id"].to_numpy())
    rot = pw_test <= ROT_AB
    w_t = pd.to_numeric(hist.loc[X.index[test], "won"], errors="coerce").fillna(0).to_numpy() == 1
    p_t = pd.to_numeric(hist.loc[X.index[test], "placed"], errors="coerce").fillna(0).to_numpy() == 1
    bericht["rot"] = {"anteil_starter": round(float(rot.mean()), 3),
                      "anteil_sieger": round(float(rot[w_t].mean()), 3) if w_t.any() else None,
                      "anteil_platz": round(float(rot[p_t].mean()), 3) if p_t.any() else None}
    bericht.update({"gewaehlt": sieger, "test_ab": auf["test_ab"], "aufteilung": gr, "ab": ab, "abbruch": abbruch,
                    "tracking": bool(trk), "umrechnung": UMRECHNUNG, "validierung": validierung})
    log("Validierung (Abbruch, Modellwahl, Siegchance-a):")
    for k, v in validierung.items():
        log(f"  {k}: {v}")
    log("Test (unberührt, je Rennen):")
    for k, v in bericht.items():
        if k not in ("validierung", "aufteilung", "segmente", "je_rennart", "je_rennen", "markt_je_segment",
                     "sieg_varianten"):
            log(f"  {k}: {v}")
    if bericht.get("sieg_varianten"):
        log(f"  Varianten des Sieg-Modells (gewählt nach mischung_valid: {bericht['sieg_varianten']['gewaehlt']}):")
        log(pd.DataFrame(bericht["sieg_varianten"]["tafel"]).to_string(index=False))
    for sp, zeilen in je_art.items():
        log(f"  Test je {SEGMENT_NAMEN.get(sp, sp)} (Modell gegen Endquote):")
        log(pd.DataFrame(zeilen).to_string(index=False))
    for sp, zeilen in (bericht.get("markt_je_segment") or {}).items():
        log(f"  Test je {SEGMENT_NAMEN.get(sp, sp)}: faire Siegchance gegen den Markt (Abstand = Log-Loss fair − Markt; "
            f"fair_koef/z = Zusatzinfo neben der Endquote):")
        log(pd.DataFrame(zeilen).to_string(index=False))
    if segmente:
        log(f"  Segment-Modelle je {segmente} (Rangkorrelation gemeinsam → mit Segment-Modell):")
        log(pd.DataFrame(seg_bericht).T.to_string())
    imp = pd.Series(m.feature_importance("gain"), index=Xk.columns).sort_values(ascending=False)
    log(f"Wichtigste Merkmale ({sieger}, Gain): " + ", ".join(f"{k} {v / imp.sum():.1%}" for k, v in imp.head(15).items()))
    if behalten is not None:
        behalten.update({"power": m, "power_a": a_, "sieg": zweit["ens"] if zweit else None,
                         "sieg_a": a_je_art.get("sieg"),
                         "mix": {k: power_mix[k] for k in ("power", "sieg")} if mix_ok else None,
                         "spalten": list(Xk.columns), "stufen": stufen,
                         "siegchance": {teil_: pd.DataFrame({"race_id": r_, "won": w_, "odds": o_, "p": p_, "p_power": p1_,
                                                             **({} if p2_ is None else {"p_sieg": p2_})})
                                        for teil_, r_, w_, o_, p_, p1_, p2_ in (
                                            ("valid", rv, won_v, odds_v, pb_v, p1_v, p2_v),
                                            ("test", rt_, won_t, odds_t, pb_t, p1_t, p2_t))}})
    if not speichern:
        log("Nicht gespeichert.")
        return bericht
    # endgültig: alle Tage nach dem Aufwärmen, gleiche Baumzahl
    daten.clear()

    def endgueltig(mo) -> Ensemble:
        """Jeden Lauf mit seinem Seed und seiner Baumzahl auf allen Zeilen neu lernen."""
        p_ = _lgb_params(mo["art"], {**(params or {}), **mo["extra"]}, rennen)     # eigenes Ziel: Rennen aller Zeilen
        d_ = _lgb_daten(lgb, Xk, y, rennen, mo["art"])
        return Ensemble([(lgb.train({**p_, **Ensemble.seed_params(k_)}, d_, num_boost_round=n_), None)
                         for k_, (_, n_) in enumerate(mo["ens"].laeufe)])
    final = endgueltig(modelle[sieger])
    ordner.mkdir(parents=True, exist_ok=True)
    laeufe_datei = final.speichern(ordner, m_datei)
    for alt in ordner.glob(_seg_datei(Path(MODELL_DATEI).stem, "*")):   # alte Segment-Modelle weg
        alt.unlink()
    seg_meta = None
    if seg_behalten:
        roh_f = final.predict(Xk, raw_score=True)
        sv = _seg_text(X, segmente)
        seg_meta = {"spalte": segmente, "modelle": {}}
        for s_, b_ in seg_behalten.items():
            ms = sv == s_
            sm = lgb.train({**p, **SEG_PARAMS}, _lgb_daten(lgb, Xk[ms], y[ms], rennen[ms], sieger, init=roh_f[ms]),
                           num_boost_round=b_)
            datei = _seg_datei(Path(MODELL_DATEI).stem, s_)
            sm.save_model(str(ordner / datei))
            seg_meta["modelle"][s_] = datei
        log(f"Segment-Modelle gespeichert ({segmente}): {', '.join(seg_meta['modelle'])}")
    if oos is not None:                                  # für pm.trainieren_wert (Value in der fairen Quote)
        oos.to_parquet(ordner / OOS_DATEI)
    zweit_meta = None
    if zweit is not None:                                # zweites Power-Modell „sieg“ für die Mischung
        zweit_meta = {"datei": ZWEIT_DATEI, "sieg_a": a_je_art["sieg"], "variante": bericht["sieg_varianten"]["gewaehlt"],
                      "laeufe": endgueltig(zweit).speichern(ordner, ZWEIT_DATEI)}
        log(f"Zweites Power-Modell (sieg) gespeichert: {ordner / ZWEIT_DATEI}")
    else:
        Ensemble.loeschen(ordner, ZWEIT_DATEI)
    cat_meta = None
    if cat_m is not None:                                # CatBoost für die Mischung: alle Tage, gleiche Baumzahl
        from catboost import CatBoostRegressor, Pool
        Xc = _cat_matrix(Xk)
        kc = _cat_spalten(Xc)
        f3 = CatBoostRegressor(iterations=cat_m[0], **{k: v for k, v in CAT_PARAMS.items() if k not in ("od_type", "od_wait")})
        f3.fit(Pool(Xc, y.to_numpy(), cat_features=kc))
        f3.save_model(str(ordner / CAT_DATEI))
        cat_meta = {"datei": CAT_DATEI, "sieg_a": cat_m[1]}
        log(f"CatBoost für die Power-Mischung gespeichert: {ordner / CAT_DATEI}")
    else:
        (ordner / CAT_DATEI).unlink(missing_ok=True)
    for alt in (MORGEN_ALT, MORGEN_META_ALT):            # früheres Kombi-Modell mit Morgenquote: nicht mehr genutzt
        (ordner / alt).unlink(missing_ok=True)
    meta = {"spalten": list(Xk.columns), "stufen": stufen, "art": sieger, "laeufe": laeufe_datei, "segmente": seg_meta, "zweit": zweit_meta,
            "cat": cat_meta, "power_mix": mix_meta, "gegner": {"beta": beta} if gegner else None,
            "kommentar_schicht": kom.get("gewichte") if kom.get("uebernommen") else None,
            "prognose_schicht": prog.get("gewichte") if prog.get("uebernommen") else None,
            "bericht": {k: v for k, v in bericht.items() if k != "je_rennen"},
            "tracking": _tracking_speichern(trk, ordner, m_datei),
            "sieg_a": mv.get("a", 1.0), "umrechnung": UMRECHNUNG,
            "wichtig": {k: round(float(v / imp.sum()), 4) for k, v in imp.head(30).items()},
            "trainiert": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"), "starter": int(len(X))}
    (ordner / m_meta).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"Modell gespeichert ({sieger}): {ordner / m_datei}")
    return bericht


def vorgriff_messen(base: Path, *, bis: str, alle_tage: bool = False, issue: int | None = None,
                    token: str | None = None, einstellungen: dict | None = None, log=print) -> dict:
    """Vorgriff in TR und ARR messen: Wie viel schlechter ist das Bezugsmodell auf den Testtagen, wenn beide Ratings nur
    Daten bis zum Vortag enthalten? Ablauf, Urteil und Rückgabe: vorgriff.messen."""
    import vorgriff
    return vorgriff.messen(base, bis=bis, alle_tage=alle_tage, issue=issue, token=token, einstellungen=einstellungen,
                           log=log)


def neuerungen_testen(base: Path, *, neuerung: str, bis: str, issue: int | None = None, token: str | None = None,
                      seeds: int = ENSEMBLE_SEEDS, einstellungen: dict | None = None, log=print) -> dict:
    """Vergleichslauf: Ist das Bezugsmodell mit genau einer Neuerung besser als ohne sie? Urteil nach ADR 0005, Ergebnis als
    Datei in Drive und als Kommentar im Issue; speichert kein Modell. Ablauf, Probelauf und Rückgabe: neuerungen.testen."""
    import neuerungen
    return neuerungen.testen(base, neuerung=neuerung, bis=bis, issue=issue, token=token, seeds=seeds,
                             einstellungen=einstellungen, log=log)


# --------------------------------------------------------------------------
# Zweites Modell: Value (A/E Platz gegen den Markt)
# --------------------------------------------------------------------------
def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def wert_tabelle(f, placed, exp_place, won, p_sieg, stufen: int = WERT_STUFEN) -> pd.DataFrame:
    """Starter nach vorhergesagtem Value-Faktor in gleich große Gruppen (1 = niedrigster): je Gruppe Anzahl,
    Ø Faktor, tatsächliche A/E Platz (Platzierte / erwartete Platzierte laut Endquote), A/E Sieg und A/E Kombi
    ((Siege + Platzierte) / (erwartete Siege + erwartete Platzierte) – ein Sieg zählt doppelt)."""
    d = pd.DataFrame({"f": f, "pl": placed, "ep": exp_place, "w": won, "pw": p_sieg}).dropna()
    d["gruppe"] = pd.qcut(d["f"].rank(method="first"), stufen, labels=False) + 1
    g = d.groupby("gruppe")
    return pd.DataFrame({"starter": g.size(), "faktor": np.exp(g["f"].mean()).round(2),
                         "ae_platz": (g["pl"].sum() / g["ep"].sum()).round(3),
                         "ae_sieg": (g["w"].sum() / g["pw"].sum()).round(3),
                         "ae_kombi": ((g["pl"].sum() + g["w"].sum()) / (g["ep"].sum() + g["pw"].sum())).round(3)})


def _kalibrieren(f, basis, y, iter_max: int = 50) -> float:
    """Eichung des Value-Modells: Platzchance = sigmoid(Markt-log-odds + k × f), k per Maximum-Likelihood auf der
    Validierung. k < 1 heißt: das Modell war zu selbstbewusst, der geeichte Faktor exp(k × f) liegt näher an 1."""
    f, basis, y = (np.asarray(v, dtype=float) for v in (f, basis, y))
    k = 1.0
    for _ in range(iter_max):
        q = 1 / (1 + np.exp(-(basis + k * f)))
        grad, hess = ((y - q) * f).sum(), -(q * (1 - q) * f * f).sum()
        if hess >= 0:
            break
        schritt = grad / hess
        k -= schritt
        if abs(schritt) < 1e-8:
            break
    return float(k)


def _kalibrieren_poisson(f, basis, y, iter_max: int = 50) -> float:
    """Eichung für das Kombi-Ziel: Erwartung = exp(basis + k × f) (Poisson), k per Maximum-Likelihood."""
    f, basis, y = (np.asarray(v, dtype=float) for v in (f, basis, y))
    k = 1.0
    for _ in range(iter_max):
        mu = np.exp(basis + k * f)
        grad, hess = ((y - mu) * f).sum(), -(mu * f * f).sum()
        if hess >= 0:
            break
        schritt = grad / hess
        k -= schritt
        if abs(schritt) < 1e-8:
            break
    return float(k)


def rendite_tabelle(f, won, odds, gruppe=None, anteile=WERT_TOP) -> pd.DataFrame:
    """Gedachte Siegwette 1 € zur Endquote auf die obersten Anteile des Value-Faktors: Wetten, Siege, Trefferquote,
    Ø Quote, Rendite je 1 € (Gewinn − Einsatz). Mit gruppe: dieselbe Rechnung je Gruppe für den ersten Anteil."""
    d = pd.DataFrame({"f": f, "w": won, "q": odds}).dropna()
    d = d[d["q"] > 1]
    if gruppe is not None:
        d["g"] = pd.Series(gruppe).reindex(d.index)
    zeilen = []

    def zeile(name, t):
        return {"auswahl": name, "wetten": len(t), "siege": int(t["w"].sum()),
                "treffer": round(float(t["w"].mean()), 3) if len(t) else None,
                "quote_o": round(float(t["q"].mean()), 1) if len(t) else None,
                "rendite": round(float((t["w"] * t["q"]).sum() / len(t) - 1), 3) if len(t) else None}
    if gruppe is None:
        zeilen.append(zeile("alle", d))
        for a in anteile:
            zeilen.append(zeile(f"oberste {round(a * 100)} %", d[d["f"] >= d["f"].quantile(1 - a)]))
    else:
        top = d[d["f"] >= d["f"].quantile(1 - anteile[0])]
        for g_, t in top.groupby("g", sort=True, observed=True):      # Kategorien (Quotenbereiche) in ihrer Reihenfolge
            zeilen.append(zeile(str(g_), t))
    return pd.DataFrame(zeilen)


def trainieren_wert(base: Path | None = None, *, hist: pd.DataFrame | None = None, out: Path | None = None,
                    X: pd.DataFrame | None = None, params: dict | None = None, runden: int = LGB_RUNDEN,
                    ab: str | None = None, neu: bool = False, ziel_art: str = "platz", aufwaermen: int | None = None,
                    segmente: str | None = None, tracking: bool = False, speichern: bool = True,
                    ohne: list[str] | str | None = None, log=print) -> dict:
    """Value-Modell: lernt, wann ein Pferd öfter platziert ist, als seine Endquote erwarten lässt.
    ziel_art="platz": Ziel platziert 0/1 gegen die Platzchance des Marktes (binär, Faktor ≈ A/E Platz).
    ziel_art="kombi": Ziel Sieg + Platz (Sieger = 2, Platzierter = 1, sonst 0) gegen Siegchance + Platzchance des
    Marktes (Poisson, Faktor ≈ A/E Kombi) – ein Sieg zählt doppelt, das Signal bleibt dank der Plätze stabil.
    Ziel: platziert (0/1); Ausgangswert je Starter: die Platzchance des Marktes (exp_place, Harville aus der Endquote) –
    LightGBM lernt nur die Abweichung davon. Die Endquote ist nur im Lern-Ziel, nie Merkmal; keine Marktquote als
    Merkmal (die Morgenquote ist auf der Karte nicht dieselbe wie gespeichert). Merkmale wie Power, gleiche Aufteilung
    (Aufwärmen, 60/20/20): Abbruch, Eichung und Gold-Grenze auf der Validierung; Bericht (A/E je Fünftel, Rendite,
    bedingtes Logit Sieg mit Markt + Value) nur auf den Testtagen.
    tracking: Tracking-Wert als Merkmal wie bei Power (Teilmodell auf den Platzanteil, je Quartal aus den früheren).
    Value in der fairen Quote: liegt BASE/modelle/power_oos.parquet vor (von pm.trainieren gespeichert), wird geprüft,
    ob p_fair · exp(κ · Value) besser ist (value_fair_mix); übernommen nur nach Likelihood-Quotienten-Test.
    speichern=False: nur prüfen und berichten. ohne: Merkmale weglassen wie bei trainieren."""
    import lightgbm as lgb
    import hypothesen_backtest as hb
    if segmente is not None and segmente not in SEGMENT_SPALTEN:
        raise ValueError(f"segmente: eins von {SEGMENT_SPALTEN}")
    hist, X, ordner = _merkmale_holen(base, hist, out, X, neu, log)
    if ziel_art not in ("platz", "kombi"):
        raise ValueError("ziel_art: 'platz' oder 'kombi'")
    ep = pd.to_numeric(hist.loc[X.index, "exp_place"], errors="coerce")
    pl = pd.to_numeric(hist.loc[X.index, "placed"], errors="coerce")
    wn = pd.to_numeric(hist.loc[X.index, "won"], errors="coerce")
    q_all = pd.to_numeric(hist["odds_final"], errors="coerce")                # Siegchance des Marktes je Rennen
    inv_all = (1 / q_all).where(q_all > 1)
    ps = (inv_all / inv_all.groupby(hist["race_id"].astype(str)).transform("sum")).reindex(X.index)
    ok = (ep > 0) & (ep < 1) & pl.notna() & ziel(hist).reindex(X.index).notna()
    if ziel_art == "kombi":
        ok &= ps.notna() & wn.notna()
    X = feld_relativ(X[ok], hist.loc[X.index[ok], "race_id"], hist.loc[X.index[ok], "date"])
    X = weglassen(X, ohne, log)
    trk = None
    if tracking:
        X, trk = tracking_wert(X, ziel(hist).reindex(X.index), hist.loc[X.index, "date"], hist.loc[X.index, "race_id"],
                               log=log)
    ep, pl, wn, ps = ep[ok], pl[ok], wn[ok], ps[ok]
    tage = pd.to_datetime(hist.loc[X.index, "date"])
    auf = aufteilung(tage, rc.historie_beginn(hist), ab, aufwaermen)
    drin = auf["drin"]
    X, ep, pl, wn, ps, tage = X[drin], ep[drin], pl[drin], wn[drin], ps[drin], tage[drin]
    lern, valid, test = auf["lern"][drin], auf["valid"][drin], auf["test"][drin]
    gr = auf["grenzen"]
    Xk, stufen = _kategorien(X)
    if ziel_art == "kombi":
        y_all, basis = pl + wn, np.log((ep + ps).to_numpy())
        p = {**WERT_PARAMS, "objective": "poisson", **(params or {})}
    else:
        y_all, basis = pl, _logit(ep)
        p = {**WERT_PARAMS, **(params or {})}
    log(f"Value-Modell ({ziel_art}) – Aufwärmen bis {gr['aufwaermen_bis']} · lernen {gr['lernen']}: {int(lern.sum()):,} "
        f"Starter · validieren {gr['validieren']}: {int(valid.sum()):,} · testen {gr['testen']}: {int(test.sum()):,}")
    d_lern = lgb.Dataset(Xk[lern], y_all[lern], init_score=basis[lern], categorical_feature=KATEGORISCH, free_raw_data=False)
    d_val = lgb.Dataset(Xk[valid], y_all[valid], init_score=basis[valid], reference=d_lern, categorical_feature=KATEGORISCH,
                        free_raw_data=False)
    m = lgb.train(p, d_lern, num_boost_round=runden, valid_sets=[d_val],
                  callbacks=[lgb.early_stopping(100, verbose=False)])
    best = int(m.best_iteration or runden)
    f = m.predict(Xk[test], num_iteration=best, raw_score=True)          # Abweichung vom Markt (log-odds bzw. log)
    f_val = m.predict(Xk[valid], num_iteration=best, raw_score=True)

    def verlust(eta, y):
        if ziel_art == "kombi":
            return float(np.mean(np.exp(eta) - y * eta))
        q = 1 / (1 + np.exp(-eta))
        return float(-np.mean(y * np.log(q) + (1 - y) * np.log(1 - q)))
    # Segment-Modelle: Korrektur zum gemeinsamen Value-Modell je Rennart, nur wo sie auf der Validierung hilft
    seg_bericht, seg_behalten = {}, {}
    if segmente:
        sv = _seg_text(X, segmente)
        roh = m.predict(Xk, num_iteration=best, raw_score=True)
        korr = roh.copy()
        for s_ in sorted({v for v in sv if v is not None}):
            ms = sv == s_
            l_, v_, t_ = lern & ms, valid & ms, test & ms
            if l_.sum() < SEG_MIN_STARTER or not v_.any() or not t_.any():
                seg_bericht[s_] = {"starter_lernen": int(l_.sum()), "behalten": False, "grund": "zu wenige Starter"}
                continue
            d_l = lgb.Dataset(Xk[l_], y_all[l_], init_score=basis[l_] + roh[l_], categorical_feature=KATEGORISCH,
                              free_raw_data=False)
            d_v = lgb.Dataset(Xk[v_], y_all[v_], init_score=basis[v_] + roh[v_], reference=d_l,
                              categorical_feature=KATEGORISCH, free_raw_data=False)
            sm = lgb.train({**p, **SEG_PARAMS}, d_l, num_boost_round=runden, valid_sets=[d_v],
                           callbacks=[lgb.early_stopping(100, verbose=False)])
            b_ = int(sm.best_iteration or 0)
            neu_ = roh.copy()
            if b_:
                neu_[ms] += sm.predict(Xk[ms], num_iteration=b_, raw_score=True)
            yv, yt = y_all[v_].to_numpy(), y_all[t_].to_numpy()
            vb, vs = verlust(basis[v_] + roh[v_], yv), verlust(basis[v_] + neu_[v_], yv)
            tb, ts = verlust(basis[t_] + roh[t_], yt), verlust(basis[t_] + neu_[t_], yt)
            halten = b_ > 0 and (vb - vs) / vb >= SEG_MIN_VERLUST
            seg_bericht[s_] = {"starter_lernen": int(l_.sum()), "baeume": b_, "valid_gemeinsam": round(vb, 5),
                               "valid_segment": round(vs, 5), "test_gemeinsam": round(tb, 5), "test_segment": round(ts, 5),
                               "behalten": bool(halten)}
            if halten:
                korr[ms] = neu_[ms]
                seg_behalten[s_] = b_
        if seg_behalten:
            f, f_val = korr[test], korr[valid]

    # Güte des Lern-Ziels: Markt allein gegen Markt + Value-Modell (Platz: Log-Loss, Kombi: Poisson-Abweichung)
    def ll(eta):
        y = y_all[test].to_numpy()
        if ziel_art == "kombi":
            mu = np.exp(eta)
            return float(np.mean(mu - y * eta))
        q = 1 / (1 + np.exp(-eta))
        return float(-np.mean(y * np.log(q) + (1 - y) * np.log(1 - q)))
    # Sieg: Marktchance aus der Endquote, bedingtes Logit mit Value-z
    rennen = hist.loc[X.index[test], "race_id"].astype(str).to_numpy()
    odds = pd.to_numeric(hist.loc[X.index[test], "odds_final"], errors="coerce").to_numpy()
    inv = pd.Series(np.where(odds > 1, 1 / odds, np.nan))
    p_sieg = (inv / inv.groupby(rennen).transform("sum")).to_numpy()
    won = pd.to_numeric(hist.loc[X.index[test], "won"], errors="coerce").to_numpy()
    tab = wert_tabelle(f, pl[test].to_numpy(), ep[test].to_numpy(), won, p_sieg)
    # Rendite zur echten Endquote (mit Marge des Totalisators) und Aufteilung der obersten 10 %
    rt = rendite_tabelle(f, won, odds)
    typ = np.array([v if v is not None else "unbekannt" for v in _seg_text(X, "racetype")[test]], dtype=object)
    q_st = pd.cut(odds, QUOTEN_STUFEN, right=False,
                  labels=[f"{a}–{b}" if b < 1000 else f"≥ {a}" for a, b in zip(QUOTEN_STUFEN[:-1], QUOTEN_STUFEN[1:])])
    monat = tage[test].dt.strftime("%Y-%m").to_numpy()
    teil = {"renntyp": rendite_tabelle(f, won, odds, typ, [0.10]),
            "quote": rendite_tabelle(f, won, odds, q_st, [0.10]),
            "monat": rendite_tabelle(f, won, odds, monat, [0.10])}
    # Eichung: geeichter Faktor exp(k × f); goldener Rahmen ab der Grenze der obersten WERT_GOLD – beides auf der
    # Validierung, damit der Test unberührt bleibt
    k_ = (_kalibrieren_poisson if ziel_art == "kombi" else _kalibrieren)(f_val, basis[valid], y_all[valid].to_numpy())
    gold_ab = float(np.quantile(f_val, 1 - WERT_GOLD))
    warn_ab = float(np.quantile(f_val, 1 / WERT_STUFEN))                   # Grenze des untersten Fünftels
    gold_test = f >= gold_ab
    # Value in der fairen Quote (faire Siegchance von pm.trainieren, außerhalb der Lerndaten)
    fair_mix = None
    if ordner is not None and (ordner / OOS_DATEI).exists():
        teile_ = {}
        for teil_, maske_, f_ in (("valid", valid, f_val), ("test", test, f)):
            ix_ = X.index[maske_]
            teile_[teil_] = pd.DataFrame({"race_id": hist.loc[ix_, "race_id"].astype(str).to_numpy(),
                                          "horse_id": hist.loc[ix_, "horse_id"].astype(str).to_numpy(), "f": f_,
                                          "won": pd.to_numeric(hist.loc[ix_, "won"], errors="coerce").to_numpy()})
        fair_mix = value_fair_mix(pd.read_parquet(ordner / OOS_DATEI), teile_)
    d = pd.DataFrame({"race_id": rennen, "won": won, "z": _z_im_rennen(f, rennen), "p_mkt": p_sieg})
    d = d[d.groupby("race_id")["p_mkt"].transform(lambda s_: s_.notna().all())]
    d = d[d.groupby("race_id")["won"].transform("sum") == 1]
    d["ln_p"] = np.log(d["p_mkt"])
    cl = hb.clogit(d, ["z"]).set_index("variable") if len(d) else pd.DataFrame()
    bericht = {"ziel": ziel_art, "baeume": best, f"verlust_{ziel_art}_markt": round(ll(basis[test]), 4),
               f"verlust_{ziel_art}_mit_value": round(ll(basis[test] + f), 4),
               "sieg_value_koef": float(cl.loc["z", "koef"]) if "z" in cl.index else None,
               "sieg_value_z": float(cl.loc["z", "z"]) if "z" in cl.index else None,
               "fuenftel": tab.reset_index().to_dict("records"),
               "rendite": rt.to_dict("records"), "rendite_top10": {k: v.to_dict("records") for k, v in teil.items()},
               "kalib_k": round(k_, 3), "gold_ab_roh": round(gold_ab, 4),
               "gold_ab_faktor": round(float(np.exp(k_ * gold_ab)), 3),
               "gold_test": {"anteil": round(float(gold_test.mean()), 3),
                             **(rendite_tabelle(f[gold_test], won[gold_test], odds[gold_test], None, [1.0])
                                .iloc[0].to_dict() if gold_test.any() else {})},
               "test_ab": auf["test_ab"], "aufteilung": gr, "ab": ab}
    # Prüfung je Rennart: A/E im untersten und obersten Fünftel (Fünftel über alle Testtage) und Gold-Rendite
    fuenf = pd.qcut(pd.Series(f).rank(method="first"), WERT_STUFEN, labels=False).to_numpy() + 1
    pl_t, ep_t = pl[test].to_numpy(), ep[test].to_numpy()
    je_art = {}
    for sp in SEGMENT_SPALTEN:
        sv_t = _seg_text(X, sp)[test]
        zeilen = []
        for s_ in sorted({v for v in sv_t if v is not None}):
            z = {"segment": s_, "starter": int((sv_t == s_).sum())}
            for name, g_ in (("unten", 1), ("oben", WERT_STUFEN)):
                mk = (sv_t == s_) & (fuenf == g_) & np.isfinite(p_sieg) & np.isfinite(won)
                z[f"ae_platz_{name}"] = round(float(pl_t[mk].sum() / ep_t[mk].sum()), 3) if mk.any() else None
                z[f"ae_kombi_{name}"] = (round(float((pl_t[mk].sum() + won[mk].sum()) / (ep_t[mk].sum() + p_sieg[mk].sum())), 3)
                                         if mk.any() else None)
            g_m = (sv_t == s_) & gold_test
            z["gold_wetten"] = int(g_m.sum())
            z["gold_rendite"] = (rendite_tabelle(f[g_m], won[g_m], odds[g_m], None, [1.0]).iloc[0]["rendite"]
                                 if g_m.any() else None)
            zeilen.append(z)
        je_art[sp] = zeilen
    bericht["je_rennart"] = je_art
    if fair_mix is not None:
        bericht["value_in_fairer_quote"] = fair_mix
    if segmente:
        bericht["segmente"] = {"spalte": segmente, "je_segment": seg_bericht}
    log(f"Value-Modell ({ziel_art}) – Test (unberührt; Eichung und Gold-Grenze aus der Validierung):")
    for k2, v2 in bericht.items():
        if k2 not in ("fuenftel", "rendite", "rendite_top10", "je_rennart", "segmente"):
            log(f"  {k2}: {v2}")
    for sp, zeilen in je_art.items():
        log(f"  Test je {SEGMENT_NAMEN.get(sp, sp)} (A/E unterstes/oberstes Fünftel, Gold):")
        log(pd.DataFrame(zeilen).to_string(index=False))
    if segmente:
        log(f"  Segment-Modelle je {segmente} (Verlust gemeinsam → mit Segment-Modell, kleiner = besser):")
        log(pd.DataFrame(seg_bericht).T.to_string())
    log("  A/E je Fünftel des Value-Faktors (1 = niedrigster, 5 = höchster):")
    log(tab.to_string())
    log("  Siegwette 1 € zur Endquote (Rendite = Gewinn − Einsatz je 1 €):")
    log(rt.to_string(index=False))
    for name, t in teil.items():
        log(f"  Oberste 10 % nach {name}:")
        log(t.to_string(index=False))
    imp = pd.Series(m.feature_importance("gain"), index=Xk.columns).sort_values(ascending=False)
    log("Wichtigste Merkmale (Value, Gain): " + ", ".join(f"{k} {v / imp.sum():.1%}" for k, v in imp.head(15).items()))
    if not speichern:
        log("Nicht gespeichert.")
        return bericht
    final = lgb.train(p, lgb.Dataset(Xk, y_all, init_score=basis, categorical_feature=KATEGORISCH), num_boost_round=best)
    ordner.mkdir(parents=True, exist_ok=True)
    final.save_model(str(ordner / WERT_DATEI))
    for alt in ordner.glob(_seg_datei(Path(WERT_DATEI).stem, "*")):          # alte Segment-Modelle weg
        alt.unlink()
    seg_meta = None
    if seg_behalten:
        roh_f = final.predict(Xk, raw_score=True)
        sv = _seg_text(X, segmente)
        seg_meta = {"spalte": segmente, "modelle": {}}
        for s_, b_ in seg_behalten.items():
            ms = sv == s_
            sm = lgb.train({**p, **SEG_PARAMS}, lgb.Dataset(Xk[ms], y_all[ms], init_score=basis[ms] + roh_f[ms],
                                                            categorical_feature=KATEGORISCH), num_boost_round=b_)
            datei = _seg_datei(Path(WERT_DATEI).stem, s_)
            sm.save_model(str(ordner / datei))
            seg_meta["modelle"][s_] = datei
        log(f"Value-Segment-Modelle gespeichert ({segmente}): {', '.join(seg_meta['modelle'])}")
    meta = {"spalten": list(Xk.columns), "stufen": stufen, "bericht": bericht, "kalib_k": k_, "gold_ab": gold_ab,
            "warn_ab": warn_ab, "segmente": seg_meta, "tracking": _tracking_speichern(trk, ordner, WERT_DATEI),
            "ziel": ziel_art, "morgenquote": False, "fair_basis": "power",
            "fair_kappa": fair_mix["kappa"] if fair_mix and fair_mix.get("uebernommen") else None,
            "wichtig": {k: round(float(v / imp.sum()), 4) for k, v in imp.head(30).items()},
            "trainiert": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"), "starter": int(len(X))}
    (ordner / WERT_META).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"Value-Modell gespeichert: {ordner / WERT_DATEI}")
    return bericht


# --------------------------------------------------------------------------
# Vorhersage (Race Card)
# --------------------------------------------------------------------------
def laden(base: Path | None) -> dict | None:
    """Gespeichertes Modell aus BASE/modelle/ – None, wenn (noch) keins da ist oder lightgbm fehlt."""
    if base is None:
        return None
    ordner = Path(base) / MODELL_ORDNER
    if not (ordner / MODELL_DATEI).exists() or not (ordner / META_DATEI).exists():
        return None
    try:
        import lightgbm as lgb
    except ImportError:
        return None
    def seg(meta):                                                           # Segment-Modelle, falls behalten
        sm = (meta.get("segmente") or {}).get("modelle") or {}
        return {s_: lgb.Booster(model_file=str(ordner / d_)) for s_, d_ in sm.items() if (ordner / d_).exists()}
    meta = json.loads((ordner / META_DATEI).read_text(encoding="utf-8"))
    out = {"booster": Ensemble.laden(lgb, ordner, meta.get("laeufe") or [MODELL_DATEI]), "meta": meta, "segmente": seg(meta)}
    out["tracking"] = _tracking_laden(lgb, ordner, meta)                   # Tracking-Teilmodell (Merkmal trk_wert)
    zm = meta.get("zweit")
    if zm and (ordner / zm["datei"]).exists():                            # zweites Power-Modell „sieg“ (Mischung)
        out["zweit"] = {**zm, "booster": Ensemble.laden(lgb, ordner, zm.get("laeufe") or [zm["datei"]])}
    cm = meta.get("cat")
    if cm and (ordner / cm["datei"]).exists():                            # CatBoost (Mischung), falls installiert
        try:
            from catboost import CatBoostRegressor
            out["cat"] = {"modell": CatBoostRegressor().load_model(str(ordner / cm["datei"])), **cm}
        except ImportError:
            print("Power-Mischung mit CatBoost: catboost fehlt (pip install catboost) – Power ohne Mischung")
    if (ordner / WERT_DATEI).exists() and (ordner / WERT_META).exists():      # Value-Modell, falls trainiert
        wm = json.loads((ordner / WERT_META).read_text(encoding="utf-8"))
        out["wert"] = {"booster": lgb.Booster(model_file=str(ordner / WERT_DATEI)), "meta": wm, "segmente": seg(wm),
                       "tracking": _tracking_laden(lgb, ordner, wm)}
    return out


def _seg_korrektur(modell: dict, X: pd.DataFrame, Xk: pd.DataFrame) -> np.ndarray:
    """Korrektur der Segment-Modelle je Zeile (0, wo es für die Rennart keins gibt)."""
    d = np.zeros(len(Xk))
    sm = modell.get("segmente") or {}
    spalte = (modell["meta"].get("segmente") or {}).get("spalte")
    if not sm or not spalte:
        return d
    sv = _seg_text(X, spalte)
    for s_, b in sm.items():
        ms = sv == s_
        if ms.any():
            d[ms] = b.predict(Xk[ms], raw_score=True)
    return d


def _gruppe(spalte: str) -> str:
    """Anzeigegruppe eines Merkmals: der längste passende Präfix aus GRUPPEN (z. B. arr_best… = Bestform ARR, nicht ARR)."""
    treffer = [(len(pre), name) for pre, name in GRUPPEN if spalte.startswith(pre)]
    if treffer:
        return max(treffer)[1]
    return {"n_runners": "Starterzahl", "distance_m": "Distanz", "going": "Boden", "dist_group": "Distanz",
            "racetype": "Renntyp", "cond_age": "Altersklasse"}.get(spalte, spalte)


def treiber_relativ(beitr: np.ndarray, spalten: list, rennen: np.ndarray, korr: np.ndarray | None = None) -> pd.DataFrame:
    """Merkmalsbeiträge (SHAP, Zeilen × Spalten) je Anzeigegruppe summiert und je Rennen um den Ø der Gruppe
    vermindert: Treiber erklären den Abstand zum heutigen Feld, nicht zum Schnitt aller Starter der Historie."""
    namen = [_gruppe(c) for c in spalten]
    G = pd.DataFrame({g_: beitr[:, [i for i, n_ in enumerate(namen) if n_ == g_]].sum(axis=1) for g_ in sorted(set(namen))})
    if korr is not None and np.any(korr):
        G["Rennart-Korrektur"] = korr
    return G - G.groupby(np.asarray(rennen)).transform("mean")


def vorhersage(hist: pd.DataFrame, heute_zeilen: pd.DataFrame, modell: dict, log=print) -> dict:
    """Power je heutigem Starter: {(race_id, Startnummer): {"p": Power, "pred": Platzanteil (nur beim Regressions-Modell,
    sonst None), "sieg": Siegchance, "wert": Value-Faktor (≈ A/E Platz gegen den Markt; None ohne Value-Modell),
    "treiber": [[Name, Beitrag]]}}.
    heute_zeilen: Spalten wie die Historie (Schlüssel, Gewicht, Rating, Box, Alter, Rennen …), ohne Ergebnis."""
    if modell is None or heute_zeilen is None or not len(heute_zeilen):
        return {}
    hz = heute_zeilen.copy()
    hz.index = [f"heute_{i}" for i in range(len(hz))]
    with warnings.catch_warnings():                # heutige Zeilen ohne Ergebnis: leere Spalten sind gewollt
        warnings.simplefilter("ignore", FutureWarning)
        alle = pd.concat([hist, hz], axis=0, sort=False)
    heute = pd.Series(alle.index.isin(hz.index), index=alle.index)
    X = merkmale(alle, ziel_maske=heute, heute=heute, log=log)
    X = feld_relativ(X, alle.loc[X.index, "race_id"], alle.loc[X.index, "date"],
                     gegner=(modell["meta"].get("gegner") or {}).get("beta"))     # nur, wenn das Modell damit gelernt hat
    X0 = X                                           # ohne Tracking-Wert (das Value-Modell hat sein eigenes Teilmodell)
    if modell.get("tracking"):                       # Tracking-Wert mit dem gespeicherten Teilmodell
        X = tracking_anwenden(X0, alle.loc[X.index, "race_id"], modell["tracking"])
    meta = modell["meta"]
    Xk, _ = _kategorien(X.reindex(columns=[c for c in meta["spalten"]]), meta["stufen"])
    Xk = Xk[meta["spalten"]]
    korr = _seg_korrektur(modell, X, Xk)                                     # Rennart-Korrektur (Segment-Modelle)
    pred = modell["booster"].predict(Xk) + korr
    beitr = modell["booster"].predict(Xk, pred_contrib=True)[:, :-1]
    out = {}
    df = pd.DataFrame({"race_id": hz["race_id"].astype(str).to_numpy(), "no": hz["saddle_no"].to_numpy(), "pred": pred})
    rid_ = df["race_id"].to_numpy()
    a1 = meta.get("sieg_a", 1.0)
    um = meta.get("umrechnung", "z")                      # Modelle vor 11/2026: z im Rennen
    df["sieg"] = _softmax_im_rennen(a1 * _skala_im_rennen(df["pred"], rid_, um), rid_)
    df["staerke"] = df["pred"]                            # Grundlage von Power (z im Rennen)
    pmx = meta.get("power_mix")
    zw, cb = modell.get("zweit"), modell.get("cat")
    braucht = pmx and ((not pmx.get("sieg") or zw) and (not pmx.get("cat") or cb))
    if pmx and not braucht:
        log("  Power-Mischung: Teilmodell fehlt (power_sieg / CatBoost) – Power ohne Mischung")
    if braucht:                                          # Power-Mischung ohne Markt: Power, Siegchance, Treiber
        # Treiber in Power-Punkten: Stärke = Σ b·a·Skala je Quelle (+ je Rennen gleich); Skala = Vorhersage − Ø
        # ("roh") bzw. (Vorhersage − Ø) / sd ("z", ältere Modelle)
        quellen = []                                     # (Exponent, a, Vorhersage, Beiträge)
        p2_ = p3_ = None
        if pmx.get("sieg"):                              # zweites Power-Modell „sieg“
            pred2 = zw["booster"].predict(Xk)
            p2_ = _softmax_im_rennen(zw["sieg_a"] * _skala_im_rennen(pred2, rid_, um), rid_)
            quellen.append((pmx["sieg"], zw["sieg_a"], pred2, zw["booster"].predict(Xk, pred_contrib=True)[:, :-1]))
        if pmx.get("cat"):                               # CatBoost (Platzanteil)
            from catboost import Pool
            Xc = _cat_matrix(Xk)
            pc = Pool(Xc, cat_features=_cat_spalten(Xc))
            pred3 = cb["modell"].predict(pc)
            p3_ = _softmax_im_rennen(cb["sieg_a"] * _skala_im_rennen(pred3, rid_, um), rid_)
            quellen.append((pmx["cat"], cb["sieg_a"], pred3,
                            cb["modell"].get_feature_importance(pc, type="ShapValues")[:, :-1]))
        df["staerke"] = power_mix_staerke(df["sieg"], p2_, pmx["power"], pmx.get("sieg", 0.0), p3_, pmx.get("cat", 0.0))
        df["sieg"] = _softmax_im_rennen(df["staerke"].to_numpy(), rid_)
        sd = lambda v: pd.Series(np.asarray(v, dtype=float)).groupby(rid_).transform("std", ddof=0).replace(0, np.nan).to_numpy()
        sd_s = sd(df["staerke"])
        sd_q = (lambda v: sd(v)) if um == "z" else (lambda v: 1.0)       # "roh": Vorhersage geht ungeteilt ein
        beitr = np.nan_to_num(10 * pmx["power"] * a1 / (sd_q(pred) * sd_s))[:, None] * beitr
        for b_, a_q, pr_q, bt_q in quellen:
            beitr = beitr + np.nan_to_num(10 * b_ * a_q / (sd_q(pr_q) * sd_s))[:, None] * bt_q
        einheit = "power"
    else:
        beitr = beitr * 100                              # Prozentpunkte des Platzanteils
        einheit = "pos"
    df["sieg_blind"], df["quelle"] = df["sieg"], "power"
    ks = meta.get("kommentar_schicht")
    if ks:                                               # Korrektur aus dem Kommentar zum letzten Lauf
        df["sieg"] = kommentar_anwenden(df["sieg"], km.vorlauf_merkmale(hist, hz).to_numpy(), rid_, ks)
    ps_ = meta.get("prognose_schicht")
    P_ = pb_prog.merkmale(hz).to_numpy()
    if ps_:                                              # Korrektur aus der PMU-Prognose (cote probable, Tipps)
        df["sieg"] = kommentar_anwenden(df["sieg"], P_, rid_, ps_, PROGNOSE_NAMEN)
    # Schattenversion für den Vorwärtstest: mit Prognose-Schicht, auch wenn sie nicht übernommen ist (Gewichte aus
    # allen Rennen des Trainings); Value danach wie bei der fairen Quote. Nicht auf der Karte angezeigt.
    sch_ = ps_ or prognose_schatten(meta)
    df["sieg_sh"] = kommentar_anwenden(df["sieg"], P_, rid_, sch_, PROGNOSE_NAMEN) if sch_ and not ps_ else df["sieg"]
    df["wert"], df["gold"], df["warn"], df["value_pct"] = np.nan, False, False, np.nan
    if modell.get("wert"):                      # Value-Faktor ≈ erwartete A/E Platz gegen den Markt (exp der Abweichung)
        wm = modell["wert"]["meta"]
        Xw_ = (tracking_anwenden(X0, alle.loc[X0.index, "race_id"], modell["wert"]["tracking"])
               if modell["wert"].get("tracking") else X0)
        if wm.get("morgenquote"):                  # älteres Value-Modell mit Morgenquote: neu trainieren
            log("  Value-Modell mit Morgenquote (älterer Stand) – bitte pm.trainieren_wert neu laufen lassen")
        Xw, _ = _kategorien(Xw_.reindex(columns=wm["spalten"]), wm["stufen"])
        fw = (modell["wert"]["booster"].predict(Xw[wm["spalten"]], raw_score=True)
              + _seg_korrektur(modell["wert"], X, Xw[wm["spalten"]]))
        df["wert"] = np.exp(wm.get("kalib_k", 1.0) * fw)                 # geeicht: was auf der Validierung eintrat
        kap = wm.get("fair_kappa") if wm.get("fair_basis") == "power" else None   # κ nur zur heutigen fairen Quote
        mm_ = np.ones(len(df), bool)
        if kap:                            # Value in der fairen Quote: p ∝ p_fair · exp(κ · Value)
            df["sieg_sh"] = _softmax_im_rennen(np.log(np.clip(df["sieg_sh"].to_numpy(float), 1e-9, 1))
                                               + kap * np.asarray(fw), df["race_id"].to_numpy())
            vor_ = df.loc[mm_, "sieg"].to_numpy(float).copy()
            df.loc[mm_, "sieg"] = _softmax_im_rennen(np.log(np.clip(df.loc[mm_, "sieg"].to_numpy(float), 1e-9, 1))
                                                     + kap * np.asarray(fw)[mm_], df.loc[mm_, "race_id"].to_numpy())
            df.loc[mm_, "value_pct"] = 100 * (df.loc[mm_, "sieg"].to_numpy(float) / np.maximum(vor_, 1e-9) - 1)
        df["gold"] = fw >= wm["gold_ab"] if "gold_ab" in wm else df["wert"] >= 1.2
        # Warnsignal: unterstes Fünftel (Grenze aus der Validierung, ältere Modelle: geeichter Faktor ≤ WARN_FAKTOR)
        df["warn"] = fw <= wm["warn_ab"] if "warn_ab" in wm else df["wert"] <= WARN_FAKTOR
    # Treiber relativ zum Feld: Beitrag je Gruppe minus Ø der Gruppe im Rennen (was alle gleich haben, z. B. „keine
    # Form“ im Debütantenrennen, hebt sich auf – wie bei Power und Siegchance)
    G = treiber_relativ(beitr, meta["spalten"], df["race_id"].to_numpy(), korr * 100 if einheit == "pos" else korr)
    for r_, g in df.groupby("race_id"):
        mu, sd = g["staerke"].mean(), g["staerke"].std(ddof=0)
        for k, z in g.iterrows():
            top = G.loc[k].reindex(G.loc[k].abs().sort_values(ascending=False).index)[:4].items()
            p = 100 + 10 * (z["staerke"] - mu) / sd if sd and sd > 0 else 100.0
            out[(r_, int(z["no"]))] = {"p": int(round(p)),
                                       "pred": round(float(z["pred"]), 3) if meta.get("art", "regression") == "regression" else None,
                                       "sieg": round(float(z["sieg"]), 4),      # 4 Stellen: Außenseiter (Toto-Merkmale)
                                       "sieg_blind": round(float(z["sieg_blind"]), 4), "sieg_quelle": z["quelle"],
                                       "sieg_schatten": round(float(z["sieg_sh"]), 4) if sch_ else None,
                                       "wert": round(float(z["wert"]), 2) if pd.notna(z["wert"]) else None,
                                       "gold": bool(z["gold"]), "warn": bool(z["warn"]),
                                       "value_pct": round(float(z["value_pct"]), 1) if pd.notna(z["value_pct"]) else None,
                                       "treiber": [[n_, round(v_, 1)] for n_, v_ in top], "treiber_einheit": einheit}
    return out


# --------------------------------------------------------------------------
# Vorwärts-Test: Protokoll der Karten und laufende Auswertung
# --------------------------------------------------------------------------
def protokollieren(daten: dict, base: Path) -> Path | None:
    """Value-Faktor, goldener Rahmen, Siegchance und Cote der PMU-Prognose je Starter der Karte ins Protokoll
    (BASE/auswertung/value_protokoll.csv). Rennen, die schon drinstehen, werden ersetzt (Karte neu erstellt)."""
    zeilen = []
    for r in daten.get("races", {}).values():
        for x in r.get("runners", []):
            pw = x.get("power") or {}
            if x.get("nr") or pw.get("wert") is None:
                continue
            sel = (x.get("prono") or {}).get("sel") or {}
            zeilen.append({"date": daten.get("date"), "race_id": r.get("race_id"), "saddle_no": x.get("no"),
                           "horse": x.get("horse"), "racetype": r.get("type"), "wert": pw.get("wert"),
                           "gold": bool(pw.get("gold")), "warn": bool(pw.get("warn")), "sieg": pw.get("sieg"),
                           "fair": round(1 / pw["sieg"], 2) if pw.get("sieg") else None,
                           "cote_prono": sel.get("cote_dec"), "festkurs": (x.get("fk") or {}).get("sieg"),
                           "festkurs_platz": (x.get("fk") or {}).get("platz")})
    if not zeilen:
        return None
    pfad = Path(base) / PROTOKOLL
    pfad.parent.mkdir(parents=True, exist_ok=True)
    neu = pd.DataFrame(zeilen)
    if pfad.exists():
        alt = pd.read_csv(pfad, dtype={"race_id": str})
        neu = pd.concat([alt[~alt["race_id"].isin(neu["race_id"])], neu], ignore_index=True)
    neu.sort_values(["date", "race_id", "saddle_no"]).to_csv(pfad, index=False)
    return pfad


def value_auswertung(base: Path, hist: pd.DataFrame | None = None, log=print) -> pd.DataFrame:
    """Vorwärts-Test: Protokoll mit den Ergebnissen der Historie verbinden und gedachte 1-€-Siegwetten auswerten –
    alle Starter, goldener Rahmen, goldener Rahmen mit Prognose-Cote im Bereich QUOTE_BEREICH. Rendite zur Endquote,
    zur Morgenquote und – wenn in der Spalte „festkurs“ eingetragen – zum Festkurs."""
    pfad = Path(base) / PROTOKOLL
    if not pfad.exists():
        log(f"Noch kein Protokoll ({pfad}) – entsteht mit jeder Karte, sobald ein Value-Modell trainiert ist.")
        return pd.DataFrame()
    if hist is None:
        import regel_backtest as rb
        hist = rb.laden(Path(base))
    p = pd.read_csv(pfad, dtype={"race_id": str})
    erg = hist[["race_id", "saddle_no", "won", "placed", "finish_pos", "odds_final", "odds_morning"]].copy()
    erg["race_id"] = erg["race_id"].astype(str)
    d = p.merge(erg, on=["race_id", "saddle_no"], how="inner")
    d = d[d["finish_pos"].notna() | d["won"].notna()]
    lo, hi = QUOTE_BEREICH
    warn = d["warn"].eq(True) if "warn" in d else pd.Series(False, index=d.index)
    auswahl = [("alle", d), ("Warnsignal (unterstes Fünftel)", d[warn]), ("goldener Rahmen", d[d["gold"]]),
               (f"gold · Prognose {lo:g}–{hi:g}", d[d["gold"] & d["cote_prono"].between(lo, hi)]),
               (f"gold · Endquote {lo:g}–{hi:g}", d[d["gold"] & d["odds_final"].between(lo, hi)])]
    zeilen = []
    for name, t in auswahl:
        z = {"auswahl": name, "wetten": len(t), "siege": int(t["won"].sum()) if len(t) else 0,
             "tage": t["date"].nunique() if len(t) else 0}
        for spalte, label in (("odds_final", "endquote"), ("odds_morning", "morgenquote"), ("festkurs", "festkurs")):
            q = pd.to_numeric(t[spalte], errors="coerce") if spalte in t else pd.Series(dtype=float)
            m = q.notna() & (q > 1)
            z[f"rendite_{label}"] = round(float((t.loc[m, "won"] * q[m]).sum() / m.sum() - 1), 3) if m.sum() else None
            if label == "festkurs":
                z["wetten_festkurs"] = int(m.sum())
        zeilen.append(z)
    out = pd.DataFrame(zeilen)
    zeit = f"{d['date'].min()} bis {d['date'].max()}" if len(d) else "–"
    log(f"Vorwärts-Test Value-Modell ({zeit}, {d['race_id'].nunique()} Rennen mit Ergebnis):")
    log(out.to_string(index=False))
    return out


# --------------------------------------------------------------------------
# Verlässlichkeit der Modelle für die Claude-JSON (aus den gespeicherten Trainingsberichten)
# --------------------------------------------------------------------------
def _power_einordnung(luecke: float | None, rennen: int) -> str | None:
    """Klartext zum Abstand der Rangkorrelation Markt − Modell in einem Segment."""
    if luecke is None:
        return None
    t = ("fast so gut wie der Markt" if luecke < 0.025 else "etwas schwächer als der Markt" if luecke < 0.04 else
         "klar schwächer als der Markt – Abweichungen von der Prognose skeptischer sehen")
    return t + (" (wenige Testrennen, unsicher)" if rennen < 200 else "")


def _je_rennart_power(je: dict) -> dict:
    """Power je Renntyp/Altersgruppe auf den Testtagen, kompakt mit Einordnung gegen die Endquote."""
    out = {}
    for sp, zeilen in je.items():
        out[sp] = {}
        for z in zeilen:
            km = next((k for k in z if k.startswith("korr_") and k != "korr_markt"), None)
            sm = next((k for k in z if k.startswith("sieger_") and k != "sieger_markt"), None)
            ko, kmkt = z.get(km), z.get("korr_markt")
            luecke = round(kmkt - ko, 3) if ko is not None and kmkt is not None else None
            out[sp][z["segment"]] = {
                "rennen": z.get("rennen"), "rang_korr": ko, "rang_korr_markt": kmkt,
                "sieger_getroffen": z.get(sm), "sieger_getroffen_markt": z.get("sieger_markt"),
                "einordnung": _power_einordnung(luecke, z.get("rennen") or 0)}
    return out


def _je_rennart_value(je: dict) -> dict:
    """Value je Renntyp/Altersgruppe auf den Testtagen: Warnsignal (A/E unterstes Fünftel), A/E oberstes Fünftel,
    Gold-Rendite zur Endquote, mit Einordnung."""
    out = {}
    for sp, zeilen in je.items():
        out[sp] = {}
        for z in zeilen:
            au, gw, gr_ = z.get("ae_kombi_unten"), z.get("gold_wetten") or 0, z.get("gold_rendite")
            teile = []
            if au is not None:
                teile.append(f"Warnsignal {'verlässlich' if au <= 0.85 else 'schwach'} (A/E unten {au:.2f})")
            if gr_ is not None:
                teile.append(("Gold wenige Fälle, Rendite unsicher" if gw < 300 else
                              "Gold etwa ausgeglichen zur Endquote" if gr_ >= -0.05 else
                              f"Gold verlor im Test deutlich ({gr_:+.0%}) – Value hier nur als Warnsignal nutzen"))
            out[sp][z["segment"]] = {"starter": z.get("starter"), "ae_kombi_unten": au,
                                     "ae_kombi_oben": z.get("ae_kombi_oben"), "gold_wetten": gw, "gold_rendite": gr_,
                                     "einordnung": "; ".join(teile) or None}
    return out


def rennart(typ, alter_klasse=None, alter=None) -> tuple[str | None, str | None]:
    """Renntyp (4 Gruppen) und Altersgruppe eines heutigen Rennens – wie im Modell."""
    a = [v for v in (alter or []) if v is not None and not (isinstance(v, float) and np.isnan(v))]
    return renntyp3(typ), altersgruppe(alter_klasse, min(a) if a else np.nan, max(a) if a else np.nan)


def prognose_schatten(meta: dict) -> dict | None:
    """Gewichte der Prognose-Schicht für die Schattenversion: übernommen (prognose_schicht) oder – wenn der rollierende
    Test sie nicht übernommen hat – die aus allen Rennen geschätzten (Bericht, gewichte_alle)."""
    if meta.get("prognose_schicht"):
        return meta["prognose_schicht"]
    b = (meta.get("bericht") or {}).get("prognose_schicht (faire Siegchance × PMU-Prognose)") or {}
    return b.get("gewichte_alle") or None


def faire_quote_stand(modell: dict | None) -> dict | None:
    """Womit die faire Quote der Karte gerechnet ist (für die Änderungs-Marken im Value-Dashboard): Trainingsstand von
    Power und Value, Quellen der Power-Mischung, übernommene Schichten, κ des Value."""
    if not modell:
        return None
    meta = modell.get("meta") or {}
    pmx = meta.get("power_mix") or {}
    quellen = ["Power"] + [n_ for k_, n_ in (("sieg", "Power-sieg"), ("cat", "CatBoost")) if pmx.get(k_)]
    wm = (modell.get("wert") or {}).get("meta") or {}
    kap = wm.get("fair_kappa") if wm.get("fair_basis") == "power" else None
    return {"power_trainiert": meta.get("trainiert"), "wert_trainiert": wm.get("trainiert"),
            "schatten": {"prognose": prognose_schatten(meta)} if not meta.get("prognose_schicht") else None,
            "quellen": quellen if pmx else ["Power"], "power_mix": pmx or None,
            "kommentar_schicht": bool(meta.get("kommentar_schicht")),
            "prognose_schicht": bool(meta.get("prognose_schicht")), "value_kappa": kap}


def modell_info(modell: dict | None, vorwaerts: list | None = None) -> dict | None:
    """Kurzfassung der Prüfung beider Modelle mit Einordnung im Klartext – für Claude (Skill rennkarten-durchgang).
    power: Stärke-Einschätzung (blind nutzbar); value: Abweichung vom Markt (nur Marktteil); vorwaerts: laufender
    Vorwärts-Test aus dem Protokoll (value_auswertung), falls vorhanden."""
    if not modell:
        return None
    b = (modell.get("meta") or {}).get("bericht") or {}
    art = b.get("gewaehlt", "regression")
    m, mk, mt = b.get(f"modell ({art})") or b.get("modell") or {}, b.get("markt (Endquote)") or {}, b.get("markt_test") or {}
    z = mt.get("power_z")
    rot = b.get("rot") or {}
    power = {
        "pruefung": {"rennen": m.get("rennen"), "rang_korr": m.get("rang_korr"), "rang_korr_markt": mk.get("rang_korr"),
                     "sieger_getroffen": m.get("sieger_getroffen"), "sieger_getroffen_markt": mk.get("sieger_getroffen"),
                     "markt_test_z": z, "test_ab": b.get("test_ab") or b.get("lernen_bis")},
        "rote_starter": rot or None,
        "einordnung": ("Stärke-Einschätzung aus Form, Kennzahlen, Verbindungen und Abstammung (ohne heutige Quote). "
                       "Ordnet das Feld fast so gut wie die Endquote"
                       + (", weiß aber nichts, was der Markt nicht schon einpreist (Markttest z < 2): als eine Meinung "
                          "neben den Kennzahlen nutzen, nicht als Edge." if z is None or z < 2 else
                          "; der Markttest zeigt Zusatzwissen gegenüber der Endquote (z ≥ 2).")
                       + (f" Rote Starter (Power ≤ {ROT_AB}) stellten auf den Testtagen {rot['anteil_sieger']:.0%} der "
                          f"Sieger bei {rot['anteil_starter']:.0%} der Starter." if rot.get("anteil_sieger") is not None
                          else " Anteil roter Starter an den Siegern: erst nach neuem Training (power_modell.trainieren)."))}
    power["je_rennart"] = _je_rennart_power(b.get("je_rennart") or {})
    out = {"power": power}
    w = modell.get("wert")
    if w:
        bw = (w.get("meta") or {}).get("bericht") or {}
        f5 = bw.get("fuenftel") or []
        rt = {z_["auswahl"]: z_.get("rendite") for z_ in bw.get("rendite") or []}
        zw = bw.get("sieg_value_z")
        out["value"] = {
            "pruefung": {"ziel": bw.get("ziel", "platz"), "sieg_z": zw,
                         "ae_unterstes_fuenftel": {k: f5[0].get(k) for k in ("ae_platz", "ae_sieg", "ae_kombi")} if f5 else None,
                         "ae_oberstes_fuenftel": {k: f5[-1].get(k) for k in ("ae_platz", "ae_sieg", "ae_kombi")} if f5 else None,
                         "rendite_endquote": {k: rt.get(k) for k in ("alle", "oberste 10 %", "oberste 5 %")},
                         "gold_ab_faktor": bw.get("gold_ab_faktor"),
                         "test_ab": bw.get("test_ab") or bw.get("lernen_bis")},
            "einordnung": ("Value-Faktor ≈ wie oft das Pferd im Vergleich zur Erwartung des Marktes ins Geld kommt "
                           "(1 = wie der Markt, geeicht auf die Validierung, geprüft auf unberührten Testtagen). "
                           + ("Signal gegenüber der Endquote belegt (z ≥ 2). " if zw is not None and zw >= 2 else
                              "Signal gegenüber der Endquote nicht belegt. ")
                           + "Warnsignal (warnung, unterstes Fünftel) ist das verlässlichste Value-Signal: der Markt "
                             "überschätzt diese Pferde klar (A/E ≈ 0,7). Goldener Rahmen (oberste 10 %, nur bis "
                             f"Prognose-Cote {GOLD_COTE_MAX:g}) ist ein Hinweis, zur PMU-Endquote im Test ungefähr "
                             "ausgeglichen, darüber klar verlustreich (Außenseiter überwettet) – am ehesten zum Festkurs. "
                             "Nie alleinige Begründung für einen Angle.")}
        out["value"]["je_rennart"] = _je_rennart_value(bw.get("je_rennart") or {})
    out["faire_quote"] = faire_quote_stand(modell)
    if vorwaerts:
        out["vorwaerts_test"] = vorwaerts
    return out

"""Kategorien aus den PMU-Kommentaren nach dem Rennen (Spalte comment, französisch, seit Ende August 2026).

Fester Katalog aus Suchmustern statt KI je Kommentar: reproduzierbar, schnell, im Training und auf der Karte gleich.
Drei Ebenen:
  - kategorien: je Kommentar 0/1 je Kategorie (Start, Lage, Deckung, Tempo, Pech, Endphase …)
  - lage:       Lage im ersten Teil des Rennens als Zahl, 0 = an der Spitze … 1 = am Schluss (Ordinalangaben wie
                „en cinquième position“ über die Feldgröße)
  - vorlauf_merkmale: je Starter aus seinen FRÜHEREN Läufen (kein Blick in die Zukunft – der Kommentar entsteht erst
                nach dem Rennen): Gruppen des letzten Laufs, Laufstil (Ø Lage der letzten 3 Läufe), Pech in den
                letzten 3 Läufen und das Tempoprofil des heutigen Feldes (wie viele Führungspferde laufen mit)

    import kommentare as km
    K = km.kategorien(hist["comment"], hist["n_runners"])   # DataFrame 0/1, Index wie hist
    L = km.lage(hist["comment"], hist["n_runners"])         # 0 … 1, NaN ohne Lageangabe
    km.uebersicht(hist)                                     # Häufigkeit und Ø Platzanteil je Kategorie
    km.beispiele(hist, "behindert")                         # Stichprobe zum Gegenlesen
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

_A = r"[aà]"            # „A l'arrière“ am Satzanfang kommt ohne Akzent

# (Schlüssel, Bedeutung, Suchmuster) – Muster auf den kleingeschriebenen Kommentar, Apostrophe vereinheitlicht.
# vorne/hinten kommen aus der Lage (siehe LAGE_STUFEN), dazu die Muster hier für Stellen außerhalb des ersten Satzteils.
KATEGORIEN = [
    ("start_schlecht", "schlecht gestartet",
     r"mal (?:parti|sorti)e?|lentement des stalles|(?:parti|sorti)e? lentement|(?:manqué|raté) son départ"
     r"|départ (?:manqué|raté|laborieux|difficile)|en retard au départ|surpris au départ|s'est fait surprendre"
     r"|tardé à (?:se mettre|partir)|lent à se mettre en action|dernière? à (?:sortir|quitter)|temps de retard"
     r"|moins bien (?:parti|sorti)e?|(?:parti|sorti)e? moyennement|écart (?:sur sa (?:droite|gauche) )?(?:au départ|à la sortie"
     r"|à l'ouverture)|(?:parti|sorti)e? sur sa (?:droite|gauche) à l'ouverture|cabrée?|hésitation à la sortie"
     r"|restée? dans sa boite|gênée? (?:au départ|à la sortie des stalles)|(?:parti|sorti)e? mollement|mollement (?:parti|sorti)"
     r"|(?:parti|partie|départ) (?:à l'arrêt|sur un temps d'arrêt)|temps d'arrêt|trébuché à la sortie|reprise? en partant"),
    ("vorne", "vorne / Tempo gemacht",
     r"\ben tête\b|pris la tête|(?:^|grande? |principale? |seule? |co[- ]?)animat(?:eur|rice)|aux avant-postes|a animé"
     r"|animant|a mené|au commandement|aux commandes|imprim\w+ (?:un|le) (?:bon )?(?:rythme|train)|tête et corde"),
    ("hinten", "hinten gelaufen",
     r"queue (?:de|d'un|du) (?:petit )?peloton|arrière du (?:petit )?peloton|arrière[- ]garde|lanterne rouge|dernier tiers"
     r"|fermait la marche|derniers rangs|^(?:avant-)?derni(?:er|ère)\b"),
    ("ohne_deckung", "ohne Deckung / weiter Weg",
     r"nez au vent|sans abri|sans couverture|(?:troisième|quatrième|cinquième) épaisseur(?![^,.]{0,25}(?:abri|caché))"
     r"|largement (?:en )?dehors|perdu du terrain dans le tournant|à flanc de peloton"
     r"|contrainte? (?:de|d') (?:progresser|évoluer|conduire|mener)|conduit le wagon de (?:trois|quatre)"),
    ("tempo_langsam", "langsames Rennen",
     r"peu rythmée|rythme (?:très )?(?:lent|modéré|moyen)|train (?:très )?(?:lent|modéré)|faux rythme|sans rythme"
     r"|course tactique|petit train|allure modérée|rythme peu soutenu|sans se presser|train de sénateur"
     r"|peloton (?:compact|groupé)"),
    ("tempo_schnell", "schnelles Rennen",
     r"(?<!peu )(?<!très peu )rythmée|rythme (?:très )?(?:soutenu|élevé|rapide)|train (?:très )?(?:soutenu|rapide)"
     r"|train d'enfer|vive allure|sur un bon rythme|peloton (?:étiré|échelonné)|\bfuyarde?\b"),
    ("behindert", "behindert / keine Lücke",
     r"(?<!sans être )(?<!pas été )(?:gêné|bousculé|heurté|chahuté|tassé)e?(?! à un roc)"
     r"|enfermée?|barrée?|sans (?:trouver d'|)ouverture|(?:pas|jamais) (?:pu )?trouvé (?:l'|d'|une )?ouverture"
     r"|n'a trouvé (?:l'|une |d')?ouverture qu|tardé à trouver (?:l'|une |le )?(?:ouverture|passage)|manqué de place"
     r"|pas eu de place|coudées franches|à contretemps|(?:pas|jamais) eu (?:toutes )?ses aises|sans (?:avoir )?ses aises"
     r"|dû reprendre|sans espace|pas de passage|a dû (?:patienter|attendre) (?:pour|avant)|trop tard"
     r"|coincée? (?:derrière|le long|à la corde|entre|contre|dans)|n'a pu se dégager|dans l'impasse|sandwich"
     r"|contrainte? de (?:le |la )?reprendre|pour éviter (?:un|l')|passage se refermer|dérobade|par une vague"
     r"|serrée? (?:contre|à la corde|le long)|sans pouvoir (?:passer|se frayer)|emprise du peloton|s'extirper"
     r"|bloquée? (?:derrière|le long|à la corde|contre)|temporiser|cherché (?:le|un) passage|piégée? (?:le long|à la corde"
     r"|derrière|contre)|dû (?:contourner|se décaler|changer de ligne)|pas (?:pu|eu l'occasion de) s'exprimer"),
    ("stark", "stark beendet",
     r"fini fort|terminé fort|fini le plus vite|(?:terminé|fini) en trombe|très bien (?:terminé|fini)"
     r"|remarquablement|superbement|très fort|longue accélération|(?:vivement|très bien|fortement) accéléré"
     r"|fini très vite|regagn\w+ du terrain|refait du terrain|plus vite que|beau finish|fourni un (?:bon|bel|gros) effort"),
    ("gut_beendet", "ordentlich beendet",
     r"bien (?:terminé|fini)|(?:terminé|fini) courageusement|très correctement|honorablement|convenablement"
     r"|s'est bien défendue?|bien allongée?|courageusement|(?<!n'a pas )bien (?:accéléré|progressé)|plaisante action"
     r"|s'est (?:bien |vivement |très bien )?relancée?|résist\w+ (?:jusqu'au bout|au retour|à l'attaque|courageusement)"),
    ("nachgelassen", "nachgelassen / abgehängt",
     r"cédé|rend\w* les armes|baiss\w+ pavillon|plafonné|s'est éteinte?|\bcoincer\b|avant de coincer|marqu\w+ le pas"
     r"|\bcalé|décramponnée?|lâchée?\b|faibli|sans réaction|incapable|n'a jamais pu|n'a pu suivre|perdu pied"
     r"|affiché ses limites|nettement dominée?|vite dominée?|net retrait|dans le lointain|à distance|jamais (?:été )?dans le coup"
     r"|(?:terminé|fini|finir|terminer|conclure) à son rythme|aucun rôle|démunie?|fléchi|craqué|sombré|effondrée?|molli"
     r"|en perdition|baissé de pied|jeté l'éponge|demandé à souffler|lassitude|en (?:grande )?difficulté"
     r"|n'a fait que reculer|a reculé|progressivement dominée?"),
    ("ohne_steigerung", "keine Steigerung / nie gefährlich",
     r"n'a (?:pas )?pu (?:accélérer|changer de rythme|se rapprocher|se relancer|progresser|améliorer|placer une|quitter"
     r"|dépasser|revenir|refaire)|(?:pas|jamais) été en mesure|jamais (?:été )?(?:dangereu|menaçant|en course|vu)"
     r"|(?:sans|jamais|pas) (?:fait|faire) illusion|pris de vitesse|vainement"),
    ("unruhig", "unruhig / gezogen / ausgebrochen",
     r"\btendue?\b|a tiré|tirait|ardente?|fougueu|nerveu|difficile à (?:tenir|maîtriser)|en désaccord|bataillé"
     r"|rétif|récalcitrant|a versé|s'est déportée?|a manqué de tenue"),
    ("geschont", "nicht ausgeritten / geschont",
     r"n'insistant|sans insister|n'a pas insisté|ménagée?|(?:sans être|pas été) sollicitée?|laissée? finir"
     r"|pas inutilement|sans (?:être )?(?:poussée?|brusquée?)|ne l'a pas brusqué|n'a pas cherché à"),
    ("problem", "Problem / Zwischenfall",
     r"boiteu|boitill|blessée?|perdu un fer|déferrée?|saign|trébuch|fauté|glissée?|chute|tombée?|accident"
     r"|mal respir|n'a pas aimé le terrain|a buté|perdu l'équilibre|a fait une faute|s'est arrêtée?|a été arrêtée?"
     r"|pulled up|ne s'est pas employée?|désarçonn|se dérober|sauté le passage|problème|incident|éjecté"),
    ("leicht", "überlegen / leicht",
     r"facilement|aisément|avec autorité|avec facilité|sans être inquiétée?|s'est promenée?|en se jouant|d'autorité"
     r"|sans forcer|bien plus sûrement|impressionn|nettement détachée?|creusé l'écart|pris le large"),
    ("knapp", "knapp geschlagen",
     r"de peu|d'un rien|du minimum|sur le poteau|sur le fil|in extremis|d'une (?:courte )?(?:tête|encolure)"),
    ("merken", "Hinweis der Kommentatoren (merken)",
     r"à suivre|à revoir|malchanc|sans réussite|n'a pas eu de chance|mérite (?:mieux|un)|vaut mieux"
     r"|à retenir|prometteu|encourageant|plein d'enseignements|peut mieux|bonne rentrée|meilleur que (?:son|sa)"
     r"|certainement les moyens|avait les moyens"),
]
_RE = [(k, re.compile(m)) for k, _, m in KATEGORIEN]
NAMEN = {k: b for k, b, _ in KATEGORIEN}

# Lage im ersten Teil des Rennens: (Wert, Muster); der früheste Treffer im Text gewinnt (bei gleicher Stelle die erste
# Stufe). Neben/hinter dem Führenden steht vor „animateur“, sonst würde „dans le sillage de l'animateur“ zur Spitze.
LAGE_STUFEN = [
    (0.12, rf"(?:au côté|{_A} la hanche|{_A} l'extérieur|{_A} l'intérieur|en dehors|aux côtés|au contact|à proximité"
           rf"|à la hauteur|aux basques) d(?:e l'|e la |u |es )(?:co[- ]?)?animat|aux avant-postes|ligne de tête"
           rf"|groupe de tête|wagon de (?:deux|tête)|wagon de \w+ à l'avant|(?:en|à la) deuxième position|seconde? position"
           rf"|parmi les premi|(?:à|a) (?:une|deux|trois quarts|une demi|quelques) [\w -]*longueurs? d(?:e l'|e la |u )"
           rf"(?:co[- ]?)?animat|{_A} l'avant (?:du|d'un) peloton|co[- ]?anim\w+ (?:à l'|en dehors|à son|au côté)"
           rf"|après avoir coanimé"),
    (0.22, rf"dans (?:le sillage|le dos|la foulée)|derrière (?:l'|la |le |les )(?:co[- ]?)?animat"
           rf"|derrière les (?:premiers|leaders)|deux au carré|non loin des (?:animat|premiers|leaders)"
           rf"|près des (?:premiers|animat)|en léger retrait|en bon rang|en embuscade|(?:en|à la) troisième position"),
    (0.0, rf"(?:^|grande? |principale? |seule? |première |co[- ]?)animat(?:eur|rice)|\ben tête\b|aux commandes"
          rf"|au commandement|tête et corde|pris la tête|a mené|a animé|imprimé|effacé son numéro"),
    (0.35, rf"(?:troisième|3e) (?:et dernière )?(?:ligne|rideau)|première (?:moitié|partie)|(?:en|à la) quatrième position"),
    (0.45, rf"(?:quatrième|cinquième) (?:et dernière )?(?:ligne|rideau)|(?:en|à la) (?:cinquième|sixième) position"),
    (0.5, rf"mi[- ]peloton|au sein (?:du|d'un) (?:petit )?peloton|au (?:coeur|cœur|milieu|centre) (?:du|d'un) (?:petit )?"
          rf"(?:peloton|paquet)|dans le peloton|deuxième tiers|{_A} flanc de peloton"),
    (0.7, rf"(?:seconde|deuxième) (?:moitié|partie)|sixième ligne"),
    (0.85, rf"dernier tiers|l'arrière (?:du|d'un) (?:petit )?peloton|en (?:net )?retrait du peloton|derniers rangs"
           rf"|antépénultième|parmi les derni"),
    (0.92, rf"avant-derni(?:er|ère)"),
    (1.0, rf"queue (?:de|du|d'un) (?:petit )?peloton|arrière-garde|lanterne rouge|ferm\w+ la marche|^derni(?:er|ère)\b"
          rf"|(?:en|à la) dernière position|vite derni(?:er|ère)|quitté (?:la )?dernière|attardée?"),
]
_LAGE_RE = [(v, re.compile(m)) for v, m in LAGE_STUFEN]
_ORD = {"deuxième": 2, "troisième": 3, "quatrième": 4, "cinquième": 5, "sixième": 6, "septième": 7, "huitième": 8,
        "neuvième": 9, "dixième": 10, "onzième": 11, "douzième": 12, "treizième": 13, "quatorzième": 14, "quinzième": 15}
_ORD_RE = re.compile(rf"(?:(?:en|à la) ({'|'.join(_ORD)}) (?:(?:et|ou) [\w-]+ )?position"
                     rf"|^(?:\w+ )?({'|'.join(_ORD)}) d(?:u|'un) (?:petit )?peloton)")
# Lage nur bis zum ersten Hinweis auf die Endphase (die Lage vor dem Schlussbogen zählt, nicht der Einlauf)
_ENDPHASE = re.compile(r"\b(?:ligne droite|tournant final|dernier tournant|à \d|mètres du|dans les derniers|a terminé"
                       r"|a fini|s'est retrouvée?|a pris l'avantage)\b")
VORNE_BIS, HINTEN_AB = 0.15, 0.85      # Lage → Kategorie vorne/hinten; Laufstil „Führungspferd“ bis VORNE_BIS


def _norm(t) -> str:
    return str(t).lower().replace("’", "'").replace("`", "'") if isinstance(t, str) and t.strip() else ""


def _lage_eins(s: str, n) -> float:
    if not s:
        return np.nan
    anfang = _ENDPHASE.split(s, maxsplit=1)[0]
    beste = None
    for v, r in _LAGE_RE:
        t = r.search(anfang)
        if t and (beste is None or t.start() < beste[1]):
            beste = (v, t.start())
    m = _ORD_RE.search(anfang)
    if m and n == n and n and n > 2 and (beste is None or m.start() <= beste[1]):
        return min(1.0, (_ORD[m.group(1) or m.group(2)] - 1) / (n - 1))
    return beste[0] if beste else np.nan


def lage(texte: pd.Series, n_runners: pd.Series | None = None) -> pd.Series:
    """Lage im ersten Teil des Rennens: 0 = an der Spitze … 1 = am Schluss; NaN, wenn der Kommentar keine Lage nennt.
    Ohne n_runners zählen Ordinalangaben („en cinquième position“) nicht."""
    n = (pd.to_numeric(n_runners, errors="coerce") if n_runners is not None
         else pd.Series(np.nan, index=texte.index))
    return pd.Series([_lage_eins(s, k) for s, k in zip(texte.map(_norm), n.to_numpy())], index=texte.index, dtype=float)


def kategorien(texte: pd.Series, n_runners: pd.Series | None = None) -> pd.DataFrame:
    """Je Kommentar 0/1 je Kategorie; ohne Kommentar NaN (unbekannt, nicht „nichts passiert“).
    vorne/hinten: Muster oder Lage (bis VORNE_BIS bzw. ab HINTEN_AB)."""
    t = texte.map(_norm)
    hat = t.ne("")
    out = pd.DataFrame({k: t.map(lambda s, r=r: float(bool(r.search(s)))) for k, r in _RE}, index=texte.index)
    L = lage(texte, n_runners)
    out["vorne"] = np.maximum(out["vorne"], (L <= VORNE_BIS).astype(float))
    out["hinten"] = np.maximum(out["hinten"], (L >= HINTEN_AB).astype(float)) * (L.isna() | (L > VORNE_BIS))
    return out.where(hat)


def _pos_plus(d: pd.DataFrame) -> pd.Series:
    n = pd.to_numeric(d["n_runners"], errors="coerce")
    return ((n - pd.to_numeric(d["finish_pos"], errors="coerce")) / (n - 1)).where(n > 1).fillna(0)


def uebersicht(d: pd.DataFrame) -> pd.DataFrame:
    """Häufigkeit und Ø Platzanteil (Pos+) je Kategorie – Kontrolle, ob der Katalog trifft, was er soll; dazu, wie
    viele Kommentare keine Kategorie und keine Lage haben."""
    k = kategorien(d["comment"], d.get("n_runners"))
    pos = _pos_plus(d)
    zeilen = [{"kategorie": c, "bedeutung": NAMEN[c], "anteil_%": round(100 * k[c].mean(), 1),
               "pos_mit": round(float(pos[k[c] == 1].mean()), 3), "pos_ohne": round(float(pos[k[c] == 0].mean()), 3)}
              for c in k.columns]
    L = lage(d["comment"], d.get("n_runners"))
    hat = k.notna().all(axis=1)
    zeilen.append({"kategorie": "(ohne Treffer)", "bedeutung": "keine Kategorie",
                   "anteil_%": round(100 * float((k[hat].sum(axis=1) == 0).mean()), 1)})
    zeilen.append({"kategorie": "(lage)", "bedeutung": "Lage erkannt (0 Spitze … 1 Schluss)",
                   "anteil_%": round(100 * float(L[hat].notna().mean()), 1)})
    return pd.DataFrame(zeilen)


def beispiele(d: pd.DataFrame, kategorie: str, n: int = 8, seed: int = 0) -> list[str]:
    """Zufällige Kommentare mit Treffer in einer Kategorie (zum Gegenlesen der Muster); kategorie="-" = ohne Treffer."""
    k = kategorien(d["comment"], d.get("n_runners"))
    m = (k.sum(axis=1) == 0) & k.notna().all(axis=1) if kategorie == "-" else k[kategorie] == 1
    return d.loc[m, "comment"].sample(min(n, int(m.sum())), random_state=seed).tolist()


# Gruppen des letzten Laufs für die Korrekturschicht der fairen Siegchance (wenige Daten: wenige, grobe Merkmale)
GRUPPEN = {"k_vorne": ["vorne"], "k_pech": ["behindert", "start_schlecht", "problem", "geschont"],
           "k_ohne_deckung": ["ohne_deckung"], "k_gut": ["stark", "gut_beendet"], "k_nachgelassen": ["nachgelassen"],
           "k_knapp": ["knapp"]}
# dazu aus mehreren Läufen und dem Feld (VORLAUF_N Läufe zurück):
#   k_stil          Ø Lage der letzten VORLAUF_N Läufe − 0,5 (unbekannt NaN; in der Schicht zählt das 0 = Mitte)
#   k_pech3         Pech in einem der letzten VORLAUF_N Läufe (0/1)
#   k_vorne_feld    Führungspferd (Stil ≤ VORNE_BIS) in einem Feld mit mindestens FELD_VORNE_VIEL Führungspferden
#   k_hinten_tempo  Pferd von hinten (Stil ≥ HINTEN_STIL) in einem solchen Feld (Tempo vorne hilft den Späten)
VORLAUF_N, FELD_VORNE_VIEL, HINTEN_STIL = 3, 3, 0.6
MEHRLAUF = ["k_stil", "k_pech3", "k_vorne_feld", "k_hinten_tempo"]
MERKMALE = list(GRUPPEN) + MEHRLAUF


def vorlauf_merkmale(hist: pd.DataFrame, zeilen: pd.DataFrame) -> pd.DataFrame:
    """Je Zeile (horse_id, date) die Kommentar-Merkmale MERKMALE aus den Läufen davor – nur frühere Läufe, am selben
    Tag nicht. Gruppen des letzten Laufs: 0/1, NaN, wenn er keinen Kommentar hat oder es keinen gibt. Mehrlauf-Merkmale
    aus den letzten VORLAUF_N Läufen (Läufe ohne Kommentar zählen mit, tragen aber nichts bei); die Feld-Merkmale
    brauchen race_id in zeilen (sonst NaN). Index wie zeilen."""
    leer = pd.DataFrame(np.nan, index=zeilen.index, columns=MERKMALE)
    if "comment" not in hist or not len(zeilen):
        return leer
    h = hist[[c for c in ("horse_id", "date", "comment", "n_runners") if c in hist]].copy()
    if "extern" in hist:
        h = h[~hist["extern"].eq(True)]
    h["date"] = pd.to_datetime(h["date"])
    h = h.dropna(subset=["horse_id", "date"])
    h["horse_id"] = h["horse_id"].astype(str)
    k = kategorien(h["comment"], h.get("n_runners"))
    for g, cs in GRUPPEN.items():
        h[g] = k[cs].max(axis=1, skipna=False)
    h["_lage"] = lage(h["comment"], h.get("n_runners"))
    h["_pech"] = h["k_pech"]
    h = h.drop(columns=[c for c in ("comment", "n_runners") if c in h]).sort_values(["horse_id", "date"], kind="stable")
    h = h.drop_duplicates(["horse_id", "date"], keep="last")
    # Stand NACH jedem Lauf über die letzten VORLAUF_N Läufe (dieser eingeschlossen); merge_asof ohne gleichen Tag
    # liefert dann je Zeile den Stand nach dem letzten Lauf davor
    roll = h.groupby("horse_id", sort=False)[["_lage", "_pech"]].rolling(VORLAUF_N, min_periods=1)
    h["_stil"] = roll["_lage"].mean().reset_index(level=0, drop=True) if len(h) else np.nan
    h["k_pech3"] = roll["_pech"].max().reset_index(level=0, drop=True) if len(h) else np.nan
    z = pd.DataFrame({"horse_id": zeilen["horse_id"].astype(str).to_numpy(), "date": pd.to_datetime(zeilen["date"]).to_numpy(),
                      "_i": np.arange(len(zeilen))}).sort_values("date", kind="stable")
    h = h.sort_values("date", kind="stable")
    m = pd.merge_asof(z, h, on="date", by="horse_id", allow_exact_matches=False, direction="backward").sort_values("_i")
    out = pd.DataFrame(index=zeilen.index, columns=MERKMALE, dtype=float)
    out[list(GRUPPEN)] = m[list(GRUPPEN)].to_numpy(dtype=float)
    stil = m["_stil"].to_numpy(dtype=float)
    out["k_stil"] = stil - 0.5
    out["k_pech3"] = m["k_pech3"].to_numpy(dtype=float)
    if "race_id" in zeilen:
        rid = zeilen["race_id"].astype(str).to_numpy()
        vorne = pd.Series(stil <= VORNE_BIS).groupby(rid).transform("sum").to_numpy()
        viel = vorne >= FELD_VORNE_VIEL
        out["k_vorne_feld"] = np.where(np.isnan(stil), np.nan, (stil <= VORNE_BIS) & viel)
        out["k_hinten_tempo"] = np.where(np.isnan(stil), np.nan, (stil >= HINTEN_STIL) & viel)
    return out

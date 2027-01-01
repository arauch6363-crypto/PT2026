"""Kalman-Rating (#382): je Pferd die Stärke und ihre Unsicherheit, geschätzt aus den Längen zum Sieger.

Messwert je Lauf: y = −√min(Längen, Deckel) + gamma · (Gewicht − Ø Gewicht des Feldes); ausgeritten oder nicht im Ziel zählt
wie der Deckel. Das Modell dahinter: y = Stärke des Pferdes + gemeinsamer Effekt des Rennens + Messrauschen. Ohne Rennen
wächst die Unsicherheit, höchstens bis zu der eines neuen Pferdes; je unsicherer das Rating, desto stärker zählt der nächste
Lauf. Herleitung und Belege: docs/recherche_powermodell_merkmale_2026-12-30.md, Abschnitt 2.2.

Gewertet werden Läufe der PMU-Historie aus Rennen, in denen mindestens zwei Pferde bekannte Längen haben. Ein Platz ohne
bekannte Längen zählt nicht, ebenso externe Läufe (PMH/Ausland): Von ihnen kennt die Historie nur einzelne Pferde.

Ein neues Pferd startet mit dem Mittel früherer Starter in Rennen gleicher Preisgeld- und Altersklasse.

Die Merkmale daraus (kal_…) sind verworfen (#382: im Test z = −1,02). Die Rechnung bleibt bis zum Ergebnis von #383: koennen.py
baut auf dem Rest je Lauf auf (Leistung minus Rennen minus Stärke vor dem Rennen).

    d = vorbereiten(h, heute)
    stand = filtern(d, **schaetzen(h, lern_maske))"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

NULLTAG = pd.Timestamp("2000-01-01")                  # Tage werden ab hier gezählt
# Zur Wahl auf dem Lern-Abschnitt. Startwert und Zuwachs im Verhältnis zum Messrauschen, das sich danach ausrechnen lässt
DECKEL = (5.0, 10.0, 15.0, 20.0)                     # Längen
GAMMA = (0.0, 0.025, 0.05, 0.1, 0.15, 0.2)           # Wurzel-Längen je kg
START_JE_RAUSCHEN = (0.1, 0.2, 0.4, 0.8, 1.6)
ZUWACHS_JE_RAUSCHEN = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)      # je Jahr
PREIS_GRENZEN = (10_000, 15_000, 20_000, 30_000, 50_000, 100_000)     # Preisgeldklassen (€)


@dataclass(frozen=True)
class Laeufe:
    """Historie nach Tag, Rennen und Startnummer sortiert; gewertete Läufe zusätzlich als Positionen „lauf“."""
    index: pd.Index             # Index der Historie in dieser Reihenfolge
    tag: np.ndarray             # Tage seit 2000
    pferd: np.ndarray           # laufende Nummer
    klasse: np.ndarray          # Preisgeld × Altersgruppe, laufende Nummer
    kg: np.ndarray              # Gewicht minus Ø des Feldes; unbekannt = 0
    laengen: np.ndarray         # Längen zum Sieger, ungedeckelt; ausgeritten oder nicht im Ziel = unendlich
    lauf: np.ndarray            # gewertete Läufe
    rennen: np.ndarray          # Beginn jedes gewerteten Rennens in lauf
    je_lauf: np.ndarray         # laufende Nummer des Rennens je gewertetem Lauf


@dataclass(frozen=True)
class Stand:
    """Ergebnis des Filters: mu und varianz je Zeile vor dem Rennen; rest und streuung je gewertetem Lauf. mu und rest haben
    eine Spalte je gamma."""
    mu: np.ndarray
    varianz: np.ndarray
    rest: np.ndarray            # Messwert minus Effekt des Rennens minus Stärke vor dem Rennen
    streuung: np.ndarray        # Varianz von Stärke und Messrauschen zusammen


def vorbereiten(h: pd.DataFrame, heute: pd.Series) -> Laeufe:
    import power_modell as pm                         # erst hier: power_modell lädt über historie_merkmale auch diese Datei
    h = h.assign(date=pd.to_datetime(h["date"]), race_id=h["race_id"].astype(str),
                 _heute=heute.reindex(h.index).fillna(False).astype(bool))
    h = h.sort_values(["date", "race_id", "saddle_no"], kind="stable")
    zahl = lambda c: pd.to_numeric(h[c], errors="coerce").astype(float) if c in h else pd.Series(np.nan, index=h.index)
    ja = lambda c: h[c].eq(True).to_numpy(dtype=bool, na_value=False) if c in h else np.zeros(len(h), dtype=bool)
    r = h["race_id"]
    platz, alter = zahl("finish_pos"), zahl("age").groupby(r)
    bekannt = zahl("lengths_behind").clip(lower=0).mask(platz == 1, 0.0).where(platz.notna())
    laengen = bekannt.mask(platz.isna() | (bekannt.notna() & ja("ausgeritten")), np.inf)
    gilt = ~h["_heute"].to_numpy() & ~ja("extern")
    genug = (bekannt.notna() & gilt).groupby(r).transform("sum") >= 2
    lauf = np.flatnonzero((gilt & genug & laengen.notna()).to_numpy())
    nr = r.to_numpy()[lauf]
    neu = np.r_[True, nr[1:] != nr[:-1]] if len(lauf) else np.zeros(0, dtype=bool)
    gruppe = [pm.altersgruppe(k if isinstance(k, str) else None, a, b) for k, a, b in zip(
        h["conditions_age"] if "conditions_age" in h else [None] * len(h), alter.transform("min"), alter.transform("max"))]
    preis = zahl("prize_eur")
    preisklasse = np.where(preis.notna(), np.searchsorted(PREIS_GRENZEN, preis, side="right"), -1)
    kg = zahl("weight_kg")
    return Laeufe(index=h.index, tag=(h["date"] - NULLTAG).dt.days.to_numpy(),
                  pferd=pd.factorize(h["horse_id"].astype(str))[0],
                  klasse=pd.MultiIndex.from_arrays([preisklasse, pd.Series(gruppe, dtype=object).fillna("?")]).factorize()[0],
                  kg=(kg - kg.groupby(r).transform("mean")).fillna(0.0).to_numpy(), laengen=laengen.to_numpy(), lauf=lauf,
                  rennen=np.flatnonzero(neu), je_lauf=np.cumsum(neu) - 1)


def filtern(d: Laeufe, *, gamma, deckel: float, start_varianz: float, zuwachs_je_tag: float,
            mess_varianz: float) -> Stand:
    """Kalman-Filter über die ganze Historie, Tag für Tag: erst den Stand aller Starter ablesen, dann mit den Ergebnissen des
    Tages weiterrechnen. gamma: ein Wert oder mehrere; Varianzen und Gewichte des Filters hängen nicht davon ab."""
    gamma = np.atleast_1d(np.asarray(gamma, dtype=float))
    n, pferde = len(d.tag), int(d.pferd.max(initial=-1)) + 1
    y = -np.sqrt(np.minimum(d.laengen[d.lauf], deckel))[:, None] + d.kg[d.lauf][:, None] * gamma
    mu, varianz = np.empty((n, len(gamma))), np.empty(n)
    rest, streuung = np.empty_like(y), np.empty(len(y))
    m, P = np.zeros((pferde, len(gamma))), np.full(pferde, start_varianz)
    zuletzt, da = np.zeros(pferde), np.zeros(pferde, dtype=bool)
    summe, anzahl = np.zeros((int(d.klasse.max(initial=-1)) + 1, len(gamma))), np.zeros(int(d.klasse.max(initial=-1)) + 1)
    tage = np.r_[np.flatnonzero(np.r_[True, d.tag[1:] != d.tag[:-1]]), n] if n else np.zeros(1, dtype=int)
    lauf_ab = np.searchsorted(d.lauf, tage)
    rennen_ab = np.searchsorted(d.rennen, lauf_ab)
    for t in range(len(tage) - 1):
        z = slice(tage[t], tage[t + 1])
        p, k = d.pferd[z], d.klasse[z]
        kennt = da[p]
        # neues Pferd: Mittel der früheren Starter seiner Klasse; gab es keine, aller früheren Starter; am ersten Tag 0
        alle = summe.sum(axis=0) / max(anzahl.sum(), 1)
        start = np.where(anzahl[k][:, None] > 0, summe[k] / np.maximum(anzahl[k], 1)[:, None], alle)
        mu[z] = np.where(kennt[:, None], m[p], start)
        varianz[z] = np.where(kennt, np.minimum(P[p] + zuwachs_je_tag * (d.tag[z] - zuletzt[p]), start_varianz), start_varianz)
        a, b = lauf_ab[t], lauf_ab[t + 1]
        if a == b:
            continue
        i = d.lauf[a:b]
        ab, je = d.rennen[rennen_ab[t]:rennen_ab[t + 1]] - a, d.je_lauf[a:b] - rennen_ab[t]
        S = varianz[i] + mess_varianz
        gewicht = np.add.reduceat(1 / S, ab)
        effekt = np.add.reduceat((y[a:b] - mu[i]) / S[:, None], ab) / gewicht[:, None]
        v, K = y[a:b] - mu[i] - effekt[je], varianz[i] / S
        rest[a:b], streuung[a:b] = v, S
        gelaufen = d.pferd[i]
        m[gelaufen] = nachher = mu[i] + K[:, None] * v
        P[gelaufen] = varianz[i] * (1 - K) + K ** 2 / gewicht[je]
        zuletzt[gelaufen], da[gelaufen] = d.tag[i], True
        np.add.at(summe, d.klasse[i], nachher)
        np.add.at(anzahl, d.klasse[i], 1)
    return Stand(mu, varianz, rest, streuung)


def schaetzen(h: pd.DataFrame, ziel_maske: pd.Series) -> dict:
    """Einstellungen durch Vorhersage des jeweils nächsten Laufs, bewertet nur auf Rennen des Lern-Abschnitts (ziel_maske).

    Je Deckel gewinnt die größte Wahrscheinlichkeit der eingetretenen Messwerte. Zwischen den Deckeln geht das nicht, weil
    jeder die Messwerte anders staucht; dort zählt, wie viel vom Platzanteil im Rennen Stärke und Gewicht erklären."""
    import power_modell as pm
    d = vorbereiten(h, pd.Series(False, index=h.index))
    lern = ziel_maske.reindex(d.index).to_numpy(dtype=bool)
    im_lern = np.flatnonzero(lern[d.lauf[d.rennen]]) if len(d.rennen) else np.zeros(0, dtype=int)
    if not len(im_lern):
        raise ValueError("Kalman-Rating: Im Lern-Abschnitt gibt es kein Rennen mit Einlauf und Längen")
    je_rennen = lambda v: np.add.reduceat(v, d.rennen)[im_lern].sum(axis=0)
    frei = je_rennen(np.ones(len(d.lauf))) - len(im_lern)             # der Effekt je Rennen kostet einen Messwert
    platz = pm.ziel(h).reindex(d.index).to_numpy(dtype=float)
    zeilen = lern & np.isfinite(platz)
    rennen = pd.factorize(h["race_id"].reindex(d.index).astype(str))[0][zeilen]
    mitte = lambda v: v - (np.bincount(rennen, v) / np.maximum(np.bincount(rennen), 1))[rennen]
    platz = mitte(platz[zeilen])

    beste = None
    for deckel in DECKEL:
        je_deckel = None
        for start in START_JE_RAUSCHEN:
            for zuwachs in ZUWACHS_JE_RAUSCHEN:
                s = filtern(d, gamma=GAMMA, deckel=deckel, start_varianz=start, zuwachs_je_tag=zuwachs / 365, mess_varianz=1.0)
                # Alle Varianzen mal rauschen: Die Ratings bleiben gleich, das beste rauschen folgt direkt aus den Resten
                rauschen = je_rennen(s.rest ** 2 / s.streuung[:, None]) / frei
                logdet = je_rennen(np.log(s.streuung)) + np.log(np.add.reduceat(1 / s.streuung, d.rennen))[im_lern].sum()
                verlust = frei * np.log(rauschen) + logdet            # −2 · ln Wahrscheinlichkeit, ohne Konstanten
                g = int(np.argmin(verlust))
                if je_deckel is None or verlust[g] < je_deckel[0]:
                    je_deckel = (verlust[g], start, zuwachs, GAMMA[g], rauschen[g], s.mu[:, g])
        _, start, zuwachs, gamma, rauschen, mu = je_deckel
        vorhersage = mitte((mu - gamma * d.kg)[zeilen])
        streuung = (vorhersage ** 2).sum() * (platz ** 2).sum()
        erklaert = max((vorhersage * platz).sum(), 0.0) ** 2 / streuung if streuung > 0 else 0.0
        if beste is None or erklaert > beste[0]:
            beste = (erklaert, {"zuwachs_je_tag": zuwachs / 365 * rauschen, "start_varianz": start * rauschen,
                                "mess_varianz": rauschen, "gamma": gamma, "deckel": deckel})
    return {k: float(f"{v:.4g}") for k, v in beste[1].items()}         # gerundet, wie sie auch im Kommentar stehen

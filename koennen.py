"""Können von Jockey und Trainer bei gleichem Pferd (#383, Merkmale gem_…).

Grundlage ist der Rest je Lauf aus dem Kalman-Rating (kalman.py): Leistung minus Effekt des Rennens minus Stärke des Pferdes vor
dem Rennen, also besser oder schlechter als vom Pferd erwartet. Zu jedem Monatsbeginn werden aus den Läufen der 730 Tage davor
(Gewicht 0,5^(Tage/365)) die Beiträge aller Jockeys und Trainer gemeinsam geschätzt:

    min Σ w · (Rest − Jockey − Trainer − Mittel des Rennens)² + schrumpfung_jockey · Σ Jockey² + schrumpfung_trainer · Σ Trainer²

Wer darin nicht vorkommt, hat den Beitrag 0. Herleitung und Belege: docs/recherche_powermodell_merkmale_2026-12-30.md, 2.3.

Merkmale; die Beiträge gelten den ganzen Monat, gem_form kennt alle Läufe bis zum Vortag:
    gem_jockey    Beitrag des heutigen Jockeys (Wurzel-Längen, > 0: besser als vom Pferd erwartet)
    gem_jockey_w  Summe der Gewichte seiner Ritte; 0 = unbekannt
    gem_trainer   Beitrag des heutigen Trainers
    gem_wechsel   Beitrag des heutigen minus Beitrag des vorigen (letzter Lauf mit bekanntem Jockey); leer ohne solchen Lauf
    gem_form      Mittel der letzten höchstens drei gewerteten Läufe: Rest minus Beitrag des damaligen Jockeys; leer ohne Lauf

Aufruf über historie_merkmale.GRUPPEN["Jockey und Trainer"]."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

import kalman

FENSTER_TAGE = 730
HALBWERTSZEIT = 365
# Zur Wahl auf dem Lern-Abschnitt, in gewichteten Ritten bzw. Startern; die stärkste zuerst: Sie gilt bei Gleichstand
SCHRUMPFUNG = (3000.0, 1000.0, 300.0, 100.0, 30.0, 10.0, 3.0)
_EIGENE = ("schrumpfung_jockey", "schrumpfung_trainer")       # übrige Einstellungen: die des Ratings


@dataclass(frozen=True)
class _Daten:
    """Historie in der Reihenfolge von kalman.vorbereiten. Jockey und Trainer als laufende Nummer, unbekannt = −1."""
    d: kalman.Laeufe
    monat: np.ndarray           # Beginn des Monats je Zeile, gezählt wie d.tag
    jockey: np.ndarray
    trainer: np.ndarray
    rest: np.ndarray            # je gewertetem Lauf
    rest_mitte: np.ndarray      # derselbe minus Mittel des Rennens
    heute: np.ndarray


@dataclass(frozen=True)
class _Gleichung:
    """Normalgleichung eines Monats ohne Schrumpfung: erst die Jockeys, dann die Trainer aus dem Fenster."""
    jockeys: np.ndarray
    trainer: np.ndarray
    A: np.ndarray
    b: np.ndarray
    gewicht_jockey: np.ndarray  # Summe der Gewichte je Jockey (alle Nummern, letzte = unbekannt = 0)
    n_trainer: int


def _im_rennen(d: kalman.Laeufe, wert: np.ndarray) -> np.ndarray:
    """Werte je gewertetem Lauf minus Mittel ihres Rennens."""
    if not len(wert):
        return wert
    return wert - (np.add.reduceat(wert, d.rennen) / np.bincount(d.je_lauf))[d.je_lauf]


def _vorbereiten(h: pd.DataFrame, heute: pd.Series, rating: dict) -> _Daten:
    d = kalman.vorbereiten(h, heute)
    rest = kalman.filtern(d, **rating).rest[:, 0]
    h = h.loc[d.index]
    nummer = lambda c: (pd.factorize(h[c].astype(object).where(h[c].notna() & h[c].ne(""), None))[0] if c in h
                        else np.full(len(h), -1))
    beginn = pd.to_datetime(h["date"]).dt.to_period("M").dt.start_time
    return _Daten(d=d, monat=(beginn - kalman.NULLTAG).dt.days.to_numpy(), jockey=nummer("jockey_key"),
                  trainer=nummer("trainer_key"), rest=rest, rest_mitte=_im_rennen(d, rest),
                  heute=heute.reindex(d.index).fillna(False).to_numpy(dtype=bool))


def _gleichung(q: _Daten, beginn: int) -> _Gleichung:
    from scipy import sparse                          # kommt mit lightgbm; ohne die Gruppe braucht es niemand
    d, tage = q.d, q.d.tag[q.d.lauf]
    a, b = np.searchsorted(tage, [beginn - FENSTER_TAGE, beginn])
    i = d.lauf[a:b]
    w = 0.5 ** ((beginn - tage[a:b]) / HALBWERTSZEIT)
    teile, namen = [], []
    for wer in (q.jockey[i], q.trainer[i]):
        kennt = np.flatnonzero(wer >= 0)
        wer_da, spalte = np.unique(wer[kennt], return_inverse=True)
        teile.append(sparse.csr_array((np.ones(len(kennt)), (kennt, spalte)), shape=(len(i), len(wer_da))))
        namen.append(wer_da)
    Z = sparse.hstack(teile, format="csr")
    # Das Mittel des Rennens herausrechnen: Alle Läufe eines Rennens haben dasselbe Gewicht
    r = d.je_lauf[a:b] - (d.je_lauf[a] if b > a else 0)
    R = sparse.csr_array((np.ones(len(i)), (r, np.arange(len(i)))), shape=(int(r.max(initial=-1)) + 1, len(i)))
    C = R @ Z
    w_r = (R @ w) / (R @ np.ones(len(i))) ** 2        # Gewicht des Rennens / Zahl der Läufe
    A = (Z.T @ (Z * w[:, None]) - C.T @ (C * w_r[:, None])).toarray()
    bekannt = q.jockey[i] >= 0
    return _Gleichung(*namen, A=A, b=Z.T @ (w * q.rest_mitte[a:b]), n_trainer=int(q.trainer.max(initial=-1)) + 1,
                      gewicht_jockey=np.bincount(q.jockey[i][bekannt], w[bekannt], minlength=int(q.jockey.max(initial=-1)) + 2))


def _beitraege(g: _Gleichung, schrumpfung_jockey: float, schrumpfung_trainer: float) -> tuple[np.ndarray, np.ndarray]:
    """Beitrag je Jockey- und je Trainer-Nummer. Der letzte Platz ist 0 und gehört den Unbekannten (Nummer −1)."""
    jockey, trainer = np.zeros(len(g.gewicht_jockey)), np.zeros(g.n_trainer + 1)
    if len(g.b):
        from scipy.linalg import solve
        nj = len(g.jockeys)
        schrumpf = np.r_[np.full(nj, schrumpfung_jockey), np.full(len(g.trainer), schrumpfung_trainer)]
        x = solve(g.A + np.diag(schrumpf), g.b, assume_a="pos", overwrite_a=True)
        jockey[g.jockeys], trainer[g.trainer] = x[:nj], x[nj:]
    return jockey, trainer


def _letzte(d: kalman.Laeufe, laeufe: np.ndarray, k: int) -> np.ndarray:
    """Je Zeile die letzten k der genannten Läufe desselben Pferdes vor dem Renntag, als Stelle in laeufe (Spalte 0 = letzter);
    −1 = keiner."""
    weite = int(d.tag.max(initial=0)) + 1
    schluessel = d.pferd.astype(np.int64) * weite + d.tag
    reihe = np.argsort(schluessel[laeufe], kind="stable")
    sortiert = schluessel[laeufe][reihe]
    bis = np.searchsorted(sortiert, schluessel)
    ab = np.searchsorted(sortiert, d.pferd.astype(np.int64) * weite)
    aus = np.full((len(schluessel), k), -1)
    for j in range(k):
        hat = bis - 1 - j >= ab
        aus[hat, j] = reihe[(bis - 1 - j)[hat]]
    return aus


def rechnen(h: pd.DataFrame, ziel_maske: pd.Series, heute: pd.Series, einstellungen: dict) -> pd.DataFrame:
    """Merkmale der Gruppe „Jockey und Trainer“ (historie_merkmale.Gruppe.rechnen)."""
    q = _vorbereiten(h, heute, {k: v for k, v in einstellungen.items() if k not in _EIGENE})
    d = q.d
    # Auch Läufe ohne Längen zählen für den vorigen Jockey, aber nur mit bekanntem Jockey: Externe Läufe nennen keinen
    frueher = np.flatnonzero(~q.heute & (q.jockey >= 0))
    voriger = _letzte(d, frueher, 1)[:, 0]
    form = _letzte(d, d.lauf, 3)
    ziel = ziel_maske.reindex(d.index).to_numpy(dtype=bool)
    aus = pd.DataFrame(np.nan, index=d.index, columns=["gem_jockey", "gem_jockey_w", "gem_trainer", "gem_wechsel", "gem_form"])
    for beginn in np.unique(q.monat[ziel]):
        z = np.flatnonzero(ziel & (q.monat == beginn))
        g = _gleichung(q, beginn)
        jockey, trainer = _beitraege(g, **{k: einstellungen[k] for k in _EIGENE})
        heutiger = jockey[q.jockey[z]]
        wechsel, mittel = np.full(len(z), np.nan), np.full(len(z), np.nan)
        hat = voriger[z] >= 0
        wechsel[hat] = heutiger[hat] - jockey[q.jockey[frueher[voriger[z][hat]]]]
        f = form[z]
        anzahl = (f >= 0).sum(axis=1)
        if len(d.lauf):
            ohne_jockey = np.where(f >= 0, q.rest[f] - jockey[q.jockey[d.lauf[f]]], 0.0)
            mittel[anzahl > 0] = ohne_jockey.sum(axis=1)[anzahl > 0] / anzahl[anzahl > 0]
        aus.iloc[z] = np.column_stack([heutiger, g.gewicht_jockey[q.jockey[z]], trainer[q.trainer[z]], wechsel, mittel])
    return aus.loc[ziel_maske[ziel_maske].index]


def schaetzen(h: pd.DataFrame, ziel_maske: pd.Series) -> dict:
    """Erst die Einstellungen des Ratings (kalman.schaetzen), dann die Schrumpfung: Beiträge zum Monatsbeginn, Vorhersage der
    Reste dieses Monats; es gewinnt der kleinste quadratische Fehler innerhalb der Rennen des Lern-Abschnitts (ziel_maske)."""
    rating = kalman.schaetzen(h, ziel_maske)
    q = _vorbereiten(h, pd.Series(False, index=h.index), rating)
    d = q.d
    lern = ziel_maske.reindex(d.index).to_numpy(dtype=bool)[d.lauf]
    monat = q.monat[d.lauf]
    wahl = [(j, t) for j in SCHRUMPFUNG for t in SCHRUMPFUNG]
    fehler = np.zeros(len(wahl))
    for beginn in np.unique(monat[lern]):
        g, z = _gleichung(q, beginn), lern & (monat == beginn)
        for n, (j, t) in enumerate(wahl):
            jockey, trainer = _beitraege(g, j, t)
            vorhersage = np.where(z, jockey[q.jockey[d.lauf]] + trainer[q.trainer[d.lauf]], 0.0)
            fehler[n] += ((q.rest_mitte - _im_rennen(d, vorhersage))[z] ** 2).sum()
    return {**rating, **dict(zip(_EIGENE, wahl[int(np.argmin(fehler))]))}

"""Merkmalsgruppen aus der Historie, die nach dem Merkmal-Zwischenspeicher ergänzt werden (#381).

Eine Gruppe entsteht Tag für Tag aus früheren Läufen (Rating, Jockey-Können …), steht aber nicht in power_modell.merkmale:
Der Zwischenspeicher bleibt so gültig, und ohne die Gruppe rechnet niemand etwas. Training, Vergleichslauf und Karte rufen
dieselbe Funktion auf (ergaenzen). Einstellungen, die eine Gruppe aus Daten schätzt, sieht nur der Lern-Abschnitt; sie
stehen mit dem Modell in der Meta-Datei („historie“), und die Karte rechnet nur, was dort steht.

Neue Gruppe: Gruppe in GRUPPEN eintragen, dann in neuerungen.NEUERUNGEN mit Neuerung(historie=("name",)) anmelden. Eine
übernommene Gruppe kommt in VORGABE; vorgriff_messen kennt solche Gruppen noch nicht und bricht dann ab. Jede Gruppe braucht
einen Test „Karte = Training“ (Muster: tests/test_historie_merkmale.py), denn nur er zeigt einen Vorgriff. Für einen lesbaren Namen in der Karte: Präfix in power_modell.GRUPPEN."""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import pandas as pd

import kalman


@dataclass(frozen=True)
class Gruppe:
    """rechnen(h, ziel_maske, heute, einstellungen) -> Merkmale der Zeilen aus ziel_maske, Index wie h.
        h: Historie in beliebiger Reihenfolge, auf der Karte mit den heutigen Zeilen (heute = True, ohne Ergebnis); nicht
        verändern. In ein Merkmal dürfen nur Läufe vor dem Renntag eingehen, nie der eigene Tag.
    schaetzen(h, ziel_maske) -> Einstellungen (JSON-tauglich). h endet vor der Validierung, ziel_maske: Lern-Abschnitt.
    relativ: Merkmale der Gruppe, die zusätzlich relativ zum Feld eingehen (…_rk Rang, …_dz Abstand zum Mittel)."""
    rechnen: Callable[[pd.DataFrame, pd.Series, pd.Series, dict], pd.DataFrame]
    schaetzen: Callable[[pd.DataFrame, pd.Series], dict] | None = None
    relativ: tuple[str, ...] = ()


GRUPPEN: dict[str, Gruppe] = {
    "Kalman": Gruppe(kalman.rechnen, kalman.schaetzen, relativ=("kal_mu", "kal_netto"))}     # #382, abgeschaltet
VORGABE: tuple[str, ...] = ()          # übernommene Gruppen: lernt power_modell.trainieren ohne weitere Angabe mit


def pruefen(namen: Iterable[str]) -> None:
    unbekannt = [n for n in namen if n not in GRUPPEN]
    if unbekannt:
        raise ValueError(f"Unbekannte Merkmalsgruppe aus der Historie: {', '.join(unbekannt)}. "
                         f"Bekannt: {', '.join(GRUPPEN) or 'keine'}")


def festlegen(namen: Iterable[str], hist: pd.DataFrame, lern: pd.Index) -> dict[str, dict]:
    """Angaben für die Meta-Datei: je Gruppe die auf dem Lern-Abschnitt (Zeilen `lern`) geschätzten Einstellungen und die
    feld-relativen Merkmale. So, wie sie aus der Meta-Datei zurückkommen: Training und Karte rechnen mit denselben Werten."""
    namen = list(dict.fromkeys(namen))
    pruefen(namen)
    aus, h, maske = {}, None, None
    for n in namen:
        g, einst = GRUPPEN[n], {}
        if g.schaetzen is not None:
            if h is None:
                tage = pd.to_datetime(hist["date"])
                h = hist[tage <= tage.loc[lern].max()]
                maske = pd.Series(h.index.isin(lern), index=h.index)
            einst = g.schaetzen(h, maske)
        aus[n] = {"einstellungen": einst, "relativ": list(g.relativ)}
    return json.loads(json.dumps(aus))


def ergaenzen(X: pd.DataFrame, h: pd.DataFrame, angaben: dict[str, dict] | None,
              heute: pd.Series | None = None) -> pd.DataFrame:
    """X um die Merkmale der Gruppen aus angaben (festlegen bzw. Meta-Datei) ergänzen. h: Historie, zu der X gehört."""
    if not angaben:
        return X
    pruefen(angaben)
    maske = pd.Series(h.index.isin(X.index), index=h.index)
    heute = pd.Series(False, index=h.index) if heute is None else heute
    for n, a in angaben.items():
        neu = GRUPPEN[n].rechnen(h, maske, heute, a["einstellungen"])
        doppelt = [c for c in neu if c in X]
        fehlt = [c for c in a["relativ"] if c not in neu]
        if doppelt:
            raise ValueError(f"Merkmalsgruppe „{n}“: Spalten schon vorhanden: {', '.join(doppelt)}")
        if fehlt:
            raise ValueError(f"Merkmalsgruppe „{n}“: relativ genannt, aber nicht gerechnet: {', '.join(fehlt)}")
        if not X.index.isin(neu.index).all():
            raise ValueError(f"Merkmalsgruppe „{n}“: Zeilen fehlen")
        X = pd.concat([X, neu.reindex(X.index)], axis=1)
    return X


def relativ(angaben: dict[str, dict] | None) -> list[str]:
    """Merkmale der Gruppen, die zusätzlich relativ zum Feld eingehen."""
    return [c for a in (angaben or {}).values() for c in a["relativ"]]

"""Vergleichsdaten für den Vorhersage-Test (test_vorhersage_gleich.py): Ablage, Kartenlauf und Vergleich.

Der Kartenlauf ist der des Live-Betriebs: racecard.run liest die Rohtabellen, rechnet Historie (TR, ARR, RTR) und
Merkmale, lädt das Modell und sagt voraus. Nachgebildet sind nur die Antworten aus dem Netz. Wie die Daten entstanden
sind, steht in testsatz_vorhersage/HINWEIS.md."""
import builtins
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import pmu
import power_modell as pm
import racecard as rc

ORDNER = Path(__file__).with_name("testsatz_vorhersage")
ERWARTET = ORDNER / "erwartet.json"
TAG = "2025-10-05"                 # Kartentag, einen Tag nach dem letzten Rennen der Historie
TOLERANZ = 1e-9


class _Abgegriffen(BaseException):
    """Beendet den Kartenlauf nach der Vorhersage: Der Rest der Karte ändert sie nicht mehr und dauert am längsten.
    BaseException, weil racecard jede Exception der Vorhersage abfängt."""


def base_anlegen(base: Path, quelle: Path = ORDNER) -> Path:
    """BASE wie in Drive aus den Vergleichsdaten: parquet/<Tabelle>/, standardzeiten/, modelle/."""
    for f in (quelle / "rohtabellen").glob("*.parquet"):
        (base / "parquet" / f.stem).mkdir(parents=True)
        shutil.copy(f, base / "parquet" / f.stem / "alle.parquet")
    for name in ("standardzeiten", "modelle"):
        if (quelle / name).exists():
            shutil.copytree(quelle / name, base / name)
    return base


def karte_rechnen(base: Path, monkeypatch, quelle: Path = ORDNER) -> dict:
    """Karte für TAG bauen und die Vorhersagen abgreifen: {"race_id|Startnummer": {vorhersage, power, power_genau,
    siegchance, value_faktor, treiber}}, ungerundet – sonst blieben kleine Änderungen hinter der Rundung verborgen, und
    ein Unterschied in der letzten Stelle könnte an einer Rundungsgrenze wie eine Änderung aussehen."""
    heute = {n: pd.read_parquet(quelle / "heute" / f"{n}.parquet") for n in ("races", "runners", "extern")}

    def kein_netz(self, method, url, *a, **k):
        raise AssertionError(f"Der Vorhersage-Test darf nicht ins Netz: {url}")
    monkeypatch.setattr(requests.Session, "request", kein_netz)
    monkeypatch.setattr(rc, "programm", lambda tag, **k: (heute["races"].copy(), heute["runners"].copy()))
    monkeypatch.setattr(rc, "BODEN_FRANCE_GALOP", False)
    monkeypatch.setattr(rc, "boden_manuell_laden", lambda *a, **k: {})
    monkeypatch.setattr(pmu, "prognosen", lambda *a, **k: {})
    monkeypatch.setattr(pmu, "externe_laeufe", lambda *a, **k: heute["extern"].to_dict("records"))

    echt, mischen = pm.vorhersage, pm.power_mix_staerke
    aus: dict = {}

    def mitlesen(hist, heute_zeilen, modell, **k):
        staerken = []

        def staerke_merken(*a, **kw):
            staerken.append(np.asarray(mischen(*a, **kw), dtype=float))
            return staerken[-1]
        # nur Runden auf Nachkommastellen abschalten; Power bleibt ganzzahlig wie auf der Karte
        monkeypatch.setattr(pm, "round", lambda x, n=None: builtins.round(x) if n is None else x, raising=False)
        monkeypatch.setattr(pm, "power_mix_staerke", staerke_merken)
        try:
            aus["v"] = echt(hist, heute_zeilen, modell, **k)
        except Exception as e:                            # racecard finge den Fehler ab und baute die Karte ohne Modell
            aus["fehler"] = e
            raise _Abgegriffen from e
        s = pd.Series(staerken[-1])
        rid = heute_zeilen["race_id"].astype(str).to_numpy()
        g = s.groupby(rid)
        genau = 100 + 10 * (s - g.transform("mean")) / g.transform("std", ddof=0)
        aus["genau"] = {(r, int(n)): float(p) for r, n, p in zip(rid, heute_zeilen["saddle_no"], genau)}
        raise _Abgegriffen
    monkeypatch.setattr(pm, "vorhersage", mitlesen)
    try:
        rc.run(base, TAG, base / "karte.html", festkurse=False, claude=False)
    except _Abgegriffen:
        pass
    if "fehler" in aus:
        raise aus["fehler"]
    assert aus.get("v"), "Die Karte hat keine Vorhersage gerechnet (Modell nicht geladen?)"
    return {f"{r}|{n}": {"vorhersage": z["pred"], "power": z["p"], "power_genau": aus["genau"][(r, n)],
                         "siegchance": z["sieg"], "value_faktor": z["wert"],
                         "treiber": [[name, float(wert)] for name, wert in z["treiber"]]}
            for (r, n), z in aus["v"].items()}


def _gleich(a, b) -> bool:
    fehlt = [x is None or x != x for x in (a, b)]         # x != x: NaN
    return all(fehlt) if any(fehlt) else abs(a - b) <= TOLERANZ


def abweichungen(soll: dict, ist: dict) -> list[str]:
    """Unterschiede über TOLERANZ, je einer als lesbare Zeile; fehlende Werte müssen an denselben Stellen fehlen."""
    out = [f"{k}: nur {'erwartet' if k in soll else 'berechnet'}" for k in sorted(soll.keys() ^ ist.keys())]
    for k in sorted(soll.keys() & ist.keys()):
        a, b = soll[k], ist[k]
        out += [f"{k} {feld}: erwartet {a[feld]}, berechnet {b[feld]}"
                for feld in ("vorhersage", "power", "power_genau", "siegchance", "value_faktor")
                if not _gleich(a[feld], b[feld])]
        ta, tb = a["treiber"], b["treiber"]
        if [n for n, _ in ta] != [n for n, _ in tb] or not all(_gleich(x, y) for (_, x), (_, y) in zip(ta, tb)):
            out.append(f"{k} treiber: erwartet {ta}, berechnet {tb}")
    return out


def erwartet() -> dict:
    return json.loads(ERWARTET.read_text(encoding="utf-8"))

"""Vergleichslauf (#368): genau eine Neuerung gegen das Bezugsmodell prüfen, Urteil nach ADR 0005.

    import power_modell as pm
    pm.neuerungen_testen(BASE, neuerung="keine", bis="2026-12-20", issue=368, token=userdata.get("GH_Token"))

Ablauf
1. Historie aus den Rohtabellen bis einschließlich `bis`, Merkmale aus dem Zwischenspeicher für Testläufe (wie
   vorgriff_messen; der Live-Betrieb wird weder gelesen noch geschrieben).
2. Bezugsmodell und Bezugsmodell mit der Neuerung lernen – gleiche Daten, Einstellung und Seeds.
3. Log-Loss der Siegchance gepaart je Testrennen vergleichen, Ergebnis als Datei und Kommentar festhalten.

Probelauf („zählt nicht“): weniger als 5 Seeds oder andere Einstellungen als das Bezugsmodell (weniger Bäume, gekürzte
Daten …). Er zeigt nur Werte der Validierung, damit der Test nicht verbraucht wird.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

import modelltests
import power_modell as pm
import vorgriff

Z_UEBERNEHMEN = -2.3        # ADR 0005: bis hier übernehmen …
Z_UNKLAR = -1.6             # … bis hier unklar, darüber verwerfen
PROBELAUF = "Probelauf, zählt nicht"
# Feste Rechenweise für beide Läufe: Sonst wählt LightGBM sie nach einer Zeitmessung, und zwei gleiche Läufe weichen in den
# letzten Stellen voneinander ab
RECHENWEISE = {"deterministic": True, "force_col_wise": True}


@dataclass(frozen=True)
class Neuerung:
    """Eine Merkmalsgruppe oder eine Trainingseinstellung; beides zusammen, wenn eine Einstellung die Gruppe erst einschaltet.

    merkmale: Präfixe der Gruppe; das Bezugsmodell lernt ohne sie.
    training: Argumente für power_modell.trainieren, die nur der Lauf mit der Neuerung bekommt."""
    merkmale: tuple[str, ...] = ()
    training: dict = field(default_factory=dict)


# Hier melden Tickets ihre Neuerung an. „keine“: das Bezugsmodell gegen sich selbst. Angemeldete Merkmalsgruppen fehlen im
# Bezugsmodell, auch wenn eine andere Neuerung geprüft wird. Eine übernommene wird hier ausgetragen und gehört dann dazu
NEUERUNGEN = {"keine": Neuerung(),
              "Gegner": Neuerung(merkmale=("geg_",), training={"gegner": True})}     # #370
# Teilmodelle der Power-Mischung, einzeln berichtet: Spalte der Siegchance -> Schlüssel im Vergleich
TEILMODELLE = {"p_power": "regression", "p_sieg": "sieg"}


def urteil(z: float) -> str:
    """Urteil nach ADR 0005 (z < 0: Neuerung besser)."""
    return "übernehmen" if z <= Z_UEBERNEHMEN else "unklar" if z <= Z_UNKLAR else "verwerfen"


def _probelauf_gruende(einst: dict) -> list[str]:
    soll = vorgriff.BEZUG
    g = [f"{einst['seeds']} statt {soll['seeds']} Seeds"] if einst["seeds"] < soll["seeds"] else []
    return g + [f"{k} = {v}" for k, v in einst.items() if k != "seeds" and (k not in soll or v != soll[k])]


def _lernen(hist: pd.DataFrame, X: pd.DataFrame, einst: dict, ohne: tuple[str, ...] = ()) -> dict:
    """Modell nur auf dem Lern-Abschnitt lernen: Siegchancen auf Validierung und Test, Abschnitte, Mischung, Spalten."""
    m: dict = {}
    einst = {**einst, "params": {**RECHENWEISE, **(einst.get("params") or {})}}
    b = pm.trainieren(hist=hist, X=X, art="regression", catboost=False, speichern=False, behalten=m, ohne=list(ohne),
                      log=lambda *a, **k: None, **einst)
    return {"abschnitte": b["aufteilung"], **{k: m[k] for k in ("siegchance", "mix", "spalten")}}


def _gepaart(neu: pd.DataFrame, bezug: pd.DataFrame, spalte: str) -> dict:
    """Log-Loss der Siegchance in `spalte` gepaart je Rennen (< 0: Neuerung besser)."""
    ll = {n: pd.Series(pm._ll_je_rennen(d[spalte], d["race_id"], d["won"])) for n, d in (("neu", neu), ("bezug", bezug))}
    if set(ll["neu"].index) != set(ll["bezug"].index):
        raise RuntimeError("Beide Läufe bewerten verschiedene Rennen – der Vergleich wäre falsch.")
    if ll["neu"].empty:
        raise ValueError("Keine Rennen mit genau einem Sieger im Abschnitt")
    diff, se, z = modelltests.gepaart(ll["neu"] - ll["bezug"])
    return {"rennen": len(ll["neu"]), "logloss_neu": float(ll["neu"].mean()), "logloss_bezug": float(ll["bezug"].mean()),
            "differenz": diff, "se": se, "z": z}


def vergleichen(neu: pd.DataFrame, bezug: pd.DataFrame) -> dict:
    """Vergleich der Power-Mischung, dazu – nur berichtet – je Teilmodell („teile“) und der Zusatznutzen neben der Endquote.
    neu, bezug: je Starter race_id, won, odds, p und die Spalten aus TEILMODELLE (soweit gelernt), dieselben Rennen."""
    aus = _gepaart(neu, bezug, "p")
    aus["teile"] = {k: _gepaart(neu, bezug, c) for c, k in TEILMODELLE.items() if c in neu and c in bezug}
    for n, d in (("neu", neu), ("bezug", bezug)):
        # a = 1 und ln p: Die Siegchance geht unverändert ein, der Koeffizient ist ihr Exponent neben der Marktchance
        mt = pm.markt_test(np.log(d["p"].clip(lower=1e-12)), d["race_id"], d["won"], d["odds"], a=1.0, umrechnung="roh")
        aus[f"zusatz_{n}"] = {"exponent": mt.get("power_koef"), "z": mt.get("power_z")}
    return aus


def kommentar(name: str, v: dict, u: str | None, *, probelauf: list[str], bis: str, abschnitte: dict, einstellungen: dict,
              neuerung: Neuerung, mix: dict[str, dict | None], laufzeit: float, vorbereitung: float) -> str:
    zahl, dauer = modelltests.zahl, modelltests.dauer
    zeile = lambda titel, n, rest: (f"| {titel} | {zahl(v[f'logloss_{n}'], 4)} | {rest} | {zahl(v[f'zusatz_{n}']['exponent'], 2)} "
                                    f"(z {zahl(v[f'zusatz_{n}']['z'], 1)}) |")
    regel = f"z ≤ {zahl(Z_UEBERNEHMEN, 1)} übernehmen, bis {zahl(Z_UNKLAR, 1)} unklar, sonst verwerfen"
    if probelauf:
        kopf = [f"**{PROBELAUF}** ({', '.join(probelauf)}). Alle Werte stammen von der Validierung."]
    elif u is None:
        kopf = ["Bezugsmodell gegen sich selbst, deshalb kein Urteil."]
    else:
        kopf = [{"übernehmen": "Die Neuerung wird Vorgabe und gehört zum nächsten Bezugsmodell.",
                 "unklar": "Die Neuerung bleibt abgeschaltet. Einmal wiederholen, sobald drei Monate neue Renntage da sind.",
                 "verwerfen": "Der Code der Neuerung wird entfernt."}[u] + f" Urteil nach ADR 0005: {regel}."]
    mischung = lambda m: f"Exponenten {zahl(m['power'], 3)} und {zahl(m['sieg'], 3)}" if m else "nicht übernommen, nur Regression"
    ziele = ", ".join(dict.fromkeys(f"„{z}“" for z, _ in einstellungen["sieg_varianten"]))
    teil_name = {"regression": "Regression", "sieg": f"Sieg-Modell {ziele}"}
    was = [*([f"Merkmale {', '.join(f'`{p}…`' for p in neuerung.merkmale)}"] if neuerung.merkmale else []),
           *(f"{k} = {w}" for k, w in neuerung.training.items())]
    return "\n".join([
        f"## Neuerung „{name}“: {PROBELAUF if probelauf else u or 'kein Urteil'}", "", *kopf, "",
        "| Modell | Log-Loss | Differenz | Standardfehler | z | Rennen | Zusatznutzen neben der Endquote |",
        "|---|---|---|---|---|---|---|",
        zeile("Bezugsmodell", "bezug", f"– | – | – | {v['rennen']}"),
        zeile("mit Neuerung", "neu", f"{zahl(v['differenz'], 5)} | {zahl(v['se'], 5)} | {zahl(v['z'], 2)} | {v['rennen']}"), "",
        f"Log-Loss der Siegchance {'auf der Validierung' if probelauf else 'im Test'}, Differenz gepaart je Rennen; < 0 heißt, "
        "die Neuerung ist besser. Zusatznutzen: Exponent der Siegchance neben der Marktchance und sein z; entscheidet nicht.", "",
        *(["Wirkung je Teilmodell der Power-Mischung (entscheidet nicht):", "",
           "| Teilmodell | Log-Loss Bezugsmodell | Log-Loss mit Neuerung | Differenz | Standardfehler | z |",
           "|---|---|---|---|---|---|",
           *(f"| {teil_name[k]} | {zahl(t['logloss_bezug'], 4)} | {zahl(t['logloss_neu'], 4)} | {zahl(t['differenz'], 5)} | "
             f"{zahl(t['se'], 5)} | {zahl(t['z'], 2)} |" for k, t in v["teile"].items()), ""] if v["teile"] else []),
        f"- Neuerung: {name}" + (f" ({'; '.join(was)})" if was else ""),
        f"- Enddatum (`bis`): {bis}",
        *(f"- {k.capitalize()}: {abschnitte[k]}" for k in ("lernen", "validieren", "testen")),
        "- Bezugsmodell: Regression und Sieg-Modell als Power-Mischung, ohne CatBoost; "
        + ", ".join(f"{k} = {w}" for k, w in {**einstellungen, "Rechenweise": ", ".join(RECHENWEISE)}.items()),
        f"- Power-Mischung: Bezugsmodell {mischung(mix['bezug'])}; mit Neuerung {mischung(mix['neu'])}",
        f"- Code-Stand: {modelltests.code_stand()}",
        f"- Datum: {pd.Timestamp.now():%d.%m.%Y %H:%M} · Laufzeit: {dauer(laufzeit)}, davon Daten und Merkmale {dauer(vorbereitung)}"])


def testen(base: Path, *, neuerung: str, bis: str, issue: int | None = None, token: str | None = None,
           seeds: int = pm.ENSEMBLE_SEEDS, einstellungen: dict | None = None, log=print) -> dict:
    """Neuerung gegen das Bezugsmodell prüfen und das Ergebnis festhalten (Datei in Drive, Kommentar im Issue).

    neuerung: Name aus NEUERUNGEN.
    bis: letzter Renntag, der irgendwo einfließt (JJJJ-MM-TT).
    seeds: Läufe je Modell; weniger als 5 = Probelauf.
    einstellungen: abweichende Argumente für power_modell.trainieren, z. B. {"runden": 200} oder {"ab": "2025-06-01"}; macht
        den Aufruf zum Probelauf und gilt für beide Modelle.
    Rückgabe: neuerung, probelauf, urteil (None bei „keine“ und im Probelauf), abschnitt („test“, im Probelauf
    „validierung“), vergleich (Log-Loss, Differenz, se, z, teile …, nur aus diesem Abschnitt), kommentar, gepostet."""
    t0 = time.time()
    if neuerung not in NEUERUNGEN:
        raise ValueError(f"Unbekannte Neuerung „{neuerung}“. Bekannt: {', '.join(NEUERUNGEN)}")
    n = NEUERUNGEN[neuerung]
    einst = {**vorgriff.BEZUG, **(einstellungen or {}), "seeds": int(seeds)}
    if einst["seeds"] < 1:
        raise ValueError("seeds: mindestens 1")
    base, ende = Path(base), pd.to_datetime(bis, format="%Y-%m-%d")     # streng: 03.05.2026 würde sonst zum 5. März
    andere = tuple(p for name, a in NEUERUNGEN.items() if name != neuerung for p in a.merkmale)
    probelauf = _probelauf_gruende(einst)
    if probelauf:
        log(f"{PROBELAUF} ({', '.join(probelauf)}) – gezeigt werden nur Werte der Validierung.")
    if issue is None or not (token or "").strip():
        log("Achtung: ohne issue und token wird das Ergebnis nur abgelegt und gedruckt, nicht gepostet.")
    log(f"Historie bis {bis} laden, Standardzeiten neu rechnen …")
    roh = vorgriff.rohdaten(base, ende)
    hist = vorgriff.historie(roh)
    if hist.empty:
        raise ValueError(f"Keine Rennen bis {bis} gefunden")
    X = vorgriff.merkmale_laden(base, hist, bis, vorgriff.daten_kennung(roh), log)
    del roh
    vorbereitung = time.time() - t0
    log(f"Bezugsmodell lernen … (Daten und Merkmale: {modelltests.dauer(vorbereitung)})")
    bezug = _lernen(hist, X, einst, andere + n.merkmale)
    log(f"Bezugsmodell mit Neuerung „{neuerung}“ lernen …")
    neu = _lernen(hist, X, {**einst, **n.training}, andere)
    if n.merkmale and neu["spalten"] == bezug["spalten"]:
        raise RuntimeError(f"Keine Merkmale mit {', '.join(n.merkmale)} gefunden – beide Modelle sind gleich.")

    teil = "valid" if probelauf else "test"
    v = vergleichen(neu["siegchance"][teil], bezug["siegchance"][teil])
    u = None if probelauf or neuerung == "keine" else urteil(v["z"])
    text = kommentar(neuerung, v, u, probelauf=probelauf, bis=bis, abschnitte=bezug["abschnitte"], einstellungen=einst,
                     neuerung=n, mix={"neu": neu["mix"], "bezug": bezug["mix"]}, laufzeit=time.time() - t0,
                     vorbereitung=vorbereitung)
    log(f"{PROBELAUF + ', Validierung' if probelauf else 'Test'}: Log-Loss {v['logloss_neu']:.4f} mit Neuerung, "
        f"{v['logloss_bezug']:.4f} ohne; Differenz {v['differenz']:.5f}, z {v['z']:.2f} ({v['rennen']} Rennen)")
    log(f"Urteil: {u or 'keins'}")
    gepostet = modelltests.festhalten(base, f"{'probelauf_' if probelauf else ''}neuerung_{neuerung.replace('/', '-')}_{bis}", text,
                                      issue=issue, token=token, log=log)
    return {"neuerung": neuerung, "probelauf": bool(probelauf), "urteil": u, "abschnitt": "validierung" if probelauf else "test",
            "vergleich": v, "kommentar": text, "gepostet": gepostet}

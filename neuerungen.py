"""Vergleichslauf (#368): genau eine Neuerung gegen das Bezugsmodell prüfen, Urteil nach ADR 0005.

    import power_modell as pm
    pm.neuerungen_testen(BASE, neuerung="keine", bis="2026-12-20", issue=368, token=userdata.get("GH_Token"))

Ablauf
1. Historie aus den Rohtabellen bis einschließlich `bis`, Merkmale aus dem Zwischenspeicher für Testläufe (wie
   vorgriff_messen; der Live-Betrieb wird weder gelesen noch geschrieben).
2. Bezugsmodell und Bezugsmodell mit der Neuerung lernen – gleiche Daten, Einstellung und Seeds.
3. Hürde: Log-Loss der Siegchance gepaart je Rennen der Validierung vergleichen, als Datei und Kommentar festhalten. Ist die
   Neuerung dort nicht besser (Differenz < 0), lautet das Urteil „verwerfen“ und der Testlauf entfällt.
4. Testlauf: derselbe Vergleich auf den Testrennen, Urteil, wieder festhalten. Vorher erscheinen nirgends Testwerte.

„keine“ und Probeläufe haben keine Hürde. Probelauf („zählt nicht“): weniger als 5 Seeds oder andere Einstellungen als
das Bezugsmodell (weniger Bäume, gekürzte Daten …). Er zeigt nur Werte der Validierung, damit der Test nicht verbraucht
wird.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

import historie_merkmale
import modelltests
import power_modell as pm
import vorgriff

Z_UEBERNEHMEN = -2.7        # ADR 0005: bis hier übernehmen …
Z_UNKLAR = -1.6             # … bis hier unklar, darüber verwerfen
PROBELAUF = "Probelauf, zählt nicht"
# Feste Rechenweise für beide Läufe: Sonst wählt LightGBM sie nach einer Zeitmessung, und zwei gleiche Läufe weichen in den
# letzten Stellen voneinander ab
RECHENWEISE = {"deterministic": True, "force_col_wise": True}


@dataclass(frozen=True)
class Neuerung:
    """Eine Merkmalsgruppe oder eine Trainingseinstellung.

    merkmale: Präfixe der Gruppe; das Bezugsmodell lernt ohne sie.
    training: Argumente für power_modell.trainieren, die nur der Lauf mit der Neuerung bekommt.
    historie: Gruppen aus historie_merkmale.GRUPPEN, die nur der Lauf mit der Neuerung rechnet."""
    merkmale: tuple[str, ...] = ()
    training: dict = field(default_factory=dict)
    historie: tuple[str, ...] = ()


# Hier melden Tickets ihre Neuerung an. „keine“: das Bezugsmodell gegen sich selbst. Angemeldete Merkmalsgruppen fehlen im
# Bezugsmodell, auch wenn eine andere Neuerung geprüft wird. Eine übernommene wird hier ausgetragen und gehört dann dazu
NEUERUNGEN = {"keine": Neuerung(),
              "Jockey und Trainer": Neuerung(historie=("Jockey und Trainer",))}      # #383
# Teilmodelle der Power-Mischung, einzeln berichtet: Spalte der Siegchance -> Schlüssel im Vergleich
TEILMODELLE = {"p_power": "regression", "p_sieg": "sieg"}
# Wirkung nach Zahl der früheren Läufe des Starters, nur berichtet (#382): Name -> von, bis
LAUFZAHLEN = {"ohne Lauf": (0, 0), "1–3": (1, 3), "4–10": (4, 10), "über 10": (11, np.inf)}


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
    return {"abschnitte": b["aufteilung"], "historie": b["historie"], **{k: m[k] for k in ("siegchance", "mix", "spalten")}}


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


def _nach_laeufen(neu: pd.DataFrame, bezug: pd.DataFrame) -> dict:
    """Wirkung nach Zahl der früheren Läufe (Spalte laeufe): Log-Loss je Starter für „gewinnt oder gewinnt nicht“, denn der
    Log-Loss je Rennen lässt sich nicht auf Starter aufteilen. Standardfehler über die Rennen, weil Starter desselben Rennens
    zusammenhängen. Nur Rennen, die auch der Vergleich bewertet."""
    if not neu[["race_id", "laeufe"]].equals(bezug[["race_id", "laeufe"]]):
        raise RuntimeError("Beide Läufe bewerten verschiedene Starter – der Vergleich wäre falsch.")
    gewertet = bezug["race_id"].isin(set(pm._ll_je_rennen(bezug["p"], bezug["race_id"], bezug["won"]))).to_numpy()
    sieg = (bezug["won"] == 1).to_numpy()
    ll_neu, ll_bezug = (-np.log(np.where(sieg, d["p"], 1 - d["p"]).clip(1e-12)) for d in (neu, bezug))
    aus = {}
    for name, (von, bis) in LAUFZAHLEN.items():
        m = gewertet & bezug["laeufe"].between(von, bis).to_numpy()
        if not m.any():
            continue
        je = pd.Series((ll_neu - ll_bezug)[m]).groupby(bezug["race_id"].to_numpy()[m]).agg(["sum", "size"])
        n, r = int(m.sum()), len(je)
        diff = float(je["sum"].sum() / n)
        se = float(np.sqrt(((je["sum"] - diff * je["size"]) ** 2).sum() * r / (r - 1)) / n) if r > 1 else None
        aus[name] = {"starter": n, "logloss_neu": float(ll_neu[m].mean()), "logloss_bezug": float(ll_bezug[m].mean()),
                     "differenz": diff, "se": se, "z": diff / se if se else None}
    return aus


def vergleichen(neu: pd.DataFrame, bezug: pd.DataFrame) -> dict:
    """Vergleich der Power-Mischung, dazu – nur berichtet – je Teilmodell („teile“), nach Zahl der früheren
    Läufe („laeufe“) und der Zusatznutzen neben der Endquote.
    neu, bezug: je Starter race_id, won, odds, p, dazu soweit vorhanden laeufe und die Spalten aus TEILMODELLE; dieselben Rennen."""
    aus = _gepaart(neu, bezug, "p")
    aus["teile"] = {k: _gepaart(neu, bezug, c) for c, k in TEILMODELLE.items() if c in neu and c in bezug}
    aus["laeufe"] = _nach_laeufen(neu, bezug) if "laeufe" in neu and "laeufe" in bezug else {}
    for n, d in (("neu", neu), ("bezug", bezug)):
        # a = 1 und ln p: Die Siegchance geht unverändert ein, der Koeffizient ist ihr Exponent neben der Marktchance
        mt = pm.markt_test(np.log(d["p"].clip(lower=1e-12)), d["race_id"], d["won"], d["odds"], a=1.0, umrechnung="roh")
        aus[f"zusatz_{n}"] = {"exponent": mt.get("power_koef"), "z": mt.get("power_z")}
    return aus


def kommentar(name: str, v: dict, u: str | None, *, abschnitt: str, probelauf: list[str], bis: str, abschnitte: dict,
              einstellungen: dict, neuerung: Neuerung, historie: dict, mix: dict[str, dict | None], laufzeit: float,
              vorbereitung: float) -> str:
    """Kommentar zu einem Vergleich v auf abschnitt („validierung“ oder „test“). historie: Angaben zu den Gruppen des Laufs
    mit Neuerung (historie_merkmale.festlegen)."""
    zahl, dauer = modelltests.zahl, modelltests.dauer
    zeile = lambda titel, n, rest: (f"| {titel} | {zahl(v[f'logloss_{n}'], 4)} | {rest} | {zahl(v[f'zusatz_{n}']['exponent'], 2)} "
                                    f"(z {zahl(v[f'zusatz_{n}']['z'], 1)}) |")
    regel = f"z ≤ {zahl(Z_UEBERNEHMEN, 1)} übernehmen, bis {zahl(Z_UNKLAR, 1)} unklar, sonst verwerfen"
    if probelauf:
        kopf = [f"**{PROBELAUF}** ({', '.join(probelauf)}). Alle Werte stammen von der Validierung."]
    elif abschnitt == "validierung" and u is None:
        kopf = ["Hürde genommen: Die Neuerung ist auf der Validierung besser (Differenz < 0). Der Testlauf folgt als eigener "
                "Kommentar."]
    elif abschnitt == "validierung":
        kopf = ["**Der Testlauf ist entfallen:** Die Neuerung ist schon auf der Validierung nicht besser (verlangt ist eine "
                "Differenz < 0, ADR 0005). Alle Werte stammen von der Validierung. Der Code der Neuerung wird entfernt."]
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
           *(f"{k} = {w}" for k, w in neuerung.training.items()),
           *(f"Merkmale aus der Historie „{g}“, auf dem Lern-Abschnitt geschätzt: "
             + (", ".join(f"{k} = {w}" for k, w in historie[g]["einstellungen"].items()) or "nichts") for g in neuerung.historie)]
    titel = PROBELAUF if probelauf else u or ("Validierung" if abschnitt == "validierung" else "kein Urteil")
    return "\n".join([
        f"## Neuerung „{name}“: {titel}", "", *kopf, "",
        "| Modell | Log-Loss | Differenz | Standardfehler | z | Rennen | Zusatznutzen neben der Endquote |",
        "|---|---|---|---|---|---|---|",
        zeile("Bezugsmodell", "bezug", f"– | – | – | {v['rennen']}"),
        zeile("mit Neuerung", "neu", f"{zahl(v['differenz'], 5)} | {zahl(v['se'], 5)} | {zahl(v['z'], 2)} | {v['rennen']}"), "",
        f"Log-Loss der Siegchance {'auf der Validierung' if abschnitt == 'validierung' else 'im Test'}, Differenz gepaart je Rennen; < 0 heißt, "
        "die Neuerung ist besser. Zusatznutzen: Exponent der Siegchance neben der Marktchance und sein z; entscheidet nicht.", "",
        *(["Wirkung je Teilmodell der Power-Mischung (entscheidet nicht):", "",
           "| Teilmodell | Log-Loss Bezugsmodell | Log-Loss mit Neuerung | Differenz | Standardfehler | z |",
           "|---|---|---|---|---|---|",
           *(f"| {teil_name[k]} | {zahl(t['logloss_bezug'], 4)} | {zahl(t['logloss_neu'], 4)} | {zahl(t['differenz'], 5)} | "
             f"{zahl(t['se'], 5)} | {zahl(t['z'], 2)} |" for k, t in v["teile"].items()), ""] if v["teile"] else []),
        *(["Wirkung nach Zahl der früheren Läufe, Log-Loss je Starter für „gewinnt oder nicht“ (entscheidet nicht):", "",
           "| Läufe | Starter | Log-Loss Bezugsmodell | Log-Loss mit Neuerung | Differenz | Standardfehler | z |",
           "|---|---|---|---|---|---|---|",
           *(f"| {k} | {g['starter']} | {zahl(g['logloss_bezug'], 4)} | {zahl(g['logloss_neu'], 4)} | {zahl(g['differenz'], 5)} | "
             f"{zahl(g['se'], 5)} | {zahl(g['z'], 2)} |" for k, g in v["laeufe"].items()), ""] if v["laeufe"] else []),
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
    Rückgabe: neuerung, probelauf, urteil (None bei „keine“ und im Probelauf), abschnitt („test“; „validierung“ im Probelauf
    und wenn der Testlauf entfallen ist), vergleich (Log-Loss, Differenz, se, z, teile …, nur aus diesem Abschnitt), kommentar
    (der letzte), gepostet (True, wenn alle Kommentare im Issue stehen)."""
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
    zusatz = {"historie": [*einst.get("historie", historie_merkmale.VORGABE), *n.historie]} if n.historie else {}
    neu = _lernen(hist, X, {**einst, **n.training, **zusatz}, andere)
    if (n.merkmale or n.historie) and neu["spalten"] == bezug["spalten"]:
        raise RuntimeError(f"Keine Merkmale mit {', '.join(n.merkmale + n.historie)} gefunden – beide Modelle sind gleich.")

    def auswerten(teil: str) -> dict:
        return vergleichen(neu["siegchance"][teil], bezug["siegchance"][teil])

    def abschliessen(v: dict, u: str | None, abschnitt: str) -> dict:
        """Vergleich zeigen und festhalten; Rückgabe von testen."""
        text = kommentar(neuerung, v, u, abschnitt=abschnitt, probelauf=probelauf, bis=bis, abschnitte=bezug["abschnitte"],
                         einstellungen=einst, neuerung=n, historie=neu["historie"], mix={"neu": neu["mix"], "bezug": bezug["mix"]},
                         laufzeit=time.time() - t0, vorbereitung=vorbereitung)
        log(f"{PROBELAUF + ', ' if probelauf else ''}{abschnitt.capitalize()}: Log-Loss {v['logloss_neu']:.4f} mit Neuerung, "
            f"{v['logloss_bezug']:.4f} ohne; Differenz {v['differenz']:.5f}, z {v['z']:.2f} ({v['rennen']} Rennen)")
        art = "probelauf_" if probelauf else "validierung_" if abschnitt == "validierung" else ""
        gepostet = modelltests.festhalten(base, f"{art}neuerung_{neuerung.replace('/', '-')}_{bis}", text, issue=issue,
                                          token=token, log=log)
        return {"neuerung": neuerung, "probelauf": bool(probelauf), "urteil": u, "abschnitt": abschnitt, "vergleich": v,
                "kommentar": text, "gepostet": gepostet}

    if probelauf:
        erg = abschliessen(auswerten("valid"), None, "validierung")
    elif neuerung == "keine":
        erg = abschliessen(auswerten("test"), None, "test")
    else:
        v = auswerten("valid")
        besser = v["differenz"] < 0
        erg = abschliessen(v, None if besser else "verwerfen", "validierung")
        if besser:                                          # erst jetzt, nach dem Festhalten: Testwerte ansehen
            v = auswerten("test")
            vorher = erg["gepostet"]
            erg = abschliessen(v, urteil(v["z"]), "test")
            erg["gepostet"] = erg["gepostet"] and vorher
        else:
            log("Auf der Validierung nicht besser – der Testlauf entfällt.")
    log(f"Urteil: {erg['urteil'] or 'keins'}")
    return erg

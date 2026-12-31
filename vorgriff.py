"""Vorgriff in TR und ARR messen (#369): Wie viel schlechter ist das Power-Modell, wenn beide Ratings nur Daten bis zum
Vortag des Rennens enthalten – so wie auf der Karte?

    import power_modell as pm
    pm.vorgriff_messen(BASE, bis="2026-12-20", issue=369, token=userdata.get("GH_Token"))

Ablauf
1. Historie aus den Rohtabellen bis einschließlich `bis`; Standardzeiten, Going Allowances und Markt-λ werden daraus neu
   gerechnet, die gespeicherten kennen spätere Rennen.
2. Bezugsmodell nur auf dem Lern-Abschnitt lernen (power_modell.trainieren, ohne zu speichern).
3. Je Testtag TR und ARR nur aus Rennen vor diesem Tag rechnen (saubere_ratings). Dasselbe Modell bewertet die vier
   FASSUNGEN der Merkmale, verglichen wird gepaart je Rennen.

Alles liegt unter BASE/auswertung/modelltests. Der Live-Betrieb (BASE/modelle, BASE/standardzeiten) wird nicht angefasst,
gelesen werden nur die Rohtabellen und die gesammelten Siegerzeiten. Nach jedem Testtag steht ein Zwischenstand in Drive;
derselbe Aufruf macht dort weiter.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

import code_kennung
import einlauf
import historie_merkmale
import modelltests
import pmu
import power_modell as pm
import racecard as rc
import regel_backtest as rb
import standardzeiten
import timeform_ratings

SCHWELLE = 0.002            # so viel schlechterer Log-Loss gilt als merklich …
SCHWELLE_Z = 2.0            # … wenn z mindestens so groß ist
JEDER_TAG = 3               # Vorgabe: jeder dritte Renntag des Test-Abschnitts
BEZUG = {"seeds": 5, "sieg_varianten": [("top3", 31)], "runden": pm.LGB_RUNDEN}
FASSUNGEN = {"heutig": (), "nur TR sauber": ("tr",), "nur ARR sauber": ("arr",), "beide sauber": ("tr", "arr")}
SPALTEN = {"tr": ["tr", "tr_gedeckelt"], "arr": ["arr"]}     # was je Rating in der Historie ersetzt wird
# Dateien, die das Ergebnis bestimmen: Ändert sich eine, gilt der Zwischenstand nicht mehr
CODE = ("vorgriff.py", "power_modell.py", "racecard.py", "regel_backtest.py", "rtr_arr.py", "timeform_ratings.py",
        "tempo_delta.py", "speedfig.py", "standardzeiten.py", "einlauf.py", "hypothesen_backtest.py", "pmu.py",
        "prognose_basis.py", "pipeline.py", "kommentare.py", "vollblut.py", "bahn_profil.py", "bahn_orte.py",
        "bahn_layout.csv")
# Wovon die Merkmale im Zwischenspeicher für Testläufe abhängen, samt TR, ARR, Standardzeiten und Going Allowances
MERKMAL_CODE = ("power_modell.merkmale", "power_modell.MERKMAL_VERSION", "vorgriff.historie")
# Der Lauf zu #369 (Code-Stand a293df99bd) hat statt der Merkmal-Kennung die Kennung aller Dateien aus CODE gespeichert.
# Links die gespeicherte, rechts die Merkmal-Kennung desselben Code-Stands
MERKMALE_VOR_368 = {"63e4b5b81e89": "a962d7cfeddc"}
NICHT_IM_MODELL = {"comment", "silks_url"}                  # ändern sich nachträglich, ohne Einfluss auf das Ergebnis


# --------------------------------------------------------------------------
# Daten bis zum Enddatum
# --------------------------------------------------------------------------
def _tag(race_id: pd.Series) -> pd.Series:
    """Renntag je Zeile aus der race_id; je Rennen nur einmal gelesen (tracking_sections hat Millionen Zeilen)."""
    nr, ids = pd.factorize(race_id.astype(str))
    tage = pd.to_datetime(pd.Series(ids).astype(str).str[:8], format="%Y%m%d", errors="coerce").to_numpy()
    return pd.Series(tage[nr] if len(ids) else pd.to_datetime([]), index=race_id.index)


def rohdaten(base: Path, bis: pd.Timestamp) -> dict[str, pd.DataFrame]:
    """Rohtabellen und gesammelte Siegerzeiten („siegerzeiten“), nur Rennen bis einschließlich `bis`."""
    t = {**rb.tabellen(base), "siegerzeiten": standardzeiten.laden(base)}
    for name, d in t.items():
        if len(d) and name == "pmu_laeufe_extern":         # Lauf und Abfrage müssen bis `bis` gewesen sein
            t[name] = d[(_tag(d["quelle_race_id"]) <= bis) & (pd.to_datetime(d["date"], errors="coerce") <= bis)]
        elif len(d):
            t[name] = d[_tag(d["race_id"]) <= bis]
    return {name: d.reset_index(drop=True) for name, d in t.items()}


def _standards(siegerzeiten: pd.DataFrame) -> pd.DataFrame:
    """Standardzeit und Going Allowance je Rennen, nur aus diesen Rennen gerechnet."""
    if siegerzeiten.empty:
        return pd.DataFrame()
    std, ga, _ = standardzeiten.berechnen(siegerzeiten)
    return standardzeiten.je_rennen_aus(siegerzeiten, std, ga)


def historie(roh: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Historie wie im Live-Betrieb (regel_backtest.laden), aber alle Schätzungen nur aus `roh`."""
    h = rb.aufbereiten(roh, _standards(roh["siegerzeiten"]))
    if h.empty:
        return h
    eigen = ~h["extern"].eq(True)
    h.loc[eigen, "exp_place"] = rc.platz_erwartung(h[eigen], einlauf.markt_lambda(h))
    return h


def daten_kennung(roh: dict[str, pd.DataFrame]) -> str:
    """Prüfsumme der Rohdaten, unabhängig von Zeilenfolge und davon, ob eine Spalte als int oder float ankommt."""
    summe = hashlib.sha256()
    for name in sorted(roh):
        d = roh[name]
        zeile = np.zeros(len(d), dtype="uint64")
        for c in sorted(set(d.columns) - NICHT_IM_MODELL):
            s = d[c]
            if not s.notna().any():
                continue
            werte = (s.astype(float) if pd.api.types.is_numeric_dtype(s) else s.astype(str).where(s.notna(), "")).to_numpy()
            spalte = int(hashlib.sha256(c.encode()).hexdigest()[:15], 16) | 1
            zeile += pd.util.hash_array(werte) * np.uint64(spalte)
        # je Zeile noch einmal gestreut: Sonst fielen unter den Zeilen vertauschte Werte nicht auf
        summe.update(f"{name}|{len(d)}|{int(pd.util.hash_array(zeile).sum(dtype='uint64'))}".encode())
    return summe.hexdigest()[:12]


def _code_kennung() -> str:
    hier = Path(__file__).resolve().parent
    return hashlib.sha256(b"".join((hier / f).read_bytes() for f in CODE)).hexdigest()[:12]


# --------------------------------------------------------------------------
# Saubere Ratings und die Fassungen eines Testtags
# --------------------------------------------------------------------------
def saubere_ratings(roh: dict[str, pd.DataFrame], hist: pd.DataFrame, tag: pd.Timestamp) -> pd.DataFrame:
    """TR (samt Deckel-Kennzeichen) und ARR der Läufe vor `tag`, gerechnet nur aus Rennen vor `tag`: Going Allowances,
    Standardzeiten und die Ergänzung fehlender Ratings eingeschlossen. Index wie hist."""
    vor = {name: d[_tag(d["race_id"]) < tag] if len(d) else d for name, d in roh.items()
           if name in ("pmu_races", "pmu_runners", "tracking_sections", "tracking_leader", "siegerzeiten")}
    h = hist[(hist["date"] < tag) & ~hist["extern"].eq(True)]
    tr = timeform_ratings.berechnen(h, vor["tracking_sections"], vor["tracking_leader"], _standards(vor["siegerzeiten"]))
    runners = pmu.add_lengths(rc.gewicht_getragen(vor["pmu_runners"]))      # wie racecard.vorbereiten
    arr = rc.ratings_je_lauf(vor["pmu_races"], runners).drop_duplicates(["race_id", "horse_id"])
    arr = pd.Series(arr["arr"].to_numpy(), index=pd.MultiIndex.from_frame(arr[["race_id", "horse_id"]].astype(str)))
    aus = tr[SPALTEN["tr"]].copy()
    aus["arr"] = arr.reindex(pd.MultiIndex.from_frame(h[["race_id", "horse_id"]].astype(str))).to_numpy(dtype=float)
    return aus


def _anders(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    return (a != b) & ~(a.isna() & b.isna())


def fassungen(roh: dict[str, pd.DataFrame], hist: pd.DataFrame, X: pd.DataFrame, tag: pd.Timestamp) -> dict[str, pd.DataFrame]:
    """Merkmale der Starter in X (alle Starter eines Testtags) je Fassung.

    TR und ARR gehen nur über die eigenen früheren Läufe eines Pferdes in die Merkmale ein. Deshalb genügt es, sie aus der
    Historie der Pferde dieses Tages neu zu rechnen: einmal mit den heutigen, einmal mit den sauberen Ratings. Wo beide
    Rechnungen sich unterscheiden, tritt der saubere Wert an die Stelle des Werts in X. Die Voraussetzung wird geprüft."""
    sauber = saubere_ratings(roh, hist, tag)
    klein = hist[(hist["date"] <= tag) & hist["horse_id"].isin(hist.loc[X.index, "horse_id"])]
    maske = pd.Series(klein.index.isin(X.index), index=klein.index)
    ix = klein.index.intersection(sauber.index)
    still = lambda *a, **k: None

    def rechnen(ratings) -> pd.DataFrame:
        k = klein.copy()
        for r in ratings:
            k.loc[ix, SPALTEN[r]] = sauber.loc[ix, SPALTEN[r]]
        return pm.merkmale(k, maske, duelle=False, abst=False, log=still).reindex(X.index).select_dtypes("number")
    heute = rechnen(())
    aus = {}
    for name, ratings in FASSUNGEN.items():
        neu = X.copy()
        if ratings:
            w = rechnen(ratings)
            m = _anders(heute, w)
            for c in m.columns[m.any()]:
                z = m[c].to_numpy()
                if not np.allclose(X[c].to_numpy(float)[z], heute[c].to_numpy(float)[z], rtol=1e-6, atol=1e-6, equal_nan=True):
                    raise RuntimeError(f"Merkmal {c} am {tag:%d.%m.%Y}: Der Wert im Zwischenspeicher passt nicht zur "
                                       "Rechnung aus den eigenen Läufen der Pferde – die Messung wäre falsch.")
                neu[c] = neu[c].where(~z, w[c])
        aus[name] = neu
    return aus


# --------------------------------------------------------------------------
# Bezugsmodell
# --------------------------------------------------------------------------
class Bezugsmodell:
    """Das nur auf dem Lern-Abschnitt gelernte Bezugsmodell, gespeichert in einem eigenen Ordner."""
    META = "bezug.json"
    DATEIEN = {"power": "bezug_power.txt", "sieg": "bezug_sieg.txt"}

    def __init__(self, meta: dict, laeufe: dict, kennung: str):
        self.meta, self.laeufe, self.kennung = meta, laeufe, kennung

    @staticmethod
    def _kennung(ordner: Path, meta: dict) -> str:
        namen = [n for liste in meta["dateien"].values() for n in liste]
        return hashlib.sha256(b"".join((ordner / n).read_bytes() for n in namen)
                              + json.dumps({k: v for k, v in meta.items() if k != "sekunden"}, sort_keys=True).encode()
                              ).hexdigest()[:12]

    @classmethod
    def lernen(cls, hist: pd.DataFrame, X: pd.DataFrame, ordner: Path, einstellungen: dict) -> "Bezugsmodell":
        t0, m = time.time(), {}
        b = pm.trainieren(hist=hist, X=X, art="regression", catboost=False, speichern=False, behalten=m,
                          log=lambda *a, **k: None, **einstellungen)
        ordner.mkdir(parents=True, exist_ok=True)
        meta = {"dateien": {r: m[r].speichern(ordner, datei) for r, datei in cls.DATEIEN.items() if m[r] is not None},
                **{k: m[k] for k in ("power_a", "sieg_a", "mix", "spalten", "stufen")},
                "abschnitte": b["aufteilung"], "test_ab": b["test_ab"], "sekunden": round(time.time() - t0, 1)}
        # Meta-Datei zuletzt, mit Prüfsumme: Nur mit ihr gilt das Modell als vollständig
        modelltests.text_schreiben(ordner / cls.META, json.dumps({**meta, "kennung": cls._kennung(ordner, meta)},
                                                                 ensure_ascii=False, indent=1))
        return cls.laden(ordner)

    @classmethod
    def laden(cls, ordner: Path) -> "Bezugsmodell | None":
        """None, wenn kein vollständiges Modell da ist."""
        import lightgbm as lgb
        try:
            meta = json.loads((ordner / cls.META).read_text(encoding="utf-8"))
            kennung = meta.pop("kennung")
            if cls._kennung(ordner, meta) != kennung:
                return None
        except (OSError, ValueError, KeyError):
            return None
        return cls(meta, {r: pm.Ensemble.laden(lgb, ordner, n) for r, n in meta["dateien"].items()}, kennung)

    def power_siegchance(self, X: pd.DataFrame, rennen: pd.Series, datum: pd.Series) -> np.ndarray:
        """Power-Siegchance (aus der Power-Mischung), gerechnet wie in power_modell.trainieren. X: ganze Rennen, vor feld_relativ."""
        Xk, _ = pm._kategorien(pm.feld_relativ(X, rennen, datum).reindex(columns=self.meta["spalten"]), self.meta["stufen"])
        r = rennen.astype(str).to_numpy()
        p = {k: pm._softmax_im_rennen(self.meta[f"{k}_a"] * pm._skala_im_rennen(e.predict(Xk), r), r)
             for k, e in self.laeufe.items()}
        mix = self.meta["mix"]
        if not mix:
            return p["power"]
        return pm._softmax_im_rennen(pm.power_mix_staerke(p["power"], p["sieg"], mix["power"], mix["sieg"]), r)


# --------------------------------------------------------------------------
# Auswertung
# --------------------------------------------------------------------------
def urteil(differenz: float, z: float) -> str:
    """Urteil zu „beide sauber“ nach den vorher festgelegten Schwellen."""
    if differenz < SCHWELLE:
        return "nicht merklich"
    return "merklich" if z >= SCHWELLE_Z else "unklar"


def _streuung(d: pd.Series, rennen: pd.Series) -> float:
    """Streuung innerhalb des Rennens: Wurzel der mittleren Varianz je Rennen. Was alle Starter gleich trifft, zählt nicht."""
    v = d.groupby(rennen.to_numpy()).var(ddof=0)
    return float(np.sqrt(v.mean())) if v.notna().any() else np.nan


def tabelle(starter: pd.DataFrame) -> pd.DataFrame:
    """Je Fassung Streuung der Abweichung von TR und ARR im Rennen, Log-Loss und der gepaarte Vergleich mit „heutig“
    (Differenz > 0: ohne Vorgriff schlechter). Nur Rennen mit genau einem Sieger."""
    s = starter[starter.groupby("race_id")["won"].transform("sum") == 1]
    sieger = s[s["won"] == 1].set_index("race_id")
    ll = {name: -np.log(sieger[f"p {name}"].clip(lower=1e-12)) for name in FASSUNGEN}
    zeilen = []
    for name, ratings in FASSUNGEN.items():
        d = ll[name] - ll["heutig"]
        diff, se, z = modelltests.gepaart(d)
        zeilen.append({"fassung": name, **{f"streuung_{r}": _streuung(s[f"{r}_sauber"] - s[f"{r}_heutig"], s["race_id"])
                                           if r in ratings else 0.0 for r in SPALTEN},
                       "logloss": float(ll[name].mean()), "differenz": diff, "se": se, "z": z, "rennen": len(d)})
    return pd.DataFrame(zeilen)


def kommentar(tab: pd.DataFrame, u: str, *, bis: str, tage: int, tage_alle: int, abschnitte: dict, einstellungen: dict,
              mix: dict | None, alle_tage: bool, laufzeit: float, issue: int | None) -> str:
    zahl = modelltests.zahl
    zeilen = [f"| {z.fassung} | {zahl(z.streuung_tr, 2)} | {zahl(z.streuung_arr, 2)} | {zahl(z.logloss, 4)} | "
              + ("– | – | –" if z.fassung == "heutig" else f"{zahl(z.differenz, 5)} | {zahl(z.se, 5)} | {zahl(z.z, 2)}")
              + f" | {z.rennen} |" for z in tab.itertuples()]
    weiter = {"nicht merklich": "TR und ARR dürfen bleiben, wie sie sind.",
              "merklich": "TR und ARR werden in einem eigenen Issue korrigiert; darauf aufbauende Tickets ruhen.",
              "unklar": "Auch mit allen Testtagen unklar: Der Nutzer entscheidet." if alle_tage else
              "Mit allen Testtagen genauer messen (fertige Tage werden übernommen):\n\n```python\n"
              f'pm.vorgriff_messen(BASE, bis="{bis}", alle_tage=True, issue={issue}, token=userdata.get("GH_Token"))\n```'}[u]
    return "\n".join([
        f"## Vorgriff in TR und ARR: {u}", "", weiter, "",
        *([] if einstellungen == BEZUG else ["**Probelauf mit abweichenden Einstellungen – nicht das Ergebnis der Messung.**", ""]),
        "| Fassung | Streuung TR (lb) | Streuung ARR (kg) | Log-Loss | Differenz | Standardfehler | z | Rennen |",
        "|---|---|---|---|---|---|---|---|", *zeilen, "",
        "Streuung: Abweichung sauber − heutig innerhalb des Rennens. Differenz: Log-Loss sauber − heutig, gepaart je "
        "Rennen; > 0 heißt, ohne Vorgriff ist das Modell schlechter. Urteil für „beide sauber“: merklich ab "
        f"{zahl(SCHWELLE, 3)} und z ≥ {SCHWELLE_Z:g}, unklar ab {zahl(SCHWELLE, 3)} bei kleinerem z.", "",
        f"- Enddatum (`bis`): {bis}",
        f"- Testtage: {tage} von {tage_alle}" + ("" if alle_tage else f" (jeder {JEDER_TAG}. Renntag)"),
        *(f"- {k.capitalize()}: {abschnitte[k]}" for k in ("lernen", "validieren", "testen")),
        "- Bezugsmodell: " + (f"Regression und Sieg-Modell als Power-Mischung (Exponenten {zahl(mix['power'], 3)} und "
                              f"{zahl(mix['sieg'], 3)})" if mix else
                              "nur Regression, die Power-Mischung war auf der Validierung nicht besser") + ", ohne CatBoost; "
        + ", ".join(f"{k} = {v}" for k, v in einstellungen.items()),
        f"- Code-Stand: {modelltests.code_stand()}",
        f"- Datum: {pd.Timestamp.now():%d.%m.%Y %H:%M} · Laufzeit: {modelltests.dauer(laufzeit)}"])


# --------------------------------------------------------------------------
# Zwischenstand und Lauf
# --------------------------------------------------------------------------
def _stand_ordner(base: Path, stand: dict, log) -> Path:
    """Ordner des Zwischenstands zu genau diesem Enddatum, diesen Einstellungen, Daten und diesem Code. Andere bleiben liegen."""
    ablage = modelltests.ordner(base) / "zwischenstand"
    kennung = hashlib.sha256(json.dumps(stand, sort_keys=True).encode()).hexdigest()[:10]
    ordner = ablage / f"vorgriff_{stand['enddatum']}_{kennung}"
    if (ordner / "stand.json").exists():
        log("Zwischenstand gefunden – fertige Testtage werden übernommen.")
        return ordner
    alte = sorted(ablage.glob("vorgriff_*/stand.json"), key=lambda f: f.stat().st_mtime)
    if alte:
        try:
            alt = json.loads(alte[-1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            alt = {}
        namen = {"enddatum": "Enddatum", "einstellungen": "Einstellungen", "code": "Code-Stand", "daten": "Rohdaten"}
        log("Vorhandener Zwischenstand passt nicht (anders: " + ", ".join(n for k, n in namen.items() if alt.get(k) != stand[k])
            + ") – es wird neu begonnen. Der alte Stand bleibt liegen.")
    modelltests.text_schreiben(ordner / "stand.json", json.dumps(stand, ensure_ascii=False, indent=1))
    return ordner


def merkmale_laden(base: Path, hist: pd.DataFrame, bis: str, daten: str, log=print) -> pd.DataFrame:
    """Merkmale aus dem Zwischenspeicher für Testläufe: je Enddatum einer, getrennt vom Live-Betrieb und gemeinsam für
    vorgriff_messen und neuerungen_testen. Er gilt, solange die Rohdaten (daten: daten_kennung) und der Code der
    Merkmal-Berechnung (MERKMAL_CODE) gleich sind; sonst wird er neu gebaut und der Grund genannt."""
    ordner = modelltests.ordner(base) / f"merkmale_{bis}"
    merk = ordner / "stand.json"
    stand = {"merkmale": code_kennung.kennung(MERKMAL_CODE), "daten": daten}
    try:
        alt = json.loads(merk.read_text(encoding="utf-8"))
        alt = {"merkmale": alt["merkmale"] if "merkmale" in alt else MERKMALE_VOR_368.get(alt["code"]), "daten": alt["daten"]}
        grund = ", ".join(n for k, n in (("daten", "Rohdaten geändert"), ("merkmale", "Berechnung der Merkmale geändert"))
                          if alt[k] != stand[k])
    except FileNotFoundError:
        grund = "noch kein fertiger da"
    except (OSError, ValueError, KeyError, TypeError):
        grund = "Angaben zum vorhandenen nicht lesbar"
    if grund:
        log(f"Merkmal-Zwischenspeicher für {bis} wird gebaut: {grund}.")
        merk.unlink(missing_ok=True)
    X = pm._merkmale_holen(None, hist, ordner, None, bool(grund), log)[1]
    # zuletzt: Ein abgebrochener Bau gilt nicht als fertig
    modelltests.text_schreiben(merk, json.dumps(stand))
    return X


def _tag_lesen(pfad: Path, kennung: str) -> pd.DataFrame | None:
    """Fertiger Testtag; None, wenn er fehlt, unlesbar ist oder von einem anderen Modell stammt."""
    try:
        d = pd.read_parquet(pfad)
    except (OSError, ValueError):
        return None
    return d if len(d) and (d["modell"] == kennung).all() else None


def _tag_rechnen(roh, hist, X, tag, modell: Bezugsmodell) -> pd.DataFrame:
    t0 = time.time()
    h = hist.loc[X.index]
    f = fassungen(roh, hist, X, tag)
    d = pd.DataFrame({"race_id": h["race_id"].astype(str), "horse_id": h["horse_id"].astype(str), "datum": h["date"],
                      "won": pd.to_numeric(h["won"], errors="coerce").fillna(0).astype(int),
                      **{f"{r}_{n}": f[name][r] for r in SPALTEN
                         for n, name in (("heutig", "heutig"), ("sauber", "beide sauber"))},
                      **{f"p {name}": modell.power_siegchance(x, h["race_id"], h["date"]) for name, x in f.items()}})
    return d.assign(modell=modell.kennung, sekunden=time.time() - t0).reset_index(drop=True)


def messen(base: Path, *, bis: str, alle_tage: bool = False, issue: int | None = None, token: str | None = None,
           einstellungen: dict | None = None, log=print) -> dict:
    """Vorgriff messen, Ergebnis festhalten (Datei in Drive, Kommentar im Issue).

    bis: letzter Renntag, der irgendwo einfließt (JJJJ-MM-TT).
    alle_tage: alle Testtage statt jedes dritten; schon gerechnete werden übernommen.
    einstellungen: abweichende Argumente für power_modell.trainieren; stehen im Kommentar.
    Rückgabe: urteil, tabelle, starter (je Starter der Testtage Ratings und Power-Siegchancen), kommentar, gepostet."""
    t0 = time.time()
    base, ende = Path(base), pd.Timestamp(bis).normalize()
    bis = f"{ende:%Y-%m-%d}"
    einst = {**BEZUG, **(einstellungen or {})}
    gruppen = einst.get("historie", historie_merkmale.VORGABE)
    if gruppen:                                             # fassungen rechnet sie nicht mit: Sie blieben still leer
        raise NotImplementedError(f"vorgriff_messen kennt keine Merkmalsgruppen aus der Historie: {', '.join(gruppen)}")
    log(f"Historie bis {bis} laden, Standardzeiten neu rechnen …")
    roh = rohdaten(base, ende)
    hist = historie(roh)
    if hist.empty:
        raise ValueError(f"Keine Rennen bis {bis} gefunden")
    daten = daten_kennung(roh)
    ordner = _stand_ordner(base, {"enddatum": bis, "einstellungen": json.loads(json.dumps(einst)),
                                  "code": _code_kennung(), "daten": daten}, log)
    X = merkmale_laden(base, hist, bis, daten, log)
    X = X[pm.ziel(hist).reindex(X.index).notna()]          # wie power_modell.trainieren
    vorbereitung = time.time() - t0
    modell = Bezugsmodell.laden(ordner / "modell")
    if modell is None:
        log("Bezugsmodell lernen …")
        modell = Bezugsmodell.lernen(hist, X, ordner / "modell", einst)
    else:
        log("Bezugsmodell aus dem Zwischenstand.")
    if not modell.meta["mix"]:
        log("Achtung: Die Power-Mischung war auf der Validierung nicht besser – bewertet wird nur mit der Regression.")

    datum = pd.to_datetime(hist.loc[X.index, "date"])
    alle = sorted(datum[datum >= pd.Timestamp(modell.meta["test_ab"])].unique())
    tage = alle if alle_tage else alle[::JEDER_TAG]
    (ordner / "tage").mkdir(exist_ok=True)
    datei = {t: ordner / "tage" / f"{t:%Y%m%d}.parquet" for t in tage}
    fertig = {t: d for t in tage if (d := _tag_lesen(datei[t], modell.kennung)) is not None}
    offen = [t for t in tage if t not in fertig]
    log(f"{len(tage)} Testtage" + (f", davon {len(fertig)} schon gerechnet" if fertig else ""))
    laufzeit = lambda: vorbereitung + modell.meta["sekunden"] + sum(d["sekunden"].iloc[0] for d in fertig.values())
    for k, t in enumerate(offen, 1):
        d = _tag_rechnen(roh, hist, X[(datum == t).to_numpy()], t, modell)
        pm._parquet_schreiben(d, datei[t])
        fertig[t] = d
        if k == 1:
            rest = d["sekunden"].iloc[0] * (len(offen) - 1)
            log(f"Erster Testtag fertig ({modelltests.dauer(d['sekunden'].iloc[0])}). Geschätzte Gesamtlaufzeit für {len(tage)} "
                f"Testtage: {modelltests.dauer(laufzeit() + rest)}, davon noch {modelltests.dauer(rest)}.")
        elif k % 10 == 0 or k == len(offen):
            log(f"  {len(fertig)} von {len(tage)} Testtagen fertig")

    starter = pd.concat([fertig[t] for t in tage], ignore_index=True)
    tab = tabelle(starter)
    beide = tab.set_index("fassung").loc["beide sauber"]
    u = urteil(beide["differenz"], beide["z"])
    text = kommentar(tab, u, bis=bis, tage=len(tage), tage_alle=len(alle), abschnitte=modell.meta["abschnitte"],
                     einstellungen=einst, mix=modell.meta["mix"], alle_tage=alle_tage, laufzeit=laufzeit(), issue=issue)
    log(tab.round(5).to_string(index=False))
    log(f"Urteil: {u}")
    gepostet = modelltests.festhalten(base, f"vorgriff_{bis}", text, issue=issue, token=token, log=log)
    return {"urteil": u, "tabelle": tab, "starter": starter, "kommentar": text, "gepostet": gepostet}

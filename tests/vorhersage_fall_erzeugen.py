"""Hat die Vergleichsdaten in vergleichsdaten_vorhersage/ einmalig erzeugt: erfundene Rennen, Modell, erwartete Vorhersagen.

NICHT erneut ausführen, damit der Test wieder besteht – siehe vergleichsdaten_vorhersage/HINWEIS.md. Bricht ab, wenn schon
Vergleichsdaten da sind."""
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import lightgbm  # noqa: E402
import pmu  # noqa: E402
import power_modell as pm  # noqa: E402
import standardzeiten as sz  # noqa: E402
import vorhersage_fall as vf  # noqa: E402

# Bahn: (Distanzen, Corde, Böden, Bahnart, Tracking) – ein Teil der Bahnen ohne Tracking
BAHNEN = {
    "CHANTILLY": ([1200, 1600, 2000], "CORDE_DROITE", ["Bon", "Bon souple", "Souple"], "HERBE", True),
    "DEAUVILLE": ([1400, 1600, 2400], "CORDE_DROITE", ["PSF Standard", "PSF Lente"], "PSF", True),
    "SAINT CLOUD": ([1600, 2000, 2400], "CORDE_GAUCHE", ["Souple", "Très souple", "Lourd", "Bon"], "HERBE", True),
    "VICHY": ([1200, 1600, 2000], "CORDE_DROITE", ["Bon", "Bon léger", "Léger"], "HERBE", False),
    "NANTES": ([1400, 1600, 2400], "CORDE_GAUCHE", ["Bon souple", "Collant", "Souple"], "HERBE", False),
}
KLASSEN = [("HANDICAP", 16000), ("A_RECLAMER", 12000), ("COURSE_A_CONDITIONS", 25000), ("LISTED", 52000)]
RENNTAGE, PFERDE = 72, 300


def pferde(rng) -> pd.DataFrame:
    n = PFERDE
    return pd.DataFrame({
        "horse": [f"ERFUNDEN {i:03d}" for i in range(n)], "sire": [f"VATER {i % 14}" for i in range(n)],
        "dam": [f"MUTTER {i % 90}" for i in range(n)], "dam_sire": [f"MUTTERVATER {i % 11}" for i in range(n)],
        "koennen": rng.normal(0, 1, n), "schlamm": rng.normal(0, .5, n), "antritt": rng.normal(0, 1, n),
        "vorne": rng.random(n), "trainer": rng.integers(0, 16, n), "owner": rng.integers(0, 40, n),
        "breeder": rng.integers(0, 30, n), "age": rng.choice([2, 3, 4, 5, 6], n, p=[.15, .35, .25, .15, .1]),
        "sex": rng.choice(["MALES", "FEMELLES", "HONGRES"], n), "ohne_rating": rng.random(n) < .25,
        "ab_tag": np.where(rng.random(n) < .45, 0, rng.integers(0, RENNTAGE, n)),      # Debüts über das Jahr verteilt
        "starts": 0, "wins": 0, "places": 0, "earnings_eur": 0.0})


def rennen_zeile(tag, bahn, nr, rng) -> dict:
    dists, corde, boeden, piste, _ = BAHNEN[bahn]
    kat, preis = KLASSEN[(nr + int(rng.integers(0, 2))) % len(KLASSEN)]
    boden = boeden[(tag.toordinal() // 3) % len(boeden)]
    return {"race_id": f"{tag:%Y%m%d}R1C{nr}", "date": f"{tag:%Y%m%d}", "hippodrome": bahn, "pmu_code": bahn[:3],
            "reunion": 1, "race_no": nr, "race_name": f"PRIX ERFUNDEN {nr}", "post_time": f"{13 + nr}:00",
            "discipline": "PLAT", "specialite": "PLAT", "statut": "FIN_COURSE",
            "distance_m": int(rng.choice(dists)), "corde": corde, "parcours": None, "track_type": piste,
            "prize_eur": float(preis * rng.choice([.8, 1, 1.25])), "categorie": kat,
            "conditions_age": str(rng.choice(["TROIS_ANS_ET_PLUS", "TROIS_ANS_ET_PLUS", "QUATRE_ANS_ET_PLUS"])),
            "conditions_sexe": "TOUS_CHEVAUX", "going": boden, "going_value": f"{2.6 + .3 * boeden.index(boden):.1f}"}


def feld_zeilen(r, P, ids, rng) -> list[dict]:
    """Starter vor dem Rennen: Rating erst ab dem dritten Lauf, manche Pferde nie."""
    out, boxen = [], rng.permutation(len(ids)) + 1
    for k, i in enumerate(ids):
        p = P.loc[i]
        debuet = p["starts"] == 0
        zug = float(rng.integers(108, 121)) / 2
        out.append({"race_id": r["race_id"], "saddle_no": k + 1, "horse": p["horse"], "status": "PARTANT",
                    "age": int(p["age"]), "sex": p["sex"], "jockey": f"JOCKEY {int(rng.integers(0, 22))}",
                    "trainer": f"TRAINER {p['trainer']}", "owner": f"STALL {p['owner']}",
                    "breeder": f"ZUCHT {p['breeder']}", "draw": int(boxen[k]),
                    "weight_kg": zug - (1.5 if rng.random() < .15 else 0), "weight_assigned_kg": zug,
                    "rating": (np.nan if p["starts"] < 3 or p["ohne_rating"]
                               else round(34 + 4 * p["koennen"] + rng.normal(0, 2), 1)),
                    "blinkers": str(rng.choice(["SANS_OEILLERES", "OEILLERES_CLASSIQUE", "OEILLERES_AUSTRALIENNES"],
                                               p=[.8, .12, .08])),
                    "form": None, "starts": int(p["starts"]), "wins": int(p["wins"]), "places": int(p["places"]),
                    "earnings_eur": None if debuet else float(p["earnings_eur"]), "sire": p["sire"], "dam": p["dam"],
                    "dam_sire": p["dam_sire"], "odds_final": np.nan, "odds_morning": np.nan, "finish_pos": np.nan,
                    "dist_prev_label": None, "incident": None, "silks_url": None, "comment": None})
    return out


def abstand_text(laengen: float) -> str:
    """Abstand wie bei PMU: 2.5 -> '2 L 1/2', 0.75 -> '3/4 L'."""
    ganz, bruch = int(laengen), {.25: "1/4", .5: "1/2", .75: "3/4"}.get(laengen % 1)
    return f"{ganz} L" + (f" {bruch}" if bruch else "") if ganz else f"{bruch} L"


def laufen(r, feld, P, ids, tagesform, rng) -> tuple[list, list, list, dict | None]:
    """Einlauf, Quoten und – auf Bahnen mit Tracking – Abschnitte, Starter-, Führenden- und Rennzeile."""
    n, dist = len(ids), r["distance_m"]
    p = P.loc[ids]
    nass = r["going"] in ("Souple", "Très souple", "Lourd", "Collant")
    gew = np.array([f["weight_kg"] for f in feld])
    wert = (p["koennen"].to_numpy() + nass * p["schlamm"].to_numpy() + .25 * ((p["trainer"].to_numpy() % 5) - 2)
            - .06 * (gew - 57))
    leistung = wert + rng.normal(0, 1, n)
    ord_ = np.argsort(-leistung)
    chance = np.exp(wert + rng.normal(0, .6, n))
    quote = np.maximum(.84 / (chance / chance.sum()), 1.1)
    halt = n > 7 and rng.random() < .06                   # selten: Letzter hält an
    platz = np.empty(n, int)
    platz[ord_] = np.arange(1, n + 1)
    zurueck = np.zeros(n)
    abst = np.r_[0, np.maximum(.25, np.round(-np.diff(leistung[ord_]) * 1.2 * 4) / 4)]
    zurueck[ord_] = np.cumsum(abst)
    for k, f in enumerate(feld):
        i = ids[k]
        f["odds_final"] = round(float(quote[k]), 1)
        f["odds_morning"] = round(float(quote[k] * np.exp(rng.normal(0, .2))), 1)
        P.loc[i, "starts"] += 1
        if halt and platz[k] == n:
            f["incident"] = "ARRETE"
            continue
        f["finish_pos"] = float(platz[k])
        f["dist_prev_label"] = None if platz[k] == 1 else abstand_text(abst[platz[k] - 1])
        if platz[k] <= 5:
            P.loc[i, "earnings_eur"] += round(r["prize_eur"] * [.5, .2, .15, .1, .05][platz[k] - 1])
            P.loc[i, "wins" if platz[k] == 1 else "places"] += 1
    boden_s = {"Très souple": 3.2, "Lourd": 4.5, "Collant": 4, "Souple": 2.2, "Léger": -.6, "Bon léger": -.4}
    skm = (59.5 + 1.6 * (dist - 1200) / 800 + boden_s.get(r["going"], 0) + tagesform
           - .5 * np.log(r["prize_eur"] / 16000) - .35 * leistung.max())
    t_sieg = round(skm * dist / 1000 + rng.normal(0, .25), 2)
    r["race_time_s"] = t_sieg
    if not BAHNEN[r["hippodrome"]][4] or rng.random() < .1:
        return [], [], [], None
    seg = dist // 200
    tempo = rng.normal(0, .012)                           # > 0: früh langsam, hinten schnell
    zeilen, cums = [], []
    for k in range(n):
        T = t_sieg + zurueck[k] * .17
        anteil = np.linspace(1 + tempo, 1 - tempo, seg) + .012 * (p["vorne"].iat[k] - .5) * np.linspace(1, -1, seg)
        anteil = anteil - .008 * p["antritt"].iat[k] * np.r_[np.zeros(seg - 2), 1, 1] + rng.normal(0, .006, seg)
        anteil[0] += .09
        s = np.round(T * anteil / anteil.sum(), 2)
        zeilen.append(s)
        cums.append(np.round(np.cumsum(s), 2))
    cums = np.array(cums)
    pos = np.argsort(np.argsort(cums, axis=0, kind="stable"), axis=0) + 1
    marke = lambda m: "ARR" if m == 0 else f"{m}m"
    abschnitte, starter = [], []
    for k in range(n):
        for j in range(seg):
            ziel = dist - 200 * (j + 1)
            abschnitte.append({"race_id": r["race_id"], "saddle_no": k + 1, "horse": feld[k]["horse"],
                               "seg_from": "DEP" if j == 0 else marke(ziel + 200), "seg_to": marke(ziel), "m_to_go": ziel,
                               "seg_len_m": 200, "split_s": zeilen[k][j], "cum_s": cums[k][j],
                               "speed_kmh": round(720 / zeilen[k][j], 2), "position": int(pos[k][j]),
                               "stride_len_m": round(6.9 + .15 * p["koennen"].iat[k] + rng.normal(0, .15), 2)})
        l600, l400 = zeilen[k][-3:].sum(), zeilen[k][-2:].sum()
        weg = dist * (1 + abs(rng.normal(0, .006)))
        starter.append({"race_id": r["race_id"], "saddle_no": k + 1, "horse": feld[k]["horse"],
                        "official_time_s": round(cums[k][-1], 2),
                        "behind_winner_s": round(max(cums[k][-1] - t_sieg, 0), 2),
                        "distance_covered_m": round(weg, 1), "last600_s": round(l600, 2),
                        "finish_index": round((400 / l400) / ((dist - 400) / (cums[k][-1] - l400)) * 100, 1),
                        "speed_last600_kmh": round(2160 / l600, 2), "speed_last400_kmh": round(1440 / l400, 2),
                        "pos_gain_800_finish": int(pos[k][-5] - pos[k][-1]),
                        "vmax_kmh": round(720 / zeilen[k].min() * 1.02, 2)})
    sieger_weg = starter[int(ord_[0])]["distance_covered_m"]
    for s in starter:
        s["dist_vs_winner_m"] = round(s["distance_covered_m"] - sieger_weg, 1)
    vorn = cums.min(axis=0)
    fuehrend = [{"race_id": r["race_id"], "seg": f"T{j + 1}", "from": "DEP" if j == 0 else marke(dist - 200 * j),
                 "to": marke(dist - 200 * (j + 1)), "leader_cum_s": vorn[j],
                 "leader_split_s": round(vorn[j] - (vorn[j - 1] if j else 0), 2)} for j in range(seg)]
    frueh = (dist - 600) / vorn[-4] * 3.6
    ende = 600 / (vorn[-1] - vorn[-4]) * 3.6
    renn = {"race_id": r["race_id"], "pace_early_kmh": round(frueh, 2), "pace_ratio": round(frueh / ende * 100, 2)}
    return abschnitte, starter, fuehrend, renn


def extern(quellen: list[dict], P, rng, anteil=.25) -> pd.DataFrame:
    """Frühere Läufe außerhalb des PMU-Programms (Provinz, Ausland) im Format von pmu.perf_zeilen."""
    out = []
    for q in quellen:
        if rng.random() > anteil:
            continue
        tag = pd.Timestamp(q["race_id"][:8]) - pd.Timedelta(days=int(rng.integers(9, 60)))
        platz, bahn = int(rng.integers(1, 6)), str(rng.choice(["AURILLAC", "JARNAC", "DORTMUND"]))
        lauf = {"date": int(tag.timestamp() * 1000), "timezoneOffset": 0, "hippodrome": bahn, "nomPrix": "PRIX EXTERN",
                "discipline": "PLAT", "allocation": 7500, "distance": 2000, "nbParticipants": 9,
                "etatTerrain": "Bon souple", "tempsDuPremier": 128000, "participants": [
                    {"itsHim": j == platz, "nomCheval": q["horse"] if j == platz else f"FREMD {j}",
                     "place": {"place": j, "statusArrivee": "PLACE"}, "nomJockey": "A. FREMD", "poidsJockey": 57.0,
                     "corde": j, "distanceAvecPrecedent": {"rawValue": None if j == 1 else "1 L 1/2"}}
                    for j in range(1, 6)]}
        out += pmu.perf_zeilen(q["race_id"], {"participants": [
            {"numPmu": q["saddle_no"], "nomCheval": q["horse"], "coursesCourues": [lauf]}]})
    return pd.DataFrame(out)


def rohdaten(ziel: Path) -> None:
    rng = np.random.default_rng(20251005)
    P = pferde(rng)
    t = {n: [] for n in ("pmu_races", "pmu_runners", "tracking_races", "tracking_runners", "tracking_sections",
                         "tracking_leader")}
    tage = pd.date_range(end=pd.Timestamp(vf.TAG) - pd.Timedelta(days=1), periods=RENNTAGE, freq="3D")
    bahnen = list(BAHNEN)

    def felder(d, anzahl):
        frei = rng.permutation(P.index[P["ab_tag"] <= d])
        groessen = rng.integers(6, 13, anzahl)
        return [list(x) for x in np.split(frei, np.cumsum(groessen))[:anzahl]]
    for d, tag in enumerate(tage):
        bahn, tagesform = bahnen[d % len(bahnen)], rng.normal(0, .5)
        for nr, ids in enumerate(felder(d, 5), 1):
            r = rennen_zeile(tag, bahn, nr, rng)
            feld = feld_zeilen(r, P, ids, rng)
            a, s, f, z = laufen(r, feld, P, ids, tagesform, rng)
            t["pmu_races"].append(r)
            t["pmu_runners"] += feld
            t["tracking_sections"] += a
            t["tracking_runners"] += s
            t["tracking_leader"] += f
            t["tracking_races"] += [z] if z else []
    # Kartentag: zwei Bahnen, dazu vier Debütanten und ein Nichtstarter
    P.loc[P.index[P["starts"] == 0], "ab_tag"] = RENNTAGE
    neu = pferde(np.random.default_rng(1)).iloc[:4].assign(horse=[f"NEULING {i}" for i in range(4)])
    P = pd.concat([P, neu], ignore_index=True)
    ru, ra = [], []
    kartentag = pd.Timestamp(vf.TAG)
    for k, ids in enumerate(felder(RENNTAGE, 8)):
        r = rennen_zeile(kartentag, ["DEAUVILLE", "SAINT CLOUD"][k % 2], k + 1, rng)
        r |= {"statut": "PROGRAMMEE", "conditions": "Pour chevaux de 3 ans et plus"}
        ids = [i for i in ids if i < PFERDE] + ([PFERDE + k // 2] if k % 2 == 0 else [])
        ra.append(r)
        ru += feld_zeilen(r, P, ids, rng)
    ru[1]["status"] = "NON_PARTANT"
    for ordner in ("rohtabellen", "heute"):
        (ziel / ordner).mkdir(parents=True)
    t["pmu_laeufe_extern"] = extern(t["pmu_runners"][:600], P, rng)
    for name, zeilen in t.items():
        pd.DataFrame(zeilen).to_parquet(ziel / "rohtabellen" / f"{name}.parquet", index=False)
    pd.DataFrame(ra).to_parquet(ziel / "heute" / "races.parquet", index=False)
    pd.DataFrame(ru).to_parquet(ziel / "heute" / "runners.parquet", index=False)
    extern(ru, P, rng).to_parquet(ziel / "heute" / "extern.parquet", index=False)


def erwartet_schreiben(ziel: Path = vf.ORDNER) -> None:
    """Nur die erwarteten Vorhersagen neu rechnen; Rennen und Modell bleiben. Nur auf ausdrückliche Entscheidung des
    Nutzers, siehe HINWEIS.md."""
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        soll = vf.karte_rechnen(vf.base_anlegen(Path(tmp), ziel), mp, ziel)
    stellen = {"vorhersage": 3, "power_genau": 0, "siegchance": 4, "value_faktor": 2}
    werte = [(k, f, z[f] * 10 ** n) for k, z in soll.items() for f, n in stellen.items()]
    werte += [(k, name, w * 10) for k, z in soll.items() for name, w in z["treiber"]]
    knapp = [(k, f) for k, f, w in werte if abs(w % 1 - .5) < 1e-6]
    assert not knapp, f"An der Rundungsgrenze – andere Programmversionen könnten anders runden: {knapp}"
    (ziel / "erwartet.json").write_text(json.dumps(soll, ensure_ascii=False, indent=1), encoding="utf-8")


def main(ziel: Path = vf.ORDNER) -> None:
    if (ziel / "erwartet.json").exists():
        raise SystemExit(f"{ziel} enthält schon Vergleichsdaten – sie werden nicht neu erzeugt (siehe HINWEIS.md).")
    rohdaten(ziel)
    with tempfile.TemporaryDirectory() as tmp:
        base = vf.base_anlegen(Path(tmp), ziel)
        (base / "standardzeiten").mkdir()
        sz.run(base, "2019-01-01", sammeln_ok=False)
        gemeinsam = dict(runden=60, aufwaermen=45)
        pm.trainieren(base, art="regression", catboost=False, seeds=2, sieg_varianten=[("top3", 31)],
                      params={"learning_rate": .08, "min_data_in_leaf": 20}, **gemeinsam)
        # Value in der Siegchance (fair_kappa) wie im Live-Betrieb möglich: Die Prüfschwelle ist hier abgeschaltet, weil
        # die wenigen Rennen sie nicht erreichen; sonst bliebe dieser Teil der Vorhersage ungeprüft
        pm.MISCH3_LR = 0.0
        pm.trainieren_wert(base, params={"min_data_in_leaf": 40, "learning_rate": .05}, **gemeinsam)
        for ordner, dateien in {"standardzeiten": ["standards.parquet", "going_allowances.parquet"],
                                "modelle": [f.name for f in (base / "modelle").glob("power_*")
                                            if f.suffix in (".txt", ".json")]}.items():
            (ziel / ordner).mkdir()
            for d in dateien:
                (ziel / ordner / d).write_bytes((base / ordner / d).read_bytes())
    erwartet_schreiben(ziel)
    stand = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=vf.ORDNER.parent).stdout
    print(f"Code-Stand {stand.strip()} · Python {platform.python_version()} · LightGBM {lightgbm.__version__} · "
          f"numpy {np.__version__} · pandas {pd.__version__}")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))

"""Lernschleife AP 0: Teststärke und Signal der Quotenbewegung aus Live-Durchgängen schätzen (17.12.2026).

Ergebnis: docs/lernschleife_ap0_ergebnis_2026-12-17.md. Eingabe ist ein Ordner mit den Dateien aus Drive, je Tag
racecard_JJJJMMTT_daten.json.gz, JJJJMMTT.parquet (pmu_runners) und durchgang_JJJJMMTT_*.json.
Einmalige Auswertung; die dauerhaften Metriken kommen in AP 1 nach lernschleife/metriken.py.

    python3 -I lernschleife/ap0_teststaerke.py REPO DATENORDNER
"""
import glob, gzip, json, math, os, random, sys
from collections import defaultdict

import numpy as np
import pandas as pd

REPO, D = sys.argv[1], sys.argv[2]
sys.path.insert(0, REPO)
import durchgang  # noqa: E402

U = {"wette": 1.0, "klein": 0.5, "nein": 0.0}
zeilen, alle = [], []
for kp in sorted(glob.glob(f"{D}/racecard_*_daten.json.gz")):
    tag = kp.split("_")[-2]
    pq = f"{D}/{tag}.parquet"
    dgs = glob.glob(f"{D}/durchgang_{tag}_*.json")
    if not os.path.exists(pq) or not dgs:
        continue
    karte = json.load(gzip.open(kp, "rt"))
    ein = pd.read_parquet(pq)
    je = durchgang.je_rennen(dgs)
    for rid, r in karte["races"].items():
        e = ein[ein.race_id == rid]
        if e.empty or e.finish_pos.isna().all():
            continue
        gel = e[(e.status == "PARTANT") & e.odds_final.notna() & (e.odds_final > 1)]
        ende = {int(x.saddle_no): float(x.odds_final) for x in gel.itertuples()}
        platz = {int(x.saddle_no): (float(x.finish_pos) if pd.notna(x.finish_pos) and x.finish_pos > 0 else None)
                 for x in gel.itertuples()}
        fk = {int(x["no"]): (x.get("fk") or {}).get("sieg") for x in r["runners"]}
        fk = {no: q for no, q in fk.items() if q and q > 1 and no in ende}
        if len(fk) < 4:
            continue
        s_fk = sum(1 / q for q in fk.values()); s_end = sum(1 / ende[no] for no in fk)
        n = len(fk)
        for no, q in fk.items():
            p_fk = (1 / q) / s_fk; p_end = (1 / ende[no]) / s_end
            pos = platz.get(no)
            g = (n - min(pos, n)) / (n - 1) if pos else 0.0          # ohne Platz (z. B. nicht im Ziel) = hinten
            alle.append({"tag": tag, "race_id": rid, "no": no, "p_fk": p_fk, "b": math.log(p_end / p_fk),
                         "g": g, "n": n})
        d = je.get(rid)
        if not d:
            continue
        for k in d.get("kandidaten") or []:
            no = int(k["no"])
            if no not in fk or k.get("urteil") not in U:
                continue
            sp = k.get("spanne") or [None, None]
            mitte = (sp[0] + sp[1]) / 2 if sp[0] and sp[1] else None
            zeilen.append({"tag": tag, "race_id": rid, "no": no, "urteil": k["urteil"], "u": U[k["urteil"]],
                           "fk_dg": k.get("fk"), "fk_karte": fk[no], "e": math.log(fk[no] / mitte) if mitte else None})

A = pd.DataFrame(alle)
# Erwartung des Anteils geschlagener Gegner nach Festkurs-Chance (Klassen) – aus allen Startern dieser Tage
A["klasse"] = pd.qcut(A.p_fk, 10, labels=False, duplicates="drop")
A["z"] = A.g - A.groupby("klasse").g.transform("mean")
K = pd.DataFrame(zeilen).merge(A[["race_id", "no", "b", "g", "z", "p_fk"]], on=["race_id", "no"])
K["fk_gleich"] = (K.fk_dg - K.fk_karte).abs() < 0.01

print(f"Tage {K.tag.nunique()}, Rennen mit Durchgang {K.race_id.nunique()}, Kandidaten {len(K)}, "
      f"alle Starter {len(A)} in {A.race_id.nunique()} Rennen")
print("Festkurs im Durchgang = Festkurs der Karte:", f"{K.fk_gleich.mean():.0%}")
print(K.urteil.value_counts().to_dict())
print(f"Streuung Quotenbewegung b: alle Starter sd {A.b.std():.3f}, Kandidaten sd {K.b.std():.3f}, "
      f"Kandidaten Mittel {K.b.mean():+.3f}")
print(f"Streuung Lauf gegen Markt z: Kandidaten sd {K.z.std():.3f}")


def tag_bootstrap(df, stat, n=4000, seed=1):
    tage = df.tag.unique(); rng = random.Random(seed); werte = []
    gr = {t: df[df.tag == t] for t in tage}
    for _ in range(n):
        s = pd.concat([gr[rng.choice(list(tage))] for _ in tage])
        v = stat(s)
        if v is not None and not math.isnan(v):
            werte.append(v)
    return np.percentile(werte, [5, 95])


for name, spalte in (("Quotenbewegung b", "b"), ("Lauf gegen Markt z", "z")):
    print(f"\n{name} je Urteil (Mittel, n):")
    for u in ("wette", "klein", "nein"):
        s = K[K.urteil == u][spalte]
        print(f"  {u:6s} {s.mean():+.3f}  n={len(s)}")
    tipp = lambda s: s[s.urteil != "nein"][spalte].mean() - s[s.urteil == "nein"][spalte].mean()
    lo, hi = tag_bootstrap(K, tipp)
    print(f"  Trennung Tipp − nein: {tipp(K):+.3f}  (90 % über Tage: {lo:+.3f} … {hi:+.3f})")
    mit_e = K[K.e.notna()]
    kor = lambda s: s["e"].corr(s[spalte])
    lo, hi = tag_bootstrap(mit_e, kor)
    print(f"  Korrelation eigene Kante e mit {spalte}: {kor(mit_e):+.3f}  (90 %: {lo:+.3f} … {hi:+.3f}, n={len(mit_e)})")

# Teststärke: Herausforderer dreht das Urteil bei k Kandidaten (Δu ≈ ±0,5 … 1); ΔM1 = Σ Δu·b.
sd_b = K.b.std(); sd_z = K.z.std()
print("\nKleinster erkennbarer Effekt (90 % einseitig, Power 80 %: 2,5 Standardfehler) – mittleres b bzw. z der "
      "gedrehten Kandidaten:")
for k in (10, 20, 40, 80):
    print(f"  {k:3d} gedrehte Kandidaten: b ≥ {2.5 * sd_b / math.sqrt(k):.3f}   z ≥ {2.5 * sd_z / math.sqrt(k):.3f}")
anteil = len(K) / K.race_id.nunique()
print(f"Kandidaten je Rennen: {anteil:.2f}; Tipp-Anteil {(K.urteil != 'nein').mean():.0%}")
K.to_csv(f"{D}/../kandidaten_ap0.csv", index=False)

# Kontrolle: b um die Quotenhöhe bereinigen (Mittel je Festkurs-Klasse über alle Starter) und gegen Modell-Value prüfen
A["b_adj"] = A.b - A.groupby("klasse").b.transform("mean")
K = K.merge(A[["race_id", "no", "b_adj"]], on=["race_id", "no"])
pm = {}
for p in glob.glob(f"{D}/durchgang_*.json"):
    for r in json.load(open(p))["rennen"]:
        for k in r.get("kandidaten") or []:
            pm[(r["race_id"], int(k["no"]))] = k.get("p_modell")
K["v_modell"] = [math.log(fk * (pm.get((r, n)) or float("nan"))) if pm.get((r, n)) else float("nan")
                 for r, n, fk in zip(K.race_id, K.no, K.fk_karte)]
print("\nb bereinigt um Quotenhöhe, je Urteil:", K.groupby("urteil").b_adj.mean().round(3).to_dict())
tipp = lambda s: s[s.urteil != "nein"].b_adj.mean() - s[s.urteil == "nein"].b_adj.mean()
print(f"  Trennung Tipp − nein bereinigt: {tipp(K):+.3f}  (90 %: {tag_bootstrap(K, tipp)})")
k2 = K.dropna(subset=["v_modell"])
X = np.column_stack([np.ones(len(k2)), k2.v_modell, (k2.urteil != "nein").astype(float)])
beta, *_ = np.linalg.lstsq(X, k2.b_adj, rcond=None)
res = k2.b_adj - X @ beta; s2 = (res ** 2).sum() / (len(k2) - 3)
se = np.sqrt(np.diag(s2 * np.linalg.inv(X.T @ X)))
print(f"  Regression b_adj ~ Modell-Value + Tipp (n={len(k2)}): Value {beta[1]:+.3f} (SE {se[1]:.3f}), "
      f"Tipp {beta[2]:+.3f} (SE {se[2]:.3f})")
print(f"  Mittel b_adj aller Kandidaten (Value ≥ 0): {K.b_adj.mean():+.3f}")

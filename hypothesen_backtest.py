"""Hypothesen H1–H5 gegen den Markt testen: Sagt ein Merkmal bei gegebenem Endkurs zusätzlich etwas über den Sieg voraus?

Zwei Sichten je Hypothese:
* A/E-Gruppen wie im Regel-Backtest (Siege gegen die Erwartung aus der Endquote, z, A/E Platz, ROI),
* bedingtes Logit je Rennen (McFadden): P(Sieg) ∝ exp(β·ln p_mkt + γ·x). β fängt den Markt ein, γ ist der Zusatzeffekt
  des Merkmals. γ > 0 = zu wenig gewettet, γ < 0 = zu viel gewettet; z = γ / SE, ab |z| ≈ 2 belastbar.
  Ein Merkmal gilt nur für die Starter, auf die es zutrifft (sonst 0); Rennen bleiben vollständig.

H1 Rennverlauf gegen das Pferd (Tracking) – mit abgestufter Vorhersage: Tracking-Signal stärker als Pech im Kommentar.
H2 Überreaktion auf das letzte Ergebnis (Marktchance im Vorrennen, geschlagene Favoriten, Überraschungssieger).
H3 Erhöhung im Handicap nach einem Sieg (H3a) und ob das Pferd schon über der neuen Marke lief / Dreijährige (H3b).
H4 Tempo-Szenario × Laufstil (Führende bei erwartet langsamem Tempo, × Frontvorteil der Bahn).
H5 Presse-Konsens (Herde gegen Figlewski): nur vorwärts aus den gespeicherten Claude-JSONs (Tipps sind nicht archiviert).
H6 Duell-Rangfolge (racecard.duell_rangfolge) je Testrennen nachgerechnet, nur aus früheren Läufen – dauert einige Minuten.
H7 Form gegen die Quotenerwartung des Vorlaufs: Variante B (z-Wert gegen E/SD der Pos+ bei dieser Marktchance und
   Feldgröße) und C (Perzentil unter dem Markt), linear, U-Form, je Niveau, plus/minus, letzte 5, zeitgewichtet.
   Nur Endquoten früherer Rennen – die Quote des Tages steckt allein im Maßstab (ln p_mkt), nie im Merkmal.
H8 Jockey kennt das Pferd: Stammreiter (nach Zahl gemeinsamer Ritte), neuer Reiter, Rückkehr eines früheren Reiters
   (mit/ohne Sieg auf dem Pferd), Bilanz des Paars als Ø z-Wert gegen den Markt (H7) und gegen andere Jockeys.
H9 Jockey-Bahnfaktor: Zählt Jockey-Können auf manchen Bahnen mehr? Steigung Ergebnis auf Jockey-Können je Bahn (auch je
   Boden, Distanz, Feldgröße, Rennart), Stabilität über zwei Hälften (zeitlich und gerade/ungerade Woche), dazu
   Jockey × Bahnfaktor aus dem Lernteil im Testteil. Tabellen je Gruppe in auswertung/h9_*.csv.

Colab:
    import hypothesen_backtest as hb
    erg = hb.run(BASE)              # oder hb.run(BASE, hist=hist)
    erg = hb.run(BASE, hist=hist, nur="H7")   # nur einzelne Hypothesen (auch nur=["H2", "H7"])
    erg = hb.run(BASE, hist=hist, nur="H9")   # Jockey-Bahnfaktor: Stabilität je Bahn (erg["h9_markt_Bahn"] usw.)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

import karte
import racecard as rc
import regel_backtest as rb

PECH = re.compile(r"enferm|g[êe]n[ée]|sans ses aises|manqu\w* de place|pas eu (?:de |d')?(?:passage|ouverture)|"
                  r"bouscul|coinc|n'a (?:pu|pas pu) (?:se )?d[ée]gager|tass[ée]|heurt|barr[ée]", re.I)
H1_TAGE, H2_TAGE, H2_KURZ = 60, 120, 35
MIN_AKTIV = 30                   # Variable im Logit erst ab so vielen Startern, auf die sie zutrifft


# --------------------------------------------------------------------------
# Bedingtes Logit je Rennen
# --------------------------------------------------------------------------
def clogit(df: pd.DataFrame, spalten: list[str], iter_max: int = 40) -> pd.DataFrame:
    """Bedingtes Logit (ein Sieger je Rennen). Rückgabe: Variable, Koeffizient, SE, z."""
    d = df.dropna(subset=["ln_p"]).copy()
    voll = d.groupby("race_id")["won"].transform("sum") == 1
    d = d[voll]
    zu_wenig = [c for c in spalten if int((d[c].fillna(0) != 0).sum()) < MIN_AKTIV]
    # (fast) konstant, z. B. ein Kennzeichen, das auf alle zutrifft: im bedingten Logit nicht schätzbar
    zu_wenig += [c for c in spalten if c not in zu_wenig
                 and int((d[c].fillna(0) != d[c].fillna(0).mode().iloc[0]).sum()) < MIN_AKTIV]
    spalten = [c for c in spalten if c not in zu_wenig]
    X = np.column_stack([d["ln_p"].to_numpy(float)] + [d[c].fillna(0).to_numpy(float) for c in spalten])
    y = d["won"].to_numpy(float)
    g = pd.factorize(d["race_id"])[0]
    b = np.zeros(X.shape[1])
    b[0] = 1.0
    for _ in range(iter_max):
        eta = X @ b
        eta -= pd.Series(eta).groupby(g).transform("max").to_numpy()
        e = np.exp(eta)
        p = e / np.bincount(g, weights=e)[g]
        grad = X.T @ (y - p)
        m = np.column_stack([np.bincount(g, weights=p * X[:, j]) for j in range(X.shape[1])])
        H = X.T @ (p[:, None] * X) - m.T @ m
        try:
            schritt = np.linalg.solve(H, grad)
        except np.linalg.LinAlgError:
            break
        b += schritt
        if np.abs(schritt).max() < 1e-7:
            break
    try:
        se = np.sqrt(np.diag(np.linalg.inv(H)))
    except np.linalg.LinAlgError:
        se = np.full(len(b), np.nan)
    namen = ["ln p_mkt (Markt)"] + spalten
    out = pd.DataFrame({"variable": namen, "koef": b.round(3), "se": se.round(3), "z": (b / se).round(1),
                        "n_aktiv": [len(d)] + [int((d[c].fillna(0) != 0).sum()) for c in spalten],
                        "rennen": d["race_id"].nunique()})
    if zu_wenig:                                       # zu wenige Fälle: nicht schätzen, nur nennen
        out = pd.concat([out, pd.DataFrame({"variable": zu_wenig, "n_aktiv": [int((d[c].fillna(0) != 0).sum())
                                                                              for c in zu_wenig]})], ignore_index=True)
    return out


def _z(s: pd.Series) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce")
    return (s - s.mean()) / s.std()


# --------------------------------------------------------------------------
# Merkmale
# --------------------------------------------------------------------------
def merkmale(hist: pd.DataFrame) -> pd.DataFrame:
    h = rb.lernen_testen(rb.merkmale(hist))
    h["ln_p"] = np.log(h["p_mkt"])
    h = h.sort_values(["date", "race_id", "saddle_no"]).reset_index(drop=True)
    gut = (h["finish_pos"] <= 3) | (h["rel_place"] >= 0.6)
    h["verlauf_plus"] = h["verlauf_pferd"].eq("gegen") & gut
    h["pech"] = h["comment"].astype("string").str.contains(PECH, na=False) if "comment" in h else False
    g = h.groupby("horse_id", sort=False)
    for c in ["verlauf_plus", "tracking", "ausgeritten", "fi_adj", "p_mkt", "odds_rank", "placed", "dist_group",
              "going_pmu", "valeur", "pech", "racetype"]:
        h[c + "_vor"] = g[c].shift() if c in h else np.nan
    return h


# --------------------------------------------------------------------------
# Hypothesen
# --------------------------------------------------------------------------
def h1(h: pd.DataFrame):
    basis = (h["tage"] <= H1_TAGE) & h["tracking_vor"].eq(True) & ~h["ausgeritten_vor"].eq(True)
    d = h[h["test"]].copy()
    b = basis[d.index]
    d["gegen_plus"] = (b & d["verlauf_plus_vor"].eq(True)).astype(float)
    d["mit_top3"] = (b & d["verlauf_pferd_vor"].eq("mit") & (d["finish_pos_vor"] <= 3)).astype(float)
    d["fi_adj_z"] = _z(d["fi_adj_vor"]).where(b, 0)
    d["pos_gain_z"] = _z(d["pos_gain_800_finish_vor"]).where(b, 0)
    pech = (h["tage"] <= H1_TAGE)[d.index] & d["pech_vor"].eq(True)
    d["nur_tracking"] = (d["gegen_plus"].astype(bool) & ~pech).astype(float)
    d["nur_kommentar"] = (pech & ~d["gegen_plus"].astype(bool)).astype(float)
    d["beides"] = (pech & d["gegen_plus"].astype(bool)).astype(float)
    gruppen = [("H1", "gegen den Verlauf, stark beendet (≤ 60 T)", d["gegen_plus"] == 1),
               ("H1", "Gegenprobe: mit dem Verlauf, Platz 1–3", d["mit_top3"] == 1),
               ("H1", "abgestuft: nur Tracking-Signal", d["nur_tracking"] == 1),
               ("H1", "abgestuft: nur Pech im Kommentar", d["nur_kommentar"] == 1),
               ("H1", "abgestuft: beides", d["beides"] == 1)]
    modelle = [("H1 Haupt", d, ["gegen_plus", "mit_top3", "fi_adj_z", "pos_gain_z"]),
               ("H1 abgestuft", d, ["nur_tracking", "nur_kommentar", "beides"])]
    return gruppen, modelle


def h2(h: pd.DataFrame):
    d = h.copy()
    da = (d["tage"] <= H2_TAGE) & d["p_mkt_vor"].notna()
    d["ln_p_vor"] = (np.log(d["p_mkt_vor"]) - np.log(d["p_mkt_vor"]).mean()).where(da, 0)
    d["vor_da"] = da.astype(float)
    fav_geschl = da & (d["odds_rank_vor"] <= 2) & d["placed_vor"].eq(0)
    ueberr = da & (d["odds_rank_vor"] >= 6) & d["won_vor"].eq(1)
    gleich = (d["tage"] <= H2_KURZ) & (d["dist_group"] == d["dist_group_vor"]) & (d["going_pmu"] == d["going_pmu_vor"])
    d["fav_geschlagen"], d["ueberraschung"] = fav_geschl.astype(float), ueberr.astype(float)
    d["gegen_plus"] = ((d["tage"] <= H1_TAGE) & d["verlauf_plus_vor"].eq(True)).astype(float)
    gruppen = [("H2", "zuletzt Favorit/2. Favorit, unplatziert", fav_geschl),
               ("H2", "… davon ≤ 35 T, gleiche Distanzgruppe und Boden", fav_geschl & gleich),
               ("H2", "… davon übrige", fav_geschl & ~gleich),
               ("H2", "Gegenprobe: Überraschungssieger (Quotenrang ≥ 6)", ueberr),
               ("H2", "… davon ≤ 35 T, gleiche Bedingungen", ueberr & gleich)]
    d["ln_p_vor_gleich"] = d["ln_p_vor"].where(gleich, 0)
    modelle = [("H2 Marktchance Vorrennen", d, ["ln_p_vor", "vor_da"]),
               ("H2 + kurz/gleich", d, ["ln_p_vor", "ln_p_vor_gleich", "vor_da"]),
               ("H2 Gruppen + H1", d, ["fav_geschlagen", "ueberraschung", "gegen_plus", "vor_da"])]
    return gruppen, modelle


def h3(h: pd.DataFrame):
    d = h[h["racetype"].eq("Handicap")].copy()
    sieg = d["won_vor"].eq(1) & d["racetype_vor"].eq("Handicap") & (d["tage"] <= H2_TAGE)
    erh = (d["valeur"] - d["valeur_vor"]).where(sieg)
    ueber = (d["arr_vor"] - d["valeur"]).where(sieg)          # Leistung im Siegrennen gegen die neue Marke
    d["sieg_vor"] = sieg.astype(float)
    d["erhoehung"] = erh.fillna(0)
    d["schon_drueber"] = (sieg & (ueber >= 0)).astype(float)
    d["dreijaehrig_sieg"] = (sieg & (d["age"] == 3)).astype(float)
    gruppen = [("H3a", "Handicap-Sieg zuletzt, Erhöhung 0–1,5", sieg & erh.between(0, 1.5)),
               ("H3a", "Handicap-Sieg zuletzt, Erhöhung 2–3,5", sieg & erh.between(2, 3.5)),
               ("H3a", "Handicap-Sieg zuletzt, Erhöhung ≥ 4", sieg & (erh >= 4)),
               ("H3b", "Erhöhung ≥ 2, im Siegrennen schon über neuer Marke (ARR)", sieg & (erh >= 2) & (ueber >= 0)),
               ("H3b", "Erhöhung ≥ 2, darunter", sieg & (erh >= 2) & (ueber < 0)),
               ("H3b", "Erhöhung ≥ 2, Dreijährige", sieg & (erh >= 2) & (d["age"] == 3)),
               ("H3b", "Erhöhung ≥ 2, Ältere", sieg & (erh >= 2) & (d["age"] > 3))]
    modelle = [("H3 Handicap", d, ["sieg_vor", "erhoehung", "schon_drueber", "dreijaehrig_sieg"])]
    return gruppen, modelle


def h4(h: pd.DataFrame):
    lern = h[~h["test"]]
    kal = rc.pace_kalibrierung(lern)
    d = h[h["test"]].copy()
    if not kal.get("coef"):
        return [], []
    c = kal["coef"]
    bek = d["stil_bekannt"] >= 0.6 * d["n_runners"]
    d["pace_diff"] = (c["a"] + c["front"] * d["n_front"].clip(upper=5) + c["field"] * (d["n_runners"] - rc.PACE_FELD_REF)).where(bek)
    bb = rc.bahn_bias(lern)
    ivf = [((bb["exakt"].get((k, m)) or bb["gruppe"].get((k, b2)) or {}).get("iv_front"))
           for k, m, b2 in zip(d["course_key"], d["distance_m"], d["dist_bucket"])]
    d["iv_front"] = pd.to_numeric(pd.Series(ivf, index=d.index), errors="coerce")
    front = (d["stil_vor"] <= rc.TEMPOMACHER) & bek
    d["fuehrend"] = front.astype(float)
    d["fuehrend_x_langsam"] = (-d["pace_diff"]).where(front, 0).fillna(0)
    d["fuehrend_x_ivfront"] = (d["iv_front"] - d["iv_front"].mean()).where(front, 0).fillna(0)
    lang, schnell = d["pace_diff"] <= -rc.PACE_SCHWELLE, d["pace_diff"] >= rc.PACE_SCHWELLE
    gruppen = [("H4", "führend · erwartet langsam", front & lang),
               ("H4", "führend · erwartet normal", front & ~lang & ~schnell),
               ("H4", "führend · erwartet schnell", front & schnell),
               ("H4", "führend · langsam · Bahn mit Frontvorteil (iv_front ≥ 1,3)", front & lang & (d["iv_front"] >= 1.3)),
               ("H4", "führend · einziger Tempomacher", front & (d["n_front"] == 1))]
    modelle = [("H4 Tempo × Stil", d, ["fuehrend", "fuehrend_x_langsam", "fuehrend_x_ivfront"])]
    return gruppen, modelle


def h5(h: pd.DataFrame, base: Path | None):
    """Presse-Konsens aus den gespeicherten Karten (vorwärts, ab dem ersten gespeicherten Tag): je Tag die blinde
    Claude-JSON, ohne sie (seit 11/2026 nicht mehr erzeugt) die Kartendaten racecard_JJJJMMTT_daten.json(.gz) – beide
    mit Rennart und TR/ARR/RTR-Rang; Prognose/Konsens aus den Kartendaten, ältere Tage aus der Marktdatei."""
    ordner = Path(base) / "racecards" if base else None
    claude = {f.name[9:17]: f for f in sorted(ordner.glob("racecard_*_claude.json"))} if ordner else {}
    karten = {t: q for t, q in karte.quellen(ordner).items() if t not in claude} if ordner else {}
    z = []
    for tag, quellen in sorted({**{t: [f] for t, f in claude.items()}, **karten}.items()):
        try:
            dd = karte.lesen_aus(quellen, tag)             # beste lesbare Quelle; kaputte .gz: nächste
        except karte.LESEFEHLER:
            continue
        f = quellen[0]
        fm = f.with_name(f"racecard_{tag}_markt.json")                  # seit dem blinden Ablauf: Prognose dort
        try:
            mk = json.loads(fm.read_text(encoding="utf-8")) if fm.exists() else {}
        except ValueError:
            mk = {}
        for rid, r in (dd.get("races") or {}).items():
            pm = {y.get("no"): y.get("prono") for y in ((mk.get("races") or {}).get(rid) or {}).get("runners") or []}
            for x in r.get("runners") or []:
                pr = x.get("prono") or pm.get(x.get("no")) or {}
                ranks = [(x.get("tr") or {}).get("rank"), (x.get("arr") or {}).get("rank"), (x.get("rtr") or {}).get("rank")]
                z.append({"race_id": rid, "saddle_no": x.get("no"), "konsens_pts": (pr.get("konsens") or {}).get("pts"),
                          "konsens_pos": (pr.get("konsens") or {}).get("pos"),
                          "objektiv_top": sum(1 for v in ranks if v is not None and v <= 2) >= 2,
                          "typ": r.get("type"), "starter": len(r.get("runners") or [])})
    if not z:
        return [], []
    k = pd.DataFrame(z)
    d = h.merge(k, on=["race_id", "saddle_no"], how="inner")
    if d.empty:
        return [], []
    pts = pd.to_numeric(d["konsens_pts"], errors="coerce").fillna(0)
    d["konsens"] = pts / pts.groupby(d["race_id"]).transform("max").replace(0, np.nan)
    d["konsens"] = d["konsens"].fillna(0)
    tag = d["race_id"].str[:8]
    gross = d["typ"].eq("Handicap") & (d["starter"] >= 14)
    preis = d["prize_eur"].where(gross)
    quinte = gross & (preis == preis.groupby(tag).transform("max"))
    d["konsens_x_quinte"] = d["konsens"].where(quinte, 0)
    kpos = pd.to_numeric(d["konsens_pos"], errors="coerce")
    gruppen = [("H5", "Konsens Platz 1", kpos == 1),
               ("H5", "Konsens Platz 1 · Quinté-Ersatz", (kpos == 1) & quinte),
               ("H5", "objektiv Top (≥ 2 Ratings Top 2), Konsens nicht Top 3", d["objektiv_top"] & ~(kpos <= 3))]
    modelle = [("H5 Konsens (vorwärts)", d, ["konsens", "konsens_x_quinte"])]
    return gruppen, modelle


def duell_merkmale(h: pd.DataFrame, maske: pd.Series | None = None, log_alle: int = 1000) -> pd.DataFrame:
    """Duell-Rangfolge wie auf der Race Card für jedes Rennen in `maske`, nur aus Läufen vor dem Renntag:
    direkte Duelle (DUELL_TAGE, ±DUELL_DIST_M, Boden innerhalb einer Stufe) und indirekte (INDIREKT_*), heutige
    Gewichte aus dem Rennen selbst -> duel_score (L), duel_rank, duel_of, duel_weight je Starter (Index wie h)."""
    h = h.sort_values("date", kind="stable")
    ziel = h[maske.reindex(h.index, fill_value=False)] if maske is not None else h
    # Grundlage der indirekten Duelle einmal für die ganze Historie (vordere Hälfte, kg je Länge), je Tag geschnitten
    basis = rc.indirekte_basis(h, rc.historie_beginn(h) + pd.Timedelta(days=rc.INDIREKT_TAGE)).sort_values("date", kind="stable")
    t_h, t_b = h["date"].to_numpy(), basis["date"].to_numpy()
    spalten = ["duel_score", "duel_rank", "duel_of", "duel_weight"]
    zeilen, n = [], 0
    for tag, rennen in ziel.groupby("date", sort=True):
        t = np.datetime64(tag)
        vorher = h.iloc[np.searchsorted(t_h, np.datetime64(tag - pd.Timedelta(days=rc.DUELL_TAGE))):np.searchsorted(t_h, t)]
        b = basis.iloc[np.searchsorted(t_b, np.datetime64(tag - pd.Timedelta(days=rc.INDIREKT_TAGE))):np.searchsorted(t_b, t)]
        for _, feld in rennen.groupby("race_id"):
            n += 1
            if log_alle and n % log_alle == 0:
                print(f"  Duelle: {n:,} Rennen …")
            gew = {z["horse_id"]: {"weight": rc._num(z["weight_kg"], 1), "no": int(z["saddle_no"])}
                   for _, z in feld.iterrows() if pd.notna(z["saddle_no"])}
            if len(gew) < 2:
                continue
            dist, going = feld["distance_m"].iloc[0], feld["going"].iloc[0] if "going" in feld else None
            gb = rc.going_klasse(going)
            treffen = vorher[vorher["horse_id"].isin(set(gew))]
            if pd.notna(dist) and len(treffen):
                treffen = treffen[(treffen["distance_m"] - dist).abs() <= rc.DUELL_DIST_M]
            if rc.DUELL_BODEN and len(treffen):
                treffen = treffen[np.array([rc._boden_nah(x, gb) for x in treffen["going_pmu"]], dtype=bool)]
            duell_rennen = {k: g for k, g in treffen.groupby("race_id") if g["horse_id"].nunique() >= 2}
            indirekt = rc._indirekte_duelle(b, gew, going, dist, tag)
            starters = []
            for hid, w in gew.items():
                eigen = treffen[(treffen["horse_id"] == hid) & treffen["race_id"].isin(set(duell_rennen))]
                starters.append({"no": w["no"], "nr": False, "hid": hid, "indirect": indirekt.get(hid),
                                 "duels": rc._duelle(eigen, duell_rennen, gew, hid) if len(eigen) else []})
            rc.duell_rangfolge(starters, tag)
            idx = dict(zip(feld["horse_id"], feld.index))
            for x in starters:
                d = x["duel_rank"]
                if d:
                    zeilen.append((idx[x["hid"]], d["score_l"], d["rank"], d["of"], d["weight"]))
    out = pd.DataFrame(zeilen, columns=["_i"] + spalten).set_index("_i") if zeilen else pd.DataFrame(columns=spalten)
    return out.reindex(ziel.index)


def h6(h: pd.DataFrame):
    """Duell-Rangfolge: Zusatzeffekt des Duell-Werts (Längen gegenüber dem Ø der Pferde mit Duellen) und des
    Duell-Rangs 1 bei gegebenem Markt; nur Rennen mit mindestens drei verbundenen Pferden."""
    print("H6: Duell-Rangfolge je Testrennen nachrechnen …")
    d = h[h["test"]].copy()
    d = d.join(duell_merkmale(h, h["test"]))
    da = d["duel_rank"].notna() & (d["duel_of"] >= 3)
    d["duell_da"] = da.astype(float)
    d["duell_score"] = d["duel_score"].where(da, 0).fillna(0)
    d["duell_score_sicher"] = d["duell_score"].where(d["duel_weight"] >= 1, 0).fillna(0)
    d["duell_erster"] = (da & (d["duel_rank"] == 1)).astype(float)
    gruppen = [("H6", "Duell-Rang 1 (≥ 3 verbundene Pferde)", d["duell_erster"] == 1),
               ("H6", "… davon Gewicht ≥ 1", (d["duell_erster"] == 1) & (d["duel_weight"] >= 1)),
               ("H6", "Duell-Rang letzter (≥ 3)", da & (d["duel_rank"] == d["duel_of"])),
               ("H6", "Duell-Wert ≥ +2 L", da & (d["duel_score"] >= 2)),
               ("H6", "Duell-Wert ≤ −2 L", da & (d["duel_score"] <= -2))]
    modelle = [("H6 Duell-Rangfolge", d, ["duell_score", "duell_score_sicher", "duell_erster", "duell_da"])]
    return gruppen, modelle


# --------------------------------------------------------------------------
# H7 Form gegen die Quotenerwartung (Variante B: z-Wert, Variante C: Perzentil unter dem Markt)
# --------------------------------------------------------------------------
H7_P_BINS = 20                   # Klassen der Marktchance (Quantile auf dem Lernteil)
H7_FELD = [1, 7, 11, 15, 99]     # Feldgrößen-Gruppen: ≤ 7, 8–11, 12–15, ≥ 16
H7_MIN = 200                     # Zelle Marktchance × Feldgröße erst ab so vielen Läufen, sonst nur Marktchance
H7_TAGE = 365                    # Vorläufe höchstens so alt
H7_FORM = 5                      # Schnitt über die letzten 5 Läufe
H7_ZG_N, H7_ZG_HALB = 10, 90     # zeitgewichtet: bis zu 10 Läufe, Gewicht 0,5^(Tage ÷ 90)
H7_NIVEAU = [(0.25, 1.01, "Favorit damals (p ≥ 25 %)"), (0.08, 0.25, "Mitte damals (8–25 %)"),
             (0.0, 0.08, "Außenseiter damals (< 8 %)")]
H7_Z_KL = [(-np.inf, -1.5, "z ≤ −1,5"), (-1.5, -0.5, "z −1,5…−0,5"), (-0.5, 0.5, "z −0,5…+0,5"),
           (0.5, 1.5, "z +0,5…+1,5"), (1.5, np.inf, "z ≥ +1,5")]


def markt_erwartung(h: pd.DataFrame, lern: pd.Series) -> pd.DataFrame:
    """Je Lauf: wie gut das Ergebnis gegen die Erwartung des damaligen Markts war.

    Pos+ = (Starter − Platz) / (Starter − 1), nicht im Ziel = 0 (wie power_modell.ziel).
    ue_lin = Pos+ − (1 − Quotenrang relativ)    – die bisherige lineare Fassung (form5_ue)
    ue_z   = (Pos+ − E[Pos+]) / SD[Pos+]        – Variante B
    pit    = P(Pos+ < x) + ½ P(Pos+ = x)        – Variante C (0,5 = wie erwartet; gleichverteilt, wenn der Markt stimmt)
    E, SD und die Verteilung je Zelle Marktchance (Quantilklassen) × Feldgröße, nur aus den Lern-Läufen; Zellen mit
    weniger als H7_MIN Läufen nehmen die Werte der Marktchance-Klasse allein."""
    n = pd.to_numeric(h["n_runners"], errors="coerce")
    rp = pd.to_numeric(h["rel_place"], errors="coerce").fillna(0.0).where(n > 1)
    p = pd.to_numeric(h["p_mkt"], errors="coerce")
    ok = rp.notna() & (p > 0)
    rang = p.where(ok).groupby(h["race_id"]).rank(ascending=False, method="average")
    m = ok.groupby(h["race_id"]).transform("sum")
    ue_lin = rp - (1 - ((rang - 1) / (m - 1)).where(m > 1))

    lp = np.log(p.where(ok))
    l_ok = ok & lern.reindex(h.index, fill_value=False)
    kanten = np.unique(np.quantile(lp[l_ok], np.linspace(0, 1, H7_P_BINS + 1)[1:-1])) if l_ok.any() else np.array([])
    pb = pd.Series(np.digitize(lp.fillna(0), kanten), index=h.index)
    fg = pd.Series(np.digitize(n.fillna(0), H7_FELD[1:-1], right=True), index=h.index)
    zelle = pb * 10 + fg

    def tabelle(schluessel):
        vert = {k: np.sort(v.to_numpy()) for k, v in rp[l_ok].groupby(schluessel[l_ok])}
        return {k: v for k, v in vert.items() if len(v) >= (H7_MIN if schluessel is zelle else 2)}
    t_zelle, t_pb = tabelle(zelle), tabelle(pb)
    ue_z, pit = pd.Series(np.nan, index=h.index), pd.Series(np.nan, index=h.index)
    for z, idx in h.index[ok].groupby(zelle[ok].to_numpy()).items():
        v = t_zelle.get(z)
        v = v if v is not None else t_pb.get(z // 10)
        if v is None:
            continue
        x = rp.loc[idx].to_numpy()
        sd = v.std()
        ue_z.loc[idx] = (x - v.mean()) / sd if sd > 0 else np.nan
        pit.loc[idx] = (np.searchsorted(v, x, "left") + np.searchsorted(v, x, "right")) / (2 * len(v))
    return pd.DataFrame({"pos_plus": rp, "ue_lin": ue_lin.where(ok), "ue_z": ue_z, "pit": pit})


def h7_merkmale(h: pd.DataFrame) -> pd.DataFrame:
    """Merkmale aus den Vorläufen (nur Läufe vor dem Renntag, höchstens H7_TAGE alt)."""
    me = markt_erwartung(h, ~h["test"])
    h = h.drop(columns=me.columns, errors="ignore").join(me)
    h = h.sort_values(["date", "race_id", "saddle_no"])
    g = h.groupby("horse_id", sort=False)
    vor = {k: {c: g[c].shift(k) for c in ["date", "ue_z", "pit", "ue_lin", "p_mkt"]} for k in range(1, H7_ZG_N + 1)}
    for k in vor:
        alt = (h["date"] - vor[k]["date"]).dt.days
        frisch = alt <= H7_TAGE
        for c in ["ue_z", "pit", "ue_lin", "p_mkt"]:
            vor[k][c] = vor[k][c].where(frisch)
        vor[k]["w"] = (0.5 ** (alt / H7_ZG_HALB)).where(frisch & vor[k]["ue_z"].notna())
    out = pd.DataFrame(index=h.index)
    for c in ["ue_z", "pit", "ue_lin", "p_mkt"]:
        out[c + "_vor"] = vor[1][c]
    z5 = pd.concat([vor[k]["ue_z"] for k in range(1, H7_FORM + 1)], axis=1)
    out["ue_z_5"] = z5.mean(axis=1)
    out["ue_z_plus5"] = z5.clip(lower=0).mean(axis=1)
    out["ue_z_minus5"] = z5.clip(upper=0).mean(axis=1)
    out["ue_z_abs5"] = z5.abs().mean(axis=1)
    out["ue_z_n5"] = z5.notna().sum(axis=1)
    zs = sum(vor[k]["ue_z"].fillna(0) * vor[k]["w"].fillna(0) for k in vor)
    ws = sum(vor[k]["w"].fillna(0) for k in vor)
    out["ue_z_zg"] = (zs / (ws + 1)).where(ws > 0)        # zum Ausgangswert 0 geschrumpft wie mit einem heutigen Lauf
    return out


def h7(h: pd.DataFrame):
    """Form gegen die Quotenerwartung: z-Wert (B) und Perzentil (C) des Vorlaufs und der letzten Läufe gegen den Sieg
    im nächsten Lauf; Klassen je Niveau des Vorlaufs (Favorit/Mitte/Außenseiter) beantworten, ob dieselbe Abweichung
    beim Favoriten so viel wert ist wie in der Feldmitte."""
    m7 = h7_merkmale(h)
    d = h.drop(columns=m7.columns, errors="ignore").join(m7)          # eigene Fassung (z. B. p_mkt_vor ≤ 365 T) gilt
    d = d[d["test"]].copy()
    da = d["ue_z_vor"].notna()
    d["vor_da"], d["form_da"] = da.astype(float), d["ue_z_5"].notna().astype(float)
    z = d["ue_z_vor"]
    d["ue_z"], d["ue_z_q"] = z.fillna(0), (z ** 2 - 1).where(da, 0)          # quadratisch: U-Form
    d["ue_lin"] = d["ue_lin_vor"].fillna(0)
    d["pit_c"] = (d["pit_vor"] - 0.5).fillna(0)
    d["pit_abs"] = (2 * (d["pit_vor"] - 0.5).abs() - 0.5).where(da & d["pit_vor"].notna(), 0)  # 0 = Zufall
    for c in ["ue_z_5", "ue_z_plus5", "ue_z_minus5", "ue_z_zg"]:
        d[c] = d[c].fillna(0)
    d["ue_z_abs5"] = (d["ue_z_abs5"] - 0.8).fillna(0)                     # ≈ Ø |z| bei Zufall (√(2/π))
    gruppen, niveau = [], {}
    for lo, hi, name in H7_NIVEAU:
        niveau[name] = da & d["p_mkt_vor"].ge(lo) & d["p_mkt_vor"].lt(hi)
        d["ue_z_x_" + name.split()[0].lower()] = z.where(niveau[name], 0).fillna(0)
    for lo, hi, kl in H7_Z_KL:
        gruppen.append(("H7B", f"Vorlauf {kl}", da & z.gt(lo) & z.le(hi)))
    for name, m in niveau.items():
        for lo, hi, kl in H7_Z_KL:
            gruppen.append(("H7B", f"{name} · {kl}", m & z.gt(lo) & z.le(hi)))
    for k in range(5):
        lo, hi = k / 5, (k + 1) / 5
        gruppen.append(("H7C", f"Vorlauf Perzentil {lo:.1f}–{hi:.1f}", d["pit_vor"].ge(lo) & (d["pit_vor"].lt(hi) | (k == 4))))
    gruppen += [("H7B", "letzte 5: Ø z ≥ +0,5 (mind. 3 Läufe)", (d["ue_z_n5"] >= 3) & (d["ue_z_5"] >= 0.5)),
                ("H7B", "letzte 5: Ø z ≤ −0,5 (mind. 3 Läufe)", (d["ue_z_n5"] >= 3) & (d["ue_z_5"] <= -0.5)),
                ("H7B", "letzte 5: unberechenbar (Ø |z| ≥ 1,2, mind. 3)", (d["ue_z_n5"] >= 3) & (d["ue_z_abs5"] >= 0.4))]
    x_niv = [c for c in d if c.startswith("ue_z_x_")]
    # Kennzeichen „Vorlauf da“ nur, wenn es auch Starter ohne gibt (sonst im bedingten Logit nicht schätzbar)
    vd = ["vor_da"] if int((d["vor_da"] == 0).sum()) >= MIN_AKTIV else []
    fd = ["form_da"] if int((d["form_da"] == 0).sum()) >= MIN_AKTIV else []
    modelle = [("H7 linear (bisher, Quotenrang)", d, ["ue_lin"] + vd),
               ("H7B z Vorlauf + U-Form", d, ["ue_z", "ue_z_q"] + vd),
               ("H7B z Vorlauf je Niveau", d, x_niv + vd),
               ("H7B letzte 5: plus/minus", d, ["ue_z_plus5", "ue_z_minus5"] + fd),
               ("H7B letzte 5: Ø und Streuung", d, ["ue_z_5", "ue_z_abs5"] + fd),
               ("H7B zeitgewichtet", d, ["ue_z_zg"] + fd),
               ("H7C Perzentil Vorlauf + U-Form", d, ["pit_c", "pit_abs"] + vd)]
    return gruppen, modelle


# --------------------------------------------------------------------------
# H8 Jockey kennt das Pferd: Anzahl gemeinsamer Ritte, Bilanz des Paars, Rückkehr des früheren Reiters
# --------------------------------------------------------------------------
H8_SCHRUMPF = 2                  # Paar-Bilanz zum Ausgangswert 0 geschrumpft wie mit so vielen Läufen mehr


def h8_merkmale(h: pd.DataFrame) -> pd.DataFrame:
    """Je Lauf aus den früheren Läufen des Pferdes (nur Tage davor):
    ritte_paar  – so oft hat der heutige Jockey das Pferd schon geritten
    wechsel     – anderer Jockey als im letzten Lauf (leer ohne Vorlauf oder ohne Jockey)
    rueckkehr   – Wechsel, aber der Jockey hat das Pferd früher schon geritten
    sieg_paar   – der heutige Jockey hat mit dem Pferd schon gewonnen
    paar_ue     – Ø z-Wert gegen den Markt (H7, Variante B) in den Läufen mit diesem Jockey, geschrumpft
    paar_ue_rel – paar_ue minus Ø z-Wert des Pferdes mit anderen Jockeys (beide geschrumpft; nur wenn es beide gibt)"""
    me = markt_erwartung(h, ~h["test"])
    d = h[["date", "horse_id", "jockey_key", "won"]].join(me[["ue_z"]])
    d = d.sort_values(["horse_id", "date"], kind="stable")
    out = {c: np.full(len(d), np.nan) for c in ["ritte_paar", "wechsel", "rueckkehr", "sieg_paar", "paar_ue", "paar_ue_rel"]}
    hid, tag = d["horse_id"].astype(str).to_numpy(), d["date"].to_numpy()
    jk = d["jockey_key"].astype("string").fillna("").to_numpy(dtype=object)
    won = pd.to_numeric(d["won"], errors="coerce").fillna(0).to_numpy()
    uz = d["ue_z"].to_numpy(dtype=float)
    grenzen = np.flatnonzero(np.r_[True, hid[1:] != hid[:-1], True])
    for a, e in zip(grenzen[:-1], grenzen[1:]):
        n_, s_, w_ = {}, {}, {}                     # je Jockey: Ritte, Summe z (mit z), Anzahl z; Siege
        sz_ges, nz_ges, letzter = 0.0, 0, None
        i = a
        while i < e:
            j = i
            while j < e and tag[j] == tag[i]:          # Läufe desselben Tags sehen einander nicht
                j += 1
            for k in range(i, j):
                if not jk[k]:
                    continue
                r = n_.get(jk[k], 0)
                out["ritte_paar"][k] = r
                out["sieg_paar"][k] = float(w_.get(jk[k], 0) > 0)
                if letzter is not None:
                    out["wechsel"][k] = float(jk[k] != letzter)
                    out["rueckkehr"][k] = float(jk[k] != letzter and r > 0)
                sz, nz = s_.get(jk[k], (0.0, 0))
                if nz:
                    out["paar_ue"][k] = sz / (nz + H8_SCHRUMPF)
                    no, so = nz_ges - nz, sz_ges - sz
                    if no:
                        out["paar_ue_rel"][k] = sz / (nz + H8_SCHRUMPF) - so / (no + H8_SCHRUMPF)
            for k in range(i, j):
                if jk[k]:
                    n_[jk[k]] = n_.get(jk[k], 0) + 1
                    w_[jk[k]] = w_.get(jk[k], 0) + won[k]
                    if np.isfinite(uz[k]):
                        sz, nz = s_.get(jk[k], (0.0, 0))
                        s_[jk[k]] = (sz + uz[k], nz + 1)
                        sz_ges, nz_ges = sz_ges + uz[k], nz_ges + 1
                    letzter = jk[k]
            i = j
    return pd.DataFrame(out, index=d.index).reindex(h.index)


def h8(h: pd.DataFrame):
    """Jockey kennt das Pferd: Stammreiter, neuer Reiter, Rückkehr (auch eines Sieg-Jockeys), Zahl der gemeinsamen
    Ritte und die Bilanz des Paars gegen die Markterwartung – jeweils bei gegebener Endquote."""
    m8 = h8_merkmale(h)
    d = h.drop(columns=m8.columns, errors="ignore").join(m8)
    d = d[d["test"]].copy()
    vor = d["wechsel"].notna()
    stamm, neu = vor & d["wechsel"].eq(0), vor & d["wechsel"].eq(1) & d["ritte_paar"].eq(0)
    rueck = vor & d["rueckkehr"].eq(1)
    rueck_sieg = rueck & d["sieg_paar"].eq(1)
    r = d["ritte_paar"]
    d["vor_da"] = vor.astype(float)
    d["neu"], d["rueck"] = neu.astype(float), rueck.astype(float)
    d["rueck_sieger"], d["rueck_sonst"] = rueck_sieg.astype(float), (rueck & ~rueck_sieg).astype(float)
    d["ln_ritte"] = np.log1p(r).where(vor, 0).fillna(0)
    d["kennt"] = (vor & r.gt(0)).astype(float)
    d["sieg_paar_x"] = (vor & d["sieg_paar"].eq(1)).astype(float)
    d["paar_ue_x"] = d["paar_ue"].where(vor, 0).fillna(0)
    d["paar_ue_rel_x"] = d["paar_ue_rel"].where(vor, 0).fillna(0)
    d["paar_rel_da"] = (vor & d["paar_ue_rel"].notna()).astype(float)
    vd = ["vor_da"] if int((d["vor_da"] == 0).sum()) >= MIN_AKTIV else []
    gruppen = [("H8", "gleicher Jockey wie zuletzt", stamm),
               ("H8", "… davon 1 Ritt zusammen", stamm & r.eq(1)),
               ("H8", "… davon 2–4 Ritte", stamm & r.between(2, 4)),
               ("H8", "… davon ≥ 5 Ritte", stamm & r.ge(5)),
               ("H8", "Wechsel: Jockey kennt das Pferd nicht", neu),
               ("H8", "Wechsel: Rückkehr eines früheren Reiters", rueck),
               ("H8", "… davon hat mit dem Pferd gewonnen", rueck_sieg),
               ("H8", "… davon ohne Sieg mit dem Pferd", rueck & ~rueck_sieg),
               ("H8", "Paar über Markterwartung (Ø z ≥ +0,3, ≥ 2 Ritte)", vor & r.ge(2) & d["paar_ue"].ge(0.3)),
               ("H8", "Paar unter Markterwartung (Ø z ≤ −0,3, ≥ 2 Ritte)", vor & r.ge(2) & d["paar_ue"].le(-0.3)),
               ("H8", "mit diesem Jockey besser als mit anderen (Δz ≥ +0,3)", vor & d["paar_ue_rel"].ge(0.3)),
               ("H8", "mit diesem Jockey schlechter als mit anderen (Δz ≤ −0,3)", vor & d["paar_ue_rel"].le(-0.3))]
    modelle = [("H8 neu / Rückkehr (gegen Stammreiter)", d, ["neu", "rueck"] + vd),
               ("H8 Rückkehr mit / ohne Sieg", d, ["neu", "rueck_sieger", "rueck_sonst"] + vd),
               ("H8 Zahl der Ritte", d, ["kennt", "ln_ritte"] + vd),
               ("H8 Paar-Bilanz (z gegen Markt)", d, ["paar_ue_x", "sieg_paar_x", "kennt"] + vd),
               ("H8 Paar gegen andere Jockeys", d, ["paar_ue_rel_x", "paar_rel_da"] + vd)]
    return gruppen, modelle


# --------------------------------------------------------------------------
# H9 Jockey-Bahnfaktor: Zählt das Können des Jockeys auf manchen Bahnen mehr als auf anderen – und ist das stabil?
# --------------------------------------------------------------------------
H9_FENSTER = 365                 # Jockey-Können aus den Ritten dieser vielen Tage davor (Tage davor, nie derselbe Tag)
H9_K = 30                        # Jockey-Können zum Ausgangswert geschrumpft wie mit so vielen Ritten mehr
H9_MIN = 300                     # Gruppe erst ab so vielen Ritten (mit Jockey-Wert und Ergebnis) je Hälfte
H9_GRUPPEN = {"Bahn": ["course_key"], "Bahn × Belag": ["course_key", "psf"], "Boden": ["going_pmu"],
              "Distanzgruppe": ["dist_group"], "Feldgröße": ["feld_klasse"], "Rennart": ["racetype"]}
H9_VARIANTEN = {"markt": ("x_markt", "y_markt"), "roh": ("x_roh", "y_roh")}


def _jockey_fenster(datum: pd.Series, jockey: pd.Series, y: pd.Series, tage: int, k: float, prior: float) -> np.ndarray:
    """Je Ritt: Ø y der Ritte desselben Jockeys in den `tage` Tagen davor (ohne denselben Tag), zum `prior` geschrumpft
    wie mit k Ritten mehr. Ohne Jockey NaN; Jockey ohne Vorritte = prior."""
    ok = jockey.notna() & y.notna() & datum.notna()
    tag = (datum - pd.Timestamp("2000-01-01")).dt.days
    d = pd.DataFrame({"j": jockey[ok].astype(str), "t": tag[ok], "y": y[ok].astype(float)})
    je_tag = d.groupby(["j", "t"])["y"].agg(["sum", "count"]).reset_index()
    werte = {}
    for j, g in je_tag.groupby("j", sort=False):
        werte[j] = (g["t"].to_numpy(), np.r_[0.0, np.cumsum(g["sum"].to_numpy())],
                    np.r_[0, np.cumsum(g["count"].to_numpy())])
    out = np.full(len(jockey), np.nan)
    jj, tt = jockey.astype("string").to_numpy(dtype=object), tag.to_numpy()
    for i in np.flatnonzero(jockey.notna().to_numpy() & datum.notna().to_numpy()):
        w = werte.get(str(jj[i]))
        if w is None:
            out[i] = prior
            continue
        t, S, C = w
        hi, lo = np.searchsorted(t, tt[i], "left"), np.searchsorted(t, tt[i] - tage, "left")   # Tage [t − tage, t)
        out[i] = (S[hi] - S[lo] + k * prior) / (C[hi] - C[lo] + k)
    return out


def h9_merkmale(h: pd.DataFrame) -> pd.DataFrame:
    """Je Ritt, x = Jockey-Können vor dem Renntag (relativ zum Feld), y = Ergebnis heute:
    markt – x: Ø z-Wert gegen den Markt (H7 B) der Ritte des Jockeys in 365 Tagen, geschrumpft; y: z-Wert heute.
            Beide sind von der Pferdequalität bereinigt (Top-Jockeys reiten die besseren Pferde – das steckt in der
            Quote). Die Steigung misst, wie weit Jockey-Können hier über das hinaus wirkt, was der Markt schon einpreist.
    roh   – x: Ø Pos+ des Jockeys in 365 Tagen, geschrumpft; y: Pos+ heute. Mit Pferdequalität vermischt – nur zum
            Vergleich (auch eine stabile Steigung kann hier allein daher kommen, wer wo die Favoriten reitet).
    x ist je Rennen auf den Feldschnitt zentriert; y je Rennen ebenso (in der Steigung)."""
    me = markt_erwartung(h, ~h["test"] if "test" in h else pd.Series(True, index=h.index))
    jk = h["jockey_key"].where(h["jockey_key"].astype("string").str.len() > 0) if "jockey_key" in h else pd.Series(pd.NA, index=h.index)
    out = pd.DataFrame(index=h.index)
    out["y_markt"], out["y_roh"] = me["ue_z"], me["pos_plus"]
    for name, y, prior in (("x_markt", me["ue_z"], 0.0), ("x_roh", me["pos_plus"], 0.5)):
        x = pd.Series(_jockey_fenster(h["date"], jk, y, H9_FENSTER, H9_K, prior), index=h.index)
        out[name] = x - x.groupby(h["race_id"]).transform("mean")
    out["jockey_da"] = jk.notna()
    return out


def _steigung(d: pd.DataFrame, x: str, y: str) -> dict:
    """Steigung von y auf x innerhalb der Rennen (beide je Rennen zentriert), mit Standardfehler."""
    d = d[[x, y, "race_id"]].dropna()
    if len(d) < 3:
        return {"n": len(d), "b": np.nan, "se": np.nan}
    xc = d[x] - d.groupby("race_id")[x].transform("mean")
    yc = d[y] - d.groupby("race_id")[y].transform("mean")
    sxx = float((xc ** 2).sum())
    if sxx <= 0:
        return {"n": len(d), "b": np.nan, "se": np.nan}
    b = float((xc * yc).sum()) / sxx
    fg = len(d) - d["race_id"].nunique() - 1
    s2 = float(((yc - b * xc) ** 2).sum()) / fg if fg > 0 else np.nan
    return {"n": len(d), "b": b, "se": np.sqrt(s2 / sxx)}


def _heterogenitaet(b: np.ndarray, se: np.ndarray) -> dict:
    """DerSimonian-Laird: Ø Steigung, wahre Streuung τ zwischen den Gruppen, Q-Test, I² (Anteil echter Unterschiede)."""
    from scipy import stats
    ok = np.isfinite(b) & np.isfinite(se) & (se > 0)
    b, se = b[ok], se[ok]
    k = len(b)
    if k < 2:
        return {"gruppen": k, "b_schnitt": np.nan, "tau": np.nan, "Q": np.nan, "p": np.nan, "I2": np.nan}
    w = 1 / se ** 2
    bq = float((w * b).sum() / w.sum())
    Q = float((w * (b - bq) ** 2).sum())
    tau2 = max(0.0, (Q - (k - 1)) / (w.sum() - (w ** 2).sum() / w.sum()))
    return {"gruppen": k, "b_schnitt": bq, "tau": np.sqrt(tau2), "Q": Q, "p": float(stats.chi2.sf(Q, k - 1)),
            "I2": max(0.0, (Q - (k - 1)) / Q) if Q > 0 else 0.0}


def jockey_faktor(d: pd.DataFrame, schluessel: list[str], x: str, y: str, min_n: int | None = None) -> tuple[pd.DataFrame, dict]:
    """Steigung je Gruppe (ganz und je Hälfte) und die Stabilitäts-Kennzahlen.

    Hälften: „zeit“ = erste gegen zweite Hälfte der Renntage (zählt für die Vorhersage), „woche“ = gerade gegen
    ungerade Kalenderwoche (gleicher Zeitraum, misst reines Rauschen). Gruppen nur, wenn beide Hälften beider Teilungen
    mindestens min_n Ritte haben.
    Kennzahlen: r_zeit / r_woche = Korrelation der Gruppen-Steigungen zwischen den Hälften (≈ 0 = Rauschen),
    tau = wahre Streuung der Steigung zwischen den Gruppen, I² = Anteil echter Unterschiede an der Streuung, p (Q-Test).
    b_eb = Steigung zum Schnitt geschrumpft (empirischer Bayes) – so ginge der Faktor ins Modell."""
    min_n = H9_MIN if min_n is None else min_n
    d = d.dropna(subset=[x, y] + schluessel)
    tage = np.sort(d["date"].unique())
    if not len(tage):
        return pd.DataFrame(), {}
    mitte = tage[len(tage) // 2]
    teil = {"zeit": d["date"] < mitte, "woche": d["date"].dt.isocalendar().week.astype(int) % 2 == 0}
    zeilen = []
    for k, g in d.groupby(schluessel, sort=False):
        z = {"gruppe": " · ".join(map(str, k if isinstance(k, tuple) else (k,))), **_steigung(g, x, y)}
        genug = True
        for tn, m in teil.items():
            for s_, mm in (("1", m.loc[g.index]), ("2", ~m.loc[g.index])):
                r = _steigung(g[mm], x, y)
                z[f"b_{tn}{s_}"], z[f"se_{tn}{s_}"] = r["b"], r["se"]
                genug &= r["n"] >= min_n
        if genug:
            zeilen.append(z)
    t = pd.DataFrame(zeilen)
    if t.empty:
        return t, {"gruppen": 0}
    het = _heterogenitaet(t["b"].to_numpy(), t["se"].to_numpy())
    tau2 = het["tau"] ** 2 if np.isfinite(het["tau"]) else 0.0
    t["b_eb"] = het["b_schnitt"] + tau2 / (tau2 + t["se"] ** 2) * (t["b"] - het["b_schnitt"])
    kz = dict(het)
    for tn in teil:
        a, b = t[f"b_{tn}1"], t[f"b_{tn}2"]
        ok = a.notna() & b.notna()
        kz[f"r_{tn}"] = float(np.corrcoef(a[ok], b[ok])[0, 1]) if ok.sum() >= 3 else np.nan
        kz[f"rho_{tn}"] = float(a[ok].rank().corr(b[ok].rank())) if ok.sum() >= 3 else np.nan
        # erwartete Korrelation, wenn nur τ echt ist: τ² / (τ² + Ø se²) je Hälfte – zum Vergleich mit r
        se2 = ((t[f"se_{tn}1"] ** 2 + t[f"se_{tn}2"] ** 2) / 2)[ok].mean()
        kz[f"r_erwartet_{tn}"] = tau2 / (tau2 + se2) if se2 > 0 else np.nan
    return t.sort_values("b", ascending=False).reset_index(drop=True), kz


def h9(h: pd.DataFrame):
    """Jockey-Bahnfaktor: Stabilität der Jockey-Steigung je Bahn (und je Boden, Distanz, Feldgröße, Rennart) über zwei
    Hälften, dazu ein Test außerhalb der Stichprobe: Steigung je Bahn aus dem Lernteil (geschrumpft), im Testteil
    jockey × Bahnfaktor im bedingten Logit neben dem Markt (koef > 0 = auf jockeyabhängigen Bahnen zählt guter
    Jockey mehr, als der Markt annimmt)."""
    m9 = h9_merkmale(h)
    d = h.drop(columns=m9.columns, errors="ignore").join(m9)
    if "psf" not in d:
        d["psf"] = d["going_pmu"].eq("PSF")
    if "feld_klasse" not in d:
        d["feld_klasse"] = d["n_runners"].map(rc.feld_klasse)
    zus, tabellen = [], {}
    for var, (x, y) in H9_VARIANTEN.items():
        for gname, schl in H9_GRUPPEN.items():
            if not all(c in d for c in schl):
                continue
            t, kz = jockey_faktor(d, schl, x, y)
            zus.append({"variante": var, "gruppierung": gname, **kz})
            tabellen[f"h9_{var}_{gname}"] = t
    zf = pd.DataFrame(zus)
    with pd.option_context("display.width", 220, "display.max_rows", 200, "display.float_format", "{:.3f}".format):
        print("\nH9 Stabilität der Jockey-Steigung (r_zeit/r_woche: Korrelation der Gruppen-Steigungen zwischen den "
              "Hälften; r_erwartet: so hoch, wenn τ echt ist; I² Anteil echter Unterschiede)")
        print(zf.to_string(index=False))
        for var in H9_VARIANTEN:
            t = tabellen.get(f"h9_{var}_Bahn")
            if t is not None and len(t):
                print(f"\nH9 je Bahn ({var}), höchste und niedrigste Steigung:")
                sp = ["gruppe", "n", "b", "se", "b_eb", "b_zeit1", "b_zeit2", "b_woche1", "b_woche2"]
                print(pd.concat([t.head(10), t.tail(10)]).drop_duplicates("gruppe")[sp].to_string(index=False))
    tabellen["h9_zusammenfassung"] = zf

    # Test außerhalb der Stichprobe: Bahnfaktor nur aus dem Lernteil, angewandt auf den Testteil
    lern, test = d[~d["test"]], d[d["test"]].copy()
    tl, kl = jockey_faktor(lern, ["course_key"], "x_markt", "y_markt", min_n=H9_MIN // 2)
    fak = dict(zip(tl["gruppe"], tl["b_eb"])) if len(tl) else {}
    bq = kl.get("b_schnitt", np.nan)
    test["bahn_jockey"] = test["course_key"].astype(str).map(fak)
    test["jk"] = test["x_markt"].fillna(0)
    test["jk_x_bahn"] = (test["jk"] * (test["bahn_jockey"] - bq)).fillna(0)       # Abweichung vom Schnitt der Bahnen
    hoch = test["bahn_jockey"] >= test["bahn_jockey"].quantile(0.75) if test["bahn_jockey"].notna().any() else test["jk"] > 1e9
    tief = test["bahn_jockey"] <= test["bahn_jockey"].quantile(0.25) if test["bahn_jockey"].notna().any() else test["jk"] > 1e9
    gut = test["x_markt"] >= test["x_markt"].quantile(0.8)
    gruppen = [("H9", "bester Jockey-Fünftel, Bahn mit hohem Jockey-Faktor (oberes Viertel)", gut & hoch),
               ("H9", "bester Jockey-Fünftel, Bahn mit niedrigem Jockey-Faktor (unteres Viertel)", gut & tief),
               ("H9", "bester Jockey-Fünftel, alle Bahnen", gut)]
    modelle = [("H9 Jockey-Können (gegen Markt)", test, ["jk"]),
               ("H9 Jockey-Können × Bahnfaktor (aus Lernteil)", test, ["jk", "jk_x_bahn"])]
    return gruppen, modelle, tabellen


# --------------------------------------------------------------------------
def run(base: Path | None = None, *, hist: pd.DataFrame | None = None, out: Path | None = None,
        nur: list[str] | str | None = None):
    """nur: nur diese Hypothesen rechnen, z. B. nur="H7" oder nur=["H2", "H7"] (Vorgabe: alle)."""
    nur = {nur.upper()} if isinstance(nur, str) else ({x.upper() for x in nur} if nur else None)
    if hist is None:
        print("Historie laden (wie die Race Card) …")
        hist = rb.laden(Path(base))
    h = merkmale(hist)
    print(f"{h['race_id'].nunique():,} Rennen, Test ab {h.loc[h['test'], 'date'].min():%d.%m.%Y} (H1, H4, H6 nur im Testteil)")
    zeilen, koef, extra = [], [], {}
    for name, fn in [("H1", h1), ("H2", h2), ("H3", h3), ("H4", h4), ("H5", lambda x: h5(x, base)), ("H6", h6), ("H7", h7), ("H8", h8),
                     ("H9", h9)]:
        if nur and name not in nur:
            continue
        try:
            res = fn(h)
            gruppen, modelle = res[0], res[1]
            extra.update(res[2] if len(res) > 2 else {})      # zusätzliche Tabellen (H9: Steigung je Gruppe)
        except Exception as e:                       # eine Hypothese darf die anderen nicht aufhalten
            print(f"{name}: Fehler {type(e).__name__}: {e}")
            continue
        for hyp, gruppe, maske in gruppen:
            ziel = modelle[0][1] if modelle else h
            zeilen.append({"hypothese": hyp, "gruppe": gruppe, **rb.kennzahlen(ziel[maske.reindex(ziel.index, fill_value=False)])})
        for mname, d, spalten in modelle:
            try:
                koef.append(clogit(d, spalten).assign(modell=mname))
            except Exception as e:
                print(f"{mname}: Logit nicht berechnet ({type(e).__name__}: {e})")
    gr = pd.DataFrame(zeilen)
    ko = pd.concat(koef, ignore_index=True)[["modell", "variable", "koef", "se", "z", "n_aktiv", "rennen"]] if koef else pd.DataFrame()
    with pd.option_context("display.width", 200, "display.max_rows", 300, "display.max_colwidth", 70):
        print("\nA/E-Gruppen (gegen die Endquote)\n" + gr.to_string(index=False))
        if len(ko):
            print("\nBedingtes Logit: Zusatzeffekt bei gegebenem Markt (koef > 0 = zu wenig gewettet)\n" + ko.to_string(index=False))
    if base is not None or out is not None:
        ziel = Path(out) if out else Path(base) / "auswertung"
        ziel.mkdir(parents=True, exist_ok=True)
        tag = f"{pd.Timestamp.today():%Y%m%d}" + (("_" + "_".join(sorted(nur))) if nur else "")
        gr.to_csv(ziel / f"hypothesen_gruppen_{tag}.csv", index=False)
        ko.to_csv(ziel / f"hypothesen_logit_{tag}.csv", index=False)
        for k, t in extra.items():
            t.to_csv(ziel / f"{k.replace(' × ', '_x_').replace(' ', '_')}_{tag}.csv", index=False)
        print(f"\ngespeichert: {ziel}/hypothesen_*_{tag}.csv")
    return {"gruppen": gr, "logit": ko, **extra}

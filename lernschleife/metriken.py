"""Metriken der Lernschleife (Umsetzungsplan Lernschleife, Abschnitt „Metriken“; AP 0 für die Wahl der Ziele).

Je Starter eines Pool-Rennens (lernschleife/pool.py):
    p_fk, p_end  1/Festkurs bzw. 1/Endquote, über die gelaufenen Starter des Rennens auf Summe 1 normiert
    b            Quotenbewegung ln(p_end / p_fk); positiv = Quote bis zum Start gefallen
    g, z         Anteil geschlagener Gegner; z = g minus Erwartung nach Festkurs-Chance (Klassen über den Pool)
Je Kandidat dazu u (Urteilsgewicht wette 1, klein 0,5, nein 0), e = ln(Festkurs / Mitte der Kursspanne) und der
Ertrag zum Festkurs mit Einsatz u.

Kennzahlen: M1 = Σ u·b, M1b = Σ e·b (Hauptziele), M2 = Σ u·z und Ertrag (nur berichtet), gepaart je Rennen als
Unterschied Herausforderer − Champion (paar). Intervalle per Bootstrap über Renntage.

    python3 -I lernschleife/metriken.py champion --pool POOL [--ab JJJJMMTT] [--bis JJJJMMTT] [--teil ideen] [--json]

Nur Standardbibliothek.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lernschleife import pool as poolmod  # noqa: E402

U = {"wette": 1.0, "klein": 0.5, "nein": 0.0}
KLASSEN = (0.03, 0.06, 0.10, 0.15, 0.20, 0.30, 0.45)   # Grenzen der Festkurs-Chance für die Erwartung von g und b
MIN_STARTER = 4                                        # kleinere Felder zählen nicht (Normierung zu wackelig)
BOOTSTRAP_N = 2000


def klasse(p: float) -> int:
    return next((i for i, g in enumerate(KLASSEN) if p < g), len(KLASSEN))


def starter(eintrag: dict) -> dict[int, dict]:
    """Gelaufene Starter mit Festkurs und Endquote: je Nr. p_fk, p_end, b, g, n. Unter MIN_STARTER: leer."""
    m = {int(no): x for no, x in (eintrag.get("markt") or {}).items()
         if not x.get("ns") and (x.get("fk") or 0) > 1 and (x.get("endquote") or 0) > 1}
    n = len(m)
    if n < MIN_STARTER:
        return {}
    s_fk = sum(1 / x["fk"] for x in m.values())
    s_end = sum(1 / x["endquote"] for x in m.values())
    out = {}
    for no, x in m.items():
        p_fk, p_end = (1 / x["fk"]) / s_fk, (1 / x["endquote"]) / s_end
        pos = x.get("pos")
        g = (n - min(pos, n)) / (n - 1) if pos else 0.0       # ohne Platz (nicht im Ziel) = hinten
        out[no] = {"p_fk": p_fk, "p_end": p_end, "b": math.log(p_end / p_fk), "g": g, "n": n}
    return out


def erwartung(tage: list[dict]) -> dict[int, dict]:
    """Je Festkurs-Klasse Mittel von g und b über alle gelaufenen Starter der Tage."""
    summe: dict[int, list[float]] = {}
    for t in tage:
        for e in t["rennen"].values():
            for s in starter(e).values():
                a = summe.setdefault(klasse(s["p_fk"]), [0.0, 0.0, 0])
                a[0] += s["g"]
                a[1] += s["b"]
                a[2] += 1
    return {k: {"g": a[0] / a[2], "b": a[1] / a[2], "n": a[2]} for k, a in summe.items()}


def kandidaten(eintrag: dict, urteile: list[dict] | None = None, erw: dict | None = None) -> list[dict]:
    """Zeilen je Kandidat (gelaufen, mit Markt): u, e, b, b_adj, z, gewonnen, Einsatz und Ertrag zum Festkurs.
    urteile: Kandidaten eines Herausforderers; Vorgabe die Live-Urteile des Champions."""
    st = starter(eintrag)
    sieger = set(eintrag.get("sieger") or [])
    out = []
    for k in urteile if urteile is not None else eintrag.get("live") or []:
        no = int(k["no"])
        if no not in st or k.get("urteil") not in U:
            continue
        s = st[no]
        fk = eintrag["markt"][str(no)]["fk"]
        sp = k.get("spanne") or [None, None]
        mitte = (sp[0] + sp[1]) / 2 if sp and sp[0] and sp[1] else None
        u = U[k["urteil"]]
        kl = (erw or {}).get(klasse(s["p_fk"]))
        gewonnen = no in sieger
        out.append({"race_id": eintrag["race_id"], "no": no, "urteil": k["urteil"], "u": u,
                    "e": math.log(fk / mitte) if mitte else None, "b": s["b"],
                    "b_adj": s["b"] - kl["b"] if kl else None, "z": s["g"] - kl["g"] if kl else None,
                    "gewonnen": gewonnen, "einsatz": u,
                    "ertrag": u * (fk / max(1, len(sieger)) - 1) if gewonnen else -u})
    return out


def zeilen(tage: list[dict], teil: str | None = None, erw: dict | None = None) -> list[dict]:
    """Kandidaten-Zeilen der Live-Urteile über alle Tage (optional nur ein Teil des Pools)."""
    erw = erw if erw is not None else erwartung(tage)
    out = []
    for t in tage:
        for e in t["rennen"].values():
            if teil and e.get("teil") != teil:
                continue
            out += [{"tag": t["tag"], "teil": e.get("teil"), **z} for z in kandidaten(e, erw=erw)]
    return out


def paar(eintrag: dict, herausforderer: list[dict], champion: list[dict] | None = None,
         erw: dict | None = None) -> dict | None:
    """Gepaarter Unterschied eines Rennens (Herausforderer − Champion): ΔM1, ΔM1b, ΔM2 über die Kandidaten, die beide
    bewertet haben. None, wenn das Rennen nicht zählt (zu kleines Feld, Nichtstarter unter den Kandidaten)."""
    if eintrag.get("ns_kandidaten"):
        return None
    h = {z["no"]: z for z in kandidaten(eintrag, herausforderer, erw)}
    c = {z["no"]: z for z in kandidaten(eintrag, champion, erw)}
    gemeinsam = sorted(set(h) & set(c))
    if not gemeinsam:
        return None
    d1 = sum((h[n]["u"] - c[n]["u"]) * h[n]["b"] for n in gemeinsam)
    d1b = sum(((h[n]["e"] or 0) - (c[n]["e"] or 0)) * h[n]["b"] for n in gemeinsam)
    d2 = sum((h[n]["u"] - c[n]["u"]) * (h[n]["z"] or 0) for n in gemeinsam)
    gedreht = sum(1 for n in gemeinsam if h[n]["u"] != c[n]["u"])
    return {"race_id": eintrag["race_id"], "dM1": d1, "dM1b": d1b, "dM2": d2, "gedreht": gedreht,
            "kandidaten": len(gemeinsam)}


# ---------------------------------------------------------------- Statistik

def _mittel(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def korrelation(xs, ys) -> float | None:
    paare = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(paare) < 3:
        return None
    mx, my = _mittel(p[0] for p in paare), _mittel(p[1] for p in paare)
    sxy = sum((x - mx) * (y - my) for x, y in paare)
    sxx = sum((x - mx) ** 2 for x, _ in paare)
    syy = sum((y - my) ** 2 for _, y in paare)
    return sxy / math.sqrt(sxx * syy) if sxx and syy else None


def trennung(zs: list[dict], feld: str) -> float | None:
    """Mittel von feld bei Tipps (wette, klein) minus bei „nein“."""
    t = _mittel(z[feld] for z in zs if z["urteil"] != "nein")
    n = _mittel(z[feld] for z in zs if z["urteil"] == "nein")
    return t - n if t is not None and n is not None else None


def bootstrap(zs: list[dict], stat, n: int = BOOTSTRAP_N, seed: int = 1, grenzen=(0.05, 0.95)):
    """Intervall von stat(zeilen) per Bootstrap über Renntage (Rennen eines Tages hängen zusammen)."""
    je_tag: dict[str, list[dict]] = {}
    for z in zs:
        je_tag.setdefault(z["tag"], []).append(z)
    tage = list(je_tag)
    if len(tage) < 3:
        return None
    rng = random.Random(seed)
    werte = sorted(v for v in (stat([z for _ in tage for z in je_tag[rng.choice(tage)]]) for _ in range(n))
                   if v is not None)
    if not werte:
        return None
    return [werte[int(grenzen[0] * (len(werte) - 1))], werte[int(grenzen[1] * (len(werte) - 1))]]


def champion(tage: list[dict], teil: str | None = None) -> dict:
    """Kennzahlen der Live-Urteile (Startpunkt der Schleife): je Urteil b, z, Ertrag; Trennung Tipp − nein in b,
    b bereinigt und z; Korrelation e mit b; je mit 90-%-Intervall über Renntage."""
    zs = zeilen(tage, teil)
    je_urteil = {}
    for u in U:
        g = [z for z in zs if z["urteil"] == u]
        einsatz = sum(z["einsatz"] for z in g)
        je_urteil[u] = {"n": len(g), "siege": sum(z["gewonnen"] for z in g), "b": _mittel(z["b"] for z in g),
                        "b_adj": _mittel(z["b_adj"] for z in g), "z": _mittel(z["z"] for z in g),
                        "ertrag": sum(z["ertrag"] for z in g) if einsatz else None,
                        "roi": sum(z["ertrag"] for z in g) / einsatz if einsatz else None}
    out = {"tage": len({z["tag"] for z in zs}), "von": min((t["tag"] for t in tage), default=None),
           "bis": max((t["tag"] for t in tage), default=None), "rennen": len({z["race_id"] for z in zs}),
           "kandidaten": len(zs), "teil": teil or "alle", "je_urteil": je_urteil,
           "uebersprungen": sum(len(t.get("uebersprungen") or {}) for t in tage)}
    for name, stat in (("trennung_b", lambda s: trennung(s, "b")),
                       ("trennung_b_adj", lambda s: trennung(s, "b_adj")),
                       ("trennung_z", lambda s: trennung(s, "z")),
                       ("korrelation_e_b", lambda s: korrelation([z["e"] for z in s], [z["b"] for z in s]))):
        out[name] = {"wert": stat(zs), "intervall_90": bootstrap(zs, stat)}
    return out


def _f(x, fmt="+.3f"):
    return "–" if x is None else format(x, fmt)


def text(b: dict) -> str:
    z = [f"Champion (Live-Urteile) {b['von']}–{b['bis']}, Pool-Teil {b['teil']}: {b['tage']} Tage, {b['rennen']} Rennen, "
         f"{b['kandidaten']} Kandidaten (übersprungen: {b['uebersprungen']} Rennen)",
         "  Urteil   n  Siege   b       b_ber.  z       Ertrag  ROI"]
    for u, w in b["je_urteil"].items():
        z.append(f"  {u:6s} {w['n']:4d} {w['siege']:5d}  {_f(w['b'])}  {_f(w['b_adj'])}  {_f(w['z'])}  "
                 f"{_f(w['ertrag'], '+.1f'):>6s}  {_f(w['roi'], '+.0%')}")
    for name, titel in (("trennung_b", "Trennung Tipp − nein, Quotenbewegung b"),
                        ("trennung_b_adj", "… b bereinigt um die Quotenhöhe"),
                        ("trennung_z", "… Lauf gegen den Markt z"),
                        ("korrelation_e_b", "Korrelation eigene Kante e mit b")):
        w = b[name]
        iv = w["intervall_90"]
        z.append(f"  {titel}: {_f(w['wert'])}" + (f"  (90 %: {_f(iv[0])} … {_f(iv[1])})" if iv else ""))
    return "\n".join(z)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Metriken der Lernschleife")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("champion")
    c.add_argument("--pool", required=True)
    c.add_argument("--ab")
    c.add_argument("--bis")
    c.add_argument("--teil", choices=[t for t, _ in poolmod.TEILE])
    c.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    b = champion(poolmod.laden(Path(a.pool), a.ab, a.bis), a.teil)
    print(json.dumps(b, ensure_ascii=False, indent=1) if a.json else text(b))
    return 0


if __name__ == "__main__":
    sys.exit(main())

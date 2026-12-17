"""Pool der Lernschleife: je Renntag die Rennen mit Live-Durchgang, ihr Kartenausschnitt, die Urteile des Champions
und der Markt (Festkurs, Endquote, Platz) – Grundlage für Nachspiel und Metriken (Umsetzungsplan Lernschleife, AP 1).

Ablage unter POOL (Vorgabe ``<BASE>/lernschleife/pool``):

    karten/JJJJMMTT/<race_id>.json.gz   Kartenausschnitt für blatt.py (blind: ohne Urteile, ohne Ergebnis)
    tage/JJJJMMTT.json                  je Rennen Teil, Live-Urteile, Markt je Starter; übersprungene Rennen mit Grund

Getrennte Ordner, damit ein Nachspiel-Subagent nur die Karte bekommt. Jedes Rennen gehört per Hash seiner race_id
dauerhaft zu einem Teil: Ideen-Pool, Prüf-Pool oder Tresor (TEILE). Der Leck-Wächter lässt nur Rennen herein, deren
Kartenstand nichts aus dem Rennen weiß (AP 0: Status PROGRAMMEE, kein Einlauf, keine Formzeile ab dem Renntag).

    python3 -I lernschleife/pool.py ernten --base BASE [--tag JJJJMMTT | --ab JJJJMMTT [--bis JJJJMMTT]] [--erzwingen]
    python3 -I lernschleife/pool.py ordner DATEIORDNER --pool POOL [--erzwingen]
        DATEIORDNER flach mit racecard_JJJJMMTT_daten.json(.gz), JJJJMMTT.parquet (pmu_runners), durchgang_JJJJMMTT_*.json
    python3 -I lernschleife/pool.py teil RACE_ID

Ernte am Morgen nach dem Renntag, wenn die Ergebnisse geholt sind (tagesablauf.lernschleife_ernten). Nur
Standardbibliothek und pyarrow (über tagesergebnis).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import durchgang  # noqa: E402
import karte as kartenspeicher  # noqa: E402
import tagesergebnis  # noqa: E402
from testsatz import ausschnitt  # noqa: E402

POOL = Path("lernschleife") / "pool"           # unter BASE
TEILE = (("ideen", 50), ("pruef", 85), ("tresor", 100))   # Hash mod 100 unter der Grenze -> Teil (50 / 35 / 15 %)
STATUS_OK = {"", "PROGRAMMEE"}                 # Status eines Rennens, der sicher vor dem Start liegt
KANDIDAT_FELDER = ("no", "horse", "urteil", "fk", "spanne", "p_modell", "value", "ausschlag", "urteil_vor_pruefung")
NACHHOLEN_TAGE = 14                            # die Ernte auf der VM holt höchstens so viele Tage zurück nach


def _tag(t) -> str:
    return str(t).replace("-", "")[:8]


def _iso(tag: str) -> str:
    return f"{tag[:4]}-{tag[4:6]}-{tag[6:8]}"


def teil(race_id: str) -> str:
    """Dauerhafte Zuordnung eines Rennens: 'ideen', 'pruef' oder 'tresor' (Hash der race_id, unabhängig vom Rennen)."""
    h = int(hashlib.sha256(str(race_id).encode("utf-8")).hexdigest()[:8], 16) % 100
    return next(name for name, grenze in TEILE if h < grenze)


def leck(rennen: dict, tag: str) -> list[str]:
    """Gründe, warum der Kartenstand eines Rennens schon etwas aus dem Rennen wissen könnte; leer = sauber."""
    gruende = []
    status = str(rennen.get("status") or "").upper()
    if status not in STATUS_OK:
        gruende.append(f"Status {status}")
    if rennen.get("result"):
        gruende.append("Einlauf in der Karte")
    iso = _iso(_tag(tag))
    spaet = sorted({str(x.get("horse")) for x in rennen.get("runners") or []
                    if any(str(f.get("date") or "")[:10] >= iso for f in x.get("form_lines") or [])
                    or any(str(d)[:10] >= iso for d in x.get("laeufe_daten") or [])})
    if spaet:
        gruende.append(f"Formzeile ab dem Renntag: {', '.join(spaet[:3])}")
    return gruende


def markt(rennen: dict, ein: tagesergebnis.Rennen) -> dict[str, dict]:
    """Je Startnummer (als Text, wie in JSON): Festkurs der Karte, Endquote, Platz, Nichtstarter."""
    out = {}
    for x in rennen.get("runners") or []:
        if x.get("no") is None:
            continue
        no = int(x["no"])
        st = ein.starter.get(no)
        out[str(no)] = {"fk": (x.get("fk") or {}).get("sieg"),
                        "endquote": st.endquote if st else None,
                        "pos": st.pos if st else None,
                        "ns": bool(st.nichtstarter) if st else True}
    return out


def eintrag(rennen: dict, d: dict, ein: tagesergebnis.Rennen) -> dict:
    """Pool-Eintrag eines Rennens: Teil, Live-Urteile des Champions, Markt je Starter."""
    rid = str(rennen["race_id"])
    kand = [{f: k.get(f) for f in KANDIDAT_FELDER} for k in d.get("kandidaten") or []]
    ns = sorted(int(k["no"]) for k in kand if ein.starter.get(int(k["no"])) is None
                or ein.starter[int(k["no"])].nichtstarter)
    return {"race_id": rid, "teil": teil(rid), "zeit": rennen.get("time"), "bahn": rennen.get("course"),
            "stand": d.get("stand"), "skill_fassung": d.get("skill_fassung"), "live": kand, "markt": markt(rennen, ein), "ns_kandidaten": ns,
            "sieger": list(ein.sieger)}


def ernten_daten(daten: dict, durchgaenge: dict[str, dict], einlauf: dict[str, tagesergebnis.Rennen],
                 tag: str) -> tuple[dict, dict, dict]:
    """(einträge, ausschnitte, übersprungen) eines Tages. Aufgenommen wird jedes Rennen mit Live-Durchgang und
    mindestens einem Kandidaten, Einlauf und sauberem Kartenstand."""
    eintraege, ausschnitte, weg = {}, {}, {}
    for r in kartenspeicher.rennen(daten):
        rid = str(r.get("race_id"))
        d = durchgaenge.get(rid)
        if not d or not d.get("kandidaten"):
            continue
        e = einlauf.get(rid)
        if not e or not e.sieger:
            weg[rid] = "kein Einlauf"
            continue
        gruende = leck(r, tag)
        if gruende:
            weg[rid] = "Leck: " + "; ".join(gruende)
            continue
        eintraege[rid] = eintrag(r, d, e)
        ausschnitte[rid] = ausschnitt(daten, rid)
    return eintraege, ausschnitte, weg


def tag_pfad(pool: Path, tag: str) -> Path:
    return Path(pool) / "tage" / f"{_tag(tag)}.json"


def karte_pfad(pool: Path, race_id: str) -> Path:
    """Kartenausschnitt eines Rennens im Pool (für blatt.py und den Nachspiel-Subagenten)."""
    return Path(pool) / "karten" / str(race_id)[:8] / f"{race_id}.json.gz"


def schreiben(pool: Path, tag: str, eintraege: dict, ausschnitte: dict, weg: dict, quelle: str = "") -> Path:
    tag = _tag(tag)
    for rid, a in ausschnitte.items():
        p = karte_pfad(pool, rid)
        p.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(p, "wt", encoding="utf-8") as f:
            json.dump(a, f, ensure_ascii=False, separators=(",", ":"))
    p = tag_pfad(pool, tag)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"tag": tag, "geerntet": datetime.now().isoformat(timespec="minutes"), "quelle": quelle,
                             "rennen": eintraege, "uebersprungen": weg}, ensure_ascii=False, indent=1),
                 encoding="utf-8")
    return p


def ernten_dateien(pool: Path, tag: str, karte_datei: Path, durchgang_dateien: list[Path], runners: Path,
                   erzwingen: bool = False, log=print) -> dict:
    """Einen Tag aus Dateien ernten. Rückgabe: Zusammenfassung mit 'status' (geerntet, vorhanden, kein Einlauf,
    keine Karte, kein Durchgang)."""
    tag = _tag(tag)
    if tag_pfad(pool, tag).exists() and not erzwingen:
        return {"tag": tag, "status": "vorhanden"}
    if not durchgang_dateien:
        return {"tag": tag, "status": "kein Durchgang"}
    if not karte_datei or not Path(karte_datei).exists():
        return {"tag": tag, "status": "keine Karte"}
    if not Path(runners).exists():
        return {"tag": tag, "status": "kein Einlauf"}
    einlauf = tagesergebnis.lesen_dateien(runners)
    if not any(e.sieger for e in einlauf.values()):
        return {"tag": tag, "status": "kein Einlauf"}
    daten = kartenspeicher.laden(karte_datei)
    eintraege, ausschnitte, weg = ernten_daten(daten, durchgang.je_rennen(durchgang_dateien), einlauf, tag)
    schreiben(pool, tag, eintraege, ausschnitte, weg, quelle=Path(karte_datei).name)
    teile = {t: sum(1 for e in eintraege.values() if e["teil"] == t) for t, _ in TEILE}
    log(f"Lernschleife: Pool {tag} – {len(eintraege)} Rennen ({', '.join(f'{t} {n}' for t, n in teile.items())})"
        + (f", übersprungen {len(weg)}: " + "; ".join(f"{rid[-4:]} {g}" for rid, g in weg.items()) if weg else ""))
    return {"tag": tag, "status": "geerntet", "rennen": len(eintraege), "teile": teile, "uebersprungen": weg}


def ernten(base, tag, erzwingen: bool = False, pool: Path | None = None, log=print) -> dict:
    """Einen Tag aus der Ablage unter BASE ernten (Karten und Durchgänge in racecards/, Einlauf in parquet/)."""
    base, tag = Path(base), _tag(tag)
    quellen = kartenspeicher.quellen(base / "racecards").get(tag) or []
    karte_datei = next((p for p in quellen if not p.name.endswith(".html")), quellen[0] if quellen else None)
    return ernten_dateien(pool or base / POOL, tag, karte_datei,
                          sorted((base / "racecards").glob(f"durchgang_{tag}_*.json")),
                          base / "parquet" / "pmu_runners" / f"{tag}.parquet", erzwingen=erzwingen, log=log)


def nachholen(base, heute: date, tage: int = NACHHOLEN_TAGE, log=print) -> list[dict]:
    """Ernte der letzten `tage` Tage vor `heute`, soweit noch nicht im Pool; Fehler je Tag brechen nichts ab."""
    out = []
    for i in range(tage, 0, -1):
        t = (heute - timedelta(days=i)).strftime("%Y%m%d")
        try:
            out.append(ernten(base, t, log=log))
        except Exception as e:                    # die Ernte darf den Tagesablauf nie verhindern
            log(f"Lernschleife: Ernte {t} fehlgeschlagen: {type(e).__name__}: {e}")
            out.append({"tag": t, "status": "fehler", "fehler": str(e)})
    return out


def ordner_ernten(ordner: Path, pool: Path, erzwingen: bool = False, log=print) -> list[dict]:
    """Alle Tage aus einem flachen Ordner mit Drive-Dateien ernten (Rekonstruktion früherer Tage)."""
    ordner = Path(ordner)
    tage = sorted({m.group(1) for p in ordner.iterdir() for m in [re.match(r"durchgang_(\d{8})_", p.name)] if m})
    out = []
    for t in tage:
        quellen = kartenspeicher.quellen(ordner).get(t) or []
        out.append(ernten_dateien(pool, t, quellen[0] if quellen else None,
                                  sorted(ordner.glob(f"durchgang_{t}_*.json")), ordner / f"{t}.parquet",
                                  erzwingen=erzwingen, log=log))
    return out


def laden(pool: Path, ab=None, bis=None) -> list[dict]:
    """Tage des Pools (aufsteigend), optional ab/bis JJJJMMTT."""
    tage = []
    for p in sorted((Path(pool) / "tage").glob("*.json")):
        t = p.stem
        if (ab and t < _tag(ab)) or (bis and t > _tag(bis)):
            continue
        tage.append(json.loads(p.read_text(encoding="utf-8")))
    return tage


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("ernten")
    e.add_argument("--base", required=True)
    e.add_argument("--tag")
    e.add_argument("--ab")
    e.add_argument("--bis")
    e.add_argument("--pool")
    e.add_argument("--erzwingen", action="store_true")
    o = sub.add_parser("ordner")
    o.add_argument("ordner")
    o.add_argument("--pool", required=True)
    o.add_argument("--erzwingen", action="store_true")
    t = sub.add_parser("teil")
    t.add_argument("race_id")
    a = ap.parse_args(argv)
    if a.cmd == "teil":
        print(teil(a.race_id))
        return 0
    if a.cmd == "ordner":
        for z in ordner_ernten(Path(a.ordner), Path(a.pool), a.erzwingen):
            if z["status"] != "geerntet":
                print(f"{z['tag']}: {z['status']}")
        return 0
    pool = Path(a.pool) if a.pool else None
    if a.tag:
        tage = [_tag(a.tag)]
    else:
        ab = datetime.strptime(_tag(a.ab or "20261115"), "%Y%m%d").date()
        bis = datetime.strptime(_tag(a.bis), "%Y%m%d").date() if a.bis else date.today() - timedelta(days=1)
        tage = [(ab + timedelta(days=i)).strftime("%Y%m%d") for i in range((bis - ab).days + 1)]
    for t in tage:
        z = ernten(a.base, t, erzwingen=a.erzwingen, pool=pool)
        if z["status"] != "geerntet":
            print(f"{t}: {z['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

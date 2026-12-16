"""Monatliches Neu-Training aller Modelle der fairen Quote (ohne Toto) – auf der VM in der Nacht zum Monatsersten:

    python3 monatstraining.py --base /daten/PT_tracking              # nur, wenn diesen Monat noch nicht gelaufen
    python3 monatstraining.py --base /daten/PT_tracking --erzwingen  # auch, wenn schon gelaufen
    python3 monatstraining.py --base /daten/PT_tracking --aufraeumen # nur: abgebrochenen Lauf zurückspielen

Reihenfolge wie von Hand in Colab (README, „Power- und Value-Modell neu trainieren“):
  1. Historie laden (einmal, für alle Schritte)
  2. power_modell.trainieren(neu=True)   – Merkmale neu bauen (die neuen Renntage kommen nur so hinein), Power,
                                           Power-sieg, CatBoost, Mischung, Kommentar-Schicht, power_oos.parquet
  3. power_modell.trainieren_wert        – Value-Modell und Value in der fairen Quote (κ)
  4. einlauf.aus_historie                – λ für Platz/Einlauf (Modell aus power_oos.parquet, Markt)
Einstellungen wie beim letzten Training (aus den Meta-Dateien): Segmente (Power und Value), Tracking-Wert,
Value-Ziel (platz/kombi). Toto-Modelle (<BASE>/toto/modelle) bleiben unberührt.

Sicherung: Vorher werden alle Modelldateien (modelle/power_*, modelle/einlauf_lambda.json) nach
modelle/archiv/<JJJJ-MM-TT_HHMM>/ kopiert (die letzten ARCHIV_BEHALTEN bleiben). Schlägt ein Schritt fehl, kommen sie
zurück – die Karte rechnet dann mit dem alten, in sich stimmigen Stand weiter. Wurde ein Lauf hart beendet (Speicher
voll, Maschine aus), stellt der nächste Aufruf (auch --aufraeumen, das vm/lauf.sh danach aufruft) den Stand davor her.
Stand: modelle/monatstraining.json (Monat, Start, Ende, ok, Fehler). Protokoll: logs/monatstraining_JJJJMM.log,
Push über ntfy (NTFY_TOPIC) bei Start, Ende und Fehler.
Rückgabewert 0 = trainiert oder nicht fällig, 1 = Fehler (alter Stand wiederhergestellt).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import pmu

STAND_DATEI = "monatstraining.json"
ARCHIV = "archiv"
ARCHIV_BEHALTEN = 3            # so viele Sicherungen bleiben in modelle/archiv
MUSTER = ("power_*", "einlauf_lambda.json")   # alle Modelldateien der fairen Quote (nicht merkmale*.parquet, nicht Toto)


def jetzt() -> datetime:
    return datetime.now(pmu.PARIS)


def stand_lesen(ordner: Path) -> dict:
    try:
        return json.loads((ordner / STAND_DATEI).read_text(encoding="utf-8"))
    except Exception:
        return {}


def faellig(ordner: Path, monat: str) -> bool:
    """Fällig, solange es für diesen Monat keinen erfolgreichen Lauf gibt."""
    s = stand_lesen(ordner)
    return not (s.get("monat") == monat and s.get("ok"))


def einstellungen(ordner: Path) -> dict:
    """Einstellungen des letzten Trainings aus den Meta-Dateien: Segmente, Tracking, Value-Ziel."""
    def meta(name):
        try:
            return json.loads((ordner / name).read_text(encoding="utf-8"))
        except Exception:
            return {}

    def segment(m):
        s = (m.get("segmente") or {}).get("spalte") or ((m.get("bericht") or {}).get("segmente") or {}).get("spalte")
        return s or None
    pm_, wm = meta("power_modell.json"), meta("power_wert.json")
    return {"power": {"segmente": segment(pm_), "tracking": bool(pm_.get("tracking"))},
            "wert": {"segmente": segment(wm), "tracking": bool(wm.get("tracking")), "ziel_art": wm.get("ziel") or "platz"}}


def _dateien(ordner: Path) -> list[Path]:
    return sorted({p for m in MUSTER for p in ordner.glob(m) if p.is_file()})


def sichern(ordner: Path, name: str) -> Path:
    ziel = ordner / ARCHIV / name
    ziel.mkdir(parents=True, exist_ok=True)
    for p in _dateien(ordner):
        shutil.copy2(p, ziel / p.name)
    for alt in sorted(p for p in (ordner / ARCHIV).iterdir() if p.is_dir())[:-ARCHIV_BEHALTEN]:
        shutil.rmtree(alt, ignore_errors=True)
    return ziel


def zurueckspielen(ordner: Path, sicherung: Path) -> None:
    """Stand der Sicherung herstellen: neue Dateien, die es vorher nicht gab, weg; alte zurück."""
    alt = {p.name for p in sicherung.iterdir() if p.is_file()}
    for p in _dateien(ordner):
        if p.name not in alt:
            p.unlink()
    for n in alt:
        shutil.copy2(sicherung / n, ordner / n)


def _stand_schreiben(ordner: Path, stand: dict) -> None:
    (ordner / STAND_DATEI).write_text(json.dumps(stand, ensure_ascii=False, indent=1), encoding="utf-8")


def aufraeumen(ordner: Path, log=print) -> bool:
    """Ein begonnener, nie beendeter Lauf (Prozess hart beendet): Sicherung zurückspielen. True, wenn etwas zu tun war."""
    s = stand_lesen(ordner)
    if not s or s.get("ok") or s.get("ende") or not s.get("sicherung"):
        return False
    p = ordner / ARCHIV / s["sicherung"]
    if p.is_dir():
        zurueckspielen(ordner, p)
    s.update({"ende": f"{jetzt():%Y-%m-%d %H:%M}", "fehler": "abgebrochen (Prozess oder Maschine beendet)"})
    _stand_schreiben(ordner, s)
    log(f"Monatstraining {s.get('monat')} war abgebrochen und ist fehlgeschlagen – Modelle von vor dem Lauf "
        f"wiederhergestellt ({p.name}).")
    return True


def kurz(ordner: Path) -> str:
    """Eine Zeile zum neuen Stand für die Push-Nachricht."""
    try:
        m = json.loads((ordner / "power_modell.json").read_text(encoding="utf-8"))
        w = json.loads((ordner / "power_wert.json").read_text(encoding="utf-8"))
    except Exception:
        return ""
    teile = [f"Power {m.get('art')}, {m.get('starter', 0):,} Starter".replace(",", ".")]
    mix = [n for n, k in (("sieg", "zweit"), ("CatBoost", "cat")) if m.get(k)]
    if mix:
        teile.append("Mischung mit " + " + ".join(mix))
    if m.get("kommentar_schicht"):
        teile.append("Kommentar-Schicht")
    teile.append(f"Value κ {w['fair_kappa']:.2f}" if w.get("fair_kappa") is not None else "Value nicht in fairer Quote")
    return " · ".join(teile)


def trainieren(base: Path, *, erzwingen: bool = False, log=print, _pm=None, _einlauf=None, _laden=None) -> int:
    base = Path(base)
    if _pm is None:
        import power_modell as _pm
    if _einlauf is None:
        import einlauf as _einlauf
    if _laden is None:
        import regel_backtest as rb
        _laden = rb.laden
    ordner = base / _pm.MODELL_ORDNER
    aufraeumen(ordner, log)
    monat = f"{jetzt():%Y-%m}"
    if not erzwingen and not faellig(ordner, monat):
        log(f"Monatstraining {monat}: schon gelaufen – nichts zu tun (erzwingen mit --erzwingen).")
        return 0
    ein = einstellungen(ordner)
    t0, start = time.time(), jetzt()
    ordner.mkdir(parents=True, exist_ok=True)
    sicherung = sichern(ordner, f"{start:%Y-%m-%d_%H%M}")
    stand = {"monat": monat, "start": f"{start:%Y-%m-%d %H:%M}", "ok": False, "einstellungen": ein,
             "sicherung": sicherung.name}
    _stand_schreiben(ordner, stand)
    log(f"Monatstraining {monat} beginnt (Einstellungen: {json.dumps(ein, ensure_ascii=False)}; "
        f"Sicherung {sicherung})")
    schritt = "Historie laden"
    try:
        log("— Historie laden —")
        hist = _laden(base)
        schritt = "Power-Modell"
        log("— Power-Modell (Merkmale neu) —")
        _pm.trainieren(base, hist=hist, neu=True, log=log, **ein["power"])
        schritt = "Value-Modell"
        log("— Value-Modell —")
        _pm.trainieren_wert(base, hist=hist, log=log, **ein["wert"])
        schritt = "Einlauf-λ"
        log("— Einlauf-λ —")
        _einlauf.aus_historie(base, hist, log=log)
    except Exception as e:
        log(traceback.format_exc())
        zurueckspielen(ordner, sicherung)
        stand.update({"ende": f"{jetzt():%Y-%m-%d %H:%M}", "fehler": f"{schritt}: {type(e).__name__}: {e}"[:500]})
        _stand_schreiben(ordner, stand)
        log(f"Monatstraining fehlgeschlagen ({schritt}: {type(e).__name__}: {e}) – alte Modelle wiederhergestellt.")
        return 1
    dauer = round((time.time() - t0) / 60)
    stand.update({"ende": f"{jetzt():%Y-%m-%d %H:%M}", "ok": True, "dauer_min": dauer})
    _stand_schreiben(ordner, stand)
    log(f"Monatstraining fertig nach {dauer} min: {kurz(ordner)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Monatliches Neu-Training der Modelle der fairen Quote (ohne Toto).")
    ap.add_argument("--base", required=True, help="Daten-Ordner (wie BASE im Notebook)")
    ap.add_argument("--erzwingen", action="store_true", help="auch, wenn diesen Monat schon trainiert wurde")
    ap.add_argument("--aufraeumen", action="store_true", help="nur einen abgebrochenen Lauf zurückspielen")
    a = ap.parse_args(argv)
    import taeglich
    log = taeglich.Protokoll(Path(a.base) / "logs" / f"monatstraining_{jetzt():%Y%m}.log")
    if a.aufraeumen:
        aufraeumen(Path(a.base) / "modelle", log)
        return 0
    taeglich.push(f"Monatstraining beginnt ({jetzt():%d.%m. %H:%M})", prioritaet="low")
    try:
        rc = trainieren(Path(a.base), erzwingen=a.erzwingen, log=log)
    except Exception as e:                                # z. B. Sicherung nicht möglich: nichts wurde verändert
        log(traceback.format_exc())
        rc = 1
        log(f"Monatstraining fehlgeschlagen: {type(e).__name__}: {e}")
    if rc == 0:
        s = stand_lesen(Path(a.base) / "modelle")
        if s.get("ok"):
            taeglich.push(f"Monatstraining {s.get('monat')} fertig ({s.get('dauer_min')} min). {kurz(Path(a.base) / 'modelle')}")
    return rc


if __name__ == "__main__":
    sys.exit(main())

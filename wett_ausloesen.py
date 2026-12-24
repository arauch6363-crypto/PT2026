"""Wett-Agent von der VM aus starten: nach jedem Racecard-Durchgang dessen Tipps an den Wett-Agenten geben.

Warum hier und nicht im Durchgang: Seit Dezember 2026 blockiert Anthropic API-Aufrufe mit einem Console-API-Key aus
Claude-Code-Cloud-Sitzungen (403 „Access restricted by network policy“). Der Durchgang läuft in der Cloud, also startet
die VM (bzw. Colab) den Wett-Agenten. Eingaben sind dieselben: die Karte des Tages und die Datei
``racecards/durchgang_JJJJMMTT_HHMM.json``, die der Durchgang in Drive ablegt; den Payload baut
``agent_wettstar/ausloesen.py`` daraus wie bisher (Tipps, MODELL-Tipps, Doppelprüfung, Startbank).

    wett_ausloesen.nach_durchgang(base, tag, log=log)   # nach dem Auslösen eines Durchgangs (tagesablauf): im
                                                       # Hintergrund auf seine Datei warten, dann ausloesen.py
    wett_ausloesen.ausloesen_alle(base, tag, log=log)  # jede noch nicht verarbeitete Durchgang-Datei des Tages
    wett_ausloesen.payloads_nachholen(base, log=log)   # einmalig: Payloads früherer Tage aus den Sessions des Agenten
    wett_ausloesen.abwarten(log=log)                   # vor Pause/Herunterfahren: wartende Durchgänge abschließen

Merker je Tag: ``racecards/.wett_ausgeloest_JJJJMMTT.json`` ({"erledigt": {datei: ergebnis}, "versuche": {datei: n}}).
Eine Datei gilt als erledigt, wenn ausloesen.py den Agenten gestartet hat oder sagt, dass es nichts zu tun gibt
(keine Tipps, alle schon geschickt). Bei einem Fehler wird sie höchstens MAX_VERSUCHE-mal versucht; doppelte Wetten
verhindert zusätzlich die Doppelprüfung in ausloesen.py (heutige Sessions des Agenten).

Live-Tipps: Der gesendete Payload wird als ``racecards/wett_tipps_JJJJMMTT_HHMM.json`` abgelegt (Uhrzeit = Durchgang;
{"datum", "durchgang", "gesendet", "session_id", "tipps"}). Das Value-Dashboard zeigt sie im Abschnitt „Live-Tipps“.

Den API-Key liest ausloesen.py aus WETT_AGENT_API_KEY (VM: ~/.pt2026.env); er wird hier nie ausgegeben.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pmu

PARIS = pmu.PARIS
SKRIPT = Path(__file__).resolve().parent / "agent_wettstar" / "ausloesen.py"
DG = re.compile(r"durchgang_(\d{8})_(\d{4})\.json")
WARTEN_MAX_MIN = 25        # so lange nach dem Auslösen eines Durchgangs auf seine Datei warten
TAKT_S = 30                # so oft in Drive nachsehen
MAX_VERSUCHE = 2           # je Durchgang-Datei höchstens so viele Aufrufe mit Fehler
AUFRUF_TIMEOUT_S = 300
PAYLOADS_AB = "2026-11-24"  # seit diesem Tag gibt es den Wett-Agenten (payloads_nachholen)
NACHGEHOLT = ".wett_tipps_nachgeholt.json"

_sperre = threading.Lock()                   # nie zwei ausloesen.py gleichzeitig
_waechter: list[threading.Thread] = []


def _merker_pfad(base, tag: date) -> Path:
    return Path(base) / "racecards" / f".wett_ausgeloest_{tag:%Y%m%d}.json"


def _merker_lesen(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return {"erledigt": dict(d.get("erledigt") or {}), "versuche": dict(d.get("versuche") or {})}
    except (OSError, ValueError, AttributeError):
        return {"erledigt": {}, "versuche": {}}


def _merker_schreiben(p: Path, m: dict) -> None:
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def durchgaenge(base, tag: date) -> list[Path]:
    """Durchgang-Dateien des Tages in racecards/, nach Uhrzeit sortiert."""
    ordner = Path(base) / "racecards"
    if not ordner.is_dir():
        return []
    t = f"{tag:%Y%m%d}"
    return sorted((p for p in ordner.glob(f"durchgang_{t}_*.json") if DG.fullmatch(p.name)), key=lambda p: p.name)


def offen(base, tag: date) -> list[Path]:
    """Durchgang-Dateien des Tages, die noch nicht erledigt sind und noch Versuche übrig haben."""
    m = _merker_lesen(_merker_pfad(base, tag))
    return [p for p in durchgaenge(base, tag)
            if p.name not in m["erledigt"] and int(m["versuche"].get(p.name, 0)) < MAX_VERSUCHE]


def karte_pfad(base, tag: date) -> Path | None:
    """Kartendaten des Tages (…_daten.json.gz, sonst …_daten.json), keine HTML-Karte."""
    import karte
    q = karte.quellen(Path(base) / "racecards").get(f"{tag:%Y%m%d}") or []
    return next((p for p in q if not p.name.endswith(".html")), None)


def ausgabe_lesen(text: str) -> dict | None:
    """Ergebnis von ausloesen.py: ganze Ausgabe als JSON, sonst die letzte Zeile, die ein JSON-Objekt ist."""
    text = (text or "").strip()
    try:
        d = json.loads(text)
        return d if isinstance(d, dict) else None
    except ValueError:
        pass
    for zeile in reversed(text.splitlines()):
        zeile = zeile.strip()
        if zeile.startswith("{"):
            try:
                d = json.loads(zeile)
                return d if isinstance(d, dict) else None
            except ValueError:
                continue
    return None


def _kurz(d: dict) -> str:
    if d.get("gestartet"):
        return f"gestartet: {d.get('tipps', '?')} Tipps, Session {d.get('session_id', '?')}"
    if d.get("grund"):
        return f"nichts zu tun ({d['grund']})"
    return f"Fehler: {d.get('fehler', '?')}" + (f" – {d['antwort'][:300]}" if d.get("antwort") else "")


def tipps_ablegen(base, p: dict, session_id: str | None = None, gesendet: str | None = None) -> Path | None:
    """Gesendeten Payload als racecards/wett_tipps_JJJJMMTT_HHMM.json ablegen. Gibt es die Datei schon (zweiter Start
    desselben Durchgangs), kommen nur neue Tipps (race_id, nr) dazu. None: kein echter Payload oder ohne Tipps."""
    m = DG.fullmatch(str(p.get("durchgang") or ""))
    if not m or p.get("dry_run") or not p.get("tipps"):
        return None
    ziel = Path(base) / "racecards" / f"wett_tipps_{m.group(1)}_{m.group(2)}.json"
    d = {"datum": p.get("datum"), "durchgang": p["durchgang"], "gesendet": gesendet, "session_id": session_id, "tipps": []}
    if ziel.exists():
        d = json.loads(ziel.read_text(encoding="utf-8"))
    schon = {(str(t["race_id"]), int(t["nr"])) for t in d["tipps"]}
    neu = [t for t in p["tipps"] if (str(t["race_id"]), int(t["nr"])) not in schon]
    if neu:
        d["tipps"] += neu
        ziel.parent.mkdir(parents=True, exist_ok=True)
        ziel.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return ziel


def payloads_nachholen(base, log=print, _run=subprocess.run) -> int:
    """Einmalig: Payloads aller echten Wett-Sessions seit PAYLOADS_AB aus der API holen (ausloesen.py --gesendet, liest nur)
    und ablegen. Danach steht der Merker NACHGEHOLT; bei einem Fehler nicht, dann versucht es der nächste Lauf wieder.
    Rückgabe: Zahl der gelesenen Payloads."""
    merker = Path(base) / "racecards" / NACHGEHOLT
    if merker.exists():
        return 0
    r = _run([sys.executable, "-I", str(SKRIPT), "--gesendet", PAYLOADS_AB], capture_output=True, text=True,
             timeout=AUFRUF_TIMEOUT_S, cwd=str(SKRIPT.parent))
    d = ausgabe_lesen((r.stdout or "") + "\n" + (r.stderr or "")) or {}
    alle = d.get("gesendet")
    if not isinstance(alle, list):
        log(f"Live-Tipps früherer Tage nicht geholt: {d.get('fehler') or 'keine lesbare Ausgabe'}")
        return 0
    n = sum(tipps_ablegen(base, x["payload"], x.get("session_id"), x.get("gesendet")) is not None for x in alle)
    log(f"Live-Tipps früherer Tage: {n} Payloads abgelegt" + (f", {d['fehler']} Sessions nicht lesbar" if d.get("fehler") else ""))
    if not d.get("fehler"):
        _merker_schreiben(merker, {"payloads": n, "am": f"{datetime.now(PARIS):%Y-%m-%d %H:%M}"})
    return n


def ausloesen_alle(base, tag: date, log=print, _run=subprocess.run) -> list[dict]:
    """ausloesen.py für jede offene Durchgang-Datei des Tages (älteste zuerst). Rückgabe: je Datei
    {"datei", "ergebnis" (Ausgabe von ausloesen.py oder None), "erledigt": bool}."""
    out: list[dict] = []
    with _sperre:
        dateien = offen(base, tag)
        if not dateien:
            return out
        kp = karte_pfad(base, tag)
        if kp is None:
            log(f"Wett-Agent nicht gestartet: keine Kartendaten für {tag} ({', '.join(p.name for p in dateien)}).")
            return out
        mp = _merker_pfad(base, tag)
        for p in dateien:
            try:
                r = _run([sys.executable, "-I", str(SKRIPT), str(kp), str(p)], capture_output=True, text=True,
                         timeout=AUFRUF_TIMEOUT_S, cwd=str(SKRIPT.parent))
                d = ausgabe_lesen((r.stdout or "") + "\n" + (r.stderr or ""))
            except Exception as e:                       # Zeitüberschreitung, Python fehlt …
                d = {"gestartet": False, "fehler": f"{type(e).__name__}: {e}"}
            if d is None:
                d = {"gestartet": False, "fehler": "keine lesbare Ausgabe von ausloesen.py"}
            fertig = bool(d.get("gestartet") or d.get("grund"))
            if d.get("gestartet") and isinstance(d.get("payload"), dict):
                try:                                     # Ablage darf den Merker (Schutz vor Doppelstart) nie verhindern
                    tipps_ablegen(base, d["payload"], d.get("session_id"), datetime.now(PARIS).isoformat(timespec="seconds"))
                except Exception as e:
                    log(f"Live-Tipps nicht abgelegt ({p.name}): {type(e).__name__}: {e}")
            m = _merker_lesen(mp)                        # frisch lesen: ein anderer Lauf kann geschrieben haben
            if fertig:
                m["erledigt"][p.name] = _kurz(d)
                log(f"Wett-Agent {p.name}: {_kurz(d)}")
            else:
                m["versuche"][p.name] = int(m["versuche"].get(p.name, 0)) + 1
                log(f"Wett-Agent nicht gestartet ({p.name}, Versuch {m['versuche'][p.name]}/{MAX_VERSUCHE}): "
                    f"{_kurz(d)}")
            _merker_schreiben(mp, m)
            out.append({"datei": p.name, "ergebnis": d, "erledigt": fertig})
    return out


def _neu_seit(base, tag: date, seit: datetime) -> list[Path]:
    """Durchgang-Dateien des Tages, deren Uhrzeit (HHMM im Namen, Paris) nicht vor seit liegt."""
    s = f"{seit.astimezone(PARIS):%H%M}"
    return [p for p in durchgaenge(base, tag) if DG.fullmatch(p.name).group(2) >= s]


def warten_und_ausloesen(base, tag: date, seit: datetime, log=print, *, jetzt=lambda: datetime.now(PARIS),
                         schlafen=time.sleep, _run=subprocess.run) -> bool:
    """Bis zu WARTEN_MAX_MIN nach seit auf eine neue Durchgang-Datei warten, dann ausloesen_alle.
    True, wenn eine neue Datei kam. Kommt keine (Durchgang ohne offene Rennen legt nichts ab, oder er ist
    gescheitert): Meldung, False."""
    ende = seit + timedelta(minutes=WARTEN_MAX_MIN)
    while True:
        if _neu_seit(base, tag, seit):
            ausloesen_alle(base, tag, log=log, _run=_run)
            return True
        if jetzt() >= ende:
            log(f"Wett-Agent: {WARTEN_MAX_MIN} min nach dem Durchgang ({seit.astimezone(PARIS):%H:%M}) keine neue "
                f"Durchgang-Datei – nichts gestartet.")
            ausloesen_alle(base, tag, log=log, _run=_run)    # ältere offene Dateien trotzdem abarbeiten
            return False
        schlafen(TAKT_S)


def nach_durchgang(base, tag: date, log=print, seit: datetime | None = None) -> threading.Thread:
    """Im Hintergrund auf den gerade ausgelösten Durchgang warten und dann den Wett-Agenten starten
    (warten_und_ausloesen). Vor dem Herunterfahren abwarten() aufrufen."""
    seit = seit or datetime.now(PARIS)

    def lauf():
        try:
            warten_und_ausloesen(base, tag, seit, log=log)
        except Exception as e:                           # darf den Tag nie aufhalten
            log(f"Wett-Agent nicht gestartet: {type(e).__name__}: {e}")

    t = threading.Thread(target=lauf, name=f"wett-{seit:%H%M}", daemon=True)
    _waechter.append(t)
    t.start()
    return t


def abwarten(log=print, max_s: float | None = None) -> None:
    """Auf alle Hintergrund-Wächter warten (je höchstens bis zu ihrem eigenen Ende, insgesamt höchstens max_s)."""
    offen_w = [t for t in _waechter if t.is_alive()]
    if not offen_w:
        return
    log(f"Warte auf {len(offen_w)} Durchgang/Durchgänge für den Wett-Agenten …")
    frist = None if max_s is None else time.monotonic() + max_s
    for t in offen_w:
        t.join(None if frist is None else max(0.0, frist - time.monotonic()))
    _waechter[:] = [t for t in _waechter if t.is_alive()]

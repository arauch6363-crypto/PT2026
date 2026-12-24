"""Wett-Agent (Managed Agent „Toto Value Bettor“) mit den NAP/BET eines Durchgangs starten.

Aufruf am Ende der Aufgabe „Racecard-Durchgang“ (Schritt 8 in claude_projekt/aufgabe_durchgang.md):
    python3 -I agent_wettstar/ausloesen.py KARTE DURCHGANG.json [--jetzt HH:MM] [--dry-run] [--zeige]

- Tipps = Kandidaten mit Urteil „wette“ (NAP, 10 €) oder „klein“ (BET, 5 €) aus DURCHGANG.json – nur die Datei
  dieses Durchgangs übergeben, damit kein Tipp zweimal gespielt wird. Bahn, Zeit und RxCy kommen aus der Karte.
- Dazu MODELL-Tipps nach der Wettregel (wettregel.modell_tipps) in jedem Rennen dieses Durchgangs. Ab 16.12.2026
  Regel A/B: höchstens 1 je Rennen (bei Gleichstand im Modell-Rang alle gleichrangigen), je Tipp "klasse" ("A"/"B"), "anteil" (Value-Anteil), "grund" (z. B. „Rang 2,
  Rang 1 ohne Value, Anteil 0,14 → B“) und – sobald die Startbank des Tages bekannt ist – "einsatz" zum Festkurs der
  Karte (wettregel.einsatz_ab; bet_multi.py rechnet ihn beim Wetten mit dem aktuellen Festkurs neu). Bis 15.12.2026:
  Modell-Rang ≤ 3 / Value-Faktor ≥ 1,05 und jedes Pferd mit Modell-Rang 1 und Value > 0 (rang1_wert). Jedes Pferd höchstens einmal: Pferde, die schon NAP/BET sind, bekommen keinen MODELL-Tipp dazu. Gespielt wird zum Festkurs der Karte oder gar
  nicht.
- Ab 21.12.2026 (wettregel.json claude_tipps false, bis auf weiteres): keine NAP/BET mehr – die Urteile des
  Durchgangs werden nicht gespielt, nur MODELL-Tipps (auch auf Pferde, die Claude als „wette“/„klein“ urteilt). Dazu
  je Rennen das Gold-Pferd (wettregel.gold_tipp: bester Modell-Rang unter Value > 0, Value-Faktor ≥ 1,10 und Modell-Rang relativ ≤ 0,5), wenn es nicht schon
  A/B ist, als MODELL mit "klasse" "B" (Einsatz wie B), "gold": true und "grund" „Gold: …“.
- Ab 23.12.2026 Regel A/B und statt des Gold-Pferds Modell C (wettregel.json top_vf): je Rennen das Pferd mit dem höchsten
  Value-Faktor ≥ 1,10 mit Value > 0, nur bis Modell-Rang relativ rang_rel_max 0,5 (sonst keine Wette, kein Ersatz) und wenn
  es nicht schon A/B ist, als MODELL mit "klasse" "C" (ab 24.12.2026 eigener, halbierter Einsatz), "top_vf": true und "grund" „Modell C: …“. Über den Grenzen je
  Auslösung fallen diese zuerst weg.
- Keine Rennen für Araber/Anglo-Araber/AQPS (vollblut.karte_nicht_vollblut, derselbe Filter wie im Value-Dashboard).
- Rennen, die in weniger als VORLAUF_MIN Minuten starten (Paris), werden weggelassen.
- Keine Tipps: keine Session, Ausgabe {"gestartet": false, ...}.
- Doppelschutz: Jede echte Wett-Session trägt in metadata Datum und Tipps (race_id-nr). Vor dem Start werden die
  heutigen Sessions des Agenten gelesen; schon geschickte Tipps fallen weg. Ist die Liste nicht lesbar: kein Start
  (Ausgabe mit "fehler", bei HTTP-Fehlern auch "status" und "antwort" = Antwort der API).
- --zeige: nur den Payload ausgeben, nichts senden. --dry-run: Payload mit "dry_run": true (Agent setzt nichts).
- Nach dem Start steht der gesendete Payload in der Ausgabe ("payload"); wett_ausloesen.py legt ihn als
  racecards/wett_tipps_JJJJMMTT_HHMM.json ab (Live-Tipps im Value-Dashboard).
- Aufruf „ausloesen.py --gesendet JJJJ-MM-TT“: startet nichts, gibt die Payloads aller echten Wett-Sessions ab diesem Tag
  aus den Sessions des Agenten aus ({"gesendet": [{payload, session_id, gesendet}], "fehler": n}).
- API-Key aus der Umgebungsvariable WETT_AGENT_API_KEY (nie ausgeben).

Nur Standardbibliothek.
"""
from __future__ import annotations

import json
import re
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import durchgang  # noqa: E402
import karte as kartenspeicher  # noqa: E402
import vollblut  # noqa: E402
import wettregel  # noqa: E402

AGENT_ID = "agent_01E62Qu6PGWmTDfkUXsGVxxz"
ENVIRONMENT_ID = "env_01P35yMGS2L2ZQsEDLcetUwS"   # wettstar-playwright-env-v2
VAULT_ID = "vlt_011ChMVZx3URCk1W6K8tTkwr"         # wettstar (WS_USER, WS_PASS)
API = "https://api.anthropic.com/v1/sessions"
KEY_VAR = "WETT_AGENT_API_KEY"
BUDGET_CENT = "500"                               # Kostengrenze je Session: 5 $
VORLAUF_MIN = 3                                   # Start mindestens so viele Minuten entfernt
MINDEST = {"NAP": 10.0, "BET": 5.0, "MODELL": 5.0}  # Mindesteinsatz je Kennzeichen (wie im Systemprompt)
MAX_TIPPS, MAX_MINDEST = 20, 150.0                # Grenzen je Auslösung (Systemprompt, Regel 3): darüber wettet der
                                                  # Agent gar nicht – deshalb vorher MODELL-Tipps kürzen


def in_grenzen(ts: list[dict]) -> tuple[list[dict], list[str]]:
    """Hält die Grenzen je Auslösung ein: NAP/BET bleiben immer; MODELL-Tipps nur, solange Zahl und Summe der
    Mindesteinsätze passen (in Startzeit-Reihenfolge, die frühesten zuerst; Tipps nur wegen des höchsten Value-Faktors,
    top_vf, nach allen anderen). Rückgabe: (tipps, weggelassen)."""
    fest = [t for t in ts if t["kennzeichen"] != "MODELL"]
    n, summe = len(fest), sum(MINDEST.get(t["kennzeichen"], 0.0) for t in fest)
    behalten, weg = set(), []
    for t in sorted((t for t in ts if t["kennzeichen"] == "MODELL"), key=lambda t: bool(t.get("top_vf"))):
        if n + 1 <= MAX_TIPPS and summe + MINDEST["MODELL"] <= MAX_MINDEST:
            n, summe = n + 1, summe + MINDEST["MODELL"]
            behalten.add(id(t))
        else:
            weg.append(f"{t['race_id']} Nr. {t['nr']} {t['name']}: MODELL-Tipp über der Grenze je Auslösung "
                       f"({MAX_TIPPS} Tipps / {MAX_MINDEST:g} € Mindesteinsatz)")
    return [t for t in ts if t["kennzeichen"] != "MODELL" or id(t) in behalten], weg


def _zahl(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def tipps(karte: dict, dg: dict, jetzt: str) -> tuple[list[dict], list[str]]:
    """NAP/BET des Durchgangs plus MODELL-Tipps (wettregel.modell_tipps; Pferde, die schon NAP/BET sind, fallen dort weg), mit Bahn und
    Zeit aus der Karte. Rückgabe: (tipps, weggelassen)."""
    info = {p["race_id"]: p for p in durchgang.plan(karte, set(), "00:00")}
    rennen = {str(r.get("race_id")): r for r in kartenspeicher.rennen(karte)}
    regel = wettregel.regel(str(dg.get("datum") or "") or None)
    grenze = (datetime.strptime(jetzt, "%H:%M") + timedelta(minutes=VORLAUF_MIN)).strftime("%H:%M")
    out, weg = [], []
    for r in dg.get("rennen") or []:
        if r.get("status") != "bearbeitet":
            continue
        kr = rennen.get(str(r.get("race_id")))
        if kr is None or vollblut.karte_nicht_vollblut(kr) or durchgang.ist_araber(kr):
            grund = "nicht in der Karte" if kr is None else "kein Vollblutrennen (Araber/AQPS)"
            weg += [f"{r['race_id']} Nr. {k.get('no')} {k.get('horse')}: {grund}"
                    for k in r.get("kandidaten") or [] if durchgang.KENNZEICHEN.get(k.get("urteil"))]
            continue
        kand = [{**k, "kz": durchgang.KENNZEICHEN.get(k.get("urteil"))} for k in r.get("kandidaten") or []]
        kand = [k for k in kand if k["kz"]] if regel.claude_tipps else []
        claude = {int(k["no"]) for k in kand}
        kand += [{"no": m["no"], "horse": m["horse"], "fk": m["fk"], "mq": m["fk"], "kz": "MODELL", "p_modell": m["p"],
                  **{k: m[k] for k in ("klasse", "anteil", "grund", "gold", "top_vf") if k in m}}
                 for m in wettregel.modell_tipps(kr, regel) if m["no"] not in claude]
        laeufer = {int(x["no"]): x for x in (rennen.get(str(r["race_id"])) or {}).get("runners") or []
                   if x.get("no") is not None}
        for k in kand:
            kz = k["kz"]
            pm = k.get("p_modell") or ((laeufer.get(int(k["no"])) or {}).get("power") or {}).get("sieg")
            rid, p = str(r["race_id"]), info.get(str(r["race_id"]))
            name = f"{rid} Nr. {k.get('no')} {k.get('horse')}"
            if not p or not p.get("bahn") or not p.get("zeit"):
                weg.append(f"{name}: Rennen nicht in der Karte"); continue
            if p["zeit"] <= grenze:
                weg.append(f"{name}: Start {p['zeit']} zu nah oder vorbei"); continue
            out.append({"race_id": rid, "rennen": p["rennen"], "bahn": p["bahn"], "zeit": p["zeit"],
                        "nr": int(k["no"]), "name": k.get("horse"), "kennzeichen": kz,
                        "fk": k.get("fk"), "mq": k.get("mq") or k.get("fk"),
                        "p": round(float(pm), 4) if pm else None,
                        **({"klasse": k["klasse"], "grund": k["grund"]} if k.get("klasse") else {}),
                        **({"anteil": round(float(k["anteil"]), 4)} if k.get("anteil") is not None else {}),
                        **{f: True for f in ("gold", "top_vf") if k.get(f)}})
    out.sort(key=lambda t: (t["zeit"], t["race_id"], t["nr"]))
    return out, weg


def einsaetze(ts: list[dict], bank: float, datum: str | None = None) -> list[dict]:
    """Tipps der Regel A/B mit "einsatz" (volle Euro) aus der Startbank des Tages zum Festkurs der Karte."""
    r = wettregel.regel_ab(datum)
    return [{**t, "einsatz": wettregel.einsatz_ab(t.get("p"), float(t.get("fk") or 0), bank, t["klasse"], r)}
            if t.get("klasse") and t.get("fk") else t for t in ts]


def schluessel(t: dict) -> str:
    return f"{t['race_id']}-{int(t['nr'])}"


def schon_geschickt(sessions: list[dict], datum: str) -> set[str]:
    """Tipps (race_id-nr), die heutige echte Wett-Sessions schon bekommen haben (Dry-Runs zählen nicht)."""
    out: set[str] = set()
    for s in sessions:
        m = s.get("metadata") or {}
        if m.get("wett_datum") == datum and m.get("dry_run") != "1":
            out |= {x for x in str(m.get("wett_tipps") or "").split(",") if x}
    return out


def ohne_doppelte(ts: list[dict], geschickt: set[str]) -> tuple[list[dict], list[str]]:
    neu, weg = [], []
    for t in ts:
        if schluessel(t) in geschickt:
            weg.append(f"{t['race_id']} Nr. {t['nr']} {t['name']}: heute schon an den Wett-Agenten geschickt")
        else:
            neu.append(t)
    return neu, weg


GUTHABEN = re.compile(r"Guthaben (\d+(?:\.\d+)?), benötigt")


def _texte(c) -> list[str]:
    if isinstance(c, str):
        return [c]
    out = []
    for x in c or []:
        if isinstance(x, dict):
            if isinstance(x.get("text"), str):
                out.append(x["text"])
            elif "content" in x:
                out += _texte(x["content"])
    return out


def startbank_aus_events(events: list[dict]) -> float | None:
    """Erstes „Guthaben X, benötigt …“ aus der Skriptausgabe einer Wett-Session."""
    for e in events:
        for t in _texte(e.get("content")):
            m = GUTHABEN.search(t)
            if m:
                return float(m.group(1))
    return None


def payload(dg: dict, dateiname: str, ts: list[dict], dry_run: bool = False) -> dict:
    p = {"datum": dg.get("datum"), "durchgang": dateiname, "tipps": ts}
    if dry_run:
        p["dry_run"] = True
    return p


def _http(methode: str, url: str, key: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=methode,
                                 headers={"Content-Type": "application/json", "x-api-key": key,
                                          "anthropic-version": "2026-10-21",
                                          "anthropic-beta": "managed-agents-2026-04-01"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def http_fehler(e: Exception, praefix: str = "") -> dict:
    """Fehler einer API-Anfrage für die Ausgabe: Text und – bei HTTPError – Statuscode und Antwort der API (gekürzt),
    damit z. B. ein 403 zeigt, ob die API (JSON mit error.type/message) oder ein Proxy abgelehnt hat."""
    out = {"fehler": f"{praefix}{e}"}
    if isinstance(e, urllib.error.HTTPError):
        out["status"] = e.code
        try:
            out["antwort"] = e.read().decode(errors="replace")[:500]
        except Exception as x:                           # Antwort nicht lesbar – Fehler trotzdem melden
            out["antwort"] = f"(nicht lesbar: {type(x).__name__})"
    return out


def heutige_sessions(key: str, ab: datetime | None = None) -> list[dict]:
    """Sessions des Wett-Agenten seit ab (Vorgabe: heute 00:00 Paris), auch archivierte."""
    ab = ab or datetime.now(durchgang.PARIS).replace(hour=0, minute=0, second=0, microsecond=0)
    q = {"agent_id": AGENT_ID, "created_at[gte]": ab.isoformat(), "include_archived": "true", "limit": "100"}
    out, seite = [], None
    for _ in range(20):
        d = _http("GET", API + "?" + urllib.parse.urlencode({**q, **({"page": seite} if seite else {})}), key)
        out += d.get("data") or []
        seite = d.get("next_page")
        if not seite:
            break
    return out


def startbank_heute(sessions: list[dict], datum: str, key: str) -> float | None:
    """Guthaben beim ersten echten Wett-Lauf des Tages (älteste Session mit wett_datum = datum, kein Dry-Run)."""
    echte = sorted((s for s in sessions if (s.get("metadata") or {}).get("wett_datum") == datum
                    and (s.get("metadata") or {}).get("dry_run") != "1"), key=lambda s: s.get("created_at") or "")
    for s in echte:
        events, seite = [], None
        for _ in range(20):
            d = _http("GET", f"{API}/{s['id']}/events" + (f"?page={seite}" if seite else ""), key)
            events += d.get("data") or []
            seite = d.get("next_page")
            if not seite:
                break
        sb = startbank_aus_events(events)
        if sb:
            return sb
    return None


def payload_aus_events(events: list[dict]) -> dict | None:
    """Der Payload einer Wett-Session: der erste Text, der ein JSON-Objekt mit "tipps" (Liste) und "datum" ist."""
    for e in events:
        for t in _texte(e.get("content")) if e.get("type") == "user.message" else []:
            i = t.find("{")
            try:
                d = json.loads(t[i:]) if i >= 0 else None
            except ValueError:
                continue
            if isinstance(d, dict) and isinstance(d.get("tipps"), list) and d.get("datum"):
                return d
    return None


def gesendete(key: str, ab: datetime) -> dict:
    """Payloads aller echten Wett-Sessions (kein Dry-Run) seit ab, älteste zuerst: {"gesendet": [{payload, session_id,
    gesendet}], "fehler": Zahl der Sessions, deren Events nicht lesbar waren}. Liest nur."""
    out, fehler = [], 0
    for s in sorted(heutige_sessions(key, ab), key=lambda s: s.get("created_at") or ""):
        if (s.get("metadata") or {}).get("dry_run") == "1":
            continue
        p, seite = None, None
        try:
            for _ in range(20):
                d = _http("GET", f"{API}/{s['id']}/events" + (f"?page={seite}" if seite else ""), key)
                p, seite = payload_aus_events(d.get("data") or []), d.get("next_page")
                if p or not seite:
                    break
        except (urllib.error.URLError, OSError, ValueError):
            fehler += 1
            continue
        if p and not p.get("dry_run"):
            out.append({"payload": p, "session_id": s["id"], "gesendet": s.get("created_at")})
    return {"gesendet": out, "fehler": fehler}


def starten(p: dict, key: str) -> dict:
    text = ("NUR DRY-RUN, KEINE WETTE ABGEBEN: Skript ohne LIVE aufrufen, nichts bestätigen.\n" if p.get("dry_run")
            else "") + json.dumps(p, ensure_ascii=False)
    body = {"agent": AGENT_ID, "environment_id": ENVIRONMENT_ID, "vault_ids": [VAULT_ID],
            "title": f"Wetten {p['durchgang']}" + (" (Dry-Run)" if p.get("dry_run") else ""),
            "budget": {"type": "limit", "max_list_cost": {"amount": BUDGET_CENT, "currency": "USD"}},
            "metadata": {"wett_datum": str(p.get("datum")), "dry_run": "1" if p.get("dry_run") else "0",
                         "wett_tipps": ",".join(schluessel(t) for t in p["tipps"])[:512]},
            "initial_events": [{"type": "user.message", "content": [{"type": "text", "text": text}]}]}
    try:
        d = _http("POST", API, key, body)
    except urllib.error.HTTPError as e:
        raise SystemExit(json.dumps({"gestartet": False, **http_fehler(e, "HTTP ")}, ensure_ascii=False))
    return {"gestartet": True, "session_id": d.get("id"), "status": d.get("status")}


def main(argv: list[str]) -> None:
    args = argv[1:]
    if args[:1] == ["--gesendet"] and len(args) == 2:
        ab, key = datetime.strptime(args[1], "%Y-%m-%d").replace(tzinfo=durchgang.PARIS), os.environ.get(KEY_VAR)
        if not key:
            raise SystemExit(json.dumps({"fehler": f"{KEY_VAR} fehlt"}, ensure_ascii=False))
        try:
            print(json.dumps(gesendete(key, ab), ensure_ascii=False))
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise SystemExit(json.dumps(http_fehler(e, "Sessions nicht lesbar: "), ensure_ascii=False))
        return
    jetzt = durchgang._opt(args, "--jetzt") or datetime.now(durchgang.PARIS).strftime("%H:%M")
    dry, zeige = "--dry-run" in args, "--zeige" in args
    args = [a for a in args if a not in ("--dry-run", "--zeige")]
    if len(args) != 2:
        raise SystemExit(__doc__)
    karte, dgp = kartenspeicher.laden(args[0]), Path(args[1])
    dg = json.loads(dgp.read_text(encoding="utf-8"))
    ts, weg = tipps(karte, dg, jetzt)
    ts, zuviel = in_grenzen(ts)
    weg += zuviel
    p = payload(dg, dgp.name, ts, dry)
    if zeige or not ts:
        print(json.dumps({"gestartet": False, "grund": "nur anzeigen" if zeige else "keine Tipps",
                          "weggelassen": weg, "payload": p}, ensure_ascii=False, indent=1))
        return
    key = os.environ.get(KEY_VAR)
    if not key:
        raise SystemExit(json.dumps({"gestartet": False, "fehler": f"{KEY_VAR} fehlt", "payload": p},
                                    ensure_ascii=False))
    startbank = None
    if not dry:
        try:
            sessions = heutige_sessions(key)
            geschickt = schon_geschickt(sessions, str(dg.get("datum")))
            startbank = startbank_heute(sessions, str(dg.get("datum")), key)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise SystemExit(json.dumps({"gestartet": False, **http_fehler(e, "Doppelprüfung nicht möglich: "),
                                         "payload": p}, ensure_ascii=False))
        ts, doppelt = ohne_doppelte(ts, geschickt)
        weg += doppelt
        p = payload(dg, dgp.name, ts, dry)
        if startbank:
            p["startbank"] = startbank
            p["tipps"] = ts = einsaetze(ts, startbank, str(dg.get("datum") or "") or None)
        if not ts:
            print(json.dumps({"gestartet": False, "grund": "alle Tipps heute schon geschickt", "weggelassen": weg},
                             ensure_ascii=False))
            return
    print(json.dumps({**starten(p, key), "tipps": len(ts), "weggelassen": weg, "payload": p}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv)

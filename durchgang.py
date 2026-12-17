"""Durchgänge (Skill rennkarten-durchgang-neu) als eigene Dateien neben der Race Card.

Ein Durchgang ist ein Lauf der Aufgabe „Racecard-Durchgang“ über die offenen Rennen einer Karte. Sein Ergebnis liegt
als ``racecards/durchgang_JJJJMMTT_HHMM.json`` neben der Karte – nie nur in der HTML, weil racecard.run und
festkurse_aktualisieren die HTML neu schreiben (siehe docs/adr/0001-durchgang-in-eigener-datei.md). Je Rennen gilt
der neueste Durchgang, in dem es bearbeitet wurde.

Nur Standardbibliothek: läuft in der geplanten Aufgabe ohne Installation.

Aufruf:
    python3 -I durchgang.py plan KARTE.html [DURCHGANG.json …] [--jetzt HH:MM]
        Rennen der Karte mit Status (offen, gelaufen, kein_festkurs, keine_kandidaten, araber, erledigt) als JSON.
    python3 -I durchgang.py naechster KARTE.html [DURCHGANG.json …] [--jetzt HH:MM]
        Wann der nächste Durchgang laufen soll (35 min vor dem ersten Rennen je Veranstaltung, sofort bei offenen
        Rennen, alle 10 min erneut, solange Festkurse fehlen) – für den Zeitplan der Aufgabe.
    python3 -I durchgang.py zusammenfuehren AUSGABE.json --datum JJJJ-MM-TT RENNEN.json …
        Ergebnisse der Subagenten (je Rennen eine Datei) prüfen und zu einem Durchgang zusammenfassen.
    python3 -I durchgang.py markieren KARTE.html AUSGABE.html --template racecard_template.html DURCHGANG.json …
        Karte mit den Urteilen (NAP/BET, Begründung) neu rendern.
    python3 -I durchgang.py tabelle DURCHGANG.json …
        Claude-Tipps als Markdown-Tabelle (für den Chat).
    python3 -I durchgang.py pruefen RENNEN.json [--karte KARTE]
        Ergebnis eines Subagenten streng prüfen (Kennungen, Veto/Deckel, Kursspanne, Leitfrage; mit Karte auch deren
        Abgleich). Gibt „ok …“ aus oder endet mit „FEHLER …“.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import karte as kartenspeicher  # noqa: E402  (Karten finden und lesen; „karte“ heißt hier die geladene Karte)

PARIS = ZoneInfo("Europe/Paris")
DATEI = re.compile(r"durchgang_(\d{8})_(\d{4})\.json$")
URTEILE = {"wette": 1.0, "klein": 0.5, "nein": 0.0}          # Urteil des Skills → Einheiten
KENNZEICHEN = {"wette": "NAP", "klein": "BET"}               # Kennzeichen auf der Karte
VALUE_MIN = 0.0                                              # Kandidat ab 0 % Value (wie blatt.py)
MASSSTAEBE = 2                                               # höchstens so viele Maßstäbe je Rennen
STATUS = ("bearbeitet", "kein_festkurs", "gelaufen", "araber", "keine_kandidaten", "fehler")


# ---------------------------------------------------------------- Karte

def _starter(r: dict) -> list[dict]:
    return [x for x in r.get("runners") or [] if not x.get("nr")]


def kandidaten(r: dict) -> list[int]:
    """Startnummern mit Value ≥ VALUE_MIN (Festkurs × Modell-Siegchance − 1), wie blatt.py."""
    out = []
    for x in _starter(r):
        fk, p = (x.get("fk") or {}).get("sieg"), (x.get("power") or {}).get("sieg")
        if fk and p and fk * p - 1 >= VALUE_MIN - 1e-9:
            out.append(int(x["no"]))
    return out


def ist_araber(r: dict) -> bool:
    """Kein Vollblutrennen: Kennzeichen der Karte (nicht_vollblut, aus der PMU-Ausschreibung) oder Name/Art/Alter."""
    if r.get("nicht_vollblut"):
        return True
    t = " ".join(str(r.get(k) or "") for k in ("name", "type", "age")).upper()
    return "ARABE" in t or "ARABIAN" in t or "AQPS" in t or "A.Q.P.S" in t


# ---------------------------------------------------------------- Dateien

def dateien(ordner: str | Path, datum: str) -> list[Path]:
    """Durchgang-Dateien eines Tages (datum JJJJ-MM-TT oder JJJJMMTT), älteste zuerst."""
    d = str(datum).replace("-", "")
    return sorted((p for p in Path(ordner).glob(f"durchgang_{d}_*.json") if DATEI.search(p.name)),
                  key=lambda p: p.name)


def je_rennen(pfade) -> dict[str, dict]:
    """race_id → Rennen aus dem neuesten Durchgang, in dem es bearbeitet wurde (Dateiname = Zeitstempel).
    Jedes Rennen bekommt ``stand`` (Zeit des Durchgangs) und ``skill_fassung``. Unlesbare Dateien werden übergangen."""
    out: dict[str, dict] = {}
    for p in sorted((Path(x) for x in pfade), key=lambda p: p.name):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for r in d.get("rennen") or []:
            if r.get("status") == "bearbeitet" and r.get("race_id"):
                out[str(r["race_id"])] = {**r, "stand": d.get("stand"), "skill_fassung": d.get("skill_fassung")}
    return out


# ---------------------------------------------------------------- Plan

def plan(daten: dict, erledigt: set[str] | None = None, jetzt: str | None = None) -> list[dict]:
    """Je Rennen der Karte: Status für diesen Durchgang. ``jetzt`` = HH:MM französischer Zeit (Vorgabe: jetzt).
    offen = zu bearbeiten (noch nicht gestartet, Festkurs vorhanden, Kandidaten, nicht schon erledigt)."""
    erledigt = erledigt or set()
    jetzt = jetzt or datetime.now(PARIS).strftime("%H:%M")
    out = []
    for r in sorted(kartenspeicher.rennen(daten), key=lambda r: (r.get("time") or "", r.get("race_id") or "")):
        rid = str(r.get("race_id"))
        mit_fk = any((x.get("fk") or {}).get("sieg") for x in _starter(r))
        k = kandidaten(r)
        if rid in erledigt:
            st = "erledigt"
        elif (r.get("time") or "99:99") <= jetzt:
            st = "gelaufen"
        elif ist_araber(r):
            st = "araber"
        elif not mit_fk:
            st = "kein_festkurs"
        elif not k:
            st = "keine_kandidaten"
        else:
            st = "offen"
        out.append({"race_id": rid, "rennen": f"R{r.get('reunion')}C{r.get('race_no')}", "zeit": r.get("time"),
                    "bahn": r.get("course"), "status": st, "kandidaten": k})
    return out


VORLAUF_MIN = 35     # Durchgang so viele Minuten vor dem ersten Rennen einer Veranstaltung (Festkurse ~45 min vorher da)
WIEDERHOLEN_MIN = 10  # Festkurse zum geplanten Zeitpunkt noch nicht in der Karte: so viele Minuten später erneut
SOFORT_MIN = 2        # offene Rennen (Festkurs da, Kandidaten): Start in so vielen Minuten


def naechster(daten: dict, erledigt: set[str] | None = None, jetzt: str | None = None) -> dict:
    """Wann der nächste Durchgang laufen soll – nur aus der Karte (sie enthält genau die Rennen, die gewettet werden:
    französische Flachrennen; Araber/AQPS zählen nicht). Je Veranstaltung (Reunion):
      offene Rennen                         -> sofort (jetzt + SOFORT_MIN)
      Rennen ohne Festkurs, erstes Rennen der Veranstaltung noch nicht gestartet
                                            -> VORLAUF_MIN vor dem ersten Rennen, danach alle WIEDERHOLEN_MIN erneut
      sonst (alles erledigt/gelaufen, oder das erste Rennen lief schon ohne Festkurse) -> nichts
    Rückgabe {"start": "JJJJ-MM-TTTHH:MM:00[Europe/Paris]" oder None, "grund", "je_reunion": [...]} – der früheste
    Zeitpunkt über alle Veranstaltungen. ``jetzt`` = HH:MM französischer Zeit (Vorgabe: jetzt)."""
    jetzt = jetzt or datetime.now(PARIS).strftime("%H:%M")
    mins = lambda t: int(t[:2]) * 60 + int(t[3:5])
    hhmm = lambda m: f"{min(m, 23 * 60 + 59) // 60:02d}:{min(m, 23 * 60 + 59) % 60:02d}"
    now = mins(jetzt)
    je: dict[str, list] = {}
    for z in plan(daten, erledigt, jetzt):
        if z["status"] != "araber" and z.get("zeit"):
            je.setdefault(z["rennen"].split("C")[0], []).append(z)
    out = []
    for reunion, zs in sorted(je.items()):
        erstes = min(mins(z["zeit"]) for z in zs)
        offen = [z["rennen"] for z in zs if z["status"] == "offen"]
        wartet = [z["rennen"] for z in zs if z["status"] == "kein_festkurs"]
        if offen:
            t, grund = now + SOFORT_MIN, f"{len(offen)} offene Rennen"
        elif wartet and erstes > now:
            ziel = erstes - VORLAUF_MIN
            t, grund = ((ziel, f"{VORLAUF_MIN} min vor dem ersten Rennen ({hhmm(erstes)})") if ziel > now + SOFORT_MIN
                        else (now + WIEDERHOLEN_MIN, f"noch keine Festkurse, erstes Rennen {hhmm(erstes)}"))
        else:
            t, grund = None, ("erstes Rennen gelaufen, keine Festkurse" if wartet else "nichts offen")
        out.append({"reunion": reunion, "bahn": zs[0].get("bahn"), "erstes_rennen": hhmm(erstes), "offen": offen,
                    "ohne_festkurs": wartet, "start": hhmm(t) if t is not None else None, "grund": grund})
    mit = [x for x in out if x["start"]]
    if not mit:
        return {"start": None, "grund": "kein weiterer Durchgang nötig", "je_reunion": out}
    b = min(mit, key=lambda x: x["start"])
    datum = str(daten.get("date") or datetime.now(PARIS).strftime("%Y-%m-%d"))[:10]
    return {"start": f"{datum}T{b['start']}:00[Europe/Paris]", "grund": f"{b['reunion']} {b['bahn'] or ''}: {b['grund']}".strip(),
            "je_reunion": out}


# ---------------------------------------------------------------- Zusammenführen

def _zahl(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def rennen_pruefen(r: dict) -> dict:
    """Ergebnis eines Subagenten prüfen und vereinheitlichen; ValueError bei unbrauchbarem Inhalt."""
    if not r.get("race_id"):
        raise ValueError("race_id fehlt")
    st = r.get("status", "bearbeitet")
    if st not in STATUS:
        raise ValueError(f"{r['race_id']}: Status {st!r} unbekannt")
    kand = []
    for k in r.get("kandidaten") or []:
        u = str(k.get("urteil", "")).lower()
        if u not in URTEILE:
            raise ValueError(f"{r['race_id']} Nr. {k.get('no')}: Urteil {u!r} (erlaubt: wette, klein, nein)")
        fk, mq = _zahl(k.get("fk")), _zahl(k.get("mq"))      # mq (Mindestquote) nur noch in alten Dateien
        if u != "nein" and not (fk and fk > 1):
            raise ValueError(f"{r['race_id']} Nr. {k.get('no')}: Festkurs fehlt")
        sp = k.get("spanne") or []
        kand.append({
            "no": int(k["no"]), "horse": k.get("horse"), "urteil": u, "einheiten": URTEILE[u],
            "fk": fk, "mq": mq, "spanne": [_zahl(x) for x in sp][:2] if sp else None,
            "p_modell": _zahl(k.get("p_modell")), "value": _zahl(k.get("value")),
            "pro": [str(x) for x in k.get("pro") or []], "gegen": [str(x) for x in k.get("gegen") or []],
            "fragen": [str(x) for x in k.get("fragen") or []], "ausschlag": str(k.get("ausschlag") or ""),
            "anker": str(k.get("anker") or ""),
            "leitfrage": k.get("leitfrage") if isinstance(k.get("leitfrage"), dict) else None,
            "pruefung": str(k.get("pruefung") or ""),
            "urteil_vor_pruefung": str(k.get("urteil_vor_pruefung") or "").lower() or None,
        })
    if st == "bearbeitet" and not kand:
        raise ValueError(f"{r['race_id']}: bearbeitet, aber ohne Kandidaten")
    return {"race_id": str(r["race_id"]), "status": st, "vergleich": str(r.get("vergleich") or ""),
            "hinweis": str(r.get("hinweis") or ""), "kandidaten": kand, "massstab": _massstab(r)}


PRUEF_REGELN = """Was `pruefen` verlangt (den Code nicht lesen, diese Liste genügt):
- je Kandidat: no, horse, urteil (wette/klein/nein), fk, spanne [von, bis], p_modell, value, pro, gegen, fragen,
  anker (ein Satz), leitfrage {referenzlauf: JJJJ-MM-TT oder "keiner", ref_arr, elle_arr, massstab_arr: [je Maßstab]},
  ausschlag (nennt eine Kennung oder „Ermessen“);
- nur Kennungen aus SKILL.md/EINSICHTEN.md; elle_arr = Wert hinter „zu #…“ beim Kandidaten in der Zeile „Leitfrage“
  (bester Referenzlauf der übrigen Kandidaten und Maßstäbe; null, wenn dort „keine Elle“ steht), referenzlauf ein
  Lauf des Pferdes im Blatt;
- wette/klein: Festkurs über dem oberen Rand der Spanne;
- Kennung mit Veto unter gegen oder im ausschlag: urteil nein; mit Deckel: höchstens klein – außer der ausschlag
  nennt die Ausnahme mit dem Wort „Ausnahme“;
- nach einer Prüfung: urteil nie über urteil_vor_pruefung, eine Senkung braucht einen Befund in pruefung."""


SKILL_ORDNER = Path(__file__).resolve().parent / ".claude" / "skills" / "rennkarten-durchgang-neu"
KENNUNG = re.compile(r"\b[FGPU]-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
ZITAT_FELDER = ("pro", "gegen", "fragen", "ausschlag")


STILLGELEGT_KOPF = "## Stillgelegte Kennungen"


def _skilltexte(ordner: str | Path) -> tuple[str, str]:
    """Text von SKILL.md und EINSICHTEN.md, jeweils ohne den Abschnitt der stillgelegten Kennungen, und dieser Abschnitt."""
    aktiv, still = [], ""
    for name in ("SKILL.md", "EINSICHTEN.md"):
        text = (Path(ordner) / name).read_text(encoding="utf-8")
        i = text.find(STILLGELEGT_KOPF)
        if i >= 0:
            j = text.find("\n## ", i + len(STILLGELEGT_KOPF))
            still += text[i:] if j < 0 else text[i:j]
            text = text[:i] + ("" if j < 0 else text[j:])
        aktiv.append(text)
    return "\n".join(aktiv), still


def kennungen(ordner: str | Path = SKILL_ORDNER) -> set[str]:
    """Alle gültigen Regelkennungen aus SKILL.md und EINSICHTEN.md (in Backticks, z. B. `G-AUSRUESTUNG-WEG`);
    stillgelegte zählen nicht."""
    text, _ = _skilltexte(ordner)
    alle = {m for m in re.findall(r"`([FGPU]-[A-Z0-9-]+)`", text) if KENNUNG.fullmatch(m)}
    return alle - set(stillgelegt(ordner)) - gestrichen(ordner)


def stillgelegt(ordner: str | Path = SKILL_ORDNER) -> dict[str, str]:
    """Zusammengefasste Einsichten: stillgelegte Kennung → Kennung, unter der sie weiterzählt."""
    _, still = _skilltexte(ordner)
    return dict(re.findall(r"`([FGPU]-[A-Z0-9-]+)`\s*→\s*`([FGPU]-[A-Z0-9-]+)`", still))


def gestrichen(ordner: str | Path = SKILL_ORDNER) -> set[str]:
    """Gestrichene Regeln ohne Nachfolger (`ALT` → gestrichen): werden nicht mehr zitiert, zählen unter keiner anderen."""
    _, still = _skilltexte(ordner)
    return set(re.findall(r"`([FGPU]-[A-Z0-9-]+)`\s*→\s*gestrichen", still))


VERMERK = re.compile(r"`([FGPU]-[A-Z0-9-]+)` \*\*(Veto|Deckel)\*\*")


def vermerke(ordner: str | Path = SKILL_ORDNER) -> dict[str, str]:
    """Veto und Deckel je Kennung aus EINSICHTEN.md (Vermerk direkt hinter der Kennung, z. B. `G-ARR-UNTER` **Deckel**):
    Kennung → "Veto" oder "Deckel". Veto = Urteil nein, Deckel = höchstens klein (außer benannter Ausnahme)."""
    text, _ = _skilltexte(ordner)
    return dict(VERMERK.findall(text))


def zitierte(k: dict) -> dict[str, list[str]]:
    """Kennungen, die ein Kandidat in Pro, Gegen, Fragezeichen und Ausschlag zitiert (Reihenfolge wie im Text)."""
    out = {}
    for f in ZITAT_FELDER:
        saetze = k.get(f) or []
        saetze = [saetze] if isinstance(saetze, str) else saetze
        out[f] = [m for s in saetze for m in KENNUNG.findall(str(s))]
    return out


def _felder_der_seite(kennung: str) -> tuple[str, ...]:
    """Wo eine Kennung als Veto oder Deckel greift: P-Kennungen unter Pro, alle anderen unter Gegen; immer im Ausschlag."""
    return ("pro", "ausschlag") if kennung.startswith("P-") else ("gegen", "ausschlag")


def _blatt():
    """Das Skript blatt.py des Skills (Elle der Leitfrage wie im Blatt), einmal geladen."""
    if "blatt" not in sys.modules:
        import importlib.util
        pfad = Path(__file__).resolve().parent / ".claude" / "skills" / "rennkarten-durchgang-neu" / "scripts" / "blatt.py"
        spec = importlib.util.spec_from_file_location("blatt", pfad)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["blatt"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["blatt"]


def _leitfrage_pruefen(wo: str, lf, kandidat: dict | None, rennen: dict | None) -> None:
    """Feld leitfrage = {referenzlauf: Datum JJJJ-MM-TT oder "keiner", ref_arr, elle_arr, massstab_arr}; mit Karte
    zusätzlich die Elle (bester Referenzlauf der übrigen Kandidaten und Maßstäbe, wie im Blatt) und ob der
    Referenzlauf ein Lauf des Pferdes ist."""
    muster = ('leitfrage {"referenzlauf": "JJJJ-MM-TT" oder "keiner", "ref_arr": Zahl oder null, "elle_arr": Zahl oder '
              'null, "massstab_arr": [Zahl oder null je Maßstab]} – Werte aus der Zeile „Leitfrage“ im Rennkopf des Blatts')
    if not isinstance(lf, dict) or not {"referenzlauf", "ref_arr", "elle_arr", "massstab_arr"} <= set(lf):
        raise ValueError(f"{wo}: {muster}")
    ref = str(lf["referenzlauf"] or "keiner").strip()
    if ref != "keiner" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ref):
        raise ValueError(f"{wo}: leitfrage.referenzlauf {ref!r} ist weder ein Datum JJJJ-MM-TT noch „keiner“")
    if ref != "keiner" and _zahl(lf["ref_arr"]) is None:
        raise ValueError(f"{wo}: leitfrage.ref_arr fehlt (ARR ber. des Referenzlaufs {ref})")
    top = _zahl(lf["elle_arr"])
    if top is None and lf["elle_arr"] is not None:
        raise ValueError(f"{wo}: leitfrage.elle_arr ist keine Zahl (Elle aus der Zeile „Leitfrage“ oder null)")
    ms = lf["massstab_arr"]
    if not (ms is None or _zahl(ms) is not None or (isinstance(ms, list) and all(x is None or _zahl(x) is not None for x in ms))):
        raise ValueError(f"{wo}: leitfrage.massstab_arr muss eine Liste mit Zahl oder null je Maßstab sein")
    if rennen is None:
        return
    if kandidat is not None:
        b = _blatt()
        soll = b.elle(rennen, b.gegner_pool(rennen), ohne=kandidat.get("no"))
        if (soll is None) != (top is None) or (soll and abs(soll[0] - top) > 0.15):
            raise ValueError(f"{wo}: leitfrage.elle_arr {lf['elle_arr']} passt nicht zur Karte "
                             f"(Elle {'keine' if soll is None else f'{soll[0]:.1f} (#{soll[1]})'})")
    if ref != "keiner" and kandidat is not None:
        laeufe = {str(f.get("date"))[:10] for f in kandidat.get("form_lines") or []}
        if laeufe and ref not in laeufe:
            raise ValueError(f"{wo}: leitfrage.referenzlauf {ref} ist kein Lauf dieses Pferdes im Blatt")


def rennen_pruefen_streng(r: dict, bekannt: set[str] | None = None, karte: dict | None = None,
                          vermerk: dict[str, str] | None = None) -> dict:
    """Wie rennen_pruefen, dazu: nur bekannte Kennungen; jeder Ausschlag nennt eine Kennung oder „Ermessen“; je Kandidat
    anker und leitfrage; Wette und Kleine Wette mit Kursspanne und Festkurs über ihrem oberen Rand; Veto verlangt
    „nein“, Deckel schließt „wette“ aus (außer der Ausschlag nennt eine „Ausnahme“); ein geprüftes Urteil liegt nie
    über dem Urteil vor der Prüfung. Mit ``karte`` (Kartendaten) zusätzlich der Abgleich der Leitfrage mit der Karte."""
    out = rennen_pruefen(r)
    bekannt = kennungen() if bekannt is None else bekannt
    vermerk = vermerke() if vermerk is None else vermerk
    rennen = next((x for x in kartenspeicher.rennen(karte) if str(x.get("race_id")) == out["race_id"]), None) if karte else None
    if karte is not None and rennen is None:
        raise ValueError(f"{out['race_id']}: Rennen nicht in der Karte")
    roh = {int(k["no"]): k for k in r.get("kandidaten") or []}
    for k in out["kandidaten"]:
        wo = f"{out['race_id']} Nr. {k['no']}"
        z = zitierte(k)
        fremd = sorted({x for f in ZITAT_FELDER for x in z[f]} - bekannt)
        if fremd:
            raise ValueError(f"{wo}: unbekannte Kennung {', '.join(fremd)} (nur Kennungen aus SKILL.md/EINSICHTEN.md)")
        if not z["ausschlag"] and "ermessen" not in k["ausschlag"].lower():
            raise ValueError(f"{wo}: Ausschlag nennt weder Kennung noch „Ermessen“")
        if not k["anker"].strip():
            raise ValueError(f"{wo}: anker fehlt (ein Satz: fairer Modellkurs, Festkurs und was die Spanne verschiebt)")
        pferd = next((x for x in (rennen or {}).get("runners") or [] if int(x.get("no") or -1) == k["no"]), None)
        _leitfrage_pruefen(wo, roh[k["no"]].get("leitfrage"), pferd, rennen)
        u, ausnahme = k["urteil"], "ausnahme" in k["ausschlag"].lower()
        if u != "nein":
            sp = k.get("spanne") or []
            if len(sp) != 2 or None in sp or sp[0] > sp[1]:
                raise ValueError(f"{wo}: {u} ohne Kursspanne [von, bis]")
            if not k["fk"] > sp[1]:
                raise ValueError(f"{wo}: {u}, aber Festkurs {k['fk']:g} liegt nicht über der Kursspanne {sp[0]:g}–{sp[1]:g}"
                                 " – gewettet wird nur, wenn der Festkurs klar darüber liegt; sonst Urteil nein")
        for kennung, art in sorted(vermerk.items()):
            if not any(kennung in z[f] for f in _felder_der_seite(kennung)) or ausnahme:
                continue
            if art == "Veto" and u != "nein":
                raise ValueError(f"{wo}: {kennung} trägt ein Veto – Urteil nein, oder der Ausschlag nennt die Ausnahme mit "
                                 "dem Wort „Ausnahme“ und ihrem Grund; trifft nur die mildere Stufe der Einsicht zu, die "
                                 "Kennung unter Fragezeichen zitieren")
            if art == "Deckel" and u == "wette":
                raise ValueError(f"{wo}: {kennung} trägt einen Deckel – höchstens klein, oder der Ausschlag nennt die "
                                 "Ausnahme mit dem Wort „Ausnahme“ und ihrem Grund; trifft nur die mildere Stufe der "
                                 "Einsicht zu, die Kennung unter Fragezeichen zitieren")
        vor = k.get("urteil_vor_pruefung")
        if vor is not None:
            if vor not in URTEILE:
                raise ValueError(f"{wo}: urteil_vor_pruefung {vor!r} (erlaubt: wette, klein, nein)")
            if URTEILE[u] > URTEILE[vor]:
                raise ValueError(f"{wo}: die Prüfung darf ein Urteil nur senken ({vor} → {u})")
            if u != vor and not k["pruefung"].strip():
                raise ValueError(f"{wo}: Urteil gesenkt ({vor} → {u}) ohne Befund im Feld pruefung")
    return out


def _massstab(r: dict) -> list[dict]:
    """Vergleichsmaßstäbe des Rennens (die zwei Besten im Festkurs ohne Kandidaten): nur Vergleich, nie ein
    Claude-Tipp. Ein einzelnes Objekt (früheres Format) wird zur Liste."""
    ms = r.get("massstab") or []
    if isinstance(ms, dict):
        ms = [ms]
    if len(ms) > MASSSTAEBE:
        raise ValueError(f"{r['race_id']}: {len(ms)} Maßstäbe (höchstens {MASSSTAEBE})")
    out = []
    for m in ms:
        try:
            no = int(m["no"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{r['race_id']}: Maßstab ohne gültige Nummer") from None
        out.append({"no": no, "horse": m.get("horse"), "fk": _zahl(m.get("fk")), "befund": str(m.get("befund") or "")})
    return out


SKILL_ORDNER = Path(__file__).resolve().parent / ".claude" / "skills" / "rennkarten-durchgang-neu"


def skill_fassung(ordner: Path = SKILL_ORDNER) -> str | None:
    """Kennung der Skill-Fassung: die ersten 12 Stellen von sha256 über Pfad und Inhalt aller Dateien des
    Skill-Ordners (ohne __pycache__). Gleicher Inhalt = gleiche Kennung, egal welcher Commit oder Branch; die
    Lernschleife trennt damit Champion und Herausforderer. None, wenn der Ordner fehlt."""
    import hashlib
    ordner = Path(ordner)
    if not ordner.is_dir():
        return None
    h = hashlib.sha256()
    for f in sorted(x for x in ordner.rglob("*") if x.is_file() and "__pycache__" not in x.parts):
        h.update(f.relative_to(ordner).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:12]


def zusammenfuehren(datum: str, rennen: list[dict], stand: str | None = None, skill: str | None = None,
                    fassung: str | None = None) -> dict:
    stand = stand or datetime.now(PARIS).strftime("%Y-%m-%dT%H:%M%z")
    return {"datum": str(datum), "stand": stand, "skill": skill or "rennkarten-durchgang-neu",
            "skill_fassung": fassung or skill_fassung(), "rennen": [rennen_pruefen(r) for r in rennen]}


def dateiname(datum: str, stand: datetime | None = None) -> str:
    stand = stand or datetime.now(PARIS)
    return f"durchgang_{str(datum).replace('-', '')}_{stand:%H%M}.json"


# ---------------------------------------------------------------- Karte markieren

def anwenden(daten: dict, rennen: dict[str, dict]) -> int:
    """Urteile in die Kartendaten schreiben: je Starter ``claude`` = {urteil, kennzeichen, einheiten, fk, mq, spanne,
    p_modell, value, pro, gegen, fragen, anker, ausschlag, leitfrage, pruefung, urteil_vor_pruefung, stand}, je Rennen ``claude`` = {stand, vergleich}. Alte Urteile
    werden vorher entfernt. Rückgabe: Zahl der Starter mit Urteil."""
    n = 0
    for r in kartenspeicher.rennen(daten):
        r.pop("claude", None)
        for x in r.get("runners") or []:
            x.pop("claude", None)
        d = rennen.get(str(r.get("race_id")))
        if not d:
            continue
        r["claude"] = {"stand": d.get("stand"), "vergleich": d.get("vergleich") or ""}
        je_nr = {int(x["no"]): x for x in r.get("runners") or [] if x.get("no") is not None}
        for k in d.get("kandidaten") or []:
            x = je_nr.get(int(k["no"]))
            if x is None:
                continue
            x["claude"] = {**{f: k.get(f) for f in ("urteil", "einheiten", "fk", "mq", "spanne", "p_modell", "value",
                                                    "pro", "gegen", "fragen", "anker", "ausschlag", "leitfrage",
                                                    "pruefung", "urteil_vor_pruefung")},
                           "kennzeichen": KENNZEICHEN.get(k.get("urteil")), "stand": d.get("stand")}
            n += 1
    return n


def mit_durchgaengen(daten: dict, ordner: str | Path) -> dict:
    """Kopie der Kartendaten mit den Urteilen aller Durchgänge des Tages aus ``ordner`` (fürs Rendern der HTML;
    die gespeicherten Kartendaten und die Claude-JSONs bleiben ohne Urteile – der blinde Teil darf sie nie sehen)."""
    pf = dateien(ordner, daten.get("date") or "")
    if not pf:
        return daten
    d = copy.deepcopy(daten)
    anwenden(d, je_rennen(pf))
    return d


def html(daten: dict, template: str | Path) -> str:
    """Wie racecard.html: Template mit eingesetzten Daten als eigenständige Seite."""
    js = json.dumps(daten, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    seite = Path(template).read_text(encoding="utf-8").replace("/*__DATA__*/null", js, 1)
    return f'<!doctype html>\n<html lang="de">\n{seite}\n</html>\n'


def markieren(karte: str | Path, aus: str | Path, template: str | Path, pfade, titel: str = "Racecard heute") -> int:
    """Karte mit den Urteilen neu rendern (für das Artefakt „Racecard heute“; der Seitentitel wird zum Artefakt-Titel)."""
    daten = kartenspeicher.laden(karte)
    n = anwenden(daten, je_rennen(pfade))
    seite = re.sub(r"<title>.*?</title>", f"<title>{titel}</title>", html(daten, template), count=1, flags=re.S)
    Path(aus).write_text(seite, encoding="utf-8")
    return n


# ---------------------------------------------------------------- Ausgabe

def _q(x) -> str:
    return "–" if x is None else f"{x:g}".replace(".", ",")


def tabelle(pfade) -> str:
    """Claude-Tipps (NAP/BET) aller Durchgänge des Tages als Markdown-Tabelle, nach Startzeit der race_id sortiert."""
    zeilen = []
    for rid, r in sorted(je_rennen(pfade).items()):
        for k in r.get("kandidaten") or []:
            if k["urteil"] in KENNZEICHEN:
                sp = k.get("spanne") or [None, None]
                zeilen.append(f"| {rid[-4:]} | {k['no']} {k.get('horse') or ''} | **{KENNZEICHEN[k['urteil']]}** | "
                              f"{_q(k.get('fk'))} | {_q(sp[0])}–{_q(sp[1])} | {k.get('ausschlag') or ''} |")
    if not zeilen:
        return "Keine Claude-Tipps."
    return "\n".join(["| Rennen | Pferd | | FK | Spanne | Ausschlag |", "|---|---|---|---|---|---|", *zeilen])


# ---------------------------------------------------------------- CLI

def _opt(args: list[str], name: str, vorgabe=None):
    if name in args:
        i = args.index(name)
        v = args[i + 1]
        del args[i:i + 2]
        return v
    return vorgabe


def main(argv: list[str]) -> None:
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd, args = argv[1], argv[2:]
    if cmd == "plan":
        jetzt = _opt(args, "--jetzt")
        daten = kartenspeicher.laden(args[0])
        print(json.dumps(plan(daten, set(je_rennen(args[1:])), jetzt), ensure_ascii=False, indent=1))
    elif cmd == "naechster":
        jetzt = _opt(args, "--jetzt")
        print(json.dumps(naechster(kartenspeicher.laden(args[0]), set(je_rennen(args[1:])), jetzt), ensure_ascii=False, indent=1))
    elif cmd == "zusammenfuehren":
        datum, stand = _opt(args, "--datum"), _opt(args, "--stand")
        aus, quellen = args[0], args[1:]
        rennen, fehler = [], []
        for q in quellen:
            try:
                rennen.append(json.loads(Path(q).read_text(encoding="utf-8")))
            except (OSError, ValueError) as e:
                fehler.append(f"{q}: {e}")
        d = zusammenfuehren(datum, rennen, stand)
        Path(aus).write_text(json.dumps(d, ensure_ascii=False, indent=0), encoding="utf-8")   # ohne Einrückung: wird in Drive als Text hochgeladen
        print(json.dumps({"datei": aus, "rennen": len(d["rennen"]), "unlesbar": fehler}, ensure_ascii=False))
    elif cmd == "markieren":
        tpl = _opt(args, "--template", str(Path(__file__).with_name("racecard_template.html")))
        n = markieren(args[0], args[1], tpl, args[2:])
        print(json.dumps({"datei": args[1], "urteile": n}))
    elif cmd == "tabelle":
        print(tabelle(args))
    elif cmd == "pruefen":
        karte = _opt(args, "--karte")
        r = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        try:
            out = rennen_pruefen_streng(r, karte=kartenspeicher.laden(karte) if karte else None)
        except ValueError as e:
            raise SystemExit(f"FEHLER {e}\n{PRUEF_REGELN}") from None
        print(f"ok {out['race_id']}: {len(out['kandidaten'])} Kandidaten")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)

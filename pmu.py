"""
PMU-Programm als Ausgangspunkt.

Das PMU-Programm ist die Wahrheit darüber, welche Rennen es gab:
    meetings(tag)   -> alle französischen Galopp-Veranstaltungen eines Tages
                       (auf Wunsch nur Flachrennen, nur bereits gelaufene)
    starter(...)    -> Rennen- und Starterzeilen (Jockey, Trainer, Quote, Einlauf …)

Erst danach wird bei France Galop geschaut, ob es zu einem Rennen ein
Tracking-PDF gibt (siehe france_galop.py).

Hinweis: Die PMU-Schnittstelle ist nicht offiziell dokumentiert. Nur für
private Auswertung nutzen und nicht im Sekundentakt abfragen.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

PARIS = ZoneInfo("Europe/Paris")

PROGRAMM_URLS = [
    "https://online.turfinfo.api.pmu.fr/rest/client/61/programme/{d}",
    "https://offline.turfinfo.api.pmu.fr/rest/client/7/programme/{d}",
    "https://online.turfinfo.api.pmu.fr/rest/client/1/programme/{d}",
]
PARTICIPANTS_URLS = [
    "https://online.turfinfo.api.pmu.fr/rest/client/61/programme/{d}/R{r}/C{c}/participants",
    "https://offline.turfinfo.api.pmu.fr/rest/client/7/programme/{d}/R{r}/C{c}/participants",
]
HEADERS = {"User-Agent": "Mozilla/5.0 (private racing analysis)"}

TROT = {"ATTELE", "MONTE", "TROT_ATTELE", "TROT_MONTE"}
FRANKREICH = {"FRA", "FR", "FRANCE"}
PUFFER_MIN = 25          # so lange nach dem angesetzten Start gilt ein Rennen als noch nicht gelaufen

LETZTER_FEHLER = ""      # Diagnose, wenn das Programm nicht erreichbar war


# --------------------------------------------------------------------------
# Kleinkram
# --------------------------------------------------------------------------
# PMU nennt dieselbe Bahn mal "CHANTILLY", mal "HIPPODROME DE CHANTILLY",
# mal "HIPPODROME DU LION D'ANGERS" (wo der Artikel eigentlich "LE" lautet).
# Vorsatz und führende Artikel müssen deshalb einheitlich weg, sonst findet die
# Codetabelle dieselbe Bahn unter zwei Namen nicht wieder.
PRAEFIX = re.compile(r"^HIPP(?:ODROME)?\s+")
ARTIKEL = re.compile(r"^(?:DE|DU|DES|D|LE|LA|LES|L)\s+")


def norm(name: str) -> str:
    """Bahnname vereinheitlichen: Akzente, Sonderzeichen, den Vorsatz "Hippodrome"
    und führende Artikel entfernen.
    'Hippodrome du Lion d\'Angers' und 'Le Lion-d\'Angers' -> 'LION D ANGERS'."""
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    s = re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", s.upper())).strip()
    roh = s
    s = PRAEFIX.sub("", s)
    while True:                       # "DE LA TESTE DE BUCH" -> "TESTE DE BUCH"
        gekuerzt = ARTIKEL.sub("", s, count=1)
        if gekuerzt == s:
            break
        s = gekuerzt
    return s.strip() or roh


def norm_code(code) -> str:
    """Bahncode vereinheitlichen – nur Großschreibung und Leerzeichen weg.
    Sonderzeichen bleiben: Saint-Malo hat den Code 'S-M'."""
    return re.sub(r"\s+", "", str(code or "")).upper()


def bahn_name(hip: dict) -> str:
    """Einheitlicher Bahnname. Der lange Name ist der aussagekräftigere
    ("TOULOUSE LA CEPIERE" statt "LA CEPIERE"); die Zuordnung in der Codetabelle
    hängt ohnehin am PMU-Bahncode, nicht am Namen."""
    return norm(hip.get("libelleLong") or hip.get("libelleCourt") or "?")


def heute() -> date:
    """Heutiges Datum in Frankreich – Colab läuft nach UTC und wäre spätabends einen Tag zurück."""
    return datetime.now(PARIS).date()


def tage_rueckwaerts(start, ende=None):
    """Tage von ende (Vorgabe: heute) rückwärts bis start – neueste zuerst."""
    d1 = pd.to_datetime(ende).date() if ende else heute()
    d0 = pd.to_datetime(start).date()
    d = d1
    while d >= d0:
        yield d
        d -= timedelta(days=1)


def _g(d, *keys):
    """Sicher verschachtelt lesen: _g(x, 'a', 'b') = x['a']['b'] oder None."""
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _json(session: requests.Session, urls: list[str], *, runden: int = 2, timeout: float = 30, **fmt):
    """Erste Adresse, die JSON liefert. None = keine erreichbar."""
    global LETZTER_FEHLER
    fehler = []
    for runde in range(runden):
        for u in urls:
            kurz = u.split("//")[1].split(".")[0] + "/" + u.split("/client/")[1].split("/")[0]
            try:
                r = session.get(u.format(**fmt), headers=HEADERS, timeout=timeout)
                if r.ok and r.text.lstrip()[:1] in ("{", "["):
                    LETZTER_FEHLER = ""
                    return r.json()
                fehler.append(f"{kurz}: HTTP {r.status_code}")
            except (requests.RequestException, ValueError) as e:
                fehler.append(f"{kurz}: {type(e).__name__}")
        if runde + 1 < runden:
            time.sleep(5)
    LETZTER_FEHLER = "; ".join(fehler[-len(urls):])
    return None


# --------------------------------------------------------------------------
# Programm eines Tages
# --------------------------------------------------------------------------
def ist_galopp(c: dict) -> bool:
    disc = {str(c.get("discipline") or "").upper(), str(c.get("specialite") or "").upper()}
    return not (disc & TROT)


def ist_flach(c: dict) -> bool:
    disc = f"{c.get('discipline') or ''} {c.get('specialite') or ''}".upper()
    return "PLAT" in disc


def ist_gelaufen(c: dict, tag: date, jetzt: datetime | None = None) -> bool:
    """Ist das Rennen wirklich schon gelaufen? Abgesagte Rennen zählen nicht."""
    jetzt = jetzt or datetime.now(PARIS)
    st = str(c.get("statut") or "").upper()
    if "ANNUL" in st:
        return False
    if c.get("ordreArrivee"):
        return True
    if any(k in st for k in ("ARRIVEE", "FIN_COURSE", "COURSE_ARRETEE")):
        return True
    t = c.get("heureDepart")
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t / 1000, PARIS) + timedelta(minutes=PUFFER_MIN) <= jetzt
    return tag < jetzt.date()


def meetings(tag: date, session: requests.Session, *, nur_flach: bool = True,
             nur_gelaufen: bool = True) -> list[dict] | None:
    """Französische Galopp-Veranstaltungen eines Tages.

    [{'hippodrome': 'DIEPPE', 'pmu_code': 'DIE', 'reunion': 3,
      'races': [1, 2, ...], 'courses': [<rohdaten>, ...]}, ...]
    None = PMU-Programm nicht erreichbar (Tag wird später erneut versucht).
    """
    data = _json(session, PROGRAMM_URLS, d=tag.strftime("%d%m%Y"))
    if data is None or "programme" not in data:
        return None
    jetzt = datetime.now(PARIS)
    out = []
    for reu in data.get("programme", {}).get("reunions", []):
        if ((reu.get("pays") or {}).get("code") or "FRA").upper() not in FRANKREICH:
            continue
        hip = reu.get("hippodrome") or {}
        name = bahn_name(hip)
        reunion = reu.get("numOfficiel") or reu.get("numExterne")
        if reunion is None:
            continue
        courses = []
        for c in reu.get("courses", []):
            if not ist_galopp(c):
                continue
            if nur_flach and not ist_flach(c):
                continue
            if nur_gelaufen and not ist_gelaufen(c, tag, jetzt):
                continue
            if c.get("numOrdre") or c.get("numExterne"):
                courses.append(c)
        if courses:
            out.append({
                "hippodrome": name,
                "hippodrome_pmu": hip.get("libelleLong") or hip.get("libelleCourt") or "",
                "pmu_code": hip.get("code") or "",
                "reunion": int(reunion),
                "courses": courses,
                "races": sorted(int(c.get("numOrdre") or c.get("numExterne")) for c in courses),
            })
    return out


def race_no(c: dict) -> int:
    return int(c.get("numOrdre") or c.get("numExterne"))


def race_id(tag: date, m: dict, c: dict) -> str:
    """Eindeutig und unabhängig vom France-Galop-Code: '20260919R3C5'."""
    return f"{tag.strftime('%Y%m%d')}R{m['reunion']}C{race_no(c)}"


# --------------------------------------------------------------------------
# Rennen- und Starterzeilen
# --------------------------------------------------------------------------
def _kg(x):
    if x in (None, ""):
        return None
    x = float(x)
    return x / 10 if x > 200 else x          # PMU liefert Gewicht meist in Hektogramm (585 = 58,5 kg)


def race_row(tag: date, m: dict, c: dict) -> dict:
    t = c.get("heureDepart")
    return {
        "race_id": race_id(tag, m, c),
        "date": tag.strftime("%Y%m%d"),
        "hippodrome": m["hippodrome"],
        "pmu_code": m["pmu_code"],
        "reunion": m["reunion"],
        "race_no": race_no(c),
        "race_name": c.get("libelle"),
        "post_time": (datetime.fromtimestamp(t / 1000, PARIS).strftime("%H:%M")
                      if isinstance(t, (int, float)) else None),
        "discipline": c.get("discipline"), "specialite": c.get("specialite"),
        "statut": c.get("statut"),
        "distance_m": c.get("distance"), "corde": c.get("corde"), "parcours": c.get("parcours"),
        "track_type": c.get("typePiste"),
        "prize_eur": c.get("montantPrix"),
        "categorie": c.get("categorieParticularite"), "conditions_age": c.get("conditionAge"),
        "conditions_sexe": c.get("conditionSexe"),
        "going": _g(c, "penetrometre", "intitule"), "going_value": _g(c, "penetrometre", "valeurMesure"),
        "runners_declared": c.get("nombreDeclaresPartants"),
        "finish_order": " - ".join(str(x[0]) if isinstance(x, list) and x else str(x)
                                   for x in (c.get("ordreArrivee") or [])),
    }


def runner_row(rid: str, p: dict) -> dict:
    return {
        "race_id": rid,
        "saddle_no": p.get("numPmu"),
        "horse": p.get("nom"),
        "status": p.get("statut"),
        "age": p.get("age"), "sex": p.get("sexe"),
        "jockey": p.get("driver") or p.get("jockey"),
        "trainer": p.get("entraineur"), "owner": p.get("proprietaire"),
        "breeder": p.get("eleveur"),
        "draw": p.get("placeCorde"),
        # getragenes Gewicht (mit Erlaubnis des Reiters); poidsConditionMonte fehlt, wenn es der Zuteilung entspricht
        "weight_kg": _kg(p.get("poidsConditionMonte") or p.get("handicapPoids")),
        "weight_assigned_kg": _kg(p.get("handicapPoids") or p.get("poidsConditionMonte")),   # zugeteiltes Gewicht
        "rating": p.get("handicapValeur"),
        "blinkers": p.get("oeilleres"),
        "form": p.get("musique"),
        "starts": p.get("nombreCourses"), "wins": p.get("nombreVictoires"), "places": p.get("nombrePlaces"),
        "earnings_eur": (_g(p, "gainsParticipant", "gainsCarriere") or 0) / 100 or None,
        "sire": p.get("nomPere"), "dam": p.get("nomMere"), "dam_sire": p.get("nomPereMere"),
        "odds_final": _g(p, "dernierRapportDirect", "rapport"),
        "odds_morning": _g(p, "dernierRapportReference", "rapport"),
        "finish_pos": p.get("ordreArrivee"),
        "dist_prev_label": (_g(p, "distanceChevalPrecedent", "libelleCourt")
                            or _g(p, "distanceChevalPrecedent", "libelleLong")
                            or (p.get("distanceChevalPrecedent")
                                if isinstance(p.get("distanceChevalPrecedent"), str) else None)
                            or p.get("ecart")),
        "incident": p.get("incident"),
        "silks_url": p.get("urlCasaque"),
        "comment": _g(p, "commentaireApresCourse", "texte"),
    }


def starter(tag: date, session: requests.Session, meets: list[dict], *,
            pause: float = 0.3) -> tuple[list[dict], list[dict]]:
    """Rennen- und Starterzeilen für die übergebenen Veranstaltungen."""
    d = tag.strftime("%d%m%Y")
    races, runners = [], []
    for m in meets:
        for c in m["courses"]:
            row = race_row(tag, m, c)
            races.append(row)
            data = _json(session, PARTICIPANTS_URLS, runden=1, d=d, r=m["reunion"], c=race_no(c))
            time.sleep(pause)
            for p in (data or {}).get("participants", []):
                runners.append(runner_row(row["race_id"], p))
    return races, runners


# --------------------------------------------------------------------------
# Frühere Läufe der Starter (performances-detaillees): auch Rennen, die nicht im PMU-Programm stehen (PMH-Provinz-
# rennen wie Aurillac, Jarnac, La Roche-Posay; Ausland; Hindernis) – je Starter die letzten fünf
# --------------------------------------------------------------------------
PERF_URLS = [u.replace("/participants", "/performances-detaillees/pretty") for u in PARTICIPANTS_URLS]


def _lokales_datum(ms, offset) -> str | None:
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp((ms + (offset or 0)) / 1000, timezone.utc).strftime("%Y-%m-%d")


def perf_zeilen(quelle_race_id: str, data: dict | None) -> list[dict]:
    """Zeilen aus einer performances-detaillees-Antwort: je Starter (Quelle: race_id + Startnummer) und früherem
    Lauf Datum, Bahn, Disziplin, Preisgeld, Distanz, Starterzahl, Boden und das eigene Ergebnis."""
    out = []
    for p in (data or {}).get("participants", []) or []:
        for c in p.get("coursesCourues", []) or []:
            ich = next((x for x in c.get("participants", []) or [] if x.get("itsHim")), None)
            if ich is None:
                continue
            pl = ich.get("place") or {}
            # PLACE = Platz 1–5 mit Nummer; NON_PLACE = im Ziel ab Platz 6 (Nummer meist leer); sonst nicht im Ziel
            ok = str(pl.get("statusArrivee") or "").upper() in ("PLACE", "NON_PLACE")
            sieger = next((x.get("nomCheval") for x in c.get("participants", []) or []
                           if (x.get("place") or {}).get("place") == 1), None)
            # die ersten fünf (Platz, Name, Abstand zum Vordermann, Jockey, Gewicht) und daraus Längen zum Sieger
            top = sorted(([(x.get("place") or {}).get("place"), x.get("nomCheval"),
                           _g(x, "distanceAvecPrecedent", "rawValue"), x.get("nomJockey"), x.get("poidsJockey")]
                          for x in c.get("participants", []) or []
                          if isinstance((x.get("place") or {}).get("place"), (int, float))),
                         key=lambda t: (t[0], -(margin_to_lengths(t[2]) or 0.0)))   # totes Rennen: Ex-Aequo zuletzt
            zum_sieger, summe = {}, 0.0
            for k_, t in enumerate(top):
                if k_ and t[0] != top[k_ - 1][0]:          # gleicher Platz (totes Rennen): kein Abstand
                    summe += margin_to_lengths(t[2]) or 0.0
                zum_sieger[t[0]] = summe
            platz = pl.get("place") if isinstance(pl.get("place"), (int, float)) else None
            eigen = margin_to_lengths(_g(ich, "distanceAvecPrecedent", "rawValue"))
            hinter = (zum_sieger.get(platz) if platz is not None else
                      None if not top or str(pl.get("statusArrivee") or "").upper() != "NON_PLACE"
                      else max(zum_sieger.values()) + (eigen or 0.0))
            zweiter = next((margin_to_lengths(t[2]) for t in top if t[0] == 2), None)
            out.append({
                "quelle_race_id": quelle_race_id, "quelle_no": p.get("numPmu"), "horse": p.get("nomCheval"),
                "date": _lokales_datum(c.get("date"), c.get("timezoneOffset")),
                "hippodrome": c.get("hippodrome"), "race_name": c.get("nomPrix"),
                "discipline": c.get("discipline"), "prize_eur": c.get("allocation"),
                "distance_m": c.get("distance"), "n_runners": c.get("nbParticipants"),
                "going": c.get("etatTerrain"),
                "finish_pos": pl.get("place") if ok and isinstance(pl.get("place"), (int, float)) else None,
                "status_arrivee": pl.get("statusArrivee"),
                "jockey": ich.get("nomJockey"), "weight_kg": ich.get("poidsJockey"), "draw": ich.get("corde"),
                "blinkers": ich.get("oeillere"),
                "lengths_label": _g(ich, "distanceAvecPrecedent", "rawValue"), "sieger": sieger,
                # Längen zum Sieger: Platz 1–5 aus den Abständen der Pferde davor (Sieger: 0, Vorsprung in
                # margin_sieger); ab Platz 6 nur Untergrenze (Längen des 5. + eigener Abstand) in lengths_min
                "lengths_behind": hinter if platz is not None else None,
                "lengths_min": hinter if platz is None else None,
                "margin_sieger": zweiter if platz == 1 else None,
                "zeit_sieger_s": (c.get("tempsDuPremier") / 1000 if isinstance(c.get("tempsDuPremier"), (int, float))
                                  else None),
                "platzierte": json.dumps(top, ensure_ascii=False) if top else None,
            })
    return out


def externe_laeufe(tag: date, session: requests.Session, rennen, *, pause: float = 0.3) -> list[dict]:
    """Frühere Läufe aller Starter der Rennen eines Tages; rennen: [(race_id, Reunion, Rennnummer)]."""
    d = tag.strftime("%d%m%Y")
    out = []
    for rid, reunion, nr in rennen:
        data = _json(session, PERF_URLS, runden=1, d=d, r=int(reunion), c=int(nr))
        time.sleep(pause)
        out += perf_zeilen(str(rid), data)
    return out


# --------------------------------------------------------------------------
# Prognosen der PMU-Redaktion (nur vor dem Rennen verfügbar)
# --------------------------------------------------------------------------
PRONOSTIC_URLS = [u.replace("/participants", "/pronostics") for u in PARTICIPANTS_URLS]
PRONOSTIC_DETAIL_URLS = [u.replace("/participants", "/pronostics-detailles") for u in PARTICIPANTS_URLS]


def cote_dezimal(c) -> float | None:
    """Cote probable als Dezimalquote nach PMU-Lesart (Rückzahlung je 1 € Einsatz): '4/1' -> 4.0, '7/2' -> 3.5;
    Zahl -> Zahl."""
    if c is None:
        return None
    if isinstance(c, (int, float)):
        return float(c)
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)\s*", str(c))
    if m:
        a, b = (float(x.replace(",", ".")) for x in m.groups())
        return round(a / b, 2) if b else None
    try:
        return float(str(c).replace(",", "."))
    except ValueError:
        return None


def _nummer(d: dict):
    for k in ("numPmu", "num_partant", "numPartant", "numero", "num"):
        v = d.get(k)
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            return int(v)
    return None


def prognose(sel: dict | None, det: dict | None) -> dict:
    """Rohdaten von /pronostics und /pronostics-detailles ->
    {text, selection: [{no, rank, cote, cote_dec}], tips: [{source, nos}], cribles: {no|name: text}}."""
    sel, det = sel or {}, det or {}
    out = {"text": None, "selection": [], "tips": [], "cribles": {}, "cribles_ohne": []}
    for z in sel.get("selection") or []:
        if isinstance(z, dict) and _nummer(z) is not None:
            out["selection"].append({"no": _nummer(z), "rank": z.get("rang"), "cote": z.get("cote_prob"),
                                     "cote_dec": cote_dezimal(z.get("cote_prob"))})
    k = det.get("commentaire")
    out["text"] = (k.get("texte") if isinstance(k, dict) else k) or None
    for a in det.get("avis") or []:
        if isinstance(a, dict):
            nos = [_nummer(x) for x in a.get("pronostics") or [] if isinstance(x, dict) and _nummer(x) is not None]
            if nos:
                out["tips"].append({"source": " · ".join(filter(None, [a.get("societe"), a.get("journaliste")])),
                                    "nos": nos})
    for c in det.get("cribles") or []:
        if not isinstance(c, dict):
            continue
        txt = c.get("commentaire")
        txt = txt.get("texte") if isinstance(txt, dict) else txt
        if not txt:
            continue
        no = _nummer(c)
        if no is None:
            for v in c.values():                     # Nummer eventuell in einem Unterobjekt (z. B. participant)
                if isinstance(v, dict) and _nummer(v) is not None:
                    no = _nummer(v)
                    break
        if no is not None:
            out["cribles"][no] = txt
        else:
            out["cribles_ohne"].append({"name": c.get("nom") or c.get("cheval"), "text": txt})
    return out


def prognosen(tag: date, session: requests.Session, rennen: list[tuple[int, int]], *,
              pause: float = 0.2, timeout: float = 30, abbruch_leer: int | None = None) -> dict[tuple[int, int], dict]:
    """Prognosen je (Reunion, Rennen); fehlt beides, wird das Rennen ausgelassen. abbruch_leer: nach so vielen Rennen
    ohne Prognose zu Beginn den Tag aufgeben (Nachholen alter Tage: PMU hat dann gar keine mehr)."""
    d = tag.strftime("%d%m%Y")
    out = {}
    for k, (r, c) in enumerate(rennen):
        if abbruch_leer and k >= abbruch_leer and not out:
            break
        sel = _json(session, PRONOSTIC_URLS, runden=1, timeout=timeout, d=d, r=r, c=c)
        det = _json(session, PRONOSTIC_DETAIL_URLS, runden=1, timeout=timeout, d=d, r=r, c=c)
        time.sleep(pause)
        if sel or det:
            out[(int(r), int(c))] = prognose(sel if isinstance(sel, dict) else None,
                                            det if isinstance(det, dict) else None)
    return out


# --------------------------------------------------------------------------
# Abstände in Längen
# --------------------------------------------------------------------------
# Französische Abstandsangaben -> Längen (übliche Umrechnung)
SHORT_MARGINS = [
    (r"DEAD ?HEAT|DH|EX[ _-]*AEQUO|E ?P", 0.0),      # PMU schreibt "Ex-Aequo"
    (r"NEZ|NSE|NOSE", 0.05),
    (r"(COURTE|CTE|CT|C) ?TETE|SH(ORT)? ?HEAD|SHD", 0.1),
    (r"TETE|TET|HEAD|HD", 0.2),
    (r"(COURTE|CTE|CT|C) ?ENC(OLURE)?", 0.25),
    (r"ENC(OLURE)?|NECK|NK", 0.3),
    (r"LOIN|DIST(ANCE)?|DIS", 30.0),
]


def margin_to_lengths(label) -> float | None:
    """'NEZ' -> 0.05, '1 1/2' -> 1.5, '3/4 L' -> 0.75, '2L1/2' -> 2.5, 'LOIN' -> 30"""
    if label is None or (isinstance(label, float) and pd.isna(label)):
        return None
    t = unicodedata.normalize("NFKD", str(label)).encode("ascii", "ignore").decode().upper().strip()
    t = re.sub(r"\.", "", t)
    for pat, val in SHORT_MARGINS:
        if re.fullmatch(rf"(?:{pat})", t):
            return val
    t = re.sub(r"LONGUEURS?|LONG|LGS?|L(?![A-Z])", " ", t)     # Einheit entfernen
    t = t.replace(",", ".")
    t = re.sub(r"(\d)(\d/\d)", r"\1 \2", t.replace(" ", "")) if re.fullmatch(r"\d+ ?\d/\d", t.strip()) else t
    total, found = 0.0, False
    for part in t.split():
        m = re.fullmatch(r"(\d+)/(\d+)", part)
        if m:
            total += int(m[1]) / int(m[2]); found = True
        elif re.fullmatch(r"\d+(\.\d+)?", part):
            total += float(part); found = True
    return total if found else None


def laengen_zum_sieger(race_id: pd.Series, platz: pd.Series, abstand: pd.Series) -> pd.Series:
    """Längen zum Sieger aus den Abständen zum Vordermann. Totes Rennen: Alle auf demselben Platz bekommen denselben
    Wert – PMU nennt den Abstand nur bei einem Pferd, bei den anderen steht „Ex-Aequo“ (0), in beliebiger Reihenfolge.
    Fehlt ein Abstand, sind dieser Platz und alle dahinter unbekannt (NaN), ebenso alles ohne Sieger davor."""
    d = pd.DataFrame({"r": race_id, "p": pd.to_numeric(platz, errors="coerce"),
                      "l": pd.to_numeric(abstand, errors="coerce").astype(float)})
    d = d[d["r"].notna() & d["p"].notna()]
    if d.empty:
        return pd.Series(np.nan, index=race_id.index, dtype=float)
    g = d.assign(echt=d["l"].where(d["l"] > 0), fehlt=d["l"].isna()).groupby(["r", "p"]).agg(
        l=("echt", "max"), fehlt=("fehlt", "any")).reset_index()          # eine Zeile je Rennen und Platz, sortiert
    g["l"] = g["l"].mask(g["l"].isna() & ~g["fehlt"], 0.0).mask(g["p"] == 1, 0.0)
    ohne_sieger = g.groupby("r")["p"].transform("min") != 1
    luecke = g["l"].isna().groupby(g["r"]).cummax() | ohne_sieger
    g["cum"] = g["l"].fillna(0.0).groupby(g["r"]).cumsum().round(2).mask(luecke)
    cum = g.set_index(["r", "p"])["cum"].reindex(pd.MultiIndex.from_frame(d[["r", "p"]])).to_numpy()
    out = np.full(len(race_id), np.nan)
    out[(race_id.notna() & pd.to_numeric(platz, errors="coerce").notna()).to_numpy()] = cum
    return pd.Series(out, index=race_id.index)


def add_lengths(df: pd.DataFrame) -> pd.DataFrame:
    """lengths_prev = Abstand zum Vordermann, lengths_behind = Abstand zum Sieger (kumuliert), aus dist_prev_label.
    Auch für gespeicherte Tage (racecard.vorbereiten): So wirken Korrekturen hier auf die ganze Historie. Wo die
    Angabe fehlt, bleiben schon vorhandene Werte stehen."""
    if df.empty or "dist_prev_label" not in df.columns:
        return df
    df = df.copy()

    def vorhanden(c):
        return pd.to_numeric(df[c], errors="coerce") if c in df else pd.Series(np.nan, index=df.index)
    je_label = {x: margin_to_lengths(x) for x in df["dist_prev_label"].dropna().unique()}
    df["lengths_prev"] = pd.to_numeric(df["dist_prev_label"].map(je_label), errors="coerce").fillna(vorhanden("lengths_prev"))
    df["finish_pos"] = pd.to_numeric(df["finish_pos"], errors="coerce")
    df["lengths_behind"] = laengen_zum_sieger(df["race_id"], df["finish_pos"], df["lengths_prev"]).fillna(
        vorhanden("lengths_behind"))
    return df

"""Wettregel: Modell-Regel und Einsatz an einer Stelle.

Die gültige Wettregel steht mit Datum in ``wettregel.json`` (je Eintrag ``ab``, ``filter`` = Felder der
Dashboard-Vorgabe, ``einsatz``, ``schwellen``). Dieses Modul liest sie und entscheidet daraus

- die **Modell-Tipps** eines Rennens (``modell_tipps``): Modell-Rang ≤ rang_max (nach der Modell-Siegchance power.sieg,
  Gleichstand zählt), Value-Faktor power.wert ≥ vf_min, Value Festkurs × power.sieg − 1 ≥ 0 und Sieg-Festkurs;
  davon jedes mit Modell-Rang ≤ rang_immer, ein passendes mit höherem Rang nur mit dem höchsten Kelly-Anteil aller
  passenden (Gleichstand: kleinere Nummer). Zusätzlich (ab 14.12.2026, ``rang1_wert`` im Eintrag) jedes Pferd mit
  Modell-Rang 1 und Value > rang1_wert (0,0: Value über 0 %), auch ohne Value-Faktor ≥ vf_min; es zählt nicht beim
  Kelly-Vergleich für Rang 3 mit. Ist es schon nach der Regel oben ein Tipp, kommt keiner dazu. NAP/BET schließt
  der Aufrufer selbst aus.
- ab 16.12.2026 (Eintrag mit ``regel_ab``) statt der Regel oben die **Regel A/B** (``ab_rennen``, Parameter ``RegelAB``):
  A = Modell-Rang 1 mit Value > 0 und Value-Faktor ≥ vf_min, oder Modell-Rang 2 ebenso, wenn Rang 1 im Rennen keinen
  Value hat (fehlt er: kein Value); Rang 3+ nie, höchstens 1 je Rennen (bei Gleichstand im Modell-Rang alle gleichrangigen). B = A und Value-Anteil ≤ anteil_max, Value-Anteil
  = Pferde mit Modell-Rang ≥ 4 und Value > 0 ÷ max(Starter − 3, 1). Einsatz (``einsatz_ab``): A wie bisher
  max(⅛ Kelly, 1 %, 5 €), B min(max(⅛ Kelly, 1,5 %, 5 €), 3 %) der Bank. value_bets und das Dashboard rechnen dieselbe
  Regel (``value_bets.regel_spalten`` bzw. ``regelZeilen`` im Template); ein Test hält sie gleich.
- ab 21.12.2026 (Eintrag mit ``gold``) zusätzlich das **Gold-Pferd** (``gold_tipp``): unter den Pferden mit goldenem
  Rahmen der Karte (Value-Faktor power.wert ≥ gold.vf_min = 1,10) mit Value > 0 (Festkurs × power.sieg − 1) und
  Modell-Rang relativ (Rang − 1) ÷ (Starter − 1) ≤ gold.rang_rel_max = 0,5 (beste Hälfte) das mit dem besten Modell-Rang (Gleichstand: höherer Value-Faktor, dann kleinere Nummer); kein zweiter Tipp, wenn es schon A/B ist. Es trägt
  ``klasse`` "B" (Einsatz wie B) und ``gold`` True. Ab demselben Eintrag ``claude_tipps`` false: der Wett-Agent bekommt
  keine NAP/BET mehr (``Regel.claude_tipps``, ausloesen.py liest es).
- ab 23.12.2026 ohne Gold-Pferd, dafür **Modell C** (Eintrag mit ``top_vf``, ``top_vf_tipp``): das Pferd mit dem höchsten
  Value-Faktor unter denen mit Value > 0 und Value-Faktor ≥ top_vf.vf_min = 1,10 (Gleichstand: höherer Kelly-Anteil, dann
  kleinere Nummer; dieselbe Auswahl wie die Dashboard-Filter „höchstens 1 je Rennen nach Value-Faktor“, Value-Faktor ab 1,1).
  Gewettet nur, wenn sein Modell-Rang relativ ≤ top_vf.rang_rel_max = 0,5 ist (bessere Hälfte); sonst kein Tipp und kein
  Ersatz, ``markieren`` schreibt es mit ``beobachten`` True nur für die Karte (ebenso alle bei ``wetten`` false). Ist es
  schon A/B oder Gold, kommt keiner dazu (auch nicht der nächstbeste Value-Faktor); der Tipp trägt dann ``auch_c`` True.
  Sonst ``klasse`` "C" und ``top_vf`` True. Karte und Dashboard zeigen „C“. Einsatz am 23.12.2026 wie B, ab 24.12.2026
  (``regel_ab.bank_teil_c``/``deckel_c``) halbiert: min(max(⅛ Kelly, 0,75 %), 1,5 %) der Bank, aber immer mindestens 5 €.
- den **Einsatz** (``einsatz``): BET/MODELL max(Kelly-Teil × Kelly × Bank, Bank-Teil × Bank, Mindesteinsatz),
  NAP mit doppeltem Bank-Teil und Mindesteinsatz (Kelly-Teil nicht doppelt), auf volle Euro (halbe aufwärts).
  bet_multi.py im Wett-Agenten rechnet dieselbe Formel als eigene Kopie (läuft ohne Repo); ein Test hält beide gleich.

Wer es nutzt: der Wett-Agent (``agent_wettstar/ausloesen.py``), die Karte (``markieren`` schreibt je Starter
``power.modell_tipp`` und ``daten.wettregel`` in die Kartendaten, die HTML zeigt nur an) und das Value-Dashboard
(``value_bets`` setzt die Vorgabe aus ``dashboard_vorgabe``; ``regeln`` liefert die Tabelle aller Regeln mit Status und
Definition, die aktiven sind der Default, ``regel_parameter`` die Parameter für die Rückrechnung).

Nur Standardbibliothek.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

DATEI = Path(__file__).with_name("wettregel.json")
EINSATZ_VORGABE = {"kelly": 0.125, "bank_teil": 0.01, "mindest": 5.0, "nap_faktor": 2.0}


@dataclass(frozen=True)
class RegelAB:
    """Parameter der Regel A/B (wettregel.json ``regel_ab``)."""
    vf_min: float = 1.0          # Value-Faktor mindestens (Rang 1 und 2)
    anteil_max: float = 0.20     # B: Value-Anteil höchstens
    kelly: float = 0.125         # Kelly-Teil des Einsatzes (A und B)
    bank_teil_a: float = 0.01    # A: Bank-Teil
    bank_teil_b: float = 0.015   # B: Bank-Teil
    deckel_b: float = 0.03       # B: Einsatz höchstens dieser Teil der Bank
    mindest: float = 5.0         # Mindesteinsatz (A, B und C)
    bank_teil_c: float | None = None   # Modell C: Bank-Teil (ab 24.12.2026 0,0075); None = Einsatz wie B
    deckel_c: float | None = None      # Modell C: höchstens dieser Teil der Bank (0,015), aber nie unter mindest


AB_VORGABE = RegelAB()
EINSATZ_WIE_B = ("B", "C", "C-Test", "Gold")   # Klassen (value_bets.regel_spalten) mit dem Einsatz von B …
EINSATZ_C = ("C", "C-Test")                    # … davon mit eigenem Einsatz, sobald RegelAB.bank_teil_c gesetzt ist
WTOL = 1e-6                      # „hat Value“: Value > WTOL (wie die Dashboard-Auswahl, value_bets.TOL)


@dataclass(frozen=True)
class Regel:
    rang_max: int = 3          # Modell-Rang höchstens …
    rang_immer: int = 2        # … bis hier jedes passende, darüber nur das mit dem höchsten Kelly-Anteil
    vf_min: float = 1.05       # Value-Faktor mindestens
    kelly: float = 0.125       # Kelly-Teil des Einsatzes
    bank_teil: float = 0.01    # Bank-Teil des Einsatzes (NAP × nap_faktor)
    mindest: float = 5.0       # Mindesteinsatz (NAP × nap_faktor)
    nap_faktor: float = 2.0
    rang1_wert: float | None = None   # Modell-Rang 1 mit Value > … immer (ohne Value-Faktor-Bedingung); None = aus
    ab: RegelAB | None = None         # Regel A/B statt Rang/Value-Faktor (ab 16.12.2026); None = alte Regel
    claude_tipps: bool = True         # NAP/BET an den Wett-Agenten (ab 21.12.2026 aus)
    gold_vf: float | None = None      # Gold-Pferd: Value-Faktor mindestens (ab 21.12.2026 1,10); None = aus
    gold_rang_rel: float = 1.0        # Gold-Pferd: Modell-Rang relativ höchstens (ab 21.12.2026 0,5)
    top_vf: float | None = None       # Modell C, höchster Value-Faktor: mindestens (ab 23.12.2026 1,10); None = aus
    top_vf_wetten: bool = True        # Modell C wetten; False = nur beobachten
    top_vf_rang_rel: float = 1.0      # Modell C wetten: Modell-Rang relativ höchstens (ab 23.12.2026 0,5), sonst nur beobachten


def _eintraege(datei: Path = DATEI) -> list[dict]:
    p = Path(datei)
    return _eintraege_gelesen(str(p), p.stat().st_mtime_ns)


@lru_cache(maxsize=8)
def _eintraege_gelesen(pfad: str, _stand: int) -> list[dict]:   # je Dateistand einmal lesen (Simulation: je Wette)
    return json.loads(Path(pfad).read_text(encoding="utf-8"))["eintraege"]


def eintrag(datum: str | None = None, datei: Path = DATEI) -> dict:
    """Eintrag, der an ``datum`` (JJJJ-MM-TT) gilt: der jüngste mit ab ≤ datum; ohne Datum der jüngste.
    Vor dem ersten Eintrag gilt der erste."""
    es = _eintraege(datei)
    if datum is None:
        return es[-1]
    d = str(datum).replace("-", "")[:8]                    # JJJJ-MM-TT oder JJJJMMTT
    gueltig = [e for e in es if e["ab"].replace("-", "") <= d]
    return gueltig[-1] if gueltig else es[0]


def regel(datum: str | None = None, datei: Path = DATEI) -> Regel:
    e = eintrag(datum, datei)
    f, ez = e.get("filter") or {}, {**EINSATZ_VORGABE, **(e.get("einsatz") or {})}
    rang_max = int(float(f.get("mr") or 0)) or Regel.rang_max
    return Regel(rang_max=rang_max, rang_immer=rang_max - 1 if f.get("rk") else rang_max,
                 vf_min=float(f.get("vf") or 0), kelly=float(ez["kelly"]), bank_teil=float(ez["bank_teil"]),
                 mindest=float(ez["mindest"]), nap_faktor=float(ez["nap_faktor"]),
                 rang1_wert=None if e.get("rang1_wert") is None else float(e["rang1_wert"]),
                 ab=_regel_ab(e), claude_tipps=bool(e.get("claude_tipps", True)),
                 gold_vf=None if not e.get("gold") else float(e["gold"]["vf_min"]),
                 gold_rang_rel=float((e.get("gold") or {}).get("rang_rel_max", 1.0)),
                 top_vf=None if not e.get("top_vf") else float(e["top_vf"]["vf_min"]),
                 top_vf_wetten=bool((e.get("top_vf") or {}).get("wetten", True)),
                 top_vf_rang_rel=float((e.get("top_vf") or {}).get("rang_rel_max", 1.0)))


def _regel_ab(e: dict) -> RegelAB | None:
    ab = e.get("regel_ab")
    return None if ab is None else RegelAB(**{k: float(v) for k, v in ab.items()})


def regel_ab(datum: str | None = None, datei: Path = DATEI) -> RegelAB:
    """Parameter der Regel A/B: aus dem Eintrag an ``datum`` (sonst dem jüngsten), der sie nennt; sonst Vorgabe."""
    d = None if datum is None else str(datum).replace("-", "")[:8]
    out = AB_VORGABE
    for e in _eintraege(datei):
        if d is not None and e["ab"].replace("-", "") > d:
            break
        out = _regel_ab(e) or out
    return out


def regel_ab_seit(datei: Path = DATEI) -> str | None:
    """``ab`` des ersten Eintrags mit Regel A/B (Beginn des Vorwärtstests); None ohne."""
    return next((e["ab"] for e in _eintraege(datei) if e.get("regel_ab") is not None), None)


def _laufzeit(wert, datei: Path = DATEI) -> tuple[str, str | None, Regel] | None:
    """Letzte Laufzeit einer Regel: (seit, bis, Regel des letzten Eintrags). wert(Regel) = ihre Parameter oder None (aus);
    geänderte Parameter beginnen eine neue Laufzeit. bis = Tag vor dem Eintrag ohne sie, None = läuft. Nie an: None."""
    es = _eintraege(datei)
    rs = [regel(e["ab"], datei) for e in es]
    ws = [wert(r) for r in rs]
    an = [i for i, w in enumerate(ws) if w is not None]
    if not an:
        return None
    ende = start = an[-1]
    while start > 0 and ws[start - 1] == ws[ende]:
        start -= 1
    bis = None if ende == len(es) - 1 else str(date.fromisoformat(es[ende + 1]["ab"]) - timedelta(days=1))
    return es[start]["ab"], bis, rs[ende]


# Parameter der Auswahl je Regel oder None; eine reine Einsatz-Änderung beginnt keine neue Laufzeit
_AB = lambda r: None if r.ab is None else (r.ab.vf_min, r.ab.anteil_max)
_GOLD = lambda r: (r.gold_vf, r.gold_rang_rel) if r.ab is not None and r.gold_vf is not None else None
_C = lambda r: (r.top_vf, r.top_vf_rang_rel) if r.ab is not None and r.top_vf is not None else None
_C_WETTE = lambda r: _C(r) if r.top_vf_wetten else None
_ALT = lambda r: (r.rang_max, r.rang_immer, r.vf_min) if r.ab is None else None
_RANG1 = lambda r: r.rang1_wert if r.ab is None else None


def regel_parameter(datei: Path = DATEI) -> dict:
    """Parameter aller Regeln für die Rückrechnung (value_bets, Dashboard), je aus dem jüngsten Eintrag, der sie nennt:
    {"ab": RegelAB als dict, "gold"/"c": {vf_min, rang_rel_max}, "alt": {rang_max, rang_immer, vf_min, rang1_wert}};
    None, wenn es die Regel nie gab."""
    gold, c, alt, r1 = (_laufzeit(w, datei) for w in (_GOLD, _C, _ALT, _RANG1))
    return {"ab": dict(vars(regel_ab(datei=datei))),
            "gold": gold and {"vf_min": gold[2].gold_vf, "rang_rel_max": gold[2].gold_rang_rel},
            "c": c and {"vf_min": c[2].top_vf, "rang_rel_max": c[2].top_vf_rang_rel},
            "alt": alt and {"rang_max": alt[2].rang_max, "rang_immer": alt[2].rang_immer, "vf_min": alt[2].vf_min,
                            "rang1_wert": r1 and r1[2].rang1_wert}}


def regeln(datei: Path = DATEI) -> list[dict]:
    """Alle Modell-Regeln, die der Wett-Agent spielt oder gespielt hat, für die Tabelle „Regeln“ des Dashboards:
    [{key, name, teile, status, seit, bis, unter, info}]. teile: Klassen aus value_bets.regel_spalten; status: "aktiv" (gilt im
    jüngsten Eintrag), "test" (nur beobachtet) oder "beendet"; unter: Teil der Regel darüber; info: Definition und Einsatz.
    Die erste Zeile „Alle aktiven Regeln“ ist die Vorgabe des Dashboards (dieselben Tipps wie der Wett-Agent), seit =
    Beginn der jüngsten aktiven Regel. Reihenfolge: aktiv, test, beendet (zuletzt beendete zuerst)."""
    z = _zahl_fmt
    pz = lambda x: f"{100 * x:g}".replace(".", ",") + " %"
    a, e = regel_ab(datei=datei), regel(datei=datei)
    bruch = lambda k: "⅛ Kelly" if k == 0.125 else f"{z(k)} × Kelly"
    ein_a = f"Einsatz: der höchste Wert aus {bruch(a.kelly)}, {pz(a.bank_teil_a)} der Bank und {a.mindest:g} €."
    ein_b = (f"Einsatz: der höchste Wert aus {bruch(a.kelly)}, {pz(a.bank_teil_b)} der Bank und {a.mindest:g} €, "
             f"höchstens {pz(a.deckel_b)} der Bank.")
    ein_c = ein_b if a.bank_teil_c is None else (
        f"Einsatz: der höhere Wert aus {bruch(a.kelly)} und {pz(a.bank_teil_c)} der Bank, höchstens {pz(a.deckel_c)} der Bank, "
        f"aber immer mindestens {a.mindest:g} €.")
    ein_alt = f"Einsatz: der höchste Wert aus {bruch(e.kelly)}, {pz(e.bank_teil)} der Bank und {e.mindest:g} €."
    liste = []

    def dazu(key, name, teile, lauf, info, status=None, unter=False):
        if lauf:
            liste.append({"key": key, "name": name, "teile": teile, "status": status or ("beendet" if lauf[1] else "aktiv"),
                          "seit": lauf[0], "bis": lauf[1], "unter": unter, "info": info})

    ab, gold, c, cw, alt, r1 = (_laufzeit(w, datei) for w in (_AB, _GOLD, _C, _C_WETTE, _ALT, _RANG1))
    anteil = "Value-Anteil = Pferde mit Modell-Rang 4 oder schlechter und Value > 0, geteilt durch (Starter − 3)."
    dazu("ab", "Regel A/B", ["A", "B"], ab,
         f"Modell-Rang 1 mit Value > 0 und Value-Faktor ≥ {z(a.vf_min)}. Hat Rang 1 keinen Value, gilt dasselbe für "
         "Modell-Rang 2. Höchstens 1 Wette je Rennen, bei Gleichstand im Modell-Rang alle gleichrangigen. Der Einsatz "
         "richtet sich nach der Klasse A oder B.")
    dazu("a", "Klasse A", ["A"], ab, f"Wetten der Regel A/B mit Value-Anteil über {z(a.anteil_max)}. {anteil} {ein_a}", unter=True)
    dazu("b", "Klasse B", ["B"], ab, f"Wetten der Regel A/B mit Value-Anteil bis {z(a.anteil_max)}. {anteil} {ein_b}", unter=True)
    if c:
        vf, rel = z(c[2].top_vf), c[2].top_vf_rang_rel
        gleich = " Kein anderes Pferd rückt nach. Gezählt sind nur Pferde, die nicht schon Tipp nach Regel A/B sind."
        # nie gewettet oder nicht mehr gewettet, aber noch beobachtet: „nur Test“
        test = "test" if c[1] is None and (cw is None or cw[1]) else None
        dazu("c", "Modell C", ["C"], c if test else cw or c,
             f"Je Rennen das Pferd mit dem höchsten Value-Faktor ab {vf} unter den Pferden mit Value > 0"
             + (f", nur wenn sein Modell-Rang in der besseren Hälfte des Feldes liegt (relativ ≤ {z(rel)})." if rel == 0.5
                else f", nur bis Modell-Rang relativ {z(rel)}." if rel < 1 else ".") + gleich + " " + ein_c, test)
        if rel < 1:
            dazu("c_test", "Modell C, hinterer Rang", ["C-Test"], c,
                 f"Dieselbe Auswahl wie Modell C, aber Modell-Rang relativ über {z(rel)}. Der Wett-Agent wettet diese Pferde "
                 f"nicht, sie werden nur beobachtet. {ein_c}", None if c[1] else "test")
    if gold:
        dazu("gold", "Gold-Pferd", ["Gold"], gold,
             f"Je Rennen das Pferd mit dem besten Modell-Rang unter denen mit Value > 0, Value-Faktor ≥ {z(gold[2].gold_vf)} und "
             f"Modell-Rang relativ ≤ {z(gold[2].gold_rang_rel)}, soweit nicht schon Tipp nach Regel A/B. {ein_b}")
    if r1:
        dazu("rang1", "Rang 1 mit Value", ["Rang 1"], r1,
             "Zusatz zur alten Modell-Regel: jedes Pferd mit Modell-Rang 1 und Value > 0, das wegen seines Value-Faktors nicht "
             f"schon Tipp der alten Regel war. {ein_alt}")
    if alt:
        dazu("alt", "Alte Modell-Regel", ["Alt"], alt,
             f"Modell-Rang bis {alt[2].rang_max} und Value-Faktor ≥ {z(alt[2].vf_min)}"
             + (f"; Rang {alt[2].rang_max} nur mit dem höchsten Kelly-Anteil der passenden Pferde im Rennen" if alt[2].rang_immer < alt[2].rang_max else "")
             + f". {ein_alt}")
    folge = {"aktiv": 0, "test": 1, "beendet": 2}
    liste.sort(key=lambda x: (folge[x["status"]], -int((x["bis"] or "0").replace("-", ""))))
    aktiv = [x for x in liste if x["status"] == "aktiv" and not x["unter"]]
    if aktiv:
        namen = " und ".join(x["name"] for x in aktiv)
        liste.insert(0, {"key": "aktiv", "name": "Alle aktiven Regeln", "teile": [k for x in aktiv for k in x["teile"]],
                         "status": "aktiv", "seit": max(x["seit"] for x in aktiv), "bis": None, "unter": False,
                         "info": f"Was der Wett-Agent zurzeit spielt: {namen}, jedes Pferd nur einmal, mit dem Einsatz der "
                                 "jeweiligen Regel. Das ist der Default der Seite. Der Vorwärtstest beginnt mit der "
                                 "jüngsten aktiven Regel."})
    return liste


def dashboard_vorgabe(datum: str | None = None, datei: Path = DATEI) -> dict:
    """Filter-Vorgabe des Value-Dashboards (dieselben Felder wie VORGABE im Template). Ohne „ab“: welche Regeln gelten,
    sagt ``regeln``."""
    return {k: v for k, v in (eintrag(datum, datei).get("filter") or {}).items() if k != "ab"}


SCHWELLEN_VORGABE = {"toto_value_b": 0.0, "toto_kandidat": 0.10}   # Toto-Schwellen (Q28, Q12), bis die Datei welche nennt


def schwellen(datum: str | None = None, datei: Path = DATEI) -> dict:
    """Toto-Schwellen, die an ``datum`` gelten: aus dem jüngsten Eintrag bis dahin, der welche nennt (sonst Vorgabe).
    toto_value_b: Strategie B (Regel-Picks mit Toto-Value ≥), toto_kandidat: Toto-Kandidat (C, Zusatz in D)."""
    d = None if datum is None else str(datum).replace("-", "")[:8]
    out = dict(SCHWELLEN_VORGABE)
    for e in _eintraege(datei):
        if d is not None and e["ab"].replace("-", "") > d:
            break
        out.update({k: float(v) for k, v in (e.get("schwellen") or {}).items()})
    return out


def frist_ab(datei: Path = DATEI) -> str:
    """Datum (JJJJ-MM-TT), ab dem ehrlich bewertet wird (Q33a, Q50): ``ab`` des jüngsten Eintrags, dessen Auswahl
    (``filter`` ohne ``st``) oder Schwellen sich vom vorigen unterscheiden; eine reine Einsatz-Änderung zählt nicht, ebenso
    ``rang1_wert`` (nur Wett-Agent und Karte, nicht die Dashboard-/Toto-Auswahl)."""
    ab, vorher, schw = None, None, dict(SCHWELLEN_VORGABE)
    for e in _eintraege(datei):
        schw = {**schw, **{k: float(v) for k, v in (e.get("schwellen") or {}).items()}}
        stand = ({k: v for k, v in (e.get("filter") or {}).items() if k != "st"}, schw)
        if stand != vorher:
            ab = e["ab"]
        vorher = stand
    return ab


def _zahl(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def modell_tipps(rennen: dict, r: Regel | None = None, wett: dict[int, float] | None = None) -> list[dict]:
    """Modell-Tipps eines Rennens nach Nummer: [{no, horse, fk, p, mrang, vf, wert, kelly}]. wett: Value aus diesen
    Chancen je Nummer statt aus power.sieg (Schattenversion wett_chance.py, nur Regel A/B); der Modell-Rang bleibt."""
    r = r or regel()
    if r.ab is not None:
        out = modell_tipps_ab(rennen, r.ab, wett)
        for z in (gold_tipp(rennen, r.gold_vf, r.gold_rang_rel, wett) if r.gold_vf is not None else None,
                  top_vf_tipp(rennen, r.top_vf, wett) if r.top_vf is not None else None):
            if z is None:
                continue
            if z["no"] not in {t["no"] for t in out}:
                if not z.get("top_vf") or r.top_vf_wetten and z["mrang_rel"] <= r.top_vf_rang_rel + WTOL:   # sonst beobachtet()
                    out.append(z)
            elif z.get("top_vf"):                        # schon A/B oder Gold: nur vermerken
                out = [{**t, "auch_c": True} if t["no"] == z["no"] else t for t in out]
        return sorted(out, key=lambda t: t["no"])
    if wett is not None:
        raise ValueError("wett: nur mit Regel A/B")
    st = [x for x in rennen.get("runners") or [] if not x.get("nr") and x.get("no") is not None]
    ps = [_zahl((x.get("power") or {}).get("sieg")) for x in st]
    starter = []
    for x, p in zip(st, ps):
        fk, vf = _zahl((x.get("fk") or {}).get("sieg")), _zahl((x.get("power") or {}).get("wert"))
        if p is None or not (fk and fk > 1) or fk * p - 1 < -1e-9:
            continue
        starter.append({"no": int(x["no"]), "horse": x.get("horse"), "fk": fk, "p": p,
                        "mrang": 1 + sum(1 for q in ps if q is not None and q > p),
                        "vf": vf, "wert": fk * p - 1, "kelly": (fk * p - 1) / (fk - 1)})
    gew = alt_rennen(starter, r)
    return sorted((t for t in starter if t["no"] in gew), key=lambda t: t["no"])


def alt_rennen(starter: list[dict], r: Regel) -> dict[int, str]:
    """Modell-Regel bis 15.12.2026 aus den Pferden eines Rennens mit Value ≥ 0 [{no, mrang, wert, vf, kelly}]: {no: "Alt"}
    für Modell-Rang ≤ rang_max mit Value-Faktor ≥ vf_min (über rang_immer nur mit dem höchsten Kelly-Anteil der passenden)
    und {no: "Rang 1"} für Modell-Rang 1 mit Value > rang1_wert, soweit nicht schon "Alt"."""
    passend = [t for t in starter if t["vf"] is not None and t["mrang"] <= r.rang_max and t["vf"] >= r.vf_min - 1e-9]
    out = {}
    if passend:
        bester = min(passend, key=lambda t: (-t["kelly"], t["no"]))
        out = {t["no"]: "Alt" for t in passend if t["mrang"] <= r.rang_immer or t is bester}
    if r.rang1_wert is not None:
        for t in starter:
            if t["mrang"] == 1 and t["wert"] > r.rang1_wert + 1e-9 and t not in passend:
                out[t["no"]] = "Rang 1"
    return out


def _zahl_fmt(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")


def ab_rennen(starter: list[dict], n: int, r: RegelAB = AB_VORGABE) -> dict[int, dict]:
    """Regel A/B eines Rennens. starter: alle bekannten Pferde des Rennens [{no, mrang, wert, vf, kelly}] (wert None =
    ohne Value; ein fehlendes Pferd zählt als ohne Value), n: Starter im Rennen. Rückgabe {no: {klasse "A"/"B",
    anteil, grund}}: ein Pferd je Rennen, bei Gleichstand im Modell-Rang alle passenden (vom Nutzer am 16.12.2026
    entschieden)."""
    hat = lambda s: s.get("wert") is not None and s["wert"] > WTOL
    rang1_value = any(s.get("mrang") == 1 and hat(s) for s in starter)
    anteil = sum(1 for s in starter if (s.get("mrang") or 0) >= 4 and hat(s)) / max(n - 3, 1)
    passend = [s for s in starter if hat(s) and s.get("vf") is not None and s["vf"] >= r.vf_min - WTOL
               and (s.get("mrang") == 1 or (s.get("mrang") == 2 and not rang1_value))]
    klasse = "B" if anteil <= r.anteil_max + WTOL else "A"
    gleich = len(passend) > 1
    return {int(s["no"]): {"klasse": klasse, "anteil": anteil,
                           "grund": ("Rang 1" if s["mrang"] == 1 else "Rang 2, Rang 1 ohne Value")
                           + (" (gleichauf)" if gleich else "") + f", Anteil {_zahl_fmt(anteil)} → {klasse}"}
            for s in passend}


def modell_tipps_ab(rennen: dict, r: RegelAB = AB_VORGABE, wett: dict[int, float] | None = None) -> list[dict]:
    """Modell-Tipps eines Rennens nach Regel A/B: [{no, horse, fk, p, mrang, vf, wert, kelly, klasse, anteil, grund}].
    Pferde wie im Value-Dashboard: ohne Nichtstarter, mit Siegchance power.sieg > 0; Value nur mit Festkurs > 1."""
    st = _starter(rennen, wett)
    gew = ab_rennen(st, len(st), r)
    return [{**s, **gew[s["no"]]} for s in st if s["no"] in gew]


def _starter(rennen: dict, wett: dict[int, float] | None = None) -> list[dict]:
    """Pferde wie im Value-Dashboard (ohne Nichtstarter, mit Siegchance power.sieg > 0) mit Modell-Rang, Festkurs (nur
    > 1), Value-Faktor, Value und Kelly-Anteil. wett: p, Value und Kelly aus diesen Chancen je Nummer (ohne Eintrag kein
    Value), Modell-Rang weiter nach power.sieg."""
    st = []
    for x in rennen.get("runners") or []:
        p = _zahl((x.get("power") or {}).get("sieg"))
        if x.get("nr") or x.get("no") is None or p is None or p <= 0:
            continue
        fk = _zahl((x.get("fk") or {}).get("sieg"))
        fk = fk if fk and fk > 1 else None
        st.append({"no": int(x["no"]), "horse": x.get("horse"), "fk": fk, "p": p,
                   "vf": _zahl((x.get("power") or {}).get("wert")),
                   "wert": None if fk is None else fk * p - 1, "kelly": None if fk is None else (fk * p - 1) / (fk - 1)})
    for s in st:
        s["mrang"] = 1 + sum(1 for o in st if o["p"] > s["p"])
    for s in st if wett is not None else []:
        s["p"] = p = wett.get(s["no"])
        ohne = s["fk"] is None or p is None
        s["wert"] = None if ohne else s["fk"] * p - 1
        s["kelly"] = None if ohne else s["wert"] / (s["fk"] - 1)
    return st


def gold_tipp(rennen: dict, vf_min: float = 1.10, rang_rel_max: float = 1.0,
              wett: dict[int, float] | None = None) -> dict | None:
    """Gold-Pferd eines Rennens (ab 21.12.2026): unter den Pferden mit Value > 0 (Festkurs × Siegchance − 1),
    Value-Faktor ≥ vf_min (goldener Rahmen der Karte) und Modell-Rang relativ (Rang − 1) ÷ (Starter − 1) ≤ rang_rel_max
    (wie value_bets._modell_rang_rel; ein Starter: 0) das mit dem besten Modell-Rang; Gleichstand: höherer
    Value-Faktor, dann kleinere Nummer. Einsatz wie Klasse B: {…, klasse "B", gold True, grund}. None, wenn kein
    Pferd passt."""
    st = _starter(rennen, wett)
    rel = lambda s: (s["mrang"] - 1) / (len(st) - 1) if len(st) > 1 else 0.0
    g = gold_waehlen([{**s, "rel": rel(s)} for s in st], vf_min, rang_rel_max)
    if g is None:
        return None
    g.pop("rel")
    return {**g, "klasse": "B", "gold": True,
            "grund": f"Gold: bester Modell-Rang ({g['mrang']}/{len(st)}, relativ {_zahl_fmt(rel(g))}) mit Value > 0 und "
                     f"Value-Faktor {_zahl_fmt(g['vf'])} ≥ {_zahl_fmt(vf_min)} → Einsatz wie B"}


def gold_waehlen(starter: list[dict], vf_min: float, rang_rel_max: float) -> dict | None:
    """Gold-Pferd eines Rennens aus [{no, mrang, rel, wert, vf, …}] (auch für value_bets.regel_spalten): bester Modell-Rang
    unter Value > 0, Value-Faktor ≥ vf_min und Modell-Rang relativ (rel) ≤ rang_rel_max; Gleichstand: höherer
    Value-Faktor, dann kleinere Nummer."""
    passend = [s for s in starter if s.get("wert") is not None and s["wert"] > WTOL
               and s.get("vf") is not None and s["vf"] >= vf_min - WTOL
               and s.get("rel") is not None and s["rel"] <= rang_rel_max + WTOL]
    return min(passend, key=lambda s: (s["mrang"], -s["vf"], s["no"])) if passend else None


def top_vf_waehlen(starter: list[dict], vf_min: float = 1.10) -> dict | None:
    """Modell C eines Rennens aus [{no, wert, vf, kelly, …}] (auch für value_bets.regel_spalten): höchster Value-Faktor
    ≥ vf_min unter den Pferden mit Value > 0; Gleichstand: höherer Kelly-Anteil, dann kleinere Nummer."""
    passend = [s for s in starter if s.get("wert") is not None and s["wert"] > WTOL
               and s.get("vf") is not None and s["vf"] >= vf_min - WTOL]
    return min(passend, key=lambda s: (-s["vf"], -s["kelly"], s["no"])) if passend else None


def top_vf_tipp(rennen: dict, vf_min: float = 1.10, wett: dict[int, float] | None = None) -> dict | None:
    """Modell C: Pferd mit dem höchsten Value-Faktor eines Rennens (ab 23.12.2026) unter den Pferden mit Value > 0 (Festkurs ×
    Siegchance − 1) und Value-Faktor ≥ vf_min, ohne Grenze beim Modell-Rang; Gleichstand (Value-Faktor auf 2 Stellen):
    höherer Kelly-Anteil, dann kleinere Nummer, wie value_bets.beste_je_veranstaltung. Eigener Einsatz (einsatz_ab): {…, klasse "C", top_vf True, grund}. None, wenn kein Pferd passt."""
    st = _starter(rennen, wett)
    t = top_vf_waehlen(st, vf_min)
    if t is None:
        return None
    rel = (t["mrang"] - 1) / (len(st) - 1) if len(st) > 1 else 0.0
    return {**t, "klasse": "C", "top_vf": True, "mrang_rel": rel,
            "grund": f"Modell C: höchster Value-Faktor {_zahl_fmt(t['vf'])} ≥ {_zahl_fmt(vf_min)} mit Value > 0 "
                     f"(Modell-Rang {t['mrang']}/{len(st)}, relativ {_zahl_fmt(rel)}) → C"}


def beobachtet(rennen: dict, r: Regel) -> dict | None:
    """Modell C, wenn es kein Modell-Tipp ist (top_vf_wetten False oder Modell-Rang relativ > top_vf_rang_rel): wie top_vf_tipp mit
    beobachten True. Nur für die Anzeige der Karte, nie für den Wett-Agenten."""
    if r.ab is None or r.top_vf is None:
        return None
    t = top_vf_tipp(rennen, r.top_vf)
    if t is None or t["no"] in {m["no"] for m in modell_tipps(rennen, r)}:
        return None
    return {**t, "beobachten": True, "grund": t["grund"].replace("→ C", "→ nur beobachten, keine Wette")}


def einsatz_ab(p: float | None, fk: float, bank: float, klasse: str | None, r: RegelAB | None = None) -> int:
    """Einsatz nach Regel A/B in vollen Euro (halbe aufwärts): A (auch ohne Klasse) max(Kelly-Teil × Kelly × Bank,
    bank_teil_a × Bank, Mindesteinsatz); B und Gold-Pferd min(max(Kelly-Teil × Kelly × Bank, bank_teil_b × Bank, Mindesteinsatz),
    deckel_b × Bank); Modell C max(min(max(Kelly-Teil × Kelly × Bank, bank_teil_c × Bank), deckel_c × Bank), Mindesteinsatz),
    ohne bank_teil_c wie B. Ohne p (oder Festkurs ≤ 1) entfällt der Kelly-Teil."""
    r = r or regel_ab()
    c = klasse in EINSATZ_C and r.bank_teil_c is not None
    b = klasse in EINSATZ_WIE_B and not c
    teile = [r.mindest, bank * (r.bank_teil_c if c else r.bank_teil_b if b else r.bank_teil_a)]
    if p and fk and fk > 1:
        teile.append(bank * (float(p) * fk - 1) / (fk - 1) * r.kelly)
    x = max(teile)
    if b:
        x = min(x, bank * r.deckel_b)
    if c:
        x = max(min(x, bank * r.deckel_c), r.mindest)
    return int(x + 0.5)


def einsatz(p: float | None, fk: float, bank: float, nap: bool = False, r: Regel | None = None) -> int:
    """Einsatz in vollen Euro (halbe aufwärts). Ohne p (oder ohne Festkurs > 1) entfällt der Kelly-Teil."""
    r = r or regel()
    faktor = r.nap_faktor if nap else 1.0
    teile = [faktor * r.mindest, faktor * bank * r.bank_teil]
    if p and fk and fk > 1:
        teile.append(bank * (float(p) * fk - 1) / (fk - 1) * r.kelly)
    return int(max(teile) + 0.5)


def markieren(daten: dict, r: Regel | None = None) -> int:
    """Schreibt je Starter mit Modell-Tipp power.modell_tipp = {mrang, fk, wert, vf, kelly} (alte Markierungen
    entfernt) und daten.wettregel = Regel und Einsatz-Formel für die Anzeige; ein nur beobachtetes Pferd (Modell C) ebenso mit
    beobachten True. Rückgabe: Zahl der Modell-Tipps (ohne beobachtete)."""
    r = r or regel(str(daten.get("date") or "") or None)
    rennen = daten.get("races") or {}
    n = 0
    for rn in (rennen.values() if isinstance(rennen, dict) else rennen):
        for x in rn.get("runners") or []:
            if isinstance(x.get("power"), dict):
                x["power"].pop("modell_tipp", None)
        je = {int(x["no"]): x for x in rn.get("runners") or [] if x.get("no") is not None}
        nur = beobachtet(rn, r)
        for t in modell_tipps(rn, r) + ([nur] if nur else []):
            je[t["no"]]["power"]["modell_tipp"] = {"mrang": t["mrang"], "fk": t["fk"], "wert": round(t["wert"], 4),
                                                   "vf": t["vf"], "kelly": t["kelly"],
                                                   **({"klasse": t["klasse"], "grund": t["grund"]}
                                                      if "klasse" in t else {}),
                                                   **({"anteil": round(t["anteil"], 4)} if "anteil" in t else {}),
                                                   **{k: True for k in ("gold", "top_vf", "auch_c", "beobachten") if t.get(k)}}
            n += not t.get("beobachten")
    daten["wettregel"] = {"rang_max": r.rang_max, "rang_immer": r.rang_immer, "vf_min": r.vf_min,
                          "einsatz": {"kelly": r.kelly, "bank_teil": r.bank_teil, "mindest": r.mindest,
                                      "nap_faktor": r.nap_faktor},
                          **({"ab": vars(r.ab)} if r.ab is not None else {}),
                          "claude_tipps": r.claude_tipps, "gold_vf": r.gold_vf, "top_vf": r.top_vf,
                          "top_vf_wetten": r.top_vf_wetten, "top_vf_rang_rel": r.top_vf_rang_rel}
    return n

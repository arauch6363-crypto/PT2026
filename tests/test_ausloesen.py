"""Payload für den Wett-Agenten aus einem Durchgang (agent_wettstar/ausloesen.py)."""
import importlib.util
from pathlib import Path

_p = Path(__file__).resolve().parents[1] / "agent_wettstar" / "ausloesen.py"
_spec = importlib.util.spec_from_file_location("ausloesen", _p)
au = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(au)
import wettregel as wr  # noqa: E402  (ausloesen hat das Repo in sys.path gelegt)

ALT = wr.regel("2026-12-15")   # bisherige Modell-Regel (Rang ≤ 3, Value-Faktor ≥ 1,05, Rang 1 mit Value); ab 16.12. Regel A/B


def _l(no, horse, p, sieg, fk, nr=False):
    return {"no": no, "horse": horse, "nr": nr, "power": {"p": p, "sieg": sieg}, "fk": {"sieg": fk}}


LAEUFER = {
    1: [_l(16, "STARAC", 110, 0.162, 8.5), _l(13, "ROULETTE", 105, 0.154, 8.5), _l(3, "NR-PFERD", 130, 0.3, 9.0, nr=True)],
    4: [_l(8, "VEGAWAN", 120, 0.30, 3.0), _l(2, "SALMY", 100, 0.204, 12.0)],          # Rang 1 ohne Value
    6: [_l(14, "SUPERCLASS", 115, 0.217, 6.5), _l(1, "CHERRY PIE", 90, 0.15, 6.0)],   # Rang 1, von Claude abgelehnt
}


def _karte():
    rennen = {f"20261124R1C{i}": {"race_id": f"20261124R1C{i}", "reunion": 1, "race_no": i, "time": t,
                                  "course": "DEAUVILLE", "runners": LAEUFER[i]}
              for i, t in ((1, "13:55"), (4, "15:40"), (6, "16:50"))}
    return {"date": "2026-11-24", "races": rennen}


def _dg():
    k = lambda no, h, u, fk, mq: {"no": no, "horse": h, "urteil": u, "fk": fk, "mq": mq}
    return {"datum": "2026-11-24", "rennen": [
        {"race_id": "20261124R1C1", "status": "bearbeitet",
         "kandidaten": [k(16, "STARAC", "wette", 8.5, 6.0), k(13, "ROULETTE", "klein", 8.5, 7.0), k(8, "TAMYZ", "nein", 12, 13)]},
        {"race_id": "20261124R1C4", "status": "bearbeitet", "kandidaten": [k(2, "SALMY", "klein", 12.0, 7.0)]},
        {"race_id": "20261124R1C6", "status": "bearbeitet", "kandidaten": [k(14, "SUPERCLASS", "nein", 6.5, 7.0)]},
        {"race_id": "20261124R1C9", "status": "bearbeitet", "kandidaten": [k(1, "NIRGENDS", "wette", 5.0, 4.0)]},
    ]}


def test_nap_bet_mit_bahn_und_zeit():
    ts, weg = au.tipps(_karte(), _dg(), "13:00")
    assert [(t["name"], t["kennzeichen"], t["zeit"], t["bahn"], t["rennen"], t["mq"]) for t in ts] == [
        ("ROULETTE", "BET", "13:55", "DEAUVILLE", "R1C1", 7.0),
        ("STARAC", "NAP", "13:55", "DEAUVILLE", "R1C1", 6.0),
        ("SALMY", "BET", "15:40", "DEAUVILLE", "R1C4", 7.0)]       # keine MODELL-Tipps (SUPERCLASS: Rang 1, „nein“)
    assert len(weg) == 1 and "nicht in der Karte" in weg[0]          # „nein“ nie, unbekanntes Rennen weggelassen


def test_gestartete_rennen_fallen_weg():
    ts, weg = au.tipps(_karte(), _dg(), "13:53")                     # 13:55 liegt in der Vorlaufgrenze
    assert [t["name"] for t in ts] == ["SALMY"]
    assert sum("zu nah oder vorbei" in w for w in weg) == 2


def test_payload_dry_run():
    ts, _ = au.tipps(_karte(), _dg(), "13:00")
    assert "dry_run" not in au.payload(_dg(), "durchgang_20261124_1310.json", ts)
    assert au.payload(_dg(), "x.json", ts, dry_run=True)["dry_run"] is True


def test_doppelte_tipps_fallen_weg():
    ts, _ = au.tipps(_karte(), _dg(), "13:00")
    sessions = [
        {"metadata": {"wett_datum": "2026-11-24", "dry_run": "0", "wett_tipps": "20261124R1C1-16"}},
        {"metadata": {"wett_datum": "2026-11-24", "dry_run": "1", "wett_tipps": "20261124R1C4-2"}},   # Dry-Run zählt nicht
        {"metadata": {"wett_datum": "2026-11-23", "dry_run": "0", "wett_tipps": "20261124R1C1-13"}},  # anderer Tag
        {"metadata": {}},
    ]
    geschickt = au.schon_geschickt(sessions, "2026-11-24")
    assert geschickt == {"20261124R1C1-16"}
    neu, weg = au.ohne_doppelte(ts, geschickt)
    assert [t["name"] for t in neu] == ["ROULETTE", "SALMY"]
    assert len(weg) == 1 and "STARAC" in weg[0]


def test_p_im_tipp_und_startbank():
    karte, dg = _karte(), _dg()
    dg["rennen"][0]["kandidaten"][1]["p_modell"] = 0.154               # ROULETTE: p aus dem Durchgang
    ts, _ = au.tipps(karte, dg, "13:00")
    p = {t["name"]: t["p"] for t in ts}
    assert p["ROULETTE"] == 0.154                                      # p_modell aus dem Durchgang
    assert p["STARAC"] == 0.162                                        # sonst power.sieg aus der Karte
    assert p["SALMY"] == 0.204                                         # power.sieg aus der Karte
    assert "SUPERCLASS" not in p                                       # kein MODELL-Tipp mehr
    ev = [{"type": "agent.message", "content": [{"type": "text", "text": "Ich starte."}]},
          {"type": "agent.tool_result", "content": [{"type": "text", "text": "Guthaben 174.21, benötigt gesamt 68.25\nX"}]}]
    assert au.startbank_aus_events(ev) == 174.21
    assert au.startbank_aus_events([]) is None


def test_keine_wetten_auf_nicht_vollblut_rennen():
    karte, dg = _karte(), _dg()
    karte["races"]["20261124R1C4"]["nicht_vollblut"] = True                       # Kennzeichen der Karte
    karte["races"]["20261124R1C6"]["name"] = "PRIX DES PUR-SANG ARABES"           # Name (Regex des Dashboards)
    ts, weg = au.tipps(karte, dg, "13:00")
    assert {t["rennen"] for t in ts} == {"R1C1"}                                    # NAP/BET aus R1C4/R1C6 fallen weg
    assert sum("kein Vollblutrennen" in w for w in weg) == 1                        # SALMY (BET); SUPERCLASS war „nein“


def test_vollblut_regex_wie_dashboard():
    import vollblut
    assert vollblut.ist_nicht_vollblut("Course réservée aux chevaux AQPS")
    assert vollblut.ist_nicht_vollblut(None, float("nan"), "Prix WAHO")
    assert not vollblut.ist_nicht_vollblut("Prix de Deauville", "HANDICAP")
    assert vollblut.karte_nicht_vollblut({"nicht_vollblut": True})
    assert not vollblut.karte_nicht_vollblut({"name": "PRIX X", "type": "Plat"})


def test_modell_tipps_rang_und_faktor():
    def l(no, p, sieg, fk, wert, nr=False):
        return {"no": no, "horse": f"H{no}", "nr": nr, "power": {"p": p, "sieg": sieg, "wert": wert}, "fk": {"sieg": fk}}
    r = {"runners": [l(1, 130, 0.30, 3.5, 1.10), l(2, 120, 0.20, 9.0, 1.05), l(3, 120, 0.20, 12.0, 1.20),
                     l(4, 110, 0.15, 60.0, 1.30), l(5, 140, 0.40, 2.0, 1.50, nr=True), l(6, 100, 0.10, None, 1.40)]}
    # Rang: 1 → 1, 2 und 3 gleich → 2, 4 → 4 (höchster Kelly-Anteil, aber zu weit hinten); Nichtstarter zählt nicht;
    # ohne Festkurs kein Tipp. Rang 1–2 werden alle gewettet
    assert [(m["no"], m["fk"], m["p"]) for m in wr.modell_tipps(r, ALT)] == [(1, 3.5, 0.30), (2, 9.0, 0.20), (3, 12.0, 0.20)]
    r["runners"][2]["power"]["wert"] = 1.04                                     # Faktor unter 1,05
    assert [m["no"] for m in wr.modell_tipps(r, ALT)] == [1, 2]
    r["runners"][1]["fk"]["sieg"] = 4.0                                         # 4 × 0,20 − 1 < 0: kein Value
    assert [m["no"] for m in wr.modell_tipps(r, ALT)] == [1]
    r["runners"][0]["fk"]["sieg"] = 3.2                                         # 3,2 × 0,30 − 1 < 0: keiner
    assert wr.modell_tipps(r, ALT) == []


def test_modell_tipps_rang_drei_nur_mit_hoechstem_kelly():
    def l(no, sieg, fk, wert=1.2):
        return {"no": no, "horse": f"H{no}", "power": {"p": 100, "sieg": sieg, "wert": wert}, "fk": {"sieg": fk}}
    # Kelly-Anteil: Nr. 1 0,10 · Nr. 4 0,025 · Nr. 7 (Rang 3) 0,20 · Nr. 9 (Rang 4) 0,18 → Rang 3 hat den höchsten
    r = {"runners": [l(1, 0.40, 3.0), l(4, 0.35, 3.0), l(7, 0.30, 8.0), l(9, 0.20, 40.0)]}
    assert [m["no"] for m in wr.modell_tipps(r, ALT)] == [1, 4, 7]                   # Nr. 9 (Rang 4) zählt nie
    r["runners"][2]["fk"]["sieg"] = 4.0                                         # Nr. 7 jetzt 0,067 < Nr. 1 0,10
    assert [m["no"] for m in wr.modell_tipps(r, ALT)] == [1, 4]
    r["runners"][0]["power"]["wert"] = 1.0                                      # Nr. 1 nicht passend: zählt beim
    ohne_r1 = wr.Regel()                                                        # Vergleich nicht mit → Nr. 7 vorne
    assert [m["no"] for m in wr.modell_tipps(r, ohne_r1)] == [4, 7]
    # mit Rang-1-Regel: Nr. 1 (Value 20 %) kommt trotz Faktor 1,0 dazu, zählt beim Kelly-Vergleich aber nicht mit
    assert [m["no"] for m in wr.modell_tipps(r, wr.Regel(rang1_wert=0.0))] == [1, 4, 7]


def test_rang1_mit_value_ueber_null():
    def l(no, sieg, fk, wert):
        return {"no": no, "horse": f"H{no}", "power": {"p": 100, "sieg": sieg, "wert": wert}, "fk": {"sieg": fk}}
    r1 = wr.Regel(rang1_wert=0.0)
    r = {"runners": [l(1, 0.40, 2.6, 0.90), l(2, 0.20, 6.0, 0.9)]}            # Nr. 1: Value 4 %, Faktor 0,9
    assert [(m["no"], m["mrang"]) for m in wr.modell_tipps(r, r1)] == [(1, 1)]
    assert wr.modell_tipps(r, wr.Regel()) == []                                 # ohne Rang-1-Regel kein Tipp
    r["runners"][0]["fk"]["sieg"] = 2.5                                         # Value genau 0: kein Tipp
    assert wr.modell_tipps(r, r1) == []
    r["runners"][0]["fk"]["sieg"] = 3.0
    r["runners"][0]["power"]["wert"] = 1.2                                      # schon Tipp nach dem Filter: nur einmal
    assert [m["no"] for m in wr.modell_tipps(r, r1)] == [1]
    r["runners"][1]["fk"]["sieg"] = 20.0; r["runners"][1]["power"]["wert"] = 0.9   # Rang 2 mit Value: nicht dazu
    assert [m["no"] for m in wr.modell_tipps(r, r1)] == [1]
    assert wr.regel("2026-12-14").rang1_wert == 0.0 and wr.regel("2026-12-13").rang1_wert is None
    assert wr.frist_ab() != "2026-12-14"                                        # setzt die Toto-Frist nicht neu


def test_modell_tipps_im_payload_ohne_doppelte_nap_bet():
    karte, dg = _karte(), _dg()
    for x in karte["races"]["20261124R1C1"]["runners"]:
        x["power"]["wert"] = 1.2                     # STARAC (Rang 1, NAP) und ROULETTE (Rang 2, BET) erfüllen die Regel
    for x in karte["races"]["20261124R1C6"]["runners"]:
        x["power"]["wert"] = 1.06                    # SUPERCLASS (Rang 1, „nein“) und CHERRY PIE (Rang 2)
    ts, _ = au.tipps(karte, dg, "13:00")
    kz = {t["name"]: (t["kennzeichen"], t["mq"]) for t in ts}
    assert kz["STARAC"][0] == "NAP" and kz["ROULETTE"][0] == "BET"            # kein zusätzlicher MODELL-Tipp
    assert kz["SUPERCLASS"] == ("MODELL", 6.5)                                 # 6,5 × 0,217 − 1 > 0
    assert "CHERRY PIE" not in kz                                               # 6,0 × 0,15 − 1 < 0: kein Value
    assert sum(t["name"] == "STARAC" for t in ts) == 1
    assert sum(t["kennzeichen"] == "MODELL" for t in ts) == 1                   # STARAC/ROULETTE schon NAP/BET, nur SUPERCLASS


def test_grenzen_je_ausloesung_kuerzen_nur_modell():
    t = lambda i, kz: {"race_id": f"R{i}", "nr": i, "name": f"H{i}", "kennzeichen": kz}
    ts = [t(i, "NAP") for i in range(10)] + [t(10 + i, "MODELL") for i in range(15)]   # 100 € NAP + 75 € MODELL
    behalten, weg = au.in_grenzen(ts)
    assert sum(x["kennzeichen"] == "NAP" for x in behalten) == 10
    assert sum(x["kennzeichen"] == "MODELL" for x in behalten) == 10                     # 150 € bzw. 20 Tipps
    assert len(weg) == 5 and all("Grenze" in w for w in weg)


def test_modell_rang_nach_siegchance_nicht_power():
    # 03.12. R3C4: gleiche Power-Zahl, die Siegchance entscheidet; Nr. 3 hat die höchste Power-Zahl, aber Rang 3
    r = {"runners": [_l(5, "ASALET", 115, 0.218, 5.5), _l(11, "AUSTRALIAN ROMANCE", 115, 0.229, 4.5),
                     _l(3, "STARK", 130, 0.10, 12.0)]}
    for x in r["runners"]:
        x["power"]["wert"] = 1.2
    assert [m["no"] for m in wr.modell_tipps(r, ALT)] == [5, 11]   # Nr. 3: Rang 3 ohne den höchsten Kelly-Anteil
    r["runners"][0]["power"]["sieg"] = 0.09                   # Nr. 5 jetzt Rang 3 (ohne Value), Nr. 3 Rang 2
    assert [m["no"] for m in wr.modell_tipps(r, ALT)] == [3, 11]


def test_http_fehler_mit_antwort_der_api():
    import io
    import urllib.error
    body = b'{"type":"error","error":{"type":"permission_error","message":"nope"}}'
    e = urllib.error.HTTPError("https://api.anthropic.com/v1/sessions", 403, "Forbidden", {}, io.BytesIO(body))
    f = au.http_fehler(e, "Doppelprüfung nicht möglich: ")
    assert f["fehler"] == "Doppelprüfung nicht möglich: HTTP Error 403: Forbidden"
    assert f["status"] == 403 and "permission_error" in f["antwort"]
    assert au.http_fehler(OSError("weg")) == {"fehler": "weg"}

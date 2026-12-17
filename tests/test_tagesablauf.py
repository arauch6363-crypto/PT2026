import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

import tagesablauf as ta

PARIS = ta.PARIS
TAG = date(2026, 11, 15)


def _r(rid, reunion, zeit, fk=None, course="TOULOUSE", going_source="PMU", name="PRIX"):
    return {"race_id": rid, "reunion": reunion, "race_no": int(rid[-1]), "time": zeit, "course": course,
            "name": name, "going_source": going_source,
            "runners": [{"no": 1, "fk": {"sieg": fk} if fk else None}, {"no": 2, "fk": {"sieg": fk} if fk else None}]}


class Uhr:
    def __init__(self, hhmm):
        self.t = datetime.combine(TAG, datetime.min.time(), PARIS) + timedelta(minutes=ta._hm(hhmm))
        self.schlaf = []

    def jetzt(self):
        return self.t

    def schlafen(self, s):
        self.schlaf.append(s)
        self.t += timedelta(seconds=s)


class Karte:
    """Ersatz für racecard: run schreibt Kartendaten, festkurse_aktualisieren setzt Festkurse ab einer Uhrzeit."""
    def __init__(self, base, uhr, rennen, fk_ab, boden_annahme=False):
        self.base, self.uhr, self.rennen, self.fk_ab, self.annahme = base, uhr, rennen, fk_ab, boden_annahme
        self.runs, self.fk_aufrufe = [], []

    def programm(self, tag):
        return pd.DataFrame({"post_time": [r["time"] for r in self.rennen]}), pd.DataFrame()

    def daten_pfad(self, out):
        return Path(out).with_name(Path(out).stem + "_daten.json")

    @staticmethod
    def daten_lesen(sp):
        return json.loads(Path(sp).read_text(encoding="utf-8"))

    @staticmethod
    def daten_vorhanden(sp):
        return Path(sp).exists()

    def _pfad(self):
        return self.daten_pfad(self.base / "racecards" / f"racecard_{TAG:%Y%m%d}.html")

    def run(self, base, tag, festkurse=True, uebersetzen_aktiv=True):
        assert festkurse is False and uebersetzen_aktiv is False
        self.runs.append(self.uhr.jetzt().strftime("%H:%M"))
        quelle = "Annahme" if self.annahme and len(self.runs) == 1 else "PMU"
        d = {"races": {r["race_id"]: {**r, "going_source": quelle if r["course"] == "VICHY" else "PMU"} for r in self.rennen}}
        self._pfad().parent.mkdir(parents=True, exist_ok=True)
        self._pfad().write_text(json.dumps(d))
        return self._pfad().with_suffix("")

    def festkurse_aktualisieren(self, base, tag):
        jetzt = self.uhr.jetzt().strftime("%H:%M")
        self.fk_aufrufe.append(jetzt)
        d = json.loads(self._pfad().read_text())
        for rid, r in d["races"].items():
            if ta._hm(jetzt) >= ta._hm(self.fk_ab.get(f"R{r['reunion']}", "99:99")):
                for x in r["runners"]:
                    x["fk"] = {"sieg": 5.0}
        self._pfad().write_text(json.dumps(d))

    @staticmethod
    def _bahn_schluessel(name, eintraege):
        return name if name in eintraege else None


class Dash:
    def __init__(self):
        self.n = 0

    def start(self, base):
        self.n += 1


class FG:
    def __init__(self, boden):
        self.boden = boden

    def tag(self, d):
        return self.boden


def test_ablauf_zwei_veranstaltungen(tmp_path):
    uhr = Uhr("07:00")
    rennen = [_r("20261115R1C1", 1, "13:00"), _r("20261115R1C2", 1, "13:30"),
              _r("20261115R2C1", 2, "16:00", course="LYON"),
              _r("20261115R2C3", 2, "15:40", course="LYON", name="PRIX DES PUR-SANG ARABES")]
    k, d = Karte(tmp_path, uhr, rennen, {"R1": "12:15", "R2": "15:15"}), Dash()
    erg = ta.morgen(tmp_path, TAG, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    _racecard=k, _value_bets=d, _boden_fg=FG({}))
    assert d.n == 1
    assert k.runs == ["11:30"]                                  # 90 min vor 13:00
    assert k.fk_aufrufe[0] == "12:10"                           # R1 ab 50 min vorher
    assert k.fk_aufrufe == ["12:10", "12:20", "15:10", "15:20"]  # je 2. Abfrage bringt sie; R2 ab 15:10 (Araber zählt nicht)
    assert erg["festkurse"] == {"R1": "da", "R2": "da"}


def test_festkurse_kommen_nicht_rechtzeitig(tmp_path):
    uhr = Uhr("12:00")
    k = Karte(tmp_path, uhr, [_r("20261115R1C1", 1, "13:00")], {"R1": "14:00"})
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    _racecard=k, _boden_fg=FG({}))
    assert k.runs == ["12:00"]                                  # zu spät gestartet: sofort bauen
    assert k.fk_aufrufe == ["12:10", "12:20"]                     # zweimal nichts: nur Toto, nicht weiter fragen
    assert erg["festkurse"]["R1"].startswith("keine Festkurse nach 2 Abfragen")
    assert json.loads((tmp_path / "racecards" / ".fk_aufgegeben_20261115.json").read_text()) == ["R1"]


def test_festkurse_in_etappen_und_fehler_zaehlen_nicht(tmp_path):
    uhr = Uhr("12:00")
    rennen = [_r("20261115R1C1", 1, "13:00"), _r("20261115R1C2", 1, "13:30")]
    k = Karte(tmp_path, uhr, rennen, {"R1": "12:10"})
    echt = k.festkurse_aktualisieren

    def fk(base, tag):                                           # 12:10 Wettstar weg, danach C1 da, C2 erst 12:40
        if uhr.jetzt().strftime("%H:%M") == "12:10":
            k.fk_aufrufe.append("12:10")
            d = json.loads(k._pfad().read_text()); d["festkurse_fehler"] = "Timeout"; k._pfad().write_text(json.dumps(d))
            return
        echt(base, tag)
        d = json.loads(k._pfad().read_text())
        if uhr.jetzt().strftime("%H:%M") < "12:40":
            for x in d["races"]["20261115R1C2"]["runners"]:
                x["fk"] = None
        d.pop("festkurse_fehler", None)
        k._pfad().write_text(json.dumps(d))
    k.festkurse_aktualisieren = fk
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    _racecard=k, _boden_fg=FG({}))
    assert k.fk_aufrufe[-1] == "12:40" and erg["festkurse"]["R1"] == "da"   # Fehler zählt nicht, Etappen: weiterfragen


def test_boden_annahme_wird_nachgeholt(tmp_path):
    uhr = Uhr("08:00")
    rennen = [_r("20261115R1C1", 1, "14:00", course="VICHY")]
    k = Karte(tmp_path, uhr, rennen, {"R1": "13:15"}, boden_annahme=True)
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    _racecard=k, _boden_fg=FG({"VICHY": {"terrain": "Souple", "wert": 3.4, "psf": False}}))
    assert k.runs == ["12:30", "13:05"] and erg["boden_neu"]   # neu gebaut kurz vor den Festkursen
    assert erg["festkurse"]["R1"] == "da"


def test_kein_rennen(tmp_path):
    uhr = Uhr("08:00")
    k = Karte(tmp_path, uhr, [], {})
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    _racecard=k, _boden_fg=FG({}))
    assert erg["karte"] is None and not k.runs


# ------------------------------------------------------------ Ergebnisse holen / taeglich.py

class _TP:
    def __init__(self, fehler=False):
        self.aufrufe, self.fehler = [], fehler

    def fortschritt(self, base):
        return {"20261110": {}, "_meta": 1}

    def run(self, von, bis, **kw):
        if self.fehler:
            raise ConnectionError("PMU weg")
        self.aufrufe.append((von, kw["max_tage"]))
        return pd.DataFrame({"tag": [von]})


class _PB:
    def __init__(self):
        self.aufrufe = []

    def _fortschritt(self, base):
        return {"erledigt": {}}

    def run(self, base, von):
        self.aufrufe.append(von)
        return {}


class _SZ:
    def __init__(self):
        self.n = 0

    def run(self, base, ab, sammeln_ok=True):
        self.n += 1


def test_ergebnisse_holen_einmal_am_tag(tmp_path, monkeypatch):
    monkeypatch.setattr(ta.pmu, "heute", lambda: date(2026, 11, 15))
    tp, pb, sz = _TP(), _PB(), _SZ()
    e = ta.ergebnisse_holen(tmp_path, log=lambda *a: None, _tp=tp, _pb=pb, _sz=sz)
    assert e["ok"] and not e["uebersprungen"]
    assert tp.aufrufe == [("2026-11-01", 15)]                 # neuester Tag 10.11., aber mindestens 14 Tage zurück
    assert pb.aufrufe == ["2026-11-01"] and sz.n == 1
    assert json.loads((tmp_path / ta.STAND_DATEI).read_text())["datum"] == "2026-11-15"
    e2 = ta.ergebnisse_holen(tmp_path, log=lambda *a: None, _tp=tp, _pb=pb, _sz=sz)
    assert e2["uebersprungen"] and len(tp.aufrufe) == 1      # zweiter Lauf am selben Tag: übersprungen
    ta.ergebnisse_holen(tmp_path, erzwingen=True, log=lambda *a: None, _tp=tp, _pb=pb, _sz=sz)
    assert len(tp.aufrufe) == 2


def test_ergebnisse_holen_fehler_ohne_stand(tmp_path, monkeypatch):
    monkeypatch.setattr(ta.pmu, "heute", lambda: date(2026, 11, 15))
    pb, sz = _PB(), _SZ()
    e = ta.ergebnisse_holen(tmp_path, log=lambda *a: None, _tp=_TP(fehler=True), _pb=pb, _sz=sz)
    assert not e["ok"] and pb.aufrufe and sz.n == 1          # die anderen Schritte laufen trotzdem
    assert not (tmp_path / ta.STAND_DATEI).exists()          # Stand nicht vermerkt: nächster Lauf holt erneut


def test_taeglich_protokoll_und_push(tmp_path, monkeypatch):
    import taeglich
    gesendet = []
    monkeypatch.setenv("NTFY_TOPIC", "test-thema")
    monkeypatch.setattr(taeglich.requests, "post", lambda url, data=None, **kw: gesendet.append((url, data.decode())))
    monkeypatch.setattr(ta, "ergebnisse_holen", lambda base, **kw: {"ok": True})

    def morgen(base, tag, log=print, **kw):
        log("Rennkarte gebaut: racecard_20261115.html")
        log("irgendwas Unwichtiges")
        raise RuntimeError("kaputt")
    monkeypatch.setattr(ta, "morgen", morgen)
    rc = taeglich.main(["--base", str(tmp_path)])
    assert rc == 1
    log = next((tmp_path / "logs").glob("taeglich_*.log")).read_text()
    assert "Rennkarte gebaut" in log and "Tagesablauf fehlgeschlagen: RuntimeError: kaputt" in log
    texte = [t for _, t in gesendet]
    assert all(u == "https://ntfy.sh/test-thema" for u, _ in gesendet)
    assert any("Rennkarte gebaut" in t for t in texte) and any("fehlgeschlagen" in t for t in texte)
    assert not any("Unwichtiges" in t for t in texte)


class _Antwort:
    def __init__(self, code=200):
        self.status_code, self.text = code, "x"

    def json(self):
        return {"claude_code_session_url": "https://claude.ai/code/session_x"}


def test_durchgang_nach_festkursen(tmp_path, monkeypatch):
    monkeypatch.setenv("DURCHGANG_TOKEN", "sk-ant-oat01-test")
    aufrufe = []

    def post(url, headers=None, json=None, timeout=None):
        aufrufe.append((url, headers, json["text"]))
        return _Antwort()
    races = {r["race_id"]: r for r in [_r("20261115R1C1", 1, "13:00", fk=5.0), _r("20261115R1C2", 1, "13:30"),
                                       _r("20261115R1C3", 1, "14:00", fk=4.0, name="PRIX DES PUR-SANG ARABES"),
                                       _r("20261115R2C1", 2, "11:00", fk=3.0, course="LYON")]}
    daten = {"races": races}
    neu = ta.durchgang_nach_festkursen(tmp_path, TAG, daten, "12:00", log=lambda *a: None, _post=post)
    assert neu == ["20261115R1C1"]                     # ohne Festkurs, Araber, schon gestartet: nicht
    url, h, text = aufrufe[0]
    assert url == "https://api.anthropic.com/v1/claude_code/routines/trig_018LVkAy3xCAZHjqQUB9AcDu/fire"
    assert h["Authorization"] == "Bearer sk-ant-oat01-test" and "R1C1" in text
    assert ta.durchgang_nach_festkursen(tmp_path, TAG, daten, "12:05", log=lambda *a: None, _post=post) == []
    races["20261115R1C2"]["runners"][0]["fk"] = {"sieg": 6.0}   # zweite Etappe: neue Festkurse -> neuer Start
    assert ta.durchgang_nach_festkursen(tmp_path, TAG, daten, "12:30", log=lambda *a: None, _post=post) == ["20261115R1C2"]
    assert len(aufrufe) == 2
    # Fehler beim Start: kein Merker, der nächste Aufruf versucht es erneut
    races["20261115R2C1"]["time"] = "18:00"
    assert ta.durchgang_nach_festkursen(tmp_path, TAG, daten, "12:40", log=lambda *a: None,
                                        _post=lambda *a, **k: _Antwort(500)) == []
    assert ta.durchgang_nach_festkursen(tmp_path, TAG, daten, "12:45", log=lambda *a: None, _post=post) == ["20261115R2C1"]


def test_durchgang_ohne_token_oder_fehler(monkeypatch):
    monkeypatch.delenv("DURCHGANG_TOKEN", raising=False)
    meld = []
    assert ta.durchgang_ausloesen("x", log=meld.append, _post=lambda *a, **k: _Antwort()) is False
    assert "kein DURCHGANG_TOKEN" in meld[-1]
    monkeypatch.setenv("DURCHGANG_TOKEN", "t")
    assert ta.durchgang_ausloesen("x", log=meld.append, _post=lambda *a, **k: _Antwort(401)) is False
    assert "HTTP 401" in meld[-1]


def test_durchgang_nur_fuer_heute(tmp_path, monkeypatch):
    monkeypatch.setenv("DURCHGANG_TOKEN", "t")
    daten = {"races": {"20200101R1C1": _r("20200101R1C1", 1, "23:59", fk=5.0)}}
    assert ta.durchgang_nach_festkursen(tmp_path, date(2020, 1, 1), daten, log=lambda *a: None,
                                        _post=lambda *a, **k: _Antwort()) == []


def test_pause_vor_karte_und_zwischen_veranstaltungen(tmp_path):
    """VM-Modus: langer Leerlauf -> Wecken planen und enden; der nächste Lauf setzt mit karte=False fort."""
    rennen = [_r("20261115R1C1", 1, "13:00"), _r("20261115R2C1", 2, "19:00", course="LYON")]
    geweckt = []
    uhr = Uhr("06:50")
    k, d = Karte(tmp_path, uhr, rennen, {"R1": "12:15", "R2": "18:15"}), Dash()
    lauf = lambda **kw: ta.morgen(tmp_path, TAG, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                                  pause=lambda z: geweckt.append(z.strftime("%H:%M")) or True,
                                  _racecard=k, _value_bets=d, _boden_fg=FG({}), **kw)
    erg = lauf()
    assert d.n == 1 and not k.runs and geweckt == ["11:20"]      # Karte 11:30, 10 min vorher wecken
    assert erg["pause"] and not uhr.schlaf                       # nicht gewartet
    uhr.t = uhr.t.replace(hour=11, minute=21)                    # nach dem Wecken: Karte bauen, R1-Festkurse
    erg = lauf(dashboard=False)
    assert d.n == 1 and k.runs == ["11:30"] and geweckt[-1] == "18:00"   # R2-Festkurse ab 18:10
    assert erg["festkurse"] == {"R1": "da"} and erg["pause"]
    uhr.t = uhr.t.replace(hour=18, minute=1)
    erg = lauf(dashboard=False, karte=False)
    assert k.runs == ["11:30"] and erg["festkurse"] == {"R1": "da", "R2": "da"} and not erg["pause"]


def test_pause_kurz_oder_nicht_geplant_wartet(tmp_path):
    uhr = Uhr("11:00")                                           # Karte 11:30: nur 30 min -> warten
    k = Karte(tmp_path, uhr, [_r("20261115R1C1", 1, "13:00")], {"R1": "12:15"})
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    pause=lambda z: 1 / 0, _racecard=k, _boden_fg=FG({}))
    assert k.runs == ["11:30"] and not erg["pause"]
    uhr2 = Uhr("07:00")                                          # Planen schlägt fehl -> wie bisher warten
    k2 = Karte(tmp_path / "b", uhr2, [_r("20261115R1C1", 1, "13:00")], {"R1": "12:15"})
    erg = ta.morgen(tmp_path / "b", TAG, dashboard=False, jetzt=uhr2.jetzt, schlafen=uhr2.schlafen,
                    log=lambda *a: None, pause=lambda z: False, _racecard=k2, _boden_fg=FG({}))
    assert k2.runs == ["11:30"] and not erg["pause"] and erg["festkurse"] == {"R1": "da"}


def test_wecken_planen_gcloud(monkeypatch):
    import types
    import taeglich
    aufrufe = []
    monkeypatch.setenv("PT2026_WECKJOB", "mein-job")
    ok = taeglich.wecken_planen(datetime(2026, 11, 15, 11, 20, tzinfo=PARIS), log=lambda *a: None,
                                _run=lambda cmd, **kw: aufrufe.append(cmd) or types.SimpleNamespace(returncode=0))
    assert ok and aufrufe[0][:6] == ["gcloud", "scheduler", "jobs", "update", "http", "mein-job"]
    assert "--schedule=20 11 15 11 *" in aufrufe[0] and "--time-zone=Europe/Paris" in aufrufe[0]
    nein = taeglich.wecken_planen(datetime(2026, 11, 15, 11, 20, tzinfo=PARIS), log=lambda *a: None,
                                  _run=lambda cmd, **kw: types.SimpleNamespace(returncode=1, stderr="denied", stdout=""))
    assert nein is False


def test_taeglich_fortsetzung_nach_pause(tmp_path, monkeypatch):
    import taeglich
    holen, laeufe = [], []
    monkeypatch.setattr(ta, "ergebnisse_holen", lambda base, **kw: holen.append(1) or {"ok": True})
    monkeypatch.delenv("PT2026_TOTO", raising=False)

    def morgen(base, tag, log=print, **kw):
        laeufe.append({k: v for k, v in kw.items() if k != "pause"} | {"pause": "pause" in kw})
        return {"pause": "2026-11-15T11:20:00+01:00"} if len(laeufe) == 1 else {"pause": None}
    monkeypatch.setattr(ta, "morgen", morgen)
    assert taeglich.main(["--base", str(tmp_path), "--pausen"]) == 0
    (tmp_path / "racecards").mkdir()
    (tmp_path / "racecards" / f"racecard_{taeglich.pmu.heute():%Y%m%d}_daten.json").write_text("{}")
    assert taeglich.main(["--base", str(tmp_path), "--pausen"]) == 0
    assert holen == [1]                                          # Ergebnisse nur im ersten Lauf
    assert laeufe[0] == {"dashboard": True, "karte": True, "toto": True, "pause": True}
    assert laeufe[1] == {"dashboard": False, "karte": False, "toto": True, "pause": True}
    assert "Pause" in next((tmp_path / "logs").glob("taeglich_*.log")).read_text()


def test_karte_wiederholt_bei_pmu_fehler(tmp_path):
    uhr = Uhr("11:30")
    k = Karte(tmp_path, uhr, [_r("20261115R1C1", 1, "13:00")], {"R1": "12:10"})
    echt, fehler = k.programm, {"n": 0}

    def programm(tag):
        fehler["n"] += 1
        if fehler["n"] < 3:
            raise RuntimeError("PMU-Programm nicht erreichbar")
        return echt(tag)
    k.programm = programm
    zeilen = []
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: zeilen.append(" ".join(map(str, a))),
                    _racecard=k, _boden_fg=FG({}))
    assert fehler["n"] == 3 and k.runs == ["11:36"]              # zwei Fehlversuche, je 3 min Pause
    assert erg["festkurse"] == {"R1": "da"} and sum("neuer Versuch" in z for z in zeilen) == 2


def test_drive_abwarten():
    import types
    schlaf = []
    stats = iter([1, 1, 0, 0, 0])

    def post(url, **kw):
        n = next(stats)
        return types.SimpleNamespace(json=lambda: {"diskCache": {"uploadsInProgress": n, "uploadsQueued": 0}})
    ta.drive_abwarten(log=lambda *a: None, _post=post, _schlafen=schlaf.append)
    assert schlaf[0] == 10 and sum(schlaf) == 20       # Probe, einmal offen, dann zweimal leer

    def kein_rclone(url, **kw):
        raise ConnectionError("kein rclone")
    schlaf.clear()
    ta.drive_abwarten(log=lambda *a: None, _post=kein_rclone, _schlafen=schlaf.append)
    assert schlaf == [ta.DRIVE_WARTEN_OHNE_RC_S]


def test_start_meldungen_leise(tmp_path, monkeypatch):
    import taeglich
    gesendet = []
    monkeypatch.setenv("NTFY_TOPIC", "t")
    monkeypatch.setattr(taeglich.requests, "post",
                        lambda url, data=None, headers=None, **kw: gesendet.append((data.decode(), headers["Priority"])))
    log = taeglich.Protokoll(tmp_path / "l.log")
    log("Rennkarte wird gebaut (erstes Rennen 13:00) …")
    log("Festkurs-Abfrage beginnt: R1 TOULOUSE (erstes Rennen 13:00)")
    log("Rennkarte gebaut: racecard_20261115.html")
    log("12:10 Festkurse holen für R1 TOULOUSE (8 Rennen)")       # Wiederholungen: kein Push
    assert [p for _, p in gesendet] == ["low", "low", "default"]


def test_festkurs_start_nur_einmal(tmp_path):
    uhr = Uhr("12:00")
    k = Karte(tmp_path, uhr, [_r("20261115R1C1", 1, "13:00")], {"R1": "12:15"})
    zeilen = []
    ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen,
              log=lambda *a: zeilen.append(" ".join(map(str, a))), _racecard=k, _boden_fg=FG({}))
    assert sum("Festkurs-Abfrage beginnt: R1" in z for z in zeilen) == 1 and k.fk_aufrufe == ["12:10", "12:20"]
    assert any(z.startswith("Rennkarte wird gebaut") for z in zeilen)


class TotoPMU:
    """Ersatz für die PMU-Quelle der Toto-Erfassung: merkt sich, wann welches Rennen abgefragt wurde."""
    def __init__(self, uhr, startzeiten=None, fehler=()):
        self.uhr, self.startzeiten_, self.fehler, self.aufrufe = uhr, startzeiten or {}, set(fehler), []

    def startzeiten(self, tag):
        return dict(self.startzeiten_)

    def teilnehmer(self, tag, reunion, course):
        hhmm = self.uhr.jetzt().strftime("%H:%M")
        self.aufrufe.append((hhmm, f"R{reunion}C{course}"))
        if (hhmm, f"R{reunion}C{course}") in self.fehler:
            raise ConnectionError("PMU antwortet nicht")
        return {"participants": [{"numPmu": 1, "dernierRapportDirect": {"rapport": 3.0}}]}


def _zwei_veranstaltungen():
    return [_r("20261115R1C1", 1, "13:00"), _r("20261115R1C2", 1, "13:30"),
            _r("20261115R2C1", 2, "16:00", course="LYON"),
            _r("20261115R2C3", 2, "15:40", course="LYON", name="PRIX DES PUR-SANG ARABES")]


def test_toto_abfragen_neben_festkursen(tmp_path):
    uhr = Uhr("07:00")
    k, q = Karte(tmp_path, uhr, _zwei_veranstaltungen(), {"R1": "12:15", "R2": "15:15"}), TotoPMU(uhr)
    erg = ta.morgen(tmp_path, TAG, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None, toto=True,
                    _racecard=k, _value_bets=Dash(), _boden_fg=FG({}), _toto_quelle=q)
    assert k.runs == ["11:30"]                                       # wie ohne Toto
    assert k.fk_aufrufe == ["12:10", "12:20", "15:10", "15:20"]
    assert erg["festkurse"] == {"R1": "da", "R2": "da"}
    assert q.aufrufe == [("12:00", "R1C1"), ("12:30", "R1C1"), ("12:30", "R1C2"), ("12:45", "R1C1"),
                         ("12:55", "R1C1"), ("12:58", "R1C1"), ("13:00", "R1C2"), ("13:15", "R1C2"),
                         ("13:25", "R1C2"), ("13:28", "R1C2"),
                         ("15:00", "R2C1"), ("15:30", "R2C1"), ("15:45", "R2C1"), ("15:55", "R2C1"),
                         ("15:58", "R2C1")]                         # Araber (R2C3) nicht
    assert uhr.jetzt().strftime("%H:%M") == "16:05"                  # bis letztes Rennen + 5 min
    assert len(pd.read_csv(tmp_path / "toto" / "toto_20261115.csv")) == 15


def test_toto_fehler_und_verschobener_start(tmp_path):
    uhr = Uhr("11:40")
    k = Karte(tmp_path, uhr, [_r("20261115R1C1", 1, "13:00")], {"R1": "12:15"})
    q = TotoPMU(uhr, startzeiten={"20261115R1C1": "13:10"}, fehler={("12:10", "R1C1")})
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    toto=True, _racecard=k, _boden_fg=FG({}), _toto_quelle=q)
    assert k.fk_aufrufe == ["12:10", "12:20"] and erg["festkurse"] == {"R1": "da"}
    # 60 min laut Karte um 12:00 (PMU kennt da schon 13:10, also erst 12:10 – dort Fehler), dann nach 13:10
    assert q.aufrufe == [("12:10", "R1C1"), ("12:40", "R1C1"), ("12:55", "R1C1"), ("13:05", "R1C1"),
                         ("13:08", "R1C1")]
    assert uhr.jetzt().strftime("%H:%M") == "13:15"
    assert list(pd.read_csv(tmp_path / "toto" / "toto_20261115.csv")["minuten_soll"]) == [30, 15, 5, 2]


def test_toto_pause_nur_bei_langen_luecken(tmp_path):
    rennen = [_r("20261115R1C1", 1, "13:00"), _r("20261115R2C1", 2, "19:00", course="LYON")]
    geweckt, uhr = [], Uhr("11:21")
    k, q = Karte(tmp_path, uhr, rennen, {"R1": "12:15", "R2": "18:15"}), TotoPMU(uhr)
    lauf = lambda **kw: ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen,
                                  log=lambda *a: None, pause=lambda z: geweckt.append(z.strftime("%H:%M")) or True,
                                  toto=True, _racecard=k, _boden_fg=FG({}), _toto_quelle=q, **kw)
    erg = lauf()
    assert k.fk_aufrufe == ["12:10", "12:20"] and erg["pause"]
    assert geweckt == ["17:50"]                                      # R2: 60-min-Abfrage 18:00 vor Festkursen 18:10
    assert q.aufrufe[-1] == ("12:58", "R1C1")
    uhr.t = uhr.t.replace(hour=17, minute=51)
    erg = lauf(karte=False)
    assert not erg["pause"] and k.fk_aufrufe == ["12:10", "12:20", "18:10", "18:20"]
    assert [a for a in q.aufrufe if a[1] == "R2C1"] == [("18:00", "R2C1"), ("18:30", "R2C1"), ("18:45", "R2C1"),
                                                        ("18:55", "R2C1"), ("18:58", "R2C1")]
    assert len(q.aufrufe) == 10                                       # R1 nach dem Wecken nicht erneut


def test_taeglich_toto_schalter(tmp_path, monkeypatch):
    import taeglich
    laeufe = []
    monkeypatch.setattr(ta, "ergebnisse_holen", lambda base, **kw: {"ok": True})
    monkeypatch.setattr(ta, "morgen", lambda base, tag, log=print, **kw: laeufe.append(kw.get("toto")) or {})
    monkeypatch.delenv("PT2026_TOTO", raising=False)
    taeglich.main(["--base", str(tmp_path / "a")])
    monkeypatch.setenv("PT2026_TOTO", "0")
    taeglich.main(["--base", str(tmp_path / "b")])
    assert laeufe == [True, False]                                    # an, außer PT2026_TOTO=0


def _etappen(tmp_path, c3_ab):
    """R1: C1 13:00 (Festkurse ab 12:10), C2 14:00 (nie), C3 15:00 (ab c3_ab)."""
    uhr = Uhr("12:00")
    rennen = [_r("20261115R1C1", 1, "13:00"), _r("20261115R1C2", 1, "14:00"), _r("20261115R1C3", 1, "15:00")]
    k = Karte(tmp_path, uhr, rennen, {})
    ab = {"20261115R1C1": "12:10", "20261115R1C3": c3_ab}

    def fk(base, tag):
        jetzt = uhr.jetzt().strftime("%H:%M")
        k.fk_aufrufe.append(jetzt)
        d = json.loads(k._pfad().read_text())
        for rid, r in d["races"].items():
            if rid in ab and jetzt >= ab[rid]:
                for x in r["runners"]:
                    x["fk"] = {"sieg": 5.0}
        k._pfad().write_text(json.dumps(d))
    k.festkurse_aktualisieren = fk
    erg = ta.morgen(tmp_path, TAG, dashboard=False, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None,
                    _racecard=k, _boden_fg=FG({}))
    return k, erg


def test_festkurse_nach_erstem_start_alle_30_min(tmp_path):
    k, erg = _etappen(tmp_path, "14:20")
    # vor dem ersten Start (13:00) alle 10 min, danach alle 30 min; C2 ab 14:00 gestartet, C3 kommt 14:20 -> 14:30
    assert k.fk_aufrufe == ["12:10", "12:20", "12:30", "12:40", "12:50", "13:00", "13:30", "14:00", "14:30"]
    assert erg["festkurse"]["R1"] == "1 von 3 Rennen ohne Festkurse gestartet"


def test_festkurse_bis_zum_letzten_start(tmp_path):
    k, erg = _etappen(tmp_path, "99:99")
    assert k.fk_aufrufe[-1] == "14:30"                           # C3 startet 15:00: danach nicht mehr fragen
    assert erg["festkurse"]["R1"] == "2 von 3 Rennen ohne Festkurse gestartet"


class TotoTraining:
    """Ersatz für toto_modell: merkt sich, wann trainiert wurde; dauer: so viele Minuten (bis zur Frist, dann
    Zeitlimit wie im echten Training); fehler: wirft beim Training."""
    class Zeitlimit(Exception):
        pass

    def __init__(self, uhr, faellig=True, dauer=1, fehler=False):
        self.uhr, self.ist_faellig, self.dauer, self.fehler = uhr, faellig, dauer, fehler
        self.laeufe, self.fristen = [], []

    def faellig(self, base, tag):
        return (True, "Montag") if self.ist_faellig else (False, "kein Montag")

    def trainieren(self, base, tag, frist=None, uhr=None, log=print):
        self.laeufe.append(self.uhr.jetzt().strftime("%H:%M"))
        self.fristen.append(frist.strftime("%H:%M"))
        if self.fehler:
            raise RuntimeError("kaputt")
        ende = self.uhr.jetzt() + timedelta(minutes=self.dauer)
        if ende > frist:
            self.uhr.t = frist + timedelta(seconds=5)
            raise self.Zeitlimit("Frist überschritten")
        self.uhr.t = ende
        return {"version": 1}

    @staticmethod
    def kurz(erg):
        return f"Toto-Training v{erg['version']} fertig"


def _montag(tmp_path, start, training, **kw):
    uhr = Uhr(start)
    training.uhr = uhr
    k = Karte(tmp_path, uhr, [_r("20261115R1C1", 1, "13:00")], {"R1": "12:15"})
    zeilen = []
    erg = ta.morgen(tmp_path, TAG, jetzt=uhr.jetzt, schlafen=uhr.schlafen,
                    log=lambda *a: zeilen.append(" ".join(map(str, a))), toto=True, _racecard=k,
                    _value_bets=Dash(), _boden_fg=FG({}), _toto_quelle=TotoPMU(uhr), _toto_modell=training, **kw)
    return k, erg, zeilen


def test_toto_training_nach_dashboard_vor_karte(tmp_path):
    t = TotoTraining(None, dauer=4)
    k, erg, zeilen = _montag(tmp_path, "07:00", t)
    assert t.laeufe == ["07:00"] and t.fristen == ["07:10"]          # höchstens TOTO_TRAINING_MIN
    assert k.runs == ["11:30"] and k.fk_aufrufe == ["12:10", "12:20"]  # Karte und Festkurse wie immer
    assert any("Toto-Training v1 fertig" in z for z in zeilen)


def test_toto_training_ueber_zeitlimit_verzoegert_die_karte_nicht(tmp_path):
    t = TotoTraining(None, dauer=60)
    k, erg, zeilen = _montag(tmp_path, "11:15", t)                   # Karte um 11:30: 15 min Zeit
    assert t.fristen == ["11:25"]
    assert k.runs == ["11:30"] and erg["festkurse"] == {"R1": "da"}
    assert any("Toto-Training fehlgeschlagen" in z and "alte Version bleibt aktiv" in z for z in zeilen)


def test_toto_training_zu_knapp_vor_der_karte_danach(tmp_path):
    t = TotoTraining(None)
    k, erg, zeilen = _montag(tmp_path, "11:25", t)                   # nur 5 min bis zur Karte
    assert k.runs == ["11:30"] and t.laeufe == ["11:30"]               # nach der Karte, vor den Festkursen (12:10)
    assert t.fristen == ["11:40"] and k.fk_aufrufe == ["12:10", "12:20"]
    assert any("Toto-Training verschoben" in z for z in zeilen)


def test_toto_training_sonst_am_ende_des_tages(tmp_path):
    t = TotoTraining(None)
    k, erg, zeilen = _montag(tmp_path, "12:05", t)                   # Karte sofort, Festkurse ab 12:10
    assert k.fk_aufrufe == ["12:10", "12:20"]
    assert t.laeufe == ["13:05"]                                       # nach dem letzten Rennen + 5 min
    assert zeilen[-1] == "Tagesablauf fertig."


def test_toto_training_fehler_haelt_den_tag_nicht_auf(tmp_path):
    t = TotoTraining(None, fehler=True)
    k, erg, zeilen = _montag(tmp_path, "07:00", t)
    assert t.laeufe == ["07:00"] and k.runs == ["11:30"] and erg["festkurse"] == {"R1": "da"}
    assert any(z.startswith("Toto-Training fehlgeschlagen: RuntimeError") for z in zeilen)


def test_toto_training_nicht_faellig_und_vor_pause(tmp_path):
    t = TotoTraining(None, faellig=False)
    k, erg, zeilen = _montag(tmp_path, "07:00", t)
    assert t.laeufe == [] and any("Toto-Training: heute nicht (kein Montag)" in z for z in zeilen)
    t2 = TotoTraining(None)
    _, erg, _ = _montag(tmp_path / "b", "07:00", t2, pause=lambda z: True)
    assert erg["pause"] and t2.laeufe == ["07:00"]                    # vor der Pause der VM


def test_toto_aus_kein_training(tmp_path):
    uhr = Uhr("07:00")
    t = TotoTraining(uhr)
    k = Karte(tmp_path, uhr, [_r("20261115R1C1", 1, "13:00")], {"R1": "12:15"})
    ta.morgen(tmp_path, TAG, jetzt=uhr.jetzt, schlafen=uhr.schlafen, log=lambda *a: None, toto=False,
              _racecard=k, _value_bets=Dash(), _boden_fg=FG({}), _toto_modell=t)
    assert t.laeufe == [] and k.runs == ["11:30"]


def test_lernschleife_ernten_nie_fatal(tmp_path):
    class _Pool:
        def __init__(self, fehler=False):
            self.fehler = fehler

        def nachholen(self, base, heute, log=print):
            if self.fehler:
                raise OSError("Drive weg")
            return [{"tag": "20261215", "status": "geerntet", "rennen": 7},
                    {"tag": "20261214", "status": "vorhanden"}, {"tag": "20261213", "status": "vorhanden"}]

    zeilen = []
    assert ta.lernschleife_ernten(tmp_path, log=zeilen.append, _pool=_Pool()) == {"geerntet": 1, "vorhanden": 2}
    assert any("20261215 (7 Rennen)" in z for z in zeilen)
    assert ta.lernschleife_ernten(tmp_path, log=zeilen.append, _pool=_Pool(fehler=True)) == {"fehler": 1}
    assert "fehlgeschlagen" in zeilen[-1]

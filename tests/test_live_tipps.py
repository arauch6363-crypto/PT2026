"""Live-Tipps: gesendeter Payload des Wett-Agenten → Ablage (wett_ausloesen) → Pool und Dashboard (value_bets, JS)."""
import importlib.util
import json
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import value_bets as vb
import wett_ausloesen as wa
import wettregel as wr

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ausloesen_live", ROOT / "agent_wettstar" / "ausloesen.py")
au = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(au)


def _t(rid, nr, fk=6.0, p=0.25, **kw):
    return {"race_id": rid, "nr": nr, "name": f"H{nr}", "kennzeichen": "MODELL", "fk": fk, "mq": fk, "p": p, **kw}


def _payload(*ts, dg="durchgang_20261223_1309.json", **kw):
    return {"datum": "2026-12-23", "durchgang": dg, "tipps": list(ts), **kw}


def _lauf(d):
    return lambda cmd, **kw: SimpleNamespace(stdout=json.dumps(d), stderr="", returncode=0)


def _lesen(base, name="wett_tipps_20261223_1309.json"):
    return json.loads((base / "racecards" / name).read_text(encoding="utf-8"))


def test_payload_wird_nach_dem_start_abgelegt(tmp_path):
    rc = tmp_path / "racecards"
    rc.mkdir()
    (rc / "racecard_20261223_daten.json.gz").write_bytes(b"")
    (rc / "durchgang_20261223_1309.json").write_text("{}", encoding="utf-8")
    d = {"gestartet": True, "session_id": "s1", "tipps": 1, "payload": _payload(_t("R1", 2, klasse="A"), startbank=400)}
    assert wa.ausloesen_alle(tmp_path, date(2026, 12, 23), log=lambda *a: None, _run=_lauf(d))[0]["erledigt"]
    x = _lesen(tmp_path)
    assert (x["session_id"], x["datum"], [t["nr"] for t in x["tipps"]]) == ("s1", "2026-12-23", [2]) and "startbank" not in x
    wa.tipps_ablegen(tmp_path, _payload(_t("R1", 2, fk=9.0), _t("R2", 1)))      # derselbe Durchgang: nur neue Tipps dazu
    assert [(t["race_id"], t["nr"], t["fk"]) for t in _lesen(tmp_path)["tipps"]] == [("R1", 2, 6.0), ("R2", 1, 6.0)]
    assert wa.tipps_ablegen(tmp_path, _payload(_t("R3", 1), dry_run=True)) is None
    assert wa.tipps_ablegen(tmp_path, _payload(_t("R3", 1), dg="../x.json")) is None


def test_ablagefehler_haelt_den_merker_nicht_auf(tmp_path, monkeypatch):
    rc = tmp_path / "racecards"
    rc.mkdir()
    (rc / "racecard_20261223_daten.json.gz").write_bytes(b"")
    (rc / "durchgang_20261223_1309.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(wa, "tipps_ablegen", lambda *a, **k: (_ for _ in ()).throw(OSError("voll")))
    d, meld = {"gestartet": True, "session_id": "s1", "tipps": 1, "payload": _payload(_t("R1", 2))}, []
    assert wa.ausloesen_alle(tmp_path, date(2026, 12, 23), log=meld.append, _run=_lauf(d))[0]["erledigt"]
    assert wa.offen(tmp_path, date(2026, 12, 23)) == [] and any("nicht abgelegt" in m for m in meld)


def test_nachholen_einmal_und_bei_fehler_erneut(tmp_path):
    (tmp_path / "racecards").mkdir()
    x = {"payload": _payload(_t("R1", 2)), "session_id": "s1", "gesendet": "2026-12-23T12:11:00Z"}
    meld = []
    assert wa.payloads_nachholen(tmp_path, log=meld.append, _run=_lauf({"fehler": "WETT_AGENT_API_KEY fehlt"})) == 0
    assert "API_KEY fehlt" in meld[-1]
    assert wa.payloads_nachholen(tmp_path, log=meld.append, _run=_lauf({"gesendet": [x], "fehler": 1})) == 1    # nochmal
    assert wa.payloads_nachholen(tmp_path, log=meld.append, _run=_lauf({"gesendet": [x, x], "fehler": 0})) == 2
    assert len(_lesen(tmp_path)["tipps"]) == 1
    assert wa.payloads_nachholen(tmp_path, _run=lambda *a, **k: pytest.fail("schon nachgeholt")) == 0


def test_gesendete_payloads_aus_den_sessions(monkeypatch):
    p = _payload(_t("R1", 2))
    text = lambda t: [{"type": "text", "text": t}]
    antworten = {
        "s1": [{"type": "agent.message", "content": text('{"tipps": [], "datum": "x"}')},
               {"type": "user.message", "content": text(json.dumps(p))}],
        "s3": [{"type": "user.message", "content": text("Hallo {kein json")}]}
    sitzungen = [{"id": "s3", "created_at": "2026-12-23T13:00:00Z"}, {"id": "s2", "metadata": {"dry_run": "1"}},
                 {"id": "s1", "created_at": "2026-12-23T12:00:00Z"}, {"id": "s4", "created_at": "2026-12-23T14:00:00Z"}]

    def http(methode, url, key, body=None):
        assert methode == "GET"
        if "/events" not in url:
            assert "created_at%5Bgte%5D=2026-11-24" in url
            return {"data": sitzungen}
        sid = url.split("/")[-2]
        if sid == "s4":
            raise OSError("weg")
        return {"data": antworten[sid]}
    monkeypatch.setattr(au, "_http", http)
    assert au.gesendete("k", datetime(2026, 11, 24, tzinfo=au.durchgang.PARIS)) == {
        "gesendet": [{"payload": p, "session_id": "s1", "gesendet": "2026-12-23T12:00:00Z"}], "fehler": 1}


def test_arten_und_einsatz_nach_der_regel_des_tages(tmp_path):
    ts = [_t("R1", 1, klasse="A"), _t("R1", 2, klasse="B"), _t("R1", 3, klasse="B", top_vf=True), _t("R1", 4, klasse="B", gold=True),
          _t("R1", 5), _t("R1", 6, kennzeichen="NAP"), _t("R1", 7, kennzeichen="BET"), _t("R1", 8, klasse="C", top_vf=True), _t("R1", 9, fk=None)]
    for tag in ("20261223", "20261224"):
        (tmp_path / f"wett_tipps_{tag}_1309.json").write_text(json.dumps({"tipps": ts}), encoding="utf-8")
    a, b = (vb.live_tipps(tmp_path, t) for t in ("20261223", "20261224"))
    assert [x["art"] for x in a.values()] == ["A", "B", "C", "Gold", "Alt", "NAP", "BET", "C"]          # ohne Festkurs: keiner
    assert a[("R1", 3)]["st"] == wr.einsatz_ab(0.25, 6.0, 1000, "B") and a[("R1", 6)]["st"] == wr.einsatz(0.25, 6.0, 1000, nap=True)
    p, fk = 0.10, 12.0                                                                            # Modell C: ab 24.12. halbiert
    (tmp_path / "wett_tipps_20261223_1400.json").write_text(json.dumps({"tipps": [_t("R2", 1, fk, p, klasse="C", top_vf=True)]}), encoding="utf-8")
    (tmp_path / "wett_tipps_20261224_1400.json").write_text(json.dumps({"tipps": [_t("R2", 1, fk, p, klasse="C", top_vf=True)]}), encoding="utf-8")
    assert [vb.live_tipps(tmp_path, t)[("R2", 1)]["st"] for t in ("20261223", "20261224")] == [15, 8]


def _pool():
    z = lambda d, rid, no, live, fk, st, won, pos, **kw: {
        "date": d, "race_id": rid, "no": no, "live": live, "live_fk": fk, "live_st": st, "won": won, "placed": bool(pos and pos <= 3),
        "pos": pos, "settled": True, "nr": False, "toto_end": 5.5, "sieger_n": 1, **kw}
    return pd.DataFrame([
        z("20261222", "20261222R1C1", 3, "B", 6.0, 15.0, True, 1), z("20261222", "20261222R1C2", 1, "Gold", 9.0, 15.0, False, 2),
        z("20261223", "20261223R1C1", 2, "A", 4.0, 10.0, True, 1, sieger_n=2, toto_end=None), z("20261223", "20261223R1C2", 7, "C", 12.0, 15.0, False, 5),
        z("20261223", "20261223R1C3", 1, "B", 3.0, 15.0, False, None, nr=True), z("20261224", "20261224R1C1", 4, "B", 7.0, 15.0, False, None, settled=False),
        z("20261223", "20261223R1C2", 8, None, None, None, True, 1)])


def test_live_wetten_python():
    w = vb.live_wetten(_pool())
    assert list(w["live"]) == ["B", "Gold", "A", "C"]                       # Nichtstarter und offene nicht
    assert list(w["profit"]) == [74.25, -15.75, 9.5, -15.75]                # 5 % Steuer, totes Rennen: Festkurs ÷ 2
    assert list(w["profit_toto"]) == [67.5, -15.0, 9.5, -15.0]
    assert vb.regel_auswertung(w)["n"] == 4 and vb.live_wetten(vb._leerer_pool()).empty


def test_live_wetten_dashboard_gleich_python(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node fehlt")
    t = vb.TEMPLATE.read_text(encoding="utf-8")
    pool = _pool()
    zeilen = [{k: vb._json_wert(v) for k, v in r.items()} for r in pool.to_dict("records")]
    js = tmp_path / "t.js"
    js.write_text(t[t.index("// SIM-START"):t.index("// SIM-END")] + f"\nconst W = liveWetten({json.dumps(zeilen)});\n"
                  "console.log(JSON.stringify([W.map(x => [x.race_id, x.no, x.stake, x.profit, x.profit_toto]), regelAuswertung(W)]));", encoding="utf-8")
    w, g = json.loads(subprocess.run(["node", str(js)], capture_output=True, text=True, check=True).stdout)
    p = vb.live_wetten(pool)
    assert w == [[r.race_id, r.no, r.stake, r.profit, r.profit_toto] for r in p.itertuples()]
    erw = vb.regel_auswertung(p)
    assert all(g[k] == pytest.approx(v) for k, v in erw.items())


def test_live_tipp_bleibt_im_pool_auch_ohne_value(tmp_path):
    lauf = lambda no, sieg, fk: {"no": no, "horse": f"H{no}", "power": {"sieg": sieg, "wert": 1.1, "p": 100}, "fk": {"sieg": fk}}
    rn = {"race_id": "20261223R1C1", "reunion": 1, "race_no": 1, "course": "X", "runners": [lauf(1, 0.5, 1.5), lauf(2, 0.3, 5.0), lauf(3, 0.2, 2.0)]}
    k = tmp_path / "racecard_20261223_daten.json"
    k.write_text(json.dumps({"date": "2026-12-23", "races": {"a": rn}}), encoding="utf-8")
    ohne = vb.load_day(k, None)
    assert 1 not in set(ohne["no"]) and ohne["live"].isna().all()
    wa.tipps_ablegen(tmp_path.parent, _payload(_t("x", 1)))                    # andere Ablage stört nicht
    (tmp_path / "wett_tipps_20261223_1309.json").write_text(json.dumps({"tipps": [_t(rn["race_id"], 1, 2.2, 0.5, klasse="A"), _t("weg", 9)]}), encoding="utf-8")
    with pytest.warns(UserWarning, match="1 Live-Tipps nicht in der Karte"):
        mit = vb.load_day(k, None)
    r = mit[mit["no"] == 1].iloc[0]
    assert (r["live"], r["live_fk"], r["settled"]) == ("A", 2.2, False) and mit["live"].notna().sum() == 1
    d = vb.dashboard_daten(mit)
    assert {"live", "live_fk", "live_st"} <= set(d["spalten"])

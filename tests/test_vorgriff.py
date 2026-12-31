"""vorgriff_messen: Vorgriff in TR und ARR (#369) – mit den erfundenen Rennen des Vorhersage-Tests, ohne Netz."""
import hashlib
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hypothesen_backtest as hb  # noqa: E402
import modelltests  # noqa: E402
import power_modell as pm  # noqa: E402
import racecard as rc  # noqa: E402
import timeform_ratings  # noqa: E402
import vorgriff  # noqa: E402
import vorhersage_fall as vf  # noqa: E402

BIS = "2025-10-04"
# force_col_wise: Sonst wählt LightGBM die Rechenweise nach einer Zeitmessung, und zwei Läufe weichen in der letzten Stelle ab
KLEIN = dict(seeds=2, runden=40, aufwaermen=45,
             params={"learning_rate": .08, "min_data_in_leaf": 20, "force_col_wise": True})
STILL = lambda *a, **k: None  # noqa: E731


@pytest.fixture(scope="module", autouse=True)
def schnell():
    """Duelle kosten die meiste Zeit und hängen nicht an TR oder ARR; ins Netz darf nichts."""
    def leer(h, maske, **k):
        return pd.DataFrame(np.nan, index=h.index, columns=["duel_score", "duel_rank", "duel_of", "duel_weight"])

    def kein_netz(*a, **k):
        raise AssertionError("kein Netz im Test")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hb, "duell_merkmale", leer)
        mp.setattr(modelltests.requests, "post", kein_netz)
        mp.setattr(pm, "MISCH3_LR", -1e9)                   # Power-Mischung trotz weniger Rennen, wie im Live-Modell
        yield


def anlegen(ordner: Path) -> Path:
    """BASE mit unbrauchbaren Dateien des Live-Betriebs: Wer sie liest, scheitert."""
    base = vf.base_anlegen(ordner)
    for f in [*(base / "modelle").iterdir(), *(base / "standardzeiten").iterdir(),
              base / "modelle" / pm.MERKMAL_DATEI, base / "modelle" / "einlauf_lambda.json"]:
        f.write_bytes(b"nicht lesen")
    return base


def abdruck(base: Path) -> dict:
    eigene = modelltests.ordner(base)
    return {str(f.relative_to(base)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in base.rglob("*") if f.is_file() and eigene not in f.parents}


def messen(base, bis=BIS, log=STILL, **k):
    return pm.vorgriff_messen(base, bis=bis, einstellungen=KLEIN, log=log, **k)


@pytest.fixture(scope="module")
def lauf(tmp_path_factory):
    """Ein durchgehender Lauf über jeden dritten Testtag."""
    base = anlegen(tmp_path_factory.mktemp("lauf"))
    vorher, zeilen = abdruck(base), []
    return {"base": base, "vorher": vorher, "erg": messen(base, log=lambda *a: zeilen.append(" ".join(map(str, a)))),
            "log": zeilen}


@pytest.fixture(scope="module")
def daten(lauf):
    roh = vorgriff.rohdaten(lauf["base"], pd.Timestamp(BIS))
    return roh, vorgriff.historie(roh)


@pytest.fixture
def kopie(lauf, tmp_path):
    """BASE mit fertigen Merkmalen und fertigem Modell, aber ohne gerechnete Testtage."""
    shutil.copytree(lauf["base"], tmp_path / "b")
    for f in modelltests.ordner(tmp_path / "b").rglob("tage/*.parquet"):
        f.unlink()
    return tmp_path / "b"


def je_lauf(h):
    return h[~h["extern"]].set_index(["race_id", "horse_id"])[["tr", "tr_gedeckelt", "arr"]].sort_index()


# ---- Saubere Ratings ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("tag", ["2025-09-07", "2025-09-25"])
def test_sauber_ist_der_stand_vom_vortag(lauf, daten, tag):
    """Dieselben Werte, als gäbe es in Drive nur die Rennen bis zum Vortag."""
    roh, hist = daten
    tag = pd.Timestamp(tag)
    sauber = hist.loc[hist["date"] < tag, ["race_id", "horse_id", "extern"]].join(vorgriff.saubere_ratings(roh, hist, tag))
    vortag = vorgriff.historie(vorgriff.rohdaten(lauf["base"], tag - pd.Timedelta(days=1)))
    pd.testing.assert_frame_equal(je_lauf(sauber), je_lauf(vortag), rtol=1e-9, atol=1e-9)
    heutig = je_lauf(hist[hist["date"] < tag])
    assert vorgriff._anders(je_lauf(vortag), heutig)[["tr", "arr"]].any().all()        # die Daten enthalten einen Vorgriff


def test_spaetere_rennen_aendern_saubere_werte_nicht(daten):
    roh, hist = daten
    tag = pd.Timestamp("2025-09-07")
    anders = {n: d.copy() for n, d in roh.items()}
    rng = np.random.default_rng(0)
    for name, spalten in {"pmu_runners": ["finish_pos", "rating", "weight_kg"], "siegerzeiten": ["zeit_s"],
                          "tracking_sections": ["split_s"], "tracking_leader": ["leader_cum_s"],
                          "tracking_runners": ["official_time_s", "behind_winner_s"]}.items():
        spaet = (vorgriff._tag(anders[name]["race_id"]) >= tag).to_numpy()
        for c in spalten:
            v = anders[name][c].astype(float).to_numpy().copy()
            v[spaet] = rng.permutation(v[spaet])
            anders[name][c] = v
    hist2 = vorgriff.historie(anders)
    frueh = hist["date"] < tag
    assert vorgriff._anders(je_lauf(hist[frueh]), je_lauf(hist2[hist2["date"] < tag]))[["tr", "arr"]].any().all()

    def sauber(r, h):
        return je_lauf(h.loc[h["date"] < tag, ["race_id", "horse_id", "extern"]].join(vorgriff.saubere_ratings(r, h, tag)))
    pd.testing.assert_frame_equal(sauber(roh, hist), sauber(anders, hist2))


# ---- Messung --------------------------------------------------------------------------------------------------------
def ratings_mit_vorgriff(mp, wo):
    """TR und ARR nur aus dem Lauf selbst; das Rating `wo` kennt zusätzlich das Ergebnis des nächsten Laufs."""
    def naechster(h, pferd, datum):
        d = pd.DataFrame({"p": h[pferd].astype(str), "d": pd.to_datetime(datum),
                          "e": pd.to_numeric(h["finish_pos"], errors="coerce").fillna(12)}).sort_values("d", kind="stable")
        return d.groupby("p")["e"].shift(-1).reindex(h.index)

    def tr(h, *a, **k):
        h = h.assign(**{c: np.nan for c in timeform_ratings.SPALTEN})
        h["tr"] = 100.0 - h["finish_pos"].fillna(12)
        if wo == "tr":
            h["tr"] -= 8 * naechster(h, "horse_id", h["date"]).fillna(6)
        return h

    def arr(races, runners, **k):
        d = runners.assign(horse_id=rc.norm_name(runners["horse"]).fillna("?") + "|" + rc.norm_name(runners["sire"]).fillna("?"))
        d["arr"] = 40.0 - d["finish_pos"].fillna(12) / 2
        if wo == "arr":
            d["arr"] -= 4 * naechster(d, "horse_id", vorgriff._tag(d["race_id"])).fillna(6)
        return d.assign(rtr=30.0, rating_filled=np.nan)[["race_id", "horse_id", "rtr", "arr", "rating_filled"]]
    mp.setattr(timeform_ratings, "berechnen", tr)
    mp.setattr(rc, "ratings_je_lauf", arr)


@pytest.mark.parametrize("wo", ["tr", "arr", None])
def test_eingebauter_vorgriff_wird_erkannt_und_zugeordnet(tmp_path, monkeypatch, wo):
    ratings_mit_vorgriff(monkeypatch, wo)
    erg = messen(anlegen(tmp_path))
    t = erg["tabelle"].set_index("fassung")
    if wo is None:
        assert (t["differenz"] == 0).all() and (t["z"] == 0).all() and (t[["streuung_tr", "streuung_arr"]] == 0).all().all()
        assert erg["urteil"] == "nicht merklich"
        return
    schuld, sauber = f"nur {wo.upper()} sauber", f"nur {'ARR' if wo == 'tr' else 'TR'} sauber"
    assert t.at[schuld, "differenz"] > .05 and t.at[schuld, "z"] > 2 and t.at[schuld, f"streuung_{wo}"] > 1
    assert (t.loc[sauber, ["differenz", "streuung_tr", "streuung_arr"]] == 0).all()
    assert t.at["beide sauber", "differenz"] == t.at[schuld, "differenz"]
    assert erg["urteil"] == "merklich"


def test_nur_tr_und_arr_werden_ersetzt(lauf, daten):
    roh, hist = daten
    X = pd.read_parquet(next(modelltests.ordner(lauf["base"]).glob(f"merkmale_{BIS}/{pm.MERKMAL_DATEI}")))
    tag = pd.Timestamp("2025-09-25")
    f = vorgriff.fassungen(roh, hist, X[(hist.loc[X.index, "date"] == tag).to_numpy()], tag)
    geaendert = {n: set(m.columns[m.any()]) for n, x in f.items() for m in [vorgriff._anders(f["heutig"], x)]}
    assert geaendert["heutig"] == set()
    assert geaendert["nur TR sauber"] == {"tr", "f1_tr", "f2_tr", "f3_tr"}
    arr = geaendert["nur ARR sauber"]
    assert {"arr", "f1_arr", "formz30_arr", "arr_best365"} <= arr and all("arr" in c or c == "hcp_spielraum" for c in arr)
    assert geaendert["beide sauber"] == arr | geaendert["nur TR sauber"]


def test_bewertet_wie_das_training(lauf, daten):
    """„heutig“ ist das Bezugsmodell: derselbe Log-Loss je Testrennen wie im Bericht von trainieren."""
    X = pd.read_parquet(next(modelltests.ordner(lauf["base"]).glob(f"merkmale_{BIS}/{pm.MERKMAL_DATEI}")))
    b = pm.trainieren(hist=daten[1], X=X, art="regression", catboost=False, speichern=False, log=STILL,
                      **{**vorgriff.BEZUG, **KLEIN})
    s = lauf["erg"]["starter"]
    ist = pm._ll_je_rennen(s["p heutig"], s["race_id"], s["won"])
    assert ist and ist == pytest.approx({r: b["je_rennen"]["power"][r] for r in ist}, abs=2e-6)


def test_bezugsmodell_einstellung():
    assert vorgriff.BEZUG == {"seeds": 5, "sieg_varianten": [("top3", 31)], "runden": pm.LGB_RUNDEN}


def test_rennen_nach_dem_enddatum_fliessen_nicht_ein(tmp_path):
    bis = "2025-09-19"
    ganz, kurz = anlegen(tmp_path / "ganz"), anlegen(tmp_path / "kurz")
    for f in kurz.glob("parquet/*/*.parquet"):
        d = pd.read_parquet(f)
        r = d["quelle_race_id" if "quelle_race_id" in d else "race_id"]
        d[r.str[:8] <= bis.replace("-", "")].to_parquet(f)
    a, b = messen(ganz, bis), messen(kurz, bis)
    pd.testing.assert_frame_equal(a["starter"].drop(columns=["sekunden", "modell"]),
                                  b["starter"].drop(columns=["sekunden", "modell"]))
    assert a["starter"]["datum"].max() <= pd.Timestamp(bis)


def test_enddatum_ist_pflicht(tmp_path):
    with pytest.raises(TypeError, match="bis"):
        pm.vorgriff_messen(tmp_path)


# ---- Zwischenstand --------------------------------------------------------------------------------------------------
def gleich(a, b):
    pd.testing.assert_frame_equal(a["starter"].drop(columns="sekunden"), b["starter"].drop(columns="sekunden"))
    pd.testing.assert_frame_equal(a["tabelle"], b["tabelle"])


def test_abgebrochen_und_fortgesetzt_wie_durchgehend(kopie, lauf, monkeypatch):
    echt, gerechnet = vorgriff._tag_rechnen, []

    def rechnen(roh, hist, X, tag, modell):
        gerechnet.append(tag)
        return echt(roh, hist, X, tag, modell)
    monkeypatch.setattr(vorgriff, "_tag_rechnen", rechnen)
    schreiben = pm._parquet_schreiben

    def abbruch(df, pfad):                                  # bricht mitten im Schreiben des dritten Tages ab
        if len(gerechnet) == 3:
            pfad.with_name(pfad.name + ".neu").write_bytes(b"halb")
            raise KeyboardInterrupt
        schreiben(df, pfad)
    with monkeypatch.context() as mp, pytest.raises(KeyboardInterrupt):
        mp.setattr(pm, "_parquet_schreiben", abbruch)
        messen(kopie)
    monkeypatch.setattr(pm, "trainieren", lambda *a, **k: pytest.fail("Modell darf nicht neu gelernt werden"))
    erg = messen(kopie)
    tage = sorted(lauf["erg"]["starter"]["datum"].unique())
    assert gerechnet == [*tage[:3], *tage[2:]]               # nur der unfertige dritte Tag ein zweites Mal
    gleich(erg, lauf["erg"])

    gerechnet.clear()                                       # alle Tage: die fertigen werden übernommen
    alle = messen(kopie, alle_tage=True)["starter"]
    assert gerechnet and not set(gerechnet) & set(tage)
    assert set(alle["datum"]) == set(gerechnet) | set(tage)
    schon = alle[alle["datum"].isin(tage)].reset_index(drop=True)
    pd.testing.assert_frame_equal(schon, erg["starter"])


def test_unvollstaendiges_modell_wird_neu_gelernt(kopie, lauf):
    next(modelltests.ordner(kopie).rglob("bezug_sieg_lauf1.txt")).write_text("halb")
    gleich(messen(kopie), lauf["erg"])


def test_unlesbarer_testtag_wird_neu_gerechnet(kopie, lauf):
    messen(kopie)
    sorted(modelltests.ordner(kopie).rglob("tage/*.parquet"))[1].write_bytes(b"halb")
    gleich(messen(kopie), lauf["erg"])


@pytest.mark.parametrize("was", ["Einstellungen", "Code-Stand", "Rohdaten"])
def test_unpassender_zwischenstand(kopie, monkeypatch, was):
    alt = {f: f.read_bytes() for f in modelltests.ordner(kopie).glob("zwischenstand/**/*") if f.is_file()}
    einst = dict(KLEIN)
    if was == "Einstellungen":
        einst["runden"] = 39
    elif was == "Code-Stand":
        monkeypatch.setattr(vorgriff, "_code_kennung", lambda: "anders")
    else:
        f = kopie / "parquet" / "pmu_runners" / "alle.parquet"
        d = pd.read_parquet(f)
        d.loc[0, "weight_kg"] += 1
        d.to_parquet(f)
    monkeypatch.setattr(vorgriff, "_merkmale", lambda *a: (_ for _ in ()).throw(InterruptedError))   # bis hier genügt
    zeilen = []
    with pytest.raises(InterruptedError):
        pm.vorgriff_messen(kopie, bis=BIS, einstellungen=einst, log=zeilen.append)
    meldung = [z for z in zeilen if "neu begonnen" in z]
    assert len(meldung) == 1 and f"(anders: {was})" in meldung[0]
    assert all(f.read_bytes() == b for f, b in alt.items())
    assert len(list(modelltests.ordner(kopie).glob("zwischenstand/*"))) == 2


def test_datenkennung_haengt_nicht_am_spaltentyp(daten):
    roh, _ = daten
    anders = {n: d.sample(frac=1, random_state=1) for n, d in roh.items()}
    anders["pmu_races"] = anders["pmu_races"].assign(distance_m=lambda d: d["distance_m"].astype(float), neu=None)
    assert vorgriff._daten_kennung(anders) == vorgriff._daten_kennung(roh)


def test_datenkennung_sieht_vertauschte_werte(daten):
    roh, _ = daten
    r = roh["pmu_runners"].reset_index(drop=True)
    getauscht = r.assign(weight_kg=r["weight_kg"].to_numpy()[::-1])
    assert not getauscht["weight_kg"].equals(r["weight_kg"])
    assert vorgriff._daten_kennung({**roh, "pmu_runners": getauscht}) != vorgriff._daten_kennung(roh)


def test_merkmale_nur_zum_selben_code_stand(tmp_path, monkeypatch):
    neu = []
    monkeypatch.setattr(pm, "_merkmale_holen", lambda base, hist, out, X, n, log: (neu.append(n), None))
    for stand in ({"code": "a", "daten": "x"}, {"code": "a", "daten": "x"}, {"code": "b", "daten": "x"},
                  {"code": "b", "daten": "y"}, {"code": "b", "daten": "y"}):
        (modelltests.ordner(tmp_path) / f"merkmale_{BIS}").mkdir(parents=True, exist_ok=True)
        vorgriff._merkmale(tmp_path, None, BIS, stand, STILL)
    assert neu == [True, False, True, True, False]


def test_schaetzung_nach_dem_ersten_testtag(lauf):
    z = lauf["log"]
    i = next(k for k, x in enumerate(z) if "Geschätzte Gesamtlaufzeit" in x)
    assert "4 Testtage" in z[i] and "Testtagen fertig" in z[i + 1]


def test_live_betrieb_bleibt_unveraendert(lauf):
    assert abdruck(lauf["base"]) == lauf["vorher"]


# ---- Tabelle, Urteil, Kommentar -------------------------------------------------------------------------------------
@pytest.mark.parametrize("differenz, z, soll", [
    (.002, 2, "merklich"), (.05, 9, "merklich"), (.002, 1.99, "unklar"), (.05, float("nan"), "unklar"),
    (.00199, 9, "nicht merklich"), (0, 0, "nicht merklich"), (-.05, -9, "nicht merklich")])
def test_urteil_an_den_grenzen(differenz, z, soll):
    assert vorgriff.urteil(differenz, z) == soll


def starter_tafel():
    s = pd.DataFrame({"race_id": list("aabbcc"), "won": [1, 0, 1, 0, 1, 1], "tr_heutig": 100.0,
                      "tr_sauber": [101, 103, 105, 105, 0, 500], "arr_heutig": 30.0, "arr_sauber": 30.0})   # c: totes Rennen
    p = {"heutig": [.5, .5, .5, .5, .5, .5], "nur TR sauber": [.4, .6, .5, .5, .5, .5], "nur ARR sauber": [.5] * 6,
         "beide sauber": [.4, .6, .5, .5, .5, .5]}
    return s.assign(**{f"p {n}": v for n, v in p.items()})


def test_tabelle():
    t = vorgriff.tabelle(starter_tafel()).set_index("fassung")
    d = np.array([np.log(.5 / .4), 0])
    assert (t["rennen"] == 2).all()
    b = t.loc["beide sauber"]
    assert b["differenz"] == pytest.approx(d.mean()) and b["se"] == pytest.approx(d.std(ddof=1) / 2 ** .5)
    assert b["z"] == pytest.approx(1) and b["streuung_tr"] == pytest.approx((1 / 2) ** .5) and b["streuung_arr"] == 0
    assert t.at["nur ARR sauber", "differenz"] == 0 and t.at["nur ARR sauber", "streuung_tr"] == 0


def test_kommentar_nennt_den_naechsten_schritt():
    def text(u, alle=False):
        return vorgriff.kommentar(vorgriff.tabelle(starter_tafel()), u, bis=BIS, tage=4, tage_alle=12, alle_tage=alle,
                                  abschnitte={"lernen": "L", "validieren": "V", "testen": "T"}, einstellungen={"seeds": 5}, mix={"power": .5, "sieg": .25},
                                  laufzeit=100, issue=369)
    befehl = f'pm.vorgriff_messen(BASE, bis="{BIS}", alle_tage=True, issue=369'
    assert befehl in text("unklar") and befehl not in text("unklar", True) and "Nutzer entscheidet" in text("unklar", True)
    assert befehl not in text("merklich") + text("nicht merklich")


def test_ergebnis_steht_im_kommentar(lauf):
    text, erg = lauf["erg"]["kommentar"], lauf["erg"]
    assert text.startswith(f"## Vorgriff in TR und ARR: {erg['urteil']}")
    assert "Probelauf" in text                       # KLEIN weicht vom Bezugsmodell ab
    for teil in (BIS, "4 von 12", "Lernen: ", "Validieren: ", "Testen: ", "seeds = 2", "Code-Stand: ", "Datum: ",
                 "Laufzeit: ", "Power-Mischung (Exponenten ", *vorgriff.FASSUNGEN):
        assert teil in text
    assert str(lauf["base"]) not in text
    assert [f.read_text(encoding="utf-8") for f in modelltests.ordner(lauf["base"]).glob("vorgriff_*.md")] == [text]
    assert not erg["gepostet"] and any(text in z for z in lauf["log"])                       # ohne Token gedruckt

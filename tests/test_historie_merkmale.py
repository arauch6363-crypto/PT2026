"""Merkmalsgruppen aus der Historie (#381): nach dem Zwischenspeicher, Karte = Training – mit einer erfundenen Gruppe."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import historie_merkmale as hm  # noqa: E402
import power_modell as pm  # noqa: E402
import selftest  # noqa: E402

STILL = lambda *a, **k: None  # noqa: E731
KURZ = dict(runden=30, aufwaermen=10, art="regression", catboost=False, seeds=2, sieg_varianten=[("top3", 7)],
            params={"min_data_in_leaf": 20}, log=STILL)


def form_rechnen(h, ziel_maske, heute, e):
    """Laufende Form je Pferd: Tag für Tag, erst Merkmal ablesen, dann mit den Ergebnissen des Tages weiterrechnen."""
    d = pd.DataFrame({"tag": pd.to_datetime(h["date"]), "pferd": h["horse_id"].astype(str),
                      "y": pm.ziel(h).where(~heute), "ziel": ziel_maske})
    stand, aus = {}, {}
    for _, z in d.groupby("tag"):
        for i, p, ziel in zip(z.index, z["pferd"], z["ziel"]):
            if ziel:
                aus[i] = stand.get(p, (e["start"], 0))
        for p, y in zip(z["pferd"], z["y"]):
            if np.isfinite(y):
                f, n = stand.get(p, (e["start"], 0))
                stand[p] = f + e["schritt"] * (y - f), n + 1
    return pd.DataFrame.from_dict(aus, orient="index", columns=["tt_form", "tt_n"]).astype(float)


def form_schaetzen(h, ziel_maske):
    return {"start": pm.ziel(h)[ziel_maske].mean(), "schritt": 1 / 3}


FORM = hm.Gruppe(form_rechnen, form_schaetzen, relativ=("tt_form",))


@pytest.fixture(autouse=True)
def gruppe(monkeypatch):
    monkeypatch.setattr(hm, "GRUPPEN", {"Form": FORM})


@pytest.fixture(scope="module")
def hist():
    return selftest._power_synth(tage=60)


@pytest.fixture(scope="module")
def X(hist):
    return pm.merkmale(hist, duelle=False, abst=False, log=STILL)


@pytest.fixture
def gespeichert(hist, X, tmp_path, monkeypatch):
    """Modell mit der Gruppe gelernt und gespeichert, dazu die Merkmale, mit denen gelernt wurde."""
    merken = mitschreiben(monkeypatch)
    bericht = pm.trainieren(hist=hist, X=X, out=tmp_path / pm.MODELL_ORDNER, historie=["Form"], **KURZ)
    return {"base": tmp_path, "X": merken[0], "bericht": bericht,
            "meta": json.loads((tmp_path / pm.MODELL_ORDNER / pm.META_DATEI).read_text(encoding="utf-8"))}


def mitschreiben(monkeypatch):
    echt, aus = pm.feld_relativ, []

    def feld_relativ(*a, **k):
        aus.append(echt(*a, **k))
        return aus[-1]
    monkeypatch.setattr(pm, "feld_relativ", feld_relativ)
    return aus


def karte(hist, base):
    """Karte für den letzten Renntag: Historie bis zum Vortag, heutige Zeilen ohne Ergebnis."""
    letzter = hist["date"] == hist["date"].max()
    bekannt = [c for c in hist if c not in ("finish_pos", "rel_place", "won", "placed", "prize_won", "arr", "tr", "rtr")]
    heute = hist.loc[letzter, bekannt]
    return heute, pm.vorhersage(hist[~letzter], heute, pm.laden(base), log=STILL)


def test_karte_rechnet_wie_das_training(hist, gespeichert, monkeypatch):
    merken = mitschreiben(monkeypatch)
    heute, v = karte(hist, gespeichert["base"])
    spalten = ["tt_form", "tt_n", "tt_form_rk", "tt_form_dz"]
    a, b = gespeichert["X"].loc[heute.index, spalten], merken[0][spalten]
    np.testing.assert_array_equal(a.to_numpy(), b.to_numpy())
    assert a["tt_n"].max() > 1 and a["tt_form_dz"].abs().max() > 0 and len(v) == len(heute)


def test_modell_benutzt_die_gruppe_nach_dem_laden(hist, gespeichert, monkeypatch):
    meta = gespeichert["meta"]
    assert {"tt_form", "tt_n", "tt_form_rk", "tt_form_dz"} <= set(meta["spalten"])
    assert meta["historie"] == gespeichert["bericht"]["historie"]
    assert pm.laden(gespeichert["base"])["booster"].feature_importance("split")[
        [c.startswith("tt_") for c in meta["spalten"]]].sum() > 0
    # Es gilt die Meta-Datei: Auf der Karte wird nichts geschätzt, und der Code darf inzwischen andere Vorgaben haben
    benutzt = []
    monkeypatch.setitem(hm.GRUPPEN, "Form", hm.Gruppe(lambda h, z, t, e: benutzt.append(e) or form_rechnen(h, z, t, e),
                                                      lambda *a: pytest.fail("auf der Karte nicht schätzen")))
    merken = mitschreiben(monkeypatch)
    karte(hist, gespeichert["base"])
    assert benutzt == [meta["historie"]["Form"]["einstellungen"]] and "tt_form_rk" in merken[0]


def test_einstellungen_nur_vom_lern_abschnitt(hist, X):
    grenze = pm.trainieren(hist=hist, X=X, speichern=False, historie=["Form"], **KURZ)
    ab = pd.Timestamp(grenze["aufteilung"]["validieren"][:10])
    von = pd.Timestamp(grenze["aufteilung"]["lernen"][:10])
    anders = hist.copy()
    spaet = anders["date"] >= ab
    anders.loc[spaet, "rel_place"] = 1 - anders.loc[spaet, "rel_place"] ** 2
    b = pm.trainieren(hist=anders, X=X, speichern=False, historie=["Form"], **KURZ)
    assert b["historie"] == grenze["historie"]
    lern = (hist["date"] >= von) & (hist["date"] < ab)
    assert grenze["historie"]["Form"] == {"relativ": ["tt_form"], "einstellungen": {
        "start": pytest.approx(pm.ziel(hist)[lern].mean()), "schritt": 1 / 3}}


def test_zwischenspeicher_bleibt_gueltig(hist, X, tmp_path, monkeypatch):
    ordner = tmp_path / pm.MODELL_ORDNER
    ordner.mkdir()
    X.to_parquet(ordner / pm.MERKMAL_DATEI)
    hist.loc[X.index, ["race_id", "horse_id"]].astype(str).reset_index(drop=True).to_parquet(ordner / pm.SCHLUESSEL_DATEI)
    (ordner / pm.MERKMAL_DATEI).with_suffix(".json").write_text(json.dumps({"version": pm.MERKMAL_VERSION}))
    vorher = {f.name: f.read_bytes() for f in ordner.iterdir()}
    monkeypatch.setattr(pm, "merkmale", lambda *a, **k: pytest.fail("Merkmale dürfen nicht neu gebaut werden"))
    m = {}
    pm.trainieren(tmp_path, hist=hist, historie=["Form"], behalten=m, **KURZ)
    assert "tt_form" in m["spalten"] and {n: (ordner / n).read_bytes() for n in vorher} == vorher


def test_ohne_gruppe_rechnet_niemand(hist, X, tmp_path, monkeypatch):
    niemand = hm.Gruppe(lambda *a: pytest.fail("nicht rechnen"), lambda *a: pytest.fail("nicht schätzen"))
    monkeypatch.setitem(hm.GRUPPEN, "Form", niemand)
    pm.trainieren(hist=hist, X=X, out=tmp_path / pm.MODELL_ORDNER, **KURZ)
    datei = tmp_path / pm.MODELL_ORDNER / pm.META_DATEI
    meta = json.loads(datei.read_text(encoding="utf-8"))
    assert meta.pop("historie") == {} and not any(c.startswith("tt_") for c in meta["spalten"])
    neu = karte(hist, tmp_path)[1]
    datei.write_text(json.dumps(meta), encoding="utf-8")      # Meta-Datei von vor dieser Änderung
    assert karte(hist, tmp_path)[1] == neu


def test_uebernommene_gruppe_ist_vorgabe(hist, X, monkeypatch):
    monkeypatch.setattr(hm, "VORGABE", ("Form",))
    m = {}
    pm.trainieren(hist=hist, X=X, speichern=False, behalten=m, **KURZ)
    assert "tt_form" in m["spalten"]


def test_unbekannte_gruppe(hist, X, gespeichert, monkeypatch):
    with pytest.raises(ValueError, match="Gibtesnicht.*Form"):
        pm.trainieren(hist=hist, X=X, speichern=False, historie=["Gibtesnicht"], **KURZ)
    monkeypatch.setattr(hm, "GRUPPEN", {})
    with pytest.raises(ValueError, match="Form"):            # nicht still ohne die Merkmale vorhersagen
        karte(hist, gespeichert["base"])


@pytest.mark.parametrize("rechnen, relativ, meldung", [
    (lambda h, z, t, e: pd.DataFrame({"age": 1.0}, index=h.index), (), "schon vorhanden: age"),
    (lambda h, z, t, e: pd.DataFrame({"tt": 1.0}, index=h.index), ("tt_x",), "nicht gerechnet: tt_x"),
    (lambda h, z, t, e: pd.DataFrame({"tt": 1.0}, index=h.index[:3]), (), "Zeilen fehlen")])
def test_fehlerhafte_gruppe_faellt_auf(hist, X, monkeypatch, rechnen, relativ, meldung):
    monkeypatch.setitem(hm.GRUPPEN, "Form", hm.Gruppe(rechnen, relativ=relativ))
    with pytest.raises(ValueError, match=meldung):
        hm.ergaenzen(X, hist, hm.festlegen(["Form"], hist, X.index))

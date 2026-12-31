"""pmu.add_lengths: Längen zum Sieger, vor allem bei totem Rennen („Ex-Aequo“), auch für gespeicherte Tage."""
import numpy as np
import pandas as pd
import pytest

import pmu
import racecard as rc


def _rennen(zeilen, rid="20261202R1C1", **extra):
    return pd.DataFrame([{"race_id": rid, "saddle_no": i + 1, "horse": f"H{i + 1}", "sire": "S", "finish_pos": p,
                          "dist_prev_label": lab, **extra} for i, (p, lab) in enumerate(zeilen)])


# Deauville, 02.12.2026, 1. Rennen: totes Rennen um Platz 4
FALL = [(1, None), (2, "3/4 L"), (3, "CTE ENC."), (4, "CTE ENC."), (4, "Ex-Aequo"), (6, "TETE"), (7, "ENCOLURE")]


@pytest.mark.parametrize("text", ["Ex-Aequo", "EX AEQUO", "ex aequo", "EX_AEQUO", "Ex-Æquo".replace("Æ", "Ae")])
def test_ex_aequo_ist_null(text):
    assert pmu.margin_to_lengths(text) == 0.0


def test_totes_rennen_luecke_geschlossen():
    d = pmu.add_lengths(_rennen(FALL))
    assert d["lengths_behind"].tolist() == [0.0, 0.75, 1.0, 1.25, 1.25, 1.45, 1.75]


def test_reihenfolge_egal():
    """„Ex-Aequo“ kann beim ersten oder beim zweiten der beiden Pferde stehen: beide sind gleich weit zurück."""
    z = FALL[:3] + [FALL[4], FALL[3]] + FALL[5:]
    assert pmu.add_lengths(_rennen(z))["lengths_behind"].tolist() == [0.0, 0.75, 1.0, 1.25, 1.25, 1.45, 1.75]
    d = pmu.add_lengths(_rennen(FALL).iloc[::-1])
    assert d.sort_values("saddle_no")["lengths_behind"].tolist() == [0.0, 0.75, 1.0, 1.25, 1.25, 1.45, 1.75]


def test_zwei_sieger_und_drei_gleichauf():
    d = pmu.add_lengths(_rennen([(1, None), (1, "Ex-Aequo"), (3, "2 L"), (4, "Ex-Aequo"), (4, "1 L"), (4, "Ex-Aequo"), (7, "NEZ")]))
    assert d["lengths_behind"].tolist() == [0.0, 0.0, 2.0, 3.0, 3.0, 3.0, 3.05]


def test_echte_luecke_bleibt_und_nur_im_eigenen_rennen():
    a = _rennen([(1, None), (2, "1 L"), (3, None), (4, "1 L"), (None, None)])
    b = _rennen([(1, None), (2, "2 L")], rid="20261202R1C2")
    d = pmu.add_lengths(pd.concat([a, b]))                                    # doppelter Index wie nach concat der Tage
    assert d["lengths_behind"].iloc[:2].tolist() == [0.0, 1.0] and d["lengths_behind"].iloc[2:5].isna().all()
    assert d["lengths_behind"].iloc[5:].tolist() == [0.0, 2.0]
    ohne = pmu.add_lengths(_rennen([(2, "1 L"), (3, "1 L")]))                 # Sieger fehlt: Abstand unbekannt
    assert ohne["lengths_behind"].isna().all()


def test_gleicher_platz_ohne_jede_angabe_ist_unbekannt():
    d = pmu.add_lengths(_rennen([(1, None), (2, None), (2, "Ex-Aequo"), (4, "1 L")]))
    assert d["lengths_behind"].iloc[1:].isna().all()


def test_gespeicherte_tage_werden_neu_gerechnet():
    """Alte Tagesdateien haben ab dem toten Rennen leere Längen; Werte ohne Angabe bleiben stehen."""
    alt = _rennen(FALL).assign(lengths_prev=[None, .75, .25, .25, None, .2, .3], lengths_behind=[0, .75, 1, 1.25, None, None, None])
    assert pmu.add_lengths(alt)["lengths_behind"].tolist() == [0.0, 0.75, 1.0, 1.25, 1.25, 1.45, 1.75]
    nur_werte = _rennen([(1, None), (2, None)]).assign(lengths_prev=[None, 3.0], lengths_behind=[None, 3.0])
    assert pmu.add_lengths(nur_werte)["lengths_behind"].tolist() == [0.0, 3.0]


def _karte(zeilen):
    races = pd.DataFrame([{"race_id": "20261202R1C1", "hippodrome": "DEAUVILLE", "distance_m": 1900, "prize_eur": 50900,
                           "going": "PSF STANDARD", "categorie": "HANDICAP", "discipline": "PLAT", "race_no": 1}])
    ru = _rennen(zeilen, weight_kg=57.0, rating=37.0, age=4, odds_final=5.0, jockey="J", trainer="T", owner="O", breeder="B",
                 dam="D", dam_sire="DS", status="PARTANT").assign(lengths_prev=np.nan, lengths_behind=np.nan)
    return rc.vorbereiten(races, ru).sort_values("saddle_no")


def test_karte_rechnet_alte_laeufe_neu():
    h = _karte(FALL)
    assert h["margin"].tolist() == [0.75, 0.75, 1.0, 1.25, 1.25, 1.45, 1.75]           # Sieger: Vorsprung auf den Zweiten


def test_vorsprung_des_siegers_bei_zwei_zweiten():
    h = _karte([(1, None), (2, "Ex-Aequo"), (2, "3/4 L"), (4, "1 L")])
    assert h["margin"].tolist() == [0.75, 0.75, 0.75, 1.75]


def test_arr_bei_gleichem_platz_gleich():
    """Gleicher Platz, Gewicht und Rating: gleiches ARR, egal bei welchem Pferd „Ex-Aequo“ steht."""
    h = _karte(FALL).set_index("saddle_no")
    assert h.at[4, "arr"] == h.at[5, "arr"]
    z = _karte(FALL[:3] + [FALL[4], FALL[3]] + FALL[5:]).set_index("saddle_no")
    assert z["arr"].tolist() == h["arr"].tolist()


def test_fruehere_laeufe_totes_rennen():
    """performances-detaillees: „Ex-Aequo“ beim zuerst genannten Pferd verschluckt den Abstand nicht."""
    def pf(name, platz, lab, ich=False):
        return {"nomCheval": name, "itsHim": ich, "place": {"place": platz, "statusArrivee": "PLACE"},
                "distanceAvecPrecedent": {"rawValue": lab}}
    lauf = {"date": 1760000000000, "timezoneOffset": 7200000, "participants": [
        pf("A", 1, None), pf("B", 2, "Ex-Aequo"), pf("C", 2, "2 L"), pf("D", 4, "1 L", ich=True)]}
    z = pmu.perf_zeilen("20261230R1C1", {"participants": [{"numPmu": 1, "nomCheval": "D", "coursesCourues": [lauf]}]})
    assert z[0]["lengths_behind"] == 3.0

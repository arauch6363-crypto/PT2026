"""neuerungen_testen: eine Neuerung gegen das Bezugsmodell (#368) – erfundene Rennen, nachgebautes GitHub, ohne Netz."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import historie_merkmale  # noqa: E402
import modelltests  # noqa: E402
import neuerungen  # noqa: E402
import power_modell as pm  # noqa: E402
import vorgriff  # noqa: E402
from test_historie_merkmale import FORM  # noqa: E402
from test_modelltests import TOKEN, github  # noqa: E402,F401
from test_vorgriff import BIS, KLEIN, STILL, abdruck, anlegen, schnell  # noqa: E402,F401

KURZ = {k: v for k, v in KLEIN.items() if k != "seeds"}
GRUPPE = neuerungen.Neuerung(merkmale=("markt_rating",))


# ---- Ohne Training: nachgebaute Modelle -------------------------------------------------------------------------------
def tafel(p_sieger):
    """Rennen mit zwei Startern; der erste gewinnt und hat die Siegchance p_sieger."""
    n = len(p_sieger)
    p = np.asarray(p_sieger, dtype=float)
    rng = np.random.default_rng(1)
    return pd.DataFrame({"race_id": np.repeat([f"r{i}" for i in range(n)], 2), "won": [1, 0] * n,
                         "odds": rng.uniform(1.5, 4, 2 * n), "p": np.column_stack([p, 1 - p]).ravel()})


@pytest.fixture
def nachbau(monkeypatch, tmp_path):
    """Daten und Training nachgebaut: Aufrufe von trainieren merken, Siegchancen vorgeben."""
    n = {"aufrufe": [], "bezug": np.full(200, .5), "neu": np.random.default_rng(0).uniform(.4, .7, 200), "ohne_test": False,
         "valid": .6}
    monkeypatch.setattr(neuerungen, "NEUERUNGEN", {"keine": neuerungen.Neuerung(), "Gruppe": GRUPPE})     # ohne echte Tickets
    monkeypatch.setitem(neuerungen.NEUERUNGEN, "Einstellung", neuerungen.Neuerung(training={"abbruch": "sieg"}))
    monkeypatch.setattr(vorgriff, "rohdaten", lambda base, ende: {})
    monkeypatch.setattr(vorgriff, "historie", lambda roh: pd.DataFrame({"a": [1]}))
    monkeypatch.setattr(vorgriff, "daten_kennung", lambda roh: "d")
    monkeypatch.setattr(vorgriff, "merkmale_laden", lambda *a: None)

    def trainieren(*, behalten, log, hist, X, **k):
        n["aufrufe"].append(k)
        neu = len(n["aufrufe"]) == 2
        einzeln = {"p_power": .5, "p_sieg": .6 if neu else .5}     # Teilmodelle: nur das Sieg-Modell wird besser
        t = {"valid": tafel(np.full(50, n["valid"] if neu else .55)), "test": tafel(n["neu" if neu else "bezug"])}
        t = {k_: d.assign(**{c: np.where(d["won"] == 1, p, 1 - p) for c, p in einzeln.items()}) for k_, d in t.items()}
        if "laeufe" in n:
            t = {k_: d.assign(laeufe=np.tile(n["laeufe"], len(d) // 2)) for k_, d in t.items()}
        if n["ohne_test"]:
            del t["test"]                                   # wer Testwerte anfasst, scheitert
        behalten.update({"siegchance": t, "mix": {"power": .3, "sieg": .7}, "spalten": ["a"] + ["markt_rating"] * neu})
        return {"historie": {}, "aufteilung": {"lernen": "L", "validieren": "V", "testen": "T"}, "markt_test": {"logloss_power": 1.2345}}
    monkeypatch.setattr(pm, "trainieren", trainieren)

    def testen(neuerung="Gruppe", **k):
        n["aufrufe"].clear()
        n["log"] = []
        return pm.neuerungen_testen(tmp_path, neuerung=neuerung, bis=BIS, log=lambda *a: n["log"].append(" ".join(map(str, a))),
                                    **{"issue": 368, "token": TOKEN, **k})
    n["testen"] = testen
    n["dateien"] = lambda: {f.name: f.read_text(encoding="utf-8") for f in modelltests.ordner(tmp_path).glob("*.md")}
    return n


def test_bezugsmodell_wie_die_karte(nachbau, github):
    """Alle Gruppen der Version 24, Regression und „top3“ mit 31 Blättern, 5 Seeds, ohne CatBoost."""
    del neuerungen.NEUERUNGEN["Gruppe"]                       # nur für den Nachbau angemeldet
    nachbau["testen"]("keine")
    a, b = nachbau["aufrufe"]
    assert a == b and not any(p.startswith(("karr_", "formz", "markt_rating")) for p in a["ohne"])
    assert {k: a[k] for k in ("seeds", "sieg_varianten", "runden", "art", "catboost", "speichern")} == {
        "seeds": 5, "sieg_varianten": [("top3", 31)], "runden": 3000, "art": "regression", "catboost": False, "speichern": False}


def test_laeufe_unterscheiden_sich_nur_durch_die_neuerung(nachbau, github):
    nachbau["testen"]("Gruppe")
    a, b = nachbau["aufrufe"]
    assert (a.pop("ohne"), b.pop("ohne")) == (["markt_rating"], []) and a == b
    nachbau["testen"]("Einstellung")
    a, b = nachbau["aufrufe"]
    assert b.pop("abbruch") == "sieg" and a == b
    assert a["ohne"] == ["markt_rating"]                     # noch nicht übernommen: fehlt in beiden Läufen


def test_unbekannte_neuerung_nennt_die_bekannten(tmp_path):
    with pytest.raises(ValueError, match="„Gibtesnicht“.*keine"):
        pm.neuerungen_testen(tmp_path, neuerung="Gibtesnicht", bis=BIS)


def test_enddatum_und_neuerung_sind_pflicht(tmp_path):
    with pytest.raises(TypeError, match="bis"):
        pm.neuerungen_testen(tmp_path, neuerung="keine")
    with pytest.raises(TypeError, match="neuerung"):
        pm.neuerungen_testen(tmp_path, bis=BIS)


@pytest.mark.parametrize("z, soll", [(-9, "übernehmen"), (-2.7, "übernehmen"), (-2.6999, "unklar"), (-1.6, "unklar"),
                                     (-1.5999, "verwerfen"), (0, "verwerfen"), (5, "verwerfen"), (float("nan"), "verwerfen")])
def test_urteil_an_den_grenzen(z, soll):
    assert neuerungen.urteil(z) == soll


def test_vergleich_gepaart_je_rennen():
    neu, bezug = tafel([.5, .8, .4]), tafel([.5, .4, .5])
    v = neuerungen.vergleichen(neu, bezug)
    d = -np.log([.5, .8, .4]) + np.log([.5, .4, .5])
    assert v["rennen"] == 3 and v["differenz"] == pytest.approx(d.mean(), abs=1e-6)
    assert v["se"] == pytest.approx(d.std(ddof=1) / 3 ** .5, abs=1e-6) and v["z"] == pytest.approx(v["differenz"] / v["se"])
    with pytest.raises(RuntimeError, match="verschiedene Rennen"):
        neuerungen.vergleichen(neu, bezug.iloc[2:])


def test_zusatznutzen_ist_der_exponent_neben_dem_markt():
    """Sieger nach Markt × Power gezogen: Der Exponent der Siegchance ist etwa 1; ohne eigenes Wissen etwa 0."""
    rng = np.random.default_rng(3)
    n, k = 3000, 6
    markt, power = rng.dirichlet(np.full(k, 3), n), rng.dirichlet(np.full(k, 3), n)
    wahr = markt * power / (markt * power).sum(1, keepdims=True)
    won = np.zeros((n, k))
    won[np.arange(n), (wahr.cumsum(1) > rng.random((n, 1))).argmax(1)] = 1
    d = pd.DataFrame({"race_id": np.repeat(np.arange(n), k).astype(str), "won": won.ravel(), "odds": .9 / markt.ravel()})
    v = neuerungen.vergleichen(d.assign(p=power.ravel()), d.assign(p=rng.dirichlet(np.full(k, 3), n).ravel()))
    assert v["zusatz_neu"]["exponent"] == pytest.approx(1, abs=.12) and v["zusatz_neu"]["z"] > 10
    assert abs(v["zusatz_bezug"]["exponent"]) < .12


def test_enddatum_nur_eindeutig(nachbau, github):
    with pytest.raises(ValueError, match="03.05.2026"):
        pm.neuerungen_testen(Path("."), neuerung="keine", bis="03.05.2026")


def test_name_mit_schraegstrich(nachbau, github, monkeypatch):
    monkeypatch.setitem(neuerungen.NEUERUNGEN, "Verfall 30/365", neuerungen.Neuerung(training={"abbruch": "sieg"}))
    assert nachbau["testen"]("Verfall 30/365")["gepostet"]
    assert {n.split("30-365_")[0] for n in nachbau["dateien"]()} == {"neuerung_Verfall ", "validierung_neuerung_Verfall "}


def test_kommentar_und_datei(nachbau, github):
    erg = nachbau["testen"]()
    _, (url, inhalt, _) = github["anfragen"]
    text = erg["kommentar"]
    assert url.endswith("/issues/368/comments") and inhalt == {"body": text} and erg["gepostet"]
    name, abgelegt = min(nachbau["dateien"]().items())       # die andere beginnt mit „validierung_“
    assert abgelegt == text and name.startswith(f"neuerung_Gruppe_{BIS}_")
    v = erg["vergleich"]
    assert erg["abschnitt"] == "test" and erg["urteil"] == neuerungen.urteil(v["z"]) and not erg["probelauf"]
    komma = lambda x, n: f"{x:.{n}f}".replace(".", ",")
    for teil in (f"„Gruppe“: {erg['urteil']}", "markt_rating", komma(v["logloss_neu"], 4), komma(v["logloss_bezug"], 4),
                 komma(v["differenz"], 5), komma(v["se"], 5), komma(v["z"], 2), "| 200 |", "Lernen: L", "Validieren: V",
                 "Testen: T", f"(`bis`): {BIS}", "seeds = 5", "('top3', 31)", "runden = 3000", "Code-Stand: ", "Datum: ",
                 "Laufzeit: ", "Zusatznutzen", komma(v["zusatz_neu"]["exponent"], 2)):
        assert teil in text, teil
    assert "Probelauf" not in text


def test_wirkung_je_teilmodell(nachbau, github):
    erg = nachbau["testen"]()
    reg, sieg = erg["vergleich"]["teile"]["regression"], erg["vergleich"]["teile"]["sieg"]
    assert (reg["differenz"], reg["z"]) == (0, 0) and sieg["differenz"] == pytest.approx(np.log(.5 / .6), abs=1e-6)
    assert "| Regression | 0,6931 | 0,6931 | 0,00000 |" in erg["kommentar"]
    assert "| Sieg-Modell „top3“ | 0,6931 | 0,5108 | -0,18232 |" in erg["kommentar"]
    d = tafel([.5, .8])                                       # ohne Teilmodelle: keine Tabelle
    assert neuerungen.vergleichen(d, d)["teile"] == {}


def test_wirkung_nach_zahl_der_laeufe(nachbau, github):
    """Je Starter „gewinnt oder nicht“: Hier wird nur die Chance der Pferde mit wenigen Läufen besser."""
    d = pd.DataFrame({"race_id": np.repeat(["a", "b", "c"], 4), "won": [1, 0, 0, 0] * 3, "odds": 4.0, "laeufe": [1, 3, 4, 11] * 3})
    bezug, neu = d.assign(p=.25), d.assign(p=[.4, .1, .25, .25, .35, .15, .25, .25, .25, .25, .25, .25])
    g = neuerungen.vergleichen(neu, bezug)["laeufe"]
    je = np.array([np.log(.25 / .4) + np.log(.75 / .9), np.log(.25 / .35) + np.log(.75 / .85), 0])
    assert {k: v["starter"] for k, v in g.items()} == {"1–3": 6, "4–10": 3, "über 10": 3}
    assert g["1–3"]["differenz"] == pytest.approx(je.sum() / 6) and g["4–10"]["differenz"] == g["über 10"]["differenz"] == 0
    assert g["1–3"]["se"] == pytest.approx(je.std(ddof=1) / 3 ** .5 / 2)        # zwei Starter je Rennen: wie über Rennmittel
    ohne = [d_.assign(won=[0] * 4 + [1, 0, 0, 0] * 2) for d_ in (neu, bezug)]      # Rennen ohne Sieger zählt nicht
    assert neuerungen.vergleichen(*ohne)["laeufe"]["1–3"]["starter"] == 4
    with pytest.raises(RuntimeError, match="verschiedene Starter"):
        neuerungen.vergleichen(neu, bezug.assign(laeufe=2))
    nachbau["laeufe"] = [0, 12]
    text = nachbau["testen"]()["kommentar"]
    assert "| ohne Lauf | 200 | 0,6931 |" in text and "| über 10 | 200 | 0,6931 |" in text and "| 1–3 |" not in text


def test_validierung_wird_vor_dem_testlauf_festgehalten(nachbau, github, monkeypatch):
    """Beim Posten der Validierung ist der Testlauf noch nicht ausgewertet, und nirgends stehen Testwerte."""
    nachbau["bezug"] = np.full(200, .45)                      # im Test ein anderer Log-Loss als auf der Validierung
    schritte, posten, vergleichen = [], modelltests._posten, neuerungen.vergleichen

    def mitschreiben(issue, token, text):
        schritte.append(("posten", text, "\n".join(nachbau["log"]) + "".join(nachbau["dateien"]().values())))
        return posten(issue, token, text)
    monkeypatch.setattr(modelltests, "_posten", mitschreiben)
    monkeypatch.setattr(neuerungen, "vergleichen", lambda a, b: schritte.append(("rechnen", len(a) // 2)) or vergleichen(a, b))
    erg = nachbau["testen"]()
    assert [s[:2] if s[0] == "rechnen" else s[0] for s in schritte] == [("rechnen", 50), "posten", ("rechnen", 200), "posten"]
    _, text, bisher = schritte[1]
    assert "„Gruppe“: Validierung" in text and "Hürde genommen" in text and "auf der Validierung, Differenz" in text
    assert "| 50 |" in text and "0,5108" in text
    for w in ("logloss_neu", "logloss_bezug"):
        testwert = f"{erg['vergleich'][w]:.4f}"
        assert testwert not in text + bisher and testwert.replace(".", ",") not in text + bisher
    assert "200" not in text and erg["abschnitt"] == "test" and erg["gepostet"]


@pytest.mark.parametrize("p_neu", [.55, .5, float("nan")])      # gleich gut, schlechter, nicht berechenbar
def test_huerde_nicht_genommen_kein_testlauf(nachbau, github, p_neu):
    nachbau.update(valid=p_neu, ohne_test=True)               # wer Testwerte anfasst, scheitert
    erg = nachbau["testen"]()
    assert erg["urteil"] == "verwerfen" and erg["abschnitt"] == "validierung" and erg["vergleich"]["rennen"] == 50
    text, log = erg["kommentar"], "\n".join(nachbau["log"])
    assert "„Gruppe“: verwerfen" in text and "Testlauf ist entfallen" in text and "im Test" not in text
    assert "Testlauf entfällt" in log and "Urteil: verwerfen" in log and "Test:" not in log
    assert "1.2345" not in text + log + str(erg) and "1,2345" not in text
    (name, abgelegt), = nachbau["dateien"]().items()
    assert name.startswith("validierung_neuerung_Gruppe_") and abgelegt == text
    assert [a[1] for a in github["anfragen"]] == [{"body": text}] and erg["gepostet"]


def test_gepostet_nur_wenn_beide_kommentare_stehen(nachbau, github, monkeypatch):
    antworten = iter(["GitHub nicht erreichbar", None])
    monkeypatch.setattr(modelltests, "_posten", lambda *a: next(antworten))
    erg = nachbau["testen"]()
    assert erg["abschnitt"] == "test" and not erg["gepostet"]


def test_historie_gruppe_nur_im_lauf_mit_neuerung(nachbau, github, monkeypatch):
    monkeypatch.setitem(neuerungen.NEUERUNGEN, "Historie", neuerungen.Neuerung(historie=("Form",)))
    monkeypatch.setattr(historie_merkmale, "VORGABE", ("Schon dabei",))
    echt = pm.trainieren
    monkeypatch.setattr(pm, "trainieren", lambda **k: {**echt(**k), "historie": {
        "Form": {"einstellungen": {"start": .25}, "relativ": []}}})
    text = nachbau["testen"]("Historie")["kommentar"]
    a, b = nachbau["aufrufe"]
    assert b.pop("historie") == ["Schon dabei", "Form"] and a == b
    assert "„Form“, auf dem Lern-Abschnitt geschätzt: start = 0.25" in text


def test_keine_neuerung_bekommt_kein_urteil(nachbau, github):
    erg = nachbau["testen"]("keine")                          # ohne Hürde: ein Kommentar, gleich der Test
    assert erg["abschnitt"] == "test" and len(github["anfragen"]) == 1
    assert erg["urteil"] is None and "kein Urteil" in erg["kommentar"]
    assert not any(w in erg["kommentar"] for w in ("übernehmen", "unklar", "verwerfen"))


@pytest.mark.parametrize("k", [{"seeds": 1}, {"seeds": 4}, {"einstellungen": {"runden": 200}},
                               {"einstellungen": {"zweitmodell": None}},
                               {"einstellungen": {"ab": "2025-06-01"}}, {"einstellungen": {"params": {"num_leaves": 7}}}])
def test_probelauf_zeigt_nur_die_validierung(nachbau, github, k):
    nachbau["ohne_test"] = True
    erg = nachbau["testen"](**k)
    text, log = erg["kommentar"], "\n".join(nachbau["log"])
    assert erg["probelauf"] and erg["urteil"] is None and erg["abschnitt"] == "validierung"
    assert erg["vergleich"]["rennen"] == 50 and erg["vergleich"]["logloss_neu"] == pytest.approx(-np.log(.6), abs=1e-6)
    assert "Probelauf, zählt nicht" in text and "Probelauf, zählt nicht" in log and "Validierung" in text
    assert "1,2345" not in text and "1.2345" not in text + log + str(erg)
    (name, abgelegt), = nachbau["dateien"]().items()
    assert name.startswith("probelauf_") and abgelegt == text and github["anfragen"][0][1] == {"body": text}


def test_fehler_beim_posten_druckt_den_text(nachbau, github):
    github["antwort"] = 403
    erg = nachbau["testen"]()
    log = "\n".join(nachbau["log"])
    assert not erg["gepostet"] and "Issues: Read and write" in log and erg["kommentar"] in log
    assert len(nachbau["dateien"]()) == 2 and erg["kommentar"] in nachbau["dateien"]().values()
    assert not nachbau["testen"](token=None)["gepostet"] and "kein Token" in "\n".join(nachbau["log"])


def test_token_und_pfad_nirgends_sichtbar(nachbau, github, tmp_path):
    for antwort in (201, 403):
        github["antwort"] = antwort
        erg = nachbau["testen"]()
        alles = "\n".join(nachbau["log"]) + "".join(nachbau["dateien"]().values()) + str(erg) + str(github["anfragen"][-1][1])
        assert TOKEN not in alles and str(tmp_path) not in alles


def test_gruppe_ohne_merkmale_faellt_auf(nachbau, github, monkeypatch):
    monkeypatch.setattr(neuerungen, "_lernen", lambda *a: {"spalten": ["a"]})
    with pytest.raises(RuntimeError, match="markt_rating"):
        nachbau["testen"]()


# ---- Mit Training -----------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def lauf(tmp_path_factory):
    base = anlegen(tmp_path_factory.mktemp("neuerungen"))
    vorher = abdruck(base)
    return {"base": base, "vorher": vorher,
            "erg": pm.neuerungen_testen(base, neuerung="keine", bis=BIS, seeds=2, einstellungen=KURZ, log=STILL)}


def test_keine_ergibt_differenz_null(lauf):
    v = lauf["erg"]["vergleich"]
    assert v["rennen"] > 20 and (v["differenz"], v["se"], v["z"]) == (0, 0, 0)
    assert v["logloss_neu"] == v["logloss_bezug"] and v["zusatz_neu"] == v["zusatz_bezug"]


def test_zaehlender_lauf_mit_gruppe_nutzt_den_speicher(lauf, monkeypatch, github):
    monkeypatch.setitem(neuerungen.NEUERUNGEN, "Markt-Rating", GRUPPE)
    monkeypatch.setattr(vorgriff, "BEZUG", {**vorgriff.BEZUG, **KLEIN})
    monkeypatch.setattr(pm, "merkmale", lambda *a, **k: pytest.fail("Merkmale dürfen nicht neu gebaut werden"))
    echt, spalten = pm.trainieren, []

    def trainieren(**k):
        b = echt(**k)
        spalten.append({c for c in k["behalten"]["spalten"]})
        return b
    monkeypatch.setattr(pm, "trainieren", trainieren)
    erg = pm.neuerungen_testen(lauf["base"], neuerung="Markt-Rating", bis=BIS, seeds=2, issue=370, token=TOKEN, log=STILL)
    assert erg["urteil"] and erg["vergleich"]["differenz"] != 0
    bezug, neu = spalten
    assert neu - bezug == {c for c in neu if c.startswith("markt_rating")} and bezug < neu
    assert set(erg["vergleich"]["teile"]) == {"regression", "sieg"} and erg["vergleich"]["laeufe"]["1–3"]["starter"] > 0
    assert {"karr_starts", "formz30_arr", "formz365_arr"} <= bezug and github["anfragen"][0][0].endswith("/370/comments")


def test_historie_gruppe_im_vergleichslauf(lauf, monkeypatch, github):
    """Neue Merkmale ohne Neubau des Zwischenspeichers; seine Dateien bleiben, wie sie sind."""
    speicher = lambda: {f.name: f.read_bytes() for f in (modelltests.ordner(lauf["base"]) / f"merkmale_{BIS}").iterdir()}
    vorher = speicher()
    monkeypatch.setattr(historie_merkmale, "GRUPPEN", {"Form": FORM})
    monkeypatch.setitem(neuerungen.NEUERUNGEN, "Form", neuerungen.Neuerung(historie=("Form",)))
    monkeypatch.setattr(vorgriff, "BEZUG", {**vorgriff.BEZUG, **KLEIN})
    monkeypatch.setattr(pm, "merkmale", lambda *a, **k: pytest.fail("Merkmale dürfen nicht neu gebaut werden"))
    echt = neuerungen.vergleichen
    monkeypatch.setattr(neuerungen, "vergleichen", lambda *a: {**echt(*a), "differenz": -.001})    # Hürde genommen
    erg = pm.neuerungen_testen(lauf["base"], neuerung="Form", bis=BIS, seeds=2, issue=381, token=TOKEN, log=STILL)
    assert erg["abschnitt"] == "test" and erg["urteil"] and len(github["anfragen"]) == 2
    assert erg["vergleich"]["logloss_neu"] != erg["vergleich"]["logloss_bezug"] and "geschätzt: start = 0." in erg["kommentar"] and speicher() == vorher


def test_vorgriff_messen_nutzt_denselben_speicher(lauf, monkeypatch):
    monkeypatch.setattr(pm, "merkmale", lambda *a, **k: pytest.fail("Merkmale dürfen nicht neu gebaut werden"))
    monkeypatch.setattr(vorgriff.Bezugsmodell, "lernen", lambda *a: (_ for _ in ()).throw(InterruptedError))   # bis hier genügt
    with pytest.raises(InterruptedError):
        pm.vorgriff_messen(lauf["base"], bis=BIS, einstellungen=KLEIN, log=STILL)


def test_live_betrieb_bleibt_unveraendert(lauf):
    assert abdruck(lauf["base"]) == lauf["vorher"]


def test_rennen_nach_dem_enddatum_aendern_nichts(tmp_path):
    bis = "2025-09-19"
    ganz, kurz = anlegen(tmp_path / "ganz"), anlegen(tmp_path / "kurz")
    for f in kurz.glob("parquet/*/*.parquet"):
        d = pd.read_parquet(f)
        d[d["quelle_race_id" if "quelle_race_id" in d else "race_id"].str[:8] <= bis.replace("-", "")].to_parquet(f)
    a, b = (pm.neuerungen_testen(x, neuerung="keine", bis=bis, seeds=1, einstellungen=KURZ, log=STILL) for x in (ganz, kurz))
    assert a["vergleich"] == b["vergleich"]

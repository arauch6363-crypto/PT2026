"""Vergleich Bahn/Name im Wett-Skript (agent_wettstar): PMU-Schreibweise der Karte gegen Wettstar-Seite."""
import importlib.util
from pathlib import Path

_p = Path(__file__).resolve().parents[1] / "agent_wettstar" / "wettstar-bettor" / "scripts" / "bet_multi.py"
_spec = importlib.util.spec_from_file_location("bet_multi", _p)
bm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bm)


def test_bahn_karte_gegen_wettstar():
    assert bm.bahn_passt("MANS", "Le Mans\nFrankreich")
    assert bm.bahn_passt("SAINT CLOUD", "Saint-Cloud FK")
    assert bm.bahn_passt("MARSEILLE BORELY", "Marseille-Borély")
    assert bm.bahn_passt("Deauville", "Deauville")
    assert not bm.bahn_passt("MARSEILLE BORELY", "Marseille-Vivaux")
    assert not bm.bahn_passt("CHANTILLY", "Deauville")
    assert bm.bahn_passt("MARSEILLE PONT DE VIVAUX", "Pont De Vivaux\nFK 16:42")   # Stadt fehlt bei Wettstar
    assert not bm.bahn_passt("MARSEILLE PONT DE VIVAUX", "Marseille-Borély")


def test_name_karte_gegen_wettstar():
    assert bm.name_passt(1, "DRACO", "1.Draco(4)")
    assert bm.name_passt(2, "THE CAT'S", "2.The Cat’s (FR)(7)\nJ: X. Muster")
    assert bm.name_passt(3, "LE CHAT BOTTE", "3.Le Chat Botté(1)")
    assert bm.name_passt(14, "SUPERCLASS", "14.Superclass")
    assert not bm.name_passt(1, "DRACO", "11.Draco(4)")       # andere Startnummer
    assert not bm.name_passt(1, "DRACO", "1.Superclass(4)")   # anderes Pferd


def test_einsatz_achtel_kelly():
    # Grund = max(1/8 Kelly × Startbank, 1 % der Startbank, 5 €); Kelly = (p·fk − 1)/(fk − 1); auf volle Euro
    assert bm.einsatz(5, 0.162, 8.5, 174.21) == 5        # Kelly 1,10 €, 1 % 1,74 € → 5 €
    assert bm.einsatz(5, 0.204, 12.0, 400) == 7          # Kelly 6,58 € > 1 % 4 € → 7 €
    assert bm.einsatz(5, 0.25, 5.0, 900) == 9            # Kelly 7,03 € < 1 % 9 € → 9 €
    assert bm.einsatz(5, 0.20, 5.5, 1000) == 10          # Kelly 2,78 € < 1 % 10 € → 10 €
    assert bm.einsatz(5, None, 9.0, 300) == 5            # ohne p: max(1 % = 3 €, 5 €)


def test_einsatz_nap_doppelt():
    # NAP (Mindesteinsatz 10) = max(1/8 Kelly × Startbank, 2 % der Startbank, 10 €); Kelly nicht verdoppelt
    assert bm.einsatz(10, 0.162, 8.5, 174.21) == 10      # Kelly 1,10 €, 2 % 3,48 € → 10 €
    assert bm.einsatz(10, 0.30, 6.0, 1000) == 20         # Kelly 20 € = 2 % 20 € → 20 €
    assert bm.einsatz(10, 0.30, 6.0, 2000) == 40         # Kelly 40 € = 2 % 40 € → 40 €
    assert bm.einsatz(10, 0.204, 12.0, 400) == 10        # Kelly 6,58 €, 2 % 8 € → 10 €
    assert bm.einsatz(10, 0.204, 12.0, 1000) == 20       # Kelly 16,45 € < 2 % 20 € → 20 €
    assert bm.einsatz(10, 0.25, 5.0, 2000) == 40         # Kelly 15,63 € < 2 % 40 € → 40 €
    assert bm.einsatz(10, 0.40, 6.0, 1000) == 35         # Kelly 0,28 → 35 € > 2 % 20 € → 35 €


def test_bedarf_mit_echten_einsaetzen_nicht_grundeinsaetzen():
    # Lauf 08.12.2026, Startbank 648,86: Grundeinsätze 4×5 + 2×10 ergaben „42,00“, abgebucht wurden 53,55
    bets = [{"stake": 5, "p": 0.1168, "min_fk": 12.0, "url": "u"}, {"stake": 5, "p": 0.2515, "min_fk": 5.0, "url": "u"},
            {"stake": 5, "p": 0.1584, "min_fk": 7.5, "url": "u"}, {"stake": 10, "p": 0.191, "min_fk": 6.5, "url": "u"},
            {"stake": 10, "p": 0.216, "min_fk": 6.0, "url": "u"}, {"stake": 5, "p": 0.232, "min_fk": 6.5, "url": "u"},
            {"stake": 5, "p": 0.5, "min_fk": 9.0, "url": None}]          # ohne Rennlink zählt nicht
    assert bm.bedarf(bets, 648.86) == 53.55


def _lauf(guthaben, stakes, gelesen=None):
    """Simuliert die Wettschleife: Rückgabe = Indizes der gedeckten (platzierten) Tipps."""
    k, platziert = bm.Kasse(guthaben), []
    for i, s in enumerate(stakes):
        if k.deckt(s, None if gelesen is None else gelesen(i, k)):
            k.abbuchen(s); platziert.append(i)
    return platziert, k


def test_kasse_deckt_von_oben_bis_guthaben_aus():
    # 10 × 5 € bei 40 €: je 5,25 € inkl. Steuer → 7 Wetten (36,75 €), die 8. bräuchte 42,00 €
    platziert, k = _lauf(40.0, [5] * 10)
    assert platziert == list(range(7))
    assert k.zu and k.rest == 3.25


def test_kasse_stoppt_beim_ersten_ungedeckten_tipp():
    # 16 € reichen für 10 € (10,50), Rest 5,50 deckt die nächste 10 € nicht → auch die späteren 5 € nicht mehr
    platziert, k = _lauf(16.0, [10, 10, 5, 5])
    assert platziert == [0]
    assert k.zu


def test_kasse_ohne_guthaben_wettet_nichts():
    assert _lauf(0.0, [5, 10])[0] == []
    assert _lauf(5.24, [5])[0] == []
    assert _lauf(5.25, [5])[0] == [0]   # genau gedeckt


def test_kasse_nimmt_niedrigere_anzeige_nie_hoehere():
    # Seitenkopf zeigt weniger als gerechnet (z. B. andere Abbuchung) → zählt
    assert _lauf(100.0, [5, 5], gelesen=lambda i, k: 5.0)[0] == []
    # Seitenkopf hinkt hinterher und zeigt noch den alten Stand → eigene Rechnung zählt
    assert _lauf(10.0, [5, 5], gelesen=lambda i, k: 10.0)[0] == [0]


def test_kasse_unlesbare_anzeige_zaehlt_nicht_als_leer():
    # 02.12.: Seitenkopf vor dem letzten Tipp nicht lesbar → früher als 0 € gewertet, NAP nicht gewettet.
    # Nicht lesbar (None) heißt: eigene Rechnung zählt.
    assert _lauf(261.21, [5, 5, 5, 5, 5, 10], gelesen=lambda i, k: None if i == 5 else k.rest)[0] == list(range(6))


def test_sperre_verhindert_zweiten_lauf(tmp_path):
    """Zweiter Lauf bei gehaltener Sperre: Exit 4 ohne Login; nach dem Ende des ersten ist die Sperre frei."""
    import subprocess, sys, time
    halter = subprocess.Popen([sys.executable, "-c",
        f"import importlib.util,time;s=importlib.util.spec_from_file_location('b',{str(_p)!r});"
        f"m=importlib.util.module_from_spec(s);s.loader.exec_module(m);f=m.sperre({str(tmp_path)!r});"
        "print('ok',flush=True);time.sleep(30)"], stdout=subprocess.PIPE, text=True)
    try:
        assert halter.stdout.readline().strip() == "ok"
        try:
            bm.sperre(str(tmp_path))
            assert False, "Sperre hätte greifen müssen"
        except SystemExit as e:
            assert e.code == bm.SPERRE_EXIT
    finally:
        halter.kill(); halter.wait()
    f = bm.sperre(str(tmp_path))   # nach Abbruch des Halters frei
    f.close()


_SEITE = """<header><button title="Login" onclick="document.body.dataset.login=1">Login</button></header>
<div class="app__modals"><div role="dialog" aria-modal="true" class="modal-wrapper"
  style="position:fixed;inset:0;background:#fff8" aria-hidden="false"><p>Wichtiger Hinweis</p>
  <button onclick="this.closest('.app__modals').innerHTML=''">{knopf}</button>
  <button onclick="document.body.dataset.akzeptiert=1">Akzeptieren</button></div></div>"""


def _mit_seiten(pruefe, *knoepfe):
    """Je Knopf eine nachgebaute Seite mit Dialog über dem Login-Knopf; ein Playwright für alle."""
    pw = __import__("pytest").importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:            # anderer Chromium als der von pip-Playwright: PW_CHROMIUM=<Pfad zu chrome>
            b = p.chromium.launch(executable_path=__import__("os").environ.get("PW_CHROMIUM") or None)
        except pw.Error as e:
            __import__("pytest").skip(f"Chromium fehlt: {str(e).splitlines()[0][:80]}")
        for knopf in knoepfe:
            s = b.new_page()
            s.set_content(_SEITE.format(knopf=knopf))
            pruefe(s)
            s.close()
        b.close()


def test_dialog_ueber_login_wird_geschlossen():
    """Lauf 20.12.2026: Dialog in .app__modals fing den Klick auf „Login“ ab."""
    def pruefe(s):
        assert bm.dialoge_schliessen(s)
        s.locator("header").get_by_role("button", name="Login").click(timeout=2000)
        assert s.evaluate("document.body.dataset.login") == "1"
        assert s.evaluate("document.body.dataset.akzeptiert") is None      # nie „Akzeptieren“
    _mit_seiten(pruefe, "Schließen", "OK", "Ablehnen")


def test_dialog_ohne_harmlosen_knopf_bleibt():
    def pruefe(s):
        assert not bm.dialoge_schliessen(s, runden=1)                      # Escape schließt ihn hier nicht
        assert s.evaluate("document.body.dataset.akzeptiert") is None
    _mit_seiten(pruefe, "Einzahlen")

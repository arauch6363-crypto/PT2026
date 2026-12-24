"""Usage: WS_USER=.. WS_PASS=.. python3 bet_multi.py bets.json [LIVE]
bets.json: [{"bahn":"Deauville","zeit":"16:50","nr":14,"name":"Superclass","min_fk":6.5,"stake":10}]
  optional je Wette "p", "startbank" und bei MODELL "klasse" ("A"/"B"/"C", jede mit eigener Einsatz-Formel)
bahn und name dürfen wie auf der PMU-Karte geschrieben sein („MANS“, „THE CAT'S“): verglichen wird ohne
Groß-/Kleinschreibung, Akzente, Satzzeichen, Leerzeichen und Herkunft „(FR)“.

Guthaben: Gewettet wird in der Reihenfolge von bets.json, solange das Guthaben Einsatz + 5 % Steuer deckt. Ab dem
ersten Tipp, der nicht mehr gedeckt ist, wird nichts mehr gewettet (auch keine späteren kleineren Einsätze).
Exit-Code 2 = Guthaben reichte nicht für alle Tipps (die gedeckten davor sind platziert). Nie eine Einzahlung.

Sperre: Es läuft höchstens ein Lauf gleichzeitig (Sperrdatei /tmp/ws/bet_multi.lock, die das Betriebssystem beim
Ende des Prozesses freigibt, auch nach einem Abbruch). Ein zweiter Start endet sofort mit Exit-Code 4, ohne Login.
`python3 bet_multi.py LAUF_FREI` prüft nur, ob gerade kein Lauf aktiv ist (Exit 0) oder doch (Exit 4)."""
import fcntl, json, os, re, sys, unicodedata
from difflib import SequenceMatcher

BASE = "https://www.wettstar-pferdewetten.de"
OUT = "/tmp/ws"
KELLY_TEIL = 1 / 8 # Einsatz = max(1/8 Kelly × Startbank, 1 % der Startbank, 5 €); NAP max(1/8 Kelly, 2 %, 10 €)
BANK_TEIL = 0.01   # 1 % der Startbank
GRUND_MIN = 5      # Mindesteinsatz in €
NAP_FAKTOR = 2     # NAP (stake 10 in bets.json): Bank-Anteil und Mindesteinsatz doppelt, Kelly-Teil nicht
BANK_TEIL_C = 0.0075 # Modell C ("klasse": "C"): max(1/8 Kelly, 0,75 %) …
DECKEL_C = 0.015     # … höchstens 1,5 % der Startbank, aber immer mindestens 5 €
BANK_TEIL_B = 0.015  # Regel A/B, Klasse B ("klasse": "B" in bets.json): max(1/8 Kelly, 1,5 %, 5 €) …
DECKEL_B = 0.03      # … höchstens 3 % der Startbank (wettregel.json regel_ab; ein Test hält beide gleich)
KLICK_TIMEOUT_MS = 15000  # hängender Klick (z. B. Overlay) bricht nach 15 s ab, dann zweiter Versuch
GUTHABEN_LESEN = 3  # Versuche, das Guthaben im Seitenkopf zu lesen (Kopf lädt nach neuem Login manchmal verzögert)
VERSUCHE = 2       # je Pferd; ein neuer Versuch nur bei Fehlern VOR dem Bestätigen (dann gibt es noch keine Wette)
STEUER = 0.05     # Wettsteuer kommt zum Einsatz hinzu
NAME_MIN = 0.80   # Mindestähnlichkeit des Namens bei gleicher Startnummer (Schreibweisen PMU-Karte vs. Wettstar)
LOGIN_VERSUCHE = 3  # Login-Knopf verdeckt (Lauf 20.12.2026: Dialog in .app__modals): Dialog schließen, neu laden, nochmal
DIALOG = ".app__modals [role='dialog']:visible, .app__modals .modal-wrapper:visible"
# nur harmlose Knöpfe zum Schließen; nie „Akzeptieren“, „Bestätigen“, „Einzahlen“ o. Ä.
SCHLIESSEN = re.compile(r"^\s*(ablehnen|schlie(ß|ss)en|ok|okay|verstanden|später|nein,? danke|abbrechen|zurück|×|x|✕)\s*$", re.I)


def dialoge_schliessen(s, runden=3):
    """Offene Dialoge der Seite (.app__modals) schließen: Text ausgeben, dann harmlosen Knopf, Schließen-Kreuz oder
    Escape. Rückgabe True, wenn keiner mehr offen ist."""
    for _ in range(runden):
        d = s.locator(DIALOG)
        if d.count() == 0:
            return True
        try: print("HINWEIS: Dialog offen:", norm(d.first.inner_text(timeout=2000))[:300])
        except Exception: pass
        geklickt = False
        for k in (d.first.get_by_role("button", name=SCHLIESSEN), d.first.get_by_text("Ablehnen", exact=True),
                  d.first.locator("[aria-label*='chließen' i], [aria-label*='close' i], [class*='close']")):
            try:
                if k.count():
                    k.first.click(timeout=3000); geklickt = True; break
            except Exception: pass
        if not geklickt:
            try: s.keyboard.press("Escape")
            except Exception: pass
        s.wait_for_timeout(800)
    return s.locator(DIALOG).count() == 0


SPERRE_EXIT = 4


def sperre(ordner=None):
    """Sperrt für die Dauer des Prozesses; läuft schon ein Lauf: Meldung und Exit-Code 4 (nichts gewettet)."""
    ordner = ordner or OUT
    os.makedirs(ordner, exist_ok=True)
    f = open(os.path.join(ordner, "bet_multi.lock"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        print("ABBRUCH: es läuft schon ein Lauf von bet_multi.py. NICHT erneut starten, den laufenden Lauf abfragen "
              "(/tmp/ws/lauf.log).")
        sys.exit(SPERRE_EXIT)
    return f


def norm(t): return re.sub(r"\s+", " ", (t or "").replace("\xa0", " ")).strip()
def num(s): return float(s.replace(".", "").replace(",", "."))


def key(s):
    """Vergleichsschlüssel wie wettstar.norm: ohne Akzente, Herkunft „(FR)“, Satzzeichen, Leerzeichen; groß."""
    t = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    t = re.sub(r"\((?:[A-Z]{2,3})\)", "", t.upper())
    return re.sub(r"[^A-Z0-9]", "", t)


def ohne_artikel(s): return re.sub(r"^\s*(?:LES|LE|LA|L)(?:\s+|['’])", "", str(s or ""), flags=re.I)


def bahn_passt(bahn, text):
    """Bahn der Karte („MANS“, „SAINT CLOUD“) steckt im Linktext der Veranstaltung („Le Mans“, „Saint-Cloud“).
    Wettstar lässt die Stadt vorn teils weg („MARSEILLE PONT DE VIVAUX“ → „Pont De Vivaux“): darum zählen auch
    die hinteren Wortfolgen der Bahn ab 6 Zeichen. Mehrdeutigkeit fängt resolve() ab (genau ein Meeting)."""
    t = key(text)
    w = ohne_artikel(bahn).split()
    hinten = [key(" ".join(w[i:])) for i in range(1, len(w))]
    return any(k and k in t for k in (key(bahn), key(ohne_artikel(bahn)))) or any(len(k) >= 6 and k in t for k in hinten)


def name_passt(nr, name, zeile):
    """Erste Zeile „<nr>.<Name>(<Box>)“ der Wettstar-Tabelle passt zu Startnummer und Name."""
    erste = norm((zeile or "").replace("\xa0", " ").split("\n")[0])
    m = re.match(rf"{int(nr)}\.\s*(.*?)\s*(?:\(\d+\))?$", erste)
    if not m: return False
    a, b = key(m.group(1)), key(name)
    return bool(a and b) and (a == b or a.startswith(b) or SequenceMatcher(None, a, b).ratio() >= NAME_MIN)


def einsatz(basis: float, p, fk: float, bank: float, klasse=None) -> int:
    """BET/MODELL (basis 5) und MODELL Klasse A: max(1/8 Kelly × Startbank, 1 % der Startbank, 5 €);
    MODELL Klasse B: min(max(1/8 Kelly × Startbank, 1,5 % der Startbank, 5 €), 3 % der Startbank);
    MODELL Klasse C: max(min(max(1/8 Kelly × Startbank, 0,75 % der Startbank), 1,5 % der Startbank), 5 €);
    NAP (basis 10): max(1/8 Kelly × Startbank, 2 % der Startbank, 10 €). Auf volle Euro gerundet (halbe aufwärts).
    Ohne p entfällt der Kelly-Teil."""
    nap = float(basis) >= NAP_FAKTOR * GRUND_MIN
    b, c = klasse == "B" and not nap, klasse == "C" and not nap
    faktor = NAP_FAKTOR if nap else 1
    teile = [faktor * GRUND_MIN, faktor * bank * (BANK_TEIL_C if c else BANK_TEIL_B if b else BANK_TEIL)]
    if p and fk > 1:
        teile.append(bank * (float(p) * fk - 1) / (fk - 1) * KELLY_TEIL)
    x = max(teile)
    if b:
        x = min(x, bank * DECKEL_B)
    if c:
        x = max(min(x, bank * DECKEL_C), GRUND_MIN)
    return int(x + 0.5)


def kosten(stake): return round(float(stake) * (1 + STEUER), 2)


def bedarf(bets, bank: float) -> float:
    """Mindestbedarf des Laufs: Einsätze samt Steuer, gerechnet zum Mindestkurs min_fk. Der Kelly-Teil steigt mit dem
    Kurs, die echten Einsätze liegen also gleich hoch oder höher (nicht nur die Grundeinsätze 5/10 aus bets.json)."""
    return round(sum(kosten(einsatz(x["stake"], x.get("p"), float(x["min_fk"]), bank, x.get("klasse")))
                     for x in bets if x.get("url")), 2)


class Kasse:
    """Guthaben während eines Laufs. Deckt Wetten der Reihe nach; sobald eine nicht mehr gedeckt ist, ist die Kasse
    zu und es wird bis zum Ende des Laufs nichts mehr gewettet. Gelesenes Guthaben (Seitenkopf) zählt nur nach unten:
    der Rest ist immer das Minimum aus eigener Rechnung und Anzeige."""

    def __init__(self, guthaben):
        self.rest, self.zu = round(float(guthaben), 2), False

    def deckt(self, stake, gelesen=None):
        if gelesen is not None:
            self.rest = min(self.rest, round(float(gelesen), 2))
        if self.zu or self.rest + 1e-9 < kosten(stake):
            self.zu = True
        return not self.zu

    def abbuchen(self, stake):
        self.rest = round(self.rest - kosten(stake), 2)


class Skip(Exception): pass


def main():
    if sys.argv[1:2] == ["LAUF_FREI"]:
        sperre(); print("Kein Lauf aktiv."); return
    _sperre = sperre()  # bleibt bis zum Prozessende gehalten
    from playwright.sync_api import sync_playwright
    bets = json.load(open(sys.argv[1]))
    LIVE = len(sys.argv) > 2 and sys.argv[2] == "LIVE"
    os.makedirs(OUT, exist_ok=True)

    with sync_playwright() as p:
        b = p.chromium.launch()

        def neue_seite():
            """Frischer Browser-Kontext (leerer Wettschein), Cookie-Banner weg."""
            s = b.new_context(viewport={"width": 1400, "height": 1000}).new_page()
            s.set_default_timeout(KLICK_TIMEOUT_MS); s.set_default_navigation_timeout(45000)
            s.goto(BASE, wait_until="networkidle")
            try: s.get_by_text("Ablehnen", exact=True).first.click(timeout=10000)
            except Exception: pass
            return s

        def einloggen(s):
            for i in range(1, LOGIN_VERSUCHE + 1):
                dialoge_schliessen(s)
                try:
                    s.locator("header").get_by_role("button", name="Login").first.click(timeout=8000)
                    s.wait_for_selector("#login-username", state="visible", timeout=15000)
                    break
                except Exception as e:
                    print(f"Login-Knopf (Versuch {i}/{LOGIN_VERSUCHE}): {type(e).__name__}: {str(e).splitlines()[0][:150]}")
                    if i == LOGIN_VERSUCHE:
                        raise
                    s.goto(BASE, wait_until="networkidle")
            assert s.url.split("/")[2].endswith("wettstar-pferdewetten.de")
            s.fill("#login-username", os.environ["WS_USER"]); s.fill("#login-password", os.environ["WS_PASS"])
            s.get_by_role("button", name="Einloggen").click()
            s.wait_for_selector("#login-username", state="detached", timeout=20000)
            s.wait_for_load_state("networkidle")

        pg = neue_seite()

        # 1) Rennlinks auflösen (ohne Login)
        def resolve(bt):
            if bt.get("race_url"): return bt["race_url"]
            pg.goto(BASE, wait_until="networkidle")
            ms = {h for h, t in pg.eval_on_selector_all("a[href*='meeting=']", "e=>e.map(a=>[a.href,a.innerText])")
                  if bahn_passt(bt["bahn"], t)}
            if len(ms) != 1: raise Skip(f"Meeting für {bt['bahn']} nicht eindeutig: {len(ms)}")
            pg.goto(ms.pop(), wait_until="networkidle")
            rs = {h for h, t in pg.eval_on_selector_all("a[href*='/race/']", "e=>e.map(a=>[a.href,a.innerText])")
                  if norm(t).startswith(f"Start {bt['zeit']}")}
            if len(rs) != 1: raise Skip(f"Rennen {bt['zeit']} nicht eindeutig: {len(rs)}")
            return rs.pop()

        for bt in bets:
            try: bt["url"] = resolve(bt)
            except Skip as e: bt["url"] = None; bt["status"] = f"ABBRUCH: {e}"

        # 2) Login (nach jeder echten Wette erneut in einem frischen Kontext, s. u.); scheitert er auch nach
        # LOGIN_VERSUCHE, einmal frischer Browser, sonst Abbruch ohne Wette
        try:
            einloggen(pg)
        except Exception as e:
            print(f"HINWEIS: Login gescheitert ({type(e).__name__}), frischer Browser")
            pg.context.close(); pg = neue_seite()
            try:
                einloggen(pg)
            except Exception as e2:
                print(f"ABBRUCH: Login nicht möglich ({type(e2).__name__}: {str(e2).splitlines()[0][:150]}), nichts gewettet")
                b.close(); sys.exit(1)

        def balance():
            m = re.search(r"(\d{1,3}(?:\.\d{3})*,\d{2}) ?€", norm(pg.locator("header").first.inner_text()))
            if not m: raise Skip("Guthaben nicht lesbar")
            return num(m.group(1))

        def guthaben_lesen():
            """Guthaben im Seitenkopf; mehrere Versuche. None = nicht lesbar."""
            for i in range(GUTHABEN_LESEN):
                try: return balance()
                except Exception: pg.wait_for_timeout(1500 * (i + 1))
            return None

        def balance_vor_wette(versuch):
            """Guthaben direkt nach dem Laden der Rennseite. Fehlt es im Seitenkopf, ist die Anmeldung auf der Seite
            meist nicht angekommen, und „Wettabgabe“ bleibt gesperrt (Lauf 08.12.2026: dreimal genau so). Darum
            einmal neu laden; hilft das nicht, Fehler → neuer Browser und Login, bevor Kurs und Einsatz angeklickt
            sind (es gibt noch keine Wette). Im letzten Versuch zählt stattdessen die eigene Rechnung der Kasse
            (Startguthaben minus eigene Wetten), nicht 0 € – ein bloßer Lesefehler bricht den Lauf nicht ab."""
            g = guthaben_lesen()
            if g is None:
                pg.reload(wait_until="networkidle"); g = guthaben_lesen()
            if g is None and versuch < VERSUCHE:
                raise RuntimeError("Guthaben im Seitenkopf fehlt, Anmeldung auf der Rennseite nicht aktiv")
            if g is None:
                print(f"HINWEIS: Guthaben nicht lesbar, es zählt die eigene Rechnung ({kasse.rest:.2f})")
            return g

        bal = balance()
        kasse = Kasse(bal)
        sb = next((x.get("startbank") for x in bets if x.get("startbank")), None)
        bank = float(sb) if sb else bal                  # Startbank des Tages, sonst Guthaben jetzt
        need = bedarf(bets, bank)
        print(f"Guthaben {bal:.2f}, benötigt mindestens {need:.2f} (Einsätze zum Mindestkurs, bei höherem FK mehr)")
        if bal < need:
            print(f"HINWEIS: Guthaben reicht nicht für alle Tipps (fehlen {need - bal:.2f}). Gewettet wird von "
                  "oben, bis ein Tipp nicht mehr gedeckt ist, danach nichts mehr. KEINE Einzahlung.")
        print(f"Startbank {bank:.2f} ({'vom ersten Lauf des Tages' if sb else 'Guthaben jetzt'}); "
              "gewettet wird, solange das Guthaben reicht")

        # 3) Wetten. Nach einer echten Wette bleibt „Vielen Dank für Ihre Wette“ im Wettschein stehen (auch nach
        # goto), dann fehlt „Wettabgabe“ – deshalb vor der nächsten Wette frischer Kontext mit neuem Login.
        frisch = False
        unklar = []                                  # bestätigt, aber Ausgang offen: nie erneut, Einsatz gilt als gebucht
        for bt in bets:
            if kasse.zu:
                print(f"{bt['name']}: ABBRUCH: nicht gewettet, Guthaben aufgebraucht (KEINE Einzahlung)"); continue
            if not bt["url"]: print(bt["name"], bt["status"]); continue
            if frisch:
                pg.context.close(); pg = neue_seite(); einloggen(pg); frisch = False
            bestaetigt = False
            tag = re.sub(r"\W+", "_", f"{bt['name']}_{bt['zeit']}")
            nr, basis, min_fk = int(bt["nr"]), float(bt["stake"]), float(bt["min_fk"])
            for versuch in range(1, VERSUCHE + 1):
                bestaetigt, schritt = False, "Rennseite laden"
                try:
                    pg.goto(bt["url"], wait_until="networkidle")
                    dialoge_schliessen(pg)
                    if pg.get_by_text("Start " + bt["zeit"], exact=False).count() == 0 and bt["zeit"] not in norm(pg.locator("body").inner_text()):
                        raise Skip("Startzeit nicht auf Seite")
                    schritt = "Anmeldung prüfen"
                    gelesen = balance_vor_wette(versuch)  # None: eigene Rechnung zählt (Startguthaben war lesbar)
                    schritt = "Tab Festkurs"
                    pg.get_by_role("button", name="Festkurs", exact=True).click()
                    try: pg.get_by_role("button", name="Sieg FK", exact=True).click(timeout=5000)
                    except Exception: pass
                    pg.wait_for_timeout(800)
                    rows = pg.locator(".race__grid__row__columns").filter(
                        has=pg.locator(".race__grid__row__name strong", has_text=re.compile(rf"^{nr}\.$")))
                    if rows.count() != 1: raise Skip("Zeile nicht eindeutig")
                    row = rows.first
                    zeile = row.locator(".race__grid__row__name").inner_text()
                    if not name_passt(nr, bt["name"], zeile):
                        raise Skip(f"Name passt nicht (Seite: {norm(zeile.split(chr(10))[0])})")
                    fk = num(norm(row.locator(".c-runner-odd--type-fix .c-runner-odd__value").first.inner_text()))
                    print(f"{bt['name']}: FK {fk}")
                    if fk < min_fk: raise Skip(f"FK {fk} < {min_fk}")
                    stake = einsatz(basis, bt.get("p"), fk, bank, bt.get("klasse"))
                    print(f"{bt['name']}: Einsatz {stake} € (Mindest {basis:g}, p {bt.get('p')}, Bank {bank:.2f}"
                          + (f", Klasse {bt['klasse']}" if bt.get("klasse") else "") + ")")
                    if stake < 1: raise Skip("Einsatz unter 1 €")
                    if not kasse.deckt(stake, gelesen):
                        print(f"{bt['name']}: ABBRUCH: zu wenig Guthaben ({kasse.rest:.2f} < {kosten(stake):.2f}), "
                              "ab hier keine Wetten mehr. KEINE Einzahlung."); break
                    schritt = "Festkurs anklicken"
                    row.locator(".c-runner-odd--type-fix").first.click(); pg.wait_for_timeout(400)
                    schritt = "Einsatz setzen"
                    chip = pg.get_by_role("button", name=re.compile(rf"^{stake}\s*€$"))
                    if chip.count():
                        chip.first.click()
                    else:                                    # kein passender Chip: Einsatz-Menü → „Eigener Betrag“
                        menue = pg.locator(".st-stake-line-input").first
                        if not menue.count():                # Streifen erscheint erst nach einem Chip
                            pg.get_by_role("button", name=re.compile(r"^5\s*€$")).first.click(); pg.wait_for_timeout(800)
                            menue = pg.locator(".st-stake-line-input").first
                        if not menue.count(): raise Skip("Einsatz-Menü nicht gefunden")
                        menue.click(); pg.wait_for_timeout(600)
                        feld = pg.locator('input[placeholder="Eigener Betrag"]').first
                        if not feld.count(): raise Skip("Feld „Eigener Betrag“ nicht gefunden")
                        soll = f"{stake},00"
                        for taste in ("Tab", "Enter"):       # Enter nur, falls Tab den Betrag nicht übernimmt
                            if not feld.is_visible():
                                menue.click(); pg.wait_for_timeout(600)
                            feld.fill(str(stake)); pg.wait_for_timeout(300); feld.press(taste); pg.wait_for_timeout(800)
                            if soll in norm(menue.inner_text()): break
                        else:
                            raise Skip(f"Eigener Betrag nicht übernommen (Streifen: {norm(menue.inner_text())})")
                    pg.wait_for_timeout(500)
                    schritt = "Wettabgabe"
                    pg.get_by_role("button", name="Wettabgabe", exact=True).click()
                    schritt = "Dialog prüfen"
                    dlg = pg.locator("[role=dialog], .modal").filter(has_text="Meine Wette").first
                    dlg.wait_for(state="visible", timeout=15000); pg.wait_for_timeout(400)
                    t = norm(dlg.inner_text()); print("DIALOG:", t)
                    errs = []
                    if not re.search(rf"Rang 1:? ?{nr}\b", t): errs.append("Rang 1 != Nr")
                    if "Sieg FK" not in t: errs.append("Wettart != Sieg FK")
                    m = re.search(r"Festkurs:? ?(\d+,\d+)", t)
                    if not m or num(m.group(1)) < min_fk: errs.append("Festkurs im Dialog zu niedrig")
                    m = re.search(r"Grundeinsatz:? ?(\d+,\d{2})", t)
                    if not m or abs(num(m.group(1)) - stake) > 0.001: errs.append("Grundeinsatz falsch")
                    m = re.search(r"Wettanzahl:? ?(\d+)", t)
                    if not m or m.group(1) != "1": errs.append("Wettanzahl != 1")
                    if errs:
                        pg.screenshot(path=f"{OUT}/{tag}_abbruch.png"); raise Skip("Dialog: " + "; ".join(errs))
                    pg.screenshot(path=f"{OUT}/{tag}_dialog.png")
                    if not LIVE:
                        kasse.abbuchen(stake); print(f"DRY-RUN: nicht bestätigt (Rest gerechnet {kasse.rest:.2f})"); break
                    bestaetigt = True
                    dlg.get_by_role("button", name=re.compile("Wettabgabe bestätigen")).click()
                    try: pg.get_by_text("Vielen Dank für Ihre Wette").first.wait_for(timeout=20000)
                    except Exception:                    # Stand festhalten, damit die Ursache später lesbar ist
                        try:
                            pg.screenshot(path=f"{OUT}/{tag}_keine_bestaetigung.png")
                            txt = norm(pg.locator("[role=dialog], .modal").first.inner_text(timeout=2000)) \
                                if pg.locator("[role=dialog], .modal").count() else norm(pg.locator("body").inner_text())[:400]
                            print("SEITE NACH BESTÄTIGEN:", txt[:400])
                        except Exception: pass
                        print(f"WARNUNG: {bt['name']}: keine Bestätigung gesehen, NICHT erneut ausführen, Tickets prüfen. "
                              "Einsatz gilt als gebucht, weiter mit dem nächsten Tipp.")
                        unklar.append(bt["name"]); kasse.abbuchen(stake); frisch = True; break
                    bt_txt = norm(pg.locator("body").inner_text())
                    mt = re.search(r"Ticket (\d+)", bt_txt)
                    print(f"PLATZIERT {bt['name']}: Ticket {mt.group(1) if mt else '?'} – Einsatz {stake} € zu FK {fk}")
                    kasse.abbuchen(stake)
                    frisch = True
                    try: pg.screenshot(path=f"{OUT}/{tag}_bestaetigung.png")
                    except Exception: pass
                    break
                except Skip as e:
                    print(f"{bt['name']}: ABBRUCH: {e}")
                    break
                except Exception as e:                       # unerwarteter Fehler (z. B. Zeitüberschreitung)
                    try: pg.screenshot(path=f"{OUT}/{tag}_fehler.png")
                    except Exception: pass
                    if bestaetigt:                           # nach dem Bestätigen: dieses Pferd nie erneut, die übrigen weiter
                        print(f"WARNUNG: {bt['name']}: Fehler nach dem Bestätigen ({type(e).__name__}), "
                              "NICHT erneut ausführen, Tickets prüfen. Einsatz gilt als gebucht, weiter mit dem nächsten Tipp.")
                        unklar.append(bt["name"]); kasse.abbuchen(stake); frisch = True; break
                    details = [z.strip() for z in str(e).splitlines()[1:] if re.search(r"intercept|waiting for|not visible|disabled|detached", z, re.I)][:3]
                    print(f"{bt['name']}: Fehler bei Schritt „{schritt}“ (Versuch {versuch}/{VERSUCHE}): {type(e).__name__}: "
                          f"{str(e).splitlines()[0][:150]}" + (" | " + " | ".join(d[:160] for d in details) if details else ""))
                    # vor dem Bestätigen gibt es noch keine Wette: frischer Browser, neuer Login, dasselbe Pferd noch einmal
                    try:
                        pg.context.close(); pg = neue_seite(); einloggen(pg); frisch = False
                    except Exception as e2:
                        print(f"{bt['name']}: ABBRUCH: neuer Browser/Login fehlgeschlagen ({type(e2).__name__})"); frisch = True; break
                    if versuch == VERSUCHE:
                        print(f"{bt['name']}: ABBRUCH: auch Versuch {versuch} gescheitert")
        try:
            pg.reload(wait_until="networkidle"); print(f"Guthaben danach: {balance():.2f}")
        except Exception:
            try:                                         # z. B. Overlay im Kopf: frischer Browser zum Nachlesen
                pg.context.close(); pg = neue_seite(); einloggen(pg); print(f"Guthaben danach: {balance():.2f}")
            except Exception:
                print(f"Guthaben danach: nicht lesbar (gerechnet {kasse.rest:.2f})")
        b.close()
        if unklar:
            print(f"UNKLAR (bestätigt, keine Bestätigung gesehen): {', '.join(unklar)}. NICHT erneut ausführen, "
                  "unter „Offene Wetten“ prüfen.")
        if kasse.zu:
            print("ENDE: Guthaben reichte nicht für alle Tipps. Übrige NICHT nachholen, KEINE Einzahlung.")
        if unklar: sys.exit(3)
        if kasse.zu: sys.exit(2)


if __name__ == "__main__":
    main()

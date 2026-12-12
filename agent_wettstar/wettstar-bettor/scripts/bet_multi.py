"""Usage: WS_USER=.. WS_PASS=.. python3 bet_multi.py bets.json [LIVE]
bets.json: [{"bahn":"Deauville","zeit":"16:50","nr":14,"name":"Superclass","min_fk":6.5,"stake":10}]
bahn und name dürfen wie auf der PMU-Karte geschrieben sein („MANS“, „THE CAT'S“): verglichen wird ohne
Groß-/Kleinschreibung, Akzente, Satzzeichen, Leerzeichen und Herkunft „(FR)“.

Guthaben: Gewettet wird in der Reihenfolge von bets.json, solange das Guthaben Einsatz + 5 % Steuer deckt. Ab dem
ersten Tipp, der nicht mehr gedeckt ist, wird nichts mehr gewettet (auch keine späteren kleineren Einsätze).
Exit-Code 2 = Guthaben reichte nicht für alle Tipps (die gedeckten davor sind platziert). Nie eine Einzahlung."""
import hashlib, json, os, re, sys, unicodedata
from difflib import SequenceMatcher

BASE = "https://www.wettstar-pferdewetten.de"
OUT = "/tmp/ws"
KELLY_TEIL = 1 / 8 # Einsatz = max(1/8 Kelly × Startbank, 1 % der Startbank, 5 €); NAP max(1/8 Kelly, 2 %, 10 €)
BANK_TEIL = 0.01   # 1 % der Startbank
GRUND_MIN = 5      # Mindesteinsatz in €
NAP_FAKTOR = 2     # NAP (stake 10 in bets.json): Bank-Anteil und Mindesteinsatz doppelt, Kelly-Teil nicht
KLICK_TIMEOUT_MS = 15000  # hängender Klick (z. B. Overlay) bricht nach 15 s ab, dann zweiter Versuch
GUTHABEN_LESEN = 3  # Versuche, das Guthaben im Seitenkopf zu lesen (Kopf lädt nach neuem Login manchmal verzögert)
VERSUCHE = 2       # je Pferd; ein neuer Versuch nur bei Fehlern VOR dem Bestätigen (dann gibt es noch keine Wette)
STEUER = 0.05     # Wettsteuer kommt zum Einsatz hinzu
NAME_MIN = 0.80   # Mindestähnlichkeit des Namens bei gleicher Startnummer (Schreibweisen PMU-Karte vs. Wettstar)
DIAGNOSE = os.environ.get("WS_DIAGNOSE", "1") != "0"  # einmal je Lauf: Wettschein nach der ersten echten Wette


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


def einsatz(basis: float, p, fk: float, bank: float) -> int:
    """BET/MODELL (basis 5): max(1/8 Kelly × Startbank, 1 % der Startbank, 5 €);
    NAP (basis 10): max(1/8 Kelly × Startbank, 2 % der Startbank, 10 €). Auf volle Euro gerundet (halbe aufwärts).
    Ohne p entfällt der Kelly-Teil."""
    faktor = NAP_FAKTOR if float(basis) >= NAP_FAKTOR * GRUND_MIN else 1
    teile = [faktor * GRUND_MIN, faktor * bank * BANK_TEIL]
    if p and fk > 1:
        teile.append(bank * (float(p) * fk - 1) / (fk - 1) * KELLY_TEIL)
    return int(max(teile) + 0.5)


def kosten(stake): return round(float(stake) * (1 + STEUER), 2)


def bedarf(bets, bank: float) -> float:
    """Mindestbedarf des Laufs: Einsätze samt Steuer, gerechnet zum Mindestkurs min_fk. Der Kelly-Teil steigt mit dem
    Kurs, die echten Einsätze liegen also gleich hoch oder höher (nicht nur die Grundeinsätze 5/10 aus bets.json)."""
    return round(sum(kosten(einsatz(x["stake"], x.get("p"), float(x["min_fk"]), bank)) for x in bets if x.get("url")), 2)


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


# ---- Diagnose Wettschein (nur lesen, ändert keinen Ablauf) ------------------------------------------------------
# Nach einer echten Wette bleibt „Vielen Dank für Ihre Wette“ im Wettschein stehen; deshalb loggt sich das Skript
# vor jeder weiteren Wette in einem frischen Browser neu ein. Die Diagnose sammelt einmal je Lauf, was nötig ist, um
# das mit EINEM Login zu lösen: Knöpfe am Wettschein und welche Speichereinträge sich durch die Wette ändern.
# Werte von Cookies und Speichereinträgen werden NIE ausgegeben (Sitzungs-Token), nur Namen, Längen und ein kurzer
# Hash, an dem man Änderungen erkennt.

def kurz_hash(v) -> str:
    return hashlib.sha256(str(v).encode()).hexdigest()[:8]


def speicher_aus(state, session=None):
    """storage_state() von Playwright (+ sessionStorage als [[name, wert], …]) → Namen mit Länge/Hash, ohne Werte."""
    ck = {f"{c.get('name')}@{c.get('domain')}": {"httpOnly": bool(c.get("httpOnly")), "ablauf": c.get("expires"),
                                                  "h": kurz_hash(c.get("value"))} for c in state.get("cookies", [])}
    ls = {f"{e.get('name')}@{o.get('origin')}": {"laenge": len(e.get("value") or ""), "h": kurz_hash(e.get("value"))}
          for o in state.get("origins", []) for e in o.get("localStorage", [])}
    ss = {str(k): {"laenge": len(v or ""), "h": kurz_hash(v)} for k, v in (session or [])}
    return {"cookies": ck, "local": ls, "session": ss}


def speicher_vergleich(vorher: dict, nachher: dict) -> dict:
    """Je Bereich: neue, verschwundene und geänderte Einträge (nur Namen)."""
    out = {}
    for ber in ("cookies", "local", "session"):
        a, b = vorher.get(ber, {}), nachher.get(ber, {})
        out[ber] = {"neu": sorted(set(b) - set(a)), "weg": sorted(set(a) - set(b)),
                    "geaendert": sorted(k for k in set(a) & set(b) if a[k].get("h") != b[k].get("h"))}
    return out


_KNOEPFE_JS = """() => {
  const els = [...document.querySelectorAll('body *')].filter(e => e.children.length === 0 &&
      /Vielen Dank für Ihre Wette/.test(e.textContent || ''));
  if (!els.length) return {gefunden: false};
  let c = els[0], stufen = 0;
  while (c.parentElement && stufen < 8 &&
         c.querySelectorAll('button, a, [role=button], [aria-label]').length < 2) { c = c.parentElement; stufen++; }
  const k = [...c.querySelectorAll('button, a, [role=button], [aria-label]')].slice(0, 25).map(e => ({
      tag: e.tagName.toLowerCase(), text: (e.innerText || '').trim().slice(0, 60),
      aria: e.getAttribute('aria-label'), title: e.getAttribute('title'),
      klasse: (e.className && e.className.baseVal === undefined ? e.className : '').toString().slice(0, 80)}));
  return {gefunden: true, behaelter: (c.className || '').toString().slice(0, 120), stufen, knoepfe: k,
          html: c.outerHTML.slice(0, 20000)};
}"""


def _session_lesen(pg):
    try: return pg.evaluate("() => Object.keys(sessionStorage).map(k => [k, sessionStorage.getItem(k)])")
    except Exception: return []


def speicher_lesen(pg) -> dict:
    return speicher_aus(pg.context.storage_state(), _session_lesen(pg))


def _probe(seite, url, kopf_guthaben) -> dict:
    seite.goto(url, wait_until="networkidle"); seite.wait_for_timeout(1500)
    try: kopf = norm(seite.locator("header").first.inner_text(timeout=3000))
    except Exception: kopf = ""
    return {"eingeloggt": bool(kopf_guthaben.search(kopf)),
            "danke_sichtbar": seite.get_by_text("Vielen Dank für Ihre Wette").count() > 0,
            "wettabgabe_knopf": seite.get_by_role("button", name="Wettabgabe", exact=True).count() > 0}


def wettschein_diagnose(b, pg, vorher, url, tag):
    """Nach der ersten bestätigten Wette: Knöpfe am Wettschein, Speicher-Änderungen und zwei Proben, ob ein Login
    reicht (A: neue Seite im selben Kontext; B: neuer Kontext nur mit den Cookies). Klickt nichts an, wettet nichts.
    Ausgabe als eine Zeile „DIAGNOSE WETTSCHEIN: {json}“; HTML des Wettscheins nach OUT."""
    erg = {}
    try:
        k = pg.evaluate(_KNOEPFE_JS)
        html = k.pop("html", None)
        if html:
            with open(f"{OUT}/{tag}_wettschein.html", "w") as f: f.write(html)
        erg["wettschein"] = k
    except Exception as e: erg["wettschein"] = f"Fehler {type(e).__name__}"
    try:
        nachher = speicher_lesen(pg)
        erg["speicher_nachher"] = {ber: sorted(v) for ber, v in nachher.items()}
        if vorher is not None: erg["aenderung"] = speicher_vergleich(vorher, nachher)
    except Exception as e: erg["speicher"] = f"Fehler {type(e).__name__}"
    kopf = re.compile(r"\d{1,3}(?:\.\d{3})*,\d{2} ?€")
    try:
        s = pg.context.new_page(); s.set_default_timeout(KLICK_TIMEOUT_MS)
        try: erg["probe_a_selber_kontext"] = _probe(s, url, kopf)
        finally: s.close()
    except Exception as e: erg["probe_a_selber_kontext"] = f"Fehler {type(e).__name__}"
    try:
        nur = {"cookies": pg.context.storage_state().get("cookies", []), "origins": []}
        ctx = b.new_context(storage_state=nur, viewport={"width": 1400, "height": 1000})
        try:
            s = ctx.new_page(); s.set_default_timeout(KLICK_TIMEOUT_MS)
            erg["probe_b_nur_cookies"] = _probe(s, url, kopf)
        finally: ctx.close()
    except Exception as e: erg["probe_b_nur_cookies"] = f"Fehler {type(e).__name__}"
    print("DIAGNOSE WETTSCHEIN: " + json.dumps(erg, ensure_ascii=False, default=str))


def main():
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
            s.locator("header").get_by_role("button", name="Login").first.click(timeout=8000)
            s.wait_for_selector("#login-username", state="visible", timeout=15000)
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

        # 2) Login (nach jeder echten Wette erneut in einem frischen Kontext, s. u.)
        einloggen(pg)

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
        diag_vorher = None
        if DIAGNOSE and LIVE:
            try: diag_vorher = speicher_lesen(pg)
            except Exception: pass
        diag_fertig = not (DIAGNOSE and LIVE)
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
                    stake = einsatz(basis, bt.get("p"), fk, bank)
                    print(f"{bt['name']}: Einsatz {stake} € (Mindest {basis:g}, p {bt.get('p')}, Bank {bank:.2f})")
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
                    if not diag_fertig:                  # nur lesen; danach wie bisher frischer Kontext + Login
                        diag_fertig = True
                        try: wettschein_diagnose(b, pg, diag_vorher, bt["url"], tag)
                        except Exception as e: print(f"DIAGNOSE WETTSCHEIN: Fehler {type(e).__name__}")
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

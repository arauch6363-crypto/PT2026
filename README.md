# PT2026 – Siegwetten auf französische Galopp-Flachrennen

PT2026 sammelt alle französischen Galopp-Flachrennen. Aus diesen Daten entstehen jeden Tag drei Dinge:
- eine **Rennkarte** mit eigenem Modell (Power, faire Quote, Value),
- **Siegwetten zum Festkurs** (Claude-Durchgang und Wett-Agent),
- ein **Dashboard**, das alle Wetten nachrechnet.

Dazu kommt der **Toto-Schattenmodus**: Er zeichnet den Verlauf der PMU-Siegquote vor dem Start auf und prüft im
Vorwärtstest, ob ein eigenes Toto-Modell die Auswahl verbessert.

* **Code**: dieses Repository (öffentlich). Die VM holt sich bei jedem Start den Stand von `main`.
* **Daten**: Google Drive, Ordner `PT_tracking`. Die VM bindet ihn über rclone ein; Colab und die Claude-Aufgaben
  lesen ihn direkt.
* **Betrieb**: Den Tag fährt eine VM in der Google Cloud (`vm/`), ohne Colab. Das Notebook
  `tracking_workflow.ipynb` ist nur noch der Rückfall und der Ort für das Modelltraining.

## Ein Tag auf der VM

Grundlage ist der Lauf, wie er derzeit auf der VM läuft: `vm/lauf.sh` → `taeglich.py` → `tagesablauf.py`. Alle
Zeiten sind französische Zeit (Europe/Paris). Die Einrichtung steht in [vm/README.md](vm/README.md).

```
06:45  Cloud Scheduler startet die VM (Job pt2026-morgen)
       └─ vm/lauf.sh: git pull · Drive einbinden (rclone) · Drive-Cache vorladen · taeglich.py
          ├─ 1  Ergebnisse der Vortage holen           tagesablauf.ergebnisse_holen
          ├─ 2  Value-Dashboard bauen                   value_bets.start (+ Toto-Teil)
          ├─ 3  Toto-Training, falls fällig (montags)   toto_modell.trainieren, höchstens 10 min
          └─ Leerlauf > 60 min bis zur Karte? → Weck-Job stellen, Drive-Uploads abwarten, VM aus
T−100  VM wird geweckt (Job pt2026-wecken), lauf.sh setzt fort (Karte noch nicht da)
T−90   4  Rennkarte bauen (T = erstes Rennen des Tages)   racecard.run, ohne Festkurse
          └─ Boden nur angenommen? kurz vor den Festkursen France Galop erneut fragen, Karte ggf. neu bauen
je Veranstaltung ab ihrem ersten Rennen − 50 min:
       5  Festkurse holen (Wettstar)                    racecard.festkurse_aktualisieren
          alle 10 min bis zum ersten Start, danach alle 30 min, bis alle Rennen Festkurse haben
          └─ neue Festkurse → Claude-Aufgabe „Racecard-Durchgang“ per API-Trigger
                └─ Durchgang je Rennen → durchgang_JJJJMMTT_HHMM.json in Drive
                   → Wett-Agent setzt NAP/BET/MODELL bei Wettstar → markierte Karte im Artefakt „Racecard heute“
je Rennen 60, 30, 15, 5 und 2 min vor dem Start:
       6  Toto-Quote erfassen                           toto.Erfassung; nach der 2-min-Abfrage Schattenzeilen
letztes Rennen + 5 min: Tag fertig → VM aus (bei Lücken > 60 min zwischendurch ebenfalls Pause)
```

### Die Schritte im Einzelnen

1. **Ergebnisse holen** (`tagesablauf.ergebnisse_holen`, einmal am Tag, nur im ersten Lauf). Das Notebook (Abschnitt 2)
   macht dasselbe und benutzt dieselbe Stand-Datei `notebook_stand.json`. Was zuerst läuft, holt; das andere
   überspringt.
   - **Tracking** (`pipeline.run`): PMU-Programm der offenen Tage → `pmu_races`/`pmu_runners`, frühere Läufe
     (`pmu_laeufe_extern`), PMU-Prognosen (`pmu_prognosen`), Tracking-PDFs von France Galop → `tracking_*`.
   - **PMU-Basis** (`pmu_basis.run`): Siegerzeiten, Kommentare, Dividenden (`pmu_dividends`).
   - **Standardzeiten** (`standardzeiten.run`, nur neu rechnen).

   Gehen die Ergebnisse schief, wird kein Stand vermerkt. Der Tag läuft weiter, der nächste Lauf holt erneut.
2. **Value-Dashboard** (`value_bets.start`) → `racecards/value_dashboard.html`. Es rechnet alle Renntage seit dem
   18.10.2026 neu: Tipp-Strategie, Claude-Tipps, Kombiwetten und den Toto-Schattenmodus (Strategien A–F). Ein Fehler
   hier hält den Tag nicht auf.
3. **Toto-Training** (`toto_modell`). Das erste Training läuft 7 Tage nach der ersten Toto-Datei, danach jeden Montag,
   höchstens 10 min lang.
   - Liegt bis zur Karte zu wenig Zeit, läuft es nach der Karte, sonst am Tagesende.
   - Eine neue Version (`toto/modelle/vN`) gilt ab dem nächsten Rennen. Schlägt das Training fehl, bleibt die alte
     Version aktiv.
4. **Rennkarte** (`racecard.run`) 90 min vor dem ersten Rennen, noch ohne Festkurse und ohne Übersetzung.
   - Ergebnis: `racecards/racecard_JJJJMMTT.html` und die Kartendaten `racecard_JJJJMMTT_daten.json.gz`.
   - Den Boden holt die Karte selbst, nacheinander aus PMU, `boden_manuell.json` und France Galop.
   - Hatte eine Gras-Bahn nur die Annahme und meldet France Galop später einen Boden, wird die Karte vor den ersten
     Festkursen einmal neu gebaut.
   - PMU-Fehler: 4 Versuche, je 3 min Abstand.
5. **Festkurse je Veranstaltung** (Reunion) über `racecard.festkurse_aktualisieren` (Wettstar, Playwright).
   - Abgefragt wird ab 50 min vor dem ersten Rennen der Veranstaltung: alle 10 min bis zu ihrem ersten Start, danach
     alle 30 min. Geholt werden nur Rennen ohne Festkurs.
   - Eine Veranstaltung ohne einen einzigen Festkurs gilt nach 2 Abfragen als reine Toto-Veranstaltung und wird
     nicht mehr gefragt (`racecards/.fk_aufgegeben_JJJJMMTT.json`).
   - Jede Abfrage mit neuen Festkursen schreibt Karte und Kartendaten neu, samt Modell-Tipps (`vb.tipps_setzen`) und
     den Urteilen aller Durchgänge des Tages.
   - Danach startet sie die **Claude-Aufgabe „Racecard-Durchgang“**
     (`tagesablauf.durchgang_nach_festkursen`, Merker `racecards/.durchgang_ausgeloest_JJJJMMTT.json`). Übergeben
     werden nur Rennen mit neuen Festkursen, die noch nicht gestartet sind.
   - Die Aufgabe ([claude_projekt/aufgabe_durchgang.md](claude_projekt/aufgabe_durchgang.md)) arbeitet je offenem
     Rennen mit einem Subagenten und dem Skill `rennkarten-durchgang-neu`. Rennen mit Wette prüft ein zweiter
     Subagent.
   - Die Aufgabe legt `racecards/durchgang_JJJJMMTT_HHMM.json` in Drive ab und veröffentlicht die markierte Karte im
     Artefakt „Racecard heute“.
   - Den **Wett-Agenten** startet die VM (`wett_ausloesen.py`, seit 18.12.2026; vorher die Aufgabe selbst): Sie wartet
     im Hintergrund auf die neue Durchgang-Datei und ruft `agent_wettstar/ausloesen.py` auf (NAP 10 €, BET und MODELL
     je 5 €, als Sieg-Festkurs bei Wettstar). Merker `racecards/.wett_ausgeloest_JJJJMMTT.json`. Vor einer Pause oder
     dem Ende wartet die VM auf ausstehende Durchgänge (höchstens 25 min); Durchgänge aus der Zeit, in der die VM aus
     war, gibt der nächste Lauf weiter. Grund: Aus Claude-Code-Cloud-Sitzungen blockiert Anthropic API-Aufrufe mit
     einem Console-Key (403 „Access restricted by network policy“).
6. **Toto-Erfassung** (`toto.py`, an, außer `PT2026_TOTO=0`): je Rennen der Karte (ohne Araber und reine
   Toto-Veranstaltungen) die PMU-Siegquote aller Starter 60, 30, 15, 5 und 2 min vor dem Start →
   `toto/toto_JJJJMMTT.csv`.
   - Verpasste Fenster (3 min Toleranz) werden nicht nachgeholt.
   - Nach der 2-min-Abfrage schreibt `toto_schatten` die Schattenzeilen der aktiven Modellversion nach
     `toto/schatten/schatten_JJJJMMTT.csv`: Markt-Siegchance, Endquote-Prognose, Toto-Value, Kandidat.
   - Die Festkurs-Abfrage hat Vorrang, die Toto-Abfragen laufen in den Wartezeiten.

### Pausen: Die Maschine läuft nur, wenn etwas zu tun ist

Mit `PT2026_PAUSEN=1` (in `~/.pt2026.env`) prüft `tagesablauf.morgen` vor jedem Warten, wie lange es bis zum nächsten
Schritt ist. Das kann die Karte, die Festkurse einer späteren Veranstaltung oder eine Toto-Abfrage sein.

- **Mehr als 60 min Leerlauf:** `taeglich.wecken_planen` stellt den Cloud-Scheduler-Job `pt2026-wecken` auf 10 min
  vor diesen Schritt, und der Lauf endet mit „Pause bis …“. `vm/lauf.sh` wartet dann die Drive-Uploads ab (höchstens
  10 min), hängt Drive aus und fährt die Maschine herunter.
- **Wecken:** Beim nächsten Hochfahren beginnt `lauf.sh` von vorn. `taeglich.py` erkennt am Stand
  `logs/.tag_JJJJMMTT.json`, dass Ergebnisse und Dashboard erledigt sind. Liegen die Kartendaten des Tages schon in
  Drive, baut es die Karte nicht neu und setzt bei den Festkursen bzw. der Toto-Erfassung fort.
- **Wecken nicht planbar:** Klappt das Stellen des Weck-Jobs nicht, meldet der Lauf „Wecken nicht geplant“ und
  wartet mit laufender Maschine.

### Zustand, Protokoll, Meldungen

| Datei (in `PT_tracking`) | Wozu |
|---|---|
| `logs/taeglich_JJJJMMTT.log` | Protokoll des Tages (jede Zeile sofort, auch in Drive lesbar) |
| `logs/.tag_JJJJMMTT.json` | Ergebnisse und Dashboard heute erledigt (Fortsetzung nach Pause) |
| `notebook_stand.json` | Ergebnisse heute geholt (gemeinsam mit dem Notebook) |
| `racecards/.fk_aufgegeben_JJJJMMTT.json` | Veranstaltungen ohne Festkurse, nicht mehr abfragen |
| `racecards/.durchgang_ausgeloest_JJJJMMTT.json` | Rennen, die schon einem Durchgang übergeben wurden |

**Push-Nachrichten** über ntfy (`NTFY_TOPIC`):
- Start, Kartenbau und Beginn der Festkurs-Abfrage kommen leise.
- Normal kommen: Karte gebaut, Festkurse da, Boden nur angenommen, Pause bis …, Toto-Training, Ende.
- Mit hoher Priorität kommen Fehler: „fehlgeschlagen“ und „nicht gebaut“.

**Konfiguration** in `~/.pt2026.env` auf der VM (nur für den Nutzer lesbar, nie ins Repo):

| Variable | Bedeutung |
|---|---|
| `PT2026_PAUSEN=1` | Maschine bei Leerlauf aus (Cloud Scheduler weckt) |
| `NTFY_TOPIC` | Thema für Push-Nachrichten (optional) |
| `DURCHGANG_TOKEN`, `DURCHGANG_ID` | Schlüssel und `trig_…` des API-Triggers „Racecard-Durchgang“; ohne: nur Meldung |
| `PT2026_TOTO=0` | Toto-Erfassung und Toto-Teil des Dashboards aus |
| `PT2026_WECKJOB`, `PT2026_REGION` | anderer Weck-Job bzw. andere Region (Vorgabe `pt2026-wecken`, `europe-west3`) |

### Bedienen

```bash
gcloud compute ssh pt2026 --zone europe-west3-b
touch ~/.nicht_abschalten            # zum Arbeiten: nach dem Lauf NICHT herunterfahren (danach wieder löschen)
systemctl --user start pt2026        # einen Lauf von Hand starten
journalctl --user -u pt2026 -f       # Ausgabe live
cd ~/pt2026 && ~/venv/bin/python taeglich.py --base ~/drive/PT_tracking --nur-ergebnisse   # nur Ergebnisse
~/venv/bin/python taeglich.py --base ~/drive/PT_tracking --ohne-ergebnisse                  # nur Dashboard/Karte/Festkurse
~/venv/bin/python taeglich.py --base ~/drive/PT_tracking --erzwingen                        # Ergebnisse erneut holen
```

Von Hand geht auch: `racecard.festkurse_aktualisieren(BASE)`, um Festkurse sofort zu holen; das löst ebenfalls den
Durchgang aus (`durchgang=False`: ohne). `value_bets.start(BASE)` baut das Dashboard neu.

**Wichtig:** Colab-Automatik (`MODUS = 'automatik'` im Notebook) und VM nie am selben Tag laufen lassen, sonst bauen
beide die Karte.

## Außerhalb des Tageslaufs

| Was | Wann / wie |
|---|---|
| **Ergebnisanalyse** eines Renntags (Durchgänge gegen den Einlauf, Vorschläge für den Skill) | Claude-Aufgabe, von Hand gestartet: [claude_projekt/aufgabe_ergebnisanalyse.md](claude_projekt/aufgabe_ergebnisanalyse.md), Skill `ergebnis-analyse`, `ergebnis_analyse.py`, Seite `ergebnisanalyse_seite.html` (ADR 0003) |
| **Durchsicht** der Claude-Urteile durch den Nutzer | Claude-Code-Sitzung im Repo: [claude_projekt/aufgabe_durchsicht.md](claude_projekt/aufgabe_durchsicht.md) |
| **Testsatz** des Skills (Urteile gegen die des Nutzers) | `testsatz.py`, [claude_projekt/aufgabe_testsatz.md](claude_projekt/aufgabe_testsatz.md) (ADR 0002) |
| **Merkzettel** (Pferd für die nächsten 3 Starts vormerken) | `merkzettel.json` im Repo, Skill `merkzettel`; die Karte zeigt die Einträge |
| **Wettregel** (Modell-Tipps, Einsatz, Toto-Schwellen) | `wettregel.json` mit Datum je Fassung, gelesen von `wettregel.py` (Karte, Wett-Agent, Dashboard) |
| **Power- und Value-Modell** neu trainieren | in Colab: `power_modell.trainieren(BASE)`, danach `trainieren_wert(BASE)` und `einlauf.aus_historie(BASE)` (siehe unten) |
| **Auswertungen** | `tipp_auswertung`, `regel_backtest`, `hypothesen_backtest`, `kombi.rueckrechnung`, `morgenquote_abgleich` (siehe unten) |

Entscheidungen stehen als ADR in [docs/adr/](docs/adr/), Begriffe in [GLOSSARY.md](GLOSSARY.md), Merkmale des
Power-Modells in [MERKMALE.md](MERKMALE.md), der Toto-Plan in
[docs/umsetzungsplan_toto_2026-12-02.md](docs/umsetzungsplan_toto_2026-12-02.md).

## Daten in Drive (`PT_tracking`)

```
PT_tracking/
  parquet/<tabelle>/<JJJJMMTT>.parquet
        pmu_races, pmu_runners, pmu_dividends,   Rennen, Starter (Endquote, Einlauf), Dividenden
        pmu_laeufe_extern, pmu_prognosen,        frühere Läufe außerhalb des Programms, PMU-Prognose
        tracking_status,                         eine Zeile je gelaufenem Flachrennen (mit/ohne Tracking)
        tracking_races, _runners, _sections, _leader, _obstacles, fehler
  racecards/
        racecard_JJJJMMTT.html                   Rennkarte (eigenständige HTML)
        racecard_JJJJMMTT_daten.json.gz          Kartendaten (Grundlage für Durchgang, Dashboard, Toto)
        durchgang_JJJJMMTT_HHMM.json             Ergebnis eines Claude-Durchgangs
        value_dashboard.html                     Dashboard (bei jedem Lauf überschrieben)
  toto/toto_JJJJMMTT.csv                         Toto-Quotenverlauf je Starter
  toto/schatten/schatten_JJJJMMTT.csv            Schattenzeilen (Toto-Modell, Vorwärtstest)
  toto/modelle/                                  Versionen v1, v2 … der Toto-Modelle
  modelle/                                       Power-, Value-, Einlauf-Modell, Merkmal-Zwischenspeicher
  standardzeiten/                                Standardzeiten, Going Allowances
  auswertung/                                    Protokolle und Berichte (value_protokoll.csv, tipps_protokoll …)
  auswertung/wett_chance/wett_chance_JJJJMMTT.csv  Schattenversion der Wett-Chance je Starter
  logs/                                          Tagesprotokolle, Stand je Tag
  pdfs/  track_codes.csv  fortschritt.json       Tracking-PDFs, gelernte Bahncodes, erledigte Tage
```

`race_id` (z. B. `20260919R3C5` = Datum, Reunion, Course) ist in allen Tabellen und Dateien gleich.

## Module

| Rolle | Dateien |
|---|---|
| Tagesablauf | `vm/lauf.sh`, `taeglich.py` (Lauf, Protokoll, ntfy, Wecken), `tagesablauf.py` (Ergebnisse, Karte, Festkurse, Toto, Pausen) |
| Daten holen | `pmu.py`, `pipeline.py`, `pmu_basis.py`, `prognose_basis.py`, `france_galop.py`, `parse_tracking.py`, `standardzeiten.py`, `boden_fg.py`, `wettstar.py` |
| Kennzahlen | `rtr_arr.py`, `tempo_delta.py`, `timeform_ratings.py`, `speedfig.py`, `kommentare.py`, `bahn_orte.py`, `bahn_profil.py` |
| Modelle | `power_modell.py` (Power, Value, faire Quote), `einlauf.py` (Platz/Einlauf), `kombi.py` (Kombiwetten) |
| Rennkarte | `racecard.py`, `racecard_template.html`, `karte.py` (Kartenspeicher), `uebersetzen.py`, `vollblut.py`, `claude_export.py` |
| Wetten | `wettregel.py` + `wettregel.json`, `durchgang.py`, `agent_wettstar/` (Wett-Agent), `wett_chance.py` (Schattenversion), `.claude/skills/rennkarten-durchgang-neu/` |
| Toto | `toto.py` (Erfassung), `toto_schatten.py` (Schattenzeilen), `toto_modell.py` (Training), `toto_dashboard.py` |
| Dashboard | `value_bets.py`, `value_dashboard_template.html` |
| Auswertung | `tagesergebnis.py`, `ergebnis_analyse.py`, `testsatz.py`, `tipp_auswertung.py`, `regel_backtest.py`, `hypothesen_backtest.py`, `morgenquote_abgleich.py` |

Tests: `python -m pytest -q tests` (ohne Internet; Node für die Rechnungen der Seiten). Selbsttest der Pipeline:
`python selftest.py`.

---

# Referenz

Die folgenden Abschnitte beschreiben die Bausteine im Detail.

## Datenbasis: PMU-Programm und Tracking

```
PMU-Programm  ──►  französische Flachrennen, die schon gelaufen sind
                   (Trab, Hindernis, Ausland und abgesagte Rennen fallen raus)
      │
      ├──►  Rennen + Starter je Rennen            →  pmu_races / pmu_runners
      │
      ├──►  je Rennen: frühere Läufe der Starter  →  pmu_laeufe_extern
      │     (performances-detaillees, auch PMH-Provinzrennen und Ausland)
      │
      └──►  je Rennen: gibt es ein Tracking-PDF?  →  tracking_status
                       ja  →  PDF auswerten       →  tracking_races / _runners /
                                                     _sections / _leader
```

Das PMU-Programm ist die Grundgesamtheit: jedes gelaufene Flachrennen bekommt
eine Zeile in `tracking_status` – mit oder ohne Tracking. So lässt sich jederzeit
beantworten, wie vollständig die Tracking-Abdeckung ist.

### Warum der Aufwand bei den Bahnen?

Tracking ist eine Eigenschaft von **Renntag und Rennen**, nicht von der Bahn:

* Eine Bahn kann heute Tracking haben und am nächsten Renntag nicht. Deshalb
  wird nirgends gespeichert „Bahn X hat kein Tracking“. Jedes Rennen wird
  einzeln geprüft, und jeder Renntag von Neuem.
* Eine Bahn trägt oft Flach- **und** Hindernisrennen am selben Tag aus. Ein
  fehlendes PDF für ein Rennen sagt deshalb nichts über die übrigen Rennen
  desselben Tages aus.
* Schlüssel der Codetabelle ist der **PMU-Bahncode**, nicht der Name: das Programm
  nennt dieselbe Bahn je nach Feld `HIPPODROME DE TOULOUSE LA CEPIERE` oder
  `LA CEPIERE`. Namen werden zusätzlich vereinheitlicht (`pmu.norm`, entfernt auch
  den Vorsatz „Hippodrome de"), und ohne PMU-Code wird nur bei exaktem Namen
  zugeordnet – `DEAUVILLE CLAIREFONTAINE` ist eine andere Bahn als `DEAUVILLE`.
* **Der France-Galop-Code ist der PMU-Bahncode.** In allen bisher bestätigten
  Fällen gilt das ohne Ausnahme – auch dort, wo er sich aus dem Namen nicht
  ableiten lässt: `NANTES` = `PET` (Le Petit Port), `SAINT MALO` = `S-M`,
  `TOULOUSE LA CEPIERE` = `CEP`. Er wird deshalb unverändert übernommen,
  einschließlich Sonderzeichen, und an **jedem** Renntag neu probiert.
* Nur wenn der PMU-Code nichts liefert, werden Kandidaten aus dem Namen
  geraten. Ein geratener Treffer zählt aber nur, wenn der Bahnname im PDF-Kopf
  dazu passt – sonst würde `CHATEAUBRIANT` den Code `CHA` von `CHANTILLY` erben.
  Nur dieses Raten unterliegt einer Sperre (`ERSTE_VERSUCHE`,
  `WIEDER_NACH_TAGEN`); der PMU-Code selbst wird nie ausgesetzt.
* France Galop veröffentlicht PDFs teils verspätet. Renntage der letzten
  `nachzuegler_tage` Tage werden bei jedem Lauf erneut nach den noch fehlenden
  PDFs gefragt.
* Wird ein Bahncode erst später gefunden, haben früher verarbeitete Tage Lücken.
  Jeder Lauf prüft deshalb am Ende, für welche erledigten Tage inzwischen ein
  passender Code bekannt ist, und trägt diese Tage nach.
### Pipeline ohne Colab

```bash
pip install -r requirements.txt
python -c "
from pathlib import Path
import pipeline as tp
base = Path('daten')
tp.run('2022-01-01', base=base, pdf_dir=base/'pdfs', max_tage=5)
"
```
## Tipp-Auswertung (Skill gegen die Ergebnisse)

Die Ausgabe von Claude je Renntag (Markdown mit dem Protokoll-Block ```json {"tipps": [...]}``` am Ende, Skill C2) in
`<BASE>/tipps/` legen; ältere Dateien ohne Block werden aus den Tabellen gelesen (ohne Angle-Typen).

```python
import tipp_auswertung as ta
erg = ta.run(BASE)        # Notebook Abschnitt 4
```

Verbindet die Tipps mit Einlauf und Endquote (`pmu_runners`), Sieg-Dividende (`pmu_dividends`) und Prognose-Chance
(`racecards/racecard_JJJJMMTT_claude.json`); das Ergebnis eines Renntags liegt ab dem Folgetag vor. Laufendes Protokoll
`auswertung/tipps_protokoll.parquet` (+ .csv). Bericht: Log-Loss/Brier Claude gegen Prognose, Siege/Plätze gegen die
Erwartung je Stufe, je Angle-Typ (Kandidat/Abwertung), je Prognose-Rang und Rennart, Wett-Ergebnis der Kandidaten
(alle bzw. nur bei Endquote ≥ Mindestquote). Je Tipp stehen `fk` (genommener Festkurs) und `value` (= p × fk − 1)
zunächst auf `null`; nach der Analyse in der Tipp-Datei nachgetragen, wertet der Bericht die Kandidaten zusätzlich zum
Festkurs (Festkurs ≥ Mindestquote bzw. value > 0). Skill-Änderungen erst, wenn ein Muster über rund 100 Kandidaten hält
oder der Regel-Backtest es bestätigt.

## Hypothesen-Backtest

```python
import hypothesen_backtest as hb
erg = hb.run(BASE)        # oder hb.run(BASE, hist=hist)
erg = hb.run(BASE, hist=hist, nur="H7")   # nur einzelne Hypothesen, auch nur=["H2", "H7"]
```

Je Hypothese A/E-Gruppen gegen die Endquote und ein bedingtes Logit je Rennen (P(Sieg) ∝ exp(β·ln p_mkt + γ·x)): γ > 0
= zu wenig gewettet. H1 Rennverlauf gegen das Pferd (≤ 60 Tage, Tracking, nicht ausgeritten; abgestuft gegen Pech im
Kommentar), H2 Überreaktion auf das Vorrennen (Marktchance, geschlagene Favoriten, Überraschungssieger; zusammen mit H1),
H3 Handicap-Erhöhung nach Sieg (Stufen 0–1,5/2–3,5/≥ 4; ARR des Siegrennens gegen neue Marke, Dreijährige), H4 Führende ×
erwartetes Tempo × Frontvorteil der Bahn, H5 Presse-Konsens nur vorwärts aus `racecards/*_claude.json`, H6
Duell-Rangfolge (`hb.duell_merkmale`: für jedes Testrennen wie auf der Race Card aus den Läufen davor nachgerechnet –
Duell-Wert in Längen, Rang 1, letzter Rang; nur Rennen mit ≥ 3 verbundenen Pferden; dauert einige Minuten), H7 Form
gegen die Quotenerwartung früherer Rennen (`hb.markt_erwartung`): Variante B z-Wert = (Pos+ − E[Pos+]) / SD[Pos+] und
Variante C Perzentil unter dem Markt, je Zelle Marktchance (20 Quantilklassen) × Feldgröße auf der ersten Hälfte
geschätzt; geprüft der Vorlauf in z-Klassen (gesamt und je Niveau Favorit/Mitte/Außenseiter), U-Form (z², |Perzentil|),
letzte 5 (Ø, plus/minus, Streuung) und zeitgewichtet (0,5^(Tage ÷ 90)) gegen die bisherige lineare Fassung
(Quotenrang). Die Quote des Tages ist nur Maßstab, nie Merkmal. H8 Jockey kennt das Pferd (`hb.h8_merkmale`):
Stammreiter nach Zahl gemeinsamer Ritte, neuer Reiter, Rückkehr eines früheren Reiters (mit/ohne Sieg auf dem Pferd),
Bilanz des Paars als Ø z-Wert gegen den Markt (H7) und gegen die Läufe mit anderen Jockeys. H1/H4/H6/H7/H8
im Testteil (Norm, Pace-Kalibrierung, Bias auf der ersten Hälfte gelernt). CSV nach `auswertung/hypothesen_*_JJJJMMTT.csv`.

## Power-Modell (einmal trainieren)

Alle Merkmale mit kurzer Definition: [MERKMALE.md](MERKMALE.md).

```python
import power_modell as pm
erg = pm.trainieren(BASE)   # ~1 h: Merkmale über die ganze Historie, Prüfung, Modell nach BASE/modelle/
erg = pm.trainieren(BASE, ab="2024-01-01")   # schnell: Merkmale aus BASE/modelle/merkmale.parquet, nur ab Datum lernen
```

**Eine Neuerung prüfen** (#368, [ADR 0005](docs/adr/0005-neuerungen-am-power-modell-ein-testlauf.md)): Der Vergleichslauf lernt das Bezugsmodell (alle Merkmale der
Version 24, Regression und „top3“ mit 31 Blättern, 5 Seeds, ohne CatBoost) einmal ohne und einmal mit genau einer Neuerung
und vergleicht den Log-Loss der Siegchance gepaart je Rennen. Zuerst auf der Validierung: Ist die Differenz dort nicht < 0,
lautet das Urteil „verwerfen“ und der Testlauf entfällt. Sonst folgt – nachdem dieses Ergebnis abgelegt und gepostet (ohne Token: gedruckt) ist – der
Testlauf mit eigenem Kommentar: z ≤ −2,7 übernehmen, bis −1,6 unklar, sonst verwerfen.

```python
from google.colab import userdata
pm.neuerungen_testen(BASE, neuerung="keine", bis="2026-12-20", issue=368, token=userdata.get("GH_Token"))
pm.neuerungen_testen(BASE, neuerung="keine", seeds=1, bis="2026-12-20", issue=368, token=userdata.get("GH_Token"))   # Probelauf
```

`neuerung` ist ein Name aus `neuerungen.NEUERUNGEN`; dort meldet ein Ticket seine Merkmalsgruppe (Präfixe) oder
Trainingseinstellung an, derzeit „Jockey und Trainer“ (Können bei gleichem Pferd, #383). „keine“ vergleicht das Bezugsmodell mit sich selbst (Differenz 0, keine Hürde, kein Urteil). `bis` ist der letzte
Renntag, der irgendwo einfließt. Weniger als 5 Seeds oder andere Einstellungen (`einstellungen={"runden": 200}`,
`{"ab": "2025-06-01"}`) machen den Aufruf zum **Probelauf, der nicht zählt**: Er zeigt nur Werte der Validierung. Jedes
Ergebnis liegt in `auswertung/modelltests/` und geht als Kommentar ins Issue. Dafür braucht `GH_Token` zusätzlich
„Issues: Read and write“, sonst wird der Text gedruckt. Ein Modell wird nicht gespeichert, `modelle/` bleibt unberührt.

Die Merkmale für Testläufe liegen je Enddatum in `auswertung/modelltests/merkmale_<bis>/`, gemeinsam mit `vorgriff_messen`.
Neu gebaut werden sie (etwa 30 min), wenn sich die Rohdaten bis zum Enddatum oder der Code der Merkmal-Berechnung ändern;
die Ausgabe nennt den Grund. Änderungen an Training, Vergleich oder Ausgabe zählen nicht (`code_kennung.py`).

Merkmale, die Tag für Tag aus der Historie entstehen (Rating, Jockey-Können …), kommen als Gruppe in
`historie_merkmale.GRUPPEN` und werden mit `Neuerung(historie=("name",))` angemeldet. Sie werden nach dem Zwischenspeicher
ergänzt, er bleibt also gültig. Eine Gruppe kann Einstellungen auf dem Lern-Abschnitt schätzen und Merkmale zusätzlich
relativ zum Feld einbringen (`_rk`, `_dz`). Beides steht unter `historie` in der Meta-Datei des Modells; die Karte rechnet
nur die dort genannten Gruppen, mit genau diesen Einstellungen.

**Vorgriff in TR und ARR messen** (#369): Beide Ratings werden in der Historie mit späteren Rennen gerechnet. Der Aufruf
zeigt, wie viel schlechter das Bezugsmodell auf den Testtagen ist, wenn sie nur Daten bis zum Vortag enthalten:

```python
from google.colab import userdata
pm.vorgriff_messen(BASE, bis="2026-12-20", issue=369, token=userdata.get("GH_Token"))   # jeder dritte Testtag
# Urteil „unklar“: denselben Aufruf mit alle_tage=True, fertige Tage werden übernommen
```

`bis` ist der letzte Renntag, der irgendwo einfließt. Nach jedem Testtag steht ein Zwischenstand in Drive; nach einem Abbruch
macht derselbe Befehl dort weiter. Er gilt nur für dasselbe Enddatum, dieselben Einstellungen, Rohdaten und denselben Code.
Festgehalten wird das Ergebnis wie beim Vergleichslauf; Modell und Zwischenspeicher der Karte (`modelle/`) bleiben unberührt.

Abhängige Variable: Pos = (Starter − Platz) / (Starter − 1), nicht im Ziel = 0 (dieselbe Größe wie in Pos+, dort als Index: 100 = Ø der Vergleichsläufe). Merkmale nur aus Läufen vor dem
Renntag (`pm.merkmale`, dieselbe Funktion für Training und Karte): Rennen (Typ in vier Gruppen – alles mit
„Handicap“ = Handicap, Claimer, Gruppe 1–3 und Listed = Blacktype, alles andere = Conditions, innerhalb trennt das
Preisgeld die Klasse –,
Altersgruppe 2yo/3yo/3yo+/4yo+, Starter, Distanz, Boden, Tempo-Szenario), Pferd (Jockey kennt das Pferd, Trainerwechsel in
den letzten 5 Starts, Alter, Geschlecht, €/Lauf 365 Tage, Gewicht, Rating, Tage, Starts gesamt und 365 Tage, letzter Lauf auf heutiger
Boden-/Distanzgruppe mit Pos und ARR, RTR/ARR/TR/ΔL600 A/ΔB200 A wie die
Kacheln, Duell-Rang, Startbox, Laufstil), Vorlieben (gewonnen/platziert auf Kurs, Distanz, Boden; beste Gruppe des
Pferdes), Trainer/Jockey/Besitzer/Züchter (Score aus A/E Platz, Pos, €/Lauf, 365 Tage), Vater/Muttervater
(Score, €/Lauf+, Valeur der 3-Jährigen, beste Distanz-/Bodengruppe) und die letzten drei Läufe (Renntyp, Klasse, Längen, Pos,
gleicher Boden/Distanz, ARR, TR, Finish-Index, ±800, Weg, Endquote, Quotenrang relativ und Marktchance (1/Quote, je
Rennen normiert), mit/gegen den Rennverlauf, Gegner-Score, Vergleich mit heutigen Gegnern). Wichtige Werte (Rating bereinigt, Gewicht, €/Lauf, RTR,
ARR, TR, letzter Pos/Längen/Marktchance, Trainer, Jockey, Besitzer, Duell, Vater) gehen zusätzlich relativ zum
heutigen Feld ein (`pm.feld_relativ`: Rang 0–1 und Abstand zum Feldschnitt). `art="alle"` (Vorgabe) prüft drei Ziele:
- **Regression** auf Pos+.
- **Rang** (LightGBM lambdarank, Rennen als Gruppe, Pos+ in 11 Stufen).
- **Vorn** (lambdarank nur über die Spitze: Pos+ ≥ 0,7 → 1, ≥ 0,8 → 2, ≥ 0,9 → 3, Sieg → 4, alles dahinter 0). Das
  Rauschen der hinteren Plätze (aufgegeben, geschont) zählt dabei nicht.

Gespeichert wird das Ziel mit dem kleinsten Log-Loss der Siegchance auf der Validierung. Je Art stehen im Bericht
Log-Loss, Power-z, Siegertreffer und Rangkorrelation; die Rangkorrelation über das ganze Feld ist nur Information,
weil sie die Reihenfolge hinten belohnt. `art="beide"` prüft nur Regression und Rang.

**Faire Siegchance ohne Marktquote (seit 10/2026).** Die Morgenquote ist ausgebaut: Die Karte sah um 10 Uhr einen
anderen Stand der PMU-Referenzquote als den später gespeicherten (Rückrechnung an der Karte vom 22.10.2026, im Schnitt
rund 50 % Abweichung) – Training und Karte ließen sich nicht gleich rechnen. Faire Siegchance = Power-Mischung
(Power × Power-sieg, siehe unten) × exp(κ × Value) (`pm.trainieren_wert`), dazu die Kommentar-Schicht, sobald sie
übernommen ist. Die Karte zeigt nur diese eine faire Quote; `power.sieg_blind` = ohne Value. Ein früheres
Kombi-Modell `modelle/power_morgen.txt` wird beim nächsten Speichern gelöscht.
**Rennverlauf und Startbox (Merkmale Version 16):**
- `verlauf5_gegen` / `verlauf5_mit`: Anteil der letzten fünf Läufe gegen bzw. mit dem Rennverlauf.
- `form5_pos_gegen` / `form5_pos_mit`: Ø Pos+ nur aus diesen Läufen.
- `formz_pos_vb`: zeitgewichtete Form, um den Verlauf bereinigt. Gegen den Verlauf gibt es einen Zuschlag, mit dem
  Verlauf einen Abzug, jeweils Ø Pos+ aller Läufe minus Ø Pos+ der Klasse, laufend nur aus früheren Tagen
  (`_verlauf_korrektur`).
- Der Rennverlauf selbst ist zeitlich sauber (`pm.verlauf_zeitlich`): Norm je Bahn/Distanz und die Grenzen
  „vorne/hinten begünstigt“ kommen nur aus Rennen vor dem jeweiligen Renntag. Vorher kamen sie im Training aus der
  ganzen Historie, also auch aus späteren Rennen.
- `box_dev`: Ø Pos+ aus der Startbox auf derselben Bahnkonfiguration, zur Feldmitte hin geschrumpft
  ((Σ Pos+ + 30 × 0,5) ÷ (n + 30) − 0,5); bei wenigen Läufen ≈ 0.

**Trainer- und Besitzerwechsel (Merkmale Version 17):**
- `laeufe_seit_trainerwechsel` (0 = heute erster Start beim neuen Trainer, bis 10) und `tage_seit_trainerwechsel`
  (seit dem letzten Lauf beim vorigen Trainer, bis 730); leer ohne Wechsel in der bekannten Historie.
- `trainer_sprung`: Score des heutigen minus Score des vorigen Trainers, beide zum Stand vor dem Renntag.
- `form_neuer_trainer` / `form_neuer_trainer_n`: Ø Pos+ und Zahl der Läufe beim heutigen Trainer seit dem Wechsel.
- Besitzer genauso: `chg_owner`, `laeufe_seit_besitzerwechsel`, `tage_seit_besitzerwechsel`, `besitzer_sprung`;
  dazu `besitzer_ohne_trainer` (Besitzer neu, Trainer gleich – oft ein Verkauf im Stall).

**Pausen (Merkmale Version 18):** `starts_nach_pause60` und `starts_nach_pause180` zählen die Starts seit der letzten
Pause von mindestens 60 bzw. 180 Tagen (1 = heute erster Start danach, bis 10); mit jeder neuen Pause beginnt die
Zählung neu, 0 = keine solche Pause in der bekannten Historie, leer bei Debütanten. `letzte_pause_tage`: Länge der
≥ 60-Tage-Pause, mit der die heutige Serie begann. Ersetzt das frühere `seit_pause`.

**Merkmale Version 19** (Definitionen in [MERKMALE.md](MERKMALE.md)):
- **Gewicht = getragenes Gewicht:** PMU `poidsConditionMonte` (mit Erlaubnis des Reiters), sonst `handicapPoids`;
  `racecard.gewicht_getragen` korrigiert ältere Tagesdateien über die p_-Spalten. Damit ändern sich auch ARR/RTR
  leicht.
- Neue Merkmale:
  - `gew_erlaubnis`, `hcp_spielraum` (Rating − bester ARR 365) und `arr_neue_best` (letzter ARR − bester davor)
  - `feld_anteil_maennlich` und `stute_gegen_hengste`
  - `jockey_ritte_meeting` und `trainer_starter_meeting`
  - `stall_im_rennen` und `stall_erster`
  - `trainer_reise_km` (Heimatbahn → heutige Bahn, Lagen in `bahn_orte.py`)
  - `box_stil_dev` (Box × Laufstil)
  - `going_pref` sowie `sire_going_pref` / `dam_sire_going_pref` (Penetrometer)
  - Tracking: `f1…f3_stride_rel`, `f1…f3_stride_change` und `f1_vmax_rel`
- **Tracking-Wert:** ein Teilmodell nur aus den Tracking-Merkmalen sagt den Platzanteil voraus (je Quartal aus den
  früheren Quartalen gelernt, ohne Blick in die Zukunft) und geht als `trk_wert` (dazu Rang/Abstand im Feld) ins
  Power- und Value-Modell; gespeichert als `modelle/power_modell_tracking.txt` bzw. `power_wert_tracking.txt`.
  Vorgabe aus (`tracking=False`): im Vergleich kein messbarer Gewinn; einschalten mit `tracking=True`.
- **Lern-Ziel „sieg“:** `pm.trainieren(BASE, art="sieg")` lernt die Siegchance direkt (Softmax je Rennen auf den
  Sieger). **Gepaarter Vergleich:** `pm.vergleich(bericht_a, bericht_b, ("A", "B"))` vergleicht zwei Läufe je
  Testrennen (Differenz, Standardfehler, z).
- **Power-Mischung:** `pm.trainieren` lernt zusätzlich ein Power-Modell „sieg“. Bestätigt der Likelihood-Quotienten-
  Test auf der Validierung die Mischung Power × Power-sieg, ist sie Power auf der Karte, Siegchance ohne Markt und
  Grundlage der fairen Quote (`modelle/power_sieg.txt`, Treiber in Power-Punkten). Abschalten mit
  `zweitmodell=False`.
- **Ensemble:** Power- und Sieg-Modell werden je 5-mal mit verschiedenen Seeds gelernt, die Vorhersage ist das Mittel
  (`seeds=5`; `seeds=1` wie früher). **Varianten des Sieg-Modells:** 63/31/15 Blätter und das Lern-Ziel „top3“ (lernt
  auch aus Platz 2 und 3) treten auf der Validierung gegeneinander an (`sieg_varianten`). Beides in
  [MERKMALE.md](MERKMALE.md), Abschnitt „Ensemble und Varianten“.
- **CatBoost in der Power-Mischung:** `pm.trainieren` lernt zusätzlich CatBoost (Platzanteil) und nimmt es als
  weitere Quelle in die Mischung, wenn der Likelihood-Quotienten-Test es bestätigt (`modelle/power_cat.cbm`). In Colab
  einmal `!pip install catboost`; ohne läuft alles wie bisher. Abschalten mit `catboost=False`.
- **Value in der fairen Quote:** `pm.trainieren_wert` prüft, ob der Value-Faktor die faire Quote verbessert
  (p_fair × exp(κ × Value), Bericht `value_in_fairer_quote`); übernommen nur nach Likelihood-Quotienten-Test. Immer erst
  `pm.trainieren`, dann `pm.trainieren_wert`; `speichern=False` zum Prüfen.
- **PMU-Prognosen:** `prognose_basis.nachholen_rueckwaerts(BASE)` holt (ab gestern zurück, bis 7 Renntage in Folge ohne Prognose); jeder neu verarbeitete Tag der Pipeline (`pipeline.run`) und jede Karte schreiben ihren Tag mit die Prognosen (cote probable, Tipps) in die
  Tabelle `pmu_prognosen`; jede Karte ergänzt ihren Tag. Die Prognose-Schicht wird beim Training geprüft und berichtet
  (Bericht `prognose_schicht (…)`), aber **nie in die faire Quote übernommen**, auch wenn der gepaarte Test sie belegt
  (`power_modell.PROGNOSE_ERLAUBT = False`; Entscheidung 29.11.2026). Sie läuft nur als **Schattenversion** mit: die
  Karte speichert die faire Siegchance mit Prognose-Schicht (`power.sieg_schatten`, nicht angezeigt), das
  Value-Dashboard vergleicht sie im Vorwärtstest („Faire Quote“: Karte / Karte nur an Tagen mit Schatten / Schatten).
- **Kommentare:** `kommentare.py` ordnet den PMU-Kommentar nach dem Rennen 17 Kategorien zu und liest die Lage im
  Feld als Zahl (0 Spitze … 1 Schluss); Gruppen des letzten Laufs, Laufstil und Pech aus den letzten 3 Läufen und das
  Tempoprofil des Feldes korrigieren die faire Siegchance (Korrekturschicht), sobald der gepaarte Test sie belegt
  (Bericht: `kommentar_schicht (…)`).
- **Abbruch wählbar:** `pm.trainieren(BASE, art="regression", abbruch="sieg")` bricht nach dem Log-Loss der Siegchance
  ab, `abbruch="ndcg"` nach NDCG@3 der Spitze. Vorgabe ist `"standard"` (quadratischer Fehler).

Zeitliche Aufteilung (`pm.aufteilung`, Power und Value gleich): das erste Jahr der Historie (`AUFWAERM_TAGE` = 365) dient
nur als Vorgeschichte für die Merkmale und wird nicht gelernt; die übrigen Renntage zeitlich 60/20/20 (`ANTEILE`):
lernen, validieren (Abbruch der Bäume, Modellwahl, Siegchance-a, Eichung k und Gold-Grenze des Value-Modells), testen
(nur Bericht – die Kennzahlen dort sind unberührt). Das gespeicherte Modell lernt danach auf allen Tagen nach dem
Aufwärmen mit derselben Baumzahl.
Prüfung je Rennart: Der Bericht zeigt auf den Testtagen je Renntyp (Handicap/Conditions/Claimer/Blacktype) und je Altersgruppe
die Rangkorrelation und Siegertreffer von Modell und Endquote (Power) bzw. A/E im untersten/obersten Fünftel und die
Gold-Rendite (Value). Segment-Modelle: `pm.trainieren(BASE, segmente="racetype")` bzw. `segmente="age_group"` (ebenso
`trainieren_wert`) lernen je Segment ein Zusatzmodell, das nur die Korrektur zum gemeinsamen Modell lernt (Ausgangswert
= dessen Vorhersage, kleine Bäume). Behalten wird es nur, wo es auf der Validierung hilft (Power: Rangkorrelation
+0,003, Value: Verlust −0,03 %); der Bericht zeigt je Segment gemeinsam gegen mit Segment-Modell auf Validierung und
Test. Gespeichert als `power_modell_seg_<segment>.txt` bzw. `power_wert_seg_<segment>.txt`; die Karte wendet sie an
(Treiber „Rennart-Korrektur“).
Erfahrung im Feld und Jahreszeit (aus dem Zwischenspeicher abgeleitet, kein Neubau nötig): Starts und Alter als Rang
und Abstand zum Feld, Anteil der Gegner, die älter sind bzw. mehr Starts haben, und der Tag im Jahr (`season_doy`).
Dazu: verdichtete Form der letzten 5 Läufe (Ø/bester Pos, Ø Längen, Ø ARR, Streuung der Pos, Anteil Spitzenläufe
Pos ≥ 0,75, Pos über Erwartung = Pos − (1 − damaliger Quotenrang relativ), Klasse und Preisgeld dieser Läufe gegen
heute), zeitgewichtete Form (bis 10 Läufe, Gewicht 0,5 ^ (Tage / 90): Pos und Pos über Erwartung zum Ausgangswert
geschrumpft wie mit einem Lauf von heute – ein einzelner Lauf zählt so etwa halb –, ARR ungeschrumpft; dazu `formz_n`
= Summe der Gewichte und die zeitgewichtete Klasse/Preisgeld der Läufe gegen heute, Version 10), Formtrend als
Steigung je Lauf über die letzten 6 (Pos, ARR, Längen, Pos über Erwartung; ab 3 Werten), Bestwert der letzten 3 gegen
die 5 davor, Ø Pos in gleicher oder höherer Klasse (Preisgeld); die wichtigsten davon auch relativ zum Feld. Die
damalige Quote früherer Rennen ist zum Renntag bekannt – die heutige Quote bleibt draußen. Wechsel zum letzten Lauf
(Gewicht, Distanz, Klasse = Ø Rating des Feldes, Preisgeld des Rennens, Jockey mit Score-Differenz, Trainer,
Scheuklappen erstmals/gewechselt) und die Klasse des heutigen Rennens (Preisgeld, Ø Rating des Feldes).
CGD (Merkmale-Version 9): Anzahl Siege / Plätze / erstmals auf Kurs, Bodengruppe und Distanzgruppe für heute und je
letztem Lauf (jeweils aus den Läufen davor), erstmals auf Kurs / Boden / Distanz / Belag. Abstammungs-Passung ohne
Blick in die Zukunft: je Monat ein Stand der Abstammungsprofile aus allen Läufen vor dem Monatsersten; damit die
Passung heute (gesamt, je Linie, je Skala, relativ zum Feld), je letztem Lauf (ohne Alter) und der Wechsel heute −
letzter Lauf. Kostet beim Bau der Merkmale einmalig etwa 10–20 min, auf der Karte etwa 25 s.
Außerdem: Stallform und Jockeyform über 30 Tage (`trainer_30_score`, `trainer_form` = 30 Tage − 365 Tage), Trainer in
Lagen (mit Debütanten, nach Pause ≥ 60 Tage, im heutigen Renntyp, auf dem Kurs, mit dem heutigen Jockey), Mutter
(Leistung der Geschwister ohne das Pferd selbst, wie Vater), Rating seit dem letzten Lauf und Abstand zur letzten
Sieg-/Platzmarke im Handicap, Bestform (bester ARR 365 Tage und auf heutiger Distanzgruppe, letzter Lauf gegen Bestform),
Läufe seit der letzten Pause und erstmals als Wallach.
`markt_test` im Bericht: Siegchance = Softmax(a × (Vorhersage − Rennmittel)) je Rennen (`pm.UMRECHNUNG = "roh"`, seit 11/2026; vorher z im Rennen – a auf der Validierung geschätzt, auf den Testtagen geprüft, steht in der
Meta-Datei; die Karte zeigt Siegchance und faire Quote im Power-Tooltip), Log-Loss des Siegers gegen die Endquote und
bedingtes Logit mit ln(Marktchance) + ln(Power-Siegchance) – `power_koef` (Exponent auf die Power-Chance) > 0 mit `power_z` ≥ 2 heißt: Power weiß etwas, das die
Quote noch nicht enthält.

Zweites Modell (Value): `pm.trainieren_wert(BASE)` bzw. `pm.trainieren_wert(BASE, ziel_art="kombi")` (Ziel Sieg + Platz gegen Sieg- + Platzchance des Marktes, Poisson – ein Sieg zählt doppelt) (Minuten, Merkmale aus dem Zwischenspeicher). Ziel platziert ja/nein,
Ausgangswert die Platzchance des Marktes (`exp_place`, Harville aus der Endquote) – LightGBM lernt nur die Abweichung.
Die Endquote steckt nur im Lern-Ziel, nie in den Merkmalen; keine Marktquote als Merkmal (die Morgenquote ist seit 10/2026 ausgebaut). Bericht: Log-Loss der Platzierung Markt gegen Markt + Value, A/E Platz und Sieg je Fünftel
des Faktors auf den Testtagen, bedingtes Logit (Sieg) mit Markt + Value. Gespeichert als `power_wert.txt/.json`; die Karte
zeigt einen goldenen Rahmen um die faire Quote bei den obersten 10 % des Value-Faktors (Grenze aus der Validierung; `gold_test`: Anteil und Rendite dieser Auswahl auf den Testtagen).
Dazu im Bericht: Rendite einer Siegwette 1 € zur echten Endquote (mit Marge) für alle, die obersten 20/10/5/2 % des
Faktors, und die obersten 10 % nach Renntyp, Quotenbereich und Monat. Der Faktor in der Karte ist geeicht:
exp(k × Abweichung), k per Maximum-Likelihood auf der Validierung (k < 1: Modell war zu selbstbewusst).
Goldener Rahmen nur bis Cote der PMU-Prognose 10/1 (`GOLD_COTE_MAX`; darüber verlor die Auswahl im Test klar,
gestrichelt: Cote unbekannt). Roter Rahmen: Warnsignal – unterstes Fünftel des Value-Faktors (Grenze `warn_ab` aus der
Validierung, ältere Modelle: Faktor ≤ 0,8), im Test A/E ≈ 0,7 in allen Renntypen. Claude-JSON: je Rennen
`modell_rennart` (blind: Power-Testwerte im heutigen Renntyp und in der Altersgruppe mit Einordnung) bzw.
`value_rennart` (Markt: Warnsignal und Gold-Rendite dort), je Starter `value.warnung`, `value.oberste_10` und
`value.gold` (oberste 10 % und Cote bis 10).

Claude-JSON: blind je Starter `modell` (Siegchance, faire Quote, Rang, Treiber) und `modelle.power` (Verlässlichkeit),
Starter nach Power sortiert, rote Starter (Power ≤ 95) ohne Value-Hinweis (Faktor ≤ 1,1, kein Gold) nur als Kurzzeile in `weitere`; je Rennen `vergleich_365` (ARR/TR- und
Trainer/Jockey-Feldvergleich wie Overlay und Matrix der Karte). Marktdatei: je Starter `value`, oben `modelle.value` und
`modelle.vorwaerts_test`. Der Skill geht die Starter in der Power-Reihenfolge durch und nimmt die Modell-Siegchance als Ausgangswert (BM), Value in B11a (Teil 2).

Vorwärts-Test: jede Karte (mit Value-Modell) schreibt Value-Faktor, goldenen Rahmen, Siegchance und Prognose-Cote je
Starter nach `BASE/auswertung/value_protokoll.csv` (Spalte `festkurs` zum Nachtragen des eigenen Kurses).
`pm.value_auswertung(BASE)` verbindet das Protokoll mit den Ergebnissen und zeigt die Rendite gedachter 1-€-Siegwetten
(alle, goldener Rahmen, gold mit Prognose bzw. Endquote 3–10) zur Endquote, Morgenquote und zum Festkurs.

**Wett-Chance (Schattenversion, ab 22.12.2026, `wett_chance.py`):** Die faire Quote bleibt ohne Markt. Nebenher rechnet
jede Karte Value und Einsatz auch mit einer Mischung aus Modell-Siegchance (Gewicht 0,70) und Festkurs ohne Marge (0,30).
Karte, Tipps und Einsätze ändern sich dadurch nicht. Nach jedem Holen der Festkurse schreibt `racecard` je Starter beide
Chancen, beide Values und die Modell-Tipps der Wettregel mit beiden Chancen (der Modell-Rang bleibt der der Karte) nach
`auswertung/wett_chance/`; nur Rennen vor dem Start und mit Festkurs für alle Starter. Die Gewichte sind vorab festgelegt
(`GEWICHTE`, Version v1) und bleiben während des Tests gleich. Auswerten: `import wett_chance; wett_chance.auswerten(BASE)`
oder `python3 wett_chance.py --base BASE`: Log-Loss je Rennen, versprochene gegen tatsächliche Rendite und gegen den
Endmarkt (Festkurs × Chance laut Endquote, schwankt viel weniger), Tipps mit Gewinn.
Keine heutige Prognose oder Quote. Fehlende Werte bleiben leer (LightGBM verteilt sie selbst). Gelernt auf den ersten
75 % der Tage, geprüft auf dem Rest (Rangkorrelation je Rennen, Sieger getroffen, Sieger unter den Top 3 – gegen
Endquote und Rating), dann auf allen Tagen neu gelernt. `racecard.run` lädt `BASE/modelle/power_modell.txt` und zeigt
Power = 100 + 10 × z der Vorhersage im Feld (Tooltip: stärkste Treiber); ohne Modell bleibt Power aus sechs Kennzahlen.
Treiber = SHAP-Beiträge je Anzeigegruppe (`GRUPPEN`, längster Präfix), relativ zum heutigen Feld (`pm.treiber_relativ`:
Beitrag minus Ø der Gruppe im Rennen), in Prozentpunkten der erwarteten Pos. Form und Klasse der letzten Läufe sowie
die Wechsel zum letzten Lauf (Klasse, Gewicht, Distanz, Rating, Jockey, Trainer) sind eigene Gruppen.

## Regel-Backtest (Skill gegen die Datenbank)

```python
import regel_backtest as rb
erg = rb.run(BASE)        # Tabelle drucken, CSV nach <BASE>/auswertung/regel_backtest_JJJJMMTT.csv
```

Je Regel des Skills (Wallach im Claimer, Exposure, Pause, Klassenabstieg, Tempo/Bias, Startbox, Laufbild, Wechsel,
Favorit mit Fragezeichen, Ratings; Belagwechsel Gras ↔ PSF mit Formübertragung und Vorlieben von Pferd, Vater und
Muttervater; Rennverlauf des letzten Laufs: mit oder gegen den Verlauf) und ihren Vergleichsgruppen: Starter, Siege, erwartete Siege nach der Endquote,
A/E Sieg mit z-Wert, A/E Platz und ROI. Merkmale nur aus früheren Läufen; Box, Bias und Linienqualität werden auf der
ersten Hälfte der Tage gelernt und auf der zweiten geprüft („Test“). Rennverlauf je Rennen = Ø frühe Position der ersten drei − Ø des Feldes (negativ = vorne gewonnen),
gegen die Norm der Bahn/Distanz; die 25 % extremsten Rennen gelten als Vorne- bzw. Hinten-Rennen, ab 8 Startern. Gruppen unter 50 Startern sind als `duenn` markiert.

## Wissensbasis aus der PMU-Schnittstelle

```python
import pmu_basis as pb
pb.run(BASE, "2019-01-01", max_tage=100)   # in Etappen, erneut aufrufen setzt fort
pb.abdeckung(BASE)                          # je Monat: Rennen, Starter, Anteil mit Zeit, Kommentar, Dividenden
```

Je Tag (französische, gelaufene Flachrennen) eine Datei in `parquet/pmu_races`, `parquet/pmu_runners` und neu
`parquet/pmu_dividends`. Vorhandene Tagesdateien werden überschrieben, fehlende Ordner angelegt. Zusätzlich zu den
bisherigen Spalten: Siegerzeit `race_time_s`, Piste, Parcours, Rennkommentar und alle einfachen Felder der Rennseite
(`c_…`); je Starter der Kommentar nach dem Rennen (`comment`, fehlt er bei Client 61, wird ein anderer Client
gefragt), die Zeit `time_s` (von PMU, sonst Siegerzeit + Längen, `time_est = True`) und alle einfachen Felder (`p_…`);
Dividenden aus `rapports-definitifs` je Wette und Kombination. Der Client, der zuletzt Kommentare geliefert hat, wird
für die Starterliste zuerst gefragt (rund 3 statt 5 Anfragen je Rennen), Pause 0,2 s. Fortschritt in `pmu_basis_fortschritt.json`,
Abbruch nach 3 stummen Tagen. Die tägliche Pipeline behält diese Zusatzspalten beim erneuten Schreiben eines Tages.

## Externe Läufe (PMH-Provinzrennen, Ausland)

Das PMU-Programm enthält nur Veranstaltungen mit PMU-Wetten. Kleine Provinzrennen (PMH, z. B. Aurillac, Jarnac,
La Roche-Posay) und Läufe im Ausland fehlen – bei rund jedem zehnten Starter fehlte so der letzte Lauf (Tage seit Lauf,
Form, CGD falsch). Die Detail-Leistungen je Rennen (`…/performances-detaillees/pretty`) nennen die letzten fünf Läufe
jedes Starters mit Datum, Bahn, Disziplin, Preisgeld, Distanz, Starterzahl, Boden und eigenem Platz
(`pmu.perf_zeilen`). Die Pipeline speichert sie je Tag in `parquet/pmu_laeufe_extern`; für schon gesammelte Tage:

```python
import pipeline as tp
tp.extern_nachholen(BASE, max_tage=200)   # neueste Tage zuerst, eine Anfrage je Rennen; erneut aufrufen bis 0 offen
```

Längen der eigenen Historie: `pmu.add_lengths` zählt die Abstände zum Vordermann (`dist_prev_label`) zusammen. Totes
Rennen („Ex-Aequo“): alle auf demselben Platz sind gleich weit zurück. `racecard.vorbereiten` rechnet sie bei jedem Laden
neu, alte Tagesdateien müssen dafür nicht geändert werden; im Merkmals-Speicher des Power-Modells wirkt das erst nach
einem Neubau (`neu=True`).

Gespeichert werden je früherem Lauf auch die ersten fünf (`platzierte`: Platz, Name, Abstand zum Vordermann, Jockey,
Gewicht), daraus `lengths_behind` (Platz 1–5) bzw. `lengths_min` (ab Platz 6), `margin_sieger` und `zeit_sieger_s`.
Speichert `perf_zeilen` mehr, steigt `pipeline.EXTERN_VERSION`; mit älterer Fassung geholte Tage gelten dann als offen.
Externe Läufe heißen auf der Karte „Ausland“ (`racecard.AUSLAND_BAHNEN`, auch französische Namen wie Hanovre,
Varsovie, Milan), „Übersee“ (Martinique, Réunion …; zählt im Modell wie Ausland) oder „PMH“ (`extern_art`).
`formz_pos_pmu` (Version 14): zeitgewichtete Form nur aus PMU-Läufen – Pferde mit vielen PMH-Läufen wurden von Modell
und Markt überschätzt (Test: A/E 0,88 bzw. 0,84 bei ≥ 2 externen unter den letzten fünf).
Merkmale (Version 12): `f1_extern` … `f3_extern`, `form5_extern` (Anteil externer Läufe unter den letzten fünf),
`f1_ausland`.
Externe Läufe auf Bahnen aus dem PMU-Programm (Chantilly, Deauville …, erkannt über die Bahnnamen der Historie, auch in
anderer Schreibweise wie „Deauville-La Touques“ ↔ „Deauville“) sind keine Provinz- oder Auslandsläufe, sondern
PMU-Rennen, die in unserer Historie fehlen – meist weil sie vor deren Beginn (Oktober 2022) lagen. Sie heißen
`extern_art = "PMU"`, auf der Karte „nachgetragen“, und zählen seit Version 15 in den Merkmalen wie PMU-Läufe
(`f*_extern`, `form5_extern` und `formz_pos_pmu` markieren nur noch PMH, Ausland und Übersee). Sonst trugen im
Lernzeitraum viele Pferde das Kennzeichen nur wegen ihrer Läufe vor 2022 (`form5_extern > 0`: 2022 87 %, 2026 22 %).
Für A/E, Verbindungen und Lernziele bleiben sie extern (keine Quote, kein Jockey).

`racecard.vorbereiten(..., extern=…)` hängt daraus die **Flachrennen, die nicht in der Historie stehen**, als Zeilen
mit `extern=True` an (`extern_zeilen`: Pferd über die Quelle race_id + Startnummer, je Pferd und Tag einmal):
Platz (die Detail-Leistungen nennen nur die Plätze 1–5; „im Ziel ab 6.“ (`NON_PLACE`) zählt mit der Pos aus der
Mitte der Plätze 6 … Starterzahl, Karte „6.+“), Längen zum Sieger (Plätze 1–5 aus den Abständen der Pferde
davor, Sieger mit Vorsprung auf den Zweiten; ab Platz 6 nur Untergrenze, Karte „≥ … L“), Sieger, Siegerzeit,
Starterzahl, Pos, Preisgeld des Platzes, Kurs, Distanz, Boden – ohne Quote, Tracking und Verbindungen (A/E
von Trainer, Jockey und Abstammung bleiben aus vollständigen Läufen). Sie zählen für Form, Tage seit Lauf, Läufe und
CGD; im Modell sind sie nur Vorgeschichte, keine Lern-Zeilen. Die Race Card holt die Detail-Leistungen der heutigen
Rennen dazu und zeigt externe Läufe als Formzeilen mit „extern“. Abgesagte Rennen (vergangener Tag, niemand
platziert) fallen aus der Historie. Der Merkmal-Zwischenspeicher wird über (race_id, horse_id) zugeordnet
(`merkmale_schluessel.parquet`), damit nachgeholte externe Läufe die Zeilen nicht verschieben; neu berechnet werden
die Merkmale mit `neu=True` bzw. bei neuer `MERKMAL_VERSION`.

## Standardzeiten je Konfiguration

```python
import standardzeiten as sz
sz.run(BASE, "2019-01-01", max_tage=200)   # in Etappen: je Aufruf höchstens 200 Tage, erneut aufrufen
std = sz.laden_standards(BASE)              # <BASE>/standardzeiten/standards.parquet (auch .csv)
sz.standard_fuer(std, "CHANTILLY", 1600, piste="GAZON", parcours="Grande piste")
```

Eine Standardzeit gilt für die **Konfiguration des Tages**: Bahn, Distanz, Piste (Gras/PSF), Parcours
(z. B. Grande piste, Piste ronde, Ligne droite) und Corde. Gesammelt wird je Tag das PMU-Programm
(französische, gelaufene Flachrennen) mit der Siegerzeit `dureeCourse` (Einheit wird am Tempo erkannt; fehlt sie,
einmal die Rennseite), Boden, Preisgeld und Altersklasse – Ablage in `<BASE>/standardzeiten/rennen/<JJJJMM>.parquet`,
erledigte Tage in `fortschritt.json`. Antwortet PMU an 3 Tagen in Folge nicht, bricht die Sammlung ab.

Berechnung: Siegerzeit in s/km auf eine Referenzklasse umgerechnet (β aus Altersklasse und log. Preisgeld, innerhalb
Tag × Bahn × Boden), dann abwechselnd per Median Standardzeit je Konfiguration und Going Allowance je
Tag × Bahn × Boden. Nullpunkt der Allowance je Bahn und Belag – Gras: guter Boden (Bon, Bon souple, Bon léger),
PSF: eigener Median –, die Standardzeit gilt also für guten Boden. Konfigurationen mit wenigen Rennen werden zur
Standardzeit derselben Bahn und Distanz gezogen (n / (n + 5)); `belastbar` ab 5 Rennen. Dazu
`going_allowances.parquet` je Renntag. Grundlage sind die eigene Sammlung und – vorrangig – `pmu_races` aus
pmu_basis (hippodrome, distance_m, track_type, parcours_norm, corde -> race_time_s).

**Verwendung in TR:** `racecard.run` lädt `standardzeiten.je_rennen(BASE)` – je gesammeltem Rennen die Standardzeit
seiner Konfiguration des Tages und die Going Allowance seines Renntags (aus allen Rennen des Tages). TR nutzt diese
Standardzeiten vorrangig und startet die Timeform-Allowance von dort; Rennen ohne Eintrag behalten die Schätzung aus
den Tracking-Rennen. Nach neuen Sammel-Etappen `sz.run(BASE, "2019-01-01", sammeln_ok=False)` neu berechnen.

## Race Card für heute

```python
import racecard
racecard.run(BASE)          # -> <BASE>/racecards/racecard_<JJJJMMTT>.html
```

Holt das heutige PMU-Programm (französische Flachrennen, auch die noch nicht
gelaufenen) und kombiniert es mit der gesammelten Historie in `parquet/`.
Die HTML-Datei ist eigenständig und lässt sich direkt im Browser öffnen.

Je Starter:

* **Übersicht**: Trikot (PMU `urlCasaque`, eingebettet), Musique, Karriere Läufe-Siege-Plätze
  und Gewinn je Lauf aus der Datenbank (Preisgeld je Platz laut PMU `montantOffert…`, sonst 50/19/14/9/4 %
  des Rennpreises), Muttervater, Jockey und Trainer mit A/E über 365 Tage (🔥 / 🧊, wenn die letzten 30 Tage
  deutlich besser/schlechter waren), Hinweise auf Trainerwechsel, Scheuklappen-Wechsel und
  „erstmals Wallach“, der Kurs hervorgehoben, dazu Ø von ΔL600 A und ΔB200 A
  der letzten 5 Läufe mit Tracking (gewichtet nach Distanz- und Going-Ähnlichkeit zu heute, zum Nullpunkt
  geschrumpft, mit Streuung) samt Rang im heutigen Feld.
* **Formzeilen** der letzten 7 Läufe mit Fünftel-Position 400 m vor dem Ziel, Pace-Ratio,
  Finish-Index (roh und bereinigt), ±800, Weg gegenüber dem Median des Feldes, ΔL600 A und
  ΔB200 A und der Klasse des Rennens (Kl.: Ø Valeur und Ø Gewinn je Lauf der Teilnehmer in den
  365 Tagen davor). Je Lauf lassen sich die je zwei wieder gelaufenen Gegner direkt davor und dahinter aufklappen
  (Bilanz am Knopf über das ganze Feld), mit Platz und Klasse (€/L+, Val+) im nächsten Start und ob der
  besser oder schlechter war als der Rang ihrer Quote; der Knopf zeigt besser / (besser + schlechter).
* **Heutige Gegner · frühere Duelle**: Rennen, in denen das Pferd schon auf heutige Gegner traf – Platz
  beider, Abstand, Gewichte damals und die Verschiebung des Gewichtsunterschieds bis heute. Eingeschränkt wie die
  indirekten Duelle: letzte 180 Tage, Distanz ±200 m zu heute, Boden innerhalb einer Stufe (`DUELL_TAGE`,
  `DUELL_DIST_M`, `DUELL_BODEN`); anders als dort zählen alle Platzierungen.
* **Startbox**: unter der Box die Abweichung der Ø relativen Platzierung (Starter − Platz) / (Starter − 1) aus
  dieser Box auf derselben Konfiguration (Bahn | Distanz | track_type | parcours_norm | Corde) von 0,5.
* **Übersicht**: Läufe-Siege-Plätze neben der Musique, Besitzer mit A/E, Scheuklappen-Symbol (klassisch /
  australisch), rechts nur die cote probable der PMU-Prognose. Aktuelle Kurse (Morgen-/Totokurs) enthält die Karte nicht, auch nicht im DATA-Block. RTR, ΔL600 A und ΔB200 A nur hier.
* **Rennverlauf** je Formzeile (`verlauf`, `verlauf_pferd`, `verlauf_plus`): Ø frühe Position der ersten drei gegen das Feld,
  verglichen mit der Norm der Bahn/Distanz (Vorne-/Hinten-Rennen = extremste 25 %, ab 8 Startern). „gegen V.“ beim Platz,
  wenn das Pferd gegen den Verlauf lief und trotzdem vorne landete (grün; Backtest: A/E Sieg 1,17, Platz 1,13);
  grau umrandet „gegen V.“ ohne vordere Platzierung und „mit V.“ – im Backtest ohne Effekt, nur zur Einordnung.
* **Video**: „▶ Video“ je früherem Lauf und „▶ PMU“ beim heutigen Rennen öffnen die Rennseite bei PMU
  (pmu.fr/turf/TTMMJJJJ/rX/cY/) mit dem Replay in einem neuen Tab. Einbetten geht nicht zuverlässig (PMU lässt die Seite
  nicht in fremden Seiten laden, das Video braucht deren Player).
* **Pausen** in den letzten Läufen: eigene Zeile „⏸ Pause n Tage“ zwischen zwei Läufen (bzw. „seit dem letzten Lauf“
  bis heute), ab 56 Tagen (8 Wochen, wie die Pausenregel im Skill).
* **Formzeilen** zusätzlich mit Valeur, Scheuklappen-Symbol und Endquote; ARR, TR und Klasse (Val, €/L) farbig im
  Vergleich zu allen früheren Läufen der heutigen Starter, ±800 und Weg m bei auffälligen Werten farbig.
* **Übersicht**: Karriere mit €/Lauf neben der Musique; Rating mit letzter Sieg- bzw. Platzmarke im Handicap;
  Rating, Tage, RTR, ARR und TR farbig nach dem Rang im Feld. Vorlieben zusätzlich Pferd nach Scheuklappen.
* **PMU-Prognose** (`pmu.prognosen`, Endpunkte `/pronostics` und `/pronostics-detailles`, nur vor dem Rennen):
  Rennkommentar der Redaktion, Auswahl mit cote probable (4/1 = 4,0) und Konsens der Tippgeber (Borda) im
  Rennkopf; am Pferd P1 … (Rang der Auswahl) bzw. T5 (in 5 Tipp-Listen), cote probable im Prognose-Kasten,
  Kurzkommentar (cribles) ganz unten in der Übersichtszeile über die volle Breite (kursiv, farbig) – übersetzt wie die Kommentare.
* **Kommentare** (`comment` je Starter aus pmu_runners) unter jedem früheren Lauf, auf Deutsch übersetzt, wo
  möglich (`uebersetzen.py`, deep-translator: DeepL mit Umgebungsvariable `DEEPL_API_KEY`, sonst Google, sonst
  MyMemory; Cache `<BASE>/uebersetzungen_fr_de.json`; Schnelltest `uebersetzen.pruefen()`); sonst französisch
  (FR). **Vorerst aus** (`racecard.UEBERSETZEN_AKTIV = False`, 11/2026: DeepL-Kontingent erschöpft, Google sperrt); einschalten mit `racecard.run(..., uebersetzen_aktiv=True)`. Je Lauf höchstens `uebersetzen.ZEIT_MAX_S` (120 s), danach bleibt der Rest französisch.
* **A/E** zusätzlich für Besitzer und Züchter; Abstammung mit Zahl der Pferde und Ø der höchsten Valeur der
  Nachkommen als 3-Jährige (Ø max Val 3j).
* **Festkurse** (`wettstar.py`, beim Erstellen der Karte mit `racecard.run(..., festkurse=True)`, braucht Playwright –
  in Colab einmal `!pip install -q playwright && playwright install --with-deps chromium`): Festkurs Sieg/Platz und
  Toto der französischen Flachrennen von wettstar-pferdewetten.de – auch Veranstaltungen nur mit Toto; geladen werden
  nur Galopp-Veranstaltungen, deren Name zu einer Bahn der PMU-Karte passt (ausländische Bahnen, die Wettstar unter
  „Frankreich“ führt, fallen so weg; ohne Karte gilt die Liste `AUSLAND_BAHNEN`). Zuordnung: Bahn über den ähnlichsten Namen
  (ohne Akzente, Bindestriche, Leerzeichen), Rennen über die Rennnummer (sonst Startzeit), Pferd über die Startnummer
  mit Namensprüfung, sonst über den ähnlichsten Namen im Rennen (Schreibweisen weichen ab). Karte: Kasten „FK“ neben
  der fairen Quote mit Festkurs Sieg und darunter dem aktuellen Toto-Kurs (ohne Festkurs nur „Toto“), grün = Kurs ×
  Modell-Siegchance ≥ 1,2 (kräftig ab 1,5). Marktdatei der Claude-JSON: je Starter `festkurs` mit Erwartungswerten; Vorwärts-Test: Spalte
  `festkurs` im Value-Protokoll wird automatisch gefüllt. Eine fertige Tabelle aus `wettstar.festkurse(datum)` kann
  auch übergeben werden (`festkurse=df`), `festkurse=False` schaltet es ab.
* **Karte vorberechnen, Kurse später nachtragen**: `racecard.run(BASE)` speichert neben der HTML-Datei die fertig
  berechneten Kartendaten (seit 12/2026 nur komprimiert: `racecard_JJJJMMTT_daten.json.gz`; ältere Tage auch
  `…_daten.json`, gelesen mit `racecard.daten_lesen`). Karte und Daten werden nur geschrieben, wenn sich etwas
  geändert hat (jede neue Fassung kostet in Drive eine gespeicherte Version); Karten-HTML älterer Tage
  (`racecard.KARTE_HTML_TAGE` = 7) löscht `racecard.run`, die Kartendaten bleiben – neu erzeugen mit
  `durchgang.py markieren`. `racecard.festkurse_aktualisieren(BASE)` lädt sie, holt
  nur Festkurse/Toto von Wettstar neu, übernimmt neue Nichtstarter aus dem PMU-Programm (Modell-Siegchancen der übrigen
  wieder auf 100 %), zieht das Value-Protokoll nach und schreibt HTML und Claude-JSONs neu – ein bis zwei Minuten
  statt des vollen Laufs. Rennen, die schon Festkurse Sieg haben, bleiben dabei unverändert (`nur_fehlende=True`,
  Vorgabe); alle übrigen werden geholt, auch wenn sie bisher nur den Toto zeigen. Bei zwei Veranstaltungen an einem
  Tag (oder späteren Rennen ohne Festkurse am Morgen) holt ein zweiter Aufruf nur die fehlenden nach. `nur_fehlende=False` holt alle Kurse neu. Oben in der Karte steht „Kurse HH:MM“, bei
  verschiedenen Zeiten je Bahn („Kurse Deauville 09:40, Vichy 13:05“). Optionen: `festkurse=df` (fertige Tabelle),
  `nichtstarter=False`, `tag="JJJJ-MM-TT"`.
* **Karte am selben Tag neu rechnen, Festkurse behalten** (z. B. nach korrigierter Bodenangabe in
  `boden_manuell.json`): `racecard.run(BASE, festkurse_behalten=True)` rechnet alles neu, übernimmt aber die Festkurse/Toto
  der gespeicherten Karte je Rennen und Startnummer samt Stand; von Wettstar geholt werden nur Rennen, die dort noch
  keinen Festkurs hatten (`festkurse=False` zusätzlich: gar nichts holen).
* **Abstammungsprofil** (Detailseite, ersetzt Vater/Muttervater in den Vorlieben und den „optimalen Bereich“):
  vier Skalen je Linie als Perzentil gegen alle Väter bzw. alle Muttervater mit ≥ 50 Läufen in der Dimension –
  Distanz Sprinter (bis 1400 m) / Mitteldistanz / Steher (über 2400 m), Boden Slow / Fast (nur Gras), Belag Gras /
  PSF, Alter 2yo / 3yo / 4yo+ (alle ab 4 Jahren gemeinsam) (`racecard.abstammung_profil`). Wert je Kategorie =
  Ø aus A/E+, Pos+ und €/L+ (Pos+ und €/L+ gegen den Schnitt aller Läufe in Kategorie × Alters-/Jahreszeit-Band);
  Distanz, Boden und Belag um das Alters-Profil der Linie korrigiert (Erwartung × Stärke der Linie im Band 2j / 3j
  bis Juni / 3j ab Juli / 4j+), sonst sähe eine frühreife Linie wie ein Sprinter aus. Neigung = gewichtete Steigung
  der (geschrumpften) Werte von links nach rechts → Perzentil. Lage des Rennens stufenlos als Perzentil aller Läufe
  (Distanz in Metern, Boden in vier Stufen, Alter, Belag Gras/PSF). Angezeigt wird die **Passung** je Skala
  P = (Perzentil − 50) × (Lage − 50) / 25 (−100 … +100, `racecard.abst_passung_werte`) als Pfeil (▲ ab 15, ▲▲ ab 40),
  je Linie der nach Läufen gewichtete Schnitt und oben „Passung heute“ (Vater : Muttervater = 2 : 1). Tooltip:
  Perzentil, Lage und Werte je Kategorie; Klick: alle 200-m-Gruppen bzw. Böden im Überblick. In den Formzeilen
  „Abst“ = Passung dieses Laufs ohne Alter (ab ±15). In der Claude-JSON je Starter `abst` und `abst_pass`, je
  Formzeile `abst_pass`.
* **CGD** (Hinweis-Zeile des Pferdes und je Formzeile, `racecard.cgd_berechnen`): Bilanz des Pferdes aus den Läufen **vor**
  dem jeweiligen Lauf auf Kurs (C, mit Belag), Bodengruppe (G) und Distanzgruppe (D): groß = gewonnen, klein =
  platziert, · = ohne Platz, ◦ = erstmals. Ersetzt die Abzeichen C/D/CD. Claude-JSON: `cgd` je Starter und Formzeile.
* **Indizes €/L+ und Val+**: 100 × Wert ÷ Ø der Population (alle Trainer, Jockeys, Besitzer, Züchter im selben
  Zeitfenster bzw. alle Väter, Muttervater, Crosses; nur ab 5 Läufen bzw. 3 dreijährigen Nachkommen).
  100 = Durchschnitt, über 100 überdurchschnittlich; Chips wie A/E: grün ab 110, rot bis 90, blass bei wenig Daten.
* **Klasse Val+ und €/L+** (Rennkopf und Formzeilen): Ø Valeur bzw. Ø Gewinn je Lauf (365 Tage davor) der
  Teilnehmer ÷ Ø aller früheren Rennen × 100. Nur die Basis des Index €/L+ (`racecard.klassen_wert`,
  Spalte `cls_epr_kl`) ist anders gerechnet: jedes Preisgeld wird logarithmiert, log(1 + €), und je Pferd
  gemittelt (einzelne hohe Preisgelder ziehen den Schnitt nicht hoch; Läufe ohne Geld zählen 0, für eigene Läufe
  wie für die Verbindungen gleich). Das eigene Ø zählt, sobald der erste Start des Pferdes (in der Datenbank)
  mindestens ein Jahr zurückliegt – reicht die Historie dafür nicht zurück, ab 4 Jahren –, danach immer (ohne Lauf
  in den 365 Tagen über alle früheren Läufe). Davor gilt das gewichtete Ø der Verbindungen: Trainer 50 %, Besitzer
  30 %, Züchter 20 %, nur aus Läufen ihrer Pferde im ersten Jahr (je 365 Tage davor, ab 5 Läufen; fehlt einer,
  werden die Gewichte hochgerechnet). Rennstärke = Ø über die Starter; Index = 100 × Rennstärke ÷ Ø aller früheren
  Rennen. So fallen Rennen mit vielen wenig gelaufenen Pferden nicht künstlich ab. Angezeigte Beträge
  (€/L, `cls_epr`, `class.epr`) bleiben der einfache Ø der Pferde mit Läufen in den 365 Tagen. In den Formzeilen Farbverlauf nach der Lage unter allen früheren
  Läufen der heutigen Starter (rot = niedrigster, grün = höchster Wert für dieses Rennen); ebenso das Preisgeld.
* **Duelle** mit heutigen Gegnern nur aus den letzten 365 Tagen; je Duell „heute erwartet“ = Abstand damals −
  Verschiebung des Gewichtsunterschieds (1 kg = 1 Länge), am Knopf „vorne erwartet gegen x/y“ (je Gegner das letzte Duell).
* **Indirekte Duelle** (`racecard._indirekte_duelle`): je heutigem Gegner über gemeinsame frühere Gegner –
  Vergleichsrennen ≤ 180 Tage, ±200 m, Boden innerhalb einer Stufe (PSF nur mit PSF), alle drei Pferde mit
  relativer Platzierung > 0,5. Leistung = Längen × kg je Länge (`rtr_arr.KG_PER_LENGTH`) + Mehrgewicht; heute
  erwartet = Ø Unterschied − heutiges Mehrgewicht. Knopf mit Zusammenfassung, Tabelle je heutigem Gegner.
* **Duell-Rangfolge** (`racecard.duell_rangfolge`, Kachel „Duell“, Rennkopf „Duell-Rang“, JSON `duel_rank` je
  Starter und `duel_order` je Rennen): aus allen direkten und indirekten Duellen des heutigen Feldes je Pferd ein
  Wert in Längen, sodass die Unterschiede möglichst gut alle heute erwarteten Abstände treffen (kleinste Quadrate,
  Massey; A schlägt B, B schlägt C -> A, B, C). Gewicht: direkt 2, indirekt 1, mal 0,5^(Alter / 60 Tage);
  Abstände auf ±5 L begrenzt, jedes Paar einmal. Pferde ohne Verbindung untereinander bilden getrennte Gruppen.
* **Startbox in den früheren Läufen**: „Box 3 ▲/▼“, wenn die Box auf der Konfiguration dieses Rennens auffällig
  gut bzw. schlecht war (Ø relative Platzierung ≥ 0,05 von 0,5 entfernt und ≥ 2 Standardfehler; dieselbe Regel
  färbt die Box in der Übersicht).
* **Pferd auf dieser Bahn** (nur die heutige) und **Pferd nach Trainer** (alle bisherigen Trainer mit Zeitraum,
  neuester zuerst); in der A/E-Tabelle nur noch €/L+ (Betrag im Tooltip); in den Formzeilen Box bei Distanz/Boden
  und Valeur als eigene Spalte (klein: heutige Valeur − damalige);
  Hinweis **Besitzerwechsel** gegenüber dem letzten Lauf.
* **Klasse** im Rennkopf: Ø Valeur der Starter und Ø ihres Gewinns je Lauf der letzten 365 Tage, farbig als
  Perzentil aller früheren Rennen (grün oberes, rot unteres Drittel).
* **€/Lauf-Kachel** und Karriere im Detail (gesamt und 365 Tage) nur aus der PMU-Historie, mit Rang im Feld;
  grün ab 1,25 × Median des Feldes, rot bis 0,8 ×. €/Lauf auch für Trainer, Jockey, Vater, Muttervater und
  Cross (gegen den Ø aller Läufe im selben Zeitraum). Vorlieben zusätzlich Vater und Muttervater nach
  Altersgruppe (2j, 3j, 4j+).
* **Rohwerte aus den Abschnitten** (`speedfig.rohwerte_aus_abschnitten`): L600, L400, Tempo
  600–400 m und Finish-Index werden beim Bau der Race Card aus `tracking_sections` neu gebildet,
  nicht aus den beim Parsen abgelegten Spalten – so gelten die Korrekturen auch für alte Daten ohne
  Neu-Parsen: fehlender Split → kein Tempo (statt zu hohem), Wegfaktor (gelaufene ÷ nominale
  Distanz) skaliert die Tempi, Finish-Index = Tempo letzte 400 m ÷ Tempo davor, und die berechneten
  letzten 600 m werden gegen die offizielle Angabe der Übersichtsseite geprüft (bei Abweichung
  > 0,5 s werden die Tempi dieses Laufs verworfen).
* **ΔL600 A / ΔB200 A** (`tempo_delta.py`, km/h): Tempo der letzten 600 m bzw. schnellstes 200-m-Segment der
  letzten 800 m gegenüber der Erwartung. Verglichen wird nur innerhalb **Tag × Kurs × Going** (Bodengruppe
  des offiziellen PMU-Begriffs, nicht der Penetrometerwert), korrigiert um Kurs × Distanz und Pace-Ratio (linear + quadratisch
  je Distanzgruppe). Dazu die **Klassenkorrektur** der Gruppe: β × (Ø Klasse der Gruppe − Ø Klasse aller Läufe),
  β aus Altersklasse (`conditions_age`) und log. Preisgeld, geschätzt über die ganze Historie innerhalb der
  Gruppen. So wird ein Tag mit nur schwachen Rennen nicht überbewertet. Rennen mit Pace-Ratio im 1.–99. Perzentil
  und ≥ 5 Rennen je Kurs × Distanz. Beim Lauf werden β und die Spanne der Klassenkorrektur ausgegeben.
* **TR** (`timeform_ratings.py`, lb, bezogen auf 55 kg), nach `tempo_delta` berechnet:
  1. Standardzeit je Kurs × Distanz (s/km) = Median der Siegerzeiten guter Klasse, auf eine Referenzklasse
     umgerechnet (β aus Altersklasse und log. Preisgeld); Going Allowance je Tag × Kurs × Going zuerst aus den
     Siegerzeiten, dann nach Timeform aus den Zeiten der Pferde gegen ihre Ratings aus anderen Rennen (3 Runden).
  2. Zeit-Rating: eigene Zeit (Siegerzeit + `behind_winner_s`) minus Allowance gegen den Standard, Wegverlust
     gutgeschrieben, Sekunden → Längen (auf den eigenen Daten kalibriert) → lb (lb je Länge nach Distanz), Gewicht
     gegen 55 kg. Ausgerittene ohne Rating.
  3. Finishing Speed: FS% = (T·d·100)/(D·t) über die letzten 400 m (bis 1600 m) bzw. 600 m, je Pferd und je Rennen
     (Führender, gegen den Par je Kurs × Distanz).
  4. Upgrade = c · (d/D) · f(Optimum − FS%), f = Quadrat bis 3 FS-Punkte, darüber linear (sonst explodiert es in sehr
     langsam gelaufenen Rennen), höchstens 12 lb; gedeckelte Läufe sind in der Formzeile mit * markiert und zählen
     nicht für das beste TR der Übersicht. Optimum = Median-FS% der effizienten Läufe (höchstens 5 lb unter der
     scheinbaren Fähigkeit) je Kurs × Distanz, zur Distanzgruppe geschrumpft, plus Verschiebung je Bodenklasse;
     c ab 1,25 auf den eigenen Daten kalibriert, getrennt für zu schnell / zu langsam angegangen. TR = Zeit + Upgrade.
  5. Backtest beim Lauf: Korrelation mit dem nächsten Ergebnis und Top-3-Quote des Bestbewerteten für TR,
     Zeit-Rating, ΔL600 A, ΔB200 A und ARR.
  Race Card: TR immer auf das **heutige Gewicht** umgerechnet (TR − (heutiges Gewicht − 55 kg) × 2,2), damit die
  Pferde eines Rennens vergleichbar sind – in der Übersicht (gewichteter Ø der letzten 5 Läufe mit TR, Gewicht =
  Distanzähnlichkeit × Going-Ähnlichkeit auf der Leiter Très léger … Lourd, PSF gegen Gras 0,25, ohne gedeckelte
  Läufe; Rang im Feld) und in den
  Formzeilen (klein TR bei 55 kg, Zeit-Rating und Upgrade); dazu FS% gegen Optimum, Rennen-FS% gegen Par.
* **Bereinigte Kennzahlen** (`speedfig.py`, in der Race Card nur noch für den Finish-Index): Rennanteil (Median der vorderen Hälfte) gegen einen Par
  aus Distanz, Boden, Bahn und frühem Tempo des Führenden (nicht der Pace-Ratio – deren Nenner
  ist das Schlusstempo selbst), geschätzt per Ridge-Regression mit Leave-one-out, plus
  Pferdeanteil gegenüber dem Feld. L600/L400 in Längen, Best Seg/Δ400/Peak in km/h. Fehlt
  `pace_early_kmh` in älteren `tracking_races`, wird das frühe Tempo aus `tracking_leader` gebildet.
  Beim Lauf wird eine Validierung ausgegeben (Wiederholbarkeit, Prognosekraft; bereinigt gegen roh)
  sowie die Gegenprobe der letzten 600 m.
* **RTR und ARR** (`rtr_arr.py`, wie in PT_Vorarbeiten, in kg) für jeden gespeicherten Lauf:
  RTR = Elo-artiges Rating nach dem Rennen (jeder gegen jeden, erwarteter Abstand aus Rating − 0,625 × Gewicht
  gegen tatsächliche Längen × kg je Länge, K = 0,5), ARR = Leistung im Rennen gemessen an den Pferden im
  vorderen Drittel des Einlaufs (fehlende Ratings wie im Notebook ergänzt). Gegen das Notebook geprüft:
  ARR und Ergänzung identisch, RTR identisch bei gleicher Reihenfolge der Starter (hier: Einlauf). Bereinigt
  nach Gewicht: `x_adj = x − Gewicht + 55` – in der Übersicht mit dem heutigen Gewicht (RTR aktuell, ARR nach Distanz- und
  Going-Ähnlichkeit gewichteter Ø der letzten 5 Läufe wie TR, Rang im Feld), in den Formzeilen ebenfalls mit dem heutigen Gewicht (ARR 36, heute 52 kg -> 39); klein daneben der Rohwert.
  Das **Rating** (Valeur) der Übersicht wird genauso bereinigt (`rating_adj`; Farbe und Rang danach). Unverändert
  auf der offiziellen Valeur bleiben die Sieg- und Platzmarke darunter und die Val-Spalte der Formzeilen.
* **A/E Platz** statt A/E auf Sieg: Plätze ÷ Σ erwartete Platzwahrscheinlichkeit. Platz (`is_place`) = 1.–2. bei
  bis zu 7 Startern, 1.–3. ab 8. Erwartung aus den Endquoten: Marge herausgerechnet, dann Harville mit Korrektur
  (`racecard.harville_platz`, p^0,8 für Platz 2, p^0,65 für Platz 3). Ohne Marge liegt der Schnitt bei 1; A/E Sieg
  steht zum Vergleich im Tooltip.
* **A/E** für Trainer und Jockey über 30, 90 und 365 Tage; Abstammung (Vater, Muttervater und
  Cross Vater × Muttervater) über die gesamte Historie. Muttervater aus `dam_sire` (Programm) bzw.
  `p_nomPereMere` (pmu_basis).
* **Boden**: Alle Berechnungen (Vorlieben, Kachel-Gewichte, ΔL600/ΔB200-Gruppen, TR und Going Allowance,
  Standardzeiten, RTR/ARR, Speedfig) nutzen nur die Bodengruppe nach `rtr_arr.GOING_MAP`: Lourd, Très lourd,
  Collant = VERY SLOW · Souple, Très souple = SLOW · Bon souple, Bon = FAST · Léger, Bon léger, Très léger =
  VERY FAST · PSF Standard/Lente/Rapide = PSF. Der Penetrometerwert wird nur angezeigt.
* **Boden von heute, solange PMU ihn noch nicht hat**: Bei PSF-Rennen (Bahnart `typePiste`/Parcours) gilt PSF.
  Bei Gras gilt der Eintrag der Bahn in `boden_manuell.json` (im Repo, auf GitHub editieren; Vorgabe überall
  „Bon“), sonst die Angabe von **France Galop** (`boden_fg.tag`: Seiten Hier/Aujourd'hui/Demain auf
  france-galop.com, Begriff und Penetrometerwert; dort meist schon am Vortag, morgens aktualisiert;
  `racecard.BODEN_FRANCE_GALOP = False` schaltet das ab). Den Penetrometerwert übernimmt die Karte nur, wo PMU
  keinen hat. Gültige Begriffe stehen oben in `boden_manuell.json` zum Kopieren; Tippfehler werden gemeldet und
  übergangen. Mit `"datum"` gelten die Angaben nur für die Rennkarte dieses Tages. Reihenfolge: PMU, PSF (Bahnart),
  manuell, France Galop, Annahme FAST – die Ausgabe nennt je Bahn die Quelle und die Bahnen ohne Angabe.
* **Letzte Läufe**: Die letzten 7 Läufe. Gelb markiert ist, was dem heutigen Rennen entspricht: K = Kurs mit
  gleichem Belag (PSF gegen Gras), D = Distanz ±100 m, B = Bodengruppe. Fehlt unter den 7 ein Lauf auf dem
  heutigen Kurs (gleicher Belag), über die heutige Distanz (±100 m) oder in der heutigen Bodengruppe, kommt unten gestrichelt abgetrennt der letzte ältere Lauf mit
  diesem Merkmal dazu. Ein Lauf kann mehrere Merkmale abdecken. Es sind höchstens 3 zusätzliche Läufe, also bis
  zu 10 Zeilen (`formzeilen_auswahl`).
* **Distanzgruppen der Vorlieben** (`rtr_arr.distance_group`): 0-1000, dann je 200 m (1001-1200 …), >3600.
* **Vorlieben**: Pferd mit allen Böden, Distanzen und Kursen der gesamten Historie (heute markiert),
  Trainer (mit Jockey, Kurs, Typ, Altersgruppe 2j/3j/4j+) und Jockey (Kurs, Trainer) der letzten zwei
  Jahre, Jockey auf dem Pferd, Vater und Muttervater nach Distanz und Boden über die gesamte Historie.
  **▲ / ▼** hinter dem A/E (Trainer, Jockey, Vater, Muttervater; `ae_abweichung`) bedeutet: Die Vorliebe weicht
  deutlich und signifikant vom Rest derselben Person bzw. Linie ab. Bedingungen: mindestens ×1,2 bzw. ×0,8 des
  A/E aus ihren übrigen Läufen im selben Zeitraum, mindestens 2 Standardfehler und mindestens 20 übrige Läufe –
  wie beim Box-Urteil.
* **Laufstil** je Pferd (F / V / M / H), **Pace-Szenario** aus Tempomachern und Feldgröße,
  **Bahn-Bias** vorne gegen hinten je Bahn und Distanz, angezeigt relativ zum Schnitt aller Bahnen (0 = wie überall;
  Rohwert darunter). Pace-Modell: +x je Tempomacher und +y je Starter gegenüber 10 Startern (aus früheren Rennen
  geschätzt; mehr Starter = schnelleres Tempo). Beim Scrollen bleibt eine Kurzzeile des Rennens oben fixiert.
* Racing-Post-Kürzel **C / D / CD / BF**, Tage seit dem letzten Lauf, Gewicht, Rating, Startbox.

## Durchgänge und Claude-Tipps (`durchgang.py`)

Die Claude-Aufgabe „Racecard-Durchgang“ (per API-Trigger aus `racecard.festkurse_aktualisieren`, sobald Rennen neue
Festkurse haben; siehe „Ein Tag auf der VM“, Schritt 5) geht mit dem
Skill `rennkarten-durchgang-neu` alle offenen Rennen der heutigen Karte durch, je Rennen ein eigener Subagent, und legt
das Ergebnis als `racecards/durchgang_JJJJMMTT_HHMM.json` ab (warum nicht in der HTML: `docs/adr/0001-durchgang-in-eigener-datei.md`).
Ein zweiter Start am selben Tag bearbeitet nur Rennen, die noch in keinem Durchgang stehen.

- **Karte:** `racecard.run` und `festkurse_aktualisieren` setzen die Urteile aller Durchgänge des Tages in die HTML ein
  (je Rennen der jüngste): Kennzeichen **NAP** (Wette, 1 Einheit) bzw. **BET** (Kleine Wette, ½ Einheit) neben
  dem Namen, grau mit „FK < …“, wenn der Festkurs inzwischen unter dem beim Durchgang liegt (gespielt wird zu diesem
  oder gar nicht; ältere Durchgänge: unter der Mindestquote); aufgeklappt Pro, Gegen,
  Fragezeichen, Ausschlag und Rennvergleich, auch für abgelehnte Kandidaten. Kartendaten und Claude-JSONs bleiben
  ohne Urteile.
- **Sofort ansehen:** die Aufgabe rendert die markierte Karte selbst (`durchgang.py markieren`) und veröffentlicht sie
  im privaten Claude-Artefakt „Racecard heute“.
- **Dashboard:** Strategie **Claude-Tipps** (Umschalter über dem Strategie-Kasten): nur NAP/BET, Bank 1.000 €,
  Siegbein zum Festkurs beim Durchgang mit 5 % Steuer. Darunter wählbar: **Einsatz** – 50 € fest (NAP 50 €, BET 25 €)
  oder ⅛ / ¼ / ½ / 1/1 Kelly (volle Wette aus Modell-Chance der Karte und Festkurs beim Durchgang, BET immer die Hälfte;
  `vb.StakingConfig("level50" | "kelly4" …)`) – und **Wettart** nur Sieg oder Each-Way (Platzbein mit gleichem Einsatz
  zum Platz-Festkurs der Karte). „Bank im Verlauf“ und „Zum Toto ausgezahlt“ zeigen dieselben Wetten zum Toto. Tabelle
  **Claude-Tipps** (`vb.claude_auswertung(pool, variant, wettart)`): NAP, BET und abgelehnte Kandidaten (als volle
  Wette) mit denselben Einsätzen aus fester Bank 1.000 € (ohne Zinseszins), ROI zum Festkurs und zum Toto. Kandidaten eines Durchgangs bleiben im Pool, auch wenn ihr Kurs danach unter Value 0 fiel.
  Dritte Wahl **Claude + Vergleich 1** (nur Auswertung im Dashboard, keine Wettregel, der Wett-Agent wettet sie nicht):
  NAP und BET wie oben, dazu in jedem Rennen das Pferd, das Claude im Rennvergleich vorn sieht (erster Name in
  „A > B > C – Maßstäbe …“, sonst erster Kandidat; `vb.vergleich_erster`, Spalte `claude_v1`), auch wenn Claude es
  abgelehnt hat oder ein anderes Pferd NAP/BET ist. Ist es selbst NAP/BET, bleibt es bei dieser einen Wette, sonst
  ½ Einheit wie ein BET (`vb.FilterConfig(claude=True, claude_v1=True)`); die Tabelle zeigt es als Gruppe „Vergleich 1“.
- **Auslösung:** `tagesablauf.durchgang_nach_festkursen` startet die Aufgabe über `POST
  https://api.anthropic.com/v1/claude_code/routines/<trig_…>/fire` (Schlüssel `DURCHGANG_TOKEN`, ID `DURCHGANG_ID`;
  einrichten: auf claude.ai/code/routines Aufgabe mit Auslöser **API** anlegen → **Generate token**). Ohne Schlüssel
  nur eine Meldung; Grenze 30 Starts je Stunde und Aufgabe. Grundlage ist allein die Karte – sie enthält nur die
  Rennen, die gewettet werden (französische Flachrennen, ohne Araber).
- **Wett-Agent:** nach jedem Durchgang startet die VM bzw. Colab (`wett_ausloesen.py`, Key `WETT_AGENT_API_KEY`)
  `agent_wettstar/ausloesen.py` mit dessen Datei (siehe
  [agent_wettstar/README.md](agent_wettstar/README.md)): NAP/BET des Durchgangs plus MODELL-Tipps nach `wettregel.json` (ab 16.12.2026 Regel A/B mit Kennzeichen A/B,
  Value-Anteil, Begründung und gestaffeltem Einsatz; bis 15.12.2026 Modell-Rang ≤ 3 / Value-Faktor ≥ 1,05 und jeder Modell-Rang 1 mit Value > 0; ab 21.12.2026 ohne NAP/BET, dazu
  das Gold-Pferd; ab 23.12.2026 statt Gold Modell C bis Modell-Rang relativ 0,5),
  als Festkurs-Siegwetten bei Wettstar, nur zum Festkurs beim Durchgang oder besser; Doppelschutz über die Sessions des
  Agenten.
- **Format** einer Durchgang-Datei: `{"datum", "stand", "skill", "rennen": [{"race_id", "status" (bearbeitet,
  kein_festkurs, gelaufen, araber, keine_kandidaten, fehler), "vergleich", "hinweis", "kandidaten": [{"no", "horse",
  "urteil" (wette, klein, nein), "einheiten", "fk", "mq" (nur ältere Dateien), "spanne", "p_modell", "value", "pro", "gegen", "fragen",
  "anker", "ausschlag", "leitfrage", "pruefung", "urteil_vor_pruefung"}]}]}` (die letzten fünf ab 27.11.2026; Prüfung
  mit `durchgang.py pruefen RENNEN.json --karte KARTE`).

```
python3 -I durchgang.py plan racecard_20261112.html durchgang_20261112_*.json    # welche Rennen offen sind
python3 -I durchgang.py naechster racecard_20261112.html durchgang_20261112_*.json   # wann der nächste Durchgang fällig ist
python3 -I durchgang.py zusammenfuehren durchgang_20261112_1505.json --datum 2026-11-12 rennen_*.json
python3 -I durchgang.py markieren racecard_20261112.html markiert.html durchgang_20261112_*.json
python3 -I durchgang.py tabelle durchgang_20261112_*.json
```

## Value-Wetten-Dashboard (`value_bets.py`)

Simuliert die Value-Wetten über alle Renntage seit dem 18.10.2026 (`START_DATUM`, ab dann gibt es
Festkurse auf der Karte). Das Ergebnis ist **eine HTML-Datei wie die Racecard**:
`<BASE>/racecards/value_dashboard.html`. Sie wird bei jedem Lauf überschrieben, es gibt keine Tagesversionen
und keine Anzeige in Colab. In der Seite rechnet der Browser nach denselben Regeln wie `simulate`; ein Test
vergleicht beide Rechnungen über Node.

- **Eingaben je Tag:**
  - `racecards/racecard_YYYYMMDD_daten.json.gz` (ältere Tage `…_daten.json`), ersatzweise die HTML-Karte
    `racecard_YYYYMMDD.html` mit denselben Daten
  - `parquet/pmu_races/YYYYMMDD.parquet` mit dem Einlauf
- Tage ohne Einlauf bleiben offen und werden in der Kopfzeile genannt.
- **Pool:** alle Starter mit Festkurs Sieg und Wert ≥ 0. **Nichtstarter** (nach dem Bau der Karte zurückgezogen, `pmu_runners.status` bzw. `incident`
  NON_PARTANT): die Wette gilt als erstattet – kein Einsatz, kein Verlust; der Pick belegt seinen Platz in der Auswahl
  trotzdem (kein anderes Pferd rückt nach), bei den Kombiwetten zählt er nicht als qualifiziert.
- **Nur Vollblutrennen:** Rennen für Araber, Anglo-Araber und AQPS fallen ganz aus dem Pool (Sieg und Kombi) – erkannt
  am Bedingungstext in `pmu_races` (`c_conditions`: Stud-Book arabe/Anglo-Arabe, WAHO, sang arabe, „n'étant pas de
  race pur-sang“), an der Kategorie (`QUALIFICATION_ACCAF`) oder am Rennnamen (ARABIAN); `vb.ist_nicht_vollblut`.
- **Ansicht (für das Handy, eine Spalte):** oben der **Zeitraum** (Gesamt oder eine der letzten drei
  ISO-Kalenderwochen; jede Zeile in „Woche für Woche“ lässt sich ebenso antippen) und die **Strategie** (antippen
  klappt die Filter auf). Danach in dieser Reihenfolge: die Signale „Modell → Toto“ und „Sieger gegen
  Toto-Erwartung“ mit einer Lesart in einem Satz, „Woche für Woche“, „Bank & Ergebnis“ (Bank, Gewinn · ROI,
  Wetten / Tage, Kurs bis Start, Trefferquote Sieg und Platz, Edge Sieg), „Sieger kumuliert“ (echt gegen erwartet
  nach Festkurs und Modell), „Bank im Verlauf“ (x-Achse je Wette, Tag, Woche oder Monat) und die durchsuchbare
  Pick-Liste. Antippen eines Diagramms zeigt die Werte des nächsten Punkts. Bei einer Woche beginnt die Bank mit dem
  Stand zu Wochenbeginn. Die **Trefferquote Platz** zählt alle Picks unter den ersten 3, auch ohne Platzbein (anders
  als `place_rate` in Python, das nur Wetten mit Platzbein zählt).
- **Filter:** Einsatz, Wettart, faire Quote (Karte / Schatten), Mindest-Wert, Mindest-Kelly-Anteil, Höchstzahl je
  Veranstaltung (0 = alle), **höchstens 1 je Rennen** (aus / nach Kelly, Value, Value-Faktor oder Modell-Rang;
  `eins_je_rennen`, `je_rennen_nach`; Gleichstand: höherer Kelly-Anteil); **letzter Rang nur mit höchstem Kelly**
  (`grenzrang_kelly`: Pferde auf dem Rang „Modell-Rang bis“ nur mit dem höchsten Kelly-Anteil der gefilterten im Rennen;
  Vorgabe mit Rang bis 3 = Modell-Regel des Wett-Agenten); **Festkurs**, **FK-Rang relativ** und **Modell-Rang relativ**
  (`mr_rang_min/max`, `mrang_rk`: 0 = Modell-Favorit … 1 = letzter) je als Schieberegler mit zwei Griffen (von/bis;
  Festkurs 1–50 in 0,5er-Schritten, Enden = ohne Grenze; die beiden Ränge 0–1 in 0,1er-Schritten). **Festkurs ↔ Toto**
  (`fkt_klassen`, fünf Knöpfe, mehrere wählbar, Vorgabe alle): Abweichung des Festkurses vom Toto-Stand zur Zeit der
  FK-Abfrage (`fk.toto` der Karte) als z = (ln(FK/Toto) − μ) / σ, Klassen < −2σ, −2σ … −1σ, ±1σ, +1σ … +2σ, > +2σ;
  μ = −0,047, σ = 0,377 aus 10 Karten 23.11.–02.12.2026 (1 377 Starter; Anteile 1,9 / 13,0 / 71,0 / 11,5 / 2,6 %,
  Grenzen FK/Toto 0,45 · 0,65 · 1,39 · 2,03; `vb.FKT_MITTEL`, `vb.FKT_SD`). Ohne Toto-Stand fällt das Pferd heraus,
  sobald nicht alle Klassen gewählt sind. Der Toto-Abzug ist fest 18 %. Der Knopf „Default“ stellt die Vorgabe
  wieder her (siehe Regeln). Modus (`max`/`rank`/`rel`) und Top-Wert gibt es nur noch in Python (`vb.FilterConfig`).
- **Regeln** (Block unter der Strategie, `wettregel.regeln`): eine Tabelle mit allen Modell-Regeln, die der Wett-Agent spielt oder
  gespielt hat, mit Status (aktiv / nur Test / beendet) und Laufzeit: alle aktiven zusammen, Regel A/B (dazu Klasse A und
  B einzeln), Modell C, Modell C hinterer Rang (nur Test), Gold-Pferd, Rang 1 mit Value, alte Modell-Regel, zum Vergleich
  „Ohne Regel“. Status, Laufzeit und Definition kommen aus den Einträgen in `wettregel.json`; ein neuer Eintrag ändert
  Tabelle und Default von selbst. Der Infoknopf je Zeile zeigt Definition und Einsatz.
  - **Zeile antippen** wählt die Regel; Signale, Wochen, Bank, Verlauf, Picks und Toto-Teil zeigen dann nur ihre Wetten.
    Die Filter im Strategie-Kasten schränken zusätzlich ein.
  - **Default** (Knopf im Strategie-Kasten, Start der Seite) = alle aktiven Regeln mit dem Einsatz des Wett-Agenten
    (Einsatz „wie Wett-Agent“, `ab`: Klasse A max(⅛ Kelly, 1 %, 5 €), B und Gold min(max(⅛ Kelly, 1,5 %, 5 €), 3 %), Modell C (ab 24.12.2026) max(min(max(⅛ Kelly, 0,75 %), 1,5 %), 5 €), alte
    Regeln max(⅛ Kelly, 1 %, 5 €)).
  - Jede Regel ist für sich gerechnet (eigene Bank ab 1.000 €; `vb.regel_auswertung` / `regelAuswertung`: Wetten, ROI,
    Gewinn, Siege, Treffer- und Platzquote, ROI ohne die 3 größten Gewinne, Wochen im Plus, größter Rückgang, Ø Festkurs,
    Ø Toto-Endquote). Oben alle Renntage (Rückblick), darunter der **Vorwärtstest** nur der aktiven Regeln ab ihrem
    Start, Bank dort neu ab 1.000 €.
  - Auswahl: `vb.FilterConfig(regeln=("A", "B"))` / `regelZeilen` im Template, Klassen `vb.REGEL_TEILE`. Modell C und Gold
    zählen nur Pferde, die nicht schon A/B-Tipp sind, wie beim Wett-Agenten; ein Test hält beide gleich.
  - Die Frist der ehrlichen Bewertung im Toto-Teil gilt weiter für Regel A/B (ab 16.12.2026). Ist eine Regel gewählt, die
    später begann (auch der Default mit Modell C), trennt der Toto-Teil ab ihrem Start.
  - Rückrechnung 18.10.–15.12.2026 (1 € Sieg, 5 % Steuer, ohne Zinseszins): Regel A/B 411 Wetten, 115 Siege, +254,35 €
    (ROI +62 %), Klasse B 304 / 91 / +228,70 € (+75 %); `tests/test_regel_ab.py` mit `REGEL_AB_DASHBOARD=…/value_dashboard.html`.
- **Zum Toto ausgezahlt** (Kachel in „Bank & Ergebnis“): dieselben Picks und Einsätze, aber das Sieg-Bein zur
  Toto-Endquote statt zum Festkurs und ohne die 5 % Wettsteuer (beim Toto fällt keine an) (`totoErgebnis`); Gewinn, ROI und Unterschied zum FK. Ohne Toto-Endquote
  zählt der Festkurs, das Platz-Bein (Each-Way) bleibt beim Festkurs (keine Toto-Platzquoten im Pool).
  „Bank im Verlauf“ lässt sich ebenso auf „zum Toto“ umschalten (`totoVerlauf`: dieselben Wetten, Bank neu aufsummiert).
- **Modell-Rang:** Filter „Modell-Rang bis“ (`max_rang`, Vorgabe 0 = alle): nur Pferde, die das Modell im Rennen
  höchstens auf diesem Rang sieht (Rang der fairen Quote). Die Tabelle „Modell-Rang der Picks“ zeigt dieselbe
  Auswahl ohne Rang-Filter aufgeteilt in Rang 1–2, Rang ≥ 3 und Festkurs > 25 (Siege gegen Modell-Erwartung mit z,
  ROI 1 € Sieg zum Festkurs vor Steuer, beide Hälften) – Vorwärtstest der Regel „Value nur bei Modell-Rang 1–2“
  (Auswertung 18.10.–05.11.: Rang 1–2 34 Siege bei 32,9 erwartet, +67 %; Rang ≥ 3 9 bei 19,5, −49 %).
- **Kelly-Schwelle und je Veranstaltung (Tipps):** nur Starter mit Kelly-Anteil Wert ÷ (Festkurs − 1) ≥ Schwelle
  (`min_kelly`; bei ⅛ Kelly = Einsatz ≥ ⅛ der Schwelle von der Bank, 5 % ≙ 0,625 %) – so hängt die Zahl der Tipps
  davon ab, wie viel Value eine Veranstaltung bietet; danach mit „max. 1 je Rennen“ der beste je Rennen und höchstens
  N je Veranstaltung (Tag + Reunion), die mit dem höchsten Kelly-Anteil
  (`vb.FilterConfig(min_kelly=0.05, je_veranstaltung=7, eins_je_rennen=True)`, `vb.beste_je_veranstaltung`). Der Kelly-Anteil
  bevorzugt Value bei kürzeren Kursen – dort bestätigt die Kursbewegung bis zum Start das Modell am deutlichsten.
- **Tipps auf der Karte:** `racecard.run` und `racecard.festkurse_aktualisieren` ordnen je Veranstaltung alle
  Kandidaten nach derselben Regel (`vb.tipps_setzen`, Wert ≥ 0,2, höchstens 1 je Rennen; Starter: `power.tipp` mit Rang,
  Kelly-Anteil, Wert und Festkurs). Über jedem Rennen steht der dunkle Kasten „Tipps R…“ (antippen klappt auf) mit
  den Tipps über der Schwelle (höchstens N): Rennen, Pferd, Festkurs, Wert und Einsatz = Startbank × ⅛ × Kelly-Anteil
  in vollen Euro; am Pferd das Abzeichen „Tipp n · Einsatz“. Unten im Kasten wählt man **Kelly ≥** (Vorgabe 5 %) und
  **max.** je Veranstaltung (Vorgabe 7; beides im Browser gemerkt) und trägt die **Bank vor dem Renntag** ein (je
  Renntag im Browser gemerkt; ohne Eintrag gilt die zuletzt eingetragene). Klick auf eine Zeile springt ins Rennen. Qualifizieren sich mehrere Pferde eines Rennens, zählt nur das
  mit dem höchsten Kelly-Anteil; der Platz geht an das nächstbeste Pferd eines anderen Rennens (zwei Wetten im selben
  Rennen würden mit Kelly je Wette zu viel setzen).
- **Einsatz:** Kelly 1/8 bis 1/1, 10 € fest oder 1 % der Bank.
  - Grundlage ist immer die Bank zu Tagesbeginn.
  - Sieg- und Platzbein bekommen denselben Einsatz.
  - Je Bein werden 5 % Steuer abgezogen.
- **Kurs bis Start:** Festkurs gegen Toto-Endquote (`parquet/pmu_runners`, `odds_final` = letzte Siegquote vor dem
  Start). Weil Festkurs und Toto grundsätzlich verschieden liegen (Toto nach Abzug), zählt der Vergleich mit dem
  Schnitt aller Starter desselben Rennens: Kachel „Kurs bis Start“ (geometrisches Mittel, + = Picks wurden stärker
  gewettet als das Feld, mit z = Ø kurs_rel ÷ Standardfehler). Schnellstes ehrliches Signal, ob die Picks echten
  Wert haben.
- **Kursvorteil im Verlauf:** laufender Kursvorteil der Picks über die Wetten mit ±1 Standardfehler und derselbe
  Wert für den ganzen Pool (Wert ≥ 0) – nur in Python (`vb.kurs_verlauf`, `vb.kurs_kpis`), nicht mehr als Diagramm
  auf der Seite.
- **Modell → Toto (bereinigt):** „Kurs ±“ enthält einen Auswahleffekt – wir bevorzugen hohe Festkurse, also auch Fälle,
  in denen der Buchmacher danebenlag. Die Kachel „Modell → Toto“ prüft deshalb per Regression über die Picks des
  Filters (unabhängig vom Einsatz): log(Toto-End) = a + b1·log(Festkurs) + b2·log(Power-Chance), mit Power allein
  (`sieg_blind`, Power-Mischung vor Value) und robustem t (HC1); zweite Variante zusätzlich mit der Presse-Quote. t ≤ −2:
  Pferde, die das Modell bei gleichem Festkurs höher einschätzt, enden kürzer im Toto (`vb.modell_toto`). Die Karte
  zeigt t für den gewählten Zeitraum (Skala −4 … +4, Bereich unter −2 hervorgehoben), die Tabelle „Woche für Woche“ je
  Woche, beides ab 20 Picks mit Toto-Endquote. Den Verlauf je Renntag liefert `vb.modell_toto_verlauf`.
- **Faire Quote:** nur noch eine, die der Karte (Power-Mischung, mit Value, sobald übernommen) – sie bestimmt Wert,
  Rang, Top-Wert, Platzchance und Kelly. Karten vom 21.–23.10.2026 mischten noch die Morgenquote ein
  (`sieg_quelle` „morgen“/„mischung“): für sie rechnet das Dashboard mit `sieg_blind` (Power bzw. Power-Mischung
  ohne Morgenquote), damit die Historie durchgehend ohne Morgenquote bleibt. Gold-Filter und Umschalter gibt es
  nicht mehr.
- **Platzchance (Einlauf-Modell):** `einlauf.aus_historie(BASE)` schätzt die Exponenten λ₂ … λ₅ des Einlauf-Modells
  (Platz k: Chance ∝ p^λₖ unter den übrigen Pferden; λ = 1 wäre reines Harville, das Favoriten auf den hinteren
  Plätzen überschätzt) aus echten Einläufen: für die Modellchancen aus `power_oos.parquet` (gelernt auf der
  Validierung, geprüft auf dem Test), für den Markt aus den Endquoten (geprüft auf dem letzten Jahr). Bericht: λ je
  Platz, Log-Loss gegen Harville und die bisherige Vorgabe (0,8 / 0,65) sowie „Plätze erwartet gegen echt“ je Gruppe
  der Siegchance; gespeichert in `modelle/einlauf_lambda.json`. `vb.start(BASE)` rechnet die Platzchance aller Tage
  damit, jede neue Karte trägt die Werte in `params.einlauf`. Nach jedem `pm.trainieren` neu schätzen. Grundlage auch
  für die Kombiwetten (`einlauf.einlaeufe`: gezogene Einläufe für Couplé Placé, 2sur4, Quinté+).
- **Kombiwetten (Rückrechnung):** `kombi.rueckrechnung(BASE)` liest alle gespeicherten Karten (ganzes Feld mit
  Modellchance), die Toto-Endquoten (`pmu_runners`) und die PMU-Dividenden (`pmu_dividends`, NATIONAL-Pool, ohne NP
  und Rückzahlungen) und rechnet aus gezogenen Einläufen (Einlauf-Modell: Modell-λ für unsere Chance, Markt-λ auf die
  Toto-Endquote für die Sicht des Publikums) **Couplé Placé** (beide unter den ersten 3) und **2sur4** (beide unter
  den ersten 4) je Paar sowie **Quinté+** (ein Ticket aus den 5 Pferden mit der höchsten Modellchance, zum Vergleich
  die 5 Markt-Favoriten; gezahlt wird die höchste Stufe). Gewonnen hat eine Kombination, wenn die PMU sie listet.
  Bericht: Eichung (Treffer gegen erwartet), Auszahlungsfaktor c (≈ 1 − Abzug, aus den Gewinnpaaren), Einsatz auf
  der Gewinnkombination (Kapazität) und je Erwartungswert-Schwelle Tickets, Treffer, ROI mit 90-%-Intervall
  (Rennen als Cluster). Erwartungswert je Paar = P_Modell × c ÷ P_Publikum − 1; c wird aus denselben Rennen
  geschätzt – bei wenigen Tagen eine Rückrechnung, kein Beleg.
- **Kombi-Bereich (unter den Sieg-Picks, gleiche Handy-Ansicht):** Segment **Dreier** (Trio Ordre: die ersten drei in
  richtiger Reihenfolge), **Zwilling** (Couplé Gagnant), **Drilling** (Trio), **Platzzwilling** (Couplé Placé: zwei
  unter den ersten drei) und **2 aus 4** (Deux sur Quatre). Gespielt werden die Pferde mit **Rahmen** wie in der
  Racecard (Value-Faktor ≥ 1,05 silbern, ≥ 1,10 golden), **1 € je Kombination** (Dreier: alle Reihenfolgen, 3 Pferde =
  6 €; Drilling: 4 Pferde = 4 €; Paare: 3 Pferde = 3 €); unter 2 Pferden keine Kombiwette, Dreier/Drilling erst ab 3.
  „Qualifikation“ (antippen klappt auf): **Regel**, faire Quote (Karte / Schatten, für die Steller und „erwartet
  Modell“), **auch Value < 0** (Vorgabe aus: nur Pferde mit Rahmen und Value ≥ 0; an: auch Rahmen-Pferde mit Value < 0,
  in der Rennliste „(Value < 0)“), **Modell-Rang relativ** (Schieberegler von/bis, Modell-Rang im ganzen Feld, 0 =
  Modell-Favorit … 1 = letzter), **Modell-Rang bis (unter Rahmen)** (Vorgabe 2: höchstens so viele Rahmen-Pferde, die vom
  Modell am besten eingeschätzten unter ihnen; 0 = alle – mit 2 gibt es Dreier/Drilling nur mit Steller),
  **Festkurs ↔ Toto** (dieselben fünf Knöpfe wie bei den Sieg-Wetten, `C.fz`), 5 % Steuer.
  Beide Rang-Filter gelten für die Rahmen-Pferde, Steller kommen zusätzlich dazu. Regeln (seit 12/2026; die früheren Regeln nach Wert und fairer Quote sind entfernt):
  **Vollkombi Silber + Gold**, **Vollkombi nur Gold**, **Steller höchster Value-Faktor** (alle anderen mit Rahmen
  dazu), **Steller faire Quote Nr. 1** und **Steller beste faire Quote mit Value** (höchste faire Chance unter den
  Pferden mit Wert ≥ 0) – der Steller steht in jeder Kombination (Dreier: an beliebiger Stelle) und kommt auch ohne
  Rahmen dazu. Die Tabelle **„Regeln im Vergleich“** rechnet alle fünf; Antippen übernimmt die Regel. In der
  Rennliste ★ = Steller, (Gold)/(Silber) = Rahmen. Abgerechnet gegen die PMU-Dividenden (NATIONAL), nur in Rennen,
  in denen die Wettart abgerechnet ist. Sichten wie bei Sieg: Signal „Treffer gegen Festkurs-Erwartung“ (mit z),
  „Woche für Woche“, „Bank & Ergebnis“, „Treffer kumuliert“ (echt gegen erwartet Modell und Festkurs), „Bank im
  Verlauf“ und die Liste der Kombi-Rennen. Die Chancen der Kombinationen rechnet `kombi.dashboard_daten` aus gezogenen
  Einläufen (Modell: faire Chance mit Modell-λ; Festkurs: 1/FK der Karte normiert mit Markt-λ) für die Pferde mit
  Rahmen (höchstens 8 je Rennen, höchster Value-Faktor zuerst) plus die beiden möglichen Steller (nach dem Kartenbau
  Nichtstarter: keine); `kombiSim` in der Seite (SIM-Block, mit Node gegen Python getestet).
- **Kombiwetten (Vorwärtstest):** `vb.start(BASE)` rechnet mit `kombi.vorwaertstest` je Karte Couplé Placé und 2sur4
  so, wie man sie wetten würde: unsere Chance **nur aus dem Modell** (ohne Tagesquoten) bzw. aus der Schattenversion
  mit Prognose-Schicht, Publikum aus den **Festkursen der Karte** (`publikum="fk"`, Vorgabe; wahlweise der Toto-Stand
  der Karte, nie die Endquote) – nur als Preis, nicht als Teil unserer Chance –, Auszahlungsfaktor c je Tag als Median
  aus allen früher abgerechneten Rennen (ab 30; davor `kombi.KOMBI_C`: Couplé Placé 0,77, 2sur4 0,66); abgerechnet
  gegen die PMU-Dividenden. `kombi.rueckrechnung(BASE, publikum="fk")` rechnet die Rückrechnung ebenso. Auswertung je
  Woche (`kombiBlick` in der Seite): Tickets, Treffer gegen „erwartet Modell“ und „erwartet Publikum“, **Abschlag**
  (Treffer ÷ erwartet Modell − 1: wie stark das Modell seine Auswahl überschätzt) und ROI bei 1 € je Paar. Die Paare
  stehen weiter in den Seitendaten (`kombi`), das Dashboard zeigt sie in der Handy-Ansicht nicht mehr an. Noch kein
  Wettgeld.
- **Bahnprofil:** `bahn_profil.recherche(BASE)` (in Colab, braucht freies Internet) liest für alle Bahnen aus
  `boden_manuell.json` die Bahnbeschreibungen bei Turfoo und Zeturf, zieht die Sätze mit Zahlen heraus und erkennt
  Umfang, Zielgerade, Kurve, Profil und gerade Bahn → `BASE/bahn_profil_recherche.csv` zum Prüfen. Geprüfte Werte
  kommen in `bahn_profil.PROFIL` (je Bahn, bei mehreren Pisten je Piste); `bahn_profil.profil(bahn, parcours)` liefert
  sie mit Größenklasse. Für die Bahn-Merkmale in Version 20 (MERKMALE.md, Punkt 8).
- **Woche für Woche** (für die Picks des Filters, je ISO-Kalenderwoche und gesamt; `wochenBlick`): realisiertes
  **FK/Toto** (geometrisches Mittel Festkurs ÷ Toto-Endquote, blau = über der Schwelle (1 + 5 % Steuer) ÷
  (1 − Toto-Abzug), der Gewinnschwelle, falls die Toto-Endquote die wahre Chance wäre; Toto-Abzug fest 18 %), **Sieger gegen die Toto-Erwartung** (Σ (1 − Abzug) ÷ Toto-Endquote; die Karte oben
  nennt dazu z – liegt sie deutlich darüber, weiß das Modell mehr als selbst die Endquote) und **Modell → Toto** (t,
  je Woche ab 20 Picks). Diese Zahlen statt der Bank verfolgen: bei der Varianz einzelner Treffer sagt die Bank wenig.
- **Faire Quote: Berechnung im Verlauf:** Liste unter dem Bank-Diagramm und ◆-Marken darin (Werte beim Antippen) an jedem
  Renntag, an dem sich das Verfahren (z. B. Power → Power × Power-sieg → … × Value) oder der Trainingsstand von
  Power/Value geändert hat (`vb.aenderungen`). Neuere Karten schreiben dazu `modelle.faire_quote` (Quellen der
  Mischung, Schichten, κ, Trainingszeitpunkte); bei älteren wird das Verfahren aus den Starterdaten erschlossen.
- **Wettart:** Each-Way (Vorgabe: Sieg- und Platzbein mit gleichem Einsatz) oder nur Sieg (kein Platzbein), im
  Dashboard als Auswahl, in Python `vb.StakingConfig("kelly4", wettart="sieg")`.
- **Platzbein:** zum Festkurs Platz aus der Karten-JSON (`fk.platz`).
- **Hinweise:**
  - Die Kurse sind Festkurse zum `festkurse_stand`, keine Endkurse.
  - Unter etwa 30 Wetten ist das Ergebnis kaum belastbar.
  - Ein Wert über 3 ist oft ein Kursfehler.

```python
# Colab – nach dem Ergebnis-Abruf (pmu_races) einfach mitlaufen lassen
from google.colab import drive; drive.mount('/content/drive')
import value_bets as vb
vb.start()            # schreibt PT_tracking/racecards/value_dashboard.html

# ohne Datei, nur Zahlen:
pool = vb.load_folder(f'{vb.BASE_DRIVE}/racecards', f'{vb.BASE_DRIVE}/parquet/pmu_races')
res = vb.simulate(pool, vb.FilterConfig(minw=0.5, mode='max', mode_value=10), vb.StakingConfig('kelly4'))
res.kpi_dict['bank'], res.bets_df.head()
```

**Toto-Schattenmodus** (`toto_dashboard.py`, ab Arbeitspaket 4 des Toto-Plans): `vb.start` liest die Schattendateien
(`<BASE>/toto/schatten/`) und die Toto-Modelle (`<BASE>/toto/modelle/`) dazu. Der Abschnitt ganz unten (unter den
Picks) zeigt je 1 Einheit Sieg zur Endquote die Strategien A (Regel), B (Regel-Picks mit Toto-Value ≥ Schwelle B),
C (Toto-Kandidaten) und D (B plus Kandidaten außerhalb der Regel) für die eingestellte Regel, dazu unabhängig von der
Regel E (je Rennen Platz 1 von Modell 1, egal ob Toto-Value positiv) und F (je Rennen der höchste Toto-Kelly
= Toto-Value ÷ (Endquote-Prognose · Sieger-Abschlag − 1), nur wenn positiv), getrennt „seit“ der gültigen Einstellung
(`wettregel.frist_ab`) und „rückwirkend“; ein Verlauf zeigt den kumulierten Gewinn je Schattentag, ◆ markiert den
ersten Tag einer neu trainierten Modellversion; dazu die Modelle gegen ihre Platzhalter (Log-Loss gegen
Markt 2 min, Fehler der Endquote-Prognose), das Training (Versionen, Gewichte ± Standardfehler, auffällige Stufen) und
die Fristen (früher Anzeiger 4 Wochen nach dem ersten Training, Prüfzeit 12 Wochen). Schwellen aus `wettregel.json`
(`wettregel.schwellen`), im Dashboard zum Ausprobieren änderbar. Aus mit `PT2026_TOTO=0`; ein Fehler im Toto-Teil
lässt den Rest des Dashboards stehen. Tests: `pytest tests/test_toto_dashboard.py`.

**Modell 1 mit Anker „Markt + Power“** (`toto_modell.M1_ANKER`, ab v4): Bis v3 war der feste Ausgangswert von
Modell 1 log Power-Siegchance (Gewicht 1), der Markt (`l_toto`) eines der bestraften Merkmale (`M1_ALT`). Die Strafe
zog das Modell damit zu „nur Power“ hin, obwohl die Daten etwa gleich viel Gewicht auf Markt 2 min und Power legen;
in der Prüfung je Woche lag v3 in der Woche 14.–20.12. hinter Power und hinter dem Markt allein. Ab v4 bekommen log
Markt-Siegchance 2 min und log Power-Siegchance freie Gewichte ohne Strafe (in der Modelldatei unter `anker`), die
übrigen Merkmale (`M1_MERKMALE`: Value-Faktor, Schichten, Festkurs, Verlauf, Quotenfall, große Prise) kommen mit
Strafe darauf. Ohne Zusatzmerkmale ist Modell 1 damit genau „Markt + Power“; ein Merkmal bleibt nur, wenn es über den
Markt hinaus etwas weiß. Trainiert wird nur auf Rennen mit Toto-Quote 2 min bei allen Startern. Die rollierende
Prüfung rechnet Modell 1 wie bis v3 daneben (`log_loss.modell_alt`, `gegen_alt`; je Woche „M1 alt“ und
„M1 − M+Power“; im Trainingsprotokoll „M1 − M1 alt“). Alte Modelldateien ohne `anker` rechnen wie bisher.

Sofort eine neue Version trainieren, ohne auf Montag zu warten (Daten bis gestern; die Montagsregel zählt danach ab
dieser Version, am selben Tag trainiert der Tageslauf nicht noch einmal):

```
cd ~/pt2026 && git pull -q && ~/venv/bin/python toto_modell.py trainieren ~/drive/PT_tracking
```

**Modell 1 je Stärke der Strafe** (`toto_modell.strafen`): Die rollierende Prüfung von Modell 1 für mehrere
Vielfache der Strafe auf den Zusatzmerkmalen (`STRAFEN_FAKTOREN` ×1, ×4, ×16, ×64; ×1 = `M1_STRAFE`) und „nur Anker“
(Zusatzmerkmale praktisch 0, also Markt + Power über die Plätze 1–3), dazu „Markt + Power“ nur auf die Sieger und
Power, alles auf denselben Rennen. Je Testwoche und gesamt, dazu jede Spalte gegen „nur Anker“ mit z. Schreibt nichts:

```
cd ~/pt2026 && git pull -q && ~/venv/bin/python toto_modell.py strafen ~/drive/PT_tracking     # Daten bis gestern
```

**Modell 2 mit nichtlinearen Gliedern** (`toto_modell.M2_KURVE`, ab v4): Bis v3 rechnete
Modell 2 alle Merkmale geradlinig (`M2_LINEAR`); die Prüfung „wirkt jedes Merkmal geradlinig?“ fand in v2 und v3
dieselben Kurven (große Außenseiter enden über, Favoritenrang 3–5 und Steamer der letzten Minuten unter der Prognose,
|z| bis 5). Dazu kommen `l_toto_q` = (log Toto 2 min − 2,6)², `bew_5_2_neg` = fallender Teil von `bew_5_2_rel`,
`l_marktanteil` = log Marktanteil und `fav_rang_hinten` = max(0, Favoritenrang − 7), berechnet in `toto_modell.kurve`.
Die rollierende Prüfung rechnet das geradlinige Modell daneben (`pruefung.modell_2.fehler_alle.linear`,
`gegen_linear_alle`, `gegen_linear_sieger`; im Trainingsprotokoll „M2 − geradlinig“). Alte Modelldateien rechnen mit
ihren eigenen Merkmalen weiter.

**Prüfung je Testwoche** (`toto_modell.je_woche`, in `pruefung.je_woche` jeder neuen Version und im Dashboard unter
dem Toto-Training): Die rollierende Prüfung sagt jede Kalenderwoche ab der zweiten mit einem Modell aus allen Wochen
davor vorher. Je Woche stehen da, womit gelernt wurde (Tage, Rennen bzw. Starter davor), Log-Loss des Siegers von
Modell 1, Modell 1 wie bis v3 („M1 alt“), Power, Markt 2 min, Markt + Power und Endquote samt „M1 − Power“ und
„M1 − M+Power“, und der Fehler von Modell 2 (Modell /
geradlinig / Platzhalter, alle Starter und Sieger). Sofort aus den Daten, ohne zu trainieren und ohne zu schreiben:

```
cd ~/pt2026 && ~/venv/bin/python toto_modell.py wochen ~/drive/PT_tracking     # Daten bis gestern
```

Tests: `pytest tests/test_value_bets.py`. Mit `VALUE_BETS_DATA=<BASE>/racecards` und
`VALUE_BETS_RESULTS=<BASE>/parquet/pmu_races` laufen auch die Referenzzahlen vom 18.–20.10.2026 mit, zum
Beispiel ¼ Kelly → 2404,00 € bei 18 Wetten.

## Skill Rennkarten-Durchgang

`.claude/skills/rennkarten-durchgang-neu/` ist der qualitative Durchgang durch eine Rennkarte: Aus den Kandidaten
(Value mindestens 0 %) wählt er die Siegwetten zum Festkurs aus – je Kandidat Pro-Argumente, Gegenargumente und Fragezeichen,
Gesamturteil (Wette, kleine Wette, keine Wette) mit eigener Kursspanne. Dazu gehören `DATEN.md`,
`EINSICHTEN.md` (aus den Fällen verdichtete Gewichtung und typische Fehler), das Skript `scripts/blatt.py` (zieht die Fakten aus der HTML-Karte) und die Begriffe in
`GLOSSARY.md`. Die Fälle selbst liegen als Archiv in `docs/faelle_rennkarten_durchgang.md` und werden beim Durchgang
nicht gelesen. Automatisch läuft er über die Aufgabe „Racecard-Durchgang API“ (`claude_projekt/aufgabe_durchgang.md`).
Der frühere Skill `rennkarten-durchgang` (Prognose-Abgleich mit blinder JSON) ist entfernt (Git-Historie).

**Seit 11/2026 keine blinde Datei, seit 12/2026 auch keine Marktdatei mehr:** Die blinde `racecard_JJJJMMTT_claude.json` (alter Skill `rennkarten-durchgang`) entsteht nicht mehr (`racecard.CLAUDE_BLIND = False`), ebenso die Marktdatei `racecard_JJJJMMTT_markt.json` (`racecard.MARKT_DATEI = False`; einschalten mit `True`). Der Durchgang liest die Kartendaten. `tipp_auswertung` rechnet Prognose-Chance und -Rang ohne Marktdatei aus den Kartendaten (`claude_export.export_markt`), Hypothese H5 liest Prognose und Konsens direkt dort.

**Claude-Version der Karte** (`claude_export.py`): schreibt auf Wunsch die blinde `racecard_JJJJMMTT_claude.json`
(alle Daten ohne Markt- und Presseangaben) und die Marktdatei `racecard_JJJJMMTT_markt.json`; beides ist aus
(`racecard.CLAUDE_BLIND`, `racecard.MARKT_DATEI`), der Skill liest die Kartendaten.

**claude.ai:** Der Durchgang läuft nur über die automatische Aufgabe: Sie klont das Repo nach `/home/claude/pt2026` und
arbeitet nach `claude_projekt/aufgabe_durchgang.md`; `blatt.py` liest die Karte dabei über `karte.py` aus dem Repo.

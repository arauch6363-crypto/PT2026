# Lernschleife – Ergebnis Arbeitspaket 0 (17.12.2026)

Messungen vor dem Bau der Lernschleife (`docs/umsetzungsplan_lernschleife_2026-12-16.md`, AP 0). Daten:
Kartendaten, Durchgänge und Einlauf (`pmu_runners`) aus Drive für 01.12. und 04.–16.12.2026 (13 Renntage,
128 Rennen mit Durchgang, 347 Kandidaten). Auswertung: `lernschleife/ap0_teststaerke.py`.

## Kurzfassung

| Frage | Ergebnis | Folge für den Plan |
|---|---|---|
| Leck in den Kartendaten? | Keins gefunden | Ernte kann die Kartendaten aus Drive nehmen; ein Wächter prüft jede Datei |
| Tokens je Rennen | etwa 127 000 Durchgang, dazu etwa 130 000 je Rennen mit Wette (Prüfung) | 20 Rennen je Nacht ≈ 3 Mio. Tokens |
| Wie stark schwankt Claude allein (A/A)? | 3 von 20 Urteilen gedreht (15 %), Spanne im Mittel ±7 % | Rauschen ist groß; es bestimmt die nötige Zahl der Rennen |
| Trägt die Quotenbewegung als Ziel? | Ja: Tipps +0,27 gegen „nein“, auch bereinigt | M1 bleibt Hauptziel |
| Trägt „Lauf gegen den Markt“? | Kaum messbar (+0,04, Intervall schließt 0 ein) | M2 nur noch berichten, nicht als Ziel |
| Reichen 100 Rennen je Schritt? | Nein, nur für sehr große Effekte | ein Schritt etwa 200 Rennen (zwei Wochen) |

## 1. Leck-Prüfung

- **Code:** `festkurse_aktualisieren` rechnet die Historie nicht neu. Es ergänzt nur Festkurse und Toto offener
  Rennen sowie Nichtstarter. Rennen, die schon Festkurse haben, bleiben unverändert (`nur_fehlende`).
  `status` und `result` eines Rennens stammen aus dem Programm beim Bau am Morgen.
- **Daten:** Geprüft wurden die Karten vom 16.12. und 01.12. sowie die 7 Testsatz-Karten. Ergebnis: Kein Rennen ist
  über `PROGRAMMEE` hinaus, `result` ist leer, und es gibt keine Formzeile und keinen `laeufe_daten`-Eintrag ab dem
  Renntag. Am 01.12. lief ein Durchgang um 11:06, die Kartendatei wurde erst am Nachmittag (14:08 UTC) zuletzt
  geschrieben. Trotzdem stimmen für alle 15 Rennen die Festkurse der Kandidaten mit dem Durchgang überein, ebenso für
  alle 347 Kandidaten vom 01.–16.12. (100 %).
- Die letzte Fassung der Kartendatei eines Tages ist ein brauchbarer Kartenausschnitt für **alle** Durchgänge des
  Tages, auch für die vom Vormittag. Ältere Fassungen aus Drive sind nicht nötig.
- **Restrisiko:** Ein späteres `racecard.run` für einen vergangenen Tag würde die Historie neu rechnen und könnte
  `result`, `status` und Formzeilen vom Renntag enthalten. Die Datei vom 17.11. wurde am 02.12. noch einmal
  geschrieben (vermutlich nur die Umstellung auf `.gz`). Die Ernte braucht deshalb einen **Leck-Wächter**: Ein Rennen
  kommt nur in den Pool, wenn `status` = `PROGRAMMEE`, `result` leer und keine Formzeile ab dem Renntag datiert ist.
- **Nichtstarter** nach dem Durchgang ändern Modell-Chancen in der späteren Kartendatei. Ein solches Rennen wird im
  gepaarten Vergleich übersprungen.

## 2. Tokens

Gemessen wurde das blinde Nachspiel von 8 Rennen vom 15.12. mit dem Prompt aus `aufgabe_testsatz.md`, Modell Opus.

| Teil | Tokens je Aufruf | Spanne |
|---|---|---|
| Durchgang je Rennen | ≈ 127 000 | 121 000 – 139 000 |
| Prüf-Subagent je Rennen mit Wette | ≈ 130 000 | 123 000 – 137 000 |

- Bei etwa 20–25 % Rennen mit Wette sind es etwa 155 000 Tokens je Rennen. 20 Rennen je Nacht ergeben etwa
  3 Mio. Tokens, im Monat rund 90 Mio. Was das kostet, hängt vom Plan bzw. Tarif ab und ist hier nicht berechnet.
- Der feste Anteil ist der Skill: `SKILL.md`, `EINSICHTEN.md`, `DATEN.md` und `GLOSSARY.md` haben zusammen 68 000
  Zeichen (grob 20 000 Tokens). Sie werden in jedem Aufruf gelesen und bei jedem Werkzeugschritt erneut mitgerechnet
  (6–9 Schritte). Ein um ein Drittel kürzerer Skill dürfte etwa ein Fünftel der Tokens sparen. Das ist eine
  Schätzung, keine Messung.
- `GLOSSARY.md` macht ein knappes Drittel aus und enthält viel, was der Durchgang nicht braucht (Toto, Wettregel,
  Ergebnisanalyse). Das ist ein naheliegender erster Herausforderer: eine eigene, kurze Begriffsliste für den
  Durchgang.

## 3. A/A-Pilot: Live gegen Nachspiel

Gleiche 8 Rennen vom 15.12., gleicher Skill-Stand wie live (seit dem Durchgang nur Begriffe der Wettregel in
`GLOSSARY.md` geändert), gleicher Prompt, Prüf-Subagent für die beiden Wetten wie live.

| Rennen | Pferd | live | Nachspiel |
|---|---|---|---|
| R5C1 | 9 Dew Point | klein | nein |
| R5C6 | 2 Yellow Donuts | wette | nein |
| R5C8 | 9 Space Good | nein | klein |

- 17 von 20 Urteilen gleich, 3 gedreht (15 %; bei 20 Fällen liegt das wahre Maß irgendwo zwischen etwa 5 und 35 %).
  Zwei Drehungen gingen in Richtung strenger, eine in Richtung lockerer: kein erkennbarer fester Unterschied zwischen
  live und Nachspiel.
- Kursspannen: Mitte im Mittel 7 % verschoben, höchstens 20 %.
- Beide Prüf-Subagenten haben ihre Wette bestätigt (Crocus Borget, Boogie), wie live.
- **Folge:** Die Live-Ausgabe taugt als Vergleichswert (L5). Aber etwa jedes siebte Urteil dreht schon durch Zufall.
  Bei 100 Rennen sind das rund 40 gedrehte Urteile Rauschen, gegen die eine Änderung sich abheben muss. Für die
  Rauschgrenze δ braucht es die volle A/A-Prüfung mit etwa 40 Rennen. Der Pilot reicht nur für die Größenordnung.

## 4. Teststärke

Live-Durchgänge 01.–16.12., alle Kandidaten mit Festkurs und Endquote. b = ln(normierte End-Chance / normierte
Festkurs-Chance).

| | wette (20) | klein (31) | nein (296) |
|---|---|---|---|
| Quotenbewegung b | +0,33 | +0,32 | +0,06 |
| b bereinigt um die Quotenhöhe | +0,36 | +0,43 | +0,21 |
| Lauf gegen den Markt z | +0,04 | +0,17 | +0,08 |

- **Der Skill hat messbares Signal:** Tipps minus „nein“ in b: +0,27 (90 % über Tage: +0,17 … +0,35); bereinigt um
  die Quotenhöhe +0,19 (+0,08 … +0,30). Neben dem Modell-Value (stärkster Einfluss, +0,36 je Log-Einheit) bleibt für
  das Urteil „Tipp“ ein Zusatz von +0,12 (Standardfehler 0,06). Der Skill erkennt also früh etwas, das der Markt bis
  zum Start einpreist, und zwar mehr, als der Modell-Value allein zeigt.
- Die eigene Kante (Festkurs gegen Mitte der Kursspanne) hängt mit b zusammen (Korrelation +0,22; +0,18 … +0,27).
  M1b ist damit als stetiges Maß brauchbar.
- **Lauf gegen den Markt (M2)** trennt kaum (+0,04; −0,03 … +0,09; Korrelation mit der Kante +0,03). Als Ziel taugt
  M2 nicht. Bei diesen Fallzahlen ist es Rauschen.
- Alle Kandidaten haben im Schnitt positives b (+0,09, bereinigt +0,24). Festkurs-Kandidaten mit Value ≥ 0 werden bis
  zum Start also im Mittel kürzer. Das stützt die Wettregel und ist unabhängig vom Skill.
- **Erkennbare Effekte** (Simulation mit der Streuung von b, 15 % Rauschdrehungen, Herausforderer dreht 10 % der
  Urteile um eine halbe Stufe, Untergrenze des 90-%-Intervalls über 0):

| Effekt je gedrehtem Kandidaten | 100 Rennen | 200 Rennen | 400 Rennen |
|---|---|---|---|
| 0,1 | 15 % | 20 % | 34 % |
| 0,2 | 36 % | 55 % | 79 % |
| 0,3 | 57 % | 81 % | 98 % |

  Zum Vergleich: Der ganze Unterschied zwischen Tipp und „nein“ beträgt heute etwa 0,2–0,3. Eine Änderung, die
  10 % der Urteile dreht, muss also ungefähr so viel ausmachen wie der ganze Skill heute, um nach 200 Rennen sicher
  aufzufallen. Kleinere Verbesserungen sind mit vertretbarem Aufwand nicht von Rauschen zu trennen.

## Empfehlungen für den Plan

1. **Ein Schritt = etwa 200 nachgespielte Rennen** (zwei Wochen à 20 Rennen) statt 100. Frist bis zum Verwerfen:
   drei Wochen. (ändert L4, L8)
2. **M2 nur berichten**, nicht als Ziel und nicht als Leitplanke. (ändert L2)
3. **M1b als gleichwertiges Hauptziel** neben M1: Es zählt jede verschobene Spanne, nicht nur gedrehte Urteile.
4. **Live als Vergleichswert** (L5 wie empfohlen), dazu die volle A/A-Prüfung mit 40 Rennen beim Start von AP 2.
5. **Leck-Wächter** in `lernschleife/pool.py` (AP 1); Tage ab 15.11. lassen sich aus den vorhandenen Kartendaten in den
   Pool holen, ohne ältere Fassungen.
6. **Erster Herausforderer: Kürzung** (Ablation, z. B. kurze Begriffsliste statt ganzer `GLOSSARY.md`). Eine
   Vereinfachung muss nur „nicht schlechter“ sein, und sie senkt die Kosten jeder weiteren Prüfung.

# Umsetzungsplan: Selbstlernende Lernschleife für den Skill rennkarten-durchgang-neu (16.12.2026)

Ergebnis eines Gesprächs am 16.12.2026. Der Nutzer will die bestehende Ergebnisanalyse (ADR 0003) durch eine
selbstlernende Schleife ersetzen, die den Skill `rennkarten-durchgang-neu` schrittweise verbessert (Hill Climbing).
Startpunkt ist der heutige Skill. Dieser Plan dokumentiert nur; umgesetzt wird erst nach Freigabe. Die offenen
Entscheidungen stehen am Ende als Fragen (L1–L12) mit Empfehlung. Grundsatzentscheidung: ADR 0005 (vorgeschlagen).

**Stand 17.12.2026:** Arbeitspaket 0 ist erledigt (`docs/lernschleife_ap0_ergebnis_2026-12-17.md`): kein Leck in den
Kartendaten; etwa 127 000 Tokens je Rennen plus etwa 130 000 je Rennen mit Wette; im A/A-Pilot drehten 3 von 20
Urteilen schon durch Zufall; die Quotenbewegung trennt Tipps klar von „nein“, der Lauf gegen den Markt kaum. Daraus
geändert: M2 wird nur berichtet, M1b ist gleichwertiges Hauptziel, ein Schritt umfasst etwa 200 Rennen (zwei
Wochen), der Abschnitt „Wöchentlich“ läuft deshalb alle zwei Wochen. Die Empfehlungen zu L2, L4 und L8 sind
entsprechend angepasst.

**Stand 17.12.2026, abends:** Arbeitspaket 1 ist erledigt (`docs/lernschleife_ap1_ergebnis_2026-12-17.md`): Pool mit
Leck-Wächter und fester Aufteilung, Messgrößen mit Bootstrap über Renntage, tägliche Ernte im Tagesablauf. Startpunkt
des Champions (128 Rennen, 01.–16.12.): Trennung Tipp − nein in b +0,27 (90 %: +0,17 … +0,35), Korrelation e mit b
+0,22. Neu: Jede Durchgang-Datei trägt `skill_fassung`, weil sich der Skill auch im Dezember mehrfach geändert hat.
Die Rekonstruktion beginnt am 01.12. statt am 15.11.

## Ziel

Der Skill soll sich ohne tägliche Handarbeit verbessern, gemessen an dem, was der Markt nach dem Durchgang tut und
wie die Pferde laufen, nicht am Zufall einzelner Sieger. Jede Änderung wird an Rennen geprüft, aus denen sie **nicht**
stammt. Einfachere Fassungen des Skills haben Vorrang, weil jede Zeile in jedem Durchgang Tokens kostet und
Überanpassung meist als zusätzliche Regel hereinkommt.

## Befunde, auf denen der Plan beruht

- **Die heutige Schleife zieht nur in eine Richtung.** Zehn analysierte Tage (15.–24.11.), 36 Vorschläge, davon 35
  angenommen (31 ja, 4 geändert, 1 nein). ADR 0003 erlaubt einen Vorschlag aus einem einzigen Fall, die Gegenprobe
  sieht nur Verlierer desselben Tages per Textmuster. Regeln kommen hinzu, gestrichen wird praktisch nie: Das ist die
  Überanpassung, die die neue Schleife vermeiden soll.
- **Sieg/Niederlage trägt zu wenig Signal.** Kandidatenprotokoll 22.–24.11.: 76 Kandidaten, davon 6 „wette“
  (2 Sieger), 11 „klein“ (3), 59 „nein“ (3). Wer an Siegen optimiert, klettert im Rauschen.
- **Die Infrastruktur für blindes Nachspielen gibt es schon:** `testsatz.py ausschnitt` (Kartenausschnitt je Rennen),
  `blatt.py`, `durchgang.py pruefen`, der Subagenten-Prompt in `claude_projekt/aufgabe_testsatz.md` und die Kennungen
  in jedem Urteil. `kandidaten.csv` trägt Festkurs, Kursspanne, Modell- und Marktchance und Endquote je Kandidat.
- **Kein Token-Maß:** Was ein Durchgang je Rennen kostet, ist nirgends protokolliert.
- **Die Karte des Tages wird im Lauf des Tages neu geschrieben** (`festkurse_aktualisieren`). Ob ein später Stand
  von `racecard_JJJJMMTT_daten.json.gz` schon Ergebnisse oder Endquoten früherer Rennen desselben Tages enthält,
  ist nicht geprüft (Arbeitspaket 0).

## Grundsätze

1. **Champion und Herausforderer.** Champion ist der Skill auf `main`; er läuft live. Ein Herausforderer ist der
   Champion mit **genau einer** Änderung auf einem eigenen Branch. Es läuft immer nur ein Herausforderer, damit der
   beste von vielen Versuchen nicht schon durch Zufall gut aussieht.
2. **Gepaart vergleichen.** Herausforderer und Champion urteilen über dieselben Rennen mit demselben Kartenstand. Es
   zählt der Unterschied je Rennen; Rennen, in denen beide gleich urteilen, tragen nichts bei.
3. **Getrennte Rennen.** Jedes Rennen gehört dauerhaft zu genau einem Teil: Ideen-Pool, Prüf-Pool oder Tresor.
   Ideen entstehen nur aus dem Ideen-Pool, geprüft wird nur am Prüf-Pool, der Tresor bleibt für die Monatsprüfung.
4. **Ungleiche Hürden.** Eine Vereinfachung muss nur „nicht schlechter“ sein, eine Ergänzung „klar besser“.
5. **Mutige Schritte.** Auch bei etwa 200 Rennen je Prüfung sind nur kräftige Effekte erkennbar (AP 0). Feine Umformulierungen
   lassen sich nicht vom Rauschen trennen und werden nicht geprüft; eine Änderung streicht, verschiebt eine Schwelle
   deutlich oder fügt eine klar umrissene Regel hinzu.
6. **Der Mensch merged.** Die Schleife entscheidet nach Regel und legt einen PR an; der Nutzer merged (L1).

## Metriken

Begriffe je Kandidat i eines Rennens (Kandidat = Value ≥ 0 %, wie heute):

- **Festkurs-Chance** p_fk,i: 1/Festkurs beim Durchgang, über alle Starter des Rennens auf Summe 1 normiert.
- **End-Chance** p_end,i: 1/PMU-Endquote, ebenso normiert (nimmt die Toto-Marge heraus).
- **Quotenbewegung** b_i = ln(p_end,i / p_fk,i). Positiv: Der Markt hat die Chance nach dem Durchgang erhöht, die
  Quote ist gefallen.
- **Urteilsgewicht** u_i: wette 1, klein 0,5, nein 0.
- **Eigene Kante** e_i = ln(p_skill,i / p_fk,i) mit p_skill,i = 1 / Mitte der Kursspanne. Gilt auch für „nein“, denn
  jeder Kandidat hat eine Spanne.
- **Lauf gegen den Markt** z_i = g_i − E[g | p_fk,i, Feldgröße], g_i = Anteil der geschlagenen Gegner
  ((n − Platz) / (n − 1)), Erwartung aus der Historie (`pmu_runners`) nach Chance-Klasse und Feldgröße. Das ist
  „Platzierung im Vergleich zum Festkurs-Rang“, bereinigt darum, dass Favoriten ohnehin vorne landen.

Kennzahlen, je Rennen r gepaart (H = Herausforderer, C = Champion):

| Kennzahl | Formel je Rennen | Rolle |
|---|---|---|
| **M1 Quotenbewegung** | Σ_i (u_i^H − u_i^C) · b_i | **Hauptziel** |
| **M1b Kante gegen Bewegung** | Σ_i (e_i^H − e_i^C) · b_i | **Hauptziel** (gleichwertig mit M1) |
| M2 Lauf gegen den Markt | Σ_i (u_i^H − u_i^C) · z_i | nur berichtet (AP 0: trennt kaum) |
| M3 Ertrag | Gewinn zum Festkurs mit Einsatz nach `wettregel.json` | nur berichtet, monatlich |
| **M4 Tokens** | Tokens je Rennen (Durchgang + Prüf-Subagent) | Nebenbedingung |

Warum M1 an erster Stelle: Die Quotenbewegung streut weit weniger als Sieg/Niederlage und zählt für jeden
Kandidaten, nicht nur für Tipps. Sie misst, ob der Durchgang früh erkennt, was der Markt später einpreist. Sie misst
**nicht** den Ertrag. Ob das reicht, zeigt M3 über Monate. Vorbehalt: Festkurs (Buchmacher) und Endquote (PMU-Toto)
sind verschiedene Märkte. Darum wird jede Seite für sich normiert; ein fester Unterschied fällt im gepaarten
Vergleich heraus.

## Pool und Aufteilung

- **Ernte täglich** auf der VM, ohne LLM: je Rennen mit mindestens einem Kandidaten den Kartenausschnitt **ohne
  Wissen aus dem Rennen** (AP 0: die letzte Kartendatei des Tages taugt, geprüft vom Leck-Wächter), die
  Live-Ausgabe des Champions mit ihrer Skill-Fassung und am Morgen danach Einlauf und Endquoten. Ablage
  `<BASE>/lernschleife/pool/tage/JJJJMMTT.json` und `<BASE>/lernschleife/pool/karten/JJJJMMTT/<race_id>.json.gz`.
- **Aufteilung** fest per Hash der race_id: Ideen-Pool 50 %, Prüf-Pool 35 %, Tresor 15 % (L3). Der Hash macht die
  Zuordnung unabhängig davon, was im Rennen passiert ist.
- Rennen vor dem Start der Schleife: rekonstruiert ab 01.12. (AP 1). Ältere Tage zeigen einen anderen Skill; sie
  lassen sich für Fehlerbilder mit `pool.py ordner` nachernten.
- Verglichen wird ein Herausforderer nur mit Live-Urteilen derselben Champion-Fassung (`skill_fassung`).

## Ablauf

### Nachts (Aufgabe „Lernschleife nachts“, Claude Code, geplant)

1. Die bis zu 20 Prüf-Pool-Rennen des Tages bestimmen (L4).
2. Je Rennen ein Subagent mit dem Skill **des Herausforderers** (Branch ausgecheckt), Prompt wie in
   `aufgabe_testsatz.md` Schritt 2, Prüf-Subagent wie dort. Urteile werden nie nachgebessert.
3. Ausgaben und Tokens ablegen (L6). Kein Einlauf, keine Bewertung: Die Läufe bleiben blind.

Vergleichswert ist die Live-Ausgabe des Champions für dasselbe Rennen (L5).

### Alle zwei Wochen (Aufgabe „Lernschleife Woche“, Name bleibt)

1. **Bewerten** (`lernschleife/vergleich.py`): M1, M1b, M2, M4 über alle gepaarten Rennen des Herausforderers.
   Bootstrap über Renntage (Rennen eines Tages hängen über Boden und Bahn zusammen), 90-%-Intervall.
2. **Entscheiden** nach der Annahmeregel (unten). Ergebnis: angenommen, verworfen oder weiter (höchstens eine
   weitere Woche, Frist unten).
3. Angenommen: PR gegen `main` mit Änderung, Kennzahlen, Rennen mit gedrehtem Urteil und Testsatz-Ergebnis.
   Verworfen: Eintrag in `lernschleife/ideen.csv` mit Kennzahlen; die Idee kommt nur mit neuem Beleg wieder.
4. **Nächster Herausforderer**: die oberste Idee aus `ideen.csv` als Textänderung auf einem neuen Branch, geschrieben
   nach `.claude/skills/writing-for-agents/SKILL.md` und `LERNSCHLEIFE.md` (Kennungen, Auslöser in `blatt.py`).

### Monatlich (zusammen mit dem Monatstraining)

- **Tresor**: Champion gegen den Champion von vor vier Wochen auf 40 Tresor-Rennen, beide nachgespielt. Zeigt, ob die
  Schleife wirklich besser wird oder nur wandert. Ist der alte Stand besser, wird das dem Nutzer vorgelegt.
- **Vorwärts**: M3 und M1 der Live-Durchgänge je Skill-Version (Commit im Durchgang).
- **A/A-Prüfung**: alle zwei Monate den Champion gegen sich selbst auf 40 Rennen nachspielen; liefert die
  Rauschgrenze δ neu.

## Annahmeregel

- **Vereinfachung** (Herausforderer kürzer, keine neue Kennung, kein strengeres Veto): angenommen, wenn die untere
  Grenze des 90-%-Intervalls von ΔM1 und von ΔM1b über −δ liegt.
- **Ergänzung oder Verschärfung**: angenommen, wenn die untere Grenze von ΔM1 oder ΔM1b über 0 liegt, die andere
  nicht unter −δ fällt und M4 höchstens 10 % steigt.
- **Leitplanken**, für beide Arten:
  - Testsatz (ADR 0002) ohne Kippfall von „stabil richtig“ auf „mehrheitlich falsch“. Ein Kippfall wird dem Nutzer
    gezeigt; er entscheidet (L7).
  - Tipp-Anteil (wette + klein unter den Kandidaten) zwischen der Hälfte und dem Doppelten des Champions.
  - `durchgang.py pruefen` „ok“ in mindestens 95 % der Läufe.
- **Frist**: Nach drei Wochen (etwa 300 Rennen) ohne Annahme wird verworfen. „Kein Effekt“ ist ein Ergebnis.
- δ = halbe Breite des 90-%-Intervalls aus der A/A-Prüfung.

## Ideenquellen

Alle Quellen sehen nur den Ideen-Pool, nie Prüf-Pool oder Tresor. Jede Idee landet als Zeile in
`lernschleife/ideen.csv` (Quelle, Hypothese, Art streichen/ändern/neu, betroffene Kennung, Vorprüfung, Status).

1. **Ablation**: jede Kennung testweise streichen, zuerst die selten zitierten und die langen. Braucht keine
   Kreativität, spart Tokens; eine Regel, deren Streichung nicht schadet, fällt.
2. **Regelstatistik**: aus `regelprotokoll.csv` und `kandidaten.csv` Kennungen, deren Urteile eine negative
   Quotenbewegung haben (ausschlaggebend für „wette“, aber b < 0), führen zu Vorschlägen zum Abschwächen. Kennungen,
   die kaum ein Urteil entscheiden, werden zu Kandidaten zum Streichen.
3. **Fehlerbilder**: Ein Ideen-Agent bekommt Gruppen von Ideen-Pool-Rennen, in denen sich der Markt stark gegen das
   Urteil bewegt hat (wette mit b ≪ 0, nein mit b ≫ 0), dazu Gegenbeispiele mit demselben Merkmal ohne Bewegung.
   Er formuliert eine Regel nur, wenn sie mehrere Fälle erklärt; ein Einzelfall genügt nicht mehr.
4. **Recherche (Fachliteratur, Praxis)**: Literatur zu Pferdewetten und Handicapping liefert Hypothesen, die die
   Daten des Repos allein nicht nahelegen. Startpunkte: Benter (1994, zweistufiges Modell mit Markt als Merkmal;
   schon Grundlage des Toto-Modells), Bolton & Chapman (1986, multinomiales Logit), Hausch, Ziemba & Rubinstein
   (1981) und Thaler & Ziemba (1988) zur Effizienz von Totomärkten, Snowberg & Wolfers (2010) zum
   Favoriten-Außenseiter-Effekt, dazu Praxisliteratur zu Tempo, Startboxen, Bodenvorlieben und Stallform. Recherche
   läuft mit dem Skill `research` und landet als Notiz unter `docs/recherche/`. Literatur sagt meist, was der Markt
   **im Mittel** falsch bewertet; das ist oft schon eingepreist oder gilt nicht in Frankreich. Darum gilt für jede
   Recherche-Idee dieselbe Vorprüfung wie unten. Für die Schleife selbst ist auch Literatur zur Prompt-Optimierung
   nützlich (LLM als Optimierer, z. B. OPRO, DSPy, TextGrad): wie man Änderungen erzeugt und Überanpassung vermeidet.
5. **Durchsicht des Nutzers**: bleibt eine bevorzugte Quelle (oben in der Warteschlange), muss aber den Prüf-Pool
   bestehen wie jede andere Idee.
6. **Billige Vorprüfung in Python**: Lässt sich die Bedingung einer Idee aus der Karte rechnen (z. B. „über
   Siegmarke“, „Trainerwechsel“, „Pause > 90 Tage“), prüft `hypothesen_backtest.py` sie zuerst auf der Historie
   (bedingtes Logit gegen den Markt). Nur was dort ein Zeichen in die behauptete Richtung zeigt, wird Herausforderer.
   Das verwirft den Teil von ADR 0003, der einen Backtest vor der Entscheidung ablehnt.

Reihenfolge der Warteschlange: Nutzer-Ideen, dann Ablation (bis jede Kennung einmal geprüft ist, danach im Wechsel),
dann Ideen mit bestandener Vorprüfung nach Stärke des Zeichens.

## Schutz gegen Überanpassung

| Gefahr | Schutz |
|---|---|
| Regel passt nur auf die Fälle, aus denen sie stammt | Ideen- und Prüf-Pool getrennt |
| Bester von vielen Versuchen sieht zufällig gut aus | ein Herausforderer zugleich, feste Frist |
| Skill wächst mit jeder Lehre | ungleiche Hürden, Ablation, Token-Grenze |
| Rauschen von Claude selbst | A/A-Prüfung, Rauschgrenze δ |
| Schleife wandert, statt zu steigen | Tresor-Vergleich monatlich |
| Ergebnis sickert ins Nachspiel | Leck-Wächter in der Ernte, Leck-Prüfung (Arbeitspaket 0) |
| Ziel misst etwas anderes als Ertrag | M3 vorwärts je Version, monatlich berichtet |
| Skill wird unbemerkt strenger | Leitplanke Tipp-Anteil |

## Was bleibt, was fällt weg

**Bleibt:** Kennungen und ihre Regeln in `LERNSCHLEIFE.md`; `durchgang.py pruefen`; `blatt.py`; Testsatz als
Leitplanke; `kandidaten.csv` und `regelprotokoll.csv` (werden von der Ernte weiter gefüllt); die Durchsicht mit dem
Nutzer als Ideenquelle.

**Fällt weg** (nach Freigabe, wenn die Schleife läuft):
- Aufgabe „Ergebnisanalyse“ (`claude_projekt/aufgabe_ergebnisanalyse.md`) und der Skill `ergebnis-analyse` in der
  heutigen Form. Teile davon (Regelzuordnung, Rückschau, Schreiben für den Durchgang) gehen in den Ideen-Agenten.
- Seite „Ergebnisanalyse“ mit Entscheidung je Vorschlag; an ihre Stelle tritt der Wochen-PR.
- „Ein Fall genügt“, Gegenprobe per Textmuster am selben Tag, Drift als Alarm (wird Leitplanke).
- `vorlaeufig` in `EINSICHTEN.md` verliert seinen Sinn: Eine Einsicht ist geprüft oder nicht im Skill.

**Umgedeutet:** ADR 0002 (Skill am Urteil des Nutzers gemessen) wird Leitplanke statt Ziel; ADR 0003 wird durch
ADR 0005 ersetzt.

## Arbeitspakete

### AP 0 – Messen, bevor gebaut wird

- **Leck-Prüfung**: Enthält ein späterer Stand der Kartendaten Endquote, Platz oder Rennkommentar eines schon
  gelaufenen Rennens desselben Tages? Falls ja, muss der Ausschnitt zum Zeitpunkt des Durchgangs gezogen werden.
- **Tokens**: Was kostet ein Durchgang je Rennen (mit Prüf-Subagent)? Quelle: Nutzungsangabe des Agent-Ergebnisses;
  fehlt sie, Schätzung aus Länge von `SKILL.md` + `EINSICHTEN.md` + `DATEN.md` und Zahl der Blatt-Aufrufe.
- **A/A**: 40 Rennen aus dem Bestand vom Champion nachspielen und mit den Live-Ausgaben vergleichen. Liefert δ und
  zeigt, ob Live-Ausgaben als Vergleichswert taugen (L5).
- **Teststärke**: aus der Streuung von M1 je Renntag abschätzen, ab wie vielen Rennen ein Effekt welcher Größe
  erkennbar ist. Daraus die Zahl der Rennen je Nacht (L4).

### AP 1 – Pool und Metriken (ohne LLM) – erledigt 17.12.

- `lernschleife/pool.py`: Ernte auf der VM, Aufteilung per Hash, Rekonstruktion der Tage ab 15.11.
- `lernschleife/metriken.py`: p_fk, p_end, b, e, z, M1–M4. Erwartungstabelle für z aus `pmu_runners`.
- Einbau der Ernte in `tagesablauf` (VM); Tests nach `tdd`.
- Erste Auswertung des Live-Champions über alle Tage seit 15.11.: Wo liegt M1 heute? Das ist der Startpunkt.

### AP 2 – Nachspielen

- `claude_projekt/aufgabe_lernschleife_nachts.md`: Prompt wie Testsatz, Skill-Pfad des Herausforderers,
  Token-Erfassung, Ablage.
- Geplante Aufgabe in Claude Code anlegen (vom Nutzer).

### AP 3 – Vergleich und Annahme

- `lernschleife/vergleich.py`: gepaarter Vergleich, Bootstrap über Renntage, Annahmeregel als Code (nicht als
  Ermessen der Aufgabe), Bericht als Markdown für den PR.
- `claude_projekt/aufgabe_lernschleife_woche.md`.

### AP 4 – Ideen

- `lernschleife/ideen.csv` mit Startbestand: Ablation aller Kennungen, offene Hypothesen aus
  `hypothesen_backtest.py` (H1–H9), erste Recherche-Runde.
- Ideen-Agent (Fehlerbilder, Regelstatistik) als Teil der Wochenaufgabe.
- Anbindung `hypothesen_backtest.py` als Vorprüfung.

### AP 5 – Umstellung

- ADR 0005 annehmen, ADR 0003 auf „ersetzt“ setzen, ADR 0002 Nachtrag.
- Aufgabe „Ergebnisanalyse“ abschalten, Skill `ergebnis-analyse` umbauen oder entfernen.
- Begriffe (Champion, Herausforderer, Ideen-Pool, Prüf-Pool, Tresor, Quotenbewegung, Rauschgrenze) in `GLOSSARY.md`.
- `LERNSCHLEIFE.md` des Skills anpassen (Regel erst nach Prüf-Pool, nicht nach zwei Fällen).

### AP 6 – Monatsprüfung

- Tresor-Vergleich, M3 je Version, A/A-Wiederholung; Einbau neben `monatstraining.py`.

## Offene Fragen an den Nutzer (mit Empfehlung)

- **L1 Wer übernimmt?** Empfehlung: Die Schleife entscheidet nach Regel und legt den PR an, der Nutzer merged.
  Automatisches Mergen erst, wenn drei Monate lang kein PR abgelehnt wurde.
- **L2 Hauptziel.** Empfehlung: M1 und M1b (Quotenbewegung nach Urteil und nach Kursspanne); M2 und Ertrag nur
  berichtet (AP 0: M2 trennt kaum).
- **L3 Aufteilung.** Empfehlung: 50 / 35 / 15 (Ideen / Prüf / Tresor).
- **L4 Rennen je Nacht.** Empfehlung: 20 (etwa 3 Mio. Tokens je Nacht laut AP 0); ein Schritt sammelt etwa 200
  Rennen.
- **L5 Vergleichswert.** Empfehlung: die Live-Ausgabe des Champions, sofern die A/A-Prüfung keinen festen Unterschied
  zwischen Live und Nachspiel zeigt; sonst beide nachspielen (doppelte Kosten).
- **L6 Ablage der Nachspiel-Ausgaben.** Empfehlung: im Repo unter `lernschleife/laeufe/<herausforderer>/` (klein,
  versioniert, für den Wochen-PR greifbar) statt in Drive.
- **L7 Testsatz-Kippfall.** Empfehlung: blockiert die Annahme nicht automatisch, sondern geht als Frage in den PR.
  Das Urteil des Nutzers ist dann ein Beleg, kein Veto.
- **L8 Rhythmus.** Empfehlung: Entscheidung jeden zweiten Sonntag, neuer Herausforderer ab Montag.
- **L9 Recherche.** Empfehlung: eine Recherche-Runde je Monat (ein Thema, Notiz unter `docs/recherche/`), Ideen
  daraus in die Warteschlange.
- **L10 Ergebnisanalyse bis zur Umstellung.** Empfehlung: ab sofort aussetzen; die offenen Tage ab 25.11. erntet AP 1
  in den Ideen-Pool.
- **L11 Herausforderer live wetten?** Empfehlung: nein. Gewettet wird nur nach dem Champion.
- **L12 Durchsicht.** Empfehlung: Durchsichten bleiben, ihre Fälle werden Ideen und weiter Testfälle der Leitplanke.

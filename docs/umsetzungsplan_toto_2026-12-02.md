# Umsetzungsplan: Toto-Quotenverlauf, zwei Modelle und Schattenmodus (02.12.2026)

Ergebnis einer Befragungsrunde (grilling) am 02.12.2026; vom Nutzer Punkt für Punkt entschieden. Dieser Plan
dokumentiert nur. Umgesetzt wird erst nach Freigabe.

**Stand 06.12.2026:** Arbeitspaket 1 (Erfassung) ist umgesetzt. Ergänzt um das Aufsetzen auf der Wettregel
(Q26–Q30), den Quotenfall außerhalb der Regel (Q31–Q32, Q34) sowie das Erfolgskriterium und die gültige
Einstellung in `wettregel.json` (Q33a–Q33c, Q35–Q37), alles vom Nutzer am 06.12.2026 entschieden. Arbeitspaket 2
(Schattenmodus mit Platzhaltern) ist ebenfalls am 06.12.2026 umgesetzt (`toto_schatten.py`), dabei hat der Nutzer
den Entscheidungszeitpunkt auf 2 min vor dem Start gelegt und das Nachtragen der Ergebnisse gestrichen (Q38–Q39);
danach die Merkmale ergänzt (Q40–Q41). Vor Arbeitspaket 3 wurde die Konzeption von Modell 1 und 2 noch einmal
geprüft; der Nutzer hat am 06.12.2026 alle Punkte der Prüfung übernommen (Q42–Q49).

**Stand 07.12.2026:** Nach dem Refactor in PR #310 (`wettregel.py`, `karte.py`, `tagesergebnis.py`) nachgezogen:
Arbeitspaket 3 liest Ergebnisse und Karten-Werte über die neuen Module, und eine reine Einsatz-Änderung in
`wettregel.json` setzt die Frist nicht neu in Gang (Q50–Q52, vom Nutzer am 07.12.2026 entschieden).
Danach die ersten drei Toto-Tage (04.–06.12.) gegen Endquote und Einlauf geprüft (Q53–Q57, vom Nutzer am
07.12.2026 übernommen), und nach Sichtung der ersten Schattendatei die Power-Siegchance genauer gemacht (Q58).

**Stand 08.12.2026:** Modell 1 wird als Rang-Logit über die Plätze 1–3 trainiert (Q59). Arbeitspaket 3 (Training)
ist umgesetzt (`toto_modell.py`, Einbau in `tagesablauf.morgen`); was dabei festgelegt wurde, steht unter
„Umsetzung Arbeitspaket 3“.

**Stand 09.12.2026:** Erstes Training auf Wunsch des Nutzers vorgezogen (statt 11.12., ändert Q10): **v1** am 09.12.
auf der VM von Hand mit den Tagen 04.–08.12. abgelegt; die Automatik trainiert damit erst wieder am Montag, 14.12.
(v2), der frühe Anzeiger (Q33b) liegt am 06.01.2027. Kennzahlen von v1: 58 Rennen, Modell 1 gegen
Markt 2 min −0,053 (z −0,6), Modell 2 gegen Platzhalter −0,033 (z −6,5), Sieger-Abschlag 0,970. Arbeitspaket 4
(Dashboard) ist umgesetzt (`toto_dashboard.py`, Abschnitt im Value-Dashboard), siehe „Umsetzung Arbeitspaket 4“;
dazu die Prüfung „wirkt jedes Merkmal geradlinig?“ im Training und ADR 0004 zum Schattenmodus. Damit sind alle
Arbeitspakete umgesetzt; offen bleiben die „Offenen Punkte für später“.

**Stand 11.12.2026:** Abgleich mit Benter (zweistufiges bedingtes Logit, Markt als Merkmal, Hürde Markt allein): Der Aufbau entspricht ihm. Umgesetzt wird daraus λ_k je Stufe im Rang-Logit von Modell 1 (Q65); Einsatz zum Toto und Kombiwetten stehen unter „Offene Punkte für später“.

## Ziel

Ein Modell, das ohne Festkurswetten Value findet. Hintergrund: Der Buchmacher wird wegen zu hoher Gewinne
irgendwann keine Festkurswetten mehr annehmen. Das Konto bleibt aber lesbar, Festkurse stehen also weiter als
Information zur Verfügung. Gewettet würde dann im PMU-Toto. Bis sich die Strategie bewährt hat, läuft alles nur
im **Schattenmodus**: Es wird protokolliert, nicht gewettet. Später kann der Wett-Agent die Value-Wetten platzieren.

Das Toto-Modell soll mindestens so profitabel sein wie die jeweils gültige **Wettregel** des Value-Dashboards, zur
Toto-Endquote gespielt, und auf ihr aufsetzen (siehe „Aufsetzen auf der Wettregel“). Die Regel kann sich ändern.

## Befunde, auf denen der Plan beruht

- **Toto-Quote live:** `pmu.py` liest die Siegquote schon heute über den Endpunkt `…/R{r}/C{c}/participants`
  (`dernierRapportDirect.rapport`), bisher nur nachträglich als `odds_final`. Wenn wir denselben Endpunkt vor dem
  Start mehrmals abfragen, bekommen wir den Quotenverlauf. Eine neue Quelle ist nicht nötig.
- **Tagesablauf:** `tagesablauf.morgen` endet, sobald alle Veranstaltungen Festkurse haben. Danach geht die VM bei
  mehr als `PAUSE_AB_MIN` (60 min) Leerlauf aus.
- **Vorarbeit:** `value_bets.modell_toto` rechnet schon `log(Endquote) ~ log(Festkurs) + log(p_power)`.
- **Power-Modell:** bedingtes Logit auf Sieg ja/nein (`_clogit_offset` in `power_modell.py`). Modell 1 übernimmt
  diesen Aufbau.
- **Wettregel zum Toto (Value-Dashboard vom 06.12.2026, Renntage 18.10.–05.12.):** Beispielregel Value-Faktor ≥ 1,05,
  Value > 0, Modell-Rang ≤ 3, je 1 Einheit: 450 Wetten, 104 Sieger. Rendite zum Festkurs (mit 5 % Steuer) +53 %, zur
  Toto-Endquote (ohne Steuer) +24 % ± 13 % (t ≈ 1,9). Der Festkurs liegt bei diesen Picks im Schnitt 16,5 % über
  der Toto-Endquote (bei Toto < 4: 41 %). Toto-Quote 4–8: +40 %, über 15: −23 %. Die Wochen schwanken stark
  (KW44 −11 %, KW49 +94 %), gut die Hälfte des Toto-Gewinns stammt aus KW43 und KW49. Die Regel wurde an diesen
  Daten gefunden, die Zahlen sind eher eine Obergrenze. Das Dashboard rechnet die Auswahl schon heute auch zur
  Toto-Endquote (`totoErgebnis` in `value_dashboard_template.html`).
- **Quotenfall (Value-Dashboard vom 06.12.2026, alle 1.737 Starter seit 18.10.):** Starter, deren Quote vom
  Festkurs der Karte bis zur Toto-Endquote stark fällt (Festkurs ÷ Toto > 1,6), gewinnen deutlich öfter, als das
  Modell erwartet: 213 Starter, 50 Sieger statt 32 erwartet (z = +3,5), Rendite zur Toto-Endquote +34 %. Das gilt
  auch, wenn die faire Quote des Modells **über** der Toto-Endquote liegt, das Modell zum Toto also keinen Value
  sieht: 168 Starter, 43 Sieger statt 24,5 erwartet, +40 %. Bei Festkurs ÷ Toto 1,25–1,6: 70 statt 60 Sieger, +1 %;
  stabil oder steigend: weniger Sieger als erwartet, −11 bis −13 %. Einschränkung: Gemessen bis zur Endquote, also
  einschließlich der letzten 5 min, die beim Wetten noch nicht bekannt sind. Das Signal bis 5 min vor dem Start ist
  schwächer; wie stark, zeigen erst die Daten aus Arbeitspaket 1. (Seit Q38 ist der Entscheidungszeitpunkt 2 min.)

## Entscheidungen des Nutzers

### Erfassung

| # | Entscheidung |
|---|---|
| Q1 | Quelle ist nur die PMU-API (`participants`). Alles zur Siegquote wird gespeichert: Quote, Tendenz, Favoriten-Kennzeichen, Pool-Umsatz, soweit geliefert. |
| Q2 | Abfragen 60 / 30 / 15 / 5 / 2 min vor dem Start. Die Startzeit wird bei jeder Abfrage neu von PMU gelesen, weil sich Starts verschieben. Die Endquote kommt wie bisher aus den Ergebnissen (`odds_final`). ~~Die 2-min-Abfrage dient nur der Auswertung.~~ Die 2-min-Abfrage ist der Entscheidungszeitpunkt (Q38). |
| Q3 | Nur Vollblut (pur-sang), nur Rennen mit Festkurs, keine Araber. |
| Q4 | Die VM bleibt an Renntagen bis zum letzten Rennen plus 5 min an. Die Abfragen werden als weitere Schritte in die Warte- und Pause-Schleife von `tagesablauf.morgen` eingebaut, kein eigener Prozess. Die Pause-Logik überbrückt nur noch Lücken von mehr als 60 min. |
| Q5 | Ablage in `<BASE>/toto/toto_JJJJMMTT.csv` (Google Drive über rclone), Langformat: race_id, Startnummer, Abfragezeit, Minuten vor Start, Toto-Quote, Rohfelder. Jede Abfrage hängt Zeilen an und schließt die Datei. |
| Q6/Q23 | **Nur Toto aus der PMU-API erfassen.** Der Festkurs wird **nicht** neu abgefragt, und es gibt keinen Festkurs-Verlauf, weil der nicht von PMU kommt. Modell 1 nimmt den letzten bekannten Festkurs aus der Karte. |
| Q24 | Fehlt eine frühere Abfrage (60/30/15/5 min, Q38), wird die Bewegung auf 0 gesetzt und ein Kennzeichen vermerkt. Fehlt die 2-min-Abfrage (Q38), gibt es keinen Schatteneintrag für das Rennen. Ist der Start schon näher als die fällige Abfrage, wenn die Schleife ihn bemerkt, wird die Abfrage übersprungen und nicht verspätet nachgeholt. |

### Modell 1: Markt-Siegchance

| # | Entscheidung |
|---|---|
| Q7 | Bedingtes Logit auf Sieg ja/nein je Rennen, mit `log p_power` als festem Ausgangswert (wie `_clogit_offset`). Ausgabe: **Markt-Siegchance**, daraus die faire Quote mit Markt = 1 ÷ Markt-Siegchance. Das Gewicht von `log p_power` ist nicht fest auf 1 (Q43). Trainiert als Rang-Logit über die Plätze 1–3 (Q59). |
| Q11 | Nur eine Fassung, mit Festkurs. Das Konto bleibt lesbar, auch wenn keine Festkurswetten mehr möglich sind. |
| Q23 | Merkmale: Value-Faktor, `log Festkurs` (letzter bekannter aus der Karte), `log Toto-Quote 2 min`, Toto-Verlauf 60→30→15→5→2 min (Q38), dazu PMU-Tendenz (Q40). Kein Festkurs-Verlauf. Geändert und ergänzt durch Q43 (`log p_power`), Q45 (Verlauf als 60→5 und 5→2 min, standardisiert), Q48 (`log Value-Faktor`) und Q49 (`log(sieg ÷ sieg_blind)`); PMU-Tendenz gestrichen (Q53), Bewegungen relativ zur Quotenhöhe (Q54). |
| Q25 | Zusätzlich das Kennzeichen **`grosse_prise`** (siehe Modell 2). |
| Q9 | Kein Anlernen mit Altdaten (`odds_final` als Ersatz). Trainiert wird nur auf echten Abfragen. |
| Q40 | ~~**PMU-Tendenz auch in Modell 1**~~ (gestrichen durch Q53) (entschieden am 06.12.2026, ergänzt Q23): `tendenz_2`, die Änderung der Quote zum vorigen PMU-Stand bei der 2-min-Abfrage. Sie ähnelt der Bewegung 5→2 min, kann aber mehr sagen, falls PMU feiner rechnet als unsere Abfragen; ob sie bleibt, entscheidet die zeitliche Kreuzvalidierung (Q20). Bewusst **nicht** in Modell 1: Feldgröße und Uhrzeit (im bedingten Logit je Rennen für alle Starter gleich, kürzen sich heraus), Marktanteil (innerhalb eines Rennens nur 1 ÷ Toto 2 min mal einer Konstanten, also schon über `log Toto-Quote 2 min` drin) und Favoritenrang (grobe Fassung derselben Reihenfolge). |

### Modell 2: Endquote-Prognose

| # | Entscheidung |
|---|---|
| Q8 | Ziel ist `log(Endquote ÷ Toto-Quote 2 min)`, die prognostizierte Endquote also Quote 2 min × exp(Prognose) (Q38). Zuerst ein lineares Modell (Ridge), Boosting erst bei viel Daten. |
| Q8 | Merkmale (Vorschlag): Log-Bewegungen 60→30, 30→15, 15→5, 5→2 min (Q38); Marktanteil (1/Quote, je Rennen normiert) und Favoritenrang; Feldgröße, Pool-Umsatz (liefert PMU nicht, entfällt); Uhrzeit (~~Bahnkategorie~~ gestrichen am 06.12.2026, nicht benötigt); Abstand Festkurs zu Toto zum Zeitpunkt 2 min; `log Toto-Quote 2 min` (Q41); PMU-Tendenzfeld; Kennzeichen für fehlende Abfragen (Q24). Ergänzt durch Q45 (standardisiert), Q47 (Normierung je Rennen) und Q42 (Sieger-Abschlag). |
| Q25 | Merkmal **`grosse_prise`** (entschieden am 05.12.2026): 1, wenn PMU bei einer Abfrage bis einschließlich 2 min vor dem Start (Q38) `grossePrise` für den Starter gemeldet hat, sonst 0. Quelle ist die Spalte `grosse_prise` der Toto-Datei (erfasst ab PR #296, vorher aus `rapport_roh`). Befund vom 04.12. (Pau, 8 Rennen): Bei allen 6 Pferden mit `grossePrise` lief die Quote danach wieder hoch, keines gewann. Eine Verkürzung durch einen einzelnen großen Einsatz ist eher Rauschen als spätes Geld. Nicht bestätigt durch 04.–06.12., siehe Q56. |
| Q41 | **`log Toto-Quote 2 min` auch in Modell 2** (entschieden am 06.12.2026, ergänzt Q8). Modell 2 ist eine Regression über alle Starter, nicht je Rennen; dort zählt die Höhe der Quote (Favoriten und Außenseiter bewegen sich am Schluss unterschiedlich). Bisher kam sie nur indirekt über Marktanteil und Favoritenrang hinein. Der Festkurs bleibt **kein** eigenes Merkmal: Mit dem Abstand Festkurs zu Toto (log Festkurs − log Toto 2 min) und `log Toto-Quote 2 min` steckt er schon vollständig drin. |

### Value und Schattenmodus

| # | Entscheidung |
|---|---|
| Q12 | **Toto-Value** = Markt-Siegchance × prognostizierte Endquote × Sieger-Abschlag − 1 (Sieger-Abschlag seit Q42). Ein **Toto-Kandidat** hat mindestens +10 %. Protokolliert wird trotzdem jeder Starter, damit die Schwelle später aus den Daten gewählt werden kann. |
| Q13 | Den Einfluss des eigenen Einsatzes auf die Quote berücksichtigen wir vorerst nicht, weil die Pools groß genug sein sollten. |
| Q14 | Platzhalter ab Tag 1, solange kein Modell trainiert ist: Modell 1 = Power-Siegchance (`sieg_blind`, Q49), Modell 2 = „Endquote = Quote 2 min“ (Q38), Sieger-Abschlag 1 (Q42). Die Platzhalter bleiben später die Vergleichsbasis. |
| Q15 | Aufruf 2 min vor dem Start (Q38). Ablage in `<BASE>/toto/schatten/schatten_JJJJMMTT.csv`, eine Zeile je Starter mit allen Inputs, Markt-Siegchance, prognostizierter Endquote, Toto-Value, Kandidat ja/nein und Modellversion. ~~Der Ergebnis-Abruf am nächsten Morgen ergänzt Endquote und Sieg ja/nein.~~ Endquote und Sieg kommen beim Lesen aus `pmu_runners` dazu (Q39). |
| Q17 | Keine Push-Meldung bei Toto-Kandidaten, solange der Schattenmodus läuft (Empfehlung übernommen, Antwort offen gelassen). |

### Aufsetzen auf der Wettregel (entschieden am 06.12.2026)

Grundidee: **Die Regel wählt aus, das Toto-Modell siebt aus.** Die Regel ist dabei austauschbar. Sie wird nicht
fest in die Schattendatei geschrieben, sondern erst bei der Auswertung angewendet. So lässt sich jede Regel, auch
eine später geänderte, rückwirkend über alle Schattentage prüfen, ohne neue Daten und ohne neues Training.

| # | Entscheidung |
|---|---|
| Q26 | **Regel = Filter des Value-Dashboards.** Als Wettregel gilt eine Filtereinstellung des Value-Dashboards (dieselbe Funktion `auswahl()` wie bei den Value-Wetten: Value-Faktor, Value, Modell-Rang, Festkurs-Spanne, Festkurs ↔ Toto, eins je Rennen …). Eine Regeländerung ist damit nur eine andere Einstellung, kein Code. |
| Q27 | **Schattendatei ohne festes Regel-Kennzeichen (ergänzt Q15).** Die Schattendatei enthält je Starter `race_id` und Startnummer, sodass jede Zeile mit der Dashboard-Zeile desselben Starters verknüpft werden kann. Darüber stehen alle Karten-Werte zur Verfügung, die eine Regel braucht (`vf`, `wert`, `mrang`, `fk_sieg`, `fkt_z` …). Neue Filter des Dashboards wirken damit automatisch auch im Schattenmodus. |
| Q28 | **Drei Strategien im Abschnitt Toto-Schattenmodus (ergänzt Q16)**, je 1 Einheit zur echten Endquote, für die im Dashboard eingestellte Regel: **A** Regel allein (Messlatte); **B** Regel-Picks mit Toto-Value ≥ 0 (das Modell siebt aus); **C** alle Toto-Kandidaten (Q12). A geht rückwirkend ab dem 18.10., B und C ab dem ersten Tag mit Toto-Erfassung. Verglichen wird immer über dieselben Tage. Die Schwelle für B ist einstellbar, damit sie wie die Regel selbst angepasst werden kann. |
| Q66 | **Einsatz der Strategien wählbar (ergänzt Q28, Q50; entschieden am 11.12.2026).** Neben 1 Einheit je Wette rechnet der Abschnitt Toto-Schattenmodus in Euro: **⅛ Kelly**, **1 % der Bank** oder **10 € fest**, je Strategie aus einer eigenen Startbank von 1.000 €, Einsatz aus der Bank zu Beginn des Tages (wie die Tipp-Strategie), gerundet auf ganze Euro, unter 1 € keine Wette (Q63). Kelly bei A wie die Regel (Modell-Siegchance und Festkurs), bei B–F der Toto-Kelly (Markt-Siegchance, Endquote-Prognose × Sieger-Abschlag); Kelly ≤ 0 heißt keine Wette, die Auswahl ändert sich dadurch nicht. Jeder Zeitraum (seit Festlegung, rückwirkend, gesamt) beginnt mit 1.000 €; „… davon Zusatz“ sind die Zusatz-Wetten innerhalb der Bank von D. Vorgabe ist ⅛ Kelly, die Wahl merkt sich der Browser. Das Erfolgskriterium (Q30, Q33a–c) bleibt bei 1 Einheit, die Auswahl „1 E je Wette“ zeigt es weiter. |
| Q29 | **Modelle bleiben regelunabhängig.** Beide Modelle werden auf allen Startern trainiert (Q7, Q8), nicht nur auf Regel-Picks. Eine Regeländerung braucht daher kein neues Training. Das Value-Dashboard kann zusätzlich zeigen, wie gut Modell 2 auf den Picks der eingestellten Regel trifft. |
| Q30 | **Gültige Regel mit Datum festhalten, Erfolgskriterium.** Die jeweils gültige Regel wird mit Datum protokolliert (wie die Modelländerungen unter „aenderungen“ im Dashboard). Bewertet wird ehrlich nur ab dem Tag, an dem eine Regel festgelegt wurde; eine Regel, die an den Schattendaten selbst gefunden wurde, erscheint rückwirkend zu gut. Das Toto-Modell gilt erst als bewährt, wenn B oder C über denselben Zeitraum nach Festlegung mehr Gewinn bringen als A. Bis dahin wäre A die Strategie, mit der gewettet würde. |

### Quotenfall außerhalb der Regel (entschieden am 06.12.2026)

Ein Starter mit Toto 4, dessen Quote stark gefallen ist, kann zu 4 Value haben, auch wenn unsere faire Quote bei
5–6 liegt: Modell 1 kann aus dem Verlauf lernen, dass er öfter gewinnt als p_power sagt (Befund „Quotenfall“).
Die Wettregel erfasst ihn nicht, weil sie Value > 0 aus der fairen Quote verlangt, und B kann nur aussortieren.

| # | Entscheidung |
|---|---|
| Q31 | **Strategie D = B ∪ C (ergänzt Q28):** die Regel-Picks mit Toto-Value ≥ 0 plus die Toto-Kandidaten außerhalb der Regel. So bleibt die Regel die Grundlage und die Fälle mit Quotenfall kommen dazu. Das Dashboard zeigt den Zusatz (D ohne B) getrennt, damit sichtbar ist, was er bringt. Das Erfolgskriterium aus Q30 gilt auch für D: bewährt erst, wenn D nach Festlegung der Regel mehr Gewinn bringt als A. |
| Q32 | **Schwellen-Merkmal Quotenfall** in beiden Modellen (ergänzt Q23 und Q8): Kennzeichen `fall_125` (Festkurs der Karte ÷ Toto 2 min > 1,25, Q38) und `fall_160` (> 1,6), zusätzlich zu den linearen Log-Bewegungen, weil der Effekt laut Befund erst ab einer Schwelle einsetzt. Ob die Kennzeichen bleiben, entscheidet die zeitliche Kreuzvalidierung am Montag (Q20). Die Bremse aus Q20 dämpft den Effekt am Anfang; das ist gewollt. Die Schwellen gelten seit Q46 relativ zum üblichen Abstand auf derselben Quotenhöhe. |
| Q34 | **D und „höchstens 1 je Rennen“ (ergänzt Q31).** D folgt dem Haken der Regel: Ist er an, kommt ein Toto-Kandidat außerhalb der Regel nur in Rennen ohne B-Pick dazu, die Regel-Picks haben Vorrang. Ist er aus (Stand 06.12.2026), ist D die reine Vereinigung. |

### Erfolgskriterium und gültige Einstellung (entschieden am 06.12.2026)

Hintergrund: Der Gewinnvergleich gegen A braucht Monate. Eine Wette der Regel streut zur Toto-Endquote um etwa
±2,8 Einheiten (aus ±13 % über 450 Wetten). B ist eine Teilmenge von A, der Unterschied ist also der Gewinn der
aussortierten Picks. Bei etwa 20 aussortierten Picks je Woche braucht ein Unterschied von 30 Prozentpunkten rund
340 Wetten, bis er sicher erkennbar ist, also grob vier Monate. Außerdem sieht jede Schwelle, die an den
Schattendaten gewählt wird, rückwirkend zu gut aus, genau wie eine dort gefundene Regel.

| # | Entscheidung |
|---|---|
| Q33a | **Regel und Schwellen bilden zusammen eine Einstellung mit Datum (ergänzt Q30).** Auch die Schwelle für B (Toto-Value ≥ 0) und die für den Toto-Kandidaten (+10 %, also C und der Zusatz in D) werden mit Datum festgehalten. Ehrlich bewertet wird nur ab dem Tag, an dem Regel oder Schwellen zuletzt geändert wurden. Rückwirkende Zahlen zeigt das Dashboard weiter, aber als „rückwirkend“ gekennzeichnet. |
| Q33b | **Früher Anzeiger.** Erster Prüfstein ist, ob die Modelle ihre Platzhalter schlagen, gemessen auf allen Startern: Modell 1 im Log-Loss ~~gegen Power-Siegchance und Endquote~~ gegen den Markt 2 min (Q44), Modell 2 im mittleren log-Fehler gegen „Endquote = Quote 2 min“ auf allen Startern und auf den Siegern (Q42) (Kennzahlen aus Q16). Schlägt ein Modell seinen Platzhalter **vier Wochen nach dem ersten Training** nicht, wird es überarbeitet, bevor auf den Gewinn gewartet wird. |
| Q33c | **Prüfzeitraum vorher festgelegt.** Bewährt ist das Toto-Modell frühestens **12 Wochen** nach der Festlegung der gültigen Einstellung, und nur, wenn B oder D über diesen Zeitraum mehr Gewinn bringen als A **und** beide Modelle ihre Platzhalter schlagen (Q33b). Den t-Wert des Unterschieds zeigt das Dashboard, er ist aber keine Hürde. Jede Änderung an Regel oder Schwellen setzt die Frist neu in Gang. |
| Q35 | **Ablage in `wettregel.json` im Repo.** Eine Liste von Einträgen mit `ab` (Datum, ab dem die Einstellung gilt), `filter` (die Dashboard-Einstellung, dieselben Felder wie `VORGABE` in `value_dashboard_template.html`) und `schwellen` (`toto_value_b`, `toto_kandidat`). Das Dashboard nimmt seine Vorgabe aus dem jüngsten Eintrag, ebenso Python; später liest auch der Wett-Agent die Datei. Die Frist aus Q33a/Q33c richtet sich nach `ab`. Änderungen sind über Git nachvollziehbar. |
| Q36 | **Erster Eintrag ab Montag, 07.12.2026**, mit der heutigen Vorgabe (Modell-Rang ≤ 3 mit Haken „letzter Rang nur mit höchstem Kelly“, Value-Faktor ≥ 1,05, Value ≥ 0, „höchstens 1 je Rennen“ aus) und den Schwellen 0 und +10 %. Die 12-Wochen-Frist endet damit frühestens am **01.03.2027**. Alles vor dem 07.12. gilt als rückwirkend. |
| Q37 | **Die Datei entsteht sofort (06.12.2026)**, damit die Festlegung nachweisbar vor den Daten liegt, die sie bewerten. ~~Gelesen wird sie erst ab Arbeitspaket 4. Bis dahin bleibt `VORGABE` im Dashboard stehen, und ein Test (`tests/test_wettregel.py`) prüft, dass sie mit dem jüngsten Eintrag übereinstimmt.~~ Seit PR #310 liest `wettregel.py` die Datei schon (Wett-Agent, Karte, Einsatz), und das Dashboard nimmt seine Vorgabe aus dem jüngsten Eintrag; `VORGABE` im Template ist nur noch der Rückfall (siehe Q52). |
| Q50 | **Eine reine Einsatz-Änderung setzt die Frist nicht neu in Gang (ergänzt Q33a, Q33c; entschieden am 07.12.2026).** Fristauslösend sind nur Änderungen an der Auswahl (`filter` ohne `st`) und an den `schwellen`. Die Strategien A–D rechnen mit 1 Einheit je Wette, der Einsatz (`st`, `einsatz`) berührt den Vergleich also nicht. Der Eintrag ab 08.12.2026 (Einsatz wie der Wett-Agent, `st: "agent"`) ändert nur den Einsatz; maßgeblich bleibt der 07.12.2026, die 12-Wochen-Frist endet weiter frühestens am **01.03.2027**. Das Dashboard bestimmt das `ab`-Datum der Frist daher als jüngsten Eintrag, dessen Auswahl oder Schwellen sich vom vorigen unterscheiden. |

### Entscheidungszeitpunkt und Ergebnisse (entschieden am 06.12.2026, bei Arbeitspaket 2)

| # | Entscheidung |
|---|---|
| Q38 | **Entscheidungszeitpunkt 2 min statt 5 min (ändert Q2, Q8, Q14, Q15, Q23, Q24, Q25, Q32).** Der Schattenmodus läuft nach der 2-min-Abfrage, sie ist die Bezugsquote beider Modelle (Toto 2 min, Abstand zum Festkurs, `fall_125`/`fall_160`, Platzhalter von Modell 2). Begründung des Nutzers: 2 min reichen normalerweise zum Wetten, und die Bewegung 5→2 min ist ein potenziell nützliches Merkmal (`bew_5_2`). Die 5-min-Abfrage wird damit eine frühere Abfrage wie 60/30/15 (fehlt sie: Bewegung 0 und Kennzeichen `fehlt_5`). Fehlt die 2-min-Abfrage, gibt es keine Schattenzeile. |
| Q39 | **Kein Nachtragen von Endquote und Sieg in die Schattendatei (ändert Q15).** Beides steht schon in `<BASE>/parquet/pmu_runners/JJJJMMTT.parquet` (`odds_final`, `finish_pos`). Training (Arbeitspaket 3) und Dashboard (Arbeitspaket 4) holen es beim Lesen über `race_id` und Startnummer dazu, wie das Value-Dashboard schon heute. So gibt es eine einzige Quelle und keinen zusätzlichen Schritt im Morgenablauf. Seit PR #310 über `tagesergebnis.lesen()` (Q51). |

### Prüfung der Modellkonzeption vor Arbeitspaket 3 (vom Nutzer übernommen am 06.12.2026)

Anlass: Vor dem Training wurde geprüft, ob Modell 1 und 2 im Hinblick auf das Ziel optimal geplant sind. Die
Grundarchitektur bleibt: Zerlegung in Siegchance und Auszahlung, bedingtes Logit mit Offset, Training auf allen
Startern (Q29), Ridge vor Boosting, Ziel `log(Endquote ÷ Toto-Quote 2 min)`. Drei Punkte hätten den Toto-Value zu
hoch ausgewiesen oder eine Hürde gesetzt, die nichts prüft (Q42–Q44), die übrigen sind kleiner (Q45–Q49). Alle
Änderungen liegen vor dem ersten Training und vor dem `ab`-Datum der gültigen Einstellung (07.12.2026, Q36).

| # | Entscheidung |
|---|---|
| Q42 | **Sieger-Abschlag (ändert Q12, ergänzt Q8, Q16, Q33b).** Ausgezahlt wird nur die Endquote der Sieger, und die fällt in den letzten 2 min eher stärker als die der Verlierer (spätes Geld gewinnt öfter, siehe Befund „Quotenfall“). Markt-Siegchance × Endquote-Prognose überschätzt den erwarteten Gewinn daher, am stärksten bei Startern mit spätem Geld, also bei den Zusatzfällen von D. Richtig ist die erwartete Endquote **im Siegfall**. Deshalb: **Toto-Value = Markt-Siegchance × Endquote-Prognose × Sieger-Abschlag − 1.** Der Sieger-Abschlag ist ein Faktor, geschätzt nur auf den Siegern der Trainingsdaten als Ø von Endquote ÷ Endquote-Prognose (arithmetisch, damit auch die Verzerrung durch exp der log-Prognose abgedeckt ist), zur 1 hin gebremst mit 20 gedachten Siegern bei 1. Er gehört zu Modell 2, wird mit ihm jeden Montag neu geschätzt und in `m2_vN.json` eingefroren; die Schattendatei bekommt eine eigene Spalte. Solange Modell 2 nicht trainiert ist, ist er 1. Weil er Teil des Modells ist, wie dessen Gewichte, ist er keine Änderung der Einstellung im Sinne von Q33a und setzt die Frist nicht neu in Gang. Der Fehler von Modell 2 (Q16, Q33b) wird zusätzlich auf den Siegern gemessen, dort mit Abschlag: Die Endquote der Verlierer spielt für den Gewinn keine Rolle, die Kennzahl über alle Starter wird aber von Außenseitern bestimmt, die sich am stärksten bewegen. |
| Q43 | **Gewicht der Power-Siegchance frei (ergänzt Q7, Q20, Q23).** Mit `log p_power` als festem Offset kann Modell 1 die Toto-Quote dazunehmen, Power aber nie schwächer gewichten. Verbindet man ein eigenes Modell mit dem Markt, liegt dessen bestes Gewicht in der Regel deutlich unter 1. Sonst glaubt Modell 1 dort zu sehr der Power, wo Power und Toto weit auseinanderliegen, und genau dort entstehen Toto-Kandidaten. Deshalb geht `log p_power` zusätzlich als Merkmal ein. Koeffizient 0 heißt Gewicht 1, die Bremse aus Q20 zieht also weiter zum Platzhalter, die Daten dürfen das Gewicht aber senken. |
| Q44 | **Hürde für Modell 1 ist der Markt 2 min (ändert Q33b, ergänzt Q16, Q21).** Gegen Power allein gewinnt jedes Modell, das die Toto-Quote kennt; gegen den Markt der Endquote ist der Vergleich unfair, weil die Endquote die letzten 2 min schon enthält. Maßgeblich ist der **Markt 2 min**: 1 ÷ Toto-Quote 2 min, je Rennen normiert. Nur wenn Modell 1 ihn schlägt, kann ein positiver Toto-Value echt sein. Der Markt 2 min ist zweite Vergleichsgröße in der Kreuzvalidierung von Arbeitspaket 3 und im Dashboard (Log-Loss des Siegers je Rennen), und er ist die Hürde des frühen Anzeigers (Q33b). Power und Markt der Endquote werden weiter gezeigt, der Markt der Endquote nur als obere Marke. Weil die Bremse zum Platzhalter zieht, kann Modell 1 den Markt 2 min in den ersten Wochen verfehlen; maßgeblich ist der Stand vier Wochen nach dem ersten Training. |
| Q45 | **Weniger und standardisierte Merkmale, feste Strafe am Anfang (ändert Q20, ergänzt Q8, Q23).** Modell 1 hätte 11–15 Koeffizienten bei 40–50 Siegern nach der ersten Woche. Eine Strafe, die per Kreuzvalidierung aus 1–3 Wochen gewählt wird, ist Zufall. Deshalb: (1) Alle Merkmale beider Modelle werden vor der Strafe standardisiert (Mittelwert und Streuung aus den Trainingsdaten, im Modell eingefroren); `_clogit_offset` tut das nicht, sonst würden Kennzeichen und Log-Quoten unterschiedlich stark gebremst. Der Achsenabschnitt von Modell 2 wird nicht bestraft. (2) Der Toto-Verlauf geht in Modell 1 vorerst nur als zwei Bewegungen ein: 60→5 min (Summe der drei frühen Bewegungen, fehlende zählen 0 wie in Q24) und 5→2 min. Die frühen Abfragen sind wegen `quote_stand` teils veraltet (PMU rechnet früh am Tag nur jede halbe Stunde). Modell 2 behält die vier Einzelbewegungen, weil es je Starter lernt und mehr Daten hat. (3) Bis 6 Wochen Daten gibt es eine feste Strafe statt der Kreuzvalidierung, bemessen auf etwa eine Woche Daten: nach einer Woche etwa zur Hälfte zum Platzhalter gebremst, danach immer schwächer. Der genaue Wert wird in Arbeitspaket 3 festgelegt und im Modell vermerkt. Ab 6 Wochen wählt die zeitliche Kreuzvalidierung die Strafe jeden Montag neu (Q20). Die rollierende Prüfung gegen Platzhalter und Markt 2 min (Q21, Q44) läuft unabhängig davon ab der zweiten Woche: Jede Woche wird mit Gewichten aus allen Wochen davor vorhergesagt. |
| Q46 | **Quotenfall relativ zur Quotenhöhe (ändert Q32).** Bei den Regel-Picks mit Toto < 4 lag der Festkurs im Schnitt 41 % über der Endquote. Ein typischer Favorit überschreitet die Schwelle 1,25 also auch ohne spätes Geld, `fall_125` wäre fast ein Favoriten-Kennzeichen. Die Zahl stammt aus den Regel-Picks, deren Auswahl hohe Festkurse begünstigt, ist also eher eine Obergrenze. Deshalb wird der übliche Abstand je Quotenhöhe gemessen: eine Gerade `log(Festkurs ÷ Toto 2 min)` auf `log Toto-Quote 2 min` über alle Starter der Trainingsdaten, im Modell eingefroren. `fall_125` und `fall_160` sind 1, wenn Festkurs ÷ Toto 2 min mehr als das 1,25- bzw. 1,6-Fache des üblichen Verhältnisses auf dieser Quotenhöhe beträgt. Gilt in beiden Modellen. Die rohen Kennzeichen aus `merkmale()` bleiben in der Schattendatei zum Vergleich; das erste Training zeigt die Steigung der Geraden und den Anteil der Favoriten (Toto 2 min < 4) mit rohem `fall_125`. |
| Q47 | **Modell 2 je Rennen normiert (ergänzt Q8).** Im Toto ist Σ 1 ÷ Quote je Rennen durch den PMU-Abzug praktisch festgelegt (bis auf Rundung und Mindestquote). Einzelne Ridge-Prognosen halten das nicht ein. Nach der Prognose werden die Endquote-Prognosen eines Rennens deshalb so skaliert, dass Σ 1 ÷ Endquote-Prognose gleich Σ 1 ÷ Toto-Quote 2 min ist (über die Starter mit 2-min-Quote). Der Sieger-Abschlag (Q42) wird auf den normierten Prognosen geschätzt. |
| Q48 | **`log Value-Faktor` statt Value-Faktor (ergänzt Q23).** Der Value-Faktor ist exp(k · Score), linear wirkt erst sein Logarithmus. Fehlt er (kein Value-Modell), zählt Value-Faktor 1, also log 0. |
| Q49 | **Offset bleibt `sieg_blind`, Schichten als ein Merkmal (ergänzt Q7, Q14, Q23).** Der Offset ist die Power-Siegchance `sieg_blind`, also Power vor Value-Faktor, Kommentar- und Prognose-Schicht. Das ist vertretbar, weil die Prognose-Schicht über die cote probable schon Marktwissen enthält, das über das Toto ohnehin hereinkommt. Die Kommentar-Schicht ginge dabei aber verloren. Deshalb kommt `log(sieg ÷ sieg_blind)` als ein Merkmal dazu: die gesamte Korrektur der Modell-Siegchance durch Value-Faktor und Schichten, mit eigenem Koeffizienten. Mit Arbeitspaket 3 wird das Glossar berichtigt: Der Platzhalter ist die Power-Siegchance, nicht die Modell-Siegchance, und bei Endquote-Prognose, Schattenmodus und Platzhalter steht noch 5 min statt 2 min (Q38). |

### Nach dem Refactor in PR #310 (entschieden am 07.12.2026)

| # | Entscheidung |
|---|---|
| Q51 | **Lesen über die neuen Module (ergänzt Q39, Q27, Q49).** Endquote, Sieger (inkl. totem Rennen) und Nichtstarter holt das Training über `tagesergebnis.lesen(base, tag)` (`Rennen`, `Starter.endquote`, `Starter.pos`), nicht mit eigenem Parquet-Lesen. Karten-Werte, die nicht in der Schattendatei stehen, holt es über `karte.py` mit `race_id` und Startnummer. Das betrifft vor allem die Modell-Siegchance `sieg` für das Merkmal `log(sieg ÷ sieg_blind)` (Q49): `merkmale()` schreibt nur `p_power` (= `sieg_blind`) und `vf`. Zusätzlich schreibt `merkmale()` ab Arbeitspaket 3 `p_modell` (`sieg`) in die Schattendatei, damit die Schattenzeile alle Merkmale von Modell 1 enthält; für die Tage davor kommt `sieg` aus der Karte. |
| Q52 | **Arbeitspaket 4 baut auf `wettregel.py` auf (ändert Q35, Q37).** Die Wettregel wird nur noch über `wettregel.py` ausgewertet (Auswahl, Modell-Tipps, Einsatz). Arbeitspaket 4 liest Schwellen und das fristauslösende `ab`-Datum (Q50) dort und baut keine eigene Kopie. |

### Befund der ersten Toto-Tage (04.–06.12.2026, entschieden am 07.12.2026)

Abgleich der Toto-Dateien vom 04., 05. und 06.12.2026 mit Endquote und Einlauf von PMU: 35 Rennen, 391 Starter,
35 Sieger. Das ist zu wenig für belastbare Aussagen; Festkurs, Power und Value-Faktor waren beim Abgleich nicht
verfügbar, `fk_toto_2`, `fall_125`/`fall_160`, `log p_power`, `log Value-Faktor` und `log(sieg ÷ sieg_blind)` sind
also ungeprüft.

- **Die letzten 2 min tragen viel.** Die Bewegung Toto 2 min → Endquote streut stärker (sd 0,23 in log) als die
  Bewegung 5→2 min (0,14). Die Quote der Sieger fällt danach im Schnitt um 8 %, die der Verlierer steigt um 9 %; der
  Markt zur Endquote sagt Sieger klar besser voraus als der Markt 2 min (z = −2,5). Die Endquote ist kein Merkmal,
  sie ist beim Wetten unbekannt; der Befund bestätigt aber den Sieger-Abschlag (Q42) und die Hürde Markt 2 min (Q44).
  Sieger: Endquote ÷ Toto 2 min im Schnitt 0,95.
- **Spätbewegung hängt an der Quotenhöhe.** Mittlere Bewegung 2 min → Endquote (log): Toto 2 min ≤ 4: +0,02;
  4–8: −0,04; 8–15: +0,04; 15–30: +0,11; > 30: +0,25. Ein lineares Modell 2 erklärt 19 % der Streuung, fast nur über
  `log Toto-Quote 2 min` (bestätigt Q41) und `bew_5_2` (Korrelation 0,24, die Bewegung setzt sich fort).
  Sieger je Quotenhöhe: ≤ 4: 4 statt 7,5 erwartet, 4–8: 21 statt 13,9, > 30: 0 statt 1,2.
- **Die Bewegung 60→5 min hängt an der Quotenhöhe** (Korrelation 0,53 mit `log Toto-Quote 2 min`), weil Außenseiter
  den ganzen Tag steigen.
- **`tendenz_2` sagt nichts:** Korrelation mit der Bewegung 5→2 min nur 0,21, oft 0 trotz 10 % Bewegung; in
  Modell 1 z = −0,4, mit der Spätbewegung Korrelation 0,04.
- **`grosse_prise`:** 30 Starter, 5 Sieger statt 2,9 erwartet, also das Gegenteil des Befunds vom 04.12. (Q25).
- **`referenz_quote` ist keine Morgenquote:** PMU setzt sie 5–37 min, meist rund 30 min vor dem Start; sie entspricht
  etwa der 30-min-Abfrage und ist kein eigenes Merkmal.
- **`quote_stand`:** bei 60 und 30 min im Schnitt 7 min alt (höchstens 15), bei 15, 5 und 2 min unter 0,5 min
  (bestätigt Q45 (2)).

| # | Entscheidung |
|---|---|
| Q53 | **`tendenz_2` kein Merkmal mehr (ändert Q40).** Es geht in keines der beiden Modelle ein. `merkmale()` schreibt die Spalte weiter in die Schattendatei, damit sie später noch einmal geprüft werden kann. |
| Q54 | **Toto-Bewegungen relativ zur Quotenhöhe (ergänzt Q45, Q46).** Wie beim Quotenfall (Q46) wird je Bewegung (Modell 1: 60→5 und 5→2 min; Modell 2: die vier Einzelbewegungen) eine Gerade auf `log Toto-Quote 2 min` über alle Starter der Trainingsdaten geschätzt und im Modell eingefroren. Merkmal ist die Abweichung von dieser Geraden. Fehlende Abfragen zählen weiter 0 (Q24), vor dem Abzug der Geraden. Das erste Training zeigt die Steigungen. |
| Q55 | **Rückgriff auf `rapport_roh` in `merkmale()` (ergänzt Q25).** Fehlt die Spalte `grosse_prise` oder ist `tendenz` leer (Dateien vor PR #296, z. B. 04.12.2026), liest `merkmale()` `grossePrise` und `nombreIndicateurTendance` aus `rapport_roh`. Umgesetzt am 07.12.2026. |
| Q56 | **Befund zu `grosse_prise` abgeschwächt (ändert Q25).** Der Befund vom 04.12. (keines der 6 Pferde gewann) ist durch 04.–06.12. nicht bestätigt (5 von 30 gewannen, 2,9 erwartet). Das Kennzeichen bleibt Merkmal, ohne Erwartung an die Richtung. |
| Q57 | **`referenz_quote` kein Merkmal.** Sie wird weiter erfasst, ist aber etwa die Quote 30 min vor dem Start; der Kommentar in `toto.py` ist berichtigt. |
| Q58 | **Power-Siegchance genauer und Rückfall je Starter (ergänzt Q43, Q49; entschieden am 07.12.2026 nach Sichtung von `schatten_20261207.csv`).** Die Karte schreibt `sieg` und `sieg_blind` mit 4 statt 3 Nachkommastellen; bei Außenseitern (0,005) verfälschte die Rundung `log p_power` und `log(sieg ÷ sieg_blind)` um bis zu ±10 %, und ein auf 0 gerundetes `sieg_blind` stellte bisher das ganze Rennen still auf `sieg` um. `merkmale()` fällt jetzt je Starter auf `sieg` zurück und schreibt die Quelle in die neue Spalte `p_quelle` (`blind`, `sieg`, `fehlt`); Arbeitspaket 3 kann Zeilen ohne `blind` erkennen. Schattendateien bis 07.12.2026 bleiben bei 3 Stellen und ohne `p_quelle`. |

### Modell 1 als Rang-Logit (entschieden am 08.12.2026)

Anlass: Das Power-Modell lernt auf den Platzanteil und wird erst danach auf den Sieg geeicht; Modell 1 lernt nur auf
Sieg ja/nein. Nach einer Woche hätte es etwa 45 Sieg-Ereignisse, zu wenig für die Koeffizienten der Toto-Merkmale. Der
Platzanteil selbst als Ziel bräuchte wieder einen Eichschritt auf den Sieg, der nur aus den Siegern geschätzt wird.

| # | Entscheidung |
|---|---|
| Q59 | **Modell 1 als Rang-Logit über die Plätze 1–3 (ergänzt Q7, Q20, Q45).** Das bedingte Logit wird in Stufen geschätzt: Stufe 1 der Sieger unter allen Startern, Stufe 2 der Zweite unter den übrigen, Stufe 3 der Dritte unter dem Rest. Alle Stufen teilen Koeffizienten und Ausgangswert `log p_power`, der je Stufe unter den verbliebenen Startern neu normiert wird; `_clogit_offset` nimmt die Stufen als zusätzliche „Rennen“. Die Koeffizienten liegen damit direkt auf der Skala der Siegchance, ein Eichschritt entfällt; nach einer Woche etwa 135 statt 45 Ereignisse. **Stufengewichte gedämpft** (Vorgabe Sieg 1, Zweiter 0,5, Dritter 0,25), weil Toto-Signale den Sieg stärker vorhersagen können als Platz 2 oder 3 (spätes Geld im Siegpool, um Platz 3 wird oft weniger hart geritten) und sonst der Quotenfall verwässert würde. Die reine Sieg-Fassung läuft in der rollierenden Prüfung (Q45) als Vergleich mit; gewertet wird immer nur der Log-Loss des Siegers (Q44). Ab 6 Wochen entscheidet die zeitliche Kreuzvalidierung, ob die Plätze bleiben und wie stark sie zählen. Plätze über `tagesergebnis.lesen()` (`Starter.pos`, Q51); tote Rennen auf einer Stufe teilen das Ereignis. Modell 2 bleibt unverändert (es lernt ohnehin auf allen Startern). |
| Q65 | **λ_k je Stufe im Rang-Logit (ergänzt Q59; entschieden am 11.12.2026 nach dem Abgleich mit Benter).** Q59 rechnete Stufe 2 und 3 mit voller Stärke, also wie Harville. `einlauf.py` zeigt aber an unseren eigenen Einläufen, dass Harville die Favoriten auf den hinteren Plätzen überschätzt (λ_2 ≈ 0,8, λ_3 ≈ 0,65). Weil alle Stufen dieselben Koeffizienten teilen, drücken Platz 2 und 3 dann die Gewichte von `l_power` und `l_toto` nach unten: Die Siegchance wird zu flach, Außenseiter bekommen scheinbaren Toto-Value. In einer Simulation (λ_2 = λ_3 = 0,6, wahres Gewicht 0,70) schätzt das Rang-Logit ohne λ 0,57 (Stufengewichte 1/0,5/0,25) bzw. 0,50 (alle 1), mit λ 0,69. Deshalb ist die Stärke in Stufe k λ_k · (log p_power + Merkmale · b) (Chapman/Staelin, Henery). λ kommt aus `einlauf.laden(base)["markt"]` (geschätzt auf den Endquoten der Historie; ohne Datei die Vorgabe 1 / 0,8 / 0,65), λ_1 ist immer 1. Es wird in `m1_vN.json` als `stufen_lambda` eingefroren. Die Vorhersage (Stufe 1) ändert sich dadurch nicht. Die rollierende Prüfung rechnet die Fassung ohne λ (`harville`) mit; `lambda_gegen_harville` ist der gepaarte Vergleich, das Dashboard zeigt deren Log-Loss neben „nur Sieg“. Wie die Stufengewichte gehört λ zum Modell, eine Änderung setzt die Frist nicht neu in Gang. Das Power-Modell braucht das nicht: Es hat keine Stufen, seine Siegchance wird nur auf den Siegern geeicht. |
| Q67 | **Vergleichsmodell „Markt + Power“ und Erklärungsanteile mit dem Markt zuerst (ergänzt Q65; entschieden am 14.12.2026 nach Sichtung von v2).** Die Erklärungsanteile rechnen Power zuerst; Power bekommt damit alles, was es mit dem Markt gemeinsam weiß (v2: Power 93 %, obwohl Markt 2 min allein ebenso weit kommt). Modell 1 ist außerdem „log Power + Korrekturen“ mit L2-Strafe zu Power hin; bei wenigen Rennen bleibt das Marktgewicht klein (v2: etwa 0,27 auf log(1 ÷ Quote) gegen 0,98 auf log Power). Deshalb rechnet die rollierende Prüfung ein Vergleichsmodell `markt_power`: bedingtes Logit auf die Sieger mit freien Gewichten auf log Markt-Siegchance 2 min und log Power-Siegchance, ohne Ausgangswert und ohne Strafe (`toto_modell.markt_power_anpassen`). Neu in `pruefung.modell_1`: Log-Loss `markt_power`, `power_ueber_markt` („Markt + Power“ gegen Markt 2 min, also was Power über den Markt hinaus weiß), `gegen_markt_power` (Modell 1 gegen „Markt + Power“) und `anteile_markt_zuerst` (Markt 2 min → Power über den Markt hinaus → Modell 1 darüber hinaus), jeweils nur auf Rennen mit Toto-Quote 2 min bei allen Startern. `diagnose.markt_power` hält die Gewichte auf allen Lerndaten fest. Das Dashboard zeigt beides unter den Erklärungsanteilen; „Value-Faktor und Schichten“ heißt dort jetzt „Schichten der Karte“, weil der Value-Faktor von Modell 1 (`l_vf`) unter „Markt und Verlauf“ zählt. Das Vergleichsmodell ist nur Prüfung, es ändert weder Modell 1 noch die Wetten und setzt keine Frist neu in Gang. |

### Training

| # | Entscheidung |
|---|---|
| Q10/Q18 | Keine Mindestmengen. Das **erste Training läuft nach einer Woche** gesammelter Daten. Danach **automatisch jeden Montag** in `tagesablauf.morgen`, direkt nach dem Value-Dashboard und vor der Rennkarte. |
| Q18 | Jede Version wird eingefroren abgelegt (`<BASE>/toto/modelle/m1_vN.json`, `m2_vN.json`). Die Schattendatei vermerkt, welche Version lief. |
| Q20 | Am Anfang gibt es wenig Daten (etwa 40 bis 50 Rennen nach einer Woche), deshalb werden die Modelle kräftig zum Platzhalter hin gebremst: Modell 1 mit L2-Strafe um `log p_power`, Modell 2 mit Ridge zur Null-Bewegung. Die Strafe wird jeden Montag über eine zeitliche Kreuzvalidierung neu gewählt (seit Q45 erst ab 6 Wochen Daten, davor feste Strafe auf standardisierten Merkmalen). Trainiert wird immer auf allen bisherigen Daten. |
| Q22 | Schlägt das Training fehl, bleibt die alte Version aktiv und es kommt die Push-Meldung „Toto-Training fehlgeschlagen“. Bei Erfolg kommt eine kurze Meldung mit Version und Anzahl Rennen. |

### Dashboard

| # | Entscheidung |
|---|---|
| Q18/Q21 | Das Training wird im Value-Dashboard gezeigt, wie die bisherigen Modelltrainings: Anzahl Rennen, Koeffizienten mit Standardfehler, gewählte Strafe, Fit in der Kreuzvalidierung gegen den Platzhalter und, bei Modell 1, gegen den Markt 2 min (Q44); dazu der Sieger-Abschlag (Q42) und die Gerade des üblichen Abstands Festkurs ↔ Toto (Q46). |
| Q16 | Ein neuer Abschnitt **Toto-Schattenmodus** im bestehenden Value-Dashboard erscheint erst, wenn beide Modelle trainiert sind (ab etwa Woche 2). Er zeigt, kumuliert je Tag: Gewinn bei 1 Einheit je Toto-Kandidat zur echten Endquote; den Fehler von Modell 2 (mittlere Abweichung in log) gegen den Platzhalter, auf allen Startern und auf den Siegern (Q42); den Log-Loss von Modell 1 gegen Markt 2 min (Q44), Markt (Endquote) und Power. Die echte Bewertung kommt nur aus dem Schattenmodus, weil dort jede Woche eine eingefrorene Version läuft. |

## Begriffe (für `GLOSSARY.md`, bei der Umsetzung)

Q19 wurde offen gelassen. Die Empfehlung gilt, bis der Nutzer etwas anderes sagt.

- **Toto-Quote**: die laufende PMU-Siegquote vor dem Start. _Avoid_: Kurs, Quote ohne Zusatz
- **Endquote**: die Toto-Quote beim Start (`odds_final`). _Avoid_: Schlussquote
- **Quotenverlauf**: die Toto-Quoten eines Starters zu den festen Abfragezeitpunkten
- **Markt-Siegchance**: die Ausgabe von Modell 1. _Avoid_: „faire Quote mit Markt“, weil „faire Quote“ im Glossar schon 1 ÷ Modell-Siegchance heißt
- **Endquote-Prognose**: die Ausgabe von Modell 2
- **Toto-Value**: Markt-Siegchance × Endquote-Prognose × Sieger-Abschlag − 1 (Q42). _Avoid_: Value ohne Zusatz
- **Sieger-Abschlag**: der Faktor, um den die Endquote der Sieger im Schnitt unter der Endquote-Prognose liegt;
  Teil von Modell 2 (Q42). _Avoid_: Korrekturfaktor, Late-Money-Faktor
- **Markt 2 min**: die Siegchance nach der Toto-Quote 2 min vor dem Start, 1 ÷ Quote je Rennen normiert; Hürde
  für Modell 1 (Q44). _Avoid_: Marktchance (die Chance nach der Endquote)
- **Power-Siegchance**: die Siegchance nach dem Power-Modell vor Value-Faktor und Schichten (`sieg_blind`);
  Offset von Modell 1 und Platzhalter (Q49). _Avoid_: Modell-Siegchance (die enthält Value-Faktor und Schichten)
- **Toto-Kandidat**: ein Starter mit Toto-Value von mindestens +10 %
- **Wettregel**: die jeweils gültige Filtereinstellung des Value-Dashboards, nach der Value-Wetten gewählt werden.
  Sie ist austauschbar und wird mit Datum festgehalten. _Avoid_: Strategie ohne Zusatz

## Arbeitspakete (Reihenfolge)

1. **Erfassung** (**umgesetzt**; Vorrang, weil jeder Tag ohne Erfassung Daten kostet): `toto.py` mit der Abfrage je Rennen
   (PMU `participants`) und dem Anhängen an `toto_JJJJMMTT.csv`. Den Zeitplan berechnet eine reine Funktion aus
   den Startzeiten und der Uhrzeit, damit er testbar bleibt. Einbau in `tagesablauf.morgen` (Schleife bis zum
   letzten Rennen, Pause-Logik angepasst). Tests mit gefälschter Uhr und gefälschter PMU-Antwort.
2. **Schattenmodus mit Platzhaltern** (**umgesetzt** in `toto_schatten.py`: `merkmale()`, `bewerten()`,
   `rennen_schatten()` nach der 2-min-Abfrage in `toto.Erfassung`; der Pool-Umsatz fehlt, weil PMU ihn in
   `participants` nicht liefert): Merkmalsbau aus dem Quotenverlauf, Aufruf bei der 2-min-Abfrage (Q38),
   `schatten_JJJJMMTT.csv`. ~~Ergänzung von Endquote und Sieg in `tagesablauf.ergebnisse_holen`.~~ (entfällt, Q39) Die Schattenzeilen
   müssen über `race_id` und Startnummer mit den Dashboard-Zeilen verknüpfbar sein (Q27). Der Merkmalsbau liefert
   auch die Kennzeichen `fall_125` und `fall_160` (Q32) und ist eine reine Funktion, die Arbeitspaket 3 für das
   Training wiederverwendet.
3. **Training** (**umgesetzt** am 08.12.2026, siehe „Umsetzung Arbeitspaket 3“): `toto_modell.py` (Modell 1 als bedingtes Logit mit Offset, Modell 2 als Ridge, zeitliche
   Kreuzvalidierung für die Strafe, Versionen einfrieren). Montagslauf in `tagesablauf.morgen`, erster Lauf nach
   7 Tagen Daten. Dazu aus der Prüfung vom 06.12.2026 (Q42–Q49):
   - Modell 1 als Rang-Logit über die Plätze 1–3 mit gedämpften Stufengewichten, reine Sieg-Fassung als Vergleich
     in der rollierenden Prüfung (Q59).
   - Modell 1 mit `log p_power` als zusätzlichem Merkmal (Q43), `log Value-Faktor` (Q48), `log(sieg ÷ sieg_blind)`
     (Q49) und dem Verlauf als 60→5 und 5→2 min (Q45).
   - Modell 2 mit Normierung je Rennen (Q47) und Sieger-Abschlag (Q42), beide in `m2_vN.json`.
   - Alle Merkmale standardisiert, Mittelwerte und Streuungen eingefroren; feste Strafe bis 6 Wochen Daten, danach
     Kreuzvalidierung (Q45). Rollierende Prüfung ab der zweiten Woche gegen Platzhalter und Markt 2 min (Q44).
   - Quotenfall-Kennzeichen relativ zum üblichen Abstand Festkurs ↔ Toto auf derselben Quotenhöhe, Gerade im Modell
     eingefroren (Q46).
   - `toto_schatten.bewerten()` lädt die jüngste Version und schreibt Sieger-Abschlag und die Kennzeichen aus Q46
     zusätzlich in die Schattendatei.
   - Der erste Lauf zeigt außerdem, wie groß die beiden Hauptprobleme sind: Ø log(Endquote ÷ Toto 2 min) bei Siegern
     gegen alle Starter (Q42) und Log-Loss des Markts 2 min gegen Power (Q44).
   - Glossar berichtigen (Q49) und die Begriffe Sieger-Abschlag, Markt 2 min und Power-Siegchance aufnehmen.
   - Endquote und Sieger über `tagesergebnis.lesen()`, fehlende Karten-Werte (`sieg`) über `karte.py`;
     `merkmale()` schreibt zusätzlich `p_modell` (Q51);
     Zeilen mit `p_quelle` ≠ `blind` (Q58) gesondert behandeln.
   - **Prüfung „wirkt jedes Merkmal geradlinig?“** (ergänzt am 09.12.2026, `toto_modell.geradlinig`): auf den
     rollierenden Vorhersagen je Merkmal 5 gleich große Stufen (Kennzeichen: je Wert), getrennt für alle Starter,
     Favoriten (Toto 2 min < 4) und Außenseiter. Modell 1: A/E der Sieger je Stufe, Modell 2: Endquote ÷ Prognose je
     Stufe, jeweils mit z. Läuft bei jedem Training mit und steht in `m{1,2}_vN.json` unter `geradlinig`; ab 6 Wochen
     Daten nennt das Protokoll die auffälligen Stufen (|z| ≥ 3, streng, weil rund 150 Stufen gleichzeitig geprüft
     werden). Lesbar mit `toto_modell.geradlinig_text(m1["geradlinig"], "bew_5_2_rel")`. Ein Befund wird nicht direkt
     übernommen, sondern als Variante (Kennzeichen, Stufe, Wechselwirkung) in der rollierenden Prüfung bestätigt.
4. **Dashboard** (**umgesetzt** am 09.12.2026, siehe „Umsetzung Arbeitspaket 4“): Trainingsteil sowie der Abschnitt Toto-Schattenmodus in `value_bets.py` und
   `value_dashboard_template.html`. Der Abschnitt nutzt den eingestellten Filter (`auswahl()`) als Wettregel und
   zeigt die Strategien A, B, C und D (Q28, Q31, Q34), dazu die gültige Einstellung mit Datum (Q30, Q33a). Die
   Vorgabe des Dashboards kommt seit PR #310 schon aus `wettregel.json`; die Schwellen und das fristauslösende
   `ab`-Datum (ohne reine Einsatz-Änderungen, Q50) liest der Abschnitt über `wettregel.py` (Q52). Gezeigt werden außerdem: Zahlen vor dem `ab`-Datum als „rückwirkend“, der t-Wert des Unterschieds zu A,
   die Fristen aus Q33b (vier Wochen nach dem ersten Training) und Q33c (12 Wochen, frühestens 01.03.2027).
   Strategie A lässt sich vorziehen, weil sie nur vorhandene Daten braucht.

Danach die Begriffe ins Glossar (**erledigt** mit Arbeitspaket 3) und gegebenenfalls ein ADR zum Schattenmodus
(**erledigt**: `docs/adr/0004-toto-schattenmodus.md`).

### Nachträge zum Training (09.12.2026)

- **Prüfung „geradlinig“ mit Mindestgröße:** auffällig nur Stufen mit mindestens 20 Startern, bei Modell 1 zusätzlich
  mindestens 5 erwarteten Siegern (`GERADLINIG_MIN_STARTER`, `GERADLINIG_MIN_ERWARTET`). Anlass: in v1 standen
  Stufen mit 2 Startern und z +11 als auffällig. Kleine Stufen bleiben in der Tabelle.
- **Erklärungsanteile von Modell 1** (`toto_modell.anteile`, in der rollierenden Prüfung unter
  `pruefung.modell_1.anteile`): Gewinn an Log-Loss des Siegers gegenüber „alle gleich“ (1 ÷ Starter), aufgeteilt in
  Power-Siegchance, Value-Faktor und Schichten (Modell-Siegchance der Karte, `l_power + l_schicht`, gegen Power) und
  Markt und Verlauf (Modell 1 gegen Karte). Das Dashboard zeigt sie für die jüngste Version. v1 hat sie noch nicht. Gegenrechnung mit dem Markt zuerst: Q67.

### Umsetzung Arbeitspaket 4 (09.12.2026)

- **Aufteilung:** `toto_dashboard.py` liefert, was nicht vom Filter abhängt (Schattenwerte je Starter als Spalten
  `t_tv`, `t_ms`, `t_eq`, `t_ab`, `t_ver`, `t_q2`, `t_pp` im Pool, verknüpft über `race_id` und Startnummer; Training,
  Modell-Fit, Fristen, Schwellen als `DATA.toto`). Die Strategien rechnet die Seite (`totoStrategien` im Template),
  weil sie der eingestellten Regel folgen (Q26); getestet mit node wie die Simulation.
- **Strategien** je 1 Einheit Sieg zur Endquote, ohne Steuer, totes Rennen geteilt; Nichtstarter, offene Rennen und
  Regel-Picks ohne Endquote zählen nicht (Zahl wird genannt). A = Regel-Picks (Chance „Karte“), B = davon Toto-Value ≥
  Schwelle B, C = alle Starter mit Toto-Value ≥ Toto-Kandidat, D = B ∪ Kandidaten außerhalb der Regel (Haken „höchstens
  1 je Rennen“: nur in Rennen ohne B-Pick, dort der mit dem höchsten Toto-Value, Q34). Verglichen über die Tage mit
  Schattenzeilen einer eingefrorenen Version (`vN`); Platzhalter-Zeilen zählen weder dort noch im Modell-Fit. A über
  alle Renntage seit 18.10. steht darunter. t gegen A aus den Tagessummen (Mittel ÷ Standardfehler); für den Zusatz
  in D der t-Wert seines eigenen Gewinns.
- **Zeitraum:** „seit“ dem `ab` der gültigen Einstellung (`wettregel.frist_ab`: jüngster Eintrag, dessen Auswahl
  ohne `st` oder Schwellen sich ändert, Q50), „rückwirkend“ davor, „gesamt“.
- **Schwellen** aus `wettregel.json` (`wettregel.schwellen`, fehlen sie in einem Eintrag, gilt der vorige); im
  Dashboard zum Ausprobieren änderbar, mit Hinweis, wenn sie abweichen. Der Schattenmodus nimmt die
  Kandidaten-Schwelle seit heute auch aus `wettregel.json` (`toto_schatten._kandidat_ab`).
- **Modell-Fit** (Q16, Q33b) kumuliert je Tag, nur Rennen, in denen alle gewerteten Starter eine Schattenzeile einer
  eingefrorenen Version haben: Log-Loss des Siegers (Modell 1, Markt 2 min, Markt Endquote, Power) mit gepaartem z,
  mittlerer absoluter log-Fehler von Modell 2 gegen „Endquote = Quote 2 min“ auf allen Startern und auf den Siegern
  (mit Sieger-Abschlag). Die Seite zeigt den letzten Stand.
- **Training** (Q18, Q21): je Version Tage, Rennen, Strafen, Sieger-Abschlag und rollierende Prüfung; für die jüngste
  die Gewichte beider Modelle ± Standardfehler, die Gerade des üblichen Abstands Festkurs ↔ Toto und die auffälligen
  Stufen der Prüfung „geradlinig“.
- **Fristen:** früher Anzeiger = erstes Training + 28 Tage (Q33b), Prüfzeit = `ab` + 84 Tage (Q33c).
- **Sicherheit:** `PT2026_TOTO=0` lässt den Toto-Teil aus; `toto_dashboard.ergaenzen` fängt jeden Fehler ab, dann
  erscheint das Dashboard ohne den Abschnitt. Der Abschnitt ist bei „Claude-Tipps“ ausgeblendet.

### Umsetzung Arbeitspaket 3 (08.12.2026)

Festgelegt bei der Umsetzung, im Rahmen der Entscheidungen oben; jede Zahl steht auch in `m1_vN.json`/`m2_vN.json`.

- **Trainingsdaten neu gebaut statt aus der Schattendatei:** Je Tag mit Toto-Datei laufen `toto_schatten.merkmale()`
  (dieselbe Funktion wie im Schattenmodus) auf dem Quotenverlauf und dem Rennen der gespeicherten Karte
  (`karte.lesen`), Endquote, Plätze und Nichtstarter kommen aus `tagesergebnis.lesen()` (Q51). So zählen auch die
  Tage vor dem Schattenmodus (04.–06.12.) mit, und alte Schattendateien mit 3 Nachkommastellen (Q58) spielen keine
  Rolle. `sieg` kommt dabei direkt aus der Karte; `merkmale()` schreibt es seit heute als `p_modell` (je Rennen
  normiert) auch in die Schattendatei. Unterschied zur Schattenzeile: Die Karte ist der Stand am Tagesende, der
  Festkurs also der letzte bekannte (Q23). Nur Starter mit Toto-Quote 2 min in abgerechneten Rennen.
- **Modell 1:** Merkmale `log p_power`, `log Value-Faktor` (fehlt: 0), `log(sieg ÷ sieg_blind)` (nur bei
  `p_quelle` = `blind`, sonst 0), `log Festkurs` (fehlt: `log Toto 2 min`), `log Toto-Quote 2 min`, Bewegung 60→5
  und 5→2 min relativ zur Geraden (Q54), `fall_125`/`fall_160` relativ (Q46), `grosse_prise`. Rennen, in denen ein
  Starter keine Power-Siegchance hat (`p_quelle` = `fehlt`) oder der Sieger nicht unter den Zeilen ist, lernen nicht
  mit; die Zahl der Rückfälle auf `sieg` steht im Modell (`rueckfall_sieg`, Q58). Stufen als Gruppen mit
  Gruppengewicht 1 / 0,5 / 0,25; ein totes Rennen teilt das Ereignis; eine Stufe ohne Ereignis (z. B. kein Zweiter
  nach totem Rennen um den Sieg) entfällt. Standardfehler aus der bestraften Hesse-Matrix.
- **Modell 2:** Merkmale die vier Einzelbewegungen relativ, Marktanteil, Favoritenrang, Feldgröße, Uhrzeit,
  Abstand Festkurs ↔ Toto 2 min (fehlt: üblicher Abstand), `log Toto-Quote 2 min`, `grosse_prise`, Quotenfall relativ,
  `fehlt_60/30/15/5`. Der Sieger-Abschlag wird auf den Trainingsdaten selbst geschätzt (in der Stichprobe), auf den
  je Rennen normierten Prognosen.
- **Feste Strafe** (Q45): Modell 1 L2 = **50** (etwa die Information einer Woche: rund 45 Rennen × 1,75 gewichtete
  Ereignisse × Streuung eines standardisierten Merkmals im Rennen), Modell 2 Ridge = **500** (etwa die Starter einer
  Woche; bei standardisierten Merkmalen ist X'X je Merkmal = Zahl der Starter, also nach einer Woche halb gebremst).
- **Kreuzvalidierung ab 42 Tagen Daten** (erster bis letzter Trainingstag): Gitter 0,25 / 0,5 / 1 / 2 / 4 × feste
  Strafe, rollierend je Woche, Modell 1 nach Log-Loss des Siegers, Modell 2 nach mittlerem quadratischem log-Fehler.
- **Rollierende Prüfung** (Q44, Q45, Q59): Jede Kalenderwoche ab der zweiten mit Modellen (samt Geraden und
  Standardisierung) aus allen Wochen davor. Modell 1: Log-Loss des Siegers für Modell, reine Sieg-Fassung, Power,
  Markt 2 min und Markt der Endquote, gepaarte Differenzen mit z. Modell 2: mittlerer absoluter log-Fehler gegen
  „Endquote = Quote 2 min“ auf allen Startern und auf den Siegern (dort mit Abschlag).
- **Diagnose des ersten Laufs** (im Modell unter `diagnose`): Ø log(Endquote ÷ Toto 2 min) bei Siegern und allen
  (Q42), Log-Loss von Power, Markt 2 min und Markt Endquote in der Stichprobe (Q44), Steigungen der Geraden (Q46, Q54),
  Anteil der Favoriten (Toto 2 min < 4) mit rohem und relativem `fall_125`.
- **Wann:** das erste Training, sobald 7 Tage seit der ersten Toto-Datei vergangen sind (also am 11.12.2026 mit den
  Tagen 04.–10.12.), danach jeden Montag; nie zweimal am selben Tag. Trainiert wird auf allen Tagen vor dem
  Trainingstag. In `tagesablauf.morgen` nach dem Dashboard und vor der Karte (also auch vor einer Pause der VM);
  sind bis zur Karte keine 11 min, nach der Karte vor den Festkursen, sonst am Ende des Tages. Die Frist ist
  höchstens 10 min und endet spätestens 1 min vor dem nächsten Schritt; das Training prüft sie zwischen den Schritten
  und schreibt bei Überschreitung nichts. Version N gilt erst, wenn `m1_vN.json` und `m2_vN.json` da sind.
- **Schattenmodus:** `rennen_schatten()` lädt die jüngste Version (nicht lesbar: Platzhalter mit Warnung) und
  schreibt `modell_version` = `vN`, `sieger_abschlag`, `fall_125_rel`, `fall_160_rel` und `p_modell` dazu. Neue Spalten
  erscheinen erst ab dem nächsten Tag, weil der Kopf einer Tagesdatei bleibt.
- **Meldungen:** „Toto-Training vN fertig: …“ (Rennen, Starter, Tage, Strafe, Sieger-Abschlag, Differenz gegen
  Markt 2 min und Platzhalter) und „Toto-Training fehlgeschlagen: …“ gehen als Push. `PT2026_TOTO=0` schaltet auch
  das Training ab.

## Sicherheit des bisherigen Ablaufs

Rennkarte, Festkurse, Claude-Durchgang, Ergebnisse und Dashboard müssen weiter so funktionieren wie bisher. Die
Umsetzung berührt diesen Ablauf an drei Stellen:

| Stelle | Risiko |
|---|---|
| Schleife in `tagesablauf.morgen` (Abfragen bis zum letzten Rennen, geänderte Pause-Logik) | hoch: hier laufen Karte, Festkurse und der Start des Durchgangs |
| Training am Montag nach dem Dashboard und vor der Karte | mittel: Karte kommt zu spät, wenn das Training zu lange dauert |
| Dashboard (neuer Abschnitt; das Nachtragen der Endquote entfällt, Q39) | gering: es kommt nur etwas dazu |

Diese Schutzmaßnahmen gelten für alle Arbeitspakete:

1. **Ein Schalter für alles Neue:** Mit der Umgebungsvariablen `PT2026_TOTO=0` (bzw. in `~/.pt2026.env`) ist jeder
   Toto-Teil aus: keine Abfragen, kein Schattenaufruf, kein Training, kein Dashboard-Abschnitt. Die Pause-Logik
   arbeitet dann wie heute. Wenn am ersten Tag etwas hakt, wird nur der Schalter umgelegt, ohne Code zurückzunehmen.
2. **Fehler bleiben eingekapselt:** Jede Toto-Abfrage, jeder Schattenaufruf und das Training laufen in eigenem
   `try/except` (das Nachtragen der Endquote entfällt, Q39). Ein Fehler wird ins Protokoll geschrieben (bei Training: Push-Meldung),
   hält aber nie Karte, Festkurse, Durchgang, Ergebnisse oder Dashboard auf.
3. **Der bisherige Ablauf hat Vorrang:** Sind ein Festkurs-Schritt und eine Toto-Abfrage gleichzeitig fällig, kommt
   der Festkurs-Schritt zuerst, einschließlich Start des Durchgangs. Wird eine Toto-Abfrage dadurch zu spät, entfällt
   sie (Q24).
4. **Zeitlimit für das Training:** höchstens etwa 10 min. Reicht die Zeit bis zur Karte nicht, wird das Training auf
   nach der Karte verschoben. Bei Abbruch bleibt die alte Modellversion aktiv.
5. **Nichts Bestehendes wird überschrieben:** Neue Dateien liegen nur in `<BASE>/toto/`. Karte, die Merker des
   Durchgangs und `value_dashboard.html` werden nur ergänzt, nicht umgebaut. Ein Fehler im neuen
   Dashboard-Abschnitt lässt den Rest des Dashboards stehen.
6. **Tests:**
   - Alle bestehenden Tests (`python -m pytest -q tests`, darunter die Tests in `tests/test_tagesablauf.py`) und
     `python selftest.py` bleiben grün.
   - Neuer Test mit gestellter Uhr: Mit `PT2026_TOTO=0` laufen genau dieselben Schritte zur selben Zeit wie vorher,
     einschließlich Pausen und Weckzeiten.
   - Neuer Test: Mit Toto an bleiben die Festkurs-Schritte und der Start des Durchgangs unverändert. Eine Toto-Abfrage,
     die einen Fehler wirft, bricht den Tag nicht ab.
   - Neuer Test: Ein Training über dem Zeitlimit verzögert die Karte nicht.

**Was im Container nicht prüfbar ist:** die echte VM mit Drive über rclone, Cloud Scheduler und die Live-Antworten
von PMU. Deshalb wird am **ersten Live-Tag** das Protokoll `taeglich_JJJJMMTT.log` in Drive geprüft: Karte
pünktlich, Festkurse da, Durchgang ausgelöst, Toto-Abfragen vorhanden. Erst danach geht es mit dem nächsten
Arbeitspaket weiter. Bei Problemen wird `PT2026_TOTO=0` gesetzt.

## Rahmen

- Ein Commit je Arbeitspaket. Nach Code-Änderungen `python -m pytest -q tests`, bei Änderungen an Karte oder
  Pipeline auch `python selftest.py`.
- Wetten werden erst platziert, wenn der Nutzer den Schattenmodus ausdrücklich beendet. Das ist ein eigener Plan.

### Toto-Wetten direkt von der VM (für den späteren eigenen Plan, Stand 09.12.2026)

Wenn der Schattenmodus gezeigt hat, dass B oder D sich bewähren (Q33c), sollen die Toto-Wetten direkt von der VM
kommen, unmittelbar nach dem Schattenmodus bei der 2-min-Abfrage.

| # | Festgestellt bzw. entschieden |
|---|---|
| Q60 | **Wettstar nimmt Toto-Wetten bis direkt zum Start an** (Auskunft des Nutzers, 09.12.2026). Das 2-min-Fenster reicht also; der Entscheidungszeitpunkt bleibt 2 min (Q38). |
| Q61 | **Wettstars „Sieg (Toto)“ zahlt die PMU-Endquote aus** (Auskunft des Nutzers). Die Schattenzahlen zur echten Endquote gelten damit auch für Wetten über Wettstar. |
| Q62 | **Toto-Wetten über Wettstar ohne Wettsteuer** (Auskunft des Nutzers). Die Strategien A–D im Dashboard rechnen zu Recht ohne die 5 % (anders als die Festkurs-Wetten). |
| Q63 | **Mindesteinsatz Toto vermutlich 1 €** (Auskunft des Nutzers, vor dem eigenen Plan bestätigen). |
| Q64 | **Nicht über den Managed Agent.** Eine Claude-Sitzung je Auslösung braucht eine bis mehrere Minuten und schwankt stark. Stattdessen ein festes Playwright-Skript auf der VM (wie `bet_multi.py`), mit vorher eingeloggtem Browser, aufgerufen von `toto.Erfassung` direkt nach `rennen_schatten`; Auswahl nach festen Regeln (B oder D mit den Schwellen aus `wettregel.json`), Einsatz und Grenzen (Guthaben, höchstens 1 je Rennen) wie beim Wett-Agenten. Erwartet: 10–30 s je Wette. |

Vor dem eigenen Plan zu messen: wie viele Sekunden zwischen der 2-min-Abfrage und der fertigen Schattenzeile
vergehen (aus den Zeitstempeln der Toto-Dateien), und wie lange eine Toto-Wette bei Wettstar mit eingeloggtem
Browser dauert.

## Offene Punkte für später

- **Toto-Einsatz nach Benter** (Abgleich vom 11.12.2026), vor echten Toto-Wetten: Kelly mit Markt-Siegchance und Endquote-Prognose × Sieger-Abschlag statt Modell-Siegchance und Festkurs; der Druck des eigenen Einsatzes auf die Quote (Isaacs) in die Value-Rechnung (ändert Q13, sobald die Poolgröße bekannt ist); keine Untergrenze, die Kelly aufhebt; mehrere Pferde je Rennen nach Smoczynski & Tomkins (2010); Teil von Kelly nach der Schätzunsicherheit (Baker & McHale 2013).
- **Kombiwetten im Toto** (Couplé, Trio, Tiercé) mit Markt-Siegchance und λ aus `einlauf.py`; bei Benter kam der größte Teil des Gewinns aus Kombiwetten.
- Schwelle für den Toto-Kandidaten (+10 %) aus den Schattendaten neu wählen. Jede neue Schwelle ist ein neuer
  Eintrag in `wettregel.json` und setzt die Frist neu in Gang (Q33a, Q33c).
- Schwelle für Strategie B (Toto-Value ≥ 0) aus den Schattendaten wählen (Q28), ebenso als neuer Eintrag.
- Schwellen der Quotenfall-Kennzeichen (1,25 und 1,6, seit Q46 relativ zum üblichen Abstand) aus den
  Toto-Abfragen neu wählen, sobald genug Daten da sind; der Befund beruht auf der Endquote, nicht auf Toto 2 min
  (Q32, Q38, Q46).
- Sieger-Abschlag je Favoritenrang oder Bewegung statt eines einzigen Faktors, sobald genug Sieger da sind (Q42).
- In Modell 1 wieder die vier Einzelbewegungen statt 60→5 min, falls die Kreuzvalidierung es ab 6 Wochen trägt
  (Q45).
- Einfluss des eigenen Einsatzes, falls doch kleine Pools gespielt werden (Q13).
- Wechsel von Ridge zu Boosting bei Modell 2, sobald genug Daten da sind.
- **Ränge als Merkmale in Modell 1** (Rang der fairen Quote, Rang relativ zum Feld, Rang des Values; vorgeschlagen
  am 09.12.2026). Verhältnisse wie faire Quote ÷ Festkurs oder faire Quote ÷ Toto 60/15/2 bringen nichts Neues: in
  log sind sie Summen vorhandener Merkmale (`l_power`, `l_schicht`, `l_fk`, `l_toto`, Bewegungen). Ränge sind dagegen
  nicht linear. Ab etwa 6 Wochen Daten als Variante in der rollierenden Prüfung gegen das jetzige Modell; übernommen
  nur, wenn klar besser. Hinweis vorher: die Prüfung „geradlinig“ bei `l_power`.
- **Faire Quote in Modell 2** (vorgeschlagen am 09.12.2026): Modell 2 kennt das Power-Modell bisher nicht. Merkmal
  log(Toto-Quote 2 min ÷ faire Quote) prüft, ob das späte Geld dorthin geht, wo das eigene Modell den Wert sieht. Das
  ist in Modell 2 neue Information. Ebenfalls ab etwa 6 Wochen als Variante in der rollierenden Prüfung.

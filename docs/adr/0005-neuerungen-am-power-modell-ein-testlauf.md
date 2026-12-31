# Neuerungen am Power-Modell: ein Testlauf, feste Schwelle, jedes Ergebnis festgehalten

Eine Neuerung am Power-Modell (Merkmalsgruppe oder Lernverfahren) wird **einmal** auf dem Test-Abschnitt gegen das
**Bezugsmodell** geprüft, gepaart je Rennen am Log-Loss der Siegchance, mit 5 Seeds und der Einstellung der Karte.
Die Schwelle steht vorher fest: **z ≤ −2,7** übernehmen, **−2,7 < z ≤ −1,6** unklar (abgeschaltet lassen, einmal
wiederholen, sobald drei Monate neue Renntage da sind), sonst verwerfen und den Code entfernen. Den Testlauf bekommt nur
eine Neuerung, die auf der **Validierung** den kleineren Log-Loss der Power-Mischung hat (Differenz < 0); sonst lautet das
Urteil „verwerfen“ und der Testlauf entfällt. Das Ergebnis der Validierung wird festgehalten, bevor Testwerte erscheinen.
Für „keine“ (Bezugsmodell gegen sich selbst) und Probeläufe gilt diese Hürde nicht.
Einstellungen wie eine Halbwertszeit werden nur auf dem Lern-Abschnitt geschätzt oder auf der Validierung gewählt und vor
dem Testlauf festgehalten. Jeder beendete Lauf wird als Kommentar in seinem Issue festgehalten, auch ohne Erfolg;
Probeläufe zeigen keine Testwerte.

Grund: Dieselben Testtage dienten schon für Version 24. Wer dort mehrfach probiert und nur Erfolge notiert, findet
irgendwann einen Gewinn, der Zufall ist. Die Hürde auf der Validierung spart Testläufe für
Neuerungen, die schon dort nicht besser sind.

**Schwelle seit 31.12.2026 (Entscheidung des Nutzers, #381):** −2,7 statt −2,3. Für diese Testtage sind sieben Tests
eingeplant: die Gegner-Merkmale (`geg_`, #370) und sechs weitere Ideen. Das bisherige Niveau (z ≤ −2, einseitig) entspricht
nach Bonferroni bei sieben Tests etwa −2,7. Die Urteile zu #370 und #371 bleiben.

## Considered Options

- **z ≤ −2,3** – galt bis 31.12.2026, gerechnet für zwei geplante Tests (Gegner-Merkmale und Zeitverfall der
  Trainingszeilen). Für weitere Neuerungen auf denselben Testtagen zu locker. Kommen mehr als sieben Tests zusammen, ist die
  Schwelle neu festzulegen.
- **Unklare Neuerungen im Vorwärtstest mitrechnen** – verworfen: bräuchte ein zweites Modell im Tagesbetrieb.
- **Einzelne Merkmale nach dem Test herauspicken** – verworfen: wäre ein neuer Test auf denselben Tagen.
- **Zusatznutzen neben der Endquote als Maßstab** – verworfen: wird berichtet, entscheidet aber nicht.

## Consequences

- Eine Neuerung mit z = −2,1 wird nicht übernommen, auch wenn sie wahrscheinlich hilft.
- Eine übernommene Neuerung gehört zum Bezugsmodell der nächsten.

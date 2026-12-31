# Neuerungen am Power-Modell: ein Testlauf, feste Schwelle, jedes Ergebnis festgehalten

Eine Neuerung am Power-Modell (Merkmalsgruppe oder Lernverfahren) wird **einmal** auf dem Test-Abschnitt gegen das
**Bezugsmodell** geprüft, gepaart je Rennen am Log-Loss der Siegchance, mit 5 Seeds und der Einstellung der Karte.
Die Schwelle steht vorher fest: **z ≤ −2,3** übernehmen, **−2,3 bis −1,6** unklar (abgeschaltet lassen, einmal
wiederholen, sobald drei Monate neue Renntage da sind), sonst verwerfen und den Code entfernen. Einstellungen wie eine
Halbwertszeit werden nur auf der Validierung gewählt und vor dem Testlauf festgehalten. Jeder beendete Lauf wird als
Kommentar in seinem Issue festgehalten, auch ohne Erfolg; Probeläufe zeigen keine Testwerte.

Grund: Dieselben Testtage dienten schon für Version 24. Wer dort mehrfach probiert und nur Erfolge notiert, findet
irgendwann einen Gewinn, der Zufall ist.

## Considered Options

- **z ≤ −2,7** (Bericht vom 30.12.2026) – verworfen: gerechnet für 8 Gruppen. Geplant sind zwei Tests, die
  Gegner-Merkmale und der Zeitverfall der Trainingszeilen; dafür entspricht das bisherige Niveau (−2) etwa −2,3.
  Kommen weitere Neuerungen auf denselben Testtagen dazu, ist die Schwelle neu festzulegen.
- **Unklare Neuerungen im Vorwärtstest mitrechnen** – verworfen: bräuchte ein zweites Modell im Tagesbetrieb.
- **Einzelne Merkmale nach dem Test herauspicken** – verworfen: wäre ein neuer Test auf denselben Tagen.
- **Zusatznutzen neben der Endquote als Maßstab** – verworfen: wird berichtet, entscheidet aber nicht.

## Consequences

- Eine Neuerung mit z = −2,1 wird nicht übernommen, auch wenn sie wahrscheinlich hilft.
- Eine übernommene Neuerung gehört zum Bezugsmodell der nächsten.

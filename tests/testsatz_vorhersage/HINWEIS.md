# Vergleichsdaten des Vorhersage-Tests

**Nicht neu erzeugen, damit der Test wieder besteht.** Schlägt `tests/test_vorhersage_gleich.py` fehl, liefert ein
gespeichertes Modell auf der Karte andere Vorhersagen als vorher. Dann ist die Code-Änderung falsch, nicht diese
Dateien. Neu erzeugt werden sie nur, wenn der Nutzer das ausdrücklich entscheidet (Issues #366 und #367).

## Inhalt

Alles ist erfunden: Pferde, Rennen, Zeiten und Quoten. Echt sind nur die Bahnnamen, damit Bahn-Layout und Bahnlage
gefüllt sind.

- `rohtabellen/`: Rennen, Starter, Tracking, externe Läufe (05.03. bis 04.10.2025), so wie in Drive unter `parquet/`
- `standardzeiten/`: Standardzeiten und Going Allowances
- `heute/`: Programm und Starter des Kartentags 05.10.2025, dazu frühere Läufe wie aus der PMU-Abfrage
- `modelle/`: Power-Modell (Regression und „top3“, je zwei Läufe) und Value-Modell, ohne CatBoost
- `erwartet.json`: die Vorhersagen dazu, ungerundet

## Entstehung

Einmalig erzeugt am 31.12.2026 mit `python tests/vorhersage_fall_erzeugen.py`, vor der ersten Änderung zu #366:

- Code-Stand: `ee1915d8cbbc75d7a356842289a1057281ad3b1b`
- Python 3.13.18, LightGBM 4.7.0, numpy 2.5.3, pandas 3.0.5, pyarrow 27.0.0

Verglichen wird auf 1e-9 genau, damit eine andere Programmversion nicht stört.

`bahn_layout.csv` und `bahn_orte.py` gehen in die Merkmale ein: Eine geänderte Angabe zu den fünf Bahnen (Chantilly,
Deauville, Saint-Cloud, Vichy, Nantes) ändert auch die echte Karte und lässt den Test scheitern.

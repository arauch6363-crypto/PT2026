# Vergleichsdaten des Vorhersage-Tests

**Nicht neu erzeugen, damit der Test wieder besteht.** Schlägt `tests/test_vorhersage_gleich.py` fehl, liefert ein
gespeichertes Modell auf der Karte andere Vorhersagen als vorher. Dann ist die Code-Änderung falsch, nicht diese
Dateien. Neu erzeugt werden sie nur, wenn der Nutzer das ausdrücklich entscheidet (Issues #366 und #367).

## Inhalt

Alles ist erfunden: Pferde, Rennen, Zeiten, Endquoten und Morgenquoten. Echt sind nur die Bahnnamen, damit Bahn-Layout und Bahnlage
gefüllt sind.

- `rohtabellen/`: Rennen, Starter, Tracking, externe Läufe (05.03. bis 04.10.2025), so wie in Drive unter `parquet/`
- `standardzeiten/`: Standardzeiten und Going Allowances
- `heute/`: Programm und Starter des Kartentags 05.10.2025, dazu frühere Läufe wie aus der PMU-Abfrage
- `modelle/`: Power-Modell (Regression und „top3“, je zwei Läufe) und Value-Modell, ohne CatBoost.
  Value geht in die Siegchance ein (`fair_kappa`); die Prüfschwelle dafür war beim Erzeugen abgeschaltet, weil so wenige
  Rennen sie nicht erreichen.
- `erwartet.json`: die Vorhersagen dazu, ungerundet und (`karte_…`) gerundet wie auf der Karte

## Entstehung

Einmalig erzeugt am 31.12.2026 mit `python tests/vorhersage_fall_erzeugen.py`, vor der ersten Änderung zu #366:

- Code-Stand: `ee1915d8cbbc75d7a356842289a1057281ad3b1b`
- Python 3.13.18, LightGBM 4.7.0, numpy 2.5.3, pandas 3.0.5, pyarrow 27.0.0

Verglichen wird auf 1e-9 genau, damit eine andere Programmversion nicht stört.

## Angepasst

- 31.12.2026, #373, vom Nutzer entschieden: Den heutigen Startern fehlten Bahn-Layout, Zielgerade, Laufrichtung und
  Feldgröße (13 Merkmale). Neu gerechnet ist nur `erwartet.json` (`erwartet_schreiben` in `vorhersage_fall_erzeugen.py`);
  Rennen und Modelle sind unverändert. Ohne die vier Spalten ergeben sich genau die früheren Werte.

## Grenzen

- Standardzeiten und Going Allowances sind feste Eingaben. Eine Änderung an ihrer Berechnung (`standardzeiten.run`)
  fällt hier nicht auf.
- Eine Änderung an einem Merkmal fällt nur auf, wenn sie in den Bäumen des kleinen Modells etwas bewirkt. Einige
  Merkmale (z. B. der Rennverlauf `verlauf5_`) kommen darin nicht vor.

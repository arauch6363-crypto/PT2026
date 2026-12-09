---
name: merkzettel
description: "Pferd für die nächsten 3 Starts vormerken (Merkzettel der Rennkarte, PT2026): eintragen, ändern, löschen, anzeigen. Verwenden bei „merk dir …“, „Merkzettel“, „vormerken“, „unglücklich gelaufen, beim nächsten Mal …“."
---

# Merkzettel

Der Merkzettel ist `merkzettel.json` im Repo-Root. `racecard.run` und `racecard.festkurse_aktualisieren` lesen ihn
bei jedem Lauf (`racecard.merkzettel_laden` / `merkzettel_anwenden`). Läuft ein gemerktes Pferd, zeigt die Karte

- nur bei den **nächsten 3 Starts** nach dem Merk-Datum (`MERK_STARTS`; gezählt aus den Läufen der Datenbank,
  Nichtstarter zählen nicht) – mit „Start n/3“; ab dem 4. Start ist das Pferd vergessen,

- oben im Rennen den Kasten **★ Merkzettel heute** mit allen gemerkten Starts des Tages (antippen = zum Rennen),
- am Pferd das Kennzeichen **★ Merk** und darunter die Notiz,
- im Skill `rennkarten-durchgang-neu` die Zeilen `★ MERKZETTEL` (Übersicht) bzw. `★ Merkzettel des Nutzers` (Blatt).

## Eintrag anlegen

1. Lauf finden, nach dem das Pferd gemerkt wird (meist heute): `racecard.programm(datum)` liefert Rennen und Starter
   mit `horse`, `sire`, `finish_pos`, `odds_final`, `draw`, `comment` (PMU-Kommentar, französisch).
2. Eintrag in `pferde` ergänzen:
   - `pferd`: Name wie bei PMU,
   - `vater`: Vater (`sire`) – schützt vor Namensvettern,
   - `notiz`: Grund in Worten des Nutzers plus die Fakten des Laufs (Bahn, Rennen, Distanz, Box, Platz, Kurs, Kern
     des PMU-Kommentars auf Deutsch),
   - `gemerkt`: Datum dieses Laufs (JJJJ-MM-TT) – die Karte zeigt erst Starts danach,
   - `bis`: leer, außer der Nutzer nennt ein Ende.
3. `python3 -c "import json; json.load(open('merkzettel.json'))"` muss ohne Fehler laufen, dann committen und pushen –
   der Merkzettel wirkt erst, wenn die Karte (Colab) den Code aus dem Repo holt.

## Ändern, löschen, anzeigen

Notiz ergänzen oder Eintrag entfernen, wenn der Nutzer das sagt. Nach dem 3. Start zeigt die Karte das Pferd nicht
mehr; solche Einträge beim nächsten Aufruf löschen (meldet `merkzettel_anwenden` als „vergessen“). Soll ein Pferd
länger gemerkt bleiben, nach dem 3. Start mit neuem `gemerkt` neu eintragen. Anzeigen: die Einträge mit Notiz kurz
auflisten.

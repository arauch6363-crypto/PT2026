# Wett-Agent Wettstar (Sieg FK)

Spielt die Claude-Tipps eines Durchgangs (Aufgabe „Racecard-Durchgang“) und MODELL-Tipps (passend: Modell-Rang ≤ 3,
Value-Faktor ≥ 1,05 und Value ≥ 0; davon jedes mit Rang ≤ 2, Rang 3 nur mit dem höchsten Kelly-Anteil aller passenden;
nicht, wenn schon NAP/BET) als Festkurs-Siegwetten bei
wettstar-pferdewetten.de: **NAP 10 €, BET 5 €, MODELL 5 €** (Mindesteinsatz; Einsatz = max(1/8 Kelly, 1 % der Startbank, 5 €), NAP max(1/8 Kelly, 2 % der Startbank, 10 €), auf volle Euro), sofort nach der Auslösung, nur bei Festkurs ≥ Untergrenze (mq).

Reicht das Guthaben nicht für alle Tipps, wettet der Agent von oben (Payload-Reihenfolge = Startzeit), solange
Einsatz + 5 % Steuer gedeckt sind, und hört beim ersten ungedeckten Tipp auf – eine Grenze unterhalb des
Guthabens gibt es nicht, gespielt wird bis zur Bank 0. Er zahlt nie ein und holt nichts nach;
erst die nächste Auslösung mit ausreichendem Guthaben wettet wieder. Beispiel: 10 × 5 € bei 40 € → 7 Wetten
(7 × 5,25 € = 36,75 €).

- `SYSTEMPROMPT.md`: Konfiguration des Agenten (Eingabeformat, Sicherheitsregeln, Ablauf).
- `wettstar-bettor/`: Skill mit `scripts/bet_multi.py` (Playwright, ein Login für alle Wetten).
  Absichtlich nicht unter `.claude/skills/`, damit Claude-Code-Sessions in diesem Repo den Skill nicht laden.
- Zugangsdaten **nie** hier ablegen (das Repo ist öffentlich). `WS_USER`/`WS_PASS` als Secrets des
  deployten Agenten setzen.

Eingabe (Payload der API-Auslösung):

```json
{"datum": "2026-11-24", "durchgang": "durchgang_20261124_1412.json",
 "tipps": [{"race_id": "20261124R1C3", "rennen": "R1C3", "bahn": "DEAUVILLE", "zeit": "14:05",
            "nr": 7, "name": "PFERDENAME", "kennzeichen": "NAP", "fk": 6.5, "mq": 6.5}]}
```

Quellen in der Durchgang-Aufgabe: `nr`, `name` (= horse), `fk`, Urteil („wette“ → NAP, „klein“ → BET) aus den
Rennen dieses Durchgangs; `bahn`, `zeit`, `rennen` aus `durchgang.py plan`. `mq` ist die Untergrenze für den
Festkurs beim Wetten: bei NAP/BET der Festkurs beim Durchgang (gespielt wird zu diesem Kurs oder gar nicht; nur
ältere Durchgang-Dateien haben noch eine eigene Mindestquote `mq`). Nur neu bewertete Rennen schicken, damit
kein Tipp zweimal gespielt wird.

**Diagnose Wettschein (seit 09.12.2026, vorübergehend):** Bei einem LIVE-Lauf liest das Skript nach der ersten
bestätigten Wette einmal aus, welche Knöpfe der Wettschein mit „Vielen Dank für Ihre Wette“ hat und welche Cookies
und Speichereinträge sich durch die Wette ändern (nur Namen und ein kurzer Hash, nie Werte). Dazu zwei Proben, ob
die Anmeldung ohne neues Login reicht: A) neue Seite im selben Browser-Kontext, B) neuer Kontext nur mit den
Cookies. Es klickt dabei nichts an und wettet nichts; Ausgabe als Zeile `DIAGNOSE WETTSCHEIN: {…}`, das HTML des
Wettscheins unter `/tmp/ws/*_wettschein.html`. Ziel: künftig ein Login je Lauf statt eines je Wette. Abschalten mit
`WS_DIAGNOSE=0`; ausgebaut, sobald das Ergebnis da ist.

Test der Namens-/Bahnzuordnung und der Guthaben-Logik (ohne Browser): `python3 -m pytest -q tests/test_bet_multi.py`.

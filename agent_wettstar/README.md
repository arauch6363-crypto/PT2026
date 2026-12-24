# Wett-Agent Wettstar (Sieg FK)

Spielt die Claude-Tipps eines Durchgangs (Aufgabe „Racecard-Durchgang“) und MODELL-Tipps. **Ab 21.12.2026, bis auf
weiteres** (`wettregel.json` `claude_tipps: false`, `gold`): keine Claude-Tipps (NAP/BET) mehr, nur MODELL-Tipps der
Regel A/B und dazu je Rennen das **Gold-Pferd**: unter den Pferden mit Value > 0, Value-Faktor ≥ 1,10 (goldener
Rahmen der Karte) und Modell-Rang relativ (Rang − 1) ÷ (Starter − 1) ≤ 0,5 (beste Hälfte des Feldes) das mit dem besten Modell-Rang (Gleichstand: höherer Value-Faktor). Ist es schon ein A/B-Tipp, wird
es nicht doppelt gewettet. Im Payload als MODELL mit `klasse` "B" (Einsatz wie B), `gold: true` und `grund` „Gold: …“;
am Agenten selbst ändert sich nichts. **Ab 23.12.2026** Regel A/B
und statt des Gold-Pferds **Modell C** (`top_vf`): je Rennen das Pferd mit dem höchsten Value-Faktor ≥ 1,10 mit Value > 0,
nur wenn sein Modell-Rang relativ ≤ 0,5 ist (`rang_rel_max`; sonst keine Wette, kein Ersatz) und es nicht schon A/B ist.
Im Payload MODELL mit `klasse` "C" (bis 23.12.2026 "B", Einsatz wie B; **ab 24.12.2026 halbiert**: max(min(max(1/8 Kelly, 0,75 %), 1,5 %) der Startbank, 5 €);
dafür müssen Skill und Systemprompt des deployten Agenten aktualisiert sein, ein älteres Skript setzt C wie A), `top_vf: true` und `grund` „Modell C: …“; über der Grenze von 20 Tipps je Auslösung
fallen diese zuerst weg. **Ab 16.12.2026 Regel A/B**
(`wettregel.json` `regel_ab`): A = Modell-Rang 1 mit Value > 0 und Value-Faktor ≥ 1,00, oder Modell-Rang 2 ebenso, wenn
Rang 1 im Rennen keinen Value hat; höchstens 1 je Rennen (bei Gleichstand im Modell-Rang alle gleichrangigen). B = A und Value-Anteil (Pferde mit Modell-Rang ≥ 4 und
Value > 0 ÷ max(Starter − 3, 1)) ≤ 0,20. Einsatz A max(1/8 Kelly, 1 %, 5 €), B min(max(1/8 Kelly, 1,5 %, 5 €), 3 %) der
Startbank. Jeder MODELL-Tipp trägt im Payload `klasse`, `anteil`, `grund` und (mit bekannter Startbank) `einsatz`; der
Agent schreibt `klasse` in bets.json. Bis 15.12.2026 galt (passend: Modell-Rang ≤ 3,
Value-Faktor ≥ 1,05 und Value ≥ 0; davon jedes mit Rang ≤ 2, Rang 3 nur mit dem höchsten Kelly-Anteil aller passenden;
dazu ab 14.12.2026 jedes Pferd mit Modell-Rang 1 und Value > 0 (Festkurs × Siegchance − 1), auch mit Value-Faktor < 1,05;
nicht, wenn schon NAP/BET oder schon MODELL – jedes Pferd höchstens eine Wette) als Festkurs-Siegwetten bei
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

Test der Namens-/Bahnzuordnung und der Guthaben-Logik (ohne Browser): `python3 -m pytest -q tests/test_bet_multi.py`.

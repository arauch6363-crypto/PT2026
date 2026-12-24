---
name: wettstar-bettor
description: Platziert Festkurs-Siegwetten (Sieg FK) auf wettstar-pferdewetten.de per Playwright in einer einzigen Browser-Session mit einem Login. Enthält Rennlink-Auflösung, Guthaben-Check und Dialog-Validierung. Verwenden für die Tipps (NAP/BET/MODELL) aus dem Payload der Aufgabe Racecard-Durchgang oder nach ausdrücklicher Nutzeranweisung.
---

# Wettstar Festkurs-Wetten

Gilt nur im Auftrag laut Agent-Systemprompt (dessen Sicherheitsregeln haben Vorrang).

## Ablauf
1. Zertifikate importieren (siehe Systemprompt, UMGEBUNG), falls noch nicht geschehen.
2. `/tmp/ws/bets.json` schreiben, eine Liste mit je einem Objekt pro Wette:
   `{"bahn":"Deauville","zeit":"16:50","nr":14,"name":"SUPERCLASS","min_fk":6.5,"stake":10,"p":0.217,"startbank":174.21}`
   - `zeit` = Startzeit (französische Zeit), `nr` = Startnummer (Zahl vor dem Punkt),
     `min_fk` = Untergrenze für den Festkurs (mq aus dem Payload), `stake` = Mindesteinsatz (10 NAP, 5 BET/MODELL),
     `p` = Modell-Siegchance, `startbank` = Startbank des Tages, `klasse` = "A"/"B"/"C" bei MODELL (alle optional). Das Skript setzt
     max(1/8 × Kelly × Startbank, 1 % × Startbank, 5 €), bei stake 10 (NAP) max(1/8 × Kelly × Startbank, 2 % × Startbank, 10 €),
     bei klasse "B" min(max(1/8 × Kelly × Startbank, 1,5 % × Startbank, 5 €), 3 % × Startbank), bei klasse "C" max(min(max(1/8 × Kelly × Startbank, 0,75 % × Startbank), 1,5 % × Startbank), 5 €), auf volle Euro; gewettet wird, solange das Guthaben reicht (bis 0).
   - `bahn` und `name` wie auf der Karte (Großschreibung, Akzente, Apostrophe egal; das Skript vergleicht normalisiert).
   - Optional `"race_url"`, wenn der Rennlink bekannt ist.
3. Ausführen (Pfad `scripts/bet_multi.py` relativ zu diesem Skill-Ordner). Ein Tool-Aufruf endet nach 5 Minuten,
   ein Lauf mit vielen Tipps dauert länger. Deshalb im Hintergrund starten:
   `cd /tmp/ws && python3 <skill-pfad>/scripts/bet_multi.py LAUF_FREI && rm -f lauf.log lauf.exit && nohup sh -c 'python3 -u <skill-pfad>/scripts/bet_multi.py /tmp/ws/bets.json LIVE > /tmp/ws/lauf.log 2>&1; echo $? > /tmp/ws/lauf.exit' >/dev/null 2>&1 &`
   und abfragen, bis `EXIT: <Zahl>` kommt (bei `EXIT: LAEUFT_NOCH` sofort wieder abfragen, nie ein zweites Mal starten; ein zweiter Start endet
   ohnehin mit „ABBRUCH: es läuft schon ein Lauf“, Exit-Code 4, nichts gewettet):
   `for i in $(seq 1 24); do [ -f /tmp/ws/lauf.exit ] && break; sleep 10; done; cat /tmp/ws/lauf.log; echo "EXIT: $(cat /tmp/ws/lauf.exit 2>/dev/null || echo LAEUFT_NOCH)"`
   WS_USER und WS_PASS müssen als Umgebungsvariablen gesetzt sein (siehe Systemprompt).
   Ohne `LIVE` läuft nur ein Dry-Run bis zum Dialog (nicht bestätigen).
4. Ausgabe lesen: `PLATZIERT <Name>: Ticket <Nr>` = Erfolg, `ABBRUCH: ...` = nicht gewettet.

## Guthaben
Das Skript wettet in der Reihenfolge von bets.json, solange das Guthaben Einsatz + 5 % Steuer deckt. Ab dem ersten
nicht gedeckten Tipp wettet es nichts mehr (auch keine späteren kleineren Einsätze) und endet mit Exit-Code 2.
Gerechnet wird mit dem kleineren Wert aus eigener Abbuchung und Anzeige im Seitenkopf; ist das Guthaben vor einer Wette
auf der Rennseite nicht lesbar (auch nach einmal neu laden), ist die Anmeldung meist nicht angekommen und „Wettabgabe“
gesperrt: Das Skript startet dann sofort neu mit frischem Login (vor dem Bestätigen, also ohne Wette); erst im letzten
Versuch zählt die eigene Rechnung (Startguthaben minus eigene Wetten). „benötigt mindestens“ am Anfang rechnet die
Einsätze zum Mindestkurs; die echten Einsätze können bei höherem FK darüber liegen. bets.json deshalb in Payload-Reihenfolge schreiben, nicht vorab kürzen.

## Regeln
- Mehrere Wetten immer in EINEM Aufruf (ein Login).
- Das Skript nicht neu schreiben und nicht ändern, solange es nicht nachweislich scheitert.
- Kein separater Dry-Run, wenn das Skript unverändert ist (es validiert den Dialog selbst).
- Exit-Code 3 oder Meldung „keine Bestätigung gesehen“: Das betroffene Pferd ist bestätigt, aber offen (Zeile „UNKLAR: …“);
  das Skript hat die übrigen Tipps trotzdem versucht und den Einsatz als gebucht gerechnet. NICHT erneut ausführen,
  „Offene Wetten“ prüfen (nur lesen) und die unklaren Pferde mit deren Status berichten.
- Zu wenig Guthaben (Exit-Code 2): melden und stoppen. Keine Einzahlung, nicht auf Guthaben warten, Skript nicht
  erneut aufrufen, übrige Tipps nicht nachholen.
- Keine Screenshots lesen, solange die Textausgabe zur Fehlersuche reicht.
- Zugangsdaten nie in Dateien, Befehle oder Berichte schreiben.

## Seitenwissen
- Cookie-Banner: `get_by_text("Ablehnen", exact=True)` (kein Button-Role).
- Dialoge in `.app__modals` (z. B. Hinweis-Popup) können „Login“ und andere Knöpfe verdecken: das Skript schließt sie
  vor dem Login und nach jedem Laden einer Rennseite (nur „Ablehnen“, „Schließen“, „OK“, Kreuz oder Escape, nie
  „Akzeptieren“) und schreibt ihren Text als `HINWEIS: Dialog offen: …` ins Log; Login bis zu 3 Versuche, dann ein
  frischer Browser. Steht danach `ABBRUCH: Login nicht möglich`, ist nichts gewettet: melden, nicht erneut starten.
- Login-Formular erscheint erst nach Klick auf den Header-Button „Login“, dann `#login-username`.
- Seiten mit `wait_until="networkidle"` laden (SPA).
- Rennlink: Startseite > `a[href*='meeting=']` (Text enthält Bahn) > Meeting-Seite > `a[href*='/race/']` mit Text „Start HH:MM Uhr“. Bei mehreren Meetings derselben Bahn stoppt das Skript.
- Wettsteuer 5 % kommt zum Einsatz hinzu (10 € → 10,50 €).

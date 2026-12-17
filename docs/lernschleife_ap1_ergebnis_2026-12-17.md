# Lernschleife – Ergebnis Arbeitspaket 1 (17.12.2026)

Pool und Messgrößen ohne LLM (`docs/umsetzungsplan_lernschleife_2026-12-16.md`, AP 1). Gebaut ist, was die Schleife
täglich sammelt und womit sie misst. Claude-Läufe kostet nichts davon.

## Was gebaut ist

| Teil | Datei | Was es tut |
|---|---|---|
| Pool | `lernschleife/pool.py` | Erntet je Renntag alle Rennen mit Live-Durchgang, Einlauf und sauberem Kartenstand; teilt sie fest per Hash der race_id auf (Ideen 50 %, Prüf 35 %, Tresor 15 %) |
| Leck-Wächter | `pool.leck` | Nimmt ein Rennen nur auf, wenn sein Kartenstand nichts vom Ausgang weiß: Status leer oder `PROGRAMMEE`, kein `result`, keine Formzeile und kein Lauf ab dem Renntag |
| Messgrößen | `lernschleife/metriken.py` | p_fk, p_end, b, g, z je Starter; u, e, Ertrag je Kandidat; gepaarter Unterschied ΔM1, ΔM1b, ΔM2 je Rennen; Bootstrap über Renntage; Bericht für den Champion |
| Tagesablauf | `tagesablauf.lernschleife_ernten`, Aufruf in `taeglich.py` | Nach dem Holen der Ergebnisse jeden Morgen die letzten 14 Tage nachernten. Fehler werden nur protokolliert und halten den Tag nie an |
| Skill-Fassung | `durchgang.skill_fassung`, Feld `skill_fassung` | Jede neue Durchgang-Datei trägt eine Kennung des Skill-Inhalts (12 Stellen sha256). Der Pool übernimmt sie je Rennen |

Ablage unter `<BASE>/lernschleife/pool/`:
- `tage/JJJJMMTT.json`: je Rennen Teil, Zeit, Bahn, Stand und Skill-Fassung des Durchgangs, Live-Urteile (Nr., Urteil,
  Festkurs, Spanne, Modell, Value), Markt je Starter (Festkurs, Endquote, Platz, Nichtstarter), Sieger; dazu die
  übersprungenen Rennen mit Grund.
- `karten/JJJJMMTT/<race_id>.json.gz`: der Kartenausschnitt, mit dem das Rennen später blind nachgespielt wird.

Befehle:

```
python3 -I lernschleife/pool.py ernten --base BASE --tag JJJJMMTT        # ein Tag (macht der Tagesablauf)
python3 -I lernschleife/pool.py ordner ORDNER --pool POOL                # flacher Ordner mit Drive-Dateien
python3 -I lernschleife/metriken.py champion --pool POOL [--teil pruef] [--ab JJJJMMTT] [--bis JJJJMMTT]
```

Tests: `tests/test_lernschleife_pool.py`, `tests/test_lernschleife_metriken.py`, je ein neuer Test in
`tests/test_tagesablauf.py` und `tests/test_durchgang.py`. Gesamtlauf: 341 bestanden, 11 übersprungen.

## Startpunkt des Champions

Pool aus den Drive-Dateien vom 01.12. und 04.–16.12.2026: 13 Tage, 128 Rennen, 347 Kandidaten. Kein Rennen fiel durch
den Leck-Wächter. Aufteilung: Ideen 65, Prüf 47, Tresor 16 Rennen.

| Urteil | n | Siege | b (Quotenbewegung) | b bereinigt | z (Lauf gegen Markt) | Ertrag | ROI |
|---|---|---|---|---|---|---|---|
| wette | 20 | 3 | +0,33 | +0,37 | +0,04 | −5,3 | −26 % |
| klein | 31 | 9 | +0,32 | +0,43 | +0,17 | +23,5 | +152 % |
| nein | 296 | 36 | +0,06 | +0,20 | +0,07 | – | – |

(Ertrag in Einheiten zum Festkurs: wette 1, klein 0,5. „b bereinigt“ = b minus das Mittel aller Starter derselben
Festkurs-Klasse.)

| Kennzahl | Wert | 90-%-Intervall über Renntage |
|---|---|---|
| Trennung Tipp − nein in b | +0,27 | +0,17 … +0,35 |
| … bereinigt um die Quotenhöhe | +0,20 | +0,10 … +0,31 |
| … in z | +0,04 | −0,03 … +0,10 |
| Korrelation e mit b | +0,22 | +0,18 … +0,27 |

Die Werte stimmen mit AP 0 überein (dort mit eigenem Skript berechnet). Das ist die Messlatte für den ersten
Herausforderer: Er soll die Trennung in b und die Korrelation e mit b halten (Kürzung) oder heben (Zusatz).

Vorsicht beim Lesen:
- Der Ertrag beruht auf 12 Siegen bei 51 Tipps. „klein“ mit +152 % sind vor allem zwei, drei Außenseiter-Siege; als
  Ziel taugt der Ertrag weiterhin nicht (Plan: nur berichten).
- Im Prüf-Pool allein (47 Rennen) ist die Trennung nur +0,12 (Intervall +0,01 … +0,28). Das zeigt, wie dünn eine
  Teilmenge von zwei Wochen ist, und bestätigt die Schrittgröße von etwa 200 Rennen.

## Abweichungen vom Plan

- **Ab 01.12. statt ab 15.11.** Der Skill wurde im November fast täglich umgebaut (35 angenommene Vorschläge der
  Ergebnisanalyse). Durchgänge aus dieser Zeit zeigen einen anderen Skill als den heutigen und taugen nicht als
  Vergleichswert für den Champion. Für Fehlerbilder im Ideen-Pool lassen sie sich jederzeit mit
  `pool.py ordner` nachernten.
- **Auch im Dezember ist der Champion nicht eine Fassung.** Am 11.12. (Kandidat ab 0 % Value) und am 14.12.
  (Leitfrage, Wechsel zum letzten Lauf, 90-Tage-Form) hat sich der Skill geändert. Die Durchgang-Dateien hielten
  bisher nicht fest, mit welcher Fassung sie entstanden. Deshalb neu: das Feld `skill_fassung`. Ab jetzt vergleicht
  die Schleife einen Herausforderer nur mit Live-Urteilen derselben Champion-Fassung. Für den Startpunkt oben ist die
  Mischung hinnehmbar; er beschreibt „den Skill im Dezember“.
- **Ablage**: Statt einer Datei je Rennen eine Tagesdatei plus Kartenausschnitte (übersichtlicher, ein Lesezugriff
  je Tag).
- **Platz**: Ein Kartenausschnitt ist gepackt etwa 0,25 MB groß (fast nur das Rennen selbst mit Formdaten). Bei rund
  250 Rennen im Monat sind das etwa 60–80 MB im Monat in Drive.
- **Erwartung für z** kommt aus dem Pool selbst (Festkurs-Klassen), nicht aus `pmu_runners` allgemein. So passt sie
  zu den Rennen, die der Skill überhaupt sieht.

## Was als Nächstes kommt (AP 2)

- Die VM erntet ab dem nächsten Lauf von selbst, sobald dieser Branch in `main` ist. Bis dahin entsteht kein Pool in
  `<BASE>`.
- AP 2 braucht den Prompt für das nächtliche Nachspielen (`claude_projekt/aufgabe_lernschleife_nachts.md`), die
  volle A/A-Prüfung mit 40 Rennen (daraus δ für die Annahmeregel) und eine geplante Aufgabe, die du anlegst.

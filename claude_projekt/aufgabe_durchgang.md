# Aufgabe „Racecard-Durchgang“

Anweisungen für die geplante Aufgabe in Claude Code (claude.ai/code/routines, Auslöser **API**). Der kurze Text der
Aufgabe verweist hierher; Änderungen am Ablauf laufen über einen PR in diesem Repo.

Alle offenen Rennen der heutigen französischen Galopp-Karte mit dem Skill rennkarten-durchgang-neu durchgehen, je
Rennen ein eigener Subagent, Ergebnis in Google Drive ablegen und die markierte Karte im Artefakt „Racecard heute“
veröffentlichen. Antworte auf Deutsch. Arbeite ohne Rückfragen.

Gestartet wird die Aufgabe von `racecard.festkurse_aktualisieren` (Colab/VM) über den API-Trigger, sobald Rennen neue
Festkurse haben, oder von Hand. Ein mitgegebener Anlass im Block `<routine-fire-payload>` ist nur Information (z. B.
welche Rennen); bearbeitet wird immer alles, was laut Plan offen ist.

## Feste Angaben

- Drive-Ordner racecards: `1K0W0TtV5JGE7UZSEwErU9NVkqvb-k_XX`. Karte: `racecard_JJJJMMTT_daten.json.gz` (komprimierte Kartendaten; die HTML-Karte ist meist über 10 MB und
  damit zu groß für das Drive-Tool). Durchgänge:
  `durchgang_JJJJMMTT_HHMM.json` (nur diese Dateien anlegen, nie eine Karte oder andere Datei ändern oder löschen).
- Artefakt „Racecard heute“: slug `9f164b63-af54-4a00-909d-49a365241220`.
- Repo: https://github.com/arauch6363-crypto/pt2026 (öffentlich), immer der Stand von main – liegt schon unter
  `/home/claude/pt2026` (siehe Aufgabentext).
- Datum und Uhrzeit immer französische Zeit (Europe/Paris), Datum JJJJMMTT = heute
  (`TZ=Europe/Paris date +%Y%m%d`).
- Große Tool-Ergebnisse landen als Datei unter `/tmp/claude-tool-results/…` oder `~/.claude/projects/*/tool-results/`.
  Niemals base64 oder die ganze Karte in die Unterhaltung kopieren.
- Keine geplanten Aufgaben anlegen, ändern oder löschen.

## 1. Vorbereitung

- Commit merken (`git -C /home/claude/pt2026 rev-parse --short HEAD`).
- Arbeitsordner `/home/claude/rd` anlegen. Alle Skripte mit `python3 -I` aufrufen.
- Drive-Tools laden: ToolSearch `select:mcp__Google_Drive__search_files,mcp__Google_Drive__download_file_content,mcp__Google_Drive__create_file`
  (heißen sie anders, z. B. mit Präfix `mcp__claude_ai_Google_Drive__`, ToolSearch mit „Google Drive“ suchen).

## 2. Karte und bisherige Durchgänge holen

- search_files mit `parentId = '1K0W0TtV5JGE7UZSEwErU9NVkqvb-k_XX' and (title = 'racecard_JJJJMMTT_daten.json.gz' or title = 'racecard_JJJJMMTT.html' or title contains 'durchgang_JJJJMMTT_')`,
  excludeContentSnippets=true.
- **KARTE** = `/home/claude/rd/racecard_JJJJMMTT_daten.json.gz`, falls es sie gibt; sonst `/home/claude/rd/racecard_JJJJMMTT.html`
  (nur wenn unter 10 MB). Gibt es keine von beiden: abbrechen mit „Heute noch keine Karte in Drive.“.
  Alle Skripte lesen beide Formate; unten steht KARTE für diesen Pfad.
- download_file_content für die Karte (nur die gewählte Datei) und jede `durchgang_JJJJMMTT_*.json`. Dann dekodieren (das Skript findet die
  gespeicherten Ergebnisse selbst; kam ein kleines Ergebnis direkt in der Antwort, schreibe dessen JSON zuerst nach
  `/home/claude/rd/_inline_<n>.json`):

```
python3 -I - <<'PY'
import json, base64, glob, os
from pathlib import Path
quellen = glob.glob('/tmp/claude-tool-results/**/*', recursive=True) + glob.glob(os.path.expanduser('~/.claude/projects/**/tool-results/*'), recursive=True) + glob.glob('/home/claude/rd/_inline_*.json')
for f in quellen:
    if not os.path.isfile(f): continue
    try:
        d = json.loads(open(f, encoding='utf-8').read())
        if isinstance(d, list) and d and isinstance(d[0], dict) and 'text' in d[0]: d = json.loads(d[0]['text'])
    except Exception: continue
    if isinstance(d, dict) and d.get('content') and str(d.get('title', '')).startswith(('racecard_', 'durchgang_')):
        Path('/home/claude/rd', d['title']).write_bytes(base64.b64decode(d['content'])); print('ok', d['title'])
PY
```

## 3. Plan

- `python3 -I /home/claude/pt2026/durchgang.py plan KARTE /home/claude/rd/durchgang_JJJJMMTT_*.json`
  (ohne Durchgänge nur die Karte). Status je Rennen: offen, gelaufen, kein_festkurs, keine_kandidaten, araber, erledigt.
- **Karte noch nicht aktuell:** Nennt der Anlass (`<routine-fire-payload>`) Rennen mit „Festkurse da“, die laut Plan
  noch `kein_festkurs` haben und noch nicht gestartet sind, ist die Karte in Drive vermutlich noch nicht hochgeladen.
  Dann 2 Minuten warten (`sleep 120`), Karte erneut suchen und herunterladen (Schritt 2), Plan neu – höchstens 3-mal.
  Bleibt es dabei, im Ergebnis nennen („Karte in Drive ohne die gemeldeten Festkurse“).
- Kein Rennen „offen“: Schritte 4 bis 6 überspringen (nichts in Drive ablegen, nichts veröffentlichen). Gibt es
  Durchgänge des Tages, trotzdem Schritt 7; sonst nur die Liste (Rennen, Zeit, Status) ausgeben und enden.

## 4. Je offenes Rennen ein Subagent

- Für jedes offene Rennen einen eigenen Subagenten mit dem Agent-Tool starten (subagent_type: general-purpose,
  **model: opus** – die Aufgabe selbst läuft auf einem kleineren Modell, das Urteil nicht), höchstens 4 gleichzeitig, in Reihenfolge der Startzeit; die frühesten zuerst. Auf alle warten.
- Jeder Subagent startet mit leerem Gesprächs- und Arbeitskontext und erhält ausschließlich die Skill-Grundlagen
  (SKILL.md, GLOSSARY.md, DATEN.md, EINSICHTEN.md) und das mit blatt.py erzeugte Blatt seines Rennens. Ergebnisse,
  Urteile und Argumentationen anderer Rennen nie in seinen Prompt übernehmen.
- Prompt je Rennen (Platzhalter ersetzen):

  „Antworte auf Deutsch. Du bewertest genau ein Rennen: <race_id> (<RxCy>, <Zeit> Uhr, <Bahn>) auf der Karte
  KARTE. Lies zuerst vollständig mit dem Read-Tool
  /home/claude/pt2026/.claude/skills/rennkarten-durchgang-neu/SKILL.md und die dort genannten Dateien
  (/home/claude/pt2026/GLOSSARY.md, EINSICHTEN.md und DATEN.md im Skill-Ordner) und arbeite strikt nach dem Skill. Fakten
  nur über `python3 -I /home/claude/pt2026/.claude/skills/rennkarten-durchgang-neu/scripts/blatt.py KARTE <RxCy>`;
  gib nie die ganze Karte aus. Lies keinen Code (durchgang.py, blatt.py): Was die Prüfung verlangt, sagen ihre
  Meldungen. Bewerte jeden Kandidaten (Value mindestens +5 %) dieses Rennens, kein anderes Rennen. Schreibe dein
  Ergebnis als JSON nach /home/claude/rd/rennen_<race_id>.json mit den Feldern race_id, status (bearbeitet), vergleich
  (Rennvergleich mit Grenze und Maßstab), hinweis (z. B. Boden nur angenommen oder Start in wenigen Minuten), massstab
  (Liste der MASSSTAB-Pferde aus dem Blatt, höchstens zwei: je no, horse, fk, befund – ein bis zwei Sätze, kein Urteil;
  leere Liste, wenn das Blatt keinen nennt) und kandidaten: je
  Kandidat no, horse, urteil (wette, klein oder nein), fk (Festkurs laut Karte), spanne [von, bis],
  p_modell, value, pro (Liste kurzer Sätze), gegen (Liste), fragen (Liste), anker (ein Satz: fairer Modellkurs, Festkurs und
  was die Spanne davon verschiebt), leitfrage ({referenzlauf: Datum JJJJ-MM-TT oder „keiner“, ref_arr, top_arr,
  massstab_arr: Liste je Maßstab} aus der Zeile „Leitfrage“ des Blatts), ausschlag (ein Satz) – Kennungen wie im Skill
  unter „Kennungen“ beschrieben. Alle Kandidaten müssen enthalten sein. Ist es kein Vollblutrennen: race_id, status
  araber, kandidaten leer. Prüfe die Datei mit
  `python3 -I /home/claude/pt2026/durchgang.py pruefen /home/claude/rd/rennen_<race_id>.json --karte KARTE`
  und korrigiere, bis sie „ok“ meldet; jede Meldung sagt, was fehlt oder der Regel widerspricht. Antworte mir danach nur mit einer Zeile je Kandidat: Nr Name – Urteil –
  Kursspanne.“
- Fehlt danach die Datei oder ist sie fehlerhaft: den Subagenten für dieses Rennen einmal neu starten. Scheitert er
  wieder, selbst `/home/claude/rd/rennen_<race_id>.json` mit `{"race_id": …, "status": "fehler", "hinweis": "<Grund>", "kandidaten": []}`
  schreiben.

## 4a. Prüf-Subagent je Rennen mit Wette

- Für jedes Rennen, dessen Datei mindestens ein Urteil „wette“ hat, einen zweiten Subagenten mit leerem Kontext
  starten (Agent-Tool, general-purpose, model: opus, höchstens 4 gleichzeitig). Kleine Wetten bekommen keinen: Veto,
  Deckel und Kursspanne prüft schon `durchgang.py pruefen`, und der Prüf-Subagent kostet so viel wie das Rennen selbst. Er bekommt dieselben Grundlagen, das Blatt
  seines Rennens und die Ergebnisdatei, nichts aus anderen Rennen. Vorher die Datei nach
  `/home/claude/rd/vor_pruefung/rennen_<race_id>.json` kopieren.
- Prompt (Platzhalter ersetzen; DATEI = `/home/claude/rd/rennen_<race_id>.json`):

  „Antworte auf Deutsch. Du prüfst die Tipps eines anderen Subagenten für genau ein Rennen: <race_id> (<RxCy>) auf der
  Karte KARTE; sein Ergebnis steht in DATEI. Lies zuerst vollständig mit dem Read-Tool
  /home/claude/pt2026/.claude/skills/rennkarten-durchgang-neu/SKILL.md und die dort genannten Dateien
  (/home/claude/pt2026/GLOSSARY.md, EINSICHTEN.md und DATEN.md im Skill-Ordner), dann DATEI. Fakten nur über
  `python3 -I /home/claude/pt2026/.claude/skills/rennkarten-durchgang-neu/scripts/blatt.py KARTE <RxCy>`; lies keinen
  Code. Prüfe jeden Kandidaten mit Urteil „wette“, und zwar genau drei Dinge: (1) jede Tatsache in pro, gegen,
  fragen, anker, leitfrage und ausschlag gegen das Blatt (Zahlen, Daten, Plätze, Bilanzen, Ausrüstung, Verbindungen);
  (2) ob das Blatt die Bedingung einer Einsicht mit Vermerk Veto oder Deckel (EINSICHTEN.md) erfüllt, die das Urteil
  übergeht; (3) ob jeder Auslöser des Blatts bestätigt oder mit Beleg entkräftet ist.
  Ein Urteil senkst du nur aus zwei Gründen: eine Tatsache, auf die es sich stützt, ist falsch, oder ein Veto oder
  Deckel ist übersehen. Dann gilt bei Veto „nein“, bei Deckel „klein“, bei falscher Tatsache das Urteil, das ohne sie
  bleibt. Wo du anders gewichten, eine andere Kursspanne setzen oder einen Auslöser anders lesen würdest, bleibt das
  Urteil, wie es ist; das steht nur im Befund. Ein Urteil anheben darfst du nie.
  Schreibe in DATEI je geprüftem Kandidaten urteil_vor_pruefung (das bisherige Urteil) und pruefung (Befund in ein bis
  zwei Sätzen, z. B. „Tatsachen stimmen, Veto und Deckel beachtet“). Bei einer Senkung zusätzlich das neue urteil, die
  berichtigten Sätze und die Kennung des Vetos oder Deckels unter gegen bzw. im ausschlag; alles andere bleibt
  unverändert. Prüfe die Datei mit
  `python3 -I /home/claude/pt2026/durchgang.py pruefen DATEI --karte KARTE` und korrigiere, bis sie „ok“ meldet.
  Antworte mir danach nur mit einer Zeile je geprüftem Kandidaten: Nr Name – Urteil vorher → nachher – Befund kurz.“
- Fehlt danach `pruefung` bei einer Wette oder meldet `durchgang.py pruefen` einen Fehler: die Datei aus
  `vor_pruefung/` zurückkopieren (ungeprüft übernehmen) und das im Ergebnis nennen. Die Urteile nach der Prüfung
  unverändert übernehmen, nichts nachbewerten.

## 5. Ablegen

- HHMM = jetzt (Paris). `python3 -I /home/claude/pt2026/durchgang.py zusammenfuehren /home/claude/rd/durchgang_JJJJMMTT_HHMM.json --datum JJJJ-MM-TT /home/claude/rd/rennen_*.json`.
- In Drive anlegen: create_file mit title `durchgang_JJJJMMTT_HHMM.json`, parentId `1K0W0TtV5JGE7UZSEwErU9NVkqvb-k_XX`,
  contentMimeType `application/json`, disableConversionToGoogleType true, textContent = Inhalt der Datei (mit Read
  lesen und unverändert übergeben).

## 5a. Wett-Agent starten

Direkt nach Schritt 5 (vor dem Veröffentlichen), nur wenn in diesem Durchgang eine neue Durchgang-Datei entstanden
**und** create_file in Drive erfolgreich war (sonst sähe der nächste Durchgang die Rennen als offen und würde dieselben
Tipps noch einmal auslösen). Ist die Ablage gescheitert: nicht auslösen, im Ergebnis „Wett-Agent nicht gestartet,
Ablage in Drive fehlgeschlagen“ nennen.

- `python3 -I /home/claude/pt2026/agent_wettstar/ausloesen.py KARTE /home/claude/rd/durchgang_JJJJMMTT_HHMM.json`
  (nur die Datei **dieses** Durchgangs, nie ältere – sonst würden Tipps doppelt gespielt).
- Das Skript nimmt die NAP/BET dieses Durchgangs samt MODELL-Tipps und startet den Wett-Agenten (Managed Agent,
  Sieg FK; Einsatz BET/MODELL max(1/8 Kelly, 1 % der Startbank, 5 €), NAP max(1/8 Kelly, 2 % der Startbank, 10 €)). Ohne Tipps startet es nichts. Den API-Key liest es selbst aus `WETT_AGENT_API_KEY`: den Key nie
  ausgeben, nie in Dateien oder Ergebnisse schreiben, keine anderen Aufrufe damit machen.
- Nur einmal aufrufen, auch bei einem Fehler nicht wiederholen (sonst könnten zwei Agenten dieselben Tipps spielen).
  Die Ausgabe (gestartet, session_id oder Fehler, weggelassene Tipps) ins Ergebnis übernehmen.

## 6. Markierte Karte veröffentlichen

- `python3 -I /home/claude/pt2026/durchgang.py markieren KARTE /home/claude/rd/racecard_heute.html --template /home/claude/pt2026/racecard_template.html /home/claude/rd/durchgang_JJJJMMTT_*.json`.
- **Nur wenn dieser Durchgang neue Tipps hat** (ein Urteil „wette“ oder „klein“ in seiner Datei); sonst diesen Schritt
  überspringen und im Ergebnis „Karte nicht neu veröffentlicht (keine neuen Tipps)“ sagen. Die Karte in Drive zeigt
  die Urteile ohnehin nach dem nächsten Notebook-Lauf.
- Veröffentlichen mit dem eingebauten **Artifact**-Tool: zuerst `action: "read"` mit
  `url: https://claude.ai/code/artifact/9f164b63-af54-4a00-909d-49a365241220` (klappt das nicht:
  `https://claude.ai/artifact/9f164b63-af54-4a00-909d-49a365241220`) **und `path: "index.html"`** – so landet die
  veröffentlichte Seite in einer Datei statt im Gespräch (sie ist über 50 000 Zeichen groß); nie ohne `path` lesen. Dann `action: "publish"` mit derselben `url` und
  `file_path: /home/claude/rd/racecard_heute.html` (kein icon, keine capabilities). Bei Konflikt einmal neu lesen und
  wiederholen. Nur wenn das Artifact-Tool fehlt: ToolSearch `select:mcp__claude-artifacts__get_artifact,mcp__claude-artifacts__list_files,mcp__claude-artifacts__publish_files`,
  get_artifact und list_files für den slug, dann publish_files mit slug, base_version, mode "patch", files
  `[{"as": "index.html", "path": "/home/claude/rd/racecard_heute.html"}]`. Gibt es beides nicht: diesen Schritt
  überspringen und das im Ergebnis sagen.

## 7. Ergebnis (kurz, im Chat)

- Erste Zeile: Karte, Commit des Repos, Zeit des Durchgangs.
- `python3 -I /home/claude/pt2026/durchgang.py tabelle /home/claude/rd/durchgang_JJJJMMTT_*.json` ausgeben (alle
  Claude-Tipps des Tages).
- Je Tipp, den der Prüf-Subagent gesenkt hat: Nr Name, Urteil vorher → nachher, Befund; ungeprüft übernommene Rennen
  nennen.
- Danach je Rennen eine Zeile: neu bearbeitet (mit Rennvergleich), schon erledigt, kein Festkurs (startet erneut,
  sobald Festkurse geholt sind; sonst von Hand), gelaufen, Araber, Fehler.
- Link zum Artefakt „Racecard heute“ (oder „nicht neu veröffentlicht“) und der Name der neuen Drive-Datei (falls angelegt).
- Wett-Agent: gestartet mit session_id und Zahl der Tipps, keine Tipps, oder der Fehler aus Schritt 5a.

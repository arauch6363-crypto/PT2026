# Issue tracker: GitHub

Issues und Specs dieses Repos liegen als GitHub-Issues in `arauch6363-crypto/PT2026`. Das Repo ist öffentlich: keine Zugangsdaten, Kontostände oder persönlichen Angaben in Issues.

## Conventions

Alle Befehle nutzen `gh api` (REST). `gh issue` und `gh pr` brauchen GraphQL und werden in Claude-Code-Cloud-Sitzungen abgelehnt; `gh api` geht überall. Vorab: `R=repos/arauch6363-crypto/PT2026`.

- **Create an issue**: `gh api $R/issues -f title="..." -F body=@datei.md` (mehrzeiligen Text erst in eine Datei schreiben), Labels mit `-f 'labels[]=...'`
- **Read an issue**: `gh api $R/issues/<n>` (Text und Labels) und `gh api "$R/issues/<n>/comments?per_page=100"`
- **List issues**: `gh api "$R/issues?state=open&per_page=100&page=1" --jq '.[] | select(.pull_request == null) | {number, title, body, labels: [.labels[].name]}'`, bei Bedarf `&labels=<label>`. Der Endpunkt liefert auch PRs, daher der `select`-Filter. Weiter mit `page=2`, bis eine Seite roh weniger als 100 Einträge hat.
- **Comment on an issue**: `gh api $R/issues/<n>/comments -F body=@datei.md`
- **Apply a label**: `gh api $R/issues/<n>/labels -f 'labels[]=...'`
- **Remove a label**: `gh api -X DELETE $R/issues/<n>/labels/<label>`
- **Close**: erst kommentieren, dann `gh api -X PATCH $R/issues/<n> -f state=closed`

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

Bei `yes` laufen PRs durch dieselben Labels und Zustände wie Issues:

- **Read a PR**: `gh api $R/pulls/<n>`, Kommentare wie beim Issue, Diff mit `gh api $R/pulls/<n> -H 'Accept: application/vnd.github.diff'`
- **List external PRs for triage**: `gh api "$R/pulls?state=open&per_page=100"`, nur `author_association` gleich `CONTRIBUTOR`, `FIRST_TIME_CONTRIBUTOR`, `FIRST_TIMER` oder `NONE`
- **Comment / label / close**: dieselben Issue-Befehle, mit der PR-Nummer

Issues und PRs teilen sich die Nummern. `gh api $R/issues/<n>` findet beide; bei einem PR ist `pull_request` gesetzt.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Issue samt Kommentaren lesen (siehe „Read an issue“).

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: ein Issue mit Label `wayfinder:map`, das Notes / Decisions-so-far / Fog enthält.
- **Child ticket**: ein Issue mit Label `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`), als Sub-Issue an die Map gehängt: `gh api $R/issues/<map>/sub_issues -F sub_issue_id=<db-id>`. Die Datenbank-ID ist `gh api $R/issues/<n> --jq .id`, nicht die `#`-Nummer. Klappt das nicht: Aufgabenliste in der Map und `Part of #<map>` oben im Ticket.
- **Blocking**: `gh api $R/issues/<child>/dependencies/blocked_by -F issue_id=<db-id des Blockers>`. Klappt das nicht: Zeile `Blocked by: #<n>, #<n>` oben im Ticket. Frei ist ein Ticket, wenn alle Blocker geschlossen sind.
- **Frontier query**: `gh api "$R/issues/<map>/sub_issues?per_page=100"`; weg fallen geschlossene, zugewiesene und solche mit offenem Blocker (`gh api $R/issues/<child>/dependencies/blocked_by` oder die `Blocked by`-Zeile). Das erste in Map-Reihenfolge gewinnt.
- **Claim**: `gh api $R/issues/<n>/assignees -f 'assignees[]=arauch6363-crypto'`, als erster Schreibzugriff der Sitzung.
- **Resolve**: Antwort als Kommentar, Issue schließen, dann in der Map unter Decisions-so-far einen Verweis ergänzen (Kern + Link).

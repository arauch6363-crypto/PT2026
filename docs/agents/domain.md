# Domain Docs

Wie die Engineering-Skills die Fachdokumentation dieses Repos nutzen. Layout: single-context.

## `GLOSSARY.md` statt `CONTEXT.md`

Das Glossar dieses Repos ist `GLOSSARY.md` im Hauptordner. Nennt ein Skill `CONTEXT.md`, ist zum Lesen wie zum Schreiben `GLOSSARY.md` gemeint. Keine `CONTEXT.md` und keine `CONTEXT-MAP.md` anlegen.

## Before exploring, read these

- **`GLOSSARY.md`**: Begriffe
- **`docs/adr/`**: die ADRs zum Bereich, an dem gearbeitet wird
- **`MERKMALE.md`**: Merkmale des Modells, nur wenn die Aufgabe sie berührt

## Use the glossary's vocabulary

Fachbegriffe in Issue-Titeln, Vorschlägen, Hypothesen und Testnamen so verwenden, wie `GLOSSARY.md` sie definiert; die unter _Avoid_ genannten Wörter meiden.

Fehlt ein Begriff, ist das ein Hinweis: Entweder nutzt das Projekt ihn nicht (dann anders formulieren), oder es gibt eine echte Lücke (dann für `/domain-modeling` notieren).

## Flag ADR conflicts

Widerspricht ein Ergebnis einem ADR, das offen sagen statt ihn still zu übergehen:

> _Widerspricht ADR 0004 (Toto-Schattenmodus), sollte aber neu besprochen werden, weil …_

---
status: proposed
---

# Lernschleife: Herausforderer gegen Champion an getrennten Rennen, gemessen an der Quotenbewegung

Der Skill `rennkarten-durchgang-neu` lernt nicht mehr aus Vorschlägen je Einzelfall (ADR 0003), sondern in einer
Schleife: Ein Herausforderer (der Skill mit genau einer Änderung) spielt Rennen eines eigenen Prüf-Pools blind nach
und wird gepaart mit dem Champion verglichen. Gemessen wird die Quotenbewegung nach dem Durchgang (normierte
Festkurs-Chance gegen normierte Endquote) über alle Kandidaten, dazu der Lauf gegen den Markt; Tokens sind
Nebenbedingung. Vereinfachungen müssen nur nicht schlechter sein, Ergänzungen klar besser. Der Testsatz mit den
Urteilen des Nutzers (ADR 0002) bleibt Leitplanke, nicht Ziel. Grund: Bis 24.11. wurden 35 von 36 Vorschlägen
angenommen, jeder aus wenigen Fällen geprüft an denselben Rennen; so wächst der Skill mit jedem Zufall.
Plan und offene Fragen: `docs/umsetzungsplan_lernschleife_2026-12-16.md`.

## Considered Options

- **Ertrag oder Siegquote als Ziel** – verworfen: bei wenigen Tipps je Tag reines Rauschen (ADR 0002); Ertrag wird
  monatlich je Skill-Version berichtet.
- **Weiter am Urteil des Nutzers messen** – verworfen als Ziel: Die Schleife soll über das hinaus lernen, was der
  Nutzer schon weiß. Seine Urteile bleiben Leitplanke und Ideenquelle.
- **Mehrere Herausforderer gleichzeitig** – verworfen: Der beste von vielen sieht schon durch Zufall gut aus.
- **Ideen an denselben Rennen prüfen, aus denen sie stammen** – verworfen: Das ist die Überanpassung, die die
  Schleife vermeiden soll.

## Consequences

- Jedes Rennen gehört per Hash dauerhaft zu Ideen-Pool, Prüf-Pool oder Tresor.
- Ins Nachspiel kommt nur ein Kartenstand ohne Wissen aus dem Rennen (Leck-Wächter). Die letzte Kartendatei eines
  Tages erfüllt das bisher (AP 0).
- Ein Backtest in Python vor der Prüfung ist erwünscht (anders als in ADR 0003).
- Ein Schritt dauert etwa zwei Wochen (rund 200 Rennen, AP 0); feine Umformulierungen sind nicht messbar und werden
  nicht geprüft.

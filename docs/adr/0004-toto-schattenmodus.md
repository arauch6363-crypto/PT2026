# Toto-Modell erst im Schattenmodus, gemessen an der Regel

Weil der Buchmacher Festkurswetten irgendwann ablehnen dürfte, soll ein Toto-Modell Value im PMU-Toto finden. Es läuft
zuerst nur im **Schattenmodus**: 2 min vor dem Start wird je Starter protokolliert, was das Modell sagt
(`<BASE>/toto/schatten/`), gewettet wird nicht. Die **Regel wählt aus, das Toto-Modell siebt aus**: Bewertet wird, ob
die Regel-Picks mit positivem Toto-Value (B) oder die Regel plus Toto-Kandidaten (D) mehr bringen als die Regel allein
(A), je 1 Einheit zur echten Endquote. Bewährt ist das Modell frühestens 12 Wochen nach der gültigen Einstellung in
`wettregel.json` und nur, wenn zusätzlich beide Modelle ihre Platzhalter schlagen. Erst danach gibt es einen eigenen
Plan für echte Toto-Wetten.

## Considered Options

- **Sofort zum Toto wetten** – verworfen: Bei etwa 20 aussortierten Picks je Woche braucht ein Unterschied von
  30 Prozentpunkten rund vier Monate, bis er sicher erkennbar ist; vorher wäre jede Wette ein ungeprüfter Versuch.
- **Toto-Modell als eigene Strategie ohne Regel** (nur C) – verworfen als Maßstab: C wird gezeigt, aber die Regel
  bleibt die Grundlage, weil sie sich zum Festkurs schon bewährt hat.
- **Regel fest in die Schattendatei schreiben** – verworfen: Die Regel wird erst bei der Auswertung angewendet, so
  lässt sich jede spätere Regel rückwirkend über alle Schattentage prüfen.

## Consequences

- Jede Änderung an Auswahl oder Schwellen ist ein neuer Eintrag in `wettregel.json` und setzt die 12-Wochen-Frist neu
  in Gang; eine reine Einsatz-Änderung nicht. Zahlen vor dem `ab`-Datum zeigt das Dashboard nur als „rückwirkend“.
- Die Modelle lernen auf allen Startern, nicht nur auf Regel-Picks; eine Regeländerung braucht kein neues Training.
- Details und alle Einzelentscheidungen: `docs/umsetzungsplan_toto_2026-12-02.md`.

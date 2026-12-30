# Recherche: neue Merkmale für das Power-Modell (30.12.2026)

Stand: Merkmalsversion 24 (`MERKMALE.md`, `power_modell.py`). Reine Recherche: nichts umgesetzt, nichts an echten
Renndaten gemessen. Wo „Einschätzung“ steht, gibt es keine Quelle mit einer Zahl für unser Problem.

Lesestand je Quelle: **[V]** = Volltext geladen, die einschlägigen Teile gelesen; **[A]** = nur Abstract gelesen;
**[S]** = nur Suchtreffer/Snippet gesehen; **[R]** = eigener Befund aus dem Repo. Vollständige Liste in Abschnitt 6.

## 1. Kurzfassung

Vier Beobachtungen am Code bestimmen die Auswahl:

1. **Die Gegner sieht das Modell nur über Rang und Feldmittel.** Abstand zum Besten, Dichte an der Spitze und eine
   Siegchance aus den Ratings fehlen (`feld_relativ`, `power_modell.py:1404`).
2. **Kein Rating kennt seine Unsicherheit.** RTR lernt immer mit K = 0,5 (`rtr_arr.py:113`), egal ob 2 oder 40 Läufe
   dahinterstehen oder eine Pause dazwischen lag; das Markt-Rating hat eine Gewichtssumme, aber keine Lernrate.
3. **Kein Merkmal misst das Können des Jockeys unabhängig vom Pferd.** Der Score mittelt A/E Platz, Pos+ und €/Lauf
   (`_score`, `power_modell.py:259`): A/E misst nur, was der Markt übersehen hat; Pos+ und €/Lauf enthalten das Pferd.
4. **Alle Trainingszeilen zählen gleich**, ob drei Jahre oder drei Wochen alt (`_lgb_daten`, `power_modell.py:1982`).

Geordnet nach erwartetem Nutzen ÷ Aufwand (Reihenfolge = Einschätzung):

| Nr | Vorschlag | Lücke im heutigen Set | Beleg-Stärke | Aufwand | Daten da? |
|----|-----------|-----------------------|--------------|---------|-----------|
| 1 | Feld-Merkmale: Abstand zum Besten, Chance aus Ratings, Dichte (`geg_`) | nur Rang und Abstand zum Mittel | mittel: Modellform gut begründet, Nutzen neben `_dz` nicht belegt | klein (Sekunden je Lauf, kein Neubau) | ja |
| 2 | Zustandsraum-Rating mit Unsicherheit aus Längen (`kal_`) | RTR mit festem K, ohne Varianz | gut (Ski, Biathlon, Wasserspringen, Fechten); Gegenevidenz bei sehr verrauschten Ergebnissen | mittel | ja |
| 3 | Jockey- und Trainer-Können um das Pferd bereinigt (`gem_`) | Scores mischen Pferd und Mensch | mittel: Methode gut belegt (Formel 1), keine Galopp-Zahl gefunden | mittel | ja |
| 4 | Zeitverfall der Trainingszeilen (kein Merkmal, sondern Gewicht) | alte Zeilen zählen voll | mittel (Fußball), für Bäume nicht belegt | klein | ja |
| 5 | Führungs-Chance und Stil × erwartetes Tempo (`fuehr_`) | nur Zahl der Tempomacher und Mittelwert | mittel: Windschatten belegt, Vorhersagewert nur durch eigene Befunde gestützt | mittel | ja, wo Tracking oder Kommentar vorliegt |
| 6 | Form auf das heutige Alter hochgerechnet (`reif_`) | alte Läufe eines jungen Pferdes zählen unverändert | mittel (zwei Studien, USA und Japan) | klein bis mittel | ja |
| 7 | Voriger Jockey reitet heute einen Gegner (`wahl_`) | nur `chg_jockey_score`, `stall_erster` | schwach: keine Studie gefunden | klein | ja |
| 8 | Trend von Tempo und Schrittlänge über die Läufe (`trk_trend_`) | nur Einzelwerte und Bestwerte | schwach für Leistung (belegt für Verletzungen) | mittel | nur mit Tracking |

**Vorab zu klären** (Abschnitt 2.0): TR und ARR enthalten im Training einen kleinen Blick in die Zukunft. Und
`neuerungen_testen` muss vor den neuen Gruppen umgestellt werden, sonst wird ihr Nutzen überschätzt (Abschnitt 5).

## 2. Die Vorschläge

### 2.0 Vorab: Vorgriff in TR und ARR prüfen

Beim Lesen aufgefallen, kein Literaturthema, aber es betrifft jedes Merkmal, das auf TR oder ARR aufbaut:

- **TR:** Die Going Allowance eines Renntags wird aus den „anderen Läufen“ der Pferde geschätzt, und das schließt
  **spätere** Läufe ein (`_loo_mittel`, `timeform_ratings.py:149`, Aufruf Zeile 275; ebenso `_bestes_anderes` beim
  Upgrade, dort nur zum Schätzen der gemeinsamen Beiwerte). Im Training fließt in den TR vom Mai also auch das Rennen
  vom Juni ein, das gerade vorhergesagt wird. In der Tageskarte gibt es diese späteren Läufe noch nicht.
- **ARR:** Fehlende Ratings werden mit dem „ersten bekannten Rating“ vergleichbarer Pferde gefüllt, gleich wann es
  vergeben wurde (`ratings_ergaenzen`, `rtr_arr.py:221`). Das eigene Pferd ist ausgeschlossen.
- **RTR** ist sauber: Es läuft in zeitlicher Reihenfolge und nimmt als Startwert das Rating des Laufs selbst.

Einschätzung: Beides ist stark gemittelt und vermutlich klein; gemessen ist es nicht. **Prüfung:** Für etwa 20 Testtage
TR und ARR nur mit den Daten bis zum Vortag rechnen, mit den Trainingswerten vergleichen (Streuung der Differenz
**innerhalb** des Rennens) und das fertige Modell auf beiden Fassungen auswerten. Ist der Log-Loss mit der sauberen
Fassung merklich schlechter, ist der heutige Testwert zu günstig. Alle Vorschläge unten sind so gebaut, dass das nicht
vorkommen kann: Tag für Tag, heutige Zeilen gehen nie ein (Muster `_markt_rating`, `power_modell.py:445`).

### 2.1 Feld-Merkmale jenseits des Mittels (`geg_`)

**Was:** Für jedes Pferd nicht nur „wie weit über dem Schnitt“, sondern „wie stark ist der beste Gegner, wie viele sind
in Reichweite, welche Siegchance folgt aus den Ratings“.

**Haben wir / neu:** `_rk` und `_dz` je Merkmal aus `RELATIV` (`power_modell.py:78`, `:1395`), dazu `feld_aelter`,
`feld_erfahrener`. Keines davon unterscheidet ein Feld mit einem überragenden Gegner von einem mit fünf ordentlichen,
wenn das Mittel gleich ist. Bei zwei Pferden an der Spitze kennt das Pferd auf Rang 1 seinen Vorsprung nicht.

**Beleg:** Im Logit-/Plackett-Luce-Modell hängt die Chance eines Pferdes von Σ exp(Stärke) **aller** Gegner ab, nicht
vom Mittel: Bolton & Chapman 1986 [A] (200 Rennen), Benter 1994/2008 [A], Dong et al. [V] mit 6.328 Rennen aus Hongkong
(normierte Log-Likelihood −17,67 nur mit Pferdestärken, −16,99 mit Gewicht, Box und Marktmeinung; nur auf den
Trainingsdaten gemessen, sagt also nichts über unseren Gewinn). Das Sieg-Modell bildet die Summe zwar im Lern-Ziel,
aber die Bäume können einen Split nicht vom Abstand zum Besten abhängig machen; das Regressions-Modell auf den
Platzanteil kennt sie gar nicht. Eine Studie, die genau diese Merkmale neben Rang und Mittel prüft, habe ich nicht
gefunden.

**Berechnung** in `feld_relativ` (läuft nach dem Zwischenspeicher, also kein Neubau). Für s aus `markt_rating`,
`formz_arr`, `rtr` und später `kal_mu`; fehlende Werte zählen als Feldmittel:

```
beta[s]    = _a_schaetzen(...) nur auf dem Lern-Abschnitt    # markt_rating ist schon ln-Chance: Start beta = 1
e_j        = exp(beta · s_j)
geg_{s}_lo  = beta·s_i − ln Σ_{j≠i} e_j                      # log-Chance gegen das ganze Feld
geg_{s}_db  = s_i − max_{j≠i} s_j                            # > 0: Vorsprung des Besten, < 0: Rückstand auf ihn
geg_{s}_d3  = s_i − (3.-bester Gegner)                       # Platz-Reichweite
geg_nah     = Zahl der Gegner mit |s_j − s_i| < 0,5 · Streuung im Feld     (s = markt_rating)
geg_streu   = Standardabweichung von s im Feld               # klares oder offenes Rennen
geg_ohne    = Anteil der Gegner ohne Rating                  # wie viel ist über das Feld bekannt
```

`geg_streu` ist für alle Pferde gleich und wirkt im Softmax nur über Wechselwirkungen.

**Risiken:** Stark mit `_dz` korreliert, deshalb nur für drei bis vier Ratings bilden, nicht für alle Merkmale aus
`RELATIV`. beta nie auf Testtagen schätzen; es gehört in die Meta-Datei, damit die Karte denselben Wert nutzt.

**Prüfen:** `NEUE_MERKMALE["Gegner"] = ["geg_"]`. Zusatzfrage: Fällt der Gewinn bei Regression und Sieg-Modell
getrennt an? Erwartung (Einschätzung): eher bei der Regression.

### 2.2 Zustandsraum-Rating mit Unsicherheit (`kal_`)

**Was:** Je Pferd eine Schätzung der Stärke **und** ihrer Varianz. Die Varianz wächst mit der Zeit ohne Rennen; nach
einem Rennen wird umso stärker korrigiert, je unsicherer das Rating war. Kalman-Filter mit gemeinsamem Effekt je Rennen.

**Haben wir / neu:**

| | RTR (`rtr_arr.py:168`) | `markt_rating` (`power_modell.py:445`) | neu `kal_` |
|---|---|---|---|
| Quelle | Längen, Gewicht | frühere Endquoten | Längen, Gewicht (wahlweise dazu Endquote) |
| Lernrate | fest 0,5 | Mittel mit Halbwertszeit 180 Tage | aus der Unsicherheit beider Seiten |
| Pause | keine Wirkung | altes Gewicht sinkt | Varianz wächst |
| Ausgabe | Punktwert | Punktwert und Gewichtssumme | Mittel, Standardabweichung, letzte Überraschung |

**Beleg:**
- Glickman & Hennessy 2015 [A]: Zustandsraum-Modell für Ranglisten in Rennen mit vielen Teilnehmern, 268
  Abfahrerinnen, 2002–2013; Nicht-Finisher als geteilter letzter Platz.
- Che & Glickman 2023 [V]: Mit den **Messwerten** (Zeit, Punkte) nach passender Transformation meist besser als nur mit
  Rängen; Rangkorrelation im Test Biathlon 0,64 gegen 0,61, Staffel 0,77 gegen 0,75, Wasserspringen 0,64 gegen 0,61.
  Beim Rugby kein Vorteil. Fünf Datensätze, keiner aus dem Pferdesport.
- Ebtekar & Liu 2021 (Elo-MMR) [V]: Rating mit Unsicherheit für viele Teilnehmer; Paar-Trefferquote 78,6 % gegen 78,3 %
  (Codeforces-Verfahren) – also kleine Gewinne.
- Bugislaus et al. 2004 [A], deutsche Vollblüter: Der Abstand zum Sieger ist erblicher als der Rang, also wohl das
  weniger verrauschte Maß: 0,142 gegen 0,101 bei vom Gewicht unabhängig gemachten Merkmalen, 0,124 gegen 0,086 bei
  √Abstand und √Rang mit Gewicht als festem Effekt. Die Wurzel gegen rohe Längen wurde dort nicht verglichen.
- Wunderlich & Memmert 2018 [A]: Im Fußball (rund 15.000 Spiele) schlägt Elo aus Quoten das Elo aus Ergebnissen.
  Deshalb die Erwartung dämpfen: `markt_rating` deckt einen Teil schon ab.
- **Gegenevidenz:** Szczecinski & Tihon 2021 [V]: In verrauschten Sportarten (Eishockey) ist der Vorsprung gegenüber
  einfachem Elo vernachlässigbar, im Fußball klein; Hauptvorteil ist die schnellere Anlaufphase. Das trifft uns bei
  Pferden mit wenigen Läufen – genau dort wäre der Gewinn zu erwarten.

**Berechnung** (Formeln gegen die exakte Posterior gerechnet, Abweichung < 1e-7; in `zusatz_merkmale` einhängen):

```
y_i  = − min(L_i, L_MAX)^0,5 + γ · (kg_i − Ø kg)      # L_i Längen zum Sieger, ausgeritten: L_i = L_MAX
Tag t, je Starter:   P_i = min(P_i + q · (t − t_letzter), P0)
                     ausgeben: kal_mu = m_i,  kal_sd = √P_i                         # vor dem Rennen
je gelaufenem Rennen des Tages, erst nach dem Ausgeben:
    S_i = P_i + R;   c_r = Σ (y_i − m_i)/S_i ÷ Σ 1/S_i                              # gemeinsamer Effekt des Rennens
    K_i = P_i / S_i;  v_i = y_i − m_i − c_r
    m_i += K_i · v_i;  P_i = P_i·(1 − K_i) + K_i² ÷ Σ 1/S_i
    kal_ue_i = v_i / √S_i                                                           # standardisierte Überraschung
neues Pferd: m = Ø m der bisherigen Starter in Rennen gleicher Preisgeld- und Altersklasse,  P = P0
```

Merkmale: `kal_mu`, `kal_sd`, `kal_ue` (letzter Lauf), `kal_ue3` (Ø der letzten drei), `kal_netto` = m − γ · (kg heute
− Ø kg des Feldes); `kal_mu` und `kal_netto` zusätzlich in `RELATIV` und in Vorschlag 1 (`geg_kal_mu_lo`). q, R, P0, γ
und L_MAX durch Ein-Schritt-Vorhersage **nur auf dem Lern-Abschnitt** wählen (R darf von Feldgröße, Distanz und Boden
abhängen). Zweite Ausbaustufe: getrennte Abweichungen für Gras und PSF, wie sie Ingram 2019 [A] im Tennis je Belag
ansetzt; oder die Endquote des Laufs als zweite Messung mit eigenem R.

**Risiken:** Gewicht ist im Handicap Folge der Stärke, nicht Zufall; Bugislaus et al. [A] warnen, dass es als fester
Effekt die Schätzung verzerrt – deshalb γ auch mit 0 testen. Selten verbundene Gruppen (Provinz gegen Paris, Ausland)
haben unsichere Niveaus; `kal_sd` zeigt das nicht vollständig. Nur Rennen mit Einlauf und Längen verwenden.

**Prüfen:** `["kal_"]` gegen das volle Modell v24 (mit `markt_rating`!). Zusätzlich nach `runs` 1–3 / 4–10 / > 10
aufteilen; nützt es nur bei wenigen Läufen, passt das zur Gegenevidenz.

### 2.3 Jockey und Trainer um das Pferd bereinigt (`gem_`)

**Was:** Alle Läufe gemeinsam erklären: Leistung = Pferd + Jockey + Trainer + Rennen, mit Schrumpfung (gekreuzte
Zufallseffekte). Trennbar, weil Pferde den Jockey wechseln und Jockeys viele Pferde reiten.

**Haben wir / neu:** `jockey_score`, `trainer_score` samt Lagen, `chg_jockey_score`, `jockey_pferd_pos_rel`. Der
A/E-Teil des Scores ist um den Markt bereinigt: Ein Spitzenjockey, dessen Können in der Quote steckt, liegt bei 100.
Pos+ und €/Lauf sind gar nicht bereinigt: Wer gute Pferde bekommt, sieht gut aus. `jockey_pferd_pos_rel` vergleicht
nur innerhalb eines Pferdes und hat meist wenige Läufe je Seite (Einschätzung). Neu ist das Können **bei gleichem
Pferd**.

**Beleg:** van Kesteren & Bergkamp 2023 [V]: Rank-Ordered-Logit mit gekreuzten Effekten für Fahrer und Team in der
Formel 1; rund 88 % der Varianz entfallen auf das Auto; Bell et al. 2016 [A] finden ebenfalls das Team wichtiger.
Lindner et al. 2026 [V]: Fahrer-Können stabiler als Team-Stärke – ein Grund, dem Jockey ein längeres Fenster zu geben
als dem Trainer. Oda & Onogi 2023 [A]: In japanischen Rennen ist der Jockey ein wichtiger Effekt im gemischten Modell.
Silverman & Suchard 2013 [A]: bedingtes Logit mit Zufallseffekten auf Hongkong-Rennen. Benter [S] rechnet laut
Suchtreffer den Beitrag früherer Jockeys aus der Form heraus. Eine Aufteilung Pferd/Jockey/Trainer für den Galopp mit
Zahlen habe ich nicht gefunden.

**Berechnung**, einfache Fassung zuerst (braucht Vorschlag 2):

```
u_l = y_l − c_r − kal_mu_l(vor dem Rennen)                # besser oder schlechter als vom Pferd erwartet
monatlich, nur Läufe vor Monatsbeginn, 730 Tage, Gewicht 0,5^(Tage/365):
    min Σ w_l (u_l − J_jockey − T_trainer − Rennmittel)² + λ_J Σ J² + λ_T Σ T²       # scipy.sparse, Ridge
gem_jockey  = J des heutigen Jockeys;     gem_jockey_w = Σ w seiner Ritte
gem_trainer = T des heutigen Trainers
gem_wechsel = J(heute) − J(voriger Jockey)
gem_form    = Ø der letzten 3 von (u_l − J des damaligen Jockeys)      # Form ohne den damaligen Reiter
```

λ_J und λ_T durch Vorhersage des Folgemonats auf dem Lern-Abschnitt. Volle Fassung (Pferd gleichzeitig mitschätzen) nur,
wenn die einfache etwas bringt.

**Risiken:** Jockeys werden nicht zufällig verteilt. Ein Top-Jockey sitzt eher auf einem Pferd, das heute etwas kann,
was das Rating noch nicht weiß; J enthält dann auch „Absicht des Stalls“. Für die Vorhersage ist das nützlich, als
Aussage über das Können falsch. Feste Paare Jockey–Trainer lassen sich nicht trennen; die Schrumpfung teilt auf.

**Prüfen:** `["gem_"]`, zusätzlich mit `ohne=["jockey_score", "trainer_score"]`, ob die bereinigten Werte die alten
ersetzen können.

### 2.4 Zeitverfall der Trainingszeilen

**Was:** Kein neues Merkmal, aber der billigste Test: Rennen von 2023 zählen beim Lernen weniger als die von 2026.

**Haben wir / neu:** Zeitverfall gibt es **innerhalb** der Merkmale (Halbwertszeit 30/90/365), nicht für die Zeilen.
`_lgb_daten` übergibt kein `weight`.

**Beleg:** Ley et al. 2019 [V]: gewichtete Likelihood im Fußball, beste Halbwertszeit in der Premier League 390 Tage
(300–480), bei Nationalteams 3–4 Jahre. Dort geht es um Teamstärken, nicht um stabile Regeln. Cai & Ye 2025 [V]: Bei
zeitlicher Verschiebung hilft vor allem ein kleiner Abstand zwischen Training und Anwendung (tiefe Netze, nicht Bäume).
Einschätzung: Bei uns eher lange Halbwertszeiten (2–4 Jahre), weil Merkmale mit Fenstern anfangs dünner sind.

**Berechnung:** `w = 0,5^((letzter Lerntag − Tag) / HWZ)`, je Rennen gleich, HWZ aus {365, 730, 1460, ohne}, Wahl auf
der Validierung. **Achtung:** Bei eigenen Zielen wirkt `Dataset(weight=…)` nicht (eigener Versuch, LightGBM 4.7.0:
Vorhersagen mit und ohne Gewicht gleich). In `sieg_ziel` und `einlauf_ziel` müssen Gradient und Hesse mit w
multipliziert werden. CatBoost: `Pool(weight=…)`, dort ebenso prüfen, ob das verwendete Ziel es beachtet.

**Risiken:** Weniger wirksame Daten; ein kurzer Verfall erhöht das Rauschen. Beim Schluss-Training auf allen Daten muss
derselbe Verfall ab dem letzten Tag gelten.

**Prüfen:** `pm.vergleich` zwischen Läufen mit gleichem Seed-Satz. Eine HWZ aussuchen, dann einmal testen.

### 2.5 Führungs-Chance und Stil × erwartetes Tempo (`fuehr_`)

**Was:** Aus dem Laufstil aller Starter die Wahrscheinlichkeit schätzen, dass das Pferd führt, und daraus, wie viel
Gedränge vorne zu erwarten ist.

**Haben wir / neu:** `early`, `early_rel`, `pace_front`, `pace_early_mean` (`power_modell.py:1062`), Box × Stil,
`k_vorne_feld`/`k_hinten_tempo` in der Kommentar-Schicht. `pace_front` ist eine Zählung mit fester Schwelle
(`TEMPOMACHER` = 0,20) und übergeht Pferde ohne Tracking stillschweigend. Neu: Wahrscheinlichkeiten statt Schwelle, Box
und Distanzwechsel fließen ein, unbekannte Pferde zählen mit ihrem Durchschnitt, und das Merkmal ist für jedes Pferd
verschieden („einziger Führender“ gegen „einer von vier“).

**Beleg:**
- [R] Führungspferde laufen schlechter als der Markt erwartet (−0,027 ± 0,009 Platzanteil), besonders bei vielen
  Führungspferden; Pferde von hinten gewinnen bei viel Tempo öfter (Logit +0,44 ± 0,22). `MERKMALE.md`, Abschnitt
  Kommentare. Die Schicht als Ganzes half neben dem Markt aber nicht (z ≈ +1).
- Spence et al. 2012 [A]: 44.803 Starter, 3.357 Rennen, sekundengenau; Windschatten hat einen „marked effect“. Laut
  Mitteilung der Royal Society [S] entsprechen drei Viertel des Rennens hinter anderen drei bis vier Plätzen.
- Mercier & Aftalion 2020 [V]: Modell, geeicht an drei Rennen in Chantilly: optimal ist ein schneller Start mit langsam
  nachlassendem Tempo; es gewinnt, wer am Ende am wenigsten langsamer wird. Keine statistische Prüfung.
- Stokes et al. 2024 [V]: Simulation aus NYRA-Tracking mit Windschatten und Laufprofilen. Kein Vergleich der
  Vorhersagegüte gegen ein einfaches Modell gefunden.
- Dass ein allein führendes Pferd öfter gewinnt, fand ich nur in Praktiker-Texten, nicht in geprüften Arbeiten.

**Berechnung:**

```
stil_i = Median early_pct der letzten 5 Läufe; ohne Tracking aus kommentare.py (lage); sonst Mittel der Altersgruppe
Fuehr-Modell (monatlich, nur frühere Rennen): bedingtes Logit „lag am ersten Messpunkt vorne“ auf
    stil, Anteil Läufe mit Führung, Box/Feldgröße, Box × erste Kurve (box_geometrie), Distanz − Ø Distanz, unbekannt 0/1
fuehr_p      = Führungs-Chance des Pferdes
fuehr_druck  = Σ_{j≠i} P(j unter den ersten 20 %)              # erwartete Konkurrenz um die Spitze
fuehr_allein = fuehr_p · exp(−fuehr_druck)
fuehr_tempo  = erwartetes Tempo des Rennens (Regression auf fuehr_druck, Feldgröße, Distanz, Boden; Ziel: pace_ratio)
fuehr_hinten = max(0, stil − 0,5) · fuehr_tempo
```

**Risiken:** Stil heute ist Entscheidung des Jockeys. Messungen gibt es nur auf Bahnen mit Tracking; „fehlt“ darf
nicht zum Ersatzmerkmal für die Klasse der Bahn werden (deshalb `fuehr_` nie leer lassen, sondern Mittelwert plus
Kennzeichen). Kommentare gibt es erst seit Ende August 2026.

**Prüfen:** Erst das Teilmodell für sich: Schlägt `fuehr_p` „der mit dem kleinsten `early` führt“ (Log-Loss)? Wenn
nicht, abbrechen. Dann `["fuehr_"]`. Den Test H4 in `hypothesen_backtest.py` mit `fuehr_druck` statt der Zählung
wiederholen.

### 2.6 Form auf das heutige Alter hochgerechnet (`reif_`)

**Was:** Ein Lauf vom Juni eines Zweijährigen unterschätzt das Pferd im Mai danach, denn junge Pferde werden schneller;
bei alten ist es umgekehrt. Frühere Leistungen erst um die typische Entwicklung verschieben, dann mitteln.

**Haben wir / neu:** `age`, `season_doy`, `feld_aelter`, `formz_trend_*`. Bäume können Alter × Jahreszeit lernen, aber
nur für das heutige Niveau. Sie kennen nicht für jeden früheren Lauf das damalige Alter. Neu sind die altersbereinigte
Form und die Abweichung von der erwarteten Entwicklung.

**Beleg:** Gramm & Marksteiner 2010 [A], 274 männliche Pferde (USA): Höhepunkt mit 4,45 Jahren; von 2 bis 4½ Jahren etwa 10
Längen besser im Sprint und 15 über längere Strecken, in den fünf Jahren danach 6 bis 9,5 Längen schlechter. Takahashi
2015 [A], Japan: Tempo steigt, bis die Pferde in der ersten Jahreshälfte vierjährig sind, danach gleichbleibend. Beide
zeigen: Der große Effekt liegt bei Zwei- und Dreijährigen. McKeough & Glickman 2023 [A] modellieren Karrierekurven im
Rodeln.

**Berechnung:**

```
a = Alter in Jahren + Tag im Jahr / 365                          # Stichtag 1.1., echtes Geburtsdatum liegt nicht vor
g(a | Geschlecht, Distanz ≤/> 1600 m): Σ der mittleren Änderung des ARR zwischen aufeinanderfolgenden Läufen
    desselben Pferdes (höchstens 120 Tage Abstand), je Altersmonat, geglättet; jährlich aus früheren Jahren
reif_arr   = Σ w_j (arr_j + g(a_heute) − g(a_j)) / Σ w_j         # w_j wie formz_arr (Halbwertszeit 90)
reif_extra = formz_trend_arr − erwartete Änderung im selben Zeitraum    # reift schneller oder langsamer als üblich
```

**Risiken:** Auslese: Schwache Pferde hören auf, deshalb nur Änderungen **innerhalb** eines Pferdes verwenden; auch dort
bleibt ein Rest, weil schlechter werdende Pferde nicht wiederkommen. ARR hängt am amtlichen Rating, das mit dem Alter
selbst steigt; sobald `kal_` steht, `g` daraus schätzen. Vorhandene Vorgriffs-Frage aus 2.0 beachten.

**Prüfen:** `["reif_"]`; Auswertung getrennt für 2-/3-jährig und 4+. Hilft es nur bei den Jungen, passt es zur
Literatur.

### 2.7 Voriger Jockey reitet heute einen Gegner (`wahl_`)

**Was:** Wer zuletzt auf X saß und heute im selben Rennen Y reitet, hatte womöglich die Wahl.

**Haben wir / neu:** `stall_erster` (bester Jockey im Stall), `chg_jockey_score`, `jockey_rueckkehr`. Kein Merkmal
vergleicht die Pferde, die ein Jockey aus eigener Erfahrung kennt, innerhalb desselben Rennens.

**Beleg:** Schwach. Ich habe keine Studie gefunden, die prüft, ob ein Jockey das bessere Pferd wählt. Reine Hypothese;
für sie spricht nur, dass die Berechnung billig ist.

**Berechnung** (nur Läufe vor heute, 365 Tage):

```
wahl_verlassen = 1, wenn der Jockey des letzten Laufs heute einen Gegner reitet
wahl_kandidaten = Zahl der heutigen Gegner, die der heutige Jockey schon geritten hat
wahl_gegen     = kal_mu (oder markt_rating) des eigenen Pferdes − Bestes unter diesen Gegnern
                 # < 0: der Jockey sitzt auf dem nach Papierform schwächeren Pferd, das er kennt
```

**Risiken:** Stalljockeys haben keine Wahl; Gewicht (kleinste Gewichte) und Verträge entscheiden mit. Der Fall ist
selten, der Test schwach: erst zählen, wie oft er vorkommt.

**Prüfen:** Zuerst als Hypothese in `hypothesen_backtest.py` (Pos+ minus Erwartung bei `wahl_verlassen` = 1), erst bei
klarem Befund als Gruppe.

### 2.8 Trend von Tempo und Schrittlänge (`trk_trend_`)

**Was:** Wird das Pferd über seine letzten Läufe in den schnellen Abschnitten langsamer oder der Schritt kürzer?

**Haben wir / neu:** `f_stride_rel`, `f_stride_change`, `vmax_*` als Einzel-, Mittel- und Bestwerte. Aus `speedfig.py`
liegen `accel_adj` und `peak_adj` vor, das Power-Modell nutzt nur `fi_adj`. Neu: Steigung je Pferd und die beiden
Kennzahlen.

**Beleg:** Wong et al. 2022/23 [A]: Verletzungsrisiko × 1,18 je 0,1 m/s Tempoverlust und × 1,11 je 10 cm kürzerem
Schritt über die Läufe; der Abfall beginnt etwa sechs Rennen vorher. Das ist Verletzung, nicht Platzierung. Dagegen:
Schrurs et al. 2022 [A]: Schrittlänge sagt den Rennerfolg nicht voraus (421 Pferde, 3.269 Rennen). [R] Das
Tracking-Teilmodell `trk_wert` brachte keinen messbaren Gewinn. Erwartung daher gering.

**Berechnung:** gewichtete Steigung über die letzten 3–6 Läufe mit Tracking von `vmax_rel`, `stride_rel` und
Schrittfrequenz (Tempo ÷ Schrittlänge) je 100 Tage, zu 0 geschrumpft wie mit 2 Läufen: `trk_trend_vmax`,
`trk_trend_schritt`, `trk_trend_frequenz`; dazu `f1_accel` = `accel_adj`, `f1_peak` = `peak_adj`, `f1_gleich` =
Streuung der Abschnitts-Tempi minus Median des Rennens (Gleichmäßigkeit).

**Risiken:** Viele leere Werte; Bahn, Distanz und Boden verändern Schritt und Tempo (nur feldbezogene Werte nutzen).

**Prüfen:** `["trk_trend_", "f1_accel", "f1_peak", "f1_gleich"]`, Auswertung nur auf Rennen mit Tracking-Vorgeschichte
**und** auf allen. Zuletzt testen.

## 3. Geprüft und nicht empfohlen

| Idee | Grund |
|------|-------|
| Verhältnis akute ÷ chronische Belastung (ACWR) | Impellizzeri et al. 2020 [A]: kein Beleg für den Nutzen, Kunsteffekte des Verhältnisses. Trainingsdaten fehlen ohnehin. Höchstens einfache Startzahlen der letzten 30/60 Tage neben `runs365`, `days`. |
| TrueSkill, Glicko, Weng-Lin von der Stange | Rechnen aus Paaren oder Rängen und verschenken die Längen; mit 2.2 abgedeckt. Szczecinski & Tihon [V]: Glicko und TrueSkill sind fast dasselbe wie der vereinfachte Kalman-Filter. Weng & Lin 2011 [A]: gleichwertig zu TrueSkill, nur schneller. |
| TrueSkill Through Time (Glättung) | Nutzt spätere Läufe für frühere Ratings (Dangauthier et al. 2007 [A]; Landfried & Mocskos 2025 [A]). Als Merkmal wäre das ein Blick in die Zukunft, außer man rechnet je Renntag neu. |
| Zuchtwerte (BLUP) für Vater, Muttervater, Mutter | Erblichkeit nur 0,07–0,12 (Sharman & Wilson 2023 [A], 692.534 Läufe) bis etwa 0,16; Vorhersage-Korrelation im Mittel 0,084 (Oda & Onogi 2023 [A]). Dazu haben wir geschrumpfte Linien-Scores, Geschwister-Bilanz und Passung. Allenfalls als besserer Startwert für `kal_mu` bei Debütanten. |
| Myostatin-Genotyp | Zusammenhang mit der besten Distanz belegt (Hill et al. 2010 [A]), aber Gendaten gibt es nicht; `abst_pass_dist` nähert das an. |
| Absolute Schrittlänge | Schrurs et al. 2022 [A]: ohne Vorhersagewert. |
| Rennsimulation mit Windschatten | Stokes et al. [V] brauchen etwa vier Messungen je Sekunde und die seitliche Position; wir haben 200-m-Abschnitte ohne seitliche Position. |
| Set-/Attention-Netze über das Feld | Keine geprüfte Arbeit mit Vorteil gegenüber Bäumen im Galopp gefunden; Datenmenge klein. 2.1 liefert den Kern der Idee billiger. |
| Modellwahl nach Kalibrierung statt Log-Loss | Walsh & Joshi 2024 [V] fanden große Vorteile, das Corrigendum 2025 [S] nennt Programmfehler und deutlich andere Renditen. Log-Loss misst Kalibrierung und Trennschärfe ohnehin zusammen. |
| Dekorrelation vom Markt im Lern-Ziel | Hubáček & Šír [V]: kann den Wettgewinn eines schwächeren Modells heben, bei vollem Kelly ohne Vorteil. Gehört ins Value-Modell, das schon die Abweichung vom Markt lernt. |
| Merkmale streichen, weil sie korrelieren | Bäume leiden daran wenig (Einschätzung); West & Kazakov 2024 [A] behandeln das für lineare Modelle. Weglass-Test je Gruppe (`ohne=`) genügt. |
| Monotone Vorgaben (z. B. mehr `rtr_dz` nie schlechter) | Nur Regularisierung, kein neues Signal; laut LightGBM-Doku [V] schränkt die Methode `basic` zu stark ein. Als kleiner Zusatztest mit `advanced` denkbar, bei wenigen eindeutigen Merkmalen. |
| Regressionsziel √Längen statt Platzanteil | Nicht schlecht, aber später: Bugislaus et al. [A] stützen Längen als Maß; Lessmann et al. 2009 [S] halten hintere Plätze für unzuverlässig, und das `top3`-Ziel fängt das schon auf. Erst nach 2.2, das dieselbe Information als Merkmal bringt. |
| Geschätzte Rang-Gewichte in `einlauf_ziel` | Pearce 2026 [A] behandelt das Benter-Modell mit Dämpfung je Rang. 1 / 0,5 / 0,25 sind gesetzt, nicht geschätzt; möglich, aber kein Merkmal. |
| Geburtsmonat | Früh Geborene verdienen zwei- und dreijährig mehr (Arango-Sabogal et al. 2022 [A]). Das Datum liegt nicht vor; Beschaffung wäre zu klären. |
| Wind, Rail-Position, Nenngelder, Claiming-Preis | In den gelesenen Tabellen nicht vorhanden (`corde` ist nur die Laufrichtung); keine Quelle mit klarem Nutzen gefunden. Zum Klassenabstieg als Signal keine Studie gefunden; `chg_class`, `chg_prize`, `form5_klasse` decken das ab. |

**Offene Frage an den Nutzer – Endquote als Lehrer, nur im Training.** Yang et al. 2022 [V] („Privileged Features
Distillation“): Ein Lehrer-Modell mit Merkmalen, die es nur im Training gibt, erzeugt weiche Ziele; das Schüler-Modell
kommt ohne sie aus. Beste Leistung auf vier Datensätzen; bei Taobao +5,0 % Klicks (Xu et al. 2020 [A]). Auf uns
übertragen: Die Endquote des Trainingsrennens wäre Hilfsziel, die Karte bräuchte keine heutige Quote. Der Wortlaut der
Vorgabe (keine heutige Quote als **Merkmal**) wäre eingehalten, der Sinn womöglich nicht: Das Modell würde lernen, den
Markt nachzuahmen, und könnte **neben** der Endquote an Wert verlieren. Außerdem berichten Yang et al., dass ein sehr
starkes privilegiertes Merkmal den Schüler verschlechtern kann – die Quote ist genau so eines. Ohne Entscheidung des
Nutzers nicht angehen; falls ja, zählt der Exponent neben der Endquote (`markt_test`), nicht der Log-Loss allein.

## 4. Bewusst ausgeschlossen (heutige Marktpreise)

Nicht verfolgt wegen der festen Vorgabe: Morgenquote, PMU-Prognose und heutige Festkurse als Merkmal, Quotenbewegung vor
dem Start (Hanyu et al. [A]: Pferde mit fallender Quote in den letzten fünf Minuten bringen mehr als andere mit gleicher
Endquote – betrifft das Toto-Modell, nicht das Power-Modell), Mischung mit der Marktchance nach Benter im
Hauptmodell. Frühere Quoten bleiben erlaubt und sind in 2.2 als zweite Messung genannt.

## 5. Reihenfolge der Tests

**Zuerst `neuerungen_testen` umstellen.** Der Vergleichslauf „ohne neue Merkmale“ lässt **alle** Gruppen aus
`NEUE_MERKMALE` weg, auch die von Version 24 (`power_modell.py:2733`). Kommen die neuen Gruppen einfach dazu, wird
`kal_` gegen ein Modell ohne `markt_rating` geprüft und sieht zu gut aus. Also die Gruppen der Version 24 fest ins
Modell nehmen (oder die durchgefallenen streichen) und `NEUE_MERKMALE` nur mit den neuen Gruppen füllen.

| Schritt | Test | Warum an dieser Stelle |
|---------|------|------------------------|
| 0 | Vorgriff TR/ARR messen (2.0) | entscheidet, ob der heutige Bezugswert stimmt |
| 1 | `geg_` auf vorhandenen Ratings | Sekunden, kein Neubau |
| 2 | Zeitverfall der Zeilen | kein neues Merkmal; ändert den Bezugspunkt für alle folgenden Tests |
| 3 | `kal_`, danach `geg_` mit `kal_mu` | Grundlage für 4 und 6 |
| 4 | `gem_` | baut auf `kal_` auf |
| 5 | `fuehr_` – erst das Teilmodell für sich | Abbruch möglich, bevor das Hauptmodell läuft |
| 6 | `reif_` | mit `kal_` sauberer |
| 7 | `wahl_`, `trk_trend_` | nur mit klarem Vorbefund |
| 8 | übernommene Gruppen gemeinsam, volles Ensemble mit CatBoost, `markt_test` neben der Endquote | Gruppen können sich gegenseitig ersetzen |

**Mehrfachtests.** Dieselben Testtage wurden schon für die Versionen bis 24 benutzt. Bei 8 Gruppen ohne jede Wirkung
liegt die Chance, dass mindestens eine z ≤ −2 erreicht, bei rund 17 % (bei unabhängigen Tests gerechnet). Mit
Bonferroni entspricht das bisherige Niveau bei 8 Gruppen etwa z ≤ −2,7. Blum & Hardt 2015 [A] zeigen, dass
wiederholtes Prüfen auf demselben Bestand zu Überanpassung führt, und schlagen vor, nur deutliche Verbesserungen zu
melden. Vorschlag:

- Einstellungen (q, R, λ, Halbwertszeit) nur auf Lern- und Validierungs-Abschnitt wählen; je Gruppe **ein** Lauf im
  Test.
- Gruppen, Reihenfolge und Schwelle vorher festlegen: z ≤ −2,7 = übernehmen; −2,7 bis −1,6 = im Vorwärtstest
  mitrechnen; sonst weglassen. Alle Versuche aufschreiben, auch die ohne Erfolg.
- Seeds: 3 reichen zum Sortieren, für die Entscheidung 5 (wie `ENSEMBLE_SEEDS`).
- Was besteht, ab Freigabe auf neuen Renntagen gegen v24 mitlaufen lassen; nur dieser Zeitraum ist unbenutzt.
- Neben dem Log-Loss den Exponenten neben der Endquote ansehen: Ein Merkmal kann die Siegchance verbessern und trotzdem
  nur wiedergeben, was der Markt schon weiß.

## 6. Quellen mit Lesestand

**Grenzen:** Nicht erreichbar waren `pmc.ncbi.nlm.nih.gov` und `glicko.net`; Verlagsseiten, `mdpi.com` und `gwern.net`
(Benter, Bolton & Chapman) habe ich nicht versucht. Abstracts stammen aus OpenAlex, Titel, Autoren und DOI aus
OpenAlex oder Crossref. Eine Freigabe dieser Seiten würde vor allem Spence et al., Gramm & Marksteiner, Benter und Oda
& Onogi heben.

### Volltext geladen, einschlägige Teile gelesen [V]

- Cai, Ye (2025). Understanding the Limits of Deep Tabular Methods with Temporal Shift.
  [arXiv 2502.20260](https://arxiv.org/abs/2502.20260)
- Che, Glickman (2023). Athlete rating in multi-competitor games with scored outcomes via monotone transformations.
  [arXiv 2205.10746](https://arxiv.org/abs/2205.10746)
- Dong, Han, Jiang, Xu (2025). Statistical ranking with dynamic covariates. [arXiv
  2406.16507](https://arxiv.org/abs/2406.16507)
- Ebtekar, Liu (2021). Elo-MMR: A Rating System for Massive Multiplayer Competitions. WWW 2021, 1772–1784.
  [10.1145/3442381.3450091](https://doi.org/10.1145/3442381.3450091), [arXiv
  2101.00400](https://arxiv.org/abs/2101.00400)
- Ley, Van de Wiele, Van Eetvelde (2019). Ranking soccer teams on the basis of their current strength. Statistical
  Modelling 19(1), 55–73. [10.1177/1471082X18817650](https://doi.org/10.1177/1471082X18817650),
  [arXiv 1705.09575](https://arxiv.org/abs/1705.09575)
- LightGBM, Parameters (`monotone_constraints`).
  [Doku](https://github.com/microsoft/LightGBM/blob/master/docs/Parameters.rst)
- Lindner, Almeida, Baştürk, Smeekes (2026). Drivers of Success: A Bayesian State-Space Model to Disentangling Latent
  Driver and Constructor Abilities in Formula One. [arXiv 2608.04629](https://arxiv.org/abs/2608.04629) (Anfang und
  Schluss gelesen)
- Mercier, Aftalion (2020). Optimal speed in Thoroughbred horse racing. PLOS ONE 15(12).
  [10.1371/journal.pone.0235024](https://doi.org/10.1371/journal.pone.0235024), [arXiv
  2006.10530](https://arxiv.org/abs/2006.10530)
- Hubáček, Šír (2020). Beating the market with a bad predictive model. [arXiv
  2010.12508](https://arxiv.org/abs/2010.12508)
- Stokes, Bagga, Kroetch, Kumagai, Welsh (2024). A generative approach to frame-level multi-competitor races. JQAS
  20(4), 365–383. [10.1515/jqas-2023-0091](https://doi.org/10.1515/jqas-2023-0091), [arXiv
  2310.01748](https://arxiv.org/abs/2310.01748)
- Szczecinski, Tihon (2021). Simplified Kalman filter for online rating: one-fits-all approach. [arXiv
  2104.14012](https://arxiv.org/abs/2104.14012)
- van Kesteren, Bergkamp (2023). Bayesian analysis of Formula One race results. JQAS 19(4), 273–293.
  [10.1515/jqas-2022-0021](https://doi.org/10.1515/jqas-2022-0021), [arXiv 2203.08489](https://arxiv.org/abs/2203.08489)
- Walsh, Joshi (2024). Machine learning for sports betting: should model selection be based on accuracy or calibration?
  Machine Learning with Applications 16. [10.1016/j.mlwa.2024.100539](https://doi.org/10.1016/j.mlwa.2024.100539),
  [arXiv 2303.06021](https://arxiv.org/abs/2303.06021)
- Yang, Sanghavi, Rahmanian, Bakus, Vishwanathan (2022). Toward Understanding Privileged Features Distillation in
  Learning-to-Rank. [arXiv 2209.08754](https://arxiv.org/abs/2209.08754)

### Nur Abstract gelesen [A]

- Arango-Sabogal et al. (2022). [10.1002/vro2.43](https://doi.org/10.1002/vro2.43)
- Bell, Smith, Sabel, Jones (2016). Formula for success. JQAS.
  [10.1515/jqas-2015-0050](https://doi.org/10.1515/jqas-2015-0050)
- Benter (1994/2008). Computer Based Horse Race Handicapping and Wagering Systems: A Report, 183–198.
  [10.1142/9789812819192_0019](https://doi.org/10.1142/9789812819192_0019) (Einzelheiten zu den Merkmalen nur [S])
- Blum, Hardt (2015). The Ladder. [arXiv 1502.04585](https://arxiv.org/abs/1502.04585)
- Bolton, Chapman (1986). Searching for Positive Returns at the Track. Management Science 32(8), 1040–1060.
  [10.1287/mnsc.32.8.1040](https://doi.org/10.1287/mnsc.32.8.1040)
- Bugislaus, Roehe, Uphaus, Kalm (2004). Archives Animal Breeding 47(6), 505–516.
  [10.5194/aab-47-505-2004](https://doi.org/10.5194/aab-47-505-2004)
- Dangauthier, Herbrich, Minka, Graepel (2007). TrueSkill Through Time. NIPS 2007 (ohne DOI).
- Glickman, Hennessy (2015). JQAS 11(3), 131–144. [10.1515/jqas-2015-0012](https://doi.org/10.1515/jqas-2015-0012)
- Gramm, Marksteiner (2010). The Effect of Age on Thoroughbred Racing Performance. J. Equine Science 21(4), 73–78.
  [10.1294/jes.21.73](https://doi.org/10.1294/jes.21.73)
- Hanyu, Ishii, Otani, Teramoto (2025). Are Final Market Prices Sufficient for Information Aggregation?
  [arXiv 2509.14645](https://arxiv.org/abs/2509.14645)
- Hill et al. (2010). PLoS ONE. [10.1371/journal.pone.0008645](https://doi.org/10.1371/journal.pone.0008645)
- Impellizzeri et al. (2020). IJSPP. [10.1123/ijspp.2019-0864](https://doi.org/10.1123/ijspp.2019-0864)
- Ingram (2019). A point-based Bayesian hierarchical model to predict the outcome of tennis matches. JQAS.
  [10.1515/jqas-2018-0008](https://doi.org/10.1515/jqas-2018-0008)
- Landfried, Mocskos (2025). TrueSkill Through Time. J. Statistical Software.
  [10.18637/jss.v112.i06](https://doi.org/10.18637/jss.v112.i06)
- McKeough, Glickman (2023). JQAS. [10.1515/jqas-2021-0034](https://doi.org/10.1515/jqas-2021-0034)
- Oda, Onogi (2023). J. Animal Breeding and Genetics 141(1), 24–32.
  [10.1111/jbg.12822](https://doi.org/10.1111/jbg.12822)
- Pearce (2026). Efficient Bayesian Inference for Benter Models on Ranked Data. [arXiv
  2608.23825](https://arxiv.org/abs/2608.23825)
- Schrurs et al. (2022). Animals. [10.3390/ani12233269](https://doi.org/10.3390/ani12233269)
- Sharman, Wilson (2023). Heredity. [10.1038/s41437-023-00623-8](https://doi.org/10.1038/s41437-023-00623-8)
- Silverman, Suchard (2013). J. Prediction Markets 7(1), 43–52.
  [10.5750/jpm.v7i1.595](https://doi.org/10.5750/jpm.v7i1.595)
- Spence, Thurman, Maher, Wilson (2012). Biology Letters 8(4), 678–681.
  [10.1098/rsbl.2011.1120](https://doi.org/10.1098/rsbl.2011.1120)
- Takahashi (2015). J. Equine Science 26. [10.1294/jes.26.43](https://doi.org/10.1294/jes.26.43)
- Weng, Lin (2011). A Bayesian Approximation Method for Online Ranking. JMLR 12.
  [PDF](https://jmlr.org/papers/volume12/weng11a/weng11a.pdf)
- West, Kazakov (2024). J. Prediction Markets (PLS/PCA bei vielen korrelierten Merkmalen; ohne geprüfte DOI).
- Wong et al. (2022/23). Equine Veterinary Journal. [10.1111/evj.13581](https://doi.org/10.1111/evj.13581)
- Wunderlich, Memmert (2018). PLoS ONE 13(6).
  [10.1371/journal.pone.0198668](https://doi.org/10.1371/journal.pone.0198668)
- Xu et al. (2020). Privileged Features Distillation at Taobao Recommendations. [arXiv
  1907.05171](https://arxiv.org/abs/1907.05171)

### Nur Suchtreffer/Snippet gesehen [S]

- Lessmann, Sung, Johnson (2009). Identifying winners of competitive events. EJOR 196(2), 569–577.
  [10.1016/j.ejor.2008.03.018](https://doi.org/10.1016/j.ejor.2008.03.018) (Metadaten geprüft, Aussage nur Snippet)
- Royal Society (2012). [How to predict a winner](https://royalsociety.org/news/2012/how-to-predict-a-winner) (zu
  Spence et al.)
- Walsh, Joshi (2025). Corrigendum. [10.1016/j.mlwa.2025.100627](https://doi.org/10.1016/j.mlwa.2025.100627)
  (Metadaten geprüft, Inhalt nur Snippet)

### Gesucht, nicht gefunden

Varianzaufteilung Pferd/Jockey/Trainer im Galopp; Wirkung der Jockey-Wahl; Klassenabstieg als Signal; Vorteil des allein
Führenden in einer geprüften Arbeit; Nutzen von Set-/Attention-Netzen gegenüber Bäumen im Galopp.

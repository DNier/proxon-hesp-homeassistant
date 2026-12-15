# T300 · Messwerte und Einstellungen im Referenzprofil

Für die T300 mit Software **0038** liest Home Assistant in jedem vollständigen
Zyklus [sieben Blöcke mit 22 Registerwörtern](T300_ESPHOME_REFERENCE.md).
Ab **0.17.2b9** wertet Home Assistant **19 Wörter** als eigene Entitäten aus.
I23, I59 und I60 bleiben als Rohwerte in der Diagnose, weil ihre Bedeutung noch offen ist.
Die Softwareprüfung I81 erfolgt einmal beim Laden des Eintrags und zählt separat.
Die Schreibfreigabe F17 (H39) gehört nicht zu den sieben Blöcken.

**Die Variante „nur lesen“ bleibt schreibgeschützt.** Das optionale
[gemeinsame Bedienprofil](T300.md#gemeinsames-bedienprofil) nutzt dieselben
Leseblöcke. Die Zuordnung eines Messwerts belegt noch keine erfolgreiche
Änderung am Gerät. Ob das Bedienteil auf Eingaben
reagiert, lässt sich an den Modbus-Antworten allein nicht erkennen. Bitte die
[Hinweise zum Bedienausfall](T300.md#zeitweiser-bedienausfall) beachten.

## Die 22 Register

Die Adressen beginnen bei null. **H** steht für Holding-Register (FC03),
**I** für Eingangsregister (FC04). H25 und I25 sind verschiedene Werte.
`w` bezeichnet das Rohwort vor einer Mittelung. Für einen **Schaltwert**
bedeutet 0 »Aus« und 1 »Ein«. Relaiswerte geben die Meldung des Reglers
wieder. Die elektrische Leistungsaufnahme lässt sich daraus allein nicht bestimmen.

| Wort | Anzeige oder Funktion | Auswertung in HA | Beleg und Grenzen |
| --- | --- | --- | --- |
| H0 | Menü B · Warmwasser-Solltemperatur | `w / 10` °C | 480 entspricht 48,0 °C. 50,0 → 50,1 → 50,0 °C über HA und Display bestätigt. Die Fühler I13 und I14 zeigen die gemessenen Temperaturen. |
| H1 | BOOST | Schaltwert | Aus → Ein → Aus am Display bestätigt. Das Heizstabrelais meldet I26. |
| H2 | Betriebsfreigabe | Schaltwert | Ein → Aus → Ein bestätigt. Auch bei »Aus« blieben die sieben Blöcke lesbar. Andere Codes bleiben unverfügbar. |
| H3 | D01 · Heizstab-Solltemperatur | `w / 10` °C | [Quellenformel][D01] bei 430 → 43,0 °C und 440 → 44,0 °C bestätigt. Mit rc1 entsprachen 430 → 431 → 430 am Display und in HA 43,0 → 43,1 → 43,0 °C. Die Einstellgrenzen bleiben vorläufig. |
| H9 | D03 · Display-Standby | `w` min | 10 → 11 → 10 [Minuten][D03m] über HA und Display bestätigt. [steuerlexi][D03s] verwendet Sekunden. |
| H10 | D05 · PV-Vorrang | Schaltwert | [Registerzuordnung][D05] und [Schalter][PV] für Aus → Ein → Aus bestätigt. Die Reaktion auf ein externes PV-Signal ist offen. |
| H25 | D04 · Legionellenfunktion | Schaltwert | [Aus → Ein → Aus am Gerät bestätigt](T300_WRITE_ACCEPTANCE.md). Die Auswahl sagt nichts über Start oder Abschluss eines Heizzyklus aus. |
| I11 | T5 · Vor Verdampfer | `(w - 1000) / 10` °C | Temperatur vor dem Verdampfer. |
| I12 | T6 · Verdampfer | `(w - 1000) / 10` °C | Temperatur am Verdampfer. |
| I13 | T20 · Speicher unten | `(w - 1000) / 10` °C | Messpunkt im unteren Speicherbereich. |
| I14 | T21 · Speicher Mitte | `(w - 1000) / 10` °C | Zweiter Messpunkt. Die beiden Fühler allein bestimmen keine verfügbare Warmwassermenge. |
| I15 | T13 · Kompressor | `(w - 1000) / 10` °C | Temperatur am Kompressor. Das Relais meldet I24. |
| I16 | T11 · Sauggas | `(w - 1000) / 10` °C | Sauggastemperatur. |
| I23 | Ungeklärte Funktion | **Rohwert** | Die [Temperaturangabe][I23] ist unbestätigt. Beim Anlauf wechselte das Wort bereits vor dem Einschalten des Verdichters. Siehe die Beobachtungen unten. |
| I24 | R2 · Kompressor | Schaltwert | Gemeldeter Zustand des Kompressorrelais. |
| I25 | R3 · Hilfspumpe | Schaltwert | Am Display steht »Solarp.«, [steuerlexi][I25] nennt eine Zusatzheizung. Für die tatsächliche Zuordnung fehlt ein eindeutiger Ein-Zustand. |
| I26 | R4 · Heizstab | Schaltwert | Gemeldeter Zustand des Heizstabrelais, getrennt von H1 und H3. |
| I27 | R5 · Lüfter | Schaltwert | Das Lüfterrelais meldet den Schaltzustand. Den Prozentwert liefert I38. |
| I28 | R6 · Abtauung | Schaltwert | Momentaner Relaiszustand. Der Zähler S6 ist ein eigenes Feld. |
| I38 | E14 · Lüfter | `w` % | Die Anzeige bestätigt 30 → 30 %. Die Angabe [U/min][I38] ist damit für dieses Gerät nicht belegt. |
| I59 | Zähleranteil | **Rohwert** | Sekundenschritte bis zum Übertrag auf I60. |
| I60 | Zählerüberträge | **Rohwert** | Jeder beobachtete Übertrag entspricht 7.200 Sekunden. Der Zweck des Zählers ist offen. |

## Anlauf und Lüfternachlauf

Auf einem Gerät mit Software 0038 meldete Home Assistant bei neun auswertbaren
Anläufen zuerst R6 als eingeschaltet. Zu diesem Zeitpunkt lag der untere
Speicherfühler T20 jeweils 5,0 bis 5,2 °C unter dem Warmwasser-Sollwert.
Das ist eine Beobachtung bei 48 und 50 °C Solltemperatur. Eine allgemeine
Schaltschwelle lässt sich daraus noch nicht ableiten.

Bei acht Anläufen meldete HA R2 und R5 gemeinsam als eingeschaltet und R6
als ausgeschaltet. Beim neunten meldete HA bereits R2 als eingeschaltet,
während R6 noch ein, R5 aus und die Lüfteransteuerung bei 0 % war.
Erst rund 31 Sekunden später meldete HA R5 als eingeschaltet, 30 % Ansteuerung
und R6 als ausgeschaltet. Nach dem Abschalten des Verdichters kann der Lüfter
weiterlaufen. Die Karte zeigt die einzelnen Meldungen deshalb unabhängig an.
Die Abstände bezeichnen Aktualisierungen in HA. Der genaue Schaltzeitpunkt am
Gerät und der Zweck der R6-Aktivierung bleiben offen.

In 1.306 vollständigen Stichproben des Referenzprofils war I23 bei aktivem
R2 oder R6 jeweils 4, sonst 2. Dazu gehören acht Antworten mit R6 ein und R2
aus sowie vier mit allein aktivem R5. Für den oben beschriebenen gemeinsamen
Ein-Zustand von R2 und R6 liegt kein gleichzeitiger I23-Rohwert vor.
Die beobachtete Übereinstimmung reicht für eine Zuordnung von I23 noch nicht aus.
Ab **0.17.2b14** erfasst die [Relaisdiagnose](T300.md#esphome-referenzprofil)
auch die erste Abweichung von I23 bei gleicher Relaisstellung. R3 und R4
waren in den bisherigen 1.306 Antworten stets ausgeschaltet.

## Neue Anzeigen in Home Assistant

Vier standardmäßig aktivierte Entitäten verwenden bereits gelesene Wörter.
Sie werden nur im Referenzprofil angelegt und benötigen keine Zusatzabfragen.

- **D01** (`heat_rod_target`) ist ein Diagnosesensor. Die Leseprüfung
  akzeptiert 5 bis 80 °C. Daraus folgt kein zulässiger Stellbereich.
- **D03** (`display_standby`) zeigt die eingestellte Wartezeit bis zum
  Display-Standby. Als Plausibilitätsprüfung dienen die Rohwertgrenzen
  1 bis 300 aus der Referenz. Die tatsächlich einstellbaren Grenzen sind offen.
- **D04** (`legionella_configured`) zeigt als Binärsensor die gespeicherte
  Auswahl an. Im reinen Leseprofil bleibt die Bedienung gesperrt.
- **D05** (`pv_priority_configured`) zeigt die gespeicherte Auswahl.
  Sie sagt nichts über eine angeschlossene PV-Anlage, eine aktuelle
  Überschussanforderung oder den Zustand der Relais aus.

Ein unvollständiger Lesezyklus macht die Werte bis zum nächsten vollständigen
Zyklus unverfügbar. Ein ungültiger Einzelwert betrifft nur den jeweiligen
Kanal. So wird etwa ein unbekannter D04-Code nicht als »Aus« angezeigt.

## Was der Zähler in der Diagnose aussagt

In der heruntergeladenen HA-Diagnose steht unter `read_diagnostics.reference`
der Wert `counter_59_60_seconds`. Er enthält `7200 × I60 + I59` in ganzen
Sekunden. Beide Wörter stammen aus demselben Block des aktuellen Zyklus.
Während einer Abfrage, nach einem Fehler oder Stopp sowie bei ungültigen
Wörtern steht dort `null`. Der letzte vollständige Rohdatensatz bleibt zur
Fehlersuche erhalten.

Ab **0.17.2b13** hält `current_read_gap` den letzten vollständigen
Zählerblock vor einer Serie gezählter Lesefehler, den ersten Fehler und
die Zahl der Fehlzyklen fest. Beim ersten vollständigen Lesezyklus danach
wechselt der Vergleich zu `last_completed_read_gap`. Dort bleibt er bis zur
nächsten abgeschlossenen Lücke oder zum Neuladen des Eintrags erhalten.

- `before` und `after` enthalten die Zyklusnummer, beide Rohwörter und den
  Empfangszeitpunkt des Blocks in HA. Ohne vollständigen Vorwert bleibt
  `before` leer.
- `sample_interval_ns` misst den zeitlichen Abstand der beiden Antworten
  mit der monotonen Uhr des HA-Systems. Der Ausfall kann kürzer gewesen sein.
- `counter_delta_seconds` ist die Differenz der Zählerstände. Sie kann
  negativ sein. Fehlt ein gültiger Stand, bleibt die Differenz leer.
  Ein Rückgang allein beweist weder einen Stromausfall noch einen Neustart.

Sieben historische und zwei weitere Überträge im Referenzprofil stützen
die [Berechnung][Zeit]. Beim Wechsel von I59 = 7199 auf 30 erhöhte sich
I60 um eins. Das ergab 31 Schritte in rund 31,2 Sekunden. Die
[Stundenformel von Olf][OlfZeit] liefert vor der Rundung denselben Wert,
wenn man die Sekunden durch 3600 teilt. Der Zähler lief auch weiter,
als der Regler bei 156 aufeinanderfolgenden Abfragen beide Relais R2 und R4 als ausgeschaltet
meldete. Daher bleibt die Zuordnung zu den Betriebsstunden eines bestimmten
Bauteils offen. Bei einem Vergleich mit der Systeminfo stimmte der berechnete
Stundenwert mit keinem der fünf angezeigten Zähler S2 bis S6 überein.
Aus dem Zähler lässt sich kein Energieverbrauch ableiten.

[Olf][OlfPaare] ordnet im Warmwassermodul das Paar 59/60 der Zeit seit
der letzten Legionellenaufheizung zu. Ein Rücksetzen nach einem abgeschlossenen
Heizzyklus wurde am direkt angeschlossenen Gerät bisher nicht beobachtet.
Das Umschalten von D04 allein belegt keinen solchen Zyklus. Die Paare 47/48
für den Kompressor und 51/52 für den Heizstab stehen ebenfalls in dieser
Quelle. Beide liegen außerhalb der sieben Blöcke. Die Einzelablesung von
I48 genügt zur Zuordnung der Displayzähler S2 und S4 nicht.

## Quellen

Grundlage sind die [ESPHome-Konfiguration von steuerlexi][S] und die
[Registerdefinitionen von zathras777][Z]. Ergänzende Quellen und weitere
Registerkandidaten enthält das [technische Inventar](T300_REGISTER_INVENTORY.md).

[S]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml
[Z]: https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/t300.py
[D01]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L514-L530
[D03s]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L497-L513
[D03m]: https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/t300.py#L135
[D05]: https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/t300.py#L16-L20
[PV]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L445-L453
[I23]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L251-L271
[I25]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L358-L368
[I38]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L272-L286
[Zeit]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L287-L343
[OlfPaare]: https://github.com/Olf1337/ha-proxon-control/blob/85d1f79938577296fefaf5e3ea3bee56561e1b8e/custom_components/proxon_control/registers.py#L221-L227
[OlfZeit]: https://github.com/Olf1337/ha-proxon-control/blob/85d1f79938577296fefaf5e3ea3bee56561e1b8e/custom_components/proxon_control/registers.py#L425-L427

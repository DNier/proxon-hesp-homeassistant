# Diagnose und Aufnahmen

Home Assistant kann den vorhandenen HESP-Empfang für die Fehlersuche und den
Vergleich mit dem Bedienteil (BDE) aufzeichnen. Die laufenden und fertigen
Aufnahmen lassen sich mit der Integration-Diagnose herunterladen.

## Diagnosedaten herunterladen

Unter **Einstellungen → Geräte & Dienste → PROXON HESP** das Menü des
Integrationseintrags öffnen und **Diagnosedaten herunterladen** wählen. Der
Export enthält Verbindungs- und Decoderzähler, Integrationsversion,
Hardwareprofil, letzten gültigen Empfang und vorhandene Mitschnitte.
Konfigurierte Netzwerkadressen und Identifikatoren lässt die Integration aus.
Metadaten, Nutzermarkierungen und Busdaten trotzdem vor dem Teilen prüfen.

`fan_control` zeigt Zu- (`supply`) und Abluft (`extract`) getrennt. Für jede
Richtung enthält der Export den aktuellen `raw_control` ohne Einheit, die vier
frisch empfangenen `configured_stages_percent` und den zugeordneten
`matched_percent`. Fehlende oder veraltete Werte erscheinen als `null`.
`status` erklärt den Vergleich mit `matched_stage`, `no_matching_stage`,
`incomplete_curve`, `control_not_fresh` oder `disconnected`. Der Rohstellwert
steht auch bei unverfügbarem Prozentsensor bereit, solange der Stellwert
frisch empfangen wird. [Lüfterstellwerte](DATA_POINTS.md#fan-control-values-and-update-timing)

`application_bytes_sent` zählt die seit dem Laden der Integration zur
Übertragung übergebenen Bytes. Eine erforderliche Kalenderkorrektur per
Schaltfläche oder Sommer-/Winterzeit-Schalter erhöht den Zähler. Auch die
Lese- und Stellbefehle einer freigegebenen BDE-Aktion zählen dazu. Für die
Bestätigung der Kalenderkorrektur ist `clock_sync_status` maßgeblich. Mögliche
Werte sind `idle`, `waiting`, `confirmed`, `already_current` und
`unconfirmed`. `clock_sync_target` enthält die zuletzt angeforderte lokale
Kalenderzeit. [Gerätezeit abgleichen](CLOCK_SYNC.md)

## Ergebnis einer BDE-Bedienung

Der HESP-Export zeigt unter `bde_controls` die erteilten Freigaben
(`enabled`) und die zuletzt gestartete [P2-Bedienung](GETTING_STARTED.md#bedienteil-der-p2)
(`last_setting`). Die Schlüssel heißen `mode` (Betriebsart), `eco_level`
(Eco-Feststufe), `target` (zentraler Sollwert) und `boost` (Intensivlüftung).
Der Export selbst sendet keine Abfragen.

| `status` | Bedeutung |
| --- | --- |
| `idle` | Seit dem Laden wurde keine Aktion gestartet. |
| `pending` | Die Aktion läuft. |
| `aborted` | Abbruch vor dem Stellversuch. Gezielte Leseanfragen können bereits erfolgt sein. |
| `unconfirmed` | Der Stellversuch blieb ohne vollständige Bestätigung. Die Änderung kann wirksam sein. Vor einer weiteren Bedienung am BDE prüfen. |
| `confirmed` | Quittung, direkte Rücklesung und regelmäßige Meldungen passen zusammen. |

`settings_attempted` zählt Stellversuche, `settings_confirmed` die vollständig
bestätigten Änderungen. `bytes_sent` enthält auch die gezielten Leseanfragen
einer Bedienung. Die Zähler gelten für die laufende Instanz. Ein bereits
passender Wert startet keine neue Aktion und lässt den bisherigen Status
stehen. Bei einem Abbruch gibt es keine automatische Wiederholung.

## Intensivlüftung am Bedienteil

Bei aktivierter Option **BDE-Anzeige für P2-Referenzgerät** zeigt der
Diagnoseexport unter `bde_boost_readback` die zuletzt empfangene direkte
Antwort des Bedienteils. `active` steht für Ein oder Aus zum Zeitpunkt der
Antwort. `age_seconds` gibt das Alter in ganzen Sekunden an. Der Nachweis
gilt für die [P2 im Komfortbetrieb](BDE_READBACKS.md#p2-intensive-ventilation-readback).

Die Diagnose fragt diesen Wert nicht ab. Die gesondert freigegebene
Bedienung der Intensivlüftung kann direkte Antworten auf `019A` auslösen.
Ohne solche Antworten ist `null` zu erwarten. Auch nach 30 Sekunden, bei
einem unbekannten Antwortwert, nach einem Verbindungsabbruch oder beim
Wechsel der Geräteauswahl entfällt die Beobachtung. `null` bedeutet, dass keine aktuelle Antwort vorliegt.
Die Entität **Intensivlüftung aktiv** folgt weiter dem regelmäßig gemeldeten
Bit 6 von `01F8`.

`statistics.bde_boost_replies` zählt gültige Antworten mit der Kennung
`124000`, Datenpunkt `019A` und genau einem Byte `00` oder `01`. Der Zähler
läuft unabhängig von der Geräteauswahl. Diese Antworten zählen separat
von `accepted` und verlängern die Empfangsfrist der übrigen Daten nicht.

## Luftstufen am Bedienteil

Bei aktivierter Option **BDE-Anzeige für P2-Referenzgerät** enthält der
Diagnoseexport drei getrennte Momentaufnahmen. `level` ist die Stufe zum
Zeitpunkt der Antwort, `age_seconds` ihr Alter in ganzen Sekunden.

| Feld | Bedeutung auf der geprüften P2 | Belegte Stufen |
|---|---|---|
| `bde_controller_fan_level_readback` (`0192`) | Zuletzt vom Regler gemeldete Stufe | 2, 3, 4 |
| `bde_requested_fan_level_readback` (`019D`) | Angeforderte Stufe einschließlich Intensivlüftung | 2, 3, 4 |
| `bde_eco_fan_level_readback` (`0196`) | Gespeicherte Feststufe für Eco Winter | 2, 3 |

Beim Einschalten der Intensivlüftung kann `019D` bereits 4 zeigen, während
`0192` noch 3 meldet. Bei stabiler Intensivlüftung zeigten beide 4 und die
gespeicherte Eco-Stufe blieb 3. Die drei Antworten können aus verschiedenen
Zeitpunkten stammen. [Messungen und Grenzen](BDE_READBACKS.md#p2-fan-level-readbacks)

Die Diagnose fragt das Bedienteil nicht ab. Die gesondert freigegebene
Bedienung von Betriebsart oder Eco-Stufe kann Antworten auf `0196` auslösen.
`0192` und `019D` bleiben ausschließlich Empfangswerte. Ohne passende Antwort
steht im jeweiligen Feld `null`. Dasselbe gilt ab 30 Sekunden, nach einem
Verbindungsabbruch und bei einem Wechsel der Geräteauswahl. Ein unbekannter
Stufenwert in einer gültigen Antwort verwirft nur die betroffene Beobachtung.
`statistics.bde_fan_replies` zählt die gültigen Stufenantworten unabhängig
von der Geräteauswahl und getrennt von `accepted`.

Die laufenden Luftstufen in Home Assistant nutzen weiter die regelmäßigen
Meldungen `00E1` und `0208` sowie die bisherigen Prüfungen. Die Momentaufnahmen
ersetzen keine fehlenden Werte und verlängern keine Empfangsfrist.

## Manuelle Aufnahme

1. Auf der Geräteseite **Aufnahme starten** wählen.
2. Bei einer gezielten Untersuchung Uhrzeit und zugehörige BDE-Anzeige notieren.
3. **Mitschnitt stoppen** wählen und anschließend Diagnosedaten herunterladen.

Die Aufnahme nutzt die vorhandene Verbindung und sendet keine Abfragen.
Unter **Einstellungen → Geräte & Dienste → PROXON HESP → Konfigurieren** am
Integrationseintrag lässt sich die Dauer auf **30 bis 600 Sekunden** einstellen
(Standard **120 Sekunden**). Gemeint ist nicht der Dialog **Systemoptionen**.

Eine Änderung gilt für die nächste manuelle Aufnahme. Sie verbindet das Gateway
nicht neu und löscht keinen Mitschnitt. Laufende Aufnahmen behalten ihr ursprüngliches
Limit. Die Aufnahme stoppt bei Zeitlimit, **1 MiB**, **16.384 Empfangsblöcken**,
manuellem Stopp oder Verbindungsabbruch. Mehr eingestellte Zeit garantiert daher
keine längere Aufnahme.

Erneutes Starten ersetzt die vorherige Aufnahme. **Mitschnitt löschen**, Neuladen
und HA-Neustart entfernen sie. Ein gestoppter Mitschnitt bleibt ansonsten im
Arbeitsspeicher und in späteren Diagnoseexporten enthalten. Vor einem Update
oder Neustart benötigte Aufnahmen herunterladen.

## Beobachtungen während einer Aufnahme markieren

Die Aktion **PROXON HESP: Diagnosebeobachtung markieren**
(`proxon_hesp.mark_observation`) eine abgelesene BDE-Anzeige in der **laufenden
manuellen Aufnahme**. Aufrufen unter **Entwicklerwerkzeuge → Aktionen**:

1. Den PROXON-Integrationseintrag auswählen.
2. **Beobachtete Anzeige** eingeben, z. B. `BDE PTC-Wohnen`.
3. **Beobachteter Zustand** eingeben, z. B. `ein` oder `aus`.
4. Die Anzeige jetzt ablesen und die Aktion ausführen.

Für dieselbe Anzeige und denselben Zustand immer die gleichen Texte verwenden.
Die Markierung verwendet die monotone Aufnahmeuhr, genau wie die Empfangsblöcke.
Sie ist der Zeitpunkt der Meldung in HA, nicht der exakte Bedien- oder elektrische
Schaltzeitpunkt. Beobachtungen werden als Angaben des Nutzers gespeichert und
nicht vom Decoder bestätigt. Ein paralleles Video der entscheidenden Anzeige
hilft, Bedienverzögerung und Referenzfehler zu erkennen.

Die Aktion sendet keine Anlagenbefehle und startet keine Aufnahme. Ohne laufende
manuelle Aufnahme oder nach dem Zeit-/Speicherlimit meldet sie einen Fehler.
Abgeschlossene Aufnahmen können nicht nachträglich markiert werden. Automatische
Ereignisaufnahmen bleiben unabhängig. Die bestehenden Start-/Stopp-Schaltflächen
werden weiterhin verwendet.

Pro Aufnahme sind höchstens 128 Markierungen erlaubt; die Bezeichnung ist auf
64, der Zustand auf 160 Zeichen begrenzt. Leertexte, Steuerzeichen und
Zeilenumbrüche werden zurückgewiesen. Keine persönlichen Daten eingeben:
Bezeichnungen und Zustände stehen im heruntergeladenen Diagnoseexport. In
Entitätsattributen stehen nur Anzahl und Grenze. Starten, Löschen, Neuladen und
Neustart verwerfen die bisherigen Markierungen zusammen mit der Aufnahme.

Bei Abfrage einer Aktionsantwort liefert die Aktion die gespeicherte Markierung
mit `elapsed_ms`, `label` und `observation`. Im Export stehen dieselben Felder
unter `capture.observations`; ohne Markierungen ist die Liste leer. Die Aktion
bleibt auch bei einem entladenen Eintrag registriert und zeigt dann einen
verständlichen Fehler. Sie erfordert immer einen expliziten Integrationseintrag.

Die [gezielten BDE-Vergleiche](REFERENCE_TESTS.md) beschreiben geeignete
Anzeige- und Zeitplanvergleiche. Die [Offline-Auswertung (Englisch)](OFFLINE_ANALYSIS.md)
verarbeitet diese Angaben aus den gespeicherten Aufnahmen.

## Automatische Ereignisaufnahmen

Am Integrationseintrag unter **Konfigurieren** die automatische Ereignisaufnahme
aktivieren. Sie ist standardmäßig aus. Ist sie eingeschaltet, zeichnet sie
passiv bei Verdichterstart und -stopp, bei beiden Wechseln des experimentellen
Bits 28 aus `0x0208` sowie bei den unten beschriebenen
[Rohbitwechseln](#rohbitwechsel-mit-längerem-fotofenster-ab-0154) auf.
Die Diagnose arbeitet unabhängig von der Aktivierung der experimentellen
Bit-Entität. Die Bedeutung von Bit 28 bleibt offen. Der Export nennt die
Änderung `status_0208_bit_28_changed`. `active` enthält den neuen Bitzustand
und `raw` die vier Statusbytes in Telegrammreihenfolge.

- Ein fortlaufender Puffer hält bis zu **180 Sekunden Vorgeschichte**, begrenzt
  auf 512 KiB und 8.192 Empfangsblöcke.
- Eine frische, gültige Verdichterdrehzahl von null auf positiv oder umgekehrt
  startet eine Aufnahme mit Vorgeschichte und **180 Sekunden Nachlauf**.
  Erste Messwerte, mindestens 30 Sekunden alte Daten und Wiederverbindungen
  bilden nur eine neue Ausgangsbasis. Ungültige Telegramme lösen nichts aus.
- **Ereignisaufnahme** zeigt den Zustand deaktiviert, wartend, aufzeichnend oder
  bereit sinngemäß in der HA-Oberflächensprache. Sobald eine Aufnahme bereit ist,
  die gewöhnlichen Diagnosedaten herunterladen. Während der Aufnahme ist der
  Export nur ein Zwischenstand.
- Alle Auslöser teilen sich **vier Speicherplätze einschließlich einer
  laufenden Aufnahme**. Eine fünfte Aufnahme ersetzt die älteste.
  `overwritten_captures` zählt Ersetzungen. Verdichter- und Bit-28-Wechsel
  innerhalb des laufenden Fensters werden vermerkt. Die dokumentierten
  Rohbitwechsel können den Nachlauf verlängern. Weitere Auslöser können ein
  neues Fenster mit überlappender Vorgeschichte starten. Pro Fenster werden bis
  zu 32 Ereignisse einzeln gespeichert. Weitere Ereignisse werden gezählt.
- **Ereignisaufnahmen löschen** entfernt alle gespeicherten Ereignisaufnahmen.
  Die nächste gültige Zustandsänderung kann erneut eine Aufnahme auslösen.
- Die jüngste Aufnahme steht in `event_capture.chunks` und `events`.
  Frühere liegen in `event_capture.previous_captures`, älteste zuerst, jeweils
  mit eigenen Zeitstempeln und Abschlussgründen. `capture_count` zählt auch
  eine laufende Aufnahme.
- Manuelle Aufnahmen sind unabhängig. Ihre Dauer verändert nicht die automatischen
  Aufnahmefenster. Deaktivieren der Automatik verwirft den Vorlaufpuffer
  und beendet eine laufende Ereignisaufnahme mit `disabled`; das Teilergebnis
  bleibt herunterladbar. Erneutes Aktivieren erhält gespeicherte Aufnahmen und
  beginnt mit einer neuen Ausgangsbasis.
- Verbindungsabbruch beendet eine Aufnahme mit `disconnected` und verwirft
  Ausgangsbasis und Vorlaufpuffer. Neuladen oder Neustart verwirft alle Aufnahmen
  und Timer. Die Aktivierungseinstellung bleibt erhalten.

Jede Aufnahme einschließlich Vorgeschichte ist auf 1 MiB und 16.384 Blöcke
begrenzt. Tatsächlicher Vorlauf, Dauer, Zähler und Abschlussgrund sind sichtbar;
Speicherlimits können beide Zeitfenster verkürzen. Insgesamt sind höchstens
5,5 MiB Rohdaten vorgesehen: eine manuelle, vier automatische Aufnahmen und der
Vorlaufpuffer. Python-Objekte und Hex-Exporte benötigen zusätzlichen Speicher.

Ein Verdichterereignis belegt Rotation, nicht Heizen, Kühlen, Abtauen oder PTC-
Leistung. Der Zeitpunkt entspricht dem vollständig dekodierten TCP-Messwert,
nicht einem genauen elektrischen Schaltzeitpunkt. Pufferränder können Telegramme
teilen; der vorhandene Parser synchronisiert sich erneut. Für unbekannte Bits
kann weiterhin eine unabhängige Displaybeobachtung erforderlich sein.

## Passiven Empfangspuffer herunterladen ab 0.16.6

Bei aktivierter automatischer Ereignisaufnahme enthält die Diagnose zusätzlich
`event_capture.passive_capture`: einen rein lesenden Zwischenstand des bereits
vorhandenen Empfangspuffers. Er startet oder verlängert keine Aufnahme, löst
kein Ereignis aus und sendet keine Daten an die Anlage. Die bisherigen
Aufnahmefelder, Formate und gespeicherten Ereignisfenster bleiben unverändert.

Der Auszug umfasst höchstens **180 Sekunden, 512 KiB und 8.192 TCP-Blöcke**.
Speichergrenzen, ein gerade erfolgter Verbindungsaufbau oder weniger empfangene
Daten können den enthaltenen Zeitraum verkürzen. Er ist ausdrücklich eine
**Teilaufnahme**, kein vollständiges Ereignisfenster. Pufferränder können ein
Telegramm teilen. `prefix_bytes_omitted` zählt innerhalb der enthaltenen Blöcke
abgeschnittene Anfangsbytes eines übergroßen Empfangsblocks; es ist kein Zähler
aller zuvor aus dem Puffer entfernten Daten.

Jeder Block enthält neben `hex` und monotonem `elapsed_ms` seine beim Empfang
gespeicherte Originalzeit `received_utc`. `started_utc` und
`received_until_utc` sind die Originalzeiten des ersten und letzten enthaltenen
Blocks; `exported_at_utc` bezeichnet nur die spätere Exportzeit. Die Originalzeiten
werden nicht aus der Exportzeit zurückgerechnet. Sie stammen von der HA-Uhr
und bestätigen keine Synchronisierung mit der sichtbaren BDE-Uhr. Der Auszug
ist als `source_kind=passive_received_snapshot`, `status=partial` und
`completion_reason=passive_snapshot` gekennzeichnet; seine eigene
`format_version=1` ändert kein bestehendes Aufnahmeformat.

Ohne eingeschaltete Ereignisaufnahme, passende gepufferte Daten oder gültige
Originalzeiten ist das Feld `null`. Auch rückwärts laufende Empfangszeiten oder
eine Abweichung zwischen UTC und monotoner Zeit von mehr als einer Sekunde
verhindern den zeitlich zugeordneten Export. In älteren Integrationsversionen
fehlt das optionale Feld. Beides bedeutet fehlenden Auszug, keine bestätigte
Abwesenheit von Busverkehr oder Anlagenaktivität.

Benötigte Daten herunterladen, solange sie noch gepuffert sind. Ob ein Foto
zum Export passt, hängt vom tatsächlich enthaltenen Empfangszeitraum ab.
Löschen, Deaktivieren, Verbindungsabbruch und Neustart verwerfen den
Vorlaufpuffer. Die dauerhafte Aufbewahrung erfolgt außerhalb dieser Integration.

## Ereignisaufnahme gezielt auslösen

Mit **PROXON HESP: Diagnose-Ereignisaufnahme auslösen**
(`proxon_hesp.start_event_capture`) lässt sich ein Aufnahmefenster gezielt starten.
Die Aktion sichert den vorhandenen Puffer und startet bis zu **180 Sekunden
Nachlauf**. So kann auch eine eigene Automation eine Aufnahme auslösen, wenn
ein interessanter Rohwert wechselt, ohne zuerst auf einen Verdichterwechsel
zu warten.

Zuerst unter **Konfigurieren** die Ereignisaufnahme aktivieren. Dann unter
**Entwicklerwerkzeuge → Aktionen** den PROXON-Integrationseintrag auswählen,
eine kurze **Auslöserbezeichnung** eingeben und die Aktion ausführen. Beispiel
für den Aktionsschritt einer Automation:

```yaml
action: proxon_hesp.start_event_capture
data:
  config_entry_id: "ID_DES_PROXON_INTEGRATIONSEINTRAGS"
  label: "Kandidatenwert gewechselt"
```

Die Bezeichnung beschreibt den lokalen Auslöser; sie bestätigt weder eine
BDE-Anzeige noch die Bedeutung eines Bits. Eine unabhängig abgelesene Anzeige
weiterhin mit [Diagnosebeobachtung markieren](#beobachtungen-während-einer-aufnahme-markieren)
in einer laufenden **manuellen** Aufnahme speichern oder als kurze externe
Referenz festhalten. Die neue Aktion startet oder verändert keine manuelle
Aufnahme und sendet keine Telegramme an die Anlage.

Voraussetzung sind eine aktive Verbindung, mindestens ein frischer gültiger
Decoderwert und Empfang im Vorlaufpuffer innerhalb der letzten 30 Sekunden.
Das bestätigt nicht die Aktualität oder Bedeutung des gewählten Kandidaten.
Nach einem Neustart kann die Vorgeschichte kürzer als 180 Sekunden sein.
Weitere Auslöser innerhalb eines laufenden Fensters werden markiert, ohne den
festen Nachlauf zu verlängern. Die vorhandenen vier Speicherplätze und
Rohdatenlimits gelten unverändert.

Die gesamte Eingabe darf höchstens 64 Zeichen enthalten, keine Steuerzeichen
oder Zeilenumbrüche. Äußere Leerzeichen werden vor dem Speichern entfernt;
die Bezeichnung muss danach noch Text enthalten. Keine persönlichen Daten
eingeben: Im Export steht sie als `label` eines Ereignisses vom Typ
`diagnostic_trigger`. Bei ausgeschalteter Ereignisaufnahme, fehlenden frischen
Daten oder bereits 32 Ereignissen im laufenden Fenster wird der Aufruf mit
einer verständlichen Fehlermeldung zurückgewiesen.

Eine angeforderte Aktionsantwort enthält `started_utc`, `elapsed_ms`, `label`
und `joined_existing_capture`. Letzteres ist wahr, wenn nur ein Ereignis zu
einem laufenden Fenster hinzugefügt wurde. Anschließend den gewöhnlichen
Diagnoseexport herunterladen; die vorhandenen Offline-Werkzeuge lesen die
Aufnahme mit `--event`, auch aus den früheren gespeicherten Fenstern.

### Rohbitwechsel mit längerem Fotofenster ab 0.15.4

Ab **0.15.4** lösen bei aktivierter Ereignisaufnahme auch frische Wechsel
dieser drei bislang ungeklärten Bits eine Aufnahme aus:

| Telegrammkennung | Datenpunkt | Nutzdatenlänge | Bit (nullbasiert, Little Endian) |
| --- | --- | --- | --- |
| `118000` | `0x01F8` | 4 Bytes | 11 |
| `118000` | `0x03B6` | 4 Bytes | 1 |
| `118007` | `0x0191` | 2 Bytes | 1 |

Das Ereignis `raw_bit_changed` speichert Schlüssel, Bitnummer, Rohwert und
Bitstatus. Daraus entstehen keine PTC-Sensoren; das Ereignis bestätigt weder
PTC-Wohnen noch eine Heizfreigabe. Erstwerte, unveränderte Bits, ungültige
Telegramme, Wiederverbindungen und Datenlücken
von mindestens 30 Sekunden lösen keine Aufnahme aus. Andere Bits desselben
Worts lösen ebenfalls nichts aus. Zusätzliche Rohsensoren müssen dafür nicht
aktiviert werden; die Aufnahme verwendet den vorhandenen Decoder und dieselbe
empfangende Verbindung.

Nach einem solchen Wechsel werden bis zu **600 Sekunden Nachlauf** angefordert,
auch wenn bereits ein Verdichter- oder Diagnosefenster läuft. Weitere relevante
Rohbitwechsel verlängern diesen Nachlauf, höchstens jedoch bis **900 Sekunden
nach dem ersten Ereignis** des Fensters. Würde ein neuer Wechsel diese Grenze
überschreiten, bleibt das bisherige Fenster als Teilaufnahme mit Abschlussgrund
`candidate_retriggered` erhalten und ein neues beginnt mit dem vorhandenen
Vorlauf. Beide Fenster können sich überlappen und zählen nicht als unabhängige
Belege. Verdichter-, Bit-28- und manuelle Diagnoseauslöser verlängern ein
laufendes Fenster weiterhin nicht.

Die bisherigen Grenzen von vier Fenstern, 1 MiB und 16.384 Empfangsblöcken pro
Fenster sowie 32 einzeln gespeicherten Ereignissen gelten weiter. Der Export
nennt den angeforderten Nachlauf und die tatsächliche Dauer; Speichergrenzen
oder Verbindungsabbrüche können früher beenden. Einschließlich Vorlauf kann
ein Fenster höchstens 1.080 Sekunden dauern. Gespeicherte Aufnahmen werden
weiterhin nur durch die bestehende Vier-Fenster-Rotation ersetzt.

Die zehn Minuten schaffen Zeit für eine spätere BDE-Fotoreferenz, garantieren
aber keine vollständigen Rohdaten zu jedem Foto. Besonders verspätete
Benachrichtigungen, späte Fotos und vorzeitig beendete Aufnahmen müssen in der
Auswertung ausdrücklich ohne passenden Rohkontext bleiben. Die Fotozeit ist
die ungefähre Ablesezeit und kein Beleg für den ursprünglichen Umschaltzeitpunkt.

## Status und Exportfelder

**Aufnahmestatus** ist standardmäßig aktiv. Attribute enthalten Start/Stopp,
tatsächliche Dauer, Größe, Anzahl der Blöcke und Grenzen, niemals rohe Nutzdaten.
Fortschritt wird ungefähr alle fünf Sekunden aktualisiert. Start, Stopp, Löschen,
Grenzen und Verbindungsabbruch werden unmittelbar gemeldet, auch wenn nach
Ablauf des Timers kein weiteres Telegramm eintrifft.

| Feld | Bedeutung |
|---|---|
| `started_utc` | Startzeit |
| `stopped_utc` | Stoppzeit; während Aufnahme oder im Leerlauf `null` |
| `status` | `idle`, `recording`, `manual`, `duration_limit`, `byte_limit`, `chunk_limit` oder `disconnected` |
| `actual_duration_seconds` | Tatsächliche Dauer einschließlich Zeiten ohne Empfang; nach Stopp eingefroren |
| `bytes`, `chunk_count` | Rohdatenmenge und Anzahl der Empfangsblöcke |
| `duration_seconds` | Für diese Aufnahme festgelegtes Zeitlimit |
| `configured_duration_seconds` | Aktuell eingestelltes Limit für die nächste Aufnahme |
| `integration_version`, `profile` | Kontext für die Interpretation |
| `max_bytes`, `max_chunks` | Speichergrenzen |
| `chunks` | Hexadezimale TCP-Blöcke mit relativem `elapsed_ms` |

Empfangsblöcke sind keine Telegrammgrenzen. Der letzte Blockzeitpunkt ist nicht
die genaue Stoppzeit. Die tatsächliche Dauer verwendet eine monotone Uhr und
ist unabhängig von Empfang und Systemzeitkorrekturen. Ein Export mit `recording`
ist ein Zwischenstand.

Ab 0.13.0 nutzen Exporte **Formatversion 3** mit unverändertem `chunks`-Format
und der zusätzlichen Liste `observations`. Formatversion 2 enthält keine
Nutzermarkierungen; vorhandene Auswertungswerkzeuge lesen weiterhin beide.
Ältere Exporte nutzen `size_limit` für beide Speichergrenzen und enthalten keine
genaue Stoppzeit oder tatsächliche Dauer. Werkzeuge erfinden diese fehlenden Werte nicht.
Auch unbekannte und verworfene Bytes werden aufgezeichnet. Rohdaten liegen nur
im Arbeitsspeicher, nicht in Entitätsattributen, Recorder oder Protokolldateien.

## Weitere Diagnoseentitäten

Zwei optionale Entitäten sind zunächst deaktiviert:

- **Gateway-Verbindung** beschreibt ausschließlich die TCP-Verbindung.
- **Letzter gültiger Datenempfang** zeigt den Zeitpunkt des jüngsten unterstützten,
  gültigen Decoderwerts. Unbekannte oder ungültige Daten aktualisieren ihn nicht.
  Er belegt nicht die Aktualität aller Kanäle. Bei Verbindungsabbruch bleibt der
  Zeitpunkt erhalten; nach Neuladen ist er bis zum ersten gültigen Wert unbekannt.
  Während des Empfangs erfolgt die HA-Aktualisierung ungefähr alle fünf Sekunden.

Status- und Verbindungsdiagnosen bleiben bei Verbindungsabbruch lesbar.
Messwerte werden nach ihren eigenen Aktualitätsregeln nicht verfügbar.
Neuladen/Entladen beendet Timer und entfernt Listener. Löschen setzt den
manuellen Aufnahmestatus auf Leerlauf zurück.

## Hinweise zum Update

Lade benötigte Rohaufnahmen vor einem Update oder Neustart herunter. Die
[Upgradehinweise](GETTING_STARTED.md#updates-und-bestehende-installationen)
beschreiben Änderungen an Entitäts-IDs und Konfigurationen.

## Auswertung und Fehlermeldungen

Für die technische Analyse gibt es [Offline-Werkzeuge (Englisch)](OFFLINE_ANALYSIS.md).
Sie arbeiten ohne Geräteverbindung und unterstützen alte sowie neue Exportformate.
Die Inventarisierung erfasst auch unbekannte Telegrammkennungen; die Wiedergabe
zeigt nur vom Produktionsdecoder verstandene Werte.

Bei einer Fehlermeldung Integrations- und HA-Version, Hardwareprofil, betroffene
Entität sowie erwartetes und beobachtetes Verhalten nennen. Ein geprüftes minimales
Telegramm mit erwarteter Interpretation ist hilfreicher als ein ungefilterter Dump.
Adressen, Kennungen, Seriennummern, private Pfade und nicht benötigte Messwerte
entfernen. Keine Anlagenstörung absichtlich auslösen. Vollständige Aufnahmen,
Displayfotos und persönliche Notizen außerhalb des öffentlichen Repositorys aufbewahren.

# PROXON HESP für Home Assistant

[English overview](../README.en.md) · [Installation](#installation-mit-marketplace) · [Fehlerhilfe](#fehlerhilfe)

PROXON HESP liest Betriebsdaten einer PROXON-Anlage über den vorhandenen HESP-Bus
und ein transparentes RS485-zu-TCP-Gateway. Die Integration nutzt eine bestehende
Verbindung für Messwerte und Aufnahmen. Die Anlagensteuerung und vorhandene
Thermostate bleiben für den Betrieb zuständig.

Das HESP-Profil empfängt standardmäßig passiv. Die experimentelle
[BDE-Bedienung](#bedienteil-der-p2) erfordert separate Freigaben.
Für die optionale Korrektur der Gerätezeit gibt es
die Schaltfläche **Gerätezeit abgleichen** und den standardmäßig ausgeschalteten
Schalter **Sommer-/Winterzeit automatisch abgleichen**. Beim Einschalten kann
der Schalter die frisch empfangene Gerätezeit sofort korrigieren. Einrichtung,
Wiederverbindung und Diagnoseaufnahmen warten auf vorhandene HESP-Telegramme.

Eine separat angeschlossene **T300 mit Softwarekennung `0038`** kann als
weiterer Integrationseintrag mit eigenem Gerät hinzukommen. Das ausdrücklich
gewählte T300-Profil liest Modbus-Register im 30-Sekunden-Intervall.
An einer Referenzanlage war die T300 während des Abfragebetriebs mehrfach
vorübergehend auch am Gerät nicht bedienbar. Vor der Einrichtung die
[Hinweise zum Bedienausfall](T300.md#zeitweiser-bedienausfall) lesen.

## Versionsstand

Für den normalen Betrieb empfehlen wir die
[aktuelle stabile Version](https://github.com/DNier/proxon-hesp-homeassistant/releases/latest).
Wer die experimentelle [P2-Bedienung](#bedienteil-der-p2) testen möchte,
wählt in HACS ausdrücklich die in den
[GitHub-Releases](https://github.com/DNier/proxon-hesp-homeassistant/releases)
als **Pre-release** gekennzeichnete Vorabversion von 0.18.1.
Vor dem Versionswechsel [Mitschnitte sichern](#updates-und-bestehende-installationen)
und die passenden [Versionshinweise](../RELEASE_NOTES.md) lesen.

## Voraussetzungen und Kompatibilität

**Home Assistant ab 2026.12.0** für 0.17.x und die Vorabversion von 0.18.1.

Für das HESP-Profil:

- **PROXON P2** mit LT-ZIM V1.6, PTC 4× V1.2 und BDE Comfort als bestätigte
  Referenz. Für die **FWT 2-L** mit LT-ZIM V1.3 und BDE Comfort V03.7.9B00
  ist ein lesender Teilumfang geprüft. Angaben zu bestätigten Funktionen und
  Busabschnitten stehen unter [Hardware und Kompatibilität](COMPATIBILITY.md).
- **Transparentes RS485-zu-TCP-Gateway**, eingestellt auf **19200 Baud, 8N1**.
  Das Gateway reicht die HESP-Daten direkt weiter. Das Bedienteil (BDE) bleibt
  angeschlossen.

Wähle das dokumentierte Anlagenprofil `lt_zim_16_observed` bei der Einrichtung.
Die Integration erkennt Modell, Platinenrevision und Firmware nicht automatisch.
Als Modell in Home Assistant erscheint standardmäßig **PROXON (HESP)**.
Die Option **BDE-Anzeige für P2-Referenzgerät** übernimmt die gewählte
Referenz als **PROXON P2 (HESP)** in die Geräteinformationen.
Belegungen unterscheiden sich je nach Platinenrevision. Richte den Zugang zum
Bus anhand der Dokumentation für deine Hardware ein.

Die Integration nutzt HESP unabhängig von Zimmermann und benötigt kein
Modbus-Modul, MQTT oder Cloud-Konto. Informationen zur genannten P-Serie und zum
Verhalten nach einem Stromausfall stehen unter [Herstellerangaben](MANUFACTURER_INFORMATION.md).

Für T300 einen separaten RS485-Anschluss und ein eigenes Gateway mit
**19200 Baud, 8E1** im transparenten RTU-über-TCP-Betrieb verwenden. Das
Profil **T300 Warmwasser (Modbus, Software 0038)** und die bestätigte Modbus-Adresse angeben,
der Standardwert ist **20**. Die Einrichtung prüft bekannte Register am
angegebenen Gateway. Eine Netzwerk- oder Adresssuche findet nicht statt.
[Voraussetzungen und unterstützte Entitäten](T300.md)

## Funktionen und Grenzen

Die folgende Übersicht beschreibt das HESP-Profil. Der
[T300-Umfang](T300.md) steht in einer eigenen Anleitung.

| Funktion | Verfügbarer Umfang |
|---|---|
| Temperaturen, Lüftungsstufe, Lüfter- und Verdichterdrehzahlen | Lesende Betriebswerte |
| Bypass, Intensivlüftung, Filterrestlaufzeit und Betriebsstunden | Lesende Zustände und Zähler |
| Verdichter-Stellgröße, Lüfteransteuerung, Leistungsgrenzen und Wärmepumpen-Schwellen | Optionale Diagnose. Die Schwellen zeigen die von der Steuerung gemeldeten Einstellungen. |
| BDE-Betriebsanzeige sowie MV-Heizen/Kühlen und MV-Abtau | Optionale Anzeige ausgewählter, belegter BDE-Zustände |
| [Bedienteil der P2](#bedienteil-der-p2) | Vier experimentelle Einzelfreigaben für die Bedienung, standardmäßig alle aus |
| Rückwärmzahl (Schätzung) | Optionaler Prozentwert aus drei Lufttemperaturen am P2-Referenzgerät |
| Manuelle und automatische Mitschnitte | Passive, zeitlich und im Speicher begrenzte [Aufnahmen](DIAGNOSTICS.md) |
| Gerätezeit | Optionale Anzeige und [manueller oder automatischer Abgleich](CLOCK_SYNC.md) |
| Heizräume | Optionale Überwachung anhand vorhandener Home-Assistant-Entitäten |

Betriebswerte sind bei frischem, gültigem Empfang verfügbar. Die meisten Werte
laufen nach 30 Sekunden ohne gültige Aktualisierung ab. Bei einem
Verbindungsabbruch werden sie sofort unverfügbar. Die
[Entitätsübersicht](ENTITY_ORGANIZATION.md) zeigt, welche Diagnosen du am Gerät
bei Bedarf aktivieren kannst.

**Verdichter läuft** beschreibt die gemeldete Rotation. **BDE-Betriebsanzeige**
meldet **Heizbetrieb** oder **Betriebsfeld leer** nur in den dafür belegten
Eco-Winter-Konstellationen. Für Aussagen über abgegebene Leistung, tatsächliche
Ventilpositionen und PTC-Aktivität sind eigene Messungen erforderlich. Die
[Protokollreferenz (Englisch)](DATA_POINTS.md) beschreibt die Zuordnungen.

<a name="installation-mit-hacs"></a>

## Installation mit Marketplace

Marketplace ist seit Home Assistant 2026.11 der eingebaute Nachfolger von HACS.
[Offizielle Marketplace-Anleitung](https://www.home-assistant.io/integrations/marketplace/)

1. Das Gateway mit dem unterstützten Busabschnitt verbinden und als
   transparenten TCP-Server einstellen: **8N1 für HESP**, **8E1 für T300**,
   jeweils bei **19200 Baud**. Keine Modbus-TCP-Umsetzung im Gateway verwenden.
   Andere Programme, die mit diesem Gateway verbunden sind, vor der
   Einrichtung schließen.
2. **Einstellungen → Marketplace** öffnen und
   [dieses Repository](https://github.com/DNier/proxon-hesp-homeassistant)
   über **Add from link** hinzufügen.
3. **PROXON HESP** installieren. Einen gegebenenfalls angeforderten Neustart
   ausführen.
4. **Einstellungen → Geräte & Dienste → Integration hinzufügen → PROXON HESP**
   öffnen. Gateway-Adresse, TCP-Port (Standard `4196`), Name und Anlagenprofil
   angeben. Für T300 das T300-Profil und die bestätigte Modbus-Adresse wählen
   und einen weiteren Eintrag anlegen. Den HESP-Eintrag behalten.

Beim HESP-Profil wartet der Verbindungstest bis zu 20 Sekunden auf gültige,
unterstützte Telegramme. T300 prüft durch gezielte Leseabfragen Softwarekennung
und beide Tanktemperaturregister. Im Standardprofil sind von 18 Entitäten
neun aktiviert. Acht Diagnosen und die [Warmwasserprognose](T300_FORECAST.md)
sind standardmäßig deaktiviert. Neue Einträge starten mit **Nur lesen · Basis**.
Unter **Konfigurieren → Zugriff auf den Speicher** ergänzt **Nur lesen · Erweitert**
vier [Anzeigen für D01, D03, D04 und D05](T300_REGISTER_MATRIX.md) und die
optionale [Diagnose nach Lesepausen](#einstellungen-nach-lesepause-geändert).
Bei beiden Leseprofilen bleibt die Bedienung gesperrt.

Für die **Anzeige** nach dem Neustart das Dashboard neu laden und über
**Karte hinzufügen** die gewünschte Karte auswählen. Die [P2-Luftstromkarte
und die T300-Speicherkarte](T300.md#dashboard) lassen sich getrennt anordnen.
Beide nutzen die vorhandenen Entitäten und benötigen keine Zusatzressource.

Für die **Bedienung** am T300-Eintrag unter **Zugriff auf den Speicher**
[Lesen und bedienen · 7 Einstellungen](T300.md#gemeinsames-bedienprofil) wählen und bestätigen.
Seit 0.17.2 ist dieses Profil für Software 0038 stabil. Es bietet vier
Schalter und drei Zahlenfelder. Für die Karte genügt das Leseprofil.
Beim Update bleibt die bisherige Auswahl erhalten. Prüfe die erste Änderung
am Bedienteil.

Bei manueller Installation den Ordner `custom_components/proxon_hesp`
aus dem Release in den Ordner `custom_components` der HA-Konfiguration kopieren.
Danach Home Assistant neu starten und die Integration wie oben hinzufügen.

## Bedienteil der P2

**Experimentell und standardmäßig aus.** Die bisherigen Schaltversuche an
einer P2 mit LT-ZIM V1.6 und BDE Comfort liefen mit einem separaten
Testprogramm. Die Bedienung aus Home Assistant wurde bislang offline geprüft.
Das BDE muss angeschlossen und für dich erreichbar bleiben.

1. Unter **Einstellungen → Geräte & Dienste → PROXON HESP** den HESP-Eintrag
   konfigurieren. Die T300 hat eigene Einstellungen.
2. **BDE-Anzeige für P2-Referenzgerät** und **BDE-Bedienung konfigurieren**
   wählen. Die Anzeige allein gibt keine Bedienfunktion frei.
3. Nur die benötigten Funktionen auswählen. Prüfe vorher deine Automationen.
   Auch sie können über freigegebene Entitäten eine Änderung auslösen.
4. Speichern. Die Verbindung und die Aufnahmen bleiben bestehen. Das Speichern
   startet keine Abfragen und sendet keine Stellbefehle.

| Funktion | Auswahl | Voraussetzung |
| --- | --- | --- |
| Betriebsart | Komfort ↔ Eco Winter | Stufe 3 angefordert, Eco-Feststufe 3 gespeichert |
| Luftstufe | 2 ↔ 3 | Eco Winter mit fester Stufe 2 oder 3 |
| Zentraler Sollwert | 20,5 ↔ 21,0 °C | Komfort, Stufe 3 angefordert, gemessene Raumtemperatur 20,5 bis 22 °C |
| Intensivlüftung | Ein ↔ Aus | Komfort, am BDE bereits 30 Minuten eingestellt, angeforderte Stufe 3 bei Aus oder 4 bei Ein |

Alle vier Funktionen erfordern eine aktuelle Meldung von **0 U/min am
Verdichter** und den belegten Status für Abtau- und Umschaltventil (beide Aus). Für alle Funktionen außer der
Sollwertänderung gilt ein Sollwert von 21,0 °C. Vor einem Modus-, Stufen-
oder Sollwertwechsel muss die Intensivlüftung aus sein. Von Eco Winter mit
Stufe 2 zuerst auf 3 zurückstellen, dann auf Komfort. Die Integration sendet
keine Vorgaben für Heiz- oder Kühlfreigabe, Lüfterkennlinien, Zeitprogramme
oder Intensivdauer.

Eine Änderung kann bis zu 90 Sekunden dauern. Erst beim Aufruf liest die
Integration gezielt am Bedienteil. Für den Stellbefehl und die anschließende
Rücklesung braucht sie passende Zeitfenster und eindeutige Rückmeldungen.
Die Anzeige folgt weiter den regelmäßigen Meldungen. Bei fehlender Bestätigung
zuerst **am BDE nachsehen**. Eine Änderung kann bereits wirksam sein. Es gibt
keine automatische Wiederholung oder Rückstellung. Falls der Schalter während
der Intensivlüftung unverfügbar wird, bei Bedarf direkt am BDE ausschalten.
[Ergebnis im Diagnoseexport](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung) ·
[Technische Grenzen und Nachweise](BDE_CONTROLS_UI.md)

Zum Widerrufen die jeweilige Freigabe abwählen. Die Entität behält ihre
Kennung und wird unverfügbar. Wer die P2-Anzeige abwählt oder Gateway-Adresse
oder Port ändert, entfernt damit alle vier Freigaben.

## Optionale Diagnosen für Frischluft und Warmwasser

### Frischluftabweichung

1. Im HESP-Eintrag unter **Konfigurieren → Externer Außenfühler für T3**
   einen unabhängigen, möglichst verschatteten Außensensor wählen. Home Assistant
   muss ihn als Temperatursensor mit °C oder °F führen. Die eigenen
   PROXON-Sensoren sind ausgeschlossen.
2. Am HESP-Gerät die deaktivierte Diagnose **Frischluftabweichung** aktivieren.
   Die Integration nutzt den vorhandenen Empfang und den HA-Zustand des Fühlers.
   Der Vergleich verändert den Messwert T3 nicht.
3. Zum Wechseln einen anderen Sensor wählen, zum Beenden das Feld leeren und
   speichern. Bei registrierten Sensoren bleibt die Zuordnung auch beim
   Umbenennen erhalten. Ein anderer Sensor beginnt einen neuen Vergleich.

Die Abweichung ist T3 minus Außenmessung. Positive Werte bedeuten wärmere
Frischluft am Gerät. Das Ergebnis **Unbekannt** bedeutet, dass noch
Vergleichsstunden fehlen. Bei stehendem Zuluftlüfter, fehlender Verbindung,
ungültigem T3 oder fehlender bzw. mindestens eine Stunde alter Außenmessung
ist der Vergleich **Nicht verfügbar**. Die Attribute geben bei laufender
Auswertung die Zahl der Stunden und die typischen Differenzen in Kelvin an.

Innerhalb von 72 Stunden braucht es mindestens 36 abgeschlossene Stunden mit
je 30 gültigen Messminuten, davon mindestens je sechs Stunden am Tag
(11–17 Uhr) und in der Nacht (0–6 Uhr). Die Diagnose meldet eine Abweichung,
wenn der Median der nächtlichen Stundendifferenzen mindestens 4 K von null
entfernt ist. Bei unauffälligen Nächten und einer tagsüber um mindestens
6 K höheren Differenz ist Sonneneinfluss möglich. Prüfe dann die Lage beider
Fühler und des Lufteinlasses. Die Schwellen sind Anhaltspunkte.

### Einstellungen nach Lesepause geändert

Am T300-Gerät mit **Nur lesen · Erweitert** oder **Lesen und bedienen**
die gleichnamige Diagnose aktivieren. Sie prüft sieben Einstellungen aus
den vorhandenen Messblöcken. Änderungen lösen keine Rückstellung aus.
[Vergleich, Grenzen und weitere Profile](T300.md#einstellungen-nach-lesepause)

## Optionale Rückwärmzahl

Die **Rückwärmzahl (Schätzung)** beschreibt, wie stark die Abluft im
Wärmetauscher abkühlt, bezogen auf den Temperaturunterschied zwischen Abluft und
vorgewärmter Frischluft. Die Integration berechnet den Prozentwert aus dem
vorhandenen HESP-Empfang.

1. In den Optionen des PROXON-Integrationseintrags **BDE-Anzeige für
   P2-Referenzgerät** aktivieren.
2. Auf der PROXON-Geräteseite die standardmäßig deaktivierte Entität
   **Rückwärmzahl (Schätzung)** öffnen und aktivieren.

Die Anzeige wartet nach dem Start oder einem Wechsel im Anlagenzustand
60 Sekunden auf durchgehend passende Bedingungen. Bei **Bypass Ein**,
**MV-Abtau Ein**, möglichen Vorwärme- und Nachlaufphasen, fehlenden Messwerten
oder einem zu kleinen Temperaturunterschied zeigt Home Assistant
**Nicht verfügbar**. Beide Lüfter müssen laufen.
Die zurückgewonnene Wärmeleistung und die Leistungszahl der Wärmepumpe brauchen
separate Messungen. [Berechnung und Gültigkeitsregeln (Englisch)](DATA_POINTS.md#heat-recovery-estimate)

## Optionale Heizräume

Über **Heizraum hinzufügen** verknüpfst du vorhandene Heizschalter,
Leistungssensoren und optional Thermostate sowie Temperatur- oder
Feuchtesensoren. Jeder [Heizraum](ROOMS.md) erhält ein virtuelles Gerät mit
Erreichbarkeit, Schaltzustand, Leistung und erkanntem elektrischem Heizbetrieb.

## Updates und bestehende Installationen

Benötigte Mitschnitte vor einem Update herunterladen. Sie liegen im
Arbeitsspeicher und gehen beim Neustart verloren. Installiere das Marketplace-Update
unter **Einstellungen → Updates** und starte Home Assistant neu. Behalte den vorhandenen Integrationseintrag,
damit Namen und Aktivierungseinstellungen erhalten bleiben. Adresse, Port und
Name kannst du über **Neu konfigurieren** ändern.

| Ausgangsversion | Was du beim Update beachten musst |
|---|---|
| 0.17.2b16 | Ab 0.17.2rc1 unterstützt D01 Schritte von 0,1 °C. Sobald ein Auftrag einen Zehntelwert wie 43,1 °C als Ausgangs- oder Zielwert enthält, kann b16 das Schreibjournal auch nach Rückstellung nicht mehr laden. Das Journal aufbewahren und eine [kompatible Version](T300.md#gemeinsames-bedienprofil) verwenden. |
| Vor 0.17.0 | Home Assistant zuerst auf mindestens 2026.12.0 aktualisieren. Der bestehende HESP-Eintrag bleibt erhalten. T300 bei Bedarf als weiteren Eintrag einrichten. |
| Vor 0.16.11 | Die konfigurierten Wärmepumpen-Schwellen ersetzen `raw_0115` und `raw_011c`. Passe Verweise und Vergleiche in Dashboards und Automationen an die neuen Entitäten mit K bzw. °C an. [Details (Englisch)](SERVICE_SETTINGS_EVIDENCE.md#configured-heat-pump-thresholds) |
| Vor 0.16.8 | Die optionale **Verdichter-Stellgröße** ersetzt `raw_0120`. Passe eigene Verweise und Vergleiche an die neue Entität und ihren numerischen Prozentwert an. [Details (Englisch)](DATA_POINTS.md#compressor-control-output-0168) |
| Vor 0.15.0 | Sieben Rohanzeigen werden durch verständlich benannte Sensoren ersetzt. Prüfe Dashboards, Automationen und Vorlagen auf Verweise zu entfernten IDs. Die neue Prozentanzeige hat eine eigene Zeitreihe. [Ersatzsensoren und Aktivierung (Englisch)](DATA_POINTS.md#readable-telemetry-and-entity-migration-0150) |
| Vor 0.12.0b3 | Erstelle vor dem Wechsel ein HA-Backup. Das Konfigurationsformat wird migriert. Für eine Rückkehr zu einer älteren Version brauchst du das Backup. |
| 0.7.x | Entferne gespeicherte Aufrufe der früheren Testaktionen `proxon_hesp.prepare_target_temperature_test` und `proxon_hesp.send_target_temperature_test`. |

## Fehlerhilfe

- Wenn die Einrichtung fehlschlägt, prüfe Gateway-Adresse, Port, serielle
  Einstellungen und den transparenten TCP-Modus. Trenne andere TCP-Clients.
- Wenn einzelne Werte fehlen, prüfe Hardwareprofil, Ausstattung und den Empfang
  der betroffenen Werte. Die optionale Entität **Gateway-Verbindung** zeigt
  den Zustand der TCP-Verbindung an.
- Für einen HESP-Mitschnitt wähle auf der Geräteseite **Aufnahme starten** und später
  **Mitschnitt stoppen**. Im Menü des Integrationseintrags kannst du die
  [Diagnosedaten](DIAGNOSTICS.md) herunterladen. Halte Originalexporte privat und
  teile bei Bedarf einen kurzen, bereinigten Auszug über das
  [Meldeformular](https://github.com/DNier/proxon-hesp-homeassistant/issues/new/choose).

## Dokumentation

- [Hardware und Kompatibilität](COMPATIBILITY.md)
- [T300 als eigenes Gerät](T300.md)
- [Dashboard mit P2 und T300](T300.md#dashboard)
- [T300 bedienen](T300.md#gemeinsames-bedienprofil) · [Lesefehler und Wiederverbindung](T300.md#längere-ausfälle)
- [Heizräume](ROOMS.md)
- [Gerätezeit abgleichen](CLOCK_SYNC.md)
- [Diagnose und Aufnahmen](DIAGNOSTICS.md)
- [Gezielte BDE-Vergleiche](REFERENCE_TESTS.md)
- [Entitäten am Hauptgerät](ENTITY_ORGANIZATION.md)
- [Versions- und Upgradehinweise](../RELEASE_NOTES.md)

Für die Entwicklung stehen [Beitragsleitfaden](../CONTRIBUTING.md),
[Datenpunktreferenz](DATA_POINTS.md), [Offline-Auswertung](OFFLINE_ANALYSIS.md),
[Belege zu Steuerbefehlen](CONTROL_EVIDENCE.md) und
[Prüfsummenherleitung](CHECKSUM_ALGORITHM.md) auf Englisch zur Verfügung.

## Lizenz und Quellen

[MIT-Lizenz für den Projektcode](../LICENSE) · [Protokollquellen und Rechte](../NOTICE.md)

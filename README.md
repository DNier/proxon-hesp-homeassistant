# PROXON HESP für Home Assistant

PROXON HESP bindet eine Lüftungs- und Heizungsanlage über ihren HESP-Bus lokal in
Home Assistant ein. Die Integration empfängt die vorhandenen Daten über ein
transparentes RS485-zu-TCP-Gateway. Die Anlage und vorhandene Thermostate regeln
weiter wie gewohnt.

Das Projekt wird unabhängig von Zimmermann entwickelt. Der Hersteller
unterstützt die [externe HESP-Auswertung](docs/MANUFACTURER_INFORMATION.md)
nicht. [English overview](README.en.md)

**1.0.0rc2 ist eine Vorabversion für die P2 mit BDE und die T300 mit
Software 0038.** In HA kannst du jetzt die [Betriebsart am BDE
abfragen](docs/GETTING_STARTED.md#betriebsart-am-bde-vergleichen) und die
[Vorwahl der Intensivlüftung lesen](docs/GETTING_STARTED.md#zeit-der-intensivlüftung-anzeigen).
Für den [bisherigen Wechsel zwischen 0.24.0 und RC1](docs/CONTROL_UPGRADE.md#wechsel-zwischen-0240-und-100rc1)
behalte die vorhandenen Einträge. Exportiere P2-Aufnahmen vor dem Neustart.
Die Bedienrechte bleiben einzeln wählbar. Die Vorwahl der Intensivlüftung
änderst du am BDE. Für die T300 gibt es eine manuelle
[Korrektur von Stunde und Minute nach HA-Zeit](docs/T300.md#t300-uhr-auf-ha-zeit-stellen).

Die [Versionshinweise](RELEASE_NOTES.md) zeigen, welche Funktionen
deine installierte Version enthält.

Ab Version 0.17.0 kann eine separat angeschlossene **PROXON T300** mit
Softwarekennung `0038` als eigenes Gerät eingerichtet werden. Home Assistant liest
die Modbus-Register der T300 alle 30 Sekunden.

> An einer Referenzanlage reagierte das **Bedienteil der T300 mehrfach
> nicht auf Eingaben**, auch im reinen Leseprofil mit sieben Blöcken.
> Die Ursache ist offen. Reagiert das Display auch auf ESC nicht, deaktiviere
> den T300-Eintrag in Home Assistant. Wenn du nur die Aufnahme stoppst,
> laufen die Abfragen weiter.
> Vor dem Einrichten die [Hinweise zum Bedienausfall](docs/T300.md#zeitweiser-bedienausfall) lesen.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/images/proxon-airflow-card.png">
  <img src="./docs/images/proxon-airflow-card-light.png" width="1038" alt="PROXON-Luftstromkarte mit vier farbigen Luftwegen, Temperaturen und Lüfterdrehzahlen">
</picture>

*Luftstromkarte mit simulierten Messwerten.* [Zur separaten T300-Karte](#warmwasserspeicher-t300)

Vorlage für die Luftwege und die Anordnung der Bauteile ist das Schaubild von
Zimmermann. [Luftstromschema in der PROXON-Bedienungsanleitung (PDF, Seite 2)](https://www.zimmermann-lueftung.de/fileadmin/user_upload/downloads/20200402-ZIM-Bedienung-PSerie-T300-V02.pdf#page=2).

## Voraussetzungen

- **Home Assistant ab 2026.12.0**.
- Schließe vor der Einrichtung andere Programme, die denselben TCP-Port
  am Gateway nutzen.
- **HESP-Referenz: PROXON P2** mit LT-ZIM V1.6, PTC 4× V1.2 und BDE Comfort.
  Für die **FWT 2-L** ist ein begrenzter lesender Umfang durch
  Community-Vergleiche belegt. Für die **FWT 2-R** liegt bislang nur eine
  Offline-Auswertung vor. Vergleiche deine Ausstattung mit der
  [Kompatibilitätsübersicht](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/COMPATIBILITY.md).
- **HESP: transparentes RS485-zu-TCP-Gateway** am unterstützten Busabschnitt,
  eingestellt auf **19200 Baud, 8N1**. Das Bedienteil (BDE) bleibt angeschlossen.
  HESP wird direkt übertragen und benötigt kein Modbus-Modul, MQTT oder Cloud-Konto.
- **T300: eigener RS485-Anschluss und eigenes Gateway**, eingestellt auf
  **19200 Baud, 8E1**, im transparenten RTU-über-TCP-Betrieb. Die bestätigte
  Modbus-Adresse angeben. Der Standardwert ist **20**. Keinen weiteren
  Modbus-Master parallel betreiben.

## Was die Integration bietet

Für das HESP-Profil:

- Temperaturen, Luftstufen, Drehzahlen, Betriebsstunden und Filterrestlaufzeit.
- Optionale Diagnosen wie Verdichter-Stellgröße und BDE-Anzeigen. Der Status
  **Verdichter läuft** beschreibt die gemeldete Drehung. Die
  [BDE-Betriebsanzeige](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md)
  zeigt **Heizbetrieb** und **Betriebsfeld leer** in belegten
  Eco-Winter-Konstellationen. Die Integrationsoption **BDE-Anzeige für
  P2-Referenzgerät** gibt für die geprüfte P2-Anlage die Auswertung der oberen
  grünen LED, weitere Heizkonstellationen, einen Kühlzustand und weitere
  Zustände der Regler-Luftstufe frei.
- Bei aktivierter P2-Referenzoption zeigt der [Diagnoseexport](docs/DIAGNOSTICS.md#luftstufen-am-bedienteil)
  empfangene BDE-Antworten zu Betriebsart, zentralem Sollwert, Reglerstufe,
  Anforderung, gespeicherter Eco-Stufe, Intensivlüftung und ihrer Vorwahl.
  Die Diagnose selbst sendet keine Abfragen.
- Auf der Referenz-P2 zeigt **Intensivlüftung aktiv** auch ohne Bedienrecht
  die angeforderte und die gemeldete Stufe, sobald beide vorliegen.
  Der [Zeitstatus](docs/DIAGNOSTICS.md#zeitstatus-und-sollwert) unterscheidet
  die zuletzt gelesene Vorwahl und die beim Start bestätigte Dauer.
  Eine Restzeitschätzung erfordert einen bestätigten HA-Start und durchgehenden Empfang.
- Ab 0.19.0 gibt es für die P2 zwei optionale Sensoren zur
  [Eco-Auswahl und zum Luftstufenvergleich](docs/GETTING_STARTED.md#luftstufen-vergleichen).
  Sie zeigen die bestätigte Feststufe und Abweichungen zwischen Anforderung
  und Regler. Der Vergleich löst keine Nachregelung aus.
- Die experimentelle [P2-Bedienung](docs/GETTING_STARTED.md#bedienteil-der-p2)
  hat fünf einzelne Berechtigungen. Den
  [Wechsel der Betriebsart](docs/DIAGNOSTICS.md#betriebsart-und-freigaben)
  sperrt HA auch für Automationen. Ob die Freigaben für Wärmeelemente und
  aktive Kühlung erhalten bleiben, ist offen. Wechsle am BDE und prüfe sie dort.
  Du kannst in Eco Winter und Eco Sommer die **festen Stufen 1 bis 4** wählen
  und die gespeicherte Wahl mit `proxon_hesp.read_bde_eco_level` abfragen.
  Auto und Wochenplan bleiben am BDE. In Komfort kannst du den
  **Sollwert 20,5 oder 21,0 °C** wählen oder die
  **Intensivlüftung** mit voreingestellten 30 Minuten schalten.
  Änderungen erfordern einen stehenden Verdichter, die Meldung **Aus**
  für Abtau- und Umschaltventil und ein geeignetes Empfangsfenster. Für
  Luftstufe und Intensivlüftung muss der Sollwert **21,0 °C** betragen.
  Den Sollwert kannst du bei angeforderter Stufe 3 und einer gemessenen
  Raumtemperatur von 20,5 bis 22 °C ändern. Für Sollwert und Stufenwechsel
  muss die Intensivlüftung aus sein. Die Bedienung aus Home Assistant
  wurde bislang offline geprüft. Läuft der Verdichter während der
  Intensivlüftung an, beende sie bei Bedarf am BDE.
- [Frischluftabweichung](docs/GETTING_STARTED.md#frischluftabweichung)
  vergleicht T3 bei laufendem Zuluftlüfter mit einem wählbaren Außenfühler.
- Mit **Wärmeelemente freigeben (Komfort)** kannst du bei 21 °C, Stufe 3,
  ruhendem Verdichter, ausgeschalteter Intensivlüftung und Kühlfreigabe Ja
  die zentrale Erlaubnis ändern. Die Attribute von **Betriebsart** unterscheiden
  in allen fünf Modi Ja, Nein, Unbekannt und Entfällt. Sie zeigen keine Heizleistung an.
  [Bedienung und Grenzen](docs/GETTING_STARTED.md#freigaben-in-komfort)
  für `proxon_hesp.read_bde_permissions` und `proxon_hesp.set_bde_mode`.
- Optionale **Rückwärmzahl (Schätzung)** für das P2-Referenzgerät. Der Wert
  zeigt anhand dreier Lufttemperaturen, wie stark die Abluft im Wärmetauscher
  abkühlt. [Aktivierung und Verfügbarkeit](docs/GETTING_STARTED.md#optionale-rückwärmzahl)
- Manuelle und automatische [Diagnoseaufnahmen](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DIAGNOSTICS.md)
  zur Fehlersuche und für Vergleiche mit dem BDE.
- Optionale [Heizraum-Überwachung](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/ROOMS.md)
  mit vorhandenen Home-Assistant-Entitäten.
- Optionaler [Gerätezeitabgleich](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/CLOCK_SYNC.md)
  für die bestätigte P2-Konfiguration. Neben der manuellen Schaltfläche gibt
  es zwei getrennte Schalter für Zeitumstellungen und für die Rückkehr nach
  einer längeren Empfangspause. Beide sind zunächst aus. Den Schalter für die
  Rückkehr zuerst in der Entitätsverwaltung aktivieren. Die Sommerzeitoption
  kann schon beim Einschalten die Uhr korrigieren. Automatisierte Aufrufe der
  Schaltfläche sind auf den geprüften Zeitumstellungstermin beschränkt.
  Eine Minute Unterschied kann durch den Ablesezeitpunkt entstehen.
  Dann bleibt die P2-Uhr auch bei manueller Bedienung unverändert.

Die T300 startet im Lesebetrieb mit **18 Entitäten**. Neun sind aktiviert.
Acht Diagnosen und die [Warmwasserprognose](docs/T300_FORECAST.md) sind
standardmäßig deaktiviert. **Zusätzliche Messwerte** zeigt
Heizstab-Solltemperatur (D01), Display-Standby (D03), Legionellenfunktion (D04)
und PV-Vorrang (D05). Die optionale [Diagnose nach Lesepausen](docs/T300.md#einstellungen-nach-lesepause)
meldet Änderungen an sieben Einstellungen. [Alle 22 Register und ihre Bedeutung](docs/T300_REGISTER_MATRIX.md).

**T300 bedienen (Software 0038).** Öffne **Konfigurieren** am T300-Eintrag.
Wähle unter **Freigegebene Einstellungen** einzelne der
[sieben Funktionen](docs/T300.md#t300-bedienen-oder-prüfen)
oder aktiviere **Alle freigeben**. Vier Schalter steuern
Betrieb, BOOST, Legionellenfunktion und PV-Vorrang. Drei Zahlenfelder gelten
für Warmwasser-Soll (Menü B), Heizstab-Soll (D01) und Display-Standby (D03).
Beide Sollwerte unterstützen Schritte von 0,1 °C.

Bei der Auswahl und vor dem Bestätigen zeigt Home Assistant die vorläufigen
Eingabegrenzen für Heizstab-Soll (D01, 20–70 °C) und Display-Standby
(D03, 1–300 Minuten). Das gilt auch für **Alle freigeben**. Die Grenzwerte
wurden am Gerät noch nicht geprüft.

Prüfe die Auswahl vor dem Bestätigen. Sie gilt auch für Automationen.
Für die Warmwasserkarte reicht Lesezugriff. Lass dafür die Auswahl leer
und **Alle freigeben** aus. Die Uhr ist von der Auswahl ausgenommen.
Bedienung, automatische Wiederverbindung und beide Uhrprüfungen benötigen
zusätzliche Messwerte. Für die Standardwerte allein leere die Auswahl und
schalte **Alle freigeben**, die Wiederverbindung, beide Uhrprüfungen und
**Zusätzliche Messwerte** aus.
Beim Speichern kann HA den Eintrag neu laden und
reguläre Messwerte abrufen. Für Änderungen am Speicher muss **F17**
am Gerät freigegeben sein. Die Integration aktiviert F17 nie selbst.
Die Wiederverbindung beim Lesen ist separat wählbar. HA wiederholt keine
Schreibbefehle. Die [Einzelrechte](docs/T300_CONTROL_QUALIFICATION.md)
sind bisher offline geprüft. Die Abnahme dieser Auswahl am Gerät steht aus.

Beim Update bleiben bisherige Freigaben der sieben Einstellungen erhalten.
Die frühere T300-Minutenaktion entfällt. Bei **Zusätzliche Messwerte** liest
`proxon_hesp.read_t300_clock` Datum und Uhrzeit auf Anforderung. Der
Blockabruf aller sieben Werte ist auf 0038 belegt. Unter **Konfigurieren**
lassen sich **Uhr nach Lesepause prüfen** und **Uhr bei Zeitumstellung prüfen**
einzeln einschalten. Jede dieser [Prüfungen](docs/T300.md#uhr-automatisch-prüfen)
aktiviert auch die zusätzlichen Messwerte. Zwei optionale Sensoren zeigen
den [letzten eindeutigen Uhrvergleich](docs/T300.md#t300-uhr-mit-home-assistant-vergleichen)
seit dem Laden des Eintrags. Die automatischen Prüfungen bleiben rein lesend.
Mit `proxon_hesp.sync_t300_clock` können Administratoren Stunde und Minute
einmalig korrigieren, wenn Datum und Wochentag stimmen. Das Schreiben der
Stunde und die gemeinsame Änderung beider Werte sind am Gerät noch ungeprüft.
[Hinweise zum Versionswechsel](docs/GETTING_STARTED.md#updates-und-bestehende-installationen) ·
[Technische Abnahmegrenzen (Englisch)](docs/T300_WRITE_ACCEPTANCE.md) ·
[Umfang und Einrichtung](docs/T300.md)

### Wenn eine Änderung offen bleibt

Prüfe den aktuellen Wert am Gerät. Wiederhole einen ungeklärten Auftrag nicht.
Ein späterer Abgleich bestätigt den aktuellen Zustand. Ob der ursprüngliche
Auftrag wirksam war, kann offenbleiben.

- **P2.** Bei **Vor der Änderung abgebrochen** im **BDE-Auftragsstatus**
  hat HA keinen Stellbefehl versucht. Leseabfragen können bereits erfolgt sein.
  Wenn das Ausschalten der Intensivlüftung so abbricht, prüfe am BDE,
  ob sie noch läuft. Beende sie dort bei Bedarf.
  Bei **Wirkung ungeklärt** kann der Befehl bereits angekommen sein.
  Bedienung und Uhrabgleich bleiben bis zur Klärung gesperrt, auch nach
  einem Neustart. Warte auf eindeutige Rückmeldungen und prüfe
  **Einstellungen → System → Reparaturen**. [Offene P2-Aufträge](docs/DIAGNOSTICS.md#offene-p2-aufträge-ab-019)
- **T300.** Bei einer der sieben Einstellungen nutze
  `proxon_hesp.reconcile_t300_command` mit der Vorgangs-ID aus der Diagnose
  und dem aktuell am Display abgelesenen Wert. Der [Leseabgleich](docs/T300.md#offene-aufträge-im-leseprofil-klären)
  wartet bei zusätzlichen Messwerten ohne Bedienung auf die nächste reguläre Abfrage.
  Mit Bedienrechten liest er den Wert separat. Der Abgleich schreibt nichts.

## Installation und Updates

Für den normalen Betrieb empfehlen wir die stabile Version.

[Marketplace-Anleitung von Home Assistant](https://www.home-assistant.io/integrations/marketplace/)

1. **Einstellungen → Marketplace** öffnen. Marketplace ist seit Home Assistant
   2026.11 der eingebaute Nachfolger von HACS. Dieses Repository über
   **Add from link** hinzufügen.
2. Die [aktuelle stabile Version](https://github.com/DNier/proxon-hesp-homeassistant/releases/latest)
   installieren und einen gegebenenfalls angeforderten Neustart ausführen.
3. Unter **Einstellungen → Geräte & Dienste → Integration hinzufügen**
   **PROXON HESP** auswählen. Unter **Gerät** die Wärmepumpe oder den
   Warmwasserspeicher wählen, dann Gateway-Adresse, TCP-Port (Standard
   `4196`) und Name angeben. HESP startet passiv. Die T300 lässt sich allein
   oder als zweiter Eintrag einrichten. Schon die Einrichtung prüft bekannte
   Register am angegebenen Gateway, ohne das Netzwerk zu durchsuchen.
   Softwarekennung und Modbus-Adresse allein identifizieren den Speicher
   nicht eindeutig.

**P2-Bedienung freigeben.** Im HESP-Eintrag unter **Konfigurieren** die
**BDE-Anzeige für P2-Referenzgerät** und **BDE-Bedienung konfigurieren**
wählen. Alle fünf Rechte sind zunächst aus. Ihre Freigabe startet keine
Abfrage. Prüfe vor der Auswahl deine Automationen. Bereits die
Referenzauswahl kann die Schaltfläche für den Uhrabgleich wieder
nutzbar machen. Ein Wechsel der Gateway-Adresse oder des Ports setzt die
P2-Auswahl, die Bedienrechte und beide Uhrenautomatiken zurück.

Mit Administratorrechten und ausgewähltem P2-Referenzgerät kannst du seit
0.19.0 über `proxon_hesp.get_p2_receive_timing` den
[Empfang passiv prüfen](docs/DIAGNOSTICS.md#empfangszeiten-der-p2).
0.19.1 ergänzt zwei optionale Messungen.
`observe_readiness` misst 15 Sekunden lang lokale Wartezeiten.
`observe_boost_sequence` vergleicht 45 Sekunden lang zusätzlich die
[Zeitfenster für die Intensivlüftung](docs/DIAGNOSTICS.md#vier-zeitfenster-für-die-intensivlüftung).
Bei beiden bleibt die Anlage unverändert.

**Vor Update und Rückweg.** Pausiere betroffene Automationen und kläre
[offene Aufträge](#wenn-eine-änderung-offen-bleibt). Schließe P2-Aufnahmen
ab und exportiere die Diagnosedaten. Stoppe eine T300-Aufnahme mit
`proxon_hesp.stop_t300_acquisition`. Sichere bei einem Dateifehler vor
dem Neuladen die Belege aus dem Arbeitsspeicher mit
[`proxon_hesp.read_t300_acquisition`](docs/T300.md#begrenzte-registerdiagnose).
Prüfe die [Sicherung](docs/CONTROL_UPGRADE.md#vor-dem-neuladen) der T300-Dateien,
der HA-Konfiguration, des Verlaufs und der aktuellen Auftragsjournale.
Behalte beim Rückweg die neuesten Journale beider Geräte.

Updates erscheinen unter **Einstellungen → Updates**. Behalte die bestehenden
Einträge und starte HA nach einem Integrationsupdate neu. Vergleiche
[Geräte, Rechte, Zähler und Verlauf](docs/CONTROL_UPGRADE.md#nach-jedem-wechsel),
bevor du die Automationen wieder aktivierst.

**Wechsel auf 0.22.0.** Die vorhandene Eco-Berechtigung umfasst jetzt beide
Eco-Modi und vier Feststufen. Prüfe Automationen für nächste und vorherige
Stufe sowie für Eco Sommer. [Rückweg und Journal](docs/CONTROL_UPGRADE.md#eco-stufen-ab-0220)

**Rückweg von 0.21.0.** Ältere Stände können einen letzten P2-Auftrag
für Wärmeelemente nicht lesen. Bewahre das Journal auf. [Hinweise zum
Versionswechsel](docs/CONTROL_UPGRADE.md#wärmeelemente-ab-0210)

**Wechsel von 0.19.0 auf 0.19.1.** Die Empfangsprüfung funktioniert weiter mit
`config_entry_id` allein. Beim [Rückweg auf 0.19.0](docs/CONTROL_UPGRADE.md#zurück-auf-0190)
entferne `observe_readiness` und `observe_boost_sequence` auch bei `false`
und deaktiviere Auswertungen von `readiness`. Lade nach jedem Wechsel die
geöffneten Dashboards vollständig neu.

**Wechsel von 0.18.1 auf 0.19.x.** Prüfe Automationen für den
P2-Betriebsartwechsel und die T300-Uhrminute. Beim
[Rückweg auf 0.18.1](docs/CONTROL_UPGRADE.md#rückweg-vorbereiten)
können alte Freigaben dafür wieder wirken. Entziehe vorher das Recht
**Betriebsart (Wechsel nur am BDE)** und schalte beide Uhrenautomatiken der P2 aus.
0.18.1 kennt die P2-Auftragssperren noch nicht.

**Ältere T300-Installation.** Sobald das Auftragsjournal für D01 einen
Ausgangs- oder Zielwert wie 43,1 °C enthält, kann 0.17.2b16 den Eintrag
nicht mehr laden. Behalte das Journal und verwende eine Version mit
Zehntelgrad-Unterstützung.

### Weitere Änderungen in 0.19.1

- Die [Zeit der Intensivlüftung](docs/GETTING_STARTED.md#zeit-der-intensivlüftung-anzeigen)
  steht direkt in den Attributen des Schalters, auch ohne zusätzliche Zeitsensoren.

- In Eco Winter zeigt der [Luftstufenvergleich](docs/GETTING_STARTED.md#luftstufen-vergleichen)
  bei bestätigter Auswahl zusätzlich, ob Anforderung und Reglerstufe zur gespeicherten Stufe passen.
- Bei zusätzlichen Messwerten zeigt der optionale T300-Sensor **Letzte Uhrprüfung**
  auch einen fehlgeschlagenen Versuch oder einen unplausiblen Verlauf der
  Gerätezeit. Die beiden Messwerte behalten den Zeitpunkt des letzten
  gültigen Vergleichs.
- Nach dem erneuten Aktivieren einer Entität warten beide Gerätekarten
  auf eine neue Meldung für diesen Wert. Andere Messwerte bleiben sichtbar.
- Bei einem Dateifehler bleiben T300-Belege nach dem Neuladen desselben
  Eintrags mit unveränderter Verbindung im laufenden HA-Prozess verfügbar.
  Exportiere sie vor Neustart, Gerätewechsel oder Entfernen des Eintrags.

## Luftstromkarte fürs Dashboard

Im Dashboard-Bearbeitungsmodus **Karte hinzufügen → PROXON – Luftstrom** wählen.
Die Integration liefert die Karte mit. Bei einer Anlage werden die Entitäten
automatisch erkannt. Bei mehreren Anlagen das gewünschte Gerät im Karteneditor
auswählen.

Das Schema zeigt die vier Luftwege und vorhandene Messwerte. Die gemeldete
Drehzahl steuert die Lüfteranimation und hebt den Verdichter hervor, wenn er
läuft. Bei 0 U/min erscheint der Verdichter neutral.

Die Karte verwendet Zimmermanns Bezeichnungen aus dem Schema für den
Heizbetrieb. Der Verdampfer (T6) liegt auf der Fortluftseite, der Verflüssiger
(T10, am BDE „Kondensator“) auf der Zuluftseite. Bei Geräten mit Kühloption
tauschen die beiden Register im aktiven Kühlbetrieb ihre thermische Funktion.

Bei laufendem Verdichter und zugehörigem Lüfter vergleicht die Karte die
Registertemperatur mit der Luft davor (T5 bzw. T12). Rot steht für ein
wärmeres Register, Blau für ein kühleres.
Bei höchstens 1 °C Unterschied sowie bei fehlenden oder veralteten Messwerten
bleibt das Register neutral.

Bei 0 Tagen gemeinsamer Filterrestlaufzeit markiert die Karte beide Filter mit
**Filterwechsel fällig**. Die Anzeige nutzt die vorhandene Restlaufzeit der
Anlage. Bei fehlendem Messwert bleiben die Filter neutral. Für diese Anzeigen
genügen die bestehenden PROXON-Entitäten.

Mit **Schaltzustände anzeigen** (`show_switch_states: true`) erscheinen
BDE-LED, Verdichter, Abtauventil und Umschaltventil unter der P2-Grafik.
Die Option ist standardmäßig aus. Ein **≈** kennzeichnet einen abgeleiteten
LED-Zustand. Bei fehlenden oder veralteten Werten erscheint **–**.
Die Karte blendet nicht zugeordnete Entitäten aus.

Ein Klick auf einen Messwert öffnet die Details der Entität. Für den Status
**Empfang aktiv** die Diagnose-Entitäten **Gateway-Verbindung** und
**Letzter gültiger Datenempfang** am PROXON-Gerät aktivieren. Die Karte liest
Home-Assistant-Zustände und sendet keine Anlagenbefehle.

In YAML genügt bei einer Anlage `type: custom:proxon-airflow-card`. Optional
lassen sich `name`, `device_id`, `max_age_seconds` (1–30 Sekunden, Standard
30) und einzelne Entitätszuordnungen unter `entities` angeben, etwa
`outside_temperature` für Frischluft oder `filter_days` für die gemeinsame
Filterrestlaufzeit. Wer bereits eine lokale Version der Karte nutzt, entfernt
beim Wechsel die alte Dashboard-Ressource und lädt das Dashboard neu. Vorher
prüfen, ob noch weitere Karten die alte Ressource benötigen.

## Warmwasserspeicher T300

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/images/proxon-t300-card.png">
  <img src="./docs/images/proxon-t300-card-light.png" width="592" alt="T300 mit geschätztem Heizende um 18:25 Uhr, zwei Speichertemperaturen, Sollwerten und Schaltzuständen">
</picture>

*Beispiel mit simulierten Werten. Der Sollwert im Speicher gehört zu Menü B.
Der Wert „Soll D01“ links unten gilt für den Heizstab.*

Im Dashboard unter **Karte hinzufügen** nach **PROXON T300** suchen.
Bei einem Speicher genügt `type: custom:proxon-t300-card`. Bei mehreren
Speichern das gewünschte Gerät auswählen. Die Karte nutzt vorhandene
HA-Entitäten. Ein Tipp auf einen Messwert öffnet dessen Details.
Unter der Grafik erscheinen die Einstellungen für Legionellenschutz
und Boost, sofern ihre Binärsensoren vorhanden sind.

Aktivierst du am T300-Gerät **Heizende Warmwasser (Schätzung)**, zeigt die
Karte bei einem geeigneten Heizverlauf automatisch eine Uhrzeit wie
„Heizende ca. 18:25“. Sie schätzt, wann der Verdichter abschaltet.
[Wann eine Schätzung möglich ist](docs/T300_FORECAST.md)

Luftstrom und Warmwasserspeicher sind zwei eigene Karten. Du kannst sie
getrennt bearbeiten und verschieben. Im [Beispiel für einen Abschnitt](docs/T300.md#dashboard)
ist die Luftstromkarte doppelt so breit wie der Speicher. Auf dem Handy
stehen beide untereinander.

## Austausch und Mithilfe

Fragen und Ideen gehören in die [GitHub-Discussions](https://github.com/DNier/proxon-hesp-homeassistant/discussions)
oder ins [Home-Assistant-Forum](https://community.home-assistant.io/t/proxon-p-series-via-hesp-local-integration-without-a-modbus-module-testers-and-contributors-welcome/1026553).
Für Fehler und Kompatibilitätsberichte gibt es [Meldeformulare](https://github.com/DNier/proxon-hesp-homeassistant/issues/new/choose).
Teile bei Bedarf einen kurzen, bereinigten Auszug. Vollständige Diagnoseexporte,
Mitschnitte und Fotos bleiben privat. Sicherheitslücken bitte
[vertraulich melden](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/SECURITY.md).

## Alternative PROXON-Integration

Proxon Control von Olf1337 bindet kompatible Anlagen über dieselbe
Netzwerkschnittstelle wie die Proxon-Control-App in Home Assistant ein.
[Proxon Control auf GitHub](https://github.com/Olf1337/ha-proxon-control).

## Dokumentation

- [Einrichtung und Fehlerhilfe](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/GETTING_STARTED.md)
- [T300 einrichten](docs/T300.md) · [Karten anordnen](docs/T300.md#dashboard) · [Sieben Einstellungen bedienen](docs/T300.md#gemeinsames-bedienprofil)
- [T300-Register und Messwerte](docs/T300_REGISTER_MATRIX.md) · [Wiederverbindung](docs/T300.md#längere-ausfälle) · [Offene Aufträge klären](docs/T300.md#offene-aufträge-im-leseprofil-klären)
- [Hardware und Kompatibilität](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/COMPATIBILITY.md)
- [Entitäten am Hauptgerät](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/ENTITY_ORGANIZATION.md)
- [Heizräume einrichten](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/ROOMS.md)
- [Gerätezeit abgleichen](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/CLOCK_SYNC.md)
- [Diagnose und Aufnahmen](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DIAGNOSTICS.md)
- [Gezielte BDE-Vergleiche](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/REFERENCE_TESTS.md)
- [Statusbits als Rohwerte vergleichen](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/EXPERIMENTAL.md)
- [Versions- und Upgradehinweise](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/RELEASE_NOTES.md)
- [Entwicklung und Beiträge (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/CONTRIBUTING.md)

[MIT-Lizenz für den Projektcode](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/LICENSE)
· [Protokollquellen und Rechte](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/NOTICE.md)
· [Verhaltenskodex (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/CODE_OF_CONDUCT.md)

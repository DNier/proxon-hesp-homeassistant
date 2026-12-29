# PROXON HESP für Home Assistant

[English overview](../README.en.md) · [Installation](#installation-mit-marketplace) · [Fehlerhilfe](#fehlerhilfe)

PROXON HESP liest Betriebsdaten einer PROXON-Anlage über den vorhandenen HESP-Bus
und ein transparentes RS485-zu-TCP-Gateway. Die Integration nutzt eine bestehende
Verbindung für Messwerte und Aufnahmen. Die Anlagensteuerung und vorhandene
Thermostate bleiben für den Betrieb zuständig.

Das HESP-Profil empfängt standardmäßig passiv. Die experimentelle
[BDE-Bedienung](#bedienteil-der-p2) erfordert separate Freigaben.
Für den [Zeitabgleich](CLOCK_SYNC.md) muss die P2-Referenzkonfiguration
bestätigt sein. Die Schaltfläche **Gerätezeit abgleichen** sowie die Schalter
**Sommer-/Winterzeit automatisch abgleichen** und **Uhr nach Wiederverbindung
abgleichen** sind optional. Die Sommerzeitoption kann schon beim Einschalten
eine Korrektur auslösen. Die zweite Option wartet auf eine künftige
Empfangspause und zwei passende Kalenderwerte. Beide Schalter sind zuerst aus.
Aktiviere die Entität für die Wiederverbindung bei Bedarf zuerst am Gerät
in Home Assistant. Prüfe dabei auch Automationen, die alle Schalter einschalten.

Eine separat angeschlossene **T300 mit Softwarekennung `0038`** kann als
weiterer Integrationseintrag mit eigenem Gerät hinzukommen. Home Assistant liest
die Modbus-Register der T300 alle 30 Sekunden.
An einer Referenzanlage war die T300 während des Abfragebetriebs mehrfach
vorübergehend auch am Gerät nicht bedienbar. Vor der Einrichtung die
[Hinweise zum Bedienausfall](T300.md#zeitweiser-bedienausfall) lesen.

## Versionsstand

Diese Anleitung beschreibt den Stand für die Vorabversion **0.23.0**.
Für den normalen Betrieb empfehlen wir die
[aktuelle stabile Version](https://github.com/DNier/proxon-hesp-homeassistant/releases/latest).
Für die **Vorabversion 0.18.1** gilt die
[damalige Anleitung zur P2-Bedienung](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.18.1/docs/GETTING_STARTED.md#bedienteil-der-p2).
Sie erlaubt bei erteilter Freigabe den Wechsel zwischen Komfort und Eco Winter.
Vor dem Versionswechsel [Mitschnitte sichern](#updates-und-bestehende-installationen)
und die passenden [Versionshinweise](../RELEASE_NOTES.md) lesen.

## Voraussetzungen und Kompatibilität

**Home Assistant ab 2026.12.0**.

Für das HESP-Profil:

- **PROXON P2** mit LT-ZIM V1.6, PTC 4× V1.2 und BDE Comfort als bestätigte
  Referenz. Für die **FWT 2-L** mit LT-ZIM V1.3 und BDE Comfort V03.7.9B00
  ist ein lesender Teilumfang geprüft. Für die **FWT 2-R** liegt bislang nur
  ein offline ausgewerteter Mitschnitt vor. Angaben zu bestätigten Funktionen und
  Busabschnitten stehen unter [Hardware und Kompatibilität](COMPATIBILITY.md).
- **Transparentes RS485-zu-TCP-Gateway**, eingestellt auf **19200 Baud, 8N1**.
  Das Gateway reicht die HESP-Daten direkt weiter. Das Bedienteil (BDE) bleibt
  angeschlossen.

Wähle unter **Gerät** den Eintrag **Wärmepumpe und Lüftung**.
Die Integration erkennt Modell, Platinenrevision und Firmware nicht automatisch.
Als Modell in Home Assistant erscheint standardmäßig **PROXON (HESP)**.
Die Option **BDE-Anzeige für P2-Referenzgerät** übernimmt die gewählte
Referenz als **PROXON P2 (HESP)** in die Geräteinformationen.
Beim Ändern der Gateway-Adresse oder des Ports setzt die Integration die
Auswahl und die dazugehörigen Bedienrechte zurück. Prüfe dann das
angeschlossene Gerät und wähle nur die benötigten Funktionen erneut aus.
Ein anderer Anzeigename allein ändert keine Berechtigung.
Belegungen unterscheiden sich je nach Platinenrevision. Richte den Zugang zum
Bus anhand der Dokumentation für deine Hardware ein.

Die Integration nutzt HESP unabhängig von Zimmermann und benötigt kein
Modbus-Modul, MQTT oder Cloud-Konto. Informationen zur genannten P-Serie und zum
Verhalten nach einem Stromausfall stehen unter [Herstellerangaben](MANUFACTURER_INFORMATION.md).

Für T300 einen separaten RS485-Anschluss und ein eigenes Gateway mit
**19200 Baud, 8E1** im transparenten RTU-über-TCP-Betrieb verwenden.
Keinen weiteren Modbus-Master parallel betreiben. Unter **Gerät** den
**T300 Warmwasserspeicher (Software 0038)** wählen und die bestätigte
Modbus-Adresse angeben. Der Standardwert ist **20**. Die Einrichtung prüft bekannte Register am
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
| [Bedienteil der P2](#bedienteil-der-p2) | Fünf experimentelle Einzelfreigaben für die Bedienung, standardmäßig alle aus |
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
   öffnen. Unter **Gerät** die Wärmepumpe oder den Warmwasserspeicher wählen.
   Gateway-Adresse, TCP-Port (Standard `4196`) und Name angeben.
   Für die T300 zusätzlich die bestätigte Modbus-Adresse eintragen.
   Bei zwei Geräten je einen Eintrag anlegen. Beim Ändern der Verbindung
   bleibt der Gerätetyp fest zugeordnet.

Für IPv4 alle vier Zahlen dezimal ohne führende Nullen eingeben.
Abgekürzte oder gepackte Schreibweisen und Hexadezimalzahlen werden
vor der Verbindungsprüfung abgewiesen. Auch bei vorhandenen Einträgen
die [Zuordnung zum Gateway](DIAGNOSTICS.md#wenn-mehrere-einträge-dasselbe-gateway-verwenden)
prüfen.

Vor einem Anschlusswechsel offene Aufträge im ursprünglichen Eintrag
klären. Ein P2-Uhrenprotokoll und ein [T300-Auftragsjournal](T300_CONTROL_QUALIFICATION.md#adresse-port-oder-modbus-geräte-id-ändern)
bleiben auch nach Abschluss an ihre Verbindung gebunden. Falls ein früherer
Eintrag fehlt, zuerst die [gesicherte Zuordnung prüfen](DIAGNOSTICS.md#wenn-der-frühere-eintrag-fehlt).

Beim HESP-Profil wartet der Verbindungstest bis zu 20 Sekunden auf gültige,
unterstützte Telegramme. T300 prüft durch gezielte Leseabfragen Softwarekennung
und beide Tanktemperaturregister. Im Standardprofil sind von 18 Entitäten
neun aktiviert. Acht Diagnosen und die [Warmwasserprognose](T300_FORECAST.md)
sind standardmäßig deaktiviert. Neue Einträge starten mit reinem
Lesezugriff. Unter **Konfigurieren → Zusätzliche Messwerte** findest du
vier [Anzeigen für D01, D03, D04 und D05](T300_REGISTER_MATRIX.md) und die
optionale [Diagnose nach Lesepausen](#einstellungen-nach-lesepause-geändert).
Für diese Anzeigen brauchst du keine Bedienrechte.

Für die **Anzeige** nach dem Neustart das Dashboard neu laden und über
**Karte hinzufügen** die gewünschte Karte auswählen. Die [P2-Luftstromkarte
und die T300-Speicherkarte](T300.md#dashboard) lassen sich getrennt anordnen.
Beide nutzen die vorhandenen Entitäten und benötigen keine Zusatzressource.

Für die **Bedienung** am T300-Eintrag unter **Konfigurieren** die gewünschten
[Einstellungen](T300.md#t300-bedienen-oder-prüfen) auswählen. **Alle freigeben**
umfasst vier Schalter und drei Zahlenfelder. Prüfe die angezeigten Änderungen
vor dem Bestätigen. Die Auswahl gilt auch für Automationen. Das Speichern kann
einen neuen Lesezyklus starten. Die Integration prüft die Schreibfreigabe
**F17** vor jeder Änderung und schaltet sie nie selbst ein. Die Einzelrechte
sind bisher offline geprüft. Bleibt ein [T300-Auftrag offen](T300.md#offene-aufträge-im-leseprofil-klären),
prüfe den Wert am Gerät und führe den beschriebenen Leseabgleich durch.
Bis zur Klärung bleiben weitere Änderungen gesperrt.

Bei manueller Installation den Ordner `custom_components/proxon_hesp`
aus dem Release in den Ordner `custom_components` der HA-Konfiguration kopieren.
Danach Home Assistant neu starten und die Integration wie oben hinzufügen.

## Bedienteil der P2

> Ab **1.0.0rc3** gilt die [neue Bedienübersicht](P2_CONTROL.md). Die folgenden Beispiele beziehen sich auf frühere Versionen.

**Experimentell und standardmäßig aus.** Die bisherigen Schaltversuche an
einer P2 mit LT-ZIM V1.6 und BDE Comfort liefen mit einem separaten
Testprogramm. Die Bedienung aus Home Assistant wurde bislang offline geprüft.
Das BDE muss angeschlossen und für dich erreichbar bleiben. Je Bus nur einen
zusätzlichen steuernden Zugang einsetzen. Die Sperre gilt für einen HA-Eintrag
und kann keine anderen Zugänge koordinieren.

1. Unter **Einstellungen → Geräte & Dienste → PROXON HESP** den HESP-Eintrag
   konfigurieren. Die T300 hat eigene Einstellungen.
2. **BDE-Anzeige für P2-Referenzgerät** und **BDE-Bedienung konfigurieren**
   wählen. Die Geräteauswahl allein gibt keine der fünf BDE-Funktionen frei.
   Prüfe auch vorhandene Automationen für **Gerätezeit abgleichen**.
   Eine bereits aktivierte Schaltfläche für den [Uhrabgleich](CLOCK_SYNC.md)
   kann nach erneuter Auswahl der P2 wieder funktionieren. Die beiden
   Uhrenautomatiken der Integration bleiben ausgeschaltet.
3. Nur die benötigten Funktionen auswählen. Prüfe vorher deine Automationen.
   Auch sie können über freigegebene Entitäten eine Änderung auslösen.
4. Speichern. Die Verbindung und die Aufnahmen bleiben bestehen. Das Speichern
   startet keine Abfragen und sendet keine Stellbefehle.

| Funktion | Auswahl | Voraussetzung |
| --- | --- | --- |
| Betriebsart | Komfort oder Eco Winter anzeigen | Stufe 3 angefordert. Wechsel ab 0.19.0 [nur am BDE](DIAGNOSTICS.md#betriebsart-und-freigaben) |
| Luftstufe | Feststufen 1 bis 4 | Eco Winter oder Eco Sommer, Intensivlüftung aus |
| Zentraler Sollwert | 20,5 ↔ 21,0 °C | Komfort, Stufe 3 angefordert, gemessene Raumtemperatur 20,5 bis 22 °C |
| Intensivlüftung | Ein ↔ Aus | Komfort, am BDE bereits 30 Minuten eingestellt, angeforderte Stufe 3 bei Aus oder 4 bei Ein |
| Wärmeelemente | Ja oder Nein | Komfort, Stufe 3, Intensivlüftung aus und Kühlfreigabe Ja |

Alle fünf Funktionen erfordern eine aktuelle Meldung von **0 U/min am
Verdichter** und den belegten Status für Abtau- und Umschaltventil (beide Aus).
Außer bei der Sollwertänderung gilt ein Sollwert von 21,0 °C. Für die
Betriebsartanzeige im Auswahlfeld, den Stufenwechsel und die Sollwertänderung
muss die Intensivlüftung aus sein. Die Integration sendet
keine Vorgaben für die Kühlfreigabe, Lüfterkennlinien, Zeitprogramme
oder Intensivdauer.

Eine Änderung kann bis zu 90 Sekunden dauern. Erst beim Aufruf prüft die
Integration, ob sie am BDE abfragen und einen Stellbefehl senden kann.
Die gespeicherte Eco-Auswahl braucht eine eigene BDE-Antwort. Ein Wechsel der
Betriebsart wird auch bei erteilter Freigabe vor jeder Abfrage abgelehnt.
Wechsle am BDE und prüfe dort die Freigaben für Wärmeelemente und aktive Kühlung.

- **Abgebrochen** (`aborted`) bedeutet, dass HA keinen Stellbefehl versucht
  hat. Leseabfragen können bereits erfolgt sein.
- **Unbestätigt** (`unconfirmed`) bedeutet, dass die Änderung schon wirksam
  sein kann. **Am BDE nachsehen und den Auftrag nicht wiederholen.**
  Bei einem [offenen Auftrag](DIAGNOSTICS.md#offene-p2-aufträge-ab-019) bleiben
  Bedienung und Uhrenabgleich auch nach einem Neustart gesperrt, bis der
  Zustand geklärt ist. Siehe **Einstellungen → System → Reparaturen**.

HA wiederholt den Stellbefehl nicht und stellt den alten Wert auch nicht
automatisch wieder her. Falls der Schalter während der Intensivlüftung
unverfügbar wird, bei Bedarf direkt am BDE ausschalten.
[Intensivlüftung in Automationen prüfen](BDE_AUTOMATION.md) ·
[Ergebnis im Diagnoseexport](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung) ·
[Technische Grenzen und Nachweise](BDE_CONTROLS_UI.md)

Wurde der Eintrag während der Auswahl geändert oder neu geladen, schließe
den Dialog und öffne die Einstellungen erneut. HA verwirft die veraltete
Auswahl auch dann, wenn inzwischen wieder dieselben Werte angezeigt werden.

Zum Widerrufen die jeweilige Freigabe abwählen. Die Entität behält ihre
Kennung und wird unverfügbar. Wer die P2-Anzeige abwählt oder Gateway-Adresse
oder Port ändert, entfernt damit alle fünf Freigaben und schaltet die beiden
[Uhrenautomatiken](CLOCK_SYNC.md) aus.

### Freigaben in Komfort

Unter **Betriebsart** siehst du die beiden Freigaben am Referenzgerät.
In Komfort gelten beide Fragen, in Eco Winter und Ofen nur die Wärmeelemente,
in Eco Sommer nur die aktive Kühlung und in Aus keine. **Entfällt** bedeutet,
dass das BDE diese Frage auslässt. **Unbekannt** bedeutet, dass eine aktuelle
Bestätigung fehlt. Die Erlaubnis sagt nichts über die aktuelle Heizleistung
oder die Aktivität eines Raum-PTC aus.

Aktiviere bei Bedarf **Wärmeelemente freigeben (Komfort)**. Wähle am
Schalter **BDE-Wärmeelemente freigeben** ausdrücklich Ein oder Aus.
Ein noch unbekannter Wert wird zuerst gelesen. Die Aktion
`proxon_hesp.read_bde_permissions` mit dem P2-Eintrag liest unter denselben
Bedingungen beide Werte ohne Stellbefehl. Nach einem unbestätigten
Wärmeelementauftrag klärt sie die aktuelle Wahl. Der frühere Auftrag
bleibt als unbestätigt dokumentiert.

In Automationen akzeptiert `proxon_hesp.set_bde_mode` den P2-Eintrag
(`config_entry_id`) und die optionalen Felder `mode`, `heat_elements` und
`active_cooling`. Lasse unveränderte Felder weg. Mit `mode: comfort`,
`heat_elements: false` und `active_cooling: true` wird die Wärmeelementfreigabe
nur in bereits aktivem Komfort mit bestätigter Kühlfreigabe entzogen.
Ohne Angabe der Kühlung wird ebenfalls geprüft, dass sie auf Ja bleibt.
Ein Wechsel der Betriebsart, eine andere Kühlwahl oder eine im Zielmodus
entfallende Frage stoppt den gesamten Auftrag. Stelle diese Werte am BDE ein.

### Luftstufen vergleichen

Ab 0.19.0 kannst du am P2-Referenzgerät unter **Entitäten** zwei
weitere Sensoren einschalten. Beide sind zunächst deaktiviert und brauchen
keine Bedienfreigabe.

- **Gespeicherte Eco-Auswahl** zeigt in beiden Eco-Modi die direkt bestätigte
  feste Stufe 1 bis 4. Ohne aktuelle Bestätigung bleibt die Auswahl
  **Unbekannt**. Außerhalb von Eco ist der Sensor
  nicht verfügbar. Das Wochenprogramm bleibt am Bedienteil.
- **Luftstufenvergleich** zeigt, ob die angeforderte Stufe und die letzte
  vom Regler gemeldete Stufe übereinstimmen. Beide Zahlen stehen in den
  Attributen. Bei laufender Heizung kann etwa Stufe 1 angefordert sein,
  während der Regler 3 meldet. Bei Intensivlüftung kann die Rückmeldung
  kurz hinterherlaufen. HA regelt in beiden Fällen nichts nach.

Öffne in einem Eco-Modus die Details des **Luftstufenvergleichs**. Bei einer
frischen Bestätigung durch das Bedienteil siehst du dort auch die
**Gespeicherte Eco-Stufe** und den **Abgleich mit der Eco-Auswahl**.
Ein Beispiel für den Unterschied ist eine gespeicherte 2, während
Anforderung und Regler beide 3 melden. Die beiden Meldungen stimmen
überein, weichen aber von deiner Auswahl ab. Fehlt die Bestätigung,
verschwinden diese beiden Zusatzangaben. Ob das Wochenprogramm aktiv
ist, lässt sich aus den Stufen allein nicht erkennen.

Das Bedienfeld **Angeforderte BDE-Stufe in Eco** zeigt wie bisher die
Anforderung. So beziehen sich „nächste“ und „vorherige“ auf die richtige
Stufe. Die gespeicherte Wahl erscheint zusätzlich als Attribut, wenn sie
bestätigt ist. Bei einer Änderung prüft HA die bisherige Wahl zunächst am
BDE. Wenn du dieselbe Stufe erneut auswählst und die Bestätigung fehlt,
weist HA den Auftrag ohne Abfrage zurück.

Mit der Aktion `proxon_hesp.read_bde_eco_level` kannst du die gespeicherte
Wahl bei aktiver Eco-Berechtigung einmal abfragen. Die Antwort enthält
`raw_0196` als Dezimalzahl, `stored_level` für die zugeordnete Feststufe,
`requested_level` für die Anforderung und `controller_level` für die
Reglerstufe. Bei einer Übersteuerung darf der Regler abweichen. Fehlt
eine Zuordnung, bleibt das betreffende Feld leer. Die Abfrage sendet
keinen Stellbefehl und hebt keine Auftragssperre auf.

[Gültigkeit der Werte](DIAGNOSTICS.md#luftstufen-am-bedienteil)

### Zentralen Sollwert vergleichen

Wähle in Komfort bei **BDE-Solltemperatur in Komfort** 20,5 oder 21,0 °C.
Die [Voraussetzungen der P2-Bedienung](#bedienteil-der-p2) gelten auch
für Automationen. Die Einzelraumthermostate und ihre Zeitpläne bleiben
eigenständig.

**Solltemperatur** zeigt die regelmäßige Meldung der Anlage. In den
Attributen dieses Sensors steht bei frischer Direktantwort des Bedienteils
zusätzlich der zuletzt zurückgelesene Sollwert in °C. Der Vergleich ist
auch ohne Bedienrecht sichtbar. Das verfügbare Zahlenfeld zeigt dieselben
Angaben. Die Antworten können sich während eines Wechsels unterscheiden.
Spätestens 30 Sekunden nach der Direktantwort verschwindet der Vergleich.

Beispiel für einen Wechsel von 21,0 auf 20,5 °C. Meldet das BDE schon
20,5 °C zurück, während die reguläre Meldung noch 21,0 °C enthält, zeigt
HA weiterhin 21,0 °C und **Werte weichen ab**. Entscheidend für einen
Auftrag ist der **BDE-Auftragsstatus**. Bei einer Gegenbedienung folgt
die Anzeige den neuen Meldungen der Anlage. HA sendet keinen Gegenbefehl.

### Betriebsart am BDE vergleichen

Wähle unter **Entwicklerwerkzeuge → Aktionen** die Aktion
**Betriebsart am BDE lesen** (`proxon_hesp.read_bde_mode`) und den
P2-Eintrag. Du brauchst die freigegebene Betriebsart und das Bedienrecht
für deren Auswahl. Die Aktion fragt das BDE einmal ab. Sie wechselt keine
Betriebsart und verändert keine Freigabe.

In der Antwort ist `mode` die regulär gemeldete Betriebsart aus `020A`.
`raw_0191` enthält den direkt gelesenen Code als Dezimalzahl. Nur für
Komfort und Eco Winter ist die Bedeutung der direkten Antwort bereits
belegt. Für andere Codes bleibt `readback_mode` leer. Eine abweichende
bekannte Betriebsart oder ein Wechsel während der Abfrage führt zum Abbruch.

### Zeit der Intensivlüftung anzeigen

Öffne auf der Referenz-P2 **Intensivlüftung aktiv → Attribute**. Ab
0.19.2 siehst du hier auch ohne Schaltfreigabe die verfügbaren Zeitwerte
und die Luftstufen. Dieselben Werte findest du am Schalter
**BDE-Intensivlüftung**, solange er verfügbar ist.

- **Angeforderte Stufe** und **Reglerstufe** erscheinen gemeinsam, wenn
  beide frisch vorliegen. Beim Einschalten kann die P2 bereits 4 anfordern,
  während der Regler noch 3 meldet. Beim Ausschalten kann erst die
  Anforderung auf 3 zurückgehen. Für den Erfolg des HA-Auftrags zählt der
  [BDE-Auftragsstatus](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung).
- Die **zuletzt zurückgelesene Vorwahl** erscheint nur bei einer frischen
  Antwort. Die **Dauer beim bestätigten Start** gilt für den laufenden
  Vorgang, auch wenn am BDE eine andere Vorwahl erscheint.
  Bei unbekannter Restzeit fehlt die Minutenangabe. Bei Aus bedeutet 0
  lediglich, dass gerade keine Intensivlüftung gemeldet wird.
- **Schaltgrenze im aktuellen Betrieb** zeigt am Sensor beispielsweise an,
  dass der Verdichter läuft. 21 °C Soll und Verdichterstillstand beschreiben
  den bisher erprobten Schaltvorgang. Verändere dafür keine Heizeinstellung.
  Fehlt der Hinweis, prüft HA beim Auftrag weiterhin Rechte, Zeitfenster,
  Vorwahl und Rückmeldungen.

Mit **Vorwahl der Intensivlüftung am BDE lesen**
(`proxon_hesp.read_bde_boost_preset`) kannst du die gespeicherte
Dauer in Komfort einmal abrufen, auch bei laufendem Verdichter.
Wähle den P2-Eintrag. Der Schalter muss freigegeben sein und du musst
ihn bedienen dürfen. Erforderlich ist eine stabile Anforderung von 3
bei ausgeschalteter oder 4 bei eingeschalteter Intensivlüftung.
`raw_0195` ist der direkte Code. Bei 30 liefert die Aktion die bestätigte
Dauer in `preset_readback_minutes`. Ein anderer möglicher Menüwert wie 35
erscheint nur in `unconfirmed_preset_code`. Laufzeit und Vorwahl bleiben
unverändert. Beide Leseaktionen nutzen die geschützten BDE-Zeitfenster.
Fehlt ein sicheres Fenster, endet der Auftrag ohne Ergebnis.

Die Einstellung **Intensivlüftung und Vorwahl (Komfort)** verwendet das
bisherige Bedienrecht. Stelle die Dauer am BDE auf 30 bis 120 Minuten
in Fünferschritten ein. Für den HA-Schalter sind bisher nur 30 Minuten
belegt. Ein **unbestätigter BDE-Code für die Vorwahl** passt ins
Menüraster, ist aber keine bestätigte Minutenangabe. Der Code löst weder
einen Start noch eine Änderung der Dauer aus. Das Zahlenfeld für die
Vorwahl bleibt bis zum [Gerätenachweis](P2_CONTROL_QUALIFICATION.md#dauer-und-restzeit)
in HA gesperrt und wird nicht angelegt.

Am P2-Referenzgerät lassen sich unter **Entitäten** die beiden zunächst
deaktivierten Sensoren **Intensivlüftung · Zeitstatus** und
**Intensivlüftung · Restzeit (Schätzung)** einschalten. Das erteilt keine
Bedienfreigabe. Die Minuten erscheinen nur, wenn HA den Start selbst
bestätigt hat und die Vorwahl von 30 Minuten kennt. Bei einem Start am BDE
oder nach einem Neustart kann der Zeitstatus daher **Aktiv · Restzeit
unbekannt** anzeigen. Die zuletzt gelesene Vorwahl erscheint für höchstens
30 Sekunden als Attribut des Zeitstatus. Die Vorwahl beim bestätigten
Start bleibt während der Schätzung getrennt sichtbar. Zum Prüfen eines
längeren Laufs nach dem Ende den [Laufbericht](DIAGNOSTICS.md#letzten-lauf-der-intensivlüftung-vergleichen)
im Diagnoseexport verwenden. Die Schätzung ist bislang offline geprüft.
[Zeitstatus und Grenzen](DIAGNOSTICS.md#zeitstatus-und-sollwert)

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

Am T300-Gerät bei aktivierten zusätzlichen Messwerten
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

Vor dem Update die [Aufnahmen, Journale und den Verlauf sichern und prüfen](CONTROL_UPGRADE.md).
HESP-Mitschnitte liegen im Arbeitsspeicher und gehen beim Neustart verloren.
T300-Aufnahmedateien bleiben erhalten. Installiere das Marketplace-Update
unter **Einstellungen → Updates** und starte Home Assistant neu. Behalte den vorhandenen Integrationseintrag,
damit Namen und Aktivierungseinstellungen erhalten bleiben. Adresse, Port und
Name kannst du über **Neu konfigurieren** ändern. Vor dem Anschlusswechsel
[P2-Aufnahmen exportieren](CONTROL_UPGRADE.md#p2-aufnahmen-beim-neuladen).
Die Bestätigung im Dialog ersetzt keine Sicherung.

**Wechsel von 0.24.0 auf 1.0.0rc1.** Behalte die vorhandenen
Geräteeinträge und prüfe die bisherige Auswahl der Bedienrechte und
Uhrprüfungen. Auch beim [Rückweg auf 0.24.0](CONTROL_UPGRADE.md#wechsel-zwischen-0240-und-100rc1)
bleiben die neuesten Auftragsdaten maßgeblich.

**Beim Wechsel von 0.19.0 auf 0.19.1** bleiben die bisherigen Aufrufe der
[passiven Empfangsdiagnose](DIAGNOSTICS.md#empfangszeiten-der-p2) gültig.
Die beiden neuen Messungen sind optional. Für den
[Rückweg auf 0.19.0](CONTROL_UPGRADE.md#zurück-auf-0190) die neuen Felder
entfernen. Nach jedem Wechsel geöffnete Dashboards vollständig neu laden.

**Beim Wechsel von 0.18.1 auf 0.19.x** bleiben die Freigaben
der sieben T300-Einstellungen erhalten. Die frühere D06-Minutenaktion
entfällt. Prüfe Automationen, die diese Aktion oder einen P2-Betriebsartwechsel
aufrufen. Beim [Rückweg zu 0.18.1](CONTROL_UPGRADE.md#rückweg-vorbereiten)
können alte Freigaben für beide Aktionen wieder wirken. Die ältere Version
kennt die neuen P2-Auftragssperren noch nicht.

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

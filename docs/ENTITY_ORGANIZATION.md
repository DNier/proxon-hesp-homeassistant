# Entitäten am Hauptgerät

Home Assistant ordnet die Werte auf der Geräteseite nach ihrem Verwendungszweck.
In den Entitätseinstellungen kannst du zusätzliche Anzeigen für deine Anlage
aktivieren.

| Kategorie | Entitäten | Bei Neueinrichtung |
|---|---|---|
| Gerätewerte | Betriebsart, angeforderte Luftstufe, Raum- und Solltemperatur, Zu-/Ab-/Fort-/Frischlufttemperatur, Verdichter läuft, Bypass und Intensivlüftung | Aktiviert |
| Diagnose | Filterrestlaufzeit, Betriebsstunden, Aufnahmestatus, Ereignisaufnahmestatus und Aufnahmeaktionen | Aktiviert |
| Optionale Diagnose | Interne Temperaturen, Drehzahlen, Verdichter-Stellgröße, Gerätezeit und -datum, Regler-Luftstufe, Lüfterkennlinien und -ansteuerung, Leistungsgrenzen sowie konfigurierte Kühl- und Wärmepumpen-Schwellen | Deaktiviert |
| Optionale Diagnose | BDE-Betriebsanzeige, Obere grüne BDE-LED, MV-Heizen/Kühlen, MV-Abtau, [Statusbits als Rohwerte](EXPERIMENTAL.md), Rohwerte, Gateway-Verbindung und letzter gültiger Empfang | Deaktiviert |
| Optionale Diagnose | [Frischluftabweichung](GETTING_STARTED.md#frischluftabweichung) mit externem Außenfühler | Deaktiviert |
| Optionale Anzeige | [Rückwärmzahl (Schätzung)](GETTING_STARTED.md#optionale-rückwärmzahl) am P2-Referenzgerät | Deaktiviert |
| Optionale Anzeige | [Gespeicherte Eco-Auswahl und Luftstufenvergleich](GETTING_STARTED.md#luftstufen-vergleichen) am P2-Referenzgerät | Deaktiviert |
| Optionale Anzeige | [Intensivlüftung · Zeitstatus und Restzeit (Schätzung)](GETTING_STARTED.md#zeit-der-intensivlüftung-anzeigen) am P2-Referenzgerät | Deaktiviert |
| Diagnose | [Abweichung der Geräteuhr und letzte Uhrprüfung](CLOCK_SYNC.md#letzte-uhrprüfung) | Beide deaktiviert |
| Konfiguration | Schaltfläche **Gerätezeit abgleichen** | Entität deaktiviert |
| Konfiguration | Schalter **Sommer-/Winterzeit automatisch abgleichen** | Entität aktiviert, Schalter aus |
| Konfiguration | Schalter **Uhr nach Wiederverbindung abgleichen** | Entität standardmäßig deaktiviert, Schalter aus, nur mit ausgewählter P2-Referenz verfügbar |

**Verdichter läuft** erhält seine Drehzahldaten auch bei deaktivierter
Drehzahlanzeige. **Ereignisaufnahme** zeigt den Aufnahmestatus an. Die
[automatische Aufzeichnung](DIAGNOSTICS.md#automatische-ereignisaufnahmen)
aktivierst du bei Bedarf am Integrationseintrag.
Die [BDE-Betriebsanzeige (Englisch)](BDE_DISPLAY_EVIDENCE.md)
und die Ventilanzeigen stehen nur in den jeweils dokumentierten Situationen zur
Verfügung. [Gerätezeit abgleichen](CLOCK_SYNC.md) erklärt, wann die Schaltfläche
und der Schalter die Uhr korrigieren.

Der HA-Gerätebereich verwendet feste Kategorien. Für eigene Gruppen kannst du
ein Dashboard anlegen. [Optionale Heizräume](ROOMS.md) erscheinen als virtuelle
Geräte.

## Anzeige und Bedienung am P2-Referenzgerät

Bei der Einrichtung sind alle fünf Bedienrechte ausgeschaltet.
Für die Anzeigen brauchst du kein Bedienrecht. Auch die Auswahl
**BDE-Anzeige für P2-Referenzgerät** allein erteilt keines der fünf
BDE-Rechte. Sie kann jedoch einen bereits aktivierten manuellen
[Uhrabgleich](CLOCK_SYNC.md) wieder nutzbar machen.
Unter **BDE-Bedienung konfigurieren** kannst du die fünf Rechte einzeln
vergeben. Erst dann legt Home Assistant das jeweilige Bedienelement an.

| Anzeige ohne Bedienrecht | Zusätzliches Bedienelement | Umfang in 1.0.0rc2 |
|---|---|---|
| Betriebsart | BDE-Betriebsart | Komfort oder Eco Winter anzeigen. Der Wechsel bleibt [am BDE](DIAGNOSTICS.md#betriebsart-und-freigaben), bis der Erhalt der Freigaben geklärt ist. |
| Angeforderte Luftstufe | Angeforderte BDE-Stufe in Eco | In Eco Winter und Eco Sommer die festen Stufen 1 bis 4 wählen. Auto und Wochenplan bleiben am BDE. |
| Solltemperatur | BDE-Solltemperatur in Komfort | Zentralen Sollwert bei angeforderter Stufe 3 zwischen 20,5 und 21,0 °C ändern. |
| Intensivlüftung aktiv | BDE-Intensivlüftung | In Komfort ein- und ausschalten. Am BDE müssen bereits 30 Minuten eingestellt sein. Die Vorwahl änderst du am BDE. |
| Wärmeelementfreigabe an der Betriebsart | BDE-Wärmeelemente freigeben | In Komfort bei Stufe 3, 21 °C, ausgeschalteter Intensivlüftung und erlaubter Kühlung die zentrale Freigabe ändern. Die tatsächliche Heizleistung bleibt offen. |

Die [Bedienung aus Home Assistant](GETTING_STARTED.md#bedienteil-der-p2)
ist experimentell und bislang offline geprüft. Die Bedienelemente können
auch mit erteiltem Recht **Nicht verfügbar** anzeigen, etwa bei laufendem
Verdichter. Die empfangenen Gerätewerte bleiben davon unabhängig.

Die **Gespeicherte Eco-Auswahl** braucht eine aktuelle Bestätigung vom BDE.
Die Anforderung und die vom Regler gemeldete Stufe können voneinander
abweichen. Der **Luftstufenvergleich** löst keine Korrektur aus.
Bei einem Start am BDE oder nach einem Neustart kann die Intensivlüftung
aktiv und die [Restzeit unbekannt](DIAGNOSTICS.md#zeitstatus-und-sollwert)
sein. Die grüne LED allein belegt keine Aktivität der Wärmeelemente.

Entfernst du unter **BDE-Bedienung konfigurieren** das Häkchen einer
Funktion und speicherst, wird das zugehörige Bedienelement unverfügbar.
Nach dem Neuladen kann sein Zustand in HA ganz fehlen.
Bei erneuter Freigabe bleiben die Entitäts-ID und ein eigener Name erhalten.
Der Diagnosesensor [BDE-Auftragsstatus](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung)
erscheint mit der ersten Freigabe oder bei einem ungeklärten Auftrag und
bleibt nach dem Widerruf lesbar. Er zeigt das Auftragsergebnis. Den aktuellen
Zustand liest du an den Gerätewerten ab. Für den [Uhrabgleich](CLOCK_SYNC.md)
und die [eigenen Aktionen der Integration](CONTROL_DIAGNOSTICS.md#welche-aktionen-greifen-auf-das-gerät-zu)
gelten gesonderte Voraussetzungen.

## Anzeigen und Rechte am T300-Speicher

Die T300 mit Software 0038 startet mit Standardwerten.
**Zusätzliche Messwerte** aktiviert den erweiterten Leseplan. Auch wenn
HA einen eingestellten Wert lesen kann, erfordert die Bedienung eine
eigene Freigabe und am Speicher die Schreibfreigabe F17.
Im erweiterten Leseplan fehlt eine laufende F17-Anzeige. Die Integration prüft
die Freigabe vor einer Änderung direkt am Gerät.

| Anzeige | Was du daraus ablesen kannst |
|---|---|
| Speicher unten und Mitte, vier interne Temperaturen, Lüfterwert, Software | [Messwerte und Geräteinformationen](T300.md#bedeutung-und-grenzen) aus den gelesenen Registern |
| Verdichter, Heizstab, Lüfter, Abtauung und Zusatzpumpe | Gemeldete Relaiszustände. Der Einschaltzustand allein belegt keine tatsächlich abgegebene Wärmemenge. |
| Warmwasser-Soll, Betrieb und BOOST | Eingestellte Werte. Ein gesetztes BOOST-Kennzeichen belegt keinen abgeschlossenen Heizlauf. |
| Mit **Zusätzliche Messwerte** | Heizstab-Soll, Display-Standby, Legionellenfunktion und PV-Vorrang |
| Ende der Aufheizung | Optionale Schätzung aus den Messwerten |
| Einstellungen nach Lesepause | Optionaler [Vergleich](T300.md#einstellungen-nach-lesepause) im erweiterten Profil. Eine Abweichung löst keine Rückstellung aus. |
| Geräteuhr und Abweichung beim Vergleich | Optionale Ergebnisse der [letzten Uhrenprüfung](T300.md#t300-uhr-mit-home-assistant-vergleichen) im erweiterten Profil. Die Werte laufen zwischen zwei Prüfungen nicht mit. |

Mit **Alle freigeben** wählst du ausschließlich die vier Schalter für
Betrieb, BOOST, Legionellenfunktion und PV-Vorrang sowie die drei Zahlenfelder
für Warmwasser-Soll, Heizstab-Soll und Display-Standby. Prüfe die Änderungen
im Bestätigungsschritt. Die Anzeige bleibt jeweils eine eigene Entität.
Für Heizstab-Soll und Display-Standby sind die [Grenzen am Gerät](T300_CONTROL_QUALIFICATION.md)
noch zu prüfen. Die Geräteuhr gehört zu keiner Sammelauswahl.

### Alte Bedienprofile

| Bisherige Einstellung | Verhalten nach dem Update |
|---|---|
| Basis mit bestehendem D04-Recht | Die alte Freigabe für die Legionellenfunktion lässt sich behalten oder entfernen. Neu vergeben lässt sie sich nur mit zusätzlichen Messwerten. |
| Erweitertes Profil für Menü B, D04 oder gemeinsame Bedienung | Die bisher wirksamen Rechte gelten weiter. Bei der Bearbeitung erscheint die entsprechende Einzelauswahl. Die Rückkehr zu den Standardwerten hebt die erweiterten Rechte auf. |
| Früherer Minutenversuch D06 | Die Schreibaktion entfällt auch bei gespeicherter Zustimmung. [Offene Altaufträge](CONTROL_DIAGNOSTICS.md) lassen sich lesend klären. |
| Alte Profilauswahl zusammen mit einer dazu unpassenden neueren Rechteauswahl | Nur bei eindeutig reparierbarer Kombination bietet HA die [Rückkehr zum reinen Lesen](CONTROL_UPGRADE.md) zur Bestätigung an. |

Die Option zur Wiederverbindung betrifft den Leser. Die gespeicherte
Lesesperre kannst du bei deaktiviertem Eintrag und unverändertem Profil
[gesondert zurücksetzen](T300.md#verhalten-bei-verbindungsfehlern). Ein offener Auftrag
bleibt dabei erhalten.

## Beobachtung, Aufnahme und Raumzuordnung

- Beim HESP-Eintrag legen Aufnahmedauer und automatische Ereignisse fest,
  welche empfangenen Daten HA speichert. Die vier Aufnahmeschaltflächen
  arbeiten lokal. Der Außenfühler dient dem Vergleich mit der Frischluft.
  Die Referenzauswahl beeinflusst zusätzlich die Uhrbedienung.
- Der [Empfangsvergleich](DIAGNOSTICS.md#empfangszeiten-der-p2)
  `get_p2_receive_timing` kann im Entwicklungsstand die lokale Wartezeit
  15 Sekunden lang prüfen (`observe_readiness`) oder 45 Sekunden lang
  zusätzlich die Zeitfenster für die Intensivlüftung vergleichen
  (`observe_boost_sequence`). Beides nutzt nur den laufenden Empfang.
- Beim [Heizraum](ROOMS.md) ordnest du Schalter und Leistungssensoren zu.
  Schwelle und Höchstalter bestimmen, wann HA eine elektrische Heizleistung
  erkennt. Thermostat, Temperatur und Feuchte sind Verweise auf vorhandene
  Entitäten. Die Integration bedient keine Raumthermostate.
- [Statusbits und Hex-Werte](EXPERIMENTAL.md) bleiben optionale Rohdiagnosen.
  Die Ereignisaufnahme kann Bit 28 unabhängig von ihrer Anzeige beobachten.
  Die [T300-Zähler ohne belegte Bedeutung](CONTROL_DIAGNOSTICS.md) liefern
  keine Verbrauchs- oder Wartungsanzeige.

Der [lokale Abgleich](../tests/test_control_inventory.py) vergleicht die
registrierten Entitäten einschließlich deaktivierter Anzeigen mit diesen
Funktionsgruppen. Er prüft die angebotenen Optionen, die Zuordnung der
T300-Bedienelemente zu ihren Lesewerten, die [Ablösung der Rohsensoren](DATA_POINTS.md#readable-telemetry-and-entity-migration-0150)
und das [Verzeichnis der HA-Aktionen](CONTROL_DIAGNOSTICS.md#welche-aktionen-greifen-auf-das-gerät-zu).
Dabei simuliert er die Geräte. Die Wirkung von Bedienbefehlen an der Anlage
bleibt Bestandteil der [Geräteabnahme](CONTROL_ACCEPTANCE.md).

## Bestehende Installationen

Behalte beim Update den vorhandenen Integrationseintrag. Bei den meisten
Entitäten bleiben IDs, eigene Namen und Aktivierung erhalten. Die
[Upgradehinweise](GETTING_STARTED.md#updates-und-bestehende-installationen)
beschreiben die Ausnahmen bei ersetzten Rohsensoren.

Prüfe vor dem Deaktivieren einer Entität, ob ein Dashboard, eine Automation
oder ein Verlauf sie verwendet. Bei den optionalen Hex-Diagnosesensoren für
`118000/01F8`, `118000/03B6`, `118007/0191`, `224000/0208` und
`224000/006C` erneuert auch unveränderter Empfang das Zeitstempelattribut.
Verwende für eine Zustandsbenachrichtigung den Wechsel des Hex-Werts.

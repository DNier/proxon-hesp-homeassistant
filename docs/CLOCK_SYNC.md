# Gerätezeit abgleichen

Zimmermann bestätigt für die angefragte P-Serie-Generation, dass Datum und Uhrzeit
nach vollständiger Spannungsunterbrechung zurückgesetzt werden. Sie sollen danach
kontrolliert und gegebenenfalls neu eingestellt werden. Das passt zu den
Beobachtungen an der Referenzanlage; eine falsche Uhrzeit kann die Auswahl des
Zeitprogramms beeinflussen. [Herstellerangaben und Geltungsbereich](MANUFACTURER_INFORMATION.md).
Die optionale Schaltfläche **Gerätezeit abgleichen** korrigiert den Kalender
anhand der in Home Assistant eingestellten Zeitzone.

Sie ändert weder direkt die Betriebsart noch sendet sie einen Luftstufenbefehl.
Die korrigierte Uhrzeit kann jedoch dazu führen, dass das bestehende Zeitprogramm
eine andere Luftstufe auswählt.

Der Zeitabgleich setzt die ausdrücklich bestätigte
[P2-Referenzkonfiguration](GETTING_STARTED.md#bedienteil-der-p2) voraus.
Die Auswahl ist eine Angabe des Nutzers. Sie ersetzt keine automatische
Prüfung der Hardware. Keines der vier BDE-Bedienrechte ist dafür nötig.
Nach einem Wechsel der Gateway-Adresse oder des Ports muss zuerst das
Referenzgerät erneut bestätigt werden. Beide Automatiken bleiben dabei aus.
Sie müssen auch nach dem Abwählen und erneuten Auswählen des Profils
einzeln freigegeben werden.
Ein laufender Zeitabgleich sperrt eine gleichzeitige Bedienung über die
vier P2-Entitäten. Während einer solchen Bedienung ist der Zeitabgleich
ebenfalls gesperrt. Dasselbe gilt während laufender manueller oder
ereignisgesteuerter Aufnahmen und bei ungeklärten Bedienaufträgen.
Für die T300 gilt ein eigener [lesender Vergleich](T300.md#t300-uhr-mit-home-assistant-vergleichen).

## Datum und Uhrzeit anzeigen

Auf der Geräteseite lassen sich die Diagnoseentitäten **Gerätedatum** und
**Geräteuhrzeit** getrennt aktivieren. Das Datum verwendet die bestätigte
Kalenderantwort `032E` und den HA-Gerätetyp Datum. Die Uhrzeit aus `0330`
zeigt `HH:MM:SS` als lokale Gerätezeit ohne Zeitzonenumrechnung. Ihre bisherige
Entitätsidentität bleibt erhalten; der Zusatz „experimentell“ entfällt.

Die kombinierte Entität **Gerätedatum und -uhrzeit (lokal)** bleibt für bestehende
Dashboards und Automationen unverändert. Wer nur die getrennte Anzeige benötigt,
kann sie deaktivieren. Neue Datumssensoren sind zunächst deaktiviert.
Fehlende, veraltete Daten und Verbindungsabbrüche ergeben „Nicht verfügbar“.
Die Anzeige bestätigt die Gerätewerte, nicht die Richtigkeit der eingestellten Uhr.

Der optionale Sensor **Abweichung der Geräteuhr** vergleicht die angezeigte
Kalenderminute beim Empfang mit der HA-Ortszeit. Bei +3 Minuten geht die
P2 vor, bei −3 Minuten nach. Bei einer doppelt vorkommenden oder übersprungenen
Ortsminute bleibt das Ergebnis offen. Den letzten eindeutigen Vergleich
mit UTC-Zeitstempel findest du in der Diagnose unter `clock.last_comparison`.
Bei einer ungültigen Kalendermeldung verschwindet die aktuelle Abweichung.

### Letzte Uhrprüfung

Auf der Geräteseite lässt sich zusätzlich
die Diagnose **Letzte Uhrprüfung** aktivieren. Sie wertet die ohnehin
empfangenen Kalenderdaten aus. Dazu braucht HA keine Erlaubnis zum
Stellen der Uhr. Beide Diagnosesensoren sind anfangs deaktiviert.

Meldet die P2 zum Beispiel über eine volle Minute immer 14:27 Uhr, zeigt
die Diagnose „Gerätezeit ist zu wenig vorgerückt“. Auch ein zu schneller
Sprung kann den Vergleich ungültig machen. In beiden Fällen wird die
aktuelle Abweichung nicht verfügbar. Beim letzten gültigen Vergleich
bleiben Gerätezeit, Differenz, Zeitzone und Prüfzeit erhalten. Auch der
manuelle Abgleich bleibt gesperrt, bis der Zeitverlauf wieder plausibel
ist. Nach einem Stillstand beginnt die Prüfung mit der ersten neuen
Geräteminute und wartet auf eine passende Folgemeldung.

Der Status beschreibt den letzten Prüfversuch und bleibt auch bei
Verbindungsverlust lesbar. Nach einem Neuladen beginnt die Beobachtung
erneut. Bei einer Zeitumstellung kann die Differenz der angezeigten
Minuten von der tatsächlich verstrichenen Zeit abweichen. Darauf weist
der Status gesondert hin. Die [Attribute der Uhrprüfung](DIAGNOSTICS.md#letzte-uhrprüfung)
haben bei der P2 und der T300 dieselbe Bedeutung.

## Verwendung

1. Datum, Uhrzeit und Zeitzone von Home Assistant prüfen.
2. Auf der PROXON-Geräteseite **Gerätezeit abgleichen** in den Entitätseinstellungen
   aktivieren. Die Schaltfläche ist zunächst deaktiviert und benötigt frische Kalenderdaten.
3. Einmal drücken und Datum/Uhrzeit am BDE kontrollieren.

Bei übereinstimmender Minute bleibt die Uhr unverändert. Ab 0.24.0
unterbleibt der manuelle Abgleich auch bei nur einer Minute Unterschied
(`minute_boundary`). Ein Ablesezeitpunkt nahe am Minutenwechsel kann
diese Differenz erklären. Bei einem Sprung von 01:59 auf 03:00 im Frühjahr
liegen tatsächlich nur 60 Sekunden zwischen beiden Minuten. Auch hier
bleibt die Uhr unverändert. Ein deutlich zurückliegendes Datum nach einem
Stromausfall lässt sich weiterhin manuell korrigieren, wenn die Abweichung
in Ortszeit und UTC eindeutig ist.

Liefert die P2 zusätzlich eine frische Sekundenanzeige über `0330`,
prüft HA, ob sie zur Kalenderminute `032E` passt. Die Prüfung berücksichtigt
den Abstand der Meldungen und einen Wechsel über Mitternacht. Bei
`clock_conflict` bleibt der letzte gültige Vergleich erhalten. Die aktuelle
Differenz entfällt. Erst eine neue stimmige Kalendermeldung ermöglicht
wieder einen Abgleich. Eine widersprüchliche Zeitangabe während der
Rücklesung verhindert die Bestätigung. Die Sekundenanzeige allein kann
einen Auftrag weder auslösen noch bestätigen.

Für eine Korrektur
sendet die Aktion ein Kalendertelegramm über die bestehende Verbindung
und wartet bis zu 20 Sekunden auf eine passende Kalenderantwort der Steuerung.
Ein ACK allein reicht nicht. Das Attribut `status` wird bei passender Antwort
`confirmed`; ohne erforderliche Korrektur lautet es `already_current`.
Die Folgeminute zählt erst nach dem entsprechenden Minutenwechsel in HA.
Der bereits vor dem Auftrag empfangene Wert zählt nie als Bestätigung.
Springt die HA-Uhr zwischen Übergabe und Rückmeldung oder sind bereits
20 Sekunden vergangen, bleibt der Auftrag auch bei passendem Wert unbestätigt.
Eine erfolgreiche Rücklesung belegt keine dauerhafte Speicherung.
Eine nur kurz passende Antwort genügt nicht, wenn danach auf derselben
Verbindung ein abweichender oder ungültiger Kalender empfangen wird, bevor
die Bestätigungsprüfung abgeschlossen ist. Die [Offline-Gegenproben](../tests/test_p2_clock_confirmation.py)
decken auch eine geteilte Antwort, einen zu frühen Minutenwechsel und
eine rückläufige Uhr ab. Ein später passender Wert allein hebt den
Widerspruch innerhalb dieser Prüfung nicht auf.

Gehen vor dem Senden neue Kalenderdaten ein, bricht HA den vorbereiteten
Auftrag ab. Bei einer schon gesendeten Korrektur wartet die Anzeige auf
die abschließende Prüfung. Deaktivierst du den auslösenden Schalter oder
die Schaltfläche währenddessen, bleibt die Änderung unbestätigt. Das gilt
auch nach sofortigem Wiedereinschalten. Eine automatische Wiederholung
bleibt gesperrt. [Prüfung der Bedienrechte](../tests/test_p2_clock_registry.py)

Die lokale Weiterentwicklung prüft zusätzlich den
[Eingang am Anschluss](../tests/test_p2_clock_unread.py), bevor der
HA-Empfänger neue Daten oder ein Verbindungsende gemeldet hat. Wartende
Daten oder ein unklarer Anschluss verhindern die Korrektur. Geschieht
das nach der Reservierung und vor der Übergabe, endet der Versuch
mit `aborted`. Nach einem Sendeversuch bleibt er bei unklarer Bestätigung
`unconfirmed`. Das gilt auch, wenn zwischenzeitlich ein passendes Echo
eingetroffen ist. Die Prüfung selbst entnimmt dem Anschluss keine Daten.

Unmittelbar vor der Übergabe prüft die Integration auch den auslösenden
Schalter oder Knopf in Home Assistant. Wenn du die Entität während der
Vorbereitung deaktivierst, bricht der Auftrag ab. Er bleibt abgebrochen,
wenn du sie sofort wieder aktivierst. Ein neuer manueller Abgleich über
den freigegebenen Knopf ist auch bei ausgeschalteter Automatik möglich.
Die [Tests zur Deaktivierung](../tests/test_p2_clock_registry.py) prüfen
das mit einer simulierten P2.

Die [lokalen Abbruchtests](../tests/test_p2_clock_connection.py) prüfen auch
die Verbindung, die BDE-Referenz und die Eintragskonfiguration nach dem
Echo. Ein zwischenzeitlicher Entzug der Referenz macht die Bestätigung
ungültig. Bei geordnetem Abbruch vor dem Senden kann HA die Reservierung
als `aborted` schließen. Wird der Aufruf während der abschließenden
Speicherung abgebrochen, zählt das tatsächlich gesicherte Ergebnis.
Ungeklärte Sendeversuche bleiben `unconfirmed`.

Vor einem erneuten Versuch am BDE prüfen, ob die Uhr schon stimmt.
Eine Antwort kann auch nach erfolgreicher Korrektur ausbleiben. Es gibt keine automatische
Wiederholung oder Warteschlange. Nach einem Sendeversuch gilt eine Sperrzeit von
30 Sekunden. Ein Verbindungsabbruch beendet die Bestätigungsprüfung.

Vor der Übergabe wird der Auftrag im HA-Konfigurationsverzeichnis unter
`proxon_hesp/clock-<Eintrags-ID>/latest.json` gesichert. Diese Datei mit
dem Eintrag sichern und gemeinsam wiederherstellen. Bei einem Fehler im
Journal oder einer geänderten Gerätezuordnung bleiben Schreibaktionen
gesperrt. Ein unbestätigter Versuch übersteht einen HA-Neustart.

Zwei neue, stimmige Kalenderwerte können die **manuelle Bedienung**
wieder freigeben. Der alte Versuch behält den Status `unconfirmed`.
Weicht die Uhr weiterhin ab, bleibt die **Automatik** gesperrt. In der
Diagnose steht dann `resolved_passively: true` und `automatic_paused: true`.
Das gilt auch bei einer weiteren Empfangspause oder am nächsten Tag.

Die Automatik wird erst wieder möglich, wenn zwei frische Meldungen jeweils
mit der angezeigten HA-Minute übereinstimmen oder ein neuer manueller
Abgleich bestätigt ist. Ein vor dem Senden abgebrochener manueller Auftrag
erhält die Sperre. Das Klären selbst löst keine Änderung aus. Für eine
spätere Korrektur braucht es einen neuen Anlass und eine neue Prüfung.
[Abbruch und Wiederanlauf](../tests/test_clock_journal_recovery.py)
Unmittelbar vor dem Entsperren prüft die Integration erneut das Alter beider
Messungen und den Verlauf der HA-Uhr. Bei einer Verzögerung von 30 Sekunden
seit der ersten Messung oder einem Zeitsprung wartet sie auf zwei neue Werte.

## Voraussetzungen für eine automatische Korrektur

Zwei getrennte Empfangsblöcke müssen gültige Kalenderwerte enthalten.
Mehrere Meldungen in einem Block zählen als eine Messung. Die angezeigte
Minute darf gleich bleiben oder innerhalb des gesamten Blocks einmal um
eine Minute vorlaufen. Bei einem Rücksprung oder einem größeren Sprung
verwirft die Integration den ganzen Block, selbst wenn der letzte Wert
wieder zur bisherigen Messung passt.
[Offline-Gegenproben](../tests/test_p2_clock_continuity.py)

Auch über mehrere Empfangsblöcke muss die Gerätezeit plausibel vorlaufen.
Zwei Minutenwechsel binnen höchstens 60 Sekunden widersprechen den
angezeigten Minuten. Dasselbe gilt, wenn fortlaufende Meldungen über
mindestens 60 Sekunden dieselbe Minute zeigen (`stalled_calendar`).
Version 0.19.1 berücksichtigt dabei auch Pausen
der Kalenderdaten bei fortlaufendem Empfang anderer Messwerte. Ab 30 Sekunden
Pause sind zwei neue Meldungen nötig. Die Prüfung auf Stillstand und zu
schnelle Minutenwechsel läuft auf derselben Verbindung weiter. Enthält
ein Empfangsblock die seit 60 Sekunden unveränderte Minute und danach die
neue Minute, scheidet der gesamte Block für die Korrektur aus.
Nach einem Stillstand muss die Uhr erst wieder vorlaufen. Für die
Automatik braucht es dann erneut zwei passende Empfangsblöcke.
[Prüfung über mehrere Minuten](../tests/test_p2_clock_rollovers.py)

Die P2-Prüfung grenzt mit jedem vergleichbaren Empfang weiter ein, wann
die angezeigte Minute begonnen haben kann. Dafür genügen zwei Zeitgrenzen
für die gesamte zusammenhängende Folge. Bei genau 120 Sekunden Abstand
müssen zwei Minuten vergangen sein, bei 180 Sekunden drei. Vier Wechsel
in 180 Sekunden schließen eine Korrektur auch dann aus, wenn jedes
benachbarte Paar für sich plausibel wirkt. Frühere Beobachtungen können
die Korrektur verhindern. Für ihre Freigabe zählen nur frische Messungen.
[Gegenproben an den Grenzen von 120 und 180 Sekunden](../tests/test_p2_clock_progress.py)

Maßgeblich ist bei der P2 der Zeitpunkt, zu dem Home Assistant den
Empfangsblock erhalten hat. Eine spätere Verarbeitung verlängert den
Messabstand nicht. Wurden mehrere Zustellungen zusammengefasst, ein
Kalendertelegramm auf mehrere Lesevorgänge verteilt oder alte Daten
verspätet verarbeitet, kann die Anzeige weiter einen Kalenderwert zeigen.
Für die Prüfung der Uhr zählt der Wert dann nicht (`uncertain_delivery`).
Ein schon vor der Korrektur begonnener Datensatz kann diese nicht bestätigen.
Liegen noch ungelesene Daten oder Teile einer Kalenderantwort vor,
unterbleibt die Entscheidung (`pending_input`). Auch ein bereits gemeldetes
Verbindungsende oder ein Lesefehler während der Sicherung verhindert
das Senden.
[Tests der Zustellung und Bestätigung](../tests/test_p2_clock_delivery.py)

Die Messungen müssen mindestens vier Sekunden auseinanderliegen und beide
jünger als 30 Sekunden sein. Ortszeit, verstrichene Zeit und Fortschritt der
Geräteuhr müssen zusammenpassen. Für die Korrektur müssen beide Messungen
eine Abweichung von mindestens zwei Minuten in derselben Richtung zeigen.
Eine Minute Unterschied kann allein durch den Ablesezeitpunkt entstehen.
Zeigen Gerät und HA Ortszeiten mit unterschiedlichem UTC-Versatz, bleibt
die Differenz der Anzeigen sichtbar. Die automatische Korrektur unterbleibt
(`offset_transition`). So liegen etwa bei der Umstellung im Frühjahr
zwischen 01:59 und 03:00 tatsächlich nur 60 Sekunden.
Ein solcher Vergleich hebt auch nach einem Neustart keine bestehende
Sperre auf. Dafür müssen zwei neue, stimmige Kalenderwerte vorliegen.
Zeitsprünge, eine instabile Verbindung oder widersprüchliche Daten verhindern
die Korrektur. Alle Auslöser teilen sich dieselbe Auftragssperre.

## Sommer-/Winterzeit automatisch abgleichen

Am PROXON-Hauptgerät steht unter **Konfiguration** der Schalter
**Sommer-/Winterzeit automatisch abgleichen**. Er ist standardmäßig aus und
speichert die Einstellung pro Anlage. Beim Einschalten vergleicht die Integration
einmalig die frisch empfangene Gerätezeit mit der lokalen HA-Zeit auf die Minute
genau. Bei eindeutiger Abweichung kann sie die Uhr sofort korrigieren.
Fehlen die beiden passenden Werte, bleibt der Schalter eingeschaltet und
der Erstabgleich entfällt.
Ein HA-Neustart oder eine Wiederverbindung löst keinen Erstabgleich aus.

Bei eingeschaltetem Schalter prüft die Integration um 04:15 Uhr in der
HA-Zeitzone. Ein einzelner Abgleich kommt infrage, wenn sich seit diesem
Zeitpunkt am Vortag die Sommerzeit und der UTC-Offset geändert haben und die
frische Gerätezeit um den erwarteten Betrag in der richtigen Richtung abweicht.
Die Toleranz beträgt zwei Minuten. Den Bestätigungsstatus zeigt die Integration
in der Diagnose sowie an der optionalen Schaltfläche **Gerätezeit abgleichen**.

Bei einer Unterbrechung zum Prüfzeitpunkt oder einem unbestätigten Abgleich
wartet die Integration auf die nächste Zeitumstellung. Für eine schon länger
abweichende Uhr kannst du den zuvor beschriebenen manuellen Abgleich nutzen.
Der Erstabgleich und die Zeitumstellung teilen sich einen Versuch pro
Ortsdatum, auch nach einem Neustart.

### Vorhandenen Blueprint verwenden

Der [Home-Assistant-Blueprint](../blueprints/automation/proxon_hesp/dst_clock_sync.yaml)
steht weiterhin zur Verfügung. Er benötigt die aktivierten Entitäten
**Gerätedatum und -uhrzeit (lokal)** und **Gerätezeit abgleichen** am selben
PROXON-Hauptgerät. Importiere die YAML-Datei unter **Einstellungen →
Automatisierungen & Szenen → Blueprints** und wähle beide Entitäten beim
Erstellen der Automation aus. Verwende je Anlage einen der beiden Wege.
Der aktualisierte Blueprint prüft `blueprint_ready` an der Schaltfläche.
Wenn die eingebaute Zeitumstellung aktiv ist oder das passende Messwertpaar
fehlt, überspringt er die Aktion. Zuvor importierte Kopien separat aktualisieren.

Auch bei älteren Importen prüft die Integration vor dem Senden selbst, ob
beide Kalenderwerte, der Zeitversatz und der Termin um 04:15 Uhr passen.
Diese Aufrufe teilen sich das Tageslimit mit dem eingebauten Abgleich.
Nach einem unbestätigten Versuch wartet auch die Vorlage auf die Freigabe
der Automatik. Der bisherige Status bleibt dabei sichtbar. Die aktualisierte
Vorlage prüft in diesem Fall zusätzlich `automatic_paused` an der Schaltfläche.
Die Schaltfläche behandelt nur
einen HA-Aufruf mit Benutzerkennung ohne übergeordneten Kontext als manuell.
Bei Automationen oder fehlender Zuordnung greifen die strengeren Prüfungen.
Eigene Automationen, die bisher zu anderen Zeiten `button.press` verwendet
haben, können so die Geräteuhr nicht mehr stellen. Ein direkt unter einem
Benutzerkonto aufgerufener Dienst kann denselben Kontext wie eine Bedienung
in der Oberfläche tragen. [Prüfung mit beiden Vorlagen](../tests/test_clock_button_automation.py)

## Uhr nach Wiederverbindung abgleichen

Der zweite Schalter ist unabhängig von der Zeitumstellung und zunächst aus.
Seine Entität ist bei der ersten Einrichtung und beim Wechsel von 0.18.1
standardmäßig deaktiviert. Zum Verwenden die Entität aktivieren und danach
den Schalter einschalten. Prüfe vor dem Aktivieren insbesondere vorhandene
Automationen, die alle Schalter einschalten.
Einschalten, Starten von HA und das Öffnen einer TCP-Verbindung lösen keine
Korrektur aus. Erst wenn nach dem Einschalten Empfang vorlag und anschließend
mindestens fünf Minuten lang keine unterstützten Daten ankamen, beginnt mit
dem ersten neuen Empfang eine Prüfung. Eine Pause allein bei den Kalenderwerten
reicht dafür nicht. Die Integration kann aus einer Empfangspause keinen
Stromausfall ableiten.

Für diese Prüfung stehen höchstens 90 Sekunden zur Verfügung. Beide Kalenderwerte
müssen nach der Pause über dieselbe Verbindung eintreffen. Wird die Verbindung
erneut unterbrochen, endet die Prüfung. Pro Pause gibt es höchstens einen Versuch.

Ein Abgleich nach einer Empfangspause belegt auch den automatischen
Versuch für den Erstabgleich, die Zeitumstellung und Aufrufe über den
Blueprint an diesem Ortsdatum. Das gilt auch bei fehlender Bestätigung
und nach einem Neustart. So führt ein Versuch um 04:14 Uhr nicht kurz
darauf zu einem zweiten um 04:15 Uhr. Bei älteren Einträgen ohne
Tageskennzeichen berücksichtigt HA das gespeicherte lokale Zieldatum
des Wiederanlaufs. Das bisherige Protokoll bleibt beim Lesen unverändert.

Diese Tagesgrenze gilt vorsorglich auch dann, wenn der Wiederanlauf
**vor** dem eigentlichen Zeitsprung stattfand. In diesem Fall die
angezeigte Gerätezeit nach dem Sprung prüfen. Nach Klärung eines
offenen Versuchs und Ablauf der Sperrzeit ist ein bewusster manueller
Abgleich weiterhin möglich. Eine erneute, unabhängig beobachtete
Empfangspause kann eine eigene Prüfung auslösen.

### Stand der Prüfung

Der [Offline-Vergleich](../tools/audit_p2_clock.py) fand in allen 313 teilweise
überlappenden passiven Exporten mindestens ein zeitlich stimmiges Paar. Bei
11.241 gültigen Kalendertelegrammen betrug der mittlere Abstand (Median)
4,9 Sekunden. In 310 längeren Ereignisaufnahmen gab es ebenfalls keine
fünfminütige Empfangspause. Die Aufnahmen belegen die Abstände im Normalbetrieb.
Die Schwellen von fünf Minuten und 90 Sekunden sind vorläufige Entscheidungen
für die Integration. Rückkehr nach einer Pause, Ausfälle, konkurrierende
Auslöser und der Neustart nach unbestätigtem Auftrag wurden bisher
[mit simuliertem Empfang](../tests/test_reconnect_clock.py) geprüft.
Der Vergleich mit der tatsächlichen BDE-Anzeige steht noch aus.

## Umfang und Grenzen

Korrigiert werden Jahr, Monat, Tag, Wochentag, Stunde und Minute, nicht die Sekunden.
Das ist kein sekundengenauer Zeitabgleich. HESP enthält hier keine Zeitzone;
die Aktion verwendet die lokale HA-Zeitzone einschließlich aktueller Sommerzeit.
Ab 0.15.0 entfallen die numerische Rohkalender-Entität und das rohe Uhrzeit-Duplikat.
Gerätedatum und Geräteuhrzeit bleiben als getrennte verständliche Sensoren
verfügbar; der optionale kombinierte lokale Zeitwert bleibt ebenfalls erhalten.
Interne Kalenderdaten und die Identität der Abgleichaktion ändern sich nicht.
[Ersatzsensoren und Aktivierung beim Update](DATA_POINTS.md#readable-telemetry-and-entity-migration-0150).

Der ursprüngliche manuelle Zeitabgleich wurde an einer LT-ZIM V1.6 / PTC 4× V1.2 / BDE Comfort über den
ursprünglichen PTC-zur-Steuerung-Abgriff am Display bestätigt. Andere Revisionen
sind nicht bestätigt. Die Korrektur verhindert keinen erneuten Zeitverlust nach
einer vollständigen Spannungsunterbrechung.

Bei ausgeschalteten Automatiken bleibt auch der Wiederanlauf passiv.
Keinen zweiten TCP-Mitschnitt gegen ein Gateway mit nur einem Client öffnen,
während die Integration verbunden ist. Empfangsmitschnitte enthalten ausschließlich
RX-Daten; gesendete Bytes und das letzte Ziel des Zeitabgleichs werden separat erfasst.

In der Diagnose bezeichnet `clock_bytes_attempted` die für einen
Kalendersendeversuch übergebenen Bytes, auch bei unklarem Ausgang der Übergabe.
`clock_bytes_confirmed` zählt nur die Bytes von Vorgängen mit passendem,
gültigem Kalenderrücklauf. Die Zähler gelten für die aktuelle Integrationslaufzeit;
sie sind keine dauerhafte Historie und keine Messung physischer Buszustellung.

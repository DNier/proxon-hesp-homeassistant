# T300 · Bedienrechte und Geräteuhr prüfen

**Ausgangsstand 0.18.1 · T300 mit Software 0038**

Der Entwicklungsstand für 0.23 ist offline geprüft. Die Abnahme am Gerät und
der vollständige Kalenderabgleich für 0.24 stehen aus.

## Offline-Stand zur Übernahme der Rechte

Der [Optionsdialog](../custom_components/proxon_hesp/t300_options.py)
zeigt direkt die sieben Einstellungen. **Zusätzliche Messwerte** erlaubt
auch eine rein lesende Nutzung. **Alle freigeben** füllt die Auswahl
einmalig. Vor einer Änderung zeigt HA die bisherigen und die künftigen
Rechte nebeneinander. Auch eine frühere D06-Minutenfreigabe erlaubt keine
Uhränderung mehr. Ein aktiver Mitschnitt sperrt den Wechsel. Eine gespeicherte
Lesesperre lässt sich nur bei deaktiviertem Eintrag gesondert zurücksetzen.

Die [Vergleichstests](../tests/test_t300_permissions.py) erfassen 63 Varianten
der bisherigen Optionen einschließlich fehlender Werte. Sie prüfen alle
128 Teilmengen der sieben Rechte bis zur Entscheidung über den Verbindungsaufbau.
Die [HA-Tests mit simuliertem Speicher](../tests/test_t300_individual_setup.py)
prüfen für jede einzelne Freigabe den Weg von der Entität über die Vorprüfung
bis zum Schreibversuch und zur Rücklesung. Für die anderen sechs Register darf
kein Schreibversuch das simulierte Gerät erreichen. Nach Entzug eines Rechts
aus allen sieben bleiben die übrigen sechs unter denselben Kennungen erhalten.
Ein wartender Auftrag und ein Auftrag kurz vor dem Versand werden beim
Entzug abgewiesen. Eine bereits gespeicherte offene Änderung bleibt gesperrt.

Bei älteren Profilen prüft die Integration vor dem Verbindungsaufbau auch
die gespeicherten Schalter, die das aktuelle Profil nicht verwendet. Ein
Text wie `"false"` anstelle des Wahrheitswerts `false` stoppt die Einrichtung.
Im [HA-Test mit einem offenen D06-Auftrag](../tests/test_t300_rollback_options.py)
bleibt das Journal auch nach dem Laden der gültigen Optionen bytegleich.
Die bisherige Auftragssperre gilt weiterhin. Eine [zwischenzeitlich gesetzte
Lesesperre](../tests/test_t300_control_setup.py) verhindert auch bei einem schon
vorbereiteten D04-Zugriff das Öffnen und Wiederverbinden.

Beim früheren D06-Einzelprofil prüfen die [Tests der Uhraktionen](../tests/test_t300_clock_action.py)
auch Änderungen an der Wiederverbindung, die Vergabe mit anschließendem
Entzug eines Rechts und die Reparatur eines Mischprofils. Der alte
Minutenauftrag bleibt offen. Der manuelle Abruf der Zählerwörter I47 bis
I56 bleibt sowohl über die HA-Aktion als auch am Leser gesperrt. Die
[Profilwechsel](../tests/test_t300_rollback_options.py) decken zusätzlich
den Weg über das Basisprofil ab. Für einen Rückweg auf 0.18.1 gilt der
[gesonderte Hinweis zur alten Zähleraktion](T300.md#rohwerte-der-möglichen-betriebszähler).

Ein [bereits geöffneter Dialog](../tests/test_t300_options_revision.py)
kann zwischenzeitlich geänderte Rechte auch dann nicht überschreiben,
wenn später wieder die ursprüngliche Auswahl erscheint. Für eine neue
Bestätigung muss der Nutzer den aktuellen Stand öffnen.

Ändert sich die Auswahl [während des Starts](../tests/test_t300_setup_permissions.py),
beendet HA die bisherige Verbindung. Vor dem Einrichten der Entitäten
versucht HA den Start nach der üblichen Wartezeit erneut. Sind die Entitäten
bereits eingerichtet, sperrt die Integration die bisherige Bedienung sofort
und lässt HA den Eintrag neu laden. Das gilt auch, wenn sich die Geräteadresse
zwischenzeitlich geändert hat und beim Abschluss des Starts wieder
übereinstimmt. Scheitert das Schließen der erweiterten Verbindung,
bleibt der Eintrag gesperrt. Beim Entzug und der erneuten Vergabe aller
Rechte bleiben ein offener Auftrag und seine Kennung erhalten.

Das gilt auch für eine [bestätigte Änderung während der Journalprüfung](../tests/test_t300_grant_transitions.py).
Der veraltete Start öffnet dann keine Verbindung. Beim nächsten Start
gilt die zuletzt bestätigte Auswahl. Auch nach dem Wechsel vom Basisprofil
zu „Alle freigeben“ bleiben es sieben Bedienrechte. Die Uhr ist davon
ausgenommen. Beim Wechsel zurück zum Basisprofil bleiben ungenutzte
Altfreigaben für D04 und D06 deaktiviert. Ein tatsächlicher Journalfehler
stoppt den erweiterten Leser weiterhin.

Ein HA-Auftrag benötigt bis zum Versand die zugehörige aktive Entität.
Wird sie deaktiviert, kann auch der interne Auftragsweg die Freigabe nicht
weiterverwenden. Eine nach dem Versand eintreffende Antwort wird weiterhin
ausgewertet.

Bei einer beabsichtigten Änderung sichert HA nach der Prüfung von Software
und F17 den zuletzt angezeigten Ausgangswert und den Wunschwert. Erst
danach liest HA den aktuellen Gerätewert im ohnehin vorgesehenen
Registerblock. Eine zwischenzeitliche Änderung hat so auch während des
Speicherns Vorrang. HA schließt den eigenen Eintrag als ungesendet
(`not_sent_preflight`), übernimmt den Gerätewert und bricht ab. Das gilt
auch, wenn der neue Wert zufällig dem Wunsch entspricht. Ein unverändert
angeforderter Wert wird ebenfalls geprüft und braucht keine Reservierung.

Wird die Bedienung während der Vorablesung entzogen, bricht HA auch bei
einem inzwischen geänderten Gerätewert ab. Im Test wechselte D03 von 10
auf 11. Die weiterhin aktive Anzeige übernahm 11 nach Abschluss des
ungesendeten Auftrags. Wechselt während der Sicherung der zuständige
Empfänger, erhält der neue Empfänger keinen Wert aus der alten Sitzung.

Für [alle sieben Einstellungen](../tests/test_t300_unsent_observation.py)
prüft der Simulator auch eine Unterbrechung beim Speichern des Abschlusses.
Hat der Speicher einen geänderten Wert gemeldet, zeigt der zuständige
Sensor ihn auch bei einem Speicherfehler an. Der Zeitstempel des letzten
vollständigen Lesezyklus bleibt erhalten. Ist der Auftrag noch offen,
bleibt die Bedienung gesperrt. Hat HA den Abschluss vor dem Abbruch
gesichert, bleibt dieser gültig. In beiden Fällen endet der Vorgang
ohne Stellbefehl.

Fehlt nach der Sicherung die gültige Vorablesung oder scheitert der
Abschluss des Eintrags, bleibt die Bedienung bis zum Abgleich gesperrt.
Bei einer [fehlgeschlagenen Vorablesung des Zielwerts](../tests/test_t300_invalid_preflight.py)
wird nur die betroffene Einstellung unverfügbar. Das gilt auch bei
mehreren betroffenen Feldern gleichzeitig. Erst eine gültige Rückmeldung
für das jeweilige Feld stellt die Anzeige wieder her. Eine offene
Schreibsperre bleibt davon unabhängig. So erscheint bei D04 ein ungültiges
H25-Wort wie `0002`, `8000` oder `FFFF` auch im alten Leseprofil nicht
als vermeintliches Aus. Eine Ablehnung vor der Zielabfrage lässt den
bisherigen Anzeigewert bestehen. Anzahl und Reihenfolge der Abfragen
bleiben gleich.

**Displayänderung vor dem Abgleich.** Für alle sieben Einzelrechte wurde
im HA-Simulator ein fehlendes Echo oder eine abweichende Rücklesung
nachgestellt. Zwischen regulärer Ablesung und ausdrücklichem Abgleich
wechselte der Wert erneut. Der [Lesesensor](../tests/test_t300_reconciliation_observation.py)
übernahm die frische Ablesung auch bei einem Widerspruch zur Eingabe.
Bei `FFFF` blieb genau dieser Wert unverfügbar. Die ursprüngliche
Bedienung blieb in beiden Fällen gesperrt. Je Abgleich wurden die
Softwarekennung und der Zielblock einmal gelesen. Erst ein erfolgreicher
ausdrücklicher Abgleich hob die Sperre auf. Das reine Leseprofil wartet
weiterhin auf seinen regulären Zyklus.

**Abbruch beim Speichern des Abgleichs.** Für alle sieben Einstellungen
prüfen [21 simulierte Fälle](../tests/test_t300_reconciliation_cancel.py),
was nach dem Abbruch des HA-Aufrufs gilt. Schließt die Speicherung noch
erfolgreich ab, übernimmt die laufende Sitzung den abgeglichenen Wert und
hebt die Sperre auf. Bei einem Speicherfehler bleibt der ursprüngliche
Auftrag offen. Eine bereits abgelöste Sitzung ändert den Zustand der neu
geladenen Integration nicht. Der Abbruch löst keine Wiederholung aus.

**Zeit bis zur Übergabe.** Alle sieben Einstellungen und die bisherigen
Einzelrechte haben eine zusätzliche lokale Grenze. Von der Rückkehr der
letzten Vorablesung bis zur letzten Prüfung am Anschluss müssen weniger
als 200 ms vergehen. Die Grenze entspricht zwei regulären Abständen
von 100 ms. Die bisherige Pause bleibt erhalten. Ab 200 ms entfällt der
Schreibversuch. Eine bereits gespeicherte Reservierung bleibt bis zum
ausdrücklichen Abgleich bestehen. Die gesamte Vorprüfung muss weiterhin
unter zwei Sekunden bleiben und der Auftrag jünger als 30 Sekunden sein.
Die [Grenztests](../tests/test_t300_d04_freshness.py) und die
[sieben Einzelrechte](../tests/test_t300_individual_setup.py) prüfen
auch den Fall, dass eine späte Antwort erst nach der Übergabe eintrifft.
Die lokale Zeitgrenze garantiert keinen Ankunftszeitpunkt am Speicher.

**Unterbrochene Übergabe.** Schließt der Anschluss vor der letzten
Freigabe, zählt HA keinen Schreibversuch. Die reservierte Änderung bleibt
bis zum ausdrücklichen Abgleich gesperrt. Die [Tests der Übergabe](../tests/test_t300_commands.py)
verlangen genau eine erfolgreiche Freigabe. Fehlt sie oder wird sie zweimal
angefordert, kann auch eine passende Antwort den Auftrag nicht bestätigen.
Nach Abschluss des Aufrufs ist die Freigabe verfallen.

**Änderung während der Wartezeit.** Wartet ein HA-Auftrag auf das Ende
einer laufenden Abfrage, zählt jede beobachtete Änderung seiner Einstellung.
Kehrt der Wert vor der nächsten Prüfung zum Ausgangswert zurück, verwirft
HA den Auftrag trotzdem. Das gilt auch bei einer zwischenzeitlich
ungültigen Rückmeldung. Wiederholte identische Werte und Änderungen
anderer Einstellungen lösen diesen Abbruch nicht aus.
Die [Simulationen für alle sieben Einstellungen](../tests/test_t300_panel_override.py)
prüfen auch die Fehlermeldung der Schalter und Zahlenfelder. Der wartende
Auftrag löst in diesem Fall keine weitere Abfrage oder Änderung aus.

### Änderungen in gemeinsamen Leseblöcken

Im erweiterten Bedienprofil liest die T300-Integration für Menü B, C, A
und D01 immer H0 bis H3 zusammen. D03 und D05 teilen H9 und H10.
D04 hat mit H25 eine eigene Abfrage. Für den laufenden Auftrag zählt
jeweils nur sein Zielregister. Die weiteren Werte desselben Blocks
aktualisieren die zugehörigen Anzeigen. Sie ersetzen keinen vollständigen
Messzyklus und schließen keinen anderen offenen Auftrag ab.

Auch beim [Abgleich eines offenen Auftrags nach einem Profilwechsel](../tests/test_t300_combined_commands.py)
zählt jeder vollständig empfangene Block. Liest die Integration etwa für
einen alten D01-Auftrag H0 bis H3, übernimmt sie eine inzwischen am
Display geänderte Warmwasser-Solltemperatur aus H0. Bei ungültigem H0
verwirft sie den alten Sollwert. Für die Bestätigung von D01 zählt nur
H3. Die Bedienrechte des neuen Profils bleiben unverändert. Unvollständige
Blöcke liefern keine neuen Werte.

Die [Tests mit gemeinsam gelesenen Werten](../tests/test_t300_panel_override.py)
prüfen alle 14 gerichteten Paare der beiden Blöcke. Eine Änderung oder ein
ungültiger Wert während der Vorprüfung oder beim Rücklesen verwirft nur
ältere Aufträge für die betroffene Einstellung. Das ergibt 56 simulierte
Fälle. Auch nach Ablauf der Vorprüfung erhält HA die mitgelesene Änderung.
Unveränderte Nachbarwerte lassen den wartenden Auftrag zu.

Die [Prüfung der Datenquelle](../tests/test_t300_inflight_permissions.py)
simuliert bei D03 eine neue Verbindung sowie den Verlust oder die
Erneuerung des Nachweises für Software 0038. Vor der Übergabe unterbleibt
der Schreibversuch. Nach der Übergabe bleibt das Ergebnis unbestätigt.
Eine bereits gesicherte Reservierung erfordert dann einen Abgleich am
selben Gerät. Die Simulation prüft sechs Zeitpunkte vom Warten auf die
Verbindung bis zur Rücklesung. Sie löst keine zusätzliche Geräteabfrage aus.

Bei einer abweichenden I81-Antwort bleibt die ursprüngliche Softwareprüfung
in der Diagnose erhalten. Die [aktuelle Versionsanzeige](../tests/test_t300_clock_firmware.py)
wartet auf eine erneute Bestätigung. Der [manuelle Zählerabruf](../tests/test_t300_clock_action.py)
verlangt denselben gültigen Nachweis vor dem Abruf, bei der Übergabe
und nach der Antwort. Ein unterbrochener Abruf ersetzt die frühere
erfolgreiche Messung nicht.

**Grenze bei gleichzeitiger Bedienung.** Im simulierten Ablauf las HA
für D03 zunächst 10 Minuten. Noch vor dem Senden wechselte der Wert am
nachgestellten Display auf 11. HA setzte 12 Minuten und las 12 zurück.
Damit blieb die Zwischenänderung unerkannt. Die getrennten Lese- und
Schreibvorgänge können eine Änderung in diesem kurzen Zeitfenster nicht
ausschließen. Eine abweichende Rücklesung sperrt weitere Aufträge.
Der Vergleich am Gerät steht aus.

In sieben Durchläufen wurde im HA-Dialog jeweils „Alle freigeben“ gewählt
und anschließend ein anderes Recht entzogen. Alle 42 Änderungen über die
verbleibenden Bedienelemente wurden am simulierten Speicher bestätigt.
In einem separaten Test mit der echten Modbus-Bibliothek und einem
[lokalen Testserver](../tools/check_t300_strict_port.py) war nur BOOST
freigegeben. Der Server erhielt genau einen Schreibbefehl an H1. Echo
und Rücklesung stimmten überein. Die übrigen sechs Anfragen wurden
bereits vor der Übertragung abgewiesen.

Die Diagnose nennt den gespeicherten Leseplan unter `read_strategy`, die
wirksamen Bedienrechte unter `controls.allowed_capabilities` und die dafür
zugelassenen Adressen unter `controls.runtime_proof.write_registers`.
Bei reinem Lesezugriff im erweiterten Profil entfällt der Abschnitt
`controls`. Die Kompatibilität der Aufnahmen bleibt erhalten. Der Wert
`combined` im Aufnahmejournal bezeichnet das verwendete Blockverfahren.
Für die Prüfung der tatsächlichen Rechte ist die HA-Diagnose maßgeblich.

### Sieben Rechte nach einem Neustart

Der [Neustarttest](../tools/check_t300_grants.py) verwendet Home Assistant
2026.12.0, die Modbus-Bibliothek der Integration und einen lokalen Simulator
für die T300 mit Software 0038. Jeder Start lädt denselben temporären
Konfigurationsordner in einem neuen Prozess. Der Simulator vergleicht alle
Anfragen mit dem erwarteten Register, Wert und Zeitpunkt im Ablauf.

| Gespeicherte Rechte | Starts | Bestätigte Änderungen |
|---|---:|---:|
| Erstinstallation und abschließender Entzug aller Rechte | 2 | 0 |
| Alle sieben | 1 | 16 |
| Jeweils ein einzelnes Recht | 7 | 20 |
| Alle freigeben, anschließend jeweils ein anderes Recht entziehen | 7 | 84 |

Bei allen sieben Rechten bildet der Simulator die [14 früher am Display
geprüften Änderungen](T300_WRITE_ACCEPTANCE.md#combined-controls-since-0172b16)
nach. Für den Heizstab prüft er dabei 43,0 → 44,0 → 43,0 °C und im Anschluss
den getrennten Versuch mit 43,0 → 43,1 → 43,0 °C.

Alle 120 simulierten Änderungen liefen über die HA-Schalter und Zahlenfelder.
Pro Schritt prüft der Test genau ein Schreibtelegramm, das Echo, die
Rücklesung sowie alle sieben Anzeigen und jedes freigegebene Bedienelement.
Alle Einstellungen kehrten zum Ausgangswert zurück.
Die Zuordnung von Eintrag, Gerät und Bedienelementen blieb erhalten. Bei
fehlenden Rechten, beim Speichern einer neuen Auswahl und beim Neustart
entstand kein Schreibtelegramm. Die Uhr blieb separat gesperrt.

Bei Einzelrechten prüft der Test zusätzlich die untere und obere Eingabegrenze
für B, D01 und D03. Die neun Eingaben unterhalb, oberhalb oder zwischen den
zulässigen Schritten wurden vor dem ersten Registerzugriff abgewiesen.
Der Simulator bestätigt die Eingaberegeln der Integration. Die Grenzen
für D01 und D03 am tatsächlichen Display bleiben offen.

### Abbruch zwischen Schreibversuch und Echo

Der zweite [Prüflauf](../tools/check_t300_grants.py) mit `--interruption`
verwendet fünf getrennte HA-Prozesse. Beim zweiten Start übernahm der
Simulator den einzigen BOOST-Befehl. Vor dem Echo beendete der Test den
sendenden Prozess. Nach dem Neustart zeigte die Lesung bereits BOOST Ein.
Der Auftrag blieb gesperrt, auch nach Entzug des Bedienrechts. Ein Versuch,
BOOST wieder auszuschalten, erreichte den Simulator nicht.

Erst der ausdrückliche Abgleich im Leseprofil mit der ursprünglichen
Auftragskennung und dem erwarteten Wert wertete den nächsten regulären
Lesezyklus aus. Das Journal enthält weiterhin den ursprünglichen Auftrag und
den späteren Abgleich unter derselben Kennung. Das fehlende Echo blieb als
solches erkennbar. Beim letzten Start war die Sperre aufgehoben. Seit dem
Prozessabbruch gab es keinen weiteren Schreibversuch auf der Verbindung.

Wird der wartende Leser entladen, endet sein Abgleich sofort mit einem
Fehler. Das gilt auch bei verweigertem Entladen oder beim Wechsel von
Rechten, Anschluss oder Geräte-ID. Eine spätere Antwort der neuen Sitzung
kann den alten Abgleich nicht beenden. [Gegenproben mit simulierten
Verbindungswechseln](../tests/test_t300_inflight_permissions.py) prüfen,
dass der offene Auftrag und die Sperrdatei unverändert bleiben.

Die beiden Aufrufe stehen im [Prüfablauf](../.github/workflows/tests.yml)
unter `t300-grants`. Beide verwenden ausschließlich eine temporäre
Konfiguration und einen lokalen Testserver.

### Mehrere Einträge für denselben Anschluss

Ein zweiter Eintrag mit demselben Host und Port sperrt alle sieben
Stellfunktionen. Auch deaktivierte oder entladene Einträge zählen.
Die Integration prüft die Zuordnung unmittelbar vor dem Senden erneut.
Bei einer Überschneidung bleibt der lesende Abgleich eines offenen
Auftrags im ursprünglichen Eintrag möglich. Die Korrektur der Zuordnung
löst keinen vorgemerkten Befehl aus.

Die [Offline-Tests](../tests/test_t300_endpoint_ownership.py) prüfen auch
einen Wechsel des Eintrags bei offener PV-Einstellung und den lesenden
Vergleich einer früheren Minutenkorrektur. Grenzen der Erkennung stehen
in der [Diagnose](DIAGNOSTICS.md#wenn-mehrere-einträge-dasselbe-gateway-verwenden).

### Adresse, Port oder Modbus-Geräte-ID ändern

Ein T300-Auftragsjournal gehört zum Eintrag und zu seiner ursprünglichen
Verbindung. Der Einrichtungsdialog prüft die vorgeschlagene Zuordnung
lokal vor einer Verbindungsprobe und unmittelbar vor dem Speichern.
Auch bei entzogenem Bedienrecht, deaktiviertem Eintrag oder bereits
abgeschlossenem Auftrag bleibt die Bindung bestehen. Fehlen Teile eines
vorhandenen Journals, bricht der Dialog ab. Journal und Markierung müssen
gemeinsam erhalten bleiben.

Bei einer früheren Fehlzuordnung lässt sich am selben Eintrag die
ursprüngliche Verbindung wiederherstellen. Ein offener Auftrag und ein
gespeicherter Stopp bleiben dabei erhalten. Solange noch kein Journal
angelegt wurde, müssen vor einem Wechsel alle Bedienrechte entzogen sein.
Am neuen Anschluss lassen sich die Rechte anschließend gezielt vergeben.

Die [Tests des Einrichtungsdialogs](../tests/test_t300_reconfigure.py)
prüfen diese Fälle mit simuliertem Speicher. Sie decken auch Änderungen
der Rechte und neu angelegte Journale während der Verbindungsprobe ab.
Die [Gegenprobe nach Entfernen eines Eintrags](../tests/test_endpoint_history.py)
prüft auch einen unbeantworteten PV-Auftrag. Ein anderer Eintrag darf am
selben Anschluss keinen BOOST auslösen. Bei unvollständiger Wiederherstellung
hilft die [Diagnose zur Anschlussbelegung](DIAGNOSTICS.md#wenn-der-frühere-eintrag-fehlt).

## Rückweg in einer Kopie

Vier getrennte HA-Testläufe mit derselben synthetischen Eintragskennung,
gespeicherten Optionen, Markierung und demselben Auftragsjournal ergaben
folgendes Verhalten. Der Test verwendete den lokalen Git-Tag `v0.18.1` und
den Entwicklungsstand. Der simulierte Speicher beantwortete die regulären
Lesungen. Für einen einzigen PV-Schreibversuch fehlte das Echo absichtlich.

| Start | Ausgewählte Rechte | Beobachtung |
|---|---|---|
| 0.18.1 · gemeinsames Profil | Sieben | Der unbestätigte PV-Auftrag sperrt alle Änderungen. |
| Entwicklungsstand | Im HA-Dialog nur BOOST gewählt und bestätigt | Der Auftrag bleibt offen. Der Zugriff auf BOOST ist weiterhin gesperrt. |
| Rückkehr zu 0.18.1 | Keine wirksamen Bedienrechte | Die alte Version lädt das erweiterte Leseprofil und prüft das Journal. |
| Erneuter Umstieg | Nur BOOST | Die gespeicherte Auswahl ist wieder wirksam. Die Sperre gilt weiter. |

Journal und Markierung blieben nach dem simulierten Fehler bytegleich.
Die Vorgangs-ID sowie die HA-IDs für Warmwasser-Sollwert, Heizstab-Sollwert
und PV-Vorrang blieben erhalten. Es gab keinen weiteren Schreibversuch.
Ein separater Test klärt den früheren PV-Auftrag lesend mit der passenden
Vorgangs-ID. Danach lässt sich ausschließlich BOOST bedienen.

Der [gemeinsame Wechseltest mit der P2](CONTROL_UPGRADE.md#reproduzierbarer-wechseltest)
prüft zusätzlich beide Leseprofile mit registrierten Geräten, einem Heizraum,
zwei Verläufen und Aufnahmen. Die eigene Installationssicherung bleibt separat
zu prüfen. Für widersprüchliche Rechte nach einer Profiländerung in 0.18.1
gibt es eine [bestätigungspflichtige Rückkehr zum Lesebetrieb](CONTROL_UPGRADE.md#rückweg-vorbereiten).

## Welche Rechte in 0.18.1 wirken

Für die Übernahme zählt, welche Freigaben das [aktive Profil (Englisch)](../custom_components/proxon_hesp/t300_connection.py)
tatsächlich nutzt. Gespeicherte Einzeloptionen können in einem anderen Profil ruhen.
„Einzelfreigaben“ war eine Menüauswahl, keine eigene Lesestrategie.

| Gespeicherte Lesestrategie | Regulärer Empfang | Erlaubte Änderungen in 0.18.1 |
|---|---|---|
| `standard` oder keine Angabe | 17 Einzelregister, bei D04 zusätzlich H25 | Standardmäßig keine. D04 und die D06-Minutenprüfung können einzeln oder zusammen freigegeben sein. |
| `esphome_reference_2026_5` | Sieben Blöcke | Keine, auch bei gespeicherten D04- oder D06-Freigaben |
| `esphome_reference_menu_b` | Sieben Blöcke | Nur Menü B |
| `esphome_reference_d04` | Sieben Blöcke | Nur D04 mit zugehöriger Freigabe |
| `esphome_reference_clock` | Sieben Blöcke | Nur D06-Minutenprüfung mit zugehöriger Freigabe |
| `esphome_reference_combined` | Sieben Blöcke | Genau die sieben Einstellungen unten, einschließlich D04 unabhängig von der Einzeloption. D06 bleibt gesperrt. |

Die [sieben Blöcke](T300.md#esphome-referenzprofil) umfassen 22 Wörter.
Beide Lesepläne laufen nominell alle 30 Sekunden. Vor einer Änderung prüft
Home Assistant (HA) Softwarekennung, geräteseitige Schreibfreigabe F17 (H39)
und Ausgangswert. HA stellt F17 nie selbst um. Die Wiederverbindung nach längeren
Ausfällen ist im gemeinsamen Profil aktiv, im erweiterten Leseprofil optional.
Die drei einzelnen Blockprofile stoppen nach drei aufeinanderfolgenden
fehlgeschlagenen Zyklen. [Verbindungsregeln](T300.md#längere-ausfälle)

## Sieben Einstellungen und bisherige Gerätebelege

| Menü / Register | Einstellung | Zulässige HA-Eingabe | Am Gerät über HA geprüft |
|---|---|---|---|
| A / H2 | Betriebsfreigabe | Ein oder Aus | Ein → Aus → Ein |
| B / H0 | Warmwasser-Solltemperatur | 20,0–55,0 °C, Schritt 0,1 °C | 50,0 → 50,1 → 50,0 °C |
| C / H1 | BOOST | Ein oder Aus | Aus → Ein → Aus |
| D01 / H3 | Heizstab-Solltemperatur | 20,0–70,0 °C vorläufig, Schritt 0,1 °C | 43,0 → 44,0 → 43,0 und 43,0 → 43,1 → 43,0 °C |
| D03 / H9 | Display-Standby | 1–300 ganze Minuten, Grenzen vorläufig | 10 → 11 → 10 Minuten |
| D04 / H25 | Legionellenfunktion | Ein oder Aus | Aus → Ein → Aus |
| D05 / H10 | PV-Vorrang | Ein oder Aus | Aus → Ein → Aus |

Im seit 0.17.2 stabilen [gemeinsamen Profil](T300.md#gemeinsames-bedienprofil) stimmten Echo,
Rücklesung und Display bei 14 Änderungen mit 0.17.2b16 und den zwei
zusätzlichen D01-Zehntelschritten mit 0.17.2rc1 überein. Das belegt die
Einstellungen. Tatsächlicher PV-Bezug, BOOST-Heizleistung und ein
abgeschlossener Hygienezyklus brauchen eigene Nachweise. Für [D04](T300.md#d04-bedienung)
fehlt der separate Gerätetest im Blockprofil mit nur diesem Schalter.

## 0.23 · Einzelne Rechte oder alle sieben

1. Altprofile unverändert laden. Erst beim Bearbeiten der Auswahl speichert
   HA die einzelnen Rechte unter `t300_control_settings` mit der Lesestrategie
   `esphome_reference_2026_5`. Alte Freigabeschalter sind dann inaktiv.
   Eine leere Liste bleibt lesend. Doppelte, unbekannte oder mit aktiven
   Altoptionen vermischte Einträge werden abgewiesen.
2. Der [bisherige Sammelzugriff](../tests/test_t300_combined_setup.py)
   erfordert weiterhin genau sieben Rechte. Für die neue Auswahl prüfen
   [Freigabeprüfung](../custom_components/proxon_hesp/t300_control_setup.py)
   und [Registerzugriff](../custom_components/proxon_hesp/t300_strict_port.py)
   die konkrete Teilmenge. Die [Kennungen](../tests/test_t300_combined_entities.py)
   von B und D04 bleiben ohne den Zusatz `_control`, die übrigen fünf behalten ihn.
3. D01- und D03-Grenzen am Display absichern. Jede neue oder wesentlich
   geänderte Bedienfunktion über HA am Referenzgerät hin und zurück prüfen.
   Pro Änderung höchstens einen Schreibversuch zulassen. Echo, Rücklesung
   und Display vergleichen. Während einer Aufnahme Änderungen sperren.
   Unbeteiligte Einstellungen müssen erhalten bleiben.

## 0.24 · Uhr getrennt freigeben

Die Uhr fehlt in beiden regulären Leseplänen. In den Blockprofilen bietet
`proxon_hesp.read_t300_clock` auf Abruf einen Vergleich mit HA und eine
Vorschau. Der [Blockabruf H200–H206](T300.md#t300-uhr-mit-home-assistant-vergleichen)
ist auf 0038 mit der HA-Aktion in 0.17.2b15 belegt. Bei einem Vergleich
mit dem Display stimmten Datum, Wochentag und Stunde überein. Die Stunde
stützt das 24-Stunden-Format. Die Minute in H201 wich um eine Minute ab.
Die Sichtprüfung war zeitlich nicht genau genug, um daraus einen festen
Versatz abzuleiten.

Zehn weitere manuelle Abrufe mit FC03 ab H200, Länge 7, erfassten vier
Minutenwechsel in H201 jeweils gegen Sekunde 55 der HA-Minute. Für diese
Wechsel fehlt ein zeitgleicher Blick auf das Display. Die Messreihe
belegt weder einen dauerhaften Versatz noch ein Verfahren zum Stellen
der Uhr. Die [optionalen Uhrprüfungen](T300.md#uhr-automatisch-prüfen)
nach Lesepause und bei Zeitumstellung sind am Gerät noch offen.

Der [Vergleich zweier manueller Ablesungen](T300.md#zwei-manuelle-zeitvergleiche)
ist [im HA-Teststand geprüft](../tests/test_t300_clock_pair.py). Abgedeckt
sind unter anderem Verbindungswechsel, Abbruch, Datumssprung, Schaltjahr
und die Zeitumstellung. Ein gesonderter Abruf, ein Zeitplan oder eine
Schreibfreigabe entstehen dadurch nicht.

Die frühere [Minutenprüfung (Englisch)](T300_WRITE_ACCEPTANCE.md#bounded-h201-minute-qualification)
ist stillgelegt. Die Aktion `proxon_hesp.qualify_t300_clock_minute` entfällt.
Ab 1.0.0rc2 erlaubt eine [neue manuelle Aktion](T300.md#t300-uhr-auf-ha-zeit-stellen)
im kombinierten Bedienprofil die Korrektur von Stunde und Minute nach HA-Ortszeit.
Datum und Wochentag müssen stimmen. Für H200 per FC06 und für H200 und H201
gemeinsam per FC16 steht der Gerätenachweis aus. Der allgemeine Schreibzugriff
auf Kalenderregister bleibt gesperrt.

Bei einem weiteren Displayvergleich stimmten zwei Ablesungen von D06 mit
H201 überein. Der sichtbare Wechsel lag zwischen der letzten Lesung der
alten und der ersten Lesung der nächsten Minute. Ein fester Versatz von
einer Minute zwischen Register und Display lässt sich daraus nicht ableiten. Alte Optionswerte haben keine Wirkung auf die Uhr.
Das bisherige D06-Einzelprofil bleibt bei sieben Leseblöcken ohne zusätzlichen
Zählerabruf. Im Basisprofil bleibt eine vorhandene D04-Berechtigung unabhängig
davon wirksam. Beim Rückweg zu 0.18.1 können unveränderte D06-Altoptionen
erneut wirksam werden. Frühere Automationen vor einem Rückwechsel prüfen.

Die [HA-Tests mit simuliertem Speicher](../tests/test_t300_clock_action.py)
prüfen den Neustart mit offenem Altauftrag und den Wechsel ins Leseprofil.
Beim Start und im regulären Leseplan entsteht keine Kalenderabfrage.
Ein offener Altauftrag sperrt auch ein später freigegebenes BOOST. Ein
manueller Uhrenvergleich lässt den Auftrag offen. Erst der ausdrückliche
Leseabgleich mit passender Vorgangs-ID löst die Sperre.
Die [Porttests](../tests/test_t300_clock_dispatch.py) prüfen die Sperre aller
sieben Kalenderregister auch bei einem früher gültigen Minutenwert.

Der [Abgleich eines alten D06-Auftrags](../tests/test_t300_calendar_integrity.py)
benötigt zwei gleiche, vollständige Kalendersätze. Im Basisprofil müssen
beide Reihen H200 bis H206 in der richtigen Reihenfolge enthalten. Im
Blockprofil müssen beide Blöcke bei H200 beginnen. An jedem Anfragebeginn
und -ende vergleicht die Integration die verstrichene HA-Zeit mit der
monotonen Laufzeit. Weichen die Zeitverläufe um mehr als eine Sekunde
voneinander ab, bleibt der Auftrag offen. Das gilt auch, wenn die HA-Uhr
vor der letzten Antwort wieder zurückspringt.

In 0.19.1 bleibt ein früherer Minutenauftrag offen,
wenn sich beim Leseabgleich die Verbindung oder der Nachweis der
Software 0038 ändert. Das gilt auch bei zwei identischen D06-Antworten.
Der strikte Anschluss führt dafür eine Verbindungsnummer und eine
Kennung für den Firmware-Nachweis. Der einfache SDK-Leser stellt diese
Merkmale nicht bereit. Dort bleiben die Prüfung der zuständigen Instanz,
die Abfrage von I81 und der doppelte Kalendervergleich maßgeblich.
[Tests für zwei Blöcke](../tests/test_t300_clock_action.py) und
[für Einzelregister](../tests/test_t300_clock_qualification.py) simulieren
den Wechsel auch während der letzten Antwort. Die Auftragsdatei bleibt
in diesen Fällen unverändert.

Die [Tests für das Basisprofil](../tests/test_t300_clock_native.py) prüfen
den lesenden Abgleich bei gesperrtem F17 und die Weiterverwendung der
bestehenden Verbindung.

### Fortschritt über mehrere manuelle Kalenderabrufe

Für die [beiden D06-Blöcke](../tests/test_t300_calendar_integrity.py)
und die [14 Einzelabrufe](../tests/test_t300_clock_native.py) prüft
die Integration auch die zeitliche Reihenfolge auf dem HA-Rechner.
Gleiche UTC-Zeitstempel sind zulässig. Springt die Uhr innerhalb eines
Abrufs oder zwischen zwei Abrufen zurück, verwirft die Prüfung den
Vergleich. Die Tests erfassen auch einen Rücksprung um 0,25 Sekunden,
der innerhalb der sonst zulässigen Abweichung von einer Sekunde liegt.
Eine wiederholte Ortszeit bei der Zeitumstellung ist davon unabhängig.
Ein offener Auftrag bleibt bei ungültigem Vergleich ungeklärt.

Zwei Ablesungen im Abstand von sechs Sekunden dürfen dieselbe Minute
zeigen. Wiederholt sich diese Situation, kann jedes einzelne Paar
plausibel wirken, obwohl die Anzeige bereits zu lange gleich bleibt.
Die [Prüfung des Verlaufs](../tests/test_t300_clock_progress.py)
berücksichtigt die Zeitspanne jedes D06-Abrufs.

- Liegen zwischen der ersten Antwort und dem Beginn eines weiteren Abrufs
  derselben Kalenderminute mindestens 60 Sekunden, lautet der Befund
  `stalled_calendar`.
- Für zwei aufeinanderfolgende Minutenwechsel müssen mehr als 60 Sekunden
  möglich sein. Maßgeblich sind der Beginn des letzten Abrufs vor dem
  ersten Wechsel und das Ende des Abrufs nach dem zweiten Wechsel.
  Andernfalls lautet der Befund `inconsistent_samples`.

Die Prüfung führt die möglichen Grenzen des Minutenbeginns über die
gesamte vergleichbare Folge mit. Drei Wechsel in 116 Sekunden scheiden
ebenso aus wie ein einziger in 120 Sekunden. Auch wenn eine Minute
zwischen den Abrufen fehlt, bleiben ältere Grenzen wirksam, sofern der
Sprung für sich zeitlich möglich ist. Die Tests variieren Sende- und
Antwortzeit getrennt. Bei drei Wechseln in genau 120 Sekunden kann
eine um 0,25 Sekunden spätere letzte Antwort den Unterschied ausmachen.

Die älteren Zeitgrenzen können ein Paar ausschließen. Sie ersetzen
keine der beiden frischen Ablesungen. Ein Wechsel der Verbindung, ein
erkannter Zeitsprung oder ein Neuladen trennt die Folgen. Die Prüfung
deckt auch den Jahreswechsel und eine feststehende Anzeige in beiden
Umstellungsrichtungen ab. Sie prüft die empfangenen Angaben, ohne daraus
eine Ursache für einen Stillstand abzuleiten.

### Kalender beim Jahreswechsel und gleichzeitiger Betrieb mit der P2

Der [Test für die sieben D06-Wörter](../tests/test_t300_calendar_readback.py)
kombiniert die sechs Kalenderfelder für Donnerstag, 31.12.2026 um 23:59 Uhr
und Freitag, 01.01.2027 um 00:01 Uhr. Jede Kombination wird mit beiden
Anzeigeformaten geprüft. Von den 128 simulierten Antworten passt nur die
vollständige Zielangabe im 24-Stunden-Format. Gleiche Stunden und Minuten
bei unverändertem Datum reichen nicht. Ein widersprüchlicher Wochentag
ersetzt die letzte verlässliche Anzeige nicht. Damit ist der Vergleich
geprüft. Wie die T300 einzelne Änderungen übernimmt, bleibt offen.

Im [gemeinsamen HA-Test](../tests/test_paired_clock_recovery.py) haben P2
und T300 getrennte simulierte Anschlüsse. Nach einer längeren Pause zeigt
die T300 um 07:30 Uhr zweimal 07:27 Uhr. Die P2 stimmt mit HA überein
und erhält keinen Stellbefehl. Im umgekehrten Fall wird nur die simulierte
P2 korrigiert. Treffen bei ihr Wiederverbindung und Sommerzeitprüfung
zusammen, erhält sie höchstens eine Korrektur. Ein erneuter Lesefehler
der T300 bricht ihre Beobachtung ab. Die beiden D06-Lesungen erfolgen
in diesem Test bei stabiler Rückkehr ausdrücklich über die HA-Aktion.
Die Rücklesung nach einem echten Stellversuch bleibt offen.

Die [Zeitprüfung](../tests/test_t300_clock_continuity.py) vergleicht den
Fortschritt der HA-Uhr mit der verstrichenen Zeit über alle gemessenen
Zeitpunkte. Mehr als eine Sekunde Unterschied zwischen den Abweichungen
zweier Zeitpunkte macht die Messreihe unbrauchbar. Das gilt auch, wenn
der Fehler bis zur zweiten Antwort wieder kleiner wird.

Bei der [Rückkehr nach einer Pause](../tests/test_t300_clock_return.py)
zählen der letzte Abschluss vor der Pause, jeder erfasste Fehlversuch,
Beginn und Ende der Blöcke auch in abgebrochenen Lesezyklen, die
vollständigen Rückkehrzyklen und die beiden D06-Abrufe. Scheitert
bereits der Verbindungsaufbau, zählt der Fehlerzeitpunkt. Für die
Zeitprüfung genügen der Ausgangspunkt, die letzte Beobachtung und die
Extremwerte der Abweichung. Ein Zeitsprung bleibt deshalb auch dann
erkennbar, wenn der zugehörige Fehler aus den letzten acht Einträgen
der Diagnose gefallen ist. Jede neue Pause wird getrennt geprüft.
Läuft ein Zeitstempel rückwärts, endet die
Beobachtung auch bei weniger als einer Sekunde Unterschied. Nur ein
vollständiger Lesezyklus erneuert die Frist. Eine vorübergehend
widersprüchliche Softwarekennung beendet die Rückkehrbeobachtung auch
vor der ersten D06-Ablesung.

Die [Diagnose zur letzten Uhrprüfung](../tests/test_t300_clock_observation.py)
unterscheidet den letzten Versuch vom letzten gültigen Anzeigenvergleich.
Auch die erste fehlgeschlagene Prüfung hat einen eigenen Status.
Bei verschiedenen UTC-Versätzen zeigt die Diagnose `offset_transition`.
Die Differenz in angezeigten Minuten allein belegt dann keine Gangabweichung.

**Vor einer späteren Freigabe zur Synchronisierung**

- Erst Stunde, Minute, Wochentag, Tag, Monat, Jahr und Anzeigeformat gegen
  D06 prüfen, auch bei einem natürlichen Minutenwechsel. [H206 (Englisch)](T300_REGISTER_INVENTORY.md#d06-clock-read-only-candidates)
  ist als Format vorgesehen. Sekunden und ein Sommerzeitregister sind unbelegt.
- Vor der manuellen HA-Korrektur Schreibverfahren und Umgang mit Teiländerungen
  klären. Vollständigen Kalender, Wochentag, unverändertes Format und
  Speicherung am Gerät prüfen. Tageswechsel, Zeitumstellung, unklare Ortszeit,
  Verbindungsabbruch und Neustart zuerst offline abdecken.
- Optionale Automatik bei Zeitumstellung und nach längerer Lesepause getrennt prüfen.
  Automatisch nur bei eindeutiger Abweichung aus frischen, übereinstimmenden
  Beobachtungen korrigieren. Manuelle und automatische Auslöser dürfen
  zusammen keine zweite Änderung auslösen.

### Rückkehr nach einer Lesepause

Bei der Auswertung vorhandener Diagnoseexporte zur Software 0038 ließen
sich drei lange Abstände zwischen vollständigen Lesezyklen nachweisen.
Jeder enthielt 21 fehlgeschlagene Zyklen. Gezählt wurde vom letzten
erfolgreichen Abschlussblock vor der Pause bis zum ersten danach.

| Ausgangsstand | Abstand in Sekunden | Nächster vollständiger Zyklus nach Rückkehr | Erfolgreiche Zyklen ab Rückkehr laut Zählern | Davon vollständig gespeicherte Messwertsätze |
|---|---:|---:|---:|---:|
| 0.17.2b12 | 5.648,308 | 30,670 s | 82 | 12 |
| 0.17.2b14 | 5.648,169 | 30,840 s | 107 | 13 |
| 0.17.4 | 5.650,993 | Zeitpunkt offen | 250 | 3 |

In den ersten beiden Fällen stimmten im zweiten Zyklus alle sieben
Einstellungen mit dem letzten vollständigen Zyklus vor der Pause überein.
Nur im ersten Fall sind auch für den ersten Zyklus nach Rückkehr alle
sieben Blöcke erhalten. Die Zähler belegen erfolgreiche Abfragen, aber
keine durchgehende Gleichheit der Werte. Die Zeitabstände allein belegen
weder einen Stromausfall noch den Gang der Geräteuhr.

Bei der Wiedergabe der gespeicherten Zeiten mit einer simulierten
Verbindungskennung erkannte die [Diagnose](T300.md#uhrenvergleich-nach-längerer-lesepause)
in den ersten beiden Fällen einen zweiten vollständigen Zyklus.
Für die dritte Pause fehlt dieser Zeitpunkt. In allen drei Fällen fehlt
ein Vergleich mit D06. Zwei vollständige Zyklen mit mindestens 30 Sekunden
Abstand sind ein vorläufiger Beobachtungspunkt. Der Vergleich ersetzt keine
Abnahme der Kalenderabfrage oder einer automatischen Korrektur.

Die [Tests](../tests/test_t300_clock_return.py) prüfen alle vorhandenen
Blockprofile mit einem simulierten Speicher. Eine Ablesung vor dem zweiten
Zyklus zählt nur zur allgemeinen manuellen Diagnose. Eine unterbrochene
Verbindung, Zeitfehler, eine falsche Wochentagsangabe oder eine verspätete
Antwort lassen das Ergebnis für diese Rückkehr offen. Der nächste
vollständige Zyklus bleibt beim bisherigen Umfang von sieben Blöcken.

## Rückweg vor beiden Migrationen

HA einschließlich Verlauf, Einträgen, Entitätsregister und Optionen sichern.
Laufende Aufnahmen vor dem Wechsel abschließen. [Diagnosejournale](T300.md#begrenzte-registerdiagnose)
bleiben nach Neustart erhalten, die Erfassung läuft nicht weiter.

Das [Schreibjournal (Englisch)](../custom_components/proxon_hesp/t300_write_guard.py)
mit Einträgen der Versionen 1 und 2, Erstellungsmarkierungen und Bindung an
Eintrag, Anschluss und Geräteadresse unverändert übernehmen. Fehlende oder
beschädigte Historie darf keine leere Ersatzdatei erzeugen. Einen Rückweg
mit offenen Aufträgen und D01-Zehntelwerten prüfen. 0.17.2b16 kann solche
Zehntelwerte auch nach einer Rückstellung nicht mehr laden.

Offene Aufträge sperren weitere Änderungen über Neustart und Profilwechsel
hinweg. Den [lesenden Abgleich](T300.md#offene-aufträge-im-leseprofil-klären)
mit Vorgangs-ID und aktueller Displayanzeige erhalten. Für die sieben
Einstellungen gilt `proxon_hesp.reconcile_t300_command`, für offene D06-Aufträge
`proxon_hesp.reconcile_t300_clock_minute` mit zwei vollständigen, passenden
Kalenderlesungen. Der Abgleich ersetzt kein fehlendes Echo. Keine automatische
Wiederholung oder Rückstellung. Das aktuelle Journal auch beim Rückweg
erhalten und nur dazu kompatible Versionen verwenden.
[Vorhandene Tests zu D06 (Englisch)](../tests/test_t300_clock_qualification.py)
und [zum Erhalt der Historie (Englisch)](../tests/test_t300_guard_continuity.py)

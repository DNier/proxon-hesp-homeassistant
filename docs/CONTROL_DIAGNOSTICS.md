# Bedienung und Rohdiagnosen unterscheiden

Der Entwicklungsstand trennt die Bedeutung eines Messwerts von der
technischen Beobachtung eines Telegramms. Eine gültige Prüfsumme allein
belegt weder eine Gerätefunktion noch eine Schreibfreigabe.

| Funktion | Anzeige oder Bedienweg | Verbleibende Grenze |
|---|---|---|
| P2 Statuswort `224000/0208` | [Drei optionale Rohwerte](EXPERIMENTAL.md) für Bit 8, 9 und 28 | Sichtbar ist der Bitzustand. Seine fachliche Bedeutung ist offen. |
| P2 Ereignisse | [Automatischer Mitschnitt](DIAGNOSTICS.md#automatische-ereignisaufnahmen) bei beiden Flanken von Bit 28 | Die Freigabe zur Aufzeichnung erfolgt separat. Die drei Diagnoseentitäten können deaktiviert bleiben. |
| P2 Ventile und PTC | [BDE-Abgleich](STATUS_EVIDENCE.md) für Ventile und Gegenbeispiele | Ein Ventilzustand ist kein Nachweis der Wärmeerzeugung. PTC-Wohnen bleibt ungeklärt. |
| P2 Lüftung und Betriebsart | [Anforderung, Regler und gespeicherte Auswahl](P2_CONTROL_QUALIFICATION.md#eco-auswahl-und-luftstufenvergleich) getrennt | Bei Auto, Übergängen und Übersteuerung nur gesicherte Beobachtungen ausgeben. |
| P2 Bedienung | [Fünf einzeln freigegebene Funktionen](P2_CONTROL_QUALIFICATION.md), Sperren und gesonderter Abgleich für Eco | Der Versuchsstatus bleibt bis zur Abnahme am Gerät sichtbar. Ein Wechsel ohne gesicherten Erhalt der Freigaben ist gesperrt. |
| T300 I47 bis I56 | [Einmalige Rohwortabfrage](T300.md) ausschließlich im vorgesehenen Leseprofil | Keine Entität, Einheit oder Berechnung aus diesen unbestätigten Zählern. |
| T300 I59 und I60 | [Beobachteter Übertrag](T300_REGISTER_MATRIX.md) im vollständigen Leseblock. Die Diagnose berechnet die Zeit aus beiden Wörtern. | Der Zweck bleibt offen. Daraus entsteht keine Anzeige für Energieverbrauch, Hygiene oder einen Wartungstermin. |
| T300 D06 | [Uhrenvergleich und manuelle Korrektur](T300.md#t300-uhr-auf-ha-zeit-stellen) | Das Schreiben der Stunde und die gemeinsame Änderung beider Werte sind am Gerät noch ungeprüft. Offene Aufträge erfordern den ausdrücklichen Leseabgleich. |

## Welche Aktionen greifen auf das Gerät zu?

Alle Namen in der Tabelle gehören zur Kategorie `proxon_hesp`. Die Tabelle
beschreibt die 18 eigenen Aktionen der Integration. Für die Bedienelemente
wie Schalter und Zahlenfelder gelten die separaten Freigaben der
[P2](BDE_CONTROLS_UI.md) und der [T300](T300.md#t300-bedienen-oder-prüfen).

| Aktion | Wirkung eines zulässigen Aufrufs |
|---|---|
| `mark_observation`, `start_event_capture` | Markierung oder Aufnahme für den laufenden P2-Empfang. Keine Geräteabfrage. |
| `get_p2_receive_timing` | Zeigt den bisherigen P2-Empfang. Optional misst `observe_readiness` 15 Sekunden lang die [lokale Wartezeit](DIAGNOSTICS.md#empfangszeiten-der-p2). `observe_boost_sequence` vergleicht 45 Sekunden lang zusätzlich die [Zeitfenster der Intensivlüftung](DIAGNOSTICS.md#vier-zeitfenster-für-die-intensivlüftung). Nur für Administratoren, ohne Geräteabfrage. |
| `read_bde_mode` | Vergleicht einmal die BDE-Antwort mit der Betriebsart im laufenden Empfang. Ändert weder Modus noch Freigaben. |
| `read_bde_boost_preset` | Liest in Komfort einmal die Vorwahl. Startet keine Lüftung und verändert keinen Timer. |
| `read_bde_eco_level` | Liest in Eco Winter oder Eco Sommer einmal die gespeicherte Wahl am BDE und zeigt Anforderung und Reglerstufe separat. Sendet keinen Stellbefehl und hebt keine Sperre auf. |
| `read_bde_permissions` | Fragt in Komfort beide Freigaben einmalig ab. Kann einen offenen Wärmeelementauftrag abgleichen. Sendet keinen Stellbefehl. |
| `set_bde_mode` | Prüft die Felder der Zielbetriebsart. Kann mit eigener Berechtigung die Wärmeelementfreigabe in Komfort ändern. Bei ungeklärtem Wechsel oder abweichender Kühlwahl entfällt der gesamte Auftrag. |
| `require_bde_result` | Prüft das Ergebnis des vorigen Bedienschritts im selben HA-Kontext. Sendet keinen neuen Auftrag. |
| `reconcile_bde_eco_level` | Ein angemeldeter Administrator vergleicht die am BDE abgelesene Feststufe mit dem laufenden Empfang. Bei Übereinstimmung kann HA den offenen Auftrag lokal abschließen. |
| `start_t300_acquisition` | Ohne Zusatzgruppen zeichnet HA den gewählten Leseplan auf. Nur im Basisprofil können [Zusatzgruppen](T300.md#begrenzte-registerdiagnose) weitere Leseabfragen auslösen. |
| `stop_t300_acquisition`, `read_t300_acquisition` | Beendet die Aufzeichnung oder liefert vorhandene Datensätze. Keine zusätzliche Geräteabfrage. |
| `read_t300_counter_words` | Liest I47 bis I56 einmalig am Gerät. Das Ergebnis enthält Rohwörter ohne bestätigte Einheit. |
| `read_t300_clock` | Liest den Gerätekalender. Auch ein Vergleich mit einer vorgegebenen Uhrzeit bleibt lesend. |
| `sync_t300_clock` | Ein Administrator kann nach ausdrücklicher Bestätigung Stunde und Minute auf HA-Ortszeit stellen. Datum und Wochentag müssen stimmen. [Voraussetzungen und Rücklesung](T300.md#t300-uhr-auf-ha-zeit-stellen) |
| `reconcile_t300_command` | Klärt einen offenen Auftrag mit der Vorgangs-ID und dem abgelesenen Wert. Im erweiterten Leseprofil wartet HA auf die reguläre Abfrage. Mit aktiver Bedienung können zusätzliche Leseabfragen erfolgen. |
| `reconcile_t300_clock_minute` | Liest zur Klärung eines offenen Uhrauftrags den vollständigen Kalender zweimal. Es erfolgt keine Rückstellung. |

Beim Wechsel von 0.18.1 die frühere Aktion `qualify_t300_clock_minute` aus
Automationen entfernen. Die beiden Aktionen zum Uhrenvergleich und zur
Klärung alter Aufträge ersetzen keinen Stellbefehl. Die Auswahl **Alle
freigeben** umfasst ausschließlich die sieben dokumentierten T300-Einstellungen.

## Nachweise für den Übergang

- [Bitprüfung mit HA](../tests/test_experimental_bits.py) bei aktivierten
  und deaktivierten Entitäten. Die internen Kennungen bleiben erhalten.
  Bei unveränderten Bits, einem Wechsel von Bit 8 oder 9 allein und
  fehlender Ausgangsmeldung wird kein Bit-28-Ereignis erzeugt.
- [Ereignisprüfung](../tests/test_event_capture.py) für Unterbrechungen,
  abgelaufene Ausgangswerte und das gemeinsame Aufnahmefenster. Bei einem
  aufgeteilten Telegramm zählt der Empfang des ersten Bytes.
- [T300-Rohwortabfrage](../tests/test_t300_clock_action.py) und
  [Zählerprüfung](../tests/test_t300_reference_counter.py) mit simulierten
  Antworten. Die Prüfung umfasst den Übertrag, unvollständige Zyklen
  und die Sperre veralteter Ergebnisse. Nach Verbindungsverlust oder
  Leserwechsel bleibt der letzte Rohdatensatz erhalten. Einen aktuellen
  Wert für I59/I60 gibt es erst wieder bei einem vollständigen Zyklus des
  zuständigen Lesers.
- [Versionswechsel in einer Kopie](CONTROL_UPGRADE.md) mit Prüfung auf
  getrennte Verläufe und verlorene oder zusätzliche Bedienrechte.

Der [Abgleich mit Home Assistant](../tests/test_control_inventory.py) vergleicht
die registrierten Aktionen mit dieser Tabelle und prüft Optionen, Entitäten
und Übersetzungen. Die [Gerätenachweise](CONTROL_ACCEPTANCE.md) gelten
jeweils für den dort beschriebenen Bedienweg.

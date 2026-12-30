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
Vor einem Update [die exportierten Dateien offline prüfen](CONTROL_UPGRADE.md#dateien-offline-prüfen).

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
Schaltfläche oder eine der beiden Uhr-Automatiken erhöht den Zähler. Auch die
Lese- und Stellbefehle einer freigegebenen BDE-Aktion zählen dazu. Für die
Bestätigung der Kalenderkorrektur ist `clock_sync_status` maßgeblich. Mögliche
Werte sind `idle`, `waiting`, `confirmed`, `already_current`, `aborted`,
`not_sent` und `unconfirmed`. `clock_sync_target` zeigt die lokale Zielzeit.
Unter `clock` stehen der letzte eindeutige Vergleich, der Prüfgrund und
mögliche Sperren. Bei `clock.last_check.source` kennzeichnet `scheduled_button`
einen Schaltflächenaufruf ohne direkten Benutzerkontext. Die Integration
prüft ihn wie eine geplante Zeitumstellung. Ein solcher Aufruf reicht allein
als Beleg für eine bestimmte Automation nicht aus.
`resolved_passively` bedeutet, dass der aktuelle Stand
nach einer unbestätigten Aktion wieder bekannt ist. Der ursprüngliche
Versuch bleibt unbestätigt.

`clock.automatic_paused` zeigt, ob das Journal weitere automatische
Uhrkorrekturen sperrt. Bei lesbarem Journal und abweichender Uhr kann
`resolved_passively` bereits aktiv sein, während `automatic_paused`
weiterhin gilt. Eine weitere Empfangspause löst dann keinen neuen Versuch
aus. Erst zwei frische Meldungen mit jeweils null Minuten Unterschied
oder eine bestätigte manuelle Korrektur lösen die Sperre. Bei
`journal_error` zuerst das Journal prüfen.
[Gerätezeit abgleichen](CLOCK_SYNC.md)

## Letzte Uhrprüfung

Die optionale Diagnose **Letzte Uhrprüfung** nennt das Ergebnis der
letzten Prüfung. Bei der P2 stammt es aus dem laufenden Empfang, bei
der T300 aus dem letzten manuellen Abruf oder einer aktivierten
[automatischen Uhrprüfung](T300.md#uhr-automatisch-prüfen). Bei einer Störung
bleiben die Daten des letzten gültigen Vergleichs getrennt lesbar.

| Attribut | Bedeutung |
|---|---|
| `last_attempt_utc` | Zeitpunkt der letzten Prüfung, auch wenn sie scheiterte |
| `last_comparison_utc` | Zeitpunkt des letzten gültigen Vergleichs |
| `last_device_local` | Damals angezeigte Gerätezeit mit Datum |
| `last_device_minus_ha_minutes` | Damalige Differenz der Anzeigen in Minuten. Positive Werte bedeuten, dass die Geräteanzeige vorauslag. |
| `assumed_timezone` | Damals verwendete Zeitzone von Home Assistant |

Vor dem ersten gültigen Vergleich sind die vier zugehörigen Angaben leer.
Nach dem Neuladen beginnt die Beobachtung neu. Im P2-Export enthält
`clock.last_observation` das Ergebnis und den Zeitpunkt der letzten
Kalenderprüfung. `clock.last_comparison` enthält den letzten verwendbaren
Vergleich. `clock.last_check` beschreibt die Prüfung einer möglichen
Uhrkorrektur. Eine abweichende Anzeige löst allein keinen Auftrag aus.

Bei der T300 enthält `read_diagnostics.reference.last_automatic_clock_check`
den Anlass (`reconnect` oder `dst`), das Ergebnis und den Zeitpunkt in UTC.
Bei einem vollständigen Paar stehen unter `pair` die beiden Ablesezeitpunkte
und gegebenenfalls die erwartete Zeitumstellung. Ein Unterschied von
einer Minute kann am Ablesezeitpunkt liegen. Ein zur Umstellung passender
Versatz allein belegt keine falsche Displayzeit. Die Felder mit
`last_manual_clock_` bleiben manuellen Ablesungen vorbehalten.

## Gespeicherte Uhrenoptionen

`clock.reference_selected` zeigt die aktuelle Auswahl der P2-Referenz.
`clock.saved_options` enthält die gespeicherten Schalter
`auto_clock_sync` für **Sommer-/Winterzeit automatisch abgleichen** und
`reconnect_clock_sync` für **Uhr nach Wiederverbindung abgleichen**.
Ein fehlender Schlüssel gilt als `false`. Ein ungültiger Wert erscheint
als `null` und muss geprüft werden. Auch bei abgewählter Referenz oder
deaktivierter Entität kann ein gespeichertes `true` erhalten sein.

Vor dem [Rückweg auf 0.18.1](CONTROL_UPGRADE.md#rückweg-vorbereiten) beide Schalter
im aktiven Referenzprofil ausschalten und `false` im Export prüfen.
Bei bereits abgewählter Referenz entfernt ein erneutes Speichern ohne
Referenz auch die fünf BDE-Berechtigungen. Zuvor diese Auswahl und die
Zuordnung eines externen Sensors sichern und die Sensorwahl beibehalten.
Nach einem erneuten Upgrade die gespeicherten Optionen prüfen, bevor
Automationen wieder anlaufen.

## Wenn mehrere Einträge dasselbe Gateway verwenden

Bei `endpoint_conflict: true` belegen mehrere PROXON-Einträge denselben
Host und Port. Das gilt auch für deaktivierte Einträge. Prüfe vor einer
Änderung, welchem Gerät der Anschluss zugeordnet ist und ob noch ein
Auftrag offen ist. Die Integration sperrt Stellbefehle und Uhrkorrekturen,
behält vorhandene Rechte bei und lässt den Empfang weiterlaufen.
Solange die Zuordnung mehrdeutig ist, kann HA einen offenen P2-Auftrag
auch mit frischen Meldungen nicht abschließen. Für einen offenen T300-Auftrag
bleibt der ausdrückliche lesende Vergleich im ursprünglichen Eintrag möglich.
Der Export nennt keine Netzwerkadressen für diesen Vergleich.

Bei `ambiguous_host: true` verwendet ein älterer Eintrag eine mehrdeutige
oder ungültige numerische Schreibweise. Auch ohne zweiten Eintrag bleiben
Bedienung und Uhrkorrektur gesperrt. Die Integration ändert weder die
gespeicherte Adresse noch die Rechte. Für den Vergleich mit anderen Einträgen
zählen bei führenden Nullen beide möglichen Auslegungen, dezimal und oktal.
Vor einer Korrektur die eindeutige Adresse und offene Aufträge prüfen.
Unterschiedliche Namen für dasselbe Gerät oder mehrere Adapter an einem Bus
lassen sich auf diesem Weg nicht erkennen.

### Wenn der frühere Eintrag fehlt

Ein offener Auftrag kann zu einem bereits gelöschten Eintrag gehören.
Die Integration prüft deshalb auch die gespeicherten Auftragsprotokolle,
bevor sie einen Anschluss neu vergibt. Ein Wechsel des Profils oder der
Modbus-Geräte-ID hebt die Sperre am gleichen Anschluss nicht auf.

Bei einer wiederhergestellten Konfiguration kann der Einrichtungsdialog
entfallen. Dann zeigt HA beim Laden eine Reparaturmeldung und der
Diagnoseexport enthält `endpoint_history_blocked: true`. Die vorhandenen
Rechte bleiben gespeichert. Messwerte sind weiterhin möglich. Stellbefehle
und Uhrkorrekturen bleiben gesperrt.

1. Prüfe, welcher Eintrag den Auftrag ausgelöst hat. Sichere die vorhandene
   Konfiguration samt Auftragsprotokollen. Behalte auch die T300-Markierung.
2. Stelle die ursprüngliche Zuordnung mit derselben Eintragskennung und
   vollständigen Protokollen wieder her. Kläre den Auftrag dort. Die P2
   nutzt frische Meldungen, die T300 braucht den ausdrücklichen Abgleich.
3. Prüfe vor dem erneuten Laden, dass nur ein Eintrag den Anschluss belegt.
   Beim Laden prüft HA die Sperre erneut. Beim Entfernen eines Eintrags
   verschwindet dessen Warnung, das Auftragsprotokoll bleibt erhalten.

Bei einem beschädigten T300-Protokoll kann die gültige Markierung den
betroffenen Anschluss noch eingrenzen und umgekehrt. Bei widersprüchlichen
Zuordnungen werden beide Anschlüsse geschützt. Ist ein verwaistes Protokoll
unlesbar und lässt sich kein Anschluss mehr bestimmen, sperrt die Integration
vorsorglich auch andere neue Zuordnungen und beim Laden die Bedienung.
Vollständig verlorene Protokolle lassen sich so nicht erkennen. Dasselbe
gilt für alternative Gateway-Namen und für alte mehrdeutige Adressangaben,
wenn nur noch der T300-Prüfwert der Adresse vorliegt.

## Ergebnis einer BDE-Bedienung

Der Diagnosesensor **BDE-Auftragsstatus** erscheint mit der ersten
Bedienfreigabe oder bei einem ungeklärten Auftrag. Er bleibt nach Entzug
der Rechte und bei unterbrochenem Empfang lesbar. Das Attribut
**Einstellung** nennt die betroffene Funktion. Den gegenwärtigen
Anlagenzustand zeigen weiterhin die jeweiligen Messwerte.

Je nach Ergebnis zeigt der Sensor weitere Angaben zum selben Auftrag.

| Attribut | Was es erklärt |
| --- | --- |
| Grund der Ablehnung (`refusal_reason`) | Was vor dem Stellversuch unklar war, etwa die gespeicherte Eco-Stufe oder der Erhalt der Freigaben beim Wechsel. |
| Nicht gesendeter Schritt (`abort_step`) | Ob HA eine Vorabfrage, den Stellbefehl oder die Rückfrage zurückgehalten hat. |
| Abbruchgrund (`abort_reason`) | Warum ein vorbereitetes Telegramm lokal zurückgehalten wurde. |
| Fehlende Bestätigung im ursprünglichen Auftrag (`missing_confirmation`) | Ob die Quittung, die direkte Rücklesung oder passende Folgemeldungen fehlten. Bei unklarem Verlauf bleibt der Bestätigungsstand unbekannt. |
| Quelle des Abgleichs (`resolution`) | Wie der aktuelle Zustand später geklärt wurde, etwa durch regelmäßige Anlagenmeldungen. |

Fehlte etwa die Rücklesung, bleibt das auch nach einem erfolgreichen
Abgleich sichtbar. Die späteren Messwerte belegen den aktuellen Zustand.
Ob der damalige Stellversuch die Änderung bewirkt hat, bleibt offen.

Wenn eine geprüfte Rückmeldung den Auftrag stoppt, nennt das Attribut
**Abweichung bei** (`conflict`) den ersten betroffenen Wert. Wechselt
etwa in Eco Winter die Betriebsart auf Komfort, bevor HA Stufe 2 setzt,
zeigt der Sensor **Vor der Änderung abgebrochen**, **Feste Eco-Luftstufe**
und **Betriebsart**. Die neue Betriebsart lässt sich am regulären Sensor
ablesen. Die Ursache des Wechsels bleibt offen.

Auch ein ungültiger Messwert kann eine Abweichung auslösen. Bei einer
Empfangspause oder einem verpassten Zeitfenster allein fehlt das Attribut.
Nach dem Abgleich bleibt die Abweichung dem ursprünglichen Auftrag
zugeordnet. Beim nächsten bereits erfüllten Wunsch verschwindet sie aus
der Anzeige. Das gespeicherte Ergebnis im Diagnoseexport bleibt erhalten.

Für Folgeaktionen die [Bestätigung des eigenen Automationslaufs](BDE_AUTOMATION.md)
prüfen. Ein früheres **Bestätigt** kann weiterhin sichtbar sein, wenn HA
einen unverfügbaren Schalter beim nächsten Aufruf überspringt. Die Aktion
[`proxon_hesp.require_bde_result`](BDE_AUTOMATION.md#bei-übersprungenen-aktionen-mit-fehler-abbrechen)
stoppt in diesem Fall die Automation mit einem Fehler. Wiederholte,
gleichlautende Ergebnisse tragen jeweils den Kontext ihres Aufrufs.

| Anzeige | Was sie bedeutet |
| --- | --- |
| Voraussetzungen werden geprüft | HA prüft den Auftrag. Ein Stellbefehl steht noch aus. |
| Bestätigung ausstehend | Der Stellversuch hat begonnen. Rücklesung oder Folgemeldungen können noch ausstehen. |
| Bestätigt | Alle für die Änderung erforderlichen Rückmeldungen liegen vor. |
| Bereits eingestellt | Der Wunsch war schon erfüllt. HA hat nichts gesendet. |
| Auftrag abgelehnt | Die Rückmeldungen widersprechen sich, die gespeicherte Eco-Auswahl ist unklar oder der Erhalt der Heiz- und Kühlfreigaben beim Wechsel der Betriebsart ist ungesichert. Das Attribut `setting` nennt die betroffene Einstellung. |
| Vor der Änderung abgebrochen | Der Auftrag endete vor dem Stellversuch. |
| Wirkung ungeklärt | Der Stellbefehl könnte angekommen sein. Eine eindeutige Bestätigung fehlt. |
| Aktueller Zustand abgeglichen | Der [Abgleich](#offene-p2-aufträge-ab-019) hat die Sperre aufgehoben. Die ursprüngliche Wirkung bleibt ungeklärt. |

Bei einer Ablehnung vor Auftragsbeginn kann im Diagnoseexport unter
`bde_controls.panel_conflict` der widersprüchliche Wert stehen, etwa
`operating_mode` für die Betriebsart. Auch eine beschädigte Rückmeldung
der betreffenden Quelle kann den Eintrag auslösen. Er allein belegt
keine Bedienung am Display. Nach erneuter Auswahl des Referenz-BDE
wartet die Bedienung auf frische Eingangswerte, auch wenn die bisherigen
Messwerte noch zu sehen sind. Bei `pending_input` kann HA den letzten
Stand noch nicht sicher verwenden. Der Decoder kann mitten in einem
Telegramm sein, der Empfangspuffer noch Daten enthalten oder die Verbindung
kann gerade enden. Auch ein Fehler bei der lokalen Anschlussprüfung
sperrt die Entscheidung. Die Prüfung liest keine Bytes aus dem Anschluss.
Sie gilt vor einer neuen Reservierung, vor „Bereits eingestellt“ und
vor der Freigabe einer Folgeaktion. Im letzten Fall erhält die Automation
`bde_result_missing`.
Die Ablehnung löst weder eine Abfrage noch eine automatische Wiederholung
aus. Die Angabe gilt für diese Vorprüfung. Ein früherer Eintrag `conflict`
im gespeicherten Auftrag bleibt erhalten.

Die folgenden Angaben im Diagnoseexport beziehen sich auf das gespeicherte
Ergebnis. Eine erneute Anforderung desselben Werts überschreibt es nicht.

Der HESP-Export zeigt unter `bde_controls` die erteilten Freigaben
(`enabled`) und die zuletzt gestartete [P2-Bedienung](GETTING_STARTED.md#bedienteil-der-p2)
(`last_setting`). Die Schlüssel heißen `mode` (Betriebsart), `eco_level`
(Eco-Feststufe), `target` (zentraler Sollwert) und `boost` (Intensivlüftung).
Der Export selbst sendet keine Abfragen.

| `status` | Bedeutung |
| --- | --- |
| `idle` | Es liegt kein gespeicherter Auftrag vor. |
| `pending` | Die Aktion läuft. |
| `aborted` | Abbruch vor dem Stellversuch. Gezielte Leseanfragen können bereits erfolgt sein. |
| `unconfirmed` | Der Auftrag wurde möglicherweise gesendet. Die Wirkung ist ungewiss. Den aktuellen Stand am BDE prüfen. |
| `confirmed` | Quittung, direkte Rücklesung und regelmäßige Meldungen passen zusammen. |

`settings_attempted` zählt Stellversuche, `settings_confirmed` die vollständig
bestätigten Änderungen. `bytes_sent` enthält auch die gezielten Leseanfragen
einer Bedienung. Die Zähler gelten für die laufende Instanz. Ein bereits
passender Wert startet keine neue Aktion und lässt den bisherigen Status
stehen. Bei einem Abbruch gibt es keine automatische Wiederholung.

Wird der HA-Aufruf erst nach der letzten rechtzeitig geprüften Rückmeldung
abgebrochen, bleibt die bestätigte Änderung im Journal erhalten, sofern
die Speicherung erfolgreich war. Die aufrufende Automation erhält trotzdem
keine Freigabe für eine Folgeaktion.

Bis zum Abschluss der Speicherung zeigt der Export `pending`. Scheitert
das Speichern des Ergebnisses, bleibt die Reservierung `unconfirmed`,
auch wenn die Rückmeldungen rechtzeitig eingetroffen sind. Scheitert
schon die Reservierung, erscheint keine Kennung eines früheren Auftrags.
In beiden Fällen sperrt `storage_error` die weitere Bedienung.

## Betriebsart und Freigaben

Seit 0.19.x zeigt die Auswahl weiterhin Komfort und Eco Winter an.
Für keine der beiden Richtungen ist gesichert, dass die Freigaben
für die Wärmeelemente und die aktive Kühlung erhalten bleiben.
Deshalb lehnt HA den Wechsel auch
aus Automationen vor der ersten Abfrage ab. Bitte am BDE umstellen.
Die Auswahl der bereits gemeldeten Betriebsart bleibt folgenlos.

Bei einer solchen Ablehnung enthält `bde_controls.mode_refusal` die
Ausgangs- und Zielbetriebsart (`from`, `to`), die offenen Freigaben
(`ptc`, `cooling`) und `status: not_sent`. `unknown_permissions` bedeutet,
dass die **gespeicherten Einstellungen am BDE** unbekannt sind. Das
betrifft auch Anwender mit allen HA-Berechtigungen. Ein älterer
Auftrag im Journal behält sein eigenes Ergebnis. Der Ablehnungshinweis
gilt bis zur nächsten Vorprüfung, einer Änderung der Berechtigungen
oder einer Trennung der Verbindung.

**Menü am Bedienteil ab 0.19.1.** Bei der
Referenz-P2 enthält `bde_controls.panel_options` die frische Betriebsart
aus `020A` und unter `choices` nur die dazugehörigen Fragen. Fehlt eine
eindeutige Betriebsart oder widerspricht die direkte BDE-Antwort, ist
`panel_options` insgesamt `null`. Widersprechen sich zwei Direktantworten
zur Betriebsart, bleibt das Menü bis zu einer neuen eindeutigen regulären
Meldung `020A` leer. Auch nach einem Gatewaywechsel oder
erneuter Auswahl der Referenzanzeige muss zuerst eine neue Meldung eintreffen.

| Betriebsart | `choices` | Bedeutung am BDE |
|---|---|---|
| Komfort | `{"ptc": null, "cooling": null}` | Beide Fragen |
| Eco Winter und Ofenbetrieb | `{"ptc": null}` | Nur Wärmeelemente |
| Eco Sommer | `{"cooling": null}` | Nur aktiver Kühlbetrieb |
| Aus | `{}` | Keine der beiden Fragen |

Ein fehlender Schlüssel bedeutet „entfällt“. Ein vorhandener Schlüssel
mit `null` bedeutet „gespeicherte Wahl unbekannt“. Nur ein belegtes Nein
dürfte als `false` erscheinen. Die Integration leitet hier keine gespeicherte
Auswahl aus dem Betriebszustand ab. Die Kühlantwort am Messzeitpunkt wird
separat ausgewertet. Das Menü erteilt keine HA-Bedienrechte.

Wenn bereits neue Daten im Empfangspuffer warten, zeigt die Diagnose
für `bde_ptc_pair`, `bde_cooling` und `bde_permission_comparison`
vorübergehend `null`. Erst nach
der Auswertung ist ein weiterhin gültiger Vergleich wieder sichtbar.
Das ursprüngliche Alter bleibt erhalten. Bei Verbindungsende oder
Empfangsfehler blendet die Diagnose alle drei Vergleiche sofort aus.

Für die Referenz-P2 zeigt `bde_ptc_pair` eine Momentaufnahme der
Wärmeelementfreigabe. Dazu müssen `023F` und danach `028F` in zwei
aufeinanderfolgenden vollständigen Umläufen denselben Wert liefern.
Es gilt der [geprüfte Komfortbetrieb](P2_CONTROL_QUALIFICATION.md#wärmeelementfreigabe-in-komfort).
`value_at_readback` beschreibt die Wahl zum Messzeitpunkt. Die Felder
`023f_age_seconds` und `028f_age_seconds` geben das Alter beider Antworten an.
Nach spätestens 30 Sekunden ab der ersten Antwort, bei Empfangsverlust
oder einem widersprüchlichen Paar steht hier `null`. Während dieser Zeit
prüft die Diagnose weiter die Reihenfolge der Telegramme und die elf
Betriebswerte des Vergleichs. Eine neue Quittung, ein geteilter oder
gebündelter Empfang, ein abweichender Betriebswert oder ein Zeitfehler
verwirft das alte Ergebnis. Erst ein neues vollständiges Paar liefert
wieder einen Wert. Der Diagnoseexport fragt dafür nichts ab.
Ab 0.21.0 kann eine [ausdrückliche Bedienung](GETTING_STARTED.md#freigaben-in-komfort)
die Direktabfragen auslösen.
Der Vergleich lässt die gespeicherte Menüauswahl in der Steuerung offen
und sagt nichts darüber aus, ob gerade ein Wärmeelement heizt.

### Gemeinsamer Vergleich der Freigaben

`bde_permission_comparison` zeigt, ob die Referenz-P2 die Betriebsart
und beide Freigaben in einer zusammenhängenden Messfolge gemeldet hat.
Im bisher geprüften Betriebskontext müssen vier direkte Antworten in
aufeinanderfolgenden vollständigen Umläufen vorliegen.

| Feld | Quelle und Bedeutung |
|---|---|
| `mode` | `0191` meldete Komfort. |
| `cooling` | `022A` meldete Ja. Die benachbarten Meldungen `020A` und `022C` bestätigen den Kontext. |
| `ptc` | `023F` und `028F` meldeten übereinstimmend Ja oder Nein. |
| `0191_age_seconds`, `022a_age_seconds`, `023f_age_seconds`, `028f_age_seconds` | Alter jeder Antwort in ganzen Sekunden beim Export. Die vier Werte wurden nacheinander gelesen. |

Der Vergleich erscheint frühestens mit dem nächsten Umlaufstart nach
`028F`. Er endet spätestens 30 Sekunden nach der ersten Antwort.
Ein fehlender Umlauf, andere Betriebswerte, ein neuer Direktzugriff
oder eine unklare Empfangsfolge verwerfen den Vergleich. `null` bedeutet,
dass der gemeinsame Nachweis fehlt. Die Einzelvergleiche können trotzdem
gültig sein. Die Diagnose fordert keine Daten an und bestätigt keinen
Schaltauftrag. Die [vollständige Folge](P2_CONTROL_QUALIFICATION.md#gemeinsame-prüfung-der-freigaben-in-komfort)
ist bisher nur im Simulator belegt.

Bei ausgewählter Referenz-P2 zeigt `bde_mode_readback` eine empfangene
Direktantwort auf `124000/0191/2` mit Betriebsart und Alter für weniger
als 30 Sekunden. Bestätigt sind 2 für Eco Winter und 3 für Komfort.
`statistics.bde_mode_replies` zählt diese Antworten separat. Die laufende
Betriebsart folgt weiterhin `020A`. Der Rohwert `118007/0191` stammt
von einer anderen Adresse. [Auswertung und offene Gerätevergleiche](P2_CONTROL_QUALIFICATION.md#betriebsart-und-zentrale-freigaben)

### Kühlfreigabe in Komfort

**Ab 0.19.1.** Bei ausgewählter Referenz-P2
enthält `bde_cooling` zwei getrennte Beobachtungen,
sobald passende Daten eintreffen. Der Diagnosedownload löst keine Abfrage aus.

| Feld | Aussage |
|---|---|
| `readback` | Direktantwort `124000/022A/2` mit `value` (0 oder 1) und `age_seconds` |
| `reply_window_confirmed` | `true` bei vollständig und rechtzeitig empfangener Antwortfolge, `false` bei fehlendem Nachweis, `null` ohne aktuelle Direktantwort |
| `report` | Regelmäßige Meldung `118000/022C/2` mit eigenem Wert und Alter |
| `comparison` | Zeitlich zusammengehörige Folge aus `mode`, `report_before`, `readback` und `report_after`. Ohne vollständige Folge steht hier `null`. |
| `comfort_selection_at_readback` | Am Zeitpunkt der Antwort belegte Komfort-Auswahl. `true` für Ja, `false` für Nein, sonst `null` |

Jedes Wort verfällt nach 30 Sekunden. Ohne frische Wörter oder nach
Verbindungsverlust ist `bde_cooling` leer. Die Zähler
`statistics.bde_cooling_replies` und `statistics.bde_cooling_reports`
erfassen gültige Telegramme getrennt. Keines verlängert die Empfangsfrist.

In 0.19.1 beginnt der Vergleich beim erneuten
Auswählen der Referenz-P2 mit frischen Daten. Schon wartende Telegramme
und Eingänge genau zum Auswahlzeitpunkt zählen weder für den Vergleich
noch für die Bestätigung der Direktantwort. Maßgeblich ist der Empfang
vor der Verarbeitung in Home Assistant. Die Frist endet genau bei
30 Sekunden. Die [Grenztests](../tests/test_bde_cooling_observation.py)
prüfen Ja und Nein sowie die Erholung mit einem neuen vollständigen Empfang.

Für den Vergleich müssen zwei Runden mit derselben Betriebsart die Antwort
zeitlich einschließen. In jeder Runde folgt `022C` innerhalb von 0,5 Sekunden
auf `020A`. Beide dürfen zusammen eintreffen. Die Direktantwort braucht
einen eigenen Empfangszeitpunkt. Die beiden Meldungen je Kennung müssen
3,5 bis 6,5 Sekunden auseinanderliegen. Der Vergleich zeigt auch voneinander
abweichende Werte.

Für eine bestätigte Auswahl müssen zusätzlich drei einzelne Empfangsblöcke
mit gültiger Prüfsumme unmittelbar aufeinanderfolgen. Auf die reguläre
Antwort `02D9` folgt die Direktantwort `022A` nach weniger als 60 ms.
Die nächste Anfrage muss `02DF` sein, 66 bis 100 ms nach dem Auslöser
und mindestens 12 ms nach der Direktantwort. Ein erneut angefragtes
`02D9` unterbricht diese Folge. Bei fehlendem Abschluss bleiben die
Beobachtungen sichtbar und `comfort_selection_at_readback` bleibt `null`.
Nur in Komfort, mit bestätigter Folge und drei übereinstimmenden Werten
zeigt das Feld die Auswahl zum Zeitpunkt der Antwort. Die Prüfung
wertet vorhandenen Empfang aus und gibt keinen Schreibzugriff frei.

In 0.19.1 muss die gesamte Antwortfolge zwischen
den beiden Meldungspaaren liegen. Der Beginn `02D9` darf frühestens
beim vorherigen `022C` liegen, der Abschluss `02DF` spätestens beim
folgenden `020A`. Bei grober Zeitauflösung dürfen die Zeitstempel an
der jeweiligen Grenze gleich sein. Liegt nur die Direktantwort dazwischen,
kann `reply_window_confirmed` weiterhin `true` sein. Die Zuordnung zur
Komfort-Auswahl bleibt dann offen. Bei Exporten mit zwei Uhren prüft
die [Archivauswertung](../tools/audit_bde_modes.py) beide Zeitfolgen.

Der Vergleich verfällt 30 Sekunden nach dem ersten `020A`. Spätere identische
Meldungen verlängern diese Frist nicht. Eine neue Direktantwort, eine
abweichende Folgemeldung, ein Wechsel der Betriebsart oder ein erkanntes
fehlerhaftes Telegramm der beteiligten Datenpunkte beendet den Vergleich.
Die einzeln angezeigten Rohwerte haben jeweils ihre eigene Empfangszeit.

Ein Wert von 0 in Eco Winter lässt die gespeicherte Kühlfreigabe offen.
Der Vergleich beschreibt weder einen laufenden Kühlbetrieb noch die
Freigabe der Wärmeelemente. Die Sperre für Betriebsartwechsel bleibt
bestehen. [Vergleich am BDE](P2_CONTROL_QUALIFICATION.md#kühlfreigabe-in-komfort)

## Empfangszeiten der P2

Ab dem Entwicklungsstand 0.19 enthält der Diagnosedownload bei ausgewählter
P2-Referenzanzeige unter `bde_controls.timing` eine passive Zeitmessung.
Dafür sind weder eine Aufzeichnung noch Bedienrechte erforderlich. Die
Messung erfasst Summen und Höchstwerte der aktuellen Verbindung und gibt
keine Telegramme aus. Ein Verbindungswechsel oder das Abschalten der
P2-Auswahl setzt sie zurück. Während eines Bedienauftrags oder eines
Uhrenabgleichs pausiert sie und beginnt danach eine neue Folge.

Für einen kurzen Vergleich in **Entwicklerwerkzeuge → Aktionen** als
Administrator `proxon_hesp.get_p2_receive_timing` aufrufen. Unter
`config_entry_id` den geladenen P2-Eintrag mit ausgewählter Referenzanzeige
wählen. Die Aktion liefert standardmäßig den lokalen Empfangsbericht aus
dem Arbeitsspeicher.
Sie lädt keine Aufnahmen, sendet keine Anfrage an die Anlage und ändert
keine Berechtigungen.

1. Für einen Vergleich über zehn volle Minuten den passiven Empfang etwa
   elf Minuten laufen lassen. Große Diagnosedownloads und Bedienversuche
   währenddessen vermeiden. Die Messung läuft schon vor dem Aufruf.
2. Die Aktion einmal aufrufen. Bei durchgehendem Empfang enthält
   `recent.complete_minutes` bis zu zehn vollständig beobachtete Minuten.
   Bei null liegen nur Teilminuten vor. Ohne frische Messung, bei getrennter
   Verbindung oder während der Bedienung oder Uhrprüfung ist `recent` leer.
3. In `recent.minute_start` und `recent.other_windows` jeweils `with_gap`
   durch `windows` teilen. Zehn Minuten liefern zehn Fenster von Sekunde 0
   bis vor Sekunde 2 und 110 gleich lange Vergleichsfenster ab Sekunde
   5, 10, 15 bis 55. Eine Lesepause ab einer Sekunde zählt einmal je
   berührtem Fenster. `with_timer_pause` und `with_slow_processing` zählen
   die Fenster, bei denen während einer solchen Pause auch der lokale Timer
   bzw. die vorangegangene Verarbeitung länger als 350 ms brauchte.

`recent` ist ein gleitender Vergleich. Zwei Antworten können dieselben
Minuten enthalten. Für die Zähler in `timing` lassen sich dagegen Differenzen
zwischen zwei Abrufen bilden, wenn beide dieselbe zufällige Kennung
`recent.series` enthalten. Sie gilt nur für einen ununterbrochenen Abschnitt.
Höchstwerte gelten für die gesamte Verbindung und sind keine Zähler.

**Optionaler Kurzvergleich ab 0.19.1.** Bei
stabilem Empfang kann ein Administrator in derselben Aktion **Lokale
Wartezeit messen** (`observe_readiness: true`) wählen. Die Antwort kommt
nach etwa 15 Sekunden. Währenddessen beobachtet ein Hintergrundthread
die Lesebereitschaft der bestehenden Verbindung. Allein der normale
HA-Empfänger holt die Daten ab. Die Messung öffnet keine weitere
Verbindung. Der [längere Vergleich](#vier-zeitfenster-für-die-intensivlüftung)
enthält dieselben Messwerte für 45 Sekunden. Ohne eine der beiden Optionen
gibt es keine zusätzliche Beobachtung.

`readiness.all` zählt alle während der Beobachtung ausgewerteten Blöcke.
`readiness.bundles` ist die Teilmenge mit mehreren vollständigen
Telegrammen. Beide enthalten dieselben Felder.

| Feld | Bedeutung |
|---|---|
| `blocks` | Anzahl der Blöcke im Vergleich |
| `one_callback` | Davon vollständig aus einer einzigen TCP-Übergabe |
| `ready_first` | Davon Fälle mit beobachteter Lesebereitschaft vor der Übergabe an HA |
| `at_least_14ms` | Davon Fälle mit mindestens 14 ms zwischen beiden Beobachtungen |
| `max_wait_ms` | Größter beobachteter Abstand, ohne vergleichbares Paar `null` |

Ein großer Abstand bei einem Mehrfachblock zeigt, dass der Rechner schon
vor der Übergabe an HA Daten hätte abholen können. Der Beobachter kann zu
spät aufwachen. Ein fehlender Vergleich beweist weder eine schnelle
Verarbeitung noch eine Verzögerung am Gateway. Die Messung liefert keine
Ankunftszeit einzelner Telegramme und gibt kein Schaltfenster frei.
Bei Trennung, Wechsel der Messreihe, Bedienung oder Uhrabgleich wird
kein Teilresultat übernommen. Pro Empfänger ist ein Vergleich möglich.

**Waren bei einer langen Pause schon Daten lesbar?** `readiness.delivery_gaps`
vergleicht zwei aufeinanderfolgende TCP-Übergaben innerhalb der Messdauer.
Das zählt auch Übergaben, die HA später gemeinsam ausliest.

| Feld | Bedeutung |
|---|---|
| `over_350ms` | Pausen von mehr als 350 ms zwischen den Übergaben |
| `ready_by_350ms` | Davon war die Verbindung spätestens 350 ms nach der ersten Übergabe nachweislich lesbar |
| `ready_later` | Lesebereitschaft erst später, aber noch vor der zweiten Übergabe beobachtet |
| `unobserved` | Kein eindeutig dazwischenliegender Messpunkt |
| `longest_ms` | Längste solche Pause (`total`), aufgeteilt in Zeit bis zur beobachteten Lesebereitschaft (`ready_after`) und bis zur nächsten Übergabe (`until_delivery`) |

Ohne lange Pause ist `longest_ms` gleich `null`. Fehlt der Messpunkt
für die längste Pause, bleiben beide Teilzeiten `null`. Ein früher
Messpunkt belegt lokale Wartezeit. Ein später oder fehlender Messpunkt
lässt offen, wann die ersten Daten ankamen.

**Wann sind die 1,5 ms bereits verbraucht?** Im selben Kurzvergleich
beobachtet `readiness.lead` die reguläre Anfrage zu `02D9` und die
unmittelbar folgende Antwort. Wie bei einem Auftrag prüft HA zwischen
14 und 24 ms nach der Anfrage kurz, ob der Eingang leer ist. Die letzte
erfolgreiche Prüfung begrenzt, wie lange die Daten schon gewartet haben
könnten. Sie bestimmt keine genaue Ankunftszeit.

| Feld | Bedeutung |
|---|---|
| `requests`, `pairs` | Einzeln empfangene gültige Anfragen und davon die mit direkt folgender, einzeln empfangener gültiger Antwort im Vergleichszeitraum |
| `no_empty_sample`, `invalid_order` | Paare ohne belegten leeren Eingang bzw. mit widersprüchlicher Zeitfolge |
| `late_at_delivery` | Bereits bei der TCP-Übergabe sind seit der letzten Leerprüfung mindestens 1,5 ms vergangen. |
| `late_at_dispatch` | Die Grenze wurde erst beim Warten auf die Auswertung erreicht. |
| `late_at_check` | Die Grenze wurde erst während der passiven Telegramm- und Zeitprüfung erreicht. |
| `within_budget` | Die passive Prüfung endete vor der Grenze. |
| `fast_candidates`, `fast_within_budget` | Paare mit schnellem Kandidaten nach der bisherigen Zeitprüfung ab TCP-Übergabe und davon die auch ab Leerprüfung rechtzeitigen Paare |
| `slowest_us` | Längster vollständig gemessener Fall in Mikrosekunden. `before_delivery`, `queue` und `check` sind die drei Anteile von `total` für genau dieses Paar. Ohne Messung bleibt das Feld leer. |

Je Paar zählt nur die erste überschrittene Grenze. Selbst bei
`within_budget` können die erforderlichen Umläufe oder der passende
Anlagenzustand fehlen. Ein echter Auftrag muss zusätzlich Rechte,
Zustand und Anschluss unmittelbar vor der Ausgabe prüfen. Kein Auftrag
übernimmt die Zeitstempel dieser Beobachtung.

### Vier Zeitfenster für die Intensivlüftung

Ab 0.19.1 kannst du bei derselben Aktion
**Zeitfenster für Intensivlüftung vergleichen** (`observe_boost_sequence: true`)
wählen. Die Messung dauert 45 Sekunden. Bei beiden aktivierten Optionen
läuft nur diese eine Messung. Lass die Einstellungen am BDE unverändert.
Auch die Vorwahl der Dauer wird dabei nicht abgefragt.

Unter `readiness.boost_sequence` stehen die Dauer in `seconds` und die
längsten Folgen je Ausgangszustand. `turn_on` setzt Intensivlüftung Aus
und Stufe 3 voraus, `turn_off` Intensivlüftung Ein und Stufe 4. Beide
verlangen die [passenden weiteren Werte](#zeitfenster-und-ausgangszustand-der-intensivlüftung).
Die Prüfung beginnt ohne frühere Treffer und braucht zuerst mindestens
16 Sekunden Empfang und drei vollständige Umläufe. Gezählt wird erst,
wenn das nächste reguläre Telegramm das Fenster rechtzeitig schließt.

| Zähler | Beginn des Zeitbudgets von weniger als 1,5 ms |
|---|---|
| `from_delivery` | Übergabe an den Lesepuffer von HA |
| `from_empty` | Zusätzlich ab der letzten Beobachtung des leeren Eingangs vor dieser Übergabe |

Beide Zähler verwenden dieselben Telegramme und denselben Endzeitpunkt
der passiven Prüfung. Bei genau 1,5 ms ist das Zeitbudget aufgebraucht.
Eine Verzögerung während der Auswertung kann daher beide Folgen beenden,
auch wenn der frühere Zähler `lead.fast_candidates` das Paar noch erfasst.
Ein fehlender oder verspäteter Leerbefund unterbricht die strengere
Folge. Zwei getrennte
Paare ergeben höchstens zwei Treffer in Folge. Bei ausgeschalteter
Intensivlüftung können etwa `from_delivery.turn_on = 5` und
`from_empty.turn_on = 2` erscheinen. Das kann auf eine Verzögerung
vor der Übergabe hinweisen. Prüfe dazu `readiness.lead.no_empty_sample` und die drei
`late_at_…`-Zähler. Bei zweimal null zuerst den Betriebszustand unter
`recent.boost`, die Empfangspausen und mögliche Mehrfachblöcke prüfen.

Die Höchstwerte bleiben auch dann erhalten, wenn der Verdichter später
anläuft. Für die letzten zusammenhängenden Fenster zählt
`readiness.boost_sequence.at_end`. Die beiden Vergleiche `from_delivery`
und `from_empty` zeigen dort jeweils den Zustand am Ende der 45 Sekunden,
die Richtung und die Anzahl zusammenhängender, geschlossener Fenster.
Bei `mismatch` nennt `mismatch_field` den abweichenden Betriebswert.

Der Messzeitraum endet unmittelbar vor der 45-Sekunden-Marke. Kommen
alle Teile eines gebündelten Blocks erst ab dieser Grenze an, bleibt
das Ergebnis unverändert. Liegt der Beginn des Blocks noch im Zeitraum,
kann die Prüfung die Telegramme keinem eindeutigen Zeitpunkt zuordnen.
Dann unterbricht der Block die Folge.

`at_end.four_closed_for` nennt `turn_on` oder `turn_off` nur, wenn beide
Vergleiche bei Messende in derselben Richtung mindestens vier Fenster
in Folge mit `matched` zeigen. Andernfalls bleibt das Feld leer. So kann
nach fünf Fenstern der Zähler noch fünf anzeigen, während ein weiteres
Fenster auf seinen Abschluss wartet (`awaiting_close`). Auch dann bleibt
`four_closed_for` leer. Vor der weiteren Prüfung den aktuellen Empfang
und `recent.boost` erneut vergleichen.

Vier Treffer entsprechen der Zahl der Schritte eines Auftrags für
Vorwahl, Ausgangswert, Schaltung und Rücklesen. Das Ergebnis belegt
lediglich ungenutzte Zeitfenster bei gleichbleibendem Ausgangszustand.
Ein echter Auftrag verändert die Telegrammfolge und muss alle Prüfungen
erneut durchlaufen. Die Messung gibt keinen Befehl frei.

#### Gespeicherte Messung offline prüfen

Speichere die vollständige Antwort der 45-Sekunden-Aktion lokal als
JSON-Objekt mit `connected`, `readiness`, `timing`, `recent` und beiden
Unterbrechungsmerkmalen. Für die Auswertung im Projektverzeichnis genügt
Python. Das [Prüfwerkzeug](../tools/verify_p2_reception.py) liest nur diese
Datei und benötigt keinen Zugang zu Home Assistant.

```sh
python -m tools.verify_p2_reception empfang.json
```

| Ergebnis unter `observation` | Bedeutung für den ersten begleiteten Versuch |
|---|---|
| `switch_on_baseline_observed` | Beide Messungen endeten mit mindestens vier geschlossenen Fenstern für Aus → Ein. Auch die Momentaufnahme bei Rückgabe der Antwort passte dazu. |
| `switch_off_baseline_only` | Die beobachtete Ausgangslage passt nur zum Ausschalten. |
| `no_closed_sequence_at_end` | Mindestens eine der beiden Folgen war am Messende zu kurz, noch offen oder bereits unterbrochen. |
| `recent_does_not_confirm` | Die Messung endete mit passenden Fenstern. Die Momentaufnahme bei Rückgabe bestätigt diese Folge nicht mehr. |

`peaks_delivery_empty` nennt pro Richtung zuerst den Höchstwert ab Übergabe,
dann den ab der letzten Beobachtung des leeren Eingangs. Vergleiche diese
Werte mit `from_delivery` und `from_empty` am Messende und mit `recent` bei
Rückgabe. Die Anzahlen können verschieden sein. Unter `missed_pairs` stehen
die Gründe für verpasste Paare über die gesamten 45 Sekunden. Daraus lässt
sich die Ursache für ein einzelnes verpasstes Fenster nicht sicher ablesen.

Nur das erste Ergebnis hat Rückgabecode 0. Die anderen Ergebnisse sowie
`incomplete` bei unterbrochenem Empfang oder widersprüchlichen Zählern
haben Code 1. Bei unlesbarer Datei, fehlenden Pflichtfeldern oder
doppelten Schlüsseln erscheint `invalid_response` mit Code 2. Die Ausgabe
beschreibt den gespeicherten Zeitpunkt. Prüfe vor einem Versuch die
aktuellen Werte und die 30-Minuten-Vorwahl gesondert.

Die Auswertung prüft für jede Zeitbasis, ob die Folgen in 45 Sekunden
passen. Bei einem Richtungswechsel beginnt der Vorlauf erneut. Vier
Treffer in einer Richtung und einer in der anderen brauchen mindestens
46,25 Sekunden. Eine solche Kombination ist widersprüchlich.

### Zähler der laufenden Verbindung

Die folgenden Zähler unter `timing` bleiben davon unabhängig.

| Feld | Was lässt sich daraus ablesen? |
|---|---|
| `receives`, `non_single_length` | Empfangsblöcke insgesamt und Blöcke, deren Länge bereits ein einzelnes vollständiges Telegramm ausschließt |
| `delivery_samples`, `ambiguous_deliveries` | Lesevorgänge mit eindeutigem Zeitpunkt der Übergabe an HA und solche ohne eindeutige Zuordnung, etwa nach mehreren Übergaben oder einem geteilten Lesevorgang |
| `max_dispatch_delay_ms` | Längste gemessene Wartezeit von der Übergabe durch die lokale TCP-Verarbeitung an HA bis zum Aufruf der BDE-Auswertung. Ohne eindeutige Messung bleibt der Wert leer. |
| `longest_possible_isolated_run`, `required_isolated_run` | Längste mögliche Folge nach Länge und erforderliches Minimum. Vier Vorlauftelegramme, Start und Abschluss kommen einzeln. Für die Eignung zählen drei abgeschlossene Zeitfenster, die letzten Vorläufe und der aktuelle Start. Kurze Blöcke innerhalb des Umlaufs können mehrere vollständige Messmeldungen enthalten. |
| `gaps_over_350ms`, `max_gap_ms` | Zahl der Abstände über 350 ms zwischen zwei Auswertungsstarts und größter Abstand |
| `delivery_only_gaps_over_350ms` | Zusätzliche Abstände über 350 ms zwischen zwei eindeutig zugeordneten TCP-Übergaben, wenn die Auswertungen höchstens 350 ms auseinanderlagen |
| `gaps_with_timer_monitor` | Empfangspausen über 350 ms, während derer ein lokaler HA-Timer mitlief |
| `gaps_with_timer_pause_over_350ms` | Davon Pausen, in denen der Timer länger als 350 ms nicht ausgeführt wurde |
| `max_timer_interval_in_gap_ms` | Längster Abstand ohne Timeraufruf in einer solchen Empfangspause, einschließlich der Abschnitte bis zu den beiden Empfangszeitpunkten. Ohne Messung bleibt das Feld leer. |
| `minute_start_windows` | Vollständig beobachtete erste zwei Sekunden einer Minute nach HA-Uhr |
| `minute_start_windows_with_1s_gap` | Davon Fenster, die eine Lesepause von mindestens einer Sekunde überlappen |
| `minute_start_windows_with_both_pauses` | Davon Fenster, bei denen auch der HA-Timer innerhalb derselben Lesepause länger als 350 ms aussetzte |
| `window_resets`, `isolated_triggers`, `timing_candidates` | Neuansätze nach Fehlern, einzeln erkannte Starttelegramme und beobachtete Kandidaten nach der strengen Zeitprüfung |
| `candidates_late_on_dispatch` | Zeitlich passende Starttelegramme, bei denen schon bis zum Aufruf der BDE-Auswertung mindestens 1,5 ms vergangen waren |
| `candidates_late_during_check` | Starttelegramme, die rechtzeitig zur BDE-Auswertung kamen, aber bis zum Ende der Telegramm- und Zeitprüfung 1,5 ms erreichten. Bereits beim Aufruf verspätete Telegramme zählen nur in der Zeile darüber. |
| `candidates_with_fast_processing` | Kandidaten mit weniger als 14 ms für Wartezeit und Verarbeitung der vorherigen Anfrage zusammen und weniger als 1,5 ms von der lokalen TCP-Übergabe des Starttelegramms bis zum Ende der gemeinsamen Telegramm- und Zeitprüfung |
| `longest_candidate_run` | Höchste Zahl direkt aufeinanderfolgender Umläufe mit je einem zeitlich passenden Starttelegramm |
| `longest_fast_candidate_run` | Längste solche Folge, bei der die beiden lokalen Zeitgrenzen eingehalten wurden |
| `complete_bundles`, `frames_in_complete_bundles`, `largest_bundle_frames` | Blöcke mit mindestens zwei vollständigen Telegrammen, Gesamtzahl dieser Telegramme und Größe des größten Blocks in Telegrammen |
| `bundles_one_callback`, `bundles_multiple_callbacks`, `bundles_unknown_callbacks` | Vollständige Mehrfachblöcke aus einer, aus mehreren oder ohne eindeutig zuordenbare TCP-Übergabe. Die Summe entspricht `complete_bundles`. |
| `short_bundles_with_timer_monitor`, `max_timer_interval_in_short_bundle_ms` | Mehrfachblöcke nach höchstens 350 ms mit laufender Timerbeobachtung in derselben Messreihe und größter Timerabstand darin. Ohne Messung bleibt der Höchstwert leer. |
| `bundled_triggers`, `bundles_after_gap`, `bundled_triggers_after_gap` | In solchen Blöcken enthaltene Starttelegramme, Blöcke nach mehr als 350 ms Pause und darin enthaltene Starttelegramme |
| `processing_samples_before_bundle`, `processing_at_least_14ms_before_bundle`, `max_processing_before_bundle_ms` | Anzahl der unmittelbar vorher gemessenen Durchläufe, davon mindestens 14 ms und längste Dauer. Fehlt die Messung, bleibt die Dauer leer. |
| `processing_samples`, `processing_over_350ms`, `max_processing_ms` | Anzahl, lange Durchläufe und Höchstdauer der lokalen Verarbeitung einschließlich Decoder und synchroner HA-Rückmeldungen |
| `max_processing_before_gap_ms` | Längste lokale Verarbeitung unmittelbar vor einer Empfangspause über 350 ms. Ohne passende Messung bleibt der Wert leer. |

Ein Block zählt nur dann als vollständig, wenn seine Bytes lückenlos zu
Telegrammen mit gültiger Prüfsumme gehören. Die Diagnose zählt solche
Blöcke auch nach einer langen Pause. Der Auftrag verwirft das Zeitfenster
weiterhin. `isolated_triggers` zählt ebenso einzeln eingetroffene
Starttelegramme, die wegen einer Pause zeitlich ausscheiden.

Die TCP-Verarbeitung in HA kann mehrere Telegramme auf einmal übergeben.
Ein solcher Block hat genau einen Eingangszeitpunkt. Sind umgekehrt mehrere
Übergaben schon vor dem Lesen zusammengeflossen, fehlt der eindeutige
Zeitpunkt. In beiden Fällen verarbeitet HA die Messwerte und Aufnahmen
weiter. Eine uneindeutige Übergabe unterbricht die Zeitprüfung und den
Abgleich eines offenen Auftrags. Alte Aufnahmen enthalten nur die Lesezeit.

Ein Beispiel für `delivery_only_gaps_over_350ms` sind zwei TCP-Übergaben
im Abstand von 360 ms. Beginnt die erste Auswertung 20 ms verspätet und
die zweite sofort, misst HA zwischen den Auswertungen nur 340 ms. Die
Zeitprüfung verwirft die Folge. Der zusätzliche Zähler erhöht sich um
eins. In `recent.delivery_only_gaps` stehen dann 360 ms unter
`callback_gap_ms`, 20 ms unter `previous_queue_ms`, 0 ms unter
`queue_ms` und 340 ms unter `gap_ms`. Liegen beide Abstände über 350 ms,
zählt die Pause nur unter `gaps_over_350ms`. Der zusätzliche Zähler
setzt zwei aufeinanderfolgende eindeutige Übergaben ohne Unterbrechung
der Beobachtung voraus.

Für jeden BDE-Befehl müssen die Zeitabstände sowohl beim Eingang in HA
als auch beim Aufruf der Auswertung passen. Auch bei einer schnellen
Auswertung kann vor dem Eingang in HA Zeit im Betriebssystem, Netzwerk
oder Gateway vergangen sein. Diese Zeit misst die Integration nicht.
Die endgültige Fristprüfung findet erst unmittelbar vor dem Senden statt.

Bei fünf passenden Umläufen in Folge erreicht `longest_candidate_run` den
Wert fünf. Fehlt nur vor dem dritten Umlauf die lokale Messung, zählt
`longest_fast_candidate_run` für diesen Zeitraum höchstens zwei. Ohne lokale
Messungen sagt der Wert null nichts über die Geschwindigkeit von HA aus.
Auch bei vier Kandidaten in Folge müssen im laufenden Auftrag die
jeweiligen Antworten rechtzeitig und vollständig eintreffen.

Der Timer soll beim passiven Empfang alle 100 ms ausgeführt werden. Steigen
beide Timerzähler gemeinsam, war während mindestens einer Lesepause auch
die lokale Ausführung verzögert. Steigt nur der erste, lief der Timer ohne
vergleichbar lange Pause weiter. Das grenzt die Suche ein, benennt aber
keine Ursache. Ohne überwachte Pause ist der Vergleich offen. Alte Mitschnitte
enthalten keine Timerdaten.

Für den [Vergleich zum Minutenwechsel](P2_CONTROL_QUALIFICATION.md#lesepausen-beim-minutenwechsel)
die Zunahme der drei Minutenzähler nebeneinander betrachten. Jedes vollständige
Fenster zählt nur einmal, auch wenn es mehrere Pausen enthält. Ist die
Lesepause länger als das Fenster, kann die Timerpause außerhalb der ersten
zwei Sekunden liegen. Eine unterbrochene Messung, ein Empfangsabstand ab
60 Sekunden oder eine Differenz über 50 ms zwischen dem Zeitfortschritt der
HA-Uhr und der monotonen Uhr verwirft das angefangene Fenster und startet
den Vergleich in `recent` neu. Bereits abgeschlossene Fenster zählen in
`timing` weiter, solange die Verbindung bestehen bleibt. Die HA-Uhr
beeinflusst ausschließlich diese Einordnung.

Eine Verarbeitungsdauer ab 14 ms bedeutet, dass HA noch mit dem vorherigen Empfang
beschäftigt gewesen sein könnte, als die nächste Antwort eintraf. Die
14 ms entsprechen dem kürzesten zulässigen Abstand vor dem Starttelegramm.
Bei einer langen Empfangspause und kurzer lokaler Verarbeitung bleibt offen,
wie viel Zeit im Gateway, im Netzwerk oder beim Warten auf die Ausführung
in HA vergangen ist. Die Messung kann einen Schaltversuch weder auslösen noch
freigeben. Jeder neue Auftrag prüft seine eigenen frischen Zeitfenster.
[Vergleich mit vorhandenen Aufnahmen](P2_CONTROL_QUALIFICATION.md#weshalb-die-ha-aufnahmen-kein-sendefenster-ergeben)

Die passiven Zeitangaben beginnen mit der lokalen TCP-Übergabe an HA.
Bei einem Bedienauftrag prüft die Integration zusätzlich, wie lange
der [letzte leere Eingang](P2_CONTROL_QUALIFICATION.md#lokale-wartezeit-vor-dem-empfang)
zurückliegt. Deshalb kann ein zeitlich passender Kandidat bei der
Bedienung ausscheiden.

### Eine einzelne Lesepause untersuchen

Die Aktion `proxon_hesp.get_p2_receive_timing` liefert zu jeder längeren
Pause die dazugehörigen Zeitmessungen. So lassen sich etwa eine lange
Verarbeitung und eine Pause an anderer Stelle desselben Mitschnitts
auseinanderhalten.

- `recent.gaps` enthält Leseabstände über 350 ms, auch bei nur einem Telegramm.
- `recent.delivery_only_gaps` enthält Abstände über 350 ms zwischen zwei
  eindeutigen TCP-Übergaben, wenn die Auswertungen höchstens 350 ms
  auseinanderliegen. Mehrere Übergaben in einem Lesevorgang oder ein in
  Teilen geleerter Puffer erlauben diesen Vergleich nicht.
- `recent.bundles` enthält bei Abständen bis einschließlich 350 ms nur
  Leseblöcke mit mehreren vollständigen Telegrammen. Kommen sie in einer
  einzigen Übergabe an, kann derselbe Block auch in `delivery_only_gaps`
  stehen. Die Listen daher nicht addieren.

Jede Liste enthält höchstens acht Einträge aus den letzten zehn Minuten
dieser Messreihe, den neuesten jeweils am Ende. Bei einem Uhrsprung oder
ab 60 Sekunden Lesepause beginnt eine neue Reihe mit leeren Listen. Enthält
der erste Leseblock mehrere Telegramme, erscheint er unter `bundles`.
Abstände und Verarbeitungszeiten aus der alten Reihe bleiben dabei leer.
Die Zeitgrenze wird vor dem Runden auf 0,001 ms geprüft.
Die Listen enthalten keine Telegramme, Messwerte,
Gerätekennungen oder absoluten Zeitstempel.

| Feld | Bedeutung |
|---|---|
| `age_s` | Alter beim Abruf in Sekunden |
| `gap_ms` | Abstand zwischen den Auswertungsstarts der beiden Leseblöcke |
| `previous_gap_ms`, `next_gap_ms` | Leseabstand vor dem vorherigen Block und bis zum nächsten Block |
| `frames` | Anzahl vollständiger, geprüfter Telegramme im aktuellen Block. Bei Restbytes oder ungültigen Daten leer |
| `previous_frames`, `next_frames` | Entsprechende Anzahl im unmittelbar vorherigen und im unmittelbar folgenden Block |
| `callbacks` | Anzahl der HA-Übergaben an den Lesepuffer für diesen Block |
| `callback_gap_ms` | Abstand von der letzten Übergabe des vorherigen Blocks bis zur ersten des aktuellen |
| `span_ms` | Abstand zwischen erster und letzter Übergabe des aktuellen Blocks. Bei einer einzigen Übergabe null Millisekunden |
| `queue_ms` | Zeit von der ersten Übergabe bis zum Auswertungsstart. Enthält `span_ms` |
| `previous_queue_ms` | Zeit von der vorherigen Übergabe bis zu deren Auswertungsstart. Nur in `delivery_only_gaps` enthalten |
| `timer_ms` | Längster Abstand des 100-ms-Timers zwischen den beiden Lesevorgängen einschließlich der Randabschnitte. Auch für kurze Abstände in `bundles`, sofern die Messreihe durchgängig ist |
| `timer_overdue_ms` | Größte im aktuellen Leseabstand beobachtete Überschreitung des 100-ms-Takts seit dem letzten tatsächlichen Timeraufruf. Leer, wenn keine volle Periode messbar war |
| `previous_timer_overdue_ms` | Dieselbe Messung für den Leseabstand vor dem vorherigen Block |
| `previous_processing_ms` | Verarbeitungszeit des unmittelbar vorherigen Blocks einschließlich synchroner HA-Rückmeldungen |

Beim ersten Abruf kann der nächste Block noch fehlen. Ein späterer Abruf
ergänzt die Angaben, sobald er in derselben Messreihe eingetroffen ist.
Eine frühere Antwort bleibt unverändert. Auch zwei benachbarte
Mehrfachblöcke lassen sich so erkennen.

Liegt der letzte Timeraufruf beim vorigen Lesen schon 80 ms zurück
und verstreichen weitere 40 ms ohne Aufruf, meldet `timer_ms` nur die
40 ms zwischen den Lesevorgängen. `timer_overdue_ms` zeigt die bereits
erkennbaren 20 ms Verspätung. Läuft der Timer erst danach, kann dieselbe
Verspätung beim nächsten Block nochmals auftauchen. Die Werte daher
einzeln betrachten und nicht addieren. Ein leeres Feld schließt eine
verzögerte Ausführung in HA nicht aus.

Wird ein großer Puffer in mehreren Teilen gelesen, bleiben Anzahl und
Zeitangaben zu den Übergaben bis einschließlich des letzten Teils leer.
Fehlt eine eindeutige Eingangszeit, erhält der Block weiterhin keine
Berechtigung für ein Zeitfenster. `callbacks` zählt Aufrufe in HA. Die
Anzahl der Netzwerkpakete auf dem Weg zum Rechner ist unbekannt.

Ein einzelner Aufruf mit mehreren Telegrammen zeigt, dass sie bereits
zusammen an den HA-Lesepuffer übergeben wurden. Mehrere Aufrufe zeigen,
dass der Leser mehrere Übergaben zusammen abgerufen hat. Der erste Block
nach Beginn einer Messreihe hat keinen Vorgänger. Bei einem kürzeren
Abstand als 100 ms kann der Timer regulär noch gar nicht fällig gewesen
sein. Auch die Wartezeit vor dem ersten Aufruf bleibt dann ungeklärt.
[Vergleich mit kurzen Verzögerungen](P2_CONTROL_QUALIFICATION.md#kurze-verzögerungen-in-home-assistant)

**Beispiel.** Bei 24 Übergaben, rund 1.100 ms Spanne und einem Timerabstand
von etwa 100 ms kamen während der Pause weitere Daten in HA an. Bei einer
Übergabe, 1.200 ms Abstand bis zu dieser Übergabe und einem Timerabstand
von ebenfalls 1.200 ms war auch HA verzögert. Die vorangegangene
Verarbeitungszeit hilft, die Suche weiter einzugrenzen.
[Vergleich mit vier simulierten Pausen](P2_CONTROL_QUALIFICATION.md#vier-arten-von-lesepausen)

### Zeitfenster und Ausgangszustand der Intensivlüftung

Bei ungelesenen Daten, Empfangsfehler oder beendetem Empfang bleibt
`recent` leer. Dazu zählen auch bereits am Anschluss wartende Daten,
ein gemeldetes Verbindungsende und unvollständige Telegramme im Decoder.
Der Aufruf verbraucht diese Daten nicht. Die passiven Messungen erfassen die gemeinsame Zeitprüfung.
Ein aktiver Auftrag hat anschließend weitere Prüfungen, etwa ob der
Anschluss unmittelbar schreibbereit ist.

Im selben Aufruf zeigt `recent.boost`, ob die **zuletzt abgeschlossenen**
Zeitfenster zum Ausgangszustand einer bestimmten Schaltrichtung passten.
Der Wert ist eine Momentaufnahme. Er kann bereits wieder null sein, obwohl
`timing.longest_fast_candidate_run` für die Verbindung einen Höchstwert zeigt.

In 0.19.1 muss für `recent.boost` und beide
Vergleiche am Messende jeder gewertete
Umlauf eine eigene Meldung `00C9` mit zwei gültigen Lüfterdrehzahlen
über 0 und bis einschließlich 10.000 U/min enthalten. Die Stellwerte
aus `00D7` allein belegen keinen laufenden Lüfter. Bei Stillstand oder
ungültiger Drehzahl nennt `mismatch_field` den betroffenen Lüfter
(`fan_supply_rpm` oder `fan_extract_rpm`). Die reinen Zeitmessungen
bleiben davon unabhängig.

| Feld | Bedeutung |
|---|---|
| `action` | `turn_on` bei passender Ausgangslage Aus mit Stufe 3, `turn_off` bei Ein mit Stufe 4. Ohne gezähltes Fenster leer. |
| `consecutive_closed_slots` | Anzahl direkt aufeinanderfolgender passender Fenster, einschließlich regulärer Folgeanfrage. |
| `mismatch_field` | Der abweichende Messwert, zum Beispiel `rpm` für den Verdichter oder `drive` für die beiden Stellwerte. |
| `status` | Ergebnis der letzten Prüfung gemäß der folgenden Übersicht. |

- `collecting` oder `incomplete` bedeutet, dass noch vollständige Umläufe
  fehlen. `mismatch` unterbricht die Folge sofort, auch mitten im Umlauf.
- `no_delivery`, `non_single` und `sequence_reset` stehen für einen fehlenden
  eindeutigen Empfangszeitpunkt, einen geteilten oder gebündelten Empfang
  bzw. eine unterbrochene Folge.
- `timing` bedeutet, dass die zeitlichen Voraussetzungen fehlen. Bei
  `local_delay` fehlte die lokale Zeitmessung oder eine Frist war verstrichen.
  So führt ein verspäteter Abschluss der lokalen Prüfung ab 1,5 ms
  bei passender Telegrammfolge in beiden Vergleichen zu `local_delay`.
- Bei `awaiting_close` zählt das aktuelle Fenster erst, wenn die nächste
  reguläre Anfrage rechtzeitig eintrifft. `irregular_close` unterbricht die
  Folge. `matched` bedeutet, dass das letzte Fenster vollständig passte.
  `stale` blendet veraltete Treffer aus, auch bei weiter offener Verbindung.
  Nach mehr als 350 ms ohne Empfang gilt das auch für die letzte
  abweichende Messung. `mismatch_field` bleibt dann leer.

Unter `recent.peak_closed_slots.boost` stehen die höchsten Zählerstände für
`turn_on` und `turn_off` getrennt. Es zählen nur abgeschlossene Fenster
aus den letzten zehn Minuten der aktuellen Messreihe. Eine Unterbrechung
der Telegrammfolge beendet die laufende Zählung. Der bisherige Höchstwert
bleibt sichtbar, bis die Fenster aus dem Zeitraum fallen. Zwei getrennte
Folgen mit je zwei Treffern ergeben höchstens zwei. Bei einer neuen
Messreihe beginnen beide Werte wieder bei null. Bei einem Sprung der
Systemzeit verwirft HA für alle Vergleiche auch das gerade offene Fenster
und die laufende Folge. Die Zeitprüfung eines Bedienauftrags nutzt weiterhin
die monotone Uhr.

Ein Beispiel mit `turn_on` und dem Zählerstand 4 bedeutet, dass vier
unbenutzte Fenster bei gleichbleibendem Ausgangszustand beobachtet wurden.
Das ist **keine Schaltfreigabe**. Es sagt nichts über die Vorwahl von
30 Minuten, die Antwort des BDE oder die nächsten Zeitfenster aus.
Jeder echte Auftrag prüft diese Punkte selbst. Er kann auch später passende
Fenster nutzen, sofern alle Fristen eingehalten werden.
[Prüfbedingungen und Mitschnitte](P2_CONTROL_QUALIFICATION.md#zeitfenster-und-anlagenzustand)

### Zeitfenster für den zentralen Sollwert

`recent.target` prüft unabhängig von `recent.boost` dieselben Zeitbedingungen
und liefert dieselben vier Felder. Die Höchstwerte der letzten zehn Minuten
stehen unter `recent.peak_closed_slots.target`. `decrease` setzt einen beobachteten
Sollwert von 21,0 °C voraus, `increase` einen von 20,5 °C. In beiden Fällen
müssen Komfort, Anforderung und Reglerstufe 3, die passenden Stellwerte,
Intensivlüftung Aus, ruhender Verdichter und das bekannte Ventilmuster
zusammenpassen. Zusätzlich muss jeder Umlauf die Raumtemperatur `0226`
zwischen 20,5 und 22,0 °C einschließlich liefern. Ein unzulässiger Wert
führt zu `mismatch_field: room` und unterbricht nur die Sollwertprüfung.

Drei abgeschlossene Fenster passen zur Anzahl der Schritte für Vorabfrage,
Änderung und Rücklesung von `0194`. Der Zähler beschreibt ausschließlich
vergangene Gelegenheiten. Die Diagnose reserviert kein Fenster, sendet keine
Anfrage und setzt kein Bedienrecht voraus. Bestätigt ist eine Änderung erst
mit passender Rücklesung und regelmäßiger Sollwertmeldung `0227`.
[Offline-Nachweis](P2_CONTROL_QUALIFICATION.md#zentraler-sollwert)

#### Sollwertwechsel mit drei vorhandenen Diagnosen prüfen

Für den Referenzfall in Komfort mit Stufe 3 und stehendem Verdichter gibt
es einen [lokalen Vergleich](../tools/verify_bde_target.py). Er benötigt
die HA-Diagnose vor dem ersten Auftrag bei 21,0 °C, nach der bestätigten
Absenkung auf 20,5 °C und nach der bestätigten Rückkehr auf 21,0 °C.
Die freiwillige Ereignisaufnahme muss bereits aktiv gewesen sein. Die
Empfangspuffer zweier aufeinanderfolgender Exporte müssen sich überlappen.
Jeder Puffer umfasst höchstens drei Minuten. Die Dateien enthalten
Rohdaten und sollten lokal bleiben.

```sh
python3 -m tools.verify_bde_target vorher.json abgesenkt.json zurueck.json
```

Der Vergleich liest die Dateien im Projektverzeichnis ohne Verbindung
zu HA oder zur Anlage. Für beide Richtungen prüft er getrennte Aufträge,
Zähler, die Antwort vor der Änderung, die Quittung, den neuen Sollwert
in `0227` und die direkte Rücklesung von `0194`. Die Raumtemperatur
`0226` bleibt ein eigener Messwert.

| Ausgabe | Bedeutung |
|---|---|
| `consistent_measurements panel_check_separate` | Die empfangenen Werte passen zu beiden HA-Aufträgen. Anzeige am BDE und tatsächliche Sendezeitpunkte sind separat zu prüfen. |
| `incomplete` mit Prüfgrund | Der Nachweis ist unvollständig oder widersprüchlich. Das kann auch an einem fehlenden Ausschnitt liegen. |
| `invalid_export` | Mindestens eine Datei ließ sich nicht als HA-Diagnose einlesen. |

### Zeitfenster für Eco Winter

`recent.eco_level` unterscheidet zwei Ausgangslagen. Unter
`recent.peak_closed_slots.eco_level` stehen die jeweiligen Höchstwerte der
letzten zehn Minuten derselben Messreihe.

| Ausgangslage | Anforderung und Reglerstufe | Ansteuerung beider Lüfter |
|---|---:|---:|
| `from_request_2` | 2 | jeweils 40 % |
| `from_request_3` | 3 | jeweils 52 % |

Zusätzlich müssen Eco Winter, 21,0 °C Solltemperatur, Intensivlüftung Aus,
Verdichterstillstand und das geprüfte Ventilmuster im selben Umlauf vorliegen.
Weicht die Reglerstufe von der Anforderung ab, endet die laufende Zählung.
Auch ein Wechsel zwischen 2 und 3 erfordert eine neue vollständige Folge.

Der Vergleich kann die im BDE gespeicherte Wahl zwischen Feststufe und
Automatik nicht feststellen. Hierfür braucht HA eine eigene Bestätigung
von `0196`. Es gibt keine automatische Abfrage und keine Bedienfreigabe.
[Eco-Auswahl und Luftstufenvergleich](P2_CONTROL_QUALIFICATION.md#eco-auswahl-und-luftstufenvergleich)

### Offene P2-Aufträge ab 0.19

`bde_controls.rejected_inputs` benennt bei Bedarf die Messwerte, deren
letzte reguläre Meldung ungültig war. Das betrifft Betriebsart, angeforderte
Stufe, Intensivlüftung, Verdichterdrehzahl, Sollwert und Raumtemperatur.
Bei Lüfterdrehzahlen (`00C9`) und Stellwerten (`00D7`) erfasst HA Zuluft
und Abluft getrennt. Ein früherer Messwert kann als Sensor noch sichtbar
sein und in `fresh_keys` stehen. Braucht ein Auftrag oder eine Prüfung
dieses Feld, muss es erneut gültig eintreffen. Auch eine direkte Antwort
auf `0194` ersetzt hier keine gültige `0227`-Meldung.

Bei `118000/01F8` mit dem Wert `FFFFFFFF` bleibt das Rohwort einsehbar.
HA wertet es weder als Ein noch als Aus. Auch für die Auftragsbestätigung
und den Abgleich fehlt damit eine eindeutige Rückmeldung. Dieser Grenzfall
wurde synthetisch geprüft. Eine Bedeutung als Fehlercode des Herstellers
ist nicht belegt.

`already_current` nennt die zuletzt ohne Senden erfüllte Einstellung, bis
ein neuer Auftrag startet oder der Eintrag neu geladen wird. `operation_id`,
`previous` und `requested` kennzeichnen den letzten gespeicherten Auftrag.
`missing_confirmation` gibt den ersten noch offenen Prüfschritt an.
`acknowledgement` steht für die Quittung, `readback` für die direkte
Rücklesung, `cyclic_values` für die regelmäßigen Meldungen einschließlich
Reglerstufe. Bei `unknown` ist etwa nach einem abrupten Neustart unklar,
wie weit der Auftrag gekommen ist.

Wenn HA ein vorbereitetes Telegramm unmittelbar vor der lokalen Übergabe
zurückhält, zeigen der **BDE-Auftragsstatus** und die Diagnose zwei
zusätzliche Angaben zum betreffenden Auftrag.

| Feld | Bedeutung |
|---|---|
| `abort_step` | `prerequisite` für die zusätzliche Vorabfrage, `baseline` für das Lesen des Ausgangswerts, `set` für den Stellbefehl oder `readback` für die Rückfrage |
| `abort_reason` | `previous_processing` für verspätete Verarbeitung, `no_empty_sample` für eine fehlende Prüfung mit leerem Eingang, `timing_order` für widersprüchliche Zeitstempel, `pending_input` für wartende Daten, `transport_not_ready` für fehlende Sendebereitschaft oder `time_budget` für eine verletzte Zeitgrenze |

Bei `abort_step: set` hat HA den Stellbefehl zurückgehalten. Bei
`abort_step: readback` hat HA den Stellbefehl bereits übergeben. Die
Wirkung bleibt bis zum Abgleich offen. Auch eine ausgebliebene Antwort
kann zu `missing_confirmation: readback` führen. In diesem Fall fehlt
ein Beleg für eine lokal zurückgehaltene Rückfrage.

Die beiden Angaben gehören zur gespeicherten Auftragskennung. Beim
passiven Abgleich bleiben sie erhalten. Der Status einer bereits
erfüllten Anforderung zeigt sie nicht mehr. Der Diagnosedownload
beschreibt weiter den letzten gespeicherten Auftrag. Unter
`bde_controls.handoff_rejections` zählt HA die zurückgehaltenen
Telegramme je Schritt und Grund. Beim Neuladen des Eintrags entfallen
diese Zusatzangaben und Zähler. Die gespeicherte Auftragssperre bleibt
erhalten.

**Welche Frist hat HA verpasst?** In 0.19.1
enthält der Diagnosedownload bei `time_budget` zusätzlich
`bde_controls.handoff_budget`. Ältere Exporte lassen die Ursache offen.
In `limits` können mehrere Grenzen desselben Schritts stehen.

| Eintrag | Bedeutung |
|---|---|
| `late_at_delivery` | Bereits bei der TCP-Übergabe an HA waren seit der letzten Prüfung mit leerem Eingang mindestens 1,5 ms vergangen. |
| `late_at_dispatch` | Die 1,5 ms waren beim Fortsetzen der Verarbeitung erreicht. |
| `late_at_check` | Erst bei der abschließenden Prüfung war die Zeit aufgebraucht. |
| `prerequisite_expired`, `baseline_expired` | Beim Stellschritt lag der Beginn aller Vorabfragen über 30 s oder die letzte Vorabfrage über 11 s zurück. |
| `confirmation_reserve` | Für die Bestätigung nach dem Stellschritt blieben weniger als 22 s. |
| `operation_deadline` | Die Gesamtfrist des Auftrags war abgelaufen. |
| `invalid_order`, `step_unavailable` | Die Zeitfolge war unbrauchbar oder es gab keine gültige Frist mehr für diesen Schritt. Die Einzelzeiten fehlen. |

`elapsed_us` enthält die Zeiten **in Mikrosekunden** für diesen einen
Versuch. `before_delivery` reicht von der letzten Prüfung mit leerem
Eingang bis zur Übergabe an HA, `queue` bis zum Beginn der Auswertung
und `check` bis zur letzten Prüfung. `total` ist die Summe. Der erste
Abschnitt ist eine Obergrenze für die lokale Wartezeit. Die Messung
bestimmt weder die Laufzeit am Bus noch die Ursache einer Verzögerung.
Die Zeitgrenzen gelten vor der Rundung.

Beim Abbruch vor dem Ausschaltbefehl kann die Intensivlüftung weiterlaufen.
Den Zustand am BDE prüfen und die Lüftung bei Bedarf dort beenden.
Bei einer erkannten Gegenbedienung gilt die Auswahl am BDE.

`bde_controls.reservations_started` zählt seit dem Laden des Eintrags
jeden begonnenen Versuch, einen BDE-Auftrag im Journal zu sichern. Dazu
gehören ein Speicherfehler und ein Abbruch vor der ersten Vorabfrage.
Bereits erfüllte Wünsche und Ablehnungen vor diesem Schritt erhöhen
den Zähler nicht. Der Zähler allein belegt keine Übertragung.

Bei `blocked: true` bleiben Bedienung und Uhrenabgleich der P2 gesperrt.
Die normalen Sensoren und Aufnahmen laufen weiter. Hinweise stehen unter
**Einstellungen → System → Reparaturen**. Home Assistant wiederholt den
Auftrag auch nach einem Neustart nicht.
Solange HA noch empfangene Bytes verarbeiten muss oder ein Telegramm nur
teilweise vorliegt, bleibt die Sperre auch beim manuellen Abgleich bestehen. Erst nach vollständigem Empfang lässt sich
prüfen, ob eine Gegenmeldung vorliegt.

- Bei Betriebsart, Komfort-Sollwert oder Intensivlüftung wartet HA auf drei
  vollständige, übereinstimmende Zyklen derselben P2. Der Sollwert braucht
  Komfort. Für die Intensivlüftung akzeptiert HA in Komfort Ein oder Aus.
  Ab 0.19.2 kann die gebundene P2 nach einem Wechsel am BDE zu Eco Winter
  auch **Aus** melden, wenn Anforderung und Regler übereinstimmend Stufe
  2 oder 3 zeigen. Der BDE-Auftragsstatus zeigt bei `reconciled` das
  ursprüngliche Ziel (`boost_request`) und den Zustand beim Abgleich
  (`boost_observed`). Beide können voneinander abweichen. Den aktuellen
  Zustand findest du unter **Intensivlüftung aktiv**.
- Bei einer offenen Eco-Feststufe zeigt die Anforderung allein die
  gespeicherte Auswahl nicht sicher an. In beiden Eco-Modi kann der Abgleich
  automatisch gelingen, wenn HA direkt vom BDE die gespeicherte Stufe 1 bis 4
  empfängt und die regelmäßigen Meldungen davor und danach dazu passen.
  `resolution: panel` kennzeichnet diesen [passiven Abgleich](P2_CONTROL_QUALIFICATION.md#automatischer-abgleich-der-eco-feststufe).
  HA fordert dafür keine Antwort an.
- Bleibt die Eco-Stufe offen, im Luftstufenmenü im aktiven Eco-Modus die
  **gespeicherte feste Stufe** ablesen. Ein Administrator kann unter
  **Entwicklerwerkzeuge → Aktionen** mit
  `proxon_hesp.reconcile_bde_eco_level` den betroffenen Eintrag, die
  Auftrags-ID aus dem Reparaturhinweis und die abgelesene Feststufe 1 bis 4 angeben.
  Anforderung und Reglerstufe müssen mit der Auswahl übereinstimmen und
  die Intensivlüftung muss aus sein. Die vier Meldungen zu Betriebsart,
  Anforderung, Reglerstufe und Intensivlüftung müssen jeweils jünger
  als sechs Sekunden sein. Bei Auto, abweichender
  Stufe oder Unsicherheit die Sperre bestehen lassen. Eine widersprüchliche
  oder ungültige `0196` sperrt den Abgleich auch dann, wenn die erste
  Anforderung nach dem Neustart erst später eintrifft. Die Anzeige kann
  dabei bereits leer sein. Die Sperrwirkung der Antwort endet bei einer
  neuen passenden Antwort, einem ausdrücklich anderen Modus, einem
  Verbindungswechsel oder nach 30 Sekunden. Das allein schließt den
  offenen Auftrag nicht ab.
- Bei `storage_error: true` Speicherplatz, Zugriffsrechte und Sicherung
  prüfen. Bei geänderter Zuordnung zuerst den ursprünglichen Eintrag und
  Gateway-Anschluss prüfen. Bei `clock.journal_error` gilt das auch für
  die Uhr. Zum Auftragsordner gehört ab der ersten neuen Reservierung
  eine getrennt gespeicherte Markierung. Bei einer unvollständigen
  Rücksicherung [beide Dateien mit der aktuellen Sicherung vergleichen](CONTROL_UPGRADE.md#p2-aufträge-vor-dem-rückweg-vergleichen).
  Weder das Protokoll noch die Markierung zum Entsperren löschen.

Nach der Klärung zeigt `resolution` die Methode. `passive` steht für
regelmäßige Meldungen, `panel` für die zusätzlich bestätigte gespeicherte
Eco-Stufe und `manual` für den Abgleich mit der am BDE abgelesenen Auswahl.
`observed` enthält den dabei abgeglichenen Wert. Der frühere Status bleibt
`unconfirmed`.
Der Abgleich selbst sendet nichts und erhöht keinen Bestätigungszähler.
Die T300 hat einen [eigenen Abgleich](T300_WRITE_ACCEPTANCE.md).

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

Bei allen direkten BDE-Antworten zählt die Zeit ab der Übergabe
an HA. Eine Verzögerung bis zur Verarbeitung verlängert die 30 Sekunden
nicht. Verteilt sich die Antwort auf mehrere Lesevorgänge oder fehlt ein
eindeutiger Empfangszeitpunkt, entfällt nur der betreffende Diagnosewert.
Vollständige nachfolgende Antworten bleiben einzeln auswertbar. Die
Empfangszähler und die Rohaufnahmen erfassen die Daten weiterhin.

`statistics.bde_boost_replies` zählt gültige Antworten mit der Kennung
`124000`, Datenpunkt `019A` und genau einem Byte `00` oder `01`. Der Zähler
läuft unabhängig von der Geräteauswahl. Diese Antworten zählen separat
von `accepted` und verlängern die Empfangsfrist der übrigen Daten nicht.

## Zeitstatus und Sollwert

Mit ausgewählter P2-Referenzanzeige zeigt `bde_boost_timer` den Stand
der Zeitschätzung. Die zugehörigen [optionalen Sensoren](GETTING_STARTED.md#zeit-der-intensivlüftung-anzeigen)
lösen keine Geräteabfrage aus.

| Zeitstatus | Restzeit in Minuten | Grundlage |
|---|---|---|
| Aus | 0 | Frisches Aus in `01F8` |
| Aktiv · Restzeit geschätzt | Auf volle Minuten aufgerundet | Bestätigter Start über HA und bekannte Dauer beim Start |
| Aktiv · Restzeit unbekannt | Unbekannt | Ein liegt vor, aber Start, Vorwahl oder zeitlicher Verlauf sind ungesichert |
| Nicht verfügbar | Nicht verfügbar | Keine frische Meldung, keine Verbindung oder P2-Referenzanzeige abgewählt |

Die Schätzung beginnt bei der ersten regelmäßigen Ein-Meldung nach dem
Stellbefehl. Erst nach Rücklesung und Bestätigung wird sie sichtbar.
`duration_at_start_minutes` hält die Vorwahl dieses Laufs fest.
Das separate Attribut `preset_readback_minutes` zeigt die zuletzt
zurückgelesene Vorwahl, solange die Antwort weniger als 30 Sekunden
alt ist. Es erscheint auch bei ausgeschalteter Intensivlüftung.
Nach erneuter Auswahl des Bedienteils braucht HA eine neue Antwort.
Verwirft HA eine unbekannte Vorwahl, kann eine verspätet verarbeitete
Antwort mit älterem Empfangszeitpunkt den alten Wert nicht zurückbringen.
Nach Ablauf dieser Frist bleibt die beim Start bestätigte Dauer
des laufenden Timers erhalten. Eine erneute bestätigte Vorwahl
verlängert ihn nicht. Eine unbekannte Vorwahl,
ein Widerspruch, ein Neustart oder mehr als 6,5 Sekunden zwischen zwei
`01F8`-Meldungen verwerfen die Schätzung. Auch am rechnerischen Ende
wartet HA auf ein gemeldetes Aus. Es wird kein Abschaltbefehl ausgelöst.

Entscheidend ist der Abstand beim Empfang. Eine verzögerte Verarbeitung
darf eine Lücke nicht verkürzen. Fehlt bei `01F8` ein eindeutiger
Empfangszeitpunkt oder ist die Meldung bei der Verarbeitung schon älter
als 6,5 Sekunden, endet die laufende Zeitmessung. Auch ein auf mehrere
Lesevorgänge verteiltes `01F8` beendet die Zeitmessung. Ein gültiges
Ein oder Aus bleibt dabei als Schaltzustand sichtbar. Bei lückenlosen Meldungen
bleibt die bestätigte Startdauer auch nach einer unbekannten Vorwahl oder
nach dem rechnerischen Ende ablesbar. Die Restzeit bleibt dann unbekannt,
selbst wenn später erneut eine bekannte Vorwahl eintrifft.
Das gilt auch, wenn während der Speicherung des Auftragsergebnisses eine
unbekannte Vorwahl eintrifft. Nur ein erfolgreich bestätigter Auftrag darf
demselben ununterbrochenen Lauf die geprüfte Startdauer zuordnen.

Geht noch während der Speicherung ein Aus ein, darf die bereits bestätigte
Startdauer im abgeschlossenen Lauf unter
`bde_boost_last_run.confirmed_start_minutes` erscheinen. Dazu muss die
Bestätigung zeitlich vor der ersten widersprechenden Meldung liegen und
die Speicherung erfolgreich sein. Fordert das BDE schon vor dem Aus wieder
Stufe 3 an, endet die Schätzung sofort. Bis zur Aus-Meldung bleibt die
Restzeit unbekannt, danach beträgt sie null. Ein neuer Start braucht seinen
eigenen Nachweis.

Die Empfangsreihenfolge zählt auch über mehrere Datenpunkte hinweg. Wird
nach einer neueren Rückmeldung zur Vorwahl, Betriebsart oder Intensivlüftung
eine ältere Meldung verarbeitet, beginnt die Zeitmessung erst wieder mit
einem neu beobachteten Start. So kann eine verspätete Vorwahl keinem
falschen Lauf zugerechnet werden. Meldungen aus derselben TCP-Übergabe
dürfen denselben Zeitstempel tragen.

Eine verspätete Bestätigung zählt nur für den ursprünglich beobachteten
Start. Schaltet jemand am BDE zwischendurch aus und wieder ein, erhält der
neue Lauf keine Restzeit aus dem alten Auftrag. Bei einem Rücksprung der
lokalen Zeitmessung entfällt die Schätzung. Dabei zählt auch die jüngste
direkte Antwort auf `019A`, etwa während HA noch die Bestätigung speichert.
Nur die regelmäßige Meldung verlängert die zulässige Beobachtungszeit.
Die Anzeige wechselt an der
vollen Minute, gerechnet ab der ersten Ein-Meldung.

Eine andere Betriebsart als Komfort oder eine Anforderung ungleich 4
verwirft die Schätzung auch bei einer direkten BDE-Antwort auf `0191`
oder `019D`. Die Reglerstufe `0192` darf verzögert folgen. Die gespeicherte
Eco-Stufe `0196` darf abweichen. Eine Anforderung der Stufe 4 allein
startet weder die Anzeige „Ein“ noch eine Restzeit.

### Letzten Lauf der Intensivlüftung vergleichen

Eine manuelle Rohaufnahme endet spätestens nach zehn Minuten. Für längere
Läufe enthält der Diagnosedownload bei ausgewählter P2-Referenzanzeige
unter `bde_boost_last_run` eine Zusammenfassung. Nach dem Wechsel auf **Aus**
die Diagnose vor dem nächsten Start sichern. Der Empfänger führt nur
wenige Zähler und Zeitpunkte im Arbeitsspeicher. Er verlängert keine Aufnahme
und speichert dafür weder Telegramme noch Uhrzeiten auf dem Datenträger.

| Feld | Bedeutung |
|---|---|
| `on_reports`, `longest_flag_interval_s` | Anzahl der Ein-Meldungen und größter Abstand aller aufeinanderfolgenden Meldungen einschließlich der beiden begrenzenden Aus-Meldungen |
| `first_on_to_first_off_s` | Sekunden zwischen dem ersten Ein und dem ersten folgenden Aus |
| `first_on_to_last_on_s`, `preceding_off_to_first_off_s` | Abstände zwischen den beiden äußeren Ein-Meldungen und den beiden umgebenden Aus-Meldungen. Bei nur einem Ein ist der erste Abstand null. |
| `preset_before_start_minutes` | Eine während Aus empfangene, beim ersten Ein weniger als 30 Sekunden alte Vorwahl. Die zeitliche Nähe allein genügt für keine Restzeitschätzung. |
| `confirmed_start_minutes` | Beim bestätigten Einschalten über HA geprüfte Dauer. Bleibt ohne Bestätigung leer, auch bei einer passenden Vorwahl. |
| `preset_replies_during_run`, `unmapped_presets_during_run` | Zahl der während des Laufs empfangenen direkten Dauerantworten und davon die Zahl der unzugeordneten Werte |

Ein Fehler in Länge oder Prüfsumme von `0195` verwirft die Schätzung,
ohne einen der beiden Antwortzähler zu erhöhen. Die bestätigte Dauer
beim Start bleibt erhalten. Eine über mehrere Blöcke verteilte gültige
Antwort zählt nach dem Zusammensetzen einmal. Ein gültiger, unbekannter
Wert zählt dabei auch als unzugeordnet.

Die Auswertung erfordert die Folge Aus → Ein → … → Aus auf `01F8` mit
getrennten Empfangszeitpunkten und höchstens 6,5 Sekunden Abstand. Fehlt
ein Rand, kommen mehrere Meldungen in einem Empfangsblock an oder reißt
die Folge ab, bleibt der Bericht leer. Bei einem neuen Start, einer
Unterbrechung der Folge, Verbindungswechsel, Neustart oder Abwahl der
P2-Anzeige entfällt er. Die Abstände beschreiben den Empfang in HA.
Ob der Lauf automatisch oder durch Bedienung endete, muss separat am
Gerät festgestellt werden. Die Zusammenfassung steuert keinen Auftrag
und startet keinen Countdown.

Die direkte BDE-Antwort `019A` kann der regelmäßigen Meldung `01F8`
vorauseilen. Bei einem direkten Ein endet bereits die Zuordnung zur
Vorwahl. Erst das zyklische Ein beginnt den Laufbericht. Eine Antwort
auf `0195` dazwischen ändert weder die frühere Vorwahl noch ihr Alter.
Bei einem direkten Aus endet die Zuordnung zum laufenden Durchgang.
Erst nach dem zyklischen Aus kann eine neue Antwort als Vorwahl für den
nächsten Start zählen. In der [Archivauswertung](../tools/audit_bde_boost.py)
zählen Antworten in beiden Übergängen als `unassigned`. Sie bleiben als
einzelne Rücklesungen sichtbar. Allein eine bestätigte HA-Einschaltung kann die Dauer
für die Restzeitschätzung liefern. Kehrt der Zustand vor dem zyklischen
Ein um oder ist die direkte Antwort unverständlich,
verwirft HA die Zuordnung. So erhalten zwei kurze Läufe keine gemeinsame
Dauer. Ein neuer direkter Start entfernt den alten Bericht sofort.
[Tests der unterbrochenen Läufe](../tests/test_boost_disconnect_timing.py)

### Passt die Laufzeit zur Vorwahl?

`bde_boost_duration_comparison` gehört zum selben abgeschlossenen Lauf
wie `bde_boost_last_run`. Beide Felder sind leer, solange der Lauf noch
aktiv ist oder die vollständige Meldungsfolge fehlt.

| Feld | So liest du den Vergleich |
|---|---|
| `basis` | `confirmed_start` steht für eine beim Einschalten der Intensivlüftung über HA bestätigte Dauer. `observed_preset` steht für eine vor dem Start einzeln empfangene Vorwahl. Bei `unknown` fehlt die Grundlage, bei `conflict` widersprechen sich beide Angaben. |
| `minutes` | Dauer für den Vergleich. Für diese P2 ist bisher nur der Wert 30 belegt. Bei fehlender oder widersprüchlicher Grundlage bleibt das Feld leer. |
| `result` | Bei `shorter` war der Lauf sicher kürzer als die Vorwahl, bei `longer` länger. Bei `compatible` liegt die Vorwahl innerhalb der beobachteten Grenzen. `unknown` erlaubt keine Aussage. |
| `during` | `none` bedeutet keine beobachtete Dauerantwort während des Laufs. `matching` bedeutet durchgängig passend, `different` mindestens eine abweichende bekannte Vorwahl und `uncertain` mindestens eine unklare Antwort. Bei `no_reference` fehlt die Vergleichsbasis. |

Die Zeit zwischen dem ersten und letzten Ein bildet die Untergrenze.
Die Zeit zwischen dem letzten Aus davor und dem ersten Aus danach bildet
die Obergrenze. HA vergleicht beide Zeiten vor dem Runden. Liegen selbst
die beiden Aus-Meldungen nur 45 Sekunden auseinander, ist ein Lauf mit
30 Minuten Vorwahl eindeutig kürzer. Ob jemand ausgeschaltet hat oder
die Steuerung den Lauf beendete, bleibt offen. Der Vergleich ändert
weder die Restzeit noch die Bedienung.

Eine vollständige `0195`-Antwort im selben Empfangsblock wie ein weiteres
Telegramm bleibt im Laufbericht sichtbar. Für den Zeitvergleich zählt die
letzte Vorwahl vor dem Start nur, wenn sie einzeln ankam und zeitlich
eindeutig zuzuordnen ist. Während des Laufs führt eine gemeinsam mit
anderen Telegrammen empfangene Antwort zu `during: uncertain`. Eine beim
HA-Start bestätigte Dauer bleibt dabei gültig.

### Vorwahl über zwei Starts vergleichen

In 0.19.1 enthält die P2-Diagnose zusätzlich
`bde_boost_preset_comparison`. Das hilft bei der Frage, ob eine während
des Betriebs geänderte Vorwahl beim nächsten Start wieder gemeldet wird.
Der Vergleich nutzt nur bereits empfangene Antworten auf `124000/0195/1`.
Er verlängert keine Aufnahme und fragt das BDE nicht ab.

| Feld | Letzte zuordenbare Antwort |
|---|---|
| `before` | Bei Aus vor dem ersten Start, beim zyklischen Ein jünger als 30 Sekunden |
| `last_during` | Während dieses Laufs, vor der Meldung zum Ausschalten |
| `next_before` | Erneut bei Aus, weniger als 30 Sekunden vor dem Folgestart |

Nach einem vollständig beobachteten **Aus → Ein → Aus** erscheinen die
ersten beiden Felder. Beim nächsten zyklischen Ein kommt `next_before`
hinzu. Den Vergleich während dieses zweiten Laufs sichern. Sobald er endet,
ersetzt sein Wertepaar das vorherige. Bei unterbrochenem Empfang, nach
einem Neustart oder nach Abwahl der P2-Referenzanzeige fehlt der Vergleich.

`observed_30` und `observed_35` stehen für die belegten Vorwahlen von
30 und 35 Minuten.
`unconfirmed_120` bezeichnet beispielsweise den empfangenen Code 120.
Die Einheit und die Wirkung dieses Codes sind an der P2 noch offen.
`missing` bedeutet, dass eine zeitlich passende Antwort fehlt.
`ambiguous` kennzeichnet etwa eine beschädigte oder zeitlich uneindeutige
Antwort. Treffen zwei verschiedene Codes gleichzeitig ein oder teilt
sich die Vorwahl einen Zeitstempel mit dem Beginn der Aus-Phase, bleibt
auch die Vorwahl in der Laufzusammenfassung offen. Zwischen einer
vorauseilenden direkten Umschaltung und dem
zugehörigen zyklischen Wechsel bleibt die Zuordnung geschlossen.
Auch eine verspätet verarbeitete ältere Antwort kann eine inzwischen
uneindeutige Vorwahl nicht bestätigen. Der letzte Empfangszeitpunkt
einer geteilten oder gebündelten Antwort dient nur dazu, ältere Werte
auszuschließen. Erst eine neue, eindeutig datierte Antwort kann die
Vorwahl wieder belegen.
Auch zwei gleiche Codes beweisen keine Änderung am Gerät. Die
[Restzeitschätzung](#zeitstatus-und-sollwert) nutzt weiterhin ausschließlich
die beim bestätigten HA-Start geprüfte Dauer.

### Lüfterreaktion bei Intensivlüftung

Bei ausgewählter P2-Referenzanzeige enthält `bde_boost_fan_response` die
zuletzt beobachteten Wechsel von `01F8`. Auch eine Bedienung am BDE kann
diesen Bericht erzeugen. `on` und `off` lassen sich einzeln auswerten.
Für jede Richtung gibt es höchstens vier Zeilen. Eine zeigt die Runde
davor, eine die erste geänderte Meldung und bis zu zwei die Folgerunden
mit gleichem Zustand. Der letzte Datensatz kann noch unvollständig sein.

| Feld | Bedeutung |
|---|---|
| `offset_s`, `active` | Empfangszeit der Meldung in Sekunden relativ zur ersten Änderung in HA und gemeldeter Zustand. Der Zeitversatz null bezeichnet die erste geänderte Meldung, der genaue Schaltzeitpunkt bleibt offen. |
| `requested`, `controller` | Anforderung aus `00E1` und direkt zuordenbare Stufe aus `0208`. Die zweite Spalte kann leer bleiben, wenn die Anzeige zusätzliche Messwerte für eine Zuordnung braucht. |
| `supply_control_raw`, `extract_control_raw` | Ansteuerung beider Lüfter aus `00D7` in der Rohskala. Für die Prozentanzeige gelten die eigenen Prüfungen der Lüfterkennlinien. |
| `supply_rpm`, `extract_rpm`, `compressor_rpm` | Gemessene Drehzahlen von Zuluftlüfter, Abluftlüfter und Verdichter in U/min aus `00C9` und `051C` |
| `conflicting_inputs` | Widersprüchliche Eingangsgrößen derselben Runde. Ihr jeweiliges Feld bleibt leer. |

Die Diagnose ordnet Werte nach Reihenfolge und Empfangszeit zu. Vor
`01F8` liegen höchstens 2,25 Sekunden bis zur Verdichterdrehzahl und
eine Sekunde bis zur Reglerstufe. Danach gilt eine Sekunde für die
Anforderung und zwei Sekunden für die Lüfterwerte. Ein bereits begonnener
neuer Durchlauf schließt den vorigen. Fehlende oder verspätete Werte
bleiben offen. Die Grenzen sind aus der beobachteten Meldereihenfolge
abgeleitet und gelten nur für diesen Vergleich.

Der nächste Wechsel auf Ein ersetzt den bisherigen Vergleich. Bei
Abständen außerhalb von 3,5 bis 6,5 Sekunden zwischen den Meldungen,
fehlender Zeitzuordnung, Verbindungswechsel, Neustart oder Abwahl der
P2-Anzeige entfällt er. Ein geteilter Drehzahlbericht bleibt als Messwert
verfügbar, beendet aber den zeitlichen Vergleich. Die Restzeitschätzung
läuft bei weiterhin eindeutigen `01F8`-Meldungen weiter.
Die Auswertung nutzt ausschließlich den laufenden
Empfang, bleibt im Arbeitsspeicher und erteilt keine Schreibfreigabe.
Die [Auswertung der Mitschnitte](P2_CONTROL_QUALIFICATION.md#lüfterreaktion-im-mitschnitt)
zeigt, weshalb Drehzahlen allein einen Auftrag nicht bestätigen können.

### Bestätigte HA-Aufträge den Lüfterwerten zuordnen

`bde_boost_operations` ergänzt den Lüftervergleich um die bestätigten
HA-Aufträge für `on` und `off`. Die Richtung verweist auf dieselbe
Messreihe in `bde_boost_fan_response`. Voraussetzung ist, dass die erste
geänderte Meldung von `01F8` genau zur beobachteten Änderung gehört und
das Auftragsjournal erfolgreich abgeschlossen wurde. Eine Bedienung am
BDE allein liefert keine HA-Auftragskennung.

- Vergleiche `operation_id` mit der Kennung des jeweiligen Auftrags.
  Nach dem Ausschalten enthält `bde_controls` nur noch den letzten
  Auftrag. Im Vergleich können beide Kennungen erhalten bleiben.
- `preset_minutes` stammt aus der bestätigten Vorwahl `0195`.
  `previous` und `readback` nennen den geprüften Zustand von `019A`
  vor und nach dem Stellversuch.
- `ms_from_set` enthält Millisekunden relativ zur letzten lokalen Prüfung
  unmittelbar vor der Schreibübergabe. Die Empfangszeiten von `preset`
  und `previous` liegen davor. Es folgen Quittung (`acknowledgement`),
  Wechsel von `01F8` (`flag`) und direkte Rücklesung (`readback`).
  `confirmed` ist der Zeitpunkt der vollständigen Protokollbestätigung
  in HA. Er kann deutlich später liegen als die direkte Rücklesung.

Meldet die direkte Antwort `019A` bereits einen Wechsel, wartet der Vergleich
auf die passende zyklische Meldung `01F8`. Eine Gegenmeldung in dieser Zeit
trennt die beiden Läufe. So kann etwa ein kurzes manuelles Aus und Ein
zwischen zwei Meldungen den früheren Ein-Auftrag vom späteren Ausschalten
trennen. Die Quittungen im Auftragsjournal bleiben davon unberührt.

Die Angaben gelten nur für denselben Empfangsabschnitt wie die Lüfterwerte.
Ein neuer Start ersetzt das bisherige Paar. Ein leerer Eintrag lässt die
Zuordnung offen. Zum Prüfen des ursprünglichen Ergebnisses das Journal
heranziehen. Die Zeiten zeigen weder die Ankunft auf dem Bus noch den
Zeitpunkt der sichtbaren Umschaltung am BDE. Die Anzeige separat festhalten.

### Drei Diagnoseexporte zur Intensivlüftung vergleichen

Für den [begleiteten Test mit 30 Minuten Vorwahl](P2_CONTROL_QUALIFICATION.md#erster-begleiteter-ha-test-der-intensivlüftung)
bei stehendem Verdichter gibt es einen lokalen Vergleich. Die drei
Diagnosedateien derselben P2 in dieser Reihenfolge verwenden.

1. Vor dem Einschalten bei Intensivlüftung Aus.
2. Nach bestätigtem Einschalten und zwei vollständigen Folgerunden mit Ein.
3. Nach bestätigtem Ausschalten und zwei vollständigen Folgerunden mit Aus.

Den ersten Export kannst du vor dem Versuch einzeln prüfen.

```sh
python3 tools/verify_bde_boost.py --baseline /pfad/vorher.json
```

`consistent_baseline reception_and_panel_separate` bestätigt nur die
Angaben dieses Exports. Der Prüfer erwartet bereits eine freigegebene
Intensivlüftung. Für die reine Empfangsmessung ist diese Freigabe
unnötig. Empfang, Vorwahl und BDE-Anzeige separat vergleichen.

Bei einer Störung hat die Rückstellung Vorrang. Für einen fehlenden
Export keinen Schaltvorgang wiederholen. Die Dateien können private
Aufnahmen enthalten. Lokal aufbewahren und im Projektverzeichnis ausführen.

```sh
python3 tools/verify_bde_boost.py /pfad/vorher.json /pfad/ein.json /pfad/aus.json
```

Der [Vergleich](../tools/verify_bde_boost.py) liest die Dateien und gibt
nur das Ergebnis und gegebenenfalls den ersten Prüfgrund aus.
Fehlt `bde_boost_fan_state`, `bde_boost_trial_context` oder
`bde_boost_trial_context.flag_changes`, `steady_boost` oder `steady_off` jeweils in
allen drei Dateien, meldet der Prüfer für 0.19.1
`incomplete historical_evidence`. Die älteren Aufnahmen bleiben für
die damals erfassten Messwerte verwendbar.

Bei `incomplete baseline_wait` die beiden Zeitangaben in
`bde_controls.boost_baseline_wait_us` prüfen. Dieses optionale Feld
beschreibt einen ausgelassenen Umlauf vor der Vorabfrage von `019A`
im jeweiligen Auftrag. Zustellung und Wartezeit müssen zusammen das
Zeitfenster von 1,5 ms ausgeschöpft haben. Fehlt im zeitlichen Abstand
von der Dauerabfrage `0195` bis zur Vorabfrage, zum Schalten oder zum
Rücklesen der zusätzliche Umlauf, lautet das Ergebnis `incomplete timing`.
Ältere Exporte ohne dieses Feld bleiben auswertbar. Aus einem
unvollständigen Nachweis folgt kein erneuter Schaltauftrag.

Bei `incomplete flag_changes` die drei Wechselzähler vergleichen. Der
erste Zähler darf größer als null sein. Zwischen aufeinanderfolgenden
Exporten muss er jeweils genau um eins steigen. Zusätzliche Ein- und
Ausschaltvorgänge können sonst in den letzten beiden Lüfterverläufen
unsichtbar bleiben. Ein fehlender Zähler in einem Teil der Exporte
verhindert ebenfalls den Nachweis.

Bei `incomplete trial_context` das Feld `bde_boost_trial_context`
vergleichen. `unconfirmed` muss bei allen drei Exporten leer sein.
Unter `interruptions` dürfen sich die Zähler ab dem ersten Export
für keines der fünf Signale ändern.

| Signal | Bedingung für den begleiteten Versuch |
|---|---|
| `operating_mode` | Komfort über `020A` |
| `target_temperature` | Zentraler Sollwert 21,0 °C über `0227` |
| `raw_006c` | Das für den Versuch belegte Ventilwort `25000000` |
| `fan_supply_rpm`, `fan_extract_rpm` | Beide Lüfter melden über `00C9` eine positive Drehzahl |

Ein späterer passender Wert löscht eine Abweichung im Prüfzeitraum
nicht. Das gilt auch, wenn in einem Empfangsblock auf eine ungültige
Lüfterdrehzahl sofort eine gültige folgt. Die Unterbrechung zählt
für den betroffenen Lüfter, auch wenn der nächste Export bereits
wieder zwei gültige Werte zeigt. Ein Abstand von mehr als 6,5 Sekunden
zwischen gültigen Messungen lässt die Prüfung ebenfalls offen. Direkte Antworten auf
`0191` und `0194` können widersprechen, eine fehlende zyklische Meldung
aber nicht ersetzen. Maßgeblich sind nur die beobachteten Zeitpunkte.
Die Auswertung verändert weder Bedienrechte noch das Auftragsjournal.

Bei `incomplete steady_off` die Stufe und die beiden Lüfteransteuerungen
vor dem Einschalten sowie nach der Rückkehr zur Stufe 3 prüfen. In
`bde_boost_trial_context.steady_off` zählt `rounds` die abgeschlossenen
Aus-Umläufe. `unverified` darf seit dem ersten Export nicht steigen.
`open_conflict` markiert einen Widerspruch im laufenden Umlauf.
Beim Ausschalten darf die Reglerstufe bis zur zweiten Folgemeldung
nachlaufen. Ein späterer Einbruch auf 2 bleibt auch nach der Rückkehr
auf 3 erkennbar.

Bei `incomplete steady_boost` unter `bde_boost_trial_context.steady_boost`
die abgeschlossenen Umläufe prüfen. Die erste Ein-Meldung und ihre beiden
Folgerunden stehen bereits in der Startaufzeichnung. Danach müssen in jeder
Ein-Runde Anforderung und Reglerstufe 4 sowie beide Ansteuerungen 100 %
melden. Erst die nächste Meldung zur Intensivlüftung schließt die Runde ab.

- Zwischen zwei Ein-Meldungen zählen auch zusätzliche, abweichende
  Anforderungen (`00E1`) und Ansteuerungen (`00D7`) außerhalb des kurzen
  Zuordnungsfensters. Eine Direktantwort auf `0192` oder `019D` kann
  widersprechen, aber keine fehlende zyklische Meldung ersetzen. Beim
  Anlaufen darf `0192` noch Stufe 3 zeigen, solange auch der Regler
  Stufe 3 meldet. Eine neue Anforderung unmittelbar vor der ersten
  Aus-Meldung kann bereits zum Ausschalten gehören.
- In den ersten drei Ein-Runden stehen solche Widersprüche unter
  `conflicting_inputs` in der Startaufzeichnung. Spätere Runden
  erhöhen bei einem oder mehreren Widersprüchen einmal `unverified`.
- Im Ein- und Aus-Export muss `unverified` null sein. Ein fehlender oder
  widersprüchlicher Messwert zählt auch bei späterer Erholung.
- Im Aus-Export entspricht `rounds` der Zahl `bde_boost_last_run.on_reports`
  abzüglich der drei Startrunden. Die Zähler vor dem Einschalten können
  zu einem früheren Lauf gehören.
- Fehlt `steady_boost` in allen drei Exporten, lautet das Ergebnis
  `incomplete historical_evidence`. Die vorhandenen Einzelmessungen
  behalten ihren Aussagewert.

Bei `incomplete controller_time` liegt die gespeicherte Bestätigung vor
der zugehörigen Meldung `01F8`. Nach der ersten passenden Reglerstufe
(`0208`) wartet der Auftrag noch auf `01F8`, `00E1` und `00D7`. Aus den
Exportzeiten lässt sich die Untergrenze anhand von `01F8` prüfen.
Zwei Mikrosekunden Toleranz decken die getrennte Rundung der Zeitangaben ab.

Bei `incomplete preset_comparison` muss der letzte Export die beiden
[Vorwahlantworten](#vorwahl-über-zwei-starts-vergleichen) für diesen
Versuch enthalten. `before` vor dem Einschalten und `last_during` vor
dem Ausschalten müssen beide `observed_30` zeigen.

Bei `incomplete handoffs` fehlen die Zähler zurückgehaltener Telegramme
in `bde_controls.handoff_rejections`, sind ungültig oder haben sich geändert.
Auch ein Versuch vor dem ersten gesendeten Byte kann die Messreihe unterbrechen.

Bei `incomplete reservations` prüfen, ob der Zähler `reservations_started` in
allen drei Exporten vorhanden ist und je Wechsel genau um eins steigt.
Die Folge 0 → 1 → 3 weist auf einen zusätzlichen Versuch zwischen der
Ein- und der Aus-Messung hin. Das kann trotz passender Sendezähler
vorkommen, etwa bei einer Gegenmeldung während des Speicherns.

Bei `incomplete compressor` prüfe `bde_boost_compressor` in allen drei
Dateien. Die vier Lüfterrunden je Richtung zeigen nur die Zeit um den
Wechsel. Die zusätzlichen Zähler erfassen auch die Runden dazwischen.
Sie gehören zur selben `bde_boost_series` und beginnen mit ihr neu.

| Feld | Bedeutung |
|---|---|
| `rounds` | Anzahl der abgeschlossenen Runden mit einer Meldung auf `01F8` |
| `running` | Runden mit mindestens einer positiven Verdichterdrehzahl auf `051C` |
| `unverified` | Runden ohne gemeldeten Lauf, in denen eine einzelne verlässliche Nullmessung fehlt |
| `latest_stopped` | Die letzte abgeschlossene Runde belegt eine noch aktuelle Nullmessung. Eine neue positive, ungültige oder doppelte Meldung hebt diesen Befund sofort auf. |

Die Drehzahl darf der Meldung auf `01F8` höchstens 2,25 Sekunden vorausgehen.
Aufeinanderfolgende Drehzahlmessungen müssen 3,5 bis 6,5 Sekunden
auseinanderliegen. Für den Stillstandsversuch muss `latest_stopped`
bei jedem Export wahr sein. Frühere Ereignisse sind zulässig. Ab der
ersten Datei müssen `running` und `unverified` unverändert bleiben.
Auch wenn die Zähler in allen drei Dateien fehlen, bleibt der Nachweis offen.
Was zwischen zwei Messungen passiert, lässt sich daraus nicht ablesen.

| Rückgabe | Aussage |
| --- | --- |
| 0 · `consistent_measurements panel_check_separate` | Die exportierten Messungen passen zum geprüften Ablauf. BDE-Anzeige, tatsächliches Gerät, Komfort, Sollwert und durchgehenden Verdichterstillstand separat belegen. |
| 1 · `incomplete` | Daten fehlen oder widersprechen sich. Bei `pair` den Bezug zum Ein-Auftrag prüfen, bei `counters` zusätzliche Übertragungen oder Verbindungswechsel, bei `rounds`, `feedback`, `controller` oder `fans` die vier Messrunden je Richtung. |
| 2 · `invalid_export` | Datei oder Exportformat unbrauchbar. Erwartet werden vollständige HA-Diagnosedateien mit `data.bde_controls`. |

Bei `incomplete fan_response` fehlt die erwartete Drehzahländerung bei
mindestens einem Lüfter. Das Prüfwerkzeug vergleicht die zweite Folgerunde
mit der Runde vor dem Wechsel. Bei Ein müssen beide Drehzahlen höher sein,
bei Aus niedriger. Direkt beim Umschalten dürfen sie noch nachlaufen.
Der Befund allein weist keinen Lüfterdefekt nach.

Bei `incomplete fresh_feedback` die aktuellen Werte in allen drei Dateien
prüfen. In `bde_boost_fan_state` müssen Anforderung (`requested`) und
Reglerstufe (`controller`) jeweils **3 → 4 → 3** zeigen. Die Reglerstufe
muss aus dem gemeldeten Statuswort stammen (`controller_basis` gleich
`reported_status_word`). Für diesen Versuch muss `bde_controls.panel_options.mode`
jeweils `comfort` sein. Beide Lüfter müssen die Rohstellwerte
5200 → 10000 → 5200 (52 % → 100 % → 52 %) melden.
Fehlende oder unter `bde_controls.rejected_inputs` aufgeführte
Pflichtwerte lassen sich durch gespeicherte Folgerunden nicht ersetzen.

Bei `incomplete reply_counts` die Antwortzähler in `statistics` zwischen
je zwei Exporten vergleichen. Sowohl beim Ein- als auch beim Ausschalten
muss `bde_boost_replies` um zwei steigen (`019A` vor und nach dem Schalten)
und `bde_duration_replies` um eins (`0195` für die Vorwahl). Fehlende
Zähler oder zusätzliche gültige Antworten verhindern den Nachweis eines
isolierten Ablaufs, selbst wenn die Endwerte stimmen. Die Zähler allein
verraten nicht, wer eine zusätzliche Abfrage ausgelöst hat.

Bei `incomplete readback` die noch vorhandenen Direktantworten und die
Vorwahl prüfen. Kurzlebige Antworten dürfen bis zum Export ablaufen.
Eine abweichende Stufe in `0192` oder `019D` widerspricht dem Abschluss
erst dann sicher, wenn die Antwort nach der Bestätigung lag. Der Vergleich
berücksichtigt dazu die auf ganze Sekunden gekürzten Altersangaben und
den Abstand zwischen Rücklesung von `019A` und Bestätigung.
Auch ohne diesen Zeitbezug müssen vorhandene Antworten gültig sein.
Für die direkte Rücklesung der beiden Stufen sind hier 2, 3 und 4
belegt. Die gespeicherte Eco-Auswahl `0196` bleibt davon unabhängig.

Der erste Export muss vor der Vorbereitung des Auftrags entstehen.
`bde_boost_series` ist eine zufällige, nur im Arbeitsspeicher gehaltene
Kennung der laufenden Meldereihe. Alle drei Dateien müssen dieselbe
Kennung enthalten. Bei `incomplete series` gehören sie zu verschiedenen
Abschnitten oder die Zuordnung ist offen. Eine neue Verbindung, eine
unterbrochene Folge von `01F8` oder ein kurzer Gegenwechsel über `019A`
beendet die bisherige Reihe. Die Kennung enthält keine Geräteadresse.

Im ersten Export darf ein früherer Intensivlüftungsauftrag noch
`unconfirmed` sein, wenn der passive Abgleich ein eindeutiges Aus ergeben
hat (`resolution: passive`, `observed: false`) und die Sperre aufgehoben ist.
Der Prüfer verlangt dafür vollständige Auftragsdaten, frische Eingangswerte
ohne Widerspruch und zwei neue Auftragskennungen für Ein und Aus. Ob der
frühere Befehl gewirkt hat, bleibt offen.

Je Richtung müssen Versuch und Bestätigung um eins steigen. Die drei
Abfragen und der einzelne Stellbefehl ergeben im geprüften Ablauf zusammen
47 Bytes. Beide Auftragskennungen müssen verschieden sein. Der Aus-Export
muss den vollständigen Ein-Beleg unverändert enthalten. Für die Reglerstufe
ist ein verzögertes Nachziehen bis zur zweiten Folgerunde zulässig. Die
zeitliche Reihenfolge muss zur Bestätigung und zum Laufbericht passen.
Für beide Lüfter müssen Messwerte über 0 bis 10.000 U/min vorliegen.
Die Stufe ergibt sich aus den Statusmeldungen und Stellwerten.

Bei `incomplete timing` die Abstände zwischen Vorwahl, vorherigem Zustand,
Stellversuch und Rücklesung prüfen. Der kürzeste zulässige Umlauf beträgt
4.750 ms. Der Vergleich berücksichtigt, dass die Antworten bis knapp 60 ms
nach dem Starttelegramm eintreffen und der Stellversuch weniger als 1,5 ms
danach beginnen muss. Er kann die ursprünglichen Empfangszeiten aus diesen
Angaben nicht rekonstruieren.

Bei `incomplete intervals` passen Anzahl, Abstand oder längster Abstand der
Meldungen nicht zu den aufgezeichneten Runden. Bei `incomplete run` auch die
Restzeit prüfen. Bei Aus sind es 0 Minuten, bei laufender Schätzung für die
geprüfte Vorwahl 1 bis 30 ganze Minuten. `incomplete run_time` weist auf
unvereinbare Zeitpunkte hin. Beispielsweise muss bei 29 verbleibenden
Minuten vor dem Ein-Export bereits mindestens eine Minute verstrichen sein.
Der Export mit der Bestätigung und beiden Folgerunden muss vor der
Vorwahlantwort des Ausschaltvorgangs möglich gewesen sein.

### Direkte Antworten zu Vorwahl und Sollwert

Die Diagnosefelder `bde_boost_duration_readback` (`0195`, `minutes`) und
`bde_target_readback` (`0194`, `temperature_c`) zeigen einzelne Antworten
mit `age_seconds`. Die P2 bestätigte 30 und 35 Minuten sowie 20,5 und
21,0 °C. Nach 30 Sekunden, einem verworfenen Wert oder dem Verlust
der Verbindung entfällt die jeweilige Beobachtung. Die separaten Zähler
heißen `statistics.bde_duration_replies` und `statistics.bde_target_replies`.
Der angezeigte zentrale Sollwert stammt weiterhin aus `0227`.

## Luftstufen am Bedienteil

Bei aktivierter Option **BDE-Anzeige für P2-Referenzgerät** enthält der
Diagnoseexport drei getrennte Momentaufnahmen. `level` ist die Stufe zum
Zeitpunkt der Antwort, `age_seconds` ihr Alter in ganzen Sekunden.

| Feld | Bedeutung auf der geprüften P2 | Belegte Stufen |
|---|---|---|
| `bde_controller_fan_level_readback` (`0192`) | Zuletzt vom Regler gemeldete Stufe | 2, 3, 4 |
| `bde_requested_fan_level_readback` (`019D`) | Angeforderte Stufe einschließlich Intensivlüftung | 2, 3, 4 |
| `bde_eco_fan_level_readback` (`0196`) | Gespeicherte Feststufe in beiden Eco-Modi | 1 bis 4 |

Beim Einschalten der Intensivlüftung kann `019D` bereits 4 zeigen, während
`0192` noch 3 meldet. Bei stabiler Intensivlüftung zeigten beide 4 und die
gespeicherte Eco-Stufe blieb 3. Die drei Antworten können aus verschiedenen
Zeitpunkten stammen. [Messungen und Grenzen](BDE_READBACKS.md#p2-fan-level-readbacks)

Die Diagnose fragt das Bedienteil nicht ab. Die gesondert freigegebene
Bedienung der Eco-Stufe kann Antworten auf `0196` auslösen.
`0192` und `019D` bleiben ausschließlich Empfangswerte. Ohne passende Antwort
steht im jeweiligen Feld `null`. Dasselbe gilt ab 30 Sekunden, nach einem
Verbindungsabbruch und bei einem Wechsel der Geräteauswahl. Ein unbekannter
Stufenwert in einer gültigen Antwort verwirft nur die betroffene Beobachtung.
`statistics.bde_fan_replies` zählt die gültigen Stufenantworten unabhängig
von der Geräteauswahl und getrennt von `accepted`.

Die beiden optionalen [Luftstufensensoren](GETTING_STARTED.md#luftstufen-vergleichen)
ab 0.19.0 haben engere Bedingungen als der Diagnoseexport.

- `bde_eco_selection` verwendet nur Antworten auf `0196` aus dem laufenden
  Eco-Modus. Nach 30 Sekunden, einem Moduswechsel, einer
  widersprechenden neuen Anforderung oder einem ungültigen Wert entfällt die
  Zuordnung. Ein Wechsel zu Komfort und zurück erfordert einen neuen Beleg.
  Auch eine zusätzliche identische Anforderung ohne neue Intensivmeldung
  dazwischen macht eine gespeicherte Wahl unklar. Das gilt ebenfalls,
  wenn die Direktantwort zeitlich vor den zugehörigen Meldungen liegt.
  Dieselbe Bestätigung steht im Attribut `stored_level` des Bedienfelds.
  Das Feld selbst verwendet die Anforderung als Ausgangspunkt für eine
  Änderung. Eine fehlende Bestätigung erscheint im Attribut als `null`.
- `fan_level_comparison` vergleicht `00E1` mit dem bestätigten Reglerstatus
  `0208`. `requested_level` und `controller_level` zeigen beide Stufen.
  Für den Vergleich müssen Betriebsart und beide Werte jeweils jünger als
  sechs Sekunden seit Empfang sein. Bei einer verspäteten Rückkehr zu
  Eco Winter genügt eine unveränderte Anforderung nicht zur Bestätigung
  der gespeicherten Wahl. Ein unbekanntes Statuswort, ein bloß abgeleiteter
  Wert oder ein Empfangsausfall unterbricht den Vergleich. Die letzte
  Reglerstufe kann währenddessen noch in ihrer eigenen Entität stehen.
  Der Zustand `matching` oder `different` bezieht sich nur auf die beiden
  Meldungen. Bei zusätzlich bestätigter Eco-Auswahl zeigt
  `stored_level` die Stufe aus `0196`. Das Attribut `selection_match` sagt,
  welche Meldung mit dieser Wahl übereinstimmt. `both` steht für beide,
  `request_only` nur für die Anforderung, `controller_only` nur für den
  Regler und `neither` für keine der beiden. Beide Zusatzattribute entfallen,
  sobald der Vergleich oder die Bestätigung der Auswahl fehlt.

Die [Version 0.19.1](../tests/test_fan_receipt_order.py)
prüft zusätzlich die Reihenfolge beim Empfang. Eine alte Antwort kann eine
neuere Ablehnung der Eco-Auswahl nicht aufheben. Meldungen aus der vorherigen
Betriebsart zählen beim Vergleich nach einem Wechsel nicht mit. Zwischen
zwei identischen Anforderungen zählt nur eine frische, vollständige und
gültige Intensivmeldung (`01F8`).

Die Sensoren fragen das BDE nicht ab und starten keine Korrektur. Ein
direkt empfangener Wert verlängert die Empfangsfrist des Gateways nicht.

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

Erneutes Starten ersetzt die vorherige Aufnahme. **Mitschnitt löschen**
entfernt sie. Beim [Neuladen desselben Eintrags](CONTROL_UPGRADE.md#p2-aufnahmen-beim-neuladen)
bleibt ein gestoppter Mitschnitt im Arbeitsspeicher und in späteren
Diagnoseexporten enthalten. Vor einem Update, Anschlusswechsel oder
HA-Neustart benötigte Aufnahmen herunterladen.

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
Entitätsattributen stehen nur Anzahl und Grenze. Die Markierungen bleiben
zusammen mit der jeweiligen Aufnahme erhalten, auch beim Neuladen desselben
Eintrags im laufenden Home Assistant.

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
passiv bei Verdichterstart und -stopp, bei beiden Wechseln von
Bit 28 aus `0x0208` sowie bei den unten beschriebenen
[Rohbitwechseln](#rohbitwechsel-mit-längerem-fotofenster-ab-0154) auf.
Die Aufnahme funktioniert auch bei deaktivierten [Bit-Entitäten](EXPERIMENTAL.md). Die Bedeutung von Bit 28 bleibt offen. Der Export nennt die
Änderung `status_0208_bit_28_changed`. `active` enthält den neuen Bitzustand
und `raw` die vier Statusbytes in Telegrammreihenfolge.

Für einen Wechsel müssen beide Meldungen beim Auswerten jünger als
30 Sekunden sein. Bei aufgeteilten Telegrammen zählt die Ankunft des
ersten Bytes. Trifft der Rest zu spät ein, löst auch der nächste frische
Wert allein keine Aufnahme aus. Die empfangenen Bytes bleiben im Puffer.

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
  Ausgangsbasis und Vorlaufpuffer. Beim Neuladen desselben Eintrags bleiben
  die bisherigen Fenster erhalten. Ein HA-Neustart verwirft alle Aufnahmen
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

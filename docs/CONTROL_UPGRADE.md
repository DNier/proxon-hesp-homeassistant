# Aufnahmen sichern und einen Versionswechsel prüfen

Diese Anleitung gilt für den Entwicklungsstand nach **0.18.1**. Die beiden
Prüfprogramme arbeiten ausschließlich mit bereits kopierten Dateien.
Sie starten keine Aufnahme und verbinden sich weder mit Home Assistant
noch mit einem Gerät.

## Vor dem Neuladen

1. **Aufträge prüfen.** Eigene Automationen für die Geräte pausieren und
   laufende Aufträge bis zum Ergebnis verfolgen. Offene Vorgänge mit
   Vorgangs-ID und betroffenem Eintrag festhalten. Bei einer Gegenbedienung
   am Gerät gilt der dort gewählte Zustand. Keinen Auftrag erneut senden.
2. **P2 sichern.** Einen laufenden manuellen Mitschnitt mit
   **Mitschnitt stoppen** abschließen. Automatische Ereignisfenster bis
   **Bereit** auslaufen lassen und [Diagnosedaten herunterladen](DIAGNOSTICS.md#diagnosedaten-herunterladen).
   Je Eintrag das vollständige JSON mit Markierungen, aktuellem und
   früheren Ereignisfenstern und verfügbarem Empfangspuffer privat aufbewahren.
   Bei einem neuen Ereignis vor dem Wechsel erneut exportieren. Bereits
   gesicherte Dateien behalten. Vor dem ersten Update von 0.18.1 ist der
   Export auch vor einem Neuladen nötig. Ein HA-Neustart leert bei beiden
   Versionen den Arbeitsspeicher.
3. **T300 sichern.** Eine laufende Aufzeichnung mit
   `proxon_hesp.stop_t300_acquisition` beenden. Die [Aufnahmedateien](T300.md#begrenzte-registerdiagnose)
   `proxon_hesp/t300-<Erfassungskennung>.jsonl` mit Kopf- und Endzeile
   kopieren. Ein Export einzelner Quittungen enthält nur einen Teil davon.
   HA setzt die Aufnahme nach dem Neustart nicht fort.
4. **Datenstand festhalten.** HA-Konfiguration einschließlich Einträgen,
   Optionen, Registrierungen, Bereichen, Heizräumen, Thermostatverweisen
   und Automationen sichern. Das gesamte Verzeichnis `proxon_hesp/` mit
   allen Unterverzeichnissen, Markierungen und Journalen einschließen.
   Für den Verlauf eine konsistente Recorder-Sicherung anlegen.
   Eine externe Datenbank separat sichern. Berechtigungen, Lesepläne,
   Wiederverbindung, Gerätezuordnung und letzte Gerätezähler dokumentieren.
   Den gleichen Stand für den Abgleich aufbewahren.
5. **Kopie prüfen.** Die benötigten Dateien und Messzeiträume einzeln
   zuordnen. Bei einem fehlenden Beleg, einer aktiven Aufnahme oder einem
   unklaren Auftrag den Wechsel zurückstellen. Einen Probelauf in einer
   getrennten Kopie ohne Verbindung zu echten Geräten ausführen.

## P2-Aufnahmen beim Neuladen

Im Entwicklungsstand bleiben manuelle Mitschnitte, Markierungen und die
gespeicherten Ereignisfenster beim Neuladen desselben Eintrags im laufenden
Home Assistant erhalten. Das gilt auch, wenn HA nach dem Aktivieren einer
Entität neu lädt. Eine unterbrochene Aufnahme mit Daten endet mit
`disconnected`. Der Vorlauf für spätere Ereignisse beginnt neu. Auch nach
einem fehlgeschlagenen Laden steht die Aufnahme beim nächsten erfolgreichen
Laden desselben Eintrags wieder zur Verfügung.

Beim Ändern der Adresse oder des Ports im Dialog **Neu konfigurieren**
verhindert eine laufende Aufnahme den Wechsel. Sind Mitschnitte,
Ereignisfenster oder ein Empfangspuffer vorhanden, fragt HA nach der
Sicherung. Die Bestätigung erstellt keine Kopie. Lade die Diagnosedaten
herunter und prüfe sie vorher. Kommt ein weiteres Aufnahmefenster hinzu,
ist eine neue Bestätigung nötig. Fortlaufende Daten im begrenzten
Empfangspuffer können bis zum Wechsel weiter eintreffen.

Nach einem Anschlusswechsel, dem Entfernen des Eintrags oder einem
HA-Neustart sind die bisherigen Aufnahmen nur in eigenen Exporten verfügbar.
Die Integration speichert dafür keine Rohdaten auf der Festplatte.

## Dateien offline prüfen

Im Projektverzeichnis mit installierter Entwicklungsumgebung und Python 3.14
die beiden Dateinamen durch die Pfade zu den privaten Kopien ersetzen.

```sh
.venv/bin/python -m tools.verify_hesp_archive /pfad/zur/p2-diagnose.json
.venv/bin/python -m tools.verify_t300_archive /pfad/zur/t300-aufnahme.jsonl
```

| Rückgabewert | Was das Ergebnis bedeutet |
|---|---|
| 0 | Die vorhandenen Daten sind lesbar und die geprüften Strukturen vollständig. Warnungen und den benötigten Zeitraum prüfen. |
| 1 | Lesbarer Zwischenstand oder Teilaufnahme. Die Gründe unter `reasons` prüfen und den fehlenden Teil möglichst aus einem weiteren Export sichern. |
| 2 | Datei unlesbar, beschädigt oder in einem nicht unterstützten Format. Original behalten und Kopie prüfen. |

Der [HESP-Prüfer](../tools/verify_hesp_archive.py) vergleicht die
Aufnahmeformate 3 und den passiven Puffer im Format 1. Er zählt
Empfangsblöcke, Telegramme, Markierungen und Ereignisse.
`event_overwritten` meldet, dass ein älteres Fenster im Geräteeintrag
verdrängt wurde. Es kann in einer früheren Datei enthalten sein.
`event_recording` steht für ein laufendes Ereignis. Ein mit
`event_disconnected` beendetes Fenster bleibt eine Teilaufnahme.
`passive_partial_snapshot` weist auf den begrenzten Empfangspuffer hin.
Der Prüfer erkennt auch Markierungen und Auslöser nach Ablauf des jeweiligen
Zeitfensters, einen fehlenden ersten Block bei ausgewiesenem Vorlauf sowie
widersprüchliche Zeitangaben im Empfangspuffer. Erreicht eine Aufnahme
genau das Byte- oder Blocklimit, ist ein angeblicher regulärer Stopp
widersprüchlich. Der Prüfer meldet sie als Teilaufnahme mit dem Zusatz
`unreported_limit` für die manuelle, aktuelle oder archivierte Aufnahme.

Der [T300-Prüfer](../tools/verify_t300_archive.py) unterscheidet
Einzelregister und Leseblöcke. Er prüft Sequenz, Abfragegruppen, Zähler
und Abschluss. Bei `open_or_interrupted` fehlt die Endzeile. Ein
Zwischenstand und ein harter Abbruch lassen sich so allein nicht unterscheiden.
`complete_with_errors` heißt, dass Lesefehler korrekt mitgesichert wurden.
Für fehlende Antworten gibt es keine Messwerte.
Abgebrochene Abfragen, unvollständige Doppelablesungen und Widersprüche
zwischen Einzelbelegen und Abschluss verhindern die Freigabe. Belegt die
erste vollständige Runde bei Einzelabfragen eine zusätzliche D04-Lesung,
muss diese auch in den weiteren Runden vorliegen. Andernfalls meldet der
Prüfer `incomplete_d04_control`. Die seltenere optionale H25-Abfrage darf
zwischen ihren vorgesehenen Zeitpunkten fehlen.
`long_poll_interval` weist auf eine Pause von mehr als 90 Sekunden hin.
Prüfe den Zeitraum separat. Eine Pause allein belegt keinen Datenverlust.
Das Schreibjournal `t300-writes-<entry_id>.jsonl` hat ein anderes Format.

Beide Programme geben nur Kennzahlen und feste Statuscodes aus. Sie können
weder die Herkunft einer Datei noch lückenlosen Empfang, den Inhalt anderer
Dateien oder die Vollständigkeit des HA-Verlaufs bestätigen.

## Rückweg vorbereiten

**Das aktuelle Journal hat Vorrang.** Bei der Rückkehr zur vorherigen
Integration die zuletzt gültigen Daten behalten. Ein älterer Stand kann
offene Aufträge, neue Messwerte oder eine bereits erteilte Quittung verlieren.
Bei fehlenden Dateien, abweichender Gerätebindung oder inkompatibler
Journalversion die Bedienung gesperrt lassen. Ein leeres Ersatzverzeichnis
kann wie eine Erstinstallation aussehen.

- **P2.** Die Verzeichnisse `bde-<entry_id>/` und `clock-<entry_id>/`
  unter `proxon_hesp/` jeweils mit `latest.json` erhalten. Dazu gehören die
  daneben gespeicherten Dateien `p2-bde-<entry_id>.operation` und
  `p2-clock-<entry_id>.operation`, sobald sie angelegt wurden. Beide Paare
  vor dem Rückweg [mit der aktuellen Sicherung vergleichen](#p2-aufträge-vor-dem-rückweg-vergleichen).
  0.18.1 kennt diese Sperren noch nicht. Bei
  `bde_controls.blocked`, `bde_controls.storage_error`, `clock.unresolved`
  oder `clock.journal_error` zuerst [den offenen Vorgang klären](DIAGNOSTICS.md#offene-p2-aufträge-ab-019).
  Vor dem Rückweg die BDE-Berechtigung **Betriebsart** entziehen und die
  übrigen Rechte prüfen. 0.18.1 kann mit gespeicherter Berechtigung wieder
  zwischen Komfort und Eco Winter wechseln. Dort fehlt die heutige
  [Sperre bei ungeklärten Wärme- und Kühlfreigaben](DIAGNOSTICS.md#betriebsart-und-freigaben).
  Beide Uhrenautomatiken auf **Aus** stellen und die
  [gespeicherten Werte](DIAGNOSTICS.md#gespeicherte-uhrenoptionen) prüfen.
  Das Deaktivieren einer Entität allein ändert die Einstellung nicht.
  Bei ungeklärten Optionen oder einem geänderten Anschluss den Rückweg
  abbrechen. Die ältere Version kann ihr unbekannte Freigaben unverändert
  speichern. Während des Rückwegs Anschluss und Referenzprofil beibehalten.
- **T300.** `t300-write-guard-created-<entry_id>.json`,
  `t300-writes-<entry_id>.jsonl` und die Markierung in den Optionen
  zusammen erhalten. Vorher die [Rechte der Zielversion](T300_CONTROL_QUALIFICATION.md#welche-rechte-in-0181-wirken)
  prüfen. Insbesondere können alte D06-Minutenfreigaben wieder wirksam
  werden. Der neue Einzeldialog speichert als Grundlage das erweiterte
  Leseprofil, sodass 0.18.1 die Auswahl nur lesend öffnet. Bei einem
  offenen T300-Auftrag ausschließlich eine Version verwenden, die diesen
  Vorgang einlesen und sperren kann. Den [lesenden Abgleich](T300.md#offene-aufträge-im-leseprofil-klären)
  ausdrücklich aufrufen. Eine inzwischen passende Uhrzeit allein belegt
  keine frühere Änderung.

**Nach einem Profilwechsel in 0.18.1** können gespeicherte T300-Einzelrechte
dem alten Profil widersprechen. Die Integration verweigert dann den normalen
Start. Sind beide Teile einzeln gültig und die Kombination als Rückwechsel
erkennbar, bietet **Konfigurieren → T300 · Lesebetrieb wiederherstellen**
eine ausdrückliche Bestätigung an. Sie entfernt sämtliche Bedienrechte.
Das passende Leseprofil, die Lesesperre und das Auftragsjournal bleiben
erhalten. Bei einem aktiven Eintrag ohne Lesesperre kann der reguläre
Empfang wieder anlaufen. Beschädigte Optionen oder fehlende Journale
müssen getrennt geklärt werden. [Prüffälle](../tests/test_t300_rollback_options.py)

### P2-Aufträge vor dem Rückweg vergleichen

Jedes Journal enthält den letzten Auftrag. Bei einer neuen Reservierung
speichert die Integration seine Kennung zusätzlich außerhalb des jeweiligen
Auftragsordners. Das geschieht vor dem ersten möglichen Stellbefehl. Fehlt
bei einem solchen Paar ein Teil oder passen die Kennungen nicht zusammen,
bleibt die Bedienung gesperrt. Ältere Journale ohne Markierung erhalten diese
erst bei der nächsten regulären Aktualisierung.

**Auch ein vollständiges Dateipaar kann veraltet sein.** Wer beide Dateien
aus demselben alten Stand zurückspielt, kann einen neueren offenen Auftrag
oder die heutige Uhrkorrektur verlieren. Deshalb vor dem Wechsel die jüngste
vertrauenswürdige Kopie getrennt sichern. Die beiden unabhängigen, ruhenden
Verzeichnisse samt privaten Dateirechten in dieser Reihenfolge prüfen.

```sh
.venv/bin/python -m tools.verify_p2_continuity /pfad/aktuell/proxon_hesp /pfad/rueckweg/proxon_hesp
```

| Rückgabewert | Bedeutung |
|---|---|
| 0 | Alle vorhandenen P2-Journale sind identisch und abgeschlossen. |
| 1 | Auftrag offen, zwischenzeitlich abgeglichen oder Gerätezuordnung zu prüfen. Rückweg bis zur Klärung aussetzen. |
| 2 | Sicherungen fehlen, sind abhängig voneinander oder passen nicht zusammen. Rückweg anhalten. |

`pending` bleibt auch bei identischen Kopien offen. `different_operation`
bedeutet, dass sich die Reihenfolge der beiden Aufträge anhand der Kennungen
allein nicht feststellen lässt. Bei `no_history` gibt es keine Vergleichsgrundlage.

Bei einem älteren P2-Uhrenjournal ohne `automatic_paused` bleibt ein
unbestätigter Versuch vorsorglich für weitere automatische Korrekturen
gesperrt. Das gilt auch nach einem früheren rein lesenden Abgleich.
`clock_pause_lifted` bedeutet, dass die neuere Kopie eine aufgehobene
Automatiksperre enthält. Vor dem Rückweg die beiden Stände prüfen.
`pending_reconciled` kennzeichnet zusätzlich einen inzwischen geklärten
Auftrag. Eine fehlende Pausenangabe in der neueren Kopie trotz vorhandenem
Feld in der Referenz stoppt den Vergleich.
[Prüffälle zum Rückweg](../tests/test_verify_p2_continuity.py)

Auch zwei gleich alte Kopien belegen die Aktualität nicht. Die
[Prüfung](../tools/verify_p2_continuity.py) liest ausschließlich Dateien.
Sie gibt keine Bedienrechte frei und stellt keine Dateien wieder her.

### T300-Auftragsjournal vor dem Rückweg vergleichen

Ein älterer Stand kann ein formal gültiges Journal enthalten, in dem
der letzte offene Auftrag fehlt. Dafür braucht der
[Vergleich](../tools/verify_t300_continuity.py) zwei unabhängige Kopien.
Zuerst die zuletzt gesicherte, vertrauenswürdige Fassung angeben, danach
die für den Rückweg vorgesehene Kopie. Beide Verzeichnisse müssen während
des Vergleichs unverändert bleiben. Die Dateirechte beim Kopieren erhalten.

```sh
.venv/bin/python -m tools.verify_t300_continuity /pfad/aktuell/proxon_hesp /pfad/rueckweg/proxon_hesp
```

| Rückgabewert | Bedeutung |
|---|---|
| 0 | Alle T300-Markierungen und Schreibjournale in beiden Kopien sind identisch und abgeschlossen. |
| 1 | Offener Auftrag oder zusätzliche gültige Einträge. Den Vorgang und etwaige neue Ergebnisse vor dem Wechsel prüfen. |
| 2 | Der Vergleich konnte die Kontinuität nicht bestätigen. Rückweg anhalten und die Sicherungen prüfen. |

`older_history` erkennt eine gekürzte, für sich gültige Fassung.
`divergent_history` meldet voneinander abweichende Einträge.
Auch bei identischen Kopien bleibt `pending` ein offener Auftrag.
Bei `history_extended` können eine Bestätigung, ein ausdrücklicher
Abgleich oder ein Abbruch vor dem Senden hinzugekommen sein. Den neueren
Stand erhalten. Der Prüfer liest ausschließlich Dateien. Er erteilt keine
Rechte und schließt keine Aufträge ab.

Der Vergleich setzt ein vorhandenes T300-Schreibjournal voraus. Zwei
veraltete Kopien können denselben Eintrag vermissen. Die Aktualität der
Referenz, die Markierung in den HA-Optionen und die Verträglichkeit der
Zielversion müssen unabhängig geprüft werden.

## Nach jedem Wechsel

Geräte- und Entitätskennungen, selbst gewählte Namen, deaktivierte Geräte
und Entitäten, Bereiche, Heizräume und Thermostatverweise vergleichen.
Einstellungen und tatsächlich wirksame Rechte getrennt prüfen. Den
Verlauf vor und nach dem Wechsel unter derselben Entitätskennung aufrufen.
Gerätezähler müssen ihren bisherigen Stand fortführen. Die in der Diagnose
ausgewiesenen Prozesszähler beginnen beim Laden neu. Aufnahmen und
Auftragsdateien mit der Sicherung vergleichen. Für offene Aufträge auf
neue Journalereignisse achten und deren Anlass prüfen. Bei einer Abweichung
Automationen pausiert und die Bedienung gesperrt lassen.

## Reproduzierbarer Wechseltest

[Der Wechseltest](../tools/check_control_upgrade.py) verwendet pro Ausgangsstand
eine leere, temporäre HA-Konfiguration. Jeder Start lädt den jeweiligen
Integrationscode in einem eigenen Prozess mit Home Assistant 2026.12.0.
Nur die lokalen Simulatoren sind als Ziele zugelassen. Die
[Projektprüfung](../.github/workflows/tests.yml) enthält den genauen Aufruf.
Die beiden Ausgangsversionen müssen in der lokalen Git-Historie vorhanden sein.

| Ausgangspunkt | Geprüfter Verlauf |
|---|---|
| 0.17.6 mit Basisprofil | Ein deaktiviertes Raumgerät und der Lesebetrieb bleiben beim Upgrade, Rückweg und erneuten Upgrade erhalten. Ein anschließend vorgemerkter Uhrenauftrag bleibt beim Neustart gesperrt. |
| 0.18.1 mit erweitertem Profil | Die P2 gibt nur Eco-Stufe und Intensivlüftung frei. Sieben T300-Rechte werden auf BOOST eingeschränkt. Beim Rückweg gilt nur Lesen, beim erneuten Upgrade wieder die Einzelauswahl. Ein offener T300-Auftrag bleibt über alle Schritte gesperrt. Ein später vorgemerkter Eco-Auftrag bleibt beim Neustart offen. |
| 0.18.1 mit vier Heizräumen | Keine P2-Bedienrechte und alle sieben T300-Rechte. Vier verschiedene Leistungssignale prüfen die Zuordnung zu Geräten und Bereichen. Die 118 aktiven Entitäten und elf vom Benutzer deaktivierten Einträge bleiben beim Upgrade, Rückweg, erneuten Upgrade und Neustart erhalten. Neue Entitäten bleiben deaktiviert. |

Der Test vergleicht vorhandene Registrierungen, Raumdaten, Aktivierungen,
Umbenennungen, Markierungen, Aufnahmedateien und Journale. Für jeden bereits
in der Ausgangsversion aktiven Sensor prüft er, ob HA ihn unter der
bisherigen Kennung lädt. Ein nur aus dem Speicher wiederhergestellter
Zustand genügt nicht.

Im Test mit vier Heizräumen liefert der Simulator für die Bits 8, 9 und
28 nacheinander einzelne und kombinierte Muster. Der Test prüft bei jedem
Start die drei Rohwerte samt Recorder-Verlauf. Für Bit 28 vergibt er in
0.18.1 einen eigenen Namen und eine eigene Entitäts-ID. Dieselbe lokale
HA-Automation muss bei allen fünf Starts unter dieser ID genau ein Ereignis
mit dem erwarteten Ein- oder Aus-Zustand melden.

Der Vergleich der [HA-Aktionen](CONTROL_DIAGNOSTICS.md#welche-aktionen-greifen-auf-das-gerät-zu)
umfasst Eingabefelder, Auswahllisten und die Pflicht zur Rückgabe einer
Antwort. Von zehn bisherigen Aktionen bleiben neun erhalten. Die früheren
Schlüssel der T300-Zusatzgruppen bekommen übersetzte Bezeichnungen.
Der Minutenversuch entfällt, drei P2-Aktionen kommen hinzu. Beim Rückweg
müssen wieder exakt die ursprünglichen Formulare vorliegen. Der Test ruft
keine dieser Geräteaktionen auf.

Im erweiterten Profil prüft der Test zusätzlich den **BDE-Auftragsstatus**.
Dieser fehlt in 0.18.1.
Beim Rückweg darf er keinen aktiven Zustand zeigen. Nach erneutem Upgrade
muss er unter derselben Kennung zurückkehren und nach einem Neustart den
ungeklärten Eco-Auftrag anzeigen. Bei freigegebenen T300-Funktionen prüft er
zusätzlich, ob der offene Auftrag den Schreibzugriff auch nach der
Rechteänderung sperrt. Bei jedem Schritt nach 0.18.1 vergleicht der
Test außerdem das aktuelle T300-Journal mit einer unabhängigen Kopie des
Ausgangsstands. Der offene Auftrag muss unverändert als `pending` erkennbar sein.

Im Basisprofil und im erweiterten Profil simuliert der Test vor dem
Rückweg einen vor dem Versand abgebrochenen
P2-Uhrenauftrag, beim erweiterten Profil zusätzlich einen solchen Eco-Auftrag.
Die alte Version muss die Journaldateien bytegenau erhalten. Die Arbeitsversion
muss diese abgeschlossenen Aufträge wieder einlesen. Erst dann legt der Test
den offenen P2-Auftrag für die Neustartprüfung an. Die zuvor gesicherte
abgeschlossene Fassung muss nun als abweichend erkannt werden. Die neue
Kopie muss auch nach dem Neustart denselben offenen Auftrag ausweisen.
Die P2 erhält keine Befehle.
Der Test belegt keinen sicheren Rückweg mit einem offenen P2-Auftrag.

In der SQLite-Datenbank prüft der Test bei jedem Wechsel alle bisherigen
Verlaufszeilen für den P2-Zähler `02D4`, die angeforderte Luftstufe und die
mittlere Speichertemperatur. Er vergleicht Kennungen, Zustände
und Aktualisierungszeitpunkte einschließlich „Nicht verfügbar“ und „Unbekannt“.
Im Basisprofil und im erweiterten Profil kommt der Verlauf des unteren
Speicherfühlers hinzu. Beim ersten Upgrade liefert er absichtlich einen ungültigen
Messwert. Die Lücke muss im Verlauf erhalten bleiben, während beim Rückweg
wieder 44 °C hinzukommen. Ein absichtlich unterbrochenes HESP-Fenster muss
als Teilaufnahme erkennbar bleiben. Die Gegenprobe mit der endgültigen
Version und einer isolierten Installationssicherung steht aus.

### Neuinstallation und Einzelgeräte

Die Projektprüfung führt mit `--all` alle drei gemeinsamen Wechseltests, eine
gemeinsame Neuinstallation und vier Einzelfälle aus. Ohne Zusatz laufen nur
das Basisprofil und das erweiterte Profil.

Mit `--fresh-pair` richtet HA die P2 und die T300 über die Einrichtungsdialoge
in derselben leeren Installation ein. Beide Einträge heißen bewusst PROXON.
Nur die T300 erhält die Freigabe für BOOST. Vor und nach einem Neustart
prüft der Test die getrennten Berechtigungen und die Zuordnung aller Entitäten
zu ihren Geräten. Der Raum-Sollwert von 21 °C und der Warmwasser-Sollwert von
49,5 °C müssen trotz gleichem internem Schlüssel getrennt bleiben. Beide
Geräte behalten ihre Kennungen und führen ihren jeweiligen Verlauf fort.

Mit `--single-device` laufen nur die vier Einzelfälle. `--single-device p2` oder
`--single-device t300` beschränkt die Prüfung auf ein Modell.
Für jedes Modell richtet HA über den Einrichtungsdialog genau einen
Eintrag ein, einmal direkt mit der Arbeitsversion und einmal mit
0.18.1 und anschließendem Upgrade. Ein weiterer Start prüft jeweils
die gespeicherten Rechte, die Geräte- und Entitätskennungen sowie die
Fortsetzung des bisherigen Verlaufs im Recorder.

- **P2** erhält zunächst nur die Freigabe für Intensivlüftung. Eine
  laufende Aufnahme sperrt den Wechsel. Nach dem Stopp fragt HA nach
  der Sicherung. Die Markierung bleibt bis zur Bestätigung erhalten
  und darf am neuen Anschluss nicht erscheinen. Beim
  Wechsel des Anschlusses auf einen zweiten lokalen Simulator muss HA
  diese Freigabe und die Auswahl des Referenzgeräts zurücknehmen. Die
  Zuluft wechselt von 21 auf 22 °C.
  Der bisherige Frischluftwert von 0 °C muss beim ungültigen Messwert
  des neuen Anschlusses verschwinden.
- **T300** startet im Lesebetrieb. Über die Optionen wird nur BOOST
  freigegeben und anschließend wieder entzogen. Die gespeicherte
  Einstellung bleibt lesbar. Beim Neustart liefert der untere Fühler
  einen ungültigen Wert. Die mittlere Speichertemperatur bleibt verfügbar.

Der Prüfstand verwirft den Lauf bei jedem von HA zur P2 gesendeten Byte
oder einer Abweichung vom erwarteten T300-Leseablauf. Er prüft die
HA-Zustände der Kartenquellen. Die Darstellung im Browser wird separat geprüft.

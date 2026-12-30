# Stand der Bedienfunktionen bis 1.0

### Lokaler Geräteabgleich nach 1.0.0

HA stellte am 30. Dezember die Intensivvorwahl [von 30 auf 35 Minuten
und zurück](P2_CONTROL_QUALIFICATION.md#vorwahl-über-home-assistant-am-30-dezember-2026).
Beide Stellbefehle wurden quittiert und getrennt zurückgelesen.
Der Test belegt die gespeicherte Vorwahl. Die tatsächliche Laufdauer
und die übrigen Menüwerte bleiben offen.

### Version 1.0.0

Die Eco-Bedienung bietet Stufen 1 bis 4. Ein HA-Zeitplan kann sie
zeitgesteuert auswählen. Das BDE zeigt auch bei aktivem Wochenprogramm
die gerade angeforderte Stufe an. Eine eigene Automatikstufe gehört
nicht zum Funktionsumfang.

Die P2 antwortete über den HA-Zugang auf die direkten Abfragen für
Stufe, Vorwahl, Betriebsart und Kühlfreigabe. Die [Zeitmessungen](P2_CONTROL_QUALIFICATION.md#senden-nach-der-antwort-auf-02d9)
beschreiben den Abstand zur nächsten Busanfrage. Ein unvollständiger
Abgleich der Freigaben lässt die gemeinsame Rückmeldung offen.

### Geräteabgleich mit 1.0.0rc4

Nach der morgendlichen Strompause am 30. Dezember 2026 prüfte Home Assistant
die Uhr der T300 mit Software 0038 automatisch. Beide Vergleiche um 07:34 Uhr
MEZ bestätigten dieselbe Minute wie HA. Der gemeldete Anlass war
`reconnect`, das Ergebnis `already_current`. Es war kein Stellbefehl
erforderlich. Die automatische Korrektur einer tatsächlich abweichenden
Stunde bleibt am Gerät offen.

In Komfort gab die P2 auf dem separaten Testzugang für `124000/0196/2`
den Wert `0300` zurück. HA empfing dieselbe Antwort. In Komfort gibt es
am BDE keine manuelle Wahl der Luftstufe. Aus diesem Vergleich lässt sich
keine Zuordnung für Auto im Eco-Menü ableiten.

### 1.0.0rc3 · P2-Bedienung und automatische T300-Uhrkorrektur

[Umfang und Nachweise der P2](P2_CONTROL.md) · [Automatischer Uhrabgleich](T300.md#uhr-automatisch-stellen)

Der Vergleich der Freigaben beim Wechsel, der Kühlschalter und eine
zweite Vorwahl benötigen noch einen Geräteabgleich. Für Auto fehlt die
eindeutige Zuordnung. Ein erfolgreicher manueller Uhrabgleich bestätigt
noch keinen automatischen Anlass nach einer Unterbrechung.

### 1.0.0rc2 · T300-Uhr, Betriebsart und Vorwahl

Die [manuelle Uhrkorrektur](T300.md#t300-uhr-auf-ha-zeit-stellen)
ändert nur Stunde und Minute. Das Schreiben von H200 und der gemeinsame
Stellbefehl FC16 für H200 und H201 sind am Gerät noch ungeprüft.
Datum und Wochentag bleiben unverändert. Automatische Prüfungen lesen nur.

Die beiden neuen [Einzelabfragen](BDE_READBACKS.md) nutzen die bestehenden
Freigaben. Die Antworten sind in HA simuliert. Am Gerät stehen der direkte
Vergleich von `0191` in Eco Sommer, Ofen und Aus sowie der Vergleich von
`0195` mit einer zweiten Vorwahl aus. Für eine Änderung der Betriebsart
müssen die Auswirkungen auf die Freigaben gesondert belegt werden.

### 1.0.0rc1 ab 0.24.0

Der Kandidat übernimmt die Bedienwege von 0.24.0. Die
[Wechselprobe](CONTROL_UPGRADE.md#reproduzierbarer-wechseltest) verwendet
lokale Gegenstellen. Sie kann weder die physische Anzeige noch die Wirkung
eines Stellbefehls an der Anlage bestätigen.

- **P2.** Der [Betriebsartsensor](DIAGNOSTICS.md#betriebsart-und-freigaben)
  zeigt die beiden Freigaben getrennt. Die Wärmeelementfreigabe in Komfort
  und Eco Winter 3 → 2 → 3 sind mit separatem Testzugang belegt. Für HA
  ist die jeweilige Bedienung simuliert. Kühlfreigabe, Moduswechsel,
  Auto und Wochenplan bleiben am BDE. Die 19 Menüwerte der Vorwahl sind
  am BDE bestätigt, die direkte Antwort nur für 30 Minuten. Eine feste
  Eco-Stufe 4 ist kein Nachweis für Intensivlüftung.
- **T300 mit Software 0038.** Für alle sieben Funktionen gibt es
  Gerätebelege mit gemeinsamer Freigabe. Die Einzelauswahl ist simuliert.
  D04 allein mit Blockabruf, die Grenzen von D01 und D03 und eine
  Gegenbedienung kurz vor dem Senden bleiben offen.
- **Uhren.** Widersprechen sich P2-Kalender und Uhr, bleibt eine
  Korrektur gesperrt. Der manuelle T300-Blockabruf H200–H206 über HA
  ist belegt. Die Minute wich beim Sichtvergleich ab. Für H201 fehlt
  der zeitgleiche Vergleich mit D06 und HA am Minutenwechsel. Keine
  Korrektur aus einer einzelnen Differenz ableiten. Die automatischen
  Vergleiche der T300 sind simuliert und rein lesend.

Die folgenden Abschnitte halten die Nachweise der früheren Versionen fest.

### Vorwahl und zentraler Sollwert in 0.20.0

- **Intensivlüftung.** Das Menü bietet 19 Werte. Die
  [HA-Simulation](../tests/test_bde_preset.py) nutzt die Schaltfreigabe
  auch für die Dauer und trennt die neue Vorwahl von der Startdauer.
  Die direkte Rückmeldung ist nur für 30 Minuten belegt. Das Schreiben
  der Vorwahl und vollständige Läufe mit mehreren Vorwahlen bleiben offen.
- **Zentraler Sollwert.** [Direkte und regelmäßige Meldung](GETTING_STARTED.md#zentralen-sollwert-vergleichen)
  sind getrennt sichtbar. Der Wechsel 21,0 → 20,5 → 21,0 °C ist am
  BDE mit separatem Testzugang und in HA mit simuliertem Gegenstück
  belegt. Der Wechsel über das installierte HA steht noch aus.

### Abnahme von 0.19.0

Die lokale Prüfung umfasst 6.026 Python-Tests, 160 Untertests und
48 Kartentests. Die isolierten HA-Installationen prüften unter anderem
den Rückweg mit Recorder-Verlauf, offene Aufträge nach einem Prozessabbruch
und beide Karten mit umbenannten Sensoren. Nach dem simulierten Abbruch
direkt nach einem P2-Stellbefehl sendete die Integration beim Neustart
keine weiteren Daten. Auch die T300 wiederholte keinen Stellversuch.

Die [Wiedergabe der vorhandenen Mitschnitte](P2_CONTROL_QUALIFICATION.md)
bestätigt die Unterscheidung zwischen Zustandsabgleich und geeignetem
Sendezeitpunkt. Von 313 teils überlappenden HA-Exporten reichten 312
für den passiven Abgleich und keiner für die nötige Folge einzeln
empfangener Telegramme. Die alten Exporte messen das Empfangsverhalten
von 0.19.0 auf der eigenen Installation nicht.

Für die [passive Prüfung der Empfangszeiten](DIAGNOSTICS.md#zeitfenster-und-ausgangszustand-der-intensivlüftung)
liegen inzwischen weitere Mitschnitte vor (Paket 4 unten).
Der [begleitete Versuch](P2_CONTROL_QUALIFICATION.md#erster-begleiteter-ha-test-der-intensivlüftung)
braucht eine eigene Freigabe und einen natürlich stehenden Verdichter.
Das Schalten mit laufendem Verdichter bleibt gesperrt.

### Intensivlüftung in 0.19.2

Die [passive Anzeige](GETTING_STARTED.md#zeit-der-intensivlüftung-anzeigen)
bleibt bei Verdichterlauf und ohne Bedienrecht nutzbar. Nach Unterbrechung
kann die [lokale Übernahme in Eco Winter](P2_CONTROL_QUALIFICATION.md#passiver-abgleich-bei-abweichender-bde-bedienung)
einen offenen Lüftungsauftrag klären. Der begleitete Ein- und Ausschaltversuch
über HA und der Vergleich mit der lokalen Bedienung am BDE stehen aus.

### Lokaler Stand für 0.19.1

- **Pakete 18 bis 21.** Der [zusätzliche Wechseltest ab 0.19.0](CONTROL_UPGRADE.md#reproduzierbarer-wechseltest)
  prüft in fünf getrennten HA-Prozessen auch den [direkten Rückweg](CONTROL_UPGRADE.md#zurück-auf-0190).
  Die beiden neuen Empfangsoptionen gehören nur zum neuen Stand.
  Der [Release-Workflow](../tests/test_release_workflow.py) hält die gesamte
  Reihe 0.19.x im Vorabkanal.

- **Pakete 2 und 3.** Der [BDE-Auftragsstatus](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung)
  unterscheidet den Grund einer Ablehnung, die ursprüngliche Bestätigungslücke
  und den späteren Abgleich. Ein [abgeschlossenes Protokoll eines früheren Gateways](../tests/test_bde_status_details.py)
  verdeckt kein neues Ergebnis mehr. Ein [Abbruch beim Speichern](../tests/test_bde_ha_boost_transitions.py)
  lässt die bestätigte Schaltung im Journal stehen und sperrt die Folgeaktion.
- **Paket 4.** Die [Prüfung vor dem Empfang](P2_CONTROL_QUALIFICATION.md#lokale-wartezeit-vor-dem-empfang)
  erkennt im Simulator eine mehr als vier Millisekunden verspätete
  Übergabe. Der ungestörte Kontrolllauf erreichte alle vier Schritte.
  Der [passive Vergleich](DIAGNOSTICS.md#vier-zeitfenster-für-die-intensivlüftung)
  misst zusammenhängende Folgen ab TCP-Übergabe und ab dem letzten
  leeren Eingang. Der Nachweis geeigneter Zeitfenster auf der Installation fehlt.
- **Paket 5.** Der [Laufbericht](DIAGNOSTICS.md#letzten-lauf-der-intensivlüftung-vergleichen)
  verwirft nach einer Unterbrechung die bisherige Startdauer. Regulär
  vorauseilende BDE-Antworten bleiben dem passenden Lauf zugeordnet.
- **Paket 6.** Eine [abweichende Sollwertmeldung](../tests/test_bde_target_override.py)
  beim Rücklesen oder Speichern stoppt in der Simulation die Folgeaktion.
- **Paket 13.** Bei [allen sieben Einstellungen](../tests/test_t300_panel_override.py)
  verwirft HA einen wartenden Auftrag auch dann, wenn sich der beobachtete
  Wert zwischenzeitlich geändert und wieder zurückgestellt hat. Änderungen
  nach der letzten Abfrage können weiterhin unbemerkt bleiben.
- **Paket 17.** Die [beiden Gerätekarten](CARD_ACCEPTANCE.md#was-als-aktuell-gilt)
  verwerfen alte Werte, wenn eine Entitäts-ID das Gerät wechselt oder die
  Karte während eines Ansichtswechsels die HA-Verbindung verliert.
- **Paket 4 · Zeitfenster.** In [15 weiteren Vergleichsabschnitten](P2_CONTROL_QUALIFICATION.md#vergleich-mit-der-integration-0190-auf-der-referenzanlage)
  fand die Zeitprüfung 13 Kandidaten am Testzugang und keinen in HA.
  Die [Gegenprobe mit kurzen Verzögerungen](P2_CONTROL_QUALIFICATION.md#kurze-verzögerungen-in-home-assistant)
  unterscheidet den Eingang in HA vom späteren Leseaufruf. [Empfangspausen](../tests/test_bde_timing.py),
  die nur am Eingang über 350 ms dauern, werden separat gezählt.
  Die [letzten acht Fälle](../tests/test_p2_recent_timing.py) zeigen
  beide Abstände und die Wartezeit des vorigen Blocks.
  [Unmittelbar benachbarte Blöcke](P2_CONTROL_QUALIFICATION.md#leseabstände-vor-und-nach-einem-mehrfachblock)
  zeigen, wann HA eine Verzögerung wieder aufholt. Die lokale Timerprüfung
  reicht über eine Lesegrenze hinweg. Der [optionale Kurzvergleich](P2_CONTROL_QUALIFICATION.md#lesebereitschaft-vor-der-tcp-übergabe)
  erfasst Wartezeiten vor der Übergabe an HA. Die Ursache am installierten
  Empfänger bleibt offen.
- **Paket 3 · Wiederanlauf.** Bei [geteilten Telegrammen](../tests/test_bde_recovery.py)
  müssen die zeitlichen Abstände sowohl am Beginn als auch am Ende
  der Übertragung plausibel sein. Sonst bleibt der Auftrag ungeklärt.
  Nach [Rechteentzug und Neuladen](../tests/test_p2_restart_permissions.py)
  startet der passive Abgleich mit der neuen Verbindung. Die Bedienung
  bleibt gesperrt. Der [Prozessabbruchtest](P2_CONTROL_QUALIFICATION.md#zwei-mögliche-ergebnisse-desselben-abbruchs)
  prüft beide möglichen Folgezustände mit derselben Sicherung.
- **Pakete 2 bis 4 · Verbindungswechsel.** Der [HA-Empfänger](P2_CONTROL_QUALIFICATION.md#verbindungswechsel-während-eines-auftrags)
  verwirft alte Anzeigen bereits beim Verbindungsende. Daten, die während
  der Reservierung am Anschluss eingetroffen sind, verhindern den Start.
  Der getrennte Empfänger ist weiterhin ein Offline-Modell. Dort können
  verspätete Rückmeldungen eines alten Auftrags den neuen Versuch weder
  bestätigen noch abbrechen.
- **Paket 15 · P2-Uhr.** Die [Abbruchtests](../tests/test_p2_clock_connection.py)
  prüfen den Verlust der Gerätezuordnung nach einem passenden Kalenderecho
  und den Abbruch während der Speicherung. Der gemeldete Abschluss und die
  bestätigten Bytes richten sich nach dem gespeicherten Ergebnis.
- **Pakete 3 und 4.** Der [Exportvergleich](DIAGNOSTICS.md#drei-diagnoseexporte-zur-intensivlüftung-vergleichen)
  trennt das Ergebnis eines früheren unbestätigten Auftrags vom passiv
  abgeglichenen Ausgangszustand. Für einen neuen Ein/Aus-Versuch bleiben
  zwei neue Auftragskennungen erforderlich. Widersprechen sich die
  Zeitangaben für Vorwahl, Bestätigung, Folgerunden oder Restzeit,
  bleibt der Nachweis unvollständig.
  Auch die aktuellen Stellwerte beider Lüfter und die noch gültigen
  Direktantworten müssen zum jeweiligen Export passen.
- **Paket 17 · Messwertalter.** Bei [geteilten und verzögerten
  Telegrammen](../tests/test_bde_sample_age.py) zählen für LED, Luftstufe
  und Rückwärmzahl dieselben Empfangszeiten wie für die Eingangswerte.
  Eine verspätete Verarbeitung verlängert die Gültigkeit nicht.
  Die [Prüfung der BDE- und Kalenderanzeigen](../tests/test_p2_panel_updates.py)
  deckt auch verworfene Antworten und den Ablauf während eines anderen
  Empfangsblocks ab.
- **Paket 5.** [Tests mit verzögerter Speicherung](../tests/test_boost_timing_journal.py)
  trennen die belegte Startdauer von einer verworfenen Restzeitschätzung.
  Ein frühes Aus beendet die Schätzung. Die bereits bestätigte Startdauer
  bleibt dem abgeschlossenen Lauf zugeordnet.
  Eine [ältere Meldung nach einer neueren Direktantwort](../tests/test_bde_boost_delivery.py)
  darf keine Restzeit aus einer anderen Vorwahl erzeugen.
- **Paket 7.** Die [Gegenprobe in Komfort](P2_CONTROL_QUALIFICATION.md#kühlfreigabe-in-komfort)
  belegt die Kühlwahl am Zeitpunkt der Antwort. Für die
  [Wärmeelementfreigabe](P2_CONTROL_QUALIFICATION.md#wärmeelementfreigabe-in-komfort)
  bestätigten zwei Rücklesungen je Änderung den externen Wechsel über
  `023F`. Bedienung über HA und Erhalt beim Moduswechsel bleiben offen.
- **Pakete 10 und 11.** Die [Empfangsreihenfolge](../tests/test_fan_receipt_order.py)
  schützt die Eco-Auswahl und den Vergleich vor nachträglich verarbeiteten
  älteren Werten. Der [passive Vergleich für Eco Winter](DIAGNOSTICS.md#zeitfenster-für-eco-winter)
  erkennt zwei Ausgangslagen. Die gespeicherte Automatik bleibt offen.
- **Pakete 12 und 13.** Bei [älteren T300-Profilen](T300_CONTROL_QUALIFICATION.md)
  werden ungültige Optionen und eine neu gesetzte Lesesperre vor der
  Verbindung geprüft.
- **Pakete 14 und 15.** Die [P2](CLOCK_SYNC.md) verwirft auch einen
  verdeckten Kalenderstillstand. Am strikten T300-Anschluss bleibt ein
  [alter Uhrauftrag](T300_CONTROL_QUALIFICATION.md#024--uhr-getrennt-freigeben)
  bei zwischenzeitlichem Verbindungswechsel oder verlorenem Firmware-Nachweis
  offen. Die T300-Uhr bleibt für Korrekturen gesperrt.
- **Pakete 16 und 20.** Die [deutschen](GETTING_STARTED.md#bedienteil-der-p2)
  und [englischen](BDE_CONTROLS_UI.md#enable-only-the-controls-you-need)
  Hinweise erläutern die Modussperre und den separaten Uhrabgleich.
  Namen und Kennungen der Entitäten bleiben erhalten.

### Weitere Änderungen in 0.19.1

- **Paket 4.** Den ersten Export vor dem begleiteten Versuch einzeln prüfen.
  Der [Vergleich der Aus-Phasen](../tests/test_boost_off_rounds.py)
  unterscheidet den Nachlauf von einem späteren Einbruch auf Stufe 2.
  Die [Empfangsprüfung](../tools/verify_p2_reception.py) berücksichtigt
  den neuen Vorlauf bei einem Richtungswechsel.
- **Pakete 14 und 15.** Die [P2-Uhrprüfung](../tests/test_p2_clock_registry.py)
  verwirft veraltete Aufrufe auch bei sofortiger Wiederfreigabe.

- **Pakete 2 und 4.** Die [Diagnose](DIAGNOSTICS.md#offene-p2-aufträge-ab-019)
  unterscheidet beim Abbruch vor der Übergabe die lokale Wartezeit,
  abgelaufene Vorabfragen und die verbleibende Zeit für die Bestätigung.
  Der [simulierte Ausschaltversuch](../tests/test_bde_boost_stop_feedback.py)
  prüft den Hinweis auf die Bedienung am BDE, den Vorrang eines manuellen
  Eingriffs und die anschließende passive Übernahme des Zustands.
- **Pakete 4 und 5.** Der [Exportvergleich](../tests/test_boost_trial_context.py)
  prüft auch zwischen den drei Messpunkten Betriebsart, Sollwert,
  Ventilwort und beide Lüfterdrehzahlen. Nach dem Anlaufen zählen
  auch einzelne Abweichungen der Anforderung, der Reglerstufe oder
  einer Lüfteransteuerung während der Intensivlüftung.
  Die [Vorwahl](../tests/test_boost_preset_comparison.py)
  lässt sich vor und während eines Laufs sowie vor dem Folgestart vergleichen.
  Im lokalen HA-Test stammten sieben Antworten aus einem Mitschnitt.
  Der Simulator wiederholte eine Vorwahlantwort für die Ausschaltprüfung
  und gab die Zeitabstände vor. Offen bleiben der begleitete Ein/Aus-Test
  über den HA-Anschluss mit Sichtkontrolle am BDE, ein Vorwahlwechsel
  und ein vollständiger Lauf bis zum automatischen Ende.
- **Pakete 16 und 20.** Die [deutsche](../README.md) und die
  [englische Anleitung](../README.en.md) trennen Abbruch vor dem Stellversuch
  und ungeklärte Wirkung. Ein [Abgleich](../tests/test_control_guides.py)
  prüft Aktionsnamen, Eingabefelder und Meldungen. Beim [Rückweg](CONTROL_UPGRADE.md#rückweg-vorbereiten)
  können frühere Rechte wieder wirksam werden.
- **Pakete 21 und 22.** Im [lokalen Workflow](../.github/workflows/release.yml)
  müssen Projektprüfungen, HACS und Hassfest für denselben Stand bestehen.
  Vor dem Tag vergleicht der Ablauf den Inhalt des signierten Prüfstands mit
  dem zusammengeführten Stand. Er prüft sämtliche Dateien auf Anzeichen für
  private Aufnahmen und vergleicht das [Quellarchiv](../tools/check_release_archive.py)
  mit dem geprüften Git-Baum. 0.19.x bis 0.24.x bleiben Vorabversionen.
  Die [Simulation](../tests/test_release_workflow.py) prüft auch einen
  abweichenden Stand auf `main` und einen vergebenen Tag. Sind beim Abbruch
  bereits ein Tag oder eine Veröffentlichung entstanden, zuerst den Zustand
  prüfen. Vorhandene Tags und Releases bleiben unverändert.

Die Simulation ersetzt weder die tatsächlichen Gerätebelege noch die
Ausführung auf GitHub. Nach einer freigegebenen Veröffentlichung das
Versionsangebot in HACS gesondert kontrollieren.

## P2 mit BDE

| Paket | Vorhandener Nachweis | Nächster Prüfpunkt |
|---|---|---|
| 1 · Bestand und Rechte | [Fünf Rechte am Referenzgerät](ENTITY_ORGANIZATION.md#anzeige-und-bedienung-am-p2-referenzgerät), [Doppelbelegung](../tests/test_endpoint_ownership.py), [gespeicherte Gerätezuordnung](../tests/test_p2_binding.py) und [Anschlusswechsel oder erneute Einrichtung](P2_CONTROL_QUALIFICATION.md#wenn-die-gateway-zuordnung-wechselt) geprüft. | Die [Simulation mit vier Heizräumen](CONTROL_UPGRADE.md#reproduzierbarer-wechseltest) deckt den registrierten Funktionsumfang und die Aktivierungen des gesicherten Stands 0.18.1 ab. Aktuelle Gerätezuordnung und Rechte vor dem Wechsel erneut abgleichen. |
| 2 · Einzelauftrag | [Abbruch vor der Übergabe](../tests/test_bde_handoff_status.py) mit Schritt und Grund am zugehörigen Auftrag, [Wiedergabe über HA](../tests/test_bde_ha_replay.py), [Gegenbedienung und widersprüchliche Direktantworten vor dem Aufruf](../tests/test_bde_preflight_feedback.py), [automatischer Abbruch bei übersprungener Eco-Stufe](../tests/test_bde_result.py), [Zeitreserve vor jedem Schritt](../tests/test_bde_budget.py), [wartende Daten und Verbindungsende](../tests/test_bde_unread_input.py), [beschädigte Rückmeldungen und erneute BDE-Auswahl](../tests/test_bde_damaged_feedback.py), [Abbruch vor dem Senden und zeitliche Zuordnung der Antwort](../tests/test_bde_dispatch_order.py), [Abbruch beim letzten Echo und während der Speicherung](../tests/test_bde_dispatch_cancellation.py), [sofortiger Abbruch nach unbrauchbarem Zeitfenster](../tests/test_bde_preread_closing.py), [kurzzeitig entzogene Rechte](../tests/test_p2_inflight_permissions.py), [abweichende Rückmeldungen](P2_CONTROL_QUALIFICATION.md#abweichende-rückmeldungen-während-eines-auftrags), [ausbleibende Antwort bei offener Verbindung](P2_CONTROL_QUALIFICATION.md#fehlende-antwort-bei-offener-verbindung), [BDE-Auftragsstatus](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung), [vollständige Lüfterrückmeldung bei bereits passendem Schalter](../tests/test_bde_boost_unchanged.py) und [Folgeaktionen im selben Automationslauf](BDE_AUTOMATION.md) offline geprüft. | Bei Gegenbedienung den Abbruch auch am Display prüfen. |
| 3 · Neustart | [Auftragsjournal](../tests/test_bde_journal.py), [Teilrücksicherung und fehlende Ordner](../tests/test_p2_reconfigure.py), [Abgleich bei Rechteentzug](../tests/test_bde_recovery.py), [zehn Komfort-Zuordnungen für Intensivlüftung Aus](P2_CONTROL_QUALIFICATION.md#passiver-abgleich-bei-abweichender-bde-bedienung), [automatischer Eco-Abgleich](P2_CONTROL_QUALIFICATION.md#automatischer-abgleich-der-eco-feststufe), [Widerspruch bei der gespeicherten Eco-Stufe](../tests/test_bde_eco_recovery_veto.py), [Speicherfehler nach Abbruch](../tests/test_p2_journal_cancellation.py) und [HA-Prozessabbruch vor dem Stellbefehl und vor der Quittung](P2_CONTROL_QUALIFICATION.md#neustart-nach-fehlender-quittung) ohne Wiederholung geprüft. | Neustart mit offener Eco-Stufe in der Kopie geprüft. Vor Rückkehr zu 0.18.1 alle offenen P2-Aufträge klären. |
| 4 · Intensivlüftung | [Lesebereitschaft bei langen Pausen](P2_CONTROL_QUALIFICATION.md#lange-pausen-zwischen-zwei-tcp-übergaben), [Zeit bis zum Ende der passiven Prüfung](P2_CONTROL_QUALIFICATION.md#zeit-bis-zum-ende-der-passiven-prüfung), [Antworten nur auf gestellte Anfragen](P2_CONTROL_QUALIFICATION.md#antworten-nur-auf-gestellte-anfragen), [Vergleich unter Last](P2_CONTROL_QUALIFICATION.md#vier-schritte-unter-last) und [zurückgehaltene Telegramme zwischen Exporten](../tests/test_verify_bde_boost.py), [Verdichter in den Zwischenrunden](P2_CONTROL_QUALIFICATION.md#verdichter-zwischen-den-beiden-schaltvorgängen), [Lüfterreaktion aus zehn aufgezeichneten Wechseln](P2_CONTROL_QUALIFICATION.md#lüfterreaktion-im-mitschnitt), [laufende Aufnahmen beim Schalten](../tests/test_bde_operation_captures.py), [Vergleich der drei Diagnoseexporte](DIAGNOSTICS.md#drei-diagnoseexporte-zur-intensivlüftung-vergleichen) mit [Gegenproben](../tests/test_verify_bde_boost.py), [getrennte Empfangsprüfung](P2_CONTROL_QUALIFICATION.md#getrennte-empfangsprüfung-im-simulator), [simulierte Übergabe zwischen Empfänger und HA](P2_CONTROL_QUALIFICATION.md#übergabe-zwischen-empfänger-und-ha), [Abbruch an der Übergabe](P2_CONTROL_QUALIFICATION.md#abbruch-an-der-übergabe-des-stellbefehls), [lokale Verarbeitungszeit](../tests/test_p2_passive_dispatch.py) und [Ein und Aus in HA mit lokalem Gegenstück](P2_CONTROL_QUALIFICATION.md#intensivlüftung-mit-lokalem-gegenstück) mit [verzögerter Reglerstufe](../tests/test_bde_ha_boost_transitions.py) sowie [Verzögerung zwischen Empfang und Verarbeitung](../tests/test_bde_receiver_latency.py) geprüft. In [35 parallelen Mitschnitten](P2_CONTROL_QUALIFICATION.md#weshalb-die-ha-aufnahmen-kein-sendefenster-ergeben) fehlt HA eine ausreichend lange Folge einzeln empfangener Telegramme. Bei der [Wiedergabe mit den aufgezeichneten Zeitabständen](P2_CONTROL_QUALIFICATION.md#wiedergabe-mit-den-aufgezeichneten-zeitabständen) kamen alle Bytes an, einzelne Telegramme aber gebündelt. Der [Vergleich ganzer Minuten](../tests/test_p2_recent_timing.py) zeigt Pausen auch außerhalb der ersten zwei Sekunden. [Zeitfenster und Ausgangslage](P2_CONTROL_QUALIFICATION.md#zeitfenster-und-anlagenzustand) am Testzugang für Ein und Aus getrennt geprüft. | [Lesepausen am Minutenwechsel](P2_CONTROL_QUALIFICATION.md#lesepausen-beim-minutenwechsel) mit den [vier nachgestellten Verzögerungen](P2_CONTROL_QUALIFICATION.md#vier-arten-von-lesepausen) und [Messwerten derselben Pause](DIAGNOSTICS.md#eine-einzelne-lesepause-untersuchen) am vorgesehenen HA-Empfänger passiv prüfen. Vor dem begleiteten Versuch [Höchstwerte beider Richtungen, aktuelle Empfangsfolge und Messwerte](DIAGNOSTICS.md#zeitfenster-und-ausgangszustand-der-intensivlüftung) gemeinsam prüfen. |
| 5 · Dauer und Restzeit | [Beschädigte, geteilte und unbekannte Dauerantworten](../tests/test_boost_timer_continuity.py) unterschieden. [Laufzuordnung bei verzögertem Speichern und Zeitrücksprung](../tests/test_boost_run_identity.py). [Vier kurze Läufe mit vorheriger 30-Minuten-Antwort](P2_CONTROL_QUALIFICATION.md#dauer-und-restzeit). [Laufbericht](DIAGNOSTICS.md#letzten-lauf-der-intensivlüftung-vergleichen) mit allen 26 vollständigen Folgen in überlappenden Exporten abgeglichen. Sechs frühere Aufnahmen ausgewertet. [Geteilte Meldungen und verspätete Direktantworten](../tests/test_bde_boost_delivery.py) in HA geprüft. [Zeitpunkt des Empfangs und Erhalt der Startdauer](../tests/test_bde_boost_timing.py), [beide Reihenfolgen beim Ende](../tests/test_bde_boost_transitions.py), [manuellen Stopp während der Speicherung](../tests/test_boost_timing_journal.py) und [manuellen Start mit getrennter Vorwahl](../tools/check_p2_native.py) in HA nachgestellt. | Zweite Vorwahl, vollständige Läufe und automatisches Ende mit der Anzeige am Gerät vergleichen. Daueränderung bleibt gesperrt. |
| 6 · Zentraler Sollwert | [Unbekannte und abgelaufene Betriebsart](../tests/test_p2_target_safety.py) und [Neuer Sollwert nach Rückkehr zu Komfort](../tests/test_p2_target_context.py). [HA-Zahlenfeld und Rücklesung offline](../tests/test_bde_temperature_ha.py) für 21,0 → 20,5 → 21,0 °C. [Empfangsfenster, getrennte Aufträge und Abbruch](P2_CONTROL_QUALIFICATION.md#zentraler-sollwert) mit lokalem Gegenstück geprüft. [Sechs übereinstimmende Direktantworten in Komfort und regelmäßige Meldungen in vier Betriebsarten](P2_CONTROL_QUALIFICATION.md#sollwerte-nach-betriebsart). [Ungültige Eingänge](../tests/test_bde_invalid_inputs.py) sperren die betroffene Bedienung. | Den Wechsel in beide Richtungen mit HA und BDE gegen `0194` und `0227` prüfen. Schritte und Grenzen je Betriebsart klären. |
| 7 · Wärme- und Kühlfreigabe | [Vergleich von Dialogen und gespeicherten Antworten](P2_CONTROL_QUALIFICATION.md#betriebsart-und-zentrale-freigaben). Beim [Vergleich vor und nach dem Moduswechsel](P2_CONTROL_QUALIFICATION.md#verhalten-der-vier-signale-beim-betriebsartenwechsel) änderte sich `022C` einmal erst in der vierten Runde. Der [Komfort-Vergleich](P2_CONTROL_QUALIFICATION.md#kühlfreigabe-in-komfort) belegt die Kühlwahl bei vollständig und rechtzeitig empfangener Antwortfolge. Die [vier BDE-Antworten zu 0258, 025B, 0261 und 0262](P2_CONTROL_QUALIFICATION.md#gegenprobe-zur-freigabe-der-wärmeelemente) unterscheiden bei stehendem Verdichter Ja und Nein nicht. [Wechselnde Betriebswerte](../tests/test_p2_mode_options.py) ändern daran in der Simulation nichts. Beim [externen Versuch](P2_CONTROL_QUALIFICATION.md#wärmeelementfreigabe-in-komfort) folgten `023F` und `028F` beiden Änderungen von `023F`. Die [Offline-Prüfung](../tests/test_bde_ptc.py) verlangt beide Rücklesungen. Das [Menü](DIAGNOSTICS.md#betriebsart-und-freigaben) trennt entfallene Fragen von unbekannten Antworten und explizitem Nein. | Beide Freigaben separat über HA abnehmen. Laufenden Verdichter, Erhalt bei Neustart und Moduswechsel sowie PTC-Wohnen getrennt prüfen. |
| 8 · Betriebsarten | 17 direkte Modusantworten passen zu `020A`. [Alle fünf Anzeigen](P2_CONTROL_QUALIFICATION.md#alle-fünf-betriebsarten-am-bedienteil) und [Wiederanlauf nach Aus](P2_CONTROL_QUALIFICATION.md#wiederanlauf-nach-aus) bei manueller Bedienung verglichen. [Verzögerte Rückmeldungen in beiden Eco-Modi und Ofen](../tests/test_p2_mode_phases.py) und [Verwerfen veralteter Reglerstufen](../tests/test_p2_level_invalidation.py) offline geprüft. Die [Vorprüfung in HA](../tests/test_bde_mode_ha.py) sperrt Wechsel ohne gesicherten Erhalt beider Freigaben. [Verzögerte Meldungen](../tests/test_bde_sample_age.py) und [geteilte Direktantworten](../tools/check_p2_native.py) geprüft. | Anlauf und Nachlauf mit vollständigen Telegrammen, direkte Antworten und Erhalt beider Freigaben in allen unterstützten Richtungen prüfen. HA-Wechsel jeweils separat abnehmen. |
| 9 · Gemeinsame Änderungen | [Rechte, Reservierung, Stellversuch, Teilbestätigung und Gegenbedienung](../tests/test_bde_mode_change.py) mit simulierten Zuständen geprüft. Die [Vorprüfung](../tests/test_p2_mode_options.py) prüft explizite Felder am Ziel und ihre Reihenfolge ab dem Ausgangsmodus. Die Rechte werden bis zur letzten Rückmeldung geprüft. Fehlende Einzelwerte und widersprüchliche Rückmeldungen bleiben unterscheidbar. | Datenpunkte, Reihenfolgen und Rücklesung pro Freigabe belegen. Danach HA-Schalter und gemeinsamen Aufruf am Gerät abnehmen. |
| 10 · Feste Eco-Stufen | [Wiederholte Anforderung ohne neue Intensivmeldung und beschädigte Direktantworten](../tests/test_p2_eco_context.py). [19 direkte Antworten und Heizlauf](P2_CONTROL_QUALIFICATION.md#eco-auswahl-und-luftstufenvergleich). 1 angefordert und 3 gemeldet. Eco Winter 3 ↔ 2 und [verspätete Rückmeldungen](../tests/test_bde_eco_delivery.py) in HA simuliert. [Eco Sommer mit 4](P2_CONTROL_QUALIFICATION.md#eco-sommer-mit-feststufe-und-auto) im Mitschnitt mit Intensivlüftung Aus und in HA mit 0 min Restzeit. | Feststufen 1–4 in beiden Eco-Modi an HA und BDE abnehmen. Für feste 4 gespeicherte Wahl und Timer am Gerät gegenprüfen. |
| 11 · Auto | [Feststufe 1 und Auto](P2_CONTROL_QUALIFICATION.md#eco-sommer-mit-feststufe-und-auto) liefern beide Anforderung 1. Die Auswahl bleibt ohne Direktbeleg unbekannt. [Folgeaktionen bei uneindeutiger Auswahl](../tests/test_bde_followup_feedback.py) lokal geprüft. | Feststufe und Auto bei gleicher Anforderung direkt vergleichen, den nächsten Programmwechsel und die Rückkehr aus Komfort prüfen. Das Wochenprogramm bleibt am BDE. |

## T300 mit Software 0038 und Geräteuhren

| Paket | Vorhandener Nachweis | Nächster Prüfpunkt |
|---|---|---|
| 12 · Sieben Rechte | [Einzelauswahl, Sammelauswahl und Altprofile](T300_CONTROL_QUALIFICATION.md). [Veraltete Dialoge](../tests/test_t300_options_revision.py), [Rechteentzug beim Einrichten](../tests/test_t300_setup_permissions.py), [Profil- und Rechtewechsel während der Journalprüfung](../tests/test_t300_grant_transitions.py) und [120 simulierte Änderungen bei 17 lokalen HA-Starts](T300_CONTROL_QUALIFICATION.md#sieben-rechte-nach-einem-neustart) geprüft. | Wirksame Rechte am Gerät mit den gewählten Funktionen vergleichen. |
| 13 · Eingabegrenzen und Fehler | Frühere Displayvergleiche im gemeinsamen Profil. [Abgleich aller sieben Werte nach Rechtewechsel](../tests/test_t300_reconciliation_observation.py) mit Wechsel der Verbindung oder des Firmware-Nachweises simuliert. [Einheiten und zulässige Schritte](../tests/test_control_number_units.py) im HA-Dienst und [ungültige Vorablesungen aller sieben Zielwerte](../tests/test_t300_invalid_preflight.py), [fehlende oder doppelte Freigabe beim Versand](../tests/test_t300_commands.py) und [200-ms-Grenze vor der Übergabe](../tests/test_t300_individual_setup.py) geprüft. [Displayänderung zwischen Ablesung und Abgleich](../tests/test_t300_reconciliation_observation.py), [Abbruch beim Speichern des Abgleichs](../tests/test_t300_reconciliation_cancel.py), [Prozessabbruch vor dem Echo und lesender Abgleich](T300_CONTROL_QUALIFICATION.md#abbruch-zwischen-schreibversuch-und-echo), [Rechteentzug und wartender Abgleich](../tests/test_t300_inflight_permissions.py), [Einzelrechte](../tests/test_t300_individual_setup.py), [Doppelbelegung](../tests/test_t300_endpoint_ownership.py) und [Wechsel des Anschlusses](T300_CONTROL_QUALIFICATION.md#adresse-port-oder-modbus-geräte-id-ändern) simuliert. | Bedienung zwischen letzter Vorablesung und Senden bleibt ein offener Konflikt. D01 und D03 am Gerät abgrenzen. Geänderte Bedienwege und D04 als Einzelrecht gesondert prüfen. |
| 14 · Uhrvergleich | [P2-Kalender](CLOCK_SYNC.md), [ausstehender Empfang am Anschluss](../tests/test_p2_clock_unread.py), [Gegenbedienung bis zur letzten Prüfung](../tests/test_p2_clock_confirmation.py), [widersprüchliche Meldungen, verspätete Entsperrung und Zeitsprung vor dem Echo](../tests/test_p2_clock_continuity.py), [T300-Sensoren](../tests/test_t300_clock_observation.py), [Sperre bei widersprechender Softwareversion](../tests/test_t300_clock_firmware.py), [zwei manuelle Zeitvergleiche](T300.md#zwei-manuelle-zeitvergleiche), [128 Kalenderkombinationen beim Jahreswechsel](../tests/test_t300_calendar_readback.py), [Zeit- und Softwarewechsel](../tests/test_t300_clock_continuity.py), [vorübergehender Sprung der HA-Uhr bei D06](../tests/test_t300_calendar_integrity.py) und [lesender Abgleich alter Minutenaufträge](T300_WRITE_ACCEPTANCE.md#bounded-h201-minute-qualification) | [Blockabruf auf 0038](T300_CONTROL_QUALIFICATION.md#024--uhr-getrennt-freigeben) belegt. Minutenwechsel gleichzeitig mit dem Display vergleichen. Reihenfolge und vollständige Übernahme des Kalenders bleiben offen. |
| 15 · Automatische Uhrenkorrektur | [P2-Zeitumstellung](../tests/test_auto_clock_sync.py), [verspätete oder geteilte Kalenderdaten](../tests/test_p2_clock_delivery.py) und [Rückkehr nach Empfangspause](../tests/test_reconnect_clock.py) zusammen simuliert, auch bei ausbleibender Bestätigung vor 04:15 Uhr und nach Neuladen. [T300-Zeitvergleich](../tests/test_t300_clock_pair.py) und [Rückkehr nach drei langen Lesepausen](T300_CONTROL_QUALIFICATION.md#rückkehr-nach-einer-lesepause) rein lesend geprüft. [Beide Einträge in einer HA-Instanz](../tests/test_paired_clock_recovery.py), [Zeitversatz der T300](../tests/test_t300_clock_time_change.py), [Vorauseilen und Stillstand über mehrere Minuten](../tests/test_p2_clock_progress.py), [stehende und springende P2-Uhr](../tests/test_p2_clock_rollovers.py), [weitere Unterbrechung nach fehlendem Echo](../tests/test_clock_journal_recovery.py) und [Blueprint nach erneut passender Uhr](../tests/test_clock_button_automation.py) simuliert. Die drei Lesepausen enthalten keine D06-Ablesung. | Beide Auslöser am Gerät prüfen. Die [automatischen T300-Prüfungen](T300.md#uhr-automatisch-prüfen) vergleichen nur. Die Korrektur bleibt bis zum Nachweis der vollständigen Kalenderübernahme gesperrt. |

## Abnahme vor der Veröffentlichung

| Paket | Stand und offener Nachweis |
|---|---|
| 16 · Versuchsfunktionen | [Rohdiagnosen und 15 HA-Aktionen](CONTROL_DIAGNOSTICS.md) eingeordnet. [BDE-Bedienrechte](ENTITY_ORGANIZATION.md#anzeige-und-bedienung-am-p2-referenzgerät) mit [Kennungen und Widerruf](../tests/test_p2_entity_contract.py) geprüft. [Veraltete P2-Formulare](../tests/test_bde_control_entities.py), verspätete Telegramme und T300-Leserwechsel geprüft. Beim [Versionswechsel](CONTROL_UPGRADE.md) sind die drei Bitverläufe und eine Testautomation erhalten geblieben. Der [Funktionsabgleich](../tests/test_control_inventory.py) umfasst die tatsächlich registrierten Entitäten, Aktionen, Optionen und Übersetzungen. |
| 17 · Bedienung und Darstellung | [Neuinstallation und Wechsel](CONTROL_UPGRADE.md#neuinstallation-und-einzelgeräte) für P2 und T300 einzeln und zusammen, Rechteentzug und Thermostatverweise in lokalem HA geprüft. [Beide Karten](CARD_ACCEPTANCE.md) in Chromium und WebKit mit simulierten Zuständen geprüft. [Vier Dialogaufrufe und zwei Umbenennungen](CARD_ACCEPTANCE.md#detaildialoge-in-der-ha-oberfläche) im lokalen HA-Frontend geprüft. Persönliche Dashboards und Automationen an der Installationskopie abgleichen. |
| 18 · Sicherung | [Archivprüfer für P2 und T300](CONTROL_UPGRADE.md#dateien-offline-prüfen) mit Aufnahmen, [widersprüchlichen Aufnahmegrenzen](../tests/test_verify_hesp_archive.py) und [fehlenden D04-Lesungen](../tests/test_t300_archive_retention.py) geprüft. [Bestandsvergleich](CONTROL_UPGRADE.md#alle-t300-aufnahmen-vergleichen) erkennt auch [fehlende Vorgänger](../tests/test_t300_recording_sets.py). [Neuladen und Anschlusswechsel](CONTROL_UPGRADE.md#p2-aufnahmen-beim-neuladen) mit [aktiven und unterbrochenen Fenstern](../tests/test_p2_capture_retention.py) geprüft. [Unabhängige Kopien der Aufnahmen](../tests/test_capture_snapshot.py) und [P2-Auftragsdateien samt Markierungen](CONTROL_UPGRADE.md#p2-aufträge-vor-dem-rückweg-vergleichen) geprüft. Vor dem tatsächlichen Wechsel alle benötigten Fenster und Dateien abgleichen. |
| 19 · Upgrade und Rückweg | [Wechsel ab 0.24.0](CONTROL_UPGRADE.md#reproduzierbarer-wechseltest) mit getrennten Rechten und Uhrprüfungen. Frühere Simulationen ab 0.17.6, 0.18.1 und 0.19.0 mit beiden Geräten, Raum, vier Verläufen einschließlich Zähler und Datenlücke, Rechten und unveränderten abgeschlossenen P2-Journalen geprüft. Im Basisprofil und im erweiterten Profil bleiben beide T300-Aufnahmen erhalten. [Dateiwechsel während der Journalprüfung](../tests/test_t300_continuity.py) verhindern die Freigabe. Der Vergleich erkennt den Unterschied zwischen einer älteren gültigen Sicherung und einem neueren offenen Auftrag bei [P2](CONTROL_UPGRADE.md#p2-aufträge-vor-dem-rückweg-vergleichen) und [T300](CONTROL_UPGRADE.md#t300-auftragsjournal-vor-dem-rückweg-vergleichen). Abnahme an isolierter Installationskopie mit der endgültigen Version steht aus. |
| 20 · Lieferumfang | [Einrichtung](GETTING_STARTED.md), [Rückweg](CONTROL_UPGRADE.md) und [englische Übersicht](../README.en.md) beschreiben die bisherigen Rechte, beide Uhrprüfungen und die Aufnahmen. Der Kandidat enthält die beiden Gerätekarten. |
| 21 · Unabhängige Kontrolle | Die [Projektprüfung](../.github/workflows/tests.yml) umfasst die Entitäten, Aktionen, Karten und simulierten HA-Starts. Bei der [Veröffentlichung](../.github/workflows/release.yml) gelten zusätzlich HACS, Hassfest, die vollständige Wechselprobe und der Abgleich der Archive mit dem signierten Dateibaum. Die Geräteabnahme bleibt getrennt. |
| 22 · HACS | Nach Freigabe den signierten Stand, Tag, Archiv und angebotene Version vergleichen. Bisherige Releases erhalten. |
| 23 · Eigene Installation | Nach separater Freigabe Sicherung, geladene Version, beide Geräte, Karten, Rechte, Zähler und Verlauf prüfen. |

Für jeden Gerätevergleich Versionsstand, Gerätezuordnung, wirksame Rechte,
Ausgangslage, geplante Änderung und Abbruchbedingungen festhalten. Danach
Anzeige, Rücklesung, Folgewerte und Endzustand mit dem Beleg verknüpfen.
Bei einem unklaren Ausgang oder einer Bedienung am BDE keine Wiederholung
und keine automatische Rückstellung auslösen.

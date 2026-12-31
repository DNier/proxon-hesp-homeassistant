# Versionshinweise

Die Abschnitte beschreiben jeweils den Stand bei Veröffentlichung. Für einen
GitHub-Release wird ausschließlich der Abschnitt seiner Version verwendet.

## 1.0.3 – Freigaben und Intensivdauer automatisch auslesen

- **P2 mit BDE.** Home Assistant kann die Freigaben für Wärmeelemente und aktive Kühlung automatisch anzeigen. In Komfort bleibt die vorgewählte Dauer auch bei ausgeschalteter Intensivlüftung sichtbar.
- **Aktivierung.** Öffne im HESP-Eintrag **Konfigurieren → BDE-Bedienung konfigurieren** und aktiviere **Freigaben und Vorwahl der Intensivlüftung automatisch auslesen**. Die Option ist standardmäßig aus. Sie sendet ausschließlich Leseanfragen und erteilt keine zusätzlichen Schreibrechte.
- **Aktualisierung.** Unter stabilen Bedingungen aktualisiert Home Assistant die gespeicherten Werte etwa alle zwei Minuten. Bei Verbindungsverlust verwirft es die Anzeige sofort. Eine Bedienung hat Vorrang. [Details zur P2-Bedienung](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/P2_CONTROL.md#freigaben-und-intensivdauer-automatisch-anzeigen)
- **Update.** Vor dem Neustart [Aufnahmen sichern](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/CONTROL_UPGRADE.md#vor-dem-neuladen). Nach dem Update Home Assistant neu starten. Bestehende Einstellungen bleiben erhalten.

## 1.0.2 – Schnellere Betriebsartwechsel an der P2

- **Betriebsart.** Bei einem reinen Moduswechsel liest Home Assistant die Betriebsart, schreibt sie einmal und liest sie direkt zurück. Damit entfallen sechs Leseabfragen. Wer gleichzeitig eine Freigabe ändert, behält den Vergleich der gespeicherten Freigaben.
- **Rückmeldung.** Der Wähler zeigt die vom BDE zurückgelesene Betriebsart sofort an. Die Bestätigung über die regulären Meldungen läuft im Hintergrund. Für abhängige Schritte können Automationen mit `proxon_hesp.require_bde_result` auf das endgültige Ergebnis warten. Gesendete Stellbefehle werden bei fehlender Bestätigung nicht wiederholt.
- **Luftstromkarte und Verlauf.** Aktuelle P2-Werte bleiben bei vorübergehender Bediensperre sichtbar. Die Karte kennzeichnet gesperrte Bedienelemente mit einem Schloss. Bei Verbindungsverlust oder veralteten Daten bleibt die Anzeige „Nicht verfügbar“.
- **Update.** Vor dem Neustart [Aufnahmen sichern](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/CONTROL_UPGRADE.md#vor-dem-neuladen). Nach dem Update Home Assistant neu starten und das Dashboard neu laden. Die bisherigen Einstellungen bleiben erhalten.

## 1.0.1 – Bedienung in beiden Karten und zuverlässigere BDE-Sendefenster

- **P2 mit BDE.** Wenn Home Assistant ein Sendefenster verpasst, kann die Integration vor dem ersten Senden das nächste geeignete Fenster nutzen. Sie prüft den aktuellen Zustand erneut. Bereits gesendete Befehle werden bei unklarer Antwort nicht automatisch wiederholt.
- **Luftstromkarte und T300-Karte.** Beide Karten zeigen die in Home Assistant freigegebenen Bedienelemente direkt am Gerät. Das Öffnen der Karte löst keinen Befehl aus. Mit `hide_controls: true` bleibt die bisherige reine Anzeige erhalten.
- **Intensivlüftung.** Die P2 erkennt auch eine Dauer von 35 Minuten in der passiven Rückmeldung.
- **Update.** Vor dem Neustart [laufende Aufnahmen sichern](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/CONTROL_UPGRADE.md#vor-dem-neuladen). Nach dem Update Home Assistant neu starten und das Dashboard neu laden. Bestehende Freigaben bleiben erhalten.

## 1.0.0 – P2 im Alltag bedienen und die Geräteuhren abgleichen

- **P2 mit BDE.** Fünf Betriebsarten, zentraler Sollwert von 18 bis 30 °C sowie getrennte Freigaben für Wärmeelemente und aktive Kühlung. Die Freigaben lassen sich auch beim Moduswechsel ausdrücklich mitgeben. Eingriffe am Bedienteil haben Vorrang.
- **Lüftung.** Beide Eco-Modi bieten die Stufen 1 bis 4 für direkte Bedienung und HA-Zeitpläne. In Komfort regelt die Anlage die Stufe. Die Intensivlüftung bietet Ein/Aus, 30 bis 120 Minuten Vorwahl und eine gekennzeichnete Restzeitschätzung.
- **Geräteuhren.** Der automatische Abgleich ist je Gerät optional. An der T300 mit Software 0038 kann HA bei bestätigter Abweichung die Stunde und die Minute stellen. Datum und Wochentag bleiben unverändert.
- **P2-Empfang.** HA berücksichtigt zusammen eintreffende Messmeldungen, lässt dem Gateway Zeit zum Umschalten und prüft das Sendefenster erneut. Bei der Intensivlüftung erkennt HA auch die dokumentierten Lüftermeldungen im Heizbetrieb. Es gibt keine automatische Wiederholung eines unbestätigten Stellbefehls.

Bestehende Einträge und Freigaben bleiben erhalten. Bitte vor dem Neustart [Aufnahmen sichern](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/CONTROL_UPGRADE.md#vor-dem-neuladen). [P2-Bedienung und Gerätenachweise](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/P2_CONTROL.md) · [T300 und Hinweise zum Display](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/T300.md)

## 1.0.0rc4 – Zeitfenster für die P2-Bedienung

Die P2-Bedienung erkennt geeignete Zeitfenster auch dann, wenn Home Assistant
zwischen zwei Fenstern mehrere vollständige Messmeldungen zusammen erhält.
Zuvor konnte schon ein solches Paket eine direkte Abfrage verhindern.
An den Grenzen des Fensters bleiben einzelne Telegramme erforderlich.
Die Änderung schaltet keine zusätzlichen Bedienrechte frei.

## 1.0.0rc3 – Betriebsarten, Freigaben und automatische Uhrkorrektur

Diese Vorabversion erweitert die P2-Bedienung und die Zeitkorrektur an der T300 mit Software 0038.

- Die P2 bietet fünf Betriebsarten. Wärmeelemente und aktive Kühlung lassen sich einzeln oder beim Wechsel ausdrücklich auswählen. HA prüft die gespeicherten Freigaben vor und nach dem Wechsel. Eine unbestätigte Änderung stoppt die weitere Folge.
- Der zentrale Sollwert reicht von 18 bis 30 °C. Eco Winter und Eco Sommer bieten vier feste Stufen. Die Intensivlüftung hat eine einstellbare Dauer von 30 bis 120 Minuten und eine geschätzte Restzeit. Ein laufender Verdichter sperrt die Bedienung nicht mehr pauschal.
- Die T300 kann nach einer Unterbrechung oder Zeitumstellung eine bestätigte Abweichung von Stunde und Minute korrigieren. Dafür im kombinierten Profil die gewünschten Uhrprüfungen und die gesonderte Automatik aktivieren.
- Auto und Wochenprogramm bleiben am BDE. Die neuen Schreibwege sind noch nicht vollständig am Gerät bestätigt. Vor dem HA-Neustart Aufnahmen exportieren und bestehende Automationen prüfen.

## 1.0.0rc2 – T300-Uhr auf HA-Zeit stellen und BDE-Einstellungen lesen

Diese **Vorabversion** ergänzt zwei manuelle Aktionen für die P2.
Wähle unter Entwicklerwerkzeuge → Aktionen den P2-Eintrag. Du brauchst
die jeweilige bestehende Freigabe und das Bedienrecht für die Entität.

- **Betriebsart am BDE lesen** (`proxon_hesp.read_bde_mode`) vergleicht
  die laufende Meldung mit einer direkten Antwort. Bisher sind nur die
  direkten Codes für Komfort und Eco Winter zugeordnet.
- **Vorwahl der Intensivlüftung am BDE lesen**
  (`proxon_hesp.read_bde_boost_preset`) liest in Komfort die Vorwahl
  auch bei laufendem Verdichter. Die Lüftung bleibt unverändert.
  Nur 30 Minuten sind bisher direkt belegt.

Beide P2-Aktionen stellen höchstens eine Anfrage und benötigen ein sicheres
Zeitfenster. Sie verändern keine Einstellung. Beide Aktionen wurden in HA
simuliert. Der Abgleich an der P2 steht aus.

**T300 mit Software 0038.** Mit `proxon_hesp.sync_t300_clock` können
Administratoren Stunde und Minute einmalig auf HA-Ortszeit stellen. Die Aktion
erfordert die kombinierte Bedienung, eine ausdrückliche Bestätigung,
`Europe/Berlin`, 24-Stunden-Format sowie gleiches Datum und gleichen Wochentag.
HA sendet höchstens einen Stellbefehl und liest den vollständigen Kalender
zweimal zurück. Datum und Wochentag bleiben unverändert. Die automatischen
Prüfungen bleiben rein lesend. Der Gerätenachweis für das Schreiben der
Stunde und die gemeinsame Änderung beider Werte steht aus.

Vor dem Update die Aufnahmen sichern und vorhandene Einträge behalten.
Nach Nutzung der Uhrkorrektur erkennen ältere Versionen den neuen
Journaleintrag nicht. Das Auftragsjournal beim Rückweg erhalten.

## 1.0.0rc1 – Wechsel von 0.24.0 und zurück

Diese **Vorabversion** richtet sich an die P2 mit BDE und die T300 mit
Software 0038. Die Bedienwege und Gerätekennungen von 0.24.0 bleiben
erhalten. Es kommen keine Schreibrechte hinzu.

- **P2.** Der Dialog erklärt, dass das Abwählen der P2-Anzeige alle fünf
  BDE-Rechte einschließlich der Wärmeelemente entzieht. In Komfort kannst
  du die Intensivlüftung bei 30 Minuten Vorwahl unter den bisherigen
  Bedingungen schalten. Vorwahl, Betriebsart, Kühlfreigabe und Auto
  bleiben am BDE. Die Bedienfolge aus HA steht am Gerät noch aus.
- **T300.** Für die Rückkehr zu den Standardwerten die Auswahl leeren
  und „Alle freigeben“, Wiederverbindung, beide Uhrprüfungen und
  „Zusätzliche Messwerte“ ausschalten. Die Uhrprüfungen lesen nur.
  Der Vergleich beim Minutenwechsel und D04 als Einzelrecht sind am
  Gerät noch offen. Reagiert das Bedienteil nicht mehr, deaktiviere
  den T300-Eintrag in HA.
- **Vor Update und Rückweg.** Automationen pausieren, offene Aufträge
  klären und P2-Aufnahmen exportieren. T300-Aufnahmen beenden und
  zusammen mit Konfiguration, Datenbank und Auftragsdateien sichern.
  Beim Rückweg auf 0.24.0 nur den Integrationscode austauschen.
  Aktuelle Journale und Markierungen behalten. Nach dem Neustart
  Kennungen, Rechte, Zähler und Verlauf vergleichen. Eine Wahl am BDE
  hat Vorrang. Unbestätigte Aufträge nie wiederholen.

[Anleitung für Update, Sicherung und Rückweg](https://github.com/DNier/proxon-hesp-homeassistant/blob/v1.0.0rc1/docs/CONTROL_UPGRADE.md)

## 0.24.0 – Geräteuhren mit Home Assistant vergleichen

Diese **Vorabversion** unterscheidet eine klare Zeitabweichung von einer
unsicheren Ablesung. Bisherige Einstellungen und Bedienrechte bleiben erhalten.

- **P2** – Widersprechen sich Kalender und separate Uhrzeit, zeigt
  **Letzte Uhrprüfung** den Konflikt. Die Integration stellt die Uhr dann
  nicht und bestätigt auch keinen laufenden Abgleich. Bei einer Minute
  Differenz bleibt die Uhr auch bei manueller Bedienung unverändert.
  Die beiden optionalen Automatiken für Empfangspausen und Zeitumstellung
  bleiben getrennt einstellbar.
- **T300 mit Software 0038** – Unter **Konfigurieren** kannst du
  **Uhr nach Lesepause prüfen** und **Uhr bei Zeitumstellung prüfen** einzeln
  einschalten. Beide Optionen sind zunächst aus. Jede aktiviert die
  zusätzlichen Messwerte. Nach mindestens fünf Minuten Ausfall und zwei
  stabilen Lesezyklen oder am Tag der Zeitumstellung um 04:15 Uhr vergleicht
  HA zwei Ablesungen. Unter **Letzte Uhrprüfung** steht das Ergebnis.
- Der manuelle Blockabruf der T300 ist belegt. Die automatische Abfolge
  ist simuliert. Der genaue Minutenwechsel am Display und die sichere
  Übernahme eines vollständigen Kalenders sind offen. HA stellt die T300-Uhr
  nicht. Offene Aufträge bleiben gesperrt.
- Reagiert das T300-Bedienteil während der Abfragen nicht mehr, deaktiviere
  den Eintrag in Home Assistant. Das Stoppen einer Aufnahme allein beendet
  die Abfragen nicht.

## 0.23.0 – T300 direkt einrichten und bedienen

In dieser **Vorabversion** wählst du bei der Einrichtung die Wärmepumpe
oder den T300-Warmwasserspeicher mit Software 0038. Bestehende Einträge,
Kennungen und Berechtigungen bleiben erhalten. Neue Einträge starten
mit Lesezugriff.

- Öffne am T300-Eintrag **Konfigurieren**. Wähle Betriebsfreigabe,
  Warmwasser-Solltemperatur, BOOST, Heizstab-Solltemperatur, Display-Standby,
  Legionellenfunktion und PV-Vorrang einzeln oder mit **Alle freigeben**.
  Prüfe die Änderungen vor dem Bestätigen. Sie gelten auch für Automationen.
  Die Uhr bleibt ausgenommen.
- **Zusätzliche Messwerte** und die automatische Wiederverbindung lassen
  sich auch ohne Bedienrechte nutzen. Das Speichern verstellt keine
  Gerätewerte. Für Schreibbefehle muss F17 am Gerät freigegeben sein.
- Alle sieben Funktionen wurden gemeinsam an Software 0038 erprobt.
  Die neue Einzelwahl wurde in Home Assistant simuliert. Die Grenzen für
  D01 und D03 sind vorläufig. Bleibt ein Auftrag offen, prüfe die Anzeige
  am Speicher und gleiche den Wert ab, ohne den Befehl zu wiederholen.
- Reagiert das Bedienteil während der Abfragen nicht mehr, deaktiviere
  den T300-Eintrag in Home Assistant. Das Beenden einer Aufnahme allein
  stoppt die Abfragen nicht.

## 0.22.0 – Feste Luftstufen in Eco Winter und Eco Sommer

Diese **Vorabversion** erweitert die vorhandene Eco-Auswahl der P2 mit BDE
Comfort auf die festen Stufen 1 bis 4. Die bisherige Freigabe und die
Entitätskennung bleiben erhalten. Prüfe vor dem Update Automationen, die
„nächste“ oder „vorherige“ verwenden oder in Eco Sommer laufen.

- Wähle die Betriebsart am BDE. Die Stufenwahl erfordert 21 °C Soll,
  stehenden Verdichter, reguläre Ventilstellung und Intensivlüftung Aus.
  Die feste 4 startet keine Intensivlüftung. In Komfort gibt es keine
  Stufenwahl.
- Das Auswahlfeld zeigt die Anforderung. Die Details zeigen die
  Reglerstufe und die direkt bestätigte Wahl getrennt. Mit
  `proxon_hesp.read_bde_eco_level` kannst du diese Werte einmal
  abfragen, auch wenn der Regler die Anforderung übersteuert.
- Bei einer Änderung prüft HA die bisherige Wahl am BDE und wartet auf
  die direkte Rücklesung sowie die regulären Meldungen. Bei unklarer
  Wirkung am BDE nachsehen und den Auftrag nicht wiederholen.
- Die Schaltfolge über HA wurde simuliert. Der externe Versuch an der P2
  belegt den Wechsel 3 → 2 → 3 in Eco Winter. Auto und Wochenplan
  bleiben am BDE.
- Ältere Versionen können einen letzten Eco-Auftrag mit Stufe 1 oder 4
  nicht einlesen. Bewahre das Journal und die zugehörige Markierung auf.

## 0.21.0 – Wärmeelemente in Komfort freigeben

Diese **Vorabversion** ergänzt die P2 mit BDE Comfort. Die bisherigen
Einstellungen und Entitätskennungen bleiben erhalten. Das neue Bedienrecht
**Wärmeelemente freigeben (Komfort)** ist zunächst aus.

- Der Schalter ändert die zentrale Freigabe bei 21 °C, Stufe 3,
  ausgeschalteter Intensivlüftung, stehendem Verdichter und freigegebener
  Kühlung. Der externe Versuch belegt die Änderung am Gerät. Der Ablauf
  über Home Assistant wurde bisher nur simuliert.
- Unter **Betriebsart** unterscheiden die Freigaben in allen fünf Modi
  Ja, Nein, Unbekannt und Entfällt. Die Werte zeigen keine Heizleistung an.
  Betriebsart und Kühlfreigabe wechselst du weiterhin am BDE.
- Mit `proxon_hesp.set_bde_mode` kannst du die Wärmeelemente einzeln
  angeben oder die vorhandene Betriebsart und Kühlfreigabe mitprüfen.
  Ein ungeklärter Wechsel stoppt den gesamten Auftrag.
- Bei unbestätigter Wirkung nutze `proxon_hesp.read_bde_permissions`
  unter denselben Bedingungen. Diese Aktion liest beide Freigaben
  ohne erneuten Stellbefehl.

Ältere Versionen können einen letzten Auftrag für Wärmeelemente im
P2-Journal nicht lesen. Bewahre das Journal auf und beachte die
[Hinweise zum Rückweg](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.21.0/docs/CONTROL_UPGRADE.md#wärmeelemente-ab-0210).

## 0.20.0 – Zentralen Sollwert und Vorwahl am BDE abgleichen

Diese **Vorabversion** ergänzt die Anzeigen der P2 mit BDE Comfort.
Die bisherigen Entitäten und Einstellungen bleiben erhalten.

- Unter **Solltemperatur → Attribute** siehst du die zuletzt direkt am
  BDE gelesene Temperaturvorgabe und den Vergleich mit der regulären
  Sollwertmeldung. Beides erscheint auch am verfügbaren Zahlenfeld
  **BDE-Solltemperatur in Komfort**. Die direkte Antwort gilt höchstens
  30 Sekunden. Das Zahlenfeld folgt weiter der regulären Meldung.
- In Komfort sind 20,5 und 21,0 °C als zentrale Vorgabe möglich.
  Einzelraumthermostate bleiben eigenständig. Prüfe bei einer Änderung
  den **BDE-Auftragsstatus**. Ein übereinstimmender Wert allein bestätigt
  keinen Auftrag.
- **Intensivlüftung und Vorwahl (Komfort)** nutzt die bisherige
  Schaltfreigabe. Die 19 Werte von 30 bis 120 Minuten in Fünferschritten
  wählst du weiterhin am BDE. Für Ein und Aus über HA müssen dort
  30 Minuten eingestellt sein. Der Schreibweg für die Dauer ist am Gerät
  noch offen und bleibt gesperrt.
- **Intensivlüftung aktiv** und der Schalter zeigen einen unbestätigten
  Vorwahlcode getrennt von der belegten Dauer beim Start. Nur ein
  bestätigter HA-Start mit durchgehendem Empfang erlaubt eine geschätzte
  Restzeit. Eine spätere Vorwahl startet die Zeitrechnung nicht neu.

Die Bedienung ist experimentell. Bei laufendem Verdichter bleiben die
P2-Bedienelemente gesperrt. Nutze bei Bedarf das BDE. Sichere vor dem
Update die Aufnahmen und Home Assistant einschließlich Verlauf.
Starte Home Assistant nach der Installation neu.

## 0.19.2 – Intensivlüftung bei lokaler Bedienung verfolgen

Diese **Vorabversion** zeigt auf der P2 mit BDE Comfort die Rückmeldung
der Lüftung auch dann, wenn der HA-Schalter gesperrt ist.

- Öffne **Intensivlüftung aktiv → Attribute**. Dort siehst du die
  angeforderte Stufe und die Reglerstufe, sobald beide frisch vorliegen.
  Der Schalter zeigt ebenfalls, wenn der Regler noch nachläuft.
- Die Anzeige unterscheidet die zuletzt gelesene Vorwahl, die Dauer beim
  bestätigten HA-Start und die geschätzte Restzeit. Die optionalen
  Zeitsensoren können deaktiviert bleiben. Ein Start am BDE übernimmt
  keine Schätzung eines früheren HA-Laufs.
- Nach einem unterbrochenen Auftrag kann HA die Intensivlüftung auch
  nach dem Wechsel am BDE zu Eco Winter als ausgeschaltet erkennen.
  Dazu müssen drei vollständige Umläufe Aus und übereinstimmend Stufe
  2 oder 3 melden. Im **BDE-Auftragsstatus** bleiben das ursprüngliche
  Ziel und der Zustand beim Abgleich getrennt sichtbar. HA wiederholt
  den Auftrag nicht.

Die Bedienung bleibt experimentell. Der Schaltweg über HA am Gerät steht
noch aus. 21 °C Soll und ein stehender Verdichter gehören zum bisherigen
Versuchsaufbau. Bei laufendem Verdichter bleibt das Schalten über HA
gesperrt. Beende die Intensivlüftung bei Bedarf am BDE.

Die bisherigen Kennungen, Freigaben und Auftragsdaten bleiben erhalten.
Sichere vor dem Update die Aufnahmen und Home Assistant einschließlich
Verlauf. Starte Home Assistant nach der Installation neu.

## 0.19.1 – Empfang der P2 prüfen und Bedienkonflikte erkennen

Diese **Vorabversion** richtet sich an die P2 mit BDE Comfort und die
T300 mit Software 0038. Die Bedienung über Home Assistant bleibt
experimentell. Die Prüfung der Intensivlüftung am Referenzgerät über HA
steht aus. Betriebsartwechsel über HA bleiben gesperrt.

### Was sich seit 0.19.0 ändert

- Die Details des Schalters **BDE-Intensivlüftung** zeigen jetzt die
  zurückgelesene Vorwahl, die Dauer beim Start und die geschätzte
  Restzeit, soweit bekannt. Die optionalen Zeitsensoren können aus bleiben.

- Die Aktion `proxon_hesp.get_p2_receive_timing` kann 15 Sekunden lang
  lokale Verzögerungen oder 45 Sekunden lang die Zeitfenster der
  Intensivlüftung prüfen. Sie zeigt die längste Folge und getrennt davon
  den Stand am Messende. Beide Optionen nutzen den laufenden Empfang.
  Sie senden keine Anfrage und schalten die Lüftung nicht ein.
- Die P2-Diagnose trennt den Grund einer Ablehnung vom späteren Abgleich.
  Beim Vergleich von Ein und Aus erkennt sie auch Verdichterstarts und
  fehlende Messungen zwischen den Schaltvorgängen. Nach einer
  Empfangsunterbrechung wird keine frühere Startdauer übernommen.
- Die Offline-Prüfung der Intensivlüftung berücksichtigt den Nachlauf
  beider Lüfter und die genaue Empfangszeit der gespeicherten Meldungen.
  Dauerangaben zwischen direkter und zyklischer Meldung eines Wechsels
  bleiben vom alten und vom nächsten Lauf getrennt.
- P2 und T300 erkennen auch über mehrere Ablesungen, wenn die Geräteuhr
  zu schnell oder zu langsam vorläuft. Die P2 lässt in diesem Fall eine
  automatische Korrektur aus. Die T300 meldet den Befund zur Prüfung.
- Nach einer unlesbaren oder veralteten Betriebsart wartet das Sollwertfeld
  auf eine neue Temperaturvorgabe für Komfort. Ein alter Sollwert kann
  damit keinen Auftrag mehr als bereits erfüllt bestätigen. Auch bei
  passendem Sollwert müssen Reglerstufe und beide Lüfteransteuerungen
  übereinstimmen, bevor HA einen Folgeschritt bestätigen kann.
- Bei widersprüchlichen Rückmeldungen bricht die P2 weitere Schritte ab.
  Bei der T300 kann auch eine zwischenzeitlich beobachtete und wieder
  zurückgenommene Bedienung einen wartenden Auftrag stoppen.
- Beide Gerätekarten verwerfen alte Werte, wenn eine Entitätskennung
  einem anderen Gerät zugeordnet wird oder die HA-Verbindung abreißt.
- Die P2-Diagnose zeigt bei übereinstimmenden Antworten auf `023F` und
  `028F` kurz die beobachtete Wärmeelementfreigabe in Komfort. HA
  sendet dafür keine Anfrage. Die Freigabe bleibt über HA gesperrt.
- Für den Nachweis der Intensivlüftung prüft die Auswertung die
  Stufenfolge 3 → 4 → 3 und verworfene Lüfterwerte. Ältere Exporte ohne
  die dafür nötigen Angaben bleiben als unvollständig erkennbar.
  Der erste Diagnoseexport lässt sich mit `--baseline` schon vor dem
  Versuch prüfen. Ein kurzer Stufenwechsel vor dem Einschalten oder nach
  der Rückkehr zu Stufe 3 bleibt im Vergleich erkennbar.
- Der Luftstufenvergleich in Eco Winter zeigt, ob die Anforderung und
  die Reglerstufe zur bestätigten Auswahl passen.
- Beim erneuten Freigeben der P2-Uhr verlieren alte Aufrufe ihre Wirkung.
  Die T300-Uhrdiagnose unterscheidet einen fehlgeschlagenen Versuch
  vom letzten gültigen Vergleich. Die Warmwasserprognose berücksichtigt
  auch Messungen kurz vor dem Ende eines Heizabschnitts.
- Die Prüfung gesicherter Aufnahmen erkennt widersprüchliche Zeitfolgen
  und Änderungen während eines Vergleichs. Widersprüchliche Abschlüsse
  im T300-Auftragsjournal stoppen den Referenzleser vor der Verbindung.

### Update und Rückweg

Laufende Aufnahmen abschließen, P2-Mitschnitte exportieren und die
aktuellen Auftragsjournale, Einstellungen und den Verlauf sichern.
Bestehende Einträge behalten. Geöffnete Dashboards nach dem Wechsel
vollständig neu laden.

Beim Rückweg auf 0.19.0 in gespeicherten Aufrufen von
`get_p2_receive_timing` die Felder `observe_readiness` und
`observe_boost_sequence` auch bei `false` entfernen. Auswertungen von
`readiness` deaktivieren. Vor einem Rückweg auf 0.18.1 zusätzlich
die früheren Bedienrechte und offenen Aufträge prüfen.

[Anleitung zur Datensicherung und zum Rückweg](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.19.1/docs/CONTROL_UPGRADE.md)

## 0.19.0 – P2-Aufträge und Rückmeldungen nach einem Neustart

Diese **Vorabversion** richtet sich an Nutzer der P2 mit BDE Comfort und
der T300 mit Software 0038. Die Bedienung über Home Assistant ist weiterhin
experimentell. Die Prüfung am Referenzgerät über HA steht aus.

### Vor dem Update von 0.18.1

- Laufende Aufnahmen abschließen und separat sichern. Vor einem Neustart
  die P2-Diagnosen exportieren. Konfiguration, Auftragsprotokolle und
  Recorder-Verlauf sichern. Unklare Aufträge zuerst am Gerät prüfen.
- **Betriebsart am BDE wechseln.** HA blockiert einen Wechsel auch aus
  Automationen, bis geklärt ist, ob Heiz- und Kühlfreigaben erhalten bleiben.
  Entität und bisherige Berechtigung bleiben erhalten.
- **T300-Automationen prüfen.** Die frühere Aktion zum Verstellen der
  Uhrminute entfällt. Die sieben bestehenden Einstellrechte bleiben
  erhalten. Ein Rückwechsel auf 0.18.1 kann frühere Bedienrechte wieder
  wirksam machen. Offene Aufträge vor dem Rückwechsel klären.

### P2 mit Bedienteil

- Die Integration prüft Gerätezuordnung, Berechtigungen, aktuelle Meldungen
  und Zeitfenster. Je Anlage kann nur ein Auftrag laufen. Eine abweichende
  Bedienung am BDE beendet die ausstehenden Schritte.
- Das Auftragsprotokoll hält fest, ob ein Stellversuch erfolgt sein kann.
  Nach einem Neustart wird kein Befehl wiederholt. Eindeutige neue Meldungen
  derselben P2 können eine Sperre lösen. Das ursprüngliche Ergebnis bleibt
  erhalten. Bei der T300 bleibt der ausdrückliche Abgleich erforderlich.
- Die erlaubten Änderungen erfordern einen stehenden Verdichter. In Komfort
  sind 20,5 oder 21,0 °C und die Intensivlüftung mit 30 Minuten Vorwahl
  vorgesehen, in Eco Winter die festen Stufen 2 und 3. Auch bei erteilter
  Berechtigung kann die Bedienung bei ungeeignetem Empfang gesperrt bleiben.
  Die Aktion `proxon_hesp.get_p2_receive_timing` prüft den passiven Empfang.
- Zusätzliche Diagnosen trennen die gespeicherte Eco-Auswahl von der
  angeforderten und gemeldeten Luftstufe. Die Restzeit der Intensivlüftung
  bleibt bei unbekanntem Start oder unklarer Dauer offen.

### T300, Heizräume und Karten

- Die T300-Einstellungen lassen sich einzeln freigeben. Zwei optionale
  Sensoren zeigen den letzten eindeutigen Uhrvergleich mit HA.
- Bei gleichzeitigen Änderungen schützt die Raumkonfiguration neuere
  Zuordnungen. Nach einem Verbindungs- oder Gerätewechsel warten beide
  Schaubilder auf frische Werte.

Mehr zum Update und zum Rückweg steht in der
[Anleitung zur Datensicherung](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.19.0/docs/CONTROL_UPGRADE.md).

## 0.18.1 – Obere grüne BDE-LED bei stehendem Verdichter

Diese **Vorabversion** ergänzt sieben belegte Aus-Zustände für die obere
grüne LED am P2-Bedienteil. Damit erkennt Home Assistant die ausgeschaltete
LED auch während der Intensivlüftung in Komfort und bei den beobachteten
Wechseln zwischen Komfort und Eco Winter.

- Bei kurzen Verzögerungen kann die Integration ein bestätigtes „Aus“
  für begrenzte Zeit fortführen. Das Attribut `state_basis` kennzeichnet
  diesen Zustand als `inferred_continuity`.
- Bei Verbindungsverlust bleibt die LED nicht verfügbar. Die Korrektur
  gilt für neue Daten. Bisherige Verlaufseinträge bleiben erhalten.
- Die experimentelle BDE-Bedienung aus 0.18.0 bleibt unverändert. Für die
  LED genügt die Option **BDE-Anzeige für P2-Referenzgerät**.

Bitte vor dem erforderlichen Neustart benötigte Mitschnitte herunterladen.
Aufnahmen im Arbeitsspeicher gehen beim Neustart verloren.

[Beobachtete LED-Zustände und Zeitgrenzen](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.18.1/docs/BDE_DISPLAY_EVIDENCE.md#additional-stopped-p2-references)

## 0.18.0 – Experimentelle Bedienung des P2-Bedienteils

Diese **Vorabversion** richtet sich an Nutzer des P2-Referenzgeräts mit
LT-ZIM V1.6 und BDE Comfort. Die vier neuen Bedienelemente sind nach dem
Update deaktiviert und lassen sich einzeln freigeben. Vor einem Neustart
benötigte Mitschnitte herunterladen. Aufnahmen im Arbeitsspeicher gehen
beim Neustart verloren.

- **Betriebsart** zwischen Komfort und Eco Winter bei Stufe 3 wechseln.
- **Eco Winter** auf die feste Luftstufe 2 oder 3 stellen.
- **Raumsolltemperatur** in Komfort zwischen 20,5 und 21,0 °C wechseln.
- **Intensivlüftung** in Komfort ein- und ausschalten, wenn am Bedienteil
  bereits 30 Minuten eingestellt sind.

Unter **Konfigurieren → BDE-Bedienung konfigurieren** die gewünschten
Funktionen freigeben. Die BDE-Anzeige für das P2-Referenzgerät muss aktiv
sein. Bei laufendem Verdichter bleiben die Funktionen gesperrt. Pro Bus
nur einen zusätzlichen steuernden Zugang verwenden.

Jede Bedienung prüft die Ausgangswerte und wartet auf ein geeignetes
Zeitfenster. Sie dauert höchstens 90 Sekunden. Die Integration sendet
höchstens einen Schaltbefehl und prüft anschließend die direkte Antwort
und die laufenden Reglerdaten. Bei fehlender Bestätigung kann die Änderung
bereits wirksam sein. **Vor einer weiteren Bedienung am BDE nachsehen.**
Es gibt keine automatische Wiederholung.

Die Zeitfenster wurden an vorhandenen Mitschnitten geprüft. Das Verhalten
des gesamten Bedienablaufs aus Home Assistant an der Anlage ist noch offen.

[Bedienelemente und Voraussetzungen](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.18.0/docs/BDE_CONTROLS_UI.md)

## 0.17.6 – Luftstufen und Intensivlüftung am P2-Bedienteil

Mit **BDE-Anzeige für P2-Referenzgerät** unterscheidet der Diagnoseexport
jetzt vier direkte Antworten des Bedienteils.

- **Reglerstufe** (0192) zeigt die zuletzt gemeldete Stufe der Steuerung.
- **Anforderung** (019D) enthält auch die vorübergehende Intensivlüftung.
- **Eco-Feststufe** (0196) zeigt die gespeicherte Auswahl für Eco Winter.
- **Intensivlüftung** (019A) gibt den Schaltzustand am Bedienteil wieder.

Die Integration wertet nur empfangene Antworten aus. Ohne frische Antwort
bleibt das jeweilige Feld leer. Jede Beobachtung verfällt nach 30 Sekunden.
Die bestehenden Entitäten und die reguläre Datenerfassung bleiben unverändert.

[Hinweise zum Diagnoseexport](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.6/docs/DIAGNOSTICS.md#luftstufen-am-bedienteil)

## 0.17.5 – Frischluftvergleich, T300-Diagnose und übersichtlichere Profile

- **Frischluftabweichung** vergleicht T3 bei laufendem Zuluftlüfter mit
  einem unabhängigen Außenfühler in Home Assistant. Wähle den Fühler unter
  **Konfigurieren → Externer Außenfühler für T3**. Nach mindestens 36
  geeigneten Stunden erkennt die Diagnose anhaltende Unterschiede und
  möglichen Sonneneinfluss. Der T3-Messwert bleibt unverändert.
- **Einstellungen nach Lesepause geändert** vergleicht sieben T300-Werte
  vor und nach einer längeren Unterbrechung. Die Details zeigen die
  betroffenen Einstellungen und die Messzeitpunkte. Eine Abweichung
  belegt keinen Stromausfall. Es erfolgt keine automatische Rückstellung.
- Bei der T300 findest du **Nur lesen · Basis**, **Nur lesen · Erweitert**
  und **Lesen und bedienen · 7 Einstellungen** direkt im ersten Dialog.
  Einzelne Funktionen liegen unter **Einzelfreigaben**. Die bisherige
  Auswahl und bestehende Freigaben bleiben beim Update erhalten.

Beide Diagnosen sind standardmäßig deaktiviert. Aktiviere sie am jeweiligen
Gerät in Home Assistant. Für die T300 genügt das erweiterte Leseprofil.
Die Diagnosen nutzen vorhandene Messwerte und lösen keine zusätzlichen
Geräteabfragen aus.

[Diagnosen einrichten](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.5/docs/GETTING_STARTED.md#optionale-diagnosen-für-frischluft-und-warmwasser) · [T300-Profile](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.5/docs/T300.md#t300-bedienen-oder-prüfen)

## 0.17.4 – T300 nach einem Neustart von Home Assistant

Wenn Home Assistant beim Herunterfahren eine laufende T300-Blockabfrage
abbrach, konnte der Speicher nach dem Neustart dauerhaft als nicht verfügbar
erscheinen. Die Integration schließt die Verbindung jetzt in diesem Fall
ohne neue Fehlersperre, sofern der Abbruch sauber verläuft. Beim nächsten
Start kann sie mit dem bisherigen Profil wieder lesen.

Unvollständige Messungen werden verworfen. Bereits aufgezeichnete Blöcke
bleiben erhalten. Die Schutzmechanismen bei fehlerhaften Antworten und
Verbindungsproblemen bleiben aktiv.

**Falls bereits eine Fehlersperre gespeichert ist**, hebt das Update sie
nicht automatisch auf. Prüfe zuerst die Ursache und folge den
[Hinweisen zur Wiederinbetriebnahme](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.4/docs/T300.md#verhalten-bei-verbindungsfehlern).

## 0.17.3 – Luftstufe 2 in Eco Winter und Kartenbilder im Marketplace

Mit aktivierter Option **BDE-Anzeige für P2-Referenzgerät** erkennt der
Sensor **Luftstufe laut Steuerung** die **Luftstufe 2** jetzt auch in
einer weiteren Betriebssituation in **Eco Winter** bei laufendem
Verdichter. Dafür müssen alle vier benötigten Messwerte aktuell sein
und zum belegten Muster passen.

Die Erkennung betrifft nur die Anzeige. Deine Einstellungen und
Entitäts-IDs bleiben erhalten. Bei ausgeschalteter Option ändert sich
das Verhalten nicht.

Die deutsche und englische Beschreibung verwenden für die Luftstromkarte
und die T300-Karte jetzt einheitliche Bildpfade und jeweils eine Vorschau
mit heller und dunkler Variante für den Marketplace.

## 0.17.2 – T300 bedienen und das Heizende auf der Speicherkarte sehen

Das **Gemeinsame Bedienprofil** für die PROXON T300 mit Software **0038**
ist jetzt stabil. Wähle es in den Optionen des T300-Eintrags unter
**Lese- und Bedienprofil**. Beim Update bleibt dein bisheriges Profil
erhalten. Für die Anzeige genügt weiterhin der reine Lesezugriff.

### Sieben Einstellungen in Home Assistant

- Vier Schalter bedienen Betriebsfreigabe, BOOST, Legionellenfunktion und
  PV-Vorrang. Sie zeigen die gespeicherte Auswahl. Ob ein Heizzyklus
  tatsächlich läuft, erkennst du an den gemeldeten Betriebszuständen.
- Drei Zahlenfelder steuern die Warmwasser-Solltemperatur (Menü B), die
  Heizstab-Solltemperatur (D01) und den Display-Standby in Minuten (D03).
  Beide Temperaturen lassen sich getrennt in Schritten von 0,1 °C ändern.
  Die Eingabegrenzen von D01 und D03 bleiben vorläufig.
- Nach Verbindungsfehlern wiederholt HA die Leseversuche mit Abständen
  von bis zu fünf Minuten. Schreibbefehle werden nie wiederholt.
  [Unbestätigte Änderungen abgleichen](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/docs/T300.md#offene-aufträge-im-leseprofil-klären)

An einer T300 mit Software 0038 wurden alle sieben Einstellungen über HA
geändert und wiederhergestellt. Beim Test von D01 bestätigten Rücklesung
und Display auch 43,0 → 43,1 → 43,0 °C. Menü B blieb bei 50,0 °C.
Das gemeinsame Profil stellt weder Datum noch Uhrzeit.

### Zwei eigenständige Dashboard-Karten

Unter **Karte hinzufügen → PROXON T300** findest du die Speicherkarte.
Wenn du den standardmäßig deaktivierten Sensor **Heizende Warmwasser
(Schätzung)** einschaltest, zeigt die Karte bei geeignetem Heizverlauf die
voraussichtliche Abschaltzeit des Verdichters. Die Schätzung nutzt vorhandene
Messwerte bei 48 bis 50 °C Solltemperatur. Eine Wasserentnahme kann die
Uhrzeit deutlich verschieben. [Verfahren und Grenzen](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/docs/T300_FORECAST.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/DNier/proxon-hesp-homeassistant/v0.17.2/docs/images/proxon-t300-card.png">
  <img src="https://raw.githubusercontent.com/DNier/proxon-hesp-homeassistant/v0.17.2/docs/images/proxon-t300-card-light.png" width="592" alt="T300 mit geschätztem Heizende um 18:25 Uhr, zwei Speichertemperaturen, Sollwerten und Schaltzuständen">
</picture>

*Beispiel mit simulierten Werten. „Sollwert“ im Speicher gehört zu Menü B,
„Soll D01“ links unten zum Heizstab.*

Die [P2-Luftstromkarte](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/README.md#luftstromkarte-fürs-dashboard)
zeigt auf dem Handy größere Luftwege. BDE-LED, Verdichter und Ventile
lassen sich unter der Grafik einblenden. Die Auswertung von BDE-LED,
Ventilzuständen und Luftstufe wurde erweitert. Im [Dashboard-Beispiel](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/docs/T300.md#dashboard)
stehen beide Karten am Desktop nebeneinander und am Handy untereinander.

### Installation und Versionswechsel

Home Assistant ab **2026.12.0**. Vor dem Update laufende Aufnahmen abschließen
und Daten sichern. Nach dem Marketplace-Update Home Assistant neu starten
und das Dashboard neu laden. Vor dem Einrichten der T300 die
[Hinweise zum zeitweisen Bedienausfall](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/docs/T300.md#zeitweiser-bedienausfall) lesen.

Bewahre das Schreibjournal auf. Sobald es für D01 einen Ausgangs- oder
Zielwert mit Nachkommastelle wie 43,1 °C enthält, benötigt es mindestens
0.17.2rc1. Auch eine Rückstellung auf ganze Grad macht es für b16 nicht
wieder lesbar.

[Gesamte Dokumentation](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/README.md#dokumentation) ·
[Installation und Updates](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/docs/GETTING_STARTED.md) ·
[T300-Anleitung](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/docs/T300.md) ·
[22 Register](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2/docs/T300_REGISTER_MATRIX.md)

## 0.17.2rc2 – Warmwasserprognose für die T300

Die T300-Karte kann jetzt anzeigen, wann der Verdichter voraussichtlich
abschaltet. Aktiviere dazu am T300-Gerät **Heizende Warmwasser (Schätzung)**.
Die Karte zeigt dann während einer geeigneten Heizphase zum Beispiel
„Heizende ca. 18:25“. Ein Tipp auf die Uhrzeit öffnet den Sensor.

### Wann die Uhrzeit erscheint

Die Prognose nutzt die bereits gemeldeten Temperaturen unten und in der
Mitte, den Sollwert aus Menü B und den Verlauf bisheriger Heizphasen.
Sie gilt zunächst für Software 0038 und Sollwerte von 48 bis 50 °C.
Bei BOOST, Heizstabbetrieb, Abtauung oder fehlenden Daten bleibt sie
ausgeblendet. Die Berechnung erfordert keine zusätzlichen Registerabfragen.

Eine Wasserentnahme kann das Ende deutlich verschieben. Die Schätzung
beschreibt das Abschalten des Verdichters. Die verfügbare Warmwassermenge
lässt sich daraus nicht bestimmen.
[Verfahren und Genauigkeit](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc2/docs/T300_FORECAST.md)

### Installation und Versionswechsel

Home Assistant ab **2026.12.0** wird vorausgesetzt. Vor dem Update laufende
Aufnahmen abschließen und Daten sichern. Nach dem Marketplace-Update Home
Assistant neu starten und das Dashboard neu laden. Vorhandene Entitäten,
Einstellungen und Leseprofile bleiben erhalten. Der neue Sensor ist zunächst
deaktiviert. Bei der Aktivierung kann Home Assistant den T300-Eintrag
neu laden und die regulären Startabfragen ausführen.

Ein T300-Schreibjournal mit Zehntelwerten für D01 benötigt mindestens
0.17.2rc1. Bewahre das Journal auch bei einem Versionswechsel auf.

[T300-Anleitung](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc2/docs/T300.md) ·
[Installation und Updates](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc2/docs/GETTING_STARTED.md)

## 0.17.2rc1 – T300-Karte und sieben Bedienelemente mit Zehntelgrad für D01

**Neu gegenüber b16** ist die Schrittweite von 0,1 °C für den Heizstab-Sollwert
**D Einstellungen → Temp. E-Heiz (D01)**. Menü B behält seinen eigenen
Warmwasser-Sollwert. Das Update erhält die bisherigen Entitäten und das
gewählte Profil.

### Von 0.17.1 auf den Release-Kandidaten

Über **Karte hinzufügen → PROXON T300** kannst du den Warmwasserspeicher
als eigene Karte anzeigen. Die [Luftstromkarte der P2](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/README.md#luftstromkarte-fürs-dashboard)
und die T300 lassen sich getrennt bearbeiten. Im [Dashboard-Beispiel](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/T300.md#dashboard)
stehen beide auf dem Desktop nebeneinander und auf dem Handy untereinander.
Beide Karten verwenden die vorhandenen HA-Entitäten.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/DNier/proxon-hesp-homeassistant/v0.17.2rc1/docs/images/proxon-t300-card.png">
  <img src="https://raw.githubusercontent.com/DNier/proxon-hesp-homeassistant/v0.17.2rc1/docs/images/proxon-t300-card-light.png" width="592" alt="T300 mit Warmwasser-Sollwert, Temperaturen in der Mitte und unten, Heizstab-Sollwert D01 und den Einstellungen für Legionellenschutz und Boost">
</picture>

*T300 mit simulierten Werten. „Sollwert“ im Speicher gehört zu Menü B,
„Soll D01“ links unten zum Heizstab.*

- **T300 bedienen** · In den Optionen des T300-Eintrags unter **Lese- und
  Bedienprofil** das [Gemeinsame Bedienprofil (Beta)](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/T300.md#gemeinsames-bedienprofil)
  auswählen. Es enthält Betriebsfreigabe, BOOST, Legionellenfunktion,
  PV-Vorrang, beide Solltemperaturen und Display-Standby. Zur reinen Anzeige
  genügt das Leseprofil.
- **Nach Verbindungsfehlern** · Im gemeinsamen Profil setzt HA die
  Leseversuche mit Abständen bis zu fünf Minuten fort. Ein unbestätigter
  Schreibauftrag bleibt bis zum [Leseabgleich](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/T300.md#offene-aufträge-im-leseprofil-klären)
  offen. HA wiederholt ihn nicht.
- **P2** · Die mobile Luftstromansicht zeigt die Luftwege größer. Optional
  erscheinen BDE-LED, Verdichter und Ventile unter der Grafik. Die Auswertung
  von Ventilzuständen, BDE-LED und Luftstufe wurde erweitert.

### Stand am Referenzgerät

Am Bedienteil mit Software 0038 ist die Schrittweite bestätigt. Mit b16
wurden alle sieben Einstellungen über HA geändert und wiederhergestellt,
D01 dabei in ganzen Grad. Der erste Abgleich eines D01-Zehntelwerts über HA
am Gerät steht noch aus. Die Eingabegrenzen für D01 und D03 sind vorläufig.

### Installation und Versionswechsel

Voraussetzung ist Home Assistant ab **2026.12.0**. Vor dem Update laufende
Aufnahmen abschließen und Daten sichern. Nach dem Marketplace-Update Home
Assistant neu starten und das Dashboard neu laden. Vor dem Einrichten der
T300 die [Hinweise zum zeitweisen Bedienausfall](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/T300.md#zeitweiser-bedienausfall)
lesen.

rc1 übernimmt das bisherige Schreibjournal. Sobald darin ein D01-Auftrag
mit einem Ausgangs- oder Zielwert wie 43,1 °C steht, kann b16 den T300-Eintrag
auch nach Rückstellung auf ganze Grad nicht mehr laden. Bewahre das Journal
auf und nutze dafür eine Version mit Zehntelgrad-Unterstützung.

[Gesamte Dokumentation](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/README.md#dokumentation) ·
[Installation und Updates](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/GETTING_STARTED.md) ·
[T300-Anleitung](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/T300.md) ·
[22 Register](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/T300_REGISTER_MATRIX.md) ·
[Wiederverbindung](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2rc1/docs/T300.md#längere-ausfälle)

## 0.17.2b16 – Sieben T300-Funktionen in einem Bedienprofil

Unter **Einstellungen → Geräte & Dienste → PROXON HESP** kannst du beim
T300-Eintrag das **Gemeinsame Bedienprofil (Beta)** auswählen. Beim Update
bleibt dein bisheriges Profil erhalten. Die Auswahl sendet keinen Schreibbefehl.

- Vier Schalter bedienen die Betriebsfreigabe, BOOST, den PV-Vorrang (D05)
  und die Legionellenfunktion (D04).
- Drei Zahlenfelder stellen den Warmwasser-Sollwert (Menü B), den
  Heizstab-Sollwert (D01) und den Display-Standby in Minuten (D03) ein.
  Die Eingabegrenzen für D01 und D03 sind vorläufig.
- Nach einer Zeitüberschreitung oder einem Verbindungsfehler versucht HA im
  gemeinsamen Profil automatisch wieder zu lesen. Der Abstand steigt von
  30 Sekunden bis auf fünf Minuten. Bei fehlender Bestätigung bleibt die
  Änderung bis zum ausdrücklichen Leseabgleich offen. HA sendet sie nie erneut.
- Alle sieben Funktionen teilen sich die bisherige Verbindung. Der reguläre
  Abfrageplan bleibt gleich. Das Profil kann die Geräteuhr nicht verstellen.

Die Bedienung ist experimentell. Prüfe jede erste Änderung am Bedienteil.
Nach dem Update über Marketplace Home Assistant neu starten.

## 0.17.2b15 – Offene T300-Änderungen mit dem Display abgleichen

- Für den Leseabgleich eines offenen Auftrags kannst du die D04-Einstellung
  direkt als Ein oder Aus auswählen oder den Sollwert aus Menü B in °C
  eingeben. Bestehende Automationen können weiterhin Rohwerte verwenden.
- Die Antwort zeigt den früheren, angeforderten und aktuell beobachteten
  Wert getrennt. Auch ein unveränderter Wert lässt sich so festhalten.
  Ein fehlendes Echo bleibt unbestätigt.
- HA weist unpassende Eingaben bereits vor der Geräteabfrage ab.
  Im reinen Referenzprofil genügt weiterhin der nächste reguläre Lesezyklus.
  Der Abgleich sendet keinen Schreibbefehl.
- Ein offener Menü-B-Auftrag lässt sich auch nach einem Wechsel ins
  D04- oder D06-Bedienprofil mit dem dort erlaubten Leseblock abgleichen.

Die Leseintervalle, die automatische Wiederverbindung und die
Schreibfreigaben bleiben unverändert. Nach dem Update über Marketplace
Home Assistant neu starten.

## 0.17.2b14 – T300-Displayzeit und Relaisdiagnose

- Für den begrenzten Minutenversuch und den Leseabgleich eines offenen
  Auftrags kannst du Datum und Uhrzeit aus D06 direkt angeben. Die Eingabe
  der sieben Rohwerte bleibt möglich. Die Antwort stellt den erwarteten
  Ausgangswert dem abgelesenen Stand gegenüber. Eine freie Änderung von
  Datum und Uhrzeit ist weiterhin offen.
- Bei einer D06-Prüfung zeigt die Diagnose, welche Kalenderfelder vom
  erwarteten Wert abweichen und ob beide Antworten übereinstimmen.
  Bei ungültigen oder mehrdeutigen Ortszeiten nennt HA die betroffene
  Zeitzone.
- Die Diagnose der Referenzprofile merkt sich, welche I23-Werte zusammen
  mit den fünf Relais gemeldet wurden. Auch kurz beobachtete Kombinationen
  bleiben bis zum Neuladen des Eintrags sichtbar. Die Bedeutung von I23
  ist noch ungeklärt.
- Nach einem manuellen Abruf von I47 bis I56 enthält die Diagnose die
  letzte erfolgreiche Antwort samt Zeitpunkt. Prüfe bei einem späteren
  Lesefehler das Datum dieser Antwort.
- Bleibt eine Änderung von D04 oder des Warmwasser-Sollwerts unbestätigt,
  zeigen Sensor und Karte den alten Wert bis zur nächsten vollständigen
  Lesung oder zum erfolgreichen Abgleich nicht mehr an. Ein regulärer
  Lesezyklus lässt den offenen Auftrag bestehen.

Die sieben Lesegruppen, die automatische Wiederverbindung und die
Schreibfreigaben bleiben unverändert. Nach dem Update über Marketplace
Home Assistant neu starten.

## 0.17.2b13 – T300-Diagnose nach einer Leselücke

- Die Diagnose der Referenzprofile hält den ersten Lesefehler und die
  Zählerstände I59/I60 vor und nach einer Leselücke fest. Auch nach
  längeren Ausfällen lässt sich damit der Verlauf im selben geladenen
  Eintrag vergleichen. Die Ursache des zeitweisen Bedienausfalls der
  T300 bleibt offen.
- Bricht der alte Eintrag beim Neuladen eine Abfrage lokal ab, meldet
  Home Assistant dafür keinen Gerätefehler mehr. Zeitüberschreitungen
  und Verbindungsfehler bleiben sichtbar.
- Beim manuellen Uhrvergleich bleiben die sieben Rohwörter der letzten
  vollständigen Antwort auch bei widersprüchlichen Kalenderangaben in der
  Diagnose erhalten. Beim Neuladen des Eintrags gehen diese Diagnosedaten
  verloren.
- In „T300 · Datum und Uhrzeit ablesen“ kannst du jetzt ein Datum und eine
  Uhrzeit für die Vorschau wählen. HA vergleicht beides und den Wochentag
  mit derselben Ablesung. Die Geräteuhr bleibt unverändert.
- Bei offenen Änderungen nennt HA die passende Aktion zum Leseabgleich.
  Im optionalen D06-Bedienprofil gilt die Frist von zwei Sekunden jetzt für
  die gesamte Vorprüfung einschließlich der Schreibfreigabe F17.

Der reguläre Abfrageplan, die Wiederverbindung und die Schreibfreigaben
bleiben unverändert. Nach dem Update über Marketplace Home Assistant neu
starten.

## 0.17.2b12 – T300-Wiederanlauf, Statuszeile und Uhrvergleich

**Der zeitweise Bedienausfall der T300 bleibt offen.** Auch im reinen
Referenzprofil wurde ein nicht reagierendes Display beobachtet. Bei
fehlender Reaktion auf ESC den T300-Eintrag deaktivieren und die
[Hinweise zum Bedienausfall](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2b12/docs/T300.md#zeitweiser-bedienausfall) beachten.

- Im reinen ESPHome-Leseprofil lässt sich **Nach Ausfall automatisch wieder
  lesen** aktivieren. Nach Zeitüberschreitungen oder Verbindungsfehlern
  steigt die Wartezeit von 30 Sekunden auf höchstens fünf Minuten. Bei der
  Einrichtung gilt der Zeitplan von HA. Nach einem vollständigen Lesezyklus
  erscheinen die Messwerte wieder. Die Option ist standardmäßig aus.
- Die Speicherkarte zeigt unter der Grafik die gespeicherten Einstellungen
  für Legionellenschutz und Boost an, sofern die zugehörigen Binärsensoren
  vorhanden sind. Ein Tipp öffnet die Sensordetails.
- Pfeile zeigen die Richtung von Kaltwasserzulauf und Warmwasserauslauf.
  Sie geben keine aktuelle Wasserentnahme an. Die oberen Luftanschlüsse
  und die Standfüße entfallen in der Grafik.
- Beim manuellen Uhrvergleich unterscheidet Home Assistant ungültige
  Kalenderdaten, einen unpassenden Wochentag, Formatprobleme und mehrdeutige
  oder fehlende Ortszeiten. Die Geräteuhr bleibt unverändert.

Die Registerblöcke, die Schreibfreigaben und ein gespeicherter Lesestopp
bleiben erhalten. Nach dem Update über Marketplace Home Assistant neu
starten und die Dashboardseite neu laden.

## 0.17.2b11 – T300-Uhrvergleich und optionale Bedienung

**Die bestehende Lesestrategie bleibt erhalten.** Die Referenzprofile lesen
im normalen Betrieb weiterhin sieben Blöcke mit insgesamt 22 Registerwerten.
Das Update aktiviert keine Bedienfunktion und ändert keine Geräteeinstellung.
Nach der Installation über Marketplace Home Assistant neu starten.

- **Mobile Karten** aktualisieren nur geänderte Anzeigen. Das reduziert
  Scrollsprünge beim Lesen der P2- und T300-Werte. Die Empfangsprüfung der P2
  bleibt auch bei gleichbleibenden Messwerten aktiv.
- **Uhrvergleich** zeigt auf Anforderung Datum, Uhrzeit und Wochentag der
  T300 sowie Abweichungen zur Ortszeit von Home Assistant. Die Aktion
  `proxon_hesp.read_t300_clock` liest D06 einmal über die bestehende Verbindung.
- **Menü B** bietet als eigene Lesestrategie ein Zahlenfeld für den
  Warmwasser-Sollwert von 20,0 bis 55,0 °C in Schritten von 0,1 °C.
  Der bisherige Sollwertsensor und die Heizstab-Einstellung D01 bleiben erhalten.
- **D04** kann über einen eigenen Modus mit dem bestehenden Schalter und
  den sieben Leseblöcken bedient werden. Die D04-Option ist zusätzlich
  erforderlich. Einschalten kann die Hochtemperaturfunktion aktivieren.
- **D06-Minutenprüfung** erlaubt mit eigener Freigabe einen ausdrücklichen
  Versuch, die Minute um zwei vorzustellen. Datum und Sommerzeit lassen
  sich damit nicht ändern. Die Uhr wird nie automatisch gestellt.
- **Systeminfo** lässt sich im reinen Leseprofil mit der manuellen Aktion
  `proxon_hesp.read_t300_counter_words` untersuchen. Sie liefert Rohwerte
  ohne Zuordnung zu Stunden oder Energie.
- Ein offener Schalt- oder Sollwertauftrag kann nach dem Displayabgleich
  im reinen Leseprofil anhand des nächsten vollständigen Zyklus geklärt werden.
  Es gibt keine automatische Wiederholung oder Rückstellung.

Die Bedienvarianten und neuen Blockabrufe sind experimentell. Die erste
Nutzung am Display begleiten. Bei früheren Verbindungsproblemen reagierte
eine T300 mit Software `0038` zeitweise nicht auf ESC. Die Ursache bleibt
offen. Bei ausbleibender Reaktion den T300-Eintrag deaktivieren und die
Uhrzeit festhalten. [Einrichtung und Grenzen](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.17.2b11/docs/T300.md)

## 0.17.2b10 – T300-Speicherkarte und Wiederverbindung beim HA-Start

Die neue Karte **PROXON T300** zeigt die Temperaturen in Mitte und Boden
des Speichers, den Warmwasser-Sollwert und den Zustand der Wärmepumpe.
Nach dem Update das Dashboard neu laden und die Karte hinzufügen.
Sie nutzt die vorhandenen HA-Entitäten und benötigt keine neuen Abfragen.
Die Karten für P2 und T300 lassen sich einzeln bearbeiten und verschieben.
Im Dashboard können sie nebeneinander stehen. Die mobile P2-Ansicht zeigt
die Luftwege größer und fasst weitere Messwerte in einem aufklappbaren
Bereich zusammen.

Mit **Schaltzustände anzeigen** lassen sich BDE-LED, Verdichter, Abtauventil
und Umschaltventil direkt unter der P2-Grafik einblenden. Ein Tipp auf den
jeweiligen Zustand öffnet die Entitätsdetails. Bestehende Karten behalten
ihre bisherige Ansicht, bis die Option aktiviert wird.

Ist das Gateway beim Start von Home Assistant noch nicht erreichbar, versucht
Home Assistant die Einrichtung des T300-Referenzprofils automatisch erneut.
Das gilt bei einer Zeitüberschreitung oder einem Verbindungsfehler vor der
ersten Registerabfrage, sofern die alte Verbindung sauber beendet ist.
Sobald das Gateway antwortet, startet der gewohnte Lesebetrieb.

- Die Prüfung der verwendeten Modbus-Bibliotheken läuft vor dem Öffnen der
  Verbindung im Hintergrund. Sie blockiert den Hauptthread von HA nicht mehr.
- Die Diagnose des Referenzprofils zeigt für die letzten acht gezählten
  Fehlzyklen, ob die Verbindung oder das Lesen eines Registerblocks scheiterte.
  Nach erfolgreicher Wiederaufnahme erfasst das HA-Protokoll auch den ersten
  Lesefehler eines erneuten Ausfalls.
- Ein bereits gespeicherter Lesestopp bleibt erhalten. Das Update aktiviert
  keine deaktivierten Einträge. Die sieben Leseblöcke, die Behandlung von
  Lesefehlern im Betrieb, Schreibrechte und Entitätskennungen bleiben gleich.
- An einer T300 mit Software `0038` reagierte das Display während früherer
  Modbus-Abfragen zeitweise nicht auf ESC. Die Ursache ist weiterhin offen.
  Bleibt ein kurzer Druck auf ESC ohne Wirkung, den T300-Eintrag in HA
  deaktivieren und den Zeitpunkt festhalten.

## 0.17.2b9 – Vier weitere Einstellungen im T300-Referenzprofil

**Wichtiger Hinweis zur T300:** An einer Referenzanlage mit Software `0038`
reagierte das Bedienteil während der Modbus-Abfragen mit `0.17.2b4` zweimal
vorübergehend nicht mehr. Die Ursache ist offen. Bleibt auch ein kurzer Druck
auf ESC ohne Wirkung, den T300-Eintrag in Home Assistant deaktivieren und die
Beobachtung festhalten. Die neue Version ändert den Abfrageplan nicht.

- Das rein lesende Referenzprofil zeigt vier zusätzliche, standardmäßig
  aktivierte Entitäten auf dem vorhandenen Gerät. **D01** ist der Sollwert
  des Heizstabs. Der Warmwassersollwert bleibt separat sichtbar.
- **D03** zeigt die Zeit bis zum Display-Standby in Minuten.
- **D04** zeigt die gespeicherte Auswahl der Legionellenfunktion. Ein »Ein«
  gibt keine Auskunft darüber, ob ein Heizzyklus läuft oder abgeschlossen ist.
- **D05** zeigt die Einstellung für PV-Vorrang. Eine aktive PV-Anforderung
  lässt sich daraus nicht ablesen.
- Die Referenzdiagnose berechnet aus I59 und I60 einen Zählerstand in
  Sekunden. Sein Bezug zu einem bestimmten Vorgang ist offen. Bei fehlenden
  oder ungültigen aktuellen Daten bleibt das Diagnosefeld leer.
- Alle vier Anzeigen verwenden bereits empfangene Wörter aus den sieben Blöcken.
  Es gibt keine zusätzlichen Anfragen oder neuen Schreibrechte. Das
  Standardprofil und bestehende Entitätskennungen bleiben unverändert.

## 0.17.2b8 – T300-Lesen abseits der vollen Minute, robustere Stoppregel

- T300-Leseanfragen beginnen nicht mehr zwischen Sekunde 57 und Sekunde 3 einer
  Minute (UTC-Uhr des HA-Hosts). In zwei Lesejournalen einer Referenzinstallation
  häuften sich lange hostseitige API-Laufzeiten an der Minutengrenze. Ohne
  Zeitstempel auf der Leitung lässt sich die Verzögerung damit nicht dem
  HA-Host, Gateway oder T300-Regler zuordnen. Gilt für Standard- und Referenzprofil.
- Referenzprofil: SDK-Antworttimeout 2 s statt 250 ms. Erfolgreiche Leseaufrufe
  über 250 ms werden nur gezählt und in der Diagnose mit Adresse und Dauer
  festgehalten. Die gemessene API-Laufzeit umfasst mehr als die interne
  Antwortwartung des SDK und kann dessen Timeout überschreiten.
- Referenzprofil: Ein Zyklus ohne gültige Antwort endet sofort, ohne
  Wiederholung einer Anfrage, und seine Entitäten sind bis zum nächsten
  Erfolg nicht verfügbar. Eine vom Leser geschlossene Verbindung wird im
  nächsten Zyklus einmal neu geöffnet. Erst drei fehlgeschlagene Zyklen in
  Folge setzen die gespeicherte Fehlersperre. Ungültige Antwortinhalte, eine
  abweichende Softwarekennung, lokale Ablehnungen, Fehler beim Schließen oder
  bei Statusrückmeldungen der Verbindung und ein Fehler beim Einrichten stoppen
  weiterhin sofort. Der ursprüngliche Lesefehler bleibt in der Diagnose erhalten.
- Die Diagnose zeigt Fehlerserie, letzte gescheiterte Zyklen, Neuöffnungen,
  langsame Antworten und die Wartevorgänge an der Minutengrenze.
- Dokumentation: T300 als eigenes Profil in der Kompatibilitätsübersicht,
  D04-Feldprüfung an der Referenzanlage, bekanntes offenes Problem mit
  Ausfällen der T300-Steuerung während des Lesebetriebs.

Die neue Regel behandelt einzelne fehlgeschlagene Zyklen getrennt von einer
Serie solcher Fehler. Aus den bisherigen Einzelregister-Journalen lässt sich
keine mittlere Laufzeit des neuen Blockabfrageplans bis zum ersten Fehler
ableiten. Weder die Minutengrenzen-Pause noch die neue Stoppregel sind am
physischen T300-Regler abgenommen; der begleitete Gerätetest steht aus.

Home Assistant ab **2026.12.0**. Eine gespeicherte Fehlersperre aus 0.17.2b7
bleibt bestehen und wird wie bisher nur bei deaktiviertem Eintrag
ausdrücklich zurückgesetzt. Den T300-Eintrag erst für den vereinbarten Test
aktivieren. [T300-Referenzprofil](docs/T300.md#esphome-referenzprofil)

## 0.17.2b7 – Rein lesender T300-Referenzvergleich

- Optionale Lesestrategie im bestehenden T300-Eintrag: sieben fest erlaubte
  Blockabfragen für 22 Wörter nach der mit ESPHome 2026.5.0 geprüften
  Referenzkonfiguration. Einmalige Softwareprüfung beim Verbindungsstart.
- Der erste Fehler beendet den Referenzbetrieb ohne automatische Wiederverbindung
  oder weitere Registertests. Schreiboptionen bleiben gespeichert, während alle
  T300-Schreibaktionen und Abgleiche im Referenzprofil gesperrt sind.
- Eine gespeicherte Fehlersperre verhindert neue Abfragen auch nach einem
  HA-Neustart oder Strategiewechsel. Sie lässt sich nur ausdrücklich bei
  deaktiviertem T300-Eintrag zurücksetzen; das aktiviert den Eintrag nicht.
- Bestehende Geräte, Entitätskennungen und Guard-Historien bleiben erhalten.
  Die Auswahl aktiviert keinen deaktivierten Eintrag. Neue, unbestätigte
  Bedeutungen werden zunächst nur als Rohwörter dokumentiert.

Aufnahmen können die sieben Blockantworten vollständig mit Rohwörtern und
Zeitklammern sichern. Zusätzliche, noch nicht zugeordnete Referenzwörter werden
keinen neuen Stellgliedern oder ungeprüften Einheiten zugewiesen.

Home Assistant ab **2026.12.0**. Die neue Strategie bleibt eine ausdrückliche
Auswahl; bestehende Einträge wechseln nicht automatisch. Benötigte Aufnahmen
vor dem Update sichern und Home Assistant nach der Marketplace-Installation
neu starten. Offline-Gruppierung und simulierte Verbindungen belegen keine
Verträglichkeit der Blockabfragen im physischen Dauerbetrieb.
[T300-Referenzprofil](docs/T300.md#esphome-referenzprofil)

## 0.17.2b6 – BDE-LED und Luftstufe im Komfortbetrieb

- Für das ausgewählte P2-Referenzgerät überbrückt die LED-Anzeige kurze
  Empfangsschwankungen bei bekannten Rohwertpaaren und kurze, beobachtete
  Ventilwortfolgen. Die Überbrückung erscheint als abgeleiteter Zustand.
- Beim Ende der Abtauphase kann die zuletzt bestätigte Stufe 3 bis zu einer
  Sekunde weiter angezeigt werden. Sobald neue Stellwerte vorliegen,
  entscheidet ihr Abgleich mit den getrennten Lüfterkennlinien. Widersprüche
  beenden die Überbrückung. Für beobachtete Stillstandsübergänge kann Stufe 3
  aus den passenden Stellwerten abgeleitet werden.
- Während der Intensivlüftung zeigt die Regleranzeige für den belegten
  P2-Komfort-Kontext Stufe 4 als abgeleitet an, wenn das Intensivsignal aktiv
  ist und beide Lüfterstellwerte zu Stufe 4 passen.
- Verbindungsabbrüche beenden die Anzeigen sofort. Die Auswertung nutzt die
  vorhandenen Empfangsdaten. Entitätskennungen und Einstellungen bleiben
  erhalten.

Home Assistant ab **2026.12.0**. Benötigte Aufnahmen vor dem Update sichern
und Home Assistant nach der Marketplace-Installation neu starten.
[Grenzen der Luftstufen-Ableitung](docs/DATA_POINTS.md#p2-comfort-fan-stage-after-defrost)

## 0.17.2b5 – T300-Lesewiederverbindung und Fehlerdiagnose

- Nach einem Kommunikationsfehler kann der T300-Leser die Verbindung im normalen
  Abfragezyklus automatisch wiederherstellen. Der erste Versuch wartet mindestens
  30 Sekunden, weitere erfolglose Versuche 60, 120, 240 und höchstens 300 Sekunden.
  Erst ein vollständiger erfolgreicher Lesezyklus stellt die Verfügbarkeit wieder
  her. Es gibt keine unmittelbare Wiederholung einer fehlgeschlagenen Anfrage.
- Die Wiederverbindung nutzt den vorhandenen Verbindungsbesitzer und die bereits
  gewählten Einzelregister. Sie wiederholt keinen Schreibauftrag und löst keine
  unbestätigten Schreibvorgänge auf. Während der Wiederverbindung wartende
  Schreibaufträge werden verworfen. Ein späterer neuer Auftrag benötigt weiterhin
  die bisherigen Freigaben, frische Lesewerte und einen unverändert gültigen Guard.
- Deaktivierte, entladene oder ersetzte Einträge werden nicht automatisch
  aktiviert. Geänderte Verbindungseinstellungen, nicht bestätigtes Schließen einer
  alten Verbindung und fehlgeschlagene Sicherheitsprüfungen sperren die
  automatische Wiederverbindung. Eine abweichende Softwarekennung wird nicht
  durch erneutes Verbinden umgangen.
- Die Diagnose behält den ursprünglichen Lesefehler, Anfrageadresse und Funktion,
  Zeitklammern, den letzten vollständigen Lesezyklus sowie den
  Wiederverbindungsstatus. Lokale Ablehnungen eines bereits geschlossenen Ports
  überschreiben die ursprüngliche Ursache nicht. Der erste Lesefehler eines
  Ausfallfensters wird zusätzlich bereinigt im HA-Protokoll festgehalten.
  Ohne geladene Laufzeit liefert die Diagnose ausdrücklich unbekannte Werte
  statt eines Fehlers beim Diagnoseabruf.

Bestehende Entitätskennungen, Einstellungen und gespeicherte Schreibhistorien
bleiben erhalten. Das Update fügt keine Schreibfunktion hinzu und aktiviert
keinen deaktivierten T300-Eintrag. Die Änderung verbessert die Erholung von HA
nach Kommunikationsfehlern; sie belegt keine Behebung eines physischen
Display- oder Controllerfehlers.

Home Assistant ab **2026.12.0**. Benötigte Aufnahmen vor dem Update sichern und
Home Assistant nach der Marketplace-Installation neu starten.
[T300-Wiederverbindung und Grenzen](docs/T300.md#wiederverbindung-nach-lesefehlern)

## 0.17.2b4 – Begrenzte T300-Minutenqualifikation

**Testkandidat für ein separat abgestimmtes Gerätefenster.**

- Eine eigene, zunächst ausgeschaltete Option erlaubt ausschließlich die
  Qualifikationsaktion für das Minutenwort H201. D04-Freigabe allein erlaubt
  keine Minutenänderung. Die Aktion verlangt ein ausdrücklich gewähltes vollständiges
  Sieben-Wort-Vorbild und als Ziel genau Minute +2 bei Ausgangsminute 10–50.
  Format 1, gültiges Berliner Datum und ISO-Wochentag sind erforderlich;
  mehrdeutige oder nicht existierende lokale Zeiten werden abgewiesen.
- Frische doppelte Kalenderlesung, ein einziger FC06 auf H201 und vollständiges
  Rücklesen teilen denselben exklusiven Verbindungsbesitzer, dieselbe
  Operationssperre und denselben dauerhaften Guard wie D04. Andere Kalenderwörter
  müssen unverändert bleiben. Es gibt keine Schreibwiederholung, Rückstellung,
  FC16- oder H206-/DST-Schreibfunktion.
- Unklare Ausgänge sperren alle weiteren Schreibversuche. Eine eigene,
  ausdrücklich angeforderte Kalender-Reconciliation liest ausschließlich und
  funktioniert auch ohne Schreibadapter, F17-Freigabe oder aktivierte
  Schreiboptionen. Sie erfindet keine fehlende Quittung; Setup und Polling
  lösen keine Unklarheit automatisch auf.
- Bestehende D04-History der Version 1 bleibt unverändert erhalten. Neue
  Clock-Ereignisse der Version 2 sind für den b3-Decoder nicht lesbar; ein
  Rückweg mit aktivierter D04-Bedienung braucht einen kompatiblen Decoder.
  History niemals löschen oder zurücksetzen. Der mögliche rein lesende Rückweg
  mit ausgeschalteter Bedienung ist in den Abnahmegrenzen beschrieben.

Diese Vorabversion bietet keine DateTime-Entität und bestätigt weder eine
vollständige Kalenderprozedur noch automatische Sommerzeit. Veröffentlichung
oder Installation autorisieren keinen physischen Minutentest: exaktes Vorbild,
Ziel und Gerätefenster bleiben gesondert abzustimmen. Bestehende Entitätskennungen
und die D04-Bedienung bleiben erhalten.

Home Assistant ab **2026.12.0**. Laufende Aufnahmen vor einem freigegebenen Update
abschließen und benötigte Daten sichern.
[Minutenqualifikation und Downgrade-Grenzen](docs/T300_WRITE_ACCEPTANCE.md#unreleased-bounded-h201-minute-qualification)

## 0.17.2b3 – D04-Bedienung als Abnahmekandidat

**Vorabversion zur gesondert abgestimmten D04-Geräteabnahme.**

- T300 bleibt standardmäßig rein lesend mit unveränderten 17 Entitäten. Erst
  die ausdrückliche Option **Legionellenfunktion D04 bedienen** ergänzt einen
  Schalter für die gespeicherte D04-Auswahl. Die Option ist zunächst aus;
  Einrichtung und Update lösen keine D04-Änderung aus.
- Bei aktivierter Option ersetzt ein exklusiver Verbindungsbesitzer den zuvor
  vollständig geschlossenen Leser. Polling, frische Vorlesungen, D04-Schreiben
  und Rücklesen teilen dieselbe Verbindung und Operationssperre. Pro
  ausgeführter Änderung wird höchstens ein FC06-Schreibtelegramm gesendet;
  Busy, Verbindungsfehler und Wiederverbinden lösen keine Wiederholung aus.
- Vor dem Schreibversuch wird ein dauerhafter, an Eintrag und Endpunkt gebundener
  Pending-Eintrag gespeichert. Fehlende Bestätigung, unpassendes Rücklesen,
  Abbruch oder Speicherfehler sperren weitere Schreibversuche. Neustart oder
  normales Polling heben diese Ungewissheit nicht auf. Ein ausdrücklich
  angeforderter Abgleich liest nur; es gibt keine automatische Rückstellung.
- Während einer aktiven T300-Aufnahme sind Geräte-Schreibbefehle gesperrt.
  Änderungen an Name, Verbindung oder D04-Bedienmodus über die T300-Verbindungs-
  und Optionsdialoge werden ebenfalls verhindert, wenn sie den Leser neu laden
  würden. Vorhandene Diagnosegruppen, Entitätskennungen und Nutzermetadaten
  bleiben erhalten.

Die Geräte- und Displayabnahme steht noch aus. Die D04-Auswahl belegt weder
einen ausgeführten Hygienezyklus noch dessen Temperatur oder Erfolg. Die erste
Geräteänderung braucht einen separat vereinbarten Zielzustand und anschließende
Displaybestätigung. Datum/Uhrzeit und Temperaturschreiben bleiben unverdrahtet;
zusätzliche grafische Bedienelemente sind nicht Bestandteil dieser Vorabversion.

Home Assistant ab **2026.12.0**. Laufende Aufnahmen vor einem freigegebenen Update
abschließen und benötigte Daten sichern.
[D04-Vorbereitung und Abnahmegrenzen](docs/T300_WRITE_ACCEPTANCE.md)

## 0.17.2b2 – T300-Leseplan und P2-Ventilanzeigen

**Rein lesende Vorabversion zur Prüfung der Datenverfügbarkeit.**

- Zehn neue, ausdrücklich wählbare Diagnosegruppen ergänzen den bestehenden
  Aufnahmeplan. Mit allen Gruppen umfasst er die 66 direkten FC/Adress-Paare
  der geprüften Quellen. Einstellungen werden stündlich, weitere Mess-/Zähler-
  kandidaten alle ein bis fünf Minuten gelesen. Die Auswahl ist kein Beleg,
  dass diese Register am konkreten Gerät vorhanden oder richtig gedeutet sind.
- Bei unabhängigen Einstellungen verdeckt ein einzelner Registerfehler nicht
  die nächsten ausdrücklich gewählten Felder. Rohwörter und Fehler bleiben pro
  Anfrage im Journal erhalten; es werden keine Nachbaradressen ergänzt.
- Die Offline-Auswertung weist pro Register gespeicherte Versuche, Antworten,
  Fehler, Sentinelwerte und Zeitabstände aus. Nicht gewählte und nicht erfasste
  Register bleiben sichtbar. Bestehende Mitschnitte werden nicht erweitert.
- Das Registerinventar enthält jetzt auch die bisher fehlenden 21 F-Einstellungen
  samt Quellen und offenen Bedeutungs-/Einheitenfragen.
- Die P2-Anzeigen **MV-Abtau** und **MV-Heizen/Kühlen** zeigen im zusätzlichen
  Statusfall `27010000` wieder **Aus** statt „nicht verfügbar“. Die Erweiterung
  gilt nur für dieses vollständige Wort; unbekannte oder veraltete Daten bleiben
  unverfügbar. Die Rückwärmzahl-Schätzung behält ihre bisherigen Bedingungen.

Die T300-Einrichtung bleibt lesend mit unveränderten 17 Entitäten. Diese
Vorabversion enthält keine neue T300-Grafikkarte, keine neuen D04-Bedienelemente
und keine Freigabe für Geräte-Schreibaktionen. Die weitere Gestaltung folgt erst
nach dem Abgleich der tatsächlich verfügbaren Werte.

Home Assistant ab **2026.12.0**. Laufende Aufnahmen vor einem Update abschließen
und benötigte Daten sichern. Nach dem Marketplace-Update HA neu starten.
[T300: Diagnose und Grenzen](docs/T300.md#begrenzte-registerdiagnose)

## 0.17.1 – Begrenzte T300-Registerdiagnose

- Eine manuell gestartete T300-Lesediagnose protokolliert die vorhandenen
  Registerabfragen mit Rohwörtern, Fehlern, Poll-/Sequenznummern und UTC-/Monotonzeit.
  Ausgewählte, dokumentierte Registerkandidaten lassen sich über denselben
  HA-Verbindungsbesitzer ergänzen. Standardmäßig ist die Erfassung aus.
- Neue Diagnoseaktionen starten, beenden und exportieren die Erfassung. Sie ist
  auf 48 Stunden, 100000 Quittungen und 64 MiB JSON-Quittungen begrenzt. Ein
  fortlaufend gespeichertes Journal erhält die Daten auch nach dem Ende einer
  Erfassung oder einem HA-Neustart. Die Journaldateien werden nicht automatisch
  gelöscht; zusätzliche Python-/Exportkopien benötigen weiteren Arbeitsspeicher.
- Das Registerinventar unterscheidet den direkten T300-Zugang von GLT-/FWT-Tabellen
  und dokumentiert offene Zuordnungen. Kandidaten bleiben Diagnosedaten; die
  bestehenden 17 Entitäten behalten ihre Kennungen und Abfragen. Es gibt weiterhin
  ausschließlich T300-Lesefunktionen, keine Stellglieder oder Schreibaktionen.
- Ein Offline-Werkzeug prüft gespeicherte T300-Journale auf Vollständigkeit,
  Zeitbrüche und Datenlücken und grenzt gemeldete Kompressorläufe ein. Es arbeitet
  ohne Verbindung zur Anlage. Kompressorläufe gelten dabei nicht automatisch
  als vollständige Warmwasser-Ladezyklen.
- Vorbereitende Bausteine für spätere T300-Bedienelemente sind enthalten. Sie
  sind nicht mit der Einrichtung oder Aktionen verbunden und schalten keine
  Schreibfunktionen frei. Dafür bleibt die gesonderte Geräteabnahme erforderlich.

**Home Assistant ab 2026.12.0 ist erforderlich.** Benötigte flüchtige Mitschnitte
vor dem Marketplace-Update exportieren und Home Assistant anschließend neu starten.
[T300-Registerdiagnose](docs/T300.md#begrenzte-registerdiagnose)

## 0.17.0 – T300 als eigenes Warmwassergerät

- Das neue Profil **T300 V3.8 (Modbus, lesend)** richtet eine separat
  angeschlossene PROXON T300 mit Softwarekennung `0038` als eigenen
  Integrationseintrag und eigenes Gerät ein. Das Profil und die bestätigte
  Modbus-Adresse werden ausdrücklich angegeben; Standardadresse ist **20**.
  Die Einrichtung prüft bekannte Register am angegebenen Gateway und führt
  keine Netzwerk- oder Adresssuche aus.
- **17 Entitäten** zeigen Temperaturen, gemeldete Relaiszustände und ausgewählte
  Einstellungen. **9 Entitäten sind aktiviert**, **8 zusätzliche Diagnosen
  standardmäßig deaktiviert**. Die Abfragen verwenden ausschließlich FC03 und
  FC04 im 30-Sekunden-Intervall. Es gibt keine T300-Stellglieder oder
  Schreibaktionen.
- Der vorhandene HESP-Eintrag behält seinen Empfangspfad, seine Entitäten und
  Einstellungen. T300 erhält einen weiteren Eintrag mit eigenem Gateway:
  **19200 Baud, 8E1** für T300; HESP verwendet weiterhin **19200 Baud, 8N1**.

**Home Assistant ab 2026.12.0 ist erforderlich.** Vor dem Update benötigte
flüchtige HESP-Mitschnitte über die Integrationsdiagnose sichern. Nach dem
Marketplace-Update unter **Einstellungen → Updates** Home Assistant neu starten
und den bestehenden HESP-Eintrag behalten.
[T300 einrichten und Grenzen der Zuordnung](docs/T300.md)

## 0.16.38 – Rückwärmzahl als optionale Schätzung

- **Rückwärmzahl (Schätzung)** ist eine optionale Prozent-Messreihe für
  das ausgewählte **P2-Referenzgerät**. Den standardmäßig deaktivierten
  Sensor bei Bedarf in der Entitätenliste einschalten.
- Die Schätzung verwendet Abluft, die Temperatur vor dem Verdampfer und
  die Frischluft **nach Vorwärme**. Sie beschreibt ein Temperaturverhältnis.
  Bei offenem Bypass, Abtau- oder Vorwärmehinweisen, stark unterschiedlichen
  Lüfterdrehzahlen oder fehlenden passenden Messwerten bleibt der Sensor
  unverfügbar. Die Integration berechnet den Wert aus empfangenen Daten.

Vor dem Update benötigte flüchtige Mitschnitte über die Integrationsdiagnose
sichern. Nach dem HACS-Update Home Assistant neu starten.
[Technische Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#heat-recovery-estimate)

## 0.16.37 – Luftstufe nach dem Abtauen in Komfort

- Am ausgewählten **P2-Referenzgerät** kann Home Assistant nach dem Abtauen
  wieder **Stufe 3** anzeigen, bevor das normale Statuswort zurückkehrt.
  Dafür müssen beide aktuellen Lüfterstellwerte zur Stufe 3 passen und der
  Ventilwechsel im Modus **Komfort** empfangen worden sein.
- Die Entität **Luftstufe laut Steuerung** bleibt numerisch. Ihr Attribut
  **Quelle** kennzeichnet die Ableitung mit **aus Statuswort**. Bei
  fehlenden oder veralteten Daten bleibt die abgeleitete Stufe unverfügbar.
  Drehzahlen und Stellwerte haben ihre eigene Verfügbarkeit.

Vor dem Update benötigte flüchtige Mitschnitte über die Integrationsdiagnose
sichern. Nach dem HACS-Update Home Assistant neu starten.
[Technische Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#p2-comfort-fan-stage-after-defrost)

## 0.16.36 – Bauteilzustände in der Luftstromkarte

- Verdampfer und Verflüssiger tragen die Bezeichnungen aus dem PROXON-Schema.
  Ihre Farben zeigen bei laufendem Verdichter und zugehörigem Lüfter, ob das
  Register wärmer oder kühler ist als die Luft davor. Die beiden vorgelagerten
  Messpunkte übernehmen die Farbe ihres Luftwegs.
- Der laufende Verdichter ist im Schema und am Messwert rot hervorgehoben.
  Die Vorwärme hat rote Leitungen im Schema. Der Bypass zeigt bei gültigen
  Daten **Ein** oder **Aus**.
- Bei 0 Tagen gemeinsamer Filterrestlaufzeit sind beide Filter markiert.
  **Filterwechsel fällig** öffnet die Details der Restlaufzeit in Home Assistant.

Vor dem Update benötigte flüchtige Mitschnitte über die Integrationsdiagnose
sichern. Nach dem regulären HACS-Update Home Assistant neu starten und das
Dashboard neu laden.

## 0.16.35 – Luftstromkarte für helle und dunkle Dashboards

- Die Luftstromkarte nutzt für Hell und Dunkel eigene Gehäusefarben und ordnet
  die Messwerte auf dem Handy kompakt um das Schema an. Zusätzliche Messwerte
  lassen sich aufklappen.
- Die Farben an Zuluft und Fortluft beziehen sich auf die gemessene Abluft.
  Die Messwerte an den Auslässen nennen den Temperaturvergleich.
- Die Animation berücksichtigt die gemeldete Luftstufe und läuft je Luftweg
  nur bei gemeldeter Lüfterdrehzahl. Die Rotoren drehen sich im Schaubild
  entsprechend ihrer jeweiligen Drehzahl.
- Die Karte beschriftet die Register nach ihrer Lage und zeigt den gemeldeten
  Bypass-Zustand getrennt von der Bewegung der Luftwege.

Vor dem Update benötigte flüchtige Mitschnitte über die
Integrationsdiagnose sichern. Nach dem regulären HACS-Update Home Assistant neu
starten und das Dashboard neu laden.

## 0.16.33 – Luftstufe ohne kurze Anzeigelücke beim Rückwechsel

- **Luftstufe laut Steuerung** bleibt in **Komfort** auf **Stufe 3**, wenn
  das P2-Referenzgerät zwischen zwei bekannten Stufe-3-Zuständen wechselt.
  Home Assistant erhält den neuen Status erst, nachdem die Messwerte
  desselben Empfangsblocks übernommen wurden.
- Fehlende oder abgelaufene Eingangsdaten werden weiterhin als solche
  erkannt. Die Fristen und Rohwertzuordnungen bleiben wie bisher.

Vor dem Update benötigte flüchtige Mitschnitte über die
Integrationsdiagnose sichern. Nach dem HACS-Update Home Assistant neu
starten.

## 0.16.32 – Luftstufe 3 in weiteren Komfort-Zuständen

- **Luftstufe laut Steuerung** zeigt am ausgewählten **P2-Referenzgerät**
  in **Komfort** bei acht weiteren belegten Rohwertpaaren **Stufe 3**.
  Sie decken Phasen vor, während und nach dem Abtauen sowie den Anlauf
  bei 0 U/min ab.
- Die Zuordnung setzt die vollständigen Status- und Ventilwörter, die
  passende Verdichterdrehzahl und frische Daten aller vier Quellen voraus.

Vor dem Update benötigte flüchtige Mitschnitte über die
Integrationsdiagnose sichern. Nach dem HACS-Update Home Assistant neu
starten.
[Technische Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md#controller-fan-level-3-across-comfort-transitions).

## 0.16.31 – BDE-LED und leeres Betriebsfeld beim Abtauen in Komfort

- **Obere grüne BDE-LED** zeigt am ausgewählten **P2-Referenzgerät**
  in **Komfort** bei laufendem Verdichter für `1a130090 / 27000000`
  und `1a130090 / a7000000` den Zustand **Ein**.
- Für `1a130090 / a7000000` meldet die BDE-Betriebsanzeige nach
  15 Sekunden stabiler, frischer Daten **Betriebsfeld leer**.

Vor dem Update benötigte flüchtige Mitschnitte über die
Integrationsdiagnose sichern. Nach dem HACS-Update Home Assistant neu
starten.
[Technische Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md#upper-green-led-and-empty-operating-field-in-comfort).

## 0.16.30 – Grüne BDE-LED aus bei Verdichterstillstand in Komfort

- **Obere grüne BDE-LED** zeigt am ausgewählten **P2-Referenzgerät**
  in **Komfort** bei der belegten Kombination `1a100080 / 25000000`
  mit **0 U/min** den Zustand **Aus**.
- Betriebsart, Statuswort, Ventilwort und Drehzahl müssen jeweils frisch
  sein. Nach einem Moduswechsel ist ein neuer Status-Empfang erforderlich.

Vor dem Update benötigte flüchtige Mitschnitte über die
Integrationsdiagnose sichern. Nach dem HACS-Update Home Assistant neu
starten.
[Technische Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md#upper-green-led-off-in-comfort-at-compressor-standstill).

## 0.16.29 – Regler-Luftstufe 3 in Komfort

- **Luftstufe laut Steuerung** zeigt am ausgewählten **P2-Referenzgerät**
  in **Komfort** die Stufe **3** bei zwei belegten Kombinationen.
  Das Statuswort ist `1a130090` oder `1a930090` und das Ventilwort
  lautet `a7000000`.
- Die Anzeige setzt eine frische Betriebsart, frische Status- und
  Ventilwerte und eine positive Verdichterdrehzahl voraus. Nach einem
  Moduswechsel ist ein neuer Empfang des Statusworts erforderlich.

Nach dem HACS-Update Home Assistant neu starten. Benötigte flüchtige
Mitschnitte vorher über die Integrationsdiagnose sichern.
[Technische Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md#controller-fan-level-3-in-comfort-with-the-defrost-valve-on).

## 0.16.28 – Optionale PROXON-Luftstromkarte

- Die Integration liefert die Dashboard-Karte **PROXON – Luftstrom** mit.
  Das Schema zeigt die vier Luftwege, vorhandene Temperaturen, Lüfter,
  Verdichter und Bypass. Klickbare Messwerte öffnen die HA-Entitätsdetails.
- Bei einer Anlage werden die Messwerte automatisch zugeordnet. Bei mehreren
  Anlagen lässt sich das Zentralgerät im Karteneditor auswählen.
- Die Karte passt sich an die Bildschirmbreite an. Die Bewegungsanzeige
  folgt den verfügbaren Drehzahlen. Entitäts-IDs und Geräte-Einstellungen
  bleiben erhalten.

Nach dem HACS-Update Home Assistant neu starten. Anschließend steht die Karte
im Dashboard-Editor zur Verfügung. Hinweise für den Wechsel von einer lokalen
Kartenressource stehen in der
[Anleitung zur Luftstromkarte](https://github.com/DNier/proxon-hesp-homeassistant#luftstromkarte-fürs-dashboard).

## 0.16.27 – Grüne BDE-LED bei weiteren Komfort- und Eco-Winter-Zuständen

- Die optionale **Obere grüne BDE-LED** zeigt am ausgewählten
  **P2-Referenzgerät** in neun weiteren beobachteten Kombinationen **Ein**.
  Dazu zählen Komfort bei hoher Verdichterlast, einzelne Abtauphasen und
  eine Kombination bei eingeschalteter Intensivlüftung.
- Die Zuordnung verwendet vollständige Status- und Ventilwörter mit
  frischer Betriebsart und positiver Verdichterdrehzahl. Jede dieser
  Quellen muss innerhalb der letzten acht Sekunden empfangen worden sein.

Die Ergänzungen gelten ab dem Laden der neuen Version. Bestehende
Entitäts-IDs, Optionen und Aufzeichnungen im HA-Verlauf bleiben erhalten.
Benötigte flüchtige Mitschnitte vor dem Neustart von Home Assistant sichern.
[BDE-Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md#further-p2-led-references-in-comfort-and-eco-winter).

## 0.16.26 – Regler-Luftstufe 2 und Diagnose der BDE-Betriebsanzeige

- Für das ausgewählte **P2-Referenzgerät** erkennt Home Assistant in
  **Eco Winter** eine weitere bestätigte Kombination für die
  **Regler-Luftstufe 2**. Die Zuordnung erfordert frische Betriebsart,
  Status, Ventilwort und eine positive Verdichterdrehzahl.
- Bei einer weiteren bestätigten Kombination in **Eco Winter** zeigt das
  P2-Referenzgerät **Obere grüne BDE-LED Ein** und **Betriebsfeld leer**.
  Die Kombination ist auch mit laufendem Verdichter belegt. Die LED
  erscheint bei frischen Quelldaten, das Betriebsfeld nach Bestätigung.
- Der Diagnoseexport zeigt die Zu- und Abluft-Ansteuerung getrennt von den
  jeweils konfigurierten Stufenwerten. Er zeigt auch, ob ein empfangener
  Stellwert einem dieser Stufenwerte entspricht.
- Die optionale **BDE-Betriebsanzeige** unterscheidet bei verbundenem Empfang
  fehlende oder veraltete Anzeigedaten, eine laufende Bestätigung und
  **Anzeige nicht zugeordnet**. Das gilt auch für noch offene Kombinationen
  in Komfort. Bei getrenntem Empfänger erscheint **Nicht verfügbar**.

Die Entitäts-ID und die Aktivierungseinstellung bleiben erhalten.
Automationen für bestätigte Betriebsanzeigen können die Zustände
`heating`, `cooling` und `blank` gezielt verwenden.
[Zustände und Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md).

## 0.16.25 – Grüne BDE-LED im Ofenbetrieb

- Die optionale **Obere grüne BDE-LED** erkennt am ausgewählten
  P2-Referenzgerät eine zusätzlich belegte Konstellation im **Ofenbetrieb**.
  Bei `0208=1a930080`, `006C=27000000` und gültiger positiver
  Verdichterdrehzahl zeigt sie **Ein** mit `state_basis: display_reference`
  statt **Nicht verfügbar**. Zwei getrennte BDE-Aufnahmen zeigen diese
  grüne LED, einmal mit PTC-Wohnen Ein und einmal Aus.
- Die Auswahl **BDE-Anzeige für P2-Referenzgerät** und die bestehenden
  Quellenfristen gelten weiter: Betriebsart, Status, Ventilwort und Drehzahl
  müssen jeweils innerhalb von acht Sekunden empfangen worden sein.
  Nach einem Moduswechsel ist ein neuer Status erforderlich, auch wenn
  Komfort und Ofen denselben Statuswert verwenden.
- Die Zuordnung betrifft genau diese Ofen-Konstellation. Eine allgemeine
  LED-Regel aus Bit 8, weitere Ofen-Konstellationen oder neue Heiztext-,
  Lüfter- und PTC-Zuordnungen werden daraus nicht abgeleitet.

Bestehende Entitäts-IDs und Einstellungen bleiben erhalten. Die Historie wird
nicht rückwirkend geändert. Es entstehen keine neuen Anlagenabfragen oder
Schreibfunktionen. Nach der Installation über HACS Home Assistant neu starten
und benötigte flüchtige Aufnahmen vorher sichern.
[Ofen-Beleg und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md#additional-stove-led-reference-01625).

## 0.16.24 – Grüne BDE-LED in Eco Winter und Komfort

- Die optionale **Obere grüne BDE-LED** erkennt am ausgewählten
  P2-Referenzgerät weitere direkt beobachtete Konstellationen in
  **Eco Winter** und **Komfort**, einschließlich der kurzen Ventilwechsel.
  Bei passenden frischen Quellen zeigt sie **Ein** mit
  `state_basis: display_reference` statt **Nicht verfügbar**.
- Die durchgehend grüne LED in einem 46-stündigen Beobachtungszeitraum im
  November ist eine direkte Beobachtung. Die vollständige
  HA-Historie ordnet die Ausfälle den jeweiligen Status- und Ventilworten zu.
  Originalaufnahmen reproduzieren fehlende Zuordnungen auch bei frischen
  Quellen und bestehender Verbindung. Im Komfortmodus werden unter anderem
  `1a930080 / 27000000` und `1a930090 / a7000000` jetzt als **Ein** erkannt.
- Für diese neuen vollständigen Kontexte sind die Auswahl
  **BDE-Anzeige für P2-Referenzgerät**, frische Betriebsart,
  passende Status- und Ventilworte sowie eine gültige positive Verdichterdrehzahl
  weiterhin erforderlich. Jede Quelle muss innerhalb von acht Sekunden
  empfangen worden sein. Bei Verbindungsverlust bleibt die Entität
  **Nicht verfügbar**, auch wenn die physische LED weiter leuchtet.

Bestehende Entitäts-IDs und Einstellungen bleiben erhalten. Die Historie wird
nicht rückwirkend geändert. Es entstehen keine neuen Anlagenabfragen oder
Schreibfunktionen. Nach einem HACS-Update muss die Integration neu geladen
werden, damit die neue Laufzeitzuordnung gilt.
[BDE-Anzeigen und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md).

## 0.16.23 – BDE-Anzeigen bei LED-Ausfällen und negative Metadatenantworten

- Die optionale **Obere grüne BDE-LED** erkennt am ausgewählten
  P2-Referenzgerät vier weitere genau belegte Eco-Winter-Konstellationen.
  Sie zeigt bei passenden frischen Quellen **Ein** mit
  `state_basis: display_reference` statt **Nicht verfügbar**.
- Die **BDE-Betriebsanzeige** erkennt **Heizbetrieb**, und **Regler-Luftstufe**
  erkennt **Stufe 2** in einer dieser zusätzlichen vollständigen
  Konstellationen. Zwei getrennte BDE-Episoden belegen die Anzeigen.
  Der Heiztext kann bei durchgehend frischen Quellen zwischen den beiden
  zugelassenen Ventilworten dieser Konstellation erhalten bleiben.
- Die Ergänzungen setzen **BDE-Anzeige für P2-Referenzgerät** voraus.
  Betriebsart, Status, Ventilwort und positive Verdichterdrehzahl müssen für
  die LED jeweils innerhalb von acht Sekunden empfangen worden sein, für
  Heiztext und Luftstufe innerhalb von sieben Sekunden. Die erste
  Heizbestätigung benötigt weiterhin 15 Sekunden gültigen Empfang.
  Andere Kombinationen bleiben unverfügbar; PTC-Wohnen und allgemeine
  Statusbit-Bedeutungen werden daraus nicht abgeleitet.

- Die **Offline-Auswertung** erkennt die aufgezeichneteten Typ-4-Antworten
  `244000` mit Nutzdaten `0100` auf Metadatenanfragen an `0033`, `0034`,
  `0038` und `0039`. Sie führt diese Antworten getrennt von positiven
  Listenseiten und unbeantworteten Anfragen auf. Vollständige Register-ID,
  Seitenoffset und Empfangsreihenfolge bleiben Teil der Zuordnung.
- Bereinigte Originaltelegramme dokumentieren erfolgreiche Listenseiten bis
  Index 162, vollständige Array-Antworten und die native Betriebsartenfolge
  einer P 2H-L. Die Dokumentation erläutert die Grenzen des beobachteten
  Katalogs und die offenen Bedeutungen der Parameter.
- Der ergänzende Bericht zum Betrieb ohne Bedienpanel wird mit dem
  Originalmitschnitt abgeglichen. Abweichende SET-Reihenfolge und variable
  Panelwerte sind dokumentiert; die PTC-Freigabe bleibt ungeklärt.

Bestehende Entitäts-IDs und Einstellungen bleiben erhalten. Die Historie wird
nicht rückwirkend geändert. Es entstehen keine neuen Anlagenabfragen oder
Schreibfunktionen.
[BDE-Anzeigen und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md) ·
[Metadaten-Auswertung und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/METADATA_EVIDENCE.md).

## 0.16.22 – 64er-Metadatenanfragen und präzisierte Quellenbewertung

- Die **Offline-Auswertung** verarbeitet Metadatenanfragen mit dem
  Zwei-Byte-Argument `4000` für 64 Elemente. Die bisherige Form `0100`
  bleibt unterstützt. Dies gilt für `0033`, `0034`, `0038` und `0039`,
  einschließlich Folgeseiten mit Offset.
- Die Zuordnung berücksichtigt weiterhin die vollständige Telegrammidentität,
  Richtung und Prüfsumme. Fragmentierte Antworten und überlappende Seiten
  werden geprüft; widersprüchliche oder mehrdeutige Zuordnungen bleiben
  abgewiesen. Empfangene Seiten beweisen keine vollständige Geräteliste.
- Die Dokumentation berücksichtigt die zurückgenommene externe Zuordnung
  von `0191` zur PTC-Freigabe, trennt gleich nummerierte Datenpunkte an
  verschiedenen Teilnehmern und präzisiert die Quellenlage zu Busanschlüssen,
  Betrieb ohne BDE, Heizschwellen und weiteren Parameterkandidaten.

Bestehende Entitäten, Einstellungen und Sensorzuordnungen bleiben erhalten.
Die Erweiterung verändert keine Originalaufnahmen und löst keine zusätzliche
Anlagenabfrage oder Schreiboperation aus.
[Metadaten-Auswertung und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/METADATA_EVIDENCE.md).

## 0.16.21 – Weitere belegte Heiz-, LED- und Luftstufenanzeigen

- Die **BDE-Betriebsanzeige** erkennt am ausgewählten P2-Referenzgerät
  **Heizbetrieb** in zwei weiteren durch BDE-Fotos und empfangene Daten belegten
  Eco-Winter-Konstellationen. Die Betriebsanzeige beschreibt weiterhin den
  Text am BDE.
- Die optionale **Obere grüne BDE-LED** zeigt in der zusätzlich belegten
  Eco-Winter-Konstellation **Ein** mit `state_basis: display_reference`.
- **Regler-Luftstufe** erkennt in genau dieser vollständigen Konstellation
  **Stufe 2**. Dafür müssen Betriebsart, Status, Ventilwort und positive
  Verdichterdrehzahl zusammenpassen und frisch sein.

Die Ergänzungen setzen **BDE-Anzeige für P2-Referenzgerät** voraus.
Für die neuen Heiz- und Luftstufen-Konstellationen gelten sieben Sekunden
Quellenalter, für die LED acht Sekunden. Die Heizanzeige benötigt zunächst
15 Sekunden gültigen Empfang. Andere Kombinationen bleiben unverfügbar;
PTC-Wohnen und eine allgemeine Bedeutung einzelner Statusbits werden daraus
nicht abgeleitet.

Bestehende Entitäten und Einstellungen bleiben erhalten. Die Historie wird
nicht rückwirkend geändert. Nach der Installation über HACS Home Assistant
neu starten und benötigte flüchtige Aufnahmen vorher sichern.
[Bedingungen und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md).

## 0.16.20 – Grüne LED und Luftstufe 3 in weiterer Eco-Winter-Konstellation

- Die optionale **Obere grüne BDE-LED** zeigt am ausgewählten P2-Referenzgerät
  in einer weiteren durch Foto und Rohmitschnitt belegten Eco-Winter-Konstellation
  bei laufendem Verdichter **Ein** statt **Nicht verfügbar**. Die Zuordnung wird
  als `state_basis: display_reference` ausgewiesen.
- **Regler-Luftstufe** erkennt in der zusätzlich belegten Eco-Winter-Konstellation
  **Stufe 3**. Auch diese Ergänzung setzt die Auswahl des P2-Referenzgeräts
  voraus. Betriebsart und Status müssen innerhalb der letzten sechs Sekunden
  empfangen worden sein; nach einem Moduswechsel ist ein neuer passender Status
  erforderlich.
- Die LED-Ergänzung gilt für das vollständige Status- und Ventilwort. Betriebsart,
  Status, Ventilwort und positive Verdichterdrehzahl müssen jeweils innerhalb
  der letzten acht Sekunden empfangen worden sein. Unbekannte Kombinationen
  bleiben unverfügbar. Es entsteht keine neue PTC- oder Heiz-/Kühlzuordnung.

Bestehende Entitäten und Aktivierungseinstellungen bleiben erhalten. Die
gespeicherte Historie wird nicht rückwirkend geändert. Nach der Installation
über HACS Home Assistant neu starten und benötigte flüchtige Aufnahmen vorher
sichern. [Bedingungen und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#upper-green-bde-led).

## 0.16.19 – Grüne BDE-LED in weiteren Eco-Winter-Zuständen

- Die optionale **Obere grüne BDE-LED** zeigt am ausgewählten P2-Referenzgerät
  in zwei weiteren belegten Eco-Winter-Konstellationen bei laufendem Verdichter
  **Ein** statt **Nicht verfügbar**. Diese Zuordnungen beruhen auf direkten
  Fotobelegen und werden als `state_basis: display_reference` ausgewiesen.
- Die neuen Fälle berücksichtigen zusätzlich das vollständige Ventilwort und
  die Verdichterdrehzahl. Betriebsart, Status, Ventilwort und positive Drehzahl
  müssen jeweils innerhalb der letzten acht Sekunden empfangen worden sein.
  Abweichende oder veraltete Quellen bleiben unverfügbar.

Bestehende Entitäten und Aktivierungseinstellungen bleiben erhalten. Die
gespeicherte Historie wird nicht rückwirkend geändert. Nach der Installation
über HACS Home Assistant neu starten und benötigte flüchtige Aufnahmen vorher
sichern. [Bedingungen und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#upper-green-bde-led).

## 0.16.18 – Grüne BDE-LED mit gekennzeichneter Fortführung

- Die optionale **Obere grüne BDE-LED** kann in Eco Winter ein zuvor belegtes
  **Ein** während zweier eng begrenzter Bit-28-Konstellationen fortführen.
  Betriebsart, Status und positive Verdichterdrehzahl müssen frisch bleiben.
  Diese Fortführung ist eine Annahme ohne direkten Fotobeleg und wird mit
  `assumed_state: true` und `state_basis: inferred_continuity` gekennzeichnet.
  Die vier belegten Zuordnungen bleiben als `display_reference` erkennbar.
- Für die LED allein gelten acht statt sechs Sekunden Quellenalter. Das
  toleriert beobachtete normale Empfangsabstände bis 7,479 Sekunden; echter
  Datenverlust kann dadurch bis zu zwei Sekunden später sichtbar werden.
  Unbekannte Zustände, ein Aus-Zustand, veraltete oder ungültige Daten sowie
  Verbindungsabbrüche beenden die Fortführung. Nach einem Neustart direkt in
  einer solchen Phase bleibt die LED zunächst unverfügbar.

Bestehende Entitäten und Aktivierungseinstellungen bleiben erhalten. Die
gespeicherte Historie wird nicht rückwirkend geändert. Nach der Installation
über HACS Home Assistant neu starten und benötigte flüchtige Aufnahmen vorher
sichern. [Bedingungen und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#upper-green-bde-led).

## 0.16.17 – Stabilere BDE-Anzeige und Zeitbestätigung

- Die **BDE-Betriebsanzeige** in Eco Winter toleriert Quellabstände bis
  sieben Sekunden. Bereits bestätigter Heizbetrieb bleibt beim Wechsel
  zwischen den drei belegten Heizkonstellationen verfügbar. Unbekannte
  Kombinationen und längere Empfangsausfälle bleiben unverfügbar; nach einer
  Unterbrechung ist weiterhin eine neue Bestätigung über 15 Sekunden nötig.
  Die Frischegrenzen für Kühlanzeige, grüne LED und besondere Luftstufe ändern
  sich nicht. Es kommen keine neuen Statuszuordnungen hinzu.
- Ein **Gerätezeitabgleich** wird erst bestätigt, wenn die zuletzt empfangene
  Kalenderantwort auf derselben Verbindung gültig ist und zum Ziel passt.
  Ein nur kurz passender Wert vor einer abweichenden oder ungültigen Antwort
  genügt nicht. Die Diagnose zählt versuchte und bestätigte Kalenderbytes
  getrennt. Fehlgeschlagene Vorgänge werden nicht automatisch wiederholt.

## 0.16.16 – Mitschnitte beim Umbenennen erhalten

- Beim Umbenennen des PROXON-Geräts in der Integrationskonfiguration läuft
  ein aktueller Mitschnitt weiter. Bei einer neuen Gateway-Adresse oder einem
  neuen Port startet der Empfänger nach der Verbindungsprüfung genau einmal
  neu, auch wenn zugleich Aufnahmeoptionen gespeichert werden.
- Während des Verbindungsaufbaus gespeicherte Aufnahmeoptionen gelten nach dem
  Start des Empfängers sofort.
- PROXON verwendet das Home-Assistant-Schema für Integrationen, die über die
  Oberfläche eingerichtet werden. Die Diagnoseaktionen stehen weiterhin bereit.

## 0.16.15 – Gerätemodell aus der P2-Auswahl

- Bei aktivierter Integrationsoption **BDE-Anzeige für P2-Referenzgerät**
  zeigt Home Assistant am vorhandenen Hauptgerät das Modell **PROXON P2 (HESP)**.
  Die Standardangabe für das gemeinsame Profil lautet **PROXON (HESP)**.
  Das Modell wird beim Ändern der Option direkt aktualisiert.

## 0.16.14 – Obere grüne BDE-LED in Eco Winter

- Die vorhandene Entität **Obere grüne BDE-LED** zeigt bei der ausgewählten
  P2-Referenz in Eco Winter auch für das Statuswort `0x8200131A` **Ein**.
  Betriebsart und Statuswort müssen frisch sein.
  [Genaue Bedingungen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#upper-green-bde-led).

## 0.16.13 – Kühlanzeige und weitere Luftstufe für die P2-Referenz

- **BDE-Betriebsanzeige** kann beim geprüften PROXON P2 im Komfortbetrieb
  **Kühlbetrieb** anzeigen. Die vollständigen Status- und Schaltwörter,
  Betriebsart und Verdichterdrehzahl müssen die belegten Bedingungen erfüllen.
  [Beleg und Bedingungen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md#cooling-label-in-comfort).
- **Regler-Luftstufe** kann für das vollständige Statuswort `0x9200131A`
  in Eco Winter **Stufe 3** anzeigen. Betriebsart und Statuswort müssen
  frisch sein.
- Die Auswertung der **oberen grünen BDE-LED** braucht ab dieser Version
  dieselbe ausdrückliche Geräteauswahl. Ein FWT-Mitschnitt enthält passende
  Rohwörter ohne Sichtbeleg. Für die LED und die zwei neuen Zuordnungen die
  Integrationsoption **BDE-Anzeige für P2-Referenzgerät** am passenden Gerät
  aktivieren. Die LED-Entität behält ihre bisherige ID und Einstellung.
- Das HA-Gerätemodell heißt **PROXON (HESP)**. Diese Bezeichnung gilt auch für
  kompatible FWT-Geräte mit dem gemeinsamen Transportprofil. Geräte- und
  Entitäts-IDs sowie vorhandene Aktivierungseinstellungen bleiben erhalten.

Nach der Installation über HACS Home Assistant neu starten. Benötigte
flüchtige Aufnahmen vorher herunterladen. Home Assistant ab 2026.9.

## 0.16.12 – Obere grüne BDE-LED anzeigen

- Die optionale Entität **Obere grüne BDE-LED** zeigt am P2-Referenzprofil
  drei belegte Kombinationen aus Betriebsart und vollständigem Statuswort an.
  Zwei Kombinationen betreffen Eco Winter, eine den Komfortbetrieb.
  Betriebsart und Statuswort müssen frisch sein. Nach einem Moduswechsel
  braucht die Entität ein neues Statuswort. In anderen Kombinationen bleibt
  sie nicht verfügbar. [Genaue Bedingungen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#upper-green-bde-led).

Nach der Installation über HACS Home Assistant neu starten und die Entität bei
Bedarf am PROXON-Gerät unter **Diagnose** aktivieren. Benötigte flüchtige
Aufnahmen vorher herunterladen. Home Assistant ab 2026.9.

## 0.16.11 – Konfigurierte Wärmepumpen-Schwellen anzeigen

- Zwei optionale Diagnoseentitäten zeigen die **Wärmepumpen-Einschaltschwelle**
  in Kelvin und die **Temperaturschwelle für Wärmepumpen-Dauerbetrieb** in °C.
  Beide Werte stammen aus empfangenen Reglertelegrammen und wurden für das
  P2-Referenzprofil `lt_zim_16_observed` mit der ServiceApp abgeglichen.
  [Datenpunkte und Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/SERVICE_SETTINGS_EVIDENCE.md#configured-heat-pump-thresholds).
- Die Zahlenwerte ersetzen die Hex-Entitäten `raw_0115` und `raw_011c`.
  War eine Hex-Entität aktiviert, übernimmt der Ersatz die Aktivierung, sofern
  er noch durch die Integration deaktiviert ist. Passe Verweise und Vergleiche
  in Dashboards und Automationen an die neue Entität und ihre Einheit an.
  Die neuen Entitäten beginnen ihren eigenen Verlauf.

Nach der Installation über HACS Home Assistant neu starten. Benötigte
flüchtige Aufnahmen vorher herunterladen. Home Assistant ab 2026.9.

## 0.16.10 – Schalter für die automatische Sommer-/Winterzeit

- Am PROXON-Hauptgerät gibt es unter **Konfiguration** den Schalter
  **Sommer-/Winterzeit automatisch abgleichen**. Er ist standardmäßig aus.
- Beim Einschalten vergleicht die Integration einmalig die frische Gerätezeit mit
  der HA-Zeit auf die Minute genau und korrigiert eine Abweichung. Danach prüft
  sie an Tagen mit Zeitumstellung um 04:15 Uhr in der HA-Zeitzone. Ein Neustart
  oder eine Wiederverbindung löst keinen Erstabgleich aus.
- Je Anlage genügt ein Weg. Wer den Zeit-Blueprint als Automation eingerichtet
  hat und zum Schalter wechseln möchte, deaktiviert zuerst die Automation.

Nach der Installation über HACS Home Assistant neu starten. Benötigte
flüchtige Aufnahmen vorher herunterladen. Home Assistant ab 2026.9.
[Anleitung zum Zeitabgleich](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/CLOCK_SYNC.md).

## 0.16.9 – Weitere belegte Luftstufe 2 und BDE-Heizanzeige

- Die optionale **Regler-Luftstufe** zeigt **Stufe 2** für das vollständige
  Statuswort `0x82009312`. Der Vergleich stützt sich auf eine Originalaufnahme
  mit zeitlich zugeordnetem BDE-Foto.
- Die optionale **BDE-Betriebsanzeige** zeigt für dieses Wort zusätzlich
  **Heizbetrieb** in Eco Winter, wenn das Schaltwort `0x27` und positive
  Verdichterdrehzahl vorliegen. Alle vier Quellen müssen frisch sein und die
  Kombination muss mindestens 15 Sekunden durchgehend empfangen werden.
  [Belege und genaue Bedingungen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md).

Bestehende Entitäten und Aktivierungseinstellungen werden weiterverwendet.
Nach der Installation über HACS Home Assistant neu starten. Benötigte
flüchtige Aufnahmen vorher herunterladen. Home Assistant ab 2026.9. Rückweg
über die erneute Installation von 0.16.8 und einen HA-Neustart.

## 0.16.8 – Verdichter-Stellgröße in Prozent

- Die optionale **Verdichter-Stellgröße** zeigt den aktuellen Ausgabewert der
  Steuerung in Prozent. Geprüft an der P2-Referenz mit dem Profil
  `lt_zim_16_observed`. Auch bei 0 U/min wurden 30 % beobachtet. Für den
  tatsächlichen Verdichterlauf ist die Drehzahl maßgeblich.
- Die standardmäßig deaktivierte Diagnoseentität ersetzt `raw_0120`. Eine
  bestehende Aktivierung wird übernommen, sofern nur die Integration den Ersatz
  deaktiviert hat. Eigene Dashboards und Automationen auf die neue Entität mit
  Prozentwert umstellen. Sie beginnt einen eigenen Verlauf. Diagnosemitschnitte
  enthalten weiterhin die ursprünglichen Telegramme.

Nach der Installation über HACS Home Assistant neu starten und die Entität bei
Bedarf am PROXON-Gerät unter **Diagnose** aktivieren. Benötigte flüchtige Aufnahmen
vor dem Neustart herunterladen. [Datenpunkt und Entitätswechsel (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#compressor-control-output-0168).

## 0.16.6 – Weitere belegte Luftstufe und passiver Fotozeit-Puffer

- Die bestehende Luftstufenanzeige erkennt ein weiteres vollständig geprüftes
  Statuswort als **Luftstufe 2**. Der zeitliche BDE-Vergleich beruht auf frischen
  HA-Verlaufswerten; ein früherer Originalmitschnitt bestätigt das Telegrammformat.
  Ähnliche unbekannte Wörter bleiben unverfügbar. Die Heiz-/Kühl-, PTC- und
  BDE-Betriebsanzeigeregeln werden dadurch nicht erweitert.
- Bei aktivierter Ereignisaufnahme lässt sich der bereits vorhandene begrenzte
  Empfangspuffer zusätzlich lesend exportieren. Er enthält ursprüngliche
  Empfangszeiten und TCP-Blöcke für bis zu drei Minuten, abhängig von den
  Speichergrenzen. Das unterstützt externe Sicherungen bei späteren BDE-Fotos,
  ohne eine Aufnahme zu starten oder Daten an die Anlage zu senden.
- Der optionale Pufferexport bleibt von abgeschlossenen Ereignisaufnahmen
  getrennt. Fehlende oder zeitlich nicht verlässlich zuordenbare Pufferdaten
  werden nicht nachträglich rekonstruiert. Eine dauerhafte NAS-Sicherung ist
  eine separate Installation und erfolgt durch dieses HA-Update allein nicht.

Bestehende Entitäts-IDs, Einstellungen und Ereignisaufnahmen bleiben erhalten;
keine Konfigurationsmigration oder zusätzliche Entität. Nach dem HACS-Update
Home Assistant neu starten. Benötigte flüchtige Aufnahmen vorher herunterladen.
Home Assistant ab 2026.9. Rückweg: Version 0.16.5 über HACS wieder installieren
und HA neu starten; damit entfallen die zusätzliche Luftstufenzuordnung und der
optionale Pufferexport. Der Empfang bleibt passiv.

## 0.16.5 – Leeres BDE-Betriebsfeld gezielt anzeigen

- Die bestehende optionale **BDE-Betriebsanzeige** erhält den zusätzlichen Wert
  **Betriebsfeld leer**. Er gilt ausschließlich für eine durch zwei unabhängige,
  zeitlich geprüfte Originalepisoden belegte Eco-Winter-Konstellation bei
  Verdichterdrehzahl null. Die bisherigen Heizbetrieb-Kontexte bleiben erhalten.
- Jede der vier Quellen muss frisch sein; die vollständige Kombination muss
  mindestens 15 Sekunden durch echten Telegrammempfang stabil bleiben. Bei
  Kontextwechsel, Datenlücke oder Neustart beginnt die Bestätigung erneut.
- Ein leeres Betriebsfeld beschreibt die sichtbare BDE-Beschriftung. Es bedeutet
  weder „Heizung aus“ noch fehlende Wärmeabgabe. Andere Kontexte bleiben nicht
  verfügbar; es gibt keine neue allgemeine Heiz-/Kühl-/Abtau- oder PTC-Zuordnung.
  [Belege und genauer Umfang (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md).

Bestehende Entitäts-IDs, Aktivierungseinstellungen und Aufnahmeformate bleiben
erhalten; keine Konfigurationsmigration und keine zusätzliche Entität. Die
Diagnoseentität bleibt standardmäßig deaktiviert. Nach dem HACS-Update Home
Assistant neu starten und die vorhandene BDE-Betriebsanzeige bei Bedarf
aktivieren. Benötigte flüchtige Aufnahmen vorher herunterladen. Home Assistant
ab 2026.9. Rückweg: Version 0.16.4 über HACS wieder installieren und HA neu
starten; damit entfällt nur der zusätzliche Leerzustand. Der Empfang bleibt passiv.

## 0.16.4 – Community-Meldungen und aktuelle Einrichtungshinweise

- Deutsche Formulare erleichtern Fehler- und Kompatibilitätsberichte. Unbekannte
  Hardwareangaben sind zulässig; bereinigte Belege bleiben freiwillig. Fragen und
  Ideen werden zu GitHub Discussions geleitet. Ein Kompatibilitätsbericht ist
  keine Zertifizierung einer Anlage oder aller Funktionen.
- Eine Sicherheitsrichtlinie beschreibt den vertraulichen Meldeweg. Verhaltenskodex
  und schlanke PR-Vorlage ergänzen die Hinweise für Beiträge. Vollständige
  Diagnoseexporte und Originalaufnahmen bleiben privat.
- Die deutschen und englischen Einrichtungstexte verweisen auf die dokumentierten
  Hardwarekombinationen und Grenzen. Der veraltete Hinweis, nur Eco Sommer sei
  abgeglichen, entfällt; das Profil wird weiterhin ausdrücklich ausgewählt und
  bedeutet keine automatische Modellerkennung.
- Einstieg und Installationsanleitung verlinken die aktuelle stabile Version.
  Die Anleitung beschreibt die vorhandenen lesenden Einstellungen, Prozentanzeigen,
  optionalen BDE-Ventilindikatoren und die eng begrenzte BDE-Betriebsanzeige mit
  ihren jeweiligen Aussagegrenzen.

Bestehende Entitäts-IDs, Einstellungen und Aufnahmeformate bleiben erhalten;
keine Konfigurationsmigration oder neue Anlagenbefehle. Es gibt keine neue
Protokollzuordnung oder allgemeine Heiz-/Kühl-/Abtau-Erkennung. Home Assistant
ab 2026.9. Nach dem HACS-Update Home Assistant neu starten; benötigte flüchtige
Aufnahmen vorher herunterladen. Rückweg: Version 0.16.3 über HACS wieder
installieren und Home Assistant neu starten.

## 0.16.3 – Metadaten-Folgeseiten und Einheitenlisten offline prüfen

- Die Offline-Inventarisierung unterstützt vorbereitete Metadaten-Folgeseiten
  für `0033`, `0034`, `0038` und `0039`. Vollständige Register-IDs halten
  unterschiedliche Seiten getrennt; Anfrage und Antwort werden anhand dieser
  vollständigen ID zugeordnet.
- Die Metadatenprüfung führt identische Überlappungen zusammen und meldet
  widersprüchliche Werte oder mehrdeutige Zuordnungen als Fehler. Fehlende Seiten,
  Spalten und unbeantwortete Anfragen bleiben sichtbar. Aus 64 Einträgen oder
  einer ausbleibenden Antwort wird keine vollständige Kataloglänge abgeleitet.
- Vorhandene Rohaufnahmen und HA-Diagnoseexporte mit ursprünglichen TCP-Blöcken
  lassen sich über `--capture` prüfen. Das bisherige Drei-Spalten-Eingabeformat
  bleibt erhalten. Einheitenlisten enthalten ausschließlich ungedeutete Rohcodes,
  keine bestätigten physikalischen Einheiten oder Schreibrechte.
- Die Erweiterung bereitet das gemeldete FWT-2-R-Seitenschema konservativ vor.
  Originalbelege existieren weiterhin nur für die bisherigen Metadatenlisten;
  Folgeseiten und `0039` sind mit ausdrücklich synthetischen Beispielen geprüft.
  Der vollständige Originalexport steht noch aus.
  [Anleitung und Grenzen (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/OFFLINE_ANALYSIS.md#metadata-replies-and-follow-up-pages).

Diese Version erweitert die Offline-Werkzeuge. Bestehende Entitäts-IDs,
Einstellungen und Aufnahmeformate bleiben erhalten; keine Konfigurationsmigration,
neuen Sensorzuordnungen oder Anlagenabfragen. Für die Offline-Auswertung ist
kein HA-Update erforderlich; die automatische NAS-Auswertung bleibt eine separate
Installation. Home Assistant ab 2026.9. Bei einem HACS-Update benötigte flüchtige
Aufnahmen vor dem anschließenden HA-Neustart herunterladen. Rückweg: die
Offline-Werkzeuge aus Version 0.16.2 verwenden beziehungsweise diese Version über
HACS wieder installieren. Private Originale und bereits erzeugte Ergebnisse
beim Rückweg erhalten.

## 0.16.2 – Weiterer belegter Heizkontext in der BDE-Betriebsanzeige

- Die optionale **BDE-Betriebsanzeige** erkennt zusätzlich eine durch zwei
  unabhängige, zeitlich geprüfte BDE-Referenzen belegte Winterkonstellation
  mit Luftstufe 3 und dem sichtbaren Text **Heizbetrieb**.
- Zugelassen wird ausschließlich ein weiteres vollständiges Statuswort bei
  Eco Winter, passendem Ventilwort und positiver Verdichterdrehzahl. Jede Quelle
  muss höchstens sechs Sekunden alt sein; der vollständige Kontext muss
  15 Sekunden durch echten Empfang stabil bleiben. Auch beim Wechsel zwischen
  den beiden erlaubten Kontexten beginnt diese Bestätigung erneut.
- Andere Heizphasen, Anlauf, Stopp und ungeklärte Zustände bleiben nicht verfügbar.
  Die Anzeige ist weiterhin keine allgemeine Heiz-/Kühl-/Abtau-Erkennung und
  ergänzt keinen PTC-Zustand. Nicht verfügbar bedeutet nicht „Aus“.
  [Belege und genauer Umfang (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md).

Bestehende Entitäts-IDs, Aktivierungseinstellungen und Aufnahmeformate bleiben
erhalten; keine Konfigurationsmigration. Die Diagnoseentität bleibt standardmäßig
deaktiviert. Nach dem HACS-Update Home Assistant neu starten und die vorhandene
BDE-Betriebsanzeige bei Bedarf aktivieren. Benötigte flüchtige Aufnahmen vorher
herunterladen. Home Assistant ab 2026.9. Rückweg: Version 0.16.1 über HACS wieder
installieren und HA neu starten; damit entfällt nur der zusätzliche Kontext.
Der Empfang bleibt passiv.

## 0.16.1 – Adress- und Anfrage-/Antwortvergleich in der Offline-Auswertung

- Das bestehende Inventar zeigt zusätzlich die vorgeschlagenen Adressfelder
  der Telegrammköpfe: Typ, Quelle und Ziel. Vollständige Kennung, Datenpunkt
  und Nutzdatenlänge bleiben getrennt; der vorhandene Parser und die
  Prüfsummenberechnung werden wiederverwendet.
- Neue Ansicht für Kandidatenpaare aus Anfrage/Antwort oder SET/Bestätigung.
  Umgekehrte Adressen, gleicher Datenpunkt, Reihenfolge und eine einstellbare
  Zeitgrenze sind erforderlich. Überlappende offene Anfragen bleiben mehrdeutig;
  Datenlücken, verwaiste, doppelte und späte Antworten werden ausdrücklich genannt.
- `--exchanges-only` ergänzt die kompakte Berichtsausgabe. JSON enthält weiterhin
  Inventar und SET-Auswertung. Zeitangaben beziehen sich auf den TCP-Empfang,
  nicht auf elektrische Buslaufzeiten. Ein Paar bestätigt weder eine Schaltwirkung
  noch eine Geräte-, Raum- oder PTC-Bedeutung.
- Die explizite CRC-Beschreibung ist unabhängig gegen die bisherige Transformation
  und aufgezeichnete Prüfsummen geprüft. Die Produktionsberechnung bleibt gleich.
  [Offline-Anleitung (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/OFFLINE_ANALYSIS.md#candidate-addresses-and-requestreply-pairs-0161).

Diese Version erweitert die Entwicklerwerkzeuge; bestehende Entitäts-IDs,
Einstellungen und Aufnahmeformate bleiben erhalten. Keine Konfigurationsmigration,
keine neuen Anlagenbefehle oder Sensorzuordnungen. Home Assistant ab 2026.9.
Die automatische NAS-Auswertung ist eine separate Installation. Für die Nutzung
der Offline-Werkzeuge ist kein HA-Update erforderlich. Bei einem HACS-Update
vor dem HA-Neustart benötigte flüchtige Aufnahmen herunterladen.
Rückweg: Version 0.16.0 wieder installieren beziehungsweise deren Offline-Werkzeuge
verwenden; private Aufnahmen und bereits erstellte Ergebnisse bleiben erhalten.

## 0.16.0 – Begrenzte BDE-Betriebsanzeige für einen belegten Winterzustand

- Neue optionale Diagnoseentität **BDE-Betriebsanzeige**. Sie zeigt
  **Heizbetrieb** ausschließlich in einer durch vier unabhängige BDE-Referenzen
  bestätigten Winterkonstellation. Sie ist standardmäßig deaktiviert.
- Die Quellen müssen innerhalb von sechs Sekunden frisch und zeitlich passend
  sein; die Kombination muss 15 Sekunden lang durch echten Empfang stabil
  bestätigt werden. Bei anderem Zustand, Datenlücken oder Verbindungsabbruch
  bleibt die Anzeige nicht verfügbar. Nicht verfügbar bedeutet nicht „Aus“.
- Die Anzeige bildet einen begrenzten BDE-Text ab. Sie unterscheidet noch nicht
  allgemein zwischen Heizen, Kühlen und Abtauen und ergänzt keinen PTC-Sensor.
  [Genauer Umfang und Belege (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/BDE_DISPLAY_EVIDENCE.md).

Vorhandene Entitäts-IDs, Einstellungen und Aufnahmeformate bleiben erhalten;
keine Konfigurationsmigration. Home Assistant ab 2026.9. Nach dem HACS-Update
Home Assistant neu starten und die neue Diagnoseentität bei Bedarf am PROXON-Gerät
aktivieren. Vorher benötigte Arbeitsspeicher-Aufnahmen herunterladen.
Rückweg: Version 0.15.5 über HACS wieder installieren und HA neu starten;
die neue Anzeige entfällt dann. Der Empfang bleibt passiv und sendet keine
zusätzlichen Anlagenbefehle.

## 0.15.5 – Gezielter Offline-Vergleich von SET-Telegrammen

- Die vorhandene Offline-Auswertung zeigt SET-Typkandidaten getrennt nach
  vollständiger Telegrammkennung, Datenpunkt und Nutzdatenlänge. Sie unterscheidet
  unveränderte Wiederholungen von Nutzdatenwechseln und nennt alte/neue Bytes,
  Bitänderungen sowie die begrenzenden Beobachtungszeiten.
- Aufnahmebeginn, Datenlücken, unaufgelöste Bytes und Längenwechsel bilden eine
  neue Ausgangsbasis. Fehlende Werte werden nicht als Aus oder unverändert
  interpretiert. Die bestehende Inventarisierung und Prüfsumme werden wiederverwendet.
- Private BDE-Fotoreferenzen lassen sich als einzelne Ablesepunkte mit nahen
  SET-Samples und Änderungen vergleichen. Foto-/Ablesezeit und ein früherer
  Auslösezeitpunkt bleiben getrennt. Daraus entsteht keine automatische
  Bestätigung einer Bitbedeutung, Befehlsannahme oder mechanischen Stellung.
- Datenpunktfilter und eine kompakte SET-Berichtsansicht ergänzen die CLI.
  Beschreibung und Beispiele: [Offline-Auswertung (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/OFFLINE_ANALYSIS.md#targeted-set-payload-comparison).

Diese Version erweitert die Entwicklerwerkzeuge. Sie enthält keine neue
PTC-Wohnen- oder Heiz-/Kühlzuordnung und keine zusätzlichen Anlagenbefehle.
Bestehende Entitäts-IDs, Einstellungen und Aufnahmeformate bleiben erhalten;
keine Konfigurationsmigration. Home Assistant ab 2026.9. Ein HACS-Update und
HA-Neustart sind für die Nutzung der Offline-Werkzeuge aus dem Repository nicht
erforderlich. Wer die Integrationsversion über HACS aktualisiert, sollte vor
dem anschließenden HA-Neustart benötigte Arbeitsspeicher-Aufnahmen herunterladen.
Die automatische Auswertung auf einem eigenen NAS ist eine separate Installation.
Rückweg: Für die Offline-Werkzeuge den vorherigen Repositorystand verwenden;
für eine über HACS installierte Integration Version 0.15.4 wieder installieren.

## 0.15.4 – Passive Rohbit-Ereignisaufnahmen mit längerem Fotofenster

- Bei aktivierter Ereignisaufnahme lösen frische Wechsel von drei bislang
  ungeklärten Rohbits zusätzlich eine Diagnoseaufnahme aus: Bit 11 aus
  `118000/0x01F8/4`, Bit 1 aus `118000/0x03B6/4` und Bit 1 aus
  `118007/0x0191/2`. Daraus entstehen keine PTC-Sensoren oder bestätigten
  Heizfreigaben. Erstwerte, unveränderte Bits, ungültige Daten,
  Wiederverbindungen und mindestens 30 Sekunden alte Ausgangswerte lösen
  keine Aufnahme aus.
- Ein solcher Wechsel fordert bis zu 600 Sekunden Nachlauf für eine spätere
  BDE-Fotoreferenz an. Weitere relevante Rohbitwechsel verlängern das Fenster
  höchstens bis 900 Sekunden nach seinem ersten Ereignis. Würde der gewünschte
  Nachlauf diese Grenze überschreiten, bleibt die bisherige Teilaufnahme mit
  `candidate_retriggered` erhalten und ein neues Fenster beginnt mit dem
  vorhandenen Vorlauf. Überlappende Fenster sind keine unabhängigen Belege.
- Die bestehenden Grenzen von vier Fenstern, 1 MiB und 16.384 Empfangsblöcken
  pro Fenster sowie 32 einzeln gespeicherten Ereignissen bleiben erhalten.
  Speicherlimits oder Verbindungsabbrüche können Aufnahmen früher beenden;
  eine spätere Fotoreferenz hat daher nicht automatisch passenden Rohkontext.
- Die vorhandene Aktivierungseinstellung, Entitäts-IDs und übrigen
  Benutzereinstellungen bleiben erhalten. Zusätzliche Rohsensoren müssen
  nicht aktiviert werden. Die Aufnahme sendet keine Anlagenbefehle, startet
  keine Abfragen und öffnet keine zusätzliche Verbindung.

Update von 0.15.3 ohne Konfigurationsmigration. Home Assistant ab 2026.9;
nach dem HACS-Update Home Assistant neu starten. Bei Updates von vor 0.15.0
gelten weiterhin die [Entitätswechsel ab 0.15.0](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#readable-telemetry-and-entity-migration-0150).
Details im [Diagnosehandbuch](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DIAGNOSTICS.md#rohbitwechsel-mit-längerem-fotofenster-ab-0154).
Rückweg: Version 0.15.3 wieder installieren und Home Assistant neu starten;
die zusätzlichen Rohbit-Auslöser und ihr längerer Nachlauf entfallen dann.
Vor einem Neustart benötigte Aufnahmen herunterladen.

## 0.15.3 – Zusätzliche Luftstufe 2 im Winterbetrieb

- **Luftstufe laut Steuerung:** Ein weiterer vollständiger Statuswert wird als
  Stufe 2 erkannt. Zwei unabhängige BDE-Fotovergleiche mit stabilen Rohaufnahmen
  bestätigen die Ergänzung.
- Ungeprüfte benachbarte Statuswörter bleiben unbekannt. Daraus entsteht keine
  neue Heiz-/Kühl-, Abtau- oder PTC-Zuordnung.
- Die vorhandene Entität, IDs, Einstellungen und Aktualitätsregeln bleiben
  erhalten. Die Ergänzung liest ausschließlich vorhandene Daten.

Update von 0.15.2 ohne Konfigurationsmigration. Home Assistant ab 2026.9;
nach Installation neu starten. Bei Updates von vor 0.15.0 gelten weiterhin die
[Entitätswechsel ab 0.15.0](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#readable-telemetry-and-entity-migration-0150).
Rückweg: Version 0.15.2 wieder installieren; das ergänzte Statuswort liefert dann
wieder keine Luftstufe.

## 0.15.2 – Luftstufe 3 während des Heiz-Auslaufs

- **Luftstufe laut Steuerung:** Ein weiterer vollständiger, am BDE mit Stufe 3
  abgeglichener Statuswert wird erkannt. Damit bleibt die Anzeige im belegten
  Heiz-Auslauf verfügbar, statt nach Ablauf der Aktualitätsfrist auszufallen.
- Die Ergänzung gilt ausschließlich für dieses Statuswort. Benachbarte
  ungeprüfte Wörter bleiben unverfügbar; daraus entsteht keine neue
  Heiz-/Kühl-, PTC- oder LED-Zuordnung.
- Bestehende Entitäts-IDs, Aktivierungseinstellungen und Aufnahmeformate bleiben
  erhalten. Die Korrektur ist rein lesend und sendet keine Anlagenbefehle.

Update von 0.15.1 ohne Konfigurationsmigration. Home Assistant ab 2026.9;
nach Installation neu starten. Bei Updates von vor 0.15.0 gelten weiterhin die
[Entitätswechsel ab 0.15.0](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#readable-telemetry-and-entity-migration-0150).
Rückweg: Version 0.15.1 wieder installieren; das ergänzte Statuswort liefert dann
wieder keine Luftstufe.

## 0.15.1 – Negative Temperaturen und ergänzte Luftstufenzuordnung

- Negative Messwerte im bestehenden Temperaturblock werden mit Vorzeichen
  ausgewertet. Damit bleiben plausible Fortluft- und Verdampferwerte unter
  0 °C verfügbar. Ungültige Kanäle werden weiterhin einzeln verworfen;
  positive Nachbarkanäle bleiben erhalten.
- Die mehrdeutige Temperaturkennung `FFFF` bleibt unverfügbar. Die neue
  Plausibilitätsgrenze ist keine Hersteller-Betriebsgrenze; eine vollständige
  Zuordnung aller Fehlerkennungen ist damit nicht bestätigt.
- **Luftstufe laut Steuerung:** Ein zusätzlicher, am BDE bestätigter
  vollständiger Statuswert liefert Stufe 3 im beobachteten Winterbetrieb.
  Andere ungeprüfte Statuswörter werden weiterhin nicht als Stufen interpretiert.
- Der ergänzte Referenzclip zeigt Heizbetrieb und auf einer separaten BDE-Seite
  MV-Heizen/Kühlen Aus. Das Ventil erhält keine Zuordnung als allgemeines
  Heizsignal. PTC-Wohnen und eine allgemeine Heiz-/Kühl-/Abtauerkennung
  erhalten keine neue Zuordnung.
- Entitäts-IDs, Einstellungen und Aufnahmeformat bleiben erhalten. Die
  Korrekturen sind rein lesend und senden keine Anlagenbefehle.

Update von 0.15.0 ohne weitere Konfigurationsmigration. Home Assistant ab
2026.9; nach Installation neu starten. Bei Updates von älteren Versionen gelten
weiterhin die [Entitätswechsel ab 0.15.0](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#readable-telemetry-and-entity-migration-0150).
Rückweg: Version 0.15.0 wieder installieren; negative Temperaturen und der neue
Statuswert werden dann erneut nicht ausgewertet.

## 0.15.0 – Verständliche Werte statt bestätigter Rohduplikate

- Aktuelle Zu- und Abluft-Ansteuerung in Prozent: zum Beispiel 52 % statt 5200.
  Die Anzeige setzt eine frische, passende Kennlinienstufe derselben Richtung
  voraus. Ungeprüfte Zwischenwerte und fehlende Kennlinien bleiben unverfügbar.
- Sieben alte Rohwert-Entitäten entfallen: Lüfterstellwerte, Kühlschwelle,
  maximale Heiz-/Kühlleistung, Verdichterdrehzahl, Geräteuhrzeit und gepacktes
  Gerätekalenderformat. Die verständlichen Ersatzsensoren bleiben verfügbar;
  neue Prozentwerte erhalten eigene IDs, um alte Rohwert-Historien nicht zu
  vermischen.
- Das Upgrade entfernt die alten Registrierungen automatisch. War ein alter
  Rohsensor aktiviert, werden seine bisher nur standardmäßig deaktivierten
  Ersatzsensoren aktiviert. Explizite Benutzereinstellungen bestehender
  Ersatzsensoren und alle übrigen Entitätsidentitäten bleiben erhalten.
- **Anpassung erforderlich:** Verweise auf entfernte Rohsensoren in Dashboards,
  Automationen und Vorlagen auf die [Ersatzsensoren](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DATA_POINTS.md#readable-telemetry-and-entity-migration-0150)
  umstellen. Alte Recorder-Daten werden nicht in Prozentwerte umgerechnet.
- Teilweise entschlüsselte Statuswörter bleiben optionale Diagnoseentitäten.
  Interne Rohlesungen und Diagnoseaufnahmen bleiben für die Auswertung erhalten.
  Es entstehen keine Anlagenbefehle oder zusätzlichen Verbindungen.

Home Assistant ab 2026.9. Nach Installation neu starten. Werden bisher
deaktivierte Ersatzsensoren aktiviert, lädt HA die Integration einmal erneut.
Rückweg: Version 0.14.0 wieder installieren; entfernte Rohsensor-Einstellungen
müssen dann bei Bedarf neu gesetzt werden.

## 0.14.0 – Lesende Service-Einstellungen

- Elf neue optionale Diagnosesensoren: Kühlschwelle, konfigurierte maximale
  Heiz-/Kühlleistung sowie vier Zu- und vier Abluftstufen in Prozent.
- Alle neuen Entitäten sind standardmäßig deaktiviert. Es entstehen keine
  Anlagenbefehle, Abfragen oder zusätzlichen Verbindungen. Bestehende Rohsensoren,
  Entitäts-IDs und Benutzereinstellungen bleiben erhalten.
- Zuordnungen sind gegen Originalmitschnitte und öffentliche Service-App-Belege
  abgeglichen. Lüfterrichtung wird durch das asymmetrische Community-Beispiel
  gestützt; keine universelle Variantenfreigabe oder synchronisierte Live-Abnahme.
- Ungültige Kanäle werden einzeln verworfen; ohne frischen Empfang werden Werte
  unverfügbar. Keine Langzeitstatistik für diese Einstellungen. Energieregler
  und `022A` bleiben ungeklärt und werden nicht als Sensoren veröffentlicht.
- Nach Installation Home Assistant neu starten; keine Migration erforderlich.
  Mindestversion bleibt Home Assistant 2026.9. Rückweg: vorherige Version 0.13.2.

## 0.13.2 – Gezielt ausgelöste Ereignisaufnahmen

- Neue passive Aktion **Diagnose-Ereignisaufnahme auslösen**: Sichert den
  vorhandenen Vorlaufpuffer und bis zu 180 Sekunden Nachlauf. Damit können auch
  Automationen Rohdaten rund um einen gezielt gewählten Wechsel erfassen.
- Die Ereignisaufnahme muss vorher aktiviert sein. Ohne frische gültige
  Messwerte und aktuellen Empfangspuffer wird der Aufruf zurückgewiesen.
  Ein weiterer Auslöser markiert eine laufende Aufnahme, ohne sie zu verlängern.
- Die Auslöserbezeichnung ist keine bestätigte BDE-Beobachtung. Manuelle
  Aufnahmen, Speichergrenzen, Entitätsidentitäten und Einstellungen bleiben
  erhalten. Die Aktion sendet keine Anlagenbefehle.
- Öffentliche Steuerquellen und vorhandene Auto-/Intensivlüftungsbelege sind
  mit ihren Aussagegrenzen dokumentiert; daraus entstehen keine neuen Sensoren
  oder Schreibbefehle.

Update von 0.13.1 ohne Konfigurationsmigration. Home Assistant ab 2026.9.
Nach der Installation Home Assistant neu starten und die Ereignisaufnahme bei
Bedarf unter **Konfigurieren** aktivieren. Anleitung im
[Diagnosehandbuch](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/DIAGNOSTICS.md#ereignisaufnahme-gezielt-auslösen).

## 0.13.1 – MV-Abtau und vollständige Rohdiagnose

- **BDE-Schaltzustand MV-Abtau:** Neue optionale Diagnoseentität am Hauptgerät.
  Positive und negative Anzeigen sowie ein gefilmter Ein→Aus-Wechsel stützen
  die Zuordnung an der Referenzanlage. Die Anzeige beschreibt das Magnetventil,
  keinen tatsächlichen Abtauvorgang.
- Die Entität ist zunächst deaktiviert. Ungeprüfte Statuswörter, veraltete Daten
  und Verbindungsabbrüche ergeben „Nicht verfügbar“. Bestehende Identitäten und
  Aktivierungseinstellungen bleiben erhalten; es entstehen keine Anlagenbefehle.
- PTC-Ein-/Aus-Belege und ein gezielter Kühlvergleich sind dokumentiert.
  PTC-Wohnen bleibt wegen eines widersprechenden Kühl-Auslauf-Belegs ungeklärt.
- **Erweiterte Rohdiagnose:** Vier zusätzliche, zunächst deaktivierte
  Rohsensoren erhalten vollständige Payloads und die Zeit des letzten gültigen
  Empfangs. Sie bestätigen keine PTC- oder Heizanforderung.
- **Offline-Auswertung:** Aufgezeichnete Leseanfragen lassen sich einschließlich
  Ereignisfenstern gegen beobachtete Antwortformen prüfen. Gegenbeispiele zu
  Sammelzählern verhindern eine Übernahme als Quelle vorhandener Betriebsstunden.

Update von 0.13.0 ohne neue Konfigurationsmigration. Home Assistant ab 2026.9.
MV-Abtau und die neuen Rohsensoren bei Bedarf am Hauptgerät unter den
deaktivierten Entitäten aktivieren. Die Änderungen bestätigen keine weiteren
Schaltzustände oder allgemeine Anlagensteuerung.

## 0.13.0 – Zeitmarkierte Diagnosebeobachtungen

- **BDE-Beobachtungen markieren:** Neue Aktion **Diagnosebeobachtung markieren**
  unter Entwicklerwerkzeuge → Aktionen. Sie speichert Anzeige, Zustand und
  Aufnahmezeitpunkt in der laufenden manuellen Aufnahme. Die Angaben stammen
  vom Nutzer und werden nicht automatisch als Gerätewerte bestätigt.
- **Passive Diagnose:** Die Aktion sendet keine Anlagenbefehle, öffnet keine
  zusätzliche Verbindung und verändert keine Betriebsart. Pro Aufnahme sind
  maximal 128 Markierungen möglich; abgeschlossene Aufnahmen bleiben unverändert.
- **Gezielte Vergleiche:** Dokumentierter Ablauf für Auto → feste gleiche
  Luftstufe → Auto. Die Offline-Auswertung vergleicht wiederholte beobachtete
  Zustände mit vollständigen Telegrammidentitäten und möglichen Bitmustern.
  Lücken, veraltete Daten und Widersprüche bleiben sichtbar; Ergebnisse sind
  Kandidaten, keine automatische Sensorfreigabe.
- **Kompatibler Export:** Formatversion 3 ergänzt `observations`; Rohdatenformat,
  Entitätsidentitäten und Konfiguration bleiben erhalten. Alte Exporte können
  weiterhin inventarisiert und verglichen werden.

Update von 0.12.1 ohne Konfigurationsmigration. Home Assistant ab 2026.9.
Für Markierungen zuerst eine manuelle Aufnahme starten. Anleitung:
[gezielte BDE-Vergleiche](https://github.com/DNier/proxon-hesp-homeassistant/blob/main/docs/REFERENCE_TESTS.md).

## 0.12.1 – Getrennte Gerätezeit und belegte Kompatibilität

- **Gerätedatum separat:** Neuer optionaler Diagnosesensor mit HA-Datumstyp.
  Die Geräteuhrzeit trägt keinen experimentellen Zusatz mehr. Bestehende
  Entitätsidentitäten und die kombinierte Anzeige bleiben erhalten. Den neuen
  Datumssensor bei Bedarf unter den deaktivierten Entitäten aktivieren.
- **FWT 2-L dokumentiert:** Community-bestätigte lesende Kompatibilität mit
  LT-ZIM V1.3 und BDE Comfort V03.7.9B00. Die Dokumentation unterscheidet bestätigte
  Anzeigen von noch ungeprüften Wärmepumpen- und Ventilzuständen.
- **Auswertung abgesichert:** Minimale P1-/FWT-Telegramme sichern Decodergrenzen
  und unterschiedliche Lüfterkennlinien ab. Offline-Werkzeuge erkennen die
  beobachteten langen Metadatenantworten; daraus entstehen keine neuen Sensoren.
- **Belegstand aktualisiert:** Bedienfolgen, Auto/manuell und offene
  Schaltzustände sind mit Gegenbeispielen dokumentiert. Keine neuen
  Anlagenbefehle oder automatische Steuerung.

Update von 0.12.0 ohne neue Konfigurationsmigration. Home Assistant ab 2026.9.

## 0.12.0 – Heizräume und erweiterte Gerätediagnose

Erste stabile Veröffentlichung der 0.12-Reihe. Gegenüber 0.11.0 enthält sie:

- **Optionale Heizräume:** Vorhandene Schalter und Leistungssensoren beliebiger
  Hersteller zu Räumen verknüpfen, optional mit Thermostat, Temperatur und
  Luftfeuchtigkeit. Jeder Raum erhält einen eigenen HA-Untereintrag und ein
  virtuelles Gerät mit Bereichszuordnung. Bestehende Thermostate regeln weiter;
  die Integration schaltet keine Heizelemente. Fehlende oder veraltete
  Leistungsmessungen ergeben unbekannten Heizbetrieb.
- **Gerätezeit:** Optionale Anzeige und manuell ausgelöster Zeitabgleich.
  Ein Tastendruck sendet einmalig eine Kalenderkorrektur; es gibt keine
  automatische Synchronisierung oder Wiederholungsversuche. Die Korrektur kann
  den aktuell wirksamen Zeitraum eines vorhandenen Schaltplans ändern.
- **Übersichtlichere Geräteinformationen:** Technische Werte unter Diagnose,
  Detailwerte bei neuen Installationen standardmäßig deaktiviert. Bestehende
  Identitäten und Aktivierungseinstellungen bleiben erhalten.
- **BDE-Vergleich:** Optionaler Schaltzustand **MV-Heizen/Kühlen**, anhand von
  Anzeigevergleichen und einem gefilmten Wechsel an einer Anlage belegt.
  Unbekannte Telegrammwerte und veraltete Daten ergeben „Nicht verfügbar“.
  Die Ventilanzeige ist keine Anzeige aktiver Kühlung.
- **Gezieltere Aufnahmen:** Zusätzlich zu Verdichterstarts und -stopps lösen
  Wechsel des experimentellen Statusbits 28 Ereignisaufnahmen aus. Optionale
  Diagnoseentitäten zeigen die Rohbits 8, 9 und 28 ohne bestätigte Heiz-/Kühl-
  oder Abtaubedeutung. Alle Aufnahmen bleiben passiv und speicherbegrenzt.
- Aktualisierte deutsche und englische Dokumentation, Herstellerinformationen
  und abgerundete Integrationsicons.

### Installation und Upgrade

Home Assistant **ab 2026.9** erforderlich. **0.12.0** regulär über HACS
installieren; Vorabversionen müssen dafür nicht aktiviert sein. Auch von allen
0.12-Betaversionen ist ein direktes Update möglich.

Vor dem Update ein HA-Backup erstellen und benötigte Mitschnitte herunterladen;
Aufnahmen liegen nur im Arbeitsspeicher. Anschließend Home Assistant neu starten.
Den bestehenden Integrationseintrag behalten. Beim Wechsel von vor 0.12.0b3 wird
das Konfigurationsformat auf Version 2 migriert; ein Downgrade auf diese älteren
Versionen erfordert das vorherige Backup. Ab 0.12.0b3 ist keine weitere Migration
nötig. Raumkonfigurationen und Entitätsidentitäten bleiben erhalten.

Die stabile Freigabe erweitert nicht die bestätigte Hardwarekompatibilität.
PTC-Wohnen, MV-Vorwärme und eine allgemeine Erkennung von Heizen/Kühlen/Abtauen
bleiben offen. Experimentelle Diagnosebits bleiben ausdrücklich experimentell.

## 0.12.0b9 – BDE-Schaltzustand MV-Heizen/Kühlen (Beta)

- Neue lesende Diagnoseentität **MV-Heizen/Kühlen** mit Ein-/Aus-Anzeige wie
  am BDE. Die Zuordnung ist anhand von Anzeigevergleichen und einem gefilmten
  Wechsel an einer Anlage belegt; andere Anlagen und Firmwarestände sind noch
  nicht bestätigt.
- Die Entität ist standardmäßig deaktiviert. Nach dem Update auf der
  PROXON-Geräteseite unter den deaktivierten Entitäten aktivieren.
- Unbekannte Telegrammwerte, veraltete Daten und Verbindungsabbrüche ergeben
  „Nicht verfügbar“. Die Entität sendet keine Abfragen oder Steuerbefehle.
- Die Ventilanzeige ist **keine Anzeige aktiver Kühlung**: Sie kann nach dem
  gemeldeten Verdichterstopp weiterhin eingeschaltet bleiben.
- Grenzen für PTC-Wohnen, MV-Vorwärme und weitere Statusbits dokumentiert.
  Für diese ungeklärten Schaltzustände werden keine neuen Entitäten angelegt.

Bestehende Entitätsidentitäten, Raumkonfigurationen und Einstellungen bleiben
erhalten. **0.11.0 bleibt die stabile Version.**

In HACS Vorabversionen aktivieren und **0.12.0b9** installieren. Benötigte
Diagnoseaufnahmen vor dem Neustart herunterladen, anschließend Home Assistant
neu starten.

## 0.12.0b8 – Abgerundete Icons und ergänzte Dokumentation (Beta)

- Integrationsicon und Logo erhalten geglättete, transparente Rundungen an den
  äußeren Ecken. Motiv, Farben und Auflösung bleiben unverändert.
- Herstellerangaben für die angefragte P-Serie-Generation dokumentieren:
  keine Modbus-Nachrüstung, keine Unterstützung externer HESP-Auswertung,
  Grenzen der T300-Anbindung und erwarteter Zeitverlust nach Stromunterbrechung.
- Den abgeschlossenen passiven Versuch ohne BDE einschließlich Wiederherstellung
  und Aussagegrenzen beschreiben. Dabei wurde kein Steuerbefehl gesendet.
- Quellen, unabhängige Beobachtungen und fehlende Logo-Freigabe klar unterscheiden.

Keine Änderungen an Protokolldecoder, Entitätsidentitäten, Raumkonfiguration oder
Steuerfunktionen. **0.11.0 bleibt die stabile Version.**

In HACS Vorabversionen aktivieren und **0.12.0b8** installieren. Vor dem Neustart
benötigte Diagnoseaufnahmen sichern. Anschließend Home Assistant neu starten und
bei unverändertem Icon die Oberfläche vollständig neu laden; Bilder können
zwischengespeichert sein. Bestehende Einstellungen bleiben erhalten.

## 0.12.0b7 – Gezieltere automatische Diagnose

- Automatische Ereignisaufnahmen erfassen jetzt zusätzlich das Ein- und Ausschalten des experimentellen Statusbits 28 (`0x0208`). Dadurch können Vorgänge mitten im Verdichterlauf untersucht werden. Die Bedeutung als Abtausignal ist noch nicht bestätigt.
- Verdichterstart und -stopp bleiben Auslöser. Alle Ereignisse teilen weiterhin bis zu drei Minuten Vor- und Nachlauf und höchstens vier gespeicherte Aufnahmen. Weitere Ereignisse innerhalb eines laufenden Fensters verlängern es nicht.
- Die vorhandene Aktivierungseinstellung bleibt erhalten. Die Aufnahme funktioniert unabhängig davon, ob die experimentelle Bit-Entität aktiviert ist, und sendet keine Abfragen oder Steuerbefehle.
- Einrichtung und Dokumentation kennzeichnen das Projekt deutlicher als unabhängige Community-Integration.
- Für die Entwicklung gibt es eine Offline-Prüfung vollständiger Metadatenantworten. Sie ergänzt keine neuen Sensoren oder aktiven Busabfragen.

Nach dem Update Home Assistant neu starten. Falls noch nicht aktiviert: in den Integrationsoptionen **Automatische Ereignisaufnahme** einschalten. Bereits gespeicherte Aufnahmen vorher als Diagnose herunterladen; sie liegen nur im Arbeitsspeicher und gehen beim Neustart verloren.

Validierung: 270 Tests einschließlich Aufnahmegrenzen, Wiederverbindungen, ungültiger Telegramme, passivem HA-Lebenszyklus und Upgradeprüfungen; Ruff-Prüfung erfolgreich.

## 0.12.0b6 — Lesbare HACS-Übersicht und Updatehinweise (Beta)

- HACS-Einstiegsseite kürzen: klare Abschnitte und Listen statt breiter Tabelle,
  großem Logo und vollständiger Anleitung auf einer Seite.
- Vollständige Anleitung separat erhalten. Dokumentationslinks in der README
  als vollständige GitHub-Adressen angeben, damit HACS sie nicht falsch umschreibt.
- Beta-Auswahl, regelmäßige Updateprüfung und Unterschied zwischen Updateanzeige,
  Installation und Pushnachricht erläutern.

Keine Änderung an Messwerten, Steuerfunktionen, Identitäten oder Raumkonfiguration.
**0.11.0 bleibt stabil.** Für die neue HACS-Ansicht 0.12.0b6 installieren;
HACS kann die README der installierten Version anzeigen. Vor dem nötigen
HA-Neustart wichtige Mitschnitte sichern. Es gibt keine neue Datenmigration.

## 0.12.0b5 — Experimentelle Statusbits für BDE-Vergleiche (Beta)

- Drei zunächst deaktivierte Diagnoseentitäten für Bits 8, 9 und 28 von
  Statuswort 0x0208 ergänzen. Neutrale Namen; keine unbestätigte Heiz-/Kühl-,
  PTC- oder Ventilinterpretation.
- Rohbytes, Statuswort, Telegrammkennung und Empfangszeit als Attribute anzeigen.
  Bei fehlenden/veralteten Daten oder Verbindungsabbruch nicht verfügbar.
- Bisherige Luftstufen-Zuordnungen, Entitätsidentitäten und Einstellungen erhalten.
  Die reine Bitansicht akzeptiert auch bislang nicht interpretierte Statuswörter;
  sie aktualisieren weiterhin keine unbestätigte Regler-Luftstufe.
- Deutsche Anleitung für zeitgleiche Vergleiche mit dem BDE ergänzen.

### Update und Prüfung

Backup erstellen, benötigte Mitschnitte herunterladen, **0.12.0b5** über HACS
installieren und HA neu starten. Gewünschte experimentelle Entitäten auf der
Geräteseite aktivieren. Es werden keine Steuerbefehle gesendet.

261 automatisierte Tests einschließlich aufgezeichneter Übergänge, Prüfsummenfehler,
Datenalter, Verbindungsabbruch und Upgrade bestanden; Ruff-Prüfungen ebenfalls.
Die physikalische Bedeutung der Bits bleibt unbestätigt. **0.11.0 bleibt stabil**.
Bei Wechsel von vor 0.12.0b3 gilt weiterhin die Migration auf Konfigurationsformat 2;
ein Zurückwechseln erfordert das Backup vor der Migration.

## 0.12.0b4 — Übersichtliche Gerätediagnose und deutsche Dokumentation (Beta)

- Interne Temperaturen, Lüfter-/Verdichterdrehzahlen und Filterrestlaufzeit der
  Diagnose zuordnen. Interne Temperaturen, Drehzahlen und rohen Kalender bei
  Neueinrichtungen zunächst deaktivieren; weiterhin einzeln aktivierbar.
- Deutsche Drehzahlbezeichnungen vereinheitlichen. Bestehende Entitäts-IDs,
  eigene Namen und Aktivierungseinstellungen bleiben erhalten. Der Sensor
  „Verdichter läuft“ arbeitet auch bei deaktivierter Drehzahlentität weiter.
- README, Nutzeranleitungen und Versionshinweise auf Deutsch vereinheitlichen.
  Englischen Einstieg ergänzen und englische Entwicklerreferenzen klar trennen.
- Ergebnis der Suche nach Geräte-/Firmwarekennungen dokumentieren. Es wird keine
  unbestätigte automatische Geräteerkennung ergänzt.

### Update und Prüfung

Vor dem Update ein HA-Backup erstellen und benötigte Mitschnitte exportieren.
In HACS **0.12.0b4** auswählen, installieren und Home Assistant neu starten.
Bestehende Einträge und Räume behalten. Bisher aktive Detailwerte bleiben aktiv;
bei Bedarf nach Prüfung ihrer Verwendung manuell deaktivieren.

Beim Wechsel von Versionen vor 0.12.0b3 gilt weiterhin die Migration auf
Konfigurationsformat 2; ein Zurückwechseln benötigt das Backup vor der Migration.

260 automatisierte Tests einschließlich Update ab 0.8.0 bestanden; Ruff-Code-
und Formatprüfung ebenfalls. Die praktische Raumabnahme bleibt offen.
Dies ist eine Vorabversion; **0.11.0 bleibt die stabile Version**.

## 0.12.0b3 — Native Einrichtung von Heizräumen (Beta)

- Jeder Heizraum erscheint als nativer HA-Untereintrag mit eigenen Aktionen zum
  Hinzufügen, Konfigurieren und Löschen. Aufnahmeoptionen bleiben getrennt.
- Die Einrichtung besteht aus drei Schritten: Raum/Heizelemente, optionale
  Verknüpfungen und Messwerteinstellungen. Erst der letzte Schritt speichert.
- Vorhandene Beta-Räume werden automatisch migriert. Geräte-/Entitäts-IDs,
  Namen, Bereiche, Quellenverknüpfungen, deaktivierte Entitäten und Aufnahmeoptionen bleiben erhalten.
- Raumänderungen bleiben lesend und unabhängig von Gateway-Verbindung und
  laufenden Aufnahmen. Bestehende Thermostate schalten weiterhin selbst.

### Update

Vorher ein HA-Backup erstellen. **0.12.0b3** über HACS installieren und HA neu
starten. Benötigte Mitschnitte vorher exportieren; sie liegen nur im Arbeitsspeicher.
Vorhandene Räume müssen nicht neu angelegt werden.

Neue Räume unter **Einstellungen → Geräte & Dienste → PROXON HESP → Heizraum
hinzufügen** anlegen. Bestehende Räume direkt am Untereintrag konfigurieren.
**Konfigurieren** am übergeordneten Eintrag enthält nur noch Aufnahmeoptionen.

Das gespeicherte Konfigurationsformat steigt von Version 1 auf 2. Ältere
Integrationsversionen können es nicht laden; ein Zurückwechseln erfordert das Backup vor der Migration.

260 automatisierte Tests bestanden, einschließlich Registry-Migration,
Hinzufügen/Bearbeiten/Löschen, Abbruch und Erhalt von Aufnahmen.
Dies bleibt eine Vorabversion; **0.11.0 bleibt die stabile Version**.

## 0.12.0b2 — Bereichszuordnung der Heizräume korrigiert (Beta)

- Den ausgewählten HA-Bereich auch dann zuweisen, wenn HA das virtuelle Gerät
  bereits vor der Synchronisierung der Raumoptionen registriert.
- Gespeicherte Bereiche bei bisher nicht zugeordneten Geräten wiederherstellen.
  Abweichende manuelle Zuordnungen bleiben erhalten. Zum dauerhaften Entfernen
  auch die Bereichsauswahl in der Raumkonfiguration löschen.
- Raumidentitäten, verknüpfte Quellgeräte, Thermostatregelung und Aufnahmen erhalten.

### Update

**0.12.0b2** über HACS installieren und HA neu starten. Benötigte Mitschnitte
zuvor exportieren. Räume müssen nicht neu angelegt werden; gespeicherte
Bereichsauswahlen werden automatisch angewendet.

Zwei Regressionstests prüfen die Registrierungsreihenfolge und Wiederherstellung.
Dies bleibt eine Vorabversion; **0.11.0 bleibt die stabile Version**.

## 0.12.0b1 — Heizräume und optionaler Gerätezeitabgleich (Beta)

Vorabversion für erste Installationstests. **0.11.0 bleibt die stabile Version.**

### Heizräume

- Optionale Räume über die Integrationsoptionen einrichten, jeweils mit virtuellem
  HA-Gerät und optionaler Bereichszuordnung.
- Vorhandene Schalter, Leistungssensoren, Thermostate und Temperatur-/Feuchtesensoren
  beliebiger Hersteller verknüpfen. Mehrere Heizelemente pro Raum sind möglich.
- Erreichbarkeit, Schaltzustand, vollständige Heizleistung und elektrischen
  Heizbetrieb oberhalb einer einstellbaren Schwelle anzeigen. Fehlende, ungültige,
  wiederhergestellte oder veraltete Messwerte bleiben unbekannt, niemals pauschal 0 W.
- Bestehende Thermostate regeln weiter; die Überwachung schaltet nichts.
  Raumänderungen erhalten Quellgeräte und laufende Aufnahmen. Umbenannte
  registrierte Quellen behalten ihre Verknüpfungen.

### Gerätezeit

- Optionalen lokalen Kalendersensor und zunächst deaktivierte Schaltfläche für
  manuellen Zeitabgleich in der HA-Zeitzone ergänzen. Die einzige HESP-Schreibaktion
  sendet ein Kalendertelegramm und wartet auf Rückmeldung der Steuerung.
  Keine automatische Wiederholung und kein Zeitabgleich beim Start.
- An einer LT-ZIM V1.6 / PTC 4× V1.2 / BDE Comfort am Display bestätigt.
  Andere Revisionen und Speicherung nach Stromausfall sind unbestätigt.
  Die Kalenderkorrektur kann die aktive Phase eines bestehenden Zeitprogramms ändern.

### Kompatibilität und Installation

Benötigt **HA ab 2026.9**. Bestehende Identitäten, Einstellungen und Thermostatregelung
bleiben erhalten. Neue Räume sind optional.

In HACS über **Erneut herunterladen** die Version **0.12.0b1** wählen und
gegebenenfalls Vorabversionen zulassen. Vor HA-Neustart benötigte Mitschnitte
exportieren. In dieser Version zunächst einen Raum über **Konfigurieren →
Heizräume verwalten → Raum hinzufügen** einrichten.

Automatisiert geprüft: Raumlebenszyklus, fehlende/veraltete Werte, Quellenumbenennung,
Update ab 0.8.0 und begrenzte Kalenderschreibzugriffe. Die praktische Abnahme der
Raumüberwachung steht aus. Erreichbarkeit beweist keine zentrale Heizfreigabe;
Raumverbrauch klassifiziert weder zentralen Heiz-/Kühlbetrieb noch Abtauen.

Siehe [Heizräume](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.12.0b1/docs/ROOMS.md)
und [Zeitabgleich](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.12.0b1/docs/CLOCK_SYNC.md).
Die verlinkten Dateien zeigen den damaligen Dokumentationsstand.

## 0.11.0 — Fortlaufende Ereignisaufnahmen

- Automatischen Vorlauf bei Verdichterereignissen auf 180 Sekunden erweitern;
  Nachlauf bleibt 180 Sekunden. Speichergrenzen gelten weiterhin.
- Die vier jüngsten Ereignisaufnahmen behalten, beim nächsten Fenster die älteste
  ersetzen und Aufnahme-/Ersetzungszähler anzeigen. Vorhandene Löschaktion löscht
  alle Ereignisse; manuelle Mitschnitte bleiben unabhängig.
- Grenze je Aufnahme auf 16.384 Blöcke, Vorlaufpuffer auf 512 KiB / 8.192 Blöcke
  erhöhen, damit kleine TCP-Blöcke besser aufgenommen werden können.
- Frühere Aufnahmen mit exportieren. Inventarisierung, Wiedergabe und Vergleich
  unterstützen `--event --event-index 0` für das älteste Fenster;
  `--event` allein wählt weiterhin das jüngste.
- Alle 60 Entitätsidentitäten und Einstellungen erhalten. Rotation klassifiziert
  weiterhin keinen Heiz-/Kühl-/Abtau- oder PTC-Zustand.

### Update und Prüfung

0.11.0 über HACS installieren, bestehenden Eintrag behalten und HA neu starten.
Benötigte Mitschnitte vorher herunterladen. Die automatische Aufnahmeoption
bleibt erhalten; gegebenenfalls unter **Einstellungen → Geräte & Dienste →
PROXON HESP → Konfigurieren** aktivieren. Nach den Übergängen Diagnosedaten
herunterladen; Löschen zwischen Ereignissen ist nicht mehr nötig.

197 Tests sowie Ruff-Code- und Formatprüfung bestanden. Geprüft wurden Update
ab 0.8.0, Ersetzen alter Fenster, fortlaufender Vorlauf, kleine TCP-Blöcke,
unabhängige manuelle Aufnahmen und Offline-Auswahl. Praktische Geräteabnahme steht aus.

## 0.10.0 — Automatische Aufnahme von Verdichterereignissen

- Standardmäßig aktiven Sensor für Verdichterrotation aus gültiger Drehzahl
  ergänzen: über 0 rpm ein, bei 0 rpm aus. Fehlende, veraltete oder getrennte
  Telemetrie bleibt nicht verfügbar; ungültige Telegramme aktualisieren nichts.
- Optionale passive Ereignisaufnahme mit bis zu 60 Sekunden Vorlauf und
  180 Sekunden Nachlauf bei frischem Start-/Stoppübergang ergänzen.
  Erste Aufnahme bis zum ausdrücklichen Löschen behalten; Status und
  Lösch-/Bereitschaftsaktion bereitstellen.
- Manuelle Aufnahme unabhängig halten; separater Diagnoseexport und
  `--event` für Inventarisierung, Wiedergabe und Vergleich. Beide Aufnahmen sind begrenzt.
- 57 bestehende Identitäten und Einstellungen erhalten, drei Entitäten ergänzen (60 insgesamt).
- Keine Heizen/Kühlen/Abtauen/PTC-Klassifikation aus Rotation, Betriebsart oder Temperaturdifferenzen.

### Update und Prüfung

0.10.0 über HACS installieren, Eintrag behalten und HA neu starten. Aufnahmen
vorher exportieren. Unter **Konfigurieren** die automatische Ereignisaufnahme
aktivieren. Bei fertiger Aufnahme Diagnose herunterladen, anschließend löschen
und erneut für das nächste Ereignis bereitstellen.

185 Tests bestanden: Update ab 0.8.0, begrenzter Vor-/Nachlauf, ungültige und
fragmentierte Telegramme, Verbindungsabbruch, unabhängige manuelle Aufnahme und
Offline-Auswahl. Ruff-Code- und Formatprüfung bestanden. Offline-Wiedergabe von
23 Aufnahmen erkannte den enthaltenen Verdichterstopp. Praktische Abnahme dieser Version steht aus.

## 0.9.1 — Regler-Luftstufe im Ofenbetrieb

- Die am Display mit Stufe 3 verglichenen Statuswörter `8000921A` und `8000931A`
  erkennen. Zuvor verwarf die optionale Diagnose diese Wörter und wurde nach
  Ablauf der Aktualitätsfrist nicht verfügbar.
- Nur vollständige bestätigte Wörter zulassen. Keine PTC-, Ventil- oder Heizinterpretation ergänzen.
- Alle 57 Identitäten, Einstellungen und passiven Betrieb erhalten.

### Update und Prüfung

0.9.1 über HACS installieren, Eintrag behalten und HA neu starten. Mitschnitte
vorher exportieren. 174 Tests bestanden, darunter Fragmentierung an jeder
Streamposition, Ablehnung unbekannter Wörter, HA-Aktualisierung und bestehende
Upgrade-/Lebenszyklusprüfungen. Ruff-Code- und Formatprüfung bestanden.
Offline-Wiedergabe erkennt beide neuen Wörter; andere unbekannte bleiben abgelehnt.

## 0.9.0 — Aufnahme- und Verbindungsdiagnose

- Aktiven Aufnahmestatus mit tatsächlicher Dauer, Start/Stopp, Größe und getrennten
  Abschlussgründen für Zeit-, Byte-, Blocklimit und Verbindungsabbruch ergänzen.
- Dauer auf 30–600 Sekunden einstellbar machen (Standard 120). Änderungen gelten
  für die nächste Aufnahme ohne Neuladen, Verbindungswechsel oder Datenverlust.
- Optionale TCP-Verbindungsdiagnose und Zeitpunkt des letzten gültigen unterstützten Werts ergänzen.
- Exportformat 2 mit tatsächlicher Dauer, Stoppzeit, Version und Profil ergänzen.
  Blockformat bleibt gleich; alte Exporte bleiben offline auswertbar.
- 54 bisherige Identitäten und Einstellungen erhalten, drei Diagnosen ergänzen.
  Aufnahme bleibt passiv und auf 1 MiB / 4.096 Blöcke begrenzt.

### Update und Prüfung

Mitschnitte vorher herunterladen, 0.9.0 über HACS installieren und HA neu starten.
Eintrag behalten. Ohne Änderung gilt weiterhin 120 Sekunden.

170 Tests bestanden, darunter Update ab 0.8.0, Timerabschluss ohne Busverkehr,
Erhalt von Optionen und Ressourcenfreigabe. Ruff-Code- und Formatprüfung bestanden.
Simulierte Prüfungen belegen keine Kompatibilität mit jeder Hardwarevariante.

## 0.8.0 — Lesende Telemetrie und passive Diagnose

Diese Version entfernt die experimentellen Solltemperatur-Schreibaktionen.
Die Integration empfängt bestehenden Busverkehr ohne HESP-Abfragen oder Steuerbefehle.

- Alle 54 Sensor-, Binärsensor- und Aufnahmeentitäten mit Identitäten,
  Nutzereinstellungen und bisheriger Dekodierung erhalten.
- Passives Starten, Stoppen und Löschen von Aufnahmen sowie gewöhnliche Diagnose erhalten.
- Experimentellen Sender, Vorbereitungs-/Bestätigungszustand und spezielle Schreibtest-Diagnose entfernen.

### Update von 0.7.x

Benötigte Mitschnitte herunterladen, über HACS auf **0.8.0** aktualisieren und HA
neu starten. Bestehenden PROXON-Eintrag behalten; kein Neuanlegen erforderlich.

`proxon_hesp.prepare_target_temperature_test` und
`proxon_hesp.send_target_temperature_test` sind entfernt; gespeicherte Aufrufe
löschen. Der Diagnoseabschnitt `target_temperature_test` entfällt ebenfalls.
`application_bytes_sent` bleibt vorhanden und null. Diese Version enthält keine
Ersatz-Schreibaktion und keine Heizungs-/Lüftersteuerung.

### Prüfung

Zur Veröffentlichung bestanden 150 Tests sowie Ruff-Code- und Formatprüfung.
Geprüft wurden Aufnahmetasten, Wiederverbindung, Neuladen/Entladen, Identitäten,
eigene Namen, entfernte Testaktionen und das Ausbleiben von Nutzdaten-Schreibzugriffen.
Simulierte Datenströme belegen keine Kompatibilität mit jeder Hardwarevariante.
Aktuelle Entwicklungsprüfungen: [CONTRIBUTING.md (Englisch)](CONTRIBUTING.md).

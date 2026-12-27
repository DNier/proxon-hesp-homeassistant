# P2-Bedienung über Home Assistant prüfen

**Ausgangsstand 0.18.1 · Prüfplan für die P2 bis 1.0**

Für die vier BDE-Funktionen liegen 21 Änderungen über ein separates
Testprogramm vor. Der Bedienweg in Home Assistant (HA) wurde offline geprüft.
Der folgende Gerätetest steht aus. Dieser Plan erteilt keine Freigabe für
Gerätezugriffe, Installation oder Veröffentlichung.

## Was 0.18.1 anbietet

Die [Referenzanlage](COMPATIBILITY.md) hat eine LT-ZIM V1.6, ein PTC-Modul
4× V1.2 und ein angeschlossenes BDE Comfort V03.6.07A0. Die Auswahl des
HESP-Profils `lt_zim_16_observed` und der P2-Anzeige ersetzt keine
Geräteprüfung. Auch FWT-Geräte nutzen dieses Profil. Für sie ist die
P2-Bedienung nicht belegt.

Die vier Freigaben sind anfangs ausgeschaltet. Jede Funktion hat einen
eigenen Schlüssel. Er ist Teil der eindeutigen Kennung
`<entry.unique_id>_<Schlüssel>`. Die sichtbare Entitäts-ID kann abweichen.

| HA-Typ und Freigabeschlüssel | Bedienung über HA | Direkter BDE-Punkt | Regelmäßige Meldung |
|---|---|---|---|
| `select` · `bde_control_mode` | Komfort ↔ Eco Winter bei angeforderter und gespeicherter Eco-Stufe 3 | `0191`, vorher `0196` prüfen | `020A` |
| `select` · `bde_control_eco_level` | Eco Winter, feste Stufe 2 ↔ 3 | `0196` | `00E1` (Anforderung) |
| `number` · `bde_control_target` | Zentraler Sollwert in Komfort, 20,5 ↔ 21,0 °C | `0194` | `0227` |
| `switch` · `bde_control_boost` | Intensivlüftung in Komfort, Aus ↔ Ein | `019A`, vorher `0195` auf 30 Minuten prüfen | `01F8` Bit 6 und `00E1` |

Alle vier benötigen frische Werte, Verdichterstillstand und das Ventilwort
`25000000`. Für den Sollwert gelten 20,5–22 °C Raumtemperatur und Stufe 3.
Die übrigen Funktionen setzen 21,0 °C Solltemperatur voraus. Während der
Intensivlüftung sind die anderen drei Funktionen gesperrt. Beginnt der
Verdichter zu laufen, ist auch das Ausschalten über HA gesperrt.
Jeder Auftrag betrifft genau eine Einstellung.
[Bedingungen und Bestätigung in 0.18.1 (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.18.1/docs/BDE_CONTROLS_UI.md)

## Was für den Ausbau noch zu belegen ist

- Für **alle fünf Betriebsarten** einschließlich Eco Sommer, Ofen und Aus
  den Wechsel über HA und die Rückkehr prüfen. Pro Betriebsart die am BDE
  erlaubten Sollwerte, Grenzen und Schritte sowie die erhaltenen Einstellungen
  festhalten.
- In **Eco Sommer und Eco Winter** bietet das [BDE (Englisch)](DATA_POINTS.md#fan-selection-depends-on-operating-mode)
  die Stufen 1–4 und Auto. Für `0196` sind bisher nur 2 und 3
  in Eco Winter belegt. Auto bei gleicher wirksamer Stufe mit der festen
  Auswahl vergleichen und einen Zeitplanwechsel beobachten. Das Wochenprogramm
  wird am BDE bearbeitet. Eine feste 4 ist keine Intensivlüftung.
- Für **Wärmeelemente (PTC) und aktive Kühlung** fehlen gesicherte Datenpunkte
  für die Freigaben. Beide einzeln am BDE vergleichen, zurücklesen und beim
  Moduswechsel nur auf ausdrückliche Auswahl ändern. Die [Schaltzustände](STATUS_EVIDENCE.md)
  belegen keine gespeicherte Freigabe. Das BDE-Feld `0191` für die Betriebsart
  ist von `118007/0191` auf einer anderen Route zu unterscheiden.
- Die Prüfung auf **30 Minuten Intensivlüftung** belegt weder das Verstellen
  der Dauer noch einen Countdown. In Komfort und Ofen die Dauer zwischen
  HA und BDE in beiden Richtungen prüfen. Auch manuellen Start am BDE,
  vorzeitiges und automatisches Ende prüfen. Eine Restzeitschätzung kenntlich
  machen und bei unklarem Start oder ungesicherter Dauer auch nach Neustart
  ausblenden. [Messgrenzen (Englisch)](CONTROL_EVIDENCE.md#targeted-offline-review-eco-auto-and-intensive-ventilation-timing)
- Der [Zeitabgleich](CLOCK_SYNC.md) hat eine eigene Freigabe.
  Die beiden Optionen für Zeitumstellungen und längere Empfangspausen
  sind offline geprüft. Der Nachweis einer tatsächlichen Rückkehr mit
  vollständigem Kalendervergleich am Display steht noch aus.

## Eco-Auswahl und Luftstufenvergleich

### Auswertung für 0.22

Die [Auswertung der Luftstufen](../tools/audit_bde_eco.py) behandelt jeden
Export separat. 313 passive Exporte enthalten 312 unterschiedliche, teils
überlappende Fenster. Aus 130 Vorkommen von `0196` bleiben nach Abgleich
der UTC-Empfangszeitpunkte 19 Antworten. Die älteren Teilstichproben in
den [BDE-Belegen](BDE_READBACKS.md#p2-fan-level-readbacks) überschneiden
sich damit. Die 310 zusätzlichen Ereignisexporte enthalten dasselbe Fenster
und werden separat betrachtet.

| Betriebsart | Intensivlüftung | Gespeichert laut `0196` | Anforderung `00E1` | Regler `0208` | Empfangszeitpunkte |
|---|---|---:|---:|---:|---:|
| Eco Winter | Aus | 2 | 2 | 2 | 4 |
| Eco Winter | Aus | 3 | 3 | 3 | 6 |
| Komfort | Aus | 3 | 3 | 3 | 8 |
| Komfort | Ein | 3 | 4 | 4 | 1 |

Beim Ein- und Ausschalten der Intensivlüftung zeigten die direkten
Antworten `019D` und `0192` vorübergehend unterschiedliche Stufen.
Die Abweichung ist eine Beobachtung. HA sendet keinen Ausgleichsbefehl.

Die [Wiedergabe mit verzögerter Verarbeitung](../tests/test_bde_eco_delivery.py)
prüft auch kurze Wechsel über Komfort und Eco Sommer bei durchgehend
angeforderter Stufe 3. Nach der Rückkehr zu Eco Winter bleibt die gespeicherte
Wahl offen, wenn die direkte Antwort bereits 30 Sekunden alt ist. Ein Auftrag
mit dieser unklaren Ausgangslage erzeugt weder einen Journaleintrag noch
Ausgangsdaten.

Der separate Heizlauf am 2. Dezember enthält keine direkte Antwort auf
`0196`. Die Feststufen 3 → 1 → 3 wurden im erneut geöffneten Menü bestätigt.
Bei der Wiedergabe der drei Haltephasen erkannte die Auswertung 14, 13
und 14 Anforderungsmeldungen. Die Reglerstufe blieb jeweils 3. Gezählt
wurden einzelne Meldungen, auch an den Grenzen vollständiger Umläufe.
Die Anzeige der gespeicherten Wahl blieb ohne direkten Beleg unbekannt.

### Eco Sommer mit Feststufe und Auto

Die [Auswertung](../tools/audit_bde_eco.py) erfasst zusätzliche Anforderungen
innerhalb eines Umlaufs getrennt. Sie zählt eine weitere `00E1` nach der
ersten Anforderung seit der letzten `01F8`, solange der Eco-Kontext frisch
ist. Ein Wechsel der Betriebsart oder eine widersprechende direkte Antwort
unterbricht den Vergleich. Die Anzahl ist kein Zähler für Bedienvorgänge.

Von 609 älteren Aufnahmefenstern enthielt eines fünf solche Anforderungen
in Eco Sommer. Sie führten von 4 über 3, 2 und 1 auf 4 und zurück auf 1.
Keine der 609 Aufnahmen enthielt eine Antwort auf `0196`. In den 313
passiven Exporten der neueren Stichprobe gab es keine solche Zusatzfolge.
Eine zusätzliche **identische** Anforderung ist ein simulierter Grenzfall.

Die vollständige ältere Aufnahme mit 2.142 Empfangsblöcken lief lokal durch
Home Assistant mit einem simulierten Gateway. Die folgende Tabelle zeigt
sechs Prüfpunkte nach der jeweiligen regulären Stufenmeldung.

| Abschnitt laut früherer Videosichtung | Anforderung und Reglerstufe | Intensivlüftung | Restzeit in HA |
|---|---|---|---|
| Feststufen 3, 2 und 1 | jeweils 3, 2 und 1 | Aus | 0 min |
| Feste 4, zwei aufeinanderfolgende Umläufe | jeweils 4 | Aus | 0 min |
| Auto mit wirksamer 1 | 1 | Aus | 0 min |

Die gespeicherte Wahl blieb an allen Prüfpunkten unbekannt. Die Restzeit
ist die Anzeige der Integration bei ausgeschalteter Intensivlüftung.
Eine unabhängige Ablesung des Gerätetimers fehlt. Zwischen Feststufe 1
und Auto lag die 4. Die [frühere Videosichtung](CONTROL_EVIDENCE.md#targeted-offline-review-eco-auto-and-intensive-ventilation-timing)
belegt die erneut geöffnete Auswahl bei Auto, für die gespeicherte 4 fehlt
diese Kontrolle. Das Originalvideo stand für diese Prüfung nicht zur Verfügung.

### Anzeige und Abbruch in Home Assistant

Die [Sensortests](../tests/test_bde_eco_observation.py) prüfen auch feste
4 ohne Intensivlüftung, gleiche Anforderung bei Feststufe und Wochenprogramm,
verzögerte Rückmeldungen in beiden Richtungen und verlorene Daten. Die
[Bedientests](../tests/test_bde_eco_action_ha.py) spielen 3 → 2 → 3 in
Eco Winter mit Vorabfrage, genau einem Stellbefehl je Änderung, Quittung,
zyklischer Bestätigung und direkter Rücklesung an einer Simulation durch.
Eine Gegenbedienung während der Speicherung des Auftrags bricht diesen
auch dann ab, wenn der alte Wert im selben Empfangsblock zurückkehrt.
Bei bereits passender Anforderung ohne Bestätigung von `0196` gibt HA
keine Erfolgsmeldung aus und sendet nichts.

Wiederholt sich die gleiche frische Anforderung in Eco Winter ohne neue
`01F8` dazwischen, verliert eine zuvor belegte Feststufe ihre Bestätigung.
Die Anforderung und die Reglerstufe bleiben getrennt sichtbar.
Eine neue Direktantwort kann einen neuen Auftrag ermöglichen. Sie kann
die [abgebrochene Folgeaktion](../tests/test_bde_followup_feedback.py)
auch im selben Empfangsblock nicht wieder freigeben. Die reguläre Folge
mit neuer `01F8` erhält die Bestätigung bis zu ihrem Ablauf.

Das Bedienfeld zeigt die angeforderte Stufe. Bei einer unbekannten
Ausgangsstufe würde HA für „nächste“ die erste Option und für „vorherige“
die letzte wählen, auch bei abgeschaltetem Umlauf. Beide Grenzfälle sind
mit und ohne Bestätigung durch `0196` geprüft. Der Sensor für die
gespeicherte Wahl und das Attribut `stored_level` bleiben davon getrennt.

Die [native Prüfung](../tools/check_p2_native.py) mit HA 2026.12.0 und
lokaler Gegenstelle prüft den Wechsel des Sensors für die gespeicherte
Wahl von unverfügbar zu unbekannt nach einem Neuladen und die Anzeige
nach einer einzelnen Antwort. Bei einer zusätzlichen identischen
Anforderung blieb die angeforderte 3 sichtbar. Die gespeicherte Wahl
wechselte auf unbekannt und mit neuer Direktantwort zurück auf 3.
Die alte Folgeaktion blieb gesperrt. Die Integration sendete dabei
keine HESP-Nutzdaten. Die Abnahme am Gerät steht aus.

### Automatischer Abgleich der Eco-Feststufe

Nach einem ungeklärten Auftrag kann eine von selbst eintreffende Antwort
auf `0196` die gespeicherte 2 oder 3 belegen. Dazu müssen auf derselben
gebundenen P2 bereits vor dieser Antwort Eco Winter, Intensivlüftung Aus,
die passende Anforderung und die passende Reglerstufe in einem vollständigen
Umlauf vorliegen. Starttelegramm, Antwort und anschließende reguläre Anfrage
müssen einzeln und in ihrem jeweiligen Zeitfenster eintreffen.

Danach müssen drei vollständige Umläufe mit demselben Zustand folgen.
Die Auswertung prüft den Zeitpunkt des Empfangs und der Verarbeitung
getrennt. Auch die gespeicherte Auswahl muss in HA noch frisch sein.
Die [Offline-Tests](../tests/test_bde_eco_passive_recovery.py) prüfen beide
Stufen, auch nach Entzug der Bedienrechte. Der Abgleich erteilt keine
Rechte und erhält das ursprüngliche Ergebnis. Fehlt der Nachweis, bleibt
der [manuelle Vergleich](DIAGNOSTICS.md#offene-p2-aufträge-ab-019) möglich.
Auch dafür müssen Betriebsart, Anforderung, Reglerstufe und Intensivmeldung
jeweils jünger als sechs Sekunden sein. Maßgeblich ist das erste empfangene
Byte der jeweiligen Meldung. Spätere Teilstücke halten den Vergleich nicht
offen. Der [Neustarttest](../tests/test_bde_eco_passive_recovery.py) prüft
auch den erneuten Abgleich nach frischen Rückmeldungen.

Eine zusätzliche lokale Prüfung mit Home Assistant 2026.12.0 verwendete eine
temporäre Konfiguration und drei getrennte Prozesse. Im ersten wurde ein
offener Auftrag von 3 auf 2 gespeichert. Im zweiten lieferte eine simulierte
P2 eine passende Antwort für 2 und die vollständige Folge. Beim dritten
Start waren der Abgleich und die ursprüngliche Auftragskennung erhalten.
Die Kennungen von Eintrag und Entitäten blieben gleich. Am lokalen Empfänger
kamen in allen drei Verbindungen zusammen null ausgehende Nutzbytes an.

In den 313 passiven Exporten enthielt kein Fenster die vollständige Folge
(`with_stored_eco_sequence` im [Aufnahmevergleich](../tools/audit_bde_recovery.py)).
Die 19 unterschiedlichen Empfangszeitpunkte von `0196` belegen daher
keine automatische Entsperrung im Betrieb. Für die spätere Geräteprüfung
bleibt offen, wann eine passende Antwort ohne zusätzliche Anfrage eintrifft.

### Fehlende Gerätebelege für die Pakete 10 und 11

1. In beiden Eco-Modi jede feste Wahl 1–4 und Auto separat mit erneut
   geöffnetem BDE-Menü, direkter Rücklesung, Anforderung und Reglerstatus
   vergleichen. Derzeit ist nur 2 ↔ 3 in Eco Winter für Bedienversuche
   vorbereitet. Für die HA-Abnahme ist auch dieser Wechsel noch offen.
2. Feststufe und Auto bei derselben angeforderten Stufe vergleichen, dann
   den nächsten Wechsel im vorhandenen Wochenprogramm abwarten. Die
   Bearbeitung des Programms bleibt am BDE.
3. Nach gesichertem Betriebsartwechsel die Rückkehr aus Komfort getrennt
   für gespeicherte 2 und Auto prüfen. Die Anzeige benötigt jeweils einen
   neuen Beleg. Für feste 4 prüfen, dass Intensivlüftung und Timer aus bleiben.

Für diese Schritte ist jeweils eine gesonderte Freigabe erforderlich.

## Betriebsart und zentrale Freigaben

### Was die Mitschnitte für 0.21 belegen

Aus 313 HA-Exporten ergeben sich 312 unterschiedliche passive Zeitfenster.
Sie überlappen sich. Nach Zusammenfassung gleicher UTC-Empfangszeitpunkte
bleiben drei Wechsel von Komfort zu Eco Winter und drei zurück. Für
einen Wechsel zählen beide benachbarten Empfangszeitpunkte. Eine Lücke von
mehr als 6,5 Sekunden oder eine unterbrochene Telegrammfolge trennt die
Beobachtungen. Die Auswertung fügt keine Dateien aneinander.

| Direkte Antwort `124000/0191/2` | Verschiedene Empfangszeitpunkte | Regelmäßige Meldung `118000/020A/2` unmittelbar davor und danach |
|---|---:|---|
| 3 · Komfort | 10 | Jeweils Komfort |
| 2 · Eco Winter | 7 | Jeweils Eco Winter |

Die direkte Antwort belegt die Betriebsart. Für die beiden gespeicherten
Freigaben ergibt sich aus den geprüften Signalen weiterhin keine eindeutige
Zuordnung.

- In den stabilen Abschnitten beider Betriebsarten blieb `118000/022C/2`
  auf 1. `118007/0191/2`, `118000/03B6/4` und Bit 11 von `118000/01F8/4`
  lagen jeweils bei 0. Die Bedienung der Freigaben wurde dabei nicht
  unabhängig dokumentiert.
- Die 310 zusätzlichen Ereignisaufnahmen enthalten byte- und zeitgleich
  dieselbe Aufnahme. In diesem einen Abschnitt wechselten
  `118007/0191/2` und `118000/03B6/4` bei gleichbleibendem Komfort
  von 1 auf 0. Das unterscheidet diese Werte von der Betriebsart.
  Unter den 71 vollständigen Runden zeigten die beiden Werte 46-mal
  gemeinsam 1, dann eine Runde lang 0 und 1 und zuletzt 24-mal gemeinsam 0.
  Stufe 3 und der Sollwert von 21 °C blieben gleich. Eine einzelne versetzte
  Meldung reicht nicht als Beleg für zwei getrennt bedienbare Freigaben.
- Frühere BDE-Bilder zeigen die Freigabefrage für Wärmeelemente beim
  Wechsel von Eco Sommer zu Ofen oder Eco Winter und die Kühlfrage bei
  der Rückkehr von Ofen zu Eco Sommer. Bei fünf älteren Mitschnitten
  folgte auf die 139 Meldungen zu `022C` jeweils nur eine leere Quittung.
  Die Dialoge belegen keine separat zurückgelesene gespeicherte Antwort.
  Auch [PTC-Wohnen und Ventile](STATUS_EVIDENCE.md) liefern dafür keinen Ersatz.

Für den [Vergleich](../tests/test_audit_bde_modes.py) zählt eine vollständige
Runde zwischen zwei Meldungen derselben Betriebsart. Jedes der vier Signale,
die angeforderte Stufe und der Sollwert müssen genau einmal gültig vorliegen.
Ein Wechsel zählt erst bei mindestens zwei aufeinanderfolgenden vollständigen
Runden je Zustand. Stufe, Sollwert und übrige Bits in `01F8` müssen dabei
gleich bleiben. In 2.011 zeitlich unterscheidbaren Komfort-Runden und
64 Eco-Winter-Runden gab es keinen solchen Wechsel. Damit ist weiter offen,
wo das BDE die beiden Freigaben meldet.

Die passive Auswertung ist mit `python -m tools.audit_bde_modes <Exportdatei> …`
wiederholbar. `--source event` prüft die gespeicherten Ereignisse getrennt.
`observed` zählt jedes Fenster, `distinct_windows` fasst identische
Empfangsblöcke einschließlich ihrer Zeiten zusammen. `distinct_utc` zählt
nur zeitlich eindeutige Beobachtungen. Die Ausgabe enthält keine Rohdaten.

### Verhalten der vier Signale beim Betriebsartenwechsel

Die [Auswertung](../tools/audit_bde_modes.py) zeigt unter
`transition_profiles` zwei vollständige Runden vor und sechs nach der
ersten geänderten `020A`-Meldung. Jede Runde beginnt mit der Betriebsart.
Alle vier Signale, Luftstufenanforderung und Sollwert müssen jeweils einmal
vorliegen. Eine widersprechende direkte Betriebsart, ein fehlender Wert,
eine Lücke oder ein weiterer Wechsel unterbricht den Vergleich.
Die [Tests](../tests/test_audit_bde_modes.py) decken auch verspätete
Änderungen und überlappende Aufnahmen ab.

Für **je zwei der drei** zeitlich unterscheidbaren Wechsel zwischen Komfort
und Eco Winter in jeder Richtung ist diese Folge in den 313 HA-Exporten
vollständig. `022C` blieb bei 1, die anderen drei Signale bei 0. Für den
jeweils dritten Wechsel fehlt die vollständige Folge. In keinem dieser
Fälle sind die gespeicherten Freigaben unabhängig bestätigt.

In den [609 älteren Aufnahmefenstern](#sollwerte-nach-betriebsart) gab es
beim Übergang Eco Sommer → Eco Winter zwei auffällige Treffer. Die kürzere
Aufnahme ist vollständig im Anfang der längeren enthalten. **Beide zeigen
denselben Heizstart.** Nach der ersten Wintermeldung blieb `022C` drei
Runden lang bei 1. Die erste 0 kam erst nach 15,281 Sekunden, gefolgt von
zwei weiteren Nullen. Die angeforderte Luftstufe und der Sollwert blieben
beim Signalwechsel gleich. In anderen Aufnahmen stand schon die erste
Probe nach diesem Betriebsartenwechsel auf 0.

Für den verzögerten Wechsel fehlt die zeitgleiche Beobachtung einer
Freigabe am BDE. Der Abstand beschreibt die Empfangsfolge. Er ist keine
Wartefrist, nach der eine Freigabe als erhalten gelten kann. Auch drei
zunächst unveränderte Meldungen reichen dafür nicht aus.

### Verhalten im Entwicklungsstand

Die [Vorprüfung](../custom_components/proxon_hesp/hesp/bde_mode.py)
unterscheidet die HA-Berechtigung von der Einstellung am Gerät.
Ein ausgelassener Wert bleibt erhalten. Ein ausdrücklich gewähltes Aus
ist eine eigene Vorgabe. Ein Wechsel benötigt einen belegten Ausgangszustand
und eine bestätigte Reihenfolge für genau diesen Übergang. Der Gegenweg
oder eine andere Kombination erfordert einen eigenen Nachweis.

Im [HA-Test](../tests/test_bde_mode_ha.py) bricht bereits der Wechsel
Komfort ↔ Eco Winter vor der ersten Leseanfrage ab. Der Nachweis beider
gespeicherten Freigaben fehlt. Der bisherige Eintrag, seine Rechte, die
Entitätskennung, laufende Aufnahmen und ein früheres Auftragsergebnis bleiben
bestehen. [Hinweis im Diagnoseexport](DIAGNOSTICS.md#betriebsart-und-freigaben)

Der [separate Test mit Home Assistant 2026.12.0](../tools/check_p2_native.py)
lädt die Integration in einer temporären Konfiguration. Ein lokaler Empfänger
simuliert zuerst Komfort, nach dem Neuladen Eco Winter. Der Test ruft
`select.select_option` in beiden Richtungen auf, prüft dieselbe Entitätskennung
und kontrolliert am Empfänger, dass HA in beiden Verbindungen null Bytes sendet.
Im zweiten Abschnitt widerspricht die direkte BDE-Antwort der noch angezeigten
Betriebsart. HA lehnt auch die erneute Wahl des angezeigten Wertes ab. Erst
nach einer neuen eindeutigen Meldung kann ein neuer Aufruf erfolgreich sein.
Der abgelehnte Aufruf bleibt für Folgeaktionen ungültig.

Eine weitere Gegenprobe startet mit einer bereits erfüllten Anforderung.
Die passende Antwort `0191` trifft in zwei getrennten Lesevorgängen ein.
Ihre Prüfsumme stimmt, der Empfangszeitpunkt ist uneindeutig. Selbst nach
einer späteren eindeutigen Meldung verweigert `require_bde_result` die
Folgeaktion des alten Auftrags. Erst ein neuer Aufruf kann sie freigeben.

Die [Tests vor Auftragsbeginn](../tests/test_bde_preflight_feedback.py)
prüfen außerdem Solltemperatur, Intensivlüftung, angeforderte und gemeldete
Luftstufe sowie unvollständige und gemeinsam eintreffende Daten. Die
[Tests für Folgeaktionen](../tests/test_bde_followup_feedback.py) decken
auch eine zwischenzeitlich geänderte gespeicherte Eco-Stufe ab.
Eine uneindeutige Antwort während der Reservierung beendet den betroffenen
Auftrag vor der ersten Anfrage. Die Intensivdauer betrifft nur die
Intensivlüftung. Eine unabhängige Eco-Auswahl bleibt in Komfort möglich.

Für das [Alter der Eingangswerte](../tests/test_bde_sample_age.py) zählt
der Empfang der ersten zugehörigen Bytes. Bei gemeinsam gelesenen Blöcken
dient die älteste Empfangszeit als vorsichtige Untergrenze für den
Empfangszeitpunkt. Sie qualifiziert kein Sendefenster. Das Warten in HA
verlängert die Gültigkeit von 30 Sekunden nicht. Ein neu empfangener Wert
im selben Lesevorgang wie das Ende eines alten Fragments behält seine
eigene Zeit, sofern sich die Eingänge unterscheiden lassen.

Die [Offline-Tests](../tests/test_bde_mode_change.py) verwenden ausdrücklich
simulierte Fälle für fünf Betriebsarten, beide Schalter einzeln und gemeinsame
Änderungen. Sie prüfen alle Rechte vorab und vor jedem weiteren Schritt.
Ein reservierter Schritt gilt erst nach erneuter Prüfung der Berechtigungen
und des Gerätezustands unmittelbar vor dem Stellversuch als begonnen.
Bei einem Abbruch davor bleiben alle noch ausstehenden Schritte ungesendet.
Eine Änderung am BDE beendet die Folge. Bei einer fehlenden oder widersprüchlichen
Rückmeldung bleiben bestätigte, unklare und ungesendete Schritte unterscheidbar.
Fehlt nur eine der beiden Freigaben, lautet der Abbruchgrund `missing`.
Bei einer gleichzeitig nachgewiesenen Abweichung hat `panel_change` Vorrang.
Es gibt keine Wiederholung oder Rückstellung. Für die Schalter und die
gemeinsame Bedienung fehlen weiterhin der Gerätevergleich und die Anbindung
an HA. Der Test erzeugt für sie keine Telegramme.

### Nächster Gerätevergleich nach gesonderter Freigabe

1. Zunächst rein visuell feststellen, ob sich die **gespeicherte** PTC- und
   Kühlfreigabe am BDE ablesen lässt. Ausgangsmodus, Sollwert, Luftstufe,
   Intensivlüftung und beide Werte dokumentieren. Eine Ja/Nein-Frage ohne
   Rückanzeige reicht nicht aus.
2. Für jede Freigabe separat in einer dafür vorgesehenen Betriebsart
   Ausgangswert, Gegenwert und Rückkehr vergleichen. Die Betriebsart und
   alle übrigen Einstellungen konstant halten. Die gespeicherte Auswahl
   erneut öffnen und mit der zeitlich zugehörigen Antwort abgleichen.
   Ohne unabhängige Referenz bleibt die Zuordnung offen.
3. Erst danach Komfort und Eco Winter bei ruhendem Verdichter, fester
   Eco-Stufe 3, 21 °C und ausgeschalteter Intensivlüftung in beiden
   Richtungen vergleichen. Für beide Freigaben jeweils Ein und Aus vor
   und nach dem Wechsel prüfen. Für Eco Sommer, Ofen und Aus eigene
   Übergänge einschließlich Rückkehr untersuchen. Bei Aus den Nachlauf
   und Wiederanlauf getrennt prüfen.
4. Vor dem HA-Versuch die erwartete Einstellung nach jedem Einzelschritt
   festhalten. Rückkehr nur unter eindeutigen Bedingungen im freigegebenen
   Ablauf. Bei abweichender Anzeige, Störung, Gegenbedienung oder
   Empfangsverlust stoppen und den aktuellen Stand am BDE klären.

## Offline-Ergebnis für 0.20

### Dauer und Restzeit

In 313 teilweise überlappenden HA-Exporten liegen 64 direkte Antworten
`124000/0195/1` vor. Nach Zusammenfassung gleicher UTC-Empfangszeitpunkte
bleiben zehn Antworten, jeweils mit dem Wert 30. Das vier Byte lange
`224000/0195` der Hauptplatine bleibt getrennt. Von sieben verschiedenen
beobachteten Starts haben vier im vorherigen Aus-Zustand eine solche Antwort
weniger als 30 Sekunden vor dem Start und einen durchgehend beobachteten Übergang zurück
zu Aus. Zwischen der ersten Ein- und der ersten folgenden Aus-Meldung liegen
rund 34 bis 49 Sekunden. Die tatsächlichen Schaltzeitpunkte liegen zwischen
den jeweiligen Meldungen. Diese kurzen Läufe belegen keinen Ablauf nach
30 Minuten und keine direkte Restzeitanzeige.

Alle zehn unterschiedlichen Antworten trafen bei zuletzt gemeldetem Aus
ein. Nur eine durchgehende Folge Ein → Aus → Ein ist in vier überlappenden
Exporten zu sehen. Für diese Folge fehlt die Vorwahl sowohl vor den beiden
Starts als auch während des ersten Laufs. Eine geänderte Vorwahl lässt sich
daraus noch keinem Folgelauf zuordnen.

Der Vergleich des [Laufberichts](DIAGNOSTICS.md#letzten-lauf-der-intensivlüftung-vergleichen)
mit der unabhängigen Archivauswertung ergab dieselben Zeitabstände für
alle 26 vollständigen Folgen in den 313 Exporten. Wegen der Überlappungen
blieben fünf verschiedene Aus-Zeitpunkte, vier mit vorangegangener
Dauerantwort. Bei allen 420 Ein-Meldungen blieb die Restzeit unbekannt.
Eine erfolgreiche HA-Bestätigung lässt sich aus einem Rohmitschnitt
allein nicht rekonstruieren.

Die [Tests des Laufberichts](../tests/test_bde_boost_run.py) prüfen auch
einen zweistündigen simulierten Lauf, verzögerte Verarbeitung mehrerer
Meldungen im selben Block und unterbrochenen Empfang. Beim [simulierten
HA-Auftrag](../tests/test_bde_ha_replay.py) bleiben die beim Start
bestätigten 30 Minuten im Abschlussbericht erhalten, auch wenn am
rechnerischen Ende noch Ein gemeldet wird. Für eine spätere Geräteprüfung
den Bericht nach jedem Lauf vor dem nächsten Start sichern und die
angezeigten Restzeiten sowie die Art des Endes getrennt festhalten.

Sechs ältere Aufnahmen vom 14. September wurden getrennt anhand der
archivierten Prüfsummen identifiziert und mit dem aktuellen Decoder
erneut ausgewertet. Alle 194.314 Bytes gehören zu 13.319 gültigen
Telegrammen. Von den 135 Meldungen auf `01F8` zeigten 92 Aus und 43 Ein.
Bei allen 43 blieb die Restzeit unbekannt. Die Aufnahmen enthalten weder
eine direkte Antwort auf `0195` noch einen bestätigten Start aus HA.

| Beobachtung | Empfang im Archiv |
|---|---|
| Stufenanforderung `3 → 4 → 3 → 2 → 1 → 4 → 1` | Alle 22 Meldungen von `01F8` zeigen Aus. Die Anforderung 4 allein belegt keine Intensivlüftung. |
| Zwei manuelle Stopps laut damaliger BDE-Sichtung | Anforderung 3 traf 896 bzw. 1.317 ms vor der ersten Aus-Meldung ein. |
| Automatisches Ende laut damaliger BDE-Sichtung | Anforderung 3 folgte 109 ms nach der Aus-Meldung. Zwischen erster Ein- und erster Aus-Meldung lagen rund 1.800,97 s. Start und Ende stammen aus getrennten Fenstern. |

Die frühere Sichtprüfung protokolliert außerdem eine Umstellung von 120
auf 30 Minuten während des Laufs. Auf der Übersichtsseite blieben 120
Minuten sichtbar, erst der nächste Start zeigte 30. Das ist eine Beobachtung
am Display. Die zugehörigen Mitschnitte belegen weder den Schreibweg
noch eine lückenlose Restzeit. Die [HA-Gegenproben](../tests/test_bde_boost_transitions.py)
bilden die Reihenfolgen mit synthetischen Telegrammen nach. Für das
Ein- und Ausschalten zählt die frische Meldung auf `01F8`. Aus dem
zeitlichen Abstand leitet HA keine Ursache für das Ende ab.

Zwei [Rechenproben](../tests/test_bde_boost_timing.py) vergleichen die
Rundung mit den damaligen Sichtnotizen. Die Anzeige von 120 Minuten
lag etwa 27,7 bis 44,8 Sekunden nach dem möglichen Start. Aufrunden
liefert in diesem Intervall 120, Abrunden 119. Beim 30-Minuten-Versuch
lag die beobachtete letzte Minute in einem Zeitfenster, das frühestens
9,1 Sekunden vor dem rechnerischen Ende beginnt und bis kurz nach der
ersten Aus-Meldung reicht. Vor dem rechnerischen Ende ergibt Aufrunden
noch eine Minute. Ab diesem Zeitpunkt bleibt die Restzeit bis zum
gemeldeten Aus unbekannt. Die Zwischenmeldungen dieser Rechenprobe sind
simuliert. Zwischen den beiden Originalfenstern fehlen rund 27 Minuten
und 25 Sekunden. Der tatsächliche Wechsel von zwei auf eine Minute am
BDE bleibt zu prüfen.

`python -m tools.audit_bde_boost <Exportdatei> …` wertet die lokalen
Aufnahmen einzeln aus. Unter `distinct_utc` stehen die über Dateien hinweg
zusammengefassten Beobachtungen. Die Auswertung verbindet keine Abschnitte
über einen Bruch im Datenstrom hinweg. Die Vorwahl ist dabei ein Hinweis.
Unter `preset_observations` stehen die Antworten nach Schaltzustand,
die letzte Antwort vor dem Start, während des Laufs und vor dem
nächsten Start. Unbestätigte Codes haben keine zugewiesene Einheit.
Die unterschiedlichen UTC-Zeitpunkte gelten je Zeile. Bei überlappenden
Fenstern kann derselbe Start mit und ohne Vorlauf erscheinen.
Die Zeilenzahlen dürfen deshalb nicht addiert werden.
Für die [optionale Anzeige in HA](DIAGNOSTICS.md#zeitstatus-und-sollwert)
genügt die zeitliche Nähe allein nicht.

Die Wiedergabe der gespeicherten Empfangsblöcke mit der aktuellen
Zeitprüfung ergab wieder 11.242 Meldungen auf `01F8`, davon 420 mit Ein.
Kein ausgewertetes Telegramm war über mehrere gespeicherte Blöcke verteilt.
Diese Exporte zeigen daher das reguläre Verhalten. Die [Tests mit dem
HA-Empfänger](../tests/test_bde_boost_delivery.py) teilen ein Telegramm
an jeder möglichen Bytegrenze und prüfen auch zusammengefasste und
verspätet verarbeitete Antworten. Empfangszeitpunkte der ursprünglichen
Netzwerkübergaben lassen sich aus den Exporten allein nicht rekonstruieren.

Die [Wiedergabe mit einem simulierten HA-Schalter](../tests/test_bde_ha_replay.py)
prüft direkte Rücklesung, regelmäßige Meldung, den ersten Minutenwechsel
und ein weiterhin gemeldetes Ein am rechnerischen Ende. Die
[Grenzfälle](../tests/test_bde_boost_timing.py) enthalten auch künstliche
Dauern für die Berechnung. Die Prüfung am Gerät bleibt auf die bekannte
Vorwahl von 30 Minuten beschränkt. Es gibt keinen Stellbefehl für die Dauer.

Nach dem begleiteten Nachweis aus Paket 4 und eigener Freigabe am BDE
eine zweite angebotene Vorwahl und die Rückkehr zur ersten vergleichen.
Für beide Vorwahlen Start, Zwischenstände, letzte Minute und automatisches
Ende mit der Anzeige abgleichen. Auch den manuellen Abbruch und eine geänderte
Vorwahl während eines Laufs getrennt prüfen. Bis dahin bleibt offen, wie genau
die Schätzung ist und wann eine geänderte Dauer am Gerät gilt.

### Zentraler Sollwert

Der Decoder erkennt in denselben Exporten sechs getrennte Empfangszeitpunkte
für `124000/0194/4`, jeweils drei bei 21,0 und 20,5 °C. Die
[HA-Simulation](../tests/test_bde_temperature_ha.py) prüft in Komfort den
Wechsel 21,0 → 20,5 → 21,0 °C, verspätete Meldungen, Gegenbedienung und
abweichende Rücklesung. Das Zahlenfeld folgt der regelmäßigen Meldung
`0227`. Weder die Quittung noch eine einzelne `0194`-Antwort ersetzt sie.
Raumthermostate und Zeitpläne bleiben unabhängig. Eine Bedienung über das
installierte HA mit gleichzeitigem Displayvergleich ist noch offen.

Im isolierten Home Assistant 2026.12.0 haben wir die steuerungsrelevanten
Daten und Originalantworten aus dem früheren Sollwertversuch mit einem
lokalen Gegenstück wiedergegeben. Der Abstand der 98 Telegramme je Umlauf
war simuliert. Die beiden Aufrufe von `number.set_value` waren getrennte
Aufträge. Für jede Richtung gingen eine Vorabfrage, ein Stellbefehl und
eine Rücklesung an das Gegenstück. Die regelmäßige Meldung `0227` traf
jeweils vor der direkten Rücklesung ein. Bis zur passenden Rücklesung blieb
der Auftrag offen. Eine erneute Wahl desselben Werts sendete nichts.

Beim ursprünglichen Rückweg gab es zusätzlich eine Vorabfrage ohne
anschließenden Stellbefehl. Die beiden erfolgreichen Folgen oben enthalten
diesen Abbruch nicht. Der [separate Abbruchtest](../tests/test_bde_temperature_ha.py)
unterbricht nach dem Lesen von 20,5 °C die erwartete Folge. Auch fünf weitere
vollständige Umläufe lösen keinen Stellbefehl aus.

Die [passive Diagnose](DIAGNOSTICS.md#zeitfenster-für-den-zentralen-sollwert)
erkannte in einer eigenen Simulation ohne Bedienrechte drei aufeinanderfolgende
Fenster für jede Richtung. Der Mitschnitt lief weiter, die Integration sendete
null Bytes. Das belegt die Auswertung bei vorgegebenen Zeitabständen.
Die Empfangszeiten des produktiven HA bleiben separat zu prüfen.

Zum Vergleich wurden die [35 parallelen Mitschnitte](#weshalb-die-ha-aufnahmen-kein-sendefenster-ergeben)
mit ihren ursprünglichen Empfangszeiten ausgewertet. Für jedes der 46
zeitlich passenden Starttelegramme am separaten Testzugang lagen in den
drei vorangegangenen Umläufen gültige Raumwerte vor. 39 passten zur
Ausgangslage für das Absenken von 21,0 auf 20,5 °C, höchstens sechs in
Folge. Fünf entfielen wegen der Betriebsart und zwei wegen aktiver
Intensivlüftung. Bei keinem dieser 46 möglichen Starts war der Sollwert
20,5 °C. Damit fehlt hier eine passende Ausgangslage für den Rückweg.
In den gleichzeitig aufgezeichneten HA-Empfangsblöcken gab es in beiden
Richtungen kein geeignetes Fenster. Die lokale Verarbeitungszeit fehlt.
Aus den 39 Treffern lässt sich keine sichere Rückstellung ableiten.

### Sollwerte nach Betriebsart

Für 609 Aufnahmefenster von September bis November stimmen die Prüfsummen
mit dem Archivverzeichnis überein. Dazu kommen 313 getrennt ausgewertete
HA-Exporte aus Dezember. Die Tabelle fasst die wiederholt gemeldeten
**zentralen Sollwerte** beider Gruppen zusammen.
Die Werte belegen weder Einstellgrenzen noch eine durchgängige Schrittweite.

| Betriebsart | Wiederholt gemeldet über `0227` in °C | Beispiele für stabile Wechsel in den HA-Aufnahmen |
|---|---|---|
| Komfort | 18 · 20,5 · 21 · 21,5 · 22 · 25 · 26 · 30 | 21 → 25 und 25 → 21 |
| Eco Winter | 20 · 21 · 22 · 25 | 25 → 20 und 22 → 21 |
| Eco Sommer | 18 · 21 · 21,5 · 22 · 24,5 · 25 | Kein Wechsel mit durchgehend gleicher Betriebsart belegt |
| Ofen | 21 · 22 · 24 | 21 → 24 und 24 → 21 |
| Aus | Keine passende Aufnahme | Offen |

Ein Intervall liegt zwischen zwei gleichen Betriebsartmeldungen `020A`.
Es muss genau einen gültigen Sollwert enthalten. Eine abweichende direkte
Betriebsart, ein Telegrammfehler oder eine Empfangspause unterbricht die
Folge. Für jeden der beiden Datenpunkte dürfen zwischen zwei
Meldungen höchstens 6,5 Sekunden liegen. Für einen stabilen Wechsel müssen
alter und neuer Sollwert jeweils in zwei direkt aufeinanderfolgenden
Intervallen vorliegen. Dateien bleiben getrennt.

In Komfort stimmten alle sechs zeitlich unterscheidbaren Direktantworten
`0194` mit der vorigen und der folgenden Meldung `0227` überein. Das sind
sechs Vergleiche bei gleichbleibendem Sollwert. Beim früheren begleiteten
Versuch über den separaten Testzugang zeigten Mitschnitt und BDE
21,0 → 20,5 → 21,0 °C. In der parallelen HA-Aufnahme betrug der Abstand
der beiden `0227`-Meldungen beim Absenken 7,99 Sekunden und beim
Zurückstellen 7,06 Sekunden. Die Werte vor und nach beiden Wechseln
bleiben auswertbar. Der lückenlose Nachweis des Übergangs in HA fehlt.

Die [Auswertung](../tools/audit_bde_modes.py) gibt Temperaturen nur mit
`python -m tools.audit_bde_modes --include-targets <Exportdatei> …` aus.
Die [Tests](../tests/test_audit_bde_targets.py) prüfen auch überlappende
Aufnahmen, ungültige Antworten und die Zeitgrenze. Für die HA-Bedienung
bleibt der erste Vergleich auf Komfort und 20,5 ↔ 21,0 °C beschränkt.
Zulässige Schritte und Grenzen sind je Betriebsart am BDE zu prüfen.

Das [Zahlenfeld](../tests/test_bde_target_feedback.py) bleibt gesperrt,
wenn die lokale Zeitmessung hinter die Empfangszeit des Soll- oder
Istwerts zurückspringt. Ein Wechsel der Anzeigeeinheit während eines
Auftrags ändert dessen Ziel nicht. Bei
[Gegenbedienung](../tests/test_bde_temperature_ha.py) und nach einem
[Neustart](../tests/test_bde_recovery.py) müssen frische Rückmeldungen
den Zustand klären. Der Auftrag wird dabei nicht erneut gesendet.

## Offline-Ergebnis für 0.19

Nach der zusätzlichen Prüfung unvollständiger Telegramme erreichte der
passive Abgleich in **312 von 313** erneut abgespielten HA-Exporten
einen stabilen Zustand. Der Median betrug 18,96 Sekunden über diese 312
Dateien. Keiner der 313 Exporte erfüllte zugleich die Anforderungen für
ein Sendefenster. Die [Tests mit geteilter Übertragung](../tests/test_bde_recovery.py)
prüfen den automatischen und den manuellen Abgleich auch dann, wenn
eine Gegenmeldung erst teilweise eingetroffen ist.

Die älteren Exporte enthalten nur den Zeitpunkt des Lesens. Im laufenden
Empfang müssen die drei Folgen zusätzlich beim Eingang in HA zeitlich
passen und beim Abgleich noch frisch sein. Lässt sich einem Lesevorgang
kein einzelner Eingangszeitpunkt zuordnen, beginnt die Beobachtung erneut.
Die historische Auswertung kann diese zusätzliche Prüfung nicht nachholen.

Bei der Wiedergabe von **140 überlappenden HA-Exporten aus 16 Gruppen**
fand der passive Abgleich in jeder Datei mindestens drei übereinstimmende
Zyklen. Die erste solche Beobachtung dauerte im Median 18,6 Sekunden.
Die Exporte umfassten zusammen 64.874 unterschiedliche Empfangsblöcke.
Das sind keine 140 unabhängigen Geräteversuche.

Zur Gegenprobe dienten 173 weitere HESP-Exporte mit mindestens 300
Empfangsblöcken. Davon ergaben 172 einen stabilen Zustand. In einem
dreiminütigen Eco-Stufenvergleich kamen höchstens zwei passende Zyklen in
Folge an. Neun Empfangsabstände lagen über 1,5 Sekunden, außerdem änderte
sich mehrfach die Telegrammfolge. Die Sperre bleibt in diesem Fall bestehen.

Bei neun getrennten Starts direkt nach einer aufgezeichneten Quittung für
`019A` lag nach 23,7 bis 68,7 Sekunden ein stabiler Zustand vor. In kurzen
Ein-Phasen war der Schalter dann teilweise schon wieder aus. Damit eignet
sich der Abgleich zur Freigabe für neue Aufträge. Er kann den Erfolg des
alten Auftrags nicht belegen. Zehn unterschiedliche Antworten auf `0195`
ergaben jeweils 30 Minuten. Die direkte Rücklesung einer anderen Vorwahl
und ein vollständiger automatischer Lauf über HA bleiben offen.

Mit `python -m tools.audit_bde_recovery <Exportdatei> …` lassen sich private
HA-Diagnoseexporte mit vorhandener Ereignisaufnahme lokal prüfen. Die
Auswertung benutzt die Zeitstempel und die Gruppierung der empfangenen Bytes.
Sie gibt nur zusammengefasste Ergebnisse aus. Die [synthetischen Tests](../tests/test_bde_ha_replay.py)
prüfen den HA-Schalter mit simuliertem Empfänger getrennt von diesem Vergleich.

### Weshalb die HA-Aufnahmen kein Sendefenster ergeben

Jeder Empfangsblock mit mehreren Telegrammen oder nur einem Fragment
setzt die Zeitprüfung für den ersten Befehl zurück. Zwischen vier passenden
`02D9`-Antworten liegen drei vollständige Umläufe mit je 98 Telegrammen.
Damit braucht die bisherige Prüfung mindestens **295 einzelne Empfänge in
Folge**. Hinzu kommen Takt, Vorlaufzeit und die vollständige Prüfsumme
jedes Telegramms.

Vor jeder Ausgabe muss HA die Verarbeitung der unmittelbar vorherigen
Anfrage in weniger als 14 ms abgeschlossen haben. Das ist der früheste
Zeitpunkt, zu dem eine passende Antwort eintreffen darf. Bei fehlender,
ungültiger oder längerer Messung bricht der Auftrag ab. Die gesonderte
Grenze von 1,5 ms beginnt mit der lokalen TCP-Übergabe des Starttelegramms
an HA. In beiden Fristen zählt die Wartezeit bis zur Verarbeitung mit.
Nach einem bereits versuchten Stellbefehl bleibt der Ausgang bei fehlender
Rücklesung ungeklärt. [Tests für Anfrage, Stellbefehl und Rücklesung](../tests/test_bde_session.py)

Die [Tests mit verzögerter Verarbeitung](../tests/test_bde_receiver_latency.py)
zeigen, warum die Integration die Abstände beim Eingang und beim Lesen
getrennt prüft. Eine reguläre Folgeanfrage `02DF` traf im Test 60 ms
nach dem Starttelegramm ein. Der Leser sah sie erst nach 80 ms. Damit
schien die Untergrenze von 66 ms erfüllt. Die zusätzliche Prüfung stoppt
den Auftrag vor dem Stellbefehl. Nach einem bereits versuchten Stellbefehl
bleibt er in diesem Fall unbestätigt. Auch die umgekehrte Abweichung
beim verspäteten Verarbeiten einer rechtzeitig eingegangenen Quittung
verhindert die Bestätigung.

Selbst bei alleiniger Prüfung der Blocklänge lag die längste mögliche Folge
aller 313 Exporte bei **234**. Diese Obergrenze hängt weder von den
Zeitstempeln noch von der Taktgenauigkeit ab. Die Grenze gilt für genau
diese gespeicherten Ausschnitte. Sie lässt keine Aussage über spätere
Verbindungen zu.

Ein zweiter Vergleich nutzte 35 zeitgleiche lokale Mitschnitte vom
Testzugang und vom damaligen HA-Empfänger (Integration 0.17.5). In jedem
Fall kam der gesamte Datenstrom des Testzugangs genau einmal im zugehörigen
HA-Empfang vor. Zusammen waren das 1.000.118 identische Bytes mit 68.613
prüfsummengültigen Telegrammen.

| Beobachtung im gemeinsamen Bereich | Testzugang am Mac | Home Assistant |
|---|---:|---:|
| Einzeln empfangene `02D9`-Antworten von 699 | 672 | 426 |
| Vollständig im Vergleich liegende Empfangsblöcke | 67.246 | 47.355 |
| Blöcke mit mehreren vollständigen Telegrammen | 1.268 | 3.916 |
| Telegramme in diesen Blöcken | 2.635 | 25.025 |
| Größter Block in Telegrammen | 8 | 98 |
| Empfangspausen über 350 ms | 16 | 1.028 |
| Davon gefolgt von einem Block mit mehreren Telegrammen | 11 | 1.002 |
| Zusammen mit anderen Telegrammen empfangene `02D9`-Antworten | 27 | 268 |
| Davon unmittelbar nach einer solchen Pause | 1 | 180 |
| Längste mögliche Folge einzelner Empfänge | 2.664 | 137 |
| Rein zeitliche Kandidaten in der Wiedergabe | 46 | 0 |
| Längste Folge von Umläufen mit je einem Kandidaten | 6 | 0 |
| Aufzeichnungen mit mindestens einem Kandidaten | 12 | 0 |

Für die Zuordnung wurden die Bytes jedes Paars abgeglichen. Die Zählung
einzelner Antworten verwendet die tatsächlichen Blockgrenzen an beiden
Enden. Für die Zeitprüfung wurden nur vollständig im gemeinsamen Bereich
liegende Empfangsblöcke in ihrer Originalreihenfolge verwendet. Ein
fehlerhaftes Fenster beginnt beim nächsten Empfang neu. Es wurden weder
Antworten entfernt noch Zeiten für einzelne Telegramme erfunden.
Die verschiedenen Zeitquellen und die Ausschnitte erklären, warum diese
Zählung nicht mit der älteren Simulation von Bedienabläufen gleichzusetzen ist.

Bei sieben der 35 Paare reichte ein einzelner HA-Export nicht aus.
Überlappende Ausschnitte wurden nur bei gleicher Empfangszeit und identischen
Bytes jedes gemeinsamen Blocks zusammengeführt. Fünf der 699 Antworten
lagen in HA-Blöcken, die über den Rand des gemeinsamen Ausschnitts
hinausreichten. Sie fehlen daher in beiden HA-Gruppen der Antwortzählung.
Die 137 sind die Obergrenze innerhalb der Vergleichsbereiche, die 234
gelten für die vollständigen Exporte.

Für jeden der 46 Kandidaten am Testzugang wurde in HA die gleiche Folge
aus 295 Telegrammen betrachtet, vom ersten bis zum vierten Starttelegramm.
32 der 46 letzten Starttelegramme kamen auch in HA einzeln an. Trotzdem
enthielt **jede** der 46 Folgen mindestens eine Empfangspause über 350 ms
und mindestens einen Block mit mehreren Telegrammen. In 45 Folgen gab es
mehrere solche Pausen. Die monotonen Zeitstempel bestätigen diese Befunde.

Pro Folge kamen 8 bis 27 Blöcke mit mehreren Telegrammen vor, im Median 16.
Jede Folge enthielt mindestens einen solchen Block nach einem Abstand von
höchstens 350 ms. 39 Folgen lagen vollständig außerhalb der ersten zwei
Sekunden einer Minute. Deshalb sind sowohl die Bündelung bei kurzen
Abständen als auch die längeren Pausen zu untersuchen. Die Folgen
überschneiden sich teilweise und sind keine unabhängigen Versuche.

Von den 268 gebündelten Antworten in HA kamen 258 am Testzugang einzeln
an. In 35 dieser Fälle fasste HA genau Anfrage und Antwort zusammen.
Bei 29 dieser 35 Paare lag der Abstand am Testzugang im zulässigen Bereich
von 14 bis 24 ms. Diese Zeit lässt sich nicht auf HA übertragen. Die alten
Aufnahmen enthalten keine Messung der lokalen Verarbeitungsdauer.

### Zeitfenster und Anlagenzustand

Für die 46 Zeitfenster am Testzugang wurden zusätzlich die drei vollständigen
Umläufe vor dem letzten Starttelegramm ausgewertet. Für beide Richtungen
gelten Komfort, 21,0 °C Soll, stillstehender Verdichter und Ventilwort
`25000000`. Anforderung, Intensivbit, Reglerstatus und die Stellwerte
beider Lüfter müssen zur selben Ausgangslage passen.

| Möglicher nächster Schritt | Ausgangslage | Zeitfenster | Längste Folge |
|---|---|---:|---:|
| Einschalten | Aus, Stufe 3, `1a100080`, beide 52 % | 39 | 6 |
| Ausschalten | Ein, Stufe 4, `22100080`, beide 100 % | 2 | 1 |
| Keiner | Andere Betriebsart, einmal zusätzlich andere Luftstufe | 5 | – |

Die beiden Treffer für das Ausschalten waren isoliert. Bei einem angenommenen
Auftragsbeginn rund 16 Sekunden vor dem jeweiligen Fenster lagen die sechs
nötigen aktuellen HA-Ausgangswerte bei 37 der 39 Einschaltkandidaten und bei
beiden Ausschaltkandidaten vor. Bei zwei Einschaltkandidaten fehlte ein Wert.
Die Rechnung verwendet die Zeitstempel des Testzugangs. Die parallel
aufgezeichneten HA-Blöcke ergaben in beiden Richtungen **null** Zeitfenster.
Weder die lokale Verarbeitungszeit noch eine direkte Bestätigung der
Vorwahl lässt sich aus dieser Rechnung ableiten.

Der [passive Vergleich in HA](DIAGNOSTICS.md#zeitfenster-und-ausgangszustand-der-intensivlüftung)
prüft zusätzlich die lokale TCP-Übergabe, die Verarbeitung und die folgende
reguläre Anfrage `02DF` nach 72 bis 95 ms auf beiden Zeitachsen. Die
Beobachtung umfasst mindestens 16 Sekunden. Schon ein widersprechender
Messwert im ersten unvollständigen Umlauf verwirft die Folge. Ein Auftrag,
ein Uhrenabgleich oder eine neue Verbindung beginnt einen neuen Abschnitt.
Die Auswertung gibt einem Bedienauftrag keine Zeitfenster mit.
[Grenzfälle](../tests/test_p2_boost_timing.py) und
[HA-Aktion ohne Bedienrechte](../tests/test_p2_receive_timing.py)

In der [Gegenprobe mit verzögerter Verarbeitung](../tests/test_p2_passive_dispatch.py)
blieb ein Starttelegramm nach 0,7 ms Wartezeit und weiteren 0,7 ms Prüfung
innerhalb der lokalen Frist. Bei jeweils 0,8 ms meldete der passive
Vergleich `local_delay`. Sobald der Empfang endet, ein Fehler vorliegt
oder Daten auf die Auswertung warten, gibt es keinen aktuellen Treffer.
Die weiteren Prüfungen am Ausgang gehören zum aktiven Auftrag.

Ein gesonderter Durchlauf in Home Assistant 2026.12.0 verwendete einen
lokalen Simulator ohne Bedienrechte. Er wiederholte die acht gespeicherten
Messwerte in der aufgezeichneten Telegrammfolge mit künstlichem Takt.
Die HA-Aktion meldete zuerst vier abgeschlossene Fenster zum Einschalten.
Nach dem simulierten Wechsel begann die Zählung neu und erreichte vier
Fenster zum Ausschalten. Die Aufnahme lief durch, HA sendete null Bytes.
Vor dem Entladen war der vollständige Empfang aller Testbytes geprüft.

In der gleichen Versuchsanordnung blieben unter `recent.peak_closed_slots.boost`
am Ende beide Höchstwerte von je vier Fenstern sichtbar. Bei der Wiedergabe
mit künstlichen Zeitstempeln erreichten beide Richtungen nur drei, wenn das
vierte Starttelegramm zu spät verarbeitet wurde oder die Folgeanfrage zu
früh eintraf. Ohne eindeutige Übergabezeit oder ohne Nachweis des rechtzeitigen
Verarbeitungsendes blieb der jeweilige Höchstwert null. Diese Ergebnisse
beschreiben den Simulator. Sie ergänzen die getrennte Auswertung der
ursprünglichen Empfangszeiten oben.

Die [Tests des HA-Schalters](../tests/test_bde_ha_boost_transitions.py)
prüfen Ein und Aus bei verzögerter Rückmeldung der Reglerstufe, bei
Gegenbedienung und bei Verbindungsverlust. Während der
[Auftragsreservierung](../tests/test_bde_reservation_ha.py) beenden eine
abweichende Dauer bei Intensivlüftung oder eine unzulässige Raumtemperatur
beim Sollwert den jeweiligen Auftrag. Ein widersprüchliches Ventilwort
`006C` während der Ausführung bricht auch dann ab, wenn derselbe
[Empfangsblock](../tests/test_bde_transaction_blocks.py) anschließend
wieder den erwarteten Zustand meldet.

**Vor dem Gerätetest** den [passiven Zeitvergleich](DIAGNOSTICS.md#empfangszeiten-der-p2)
am vorgesehenen HA-Empfänger auswerten. Bei ausbleibenden Kandidaten
zuerst die lokale Verarbeitung und die Bündelung untersuchen. Von den
bisherigen Aufzeichnungen allein lässt sich der Anteil von Gateway, Netzwerk,
HA-System und Integration nicht bestimmen. Ein Kandidat allein belegt
weder einen freien Bus noch eine Gerätewirkung. Die bisherigen
Sendeschranken bleiben erhalten.

### Lesepausen beim Minutenwechsel

In den 35 Vergleichspaaren lagen 55 vollständig erfasste Zeitfenster von
Sekunde 0 bis 2 einer Minute auf der HA-Uhr. Jedes dieser Fenster überschnitt
sich mit einer HA-Lesepause von mindestens einer Sekunde. Am Mac betrug der
größte Abstand beim Empfang der zugehörigen Bytes rund 175 ms. Für diesen
Vergleich wurden die gleichen Bytes zugeordnet. Die beiden Rechneruhren
mussten dafür nicht synchron sein.

Auch nach Ausschluss von Fenstern mit einem gespeicherten Exportzeitpunkt
im Fenster oder bis zu einer Sekunde davor oder danach bleibt das Muster
bestehen. Eine Pause zählt bei jeder Überschneidung mit dem Fenster.

| Beginn des Zwei-Sekunden-Fensters | Fenster mit mindestens einer Sekunde Lesepause | Alle ausgewerteten Fenster |
|---|---:|---:|
| Minutenbeginn | 50 | 50 |
| Sekunden 5, 10, 15 bis 55 in Fünferschritten | 104 | 518 |

Die Fenster sind keine unabhängigen Stichproben. Der gespeicherte
Exportzeitpunkt lässt Beginn und Dauer des Exports offen. Bei 1.024 der
1.028 Pausen über 350 ms bestätigen auch die monotonen Zeitabstände aller
zugehörigen HA-Aufnahmen die Schwelle. Messungen des HA-Timers, der
lokalen Verarbeitungszeit und der Netzpuffer fehlen in diesen Aufnahmen.
Die Häufung am Minutenwechsel belegt daher keine bestimmte Ursache.

Die [Minutenzählung der Integration](../tests/test_bde_timing.py) wurde
mit denselben 47.320 Abständen zwischen aufeinanderfolgenden HA-Empfängen
verglichen. Sowohl die gespeicherte Uhrzeit als auch der kleinste und der
größte verfügbare monotone Abstand je Intervall ergaben jeweils 55 von
55 Fenstern mit Lesepause. Der neue Timer lässt sich damit nicht
rückwirkend auswerten.

Für den [Vergleich über vollständige Minuten](../tests/test_p2_recent_timing.py)
blieben aus den 35 Paaren 16 mit zusammen 27 lückenlos abgedeckten
Kalenderminuten. Teilminuten fielen vollständig heraus. Hier blieben auch
Fenster nahe einem Export enthalten. Am Minutenanfang überschnitt sich
eine Lesepause von mindestens einer Sekunde mit **27 von 27** Fenstern,
bei den übrigen Startzeiten mit **65 von 297**. Eine unabhängige Zählung
mit ganzzahligen Zeitstempeln und beide Varianten der monotonen Abstände
lieferten dieselben Ergebnisse.

In allen 27 Minuten gab es zusätzlich mindestens eine Pause über 350 ms,
die vollständig zwischen Sekunde 2 und dem folgenden Minutenwechsel lag.
In 24 Minuten dauerte mindestens eine davon eine Sekunde oder länger.
Am Mac blieb der größte Abstand bei den zugehörigen Telegrammen jeweils
unter oder gleich 350 ms. Die weitere Prüfung muss deshalb auch die
Pausen abseits des Minutenwechsels einbeziehen. Die Zeitgrenzen für
Bedienaufträge bleiben unverändert.

### Verarbeitung im lokalen Home Assistant

Im Entwicklungsstand erhalten einzelne Messwerte je gelesenem Block mit
ihrer Quelle eine Aktualisierung, auch bei gleicher Zahl. Bei mehreren
Werten desselben Sensors in einem Block sieht HA den letzten Wert. Die
Aufnahme enthält weiterhin die vollständige Bytefolge. Abgeleitete Werte,
abgelaufene Messungen und Verbindungswechsel werden weiter geprüft.
[Empfangstests](../tests/test_receiver_notifications.py) und
[Kopiertests](../tests/test_capture_snapshot.py) prüfen unter anderem
gebündelte Telegramme und die unabhängigen Kopien der Aufnahmen.

Für den Vergleich lief Home Assistant 2026.12.0 isoliert mit je fünf
Durchläufen vor und nach der Änderung am Empfänger. Ein lokales Gegenstück
lieferte 14 beschleunigte Umläufe mit je 98 einzeln verarbeiteten
Telegrammen. Gezählt wurden Aufrufe zur Zustandsaktualisierung in HA.

| Sensorauswahl | Vorher | Nachher | Verglichene Entitäten |
|---|---:|---:|---:|
| Standard | 14.120 | 2.640 | 24 |
| Mit zusätzlichen Sensoren | 47.640 | 10.904 | 78 |

In jeder Variante stimmten die verglichenen Zustandswerte nach jedem
Telegramm überein. Ausgenommen waren Attribute sowie zeit-, aufnahme-
und empfangszeitbezogene Entitäten. Die aufgezeichneten Bytes waren in
jedem Durchlauf vollständig und in der richtigen Reihenfolge. Der
Empfänger sendete keine Anwendungsdaten. Bei 600 ms Pause des lokalen
Gegenstücks lief der HA-Timer weiter. Eine getrennt simulierte Blockade
von HA für 600 ms erhöhte zusätzlich den Zähler für Timerpausen.
Der beschleunigte Lauf belegt keine Verbesserung der realen Zeitfenster.

### Wiedergabe mit den aufgezeichneten Zeitabständen

Zwei Ausschnitte mit langen Folgen geeigneter Starttelegramme wurden
bewusst ausgewählt. Ein eigener lokaler Prozess spielte die Blöcke des
Testzugangs in der aufgezeichneten Reihenfolge über TCP ab. Die relativen
Empfangszeiten am Mac dienten als Sollzeiten. Für die Gegenprobe zählten
die tatsächlichen Aufrufzeiten beim Abspielen und die Messungen in einer
isolierten HA-Instanz mit deaktivierten Bedienrechten. Die Tabelle zeigt
die längste Folge direkt aufeinanderfolgender zeitlicher Kandidaten.

| Dauer | Telegramme | Aufzeichnung | Beim Abspielen | In HA | In HA gemeinsam gelesene Blöcke mit mehreren Telegrammen |
|---|---:|---:|---:|---:|---:|
| 34,38 s | 688 | 4 | 4 | 1 | 3 |
| 44,20 s | 885 | 6 | 6 | 3 | 4 |

Alle 22.944 Bytes kamen in der richtigen Reihenfolge an. HA sendete
keine Anwendungsdaten. Kein Leseabstand überschritt 106 ms. Im zweiten
Ausschnitt enthielt bereits ein Ausgangsblock zwei Telegramme. Bei
beiden Durchläufen traten in HA zusätzliche Bündelungen auf, obwohl jedem
Lesevorgang genau eine lokale TCP-Übergabe zugeordnet werden konnte.
Schnelle Verarbeitung allein garantiert deshalb kein nutzbares Zeitfenster.

Zwei weitere Durchläufe mit dem ersten Ausschnitt prüften den lokalen
Timer. Bei einer künstlichen Pause des Abspielers betrug der größte
Timerabstand während der Lesepause 102 ms. Bei einer Blockade der
HA-Ereignisschleife waren es 1.212 ms. Die Lesepause lag jeweils bei
rund 1,2 s. Die Werte hängen von der Ausführung auf dem jeweiligen
Rechner ab. Sie belegen keine Ursache auf dem produktiven Empfänger.

### Vier Arten von Lesepausen

Ein eigener lokaler Prozess hat denselben Ausschnitt von 688 Telegrammen
in 34,38 Sekunden mit den gespeicherten Abständen wiedergegeben. Der
isolierte Home Assistant 2026.12.0 hatte keine Bedienrechte. In vier
getrennten Läufen wurde für rund 1,2 Sekunden jeweils nur eine Stelle
angehalten. Die Tabelle zeigt für jede Pause den zusammengehörigen
[Diagnoseeintrag](DIAGNOSTICS.md#eine-einzelne-lesepause-untersuchen).
Alle Zeiten sind auf Millisekunden gerundet.

| Absichtlich verzögert | Lesepause | HA-Übergaben | Abstand bis zur ersten Übergabe | Wartezeit ab erster Übergabe | Timerabstand | Vorherige Verarbeitung |
|---|---:|---:|---:|---:|---:|---:|
| Lokale Datenquelle | 1.215 | 1 | 1.215 | < 1 | 102 | < 1 |
| Ereignisschleife von HA | 1.223 | 1 | 1.223 | < 1 | 1.223 | < 1 |
| Nur der nächste Leseaufruf | 1.200 | 24 | 57 | 1.143 | 102 | < 1 |
| Synchroner HA-Empfänger des vorherigen Messwerts | 1.208 | 1 | 1.208 | < 1 | 1.207 | 1.207 |

Beim verspäteten Leseaufruf lagen zwischen der ersten und letzten
Übergabe 1.112 ms. Der Timer lief weiter. Bei der blockierten
Ereignisschleife und beim langsamen Messwertempfänger stockte auch
der Timer. Nur im letzten Fall war die Verarbeitung des unmittelbar
vorherigen Blocks entsprechend lang. Alle vier Aufnahmen enthielten
dieselben 10.036 Bytes in der richtigen Reihenfolge. HA sendete null
Anwendungsbytes. Die Werte hängen vom ausführenden Rechner ab. Die
Ursache der bisherigen Pausen auf dem produktiven HA ist weiter offen.

[HA-Aktion mit Lesegrenzen](../tests/test_p2_batch_timing_ha.py) ·
[Teilblöcke, fehlende Zeitpunkte und Ablauf](../tests/test_bde_read_boundaries.py)

### Zeitaufwand der Telegrammprüfung

Für einen getrennten Vergleich wurde ausschließlich die Berechnung der
[HESP-Prüfsumme](CHECKSUM_ALGORITHM.md#production-boundary) ausgetauscht.
Je vier Läufe mit der alten und der neuen Berechnung in wechselnder
Reihenfolge verarbeiteten jeweils 1.372 einzeln zugestellte Telegramme.
Gemessen wurde die lokale Verarbeitungszeit vom abgeschlossenen Lesen bis
zum nächsten Leseaufruf einschließlich der synchronen Rückmeldungen in HA.

| Sensorauswahl | Median der Summe vorher | Median der Summe nachher | Zustandsaktualisierungen je Lauf |
|---|---:|---:|---:|
| Standard | 99,18 ms | 81,23 ms | 2.640 |
| Mit zusätzlichen Sensoren | 152,91 ms | 134,28 ms | 10.904 |

Der Vergleich der 24 bzw. 78 Zustandswerte nach jedem Telegramm ergab keine
Abweichung. Wie beim vorherigen Vergleich blieben Attribute und zeitabhängige
Anzeigen ausgenommen. Die Aufnahmen waren bytegleich. Die geringere lokale
Verarbeitungszeit erklärt keine sekundenlangen Pausen. Alle Schranken für
Bedienaufträge gelten unverändert.

### Abweichende Rückmeldungen während eines Auftrags

Ein [Abbruch nach der letzten Vorabfrage](../tests/test_bde_preread_closing.py)
ist bereits beim Abschluss des Zeitfensters möglich. Liegt die nächste
reguläre Anfrage bei Empfang oder Verarbeitung außerhalb von 72 bis 95 ms,
müssen drei neue saubere Umläufe zusammenkommen. Das dauert mindestens
14,25 Sekunden. Der letzte Ausgangswert ist nach 11 Sekunden zu alt.
Der Auftrag endet sofort und sendet keinen Stellbefehl. Die Tests decken
beide Zeitachsen und die Grenzen einschließlich einer Nanosekunde daneben ab.

Ein weiterer Test stellt das Ende der TCP-Verbindung direkt nach dem
Starttelegramm nach. HA erhält beides, bevor die wartende Empfangsaufgabe
weiterläuft. Auch wenn der Ausgang noch schreibbereit erscheint, bricht
die Integration dann ab. Beim Ein- und Ausschalten der Intensivlüftung
blieb es jeweils bei den beiden Vorablesungen. Das letzte Telegramm
wurde noch verarbeitet.

Während HA den Auftrag speichert, kann bereits eine neue Rückmeldung
eintreffen. Die [Gegenproben](../tests/test_bde_reservation_feedback.py)
spielen in einem Empfangsblock zuerst eine Abweichung und unmittelbar
danach wieder den passenden Wert ein. Für Intensivlüftung Ein, Aus und
Eco Winter 3 → 2 gab es je acht Varianten. Sie betreffen die Anforderung
(`019D`), die Reglerstufe (`0192`), das vollständige Statuswort (`0208`)
und beide Lüfterstellwerte (`00D7`). In allen 24 Fällen endete der
Auftrag vor der ersten Anfrage. Stimmen die Werte überein, gelten alle
weiteren Prüfungen unverändert.

Wechselt die Anlage nach der ersten Eco-Rücklesung zu Komfort, entfällt
der [Stufenbefehl](../tests/test_bde_eco_action_ha.py). Kehrt sie später
zu Eco Winter zurück, läuft dieser Auftrag nicht weiter. Bei der
Intensivlüftung bleibt der [verzögerte Regler](../tests/test_bde_ha_boost_transitions.py)
nach einem Stellversuch zulässig. Eine gegenteilige Meldung nach der
beobachteten Änderung beendet den Versuch mit ungeklärter Wirkung.
Der [Abgleich](../tests/test_bde_command_feedback.py) kann den aktuellen
Zustand anschließend ohne weiteren Befehl übernehmen.

Die [Automationsprüfung](../tests/test_bde_automation.py) verwendet direkt
den [dokumentierten YAML-Ausschnitt](BDE_AUTOMATION.md). Sie prüft mit
`require_bde_result` das einmalige Ergebnis der auslösenden HA-Aktion.
Selbst wenn Schalter, Auftragsstatus und HA-Kontext übereinstimmen,
stoppt das Skript bei einem fehlenden Ergebnis. Die Gegenproben umfassen
auch alte Bestätigungen, andere Einstellungen, fremde Aufrufe und einen
unverfügbaren Schalter.

In einem weiteren Lauf mit HA 2026.12.0 und dem folgenden lokalen
Gegenstück wurden die Aktionen direkt aus dem YAML-Beispiel geladen.
Ein und Aus dauerten in diesem Versuch jeweils rund 39 Sekunden.
Der Schalter wechselte jeweils vor der Bestätigung. Erst als beide
Lüfterstellwerte und die Reglerstufe passten, erreichte das Skript die
anschließende lokale Markierung. Der HA-Kontext stimmte in beiden
Fällen mit dem des aufrufenden Skripts überein. Das prüft auch einen
Auftrag über mehrere Sekunden. Die Dauer ist kein Richtwert für die
reale Anlage.

Die [Prüfung der Eco-Folgeaktion](../tests/test_bde_result.py) führt
das zweite [Automationsbeispiel](BDE_AUTOMATION.md#bei-übersprungenen-aktionen-mit-fehler-abbrechen)
mit bereits aktivem Eco Winter aus. Bei einem Wechsel auf Komfort vor der
Stufenwahl übersprang HA die nicht verfügbare Auswahlliste. Die neue
Prüfaktion meldet dem aufrufenden Skript den fehlenden Abschluss. Wechselt
die P2 nach der Vorablesung zu Komfort, bleibt es bei der einzelnen
Lesung von `0196`. In beiden Fällen entfällt die Folgeaktion. Auch wenn
die P2 zwischen Bestätigung und Prüfung wieder die vorherige Betriebsart
meldet, bleibt eine beobachtete Abweichung wirksam. Eine bereits bestätigte
Änderung behält ihren Journaleintrag. Der vollständige Wechsel aus Komfort
auf Eco Winter am Gerät bleibt separat zu belegen.

### Fehlende Antwort bei offener Verbindung

Ein [eigener Timer](../tests/test_bde_silence.py) beendet die Bedienung
auch dann, wenn kein weiteres Telegramm eintrifft und die TCP-Verbindung
offen bleibt. Nach dem ersten Empfang gilt für die reguläre Folge ein
Höchstabstand von 350 ms. Bei einer Anfrage muss die Antwort vor Ablauf
von 60 ms ankommen und die reguläre Folgeanfrage `02DF` spätestens
100 ms nach dem Starttelegramm. Die Zeitstempel von Übergabe und
Verarbeitung müssen weiterhin beide passen. Verzögert sich die Ausführung
des Timers, gelten für inzwischen eintreffende Daten dieselben Grenzen.

Die Tests decken das Ausbleiben beider Nachrichten bei Vorwahl, Schaltzustand,
Stellversuch und Rücklesung ab. Vor dem Stellversuch bleibt es bei einem
Abbruch. Nach einem Stellversuch fehlt die Bestätigung und die Sperre bleibt
erhalten. Ein alter Timer kann keinen neuen Auftrag beenden. Unmittelbar
vor der Ausgabe prüft die Integration erneut, ob nach der Prüfung der
Verbindung noch mindestens 22 Sekunden zur Bestätigung bleiben.

Die [Fristprüfungen](../tests/test_bde_budget.py) beginnen schon vor der
ersten Abfrage. Für zwei Vorablesungen müssen mindestens 31,5 Sekunden,
für eine mindestens 26,75 Sekunden vom Starttelegramm bis zum Auftragsende
bleiben. Pro Vorablesung ist dabei der kürzeste mögliche Umlauf von
4,75 Sekunden angesetzt. Vor dem Stellbefehl prüft die Integration auch nach
der Verbindungsprüfung, ob die erste Vorablesung höchstens 30 Sekunden und
der letzte direkt geprüfte Ausgangswert höchstens 11 Sekunden zurückliegen.
Die abschließende Rücklesung muss noch Platz für die Folgeanfrage nach
frühestens 66 ms haben. Im Test unterblieb so bereits die erste Abfrage,
als das erste geeignete Starttelegramm erst nach 89,9991 Sekunden eintraf.

Ein separater Test mit Home Assistant 2026.12.0 hielt die lokale
TCP-Verbindung offen. Der Simulator beantwortete die beiden Vorablesungen
und ließ die Quittung für den einzigen Einschaltversuch zunächst aus.
Rund 74 ms nach dem simulierten Starttelegramm endete der HA-Aufruf mit
ungeklärter Wirkung. Darin ist auch die Verarbeitung in HA enthalten.
Die anschließend eingespielte Quittung erschien in der laufenden Aufnahme.
Der Auftrag blieb unbestätigt und gesperrt. Es gab keine weitere Ausgabe.
Die gemessene Dauer gilt nur für diesen lokalen Durchlauf.

### Intensivlüftung mit lokalem Gegenstück

In einer temporären Installation von Home Assistant 2026.12.0 lief der
HA-Schalter für die Intensivlüftung über eine lokale TCP-Verbindung.
Nur der simulierte Empfänger war erreichbar. Sieben gespeicherte
Anfrage-Antwort-Paare lieferten die direkten Rückmeldungen. Beim Ausschalten
wurde die einzige aufgezeichnete Dauerantwort von 30 Minuten erneut verwendet.
Die zyklischen Telegramme behielten Reihenfolge und relevante Messwerte.
Andere Nutzdaten wurden durch Nullen ersetzt und die Prüfsummen neu berechnet.

| HA-Auftrag | Direkte Prüfung | Verzögerung und Ergebnis |
| --- | --- | --- |
| Ein | Vorwahl 30 Minuten, `019A` Aus, einmal Ein, Rücklesung Ein | Anforderung 4 bei Reglerstufe 3. Bestätigung erst mit Stufe 4 und beiden Stellwerten bei 100 %. |
| Aus | Vorwahl 30 Minuten, `019A` Ein, einmal Aus, Rücklesung Aus | Anforderung 3 bei Reglerstufe 4. Bestätigung erst mit Stufe 3 und beiden Stellwerten bei 52 %. |

Der [BDE-Auftragsstatus](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung)
zeigte während der Abweichung **Bestätigung ausstehend**. Beide Richtungen
endeten mit **Bestätigt**. Der jeweils gleiche Wunsch führte danach zu
**Bereits eingestellt** ohne zusätzliche Übertragung. Der lokale Empfänger
zählte insgesamt acht Anfragen mit 94 Bytes, davon zwei Stellbefehle.
Komfort, 21 °C und Verdichterstillstand blieben erhalten.

In einem weiteren lokalen Durchlauf blieben auch die aufgezeichneten
Lüfterdrehzahlen in `00C9` erhalten. Der HA-Diagnoseexport ordnete in
beiden Richtungen alle sechs Drehzahlpaare vor, beim und nach dem Wechsel
der jeweiligen Messrunde zu. Die Anforderung wechselte beim Einschalten
von 3 auf 4 und beim Ausschalten von 4 auf 3. Die Reglerstufe folgte jeweils
in der nächsten Runde. Der Empfänger zählte wieder insgesamt 94 Bytes.

Auch mit der [lokalen Ergebnisprüfung](BDE_AUTOMATION.md#bei-übersprungenen-aktionen-mit-fehler-abbrechen)
blieb es bei 94 Bytes. Für Ein und Aus lieferte `require_bde_result`
jeweils `confirmed` und bei erneutem Aufruf des Schalters mit demselben
Ziel jeweils `unchanged`. Die Prüfung selbst erzeugte keinen Datenverkehr.

Für den [gemeinsamen Diagnoseexport](DIAGNOSTICS.md#bestätigte-ha-aufträge-den-lüfterwerten-zuordnen)
blieben die unterschiedlichen Auftragskennungen nach dem Ausschalten
erhalten. Im lokalen HA-Versuch trafen die Quittungen nach rund 22 und
26 ms ein. Die erste geänderte Meldung von `01F8` kam jeweils nach
3,38 Sekunden und die Rücklesung nach rund 4,93 Sekunden. Erst nach
8,70 Sekunden war der Empfang für die jeweilige Bestätigung vollständig.
Die [Wiedergabe beider Aufträge](../tests/test_bde_operation_captures.py)
prüft auch, dass ein bereits erfüllter Wunsch keinen der beiden Belege
ersetzt. Bei [fehlendem Journalabschluss](../tests/test_bde_ha_boost_transitions.py)
bleiben die Lüfterdaten ohne zugeordnete HA-Bestätigung.

Für den [Vergleich der drei Diagnosedateien](DIAGNOSTICS.md#drei-diagnoseexporte-zur-intensivlüftung-vergleichen)
wurden in zwei lokalen Durchläufen die Ausgangslage und je vier Messrunden
für Ein und Aus verglichen. Dazu wurde für die zweite Folgerunde eine
gespeicherte Messreihe wiederverwendet. Der Vergleich bestätigte jeweils
die Zuordnung beider Aufträge zu den Messwerten. Bei einem kurzen Aus
und Ein über `019A` zwischen zwei regulären `01F8`-Meldungen ließ sich
der frühere Ein-Auftrag wie erwartet nicht mehr zuordnen. Weitere
[Gegenproben](../tests/test_verify_bde_boost.py) prüfen unter anderem
zusätzlichen Datenverkehr, verfrühte Bestätigung, fehlende Lüfterwerte
und widersprüchliche Laufzeiten. Gleiche Anfangszähler reichen nicht
aus, um den ersten Export einem späteren Auftrag zuzuordnen. Der Vergleich
verlangt deshalb eine durchgehende [Meldereihe](../tests/test_bde_boost_response.py)
vom Ausgangszustand bis zum letzten Export. Beide vollständigen Dateisätze
bestanden die Prüfung. Alle zehn Vertauschungen innerhalb eines Laufs
und alle sechs Mischungen zwischen den beiden Läufen wurden abgewiesen.

Für die acht Anfragen vergingen in einem Durchlauf zwischen 0,298 und
1,651 ms vom Absenden des Starttelegramms im Simulator bis zum Empfang
der jeweiligen Anfrage im Simulator. Darin sind beide Transportwege
enthalten. Die Grenze von 1,5 ms prüft HA nur zwischen der lokalen
Übergabe des Starttelegramms und der letzten Prüfung vor dem Schreiben.
Die Ankunftszeit am Bus lässt sich damit nicht garantieren.

Die [Prüfung der Reihenfolge](../tests/test_bde_dispatch_order.py)
simuliert einen Abbruch während der letzten Prüfung des Netzwerkzugangs
und einen Rücksprung der Zeitmessung. In beiden Fällen unterbleibt die
Übergabe. Eine Antwort muss später als die zugehörige lokale Übergabe
eingehen. Andernfalls bricht der Auftrag ab. Ist der Stellbefehl schon
übergeben, bleibt die Wirkung ungeklärt. Auch beim Abschluss muss die
Zeitmessung noch gültig sein.

Der Simulator verwendete die beobachteten Antwortverzögerungen, aber
künstliche Zeitabstände von 80 und 20 ms innerhalb der regelmäßigen
Telegrammfolge. Das prüft den vollständigen Ablauf im HA-Prozess.
Ob der produktive Empfänger passende Zeitfenster sieht, ob das BDE die
Änderungen anzeigt und wie sich der laufende Verdichter auswirkt, bleibt
offen. Die [automatisierten Gegenproben](../tests/test_bde_ha_boost_transitions.py)
prüfen zusätzlich unvollständige und widersprüchliche Meldungen.

### Lüfterreaktion im Mitschnitt

Für den [passiven Lüftervergleich](DIAGNOSTICS.md#lüfterreaktion-bei-intensivlüftung)
wurden 313 gespeicherte HA-Exporte einzeln wiedergegeben. Der Vergleich
verlangt je Wechsel vier aufeinanderfolgende Runden mit Anforderung,
beiden Ansteuerungen und beiden Drehzahlen. Bei überlappenden Auszügen
zählt derselbe UTC-Empfang des Wechsels nur einmal. Die Zuordnung von
`00C9` und `00D7` wurde direkt mit dem Telegramminhalt verglichen.
Übrig blieben sechs Einschalt- und vier Ausschaltzeitpunkte. Sie ergeben
keine zehn unabhängigen Versuche und belegen keine bestimmte Bedienquelle.

| Beobachtung gegenüber der Runde vor dem Wechsel | Ein | Aus |
|---|---|---|
| Beide Ansteuerungen ändern sich in der ersten geänderten Runde wie erwartet | 6 von 6 | 4 von 4 |
| Der Regler zeigt dort noch die vorige Stufe | 4 von 6 | 4 von 4 |
| Beide Drehzahlen steigen bei Ein bzw. fallen bei Aus bereits in dieser Runde | 1 von 6 | 0 von 4 |
| Beide Drehzahlen liegen in der ersten Folgerunde auf der erwarteten Seite des Ausgangswerts | 5 von 6 | 4 von 4 |
| Beide Drehzahlen liegen in der zweiten Folgerunde auf der erwarteten Seite des Ausgangswerts | 6 von 6 | 4 von 4 |

Beim Ausschalten stiegen beide Drehzahlen anfangs sogar in allen vier
Fällen. In einem Beispiel sank die Ansteuerung von 10000 auf 5200,
die Zuluftdrehzahl stieg von 2592 auf 2614 U/min. Erst 4,16 Sekunden
später lag sie bei 2247 U/min. Die zweite Folgerunde traf in der gesamten
Stichprobe 8,71 bis 10,84 Sekunden nach dem Wechsel ein. Dies ist keine
zusätzliche Wartefrist für einen Schaltauftrag. Die Verdichterdrehzahl
war nur bei acht Wechseln über alle vier Runden zuordenbar.

Die [Tests zur Zuordnung](../tests/test_bde_boost_response.py) prüfen
auch verlorene und widersprüchliche Meldungen. Bei der [Wiedergabe über
den HA-Schalter](../tests/test_bde_operation_captures.py) laufen manuelle
und ereignisbezogene Aufnahmen samt Markierungen in beiden Richtungen
weiter. Auch bei Abbruch und unbestätigter Rücklesung enthält die
Aufnahme jedes empfangene Telegramm genau einmal. Das Ergebnis am Referenzgerät
über den vollständigen HA-Bedienweg steht weiter aus.

### Passiver Abgleich bei abweichender BDE-Bedienung

Ein offener Auftrag zur Intensivlüftung kann an einer ausdrücklich
gebundenen P2 nach drei vollständigen übereinstimmenden Runden auch
über die [bestätigten Komfort-Zuordnungen](../custom_components/proxon_hesp/hesp/p2_fan_reference.py)
geklärt werden. Für Aus bei angeforderter Stufe 3 müssen je Runde
Reglerwort, Ventilwort, Betriebsart und Verdichterlauf zusammenpassen.
Ein gehaltener Anzeigewert oder eine aus der Ansteuerung abgeleitete Stufe
genügt dafür nicht. HA übernimmt den beobachteten Zustand, auch wenn er
dem Auftrag widerspricht. Dessen ursprüngliches Ergebnis bleibt erhalten.
Das Senden und die übrigen Funktionen erhalten keine neue Freigabe.

Die [zusätzlichen Fälle](../tests/test_bde_boost_recovery_context.py)
sind mit nachgestellten Telegrammfolgen geprüft. In 312 von 313 früheren
HA-Exporten ergab sich bereits mit der allgemeinen Zuordnung ein stabiler
Wert. Der zusätzliche Pfad änderte dort weder den ersten Treffer noch
das Ergebnis. Die vier ergänzenden Reglerwörter kamen in dieser Auswahl
gar nicht vor. Ein Mitschnitt mit einem solchen Verlauf bleibt offen.

### Neustart nach fehlender Quittung

Für diesen Versuch liefen vier getrennte Prozesse von HA 2026.12.0 mit
demselben temporären Konfigurationsverzeichnis und demselben lokalen
Simulator. Die Vorabantworten stammten aus dem Mitschnitt. Die Abstände
der Telegramme und die Zustandsfolge nach dem Neustart waren simuliert.

1. Der erste Start legte den Eintrag und die Entitäten an.
2. Beim zweiten Start löste der HA-Schalter die Intensivlüftung aus.
   Der Simulator empfing zwei Leseanfragen und genau einen Einschaltbefehl.
   Direkt danach beendete der Test den sendenden Prozess ohne Quittung.
3. Nach dem Neustart war der Schalter gesperrt. HA zeigte den offenen
   Auftrag und eine Reparatur an. Zwei vollständige Folgen mit **Ein**
   reichten nicht zur Freigabe. Erst nach drei übereinstimmenden Folgen
   mit **Aus** übernahm HA diesen Zustand und entfernte die Warnung.
4. Beim nächsten Start waren Eintrags-, Entitäts- und Auftragskennungen
   unverändert. Der aktuelle Zustand war abgeglichen (`reconciled`).
   Das ursprüngliche Ergebnis blieb unbestätigt (`unconfirmed`).

Nach dem Prozessabbruch empfing der Simulator in beiden Starts **null Bytes**
von HA. Die Gegenprobe deckt einen Prozessabbruch bei erhaltener Speicherung
ab. Stromausfall, beschädigte Datenträger und die tatsächliche Reaktion am
BDE sind gesondert zu beurteilen.

### Wenn die Gateway-Zuordnung wechselt

Die [Tests des Einrichtungsdialogs](../tests/test_p2_reconfigure.py)
prüfen den alten und den neuen Anschluss vor der Verbindungsprobe und vor
dem Speichern. Ein laufender oder ungeklärter BDE-Auftrag verhindert den
Wechsel. Ein gespeicherter Uhrenauftrag bindet den Eintrag auch nach
Abschluss. Nach einem zulässigen Anschlusswechsel müssen das P2-Referenzgerät,
die einzelnen Bedienrechte und die automatischen Uhrenoptionen erneut
ausgewählt werden. Die Auswahl des Referenzgeräts ermöglicht bereits die
manuelle Zeitkorrektur. Eine reine Umbenennung erhält die Rechte.

HA speichert die Zuordnung zum Eintrag, seiner Gerätekennung, dem Profil
sowie der exakten Adresse und dem Port in den Optionen. Die
[Tests für die Zuordnung](../tests/test_p2_binding.py) prüfen auch ein
geändertes Ziel nach einer Wiederherstellung. Bei der ersten Übernahme
eines alten Eintrags ohne diese Zuordnung gilt dessen bisherige Konfiguration.
Ein widersprechender BDE-Auftrag entzieht die Auswahl auch dann, wenn
der Auftrag schon abgeschlossen ist. Ein physischer Austausch am unveränderten
Anschluss lässt sich damit nicht erkennen.

[Änderungen an Daten oder Optionen](../tests/test_p2_inflight_permissions.py)
beenden einen laufenden Auftrag auch dann, wenn eine entzogene Freigabe
sofort wieder gesetzt wird. Nach einem möglichen Versand bleibt der
ungeklärte Vorgang gesperrt. Eine reine Titeländerung unterbricht ihn nicht.

Die [Tests mit entfernten Einträgen](../tests/test_endpoint_history.py)
prüfen zusätzlich, dass die Sperre auch nach Löschen und Wiederanlegen
am selben Anschluss greift. Der neue Eintrag kann den alten Auftrag
weder bestätigen noch durch einen eigenen Befehl ersetzen.

## Erster begleiteter HA-Test der Intensivlüftung

1. Vorab Testfenster, beide Schaltvorgänge und den manuellen Abbruch am BDE
   vereinbaren. Nur einen zusätzlichen steuernden Zugang nutzen. Konkurrierende
   Automationen ausschließen. Empfang und Ausgangswerte am BDE und in HA
   vergleichen. Erwartet werden Komfort, 21,0 °C Soll, Intensivlüftung Aus,
   30 Minuten voreingestellt und Stufe 3. Zuerst bei natürlichem Stillstand
   prüfen. Vorab die [passive Momentaufnahme](DIAGNOSTICS.md#zeitfenster-und-ausgangszustand-der-intensivlüftung)
   für den tatsächlichen HA-Empfänger dokumentieren. Vor dem Auftrag den
   ersten Diagnoseexport sichern. Einen Lauf bei aktivem Verdichter erst mit dafür geeigneter und
   gesondert freigegebener Version planen.
2. Über die HA-Entität einmal einschalten. Am BDE „Ein“ und Stufe 4
   ablesen. In HA Quittung, direkte Rücklesung `019A = 01`, gesetztes
   Bit 6 von `01F8`, Anforderung 4, beide Lüfterstellwerte (`00D7`) und
   Reglerstufe 4 (`0208`) prüfen. Der Regler darf verzögert folgen.
   Die [Lüfterreaktion](DIAGNOSTICS.md#lüfterreaktion-bei-intensivlüftung)
   mit beiden Drehzahlen (`00C9`) möglichst bis zur zweiten Folgerunde
   sichern und die zweite Diagnose herunterladen. Eine notwendige
   Rückstellung hat Vorrang.
   Die [Momentaufnahmen (Englisch)](BDE_READBACKS.md) von `019D`
   (Anforderung) und `0192` (Regler) bleiben reine Empfangswerte.
3. Nur nach vollständiger Bestätigung und unverändertem Kontext einmal
   über HA ausschalten. Dieselben Belege für `019A = 00`, gelöschtes Bit 6
   und Rückkehr zur Stufe 3 sichern. Betriebsart, Sollwert und voreingestellte
   Dauer müssen unverändert sein. Je Richtung das [Ergebnis](DIAGNOSTICS.md#ergebnis-einer-bde-bedienung),
   Zeitabstände und sichtbaren BDE-Stand getrennt festhalten.
   Den [Diagnoseexport mit beiden Kennungen](DIAGNOSTICS.md#bestätigte-ha-aufträge-den-lüfterwerten-zuordnen)
   möglichst nach der zweiten Folgerunde sichern und jede Kennung mit
   dem jeweiligen Auftrag vergleichen. Die [drei Exporte lokal vergleichen](DIAGNOSTICS.md#drei-diagnoseexporte-zur-intensivlüftung-vergleichen).
   Bei unvollständiger Zuordnung den Nachweis offen lassen. Erwartet
   werden jeweils ein neuer Stellversuch und eine Bestätigung (`confirmed`).
4. Bei einer widersprechenden Bedienung hat das BDE Vorrang. Folgeschritte
   stoppen, den frisch bestätigten Zustand übernehmen. Bei Abbruch vor dem
   Stellversuch (`aborted`) oder unklarem Ausgang (`unconfirmed`) den Stand
   am BDE prüfen und die Intensivlüftung bei Bedarf dort beenden. Kein automatischer
   Gegenbefehl und keine Wiederholung. Eine manuelle Rückstellung belegt
   keinen erfolgreichen Ausschaltvorgang über HA.

Für jede neue oder wesentlich geänderte Bedienfunktion ist der entsprechende
Hin- und Rückweg über HA am Referenzgerät nachzuweisen. Saisonale Mitschnitte
können einen identischen Ablauf ergänzen. Unterbrechung, Gegenbedienung,
Teilbestätigung und Neustart zuerst offline prüfen.

## Daten erhalten und Rückweg prüfen

[Checkliste und Wechseltest](CONTROL_UPGRADE.md) mit beiden Geräten, Raum,
Thermostat und fortlaufendem Verlauf. Vor einem Rückweg die beiden
Uhrenautomatiken ausschalten und auch `proxon_hesp/clock-<entry_id>/` sichern.

Vor Update oder erneutem Aufnahmestart manuelle und automatische
[Mitschnitte](DIAGNOSTICS.md) privat exportieren. HA einschließlich Verlauf,
Einträgen, Entitätsregister und Optionen sichern. Beim Upgrade und beim
Test des Rückwegs IDs, selbst vergebene Entitätsnamen, Aktivierungszustände,
Räume und einzelne Freigaben vergleichen. Keine zusätzlichen Rechte vergeben.
Beim Entzug bleiben IDs erhalten. Deaktivieren der P2-Anzeige oder Wechsel von
Gateway-Adresse oder Port entzieht in 0.18.1 alle vier Rechte.

Ab 0.19 die beiden privaten Auftragsordner für BDE und Uhr zusammen mit
den [zugehörigen Markierungen](CONTROL_UPGRADE.md#p2-aufträge-vor-dem-rückweg-vergleichen)
in der HA-Konfiguration erhalten. Ein offener Auftrag
sperrt weitere P2-Änderungen auch nach einem Neustart. Vor einer Rückkehr
zu 0.18.1 zuerst alle offenen P2-Aufträge [klären](DIAGNOSTICS.md#offene-p2-aufträge-ab-019).
0.18.1 kennt die neue Sperre noch nicht. Bei abweichenden Sicherungsständen
die Bedienung gesperrt lassen und den aktuellen Stand einzeln vergleichen.

Bei gemeinsamer Installation die [wirksamen Rechte](T300_CONTROL_QUALIFICATION.md)
und das [T300-Schreibjournal (Englisch)](T300_WRITE_ACCEPTANCE.md)
samt Markierungen und offenen Aufträgen erhalten. Nur eine dazu kompatible
Version verwenden. Vor einer Rückkehr zu älteren Konfigurationsformaten die
[Migrationshinweise](GETTING_STARTED.md#updates-und-bestehende-installationen)
prüfen. Ein Softwarewechsel stellt keine Geräteeinstellungen zurück.
